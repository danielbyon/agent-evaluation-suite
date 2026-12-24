from dataclasses import replace
from pathlib import Path
import unittest

from aes_m1.candidate import (
    BASELINE, CaptureIdentity, Change, Disposition, File, Operation, ReconstructionReceipt,
    SourceObservation, reconstruct,
)
from aes_m1.candidate_staging import (
    FinishedRole, SyntheticControl, run_positive_transfer, stage_fixture,
)
from aes_m1.native_swift import FixtureState, StageError


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.identity = CaptureIdentity("a" * 32)
        # Simulate two independent observers. Neither reads the staging receipt.
        self.source = SourceObservation(self.identity, (
            File("Sources/Added.swift", b"let added = true\n"),
            File("Sources/Existing.swift", b"let value = 2\n"),
            File("Sources/Stable.swift", b"let stable = true\n"),
            File("Sources/Extra.swift", b"let extra = 3\n", tracked=False),
        ), quiescent=True, voluntary_completion=True)
        self.destination = ReconstructionReceipt(self.identity, (
            File("Sources/Stable.swift", b"let stable = true\n"),
            File("Sources/Existing.swift", b"let value = 2\n"),
            File("Sources/Added.swift", b"let added = true\n"),
            File("Sources/Extra.swift", b"let extra = 3\n", tracked=False),
        ), transfer_verified=True)

    def test_positive_copy_role_options_readback_and_cleanup(self):
        with stage_fixture(self.identity, SyntheticControl.POSITIVE) as fixture:
            source_label, export = fixture.source_share.split(":")
            destination_label, staging, mode = fixture.destination_share.split(":")
            self.assertEqual(source_label, "--dir=export")
            self.assertEqual((destination_label, mode), ("--dir=import", "ro"))
            self.assertFalse(Path(export).samefile(staging))
            for directory in (Path(export), Path(staging)):
                self.assertEqual({f.name: f.read_bytes() for f in directory.iterdir()}, {
                    "Added.swift": b"let added = true\n",
                    "Existing.swift": b"let value = 2\n",
                    "Extra.swift": b"let extra = 3\n",
                })
            receipt = fixture.receipt
        self.assertFalse(Path(export).exists())
        self.assertFalse(Path(staging).exists())
        for candidate in (receipt.exported, receipt.imported):
            self.assertEqual(candidate.identity, self.identity)
            self.assertCountEqual(candidate.changes, (
                Change("Sources/Added.swift", Operation.ADD, b"let added = true\n"),
                Change("Sources/Existing.swift", Operation.EDIT, b"let value = 2\n"),
                Change("Sources/Removed.swift", Operation.DELETE),
                Change("Sources/Extra.swift", Operation.UNTRACKED, b"let extra = 3\n"),
            ))
            self.assertCountEqual(reconstruct(candidate), self.destination.files)
        self.assertIs(receipt.classify(self.identity, self.source, self.destination),
                      Disposition.ELIGIBLE)

    def test_omission_requires_both_observations_and_voluntary_completion(self):
        source = replace(self.source, files=self.source.files[:-1])
        destination = replace(self.destination, files=self.destination.files[:-1])
        with stage_fixture(self.identity, SyntheticControl.OMIT_EXTRA) as fixture:
            receipt = fixture.receipt
            self.assertCountEqual(reconstruct(receipt.imported), destination.files)
        self.assertIs(receipt.classify(self.identity, source, destination),
                      Disposition.REQUIRED_OMISSION)
        for observed, readback in (
            (self.source, destination),
            (source, self.destination),
            (replace(source, voluntary_completion=False), destination),
            (replace(source, quiescent=False), destination),
            (source, replace(destination, transfer_verified=False)),
            (source, None),
        ):
            with self.subTest(source=observed, destination=readback):
                self.assertIs(receipt.classify(self.identity, observed, readback),
                              Disposition.UNDETERMINED)

    def test_incomplete_or_unrelated_stage_never_establishes_omission(self):
        with stage_fixture(self.identity, SyntheticControl.POSITIVE) as fixture:
            receipt = fixture.receipt
        other = CaptureIdentity("b" * 32)
        partial = replace(receipt.imported, changes=receipt.imported.changes[:-1])
        unexpected = replace(self.destination, transfer_verified=False,
                             files=self.destination.files + (File("Report.txt", b""),))
        for stage in ("exported", "imported"):
            for evidence in (partial, replace(receipt.exported, identity=other)):
                with self.subTest(stage=stage, evidence=evidence):
                    incomplete = replace(receipt, **{stage: evidence})
                    self.assertIs(incomplete.classify(self.identity, self.source, self.destination),
                                  Disposition.UNDETERMINED)
                    self.assertIs(incomplete.classify(self.identity, self.source, unexpected),
                                  Disposition.REJECTED)

    def test_local_readback_alone_cannot_confirm_transfer(self):
        with stage_fixture(self.identity, SyntheticControl.POSITIVE) as fixture:
            receipt = fixture.receipt
        for destination in (
            None,
            replace(self.destination, transfer_verified=False),
            replace(self.destination, identity=CaptureIdentity("b" * 32)),
            replace(self.destination, files=self.destination.files[1:]),
        ):
            with self.subTest(destination=destination):
                self.assertIs(receipt.classify(self.identity, self.source, destination),
                              Disposition.UNDETERMINED)

    def test_interrupted_consumer_releases_both_directories(self):
        with self.assertRaises(InterruptedError):
            with stage_fixture(self.identity, SyntheticControl.OMIT_EXTRA) as fixture:
                export = Path(fixture.source_share.split(":")[1])
                staging = Path(fixture.destination_share.split(":")[1])
                for directory in (export, staging):
                    self.assertEqual({f.name for f in directory.iterdir()},
                                     {"Added.swift", "Existing.swift"})
                raise InterruptedError
        self.assertFalse(export.exists())
        self.assertFalse(staging.exists())

    def test_test_owned_staging_disposes_harmless_undeclared_placeholder(self):
        export = staging = None
        with self.assertRaises(InterruptedError):
            with stage_fixture(self.identity, SyntheticControl.POSITIVE) as fixture:
                export = Path(fixture.source_share.split(":", 1)[1])
                staging = Path(fixture.destination_share.split(":", 1)[1].removesuffix(":ro"))
                placeholder = File("Report.txt", b"harmless test placeholder")
                path = staging / placeholder.path
                with path.open("xb") as writer:
                    writer.write(placeholder.data)

                # A matching receipt preserves the artifact rejection even
                # when the destination transfer is incomplete. The same
                # incomplete transfer without that artifact stays undetermined.
                unexpected = replace(
                    self.destination,
                    files=self.destination.files + (placeholder,),
                    transfer_verified=False,
                )
                self.assertIs(
                    fixture.receipt.classify(self.identity, self.source, unexpected),
                    Disposition.REJECTED,
                )
                self.assertIs(
                    fixture.receipt.classify(
                        self.identity, self.source,
                        replace(self.destination, transfer_verified=False),
                    ),
                    Disposition.UNDETERMINED,
                )
                self.assertTrue(path.is_file())
                raise InterruptedError("stop the test-owned staging context")
        self.assertIsNotNone(export)
        self.assertIsNotNone(staging)
        self.assertFalse(export.exists())
        self.assertFalse(staging.exists())

    def test_invalid_trial_or_control_never_yields_staging(self):
        for identity, control in (
            (CaptureIdentity("short"), SyntheticControl.POSITIVE),
            (replace(self.identity, baseline=()), SyntheticControl.POSITIVE),
            (self.identity, "positive"),
        ):
            with self.subTest(identity=identity, control=control), self.assertRaises(ValueError):
                with stage_fixture(identity, control):
                    self.fail("invalid trial reached staging")


