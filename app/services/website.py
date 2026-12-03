from __future__ import annotations
import re
import time
import urllib.robotparser as robotparser
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from ..utils import clean_text, extract_emails, extract_phones, normalize_domain
from .url_guard import check_public_url

USER_AGENT = (
    "NirmalBuyerResearchBot/1.0 (+https://nirmalprecision.com; business research; "
    "contact sales@nirmalprecision.com)"
)
MAX_BYTES = 1_500_000
REQUEST_TIMEOUT = (10, 18)
MAX_TEXT = 18_000

_ROBOTS_CACHE: dict[str, tuple[float, robotparser.RobotFileParser | None]] = {}
_LAST_FETCH = {"at": 0.0}

TLD_COUNTRIES = {
    "de": "Germany", "it": "Italy", "fr": "France", "pl": "Poland", "nl": "Netherlands",
    "uk": "United Kingdom", "us": "United States", "ca": "Canada", "at": "Austria",
    "ch": "Switzerland", "be": "Belgium", "es": "Spain", "se": "Sweden",
    "dk": "Denmark", "fi": "Finland", "no": "Norway", "cz": "Czechia",
    "pt": "Portugal", "ie": "Ireland", "in": "India",
}

COUNTRY_NAMES = [
    "Germany", "Italy", "France", "Poland", "Netherlands", "United Kingdom",
    "United States", "Canada", "Austria", "Switzerland", "Belgium", "Spain",
    "Sweden", "Denmark", "Finland", "Norway", "Czechia", "Portugal", "Ireland",
]

CONTACT_HINTS = ("contact", "kontakt", "contatti", "contacto", "contact-us", "impressum", "about", "company", "chi-siamo", "uber-uns")
PRODUCT_HINTS = ("product", "produkt", "produit", "prodott", "catalog", "katalog", "range", "sortiment", "shop")


def _throttle():
    elapsed = time.time() - _LAST_FETCH["at"]
    if elapsed < 1.0:
        time.sleep(1.0 - elapsed)
    _LAST_FETCH["at"] = time.time()


class UnsafeDestination(Exception):
    pass


def _http_get(url: str, timeout, headers: dict, stream: bool = False):
    current = url
    for _ in range(4):
        allowed, reason = check_public_url(current)
        if not allowed:
            raise UnsafeDestination(reason)
        response = requests.get(
            current, timeout=timeout, headers=headers, allow_redirects=False, stream=stream
        )
        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("Location")
            response.close()
            if not location:
                raise UnsafeDestination("redirect without a destination")
            current = urljoin(current, location)
            continue
        return response
    raise UnsafeDestination("too many redirects")


def _robots_for(base_url: str) -> robotparser.RobotFileParser | None:
    netloc = urlparse(base_url).netloc.lower()
    now = time.time()
    cached = _ROBOTS_CACHE.get(netloc)
    if cached and cached[0] > now:
        return cached[1]
    parser = robotparser.RobotFileParser()
    parser.set_url(f"{urlparse(base_url).scheme}://{netloc}/robots.txt")
    try:
        response = _http_get(parser.url, 6, {"User-Agent": USER_AGENT})
        try:
            if response.status_code == 200:
                parser.parse(response.text.splitlines())
            elif response.status_code in (401, 403):
                parser.parse(["User-agent: *", "Disallow: /"])
            else:
                parser.parse(["User-agent: *", "Allow: /"])
        finally:
            response.close()
    except (requests.RequestException, UnsafeDestination):
        parser = None
    _ROBOTS_CACHE[netloc] = (now + 3600, parser)
    return parser


