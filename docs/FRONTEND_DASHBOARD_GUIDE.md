# Building the dashboard — a guide for the frontend team

How to build the CRM's competitive-intelligence screens against the Launch
Intelligence API, and how to wire the chatbot.

**Who owns what:** we own the data, the collection and these endpoints. You own
the screens. Everything is read-only JSON except `POST /chat`.

Read this first, then use the two references beside it:

| Document | For |
|---|---|
| this file | what the system is, which endpoint builds which widget, the chatbot |
| [`FRONTEND_INTEGRATION.md`](FRONTEND_INTEGRATION.md) | conventions, TypeScript types, error semantics |
| [`DASHBOARD_API.md`](DASHBOARD_API.md) | field-by-field reference for every endpoint |

Everything below was checked against the running service, not against intent.

---

## 1. What this system actually does

```
scraper project (Nawy + Property Finder)
        │  realestate.developers / projects / units
        ▼
collect  → our catalogue (developers, areas, projects, units, availability)
        ▼
dedup    → the same real project listed by both portals becomes one row
        ▼
API      → the endpoints you call
        ▼
chatbot  → answers questions by writing SQL over the same catalogue
```

**We no longer crawl the portals.** The R&D scraper project collects Nawy and
Property Finder into its own database, and we read those tables. This matters to
you in one way: **the data changes in batches, not continuously.** The scraper is
refreshed every few weeks, so a figure can legitimately be identical for days.
Read `meta.captured_at`; never imply a freshness the data does not have.

**Deduplication is the product.** Both portals list roughly the same fifth of the
market. Every endpoint counts each real project once by default. Two portals
listing "SODIC" and "Sodic" is one developer here, and "New Cairo" and "New Cairo
City" is one zone.

---

## 2. Before the first request

**Get your own key.** Each caller gets a named key so yours can be rotated
without touching anyone else's. Send it as `X-API-Key` on every endpoint except
`/health` and `/health/ready`.

**The key never reaches the browser.** It has no per-user scoping and no expiry,
so anything shipped to the browser is readable by anyone who opens devtools:

```
Browser (user session) → your CRM backend (holds the key) → this API
```

In Next.js that is a route handler with an env var *without* the
`NEXT_PUBLIC_` prefix. The proxy snippet is in `FRONTEND_INTEGRATION.md` §2.

**Generate your client from `<base>/openapi.json`.** It is authoritative and
always current. Deprecated endpoints come through flagged.

**Look at a real response before writing a component.** The console at
`<base>/console` takes a key once and calls any endpoint, including a live chat
conversation. Swagger is at `<base>/docs`.

---

## 3. Every response carries a `meta` envelope

This is the part that stops a chart from lying. Real response, trimmed:

```json
{
  "meta": {
    "universe": "projects listed on Nawy or Property Finder",
    "dedup": true,
    "scoped_projects": 2666,
    "included": 1573,
    "excluded": 1093,
    "coverage_pct": 59.0,
    "exclusion_reasons": { "no published price": 1093 },
    "captured_at": "2026-09-09T14:55:37Z",
    "data_age_days": 1,
    "freshness": "fresh",
    "formula_version": "zones-v1",
    "deprecated_fields": { "median_price": "median_entry_price" }
  },
  "results": [ ... ]
}
```

**Render `coverage_pct` and `freshness` once, in the chart wrapper**, not per
chart. Then nobody can ship a chart that omits them.

- `coverage_pct` below 100 is normal and differs per endpoint.
  `exclusion_reasons` says why the rest dropped out.
- `freshness` is `fresh` (≤7 days), `aging` (≤21), `stale`, or `unknown`.
  `unknown` means nothing has ever been collected — a different problem from old
  data, and it must not render as "stale".
- `formula_version` changes when the arithmetic changes. If a number moved and
  this string moved too, the calculation changed, not the market.

**Build tooltips from `GET /insights/glossary`**, not from this document. It
returns each metric's definition, exclusions and caveats from the same registry
the endpoints read, so a caption cannot be right in one place and stale in
another.

---

## 4. The dashboard, screen by screen

### 4.1 Market overview

Five parallel calls, all cacheable ~5 minutes.

| Widget | Call | Shape |
|---|---|---|
| Top developers | `/insights/listing-share?limit=10` | Horizontal bar |
| Zone activity | `/insights/zones?limit=15` | Table or map |
| Price spread | `/insights/price-distribution` | Histogram, 5 fixed brackets, always in order |
| Supply pipeline | `/insights/delivery-pipeline` | Column chart by delivery year |
| Property mix | `/insights/property-mix` | Donut or stacked bar |

Each `results` array maps straight onto a chart series.

A real `/insights/zones` row, so you can see what you are binding to:

```json
{
  "zone": "New Cairo",
  "city": null,
  "projects": 523,
  "developers": 202,
  "launches": 11,
  "lowest_entry_price": 1826365.0,
  "median_entry_price": 10284000.0,
  "highest_entry_price": 356660000.0,
  "hhi": 0.013,
  "concentration": "fragmented",
  "median_price_per_sqm": 118893.0,
  "units_measured": 1652
}
```

