"""Offline decisions over immutable synthetic observations only."""

from dataclasses import fields, replace
import unittest

from aes_m1.synthetic_admission import (
    Obligation,
    Observation,
    State,
    SyntheticDecision,
    SyntheticOutcome,
    assess_synthetic,
)


CANDIDATE = "1" * 64
ATTEMPT = "a" * 32
COMPLETE = tuple(Observation(CANDIDATE, ATTEMPT, key, State.VERIFIED) for key in Obligation)


def assess(records):
    return assess_synthetic(CANDIDATE, ATTEMPT, records)


class SyntheticAdmissionTests(unittest.TestCase):
    def test_complete_is_only_a_synthetic_result(self):
        result = assess(COMPLETE)
        self.assertIs(result.outcome, SyntheticOutcome.SYNTHETIC_ONLY_COMPLETE)
        self.assertFalse(result.failed or result.missing or result.mismatched)
        self.assertFalse(result.invalid or result.malformed)
        self.assertEqual(
            {field.name for field in fields(SyntheticDecision)},
            {"outcome", "failed", "missing", "mismatched", "invalid", "malformed"},
        )

    def test_each_guest_and_direction_needs_its_own_clipboard_and_share_record(self):
        for channel in ("CLIPBOARD", "SHARES"):
            for guest in ("AGENT", "VERIFIER"):
                for direction in (f"HOST_TO_{guest}", f"{guest}_TO_HOST"):
                    key = Obligation[f"{channel}_{direction}"]
                    result = assess(tuple(r for r in COMPLETE if r.obligation != key))
                    self.assertEqual(result.missing, {key})
                    self.assertIs(result.outcome, SyntheticOutcome.UNDETERMINED)

    def test_empty_and_omitted_evidence(self):
        empty = assess(())
        self.assertIs(empty.outcome, SyntheticOutcome.UNDETERMINED)
        self.assertEqual(empty.missing, set(Obligation))
        for record in COMPLETE:
            with self.subTest(key=record.obligation):
                result = assess(tuple(r for r in COMPLETE if r != record))
                self.assertEqual(result.missing, {record.obligation})
                self.assertIs(result.outcome, SyntheticOutcome.UNDETERMINED)

    def test_each_nonverified_state_blocks_completion(self):
        for index, record in enumerate(COMPLETE):
            for state, reason, expected in (
                (State.FAILED, "failed", SyntheticOutcome.REJECTED),
                (State.MISSING, "missing", SyntheticOutcome.UNDETERMINED),
                (State.MISMATCH, "mismatched", SyntheticOutcome.UNDETERMINED),
            ):
                with self.subTest(key=record.obligation, state=state):
                    changed = replace(record, state=state)
                    result = assess(COMPLETE[:index] + (changed,) + COMPLETE[index + 1:])
                    self.assertIs(result.outcome, expected)
                    self.assertEqual(getattr(result, reason), {record.obligation})

    def test_foreign_evidence_cannot_establish_success_or_failure(self):
        first, *rest = COMPLETE
        for scope in ({"candidate": "2" * 64}, {"attempt": "b" * 32}):
            for state in (State.VERIFIED, State.FAILED):
                with self.subTest(scope=scope, state=state):
                    foreign = replace(first, state=state, **scope)
                    result = assess((foreign, *rest))
                    self.assertIs(result.outcome, SyntheticOutcome.UNDETERMINED)
                    self.assertFalse(result.failed)
                    self.assertEqual(result.missing, {first.obligation})
                    self.assertEqual(result.mismatched, {first.obligation})
                    self.assertIs(assess((*COMPLETE, foreign)).outcome, SyntheticOutcome.UNDETERMINED)

    def test_repeated_verification_does_not_count_as_unique_evidence(self):
        result = assess((*COMPLETE, COMPLETE[0]))
        self.assertIs(result.outcome, SyntheticOutcome.UNDETERMINED)
        self.assertEqual(result.invalid, {COMPLETE[0].obligation})

    def test_local_failure_survives_conflicts_gaps_and_invalid_evidence_in_any_order(self):
        first, second, third, fourth, *rest = COMPLETE
        observations = (
            first, replace(first, state=State.FAILED),
            replace(second, state=State.MISSING), second,
            replace(third, attempt="b" * 32),
            replace(fourth, state="unknown"), None, *rest,
        )
        snapshot = tuple(replace(r) if r is not None else None for r in observations)
        result = assess(observations)
        self.assertIs(result.outcome, SyntheticOutcome.REJECTED)
        self.assertEqual(result.failed, {first.obligation})
        self.assertEqual(result.missing, {second.obligation, third.obligation, fourth.obligation})
        self.assertEqual(result.mismatched, {third.obligation})
        self.assertEqual(result.invalid, {first.obligation, second.obligation, fourth.obligation})
        self.assertTrue(result.malformed)
        self.assertEqual(result, assess(tuple(reversed(observations))))
        self.assertEqual(result, assess(observations))
        self.assertEqual(observations, snapshot)

    def test_malformed_records_cannot_be_ignored_even_with_a_complete_set(self):
        first = COMPLETE[0]
        for bad in (None, {}, replace(first, obligation="unknown")):
            with self.subTest(bad=bad):
                result = assess((*COMPLETE, bad))
                self.assertTrue(result.malformed)
                self.assertIs(result.outcome, SyntheticOutcome.UNDETERMINED)
        for change in ({"candidate": ""}, {"attempt": None}, {"state": "VERIFIED"}):
            with self.subTest(change=change):
                result = assess((*COMPLETE, replace(first, **change)))
                self.assertEqual(result.invalid, {first.obligation})
                self.assertIs(result.outcome, SyntheticOutcome.UNDETERMINED)

    def test_invalid_expected_scope_or_container_is_refused(self):
        for candidate, attempt in (
            ("1" * 63, ATTEMPT), (None, ATTEMPT), (CANDIDATE, "a" * 33), (CANDIDATE, "z" * 32),
        ):
            with self.subTest(candidate=candidate, attempt=attempt), self.assertRaises(ValueError):
                assess_synthetic(candidate, attempt, COMPLETE)
        with self.assertRaises(ValueError):
            assess(None)
