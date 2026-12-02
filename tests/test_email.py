import pytest

from app.extensions import db
from app.models import Company, EmailAccount, EmailDraft, Lead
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
        assert "No active business email account" in result["message"]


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


def test_upsert_account_rejects_invalid_ports(app):
    with app.app_context():
        account, message = email_service.upsert_account({
            "email_address": "sales@nirmalprecision.com",
            "imap_host": "mail.example.com",
            "smtp_host": "mail.example.com",
            "imap_port": "not-a-port",
            "smtp_port": "587",
        }, "secret")
        assert account is None
        assert "ports must be numbers" in message