`hhi` and `concentration` are the pair worth surfacing: 202 developers in a zone
says nothing about whether one of them owns it. `concentration` is
`fragmented | moderate | concentrated` on the competition authorities' published
thresholds, not bands we invented.

`median_price_per_sqm` is `null` for a Property-Finder-only zone — only Nawy
publishes unit areas. `units_measured` is the sample behind it; `0` means no
source measured any. Never show the median without it.

### 4.2 Opportunity screen

| Widget | Call |
|---|---|
| Zones worth a look | `/insights/whitespace?min_projects=5&limit=10` |
| Similar zones | `/insights/comparable-zones?zone=New+Cairo` |
| Product gaps | `/insights/product-gaps?zone=New+Cairo` |

Three things this screen must not overclaim:

- **`opportunity_score` is a heuristic** — 60% low competition, 40% price level,
  movable with `competition_weight`. It contains no demand signal, because
  absorption velocity needs snapshot history still being accumulated. Ship it as
  "zones worth a look", never as a ranking of where to invest. The response
  carries a `note` saying so — show it.
- **Sort or badge on `rank_stability`.** 4/4 means the zone holds its place
  under every weighting tried; 0–1 means its position depends on a number we
  chose. That distinction is the difference between a finding and noise.
- **`product-gaps` is an absence claim.** A combination missing from a zone that
  the market proves elsewhere. `status` says how strongly. It is a prompt for a
  conversation, not a recommendation.

### 4.3 Financing benchmark

```
GET /insights/payment-terms?min_projects=3
```

**Render the two `terms_completeness` groups as separate sections.** Only Nawy
publishes installment years, so a Property-Finder-only developer will have
`avg_installment_years: null` — missing data, not a zero-year plan. The API
orders easiest-first *within* each group and never across them, because a
developer publishing only a down payment would otherwise outrank one publishing
a whole plan. `segments` counts each group; `?completeness=` fetches one alone.

Always show `projects` beside an average — it is the sample size.

### 4.4 Change feed

```
GET /launches?since=7d&min_change_pct=5&limit=50
```

**Read `snapshot_runs_in_window` before rendering an empty state.** Price
movement is only detectable across two or more collection runs. If that number
is `0` or `1`, an empty feed means *not enough history yet* — say that, not "no
activity", which is a much more alarming claim to put in front of a client.

Group by `kind`: "New this week" and "Price changes" read far better as two
lists than one interleaved stream. Narrow on `kind` before reading the price
fields — `min_price` is populated for `new`, and `from_price`/`to_price`/
`change_pct` for `price_change`.

### 4.5 Search and detail

`/projects` for the list, `/projects/{id}` for the drill-down. Debounce `q` by
~300 ms; it is a substring match on the name.

- **`requested_id`** is non-null when the id you asked for was a duplicate that
  resolved to a canonical project. A link built from either portal's id lands
  somewhere useful instead of 404ing. Consider a quiet "showing the merged
  record" note.
- **`units_available_from: []`** means no source publishes unit-level data for
  that project — not that it has no units. Hide the panel; never render
  "0 units".
- **`bedrooms` counts from zero.** The key `"0"` is a studio. A truthiness check
  silently drops every studio from the mix chart.
- **`price_history`** is oldest-first and ready to plot. It will often have one
  point; one point is not a trend line — render a value, not a chart.

### 4.6 Internal health panel

`/monitoring/quality` reports duplicate rate, per-source coverage and field
completeness. Useful for an internal tab. **Do not show it to a client** — it
reports our own gaps.

---

## 5. The chatbot

```http
POST /chat
X-API-Key: <key>
Content-Type: application/json

{"message": "which developers launched in New Cairo this year?"}
```

```json
{"reply": "…", "conversation_id": "3f2a…"}
```

### How it works, and why that shapes your UI

The assistant is given the catalogue's schema and writes a **read-only SQL
query** to answer each question, then reads the result and replies in prose. It
is not a retrieval bot over documents and it does not guess from memory: every
figure in a reply came from a query it just ran.

Consequences you have to design around:

- **It is slow — several seconds per turn**, because it inspects the schema,
  writes SQL, runs it and reads the result before answering. Show a typing
  indicator and set a client timeout of **at least 60 seconds**.
- **There is no streaming.** The reply arrives whole.
- **Echo `conversation_id` back on every follow-up**, or each turn starts a
  fresh conversation with no memory. Omit it on the first message. It must be a
  UUID this endpoint returned — anything else is a `422`. Store it per chat
  session on your side.

### What it is good at, and what it is not

It answers questions about the catalogue: counts, rankings, comparisons,
filters, price aggregates. It applies deduplication automatically — the same
`canonical_id` rule the endpoints use — so its numbers reconcile with your
charts.

It cannot answer what the catalogue does not hold: sales, absorption, anything
about a portal we do not collect, or anything outside Egyptian primary and
off-plan stock.

