"""Local-only corroboration of a trusted standalone Tart provision receipt.

This component neither creates receipts from unknown files nor executes Tart.
The native admission path remains disabled.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat

from .tart_admission import PrebootMatch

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


class _OwnedHostObservation:
    """Only an observation subset of _HostTartOps; no allocation or process methods."""

    def __init__(self, preboot: PrebootMatch, receipt: _ProvisionedFiles):
        self._p, self._receipt = preboot, receipt
        self._base = preboot.workspace / "vms" / preboot.local.base_name

    def _scope(self, uid: int) -> None:
        p, r = self._p, self._receipt
        if uid != p.owner_uid or uid != os.geteuid() or uid == 0:
            raise ValueError("requires the dedicated owned account")
        for path in (p.workspace, p.tart_path, r.manifest):
            if r.private_root not in path.parents:
                raise ValueError("outside provision root")
        if p.workspace not in r.manifest.parents:
            raise ValueError("outside provision workspace")
        with _directory(r.private_root) as root, _directory(p.workspace) as workspace:
            a, b = os.fstat(root), os.fstat(workspace)
            if (
                any(not _owned(info, uid) or stat.S_IMODE(info.st_mode) != 0o700 for info in (a, b))
                or _id(b) != p.directory_identity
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
