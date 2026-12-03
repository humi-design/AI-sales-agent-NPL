from datetime import datetime, timedelta
from urllib.parse import urlparse

from flask import current_app
from sqlalchemy import or_

from ..extensions import db
from ..models import (
    Activity, Company, Contact, FollowUp, Lead, SearchJob, SearchResult, SourceRecord,
)
from ..utils import clean_text, dedupe_key, normalize_domain, utcnow
from . import analysis as analysis_service
from .search_provider import SearchProviderError, get_provider
from .settings_service import get_settings
from .website import fetch_page, research_company
from .url_guard import safe_http_url

AUTO_SAVE_SCORE = 55
MANUAL_MAX_CANDIDATES = 14
DAILY_MAX_CANDIDATES = 18
NON_COMPANY_DOMAIN_HINTS = (
    "software", "erp", "saas", "directory", "marketplace", "jobs", "careers",
    "association", "federation", "institute", "magazine", "news", "academy",
    "university", "research", "consulting", "recruitment",
)
DIRECTORY_DOMAINS = {
    "europages.com", "europages.co.uk", "kompass.com", "thomasnet.com",
    "dnb.com", "northdata.com", "wer-liefert-was.de", "wlw.de",
    "industrystock.com", "directindustry.com", "exportersindia.com",
    "tradeindia.com", "ec21.com", "b2bmap.com", "opencorporates.com",
    "fastenerfair.com", "hannovermesse.de", "eisenwarenmesse.com",
    "indfast.org", "nfda-fastener.org",
}


def _raw_host(url: str) -> str:
    try:
        host = urlparse(url if "://" in url else "http://" + url).hostname or ""
    except ValueError:
        return ""
    host = host.lower().strip(".")
    return host[4:] if host.startswith("www.") else host


def _is_directory(url: str) -> bool:
    host = _raw_host(url)
    return any(host == domain or host.endswith("." + domain) for domain in DIRECTORY_DOMAINS)


def _extract_directory_links(html: str, base_url: str, limit: int = 8) -> list[str]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    base_host = _raw_host(base_url)
    links = []
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        if href.startswith("http"):
            absolute = href
        else:
            absolute = f"https://{base_host}{href if href.startswith('/') else '/' + href}"
        host = _raw_host(absolute)
        if not host or host == base_host or host in DIRECTORY_DOMAINS:
            continue
        if normalize_domain(host) and absolute not in links:
            links.append(absolute)
        if len(links) >= limit:
            break
    return links


def log_activity(company, kind: str, description: str, lead=None, meta=None):
    db.session.add(Activity(
        company_id=company.id if company else None,
        lead_id=lead.id if lead else None,
        kind=kind,
        description=description,
        meta=meta or {},
    ))


def ensure_lead(company) -> Lead:
    if company.lead:
        return company.lead
    lead = Lead(company_id=company.id, status="new", score=company.lead_score or 0)
    db.session.add(lead)
    db.session.flush()
    return lead


def _apply_analysis(company: Company, research: dict, analysis: dict):
    if analysis.get("company_name") and len(analysis["company_name"]) > len(company.name or ""):
        company.name = analysis["company_name"][:255]
    if analysis.get("country") and not company.country:
        company.country = analysis["country"][:120]
    if analysis.get("city"):
        company.city = analysis["city"][:120]
    if analysis.get("description"):
        company.description = analysis["description"]
    company.category = (analysis.get("buyer_category") or company.category or "")[:120]
    company.products = (analysis.get("products_sold") or company.products or "")[:2000]
    company.fastener_relevance = analysis.get("fastener_relevance")
    company.purchasing_requirements = analysis.get("potential_purchasing_requirements")
    company.product_compatibility = analysis.get("product_compatibility")
    company.lead_score = analysis.get("score", 0)
    company.qualification = analysis.get("qualification")
    company.score_reasons = analysis.get("score_reasons") or []
    company.missing_info = analysis.get("missing_information") or []
    company.recommended_action = (analysis.get("recommended_action") or "")[:255]
    company.research_summary = analysis.get("summary")
    company.analysis_source = analysis.get("analysis_source", "none")
    company.last_researched_at = utcnow()
    if research.get("emails") and not company.email:
        company.email = research["emails"][0][:255]
    if research.get("phones") and not company.phone:
        company.phone = research["phones"][0][:80]
    if research.get("contact_page"):
        company.contact_page = research["contact_page"][:500]
    if research.get("linkedin_url"):
        company.linkedin_url = research["linkedin_url"][:500]


