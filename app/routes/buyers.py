from flask import Blueprint, current_app, jsonify, render_template, request
from sqlalchemy.orm import joinedload

from ..extensions import limiter
from ..models import Company, SearchJob, SearchResult
from ..services import analysis as analysis_service
from ..services.discovery import (
    reject_search_result, run_daily_discovery, save_search_result, start_search_job,
)
from ..services.groq_client import is_configured as groq_configured
from ..services.search_provider import provider_status
from ..services.settings_service import get_settings
from ..utils import clean_text, utcnow
from .common import json_error, json_ok, serialize_job

bp = Blueprint("buyers", __name__)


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
    if len(query) < 3:
        return json_error("Enter a buyer search request of at least 3 characters.")
    if not provider_status().get("configured"):
        return json_error(
            "No search provider API key is configured. Add one in Settings before searching.", 400
        )
    job = start_search_job(current_app._get_current_object(), query, kind="manual", created_by="dashboard")
    return json_ok({"job_id": job.id, "status": job.status, "query": query})


@bp.get("/api/search-jobs/<int:job_id>")
def job_status(job_id: int):
    job = SearchJob.query.options(joinedload(SearchJob.results).joinedload(SearchResult.company)).filter_by(id=job_id).first()
    if not job:
        return json_error("Search job not found.", 404)
    return json_ok({"job": serialize_job(job)})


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