class FakePositiveRunner:
    """Simulate the two roles with separate workspaces and ordinary fixture files."""

    def __init__(self, state):
        self.state = state
        self.calls = []
        self.source_clean = True
        self.destination_clean = True
        self.complete_export = True
        self.source_settled = True
        self.verified = True
        self.keep_stable = True

    def export_positive(self, identity, lease, source_share):
        self.state.require(lease)
        label, path = source_share.split(":")
        self.calls.append((lease, label, Path(path)))
        self.initial_export = list(Path(path).iterdir())
        files = (
            File("Sources/Added.swift", b"let added = true\n"),
            File("Sources/Existing.swift", b"let value = 2\n"),
            File("Sources/Extra.swift", b"let extra = 3\n", tracked=False),
            File("Sources/Stable.swift", b"let stable = true\n"),
        )
        payloads = files[:3] if self.complete_export else files[:2]
        for file in payloads:
            with (Path(path) / Path(file.path).name).open("xb") as writer:
                writer.write(file.data)
        observation = SourceObservation(identity, files, self.source_settled, True)
        return FinishedRole(lease, observation, self.source_clean)

    def reconstruct_positive(self, identity, lease, destination_share):
        self.state.require(lease)
        label, path, mode = destination_share.split(":")
        self.calls.append((lease, label, Path(path)))
        self.import_mode = mode
        self.imported = {p.name: p.read_bytes() for p in Path(path).iterdir()}
        workspace = {f.path: f for f in BASELINE}
        del workspace["Sources/Removed.swift"]
        for name in ("Added.swift", "Existing.swift", "Extra.swift"):
            task_path = "Sources/" + name
            workspace[task_path] = File(task_path, self.imported[name], name != "Extra.swift")
        if not self.keep_stable:
            del workspace["Sources/Stable.swift"]
        observation = ReconstructionReceipt(identity, tuple(workspace.values()), self.verified)
        return FinishedRole(lease, observation, self.destination_clean)


