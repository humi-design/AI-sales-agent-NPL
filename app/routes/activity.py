from flask import Blueprint, render_template, request
from sqlalchemy.orm import joinedload

from ..models import Activity, SearchJob, SourceRecord
from ..utils import clean_text
from .common import paginate, parse_int

bp = Blueprint("activity", __name__)


@bp.get("/activity")
def index():
    kind = clean_text(request.args.get("kind", ""), 40)
    page = parse_int(request.args.get("page"), 1, 1)
    query = Activity.query.options(joinedload(Activity.company)).order_by(Activity.created_at.desc())
    if kind:
        query = query.filter(Activity.kind == kind)
    items, pagination = paginate(query, page, 30)
    kinds = [row[0] for row in Activity.query.with_entities(Activity.kind).distinct().all() if row[0]]
    jobs = SearchJob.query.order_by(SearchJob.created_at.desc()).limit(10).all()
    failed_sources = (
        SourceRecord.query.filter(SourceRecord.status == "error")
        .order_by(SourceRecord.fetched_at.desc()).limit(10).all()
    )
    return render_template(
        "activity.html", activities=items, pagination=pagination, kinds=sorted(kinds),
        jobs=jobs, failed_sources=failed_sources, selected_kind=kind,
    )
