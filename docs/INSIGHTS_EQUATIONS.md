# Insights API — the equations

Seven aggregate views over the competitor catalogue. Each one answers a single
question, and each answer is a calculation. This documents what those
calculations are, and where each one stops being trustworthy.

| | |
|---|---|
| **Base path** | `/insights` |
| **Auth** | `X-API-Key` on every route |
| **Currency** | EGP |
| **Sources** | Nawy, Property Finder |

Definitions are served live at **`GET /insights/glossary`**, generated from
`src/api/registry.py` — the same rows the response envelope reads its versions
and deprecations from. Prefer it over this document where they disagree.

Source of truth: `src/api/calculations.py` (shares, price bands, rounding),
`src/api/whitespace.py` (scoring), `src/api/coverage.py` (the envelope) and
`src/api/queries.py` (scoping). Each formula is pinned by a digest in
`tests/test_api/test_golden_calculations.py`, so changing one fails a test by
name and forces a decision about `formula_version`.

---

## Every response states its own scope

Since 2026-08-18 each `/insights/*` response carries a `meta` envelope, so the
denominator no longer has to be looked up in this document:

```
coverage_pct = 100 × included ÷ scoped_projects
excluded     = scoped_projects − included        with a reason per endpoint

data_age_days = whole days since the latest snapshot   (null if never collected)
freshness     = fresh  if age ≤ 7
                aging  if age ≤ 21
                stale  otherwise
                unknown if nothing has ever been collected
```

`included` is what that endpoint actually counted; each section below names its
own exclusion. `formula_version` changes when the arithmetic here changes, so a
moved number can be told apart from a moved market.

Note `coverage_pct` counts **projects** everywhere, including on
`/property-mix`, whose result rows count (project, type) pairs and therefore sum
to more than `included`. Mixing the two units would report coverage above 100%.

---

## Every endpoint starts from the same set

Before any endpoint does its own arithmetic, it narrows the catalogue to a
working set. Three filters, applied identically everywhere, so two endpoints
cannot quietly disagree about what "the market" means.

```
S = { p ∈ Projects :  p.canonical_id = NULL
                    ∧ p.source = s
                    ∧ canonical(p.area) = z }
```

The `source` and `zone` terms drop out when the caller omits them.

`canonical_id = NULL` is the deduplication: a project both sources list has one
canonical row and one duplicate pointing at it, and only the canonical row
survives. Pass `dedup=false` to remove that term and get raw per-source rows.

**All seven accept `zone`.** Until 2026-08-19 six of them declared no zone
parameter and silently returned national figures; sending one now filters, and
the sum of per-zone results reconciles with the unscoped total.

Zones resolve through the canonical area, so Nawy's "New Cairo" and Property
Finder's "New Cairo City" are one place. A filter accepts either spelling.

---

## `GET /insights/listing-share`

*Served at `/insights/market-share` too, until that name is retired.*

**Answers:** which developers dominate, measured by how many projects they hold.

```
listing_share_d = 100 × | { p ∈ S : p.developer = d } | ÷ | S |
```

Rounded to two decimals. The denominator is the *scoped* total, so filtering by
zone gives share within that zone — not a national figure shown next to a zone
name.

Developers are deduplicated across sources first, and projects repointed to the
canonical developer, so a company listed under two spellings counts once with
its projects pooled.

| Parameter | Default | Effect |
|---|---|---|
| `source` | — | Restrict to one source |
| `zone` | — | Restrict to one zone |
| `dedup` | `true` | Count unique projects, not per-source rows |
| `limit` | `15` | Top N developers, 1–100 |

```json
{ "total_projects": 2666, "developer_count": 652,
  "results": [ { "developer": "Palm Hills Developments",
                 "projects": 83, "listing_share_pct": 3.29 } ] }
```

> **What it can't tell you.** Share by project count, not by value. A developer
> with 80 small compounds outranks one with 5 megaprojects. There is no
> weighting by units, floor area or revenue — this measures *presence*, not
> market size.

