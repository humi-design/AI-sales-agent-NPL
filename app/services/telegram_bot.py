from __future__ import annotations
import hmac
import logging
import os
import re
import secrets
import threading
import time

import requests
from flask import current_app

from ..extensions import db
from ..models import Company, EmailDraft, FollowUp, Lead, SearchJob, SearchResult, TelegramUser
from ..utils import clean_text, utcnow
from .settings_service import allowed_telegram_ids, get_telegram_token

API_ROOT = "https://api.telegram.org/bot{token}/{method}"
_POLL_THREAD = None
_STOP = threading.Event()
_CONFIRM_NONCES: dict[int, tuple[str, float]] = {}
NONCE_TTL = 900
_MODULE_LOGGER = logging.getLogger("nirmal.telegram")


def _log():
    """Return the Flask logger when an app context exists, else a module logger."""
    try:
        return current_app.logger
    except RuntimeError:
        return _MODULE_LOGGER


def _safe_error(text: str) -> str:
    """Strip URLs from provider messages before logging or showing them."""
    return re.sub(r"https?://\S+", "[url redacted]", text or "")[:200]


def _token() -> str:
    return get_telegram_token()


def public_url() -> str:
    return (os.getenv("APP_BASE_URL") or "").rstrip("/")


def _api(method: str, payload: dict | None = None, timeout: int = 30) -> dict:
    token = _token()
    if not token:
        return {"ok": False, "description": "Telegram bot token is not configured."}
    try:
        response = requests.post(
            API_ROOT.format(token=token, method=method), json=payload or {}, timeout=timeout
        )
        data = response.json()
        if not data.get("ok"):
            _log().warning("Telegram %s error: %s", method, data.get("description"))
        return data
    except Exception as exc:
        _log().warning("Telegram %s request failed: %s", method, type(exc).__name__)
        return {"ok": False, "description": f"Request failed: {type(exc).__name__}"}


def webhook_status() -> dict:
    """Return webhook state without exposing the URL, which can contain a secret path."""
    if not _token():
        return {"ok": False, "configured": False, "pending_update_count": 0,
                "message": "Telegram bot token is not configured."}
    info = _api("getWebhookInfo", {})
    if not info.get("ok"):
        return {"ok": False, "configured": False, "pending_update_count": 0,
                "message": "Telegram webhook status could not be read."}
    result = info.get("result") or {}
    configured = bool((result.get("url") or "").strip())
    return {
        "ok": True,
        "configured": configured,
        "pending_update_count": result.get("pending_update_count") or 0,
        "last_error": _safe_error(result.get("last_error_message")),
        "message": (
            "A webhook is configured; polling cannot receive updates while it is active."
            if configured else "No webhook configured; the bot receives updates by polling."
        ),
    }


def _ensure_polling_mode(app) -> None:
    """This application uses polling, so a leftover webhook must be removed.

    Telegram refuses getUpdates while a webhook is set, which silently stops all
    incoming messages. The webhook URL is never logged because it may contain a secret.
    """
    info = _api("getWebhookInfo", {})
    if not info.get("ok"):
        app.logger.warning("Telegram getWebhookInfo failed: %s", info.get("description"))
        return
    result = info.get("result") or {}
    if (result.get("url") or "").strip():
        if not app.config.get("TELEGRAM_AUTO_DELETE_WEBHOOK", True):
            app.logger.warning(
                "A Telegram webhook is configured and blocks polling. Remove it, or "
                "unset TELEGRAM_AUTO_DELETE_WEBHOOK=0, to let polling receive updates."
            )
            return
        deleted = _api("deleteWebhook", {"drop_pending_updates": False})
        if deleted.get("ok"):
            app.logger.warning("Removed a stale Telegram webhook so polling can receive updates.")
        else:
            app.logger.error("Could not remove the Telegram webhook: %s", deleted.get("description"))
    pending = result.get("pending_update_count") or 0
    if pending:
        app.logger.info("Telegram reports %s pending update(s) for polling.", pending)
    if result.get("last_error_message"):
        app.logger.warning("Telegram webhook last error: %s", _safe_error(result["last_error_message"]))


def send_message(chat_id, text: str, keyboard: dict | None = None) -> dict:
    payload = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}
    if keyboard:
        payload["reply_markup"] = keyboard
    return _api("sendMessage", payload)


