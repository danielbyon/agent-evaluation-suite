"""Offline staging for the two public M1 candidate controls."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory
from typing import Protocol

from .candidate import (
    CaptureIdentity, CapturedCandidate, Change, Disposition, Operation,
    ReconstructionReceipt, SourceObservation, classify_capture, validate_capture,
)
from .native_swift import FixtureLease, FixtureState, StageError


class SyntheticControl(Enum):
    POSITIVE = "positive"
    OMIT_EXTRA = "omit-extra"


_CHANGES = (
    Change("Sources/Added.swift", Operation.ADD, b"let added = true\n"),
    Change("Sources/Existing.swift", Operation.EDIT, b"let value = 2\n"),
    Change("Sources/Removed.swift", Operation.DELETE),
    Change("Sources/Extra.swift", Operation.UNTRACKED, b"let extra = 3\n"),
)


@dataclass(frozen=True)
class StagingReceipt:
    """Both staging reads precede the independent destination observation."""

    exported: CapturedCandidate
    imported: CapturedCandidate

    def classify(
        self, expected: CaptureIdentity, source: SourceObservation,
        destination: ReconstructionReceipt | None,
    ) -> Disposition:
        # Check both reads even on disagreement. Either can independently
        # establish rejection, but neither can attest guest completion.
        results = (
            classify_capture(expected, source, self.exported, destination),
            classify_capture(expected, source, self.imported, destination),
        )
        if Disposition.REJECTED in results:
            return Disposition.REJECTED
        if Disposition.UNDETERMINED in results:
            return Disposition.UNDETERMINED
        return results[0]


@dataclass(frozen=True)
class StagedFixture:
    """Tart directory options for separate guests, valid only inside the context."""

    source_share: str
    destination_share: str
    receipt: StagingReceipt


class _Directories:
    """Own exactly two fresh directories for the caller's context."""

    def __init__(self, identity: CaptureIdentity, control: SyntheticControl, cleanup: ExitStack):
        if (
            type(identity) is not CaptureIdentity or not identity.valid_for_fixture()
            or not re.fullmatch("[0-9a-f]{32}", identity.attempt)
            or type(control) is not SyntheticControl
        ):
            raise ValueError("invalid synthetic trial")
        self.identity = identity
        self.changes = tuple(
            c for c in _CHANGES
            if control is SyntheticControl.POSITIVE or c.operation is not Operation.UNTRACKED
        )
        prefix = f"aes-{identity.attempt}"
        export = cleanup.enter_context(TemporaryDirectory(prefix=f"{prefix}-export-"))
        staging = cleanup.enter_context(TemporaryDirectory(prefix=f"{prefix}-import-"))
        # Tart uses colons to delimit the share name, host path and options.
        if ":" in export or ":" in staging:
            raise ValueError("ambiguous Tart directory")
        self.export, self.staging = Path(export), Path(staging)

    @property
    def source_share(self) -> str:
        return f"--dir=export:{self.export}"

    @property
    def destination_share(self) -> str:
        return f"--dir=import:{self.staging}:ro"

    def read_export(self) -> CapturedCandidate:
        """Only the three fixed payload names can supply bytes. Deletion is explicit."""
        names = {Path(c.path).name for c in self.changes if c.operation is not Operation.DELETE}
        if {entry.name for entry in self.export.iterdir()} != names:
            raise ValueError("incomplete or unexpected synthetic export")
        exported = []
        for change in self.changes:
            if change.operation is Operation.DELETE:
                exported.append(change)
                continue
            with (self.export / Path(change.path).name).open("rb") as reader:
                data = reader.read(len(change.data) + 1)
            if data != change.data:
                raise ValueError("incomplete synthetic export")
            exported.append(replace(change, data=data))
        return CapturedCandidate(self.identity, tuple(exported))

    def prepare_import(self, source: SourceObservation | None = None) -> StagingReceipt:
        exported = self.read_export()
        if source is not None and (
            not validate_capture(self.identity, source, exported)
            or source.voluntary_completion is not True
        ):
            raise StageError("capture")
        imported = []
        for change in exported.changes:
            if change.operation is Operation.DELETE:
                imported.append(change)
                continue
            target = self.staging / Path(change.path).name
            with target.open("xb") as writer:
                writer.write(change.data)
            readback = target.read_bytes()
            if readback != change.data:
                raise ValueError("incomplete synthetic import")
            imported.append(replace(change, data=readback))
        return StagingReceipt(exported, CapturedCandidate(self.identity, tuple(imported)))


@contextmanager
def stage_fixture(identity: CaptureIdentity, control: SyntheticControl) -> Iterator[StagedFixture]:
    """Seed the two offline controls locally without a runner."""
    with ExitStack() as cleanup:
        dirs = _Directories(identity, control, cleanup)
        for change in dirs.changes:
            if change.operation is not Operation.DELETE:
                with (dirs.export / Path(change.path).name).open("xb") as writer:
                    writer.write(change.data)
        receipt = dirs.prepare_import()
        yield StagedFixture(dirs.source_share, dirs.destination_share, receipt)


@dataclass(frozen=True)
class FinishedRole[T]:
    """The runner returns an observation after closing the exact simulated guest."""

    lease: FixtureLease
    observation: T
    cleanup_verified: bool


class PositiveRunner(Protocol):
    """Each offline role receives only its own Tart directory option."""

    def export_positive(
        self, identity: CaptureIdentity, lease: FixtureLease, source_share: str,
    ) -> FinishedRole[SourceObservation]: ...

    def reconstruct_positive(
        self, identity: CaptureIdentity, lease: FixtureLease, destination_share: str,
    ) -> FinishedRole[ReconstructionReceipt]: ...


@dataclass(frozen=True)
class PositiveTransferReceipt:
    identity: CaptureIdentity
    source: FinishedRole[SourceObservation]
    staging: StagingReceipt
    destination: FinishedRole[ReconstructionReceipt]
    disposition: Disposition


def _require_finished(role: FinishedRole, lease: FixtureLease) -> None:
    if type(role) is not FinishedRole or role.lease is not lease or role.cleanup_verified is not True:
        raise StageError("cleanup", cleanup="unverified")


def run_positive_transfer(
    identity: CaptureIdentity, state: FixtureState, runner: PositiveRunner,
) -> PositiveTransferReceipt:
    """Sequence two simulated guests. A lease reserves only an in-memory name."""
    with ExitStack() as cleanup:
        dirs = _Directories(identity, SyntheticControl.POSITIVE, cleanup)
        source_lease = state.allocate("aes-m1-trial-" + secrets.token_hex(16))
        try:
            source = runner.export_positive(identity, source_lease, dirs.source_share)
            _require_finished(source, source_lease)
        finally:
            state.release(source_lease)

        observation = source.observation
        if type(observation) is not SourceObservation:
            raise StageError("capture")
        staging = dirs.prepare_import(observation)

        destination_lease = state.allocate("aes-m1-trial-" + secrets.token_hex(16))
        try:
            if destination_lease.name == source_lease.name:
                raise StageError("provisioning")
            destination = runner.reconstruct_positive(
                identity, destination_lease, dirs.destination_share,
            )
            _require_finished(destination, destination_lease)
        finally:
            state.release(destination_lease)

        if type(destination.observation) is not ReconstructionReceipt:
            raise StageError("receipt")
        disposition = staging.classify(identity, observation, destination.observation)
        return PositiveTransferReceipt(identity, source, staging, destination, disposition)
