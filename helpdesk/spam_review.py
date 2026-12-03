"""Private Gmail Spam intake; Communications are created only on manual release."""
import hashlib
import time
from datetime import timezone
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime

import frappe
from frappe.utils import now_datetime
from frappe.utils.file_manager import save_file

REVIEW = "HD Spam Review"
MAILBOX = "HD Spam Mailbox"
ROLES = {"Spam Reviewer", "System Manager", "Agent Manager"}
MAX_BYTES = 35 * 1024 * 1024
BATCH = 20


def allowed(user=None):
    user = user or frappe.session.user
    return user != "Guest" and (user == "Administrator" or bool(ROLES.intersection(frappe.get_roles(user))))


def require_reviewer():
    if not allowed():
        frappe.throw("Spam review is restricted to authorised reviewers.", frappe.PermissionError)


def setup_role():
    if not frappe.db.exists("Role", "Spam Reviewer"):
        frappe.get_doc({"doctype": "Role", "role_name": "Spam Reviewer", "desk_access": 0}).insert(ignore_permissions=True)


def parse_message(raw):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    body = message.get_body(preferencelist=("plain", "html"))
    try:
        text = body.get_content() if body else ""
    except (LookupError, UnicodeError):
        text = (body.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
    if body and body.get_content_type() == "text/html":
        from frappe.utils import strip_html
        text = strip_html(text)
    received = None
    try:
        value = parsedate_to_datetime(str(message.get("Date", "")))
        if value.tzinfo:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        received = value
    except (TypeError, ValueError, OverflowError):
        pass
    return {
        "subject": str(message.get("Subject", "(No subject)"))[:500],
        "sender": str(message.get("From", ""))[:500],
        "message_id": str(message.get("Message-ID", "")).strip()[:998],
        "email_date": received,
        "preview_text": str(text)[:100000],
    }


def source_key(account, validity, uid, folder=""):
    return hashlib.sha256(f"{account}\0{folder}\0{validity}\0{uid}".encode()).hexdigest()


def poll():
    if not frappe.conf.get("hd_spam_review_enabled"):
        return
    accounts = frappe.conf.get("hd_spam_review_accounts") or {}
    if not isinstance(accounts, dict):
        raise ValueError("Spam review accounts must map Email Account names to IMAP folder names")
    for name in accounts:
        frappe.enqueue("helpdesk.spam_review.collect_one", account_name=name, queue="long", timeout=300,
                       job_id="hd-spam-intake:" + hashlib.sha256(name.encode()).hexdigest(), deduplicate=True)


def collect_one(account_name):
    if not frappe.conf.get("hd_spam_review_enabled"):
        return
    folder = (frappe.conf.get("hd_spam_review_accounts") or {}).get(account_name)
    if not folder:
        return
    try:
        with frappe.cache.lock("hd-spam-intake:" + hashlib.sha256(account_name.encode()).hexdigest(), timeout=300, blocking_timeout=1):
            collect(account_name, folder)
    except Exception:
        frappe.db.rollback()
        frappe.log_error(title="Spam review intake failed", message="Check mailbox configuration or connectivity. Intake checkpoint was not advanced for the failed message.")


def collect(account_name, folder):
    if not isinstance(folder, str) or not folder or any(c in folder for c in '\r\n"\\'):
        raise ValueError("Invalid Spam folder")
    account = frappe.get_doc("Email Account", account_name)
    if not account.enable_incoming or not account.use_imap:
        return
    if folder.casefold() in {"inbox", "[gmail]/all mail", "[googlemail]/all mail"}:
        raise ValueError("Configure the Spam folder, not INBOX or All Mail")
    server = account.get_incoming_server(in_receive=True)
    try:
        imap = server.imap
        imap.sock.settimeout(25)
        deadline = time.monotonic() + 120
        status, _ = imap.select('"' + folder + '"', readonly=True)
        if status != "OK":
            raise RuntimeError("Cannot select Spam folder")
        status, response = imap.status('"' + folder + '"', "(UIDVALIDITY UIDNEXT)")
        if status != "OK" or not response:
            raise RuntimeError("Cannot read Spam folder boundary")
        validity = str(server.parse_imap_response("UIDVALIDITY", response[0]))
        upper = int(server.parse_imap_response("UIDNEXT", response[0]))
        if not validity.isdigit() or int(validity) < 1 or upper < 1:
            raise RuntimeError("Invalid Spam folder boundary")
        name = hashlib.sha256(f"{account_name}\0{folder}".encode()).hexdigest()
        if not frappe.db.exists(MAILBOX, name):
            frappe.get_doc({"doctype": MAILBOX, "name": name, "email_account": account_name,
                            "folder": folder, "uid_validity": validity, "next_uid": 1}).insert(ignore_permissions=True)
        cursor = frappe.get_doc(MAILBOX, name, for_update=True)
        if cursor.uid_validity != validity:
            cursor.uid_validity, cursor.next_uid = validity, 1
        start = int(cursor.next_uid or 1)
        if start >= upper:
            return
        end = upper - 1
        status, response = imap.uid("search", None, f"UID {start}:{end}")
        if status != "OK" or not response:
            raise RuntimeError("Spam search failed")
        identifiers = sorted(int(value) for value in (response[0] or b"").split())
        if any(uid < start or uid > end for uid in identifiers):
            raise RuntimeError("Spam search returned an out-of-range UID")
        for uid in identifiers[:BATCH]:
            if time.monotonic() >= deadline:
                return
            key = source_key(account_name, validity, uid, folder)
            if not frappe.db.exists(REVIEW, key):
                status, data = imap.uid("fetch", str(uid), "(RFC822.SIZE)")
                if status != "OK":
                    raise RuntimeError("Cannot read message size")
                import re
                sizes = re.findall(rb"RFC822.SIZE (\d+)", b" ".join(p for p in data if isinstance(p, bytes)))
                if not sizes:
                    raise RuntimeError("Message disappeared before capture; retry without advancing")
                if int(sizes[0]) > MAX_BYTES:
                    record = frappe.get_doc({"doctype": REVIEW, "name": key, "email_account": account_name,
                                             "subject": "Oversized email — inspect in Gmail", "status": "Needs attention",
                                             "preview_text": "This message exceeds the 35 MB capture limit. Review the original in Gmail.",
                                             "imported_at": now_datetime()})
                    record.insert(ignore_permissions=True)
                else:
                    status, data = imap.uid("fetch", str(uid), "(BODY.PEEK[])")
                    raw = next((p[1] for p in data if isinstance(p, tuple)), None) if status == "OK" else None
                    if not raw or len(raw) > MAX_BYTES:
                        raise RuntimeError("Spam capture failed; retry without advancing")
                    record = frappe.get_doc({"doctype": REVIEW, "name": key, "email_account": account_name,
                                             **parse_message(raw), "source_digest": hashlib.sha256(raw).hexdigest(), "status": "Under review", "imported_at": now_datetime()})
                    record.insert(ignore_permissions=True)
                    file = save_file(key + ".eml", raw, REVIEW, record.name, is_private=1)
                    record.raw_email = file.file_url
                    record.save(ignore_permissions=True)
            cursor.next_uid = uid + 1
            cursor.save(ignore_permissions=True)
            frappe.db.commit()
        if len(identifiers) <= BATCH:
            cursor.next_uid = end + 1
            cursor.save(ignore_permissions=True)
            frappe.db.commit()
    finally:
        server.logout()


@frappe.whitelist()
def capabilities():
    return {"allowed": allowed()}


@frappe.whitelist()
def list_emails(status: str = "Under review", start: int = 0, search: str = "", mailbox: str = ""):
    require_reviewer()
    if status not in {"Under review", "Released", "Discarded", "Needs attention"}:
        raise ValueError("Invalid review status")
    filters = {"status": status}
    if mailbox:
        filters["email_account"] = mailbox
    search = search.strip()[:200]
    return frappe.get_list(REVIEW, filters=filters,
        or_filters={"subject": ["like", "%" + search + "%"], "sender": ["like", "%" + search + "%"]} if search else None,
        fields=["name", "subject", "sender", "email_account", "email_date", "imported_at", "status", "reviewed_by", "reviewed_at", "communication"],
        order_by="imported_at desc, name desc", limit_start=max(0, int(start)), limit_page_length=50)


@frappe.whitelist()
def email_details(name: str):
    require_reviewer()
    doc = frappe.get_doc(REVIEW, name)
    doc.check_permission("read")
    data = {field: doc.get(field) for field in ["name", "subject", "sender", "email_account", "email_date", "imported_at",
            "status", "preview_text", "raw_email", "reviewed_by", "reviewed_at", "communication"]}
    data["attachments"] = []
    if doc.raw_email:
        message = BytesParser(policy=policy.default).parsebytes(raw_content(doc))
        data["attachments"] = [{"index": index, "filename": str(part.get_filename() or "attachment"),
                                "size": len(part.get_payload(decode=True) or b"")}
                               for index, part in enumerate(message.iter_attachments())]
    return data


def raw_content(doc):
    file = frappe.get_doc("File", {"file_url": doc.raw_email, "attached_to_doctype": REVIEW, "attached_to_name": doc.name})
    raw = file.get_content()
    return raw.encode() if isinstance(raw, str) else raw


@frappe.whitelist(methods=["GET"])
def download_attachment(name: str, index: int):
    require_reviewer()
    doc = frappe.get_doc(REVIEW, name)
    doc.check_permission("read")
    if not doc.raw_email or index < 0:
        frappe.throw("Attachment not found.")
    message = BytesParser(policy=policy.default).parsebytes(raw_content(doc))
    parts = list(message.iter_attachments())
    if index >= len(parts):
        frappe.throw("Attachment not found.")
    part = parts[index]
    import re
    filename = re.sub(r'[\x00-\x1f\x7f/\\]', "_", str(part.get_filename() or "attachment"))[:180]
    frappe.local.response.update({"type": "download", "filename": filename,
        "filecontent": part.get_payload(decode=True) or b"", "content_type": "application/octet-stream",
        "display_content_as": "attachment"})


@frappe.whitelist(methods=["POST"])
def decide(name: str, action: str):
    require_reviewer()
    if action not in {"release", "discard"}:
        raise ValueError("Invalid review action")
    with frappe.cache.lock("hd-spam-release:" + name, timeout=120, blocking_timeout=5):
        doc = frappe.get_doc(REVIEW, name, for_update=True)
        doc.check_permission("read")
        if doc.status not in {"Under review", "Needs attention"}:
            return {"status": doc.status, "communication": doc.communication}
        if action == "release":
            if not doc.raw_email:
                frappe.throw("This email was not captured. Review the original in Gmail.")
            raw = raw_content(doc)
            lock = "hd-spam-message:" + hashlib.sha256((doc.message_id or doc.source_digest or doc.name).encode()).hexdigest()
            with frappe.cache.lock(lock, timeout=120, blocking_timeout=5):
                account = frappe.get_doc("Email Account", doc.email_account)
                from helpdesk.overrides.email_account import CustomInboundMail, auto_generated_reason
                if auto_generated_reason(BytesParser(policy=policy.default).parsebytes(raw)):
                    frappe.throw("This automated message is excluded from normal email intake. Review it in Gmail or discard it.")
                mail = CustomInboundMail(raw, account, append_to="Communication")
                prior = frappe.db.get_value(REVIEW, {"email_account": doc.email_account,
                    "source_digest": doc.source_digest, "status": "Released", "name": ["!=", doc.name],
                    "communication": ["is", "set"]}, "communication") if doc.source_digest else None
                if prior and frappe.db.exists("Communication", prior):
                    communication = frappe.get_doc("Communication", prior)
                else:
                    communication = mail.is_exist_in_system() or mail.process()
                if not communication:
                    frappe.throw("Email could not be released. No review decision was saved.")
                doc.communication = communication.name
                doc.status = "Released"
                doc.reviewed_by, doc.reviewed_at = frappe.session.user, now_datetime()
                doc.save(ignore_permissions=True)
                frappe.db.commit()
        else:
            doc.status = "Discarded"
            doc.reviewed_by, doc.reviewed_at = frappe.session.user, now_datetime()
            doc.save(ignore_permissions=True)
            frappe.db.commit()
        return {"status": doc.status, "communication": doc.communication}
