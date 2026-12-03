from __future__ import annotations
import logging
from logging.handlers import RotatingFileHandler

from flask import Flask, jsonify, render_template, request
from flask_wtf.csrf import CSRFError

from .config import INSTANCE_DIR, Config
from .extensions import csrf, db, limiter


def _ensure_schema_columns(app: Flask):
    """Additive migrations for databases created before a column was introduced."""
    from sqlalchemy import inspect, text

    additions = {
        "companies": {
            "purchasing_requirements": "TEXT",
            "product_compatibility": "TEXT",
            "verification_status": "VARCHAR(30) DEFAULT 'unverified'",
            "country_evidence": "TEXT",
            "buyer_status": "VARCHAR(30) DEFAULT 'unverified'",
            "buyer_status_reason": "TEXT",
            "source_type": "VARCHAR(30) DEFAULT 'company'",
            "verified_at": "DATETIME",
        },
        "search_jobs": {
            "max_companies": "INTEGER DEFAULT 15",
            "queries_total": "INTEGER DEFAULT 0",
            "queries_completed": "INTEGER DEFAULT 0",
            "directories_found": "INTEGER DEFAULT 0",
            "data_platforms_found": "INTEGER DEFAULT 0",
            "company_sites_found": "INTEGER DEFAULT 0",
            "companies_researched": "INTEGER DEFAULT 0",
            "verified_companies": "INTEGER DEFAULT 0",
            "qualified_buyers": "INTEGER DEFAULT 0",
            "duplicates_removed": "INTEGER DEFAULT 0",
            "current_stage": "VARCHAR(40) DEFAULT 'queued'",
            "current_query": "TEXT",
            "current_company": "VARCHAR(255)",
            "stage_state": "TEXT",
            "cancel_requested": "BOOLEAN DEFAULT 0",
        },
        "search_results": {
            "source_type": "VARCHAR(30) DEFAULT 'company'",
            "target_country": "VARCHAR(120)",
            "verification_status": "VARCHAR(30) DEFAULT 'unverified'",
            "buyer_status": "VARCHAR(30) DEFAULT 'unverified'",
        },
        "email_messages": {
            "classification": "VARCHAR(40)",
            "classification_summary": "TEXT",
        },
    }
    try:
        inspector = inspect(db.engine)
        tables = set(inspector.get_table_names())
        for table, columns in additions.items():
            if table not in tables:
                continue
            existing = {item["name"] for item in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name in existing:
                    continue
                db.session.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                db.session.commit()
                app.logger.info("Added database column %s.%s", table, name)
    except Exception:
        db.session.rollback()
        app.logger.exception("Could not apply additive database migrations")


def _purge_legacy_secret_storage(app: Flask):
    """Remove columns/tables that older versions used to store encrypted secrets."""
    from sqlalchemy import inspect, text

    try:
        inspector = inspect(db.engine)
        tables = set(inspector.get_table_names())
        if "secrets" in tables:
            db.session.execute(text("DROP TABLE IF EXISTS secrets"))
            db.session.commit()
        for table, column in (
            ("email_accounts", "password_encrypted"),
            ("user_settings", "admin_password_hash"),
        ):
            if table not in tables:
                continue
            columns = {item["name"] for item in inspector.get_columns(table)}
            if column not in columns:
                continue
            db.session.execute(text(f"UPDATE {table} SET {column} = NULL"))
            db.session.commit()
            try:
                db.session.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))
                db.session.commit()
            except Exception:
                db.session.rollback()
                app.logger.warning(
                    "Legacy secret column %s.%s was cleared but could not be dropped; "
                    "remove it with a database migration.", table, column,
                )
    except Exception:
        db.session.rollback()
        app.logger.exception("Could not purge legacy secret storage")


def _harden_private_files(app: Flask):
    from pathlib import Path

    try:
        INSTANCE_DIR.chmod(0o700)
    except OSError:
        pass
    candidates = [INSTANCE_DIR / "app.log", INSTANCE_DIR / "secret_key"]
    uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
    if uri.startswith("sqlite:///"):
        candidates.append(Path(uri[len("sqlite:///"):]))
    for path in candidates:
        if path.exists():
            try:
                path.chmod(0o600)
            except OSError:
                pass


