# Shelf Monitor Code Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the 11 verified code-level defects in `shelf_monitor.py` (plus one dead-code bug found during planning) without changing the approved idea/process scope.

**Architecture:** All changes live in the existing single-file script `shelf_monitor.py`, plus new config/dependency files. No new modules — the script stays a single orchestrator, but several functions gain explicit parameters (instead of reading module globals) so they can be unit tested in isolation.

**Tech Stack:** Python 3, pandas, openpyxl, pytest (new dev dependency for tests), stdlib `logging`.

## Global Constraints

- Brand keyword comparisons (`GOAT_KEYWORD`) must be case-insensitive everywhere they occur.
- `RANK_THRESHOLD` (from `config.json` → `alert_rules.rank_change_threshold`) applies to rank-movement detection across **all** ranks, not just 1–4.
- Change detection keys on `(City, Locality, Product Name)`, not `(City, Locality, Rank)`.
- All run-time logging goes to `shelf_monitor.log` next to `shelf_monitor.py`, in addition to console output.
- Any unhandled error during a run must be logged (with traceback) and cause the process to exit non-zero.
- Gmail credentials live in `config.secrets.json` (gitignored), never in `config.json`.
- `requirements.txt` declares exactly: `pandas`, `openpyxl`.
- Re-running the monitor on the same day logs a warning and overwrites that day's archive (does not block).

---

## Task 1: Dependency manifest + credential separation

**Files:**
- Create: `requirements.txt`
- Create: `config.secrets.example.json`
- Create: `config.secrets.json` (real local file, gitignored)
- Create: `.gitignore`
- Modify: `config.json` (remove `gmail` key)
- Modify: `shelf_monitor.py:1-48` (add `load_config`, replace module-level config loading)
- Test: `test_shelf_monitor.py` (new file)

**Interfaces:**
- Produces: `load_config(script_dir: str) -> dict` — reads `config.json` and `config.secrets.json` from `script_dir`, merges `secrets["gmail"]` into the returned config dict under `cfg["gmail"]`. Raises `FileNotFoundError` if `config.secrets.json` is missing. Later tasks' module-level code calls this as `cfg = load_config(SCRIPT_DIR)`.

- [ ] **Step 1: Write the failing tests**

Create `test_shelf_monitor.py`:

