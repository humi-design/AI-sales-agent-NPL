from app.services import analysis


def _research(**overrides):
    base = {
        "name": "Acme Fasteners",
        "website": "https://acme.de",
        "domain": "acme.de",
        "country": "Germany",
        "city": "",
        "description": "Distributor of industrial fasteners.",
        "text": (
            "Acme Fasteners is a distributor and importer of DIN 933 screws, "
            "A2 stainless steel bolts, nuts and washers. Our purchasing team sources "
            "metric fasteners for industrial customers in Germany. Contact sales@acme.de "
            "or call +49 30 12345678."
        ),
        "emails": ["sales@acme.de"],
        "phones": ["+49 30 12345678"],
        "contact_page": "https://acme.de/contact",
        "linkedin_url": "",
        "sources": ["https://acme.de"],
        "errors": [],
        "pages_fetched": 2,
    }
    base.update(overrides)
    return base


def test_heuristic_interpret_detects_country_and_category():
    result = analysis.heuristic_interpret("Find stainless steel fastener importers in Germany")
    assert "Germany" in result["countries"]
    assert "Fastener importer" in result["buyer_categories"]
    assert result["interpreted_by"] == "heuristic"


def test_build_queries_uses_generated_queries_first():
    params = {"search_queries": ["one query", "two query"], "countries": ["Germany"]}
    assert analysis.build_queries(params, max_queries=5) == ["one query", "two query"]


def test_build_queries_combines_country_and_keyword():
    params = {
        "countries": ["Germany"],
        "product_keywords": ["Fastener distributor"],
        "technical_terms": ["DIN 933"],
        "search_queries": [],
    }
    queries = analysis.build_queries(params, max_queries=3)
    assert queries
    assert all(("Germany" in query or "Deutschland" in query) for query in queries)


def test_heuristic_scores_relevant_distributor():
    result = analysis._heuristic_analysis(_research(), {"countries": ["Germany"]})
    assert result["is_relevant"] is True
    assert result["score"] >= 55
    assert result["qualification"] in ("Medium", "High")
    assert result["scores"]["geographic_fit"] == 15
    assert result["analysis_source"] == "heuristic"
    assert result["missing_information"]


def test_heuristic_rejects_software_platform():
    research = _research(
        text="Fastener ERP software and cloud platform for distributors. Book a demo with our sales team.",
        emails=["demo@vendor.com"],
        country="",
    )
    result = analysis._heuristic_analysis(research, {"countries": ["Germany"]})
    assert result["is_relevant"] is False
    assert result["qualification"] == "Not a fit"
    assert result["score"] <= 25


def test_geographic_mismatch_is_penalised():
    result = analysis._heuristic_analysis(_research(country="Portugal"), {"countries": ["Germany"]})
    assert result["scores"]["geographic_fit"] == 3
    assert result["score"] < 75


def test_qualification_thresholds():
    assert analysis.qualification_for(80) == "High"
    assert analysis.qualification_for(60) == "Medium"
    assert analysis.qualification_for(40) == "Low"
    assert analysis.qualification_for(10) == "Not a fit"


def test_groq_analysis_normalizes_fields_and_qualification(monkeypatch):
    monkeypatch.setattr(
        analysis.groq_client,
        "complete_json",
        lambda *args, **kwargs: {
            "is_relevant": True,
            "company_name": "Acme Fasteners",
            "country": "Germany",
            "city": "Hamburg",
            "buyer_category": "Fastener distributor",
            "products_sold": "DIN 933, A2 stainless steel",
            "fastener_relevance": "Public catalogue lists DIN and A2 products.",
            "potential_purchasing_requirements": "Potential DIN and A2 sourcing.",
            "product_compatibility": "Possible overlap with Nirmal DIN and A2 ranges.",
            "description": "Industrial fastener distributor.",
            "scores": {
                "product_relevance": 30, "buyer_relevance": 25, "geographic_fit": 15,
                "purchasing_evidence": 10, "contact_availability": 10, "information_quality": 5,
            },
            "score_reasons": ["Public catalogue evidence."],
            "missing_information": ["Purchasing intent not verified"],
            "recommended_action": "Write a specific email.",
            "summary": "Relevant German distributor.",
        },
    )
    result = analysis._groq_analysis(_research(), {"countries": ["Germany"]})
    assert result["analysis_source"] == "groq"
    assert result["qualification"] == "High"
    assert result["potential_purchasing_requirements"]
    assert result["product_compatibility"]
