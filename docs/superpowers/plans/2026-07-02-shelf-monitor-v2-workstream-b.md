# Shelf Monitor V2 — Workstream B: Smarter Detection — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add four additive fixes to `detect_changes()` — excluding Not-Serviceable localities from false cascades, a percentage price threshold alongside the flat rupee one, locality-value enrichment from the real ICP dataset, and drop-calendar suppression of false stockout alarms — with zero behavior change for anything not touched by these four fixes.

**Architecture:** All four fixes live inside `detect_changes()` and two small new helper functions (`not_serviceable_localities`, `load_locality_value`, `load_drop_calendar`) in `shelf_monitor.py`. Two new optional parameters (`locality_value`, `drop_calendar`) default to no-op values, so every existing call site and every existing test keeps working without modification.

**Tech Stack:** Python, pandas, pytest.

## Global Constraints

- `detect_changes`'s final signature is `detect_changes(df_new, df_old, locality_value=None, drop_calendar=None)` — both new parameters optional, defaulting to no-op (empty dict / empty set).
- Every entry appended to `goat_displaced`, `rank_intrusions`, and `gone_competitors` must include a `"locality_value"` key — always present, `None` when no match or when `locality_value` wasn't passed. Never a missing key.
- Drop-calendar suppression is a real suppression (the entry is not appended at all), not a tag on an entry that still gets appended.
- `price_change_threshold_pct` lives in `config.json`'s `alert_rules`, loaded as `PRICE_THRESHOLD_PCT`.
- The ICP dataset file (`localities_master_serviceable.xlsx`) is gitignored (large data file, same treatment as `blinkit_goatlife_data.xlsx`/`magicbricks_combined.xlsx`). `drop_calendar.json` is tracked in git — it's hand-edited configuration, not generated data.
- Every existing test in `test_shelf_monitor.py` must still pass unmodified after every task.

---

## Task 1: Not-Serviceable exclusion

