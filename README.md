# Nirmal AI Sales Assistant

A working B2B sales workspace for **Nirmal Precision Private Limited**, an Indian
manufacturer and exporter of industrial fasteners (metric M4–M36, DIN standard,
carbon steel, SS303/304/316, A2/A4 stainless and custom components).

The application discovers international fastener buyers from live public web search,
researches their websites, scores their relevance, stores public purchasing contacts,
writes personalised Groq emails, and tracks the conversation from first contact to
purchase order. It is a focused MVP, not a generic CRM.

> Every company shown in the interface comes from a real search. The application never
> seeds fake leads. When a search finds nothing, it says so.

---

## Contents

1. [What works](#what-works)
2. [How discovery works](#how-discovery-works)
3. [Quick start](#quick-start)
4. [Configuration](#configuration)
5. [Integration setup](#integration-setup)
6. [Using the app](#using-the-app)
7. [Telegram commands](#telegram-commands)
8. [Scoring and data honesty](#scoring-and-data-honesty)
9. [Security](#security)
10. [Testing](#testing)
11. [Production notes](#production-notes)
12. [Troubleshooting](#troubleshooting)
13. [Project layout](#project-layout)
14. [Known limitations](#known-limitations)

---

## What works

| Area | Implemented |
| --- | --- |
| Dashboard | Real counts for today's discoveries, drafts, follow-ups, replies and RFQ-stage leads. Prominent quick actions. Honest empty states. |
| Find Buyers | Natural-language search. Groq interprets country, buyer type and product terms, generates queries, calls a live search API, researches company websites and ranks results. Nothing is filtered from the local database. |
| Daily discovery | APScheduler job at a configurable time and timezone. Rotates target countries and product keywords. Deduplicates by normalised domain and name/country. Sends a Telegram summary. |
| Company intelligence | Public description, products, category, country/city, public email/phone, contact page, LinkedIn if found, source URLs, discovery date, last researched date, score, score reasons, missing information and recommended next action. **Research company** refreshes without creating duplicates. |
| Lead scoring | Transparent 100-point rubric: product relevance 30, buyer relevance 25, geography 15, purchasing evidence 15, contact availability 10, information quality 5. Groq explains the score. A clearly labelled heuristic pre-screen is used only when Groq is not configured. |
| Email workspace | Groq-personalised drafts, regenerate, rewrite shorter/more technical/more formal, new subject, edit recipient/subject/body, save locally, save to the mailbox Drafts folder where IMAP supports it, delete, and send only after explicit review + confirmation. |
| Replies | IMAP reply import where the provider supports IMAP. SMTP alone cannot read replies. |
| Pipeline | 14 statuses from New through Repeat Buyer, including Not a Fit and Opted Out. Notes, RFQ details, quotation reference, order status, last contact, next follow-up and activity history. |
| Telegram | Authorised-user-only bot with search, leads, drafts, rewrite, today, follow-ups, RFQ and two-stage draft approval/sending. Uses the same Flask database. |
| Security | Login, CSRF, rate limiting, server-side secrets encrypted at rest, security headers, HttpOnly/SameSite session cookie, authorised Telegram checks, input validation, logging. |

---

## How discovery works

```
natural-language request
        │
        ▼
Groq query interpretation  ──►  country / buyer type / product terms / search queries
        │
        ▼
configured search API (Firecrawl, Brave, SerpAPI or Tavily)
        │
        ▼
candidate company domains (directories are followed one level)
        │
        ▼
robots.txt-aware public website fetch (home, contact, about, products)
        │
        ▼
public facts: description, products, emails, phones, address clues
        │
        ▼
Groq analysis + 100-point scoring   (heuristic only if Groq is absent)
        │
        ▼
dedupe by normalised domain / name+country
        │
        ▼
SQLite database ──► dashboard ──► Telegram summary
```

Groq never pretends to browse. External results are retrieved first, then passed to
Groq for interpretation, analysis and writing.

---

## Quick start

Requirements: Python 3.10+ (developed on 3.13), pip, internet access.

```bash
cd AI-sales-agent-NPL
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# edit .env — at minimum set ADMIN_PASSWORD, GROQ_API_KEY and one search key

python run.py
```

Open <http://localhost:12000> and sign in with `ADMIN_USERNAME` / `ADMIN_PASSWORD`
(defaults: `admin` and the value in `.env`). If `ADMIN_PASSWORD` is omitted, a random
password is generated and printed in the server log on first start.

The SQLite database and logs are created under `instance/` on first run:

```
instance/nirmal.db     SQLite database
instance/app.log       rotating application log
instance/server.log    only if you start with the command shown in this README
instance/secret_key    persistent Flask secret when SECRET_KEY is unset
```

`.env` and `instance/` are gitignored. Never commit them.

### First useful session

1. Open **Settings → Groq & search credentials**, paste a Groq key and a search key,
   then use **Test connection** on both cards.
2. Open **Find Buyers** and search:
   `Find stainless steel fastener distributors in Germany`.
3. Review the results, open a company, press **Research company**, then **Write email**.
4. Configure the business mailbox in **Settings → Business email**, run **Test connection**,
   then generate/edit/send a draft.
5. Optional: connect Telegram, then send `/find Poland DIN 933 distributors`.

---

## Configuration

Copy `.env.example` to `.env`. Secrets can also be entered in the Settings page; values
saved there are encrypted in the database and are never rendered back to the browser.

| Variable | Required | Purpose |
| --- | --- | --- |
| `SECRET_KEY` | Recommended | Flask session/CSRF secret. If empty, a persistent key is generated in `instance/secret_key`. |
| `ADMIN_USERNAME` | No | Dashboard login. Default `admin`. |
| `ADMIN_PASSWORD` | Recommended | Dashboard password. If empty, a generated password is printed once in the log. |
| `DATABASE_URL` | No | Default `sqlite:///instance/nirmal.db`. Any SQLAlchemy URL works; see MySQL notes. |
| `GROQ_API_KEY` | Yes for AI | Groq key. Without it search and research still work with a labelled heuristic pre-screen; AI email generation is disabled. |
| `GROQ_MODEL` | No | Leave blank to auto-select an available Groq chat model. You can also use **Load available models** in Settings. |
| `SEARCH_PROVIDER` | No | `firecrawl` (default), `brave`, `serpapi` or `tavily`. |
| `SEARCH_API_KEY` | Yes for live search | Key for the selected provider. |
| `FIRECRAWL_API_KEY` / `BRAVE_API_KEY` / `SERPAPI_API_KEY` / `TAVILY_API_KEY` | No | Provider-specific overrides used when `SEARCH_API_KEY` is empty. |
| `TELEGRAM_BOT_TOKEN` | No | BotFather token. |
| `TELEGRAM_ALLOWED_USER_IDS` | No | Comma-separated numeric Telegram IDs allowed to use the bot. |
| `APP_BASE_URL` | No | Public base URL used for Telegram “open in dashboard” buttons. |
| `SCHEDULER_TIMEZONE` | No | Default timezone for the daily job. The Settings page overrides it. |
| `DISABLE_BACKGROUND_JOBS` | No | `1` disables APScheduler and Telegram polling (useful for tests or extra web workers). |
| `SESSION_COOKIE_SECURE` | Production | Set `1` behind HTTPS. |
| `PORT` | No | Default `12000`. |
| `FLASK_DEBUG` | No | `1` enables Flask debug; keep `0` in production. |
| `EMAIL_ADDRESS`, `EMAIL_PASSWORD`, `EMAIL_IMAP_HOST`, `EMAIL_IMAP_PORT`, `EMAIL_SMTP_HOST`, `EMAIL_SMTP_PORT`, `EMAIL_USERNAME`, `EMAIL_AUTH_METHOD`, `EMAIL_PROVIDER`, `EMAIL_DISPLAY_NAME` | No | Optional first-run mailbox seed. The password is encrypted before storage. The Settings page is the normal way to configure email. |

Provider-specific search keys can be stored in `.env` or in Settings. The Settings page
shows whether a key came from the environment or from encrypted settings, and never
shows the full value again.

---

## Integration setup

### Groq (the only LLM provider)

1. Create an API key at <https://console.groq.com/keys>.
2. Put it in `.env` as `GROQ_API_KEY=...`, or paste it in **Settings → Groq & search
   credentials**.
3. Leave `GROQ_MODEL` blank to auto-select a currently available chat model. The client
   queries Groq's model list and prefers a known general-purpose chat model. You can
   choose a specific model with `GROQ_MODEL` or the Settings page.
4. Press **Test connection**. The app lists models and performs one small JSON
   completion. If the account cannot access a model, the error is shown without
   exposing the key.

There is no OpenAI/Gemini/Claude fallback. If Groq is not configured, the interface
clearly labels the heuristic pre-screen as “AI not used”, and email generation/rewrite
returns an explicit setup error.

### Search provider

Choose one and supply its key:

| Provider | Key | Notes |
| --- | --- | --- |
| Firecrawl | `FIRECRAWL_API_KEY` or `SEARCH_API_KEY` | Default. Uses `/v2/search` with a `/v1/search` fallback. |
| Brave Search | `BRAVE_API_KEY` | Brave web search API. |
| SerpAPI | `SERPAPI_API_KEY` | Google results through SerpAPI. |
| Tavily | `TAVILY_API_KEY` | Tavily search API. |

Press **Test connection** in Settings. The provider is called with a small real query;
a failure is reported honestly. Search results are deduplicated by normalised domain,
and known directories are followed one level to find company websites rather than being
saved as companies.

Country targeting is expressed in the generated query text. Firecrawl's search API does
not accept a country filter, so geographic suitability is scored from the company's
public website (TLD and visible address information) rather than assumed from the query.

### Business email

The app supports any IMAP/SMTP mailbox. Settings provides presets for:

- Namecheap Private Email
- cPanel / hosting mailbox
- Google Workspace / Gmail
- Microsoft 365 / Outlook
- Zoho Mail
- Other IMAP/SMTP provider

Fill in email address, display name, incoming server/port, outgoing server/port,
username, app password and SSL/STARTTLS options. **Save email account**, then **Test
connection**. The test logs in to IMAP, opens INBOX read-only, logs in to SMTP and runs a
NOOP. Sending is enabled only when both tests pass.

Provider notes:

- Google Workspace and Microsoft 365 normally require an **app password** (or OAuth,
  which is not implemented in this MVP). The UI marks OAuth as pending.
- cPanel and Namecheap use the mailbox password, usually over SSL on 993/465.
- SMTP sends mail but cannot read replies. Reply import uses IMAP and only works when
  the provider exposes IMAP.
- Saving a draft to the mailbox uses IMAP `APPEND` to the Drafts folder. If that fails,
  the app says so and the draft remains in the local database. It never claims a
  mailbox save that did not happen.
- Sent messages are recorded locally with the SMTP Message-ID. Whether the provider
  also stores a copy in its Sent folder is provider-dependent.

Credentials are encrypted at rest with Fernet (`cryptography`) using a key derived from
`SECRET_KEY`. They are never sent to frontend JavaScript or rendered into HTML.

### Telegram

1. In Telegram, talk to **@BotFather**, run `/newbot`, and copy the token.
2. Put it in `.env` as `TELEGRAM_BOT_TOKEN=...`, or paste it in
   **Settings → Telegram assistant**.
3. Find your numeric Telegram user ID (for example by messaging `@userinfobot`) and put
   it in `TELEGRAM_ALLOWED_USER_IDS=123456789`. Multiple IDs are comma-separated.
4. Open your bot and press **Start**. A bot cannot message a user who has not started it.
5. Press **Test bot**. It calls `getMe` and reports the bot username.
6. Set `APP_BASE_URL` if you want “open in dashboard” buttons to work.

The app uses **long polling** by default. This is appropriate for local development and
single-process deployments. An HTTPS webhook is not implemented; if you deploy behind a
public HTTPS endpoint you can still use polling, or add a webhook receiver as a separate
worker.

Only IDs in `TELEGRAM_ALLOWED_USER_IDS` (or explicitly authorised rows in the
`telegram_users` table) may use the bot. Unauthorised users are told their own ID so the
administrator can add it.

### Daily discovery

Configure in **Settings → Daily discovery**:

- on/off
- run time (24-hour `HH:MM`)
- IANA timezone
- target countries
- buyer categories
- product keywords
- maximum new companies per day
- search results per query

The scheduler runs inside the Flask process. With multiple web workers, run the
scheduler in exactly one process, or set `DISABLE_BACKGROUND_JOBS=1` on the web workers
and run a dedicated scheduler process. The **Run daily discovery now** button starts the
same job immediately.

The daily job rotates countries and keywords by day so it does not repeat the same six
queries forever. It still deduplicates every company it finds.

---

## Using the app

### Find Buyers

Type a natural-language request, for example:

- Find stainless steel fastener importers in Germany.
- Find DIN 933 and DIN 934 distributors in the USA.
- Find fastener wholesalers in Poland.
- Find automotive fastener buyers in Italy.
- Find companies importing A2 and A4 fasteners.
- Find industrial distributors in Canada.
- Find companies supplying metric fasteners to OEM manufacturers.
- Find fastener distributors with purchasing departments in France.

The job runs in a background thread. The page polls job status and shows each result
with its source URL, score, qualification, reasons and missing information. From a
result you can **Save**, **Reject**, or **Research** the company.

### Company profile

Shows public facts separately from the AI assessment. Use **Research company** to
refresh from the public website. It updates the existing record; it never creates a
duplicate. Use the pipeline status selector, notes/RFQ/quotation fields and follow-up
form to keep the sales context.

### Email workspace

- **Drafts**, **Sent**, **Replies**, **Follow-ups** tabs.
- Generate a personalised email from a company or from a draft.
- Rewrite: shorter, more technical, more professional, new subject.
- Edit recipient, subject and body. Save locally. Optionally save to the mailbox Drafts
  folder.
- Sending requires the **reviewed** checkbox and an explicit confirmation. The server
  checks `confirm=yes` and `reviewed=on`; a single accidental click cannot send.
- After sending, the lead moves to **Contacted**, a follow-up is scheduled seven days
  out, and an activity record is written.
- **Check replies** imports recent INBOX messages over IMAP, links them to companies by
  sender domain or known contact email, moves the lead to **Replied**, and schedules a
  follow-up.

### Pipeline and follow-ups

The pipeline has four visual groups (Discovery, Outreach, Qualification, Outcome) and
14 statuses. Change status from the pipeline card or the company page. Follow-ups can be
completed from the company page, the follow-ups page or the pipeline.

---

## Telegram commands

| Command | Action |
| --- | --- |
| `/start` | Welcome and command summary. |
| `/help` | Full command list. |
| `/find Germany stainless steel fastener importers` | Start a live search on the shared backend. |
| `/leads` | Newest qualified companies with scores. |
| `/drafts` | Drafts awaiting review. |
| `/draft 12` | Full draft with Approve / Reject / Rewrite buttons. |
| `/rewrite 12` | Regenerate a draft with Groq. |
| `/today` | Today's discovery summary and drafts/follow-ups due. |
| `/followups` | Follow-ups due today or overdue. |
| `/rfq` | Leads at RFQ, quotation, negotiation or PO stage. |

Sending from Telegram is deliberately two-stage:

1. **Approve draft** changes the status to approved and returns a one-time
   **CONFIRM SEND** button.
2. **CONFIRM SEND** is bound to a short-lived nonce. Only then does the server call the
   same `send_draft()` used by the web UI.

An expired or reused confirmation is rejected. The bot never sends from a single button
press.

---

## Scoring and data honesty

The score is an assessment of public evidence, not verified purchasing intent.

| Criterion | Max |
| --- | --- |
| Fastener product relevance | 30 |
| Buyer / distributor relevance | 25 |
| Geographic suitability | 15 |
| Evidence of industrial purchasing or distribution | 15 |
| Availability of relevant business contact information | 10 |
| Website and company information quality | 5 |

The UI shows the score, qualification band (High / Medium / Low / Not a fit), reasons,
missing information and a recommended next action. The company profile labels the
assessment as **Groq analysis** or **Heuristic pre-screen · AI not used**.

The application never invents contact names, emails, phone numbers, import volumes,
customer relationships, certifications, product availability, delivery commitments or
prices. If a fact is not in the public text, it appears under **Missing information**.
Public facts and AI assessment are visually separated.

Deduplication uses:

- normalised domain (lowercase, `www.` stripped, tracking parameters removed), and
- a name + country fallback key.

`Company.dedupe_key` is unique in the database, and the discovery pipeline checks both
the domain and the key before inserting. Repeating the same search produces
`duplicate` results, not new companies.

---

## Security

- Dashboard login with a password hash. `ADMIN_PASSWORD` bootstraps the first hash.
- CSRF protection on all state-changing requests, including JSON APIs (the frontend
  sends `X-CSRFToken`).
- Rate limits on searches, generation, sending, settings and connection tests.
- Secrets stored server-side and encrypted at rest; only masked values are shown.
- Session cookie: `HttpOnly`, `SameSite=Lax`, 12-hour lifetime. Set
  `SESSION_COOKIE_SECURE=1` behind HTTPS.
- Security headers: CSP, `X-Content-Type-Options`, `X-Frame-Options`, referrer policy.
- Input validation for email addresses, header injection, timezone, daily time, provider
  names, ports, numeric Telegram IDs and status values.
- Telegram user allowlist.
- Email sending requires an active, tested mailbox and explicit confirmation.
- Errors are logged to `instance/app.log`; API errors return generic messages without
  secrets.
- `.env` and `instance/` are gitignored. Do not commit them.

If you expose the app publicly, put it behind HTTPS and a reverse proxy, set
`SESSION_COOKIE_SECURE=1`, use a strong `SECRET_KEY` and `ADMIN_PASSWORD`, and run it
with a production WSGI server.

---

## Testing

The automated suite uses Flask's test client, a temporary SQLite database and no
external network calls:

```bash
python3 -m pytest -q
```

It covers:

- domain normalisation, email/phone extraction and secret masking
- query interpretation, query generation, scoring and relevance rejection
- the full discovery pipeline with a fake provider and fake website research
- duplicate prevention on repeated searches
- provider failure handling and low-relevance skipping
- the `SearchJob.query` regression (the model attribute is `query_text`)
- email header building, header-injection rejection and confirmation guards
- IMAP/SMTP “not configured” behaviour
- the Telegram two-stage approval and send-confirmation logic, including nonce checks
  and unauthorised users
- authentication, CSRF, security headers, cookie flags and encrypted secret storage

The suite passes with **39 tests**.

### Manual acceptance checks performed during development

- Live Firecrawl search returned real companies; the pipeline extracted websites,
  scored them, saved qualified companies and recorded source URLs.
- Repeating the same search produced **0 new companies** and marked the previous
  companies as duplicates.
- The daily job was created by the scheduler with rotated queries and ran to completion.
- Company research, status changes, notes, follow-ups and activities persisted.
- A draft was created, edited and refused without explicit review/confirmation.
- Email, Telegram and Groq connection tests returned clear failures for missing or
  invalid credentials, without exposing secrets.
- All main pages rendered at desktop width.

### What cannot be tested without credentials

- A real Groq analysis/email (needs a valid Groq key).
- A real email send, mailbox draft save or reply import (needs a real mailbox).
- A real Telegram conversation (needs a bot token and a user who has started the bot).

These integrations are implemented, and their configuration/test workflows are
available in Settings. They are marked **Awaiting setup** until tested.

---

## Production notes

- Use `gunicorn -w 2 -b 0.0.0.0:12000 run:app` or another WSGI server. Run the
  scheduler in one process only, or disable background jobs in web workers.
- Set `SESSION_COOKIE_SECURE=1`, a strong `SECRET_KEY`, a strong `ADMIN_PASSWORD`, and
  `APP_BASE_URL=https://your-domain`.
- SQLite is the default. The models use SQLAlchemy and can move to MySQL by installing a
  driver and setting, for example,
  `DATABASE_URL=mysql+pymysql://user:password@host/nirmal`.
- Schema initialisation is `db.create_all()` on startup. There is no Alembic migration
  chain in this MVP. For a schema change in production, add Flask-Migrate/Alembic or
  apply a controlled migration before deploying.
- Back up `instance/nirmal.db` and the `instance/secret_key` file. Losing the secret key
  makes stored email passwords undecryptable.
- Logs rotate at 1 MB with three backups (`instance/app.log`).

---

## Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| Search page says no provider configured | Add a search key in Settings or `.env`, then **Test connection**. |
| Search returns no companies | Try a broader query, check the job's source errors in **Recent searches**, and confirm the provider key has quota. |
| “Groq is not configured” | Add a Groq key in Settings. Search/research still work with the heuristic pre-screen; email generation does not. |
| Groq says no usable model | Set `GROQ_MODEL` explicitly or press **Load available models** and choose one. |
| Email test fails | Check host/port, SSL/STARTTLS, and use an app password where the provider requires one. Gmail/Outlook often reject normal passwords. |
| Draft save says “remains local” | The mailbox has no Drafts folder or refused IMAP APPEND. The local draft is safe. |
| Telegram bot is silent | The user must press **Start** first. Confirm the numeric ID is in `TELEGRAM_ALLOWED_USER_IDS` and the token is valid. |
| Daily job did not run | Check the scheduler status in Settings, the timezone, and the log. With multiple workers, only one process should run the scheduler. |
| Login password unknown | Set `ADMIN_PASSWORD` in `.env` and restart, or read the generated password from the first-start log. |
| Port already in use | Set `PORT=12001` or stop the other process. |

---

## Project layout

```
run.py                         application entrypoint (scheduler + Telegram polling)
requirements.txt
.env.example
app/
  __init__.py                  app factory, logging, security headers, error handlers
  config.py                    environment configuration
  models.py                    Company, Contact, Lead, FollowUp, EmailDraft,
                               EmailMessage, EmailAccount, SearchJob, SearchResult,
                               SourceRecord, Activity, UserSettings, TelegramUser, Secret
  auth.py                      login/logout/bootstrap password
  extensions.py                db, csrf, limiter
  utils.py                     normalisation, extraction, dates
  routes/
    dashboard.py  buyers.py  companies.py  emails.py
    pipeline.py   activity.py  settings.py  common.py
  services/
    analysis.py                query interpretation, scoring, Nirmal profile
    discovery.py               search pipeline, research, dedupe, daily job
    search_provider.py         Firecrawl / Brave / SerpAPI / Tavily
    website.py                 robots-aware public page extraction
    groq_client.py             the only LLM client
    email_generation.py        personalised email + rewrite prompts
    email_service.py           IMAP/SMTP, drafts, send, reply import
    telegram_bot.py            commands, callbacks, two-stage sending
    scheduler_service.py       APScheduler daily job + reply sync
    settings_service.py        encrypted settings and integration status
    crypto.py                  Fernet encryption helpers
  templates/                   Bootstrap 5, Jinja, server-rendered pages
  static/                      CSS, vanilla JS, vendored Bootstrap (no CDN)
tests/                         pytest suite (39 tests)
```

---

## Known limitations

- OAuth for Google/Microsoft is not implemented; use an app password where the provider
  allows it. The UI labels OAuth as pending.
- Telegram uses polling, not an HTTPS webhook receiver.
- Firecrawl search does not accept a country parameter; country is inferred from the
  public website and scored, not guaranteed.
- The heuristic pre-screen is intentionally conservative and can reject an unusual but
  valid buyer. With Groq configured, the AI analysis replaces it.
- Website extraction respects robots.txt and public access. It does not bypass logins,
  paywalls, CAPTCHAs or anti-bot protection.
- Replies are imported from INBOX only; sent-folder reconciliation and full thread
  reconstruction are not implemented.
- No automatic bulk sending, no email sequences and no campaign scheduler. Sending is
  always a deliberate, confirmed action.
