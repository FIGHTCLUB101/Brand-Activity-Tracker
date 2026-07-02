import json
import logging
import os

import pytest
import pandas as pd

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


def test_detect_changes_matches_goat_keyword_case_insensitively():
    df_old = pd.DataFrame([
        {"City": "Mumbai", "Locality": "Bandra", "Rank": 1,
         "Product Name": "Goat Life Mocha Marvel", "Selling Price": "119",
         "Search Term": "Goat Life"},
    ])
    df_new = pd.DataFrame([
        {"City": "Mumbai", "Locality": "Bandra", "Rank": 1,
         "Product Name": "Prustlr Discovery Protein Oats", "Selling Price": "449",
         "Search Term": "Goat Life"},
    ])

    changes = sm.detect_changes(df_new, df_old)

    assert len(changes["goat_displaced"]) == 1
    assert changes["goat_displaced"][0]["was"] == "Goat Life Mocha Marvel"


def _row(city, locality, rank, name, price, search_term="Goat Life"):
    return {"City": city, "Locality": locality, "Rank": rank,
            "Product Name": name, "Selling Price": price,
            "Search Term": search_term}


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


def test_goat_moving_within_zone_not_flagged_as_displaced():
    # GOAT SKU moves from rank 1 to rank 2 — still inside the 1-4 GOAT zone,
    # so it must NOT be reported as displaced. It should still show up as a
    # rank movement (RANK_THRESHOLD from config.json is 1, so a 1-rank move
    # meets the threshold).
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 2, "GOAT Life Mocha Marvel", "119")])

    changes = sm.detect_changes(df_new, df_old)

    assert changes["goat_displaced"] == []
    assert len(changes["rank_moved"]) == 1
    moved = changes["rank_moved"][0]
    assert moved["product"] == "GOAT Life Mocha Marvel"
    assert moved["old_rank"] == 1
    assert moved["new_rank"] == 2
    assert moved["is_goat"] is True


def test_rank_intrusion_still_detected_with_name_keying():
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 4, "GOAT Life Almond Kulfi", "119")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 4, "Prustlr Discovery Protein Oats", "449")])

    changes = sm.detect_changes(df_new, df_old)

    assert len(changes["rank_intrusions"]) == 1
    assert changes["rank_intrusions"][0]["intruder"] == "Prustlr Discovery Protein Oats"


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


def test_build_email_html_price_threshold_is_interpolated():
    # Regression test: the "Price Changes" section header used a plain string
    # instead of an f-string, so "{PRICE_THRESHOLD}" leaked into the email
    # verbatim instead of being replaced with the configured value (20).
    changes = {
        "goat_displaced": [], "goat_displaced_localities": {},
        "goat_recovered": [], "rank_intrusions": [], "rank_intrusion_localities": {},
        "rank_moved": [], "new_competitors": [], "gone_competitors": [],
        "price_changes": [{"city": "Mumbai", "locality": "Bandra", "rank": 1,
                           "product": "Prustlr Discovery Protein Oats",
                           "old_price": 449.0, "new_price": 469.0, "change": 20.0}],
    }

    html = sm.build_email_html(changes, "2026-07-01", "2026-06-24")

    assert "≥₹20" in html
    assert "{PRICE_THRESHOLD}" not in html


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

    trends_path = dashboard_path.parent / "shelf_dashboard_trends.html"
    # The real chart data assertion moves to Task 6, which builds the real
    # Trends page — this task only needs to confirm the Trends page exists
    # as a sibling file (the chart itself is a stub here).
    assert trends_path.exists()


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


def test_gone_competitors_tagged_with_is_goat():
    df_old = pd.DataFrame([
        _row("Mumbai", "Bandra", 6, "True Elements Wholegrain Rolled Oats", "109"),
        _row("Mumbai", "Bandra", 8, "GOAT Life High Protein Overnight Instant Oats Almond Kulfi", "119"),
    ])
    df_new = pd.DataFrame([])

    changes = sm.detect_changes(df_new, df_old)

    gone_by_name = {g["product"]: g for g in changes["gone_competitors"]}
    assert gone_by_name["True Elements Wholegrain Rolled Oats"]["is_goat"] is False
    assert gone_by_name["GOAT Life High Protein Overnight Instant Oats Almond Kulfi"]["is_goat"] is True


