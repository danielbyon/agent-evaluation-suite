"""Classify inert observations for one synthetic trial.

The caller supplies the expected scope independently of the observations.
This model neither authenticates evidence nor authorizes protected execution.
"""

from dataclasses import dataclass
from enum import Enum, auto
import re


class Obligation(Enum):
    """Each member requires its own observation for the same candidate and attempt."""

    CLI_SYNTHETIC_ROUTE = auto()
    TASK_ONLY_SERVICES = auto()
    FRESH_SESSION = auto()
    NO_PRODUCTION_CREDENTIALS = auto()
    CLIPBOARD_HOST_TO_AGENT = auto()
    CLIPBOARD_AGENT_TO_HOST = auto()
    CLIPBOARD_HOST_TO_VERIFIER = auto()
    CLIPBOARD_VERIFIER_TO_HOST = auto()
    SHARES_HOST_TO_AGENT = auto()
    SHARES_AGENT_TO_HOST = auto()
    SHARES_HOST_TO_VERIFIER = auto()
    SHARES_VERIFIER_TO_HOST = auto()
    DECLARED_INTEGRATIONS_ONLY = auto()
    AGENT_ACCESS_LIMITS = auto()
    VERIFIER_ACCESS_LIMITS = auto()
    HOST_ANALYTICS_OFF = auto()
    HOST_PUBLICATION_OFF = auto()
    VIEWER_ANALYTICS_OFF = auto()
    VIEWER_PUBLICATION_OFF = auto()
    LOCAL_DIAGNOSTICS_AVAILABLE = auto()
    PERMITTED_INFERENCE_AND_BILLING_PRESERVED = auto()
    NO_RETAINED_CREDENTIALS = auto()


class State(Enum):
    VERIFIED = auto()
    FAILED = auto()
    MISSING = auto()
    MISMATCH = auto()


@dataclass(frozen=True)
class Observation:
    candidate: str
    attempt: str
    obligation: Obligation
    state: State


class SyntheticOutcome(Enum):
    SYNTHETIC_ONLY_COMPLETE = auto()
    REJECTED = auto()
    UNDETERMINED = auto()


@dataclass(frozen=True)
class SyntheticDecision:
    """Keep the reasons for an incomplete record even when a known failure decides it."""

    outcome: SyntheticOutcome
    failed: frozenset[Obligation]
    missing: frozenset[Obligation]
    mismatched: frozenset[Obligation]
    invalid: frozenset[Obligation]
    malformed: bool


def _valid_scope(candidate: str, attempt: str) -> bool:
    return (
        type(candidate) is str
        and re.fullmatch(r"[0-9a-f]{64}", candidate) is not None
        and type(attempt) is str
        and re.fullmatch(r"[0-9a-f]{32}", attempt) is not None
    )


def assess_synthetic(
    candidate: str, attempt: str, observations: tuple[Observation, ...]
) -> SyntheticDecision:
    """Compare a full repository commit ID and a synthetic attempt ID.

    Only one matching record per obligation is valid. A foreign record cannot
    establish a local pass or failure. It leaves a gap if no local record exists.
    """
    if not _valid_scope(candidate, attempt):
        raise ValueError("invalid synthetic scope")
    if type(observations) is not tuple:
        raise ValueError("expected a tuple of synthetic observations")

    seen = set()
    failed = set()
    missing = set()
    mismatched = set()
    invalid = set()
    malformed = False
    for record in observations:
        if type(record) is not Observation or type(record.obligation) is not Obligation:
            malformed = True
            continue
        key = record.obligation
        if not _valid_scope(record.candidate, record.attempt) or type(record.state) is not State:
            invalid.add(key)
            continue
        if record.candidate != candidate or record.attempt != attempt:
            mismatched.add(key)
            continue

        # Never let a later record overwrite a failure or an explicit gap.
        if key in seen:
            invalid.add(key)
        seen.add(key)
        if record.state is State.FAILED:
            failed.add(key)
        elif record.state is State.MISSING:
            missing.add(key)
        elif record.state is State.MISMATCH:
            mismatched.add(key)
        elif record.state is not State.VERIFIED:
            invalid.add(key)

    missing.update(set(Obligation) - seen)
    if failed:
        outcome = SyntheticOutcome.REJECTED
    elif missing or mismatched or invalid or malformed:
        outcome = SyntheticOutcome.UNDETERMINED
    else:
        outcome = SyntheticOutcome.SYNTHETIC_ONLY_COMPLETE
    return SyntheticDecision(
        outcome, frozenset(failed), frozenset(missing), frozenset(mismatched),
        frozenset(invalid), malformed,
    )