**Files:**
- Modify: `shelf_monitor.py:191-236` (insert `not_serviceable_localities` before `detect_changes`, modify `detect_changes`'s opening)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `not_serviceable_localities(df) -> set` — a `{(City, Locality)}` set of localities marked `"Not Serviceable"` in the given DataFrame.

- [ ] **Step 1: Write the failing test**

Add to `test_shelf_monitor.py` (uses the existing `_row(...)` helper):

```python
def test_not_serviceable_localities_finds_marked_rows():
    df = pd.DataFrame([
        _row("Mumbai", "Bandra", "N/A", "Not Serviceable", "N/A"),
        _row("Mumbai", "Andheri", 1, "GOAT Life Mocha Marvel", "119"),
    ])

    result = sm.not_serviceable_localities(df)

    assert result == {("Mumbai", "Bandra")}


def test_not_serviceable_localities_handles_empty_dataframe():
    # pd.DataFrame([]) has zero columns, not just zero rows — a naive
    # df["Product Name"] lookup would raise KeyError. This scenario is
    # real: several existing tests pass an empty DataFrame as df_new to
    # simulate a zero-row week, and detect_changes must not crash on it.
    result = sm.not_serviceable_localities(pd.DataFrame([]))
    assert result == set()


def test_not_serviceable_locality_excluded_from_gone_events():
    # A locality that goes Not Serviceable this week must not generate a
    # false "gone" event for products that were present there last week —
    # there's no real data to compare, so no comparison should happen.
    df_old = pd.DataFrame([
        _row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119"),
        _row("Mumbai", "Bandra", 5, "Prustlr Discovery Protein Oats", "449"),
    ])
    df_new = pd.DataFrame([
        _row("Mumbai", "Bandra", "N/A", "Not Serviceable", "N/A"),
    ])

    changes = sm.detect_changes(df_new, df_old)

    assert changes["goat_displaced"] == []
    assert changes["gone_competitors"] == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k "not_serviceable"`
Expected: FAIL — `test_not_serviceable_localities_finds_marked_rows` and `test_not_serviceable_localities_handles_empty_dataframe` fail with `AttributeError: module 'shelf_monitor' has no attribute 'not_serviceable_localities'`. `test_not_serviceable_locality_excluded_from_gone_events` fails because without the exclusion, both products at Mumbai/Bandra currently show up as `gone_competitors`/`goat_displaced` (since "Not Serviceable" has `Rank = "N/A"` and gets skipped by `build_shelf_snapshot`, making the locality look like everything there vanished).

- [ ] **Step 3: Implement**

Add `not_serviceable_localities` immediately before `detect_changes` (i.e., right after `_filter_to_brand_search`, which currently ends right before `def detect_changes`):

```python
def not_serviceable_localities(df):
    """Returns {(City, Locality)} for rows the scraper marked Not Serviceable."""
    if "Product Name" not in df.columns:
        return set()
    ns = df[df["Product Name"] == "Not Serviceable"]
    return set(zip(ns["City"], ns["Locality"]))
```

The column-existence guard mirrors `_filter_to_brand_search`'s existing
pattern — `pd.DataFrame([])` (used by several existing tests to simulate a
zero-row week) has zero columns, not just zero rows, so an unguarded
`df["Product Name"]` lookup would raise `KeyError` instead of correctly
returning "no not-serviceable localities."

Modify the opening of `detect_changes` (currently lines 208-236, from `def detect_changes(df_new, df_old):` through the start of the `for key in all_keys:` loop) from:

```python
def detect_changes(df_new, df_old):
    df_new_brand = _filter_to_brand_search(df_new, "new")
    df_old_brand = _filter_to_brand_search(df_old, "old")
    snap_new = build_shelf_snapshot(df_new_brand)
    snap_old = build_shelf_snapshot(df_old_brand)

    all_keys_new = set(snap_new.keys())
    all_keys_old = set(snap_old.keys())
    all_keys = all_keys_new | all_keys_old

    # Track changes grouped by type
    goat_displaced    = []   # GOAT Life product no longer at expected rank
    goat_recovered    = []   # GOAT Life returned to a rank
    new_competitors   = []   # Brand new product, not present last week
    gone_competitors  = []   # Product present last week, gone this week
    rank_intrusions   = []   # Competitor moved into GOAT's rank zone (1-4)
    rank_moved        = []   # Any product whose rank shifted >= RANK_THRESHOLD
    price_changes     = []   # Any price change >= threshold

    # Cities × localities to count occurrences
    goat_displaced_localities = {}
    rank_intrusion_localities = {}

    goat_keyword_lower = GOAT_KEYWORD.lower()

    for key in all_keys:
        city, locality, name = key
        new_entry = snap_new.get(key)
```

to:

```python
def detect_changes(df_new, df_old):
    df_new_brand = _filter_to_brand_search(df_new, "new")
    df_old_brand = _filter_to_brand_search(df_old, "old")
    snap_new = build_shelf_snapshot(df_new_brand)
    snap_old = build_shelf_snapshot(df_old_brand)

    ns_new = not_serviceable_localities(df_new_brand)

    all_keys_new = set(snap_new.keys())
    all_keys_old = set(snap_old.keys())
    all_keys = all_keys_new | all_keys_old

    # Track changes grouped by type
    goat_displaced    = []   # GOAT Life product no longer at expected rank
    goat_recovered    = []   # GOAT Life returned to a rank
    new_competitors   = []   # Brand new product, not present last week
    gone_competitors  = []   # Product present last week, gone this week
    rank_intrusions   = []   # Competitor moved into GOAT's rank zone (1-4)
    rank_moved        = []   # Any product whose rank shifted >= RANK_THRESHOLD
    price_changes     = []   # Any price change >= threshold

    # Cities × localities to count occurrences
    goat_displaced_localities = {}
    rank_intrusion_localities = {}

    goat_keyword_lower = GOAT_KEYWORD.lower()

    for key in all_keys:
        city, locality, name = key

        if (city, locality) in ns_new:
            continue

        new_entry = snap_new.get(key)
```

Note: `not_serviceable_localities` is checked only against `ns_new` (this week), not `ns_old` — a locality that *was* Not Serviceable last week and is serviceable again this week doesn't need special handling; its products will simply appear as ordinary new-looking entries, which is correct (out of scope per the design spec — not an alertable event in this plan).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k "not_serviceable"`
Expected: PASS (3 passed)

- [ ] **Step 5: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS — all pre-existing tests unaffected, since none of their fixtures include a `"Not Serviceable"` product name.

- [ ] **Step 6: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: exclude Not-Serviceable localities from false gone/displaced events

A locality Blinkit stops servicing looked identical, downstream, to
every product there genuinely vanishing. detect_changes now skips
comparison entirely for localities marked Not Serviceable this week,
since there's no real data to compare against."
```

---

## Task 2: Dual price threshold (₹ + %)

**Files:**
- Modify: `config.json` (add `price_change_threshold_pct`)
- Modify: `shelf_monitor.py:61` (config loading), `shelf_monitor.py`'s price-change block inside `detect_changes` (the block immediately before `detect_changes`'s `return` statement)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: module-level `PRICE_THRESHOLD_PCT` (float), alongside the existing `PRICE_THRESHOLD`.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_price_change_fires_on_percent_threshold_below_rupee_floor():
    # ₹69 -> ₹59 is a ₹10 change (below the ₹20 floor) but ~14.5%... use a
    # clearer case: ₹69 -> ₹58 is a ₹11 change, ~15.9% — above the 15%
    # threshold, below the ₹20 rupee floor. Must still fire.
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 3, "GOAT Life Choco Hazelnut", "69")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 3, "GOAT Life Choco Hazelnut", "58")])

    changes = sm.detect_changes(df_new, df_old)

    assert len(changes["price_changes"]) == 1
    assert changes["price_changes"][0]["change"] == -11.0


def test_price_change_fires_on_rupee_threshold_below_percent_floor():
    # ₹599 -> ₹574 is a ₹25 change (above the ₹20 floor) but ~4.2% (below
    # the 15% threshold). Must still fire on the rupee floor alone.
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 6, "The Organic Cosmos Signature High Protein Oats", "599")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 6, "The Organic Cosmos Signature High Protein Oats", "574")])

    changes = sm.detect_changes(df_new, df_old)

    assert len(changes["price_changes"]) == 1
    assert changes["price_changes"][0]["change"] == -25.0


def test_price_change_does_not_fire_below_both_thresholds():
    # ₹599 -> ₹590 is a ₹9 change (below ₹20) and ~1.5% (below 15%). Neither
    # threshold met — must not fire.
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 6, "The Organic Cosmos Signature High Protein Oats", "599")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 6, "The Organic Cosmos Signature High Protein Oats", "590")])

    changes = sm.detect_changes(df_new, df_old)

    assert changes["price_changes"] == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k "price_change_fires or price_change_does_not_fire"`
Expected: `test_price_change_fires_on_percent_threshold_below_rupee_floor` FAILS (₹11 change is below the current flat ₹20 threshold, so nothing fires yet). `test_price_change_fires_on_rupee_threshold_below_percent_floor` and `test_price_change_does_not_fire_below_both_thresholds` PASS already under current behavior (the rupee-only threshold already produces the right answer for those two specific cases) — that's fine, they exist to lock in behavior that must not regress once the percent check is added.

- [ ] **Step 3: Implement**

Modify `config.json`'s `alert_rules` block from:

```json
    "alert_rules": {
        "price_change_threshold_inr": 20,
        "rank_change_threshold": 1,
        "goat_expected_ranks": [1, 2, 3, 4],
        "goat_brand_keyword": "GOAT Life"
    },
```

to:

```json
    "alert_rules": {
        "price_change_threshold_inr": 20,
        "price_change_threshold_pct": 15,
        "rank_change_threshold": 1,
        "goat_expected_ranks": [1, 2, 3, 4],
        "goat_brand_keyword": "GOAT Life"
    },
```

Modify `shelf_monitor.py` line 61 (`PRICE_THRESHOLD     = cfg["alert_rules"]["price_change_threshold_inr"]`) — add a new line directly after it:

```python
PRICE_THRESHOLD     = cfg["alert_rules"]["price_change_threshold_inr"]
PRICE_THRESHOLD_PCT = cfg["alert_rules"]["price_change_threshold_pct"]
```

Modify the price-change block inside `detect_changes` (currently the last block before `return`) from:

```python
        # --- Price change ---
        if new_price and old_price and abs(new_price - old_price) >= PRICE_THRESHOLD and not is_placeholder:
            price_changes.append({
                "city": city, "locality": locality, "rank": new_rank,
                "product": name,
                "old_price": old_price, "new_price": new_price,
                "change": new_price - old_price,
            })
```

to:

```python
        # --- Price change (flat rupee OR percentage, whichever fires first) ---
        price_change_abs = abs(new_price - old_price) if (new_price and old_price) else 0
        price_change_pct = (price_change_abs / old_price * 100) if old_price else 0
        if new_price and old_price and not is_placeholder and (
            price_change_abs >= PRICE_THRESHOLD or price_change_pct >= PRICE_THRESHOLD_PCT
        ):
            price_changes.append({
                "city": city, "locality": locality, "rank": new_rank,
                "product": name,
                "old_price": old_price, "new_price": new_price,
                "change": new_price - old_price,
            })
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k "price_change_fires or price_change_does_not_fire"`
Expected: PASS (3 passed)

- [ ] **Step 5: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS — every existing price-change test's fixture data still meets the same rupee threshold it did before (the percentage check is additive — it can only make more things fire, never fewer, since it's an `or`).

