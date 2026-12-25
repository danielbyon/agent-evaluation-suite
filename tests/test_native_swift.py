from __future__ import annotations

import subprocess
import unittest

from aes_m1.native_swift import Control, FixtureState, Guest, StageError


BASE = "aes-m1-base-ready"
TRIAL = "aes-m1-trial-" + "1" * 32
IDENTITY = "Darwin\narm64\n501\n"
METADATA = "27.2.1\n26B8132\nXcode 27.2\n17A1\n27.2\nApple Swift version 6.3\n"


class FakeTart:
    """A simulator of the exact local subprocess surface, never a real VM."""

    def __init__(self):
        self.vms = {BASE}
        self.commands = []
        self.identity = IDENTITY
        self.build_result = ("compiled", 0)
        self.state = FixtureState()
        self.fail_clone = False
        self.collision_after_list = False
        self.replace_after_delete = False
        self.nonce_override = None
        self.fail_delete = False

    def invoke(self, args):
        self.commands.append(args)
        code = 0
        output = ""
        if args == ("list", "--source", "local", "--quiet"):
            output = "\n".join(sorted(self.vms)) + "\n"
        elif args == ("exec", TRIAL, "/bin/sh", "-c", args[-1]):
            output = self.identity if "/usr/bin/id -u" in args[-1] else METADATA
        elif len(args) == 9 and args[:4] == ("exec", TRIAL, "/bin/sh", "-c"):
            marker, code = self.build_result
            nonce = self.nonce_override or args[6]
            output = f"AES-M1 {nonce} {marker}\n"
        else:
            raise AssertionError(f"unexpected synthetic command: {args[:4]}")
        return subprocess.CompletedProcess(args, code, output, "")

    def allocate(self, base, name):
        self.commands.append(("clone", base, name))
        if self.collision_after_list:
            self.vms.add(name)
        if name in self.vms:
            raise StageError("provisioning", cleanup="unverified")
        if self.fail_clone:
            self.vms.add(name)  # An ambiguous entry, with no positive allocation receipt.
            raise StageError("provisioning", cleanup="unverified")
        lease = self.state.allocate(name)
        self.vms.add(name)
        return lease

    def start(self, lease):
        self.state.require(lease)
        self.commands.append(("start", lease.name))
        if lease.name not in self.vms:
            raise AssertionError("start required a local clone")

    def stop(self, lease):
        self.state.require(lease)
        self.commands.append(("stop", lease.name))

    def delete(self, lease):
        self.state.require(lease)
        self.commands.append(("delete", lease.name))
        if self.fail_delete:
            raise StageError("cleanup", cleanup="unverified")
        self.vms.remove(lease.name)
        self.state.release(lease)
        if self.replace_after_delete:
            self.vms.add(lease.name)


