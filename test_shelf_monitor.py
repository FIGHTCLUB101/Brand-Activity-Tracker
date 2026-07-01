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
