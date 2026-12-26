"""Exercise the owned controller with tiny ordinary files and inert Tart doubles."""

import json
import os
from contextlib import ExitStack
from subprocess import CompletedProcess
from unittest.mock import patch

from aes_m1.candidate import CaptureIdentity, Disposition
from aes_m1.candidate_native import _AttemptReceipt, _run_owned_positive
from aes_m1.native_swift import FixtureState, Guest, StageError, _IDENTITY, _METADATA
from aes_m1.tart import launch_arguments
from aes_m1.tart_admission import PrebootMatch, StagedBaseMatch
from aes_m1.tart_host import _OwnedTartOps

import test_tart_host as fixtures


_PAYLOAD = {
    "Added.swift": b"let added = true\n",
    "Existing.swift": b"let value = 2\n",
    "Extra.swift": b"let extra = 3\n",
}
_REVISION = "3" * 64
_ATTEMPT = "6" * 32


class _FakePeer:
    def __enter__(self):
        return self

    def start(self, name, spawn):
        return spawn(launch_arguments(name, 7), 7)

    def healthy(self):
        return True

    def __exit__(self, *args):
        pass


class _FakeProcess:
    returncode = None

    def poll(self):
        return self.returncode

    def send_signal(self, signal):
        self.returncode = 0

    def wait(self, timeout):
        return self.returncode