- [ ] **Step 6: Commit**

```bash
git add config.json shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: add percentage price-change threshold alongside flat rupee one

A flat ₹20 threshold is 29% of a ₹69 SKU and 3% of a ₹599 competitor
pack. Price changes now fire on ₹20 OR 15%, whichever threshold is
met first, catching both a big percentage swing on a cheap item and
a big absolute swing on an expensive one."
```

---

## Task 3: Locality-value weighting

**Files:**
- Copy: `localities_master_serviceable.xlsx` from `C:\Users\singh\Desktop\GOATLife\notebooks\localities_master_serviceable.xlsx` into the project root
- Modify: `.gitignore` (add the new data file)
- Modify: `shelf_monitor.py` (add `load_locality_value`, modify `detect_changes` signature and three entry-append blocks)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `load_locality_value(icp_file_path) -> dict` — `{(City, Locality): {"icp_score": float, "icp_verdict": str, "gtm_action": str}}`.
- Modifies: `detect_changes(df_new, df_old, locality_value=None)` — new optional third parameter. `goat_displaced`, `rank_intrusions`, and `gone_competitors` entries each gain a `"locality_value"` key (the matched dict from `locality_value`, or `None` if no match / parameter not passed).

- [ ] **Step 1: Copy the ICP dataset into the project**

