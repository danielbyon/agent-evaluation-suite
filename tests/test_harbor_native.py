"""Run the real pinned Harbor orchestration over the fake local client, if available."""

import asyncio
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_native_swift import BASE, TRIAL, FakeTart
from aes_m1.native_swift import Control, Guest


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
