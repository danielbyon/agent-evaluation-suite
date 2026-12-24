"""Pinned local Tart transport. Native admission remains closed by default."""

from __future__ import annotations

from dataclasses import dataclass
import re
import socket
import signal
import subprocess
from pathlib import Path
from threading import Event, Thread
from types import TracebackType
from typing import TYPE_CHECKING, Callable, NoReturn, Protocol, TypeVar

if TYPE_CHECKING:
    from .candidate_operations import _Placement
    from .tart_admission import PrebootMatch

from .codex_operations import _Ping
from .native_swift import (
    _BASE_NAME, _IDENTITY, _METADATA, _TRIAL_NAME, Control, FixtureLease, FixtureState,
    StageError, fixture_driver, fixture_source,
)

TART_VERSION = "2.43.0"
TART_REVISION = "666e1bdd27a0201e7a0b1fc5c9457d4ed68a20d3"


def launch_arguments(name: str, fd: int) -> tuple[str, ...]:
    if not _TRIAL_NAME.fullmatch(name) or fd < 3:
        raise StageError("provisioning")
    return (
        "run", "--no-graphics", "--no-clipboard", "--no-audio",
        "--no-usb-accessories", "--net-fd", str(fd), name,
    )


def clone_arguments(base: str, name: str) -> tuple[str, ...]:
    if not _BASE_NAME.fullmatch(base) or not _TRIAL_NAME.fullmatch(name):
        raise StageError("provisioning")
    return ("clone", base, name)


def owned_arguments(
    state: FixtureState, lease: FixtureLease, args: tuple[str, ...],
) -> tuple[str, ...]:
    state.require(lease)
    if args == ("delete", lease.name):
        return args
    if len(args) >= 5 and args[:4] == ("exec", lease.name, "/bin/sh", "-c"):
        if len(args) == 5 and args[4] in (_IDENTITY, _METADATA):
            return args
        if (len(args) == 9 and args[4:6] == (fixture_driver(), "aes-m1")
                and re.fullmatch(r"[a-f0-9]{32}", args[6])
                and args[7] in (Control.SUCCESS, Control.TYPE_ERROR)
                and args[8] == fixture_source(Control(args[7]))):
            return args
    raise StageError("provisioning")


def admit_real_tart() -> NoReturn:
    """No executable, existing state directory, or base image can be admitted."""
    raise StageError("native_tart_unavailable")


T = TypeVar("T")


class _DiscardPeer:
    """One anonymous, discard-only datagram transport for one launcher."""

    def __enter__(self) -> _DiscardPeer:
        self._child, self._sink = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._sink.settimeout(0.05)
        self._closed = Event()
        self._failed = Event()
        self._reader = Thread(target=self._discard, daemon=True)
        self._reader.start()
        return self

    def _discard(self) -> None:
        while not self._closed.is_set():
            try:
                self._sink.recv(65536)
            except TimeoutError:
                continue
            except OSError:
                if not self._closed.is_set():
                    self._failed.set()
                return

    def start(self, name: str, spawn: Callable[[tuple[str, ...], int], T]) -> T:
        try:
            fd = self._child.fileno()
            if self._failed.is_set() or self._closed.is_set() or fd < 3:
                raise StageError("transport")
            return spawn(launch_arguments(name, fd), fd)
        finally:
            self._child.close()

    def healthy(self) -> bool:
        return not self._failed.is_set() and not self._closed.is_set()

    def __exit__(
        self, _kind: type[BaseException] | None, _error: BaseException | None,
        _trace: TracebackType | None,
    ) -> None:
        self._closed.set()
        self._child.close()
        self._reader.join(timeout=0.25)
        self._sink.close()


@dataclass(frozen=True)
class _ChannelWitness:
    lease: FixtureLease
    process: subprocess.Popen
    socket_identity: tuple[int, int]


