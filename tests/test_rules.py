from surv.rules import alerts, get_alert

EXPECTED = {  # alert id -> (rule, symbol, first account)
    "ALR-1214-01": ("SPOOF", "HXRB", "PROP-EQ-07"),
    "ALR-1214-02": ("SPOOF", "OLMX", "MM-OLM-02"),
    "ALR-1214-03": ("SPOOF", "PNVG", "PROP-EQ-19"),
    "ALR-1214-04": ("WASH", "QVNB", "CLI-5140"),
    "ALR-1214-05": ("WASH", "CSDN", "ALG-EXE-04"),
    "ALR-1214-06": ("WASH", "PNVG", "AM-FUND-21"),
    "ALR-1214-07": ("FRONT", "TRLW", "STAFF-T03"),
    "ALR-1214-08": ("FRONT", "TRLW", "PROP-ALG-11"),
    "ALR-1214-09": ("CLOSE", "BRMQ", "HF-2207"),
    "ALR-1214-10": ("CLOSE", "CSDN", "IDX-3310"),
    "ALR-1214-11": ("INSIDER", "KSTV", "IND-7731"),
    "ALR-1214-12": ("INSIDER", "KSTV", "IND-8102"),
}


def test_exactly_the_planted_alerts():
    got = {a["alert_id"]: (a["rule"], a["symbol"], a["accounts"][0]) for a in alerts()}
    assert got == EXPECTED


def test_background_trading_is_not_flagged():
    flagged = {acct for a in alerts() for acct in a["accounts"]}
    assert not any(a.startswith("CLI-60") and a != "CLI-6001" for a in flagged)
    assert "CLI-6110" not in flagged  # the regular KSTV buyer


def test_key_metrics():
    spoof = get_alert("ALR-1214-01")["metrics"]
    assert spoof["episodes"] == 4 and spoof["genuine_to_cancelled_size_ratio"] <= 0.2
    mm = get_alert("ALR-1214-02")["metrics"]
    assert mm["genuine_to_cancelled_size_ratio"] >= 0.5          # two-sided quoting
    front = get_alert("ALR-1214-07")["metrics"]
    assert front["linked_to_handling_trader"] and front["unwound_same_day_qty"] == 15_000
    assert get_alert("ALR-1214-08")["metrics"]["parent_created_before_receipt"]
    assert get_alert("ALR-1214-04")["metrics"]["no_change_in_beneficial_ownership"]
    assert get_alert("ALR-1214-06")["metrics"]["cross_refs"] == ["XT-2026-1214-03"]
    ins = get_alert("ALR-1214-11")["metrics"]
    assert ins["first_ever_trade_in_symbol"] and ins["estimated_profit_at_next_open_usd"] > 400_000