---

## `GET /insights/zones`

**Answers:** what each zone looks like — how busy, how contested, how expensive.

```
projects_z   = | S_z |
developers_z = | distinct p.developer |
launches_z   = | { p ∈ S_z : p.is_launch } |     see the note below
median_entry_price_z = P50( p.min_price )   (with lowest_ and highest_ from the same column)

hhi_z                = Σ_d ( projects_d,z ÷ projects_z )²
concentration        = fragmented   if hhi < 0.15
                       moderate     if hhi < 0.25
                       concentrated otherwise

median_price_per_sqm_z = P50( unit.price ÷ unit.area_sqm )   over units with both
```

**Competition is reported twice, because the intuitive measure is wrong.**
`developers` counts companies; `hhi` — the Herfindahl-Hirschman index — measures
how concentrated the zone is among them. Somabay has **4 developers and an HHI
of 0.762**; South New Cairo has **1 developer and an HHI of 1.0**, a monopoly.
A count alone reports both as uncrowded. The bands are the competition
authorities' published thresholds rather than ones invented from this dataset.

**`median_price_per_sqm` is the only price comparable across unit sizes**, and
is reported alongside the absolute prices, never instead of them. A median
rather than a range: roughly 1% of unit areas are wrong enough to put the
extremes at 1 and 1,500,000 EGP/sqm, which a min/max would publish as fact.
`units_measured` is the sample. Only Nawy publishes unit areas, so a
Property-Finder-only zone reports `null` and `0` — missing data, not a zone
without prices.

Grouped by canonical zone name, ordered by project count descending. Prices
round to whole EGP.

The four columns map onto four different questions: **activity** (projects),
**competition** (distinct developers), **momentum** (launches), and **price
band** (min–median–max).

**`launches` fell sharply on 2026-08-25** and the old figure was wrong.
`is_launch` had mapped every under-construction Property Finder project to a
launch — 934 of its 1,354 — so the column counted open inventory. It now means
Nawy's curated new-launches page, or Property Finder construction not yet
started. New Cairo went 102 → 11. Property Finder publishes no launch signal at
all, so "not yet built" is the closest proxy available.

| Parameter | Default | Effect |
|---|---|---|
| `source` | — | Restrict to one source |
| `zone` | — | Restrict to one zone |
| `dedup` | `true` | Count unique projects |
| `limit` | `20` | Busiest N zones, 1–100 |

```json
{ "zone": "New Cairo", "city": null, "projects": 523,
  "developers": 202, "launches": 102,
  "lowest_entry_price": 1826365, "median_entry_price": 10284000,
  "highest_entry_price": 356660000 }
```

> **What it can't tell you.** The median is over project *starting* prices, not
> over units. Each project contributes one number — its cheapest listed unit —
> so the median describes entry points, not what a typical home in that zone
> costs.
>
> `city` is frequently `null`: the canonical row's value wins even when empty,
> deliberately. Falling back to a duplicate's city would split the zone back
> into two rows, which is the bug this replaced.

---

## `GET /insights/price-distribution`

**Answers:** how the market splits across five fixed price bands.

```
bracket(p) = under 5M | 5M–10M | 10M–20M | 20M–50M | 50M+

pct_b = 100 × n_b ÷ Σ_b n_b            where p.min_price is not null
```

Boundaries are fixed thresholds on `min_price`, evaluated in ascending order.
All five brackets are always returned in the same order, including empty ones —
so a histogram never reorders or loses a bar between calls.

| Parameter | Default | Effect |
|---|---|---|
| `source` | — | Restrict to one source |
| `zone` | — | Restrict to one zone |
| `dedup` | `true` | Count unique projects |

> **What it can't tell you.** Priced projects only — roughly 59% of the
> catalogue. Projects with no published price are excluded entirely, so
> `projects_with_price` (formerly `total_projects`) is far below the real count
> and every `pct` is a share of that subset. Label the chart accordingly, or it reads as the whole market.

