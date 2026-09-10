# Competitive Launch Intelligence — Project Status & Handoff

**Repo:** https://github.com/yahia-abourgailah/rnd-agent (branch `main`)
**Purpose:** Automated pipeline for The Address Investments that (a) monitors
competitor real-estate launches across Egyptian sources and (b) maintains a
**connected catalogue** of the whole market — developers, projects, units,
areas, availability — for the R&D team's CRM. Later: dedup across sources,
alerts, and a chatbot over the data.

> This file is the single source of truth for "where are we." Read it top to
> bottom to continue the project in a fresh session.

---

## 1. The pipeline (mental model)

```
Collect → Dedup → Store → Serve → Notify
   ✅        ✅       ✅       ✅       🚧
```

> There used to be a Watch → Extract stage in front of this, crawling competitor
> pages and having an LLM pull launches out of them into a flat `launches`
> table. **It was retired on 2026-09-10** (§9). Nothing ever read that table
> back, and both portals are now read from the R&D scraper project's database
> instead — which is where the crawling that matters already happens.

Each stage is a self-contained module under `src/`. Stages communicate only
through the shared Pydantic models in `models/`. Two design rules hold
throughout:

- **Map at the boundary:** a source's shape stops at `collect/`. Everything
  downstream sees contract models, so no query, report or endpoint has to know
  which portal a row came from.
- **Thin flows, fat stages:** `pipeline/flows.py` only wires stages in order;
  all real logic lives in the stage modules, so everything is testable without
  Prefect running.

**One data model:** `sources`, `developers`, `areas`, `projects`, `units`,
`amenities`, `availability` — populated by reading the scraper project's
`realestate.*` tables in `tai_ai_db`. This is the mentor's "past + connected"
ask (§5), **BUILT and loaded**.

---

## 2. What is DONE and verified working

| Area | Status | Notes |
|---|---|---|
| Shared contract (`models/`) | ✅ | `Developer`, `Area`, `Project`, `Unit`, `Amenity`, `Availability`, plus the `PropertyType` vocabulary |
| **Collect** — Nawy | ✅ | `scripts/collect.py --source nawy` — read from the scraper project's database. See §5. |
| **Collect** — Property Finder | ✅ | `scripts/collect.py --source property_finder` — same database, 2nd source. See §5a. |
| **Relational model** | ✅ | `sources`, `developers`, `areas`, `projects`, `units`, `amenities`, `availability` — connected by FKs (Alembic-managed). See §5. |
| **Cross-source dedup** | ✅ | `scripts/dedup.py` — matches the same developer/project across sources, links via `canonical_id`. See §5b. |
| **Insights API** | ✅ | 18 read endpoints (FastAPI) over the catalogue + CORS + API-key auth. See §6. |
| **Chatbot** | ✅ | LangGraph agent answering in SQL over the catalogue, on a read-only role |
| **Health** | ✅ | `/health` liveness, `/health/ready` readiness (own DB gates it; scraper DB reported, never fatal) |
| Infra | ✅ | Docker (Postgres+pgvector, Redis), 3 environments (dev/staging/prod), CI on GitHub |
| Tests | ✅ | 777 passing, **fully offline** — no database, no network, no LLM |

**End-to-end proof (relational backfill, 2 sources):** the backfill loaded Nawy
(1,830 projects) + Property Finder (1,341 projects) = **3,171 project rows, 874
developers, 100 areas, 299 units**. All linked (0 orphaned FKs).

**End-to-end proof (dedup):** `python scripts/dedup.py` linked cross-source
duplicates → **642 unique developers (was 874)** and **2,520 unique projects
(was 3,171)**. Property Finder adds **708 projects Nawy doesn't have**; the rest
overlap. Verified: `SODIC`(Nawy) is canonical, `Sodic`(PF) → canonical; numbered
phases ("La Vista 1..7") stay distinct.

### Identity design (settled with mentor)
- Every relational row's **primary key `id` is a UUID we generate** — our own,
  independent of any source. Foreign keys reference these UUIDs.
