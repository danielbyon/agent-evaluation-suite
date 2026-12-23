"""Invented, already decoded events for the offline ping completion check."""

from dataclasses import replace
import unittest

from aes_m1.codex_completion import (
    PingObservation,
    PingReceipt,
    ResponseIdentity,
    verify_ping_completion,
)


CANDIDATE = "a" * 64
ATTEMPT = "b" * 32
THREAD = "0199a213-81c0-7800-8aa1-bbab2a035a53"
MESSAGE = {"type": "agent_message", "id": "item_23", "text": f"AES OK {ATTEMPT}"}
EVENTS = (
    {"type": "thread.started", "thread_id": THREAD},
    {"type": "turn.started"},
    {"type": "item.completed", "item": MESSAGE},
    {"type": "turn.completed", "usage": {
        "input_tokens": 47, "cached_input_tokens": 15,
        "output_tokens": 19, "reasoning_output_tokens": 3,
    }},
)
OBSERVED = PingObservation(CANDIDATE, ATTEMPT, "0.180.0", 0, EVENTS)
RESPONSE = ResponseIdentity(CANDIDATE, ATTEMPT, "resp_example_42")


class PingCompletionTests(unittest.TestCase):
    def test_observed_ids_and_nonzero_usage(self):
        receipt = verify_ping_completion(CANDIDATE, ATTEMPT, OBSERVED, response=RESPONSE)
        self.assertEqual(receipt, PingReceipt(
            CANDIDATE, ATTEMPT, "0.180.0", 0, THREAD, "item_23", "resp_example_42"
        ))

    def test_cli_alone_does_not_supply_a_provider_id(self):
        events = (
            EVENTS[0] | {"thread_id": "another-thread"},
            EVENTS[1],
            EVENTS[2] | {"item": MESSAGE | {"id": "item_91"}},
            EVENTS[3] | {"usage": {"input_tokens": 5, "output_tokens": 0}},
        )
        receipt = verify_ping_completion(CANDIDATE, ATTEMPT, replace(OBSERVED, events=events))
        self.assertEqual((receipt.thread_id, receipt.message_id), ("another-thread", "item_91"))
        self.assertIsNone(receipt.response_id)

    def test_expected_scope_is_required_independently(self):
        for candidate, attempt in (("A" * 64, ATTEMPT), (CANDIDATE, "b" * 31)):
            with self.assertRaises(ValueError):
                verify_ping_completion(
                    candidate, attempt, replace(OBSERVED, candidate=candidate, attempt=attempt)
                )
        for change in ({"candidate": "d" * 64}, {"attempt": "e" * 32}):
            with self.assertRaises(ValueError):
                verify_ping_completion(CANDIDATE, ATTEMPT, replace(OBSERVED, **change))
            with self.assertRaises(ValueError):
                verify_ping_completion(
                    CANDIDATE, ATTEMPT, OBSERVED, response=replace(RESPONSE, **change)
                )

    def test_missing_or_incorrect_process_evidence(self):
        for record in (
            None, (OBSERVED, OBSERVED), replace(OBSERVED, cli_version="0.179.0"),
            replace(OBSERVED, exit_code=1), replace(OBSERVED, exit_code=False),
            replace(OBSERVED, exit_code=None),
        ):
            with self.assertRaises(ValueError):
                verify_ping_completion(CANDIDATE, ATTEMPT, record)

    def test_one_ordered_successful_turn_only(self):
        thread, start, message, end = EVENTS
        for events in (
            None, (), EVENTS[:-1], EVENTS * 2, EVENTS + (end,),
            (thread, start, message, message, end), (start, thread, message, end),
            (thread, start, None, end), (thread, start, message, {"type": "turn.failed"}),
            (thread, start, message, {"type": "turn.completed", "usage": None}),
            (thread, start, {"type": "error"}, message, end),
            (thread, start, {"type": "item.started"}, message, end),
        ):
            with self.assertRaises(ValueError):
                verify_ping_completion(CANDIDATE, ATTEMPT, replace(OBSERVED, events=events))

    def test_only_the_attempts_fixed_answer(self):
        for item in (
            None, {}, MESSAGE | {"text": "AES OK " + "c" * 32},
            MESSAGE | {"text": MESSAGE["text"] + "\n"}, MESSAGE | {"type": "command_execution"},
        ):
            events = (*EVENTS[:2], EVENTS[2] | {"item": item}, EVENTS[3])
            with self.assertRaises(ValueError):
                verify_ping_completion(CANDIDATE, ATTEMPT, replace(OBSERVED, events=events))

    def test_invalid_identifiers_are_never_replaced(self):
        for value in (None, 1, "", " ", "id\n", "x" * 257):
            for events in (
                (EVENTS[0] | {"thread_id": value}, *EVENTS[1:]),
                (*EVENTS[:2], EVENTS[2] | {"item": MESSAGE | {"id": value}}, EVENTS[3]),
            ):
                with self.assertRaises(ValueError):
                    verify_ping_completion(CANDIDATE, ATTEMPT, replace(OBSERVED, events=events))
            with self.assertRaises(ValueError):
                verify_ping_completion(
                    CANDIDATE, ATTEMPT, OBSERVED, response=replace(RESPONSE, response_id=value)
                )
