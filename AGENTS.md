# AGENTS.md

## Project

Nirmal AI Sales Assistant: Flask + SQLAlchemy + Bootstrap 5 + vanilla JS application
for discovering, researching and emailing international industrial fastener buyers.

## Commands

```bash
python3 -m pytest -q          # 39 tests, temporary SQLite, no network
python3 -m compileall -q app  # syntax check
python3 run.py                # dev server on PORT (default 12000)
```

The app creates `instance/nirmal.db` and `instance/app.log` on first start. Both are
gitignored, as is `.env`. Bootstrap is vendored under `app/static/vendor/`; do not add a
CDN dependency.

## Architecture notes

- `app/__init__.py` is the app factory. It registers blueprints, security headers, error
  handlers, `db.create_all()`, the default `UserSettings` row and optional email seeding.
- `app/services/discovery.py` owns the live search pipeline: query generation, provider
  calls, directory extraction, website research, scoring, dedupe and persistence.
- `SearchJob.query_text` maps to the database column `"query"`. Do not rename the
  attribute back to `query`: it shadows Flask-SQLAlchemy's `Model.query` descriptor.
- `app/services/website.py` respects robots.txt, throttles requests, caps response size
  and extracts only public facts. Never bypass logins, CAPTCHAs or paywalls.
- Groq is the only LLM provider (`app/services/groq_client.py`). The heuristic fallback
  in `analysis.py` is not an LLM and must always be labelled as such in the UI.
- Email sending is guarded twice: `reviewed=on` + `confirm=yes` in the web UI, and a
  short-lived nonce for Telegram callbacks. `send_draft()` refuses unconfirmed sends.
- The scheduler and Telegram polling run in-process. With multiple WSGI workers, run
  them in one process only or set `DISABLE_BACKGROUND_JOBS=1` on the others.
- Deduplication uses `Company.normalized_domain` and the unique `Company.dedupe_key`.
  The pipeline checks both before inserting.

## Conventions

- Keep AI-generated assessments visually separate from public facts.
- Never invent contacts, emails, phone numbers, volumes, certifications or prices.
- Do not seed fake leads or fake dashboard statistics.
- Keep secrets server-side. Settings values are encrypted at rest and never rendered
  back to the browser.
- New integration endpoints should include a connection-test action and an honest
  "awaiting setup" state when credentials are absent.
