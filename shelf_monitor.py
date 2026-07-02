"""
Shelf Monitor — GOAT Life Blinkit Watch
----------------------------------------
Run AFTER scrape_blinkit_goatlife.py completes.

What this does:
  1. Archives today's scrape into shelf_history/YYYY-MM-DD.xlsx
  2. Compares it against last week's archived file
  3. Sends a Gmail alert summarising what changed
  4. Regenerates the HTML trend dashboard

Setup (one-time):
  - Edit config.secrets.json with your Gmail address and App Password
  - To get a Gmail App Password:
      Google Account → Security → 2-Step Verification → App passwords
      Select "Mail" and generate a 16-character password
"""

import sys
sys.stdout.reconfigure(encoding='utf-8')

import os, json, glob, shutil, smtplib, ssl, re, logging, math
import pandas as pd
from datetime import date, datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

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
PRICE_THRESHOLD_PCT = cfg["alert_rules"]["price_change_threshold_pct"]
RANK_THRESHOLD      = cfg["alert_rules"]["rank_change_threshold"]
GOAT_KEYWORD        = cfg["alert_rules"]["goat_brand_keyword"]
GOAT_SKUS           = cfg["goat_skus"]
# Must exactly match SEARCH_TERMS[0] in scrape_blinkit_goatlife.py — if these
# two ever drift, detect_changes() silently filters to an empty frame and
# reports the entire shelf as "gone" with no error.
BRAND_SEARCH_TERM   = cfg["search_terms"]["brand"]
CATEGORY_SEARCH_TERMS = cfg["search_terms"]["category"]

