import imaplib
import os
import re
import smtplib
import ssl
import time
from datetime import datetime, timedelta
from email import message_from_bytes
from email.header import decode_header, make_header
from email.message import EmailMessage as PyEmailMessage
from email.utils import formatdate, make_msgid, parseaddr

from flask import current_app

from ..extensions import db
from ..models import (
    Activity, Company, Contact, EmailAccount, EmailDraft, EmailMessage, FollowUp, Lead,
)
from ..utils import clean_text, normalize_domain, utcnow
from .crypto import decrypt_value, encrypt_value

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")

PROVIDER_PRESETS = {
    "namecheap": {
        "label": "Namecheap Private Email",
        "imap_host": "mail.privateemail.com", "imap_port": 993,
        "smtp_host": "smtp.privateemail.com", "smtp_port": 465,
        "auth_method": "app_password",
    },
    "cpanel": {
        "label": "cPanel / hosting mailbox",
        "imap_host": "mail.yourdomain.com", "imap_port": 993,
        "smtp_host": "mail.yourdomain.com", "smtp_port": 465,
        "auth_method": "mailbox_password",
    },
    "google": {
        "label": "Google Workspace / Gmail",
        "imap_host": "imap.gmail.com", "imap_port": 993,
        "smtp_host": "smtp.gmail.com", "smtp_port": 587,
        "auth_method": "app_password",
    },
    "microsoft365": {
        "label": "Microsoft 365 / Outlook",
        "imap_host": "outlook.office365.com", "imap_port": 993,
        "smtp_host": "smtp.office365.com", "smtp_port": 587,
        "auth_method": "app_password",
    },
    "zoho": {
        "label": "Zoho Mail",
        "imap_host": "imap.zoho.com", "imap_port": 993,
        "smtp_host": "smtp.zoho.com", "smtp_port": 465,
        "auth_method": "app_password",
    },
    "custom": {
        "label": "Other IMAP/SMTP provider",
        "imap_host": "", "imap_port": 993,
        "smtp_host": "", "smtp_port": 587,
        "auth_method": "mailbox_password",
    },
}

SENT_FOLDER_NAMES = [
    "Sent", "Sent Items", "Sent Messages", "INBOX.Sent", "Gesendet", "Envoyés", "Posta inviata",
]
DRAFT_FOLDER_NAMES = ["Drafts", "Draft", "Entwürfe", "Brouillons", "Bozze", "INBOX.Drafts"]


def get_active_account() -> EmailAccount | None:
    return EmailAccount.query.filter_by(is_active=True).first()


def seed_from_env():
    """Create the first mailbox from EMAIL_* variables. The password is encrypted."""
    address = (os.getenv("EMAIL_ADDRESS") or "").strip()
    password = os.getenv("EMAIL_PASSWORD") or ""
    imap_host = (os.getenv("EMAIL_IMAP_HOST") or "").strip()
    smtp_host = (os.getenv("EMAIL_SMTP_HOST") or "").strip()
    if not (address and password and imap_host and smtp_host):
        return None
    if EmailAccount.query.first():
        return None
    return upsert_account({
        "provider": os.getenv("EMAIL_PROVIDER", "custom"),
        "email_address": address,
        "display_name": os.getenv("EMAIL_DISPLAY_NAME", "Nirmal Precision"),
        "imap_host": imap_host,
        "imap_port": os.getenv("EMAIL_IMAP_PORT", "993"),
        "smtp_host": smtp_host,
        "smtp_port": os.getenv("EMAIL_SMTP_PORT", "587"),
        "username": os.getenv("EMAIL_USERNAME", address),
        "auth_method": os.getenv("EMAIL_AUTH_METHOD", "app_password"),
        "use_ssl": True,
        "smtp_starttls": True,
    }, password)[0]


def account_password(account: EmailAccount) -> str:
    return decrypt_value(account.password_encrypted or "")


def _sanitize(text: str) -> str:
    return re.sub(r"(password|passwd|pwd)\s*[=:]\s*\S+", r"\1=***", str(text), flags=re.I)[:300]


