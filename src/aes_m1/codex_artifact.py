"""Prepare the two pinned guest inputs for a single public Codex ping.

The operator stages the official archive and its verified, non-executable
member under .aes-m1-codex-stage in this checkout. The directory is private
and ignored locally. Signature verification belongs to acquisition. This
reader checks byte identity and neither installs nor executes the inputs.
"""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat
import tarfile
from typing import BinaryIO, Iterator


_STAGE = Path(__file__).resolve().parents[2] / ".aes-m1-codex-stage"
_FIXTURE = Path(__file__).with_name("codex_ping.py")
_MEMBER = "codex-aarch64-apple-darwin"
_ARCHIVE = _MEMBER + ".tar.gz"

# Official openai/codex rust-v0.180.0 release asset and its sole Mach-O member.
_ARCHIVE_SIZE = 121714133
_ARCHIVE_SHA256 = "831d567bcae971710c6f8ea876dc25c386d25b1f4c9149fad421e506ab5ade8a"
_BINARY_SIZE = 302923248
_BINARY_SHA256 = "80203a1d83c9e8ec14ae4089f33adc3cd0d9df1007498cb129f14b2fe811316c"
_FIXTURE_SHA256 = "78ba083a42e18c37eb068f559b1d904b08679c6f23131464f36411ff00a1e4b9"
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


@dataclass(frozen=True)
class PingManifest:
    candidate: str
    attempt: str
    cli_version: str
    archive_sha256: str
    binary_size: int
    binary_sha256: str
    fixture_size: int
    fixture_sha256: str


def _check(stream: BinaryIO, maximum: int, digest: str) -> int:
    before = os.fstat(stream.fileno())
    if (
        not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
        or before.st_uid != os.getuid() or not 0 < before.st_size <= maximum
    ):
        raise ValueError("unexpected ping file")
    if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
        raise ValueError("ping digest mismatch")
    after = os.fstat(stream.fileno())
    if before.st_ctime_ns != after.st_ctime_ns or before.st_size != after.st_size:
        raise ValueError("ping file changed")
    stream.seek(0)
    return before.st_size


def _check_archive(stream: BinaryIO) -> None:
    if _check(stream, _ARCHIVE_SIZE, _ARCHIVE_SHA256) != _ARCHIVE_SIZE:
        raise ValueError("wrong archive size")
    with tarfile.open(fileobj=stream, mode="r:gz") as archive:
        member = archive.next()
        if (
            member is None or member.name != _MEMBER or not member.isfile()
            or member.linkname or member.sparse is not None
            or member.size != _BINARY_SIZE or archive.next() is not None
        ):
            raise ValueError("unexpected Codex archive layout")


@contextmanager
def prepare_ping(candidate: str, attempt: str) -> Iterator[tuple[PingManifest, BinaryIO, BinaryIO]]:
    """Yield a manifest and open binary and fixture streams at offset zero.

    Use the streams directly for the two fixed guest inputs. Their lifetime
    ends with this context. The receiver must check both sizes and digests
    before use. The caller supplies the independently verified candidate ID.
    """
    if (
        type(candidate) is not str or not re.fullmatch(r"[0-9a-f]{64}", candidate)
        or type(attempt) is not str or not re.fullmatch(r"[0-9a-f]{32}", attempt)
    ):
        raise ValueError("invalid ping scope")
    directory = os.open(_STAGE, _READ | os.O_DIRECTORY)
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("expected a private staging directory")
        with os.fdopen(os.open(_ARCHIVE, _READ, dir_fd=directory), "rb") as archive:
            _check_archive(archive)
        with (
            os.fdopen(os.open(_MEMBER, _READ, dir_fd=directory), "rb") as binary,
            os.fdopen(os.open(_FIXTURE, _READ), "rb") as fixture,
        ):
            if os.fstat(binary.fileno()).st_mode & 0o111:
                raise ValueError("staged binary must be non-executable")
            if _check(binary, _BINARY_SIZE, _BINARY_SHA256) != _BINARY_SIZE:
                raise ValueError("wrong binary size")
            size = _check(fixture, 65536, _FIXTURE_SHA256)
            yield PingManifest(
                candidate, attempt, "0.180.0", _ARCHIVE_SHA256, _BINARY_SIZE,
                _BINARY_SHA256, size, _FIXTURE_SHA256,
            ), binary, fixture
    finally:
        os.close(directory)
