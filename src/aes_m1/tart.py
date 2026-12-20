"""Pinned Tart command shapes for review only. No real executor in this slice."""

from __future__ import annotations

import re
from typing import NoReturn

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
