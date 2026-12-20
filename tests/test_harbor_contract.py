from __future__ import annotations

import unittest
from pathlib import Path

from aes_m1.contract import Control, StageError, task_configuration, validate_transfer


class HarborContractTests(unittest.TestCase):
    def test_trial_uses_fixed_local_nop_with_typed_environment_and_verifier(self):
        model = task_configuration(Path("/tmp/aes-m1-public-receipts"), Control.TYPE_ERROR)
        self.assertEqual(model["agent"], {"name": "nop"})
        self.assertEqual(model["environment"], {
            "import_path": "aes_m1.harbor:TartEnvironment",
            "delete": True,
        })
        self.assertEqual(model["verifier"], {
            "import_path": "aes_m1.harbor:SwiftVerifier",
            "kwargs": {"control": "type_error"},
        })
        self.assertEqual(model["artifacts"], [])
        self.assertTrue(model["task"]["path"].is_dir())
        self.assertEqual(model["task"]["path"].name, "m1-swift")

    def test_only_noop_agents_exact_empty_log_convention_is_supported(self):
        root = Path("/tmp/receipts/agent")
        validate_transfer("/logs/agent", root, root)

    def test_other_transfer_operations_do_not_get_a_path_mapping(self):
        root = Path("/tmp/receipts/agent")
        for remote, local in (
            ("/logs/verifier", root),
            ("/tmp/alternate-fake-dir", root),
            ("/logs/agent", Path("/tmp/receipts/other")),
        ):
            with self.subTest(remote=remote, local=local):
                with self.assertRaises(StageError):
                    validate_transfer(remote, local, root)

    def test_only_conventional_artifact_probe_can_report_absence(self):
        from aes_m1.contract import absent_artifact_probe

        self.assertTrue(absent_artifact_probe("/logs/artifacts", "root"))
        self.assertFalse(absent_artifact_probe("/logs/artifacts", "other"))
        self.assertFalse(absent_artifact_probe("/logs/verifier", "root"))

    def test_missing_artifact_transfer_is_bound_to_trial(self):
        from aes_m1.contract import absent_artifact_transfer

        root = Path("/tmp/trial/artifacts")
        target = root / "logs/artifacts"
        self.assertTrue(absent_artifact_transfer("/logs/artifacts", target, root))
        self.assertFalse(absent_artifact_transfer("/logs/artifacts", root, root))
        self.assertFalse(absent_artifact_transfer("/logs/verifier", target, root))

    def test_task_uses_pinned_harbor_string_schema(self):
        import tomllib

        model = task_configuration(Path("/tmp/aes-m1-public-receipts"), Control.SUCCESS)
        document = tomllib.loads((model["task"]["path"] / "task.toml").read_text())
        self.assertEqual(document["schema_version"], "1.4")