def _upsert_contacts(company: Company, research: dict):
    existing = {contact.email for contact in company.contacts if contact.email}
    for email in research.get("emails") or []:
        if email in existing:
            continue
        db.session.add(Contact(
            company_id=company.id,
            email=email[:255],
            role="public business email",
            source_url=research.get("website"),
            is_public=True,
        ))
        existing.add(email)
    if research.get("phones") and not any(contact.phone for contact in company.contacts):
        db.session.add(Contact(
            company_id=company.id,
            phone=research["phones"][0][:80],
            role="public phone",
            source_url=research.get("website"),
            is_public=True,
        ))


def _persist_company(candidate: dict, research: dict, analysis: dict, job: SearchJob, status="new"):
    domain = research.get("domain") or candidate.get("domain") or ""
    name = analysis.get("company_name") or research.get("name") or candidate.get("title") or domain
    country = analysis.get("country") or research.get("country") or ""
    key = dedupe_key(domain, name, country)
    conditions = [Company.dedupe_key == key]
    if domain:
        conditions.append(Company.normalized_domain == domain)
    existing = Company.query.filter(or_(*conditions)).first()
    if existing:
        return existing, False

    company = Company()
    website = safe_http_url(research.get("website") or candidate.get("url") or "")
    company.set_identity(name, website or None, country, domain)
    company.status = status
    company.discovered_at = utcnow()
    sources = [safe_http_url(item) for item in (research.get("sources") or []) + (candidate.get("sources") or [])]
    company.source_urls = list(dict.fromkeys(item for item in sources if item))[:12]
    _apply_analysis(company, research, analysis)
    db.session.add(company)
    db.session.flush()
    _upsert_contacts(company, research)
    lead = ensure_lead(company)
    lead.score = company.lead_score
    log_activity(
        company, "discovered",
        f"Discovered via {job.kind if job else 'search'} (score {company.lead_score}/100).",
        lead=lead,
        meta={"job_id": job.id if job else None, "query": job.query_text if job else None, "source": sources[:3]},
    )
    return company, True


def _add_source(job_id, url, kind, status, http_status=None, error=None, company_id=None):
    safe = safe_http_url(url)
    if not safe:
        return
    db.session.add(SourceRecord(
        search_job_id=job_id, company_id=company_id, url=safe[:700], kind=kind,
        status=status, http_status=http_status, error=(error or "")[:600] or None,
    ))


def _collect_candidates(job, provider, params, settings):
    queries = analysis_service.build_queries(params, max_queries=6 if job.kind == "manual" else 5)
    per_query = max(2, min(settings.max_results_per_query or 6, 10))
    candidates: dict[str, dict] = {}
    errors: list[str] = []
    raw_count = 0

    def add_candidate(url, title, snippet, source_url):
        domain = normalize_domain(url)
        if not domain:
            return
        if any(hint in domain for hint in NON_COMPANY_DOMAIN_HINTS):
            return
        entry = candidates.get(domain)
        if entry:
            if source_url not in entry["sources"]:
                entry["sources"].append(source_url)
            if len(snippet or "") > len(entry.get("snippet") or ""):
                entry["snippet"] = snippet
            return
        candidates[domain] = {
            "domain": domain,
            "url": f"https://{domain}",
            "title": clean_text(title, 300),
            "snippet": clean_text(snippet, 500),
            "sources": [source_url],
        }

    for query in queries:
        try:
            rows = provider.search(query, limit=per_query)
        except SearchProviderError as exc:
            errors.append(f"Query '{query}' failed: {exc}")
            _add_source(job.id, f"search:{query}", "search", "error", error=str(exc))
            continue
        _add_source(job.id, f"search:{query}", "search", "ok")
        raw_count += len(rows)
        for row in rows:
            url = row.get("url") or ""
            if not url:
                continue
            if _is_directory(url):
                page = fetch_page(url)
                if not page.get("ok"):
                    _add_source(job.id, url, "directory", "error",
                                http_status=page.get("status"), error=page.get("error"))
                    continue
                _add_source(job.id, url, "directory", "ok", http_status=page.get("status"))
                for link in _extract_directory_links(page["html"], page["url"]):
                    add_candidate(link, "", "", url)
            elif normalize_domain(url):
                add_candidate(url, row.get("title"), row.get("snippet"), url)
            else:
                _add_source(job.id, url, "search_result", "skipped",
                            error="Non-company or blocked domain")
    return candidates, errors, raw_count


