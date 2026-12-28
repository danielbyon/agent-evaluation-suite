"""Private M1 Codex ping. The operator owns preboot and revision verification."""

from contextlib import closing
from dataclasses import dataclass
import json
import secrets
import tarfile

from .codex_artifact import PingManifest
from .codex_completion import PingObservation, PingReceipt, ResponseIdentity, verify_ping_completion
from .codex_operations import _Ping
from .native_swift import FixtureState, Guest, StageError
from .tart import _LocalTart
from .tart_admission import PrebootMatch
from .tart_host import _OwnedTartOps, _ProvisionedFiles


@dataclass(frozen=True)
class NativePingReceipt:
    """An observed ping after verified teardown. No admission decision or grade."""

    manifest: PingManifest
    clone: str
    completion: PingReceipt


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate event field")
    return obj


def _completion(ping: _Ping, output: str) -> PingReceipt:
    m = ping.manifest
    lines = output.splitlines()
    if (
        not output.isascii() or not output.endswith("\n") or len(lines) != 6
        or lines[0] != f"{ping.header} ping 0"
        or lines[1] != f"sent resp_{m.attempt}"
    ):
        raise StageError("receipt")
    try:
        events = tuple(json.loads(line, object_pairs_hook=_unique) for line in lines[2:])
        # Version comes from the pinned executable digest. The process status,
        # response ID and thread events come from the supervisor's separate pipes.
        observation = PingObservation(
            m.candidate, m.attempt, m.cli_version, int(lines[0].split()[-1]), events,
        )
        response = ResponseIdentity(m.candidate, m.attempt, lines[1].removeprefix("sent "))
        return verify_ping_completion(m.candidate, m.attempt, observation, response=response)
    except (ValueError, RecursionError) as exc:
        raise StageError("receipt") from exc


def _run_owned_ping(
    preboot: PrebootMatch, provision: _ProvisionedFiles, state: FixtureState,
    revision: str, attempt: str,
) -> NativePingReceipt:
    """Use one exclusive operation and a single no-share clone.

    The caller binds the reviewed revision, attempt, staged inputs and
    provision evidence before entry. Only the controller clears the marker.
    """
    if type(preboot) is not PrebootMatch or type(provision) is not _ProvisionedFiles:
        raise StageError("native_preflight")
    state.require(preboot.local.lease)
    name = "aes-m1-trial-" + secrets.token_hex(16)
    with _OwnedTartOps(preboot, provision, state=state) as host:
        client = _LocalTart(preboot, state, host)
        guest = Guest(client, preboot.local.base_name, name)
        if guest._local_names("native_preflight") != {preboot.local.base_name}:
            raise StageError("native_preflight")
        try:
            with _Ping(revision, attempt) as ping:
                client._ping = host._ping = ping
                with closing(guest):
                    guest.start()
                    binary, fixture, supervise = ping.operations
                    guest._invoke(binary, "provisioning")
                    guest._invoke(fixture, "provisioning")
                    completion = _completion(ping, guest._invoke(supervise, "ping"))
            host._active()
            state.require(preboot.local.lease)
            if (
                ping.lease is None or host._allocated is not None
                or host.present(client._vm(name)) or not client._base_matches()
                or guest._local_names("cleanup") != {preboot.local.base_name}
            ):
                raise StageError("cleanup", cleanup="unverified")
            try:
                host._guard(False)
            except OSError as exc:
                host._guard(True)
                raise StageError("cleanup", cleanup="unverified") from exc
            state.release(ping.lease)
        except (OSError, ValueError, tarfile.TarError, StageError) as exc:
            stage = exc.stage if isinstance(exc, StageError) else "provisioning"
            if host._attempted:
                raise StageError(stage, cleanup="unverified") from exc
            raise StageError(stage, cleanup="not_attempted") from exc
        return NativePingReceipt(ping.manifest, name, completion)