- The origin's own id is kept only as **`external_ref`** (`"nawy:1198"`), the key
  a re-sync matches on to UPDATE-not-duplicate. Uniqueness is on `external_ref`.
- **Provenance is normalised** into the `sources` registry (`nawy`=1,
  `property_finder`=2, `sodic`=3, `palm_hills`=4); every entity carries a
  `source_id` FK. `is_active` marks which sources are live — **Nawy and Property
  Finder are both active**; SODIC/Palm Hills are registered but not built.

### The two live sources — now read, not crawled
Both are still Nawy and Property Finder, but **we no longer fetch either one**.
The R&D scraper project already crawls them on its own schedule and publishes
them into `realestate.developers/projects/units` in `tai_ai_db`, so
`collect/scraper_db.py` reads those tables (see §5). The portals' own payloads
survive untouched in each row's `raw` column, which is what the mapping reads.

- **Nawy** — 1,934 projects, 416 developers, 24,550 units (10,542 primary; the
  rest resale and filtered out). Gives unit-level facts.
- **Property Finder** — 1,378 projects, 486 developers. No per-unit data, so it
  contributes projects/developers/areas, not `units`.

**The scraper's schema could change** — the mapping fails safe (skips the row)
rather than crashing. Real rows are captured as offline fixtures in
`tests/fixtures/scraper_db/`, so the tests never touch the network.

---

## 3. What is NOT built yet

| Stage / piece | Owner | What it is |
|---|---|---|
| **Notify** | teammate | Slack alerts (Block Kit) to R&D. Router/digest logic buildable; *delivery* blocked until a `SLACK_BOT_TOKEN` exists. |
| **Feedback loop** | either | FastAPI Confirm/Reject endpoint + feedback handler (stubs). Coupled to the Slack alerts. |
| **Dashboard UI** | full-stack interns | Mentor's call: the **full-stack interns build the React/Next.js charts** against our insights API (§6). We provide endpoints, not screens. (Metabase is NOT being used.) |
| **More sources** | scraper team | Nawy + Property Finder are live. A third source now means asking the scraper team to collect it, not writing an adapter here — which is the point of the move. |
| **Deploy runbook** | either | Written deploy/rollback/restore procedure, and collection-failure alerting. CI, health checks and the migration chain are done; the procedure is not written down. |
| **Lead-time / ROI reporting** | either | Not started. |

---

## 4. Known issues (found by running against live data)

1. **A third of Nawy projects carry identity only.** The scraper captured
   623 of its 1,934 projects as bare compound records — no price, no delivery
   date, no payment terms (§5). Project-level price coverage is 68.8% for Nawy
   against ~100% when we called `/v1/search/compounds` ourselves. It is a
   coverage loss, not a correctness one: the figures that are there are the
   portal's own. Fixing it means asking the scraper team to capture the
   compound listing payload for those rows.
2. **`is_launch` changed signal.** It used to come from Nawy's new-launches
   page, which we no longer fetch and the scraper does not store. It now comes
   from Nawy's own `is_launch_summary` flag: 49 projects where the page gave
   24. Anything trending launch counts across that date needs to know.
3. **`PropertyType` enum vs reality.** Nawy uses 12 types; we now cover 11
   (added studio/loft/cabin). "Administrative"/"Medical" map to `commercial`.
   Any new source vocabulary needs an enum decision.

---

## 5. THE MENTOR'S ASK: all past data + "connected" — ✅ BUILT

Mentor's request: store **all** the developers' projects (not just new
launches), and make the records **connected** (relational). Done — the whole
Nawy catalogue is loaded into linked tables.

**Where the data comes from — the scraper project's database, since 2026-09-10.**
We used to call Nawy's endpoints ourselves. The scraper project already does,
so `collect/scraper_db.py` reads its tables in `tai_ai_db` instead (point
`SCRAPER_DB_URL` at it). Rows captured as offline fixtures in
`tests/fixtures/scraper_db/`.