def edit_message(chat_id, message_id, text: str, keyboard: dict | None = None) -> dict:
    payload = {
        "chat_id": chat_id, "message_id": message_id, "text": text[:4000],
        "disable_web_page_preview": True,
    }
    if keyboard:
        payload["reply_markup"] = keyboard
    return _api("editMessageText", payload)


def answer_callback(callback_id: str, text: str = "") -> dict:
    return _api("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:200]})


def _kb(rows: list[list[dict]]) -> dict:
    return {"inline_keyboard": rows}


def _url_button(label: str, path: str) -> dict | None:
    base = public_url()
    if not base:
        return None
    return {"text": label, "url": f"{base}{path}"}


def notify_all(text: str, keyboard: dict | None = None) -> int:
    if not _token():
        return 0
    sent = 0
    for telegram_id in allowed_telegram_ids():
        result = send_message(telegram_id, text, keyboard)
        if result.get("ok"):
            sent += 1
        else:
            current_app.logger.warning(
                "Telegram message to %s failed: %s (the user must start the bot first)",
                telegram_id, result.get("description"),
            )
    return sent


def _authorized(telegram_id: str) -> bool:
    return bool(telegram_id) and telegram_id in allowed_telegram_ids()


def _register_user(user: dict, authorized: bool):
    telegram_id = str(user.get("id"))
    row = TelegramUser.query.filter_by(telegram_id=telegram_id).first()
    if not row:
        row = TelegramUser(telegram_id=telegram_id, is_authorized=authorized)
        db.session.add(row)
    row.username = (user.get("username") or "")[:120]
    row.first_name = (user.get("first_name") or "")[:120]
    row.is_authorized = authorized
    row.last_seen_at = utcnow()
    db.session.commit()


def _company_line(index: int, company: Company) -> str:
    return f"{index}. {company.name} — {company.lead_score or 0}/100 — {company.country or 'country unknown'}"


def _draft_keyboard(draft: EmailDraft) -> dict:
    rows = [
        [
            {"text": "Approve draft", "callback_data": f"approve:{draft.id}"},
            {"text": "Reject", "callback_data": f"reject:{draft.id}"},
        ],
        [{"text": "Rewrite with AI", "callback_data": f"rewrite:{draft.id}"}],
        [
            {"text": "Edit subject", "callback_data": f"edithelp:{draft.id}:subject"},
            {"text": "Edit body", "callback_data": f"edithelp:{draft.id}:body"},
        ],
    ]
    url_btn = _url_button("Edit in dashboard", f"/emails/{draft.id}")
    if url_btn:
        rows.append([url_btn])
    return _kb(rows)


def _draft_text(draft: EmailDraft) -> str:
    company = draft.company.name if draft.company else "unknown company"
    return (
        f"Draft #{draft.id} — {company}\n"
        f"To: {draft.to_email or 'NO RECIPIENT'}\n"
        f"Subject: {draft.subject or '(none)'}\n"
        f"Status: {draft.status}\n\n"
        f"{draft.body or '(empty body)'}"
    )


def _find_draft(arg: str) -> EmailDraft | None:
    digits = "".join(ch for ch in (arg or "") if ch.isdigit())
    if not digits:
        return None
    return db.session.get(EmailDraft, int(digits))


def _cmd_start(chat_id, user):
    name = user.get("first_name") or "there"
    send_message(
        chat_id,
        f"Hello {name}. Nirmal AI Sales Assistant is connected.\n\n"
        "Commands:\n"
        "/find Germany stainless steel fastener importers — live buyer search\n"
        "/leads — newest qualified buyers\n"
        "/drafts — email drafts awaiting review\n"
        "/draft 12 — view one draft\n"
        "/rewrite 12 — ask Groq to rewrite a draft\n"
        "/edit 12 subject New subject — edit a draft subject\n"
        "/edit 12 body New body text — edit a draft body\n"
        "/today — today's discovery summary\n"
        "/followups — follow-ups due\n"
        "/rfq — leads at RFQ / quotation stage\n"
        "/help — command list",
    )


def _cmd_help(chat_id):
    send_message(
        chat_id,
        "Nirmal AI Sales Assistant commands\n\n"
        "Buyer discovery\n"
        "/find <country and product> — start a live search, e.g. /find Poland DIN 933 distributors\n"
        "/leads — latest qualified companies with scores\n"
        "/today — companies discovered today\n\n"
        "Email\n"
        "/drafts — drafts awaiting approval\n"
        "/draft <id> — full draft with Approve / Reject\n"
        "/rewrite <id> — regenerate the draft with Groq\n"
        "/edit <id> subject <text> — change the subject\n"
        "/edit <id> body <text> — change the body\n\n"
        "Pipeline\n"
        "/followups — follow-ups due today or overdue\n"
        "/rfq — RFQ and quotation stage leads\n\n"
        "Sending an email always needs two steps: Approve draft, then Confirm send.",
    )


def _cmd_find(app, chat_id, text: str):
    from .discovery import start_search_job
    from .search_provider import provider_status

    status = provider_status()
    if not status.get("configured"):
        send_message(chat_id, status["message"])
        return
    send_message(chat_id, f"Starting a live buyer search for:\n{text}\n\nI will message you when it finishes.")
    job = start_search_job(app, text, kind="manual", created_by=f"telegram:{chat_id}")
    current_app.logger.info("Telegram search job %s started", job.id)


def _cmd_leads(chat_id):
    companies = (
        Company.query.filter(Company.status.in_(["new", "saved"]))
        .order_by(Company.lead_score.desc(), Company.discovered_at.desc())
        .limit(8)
        .all()
    )
    if not companies:
        send_message(chat_id, "No qualified companies yet. Use /find to run a live search.")
        return
    lines = ["Latest qualified buyers:\n"] + [_company_line(i + 1, c) for i, c in enumerate(companies)]
    rows = []
    for company in companies[:5]:
        url_btn = _url_button(f"Open {company.name[:20]}", f"/companies/{company.id}")
        if url_btn:
            rows.append([url_btn])
    send_message(chat_id, "\n".join(lines), _kb(rows) if rows else None)


def _cmd_drafts(chat_id):
    drafts = (
        EmailDraft.query.filter(EmailDraft.status.in_(["draft", "approved"]))
        .order_by(EmailDraft.created_at.desc())
        .limit(8)
        .all()
    )
    if not drafts:
        send_message(chat_id, "No drafts waiting. Open a company in the dashboard to generate one.")
        return
    lines = ["Email drafts:\n"]
    for draft in drafts:
        company = draft.company.name if draft.company else "unknown"
        lines.append(f"{draft.id}. {company} — {clean_text(draft.subject, 60)} [{draft.status}]")
    send_message(chat_id, "\n".join(lines) + "\n\nUse /draft <id> to review.")


def _cmd_draft(chat_id, arg: str):
    draft = _find_draft(arg)
    if not draft:
        send_message(chat_id, "Usage: /draft <draft id>. Use /drafts to list drafts.")
        return
    send_message(chat_id, _draft_text(draft), _draft_keyboard(draft))


def _cmd_rewrite(chat_id, arg: str):
    from .email_generation import rewrite_email
    from .groq_client import AINotConfigured, AIError

    draft = _find_draft(arg)
    if not draft:
        send_message(chat_id, "Usage: /rewrite <draft id>.")
        return
    if not draft.company:
        send_message(chat_id, "This draft has no company attached.")
        return
    send_message(chat_id, "Rewriting with Groq…")
    try:
        result = rewrite_email(draft.company, draft.subject or "", draft.body or "", "regenerate")
        draft.subject = result["subject"][:300]
        draft.body = result["body"]
        draft.ai_generated = True
        db.session.commit()
        send_message(chat_id, "Rewritten draft:\n\n" + _draft_text(draft), _draft_keyboard(draft))
    except (AINotConfigured, AIError) as exc:
        send_message(chat_id, f"Groq could not rewrite this draft: {exc}")
    except Exception:
        current_app.logger.exception("Telegram rewrite failed")
        send_message(chat_id, "Rewrite failed. Check the application log.")


def _cmd_edit(chat_id, arg: str):
    parts = (arg or "").split(" ", 2)
    if len(parts) < 3:
        send_message(chat_id, "Usage: /edit <draft id> subject <text> or /edit <draft id> body <text>")
        return
    draft_id, field, value = parts[0], parts[1].lower(), parts[2].strip()
    if field not in ("subject", "body"):
        send_message(chat_id, "Edit only 'subject' or 'body'.")
        return
    draft = _find_draft(draft_id)
    if not draft:
        send_message(chat_id, "Draft not found.")
        return
    if draft.status == "sent":
        send_message(chat_id, "Sent emails cannot be edited.")
        return
    if not value:
        send_message(chat_id, "The new text cannot be empty.")
        return
    if field == "subject":
        draft.subject = value[:300]
    else:
        draft.body = value[:20000]
    draft.status = "draft"
    draft.ai_generated = False
    draft.mailbox_saved = False
    draft.mailbox_note = "Edited from Telegram. Saved locally only."
    try:
        from .discovery import log_activity

        log_activity(draft.company, "draft_edited", f"Email draft edited in Telegram ({field}).", lead=draft.lead)
    except Exception:
        pass
    db.session.commit()
    send_message(chat_id, "Draft updated. It must be approved again before sending.\n\n" + _draft_text(draft), _draft_keyboard(draft))


def _cmd_today(chat_id):
    today = utcnow().date()
    start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    companies = Company.query.filter(Company.discovered_at >= start).all()
    drafts = EmailDraft.query.filter(EmailDraft.status.in_(["draft", "approved"])).count()
    due = FollowUp.query.filter(FollowUp.done.is_(False), FollowUp.due_date <= today).count()
    lines = [
        "Today",
        f"Companies discovered today: {len(companies)}",
        f"Drafts awaiting review: {drafts}",
        f"Follow-ups due: {due}",
    ]
    if companies:
        lines.append("")
        for i, company in enumerate(sorted(companies, key=lambda c: c.lead_score or 0, reverse=True)[:8]):
            lines.append(_company_line(i + 1, company))
    else:
        lines.append("\nNo new companies discovered today yet.")
    send_message(chat_id, "\n".join(lines))


def _cmd_followups(chat_id):
    today = utcnow().date()
    rows = (
        FollowUp.query.filter(FollowUp.done.is_(False), FollowUp.due_date <= today)
        .order_by(FollowUp.due_date.asc())
        .limit(15)
        .all()
    )
    if not rows:
        send_message(chat_id, "No follow-ups due today.")
        return
    lines = ["Follow-ups due:\n"]
    for row in rows:
        company = row.company.name if row.company else "unknown"
        lines.append(f"• {row.due_date.strftime('%d %b')} — {company} — {clean_text(row.note or '', 80)}")
    send_message(chat_id, "\n".join(lines))


def _cmd_rfq(chat_id):
    leads = (
        Lead.query.filter(Lead.status.in_(["rfq_received", "quotation_sent", "negotiation", "po_received"]))
        .order_by(Lead.updated_at.desc())
        .limit(15)
        .all()
    )
    if not leads:
        send_message(chat_id, "No leads at RFQ or quotation stage yet.")
        return
    lines = ["RFQ / quotation pipeline:\n"]
    for lead in leads:
        company = lead.company.name if lead.company else "unknown"
        suffix = f" — quote {lead.quotation_ref}" if lead.quotation_ref else ""
        lines.append(f"• {company} — {lead.status_label}{suffix}")
    send_message(chat_id, "\n".join(lines))


def _handle_callback(app, callback: dict):
    callback_id = callback.get("id")
    user = callback.get("from") or {}
    telegram_id = str(user.get("id") or "")
    message = callback.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    message_id = message.get("message_id")
    data = (callback.get("data") or "")[:200]
    if not callback_id or not telegram_id or chat_id is None or not data:
        return

    if not _authorized(telegram_id):
        answer_callback(callback_id, "Not authorised.")
        return
    answer_callback(callback_id)

    action, _, rest = data.partition(":")
    draft_id, _, nonce = rest.partition(":")

    if action == "approve":
        draft = _find_draft(draft_id)
        if not draft:
            send_message(chat_id, "Draft not found.")
            return
        draft.status = "approved"
        db.session.commit()
        token = secrets.token_hex(4)
        _CONFIRM_NONCES[draft.id] = (token, time.time() + NONCE_TTL)
        keyboard = _kb([
            [{"text": "CONFIRM SEND", "callback_data": f"send:{draft.id}:{token}"}],
            [{"text": "Cancel", "callback_data": f"cancel:{draft.id}"}],
        ])
        edit_message(
            chat_id, message_id,
            f"Draft #{draft.id} approved.\n\nTo: {draft.to_email}\nSubject: {draft.subject}\n\n"
            "Sending is a separate, explicit step. Press CONFIRM SEND to deliver this email now.",
            keyboard,
        )
    elif action == "send":
        draft = _find_draft(draft_id)
        stored = _CONFIRM_NONCES.get(draft.id) if draft else None
        if not draft or not stored or not hmac.compare_digest(stored[0], nonce) or stored[1] < time.time():
            send_message(chat_id, "This send confirmation has expired. Approve the draft again.")
            return
        if draft.status != "approved":
            send_message(chat_id, "This draft is not in the approved state. Approve it again first.")
            return
        _CONFIRM_NONCES.pop(draft.id, None)
        from .email_service import send_draft

        result = send_draft(draft, confirmed=True)
        if result["ok"]:
            edit_message(
                chat_id, message_id,
                f"Email sent to {draft.to_email}.\nSubject: {draft.subject}\n\n{result['message']}",
            )
        else:
            edit_message(chat_id, message_id, f"Send failed: {result['message']}")
    elif action == "reject":
        draft = _find_draft(draft_id)
        if draft:
            draft.status = "rejected"
            db.session.commit()
            edit_message(chat_id, message_id, f"Draft #{draft.id} rejected. It will not be sent.")
    elif action == "cancel":
        _CONFIRM_NONCES.pop(int(draft_id) if draft_id.isdigit() else -1, None)
        edit_message(chat_id, message_id, "Send cancelled. The draft remains approved in the dashboard.")
    elif action == "rewrite":
        _cmd_rewrite(chat_id, draft_id)
    elif action == "edithelp":
        field = nonce if nonce in ("subject", "body") else "subject"
        send_message(chat_id, f"Send: /edit {draft_id} {field} <new text>")


def _handle_message(app, message: dict):
    user = message.get("from") or {}
    telegram_id = str(user.get("id") or "")
    chat_id = (message.get("chat") or {}).get("id")
    text = (message.get("text") or "").strip()[:1000]
    if not telegram_id or chat_id is None:
        return
    authorized = _authorized(telegram_id)
    _register_user(user, authorized)
    if not authorized:
        send_message(
            chat_id,
            f"Not authorised.\nYour Telegram user ID is {telegram_id}.\n"
            "Ask the server administrator to add it to TELEGRAM_ALLOWED_USER_IDS.",
        )
        return
    if not text.startswith("/"):
        send_message(chat_id, "Use /help to see the available commands.")
        return
    command, _, argument = text.partition(" ")
    command = command.split("@")[0].lower()
    argument = argument.strip()

    if command == "/start":
        _cmd_start(chat_id, user)
    elif command == "/help":
        _cmd_help(chat_id)
    elif command == "/find":
        if not argument:
            send_message(chat_id, "Usage: /find Germany stainless steel fastener importers")
        else:
            _cmd_find(app, chat_id, argument)
    elif command == "/leads":
        _cmd_leads(chat_id)
    elif command == "/drafts":
        _cmd_drafts(chat_id)
    elif command == "/draft":
        _cmd_draft(chat_id, argument)
    elif command == "/rewrite":
        _cmd_rewrite(chat_id, argument)
    elif command == "/edit":
        _cmd_edit(chat_id, argument)
    elif command == "/today":
        _cmd_today(chat_id)
    elif command == "/followups":
        _cmd_followups(chat_id)
    elif command == "/rfq":
        _cmd_rfq(chat_id)
    else:
        send_message(chat_id, "Unknown command. Use /help.")


def _poll_loop(app):
    offset = None
    # The loop runs in its own thread, so it must own an application context for
    # the whole lifetime. Without this, current_app (used for logging, config and
    # database access) raises RuntimeError and the thread dies before reading updates.
    with app.app_context():
        app.logger.info("Telegram polling started (polling mode)")
        _ensure_polling_mode(app)
        while not _STOP.is_set():
            token = _token()
            if not token:
                time.sleep(15)
                continue
            try:
                response = requests.post(
                    API_ROOT.format(token=token, method="getUpdates"),
                    json={"offset": offset, "timeout": 25,
                          "allowed_updates": ["message", "callback_query"]},
                    timeout=35,
                )
                data = response.json()
            except Exception as exc:
                app.logger.warning("Telegram polling error: %s", type(exc).__name__)
                time.sleep(10)
                continue
            if not data.get("ok"):
                description = data.get("description") or ""
                app.logger.warning("Telegram getUpdates error: %s", description)
                if data.get("error_code") == 409 or "webhook" in description.lower():
                    _ensure_polling_mode(app)
                time.sleep(15)
                continue
            for update in data.get("result") or []:
                if not isinstance(update, dict) or not isinstance(update.get("update_id"), int):
                    continue
                offset = update["update_id"] + 1
                try:
                    if "message" in update:
                        _handle_message(app, update["message"])
                    elif "callback_query" in update:
                        _handle_callback(app, update["callback_query"])
                except Exception:
                    app.logger.exception("Telegram update handling failed")
                finally:
                    db.session.remove()
    app.logger.info("Telegram polling stopped")


def start_polling(app):
    global _POLL_THREAD
    if _POLL_THREAD and _POLL_THREAD.is_alive():
        return
    with app.app_context():
        token_present = bool(_token())
    if not token_present:
        app.logger.info("Telegram polling not started: no bot token configured")
        return
    _STOP.clear()
    _POLL_THREAD = threading.Thread(target=_poll_loop, args=(app,), daemon=True, name="telegram-poll")
    _POLL_THREAD.start()


def stop_polling():
    _STOP.set()
    if _POLL_THREAD and _POLL_THREAD.is_alive():
        _POLL_THREAD.join(timeout=5)


def notify_reply(message):
    if not _token():
        return 0
    company = message.company.name if message.company else "Unknown company"
    classification = message.classification or "unclassified"
    text = (
        f"New reply from {company}\n"
        f"From: {message.from_addr or 'unknown'}\n"
        f"Subject: {message.subject or '(no subject)'}\n"
        f"Classification: {classification}\n\n"
        f"{clean_text(message.snippet or message.body or '', 500)}"
    )
    rows = []
    if message.company_id:
        url_btn = _url_button("Open company", f"/companies/{message.company_id}")
        if url_btn:
            rows.append([url_btn])
    return notify_all(text, _kb(rows) if rows else None)


def notify_search_complete(job: SearchJob):
    if not _token():
        return
    companies = []
    if job.new_companies:
        saved = SearchResult.query.filter_by(search_job_id=job.id, outcome="saved").all()
        companies = sorted(
            [row.company for row in saved if row.company],
            key=lambda company: company.lead_score or 0,
            reverse=True,
        )[:5]
    title = "Daily buyer discovery complete" if job.kind == "daily" else "Buyer search complete"
    lines = [
        title,
        f"Query: {clean_text(job.query_text, 160)}",
        f"Raw results: {job.results_found}",
        f"Companies researched: {job.companies_found}",
        f"New qualified companies: {job.new_companies}",
    ]
    if job.status == "failed":
        lines.append(f"Status: failed — {clean_text(job.error or '', 200)}")
    if companies:
        lines.append("\nTop new buyers:")
        for i, company in enumerate(companies):
            lines.append(_company_line(i + 1, company))
    elif job.new_companies == 0:
        lines.append("\nNo new qualified companies were added. Duplicates and low-relevance sites were skipped.")
    if job.error and job.status != "failed":
        lines.append(f"\nSome queries failed: {clean_text(job.error, 200)}")
    notify_all("\n".join(lines))


def notify_followups_due():
    if not _token():
        return
    today = utcnow().date()
    rows = (
        FollowUp.query.filter(FollowUp.done.is_(False), FollowUp.due_date <= today)
        .order_by(FollowUp.due_date.asc())
        .limit(15)
        .all()
    )
    if not rows:
        return
    lines = [f"Follow-ups due ({len(rows)}):"]
    for row in rows:
        company = row.company.name if row.company else "unknown"
        lines.append(f"• {row.due_date.strftime('%d %b')} — {company} — {clean_text(row.note or '', 80)}")
    notify_all("\n".join(lines))


def test_connection() -> dict:
    if not _token():
        return {"ok": False, "message": "Telegram bot token is not configured on the server."}
    data = _api("getMe", {})
    if not data.get("ok"):
        return {"ok": False, "message": "Telegram rejected the configured bot token."}
    ids = allowed_telegram_ids()
    if not ids:
        return {
            "ok": False,
            "message": "Bot token is valid, but TELEGRAM_ALLOWED_USER_IDS is empty.",
        }
    hook = webhook_status()
    if hook.get("configured"):
        return {
            "ok": False,
            "message": (
                "Bot token is valid, but a Telegram webhook is configured. Polling cannot "
                "receive updates while a webhook is active. Remove the webhook (the app does "
                "this automatically on restart) and test again."
            ),
        }
    message = f"Telegram connected in polling mode. {len(ids)} authorised user ID(s) configured."
    pending = hook.get("pending_update_count") or 0
    if pending:
        message += f" {pending} update(s) pending."
    return {"ok": True, "message": message}