def fetch_page(url: str) -> dict:
    allowed, _reason = check_public_url(url)
    if not allowed:
        return {"ok": False, "error": "Blocked: URL is not a public HTTP/HTTPS destination.", "status": None, "url": url}
    robots = _robots_for(url)
    if robots is not None and not robots.can_fetch(USER_AGENT, url):
        return {"ok": False, "error": "Blocked by robots.txt", "status": None, "url": url, "robots_blocked": True}
    _throttle()
    try:
        response = _http_get(
            url, REQUEST_TIMEOUT,
            {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            stream=True,
        )
    except UnsafeDestination:
        return {"ok": False, "error": "Blocked: URL redirects to a non-public destination.", "status": None, "url": url}
    except requests.RequestException as exc:
        return {"ok": False, "error": f"Request failed: {type(exc).__name__}", "status": None, "url": url}
    try:
        content_type = (response.headers.get("Content-Type") or "").lower()
        if response.status_code >= 400:
            return {"ok": False, "error": f"HTTP {response.status_code}", "status": response.status_code, "url": url}
        if content_type and "html" not in content_type and "xml" not in content_type:
            return {"ok": False, "error": f"Unsupported content type: {content_type[:60]}", "status": response.status_code, "url": url}
        chunks, total = [], 0
        for chunk in response.iter_content(chunk_size=65536):
            if not chunk:
                continue
            chunks.append(chunk)
            total += len(chunk)
            if total >= MAX_BYTES:
                break
        raw = b"".join(chunks)
        encoding = response.encoding or "utf-8"
        try:
            html = raw.decode(encoding, errors="replace")
        except LookupError:
            html = raw.decode("utf-8", errors="replace")
        return {
            "ok": True,
            "status": response.status_code,
            "url": response.url,
            "html": html,
            "error": None,
        }
    finally:
        response.close()


def _clean_title(title: str, site_name: str) -> str:
    title = clean_text(title)
    for sep in (" | ", " – ", " - ", " — ", " :: "):
        if sep in title:
            parts = [p.strip() for p in title.split(sep) if p.strip()]
            if parts:
                return parts[0][:200]
    return (title or site_name)[:200]


def parse_page(html: str, url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "template"]):
        tag.decompose()

    site_name = ""
    og_site = soup.find("meta", property="og:site_name")
    if og_site and og_site.get("content"):
        site_name = clean_text(og_site["content"])

    title = ""
    if soup.title and soup.title.string:
        title = _clean_title(soup.title.string, site_name)

    description = ""
    for attrs in ({"name": "description"}, {"property": "og:description"}):
        meta = soup.find("meta", attrs=attrs)
        if meta and meta.get("content"):
            description = clean_text(meta["content"], 600)
            break

    body = soup.body or soup
    text = clean_text(body.get_text(" ", strip=True), MAX_TEXT)

    mailtos = [
        a["href"].split(":", 1)[1].split("?")[0]
        for a in soup.find_all("a", href=True)
        if a["href"].lower().startswith("mailto:")
    ]
    emails = extract_emails(" ".join(mailtos) + " " + text)
    emails = [e for e in emails if not re.search(r"(sentry|wixpress|example|noreply|no-reply|\.png$)", e)]

    tel_links = [
        a["href"].split(":", 1)[1]
        for a in soup.find_all("a", href=True)
        if a["href"].lower().startswith("tel:")
    ]
    phones = extract_phones(" ".join(tel_links) + " " + text)

    contact_page = products_page = linkedin_url = ""
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        absolute = urljoin(url, href)
        if normalize_domain(absolute) != normalize_domain(url):
            if "linkedin.com/company/" in absolute.lower() and not linkedin_url:
                linkedin_url = absolute.split("?")[0]
            continue
        label = (a.get_text(" ", strip=True) + " " + href).lower()
        if not contact_page and any(h in label for h in CONTACT_HINTS):
            contact_page = absolute
        if not products_page and any(h in label for h in PRODUCT_HINTS):
            products_page = absolute

    host = normalize_domain(url)
    tld = host.rsplit(".", 1)[-1] if host else ""
    country = TLD_COUNTRIES.get(tld, "")

    return {
        "title": title,
        "site_name": site_name,
        "description": description,
        "text": text,
        "emails": emails,
        "phones": phones,
        "contact_page": contact_page,
        "products_page": products_page,
        "linkedin_url": linkedin_url,
        "country": country,
    }


def research_company(url: str) -> dict:
    domain = normalize_domain(url)
    website = f"https://{domain}" if domain else url
    result = {
        "name": "",
        "website": website,
        "domain": domain,
        "country": "",
        "city": "",
        "description": "",
        "text": "",
        "emails": [],
        "phones": [],
        "contact_page": "",
        "linkedin_url": "",
        "sources": [],
        "errors": [],
        "pages_fetched": 0,
    }
    homepage = fetch_page(website)
    if not homepage.get("ok"):
        result["errors"].append(f"{website}: {homepage.get('error')}")
        return result
    parsed = parse_page(homepage["html"], homepage["url"])
    result["pages_fetched"] += 1
    result["sources"].append(homepage["url"])
    result.update({
        "name": parsed["site_name"] or parsed["title"],
        "country": parsed["country"],
        "description": parsed["description"],
        "emails": list(parsed["emails"]),
        "phones": list(parsed["phones"]),
        "contact_page": parsed["contact_page"],
        "linkedin_url": parsed["linkedin_url"],
    })
    texts = [parsed["text"]]

    extra_urls = []
    if parsed["contact_page"] and parsed["contact_page"] != homepage["url"]:
        extra_urls.append(parsed["contact_page"])
    if parsed["products_page"] and parsed["products_page"] not in extra_urls and parsed["products_page"] != homepage["url"]:
        extra_urls.append(parsed["products_page"])

    for extra in extra_urls[:2]:
        page = fetch_page(extra)
        if not page.get("ok"):
            result["errors"].append(f"{extra}: {page.get('error')}")
            continue
        extra_parsed = parse_page(page["html"], page["url"])
        result["pages_fetched"] += 1
        result["sources"].append(page["url"])
        for email in extra_parsed["emails"]:
            if email not in result["emails"]:
                result["emails"].append(email)
        for phone in extra_parsed["phones"]:
            if phone not in result["phones"]:
                result["phones"].append(phone)
        if not result["country"] and extra_parsed["country"]:
            result["country"] = extra_parsed["country"]
        if not result["description"] and extra_parsed["description"]:
            result["description"] = extra_parsed["description"]
        texts.append(extra_parsed["text"])

    result["text"] = clean_text(" ".join(texts), MAX_TEXT)
    return result
