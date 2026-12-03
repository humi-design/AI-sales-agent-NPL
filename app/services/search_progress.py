from __future__ import annotations

from ..extensions import db
from ..models import SearchProgressEvent

STAGES = [
    ("understanding", "Understanding search request"),
    ("preparing_queries", "Preparing localized search queries"),
    ("searching_sources", "Searching external business sources"),
    ("identifying_companies", "Identifying actual companies"),
    ("researching_companies", "Researching company websites"),
    ("verifying_locations", "Verifying company locations"),
    ("qualifying_buyers", "Qualifying potential buyers"),
    ("preparing_results", "Preparing final lead list"),
]
STAGE_LABELS = dict(STAGES)
STAGE_KEYS = [key for key, _ in STAGES]


def ensure_stage_state(job) -> dict:
    state = job.stage_state or {}
    for key in STAGE_KEYS:
        state.setdefault(key, {"status": "pending", "message": ""})
    job.stage_state = state
    return state


def add_event(job, stage: str, message: str, *, event_type: str = "activity",
              level: str = "info", meta: dict | None = None) -> SearchProgressEvent:
    event = SearchProgressEvent(
        search_job_id=job.id,
        stage=stage,
        event_type=event_type,
        level=level,
        message=(message or "")[:1200],
        meta=meta or {},
    )
    db.session.add(event)
    return event


def set_stage(job, stage: str, status: str, message: str = "") -> None:
    state = ensure_stage_state(job)
    state[stage] = {"status": status, "message": (message or "")[:500]}
    job.stage_state = state
    job.current_stage = stage
    if message:
        add_event(job, stage, message, event_type="stage", level="info")


def complete_stage(job, stage: str, message: str = "") -> None:
    set_stage(job, stage, "completed", message)


def fail_stage(job, stage: str, message: str) -> None:
    set_stage(job, stage, "failed", message)


def progress_payload(job) -> dict:
    state = ensure_stage_state(job)
    completed = sum(1 for item in state.values() if item.get("status") == "completed")
    current = job.current_stage if job.current_stage in STAGE_KEYS else ""
    return {
        "stages": [
            {
                "key": key,
                "label": label,
                "status": state.get(key, {}).get("status", "pending"),
                "message": state.get(key, {}).get("message", ""),
            }
            for key, label in STAGES
        ],
        "stage": current,
        "stage_label": STAGE_LABELS.get(current, ""),
        "completed_stages": completed,
        "total_stages": len(STAGES),
        "queries_completed": job.queries_completed or 0,
        "queries_total": job.queries_total or 0,
        "current_query": job.current_query or "",
        "current_company": job.current_company or "",
        "cancel_requested": bool(job.cancel_requested),
    }


def counters_payload(job) -> dict:
    return {
        "queries_completed": job.queries_completed or 0,
        "queries_total": job.queries_total or 0,
        "total_results": job.results_found or 0,
        "directories_found": job.directories_found or 0,
        "data_platforms_found": job.data_platforms_found or 0,
        "company_sites_found": job.company_sites_found or 0,
        "companies_researched": job.companies_researched or 0,
        "verified_companies": job.verified_companies or 0,
        "qualified_buyers": job.qualified_buyers or 0,
        "duplicates_removed": job.duplicates_removed or 0,
        "new_companies": job.new_companies or 0,
    }
