import logging
import os
from logging.handlers import RotatingFileHandler

from flask import Flask, jsonify, render_template, request
from flask_wtf.csrf import CSRFError

from .config import INSTANCE_DIR, Config
from .extensions import csrf, db, limiter


def _configure_logging(app: Flask):
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    log_path = INSTANCE_DIR / "app.log"
    handler = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    handler.setLevel(logging.INFO)
    app.logger.addHandler(handler)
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
            "script-src 'self' 'unsafe-inline'; frame-ancestors 'self'; base-uri 'self'; form-action 'self'",
        )
        return response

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
            counts["new_leads"] = Company.query.filter(Company.status == "new").count()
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
        from .models import UserSettings

        if db.session.get(UserSettings, 1) is None:
            db.session.add(UserSettings(id=1))
            db.session.commit()
        if not app.config.get("TESTING") and not os.getenv("ADMIN_PASSWORD"):
            auth._bootstrap_password()
        try:
            from .services.email_service import seed_from_env

            seed_from_env()
        except Exception:
            app.logger.exception("Could not seed the email account from environment variables")

    return app