def _configure_logging(app: Flask):
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    log_path = INSTANCE_DIR / "app.log"
    handler = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    handler.setLevel(logging.INFO)
    app.logger.addHandler(handler)
    try:
        log_path.chmod(0o600)
    except OSError:
        pass
    app.logger.setLevel(logging.INFO)
    if not app.config.get("TESTING"):
        stream = logging.StreamHandler()
        stream.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
        app.logger.addHandler(stream)


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_path=str(INSTANCE_DIR), instance_relative_config=False)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    _configure_logging(app)
    db.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)

    from . import auth
    from .routes import activity, buyers, companies, dashboard, emails, pipeline, settings

    app.register_blueprint(auth.bp)
    app.register_blueprint(dashboard.bp)
    app.register_blueprint(buyers.bp)
    app.register_blueprint(companies.bp)
    app.register_blueprint(emails.bp)
    app.register_blueprint(pipeline.bp)
    app.register_blueprint(activity.bp)
    app.register_blueprint(settings.bp)

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; object-src 'none'; frame-ancestors 'self'; base-uri 'self'; form-action 'self'",
        )
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if app.config.get("SESSION_COOKIE_SECURE"):
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.template_filter("safe_url")
    def safe_url_filter(value):
        from .services.url_guard import safe_http_url
        return safe_http_url(value or "")

    @app.context_processor
    def inject_globals():
        from flask import session

        from .models import Company, EmailDraft, FollowUp
        from .services.settings_service import get_settings, integration_status
        from .services.telegram_bot import public_url
        from .utils import utcnow

        counts = {"drafts": 0, "followups": 0, "new_leads": 0}
        if session.get("user"):
            counts["drafts"] = EmailDraft.query.filter(EmailDraft.status.in_(["draft", "approved"])).count()
            counts["followups"] = FollowUp.query.filter(
                FollowUp.done.is_(False), FollowUp.due_date <= utcnow().date()
            ).count()
            counts["new_leads"] = Company.query.filter(
                Company.status == "new", Company.verification_status == "verified"
            ).count()
        return {
            "nav_counts": counts,
            "current_user": session.get("user"),
            "integrations": integration_status() if session.get("user") else {},
            "app_settings": get_settings() if session.get("user") else None,
            "app_base_url": public_url(),
            "current_year": utcnow().year,
        }

    @app.errorhandler(CSRFError)
    def handle_csrf(error):
        if request.path.startswith("/api/") or request.is_json:
            return jsonify({"ok": False, "error": "CSRF token missing or invalid. Refresh the page and retry."}), 400
        return render_template("error.html", code=400, message="Security token expired. Please go back and try again."), 400

    @app.errorhandler(404)
    def not_found(error):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Not found"}), 404
        return render_template("error.html", code=404, message="That page does not exist."), 404

    @app.errorhandler(429)
    def rate_limited(error):
        if request.path.startswith("/api/") or request.is_json:
            return jsonify({"ok": False, "error": "Too many requests. Please wait a moment and try again."}), 429
        return render_template("error.html", code=429, message="Too many requests. Please wait a moment."), 429

    @app.errorhandler(500)
    def server_error(error):
        app.logger.exception("Unhandled server error")
        if request.path.startswith("/api/") or request.is_json:
            return jsonify({"ok": False, "error": "Internal server error. Check the application log."}), 500
        return render_template("error.html", code=500, message="Something went wrong. Check the application log."), 500

    with app.app_context():
        db.create_all()
        _ensure_schema_columns(app)
        _purge_legacy_secret_storage(app)
        _harden_private_files(app)
        from .models import UserSettings

        from .services.search_provider import (
            DEFAULT_SEARCH_PROVIDER, SUPPORTED_PROVIDER_NAMES,
        )
        from .services.settings_service import get_settings

        new_settings = db.session.get(UserSettings, 1) is None
        if new_settings:
            db.session.add(UserSettings(id=1))
            db.session.commit()

        settings = get_settings()
        configured = (app.config.get("SEARCH_PROVIDER") or "").strip().lower()
        if new_settings:
            settings.search_provider = (
                configured if configured in SUPPORTED_PROVIDER_NAMES
                else DEFAULT_SEARCH_PROVIDER
            )
            db.session.commit()
        elif settings.search_provider not in SUPPORTED_PROVIDER_NAMES:
            settings.search_provider = (
                configured if configured in SUPPORTED_PROVIDER_NAMES
                else DEFAULT_SEARCH_PROVIDER
            )
            db.session.commit()
        if not app.config.get("ADMIN_PASSWORD_HASH") and not app.config.get("ADMIN_PASSWORD"):
            app.logger.error(
                "Administrator login is not configured. Set ADMIN_PASSWORD_HASH "
                "(preferred) or ADMIN_PASSWORD in the server configuration."
            )
        try:
            from .services.email_service import sync_email_account

            sync_email_account()
        except Exception:
            app.logger.exception("Could not sync the mailbox configuration from the server")

    return app
