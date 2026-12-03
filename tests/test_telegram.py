import threading
import time

import pytest

from app.extensions import db
from app.models import Company, EmailDraft, Lead
from app.services import email_service, telegram_bot


def _draft(app):
    with app.app_context():
        company = Company()
        company.set_identity("Acme Fasteners GmbH", "https://acme.de", "Germany", "acme.de")
        db.session.add(company)
        db.session.flush()
        lead = Lead(company_id=company.id, status="draft_ready")
        db.session.add(lead)
        db.session.flush()
        draft = EmailDraft(
            company_id=company.id,
            lead_id=lead.id,
            to_email="buyer@acme.de",
            subject="DIN 933 fasteners",
            body="Hello from Nirmal Precision.",
            status="draft",
        )
        db.session.add(draft)
        db.session.commit()
        return draft.id


def _callback(draft_id, data, user_id=123):
    return {
        "id": "callback-1",
        "from": {"id": user_id},
        "message": {"chat": {"id": 99}, "message_id": 5},
        "data": data.format(id=draft_id),
    }


def test_telegram_two_stage_send(app, monkeypatch):
    draft_id = _draft(app)
    telegram_bot._CONFIRM_NONCES.clear()
    monkeypatch.setattr(telegram_bot, "allowed_telegram_ids", lambda: {"123"})
    answers, edits, sends = [], [], []
    monkeypatch.setattr(telegram_bot, "answer_callback", lambda *a, **k: answers.append((a, k)))
    monkeypatch.setattr(telegram_bot, "edit_message", lambda *a, **k: edits.append((a, k)))
    monkeypatch.setattr(telegram_bot, "send_message", lambda *a, **k: sends.append((a, k)))

    sent = {}

    def fake_send(draft, confirmed=False):
        sent["confirmed"] = confirmed
        draft.status = "sent"
        db.session.commit()
        return {"ok": True, "message": "sent"}

    monkeypatch.setattr(email_service, "send_draft", fake_send)

    with app.app_context():
        telegram_bot._handle_callback(app, _callback(draft_id, "approve:{id}"))
        draft = db.session.get(EmailDraft, draft_id)
        assert draft.status == "approved"

    keyboard = edits[-1][0][3]
    confirm_data = keyboard["inline_keyboard"][0][0]["callback_data"]
    assert confirm_data.startswith(f"send:{draft_id}:")

    with app.app_context():
        telegram_bot._handle_callback(app, _callback(draft_id, confirm_data))
        draft = db.session.get(EmailDraft, draft_id)
        assert draft.status == "sent"
        assert sent["confirmed"] is True


def test_telegram_requires_two_steps(app, monkeypatch):
    draft_id = _draft(app)
    telegram_bot._CONFIRM_NONCES.clear()
    monkeypatch.setattr(telegram_bot, "allowed_telegram_ids", lambda: {"123"})
    edits, sends = [], []
    monkeypatch.setattr(telegram_bot, "answer_callback", lambda *a, **k: None)
    monkeypatch.setattr(telegram_bot, "edit_message", lambda *a, **k: edits.append((a, k)))
    monkeypatch.setattr(telegram_bot, "send_message", lambda *a, **k: sends.append((a, k)))

    called = {"send": False}

    def fake_send(draft, confirmed=False):
        called["send"] = True
        return {"ok": True, "message": "sent"}

    monkeypatch.setattr(email_service, "send_draft", fake_send)

    with app.app_context():
        telegram_bot._handle_callback(app, _callback(draft_id, "send:{id}:deadbeef"))
        assert called["send"] is False


def test_telegram_rejects_unauthorised_user(app, monkeypatch):
    draft_id = _draft(app)
    monkeypatch.setattr(telegram_bot, "allowed_telegram_ids", lambda: {"123"})
    answers, edits = [], []
    monkeypatch.setattr(telegram_bot, "answer_callback", lambda *a, **k: answers.append((a, k)))
    monkeypatch.setattr(telegram_bot, "edit_message", lambda *a, **k: edits.append((a, k)))
    monkeypatch.setattr(telegram_bot, "send_message", lambda *a, **k: None)

    with app.app_context():
        telegram_bot._handle_callback(app, _callback(draft_id, "approve:{id}", user_id=999))
    assert edits == []
    assert answers and answers[0][0][1] == "Not authorised."


def test_telegram_test_connection_without_token(app, monkeypatch):
    monkeypatch.setattr(telegram_bot, "_token", lambda: "")
    with app.app_context():
        result = telegram_bot.test_connection()
    assert result["ok"] is False
    assert "token" in result["message"].lower()