| Scraper table | Rows read | Loads into |
|---|---|---|
| `realestate.developers` | 902 (416 Nawy, 486 PF) | `developers` |
| `realestate.projects` | 3,312 (1,934 Nawy, 1,378 PF) | `projects`, and `areas` derived from them |
| `realestate.units` | 24,550 Nawy, of which 10,542 primary | `units` (resale filtered out) |

**Its normalised columns are mostly empty and are not trusted.** On the projects
table `max_price`, `delivery_date`, `amenities` and `payment_plans` are null on
every row, and `starting_price` is filled for Property Finder only. The mapping
therefore reads the untouched portal payload in each row's `raw` column, and
uses columns only where they are genuinely populated (developers, units, names).

**Nawy arrives in two payload shapes.** 1,311 rows were captured from a single
listing inside the project (they carry a `compound` object naming their parent);
623 are the compound record itself and carry no price, no delivery date and no
payment terms. `source_id` is the compound id on both, so they are two
descriptions of one project — but roughly a third of Nawy projects now reach the
catalogue with identity only. Measured coverage after the switch:

| Field | Nawy | Property Finder |
|---|---|---|
| name / source_id | 100% | 100% |
| developer + area link | 99.7% | ~100% |
| min_price | 68.8% | 93.3% |
| delivery_date | 68.6% | 96.9% |
| down_payment_pct | 48.7% | 95.2% |

### The relational model as built
```
sources ──┐  (every entity carries source_id → sources)
          ├──< developers ──┐
          ├──< areas ───────┤
          └──< projects ────┴──(FKs)   projects is the hub
                  │
                  ├──< units          (price, beds, area, delivery, per unit)
                  ├──< availability   (computed rollup per project, time-stamped)
                  └──  is_launch flag + flat launches.project_id → projects.id
```
- **Identity:** `id` is a UUID we generate; the origin id lives only in
  `external_ref` ("nawy:1198"); provenance is the `source_id` FK. (See §2.)
- **Launches:** a project is flagged `is_launch=true` from the source's own
  marker — Nawy's `is_launch_summary` (49 projects), Property Finder's
  `constructionPhase == not_started` (68). The old Nawy signal was its
  new-launches page, which we no longer fetch and the scraper does not store.
- **Availability is computed, not fetched:** no source publishes an
  availability endpoint, so each snapshot is rolled up from a project's `units`
  (totals, price range, price/m², delivery range) and stamped with
  `snapshot_at`.
- **A project's price comes from its own units** where they exist, and falls
  back to the listing price otherwise. A listing-shaped Nawy row states one
  asking price, not the project's cheapest, so the rollup wins.

### Load order (so FKs resolve)
`developers → areas → projects → units → availability`. A **gap-fill** step
creates minimal `developers` rows for any id a project references but the
scraper's developers table does not list, and `areas` are derived entirely from
the projects — the scraper keeps no area table, but every Nawy payload carries
Nawy's own area id, so the id space the crawler used is preserved.

### Decisions (settled)
- **Scope of "past":** load **everything** — all 1,830 compounds (the whole
  market). ✅
- **Enrich units:** no longer a trade-off. The scraper holds every Nawy unit it
  has seen, so one run loads all 10,542 primary units in seconds instead of
  ~1,800 rate-limited API calls.
- **Shared-contract change:** the flat `launches` model was kept intact
  (additive `project_id` link), so the teammate's dedup work isn't broken — all
  53 tests still pass.

### Run it
```bash
# Needs SCRAPER_DB_URL in .env; no network access to the portals is required.
python scripts/collect.py --source nawy --dry-run   # read, map, report; write nothing
python scripts/collect.py --source nawy         # full catalogue incl. per-unit rows
python scripts/collect.py --source property_finder   # Property Finder (2nd source)
python scripts/dedup.py                         # link cross-source duplicates (run AFTER backfills)
```

---

## 5a. Second source: Property Finder — ✅ BUILT

