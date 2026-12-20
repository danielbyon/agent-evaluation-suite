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
