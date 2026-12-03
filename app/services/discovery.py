from __future__ import annotations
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
from .country_profiles import detect_country, localized_queries
from .qualification import qualify_buyer
from .search_progress import add_event, complete_stage, fail_stage, set_stage
from .search_provider import SearchProviderError, get_provider
from .settings_service import get_settings
from .source_classifier import classify_source, host_of
from .verification import verify_company_country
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


def _raw_host(url: str) -> str:
    try:
        host = urlparse(url if "://" in url else "http://" + url).hostname or ""
    except ValueError:
        return ""
    host = host.lower().strip(".")
    return host[4:] if host.startswith("www.") else host


def _is_directory(url: str) -> bool:
    return classify_source(url)["type"] == "directory"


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
        if not host or host == base_host:
            continue
        if not classify_source(absolute)["is_company"]:
            continue
        if normalize_domain(host) and absolute not in links:
            links.append(absolute)
        if len(links) >= limit:
            break
    return links


def _country_for_query(query: str, countries: list[str]) -> str:
    detected = detect_country(query)
    if detected:
        for country in countries:
            if detected.lower() == country.lower() or detected in country or country in detected:
                return country
        return detected
    return countries[0] if countries else ""


def _target_country(params: dict, candidate: dict) -> str:
    return candidate.get("target_country") or ((params.get("countries") or [""])[0])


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
    company.verification_status = analysis.get("verification_status") or "unverified"
    company.country_evidence = analysis.get("country_evidence") or []
    company.buyer_status = analysis.get("buyer_status") or "unverified"
    company.buyer_status_reason = analysis.get("buyer_status_reason") or ""
    company.source_type = analysis.get("source_type") or "company"
    if company.verification_status == "verified":
        company.verified_at = utcnow()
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
    set_stage(job, "preparing_queries", "running", "Preparing localized search queries.")
    queries = analysis_service.build_queries(params, max_queries=8 if job.kind == "manual" else 6)
    job.queries_total = len(queries)
    per_query = max(2, min(settings.max_results_per_query or 6, 20))
    candidates: dict[str, dict] = {}
    errors: list[str] = []
    raw_count = 0
    complete_stage(
        job, "preparing_queries",
        f"Prepared {len(queries)} search quer{'y' if len(queries) == 1 else 'ies'}.",
    )
    set_stage(job, "searching_sources", "running", "Searching external business sources.")
    db.session.commit()

    def add_candidate(url, title, snippet, source_url, target_country):
        domain = normalize_domain(url)
        if not domain:
            return False
        if any(hint in domain for hint in NON_COMPANY_DOMAIN_HINTS):
            return False
        source = classify_source(url, title or "", snippet or "")
        if not source["is_company"]:
            return False
        if domain in candidates:
            entry = candidates[domain]
            if source_url not in entry["sources"]:
                entry["sources"].append(source_url)
            if len(snippet or "") > len(entry.get("snippet") or ""):
                entry["snippet"] = snippet
            return False
        candidates[domain] = {
            "domain": domain,
            "url": f"https://{domain}",
            "title": clean_text(title, 300),
            "snippet": clean_text(snippet, 500),
            "sources": [source_url],
            "source_type": source["type"],
            "target_country": target_country,
        }
        job.company_sites_found = (job.company_sites_found or 0) + 1
        return True

    for query in queries:
        if job.cancel_requested:
            add_event(job, "searching_sources", "Cancellation requested. Stopping search queries.", level="warning")
            break
        job.current_query = query
        country = _country_for_query(query, params.get("countries") or [])
        add_event(job, "searching_sources", f"Searching: {query}", meta={"query": query, "country": country})
        db.session.commit()
        try:
            rows = provider.search(query, limit=per_query, country=country or None)
        except SearchProviderError as exc:
            errors.append(f"Query '{query}' failed: {exc}")
            _add_source(job.id, f"search:{query}", "search", "error", error=str(exc))
            add_event(job, "searching_sources", f"Search failed for: {query}", level="warning",
                      meta={"query": query, "error": str(exc)})
            job.queries_completed = (job.queries_completed or 0) + 1
            db.session.commit()
            continue
        _add_source(job.id, f"search:{query}", "search", "ok")
        job.queries_completed = (job.queries_completed or 0) + 1
        raw_count += len(rows)
        job.results_found = raw_count
        add_event(job, "searching_sources",
                  f"Received {len(rows)} result(s) for: {query}",
                  meta={"query": query, "results": len(rows)})
        for row in rows:
            url = row.get("url") or ""
            if not url:
                continue
            source = classify_source(url, row.get("title") or "", row.get("snippet") or "")
            if source["type"] == "directory":
                job.directories_found = (job.directories_found or 0) + 1
                add_event(job, "identifying_companies",
                          f"Directory website identified: {host_of(url)}. Extracting listed companies.")
                page = fetch_page(url)
                if not page.get("ok"):
                    _add_source(job.id, url, "directory", "error",
                                http_status=page.get("status"), error=page.get("error"))
                    add_event(job, "identifying_companies",
                              f"Directory could not be read: {host_of(url)}", level="warning")
                    continue
                _add_source(job.id, url, "directory", "ok", http_status=page.get("status"))
                for link in _extract_directory_links(page["html"], page["url"]):
                    add_candidate(link, "", "", url, country)
            elif source["type"] == "data_platform":
                job.data_platforms_found = (job.data_platforms_found or 0) + 1
                _add_source(job.id, url, "data_platform", "skipped",
                            error="Import/export data platform is a discovery source, not a company")
                add_event(job, "identifying_companies",
                          f"Data platform identified and skipped: {host_of(url)}")
            elif source["type"] in ("marketplace", "media", "standards", "unrelated"):
                _add_source(job.id, url, source["type"], "skipped",
                            error=f"Non-company source: {source['type']}")
                add_event(job, "identifying_companies",
                          f"Non-company source skipped: {host_of(url)} ({source['type']})")
            elif normalize_domain(url):
                add_candidate(url, row.get("title"), row.get("snippet"), url, country)
            else:
                _add_source(job.id, url, "search_result", "skipped",
                            error="Non-company or blocked domain")
        db.session.commit()
    complete_stage(
        job, "searching_sources",
        f"Completed {job.queries_completed or 0} of {job.queries_total or 0} search queries.",
    )
    set_stage(job, "identifying_companies", "completed",
              f"Identified {len(candidates)} actual company website(s); "
              f"{job.directories_found or 0} directory page(s) and "
              f"{job.data_platforms_found or 0} data platform(s) were not treated as companies.")
    db.session.commit()
    return candidates, errors, raw_count

