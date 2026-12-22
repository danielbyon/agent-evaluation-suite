"""Harbor v0.30.0 import hooks for the fixed M1 control, not a general environment."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypeVar

from harbor.environments.base import BaseEnvironment
from harbor.environments.capabilities import EnvironmentCapabilities
from harbor.models.task.config import NetworkMode
from harbor.models.trial.config import TrialConfig
from harbor.models.verifier.result import VerifierResult
from harbor.trial.trial import Trial
from harbor.verifier.base import BaseVerifier

from .contract import (
    HARBOR_VERSION,
    TASK_DIRECTORY,
    absent_artifact_probe,
    absent_artifact_transfer,
    task_configuration,
    validate_transfer,
)
from .native_swift import Control, Guest, Receipt, StageError


@dataclass
class _Binding:
    guest: Guest
    control: Control
    receipt: Receipt | None = None
    error: StageError | None = None
    start_attempted: bool = False
    stop_task: asyncio.Task[None] | None = None

    def _unverified_stop(self) -> StageError:
        return (self.error.with_unverified_cleanup() if self.error is not None
                else StageError("cleanup", cleanup="unverified"))

    async def drain_stop(self) -> None:
        if self.stop_task is None:
            if self.start_attempted:
                raise self._unverified_stop()
            return
        try:
            await _await_owned(self.stop_task)
        finally:
            if self.stop_task.cancelled():
                raise self._unverified_stop()

    def forbidden(self) -> None:
        boundary = StageError("harbor_boundary")
        if self.error is None:
            self.error = boundary
        raise boundary


_binding: ContextVar[_Binding | None] = ContextVar("m1_swift_binding", default=None)
T = TypeVar("T")


async def _await_owned(worker: asyncio.Task[T]) -> T:
    """Reap the owned task before cancellation escapes its owner's scope."""
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        # Later cancellation must not cancel the thread's task or let cleanup
        # overlap it. Worker failures still take precedence over cancellation.
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                continue
        if not worker.cancelled():
            worker.result()
        raise


async def _blocking(operation: Callable[[], T]) -> T:
    return await _await_owned(asyncio.create_task(asyncio.to_thread(operation)))


class TartEnvironment(BaseEnvironment):
    def __init__(self, *args, **kwargs):
        binding = _binding.get()
        if binding is None:
            raise StageError("harbor_admission")
        self._binding = binding
        if any(kwargs.get(name) for name in (
            "mounts", "auto_mounting", "enable_ssh", "extra_docker_compose", "persistent_env",
        )):
            binding.forbidden()
        # Harbor supplies its default candidate mounts even when no mounting is requested.
        # This provider never activates them or uploads an environment directory.
        kwargs["auto_mounts"] = []
        kwargs["enable_environment_dir_upload"] = False
        super().__init__(*args, **kwargs)
        if (self.network_policy.network_mode != NetworkMode.NO_NETWORK
                or any(policy.network_mode != NetworkMode.NO_NETWORK
                       for policy in self._phase_network_policies)):
            binding.forbidden()

    @staticmethod
    def type() -> str:
        return "aes-m1-tart"

    @property
    def capabilities(self) -> EnvironmentCapabilities:
        return EnvironmentCapabilities(disable_internet=True, mounted=False)

    def _validate_definition(self):
        if self.environment_dir.resolve() != TASK_DIRECTORY / "environment":
            self._binding.forbidden()

    async def start(self, force_build: bool) -> None:
        if force_build:
            self._binding.forbidden()
        self._binding.start_attempted = True
        try:
            await _blocking(self._binding.guest.start)
        except StageError as exc:
            self._binding.error = exc
            raise

    def stop(self, delete: bool) -> asyncio.Task[None]:
        if not delete:
            self._binding.forbidden()
        # Register before Harbor can shield or cancel its first await of stop.
        if self._binding.stop_task is None:
            self._binding.stop_task = asyncio.create_task(self._stop_owned())
        # Harbor shields this same awaitable; do not create a second waiter task.
        return self._binding.stop_task

    async def _stop_owned(self) -> None:
        try:
            await _blocking(self._binding.guest.close)
        except StageError as exc:
            original = self._binding.error
            self._binding.error = original.with_unverified_cleanup() if original else exc
            if original is not None:
                raise self._binding.error from exc
            raise
        except Exception as exc:
            self._binding.error = self._binding._unverified_stop()
            raise self._binding.error from exc

    async def _fixture(self, control: Control) -> Receipt:
        if control is not self._binding.control or self._binding.receipt is not None:
            self._binding.forbidden()
        if self._binding.error is not None:
            raise self._binding.error
        try:
            receipt = await _blocking(lambda: self._binding.guest.run(control))
        except StageError as exc:
            self._binding.error = exc
            raise
        self._binding.receipt = receipt
        return receipt

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self._binding.forbidden()

    async def is_dir(self, path, user=None) -> bool:
        if absent_artifact_probe(str(path), user):
            return False  # No declaration, no publishing directory, no transfer.
        self._binding.forbidden()

    async def upload_file(self, source_path, target_path):
        self._binding.forbidden()

    async def download_file(self, source_path, target_path):
        if absent_artifact_transfer(str(source_path), target_path, self.trial_paths.artifacts_dir):
            raise FileNotFoundError("M1 has no conventional publish directory")
        self._binding.forbidden()

    async def upload_dir(self, source_dir, target_dir):
        self._noop_transfer(target_dir, source_dir)

    async def download_dir(self, source_dir, target_dir):
        self._noop_transfer(source_dir, target_dir)

    def _noop_transfer(self, remote: str, local: Path) -> None:
        try:
            validate_transfer(remote, local, self.trial_paths.agent_dir)
        except StageError:
            self._binding.forbidden()


class SwiftVerifier(BaseVerifier):
    def __init__(self, *, control: str, **kwargs):
        super().__init__(**kwargs)
        self.control = Control(control)

    async def verify(self) -> VerifierResult:
        if not isinstance(self.environment, TartEnvironment) or self.step_name is not None:
            raise StageError("harbor_boundary")
        result = await self.environment._fixture(self.control)
        return VerifierResult(rewards={"reward": result.reward})


@dataclass(frozen=True)
class Observation:
    trial_id: str
    receipt: Receipt


async def run_harbor_control(guest: Guest, scratch_parent: Path, control: Control) -> Observation:
    """Pinned local Harbor trial; guest provisioning/admission happens outside it."""
    if version("harbor") != HARBOR_VERSION:
        raise StageError("harbor_admission")
    binding = _Binding(guest, control)
    token = _binding.set(binding)
    try:
        # Harbor's native result, logs and lock live only in suite-owned scratch.
        with TemporaryDirectory(prefix="aes-m1-harbor-", dir=scratch_parent) as directory:
            config = TrialConfig.model_validate(task_configuration(Path(directory), control))
            trial = await Trial.create(config)
            try:
                native = await trial.run()
            finally:
                await binding.drain_stop()
            if binding.error is not None:
                raise binding.error
            receipt = binding.receipt
            if (native.exception_info is not None or native.verifier_result is None
                    or receipt is None
                    or native.verifier_result.rewards != {"reward": receipt.reward}):
                raise StageError("harbor_result")
            return Observation(str(trial.id), receipt)
    finally:
        _binding.reset(token)
