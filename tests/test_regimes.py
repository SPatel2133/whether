"""Settlement regimes: one source per event, one source per config, and unknown wordings rejected.

The Weather Company sentence is checked against real contracts by hash (tests/fixtures/weather_company_rules.json)."""
import copy
import json
from datetime import date
from pathlib import Path

import pytest

from forecast_lab import config as C
from forecast_lab import contracts, dataset, pooled, replay, v4
from forecast_lab import evaluation as E
from forecast_lab import reasons as R
from forecast_lab.util import sha256_bytes
from tests.synth import RULE, TWC_RULE, markets

EVENT, DAY = "KXHIGHNY-26SEP15", date(2026, 9, 15)
CUT = replay.cutoff_utc(DAY, "14:00")
ROOT = Path(__file__).resolve().parents[1]
REAL = json.loads((ROOT / "tests" / "fixtures" / "weather_company_rules.json").read_text())


def board(rule=TWC_RULE):
    return markets(EVENT, (DAY.year, DAY.month, DAY.day), rule=rule)


def normalize(ms, regime=contracts.TWC, phrase="Central Park"):
    return contracts.normalize_event(EVENT, ms, CUT, station_phrase=phrase, regime=regime)[0]


@pytest.mark.parametrize("text,expected", [
    ("as reported by the National Weather Service's Climatological Report (Daily)", "NWS"),
    ("as reported by The Weather Company", "TWC"),
    ("as reported by The Weather Company, or if unavailable the National Weather Service", "UNKNOWN"),
    ("as reported by NWS's Daily Climate Report", "UNKNOWN"),
    ("as reported by AccuWeather", "UNKNOWN"),
    ("", None),
    (None, None),
])
def test_a_text_belongs_to_the_one_source_it_names(text, expected):
    assert contracts.rule_regime(text) == expected


def test_weather_company_event_is_accepted_only_by_a_weather_company_config():
    accepted = normalize(board())
    assert accepted["regime"] == "TWC" and accepted["reasons"] == [] and accepted["partition_ok"]
    assert R.OTHER_REGIME in normalize(board(), regime=contracts.NWS)["reasons"]


def test_nws_event_is_rejected_by_a_weather_company_config():
    assert normalize(board(RULE), regime=contracts.NWS)["reasons"] == []
    assert R.OTHER_REGIME in normalize(board(RULE))["reasons"]


@pytest.mark.parametrize("code", sorted(REAL["events"]))
def test_real_contracts_of_every_v4_city_are_accepted(code):
    cfg, day = C.load(ROOT / "configs" / "v4-live-1400.toml"), date.fromisoformat(REAL["event_date"])
    place, event = v4.city(cfg, code), REAL["events"][code]
    rows = []
    for contract in event["contracts"]:
        low, high = contract["floor_strike"], contract["cap_strike"]
        cond = {"between": f"between {low}-{high}°", "greater": f"greater than {low}°", "less": f"less than {high}°"}
        text = TWC_RULE.format(place=event["place"], mon3=day.strftime("%b"), d=day.day, y=day.year,
                               cond=cond[contract["strike_type"]])
        assert sha256_bytes(text.encode()) == contract["rules_primary_sha256"]  # this is the sentence Kalshi published
        rows.append({**contract, "rules_primary": text})
    assert event["event_id"] == contracts.event_ticker(place["series"], day)
    record, _ = contracts.normalize_event(event["event_id"], rows, v4.cutoff(cfg, place, day),
                                          station_phrase=place["phrase"], regime=cfg["registered"]["regime"])
    assert record["reasons"] == [] and record["partition_ok"] and len(record["buckets"]) == 6


def test_records_say_whether_the_weather_company_wording_was_confirmed():
    record = normalize(board())
    assert record["wording_confirmed"] is True and record["parse_version"] == "rules-twc-v1"
    nws = normalize(board(RULE), regime=contracts.NWS)
    assert "wording_confirmed" not in nws and nws["parse_version"] == "rules-v1"


def test_event_with_both_sources_across_contracts_is_rejected_by_either_config():
    mixed = board()
    mixed[2]["rules_primary"] = board(RULE)[2]["rules_primary"]
    for regime in (contracts.NWS, contracts.TWC):
        record = normalize(mixed, regime=regime)
        assert record["regime"] == "MIXED" and R.MISSING_RULE_EVIDENCE in record["reasons"]


@pytest.mark.parametrize("old,new", [
    ("maximum temperature", "minimum temperature"),
    ("maximum temperature", "maximum hourly temperature"),
    ("according to The Weather Company", "as reported by The Weather Company"),
    ("according to The Weather Company", "according to The Weather Company's forecast"),
    ("Sep 15, 2026", "Sep 16, 2026"),
    ("for Sep 15, 2026, ", ""),
    ("(CLINYC) ", ""),
    ("then the market resolves to Yes.", "then the market resolves to Yes. Otherwise it resolves to No."),
    ("° fahrenheit", ".5° fahrenheit"),
    ("° fahrenheit", "° celsius"),
])
def test_unknown_weather_company_wordings_are_rejected(old, new):
    changed = board()
    assert old in changed[1]["rules_primary"]
    changed[1]["rules_primary"] = changed[1]["rules_primary"].replace(old, new)  # one odd contract is enough
    assert R.UNKNOWN_RULE_WORDING in normalize(changed)["reasons"]


def test_station_phrase_is_required_in_the_new_regime_too():
    assert R.OTHER_REGIME in normalize(board(), phrase="Chicago Midway")["reasons"]


def test_unknown_wording_is_the_reported_exclusion_reason():
    changed = board()
    changed[0]["rules_primary"] = changed[0]["rules_primary"].replace("maximum", "highest")
    assert dataset.primary_reason(normalize(changed), None, {"flags": []})[:2] == ("rules_valid", R.UNKNOWN_RULE_WORDING)


def test_unregistered_regime_name_is_an_error():
    with pytest.raises(ValueError, match="unknown settlement regime"):
        normalize(board(), regime="ACCUWEATHER")


def as_twc(rows, event_id):
    changed = {**rows, event_id: copy.deepcopy(rows[event_id])}
    changed[event_id]["regime"] = "TWC"
    return changed


def test_fit_and_evaluation_refuse_mixed_regimes(cfg, synth_data, synth_state):
    feats, labels = synth_data
    ids = sorted(feats)[:40]
    mixed = as_twc(feats, ids[7])
    with pytest.raises(ValueError, match="fit accepts NWS-settled events only, but got TWC"):
        E.fit_upstream(cfg, mixed, labels, ids)
    with pytest.raises(ValueError, match="evaluation accepts NWS-settled events only, but got TWC"):
        E.evaluate_rows(cfg, synth_state, mixed, labels, ids)


def test_training_rows_come_from_one_regime(synth_data):
    feats, labels = synth_data
    target = sorted(feats)[7]
    window = (date(2025, 1, 1), date(2025, 7, 1), replay.cutoff_utc(date(2025, 7, 1)))
    mixed = as_twc(feats, target)
    assert target not in E.trainable(mixed, labels, *window)
    assert E.trainable(mixed, labels, *window, regime=contracts.TWC) == [target]


def test_cities_from_different_regimes_cannot_share_a_pool():
    pooled.require_one_regime({"chi": {}, "mia": {"regime": "NWS"}})
    with pytest.raises(ValueError, match="different settlement regimes: NWS, TWC"):
        pooled.require_one_regime({"chi": {"regime": "NWS"}, "mia": {"regime": "TWC"}})
