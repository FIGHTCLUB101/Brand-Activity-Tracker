# Shelf Monitor V2 — Design

Date: 2026-07-02
Status: Workstream A approved for detailed design; B/C/D captured as roadmap context

## Context

The original shelf monitor (all 11 code-level bugs fixed, merged to `master`) watches
one thing: GOAT Life's own brand-name search ("Goat Life") on Blinkit, across ~500
localities, weekly. A brainstorming session covering 9 idea-level problems — some
from the original product pitch, some surfaced while stress-testing the current
tool and researching GOAT Life's actual business (the drop model, the "Where to
Win" locality-intelligence dataset, the competitive landscape) — produced a
roadmap of 4 independent-but-ordered workstreams. This spec captures that full
roadmap for context, then specifies Workstream A in enough detail to plan and
build.

## The Full Roadmap (context for future specs)

| # | Workstream | Depends on | Status |
|---|---|---|---|
| A | Scraper data expansion — category search tracking; AD-badge/sponsored detection deferred pending a live-site feasibility check | none | **This spec** |
| B | Smarter detection — manual drop calendar (Shopify-inference as a later upgrade once GOAT Life can grant API access), dual (₹ + %) price threshold, locality-value weighting via the ICP dataset, and a small standalone fix for a real bug found during design review (see "Extracted fix" below) | A (locality data already available; category data not required) | Not yet specced |
| C | Dashboard/email redesign — narrative summary, competitor context on the trend chart, historical context per alert | B (needs richer detection signals to have something to narrate) | Not yet specced |
| D | Reliability/retention — reminder mechanism for skipped weeks, 6-month `shelf_history` archiving, **and a scraper-failure sanity check** (if a run reports an implausibly large fraction of tracked products vanishing simultaneously, flag it as a probable scraper/selector failure instead of sending a normal severity alert) | none — independent, can happen anytime | Not yet specced |

**Extracted fix (not part of any workstream, small, do first or alongside B):**
`build_shelf_snapshot()` currently only processes rows with a valid numeric `Rank`.
The scraper already correctly distinguishes a non-serviceable locality
(`Product Name = "Not Serviceable"`, `Serviceable = "No"`) from a serviceable
locality where GOAT simply isn't listed (`Product Name = "Not Available"`,
`Serviceable = "Yes"`) — but both have `Rank = "N/A"`, so `build_shelf_snapshot`
silently drops both before the monitor ever uses the distinction. This is a
real, contained bug in the current tool, not a new feature; not detailed further
in this spec.

## Workstream A — Detailed Design

### A.1 — Category search term tracking

**Goal:** Answer "does GOAT Life get discovered by someone who doesn't know the
brand yet," not just "can people who already know the name find it."

**Scope:** One category search term to start: **"high protein oats"** — chosen
because it's the term GOAT Life's real named competitors (Yogabar, Pintola,
Alpino, MiHeSo, per the GOAT Life knowledge base) compete on directly, and it
keeps the scrape-time increase small.

**Scraper change (`scrape_blinkit_goatlife.py`):**
- `BRAND = "Goat Life"` (currently a single module constant) becomes a list:
  `SEARCH_TERMS = ["Goat Life", "high protein oats"]`.
- For each locality, `set_location()` still runs once (the expensive step —
  multiple retries, waits). `scrape_brand()` then runs once per entry in
  `SEARCH_TERMS` at that same location, instead of once.
- No new output column needed — the row schema already has a `"Search Term"`
  field (`row["Search Term"] = brand` in the existing `scrape_brand()`), simply
  populated with more than one distinct value going forward.
- **Time impact:** location-setting dominates the per-locality cost, not the
  search itself. One additional search term adds roughly one more ~5-8 second
  `scrape_brand()` call per locality — an estimated **~45-60 extra minutes**
  across ~500 localities, on top of the existing 2-3 hour run. This is an
  estimate based on the code's sleep/wait calls, not a timed measurement — worth
  confirming with a real run before treating it as firm.
- `not_available_row()` continues to work unchanged per search term (a locality
  can be "Not Available" for the category term while fully stocked for the
  brand term, and vice versa).

**Monitor change (`shelf_monitor.py`):**
- `load_two_most_recent()`, `archive_todays_scrape()` are unaffected — they
  operate on whole files, and a file now just contains more rows (tagged by
  `Search Term`).
- `detect_changes()` and `build_shelf_snapshot()` must only ever operate on
  rows where `Search Term == GOAT_KEYWORD-driven brand term` (i.e., filter to
  the existing brand-search rows before doing anything) — **all existing
  detection logic (displacement, intrusion, rank movement, price changes)
  stays scoped to brand search exactly as it is today.** Category-search rows
  are never fed into `detect_changes()` as currently written; the "ranks 1-4 =
  GOAT's zone" concept doesn't apply to a category search GOAT doesn't own.
- A new, separate, and deliberately simpler tracking path for category-search
  rows: for each (city, locality) in the category-search subset, record whether
  any GOAT SKU appears at all in the top 15, and if so, at what best rank. No
  displacement/intrusion/recovery semantics — just presence and rank, meant to
  feed a new trend line in the dashboard (Workstream C) and a simple summary
  stat, not alerting. This spec defines the data shape; wiring it into the
  dashboard is Workstream C's job, not built here.

### A.2 — AD-badge / sponsored detection: deferred, not designed yet

Whether a Blinkit search result is a paid/sponsored placement or an organic one
is not currently knowable from anything the scraper captures, and it's not
safe to design the scraping logic for it without first checking whether
Blinkit's search-result markup exposes a detectable signal at all (an "AD"
label, a distinct CSS class, anything). That check hasn't been done. Rather
than guess at a DOM selector that may not exist, **A.2 is scoped as a
feasibility spike, not a build**: manually inspect a handful of live Blinkit
search results (for both "Goat Life" and "high protein oats," since a
category search is more likely to surface paid placements than a brand
search) and determine whether sponsored listings are distinguishable in the
page structure. If they are, a follow-up spec covers the scraper change. If
they aren't, this idea is documented as infeasible with the current scraping
approach and dropped, rather than left as a permanent "todo."

## Testing

- `scrape_blinkit_goatlife.py` has no existing automated tests (it's a
  Selenium script, not covered by `test_shelf_monitor.py`) and this spec
  doesn't change that — the `SEARCH_TERMS` loop is straightforward enough
  that manual verification against a real run is the appropriate check, same
  as the rest of the scraper.
- `shelf_monitor.py` changes are testable the same way the rest of the file
  is: unit tests using synthetic DataFrames with mixed `Search Term` values,
  asserting that (a) `detect_changes()` output is identical whether or not
  category-search rows are present in the input (i.e., filtering happens
  correctly and category rows never leak into brand-search detection), and
  (b) the new category-presence tracking function correctly reports
  presence/absence and best rank per locality from a synthetic category-search
  subset.

## Out of scope for this spec

- A.2 (AD-badge detection) beyond the feasibility spike described above.
- Workstreams B, C, D — captured above as roadmap context only, each gets its
  own spec when picked up.
- The extracted `build_shelf_snapshot` serviceable/not-available fix — real,
  but small and independent enough to not need detailed design here.
- Wiring category-search data into the dashboard or email (Workstream C's job).
