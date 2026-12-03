from datetime import datetime, timedelta

from flask import Blueprint, render_template, request
from sqlalchemy import or_
from sqlalchemy.orm import joinedload

from ..extensions import db, limiter
from ..models import (
    LEAD_STATUS_MAP, Company, Contact, FollowUp, Lead,
)
from ..services.discovery import ensure_lead, log_activity, refresh_company
from ..utils import clean_text, utcnow
from .common import (
    json_error, json_ok, paginate, parse_date, parse_int, serialize_company,
)

bp = Blueprint("companies", __name__)


@bp.get("/companies")
def index():
    q = clean_text(request.args.get("q", ""), 200)
    country = clean_text(request.args.get("country", ""), 80)
    status = clean_text(request.args.get("status", ""), 40)
    verification = clean_text(request.args.get("verification", "verified"), 30)
    min_score = parse_int(request.args.get("min_score"), 0, 0, 100)
    sort = request.args.get("sort", "score")
    page = parse_int(request.args.get("page"), 1, 1)

    query = Company.query.outerjoin(Lead).filter(Company.status != "rejected")
    if q:
        like = f"%{q}%"
        query = query.filter(or_(
            Company.name.ilike(like), Company.normalized_domain.ilike(like),
            Company.description.ilike(like), Company.products.ilike(like),
        ))
    if country:
        query = query.filter(Company.country == country)
    if status:
        query = query.filter(Lead.status == status)
    if verification == "verified":
        query = query.filter(Company.verification_status == "verified")
    elif verification == "unverified":
        query = query.filter(Company.verification_status != "verified")
    if min_score:
        query = query.filter(Company.lead_score >= min_score)
    if sort == "recent":
        query = query.order_by(Company.discovered_at.desc())
    elif sort == "name":
        query = query.order_by(Company.name.asc())
    else:
        query = query.order_by(Company.lead_score.desc(), Company.discovered_at.desc())

    items, pager = paginate(query, page, 20)
    countries = [row[0] for row in db.session.query(Company.country).distinct().all() if row[0]]
    return render_template(
        "companies.html",
        companies=items,
        pager=pager,
        countries=sorted(countries),
        statuses=list(LEAD_STATUS_MAP.items()),
        filters={"q": q, "country": country, "status": status, "verification": verification,
                 "min_score": min_score, "sort": sort},
    )


@bp.get("/companies/<int:company_id>")
def detail(company_id: int):
    company = Company.query.options(
        joinedload(Company.contacts),
        joinedload(Company.lead),
        joinedload(Company.drafts),
        joinedload(Company.activities),
        joinedload(Company.followups),
    ).filter_by(id=company_id).first()
    if not company:
        return render_template("error.html", code=404, message="Company not found."), 404
    lead = company.lead or ensure_lead(company)
    db.session.commit()
    activities = sorted(company.activities, key=lambda a: a.created_at or datetime.min, reverse=True)[:30]
    drafts = sorted(company.drafts, key=lambda d: d.updated_at or datetime.min, reverse=True)[:10]
    open_followups = sorted(
        [f for f in company.followups if not f.done], key=lambda f: f.due_date or utcnow().date()
    )
    return render_template(
        "company_detail.html",
        company=company,
        lead=lead,
        activities=activities,
        drafts=drafts,
        followups=open_followups,
        statuses=list(LEAD_STATUS_MAP.items()),
        status_map=LEAD_STATUS_MAP,
        today=utcnow().date(),
    )


@bp.post("/api/companies/<int:company_id>/research")
@limiter.limit("6 per minute")
def research(company_id: int):
    company, message = refresh_company(company_id)
    if not company:
        return json_error(message, 404)
    return json_ok({
        "message": message,
        "company": serialize_company(company),
        "analysis": {
            "score": company.lead_score,
            "qualification": company.qualification,
            "summary": company.research_summary,
            "score_reasons": company.score_reasons or [],
            "missing_information": company.missing_info or [],
            "recommended_action": company.recommended_action,
            "analysis_source": company.analysis_source,
            "last_researched_at": company.last_researched_at.isoformat() if company.last_researched_at else None,
        },
    })


