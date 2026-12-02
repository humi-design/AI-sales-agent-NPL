import os

from flask import current_app

from ..extensions import db
from ..models import EmailAccount, Secret, UserSettings
from ..utils import split_csv
from .crypto import decrypt_value, encrypt_value

SECRET_ENV_MAP = {
    "GROQ_API_KEY": "GROQ_API_KEY",
    "SEARCH_API_KEY": "SEARCH_API_KEY",
    "TELEGRAM_BOT_TOKEN": "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_ALLOWED_USER_IDS": "TELEGRAM_ALLOWED_USER_IDS",
}

PROVIDER_KEY_ENV = {
    "firecrawl": "FIRECRAWL_API_KEY",
    "brave": "BRAVE_API_KEY",
    "serpapi": "SERPAPI_API_KEY",
    "tavily": "TAVILY_API_KEY",
}


def get_settings() -> UserSettings:
    settings = db.session.get(UserSettings, 1)
    if settings is None:
        settings = UserSettings(id=1)
        db.session.add(settings)
        db.session.commit()
    return settings


def get_secret(name: str) -> str:
    stored = Secret.query.filter_by(name=name).first()
    if stored:
        value = decrypt_value(stored.value_encrypted)
        if value:
            return value
    env_name = SECRET_ENV_MAP.get(name, name)
    return (os.getenv(env_name) or "").strip()


def set_secret(name: str, value: str) -> None:
    stored = Secret.query.filter_by(name=name).first()
    if not stored:
        stored = Secret(name=name)
        db.session.add(stored)
    stored.value_encrypted = encrypt_value(value or "")
    db.session.commit()


def clear_secret(name: str) -> None:
    stored = Secret.query.filter_by(name=name).first()
    if stored:
        db.session.delete(stored)
        db.session.commit()


def secret_source(name: str) -> str:
    stored = Secret.query.filter_by(name=name).first()
    if stored and decrypt_value(stored.value_encrypted):
        return "settings"
    if (os.getenv(SECRET_ENV_MAP.get(name, name)) or "").strip():
        return "environment"
    if name == "SEARCH_API_KEY":
        provider = (get_settings().search_provider or "firecrawl").lower()
        if (os.getenv(PROVIDER_KEY_ENV.get(provider, "")) or "").strip():
            return "environment"
    return "none"


def get_search_key(provider: str | None = None) -> str:
    provider = (provider or get_settings().search_provider or "firecrawl").lower()
    specific = (os.getenv(PROVIDER_KEY_ENV.get(provider, ""), "") or "").strip()
    return get_secret("SEARCH_API_KEY") or specific


def get_groq_key() -> str:
    return get_secret("GROQ_API_KEY") or current_app.config.get("GROQ_API_KEY", "")


def get_groq_model() -> str:
    settings = get_settings()
    return (settings.groq_model or current_app.config.get("GROQ_MODEL") or "").strip()


def allowed_telegram_ids() -> set[str]:
    raw = get_secret("TELEGRAM_ALLOWED_USER_IDS")
    return {item for item in split_csv(raw) if item}


def integration_status() -> dict:
    settings = get_settings()
    groq_key = bool(get_groq_key())
    search_key = bool(get_search_key(settings.search_provider))
    telegram_token = bool(get_secret("TELEGRAM_BOT_TOKEN"))
    telegram_ids = allowed_telegram_ids()
    account = EmailAccount.query.filter_by(is_active=True).first()
    email_ok = bool(account and account.password_encrypted and account.last_test_status == "ok")

    return {
        "groq": {
            "configured": groq_key,
            "label": "Groq AI",
            "detail": get_groq_model() or "model auto-select",
            "source": secret_source("GROQ_API_KEY"),
        },
        "search": {
            "configured": search_key,
            "label": f"Search ({settings.search_provider})",
            "detail": settings.search_provider,
            "source": secret_source("SEARCH_API_KEY"),
        },
        "telegram": {
            "configured": telegram_token and bool(telegram_ids),
            "label": "Telegram",
            "detail": f"{len(telegram_ids)} authorised user(s)" if telegram_ids else "no authorised users",
            "source": secret_source("TELEGRAM_BOT_TOKEN"),
        },
        "email": {
            "configured": email_ok,
            "label": "Business email",
            "detail": account.email_address if account else "not connected",
            "source": "settings" if account else "none",
        },
    }
