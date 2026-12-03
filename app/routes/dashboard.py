from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, render_template, session
from sqlalchemy import func

from ..extensions import db
from ..models import Activity, Company, EmailDraft, EmailMessage, FollowUp, Lead, SearchJob, LEAD_STATUS_MAP
from ..services.settings_service import get_settings, integration_status
from ..utils import utcnow

bp = Blueprint("dashboard", __name__)


@bp.get("/")
def index():
    today_start = datetime.combine(utcnow().date(), time.min)
    week_ago = utcnow() - timedelta(days=7)

    new_today = (
        Company.query.filter(
            Company.discovered_at >= today_start,
            Company.verification_status == "verified",
        )
        .order_by(Company.lead_score.desc())
        .limit(6)
        .all()
    )
    new_leads = (
        Company.query.join(Lead).filter(
            Lead.status == "new", Company.status != "rejected",
            Company.verification_status == "verified",
        )
        .order_by(Company.lead_score.desc(), Company.discovered_at.desc())
        .limit(6)
        .all()
    )
    drafts = (
        EmailDraft.query.filter(EmailDraft.status.in_(["draft", "approved"]))
        .order_by(EmailDraft.updated_at.desc())
        .limit(5)
        .all()
    )
    followups = (
        FollowUp.query.filter(FollowUp.done.is_(False), FollowUp.due_date <= utcnow().date())
        .order_by(FollowUp.due_date.asc())
        .limit(5)
        .all()
    )
    replies = (
        EmailMessage.query.filter(EmailMessage.direction == "in", EmailMessage.received_at >= week_ago)
        .order_by(EmailMessage.received_at.desc())
        .limit(5)
        .all()
    )
    rfq_leads = (
        Lead.query.filter(Lead.status.in_(["rfq_received", "quotation_sent", "negotiation", "po_received"]))
        .order_by(Lead.updated_at.desc())
        .limit(5)
        .all()
    )
    pipeline_rows = db.session.query(Lead.status, func.count(Lead.id)).group_by(Lead.status).all()
    pipeline_counts = {status: count for status, count in pipeline_rows}
    pipeline_total = sum(pipeline_counts.values())
    recent_activity = Activity.query.order_by(Activity.created_at.desc()).limit(8).all()
    last_job = SearchJob.query.order_by(SearchJob.created_at.desc()).first()
    settings = get_settings()
    try:
        local_now = datetime.now(ZoneInfo(settings.timezone or "Asia/Kolkata"))
    except Exception:
        local_now = datetime.now()
    greeting = "Good morning" if local_now.hour < 12 else ("Good afternoon" if local_now.hour < 17 else "Good evening")
    user_name = (session.get("user") or "there").split("@")[0]

    stats = {
        "new_today": Company.query.filter(
            Company.discovered_at >= today_start, Company.verification_status == "verified"
        ).count(),
        "qualified_total": Company.query.filter(
            Company.status.in_(["new", "saved"]), Company.verification_status == "verified"
        ).count(),
        "drafts_pending": len(drafts),
        "followups_due": FollowUp.query.filter(
            FollowUp.done.is_(False), FollowUp.due_date <= utcnow().date()
        ).count(),
        "replies_week": EmailMessage.query.filter(
            EmailMessage.direction == "in", EmailMessage.received_at >= week_ago
        ).count(),
    }
    first_run = Company.query.count() == 0 and SearchJob.query.count() == 0

    return render_template(
        "dashboard.html",
        new_today=new_today,
        new_leads=new_leads,
        drafts=drafts,
        followups=followups,
        replies=replies,
        rfq_leads=rfq_leads,
        pipeline_counts=pipeline_counts,
        pipeline_total=pipeline_total,
        recent_activity=recent_activity,
        stats=stats,
        first_run=first_run,
        last_job=last_job,
        status_map=LEAD_STATUS_MAP,
        integrations=integration_status(),
        settings=settings,
        greeting=greeting,
        user_name=user_name,
        local_date=local_now.strftime("%A, %d %B"),
        today=utcnow().date(),
    )