def _run_pipeline(app, job_id: int):
    with app.app_context():
        job = db.session.get(SearchJob, job_id)
        if not job:
            return
        if job.cancel_requested:
            job.status = "cancelled"
            job.finished_at = utcnow()
            add_event(job, "preparing_results", "Search cancelled before it started.", level="warning")
            db.session.commit()
            return
        try:
            job.status = "running"
            job.started_at = utcnow()
            set_stage(job, "understanding", "running", "Understanding your search request.")
            db.session.commit()

            settings = get_settings()
            params = job.interpreted or analysis_service.interpret_query(job.query_text or "", settings)
            job.interpreted = params
            countries = params.get("countries") or []
            categories = params.get("buyer_categories") or []
            keywords = params.get("product_keywords") or []
            add_event(job, "understanding", "Search request interpreted from the user query.")
            if countries:
                add_event(job, "understanding", "Target country identified: " + ", ".join(countries))
            if categories:
                add_event(job, "understanding", "Buyer category identified: " + ", ".join(categories[:4]))
            if keywords:
                add_event(job, "understanding", "Product / industry identified: " + ", ".join(keywords[:4]))
            complete_stage(job, "understanding", "Search request understood.")
            db.session.commit()

            try:
                provider = get_provider()
            except SearchProviderError as exc:
                fail_stage(job, "searching_sources", str(exc))
                job.status = "failed"
                job.error = str(exc)
                job.finished_at = utcnow()
                add_event(job, "searching_sources", f"Search provider unavailable: {exc}", level="error")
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
            existing_domains = {
                row[0] for row in Company.query.with_entities(Company.normalized_domain).all()
                if row[0]
            }

            researched = created = 0
            set_stage(job, "researching_companies", "running", "Researching company websites.")
            for domain, candidate in list(candidates.items())[:limit]:
                if job.cancel_requested:
                    add_event(job, "researching_companies",
                              "Cancellation requested. Stopping company research.", level="warning")
                    break
                existing = (
                    Company.query.filter_by(normalized_domain=domain).first()
                    if domain else None
                )
                if existing or domain in existing_domains:
                    job.duplicates_removed = (job.duplicates_removed or 0) + 1
                    add_event(job, "researching_companies",
                              f"Duplicate company detected and skipped: {domain}")
                    job.results.append(SearchResult(
                        title=candidate.get("title"), url=candidate["url"],
                        snippet=candidate.get("snippet"), domain=domain,
                        company_id=existing.id if existing else None, outcome="duplicate",
                        source_type=candidate.get("source_type", "company"),
                        target_country=candidate.get("target_country") or "",
                    ))
                    db.session.commit()
                    continue
                if created >= cap:
                    add_event(job, "researching_companies",
                              "Requested company limit reached; stopping research.", level="warning")
                    break

                job.current_company = (candidate.get("title") or domain)[:255]
                add_event(job, "researching_companies",
                          f"Researching company: {job.current_company}",
                          meta={"domain": domain, "url": candidate["url"]})
                db.session.commit()
                research = research_company(candidate["url"])
                for source in research.get("sources") or []:
                    _add_source(job.id, source, "website", "ok")
                for error in research.get("errors") or []:
                    _add_source(job.id, error.split(":")[0], "website", "error", error=error)
                if not research.get("pages_fetched"):
                    job.results.append(SearchResult(
                        title=candidate.get("title"), url=candidate["url"],
                        snippet=candidate.get("snippet"), domain=domain, outcome="no_data",
                        source_type=candidate.get("source_type", "company"),
                        target_country=candidate.get("target_country") or "",
                        analysis={"errors": research.get("errors") or ["Website could not be read"]},
                    ))
                    add_event(job, "researching_companies",
                              f"Website could not be read: {job.current_company}", level="warning")
                    db.session.commit()
                    continue

                researched += 1
                job.companies_researched = researched
                job.companies_found = researched
                target_country = _target_country(params, candidate)
                result = analysis_service.analyze_company(research, params)
                if candidate.get("source_type", "company") != "company":
                    result["is_relevant"] = False
                    result["buyer_status"] = "not_a_buyer"
                    result["score"] = min(int(result.get("score") or 0), 25)

                set_stage(job, "verifying_locations", "running",
                          f"Checking official company address and country evidence for {job.current_company}.")
                verification = verify_company_country(research, result, target_country)
                result["verification_status"] = verification["status"]
                result["country_evidence"] = verification["evidence"]
                result["verified_country"] = verification["country"]
                if verification["status"] == "verified":
                    result["country"] = target_country
                    job.verified_companies = (job.verified_companies or 0) + 1
                    add_event(job, "verifying_locations",
                              f"Company verified in {target_country}: {job.current_company}")
                else:
                    result["is_relevant"] = False
                    result["score_reasons"] = (result.get("score_reasons") or []) + [
                        "Country verification failed: " + "; ".join(verification["evidence"][:3])
                    ]
                    add_event(job, "verifying_locations",
                              f"Company marked {verification['status']} for {target_country}: "
                              f"{job.current_company}", level="warning",
                              meta={"evidence": verification["evidence"]})

                buyer = qualify_buyer(research, result, candidate.get("source_type", "company"))
                result["buyer_status"] = buyer["status"]
                result["buyer_status_reason"] = buyer["reason"]
                result["buyer_signals"] = buyer["signals"]
                if verification["status"] == "verified" and buyer["status"] in (
                    "confirmed_buyer", "potential_buyer"
                ) and int(result.get("score") or 0) >= AUTO_SAVE_SCORE:
                    job.qualified_buyers = (job.qualified_buyers or 0) + 1
                add_event(job, "qualifying_buyers",
                          f"Company classified as {buyer['status']}: {job.current_company}",
                          meta={"reason": buyer["reason"]})
                set_stage(job, "qualifying_buyers", "running",
                          "Evaluating product relevance and buyer evidence.")

                auto_save = (
                    result.get("is_relevant")
                    and int(result.get("score") or 0) >= AUTO_SAVE_SCORE
                    and verification["status"] == "verified"
                    and buyer["status"] in ("confirmed_buyer", "potential_buyer")
                )
                search_result = SearchResult(
                    title=candidate.get("title") or research.get("name"),
                    url=candidate["url"],
                    snippet=candidate.get("snippet"),
                    domain=domain,
                    source_type=candidate.get("source_type", "company"),
                    target_country=target_country,
                    verification_status=verification["status"],
                    buyer_status=buyer["status"],
                    analysis=result,
                )
                if auto_save and created < cap:
                    company, is_new = _persist_company(candidate, research, result, job)
                    search_result.company_id = company.id
                    search_result.outcome = "saved" if is_new else "duplicate"
                    if is_new:
                        created += 1
                        existing_domains.add(domain)
                        add_event(job, "qualifying_buyers",
                                  f"Qualified buyer saved: {company.name}")
                    else:
                        job.duplicates_removed = (job.duplicates_removed or 0) + 1
                else:
                    search_result.outcome = (
                        "unverified" if verification["status"] != "verified" else "low_relevance"
                    )
                    add_event(job, "qualifying_buyers",
                              f"Company not saved ({search_result.outcome}): {job.current_company}",
                              level="warning")
                job.results.append(search_result)
                job.companies_found = researched
                job.new_companies = created
                job.current_company = ""
                db.session.commit()

            complete_stage(job, "researching_companies",
                           f"Researched {researched} company website(s).")
            complete_stage(job, "verifying_locations",
                           f"Verified {job.verified_companies or 0} company location(s).")
            complete_stage(job, "qualifying_buyers",
                           f"Identified {job.qualified_buyers or 0} qualified potential buyer(s).")
            set_stage(job, "preparing_results", "running", "Preparing final lead list.")
            job.companies_found = researched
            job.new_companies = created
            job.current_company = ""
            job.current_query = ""
            job.status = "cancelled" if job.cancel_requested else "completed"
            job.finished_at = utcnow()
            if errors:
                job.error = "Some searches failed:\n" + "\n".join(errors[:8])
            complete_stage(
                job, "preparing_results",
                f"Search finished with {created} new lead(s)."
                if job.status == "completed" else "Search cancelled after partial results.",
            )
            add_event(job, "preparing_results",
                      "Search completed." if job.status == "completed" else "Search cancelled.",
                      level="info")
            db.session.commit()
            current_app.logger.info(
                "Search job %s finished: %s raw results, %s researched, %s verified, %s new companies",
                job.id, raw_count, researched, job.verified_companies or 0, created,
            )
        except Exception as exc:  # noqa: BLE001 - job must record its own failure
            db.session.rollback()
            job = db.session.get(SearchJob, job_id)
            if job:
                job.status = "failed"
                job.error = f"{type(exc).__name__}: {clean_text(str(exc), 500)}"
                job.finished_at = utcnow()
                fail_stage(job, job.current_stage or "preparing_results", "Search failed.")
                add_event(job, job.current_stage or "preparing_results",
                          "Search failed due to an internal error. Check the application log.",
                          level="error")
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
            for query in localized_queries(country, selected_keywords, [], limit=2):
                if query not in queries:
                    queries.append(query)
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


