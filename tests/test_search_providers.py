import pytest

from app.extensions import db
from app.services import search_provider
from app.services.search_provider import (
    SearchProviderError, get_provider, provider_status, test_provider as run_provider_test,
)
from app.services.settings_service import get_settings


def _set_provider(app, provider):
    with app.app_context():
        settings = get_settings()
        settings.search_provider = provider
        db.session.commit()


def test_settings_lists_only_tavily_and_brave(auth_client):
    response = auth_client.get("/settings")
    page = response.data.decode()
    assert response.status_code == 200
    assert 'name="search_provider"' in page
    assert "Tavily Search" in page
    assert "Brave Search" in page
    assert "Firecrawl" not in page
    assert "SerpAPI" not in page
    assert 'name="TAVILY_API_KEY"' not in page
    assert 'name="BRAVE_API_KEY"' not in page


def test_saving_provider_persists_selection(auth_client, app):
    response = auth_client.post(
        "/settings/search-provider", data={"search_provider": "brave"}
    )
    assert response.status_code == 302
    with app.app_context():
        assert get_settings().search_provider == "brave"


def test_invalid_provider_is_rejected(auth_client, app):
    response = auth_client.post(
        "/settings/search-provider", data={"search_provider": "firecrawl"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Choose Tavily Search or Brave Search" in response.data
    with app.app_context():
        assert get_settings().search_provider == "tavily"


def test_selected_provider_is_used_exclusively(app, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tavily-test-key")
    monkeypatch.setenv("BRAVE_API_KEY", "brave-test-key")

    _set_provider(app, "brave")
    with app.app_context():
        provider = get_provider()
        assert provider.name == "brave"
        assert provider.api_key == "brave-test-key"

    _set_provider(app, "tavily")
    with app.app_context():
        provider = get_provider()
        assert provider.name == "tavily"
        assert provider.api_key == "tavily-test-key"


def test_missing_selected_key_does_not_fallback(app, monkeypatch):
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "tavily-test-key")
    _set_provider(app, "brave")

    with app.app_context(), pytest.raises(SearchProviderError) as exc:
        get_provider()

    message = str(exc.value)
    assert "Brave Search" in message
    assert "BRAVE_API_KEY" in message
    assert "Tavily" not in message


def test_provider_status_reports_selected_credentials(app, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tavily-test-key")
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    _set_provider(app, "tavily")

    with app.app_context():
        status = provider_status()

    assert status["provider"] == "tavily"
    assert status["label"] == "Tavily Search"
    assert status["configured"] is True
    assert [item["name"] for item in status["available"]] == ["tavily", "brave"]
    assert "TAVILY_API_KEY" in status["message"]


def test_search_api_reports_missing_selected_provider(auth_client, app, monkeypatch):
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "tavily-test-key")
    _set_provider(app, "brave")

    response = auth_client.post(
        "/api/buyers/search",
        json={"query": "Find fastener distributors in Germany"},
    )
    assert response.status_code == 400
    message = response.get_json()["error"]
    assert "Brave Search" in message
    assert "BRAVE_API_KEY" in message


def test_connection_test_uses_selected_provider(auth_client, app, monkeypatch):
    class FakeBrave:
        name = "brave"
        label = "Brave Search"

        def __init__(self, api_key):
            self.api_key = api_key

        def test(self):
            return {"ok": True, "message": "Brave Search returned 1 result.", "results": 1}

    monkeypatch.setitem(search_provider.PROVIDERS, "brave", FakeBrave)
    monkeypatch.setenv("BRAVE_API_KEY", "brave-test-key")
    _set_provider(app, "brave")

    response = auth_client.post("/api/test/search")
    assert response.status_code == 200
    body = response.get_json()
    assert body["provider"] == "brave"
    assert body["provider_label"] == "Brave Search"


def test_connection_test_reports_missing_key(app, monkeypatch):
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    _set_provider(app, "brave")

    with app.app_context():
        result = run_provider_test()

    assert result["ok"] is False
    assert "Brave Search" in result["message"]
    assert "BRAVE_API_KEY" in result["message"]


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = ""

    def json(self):
        return self._payload


def test_tavily_adapter_uses_tavily_endpoint(monkeypatch):
    captured = {}

    class FakeSession:
        def post(self, url, **kwargs):
            captured.update({"url": url, **kwargs})
            return FakeResponse({"results": [
                {"title": "Acme", "url": "https://acme.example", "content": "Fasteners"}
            ]})

    provider = search_provider.TavilyProvider("tavily-test-key")
    provider.session = FakeSession()
    results = provider.search("fastener importer Germany", limit=3)

    assert captured["url"] == "https://api.tavily.com/search"
    assert captured["json"]["api_key"] == "tavily-test-key"
    assert results == [{"title": "Acme", "url": "https://acme.example", "snippet": "Fasteners"}]


def test_brave_adapter_uses_brave_endpoint_and_header():
    captured = {}

    class FakeSession:
        def get(self, url, **kwargs):
            captured.update({"url": url, **kwargs})
            return FakeResponse({"web": {"results": [
                {"title": "Brave Buyer", "url": "https://buyer.example", "description": "Distributor"}
            ]}})

    provider = search_provider.BraveProvider("brave-test-key")
    provider.session = FakeSession()
    results = provider.search("fastener distributor", limit=4, country="DE")

    assert captured["url"] == "https://api.search.brave.com/res/v1/web/search"
    assert captured["headers"]["X-Subscription-Token"] == "brave-test-key"
    assert captured["params"]["country"] == "DE"
    assert results == [{"title": "Brave Buyer", "url": "https://buyer.example", "snippet": "Distributor"}]
