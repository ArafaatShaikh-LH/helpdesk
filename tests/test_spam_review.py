"""Isolated boundary tests; no Frappe site, mailbox, model or outbound mail calls."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class SpamReviewTests(unittest.TestCase):
    def setUp(self):
        self.frappe = types.ModuleType("frappe")
        self.frappe.whitelist = lambda *a, **kw: lambda f: f
        self.frappe.session = types.SimpleNamespace(user="reviewer@example.invalid")
        self.frappe.get_roles = MagicMock(return_value=["Spam Reviewer"])
        self.frappe.PermissionError = PermissionError
        self.frappe.throw = MagicMock(side_effect=PermissionError("denied"))
        self.frappe.db = MagicMock()
        self.frappe.conf = {}
        self.frappe.get_doc = MagicMock()
        self.frappe.cache = MagicMock()
        self.frappe.local = types.SimpleNamespace(response={})
        utils = types.ModuleType("frappe.utils")
        utils.now_datetime = MagicMock(return_value="2026-12-03 12:00:00")
        manager = types.ModuleType("frappe.utils.file_manager")
        manager.save_file = MagicMock()
        self.modules = patch.dict(sys.modules, {"frappe": self.frappe, "frappe.utils": utils,
                                              "frappe.utils.file_manager": manager})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        spec = importlib.util.spec_from_file_location("spam_review_test_target", Path(__file__).resolve().parents[1] / "helpdesk/spam_review.py")
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_only_reviewers_and_administrators_are_allowed(self):
        for user, roles, expected in [("Guest", ["Spam Reviewer"], False), ("agent", ["Agent"], False),
                                     ("supplier", ["HD Customer"], False), ("reviewer", ["Spam Reviewer"], True),
                                     ("manager", ["Agent Manager"], True), ("admin", ["System Manager"], True),
                                     ("Administrator", [], True)]:
            self.frappe.get_roles.return_value = roles
            with self.subTest(user=user):
                self.assertEqual(self.module.allowed(user), expected)

    def test_every_data_endpoint_denies_before_reading_email(self):
        self.frappe.get_roles.return_value = ["Agent"]
        for endpoint, args in [(self.module.list_emails, {}), (self.module.email_details, {"name": "private"}),
                               (self.module.download_attachment, {"name": "private", "index": 0}),
                               (self.module.decide, {"name": "private", "action": "release"})]:
            with self.subTest(endpoint=endpoint.__name__), self.assertRaises(PermissionError):
                endpoint(**args)
        self.frappe.get_doc.assert_not_called()

    def test_disabled_collector_never_opens_a_mailbox(self):
        self.module.poll()
        self.frappe.get_doc.assert_not_called()
        self.frappe.cache.lock.assert_not_called()

    def test_email_date_and_body_survive_without_becoming_a_communication(self):
        parsed = self.module.parse_message(b"From: Supplier <supplier@example.invalid>\r\nSubject: Rates\r\nDate: Tue, 01 Dec 2026 10:30:00 +0200\r\nMessage-ID: <rates@example.invalid>\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nOriginal rates attached.")
        self.assertEqual(parsed["email_date"].isoformat(), "2026-12-01T08:30:00")
        self.assertEqual(parsed["preview_text"], "Original rates attached.")
        self.assertEqual(parsed["message_id"], "<rates@example.invalid>")
        self.frappe.get_doc.assert_not_called()

    def test_bad_charset_and_date_do_not_drop_the_original_email(self):
        parsed = self.module.parse_message(b"Date: not-a-date\r\nContent-Type: text/plain; charset=invalid-charset\r\n\r\nReview me")
        self.assertIsNone(parsed["email_date"])
        self.assertEqual(parsed["preview_text"], "Review me")

    def test_source_keys_keep_mailbox_uid_and_validity_independent(self):
        self.assertEqual(self.module.source_key("A", "1", 5), self.module.source_key("A", "1", 5))
        self.assertEqual(len({self.module.source_key("A", "1", 5), self.module.source_key("B", "1", 5),
                              self.module.source_key("A", "2", 5), self.module.source_key("A", "1", 6)}), 4)

    def test_discard_does_not_release_or_delete_the_original(self):
        doc = MagicMock(status="Under review", communication=None)
        self.frappe.get_doc.return_value = doc
        with patch.object(self.module, "raw_content") as raw:
            result = self.module.decide("one", "discard")
            raw.assert_not_called()
        self.assertEqual(result["status"], "Discarded")
        self.assertEqual(doc.reviewed_by, self.frappe.session.user)
        self.frappe.get_doc.assert_called_once_with("HD Spam Review", "one", for_update=True)
        self.frappe.db.commit.assert_called_once()

    def test_second_decision_keeps_the_first_result(self):
        self.frappe.get_doc.return_value = MagicMock(status="Released", communication="existing")
        with patch.object(self.module, "raw_content") as raw:
            result = self.module.decide("one", "release")
            raw.assert_not_called()
        self.assertEqual(result, {"status": "Released", "communication": "existing"})
        self.frappe.db.commit.assert_not_called()

    def test_release_preserves_existing_communication_and_does_not_reset_inbox_uid(self):
        doc = MagicMock(status="Under review", raw_email="/private/files/mail.eml", message_id="<existing>", source_digest="")
        doc.name = "one"
        self.frappe.get_doc.side_effect = [doc, MagicMock()]
        existing = types.SimpleNamespace(name="existing")
        mail = MagicMock()
        mail.is_exist_in_system.return_value = existing
        inbound = types.ModuleType("helpdesk.overrides.email_account")
        inbound.CustomInboundMail = MagicMock(return_value=mail)
        inbound.auto_generated_reason = MagicMock(return_value=None)
        with patch.dict(sys.modules, {"helpdesk.overrides.email_account": inbound}), patch.object(self.module, "raw_content", return_value=b"raw"):
            result = self.module.decide("one", "release")
        self.assertEqual(result, {"status": "Released", "communication": "existing"})
        mail.process.assert_not_called()
        doc.save.assert_called_once_with(ignore_permissions=True)

    def test_new_release_uses_normal_parser_and_persists_audit_with_communication(self):
        doc = MagicMock(status="Under review", raw_email="/private/files/mail.eml", message_id="<new>", source_digest="")
        doc.name = "one"
        account = MagicMock()
        self.frappe.get_doc.side_effect = [doc, account]
        mail = MagicMock()
        mail.is_exist_in_system.return_value = None
        mail.process.return_value = types.SimpleNamespace(name="new")
        inbound = types.ModuleType("helpdesk.overrides.email_account")
        inbound.CustomInboundMail = MagicMock(return_value=mail)
        inbound.auto_generated_reason = MagicMock(return_value=None)
        with patch.dict(sys.modules, {"helpdesk.overrides.email_account": inbound}), patch.object(self.module, "raw_content", return_value=b"raw"):
            result = self.module.decide("one", "release")
        inbound.CustomInboundMail.assert_called_once_with(b"raw", account, append_to="Communication")
        self.assertEqual(result, {"status": "Released", "communication": "new"})
        self.assertEqual(doc.reviewed_at, "2026-12-03 12:00:00")
        self.frappe.db.commit.assert_called_once()

    def test_capture_is_private_read_only_and_independent_of_inbox(self):
        account = MagicMock(enable_incoming=1, use_imap=1)
        server = account.get_incoming_server.return_value
        server.imap.select.return_value = ("OK", [])
        server.imap.status.return_value = ("OK", [b"Spam (UIDVALIDITY 10 UIDNEXT 2)"])
        server.parse_imap_response.side_effect = ["10", "2"]
        raw = b"Subject: Review me\r\n\r\nDo not process automatically"
        server.imap.uid.side_effect = [("OK", [b"1"]), ("OK", [b"1 (RFC822.SIZE 60)"]), ("OK", [(b"1 (BODY[])", raw)])]
        cursor = MagicMock(uid_validity="10", next_uid=1)
        record = MagicMock()
        self.frappe.db.exists.side_effect = [True, False]
        self.frappe.get_doc.side_effect = [account, cursor, record]
        with patch.object(self.module, "save_file", return_value=types.SimpleNamespace(file_url="/private/files/one.eml")) as save:
            self.module.collect("Contracts", "[Gmail]/Spam")
        self.assertEqual(self.frappe.get_doc.call_args_list[-1].args[0]["doctype"], "HD Spam Review")
        self.assertEqual(self.frappe.get_doc.call_args_list[-1].args[0]["status"], "Under review")
        self.assertEqual(save.call_args.kwargs, {"is_private": 1})
        server.imap.select.assert_called_once_with('"[Gmail]/Spam"', readonly=True)
        server.imap.uid.assert_any_call("fetch", "1", "(BODY.PEEK[])")
        self.assertEqual(cursor.next_uid, 2)
        server.logout.assert_called_once()

    def test_failed_capture_never_advances_past_the_failed_email(self):
        account = MagicMock(enable_incoming=1, use_imap=1)
        server = account.get_incoming_server.return_value
        server.imap.select.return_value = ("OK", [])
        server.imap.status.return_value = ("OK", [b"status"])
        server.parse_imap_response.side_effect = ["10", "2"]
        server.imap.uid.side_effect = [("OK", [b"1"]), ("OK", [b"1 (RFC822.SIZE 60)"]), ("NO", [])]
        cursor = MagicMock(uid_validity="10", next_uid=1)
        self.frappe.db.exists.side_effect = [True, False]
        self.frappe.get_doc.side_effect = [account, cursor]
        with self.assertRaisesRegex(RuntimeError, "capture failed"):
            self.module.collect("Contracts", "[Gmail]/Spam")
        self.assertEqual(cursor.next_uid, 1)
        cursor.save.assert_not_called()
        self.frappe.db.commit.assert_not_called()
        server.logout.assert_called_once()

    def test_caught_up_mailbox_never_searches_reverse_uid_range(self):
        account = MagicMock(enable_incoming=1, use_imap=1)
        server = account.get_incoming_server.return_value
        server.imap.select.return_value = ("OK", [])
        server.imap.status.return_value = ("OK", [b"status"])
        server.parse_imap_response.side_effect = ["10", "2"]
        self.frappe.db.exists.return_value = True
        self.frappe.get_doc.side_effect = [account, MagicMock(uid_validity="10", next_uid=2)]
        self.module.collect("Contracts", "[Gmail]/Spam")
        server.imap.uid.assert_not_called()
        server.logout.assert_called_once()

    def test_folder_identity_does_not_collide_on_reconfiguration(self):
        self.assertNotEqual(self.module.source_key("A", "1", 5, "Spam"), self.module.source_key("A", "1", 5, "Junk"))


if __name__ == "__main__":
    unittest.main()