def upsert_account(data: dict, password: str | None = None):
    email_address = (data.get("email_address") or "").strip().lower()
    if not EMAIL_RE.match(email_address):
        return None, "Enter a valid email address."
    try:
        imap_port = int(data.get("imap_port") or 993)
        smtp_port = int(data.get("smtp_port") or 587)
    except (TypeError, ValueError):
        return None, "Mail server ports must be numbers."
    if not (1 <= imap_port <= 65535 and 1 <= smtp_port <= 65535):
        return None, "Mail server ports must be between 1 and 65535."
    account = EmailAccount.query.filter_by(email_address=email_address).first()
    if not account:
        account = EmailAccount(email_address=email_address)
        db.session.add(account)
    account.provider = (data.get("provider") or "custom")[:60]
    account.display_name = clean_text(data.get("display_name") or "Nirmal Precision", 120)
    account.imap_host = (data.get("imap_host") or "").strip()[:255]
    account.imap_port = imap_port
    account.smtp_host = (data.get("smtp_host") or "").strip()[:255]
    account.smtp_port = smtp_port
    account.username = (data.get("username") or email_address).strip()[:255]
    account.use_ssl = bool(data.get("use_ssl", True))
    account.smtp_starttls = bool(data.get("smtp_starttls", True))
    account.auth_method = (data.get("auth_method") or "app_password")[:40]
    if password:
        account.password_encrypted = encrypt_value(password)
    account.is_active = False
    if not account.imap_host or not account.smtp_host:
        return account, "Incoming and outgoing mail servers are required."
    db.session.commit()
    return account, "Email account saved. Run the connection test to enable sending."


def _imap_connect(account: EmailAccount, password: str, timeout: int = 20):
    if account.use_ssl:
        client = imaplib.IMAP4_SSL(account.imap_host, account.imap_port, timeout=timeout)
    else:
        client = imaplib.IMAP4(account.imap_host, account.imap_port, timeout=timeout)
    client.login(account.username or account.email_address, password)
    return client


def _smtp_connect(account: EmailAccount, password: str, timeout: int = 25):
    context = ssl.create_default_context()
    if account.smtp_port == 465:
        client = smtplib.SMTP_SSL(account.smtp_host, account.smtp_port, timeout=timeout, context=context)
    else:
        client = smtplib.SMTP(account.smtp_host, account.smtp_port, timeout=timeout)
        client.ehlo()
        if account.smtp_starttls:
            client.starttls(context=context)
            client.ehlo()
    client.login(account.username or account.email_address, password)
    return client


def test_account(account: EmailAccount) -> dict:
    password = account_password(account)
    if not password:
        return {
            "ok": False,
            "imap": {"ok": False, "message": "No password stored."},
            "smtp": {"ok": False, "message": "No password stored."},
        }
    result = {"imap": {"ok": False, "message": ""}, "smtp": {"ok": False, "message": ""}}
    try:
        client = _imap_connect(account, password)
        try:
            status, data = client.select("INBOX", readonly=True)
            count = data[0].decode() if status == "OK" and data and data[0] else "0"
            result["imap"] = {"ok": True, "message": f"IMAP login OK. INBOX contains {count} message(s)."}
        finally:
            try:
                client.logout()
            except Exception:
                pass
    except imaplib.IMAP4.error as exc:
        result["imap"] = {
            "ok": False,
            "message": f"IMAP login failed: {_sanitize(exc)}. Check host, port, SSL and app password.",
        }
    except Exception as exc:
        result["imap"] = {"ok": False, "message": f"IMAP connection failed: {_sanitize(exc)}"}

    try:
        client = _smtp_connect(account, password)
        try:
            code, _ = client.noop()
            result["smtp"] = {
                "ok": code == 250,
                "message": "SMTP login OK. Sending is available." if code == 250 else f"SMTP NOOP returned {code}.",
            }
        finally:
            try:
                client.quit()
            except Exception:
                pass
    except smtplib.SMTPAuthenticationError as exc:
        result["smtp"] = {
            "ok": False,
            "message": f"SMTP authentication failed: {_sanitize(exc)}. Use an app password where required.",
        }
    except Exception as exc:
        result["smtp"] = {"ok": False, "message": f"SMTP connection failed: {_sanitize(exc)}"}

    result["ok"] = result["imap"]["ok"] and result["smtp"]["ok"]
    account.last_tested_at = utcnow()
    account.last_test_status = "ok" if result["ok"] else "failed"
    account.last_test_message = (result["imap"]["message"] + " | " + result["smtp"]["message"])[:600]
    account.is_active = bool(result["ok"])
    db.session.commit()
    return result