def _run_pipeline(app, job_id: int):
    with app.app_context():
        job = db.session.get(SearchJob, job_id)
        if not job:
            return
        try:
            job.status = "running"
            job.started_at = utcnow()
            db.session.commit()

            settings = get_settings()
            params = job.interpreted or analysis_service.interpret_query(job.query_text or "", settings)
            job.interpreted = params
            db.session.commit()

            try:
                provider = get_provider()
            except SearchProviderError as exc:
                job.status = "failed"
                job.error = str(exc)
                job.finished_at = utcnow()
                db.session.commit()
                return

            candidates, errors, raw_count = _collect_candidates(job, provider, params, settings)
            job.results_found = raw_count
            db.session.commit()

            limit = MANUAL_MAX_CANDIDATES if job.kind == "manual" else DAILY_MAX_CANDIDATES
            cap = 20 if job.kind == "manual" else max(1, settings.max_new_per_day or 15)
            if job.max_companies:
                cap = max(1, min(cap, int(job.max_companies)))
            if job.kind == "manual":
                limit = max(limit, min(30, cap * 2))
            existing_keys = {
                row[0] for row in Company.query.with_entities(Company.dedupe_key).all()
            }
            existing_domains = {
                row[0] for row in Company.query.with_entities(Company.normalized_domain).all()
                if row[0]
            }

            researched = created = 0
            for domain, candidate in list(candidates.items())[:limit]:
                existing = (
                    Company.query.filter_by(normalized_domain=domain).first()
                    if domain else None
                )
                if existing or domain in existing_domains:
                    job.results.append(SearchResult(
                        title=candidate.get("title"), url=candidate["url"],
                        snippet=candidate.get("snippet"), domain=domain,
                        company_id=existing.id if existing else None, outcome="duplicate",
                    ))
                    db.session.commit()
                    continue
                if created >= cap:
                    break

                research = research_company(candidate["url"])
                for source in research.get("sources") or []:
                    _add_source(job.id, source, "website", "ok")
                for error in research.get("errors") or []:
                    _add_source(job.id, error.split(":")[0], "website", "error", error=error)
                if not research.get("pages_fetched"):
                    job.results.append(SearchResult(
                        title=candidate.get("title"), url=candidate["url"],
                        snippet=candidate.get("snippet"), domain=domain, outcome="no_data",
                        analysis={"errors": research.get("errors") or ["Website could not be read"]},
                    ))
                    db.session.commit()
                    continue

                researched += 1
                result = analysis_service.analyze_company(research, params)
                auto_save = result.get("is_relevant") and result.get("score", 0) >= AUTO_SAVE_SCORE
                search_result = SearchResult(
                    title=candidate.get("title") or research.get("name"),
                    url=candidate["url"],
                    snippet=candidate.get("snippet"),
                    domain=domain,
                    analysis=result,
                )
                if auto_save and created < cap:
                    company, is_new = _persist_company(candidate, research, result, job)
                    search_result.company_id = company.id
                    search_result.outcome = "saved" if is_new else "duplicate"
                    if is_new:
                        created += 1
                        existing_keys.add(company.dedupe_key)
                        existing_domains.add(domain)
                else:
                    search_result.outcome = "low_relevance"
                job.results.append(search_result)
                job.companies_found = researched
                job.new_companies = created
                db.session.commit()

            job.companies_found = researched
            job.new_companies = created
            job.status = "completed"
            job.finished_at = utcnow()
            if errors:
                job.error = "Some searches failed:\n" + "\n".join(errors[:8])
            db.session.commit()
            current_app.logger.info(
                "Search job %s completed: %s raw results, %s researched, %s new companies",
                job.id, raw_count, researched, created,
            )
        except Exception as exc:  # noqa: BLE001 - job must record its own failure
            db.session.rollback()
            job = db.session.get(SearchJob, job_id)
            if job:
                job.status = "failed"
                job.error = f"{type(exc).__name__}: {clean_text(str(exc), 500)}"
                job.finished_at = utcnow()
                db.session.commit()
            current_app.logger.exception("Search job %s failed", job_id)

    _notify_job(app, job_id)


def _notify_job(app, job_id):
    try:
        with app.app_context():
            job = db.session.get(SearchJob, job_id)
            if not job:
                return
            from .telegram_bot import notify_search_complete

            notify_search_complete(job)
    except Exception:  # noqa: BLE001 - notifications must never break a search
        current_app.logger.exception("Telegram notification failed for search job %s", job_id)


def start_search_job(app, query: str, kind: str = "manual", created_by: str = "dashboard",
                     params: dict | None = None, max_companies: int | None = None) -> SearchJob:
    settings = get_settings()
    try:
        requested = int(max_companies or 15)
    except (TypeError, ValueError):
        requested = 15
    requested = max(1, min(20, requested))
    with app.app_context():
        job = SearchJob(
            kind=kind,
            query_text=query,
            interpreted=params or {},
            provider=settings.search_provider,
            max_companies=requested,
            status="queued",
            created_by=created_by,
        )
        db.session.add(job)
        db.session.commit()
        job_id = job.id

    import threading

    threading.Thread(
        target=_run_pipeline, args=(app, job_id), daemon=True, name=f"search-job-{job_id}"
    ).start()
    with app.app_context():
        return db.session.get(SearchJob, job_id)


