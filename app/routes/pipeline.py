from flask import Blueprint, render_template
from sqlalchemy.orm import joinedload

from ..extensions import db, limiter
from ..models import LEAD_STATUS_MAP, LEAD_STATUSES, FollowUp, Lead
from ..services.discovery import log_activity
from ..utils import utcnow
from .common import json_error, json_ok

bp = Blueprint("pipeline", __name__)

PHASES = [
    ("Discovery", ["new", "researched", "contact_identified", "draft_ready"]),
    ("Outreach", ["contacted", "replied"]),
    ("Qualification", ["supplier_qualification", "rfq_received", "quotation_sent", "negotiation"]),
    ("Outcome", ["po_received", "repeat_buyer", "not_a_fit", "opted_out"]),
]


@bp.get("/pipeline")
def index():
    leads = (
        Lead.query.options(joinedload(Lead.company), joinedload(Lead.followups))
        .order_by(Lead.updated_at.desc())
        .all()
    )
    grouped = {status: [] for status, _ in LEAD_STATUSES}
    for lead in leads:
        if lead.status in grouped and lead.company:
            grouped[lead.status].append(lead)
    columns = []
    for title, statuses in PHASES:
        cards = [lead for status in statuses for lead in grouped.get(status, [])]
        cards.sort(key=lambda l: (l.company.lead_score or 0), reverse=True)
        columns.append({"title": title, "statuses": statuses, "leads": cards,
                        "count": sum(len(grouped.get(s, [])) for s in statuses)})
    today = utcnow().date()
    due = (
        FollowUp.query.options(joinedload(FollowUp.company), joinedload(FollowUp.lead))
        .filter(FollowUp.done.is_(False), FollowUp.due_date <= today)
        .order_by(FollowUp.due_date.asc()).limit(8).all()
    )
    return render_template(
        "pipeline.html", columns=columns, statuses=list(LEAD_STATUSES),
        status_map=LEAD_STATUS_MAP, total=len(leads), due_followups=due,
        today=utcnow().date(),
    )


@bp.post("/api/leads/<int:lead_id>/status")
@limiter.limit("60 per minute")
def update_status(lead_id: int):
    from flask import request

    lead = db.session.get(Lead, lead_id)
    if not lead:
        return json_error("Lead not found.", 404)
    data = request.get_json(silent=True) or request.form
    status = (data.get("status") or "").strip()
    if status not in LEAD_STATUS_MAP:
        return json_error("Unknown pipeline status.")
    previous = lead.status
    lead.status = status
    lead.last_activity_at = utcnow()
    if status in ("contacted", "replied"):
        lead.last_contact_date = utcnow()
    if lead.company:
        log_activity(
            lead.company, "status_changed",
            f"Pipeline status changed from {LEAD_STATUS_MAP.get(previous, previous)} to {LEAD_STATUS_MAP[status]}.",
            lead=lead, meta={"from": previous, "to": status},
        )
    db.session.commit()
    return json_ok({"message": "Status updated.", "status": status, "status_label": LEAD_STATUS_MAP[status]})
