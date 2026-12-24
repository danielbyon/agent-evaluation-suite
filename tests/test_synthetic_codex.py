"""Offline examples for the single-turn Codex compatibility fixture."""

from dataclasses import replace
import json
import unittest

from aes_m1.synthetic_codex import (
    SyntheticCompletion,
    SyntheticExchange,
    SyntheticReceipt,
    synthetic_response,
    validate_synthetic_attempt,
)
from aes_m1.synthetic_inference import MissingExchangeEvidence


CANDIDATE = "a" * 64
ATTEMPT = "0123456789abcdef0123456789abcdef"
THREAD = "01234567-89ab-cdef-0123-456789abcdef"


class SyntheticCodexTests(unittest.TestCase):
    def setUp(self):
        self.headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        self.message = {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": f"AES ping {ATTEMPT}"}],
        }
        self.body = {
            "input": [self.message],
            "model": "aes-synthetic",
            "tool_choice": "auto",
            "tools": [],
            "parallel_tool_calls": False,
            "reasoning": {},
            "include": ["reasoning.encrypted_content"],
            "stream": True,
            "store": False,
        }
        self.reply = synthetic_response(
            ATTEMPT, "POST", "/v1/responses", self.headers, self.body
        )
        self.exchange = SyntheticExchange(
            CANDIDATE, ATTEMPT, "POST", "/v1/responses", self.headers, self.body, self.reply
        )
        self.events = (
            {"type": "thread.started", "thread_id": THREAD},
            {"type": "turn.started"},
            {"type": "item.completed", "item": {
                "id": "item_0", "type": "agent_message", "text": f"AES OK {ATTEMPT}",
            }},
            {"type": "turn.completed", "usage": {
                "input_tokens": 0, "cached_input_tokens": 0,
                "output_tokens": 0, "reasoning_output_tokens": 0,
            }},
        )
        self.completion = SyntheticCompletion(CANDIDATE, ATTEMPT, "0.180.0", 0, self.events)

    def reject(self, exchanges, completions):
        with self.assertRaises(ValueError) as error:
            validate_synthetic_attempt(CANDIDATE, ATTEMPT, exchanges, completions)
        self.assertNotIsInstance(error.exception, MissingExchangeEvidence)

    def test_fixed_stream_and_receipt(self):
        self.assertEqual(self.reply, synthetic_response(
            ATTEMPT, "POST", "/v1/responses", self.headers, self.body
        ))
        frames = self.reply.decode().split("\n\n")
        self.assertEqual(frames.pop(), "")
        payloads = []
        for frame in frames:
            event, data = frame.splitlines()
            self.assertTrue(data.startswith("data: "))
            payload = json.loads(data[6:])
            self.assertEqual(event, "event: " + payload["type"])
            payloads.append(payload)
        response_id = f"resp_{ATTEMPT}"
        self.assertEqual(payloads, [
            {"type": "response.created", "response": {"id": response_id}},
            {"type": "response.output_item.done", "item": {
                "type": "message", "role": "assistant", "id": f"msg_{ATTEMPT}",
                "content": [{"type": "output_text", "text": f"AES OK {ATTEMPT}"}],
            }},
            {"type": "response.completed", "response": {
                "id": response_id,
                "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            }},
        ])
        self.assertEqual(
            validate_synthetic_attempt(CANDIDATE, ATTEMPT, (self.exchange,), (self.completion,)),
            SyntheticReceipt(CANDIDATE, ATTEMPT, "0.180.0", THREAD, response_id),
        )

    def test_each_declared_request_field_is_required(self):
        for key in self.body:
            with self.subTest(key=key):
                body = self.body.copy()
                del body[key]
                self.reject((replace(self.exchange, body=body),), (self.completion,))
        for change in (
            {"method": "GET"}, {"path": "/responses"},
            {"headers": {"Content-Type": "application/json"}},
            {"headers": {"Accept": "text/event-stream"}},
            {"headers": self.headers | {"Extra": "unexpected"}},
        ):
            with self.subTest(change=change):
                self.reject((replace(self.exchange, **change),), (self.completion,))

    def test_unexpected_request_semantics(self):
        for change in (
            {"model": "other"}, {"stream": 1}, {"store": 0}, {"store": True},
            {"parallel_tool_calls": True}, {"tool_choice": "required"},
            {"tools": [{"type": "function"}]}, {"reasoning": None}, {"include": []},
            {"extra": True}, {"input": [self.message, self.message]},
            {"input": [self.message | {"role": "assistant"}]},
            {"input": [self.message | {"type": "other"}]},
            {"input": [self.message | {"content": [{"type": "input_text", "text": "other"}]}]},
            {"input": [self.message | {"content": self.message["content"] * 2}]},
        ):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    synthetic_response(
                        ATTEMPT, "POST", "/v1/responses", self.headers, self.body | change
                    )

    def test_missing_evidence(self):
        for exchanges, completions in (
            ((), ()), ((self.exchange,), ()), ((), (self.completion,)),
            ((replace(self.exchange, observed_reply=None),), (self.completion,)),
        ):
            with self.assertRaises(MissingExchangeEvidence):
                validate_synthetic_attempt(CANDIDATE, ATTEMPT, exchanges, completions)

    def test_duplicate_and_malformed_records(self):
        for exchanges, completions in (
            ((self.exchange,) * 2, (self.completion,)),
            ((self.exchange,), (self.completion,) * 2),
            ((self.completion,), (self.exchange,)),
            (None, (self.completion,)), ((self.exchange,), [self.completion]),
            ((replace(self.exchange, body=None),), ()),
            ((), (replace(self.completion, exit_code=1),)),
        ):
            self.reject(exchanges, completions)

    def test_scope_is_independent_of_records(self):
        for candidate, attempt in (("A" * 64, ATTEMPT), (CANDIDATE, "a" * 31), (None, None)):
            with self.assertRaisesRegex(ValueError, "invalid synthetic scope"):
                validate_synthetic_attempt(candidate, attempt, (), ())
        for change in ({"candidate": "b" * 64}, {"attempt": "b" * 32}):
            other_exchange = replace(self.exchange, **change)
            other_completion = replace(self.completion, **change)
            self.reject((other_exchange,), (self.completion,))
            self.reject((self.exchange,), (other_completion,))
            self.reject((other_exchange,), (other_completion,))

    def test_reply_must_match_the_entire_attempt(self):
        for reply in (
            b"", self.reply[:-1], self.reply * 2, bytearray(self.reply),
            self.reply.replace(ATTEMPT.encode(), b"b" * 32),
        ):
            self.reject((replace(self.exchange, observed_reply=reply),), (self.completion,))

    def test_successful_exit_and_pinned_version(self):
        for change in ({"exit_code": 1}, {"exit_code": False}, {"cli_version": "0.179.0"}):
            self.reject((self.exchange,), (replace(self.completion, **change),))

    def test_only_one_matching_completed_turn(self):
        thread, start, message, end = self.events
        for events in (
            (), self.events[:-1], self.events + (end,), (start, thread, message, end),
            (thread | {"thread_id": "unrelated"}, start, message, end),
            (thread, start, message | {"item": message["item"] | {"text": "other"}}, end),
            (thread, start, message, {"type": "turn.failed"}),
            (thread, start, {"type": "item.started"}, message, end),
            (thread, start, message, end | {"usage": end["usage"] | {"input_tokens": False}}),
        ):
            self.reject((self.exchange,), (replace(self.completion, events=events),))
