import pytest

from app.extensions import db
from app.models import Company, EmailAccount, EmailDraft, Lead
from app.routes import emails as email_routes
from app.services import email_generation, email_service
from app.services.groq_client import AINotConfigured


def _company():
    company = Company()
    company.set_identity("Acme Fasteners GmbH", "https://acme.de", "Germany", "acme.de")
    company.category = "Fastener distributor"
    company.products = "DIN 933, A2 stainless steel"
    company.research_summary = "German distributor of DIN fasteners."
    company.analysis_source = "groq"
    company.lead_score = 80
    return company


def test_build_message_sets_headers():
    account = EmailAccount(
        email_address="sales@nirmalprecision.com",
        display_name="Nirmal Precision",
        username="sales@nirmalprecision.com",
    )
    message = email_service.build_message(account, "buyer@acme.de", "DIN 933 supply", "Hello")
    assert message["To"] == "buyer@acme.de"
    assert message["Subject"] == "DIN 933 supply"
    assert "Nirmal Precision" in message["From"]
    assert message["Message-ID"]


def test_build_message_rejects_header_injection():
    account = EmailAccount(email_address="sales@nirmalprecision.com")
    with pytest.raises(ValueError):
        email_service.build_message(account, "buyer@acme.de", "Hello\r\nBcc: evil@x.com", "Body")


def test_send_requires_explicit_confirmation():
    with pytest.raises(PermissionError):
        email_service.send_draft(EmailDraft(), confirmed=False)


def test_send_without_account_is_refused(app):
    with app.app_context():
        company = _company()
        db.session.add(company)
        db.session.flush()
        draft = EmailDraft(
            company_id=company.id, to_email="buyer@acme.de",
            subject="Subject", body="Body", status="draft",
        )
        db.session.add(draft)
        db.session.commit()
        result = email_service.send_draft(draft, confirmed=True)
        assert result["ok"] is False
        assert "not connected" in result["message"]


def test_save_to_mailbox_without_account_is_refused(app):
    with app.app_context():
        company = _company()
        db.session.add(company)
        db.session.flush()
        draft = EmailDraft(company_id=company.id, to_email="buyer@acme.de", subject="S", body="B")
        db.session.add(draft)
        db.session.commit()
        result = email_service.save_draft_to_mailbox(draft)
        assert result["ok"] is False


def test_fetch_replies_without_account_is_refused(app):
    with app.app_context():
        result = email_service.fetch_replies()
        assert result["ok"] is False


def test_generation_without_groq_is_explicit(app, monkeypatch):
    monkeypatch.setattr(email_generation.groq_client, "is_configured", lambda: False)
    with app.app_context():
        with pytest.raises(AINotConfigured):
            email_generation.generate_email(_company())


def test_send_route_requires_review_and_confirmation(auth_client, app):
    with app.app_context():
        company = _company()
        db.session.add(company)
        db.session.flush()
        lead = Lead(company_id=company.id, status="draft_ready")
        db.session.add(lead)
        db.session.flush()
        draft = EmailDraft(
            company_id=company.id, lead_id=lead.id, to_email="buyer@acme.de",
            subject="Subject", body="Body", status="draft",
        )
        db.session.add(draft)
        db.session.commit()
        draft_id = draft.id

    response = auth_client.post(f"/emails/{draft_id}/send", data={"confirm": "yes"})
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(EmailDraft, draft_id).status == "draft"

    response = auth_client.post(
        f"/emails/{draft_id}/send", data={"confirm": "yes", "reviewed": "on"}
    )
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(EmailDraft, draft_id).status == "draft"


def test_email_configuration_comes_from_server_environment(app, monkeypatch):
    monkeypatch.setenv("EMAIL_HOST", "mail.nirmalprecision.com")
    monkeypatch.setenv("EMAIL_PORT", "465")
    monkeypatch.setenv("EMAIL_USERNAME", "sales@nirmalprecision.com")
    monkeypatch.setenv("EMAIL_PASSWORD", "server-only-password")
    monkeypatch.setenv("EMAIL_USE_TLS", "true")
    with app.app_context():
        config = email_service.email_config()
        assert config["imap_host"] == "mail.nirmalprecision.com"
        assert config["smtp_port"] == 465
        assert config["smtp_starttls"] is False
        account = email_service.sync_email_account()
        assert account is not None
        assert account.email_address == "sales@nirmalprecision.com"
        assert email_service.account_password(account) == "server-only-password"
        assert not hasattr(account, "password_encrypted")


def test_followup_route_creates_separate_draft(auth_client, app, monkeypatch):
    monkeypatch.setattr(
        email_routes,
        "generate_followup",
        lambda company, previous, sender_name="Sales Team": {
            "subject": "Following up: DIN fasteners",
            "body": "A short follow-up body.",
        },
    )
    with app.app_context():
        company = _company()
        db.session.add(company)
        db.session.flush()
        previous = EmailDraft(
            company_id=company.id, to_email="buyer@acme.de",
            subject="DIN fasteners", body="Original body", status="sent",
        )
        db.session.add(previous)
        db.session.commit()
        previous_id = previous.id

    response = auth_client.post(f"/emails/{previous_id}/followup")
    assert response.status_code == 302
    with app.app_context():
        drafts = EmailDraft.query.filter_by(company_id=1, status="draft").all()
        assert len(drafts) == 1
        assert drafts[0].ai_generated is True
        assert drafts[0].subject == "Following up: DIN fasteners"


def test_reply_classification_uses_groq(monkeypatch):
    monkeypatch.setattr(email_generation.groq_client, "is_configured", lambda: True)
    monkeypatch.setattr(
        email_generation.groq_client,
        "complete_json",
        lambda *args, **kwargs: {
            "category": "positive",
            "summary": "The buyer asked for DIN 933 pricing.",
            "suggested_action": "Send a quotation.",
        },
    )
    result = email_generation.classify_reply("DIN 933", "Please send pricing for DIN 933.")
    assert result["category"] == "positive"
    assert "DIN 933" in result["summary"]
