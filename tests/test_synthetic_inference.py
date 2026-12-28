"""Exercise the offline fixture without a CLI, sockets or provider credentials."""

import json
import unittest

from aes_m1.synthetic_inference import MissingExchangeEvidence, SyntheticResponses


ATTEMPT = "0123456789abcdef" * 2
OTHER = "a" * 32


def request(attempt=ATTEMPT):
    return {
        "method": "POST",
        "path": "/v1/responses",
        "headers": {"Content-Type": "application/json"},
        "body": {
            "model": "aes-synthetic",
            "stream": True,
            "input": [{
                "role": "user",
                "content": [{"type": "input_text", "text": f"AES ping {attempt}"}],
            }],
        },
    }


class SyntheticResponsesTests(unittest.TestCase):
    def test_one_text_message_and_zero_usage(self):
        fixture = SyntheticResponses(ATTEMPT)
        stream = fixture.respond(**request())
        fixture.verify(stream)
        self.assertEqual(stream, SyntheticResponses(ATTEMPT).respond(**request()))

        frames = stream.decode("utf-8").split("\n\n")
        self.assertEqual(frames.pop(), "")
        events = []
        for frame in frames:
            name, data = frame.split("\n")
            self.assertTrue(data.startswith("data: "))
            event = json.loads(data.removeprefix("data: "))
            self.assertEqual(name, "event: " + event["type"])
            events.append(event)

        self.assertEqual(events, [
            {"type": "response.created", "response": {"id": f"resp_{ATTEMPT}"}},
            {
                "type": "response.output_item.done",
                "item": {
                    "id": f"msg_{ATTEMPT}",
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": f"AES OK {ATTEMPT}"}],
                },
            },
            {
                "type": "response.completed",
                "response": {
                    "id": f"resp_{ATTEMPT}",
                    "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
                },
            },
        ])

    def test_attempt_id_is_bounded_and_cannot_add_event_lines(self):
        for value in (None, "", ATTEMPT[:-1], ATTEMPT + "0", ATTEMPT.upper(), ATTEMPT + "\n"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                SyntheticResponses(value)

    def test_only_the_declared_request_is_accepted(self):
        body = request()["body"]
        for change in (
            {"method": "GET"},
            {"path": "/v1/responses?extra=1"},
            {"path": "https://example.invalid/v1/responses"},
            {"headers": {**request()["headers"], "Authorization": "synthetic-marker"}},
            {"body": None},
            {"body": body | {"model": "other"}},
            {"body": body | {"stream": 1}},
            {"body": body | {"stream": False}},
            {"body": body | {"input": []}},
            {"body": body | {"previous_response_id": "resp_other"}},
            {"body": body | {"tools": []}},
            request(OTHER),
        ):
            with self.subTest(change=change):
                fixture = SyntheticResponses(ATTEMPT)
                with self.assertRaisesRegex(ValueError, "^unexpected synthetic request$"):
                    fixture.respond(**(request() | change))
                with self.assertRaisesRegex(ValueError, "invalid synthetic request history"):
                    fixture.verify(None)
                with self.assertRaisesRegex(ValueError, "duplicate"):
                    fixture.respond(**request())

    def test_replay_invalidates_the_first_reply(self):
        fixture = SyntheticResponses(ATTEMPT)
        first = fixture.respond(**request())
        with self.assertRaisesRegex(ValueError, "duplicate"):
            fixture.respond(**request())
        with self.assertRaisesRegex(ValueError, "invalid"):
            fixture.verify(first)

    def test_missing_request_or_missing_observation_cannot_pass(self):
        fixture = SyntheticResponses(ATTEMPT)
        other_run = SyntheticResponses(ATTEMPT).respond(**request())
        with self.assertRaises(MissingExchangeEvidence):
            fixture.verify(other_run)
        fixture.respond(**request())
        with self.assertRaises(MissingExchangeEvidence):
            fixture.verify(None)

    def test_truncated_duplicate_malformed_and_foreign_streams_are_rejected(self):
        fixture = SyntheticResponses(ATTEMPT)
        stream = fixture.respond(**request())
        foreign = SyntheticResponses(OTHER).respond(**request(OTHER))
        for observed in (
            b"",
            stream.split(b"event: response.completed")[0],
            stream + stream,
            stream.replace(b"data: ", b"data: {", 1),
            foreign,
        ):
            with self.subTest(observed=observed), self.assertRaisesRegex(ValueError, "invalid"):
                fixture.verify(observed)
