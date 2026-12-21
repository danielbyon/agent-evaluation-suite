from __future__ import annotations

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from aes_m1.native_swift import FixtureLease, FixtureState, StageError
from aes_m1.tart import admit_real_tart, clone_arguments, launch_arguments, owned_arguments

BASE = "aes-m1-base-ready"
TRIAL = "aes-m1-trial-" + "d" * 32


class TransportTests(unittest.TestCase):
    def test_launch_uses_only_isolated_fd_and_no_shared_devices(self):
        self.assertEqual(
            launch_arguments(TRIAL, 7),
            ("run", "--no-graphics", "--no-clipboard", "--no-audio",
             "--no-usb-accessories", "--net-fd", "7", TRIAL),
        )
        with self.assertRaises(StageError):
            launch_arguments(TRIAL, 2)

    def test_registry_reference_cannot_be_planned(self):
        self.assertEqual(clone_arguments(BASE, TRIAL), ("clone", BASE, TRIAL))
        with self.assertRaises(StageError):
            clone_arguments("ghcr.io/fixture/swift:latest", TRIAL)

    def test_collision_and_forged_or_foreign_lease_do_not_authorize_deletion(self):
        local, foreign = FixtureState(), FixtureState()
        lease = local.allocate(TRIAL)
        foreign_lease = foreign.allocate(TRIAL)
        with self.assertRaises(StageError):
            local.allocate(TRIAL)
        for unrelated in (FixtureLease(TRIAL), foreign_lease):
            with self.assertRaises(StageError):
                owned_arguments(local, unrelated, ("delete", TRIAL))
        with self.assertRaises(StageError):
            owned_arguments(local, lease, ("delete", BASE))
        self.assertEqual(owned_arguments(local, lease, ("delete", TRIAL)), ("delete", TRIAL))
        local.release(lease)
        local.allocate(TRIAL)
        with self.assertRaises(StageError):
            owned_arguments(local, lease, ("delete", TRIAL))

    def test_native_execution_cannot_be_admitted_or_use_existing_state(self):
        with patch.object(subprocess, "Popen") as spawn:
            with self.assertRaises(StageError) as cm:
                admit_real_tart()
            self.assertEqual(cm.exception.stage, "native_tart_unavailable")
            with self.assertRaises(TypeError):
                admit_real_tart(Path.home() / ".tart", Path("/usr/bin/true"))
            spawn.assert_not_called()


