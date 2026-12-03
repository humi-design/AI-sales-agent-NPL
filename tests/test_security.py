import re
import socket

import pytest
from werkzeug.security import generate_password_hash

from sqlalchemy import inspect, text

from app import _purge_legacy_secret_storage, create_app
from app.extensions import db
from app.services import website
from app.services.settings_service import get_groq_key, required_config_status
from app.services.url_guard import check_public_url, safe_http_url


def test_unauthenticated_pages_redirect(client):
    for path in ("/", "/settings", "/buyers", "/companies", "/emails"):
        response = client.get(path)
        assert response.status_code == 302
        assert "/login" in response.headers["Location"]


def test_unauthenticated_api_returns_401(client):
    for path in ("/api/search-jobs/1", "/api/test/groq"):
        response = client.post(path) if path.startswith("/api/test/") else client.get(path)
        assert response.status_code == 401
        assert response.get_json()["error"] == "Authentication required"


def test_security_headers(client):
    response = client.get("/login")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    policy = response.headers["Content-Security-Policy"]
    assert "default-src 'self'" in policy
    assert "script-src 'self'" in policy
    assert "script-src 'self' 'unsafe-inline'" not in policy
    assert "object-src 'none'" in policy
    assert "geolocation=()" in response.headers["Permissions-Policy"]


def test_csrf_is_enforced(tmp_path):
    app = create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'csrf.db'}",
        "DISABLE_BACKGROUND_JOBS": True,
        "SECRET_KEY": "csrf-test-key",
        "ADMIN_USERNAME": "tester",
        "ADMIN_PASSWORD_HASH": "",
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


def test_secret_values_are_not_stored_in_the_database():
    from app import models

    assert not hasattr(models, "Secret")
    assert not hasattr(models.EmailAccount, "password_encrypted")


def test_legacy_secret_storage_is_purged(app):
    with app.app_context():
        db.session.execute(text("CREATE TABLE secrets (name TEXT, value TEXT)"))
        db.session.execute(text("INSERT INTO secrets VALUES ('GROQ_API_KEY', 'encrypted-value')"))
        db.session.execute(text("ALTER TABLE email_accounts ADD COLUMN password_encrypted TEXT"))
        db.session.execute(text("ALTER TABLE user_settings ADD COLUMN admin_password_hash TEXT"))
        db.session.commit()
        _purge_legacy_secret_storage(app)
        inspector = inspect(db.engine)
        assert "secrets" not in inspector.get_table_names()
        assert "password_encrypted" not in {c["name"] for c in inspector.get_columns("email_accounts")}
        assert "admin_password_hash" not in {c["name"] for c in inspector.get_columns("user_settings")}


def test_groq_key_is_read_from_the_server_environment(app, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_environment_only_value")
    with app.app_context():
        assert get_groq_key() == "gsk_environment_only_value"
        row = next(item for item in required_config_status() if item["name"] == "GROQ_API_KEY")
        assert row["present"] is True


def test_settings_page_never_renders_secret_values(auth_client, app, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_super_secret_value")
    monkeypatch.setenv("EMAIL_PASSWORD", "mailbox-super-secret")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:telegram-secret")
    response = auth_client.get("/settings")
    page = response.data.decode()
    assert response.status_code == 200
    assert "gsk_super_secret_value" not in page
    assert "mailbox-super-secret" not in page
    assert "telegram-secret" not in page
    assert 'name="groq_api_key"' not in page
    assert 'name="email_password"' not in page
    assert 'name="telegram_bot_token"' not in page
    assert 'type="password"' not in page
    assert "EMAIL_PASSWORD" in page


def test_admin_password_hash_is_supported(app):
    app.config["ADMIN_PASSWORD_HASH"] = generate_password_hash("strong-admin-password")
    app.config["ADMIN_PASSWORD"] = ""
    client = app.test_client()
    response = client.post("/login", data={"username": "tester", "password": "strong-admin-password"})
    assert response.status_code == 302


def test_no_default_administrator_password(app):
    app.config["ADMIN_PASSWORD_HASH"] = ""
    app.config["ADMIN_PASSWORD"] = ""
    client = app.test_client()
    response = client.post("/login", data={"username": "tester", "password": "test-password-123"})
    assert response.status_code == 200
    assert b"Invalid username or password" in response.data


def test_ssrf_guard_blocks_private_and_metadata_destinations():
    for url in (
        "http://127.0.0.1/",
        "http://10.0.0.5/",
        "http://192.168.1.10/",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "http://localhost/",
        "http://metadata.google.internal/",
        "file:///etc/passwd",
        "http://example.com:8080/",
    ):
        assert check_public_url(url)[0] is False, url
    assert check_public_url("http://93.184.216.34/")[0] is True


def test_ssrf_guard_rejects_hostname_resolving_to_private_ip(monkeypatch):
    monkeypatch.setattr(
        "app.services.url_guard.socket.getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
    )
    assert check_public_url("https://example.com/")[0] is False


def test_redirect_to_private_address_is_blocked(monkeypatch):
    class Redirect:
        status_code = 302
        headers = {"Location": "http://127.0.0.1/secret"}
        url = "https://93.184.216.34/"

        def close(self):
            pass

    monkeypatch.setattr(website.requests, "get", lambda *args, **kwargs: Redirect())
    with pytest.raises(website.UnsafeDestination):
        website._http_get("https://93.184.216.34/", 5, {})


def test_fetch_page_blocks_localhost_without_network():
    result = website.fetch_page("http://127.0.0.1/")
    assert result["ok"] is False
    assert "Blocked" in result["error"]


def test_safe_url_only_allows_http_and_https():
    assert safe_http_url("https://example.com/a?b=1#frag") == "https://example.com/a?b=1"
    assert safe_http_url("javascript:alert(1)") == ""
    assert safe_http_url("http://user:pass@example.com/") == ""
    assert safe_http_url("http://169.254.169.254/") == ""
    assert safe_http_url("http://localhost/") == ""


def test_session_cookie_flags(client):
    response = client.post(
        "/login", data={"username": "tester", "password": "test-password-123"}
    )
    cookie = response.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
