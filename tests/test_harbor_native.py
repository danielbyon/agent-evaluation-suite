"""Run the real pinned Harbor orchestration over the fake local client, if available."""

import asyncio
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from aes_m1.native_swift import (
    Control, FixtureState, Guest, StageError, _IDENTITY, _METADATA, fixture_driver,
)
from aes_m1.tart import TART_REVISION, TART_VERSION, _LocalTart
from aes_m1.tart_admission import (
    ObservedPreStagedBase, PreStagedEvidenceSource, StagedBaseReceipt, VerifiedNativeInputs,
    inspect_preboot,
)
from aes_m1.tart_host import _OwnedTartOps
from test_native_swift import BASE, TRIAL, IDENTITY, METADATA, FakeTart
from test_tart_host import LocalObservationFixture, _synthetic_clone_file


@unittest.skipUnless(find_spec("harbor"), "pinned Harbor runtime is not installed locally")
class HarborNativeTests(unittest.TestCase):
    def test_pinned_harbor_trial_runs_the_verified_fixture_and_cleans_the_guest(self):
        from aes_m1.harbor import run_harbor_control

        for control, output, reward in (
            (Control.SUCCESS, "compiled", 1),
            (Control.TYPE_ERROR, "compiler_rejected", 0),
        ):
            with self.subTest(control=control), TemporaryDirectory() as directory:
                tart = FakeTart()
                tart.build_result = output, 0
                observation = asyncio.run(
                    run_harbor_control(Guest(tart, BASE, TRIAL), Path(directory), control)
                )
                self.assertEqual(observation.receipt.reward, reward)
                self.assertEqual(tart.vms, {BASE})
                self.assertEqual(list(Path(directory).iterdir()), [])


@unittest.skipUnless(find_spec("harbor"), "pinned Harbor runtime is not installed locally")
class HarborWorkerCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def _cancel_twice(self, worker_error=None):
        from aes_m1.harbor import _blocking

        started = asyncio.Event()
        release = asyncio.Event()
        finished = asyncio.Event()

        async def inert_worker(_operation):
            started.set()
            await release.wait()
            finished.set()
            if worker_error is not None:
                raise worker_error
            return 7

        with patch("aes_m1.harbor.asyncio.to_thread", side_effect=inert_worker):
            outer = asyncio.create_task(_blocking(lambda: None))
            await started.wait()
            try:
                outer.cancel("original cancellation")
                await asyncio.sleep(0)
                outer.cancel("later cancellation")
                await asyncio.sleep(0)
                self.assertFalse(outer.done(), "the lifecycle escaped before the worker finished")
                self.assertFalse(finished.is_set())
                release.set()
                if worker_error is None:
                    with self.assertRaisesRegex(asyncio.CancelledError, "original cancellation"):
                        await outer
                else:
                    with self.assertRaises(StageError) as stopped:
                        await outer
                    self.assertIs(stopped.exception, worker_error)
                    self.assertEqual(stopped.exception.cleanup, "unverified")
                self.assertTrue(finished.is_set())
            finally:
                release.set()
                await asyncio.gather(outer, return_exceptions=True)

    async def test_repeated_cancellation_waits_for_worker_then_propagates_original(self):
        await self._cancel_twice()

    async def test_repeated_cancellation_cannot_hide_worker_cleanup_uncertainty(self):
        await self._cancel_twice(StageError("cleanup", cleanup="unverified"))


