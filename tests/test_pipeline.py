from app.extensions import db
from app.models import Activity, Company, Lead, SearchJob
from app.services import discovery


class FakeProvider:
    def __init__(self, url="https://acme-fasteners.de"):
        self.url = url

    def search(self, query, limit=6, country=None):
        return [{
            "title": "Acme Fasteners GmbH",
            "url": self.url,
            "snippet": "Industrial fastener distributor and importer in Germany.",
        }]


def fake_research(url):
    domain = url.replace("https://", "").replace("http://", "").strip("/")
    return {
        "name": "Acme Fasteners GmbH",
        "website": f"https://{domain}",
        "domain": domain,
        "country": "Germany",
        "city": "Hamburg",
        "description": "Industrial fastener distributor.",
        "text": "Distributor of DIN 933 screws and A2 stainless steel fasteners.",
        "emails": ["sales@acme-fasteners.de"],
        "phones": ["+49 40 123456"],
        "contact_page": f"https://{domain}/contact",
        "linkedin_url": "",
        "sources": [f"https://{domain}", f"https://{domain}/contact"],
        "errors": [],
        "pages_fetched": 2,
    }


def fake_analysis(research, params):
    return {
        "is_relevant": True,
        "company_name": "Acme Fasteners GmbH",
        "country": "Germany",
        "city": "Hamburg",
        "buyer_category": "Fastener distributor",
        "products_sold": "DIN 933 screws, A2 stainless steel fasteners",
        "fastener_relevance": "Public catalogue lists DIN and A2 fasteners.",
        "potential_purchasing_requirements": "Potential sourcing of DIN 933 screws and A2 fasteners; not confirmed.",
        "product_compatibility": "Possible overlap with Nirmal's DIN and A2 stainless steel ranges.",
        "description": "Industrial fastener distributor.",
        "scores": {
            "product_relevance": 30, "buyer_relevance": 25, "geographic_fit": 15,
            "purchasing_evidence": 10, "contact_availability": 10, "information_quality": 5,
        },
        "score": 95,
        "qualification": "High",
        "score_reasons": ["Public product catalogue mentions DIN 933 and A2 stainless steel."],
        "missing_information": ["Purchasing intent not verified"],
        "recommended_action": "Write a personalised email.",
        "summary": "German fastener distributor with relevant product overlap.",
        "analysis_source": "groq",
        "notes": "",
    }


def _job(app, query="Find fastener distributors in Germany", max_companies=15):
    with app.app_context():
        job = SearchJob(
            kind="manual",
            query_text=query,
            interpreted={
                "countries": ["Germany"],
                "product_keywords": ["Fastener distributor"],
                "search_queries": ["fastener distributor Germany"],
            },
            provider="fake",
            max_companies=max_companies,
            status="queued",
        )
        db.session.add(job)
        db.session.commit()
        return job.id


def test_pipeline_saves_company_and_lead(app, monkeypatch):
    monkeypatch.setattr(discovery, "get_provider", lambda: FakeProvider())
    monkeypatch.setattr(discovery, "research_company", fake_research)
    monkeypatch.setattr(discovery.analysis_service, "analyze_company", fake_analysis)
    job_id = _job(app)

    discovery._run_pipeline(app, job_id)

    with app.app_context():
        job = db.session.get(SearchJob, job_id)
        assert job.status == "completed"
        assert job.new_companies == 1
        assert job.companies_found == 1
        company = Company.query.filter_by(normalized_domain="acme-fasteners.de").first()
        assert company is not None
        assert company.lead_score == 95
        assert company.email == "sales@acme-fasteners.de"
        assert company.qualification == "High"
        assert "DIN 933" in company.purchasing_requirements
        assert "Nirmal" in company.product_compatibility
        lead = Lead.query.filter_by(company_id=company.id).first()
        assert lead is not None and lead.status == "new"
        activity = Activity.query.filter_by(company_id=company.id, kind="discovered").first()
        assert activity is not None
        assert activity.lead_id == lead.id