class GuestTests(unittest.TestCase):
    def setUp(self):
        self.tart = FakeTart()
        self.guest = Guest(self.tart, BASE, TRIAL)

    def test_success_requires_verified_guest_and_owned_cleanup(self):
        self.guest.start()
        receipt = self.guest.run(Control.SUCCESS)
        self.assertEqual(receipt.outcome, "compiled")
        self.assertEqual(receipt.reward, 1)
        self.assertEqual(receipt.identity["os"], "Darwin")
        self.assertEqual(receipt.identity["sdk"], "27.2")
        self.assertEqual(self.tart.vms, {BASE})
        self.assertIn(("delete", TRIAL), self.tart.commands)
        self.assertNotIn(("delete", BASE), self.tart.commands)

    def test_provisioning_failure_never_requests_an_implicit_clone(self):
        self.tart.vms.clear()
        with self.assertRaises(StageError) as cm:
            self.guest.start()
        self.assertEqual(cm.exception.stage, "provisioning")
        self.assertEqual(self.tart.commands, [("list", "--source", "local", "--quiet")])

    def test_wrong_platform_and_root_never_reach_build(self):
        for identity in ("Linux\narm64\n501\n", "Darwin\narm64\n0\n"):
            with self.subTest(identity=identity):
                self.setUp()
                self.tart.identity = identity
                with self.assertRaises(StageError) as cm:
                    self.guest.start()
                self.assertEqual(cm.exception.stage, "guest_identity")
                self.assertEqual(self.tart.vms, {BASE})
                self.assertFalse(any(len(command) == 9 for command in self.tart.commands))

    def test_ambiguous_partial_clone_is_never_deleted(self):
        self.tart.fail_clone = True
        with self.assertRaises(StageError) as cm:
            self.guest.start()
        self.assertEqual(cm.exception.stage, "provisioning")
        self.assertEqual(cm.exception.cleanup, "unverified")
        self.assertEqual(self.tart.vms, {BASE, TRIAL})
        self.assertNotIn(("stop", TRIAL), self.tart.commands)
        self.assertNotIn(("delete", TRIAL), self.tart.commands)

    def test_collision_after_initial_listing_is_never_deleted(self):
        self.tart.collision_after_list = True
        with self.assertRaises(StageError) as cm:
            self.guest.start()
        self.guest.close()
        self.assertEqual(cm.exception.cleanup, "unverified")
        self.assertEqual(self.tart.vms, {BASE, TRIAL})
        self.assertNotIn(("delete", TRIAL), self.tart.commands)

    def test_replacement_after_owned_delete_is_never_touched_by_second_cleanup(self):
        self.tart.replace_after_delete = True
        self.guest.start()
        with self.assertRaises(StageError) as cm:
            self.guest.run(Control.SUCCESS)
        self.guest.close()
        self.assertEqual(cm.exception.cleanup, "unverified")
        self.assertIn(TRIAL, self.tart.vms)
        self.assertEqual(self.tart.commands.count(("delete", TRIAL)), 1)

    def test_compiler_rejection_has_a_score_only_with_a_completed_receipt(self):
        self.tart.build_result = ("compiler_rejected", 0)
        self.guest.start()
        receipt = self.guest.run(Control.TYPE_ERROR)
        self.assertEqual(receipt.outcome, "compiler_rejected")
        self.assertEqual(receipt.reward, 0)

    def test_transport_error_does_not_become_compiler_rejection(self):
        self.tart.build_result = ("compiler_rejected", 1)
        self.guest.start()
        with self.assertRaises(StageError) as cm:
            self.guest.run(Control.TYPE_ERROR)
        self.assertEqual(cm.exception.stage, "transport")
        self.assertEqual(self.tart.vms, {BASE})

    def test_truncated_receipt_does_not_become_success(self):
        self.tart.build_result = ("", 0)
        self.guest.start()
        with self.assertRaises(StageError) as cm:
            self.guest.run(Control.SUCCESS)
        self.assertEqual(cm.exception.stage, "receipt")
        self.assertEqual(self.tart.vms, {BASE})

    def test_no_score_when_cleanup_is_unverified(self):
        self.guest.start()
        self.tart.fail_delete = True
        with self.assertRaises(StageError) as cm:
            self.guest.run(Control.SUCCESS)
        self.assertEqual(cm.exception.stage, "cleanup")
        self.assertIn(TRIAL, self.tart.vms)

    def test_existing_trial_name_is_never_deleted(self):
        self.tart.vms.add(TRIAL)
        with self.assertRaises(StageError) as cm:
            self.guest.start()
        self.assertEqual(cm.exception.stage, "provisioning")
        self.assertEqual(self.tart.vms, {BASE, TRIAL})
        self.assertNotIn(("delete", TRIAL), self.tart.commands)

    def test_controlled_setup_failure_does_not_become_transport(self):
        self.guest.start()
        self.tart.build_result = ("setup_missing", 0)
        with self.assertRaises(StageError) as cm:
            self.guest.run(Control.SUCCESS)
        self.assertEqual(cm.exception.stage, "provisioning")

    def test_receipt_and_cleanup_outcomes_survive_simultaneous_failures(self):
        self.guest.start()
        self.tart.build_result = ("setup_missing", 0)
        self.tart.fail_delete = True
        with self.assertRaises(StageError) as cm:
            self.guest.run(Control.SUCCESS)
        self.assertEqual(cm.exception.stage, "provisioning")
        self.assertEqual(cm.exception.cleanup, "unverified")

    def test_valid_fixture_outcome_retained_when_cleanup_unverified(self):
        self.guest.start()
        self.tart.fail_delete = True
        with self.assertRaises(StageError) as cm:
            self.guest.run(Control.SUCCESS)
        self.assertEqual(cm.exception.outcome, "compiled")
        self.assertEqual(cm.exception.cleanup, "unverified")

    def test_reap_interruption_survives_post_launch_cleanup_failure(self):
        from aes_m1.native_swift import _IDENTITY, _TART_REAP_CLEANUP_ATTRIBUTE

        self.tart.fail_delete = True
        capture_failure = OSError("synthetic capture failure")
        interruption = KeyboardInterrupt("synthetic reap interruption")
        setattr(interruption, _TART_REAP_CLEANUP_ATTRIBUTE, "unverified")
        original_invoke = self.tart.invoke

        def interrupt_identity(args):
            if args == ("exec", TRIAL, "/bin/sh", "-c", _IDENTITY):
                try:
                    raise capture_failure
                except OSError:
                    raise interruption
            return original_invoke(args)

        self.tart.invoke = interrupt_identity
        with self.assertRaises(KeyboardInterrupt) as caught:
            self.guest.start()

        self.assertIs(caught.exception, interruption)
        self.assertEqual(interruption.stage, "guest_identity")
        self.assertEqual(interruption.cleanup, "unverified")
        self.assertIs(interruption.__context__, capture_failure)
        self.assertTrue(any("Guest teardown also raised StageError at cleanup" in note
                            for note in interruption.__notes__))
        self.assertIn(("stop", TRIAL), self.tart.commands)
        self.assertIn(("delete", TRIAL), self.tart.commands)
        self.assertIn(TRIAL, self.tart.vms)
        self.assertIsNone(self.guest._lease)

    def test_run_reap_interruption_survives_cleanup_failure(self):
        from aes_m1.native_swift import _TART_REAP_CLEANUP_ATTRIBUTE

        self.guest.start()
        self.tart.fail_delete = True
        capture_failure = OSError("synthetic capture failure")
        interruption = KeyboardInterrupt("synthetic reap interruption")
        setattr(interruption, _TART_REAP_CLEANUP_ATTRIBUTE, "unverified")
        original_invoke = self.tart.invoke

        def interrupt_build(args):
            if len(args) == 9 and args[:4] == ("exec", TRIAL, "/bin/sh", "-c"):
                try:
                    raise capture_failure
                except OSError:
                    raise interruption
            return original_invoke(args)

        self.tart.invoke = interrupt_build
        with self.assertRaises(KeyboardInterrupt) as caught:
            self.guest.run(Control.SUCCESS)

        self.assertIs(caught.exception, interruption)
        self.assertEqual(interruption.stage, "transport")
        self.assertEqual(interruption.cleanup, "unverified")
        self.assertIs(interruption.__context__, capture_failure)
        self.assertTrue(any("Guest teardown also raised StageError at cleanup" in note
                            for note in interruption.__notes__))
        self.assertIn(("stop", TRIAL), self.tart.commands)
        self.assertIn(("delete", TRIAL), self.tart.commands)
        self.assertIn(TRIAL, self.tart.vms)
        self.assertIsNone(self.guest._lease)

    def test_run_unmarked_interruption_keeps_existing_cleanup_failure_behavior(self):
        self.guest.start()
        self.tart.fail_delete = True
        interruption = KeyboardInterrupt("synthetic unrelated interruption")
        original_invoke = self.tart.invoke

        def interrupt_build(args):
            if len(args) == 9 and args[:4] == ("exec", TRIAL, "/bin/sh", "-c"):
                raise interruption
            return original_invoke(args)

        self.tart.invoke = interrupt_build
        with self.assertRaises(StageError) as caught:
            self.guest.run(Control.SUCCESS)

        self.assertEqual(caught.exception.stage, "cleanup")
        self.assertEqual(caught.exception.cleanup, "unverified")
        self.assertFalse(hasattr(interruption, "cleanup"))
        self.assertIn(TRIAL, self.tart.vms)


    def test_guest_stage_needs_exact_attempt_nonce(self):
        self.tart.nonce_override = "wrong-nonce"
        self.tart.build_result = ("setup_missing", 0)
        self.guest.start()
        with self.assertRaises(StageError) as cm:
            self.guest.run(Control.SUCCESS)
        self.assertEqual(cm.exception.stage, "receipt")
        self.assertEqual(self.tart.vms, {BASE})

    def test_unverified_delete_is_not_retried_by_later_framework_cleanup(self):
        self.guest.start()
        self.tart.fail_delete = True
        with self.assertRaises(StageError):
            self.guest.run(Control.SUCCESS)
        self.tart.fail_delete = False
        self.guest.close()
        self.assertIn(TRIAL, self.tart.vms)
        self.assertEqual(self.tart.commands.count(("delete", TRIAL)), 1)
