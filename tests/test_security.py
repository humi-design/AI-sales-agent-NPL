import re

from app import create_app
from app.extensions import db
from app.models import Secret
from app.services.settings_service import get_secret, secret_source, set_secret


def test_unauthenticated_pages_redirect(client):
    response = client.get("/")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_unauthenticated_api_returns_401(client):
    response = client.get("/api/search-jobs/1")
    assert response.status_code == 401
    assert response.get_json()["error"] == "Authentication required"


def test_security_headers(client):
    response = client.get("/login")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]


def test_csrf_is_enforced(tmp_path):
    app = create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'csrf.db'}",
        "DISABLE_BACKGROUND_JOBS": True,
        "SECRET_KEY": "csrf-test-key",
        "ADMIN_USERNAME": "tester",
        "ADMIN_PASSWORD": "test-password-123",
    })
    client = app.test_client()
    page = client.get("/login").data.decode()
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)

    missing = client.post("/login", data={"username": "tester", "password": "test-password-123"})
    assert missing.status_code == 400

    accepted = client.post(
        "/login",
        data={"username": "tester", "password": "test-password-123", "csrf_token": token},
    )
    assert accepted.status_code == 302


def test_secrets_are_encrypted_at_rest(app):
    with app.app_context():
        set_secret("GROQ_API_KEY", "gsk_super_secret_value")
        row = Secret.query.filter_by(name="GROQ_API_KEY").first()
        assert row is not None
        assert "gsk_super_secret_value" not in row.value_encrypted
        assert get_secret("GROQ_API_KEY") == "gsk_super_secret_value"
        assert secret_source("GROQ_API_KEY") == "settings"


def test_session_cookie_flags(client):
    response = client.post(
        "/login", data={"username": "tester", "password": "test-password-123"}
    )
    cookie = response.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