```python
import json
import logging

import pytest

import shelf_monitor as sm


def test_load_config_merges_secrets(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({
        "paths": {"a": "x"},
        "alert_rules": {"price_change_threshold_inr": 20, "rank_change_threshold": 1,
                         "goat_expected_ranks": [1, 2, 3, 4], "goat_brand_keyword": "GOAT Life"},
        "goat_skus": ["GOAT Life Test"],
    }), encoding="utf-8")
    (tmp_path / "config.secrets.json").write_text(json.dumps({
        "gmail": {"sender_email": "a@b.com", "app_password": "pw", "recipients": ["a@b.com"]}
    }), encoding="utf-8")

    cfg = sm.load_config(str(tmp_path))

    assert cfg["gmail"]["sender_email"] == "a@b.com"
    assert cfg["paths"]["a"] == "x"


def test_load_config_missing_secrets_raises(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({
        "paths": {}, "alert_rules": {}, "goat_skus": []
    }), encoding="utf-8")

    with pytest.raises(FileNotFoundError):
        sm.load_config(str(tmp_path))
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v`
Expected: FAIL — `AttributeError: module 'shelf_monitor' has no attribute 'load_config'` (or the whole module fails to collect if `import shelf_monitor` itself errors — that's fine too at this stage since `config.json` still has the old inline `gmail` placeholder and no `load_config` exists yet, so import should still succeed today; the failure should be the missing attribute).

- [ ] **Step 3: Implement**

Create `requirements.txt`:

```
pandas
openpyxl
```

Create `config.secrets.example.json`:

```json
{
    "gmail": {
        "sender_email": "YOUR_GMAIL@gmail.com",
        "app_password": "YOUR_16_CHAR_APP_PASSWORD",
        "recipients": [
            "YOUR_GMAIL@gmail.com"
        ]
    }
}
```

Create `config.secrets.json` with the same placeholder content as `config.secrets.example.json` above (real file, will be gitignored — the user fills in real values later per `SETUP.md`).

Create `.gitignore`:

```
config.secrets.json
*.log
shelf_history/
shelf_dashboard.html
```

Modify `config.json` — remove the `"gmail"` block (currently lines 9-15), leaving:

```json
{
    "paths": {
        "scrape_folder": "C:\\Users\\singh\\Desktop\\SCRAPE",
        "goatlife_output": "C:\\Users\\singh\\Desktop\\SCRAPE\\blinkit_goatlife_data.xlsx",
        "shelf_history_folder": "C:\\Users\\singh\\Desktop\\SCRAPE\\shelf_history",
        "dashboard_output": "C:\\Users\\singh\\Desktop\\SCRAPE\\shelf_dashboard.html"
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

Modify `shelf_monitor.py` lines 28-48 (the config-loading block) from:

```python
# ─────────────────────────────────────────────
# Load config
# ─────────────────────────────────────────────
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(SCRIPT_DIR, "config.json")

with open(CONFIG_PATH, "r", encoding="utf-8") as f:
    cfg = json.load(f)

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
# ─────────────────────────────────────────────
# Load config
# ─────────────────────────────────────────────
def load_config(script_dir):
    config_path = os.path.join(script_dir, "config.json")
    secrets_path = os.path.join(script_dir, "config.secrets.json")

    with open(config_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    if not os.path.exists(secrets_path):
        raise FileNotFoundError(
            f"Missing {secrets_path}. Copy config.secrets.example.json to "
            "config.secrets.json and fill in your Gmail credentials."
        )

    with open(secrets_path, "r", encoding="utf-8") as f:
        secrets = json.load(f)

    cfg["gmail"] = secrets["gmail"]
    return cfg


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

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add requirements.txt config.secrets.example.json .gitignore config.json shelf_monitor.py test_shelf_monitor.py
git commit -m "fix: separate Gmail credentials into gitignored secrets file"
```

Note: `config.secrets.json` itself is gitignored by the `.gitignore` just added, so it will not be staged — confirm with `git status` that it shows as untracked/ignored, not staged.

---

## Task 2: Logging scaffolding + same-day re-run warning

**Files:**
- Modify: `shelf_monitor.py:19-27` (imports), `shelf_monitor.py:54-64` (`archive_todays_scrape`), `shelf_monitor.py:589-590` (call site in `main`)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Consumes: nothing new from Task 1.
- Produces: `archive_todays_scrape(goatlife_output: str, history_folder: str, today_str: str | None = None) -> str | None` — replaces the old zero-argument version. Later tasks' `main()` calls it as `archive_todays_scrape(GOATLIFE_OUTPUT, HISTORY_FOLDER)`.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_archive_same_day_rerun_warns_and_overwrites(tmp_path, caplog):
    src = tmp_path / "source.xlsx"
    src.write_text("data-v1", encoding="utf-8")
    history = tmp_path / "shelf_history"
    history.mkdir()

    with caplog.at_level(logging.INFO):
        dest1 = sm.archive_todays_scrape(str(src), str(history), today_str="2026-07-01")

    src.write_text("data-v2", encoding="utf-8")

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        dest2 = sm.archive_todays_scrape(str(src), str(history), today_str="2026-07-01")

    assert dest1 == dest2
    assert "already exists" in caplog.text
    assert (history / "2026-07-01.xlsx").read_text(encoding="utf-8") == "data-v2"


def test_archive_missing_source_logs_error_returns_none(tmp_path, caplog):
    history = tmp_path / "shelf_history"
    history.mkdir()

    with caplog.at_level(logging.ERROR):
        result = sm.archive_todays_scrape(str(tmp_path / "missing.xlsx"), str(history), today_str="2026-07-01")

    assert result is None
    assert "not found" in caplog.text
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k archive`
Expected: FAIL — `TypeError: archive_todays_scrape() takes 0 positional arguments but 2 were given` (current signature is `archive_todays_scrape()`, no params).

- [ ] **Step 3: Implement**

Modify `shelf_monitor.py` imports (lines 19-27) from:

```python
import sys
sys.stdout.reconfigure(encoding='utf-8')

import os, json, glob, shutil, smtplib, ssl, re
import pandas as pd
from datetime import date, datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
```

to:

```python
import sys
sys.stdout.reconfigure(encoding='utf-8')

import os, json, glob, shutil, smtplib, ssl, re, logging
import pandas as pd
from datetime import date, datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
```

Add logging setup immediately after the `SCRIPT_DIR = ...` / `cfg = load_config(SCRIPT_DIR)` block from Task 1 (i.e. right after the config-loading section, before `os.makedirs(HISTORY_FOLDER, exist_ok=True)`):

```python
LOG_PATH = os.path.join(SCRIPT_DIR, "shelf_monitor.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.FileHandler(LOG_PATH, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
```

Replace `archive_todays_scrape` (lines 54-64) from:

```python
def archive_todays_scrape():
    today_str = date.today().strftime("%Y-%m-%d")
    dest = os.path.join(HISTORY_FOLDER, f"{today_str}.xlsx")

    if not os.path.exists(GOATLIFE_OUTPUT):
        print(f"❌ Scrape output not found: {GOATLIFE_OUTPUT}", flush=True)
        return None

    shutil.copy2(GOATLIFE_OUTPUT, dest)
    print(f"✅ Archived → {dest}", flush=True)
    return dest
```

to:

```python
def archive_todays_scrape(goatlife_output, history_folder, today_str=None):
    if today_str is None:
        today_str = date.today().strftime("%Y-%m-%d")
    dest = os.path.join(history_folder, f"{today_str}.xlsx")

    if not os.path.exists(goatlife_output):
        logging.error(f"❌ Scrape output not found: {goatlife_output}")
        return None

    if os.path.exists(dest):
        logging.warning(f"⚠️  Today's archive already exists at {dest}, overwriting")

    shutil.copy2(goatlife_output, dest)
    logging.info(f"✅ Archived → {dest}")
    return dest
```

Modify the call site in `main()` (line 590) from:

```python
    archived = archive_todays_scrape()
```

to:

```python
    archived = archive_todays_scrape(GOATLIFE_OUTPUT, HISTORY_FOLDER)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k archive`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "fix: add logging and warn-on-overwrite for same-day re-runs"
```

---

## Task 3: Error handling for file reads + main() exit codes + remaining print→logging replacement

**Files:**
- Modify: `shelf_monitor.py:70-89` (`load_two_most_recent`), `shelf_monitor.py:399-417` (`send_gmail`), `shelf_monitor.py:423-578` (`generate_dashboard`), `shelf_monitor.py:584-627` (`main`)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `load_two_most_recent(history_folder: str) -> tuple` — replaces the zero-argument version.
- Produces: `generate_dashboard(history_folder: str, goat_skus: list, dashboard_output: str) -> None` — replaces the zero-argument version. (Task 8 will extend its internals but not this signature.)
- `main()` now exits with `sys.exit(1)` on any unhandled exception.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_load_two_most_recent_corrupt_file_logs_and_raises(tmp_path, caplog):
    (tmp_path / "2026-06-24.xlsx").write_text("not a real excel file", encoding="utf-8")
    (tmp_path / "2026-07-01.xlsx").write_text("also not real", encoding="utf-8")

    with caplog.at_level(logging.ERROR), pytest.raises(Exception):
        sm.load_two_most_recent(str(tmp_path))

    assert "Failed to read history files" in caplog.text


def test_generate_dashboard_corrupt_file_logs_and_raises(tmp_path, caplog):
    history = tmp_path / "hist"
    history.mkdir()
    (history / "2026-07-01.xlsx").write_text("not real", encoding="utf-8")

    with caplog.at_level(logging.ERROR), pytest.raises(Exception):
        sm.generate_dashboard(str(history), ["GOAT Life Test"], str(tmp_path / "dash.html"))

    assert "Failed to read history file" in caplog.text
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k "corrupt"`
Expected: FAIL — `TypeError: load_two_most_recent() takes 0 positional arguments but 1 was given` and similarly for `generate_dashboard`.

- [ ] **Step 3: Implement**

Replace `load_two_most_recent` (lines 70-89) from:

```python
def load_two_most_recent():
    pattern = os.path.join(HISTORY_FOLDER, "*.xlsx")
    files = sorted(glob.glob(pattern))

    if len(files) < 2:
        print("⚠️  Need at least 2 weekly files to compare. Skipping comparison.", flush=True)
        return None, None, None, None

    new_path = files[-1]
    old_path = files[-2]

    new_date = os.path.basename(new_path).replace(".xlsx", "")
    old_date = os.path.basename(old_path).replace(".xlsx", "")

    print(f"📊 Comparing:\n   NEW: {new_date}\n   OLD: {old_date}", flush=True)

    df_new = pd.read_excel(new_path)
    df_old = pd.read_excel(old_path)

    return df_new, df_old, new_date, old_date
```

to:

```python
def load_two_most_recent(history_folder):
    pattern = os.path.join(history_folder, "*.xlsx")
    files = sorted(glob.glob(pattern))

    if len(files) < 2:
        logging.warning("⚠️  Need at least 2 weekly files to compare. Skipping comparison.")
        return None, None, None, None

    new_path = files[-1]
    old_path = files[-2]

    new_date = os.path.basename(new_path).replace(".xlsx", "")
    old_date = os.path.basename(old_path).replace(".xlsx", "")

    logging.info(f"📊 Comparing:\n   NEW: {new_date}\n   OLD: {old_date}")

    try:
        df_new = pd.read_excel(new_path)
        df_old = pd.read_excel(old_path)
    except Exception:
        logging.exception(f"Failed to read history files: {new_path}, {old_path}")
        raise

    return df_new, df_old, new_date, old_date
```

Replace the top of `generate_dashboard` (lines 423-438) from:

```python
def generate_dashboard():
    pattern = os.path.join(HISTORY_FOLDER, "*.xlsx")
    files = sorted(glob.glob(pattern))

    if not files:
        print("⚠️  No history files found for dashboard.", flush=True)
        return

    # For each week, calculate average rank per GOAT Life SKU across all localities
    trend_data = {}   # {sku_short_name: {date: avg_rank}}
    weeks = []

    for fpath in files:
        week = os.path.basename(fpath).replace(".xlsx", "")
        weeks.append(week)
        df = pd.read_excel(fpath)

        for sku in GOAT_SKUS:
```

to:

```python
def generate_dashboard(history_folder, goat_skus, dashboard_output):
    pattern = os.path.join(history_folder, "*.xlsx")
    files = sorted(glob.glob(pattern))

    if not files:
        logging.warning("⚠️  No history files found for dashboard.")
        return

    # For each week, calculate average rank per GOAT Life SKU across all localities
    trend_data = {}   # {sku_short_name: {date: avg_rank}}
    weeks = []

    for fpath in files:
        week = os.path.basename(fpath).replace(".xlsx", "")
        weeks.append(week)
        try:
            df = pd.read_excel(fpath)
        except Exception:
            logging.exception(f"Failed to read history file for dashboard: {fpath}")
            raise

        for sku in goat_skus:
```

(The rest of the loop body — `short = ...` and the `sku_rows = ...` line — only references the loop variable `sku` and the local `short`, never `GOAT_SKUS` directly, so it needs no further edits. The only other module-global reference in the whole function is the final dashboard write, addressed next.)

Find the dashboard-writing tail of `generate_dashboard` (around line 576-578):

```python
    with open(DASHBOARD_OUTPUT, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"✅ Dashboard → {DASHBOARD_OUTPUT}", flush=True)
```

Replace with:

```python
    with open(dashboard_output, "w", encoding="utf-8") as f:
        f.write(html)
    logging.info(f"✅ Dashboard → {dashboard_output}")
```

Replace remaining `print(..., flush=True)` calls with `logging.info(...)` (drop the `flush=True` kwarg, `logging` handlers flush per record by default) at these exact locations:

| Line | Old | New |
|---|---|---|
| 401 | `print("⚠️  Gmail not configured. Skipping email. Edit config.json.", flush=True)` | `logging.warning("⚠️  Gmail not configured. Skipping email. Edit config.json.")` |
| 415 | `print(f"✅ Email sent to: {', '.join(RECIPIENTS)}", flush=True)` | `logging.info(f"✅ Email sent to: {', '.join(RECIPIENTS)}")` |
| 585 | `print("\n" + "="*60, flush=True)` | `logging.info("\n" + "="*60)` |
| 586 | `print("  GOAT LIFE SHELF MONITOR", flush=True)` | `logging.info("  GOAT LIFE SHELF MONITOR")` |
| 587 | `print("="*60 + "\n", flush=True)` | `logging.info("="*60 + "\n")` |
| 597 | `print("\n🔍 Detecting changes...", flush=True)` | `logging.info("\n🔍 Detecting changes...")` |
| 601 | `print(f"  GOAT rank disruptions : {len(changes['goat_displaced'])}", flush=True)` | `logging.info(f"  GOAT rank disruptions : {len(changes['goat_displaced'])}")` |
| 602 | `print(f"  Competitor intrusions : {len(changes['rank_intrusions'])}", flush=True)` | `logging.info(f"  Competitor intrusions : {len(changes['rank_intrusions'])}")` |
| 603 | `print(f"  Price changes         : {len(changes['price_changes'])}", flush=True)` | `logging.info(f"  Price changes         : {len(changes['price_changes'])}")` |
| 604 | `print(f"  New products          : {len(changes['new_competitors'])}", flush=True)` | `logging.info(f"  New products          : {len(changes['new_competitors'])}")` |
| 613 | `print(f"\n📧 Sending: {subject}", flush=True)` | `logging.info(f"\n📧 Sending: {subject}")` |
| 618 | `print("\n📊 Generating dashboard...", flush=True)` | `logging.info("\n📊 Generating dashboard...")` |
| 621 | `print("\n" + "="*60, flush=True)` | `logging.info("\n" + "="*60)` |
| 622 | `print("  MONITOR COMPLETE", flush=True)` | `logging.info("  MONITOR COMPLETE")` |
| 623 | `print("="*60 + "\n", flush=True)` | `logging.info("="*60 + "\n")` |

Replace the `send_gmail` except block (lines 416-417) from:

```python
    except Exception as e:
        print(f"❌ Gmail error: {e}", flush=True)
```

to:

```python
    except Exception:
        logging.exception("❌ Gmail error")
        raise
```

Replace `main()` (lines 584-620, the body before the closing of the function) to wrap in try/except and update call sites for the now-parameterized functions. Change:

```python
def main():
    logging.info("\n" + "="*60)
    logging.info("  GOAT LIFE SHELF MONITOR")
    logging.info("="*60 + "\n")

    # 1. Archive
    archived = archive_todays_scrape(GOATLIFE_OUTPUT, HISTORY_FOLDER)

    # 2. Load two most recent
    df_new, df_old, new_date, old_date = load_two_most_recent(HISTORY_FOLDER)
```

(this reflects Task 2's `archive_todays_scrape` call already updated; now change `load_two_most_recent()` on the old line to `load_two_most_recent(HISTORY_FOLDER)`, and `generate_dashboard()` near line 618-619 to `generate_dashboard(HISTORY_FOLDER, GOAT_SKUS, DASHBOARD_OUTPUT)`).

Then wrap the whole body: change the function definition and the final `if __name__ == "__main__":` block (lines 626-627) from:

```python
if __name__ == "__main__":
    main()
```

to:

```python
if __name__ == "__main__":
    try:
        main()
    except Exception:
        logging.exception("Shelf monitor run failed")
        sys.exit(1)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS (all tests so far)

- [ ] **Step 5: Manual verification of main() exit code**

Since `main()`'s top-level error handling wraps real file I/O and external state, verify it manually rather than with a unit test:

1. Temporarily point `config.json`'s `paths.shelf_history_folder` at a folder containing a corrupt `.xlsx` (reuse the pattern from Step 1's tests, e.g. copy `test_generate_dashboard_corrupt_file_logs_and_raises`'s setup into a real folder).
2. Run `python shelf_monitor.py`.
3. Confirm the process exits non-zero: on Windows PowerShell, run `echo $LASTEXITCODE` immediately after — expect `1`.
4. Confirm `shelf_monitor.log` contains a traceback ending in `Shelf monitor run failed`.
5. Revert the temporary `config.json` change.

- [ ] **Step 6: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "fix: propagate file-read errors and exit non-zero on failure"
```

---

## Task 4: Case-insensitive brand matching

**Files:**
- Modify: `shelf_monitor.py:154-170` (`detect_changes`), `shelf_monitor.py:236` (`aggregate_changes` — will be removed in Task 7, but fix now since it's still live code until then), `shelf_monitor.py:369` (`build_email_html`)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- No signature changes. Pure behavior fix inside `detect_changes`, `aggregate_changes`, `build_email_html`.

- [ ] **Step 1: Write the failing test**

Add to `test_shelf_monitor.py`:

```python
import pandas as pd


def test_detect_changes_matches_goat_keyword_case_insensitively():
    df_old = pd.DataFrame([
        {"City": "Mumbai", "Locality": "Bandra", "Rank": 1,
         "Product Name": "Goat Life Mocha Marvel", "Selling Price": "119"},
    ])
    df_new = pd.DataFrame([
        {"City": "Mumbai", "Locality": "Bandra", "Rank": 1,
         "Product Name": "Prustlr Discovery Protein Oats", "Selling Price": "449"},
    ])

    changes = sm.detect_changes(df_new, df_old)

    assert len(changes["goat_displaced"]) == 1
    assert changes["goat_displaced"][0]["was"] == "Goat Life Mocha Marvel"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest test_shelf_monitor.py -v -k case_insensitive`
Expected: FAIL — `assert 0 == 1` (config's `GOAT_KEYWORD` is `"GOAT Life"`, and `"GOAT Life" in "Goat Life Mocha Marvel"` is `False` with case-sensitive `in`, so `goat_displaced` stays empty).

- [ ] **Step 3: Implement**

In `detect_changes` (lines 154-170), change all six `GOAT_KEYWORD in <name>` / `GOAT_KEYWORD not in <name>` checks to case-insensitive. From:

```python
        # --- GOAT Life displacement ---
        if is_goat_rank and old_name and GOAT_KEYWORD in old_name:
            if not new_name or GOAT_KEYWORD not in new_name:
                entry = {"city": city, "locality": locality, "rank": rank,
                         "was": old_name, "now": new_name or "MISSING"}
                goat_displaced.append(entry)
                k = f"{city}|{rank}"
                goat_displaced_localities[k] = goat_displaced_localities.get(k, 0) + 1

        # --- GOAT Life recovery ---
        if is_goat_rank and new_name and GOAT_KEYWORD in new_name:
            if not old_name or GOAT_KEYWORD not in old_name:
                goat_recovered.append({"city": city, "locality": locality,
                                       "rank": rank, "product": new_name})

        # --- Competitor intrusion into ranks 1-4 ---
        if is_goat_rank and new_name and GOAT_KEYWORD not in new_name and new_name not in ("N/A", "Not Available", "Location Error"):
            if not old_name or GOAT_KEYWORD in (old_name or ""):
                entry = {"city": city, "locality": locality, "rank": rank, "intruder": new_name}
                rank_intrusions.append(entry)
                k = f"{new_name[:30]}|{city}"
                rank_intrusion_localities[k] = rank_intrusion_localities.get(k, 0) + 1
```

to:

```python
        goat_keyword_lower = GOAT_KEYWORD.lower()
        old_name_lower = old_name.lower() if old_name else ""
        new_name_lower = new_name.lower() if new_name else ""

        # --- GOAT Life displacement ---
        if is_goat_rank and old_name and goat_keyword_lower in old_name_lower:
            if not new_name or goat_keyword_lower not in new_name_lower:
                entry = {"city": city, "locality": locality, "rank": rank,
                         "was": old_name, "now": new_name or "MISSING"}
                goat_displaced.append(entry)
                k = f"{city}|{rank}"
                goat_displaced_localities[k] = goat_displaced_localities.get(k, 0) + 1

        # --- GOAT Life recovery ---
        if is_goat_rank and new_name and goat_keyword_lower in new_name_lower:
            if not old_name or goat_keyword_lower not in old_name_lower:
                goat_recovered.append({"city": city, "locality": locality,
                                       "rank": rank, "product": new_name})

        # --- Competitor intrusion into ranks 1-4 ---
        if is_goat_rank and new_name and goat_keyword_lower not in new_name_lower and new_name not in ("N/A", "Not Available", "Location Error"):
            if not old_name or goat_keyword_lower in old_name_lower:
                entry = {"city": city, "locality": locality, "rank": rank, "intruder": new_name}
                rank_intrusions.append(entry)
                k = f"{new_name[:30]}|{city}"
                rank_intrusion_localities[k] = rank_intrusion_localities.get(k, 0) + 1
```

In `aggregate_changes` (line 236), change:

```python
        if name not in seen_new and GOAT_KEYWORD not in name:
```

to:

```python
        if name not in seen_new and GOAT_KEYWORD.lower() not in name.lower():
```

In `build_email_html` (line 369), change:

```python
        if GOAT_KEYWORD not in x["product"] and
```

to:

```python
        if GOAT_KEYWORD.lower() not in x["product"].lower() and
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest test_shelf_monitor.py -v -k case_insensitive`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "fix: match GOAT_KEYWORD case-insensitively"
```

---

## Task 5: Price parsing decimal fix

**Files:**
- Modify: `shelf_monitor.py:95-99` (`extract_price`)
- Modify: `shelf_monitor.py` (add `format_price` helper), and its three usages in `build_email_html` (lines 360-362)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `extract_price(price_str) -> float | None` — now returns `float` instead of `int`.
- Produces: `format_price(value: float) -> str` — later tasks (none) don't depend on this, but `build_email_html` uses it for display.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def test_extract_price_handles_decimal():
    assert sm.extract_price("₹119.50") == 119.5


def test_extract_price_handles_whole_number():
    assert sm.extract_price("₹119") == 119.0


def test_extract_price_handles_na():
    assert sm.extract_price("N/A") is None


def test_format_price_whole_number():
    assert sm.format_price(119.0) == "119"


def test_format_price_decimal():
    assert sm.format_price(119.5) == "119.50"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k "extract_price or format_price"`
Expected: FAIL — `test_extract_price_handles_decimal` fails with `assert 119 == 119.5` (current regex `r"(\d+)"` captures only `"119"`, and current code returns `int`). `test_format_price_*` fail with `AttributeError: module 'shelf_monitor' has no attribute 'format_price'`.

- [ ] **Step 3: Implement**

Replace `extract_price` (lines 95-99) from:

```python
def extract_price(price_str):
    if pd.isna(price_str) or str(price_str) in ("N/A", "nan", ""):
        return None
    m = re.search(r"(\d+)", str(price_str).replace(",", ""))
    return int(m.group(1)) if m else None
```

to:

```python
def extract_price(price_str):
    if pd.isna(price_str) or str(price_str) in ("N/A", "nan", ""):
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", str(price_str).replace(",", ""))
    return float(m.group(1)) if m else None
```

Add a new `format_price` function directly after `extract_price`:

```python
def format_price(value):
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}"
```

In `build_email_html`, replace the price-changes table row rendering (lines 357-363) from:

```python
        for k, item in list(seen.items())[:15]:
            direction = "▼" if item["change"] < 0 else "▲"
            color = "#e53e3e" if item["change"] < 0 else "#38a169"
            html += f'<tr><td>{item["product"][:38]}</td>'
            html += f'<td>₹{item["old_price"]}</td><td>₹{item["new_price"]}</td>'
            html += f'<td style="color:{color};font-weight:bold">{direction}₹{abs(item["change"])}</td>'
            html += f'<td>{item["city"]}</td></tr>'
```

to:

```python
        for k, item in list(seen.items())[:15]:
            direction = "▼" if item["change"] < 0 else "▲"
            color = "#e53e3e" if item["change"] < 0 else "#38a169"
            html += f'<tr><td>{item["product"][:38]}</td>'
            html += f'<td>₹{format_price(item["old_price"])}</td><td>₹{format_price(item["new_price"])}</td>'
            html += f'<td style="color:{color};font-weight:bold">{direction}₹{format_price(abs(item["change"]))}</td>'
            html += f'<td>{item["city"]}</td></tr>'
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v -k "extract_price or format_price"`
Expected: PASS (5 passed)

- [ ] **Step 5: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "fix: preserve decimal prices instead of truncating to int"
```

---

## Task 6: Name-based change detection rewrite (core fix + rank movement)

This is the largest task — it replaces the rank-keyed snapshot with a name-keyed one and adds `rank_moved` detection. Regression coverage for the existing GOAT displacement/recovery/intrusion behavior is included since this task changes their underlying data source.

**Files:**
- Modify: `shelf_monitor.py:102-118` (`build_shelf_snapshot`)
- Modify: `shelf_monitor.py:121-205` (`detect_changes`)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Produces: `build_shelf_snapshot(df) -> dict` — key changes from `(city, locality, rank)` to `(city, locality, product_name)`; value changes from `{"name": ..., "price": ...}` to `{"rank": ..., "price": ...}`.
- Produces: `detect_changes(df_new, df_old) -> dict` — same top-level keys as before (`goat_displaced`, `goat_displaced_localities`, `goat_recovered`, `rank_intrusions`, `rank_intrusion_localities`, `new_competitors`, `gone_competitors`, `price_changes`) **plus a new key `rank_moved`**: a list of `{"city", "locality", "product", "old_rank", "new_rank", "is_goat"}` dicts, one per product whose rank changed by `>= RANK_THRESHOLD` between snapshots at the same locality.

- [ ] **Step 1: Write the failing tests**

Add to `test_shelf_monitor.py`:

```python
def _row(city, locality, rank, name, price):
    return {"City": city, "Locality": locality, "Rank": rank,
            "Product Name": name, "Selling Price": price}


def test_snapshot_keyed_by_product_name():
    df = pd.DataFrame([_row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119")])
    snap = sm.build_shelf_snapshot(df)
    assert snap[("Mumbai", "Bandra", "GOAT Life Mocha Marvel")]["rank"] == 1
    assert snap[("Mumbai", "Bandra", "GOAT Life Mocha Marvel")]["price"] == 119.0


def test_insertion_does_not_cascade_false_positives():
    # Old week: 3 products at ranks 5, 6, 7.
    df_old = pd.DataFrame([
        _row("Mumbai", "Bandra", 5, "Prustlr Discovery Protein Oats", "449"),
        _row("Mumbai", "Bandra", 6, "Quaker Rolled Oats", "86"),
        _row("Mumbai", "Bandra", 7, "Saffola Masala Oats", "199"),
    ])
    # New week: same 3 products still present, unchanged, but a new product
    # is inserted at rank 5, pushing the other three down by one slot.
    df_new = pd.DataFrame([
        _row("Mumbai", "Bandra", 5, "ProOats High Protein", "89"),
        _row("Mumbai", "Bandra", 6, "Prustlr Discovery Protein Oats", "449"),
        _row("Mumbai", "Bandra", 7, "Quaker Rolled Oats", "86"),
        _row("Mumbai", "Bandra", 8, "Saffola Masala Oats", "199"),
    ])

    changes = sm.detect_changes(df_new, df_old)

    # Only the genuinely new product should be reported as new.
    new_names = {c["product"] for c in changes["new_competitors"]}
    assert new_names == {"ProOats High Protein"}
    # Nothing should be reported as gone — all three pre-existing products
    # are still present, just shifted.
    assert changes["gone_competitors"] == []


def test_rank_moved_detected_above_threshold():
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 5, "Prustlr Discovery Protein Oats", "449")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 3, "Prustlr Discovery Protein Oats", "449")])

    changes = sm.detect_changes(df_new, df_old)

    assert len(changes["rank_moved"]) == 1
    moved = changes["rank_moved"][0]
    assert moved["product"] == "Prustlr Discovery Protein Oats"
    assert moved["old_rank"] == 5
    assert moved["new_rank"] == 3
    assert moved["is_goat"] is False


def test_rank_moved_not_flagged_below_threshold():
    # RANK_THRESHOLD from config.json is 1, so a move of exactly 1 rank
    # should still be flagged; this test uses a 0-rank "move" (no change)
    # which must never be flagged.
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 5, "Prustlr Discovery Protein Oats", "449")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 5, "Prustlr Discovery Protein Oats", "449")])

    changes = sm.detect_changes(df_new, df_old)

    assert changes["rank_moved"] == []


