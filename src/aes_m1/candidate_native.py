"""Private native positive control. The operator supplies an admitted local base."""

from contextlib import ExitStack
from dataclasses import dataclass, replace
import json
import os
import re
import secrets
import stat
from pathlib import Path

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
_EVIDENCE_ROOT = Path(__file__).resolve().parents[2]


class _AttemptReceipt:
    """Persist bounded host observations for one positive-control attempt."""

    def __init__(self, root: Path, revision: str, identity: CaptureIdentity, workspace_id: tuple[int, int]):
        self.name = f".aes-m1-custody-{identity.attempt}.json"
        self.snapshot = {
            "schema": "aes-m1-custody-v1", "revision": revision,
            "attempt": identity.attempt, "contract": identity.contract,
            "workspace_id": list(workspace_id), "baseline_id": None,
            "scratch": {role.value: {"state": "unknown"} for role in _Role},
            "guest": {role.value: {"state": "unknown"} for role in _Role},
            "stage": "preflight",
        }
        self.directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            directory_info = os.fstat(self.directory)
            if not stat.S_ISDIR(directory_info.st_mode) or not _owned(directory_info, os.getuid()):
                raise StageError("native_preflight", cleanup="not_attempted")
            self.directory_id = _id(directory_info)
            self.receipt_id = None
            self.write()
        except BaseException:
            try:
                os.close(self.directory)
            except BaseException:
                # Preserve the failure that prevented receipt initialization.
                pass
            raise

    def write(self) -> None:
        """Create the first snapshot without replacement; atomically sync later updates."""
        if _id(os.fstat(self.directory)) != self.directory_id:
            raise StageError("cleanup", cleanup="unverified")
        data = json.dumps(self.snapshot, sort_keys=True, separators=(",", ":")).encode("ascii")
        if len(data) > 4096:
            raise StageError("cleanup", cleanup="unverified")
        if self.receipt_id is None:
            try:
                os.stat(self.name, dir_fd=self.directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise StageError("native_preflight", cleanup="unverified")
        else:
            current = os.stat(self.name, dir_fd=self.directory, follow_symlinks=False)
            if (
                _id(current) != self.receipt_id or not stat.S_ISREG(current.st_mode)
                or current.st_uid != os.getuid() or stat.S_IMODE(current.st_mode) != 0o600
                or current.st_nlink != 1
            ):
                raise StageError("cleanup", cleanup="unverified")
        temporary = f".aes-m1-custody-{self.snapshot['attempt']}-{secrets.token_hex(8)}.tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                     dir_fd=self.directory)
        try:
            os.fchmod(fd, 0o600)
            view = memoryview(data)
            while view:
                count = os.write(fd, view)
                if count <= 0:
                    raise OSError("short custody receipt write")
                view = view[count:]
            os.fsync(fd)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size != len(data)):
                raise StageError("cleanup", cleanup="unverified")
            os.close(fd)
            fd = -1
            if self.receipt_id is None:
                try:
                    os.link(
                        temporary, self.name, src_dir_fd=self.directory,
                        dst_dir_fd=self.directory, follow_symlinks=False,
                    )
                except FileExistsError as exc:
                    raise StageError("native_preflight", cleanup="unverified") from exc
                os.unlink(temporary, dir_fd=self.directory)
            else:
                os.replace(temporary, self.name, src_dir_fd=self.directory, dst_dir_fd=self.directory)
            self.receipt_id = _id(info)
            os.fsync(self.directory)
        except BaseException:
            if fd >= 0:
                try:
                    os.close(fd)
                except BaseException:
                    # Cleanup must not replace the failure that made this write uncertain.
                    pass
            try:
                os.unlink(temporary, dir_fd=self.directory)
            except BaseException:
                # Keep the original failure visible; the marker remains the reuse hold.
                pass
            raise

    def close(self) -> None:
        os.close(self.directory)

@dataclass(frozen=True)
class _CompletedRole:
    placement: _Placement
    files: tuple[File, ...]


