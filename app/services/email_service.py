from __future__ import annotations
import imaplib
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
from .settings_service import email_config, get_email_password

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")

SENT_FOLDER_NAMES = [
    "Sent", "Sent Items", "Sent Messages", "INBOX.Sent", "Gesendet", "Envoyés", "Posta inviata",
]
DRAFT_FOLDER_NAMES = ["Drafts", "Draft", "Entwürfe", "Brouillons", "Bozze", "INBOX.Drafts"]


def sync_email_account() -> EmailAccount | None:
    """Mirror the non-secret mailbox settings from the server configuration."""
    data = email_config()
    if not data:
        for stale in EmailAccount.query.filter_by(is_active=True).all():
            stale.is_active = False
            stale.last_test_status = "failed"
            stale.last_test_message = "Server mailbox configuration is incomplete."
        db.session.commit()
        return None
    account = EmailAccount.query.filter_by(email_address=data["email_address"]).first()
    if account is None:
        account = EmailAccount.query.first()
    if account is None:
        account = EmailAccount(email_address=data["email_address"])
        db.session.add(account)
    changed = any(
        getattr(account, field) != value
        for field, value in {
            "email_address": data["email_address"],
            "display_name": data["display_name"],
            "imap_host": data["imap_host"],
            "imap_port": data["imap_port"],
            "smtp_host": data["smtp_host"],
            "smtp_port": data["smtp_port"],
            "username": data["username"],
            "use_ssl": data["use_ssl"],
            "smtp_starttls": data["smtp_starttls"],
        }.items()
    )
    if changed:
        account.is_active = False
        account.last_test_status = None
        account.last_test_message = None
    account.email_address = data["email_address"]
    account.provider = data["provider"]
    account.display_name = data["display_name"]
    account.imap_host = data["imap_host"]
    account.imap_port = data["imap_port"]
    account.smtp_host = data["smtp_host"]
    account.smtp_port = data["smtp_port"]
    account.username = data["username"]
    account.use_ssl = data["use_ssl"]
    account.smtp_starttls = data["smtp_starttls"]
    account.auth_method = "server_config"
    db.session.commit()
    return account


def get_active_account() -> EmailAccount | None:
    return EmailAccount.query.filter_by(is_active=True).first()


def account_password(account: EmailAccount | None = None) -> str:
    return get_email_password()


def _sanitize(text: str) -> str:
    return re.sub(r"(password|passwd|pwd)\s*[=:]\s*\S+", r"\1=***", str(text), flags=re.I)[:300]


def _safe_email_error(exc: Exception) -> str:
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "Mailbox authentication failed. Check EMAIL_USERNAME and EMAIL_PASSWORD on the server."
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "The recipient was rejected by the mail server."
    if isinstance(exc, (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected)):
        return "Could not connect to the mail server. Check EMAIL_HOST and EMAIL_PORT."
    if isinstance(exc, imaplib.IMAP4.error):
        return "IMAP login failed. Check the server-side mailbox configuration."
    return "Mailbox operation failed. Check the server-side email configuration."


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
            "imap": {"ok": False, "message": "EMAIL_PASSWORD is not configured on the server."},
            "smtp": {"ok": False, "message": "EMAIL_PASSWORD is not configured on the server."},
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
        current_app.logger.warning("IMAP test failed: %s", _sanitize(exc))
        result["imap"] = {"ok": False, "message": _safe_email_error(exc)}
    except Exception as exc:
        current_app.logger.warning("IMAP test failed: %s", _sanitize(exc))
        result["imap"] = {"ok": False, "message": _safe_email_error(exc)}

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
        current_app.logger.warning("SMTP test failed: %s", _sanitize(exc))
        result["smtp"] = {"ok": False, "message": _safe_email_error(exc)}
    except Exception as exc:
        current_app.logger.warning("SMTP test failed: %s", _sanitize(exc))
        result["smtp"] = {"ok": False, "message": _safe_email_error(exc)}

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
        return {"ok": False, "message": "Business email is not connected. Configure and test it on the server first."}
    password = account_password(account)
    if not password:
        return {"ok": False, "message": "EMAIL_PASSWORD is not configured on the server."}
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
        return {"ok": False, "message": _safe_email_error(exc)}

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
        return {"ok": False, "message": "Business email is not connected on the server."}
    password = account_password(account)
    if not password:
        return {"ok": False, "message": "EMAIL_PASSWORD is not configured on the server."}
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
        current_app.logger.warning("Mailbox draft save failed: %s", _sanitize(exc))
        return {"ok": False, "message": "Could not save to the mailbox. The draft remains local."}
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
        return {"ok": False, "message": "Business email is not connected on the server.", "new": 0}
    password = account_password(account)
    if not password:
        return {"ok": False, "message": "EMAIL_PASSWORD is not configured on the server.", "new": 0}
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
                try:
                    from .email_generation import classify_reply
                    from .groq_client import is_configured as groq_configured

                    if groq_configured():
                        classified = classify_reply(subject, body[:5000])
                        record.classification = classified["category"][:40]
                        summary = classified.get("summary") or ""
                        action = classified.get("suggested_action") or ""
                        record.classification_summary = (
                            f"{summary} Next: {action}" if action else summary
                        )[:1000]
                except Exception as exc:
                    current_app.logger.warning(
                        "Reply classification failed: %s", type(exc).__name__
                    )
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
                try:
                    from .telegram_bot import notify_reply

                    notify_reply(record)
                except Exception:
                    current_app.logger.warning("Telegram reply notification failed")
        finally:
            try:
                client.logout()
            except Exception:
                pass
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning("IMAP reply sync failed: %s", _sanitize(exc))
        return {"ok": False, "message": _safe_email_error(exc), "new": created}
    return {
        "ok": True,
        "message": f"Scanned {scanned} message(s); imported {created} new repl{'y' if created == 1 else 'ies'}.",
        "new": created,
    }
