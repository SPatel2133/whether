"""Settlement regimes: one source per event, one source per config, and unknown wordings rejected.

The Weather Company texts here are synthetic. The real wording is unconfirmed (docs/settlement-regimes.md)."""
import copy
from datetime import date

import pytest

from forecast_lab import contracts, dataset, pooled, replay
from forecast_lab import evaluation as E
from forecast_lab import reasons as R
from tests.synth import RULE, TWC_RULE, markets

EVENT, DAY = "KXHIGHNY-26SEP15", date(2026, 9, 15)
CUT = replay.cutoff_utc(DAY, "14:00")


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


def test_weather_company_records_say_the_wording_is_unconfirmed():
    record = normalize(board())
    assert contracts.TWC_WORDING_CONFIRMED is False  # flip only with a real rule text added to this file
    assert record["wording_confirmed"] is False and record["parse_version"].endswith("-unconfirmed")
    nws = normalize(board(RULE), regime=contracts.NWS)
    assert "wording_confirmed" not in nws and nws["parse_version"] == "rules-v1"


def test_event_with_both_sources_across_contracts_is_rejected_by_either_config():
    mixed = board()
    mixed[2]["rules_primary"] = board(RULE)[2]["rules_primary"]
    for regime in (contracts.NWS, contracts.TWC):
        record = normalize(mixed, regime=regime)
        assert record["regime"] == "MIXED" and R.MISSING_RULE_EVIDENCE in record["reasons"]


@pytest.mark.parametrize("old,new", [
    ("highest temperature", "lowest temperature"),
    ("highest temperature", "highest hourly temperature"),
    ("as reported by The Weather Company", "according to The Weather Company"),
    ("as reported by The Weather Company", "as reported by The Weather Company's forecast"),
    ("September 15, 2026", "September 16, 2026"),
    ("for September 15, 2026 ", ""),
    ("then the market resolves to Yes.", "then the market resolves to Yes. Otherwise it resolves to No."),
    ("°, then", ".5°, then"),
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
    changed[0]["rules_primary"] = changed[0]["rules_primary"].replace("highest", "maximum")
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