---

## `GET /insights/property-mix`

**Answers:** what is actually being built — apartments, villas, chalets,
townhouses.

```
n_t = | { (p, t) : p ∈ S, t ∈ p.property_types } |

Σ_t n_t ≥ | S |        a project offering several types is counted in each
```

The array column is unnested into one row per (project, type) pair, then
grouped. Empty type labels are dropped rather than bucketed as "unknown".

| Parameter | Default | Effect |
|---|---|---|
| `source` | — | Restrict to one source |
| `zone` | — | Restrict to one zone |
| `dedup` | `true` | Count unique projects |

> **What it can't tell you.** The counts do not partition the catalogue — they
> sum to more than the number of projects. Correct as a bar chart. Wrong as a
> pie chart, where the slices imply shares of a whole that does not exist.

---

## `GET /insights/delivery-pipeline`

**Answers:** when supply lands — projects counted by delivery year.

```
year(p) = substr( p.delivery_date, 1, 4 )     kept only when it matches ^[0-9]{4}

n_y = | { p ∈ S : year(p) = y } |             ordered ascending by year
```

Both the `substr` and the regex are **no-ops today**: a CHECK constraint
(`ck_projects_delivery_date_is_year`, migration `d6e7f8a9b0c1`) already forces
`delivery_date` to be exactly four digits or NULL, so nothing reaches this
endpoint in another shape. The code predates the constraint and is now
belt-and-braces.

| Parameter | Default | Effect |
|---|---|---|
| `source` | — | Restrict to one source |
| `zone` | — | Restrict to one zone |
| `dedup` | `true` | Count unique projects |

> **What it can't tell you.** About a third of projects publish no delivery
> date at all, and those are excluded. This is the shape of the pipeline, not a
> census of it. (The exclusion is entirely NULLs — malformed dates cannot exist,
> per the constraint above.)
>
> Years come back as strings, and the range can have gaps. Don't assume a
> contiguous axis — fill missing years client-side if the chart needs them.

---

## `GET /insights/whitespace`

**Answers:** zones where prices hold up and few developers are competing.

The only endpoint that scores rather than counts. Everything else here reports a
fact; this one takes a position, and the weighting below is a judgement call
rather than a measurement.

```
norm(x) = (x − x_min) ÷ (x_max − x_min)       or 0.5 when the range is flat

crowd_z = norm( developers_z )
value_z = norm( median_entry_price_z )

score_z = w × (1 − crowd_z) + (1 − w) × value_z        w = competition_weight, default 0.6

competition = low     if developers ≤ 8
              medium  if developers ≤ 16
              high    otherwise

rank_stability_z = | { w ∈ {0.4, 0.5, 0.6, 0.7} : z ∈ top 5 under w } |
```

**Competition bands are absolute developer counts**, not a share of the observed
range. They were relative until 2026-08-24, and the distribution is skewed by one
outlier — New Cairo at 202 developers against a median of 10 — which pushed 41 of
46 zones into "low", including zones with 47 competitors. The thresholds are the
terciles of the full zone distribution, fixed so a label means the same thing in
every response. Bands are now 20 low / 10 medium / 16 high.

**`rank_stability` reports how much a zone's position owes to the weighting.**
The ranking is recomputed at four weightings and the field counts how many keep
the zone in the top five. `4` means no reasonable weighting dislodges it — a
finding. `0` or `1` means its position is an artefact of the number someone
picked. On current data all four weightings agree on the same top five, so the
headline ranking is robust; note that `0` does not distinguish "sixth" from
"fortieth".

Competition is weighted 60% against price level's 40% by default, because
whitespace is chiefly about open lanes and only secondarily about value. Pass
`competition_weight` to move it. Zones with fewer than
`min_projects` projects are excluded before any of this, so a zone with two
listings cannot top the ranking on noise.

