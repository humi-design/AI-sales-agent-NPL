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