def test_build_email_html_includes_gone_products_section():
    changes = {
        "goat_displaced": [], "goat_displaced_localities": {},
        "goat_recovered": [], "rank_intrusions": [], "rank_intrusion_localities": {},
        "rank_moved": [],
        "new_competitors": [],
        "gone_competitors": [{"city": "Mumbai", "locality": "Bandra", "rank": 6,
                              "product": "True Elements Wholegrain Rolled Oats", "is_goat": False}],
        "price_changes": [],
    }

    html = sm.build_email_html(changes, "2026-07-01", "2026-06-24")

    assert "No Longer Listed" in html
    assert "True Elements Wholegrain Rolled" in html


def test_goat_product_going_fully_missing_counts_toward_severity():
    # A GOAT product that vanishes entirely (not just displaced from ranks 1-4)
    # should still register as a real loss of shelf presence.
    changes = {
        "goat_displaced": [], "goat_displaced_localities": {},
        "goat_recovered": [], "rank_intrusions": [], "rank_intrusion_localities": {},
        "rank_moved": [],
        "new_competitors": [],
        "gone_competitors": [{"city": "Mumbai", "locality": "Bandra", "rank": 8,
                              "product": "GOAT Life High Protein Overnight Instant Oats Almond Kulfi",
                              "is_goat": True}],
        "price_changes": [],
    }

    html = sm.build_email_html(changes, "2026-07-01", "2026-06-24")

    assert "GOAT LIFE SHELF DISRUPTED" in html
    assert '<div class="num" style="color:#e53e3e">1</div>' in html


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

    # Category-search row present only in last week's category-search poll
    # (a completely normal week-to-week fluctuation for an unrelated search
    # term — build_shelf_snapshot keys on (City, Locality, Product Name), so
    # this row never shares a key with a brand-search row; the only way it
    # can leak into brand-only detection is via presence/absence diffing,
    # e.g. being wrongly reported as a "gone competitor"). This must not
    # register as a change against the brand-search shelf at all.
    category_row_old = _row("Mumbai", "Bandra", 1, "Yogabar High Protein Oats", "199",
                             search_term="high protein oats")

    df_old_mixed = pd.concat([df_old_brand_only, pd.DataFrame([category_row_old])], ignore_index=True)
    df_new_mixed = df_new_brand_only

    changes_brand_only = sm.detect_changes(df_new_brand_only, df_old_brand_only)
    changes_mixed = sm.detect_changes(df_new_mixed, df_old_mixed)

    assert changes_mixed["goat_displaced"] == changes_brand_only["goat_displaced"]
    assert changes_mixed["new_competitors"] == changes_brand_only["new_competitors"]
    assert changes_mixed["gone_competitors"] == changes_brand_only["gone_competitors"]


def test_detect_changes_warns_when_nonempty_frame_missing_search_term(caplog):
    # A non-empty frame missing "Search Term" is unexpected (corrupted write,
    # wrong file loaded, column renamed elsewhere) and should be logged loudly
    # even though detection still proceeds by treating all rows as brand-search.
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119")])
    df_old = df_old.drop(columns=["Search Term"])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119")])
    df_new = df_new.drop(columns=["Search Term"])

    with caplog.at_level(logging.WARNING):
        sm.detect_changes(df_new, df_old)

    assert "no 'Search Term' column" in caplog.text


def test_detect_changes_no_warning_for_empty_frame_missing_search_term(caplog):
    # An empty scrape (zero rows) legitimately produces a DataFrame with no
    # columns at all. This is expected weekly behavior, not a bug, so it
    # should stay silent rather than log a warning every time.
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119")])
    df_new = pd.DataFrame([])

    with caplog.at_level(logging.WARNING):
        sm.detect_changes(df_new, df_old)

    assert "no 'Search Term' column" not in caplog.text


def test_goat_displaced_now_label_does_not_repeat_same_name():
    # When a GOAT product is pushed out of ranks 1-4 but is still listed
    # (just at a worse rank), the old "now" label repeated the exact same
    # product name as "was", which read as "Was: X -> Now: X" (confusing).
    df_old = pd.DataFrame([_row("Mumbai", "Bandra", 3, "GOAT Life Mocha Marvel", "119")])
    df_new = pd.DataFrame([_row("Mumbai", "Bandra", 6, "GOAT Life Mocha Marvel", "119")])

    changes = sm.detect_changes(df_new, df_old)

    assert len(changes["goat_displaced"]) == 1
    entry = changes["goat_displaced"][0]
    assert entry["was"] == "GOAT Life Mocha Marvel"
    assert entry["now"] != entry["was"]
    assert "6" in entry["now"]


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