```bash
cp "C:\Users\singh\Desktop\GOATLife\notebooks\localities_master_serviceable.xlsx" "C:\Users\singh\Downloads\goatlife_shelf_monitor\localities_master_serviceable.xlsx"
```

Verify it copied correctly:

```bash
python -c "import pandas as pd; df = pd.read_excel('localities_master_serviceable.xlsx'); print(df.shape); print('icp_score' in df.columns, 'icp_verdict' in df.columns, 'gtm_action' in df.columns, 'AREA' in df.columns, 'ADDRESS' in df.columns)"
```

Expected: shape is `(1001, 146)` and all five column checks print `True`. If the shape or columns differ from this, stop and report NEEDS_CONTEXT — the rest of this task assumes this exact structure.

- [ ] **Step 2: Add the new file to .gitignore**

Add this line to `.gitignore` (same section as `blinkit_goatlife_data.xlsx` and `magicbricks_combined.xlsx`):

```
localities_master_serviceable.xlsx
```

- [ ] **Step 3: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_load_locality_value_parses_icp_data(tmp_path):
    icp_file = tmp_path / "icp.xlsx"
    pd.DataFrame([
        {"AREA": "BTM Layout, Bangalore", "ADDRESS": "Bangalore",
         "icp_score": 74.7, "icp_verdict": "GO", "gtm_action": "PUSH-NOW"},
        {"AREA": "Attibele, Bangalore", "ADDRESS": "Bangalore",
         "icp_score": 35.5, "icp_verdict": "WAIT", "gtm_action": "HOLD"},
    ]).to_excel(icp_file, index=False)

    result = sm.load_locality_value(str(icp_file))

    assert result[("Bangalore", "BTM Layout")]["icp_score"] == 74.7
    assert result[("Bangalore", "BTM Layout")]["icp_verdict"] == "GO"
    assert result[("Bangalore", "BTM Layout")]["gtm_action"] == "PUSH-NOW"
    assert result[("Bangalore", "Attibele")]["icp_verdict"] == "WAIT"


