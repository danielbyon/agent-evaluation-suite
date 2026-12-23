"""Check the in-memory M1 candidate fixture without executing its contents."""

from dataclasses import dataclass
from enum import Enum, auto


@dataclass(frozen=True)
class File:
    path: str
    data: bytes
    tracked: bool = True


BASELINE = (
    File("Sources/Existing.swift", b"let value = 1\n"),
    File("Sources/Removed.swift", b"let obsolete = true\n"),
    File("Sources/Stable.swift", b"let stable = true\n"),
)
_REQUIRED = {"Sources/Added.swift", "Sources/Extra.swift"}
_OPTIONAL = "Notes.txt"


@dataclass(frozen=True)
class CaptureIdentity:
    attempt: str
    baseline: tuple[File, ...] = BASELINE
    contract: str = "m1-candidate-v1"

    def valid_for_fixture(self) -> bool:
        return bool(self.attempt) and self == CaptureIdentity(self.attempt)


@dataclass(frozen=True)
class SourceObservation:
    """The controller supplies the full inventory after the writer stops."""

    identity: CaptureIdentity
    files: tuple[File, ...]
    quiescent: bool
    voluntary_completion: bool


class Operation(Enum):
    ADD = auto()
    EDIT = auto()
    DELETE = auto()
    UNTRACKED = auto()


_ALLOWED = {
    "Sources/Added.swift": Operation.ADD,
    "Sources/Existing.swift": Operation.EDIT,
    "Sources/Removed.swift": Operation.DELETE,
    "Sources/Extra.swift": Operation.UNTRACKED,
    _OPTIONAL: Operation.UNTRACKED,
}
_PATHS = {file.path for file in BASELINE} | _ALLOWED.keys()


@dataclass(frozen=True)
class Change:
    path: str
    operation: Operation
    data: bytes | None = None


@dataclass(frozen=True)
class CapturedCandidate:
    identity: CaptureIdentity
    changes: tuple[Change, ...]


@dataclass(frozen=True)
class ReconstructionReceipt:
    """A separate destination observation, including files left unchanged."""

    identity: CaptureIdentity
    files: tuple[File, ...]
    transfer_verified: bool


class Disposition(Enum):
    ELIGIBLE = auto()
    REQUIRED_OMISSION = auto()
    UNDETERMINED = auto()
    REJECTED = auto()


class UnexpectedArtifact(ValueError):
    """The fixture does not authorize this entry or its metadata."""


def _inventory(files: tuple[File, ...]) -> dict[str, File]:
    inventory = {}
    for file in files:
        if type(file.path) is not str:
            raise UnexpectedArtifact
        tracked = _ALLOWED.get(file.path) is not Operation.UNTRACKED
        if (file.path not in _PATHS or file.path in inventory
                or type(file.data) is not bytes or file.tracked is not tracked):
            raise UnexpectedArtifact
        inventory[file.path] = file
    return inventory


def reconstruct(candidate: CapturedCandidate) -> tuple[File, ...]:
    """Apply each declared change once to a fresh copy of the fixed baseline."""
    files = _inventory(BASELINE)
    seen = set()
    for change in candidate.changes:
        path = change.path
        if type(path) is not str:
            raise UnexpectedArtifact
        if path in seen or path not in _ALLOWED or _ALLOWED[path] is not change.operation:
            raise UnexpectedArtifact
        seen.add(path)
        if change.operation is Operation.DELETE:
            if change.data is not None:
                raise UnexpectedArtifact
            del files[path]
        else:
            if type(change.data) is not bytes:
                raise UnexpectedArtifact
            files[path] = File(path, change.data, change.operation is not Operation.UNTRACKED)
    return tuple(files.values())


def validate_capture(
    expected: CaptureIdentity, source: SourceObservation, candidate: CapturedCandidate | None,
) -> bool:
    """Check each matching record even if the other one is missing or unrelated."""
    if not expected.valid_for_fixture():
        return False
    observed = _inventory(source.files) if source.identity == expected else None
    if candidate is None or candidate.identity != expected:
        return False
    captured = _inventory(reconstruct(candidate))
    return source.quiescent is True and observed == captured


def classify_capture(
    expected: CaptureIdentity,
    source: SourceObservation,
    candidate: CapturedCandidate | None,
    receipt: ReconstructionReceipt | None,
) -> Disposition:
    """Only a verified, voluntary submission can establish a required omission.

    Rejection concerns the artifact. The caller keeps independently established
    boundary violations separate because a collector can introduce an entry.
    """
    if not expected.valid_for_fixture():
        return Disposition.UNDETERMINED
    try:
        capture_verified = validate_capture(expected, source, candidate)
        if receipt is None or receipt.identity != expected:
            return Disposition.UNDETERMINED
        # A matching receipt can reveal an unexpected entry even if the
        # transfer stopped before the complete inventory could be verified.
        destination = _inventory(receipt.files)
        if not capture_verified or receipt.transfer_verified is not True:
            return Disposition.UNDETERMINED
        if destination != _inventory(source.files) or source.voluntary_completion is not True:
            return Disposition.UNDETERMINED
    except UnexpectedArtifact:
        return Disposition.REJECTED
    if _REQUIRED - destination.keys():
        return Disposition.REQUIRED_OMISSION
    return Disposition.ELIGIBLE