def test_goat_displaced_still_detected_with_name_keying():
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 1, "Prustlr Discovery Protein Oats", "449")])

    changes = sm.detect_changes(df_new, df_old)

    assert len(changes["goat_displaced"]) == 1
    assert changes["goat_displaced"][0]["was"] == "GOAT Life Mocha Marvel"


def test_rank_intrusion_still_detected_with_name_keying():
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 4, "GOAT Life Almond Kulfi", "119")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 4, "Prustlr Discovery Protein Oats", "449")])

    changes = sm.detect_changes(df_new, df_old)

    assert len(changes["rank_intrusions"]) == 1
    assert changes["rank_intrusions"][0]["intruder"] == "Prustlr Discovery Protein Oats"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k "snapshot_keyed or cascade or rank_moved or still_detected"`
Expected: FAIL — `test_snapshot_keyed_by_product_name` fails (current snapshot key is `(city, locality, rank)`, so the lookup key in the test doesn't exist / `KeyError`). `test_rank_moved_*` fail with `KeyError: 'rank_moved'` (key doesn't exist in the returned dict yet). `test_insertion_does_not_cascade_false_positives` fails because the current rank-keyed logic reports the shifted products as new+gone pairs.

- [ ] **Step 3: Implement**

Replace `build_shelf_snapshot` (lines 102-118) from:

```python
def build_shelf_snapshot(df):
    """
    Returns a dict: {(City, Locality, Rank): {name, price}}
    Only for numeric ranks (skips 'N/A' error rows).
    """
    snap = {}
    for _, row in df.iterrows():
        try:
            rank = int(row["Rank"])
        except (ValueError, TypeError):
            continue
        key = (str(row["City"]), str(row["Locality"]), rank)
        snap[key] = {
            "name": str(row["Product Name"]).strip(),
            "price": extract_price(row.get("Selling Price")),
        }
    return snap