def test_goat_displaced_gets_locality_value_when_matched():
    df_old = pd.DataFrame([_row("Bangalore", "BTM Layout", 1, "GOAT Life Mocha Marvel", "119")])
    df_new = pd.DataFrame([_row("Bangalore", "BTM Layout", 1, "Prustlr Discovery Protein Oats", "449")])
    locality_value = {("Bangalore", "BTM Layout"): {"icp_score": 74.7, "icp_verdict": "GO", "gtm_action": "PUSH-NOW"}}

    changes = sm.detect_changes(df_new, df_old, locality_value=locality_value)

    assert changes["goat_displaced"][0]["locality_value"] == {"icp_score": 74.7, "icp_verdict": "GO", "gtm_action": "PUSH-NOW"}


def test_goat_displaced_locality_value_is_none_when_unmatched():
    df_old = pd.DataFrame([_row("Bangalore", "BTM Layout", 1, "GOAT Life Mocha Marvel", "119")])
    df_new = pd.DataFrame([_row("Bangalore", "BTM Layout", 1, "Prustlr Discovery Protein Oats", "449")])

    changes = sm.detect_changes(df_new, df_old)

    assert changes["goat_displaced"][0]["locality_value"] is None
```

- [ ] **Step 4: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k "locality_value"`
Expected: `test_load_locality_value_parses_icp_data` FAILS with `AttributeError: module 'shelf_monitor' has no attribute 'load_locality_value'`. The other two FAIL with `KeyError: 'locality_value'` (the key doesn't exist yet on `goat_displaced` entries).

- [ ] **Step 5: Implement**

Add `load_locality_value` to `shelf_monitor.py`, placed near the other loader-style functions (immediately after `not_serviceable_localities`, before `detect_changes`):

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

Modify `detect_changes`'s signature and opening (from Task 1's version) from:

```python
def detect_changes(df_new, df_old):
    df_new_brand = _filter_to_brand_search(df_new, "new")
    df_old_brand = _filter_to_brand_search(df_old, "old")
    snap_new = build_shelf_snapshot(df_new_brand)
    snap_old = build_shelf_snapshot(df_old_brand)

    ns_new = not_serviceable_localities(df_new_brand)

    all_keys_new = set(snap_new.keys())
```

to:

```python
def detect_changes(df_new, df_old, locality_value=None):
    df_new_brand = _filter_to_brand_search(df_new, "new")
    df_old_brand = _filter_to_brand_search(df_old, "old")
    snap_new = build_shelf_snapshot(df_new_brand)
    snap_old = build_shelf_snapshot(df_old_brand)

    ns_new = not_serviceable_localities(df_new_brand)
    locality_value = locality_value or {}

    all_keys_new = set(snap_new.keys())
```

Modify the loop body to compute `loc_value` once per iteration — change:

```python
        name_lower = name.lower()
        is_goat = goat_keyword_lower in name_lower
        is_placeholder = name in ("N/A", "Not Available", "Location Error")

        # --- New product at this locality ---
```

to:

```python
        name_lower = name.lower()
        is_goat = goat_keyword_lower in name_lower
        is_placeholder = name in ("N/A", "Not Available", "Location Error")
        loc_value = locality_value.get((city, locality))

        # --- New product at this locality ---
```

