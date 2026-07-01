import json
import logging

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
         "Product Name": "Goat Life Mocha Marvel", "Selling Price": "119"},
    ])
    df_new = pd.DataFrame([
        {"City": "Mumbai", "Locality": "Bandra", "Rank": 1,
         "Product Name": "Prustlr Discovery Protein Oats", "Selling Price": "449"},
    ])

    changes = sm.detect_changes(df_new, df_old)

    assert len(changes["goat_displaced"]) == 1
    assert changes["goat_displaced"][0]["was"] == "Goat Life Mocha Marvel"