```

to:

```python
def build_shelf_snapshot(df):
    """
    Returns a dict: {(City, Locality, Product Name): {rank, price}}
    Only for numeric ranks (skips 'N/A' error rows).
    """
    snap = {}
    for _, row in df.iterrows():
        try:
            rank = int(row["Rank"])
        except (ValueError, TypeError):
            continue
        name = str(row["Product Name"]).strip()
        key = (str(row["City"]), str(row["Locality"]), name)
        snap[key] = {
            "rank": rank,
            "price": extract_price(row.get("Selling Price")),
        }
    return snap
```

Replace `detect_changes` (lines 121-205) from:

```python
def detect_changes(df_new, df_old):
    snap_new = build_shelf_snapshot(df_new)
    snap_old = build_shelf_snapshot(df_old)

    all_keys_new = set(snap_new.keys())
    all_keys_old = set(snap_old.keys())
    all_keys = all_keys_new | all_keys_old

    # Track changes grouped by type
    goat_displaced    = []   # GOAT Life product no longer at expected rank
    goat_recovered    = []   # GOAT Life returned to a rank
    new_competitors   = []   # Brand new product at a rank slot
    gone_competitors  = []   # Product disappeared from rank slot
    rank_intrusions   = []   # Competitor moved into GOAT's rank zone (1-4)
    price_changes     = []   # Any price change >= threshold

    # Cities × localities to count occurrences
    goat_displaced_localities = {}
    rank_intrusion_localities = {}

    for key in all_keys:
        city, locality, rank = key
        new_entry = snap_new.get(key)
        old_entry = snap_old.get(key)

        new_name  = new_entry["name"]  if new_entry else None
        old_name  = old_entry["name"]  if old_entry else None
        new_price = new_entry["price"] if new_entry else None
        old_price = old_entry["price"] if old_entry else None

        is_goat_rank = rank in [1, 2, 3, 4]

        goat_keyword_lower = GOAT_KEYWORD.lower()
        old_name_lower = old_name.lower() if old_name else ""
        new_name_lower = new_name.lower() if new_name else ""

        # --- GOAT Life displacement ---
        if is_goat_rank and old_name and goat_keyword_lower in old_name_lower:
            if not new_name or goat_keyword_lower not in new_name_lower:
                entry = {"city": city, "locality": locality, "rank": rank,
                         "was": old_name, "now": new_name or "MISSING"}
                goat_displaced.append(entry)
                k = f"{city}|{rank}"
                goat_displaced_localities[k] = goat_displaced_localities.get(k, 0) + 1

        # --- GOAT Life recovery ---
        if is_goat_rank and new_name and goat_keyword_lower in new_name_lower:
            if not old_name or goat_keyword_lower not in old_name_lower:
                goat_recovered.append({"city": city, "locality": locality,
                                       "rank": rank, "product": new_name})

        # --- Competitor intrusion into ranks 1-4 ---
        if is_goat_rank and new_name and goat_keyword_lower not in new_name_lower and new_name not in ("N/A", "Not Available", "Location Error"):
            if not old_name or goat_keyword_lower in old_name_lower:
                entry = {"city": city, "locality": locality, "rank": rank, "intruder": new_name}
                rank_intrusions.append(entry)
                k = f"{new_name[:30]}|{city}"
                rank_intrusion_localities[k] = rank_intrusion_localities.get(k, 0) + 1

        # --- New product at this rank ---
        if new_name and not old_name and new_name not in ("N/A", "Not Available", "Location Error"):
            new_competitors.append({"city": city, "locality": locality,
                                    "rank": rank, "product": new_name})

        # --- Product disappeared ---
        if old_name and not new_name and old_name not in ("N/A", "Not Available", "Location Error"):
            gone_competitors.append({"city": city, "locality": locality,
                                     "rank": rank, "product": old_name})

        # --- Price change ---
        if new_price and old_price and abs(new_price - old_price) >= PRICE_THRESHOLD:
            if new_name and new_name not in ("N/A", "Not Available", "Location Error"):
                price_changes.append({
                    "city": city, "locality": locality, "rank": rank,
                    "product": new_name,
                    "old_price": old_price, "new_price": new_price,
                    "change": new_price - old_price,
                })

    return {
        "goat_displaced": goat_displaced,
        "goat_displaced_localities": goat_displaced_localities,
        "goat_recovered": goat_recovered,
        "rank_intrusions": rank_intrusions,
        "rank_intrusion_localities": rank_intrusion_localities,
        "new_competitors": new_competitors,
        "gone_competitors": gone_competitors,
        "price_changes": price_changes,
    }
