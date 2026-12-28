"""Three fixed Tart operations for the public Codex ping.

The two file transfers use the guest agent's regular-file input. Only the
host's verified, open descriptors can supply the bytes. The final operation
has disconnected stdin and supervises both guest children within one exec.
"""

from contextlib import contextmanager
import subprocess

from .codex_artifact import prepare_ping
from .native_swift import FixtureLease, FixtureState, StageError, _IDENTITY, _METADATA


# These literals are the complete guest programs. Data travels in separate
# arguments and file descriptors. Nothing is interpreted by a shell.
_COMMON = r"""
import hashlib, os, stat, sys
from pathlib import Path

os.umask(0o077)
revision, attempt, clone = sys.argv[1:4]
header = f"AES-M1 {revision} {attempt} {clone}"
root = Path("/private/tmp") / ("aes-ping-" + attempt)
binary = root / "codex"
fixture = root / "codex_ping.py"

def require(ok):
    if not ok:
        raise ValueError("ping input mismatch")

def check(path, size, digest):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and info.st_nlink == 1 and info.st_size == int(size))
    h = hashlib.sha256()
    with path.open("rb") as src:
        for part in iter(lambda: src.read(1024 * 1024), b""):
            h.update(part)
    require(h.hexdigest() == digest)

require(os.getuid() != 0)
"""

_RECEIVE = _COMMON + r"""
role, size, digest = sys.argv[4:]
require(role in ("binary", "fixture"))
if role == "binary":
    root.mkdir(mode=0o700)
info = root.lstat()
require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
        and stat.S_IMODE(info.st_mode) == 0o700)
target = binary if role == "binary" else fixture
remaining = int(size)
with target.open("xb") as dest:
    while remaining:
        part = sys.stdin.buffer.read(min(remaining, 1024 * 1024))
        require(part)
        dest.write(part)
        remaining -= len(part)
    require(not sys.stdin.buffer.read(1))
check(target, size, digest)
print(header, role, size, digest)
"""

_SUPERVISE = _COMMON + r"""
from contextlib import contextmanager
import re, selectors, subprocess, time

deadline = time.monotonic() + 70

def remaining():
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds

def read(pipe, limit, line=False):
    data = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(pipe, selectors.EVENT_READ)
        while True:
            if not selector.select(remaining()):
                raise TimeoutError
            chunk = os.read(pipe.fileno(), limit + 1 - len(data))
            if not chunk:
                return bytes(data)
            data.extend(chunk)
            require(len(data) <= limit)
            if line and b"\n" in data:
                return bytes(data)

check(binary, *sys.argv[4:6])
check(fixture, *sys.argv[6:8])
binary.chmod(0o500)
work = root / "task"
home = root / "home"
codex_home = root / "state"
tmp = root / "tmp"
for folder in (work, home, codex_home, tmp):
    folder.mkdir(mode=0o700)
env = dict(HOME=str(home), CODEX_HOME=str(codex_home), TMPDIR=str(tmp),
           PATH="/usr/bin:/bin", LC_ALL="C")
subprocess.run(["/usr/bin/git", "init", "--quiet", "--template="],
               cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
               stderr=subprocess.DEVNULL, timeout=remaining(), check=True)

@contextmanager
def child(argv):
    proc = subprocess.Popen(argv, env=env, cwd=work, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        yield proc
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)

with child(["/usr/bin/python3", "-I", "-B", "-S", str(fixture), attempt]) as server:
    ready = re.fullmatch(rb"ready ([1-9][0-9]{0,4})\n", read(server.stdout, 16, True))
    require(ready and int(ready[1]) <= 65535)
    port = int(ready[1])
    config = (
        'model_provider = "aes_ping"\n[model_providers.aes_ping]\nname = "AES ping"\n'
        f'base_url = "http://127.0.0.1:{port}/v1"\nwire_api = "responses"\n'
        'requires_openai_auth = false\nsupports_websockets = false\n'
        'request_max_retries = 0\nstream_max_retries = 0\n'
    )
    with (codex_home / "config.toml").open("x") as out:
        out.write(config)
    with child([str(binary), "exec", "--ephemeral", "--json", "--model",
                "aes-synthetic", "AES ping " + attempt]) as cli:
        events = read(cli.stdout, 3072)
        status = cli.wait(timeout=remaining())
    delivery = read(server.stdout, 64)
    require(server.wait(timeout=remaining()) == 0)
require(delivery == f"sent resp_{attempt}\n".encode())
require(events.endswith(b"\n") and len(events.splitlines()) == 4)
print(header, "ping", status)
print(delivery.decode("ascii"), end="")
sys.stdout.flush()
sys.stdout.buffer.write(events)
"""


class _Ping:
    """One ordered sequence bound to an owned clone after allocation."""

    def __init__(self, revision: str, attempt: str):
        self._inputs = prepare_ping(revision, attempt)
        self.lease: FixtureLease | None = None
        self._next = 0
        self._active = None

    def __enter__(self):
        self.manifest, self._binary, self._fixture = self._inputs.__enter__()
        return self

    def __exit__(self, *exc):
        return self._inputs.__exit__(*exc)

    def bind(self, state: FixtureState, lease: FixtureLease) -> None:
        state.require(lease)
        if self.lease is not None:
            raise StageError("native_preflight")
        self.lease = lease
        m = self.manifest
        scope = (m.candidate, m.attempt, lease.name)
        self.header = "AES-M1 " + " ".join(scope)
        binary = (str(m.binary_size), m.binary_sha256)
        fixture = (str(m.fixture_size), m.fixture_sha256)
        python = (lease.name, "/usr/bin/env", "-i", "PATH=/usr/bin:/bin", "LC_ALL=C",
                  "/usr/bin/python3", "-I", "-B", "-S", "-c")
        self.operations = (
            ("exec", "-i", *python, _RECEIVE, *scope, "binary", *binary),
            ("exec", "-i", *python, _RECEIVE, *scope, "fixture", *fixture),
            ("exec", *python, _SUPERVISE, *scope, *binary, *fixture),
        )
        self._sequence = (
            ("exec", lease.name, "/bin/sh", "-c", _IDENTITY),
            ("exec", lease.name, "/bin/sh", "-c", _METADATA),
            *self.operations,
        )

    def authorize(self, state, lease, args):
        state.require(lease)
        if (self.lease is not lease or not 0 <= self._next < len(self._sequence)
                or args != self._sequence[self._next]):
            raise StageError("transport")

    @contextmanager
    def dispatch(self, state, lease, args):
        """Consume before spawn. A rejected or interrupted step cannot be retried."""
        self.authorize(state, lease, args)
        index = self._next
        self._next = -1
        self._active = args
        try:
            yield
        finally:
            self._active = None
        self._next = index + 1

    def confirm(self, args, result):
        if result.returncode:
            raise StageError("transport")
        if args in self.operations[:2]:
            expected = self.header + " " + " ".join(args[-3:]) + "\n"
            if result.stdout != expected:
                raise StageError("provisioning")

    def stdin_for(self, args):
        if args != self._active:
            raise StageError("transport")
        if args == self.operations[0]:
            stream = self._binary
        elif args == self.operations[1]:
            stream = self._fixture
        else:
            return subprocess.DEVNULL
        if stream.closed or stream.tell() != 0:
            raise StageError("transport")
        return stream
