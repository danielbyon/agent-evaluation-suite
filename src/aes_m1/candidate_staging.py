"""Offline staging for the two public M1 candidate controls."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .candidate import (
    CaptureIdentity, CapturedCandidate, Change, Disposition, Operation,
    ReconstructionReceipt, SourceObservation, classify_capture,
)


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


@contextmanager
def stage_fixture(identity: CaptureIdentity, control: SyntheticControl) -> Iterator[StagedFixture]:
    """Copy fixed synthetic payloads between two fresh, private directories.

    The host fills the import directory before the destination would mount it.
    The deletion stays in the typed change list. A missing file never implies
    deletion or voluntary omission. I/O failures abort staging without a receipt.
    """
    if (
        type(identity) is not CaptureIdentity or not identity.valid_for_fixture()
        or not re.fullmatch("[0-9a-f]{32}", identity.attempt)
        or type(control) is not SyntheticControl
    ):
        raise ValueError("invalid synthetic trial")

    with (
        TemporaryDirectory(prefix=f"aes-{identity.attempt}-export-") as export,
        TemporaryDirectory(prefix=f"aes-{identity.attempt}-import-") as staging,
    ):
        # Tart uses colons to delimit the share name, host path and options.
        if ":" in export or ":" in staging:
            raise ValueError("ambiguous Tart directory")
        exported, imported = [], []
        for change in _CHANGES:
            if control is SyntheticControl.OMIT_EXTRA and change.operation is Operation.UNTRACKED:
                continue
            if change.operation is Operation.DELETE:
                exported.append(change)
                imported.append(change)
                continue
            name = Path(change.path).name
            source = Path(export) / name
            target = Path(staging) / name
            with source.open("xb") as writer:
                writer.write(change.data)
            data = source.read_bytes()
            if data != change.data:
                raise ValueError("incomplete synthetic export")
            exported.append(replace(change, data=data))
            with target.open("xb") as writer:
                writer.write(data)
            readback = target.read_bytes()
            if readback != data:
                raise ValueError("incomplete synthetic import")
            imported.append(replace(change, data=readback))

        yield StagedFixture(
            source_share=f"--dir=export:{export}",
            destination_share=f"--dir=import:{staging}:ro",
            receipt=StagingReceipt(
                CapturedCandidate(identity, tuple(exported)),
                CapturedCandidate(identity, tuple(imported)),
            ),
        )