```

to:

```python
def detect_changes(df_new, df_old):
    snap_new = build_shelf_snapshot(df_new)
    snap_old = build_shelf_snapshot(df_old)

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
        old_entry = snap_old.get(key)

        new_rank  = new_entry["rank"]  if new_entry else None
        old_rank  = old_entry["rank"]  if old_entry else None
        new_price = new_entry["price"] if new_entry else None
        old_price = old_entry["price"] if old_entry else None

        name_lower = name.lower()
        is_goat = goat_keyword_lower in name_lower
        is_placeholder = name in ("N/A", "Not Available", "Location Error")

        # --- New product at this locality ---
        if new_entry and not old_entry and not is_placeholder:
            new_competitors.append({"city": city, "locality": locality,
                                    "rank": new_rank, "product": name})

        # --- Product disappeared from this locality ---
        if old_entry and not new_entry and not is_placeholder:
            gone_competitors.append({"city": city, "locality": locality,
                                     "rank": old_rank, "product": name})

        # --- Rank movement for a product present in both weeks ---
        if new_entry and old_entry and new_rank != old_rank and not is_placeholder:
            if abs(new_rank - old_rank) >= RANK_THRESHOLD:
                rank_moved.append({"city": city, "locality": locality, "product": name,
                                   "old_rank": old_rank, "new_rank": new_rank, "is_goat": is_goat})

        # --- GOAT Life displaced from ranks 1-4 ---
        if not is_placeholder and is_goat and old_entry and old_rank in [1, 2, 3, 4]:
            if not new_entry or new_rank not in [1, 2, 3, 4]:
                entry = {"city": city, "locality": locality, "rank": old_rank,
                         "was": name, "now": (name if new_entry else "MISSING")}
                goat_displaced.append(entry)
                k = f"{city}|{old_rank}"
                goat_displaced_localities[k] = goat_displaced_localities.get(k, 0) + 1

        # --- GOAT Life recovered into ranks 1-4 ---
        if not is_placeholder and is_goat and new_entry and new_rank in [1, 2, 3, 4]:
            if not old_entry or old_rank not in [1, 2, 3, 4]:
                goat_recovered.append({"city": city, "locality": locality,
                                       "rank": new_rank, "product": name})

        # --- Competitor intrusion into ranks 1-4 ---
        if not is_placeholder and not is_goat and new_entry and new_rank in [1, 2, 3, 4]:
            if not old_entry or old_rank not in [1, 2, 3, 4]:
                entry = {"city": city, "locality": locality, "rank": new_rank, "intruder": name}
                rank_intrusions.append(entry)
                k = f"{name[:30]}|{city}"
                rank_intrusion_localities[k] = rank_intrusion_localities.get(k, 0) + 1

        # --- Price change ---
        if new_price and old_price and abs(new_price - old_price) >= PRICE_THRESHOLD and not is_placeholder:
            price_changes.append({
                "city": city, "locality": locality, "rank": new_rank,
                "product": name,
                "old_price": old_price, "new_price": new_price,
                "change": new_price - old_price,
            })

    return {
        "goat_displaced": goat_displaced,
        "goat_displaced_localities": goat_displaced_localities,
        "goat_recovered": goat_recovered,
        "rank_intrusions": rank_intrusions,
        "rank_intrusion_localities": rank_intrusion_localities,
        "rank_moved": rank_moved,
        "new_competitors": new_competitors,
        "gone_competitors": gone_competitors,
        "price_changes": price_changes,
    }
