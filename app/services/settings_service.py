from __future__ import annotations
import os

from flask import current_app

from ..config import CONFIG_SOURCES
from ..extensions import db
from ..models import IntegrationCheck, UserSettings
from ..utils import clean_text, split_csv, utcnow

DEFAULT_SEARCH_PROVIDER = "tavily"
SEARCH_PROVIDER_LABELS = {
    "tavily": "Tavily Search",
    "brave": "Brave Search",
}
SEARCH_PROVIDER_KEY_ENV = {
    "tavily": "TAVILY_API_KEY",
    "brave": "BRAVE_API_KEY",
}
REQUIRED_CONFIG = [
    ("GROQ_API_KEY", "Groq API key", "AI", True),
    ("GROQ_MODEL", "Groq model", "AI", False),
    ("TAVILY_API_KEY", "Tavily API key", "Search", False),
    ("BRAVE_API_KEY", "Brave API key", "Search", False),
    ("EMAIL_HOST", "Mail server host", "Email", True),
    ("EMAIL_PORT", "Mail server port", "Email", True),
    ("EMAIL_USERNAME", "Mailbox username", "Email", True),
    ("EMAIL_PASSWORD", "Mailbox password / app password", "Email", True),
    ("EMAIL_USE_TLS", "Mail TLS setting", "Email", False),
    ("TELEGRAM_BOT_TOKEN", "Telegram bot token", "Telegram", True),
    ("TELEGRAM_ALLOWED_USER_IDS", "Authorised Telegram user IDs", "Telegram", True),
    ("SECRET_KEY", "Flask session secret", "Platform", True),
    ("DATABASE_URL", "Database URL", "Platform", True),
    ("ADMIN_PASSWORD_HASH", "Administrator password hash (or ADMIN_PASSWORD)", "Platform", True),
]


def env(name: str, default: str = "") -> str:
    return (os.getenv(name, default) or "").strip()


def is_present(name: str) -> bool:
    if name == "EMAIL_USE_TLS":
        return True
    if name == "EMAIL_PORT":
        return True
    if name == "DATABASE_URL":
        return True
    if name == "SECRET_KEY":
        return bool(env("SECRET_KEY") or current_app.config.get("SECRET_KEY"))
    if name == "ADMIN_PASSWORD_HASH":
        return bool(env("ADMIN_PASSWORD_HASH") or env("ADMIN_PASSWORD") or current_app.config.get("ADMIN_PASSWORD_HASH") or current_app.config.get("ADMIN_PASSWORD"))
    return bool(env(name))


def config_source(name: str) -> str:
    if name == "SECRET_KEY":
        return CONFIG_SOURCES.get("SECRET_KEY", "generated private file")
    if name == "DATABASE_URL":
        return CONFIG_SOURCES.get("DATABASE_URL", "default SQLite path" if not env("DATABASE_URL") else "environment")
    if name in ("EMAIL_USE_TLS", "EMAIL_PORT"):
        return CONFIG_SOURCES.get(name, "default")
    if name == "ADMIN_PASSWORD_HASH" and not env("ADMIN_PASSWORD_HASH") and env("ADMIN_PASSWORD"):
        return CONFIG_SOURCES.get("ADMIN_PASSWORD", "environment")
    if not is_present(name):
        return "missing"
    return CONFIG_SOURCES.get(name, "environment")


def get_settings() -> UserSettings:
    settings = db.session.get(UserSettings, 1)
    if settings is None:
        settings = UserSettings(id=1)
        db.session.add(settings)
        db.session.commit()
    return settings


def get_groq_key() -> str:
    return env("GROQ_API_KEY") or (current_app.config.get("GROQ_API_KEY") or "")


def get_groq_model() -> str:
    return env("GROQ_MODEL") or (current_app.config.get("GROQ_MODEL") or "")


def selected_search_provider() -> str:
    return (get_settings().search_provider or DEFAULT_SEARCH_PROVIDER).strip().lower()


def get_search_key(provider: str | None = None) -> str:
    name = (provider or selected_search_provider()).strip().lower()
    env_name = SEARCH_PROVIDER_KEY_ENV.get(name)
    if not env_name:
        return ""
    return env(env_name) or (current_app.config.get(env_name) or "")


def allowed_telegram_ids() -> set[str]:
    raw = env("TELEGRAM_ALLOWED_USER_IDS") or (current_app.config.get("TELEGRAM_ALLOWED_USER_IDS") or "")
    return {item for item in split_csv(raw) if item.isdigit()}


