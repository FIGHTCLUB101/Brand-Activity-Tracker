# Shelf Monitor — Code Fixes Design

Date: 2026-07-01
Status: Approved

## Context

`shelf_monitor.py` compares weekly Blinkit shelf scrapes (`shelf_history/*.xlsx`) for
GOAT Life's brand search, emails a change summary, and regenerates a local HTML
trend dashboard. A review of the existing code turned up 11 code-level defects.
This spec covers fixes for those defects only. Idea/process-level problems
(automation reliability, CAPTCHA-blocked scheduling, infra, ToS risk, sponsored-vs-organic
detection, threshold policy, category-search scope) are out of scope here and will be
captured separately as recommendations, not implemented as code changes.

## Problems being fixed

1. Change-detection keys on `(City, Locality, Rank)` instead of the product itself,
   so a single inserted/removed product cascades into false "new"/"gone" events for
   every rank below it, and a real rank move (e.g. competitor rank 5→3) is reported
   as two disconnected events instead of one.
2. `rank_change_threshold` from `config.json` is loaded but never used.
3. Brand-keyword matching (`GOAT_KEYWORD in name`) is case-sensitive, so a casing
   mismatch between config (`"GOAT Life"`) and scraped data silently breaks all
   displacement/recovery/intrusion detection.
4. `extract_price` regex (`r"(\d+)"`) truncates decimal prices (e.g. `₹119.50` → `119`).
5. Dashboard SKU trend matching uses a last-word substring heuristic
   (`short.split()[-1]`, e.g. "Kulfi", "Marvel") that can misattribute unrelated
   products into a GOAT Life trend line.
6. Dashboard's "rank #1" stat card is hardcoded to the "Mocha" flavor only.
7. No exception handling around `pd.read_excel` or the archive copy — a corrupt or
   partial file crashes the whole run with no persisted record.
8. `send_gmail` swallows exceptions (prints only) — invisible on an unattended run.
9. Gmail app password lives in plaintext `config.json` with no `.gitignore`.
10. No `requirements.txt` — `pandas`/`openpyxl` are undeclared dependencies.
11. Re-running the monitor same-day silently overwrites that day's archive file.

## Design

### 1. Name-based change detection

`build_shelf_snapshot(df)` changes its key from `(City, Locality, Rank)` to
`(City, Locality, Product Name)`. Value stays `{rank, price}` (renamed from
`name`/`price` since name is now the key).

`detect_changes(df_new, df_old)` is rewritten around this snapshot:

- **`new_competitors`** — key in new snapshot, not in old (genuine new listing).
- **`gone_competitors`** — key in old snapshot, not in new (genuine delisting).
- **`rank_moved`** (new category) — key in both snapshots, `old_rank != new_rank`,
  and `abs(new_rank - old_rank) >= RANK_THRESHOLD`. Applies to any product
  (GOAT or competitor), any rank range. Entry shape:
  `{city, locality, product, old_rank, new_rank, is_goat}`.
- **`goat_displaced` / `goat_recovered` / `rank_intrusions`** — same semantics as
  today (ranks 1–4 only), now computed from the name-keyed snapshot so they no
  longer inherit the insertion-cascade bug.
- **`price_changes`** — unchanged logic, now sourced from the name-keyed snapshot.

`aggregate_changes` and `build_email_html` gain a new "📈 Rank Movement" section
listing `rank_moved` entries (deduplicated per product+city like the existing
sections), rendered between "Competitor intrusions" and "Price Changes".

### 2. Case-insensitive brand matching

Every `GOAT_KEYWORD in name` / `GOAT_KEYWORD not in name` check
(7 call sites: displacement, recovery, intrusion x2, dedup x2, new-brand filter)
becomes `GOAT_KEYWORD.lower() in name.lower()` / negation. `GOAT_KEYWORD` itself
stays as configured (`"GOAT Life"`); only comparisons are case-normalized.

### 3. Price parsing

`extract_price` regex becomes `r"(\d+(?:\.\d+)?)"`, return type changes from
`int` to `float`. All downstream arithmetic (`abs(new_price - old_price)`)
already works with floats. Display strings (`₹{price}`) are formatted with
`:.0f}` when the value is a whole number equivalent, else `:.2f}`, so typical
whole-rupee prices still render as `₹119` not `₹119.0`.