@bp.post("/api/companies/<int:company_id>/status")
@limiter.limit("60 per minute")
def set_status(company_id: int):
    company = db.session.get(Company, company_id)
    if not company:
        return json_error("Company not found.", 404)
    data = request.get_json(silent=True) or request.form
    status = (data.get("status") or "").strip()
    if status not in LEAD_STATUS_MAP:
        return json_error("Unknown pipeline status.")
    lead = company.lead or ensure_lead(company)
    previous = lead.status
    lead.status = status
    lead.last_activity_at = utcnow()
    if status in ("contacted", "replied"):
        lead.last_contact_date = utcnow()
    log_activity(
        company, "status_changed",
        f"Pipeline status changed from {LEAD_STATUS_MAP.get(previous, previous)} to {LEAD_STATUS_MAP[status]}.",
        lead=lead, meta={"from": previous, "to": status},
    )
    db.session.commit()
    return json_ok({"message": f"Status updated to {LEAD_STATUS_MAP[status]}.", "status": status,
                    "status_label": LEAD_STATUS_MAP[status]})


@bp.post("/api/companies/<int:company_id>/notes")
@limiter.limit("30 per minute")
def save_notes(company_id: int):
    company = db.session.get(Company, company_id)
    if not company:
        return json_error("Company not found.", 404)
    data = request.get_json(silent=True) or request.form
    lead = company.lead or ensure_lead(company)
    if "notes" in data:
        lead.notes = clean_text(data.get("notes") or "", 8000)
    if "rfq_details" in data:
        lead.rfq_details = clean_text(data.get("rfq_details") or "", 4000)
    if "quotation_ref" in data:
        lead.quotation_ref = clean_text(data.get("quotation_ref") or "", 120)
    if "order_status" in data:
        lead.order_status = clean_text(data.get("order_status") or "", 120)
    due = parse_date(data.get("next_follow_up_date"))
    if due:
        lead.next_follow_up_date = due
        exists = FollowUp.query.filter_by(lead_id=lead.id, due_date=due, done=False).first()
        if not exists:
            db.session.add(FollowUp(
                lead_id=lead.id, company_id=company.id, due_date=due,
                note=clean_text(data.get("follow_up_note") or "Follow up with this buyer.", 300),
            ))
    lead.last_activity_at = utcnow()
    log_activity(company, "notes_updated", "Company notes and pipeline details updated.", lead=lead)
    db.session.commit()
    return json_ok({"message": "Notes saved.", "next_follow_up_date": lead.next_follow_up_date.isoformat() if lead.next_follow_up_date else None})


@bp.post("/api/companies/<int:company_id>/followup")
@limiter.limit("30 per minute")
def add_followup(company_id: int):
    company = db.session.get(Company, company_id)
    if not company:
        return json_error("Company not found.", 404)
    data = request.get_json(silent=True) or request.form
    due = parse_date(data.get("due_date"))
    if not due:
        return json_error("Choose a valid follow-up date.")
    lead = company.lead or ensure_lead(company)
    followup = FollowUp(
        lead_id=lead.id, company_id=company.id, due_date=due,
        note=clean_text(data.get("note") or "Follow up with this buyer.", 300),
    )
    db.session.add(followup)
    lead.next_follow_up_date = due
    lead.last_activity_at = utcnow()
    log_activity(company, "followup_created", f"Follow-up scheduled for {due.isoformat()}.", lead=lead)
    db.session.commit()
    return json_ok({"message": "Follow-up scheduled.", "id": followup.id})


@bp.post("/api/followups/<int:followup_id>/done")
@limiter.limit("60 per minute")
def complete_followup(followup_id: int):
    followup = db.session.get(FollowUp, followup_id)
    if not followup:
        return json_error("Follow-up not found.", 404)
    followup.done = True
    followup.completed_at = utcnow()
    company = followup.company
    lead = followup.lead
    if lead:
        next_open = (
            FollowUp.query.filter_by(lead_id=lead.id, done=False)
            .order_by(FollowUp.due_date.asc()).first()
        )
        lead.next_follow_up_date = next_open.due_date if next_open else None
    if company:
        log_activity(company, "followup_done", f"Follow-up completed: {clean_text(followup.note or '', 120)}", lead=lead)
    db.session.commit()
    return json_ok({"message": "Follow-up marked done."})


@bp.post("/api/companies/<int:company_id>/discovery-status")
@limiter.limit("30 per minute")
def discovery_status(company_id: int):
    company = db.session.get(Company, company_id)
    if not company:
        return json_error("Company not found.", 404)
    data = request.get_json(silent=True) or request.form
    status = (data.get("status") or "").strip()
    if status not in ("new", "saved", "rejected"):
        return json_error("Unknown discovery status.")
    company.status = status
    log_activity(company, "reviewed", f"Company marked as {status} during review.", lead=company.lead)
    db.session.commit()
    return json_ok({"message": f"Company marked {status}."})