```

Note the GOAT displacement rule changed slightly in a way worth calling out explicitly: the old rank-keyed version checked "is *this rank slot* still GOAT" (i.e. it could flag displacement even if GOAT just swapped ranks 1↔2), whereas the name-keyed version checks "did *this specific GOAT product* leave the 1-4 zone." A GOAT product moving from rank 1 to rank 2 is no longer a "displacement" (it's still in the zone — it'll show up in `rank_moved` instead if the move is significant), which is more accurate to what the business cares about ("did we lose one of our 4 slots to a competitor") than the old logic.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS (all tests, including all tests from Tasks 1-5)

- [ ] **Step 5: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "fix: key change detection by product name instead of rank slot

Fixes false-positive new/gone cascades when a product is inserted
mid-list, and adds rank_moved detection using the previously-unused
RANK_THRESHOLD config value."
```

---

## Task 7: Email template rank-movement section + remove dead `summary`/`aggregate_changes`

**Files:**
- Modify: `shelf_monitor.py:208-243` (delete `aggregate_changes`)
- Modify: `shelf_monitor.py:249` (`build_email_html` signature)
- Modify: `shelf_monitor.py:333-347` (insert new rank-movement section after the intrusions section)
- Modify: `shelf_monitor.py:596-615` (`main`, remove `summary` computation and argument)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- Removes: `aggregate_changes(changes) -> dict` (dead code — computed but never read).
- Changes: `build_email_html(changes, new_date, old_date) -> str` (drops the unused `summary` parameter).

