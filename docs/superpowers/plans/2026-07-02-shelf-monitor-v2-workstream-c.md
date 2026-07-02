# Shelf Monitor V2 — Workstream C: Multi-Page Dashboard + Email Redesign — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the single-page, chart-only dashboard with a 4-page static dashboard (Overview/Alerts/Trends/Locality Detail) sharing a nav bar, and add a prioritized narrative summary to both the email and the new Overview page — all from three new, independently-testable functions plus a restructured `generate_dashboard()`.

**Architecture:** Everything stays in `shelf_monitor.py` (matching this project's established single-file pattern through Workstreams A and B — no new module, to avoid introducing circular-import risk between dashboard generation and `detect_changes()`). Three new pure/near-pure functions (`generate_narrative_summary`, `historical_recurrence`, `select_watched_competitors`) are built and tested standalone first, then `generate_dashboard()` is restructured into an orchestrator that calls four page-generator functions, each writing its own HTML file into the same directory, sharing a common CSS block and nav-bar helper to avoid duplicating markup four times.

**Tech Stack:** Python, pandas, Chart.js (client-side, unchanged), pytest.

## Global Constraints

- No server, no per-locality file generation. All four pages are static HTML files in the same directory as the existing `DASHBOARD_OUTPUT` config path.
- The Overview page keeps the existing filename/config path (`shelf_dashboard.html`) — it's the "landing page," same name as today so nothing that already points at it breaks.
- `generate_narrative_summary(changes)` is the single source of truth for narrative text — both `build_email_html` and the Overview page call it, never duplicate its logic.
- `historical_recurrence` counts **presence in each week's raw snapshot**, not `detect_changes` transition events — a product sitting in the intrusion zone for 3 consecutive weeks must count as 3, not 1 (transition-only detection would only fire once, on entry).
- Locality Detail uses a client-side City → Locality cascading filter against embedded JSON — no "State" filter layer, no per-locality file generation. It must show each locality's ICP context (`icp_score`/`icp_verdict`/`gtm_action` from `load_locality_value`, Workstream B) — this is Workstream B's first real consumer of that data, and `load_locality_value`'s numpy scalar types and possible `NaN` values must be coerced to native Python types (or `None`) before any `json.dumps` call, or serialization will raise/corrupt the page.
- Every existing test in `test_shelf_monitor.py` must still pass. `detect_changes()` itself is not modified by this workstream — only consumed.

---

## Task 1: `generate_narrative_summary()` + wire into the email

**Files:**
- Modify: `shelf_monitor.py` (add new function before `build_email_html`; modify `build_email_html`)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `generate_narrative_summary(changes) -> list[str]` — 1-4 plain-language sentences. Consumed by this task's own email wiring and by Task 4's Overview page.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_generate_narrative_summary_all_clear():
    changes = {
        "goat_displaced": [], "rank_intrusions": [], "gone_competitors": [],
    }
    result = sm.generate_narrative_summary(changes)
    assert len(result) == 1
    assert "holds ranks 1" in result[0]


def test_generate_narrative_summary_prioritizes_by_icp_score():
    changes = {
        "goat_displaced": [],
        "rank_intrusions": [
            {"city": "Bangalore", "locality": "BTM Layout", "rank": 3,
             "intruder": "Prustlr Discovery Protein Oats",
             "locality_value": {"icp_score": 74.7, "icp_verdict": "GO", "gtm_action": "PUSH-NOW"}},
            {"city": "Mumbai", "locality": "Andheri", "rank": 2,
             "intruder": "Yoga Bar Golden Oats",
             "locality_value": {"icp_score": 22.0, "icp_verdict": "WAIT", "gtm_action": "HOLD"}},
        ],
        "gone_competitors": [],
    }
    result = sm.generate_narrative_summary(changes)
    assert "Prustlr" in result[0]
    assert "Bangalore" in result[0]
    assert "GO" in result[0]


def test_generate_narrative_summary_missing_locality_value_is_lowest_priority():
    changes = {
        "goat_displaced": [],
        "rank_intrusions": [
            {"city": "Bangalore", "locality": "BTM Layout", "rank": 3,
             "intruder": "Prustlr Discovery Protein Oats", "locality_value": None},
            {"city": "Mumbai", "locality": "Andheri", "rank": 2,
             "intruder": "Yoga Bar Golden Oats",
             "locality_value": {"icp_score": 22.0, "icp_verdict": "WAIT", "gtm_action": "HOLD"}},
        ],
        "gone_competitors": [],
    }
    result = sm.generate_narrative_summary(changes)
    # Yoga Bar has a real (if low) icp_score; Prustlr's is missing (-1) —
    # Yoga Bar must win the lead sentence despite Prustlr appearing first
    # in the list.
    assert "Yoga Bar" in result[0]


def test_generate_narrative_summary_includes_other_count():
    changes = {
        "goat_displaced": [
            {"city": "Delhi", "locality": "CP", "rank": 2, "was": "GOAT Life Mocha Marvel",
             "now": "Still listed, now rank 6", "locality_value": {"icp_score": 90.0, "icp_verdict": "GO", "gtm_action": "PUSH-NOW"}},
        ],
        "rank_intrusions": [
            {"city": "Bangalore", "locality": "BTM Layout", "rank": 3,
             "intruder": "Prustlr Discovery Protein Oats",
             "locality_value": {"icp_score": 74.7, "icp_verdict": "GO", "gtm_action": "PUSH-NOW"}},
        ],
        "gone_competitors": [],
    }
    result = sm.generate_narrative_summary(changes)
    assert len(result) == 2
    assert "1 other change" in result[1]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k generate_narrative_summary`
Expected: FAIL — `AttributeError: module 'shelf_monitor' has no attribute 'generate_narrative_summary'`.

- [ ] **Step 3: Implement**

Add this function to `shelf_monitor.py` directly before `build_email_html`:

```python
def generate_narrative_summary(changes):
    """
    Returns a list of 1-4 plain-language sentence strings summarizing this
    week's most significant events. Prioritizes goat_displaced and
    rank_intrusions entries by their locality_value's icp_score (missing/
    None locality_value is always lowest priority — an unscored locality
    must never outrank a confirmed high-value one). Ties broken by how
    often that product name recurs across this week's threat entries.
    Falls back to a single all-clear sentence when nothing significant
    happened.
    """
    goat_gone = [g for g in changes["gone_competitors"] if g["is_goat"]]
    threats = list(changes["goat_displaced"]) + list(changes["rank_intrusions"])

    if not threats and not goat_gone:
        return ["✅ GOAT Life holds ranks 1–4 across all monitored localities. No competitor has moved into your shelf space this week."]

    def product_name_of(entry):
        return entry.get("was") or entry.get("intruder") or ""

    def icp_score_of(entry):
        lv = entry.get("locality_value")
        if lv and lv.get("icp_score") is not None:
            return lv["icp_score"]
        return -1

    name_counts = {}
    for e in threats:
        name_counts[product_name_of(e)] = name_counts.get(product_name_of(e), 0) + 1

    sentences = []
    lead = None
    if threats:
        lead = max(threats, key=lambda e: (icp_score_of(e), name_counts[product_name_of(e)]))
        product = product_name_of(lead)
        city = lead["city"]
        lv = lead.get("locality_value")
        verdict_note = f" — a {lv['icp_verdict']} locality" if lv and lv.get("icp_verdict") else ""
        if "intruder" in lead:
            sentences.append(f"{product[:40]} intruded into GOAT Life's shelf space in {city}{verdict_note} this week.")
        else:
            sentences.append(f"GOAT Life lost shelf position for {product[:40]} in {city}{verdict_note} this week.")

    other_count = len(threats) + len(goat_gone) - (1 if lead is not None else 0)
    if other_count > 0:
        sentences.append(f"{other_count} other change{'s' if other_count != 1 else ''} detected this week — see Alerts for details.")

    return sentences
```

Modify `build_email_html` to render this near the top, between the severity banner and the stat cards. Change:

```python
  <div class="severity">{severity}</div>

  <div class="section">
    <div class="stat-row">
```

to:

```python
  <div class="severity">{severity}</div>

  <div class="section">
    <p style="font-size:14px; line-height:1.6; margin:0 0 12px 0;">{narrative_html}</p>
  </div>

  <div class="section">
    <div class="stat-row">
```

And add the narrative computation near the top of `build_email_html` (immediately after the existing `severity = ...` block, before the `html = f"""..."""` starts):

```python
    narrative_html = "<br>".join(generate_narrative_summary(changes))
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k generate_narrative_summary`
Expected: PASS (4 passed)

- [ ] **Step 5: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS — confirm no existing `build_email_html` test asserts on exact full-HTML equality (they check for specific substrings), so inserting the narrative paragraph doesn't break them.

- [ ] **Step 6: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: add narrative summary, prioritized by locality ICP score, to email"
```

---

## Task 2: `historical_recurrence()`

**Files:**
- Modify: `shelf_monitor.py` (add new function near `_filter_to_brand_search`)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `historical_recurrence(history_folder, city, locality, product, event_type, weeks=4) -> int`. `event_type` is `"rank_intrusions"` or `"goat_displaced"`.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_historical_recurrence_returns_zero_with_insufficient_history(tmp_path):
    history = tmp_path / "hist"
    history.mkdir()
    pd.DataFrame([_row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119")]).to_excel(
        history / "2026-07-01.xlsx", index=False)

    result = sm.historical_recurrence(str(history), "Mumbai", "Bandra",
                                       "Prustlr Discovery Protein Oats", "rank_intrusions")
    assert result == 0


def test_historical_recurrence_counts_consecutive_intrusion_weeks(tmp_path):
    history = tmp_path / "hist"
    history.mkdir()
    # Week 1: Prustlr not in the zone. Weeks 2-4: Prustlr sits at rank 3
    # every week — a real 3-week-running intrusion, not a fresh one each time.
    pd.DataFrame([
        _row("Mumbai", "Bandra", 3, "GOAT Life Choco Hazelnut", "69"),
        _row("Mumbai", "Bandra", 5, "Prustlr Discovery Protein Oats", "449"),
    ]).to_excel(history / "2026-06-24.xlsx", index=False)
    for date in ["2026-07-01", "2026-07-08", "2026-07-15"]:
        pd.DataFrame([
            _row("Mumbai", "Bandra", 3, "Prustlr Discovery Protein Oats", "449"),
        ]).to_excel(history / f"{date}.xlsx", index=False)

    result = sm.historical_recurrence(str(history), "Mumbai", "Bandra",
                                       "Prustlr Discovery Protein Oats", "rank_intrusions", weeks=4)
    assert result == 3


def test_historical_recurrence_counts_consecutive_displaced_weeks(tmp_path):
    history = tmp_path / "hist"
    history.mkdir()
    # Week 1: GOAT Mocha Marvel is at rank 1. Weeks 2-3: it's missing
    # entirely from this locality — still displaced both weeks.
    pd.DataFrame([_row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119")]).to_excel(
        history / "2026-07-01.xlsx", index=False)
    pd.DataFrame([_row("Mumbai", "Bandra", 1, "Prustlr Discovery Protein Oats", "449")]).to_excel(
        history / "2026-07-08.xlsx", index=False)
    pd.DataFrame([_row("Mumbai", "Bandra", 1, "Prustlr Discovery Protein Oats", "449")]).to_excel(
        history / "2026-07-15.xlsx", index=False)

    result = sm.historical_recurrence(str(history), "Mumbai", "Bandra",
                                       "GOAT Life Mocha Marvel", "goat_displaced", weeks=3)
    assert result == 2
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k historical_recurrence`
Expected: FAIL — `AttributeError: module 'shelf_monitor' has no attribute 'historical_recurrence'`.

- [ ] **Step 3: Implement**

Add this function to `shelf_monitor.py` directly after `_filter_to_brand_search`:

```python
def historical_recurrence(history_folder, city, locality, product, event_type, weeks=4):
    """
    Counts how many of the last `weeks` archived weeks show the given
    condition holding true for (city, locality, product) — checked against
    each week's raw snapshot directly, not detect_changes()'s transition
    events (which only fire once, on entry, and would undercount a
    persisting condition to 1).
      - event_type="rank_intrusions": product present at ranks 1-4
      - event_type="goat_displaced": product NOT present at ranks 1-4
        (i.e. still displaced that week)
    Returns 0 if fewer than 2 archived files exist in the lookback window.
    """
    pattern = os.path.join(history_folder, "*.xlsx")
    files = sorted(glob.glob(pattern))[-weeks:]
    if len(files) < 2:
        return 0

    count = 0
    for fpath in files:
        try:
            df = pd.read_excel(fpath)
        except Exception:
            continue
        df_brand = _filter_to_brand_search(df, "history")
        snap = build_shelf_snapshot(df_brand)
        entry = snap.get((city, locality, product))
        if event_type == "rank_intrusions":
            if entry is not None and entry["rank"] in [1, 2, 3, 4]:
                count += 1
        elif event_type == "goat_displaced":
            if entry is None or entry["rank"] not in [1, 2, 3, 4]:
                count += 1
    return count
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k historical_recurrence`
Expected: PASS (3 passed)

- [ ] **Step 5: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: add historical_recurrence, counting weekly presence not transition events"
```

---

## Task 3: `select_watched_competitors()`

**Files:**
- Modify: `shelf_monitor.py` (add new function near `historical_recurrence`)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `select_watched_competitors(history_folder, goat_skus, top_n=3) -> list[str]` — product names, most frequent first.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_select_watched_competitors_ranks_by_frequency(tmp_path):
    history = tmp_path / "hist"
    history.mkdir()
    for date in ["2026-07-01", "2026-07-08", "2026-07-15"]:
        rows = [
            _row("Mumbai", "Bandra", 5, "Prustlr Discovery Protein Oats", "449"),
            _row("Delhi", "CP", 6, "Prustlr Discovery Protein Oats", "449"),
        ]
        pd.DataFrame(rows).to_excel(history / f"{date}.xlsx", index=False)
    # Yoga Bar only appears once
    pd.DataFrame([_row("Mumbai", "Bandra", 7, "Yoga Bar Golden Oats", "98")]).to_excel(
        history / "2026-07-22.xlsx", index=False)

    result = sm.select_watched_competitors(str(history), ["GOAT Life High Protein Overnight Instant Oats Mocha Marvel"], top_n=2)

    assert result[0] == "Prustlr Discovery Protein Oats"
    assert "Yoga Bar Golden Oats" in result


def test_select_watched_competitors_excludes_goat_skus(tmp_path):
    history = tmp_path / "hist"
    history.mkdir()
    pd.DataFrame([
        _row("Mumbai", "Bandra", 1, "GOAT Life High Protein Overnight Instant Oats Mocha Marvel", "119"),
        _row("Mumbai", "Bandra", 5, "Prustlr Discovery Protein Oats", "449"),
    ]).to_excel(history / "2026-07-01.xlsx", index=False)

    result = sm.select_watched_competitors(
        str(history), ["GOAT Life High Protein Overnight Instant Oats Mocha Marvel"], top_n=5)

    assert "GOAT Life High Protein Overnight Instant Oats Mocha Marvel" not in result
    assert result == ["Prustlr Discovery Protein Oats"]


def test_select_watched_competitors_respects_top_n(tmp_path):
    history = tmp_path / "hist"
    history.mkdir()
    pd.DataFrame([
        _row("Mumbai", "Bandra", 5, "Prustlr Discovery Protein Oats", "449"),
        _row("Mumbai", "Bandra", 6, "Yoga Bar Golden Oats", "98"),
        _row("Mumbai", "Bandra", 7, "Quaker Rolled Oats", "86"),
        _row("Mumbai", "Bandra", 8, "Saffola Masala Oats", "199"),
    ]).to_excel(history / "2026-07-01.xlsx", index=False)

    result = sm.select_watched_competitors(str(history), [], top_n=2)

    assert len(result) == 2
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k select_watched_competitors`
Expected: FAIL — `AttributeError: module 'shelf_monitor' has no attribute 'select_watched_competitors'`.

- [ ] **Step 3: Implement**

Add this function to `shelf_monitor.py` directly after `historical_recurrence`:

```python
def select_watched_competitors(history_folder, goat_skus, top_n=3):
    """
    Returns the top_n non-GOAT product names appearing most frequently
    across all archived history files (brand-search rows only), for
    plotting alongside GOAT's own SKUs on the trend chart. Recomputed
    fresh each run so the watched set adapts as competitors gain or lose
    shelf presence.
    """
    pattern = os.path.join(history_folder, "*.xlsx")
    files = sorted(glob.glob(pattern))
    if not files:
        return []

    goat_sku_pattern = "|".join(re.escape(sku) for sku in goat_skus) if goat_skus else ""
    counts = {}
    for fpath in files:
        try:
            df = pd.read_excel(fpath)
        except Exception:
            continue
        df_brand = _filter_to_brand_search(df, "history")
        is_goat_mask = (
            df_brand["Product Name"].str.contains(goat_sku_pattern, na=False, case=False)
            if goat_sku_pattern else pd.Series(False, index=df_brand.index)
        )
        placeholder_mask = df_brand["Product Name"].isin(
            ["N/A", "Not Available", "Location Error", "Not Serviceable"])
        non_goat = df_brand[~is_goat_mask & ~placeholder_mask]
        for name in non_goat["Product Name"]:
            counts[name] = counts.get(name, 0) + 1

    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    return [name for name, _ in ranked[:top_n]]
```

Note: `goat_sku_pattern = ""` (empty `goat_skus` list) is handled explicitly with a `pd.Series(False, ...)` mask instead of letting `str.contains("")` match every row — this avoids the same empty-pattern-matches-everything trap noted as a latent risk elsewhere in this codebase (`track_category_presence`'s Workstream A review).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k select_watched_competitors`
Expected: PASS (3 passed)

- [ ] **Step 5: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: add select_watched_competitors for trend-chart competitor context"
```

---

## Task 4: Shared dashboard shell + restructured orchestrator + Overview page

**Files:**
- Modify: `shelf_monitor.py` (replace `generate_dashboard` entirely with a shared shell, an orchestrator, and the Overview page generator; Alerts/Trends/Locality page bodies are stubbed as "not enough history yet" placeholders in this task, filled in by Tasks 5-7)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `_dashboard_output_paths(dashboard_output) -> dict` — `{"overview": ..., "alerts": ..., "trends": ..., "locality": ...}`, all siblings in the same directory as `dashboard_output`.
- Produces: `_dashboard_nav_bar(active_page) -> str` — HTML nav bar, `active_page` one of `"Overview"`, `"Alerts"`, `"Trends"`, `"Locality Detail"`.
- Produces: `_dashboard_page_shell(title, active_page, body_html, extra_head="") -> str` — full HTML document wrapping `body_html` in the shared CSS/nav bar.
- Produces: `generate_dashboard(history_folder, goat_skus, dashboard_output)` — same signature as before, now an orchestrator. Calls `_generate_overview_page(...)` (this task), and calls three stub functions `_generate_alerts_page`, `_generate_trends_page`, `_generate_locality_page` (each writing a minimal "coming soon" page in this task — Tasks 5-7 replace the stub bodies, not the call sites).
- Consumes: `generate_narrative_summary` (Task 1).

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_dashboard_nav_bar_marks_active_page():
    html = sm._dashboard_nav_bar("Alerts")
    assert 'class="nav-active"' in html
    assert "Alerts" in html
    assert "shelf_dashboard_alerts.html" in html


def test_dashboard_output_paths_are_siblings(tmp_path):
    dashboard_output = str(tmp_path / "shelf_dashboard.html")
    paths = sm._dashboard_output_paths(dashboard_output)
    assert paths["overview"] == dashboard_output
    assert paths["alerts"] == str(tmp_path / "shelf_dashboard_alerts.html")
    assert paths["trends"] == str(tmp_path / "shelf_dashboard_trends.html")
    assert paths["locality"] == str(tmp_path / "shelf_dashboard_locality.html")


def test_generate_dashboard_writes_all_four_pages(tmp_path):
    history = tmp_path / "hist"
    history.mkdir()
    pd.DataFrame([
        _row("Mumbai", "Bandra", 1, "GOAT Life High Protein Overnight Instant Oats Mocha Marvel", "119"),
    ]).to_excel(history / "2026-07-01.xlsx", index=False)

    dashboard_output = str(tmp_path / "shelf_dashboard.html")
    goat_skus = ["GOAT Life High Protein Overnight Instant Oats Mocha Marvel"]
    sm.generate_dashboard(str(history), goat_skus, dashboard_output)

    assert (tmp_path / "shelf_dashboard.html").exists()
    assert (tmp_path / "shelf_dashboard_alerts.html").exists()
    assert (tmp_path / "shelf_dashboard_trends.html").exists()
    assert (tmp_path / "shelf_dashboard_locality.html").exists()


def test_overview_page_includes_narrative_and_nav():
    history_files_present = True  # documents intent; actual check is via generate_dashboard below
    import tempfile
    with tempfile.TemporaryDirectory() as tmpdir:
        history = os.path.join(tmpdir, "hist")
        os.makedirs(history)
        pd.DataFrame([
            _row("Mumbai", "Bandra", 1, "GOAT Life High Protein Overnight Instant Oats Mocha Marvel", "119"),
        ]).to_excel(os.path.join(history, "2026-07-01.xlsx"), index=False)

        dashboard_output = os.path.join(tmpdir, "shelf_dashboard.html")
        goat_skus = ["GOAT Life High Protein Overnight Instant Oats Mocha Marvel"]
        sm.generate_dashboard(history, goat_skus, dashboard_output)

        html = open(dashboard_output, encoding="utf-8").read()
        assert "navbar" in html
        assert "holds ranks 1" in html  # all-clear narrative, since only 1 week of history exists (no comparison possible)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k "dashboard_nav_bar or dashboard_output_paths or generate_dashboard_writes_all_four or overview_page_includes"`
Expected: FAIL — `_dashboard_nav_bar`/`_dashboard_output_paths` don't exist yet (`AttributeError`); `generate_dashboard` still only writes one file.

- [ ] **Step 3: Implement**

Replace `generate_dashboard` (currently `shelf_monitor.py:581-743`, from `def generate_dashboard(...)` through its closing `logging.info(f"✅ Dashboard → {dashboard_output}")`) entirely with the following. This is a full replacement, not an incremental diff — read the current function once to confirm its exact bounds before deleting it, then insert everything below in its place:

```python
DASHBOARD_CSS = """
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: #0d0d0d; color: #f5f5f0; font-family: Arial, sans-serif; padding: 32px; }
  h1 { font-size: 24px; margin-bottom: 4px; }
  .sub { color: #888; font-size: 13px; margin-bottom: 24px; }
  .navbar { display: flex; gap: 4px; margin-bottom: 24px; border-bottom: 1px solid #333; padding-bottom: 12px; }
  .navbar a { color: #888; text-decoration: none; padding: 8px 16px; font-size: 13px; text-transform: uppercase; letter-spacing: 0.05em; }
  .navbar a.nav-active { color: #e8652a; font-weight: bold; }
  .cards { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin-bottom: 32px; }
  .card { background: #1a1a1a; padding: 20px; border: 1px solid #333; }
  .card .num { font-size: 36px; font-weight: bold; color: #e8652a; }
  .card .lbl { font-size: 12px; color: #888; margin-top: 4px; }
  .chart-box { background: #1a1a1a; padding: 24px; border: 1px solid #333; margin-bottom: 24px; }
  .chart-box h2 { font-size: 14px; color: #aaa; margin-bottom: 16px; text-transform: uppercase; letter-spacing: 0.1em; }
  .note { color: #666; font-size: 12px; margin-top: 8px; }
  .chart-container { position: relative; width: 100%; height: 300px; }
  .narrative { background: #1a1a1a; padding: 20px 24px; border: 1px solid #333; margin-bottom: 24px; font-size: 15px; line-height: 1.6; }
  .severity-banner { padding: 16px 24px; font-size: 16px; font-weight: bold; margin-bottom: 24px; }
  .alert-list { background: #1a1a1a; padding: 20px 24px; border: 1px solid #333; margin-bottom: 16px; }
  .alert-list h2 { font-size: 14px; color: #aaa; margin-bottom: 12px; text-transform: uppercase; letter-spacing: 0.1em; }
  .alert-row { border-left: 3px solid #e53e3e; padding: 10px 14px; margin-bottom: 8px; font-size: 13px; background: #241414; }
  .alert-row.warn { border-left-color: #d69e2e; background: #241f14; }
  .alert-meta { color: #888; font-size: 11px; margin-top: 4px; }
  select { background: #1a1a1a; color: #f5f5f0; border: 1px solid #333; padding: 8px 12px; font-size: 13px; margin-right: 12px; }
  .locality-detail { background: #1a1a1a; padding: 20px 24px; border: 1px solid #333; margin-top: 16px; }
  .placeholder-note { color: #666; font-size: 13px; padding: 40px; text-align: center; }
"""


def _dashboard_output_paths(dashboard_output):
    """
    Given the configured Overview page path, returns a dict of all four
    page paths, siblings in the same directory.
    """
    base_dir = os.path.dirname(dashboard_output)
    return {
        "overview": dashboard_output,
        "alerts": os.path.join(base_dir, "shelf_dashboard_alerts.html"),
        "trends": os.path.join(base_dir, "shelf_dashboard_trends.html"),
        "locality": os.path.join(base_dir, "shelf_dashboard_locality.html"),
    }


def _dashboard_nav_bar(active_page):
    """Returns the shared nav bar HTML, highlighting the active page."""
    pages = [
        ("Overview", "shelf_dashboard.html"),
        ("Alerts", "shelf_dashboard_alerts.html"),
        ("Trends", "shelf_dashboard_trends.html"),
        ("Locality Detail", "shelf_dashboard_locality.html"),
    ]
    links = []
    for label, filename in pages:
        cls = ' class="nav-active"' if label == active_page else ""
        links.append(f'<a{cls} href="{filename}">{label}</a>')
    return f'<div class="navbar">{"".join(links)}</div>'


def _dashboard_page_shell(title, active_page, body_html, extra_head=""):
    """Wraps body_html in the shared page shell: doctype, CSS, title, nav bar."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>GOAT Life — {title}</title>
{extra_head}
<style>
{DASHBOARD_CSS}
</style>
</head>
<body>
<h1>🐐 GOAT Life — Blinkit Shelf Monitor</h1>
{_dashboard_nav_bar(active_page)}
{body_html}
</body>
</html>
"""


def _generate_overview_page(latest_df, latest_week, num_weeks, goat_skus, changes, old_date, output_path):
    goat_sku_pattern = "|".join(re.escape(sku) for sku in goat_skus)
    total_localities = latest_df["Locality"].nunique() if "Locality" in latest_df.columns else "N/A"
    goat_rows = latest_df[latest_df["Product Name"].str.contains("GOAT Life", na=False)]
    cities_live = goat_rows["City"].nunique() if len(goat_rows) > 0 else 0
    rank1_rows = latest_df[
        latest_df["Product Name"].str.contains(goat_sku_pattern, na=False, case=False) &
        (pd.to_numeric(latest_df["Rank"], errors="coerce") == 1)
    ]
    rank1_count = len(rank1_rows)

    if changes is not None:
        narrative_html = "<br>".join(generate_narrative_summary(changes))
        goat_gone_count = len([g for g in changes["gone_competitors"] if g["is_goat"]])
        total_displaced = len(changes["goat_displaced"]) + goat_gone_count
        severity = "🟢 ALL CLEAR" if total_displaced == 0 else "🔴 GOAT LIFE SHELF DISRUPTED"
        severity_bg = "#2d1414" if "🔴" in severity else "#142d1a"
        severity_html = f'<div class="severity-banner" style="background:{severity_bg}">{severity}</div>'
    else:
        narrative_html = "First week of tracking — need a second week of history before comparisons start."
        severity_html = ""

    body_html = f"""
<div class="sub">Last updated: {latest_week} &nbsp;|&nbsp; Tracking brand search "Goat Life" &nbsp;|&nbsp; {num_weeks} weeks of history</div>
{severity_html}
<div class="narrative">{narrative_html}</div>
<div class="cards">
  <div class="card">
    <div class="num">{rank1_count}</div>
    <div class="lbl">Localities where a GOAT Life SKU is #1 this week</div>
  </div>
  <div class="card">
    <div class="num">{cities_live}</div>
    <div class="lbl">Cities with GOAT Life on shelf ({latest_week})</div>
  </div>
  <div class="card">
    <div class="num">{total_localities}</div>
    <div class="lbl">Localities monitored per week</div>
  </div>
  <div class="card">
    <div class="num">{num_weeks}</div>
    <div class="lbl">Weeks of shelf history</div>
  </div>
</div>
"""
    html = _dashboard_page_shell("Overview", "Overview", body_html)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)


def _generate_alerts_page(changes, history_folder, latest_week, old_date, output_path):
    # Stub in this task — Task 5 replaces this body with the real alert list.
    body_html = f"""
<div class="sub">Alerts for {latest_week}</div>
<div class="placeholder-note">Alerts page — coming in a later task.</div>
"""
    html = _dashboard_page_shell("Alerts", "Alerts", body_html)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)


def _generate_trends_page(files, goat_skus, history_folder, output_path):
    # Stub in this task — Task 6 replaces this body with the real trend chart.
    body_html = """
<div class="sub">Trends</div>
<div class="placeholder-note">Trends page — coming in a later task.</div>
"""
    html = _dashboard_page_shell("Trends", "Trends", body_html)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)


def _generate_locality_page(latest_df, latest_week, history_folder, output_path):
    # Stub in this task — Task 7 replaces this body with the real locality picker.
    body_html = f"""
<div class="sub">Locality Detail for {latest_week}</div>
<div class="placeholder-note">Locality Detail page — coming in a later task.</div>
"""
    html = _dashboard_page_shell("Locality Detail", "Locality Detail", body_html)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)


def generate_dashboard(history_folder, goat_skus, dashboard_output):
    pattern = os.path.join(history_folder, "*.xlsx")
    files = sorted(glob.glob(pattern))

    if not files:
        logging.warning("⚠️  No history files found for dashboard.")
        return

    paths = _dashboard_output_paths(dashboard_output)

    try:
        latest_df_raw = pd.read_excel(files[-1])
    except Exception:
        logging.exception(f"Failed to read history file for dashboard: {files[-1]}")
        raise
    latest_df = _filter_to_brand_search(latest_df_raw, "latest")
    latest_week = os.path.basename(files[-1]).replace(".xlsx", "")

    changes = None
    old_date = None
    if len(files) >= 2:
        try:
            df_new = pd.read_excel(files[-1])
            df_old = pd.read_excel(files[-2])
        except Exception:
            logging.exception("Failed to read history files for dashboard changes")
            raise
        changes = detect_changes(df_new, df_old)
        old_date = os.path.basename(files[-2]).replace(".xlsx", "")

    _generate_overview_page(latest_df, latest_week, len(files), goat_skus, changes, old_date, paths["overview"])
    _generate_alerts_page(changes, history_folder, latest_week, old_date, paths["alerts"])
    _generate_trends_page(files, goat_skus, history_folder, paths["trends"])
    _generate_locality_page(latest_df, latest_week, history_folder, paths["locality"])

    logging.info(f"✅ Dashboard → {paths['overview']} (+ Alerts, Trends, Locality Detail)")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k "dashboard_nav_bar or dashboard_output_paths or generate_dashboard_writes_all_four or overview_page_includes"`
Expected: PASS (4 passed)

- [ ] **Step 5: Update the one pre-existing test whose target content just moved pages**

Two pre-existing tests read `dashboard_path` (the Overview page, `shelf_monitor.py`'s `dashboard_output` parameter) and must be checked individually:

- `test_dashboard_rank1_card_counts_any_goat_sku` (currently `test_shelf_monitor.py:286-306`) checks the rank-1 stat card, which is still correctly on the Overview page under this task's `_generate_overview_page`. **Do not modify this test** — it must pass unmodified.
- `test_dashboard_sku_matching_does_not_misattribute_unrelated_products` (currently `test_shelf_monitor.py:265-283`) asserts `'"data":[1.0]' in html.replace(" ", "")` against `dashboard_path` — this is trend-chart JSON, which this task moves off the Overview page entirely (onto the not-yet-built Trends page). Leaving this test unmodified would make it fail at this task's commit boundary, which violates this plan's "every existing test must still pass" constraint at every task, not just at the end. Read the test's current exact content first (it may have shifted slightly), then replace its final three lines:

```python
    html = dashboard_path.read_text(encoding="utf-8")
    # The average rank for "Almond Kulfi" should be exactly 1 (only the GOAT
    # product), not averaged with the unrelated rank-9 "Kulfi" drink mix.
    assert '"data":[1.0]' in html.replace(" ", "")
```

with:

```python
    trends_path = dashboard_path.parent / "shelf_dashboard_trends.html"
    # The real chart data assertion moves to Task 6, which builds the real
    # Trends page — this task only needs to confirm the Trends page exists
    # as a sibling file (the chart itself is a stub here).
    assert trends_path.exists()
```

This preserves the test's structural intent (a Trends page exists as a sibling of the Overview page) without asserting on chart content the Trends page doesn't build until Task 6. Task 6 adds a new, separate test with the real `'"data":[1.0]'`-equivalent assertion against the actual Trends page.

- [ ] **Step 6: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS — all pre-existing tests, including both dashboard tests handled above, plus this task's 4 new tests.

- [ ] **Step 7: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: restructure dashboard into 4 pages (Overview live, Alerts/Trends/Locality stubbed)

Overview page now shows the narrative summary, severity banner, and
stat cards behind a shared nav bar. Alerts/Trends/Locality Detail are
placeholder pages in this commit, replaced by Tasks 5-7."
```

---

## Task 5: Alerts page

**Files:**
- Modify: `shelf_monitor.py` (replace `_generate_alerts_page`'s stub body)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Consumes: `historical_recurrence` (Task 2), `changes` dict shape from `detect_changes` (unchanged).
- Modifies: `_generate_alerts_page(changes, history_folder, latest_week, old_date, output_path)` — same signature, real body.

- [ ] **Step 1: Write the failing test**

Add to `test_shelf_monitor.py`:

```python
def test_alerts_page_shows_displacement_and_intrusion_with_recurrence(tmp_path):
    history = tmp_path / "hist"
    history.mkdir()
    pd.DataFrame([
        _row("Bangalore", "BTM Layout", 3, "Prustlr Discovery Protein Oats", "449"),
    ]).to_excel(history / "2026-06-24.xlsx", index=False)
    pd.DataFrame([
        _row("Bangalore", "BTM Layout", 3, "Prustlr Discovery Protein Oats", "449"),
    ]).to_excel(history / "2026-07-01.xlsx", index=False)

    changes = {
        "goat_displaced": [],
        "rank_intrusions": [
            {"city": "Bangalore", "locality": "BTM Layout", "rank": 3,
             "intruder": "Prustlr Discovery Protein Oats",
             "locality_value": {"icp_score": 74.7, "icp_verdict": "GO", "gtm_action": "PUSH-NOW"}},
        ],
        "goat_recovered": [], "rank_intrusion_localities": {}, "rank_moved": [],
        "new_competitors": [], "gone_competitors": [], "price_changes": [],
        "goat_displaced_localities": {},
    }

    output_path = str(tmp_path / "alerts.html")
    sm._generate_alerts_page(changes, str(history), "2026-07-01", "2026-06-24", output_path)

    html = open(output_path, encoding="utf-8").read()
    assert "Prustlr Discovery Protein Oats" in html
    assert "GO" in html  # icp_verdict shown
    assert "2" in html  # recurrence count: present in both 2026-06-24 and 2026-07-01


def test_alerts_page_handles_no_history_yet(tmp_path):
    output_path = str(tmp_path / "alerts.html")
    sm._generate_alerts_page(None, str(tmp_path), "2026-07-01", None, output_path)

    html = open(output_path, encoding="utf-8").read()
    assert "navbar" in html
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k alerts_page`
Expected: `test_alerts_page_shows_displacement_and_intrusion_with_recurrence` FAILS (stub page doesn't show any alert content). `test_alerts_page_handles_no_history_yet` PASSES already (the stub handles `changes=None` fine) — that's expected, it exists to lock in behavior that must not regress once real content is added.

- [ ] **Step 3: Implement**

Replace `_generate_alerts_page`'s body (from Task 4) entirely:

```python
def _generate_alerts_page(changes, history_folder, latest_week, old_date, output_path):
    if changes is None:
        body_html = f"""
<div class="sub">Alerts for {latest_week}</div>
<div class="placeholder-note">First week of tracking — need a second week of history before comparisons start.</div>
"""
        html = _dashboard_page_shell("Alerts", "Alerts", body_html)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html)
        return

    rows = []

    for item in changes["goat_displaced"]:
        recur = historical_recurrence(history_folder, item["city"], item["locality"], item["was"], "goat_displaced")
        lv = item.get("locality_value")
        verdict = f' | {lv["icp_verdict"]} ({lv["gtm_action"]})' if lv else ""
        rows.append(
            f'<div class="alert-row">🔴 <strong>{item["was"][:40]}</strong> displaced in {item["city"]} '
            f'({item["locality"]}){verdict}<div class="alert-meta">{recur} of the last 4 weeks still displaced</div></div>'
        )

    for item in changes["rank_intrusions"]:
        recur = historical_recurrence(history_folder, item["city"], item["locality"], item["intruder"], "rank_intrusions")
        lv = item.get("locality_value")
        verdict = f' | {lv["icp_verdict"]} ({lv["gtm_action"]})' if lv else ""
        rows.append(
            f'<div class="alert-row warn">🟡 <strong>{item["intruder"][:40]}</strong> intruded in {item["city"]} '
            f'({item["locality"]}){verdict}<div class="alert-meta">{recur} of the last 4 weeks present here</div></div>'
        )

    for item in changes["price_changes"]:
        direction = "▼" if item["change"] < 0 else "▲"
        rows.append(
            f'<div class="alert-row warn">💰 <strong>{item["product"][:40]}</strong> {direction}₹{format_price(abs(item["change"]))} '
            f'in {item["city"]} (₹{format_price(item["old_price"])} → ₹{format_price(item["new_price"])})</div>'
        )

    for item in changes["new_competitors"]:
        if GOAT_KEYWORD.lower() not in item["product"].lower():
            rows.append(f'<div class="alert-row warn">🆕 <strong>{item["product"][:40]}</strong> appeared in {item["city"]} ({item["locality"]})</div>')

    for item in changes["gone_competitors"]:
        css = "alert-row" if item["is_goat"] else "alert-row warn"
        rows.append(f'<div class="{css}">🚪 <strong>{item["product"][:40]}</strong> no longer listed in {item["city"]} ({item["locality"]})</div>')

    if not rows:
        rows_html = '<div class="placeholder-note">No changes detected this week.</div>'
    else:
        rows_html = "".join(rows)

    body_html = f"""
<div class="sub">Alerts comparing {old_date} → {latest_week}</div>
<div class="alert-list">
  <h2>This Week's Changes</h2>
  {rows_html}
</div>
"""
    html = _dashboard_page_shell("Alerts", "Alerts", body_html)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k alerts_page`
Expected: PASS (2 passed)

- [ ] **Step 5: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: build real Alerts page with locality context and historical recurrence"
```

---

## Task 6: Trends page (with competitor context)

**Files:**
- Modify: `shelf_monitor.py` (replace `_generate_trends_page`'s stub body; remove the old Chart.js-building logic reference — it moves here from the deleted original `generate_dashboard`)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Consumes: `select_watched_competitors` (Task 3).
- Modifies: `_generate_trends_page(files, goat_skus, history_folder, output_path)` — same signature, real body.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_trends_page_includes_goat_and_competitor_lines(tmp_path):
    history = tmp_path / "hist"
    history.mkdir()
    rows = [
        _row("Mumbai", "Bandra", 1, "GOAT Life High Protein Overnight Instant Oats Mocha Marvel", "119"),
        _row("Mumbai", "Bandra", 5, "Prustlr Discovery Protein Oats", "449"),
    ]
    pd.DataFrame(rows).to_excel(history / "2026-07-01.xlsx", index=False)

    files = [str(history / "2026-07-01.xlsx")]
    goat_skus = ["GOAT Life High Protein Overnight Instant Oats Mocha Marvel"]
    output_path = str(tmp_path / "trends.html")

    sm._generate_trends_page(files, goat_skus, str(history), output_path)

    html = open(output_path, encoding="utf-8").read()
    assert "Mocha Marvel" in html
    assert "Prustlr Discovery Protein Oats" in html
    assert "navbar" in html


def test_trends_page_sku_matching_does_not_misattribute_unrelated_products(tmp_path):
    # Real chart-data assertion, reinstated here now that the Trends page
    # actually builds a chart (Task 4 temporarily weakened the equivalent
    # pre-existing test to a file-existence check, since at that point the
    # Trends page was still a stub — this is the strict version restored
    # against the real page).
    history = tmp_path / "hist"
    history.mkdir()
    df = pd.DataFrame([
        _row("Mumbai", "Bandra", 1, "GOAT Life High Protein Overnight Instant Oats Almond Kulfi", "119"),
        # Unrelated competitor product containing the word "Kulfi" — must NOT be
        # folded into the GOAT Life "Almond Kulfi" trend line under the fix.
        _row("Mumbai", "Andheri", 9, "Rasna Kulfi Flavour Drink Mix", "45"),
    ])
    df.to_excel(history / "2026-07-01.xlsx", index=False)

    dashboard_path = tmp_path / "dash.html"
    goat_skus = ["GOAT Life High Protein Overnight Instant Oats Almond Kulfi"]
    sm.generate_dashboard(str(history), goat_skus, str(dashboard_path))

    trends_html = (dashboard_path.parent / "shelf_dashboard_trends.html").read_text(encoding="utf-8")
    # The average rank for "Almond Kulfi" should be exactly 1 (only the GOAT
    # product), not averaged with the unrelated rank-9 "Kulfi" drink mix.
    assert '"data":[1.0]' in trends_html.replace(" ", "")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k trends_page`
Expected: FAIL — `test_trends_page_includes_goat_and_competitor_lines` fails since the stub page contains neither "Mocha Marvel" nor "Prustlr Discovery Protein Oats." `test_trends_page_sku_matching_does_not_misattribute_unrelated_products` fails since the stub Trends page has no chart data at all.

- [ ] **Step 3: Implement**

Replace `_generate_trends_page`'s body (from Task 4) entirely. This reuses the original per-week average-rank trend-building logic (previously inline in `generate_dashboard`, now here), extended to also compute lines for `select_watched_competitors`'s result:

```python
def _generate_trends_page(files, goat_skus, history_folder, output_path):
    trend_data = {}   # {label: {week: avg_rank}}
    weeks = []

    watched_competitors = select_watched_competitors(history_folder, goat_skus, top_n=3)
    all_tracked = list(goat_skus) + watched_competitors

    for fpath in files:
        week = os.path.basename(fpath).replace(".xlsx", "")
        weeks.append(week)
        try:
            df = pd.read_excel(fpath)
        except Exception:
            logging.exception(f"Failed to read history file for trends page: {fpath}")
            raise
        df_brand = _filter_to_brand_search(df, "trends")

        for sku in all_tracked:
            short = sku.split("Instant Oats")[-1].strip() if "Instant Oats" in sku else sku[:30]
            trend_data.setdefault(short, {})
            sku_rows = df_brand[df_brand["Product Name"].str.contains(re.escape(sku), na=False, case=False)]
            if len(sku_rows) > 0:
                avg_rank = pd.to_numeric(sku_rows["Rank"], errors="coerce").mean()
                trend_data[short][week] = round(avg_rank, 2) if not pd.isna(avg_rank) else None
            else:
                trend_data[short][week] = None

    colors = ["#e8652a", "#2a7a4b", "#4a90e2", "#d4841a", "#9b59b6", "#e53e3e", "#1abc9c"]
    datasets = []
    for i, (label, week_data) in enumerate(trend_data.items()):
        data_points = [week_data.get(w) for w in weeks]
        datasets.append({
            "label": label,
            "data": data_points,
            "borderColor": colors[i % len(colors)],
            "backgroundColor": colors[i % len(colors)] + "22",
            "tension": 0.3,
            "fill": False,
        })

    import json as _json
    datasets_json = _json.dumps(datasets)
    weeks_json = _json.dumps(weeks)

    body_html = f"""
<div class="sub">Rank trends — GOAT Life vs. top {len(watched_competitors)} watched competitors</div>
<div class="chart-box">
  <h2>Average Rank by SKU — Weekly Trend</h2>
  <p class="note">Lower rank number = better position. Rank 1 = top result. Solid GOAT lines vs. dynamically-selected top competitors by shelf-appearance frequency.</p>
  <div class="chart-container">
    <canvas id="rankChart"></canvas>
  </div>
</div>
<script>
const weeks = {weeks_json};
const datasets = {datasets_json};
const ctx = document.getElementById("rankChart").getContext("2d");
new Chart(ctx, {{
  type: "line",
  data: {{ labels: weeks, datasets: datasets }},
  options: {{
    responsive: true,
    maintainAspectRatio: false,
    scales: {{
      y: {{ reverse: true, min: 1, max: 15, ticks: {{ color: "#888", stepSize: 1 }}, grid: {{ color: "#333" }},
            title: {{ display: true, text: "Rank (1 = best)", color: "#aaa" }} }},
      x: {{ ticks: {{ color: "#888" }}, grid: {{ color: "#333" }} }}
    }},
    plugins: {{
      legend: {{ labels: {{ color: "#ccc" }} }},
      tooltip: {{ callbacks: {{ label: function(ctx) {{ return ctx.dataset.label + ": Rank " + ctx.parsed.y; }} }} }}
    }}
  }}
}});
</script>
"""
    extra_head = '<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.0/chart.umd.min.js"></script>'
    html = _dashboard_page_shell("Trends", "Trends", body_html, extra_head=extra_head)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k trends_page`
Expected: PASS (2 passed)

- [ ] **Step 5: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS — all tests, including `test_dashboard_sku_matching_does_not_misattribute_unrelated_products` (Task 4's weakened version, still checking only that the Trends file exists — untouched by this task) and the two new tests added in Step 1 of this task.

- [ ] **Step 6: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: build real Trends page with GOAT + top-3 watched competitors on chart

Moves the trend chart from Overview to its own Trends page, extended
with select_watched_competitors' dynamically-discovered top 3
competitor products plotted alongside GOAT's own 4 SKUs."
```

---

## Task 7: Locality Detail page (City → Locality cascading filter)

**Files:**
- Modify: `shelf_monitor.py` (replace `_generate_locality_page`'s stub body)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Consumes: `load_locality_value` (Workstream B, already exists in `shelf_monitor.py`) — this task is the first real consumer, wiring it in for the first time since it was built. Per the memory note from Workstream B's final review: `load_locality_value` returns numpy scalar types (e.g. `numpy.float64`) and can return `NaN` for `icp_score` — both must be coerced to native Python types (or `None`) before this task's `json.dumps` call, or `json.dumps` will raise `TypeError` on a raw numpy scalar and silently emit an invalid `NaN` JSON token for missing values.
- Modifies: `_generate_locality_page(latest_df, latest_week, history_folder, output_path)` — same signature, real body. Loads the ICP file itself via the existing `SCRIPT_DIR` module constant, matching how `main()` already locates `drop_calendar.json` the same way — no new parameter needed.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_locality_page_embeds_per_locality_json_and_filter_controls(tmp_path):
    latest_df = pd.DataFrame([
        _row("Bangalore", "BTM Layout", 1, "GOAT Life High Protein Overnight Instant Oats Mocha Marvel", "119"),
        _row("Mumbai", "Bandra", 3, "Prustlr Discovery Protein Oats", "449"),
    ])

    output_path = str(tmp_path / "locality.html")
    sm._generate_locality_page(latest_df, "2026-07-01", str(tmp_path), output_path)

    html = open(output_path, encoding="utf-8").read()
    assert "citySelect" in html
    assert "localitySelect" in html
    assert "Bangalore" in html
    assert "BTM Layout" in html
    assert "navbar" in html


def test_locality_page_embeds_icp_context_with_native_json_types(tmp_path, monkeypatch):
    latest_df = pd.DataFrame([
        _row("Bangalore", "BTM Layout", 1, "GOAT Life High Protein Overnight Instant Oats Mocha Marvel", "119"),
    ])
    icp_path = tmp_path / "localities_master_serviceable.xlsx"
    pd.DataFrame([
        {"AREA": "BTM Layout, Bangalore", "ADDRESS": "Bangalore",
         "icp_score": 74.7, "icp_verdict": "GO", "gtm_action": "PUSH-NOW"},
    ]).to_excel(icp_path, index=False)
    monkeypatch.setattr(sm, "SCRIPT_DIR", str(tmp_path))

    output_path = str(tmp_path / "locality.html")
    sm._generate_locality_page(latest_df, "2026-07-01", str(tmp_path), output_path)

    html = open(output_path, encoding="utf-8").read()
    assert "PUSH-NOW" in html
    assert "74.7" in html
    # json.dumps must not have raised — this line only matters as proof the
    # page actually finished writing, since a numpy-type TypeError would
    # have crashed before this file was ever created.
    assert os.path.exists(output_path)


def test_locality_page_handles_missing_icp_file(tmp_path):
    # No localities_master_serviceable.xlsx at SCRIPT_DIR — must not crash,
    # must render the page without ICP context.
    latest_df = pd.DataFrame([
        _row("Bangalore", "BTM Layout", 1, "GOAT Life High Protein Overnight Instant Oats Mocha Marvel", "119"),
    ])
    output_path = str(tmp_path / "locality.html")
    sm._generate_locality_page(latest_df, "2026-07-01", str(tmp_path), output_path)
    assert os.path.exists(output_path)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k locality_page`
Expected: `test_locality_page_embeds_per_locality_json_and_filter_controls` FAILS — the stub page contains none of `citySelect`/`localitySelect`/`Bangalore`/`BTM Layout`. `test_locality_page_embeds_icp_context_with_native_json_types` FAILS — the stub page contains neither "PUSH-NOW" nor "74.7". `test_locality_page_handles_missing_icp_file` PASSES already (the stub never touches the ICP file) — that's expected, it exists to lock in that a missing ICP file must never crash page generation once the real ICP-loading code lands.

- [ ] **Step 3: Implement**

Replace `_generate_locality_page`'s body (from Task 4) entirely:

```python
def _generate_locality_page(latest_df, latest_week, history_folder, output_path):
    icp_path = os.path.join(SCRIPT_DIR, "localities_master_serviceable.xlsx")
    locality_value = load_locality_value(icp_path) if os.path.exists(icp_path) else {}

    def _native_or_none(value):
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
        if isinstance(value, (int, float)):
            return float(value)
        return str(value)

    locality_data = {}
    for (city, locality), group in latest_df.groupby(["City", "Locality"]):
        products = []
        for _, row in group.sort_values("Rank", key=lambda s: pd.to_numeric(s, errors="coerce")).iterrows():
            try:
                rank = int(row["Rank"])
            except (ValueError, TypeError):
                continue
            products.append({
                "rank": rank,
                "product": str(row["Product Name"]).strip(),
                "price": row.get("Selling Price"),
            })
        lv = locality_value.get((city, locality))
        icp_context = None
        if lv:
            icp_context = {
                "icp_score": _native_or_none(lv.get("icp_score")),
                "icp_verdict": _native_or_none(lv.get("icp_verdict")),
                "gtm_action": _native_or_none(lv.get("gtm_action")),
            }
        locality_data.setdefault(city, {})[locality] = {"products": products, "icp": icp_context}

    import json as _json
    locality_data_json = _json.dumps(locality_data)
    cities = sorted(locality_data.keys())
    city_options = "".join(f'<option value="{c}">{c}</option>' for c in cities)

    body_html = f"""
<div class="sub">Locality Detail — {latest_week}</div>
<div>
  <select id="citySelect"><option value="">Select a city…</option>{city_options}</select>
  <select id="localitySelect"><option value="">Select a locality…</option></select>
</div>
<div class="locality-detail" id="localityResult">
  <div class="placeholder-note">Pick a city and locality above to see its current shelf snapshot.</div>
</div>
<script>
const localityData = {locality_data_json};
const citySelect = document.getElementById("citySelect");
const localitySelect = document.getElementById("localitySelect");
const resultDiv = document.getElementById("localityResult");

citySelect.addEventListener("change", function() {{
  const city = citySelect.value;
  localitySelect.innerHTML = '<option value="">Select a locality…</option>';
  resultDiv.innerHTML = '<div class="placeholder-note">Pick a locality above to see its current shelf snapshot.</div>';
  if (city && localityData[city]) {{
    Object.keys(localityData[city]).sort().forEach(function(loc) {{
      const opt = document.createElement("option");
      opt.value = loc;
      opt.textContent = loc;
      localitySelect.appendChild(opt);
    }});
  }}
}});

localitySelect.addEventListener("change", function() {{
  const city = citySelect.value;
  const locality = localitySelect.value;
  if (!city || !locality) return;
  const entry = localityData[city][locality] || {{ products: [], icp: null }};
  let html = "<h2>" + locality + ", " + city + "</h2>";
  if (entry.icp) {{
    html += '<div class="alert-meta">ICP score: ' + (entry.icp.icp_score !== null ? entry.icp.icp_score : "N/A") +
            ' | Verdict: ' + (entry.icp.icp_verdict || "N/A") +
            ' | GTM: ' + (entry.icp.gtm_action || "N/A") + '</div>';
  }}
  if (entry.products.length === 0) {{
    html += '<div class="placeholder-note">No products recorded for this locality.</div>';
  }} else {{
    entry.products.forEach(function(p) {{
      html += '<div class="alert-row" style="border-left-color:#4a90e2;background:#141c24;">' +
              'Rank ' + p.rank + ': <strong>' + p.product + '</strong> — ' + (p.price || 'N/A') + '</div>';
    }});
  }}
  resultDiv.innerHTML = html;
}});
</script>
"""
    html = _dashboard_page_shell("Locality Detail", "Locality Detail", body_html)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k locality_page`
Expected: PASS (3 passed)

- [ ] **Step 5: Run the full suite**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS — full suite, all tasks combined.

- [ ] **Step 6: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: build real Locality Detail page with client-side City to Locality filter

Embeds all localities' current shelf snapshots as JSON (same pattern
the Trends chart already uses for Chart.js data) — no per-locality
file generation, no server, works fully offline."
```

---

## Final verification

- [ ] Run `pytest test_shelf_monitor.py -v` once more — expect all tests passing (pre-existing suite plus new tests from all 7 tasks).
- [ ] Manually confirm all four pages exist after a real `generate_dashboard()` call and that the nav bar correctly links between all four (open each in a browser and click through, since no automated test checks actual link navigation between separate files).
- [ ] Confirm the Overview page's "landing page" role: it's still written to the exact `dashboard_output` path from `config.json`, so `SETUP.md`'s existing instruction ("Open shelf_dashboard.html") still points at the right file.
- [ ] Re-read `build_email_html` once more to confirm the narrative paragraph renders correctly for both the all-clear case and a real-changes case — the existing automated tests check for substrings, not visual rendering, so a manual open-in-browser check of a generated email (or the HTML string directly) is worthwhile before considering this fully done.
