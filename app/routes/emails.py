from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy.orm import joinedload

from ..extensions import db, limiter
from ..models import EmailAccount, EmailDraft, EmailMessage, FollowUp, Company, Lead
from ..services.discovery import ensure_lead, log_activity
from ..services.email_generation import generate_email, generate_followup, rewrite_email
from ..services.email_service import (
    fetch_replies, get_active_account, save_draft_to_mailbox, send_draft,
)
from ..services.groq_client import AINotConfigured, AIError, is_configured
from ..utils import clean_text, utcnow
from .common import json_error, json_ok, parse_date

bp = Blueprint("emails", __name__)


def _sender_name() -> str:
    account = get_active_account()
    return (account.display_name if account and account.display_name else "Sales Team")


@bp.get("/emails")
def index():
    tab = request.args.get("tab", "drafts")
    counts = {
        "drafts": EmailDraft.query.filter(EmailDraft.status.in_(["draft", "approved"])).count(),
        "sent": EmailDraft.query.filter_by(status="sent").count(),
        "replies": EmailMessage.query.filter_by(direction="in").count(),
        "followups": FollowUp.query.filter_by(done=False).count(),
    }
    drafts = sent = replies = followups = []
    if tab == "sent":
        sent = (
            EmailDraft.query.options(joinedload(EmailDraft.company))
            .filter(EmailDraft.status == "sent")
            .order_by(EmailDraft.sent_at.desc()).limit(100).all()
        )
    elif tab == "replies":
        replies = (
            EmailMessage.query.filter(EmailMessage.direction == "in")
            .order_by(EmailMessage.received_at.desc()).limit(100).all()
        )
    elif tab == "followups":
        followups = (
            FollowUp.query.options(joinedload(FollowUp.company), joinedload(FollowUp.lead))
            .filter(FollowUp.done.is_(False))
            .order_by(FollowUp.due_date.asc()).all()
        )
    else:
        tab = "drafts"
        drafts = (
            EmailDraft.query.options(joinedload(EmailDraft.company))
            .filter(EmailDraft.status.in_(["draft", "approved"]))
            .order_by(EmailDraft.updated_at.desc()).limit(100).all()
        )
    return render_template(
        "emails.html", tab=tab, counts=counts, drafts=drafts, sent=sent, replies=replies,
        followups=followups, account=get_active_account(), ai_ready=is_configured(),
        today=utcnow().date(),
    )


@bp.get("/emails/new/<int:company_id>")
def new(company_id: int):
    company = db.session.get(Company, company_id)
    if not company:
        flash("Company not found.", "danger")
        return redirect(url_for("companies.index"))
    suggested = company.email or next((c.email for c in company.contacts if c.email), "")
    draft = EmailDraft(company_id=company.id, to_email=suggested, status="draft")
    return render_template(
        "email_editor.html", draft=draft, company=company, is_new=True,
        account=get_active_account(), ai_ready=is_configured(),
    )


@bp.post("/emails/create")
@limiter.limit("30 per minute")
def create():
    company = db.session.get(Company, int(request.form.get("company_id") or 0))
    if not company:
        flash("Company not found.", "danger")
        return redirect(url_for("companies.index"))
    draft = EmailDraft(
        company_id=company.id,
        lead_id=company.lead.id if company.lead else None,
        to_email=clean_text(request.form.get("to_email") or "", 255),
        subject=clean_text(request.form.get("subject") or "", 300),
        body=(request.form.get("body") or "")[:20000],
        status="draft",
        ai_generated=request.form.get("ai_generated") == "1",
    )
    db.session.add(draft)
    lead = company.lead or ensure_lead(company)
    draft.lead_id = lead.id
    if lead.status in ("new", "researched", "contact_identified"):
        lead.status = "draft_ready"
    log_activity(company, "draft_created", f"Email draft created: {draft.subject or '(no subject)'}", lead=lead)
    db.session.commit()
    flash("Draft saved locally.", "success")
    return redirect(url_for("emails.detail", draft_id=draft.id))


@bp.get("/emails/<int:draft_id>")
def detail(draft_id: int):
    draft = db.session.get(EmailDraft, draft_id)
    if not draft:
        flash("Draft not found.", "danger")
        return redirect(url_for("emails.index"))
    return render_template(
        "email_editor.html", draft=draft, company=draft.company, is_new=False,
        account=get_active_account(), ai_ready=is_configured(),
    )


