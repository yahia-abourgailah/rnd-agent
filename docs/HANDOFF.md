# Developer handoff — rnd-agent

**Written:** 2026-07-30 · **Rewritten:** 2026-09-10

Read this end to end before writing code. Sections 1–3 get you running and
oriented; section 4 is the stuff that will bite you.

Ask questions early. If a task's acceptance criteria are unclear, ask rather than
guess — a wrong assumption here costs more than a message.

---

## 1. What this project is

A connected catalogue of the Egyptian new-build market: every developer,
project, unit and zone the market publishes, deduplicated across sources and
served to the R&D team's CRM over a read-only API.

The flow, and where each stage lives:

```
collect/        read the scraper project's database -> contract models
dedup/          match the same developer/project/area across sources
db/             persist; the relational catalogue is the product
api/            read-only FastAPI for the CRM dashboard
chatbot_agent/  LangGraph agent answering questions in SQL over that data
pipeline/       Prefect flows and the cron schedules that run them
```

**We do not crawl.** The R&D scraper project fetches Nawy and Property Finder on
its own schedule and publishes them into `realestate.*` in `tai_ai_db`; we read
those tables. There used to be a `watch/` + `extract/` path that crawled the same
two portals and had an LLM write into a flat `launches` table nothing read; it was
retired on 2026-09-10. If you find a reference to `watch`, `extract`,
`scrapegraphai`, `playwright`, `run_source.py` or a `sources.yaml` crawl registry
anywhere, it is a leftover — see §9 of `docs/PROJECT_STATUS.md`.

Read `docs/PROJECT_STATUS.md` next — it is the detailed status of every
component. `docs/FRONTEND_INTEGRATION.md` is the API contract already handed to
the frontend team; **treat its endpoint paths and response shapes as a contract
you may not silently break.**

---

## 2. Getting it running

### Layout rule (read this first)

`src/` is a **path root, not a package**. Its subfolders are top-level packages:

```python
from collect.scraper_db import ScraperDb   # correct
from config.settings import settings       # correct

from src.collect.scraper_db import ScraperDb  # WRONG — will not import
import launch_intel                           # WRONG — this package no longer exists
```

There is deliberately **no `src/__init__.py`**. Do not add one; it breaks the
packaging config in `pyproject.toml`. If you see `launch_intel` anywhere outside
a database username, it is a leftover from an old layout — see §4.1.

### Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"          # no browser to install
cp .env.example .env             # fill in SCRAPER_DB_URL at minimum
docker compose up -d             # postgres+pgvector, redis, the API
alembic upgrade head
```

### Check it works

```bash
pytest -q                                    # 777 pass, offline: no DB, no network, no LLM
make collect-dry SOURCE=nawy                 # reads the scraper DB, writes nothing
curl localhost:8000/health/ready             # readiness, with catalogue + upstream state
```

`collect-dry` is the fastest end-to-end confidence check that your `.env` is
right: it reads ~1,900 real rows, maps them, and prints per-field coverage
without touching our database.

---

## 3. How the work is shaped

- **Adding a source** is a request to the scraper team, not an adapter written
  here. Once they collect it, `collect/scraper_db.py` gets a collector class and
  `collect/registry.py` gets one line.
- **Changing a published figure** means changing `docs/INSIGHTS_EQUATIONS.md` too,
  and the golden tests that pin the formulas.
- **Always run `scripts/dedup.py` after collecting.** A source run repoints
  projects at that source's own developer, undoing the canonical mapping.
  Collection without dedup leaves the API answering, with wrong numbers.

Open work is listed in §3 of `docs/PROJECT_STATUS.md`. The largest pieces are
Slack notifications (blocked on a bot token), the feedback loop coupled to them,
and a written deploy runbook.

---

## 4. Things that will bite you

### 4.1 Never move a package without updating its imports

On 2026-07-30 a commit moved `src/launch_intel/*` to `src/*` — 80 files renamed,
zero imports updated. Every module in the project failed to import, and the repo
sat in that state until it was found. Docs, `Dockerfile` and `alembic.ini` all
still pointed at the old package too.

If you restructure anything: `grep -rn "old_name" .` across **all** file types —
not just `.py`. Config files, Dockerfiles and docs hold import paths too. Then run
this before you commit:

```bash
python -c "
import importlib, pathlib, sys
sys.path.insert(0, 'src')
for p in pathlib.Path('src').rglob('*.py'):
    if 'migrations' in p.parts: continue
    m = '.'.join(p.relative_to('src').with_suffix('').parts).removesuffix('.__init__')
    try: importlib.import_module(m)
    except Exception as e: print('FAIL', m, type(e).__name__, e)
"
```

It must print nothing. `make test` alone does **not** catch this — plenty of
modules have no test that imports them.

### 4.2 Nothing may open a connection at import time

A module that connects to Postgres (or an LLM endpoint) when imported makes the
whole package unimportable without live infrastructure, and untestable in CI. Build
engines and clients lazily — `get_engine()` in `chatbot_agent/tools/postgres.py`
is the pattern to copy. The check in 4.1 catches violations.

### 4.3 The LLM is not trusted input

Anything the model produces — SQL, tool arguments — is untrusted. It goes through
validation before it touches the database or the API response. Don't add a code
path that runs model output directly. If you need a new tool for the agent, it
gets the same allow-list treatment as `query_database`.

### 4.4 The scraper's data is not trusted either

It is another team's copy of a portal's payload, and it arrives in shapes their
schema does not describe. Its `projects.max_price`, `delivery_date`, `amenities`
and `payment_plans` are empty on every row; Nawy arrives in two different payload
shapes; more than half its units are resale. The mapping in
`collect/scraper_db.py` reads the untouched portal payload in `raw` and fails
safe — a row it cannot map is skipped, not guessed at. Keep that: one
unmappable row must never abort a run of 1,900. (It did once, over an empty
string. See `test_an_empty_location_does_not_take_the_whole_run_down`.)

### 4.5 A run that reaches too little must not delete

`collect/absence.py` decides whether a run covered enough of the catalogue to
retire what it did not see. Without it, a truncated run looks exactly like the
market withdrawing every project at once — and the retirement is not
recoverable. Same reasoning behind the sanity floors and `COVERAGE_FLOORS` in
`pipeline/flows.py`: a run that returns the right number of rows with every
field empty is the failure a record count cannot see.

### 4.6 Our freshness is somebody else's schedule

The scraper's catalogue refreshes in batches weeks apart. A collection run that
changes nothing is normal. Every run logs how old their copy is and warns past
30 days; `/health/ready` reports it too. Don't add a check that treats "no
change" as a failure, and don't raise the collection cadence above daily —
polling faster than the upstream changes only writes duplicate availability
snapshots into the one table whose history cannot be rebuilt.

### 4.7 Migrations

Schema changes go through Alembic (`alembic revision --autogenerate -m "..."`),
never a hand-edited table. **Read the generated migration before committing** —
autogenerate gets column drops and type changes wrong often enough to matter.
CI asserts a single head. Current head: `d2e3f4a5b6c7`.

### 4.8 Conventions

- Type hints everywhere; Pydantic models for data crossing a boundary, not raw dicts.
- Config from `config/settings.py` only — no `os.environ` reads scattered in modules,
  no `load_dotenv()`, no hardcoded URLs or secrets.
- Comments explain **why**, not what. The existing codebase does this well; match it.
- Tests mirror `src/` structure. **Tests must not need network, a database or an
  LLM** — the whole suite runs offline today, and that is worth keeping. Stub the
  model (`tests/test_chatbot_agent/test_graph.py`) and use the real captured rows
  in `tests/fixtures/scraper_db/` for mapping.
- Don't change behaviour and reformat in the same commit.

---

## 5. First week

1. Get set up (§2) and confirm 777 tests pass and `/docs` loads.
2. Read `docs/PROJECT_STATUS.md`, then `collect/scraper_db.py` →
   `pipeline/flows.py` → `db/repository.py` in that order. That is the spine.
3. Run `make collect-dry SOURCE=nawy` and read the coverage report against §5 of
   the status doc. Understanding why `min_price` is 68.8% teaches you the data.
4. Then pick from §3 of the status doc.

If you're stuck for more than half a day, ask. Post what you tried and the exact
error, not just "it doesn't work".