def build_message(account: EmailAccount, to_email: str, subject: str, body: str) -> PyEmailMessage:
    if not EMAIL_RE.match((to_email or "").strip()):
        raise ValueError("Recipient email address is not valid.")
    if any(ch in (subject or "") for ch in "\r\n") or any(ch in (to_email or "") for ch in "\r\n"):
        raise ValueError("Invalid characters in email headers.")
    sender_name = account.display_name or "Nirmal Precision"
    message = PyEmailMessage()
    message["From"] = f"{sender_name} <{account.email_address}>"
    message["To"] = to_email.strip()
    message["Subject"] = subject.strip()
    message["Date"] = formatdate(localtime=True)
    domain = normalize_domain(account.email_address.split("@")[-1]) or "nirmalprecision.com"
    message["Message-ID"] = make_msgid(domain=domain)
    message.set_content(body)
    return message


def send_draft(draft: EmailDraft, confirmed: bool = False) -> dict:
    if not confirmed:
        raise PermissionError("Sending requires explicit confirmation.")
    account = get_active_account()
    if not account:
        return {"ok": False, "message": "No active business email account. Configure and test it in Settings."}
    password = account_password(account)
    if not password:
        return {"ok": False, "message": "The stored email password could not be read. Re-enter it in Settings."}
    if not draft.to_email or not draft.subject or not draft.body:
        return {"ok": False, "message": "Recipient, subject and body are all required before sending."}
    try:
        message = build_message(account, draft.to_email, draft.subject, draft.body)
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}
    try:
        client = _smtp_connect(account, password)
        try:
            client.send_message(message)
        finally:
            try:
                client.quit()
            except Exception:
                pass
    except Exception as exc:
        current_app.logger.warning("Email send failed: %s", _sanitize(exc))
        return {"ok": False, "message": f"Sending failed: {_sanitize(exc)}"}

    draft.status = "sent"
    draft.sent_at = utcnow()
    draft.provider = account.provider
    draft.provider_message_id = message["Message-ID"]
    db.session.add(EmailMessage(
        company_id=draft.company_id,
        lead_id=draft.lead_id,
        direction="out",
        provider=account.provider,
        message_id=message["Message-ID"],
        from_addr=account.email_address,
        to_addr=draft.to_email,
        subject=draft.subject,
        body=draft.body,
        received_at=utcnow(),
    ))
    lead = db.session.get(Lead, draft.lead_id) if draft.lead_id else None
    if not lead and draft.company_id:
        lead = Lead.query.filter_by(company_id=draft.company_id).first()
    if lead:
        if lead.status in ("new", "researched", "contact_identified", "draft_ready"):
            lead.status = "contacted"
        lead.last_contact_date = utcnow()
        lead.next_follow_up_date = (datetime.utcnow() + timedelta(days=7)).date()
        lead.last_activity_at = utcnow()
        db.session.add(FollowUp(
            lead_id=lead.id,
            company_id=draft.company_id,
            due_date=lead.next_follow_up_date,
            note=f"Follow up after email: {draft.subject}",
        ))
    db.session.add(Activity(
        company_id=draft.company_id,
        lead_id=lead.id if lead else None,
        kind="email_sent",
        description=f"Email sent to {draft.to_email}: {draft.subject}",
        meta={"draft_id": draft.id, "message_id": message["Message-ID"]},
    ))
    db.session.commit()
    return {"ok": True, "message": "Email sent through the connected mailbox.", "message_id": message["Message-ID"]}


def _find_folder(client, candidates: list[str]) -> str | None:
    try:
        status, folders = client.list()
    except Exception:
        return None
    if status != "OK" or not folders:
        return None
    available = []
    for raw in folders:
        text = raw.decode(errors="ignore") if isinstance(raw, bytes) else str(raw)
        match = re.search(r'"([^"]*)"\s*$', text)
        name = match.group(1) if match else text.split()[-1].strip('"')
        available.append(name)
    lower = {name.lower(): name for name in available}
    for candidate in candidates:
        if candidate.lower() in lower:
            return lower[candidate.lower()]
    for name in available:
        if any(candidate.lower() in name.lower() for candidate in candidates):
            return name
    return None


def save_draft_to_mailbox(draft: EmailDraft) -> dict:
    account = get_active_account()
    if not account:
        return {"ok": False, "message": "No active business email account configured."}
    password = account_password(account)
    if not password:
        return {"ok": False, "message": "Stored email password unavailable."}
    try:
        message = build_message(account, draft.to_email or "", draft.subject or "(no subject)", draft.body or "")
        client = _imap_connect(account, password)
        try:
            folder = _find_folder(client, DRAFT_FOLDER_NAMES)
            if not folder:
                return {"ok": False, "message": "No Drafts folder was found in the mailbox. The draft remains saved locally."}
            status, _ = client.append(
                folder, r"(\Draft)", imaplib.Time2Internaldate(time.time()), message.as_bytes()
            )
            if status != "OK":
                return {"ok": False, "message": f"Mailbox refused the draft append ({status}). Draft remains local."}
        finally:
            try:
                client.logout()
            except Exception:
                pass
    except Exception as exc:
        return {"ok": False, "message": f"Could not save to mailbox: {_sanitize(exc)}. Draft remains local."}
    draft.mailbox_saved = True
    draft.mailbox_note = "Saved to the mailbox Drafts folder."
    db.session.commit()
    return {"ok": True, "message": "Draft also saved to the mailbox Drafts folder."}


