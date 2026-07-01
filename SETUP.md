# GOAT Life Shelf Monitor — Setup Guide

## What This Is
A weekly automated system that watches GOAT Life's Blinkit shelf,
detects changes, and sends you a Gmail summary.

---

## Files
```
SCRAPE/
├── scrape_blinkit_goatlife.py      ← existing scraper (unchanged)
├── scrape_blinkit_oats.py          ← existing scraper (unchanged)
├── Run_Blinkit_GoatLife_Scraper.bat ← existing (still works standalone)
├── Run_Weekly_Monitor.bat          ← NEW: runs scraper + monitor together
│
└── shelf_monitor/
    ├── shelf_monitor.py            ← NEW: compare + email + dashboard
    ├── config.json                 ← NEW: your settings (edit this)
    ├── SETUP.md                    ← this file
    └── shelf_history/              ← auto-created: dated archive of each week's scrape
        ├── 2026-07-06.xlsx
        ├── 2026-07-13.xlsx
        └── ...
```

---

## One-Time Setup

### Step 1 — Gmail App Password
1. Go to myaccount.google.com
2. Security → 2-Step Verification (enable if not already)
3. Security → App passwords
4. Select "Mail" → Generate
5. Copy the 16-character password

### Step 2 — Edit config.json
Open `shelf_monitor/config.json` and fill in:
```json
{
  "gmail": {
    "sender_email": "your.email@gmail.com",
    "app_password": "xxxx xxxx xxxx xxxx",
    "recipients": ["your.email@gmail.com", "yash@goatlife.co.in"]
  }
}
```
The `sender_email` and the Gmail account you generated the App Password from
must be the same account.

### Step 3 — Folder check
Make sure `C:\Users\singh\Desktop\SCRAPE\shelf_monitor\` exists
and contains `shelf_monitor.py` and `config.json`.
The `shelf_history\` folder is created automatically on first run.

---

## Every Week

**Option A — Run manually (recommended to start):**
Double-click `Run_Weekly_Monitor.bat`
- Runs the scraper (~2-3 hours)
- Solves CAPTCHA if prompted (beep alert)
- Archives this week's data
- Compares to last week
- Sends Gmail alert
- Regenerates `shelf_dashboard.html`

**Option B — Windows Task Scheduler (fully automatic):**
1. Search "Task Scheduler" in Start menu
2. Create Basic Task → Name: "GOAT Shelf Monitor"
3. Trigger: Weekly, Sunday 11:00 PM
4. Action: Start a program → `C:\Users\singh\Desktop\SCRAPE\Run_Weekly_Monitor.bat`
5. ✅ Make sure your laptop is on and not asleep Sunday nights

---

## What You'll Receive in Gmail

**If nothing changed:**
> ✅ GOAT Life Shelf Monitor — All Clear (2026-07-13)
> GOAT Life holds ranks 1–4 across all monitored localities.

**If something changed:**
> 🔴 GOAT Life Shelf Alert — 3 changes detected (2026-07-13)
> - Mumbai: Prustlr moved into rank 3 (23 localities)
> - Yoga Bar dropped price ▼₹30 in Chennai
> - New product "ProteinX Oats" appeared at rank 6 in Bangalore

---

## Dashboard
After each run, open `shelf_dashboard.html` in any browser.
Shows rank trends per SKU over time (line charts).
No internet needed — fully local, works offline.

---

## Notes
- First run: only archives. Need TWO weeks of data before comparisons start.
- The scraper is unchanged. It still saves to `blinkit_goatlife_data.xlsx`.
  The monitor copies it to `shelf_history/YYYY-MM-DD.xlsx` automatically.
- If the scraper fails midway, resume by running `scrape_blinkit_goatlife.py`
  again directly — the resume logic is already built in.
