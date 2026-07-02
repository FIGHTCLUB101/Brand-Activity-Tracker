# Shelf Monitor V2 — Workstream B: Smarter Detection — Design

Date: 2026-07-02
Status: Approved

## Context

Workstream A (category search tracking) is merged. This spec covers Workstream
B, per the roadmap in `docs/superpowers/specs/2026-07-02-shelf-monitor-v2-design.md`:
smarter detection logic that reduces false alarms and adds business context to
real ones, without changing what's already correct. All business-level
decisions below were made during the original idea-level brainstorming
session; this spec is the technical design for implementing them.

## Problems being fixed

1. **Not-Serviceable localities cascade into false product-vanished events.**
   `build_shelf_snapshot` drops any row with `Rank = "N/A"` (both
   `"Not Serviceable"` and `"Not Available"` placeholder rows), so a locality
   that Blinkit stops servicing looks identical, downstream, to every product
   there genuinely disappearing — producing false `goat_displaced`/
   `gone_competitors` entries for products that didn't actually change.
2. **Price threshold is a flat ₹20 regardless of product price** — 29% of a
   ₹69 SKU, 3% of a ₹599 competitor pack.
3. **All 500 localities are treated as equally important.** A disruption in a
   PUSH-NOW/high-ICP-score locality reads identically to one in a HOLD/
   low-score locality, even though GOAT Life's own locality-intelligence data
   (already sitting unused in this project) says they aren't.
4. **A GOAT product intentionally between drops looks identical to a real
   stockout or delisting**, since the tool has no concept of "this was
   planned."

## Design

### 1. Not-Serviceable exclusion

`detect_changes` currently iterates every `(City, Locality, Product Name)` key
across both snapshots. Add a helper:

```python
def not_serviceable_localities(df):
    """Returns {(City, Locality)} for rows the scraper marked Not Serviceable."""
    ns = df[df["Product Name"] == "Not Serviceable"]
    return set(zip(ns["City"], ns["Locality"]))
```

In `detect_changes`, after filtering to brand-search rows (Workstream A's
`_filter_to_brand_search`), compute `ns_new = not_serviceable_localities(df_new_brand)`
and `ns_old = not_serviceable_localities(df_old_brand)`. When iterating
`all_keys`, skip any key whose `(city, locality)` is in `ns_new` — if Blinkit
isn't returning real data for a locality this week, there's nothing to compare
it to, so no gone/displaced/new event should be generated for products there.
A locality that's `Not Serviceable` in `ns_old` but serviceable again in the
new week is not specially handled beyond this — its products will naturally
appear as ordinary "present" entries in the new snapshot, which is correct
(the locality reopening isn't itself an alertable event in this spec; it's a
presentation-layer question, out of scope here).

**This is the only place `Not Serviceable` needs handling.** `Not Available`
(serviceable, GOAT genuinely absent) is already handled correctly by existing
logic — that's a real, meaningful "gone" signal, not a data-availability gap,
and needs no change.

### 2. Dual price threshold

Add to `config.json`'s `alert_rules`:
```json
"price_change_threshold_pct": 15
```

Load as `PRICE_THRESHOLD_PCT = cfg["alert_rules"]["price_change_threshold_pct"]`
alongside the existing `PRICE_THRESHOLD`. In `detect_changes`'s price-change
block, change the condition from:
```python
if new_price and old_price and abs(new_price - old_price) >= PRICE_THRESHOLD and not is_placeholder:
```
to:
```python
price_change_abs = abs(new_price - old_price) if (new_price and old_price) else 0
price_change_pct = (price_change_abs / old_price * 100) if old_price else 0
if new_price and old_price and not is_placeholder and (
    price_change_abs >= PRICE_THRESHOLD or price_change_pct >= PRICE_THRESHOLD_PCT
):
```
No change to the `price_changes` entry shape — `old_price`/`new_price`/`change`
stay as-is; the trigger condition is just OR'd.

### 3. Locality-value weighting

Copy `C:\Users\singh\Desktop\GOATLife\notebooks\localities_master_serviceable.xlsx`
into this project (same pattern as the earlier knowledge-base and
magicbricks-data copies). New function:

