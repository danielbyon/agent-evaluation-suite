"""Exercise the private Codex ping controller with synthetic Tart operations."""

from contextlib import contextmanager
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch

from aes_m1.codex_artifact import PingManifest
from aes_m1.codex_native import _run_owned_ping
from aes_m1.native_swift import FixtureState, StageError, _IDENTITY, _METADATA
from aes_m1.tart import launch_arguments
from aes_m1.tart_admission import PrebootMatch, StagedBaseMatch
from aes_m1.tart_host import _OwnedTartOps
from test_tart_host import LocalObservationFixture, _synthetic_clone_file


CANDIDATE = "a" * 64
ATTEMPT = "b" * 32
BINARY = b"synthetic codex bytes"
FIXTURE = b"synthetic loopback fixture"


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
    def __init__(self):
        self.returncode = None

    def poll(self):
        return self.returncode

    def send_signal(self, _signal):
        self.returncode = 0

    def wait(self, timeout):
        return self.returncode


class _PingHost(_OwnedTartOps):
    def __init__(self, preboot, receipt, *, state):
        super().__init__(
            preboot, receipt, state=state, spawn=self.spawn,
            clone_file=_synthetic_clone_file,
        )
        self.bad_transfer = False
        self.bad_completion = False
        self.fail_clear_sync = False

    def _guard(self, active):
        if not active and self.fail_clear_sync:
            self.fail_clear_sync = False
            with patch(
                "aes_m1.tart_host.os.fsync",
                side_effect=OSError("synthetic fsync failure"),
            ):
                return super()._guard(active)
        return super()._guard(active)

    def identity(self, path, kind, uid):
        if kind == "socket" and self._child is not None:
            return (3, 4)
        return super().identity(path, kind, uid)

    @staticmethod
    def _anonymous_datagram(fd):
        return fd == 7

    def spawn(self, argv, **kwargs):
        self._state.launches.append(argv[1:])
        return _FakeProcess()

    def _capture(self, argv, _env, _timeout, _limit):
        args = argv[1:]
        if args and args[0] == "exec":
            self._state.operations.append(args)
        if args == ("list", "--source", "local", "--quiet"):
            output = "\n".join(p.name for p in self._base.parent.iterdir()) + "\n"
        elif args == ("delete", self._target.name):
            for name in ("config.json", "disk.img", "nvram.bin"):
                (self._target / name).unlink()
            self._target.rmdir()
            output = ""
        elif args[4] == _IDENTITY:
            output = "Darwin\narm64\n501\n"
        elif args[4] == _METADATA:
            output = "26.6.2\n25G83\nXcode 27.2\n17A1\n27.2\nApple Swift version 6.4.2\n"
        elif self._ping is not None:
            stream = self._ping.stdin_for(args)
            if args in self._ping.operations[:2]:
                self._state.transfers.append((args, stream))
                data = stream.read()
                expected = BINARY if args == self._ping.operations[0] else FIXTURE
                self.assert_bytes(data, expected)
                manifest = self._ping.manifest
                markers = (
                    str(manifest.binary_size), manifest.binary_sha256,
                ) if args == self._ping.operations[0] else (
                    str(manifest.fixture_size), manifest.fixture_sha256,
                )
                output = (
                    self._ping.header + " "
                    + " ".join((args[-3], *markers)) + "\n"
                )
                if self.bad_transfer:
                    output = "unexpected transfer receipt\n"
            elif args == self._ping.operations[2]:
                events = (
                    {"type": "thread.started", "thread_id": "thread-synthetic"},
                    {"type": "turn.started"},
                    {"type": "item.completed", "item": {
                        "id": "item-synthetic", "type": "agent_message",
                        "text": f"AES OK {ATTEMPT}",
                    }},
                    {"type": "turn.completed", "usage": {
                        "input_tokens": 17, "cached_input_tokens": 0,
                        "output_tokens": 4, "reasoning_output_tokens": 0,
                    }},
                )
                lines = [json.dumps(event, separators=(",", ":")) for event in events]
                if self.bad_completion:
                    lines[2] = json.dumps({"type": "turn.failed"})
                output = (
                    f"{self._ping.header} ping 0\nsent resp_{ATTEMPT}\n"
                    + "\n".join(lines) + "\n"
                )
            else:
                raise AssertionError("unexpected fixed ping operation")
        else:
            raise AssertionError("unexpected operation")
        return CompletedProcess(argv, 0, output, "")

    @staticmethod
    def assert_bytes(actual, expected):
        if actual != expected:
            raise AssertionError("wrong fixed input stream")