`src/collect/property_finder.py` holds the mapping; `collect/scraper_db.py`
feeds it. Property Finder's `__NEXT_DATA__` payload is stored verbatim by the
scraper, so the mapping is unchanged from when we crawled the page ourselves —
1,378 projects, no LLM. Developers and areas are **derived from the projects**
(PF has no standalone feeds); areas are grouped at district level. **No per-unit
data**, so PF fills projects/developers/areas only. Rows land in the same tables
with `source_id=2`.

## 5b. Cross-source dedup — ✅ BUILT

`src/dedup/` (`normalize.py`, `matcher.py`, `resolver.py`) +
`scripts/dedup.py`. Links the same real entity seen by both sources:
- **Normalize** names to a match key (strip case, punctuation, noise words like
  "Developments"/"Group") — `"SODIC Developments"` and `"Sodic"` → `"sodic"`.
- **Match** with exact key + **RapidFuzz** fuzzy similarity (≥90), clustered by
  union-find. Projects are **blocked by developer** (only compare same-company
  projects) and matching is **number-aware** (`"La Vista 1"` ≠ `"La Vista 2"`).
- **Resolve**: pick the canonical row (lowest `source_id` → Nawy wins); duplicates
  get `canonical_id` → canonical. Projects are repointed to the canonical developer.
- Result: 874→642 developers, 3,171→2,520 projects. Re-runnable (resets each run).
- **Not semantic embeddings** — RapidFuzz is the right offline tool for short
  names. `dedup/embeddings.py` stays a stub (would need an embedding model).

---

## 6. Displaying on the CRM — insights API ✅ BUILT

**We own the data + API; the full-stack interns build the React/Next.js charts.**
Full reference for them: `docs/DASHBOARD_API.md`.

Run the API: `python -m uvicorn api.main:app --port 8000`
(Swagger at `/docs`, spec at `/openapi.json`.)

**Live insight endpoints** (`src/api/routes/insights.py` & `monitoring.py`),
all over the deduped catalogue. The headline eight:

| Endpoint | Answers |
|---|---|
| `/insights/market-share` | developer share by project count |
| `/insights/zones` | per-zone activity, competition, price range |
| `/insights/price-distribution` | projects by price bracket |
| `/insights/property-mix` | projects by property type |
| `/insights/delivery-pipeline` | projects by delivery year (supply) |
| `/insights/whitespace` | zones ranked by opportunity (low competition + value) |
| `/insights/payment-terms` | financing benchmark per developer |
| `/monitoring/quality` | duplicate rate, source coverage, completeness |

- **Common params:** `source` (nawy/property_finder), `dedup` (default true =
  count unique deduped projects), `limit`, some take `zone`.
- **CORS** enabled (browser apps can call it).
- **Auth:** every data endpoint requires an `X-API-Key` header
  (`src/api/security.py`); key set via `API_KEY` env
  (`config/settings.py`). `/health` and `/health/ready` are open — a probe that
  needs a key reports an outage the first time a key rotates. Empty `API_KEY`
  disables auth
  (local dev only). The key lives in the CRM **backend**, never in browser code.

---

## 7. How to run it (fresh machine / new session)