def run_daily_discovery(app, background: bool = True) -> int | None:
    with app.app_context():
        settings = get_settings()
        if not settings.daily_enabled:
            current_app.logger.info("Daily discovery skipped: disabled in settings")
            return None
        day_index = datetime.utcnow().timetuple().tm_yday
        countries = settings.countries()
        keywords = settings.keywords()
        selected_countries = [
            countries[(day_index + i) % len(countries)] for i in range(min(3, len(countries)))
        ]
        selected_keywords = [
            keywords[(day_index * 2 + i) % len(keywords)] for i in range(min(3, len(keywords)))
        ]
        queries = []
        for country in selected_countries:
            for keyword in selected_keywords[:2]:
                queries.append(f"{keyword} {country} distributor importer contact")
        params = {
            "countries": selected_countries,
            "buyer_categories": settings.categories()[:4],
            "product_keywords": selected_keywords,
            "technical_terms": [],
            "search_queries": queries[:6],
            "interpreted_by": "scheduler",
            "notes": "Rotating daily discovery across target countries and product keywords.",
        }
        job = SearchJob(
            kind="daily",
            query_text="Daily automatic buyer discovery",
            interpreted=params,
            provider=settings.search_provider,
            max_companies=max(1, min(20, settings.max_new_per_day or 15)),
            status="queued",
            created_by="scheduler",
        )
        db.session.add(job)
        settings.last_daily_run_at = utcnow()
        db.session.commit()
        job_id = job.id
        current_app.logger.info("Daily discovery job %s created with %s queries", job_id, len(queries))

    import threading

    if background:
        threading.Thread(
            target=_run_pipeline, args=(app, job_id), daemon=True, name=f"daily-job-{job_id}"
        ).start()
    else:
        _run_pipeline(app, job_id)
    return job_id


def save_search_result(result_id: int):
    result = db.session.get(SearchResult, result_id)
    if not result:
        return None, "Search result not found."
    if result.company_id:
        return db.session.get(Company, result.company_id), "Company already saved."
    job = db.session.get(SearchJob, result.search_job_id)
    params = (job.interpreted if job else None) or {}
    research = research_company(result.url)
    if not research.get("pages_fetched"):
        return None, "The company website could not be read: " + "; ".join(research.get("errors") or [])
    analysis = result.analysis or analysis_service.analyze_company(research, params)
    company, is_new = _persist_company(
        {"domain": result.domain, "url": result.url, "title": result.title,
         "snippet": result.snippet, "sources": [result.url]},
        research, analysis, job, status="new",
    )
    result.company_id = company.id
    result.outcome = "saved"
    lead = ensure_lead(company)
    log_activity(company, "saved", "Saved manually from search results.", lead=lead)
    db.session.commit()
    return company, "Company saved." if is_new else "Company already existed; linked to existing record."


def reject_search_result(result_id: int) -> str:
    result = db.session.get(SearchResult, result_id)
    if not result:
        return "Search result not found."
    result.outcome = "rejected"
    db.session.commit()
    return "Search result rejected."


def refresh_company(company_id: int):
    company = db.session.get(Company, company_id)
    if not company:
        return None, "Company not found."
    target = safe_http_url(company.website or "")
    if not target and company.normalized_domain:
        target = safe_http_url(f"https://{company.normalized_domain}")
    if not target:
        return company, "No public website is stored for this company."
    research = research_company(target)
    if not research.get("pages_fetched"):
        return company, "Website could not be read: " + "; ".join(research.get("errors") or ["unknown error"])
    params = {
        "countries": [company.country] if company.country else [],
        "buyer_categories": [company.category] if company.category else [],
        "product_keywords": ["fasteners"],
    }
    analysis = analysis_service.analyze_company(research, params)
    _apply_analysis(company, research, analysis)
    sources = [safe_http_url(item) for item in (company.source_urls or []) + (research.get("sources") or [])]
    company.source_urls = list(dict.fromkeys(item for item in sources if item))[:12]
    _upsert_contacts(company, research)
    lead = ensure_lead(company)
    lead.score = company.lead_score
    if lead.status == "new":
        lead.status = "researched"
    log_activity(company, "researched",
                 f"Company profile refreshed. Score {company.lead_score}/100.", lead=lead)
    db.session.commit()
    return company, f"Profile refreshed from {len(research.get('sources') or [])} public page(s)."


def followups_due(days: int = 0):
    today = datetime.utcnow().date()
    return (
        FollowUp.query.filter(FollowUp.done.is_(False), FollowUp.due_date <= today + timedelta(days=days))
        .order_by(FollowUp.due_date.asc())
        .all()
    )