class _FakeResponse:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


def _fake_telegram_post(updates=None, webhook_url=""):
    state = {"updates_calls": 0, "deleted_webhook": False}

    def post(url, json=None, timeout=None):
        if url.endswith("/getWebhookInfo"):
            return _FakeResponse({
                "ok": True,
                "result": {"url": webhook_url, "pending_update_count": 0},
            })
        if url.endswith("/deleteWebhook"):
            state["deleted_webhook"] = True
            return _FakeResponse({"ok": True, "result": True})
        if url.endswith("/getUpdates"):
            state["updates_calls"] += 1
            if state["updates_calls"] == 1:
                return _FakeResponse({"ok": True, "result": updates or []})
            return _FakeResponse({"ok": True, "result": []})
        return _FakeResponse({"ok": True, "result": {}})

    return post, state


def test_poll_loop_receives_start_and_help(app, monkeypatch):
    app.config["TELEGRAM_BOT_TOKEN"] = "123:test-token"
    app.config["TELEGRAM_ALLOWED_USER_IDS"] = "123"
    sent = []
    monkeypatch.setattr(
        telegram_bot, "send_message",
        lambda chat_id, text, keyboard=None: sent.append((chat_id, text)) or {"ok": True},
    )
    updates = [
        {"update_id": 1, "message": {"from": {"id": 123, "first_name": "Admin"},
                                     "chat": {"id": 123}, "text": "/start"}},
        {"update_id": 2, "message": {"from": {"id": 123, "first_name": "Admin"},
                                     "chat": {"id": 123}, "text": "/help"}},
    ]
    post, state = _fake_telegram_post(updates=updates)
    monkeypatch.setattr(telegram_bot.requests, "post", post)

    telegram_bot._STOP.clear()
    thread = threading.Thread(target=telegram_bot._poll_loop, args=(app,), daemon=True)
    thread.start()
    deadline = time.time() + 5
    while time.time() < deadline and len(sent) < 2:
        time.sleep(0.02)
    telegram_bot._STOP.set()
    thread.join(timeout=5)

    assert not thread.is_alive()
    texts = [text for _, text in sent]
    assert any("Nirmal AI Sales Assistant is connected" in text for text in texts)
    assert any("Nirmal AI Sales Assistant commands" in text for text in texts)
    assert state["updates_calls"] >= 1


def test_poll_loop_removes_stale_webhook(app, monkeypatch):
    app.config["TELEGRAM_BOT_TOKEN"] = "123:test-token"
    app.config["TELEGRAM_ALLOWED_USER_IDS"] = "123"
    app.config["TELEGRAM_AUTO_DELETE_WEBHOOK"] = True
    post, state = _fake_telegram_post(webhook_url="https://old.example/telegram/secret")
    monkeypatch.setattr(telegram_bot.requests, "post", post)

    with app.app_context():
        telegram_bot._ensure_polling_mode(app)

    assert state["deleted_webhook"] is True


def test_test_connection_rejects_active_webhook(app, monkeypatch):
    app.config["TELEGRAM_BOT_TOKEN"] = "123:test-token"
    app.config["TELEGRAM_ALLOWED_USER_IDS"] = "123"

    def fake_api(method, payload=None, timeout=30):
        if method == "getMe":
            return {"ok": True, "result": {"username": "testbot"}}
        if method == "getWebhookInfo":
            return {"ok": True, "result": {"url": "https://old.example/telegram/secret"}}
        return {"ok": True, "result": {}}

    monkeypatch.setattr(telegram_bot, "_api", fake_api)
    with app.app_context():
        result = telegram_bot.test_connection()
    assert result["ok"] is False
    assert "webhook" in result["message"].lower()


def test_test_connection_polling_mode(app, monkeypatch):
    app.config["TELEGRAM_BOT_TOKEN"] = "123:test-token"
    app.config["TELEGRAM_ALLOWED_USER_IDS"] = "123"

    def fake_api(method, payload=None, timeout=30):
        if method == "getMe":
            return {"ok": True, "result": {"username": "testbot"}}
        if method == "getWebhookInfo":
            return {"ok": True, "result": {"url": "", "pending_update_count": 2}}
        return {"ok": True, "result": {}}

    monkeypatch.setattr(telegram_bot, "_api", fake_api)
    with app.app_context():
        result = telegram_bot.test_connection()
    assert result["ok"] is True
    assert "polling mode" in result["message"].lower()
    assert "2 update" in result["message"]
