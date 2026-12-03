from __future__ import annotations
import re
import time

import requests
from flask import current_app

from .settings_service import (
    DEFAULT_SEARCH_PROVIDER,
    SEARCH_PROVIDER_KEY_ENV,
    SEARCH_PROVIDER_LABELS,
    get_search_key,
    get_settings,
)

REQUEST_TIMEOUT = 30
_LAST_CALL = {"at": 0.0}
BRAVE_COUNTRY_CODES = {
    "Argentina": "AR", "Australia": "AU", "Austria": "AT", "Belgium": "BE",
    "Brazil": "BR", "Canada": "CA", "Chile": "CL", "China": "CN",
    "Colombia": "CO", "Czechia": "CZ", "Denmark": "DK", "Finland": "FI",
    "France": "FR", "Germany": "DE", "Greece": "GR", "Hungary": "HU",
    "India": "IN", "Indonesia": "ID", "Ireland": "IE", "Israel": "IL",
    "Italy": "IT", "Japan": "JP", "Malaysia": "MY", "Mexico": "MX",
    "Netherlands": "NL", "New Zealand": "NZ", "Norway": "NO",
    "Philippines": "PH", "Poland": "PL", "Portugal": "PT", "Romania": "RO",
    "Saudi Arabia": "SA", "Singapore": "SG", "Slovakia": "SK",
    "Slovenia": "SI", "South Africa": "ZA", "South Korea": "KR",
    "Spain": "ES", "Sweden": "SE", "Switzerland": "CH", "Thailand": "TH",
    "Turkey": "TR", "Ukraine": "UA", "United Arab Emirates": "AE",
    "United Kingdom": "GB", "United States": "US", "Vietnam": "VN",
}


def _brave_country(value: str | None) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if len(value) == 2 and value.isalpha():
        return value.upper()
    return BRAVE_COUNTRY_CODES.get(value, "")


class SearchProviderError(RuntimeError):
    pass


def _throttle():
    elapsed = time.time() - _LAST_CALL["at"]
    if elapsed < 1.0:
        time.sleep(1.0 - elapsed)
    _LAST_CALL["at"] = time.time()


def _sanitize(text: str, key: str = "") -> str:
    text = str(text or "")
    if key:
        text = text.replace(key, "***")
    return re.sub(r"(api[_-]?key|token)=[^&\s]+", r"\1=***", text, flags=re.I)[:400]


class BaseProvider:
    name = "base"
    label = "Search provider"

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "NirmalBuyerSearch/1.0"})

    def search(self, query: str, limit: int = 6, country: str | None = None) -> list[dict]:
        raise NotImplementedError

    def test(self) -> dict:
        results = self.search("industrial fastener distributor", limit=2)
        return {
            "ok": True,
            "message": f"{self.label} returned {len(results)} result(s).",
            "results": len(results),
        }

    def _get(self, url, **kwargs):
        _throttle()
        try:
            response = self.session.get(url, timeout=REQUEST_TIMEOUT, **kwargs)
        except requests.RequestException as exc:
            current_app.logger.warning("%s request failed: %s", self.label, _sanitize(exc, self.api_key))
            raise SearchProviderError(f"{self.label} request failed.") from exc
        if response.status_code >= 400:
            current_app.logger.warning(
                "%s returned HTTP %s: %s", self.label, response.status_code,
                _sanitize(response.text[:200], self.api_key),
            )
            raise SearchProviderError(f"{self.label} returned HTTP {response.status_code}.")
        try:
            return response.json()
        except ValueError as exc:
            raise SearchProviderError(f"{self.label} returned a non-JSON response.") from exc

    def _post(self, url, payload, headers=None):
        _throttle()
        try:
            response = self.session.post(
                url, json=payload, headers=headers, timeout=REQUEST_TIMEOUT
            )
        except requests.RequestException as exc:
            current_app.logger.warning("%s request failed: %s", self.label, _sanitize(exc, self.api_key))
            raise SearchProviderError(f"{self.label} request failed.") from exc
        if response.status_code >= 400:
            current_app.logger.warning(
                "%s returned HTTP %s: %s", self.label, response.status_code,
                _sanitize(response.text[:200], self.api_key),
            )
            raise SearchProviderError(f"{self.label} returned HTTP {response.status_code}.")
        try:
            return response.json()
        except ValueError as exc:
            raise SearchProviderError(f"{self.label} returned a non-JSON response.") from exc