@bp.post("/emails/<int:draft_id>/save")
@limiter.limit("60 per minute")
def save(draft_id: int):
    draft = db.session.get(EmailDraft, draft_id)
    if not draft:
        flash("Draft not found.", "danger")
        return redirect(url_for("emails.index"))
    if draft.status == "sent":
        flash("Sent emails cannot be edited.", "warning")
        return redirect(url_for("emails.detail", draft_id=draft.id))
    draft.to_email = clean_text(request.form.get("to_email") or "", 255)
    draft.subject = clean_text(request.form.get("subject") or "", 300)
    draft.body = (request.form.get("body") or "")[:20000]
    draft.status = "draft"
    draft.ai_generated = request.form.get("ai_generated") == "1"
    draft.mailbox_saved = False
    draft.mailbox_note = "Saved locally only. Use 'Save to mailbox' to copy it to the Drafts folder."
    db.session.commit()
    if request.form.get("save_to_mailbox") == "1" and draft.to_email:
        result = save_draft_to_mailbox(draft)
        flash(result["message"], "success" if result["ok"] else "warning")
    else:
        flash("Draft saved locally.", "success")
    return redirect(url_for("emails.detail", draft_id=draft.id))


@bp.post("/api/emails/generate")
@limiter.limit("10 per minute")
def generate_preview():
    data = request.get_json(silent=True) or request.form
    company = db.session.get(Company, int(data.get("company_id") or 0))
    if not company:
        return json_error("Company not found.", 404)
    try:
        result = generate_email(
            company, tone=clean_text(data.get("tone") or "standard", 40),
            sender_name=_sender_name(), contact_email=clean_text(data.get("to_email") or "", 255),
        )
        return json_ok({"subject": result["subject"], "body": result["body"], "source": "groq"})
    except AINotConfigured as exc:
        return json_error(str(exc), 400)
    except AIError as exc:
        return json_error(str(exc), 502)


@bp.post("/emails/<int:draft_id>/generate")
@limiter.limit("10 per minute")
def generate_for_draft(draft_id: int):
    draft = db.session.get(EmailDraft, draft_id)
    if not draft:
        return json_error("Draft not found.", 404)
    if draft.status == "sent":
        return json_error("Sent emails cannot be regenerated.", 400)
    data = request.get_json(silent=True) or request.form
    try:
        result = generate_email(
            draft.company, tone=clean_text(data.get("tone") or "standard", 40),
            sender_name=_sender_name(), contact_email=draft.to_email or "",
        )
    except AINotConfigured as exc:
        return json_error(str(exc), 400)
    except AIError as exc:
        return json_error(str(exc), 502)
    draft.subject = result["subject"][:300]
    draft.body = result["body"][:20000]
    draft.ai_generated = True
    draft.status = "draft"
    draft.mailbox_saved = False
    log_activity(draft.company, "draft_generated", f"Groq generated a personalised email: {draft.subject}", lead=draft.lead)
    db.session.commit()
    return json_ok({"subject": draft.subject, "body": draft.body, "message": "Email generated with Groq."})


@bp.post("/emails/<int:draft_id>/rewrite")
@limiter.limit("12 per minute")
def rewrite(draft_id: int):
    draft = db.session.get(EmailDraft, draft_id)
    if not draft:
        return json_error("Draft not found.", 404)
    if draft.status == "sent":
        return json_error("Sent emails cannot be rewritten.", 400)
    data = request.get_json(silent=True) or request.form
    action = (data.get("action") or "").strip()
    try:
        result = rewrite_email(
            draft.company, draft.subject or "", draft.body or "", action, sender_name=_sender_name()
        )
    except ValueError as exc:
        return json_error(str(exc), 400)
    except AINotConfigured as exc:
        return json_error(str(exc), 400)
    except AIError as exc:
        return json_error(str(exc), 502)
    draft.subject = result["subject"][:300]
    draft.body = result["body"][:20000]
    draft.ai_generated = True
    draft.status = "draft"
    draft.mailbox_saved = False
    log_activity(draft.company, "draft_rewritten", f"Email draft rewritten ({action}).", lead=draft.lead)
    db.session.commit()
    return json_ok({"subject": draft.subject, "body": draft.body, "message": f"Draft rewritten ({action})."})


@bp.post("/emails/<int:draft_id>/followup")
@limiter.limit("8 per minute")
def followup_draft(draft_id: int):
    previous = db.session.get(EmailDraft, draft_id)
    if not previous:
        flash("Draft not found.", "danger")
        return redirect(url_for("emails.index"))
    if previous.status != "sent":
        flash("A follow-up can be drafted after the original email has been sent.", "warning")
        return redirect(url_for("emails.detail", draft_id=previous.id))
    try:
        result = generate_followup(previous.company, previous, sender_name=_sender_name())
    except AINotConfigured as exc:
        flash(str(exc), "warning")
        return redirect(url_for("emails.detail", draft_id=previous.id))
    except AIError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("emails.detail", draft_id=previous.id))
    draft = EmailDraft(
        company_id=previous.company_id,
        lead_id=previous.lead_id,
        to_email=previous.to_email,
        subject=result["subject"][:300],
        body=result["body"][:20000],
        status="draft",
        ai_generated=True,
    )
    db.session.add(draft)
    log_activity(previous.company, "followup_drafted", f"Groq drafted a follow-up: {draft.subject}", lead=previous.lead)
    db.session.commit()
    flash("Follow-up draft created with Groq. Review it before sending.", "success")
    return redirect(url_for("emails.detail", draft_id=draft.id))


