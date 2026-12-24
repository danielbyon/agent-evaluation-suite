"""Test custody with a tiny synthetic archive and a non-executable placeholder."""

import hashlib
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from aes_m1 import codex_artifact as artifact


CANDIDATE = "a" * 64
ATTEMPT = "b" * 32
MEMBER = "codex-aarch64-apple-darwin"
PAYLOAD = b"synthetic bytes"


class CodexArtifactTests(unittest.TestCase):
    def setUp(self):
        self.stage = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.stage / (MEMBER + ".tar.gz")
        self.binary = self.stage / MEMBER
        self.binary.write_bytes(PAYLOAD)
        self.enterContext(patch.multiple(
            artifact, _STAGE=self.stage, _BINARY_SIZE=len(PAYLOAD),
            _BINARY_SHA256=hashlib.sha256(PAYLOAD).hexdigest(),
        ))

    def pack(self, *members):
        with tarfile.open(self.archive, "w:gz") as archive:
            for name, kind in members:
                info = tarfile.TarInfo(name)
                info.type = kind
                if kind == tarfile.REGTYPE:
                    info.size = len(PAYLOAD)
                archive.addfile(info, io.BytesIO(PAYLOAD))
        data = self.archive.read_bytes()
        self.enterContext(patch.multiple(
            artifact, _ARCHIVE_SIZE=len(data), _ARCHIVE_SHA256=hashlib.sha256(data).hexdigest()
        ))

    def reject(self, candidate=CANDIDATE, attempt=ATTEMPT):
        with self.assertRaises((ValueError, OSError)):
            with artifact.prepare_ping(candidate, attempt):
                self.fail("unexpected handoff")

    def test_scoped_read_only_streams_and_real_fixture_pin(self):
        self.pack((MEMBER, tarfile.REGTYPE))
        with artifact.prepare_ping(CANDIDATE, ATTEMPT) as (manifest, binary, fixture):
            self.assertEqual((manifest.candidate, manifest.attempt), (CANDIDATE, ATTEMPT))
            self.assertEqual(manifest.cli_version, "0.180.0")
            self.assertEqual(manifest.archive_sha256, hashlib.sha256(self.archive.read_bytes()).hexdigest())
            self.assertEqual(manifest.binary_sha256, hashlib.sha256(PAYLOAD).hexdigest())
            self.assertEqual(manifest.binary_size, len(PAYLOAD))
            self.assertFalse(binary.writable() or fixture.writable())
            self.assertEqual(binary.read(), PAYLOAD)
            source = fixture.read()
            self.assertEqual(len(source), manifest.fixture_size)
            self.assertEqual(hashlib.sha256(source).hexdigest(), manifest.fixture_sha256)
        self.assertTrue(binary.closed and fixture.closed)

    def test_invalid_scope(self):
        self.pack((MEMBER, tarfile.REGTYPE))
        self.reject(candidate="A" * 64)
        self.reject(attempt="b" * 31)

    def test_wrong_member_type_name_or_count(self):
        regular = MEMBER, tarfile.REGTYPE
        for members in ((), (regular, regular), (("other", tarfile.REGTYPE),),
                        ((MEMBER, tarfile.DIRTYPE),), ((MEMBER, tarfile.SYMTYPE),)):
            with self.subTest(members=members):
                self.pack(*members)
                self.reject()

    def test_stage_mode_and_executable_placeholder(self):
        self.pack((MEMBER, tarfile.REGTYPE))
        self.stage.chmod(0o500)
        try:
            with self.assertRaisesRegex(ValueError, "private staging directory"):
                with artifact.prepare_ping(CANDIDATE, ATTEMPT):
                    self.fail("accepted incorrect staging mode")
        finally:
            self.stage.chmod(0o700)
        self.binary.chmod(0o700)
        with self.assertRaisesRegex(ValueError, "non-executable"):
            with artifact.prepare_ping(CANDIDATE, ATTEMPT):
                self.fail("accepted executable placeholder")

    def test_missing_or_changed_bytes(self):
        self.reject()
        self.pack((MEMBER, tarfile.REGTYPE))
        with patch.object(artifact, "_FIXTURE_SHA256", "0" * 64):
            self.reject()
        self.binary.write_bytes(b"x" * len(PAYLOAD))
        self.reject()
        self.binary.write_bytes(PAYLOAD)
        self.archive.write_bytes(b"x" * self.archive.stat().st_size)
        self.reject()
