# Database Schema — reference for the DB team

The Launch Intelligence catalogue: competitor real-estate projects collected
from Egyptian portals, deduplicated across sources, and snapshotted over time.

This document is what you need to provision access and read the data correctly.
It is generated from the live database, not from the models.

**Engine:** PostgreSQL 16 (`pgvector/pgvector:pg16` image; the `vector`
extension is enabled but not yet used by any table).
**Schema:** `public`.
**Migrations:** Alembic. Current head `a9b0c1d2e3f4`. The `alembic_version`
table records it — **never edit it by hand**.

---

## 1. Access — what to provision

Four roles, because four different things connect and they need different rights.
Created by `scripts/setup_roles.sql`.

| Role | Login | Rights | Used by |
|---|---|---|---|
| `launch_intel_migrator` | yes | Owns the tables; the only role that may change the schema | The migrate step |
| `launch_intel_app` | yes | SELECT/INSERT/UPDATE/DELETE. **No DDL** | API, collectors, scheduler |
| `launch_intel_ro` | yes | SELECT only | The chatbot, whose SQL a language model writes |
| `launch_intel` | yes | Superuser, owns the database | Bootstrap and DBA only — **nothing connects as it** |

**No serving process runs as a superuser.** Verified: the app role can read and
write rows and is refused `CREATE TABLE` ("permission denied for schema public")
and `DROP TABLE` ("must be owner of table projects"); the read-only role is
refused `DELETE`.

> **Why `launch_intel` still exists.** It is the Postgres image's bootstrap user
> (`POSTGRES_USER`) and the owner of the database itself, so dropping it would
> break container initialisation and leave the database ownerless — and the
> image recreates it on any fresh volume regardless. The security goal is met by
> nothing *using* it: it appears in no connection string. If you want it gone
> entirely, that means changing `POSTGRES_USER` and rebuilding the volume, which
> is a migration rather than a grant.

### What we recommend for your team

A **separate read-only role**, so its access can be revoked or audited without
touching the four above:

```sql
CREATE ROLE db_team_ro LOGIN PASSWORD '<generate a strong one>';

GRANT CONNECT ON DATABASE launch_intel TO db_team_ro;
GRANT USAGE ON SCHEMA public TO db_team_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO db_team_ro;

-- Without this, tables created by future migrations are invisible to the role
-- and someone has to remember to re-grant. This is the step most often missed.
ALTER DEFAULT PRIVILEGES FOR ROLE launch_intel IN SCHEMA public
  GRANT SELECT ON TABLES TO db_team_ro;
```

Connection string shape:

```
postgresql://db_team_ro:<password>@<host>:5432/launch_intel
```

**If you need write access**, tell us which tables and why. Everything in here
is written by the collection pipeline, and a manual write will be silently
overwritten by the next run — the upsert reconciles on `external_ref`, not on
what is currently in the row. See §6.

### Two things to know before connecting

- **`checkpoint*` tables are not ours.** They belong to the chatbot's LangGraph
  checkpointer, which creates and manages them itself. Exclude them from any
  migration tooling you point at this database — an autogenerate pass will
  otherwise propose dropping them.

---

## 2. The model in one paragraph

`sources` is a small registry of where data comes from. `developers`, `areas`
and `projects` are the entities; `projects` is the hub — it belongs to one
developer and one area and owns many `units`. `availability` is the time series:
one row per project per collection run.