def cancel_search_job(job_id: int) -> tuple[bool, str]:
    job = db.session.get(SearchJob, job_id)
    if not job:
        return False, "Search job not found."
    if job.status in ("completed", "failed", "cancelled"):
        return False, "This search has already finished."
    job.cancel_requested = True
    if job.status == "queued":
        job.status = "cancelled"
        job.finished_at = utcnow()
        add_event(job, "preparing_results", "Search cancelled before it started.", level="warning")
    else:
        job.status = "cancelling"
        add_event(job, "preparing_results", "Cancellation requested. Finishing current step.", level="warning")
    db.session.commit()
    return True, "Cancellation requested."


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
    target_country = result.target_country or ((params.get("countries") or [""])[0])
    verification = verify_company_country(research, analysis, target_country)
    analysis["verification_status"] = verification["status"]
    analysis["country_evidence"] = verification["evidence"]
    if verification["status"] != "verified":
        return None, "Company country could not be verified for " + (target_country or "the target market") + "."
    buyer = qualify_buyer(research, analysis, result.source_type or "company")
    analysis["buyer_status"] = buyer["status"]
    if buyer["status"] not in ("confirmed_buyer", "potential_buyer"):
        return None, "Company does not have enough evidence of a buyer or distribution role."
    result.analysis = analysis
    result.verification_status = verification["status"]
    result.buyer_status = buyer["status"]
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
    target_country = company.country or ((params.get("countries") or [""])[0])
    verification = verify_company_country(research, analysis, target_country)
    analysis["verification_status"] = verification["status"]
    analysis["country_evidence"] = verification["evidence"]
    if verification["status"] == "verified":
        analysis["country"] = target_country
    elif verification["status"] == "foreign":
        analysis["country"] = verification["country"]
    buyer = qualify_buyer(research, analysis, company.source_type or "company")
    analysis["buyer_status"] = buyer["status"]
    analysis["buyer_status_reason"] = buyer["reason"]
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
