# Are unpriced projects different? — price coverage bias

**Question.** `/insights/price-distribution` counts only projects with a
published price: 1,574 of 2,666, or 59%. If those 1,574 differ systematically
from the 1,092 excluded, the published distribution is not a sample of the
market — it is a sample of *whatever gets priced*.

**Answer.** They differ, and the direction is knowable. The published
distribution **leans cheap by roughly 2–3 percentage points** in the bottom band.
That is small enough to keep publishing and large enough to state.

Method: compare priced against unpriced projects on source, launch status, zone
and property type, over the deduplicated catalogue as of 2026-08-26.

---

## 1. Source is the dominant driver

| Source | Priced | Unpriced | % priced |
|---|---:|---:|---:|
| Nawy | 821 | 1,011 | **44.8%** |
| Property Finder | 753 | 81 | **90.3%** |

A 45-point gap. "Unpriced" overwhelmingly means "a Nawy listing", not a property
of the project itself. Nawy lists many compounds with no starting price;
Property Finder almost always publishes one.

This alone would be harmless if the two sources described the same market. They
do not.

## 2. The two sources carry different price profiles

| Source | Median entry | p25 | p75 |
|---|---:|---:|---:|
| Nawy | 10,700,000 | 6,660,000 | 18,978,000 |
| Property Finder | 7,000,000 | 4,318,832 | 12,136,000 |

Property Finder's priced listings are **~35% cheaper at the median**. Its share
of each band differs accordingly:

| Band | Property Finder | Nawy |
|---|---:|---:|
| under 5M | 30.4% | 14.5% |
| 5M–10M | 37.7% | 31.8% |
| 10M–20M | 20.7% | 30.3% |
| 20M–50M | 9.6% | 19.5% |
| 50M+ | 1.6% | 3.9% |

## 3. Which means the published chart is over-weighted toward one source

Property Finder is **47.8% of priced rows but only 31.3% of the catalogue** —
over-represented by about half again, because it prices nearly everything it
lists.

Reweighting each source by its share of *all* projects rather than of priced
ones:

| Band | Published | Reweighted | Difference |
|---|---:|---:|---:|
| under 5M | 22.1% | 19.5% | **+2.6** |
| 5M–10M | 34.6% | 33.6% | +1.0 |
| 10M–20M | 25.7% | 27.3% | −1.6 |
| 20M–50M | 14.8% | 16.4% | −1.6 |
| 50M+ | 2.8% | 3.2% | −0.4 |

**Direction of the skew: the published distribution over-states cheap projects
and under-states the 10–50M range**, by a couple of points in each band.

This is not a correction we should apply. Reweighting assumes the unpriced Nawy
projects follow the priced Nawy ones, which is itself unverified — Nawy may
withhold prices precisely on its more expensive or not-yet-launched stock. The
honest move is to publish the observed figure and state the direction of the
lean, which is what the caption now does.

## 4. Launches are better covered

| | Priced | Unpriced | % priced |
|---|---:|---:|---:|
| Launch | 53 | 14 | **79.1%** |
| Not a launch | 1,521 | 1,078 | 58.5% |

Expected: a project being actively marketed publishes a price. Worth knowing
before reading anything that filters on `is_launch`.

## 5. Zone coverage varies far more than anything else

| Zone | Projects | % priced |
|---|---:|---:|
| El Gouna | 42 | **19.0%** |
| Sidi Abdel Rahman | 68 | 32.4% |
| New Capital City | 320 | 51.6% |
| New Cairo | 523 | 55.8% |
| Ain Sokhna | 125 | 60.8% |
| El Sheikh Zayed | 266 | 69.9% |
| Ras El Hekma | 180 | **72.2%** |

A 53-point range — **the largest effect in this analysis**. A price chart
filtered to El Gouna describes 8 of its 42 projects. The `meta.coverage_pct` in
every response already carries this per request; this is the reason it matters
more than it first appears.

## 6. Property type barely matters

Between 64.8% (twin house) and 79.1% (studio) across types with 100+ projects.
Narrow enough to ignore.

---

## What follows from this

1. **Keep publishing the observed distribution.** The skew is 2–3 points, and
   correcting it would require assuming the unpriced projects resemble the
   priced ones from the same source — unverified, and plausibly false.
2. **The caption states the direction**, and the metric registry carries it as a
   known exclusion so it reaches tooltips.
3. **Coverage matters most per zone, not overall.** `meta.coverage_pct` is
   already in every response; a zone-filtered price chart below roughly 40%
   coverage should carry a visible warning rather than a footnote.
4. **Re-run this** after the next few collection runs, and especially if a third
   source is added — the whole effect is driven by sources differing in how much
   they publish, so a new source changes it.
