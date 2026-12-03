import re
import time

import requests
from flask import current_app

from .settings_service import get_search_key, get_settings

REQUEST_TIMEOUT = 30
_LAST_CALL = {"at": 0.0}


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

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "NirmalBuyerSearch/1.0"})

    def search(self, query: str, limit: int = 6, country: str | None = None) -> list[dict]:
        raise NotImplementedError

    def test(self) -> dict:
        results = self.search("industrial fastener distributor", limit=2)
        return {"ok": True, "message": f"{self.name} returned {len(results)} result(s).", "results": len(results)}

    def _get(self, url, **kwargs):
        _throttle()
        try:
            response = self.session.get(url, timeout=REQUEST_TIMEOUT, **kwargs)
        except requests.RequestException as exc:
            current_app.logger.warning("%s request failed: %s", self.name, _sanitize(exc, self.api_key))
            raise SearchProviderError(f"{self.name} request failed.") from exc
        if response.status_code >= 400:
            current_app.logger.warning(
                "%s returned HTTP %s: %s", self.name, response.status_code,
                _sanitize(response.text[:200], self.api_key),
            )
            raise SearchProviderError(f"{self.name} returned HTTP {response.status_code}.")
        try:
            return response.json()
        except ValueError as exc:
            raise SearchProviderError(f"{self.name} returned a non-JSON response.") from exc

    def _post(self, url, payload):
        _throttle()
        try:
            response = self.session.post(url, json=payload, timeout=REQUEST_TIMEOUT)
        except requests.RequestException as exc:
            current_app.logger.warning("%s request failed: %s", self.name, _sanitize(exc, self.api_key))
            raise SearchProviderError(f"{self.name} request failed.") from exc
        if response.status_code >= 400:
            current_app.logger.warning(
                "%s returned HTTP %s: %s", self.name, response.status_code,
                _sanitize(response.text[:200], self.api_key),
            )
            raise SearchProviderError(f"{self.name} returned HTTP {response.status_code}.")
        try:
            return response.json()
        except ValueError as exc:
            raise SearchProviderError(f"{self.name} returned a non-JSON response.") from exc


class FirecrawlProvider(BaseProvider):
    name = "firecrawl"

    def search(self, query, limit=6, country=None):
        payload = {"query": query, "limit": max(1, min(limit, 20))}
        data = None
        last_error = None
        for url in ("https://api.firecrawl.dev/v2/search", "https://api.firecrawl.dev/v1/search"):
            _throttle()
            try:
                response = self.session.post(
                    url,
                    json=payload,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=REQUEST_TIMEOUT,
                )
                if response.status_code == 404:
                    continue
                if response.status_code >= 400:
                    current_app.logger.warning(
                        "Firecrawl returned HTTP %s: %s", response.status_code,
                        _sanitize(response.text[:200], self.api_key),
                    )
                    last_error = SearchProviderError(f"Firecrawl returned HTTP {response.status_code}.")
                    continue
                data = response.json()
                break
            except requests.RequestException as exc:
                current_app.logger.warning("Firecrawl request failed: %s", _sanitize(exc, self.api_key))
                last_error = SearchProviderError("Firecrawl request failed.")
                continue
            except ValueError:
                last_error = SearchProviderError("Firecrawl returned a non-JSON response.")
                continue
        if data is None:
            raise last_error or SearchProviderError("Firecrawl search failed.")
        rows = data.get("data") or []
        if isinstance(rows, dict):
            rows = rows.get("web") or []
        results = []
        for row in rows:
            url = row.get("url") or row.get("link")
            if not url:
                continue
            results.append({
                "title": row.get("title") or "",
                "url": url,
                "snippet": row.get("description") or row.get("snippet") or "",
            })
        return results[:limit]


class BraveProvider(BaseProvider):
    name = "brave"

    def search(self, query, limit=6, country=None):
        params = {"q": query, "count": max(1, min(limit, 20))}
        if country:
            params["country"] = country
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


class SerpApiProvider(BaseProvider):
    name = "serpapi"

    def search(self, query, limit=6, country=None):
        params = {"engine": "google", "q": query, "num": max(1, min(limit, 20)), "api_key": self.api_key}
        if country:
            params["gl"] = country
        data = self._get("https://serpapi.com/search.json", params=params)
        rows = data.get("organic_results") or []
        return [
            {"title": r.get("title", ""), "url": r.get("link", ""), "snippet": r.get("snippet", "")}
            for r in rows if r.get("link")
        ][:limit]


class TavilyProvider(BaseProvider):
    name = "tavily"

    def search(self, query, limit=6, country=None):
        payload = {
            "api_key": self.api_key,
            "query": query,
            "max_results": max(1, min(limit, 20)),
            "search_depth": "basic",
            "include_answer": False,
        }
        data = self._post("https://api.tavily.com/search", payload)
        rows = data.get("results") or []
        return [
            {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")}
            for r in rows if r.get("url")
        ][:limit]


PROVIDERS = {
    "firecrawl": FirecrawlProvider,
    "brave": BraveProvider,
    "serpapi": SerpApiProvider,
    "tavily": TavilyProvider,
}


def get_provider(name: str | None = None) -> BaseProvider:
    settings = get_settings()
    provider_name = (name or settings.search_provider or "firecrawl").lower()
    cls = PROVIDERS.get(provider_name)
    if not cls:
        raise SearchProviderError(f"Unknown search provider '{provider_name}'.")
    key = get_search_key(provider_name)
    if not key:
        raise SearchProviderError(
            f"No API key configured for search provider '{provider_name}' on the server."
        )
    return cls(key)


def provider_status() -> dict:
    settings = get_settings()
    name = (settings.search_provider or "firecrawl").lower()
    return {
        "provider": name,
        "configured": bool(get_search_key(name)),
        "available": list(PROVIDERS.keys()),
    }


def test_provider(name: str | None = None) -> dict:
    try:
        provider = get_provider(name)
        result = provider.test()
        result["provider"] = provider.name
        return result
    except SearchProviderError as exc:
        current_app.logger.warning("Search provider test failed: %s", exc)
        return {
            "ok": False,
            "message": "Search provider connection failed. Check the server-side API key and provider.",
            "provider": name or "unknown",
        }
