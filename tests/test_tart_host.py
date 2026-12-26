"""Synthetic files only; not evidence about the provisioned native image."""

import hashlib
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aes_m1.native_swift import FixtureState, StageError
from aes_m1.tart_admission import VerifiedNativeInputs, _BaseSlotCustody, inspect_preboot
from aes_m1.tart_host import (
    _ExactBaseDiagnostic, _FileStamp, _OwnedHostObservation, _ProvisionedFiles, _diagnose_exact_base,
)


def _fixture_env(workspace):
    return {
        "HOME": "/var/empty", "PATH": "/usr/bin:/bin", "LC_ALL": "C",
        "TART_HOME": str(workspace), "DOCKER_CONFIG": str(workspace / "empty-docker"),
        "TART_NO_AUTO_PRUNE": "1", "TART_CLONE_PRUNE_LIMIT": "0",
    }


def _synthetic_clone_file(source, destination, name):
    # Deliberately bounded fake over tiny synthetic fixture bytes.
    fd = os.open(name, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600, dir_fd=destination)
    try:
        os.write(fd, os.pread(source, 4096, 0))
    finally:
        os.close(fd)


class LocalObservationFixture(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.workspace = root / "state"
        self.base = self.workspace / "vms" / "aes-m1-base-test"
        self.base.mkdir(parents=True, mode=0o700)
        self.workspace.chmod(0o700)
        self.base.parent.chmod(0o700)
        tools = root / "tools"
        tools.mkdir(mode=0o700)
        self.binary = tools / "tart"
        self.binary.write_bytes(b"not a native executable")
        self.binary.chmod(0o700)
        self.manifest = self.workspace / "original-manifest.json"
        self.manifest.write_bytes(b'{"synthetic":true}\n')
        self.files = tuple(self.base / name for name in ("config.json", "disk.img", "nvram.bin"))
        for file in self.files:
            file.write_bytes(b"synthetic content")
            file.chmod(0o600)
        self.uid = os.getuid()
        self.digest = "sha256:" + hashlib.sha256(self.manifest.read_bytes()).hexdigest()
        self.launcher_digest = "sha256:" + hashlib.sha256(self.binary.read_bytes()).hexdigest()
        ident = lambda path: (path.stat().st_dev, path.stat().st_ino)
        self.preboot = SimpleNamespace(
            workspace=self.workspace, directory_identity=ident(self.workspace),
            owner_uid=self.uid, tart_path=self.binary, tart_digest=self.launcher_digest,
            base_directory_identity=ident(self.base), upstream_digest=self.digest,
            local=SimpleNamespace(base_name=self.base.name),
        )
        receipt = _ProvisionedFiles(
            private_root=root, archive_launcher=_FileStamp.from_stat(self.binary.stat()),
            manifest=self.manifest,
            base_files=tuple(_FileStamp.from_stat(file.stat()) for file in self.files),
        )
        self.receipt = receipt
        self.observer = _OwnedHostObservation(self.preboot, receipt)


class ExactBaseDiagnosticTests(LocalObservationFixture):
    def setUp(self):
        super().setUp()
        self.state = FixtureState()
        self.vms = self.base.parent
        self.target = self.vms / "aes-m1-base-absent"
        self.expected = VerifiedNativeInputs(
            lease=self.state.allocate("aes-m1-trial-" + "e" * 32),
            private_parent=self.workspace.parent, workspace=self.workspace,
            owner_uid=self.uid, base_name=self.target.name, upstream_digest=self.digest,
            tart_path=self.binary, tart_digest=self.launcher_digest,
        )
        info = self.vms.stat()
        self.vms_identity = (info.st_dev, info.st_ino)
        self.archive = "sha256:" + "4" * 64
        self.custody = _BaseSlotCustody(
            expected=self.expected, archive_digest=self.archive,
            official_signature_verified=True, operator_provenance_verified=True,
            workspace_identity=self.preboot.directory_identity, vms_identity=self.vms_identity,
            launcher_stamp=self.receipt.archive_launcher,
        )

    def diagnose(self, **changes):
        return _diagnose_exact_base(
            self.state, replace(self.expected, **changes),
            workspace_identity=self.preboot.directory_identity,
            vms_identity=self.vms_identity, launcher_stamp=self.receipt.archive_launcher,
        )

    def assert_preboot_refusal(self, source, stage="native_preflight"):
        with self.assertRaises(StageError) as raised:
            inspect_preboot(self.state, self.expected, self.archive, source)
        self.assertEqual(raised.exception.stage, stage)
        self.assertEqual(raised.exception.cleanup, "not_attempted")
        self.assertIsNone(raised.exception.outcome)

    def test_preboot_reports_only_exact_absence_without_execution_or_grade(self):
        with (
            patch("subprocess.Popen", side_effect=AssertionError),
            patch("socket.socket", side_effect=AssertionError),
            patch("aes_m1.tart_host._OwnedTartOps", side_effect=AssertionError),
            patch("aes_m1.tart_admission.PrebootMatch", side_effect=AssertionError),
        ):
            self.assert_preboot_refusal(self.custody, "provisioning")
            self.assertEqual(list(self.vms.iterdir()), [self.base])
            self.target.mkdir(mode=0o700)
            self.assert_preboot_refusal(self.custody)

    def test_preboot_rejects_unbound_custody_before_lookup(self):
        foreign = FixtureState().allocate(self.expected.lease.name)
        with patch("aes_m1.tart_host._diagnose_exact_base", side_effect=AssertionError):
            for changes in (
                {"expected": replace(self.expected, lease=foreign)},
                {"expected": replace(self.expected, base_name=self.base.name)},
                {"expected": replace(self.expected, upstream_digest=self.archive)},
                {"archive_digest": self.digest},
                {"official_signature_verified": False},
                {"operator_provenance_verified": False},
            ):
                with self.subTest(changes=changes):
                    self.assert_preboot_refusal(replace(self.custody, **changes))
            self.assert_preboot_refusal(None)

    def test_preboot_rejects_changed_custody_and_ambiguous_entry(self):
        for changes in (
            {"workspace_identity": self.vms_identity},
            {"vms_identity": self.custody.workspace_identity},
            {"launcher_stamp": replace(self.custody.launcher_stamp, size=0)},
        ):
            with self.subTest(changes=changes):
                self.assert_preboot_refusal(replace(self.custody, **changes))
        self.target.symlink_to(self.vms / "missing")
        self.assert_preboot_refusal(self.custody)
        self.target.unlink()
        self.binary.unlink()
        self.assert_preboot_refusal(self.custody)

    def test_only_exact_absence_reports_provisioning_without_execution(self):
        with (
            patch("subprocess.Popen", side_effect=AssertionError) as spawn,
            patch("socket.socket", side_effect=AssertionError) as network,
            patch("aes_m1.tart_host._OwnedTartOps", side_effect=AssertionError) as operations,
        ):
            result = self.diagnose()
        self.assertIs(result, _ExactBaseDiagnostic.ABSENT)
        self.assertEqual(result.value, "provisioning")
        spawn.assert_not_called()
        network.assert_not_called()
        operations.assert_not_called()
        self.assertEqual(list(self.vms.iterdir()), [self.base])

    def test_absence_check_reads_only_the_approved_launcher(self):
        decoy = self.vms / "aes-m1-base-decoy"
        decoy.write_bytes(b"synthetic decoy")
        decoy_info = decoy.stat()
        launcher = self.receipt.archive_launcher
        real_read = os.read
        identities = set()
        bytes_read = 0

        def observe_read(fd, size):
            nonlocal bytes_read
            info = os.fstat(fd)
            identities.add((info.st_dev, info.st_ino))
            data = real_read(fd, size)
            bytes_read += len(data)
            return data

        with patch("os.read", side_effect=observe_read):
            self.assertIs(self.diagnose(), _ExactBaseDiagnostic.ABSENT)
        self.assertNotIn((decoy_info.st_dev, decoy_info.st_ino), identities)
        self.assertEqual(identities, {(launcher.device, launcher.inode)})
        self.assertEqual(bytes_read, launcher.size)

    def test_existing_base_file_and_dangling_link_never_prove_absence(self):
        self.assertIs(self.diagnose(base_name=self.base.name), _ExactBaseDiagnostic.UNVERIFIED)
        self.target.touch()
        self.assertIs(self.diagnose(), _ExactBaseDiagnostic.UNVERIFIED)
        self.target.unlink()
        self.target.symlink_to(self.vms / "missing")
        self.assertIs(self.diagnose(), _ExactBaseDiagnostic.UNVERIFIED)

    def test_invalid_inputs_and_missing_launcher_are_refused(self):
        for changes in (
            {"owner_uid": self.uid + 1}, {"base_name": "../other"},
            {"tart_digest": "sha256:" + "0" * 64},
        ):
            with self.subTest(**changes):
                self.assertIs(self.diagnose(**changes), _ExactBaseDiagnostic.UNVERIFIED)
        self.binary.unlink()
        self.assertEqual(self.diagnose().value, "native_preflight")

    def test_released_lease_cannot_observe_a_missing_base(self):
        self.state.release(self.expected.lease)
        self.assertIs(self.diagnose(), _ExactBaseDiagnostic.UNVERIFIED)

    def test_wrong_mode_missing_and_replaced_parent_are_refused(self):
        self.vms.chmod(0o750)
        self.assertIs(self.diagnose(), _ExactBaseDiagnostic.UNVERIFIED)
        self.vms.rename(self.workspace / "old")
        self.assertIs(self.diagnose(), _ExactBaseDiagnostic.UNVERIFIED)
        self.vms.mkdir(mode=0o700)
        self.assertIs(self.diagnose(), _ExactBaseDiagnostic.UNVERIFIED)

    def test_parent_replaced_during_lookup_invalidates_absence(self):
        real_stat = os.stat

        def lookup(name, *args, **kwargs):
            if name == self.target.name:
                self.vms.rename(self.workspace / "old")
                self.vms.mkdir(mode=0o700)
                self.target.mkdir(mode=0o700)
            return real_stat(name, *args, **kwargs)

        with patch("os.stat", side_effect=lookup):
            self.assertIs(self.diagnose(), _ExactBaseDiagnostic.UNVERIFIED)
        self.assertTrue(self.target.is_dir())

    def test_unowned_parent_is_refused(self):
        real_fstat = os.fstat

        def foreign_parent(fd):
            info = real_fstat(fd)
            if (info.st_dev, info.st_ino) == self.vms_identity:
                return SimpleNamespace(
                    st_dev=info.st_dev, st_ino=info.st_ino,
                    st_uid=self.uid + 1, st_mode=info.st_mode,
                )
            return info

        with patch("os.fstat", side_effect=foreign_parent):
            self.assertIs(self.diagnose(), _ExactBaseDiagnostic.UNVERIFIED)

    def test_denied_or_failed_entry_lookup_is_refused(self):
        real_stat = os.stat

        def lookup(name, *args, **kwargs):
            if name == self.target.name:
                raise error
            return real_stat(name, *args, **kwargs)

        for error in (PermissionError(), OSError(), FileNotFoundError()):
            with self.subTest(error=error), patch("os.stat", side_effect=lookup) as observe:
                self.assertIs(self.diagnose(), _ExactBaseDiagnostic.UNVERIFIED)
                self.assertEqual(observe.call_args.args[0], self.target.name)


class LocalObservationTests(LocalObservationFixture):
    def test_missing_synthetic_launcher_is_rejected_before_spawn(self):
        from unittest.mock import Mock

        from aes_m1.native_swift import FixtureState, StageError
        from aes_m1.tart import _LocalTart
        from aes_m1.tart_host import _OwnedTartOps

        state = FixtureState()
        lease = state.allocate("aes-m1-trial-" + "e" * 32)
        self.preboot.local.lease = lease
        spawn = Mock(side_effect=AssertionError("missing launcher must not spawn Tart"))
        host = _OwnedTartOps(self.preboot, self.receipt, state=state, spawn=spawn)
        with host:
            _LocalTart(self.preboot, state, host)
            self.assertTrue(self.observer.launcher_matches(self.binary, self.launcher_digest, self.uid))
            self.binary.unlink()

            with self.assertRaises(StageError) as raised:
                _LocalTart(self.preboot, state, host)

            self.assertEqual(raised.exception.stage, "native_preflight")
            spawn.assert_not_called()

    def test_observes_only_the_verified_exact_launcher_and_base(self):
        self.assertTrue(self.observer.launcher_matches(self.binary, self.launcher_digest, self.uid))
        self.assertEqual(
            self.observer.staged_base_identity(self.base, self.uid),
            (self.preboot.base_directory_identity, self.digest),
        )
        self.assertFalse(self.observer.launcher_matches(self.binary, self.launcher_digest, self.uid + 1))
        self.assertIsNone(self.observer.staged_base_identity(self.base.parent / "other", self.uid))

    def test_refuses_symlink_replacement(self):
        disk = self.files[1]
        moved = disk.with_name("moved")
        disk.rename(moved)
        disk.symlink_to(moved)
        self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))

    def test_refuses_wrong_manifest_even_when_base_stamps_match(self):
        self.manifest.write_bytes(b"wrong manifest")
        self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))

    def test_refuses_workspace_not_private(self):
        self.workspace.chmod(0o750)
        self.assertFalse(self.observer.launcher_matches(self.binary, self.launcher_digest, self.uid))
        self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))

    def test_refuses_same_size_rewrite_and_launcher_replacement(self):
        self.files[0].write_bytes(b"different content")
        self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))
        renamed = self.binary.with_name("previous")
        self.binary.rename(renamed)
        self.binary.write_bytes(renamed.read_bytes())
        self.binary.chmod(0o700)
        self.assertFalse(self.observer.launcher_matches(self.binary, self.launcher_digest, self.uid))

    def test_refuses_overlay_or_saved_state_without_touching_the_three_base_files(self):
        for name in ("overlay.asif", "state.vzvmsave"):
            with self.subTest(name=name):
                flag = self.base / name
                flag.write_bytes(b"synthetic marker")
                self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))
                flag.unlink()
                flag.symlink_to(self.base / "nonexistent-synthetic-target")
                self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))
                flag.unlink()
                flag.mkdir()
                self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))
                flag.rmdir()
        self.assertEqual(
            self.observer.staged_base_identity(self.base, self.uid),
            (self.preboot.base_directory_identity, self.digest),
        )


    def test_clone_only_uses_owned_descriptors_and_never_spawns(self):
        from unittest.mock import Mock
        from aes_m1.tart_host import _OwnedTartOps

        spawn = Mock(side_effect=AssertionError("a clone may not spawn Tart"))
        target = self.base.with_name("aes-m1-trial-" + "d" * 32)
        members = {item.name: item.read_bytes() for item in self.files}
        observed = []

        def clone_file(source, destination, name):
            self.assertEqual(os.read(source, 4096), members[name])
            self.assertEqual(os.fstat(destination).st_ino, target.stat().st_ino)
            _synthetic_clone_file(source, destination, name)
            observed.append(name)

        with _OwnedTartOps(self.preboot, self.receipt, spawn=spawn, clone_file=clone_file) as ops:
            result, allocation = ops.allocate_exact(
                (str(self.binary), "clone", self.base.name, target.name),
                _fixture_env(self.workspace),
                target=target, timeout=10, limit=32,
            )
            self.assertEqual(result.returncode, 0)
            self.assertEqual(allocation, (target.stat().st_dev, target.stat().st_ino))
            self.assertEqual(set(observed), set(members))
            self.assertEqual(members, {item.name: item.read_bytes() for item in target.iterdir()})
        spawn.assert_not_called()

    def test_partial_clone_refuses_to_grant_a_lease_or_fall_back(self):
        import errno
        from unittest.mock import Mock
        from aes_m1.native_swift import StageError
        from aes_m1.tart_host import _OwnedTartOps

        spawn = Mock(side_effect=AssertionError("a clone failure may not spawn Tart"))
        target = self.base.with_name("aes-m1-trial-" + "c" * 32)
        members = {item.name: item.read_bytes() for item in self.files}
        attempted = []

        def clone_file(source, destination, name):
            attempted.append(name)
            if name == "disk.img":
                raise OSError(errno.ENOTSUP, "not a clone-capable volume")
            _synthetic_clone_file(source, destination, name)

        with _OwnedTartOps(self.preboot, self.receipt, spawn=spawn, clone_file=clone_file) as ops:
            with self.assertRaises(StageError) as stopped:
                ops.allocate_exact((str(self.binary), "clone", self.base.name, target.name),
                                   _fixture_env(self.workspace), target=target, timeout=10, limit=32)
            self.assertEqual(stopped.exception.cleanup, "unverified")
            self.assertIsNone(ops._allocated)
        self.assertEqual(members, {item.name: item.read_bytes() for item in self.files})
        self.assertEqual(attempted, ["config.json", "disk.img"])
        self.assertEqual({member.name for member in target.iterdir()}, {"config.json"})
        with self.assertRaises(StageError) as blocked:
            with _OwnedTartOps(self.preboot, self.receipt, spawn=spawn, clone_file=clone_file):
                pass
        self.assertEqual(blocked.exception.cleanup, "unverified")
        spawn.assert_not_called()

    def test_final_allocation_refuses_inconsistent_owned_member_evidence(self):
        from unittest.mock import Mock, patch
        from aes_m1 import tart_host
        from aes_m1.native_swift import StageError

        target = self.base.with_name("aes-m1-trial-" + "e" * 32)
        actual_stable = tart_host._stable
        observations = []

        def synthetic_observation(parent, name, fd, stamp):
            if name == "disk.img" and target.exists() and os.fstat(parent).st_ino == target.stat().st_ino:
                observations.append(stamp)
                # Unit-level inconsistent final observation; no file replacement.
                if len(observations) == 2:
                    return False
            return actual_stable(parent, name, fd, stamp)

        spawn = Mock(side_effect=AssertionError("allocation may not spawn Tart"))
        with tart_host._OwnedTartOps(
            self.preboot, self.receipt, spawn=spawn, clone_file=_synthetic_clone_file,
        ) as ops, patch.object(tart_host, "_stable", side_effect=synthetic_observation):
            with self.assertRaises(StageError) as stopped:
                ops.allocate_exact((str(self.binary), "clone", self.base.name, target.name),
                                   _fixture_env(self.workspace), target=target, timeout=10, limit=32)
            self.assertEqual(stopped.exception.cleanup, "unverified")
            self.assertIsNone(ops._allocated)
        self.assertEqual(len(observations), 2)
        self.assertEqual(observations[0], observations[1])
        self.assertEqual((self.workspace / ".aes-m1-operation.lock").read_bytes(), b"1")
        spawn.assert_not_called()

    def test_final_allocation_refuses_extra_member_in_synthetic_inventory(self):
        from unittest.mock import Mock
        from aes_m1.native_swift import StageError
        from aes_m1.tart_host import _OwnedTartOps

        target = self.base.with_name("aes-m1-trial-" + "2" * 32)
        spawn = Mock(side_effect=AssertionError("allocation may not spawn Tart"))

        def clone_file(source, destination, name):
            _synthetic_clone_file(source, destination, name)
            if name == "nvram.bin":
                _synthetic_clone_file(source, destination, "unrecognized.fixture")

        with _OwnedTartOps(self.preboot, self.receipt, spawn=spawn, clone_file=clone_file) as ops:
            with self.assertRaises(StageError) as stopped:
                ops.allocate_exact((str(self.binary), "clone", self.base.name, target.name),
                                   _fixture_env(self.workspace), target=target, timeout=10, limit=32)
            self.assertEqual(stopped.exception.cleanup, "unverified")
            self.assertIsNone(ops._allocated)
        spawn.assert_not_called()

    def test_operation_lock_and_allowlist_reject_unowned_execution(self):
        from unittest.mock import Mock
        from aes_m1.native_swift import StageError
        from aes_m1.tart_host import _OwnedTartOps

        spawn = Mock()
        a = _OwnedTartOps(self.preboot, self.receipt, spawn=spawn)
        b = _OwnedTartOps(self.preboot, self.receipt, spawn=spawn)
        with a:
            with self.assertRaises(StageError):
                with b:
                    pass
            with self.assertRaises(StageError):
                a.run((str(self.binary), "exec", "someone-else", "/bin/sh"), {}, timeout=1, limit=10)
        spawn.assert_not_called()

    def test_exact_local_clone_and_launch_do_not_grant_replacement_cleanup(self):
        import socket
        from unittest.mock import Mock, patch

        from aes_m1.native_swift import StageError
        from aes_m1.tart import launch_arguments
        from aes_m1.tart_host import _OwnedTartOps

        child = Mock()
        child.poll.return_value = 0
        spawn = Mock(return_value=child)
        target = self.base.with_name("aes-m1-trial-" + "f" * 32)
        ops = _OwnedTartOps(self.preboot, self.receipt, spawn=spawn, clone_file=_synthetic_clone_file)
        env = {
            "HOME": "/var/empty", "PATH": "/usr/bin:/bin", "LC_ALL": "C",
            "TART_HOME": str(self.workspace), "DOCKER_CONFIG": str(self.workspace / "empty-docker"),
            "TART_NO_AUTO_PRUNE": "1", "TART_CLONE_PRUNE_LIMIT": "0",
        }

        with ops, patch.object(ops, "_capture") as capture:
            with self.assertRaises(StageError):
                ops.allocate_exact(
                    (str(self.binary), "clone", "ghcr.io/synthetic/base:tag", target.name),
                    env, target=target, timeout=10, limit=32,
                )
            capture.assert_not_called()
            result, allocation = ops.allocate_exact(
                (str(self.binary), "clone", self.base.name, target.name),
                env, target=target, timeout=10, limit=32,
            )
            self.assertEqual(result.returncode, 0)
            self.assertEqual(allocation, (target.stat().st_dev, target.stat().st_ino))
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as disconnected:
                with self.assertRaises(StageError):
                    ops.launch(
                        (str(self.binary), *launch_arguments(target.name, disconnected.fileno())),
                        env, pass_fds=(disconnected.fileno(),),
                    )
            spawn.assert_not_called()
            first, second = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
            with first, second:
                safe_args = (str(self.binary), *launch_arguments(target.name, first.fileno()))
                ops.launch(safe_args, env, pass_fds=(first.fileno(),))
                self.assertEqual(spawn.call_args.args[0], safe_args)
                self.assertEqual(spawn.call_args.kwargs["pass_fds"], (first.fileno(),))
                self.assertFalse(spawn.call_args.kwargs["shell"])
            target.rename(target.with_name("previous"))
            target.mkdir()
            with self.assertRaises(StageError):
                ops.run((str(self.binary), "delete", target.name), env, timeout=10, limit=32)
            capture.assert_not_called()


    def test_approved_existing_workspace_is_not_derived_from_trial_name(self):
        from dataclasses import replace
        from test_tart_admission import PreStagedEvidenceTests
        from aes_m1.native_swift import StageError
        from aes_m1.tart_admission import inspect_preboot

        source = PreStagedEvidenceTests()
        source.setUp()
        expected = replace(
            source.expected, workspace=source.expected.private_parent / "state",
        )
        source.observation = replace(
            source.observation,
            staged=replace(source.receipt, workspace=expected.workspace),
            base_directory_identity=(10, 42),
            observed_manifest_digest=expected.upstream_digest,
        )
        match = inspect_preboot(source.state, expected, source.archive, source)
        self.assertEqual(match.workspace, expected.workspace)
        denied = replace(expected, workspace=expected.private_parent / ".tart")
        with self.assertRaises(StageError):
            inspect_preboot(source.state, denied, source.archive, source)

    def test_unreaped_mutating_child_blocks_next_workspace_lease(self):
        import subprocess
        from unittest.mock import Mock, patch
        from aes_m1.native_swift import StageError
        from aes_m1.tart_host import _OwnedTartOps

        child = Mock()
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired(("delete",), 1)
        ops = _OwnedTartOps(self.preboot, self.receipt, spawn=Mock(return_value=child),
                             clone_file=_synthetic_clone_file)
        target = self.base.with_name("aes-m1-trial-" + "a" * 32)
        env = {
            "HOME": "/var/empty", "PATH": "/usr/bin:/bin", "LC_ALL": "C",
            "TART_HOME": str(self.workspace), "DOCKER_CONFIG": str(self.workspace / "empty-docker"),
            "TART_NO_AUTO_PRUNE": "1", "TART_CLONE_PRUNE_LIMIT": "0",
        }
        with ops:
            ops.allocate_exact((str(self.binary), "clone", self.base.name, target.name),
                               env, target=target, timeout=10, limit=32)
            with patch("aes_m1.tart_host.selectors.DefaultSelector", side_effect=OSError):
                with self.assertRaises(OSError) as primary:
                    ops.run((str(self.binary), "delete", target.name), env, timeout=10, limit=32)
                self.assertTrue(any("TimeoutExpired" in note for note in primary.exception.__notes__))
        self.assertEqual(child.kill.call_count, 1)
        with self.assertRaises(StageError):
            with _OwnedTartOps(self.preboot, self.receipt, spawn=Mock()):
                pass

    def test_capture_reap_failure_preserves_keyboard_interrupt_and_workspace_hold(self):
        from unittest.mock import Mock, patch
        from aes_m1.native_swift import StageError
        from aes_m1.tart_host import _OwnedTartOps

        child = Mock()
        child.stdout = Mock()
        ops = _OwnedTartOps(self.preboot, self.receipt, spawn=Mock(return_value=child))
        interruption = KeyboardInterrupt("synthetic capture interruption")
        reap_failure = OSError("synthetic reap failure")
        env = _fixture_env(self.workspace)
        command = (str(self.binary), "list", "--source", "local", "--quiet")

        with ops:
            ops._guard(True)
            with (
                patch.object(ops, "_reap", side_effect=reap_failure),
                patch("aes_m1.tart_host.selectors.DefaultSelector", side_effect=interruption),
            ):
                with self.assertRaises(KeyboardInterrupt) as propagated:
                    ops.run(command, env, timeout=1, limit=32)

            self.assertIs(propagated.exception, interruption)
            self.assertTrue(any("OSError" in note for note in interruption.__notes__))
            self.assertTrue(ops._tainted)
            self.assertIs(ops._inflight, child)
            self.assertEqual(os.pread(ops._lock, 1, 0), b"1")

        self.assertEqual((self.workspace / ".aes-m1-operation.lock").read_bytes(), b"1")
        with self.assertRaises(StageError) as held:
            with _OwnedTartOps(self.preboot, self.receipt, spawn=Mock()):
                pass
        self.assertEqual(held.exception.cleanup, "unverified")

    def test_capture_reap_failure_preserves_primary_stage_error(self):
        import subprocess
        from unittest.mock import Mock, patch
        from aes_m1.native_swift import StageError
        from aes_m1.tart_host import _OwnedTartOps

        child = Mock()
        child.stdout = Mock()
        ops = _OwnedTartOps(self.preboot, self.receipt, spawn=Mock(return_value=child))
        primary = StageError("capture", outcome="synthetic-outcome")
        env = _fixture_env(self.workspace)
        command = (str(self.binary), "list", "--source", "local", "--quiet")

        with ops:
            with (
                patch.object(ops, "_reap", side_effect=subprocess.SubprocessError("synthetic reap failure")),
                patch("aes_m1.tart_host.selectors.DefaultSelector", side_effect=primary),
            ):
                with self.assertRaises(StageError) as propagated:
                    ops.run(command, env, timeout=1, limit=32)

        self.assertIs(propagated.exception, primary)
        self.assertEqual(propagated.exception.stage, "capture")
        self.assertEqual(propagated.exception.cleanup, "unverified")
        self.assertEqual(propagated.exception.outcome, "synthetic-outcome")
        self.assertTrue(any("SubprocessError" in note for note in primary.__notes__))
        self.assertTrue(ops._tainted)
        self.assertIs(ops._inflight, child)

    def test_capture_without_primary_keeps_transport_cleanup_classification(self):
        from unittest.mock import MagicMock, Mock, patch
        from aes_m1.native_swift import StageError
        from aes_m1.tart_host import _OwnedTartOps

        selector = MagicMock()
        selector.__enter__.return_value = selector
        selector.__exit__.return_value = False
        selector.select.return_value = [object()]
        child = Mock()
        child.stdout = Mock()
        child.stdout.fileno.return_value = -123
        child.poll.return_value = 0
        child.wait.return_value = 0
        ops = _OwnedTartOps(self.preboot, self.receipt, spawn=Mock(return_value=child))
        reap_failure = OSError("synthetic reap failure")
        close_failure = OSError("synthetic stdout close failure")
        env = _fixture_env(self.workspace)
        command = (str(self.binary), "list", "--source", "local", "--quiet")
        real_read = os.read

        def read_child_output(fd, size):
            if fd == -123:
                return b""
            return real_read(fd, size)

        with ops:
            ops._guard(True)
            with (
                patch.object(ops, "_reap", side_effect=reap_failure),
                patch.object(child.stdout, "close", side_effect=close_failure),
                patch("aes_m1.tart_host.selectors.DefaultSelector", return_value=selector),
                patch("aes_m1.tart_host.os.read", side_effect=read_child_output),
                patch("aes_m1.tart_host.time.monotonic", return_value=10.0),
            ):
                with self.assertRaises(StageError) as failed:
                    ops.run(command, env, timeout=1, limit=32)

            self.assertEqual(failed.exception.stage, "transport")
            self.assertEqual(failed.exception.cleanup, "unverified")
            self.assertIs(failed.exception.__cause__, reap_failure)
            self.assertTrue(any("stdout close also failed (OSError)" in note
                                for note in failed.exception.__notes__))
            self.assertTrue(ops._tainted)
            self.assertIs(ops._inflight, child)
            self.assertEqual(os.pread(ops._lock, 1, 0), b"1")

        self.assertEqual((self.workspace / ".aes-m1-operation.lock").read_bytes(), b"1")

    def test_capture_success_reaps_child_and_clears_unresolved_handle(self):
        from unittest.mock import MagicMock, Mock, patch
        from aes_m1.tart_host import _OwnedTartOps

        selector = MagicMock()
        selector.__enter__.return_value = selector
        selector.__exit__.return_value = False
        selector.select.return_value = [object()]
        child = Mock()
        child.stdout = Mock()
        child.stdout.fileno.return_value = -123
        child.poll.return_value = 0
        child.wait.return_value = 0
        ops = _OwnedTartOps(self.preboot, self.receipt, spawn=Mock(return_value=child))
        env = _fixture_env(self.workspace)
        command = (str(self.binary), "list", "--source", "local", "--quiet")
        real_read = os.read

        def read_child_output(fd, size):
            if fd == -123:
                return b""
            return real_read(fd, size)

        with ops:
            with (
                patch("aes_m1.tart_host.selectors.DefaultSelector", return_value=selector),
                patch("aes_m1.tart_host.os.read", side_effect=read_child_output),
                patch("aes_m1.tart_host.time.monotonic", return_value=10.0),
            ):
                result = ops.run(command, env, timeout=1, limit=32)

        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertFalse(ops._tainted)
        self.assertIsNone(ops._inflight)
        child.poll.assert_called_once_with()

    def _synthetic_guest_capture(self):
        from unittest.mock import Mock
        from aes_m1.native_swift import FixtureState
        from aes_m1.tart_host import _OwnedTartOps

        state = FixtureState()
        trial = "aes-m1-trial-" + "a" * 32
        lease = state.allocate(trial)
        self.preboot.local.lease = lease
        child = Mock()
        child.stdout = Mock()
        host = _OwnedTartOps(self.preboot, self.receipt, state=state, spawn=Mock(return_value=child))
        return state, host, trial, child

    def test_guest_stage_retains_unverified_cleanup_after_oserror_and_reap_failure(self):
        import subprocess
        from unittest.mock import patch
        from aes_m1.native_swift import Guest, StageError, _TART_REAP_CLEANUP_ATTRIBUTE
        from aes_m1.tart import _LocalTart

        state, host, trial, child = self._synthetic_guest_capture()
        primary = OSError("synthetic capture failure")
        reap_failure = subprocess.SubprocessError("synthetic reap failure")
        close_failure = OSError("synthetic stdout close failure")

        with host:
            guest = Guest(_LocalTart(self.preboot, state, host), self.preboot.local.base_name, trial)
            host._guard(True)
            with (
                patch.object(host, "_reap", side_effect=reap_failure),
                patch.object(child.stdout, "close", side_effect=close_failure),
                patch("aes_m1.tart_host.selectors.DefaultSelector", side_effect=primary),
            ):
                with self.assertRaises(StageError) as failed:
                    guest.start()

            self.assertEqual(failed.exception.stage, "provisioning")
            self.assertEqual(failed.exception.cleanup, "unverified")
            self.assertIs(failed.exception.__cause__, primary)
            self.assertEqual(getattr(primary, _TART_REAP_CLEANUP_ATTRIBUTE), "unverified")
            self.assertTrue(any("stdout close also failed (OSError)" in note
                                for note in primary.__notes__))
            self.assertTrue(host._tainted)
            self.assertIs(host._inflight, child)
            self.assertIsNone(host._child)
            self.assertEqual(os.pread(host._lock, 1, 0), b"1")

        self.assertEqual((self.workspace / ".aes-m1-operation.lock").read_bytes(), b"1")

    def test_guest_stage_retains_unverified_cleanup_after_timeout_and_reap_failure(self):
        import subprocess
        from unittest.mock import patch
        from aes_m1.native_swift import Guest, StageError, _TART_REAP_CLEANUP_ATTRIBUTE
        from aes_m1.tart import _LocalTart

        state, host, trial, child = self._synthetic_guest_capture()
        primary = subprocess.TimeoutExpired(("synthetic-capture",), 1)
        reap_failure = OSError("synthetic reap failure")

        with host:
            guest = Guest(_LocalTart(self.preboot, state, host), self.preboot.local.base_name, trial)
            host._guard(True)
            with (
                patch.object(host, "_reap", side_effect=reap_failure),
                patch("aes_m1.tart_host.selectors.DefaultSelector", side_effect=primary),
            ):
                with self.assertRaises(StageError) as failed:
                    guest.start()

            self.assertEqual(failed.exception.stage, "provisioning")
            self.assertEqual(failed.exception.cleanup, "unverified")
            self.assertIs(failed.exception.__cause__, primary)
            self.assertEqual(getattr(primary, _TART_REAP_CLEANUP_ATTRIBUTE), "unverified")
            self.assertTrue(host._tainted)
            self.assertIs(host._inflight, child)
            self.assertIsNone(host._child)
            self.assertEqual(os.pread(host._lock, 1, 0), b"1")

        self.assertEqual((self.workspace / ".aes-m1-operation.lock").read_bytes(), b"1")

    def test_guest_stage_keeps_close_only_failure_on_existing_path(self):
        from unittest.mock import MagicMock, patch
        from aes_m1.native_swift import Guest, StageError
        from aes_m1.tart import _LocalTart

        state, host, trial, child = self._synthetic_guest_capture()
        child.stdout.fileno.return_value = -123
        child.poll.return_value = 0
        child.wait.return_value = 0
        close_failure = OSError("synthetic stdout close failure")
        selector = MagicMock()
        selector.__enter__.return_value = selector
        selector.__exit__.return_value = False
        selector.select.return_value = [object()]
        real_read = os.read

        def read_child_output(fd, size):
            if fd == -123:
                return b""
            return real_read(fd, size)

        with host:
            guest = Guest(_LocalTart(self.preboot, state, host), self.preboot.local.base_name, trial)
            with (
                patch.object(child.stdout, "close", side_effect=close_failure),
                patch("aes_m1.tart_host.selectors.DefaultSelector", return_value=selector),
                patch("aes_m1.tart_host.os.read", side_effect=read_child_output),
                patch("aes_m1.tart_host.time.monotonic", return_value=10.0),
            ):
                with self.assertRaises(StageError) as failed:
                    guest.start()

        self.assertEqual(failed.exception.stage, "provisioning")
        self.assertIsNone(failed.exception.cleanup)
        self.assertIs(failed.exception.__cause__, close_failure)
        self.assertFalse(host._tainted)
        self.assertIsNone(host._inflight)
        self.assertIsNone(host._child)

    def test_guest_stage_does_not_claim_unverified_cleanup_when_reap_succeeds(self):
        from unittest.mock import patch
        from aes_m1.native_swift import Guest, StageError, _TART_REAP_CLEANUP_ATTRIBUTE
        from aes_m1.tart import _LocalTart

        state, host, trial, child = self._synthetic_guest_capture()
        primary = OSError("synthetic capture failure")
        close_failure = OSError("synthetic stdout close failure")
        child.poll.return_value = 0

        with host:
            guest = Guest(_LocalTart(self.preboot, state, host), self.preboot.local.base_name, trial)
            with (
                patch.object(child.stdout, "close", side_effect=close_failure) as close_call,
                patch("aes_m1.tart_host.selectors.DefaultSelector", side_effect=primary),
            ):
                with self.assertRaises(StageError) as failed:
                    guest.start()

        self.assertEqual(failed.exception.stage, "provisioning")
        self.assertIsNone(failed.exception.cleanup)
        self.assertIs(failed.exception.__cause__, primary)
        self.assertTrue(any("stdout close also failed (OSError)" in note for note in primary.__notes__))
        self.assertFalse(hasattr(primary, _TART_REAP_CLEANUP_ATTRIBUTE))
        self.assertFalse(host._tainted)
        self.assertIsNone(host._inflight)
        self.assertIsNone(host._child)
        child.poll.assert_called_once_with()
        close_call.assert_called_once_with()

    def test_guest_reap_interruption_reports_unverified_cleanup_and_capture_context(self):
        from unittest.mock import patch
        from aes_m1.native_swift import Guest, _TART_REAP_CLEANUP_ATTRIBUTE
        from aes_m1.tart import _LocalTart

        state, host, trial, child = self._synthetic_guest_capture()
        primary = OSError("synthetic capture failure")
        reap_interruption = KeyboardInterrupt("synthetic reap interruption")

        with host:
            guest = Guest(_LocalTart(self.preboot, state, host), self.preboot.local.base_name, trial)
            host._guard(True)
            with (
                patch.object(host, "_reap", side_effect=reap_interruption),
                patch("aes_m1.tart_host.selectors.DefaultSelector", side_effect=primary),
            ):
                with self.assertRaises(KeyboardInterrupt) as interrupted:
                    guest.start()

            self.assertIs(interrupted.exception, reap_interruption)
            self.assertEqual(reap_interruption.stage, "provisioning")
            self.assertEqual(reap_interruption.cleanup, "unverified")
            self.assertEqual(getattr(reap_interruption, _TART_REAP_CLEANUP_ATTRIBUTE), "unverified")
            self.assertIs(reap_interruption.__context__, primary)
            self.assertEqual(getattr(primary, _TART_REAP_CLEANUP_ATTRIBUTE), "unverified")
            self.assertTrue(host._tainted)
            self.assertIs(host._inflight, child)
            self.assertIsNone(host._child)
            self.assertEqual(os.pread(host._lock, 1, 0), b"1")

        self.assertEqual((self.workspace / ".aes-m1-operation.lock").read_bytes(), b"1")

    def test_workspace_stays_marked_until_exact_clone_deletion_and_absence(self):
        import subprocess
        from unittest.mock import Mock, patch
        from aes_m1.native_swift import StageError
        from aes_m1.tart_host import _OwnedTartOps

        target = self.base.with_name("aes-m1-trial-" + "b" * 32)
        marker = self.workspace / ".aes-m1-operation.lock"
        env = {
            "HOME": "/var/empty", "PATH": "/usr/bin:/bin", "LC_ALL": "C",
            "TART_HOME": str(self.workspace), "DOCKER_CONFIG": str(self.workspace / "empty-docker"),
            "TART_NO_AUTO_PRUNE": "1", "TART_CLONE_PRUNE_LIMIT": "0",
        }

        def mutate(argv, *unused):
            self.assertEqual(marker.read_bytes(), b"1")
            self.assertEqual(argv[1], "delete")
            for member in target.iterdir():
                member.unlink()
            target.rmdir()
            return subprocess.CompletedProcess(argv, 0, "", "")

        ops = _OwnedTartOps(self.preboot, self.receipt, spawn=Mock(), clone_file=_synthetic_clone_file)
        with ops, patch.object(ops, "_capture", side_effect=mutate):
            ops.allocate_exact(
                (str(self.binary), "clone", self.base.name, target.name),
                env, target=target, timeout=10, limit=32,
            )
            self.assertEqual(marker.read_bytes(), b"1")
            ops.run((str(self.binary), "delete", target.name), env, timeout=10, limit=32)
            self.assertEqual(marker.read_bytes(), b"")
        with _OwnedTartOps(self.preboot, self.receipt, spawn=Mock(), clone_file=_synthetic_clone_file):
            pass

        ops = _OwnedTartOps(self.preboot, self.receipt, spawn=Mock(), clone_file=_synthetic_clone_file)
        with ops, patch.object(ops, "_capture", side_effect=mutate):
            ops.allocate_exact(
                (str(self.binary), "clone", self.base.name, target.name),
                env, target=target, timeout=10, limit=32,
            )
            # Even a nominal success cannot clear the marker if the exact
            # checked target remains after the delete process has exited.
            with patch.object(ops, "_capture", return_value=subprocess.CompletedProcess((), 0, "", "")):
                with self.assertRaises(StageError) as failed:
                    ops.run((str(self.binary), "delete", target.name), env, timeout=10, limit=32)
            self.assertEqual(failed.exception.cleanup, "unverified")
            self.assertEqual(marker.read_bytes(), b"1")
        with self.assertRaises(StageError) as cm:
            with _OwnedTartOps(self.preboot, self.receipt, spawn=Mock(), clone_file=_synthetic_clone_file):
                pass
        self.assertEqual(cm.exception.cleanup, "unverified")

    def workspace_root_observer(self):
        from dataclasses import replace

        launcher = self.workspace / "tart"
        launcher.write_bytes(self.binary.read_bytes())
        launcher.chmod(0o700)
        self.preboot.tart_path = launcher
        self.receipt = replace(
            self.receipt, private_root=self.workspace,
            archive_launcher=_FileStamp.from_stat(launcher.stat()),
        )
        return _OwnedHostObservation(self.preboot, self.receipt), launcher

    def test_same_private_directory_can_be_root_and_workspace(self):
        observer, launcher = self.workspace_root_observer()
        self.assertTrue(observer.launcher_matches(launcher, self.launcher_digest, self.uid))
        self.assertEqual(
            observer.staged_base_identity(self.base, self.uid),
            (self.preboot.base_directory_identity, self.digest),
        )
        self.assertFalse(observer.launcher_matches(launcher, self.launcher_digest, self.uid + 1))
        self.workspace.chmod(0o750)
        self.assertFalse(observer.launcher_matches(launcher, self.launcher_digest, self.uid))
        self.assertIsNone(observer.staged_base_identity(self.base, self.uid))

    def test_same_root_requires_strict_descendants_and_matching_open_identity(self):
        from dataclasses import replace
        from unittest.mock import patch

        import aes_m1.tart_host as module

        observer, launcher = self.workspace_root_observer()
        sibling = self.workspace.parent / "sibling"
        sibling.mkdir(mode=0o700)
        outside_manifest = sibling / "original-manifest.json"
        outside_manifest.write_bytes(self.manifest.read_bytes())
        outside = _OwnedHostObservation(self.preboot, replace(self.receipt, manifest=outside_manifest))
        self.assertIsNone(outside.staged_base_identity(self.base, self.uid))

        outside = _OwnedHostObservation(self.preboot, replace(self.receipt, private_root=sibling))
        self.assertFalse(outside.launcher_matches(launcher, self.launcher_digest, self.uid))
        self.preboot.tart_path = self.binary
        self.assertFalse(observer.launcher_matches(self.binary, self.launcher_digest, self.uid))
        self.preboot.tart_path = launcher

        actual_directory = module._directory
        with patch.object(module, "_directory", side_effect=[
            actual_directory(sibling), actual_directory(self.workspace),
        ]):
            self.assertFalse(observer.launcher_matches(launcher, self.launcher_digest, self.uid))