LOG_PATH = os.path.join(SCRIPT_DIR, "shelf_monitor.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.FileHandler(LOG_PATH, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)

os.makedirs(HISTORY_FOLDER, exist_ok=True)

# ─────────────────────────────────────────────
# STEP 1 — Archive today's scrape
# ─────────────────────────────────────────────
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


# ─────────────────────────────────────────────
# STEP 2 — Load the two most recent files
# ─────────────────────────────────────────────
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


# ─────────────────────────────────────────────
# STEP 3 — Change detection
# ─────────────────────────────────────────────
def extract_price(price_str):
    if pd.isna(price_str) or str(price_str) in ("N/A", "nan", ""):
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", str(price_str).replace(",", ""))
    return float(m.group(1)) if m else None


def format_price(value):
    if value == int(value):
        return str(int(value))
    return f"{value:.2f}"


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


def _filter_to_brand_search(df, label):
    # An empty scrape (e.g. a week with zero rows) can produce a DataFrame
    # with no columns at all, so guard the filter on column presence. A
    # non-empty frame missing the column is unexpected (corrupted write,
    # wrong file loaded, column renamed elsewhere) — warn so it's visible
    # in the logs instead of silently treating every row as brand-search.
    if "Search Term" not in df.columns:
        if not df.empty:
            logging.warning(
                f"⚠️  {label} data has {len(df)} rows but no 'Search Term' column — "
                "treating all rows as brand-search data. Expected for pre-category-search "
                "archives; unexpected otherwise and worth investigating."
            )
        return df
    return df[df["Search Term"] == BRAND_SEARCH_TERM]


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


def not_serviceable_localities(df):
    """Returns {(City, Locality)} for rows the scraper marked Not Serviceable."""
    if "Product Name" not in df.columns:
        return set()
    ns = df[df["Product Name"] == "Not Serviceable"]
    return set(zip(ns["City"], ns["Locality"]))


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


def load_drop_calendar(path):
    """Returns the set of SKU names currently between drops, or an empty
    set if the file doesn't exist or can't be parsed (no active pauses is
    the safe default — a malformed hand-edited file must not take down the
    whole weekly run, just disable suppression for that run)."""
    if not os.path.exists(path):
        return set()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return set(data.get("paused_skus", []))
    except Exception:
        logging.warning(
            f"⚠️  Failed to parse {path} — treating as no active drop pauses. "
            "Check the file for a JSON syntax error or unexpected structure."
        )
        return set()


def detect_changes(df_new, df_old, locality_value=None, drop_calendar=None):
    df_new_brand = _filter_to_brand_search(df_new, "new")
    df_old_brand = _filter_to_brand_search(df_old, "old")
    snap_new = build_shelf_snapshot(df_new_brand)
    snap_old = build_shelf_snapshot(df_old_brand)

    ns_new = not_serviceable_localities(df_new_brand)
    locality_value = locality_value or {}
    drop_calendar = drop_calendar or set()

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
        old_entry = snap_old.get(key)

        new_rank  = new_entry["rank"]  if new_entry else None
        old_rank  = old_entry["rank"]  if old_entry else None
        new_price = new_entry["price"] if new_entry else None
        old_price = old_entry["price"] if old_entry else None

        name_lower = name.lower()
        is_goat = goat_keyword_lower in name_lower
        is_placeholder = name in ("N/A", "Not Available", "Location Error")
        loc_value = locality_value.get((city, locality))

        # --- New product at this locality ---
        if new_entry and not old_entry and not is_placeholder:
            new_competitors.append({"city": city, "locality": locality,
                                    "rank": new_rank, "product": name})

        # --- Product disappeared from this locality ---
        if old_entry and not new_entry and not is_placeholder:
            if not (is_goat and name in drop_calendar):
                gone_competitors.append({"city": city, "locality": locality,
                                         "rank": old_rank, "product": name, "is_goat": is_goat,
                                         "locality_value": loc_value})

        # --- Rank movement for a product present in both weeks ---
        if new_entry and old_entry and new_rank != old_rank and not is_placeholder:
            if abs(new_rank - old_rank) >= RANK_THRESHOLD:
                rank_moved.append({"city": city, "locality": locality, "product": name,
                                   "old_rank": old_rank, "new_rank": new_rank, "is_goat": is_goat})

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

        # --- GOAT Life recovered into ranks 1-4 ---
        if not is_placeholder and is_goat and new_entry and new_rank in [1, 2, 3, 4]:
            if not old_entry or old_rank not in [1, 2, 3, 4]:
                goat_recovered.append({"city": city, "locality": locality,
                                       "rank": new_rank, "product": name})

        # --- Competitor intrusion into ranks 1-4 ---
        if not is_placeholder and not is_goat and new_entry and new_rank in [1, 2, 3, 4]:
            if not old_entry or old_rank not in [1, 2, 3, 4]:
                entry = {"city": city, "locality": locality, "rank": new_rank, "intruder": name,
                         "locality_value": loc_value}
                rank_intrusions.append(entry)
                k = f"{name[:30]}|{city}"
                rank_intrusion_localities[k] = rank_intrusion_localities.get(k, 0) + 1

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


# ─────────────────────────────────────────────
# STEP 4 — Gmail Alert
# ─────────────────────────────────────────────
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
            score = lv["icp_score"]
            if isinstance(score, (int, float)) and math.isnan(score):
                return -1
            return score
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


def build_email_html(changes, new_date, old_date):
    goat_gone_count = len([g for g in changes["gone_competitors"] if g["is_goat"]])
    total_displaced = len(changes["goat_displaced"]) + goat_gone_count
    total_intrusions = len(set(
        f"{x['city']}|{x['intruder']}" for x in changes["rank_intrusions"]
    ))
    total_price = len(changes["price_changes"])

    severity = "🟢 ALL CLEAR" if total_displaced == 0 and total_intrusions == 0 else \
               "🟡 CHANGES DETECTED" if total_displaced == 0 else \
               "🔴 GOAT LIFE SHELF DISRUPTED"

    narrative_html = "<br>".join(generate_narrative_summary(changes))

    html = f"""
<!DOCTYPE html>
<html>
<head>
<style>
  body {{ font-family: Arial, sans-serif; background: #f5f5f5; color: #1a1a1a; }}
  .container {{ max-width: 620px; margin: 0 auto; background: white; }}
  .header {{ background: #0d0d0d; color: white; padding: 28px 32px; }}
  .header h1 {{ margin: 0; font-size: 22px; }}
  .header .sub {{ color: #aaa; font-size: 13px; margin-top: 6px; }}
  .severity {{ padding: 16px 32px; font-size: 17px; font-weight: bold;
               background: {'#fff0f0' if '🔴' in severity else '#fffbe6' if '🟡' in severity else '#f0fff4'}; }}
  .section {{ padding: 20px 32px; border-bottom: 1px solid #eee; }}
  .section h2 {{ font-size: 14px; color: #666; text-transform: uppercase;
                 letter-spacing: 0.1em; margin-bottom: 12px; }}
  .alert-item {{ background: #fff5f5; border-left: 3px solid #e53e3e;
                 padding: 10px 14px; margin-bottom: 8px; font-size: 13px; }}
  .warn-item  {{ background: #fffbeb; border-left: 3px solid #d69e2e;
                 padding: 10px 14px; margin-bottom: 8px; font-size: 13px; }}
  .info-item  {{ background: #f0fff4; border-left: 3px solid #38a169;
                 padding: 10px 14px; margin-bottom: 8px; font-size: 13px; }}
  .stat-row {{ display: flex; gap: 12px; margin: 12px 0; }}
  .stat {{ flex: 1; background: #f8f8f8; padding: 12px; text-align: center; }}
  .stat .num {{ font-size: 28px; font-weight: bold; color: #0d0d0d; }}
  .stat .lbl {{ font-size: 11px; color: #888; margin-top: 4px; }}
  .footer {{ padding: 16px 32px; font-size: 11px; color: #aaa; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  th {{ background: #f0f0f0; padding: 8px; text-align: left; }}
  td {{ padding: 8px; border-bottom: 1px solid #f0f0f0; }}
</style>
</head>
<body>
<div class="container">

  <div class="header">
    <h1>🐐 GOAT Life — Shelf Monitor</h1>
    <div class="sub">Blinkit Brand Search: "Goat Life" &nbsp;|&nbsp; {old_date} → {new_date}</div>
  </div>

  <div class="severity">{severity}</div>

  <div class="section">
    <p style="font-size:14px; line-height:1.6; margin:0 0 12px 0;">{narrative_html}</p>
  </div>

  <div class="section">
    <div class="stat-row">
      <div class="stat">
        <div class="num" style="color:{'#e53e3e' if total_displaced > 0 else '#38a169'}">{total_displaced}</div>
        <div class="lbl">GOAT rank disruptions</div>
      </div>
      <div class="stat">
        <div class="num" style="color:{'#d69e2e' if total_intrusions > 0 else '#38a169'}">{total_intrusions}</div>
        <div class="lbl">Competitor intrusions</div>
      </div>
      <div class="stat">
        <div class="num">{total_price}</div>
        <div class="lbl">Price changes ≥₹{PRICE_THRESHOLD}</div>
      </div>
    </div>
  </div>
"""

    # GOAT displaced
    if changes["goat_displaced"]:
        html += '<div class="section"><h2>🔴 GOAT Life Rank Disruptions</h2>'
        by_city = {}
        for item in changes["goat_displaced"]:
            by_city.setdefault(item["city"], []).append(item)
        for city, items in sorted(by_city.items()):
            html += f'<div class="alert-item"><strong>{city}</strong> — {len(items)} localities affected<br>'
            ranks = sorted(set(i["rank"] for i in items))
            html += f'Affected ranks: {", ".join(str(r) for r in ranks)}<br>'
            sample = items[0]
            html += f'Sample: {sample["locality"]} | Was: {sample["was"][:35]} → Now: {sample["now"][:35]}</div>'
        html += '</div>'

    # Competitor intrusions into ranks 1-4
    if changes["rank_intrusions"]:
        html += '<div class="section"><h2>🟡 Competitors in GOAT Territory (Ranks 1–4)</h2>'
        by_intruder = {}
        for item in changes["rank_intrusions"]:
            k = f"{item['intruder'][:35]}"
            by_intruder.setdefault(k, {"cities": set(), "ranks": set(), "count": 0})
            by_intruder[k]["cities"].add(item["city"])
            by_intruder[k]["ranks"].add(item["rank"])
            by_intruder[k]["count"] += 1
        for name, data in sorted(by_intruder.items(), key=lambda x: -x[1]["count"]):
            html += f'<div class="warn-item"><strong>{name}</strong><br>'
            html += f'{data["count"]} localities | Cities: {", ".join(sorted(data["cities"]))} | Ranks: {sorted(data["ranks"])}</div>'
        html += '</div>'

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

    # Price changes
    if changes["price_changes"]:
        html += f'<div class="section"><h2>💰 Price Changes (≥₹{PRICE_THRESHOLD})</h2>'
        seen = {}
        for item in changes["price_changes"]:
            k = item["product"][:40]
            if k not in seen:
                seen[k] = item
        html += '<table><tr><th>Product</th><th>Old</th><th>New</th><th>Δ</th><th>City</th></tr>'
        for k, item in list(seen.items())[:15]:
            direction = "▼" if item["change"] < 0 else "▲"
            color = "#e53e3e" if item["change"] < 0 else "#38a169"
            html += f'<tr><td>{item["product"][:38]}</td>'
            html += f'<td>₹{format_price(item["old_price"])}</td><td>₹{format_price(item["new_price"])}</td>'
            html += f'<td style="color:{color};font-weight:bold">{direction}₹{format_price(abs(item["change"]))}</td>'
            html += f'<td>{item["city"]}</td></tr>'
        html += '</table></div>'

    # New brands
    new_brand_names = list(dict.fromkeys([
        x["product"][:45] for x in changes["new_competitors"]
        if GOAT_KEYWORD.lower() not in x["product"].lower() and
        x["product"] not in ("N/A", "Not Available", "Location Error")
    ]))
    if new_brand_names:
        html += '<div class="section"><h2>🆕 New Products Appeared</h2>'
        for name in new_brand_names[:8]:
            html += f'<div class="info-item">{name}</div>'
        html += '</div>'

    # Products no longer listed
    if changes["gone_competitors"]:
        html += '<div class="section"><h2>🚪 No Longer Listed</h2>'
        seen_gone = set()
        for item in changes["gone_competitors"]:
            k = f"{item['product'][:35]}|{item['city']}"
            if k in seen_gone:
                continue
            seen_gone.add(k)
            css_class = "alert-item" if item["is_goat"] else "warn-item"
            html += (f'<div class="{css_class}"><strong>{item["product"][:35]}</strong> '
                      f'— last seen rank {item["rank"]} in {item["city"]} ({item["locality"]})</div>')
        html += '</div>'

    # All clear footer
    if total_displaced == 0 and total_intrusions == 0:
        html += '''<div class="section">
            <div class="info-item" style="font-size:15px; text-align:center;">
                ✅ GOAT Life holds ranks 1–4 across all monitored localities.<br>
                No competitor has moved into your shelf space this week.
            </div>
        </div>'''

    html += f'''
  <div class="footer">
    Shelf Monitor — auto-generated {datetime.now().strftime("%d %b %Y %H:%M")}<br>
    Comparing {old_date} vs {new_date} | GOAT Life Blinkit Brand Search Monitor
  </div>
</div>
</body>
</html>
'''
    return html


def send_gmail(subject, html_body):
    if GMAIL_APP_PASSWORD == "YOUR_16_CHAR_APP_PASSWORD":
        logging.warning("⚠️  Gmail not configured. Skipping email. Edit config.secrets.json.")
        return

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = GMAIL_SENDER
    msg["To"]      = ", ".join(RECIPIENTS)
    msg.attach(MIMEText(html_body, "html"))

    context = ssl.create_default_context()
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=context) as server:
            server.login(GMAIL_SENDER, GMAIL_APP_PASSWORD)
            server.sendmail(GMAIL_SENDER, RECIPIENTS, msg.as_string())
        logging.info(f"✅ Email sent to: {', '.join(RECIPIENTS)}")
    except Exception:
        logging.exception("❌ Gmail error")
        raise


