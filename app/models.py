from sqlalchemy import Index, UniqueConstraint

from .extensions import db
from .utils import dedupe_key, utcnow


DEFAULT_COUNTRIES = [
    "Germany", "Italy", "France", "Poland", "Netherlands",
    "United Kingdom", "United States", "Canada",
]

DEFAULT_BUYER_CATEGORIES = [
    "Fastener importer", "Fastener distributor", "Industrial wholesaler",
    "Fastener stockist", "OEM manufacturer", "Automotive component manufacturer",
    "Industrial supplier", "Engineering procurement company",
]

DEFAULT_KEYWORDS = [
    "Fastener importer", "Fastener distributor", "Industrial fastener wholesaler",
    "Stainless steel fastener supplier", "DIN fastener distributor",
    "Metric fastener importer", "Industrial component distributor",
    "Automotive fastener supplier", "A2 stainless steel fasteners",
    "A4 stainless steel fasteners",
]

LEAD_STATUSES = [
    ("new", "New"),
    ("researched", "Researched"),
    ("contact_identified", "Contact Identified"),
    ("draft_ready", "Draft Ready"),
    ("contacted", "Contacted"),
    ("replied", "Replied"),
    ("supplier_qualification", "Supplier Qualification"),
    ("rfq_received", "RFQ Received"),
    ("quotation_sent", "Quotation Sent"),
    ("negotiation", "Negotiation"),
    ("po_received", "PO Received"),
    ("repeat_buyer", "Repeat Buyer"),
    ("not_a_fit", "Not a Fit"),
    ("opted_out", "Opted Out"),
]
LEAD_STATUS_MAP = dict(LEAD_STATUSES)


class Company(db.Model):
    __tablename__ = "companies"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    website = db.Column(db.String(500))
    normalized_domain = db.Column(db.String(255), index=True)
    dedupe_key = db.Column(db.String(320), nullable=False, unique=True)
    country = db.Column(db.String(120), index=True)
    city = db.Column(db.String(120))
    description = db.Column(db.Text)
    category = db.Column(db.String(120))
    products = db.Column(db.Text)
    fastener_relevance = db.Column(db.Text)
    purchasing_requirements = db.Column(db.Text)
    product_compatibility = db.Column(db.Text)
    email = db.Column(db.String(255))
    phone = db.Column(db.String(80))
    contact_page = db.Column(db.String(500))
    procurement_contact = db.Column(db.String(255))
    linkedin_url = db.Column(db.String(500))
    source_urls = db.Column(db.JSON, default=list)
    discovered_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    last_researched_at = db.Column(db.DateTime)
    lead_score = db.Column(db.Integer, default=0, nullable=False, index=True)
    qualification = db.Column(db.String(40))
    score_reasons = db.Column(db.JSON, default=list)
    missing_info = db.Column(db.JSON, default=list)
    recommended_action = db.Column(db.String(255))
    research_summary = db.Column(db.Text)
    analysis_source = db.Column(db.String(40), default="none")
    verification_status = db.Column(db.String(30), default="unverified", nullable=False, index=True)
    country_evidence = db.Column(db.JSON, default=list)
    buyer_status = db.Column(db.String(30), default="unverified", nullable=False, index=True)
    buyer_status_reason = db.Column(db.Text)
    source_type = db.Column(db.String(30), default="company")
    verified_at = db.Column(db.DateTime)
    status = db.Column(db.String(30), default="new", nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    contacts = db.relationship("Contact", back_populates="company", cascade="all, delete-orphan")
    lead = db.relationship("Lead", back_populates="company", uselist=False, cascade="all, delete-orphan")
    drafts = db.relationship("EmailDraft", back_populates="company", cascade="all, delete-orphan")
    activities = db.relationship("Activity", back_populates="company", cascade="all, delete-orphan")
    followups = db.relationship("FollowUp", back_populates="company", cascade="all, delete-orphan")

    __table_args__ = (Index("ix_companies_status_score", "status", "lead_score"),)

    def set_identity(self, name: str, website: str, country: str, domain: str):
        from .services.url_guard import safe_http_url

        self.name = (name or domain or "Unknown company").strip()[:255]
        self.website = (safe_http_url(website) or "")[:500] or None
        self.country = (country or "").strip()[:120] or None
        self.normalized_domain = domain or None
        self.dedupe_key = dedupe_key(domain, self.name, self.country or "")

    def to_summary(self):
        return {
            "id": self.id,
            "name": self.name,
            "website": self.website,
            "country": self.country,
            "city": self.city,
            "category": self.category,
            "lead_score": self.lead_score,
            "qualification": self.qualification,
            "verification_status": self.verification_status,
            "buyer_status": self.buyer_status,
            "status": self.status,
        }


class Contact(db.Model):
    __tablename__ = "contacts"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(200))
    role = db.Column(db.String(150))
    email = db.Column(db.String(255))
    phone = db.Column(db.String(80))
    linkedin_url = db.Column(db.String(500))
    source_url = db.Column(db.String(500))
    is_public = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    company = db.relationship("Company", back_populates="contacts")