```bash
# 1. Start infra (Docker Desktop must be running first)
docker compose up -d

# 2. Python env — no browser to install any more
python -m venv .venv
.venv\Scripts\Activate.ps1              # Windows PowerShell
pip install -e ".[dev]"

# 3. Config — .env must exist (gitignored). Copy .env.example and fill in:
#    SCRAPER_DB_URL=<read-only DSN for the scraper project's tai_ai_db>
#    API_KEY=<strong random>   (auth for the insights API; empty = auth off, dev only)
#    LLM_BASE_URL + OPENAI_API_KEY   (the chatbot only; collection needs no LLM)

# 4. Sanity check — offline: no database, no network, no LLM
pytest -q                                # expect 777 passed

# 5a. Catalogue collection → developers/areas/projects/units/availability
#     Reads the scraper project's database; needs SCRAPER_DB_URL, not the portals.
python scripts\collect.py --source nawy --dry-run   # read + map + report, write nothing
python scripts\collect.py --source nawy
python scripts\collect.py --source property_finder

# 5b. Cross-source dedup (run AFTER both collections)
python scripts\dedup.py

# 5c. Serve the insights API (needs API_KEY in .env for auth)
python -m uvicorn api.main:app --port 8000   # docs at /docs
#    /health       liveness
#    /health/ready readiness — own DB gates it, scraper DB reported

# 6. Inspect the data
docker compose exec postgres psql -U launch_intel -d launch_intel
#   \dt                     list tables
#   -- connected view through the relational model:
#   SELECT p.name, d.name AS developer, a.name AS area, p.min_price
#     FROM projects p
#     JOIN developers d ON d.id = p.developer_id
#     JOIN areas a      ON a.id = p.area_id
#     ORDER BY p.min_price DESC NULLS LAST LIMIT 10;
#   \q                      quit
```

### Gotchas
- **Docker Desktop stops on reboot** — restart it, then `docker compose up -d`.
- **Collection is idempotent.** Every run upserts on `external_ref`, so
  re-running is safe and a run that changes nothing is normal — the scraper's
  catalogue refreshes in batches weeks apart.
- **Always run `scripts/dedup.py` after collecting.** A source run repoints
  projects at that source's own developer, which undoes the canonical mapping.
  Collection without dedup leaves the API answering — with wrong numbers.
- **`LLM_BASE_URL` must point at the company gemma-4 endpoint.** The chatbot is
  the only thing that calls a model; collection needs none.
- **Never put the real API key in `*.example` files** — those are committed.
  It goes only in `.env` (gitignored).

---

## 8. Repo map

```
src/                import root (on PYTHONPATH; packages below are top-level: `from collect.scraper_db import ScraperDb`)
  config/          settings.py (env-layered)
  models/          shared contract: Developer, Area, Project, Unit, Amenity, Availability + the PropertyType vocabulary
  collect/         scraper_db.py — read the scraper project's tables → models (no LLM, no crawling), behind one SourceCollector protocol;
                   property_finder.py holds PF's mapping; base/report/absence/snapshot/coerce/field_map are the shared machinery
  dedup/           normalize.py, matcher.py (RapidFuzz), resolver.py — cross-source dedup
  db/              engine, tables, repository (upserts + dedup writes), dedup_checks, migrations/ (Alembic)
  metrics/         quality.py — duplicate rate / coverage / completeness (lead_time.py still stub)
  api/             main.py, security.py (API key), dependencies.py, schemas.py, routes/ (insights, monitoring, launches, projects, chat, health, console)
  chatbot_agent/   LangGraph SQL chatbot over the catalogue (graph, nodes/, tools/), on a read-only role
  pipeline/        flows.py (collect + dedup), deployments.py (the cron schedules)
  notify/ feedback/   ← stubs, TODO markers
scripts/           collect.py (--source nawy|property_finder, --dry-run, --limit), dedup.py, serve_flows.py,
                   export_launches.py, setup_roles.sql; seed_sources.py stub
evals/             chatbot question set, scored against the live catalogue
tests/             mirrors src/; 777 tests, all offline — fixtures/scraper_db/ holds real rows from tai_ai_db
docs/              this file + DASHBOARD_API.md / FRONTEND_INTEGRATION.md (frontend handoff), DATABASE_SCHEMA.md, INSIGHTS_EQUATIONS.md
```

Migrations (Alembic): 17 revisions, single head. `alembic heads` is asserted in
CI — two heads is what merging two branches that each added a migration
produces, and nothing fails until a deploy runs `alembic upgrade head`.
**Head: `d2e3f4a5b6c7`** (drops the retired crawl tables).

---

## 9. Suggested next actions (pick by goal)

