# AGENTS.md

## Project

Nirmal AI Sales Assistant: Flask + SQLAlchemy + Bootstrap 5 + vanilla JS application
for discovering, researching and emailing international industrial fastener buyers.

## Commands

```bash
python3 -m pytest -q          # 83 tests, temporary SQLite, no network
python3 -m compileall -q app  # syntax check
python3 run.py                # dev server on PORT (default 12000)
python3 manage.py status      # config presence + integration status, no secret values
python3 manage.py daily       # synchronous daily discovery for cron
```

The app creates `instance/nirmal.db` and `instance/app.log` on first start. Both are
gitignored, as is `.env` and any `secrets.env`. Bootstrap is vendored under
`app/static/vendor/`; do not add a CDN dependency.

Python 3.9+ is supported. Modules using union annotations start with
`from __future__ import annotations`; keep that import when adding new union types.

## Architecture notes

- `app/__init__.py` is the app factory. It registers blueprints, security headers, error
  handlers, `db.create_all()`, additive schema migrations, the default `UserSettings`
  row, legacy search-provider normalisation and mailbox metadata sync.
- `app/config.py` loads local `.env`, then an optional private file
  (`NIRMAL_SECRETS_FILE`, default `instance/secrets.env`). OS environment variables win
  over both. It refuses data/database/private paths inside public web directories and
  resolves symlinks before checking. Startup enforces `700` on `instance/` and `600` on
  the database, log and secret files.
- Credentials are never stored in the database and never accepted from the dashboard.
  `app/services/settings_service.py` exposes presence/status only.
- `IntegrationCheck` stores the last attempt, last success and a safe message for each
  integration. `EmailAccount` stores only non-secret mailbox metadata and test state.
- `app/services/search_provider.py` supports exactly Tavily and Brave. The provider
  selected on Settings is stored in `UserSettings.search_provider` and is the only one
  used for discovery and research. There is no fallback between providers; missing
  credentials or provider errors surface to the user. Credentials come only from
  `TAVILY_API_KEY` / `BRAVE_API_KEY` on the server.
- `app/services/discovery.py` owns the live search pipeline: query generation, provider
  calls, source classification, directory extraction, website research, deterministic
  country verification, buyer qualification, scoring, dedupe and persistence.
  `SearchJob.max_companies` caps new companies per run; manual searches allow 1-20.
- `app/services/country_profiles.py` defines native-language terms, country names and
  address/phone evidence for the core target markets, with an English fallback for any
  other country. `app/services/source_classifier.py` rejects directories, data platforms,
  marketplaces, media and standards bodies as companies. `app/services/verification.py`
  verifies the target country from domain TLD, address, phone and legal-form evidence.
  `app/services/qualification.py` separates confirmed buyers, potential buyers,
  manufacturers, not-a-buyer sources and unverified companies.
- Only verified companies in the target country can be saved. Unverified or foreign
  companies stay in the search result with an explanation and are excluded from the
  dashboard, Companies default list and manual save path.
- `app/services/search_progress.py` persists stage state and `SearchProgressEvent` rows.
  `GET /api/search-jobs/<id>` returns stages, counters, current query/company and the
  activity trail. `POST /api/search-jobs/<id>/cancel` sets cooperative cancellation.
  The Find Buyers page polls this endpoint and resumes after a refresh via `?job=<id>`.
- Tavily requests use `search_depth=advanced` and pass a country when available; result
  count remains capped by `max_results_per_query` (1-20).
- The main navigation is Home, Find Buyers, Companies, Email Workspace, Sales Pipeline
  and Settings. The activity log remains reachable from Home and the account menu.
- Find Buyers supports both natural-language queries and deterministic filters for
  country, buyer category, fastener product, keywords and company count.
- `SearchJob.query_text` maps to the database column `"query"`. Do not rename the
  attribute back to `query`: it shadows Flask-SQLAlchemy's `Model.query` descriptor.
- `app/services/url_guard.py` blocks localhost, private/reserved IPs, metadata hosts,
  non-HTTP schemes and ports other than 80/443. `website.py` revalidates every redirect.
  Do not replace this with `requests.get(..., allow_redirects=True)`.
- `app/services/website.py` respects robots.txt, throttles requests, caps response size
  and extracts only public facts. Never bypass logins, CAPTCHAs or paywalls.
- Groq is the only LLM provider (`app/services/groq_client.py`). The heuristic fallback
  in `analysis.py` is not an LLM and must always be labelled as such in the UI.
- Email sending is guarded twice: `reviewed=on` + `confirm=yes` in the web UI, and a
  short-lived nonce for Telegram callbacks. `send_draft()` refuses unconfirmed sends.
  Inbound replies are optionally classified by Groq and classified replies trigger a
  Telegram notification; classification never changes pipeline status automatically.
- Telegram `/edit <id> subject <text>` and `/edit <id> body <text>` edit drafts; any edit
  resets the draft to `draft` so it must be approved again before sending.
- Telegram uses long polling only. `_poll_loop()` runs in a daemon thread and must hold
  its own `app.app_context()` for the whole loop; without it `current_app` raises
  `RuntimeError` and the thread dies before reading updates. Polling starts from
  `run.py` and `passenger_wsgi.py`, controlled by `DISABLE_TELEGRAM_POLLING`.
- At startup the poller calls `getWebhookInfo` and removes a leftover webhook, because
  Telegram refuses `getUpdates` while one is set. `TELEGRAM_AUTO_DELETE_WEBHOOK=0`
  disables that cleanup. Never log the webhook URL or token.
- The scheduler runs in-process for local development. On cPanel set
  `DISABLE_BACKGROUND_JOBS=1` and run `manage.py daily` from cron. `manage.py telegram`
  prints safe `getMe`/webhook diagnostics.
- Deduplication uses `Company.normalized_domain` and the unique `Company.dedupe_key`.
  The pipeline checks both before inserting.

## Security conventions

- No hardcoded credentials, default passwords or fallback demo keys.
- `ADMIN_PASSWORD_HASH` is preferred; `ADMIN_PASSWORD` is bootstrap-only.
- Never render secret values, prefixes or partial keys. The Settings page shows only
  present/missing, source and connection status.
- Never log API keys, mailbox passwords, Telegram tokens or raw provider error bodies.
  Log safe summaries; return generic messages to clients.
- Keep all external API calls on the backend. Browser JavaScript must not receive keys.
- Add CSRF tokens to forms, rate limits to sensitive endpoints, and validate every input.
- New integration endpoints should include a server-side connection test and an honest
  "Not configured / Configured · test required / Connected" state.

## Conventions

- Keep AI-generated assessments visually separate from public facts.
- Potential purchasing requirements and product compatibility are labelled inferences,
  never verified intent. Confirm standards, grades and drawings before quoting.
- Never invent contacts, emails, phone numbers, volumes, certifications or prices.
- Do not seed fake leads or fake dashboard statistics.
