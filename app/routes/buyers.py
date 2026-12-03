import re

from flask import Blueprint, current_app, jsonify, render_template, request
from sqlalchemy.orm import joinedload

from ..extensions import limiter
from ..models import Company, SearchJob, SearchResult
from ..services import analysis as analysis_service
from ..services.country_profiles import country_names
from ..services.discovery import (
    cancel_search_job, reject_search_result, run_daily_discovery,
    save_search_result, start_search_job,
)
from ..services.groq_client import is_configured as groq_configured
from ..services.search_provider import provider_status
from ..services.settings_service import get_settings
from ..utils import clean_text, utcnow
from .common import json_error, json_ok, parse_int, serialize_job

bp = Blueprint("buyers", __name__)

PRODUCT_CATEGORIES = [
    "Metric fasteners M4–M36",
    "DIN standard fasteners",
    "Carbon steel fasteners",
    "Stainless steel SS303/SS304/SS316",
    "A2 stainless steel fasteners",
    "A4 stainless steel fasteners",
    "Bolts, screws, nuts and washers",
    "Custom / drawing-based components",
]

TECHNICAL_RE = r"\b(?:DIN\s?\d{3,4}|A2|A4|SS\s?30[34]|SS\s?316|M\d{1,2})\b"


def _form_params(country: str, category: str, product: str, keywords: str) -> dict:
    product_terms = [product] if product else []
    if category:
        product_terms.append(category)
    product_terms.extend(
        clean_text(part, 120) for part in keywords.replace(";", ",").split(",") if clean_text(part, 120)
    )
    technical = []
    for match in re.findall(TECHNICAL_RE, keywords + " " + product, re.I):
        value = match.upper().replace(" ", "")
        if value not in technical:
            technical.append(value)
    return {
        "countries": [country] if country else [],
        "buyer_categories": [category] if category else [],
        "product_keywords": list(dict.fromkeys(product_terms))[:6],
        "technical_terms": technical[:6],
        "search_queries": [],
        "interpreted_by": "form",
        "notes": "Structured filters supplied on the Find Buyers page.",
    }


def _query_from_form(country: str, category: str, product: str, keywords: str) -> str:
    parts = [part for part in (category, product, keywords) if part]
    if not parts:
        parts = ["fastener buyers"]
    query = "Find " + " ".join(parts)
    if country:
        query += f" in {country}"
    return query[:400]


@bp.get("/buyers")
def index():
    jobs = (
        SearchJob.query.order_by(SearchJob.created_at.desc()).limit(12).all()
    )
    settings = get_settings()
    return render_template(
        "buyers.html",
        jobs=jobs,
        settings=settings,
        provider=provider_status(),
        groq_ready=groq_configured(),
        countries=sorted(set(settings.countries()) | set(country_names())),
        categories=settings.categories(),
        product_categories=PRODUCT_CATEGORIES,
        default_company_count=10,
        job_id=request.args.get("job", type=int),
        examples=[
            "Find stainless steel fastener importers in Germany",
            "Find DIN 933 and DIN 934 distributors in the USA",
            "Find fastener wholesalers in Poland",
            "Find automotive fastener buyers in Italy",
            "Find companies importing A2 and A4 fasteners",
            "Find industrial distributors in Canada",
            "Find companies supplying metric fasteners to OEM manufacturers",
            "Find fastener distributors with purchasing departments in France",
        ],
    )


@bp.post("/api/buyers/search")
@limiter.limit("8 per minute")
def search():
    data = request.get_json(silent=True) or request.form
    query = clean_text(data.get("query") or "", 400)
    country = clean_text(data.get("country") or "", 80)
    category = clean_text(data.get("buyer_category") or "", 120)
    product = clean_text(data.get("product_category") or "", 120)
    keywords = clean_text(data.get("keywords") or "", 300)
    company_count = parse_int(data.get("company_count"), 10, 1, 20)
    structured = any((country, category, product, keywords))
    if len(query) < 3 and not structured:
        return json_error("Enter a search request or choose at least one filter.")
    if len(query) < 3:
        query = _query_from_form(country, category, product, keywords)
    status = provider_status()
    if not status.get("configured"):
        return json_error(status["message"], 400)
    params = _form_params(country, category, product, keywords) if structured else None
    job = start_search_job(
        current_app._get_current_object(), query, kind="manual", created_by="dashboard",
        params=params, max_companies=company_count,
    )
    return json_ok({
        "job_id": job.id, "status": job.status, "query": query,
        "max_companies": job.max_companies,
    })


@bp.get("/api/search-jobs/<int:job_id>")
def job_status(job_id: int):
    job = SearchJob.query.options(joinedload(SearchJob.results).joinedload(SearchResult.company)).filter_by(id=job_id).first()
    if not job:
        return json_error("Search job not found.", 404)
    return json_ok({"job": serialize_job(job)})


@bp.post("/api/search-jobs/<int:job_id>/cancel")
@limiter.limit("10 per minute")
def cancel_job(job_id: int):
    ok, message = cancel_search_job(job_id)
    if not ok:
        return json_error(message, 400)
    return json_ok({"message": message})


@bp.post("/api/results/<int:result_id>/save")
@limiter.limit("10 per minute")
def save_result(result_id: int):
    company, message = save_search_result(result_id)
    if not company:
        return json_error(message)
    return json_ok({"message": message, "company_id": company.id})


@bp.post("/api/results/<int:result_id>/reject")
@limiter.limit("20 per minute")
def reject_result(result_id: int):
    message = reject_search_result(result_id)
    return json_ok({"message": message})


@bp.post("/api/buyers/daily-run")
@limiter.limit("3 per minute")
def daily_run():
    job_id = run_daily_discovery(current_app._get_current_object())
    if not job_id:
        return json_error("Daily discovery is disabled. Enable it in Settings first.", 400)
    return json_ok({"job_id": job_id, "message": "Daily discovery started."})
