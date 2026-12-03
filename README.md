# Nirmal AI Sales Assistant

A server-side Flask application for Nirmal Precision Private Limited that discovers
international fastener buyers, researches their public websites, scores relevance,
writes personalised Groq emails and tracks the sales conversation from first contact to
RFQ and purchase order.

The application never asks for API keys, mailbox passwords or Telegram tokens in the
dashboard. All credentials are read from the server environment or a private
configuration file outside the public web root.

## Contents

1. [What works](#what-works)
2. [Security architecture](#security-architecture)
3. [Quick start](#quick-start)
4. [Configuration](#configuration)
5. [Integration setup](#integration-setup)
6. [Daily discovery](#daily-discovery)
7. [cPanel and Passenger deployment](#cpanel-and-passenger-deployment)
8. [Secret rotation and emergency revocation](#secret-rotation-and-emergency-revocation)
9. [Testing](#testing)
10. [Project layout](#project-layout)
11. [Troubleshooting](#troubleshooting)
12. [Known limitations](#known-limitations)

## What works

| Area | Behaviour |
| --- | --- |
| Home | Friendly greeting, four primary actions (find buyers, review companies, write emails, view sales activity), pending tasks and recent activity from the live database. |
| Find Buyers | Natural-language search plus structured filters for country, buyer category, fastener product, keywords and number of companies. Groq interprets free text; filters create deterministic search parameters. Results are always fresh external searches, never filters over the local database. Live stages, counters, current query/company, cancellable runs and a full Search Activity trail are shown while the job runs and after a page refresh. |
| Daily discovery | APScheduler job at a configurable time and timezone. Rotates countries and product keywords, deduplicates by normalised domain and name/country, saves qualified companies and sends a Telegram summary. |
| Company intelligence | Public facts are kept separate from AI assessment. Shows source URLs, discovery and research dates, public contact details, potential purchasing requirements, product compatibility with Nirmal, score reasons, missing information, recommended next action, country-verification evidence and buyer-status reasoning. |
| Lead scoring | Transparent 100-point rubric: product relevance 30, buyer/distributor relevance 25, geography 15, purchasing evidence 15, contact availability 10, information quality 5. A heuristic pre-screen is labelled when Groq is absent. |
| Email workspace | Groq-personalised drafts, regenerate, shorter/more technical/more formal rewrites, new subject, recipient/subject/body editing, local drafts, optional IMAP Drafts save, sent tracking, reply import, AI reply classification, AI follow-up drafting and follow-ups. |
| Email sending | Two explicit web steps: review and confirm. Telegram uses a separate approve step and a short-lived confirm nonce. There is no bulk sending. |
| Sales pipeline | New, Researched, Contact Identified, Draft Ready, Contacted, Replied, Supplier Qualification, RFQ Received, Quotation Sent, Negotiation, PO Received, Repeat Buyer, Not a Fit, Opted Out. |
| Telegram | Authorised numeric IDs only. Search, leads, drafts, rewrite, draft subject/body editing, reply notifications, today, follow-ups, RFQ and two-stage draft approval/sending against the same Flask database. |
| Settings | Read-only integration diagnostics: configured/connected state, last successful test, safe error text and a table showing which required variables exist. No credential inputs. |

## Universal lead discovery and live progress

The discovery pipeline is country-independent. `app/services/country_profiles.py`
contains native-language fastener terms and address/phone evidence for the main target
markets and falls back to English plus generic postal-code evidence for any other
country. Search queries are generated in the target country's primary business language
first, then supplemented with English. Tavily requests use advanced search and pass the
target country when available.

Search results are classified before any website is researched. Directories
(Europages, Kompass, ThomasNet and similar) are followed only to extract individual
company websites. Import/export data platforms (Volza, ImportGenius, Export Genius and
similar), marketplaces, industry media and standards bodies are recorded as sources but
never saved as companies. This prevents directory and data-platform pollution in the
verified-lead list.

Country verification is deterministic, not an AI guess. A company is verified only when
there is target-country evidence in the domain, a postal address, a phone country code
or a legal form, and no conflicting foreign evidence. A `.de` domain alone is not enough.
Indian exporters advertising to German buyers are marked `foreign`, not `verified`.
Unverified companies remain visible in the search result with an explanation but are
excluded from the dashboard, the Companies default list and the manual save path.

Buyer qualification separately classifies confirmed buyers, potential buyers,
manufacturers, not-a-buyer sources and unverified companies. A manufacturer is not
treated as a buyer merely because it uses fasteners.

The Find Buyers page shows real backend progress: stage statuses, completed/remaining
stages, queries, raw results, directories, data platforms, company websites, researched
companies, verified locations, qualified buyers, duplicates, the current query/company
and a timestamped Search Activity trail. `?job=<id>` restores the panel after refresh,
and Cancel requests cooperative cancellation. No fake counters or estimated percentages
are used.

## Security architecture

### Credentials

- The dashboard has **no API-key, mailbox-password or Telegram-token fields**.
- Credentials are read from the OS environment or a private file.
- Precedence: **OS environment > private configuration file > local `.env`**.
- `NIRMAL_SECRETS_FILE` points at a private file outside `public_html`. If unset, the
  app looks for `instance/secrets.env`.
- The application refuses to start if its data directory, SQLite database or private
  file resolves inside `public_html`, `public`, `www`, `htdocs`, `webroot` or `wwwroot`.
- Startup enforces `700` on the `instance/` directory and `600` on the database, log
  and secret files. `instance/`, `.env`, database files and logs are gitignored.
- On startup, older database secret storage is purged: the legacy `secrets` table is
  dropped and old `password_encrypted` / `admin_password_hash` columns are cleared and
  dropped where the database supports it.
- The Settings page reports only whether a variable exists and where it came from. It
  never renders a value, a prefix or a partial key.

### Authentication and sessions

- `ADMIN_PASSWORD_HASH` is the preferred administrator credential and uses Werkzeug
  password hashing. `ADMIN_PASSWORD` is supported only as a bootstrap alternative.
- There is **no default administrator password**. If neither value is configured,
  login is impossible and the server log reports the missing configuration.
- Login is throttled, failed attempts are logged without passwords, the session is
  cleared on login to prevent fixation, and logout clears the session.
- Sessions are HttpOnly, SameSite=Lax, expire after 12 hours, and use Secure cookies
  when `SESSION_COOKIE_SECURE=1`.
- CSRF protection, rate limits, security headers and authenticated-only routes cover
  the dashboard and API.

### External requests and SSRF

- Every website-research URL must be HTTP/HTTPS on port 80 or 443.
- Localhost, private IPv4/IPv6 ranges, link-local, reserved, multicast, cloud metadata
  hostnames and metadata IPs are blocked.
- Hostnames are resolved and **every** resolved address must be public.
- Redirects are followed manually, with each new destination revalidated.
- Requests have connect/read timeouts, a 1.5 MB response cap, content-type checks,
  robots.txt checks and per-host throttling.
- Groq, search and Telegram calls happen only on the Flask backend. Browser JavaScript
  never receives a private key.

### Email and Telegram

- Mailbox credentials live only on the server. The database stores non-secret mailbox
  settings and the result of the last connection test.
- Recipients and headers are validated. Sending requires an active, tested mailbox and
  explicit confirmation. Authentication and server errors are logged without
  credentials and returned as safe descriptions.
- Telegram accepts only numeric IDs listed in `TELEGRAM_ALLOWED_USER_IDS`. Database
  rows cannot grant access. Incoming updates are validated, the token is never logged
  or returned, and every email send needs Approve and then Confirm send.

## Quick start

Python 3.9 or newer is supported. Python 3.10+ is recommended for new installs.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env. At minimum set:
#   ADMIN_PASSWORD_HASH or ADMIN_PASSWORD
#   GROQ_API_KEY
#   TAVILY_API_KEY or BRAVE_API_KEY (then select the provider in Settings)
#   EMAIL_HOST, EMAIL_PORT, EMAIL_USERNAME, EMAIL_PASSWORD, EMAIL_USE_TLS
#   TELEGRAM_BOT_TOKEN, TELEGRAM_ALLOWED_USER_IDS (optional)

python run.py
```

Open <http://localhost:12000>. The database and logs are created under `instance/`.

Generate an administrator hash:

```bash
python3 -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('your-strong-password'))"
```

Do not paste the plaintext password into source code, a repository file or the
dashboard. Put the hash in the server configuration and restart.

## Configuration

All values are server-side. The table shows the purpose; values are never displayed by
the application.

| Variable | Required | Purpose |
| --- | --- | --- |
| `NIRMAL_SECRETS_FILE` | Recommended on cPanel | Absolute path to a private file outside `public_html`. Defaults to `instance/secrets.env`. |
| `SECRET_KEY` | Yes | Flask session and CSRF signing secret. If absent, a generated key is stored in `instance/secret_key` with `600` permissions. |
| `ADMIN_USERNAME` | Yes | Dashboard username. Defaults to `admin`. |
| `ADMIN_PASSWORD_HASH` | Yes* | Werkzeug password hash. Preferred over a plaintext password. |
| `ADMIN_PASSWORD` | Alternative | Bootstrap plaintext value. Use only if a hash cannot be configured; never commit it. |
| `DATABASE_URL` | Yes | `sqlite:///instance/nirmal.db` by default. Keep SQLite outside `public_html`. MySQL URLs can be used later. |
| `DATA_DIR` | No | Overrides the `instance/` data directory. Must be outside `public_html`. |
| `GROQ_API_KEY` | Yes for AI | Groq API key. Groq is the only LLM provider. |
| `GROQ_MODEL` | No | Specific Groq chat model. Blank auto-selects an available model. |
| `SEARCH_PROVIDER` | Initial default only | `tavily` or `brave`. The provider selected and saved on the Settings page is authoritative. |
| `TAVILY_API_KEY` | Yes for Tavily | Server-side Tavily credential. Required when Tavily Search is selected. |
| `BRAVE_API_KEY` | Yes for Brave | Server-side Brave credential. Required when Brave Search is selected. |
| `EMAIL_HOST` | Yes for email | IMAP/SMTP server hostname. |
| `EMAIL_PORT` | Yes for email | SMTP port, usually `587` or `465`. IMAP defaults to `993`. |
| `EMAIL_USERNAME` | Yes for email | Mailbox login. |
| `EMAIL_PASSWORD` | Yes for email | Mailbox password or app password. Never stored in the database. |
| `EMAIL_USE_TLS` | Yes for email | `true` for TLS. Port `465` uses SMTP SSL; other ports use STARTTLS. |
| `EMAIL_ADDRESS` | No | Sender address if it differs from `EMAIL_USERNAME`. |
| `EMAIL_DISPLAY_NAME` | No | Sender name. Defaults to `Nirmal Precision`. |
| `EMAIL_IMAP_HOST`, `EMAIL_IMAP_PORT`, `EMAIL_SMTP_HOST`, `EMAIL_SMTP_PORT` | No | Override the shared host/port when the provider uses different servers. |
| `TELEGRAM_BOT_TOKEN` | Yes for Telegram | BotFather token. |
| `TELEGRAM_ALLOWED_USER_IDS` | Yes for Telegram | Comma-separated numeric Telegram user IDs. Only these IDs may use the bot. |
| `TELEGRAM_AUTO_DELETE_WEBHOOK` | No | Default `1`. On startup, remove a leftover webhook that would block polling. |
| `DISABLE_TELEGRAM_POLLING` | No | Set `1` only when another process owns polling. |
| `APP_BASE_URL` | No | Public HTTPS URL used for Telegram “open in dashboard” links. |
| `SESSION_COOKIE_SECURE` | Production | Set `1` when served over HTTPS. |
| `DISABLE_BACKGROUND_JOBS` | cPanel cron | Set `1` to disable APScheduler. Telegram polling is controlled separately. |
| `SCHEDULER_TIMEZONE` | No | Default timezone, normally `Asia/Kolkata`. The Settings page can override it. |
| `RATELIMIT_STORAGE_URI` | No | `memory://` for one process; use Redis for multiple workers. |

### Private configuration file

Example:

```bash
mkdir -p /home/USER/nirmal-data
chmod 700 /home/USER/nirmal-data
cat > /home/USER/nirmal-secrets.env <<'EOF'
SECRET_KEY=...
ADMIN_PASSWORD_HASH=...
GROQ_API_KEY=...
SEARCH_PROVIDER=tavily
TAVILY_API_KEY=...
EMAIL_HOST=mail.example.com
EMAIL_PORT=465
EMAIL_USERNAME=sales@example.com
EMAIL_PASSWORD=...
EMAIL_USE_TLS=true
TELEGRAM_BOT_TOKEN=...
TELEGRAM_ALLOWED_USER_IDS=123456789
EOF
chmod 600 /home/USER/nirmal-secrets.env
```

Then set `NIRMAL_SECRETS_FILE=/home/USER/nirmal-secrets.env` in the environment, or use
the default `instance/secrets.env` when the application root is outside `public_html`.

## Integration setup

### Groq

1. Create a key at <https://console.groq.com/keys>.
2. Put it in `GROQ_API_KEY` on the server.
3. Optionally set `GROQ_MODEL`; blank auto-selects an available chat model.
4. Open **Settings** and press **Test connection** for Groq.

There is no OpenAI/Gemini/Claude fallback. Without Groq, search and research still work
with a labelled heuristic pre-screen, but AI email generation is disabled.

### Search

1. Create a Tavily or Brave Search key.
2. Put `TAVILY_API_KEY` or `BRAVE_API_KEY` in the server configuration.
3. Open **Settings → Search provider**, choose Tavily Search or Brave Search, and save.
4. Press **Test selected provider**. The test makes a small real search call.
   Only the selected provider is used; there is no automatic fallback. If its key is
   missing or the provider is unavailable, the application shows a clear error and does
   not switch to the other provider.

Discovery respects robots.txt and site access restrictions. It does not bypass logins,
CAPTCHAs or paywalls, and it does not invent companies when the provider returns nothing.

### Business email

1. Set `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USERNAME`, `EMAIL_PASSWORD` and `EMAIL_USE_TLS`.
2. Use an app password where Google Workspace, Microsoft 365, Zoho, Namecheap or the
   hosting provider requires one. OAuth is not implemented in this MVP.
3. Press **Test connection**. It logs in to IMAP, opens INBOX read-only, logs in to SMTP
   and runs a NOOP. Sending is enabled only after both tests pass.
4. Drafts are saved locally first. Saving to the mailbox Drafts folder is attempted only
   when IMAP supports it. Every send needs the final preview and explicit confirmation.

### Telegram

1. Talk to **@BotFather**, run `/newbot`, and copy the token.
2. Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_ALLOWED_USER_IDS` on the server.
3. Open the bot and press **/start** once.
4. Press **Test bot** in Settings. The test checks `getMe` and requires at least one
   authorised numeric ID.

The bot uses polling only; no public webhook endpoint is exposed. Polling starts from
`run.py` and `passenger_wsgi.py`. Because Telegram refuses `getUpdates` while a webhook
is set, startup calls `getWebhookInfo` and removes a leftover webhook unless
`TELEGRAM_AUTO_DELETE_WEBHOOK=0`. Run `python manage.py telegram` to check `getMe`,
webhook state and the authorised-ID count without printing any credential.
Only numeric IDs in `TELEGRAM_ALLOWED_USER_IDS` are accepted; a database row cannot
grant access. Drafts can be reviewed with `/draft <id>`, rewritten with `/rewrite <id>`,
and edited with `/edit <id> subject <text>` or `/edit <id> body <text>`. Email sending is
two-stage: **Approve draft**, then **CONFIRM SEND** with a short-lived nonce. New inbound
replies and their AI classification are sent to authorised Telegram users.

## Daily discovery

Configure target countries, buyer categories, product keywords, daily time, timezone,
maximum new companies and results per query in **Settings → Daily discovery**.

For local development, `run.py` starts APScheduler. On cPanel, use cron instead:

```bash
cd /home/USER/nirmal_app
/home/USER/virtualenv/nirmal_app/3.11/bin/python manage.py daily
```

Set `DISABLE_BACKGROUND_JOBS=1` in the web process so Passenger does not keep a worker
alive. `manage.py status` prints configuration presence and integration status without
values. `manage.py replies` imports recent mailbox replies.

## cPanel and Passenger deployment

These steps assume Namecheap cPanel with **Setup Python App** and Passenger.

1. **Keep the application outside the document root.**
   - Application root: `/home/USER/nirmal_app`
   - Public document root: `/home/USER/public_html`
   - Do not upload the application into `public_html`.

2. **Create the Python application** in cPanel with the application root above and the
   domain mapped to it. Passenger uses `passenger_wsgi.py` at the application root.

3. **Create a virtual environment and install dependencies:**

   ```bash
   cd /home/USER/nirmal_app
   python3 -m venv /home/USER/virtualenv/nirmal_app
   source /home/USER/virtualenv/nirmal_app/bin/activate
   pip install -r requirements.txt
   ```

4. **Create private storage outside `public_html`:**

   ```bash
   mkdir -p /home/USER/nirmal-data
   chmod 700 /home/USER/nirmal-data
   ```

   Set `DATA_DIR=/home/USER/nirmal-data` and
   `DATABASE_URL=sqlite:////home/USER/nirmal-data/nirmal.db`.
   The app refuses to start if these resolve inside a public directory.

5. **Configure secrets.** Use cPanel's environment-variable field for the Python app
   when it is available. If it is not reliable, create
   `/home/USER/nirmal-secrets.env` with permissions `600` and set
   `NIRMAL_SECRETS_FILE=/home/USER/nirmal-secrets.env`.

6. **Set production values:**

   ```text
   SESSION_COOKIE_SECURE=1
   FLASK_DEBUG=0
   DISABLE_BACKGROUND_JOBS=1
   APP_BASE_URL=https://your-domain.example
   ```

7. **Restart the application** from cPanel's Python App page after any configuration
   change. Passenger reads `passenger_wsgi.py`.

8. **Schedule daily discovery with cron** (no permanently running worker):

   ```cron
   30 8 * * * cd /home/USER/nirmal_app && /home/USER/virtualenv/nirmal_app/bin/python manage.py daily >> /home/USER/nirmal-data/cron.log 2>&1
   ```

9. **Use HTTPS.** Enable AutoSSL or a valid certificate. Set
   `SESSION_COOKIE_SECURE=1`; the app adds HSTS when Secure cookies are enabled.

10. **File permissions:**

    ```bash
    chmod 750 /home/USER/nirmal_app
    chmod 600 /home/USER/nirmal-secrets.env
    chmod 700 /home/USER/nirmal-data
    chmod 600 /home/USER/nirmal-data/nirmal.db
    ```

11. **Verify the public web server cannot serve private files.** Because the app,
    `instance/`, logs, database and secrets file are outside `public_html`, a request
    such as `/instance/nirmal.db` or `/.env` must return 404. Test this from a browser
    after deployment.

No Docker, root access or permanently running background worker is required.

## Secret rotation and emergency revocation

### Rotate one credential

1. Create the replacement at the provider.
2. Update the server environment or private file.
3. Restart Passenger.
4. Open **Settings** and press the relevant **Test connection**.
5. Revoke the old credential at the provider.

### Rotate the administrator password

```bash
python3 -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('new-strong-password'))"
```

Replace `ADMIN_PASSWORD_HASH`, restart, and verify login. Changing `SECRET_KEY` also
invalidates every existing session.

### Emergency revocation

- Groq/search: delete the key in the provider console, replace it, restart.
- Email: revoke the app password in the mailbox provider, replace `EMAIL_PASSWORD`,
  restart, and re-test.
- Telegram: revoke the token with BotFather (`/revoke`), replace
  `TELEGRAM_BOT_TOKEN`, restart, and re-test. Remove any user ID from
  `TELEGRAM_ALLOWED_USER_IDS` to cut off that user immediately.
- Compromised host: rotate `SECRET_KEY` first to invalidate sessions, then rotate every
  API key and mailbox password, and review `instance/app.log` and provider audit logs.

Never put a replacement secret in Git, a support ticket, a screenshot or a chat message.

## Testing

```bash
python3 -m pytest -q
```

The suite uses Flask's test client, temporary SQLite databases and no live network
calls. It covers:

- authentication, CSRF, security headers, cookie flags and login throttling
- environment-only secret lookup and absence of database secret storage
- Settings page does not render secret values or credential inputs
- SSRF blocking for localhost, private ranges, metadata endpoints, unsafe schemes and
  private redirects
- URL sanitisation for browser links
- company deduplication, scoring and pipeline transitions
- email generation guards, confirmation-before-send, mailbox configuration from
  environment variables and safe failure messages
- Telegram authorisation and the two-stage approval/send flow
- country detection, native-language query generation, source classification,
  deterministic country verification, buyer qualification and live progress events;
- discovery helpers, domain normalisation, structured buyer filters and per-search
  company limits
- company research fields for potential purchasing requirements and product compatibility
- reply classification persistence and safe Telegram reply notifications

The suite passes with **83 tests**.

### Manual acceptance checks

- Sign in, run a live buyer search, confirm real external results appear.
- In **Settings → Search provider**, switch between Tavily and Brave; confirm the
  selection persists after a page reload and that only the selected provider is tested.
  Remove its server key and confirm the app reports the missing variable instead of
  falling back to the other provider.
- Run a filtered search with a country, buyer category, fastener product and company
  limit; confirm the job records the structured filters and stops at the limit.
- Save a company and repeat the search; confirm no duplicate company is created.
- Open a company, generate an email, edit it and save the draft.
- After a sent email, use **Draft a follow-up with Groq**; confirm it creates a separate
  draft and sends nothing automatically.
- Confirm sending is blocked until the mailbox test passes and the review/confirm boxes
  are both checked.
- Run daily discovery manually and confirm the dashboard and Telegram receive the result.
- Confirm `/settings` shows no secret values and no credential fields.
- Confirm `http://127.0.0.1/`, private IPs and metadata URLs are rejected by research.

### What cannot be tested without credentials

- A real Groq analysis or generated email needs a valid `GROQ_API_KEY`.
- A real search needs a valid search-provider key.
- A real mailbox test and send need valid `EMAIL_*` values.
- A real Telegram conversation needs a bot token and a user who has started the bot.

These integrations are implemented, expose honest **Not configured / Configured · test
required / Connected** states, and are not reported as successful until their tests pass.

## Project layout

```text
run.py                         local dev entrypoint (scheduler + Telegram polling)
passenger_wsgi.py              Passenger entrypoint (no background worker)
manage.py                      cron commands: daily, replies, status
app/__init__.py                app factory, security headers, filters, startup checks
app/config.py                  env/private-file loader and production path guards
app/models.py                  Company, Contact, Lead, SearchJob, SearchResult,
                               SourceRecord, EmailDraft, EmailMessage, Activity,
                               FollowUp, UserSettings, TelegramUser, EmailAccount,
                               IntegrationCheck
app/auth.py                    login, logout, session and route protection
app/routes/                    dashboard, buyers, companies, emails, pipeline,
                               activity, settings
app/services/analysis.py       query interpretation and lead scoring
app/services/discovery.py      live search, research, dedupe and persistence
app/services/email_generation.py  Groq email generation and rewrites
app/services/email_service.py  IMAP/SMTP mailbox operations
app/services/groq_client.py    Groq-only LLM client
app/services/search_provider.py  Tavily and Brave adapters
app/services/country_profiles.py  native-language terms and country evidence
app/services/source_classifier.py directory/data-platform/marketplace filtering
app/services/verification.py     deterministic target-country verification
app/services/qualification.py    buyer-status classification
app/services/search_progress.py  persisted stages, counters and activity events
app/services/settings_service.py env-only status and integration checks
app/services/telegram_bot.py   authorised Telegram bot and two-stage sending
app/services/url_guard.py      SSRF and safe-URL checks
app/services/website.py        robots-aware public website research
app/services/scheduler_service.py  APScheduler daily job
app/templates/                 Bootstrap 5/Jinja UI
app/static/                    CSS, JS and vendored Bootstrap
tests/                         pytest suite (83 tests)
```

## Troubleshooting

| Symptom | Action |
| --- | --- |
| App refuses to start with a public-directory error | Move the app, `DATA_DIR`, SQLite database or secrets file outside `public_html`. |
| Login always fails | Confirm `ADMIN_PASSWORD_HASH` is a valid Werkzeug hash or `ADMIN_PASSWORD` is set, then restart. There is no default password. |
| Settings shows a variable as missing | Add it to the server environment or private file and restart Passenger. The page never shows values. |
| Search says no provider configured | Add `TAVILY_API_KEY` or `BRAVE_API_KEY`, restart, select that provider in **Settings → Search provider**, then press **Test selected provider**. |
| Groq says not configured | Set `GROQ_API_KEY`; email generation stays disabled without it. |
| Email test fails | Check `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, the username and the app password. Gmail/Outlook usually reject normal passwords. |
| Telegram is silent | Press **/start** in the bot, confirm the numeric ID is in `TELEGRAM_ALLOWED_USER_IDS`, and run **Test bot**. |
| Daily discovery did not run on cPanel | Use the cron command above and set `DISABLE_BACKGROUND_JOBS=1`; APScheduler is for local development. |
| A website is blocked | The URL is private, uses a non-80/443 port, resolves to a non-public address, redirects to one, or robots.txt disallows it. This is intentional. |
| Need diagnostics | Run `python manage.py status`; it prints presence and status only, never values. |

## Known limitations

- Telegram uses polling, not a public webhook receiver.
- OAuth mailbox authentication is not implemented; use app passwords where supported.
- The heuristic pre-screen is not an LLM and is always labelled as such.
- Search quality depends on the configured provider and public source availability.
- The application does not invent contacts, import volumes, certifications, prices or
  purchasing intent. Missing information is shown as missing.
- Rate limiting uses `memory://` by default; use a shared backend for multiple workers.