- **Trends over time (biggest unlock):** set up a **weekly re-sync** (Windows Task
  Scheduler or Prefect) so `availability` snapshots + `first_seen_at` accumulate
  history → price movement, absorption velocity, new-entrant detection. History
  only builds going forward, so start it early. (May want a project-price snapshot
  table so price-movement covers all projects, not just the 24 with units.)
- **Chatbot (`src/chatbot_agent/`):** text-to-SQL over the relational schema; the
  FKs make the joins possible. LangGraph loop (`chatbot` ↔ `tools`) against the
  self-hosted `gemma-4` endpoint (`LLM_BASE_URL`). Run it with
  `python -m chatbot_agent.app`. **Before any shared environment: set
  `DATABASE_READONLY_URL` to a `GRANT SELECT`-only role.** The SQL it runs is
  LLM-authored; `tools/postgres.py` refuses anything but a single SELECT/WITH
  and runs it in a READ ONLY transaction with a statement timeout, but the
  least-privilege role is the defence that shouldn't be skipped.
  Still open: no eval set for SQL accuracy, and no UI beyond the CLI.
- **Lead-time tracking (#21)** — self-contained code task.
- **Notifications:** router/digest logic is buildable; Slack *delivery* needs a
  `SLACK_BOT_TOKEN`.
- **Handed off:** the React dashboard (full-stack interns, against §6 API).
- **Deploy runbook:** the procedure, not the plumbing. CI, health checks and the
  single-head migration chain are done.

### Blocked on external input (not code)
Eval-set labelling, the 3 Validation Gates (need R&D humans), Slack token,
production deploy, ROI baseline.

---

## 9. Retiring our own crawling (2026-09-10)

The project used to crawl Nawy and Property Finder itself: `watch/` fetched
pages and detected change, `extract/` had ScrapeGraphAI pull launches out of
them, and the results landed in a flat `launches` table alongside `raw_content`
and `fetch_log`.

**All of it is gone.** Two things made it dead weight rather than a second
opinion:

1. **Nothing read `launches` back.** No API route, no metric, no export and no
   chatbot tool queried it. `/launches` has always been built from the
   relational catalogue, and `projects.is_launch` is the launch signal. It was a
   write-only table with an LLM bill attached.
2. **The scraper project already crawls both portals**, and now feeds the
   catalogue directly (§5).

What went with it: `src/watch/`, `src/extract/`, `src/pipeline/tasks.py`,
`scripts/run_source.py`, the `config/sources*.yaml` crawl registry, the `Launch`
/ `SourceConfig` / `RawPage` / `Candidate` / `SourceEvidence` contracts, the
`launches` / `raw_content` / `fetch_log` tables (migration `d2e3f4a5b6c7`), and
2.6 MB of saved HTML fixtures. The `PropertyType` vocabulary survived the
`models/launch.py` split into `models/property_type.py` — the catalogue
canonicalises through it on every write.

Dependencies dropped: `scrapegraphai`, `playwright`, `openai` (direct),
`httpx`, `tenacity`, `pyyaml`, `beautifulsoup4`. The worker image no longer
installs Chromium, which was several hundred megabytes and minutes per build;
it is now the API image with a different entrypoint.

Three known issues disappeared with the code that caused them: the flat table's
duplicate re-inserts, `confidence` stuck at 1.0, and the change detector's
`.crawl_state.json` state file that died with the container.

**Consequences to be aware of:**
- We can no longer extract a launch from an arbitrary page. Adding a third
  source is now a request to the scraper team, not an adapter written here.
- Our data freshness is their schedule. Every collection run logs how old their
  copy is and warns past 30 days; `/health/ready` reports it too.

---

_Last updated: 2026-09-10. This session: **collection moved off our own crawlers
onto the R&D scraper project's database** (§5), **the crawling path retired
entirely** (§9), collection cadence matched to how often that database actually
changes (daily, §5), upstream-staleness logging, `/health/ready`, a
single-head migration check in CI, and a first `.env` on this host. 777 tests
pass, fully offline — no database, no network, no LLM. Migration head:
`d2e3f4a5b6c7`. Uncommitted work from this session — commit before continuing._
