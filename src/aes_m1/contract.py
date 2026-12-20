"""The closed Harbor task configuration and its no-op transfer convention."""

from pathlib import Path
import tomllib

from .native_swift import TASK_DIRECTORY, Control, StageError

HARBOR_VERSION = "0.30.0"
HARBOR_REVISION = "90994b2f24c3f680e5e51fa583fbdd9ba691a480"


def task_configuration(scratch: Path, control: Control) -> dict:
    if not isinstance(control, Control) or not scratch.is_absolute():
        raise StageError("harbor_admission")
    with (TASK_DIRECTORY / "task.toml").open("rb") as stream:
        task = tomllib.load(stream)
    if task != {
        "schema_version": "1.4",
        "artifacts": [],
        "metadata": {
            "required_guest_os": "Darwin", "required_guest_arch": "arm64",
            "suite_case": "native-swift-controls",
        },
        "environment": {"network_mode": "no-network"},
        "agent": {"network_mode": "no-network"},
        "verifier": {"environment_mode": "shared", "network_mode": "no-network"},
    }:
        raise StageError("harbor_admission")
    return {
        "task": {"path": TASK_DIRECTORY},
        "agent": {"name": "nop"},
        "environment": {"import_path": "aes_m1.harbor:TartEnvironment", "delete": True},
        "verifier": {
            "import_path": "aes_m1.harbor:SwiftVerifier",
            "kwargs": {"control": control.value},
        },
        "artifacts": [],
        "trials_dir": scratch,
        "trial_name": control.value,
    }


def validate_transfer(remote: str, local: Path, expected_local: Path) -> None:
    # The nop plugin never emits agent logs. These exact Harbor convention calls
    # carry no data. Do not mount, copy, or translate arbitrary paths.
    if remote != "/logs/agent" or Path(local) != expected_local:
        raise StageError("harbor_boundary")


def absent_artifact_probe(remote: str, user: str | None) -> bool:
    # Harbor probes the implicit publish path as root for POSIX environments.
    # For this closed task the path is absent by contract; no user is invoked.
    return remote == "/logs/artifacts" and user in (None, "root")


def absent_artifact_transfer(remote: str, local: Path, artifacts_dir: Path) -> bool:
    # Harbor maps the implicit source directly under the trial's artifacts dir.
    return remote == "/logs/artifacts" and Path(local) == artifacts_dir / "logs/artifacts"