@unittest.skipUnless(find_spec("harbor"), "pinned Harbor runtime is not installed locally")
class HarborStopLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def _interrupted_stop(self, *, cleanup_error=None):
        from aes_m1.harbor import Trial, _binding, run_harbor_control
        from aes_m1.native_swift import Receipt

        waiting = asyncio.Event()
        release = asyncio.Event()
        finished = asyncio.Event()
        guest = Mock()
        guest.run.return_value = Receipt(outcome="compiled", identity={})
        guest.close.side_effect = cleanup_error
        original_stop = Trial._stop_agent_environment
        interrupted = False

        async def interrupt_harbor_stop(trial):
            nonlocal interrupted
            # Queue cancellation before Harbor constructs/schedules its stop
            # awaitable. The pinned Harbor stop/finalize implementation is real.
            if not interrupted:
                interrupted = True
                self.assertFalse(waiting.is_set())
                asyncio.current_task().cancel("Harbor stop waiter")
            await original_stop(trial)

        async def inert_thread(operation):
            if operation is not guest.close:
                return operation()
            waiting.set()
            await release.wait()
            try:
                return operation()
            finally:
                finished.set()

        with TemporaryDirectory() as scratch, patch.object(
            Trial, "_stop_agent_environment", interrupt_harbor_stop,
        ), patch("aes_m1.harbor.asyncio.to_thread", side_effect=inert_thread):
            parent = Path(scratch)
            outer = asyncio.create_task(run_harbor_control(guest, parent, Control.SUCCESS))
            try:
                await asyncio.wait_for(waiting.wait(), timeout=2)
                self.assertFalse(outer.done(), "Harbor returned before owned stop finished")
                self.assertTrue(list(parent.iterdir()), "scratch released while stop was pending")
                outer.cancel("first outer drain cancellation")
                await asyncio.sleep(0)
                outer.cancel("second outer drain cancellation")
                await asyncio.sleep(0)
                self.assertFalse(outer.done())
                self.assertFalse(finished.is_set())
                release.set()
                if cleanup_error is None:
                    with self.assertRaisesRegex(asyncio.CancelledError, "first outer drain"):
                        await outer
                else:
                    with self.assertRaises(StageError) as refused:
                        await outer
                    self.assertIs(refused.exception, cleanup_error)
                    self.assertEqual(refused.exception.cleanup, "unverified")
                self.assertTrue(finished.is_set())
                guest.close.assert_called_once_with()
                self.assertFalse(list(parent.iterdir()))
                self.assertIsNone(_binding.get())
            finally:
                release.set()
                await asyncio.gather(outer, return_exceptions=True)

    async def test_harbor_early_stop_cancellation_keeps_owned_stop_in_scope(self):
        await self._interrupted_stop()

    async def test_harbor_early_stop_cancellation_preserves_cleanup_uncertainty(self):
        await self._interrupted_stop(cleanup_error=StageError("cleanup", cleanup="unverified"))

    async def test_started_lifecycle_without_stop_witness_refuses_result_without_retry(self):
        from aes_m1.harbor import Trial, run_harbor_control
        from aes_m1.native_swift import Receipt

        guest = Mock()
        guest.run.return_value = Receipt(outcome="compiled", identity={})
        with TemporaryDirectory() as scratch, patch.object(Trial, "_stop_agent_environment"):
            with self.assertRaises(StageError) as refused:
                await run_harbor_control(guest, Path(scratch), Control.SUCCESS)
            self.assertEqual(refused.exception.stage, "cleanup")
            self.assertEqual(refused.exception.cleanup, "unverified")
            self.assertEqual(list(Path(scratch).iterdir()), [])
        guest.start.assert_called_once_with()
        guest.close.assert_not_called()