# ─────────────────────────────────────────────
# STEP 5 — HTML Dashboard Generator
# ─────────────────────────────────────────────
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
        # First week of tracking — no prior week to diff against yet. Reuse
        # generate_narrative_summary's own all-clear fallback (an empty
        # changes dict has no threats) rather than inventing separate copy,
        # so the two code paths stay in sync; prefix a note explaining why
        # there's no severity banner yet.
        empty_changes = {"goat_displaced": [], "gone_competitors": [], "rank_intrusions": []}
        narrative_html = "First week of tracking — no prior week to compare against yet.<br>" + \
            "<br>".join(generate_narrative_summary(empty_changes))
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
        icp_path = os.path.join(SCRIPT_DIR, "localities_master_serviceable.xlsx")
        locality_value = load_locality_value(icp_path) if os.path.exists(icp_path) else {}
        drop_calendar = load_drop_calendar(os.path.join(SCRIPT_DIR, "drop_calendar.json"))
        changes = detect_changes(df_new, df_old, locality_value=locality_value, drop_calendar=drop_calendar)
        old_date = os.path.basename(files[-2]).replace(".xlsx", "")

    _generate_overview_page(latest_df, latest_week, len(files), goat_skus, changes, old_date, paths["overview"])
    _generate_alerts_page(changes, history_folder, latest_week, old_date, paths["alerts"])
    _generate_trends_page(files, goat_skus, history_folder, paths["trends"])
    _generate_locality_page(latest_df, latest_week, history_folder, paths["locality"])

    logging.info(f"✅ Dashboard → {paths['overview']} (+ Alerts, Trends, Locality Detail)")


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────
def main():
    logging.info("\n" + "="*60)
    logging.info("  GOAT LIFE SHELF MONITOR")
    logging.info("="*60 + "\n")

    # 1. Archive
    archived = archive_todays_scrape(GOATLIFE_OUTPUT, HISTORY_FOLDER)

    # 2. Load two most recent
    df_new, df_old, new_date, old_date = load_two_most_recent(HISTORY_FOLDER)

    # 3. Compare
    if df_new is not None:
        logging.info("\n🔍 Detecting changes...")
        drop_calendar = load_drop_calendar(os.path.join(SCRIPT_DIR, "drop_calendar.json"))
        icp_path = os.path.join(SCRIPT_DIR, "localities_master_serviceable.xlsx")
        locality_value = load_locality_value(icp_path) if os.path.exists(icp_path) else {}
        changes = detect_changes(df_new, df_old, locality_value=locality_value, drop_calendar=drop_calendar)

        logging.info(f"  GOAT rank disruptions : {len(changes['goat_displaced'])}")
        logging.info(f"  Competitor intrusions : {len(changes['rank_intrusions'])}")
        logging.info(f"  Price changes         : {len(changes['price_changes'])}")
        logging.info(f"  New products          : {len(changes['new_competitors'])}")

        # 4. Email
        goat_gone_count = len([g for g in changes["gone_competitors"] if g["is_goat"]])
        total_changes = len(changes["goat_displaced"]) + len(changes["rank_intrusions"]) + goat_gone_count
        if total_changes > 0:
            subject = f"🔴 GOAT Life Shelf Alert — {total_changes} changes detected ({new_date})"
        else:
            subject = f"✅ GOAT Life Shelf Monitor — All Clear ({new_date})"

        logging.info(f"\n📧 Sending: {subject}")
        html_body = build_email_html(changes, new_date, old_date)
        send_gmail(subject, html_body)

    # 5. Dashboard
    logging.info("\n📊 Generating dashboard...")
    generate_dashboard(HISTORY_FOLDER, GOAT_SKUS, DASHBOARD_OUTPUT)

    logging.info("\n" + "="*60)
    logging.info("  MONITOR COMPLETE")
    logging.info("="*60 + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logging.exception("Shelf monitor run failed")
        sys.exit(1)