def _decode_header(value) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return str(value)


def _message_body(message) -> str:
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() == "text/plain" and not part.get_filename():
                try:
                    return part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                except Exception:
                    continue
        for part in message.walk():
            if part.get_content_type() == "text/html" and not part.get_filename():
                try:
                    return part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                except Exception:
                    continue
        return ""
    try:
        return message.get_payload(decode=True).decode(
            message.get_content_charset() or "utf-8", errors="replace"
        )
    except Exception:
        return ""


def fetch_replies(days: int = 14) -> dict:
    account = get_active_account()
    if not account:
        return {"ok": False, "message": "No active business email account configured.", "new": 0}
    password = account_password(account)
    if not password:
        return {"ok": False, "message": "Stored email password unavailable.", "new": 0}
    since = (datetime.utcnow() - timedelta(days=days)).strftime("%d-%b-%Y")
    created = 0
    scanned = 0
    try:
        client = _imap_connect(account, password)
        try:
            client.select("INBOX", readonly=True)
            status, data = client.uid("search", None, f'(SINCE "{since}")')
            if status != "OK" or not data or not data[0]:
                return {"ok": True, "message": "No messages found in the mailbox for this period.", "new": 0}
            uids = data[0].split()[-40:]
            for uid in reversed(uids):
                uid_str = uid.decode() if isinstance(uid, bytes) else str(uid)
                if EmailMessage.query.filter_by(provider="imap", provider_uid=uid_str).first():
                    continue
                status, payload = client.uid("fetch", uid, "(BODY.PEEK[])")
                if status != "OK" or not payload or not isinstance(payload[0], tuple):
                    continue
                message = message_from_bytes(payload[0][1])
                scanned += 1
                from_addr = parseaddr(message.get("From", ""))[1].lower()
                if not from_addr or from_addr == account.email_address.lower():
                    continue
                subject = _decode_header(message.get("Subject"))
                body = _message_body(message)
                sender_domain = normalize_domain(from_addr.split("@")[-1])
                company = (
                    Company.query.filter_by(normalized_domain=sender_domain).first()
                    if sender_domain else None
                )
                if not company:
                    contact = Contact.query.filter(Contact.email == from_addr).first()
                    company = contact.company if contact else None
                record = EmailMessage(
                    company_id=company.id if company else None,
                    direction="in",
                    provider="imap",
                    provider_uid=uid_str,
                    message_id=(message.get("Message-ID") or "")[:255],
                    from_addr=from_addr[:255],
                    to_addr=account.email_address,
                    subject=subject[:300],
                    body=body[:20000],
                    snippet=clean_text(body, 400),
                    received_at=utcnow(),
                )
                db.session.add(record)
                if company:
                    lead = Lead.query.filter_by(company_id=company.id).first()
                    if lead:
                        if lead.status in ("new", "researched", "contact_identified", "draft_ready", "contacted"):
                            lead.status = "replied"
                        lead.last_contact_date = utcnow()
                        lead.last_activity_at = utcnow()
                        record.lead_id = lead.id
                        db.session.add(FollowUp(
                            lead_id=lead.id,
                            company_id=company.id,
                            due_date=(datetime.utcnow() + timedelta(days=2)).date(),
                            note=f"Reply received: {subject}",
                        ))
                    db.session.add(Activity(
                        company_id=company.id,
                        lead_id=lead.id if lead else None,
                        kind="email_reply",
                        description=f"Reply received from {from_addr}: {subject}",
                        meta={"uid": uid_str},
                    ))
                db.session.commit()
                created += 1
        finally:
            try:
                client.logout()
            except Exception:
                pass
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning("IMAP reply sync failed: %s", _sanitize(exc))
        return {"ok": False, "message": f"Reply sync failed: {_sanitize(exc)}", "new": created}
    return {
        "ok": True,
        "message": f"Scanned {scanned} message(s); imported {created} new repl{'y' if created == 1 else 'ies'}.",
        "new": created,
    }