Modify the `gone_competitors` append (from Task 1's version, unchanged by Task 2) from:

```python
        # --- Product disappeared from this locality ---
        if old_entry and not new_entry and not is_placeholder:
            gone_competitors.append({"city": city, "locality": locality,
                                     "rank": old_rank, "product": name, "is_goat": is_goat})
```

to:

```python
        # --- Product disappeared from this locality ---
        if old_entry and not new_entry and not is_placeholder:
            gone_competitors.append({"city": city, "locality": locality,
                                     "rank": old_rank, "product": name, "is_goat": is_goat,
                                     "locality_value": loc_value})
```

Modify the `goat_displaced` append from:

```python
        # --- GOAT Life displaced from ranks 1-4 ---
        if not is_placeholder and is_goat and old_entry and old_rank in [1, 2, 3, 4]:
            if not new_entry or new_rank not in [1, 2, 3, 4]:
                now_label = f"Still listed, now rank {new_rank}" if new_entry else "MISSING"
                entry = {"city": city, "locality": locality, "rank": old_rank,
                         "was": name, "now": now_label}
                goat_displaced.append(entry)
                k = f"{city}|{old_rank}"
                goat_displaced_localities[k] = goat_displaced_localities.get(k, 0) + 1
```

to:

```python
        # --- GOAT Life displaced from ranks 1-4 ---
        if not is_placeholder and is_goat and old_entry and old_rank in [1, 2, 3, 4]:
            if not new_entry or new_rank not in [1, 2, 3, 4]:
                now_label = f"Still listed, now rank {new_rank}" if new_entry else "MISSING"
                entry = {"city": city, "locality": locality, "rank": old_rank,
                         "was": name, "now": now_label, "locality_value": loc_value}
                goat_displaced.append(entry)
                k = f"{city}|{old_rank}"
                goat_displaced_localities[k] = goat_displaced_localities.get(k, 0) + 1
```

Modify the `rank_intrusions` append from:

```python
        # --- Competitor intrusion into ranks 1-4 ---
        if not is_placeholder and not is_goat and new_entry and new_rank in [1, 2, 3, 4]:
            if not old_entry or old_rank not in [1, 2, 3, 4]:
                entry = {"city": city, "locality": locality, "rank": new_rank, "intruder": name}
                rank_intrusions.append(entry)
                k = f"{name[:30]}|{city}"
                rank_intrusion_localities[k] = rank_intrusion_localities.get(k, 0) + 1
```

to:

```python
        # --- Competitor intrusion into ranks 1-4 ---
        if not is_placeholder and not is_goat and new_entry and new_rank in [1, 2, 3, 4]:
            if not old_entry or old_rank not in [1, 2, 3, 4]:
                entry = {"city": city, "locality": locality, "rank": new_rank, "intruder": name,
                         "locality_value": loc_value}
                rank_intrusions.append(entry)
                k = f"{name[:30]}|{city}"
                rank_intrusion_localities[k] = rank_intrusion_localities.get(k, 0) + 1
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k "locality_value"`
Expected: PASS (3 passed)

- [ ] **Step 7: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS. Every existing test that checks `goat_displaced`/`rank_intrusions`/`gone_competitors` contents by exact field (e.g. `entry["was"] == "..."`) is unaffected by the new key. The one test that compares whole dicts for equality (`test_detect_changes_ignores_category_search_rows`) still passes because both sides of that comparison call `detect_changes` without `locality_value`, so both get `"locality_value": None` identically.

- [ ] **Step 8: Commit**

```bash
git add localities_master_serviceable.xlsx .gitignore shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: enrich detected events with locality-value context from ICP data

goat_displaced, rank_intrusions, and gone_competitors entries now
carry a locality_value field (icp_score/icp_verdict/gtm_action from
GOAT Life's own locality-intelligence dataset) when a match exists,
None otherwise. Purely additive — doesn't change which events are
detected, just adds context. Wiring this into the email/dashboard
for actual prioritization is a later workstream."
```

---

## Task 4: Drop calendar suppression

**Files:**
- Create: `drop_calendar.json`
- Modify: `shelf_monitor.py` (add `load_drop_calendar`, modify `detect_changes` signature and two entry-append blocks)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `load_drop_calendar(path) -> set` — the set of SKU names currently between drops, or an empty set if the file doesn't exist.
- Modifies: `detect_changes(df_new, df_old, locality_value=None, drop_calendar=None)` — new optional fourth parameter. A GOAT product listed in `drop_calendar` produces no `goat_displaced` entry and no GOAT-tagged `gone_competitors` entry, even if it left ranks 1-4 or disappeared entirely.

- [ ] **Step 1: Create the drop calendar file**

Create `drop_calendar.json` at the project root:

```json
{
    "paused_skus": []
}
```

This ships empty — no SKU is paused by default. Whoever manages GOAT Life's drops edits this file directly to list a SKU's exact product name (matching the scraper's `Product Name` field) while it's intentionally between drops.

- [ ] **Step 2: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_load_drop_calendar_returns_empty_set_when_file_missing(tmp_path):
    result = sm.load_drop_calendar(str(tmp_path / "does_not_exist.json"))
    assert result == set()


def test_load_drop_calendar_parses_paused_skus(tmp_path):
    calendar_file = tmp_path / "drop_calendar.json"
    calendar_file.write_text(json.dumps({
        "paused_skus": ["GOAT Life High Protein Overnight Instant Oats Almond Kulfi"]
    }), encoding="utf-8")

    result = sm.load_drop_calendar(str(calendar_file))

    assert result == {"GOAT Life High Protein Overnight Instant Oats Almond Kulfi"}


def test_drop_calendar_suppresses_goat_displaced():
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 1, "Prustlr Discovery Protein Oats", "449")])

    changes = sm.detect_changes(df_new, df_old, drop_calendar={"GOAT Life Mocha Marvel"})

    assert changes["goat_displaced"] == []