@unittest.skipUnless(find_spec("harbor"), "pinned Harbor runtime is not installed locally")
class OwnedHostHarborTests(LocalObservationFixture):
    def setUp(self):
        super().setUp()
        self.state = FixtureState()
        self.reservation = self.state.allocate("aes-m1-trial-" + "0" * 32)
        self.scratch = self.workspace / "scratch"
        self.scratch.mkdir(mode=0o700)
        self.archive = "sha256:" + "a" * 64
        self.expected = VerifiedNativeInputs(
            self.reservation, self.binary, self.launcher_digest, self.digest,
            self.workspace.parent, self.uid, self.base.name, workspace=self.workspace,
        )
        self.observed = ObservedPreStagedBase(
            staged=StagedBaseReceipt(
                self.reservation, self.binary, TART_VERSION, TART_REVISION, self.launcher_digest,
                self.digest, self.workspace, self.uid, 0o700, self.base.name, None, None, False, True,
            ),
            allocation=self.reservation, directory_identity=self.preboot.directory_identity,
            official_signature_verified=True, archive_digest=self.archive,
            operator_provenance_verified=True,
            base_directory_identity=self.preboot.base_directory_identity,
            observed_manifest_digest=self.digest,
        )
        self.source = Mock(spec=PreStagedEvidenceSource)
        self.source.inspect.return_value = self.observed
        self.calls = []
        self.spawn = Mock()

    def run_control(self, control, trial_name, *, leave_clone=False):
        from aes_m1.harbor import run_harbor_control

        preboot = inspect_preboot(self.state, self.expected, self.archive, self.source)
        child = Mock()
        child.poll.return_value = None

        def wait(*, timeout):
            child.poll.return_value = 0
            return 0

        child.wait.side_effect = wait
        self.spawn.return_value = child
        def clone_file(source, destination, name):
            if name == "disk.img":
                self.calls.append(("clone", (self.base.name, trial_name)))
            _synthetic_clone_file(source, destination, name)

        host = _OwnedTartOps(preboot, self.receipt, state=self.state, spawn=self.spawn,
                             clone_file=clone_file)
        target = self.base.parent / trial_name
        original_identity = host.identity

        def identity(path, kind, uid):
            if path == target / "control.sock" and kind == "socket" and self.spawn.called:
                return (91, 42)
            return original_identity(path, kind, uid)

        def capture(argv, _env, _timeout, _limit):
            operation, *args = argv[1:]
            self.calls.append((operation, tuple(args)))
            output = ""
            if operation == "list":
                output = self.base.name + "\n" + (trial_name + "\n" if target.exists() else "")
            elif operation == "exec":
                self.assertEqual(args[:3], [trial_name, "/bin/sh", "-c"])
                if args[3] in (_IDENTITY, _METADATA):
                    output = IDENTITY if args[3] == _IDENTITY else METADATA
                else:
                    self.assertEqual(args[3], fixture_driver())
                    self.assertEqual(args[6], control)
                    outcome = "compiled" if control is Control.SUCCESS else "compiler_rejected"
                    output = f"AES-M1 {args[5]} {outcome}\n"
            elif operation == "delete":
                self.assertEqual(args, [trial_name])
                if not leave_clone:
                    for file in self.files:
                        (target / file.name).unlink()
                    target.rmdir()
            else:
                self.fail(f"unexpected synthetic operation: {operation}")
            return subprocess.CompletedProcess(argv, 0, output, "")

        with host, patch.object(host, "_capture", side_effect=capture), patch.object(
            host, "identity", side_effect=identity,
        ):
            return asyncio.run(
                run_harbor_control(Guest(_LocalTart(preboot, self.state, host), self.base.name, trial_name),
                                   self.scratch, control)
            )

    def test_two_serial_fixed_controls_both_require_owned_cleanup(self):
        names = ["aes-m1-trial-" + digit * 32 for digit in ("1", "2")]
        observed = [self.run_control(control, name) for control, name in zip(Control, names, strict=True)]
        self.assertEqual([item.receipt.reward for item in observed], [1, 0])
        self.assertEqual([item.receipt.cleanup for item in observed], ["verified", "verified"])
        self.assertEqual(len({item.trial_id for item in observed}), 2)
        self.assertEqual(self.spawn.call_count, 2)
        self.assertEqual(
            [item for item in self.calls if item[0] in ("clone", "delete")],
            [(operation, args) for name in names for operation, args in (
                ("clone", (self.base.name, name)), ("delete", (name,)),
            )],
        )
        self.assertEqual(list(self.base.parent.iterdir()), [self.base])
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_missing_custody_refuses_before_any_process(self):
        self.source.inspect.return_value = replace(self.observed, allocation=None)
        with self.assertRaisesRegex(StageError, "native_preflight"):
            self.run_control(Control.SUCCESS, "aes-m1-trial-" + "1" * 32)
        self.spawn.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_unverified_cleanup_blocks_next_control_before_any_process(self):
        first = "aes-m1-trial-" + "1" * 32
        with self.assertRaisesRegex(StageError, "cleanup") as err:
            self.run_control(Control.SUCCESS, first, leave_clone=True)
        self.assertEqual(err.exception.cleanup, "unverified")
        before = self.calls.copy()
        with self.assertRaisesRegex(StageError, "native_preflight") as err:
            self.run_control(Control.TYPE_ERROR, "aes-m1-trial-" + "2" * 32)
        self.assertEqual(err.exception.cleanup, "unverified")
        self.assertEqual(self.spawn.call_count, 1)
        self.assertEqual(self.calls, before)
        self.assertTrue((self.base.parent / first).is_dir())