class _HostTartOps(Protocol):
    """Trusted local observations and bounded process operations; no default adapter."""

    def launcher_matches(self, path: Path, digest: str, uid: int) -> bool: ...
    def identity(self, path: Path, kind: str, uid: int) -> tuple[int, int] | None: ...
    def present(self, path: Path) -> bool: ...
    def staged_base_identity(self, path: Path, uid: int) -> tuple[tuple[int, int], str] | None:
        """Jointly observe the exact local base and the immutable manifest bound to it."""
        ...
    def run(
        self, argv: tuple[str, ...], env: dict[str, str], *, timeout: int, limit: int,
    ) -> subprocess.CompletedProcess[str]: ...
    def allocate_exact(
        self, argv: tuple[str, ...], env: dict[str, str], *, target: Path, timeout: int, limit: int,
    ) -> tuple[subprocess.CompletedProcess[str], tuple[int, int] | None]:
        """Prove which directory the operation itself allocated, not just path presence."""
        ...
    def launch(
        self, argv: tuple[str, ...], env: dict[str, str], *, pass_fds: tuple[int, ...],
    ) -> subprocess.Popen: ...
    def witness_channel(
        self, control: Path, process: subprocess.Popen, lease: FixtureLease, *, timeout: int,
    ) -> _ChannelWitness | None:
        """Witness containment and return the identity of that owned control socket."""
        ...