**Treat replies as a research aid, not a figure to forward to a client
unchecked.** The SQL runs as a read-only role so no message can modify data, but
a question can still be misread.

### Failure modes, each handled differently

| Status | Means | UI |
|---|---|---|
| `504` | It looped without converging | Suggest a narrower question. The same question retried verbatim usually fails again. |
| `502` | It crashed | Retrying is reasonable. |
| `503` | The agent did not load at all | Disable the chat entry point. **The rest of the API is fine.** |

A `503` on `/chat` does not mean the API is down. The chat agent is deliberately
isolated: if it fails to start, every other endpoint keeps serving. Degrade the
chat panel on its own rather than blocking the dashboard.

---

## 6. Rules that stop wrong numbers

**Null means unknown, never zero.** A project with `min_price: null` has no
published price; it is not free. Coercing to `0` sorts it to the top of a
cheapest-first list and reads as a real number. Render "—" or "Price on
request".

**Leave `dedup` alone.** It defaults to `true` and counts each real project
once. `dedup=false` double-counts and will not reconcile against any other
screen — use it only for a deliberate per-source comparison.

**Counts can go down, and that is correct.** When a portal stops listing a
project, its row is retired and every endpoint excludes it from that moment. A
zone's project count can drop between two reads with nothing broken. Nothing is
hard-deleted, so a project that returns comes back with its history.

**Money is EGP, and a price is a floor.** `min_price` is the cheapest unit
currently listed — not an average, not a fixed price. Label it "from EGP X".
Read the `currency` field rather than assuming.

**Unknown query parameters are a `400`, not a shrug.** An endpoint that does not
declare a parameter refuses the request and names what it does support:

```json
{ "error": "unsupported_parameter",
  "detail": "not_a_parameter is not supported on /insights/zones",
  "supported": ["dedup", "limit", "source", "zone"] }
```

**Renamed fields ship in pairs.** `market_share_pct` → `listing_share_pct`,
`median_price` → `median_entry_price`, and others. Old and new are served
together with identical values, and `meta.deprecated_fields` carries the mapping
so a client can find it in the payload. Migrate field by field; nothing breaks
today.

---

## 7. Errors

Every failure returns `{"detail": "…"}`, written for a developer. Log it, do not
render it.

| Status | Means | UI |
|---|---|---|
| `400` | Parameter the endpoint does not support | Fix the request; the body names what is supported |
| `401` | Missing or wrong key | Not a user error — alert your team, the deployment is misconfigured |
| `404` | No project with that id | "Project not found." |
| `422` | Invalid parameter — bad `since`, malformed id, `min_price` above `max_price` | Form validation |
| `500` | Our bug | Retry once, then a generic failure. Tell us. |
| `502` / `503` / `504` | `/chat` only | See §5 |

---

## 8. Health and deploys

Two unauthenticated endpoints, answering different questions:

- **`GET /health`** — the process is up. Does no I/O. This is what the container
  healthcheck polls; a failure restarts the container.
- **`GET /health/ready`** — whether this instance can actually serve. Gate a
  deploy or a load balancer on this one.

```json
{
  "status": "ready",
  "checks": {
    "database": { "reachable": true, "projects": 3189, "ok": true },
    "scraper_db": { "reachable": true, "last_updated": "2026-09-06T14:55:37Z" }
  }
}
```

An **empty catalogue is not ready** — the insights endpoints answer zeroes
rather than errors when the tables are empty, which reads as "the market is
empty" to whoever is looking at your dashboard. `scraper_db` is reported but
never fatal: it matters at collection time, hours later, and failing readiness
on it would take a working API offline over something that stops nothing it is
currently doing.

---

## 9. Known limits — read before demoing

- **Two sources.** Nawy and Property Finder. Bayut and Aqarmap are not
  connected. "The market" means those two.
- **Primary and off-plan only.** Resale is deliberately excluded, so unit counts
  are lower than a public portal's and not comparable to one.
- **Unit-level data is Nawy-only.** Property Finder's listing publishes no
  per-unit data at all.
- **Roughly a third of Nawy projects arrive with identity only** — a name and a
  developer, no price, no delivery date, no payment terms — because that portion
  of the upstream payload carries the compound record rather than a listing
  inside it. That is missing data, not a free project.
- **Amenities come from Property Finder.** An empty array means no source
  published facilities, not that a project has none.
- **Collection is batched.** Nawy 02:00, Property Finder 03:00, dedup 05:00
  Africa/Cairo — but reading from a scraper database that itself refreshes every
  few weeks. `meta.captured_at` is the only authority on freshness.
- **No per-user auth and no rate limiting.** One shared key, unthrottled. Cache
  on your side; do not fan out a request per table row.

---

## 10. Questions

`<base>/docs` answers shape questions faster than we can. For anything about
*what a number means* — dedup, price semantics, coverage, the opportunity score
— ask us. Those are judgement calls baked into the queries, not documented in
the schema.