Every entity carries `source_id` (which portal reported it) and `external_ref`
(that portal's own id). The same real project reported by two portals produces
**two rows**, linked by `canonical_id`. Understanding that is the difference
between correct counts and double-counted ones — see §4.

```
sources ──┬── developers ──┐
          ├── areas ───────┤
          ├── projects ────┴──> (developer_id, area_id)
          │      │
          │      ├── units             (many per project)
          │      ├── availability      (one per project per run)
          │      └── project_amenities ──> amenities  (facility vocabulary)
          └── (source_id on every table above)
```

---

## 3. Tables

Row counts are live as of 2026-08-19.

| Table | Rows | Size | What it holds |
|---|---:|---:|---|
| `projects` | 3,189 | 14 MB | Compounds/projects. The hub table. |
| `units` | 8,498 | 31 MB | Individual units within a project. |
| `developers` | 877 | 976 kB | Development companies. |
| `areas` | 100 | 144 kB | Zones/neighbourhoods. |
| `availability` | 5,414 | 1.5 MB | Time series — one row per project per run. |
| `amenities` | 79 | 88 kB | Facility vocabulary (pool, gym, security…). |
| `project_amenities` | 10,056 | 1.3 MB | Which project offers which amenity. |
| `sources` | 4 | 48 kB | Registry of data sources. |
| `alembic_version` | 1 | 24 kB | Migration bookkeeping. Do not touch. |
| `checkpoint*` (4 tables) | ~170 | 500 kB | Chatbot conversation state. Not ours. |

---

### `sources`

The registry. Small, stable, and the join target for every `source_id`.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | integer | no | PK. Stable — safe to hardcode in a join. |
| `name` | varchar(50) | no | UNIQUE. `nawy`, `property_finder`, … |
| `display_name` | varchar(100) | no | Human label. |
| `base_url` | text | yes | |
| `source_type` | varchar(32) | yes | `aggregator` or `developer_site`. |
| `is_active` | boolean | no | Default `false`. **See the warning below.** |
| `created_at` | timestamptz | no | Default `now()`. |

Current contents:

| id | name | display_name | type | is_active |
|---:|---|---|---|---|
| 1 | `nawy` | Nawy | aggregator | true |
| 2 | `property_finder` | Property Finder | aggregator | **false** |
| 3 | `sodic` | SODIC | developer_site | false |
| 4 | `palm_hills` | Palm Hills | developer_site | false |

> **`is_active` does not mean what it looks like.** Property Finder is actively
> collected — 1,354 projects — despite `is_active = false`. The collection
> pipeline reads its own registry in code, not this column, so this flag is
> stale metadata. **Do not filter on it.** Use presence of rows instead. We are
> tracking this as a defect.

---

### `developers`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK, `gen_random_uuid()`. Ours, not the source's. |
| `source_id` | integer | no | FK → `sources.id`. |
| `external_ref` | varchar(128) | no | **UNIQUE.** `"nawy:1198"` — the source's own id, prefixed. |
| `name` | varchar(255) | no | |
| `slug` | varchar(255) | yes | |
| `logo_url` | text | yes | |
| `description` | text | yes | |
| `projects_count` | integer | yes | As reported by the source. Not our count — do not use it. |
| `raw` | jsonb | yes | The source's original payload. |
| `first_seen_at` | timestamptz | no | |
| `last_synced_at` | timestamptz | no | |
| `canonical_id` | uuid | yes | FK → `developers.id`, `ON DELETE SET NULL`. NULL = canonical. |

Constraints: `CHECK (canonical_id IS NULL OR canonical_id <> id)`.
Index: `canonical_id`.

---

### `areas`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK. |
| `source_id` | integer | no | FK → `sources.id`. |
| `external_ref` | varchar(128) | no | UNIQUE. |
| `name` | varchar(255) | no | "New Cairo", "New Cairo City" — spellings vary by source. |
| `slug` | varchar(255) | yes | |
| `city` | varchar(255) | yes | **Frequently NULL** — Nawy does not publish it. |
| `raw` | jsonb | yes | |
| `last_synced_at` | timestamptz | no | |
| `canonical_id` | uuid | yes | FK → `areas.id`, `ON DELETE SET NULL`. |

Constraints: `CHECK (canonical_id IS NULL OR canonical_id <> id)`.
Index: `canonical_id`.

> 100 area rows resolve to **81 canonical areas**, of which **76 currently
> have projects** — the other 5 are real zones nobody has listed in yet.
> (82/77 until 2026-08-25, when the normaliser learned to fold ordinals and
> merged "6 October City" into "6th of October City".)
> Grouping by `areas.name` instead of the canonical name reports New Cairo at
> 383 projects rather than 523, a 27% undercount. See §4.

---

### `projects` — the hub

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK. |
| `source_id` | integer | no | FK → `sources.id`. |
| `external_ref` | varchar(128) | no | **UNIQUE.** The upsert key. |
| `name` | varchar(255) | no | |
| `slug` | varchar(255) | yes | |
| `developer_id` | uuid | yes | FK → `developers.id`. Nullable by design — a source may list a project before we ingest its developer. |
| `area_id` | uuid | yes | FK → `areas.id`. Same reason. |
| `min_price` | float8 | yes | **Entry price** — the cheapest listed unit, EGP. NULL for 41% of rows. |
| `currency` | varchar(8) | yes | Always `EGP` today. |
| `property_types` | text[] | no | Lowercase, no spaces (enforced). Can be empty. |
| `is_launch` | boolean | no | **Narrowed 2026-08-25.** Nawy: on its curated new-launches page. Property Finder: construction not started. 99 rows, 98 unique through canonical. |
| `delivery_date` | varchar(64) | yes | **Exactly four digits or NULL** (enforced). A year, not a date. |
| `image_url` | text | yes | |
| `description` | text | yes | |
| `raw` | jsonb | yes | Source payload. Payment terms live in here — see §5. |
| `first_seen_at` | timestamptz | no | |
| `last_synced_at` | timestamptz | no | |
| `canonical_id` | uuid | yes | FK → `projects.id`, `ON DELETE SET NULL`. |

Constraints:
- `CHECK (canonical_id IS NULL OR canonical_id <> id)`
- `CHECK (delivery_date IS NULL OR delivery_date ~ '^[0-9]{4}$')`
- `CHECK (min_price IS NULL OR min_price >= 0)`
- `CHECK` property_types are lowercase and space-free

Indexes: `developer_id`, `area_id`, `source_id`, `is_launch`, `canonical_id`.

---

### `units`

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK. |
| `source_id` | integer | no | FK → `sources.id`. |
| `external_ref` | varchar(128) | no | UNIQUE. |
| `project_id` | uuid | yes | FK → `projects.id`. |
| `property_type` | varchar(64) | yes | |
| `unit_area_sqm` | float8 | yes | `CHECK >= 0`. The only area figure in the schema. |
| `bedrooms` | integer | yes | **0 is a studio, not missing.** |
| `bathrooms` | integer | yes | |
| `price` | float8 | yes | `CHECK >= 0`. EGP. |
| `currency` | varchar(8) | yes | |
| `ready_by` | varchar(32) | yes | |
| `finishing` | varchar(64) | yes | |
| `sale_type` | varchar(16) | yes | `CHECK IN ('primary','resale')`. **All rows are `primary`.** |
| `raw` | jsonb | yes | |
| `last_synced_at` | timestamptz | no | |

Indexes: `project_id`, `source_id`, `sale_type`.

> **Only Nawy contributes units.** Property Finder's listings carry no per-unit
> data, so a project sourced from Property Finder has zero unit rows. That is
> missing data, not an empty project.

---

### `amenities` and `project_amenities`

A controlled vocabulary of facilities, promoted out of `projects.raw` in
migration `f8a9b0c1d2e3`.

`amenities`:

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK. |
| `source_id` | integer | no | FK → `sources.id`. |
| `external_ref` | varchar(128) | no | UNIQUE. `"property_finder:<uuid>"`. |
| `name` | varchar(128) | no | Indexed. |

`project_amenities`:

| Column | Type | Null | Notes |
|---|---|---|---|
| `project_id` | uuid | no | PK part, FK → `projects.id`, `ON DELETE CASCADE`. |
| `amenity_id` | uuid | no | PK part, FK → `amenities.id`, `ON DELETE CASCADE`. |

79 amenities, 10,056 links, averaging 7.4 per project (max 24). Ids map
**one-to-one onto names**, so this is a clean vocabulary — comparing two
projects on a facility is an equality test, not a text match.

> **Property Finder only.** Nawy publishes no amenities, so a Nawy-only project
> has no rows here. That is missing data, not a project without facilities.

> **Read through `canonical_id`, or you lose 40% of it.** Links are recorded
> against the project row that *reported* them, preserving provenance — and
> because Nawy often wins canonical, the Property Finder row carrying the
> amenities is the duplicate. Reading off canonical rows directly finds 790
> projects; resolving through `canonical_id` finds **1,280**.
>
> ```sql
> SELECT coalesce(p.canonical_id, p.id) AS project_id, a.name
> FROM project_amenities pa
> JOIN projects p  ON p.id = pa.project_id
> JOIN amenities a ON a.id = pa.amenity_id
> GROUP BY 1, 2;
> ```

---

### `availability` — the time series

One row per project per collection run. **Append-only** — never updated.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | uuid | no | PK. |
| `project_id` | uuid | no | FK → `projects.id`. |
| `source_id` | integer | no | FK → `sources.id`. |
| `snapshot_at` | timestamptz | no | One timestamp shared by every row in a run — this is the run id. |
| `total_units` | integer | yes | |
| `available_units` | integer | yes | |
| `min_price` | float8 | yes | |
| `max_price` | float8 | yes | |
| `price_per_sqm_min` | float8 | yes | |
| `price_per_sqm_max` | float8 | yes | |
| `unit_types` | text[] | no | |
| `delivery_range` | varchar(64) | yes | |
| `is_listed` | boolean | no | **`false` = the source stopped listing this project.** |

Unique: `(source_id, project_id, snapshot_at)` — makes a retried run idempotent.
Index: `(project_id, snapshot_at)`.

> `is_listed = false` rows carry **no prices**, deliberately. The row records a
> disappearance; repeating the last known price would make a withdrawn project
> read as live. When reading "current" state, take the latest snapshot per
> project and check this flag.

History is shallow: **4 distinct runs** so far. Anything trend-shaped needs
months of accumulation before it means anything.

---

## 4. The one thing to get right: deduplication

Both portals list many of the same projects. We keep **both rows** and link
them, rather than merging and losing provenance.

- `canonical_id IS NULL` → this row is canonical (or has no duplicate).
- `canonical_id = <uuid>` → this row is a duplicate of that one.

**Every aggregate query must filter on `canonical_id IS NULL`,** or it
double-counts.

```sql
-- Correct: 2,666 real projects
SELECT count(*) FROM projects WHERE canonical_id IS NULL;

-- Wrong: 3,189 — counts cross-source duplicates twice
SELECT count(*) FROM projects;
```

The same applies to `developers` (877 rows → 652 real companies) and `areas`
(100 rows → 81 canonical, 76 with projects).

### Resolving a zone name

Because area spellings differ by source, group by the **canonical** area's name:

```sql
SELECT coalesce(ca.name, a.name) AS zone, count(*) AS projects
FROM projects p
JOIN areas a  ON a.id = p.area_id
LEFT JOIN areas ca ON ca.id = a.canonical_id
WHERE p.canonical_id IS NULL
GROUP BY 1
ORDER BY 2 DESC;
```

Grouping on `a.name` instead reports New Cairo at 383 rather than 523.

One subtlety if you also select the city: use
`CASE WHEN a.canonical_id IS NOT NULL THEN ca.city ELSE a.city END`, **not**
`coalesce(ca.city, a.city)`. A canonical area with a NULL city is a real answer,
and coalescing falls back to the duplicate's city, which splits the zone again.

### Invariants, checked every run

`scripts/dedup.py` asserts the following after every pass and **exits 1** if
any fails, so a scheduler treats a broken catalogue as a failed run:

- no row points at a canonical that does not exist
- no canonical chains — a duplicate's canonical is never itself a duplicate
- no row is its own canonical
- canonical + duplicates accounts for every row, per entity
- per-source project count does not move more than ±10% run-over-run
- no single developer holds more than 25% of all projects (over-merge signal)

Drift is compared **within a source**, not globally: the sources run on
different cadences, so a global comparison flags every run in which only one
source collected.

### Refresh timing

`canonical_id` is recomputed from scratch by a dedup pass that runs after
collection (05:00 Africa/Cairo). A project collected at 06:00 has
`canonical_id = NULL` until the next dedup — so it is *counted as canonical*
for up to a day before being linked. Expect small day-to-day movement in totals
that is not real market movement.

---

## 5. Fields that are not where you would expect

**Payment terms are in `projects.raw`, not in a column.** The two sources
disagree on shape:

```sql
SELECT coalesce(
         (raw->'developerPlan'->>'downPaymentPercentage')::float,  -- Nawy
         (raw->>'downPaymentPercentage')::float                    -- Property Finder
       ) AS down_payment_pct,
       (raw->'developerPlan'->>'numberOfInstallmentYears')::float AS installment_years
FROM projects WHERE canonical_id IS NULL;
```

Installment years are Nawy-only.

**Amenities are no longer in `raw`** — they were promoted to their own
tables (above). The `raw->'amenities'` array is still present and is now
redundant; read the tables.

**There is no project-level area.** `unit_area_sqm` on `units` is the only
square-metre figure; price-per-sqm must be derived from units or read from
`availability`.

**`raw` is the full source payload** and is the largest thing in the database
(most of `projects`' 14 MB and `units`' 31 MB). Do not `SELECT *` across
thousands of rows unless you want it.

---

## 6. Who writes what

Everything is written by our collection pipeline. Nothing else should write.

| Table | Written by | How |
|---|---|---|
| `developers`, `areas`, `projects`, `units` | collector | `INSERT … ON CONFLICT (external_ref) DO UPDATE`, coalescing non-null fields |
| `availability` | collector | append-only insert per run |
| `*.canonical_id` | dedup pass | reset and recomputed every run |
| `sources` | migration | seeded |
| `alembic_version` | Alembic | migrations |

**A manual UPDATE will not survive.** The upsert reconciles on `external_ref`
and overwrites with what the source currently says. If a value is wrong, it is
wrong at the source or in our mapping — tell us rather than patching the row.

Collection cadence: Nawy daily at 02:00, Property Finder daily at 03:00, dedup
daily at 05:00 Africa/Cairo. Both sources are read from the R&D scraper
project's database, which is itself refreshed in occasional batches — so a run
that changes nothing is normal, and the run log states how old the scraper's
copy is.

---

## 7. Tables that used to be here

`launches`, `raw_content` and `fetch_log` were from an earlier
crawl-and-extract design. All three were empty, nothing read them, and they
were **dropped on 2026-09-10** by migration `d2e3f4a5b6c7`, along with the
`watch/` and `extract/` code that wrote them.

If you have an integration that still names one of them, it was reading an
empty table: the launch feed is `/launches` over the catalogue, and whether a
project is a launch is `projects.is_launch`.

---

## 8. Ready-made queries

**Current state of every project** (latest snapshot, still listed):

```sql
SELECT DISTINCT ON (a.project_id)
       p.name, a.snapshot_at, a.min_price, a.total_units
FROM availability a
JOIN projects p ON p.id = a.project_id
WHERE p.canonical_id IS NULL
ORDER BY a.project_id, a.snapshot_at DESC;
-- then filter is_listed in an outer query if you want live listings only
```

**Projects a source has dropped:**

```sql
SELECT DISTINCT ON (project_id) project_id, snapshot_at, is_listed
FROM availability
ORDER BY project_id, snapshot_at DESC;
-- rows where is_listed = false were withdrawn or sold out
```

**Unit rollup for a project:**

```sql
SELECT count(*)                    AS units,
       min(price)                  AS from_price,
       max(price)                  AS to_price,
       min(price / nullif(unit_area_sqm, 0)) AS price_per_sqm_min
FROM units WHERE project_id = $1;
```

`nullif` matters — a zero area would divide by zero.

---

## 9. Known defects, stated up front

1. **`sources.is_active` is stale** and contradicts reality. Do not filter on it.
2. **Legacy tables still exist** (§7).
3. **`launch_intel` remains as the bootstrap superuser** but is used by nothing;
   see the note in §1 for why it cannot simply be dropped.
4. **`developers.projects_count`** is the source's own claim, not our count, and
   the two disagree.
5. **Snapshot history is 4 runs deep.** Nothing time-series is meaningful yet.

---

## 10. Questions

Schema shape: this document and `src/db/tables.py` agree; the database is the
authority and this was generated from it.

Anything about *what a number means* — dedup, entry prices, coverage — ask us.
Those are judgement calls baked into the pipeline, and the column names do not
carry them. `docs/INSIGHTS_EQUATIONS.md` covers how the API derives its figures
from these tables.
