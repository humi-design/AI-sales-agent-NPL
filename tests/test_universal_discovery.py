from app.extensions import db
from app.models import Company, SearchJob, SearchResult
from app.services import discovery, search_progress
from app.services.country_profiles import detect_country, localized_queries, profile_for
from app.services.qualification import qualify_buyer
from app.services.search_provider import TavilyProvider
from app.services.source_classifier import classify_source
from app.services.verification import verify_company_country


def test_country_detection_and_localized_queries_for_required_markets():
    expected = {
        "Germany": "Germany",
        "France": "France",
        "USA": "United States",
        "Poland": "Poland",
        "Brazil": "Brazil",
        "Japan": "Japan",
        "Canada": "Canada",
    }
    for requested, canonical in expected.items():
        assert detect_country(f"Find fastener importers in {requested}") == canonical
        queries = localized_queries(canonical, ["Fastener distributor"], ["DIN 933"])
        assert queries
        assert any(
            (canonical in query or profile_for(canonical)["local_name"] in query)
            for query in queries
        )
        assert len(queries) <= 5


def test_unknown_country_uses_safe_english_fallback():
    profile = profile_for("Atlantis")
    assert profile["name"] == "Atlantis"
    assert profile["languages"] == ["en"]
    assert localized_queries("Atlantis", [], [])
    assert detect_country("Find fastener buyers in Atlantis") == "Atlantis"


def test_source_classification_covers_observed_problem_domains():
    expected = {
        "https://www.volza.com/p/fasteners/importers/germany": "data_platform",
        "https://eximhub.pro/fasteners-importers-in-germany.html": "data_platform",
        "https://www.europages.co.uk/companies/germany/distributor/fasteners.html": "directory",
        "https://www.fasten.it/en/search/suppliers/783": "directory",
        "https://www.tradewheel.com/buyers/fasteners/germany": "marketplace",
        "https://www.amazon.de/edelstahl-befestigung/s?k=edelstahl+befestigung": "marketplace",
        "https://www.din.de/en/getting-involved/standards-committees/fmv": "standards",
        "https://www.powertelcom.com/top-fastener-suppliers-germany": "media",
        "https://acme-fasteners.de": "company",
    }
    for url, source_type in expected.items():
        result = classify_source(url)
        assert result["type"] == source_type, url
        assert result["is_company"] is (source_type == "company")


def _research(**overrides):
    base = {
        "name": "Acme Fasteners GmbH",
        "website": "https://acme-fasteners.de",
        "domain": "acme-fasteners.de",
        "country": "Germany",
        "description": "Industrial fastener distributor.",
        "text": "Acme Fasteners GmbH, Hauptstrasse 1, 10115 Berlin, Germany. Distributor of DIN 933 screws and A2 stainless steel fasteners.",
        "emails": ["sales@acme-fasteners.de"],
        "phones": ["+49 30 123456"],
        "contact_page": "https://acme-fasteners.de/contact",
        "sources": ["https://acme-fasteners.de"],
        "pages_fetched": 2,
    }
    base.update(overrides)
    return base


def test_country_verification_accepts_deterministic_german_evidence():
    result = verify_company_country(
        _research(), {"country": "Germany"}, "Germany"
    )
    assert result["status"] == "verified"
    assert result["country"] == "Germany"
    assert result["evidence"]


def test_country_verification_rejects_indian_exporter_targeting_germany():
    research = _research(
        website="https://jaysteelcorporation.co.in",
        domain="jaysteelcorporation.co.in",
        country="India",
        text="Jay Steel Corporation, Mumbai, India. We export stainless steel fasteners to customers in Germany.",
        phones=["+91 22 123456"],
    )
    result = verify_company_country(research, {"country": "India"}, "Germany")
    assert result["status"] == "foreign"
    assert result["country"] == "India"


def test_country_verification_does_not_trust_tld_alone():
    research = _research(
        name="Acme Fasteners",
        text="Industrial fastener distributor with an online catalogue.",
        phones=[],
        country="Germany",
    )
    result = verify_company_country(research, {"country": ""}, "Germany")
    assert result["status"] == "unverified"


def test_country_verification_accepts_com_domain_with_german_address_and_phone():
    research = _research(
        website="https://acme-fasteners.com",
        domain="acme-fasteners.com",
        country="",
    )
    result = verify_company_country(research, {"country": ""}, "Germany")
    assert result["status"] == "verified"