def test_load_drop_calendar_returns_empty_set_and_warns_on_malformed_json(tmp_path, caplog):
    # A hand-edited drop_calendar.json with a JSON syntax error (e.g. trailing
    # comma) must not take down the whole weekly run — fall back to no active
    # pauses and log a warning so the problem is visible.
    calendar_file = tmp_path / "drop_calendar.json"
    calendar_file.write_text('{"paused_skus": ["GOAT Life Mocha Marvel",]}', encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        result = sm.load_drop_calendar(str(calendar_file))

    assert result == set()
    assert "Failed to parse" in caplog.text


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


def test_generate_narrative_summary_nan_locality_value_is_lowest_priority():
    # load_locality_value() (Workstream B) reads icp_score off a pandas row
    # via .get(...), which yields NaN (a float, not None) for unmatched
    # localities. A NaN-scored entry must never beat a real score, even
    # when it appears first in the list (NaN comparisons in max() are
    # always False, so an unguarded NaN could otherwise "stick" as champion).
    changes = {
        "goat_displaced": [],
        "rank_intrusions": [
            {"city": "Bangalore", "locality": "BTM Layout", "rank": 3,
             "intruder": "Prustlr Discovery Protein Oats",
             "locality_value": {"icp_score": float("nan"), "icp_verdict": "GO", "gtm_action": "PUSH-NOW"}},
            {"city": "Mumbai", "locality": "Andheri", "rank": 2,
             "intruder": "Yoga Bar Golden Oats",
             "locality_value": {"icp_score": 22.0, "icp_verdict": "WAIT", "gtm_action": "HOLD"}},
        ],
        "gone_competitors": [],
    }
    result = sm.generate_narrative_summary(changes)
    assert "Yoga Bar" in result[0]


def test_generate_narrative_summary_ties_broken_by_name_frequency():
    # When two entries share the same icp_score, the more frequently
    # recurring product name (across this week's threat entries) wins
    # the lead sentence.
    changes = {
        "goat_displaced": [],
        "rank_intrusions": [
            {"city": "Chennai", "locality": "Adyar", "rank": 4,
             "intruder": "Yoga Bar Golden Oats",
             "locality_value": {"icp_score": 50.0, "icp_verdict": "WAIT", "gtm_action": "HOLD"}},
            {"city": "Bangalore", "locality": "BTM Layout", "rank": 3,
             "intruder": "Prustlr Discovery Protein Oats",
             "locality_value": {"icp_score": 50.0, "icp_verdict": "WAIT", "gtm_action": "HOLD"}},
            {"city": "Mumbai", "locality": "Andheri", "rank": 2,
             "intruder": "Prustlr Discovery Protein Oats",
             "locality_value": {"icp_score": 50.0, "icp_verdict": "WAIT", "gtm_action": "HOLD"}},
        ],
        "gone_competitors": [],
    }
    result = sm.generate_narrative_summary(changes)
    # Prustlr recurs twice (Bangalore + Mumbai) vs Yoga Bar's single
    # occurrence, so Prustlr must win the tie despite Yoga Bar appearing
    # first in the list.
    assert "Prustlr" in result[0]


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


def test_generate_dashboard_overview_narrative_prioritizes_by_icp_score(tmp_path, monkeypatch):
    # Proves generate_dashboard() actually loads and wires locality_value
    # into detect_changes() (Task 4 built the wiring, this test locks it
    # in). Without the wiring, generate_narrative_summary would fall back
    # to pure frequency tie-breaking and would lead with "Product B" (it
    # is displaced twice vs. "Product A" displaced once). With a real ICP
    # fixture present at SCRIPT_DIR, Product A's locality (Bangalore/BTM
    # Layout) has a high icp_score and must win the lead sentence instead.
    monkeypatch.setattr(sm, "SCRIPT_DIR", str(tmp_path))

    icp_file = tmp_path / "localities_master_serviceable.xlsx"
    pd.DataFrame([
        {"AREA": "BTM Layout, Bangalore", "ADDRESS": "Bangalore",
         "icp_score": 90.0, "icp_verdict": "GO", "gtm_action": "PUSH-NOW"},
    ]).to_excel(icp_file, index=False)

    history = tmp_path / "hist"
    history.mkdir()
    pd.DataFrame([
        _row("Bangalore", "BTM Layout", 1, "GOAT Life Product A", "119"),
        _row("Mumbai", "Bandra", 1, "GOAT Life Product B", "119"),
        _row("Delhi", "CP", 1, "GOAT Life Product B", "119"),
    ]).to_excel(history / "2026-06-24.xlsx", index=False)
    pd.DataFrame([
        # Product A stays listed but drops out of the top 4 (no rank-1-4
        # competitor takes its place) — this fires exactly one
        # goat_displaced event for Bangalore, with no tied rank_intrusion
        # candidate, so the icp_score comparison below is unambiguous.
        _row("Bangalore", "BTM Layout", 5, "GOAT Life Product A", "119"),
        _row("Mumbai", "Bandra", 1, "Competitor Y", "129"),
        _row("Delhi", "CP", 1, "Competitor Z", "129"),
    ]).to_excel(history / "2026-07-01.xlsx", index=False)

    dashboard_output = str(tmp_path / "shelf_dashboard.html")
    goat_skus = ["GOAT Life Product A", "GOAT Life Product B"]
    sm.generate_dashboard(str(history), goat_skus, dashboard_output)

    html = open(dashboard_output, encoding="utf-8").read()
    # Product B was displaced twice (higher frequency) vs. Product A once,
    # so frequency-only tie-breaking would lead with Product B. The lead
    # sentence must instead name Product A, whose locality carries the
    # higher icp_score, and must carry the GO-locality verdict note that
    # only appears when locality_value was actually threaded through.
    narrative = html.split("<div class=\"narrative\">", 1)[1].split("</div>", 1)[0]
    assert "GOAT Life Product A" in narrative
    assert "GO locality" in narrative
    # The other (lower-value) events are summarized, not named — confirming
    # Product B never became the lead sentence.
    assert "GOAT Life Product B" not in narrative
    assert "6 other change" in narrative


def test_generate_dashboard_respects_drop_calendar_paused_skus(tmp_path, monkeypatch):
    # Proves generate_dashboard() loads and passes drop_calendar to detect_changes.
    # Without the fix, a paused SKU would show as goat_displaced in the dashboard
    # while the email (which correctly passes drop_calendar) shows all-clear.
    # This test verifies that paused SKUs are suppressed from the changes detected.
    monkeypatch.setattr(sm, "SCRIPT_DIR", str(tmp_path))

    # Create drop_calendar.json with a paused SKU
    drop_calendar_file = tmp_path / "drop_calendar.json"
    drop_calendar_file.write_text('{"paused_skus": ["GOAT Life Mocha Marvel"]}')

    history = tmp_path / "hist"
    history.mkdir()
    pd.DataFrame([
        _row("Mumbai", "Bandra", 1, "GOAT Life Mocha Marvel", "119"),
        _row("Mumbai", "Bandra", 2, "GOAT Life Oats", "99"),
    ]).to_excel(history / "2026-06-24.xlsx", index=False)
    pd.DataFrame([
        # Mocha Marvel is paused (intentionally pulled from market) - should not
        # be flagged as displaced in dashboard. Oats still present at rank 2.
        _row("Mumbai", "Bandra", 2, "GOAT Life Oats", "99"),
    ]).to_excel(history / "2026-07-01.xlsx", index=False)

    dashboard_output = str(tmp_path / "shelf_dashboard.html")
    goat_skus = ["GOAT Life Mocha Marvel", "GOAT Life Oats"]
    sm.generate_dashboard(str(history), goat_skus, dashboard_output)

    html = open(dashboard_output, encoding="utf-8").read()
    # The paused SKU (Mocha Marvel) should be suppressed from goat_displaced.
    # The narrative should show all-clear since no active SKU was actually displaced.
    # If drop_calendar is not passed through, Mocha Marvel would appear as displaced,
    # causing the narrative to show "disrupted" instead of all-clear.
    narrative = html.split("<div class=\"narrative\">", 1)[1].split("</div>", 1)[0]
    assert "✅" in narrative or "GOAT Life holds ranks" in narrative
    assert "Mocha Marvel" not in narrative  # Paused SKU should not appear in narrative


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
