"""Typed lifecycle and evidence for the two public native Swift controls."""

from __future__ import annotations

import re
import secrets
import subprocess
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from threading import Lock
from typing import Callable, Protocol

_LOCAL_NAME = re.compile(r"[a-z][a-z0-9-]{0,63}")
_BASE_NAME = re.compile(r"aes-m1-base-[a-z0-9]{1,36}")
_TRIAL_NAME = re.compile(r"aes-m1-trial-[a-f0-9]{32}")
# The host adapter sets this only when child reaping failed.
_TART_REAP_CLEANUP_ATTRIBUTE = "_aes_m1_tart_reap_cleanup"
_IDENTITY = "/usr/bin/uname -s && /usr/bin/uname -m && /usr/bin/id -u"
_METADATA = """set -eu
export LC_ALL=C
/usr/bin/sw_vers -productVersion
/usr/bin/sw_vers -buildVersion
/usr/bin/xcodebuild -version
/usr/bin/xcrun --sdk macosx --show-sdk-version
/usr/bin/xcrun --sdk macosx swiftc --version | /usr/bin/sed -n '1p'
"""
TASK_DIRECTORY = Path(__file__).resolve().parents[2] / "tasks" / "m1-swift"


def fixture_driver() -> str:
    return (TASK_DIRECTORY / "tests" / "test.sh").read_text()


def fixture_source(control: Control) -> str:
    return (TASK_DIRECTORY / "tests" / f"{control.value}.swift").read_text()


class Control(StrEnum):
    SUCCESS = "success"
    TYPE_ERROR = "type_error"


class StageError(RuntimeError):
    """No grade is produced for a failed admission, transport or cleanup."""

    def __init__(self, stage: str, *, cleanup: str | None = None, outcome: str | None = None):
        self.stage = stage
        self.cleanup = cleanup
        self.outcome = outcome
        super().__init__(stage)

    def with_unverified_cleanup(self) -> StageError:
        return StageError(self.stage, cleanup="unverified", outcome=self.outcome)


@dataclass(frozen=True)
class Receipt:
    outcome: str
    identity: dict[str, str]
    cleanup: str = "verified"

    @property
    def reward(self) -> int:
        return int(self.outcome == "compiled")


@dataclass(frozen=True, eq=False)
class FixtureLease:
    name: str


class FixtureState:
    """Exclusive in-memory allocation for suite-owned synthetic state only."""

    def __init__(self):
        self._lock = Lock()
        self._leases: dict[str, FixtureLease] = {}

    def allocate(self, name: str) -> FixtureLease:
        with self._lock:
            if not _TRIAL_NAME.fullmatch(name) or name in self._leases:
                raise StageError("provisioning")
            lease = FixtureLease(name)
            self._leases[name] = lease
            return lease

    def require(self, lease: FixtureLease) -> None:
        with self._lock:
            if self._leases.get(lease.name) is not lease:
                raise StageError("cleanup", cleanup="unverified")

    def release(self, lease: FixtureLease) -> None:
        with self._lock:
            if self._leases.get(lease.name) is not lease:
                raise StageError("cleanup", cleanup="unverified")
            del self._leases[lease.name]


class FixtureClient(Protocol):
    """Only the suite-owned offline fixture supplies this contract in this slice."""

    def invoke(self, args: tuple[str, ...]) -> subprocess.CompletedProcess[str]: ...
    def allocate(self, base: str, name: str) -> FixtureLease: ...
    def start(self, lease: FixtureLease) -> None: ...
    def stop(self, lease: FixtureLease) -> None: ...
    def delete(self, lease: FixtureLease) -> None: ...