### 4. Dashboard SKU trend matching

`generate_dashboard`'s per-SKU row filter changes from
`df["Product Name"].str.contains(short.split()[-1], ...)` to matching against
the **full configured SKU string** from `GOAT_SKUS`:
`df["Product Name"].str.contains(re.escape(sku), case=False, na=False)`.
This uses the same `config.json` data already available, just matched more
precisely (full name instead of one word).

### 5. Dashboard rank-#1 stat card

Replace the hardcoded `"Mocha"` + `Rank == 1` filter with: count localities
where `Product Name` contains any `GOAT_SKUS` entry (case-insensitive) AND
`Rank == 1`. Card label changes to "Localities where a GOAT Life SKU is #1
this week."

### 6. Error handling & logging

- Add Python `logging` module setup at the top of the script: writes to
  `shelf_monitor.log` (next to `shelf_monitor.py`) at INFO level, plus mirrors
  existing console output (the current `print(..., flush=True)` calls are
  replaced with `logging.info(...)` — emoji prefixes kept for readability).
- `pd.read_excel` calls in `load_two_most_recent` and `generate_dashboard`,
  and the `shutil.copy2` in `archive_todays_scrape`, are wrapped in
  try/except that logs the exception (with traceback via `logging.exception`)
  and re-raises.
- `send_gmail`'s except block logs the error via `logging.exception` and
  re-raises instead of swallowing it.
- `main()` wraps its body in try/except; on any exception, logs it and calls
  `sys.exit(1)`. On clean completion, exits 0 (implicit). This makes Task
  Scheduler correctly show failed runs as failed.

### 7. Credential separation

- New file `config.secrets.json` (gitignored) holds:
  ```json
  { "gmail": { "sender_email": "...", "app_password": "...", "recipients": [...] } }
  ```
- `config.json` keeps `paths`, `alert_rules`, `goat_skus` — no `gmail` key.
- New template `config.secrets.example.json` with placeholder values, checked
  into the repo as documentation.
- Script loads `config.json`, then `config.secrets.json` from the same
  directory; if the secrets file is missing, raises a clear error naming the
  expected path and pointing to the example file.
- New `.gitignore` at project root covering: `config.secrets.json`,
  `*.log`, `shelf_history/`, `shelf_dashboard.html`.

### 8. Same-day re-run handling

`archive_todays_scrape` checks `os.path.exists(dest)` before copying; if true,
logs a warning ("today's archive already exists at {dest}, overwriting") and
proceeds with the overwrite. Not blocking — supports legitimate re-runs after
a fix.

### 9. Dependency manifest

New `requirements.txt`:
```
pandas
openpyxl
```

## Testing

New `test_shelf_monitor.py` (pytest), covering the parts with real logic —
not the thin I/O/formatting wrappers:

- Name-keyed diff: inserting one product at a mid-list rank does not produce
  cascading false new/gone events for unrelated products below it.
- `rank_moved` detection: a product present in both snapshots at different
  ranks emits exactly one `rank_moved` event when the delta meets
  `RANK_THRESHOLD`, none when it doesn't.
- Case-insensitive keyword matching: `"Goat Life"` vs `"GOAT Life"` casing
  mismatches are still correctly classified as GOAT Life products.
- Price regex: decimal prices (`"₹119.50"`) parse to `119.5`, not `119`.

Dashboard HTML generation and Gmail SMTP calls are verified manually (run
against sample `shelf_history/` files, inspect the rendered dashboard and a
dry-run email body) rather than unit tested, since they're output formatting
around external I/O with no independent logic to assert on.

## Out of scope

Idea/process-level problems identified in review (CAPTCHA blocking full
automation, single-laptop reliability, ToS/scraping risk, sponsored-vs-organic
distinction, absolute vs. percentage price thresholds, single-region-only
config, category-search coverage, retention policy for `shelf_history/`) are
not addressed by this spec. They are business/infrastructure decisions, not
code defects, and will be written up separately as recommendations.