class CodexNativeTests(LocalObservationFixture):
    def setUp(self):
        super().setUp()
        self.state = FixtureState()
        self.state.launches = []
        self.state.transfers = []
        self.state.operations = []
        self.base_lease = self.state.allocate("aes-m1-trial-" + "c" * 32)
        self.admission = PrebootMatch(
            StagedBaseMatch(self.base_lease, self.workspace, self.base.name),
            self.binary, self.launcher_digest, self.uid,
            self.preboot.directory_identity, self.preboot.base_directory_identity,
            self.digest,
        )

    @contextmanager
    def synthetic_inputs(self, revision=CANDIDATE, attempt=ATTEMPT):
        binary, fixture = io.BytesIO(BINARY), io.BytesIO(FIXTURE)
        manifest = PingManifest(
            revision, attempt, "0.180.0", "d" * 64, len(BINARY),
            hashlib.sha256(BINARY).hexdigest(), len(FIXTURE),
            hashlib.sha256(FIXTURE).hexdigest(),
        )
        try:
            yield manifest, binary, fixture
        finally:
            binary.close()
            fixture.close()

    def run_ping(self, *, bad_transfer=False, bad_completion=False, fail_clear_sync=False):
        captured = {}
        self.last_host = None

        def host_factory(*args, **kwargs):
            host = _PingHost(*args, **kwargs)
            host.bad_transfer = bad_transfer
            host.bad_completion = bad_completion
            host.fail_clear_sync = fail_clear_sync
            captured["host"] = host
            self.last_host = host
            return host

        with (
            patch("aes_m1.codex_native._OwnedTartOps", host_factory),
            patch("aes_m1.tart._DiscardPeer", _FakePeer),
            patch("aes_m1.codex_operations.prepare_ping", self.synthetic_inputs),
        ):
            receipt = _run_owned_ping(
                self.admission, self.receipt, self.state, CANDIDATE, ATTEMPT
            )
        return receipt, captured["host"]

    def test_fixed_ping_uses_two_bound_inputs_then_one_completion(self):
        receipt, host = self.run_ping()
        self.assertEqual(receipt.manifest.candidate, CANDIDATE)
        self.assertEqual(receipt.manifest.attempt, ATTEMPT)
        self.assertEqual(receipt.completion.thread_id, "thread-synthetic")
        self.assertEqual(receipt.completion.message_id, "item-synthetic")
        self.assertEqual(receipt.completion.response_id, f"resp_{ATTEMPT}")
        self.assertEqual([args[-3] for args, _ in self.state.transfers], ["binary", "fixture"])
        self.assertEqual([stream.closed for _, stream in self.state.transfers], [True, True])
        self.assertEqual(
            self.state.operations,
            [
                ("exec", receipt.clone, "/bin/sh", "-c", _IDENTITY),
                ("exec", receipt.clone, "/bin/sh", "-c", _METADATA),
                *host._ping.operations,
            ],
        )
        self.assertEqual(len(self.state.launches), 1)
        launch = self.state.launches[0]
        self.assertEqual(launch, launch_arguments(receipt.clone, 7))
        self.assertFalse(any(arg.startswith("--dir=") for arg in launch))
        self.assertFalse(self.admission.local.lease.name == receipt.clone)
        self.assertEqual(list(self.base.parent.iterdir()), [self.base])
        self.assertEqual(self.workspace.joinpath(".aes-m1-operation.lock").read_bytes(), b"")
        self.assertNotIn(receipt.clone, host._state._leases)
        self.state.require(self.base_lease)

    def test_bad_input_receipt_keeps_workspace_marker_for_reconciliation(self):
        with self.assertRaises(StageError) as error:
            self.run_ping(bad_transfer=True)
        self.assertEqual(error.exception.stage, "provisioning")
        self.assertEqual(error.exception.cleanup, "unverified")
        self.assertEqual(self.workspace.joinpath(".aes-m1-operation.lock").read_bytes(), b"1")
        self.assertEqual(list(self.base.parent.iterdir()), [self.base])
        self.state.require(self.base_lease)

    def test_bad_completion_withholds_receipt_and_keeps_marker(self):
        with self.assertRaises(StageError) as error:
            self.run_ping(bad_completion=True)
        self.assertEqual(error.exception.stage, "receipt")
        self.assertEqual(error.exception.cleanup, "unverified")
        self.assertEqual(self.workspace.joinpath(".aes-m1-operation.lock").read_bytes(), b"1")
        self.assertEqual(list(self.base.parent.iterdir()), [self.base])
        self.state.require(self.base_lease)

    def test_failed_final_sync_keeps_lease_and_marker(self):
        trial = "aes-m1-trial-" + "e" * 32
        with patch("aes_m1.codex_native.secrets.token_hex", return_value="e" * 32):
            with self.assertRaises(StageError) as error:
                self.run_ping(fail_clear_sync=True)
        self.assertEqual(error.exception.stage, "cleanup")
        self.assertEqual(error.exception.cleanup, "unverified")
        self.assertEqual(self.workspace.joinpath(".aes-m1-operation.lock").read_bytes(), b"1")
        self.assertEqual(list(self.base.parent.iterdir()), [self.base])
        self.state.require(self.base_lease)
        self.state.require(self.last_host._ping.lease)
        self.assertIn(trial, self.state._leases)