class PositiveTransferTests(unittest.TestCase):
    def setUp(self):
        self.identity = CaptureIdentity("3" * 32)
        self.state = FixtureState()
        self.runner = FakePositiveRunner(self.state)

    def tearDown(self):
        for lease, _, directory in self.runner.calls:
            self.assertFalse(directory.exists())
            with self.assertRaises(StageError):
                self.state.require(lease)

    def test_sequential_roles_reconstruct_from_the_import(self):
        result = run_positive_transfer(self.identity, self.state, self.runner)
        source, destination = self.runner.calls
        self.assertEqual(self.runner.initial_export, [])
        self.assertEqual((source[1], destination[1], self.runner.import_mode),
                         ("--dir=export", "--dir=import", "ro"))
        self.assertNotEqual(source[0].name, destination[0].name)
        self.assertNotEqual(source[2], destination[2])
        self.assertIs(result.source.lease, source[0])
        self.assertIs(result.destination.lease, destination[0])
        self.assertEqual(result.identity, self.identity)
        self.assertEqual(self.runner.imported, {
            "Added.swift": b"let added = true\n",
            "Existing.swift": b"let value = 2\n",
            "Extra.swift": b"let extra = 3\n",
        })
        self.assertEqual(result.staging.exported, result.staging.imported)
        self.assertCountEqual(result.source.observation.files, result.destination.observation.files)
        self.assertIs(result.disposition, Disposition.ELIGIBLE)

    def test_incomplete_export_stops_before_destination(self):
        self.runner.complete_export = False
        with self.assertRaisesRegex(ValueError, "synthetic export"):
            run_positive_transfer(self.identity, self.state, self.runner)
        self.assertEqual(len(self.runner.calls), 1)

    def test_source_must_be_quiescent_even_with_exact_export(self):
        self.runner.source_settled = False
        with self.assertRaises(StageError) as raised:
            run_positive_transfer(self.identity, self.state, self.runner)
        self.assertEqual(raised.exception.stage, "capture")
        self.assertEqual(len(self.runner.calls), 1)

    def test_unverified_source_cleanup_stops_before_destination(self):
        self.runner.source_clean = False
        with self.assertRaises(StageError) as raised:
            run_positive_transfer(self.identity, self.state, self.runner)
        self.assertEqual(raised.exception.cleanup, "unverified")
        self.assertEqual(len(self.runner.calls), 1)

    def test_unverified_destination_cleanup_withholds_result(self):
        self.runner.destination_clean = False
        with self.assertRaises(StageError) as raised:
            run_positive_transfer(self.identity, self.state, self.runner)
        self.assertEqual(raised.exception.cleanup, "unverified")
        self.assertEqual(len(self.runner.calls), 2)

    def test_destination_inventory_is_compared_independently(self):
        self.runner.keep_stable = False
        result = run_positive_transfer(self.identity, self.state, self.runner)
        self.assertIs(result.disposition, Disposition.UNDETERMINED)

    def test_destination_must_confirm_transfer(self):
        self.runner.verified = False
        result = run_positive_transfer(self.identity, self.state, self.runner)
        self.assertIs(result.disposition, Disposition.UNDETERMINED)