class _LocalTart:
    """Internal fixed-fixture lifecycle. Only a separately admitted host may wire it."""

    _positive: _Placement | None = None
    _ping: _Ping | None = None

    def __init__(self, preboot: PrebootMatch, state: FixtureState, host: _HostTartOps):
        self._preboot, self._state, self._host = preboot, state, host
        self._lease: FixtureLease | None = None
        self._owned_identity: tuple[int, int] | None = None
        self._process: subprocess.Popen | None = None
        self._network: _DiscardPeer | None = None
        self._channel: tuple[int, int] | None = None
        self._guest_verified = False
        self._check_workspace()
        if not self._base_matches():
            raise StageError("provisioning")

    def _vm(self, name: str) -> Path:
        return self._preboot.workspace / "vms" / name

    def _identity(self, path: Path, kind: str) -> tuple[int, int] | None:
        return self._host.identity(path, kind, self._preboot.owner_uid)

    def _check_workspace(self) -> None:
        p = self._preboot
        self._state.require(p.local.lease)
        if (
            self._identity(p.workspace, "directory") != p.directory_identity
            or not self._host.launcher_matches(p.tart_path, p.tart_digest, p.owner_uid)
        ):
            raise StageError("native_preflight")

    def _base_matches(self) -> bool:
        p = self._preboot
        return self._host.staged_base_identity(self._vm(p.local.base_name), p.owner_uid) == (
            p.base_directory_identity, p.upstream_digest,
        )

    def _environment(self) -> dict[str, str]:
        return {
            "HOME": "/var/empty", "PATH": "/usr/bin:/bin", "LC_ALL": "C",
            "TART_HOME": str(self._preboot.workspace),
            "DOCKER_CONFIG": str(self._preboot.workspace / "empty-docker"),
            "TART_NO_AUTO_PRUNE": "1", "TART_CLONE_PRUNE_LIMIT": "0",
        }

    def _run(
        self, args: tuple[str, ...], *, timeout: int = 30, control: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        self._check_workspace()
        if control is not None and self._identity(control, "socket") != self._channel:
            raise StageError("guest_identity")
        res = self._host.run(
            (str(self._preboot.tart_path), *args), self._environment(), timeout=timeout, limit=4096,
        )
        if len(res.stdout) > 4096:
            raise StageError("transport")
        return res

    def _require_clone(self, lease: FixtureLease) -> Path:
        self._check_workspace()
        path = self._vm(lease.name)
        self._state.require(lease)
        if (
            lease is not self._lease
            or self._identity(path, "directory") != self._owned_identity
        ):
            raise StageError("cleanup", cleanup="unverified")
        return path

    def allocate(self, base: str, name: str) -> FixtureLease:
        args = clone_arguments(base, name)
        path = self._vm(name)
        if (
            self._lease is not None or base != self._preboot.local.base_name
            or not self._base_matches()
            or self._host.present(path)
        ):
            raise StageError("provisioning")
        # Reserve the *name* first. The in-memory reservation is not a
        # filesystem ownership claim and is never returned on uncertainty.
        reserved = self._state.allocate(name)
        try:
            self._check_workspace()
            result, allocated = self._host.allocate_exact(
                (str(self._preboot.tart_path), *args), self._environment(),
                target=path, timeout=120, limit=4096,
            )
            identity = self._identity(path, "directory")
            if (
                result.returncode or len(result.stdout) > 4096
                or not isinstance(allocated, tuple) or len(allocated) != 2
                or any(type(value) is not int or value <= 0 for value in allocated)
                or identity != allocated or allocated == self._preboot.base_directory_identity
                or not self._base_matches()
                or self._host.present(path / "state.vzvmsave")
            ):
                raise StageError("provisioning", cleanup="unverified")
        except BaseException as exc:
            self._state.release(reserved)
            if isinstance(exc, (OSError, subprocess.SubprocessError, StageError)):
                raise StageError("provisioning", cleanup="unverified") from exc
            raise
        self._lease = reserved
        self._owned_identity = allocated
        return reserved

    def start(self, lease: FixtureLease) -> None:
        path = self._require_clone(lease)
        control = path / "control.sock"
        if self._process is not None or self._host.present(control):
            raise StageError("transport")
        if self._ping is not None:
            if (type(self._ping) is not _Ping or self._positive is not None
                    or self._ping is not getattr(self._host, "_ping", None)):
                raise StageError("native_preflight")
            self._ping.bind(self._state, lease)
        network = _DiscardPeer()
        network.__enter__()
        self._network = network

        def launch(args: tuple[str, ...], fd: int) -> subprocess.Popen:
            if self._positive is not None:
                self._positive.check(self._state, lease.name)
                if self._positive.lease is not lease:
                    raise StageError("provisioning")
                args = (*args[:-1], self._positive.share(self._preboot.workspace), lease.name)
            return self._host.launch(
                (str(self._preboot.tart_path), *args), self._environment(), pass_fds=(fd,),
            )

        self._process = network.start(lease.name, launch)
        witnessed = self._host.witness_channel(control, self._process, lease, timeout=30)
        self._require_clone(lease)
        if (
            witnessed is None or witnessed.lease is not lease
            or witnessed.process is not self._process
            or len(witnessed.socket_identity) != 2
            or any(type(value) is not int or value <= 0 for value in witnessed.socket_identity)
            or self._identity(control, "socket") != witnessed.socket_identity
            or not network.healthy() or self._process.poll() is not None
        ):
            raise StageError("guest_identity")
        self._channel = witnessed.socket_identity

    def invoke(self, args: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
        if args == ("list", "--source", "local", "--quiet"):
            return self._run(args)
        lease = self._lease
        if lease is None or not args or args[0] != "exec":
            raise StageError("transport")
        path = self._require_clone(lease)
        if (
            self._process is None or self._process.poll() is not None
            or self._network is None or not self._network.healthy()
            or self._channel is None or self._identity(path / "control.sock", "socket") != self._channel
        ):
            raise StageError("guest_identity")
        if self._ping is not None:
            if self._positive is not None:
                raise StageError("transport")
            self._ping.authorize(self._state, lease, args)
            allowed = args
        elif self._positive is None:
            allowed = owned_arguments(self._state, lease, args)
        else:
            self._positive.authorize(self._state, lease, args)
            allowed = args
        identity_probe = allowed == ("exec", lease.name, "/bin/sh", "-c", _IDENTITY)
        if not identity_probe and not self._guest_verified:
            raise StageError("guest_identity")
        result = self._run(allowed, timeout=90, control=path / "control.sock")
        if identity_probe:
            self._guest_verified = result.returncode == 0 and re.fullmatch(
                r"Darwin\narm64\n[1-9][0-9]{0,8}\n", result.stdout,
            ) is not None
        return result

    def stop(self, lease: FixtureLease) -> None:
        # Only a retained child process handle may ever be signalled.
        if lease is not self._lease:
            raise StageError("cleanup", cleanup="unverified")
        try:
            process = self._process
            if process is not None and process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        finally:
            if self._network is not None:
                self._network.__exit__(None, None, None)
                self._network = None
            self._channel = None
            self._guest_verified = False

    def delete(self, lease: FixtureLease) -> None:
        path = self._require_clone(lease)
        if self._process is not None and self._process.poll() is None:
            raise StageError("cleanup", cleanup="unverified")
        args = owned_arguments(self._state, lease, ("delete", lease.name))
        # Both private controllers retain the lease through the final inventory check.
        if self._positive is None and self._ping is None:
            self._state.release(lease)
        self._lease = None
        if self._run(args).returncode or self._host.present(path):
            raise StageError("cleanup", cleanup="unverified")