def get_telegram_token() -> str:
    return env("TELEGRAM_BOT_TOKEN") or (current_app.config.get("TELEGRAM_BOT_TOKEN") or "")


def email_config() -> dict | None:
    host = env("EMAIL_HOST") or env("EMAIL_SMTP_HOST")
    username = env("EMAIL_USERNAME")
    password = os.getenv("EMAIL_PASSWORD") or ""
    address = env("EMAIL_ADDRESS") or username
    if not (host and username and password and address):
        return None
    try:
        port = int(env("EMAIL_PORT") or "587")
        imap_port = int(env("EMAIL_IMAP_PORT") or "993")
    except ValueError:
        return None
    if not (1 <= port <= 65535 and 1 <= imap_port <= 65535):
        return None
    use_tls = env("EMAIL_USE_TLS", "true").lower() not in ("0", "false", "no", "off")
    return {
        "email_address": address,
        "display_name": env("EMAIL_DISPLAY_NAME") or "Nirmal Precision",
        "imap_host": env("EMAIL_IMAP_HOST") or host,
        "imap_port": imap_port,
        "smtp_host": env("EMAIL_SMTP_HOST") or host,
        "smtp_port": port,
        "username": username,
        "use_ssl": use_tls,
        "smtp_starttls": use_tls and port != 465,
        "provider": "server_config",
    }


def get_email_password() -> str:
    return os.getenv("EMAIL_PASSWORD") or ""


def email_configured() -> bool:
    return email_config() is not None


def _check(name: str) -> IntegrationCheck | None:
    return db.session.get(IntegrationCheck, name)


def record_check(name: str, result: dict) -> None:
    row = _check(name)
    if row is None:
        row = IntegrationCheck(name=name)
        db.session.add(row)
    row.last_attempt_at = utcnow()
    row.last_status = "ok" if result.get("ok") else "failed"
    row.last_message = clean_text(result.get("message") or "", 300)
    if result.get("ok"):
        row.last_success_at = utcnow()
    db.session.commit()


def reset_check(name: str, message: str = "") -> None:
    row = _check(name)
    if row is None:
        return
    row.last_status = "untested"
    row.last_message = clean_text(message, 300) or None
    row.last_attempt_at = None
    row.last_success_at = None
    db.session.commit()


def integration_status() -> dict:
    settings = get_settings()
    provider = (settings.search_provider or DEFAULT_SEARCH_PROVIDER).lower()
    provider_label = SEARCH_PROVIDER_LABELS.get(provider, provider)
    provider_key_env = SEARCH_PROVIDER_KEY_ENV.get(provider, "server API key")
    groq_key = bool(get_groq_key())
    search_key = bool(get_search_key(provider))
    telegram_token = bool(get_telegram_token())
    telegram_ids = allowed_telegram_ids()
    mailbox = email_configured()

    def item(key: str, label: str, configured: bool, detail: str) -> dict:
        check = _check(key)
        connected = bool(configured and check and check.last_status == "ok")
        return {
            "configured": configured,
            "connected": connected,
            "label": label,
            "detail": detail,
            "last_status": check.last_status if check else "untested",
            "last_message": check.last_message if check else "",
            "last_success_at": check.last_success_at if check else None,
            "last_attempt_at": check.last_attempt_at if check else None,
        }

    return {
        "groq": item(
            "groq", "Groq AI", groq_key,
            (get_groq_model() or "model auto-select") if groq_key else "server API key missing",
        ),
        "search": item(
            "search", "Search provider", search_key,
            f"{provider_label} selected · {provider_key_env} configured"
            if search_key else
            f"{provider_label} selected · {provider_key_env} missing on the server",
        ),
        "telegram": item(
            "telegram", "Telegram", telegram_token and bool(telegram_ids),
            f"{len(telegram_ids)} authorised user(s)" if telegram_ids else "no authorised users",
        ),
        "email": item(
            "email", "Business email", mailbox,
            "mailbox configured on the server" if mailbox else "server mailbox configuration incomplete",
        ),
    }


def required_config_status() -> list[dict]:
    rows = []
    for name, label, group, required in REQUIRED_CONFIG:
        present = is_present(name)
        rows.append({
            "name": name,
            "label": label,
            "group": group,
            "required": required,
            "present": present,
            "source": config_source(name),
        })
    return rows