def test_country_verification_rejects_swiss_company_for_german_search():
    research = _research(
        website="https://bossard.com",
        domain="bossard.com",
        country="",
        text="Bossard AG, Zug, Switzerland. Fastening technology distributor.",
        phones=["+41 41 123456"],
    )
    result = verify_company_country(research, {"country": "Switzerland"}, "Germany")
    assert result["status"] == "foreign"


def test_buyer_qualification_distinguishes_manufacturer_from_distributor():
    distributor = _research(text="Distributor and importer of DIN 933 screws and A2 fasteners.")
    assert qualify_buyer(distributor, {"buyer_category": "Fastener distributor", "score": 80})["status"] == "confirmed_buyer"

    manufacturer = _research(
        name="Acme Manufacturing",
        description="",
        text="We manufacture screws and bolts in our factory.",
    )
    assert qualify_buyer(manufacturer, {"buyer_category": "OEM manufacturer", "score": 80})["status"] == "manufacturer"

    unclear = _research(
        name="Acme Company",
        description="",
        text="Welcome to our website.",
    )
    assert qualify_buyer(unclear, {"score": 10})["status"] == "unverified"

    directory = qualify_buyer(_research(), {}, source_type="directory")
    assert directory["status"] == "not_a_buyer"


def test_progress_stages_and_counters_are_real_job_fields(app):
    with app.app_context():
        job = SearchJob(kind="manual", query_text="test", status="running")
        db.session.add(job)
        db.session.commit()
        search_progress.set_stage(job, "understanding", "running", "Understanding request.")
        search_progress.complete_stage(job, "understanding", "Request understood.")
        job.queries_total = 3
        job.queries_completed = 2
        job.results_found = 12
        job.directories_found = 2
        db.session.commit()

        payload = search_progress.progress_payload(job)
        counters = search_progress.counters_payload(job)
        assert payload["stages"][0]["status"] == "completed"
        assert payload["completed_stages"] == 1
        assert payload["queries_total"] == 3
        assert counters["queries_completed"] == 2
        assert counters["total_results"] == 12
        assert counters["directories_found"] == 2


def test_brave_adapter_maps_full_country_name_to_code():
    from app.services.search_provider import BraveProvider

    captured = {}

    class FakeResponse:
        status_code = 200
        text = ""

        def json(self):
            return {"web": {"results": []}}

    class FakeSession:
        def get(self, url, **kwargs):
            captured.update({"url": url, **kwargs})
            return FakeResponse()

    provider = BraveProvider("test-key")
    provider.session = FakeSession()
    provider.search("Schrauben Großhandel Deutschland", limit=10, country="Germany")
    assert captured["params"]["country"] == "DE"


def test_tavily_adapter_sends_advanced_country_targeting(monkeypatch):
    captured = {}

    class FakeResponse:
        status_code = 200
        text = ""

        def json(self):
            return {"results": []}

    class FakeSession:
        def post(self, url, **kwargs):
            captured.update({"url": url, **kwargs})
            return FakeResponse()

    provider = TavilyProvider("test-key")
    provider.session = FakeSession()
    provider.search("Schrauben Großhandel Deutschland", limit=20, country="Germany")
    payload = captured["json"]
    assert payload["search_depth"] == "advanced"
    assert payload["country"] == "Germany"
    assert payload["max_results"] == 20


def _job(app):
    with app.app_context():
        job = SearchJob(
            kind="manual",
            query_text="Find fastener distributors in Germany",
            interpreted={
                "countries": ["Germany"],
                "buyer_categories": ["Fastener distributor"],
                "product_keywords": ["Fastener distributor"],
                "search_queries": ["fastener distributors Germany"],
            },
            provider="fake",
            max_companies=5,
            status="queued",
        )
        db.session.add(job)
        db.session.commit()
        return job.id


def _analysis(research, params):
    return {
        "is_relevant": True,
        "company_name": research.get("name"),
        "country": research.get("country") or "Germany",
        "city": "",
        "buyer_category": "Fastener distributor",
        "buyer_status": "confirmed_buyer",
        "products_sold": "DIN 933, A2 stainless steel",
        "fastener_relevance": "Public catalogue lists fasteners.",
        "potential_purchasing_requirements": "Not stated.",
        "product_compatibility": "Possible DIN/A2 overlap.",
        "description": research.get("description") or "Fastener distributor.",
        "scores": {
            "product_relevance": 30, "buyer_relevance": 25, "geographic_fit": 15,
            "purchasing_evidence": 10, "contact_availability": 10, "information_quality": 5,
        },
        "score": 95,
        "qualification": "High",
        "score_reasons": ["Public catalogue evidence."],
        "missing_information": ["Purchasing intent not verified"],
        "recommended_action": "Review the company.",
        "summary": "Relevant distributor.",
        "analysis_source": "groq",
    }


