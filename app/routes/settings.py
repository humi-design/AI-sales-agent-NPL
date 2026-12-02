import re
from zoneinfo import ZoneInfo

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash

from ..auth import verify_login
from ..extensions import db, limiter
from ..models import (
    DEFAULT_BUYER_CATEGORIES, DEFAULT_COUNTRIES, DEFAULT_KEYWORDS, EmailAccount, SearchJob, SourceRecord,
)
from ..services import groq_client
from ..services.discovery import run_daily_discovery
from ..services.email_service import (
    PROVIDER_PRESETS, get_active_account, test_account, upsert_account,
)
from ..services.scheduler_service import reschedule, scheduler_state
from ..services.search_provider import PROVIDERS, test_provider
from ..services.settings_service import (
    clear_secret, get_settings, integration_status, secret_source, set_secret,
)
from ..services.telegram_bot import test_connection as test_telegram
from ..utils import clean_text, split_csv, utcnow
from .common import json_error, json_ok, parse_int

bp = Blueprint("settings", __name__)


def _lines(value: str) -> list[str]:
    if not value:
        return []
    parts = re.split(r"[\n,]+", value)
    return [clean_text(p, 160) for p in parts if clean_text(p, 160)]


@bp.get("/settings")
def index():
    settings = get_settings()
    account = EmailAccount.query.order_by(EmailAccount.updated_at.desc()).first()
    jobs = SearchJob.query.order_by(SearchJob.created_at.desc()).limit(6).all()
    errors = (
        SourceRecord.query.filter(SourceRecord.status == "error")
        .order_by(SourceRecord.fetched_at.desc()).limit(8).all()
    )
    return render_template(
        "settings.html",
        settings=settings,
        account=account,
        presets=PROVIDER_PRESETS,
        providers=list(PROVIDERS.keys()),
        integrations=integration_status(),
        secret_sources={
            "groq": secret_source("GROQ_API_KEY"),
            "search": secret_source("SEARCH_API_KEY"),
            "telegram_token": secret_source("TELEGRAM_BOT_TOKEN"),
            "telegram_users": secret_source("TELEGRAM_ALLOWED_USER_IDS"),
        },
        scheduler=scheduler_state(),
        jobs=jobs,
        errors=errors,
        countries=DEFAULT_COUNTRIES,
        categories=DEFAULT_BUYER_CATEGORIES,
        keywords=DEFAULT_KEYWORDS,
    )


@bp.post("/settings/general")
@limiter.limit("20 per minute")
def save_general():
    settings = get_settings()
    daily_time = (request.form.get("daily_time") or "08:30").strip()
    if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", daily_time):
        flash("Daily time must be in HH:MM 24-hour format.", "danger")
        return redirect(url_for("settings.index") + "#discovery")
    timezone = (request.form.get("timezone") or "Asia/Kolkata").strip()
    try:
        ZoneInfo(timezone)
    except Exception:
        flash("Unknown timezone. Use an IANA name such as Asia/Kolkata or Europe/Berlin.", "danger")
        return redirect(url_for("settings.index") + "#discovery")
    provider = (request.form.get("search_provider") or "firecrawl").strip().lower()
    if provider not in PROVIDERS:
        flash("Unknown search provider.", "danger")
        return redirect(url_for("settings.index") + "#search")

    countries = [c for c in request.form.getlist("countries") if c.strip()]
    if not countries:
        countries = _lines(request.form.get("countries_text", "")) or list(DEFAULT_COUNTRIES)
    settings.daily_enabled = request.form.get("daily_enabled") == "on"
    settings.daily_time = daily_time
    settings.timezone = timezone
    settings.target_countries = countries[:20]
    settings.buyer_categories = (_lines(request.form.get("buyer_categories", "")) or list(DEFAULT_BUYER_CATEGORIES))[:20]
    settings.product_keywords = (_lines(request.form.get("product_keywords", "")) or list(DEFAULT_KEYWORDS))[:30]
    settings.max_new_per_day = parse_int(request.form.get("max_new_per_day"), 15, 1, 50)
    settings.max_results_per_query = parse_int(request.form.get("max_results_per_query"), 6, 2, 10)
    settings.search_provider = provider
    settings.updated_at = utcnow()
    db.session.commit()
    try:
        reschedule(current_app._get_current_object())
    except Exception:
        current_app.logger.exception("Could not reschedule daily discovery")
    flash("Discovery settings saved.", "success")
    return redirect(url_for("settings.index") + "#discovery")