class LocalTransportTests(unittest.TestCase):
    def test_requires_preboot_evidence_without_pretending_guest_has_booted(self):
        from aes_m1.tart_admission import inspect_preboot
        from test_tart_admission import PreStagedEvidenceTests
        from dataclasses import replace

        f = PreStagedEvidenceTests()
        f.setUp()
        f.observation = replace(
            f.observation,
            staged=replace(f.receipt, platform=None, network=None, separate_guest_agent=False),
            base_directory_identity=(1, 2),
            observed_manifest_digest=f.expected.upstream_digest,
        )
        match = inspect_preboot(f.state, f.expected, f.archive, f)
        self.assertEqual(match.workspace, f.receipt.workspace)
        approved = f.observation
        f.observation = replace(approved, observed_manifest_digest="sha256:" + "9" * 64)
        with self.assertRaises(StageError):
            inspect_preboot(f.state, f.expected, f.archive, f)
        f.observation = approved
        with self.assertRaises(StageError):
            f.match()

    def test_network_fd_is_anonymous_and_only_one_endpoint_is_passed(self):
        from aes_m1.tart import _DiscardPeer
        import socket
        from unittest.mock import Mock

        child = Mock()
        observed = []

        def spawn(arguments, fd):
            observed.append((arguments, fd))
            with socket.fromfd(fd, socket.AF_UNIX, socket.SOCK_DGRAM) as probe:
                self.assertEqual(probe.family, socket.AF_UNIX)
                self.assertEqual(probe.type, socket.SOCK_DGRAM)
                self.assertIn(probe.getpeername(), ("", b"", None))
            return child

        with _DiscardPeer() as network:
            self.assertIs(network.start(TRIAL, spawn), child)
            self.assertEqual(observed[0][0], launch_arguments(TRIAL, observed[0][1]))
        self.assertEqual(len(observed), 1)

    def test_owned_transport_never_deletes_unknown_or_replaced_clone(self):
        from unittest.mock import Mock
        from aes_m1.tart import _IDENTITY, _METADATA, _ChannelWitness, _LocalTart
        from types import SimpleNamespace
        import subprocess

        state = FixtureState()
        workspace = Path("/fixture/staging")
        launcher = Path("/fixture/tart")
        host = Mock()
        host.launcher_matches.return_value = True
        base = workspace / "vms" / BASE
        clone = workspace / "vms" / TRIAL
        entries = {workspace: (1, 1), base: (1, 2)}
        host.identity.side_effect = lambda path, kind, uid: entries.get(path)
        host.present.side_effect = lambda path: path in entries
        digest = "sha256:" + "3" * 64
        host.staged_base_identity.side_effect = lambda path, uid: (entries.get(path), digest)

        def run(argv, environment, *, timeout, limit):
            self.assertLessEqual(limit, 4096)
            self.assertNotIn("GH_TOKEN", environment)
            output = ""
            if argv[1] == "clone":
                entries[clone] = (1, 3)
            if argv[1] == "delete":
                entries.pop(clone)
            if argv[-1] == _IDENTITY:
                output = self.identity_output
            return subprocess.CompletedProcess(argv, 0, output, "")

        host.run.side_effect = run
        allocation = (1, 3)

        def allocate(argv, environment, *, target, timeout, limit):
            self.assertEqual(target, clone)
            with self.assertRaises(StageError):
                state.allocate(target.name)
            return run(argv, environment, timeout=timeout, limit=limit), allocation

        host.allocate_exact.side_effect = allocate
        preboot = SimpleNamespace(
            workspace=workspace, directory_identity=(1, 1), tart_path=launcher,
            tart_digest="sha256:" + "2" * 64, owner_uid=501,
            base_directory_identity=(1, 2), upstream_digest=digest, local=SimpleNamespace(
                base_name=BASE, lease=state.allocate("aes-m1-trial-" + "e" * 32),
            ),
        )
        entries[base] = (1, 9)
        with self.assertRaises(StageError):
            _LocalTart(preboot, state, host)
        entries[base] = (1, 2)
        host.staged_base_identity.side_effect = lambda path, uid: (entries.get(path), "wrong")
        with self.assertRaises(StageError):
            _LocalTart(preboot, state, host)
        host.staged_base_identity.side_effect = lambda path, uid: (entries.get(path), digest)
        tart = _LocalTart(preboot, state, host)
        self.assertEqual(tart.invoke(("list", "--source", "local", "--quiet")).returncode, 0)
        # An existing reservation may be absent from disk. It must still
        # block the clone before the first filesystem operation.
        existing = state.allocate(TRIAL)
        with self.assertRaisesRegex(StageError, "provisioning"):
            tart.allocate(BASE, TRIAL)
        host.allocate_exact.assert_not_called()
        self.assertNotIn(clone, entries)
        state.require(existing)
        state.release(existing)

        allocation = None
        with self.assertRaisesRegex(StageError, "provisioning") as cm:
            tart.allocate(BASE, TRIAL)
        self.assertEqual(cm.exception.cleanup, "unverified")
        self.assertIn(clone, entries)
        entries.pop(clone)
        allocation = (1, 9)
        with self.assertRaisesRegex(StageError, "provisioning"):
            tart.allocate(BASE, TRIAL)
        self.assertIn(clone, entries)
        entries.pop(clone)
        allocation = (1, 3)
        lease = tart.allocate(BASE, TRIAL)
        entries[clone] = (1, 4)
        with self.assertRaises(StageError):
            tart.delete(lease)
        self.assertFalse(any(c.args[0][1] == "delete" for c in host.run.call_args_list))


        # Restore the exact simulated allocation and observe its controlled socket.
        entries[clone] = (1, 3)
        control = clone / "control.sock"
        proc = Mock()
        proc.poll.return_value = None

        def observe(path, process, lease_observed, *, timeout):
            self.assertEqual((path, process, lease_observed, timeout), (control, proc, lease, 30))
            entries[control] = (1, 5)
            return _ChannelWitness(lease_observed, process, (1, 5))

        host.launch.return_value = proc
        host.witness_channel.side_effect = observe
        tart.start(lease)
        self.assertEqual(len(host.launch.call_args.kwargs["pass_fds"]), 1)
        self.assertNotIn("--net-host", host.launch.call_args.args[0])
        identity = ("exec", TRIAL, "/bin/sh", "-c", _IDENTITY)
        metadata = ("exec", TRIAL, "/bin/sh", "-c", _METADATA)
        with self.assertRaises(StageError):
            tart.invoke(metadata)
        self.identity_output = "Darwin\narm64\n0\n"
        tart.invoke(identity)
        with self.assertRaises(StageError):
            tart.invoke(metadata)
        self.identity_output = "Darwin\narm64\n501\n"
        tart.invoke(identity)
        tart.invoke(metadata)
        entries[control] = (1, 6)
        with self.assertRaises(StageError):
            tart.invoke(metadata)
        tart.stop(lease)
        proc.send_signal.assert_called_once()
        proc.poll.return_value = 0
        tart.delete(lease)
        self.assertNotIn(clone, entries)


        # A replacement between witness and first socket sample cannot be adopted.
        entries.pop(control)
        tart = _LocalTart(preboot, state, host)
        lease = tart.allocate(BASE, TRIAL)
        proc.poll.return_value = None

        def replace_during_witness(path, process, lease_observed, *, timeout):
            observed = observe(path, process, lease_observed, timeout=timeout)
            entries[control] = (1, 6)
            return observed

        host.witness_channel.side_effect = replace_during_witness
        with self.assertRaisesRegex(StageError, "guest_identity"):
            tart.start(lease)
        with self.assertRaisesRegex(StageError, "guest_identity"):
            tart.invoke(identity)
        tart.stop(lease)
        proc.poll.return_value = 0
        tart.delete(lease)
