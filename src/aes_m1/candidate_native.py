"""Private native positive control. The operator supplies an admitted local base."""

from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
import os
import re
import secrets
import stat

from .candidate import (
    CaptureIdentity, CapturedCandidate, Disposition, File, Operation,
    ReconstructionReceipt, SourceObservation, validate_capture,
)
from .candidate_operations import _NAMES, _Placement, _Role
from .candidate_staging import _CHANGES, StagingReceipt
from .native_swift import FixtureLease, FixtureState, Guest, StageError
from .tart import _LocalTart
from .tart_admission import PrebootMatch
from .tart_host import (
    _DIRECTORY, _OwnedTartOps, _ProvisionedFiles, _directory, _file, _id, _owned, _stable,
)


_PAYLOADS = {c.path.split("/")[1]: c for c in _CHANGES if c.operation is not Operation.DELETE}


@dataclass(frozen=True)
class _CompletedRole:
    placement: _Placement
    files: tuple[File, ...]


@dataclass(frozen=True)
class NativeTransferReceipt:
    revision: str
    identity: CaptureIdentity
    source: _CompletedRole
    destination: _CompletedRole
    staging: StagingReceipt
    disposition: Disposition


class _Scratch:
    """Keep each directory open until both owned guests have been removed."""

    def __init__(self, parent: int, uid: int, attempt: str, role: _Role, stack: ExitStack):
        self.parent, self.uid, self.role = parent, uid, role
        self.name = f"aes-{attempt}-{role.value}"
        os.mkdir(self.name, mode=0o700, dir_fd=parent)
        self.fd = os.open(self.name, _DIRECTORY, dir_fd=parent)
        stack.callback(os.close, self.fd)
        self.identity = _id(os.fstat(self.fd))
        self.stamps = {}
        self.check(empty=True)

    def check(self, *, empty: bool = False) -> None:
        placed = os.stat(self.name, dir_fd=self.parent, follow_symlinks=False)
        if (
            _id(placed) != self.identity or not _owned(placed, self.uid)
            or stat.S_IMODE(placed.st_mode) != 0o700
            or set(os.listdir(self.fd)) != (set() if empty else set(_PAYLOADS))
        ):
            raise StageError("capture")

    def read(self, identity: CaptureIdentity) -> CapturedCandidate:
        self.check()
        changes = []
        for change in _CHANGES:
            if change.operation is Operation.DELETE:
                changes.append(change)
                continue
            name = change.path.split("/")[1]
            with _file(self.fd, name, self.uid) as (fd, stamp):
                data = os.pread(fd, len(change.data) + 1, 0)
                if (
                    stamp.size != len(change.data) or data != change.data
                    or self.stamps.setdefault(name, stamp) != stamp
                    or not _stable(self.fd, name, fd, stamp)
                ):
                    raise StageError("capture")
                changes.append(replace(change, data=data))
        self.check()
        return CapturedCandidate(identity, tuple(changes))

    def fill_import(self, exported: CapturedCandidate) -> CapturedCandidate:
        self.check(empty=True)
        if self.role is not _Role.DESTINATION or exported.changes != _CHANGES:
            raise StageError("capture")
        for change in exported.changes:
            if change.operation is Operation.DELETE:
                continue
            fd = os.open(
                change.path.split("/")[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600, dir_fd=self.fd,
            )
            try:
                if os.write(fd, change.data) != len(change.data):
                    raise StageError("capture")
            finally:
                os.close(fd)
        return self.read(exported.identity)

    def remove(self) -> None:
        self.check()
        for name, change in _PAYLOADS.items():
            with _file(self.fd, name, self.uid) as (fd, stamp):
                if (
                    stamp != self.stamps[name]
                    or os.pread(fd, len(change.data) + 1, 0) != change.data
                    or not _stable(self.fd, name, fd, stamp)
                ):
                    raise StageError("cleanup", cleanup="unverified")
                os.unlink(name, dir_fd=self.fd)
        self.check(empty=True)
        os.rmdir(self.name, dir_fd=self.parent)


class _PositiveTart(_LocalTart):
    """Bind the placement only after the normal allocator proves clone ownership."""

    def __init__(self, parent, host, scratch, identity, revision):
        super().__init__(parent._p, parent._state, host)
        self._scratch, self._identity_record, self._revision = scratch, identity, revision

    def allocate(self, base: str, name: str) -> FixtureLease:
        lease = super().allocate(base, name)
        placement = _Placement(
            self._scratch.role, self._identity_record.attempt, self._revision,
            lease, self._scratch.identity,
            tuple(self._scratch.stamps[n] for n in _NAMES)
            if self._scratch.role is _Role.DESTINATION else (),
        )
        self._positive = self._host._positive = placement
        return lease


def _run_role(
    owner: _OwnedTartOps, scratch: _Scratch, identity: CaptureIdentity, revision: str, name: str,
) -> _CompletedRole:
    """Use a fresh one-shot host under the same exclusive operation lock."""
    owner._active()
    host = _OwnedTartOps(owner._p, owner._receipt, state=owner._state)
    # The duplicate holds the same advisory lock. The outer adapter owns
    # the marker until both independent clone lifecycles and staging finish.
    with ExitStack() as stack:
        host._lock = os.dup(owner._lock)
        stack.push(host)
        client = _PositiveTart(owner, host, scratch, identity, revision)
        with closing(Guest(client, owner._p.local.base_name, name)) as guest:
            guest.start()
            placement = client._positive
            if placement is None:
                raise StageError("receipt")
            files = placement.observe(guest._invoke(placement.operation, "capture"))
        host._active()
        if host._allocated is not None or host.present(client._vm(name)):
            raise StageError("cleanup", cleanup="unverified")
    owner._state.release(placement.lease)
    return _CompletedRole(placement, files)


def _run_owned_positive(
    preboot: PrebootMatch, provision: _ProvisionedFiles, state: FixtureState,
    revision: str, attempt: str,
) -> NativeTransferReceipt:
    """Run one fixed positive control using externally verified operator inputs.

    No simulated lease, callback, share argument or cleanup assertion can
    authorize this path. A failed operation leaves the persistent marker set.
    """
    if (
        type(preboot) is not PrebootMatch or type(provision) is not _ProvisionedFiles
        or type(revision) is not str or not re.fullmatch("[a-f0-9]{64}", revision)
        or type(attempt) is not str or not re.fullmatch("[a-f0-9]{32}", attempt)
        or ":" in str(preboot.workspace)
    ):
        raise StageError("native_preflight")
    identity = CaptureIdentity(attempt)
    state.require(preboot.local.lease)
    names = tuple("aes-m1-trial-" + secrets.token_hex(16) for _ in _Role)
    if len(set(names)) != 2:
        raise StageError("native_preflight")

    with _OwnedTartOps(preboot, provision, state=state) as owner, ExitStack() as stack:
        client = _LocalTart(preboot, state, owner)
        inventory = Guest(client, preboot.local.base_name, names[0])
        if inventory._local_names("native_preflight") != {preboot.local.base_name}:
            raise StageError("native_preflight")
        parent = stack.enter_context(_directory(preboot.workspace))
        if _id(os.fstat(parent)) != preboot.directory_identity:
            raise StageError("native_preflight")
        try:
            owner._guard(True)
            export, staging = (
                _Scratch(parent, preboot.owner_uid, attempt, role, stack) for role in _Role
            )
            source = _run_role(owner, export, identity, revision, names[0])
            observed = SourceObservation(identity, source.files, True, True)
            exported = export.read(identity)
            if not validate_capture(identity, observed, exported):
                raise StageError("capture")
            if inventory._local_names("cleanup") != {preboot.local.base_name}:
                raise StageError("cleanup", cleanup="unverified")
            imported = staging.fill_import(exported)
            destination = _run_role(owner, staging, identity, revision, names[1])
            if staging.read(identity) != imported or export.read(identity) != exported:
                raise StageError("capture")
            receipt = StagingReceipt(exported, imported)
            result = receipt.classify(
                identity, observed, ReconstructionReceipt(identity, destination.files, True),
            )
            if result is not Disposition.ELIGIBLE:
                raise StageError("receipt")
            owner._active()
            state.require(preboot.local.lease)
            if (
                inventory._local_names("cleanup") != {preboot.local.base_name}
                or not client._base_matches()
            ):
                raise StageError("cleanup", cleanup="unverified")
            export.remove()
            staging.remove()
            try:
                owner._guard(False)
            except OSError as exc:
                # Truncation may have succeeded before the sync failed. Restore
                # the reconciliation hold while we still own the same lock.
                owner._guard(True)
                raise StageError("cleanup", cleanup="unverified") from exc
            except BaseException:
                # A catchable interruption after truncation still needs a hold.
                try:
                    owner._guard(True)
                except BaseException as restore_error:
                    raise StageError("cleanup", cleanup="unverified") from restore_error
                raise
        except (OSError, ValueError, StageError) as exc:
            stage = exc.stage if isinstance(exc, StageError) else "capture"
            raise StageError(stage, cleanup="unverified") from exc
        return NativeTransferReceipt(revision, identity, source, destination, receipt, result)