class Guest:
    """At most one clone from a named local base, never a registry reference."""

    def __init__(
        self, client: FixtureClient, base: str, name: str,
        on_allocated: Callable[[FixtureLease], None] | None = None,
    ):
        if not _BASE_NAME.fullmatch(base) or not _TRIAL_NAME.fullmatch(name):
            raise StageError("provisioning")
        self._client, self.base, self.name = client, base, name
        self._on_allocated = on_allocated
        self._lease: FixtureLease | None = None
        self._launch_attempted = False
        self._started_once = False
        self._identity: dict[str, str] | None = None

    def _invoke(self, args: tuple[str, ...], stage: str) -> str:
        try:
            result = self._client.invoke(args)
        except (OSError, subprocess.SubprocessError) as exc:
            cleanup = getattr(exc, _TART_REAP_CLEANUP_ATTRIBUTE, None)
            if cleanup != "unverified":
                cleanup = None
            raise StageError(stage, cleanup=cleanup) from exc
        except BaseException as exc:
            if getattr(exc, _TART_REAP_CLEANUP_ATTRIBUTE, None) == "unverified":
                exc.stage = stage
                exc.cleanup = "unverified"
            raise
        if result.returncode or len(result.stdout) > 4096:
            raise StageError(stage)
        return result.stdout

    def _local_names(self, stage: str) -> set[str]:
        names = self._invoke(("list", "--source", "local", "--quiet"), stage).splitlines()
        if len(set(names)) != len(names) or any(not _LOCAL_NAME.fullmatch(n) for n in names):
            raise StageError(stage)
        return set(names)

    def start(self) -> None:
        if self._started_once:
            raise StageError("provisioning")
        self._started_once = True
        names = self._local_names("provisioning")
        if self.base not in names or self.name in names:
            raise StageError("provisioning")
        try:
            # The allocator must return a positive capability after allocation.
            # A list result or attempted clone never establishes ownership.
            lease = self._client.allocate(self.base, self.name)
            if lease.name != self.name:
                raise StageError("provisioning", cleanup="unverified")
            self._lease = lease
            if self._on_allocated is not None:
                self._on_allocated(lease)
            self._launch_attempted = True
            self._client.start(lease)
            identity = self._invoke(
                ("exec", self.name, "/bin/sh", "-c", _IDENTITY), "guest_identity"
            ).splitlines()
            if (len(identity) != 3 or identity[:2] != ["Darwin", "arm64"]
                    or not re.fullmatch(r"[1-9][0-9]{0,8}", identity[2])):
                raise StageError("guest_identity")
            metadata = self._invoke(
                ("exec", self.name, "/bin/sh", "-c", _METADATA), "provisioning"
            ).splitlines()
            if (len(metadata) != 6 or any(not 1 <= len(v) <= 128 or not v.isascii()
                                           or not v.isprintable() for v in metadata)
                    or not re.fullmatch(r"\d+(?:\.\d+)+", metadata[0])
                    or not re.fullmatch(r"\d+(?:\.\d+)*", metadata[4])
                    or not metadata[2].startswith("Xcode ")
                    or not metadata[5].startswith("Apple Swift version ")):
                raise StageError("provisioning")
            self._identity = dict(zip(
                ("os", "architecture", "uid", "os_version", "os_build",
                 "xcode", "xcode_build", "sdk", "swift"),
                (*identity, *metadata), strict=True,
            ))
        except StageError as exc:
            self._close_after_failure(exc)
            raise
        except (OSError, subprocess.SubprocessError) as cause:
            exc = StageError(
                "transport" if self._lease is not None else "provisioning",
                cleanup="unverified" if self._lease is None else None,
            )
            self._close_after_failure(exc)
            raise exc from cause
        except BaseException as primary:
            try:
                self.close()
            except StageError as cleanup:
                if getattr(primary, _TART_REAP_CLEANUP_ATTRIBUTE, None) != "unverified":
                    raise
                # The host hold can make teardown fail after this interruption.
                primary.cleanup = "unverified"
                primary.add_note(
                    f"Guest teardown also raised {type(cleanup).__name__} at {cleanup.stage}; "
                    "cleanup remains unverified."
                )
            raise

    def _close_after_failure(self, original: StageError) -> None:
        try:
            self.close()
        except StageError as cleanup:
            raise original.with_unverified_cleanup() from cleanup

    def run(self, control: Control) -> Receipt:
        if self._identity is None or self._lease is None:
            raise StageError("guest_identity")
        identity = self._identity.copy()
        try:
            if not isinstance(control, Control):
                raise StageError("receipt")
            source = fixture_source(control)
            nonce = secrets.token_hex(16)
            result = self._invoke(
                ("exec", self.name, "/bin/sh", "-c", fixture_driver(), "aes-m1", nonce, control, source),
                "transport",
            )
            for marker, stage in (
                ("setup_missing", "provisioning"),
                ("identity_invalid", "guest_identity"),
                ("freshness_failed", "freshness"),
                ("fixture_failed", "fixture"),
            ):
                if result == f"AES-M1 {nonce} {marker}\n":
                    raise StageError(stage, outcome=marker)
            outcome = "compiled" if control is Control.SUCCESS else "compiler_rejected"
            if result != f"AES-M1 {nonce} {outcome}\n":
                raise StageError("receipt")
        except StageError as exc:
            self._close_after_failure(exc)
            raise
        except BaseException as primary:
            try:
                self.close()
            except StageError as cleanup:
                if getattr(primary, _TART_REAP_CLEANUP_ATTRIBUTE, None) != "unverified":
                    raise
                # Preserve the marked reap interruption if the held adapter
                # prevents the guest teardown from completing.
                primary.cleanup = "unverified"
                primary.add_note(
                    f"Guest teardown also raised {type(cleanup).__name__} at {cleanup.stage}; "
                    "cleanup remains unverified."
                )
            raise

        # Harbor only receives a reward after the exact guest is gone.
        try:
            self.close()
        except StageError as cleanup:
            raise StageError("cleanup", cleanup="unverified", outcome=outcome) from cleanup
        return Receipt(outcome=outcome, identity=identity)

    def close(self) -> None:
        self._identity = None
        lease = self._lease
        if lease is None:
            return
        # Consume the cleanup attempt before calling the transport. A failed
        # stop/delete may already have taken effect; never retry by name.
        self._lease = None
        try:
            if self._launch_attempted:
                self._launch_attempted = False
                self._client.stop(lease)
            self._client.delete(lease)
            if self.name in self._local_names("cleanup"):
                raise StageError("cleanup", cleanup="unverified")
        except (OSError, subprocess.SubprocessError, StageError) as exc:
            raise StageError("cleanup", cleanup="unverified") from exc