```python
def load_locality_value(icp_file_path):
    """
    Returns {(City, Locality): {"icp_score": float, "icp_verdict": str,
    "gtm_action": str}} parsed from the ICP dataset. AREA is split the same
    way the scraper derives its own Locality field ("BTM Layout, Bangalore"
    -> "BTM Layout"), so the join key matches without transformation.
    """
    df = pd.read_excel(icp_file_path)
    result = {}
    for _, row in df.iterrows():
        area = str(row["AREA"]).split(",")[0].strip()
        city = str(row["ADDRESS"])
        result[(city, area)] = {
            "icp_score": row.get("icp_score"),
            "icp_verdict": row.get("icp_verdict"),
            "gtm_action": row.get("gtm_action"),
        }
    return result
```

`detect_changes` gains an optional parameter `locality_value=None` (a dict in
the shape `load_locality_value` returns, or `None`/`{}` if unavailable —
keeps existing callers/tests working unchanged). When building an entry for
`goat_displaced`, `rank_intrusions`, or `gone_competitors`, if
`locality_value` is provided and `(city, locality)` has a match, attach it as
an additional `"locality_value"` key on that entry (`None` if no match, not
a missing key — keeps the dict shape consistent for any consumer). This is
purely additive: it does not change which events are detected, only enriches
the ones already detected. Wiring it into the email/dashboard for actual
prioritization is Workstream C's job.

### 4. Drop calendar

New file `drop_calendar.json` at the project root (not `config.json` — this
changes far more often than configuration, and is meant to be edited
directly by whoever manages drops):
```json
{
    "paused_skus": [
        "GOAT Life High Protein Overnight Instant Oats Almond Kulfi"
    ]
}
```
New function:
```python
def load_drop_calendar(path):
    """Returns the set of SKU names currently between drops, or an empty
    set if the file doesn't exist (no active pauses is the default state)."""
    if not os.path.exists(path):
        return set()
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return set(data.get("paused_skus", []))
```

`detect_changes` gains an optional parameter `drop_calendar=None` (defaults
to an empty set if `None` — existing callers/tests unaffected). Before
appending to `goat_displaced`, skip if `name in drop_calendar`. Before
appending a GOAT-tagged entry to `gone_competitors` (i.e. `is_goat` is
`True`), skip if `name in drop_calendar`. This is a real suppression, not a
tag — an alert that fires anyway but is merely labeled "expected" still
defeats the purpose (it was chosen over pure tagging specifically because
tagging alone doesn't stop the false alarm from reaching the inbox).

### Combined signature

```python
def detect_changes(df_new, df_old, locality_value=None, drop_calendar=None):
```
Both new parameters default to `None` (treated as empty/no-op), so every
existing call site and every existing test continues to work with zero
changes required to them — this task's regression constraint, same pattern
as Workstream A.

## Testing

- `not_serviceable_localities`: unit test on a synthetic DataFrame with a mix
  of serviceable/non-serviceable rows.
- Integration test: a locality that's `Not Serviceable` in the new week
  produces zero `gone_competitors`/`goat_displaced` entries for products that
  were present there the prior week, even though those products don't appear
  in the new snapshot.
- Dual price threshold: a ≥15% change below the ₹20 floor still fires; a
  ≥₹20 change below 15% still fires; a change meeting neither doesn't fire.
- `load_locality_value`: parses a synthetic mini-ICP file correctly, matches
  the scraper's AREA-splitting convention.
- `detect_changes` with `locality_value` provided: a `goat_displaced` entry
  for a locality with a match gets the expected `locality_value` dict; one
  without a match gets `None`, not a missing key.
- `load_drop_calendar`: returns empty set when file doesn't exist; parses a
  real file correctly.
- `detect_changes` with `drop_calendar` provided: a GOAT product listed in
  the calendar produces no `goat_displaced`/`gone_competitors` entry even
  though it left ranks 1-4 / disappeared; one not listed still does.
- Full existing suite must still pass unmodified — `detect_changes`'s two new
  parameters are additive-only.

## Out of scope for this spec

- Wiring `locality_value` into the email/dashboard for actual prioritization
  display (Workstream C).
- Any UI/workflow for editing `drop_calendar.json` — it's a hand-edited file
  for now, per the original brainstorming decision (manual calendar now,
  Shopify-inference as a possible later upgrade, not part of this spec).
- Handling a locality transitioning from Not-Serviceable back to serviceable
  as its own alertable event — out of scope, noted above.
