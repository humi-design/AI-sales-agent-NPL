import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+|00)\s?\d[\d\s().\-/]{7,18}\d")

BLOCKED_DOMAINS = {
    "wikipedia.org", "facebook.com", "twitter.com", "x.com", "instagram.com",
    "youtube.com", "pinterest.com", "tiktok.com", "reddit.com", "quora.com",
    "linkedin.com", "crunchbase.com", "bloomberg.com", "amazon.com", "ebay.com",
    "alibaba.com", "aliexpress.com", "indiamart.com", "globalsources.com",
    "made-in-china.com", "tradeindia.com", "thomasnet.com", "europages.com",
    "kompass.com", "dnb.com", "zoominfo.com", "apollo.io", "yellowpages.com",
    "indeed.com", "glassdoor.com", "github.com", "medium.com", "blogspot.com",
    "wordpress.com", "wixsite.com", "google.com", "bing.com", "yahoo.com",
    "duckduckgo.com", "trustpilot.com", "yelp.com", "opencorporates.com",
    "northdata.com", "unternehmensregister.de", "companyhouse.de",
    "federalregister.gov", "gov.uk", "europa.eu", "eurostat.ec.europa.eu",
    "wto.org", "oec.world", "importgenius.com", "panjiva.com",
}

FREE_MAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com",
    "live.com", "aol.com", "icloud.com", "gmx.de", "web.de", "t-online.de",
    "mail.ru", "yandex.ru", "protonmail.com", "proton.me",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def normalize_domain(value: str) -> str:
    """Return a lowercase registrable host without www, or '' if unusable."""
    if not value:
        return ""
    value = value.strip().lower()
    if "://" not in value:
        value = "http://" + value
    try:
        host = urlparse(value).hostname or ""
    except ValueError:
        return ""
    host = host.lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host:
        return ""
    if host in BLOCKED_DOMAINS:
        return ""
    if any(host.endswith("." + d) for d in BLOCKED_DOMAINS):
        return ""
    return host


def is_blocked_domain(domain: str) -> bool:
    return not normalize_domain(domain)


def domain_from_url(url: str) -> str:
    return normalize_domain(url)


def dedupe_key(domain: str, name: str, country: str = "") -> str:
    if domain:
        return f"domain:{domain}"
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    cslug = re.sub(r"[^a-z0-9]+", "-", (country or "").lower()).strip("-")
    return f"name:{slug}|{cslug}"


def extract_emails(text: str) -> list[str]:
    found = []
    for raw in EMAIL_RE.findall(text or ""):
        email = raw.lower().strip(".")
        if email.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")):
            continue
        if email not in found:
            found.append(email)
    return found


def extract_phones(text: str) -> list[str]:
    found = []
    for raw in PHONE_RE.findall(text or ""):
        phone = re.sub(r"\s+", " ", raw).strip()
        digits = re.sub(r"\D", "", phone)
        if 8 <= len(digits) <= 16 and phone not in found:
            found.append(phone)
    return found[:5]


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "•" * len(value)
    return f"{value[:3]}{'•' * 8}{value[-3:]}"


def safe_json_loads(value, default=None):
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return default


def clean_text(value: str, limit: int = 0) -> str:
    value = re.sub(r"\s+", " ", (value or "")).strip()
    if limit and len(value) > limit:
        return value[: limit - 1].rstrip() + "…"
    return value


def split_csv(value: str) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [part.strip() for part in str(value).split(",") if part.strip()]