class TavilyProvider(BaseProvider):
    name = "tavily"
    label = "Tavily Search"

    def search(self, query, limit=6, country=None):
        payload = {
            "api_key": self.api_key,
            "query": query,
            "max_results": max(1, min(limit, 20)),
            "search_depth": "advanced",
            "include_answer": False,
            "topic": "general",
        }
        if country:
            payload["country"] = country
        data = self._post("https://api.tavily.com/search", payload)
        rows = data.get("results") or []
        return [
            {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")}
            for r in rows if r.get("url")
        ][:limit]


class BraveProvider(BaseProvider):
    name = "brave"
    label = "Brave Search"

    def search(self, query, limit=6, country=None):
        params = {"q": query, "count": max(1, min(limit, 20))}
        code = _brave_country(country)
        if code:
            params["country"] = code
        data = self._get(
            "https://api.search.brave.com/res/v1/web/search",
            params=params,
            headers={"Accept": "application/json", "X-Subscription-Token": self.api_key},
        )
        rows = (data.get("web") or {}).get("results") or []
        return [
            {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("description", "")}
            for r in rows if r.get("url")
        ][:limit]


PROVIDERS = {
    "tavily": TavilyProvider,
    "brave": BraveProvider,
}
SUPPORTED_PROVIDER_NAMES = tuple(PROVIDERS)


def _selected_name(name: str | None = None) -> str:
    return (name or get_settings().search_provider or DEFAULT_SEARCH_PROVIDER).strip().lower()


def get_provider(name: str | None = None) -> BaseProvider:
    provider_name = _selected_name(name)
    cls = PROVIDERS.get(provider_name)
    if not cls:
        raise SearchProviderError(f"Unknown search provider '{provider_name}'.")
    key = get_search_key(provider_name)
    if not key:
        key_env = SEARCH_PROVIDER_KEY_ENV.get(provider_name, "server API key")
        label = SEARCH_PROVIDER_LABELS.get(provider_name, provider_name)
        raise SearchProviderError(
            f"{label} is selected but {key_env} is not configured on the server."
        )
    return cls(key)


def provider_status() -> dict:
    settings = get_settings()
    name = (settings.search_provider or DEFAULT_SEARCH_PROVIDER).lower()
    label = SEARCH_PROVIDER_LABELS.get(name, name)
    key_env = SEARCH_PROVIDER_KEY_ENV.get(name, "server API key")
    configured = bool(get_search_key(name))
    available = [
        {
            "name": provider,
            "label": SEARCH_PROVIDER_LABELS[provider],
            "key_env": SEARCH_PROVIDER_KEY_ENV[provider],
            "configured": bool(get_search_key(provider)),
        }
        for provider in PROVIDERS
    ]
    return {
        "provider": name,
        "label": label,
        "key_env": key_env,
        "configured": configured,
        "available": available,
        "message": (
            f"{label} is selected and {key_env} is configured on the server."
            if configured else
            f"{label} is selected but {key_env} is missing on the server. "
            "Searches are disabled until the selected provider is configured."
        ),
    }


def test_provider(name: str | None = None) -> dict:
    provider_name = _selected_name(name)
    label = SEARCH_PROVIDER_LABELS.get(provider_name, provider_name)
    key_env = SEARCH_PROVIDER_KEY_ENV.get(provider_name, "server API key")
    try:
        provider = get_provider(provider_name)
        result = provider.test()
        result["provider"] = provider.name
        result["provider_label"] = provider.label
        return result
    except SearchProviderError as exc:
        current_app.logger.warning("Search provider test failed: %s", exc)
        detail = str(exc)
        message = detail if " is selected but " in detail else f"{label} connection failed: {detail}"
        if key_env not in message:
            message += f" Check {key_env} on the server."
        return {
            "ok": False,
            "message": message,
            "provider": provider_name,
            "provider_label": label,
        }
