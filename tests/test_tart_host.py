"""Synthetic files only; not evidence about the provisioned native image."""

import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from aes_m1.tart_host import _FileStamp, _OwnedHostObservation, _ProvisionedFiles


class LocalObservationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.workspace = root / "state"
        self.base = self.workspace / "vms" / "aes-m1-base-test"
        self.base.mkdir(parents=True, mode=0o700)
        self.workspace.chmod(0o700)
        tools = root / "tools"
        tools.mkdir(mode=0o700)
        self.binary = tools / "tart"
        self.binary.write_bytes(b"not a native executable")
        self.binary.chmod(0o700)
        self.manifest = self.workspace / "original-manifest.json"
        self.manifest.write_bytes(b'{"synthetic":true}\n')
        self.files = tuple(self.base / name for name in ("config.json", "disk.img", "nvram.bin"))
        for file in self.files:
            file.write_bytes(b"synthetic content")
            file.chmod(0o600)
        self.uid = os.getuid()
        self.digest = "sha256:" + hashlib.sha256(self.manifest.read_bytes()).hexdigest()
        self.launcher_digest = "sha256:" + hashlib.sha256(self.binary.read_bytes()).hexdigest()
        ident = lambda path: (path.stat().st_dev, path.stat().st_ino)
        self.preboot = SimpleNamespace(
            workspace=self.workspace, directory_identity=ident(self.workspace),
            owner_uid=self.uid, tart_path=self.binary, tart_digest=self.launcher_digest,
            base_directory_identity=ident(self.base), upstream_digest=self.digest,
            local=SimpleNamespace(base_name=self.base.name),
        )
        receipt = _ProvisionedFiles(
            private_root=root, archive_launcher=_FileStamp.from_stat(self.binary.stat()),
            manifest=self.manifest,
            base_files=tuple(_FileStamp.from_stat(file.stat()) for file in self.files),
        )
        self.observer = _OwnedHostObservation(self.preboot, receipt)

    def test_observes_only_the_verified_exact_launcher_and_base(self):
        self.assertTrue(self.observer.launcher_matches(self.binary, self.launcher_digest, self.uid))
        self.assertEqual(
            self.observer.staged_base_identity(self.base, self.uid),
            (self.preboot.base_directory_identity, self.digest),
        )
        self.assertFalse(self.observer.launcher_matches(self.binary, self.launcher_digest, self.uid + 1))
        self.assertIsNone(self.observer.staged_base_identity(self.base.parent / "other", self.uid))

    def test_refuses_symlink_replacement(self):
        disk = self.files[1]
        moved = disk.with_name("moved")
        disk.rename(moved)
        disk.symlink_to(moved)
        self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))

    def test_refuses_wrong_manifest_even_when_base_stamps_match(self):
        self.manifest.write_bytes(b"wrong manifest")
        self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))

    def test_refuses_workspace_not_private(self):
        self.workspace.chmod(0o750)
        self.assertFalse(self.observer.launcher_matches(self.binary, self.launcher_digest, self.uid))
        self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))

    def test_refuses_same_size_rewrite_and_launcher_replacement(self):
        self.files[0].write_bytes(b"different content")
        self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))
        renamed = self.binary.with_name("previous")
        self.binary.rename(renamed)
        self.binary.write_bytes(renamed.read_bytes())
        self.binary.chmod(0o700)
        self.assertFalse(self.observer.launcher_matches(self.binary, self.launcher_digest, self.uid))

    def test_refuses_overlay_or_saved_state_without_touching_the_three_base_files(self):
        for name in ("overlay.asif", "state.vzvmsave"):
            with self.subTest(name=name):
                flag = self.base / name
                flag.write_bytes(b"synthetic marker")
                self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))
                flag.unlink()
                flag.symlink_to(self.base / "nonexistent-synthetic-target")
                self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))
                flag.unlink()
                flag.mkdir()
                self.assertIsNone(self.observer.staged_base_identity(self.base, self.uid))
                flag.rmdir()
        self.assertEqual(
            self.observer.staged_base_identity(self.base, self.uid),
            (self.preboot.base_directory_identity, self.digest),
        )
