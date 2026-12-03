import re
from zoneinfo import ZoneInfo

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for

from ..extensions import db, limiter
from ..models import (
    DEFAULT_BUYER_CATEGORIES, DEFAULT_COUNTRIES, DEFAULT_KEYWORDS, EmailAccount, SearchJob, SourceRecord,
)
from ..services import groq_client
from ..services.discovery import run_daily_discovery
from ..services.email_service import sync_email_account, test_account
from ..services.scheduler_service import reschedule, scheduler_state
from ..services.search_provider import provider_status, test_provider
from ..services.settings_service import (
    SEARCH_PROVIDER_LABELS, get_settings, integration_status, record_check,
    required_config_status, reset_check,
)
from ..services.telegram_bot import test_connection as test_telegram
from ..utils import clean_text, utcnow
from .common import parse_int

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
        integrations=integration_status(),
        providers=provider_status(),
        config_status=required_config_status(),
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
    settings.updated_at = utcnow()
    db.session.commit()
    try:
        reschedule(current_app._get_current_object())
    except Exception:
        current_app.logger.exception("Could not reschedule daily discovery")
    flash("Discovery settings saved.", "success")
    return redirect(url_for("settings.index") + "#discovery")


@bp.post("/settings/search-provider")
@limiter.limit("20 per minute")
def save_search_provider():
    settings = get_settings()
    provider = clean_text(request.form.get("search_provider") or "", 20).lower()
    if provider not in SEARCH_PROVIDER_LABELS:
        flash("Choose Tavily Search or Brave Search.", "danger")
        return redirect(url_for("settings.index") + "#search")
    changed = settings.search_provider != provider
    settings.search_provider = provider
    settings.updated_at = utcnow()
    db.session.commit()
    if changed:
        reset_check("search", "Search provider changed; test the selected provider.")
    flash(f"Search provider set to {SEARCH_PROVIDER_LABELS[provider]}.", "success")
    return redirect(url_for("settings.index") + "#search")


@bp.post("/settings/daily-run")
@limiter.limit("3 per minute")
def run_now():
    status = provider_status()
    if not status["configured"]:
        flash(status["message"], "danger")
        return redirect(url_for("settings.index") + "#search")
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
    record_check("groq", result)
    return jsonify(result), (200 if result.get("ok") else 400)


@bp.post("/api/test/search")
@limiter.limit("10 per minute")
def test_search():
    result = test_provider(get_settings().search_provider)
    record_check("search", result)
    return jsonify(result), (200 if result.get("ok") else 400)


@bp.post("/api/test/telegram")
@limiter.limit("10 per minute")
def test_telegram_route():
    result = test_telegram()
    record_check("telegram", result)
    return jsonify(result), (200 if result.get("ok") else 400)


@bp.post("/api/test/email")
@limiter.limit("10 per minute")
def test_email():
    account = sync_email_account()
    if not account:
        result = {"ok": False, "message": "Business email is not configured on the server."}
    else:
        result = test_account(account)
        if not result.get("ok"):
            result["message"] = "Mailbox connection failed. Check the server-side email configuration."
        else:
            result["message"] = "Mailbox connected. Sending and reply import are available."
    record_check("email", result)
    return jsonify(result), (200 if result.get("ok") else 400)