| Parameter | Default | Effect |
|---|---|---|
| `source` | — | Restrict to one source |
| `zone` | — | Restrict to one zone |
| `min_projects` | `5` | Drop thinly-covered zones |
| `competition_weight` | `0.6` | Weight on low competition; the rest goes to price |
| `dedup` | `true` | Count unique projects |
| `limit` | `15` | Top N by score, 1–100 |

```json
{ "zone": "Ras El Hekma", "projects": 180, "developers": 41,
  "median_entry_price": 12400000, "competition": "low",
  "opportunity_score": 0.72, "rank_stability": 4 }
```

> **What it can't tell you.** The *label* is now absolute and stable — `limit`,
> `min_projects` and `source` cannot move it. The *score* is still relative to
> the zones passing the threshold, so it remains a within-response ranking
> rather than a rating; `rank_stability` is what says whether a position is
> worth acting on.
>
> There is no demand signal in it. The score cannot distinguish "nobody has
> built here yet" from "nobody builds here because nobody wants to". Real
> whitespace needs absorption velocity, which needs snapshot history still being
> accumulated. Show `developers` and `projects` next to the label: those are
> absolute facts, and the label is not.

---

## `GET /insights/product-gaps`

**Answers:** what this zone does not offer that the market elsewhere does.

```
cells        = { (zone, type, band) : p ∈ S, type ∈ p.property_types, p.min_price ≠ null }
established  = { (type, band) : | zones offering it | ≥ min_zones }

status(type, band) = gap      if this zone has none
                     present  otherwise
```

"Few developers here" is far less actionable than "nobody here sells a 10–20M
townhouse, and eleven other zones do". Reported at the product level: property
type against price band.

**An empty cell alone means nothing.** 84% of the zone × type × band grid is
empty because most products only suit some places, so only combinations the
market has proven — offered in `min_zones` zones or more — are compared. Gaps are
returned first, most widely proven first; present combinations follow as context.

| Parameter | Default | Effect |
|---|---|---|
| `zone` | **required** | The zone to examine |
| `source` | — | Restrict to one source |
| `min_zones` | `5` | Zones a combination must appear in to count as established |
| `dedup` | `true` | Count unique projects |
| `limit` | `40` | Rows returned, 1–200 |

```json
{ "zone": "Ras El Hekma", "projects_in_zone": 180,
  "established_combinations": 48, "gaps": 19,
  "results": [ { "property_type": "villa", "price_band": "under 5M",
                 "projects_here": 0, "zones_offering": 15,
                 "projects_market": 40, "status": "gap" } ] }
```

> **What it can't tell you.** A gap says a product is *unserved* here, not that
> it would *sell*. New Cairo has no chalets — an inland zone missing a coastal
> product, which is a mismatch, not an opportunity. Ras El Hekma having no
> villa, townhouse or studio under 5M is a genuine observation about a zone with
> no entry-level product at all. Telling the two apart is judgement; the demand
> signal that would decide it needs absorption data, which needs snapshot
> history.
>
> Priced projects only, since a project with no price has no band — coverage is
> in the envelope.

---

## `GET /insights/comparable-zones`

**Answers:** what is like this zone — and, with `cheaper_only`, what is like it
but cheaper.

```
product_mix   = cosine( mix_a, mix_b )                     shares per property type
price         = 1 − (ratio − 1) ÷ (3 − 1),  ratio = max ÷ min,  0 beyond 3×
concentration = 1 − | hhi_a − hhi_b |
delivery      = 1 − | year_a − year_b | ÷ 4,               0 beyond 4 years

similarity    = Σ w·score ÷ Σ w   over the dimensions BOTH zones support
                w = mix 0.35, price 0.30, concentration 0.20, delivery 0.15
```

A cluster label would say two zones are alike without saying how alike, in what
respect, or which is cheaper. Every row therefore carries its per-dimension
`scores` and a `price_ratio`, so the weighting can be argued with rather than
trusted.

**Price is compared as a ratio, not a difference.** 5M against 10M is the same
gulf as 50M against 100M; a difference would call the first pair close and the
second distant.

