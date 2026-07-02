# Shelf Monitor V2 — Workstream A: Category Search Tracking — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add category search term tracking ("high protein oats") alongside the existing brand search ("Goat Life"), so the monitor can eventually answer "does GOAT Life get discovered at all" — while leaving every existing brand-search detection behavior byte-for-byte unchanged.

**Architecture:** The scraper gains a second search term per locality (still one location-set per locality, one extra search call). The monitor gains a filter step so all existing detection logic only ever sees brand-search rows, plus one new, deliberately simple function that reports GOAT presence/best-rank for the category-search subset — not wired into alerting or the dashboard yet (that's a later workstream).

**Tech Stack:** Python, pandas, Selenium/undetected_chromedriver (scraper only), pytest.

## Global Constraints

- The category search term is exactly `"high protein oats"` (from the spec — chosen because GOAT Life's real named competitors compete on this term directly).
- `SEARCH_TERMS` in the scraper must include `"Goat Life"` first, then `"high protein oats"` — order matters for the "Est. searches" log line and for keeping the existing brand-first console output familiar.
- `config.json`'s new `search_terms.brand` value must be the string `"Goat Life"`, exactly matching the scraper's brand term, since the monitor uses it to filter rows.
- All existing `detect_changes()`/`build_shelf_snapshot()` behavior for brand-search-only data must remain unchanged — this is a regression constraint, not a feature request. Every existing test in `test_shelf_monitor.py` must still pass unmodified.
- The scraper has no automated test suite today (Selenium-based, not covered by `test_shelf_monitor.py`) and this plan does not add one — verification is code review plus a manual live-run check the user performs themselves (CAPTCHA-solving and real browser access can't be done by an implementer subagent).
- The new category-tracking function only defines the data shape (presence + best rank per locality). It is **not** wired into `main()`, the email, or the dashboard in this plan — that's later workstream (C) territory. Don't call it from `main()`.

---

## Task 1: Scraper — multiple search terms per locality with per-term resume tracking

**Files:**
- Modify: `scrape_blinkit_goatlife.py:28` (the `BRAND` constant), `scrape_blinkit_goatlife.py:240-246` (`not_available_row`), `scrape_blinkit_goatlife.py:249-339` (`main`)

**Interfaces:**
- Produces: `SEARCH_TERMS` — a module-level list `["Goat Life", "high protein oats"]`, replacing the single `BRAND` constant. No other module in this codebase imports `BRAND` from this file, so this is a safe rename/replace within the file.
- Produces: `not_available_row(city, locality, search_term, reason="Not Available")` — signature gains a required `search_term` parameter (previously used the module-level `BRAND` directly).

- [ ] **Step 1: Replace the `BRAND` constant**

Change `scrape_blinkit_goatlife.py` line 28 from:

```python
BRAND = "Goat Life"
```

to:

```python
SEARCH_TERMS = ["Goat Life", "high protein oats"]
```

- [ ] **Step 2: Update `not_available_row` to take an explicit search term**

Change `scrape_blinkit_goatlife.py` lines 240-246 from:

```python
def not_available_row(city, locality, reason="Not Available"):
    return {
        "City": city, "Locality": locality, "Search Term": BRAND, "Rank": "N/A",
        "Product Name": reason, "Pack Size": "N/A", "Selling Price": "N/A",
        "MRP": "N/A", "Discount %": "N/A", "Stock Left": "N/A",
        "Rating": "N/A", "Serviceable": "Yes" if reason == "Not Available" else "No",
    }
```

to:

```python
def not_available_row(city, locality, search_term, reason="Not Available"):
    return {
        "City": city, "Locality": locality, "Search Term": search_term, "Rank": "N/A",
        "Product Name": reason, "Pack Size": "N/A", "Selling Price": "N/A",
        "MRP": "N/A", "Discount %": "N/A", "Stock Left": "N/A",
        "Rating": "N/A", "Serviceable": "Yes" if reason == "Not Available" else "No",
    }
```

- [ ] **Step 3: Rewrite `main()`'s loop to iterate search terms per locality, with per-(locality, term) resume keys**

Change `scrape_blinkit_goatlife.py` lines 249-339 (the whole `main` function) from:

```python
def main():
    print("="*65, flush=True)
    print("  BLINKIT — GOAT LIFE SCRAPER", flush=True)
    print("  If CAPTCHA appears, solve it in the browser!", flush=True)
    print("="*65, flush=True)

    df_mb = pd.read_excel(MAGICBRICKS_FILE)
    df_mb['avg_buy_price'] = df_mb['price range(for residential, office space, shop)'].apply(extract_buy_price)

    target_localities = []
    for city in df_mb['ADDRESS'].unique():
        city_df = df_mb[df_mb['ADDRESS'] == city].copy()
        top = city_df[city_df['avg_buy_price'] > 0].nlargest(TOP_N, 'avg_buy_price')
        if len(top) < TOP_N:
            pad = city_df[city_df['avg_buy_price'] == 0].head(TOP_N - len(top))
            top = pd.concat([top, pad])
        for _, row in top.iterrows():
            area = str(row['AREA']).split(',')[0].strip()
            target_localities.append({'locality': area, 'city': city, 'price': row['avg_buy_price']})

    print(f"\n📋 Localities: {len(target_localities)} | Brand: {BRAND} | Est. searches: {len(target_localities)}", flush=True)

    results = []
    done_keys = set()
    if os.path.exists(OUTPUT_FILE):
        file_date = date.fromtimestamp(os.path.getmtime(OUTPUT_FILE))
        if file_date == date.today():
            try:
                df_ex = pd.read_excel(OUTPUT_FILE)
                results = df_ex.to_dict('records')
                for r in results:
                    done_keys.add(f"{r.get('City','')}|{r.get('Locality','')}")
                print(f"📂 Resuming — {len(results)} records already saved.", flush=True)
            except: pass
        else:
            print(f"🗓️  Existing {OUTPUT_FILE} is from {file_date}, not today — starting a fresh scrape for this week.", flush=True)

    driver = create_driver()
    total = len(target_localities)

    try:
        for i, loc in enumerate(target_localities):
            locality, city, price = loc['locality'], loc['city'], loc['price']

            if f"{city}|{locality}" in done_keys:
                print(f"\n⏭️  [{i+1}/{total}] SKIP {locality}, {city} (already done)", flush=True)
                continue

            print(f"\n{'='*65}", flush=True)
            print(f"[{i+1}/{total}] {locality}, {city}  (Rs.{price:,.0f}/sqft)", flush=True)
            print(f"{'='*65}", flush=True)

            ok = set_location(driver, locality, city)
            if not ok:
                results.append(not_available_row(city, locality, "Location Error"))
                done_keys.add(f"{city}|{locality}")
                continue

            if not is_serviceable(driver):
                print(f"  🚫 NOT SERVICEABLE in {locality}, {city}", flush=True)
                results.append(not_available_row(city, locality, "Not Serviceable"))
                done_keys.add(f"{city}|{locality}")
            else:
                print(f"\n  🛒 Searching: {BRAND}", flush=True)
                prods = scrape_brand(driver, BRAND, locality, city)
                if not prods:
                    results.append(not_available_row(city, locality))
                else:
                    results.extend(prods)
                done_keys.add(f"{city}|{locality}")

            try:
                pd.DataFrame(results).to_excel(OUTPUT_FILE, index=False)
                print(f"\n  💾 Saved {len(results)} total records", flush=True)
            except PermissionError:
                print("  ⚠️  Close the Excel file to allow saving!", flush=True)

    except KeyboardInterrupt:
        print("\n⛔ Stopped by user.", flush=True)
    except Exception as e:
        print(f"\n❌ Fatal error: {e}", flush=True)
        import traceback; traceback.print_exc()
    finally:
        try:
            pd.DataFrame(results).to_excel(OUTPUT_FILE, index=False)
            print(f"\n✅ Final save: {len(results)} records → {OUTPUT_FILE}", flush=True)
        except: pass
        try: driver.quit()
        except: pass

    print("\n" + "="*65, flush=True)
```

to:

```python
def main():
    print("="*65, flush=True)
    print("  BLINKIT — GOAT LIFE SCRAPER", flush=True)
    print("  If CAPTCHA appears, solve it in the browser!", flush=True)
    print("="*65, flush=True)

    df_mb = pd.read_excel(MAGICBRICKS_FILE)
    df_mb['avg_buy_price'] = df_mb['price range(for residential, office space, shop)'].apply(extract_buy_price)

    target_localities = []
    for city in df_mb['ADDRESS'].unique():
        city_df = df_mb[df_mb['ADDRESS'] == city].copy()
        top = city_df[city_df['avg_buy_price'] > 0].nlargest(TOP_N, 'avg_buy_price')
        if len(top) < TOP_N:
            pad = city_df[city_df['avg_buy_price'] == 0].head(TOP_N - len(top))
            top = pd.concat([top, pad])
        for _, row in top.iterrows():
            area = str(row['AREA']).split(',')[0].strip()
            target_localities.append({'locality': area, 'city': city, 'price': row['avg_buy_price']})

    print(f"\n📋 Localities: {len(target_localities)} | Search terms: {SEARCH_TERMS} | Est. searches: {len(target_localities) * len(SEARCH_TERMS)}", flush=True)

    results = []
    done_keys = set()
    if os.path.exists(OUTPUT_FILE):
        file_date = date.fromtimestamp(os.path.getmtime(OUTPUT_FILE))
        if file_date == date.today():
            try:
                df_ex = pd.read_excel(OUTPUT_FILE)
                results = df_ex.to_dict('records')
                for r in results:
                    done_keys.add(f"{r.get('City','')}|{r.get('Locality','')}|{r.get('Search Term','')}")
                print(f"📂 Resuming — {len(results)} records already saved.", flush=True)
            except: pass
        else:
            print(f"🗓️  Existing {OUTPUT_FILE} is from {file_date}, not today — starting a fresh scrape for this week.", flush=True)

    driver = create_driver()
    total = len(target_localities)

    try:
        for i, loc in enumerate(target_localities):
            locality, city, price = loc['locality'], loc['city'], loc['price']

            if all(f"{city}|{locality}|{term}" in done_keys for term in SEARCH_TERMS):
                print(f"\n⏭️  [{i+1}/{total}] SKIP {locality}, {city} (already done)", flush=True)
                continue

            print(f"\n{'='*65}", flush=True)
            print(f"[{i+1}/{total}] {locality}, {city}  (Rs.{price:,.0f}/sqft)", flush=True)
            print(f"{'='*65}", flush=True)

            ok = set_location(driver, locality, city)
            if not ok:
                for term in SEARCH_TERMS:
                    key = f"{city}|{locality}|{term}"
                    if key not in done_keys:
                        results.append(not_available_row(city, locality, term, "Location Error"))
                        done_keys.add(key)
                continue

            if not is_serviceable(driver):
                print(f"  🚫 NOT SERVICEABLE in {locality}, {city}", flush=True)
                for term in SEARCH_TERMS:
                    key = f"{city}|{locality}|{term}"
                    if key not in done_keys:
                        results.append(not_available_row(city, locality, term, "Not Serviceable"))
                        done_keys.add(key)
            else:
                for term in SEARCH_TERMS:
                    key = f"{city}|{locality}|{term}"
                    if key in done_keys:
                        continue
                    print(f"\n  🛒 Searching: {term}", flush=True)
                    prods = scrape_brand(driver, term, locality, city)
                    if not prods:
                        results.append(not_available_row(city, locality, term))
                    else:
                        results.extend(prods)
                    done_keys.add(key)

            try:
                pd.DataFrame(results).to_excel(OUTPUT_FILE, index=False)
                print(f"\n  💾 Saved {len(results)} total records", flush=True)
            except PermissionError:
                print("  ⚠️  Close the Excel file to allow saving!", flush=True)

    except KeyboardInterrupt:
        print("\n⛔ Stopped by user.", flush=True)
    except Exception as e:
        print(f"\n❌ Fatal error: {e}", flush=True)
        import traceback; traceback.print_exc()
    finally:
        try:
            pd.DataFrame(results).to_excel(OUTPUT_FILE, index=False)
            print(f"\n✅ Final save: {len(results)} records → {OUTPUT_FILE}", flush=True)
        except: pass
        try: driver.quit()
        except: pass

    print("\n" + "="*65, flush=True)
```

Note what changed and why: the per-locality skip check now requires *every* search term to be done, not just the locality itself, so resuming mid-run correctly picks up a locality that only got its brand search done before an interruption. The "Location Error" and "Not Serviceable" branches now write one row per search term (both cases are locality-wide failures — if the location can't be set, or isn't serviceable, that's true for every search term at that locality, so every term gets its own placeholder row, each independently resumable). The success branch loops over `SEARCH_TERMS`, skipping any already in `done_keys`, calling `scrape_brand(driver, term, locality, city)` once per term at the same location (no repeated `set_location` call).

- [ ] **Step 4: Verify the file still parses correctly**

Run: `python -c "import ast; ast.parse(open('scrape_blinkit_goatlife.py', encoding='utf-8').read())"`
Expected: no output (success) — this only confirms syntax validity, not runtime correctness.

- [ ] **Step 5: Manually trace the resume logic by hand**

This scraper has no automated test suite (Selenium-based, requires a real browser and CAPTCHA-solving that only a human can do — this plan does not add tests for it). Before committing, manually trace through this scenario on paper/in your head and confirm the code does what's described:

- Scenario: `SEARCH_TERMS = ["Goat Life", "high protein oats"]`. A run gets partway through today, completing `"Mumbai|Bandra|Goat Life"` but not `"Mumbai|Bandra|high protein oats"` before being interrupted (Ctrl+C or crash). The partial `OUTPUT_FILE` from today is saved with that one row.
- On restart the same day: `file_date == date.today()` is true, so `done_keys` loads and contains `"Mumbai|Bandra|Goat Life"` only (not the second term).
- When the loop reaches the Mumbai/Bandra locality: `all(...)` is `False` (the category term isn't in `done_keys`), so it does NOT skip the locality entirely — good, this is the fix. It re-runs `set_location`, then the inner loop skips `"Goat Life"` (already in `done_keys`) and runs `"high protein oats"` (not yet done).
- Confirm this matches what Step 3's code actually does before moving on. If it doesn't, fix the code, not this description.

- [ ] **Step 6: Commit**

```bash
git add scrape_blinkit_goatlife.py
git commit -m "feat: scrape category search term alongside brand search"
```

Note: this task deliberately does not include a live scraper run against Blinkit — that requires a human to solve CAPTCHAs and takes hours. The user will run it for real when ready; this task's job is to get the code correct via review and hand-tracing.

---

## Task 2: Monitor — config for search terms, filter detect_changes to brand-search rows only

**Files:**
- Modify: `config.json` (add `search_terms` key)
- Modify: `shelf_monitor.py:51-64` (config loading block), `shelf_monitor.py:163-165` (start of `detect_changes`)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Consumes: `config.json`'s new `search_terms.brand` (string) and `search_terms.category` (list of strings).
- Produces: module-level `BRAND_SEARCH_TERM` (str) in `shelf_monitor.py`, alongside the existing `GOAT_KEYWORD`/`GOAT_SKUS` module-level config values, consumed by this task's own change to `detect_changes`. Also produces module-level `CATEGORY_SEARCH_TERMS` (list of str) — loaded now for config completeness, but not consumed by anything in this plan; Task 3's function takes its search term as an explicit parameter instead (matching the existing `generate_dashboard(history_folder, goat_skus, dashboard_output)` pattern of explicit params over module globals). A later workstream that wires `track_category_presence` into `main()` will be the first real consumer of `CATEGORY_SEARCH_TERMS`.
- `detect_changes(df_new, df_old)` keeps its exact existing signature and return shape — this task only changes what it filters to internally.

**Important preliminary fact, already verified — don't rediscover it:** the existing `_row(city, locality, rank, name, price)` helper (`test_shelf_monitor.py:124-126`) does **not** set a `"Search Term"` field at all — it only returns `{"City", "Locality", "Rank", "Product Name", "Selling Price"}`. Every single existing test builds its DataFrames with `_row(...)`. Once `detect_changes` filters on `df["Search Term"]` (this task's whole point), every pre-existing test would break with `KeyError: 'Search Term'` unless `_row` is fixed first. So this task's first step is fixing the shared helper, not writing the new test directly.

- [ ] **Step 1: Update the shared `_row` test helper to include a default Search Term**

Change `test_shelf_monitor.py` lines 124-126 from:

```python
def _row(city, locality, rank, name, price):
    return {"City": city, "Locality": locality, "Rank": rank,
            "Product Name": name, "Selling Price": price}
```

to:

```python
def _row(city, locality, rank, name, price, search_term="Goat Life"):
    return {"City": city, "Locality": locality, "Rank": rank,
            "Product Name": name, "Selling Price": price,
            "Search Term": search_term}
```

`"Goat Life"` as the default matches real scraper output today (every row was always brand-search before this workstream) and matches every existing test's implicit assumption, so this change is additive — it gives every existing test a valid `Search Term` value without changing any of their behavior or requiring any of them to be rewritten.

- [ ] **Step 2: Run the full suite to confirm the helper change alone doesn't break anything**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS — all 27 pre-existing tests still pass. This step exists specifically to catch the `_row` change in isolation, before layering the `Search Term` filtering change on top in Step 4, so if something breaks you know it's the helper, not the filtering logic.

- [ ] **Step 3: Write the failing test**

Add to `test_shelf_monitor.py`:

```python
def test_detect_changes_ignores_category_search_rows():
    # A category-search row for an unrelated product at the same locality
    # must not affect brand-search detection at all — same output with or
    # without it present.
    df_old_brand_only = pd.DataFrame([
        _row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119"),
    ])
    df_new_brand_only = pd.DataFrame([
        _row("Mumbai", "Bandra", 1, "Prustlr Discovery Protein Oats", "449"),
    ])

    category_row_old = _row("Mumbai", "Bandra", 1, "Yogabar High Protein Oats", "199",
                             search_term="high protein oats")
    category_row_new = _row("Mumbai", "Bandra", 1, "Yogabar High Protein Oats", "199",
                             search_term="high protein oats")

    df_old_mixed = pd.concat([df_old_brand_only, pd.DataFrame([category_row_old])], ignore_index=True)
    df_new_mixed = pd.concat([df_new_brand_only, pd.DataFrame([category_row_new])], ignore_index=True)

    changes_brand_only = sm.detect_changes(df_new_brand_only, df_old_brand_only)
    changes_mixed = sm.detect_changes(df_new_mixed, df_old_mixed)

    assert changes_mixed["goat_displaced"] == changes_brand_only["goat_displaced"]
    assert changes_mixed["new_competitors"] == changes_brand_only["new_competitors"]
    assert changes_mixed["gone_competitors"] == changes_brand_only["gone_competitors"]
```

- [ ] **Step 4: Run test to verify it fails**

Run: `pytest test_shelf_monitor.py -v -k ignores_category_search`
Expected: FAIL — without filtering, the category-search row for "Yogabar High Protein Oats" at Mumbai/Bandra rank 1 collides with the brand-search products at the same (city, locality) key space in a way that changes the diff output (e.g., extra entries in `new_competitors`/`gone_competitors` that don't appear in the brand-only comparison).

- [ ] **Step 5: Implement**

Modify `config.json` — add a `search_terms` key. Change from:

```json
{
    "paths": {
        "scrape_folder": "C:\\Users\\singh\\Downloads\\goatlife_shelf_monitor",
        "goatlife_output": "C:\\Users\\singh\\Downloads\\goatlife_shelf_monitor\\blinkit_goatlife_data.xlsx",
        "shelf_history_folder": "C:\\Users\\singh\\Downloads\\goatlife_shelf_monitor\\shelf_history",
        "dashboard_output": "C:\\Users\\singh\\Downloads\\goatlife_shelf_monitor\\shelf_dashboard.html"
    },

    "alert_rules": {
        "price_change_threshold_inr": 20,
        "rank_change_threshold": 1,
        "goat_expected_ranks": [1, 2, 3, 4],
        "goat_brand_keyword": "GOAT Life"
    },

    "goat_skus": [
        "GOAT Life High Protein Overnight Instant Oats Mocha Marvel",
        "GOAT Life High Protein Overnight Instant Oats Choco-Nut Crunch",
        "GOAT Life High Protein Overnight Instant Oats Choco Hazelnut",
        "GOAT Life High Protein Overnight Instant Oats Almond Kulfi"
    ]
}
```

to:

```json
{
    "paths": {
        "scrape_folder": "C:\\Users\\singh\\Downloads\\goatlife_shelf_monitor",
        "goatlife_output": "C:\\Users\\singh\\Downloads\\goatlife_shelf_monitor\\blinkit_goatlife_data.xlsx",
        "shelf_history_folder": "C:\\Users\\singh\\Downloads\\goatlife_shelf_monitor\\shelf_history",
        "dashboard_output": "C:\\Users\\singh\\Downloads\\goatlife_shelf_monitor\\shelf_dashboard.html"
    },

    "alert_rules": {
        "price_change_threshold_inr": 20,
        "rank_change_threshold": 1,
        "goat_expected_ranks": [1, 2, 3, 4],
        "goat_brand_keyword": "GOAT Life"
    },

    "search_terms": {
        "brand": "Goat Life",
        "category": ["high protein oats"]
    },

    "goat_skus": [
        "GOAT Life High Protein Overnight Instant Oats Mocha Marvel",
        "GOAT Life High Protein Overnight Instant Oats Choco-Nut Crunch",
        "GOAT Life High Protein Overnight Instant Oats Choco Hazelnut",
        "GOAT Life High Protein Overnight Instant Oats Almond Kulfi"
    ]
}
```

Also update `config.secrets.example.json`... no — `search_terms` is not sensitive, it stays in `config.json`, not the secrets file. No change needed there.

Modify `shelf_monitor.py`'s config-loading block (lines 51-64) from:

```python
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
cfg = load_config(SCRIPT_DIR)

SCRAPE_FOLDER       = cfg["paths"]["scrape_folder"]
GOATLIFE_OUTPUT     = cfg["paths"]["goatlife_output"]
HISTORY_FOLDER      = cfg["paths"]["shelf_history_folder"]
DASHBOARD_OUTPUT    = cfg["paths"]["dashboard_output"]
GMAIL_SENDER        = cfg["gmail"]["sender_email"]
GMAIL_APP_PASSWORD  = cfg["gmail"]["app_password"]
RECIPIENTS          = cfg["gmail"]["recipients"]
PRICE_THRESHOLD     = cfg["alert_rules"]["price_change_threshold_inr"]
RANK_THRESHOLD      = cfg["alert_rules"]["rank_change_threshold"]
GOAT_KEYWORD        = cfg["alert_rules"]["goat_brand_keyword"]
GOAT_SKUS           = cfg["goat_skus"]
```

to:

```python
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
cfg = load_config(SCRIPT_DIR)

SCRAPE_FOLDER       = cfg["paths"]["scrape_folder"]
GOATLIFE_OUTPUT     = cfg["paths"]["goatlife_output"]
HISTORY_FOLDER      = cfg["paths"]["shelf_history_folder"]
DASHBOARD_OUTPUT    = cfg["paths"]["dashboard_output"]
GMAIL_SENDER        = cfg["gmail"]["sender_email"]
GMAIL_APP_PASSWORD  = cfg["gmail"]["app_password"]
RECIPIENTS          = cfg["gmail"]["recipients"]
PRICE_THRESHOLD     = cfg["alert_rules"]["price_change_threshold_inr"]
RANK_THRESHOLD      = cfg["alert_rules"]["rank_change_threshold"]
GOAT_KEYWORD        = cfg["alert_rules"]["goat_brand_keyword"]
GOAT_SKUS           = cfg["goat_skus"]
BRAND_SEARCH_TERM   = cfg["search_terms"]["brand"]
CATEGORY_SEARCH_TERMS = cfg["search_terms"]["category"]
```

Modify the start of `detect_changes` (lines 163-165) from:

```python
def detect_changes(df_new, df_old):
    snap_new = build_shelf_snapshot(df_new)
    snap_old = build_shelf_snapshot(df_old)
```

to:

```python
def detect_changes(df_new, df_old):
    df_new_brand = df_new[df_new["Search Term"] == BRAND_SEARCH_TERM]
    df_old_brand = df_old[df_old["Search Term"] == BRAND_SEARCH_TERM]
    snap_new = build_shelf_snapshot(df_new_brand)
    snap_old = build_shelf_snapshot(df_old_brand)
```

- [ ] **Step 6: Run test to verify it passes**

Run: `pytest test_shelf_monitor.py -v -k ignores_category_search`
Expected: PASS

- [ ] **Step 7: Run the full suite to confirm no regressions**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS — every pre-existing test must still pass unmodified. Step 1 already gave every test's synthetic data a valid `Search Term` defaulting to `"Goat Life"`, so filtering to `BRAND_SEARCH_TERM == "Goat Life"` should not change any existing test's outcome. If any pre-existing test fails, that's a real regression — fix the filtering logic, don't change the pre-existing test.

- [ ] **Step 8: Commit**

```bash
git add config.json shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: filter detect_changes to brand-search rows only

Adds config.json's search_terms block (brand + category) so the
monitor can tell brand-search rows apart from category-search rows
once the scraper starts collecting both. All existing detection
logic is now explicitly scoped to brand-search data, unchanged in
behavior when only brand-search rows exist."
```

---

## Task 3: Monitor — category-search presence tracking function

**Files:**
- Modify: `shelf_monitor.py` (add new function, placed after `build_shelf_snapshot` and before `detect_changes`)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `track_category_presence(df, category_term, goat_skus) -> dict` — key is `(City, Locality)` tuple, value is `{"present": bool, "best_rank": int | None}`. Not called from `main()`, the email, or the dashboard in this task — a later workstream wires it in.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_track_category_presence_finds_goat_sku():
    df = pd.DataFrame([
        _row("Mumbai", "Bandra", 3, "GOAT Life High Protein Overnight Instant Oats Mocha Marvel", "119",
             search_term="high protein oats"),
        _row("Mumbai", "Bandra", 1, "Yogabar High Protein Oats", "199",
             search_term="high protein oats"),
    ])
    goat_skus = ["GOAT Life High Protein Overnight Instant Oats Mocha Marvel"]

    result = sm.track_category_presence(df, "high protein oats", goat_skus)

    assert result[("Mumbai", "Bandra")]["present"] is True
    assert result[("Mumbai", "Bandra")]["best_rank"] == 3


def test_track_category_presence_reports_absence():
    df = pd.DataFrame([
        _row("Mumbai", "Bandra", 1, "Yogabar High Protein Oats", "199",
             search_term="high protein oats"),
    ])
    goat_skus = ["GOAT Life High Protein Overnight Instant Oats Mocha Marvel"]

    result = sm.track_category_presence(df, "high protein oats", goat_skus)

    assert result[("Mumbai", "Bandra")]["present"] is False
    assert result[("Mumbai", "Bandra")]["best_rank"] is None


def test_track_category_presence_ignores_brand_search_rows():
    # A brand-search row for the same locality must not leak into the
    # category tracking — only rows matching the given category_term count.
    df = pd.DataFrame([
        _row("Mumbai", "Bandra", 1, "GOAT Life High Protein Overnight Instant Oats Mocha Marvel", "119"),
    ])
    # _row's default search_term is "Goat Life" (brand), not the category term,
    # since this row is built without passing search_term explicitly.
    goat_skus = ["GOAT Life High Protein Overnight Instant Oats Mocha Marvel"]

    result = sm.track_category_presence(df, "high protein oats", goat_skus)

    assert ("Mumbai", "Bandra") not in result
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k track_category_presence`
Expected: FAIL — `AttributeError: module 'shelf_monitor' has no attribute 'track_category_presence'` (function doesn't exist yet).

- [ ] **Step 3: Implement**

Add this function to `shelf_monitor.py` immediately after `build_shelf_snapshot` (which ends right before `detect_changes` begins):

```python
def track_category_presence(df, category_term, goat_skus):
    """
    Returns {(City, Locality): {"present": bool, "best_rank": int | None}}
    for the given category search term — whether any GOAT SKU appears at
    all in that locality's results, and if so, its best (lowest) rank.
    Deliberately simpler than build_shelf_snapshot/detect_changes: no
    displacement/intrusion semantics, since GOAT doesn't own any expected
    ranks in a category search the way it does in its own brand search.
    """
    df_cat = df[df["Search Term"] == category_term]
    goat_sku_pattern = "|".join(re.escape(sku) for sku in goat_skus)

    result = {}
    for (city, locality), group in df_cat.groupby(["City", "Locality"]):
        goat_rows = group[group["Product Name"].str.contains(goat_sku_pattern, case=False, na=False)]
        ranks = pd.to_numeric(goat_rows["Rank"], errors="coerce").dropna()
        if len(ranks) > 0:
            result[(city, locality)] = {"present": True, "best_rank": int(ranks.min())}
        else:
            result[(city, locality)] = {"present": False, "best_rank": None}
    return result
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k track_category_presence`
Expected: PASS (3 passed)

- [ ] **Step 5: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS — all tests, including Task 2's, still pass.

- [ ] **Step 6: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: add category-search presence tracking function

track_category_presence() reports whether any GOAT SKU appears (and
at what best rank) per locality for a given category search term.
Not wired into main()/email/dashboard yet — defines the data shape
for a later workstream to consume."
```

---

## Final verification

- [ ] Run `pytest test_shelf_monitor.py -v` once more — expect all tests passing (pre-existing suite plus the new tests from Tasks 2 and 3).
- [ ] Confirm `python -c "import ast; ast.parse(open('scrape_blinkit_goatlife.py', encoding='utf-8').read())"` still succeeds after Task 1's changes.
- [ ] Re-read Task 1's Step 5 hand-trace once more against the final committed code, since Task 1 has no automated test to catch a regression introduced by later tasks touching the same file (none do, but confirm).
- [ ] Do not run the live scraper end-to-end as part of this plan — that's the user's call, on their own schedule, since it needs a human for CAPTCHA-solving and takes hours.
