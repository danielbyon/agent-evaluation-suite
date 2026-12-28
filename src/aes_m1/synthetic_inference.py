"""A single offline Responses exchange for a public synthetic attempt.

The caller supplies decoded request fields and receives server-sent event bytes.
The fixture opens no listener. Its exact request shape and byte comparisons apply
only to these synthetic examples, not to arbitrary Codex traffic.
"""

import json
import re


class MissingExchangeEvidence(ValueError):
    """The request or its observed reply is unavailable for comparison."""


def _events(attempt: str) -> bytes:
    response_id = f"resp_{attempt}"
    events = (
        {"type": "response.created", "response": {"id": response_id}},
        {
            "type": "response.output_item.done",
            "item": {
                "type": "message",
                "role": "assistant",
                "id": f"msg_{attempt}",
                "content": [{"type": "output_text", "text": f"AES OK {attempt}"}],
            },
        },
        {
            "type": "response.completed",
            "response": {
                "id": response_id,
                "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            },
        },
    )
    return "".join(
        f"event: {event['type']}\ndata: {json.dumps(event, separators=(',', ':'))}\n\n"
        for event in events
    ).encode("utf-8")


class SyntheticResponses:
    """Use one instance per serial attempt. A second request invalidates the exchange."""

    def __init__(self, attempt: str):
        if not isinstance(attempt, str) or not re.fullmatch(r"[0-9a-f]{32}", attempt):
            raise ValueError("expected a 32-digit lowercase hexadecimal attempt ID")
        self._attempt = attempt
        self._received = False
        self._reply: bytes | None = None

    def respond(
        self, method: str, path: str, headers: dict[str, str], body: dict[str, object]
    ) -> bytes:
        """Accept only the fixed streaming request. Never retain rejected input."""
        if self._received:
            self._reply = None
            raise ValueError("duplicate synthetic request")
        self._received = True
        expected = {
            "model": "aes-synthetic",
            "stream": True,
            "input": [{
                "role": "user",
                "content": [{"type": "input_text", "text": f"AES ping {self._attempt}"}],
            }],
        }
        if (
            method != "POST"
            or path != "/v1/responses"
            or headers != {"Content-Type": "application/json"}
            or not isinstance(body, dict)
            or body.get("stream") is not True
            or body != expected
        ):
            raise ValueError("unexpected synthetic request")
        self._reply = _events(self._attempt)
        return self._reply

    def verify(self, observed: bytes | None) -> None:
        """Require the complete fixture stream from the sole accepted request."""
        if self._received and self._reply is None:
            raise ValueError("invalid synthetic request history")
        if not self._received or observed is None:
            raise MissingExchangeEvidence("missing synthetic exchange evidence")
        if observed != self._reply:
            raise ValueError("invalid synthetic exchange")