class Lead(db.Model):
    __tablename__ = "leads"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, unique=True)
    status = db.Column(db.String(40), default="new", nullable=False, index=True)
    score = db.Column(db.Integer, default=0)
    last_contact_date = db.Column(db.DateTime)
    next_follow_up_date = db.Column(db.Date, index=True)
    notes = db.Column(db.Text)
    rfq_details = db.Column(db.Text)
    quotation_ref = db.Column(db.String(120))
    order_status = db.Column(db.String(120))
    last_activity_at = db.Column(db.DateTime, default=utcnow)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    company = db.relationship("Company", back_populates="lead")
    followups = db.relationship("FollowUp", back_populates="lead", cascade="all, delete-orphan")
    drafts = db.relationship("EmailDraft", back_populates="lead")

    @property
    def status_label(self):
        return LEAD_STATUS_MAP.get(self.status, self.status)


class SearchJob(db.Model):
    __tablename__ = "search_jobs"

    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(20), default="manual", nullable=False)
    query_text = db.Column("query", db.Text)
    interpreted = db.Column(db.JSON, default=dict)
    provider = db.Column(db.String(40))
    max_companies = db.Column(db.Integer, default=15)
    status = db.Column(db.String(20), default="queued", nullable=False, index=True)
    error = db.Column(db.Text)
    results_found = db.Column(db.Integer, default=0)
    companies_found = db.Column(db.Integer, default=0)
    new_companies = db.Column(db.Integer, default=0)
    queries_total = db.Column(db.Integer, default=0)
    queries_completed = db.Column(db.Integer, default=0)
    directories_found = db.Column(db.Integer, default=0)
    data_platforms_found = db.Column(db.Integer, default=0)
    company_sites_found = db.Column(db.Integer, default=0)
    companies_researched = db.Column(db.Integer, default=0)
    verified_companies = db.Column(db.Integer, default=0)
    qualified_buyers = db.Column(db.Integer, default=0)
    duplicates_removed = db.Column(db.Integer, default=0)
    current_stage = db.Column(db.String(40), default="queued")
    current_query = db.Column(db.Text)
    current_company = db.Column(db.String(255))
    stage_state = db.Column(db.JSON, default=dict)
    cancel_requested = db.Column(db.Boolean, default=False, nullable=False)
    created_by = db.Column(db.String(60))
    started_at = db.Column(db.DateTime)
    finished_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    results = db.relationship("SearchResult", back_populates="job", cascade="all, delete-orphan")
    sources = db.relationship("SourceRecord", back_populates="job", cascade="all, delete-orphan")
    events = db.relationship(
        "SearchProgressEvent", back_populates="job", cascade="all, delete-orphan",
        order_by="SearchProgressEvent.created_at",
    )

    @property
    def duration_seconds(self):
        if self.started_at and self.finished_at:
            return round((self.finished_at - self.started_at).total_seconds(), 1)
        return None


class SearchResult(db.Model):
    __tablename__ = "search_results"

    id = db.Column(db.Integer, primary_key=True)
    search_job_id = db.Column(db.Integer, db.ForeignKey("search_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(500))
    url = db.Column(db.String(700))
    snippet = db.Column(db.Text)
    domain = db.Column(db.String(255))
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="SET NULL"))
    outcome = db.Column(db.String(30), default="pending")
    source_type = db.Column(db.String(30), default="company")
    target_country = db.Column(db.String(120))
    verification_status = db.Column(db.String(30), default="unverified")
    buyer_status = db.Column(db.String(30), default="unverified")
    analysis = db.Column(db.JSON, default=dict)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    job = db.relationship("SearchJob", back_populates="results")
    company = db.relationship("Company")


class SourceRecord(db.Model):
    __tablename__ = "source_records"

    id = db.Column(db.Integer, primary_key=True)
    search_job_id = db.Column(db.Integer, db.ForeignKey("search_jobs.id", ondelete="CASCADE"), index=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="SET NULL"))
    url = db.Column(db.String(700))
    kind = db.Column(db.String(40))
    http_status = db.Column(db.Integer)
    status = db.Column(db.String(30), default="ok")
    error = db.Column(db.Text)
    fetched_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    job = db.relationship("SearchJob", back_populates="sources")


