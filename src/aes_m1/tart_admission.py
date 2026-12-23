"""Compare trusted native observations; this module cannot discover or run Tart."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import re
from typing import TYPE_CHECKING, Protocol

from .native_swift import _BASE_NAME, FixtureLease, FixtureState, StageError
from .tart import TART_REVISION, TART_VERSION

if TYPE_CHECKING:
    from .tart_host import _FileStamp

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
    workspace: Path | None = None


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
    platform: tuple[str, str] | None
    network: NetworkProfile | None
    separate_guest_agent: bool
    staged_locally: bool


@dataclass(frozen=True)
class StagedBaseMatch:
    lease: FixtureLease
    workspace: Path
    base_name: str
    cleanup: str = "not_attempted"


def _refused() -> StageError:
    return StageError("native_preflight", cleanup="not_attempted")


def _reserved_workspace(state: FixtureState, expected: VerifiedNativeInputs) -> Path:
    try:
        state.require(expected.lease)
    except StageError as exc:
        raise _refused() from exc
    workspace = expected.workspace or expected.private_parent / expected.lease.name
    if (
        not all(
            path.anchor == "/" and len(path.parts) > 1 and ".." not in path.parts
            for path in (expected.tart_path, expected.private_parent, workspace)
        )
        or workspace.parent != expected.private_parent
        or ".tart" in workspace.parts
        or ".tart" in expected.private_parent.parts
        or expected.owner_uid <= 0
        or not _BASE_NAME.fullmatch(expected.base_name)
        or not _DIGEST.fullmatch(expected.tart_digest)
        or not _DIGEST.fullmatch(expected.upstream_digest)
    ):
        raise _refused()
    return workspace


def _validate_local_base(
    state: FixtureState,
    expected: VerifiedNativeInputs,
    receipt: StagedBaseReceipt | None,
) -> StagedBaseMatch:
    """Compare one receipt against independently verified inputs. Never retry."""
    workspace = _reserved_workspace(state, expected)
    if (
        receipt is None
        or receipt.lease is not expected.lease
        or receipt.tart_path != expected.tart_path
        or (receipt.tart_version, receipt.tart_revision) != (TART_VERSION, TART_REVISION)
        or receipt.tart_digest != expected.tart_digest
        or receipt.upstream_digest != expected.upstream_digest
        or receipt.workspace != workspace
        or (receipt.owner_uid, receipt.directory_mode) != (expected.owner_uid, 0o700)
        or receipt.base_name != expected.base_name
        or receipt.staged_locally is not True
    ):
        raise _refused()
    return StagedBaseMatch(expected.lease, workspace, expected.base_name)


def validate_staged_base(
    state: FixtureState,
    expected: VerifiedNativeInputs,
    receipt: StagedBaseReceipt | None,
) -> StagedBaseMatch:
    match = _validate_local_base(state, expected, receipt)
    if (
        receipt is None
        or receipt.platform != ("Darwin", "arm64")
        or receipt.network is not NetworkProfile.PRIVATE_DISCARD
        or receipt.separate_guest_agent is not True
    ):
        raise _refused()
    return match


@dataclass(frozen=True)
class ObservedPreStagedBase:
    """Facts established by the trusted host source, never by task input."""

    staged: StagedBaseReceipt
    allocation: FixtureLease | None
    directory_identity: tuple[int, int] | None
    official_signature_verified: bool
    archive_digest: str
    operator_provenance_verified: bool
    base_directory_identity: tuple[int, int] | None = None
    observed_manifest_digest: str | None = None


class PreStagedEvidenceSource(Protocol):
    """Read only the exact authorized local inputs; never acquire a missing base."""

    def inspect(self, workspace: Path, tart_path: Path) -> ObservedPreStagedBase | None: ...


@dataclass(frozen=True)
class _BaseSlotCustody:
    """Operator-verified inputs for checking one reserved slot before an image exists.

    The operator binds the launcher and its signed archive to the approved
    inputs independently of the lookup. These facts cannot admit a guest.
    """

    expected: VerifiedNativeInputs
    archive_digest: str
    official_signature_verified: bool
    operator_provenance_verified: bool
    workspace_identity: tuple[int, int]
    vms_identity: tuple[int, int]
    launcher_stamp: _FileStamp


def _observe_pre_staged_base(
    state: FixtureState,
    expected: VerifiedNativeInputs,
    approved_archive_digest: str | None,
    source: PreStagedEvidenceSource | None,
) -> ObservedPreStagedBase:
    """Check injected pre-staged evidence; no default verifier or native execution.

    The trusted caller separately authorizes the source and archive. A reservation
    or a matching receipt does not prove an actual local allocation. The source
    must independently bind the stable directory identity to the same owned lease,
    verify the launcher signature, and establish archive-to-image provenance.
    """
    workspace = _reserved_workspace(state, expected)
    if source is None or approved_archive_digest is None or not _DIGEST.fullmatch(approved_archive_digest):
        raise _refused()
    try:
        evidence = source.inspect(workspace, expected.tart_path)
    except OSError as exc:
        raise _refused() from exc
    if (
        evidence is None
        or evidence.allocation is not expected.lease
        or evidence.directory_identity is None
        or len(evidence.directory_identity) != 2
        or any(type(value) is not int or value <= 0 for value in evidence.directory_identity)
        or evidence.official_signature_verified is not True
        or evidence.archive_digest != approved_archive_digest
        or evidence.operator_provenance_verified is not True
    ):
        raise _refused()
    return evidence


@dataclass(frozen=True)
class PrebootMatch:
    local: StagedBaseMatch
    tart_path: Path
    tart_digest: str
    owner_uid: int
    directory_identity: tuple[int, int]
    base_directory_identity: tuple[int, int]
    upstream_digest: str

    @property
    def workspace(self) -> Path:
        return self.local.workspace


def inspect_preboot(
    state: FixtureState,
    expected: VerifiedNativeInputs,
    approved_archive_digest: str | None,
    source: PreStagedEvidenceSource | _BaseSlotCustody | None = None,
) -> PrebootMatch:
    """Require positive staging evidence for admission. Slot custody can only refuse."""
    if isinstance(source, _BaseSlotCustody):
        from .tart_host import _ExactBaseDiagnostic, _diagnose_exact_base

        if (
            source.expected != expected
            or not isinstance(approved_archive_digest, str)
            or not _DIGEST.fullmatch(approved_archive_digest)
            or source.archive_digest != approved_archive_digest
            or source.official_signature_verified is not True
            or source.operator_provenance_verified is not True
        ):
            raise _refused()
        diagnostic = _diagnose_exact_base(
            state, expected, workspace_identity=source.workspace_identity,
            vms_identity=source.vms_identity, launcher_stamp=source.launcher_stamp,
        )
        if diagnostic is _ExactBaseDiagnostic.ABSENT:
            raise StageError("provisioning", cleanup="not_attempted")
        raise _refused()

    evidence = _observe_pre_staged_base(state, expected, approved_archive_digest, source)
    local = _validate_local_base(state, expected, evidence.staged)
    base_identity = evidence.base_directory_identity
    if (
        evidence.directory_identity is None
        or base_identity is None
        or len(base_identity) != 2
        or any(type(value) is not int or value <= 0 for value in base_identity)
        or base_identity == evidence.directory_identity
        or evidence.observed_manifest_digest != expected.upstream_digest
    ):
        raise _refused()
    return PrebootMatch(
        local, expected.tart_path, expected.tart_digest, expected.owner_uid,
        evidence.directory_identity, base_identity, expected.upstream_digest,
    )


def inspect_pre_staged_base(
    state: FixtureState,
    expected: VerifiedNativeInputs,
    approved_archive_digest: str | None,
    source: PreStagedEvidenceSource | None = None,
) -> StagedBaseMatch:
    evidence = _observe_pre_staged_base(state, expected, approved_archive_digest, source)
    return validate_staged_base(state, expected, evidence.staged)