class _FixtureHost(_OwnedTartOps):
    """All process, channel and clone operations stay in the unit fixture."""

    def __init__(self, preboot, receipt, *, state):
        super().__init__(preboot, receipt, state=state, spawn=self.spawn,
                         clone_file=fixtures._synthetic_clone_file)

    def _guard(self, active):
        """Simulate marker failures against the fixture-owned operation file."""
        self._state.guard_calls.append(active)
        fault = self._state.marker_fault
        if fault is None:
            return super()._guard(active)
        if not active:
            self._state.marker_fault_seen = True
            if fault == "clear_truncate":
                raise OSError("synthetic marker truncate failure")
            if fault == "clear_interrupt":
                os.ftruncate(self._lock, 0)
                interruption = KeyboardInterrupt("synthetic marker clear interruption")
                self._state.marker_interruption = interruption
                raise interruption
            if fault in ("restore_write", "restore_sync", "clear_sync"):
                os.ftruncate(self._lock, 0)
                raise OSError("synthetic marker clear sync failure")
        elif self._state.marker_fault_seen and fault == "restore_write":
            raise OSError("synthetic marker restore write failure")
        elif self._state.marker_fault_seen and fault == "restore_sync":
            os.pwrite(self._lock, b"1", 0)
            raise OSError("synthetic marker restore sync failure")
        return super()._guard(active)

    def identity(self, path, kind, uid):
        if kind == "socket" and self._child is not None:
            return (3, 4)
        return super().identity(path, kind, uid)

    @staticmethod
    def _anonymous_datagram(fd):
        return fd == 7

    def spawn(self, argv, **kwargs):
        role = ("export", "import")[len(self._state.launches)]
        evidence = self._state.evidence_root / f".aes-m1-custody-{_ATTEMPT}.json"
        snapshot = json.loads(evidence.read_text())
        assert snapshot["guest"][role]["state"] == "allocated"
        self._state.launches.append(argv[1:])
        return _FakeProcess()

    def _capture(self, argv, env, timeout, limit):
        args = argv[1:]
        if args == ("list", "--source", "local", "--quiet"):
            output = "\n".join(p.name for p in self._base.parent.iterdir()) + "\n"
        elif args == ("delete", self._target.name):
            if self._state.fail_delete == self._positive.role.value:
                return CompletedProcess(argv, 1, "", "")
            for name in ("config.json", "disk.img", "nvram.bin"):
                (self._target / name).unlink()
            self._target.rmdir()
            output = ""
        elif args[4] == _IDENTITY:
            output = "Darwin\narm64\n501\n"
        elif args[4] == _METADATA:
            output = "26.6.2\n25G83\nXcode 27.2\n17A1\n27.2\nApple Swift version 6.4.2\n"
        else:
            _, name, _, _, script, role, attempt, revision, bound_name = args
            self._state.operations.append((name, script, role, attempt, revision, bound_name))
            directory = self._p.workspace / f"aes-{_ATTEMPT}-{role}"
            if role == "export":
                assert not list(directory.iterdir())
                for filename, data in _PAYLOAD.items():
                    fd = os.open(directory / filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as file:
                        file.write(data)
                    self._state.payload_modes.append((directory / filename).stat().st_mode & 0o777)
                if self._state.unexpected_source:
                    fd = os.open(directory / "Report.txt", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as file:
                        file.write(b"harmless test placeholder\n")
                    self._state.placeholder_mode = (directory / "Report.txt").stat().st_mode & 0o777
            elif role == "import":
                assert not (self._base.parent / self._state.operations[0][0]).exists()
                assert {p.name: p.read_bytes() for p in directory.iterdir()} == _PAYLOAD
            else:
                raise AssertionError(role)
            output = f"AES-M1 {role} {attempt} {revision} {name}\n"
            for filename in _PAYLOAD:
                output += (directory / filename).read_text()
            output += "let stable = true\n"
            if role == "import" and self._state.incomplete:
                output = ""
            if role == self._state.missing_stable:
                output = output.replace("let stable = true", "let stable = false")
        return CompletedProcess(argv, 0, output, "")


class NativePositiveFixtureTests(fixtures.LocalObservationFixture):
    def setUp(self):
        super().setUp()
        self.state = FixtureState()
        self.state.launches = []
        self.state.operations = []
        self.state.fail_delete = None
        self.state.missing_stable = None
        self.state.incomplete = False
        self.state.unexpected_source = False
        self.state.marker_fault = None
        self.state.marker_fault_seen = False
        self.state.marker_interruption = None
        self.state.guard_calls = []
        self.state.payload_modes = []
        self.state.placeholder_mode = None
        self.evidence_root = self.workspace / "attempt-evidence"
        self.evidence_root.mkdir(mode=0o700)
        self.state.evidence_root = self.evidence_root
        lease = self.state.allocate("aes-m1-trial-" + "a" * 32)
        self.admission = PrebootMatch(
            StagedBaseMatch(lease, self.workspace, self.base.name),
            self.binary, self.launcher_digest, self.uid, self.preboot.directory_identity,
            self.preboot.base_directory_identity, self.digest,
        )
        self.marker = self.workspace / ".aes-m1-operation.lock"
        self.export = self.workspace / f"aes-{_ATTEMPT}-export"
        self.staging = self.workspace / f"aes-{_ATTEMPT}-import"

    def transfer(self):
        with (
            patch("aes_m1.candidate_native._OwnedTartOps", _FixtureHost),
            patch("aes_m1.tart._DiscardPeer", _FakePeer),
            patch("aes_m1.candidate_native._EVIDENCE_ROOT", self.evidence_root),
        ):
            return _run_owned_positive(
                self.admission, self.receipt, self.state, _REVISION, _ATTEMPT,
            )

    def test_receipt_sync_failure_closes_temporary_descriptor(self):
        receipt = _AttemptReceipt(self.evidence_root, _REVISION, CaptureIdentity(_ATTEMPT), (3, 4))
        real_open = os.open
        temporary_fds = []
        failure = OSError("synthetic receipt sync failure")

        def track_open(path, flags, mode=0o777, *, dir_fd=None):
            fd = real_open(path, flags, mode, dir_fd=dir_fd)
            if type(path) is str and path.endswith(".tmp"):
                temporary_fds.append(fd)
            return fd

        try:
            receipt.snapshot["stage"] = "held"
            with (
                patch("aes_m1.candidate_native.os.open", side_effect=track_open),
                patch("aes_m1.candidate_native.os.fsync", side_effect=failure),
                self.assertRaises(OSError) as failed,
            ):
                receipt.write()
            self.assertIs(failed.exception, failure)
            self.assertEqual(len(temporary_fds), 1)
            with self.assertRaises(OSError):
                os.fstat(temporary_fds[0])
            self.assertEqual(
                json.loads((self.evidence_root / receipt.name).read_text())["stage"],
                "preflight",
            )
            self.assertFalse(any(path.name.endswith(".tmp") for path in self.evidence_root.iterdir()))
        finally:
            receipt.close()

    def test_duplicate_initial_publication_cannot_replace_existing_receipt(self):
        first = _AttemptReceipt(
            self.evidence_root, _REVISION, CaptureIdentity(_ATTEMPT), (3, 4),
        )
        real_stat = os.stat
        missed = False
        path = self.evidence_root / first.name
        try:
            first.snapshot["stage"] = "held"
            first.write()
            original = path.read_bytes()

            def miss_once(name, *args, **kwargs):
                nonlocal missed
                if name == first.name and not missed:
                    missed = True
                    raise FileNotFoundError(name)
                return real_stat(name, *args, **kwargs)

            with (
                patch("aes_m1.candidate_native.os.stat", side_effect=miss_once),
                self.assertRaises(StageError) as failed,
            ):
                _AttemptReceipt(
                    self.evidence_root, _REVISION, CaptureIdentity(_ATTEMPT), (3, 4),
                )
            self.assertTrue(missed)
            self.assertEqual(failed.exception.stage, "native_preflight")
            self.assertEqual(path.read_bytes(), original)
            self.assertFalse(any(item.name.endswith(".tmp") for item in self.evidence_root.iterdir()))
        finally:
            first.close()

    def test_initial_receipt_failure_survives_secondary_close_failure(self):
        real_open = os.open
        real_close = os.close
        opened_fds = []
        primary = OSError("synthetic receipt sync failure")
        secondary = OSError("synthetic descriptor close failure")

        def track_open(path, flags, mode=0o777, *, dir_fd=None):
            fd = real_open(path, flags, mode, dir_fd=dir_fd)
            opened_fds.append(fd)
            return fd

        def close_then_fail(fd):
            real_close(fd)
            raise secondary

        with (
            patch("aes_m1.candidate_native.os.open", side_effect=track_open),
            patch("aes_m1.candidate_native.os.fsync", side_effect=primary),
            patch("aes_m1.candidate_native.os.close", side_effect=close_then_fail),
            self.assertRaises(OSError) as failed,
        ):
            _AttemptReceipt(
                self.evidence_root, _REVISION, CaptureIdentity(_ATTEMPT), (3, 4),
            )
        self.assertIs(failed.exception, primary)
        self.assertEqual(len(opened_fds), 2)
        for fd in opened_fds:
            with self.assertRaises(OSError):
                os.fstat(fd)
        self.assertFalse(any(item.name.endswith(".tmp") for item in self.evidence_root.iterdir()))

    def test_operation_failure_survives_secondary_receipt_close_failure(self):
        primary = StageError("capture")
        secondary = OSError("synthetic receipt close failure")
        close_receipt = _AttemptReceipt.close

        def fail_operation(*args, **kwargs):
            raise primary

        def close_then_fail(receipt):
            close_receipt(receipt)
            raise secondary

        with (
            patch("aes_m1.candidate_native._EVIDENCE_ROOT", self.evidence_root),
            patch("aes_m1.candidate_native._run_owned_positive_with_receipt",
                  side_effect=fail_operation),
            patch("aes_m1.candidate_native._AttemptReceipt.close", side_effect=close_then_fail),
            self.assertRaises(StageError) as failed,
        ):
            _run_owned_positive(
                self.admission, self.receipt, self.state, _REVISION, _ATTEMPT,
            )
        self.assertIs(failed.exception, primary)

    def test_two_scoped_roles_and_verified_teardown(self):
        result = self.transfer()
        self.assertIs(result.disposition, Disposition.ELIGIBLE)
        self.assertEqual(result.revision, _REVISION)
        self.assertEqual(result.identity.attempt, _ATTEMPT)
        self.assertEqual(result.source.files, result.destination.files)
        self.assertEqual(result.staging.exported, result.staging.imported)
        self.assertEqual(self.state.payload_modes, [0o600] * len(_PAYLOAD))
        evidence = self.evidence_root / f".aes-m1-custody-{_ATTEMPT}.json"
        self.assertEqual(evidence.stat().st_mode & 0o777, 0o600)
        snapshot = json.loads(evidence.read_text())
        self.assertEqual(snapshot["stage"], "cleanup_verified")
        for role in ("export", "import"):
            scratch = snapshot["scratch"][role]
            self.assertEqual(scratch["state"], "removed_verified")
            self.assertIsInstance(scratch["name"], str)
            self.assertEqual(len(scratch["directory_id"]), 2)
            self.assertTrue(all(type(value) is int for value in scratch["directory_id"]))
        self.assertEqual(snapshot["guest"]["export"]["state"], "deleted_verified")
        self.assertEqual(snapshot["guest"]["import"]["state"], "deleted_verified")
        source, destination = self.state.operations
        self.assertNotEqual(source[0], destination[0])
        self.assertIn("cd '/Volumes/My Shared Files/export'", source[1])
        self.assertIn("cd '/Volumes/My Shared Files/import'", destination[1])
        self.assertNotIn(" > ", destination[1])
        self.assertEqual(source[2:], ("export", _ATTEMPT, _REVISION, source[0]))
        self.assertEqual(destination[2:], ("import", _ATTEMPT, _REVISION, destination[0]))
        self.assertEqual(len(self.state.launches), 2)
        for observed, role, option in zip(
            self.state.launches, (result.source, result.destination),
            (f"--dir=export:{self.export}", f"--dir=import:{self.staging}:ro"), strict=True,
        ):
            lease = role.placement.lease
            default = launch_arguments(lease.name, 7)
            self.assertEqual(observed, (*default[:-1], option, lease.name))
            with self.assertRaises(StageError):
                self.state.require(lease)
        self.assertFalse(self.export.exists())
        self.assertFalse(self.staging.exists())
        self.assertEqual(self.marker.read_bytes(), b"")
        self.assertEqual(list(self.base.parent.iterdir()), [self.base])
        self.state.require(self.admission.local.lease)

    def test_marker_truncate_failure_withholds_result_and_keeps_hold(self):
        self.state.marker_fault = "clear_truncate"
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.stage, "cleanup")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertFalse(self.export.exists())
        self.assertFalse(self.staging.exists())
        self.assertEqual(len(self.state.launches), 2)
        with self.assertRaises(StageError) as held:
            with _FixtureHost(self.admission, self.receipt, state=self.state):
                self.fail("nonempty marker admitted a new operation")
        self.assertEqual(held.exception.stage, "native_preflight")
        self.assertEqual(held.exception.cleanup, "unverified")
        evidence = self.evidence_root / f".aes-m1-custody-{_ATTEMPT}.json"
        self.assertEqual(json.loads(evidence.read_text())["stage"], "cleanup_verified")

    def test_marker_clear_sync_failure_restores_hold_and_withholds_result(self):
        self.state.marker_fault = "clear_sync"
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.stage, "cleanup")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertFalse(self.export.exists())
        self.assertFalse(self.staging.exists())
        self.assertEqual(len(self.state.launches), 2)
        with self.assertRaises(StageError) as held:
            with _FixtureHost(self.admission, self.receipt, state=self.state):
                self.fail("nonempty marker admitted a new operation")
        self.assertEqual(held.exception.stage, "native_preflight")

    def test_marker_clear_interruption_restores_hold_and_propagates(self):
        self.state.marker_fault = "clear_interrupt"
        with self.assertRaises(KeyboardInterrupt) as interrupted:
            self.transfer()
        self.assertIs(interrupted.exception, self.state.marker_interruption)
        self.assertEqual(str(interrupted.exception), "synthetic marker clear interruption")
        self.assertEqual(interrupted.exception.stage, "cleanup")
        self.assertEqual(interrupted.exception.cleanup, "unverified")
        self.assertTrue(any("reuse hold was restored" in note for note in interrupted.exception.__notes__))
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertFalse(self.export.exists())
        self.assertFalse(self.staging.exists())
        evidence = self.evidence_root / f".aes-m1-custody-{_ATTEMPT}.json"
        self.assertEqual(json.loads(evidence.read_text())["stage"], "cleanup_verified")

    def test_marker_restore_write_failure_after_commit_allows_admission(self):
        self.state.marker_fault = "restore_write"
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.stage, "cleanup")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertIsInstance(failed.exception.__cause__, OSError)
        self.assertEqual(str(failed.exception.__cause__), "synthetic marker clear sync failure")
        self.assertEqual(self.marker.read_bytes(), b"")
        self.assertFalse(self.export.exists())
        self.assertFalse(self.staging.exists())
        self.assertEqual(len(self.state.launches), 2)
        owner = _FixtureHost(self.admission, self.receipt, state=self.state)
        with owner:
            self.assertIsNotNone(owner._lock)

    def test_marker_restore_sync_failure_withholds_result(self):
        self.state.marker_fault = "restore_sync"
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.stage, "cleanup")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertIsInstance(failed.exception.__cause__, OSError)
        self.assertEqual(str(failed.exception.__cause__), "synthetic marker clear sync failure")
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertFalse(self.export.exists())
        self.assertFalse(self.staging.exists())
        self.assertEqual(len(self.state.launches), 2)

    def test_intermediate_receipt_failure_after_export_removal_is_cleanup(self):
        original_write = _AttemptReceipt.write
        failure = OSError("synthetic intermediate receipt failure")

        def fail_export_update(receipt):
            if receipt.snapshot["scratch"]["export"].get("state") == "removed_verified":
                raise failure
            original_write(receipt)

        with patch.object(_AttemptReceipt, "write", fail_export_update):
            self.assert_pending_cleanup(failure)
        self.assertFalse(self.export.exists())

    def assert_pending_cleanup(self, failure):
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.stage, "cleanup")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertIs(failed.exception.__cause__, failure)
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertNotIn(False, self.state.guard_calls)
        self.assertTrue(self.staging.exists())
        evidence = self.evidence_root / f".aes-m1-custody-{_ATTEMPT}.json"
        snapshot = json.loads(evidence.read_text())
        self.assertEqual(snapshot["stage"], "scratch_removal_pending")
        self.assertEqual(snapshot["scratch"]["export"]["state"], "created")

    def test_scratch_removal_identity_failure_is_cleanup(self):
        failure = StageError("capture")
        with patch("aes_m1.candidate_native._Scratch.remove", side_effect=failure):
            self.assert_pending_cleanup(failure)
        self.assertTrue(self.export.exists())

    def test_scratch_removal_invalid_file_is_cleanup(self):
        failure = ValueError("synthetic scratch file identity mismatch")
        with patch("aes_m1.candidate_native._Scratch.remove", side_effect=failure):
            self.assert_pending_cleanup(failure)

    def test_scratch_removal_interruption_propagates_with_hold(self):
        interruption = KeyboardInterrupt()
        with (
            patch("aes_m1.candidate_native._Scratch.remove", side_effect=interruption),
            self.assertRaises(KeyboardInterrupt) as failed,
        ):
            self.transfer()
        self.assertIs(failed.exception, interruption)
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertNotIn(False, self.state.guard_calls)

    def test_cleanup_receipt_sync_failure_keeps_marker_before_commit(self):
        original_write = _AttemptReceipt.write

        def fail_cleanup_commit(receipt):
            if receipt.snapshot["stage"] == "cleanup_verified":
                raise OSError("synthetic cleanup receipt sync failure")
            original_write(receipt)

        with patch("aes_m1.candidate_native._AttemptReceipt.write", fail_cleanup_commit):
            with self.assertRaises(StageError) as failed:
                self.transfer()
        self.assertEqual(failed.exception.stage, "cleanup")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertFalse(self.export.exists())
        self.assertFalse(self.staging.exists())
        self.assertEqual(len(self.state.launches), 2)
        self.assertNotIn(False, self.state.guard_calls)

    def test_unconfirmed_source_deletion_retains_marker_and_scratch(self):
        self.state.fail_delete = "export"
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(len(self.state.launches), 1)
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertEqual({p.name for p in self.export.iterdir()}, set(_PAYLOAD))
        self.assertFalse(list(self.staging.iterdir()))

    def test_unconfirmed_destination_deletion_retains_custody(self):
        self.state.fail_delete = "import"
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertEqual(len(self.state.launches), 2)
        self.assertTrue(self.export.is_dir())
        self.assertTrue(self.staging.is_dir())
        evidence = self.evidence_root / f".aes-m1-custody-{_ATTEMPT}.json"
        self.assertNotEqual(json.loads(evidence.read_text())["stage"], "cleanup_verified")

    def test_source_inventory_disagreement_prevents_import(self):
        self.state.missing_stable = "export"
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.stage, "capture")
        self.assertEqual(len(self.state.launches), 1)
        self.assertFalse(list(self.staging.iterdir()))

    def test_allocation_receipt_failure_cleans_owned_clone_before_launch(self):
        original_write = _AttemptReceipt.write

        def fail_after_allocation(receipt):
            if receipt.snapshot["guest"]["export"]["state"] == "allocated":
                raise OSError("synthetic receipt sync failure")
            original_write(receipt)

        with patch("aes_m1.candidate_native._AttemptReceipt.write", fail_after_allocation):
            with self.assertRaises(StageError) as failed:
                self.transfer()
        self.assertEqual(failed.exception.stage, "capture")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(self.state.launches, [])
        self.assertEqual(self.state.operations, [])
        self.assertEqual(list(self.base.parent.iterdir()), [self.base])
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertTrue(self.export.is_dir())
        self.assertTrue(self.staging.is_dir())
        snapshot = json.loads((self.evidence_root / f".aes-m1-custody-{_ATTEMPT}.json").read_text())
        self.assertEqual(snapshot["guest"]["export"]["state"], "allocation_pending")
        self.assertNotIn("directory_id", snapshot["guest"]["export"])

    def test_unexpected_source_directory_entry_refuses_capture_and_retains_custody(self):
        self.state.unexpected_source = True
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.stage, "capture")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(len(self.state.operations), 1)
        self.assertEqual(self.state.operations[0][2], "export")
        self.assertEqual({path.name for path in self.export.iterdir()}, {*_PAYLOAD, "Report.txt"})
        self.assertFalse(list(self.staging.iterdir()))
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.state.require(self.admission.local.lease)
        self.assertEqual(self.state.payload_modes, [0o600] * len(_PAYLOAD))
        self.assertEqual(self.state.placeholder_mode, 0o600)

    def test_independent_destination_disagreement_withholds_receipt(self):
        self.state.missing_stable = "import"
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.stage, "receipt")
        self.assertEqual(len(self.state.launches), 2)
        self.assertEqual(self.marker.read_bytes(), b"1")

    def test_missing_destination_confirmation_never_completes(self):
        self.state.incomplete = True
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.stage, "receipt")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(len(self.state.launches), 2)
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertTrue(self.export.is_dir())
        self.assertTrue(self.staging.is_dir())

    def test_destination_receipt_rejection_survives_guest_teardown_failure(self):
        self.state.incomplete = True
        self.state.fail_delete = "import"
        with self.assertRaises(StageError) as failed:
            self.transfer()
        self.assertEqual(failed.exception.stage, "receipt")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(self.marker.read_bytes(), b"1")
        self.assertEqual(len(self.state.launches), 2)
        self.assertTrue(self.export.is_dir())
        self.assertTrue(self.staging.is_dir())

    def test_destination_rejection_survives_guest_and_adapter_cleanup_failures(self):
        self.state.incomplete = True
        original_close = Guest.close
        original_exit = _FixtureHost.__exit__

        def fail_import_guest_close(guest):
            allocated = guest._lease is not None
            original_close(guest)
            if allocated and guest._client._positive.role.value == "import":
                raise StageError("cleanup", cleanup="unverified")

        def fail_import_adapter_exit(host, *args):
            result = original_exit(host, *args)
            if host._positive is None or host._positive.role.value == "import":
                raise StageError("cleanup", cleanup="unverified")
            return result

        with (
            patch("aes_m1.candidate_native.Guest.close", fail_import_guest_close),
            patch.object(_FixtureHost, "__exit__", fail_import_adapter_exit),
            self.assertRaises(StageError) as failed,
        ):
            self.transfer()
        self.assertEqual(failed.exception.stage, "receipt")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(failed.exception.__cause__.stage, "cleanup")
        self.assertEqual(self.marker.read_bytes(), b"1")

    def test_destination_rejection_survives_outer_stack_cleanup_failure(self):
        self.state.incomplete = True

        class FailingExitStack(ExitStack):
            created = 0
            outer_exit_failed = False

            def __init__(self):
                super().__init__()
                type(self).created += 1
                self.index = type(self).created

            def __exit__(self, *args):
                result = super().__exit__(*args)
                if self.index == 1:
                    type(self).outer_exit_failed = True
                    raise StageError("cleanup", cleanup="unverified")
                return result

        with (
            patch("aes_m1.candidate_native.ExitStack", FailingExitStack),
            self.assertRaises(StageError) as failed,
        ):
            self.transfer()
        self.assertEqual(failed.exception.stage, "receipt")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertTrue(FailingExitStack.outer_exit_failed)
        self.assertEqual(self.marker.read_bytes(), b"1")

    def test_destination_rejection_survives_interrupted_guest_cleanup(self):
        self.state.incomplete = True
        original_close = Guest.close
        interruption = KeyboardInterrupt("synthetic guest cleanup interruption")

        def interrupt_import_guest_close(guest):
            allocated = guest._lease is not None
            original_close(guest)
            if allocated and guest._client._positive.role.value == "import":
                raise interruption

        with (
            patch("aes_m1.candidate_native.Guest.close", interrupt_import_guest_close),
            self.assertRaises(StageError) as failed,
        ):
            self.transfer()
        self.assertEqual(failed.exception.stage, "receipt")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertIs(failed.exception.__cause__, interruption)
        self.assertEqual(self.marker.read_bytes(), b"1")

    def test_role_receipt_write_failure_survives_guest_and_adapter_cleanup_failures(self):
        original_write = _AttemptReceipt.write
        original_close = Guest.close
        original_exit = _FixtureHost.__exit__

        def fail_receipt_write(receipt):
            if (
                receipt.snapshot["guest"]["import"].get("state") == "operation_verified"
            ):
                raise OSError("synthetic role receipt write failure")
            original_write(receipt)

        def fail_import_guest_close(guest):
            allocated = guest._lease is not None
            original_close(guest)
            if allocated and guest._client._positive.role.value == "import":
                raise StageError("cleanup", cleanup="unverified")

        def fail_import_adapter_exit(host, *args):
            result = original_exit(host, *args)
            if host._positive is not None and host._positive.role.value == "import":
                raise StageError("cleanup", cleanup="unverified")
            return result

        with (
            patch("aes_m1.candidate_native._AttemptReceipt.write", fail_receipt_write),
            patch("aes_m1.candidate_native.Guest.close", fail_import_guest_close),
            patch.object(_FixtureHost, "__exit__", fail_import_adapter_exit),
            self.assertRaises(StageError) as failed,
        ):
            self.transfer()
        self.assertEqual(failed.exception.stage, "capture")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(self.marker.read_bytes(), b"1")

    def test_allocation_callback_interruption_survives_guest_cleanup_failure(self):
        original_write = _AttemptReceipt.write
        original_close = Guest.close
        interruption = KeyboardInterrupt("synthetic allocation callback interruption")

        def interrupt_after_allocation(receipt):
            if receipt.snapshot["guest"]["export"].get("state") == "allocated":
                raise interruption
            original_write(receipt)

        def fail_guest_close(guest):
            allocated = guest._lease is not None
            original_close(guest)
            if allocated and guest._client._positive.role.value == "export":
                raise StageError("cleanup", cleanup="unverified")

        with (
            patch("aes_m1.candidate_native._AttemptReceipt.write", interrupt_after_allocation),
            patch("aes_m1.candidate_native.Guest.close", fail_guest_close),
            self.assertRaises(KeyboardInterrupt) as failed,
        ):
            self.transfer()
        self.assertIs(failed.exception, interruption)
        self.assertIsInstance(failed.exception.__cause__, StageError)
        self.assertEqual(failed.exception.__cause__.cleanup, "unverified")
        self.assertEqual(self.marker.read_bytes(), b"1")

    def test_allocation_receipt_io_failure_keeps_capture_stage_on_cleanup_failure(self):
        original_write = _AttemptReceipt.write
        original_close = Guest.close

        def fail_after_allocation(receipt):
            if receipt.snapshot["guest"]["export"].get("state") == "allocated":
                raise OSError("synthetic allocation receipt write failure")
            original_write(receipt)

        def fail_guest_close(guest):
            allocated = guest._lease is not None
            original_close(guest)
            if allocated and guest._client._positive.role.value == "export":
                raise StageError("cleanup", cleanup="unverified")

        with (
            patch("aes_m1.candidate_native._AttemptReceipt.write", fail_after_allocation),
            patch("aes_m1.candidate_native.Guest.close", fail_guest_close),
            self.assertRaises(StageError) as failed,
        ):
            self.transfer()
        self.assertEqual(failed.exception.stage, "capture")
        self.assertEqual(failed.exception.cleanup, "unverified")
        self.assertEqual(self.state.launches, [])
        self.assertEqual(self.marker.read_bytes(), b"1")
