import os
import secrets
from pathlib import Path

from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR_NAMES = {"public_html", "public", "www", "htdocs", "webroot", "wwwroot"}

# Tracks where a configuration key came from without ever retaining a second copy.
CONFIG_SOURCES: dict[str, str] = {}
_OS_ENV_KEYS = set(os.environ)


def _is_public_path(path: Path) -> bool:
    return any(part.lower() in PUBLIC_DIR_NAMES for part in path.parts)


def _assert_private(path: Path, label: str) -> None:
    if _is_public_path(path):
        raise RuntimeError(
            f"{label} resolves inside a public web directory ({path}). "
            "Move the application, database, logs and private configuration outside public_html."
        )


def _load_file(path: Path, source: str) -> None:
    path = path.expanduser()
    if not path.is_absolute():
        path = BASE_DIR / path
    path = path.resolve()
    if not path.exists():
        return
    _assert_private(path, source)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    for key, value in dotenv_values(path).items():
        if value is None or key in _OS_ENV_KEYS:
            continue
        os.environ[key] = value
        CONFIG_SOURCES[key] = source


_assert_private(BASE_DIR, "Application root")

INSTANCE_DIR = Path(os.getenv("DATA_DIR") or (BASE_DIR / "instance")).expanduser()
if not INSTANCE_DIR.is_absolute():
    INSTANCE_DIR = BASE_DIR / INSTANCE_DIR
INSTANCE_DIR = INSTANCE_DIR.resolve()
_assert_private(INSTANCE_DIR, "DATA_DIR/instance")
INSTANCE_DIR.mkdir(parents=True, exist_ok=True)

# Local development file first; the private file may override it. Real OS
# environment variables always win over both files.
_load_file(BASE_DIR / ".env", "local .env")
_secrets_file = Path(os.getenv("NIRMAL_SECRETS_FILE") or (INSTANCE_DIR / "secrets.env")).expanduser()
if not _secrets_file.is_absolute():
    _secrets_file = BASE_DIR / _secrets_file
_load_file(_secrets_file, "private configuration file")


def _persistent_secret() -> str:
    env_secret = os.getenv("SECRET_KEY")
    if env_secret:
        CONFIG_SOURCES.setdefault("SECRET_KEY", "environment")
        return env_secret
    path = (INSTANCE_DIR / "secret_key").resolve()
    _assert_private(path, "Flask secret key")
    if path.exists():
        value = path.read_text().strip()
    else:
        value = secrets.token_urlsafe(48)
        path.write_text(value)
        try:
            path.chmod(0o600)
        except OSError:
            pass
    CONFIG_SOURCES["SECRET_KEY"] = "generated private file"
    return value


def _database_uri() -> str:
    uri = os.getenv("DATABASE_URL", "sqlite:///instance/nirmal.db")
    if uri.startswith("sqlite:///"):
        raw = uri.replace("sqlite:///", "", 1)
        path = Path(raw)
        if not path.is_absolute():
            path = BASE_DIR / raw
        path = path.resolve()
        _assert_private(path, "SQLite database")
        path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{path}"
    return uri


class Config:
    SECRET_KEY = _persistent_secret()
    SQLALCHEMY_DATABASE_URI = _database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD_HASH = os.getenv("ADMIN_PASSWORD_HASH", "")
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
    GROQ_MODEL = os.getenv("GROQ_MODEL", "")

    SEARCH_PROVIDER = (os.getenv("SEARCH_PROVIDER", "tavily") or "tavily").strip().lower()
    TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
    BRAVE_API_KEY = os.getenv("BRAVE_API_KEY", "")

    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_ALLOWED_USER_IDS = os.getenv("TELEGRAM_ALLOWED_USER_IDS", "")
    DISABLE_TELEGRAM_POLLING = os.getenv("DISABLE_TELEGRAM_POLLING", "0") == "1"
    TELEGRAM_AUTO_DELETE_WEBHOOK = os.getenv("TELEGRAM_AUTO_DELETE_WEBHOOK", "1") == "1"

    SCHEDULER_TIMEZONE = os.getenv("SCHEDULER_TIMEZONE", "Asia/Kolkata")
    DISABLE_BACKGROUND_JOBS = os.getenv("DISABLE_BACKGROUND_JOBS", "0") == "1"

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "0") == "1"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 12
    WTF_CSRF_TIME_LIMIT = None
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024

    RATELIMIT_STORAGE_URI = os.getenv("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_DEFAULT = "400 per hour"
    RATELIMIT_HEADERS_ENABLED = True

    LOG_DIR = INSTANCE_DIR
    PRIVATE_CONFIG_LOADED = _secrets_file.exists()
