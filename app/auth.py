import hmac
import secrets

from flask import Blueprint, current_app, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db, limiter
from .models import UserSettings
from .services.settings_service import get_settings

bp = Blueprint("auth", __name__)

PUBLIC_ENDPOINTS = {"auth.login", "auth.health", "static"}


def _bootstrap_password():
    settings = get_settings()
    if settings.admin_password_hash:
        return
    generated = secrets.token_urlsafe(12)
    settings.admin_password_hash = generate_password_hash(generated)
    db.session.commit()
    current_app.logger.warning(
        "No ADMIN_PASSWORD set and no stored password found. Generated dashboard password: %s "
        "(store it safely; it is not shown again)", generated
    )
    print(f"\n=== Nirmal AI Sales Assistant initial login ===\nusername: {current_app.config['ADMIN_USERNAME']}\npassword: {generated}\n================================================\n", flush=True)


def verify_login(username: str, password: str) -> bool:
    expected_user = current_app.config.get("ADMIN_USERNAME", "admin")
    if not hmac.compare_digest((username or "").strip(), expected_user):
        return False
    env_password = current_app.config.get("ADMIN_PASSWORD") or ""
    if env_password:
        return hmac.compare_digest(password or "", env_password)
    settings = get_settings()
    if settings.admin_password_hash:
        return check_password_hash(settings.admin_password_hash, password or "")
    _bootstrap_password()
    settings = get_settings()
    return check_password_hash(settings.admin_password_hash, password or "")


@bp.before_app_request
def require_login():
    endpoint = request.endpoint or ""
    if endpoint in PUBLIC_ENDPOINTS or endpoint.startswith("static"):
        return None
    if session.get("user"):
        return None
    if request.path.startswith("/api/"):
        return {"error": "Authentication required"}, 401
    return redirect(url_for("auth.login", next=request.path))


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    error = None
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if verify_login(username, password):
            session.clear()
            session["user"] = username.strip()
            session.permanent = True
            target = request.form.get("next") or url_for("dashboard.index")
            if not target.startswith("/") or target.startswith("//"):
                target = url_for("dashboard.index")
            return redirect(target)
        error = "Invalid username or password."
        current_app.logger.warning("Failed login attempt for username=%s from %s", username[:40], request.remote_addr)
    return render_template("login.html", error=error, next=request.args.get("next", ""))


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


@bp.get("/health")
def health():
    return {"status": "ok"}