**An incomparable dimension is dropped, not scored zero.** A zone whose delivery
dates are unpublished is not maximally dissimilar on delivery — it is not
comparable there, and the remaining weights are renormalised.

| Parameter | Default | Effect |
|---|---|---|
| `zone` | **required** | The reference zone |
| `source` | — | Restrict to one source |
| `min_projects` | `5` | Ignore zones too thin to characterise |
| `cheaper_only` | `false` | Keep only zones with a lower median entry price |
| `dedup` | `true` | Count unique projects |
| `limit` | `10` | Rows returned, 1–50 |

On current data, New Cairo's closest comparators are El Sheikh Zayed (0.94, 0.86×)
and 6th of October City (0.91, 0.66×).

> **What it can't tell you.** Similarity is resemblance, not substitutability:
> two zones can look alike on these four dimensions and serve entirely different
> buyers. Nothing here measures demand, absorption, or who is actually buying.
> An unknown zone is a 404 rather than an empty list, since a typo should not
> read as "nothing is like it".

---

## `GET /insights/payment-terms`

**Answers:** how aggressively each developer is financing — the benchmark a
sales team argues against.

```
dp(p) = COALESCE( raw.developerPlan.downPaymentPercentage,
                  raw.downPaymentPercentage )

avg_dp_d   = mean( dp(p) )    over p with dp ≠ null, having count ≥ min_projects
market_avg = mean( dp(p) )    across the whole scoped set, for comparison

terms_completeness_d = down_payment_and_installments  if any p has years
                       down_payment_only              otherwise
```

The two `COALESCE` branches exist because the sources disagree on shape: Nawy
nests the figure under `developerPlan`, Property Finder puts it at the top
level. Results are ordered **easiest first** — lowest down payment at the top.

| Parameter | Default | Effect |
|---|---|---|
| `source` | — | Restrict to one source |
| `zone` | — | Restrict to one zone |
| `min_projects` | `3` | Drop developers with too few priced projects |
| `completeness` | — | Restrict to one terms group; omit for both |
| `dedup` | `true` | Count unique projects |
| `limit` | `20` | First N developers, 1–100 |

**Results are grouped by `terms_completeness` and ordered easiest-first within
each group — never across them.** Property Finder publishes installment years
for *zero* projects, so 303 of 453 developers can never reach
`down_payment_and_installments`. Ranking them together compares a fragment to a
whole plan and calls the fragment better: Tharaa at 1.7% down payment topped
the old list ahead of Centrada's 1.9% with a full 8.2-year plan, while
publishing no installment terms at all.

`segments` counts each group before `limit` truncates, and `completeness`
requests one group on its own — necessary because the groups are unbalanced
(107 full-terms developers against a limit of 100).

> **What it can't tell you.** `avg_installment_years: null` is missing data,
> not a zero-year plan. Rendering it as 0 turns absent information into a claim.
>
> Only projects that publish terms are counted, so a developer's `projects` here
> is lower than the same developer's count in `/listing-share`. The two numbers
> are both right and will not reconcile.

---

## The thing to watch across all seven

Three of these endpoints quietly narrow their denominator:
**price-distribution** to projects with a price, **delivery-pipeline** to those
with a parseable date, **payment-terms** to those publishing terms. Each is
correct on its own. Placed side by side on one dashboard, they imply a
consistency that isn't there — three charts about "the market" describing three
different subsets of it.

`GET /monitoring/quality` reports the live coverage per field. Surfacing it
somewhere is the cheapest way to stop a 59% subset being read as the whole
picture.

And every figure here moves only when collection runs. Nothing schedules that
yet, so the numbers are as fresh as the last manual run — not as fresh as the
page they appear on.

---

Related: [`DASHBOARD_API.md`](DASHBOARD_API.md) for the endpoint-by-endpoint
reference, [`FRONTEND_INTEGRATION.md`](FRONTEND_INTEGRATION.md) for auth, types
and per-screen recipes.