def test_pipeline_skips_data_platform_and_follows_directory(app, monkeypatch):
    researched = []

    class Provider:
        def search(self, query, limit=6, country=None):
            return [
                {"title": "Volza importers", "url": "https://www.volza.com/p/fasteners/importers/germany", "snippet": "customs data"},
                {"title": "Europages listing", "url": "https://www.europages.com/acme", "snippet": "directory"},
            ]

    def fake_fetch(url):
        return {
            "ok": True, "status": 200, "url": url,
            "html": '<html><body><a href="https://acme-fasteners.de">Acme Fasteners</a></body></html>',
        }

    def fake_research(url):
        researched.append(url)
        return _research()

    monkeypatch.setattr(discovery, "get_provider", lambda: Provider())
    monkeypatch.setattr(discovery, "fetch_page", fake_fetch)
    monkeypatch.setattr(discovery, "research_company", fake_research)
    monkeypatch.setattr(discovery.analysis_service, "analyze_company", _analysis)
    job_id = _job(app)

    discovery._run_pipeline(app, job_id)

    with app.app_context():
        job = db.session.get(SearchJob, job_id)
        assert job.status == "completed"
        assert job.data_platforms_found == 1
        assert job.directories_found == 1
        assert job.company_sites_found == 1
        assert researched == ["https://acme-fasteners.de"]
        assert Company.query.filter_by(normalized_domain="acme-fasteners.de").count() == 1
        assert Company.query.filter_by(normalized_domain="volza.com").count() == 0
        assert job.queries_total == 1
        assert job.queries_completed == 1
        assert job.events
        assert job.current_stage == "preparing_results"
        assert any(event.message.startswith("Searching:") for event in job.events)


def test_pipeline_does_not_save_foreign_exporter(app, monkeypatch):
    class Provider:
        def search(self, query, limit=6, country=None):
            return [{"title": "Indian exporter", "url": "https://indian-fasteners.co.in", "snippet": "export to Germany"}]

    def fake_research(url):
        return _research(
            website="https://indian-fasteners.co.in",
            domain="indian-fasteners.co.in",
            country="India",
            text="Indian Fasteners Pvt Ltd, Mumbai, India. We export fasteners to Germany.",
            phones=["+91 22 123456"],
            emails=["sales@indian-fasteners.co.in"],
        )

    monkeypatch.setattr(discovery, "get_provider", lambda: Provider())
    monkeypatch.setattr(discovery, "research_company", fake_research)
    monkeypatch.setattr(discovery.analysis_service, "analyze_company", _analysis)
    job_id = _job(app)

    discovery._run_pipeline(app, job_id)

    with app.app_context():
        job = db.session.get(SearchJob, job_id)
        assert job.status == "completed"
        assert job.new_companies == 0
        assert job.results[0].outcome == "unverified"
        assert Company.query.count() == 0


def test_job_status_api_returns_stages_events_and_counters(auth_client, app):
    with app.app_context():
        job = SearchJob(
            kind="manual", query_text="Find buyers in France", status="running",
            queries_total=2, queries_completed=1, results_found=7,
            directories_found=1, data_platforms_found=1, company_sites_found=3,
            companies_researched=2, verified_companies=1, qualified_buyers=1,
            duplicates_removed=0, current_stage="verifying_locations",
            stage_state={"understanding": {"status": "completed", "message": "Understood"}},
        )
        db.session.add(job)
        db.session.commit()
        search_progress.add_event(job, "verifying_locations", "Checking official address.")
        db.session.commit()
        job_id = job.id

    response = auth_client.get(f"/api/search-jobs/{job_id}")
    assert response.status_code == 200
    payload = response.get_json()["job"]
    assert payload["progress"]["stage"] == "verifying_locations"
    assert payload["counters"]["queries_completed"] == 1
    assert payload["counters"]["data_platforms_found"] == 1
    assert payload["events"]
    assert any(stage["key"] == "verifying_locations" for stage in payload["progress"]["stages"])
