"""Compare one synthetic Responses exchange with a synthetic Codex completion.

The request follows openai/codex rust-v0.180.0 (cc8ab2ea), codex-rs/
codex-api/src/common.rs (ResponsesApiRequest) and core/src/client.rs
(build_responses_request). The fixture selects one ordinary streaming shape
with empty tools, no optional metadata and a single user message. It takes
decoded fields, so raw framing and duplicate JSON keys are outside its scope.
"""

from dataclasses import dataclass
import re
from uuid import UUID

from .synthetic_inference import MissingExchangeEvidence, _events


CLI_VERSION = "0.180.0"


@dataclass(frozen=True)
class SyntheticExchange:
    candidate: str
    attempt: str
    method: str
    path: str
    headers: dict[str, str]
    body: dict[str, object]
    observed_reply: bytes | None


@dataclass(frozen=True)
class SyntheticCompletion:
    """One process result and its ordered, decoded noninteractive JSON events."""

    candidate: str
    attempt: str
    cli_version: str
    exit_code: int
    events: tuple[dict[str, object], ...]


@dataclass(frozen=True)
class SyntheticReceipt:
    """Matching examples only. This cannot attest to a run or authorize one."""

    candidate: str
    attempt: str
    cli_version: str
    thread_id: str
    response_id: str


def _matches(actual: object, expected: object) -> bool:
    """Compare the fixed shapes strictly, including booleans versus numbers."""
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            _matches(actual[key], value) for key, value in expected.items()
        )
    if isinstance(expected, (list, tuple)):
        return len(actual) == len(expected) and all(
            _matches(a, e) for a, e in zip(actual, expected)
        )
    return actual == expected


def synthetic_response(
    attempt: str, method: str, path: str, headers: dict[str, str], body: dict[str, object]
) -> bytes:
    """Return the fixed event stream for the two declared headers and exact body."""
    if type(attempt) is not str or not re.fullmatch(r"[0-9a-f]{32}", attempt):
        raise ValueError("invalid synthetic attempt")
    expected_headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    expected_body = {
        "model": "aes-synthetic",
        "stream": True,
        "input": [{
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": f"AES ping {attempt}"}],
        }],
        "tools": [],
        "tool_choice": "auto",
        "parallel_tool_calls": False,
        "reasoning": {},
        "store": False,
        "include": ["reasoning.encrypted_content"],
    }
    if not _matches(
        (method, path, headers, body),
        ("POST", "/v1/responses", expected_headers, expected_body),
    ):
        raise ValueError("unexpected synthetic Codex request")
    return _events(attempt)


def validate_synthetic_attempt(
    candidate: str,
    attempt: str,
    exchanges: tuple[SyntheticExchange, ...],
    completions: tuple[SyntheticCompletion, ...],
) -> SyntheticReceipt:
    """Require one exchange and one completion for an independently supplied scope.

    The synthetic thread UUID derives from the public attempt. The fixture
    fixes the message ID and usage counts too. None prove session freshness.
    """
    if (
        type(candidate) is not str or not re.fullmatch(r"[0-9a-f]{64}", candidate)
        or type(attempt) is not str or not re.fullmatch(r"[0-9a-f]{32}", attempt)
    ):
        raise ValueError("invalid synthetic scope")
    for records, kind in ((exchanges, SyntheticExchange), (completions, SyntheticCompletion)):
        if type(records) is not tuple or len(records) > 1:
            raise ValueError("expected at most one record of each kind")
        if records:
            record = records[0]
            if type(record) is not kind or not _matches(
                (record.candidate, record.attempt), (candidate, attempt)
            ):
                raise ValueError("invalid or unrelated synthetic record")

    if exchanges:
        exchange = exchanges[0]
        reply = synthetic_response(
            attempt, exchange.method, exchange.path, exchange.headers, exchange.body
        )
        if exchange.observed_reply is not None and not _matches(exchange.observed_reply, reply):
            raise ValueError("incorrect synthetic reply")

    thread_id = str(UUID(hex=attempt))
    if completions:
        completion = completions[0]
        expected_events = (
            {"type": "thread.started", "thread_id": thread_id},
            {"type": "turn.started"},
            {"type": "item.completed", "item": {
                "id": "item_0", "type": "agent_message", "text": f"AES OK {attempt}",
            }},
            {"type": "turn.completed", "usage": {
                "input_tokens": 0, "cached_input_tokens": 0,
                "output_tokens": 0, "reasoning_output_tokens": 0,
            }},
        )
        if not _matches(
            (completion.cli_version, completion.exit_code, completion.events),
            (CLI_VERSION, 0, expected_events),
        ):
            raise ValueError("incorrect synthetic completion")

    if not exchanges or exchanges[0].observed_reply is None or not completions:
        raise MissingExchangeEvidence("incomplete synthetic attempt")
    return SyntheticReceipt(candidate, attempt, CLI_VERSION, thread_id, f"resp_{attempt}")
