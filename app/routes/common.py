from __future__ import annotations
import math
from datetime import datetime

from flask import jsonify, request

from ..models import LEAD_STATUS_MAP, Company, EmailDraft, Lead
from ..services.url_guard import safe_http_url
from ..utils import safe_json_loads, utcnow


def json_error(message: str, code: int = 400):
    return jsonify({"ok": False, "error": message}), code


def json_ok(payload: dict | None = None, code: int = 200):
    data = {"ok": True}
    if payload:
        data.update(payload)
    return jsonify(data), code


def body() -> dict:
    if request.is_json:
        return request.get_json(silent=True) or {}
    return request.form.to_dict()


def parse_date(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_int(value, default=None, minimum=None, maximum=None):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def paginate(query, page: int, per_page: int = 20):
    total = query.count()
    pages = max(1, math.ceil(total / per_page))
    page = max(1, min(page, pages))
    items = query.offset((page - 1) * per_page).limit(per_page).all()
    return items, {"page": page, "pages": pages, "total": total, "per_page": per_page}


def lead_for(company: Company) -> Lead | None:
    return company.lead


def serialize_company(company: Company) -> dict:
    lead = company.lead
    return {
        "id": company.id,
        "name": company.name,
        "website": safe_http_url(company.website or ""),
        "country": company.country,
        "city": company.city,
        "category": company.category,
        "products": company.products,
        "fastener_relevance": company.fastener_relevance,
        "purchasing_requirements": company.purchasing_requirements,
        "product_compatibility": company.product_compatibility,
        "lead_score": company.lead_score or 0,
        "qualification": company.qualification,
        "status": lead.status if lead else company.status,
        "status_label": LEAD_STATUS_MAP.get(lead.status, lead.status) if lead else company.status,
        "email": company.email,
        "verification_status": company.verification_status or "unverified",
        "country_evidence": company.country_evidence or [],
        "buyer_status": company.buyer_status or "unverified",
        "buyer_status_reason": company.buyer_status_reason or "",
        "source_type": company.source_type or "company",
        "verified_at": company.verified_at.isoformat() if company.verified_at else None,
        "discovered_at": company.discovered_at.isoformat() if company.discovered_at else None,
    }


def serialize_result(result) -> dict:
    analysis = result.analysis or {}
    company = result.company
    return {
        "id": result.id,
        "title": result.title,
        "url": safe_http_url(result.url or ""),
        "domain": result.domain,
        "outcome": result.outcome,
        "company_id": result.company_id,
        "company": serialize_company(company) if company else None,
        "analysis": {
            "score": analysis.get("score", 0),
            "qualification": analysis.get("qualification"),
            "summary": analysis.get("summary"),
            "description": analysis.get("description"),
            "buyer_category": analysis.get("buyer_category"),
            "country": analysis.get("country"),
            "city": analysis.get("city"),
            "products_sold": analysis.get("products_sold"),
            "fastener_relevance": analysis.get("fastener_relevance"),
            "potential_purchasing_requirements": analysis.get("potential_purchasing_requirements"),
            "product_compatibility": analysis.get("product_compatibility"),
            "score_reasons": analysis.get("score_reasons") or [],
            "missing_information": analysis.get("missing_information") or [],
            "recommended_action": analysis.get("recommended_action"),
            "analysis_source": analysis.get("analysis_source", "none"),
            "verification_status": result.verification_status or analysis.get("verification_status", "unverified"),
            "country_evidence": analysis.get("country_evidence") or [],
            "buyer_status": result.buyer_status or analysis.get("buyer_status", "unverified"),
            "buyer_status_reason": analysis.get("buyer_status_reason", ""),
            "errors": analysis.get("errors") or [],
        },
        "source_type": result.source_type or "company",
        "target_country": result.target_country or "",
    }


def serialize_event(event) -> dict:
    return {
        "id": event.id,
        "stage": event.stage,
        "event_type": event.event_type,
        "level": event.level,
        "message": event.message,
        "meta": event.meta or {},
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


def serialize_job(job) -> dict:
    from ..services.search_progress import counters_payload, progress_payload

    return {
        "id": job.id,
        "kind": job.kind,
        "query": job.query_text,
        "status": job.status,
        "provider": job.provider,
        "error": job.error,
        "results_found": job.results_found,
        "companies_found": job.companies_found,
        "new_companies": job.new_companies,
        "max_companies": job.max_companies,
        "interpreted": job.interpreted or {},
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "duration": job.duration_seconds,
        "progress": progress_payload(job),
        "counters": counters_payload(job),
        "events": [serialize_event(event) for event in (job.events or [])[-200:]],
        "results": [serialize_result(r) for r in job.results],
    }


def log_company_activity(company, kind: str, description: str, lead=None, meta=None):
    from ..extensions import db
    from ..models import Activity

    db.session.add(Activity(
        company_id=company.id if company else None,
        lead_id=lead.id if lead else None,
        kind=kind,
        description=description,
        meta=meta or {},
    ))


def draft_company_context(draft: EmailDraft) -> dict:
    company = draft.company
    return {
        "company": serialize_company(company) if company else None,
        "to_email": draft.to_email,
        "subject": draft.subject,
        "body": draft.body,
        "status": draft.status,
        "ai_generated": draft.ai_generated,
        "mailbox_saved": draft.mailbox_saved,
        "mailbox_note": draft.mailbox_note,
        "analysis_source": company.analysis_source if company else "none",
        "missing_info": safe_json_loads(company.missing_info, []) if company else [],
    }