class _PreservingContext:
    """Keep an operation failure primary when context cleanup also fails."""

    def __init__(self, context):
        self.context = context

    def __enter__(self):
        return self.context.__enter__()

    def __exit__(self, error_type, primary, traceback):
        try:
            return self.context.__exit__(error_type, primary, traceback)
        except BaseException as cleanup:
            if primary is None:
                raise
            if isinstance(primary, StageError):
                if primary.cleanup == "unverified":
                    raise primary from cleanup
                raise primary.with_unverified_cleanup() from cleanup
            raise primary from cleanup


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
    receipt: _AttemptReceipt,
) -> _CompletedRole:
    """Use a fresh one-shot host under the same exclusive operation lock."""
    owner._active()
    host = _OwnedTartOps(owner._p, owner._receipt, state=owner._state)
    # The duplicate holds the same advisory lock. The outer adapter owns
    # the marker until both independent clone lifecycles and staging finish.
    stack = ExitStack()
    host._lock = os.dup(owner._lock)
    stack.push(host)
    try:
        client = _PositiveTart(owner, host, scratch, identity, revision)
        role = scratch.role.value
        receipt.snapshot["guest"][role] = {"state": "allocation_pending", "name": name}
        receipt.write()

        guest: Guest | None = None

        def record_allocation(lease: FixtureLease) -> None:
            try:
                placement = client._positive
                allocated = client._owned_identity
                if (
                    placement is None or placement.lease is not lease
                    or type(allocated) is not tuple or len(allocated) != 2
                    or any(type(value) is not int or value <= 0 for value in allocated)
                ):
                    raise StageError("provisioning", cleanup="unverified")
                receipt.snapshot["guest"][role] = {
                    "state": "allocated", "name": name,
                    "directory_id": list(allocated),
                }
                receipt.write()
            except BaseException as primary:
                if guest is not None:
                    try:
                        guest.close()
                    except BaseException as cleanup:
                        if isinstance(primary, StageError):
                            raise primary.with_unverified_cleanup() from cleanup
                        if isinstance(primary, OSError):
                            raise StageError("capture", cleanup="unverified") from primary
                        raise primary from cleanup
                if isinstance(primary, OSError):
                    raise StageError("capture") from primary
                raise

        guest = Guest(client, owner._p.local.base_name, name, on_allocated=record_allocation)
        try:
            guest.start()
            receipt.snapshot["guest"][role]["state"] = "started"
            receipt.write()
            placement = client._positive
            if placement is None:
                raise StageError("receipt")
            files = placement.observe(guest._invoke(placement.operation, "capture"))
            receipt.snapshot["guest"][role]["state"] = "operation_verified"
            receipt.write()
        except StageError as primary:
            try:
                guest._close_after_failure(primary)
            except StageError:
                raise
            except BaseException as cleanup:
                raise primary.with_unverified_cleanup() from cleanup
            raise
        except BaseException as primary:
            try:
                guest.close()
            except BaseException as cleanup:
                raise primary from cleanup
            raise
        else:
            guest.close()
        host._active()
        if host._allocated is not None or host.present(client._vm(name)):
            raise StageError("cleanup", cleanup="unverified")
        receipt.snapshot["guest"][role]["state"] = "deleted_verified"
        receipt.write()
        completed = _CompletedRole(placement, files)
    except BaseException as primary:
        try:
            stack.close()
        except BaseException as cleanup:
            if isinstance(primary, StageError):
                if primary.cleanup == "unverified":
                    raise primary from cleanup
                raise primary.with_unverified_cleanup() from cleanup
            raise primary from cleanup
        raise
    else:
        stack.close()
        owner._state.release(placement.lease)
        return completed


