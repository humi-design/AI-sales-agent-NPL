from __future__ import annotations
import atexit
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from flask import current_app

from .settings_service import get_settings

_SCHEDULER: BackgroundScheduler | None = None


def _valid_timezone(name: str) -> str:
    from zoneinfo import ZoneInfo

    try:
        ZoneInfo(name)
        return name
    except Exception:
        current_app.logger.warning("Invalid timezone '%s'; falling back to UTC", name)
        return "UTC"


def _daily_job(app):
    from .discovery import run_daily_discovery

    try:
        run_daily_discovery(app)
    except Exception:
        app.logger.exception("Scheduled daily discovery failed")


def _followup_job(app):
    from .telegram_bot import notify_followups_due

    try:
        with app.app_context():
            notify_followups_due()
    except Exception:
        app.logger.exception("Scheduled follow-up notification failed")


def _reply_sync_job(app):
    from .email_service import fetch_replies, get_active_account

    try:
        with app.app_context():
            if get_active_account():
                fetch_replies(days=3)
    except Exception:
        app.logger.exception("Scheduled reply sync failed")


def _daily_trigger(settings, hour: int | None = None, minute: int | None = None):
    tz = _valid_timezone(settings.timezone or current_app.config["SCHEDULER_TIMEZONE"])
    if hour is None or minute is None:
        try:
            hour, minute = [int(part) for part in (settings.daily_time or "08:30").split(":")]
        except ValueError:
            hour, minute = 8, 30
    return CronTrigger(hour=hour, minute=minute, timezone=tz)


def start_scheduler(app):
    global _SCHEDULER
    if app.config.get("DISABLE_BACKGROUND_JOBS"):
        app.logger.info("Background scheduler disabled by DISABLE_BACKGROUND_JOBS")
        return
    if _SCHEDULER and _SCHEDULER.running:
        return
    with app.app_context():
        settings = get_settings()
        timezone = _valid_timezone(settings.timezone or app.config["SCHEDULER_TIMEZONE"])
        scheduler = BackgroundScheduler(timezone=timezone)
        scheduler.add_job(
            _daily_job, _daily_trigger(settings), args=[app],
            id="daily_discovery", replace_existing=True, max_instances=1, coalesce=True,
        )
        scheduler.add_job(
            _followup_job, CronTrigger(hour=9, minute=15, timezone=timezone), args=[app],
            id="followup_reminder", replace_existing=True, max_instances=1, coalesce=True,
        )
        scheduler.add_job(
            _reply_sync_job, "interval", hours=2, args=[app],
            id="reply_sync", replace_existing=True, max_instances=1, coalesce=True,
        )
        scheduler.start()
        _SCHEDULER = scheduler
        app.logger.info(
            "Scheduler started. Daily discovery at %s %s (enabled=%s)",
            settings.daily_time, timezone, settings.daily_enabled,
        )
    atexit.register(stop_scheduler)


def reschedule(app):
    global _SCHEDULER
    if not _SCHEDULER or not _SCHEDULER.running:
        return
    with app.app_context():
        settings = get_settings()
        _SCHEDULER.reschedule_job("daily_discovery", trigger=_daily_trigger(settings))
        current_app.logger.info("Daily discovery rescheduled to %s", settings.daily_time)


def stop_scheduler():
    global _SCHEDULER
    if _SCHEDULER and _SCHEDULER.running:
        _SCHEDULER.shutdown(wait=False)
        _SCHEDULER = None


def scheduler_state() -> dict:
    if not _SCHEDULER or not _SCHEDULER.running:
        return {"running": False, "jobs": []}
    jobs = []
    for job in _SCHEDULER.get_jobs():
        jobs.append({
            "id": job.id,
            "next_run": job.next_run_time.strftime("%Y-%m-%d %H:%M %Z") if job.next_run_time else None,
        })
    return {"running": True, "jobs": jobs}
