import unittest
from dataclasses import replace
from pathlib import Path

from aes_m1.native_swift import FixtureState, StageError
from aes_m1.tart import TART_REVISION, TART_VERSION, admit_real_tart
from aes_m1.tart_admission import (
    NetworkProfile,
    StagedBaseReceipt,
    VerifiedNativeInputs,
    validate_staged_base,
)


class AdmissionFixture(unittest.TestCase):
    def setUp(self):
        self.state = FixtureState()
        self.lease = self.state.allocate("aes-m1-trial-" + "1" * 32)
        self.expected = VerifiedNativeInputs(
            lease=self.lease,
            tart_path=Path("/synthetic/aes-tools/tart"),
            tart_digest="sha256:" + "2" * 64,
            upstream_digest="sha256:" + "3" * 64,
            private_parent=Path("/synthetic/aes-staging"),
            owner_uid=501,
            base_name="aes-m1-base-pinned",
        )
        self.receipt = StagedBaseReceipt(
            lease=self.lease,
            tart_path=self.expected.tart_path,
            tart_version=TART_VERSION,
            tart_revision=TART_REVISION,
            tart_digest=self.expected.tart_digest,
            upstream_digest=self.expected.upstream_digest,
            workspace=self.expected.private_parent / self.lease.name,
            owner_uid=501,
            directory_mode=0o700,
            base_name=self.expected.base_name,
            platform=("Darwin", "arm64"),
            network=NetworkProfile.PRIVATE_DISCARD,
            separate_guest_agent=True,
            staged_locally=True,
        )



class TartAdmissionTests(AdmissionFixture):
    def assert_refused(self, receipt):
        with self.assertRaisesRegex(StageError, "native_preflight") as cm:
            validate_staged_base(self.state, self.expected, receipt)
        self.assertEqual(cm.exception.cleanup, "not_attempted")

    def test_bound_receipt_is_host_preflight_only_not_execution_or_cleanup(self):
        result = validate_staged_base(self.state, self.expected, self.receipt)
        self.assertIs(result.lease, self.lease)
        self.assertEqual(result.base_name, "aes-m1-base-pinned")
        self.assertEqual(result.cleanup, "not_attempted")
        with self.assertRaisesRegex(StageError, "native_tart_unavailable"):
            admit_real_tart()

    def test_missing_or_other_attempt_receipt_cannot_substitute(self):
        self.assert_refused(None)
        foreign_lease = FixtureState().allocate(self.lease.name)
        self.assert_refused(replace(self.receipt, lease=foreign_lease))
        self.state.release(self.lease)
        self.state.allocate(self.lease.name)
        self.assert_refused(self.receipt)

    def test_tart_release_path_and_image_have_to_match_verified_inputs(self):
        for mutations in (
            {"tart_version": "2.43.1"},
            {"tart_revision": "0" * 40},
            {"tart_path": Path("/synthetic/tart")},
            {"tart_digest": "sha256:" + "a" * 64},
            {"upstream_digest": "sha256:" + "b" * 64},
        ):
            with self.subTest(mutations=mutations):
                self.assert_refused(replace(self.receipt, **mutations))

    def test_network_and_guest_identity_are_explicit(self):
        for mutations in (
            {"network": None},
            {"network": NetworkProfile.DEFAULT_NAT},
            {"platform": ("Linux", "arm64")},
            {"separate_guest_agent": False},
        ):
            with self.subTest(mutations=mutations):
                self.assert_refused(replace(self.receipt, **mutations))

    def test_never_admits_default_or_other_state_or_base(self):
        for mutations in (
            {"workspace": Path("/synthetic/home/.tart")},
            {"workspace": self.expected.private_parent / "other"},
            {"directory_mode": 0o750},
            {"owner_uid": 502},
            {"base_name": "aes-m1-base-similar"},
            {"staged_locally": False},
            {"base_name": "ghcr.io/cirruslabs/macos-tahoe-xcode:latest"},
        ):
            with self.subTest(mutations=mutations):
                self.assert_refused(replace(self.receipt, **mutations))

    def test_default_tart_parent_is_refused_even_when_receipt_matches(self):
        default = Path("/synthetic/home/.tart")
        expected = replace(self.expected, private_parent=default)
        receipt = replace(self.receipt, workspace=default / self.lease.name)
        with self.assertRaisesRegex(StageError, "native_preflight"):
            validate_staged_base(self.state, expected, receipt)


class PreStagedEvidenceTests(AdmissionFixture):
    def setUp(self):
        super().setUp()
        from aes_m1.tart_admission import ObservedPreStagedBase

        self.archive = "sha256:" + "4" * 64
        self.observation = ObservedPreStagedBase(
            staged=self.receipt,
            allocation=self.lease,
            directory_identity=(10, 41),
            official_signature_verified=True,
            archive_digest=self.archive,
            operator_provenance_verified=True,
        )
        self.calls = []

    def inspect(self, workspace, tart_path):
        self.calls.append((workspace, tart_path))
        return self.observation

    def match(self):
        from aes_m1.tart_admission import inspect_pre_staged_base

        return inspect_pre_staged_base(self.state, self.expected, self.archive, self)

    def test_trusted_provider_observes_exact_reserved_workspace_and_launcher_once(self):
        result = self.match()
        self.assertEqual(self.calls, [(self.receipt.workspace, self.expected.tart_path)])
        self.assertIs(result.lease, self.lease)
        self.assertEqual(result.cleanup, "not_attempted")

    def test_reservation_and_self_asserted_receipt_do_not_prove_local_allocation(self):
        valid = self.observation
        for fields in (
            {"allocation": None},
            {"allocation": FixtureState().allocate(self.lease.name)},
            {"directory_identity": None},
            {"staged": replace(self.receipt, workspace=Path("/synthetic/unreserved"))},
        ):
            with self.subTest(fields=fields):
                self.observation = replace(valid, **fields)
                with self.assertRaisesRegex(StageError, "native_preflight"):
                    self.match()
        self.assertEqual(len(self.calls), 4)

    def test_signature_and_operator_archive_provenance_must_both_be_verified(self):
        valid = self.observation
        for fields in (
            {"official_signature_verified": False},
            {"archive_digest": self.expected.upstream_digest},
            {"operator_provenance_verified": False},
        ):
            with self.subTest(fields=fields):
                self.observation = replace(valid, **fields)
                with self.assertRaisesRegex(StageError, "native_preflight"):
                    self.match()

    def test_no_provider_unverified_archive_or_default_workspace_never_observes(self):
        from aes_m1.tart_admission import inspect_pre_staged_base

        for expected, archive, source in (
            (self.expected, self.archive, None),
            (self.expected, None, self),
            (replace(self.expected, private_parent=Path("/synthetic/.tart")), self.archive, self),
        ):
            with self.assertRaisesRegex(StageError, "native_preflight"):
                inspect_pre_staged_base(self.state, expected, archive, source)
        self.assertEqual(self.calls, [])
        with self.assertRaisesRegex(StageError, "native_tart_unavailable"):
            admit_real_tart()

    def test_missing_local_evidence_does_not_retry_or_select_another_workspace(self):
        self.observation = None
        with self.assertRaisesRegex(StageError, "native_preflight") as cm:
            self.match()
        self.assertEqual(cm.exception.cleanup, "not_attempted")
        self.assertEqual(self.calls, [(self.receipt.workspace, self.expected.tart_path)])