class SearchProgressEvent(db.Model):
    __tablename__ = "search_progress_events"

    id = db.Column(db.Integer, primary_key=True)
    search_job_id = db.Column(
        db.Integer, db.ForeignKey("search_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage = db.Column(db.String(40), nullable=False, index=True)
    event_type = db.Column(db.String(30), default="activity", nullable=False)
    level = db.Column(db.String(20), default="info", nullable=False)
    message = db.Column(db.Text, nullable=False)
    meta = db.Column(db.JSON, default=dict)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    job = db.relationship("SearchJob", back_populates="events")


class EmailDraft(db.Model):
    __tablename__ = "email_drafts"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id", ondelete="SET NULL"))
    contact_id = db.Column(db.Integer, db.ForeignKey("contacts.id", ondelete="SET NULL"))
    to_email = db.Column(db.String(255))
    subject = db.Column(db.String(300))
    body = db.Column(db.Text)
    status = db.Column(db.String(20), default="draft", nullable=False, index=True)
    ai_generated = db.Column(db.Boolean, default=False)
    provider = db.Column(db.String(40))
    provider_message_id = db.Column(db.String(255))
    mailbox_saved = db.Column(db.Boolean, default=False)
    mailbox_note = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)
    sent_at = db.Column(db.DateTime)

    company = db.relationship("Company", back_populates="drafts")
    lead = db.relationship("Lead", back_populates="drafts")
    contact = db.relationship("Contact")


class EmailMessage(db.Model):
    __tablename__ = "email_messages"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="SET NULL"), index=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id", ondelete="SET NULL"))
    direction = db.Column(db.String(10), default="out")
    provider = db.Column(db.String(40))
    provider_uid = db.Column(db.String(120))
    message_id = db.Column(db.String(255))
    from_addr = db.Column(db.String(255))
    to_addr = db.Column(db.String(255))
    subject = db.Column(db.String(300))
    body = db.Column(db.Text)
    snippet = db.Column(db.Text)
    classification = db.Column(db.String(40))
    classification_summary = db.Column(db.Text)
    received_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    company = db.relationship("Company")
    lead = db.relationship("Lead")

    __table_args__ = (UniqueConstraint("provider", "provider_uid", name="uq_email_provider_uid"),)


class Activity(db.Model):
    __tablename__ = "activities"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id", ondelete="SET NULL"))
    kind = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text)
    meta = db.Column(db.JSON, default=dict)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    company = db.relationship("Company", back_populates="activities")


class FollowUp(db.Model):
    __tablename__ = "follow_ups"

    id = db.Column(db.Integer, primary_key=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    due_date = db.Column(db.Date, nullable=False, index=True)
    note = db.Column(db.Text)
    done = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    completed_at = db.Column(db.DateTime)

    lead = db.relationship("Lead", back_populates="followups")
    company = db.relationship("Company", back_populates="followups")


class UserSettings(db.Model):
    __tablename__ = "user_settings"

    id = db.Column(db.Integer, primary_key=True)
    daily_enabled = db.Column(db.Boolean, default=True, nullable=False)
    daily_time = db.Column(db.String(5), default="08:30")
    target_countries = db.Column(db.JSON, default=lambda: list(DEFAULT_COUNTRIES))
    buyer_categories = db.Column(db.JSON, default=lambda: list(DEFAULT_BUYER_CATEGORIES))
    product_keywords = db.Column(db.JSON, default=lambda: list(DEFAULT_KEYWORDS))
    max_new_per_day = db.Column(db.Integer, default=15)
    max_results_per_query = db.Column(db.Integer, default=6)
    groq_model = db.Column(db.String(120))
    search_provider = db.Column(db.String(40), default="tavily")
    timezone = db.Column(db.String(80), default="Asia/Kolkata")
    last_daily_run_at = db.Column(db.DateTime)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    def countries(self):
        return self.target_countries or list(DEFAULT_COUNTRIES)

    def keywords(self):
        return self.product_keywords or list(DEFAULT_KEYWORDS)

    def categories(self):
        return self.buyer_categories or list(DEFAULT_BUYER_CATEGORIES)


class TelegramUser(db.Model):
    __tablename__ = "telegram_users"

    id = db.Column(db.Integer, primary_key=True)
    telegram_id = db.Column(db.String(40), nullable=False, unique=True)
    username = db.Column(db.String(120))
    first_name = db.Column(db.String(120))
    is_authorized = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    last_seen_at = db.Column(db.DateTime)


class EmailAccount(db.Model):
    __tablename__ = "email_accounts"

    id = db.Column(db.Integer, primary_key=True)
    provider = db.Column(db.String(60), default="custom")
    email_address = db.Column(db.String(255), nullable=False, unique=True)
    display_name = db.Column(db.String(120))
    imap_host = db.Column(db.String(255))
    imap_port = db.Column(db.Integer, default=993)
    smtp_host = db.Column(db.String(255))
    smtp_port = db.Column(db.Integer, default=587)
    username = db.Column(db.String(255))
    use_ssl = db.Column(db.Boolean, default=True)
    smtp_starttls = db.Column(db.Boolean, default=True)
    auth_method = db.Column(db.String(40), default="app_password")
    is_active = db.Column(db.Boolean, default=False, nullable=False)
    last_tested_at = db.Column(db.DateTime)
    last_test_status = db.Column(db.String(20))
    last_test_message = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class IntegrationCheck(db.Model):
    __tablename__ = "integration_checks"

    name = db.Column(db.String(40), primary_key=True)
    last_attempt_at = db.Column(db.DateTime)
    last_success_at = db.Column(db.DateTime)
    last_status = db.Column(db.String(20), default="untested", nullable=False)
    last_message = db.Column(db.String(300))
