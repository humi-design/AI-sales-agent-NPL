from types import SimpleNamespace

from app.extensions import db
from app.models import Company
from app.routes import buyers
from app.routes.common import serialize_company


def test_structured_search_passes_filters(auth_client, monkeypatch):
    captured = {}

    def fake_start(app, query, **kwargs):
        captured["query"] = query
        captured.update(kwargs)
        return SimpleNamespace(id=99, status="queued", max_companies=kwargs.get("max_companies", 15))

    monkeypatch.setattr(buyers, "provider_status", lambda: {"configured": True})
    monkeypatch.setattr(buyers, "start_search_job", fake_start)

    response = auth_client.post("/api/buyers/search", json={
        "query": "",
        "country": "Germany",
        "buyer_category": "Fastener distributor",
        "product_category": "DIN standard fasteners",
        "keywords": "DIN 933, A2 stainless steel",
        "company_count": 5,
    })

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert captured["max_companies"] == 5
    assert captured["params"]["countries"] == ["Germany"]
    assert captured["params"]["buyer_categories"] == ["Fastener distributor"]
    assert "DIN standard fasteners" in captured["params"]["product_keywords"]
    assert "DIN933" in captured["params"]["technical_terms"]
    assert "Germany" in captured["query"]


def test_search_requires_query_or_filter(auth_client):
    response = auth_client.post("/api/buyers/search", json={"query": ""})
    assert response.status_code == 400
    assert response.get_json()["ok"] is False


def test_company_serializer_sanitizes_website(app):
    with app.app_context():
        company = Company()
        company.set_identity("Acme Fasteners", "javascript:alert(1)", "Germany", "acme.de")
        db.session.add(company)
        db.session.commit()

        payload = serialize_company(company)
        assert payload["website"] == ""
        assert payload["name"] == "Acme Fasteners"