@bp.post("/settings/secrets")
@limiter.limit("20 per minute")
def save_secrets():
    settings = get_settings()
    updates = {
        "GROQ_API_KEY": request.form.get("groq_api_key", "").strip(),
        "SEARCH_API_KEY": request.form.get("search_api_key", "").strip(),
        "TELEGRAM_BOT_TOKEN": request.form.get("telegram_bot_token", "").strip(),
        "TELEGRAM_ALLOWED_USER_IDS": request.form.get("telegram_allowed_user_ids", "").strip(),
    }
    clears = {
        "GROQ_API_KEY": request.form.get("clear_groq") == "on",
        "SEARCH_API_KEY": request.form.get("clear_search") == "on",
        "TELEGRAM_BOT_TOKEN": request.form.get("clear_telegram") == "on",
        "TELEGRAM_ALLOWED_USER_IDS": request.form.get("clear_telegram_users") == "on",
    }
    if updates["TELEGRAM_ALLOWED_USER_IDS"] and not re.match(r"^[\d,\s]+$", updates["TELEGRAM_ALLOWED_USER_IDS"]):
        flash("Telegram user IDs must be numeric, separated by commas.", "danger")
        return redirect(url_for("settings.index") + "#telegram")
    saved = []
    for name, value in updates.items():
        if value:
            set_secret(name, value)
            saved.append(name)
        elif clears[name]:
            clear_secret(name)
            saved.append(f"cleared {name}")
    model = (request.form.get("groq_model") or "").strip()
    settings.groq_model = model or None
    db.session.commit()
    try:
        from ..services.telegram_bot import start_polling, stop_polling
        from ..services.settings_service import get_secret

        if get_secret("TELEGRAM_BOT_TOKEN"):
            start_polling(current_app._get_current_object())
        else:
            stop_polling()
    except Exception:
        current_app.logger.exception("Could not start Telegram polling after settings change")
    if saved:
        flash("Saved: " + ", ".join(saved) + ". Stored values are never displayed again.", "success")
    else:
        flash("No new secret values were provided.", "info")
    return redirect(url_for("settings.index") + "#integrations")


@bp.post("/settings/email")
@limiter.limit("15 per minute")
def save_email():
    data = {
        "provider": request.form.get("provider"),
        "email_address": request.form.get("email_address"),
        "display_name": request.form.get("display_name"),
        "imap_host": request.form.get("imap_host"),
        "imap_port": request.form.get("imap_port"),
        "smtp_host": request.form.get("smtp_host"),
        "smtp_port": request.form.get("smtp_port"),
        "username": request.form.get("username"),
        "auth_method": request.form.get("auth_method"),
        "use_ssl": request.form.get("use_ssl") == "on",
        "smtp_starttls": request.form.get("smtp_starttls") == "on",
    }
    password = request.form.get("password") or None
    account, message = upsert_account(data, password)
    if not account:
        flash(message, "danger")
        return redirect(url_for("settings.index") + "#email")
    if request.form.get("clear_password") == "on":
        account.password_encrypted = None
        account.is_active = False
        db.session.commit()
        flash("Stored email password removed.", "info")
        return redirect(url_for("settings.index") + "#email")
    if request.form.get("test_after_save") == "on" and account.password_encrypted:
        result = test_account(account)
        flash(
            f"IMAP: {result['imap']['message']} | SMTP: {result['smtp']['message']}",
            "success" if result["ok"] else "warning",
        )
        return redirect(url_for("settings.index") + "#email")
    flash(message, "success")
    return redirect(url_for("settings.index") + "#email")


@bp.post("/settings/password")
@limiter.limit("10 per minute")
def change_password():
    current = request.form.get("current_password") or ""
    new = request.form.get("new_password") or ""
    confirm = request.form.get("confirm_password") or ""
    if not verify_login(session.get("user", ""), current):
        flash("Current password is incorrect.", "danger")
        return redirect(url_for("settings.index") + "#security")
    if len(new) < 10:
        flash("New password must be at least 10 characters.", "danger")
        return redirect(url_for("settings.index") + "#security")
    if new != confirm:
        flash("New passwords do not match.", "danger")
        return redirect(url_for("settings.index") + "#security")
    settings = get_settings()
    settings.admin_password_hash = generate_password_hash(new)
    db.session.commit()
    if current_app.config.get("ADMIN_PASSWORD"):
        flash(
            "Password hash updated, but ADMIN_PASSWORD in .env overrides it. Remove that variable to use the new password.",
            "warning",
        )
    else:
        flash("Dashboard password updated.", "success")
    return redirect(url_for("settings.index") + "#security")


@bp.post("/settings/daily-run")
@limiter.limit("3 per minute")
def run_now():
    job_id = run_daily_discovery(current_app._get_current_object())
    if not job_id:
        flash("Enable daily discovery before running it.", "warning")
    else:
        flash("Daily discovery started in the background. Results will appear on the dashboard and in Telegram.", "success")
    return redirect(url_for("settings.index") + "#discovery")


@bp.post("/api/test/groq")
@limiter.limit("10 per minute")
def test_groq():
    result = groq_client.test_connection()
    return jsonify(result), (200 if result.get("ok") else 400)


@bp.post("/api/test/search")
@limiter.limit("10 per minute")
def test_search():
    result = test_provider()
    return jsonify(result), (200 if result.get("ok") else 400)


@bp.post("/api/test/telegram")
@limiter.limit("10 per minute")
def test_telegram_route():
    result = test_telegram()
    return jsonify(result), (200 if result.get("ok") else 400)


@bp.post("/api/test/email")
@limiter.limit("10 per minute")
def test_email():
    account = get_active_account() or EmailAccount.query.order_by(EmailAccount.updated_at.desc()).first()
    if not account:
        return json_error("Save an email account first.", 400)
    result = test_account(account)
    return jsonify(result), (200 if result.get("ok") else 400)


@bp.get("/api/groq/models")
@limiter.limit("10 per minute")
def groq_models():
    if not groq_client.is_configured():
        return json_error("Groq API key is not configured.", 400)
    try:
        models = groq_client.list_models()
    except Exception as exc:
        return json_error(str(exc), 400)
    return json_ok({"models": models})