- [ ] **Step 1: Write the failing test**

Add to `test_shelf_monitor.py`:

```python
def test_build_email_html_includes_rank_movement_section():
    changes = {
        "goat_displaced": [], "goat_displaced_localities": {},
        "goat_recovered": [], "rank_intrusions": [], "rank_intrusion_localities": {},
        "rank_moved": [{"city": "Mumbai", "locality": "Bandra", "product": "Prustlr Discovery Protein Oats",
                        "old_rank": 5, "new_rank": 3, "is_goat": False}],
        "new_competitors": [], "gone_competitors": [], "price_changes": [],
    }

    html = sm.build_email_html(changes, "2026-07-01", "2026-06-24")

    assert "Rank Movement" in html
    assert "Prustlr Discovery Protein Oats" in html
    assert "5" in html and "3" in html
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest test_shelf_monitor.py -v -k rank_movement_section`
Expected: FAIL — `TypeError: build_email_html() missing 1 required positional argument: 'old_date'` (current signature is `build_email_html(changes, summary, new_date, old_date)`, so calling with 3 args misaligns/errors).

- [ ] **Step 3: Implement**

Delete `aggregate_changes` entirely (lines 208-243):

```python
def aggregate_changes(changes):
    """Summarise raw changes into city-level counts for cleaner reporting."""
    summary = {}

    for item in changes["goat_displaced"]:
        city = item["city"]
        summary.setdefault(city, {"displaced": 0, "intrusions": [], "price_drops": [], "new_brands": []})
        summary[city]["displaced"] += 1

    for item in changes["rank_intrusions"]:
        city = item["city"]
        summary.setdefault(city, {"displaced": 0, "intrusions": [], "price_drops": [], "new_brands": []})
        entry = f"{item['intruder'][:35]} at rank {item['rank']}"
        if entry not in summary[city]["intrusions"]:
            summary[city]["intrusions"].append(entry)

    for item in changes["price_changes"]:
        city = item["city"]
        summary.setdefault(city, {"displaced": 0, "intrusions": [], "price_drops": [], "new_brands": []})
        direction = "▼" if item["change"] < 0 else "▲"
        entry = f"{item['product'][:30]} {direction}₹{abs(item['change'])} (₹{item['old_price']}→₹{item['new_price']})"
        if entry not in summary[city]["price_drops"]:
            summary[city]["price_drops"].append(entry)

    # Deduplicate new competitors by name (not per locality)
    seen_new = set()
    for item in changes["new_competitors"]:
        name = item["product"]
        if name not in seen_new and GOAT_KEYWORD.lower() not in name.lower():
            seen_new.add(name)
            city = item["city"]
            summary.setdefault(city, {"displaced": 0, "intrusions": [], "price_drops": [], "new_brands": []})
            if name not in summary[city]["new_brands"]:
                summary[city]["new_brands"].append(name[:40])

    return summary
```

(Just delete this whole function — nothing else calls it after this task.)

Change the `build_email_html` signature (line 249) from:

```python
def build_email_html(changes, summary, new_date, old_date):
```

to:

```python
def build_email_html(changes, new_date, old_date):
```

Insert a new "Rank Movement" section into `build_email_html` immediately after the existing "Competitors in GOAT Territory" section (i.e. right after the `rank_intrusions` block that ends at line 346 with `html += '</div>'`, before the "Price changes" comment at line 348):

```python
    # Rank movement (any product, any rank, above threshold)
    if changes["rank_moved"]:
        html += '<div class="section"><h2>📈 Rank Movement</h2>'
        seen_moves = set()
        for item in sorted(changes["rank_moved"], key=lambda x: -abs(x["new_rank"] - x["old_rank"])):
            move_key = f"{item['product'][:35]}|{item['city']}"
            if move_key in seen_moves:
                continue
            seen_moves.add(move_key)
            direction = "▲" if item["new_rank"] < item["old_rank"] else "▼"
            css_class = "info-item" if item["is_goat"] else "warn-item"
            html += (f'<div class="{css_class}"><strong>{item["product"][:35]}</strong> '
                      f'({item["city"]}) — rank {item["old_rank"]} {direction} {item["new_rank"]}</div>')
        html += '</div>'
```

Modify `main()` — remove the `summary = aggregate_changes(changes)` call and the `summary` argument to `build_email_html`. Change (lines 596-615) from:

```python
    if df_new is not None:
        logging.info("\n🔍 Detecting changes...")
        changes = detect_changes(df_new, df_old)
        summary = aggregate_changes(changes)

        logging.info(f"  GOAT rank disruptions : {len(changes['goat_displaced'])}")
        logging.info(f"  Competitor intrusions : {len(changes['rank_intrusions'])}")
        logging.info(f"  Price changes         : {len(changes['price_changes'])}")
        logging.info(f"  New products          : {len(changes['new_competitors'])}")

        # 4. Email
        total_changes = len(changes["goat_displaced"]) + len(changes["rank_intrusions"])
        if total_changes > 0:
            subject = f"🔴 GOAT Life Shelf Alert — {total_changes} changes detected ({new_date})"
        else:
            subject = f"✅ GOAT Life Shelf Monitor — All Clear ({new_date})"

        logging.info(f"\n📧 Sending: {subject}")
        html_body = build_email_html(changes, summary, new_date, old_date)
        send_gmail(subject, html_body)
```

