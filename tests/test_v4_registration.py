"""The v4 registration document, config, power calculation and v3 evidence must agree with each other."""
import importlib.util
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from forecast_lab import config as C
from forecast_lab import evaluation as E
from forecast_lab import v4
from forecast_lab.util import sha256_bytes

ROOT = Path(__file__).resolve().parents[1]
CFG = C.load(ROOT / "configs" / "v4-live-1400.toml")
REG = CFG["registered"]
DOC = (ROOT / "docs" / "v4-preregistration.md").read_text(encoding="utf-8")
POWER = json.loads((ROOT / "evidence" / "v4" / "power.json").read_text())


@pytest.fixture(scope="module")
def power_script():
    spec = importlib.util.spec_from_file_location("v4_power", ROOT / "scripts" / "v4_power.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_registered_values_match_the_pinned_hash_and_the_document():
    assert v4.registered_sha256(CFG) == v4.REGISTERED_SHA256
    assert v4.REGISTERED_SHA256 in DOC
    for value in (REG["window_start"], REG["window_end"], REG["score_on"], REG["registered_on"],
                  str(REG["model"]["alpha"]), REG["model"]["source_sha256"], str(REG["decision"]["seed"]),
                  f"{REG['capture_open_min']} and {REG['capture_close_min']} minutes",
                  f"{REG['min_events']} scored events", f"m = {REG['paper']['margin']}"):
        assert value in DOC, value
    for city in REG["cities"].values():
        assert f"| {city['series']} | {city['timezone']} |" in DOC


def test_any_change_to_a_registered_value_changes_the_hash():
    changed = json.loads(json.dumps(REG))
    changed["score_on"] = "2027-08-29"
    assert v4.registered_sha256({"registered": changed}) != v4.REGISTERED_SHA256


def test_model_and_margin_are_v3s_frozen_1400_values():
    source = ROOT / REG["model"]["source"]
    assert sha256_bytes(source.read_bytes()) == REG["model"]["source_sha256"]
    state = json.loads(source.read_text())
    assert REG["model"]["alpha"] == state["pooled_alpha"]
    assert REG["paper"]["margin"] == state["pooled_margin"]
    for code, city in REG["cities"].items():
        v3 = C.load(ROOT / "configs" / f"v3-{code}-1400.toml")
        assert (city["series"], city["timezone"], REG["cutoff_local"]) == (v3["series"], v3["timezone"], v3["cutoff_local"])
        assert REG["model"]["prob_floor"] == v3["models"]["prob_floor"]
        assert REG["quotes"] == v3["quotes"]
        station = CFG["stations"][code]
        assert (station["mos"], station["asos"]) == (v3["sources"]["mos_station"], v3["sources"]["asos_station"])
        assert station["phrase"].endswith(f"(CLI{station['asos']})")  # the new rules name the station v3 used


def test_window_is_in_the_future_whole_weeks_and_scored_after_it_closes():
    start, end, scored, registered = (date.fromisoformat(REG[key]) for key in
                                      ("window_start", "window_end", "score_on", "registered_on"))
    assert date(2026, 8, 13) < registered < start < end < scored
    days = (end - start + timedelta(days=1)).days
    assert days % REG["decision"]["block_days"] == 0
    assert days * len(REG["cities"]) == POWER["window"]["possible_events"] >= REG["min_events"]


def test_minimum_sample_is_the_one_the_power_calculation_gives():
    assert REG["min_events"] == POWER["required_events"]
    table = POWER["simulation"]["supported_rate_by_events_and_true_effect"]
    planned = str(POWER["planning_effect"])
    assert table[str(REG["min_events"])][planned] >= POWER["target_power"] > table[str(REG["min_events"] - 50)][planned]
    for effect in ("0.0", "-0.005", "-0.01", "-0.0125", "-0.0154", "-0.0187"):
        row = [f"{table[n][effect]:.3f}" for n in ("850", "1000", "1100")]
        assert any(all(cell in line for cell in row) for line in DOC.splitlines()), effect


def test_variance_inputs_are_recomputed_from_v3_evidence(power_script):
    fresh = power_script.variance(power_script.v3_deltas())  # also fails if v3's published result is not reproduced
    assert fresh == {key: POWER[key] for key in fresh}


def test_power_script_bootstrap_equals_the_registered_bootstrap(power_script):
    rng = np.random.default_rng(3)
    start = date(2026, 1, 1)
    dates = [start + timedelta(days=int(day)) for day in np.sort(rng.integers(0, 40, 150))]
    values = rng.normal(size=150)
    sums, counts = np.zeros(40), np.zeros(40)
    for day, value in zip(dates, values):
        sums[(day - start).days] += value
        counts[(day - start).days] += 1
    expected = E.block_bootstrap_means(dates, values, 7, 200, 11, start, start + timedelta(days=39))
    assert np.allclose(power_script.bootstrap_means(sums, counts, 7, 200, np.random.default_rng(11)), expected, atol=1e-12)


def test_simulated_power_is_reproduced_for_one_cell(power_script):
    _, _, _, sums, counts = power_script.five_city_days(power_script.v3_deltas())
    row = power_script.power_row((REG["min_events"], sums, counts, REG["decision"]))
    committed = POWER["simulation"]["supported_rate_by_events_and_true_effect"][str(REG["min_events"])]
    assert row == pytest.approx(committed, abs=0.02)
