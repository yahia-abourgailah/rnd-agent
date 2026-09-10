# Competitive Launch Intelligence System

A connected catalogue of the Egyptian new-build market for The Address
Investments: every developer, project, unit and zone the market publishes,
deduplicated across sources and served to the R&D team's CRM over a read-only
API.

## Pipeline stages

```
Collect → Dedup → Store → Serve
```

Each stage is a self-contained package under `src/`, and stages communicate
**only** through the shared Pydantic models in `src/models/`. A source's shape
stops at `collect/`: everything downstream sees contract models, so no query,
report or endpoint has to know which portal a row came from.

| Stage    | Status |
|----------|--------|
| models   | ✅ the shared contract |
| collect  | ✅ both sources, read from the scraper project's database |
| dedup    | ✅ cross-source, RapidFuzz + union-find, `canonical_id` |
| db       | ✅ Postgres, Alembic-managed, single migration head |
| api      | ✅ 18 read endpoints, API-key auth, CORS, liveness + readiness |
| chatbot  | ✅ LangGraph agent answering in SQL, on a read-only role |
| notify   | 🚧 stubbed — Slack delivery needs a `SLACK_BOT_TOKEN` |
| feedback | 🚧 stubbed — coupled to the Slack alerts |

## Where the data comes from

**We do not crawl.** The R&D scraper project already fetches Nawy and Property
Finder and publishes them into `realestate.*` in its own database (`tai_ai_db`);
`src/collect/scraper_db.py` maps those tables onto our contract models. Point
`SCRAPER_DB_URL` at it — read-only credentials are enough.

This replaced a `watch/` + `extract/` path that crawled the same two portals and
had an LLM write into a flat `launches` table nothing ever read. That path was
retired on 2026-09-10; see §9 of `docs/PROJECT_STATUS.md` for what went and why.
The practical consequence: adding a third source is now a request to the scraper
team rather than an adapter written here, and our freshness is their schedule —
so every run logs how old their copy is.

## Getting started

```bash
cp .env.example .env    # fill in SCRAPER_DB_URL at minimum
make dev                # installs deps — no browser needed
make up                 # postgres+pgvector, redis, the API
make test               # 777 tests, fully offline: no database, no network, no LLM
```

Then collect, dedup and serve:

```bash
make collect-dry SOURCE=nawy      # read + map + report, write nothing
make collect SOURCE=nawy
make collect SOURCE=property_finder
make dedup                        # always after collecting — see below
```

**Always run dedup after collecting.** A source run repoints projects at that
source's own developer, which undoes the canonical mapping. Collection without
dedup leaves the API answering, with wrong numbers.

Collection is scheduled by `src/pipeline/deployments.py` — Nawy daily at 02:00,
Property Finder at 03:00, dedup at 05:00 Africa/Cairo. Daily rather than hourly
because the scraper's catalogue refreshes in batches weeks apart, and polling
faster only writes duplicate availability snapshots.

## Health

- `/health` — liveness. No I/O: the container healthcheck polls it every ten
  seconds and a failure restarts the container, so it must not fail for a reason
  a restart cannot fix.
- `/health/ready` — readiness. Our own database gates the verdict; an empty
  catalogue is *not* ready, because every insights endpoint answers an empty
  catalogue with zeroes that read as "the market is empty". The scraper database
  is reported but never fatal — it matters at collection time, hours later.

Both stay unauthenticated: a probe that needs a key reports an outage the first
time a key rotates.

## Environments (dev / staging / production)

The **same code and the same image** run in all three; only configuration
changes. `ENV_FILE` picks which env file is loaded (default `.env`), and `ENV`
inside it gates environment-specific behaviour such as `settings.is_production`.

| Concern        | dev                    | staging              | production                 |
|----------------|------------------------|----------------------|----------------------------|
| Env file       | `.env`                 | `.env`               | `.env` / injected env vars |
| Postgres/Redis | local docker-compose   | staging's own        | managed                    |
| Scraper DB     | shared read-only DSN   | same                 | same                       |
| API auth       | may be off             | on                   | on, refuses to start without |
| Slack channel  | `#launch-alerts-dev`   | `#launch-alerts-staging` | `#launch-alerts`       |

**Every host has exactly one `.env` at the repo root.** Docker Compose reads it
automatically and will not start without it. Real `.env*` files are gitignored;
only the `*.example` templates are tracked. In staging and production, prefer
injecting secrets as real environment variables from a secret manager.

Production **refuses to start** on a configuration that is silently wrong: no
API key, a key under 32 characters, a wildcard CORS origin, a missing read-only
database URL, a missing `SCRAPER_DB_URL`, or a compose fallback password still
in a connection string. A startup failure is loud; a quiet 200 is not.

```bash
cp .env.example .env    # or .env.staging.example / .env.production.example
make up                 # local stack
make up-prod            # base + docker-compose.prod.yml overlay
```

**Promotion:** `feature branch → main → (auto-deploy) staging → (manual approve
/ tag) production`. Build one image and promote the *same* image forward. CI
runs lint, the full test suite, and asserts the Alembic chain has a single head
— two heads is what merging two branches that each added a migration produces,
and nothing fails until a deploy runs `alembic upgrade head`.

## Documentation

| Document | What it covers |
|---|---|
| `docs/PROJECT_STATUS.md` | Where the project is. Read top to bottom to pick it up. |
| `docs/HANDOFF.md` | Getting productive in the code. |
| `docs/DATABASE_SCHEMA.md` | The schema, the roles, and the invariants. |
| `docs/FRONTEND_INTEGRATION.md` | The API contract handed to the CRM team. |
| `docs/INSIGHTS_EQUATIONS.md` | How every published figure is computed. |

## Shared contract

See `src/models/` for the canonical schemas. **Do not change these models
without syncing with the other developer** — dedup, the API and the chatbot are
all built directly against them.
