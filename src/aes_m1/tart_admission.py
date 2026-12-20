"""Compare trusted native observations; this module cannot discover or run Tart."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import re

from .native_swift import _BASE_NAME, FixtureLease, FixtureState, StageError
from .tart import TART_REVISION, TART_VERSION

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


class NetworkProfile(Enum):
    PRIVATE_DISCARD = "private-net-fd-discard-no-egress"
    DEFAULT_NAT = "default-nat"


@dataclass(frozen=True)
class VerifiedNativeInputs:
    """Values from the trusted verifier, not from a receipt or a guest."""

    lease: FixtureLease
    tart_path: Path
    tart_digest: str
    upstream_digest: str
    private_parent: Path
    owner_uid: int
    base_name: str


@dataclass(frozen=True)
class StagedBaseReceipt:
    """Trusted observations, including canonical paths and a locally staged base.

    Comparing these fields does not authenticate their source, verify the image,
    inspect the filesystem, or attest to actual network/guest-agent behavior.
    No execution path presently produces or consumes this receipt.
    """

    lease: FixtureLease
    tart_path: Path
    tart_version: str
    tart_revision: str
    tart_digest: str
    upstream_digest: str
    workspace: Path
    owner_uid: int
    directory_mode: int
    base_name: str
    platform: tuple[str, str]
    network: NetworkProfile | None
    separate_guest_agent: bool
    staged_locally: bool


@dataclass(frozen=True)
class StagedBaseMatch:
    lease: FixtureLease
    workspace: Path
    base_name: str
    cleanup: str = "not_attempted"


def validate_staged_base(
    state: FixtureState,
    expected: VerifiedNativeInputs,
    receipt: StagedBaseReceipt | None,
) -> StagedBaseMatch:
    """Compare one receipt against independently verified inputs. Never retry."""
    try:
        state.require(expected.lease)
    except StageError as exc:
        raise StageError("native_preflight", cleanup="not_attempted") from exc

    workspace = expected.private_parent / expected.lease.name
    if (
        receipt is None
        or receipt.lease is not expected.lease
        or not all(
            path.anchor == "/" and len(path.parts) > 1 and ".." not in path.parts
            for path in (expected.tart_path, expected.private_parent)
        )
        or ".tart" in expected.private_parent.parts
        or expected.owner_uid <= 0
        or not _BASE_NAME.fullmatch(expected.base_name)
        or not _DIGEST.fullmatch(expected.tart_digest)
        or not _DIGEST.fullmatch(expected.upstream_digest)
        or receipt.tart_path != expected.tart_path
        or (receipt.tart_version, receipt.tart_revision) != (TART_VERSION, TART_REVISION)
        or receipt.tart_digest != expected.tart_digest
        or receipt.upstream_digest != expected.upstream_digest
        or receipt.workspace != workspace
        or (receipt.owner_uid, receipt.directory_mode) != (expected.owner_uid, 0o700)
        or receipt.base_name != expected.base_name
        or receipt.staged_locally is not True
        or receipt.platform != ("Darwin", "arm64")
        or receipt.network is not NetworkProfile.PRIVATE_DISCARD
        or receipt.separate_guest_agent is not True
    ):
        raise StageError("native_preflight", cleanup="not_attempted")
    return StagedBaseMatch(expected.lease, workspace, expected.base_name)