def test_pipeline_deduplicates_on_repeat(app, monkeypatch):
    monkeypatch.setattr(discovery, "get_provider", lambda: FakeProvider())
    monkeypatch.setattr(discovery, "research_company", fake_research)
    monkeypatch.setattr(discovery.analysis_service, "analyze_company", fake_analysis)
    first = _job(app)
    discovery._run_pipeline(app, first)
    second = _job(app)
    discovery._run_pipeline(app, second)

    with app.app_context():
        job = db.session.get(SearchJob, second)
        assert job.status == "completed"
        assert job.new_companies == 0
        assert [r.outcome for r in job.results] == ["duplicate"]
        assert Company.query.count() == 1


def test_pipeline_skips_low_relevance(app, monkeypatch):
    def low_analysis(research, params):
        result = fake_analysis(research, params)
        result.update({"is_relevant": False, "score": 20, "qualification": "Not a fit"})
        return result

    monkeypatch.setattr(discovery, "get_provider", lambda: FakeProvider("https://irrelevant-widgets.de"))
    monkeypatch.setattr(discovery, "research_company", fake_research)
    monkeypatch.setattr(discovery.analysis_service, "analyze_company", low_analysis)
    job_id = _job(app)
    discovery._run_pipeline(app, job_id)

    with app.app_context():
        job = db.session.get(SearchJob, job_id)
        assert job.status == "completed"
        assert job.new_companies == 0
        assert job.results[0].outcome == "low_relevance"
        assert Company.query.count() == 0


def test_pipeline_records_provider_failure(app, monkeypatch):
    from app.services.search_provider import SearchProviderError

    class BrokenProvider:
        def search(self, query, limit=6, country=None):
            raise SearchProviderError("provider unavailable")

    monkeypatch.setattr(discovery, "get_provider", lambda: BrokenProvider())
    job_id = _job(app)
    discovery._run_pipeline(app, job_id)

    with app.app_context():
        job = db.session.get(SearchJob, job_id)
        assert job.status == "completed"
        assert job.new_companies == 0
        assert "Some searches failed" in (job.error or "")
        assert Company.query.count() == 0


def test_search_job_query_attribute_is_usable(app):
    with app.app_context():
        job = SearchJob(kind="manual", query_text="test", status="queued")
        db.session.add(job)
        db.session.commit()
        assert SearchJob.query.count() == 1
        assert SearchJob.query.first().query_text == "test"


def test_directory_results_are_followed(app, monkeypatch):
    class DirectoryProvider:
        def search(self, query, limit=6, country=None):
            return [{"title": "Europages listing", "url": "https://www.europages.com/acme", "snippet": ""}]

    monkeypatch.setattr(discovery, "get_provider", lambda: DirectoryProvider())
    monkeypatch.setattr(
        discovery, "fetch_page",
        lambda url: {
            "ok": True, "status": 200, "url": url,
            "html": '<html><body><a href="https://acme-fasteners.de">Acme Fasteners</a></body></html>',
        },
    )
    monkeypatch.setattr(discovery, "research_company", fake_research)
    monkeypatch.setattr(discovery.analysis_service, "analyze_company", fake_analysis)
    job_id = _job(app)
    discovery._run_pipeline(app, job_id)

    with app.app_context():
        job = db.session.get(SearchJob, job_id)
        assert job.status == "completed"
        assert Company.query.filter_by(normalized_domain="acme-fasteners.de").first() is not None


class MultiProvider:
    def search(self, query, limit=6, country=None):
        return [
            {"title": f"Fastener Buyer {index}", "url": f"https://buyer-{index}.de",
             "snippet": "Industrial fastener distributor in Germany."}
            for index in range(3)
        ]


def test_pipeline_respects_requested_company_limit(app, monkeypatch):
    monkeypatch.setattr(discovery, "get_provider", lambda: MultiProvider())
    monkeypatch.setattr(discovery, "research_company", fake_research)
    monkeypatch.setattr(discovery.analysis_service, "analyze_company", fake_analysis)
    job_id = _job(app, max_companies=1)

    discovery._run_pipeline(app, job_id)

    with app.app_context():
        job = db.session.get(SearchJob, job_id)
        assert job.status == "completed"
        assert job.new_companies == 1
        assert Company.query.count() == 1