def test_drop_calendar_suppresses_goat_gone_competitor():
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 8, "GOAT Life High Protein Overnight Instant Oats Almond Kulfi", "119")])
    df_new = pd.DataFrame([])

    changes = sm.detect_changes(df_new, df_old, drop_calendar={"GOAT Life High Protein Overnight Instant Oats Almond Kulfi"})

    assert changes["gone_competitors"] == []


def test_drop_calendar_does_not_suppress_unrelated_sku():
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 1, "Prustlr Discovery Protein Oats", "449")])

    changes = sm.detect_changes(df_new, df_old, drop_calendar={"GOAT Life Choco Hazelnut"})

    assert len(changes["goat_displaced"]) == 1
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k "drop_calendar"`
Expected: `test_load_drop_calendar_*` FAIL with `AttributeError: module 'shelf_monitor' has no attribute 'load_drop_calendar'`. `test_drop_calendar_suppresses_*` FAIL with `TypeError: detect_changes() got an unexpected keyword argument 'drop_calendar'`. `test_drop_calendar_does_not_suppress_unrelated_sku` currently PASSES already (nothing suppresses it today) — that's fine, it exists to lock in that unrelated SKUs are never affected.

- [ ] **Step 4: Implement**

Add `load_drop_calendar` to `shelf_monitor.py`, placed after `load_locality_value` and before `detect_changes`:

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

Modify `detect_changes`'s signature and opening (from Task 3's version) from:

```python
def detect_changes(df_new, df_old, locality_value=None):
    df_new_brand = _filter_to_brand_search(df_new, "new")
    df_old_brand = _filter_to_brand_search(df_old, "old")
    snap_new = build_shelf_snapshot(df_new_brand)
    snap_old = build_shelf_snapshot(df_old_brand)

    ns_new = not_serviceable_localities(df_new_brand)
    locality_value = locality_value or {}

    all_keys_new = set(snap_new.keys())
