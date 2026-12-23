from dataclasses import replace
from pathlib import Path
import unittest

from aes_m1.candidate import (
    CaptureIdentity, Change, Disposition, File, Operation, ReconstructionReceipt,
    SourceObservation, reconstruct,
)
from aes_m1.candidate_staging import SyntheticControl, stage_fixture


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

    def test_invalid_trial_or_control_never_yields_staging(self):
        for identity, control in (
            (CaptureIdentity("short"), SyntheticControl.POSITIVE),
            (replace(self.identity, baseline=()), SyntheticControl.POSITIVE),
            (self.identity, "positive"),
        ):
            with self.subTest(identity=identity, control=control), self.assertRaises(ValueError):
                with stage_fixture(identity, control):
                    self.fail("invalid trial reached staging")