to:

```python
    if df_new is not None:
        logging.info("\n🔍 Detecting changes...")
        changes = detect_changes(df_new, df_old)

        logging.info(f"  GOAT rank disruptions : {len(changes['goat_displaced'])}")
        logging.info(f"  Competitor intrusions : {len(changes['rank_intrusions'])}")
        logging.info(f"  Price changes         : {len(changes['price_changes'])}")
        logging.info(f"  New products          : {len(changes['new_competitors'])}")

        # 4. Email
        total_changes = len(changes["goat_displaced"]) + len(changes["rank_intrusions"])
        if total_changes > 0:
            subject = f"🔴 GOAT Life Shelf Alert — {total_changes} changes detected ({new_date})"
        else:
            subject = f"✅ GOAT Life Shelf Monitor — All Clear ({new_date})"

        logging.info(f"\n📧 Sending: {subject}")
        html_body = build_email_html(changes, new_date, old_date)
        send_gmail(subject, html_body)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS (all tests)

- [ ] **Step 5: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "feat: add rank-movement email section; remove dead aggregate_changes/summary"
```

---

## Task 8: Dashboard SKU trend matching + generalized rank-#1 stat card

**Files:**
- Modify: `shelf_monitor.py` inside `generate_dashboard` (SKU-matching loop and the `mocha`/`rank1_count` block)
- Test: `test_shelf_monitor.py`

**Interfaces:**
- No signature changes (uses the `history_folder, goat_skus, dashboard_output` signature from Task 3).

- [ ] **Step 1: Write the failing test**

Add to `test_shelf_monitor.py`:

```python
def test_dashboard_sku_matching_does_not_misattribute_unrelated_products(tmp_path):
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

    html = dashboard_path.read_text(encoding="utf-8")
    # The average rank for "Almond Kulfi" should be exactly 1 (only the GOAT
    # product), not averaged with the unrelated rank-9 "Kulfi" drink mix.
    assert '"data":[1.0]' in html.replace(" ", "")


def test_dashboard_rank1_card_counts_any_goat_sku(tmp_path):
    history = tmp_path / "hist"
    history.mkdir()
    df = pd.DataFrame([
        _row("Mumbai", "Bandra", 1, "GOAT Life High Protein Overnight Instant Oats Mocha Marvel", "119"),
        _row("Delhi", "Saket", 1, "GOAT Life High Protein Overnight Instant Oats Choco Hazelnut", "69"),
        _row("Chennai", "T Nagar", 2, "GOAT Life High Protein Overnight Instant Oats Almond Kulfi", "119"),
    ])
    df.to_excel(history / "2026-07-01.xlsx", index=False)

    dashboard_path = tmp_path / "dash.html"
    goat_skus = [
        "GOAT Life High Protein Overnight Instant Oats Mocha Marvel",
        "GOAT Life High Protein Overnight Instant Oats Choco Hazelnut",
        "GOAT Life High Protein Overnight Instant Oats Almond Kulfi",
    ]
    sm.generate_dashboard(str(history), goat_skus, str(dashboard_path))

    html = dashboard_path.read_text(encoding="utf-8")
    assert '<div class="num">2</div>' in html
    assert "GOAT Life SKU is #1 this week" in html
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest test_shelf_monitor.py -v -k dashboard`
Expected: FAIL — `test_dashboard_sku_matching_does_not_misattribute_unrelated_products` fails because current code matches on `short.split()[-1]` = `"Kulfi"`, which also matches `"Rasna Kulfi Flavour Drink Mix"`, pulling the average away from `1.0`. `test_dashboard_rank1_card_counts_any_goat_sku` fails because the current hardcoded card only checks `"Mocha"`, giving `1` not `2`, and the label still reads "Mocha Marvel is #1".

- [ ] **Step 3: Implement**

Inside `generate_dashboard`, replace the per-SKU matching loop from:

```python
        for sku in goat_skus:
            # Short name for display
            short = sku.split("Instant Oats")[-1].strip() if "Instant Oats" in sku else sku[-20:]
            trend_data.setdefault(short, {})

            sku_rows = df[df["Product Name"].str.contains(short.split()[-1], na=False, case=False)]
            if len(sku_rows) > 0:
                try:
                    avg_rank = pd.to_numeric(sku_rows["Rank"], errors="coerce").mean()
                    trend_data[short][week] = round(avg_rank, 2) if not pd.isna(avg_rank) else None
                except:
                    trend_data[short][week] = None
            else:
                trend_data[short][week] = None
```

to:

```python
        for sku in goat_skus:
            # Short name for display
            short = sku.split("Instant Oats")[-1].strip() if "Instant Oats" in sku else sku[-20:]
            trend_data.setdefault(short, {})

            sku_rows = df[df["Product Name"].str.contains(re.escape(sku), na=False, case=False)]
            if len(sku_rows) > 0:
                avg_rank = pd.to_numeric(sku_rows["Rank"], errors="coerce").mean()
                trend_data[short][week] = round(avg_rank, 2) if not pd.isna(avg_rank) else None
            else:
                trend_data[short][week] = None
```

(The bare `except:` is also removed here since it's no longer reachable — `pd.to_numeric(..., errors="coerce")` already handles non-numeric ranks without raising, and a bare `except:` silently swallowing unrelated bugs is worth dropping while touching this block.)

Replace the hardcoded rank-#1 stat block from:

```python
    # Count localities where Mocha Marvel is rank 1
    mocha = latest_df[(latest_df["Product Name"].str.contains("Mocha", na=False)) &
                      (latest_df["Rank"] == 1)]
    rank1_count = len(mocha)
```

to:

```python
    # Count localities where any GOAT Life SKU is rank 1
    goat_sku_pattern = "|".join(re.escape(sku) for sku in goat_skus)
    rank1_rows = latest_df[
        latest_df["Product Name"].str.contains(goat_sku_pattern, na=False, case=False) &
        (pd.to_numeric(latest_df["Rank"], errors="coerce") == 1)
    ]
    rank1_count = len(rank1_rows)
```

Update the stat card label further down (currently `"Localities where Mocha Marvel is #1 this week"`) to `"Localities where a GOAT Life SKU is #1 this week"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest test_shelf_monitor.py -v`
Expected: PASS (full suite)

- [ ] **Step 5: Commit**

```bash
git add shelf_monitor.py test_shelf_monitor.py
git commit -m "fix: match dashboard SKU trends on full SKU name, generalize rank-1 stat card"
```

---

## Final verification

- [ ] Run the full test suite once more: `pytest test_shelf_monitor.py -v` — expect all tests passing.
- [ ] Manually run `python shelf_monitor.py` against real (or realistic sample) `shelf_history/` data if available, and open the generated `shelf_dashboard.html` in a browser to confirm it renders without errors and the new "GOAT Life SKU is #1" card and SKU trend lines look correct.
- [ ] Confirm `git status` shows `config.secrets.json` as untracked/ignored (not staged) if a git repo has been initialized for this project.
