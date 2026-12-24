"""The only two guest operations for the public M1 positive transfer."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import re
from typing import TYPE_CHECKING

from .candidate import File
from .native_swift import FixtureLease, FixtureState, StageError, _IDENTITY, _METADATA

if TYPE_CHECKING:
    from .tart_host import _FileStamp

_NAMES = ("Added.swift", "Existing.swift", "Extra.swift")


class _Role(Enum):
    SOURCE = "export"
    DESTINATION = "import"


# The tiny working tree lives in guest shell variables. No guest scratch
# directory, interpreter installation, or additional host share is needed.
_BASE = """set -euC
export LC_ALL=C
umask 077
existing='let value = 1'
removed='let obsolete = true'
stable='let stable = true'
"""

_EXPORT = """cd '/Volumes/My Shared Files/export'
added='let added = true'
existing='let value = 2'
extra='let extra = 3'
printf '%s\\n' "$added" > Added.swift
printf '%s\\n' "$existing" > Existing.swift
printf '%s\\n' "$extra" > Extra.swift
"""

_IMPORT = """cd '/Volumes/My Shared Files/import'
IFS= read -r added < Added.swift
IFS= read -r existing < Existing.swift
IFS= read -r extra < Extra.swift
"""

# Compare all bytes including the final newline. Only after the exact literal
# checks can the four fixed inventory lines appear on the receipt channel.
_CONFIRM = """unset removed
test -z "${removed+x}"
test "$added" = 'let added = true'
test "$existing" = 'let value = 2'
test "$extra" = 'let extra = 3'
test "$stable" = 'let stable = true'
printf '%s\\n' "$added" | /usr/bin/cmp -s - Added.swift
printf '%s\\n' "$existing" | /usr/bin/cmp -s - Existing.swift
printf '%s\\n' "$extra" | /usr/bin/cmp -s - Extra.swift
printf 'AES-M1 %s %s %s %s\\n' "$0" "$1" "$2" "$3"
printf '%s\\n' "$added" "$existing" "$extra" "$stable"
"""


@dataclass(frozen=True)
class _Placement:
    role: _Role
    attempt: str
    revision: str
    lease: FixtureLease
    directory_id: tuple[int, int]
    import_stamps: tuple["_FileStamp", ...]

    def check(self, state: FixtureState, name: str) -> None:
        state.require(self.lease)
        if (
            type(self.role) is not _Role or self.lease.name != name
            or len(self.import_stamps) != (len(_NAMES) if self.role is _Role.DESTINATION else 0)
            or not re.fullmatch("[a-f0-9]{32}", self.attempt)
            or not re.fullmatch("[a-f0-9]{64}", self.revision)
        ):
            raise StageError("native_preflight")

    @property
    def directory(self) -> str:
        return f"aes-{self.attempt}-{self.role.value}"

    def share(self, workspace: Path) -> str:
        if not workspace.is_absolute() or ":" in str(workspace) or ".." in workspace.parts:
            raise StageError("native_preflight")
        mode = ":ro" if self.role is _Role.DESTINATION else ""
        return f"--dir={self.role.value}:{workspace / self.directory}{mode}"

    @property
    def operation(self) -> tuple[str, ...]:
        body = _EXPORT if self.role is _Role.SOURCE else _IMPORT
        return (
            "exec", self.lease.name, "/bin/sh", "-c", _BASE + body + _CONFIRM,
            self.role.value, self.attempt, self.revision, self.lease.name,
        )

    def observe(self, output: str) -> tuple[File, ...]:
        header = f"AES-M1 {self.role.value} {self.attempt} {self.revision} {self.lease.name}\n"
        lines = output.splitlines(keepends=True)
        if len(lines) != 5 or lines[0] != header or not output.isascii():
            raise StageError("receipt")
        added, edited, extra, stable = (line.encode("ascii") for line in lines[1:])
        return (
            File("Sources/Added.swift", added),
            File("Sources/Existing.swift", edited),
            File("Sources/Extra.swift", extra, tracked=False),
            File("Sources/Stable.swift", stable),
        )

    def authorize(self, state: FixtureState, lease: FixtureLease, args: tuple[str, ...]) -> None:
        self.check(state, lease.name)
        if lease is not self.lease or (
            args != self.operation and args not in (
                ("exec", lease.name, "/bin/sh", "-c", _IDENTITY),
                ("exec", lease.name, "/bin/sh", "-c", _METADATA),
            )
        ):
            raise StageError("transport")