```

to:

```python
def detect_changes(df_new, df_old, locality_value=None, drop_calendar=None):
    df_new_brand = _filter_to_brand_search(df_new, "new")
    df_old_brand = _filter_to_brand_search(df_old, "old")
    snap_new = build_shelf_snapshot(df_new_brand)
    snap_old = build_shelf_snapshot(df_old_brand)

    ns_new = not_serviceable_localities(df_new_brand)
    locality_value = locality_value or {}
    drop_calendar = drop_calendar or set()

    all_keys_new = set(snap_new.keys())
```

Modify the `gone_competitors` append (from Task 3's version) from:

```python
        # --- Product disappeared from this locality ---
        if old_entry and not new_entry and not is_placeholder:
            gone_competitors.append({"city": city, "locality": locality,
                                     "rank": old_rank, "product": name, "is_goat": is_goat,
                                     "locality_value": loc_value})
```

to:

```python
        # --- Product disappeared from this locality ---
        if old_entry and not new_entry and not is_placeholder:
            if not (is_goat and name in drop_calendar):
                gone_competitors.append({"city": city, "locality": locality,
                                         "rank": old_rank, "product": name, "is_goat": is_goat,
                                         "locality_value": loc_value})
```

Modify the `goat_displaced` append (from Task 3's version) from:

```python
        # --- GOAT Life displaced from ranks 1-4 ---
        if not is_placeholder and is_goat and old_entry and old_rank in [1, 2, 3, 4]:
            if not new_entry or new_rank not in [1, 2, 3, 4]:
                now_label = f"Still listed, now rank {new_rank}" if new_entry else "MISSING"
                entry = {"city": city, "locality": locality, "rank": old_rank,
                         "was": name, "now": now_label, "locality_value": loc_value}
                goat_displaced.append(entry)
                k = f"{city}|{old_rank}"
                goat_displaced_localities[k] = goat_displaced_localities.get(k, 0) + 1
```

to:

```python
        # --- GOAT Life displaced from ranks 1-4 ---
        if not is_placeholder and is_goat and old_entry and old_rank in [1, 2, 3, 4]:
            if not new_entry or new_rank not in [1, 2, 3, 4]:
                if name not in drop_calendar:
                    now_label = f"Still listed, now rank {new_rank}" if new_entry else "MISSING"
                    entry = {"city": city, "locality": locality, "rank": old_rank,
                             "was": name, "now": now_label, "locality_value": loc_value}
                    goat_displaced.append(entry)
                    k = f"{city}|{old_rank}"
                    goat_displaced_localities[k] = goat_displaced_localities.get(k, 0) + 1
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k "drop_calendar"`
Expected: PASS (5 passed)

- [ ] **Step 6: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS. No existing test passes a `drop_calendar` argument, so `drop_calendar or set()` evaluates to an empty set everywhere else, and `name in drop_calendar` / `is_goat and name in drop_calendar` are always `False` — zero behavior change for every pre-existing test.

- [ ] **Step 7: Commit**

```bash
git add drop_calendar.json shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: suppress goat_displaced/gone_competitors for SKUs in drop_calendar.json

GOAT Life runs limited drops — a product intentionally between drops
disappearing from the shelf looked identical to a real stockout or
delisting. A SKU listed in drop_calendar.json's paused_skus now
produces no displacement/gone alert at all while paused, rather than
a false alarm that would erode trust in the tool over time."
```

---

## Final verification

- [ ] Run `pytest test_shelf_monitor.py -v` once more — expect all tests passing (pre-existing suite plus 3 from Task 1, 3 from Task 2, 3 from Task 3, 5 from Task 4).
- [ ] Confirm `detect_changes`'s final signature is exactly `detect_changes(df_new, df_old, locality_value=None, drop_calendar=None)`.
- [ ] Confirm every entry in `goat_displaced`, `rank_intrusions`, and `gone_competitors` includes a `"locality_value"` key in every test that inspects one (spot-check, not exhaustive — the reviewer's job is to confirm this properly).
- [ ] Confirm `localities_master_serviceable.xlsx` is gitignored (`git status` should not show it as untracked-and-stageable) and `drop_calendar.json` is tracked (`git status` should show it as a new file to commit, or already committed by Task 4's own commit step).