@bp.post("/emails/<int:draft_id>/send")
@limiter.limit("6 per minute")
def send(draft_id: int):
    draft = db.session.get(EmailDraft, draft_id)
    if not draft:
        flash("Draft not found.", "danger")
        return redirect(url_for("emails.index"))
    confirmed = request.form.get("confirm") == "yes" and request.form.get("reviewed") == "on"
    if not confirmed:
        flash("Sending cancelled: you must review the email and confirm.", "warning")
        return redirect(url_for("emails.detail", draft_id=draft.id))
    if request.form.get("to_email") is not None:
        draft.to_email = clean_text(request.form.get("to_email") or "", 255).strip()
    if request.form.get("subject") is not None:
        draft.subject = clean_text(request.form.get("subject") or "", 300)
    if request.form.get("body") is not None:
        draft.body = (request.form.get("body") or "")[:20000]
    db.session.commit()
    try:
        result = send_draft(draft, confirmed=True)
    except PermissionError:
        flash("Sending requires explicit confirmation.", "danger")
        return redirect(url_for("emails.detail", draft_id=draft.id))
    flash(result["message"], "success" if result["ok"] else "danger")
    return redirect(url_for("emails.detail", draft_id=draft.id))


@bp.post("/emails/<int:draft_id>/mailbox-save")
@limiter.limit("10 per minute")
def mailbox_save(draft_id: int):
    draft = db.session.get(EmailDraft, draft_id)
    if not draft:
        flash("Draft not found.", "danger")
        return redirect(url_for("emails.index"))
    if not draft.to_email:
        flash("Add a recipient before saving the draft to the mailbox.", "warning")
        return redirect(url_for("emails.detail", draft_id=draft.id))
    result = save_draft_to_mailbox(draft)
    flash(result["message"], "success" if result["ok"] else "warning")
    return redirect(url_for("emails.detail", draft_id=draft.id))


@bp.post("/emails/<int:draft_id>/delete")
@limiter.limit("20 per minute")
def delete(draft_id: int):
    draft = db.session.get(EmailDraft, draft_id)
    if not draft:
        flash("Draft not found.", "danger")
        return redirect(url_for("emails.index"))
    company = draft.company
    lead = draft.lead
    subject = draft.subject
    db.session.delete(draft)
    if company:
        log_activity(company, "draft_deleted", f"Email draft deleted: {subject or '(no subject)'}", lead=lead)
    db.session.commit()
    flash("Draft deleted.", "success")
    return redirect(url_for("emails.index"))


@bp.post("/emails/fetch-replies")
@limiter.limit("4 per minute")
def sync_replies():
    result = fetch_replies(days=14)
    flash(result["message"], "success" if result["ok"] else "warning")
    return redirect(url_for("emails.index", tab="replies"))


@bp.get("/followups")
def followups():
    today = utcnow().date()
    due = (
        FollowUp.query.options(joinedload(FollowUp.company), joinedload(FollowUp.lead))
        .filter(FollowUp.done.is_(False), FollowUp.due_date <= today)
        .order_by(FollowUp.due_date.asc()).all()
    )
    upcoming = (
        FollowUp.query.options(joinedload(FollowUp.company), joinedload(FollowUp.lead))
        .filter(FollowUp.done.is_(False), FollowUp.due_date > today)
        .order_by(FollowUp.due_date.asc()).limit(50).all()
    )
    done = (
        FollowUp.query.options(joinedload(FollowUp.company))
        .filter(FollowUp.done.is_(True))
        .order_by(FollowUp.completed_at.desc()).limit(15).all()
    )
    return render_template("followups.html", due=due, upcoming=upcoming, done=done, today=today)


@bp.post("/followups/<int:followup_id>/done")
@limiter.limit("60 per minute")
def complete_followup(followup_id: int):
    followup = db.session.get(FollowUp, followup_id)
    if not followup:
        flash("Follow-up not found.", "danger")
        return redirect(url_for("emails.followups"))
    followup.done = True
    followup.completed_at = utcnow()
    if followup.lead:
        next_open = (
            FollowUp.query.filter_by(lead_id=followup.lead_id, done=False)
            .order_by(FollowUp.due_date.asc()).first()
        )
        followup.lead.next_follow_up_date = next_open.due_date if next_open else None
    if followup.company:
        log_activity(followup.company, "followup_done",
                     f"Follow-up completed: {clean_text(followup.note or '', 120)}", lead=followup.lead)
    db.session.commit()
    flash("Follow-up marked done.", "success")
    return redirect(url_for("emails.followups"))
