"""Local-only proof and scoped host adapter for a trusted Tart provision receipt.

This module never discovers or admits a native runtime. The separately bound
process adapter remains unwired; the public native admission path is disabled.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from enum import Enum
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import selectors
import socket
import stat
import subprocess
import sys
import time

from .native_swift import _TART_REAP_CLEANUP_ATTRIBUTE, _TRIAL_NAME, FixtureState, StageError
from .candidate_operations import _NAMES, _Placement, _Role
from .codex_operations import _Ping
from .tart import _ChannelWitness, clone_arguments, launch_arguments, owned_arguments
from .tart_admission import PrebootMatch, VerifiedNativeInputs, _reserved_workspace

_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_BASE_FILES = ("config.json", "disk.img", "nvram.bin")
_INCOMPATIBLE_BASE_MARKERS = ("overlay.asif", "state.vzvmsave")


@dataclass(frozen=True)
class _FileStamp:
    device: int
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: int
    mode: int

    @classmethod
    def from_stat(cls, value: os.stat_result) -> _FileStamp:
        return cls(
            value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns,
            value.st_ctime_ns, stat.S_IMODE(value.st_mode),
        )


@dataclass(frozen=True)
class _ProvisionedFiles:
    """Object facts captured by the trusted provisioning operation, not adopted here.

    `manifest` is the original verified OCI manifest bytes, not a local generated
    JSON approximation. Local file stamps corroborate the provisioning binding;
    they are not a substitute for verified OCI download or clone provenance.
    """

    private_root: Path
    archive_launcher: _FileStamp
    manifest: Path
    base_files: tuple[_FileStamp, _FileStamp, _FileStamp]


def _components(path: Path) -> tuple[str, ...]:
    if path.anchor != "/" or ".." in path.parts or len(path.parts) < 2:
        raise ValueError("expected one canonical local path")
    return path.parts[1:]


def _id(value: os.stat_result) -> tuple[int, int]:
    return value.st_dev, value.st_ino


def _owned(value: os.stat_result, uid: int) -> bool:
    return value.st_uid == uid and not (value.st_mode & 0o022)


@contextmanager
def _directory(path: Path):
    # Descriptor-relative opens prevent an intermediate symbolic link from
    # redirecting inspection to some other account or at a substituted root.
    with ExitStack() as stack:
        fd = os.open("/", _DIRECTORY)
        stack.callback(os.close, fd)
        for component in _components(path):
            fd = os.open(component, _DIRECTORY, dir_fd=fd)
            stack.callback(os.close, fd)
        yield fd


@contextmanager
def _file(parent: int, name: str, uid: int):
    if "/" in name or name in ("", ".", ".."):
        raise ValueError("not a permitted file name")
    listed = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISREG(listed.st_mode) or not _owned(listed, uid) or listed.st_nlink != 1:
        raise ValueError("not an owned regular file with one link")
    fd = os.open(name, _FILE, dir_fd=parent)
    try:
        info = os.fstat(fd)
        if (
            not _owned(info, uid) or info.st_nlink != 1
            or _FileStamp.from_stat(info) != _FileStamp.from_stat(listed)
        ):
            raise ValueError("receipt member changed while opening it")
        yield fd, _FileStamp.from_stat(info)
    finally:
        os.close(fd)


def _stable(parent: int, name: str, fd: int, original: _FileStamp) -> bool:
    return (
        _FileStamp.from_stat(os.fstat(fd)) == original
        and _FileStamp.from_stat(os.stat(name, dir_fd=parent, follow_symlinks=False)) == original
    )


def _standalone_fresh(base: int) -> bool:
    for marker in _INCOMPATIBLE_BASE_MARKERS:
        try:
            os.stat(marker, dir_fd=base, follow_symlinks=False)
        except FileNotFoundError:
            continue
        return False
    return True


def _sha(fd: int, original: _FileStamp, maximum: int) -> str:
    if not 0 < original.size <= maximum:
        raise ValueError("out of bound receipt member")
    remaining = original.size
    digest = hashlib.sha256()
    while remaining:
        data = os.read(fd, min(remaining, 1024 * 1024))
        if not data:
            raise ValueError("truncated receipt member")
        remaining -= len(data)
        digest.update(data)
    if os.read(fd, 1):
        raise ValueError("growing receipt member")
    return "sha256:" + digest.hexdigest()


def _force_clone_file(source: int, destination: int, name: str) -> None:
    # Darwin's fclonefileat either shares APFS blocks or fails; it has no
    # byte-copy fallback. Neither descriptor needs to be resolved by pathname.
    if sys.platform != "darwin":
        raise OSError(errno.ENOTSUP, "forced clone requires Darwin")
    import ctypes

    try:
        clone = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True).fclonefileat
    except (OSError, AttributeError) as exc:
        raise OSError(errno.ENOTSUP, "forced clone is unavailable") from exc
    clone.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int)
    clone.restype = ctypes.c_int
    if clone(source, destination, os.fsencode(name), 0) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


@contextmanager
def _force_clone_flat(source, parent, name, uid, expected_id, expected_files, clone_file, deadline):
    """Create only the three standalone files, in an exclusively new directory."""
    info, placement = os.fstat(source), os.fstat(parent)
    if (
        not _owned(info, uid) or not _owned(placement, uid)
        or _id(info) != expected_id or info.st_dev != placement.st_dev
        or not _standalone_fresh(source)
        or not name or name in (".", "..") or "/" in name
        or time.monotonic() >= deadline
    ):
        raise ValueError("unrecognized clone source or destination")
    with ExitStack() as stack:
        files = [stack.enter_context(_file(source, member, uid)) for member in _BASE_FILES]
        if tuple(stamp for _, stamp in files) != expected_files:
            raise ValueError("clone source no longer matches receipt")
        os.mkdir(name, mode=0o700, dir_fd=parent)
        target = os.open(name, _DIRECTORY, dir_fd=parent)
        stack.callback(os.close, target)
        owned_target = os.fstat(target)
        placed = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if (
            not _owned(owned_target, uid) or stat.S_IMODE(owned_target.st_mode) != 0o700
            or _id(owned_target) != _id(placed) or owned_target.st_dev != info.st_dev
        ):
            raise ValueError("clone destination identity changed")
        created_files = []
        for member, (asset, stamp) in zip(_BASE_FILES, files, strict=True):
            if time.monotonic() >= deadline or not _stable(source, member, asset, stamp):
                raise ValueError("clone source changed or exceeded deadline")
            clone_file(asset, target, member)
            created, copy = stack.enter_context(_file(target, member, uid))
            if (
                copy.device != stamp.device or copy.inode == stamp.inode or copy.size != stamp.size
                or not _stable(target, member, created, copy)
            ):
                raise ValueError("unexpected clone member")
            created_files.append((created, copy))
        # The caller observes the allocation while all three destination
        # descriptors are still open. A directory match alone grants no lease.
        yield _id(owned_target)
        if (
            time.monotonic() >= deadline or not _standalone_fresh(source)
            or _id(os.stat(name, dir_fd=parent, follow_symlinks=False)) != _id(owned_target)
            or any(not _stable(source, member, asset, stamp)
                   for member, (asset, stamp) in zip(_BASE_FILES, files, strict=True))
            or set(os.listdir(target)) != set(_BASE_FILES)
            or any(not _stable(target, member, created, copy)
                   for member, (created, copy) in zip(_BASE_FILES, created_files, strict=True))
        ):
            raise ValueError("clone did not remain in custody")


class _ExactBaseDiagnostic(Enum):
    ABSENT = "provisioning"
    UNVERIFIED = "native_preflight"


def _diagnose_exact_base(
    state: FixtureState,
    expected: VerifiedNativeInputs,
    *,
    workspace_identity: tuple[int, int],
    vms_identity: tuple[int, int],
    launcher_stamp: _FileStamp,
) -> _ExactBaseDiagnostic:
    """Check for a missing local image using identities verified by the operator.

    Private preflight treats only ENOENT for the reserved base name as a
    provisioning failure. An existing entry still needs full custody checks.
    """
    refused = _ExactBaseDiagnostic.UNVERIFIED
    uid = expected.owner_uid
    launcher = expected.tart_path
    try:
        workspace = _reserved_workspace(state, expected)
        if uid != os.geteuid() or expected.private_parent not in launcher.parents:
            return refused
        with (
            _directory(expected.private_parent) as root,
            _directory(workspace) as work,
            _directory(workspace / "vms") as vms,
            _directory(launcher.parent) as parent,
        ):
            root_info, work_info, vms_info, parent_info = map(os.fstat, (root, work, vms, parent))
            if (
                _id(work_info) != workspace_identity or _id(vms_info) != vms_identity
                or not _owned(parent_info, uid)
                or any(not _owned(d, uid) or stat.S_IMODE(d.st_mode) != 0o700
                       for d in (root_info, work_info, vms_info))
            ):
                return refused
            with _file(parent, launcher.name, uid) as (fd, stamp):
                if (
                    stamp != launcher_stamp or not stamp.mode & stat.S_IXUSR
                    or _sha(fd, stamp, 128 * 1024 * 1024) != expected.tart_digest
                    or not _stable(parent, launcher.name, fd, stamp)
                ):
                    return refused
                try:
                    os.stat(expected.base_name, dir_fd=vms, follow_symlinks=False)
                except FileNotFoundError as exc:
                    if exc.errno != errno.ENOENT:
                        return refused
                else:
                    return refused

                # Reject a lookup through a directory replaced during observation.
                for path, original in (
                    (expected.private_parent, root_info), (workspace, work_info),
                    (workspace / "vms", vms_info), (launcher.parent, parent_info),
                ):
                    with _directory(path) as current:
                        if _FileStamp.from_stat(os.fstat(current)) != _FileStamp.from_stat(original):
                            return refused
                if not _stable(parent, launcher.name, fd, stamp):
                    return refused
                state.require(expected.lease)
                return _ExactBaseDiagnostic.ABSENT
    except (OSError, ValueError, StageError):
        return refused


class _OwnedHostObservation:
    """Only an observation subset of _HostTartOps; no allocation or process methods."""

    def __init__(self, preboot: PrebootMatch, receipt: _ProvisionedFiles):
        self._p, self._receipt = preboot, receipt
        self._base = preboot.workspace / "vms" / preboot.local.base_name

    def _scope(self, uid: int) -> None:
        p, r = self._p, self._receipt
        if uid != p.owner_uid or uid != os.geteuid() or uid == 0:
            raise ValueError("requires the dedicated owned account")
        same_root = r.private_root == p.workspace
        if not same_root and r.private_root not in p.workspace.parents:
            raise ValueError("outside provision root")
        for path in (p.tart_path, r.manifest):
            if r.private_root not in path.parents:
                raise ValueError("outside provision root")
        if p.workspace not in r.manifest.parents:
            raise ValueError("outside provision workspace")
        with _directory(r.private_root) as root, _directory(p.workspace) as workspace:
            a, b = os.fstat(root), os.fstat(workspace)
            if (
                any(not _owned(info, uid) or stat.S_IMODE(info.st_mode) != 0o700 for info in (a, b))
                or _id(b) != p.directory_identity
                or (same_root and _id(a) != _id(b))
            ):
                raise ValueError("unrecognized private workspace")

    def launcher_matches(self, path: Path, digest: str, uid: int) -> bool:
        if (path, digest) != (self._p.tart_path, self._p.tart_digest):
            return False
        try:
            self._scope(uid)
            with _directory(path.parent) as parent, _file(parent, path.name, uid) as (fd, original):
                if (
                    not _owned(os.fstat(parent), uid) or original != self._receipt.archive_launcher
                    or not original.mode & stat.S_IXUSR
                    or _sha(fd, original, 128 * 1024 * 1024) != digest
                    or not _stable(parent, path.name, fd, original)
                ):
                    return False
                with _directory(path.parent) as fresh_parent:
                    return _id(os.fstat(fresh_parent)) == _id(os.fstat(parent))
        except (OSError, ValueError):
            return False

    def staged_base_identity(self, path: Path, uid: int) -> tuple[tuple[int, int], str] | None:
        if path != self._base:
            return None
        try:
            self._scope(uid)
            manifest = self._receipt.manifest
            with ExitStack() as stack:
                base = stack.enter_context(_directory(path))
                vms = stack.enter_context(_directory(path.parent))
                opened = os.fstat(base)
                identity = _id(opened)
                if (
                    identity != self._p.base_directory_identity or not _owned(opened, uid)
                    or not _owned(os.fstat(vms), uid) or not _standalone_fresh(base)
                ):
                    return None
                manifest_parent = stack.enter_context(_directory(manifest.parent))
                fd, original = stack.enter_context(_file(manifest_parent, manifest.name, uid))
                digest = _sha(fd, original, 2 * 1024 * 1024)
                if (
                    digest != self._p.upstream_digest
                    or not _owned(os.fstat(manifest_parent), uid)
                    or not _stable(manifest_parent, manifest.name, fd, original)
                ):
                    return None
                for name, expected in zip(_BASE_FILES, self._receipt.base_files, strict=True):
                    asset_fd, asset = stack.enter_context(_file(base, name, uid))
                    if asset != expected or not _stable(base, name, asset_fd, asset):
                        return None
                with _directory(path) as fresh_base, _directory(manifest.parent) as fresh_parent:
                    if (
                        _id(os.fstat(fresh_base)) != identity
                        or _id(os.fstat(fresh_parent)) != _id(os.fstat(manifest_parent))
                        or not _standalone_fresh(fresh_base)
                    ):
                        return None
                self._scope(uid)
                return identity, digest
        except (OSError, ValueError):
            return None


class _OwnedTartOps(_OwnedHostObservation):
    """An opt-in host adapter bound to a verified local provision receipt."""

    _positive: _Placement | None = None
    _positive_started = False
    _ping: _Ping | None = None

    def __init__(self, preboot, receipt, *, state=None, spawn=subprocess.Popen, clone_file=_force_clone_file):
        super().__init__(preboot, receipt)
        self._spawn, self._state = spawn, state
        self._clone_file = clone_file
        self._lock = None
        self._attempted = False
        self._target = None
        self._allocated = None
        self._child = None
        self._inflight = None
        self._tainted = False
        self._witness = None

    def __enter__(self):
        if self._lock is not None:
            raise StageError("native_preflight")
        fd = None
        try:
            self._scope(self._p.owner_uid)
            with _directory(self._p.workspace) as workspace:
                if _id(os.fstat(workspace)) != self._p.directory_identity:
                    raise StageError("native_preflight")
                fd = os.open(
                    ".aes-m1-operation.lock", os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CREAT,
                    0o600, dir_fd=workspace,
                )
                info = os.fstat(fd)
                listed = os.stat(".aes-m1-operation.lock", dir_fd=workspace, follow_symlinks=False)
                if (
                    not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != self._p.owner_uid or stat.S_IMODE(info.st_mode) != 0o600
                    or _id(info) != _id(listed)
                ):
                    raise StageError("native_preflight")
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                # A previous partial operation must be reconciled by the owner,
                # not adopted or blindly reaped by another lease.
                if os.fstat(fd).st_size:
                    raise StageError("native_preflight", cleanup="unverified")
        except StageError:
            if fd is not None:
                os.close(fd)
            raise
        except (OSError, ValueError) as exc:
            if fd is not None:
                os.close(fd)
            raise StageError("native_preflight") from exc
        self._lock = fd
        return self

    def __exit__(self, _kind, _error, _trace):
        if self._lock is not None:
            try:
                if self._child is not None:
                    try:
                        self._reap(self._child)
                    except (OSError, subprocess.SubprocessError):
                        self._tainted = True
                        raise StageError("cleanup", cleanup="unverified") from None
                # Reaping and context exit do not prove filesystem cleanup.
            finally:
                os.close(self._lock)
                self._lock = None

    def _guard(self, active):
        # Keep the marker in the same anchored lock inode; it survives the
        # owner process disappearing along with its advisory lock.
        if active:
            if os.pwrite(self._lock, b"1", 0) != 1:
                raise StageError("native_preflight")
        else:
            os.ftruncate(self._lock, 0)
        os.fsync(self._lock)

    def _active(self):
        if (
            self._lock is None or self._tainted or self._inflight is not None
            or not self.launcher_matches(
                self._p.tart_path, self._p.tart_digest, self._p.owner_uid,
            )
        ):
            raise StageError("native_preflight")
        with _directory(self._p.workspace) as workspace:
            current = os.stat(".aes-m1-operation.lock", dir_fd=workspace, follow_symlinks=False)
            if _id(current) != _id(os.fstat(self._lock)):
                raise StageError("native_preflight")

    def _trial(self, path):
        return path.parent == self._base.parent and bool(_TRIAL_NAME.fullmatch(path.name))

    def _allowed_path(self, path):
        return (
            path in (self._p.workspace, self._base) or self._trial(path)
            or (self._trial(path.parent)
                and path.name in ("control.sock", *_INCOMPATIBLE_BASE_MARKERS))
        )

    def identity(self, path, kind, uid):
        if uid != self._p.owner_uid or not self._allowed_path(path) or self._lock is None:
            return None
        try:
            if kind == "directory":
                with _directory(path) as fd:
                    info = os.fstat(fd)
                    return _id(info) if _owned(info, uid) else None
            if kind == "socket" and path.name == "control.sock":
                with _directory(path.parent) as fd:
                    info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
                    if stat.S_ISSOCK(info.st_mode) and _owned(info, uid) and not info.st_mode & 0o077:
                        return _id(info)
        except (OSError, ValueError):
            pass
        return None

    def present(self, path):
        if not self._allowed_path(path) or self._lock is None:
            return True
        try:
            with _directory(path.parent) as parent:
                os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                return True
        except FileNotFoundError:
            return False
        except (ValueError, OSError):
            return True

    def _env(self, claimed):
        env = {
            "HOME": "/var/empty", "PATH": "/usr/bin:/bin", "LC_ALL": "C",
            "TART_HOME": str(self._p.workspace),
            "DOCKER_CONFIG": str(self._p.workspace / "empty-docker"),
            "TART_NO_AUTO_PRUNE": "1", "TART_CLONE_PRUNE_LIMIT": "0",
        }
        if claimed != env:
            raise StageError("native_preflight")
        return env

    @staticmethod
    def _reap(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)

    def _capture(self, argv, env, timeout, limit):
        if not 0 < timeout <= 120 or not 0 < limit <= 4096:
            raise StageError("transport")
        stdin = subprocess.DEVNULL
        if self._ping is not None and argv[1:2] == ("exec",):
            stdin = self._ping.stdin_for(argv[1:])
        deadline = time.monotonic() + timeout
        try:
            child = self._spawn(
                argv, env=env, stdin=stdin, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, shell=False, close_fds=True, umask=0o077,
            )
        except BaseException:
            self._tainted = True
            raise
        self._inflight = child
        primary = None
        try:
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(child.stdout, selectors.EVENT_READ)
                    output = bytearray()
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            raise subprocess.TimeoutExpired(argv, timeout)
                        data = os.read(child.stdout.fileno(), min(limit + 1 - len(output), 4096))
                        if not data:
                            break
                        output.extend(data)
                        if len(output) > limit:
                            raise StageError("transport")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                return subprocess.CompletedProcess(argv, child.wait(timeout=remaining), output.decode("ascii"), "")
            except UnicodeError as exc:
                raise StageError("transport") from exc
        except BaseException as exc:
            primary = exc
            raise
        finally:
            reap_outcome = None
            try:
                self._reap(child)
            except (OSError, subprocess.SubprocessError) as exc:
                # Keep the child and workspace hold when reap fails. A capture
                # exception stays primary; its note records the reap failure.
                self._tainted = True
                if primary is None:
                    reap_outcome = StageError("transport", cleanup="unverified")
                    raise reap_outcome from exc
                if isinstance(primary, StageError):
                    primary.cleanup = "unverified"
                else:
                    setattr(primary, _TART_REAP_CLEANUP_ATTRIBUTE, "unverified")
                primary.add_note(
                    f"Tart child reap failed ({type(exc).__name__}); cleanup remains unverified."
                )
                reap_outcome = primary
            except BaseException as interrupted:
                self._tainted = True
                if primary is not None:
                    if isinstance(primary, StageError):
                        primary.cleanup = "unverified"
                    else:
                        setattr(primary, _TART_REAP_CLEANUP_ATTRIBUTE, "unverified")
                interrupted.cleanup = "unverified"
                setattr(interrupted, _TART_REAP_CLEANUP_ATTRIBUTE, "unverified")
                interrupted.add_note(
                    f"Tart child reap was interrupted ({type(interrupted).__name__}); "
                    "cleanup remains unverified."
                )
                reap_outcome = interrupted
                raise
            else:
                self._inflight = None
            finally:
                try:
                    child.stdout.close()
                except OSError as close_error:
                    if reap_outcome is not None:
                        reap_outcome.add_note(
                            f"Tart child stdout close also failed ({type(close_error).__name__}); "
                            "reap cleanup remains unverified."
                        )
                    elif primary is not None:
                        primary.add_note(
                            f"Tart child stdout close also failed ({type(close_error).__name__}); "
                            "child reaping completed."
                        )
                    else:
                        raise

    def _check_command(self, argv):
        self._active()
        if not argv or argv[0] != str(self._p.tart_path):
            raise StageError("transport")
        return argv[1:]

    def _target_matches(self):
        return self._target is not None and self._allocated is not None and (
            self.identity(self._target, "directory", self._p.owner_uid) == self._allocated
        )

    def allocate_exact(self, argv, env, *, target, timeout, limit):
        args = self._check_command(argv)
        if (
            self._attempted or not self._trial(target)
            or args != clone_arguments(self._base.name, target.name) or self.present(target)
            or self.staged_base_identity(self._base, self._p.owner_uid) is None
        ):
            raise StageError("provisioning")
        self._env(env)
        if not 0 < timeout <= 120 or not 0 < limit <= 4096:
            raise StageError("provisioning")
        self._attempted = True
        # Do not retry a partial forced clone or transfer its cleanup authority.
        self._guard(True)
        try:
            with _directory(self._base) as source, _directory(target.parent) as parent:
                with _force_clone_flat(
                    source, parent, target.name, self._p.owner_uid, self._p.base_directory_identity,
                    self._receipt.base_files, self._clone_file, time.monotonic() + timeout,
                ) as observed:
                    self._active()
                    if self.identity(target, "directory", self._p.owner_uid) != observed:
                        raise ValueError("clone destination changed")
        except (OSError, ValueError, StageError) as exc:
            raise StageError("provisioning", cleanup="unverified") from exc
        self._target, self._allocated = target, observed
        return subprocess.CompletedProcess(argv, 0, "", ""), observed

    @staticmethod
    def _anonymous_datagram(fd):
        try:
            with socket.fromfd(fd, socket.AF_UNIX, socket.SOCK_DGRAM) as probe:
                return (
                    probe.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) == socket.SOCK_DGRAM
                    and probe.getsockname() in ("", None, b"")
                    and probe.getpeername() in ("", None, b"")
                )
        except OSError:
            return False

    def _check_placement(self):
        self._positive.check(self._state, self._target.name)
        with _directory(self._p.workspace / self._positive.directory) as folder:
            info = os.fstat(folder)
            if (
                _id(info) != self._positive.directory_id
                or not _owned(info, self._p.owner_uid) or stat.S_IMODE(info.st_mode) != 0o700
            ):
                raise StageError("native_preflight")
            # Before launch and before the single fixture operation, the
            # export must be empty and the import must still match host readback.
            names = _NAMES if self._positive.role is _Role.DESTINATION else ()
            if set(os.listdir(folder)) != set(names):
                raise StageError("native_preflight")
            for name, expected in zip(names, self._positive.import_stamps, strict=True):
                with _file(folder, name, self._p.owner_uid) as (fd, actual):
                    if actual != expected or not _stable(folder, name, fd, actual):
                        raise StageError("native_preflight")

    def launch(self, argv, env, *, pass_fds):
        args = self._check_command(argv)
        if not self._target_matches() or self._child is not None or len(pass_fds) != 1:
            raise StageError("transport")
        expected = launch_arguments(self._target.name, pass_fds[0])
        if self._ping is not None:
            if (type(self._ping) is not _Ping or self._positive is not None
                    or self._ping.lease is None or self._ping.lease.name != self._target.name):
                raise StageError("native_preflight")
            self._state.require(self._ping.lease)
        if self._positive is not None:
            self._check_placement()
            expected = (*expected[:-1], self._positive.share(self._p.workspace), self._target.name)
        if (
            args != expected
            or not self._anonymous_datagram(pass_fds[0])
            or any(self.present(self._target / name) for name in ("control.sock", *_INCOMPATIBLE_BASE_MARKERS))
        ):
            raise StageError("transport")
        environment = self._env(env)
        try:
            self._child = self._spawn(
                argv, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, shell=False, close_fds=True, pass_fds=pass_fds,
                start_new_session=True, umask=0o077,
            )
        except BaseException:
            self._tainted = True
            raise
        return self._child

    def witness_channel(self, control, process, lease, *, timeout):
        """Observe the owned socket's readiness, not the guest agent or guest network."""
        self._active()
        if (
            not self._target_matches() or process is not self._child or not 0 < timeout <= 30
            or control != self._target / "control.sock" or lease.name != self._target.name
            or self._state is None
        ):
            return None
        self._state.require(lease)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and process.poll() is None and self._target_matches():
            identity = self.identity(control, "socket", self._p.owner_uid)
            if identity is not None:
                self._witness = _ChannelWitness(lease, process, identity)
                return self._witness
            time.sleep(0.05)
        return None

    def run(self, argv, env, *, timeout, limit):
        args = self._check_command(argv)
        env = self._env(env)
        if args == ("list", "--source", "local", "--quiet"):
            return self._capture(argv, env, timeout, limit)
        if not self._target_matches():
            raise StageError("transport")
        if args == ("delete", self._target.name):
            if self._child is not None and self._child.poll() is None:
                raise StageError("cleanup", cleanup="unverified")
            self._allocated = None  # No retry by name after uncertain deletion.
            result = self._capture(argv, env, timeout, limit)
            if result.returncode:
                return result
            self._active()
            if self.present(self._target):
                raise StageError("cleanup", cleanup="unverified")
            # The private controllers own the marker until final reconciliation.
            if self._positive is None and self._ping is None:
                self._guard(False)
            return result
        witness = self._witness
        if (
            not args or args[0] != "exec" or witness is None or self._state is None
            or witness.process.poll() is not None
            or self.identity(self._target / "control.sock", "socket", self._p.owner_uid) != witness.socket_identity
        ):
            raise StageError("transport")
        if self._ping is not None:
            if type(self._ping) is not _Ping or self._positive is not None:
                raise StageError("transport")
            with self._ping.dispatch(self._state, witness.lease, args):
                result = self._capture(argv, env, timeout, limit)
                self._ping.confirm(args, result)
                return result
        if self._positive is None:
            owned_arguments(self._state, witness.lease, args)
        else:
            self._check_placement()
            self._positive.authorize(self._state, witness.lease, args)
            if args == self._positive.operation:
                if self._positive_started:
                    raise StageError("transport")
                self._positive_started = True
        return self._capture(argv, env, timeout, limit)
