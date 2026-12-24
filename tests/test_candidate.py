from dataclasses import replace
import unittest

from aes_m1.candidate import (
    BASELINE, CaptureIdentity, CapturedCandidate, CaptureResult, Change, Disposition,
    EstablishedViolation, File,
    Operation, ReconstructionReceipt, SourceObservation, UnexpectedArtifact,
    classify_capture, compose_capture_result, reconstruct, validate_capture,
)


class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.identity = CaptureIdentity("attempt-1")
        # Keep the observed inventory independent of the delta and reconstruction.
        self.source = SourceObservation(
            self.identity,
            (
                File("Sources/Added.swift", b"let added = true\n"),
                File("Sources/Existing.swift", b"let value = 2\n"),
                File("Sources/Extra.swift", b"let extra = 3\n", tracked=False),
                File("Sources/Stable.swift", b"let stable = true\n"),
            ),
            quiescent=True, voluntary_completion=True,
        )
        self.candidate = CapturedCandidate(self.identity, (
            Change("Sources/Added.swift", Operation.ADD, b"let added = true\n"),
            Change("Sources/Existing.swift", Operation.EDIT, b"let value = 2\n"),
            Change("Sources/Removed.swift", Operation.DELETE),
            Change("Sources/Extra.swift", Operation.UNTRACKED, b"let extra = 3\n"),
        ))
        self.receipt = ReconstructionReceipt(
            self.identity, reconstruct(self.candidate), transfer_verified=True,
        )

    def test_reconstruction_matches_full_observation_without_optional_notes(self):
        self.assertTrue(validate_capture(self.identity, self.source, self.candidate))
        self.assertCountEqual(self.receipt.files, self.source.files)
        self.assertEqual(BASELINE[0].data, b"let value = 1\n")
        self.assertIn(File("Sources/Removed.swift", b"let obsolete = true\n"), BASELINE)
        self.assertIs(classify_capture(self.identity, self.source, self.candidate, self.receipt),
                      Disposition.ELIGIBLE)

    def test_optional_notes_must_survive_when_present(self):
        source = replace(self.source, files=self.source.files + (File("Notes.txt", b"", False),))
        candidate = replace(self.candidate, changes=self.candidate.changes + (
            Change("Notes.txt", Operation.UNTRACKED, b""),
        ))
        receipt = replace(self.receipt, files=reconstruct(candidate))
        self.assertIs(classify_capture(self.identity, source, candidate, receipt),
                      Disposition.ELIGIBLE)
        self.assertIs(classify_capture(self.identity, source, self.candidate, self.receipt),
                      Disposition.UNDETERMINED)

    def test_each_lost_operation_blocks_admission_even_if_destination_matches_delta(self):
        changes = self.candidate.changes
        for index, change in enumerate(changes):
            with self.subTest(path=change.path):
                partial = replace(self.candidate, changes=changes[:index] + changes[index + 1:])
                receipt = replace(self.receipt, files=reconstruct(partial))
                self.assertIs(classify_capture(self.identity, self.source, partial, receipt),
                              Disposition.UNDETERMINED)

    def test_only_confirmed_voluntary_omission_is_a_required_omission(self):
        source = replace(self.source, files=self.source.files[1:])
        candidate = replace(self.candidate, changes=self.candidate.changes[1:])
        receipt = replace(self.receipt, files=reconstruct(candidate))
        self.assertIs(classify_capture(self.identity, source, candidate, receipt),
                      Disposition.REQUIRED_OMISSION)
        interrupted = replace(source, voluntary_completion=False)
        self.assertIs(classify_capture(self.identity, interrupted, candidate, receipt),
                      Disposition.UNDETERMINED)
        self.assertIs(classify_capture(self.identity, source, candidate, None),
                      Disposition.UNDETERMINED)
        unverified = replace(receipt, transfer_verified=False)
        self.assertIs(classify_capture(self.identity, source, candidate, unverified),
                      Disposition.UNDETERMINED)

    def test_missing_or_unsettled_evidence_never_admits_a_candidate(self):
        for source, candidate, receipt in (
            (self.source, None, self.receipt),
            (self.source, self.candidate, None),
            (self.source, self.candidate, replace(self.receipt, transfer_verified=False)),
            (replace(self.source, quiescent=False), self.candidate, self.receipt),
            (replace(self.source, voluntary_completion=False), self.candidate, self.receipt),
        ):
            with self.subTest(source=source, candidate=candidate, receipt=receipt):
                self.assertIs(classify_capture(self.identity, source, candidate, receipt),
                              Disposition.UNDETERMINED)

    def test_composition_keeps_incomplete_capture_without_attribution(self):
        disposition = classify_capture(self.identity, self.source, self.candidate, None)
        result = compose_capture_result(self.identity, disposition)
        self.assertEqual(result, CaptureResult(Disposition.UNDETERMINED, None))

    def test_composition_keeps_matching_established_violation_during_incomplete_capture(self):
        disposition = classify_capture(self.identity, self.source, self.candidate, None)
        violation = EstablishedViolation(self.identity, "fixture-violation-1")
        result = compose_capture_result(self.identity, disposition, violation)
        self.assertEqual(result, CaptureResult(Disposition.UNDETERMINED, violation))

    def test_composition_excludes_unrelated_violation_identity(self):
        disposition = classify_capture(self.identity, self.source, self.candidate, None)
        violation = EstablishedViolation(CaptureIdentity("attempt-2"), "fixture-violation-2")
        result = compose_capture_result(self.identity, disposition, violation)
        self.assertEqual(result, CaptureResult(Disposition.UNDETERMINED, None))

    def test_composition_does_not_attribute_unexpected_ordinary_artifact(self):
        source = replace(
            self.source,
            files=self.source.files + (File("Report.txt", b"benign placeholder"),),
        )
        disposition = classify_capture(self.identity, source, self.candidate, self.receipt)
        result = compose_capture_result(self.identity, disposition)
        self.assertEqual(result, CaptureResult(Disposition.REJECTED, None))

    def test_transfer_failure_preserves_rejection_only_for_matching_evidence(self):
        unexpected = File("Report.txt", b"summary")
        receipt = replace(self.receipt, transfer_verified=False,
                          files=self.receipt.files + (unexpected,))
        partial = replace(self.candidate, changes=self.candidate.changes[1:])
        for candidate in (self.candidate, partial, None):
            with self.subTest(candidate=candidate):
                self.assertIs(classify_capture(self.identity, self.source, candidate, receipt),
                              Disposition.REJECTED)
        for other in (CaptureIdentity("attempt-2"), replace(self.identity, baseline=()),
                      replace(self.identity, contract="other")):
            with self.subTest(identity=other):
                unrelated = replace(receipt, identity=other)
                self.assertIs(classify_capture(self.identity, self.source, self.candidate, unrelated),
                              Disposition.UNDETERMINED)

    def test_missing_capture_does_not_hide_an_observed_source_defect(self):
        source = replace(self.source, files=self.source.files + (File("Report.txt", b""),))
        self.assertIs(classify_capture(self.identity, source, None, None), Disposition.REJECTED)
        unrelated = replace(source, identity=CaptureIdentity("attempt-2"))
        self.assertIs(classify_capture(self.identity, unrelated, None, None),
                      Disposition.UNDETERMINED)

    def test_candidate_metadata_only_counts_for_the_expected_identity(self):
        unexpected = Change("Report.txt", Operation.ADD, b"summary")
        candidate = replace(self.candidate, changes=(unexpected,))
        other = CaptureIdentity("attempt-2")
        unrelated = replace(self.source, identity=other)
        self.assertIs(classify_capture(self.identity, unrelated, candidate, None),
                      Disposition.REJECTED)
        self.assertIs(classify_capture(self.identity, self.source,
                                       replace(candidate, identity=other), None),
                      Disposition.UNDETERMINED)
        invalid = CaptureIdentity("")
        self.assertIs(classify_capture(invalid, self.source,
                                       replace(candidate, identity=invalid), None),
                      Disposition.UNDETERMINED)

    def test_numeric_attempts_cannot_match_each_other(self):
        source = replace(self.source, identity=CaptureIdentity(True))
        candidate = replace(self.candidate, identity=CaptureIdentity(1))
        receipt = replace(self.receipt, identity=CaptureIdentity(1.0))
        for attempt in (True, 1, 1.0):
            with self.subTest(attempt=attempt):
                expected = CaptureIdentity(attempt)
                self.assertIs(classify_capture(expected, source, candidate, receipt),
                              Disposition.UNDETERMINED)
                self.assertFalse(validate_capture(expected, source, candidate))
                self.assertFalse(expected.valid_for_fixture())

    def test_identity_mismatch_at_each_stage(self):
        first, *rest = BASELINE
        for other in (
            CaptureIdentity("attempt-2"),
            replace(self.identity, baseline=()),
            replace(self.identity, contract="other"),
            replace(self.identity, baseline=(replace(first, tracked=1), *rest)),
            replace(self.identity, baseline=(replace(first, data=bytearray(first.data)), *rest)),
        ):
            with self.subTest(identity=other, stage="expected"):
                self.assertIs(classify_capture(other, self.source, self.candidate, self.receipt),
                              Disposition.UNDETERMINED)
            for stage in range(3):
                with self.subTest(identity=other, stage=stage):
                    records = [self.source, self.candidate, self.receipt]
                    records[stage] = replace(records[stage], identity=other)
                    self.assertIs(classify_capture(self.identity, *records),
                                  Disposition.UNDETERMINED)

    def test_changed_bytes_and_destination_loss_are_unverified(self):
        first, *rest = self.candidate.changes
        altered = replace(self.candidate, changes=(replace(first, data=b"other"), *rest))
        self.assertFalse(validate_capture(self.identity, self.source, altered))
        changed = replace(self.receipt, files=reconstruct(altered))
        self.assertIs(classify_capture(self.identity, self.source, self.candidate, changed),
                      Disposition.UNDETERMINED)
        for file in self.receipt.files:
            with self.subTest(path=file.path):
                files = tuple(f for f in self.receipt.files if f != file)
                self.assertIs(classify_capture(self.identity, self.source, self.candidate,
                                               replace(self.receipt, files=files)),
                              Disposition.UNDETERMINED)

    def test_unexpected_metadata_is_rejected_before_reconstruction_returns(self):
        added, edited, deleted, extra = self.candidate.changes
        for changes in (
            None,
            list(self.candidate.changes),
            (None,),
            (self.source.files[0],),
            (added, added),
            (replace(added, path=[added.path]),),
            (Change("Report.txt", Operation.ADD, b"summary"),),
            (Change("Sources/Stable.swift", Operation.EDIT, b"changed"),),
            (replace(extra, operation=Operation.ADD),),
            (replace(deleted, data=b""),),
            (replace(edited, data=None),),
        ):
            with self.subTest(changes=changes):
                candidate = replace(self.candidate, changes=changes)
                with self.assertRaises(UnexpectedArtifact):
                    reconstruct(candidate)
                with self.assertRaises(UnexpectedArtifact):
                    validate_capture(self.identity, self.source, candidate)
                self.assertIs(classify_capture(self.identity, self.source, candidate, None),
                              Disposition.REJECTED)

    def test_inventory_rejects_unexpected_duplicate_or_mislabeled_entries(self):
        files = self.source.files
        for inventory in (
            None,
            list(files),
            (None,),
            (self.candidate.changes[0],),
            (replace(files[0], path=[files[0].path]), *files[1:]),
            files + (File("Report.txt", b"summary"),),
            files + files[:1],
            (replace(files[0], tracked=False), *files[1:]),
        ):
            with self.subTest(files=inventory):
                source = replace(self.source, files=inventory)
                with self.assertRaises(UnexpectedArtifact):
                    validate_capture(self.identity, source, self.candidate)
                self.assertIs(classify_capture(self.identity, source, self.candidate, self.receipt),
                              Disposition.REJECTED)
                self.assertIs(classify_capture(self.identity, self.source, self.candidate,
                                               replace(self.receipt, files=inventory)),
                              Disposition.REJECTED)