def _run_owned_positive(
    preboot: PrebootMatch, provision: _ProvisionedFiles, state: FixtureState,
    revision: str, attempt: str,
) -> NativeTransferReceipt:
    """Run one fixed positive control using externally verified operator inputs.

    No simulated lease, callback, share argument or cleanup assertion can
    authorize this path. Once set, the persistent marker stays set until the
    synced cleanup commit. Later marker-finalization failures withhold a result.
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

    receipt = _AttemptReceipt(
        _EVIDENCE_ROOT, revision, identity, preboot.directory_identity,
    )
    try:
        result = _run_owned_positive_with_receipt(
            preboot, provision, state, revision, attempt, identity, names, receipt,
        )
    except BaseException:
        try:
            receipt.close()
        except BaseException:
            # Cleanup failure must not replace the operation's original failure.
            pass
        raise
    receipt.close()
    return result


def _run_owned_positive_with_receipt(
    preboot: PrebootMatch, provision: _ProvisionedFiles, state: FixtureState,
    revision: str, attempt: str, identity: CaptureIdentity, names: tuple[str, str],
    receipt_state: _AttemptReceipt,
) -> NativeTransferReceipt:
    with (
        _PreservingContext(_OwnedTartOps(preboot, provision, state=state)) as owner,
        _PreservingContext(ExitStack()) as stack,
    ):
        client = _LocalTart(preboot, state, owner)
        inventory = Guest(client, preboot.local.base_name, names[0])
        if inventory._local_names("native_preflight") != {preboot.local.base_name}:
            raise StageError("native_preflight")
        parent = stack.enter_context(_directory(preboot.workspace))
        if _id(os.fstat(parent)) != preboot.directory_identity:
            raise StageError("native_preflight")
        try:
            owner._guard(True)
            receipt_state.snapshot["stage"] = "held"
            receipt_state.snapshot["baseline_id"] = list(preboot.base_directory_identity)
            receipt_state.write()
            export, staging = (
                _create_scratch(parent, preboot.owner_uid, attempt, role, stack, receipt_state)
                for role in _Role
            )
            source = _run_role(owner, export, identity, revision, names[0], receipt_state)
            observed = SourceObservation(identity, source.files, True, True)
            exported = export.read(identity)
            if not validate_capture(identity, observed, exported):
                raise StageError("capture")
            if inventory._local_names("cleanup") != {preboot.local.base_name}:
                raise StageError("cleanup", cleanup="unverified")
            imported = staging.fill_import(exported)
            destination = _run_role(owner, staging, identity, revision, names[1], receipt_state)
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
            try:
                receipt_state.snapshot["stage"] = "scratch_removal_pending"
                receipt_state.write()
                export.remove()
                receipt_state.snapshot["scratch"]["export"]["state"] = "removed_verified"
                receipt_state.write()
                staging.remove()
                receipt_state.snapshot["scratch"]["import"]["state"] = "removed_verified"
                receipt_state.snapshot["stage"] = "cleanup_verified"
                receipt_state.write()
            except (OSError, ValueError, StageError) as exc:
                if isinstance(exc, StageError) and exc.stage == "cleanup" and exc.cleanup == "unverified":
                    raise
                raise StageError("cleanup", cleanup="unverified") from exc
            try:
                owner._guard(False)
            except OSError as finalization_error:
                # Cleanup is committed. Restore the hold when possible, but a
                # failed marker transition still withholds the transfer result.
                try:
                    owner._guard(True)
                except BaseException:
                    raise StageError("cleanup", cleanup="unverified") from finalization_error
                raise StageError("cleanup", cleanup="unverified") from finalization_error
            except BaseException as finalization_error:
                try:
                    owner._guard(True)
                except BaseException:
                    raise StageError("cleanup", cleanup="unverified") from finalization_error
                finalization_error.stage = "cleanup"
                finalization_error.cleanup = "unverified"
                finalization_error.add_note(
                    "Marker finalization failed after cleanup was committed; the reuse hold was restored."
                )
                raise
        except StageError as exc:
            if exc.cleanup == "unverified":
                raise
            raise StageError(exc.stage, cleanup="unverified") from exc
        except (OSError, ValueError) as exc:
            raise StageError("capture", cleanup="unverified") from exc
        return NativeTransferReceipt(revision, identity, source, destination, receipt, result)


def _create_scratch(
    parent: int, uid: int, attempt: str, role: _Role, stack: ExitStack,
    receipt_state: _AttemptReceipt,
) -> _Scratch:
    receipt_state.snapshot["scratch"][role.value] = {"state": "creation_pending"}
    receipt_state.write()
    scratch = _Scratch(parent, uid, attempt, role, stack)
    receipt_state.snapshot["scratch"][role.value] = {
        "state": "created", "name": scratch.name, "directory_id": list(scratch.identity),
    }
    receipt_state.write()
    return scratch
