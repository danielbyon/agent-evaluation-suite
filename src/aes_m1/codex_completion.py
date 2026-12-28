"""Check a fixed ping against decoded Codex 0.180.0 noninteractive JSON events.

The caller supplies one complete process observation and an independent
expected scope. These comparisons do not establish how the events were
collected, whether a guest ran, or where inference was routed.
"""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class PingObservation:
    candidate: str
    attempt: str
    cli_version: str
    exit_code: int
    events: tuple[dict[str, object], ...]


@dataclass(frozen=True)
class ResponseIdentity:
    """An optional ID observed separately on the same attempt's Responses stream."""

    candidate: str
    attempt: str
    response_id: str


@dataclass(frozen=True)
class PingReceipt:
    """The assistant item ID belongs to the CLI. Only the provider supplies a response ID."""

    candidate: str
    attempt: str
    cli_version: str
    exit_code: int
    thread_id: str
    message_id: str
    response_id: str | None


def _identifier(value: object) -> str:
    """Keep opaque IDs verbatim within the ping receipt's size limit."""
    if (
        type(value) is not str or not 1 <= len(value) <= 256
        or not value.isprintable() or any(c.isspace() for c in value)
    ):
        raise ValueError("invalid ping identifier")
    return value


def verify_ping_completion(
    candidate: str,
    attempt: str,
    observation: PingObservation,
    *,
    response: ResponseIdentity | None = None,
) -> PingReceipt:
    """Accept one message in one completed turn, with no extra events.

    The documented exec JSON stream identifies the thread and the completed
    agent message. Usage counts vary and are outside this completion check.
    """
    if (
        type(candidate) is not str or not re.fullmatch(r"[0-9a-f]{64}", candidate)
        or type(attempt) is not str or not re.fullmatch(r"[0-9a-f]{32}", attempt)
    ):
        raise ValueError("invalid expected ping scope")
    if type(observation) is not PingObservation or (
        response is not None and type(response) is not ResponseIdentity
    ):
        raise ValueError("invalid ping evidence")
    for record in (observation, response):
        if record is not None and (
            type(record.candidate) is not str or record.candidate != candidate
            or type(record.attempt) is not str or record.attempt != attempt
        ):
            raise ValueError("unrelated ping evidence")
    if (
        type(observation.cli_version) is not str or observation.cli_version != "0.180.0"
        or type(observation.exit_code) is not int or observation.exit_code != 0
    ):
        raise ValueError("unexpected Codex version or process result")

    events = observation.events
    expected = ("thread.started", "turn.started", "item.completed", "turn.completed")
    if (
        type(events) is not tuple or len(events) != len(expected)
        or any(type(event) is not dict or event.get("type") != kind
               for event, kind in zip(events, expected))
    ):
        raise ValueError("expected one completed ping turn")
    thread, _, completed, turn = events
    item = completed.get("item")
    if (
        type(item) is not dict or item.get("type") != "agent_message"
        or item.get("text") != f"AES OK {attempt}"
        or type(turn.get("usage")) is not dict
    ):
        raise ValueError("invalid ping completion")
    return PingReceipt(
        candidate, attempt, observation.cli_version, observation.exit_code,
        _identifier(thread.get("thread_id")), _identifier(item.get("id")),
        _identifier(response.response_id) if response is not None else None,
    )
