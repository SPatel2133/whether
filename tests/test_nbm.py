"""The NBM-based model of the day's high: inputs from before the cutoff only, and odds that respect what was already seen."""
import json
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from forecast_lab import nbm

UTC, TZ, DAY = timezone.utc, "America/Chicago", date(2026, 7, 10)
CUTOFF = datetime(2026, 7, 10, 19, tzinfo=UTC)     # 14:00 in Chicago; the day starts at 06:00 UTC, midnight standard time
HIGH_AT = datetime(2026, 7, 11, tzinfo=UTC)


def at(hour, minute=0, day=10):
    return datetime(2026, 7, day, hour, minute, tzinfo=UTC)


def run(first, temperature=70.0, high=None, spread=2.0, steps=6):
    """A forecast run with three-hour steps that rise one degree each, and maybe the day's high."""
    made = {first + timedelta(hours=3 * i): (temperature + i, None, None) for i in range(steps)}
    if high is not None:
        made[HIGH_AT] = (made.get(HIGH_AT, (None,))[0], high, spread)
    return made


def station(runs=None, reports=None):
    runs = runs or {at(7): run(at(12), 70, high=88.0), at(13): run(at(18), 80)}
    reports = reports or [(at(h, 53), 60.0 + h, None) for h in range(6, 19)]
    return nbm.Station(runs, reports)


def inputs(of, cutoff=CUTOFF):
    return nbm.day_inputs(of, DAY, cutoff, TZ, 3, 10)


def test_parses_the_forecast_archive():
    text = "runtime,ftime,tmp,txn,xnd\n2026-07-10 07:00:00,2026-07-10 12:00:00,71,,\n2026-07-10 07:00:00,2026-07-11 00:00:00,84,88.0,2.0\n"
    assert nbm.parse_nbs(text) == {at(7): {at(12): (71.0, None, None), HIGH_AT: (84.0, 88.0, 2.0)}}


def test_parses_reports_to_a_tenth_and_reads_the_six_hour_high():
    text = ("station,valid,metar\n"
            "MDW,2026-07-10 17:53,KMDW 101753Z 24008KT 10SM CLR 31/18 A3002 RMK AO2 SLP160 T03110183 10317 20228 58012\n"
            "MDW,2026-02-10 08:00,KMDW 100800Z 24008KT 10SM CLR M05/M11 A3002\n"
            "MDW,2026-02-10 09:00,KMDW 100900Z 24008KT 10SM CLR A3002\n")
    cold, warm = nbm.parse_metar(text)
    assert cold == (datetime(2026, 2, 10, 8, tzinfo=UTC), pytest.approx(23.0), None)
    assert warm == (at(17, 53), pytest.approx(87.98), pytest.approx(89.06))


def test_takes_each_piece_from_the_newest_run_that_has_it():
    got, why = inputs(station())
    assert why is None and got["high"] == 88.0 and got["age_h"] == 6    # the high from 07:00, the temperatures from 13:00
    # The 18:53 report is too fresh, so "now" is 17:53 with 77 F: 173 of the 180 minutes from 71 (07:00 run) to 80 (13:00 run).
    assert got["off"] == pytest.approx(77.0 - (71 + 9 * 173 / 180)) and got["seen"] == 77 and got["rise"] == 1.0
    assert got["gap"] == 88.0 - 83    # the warmest step up to three hours past 00:00 UTC


def test_nothing_from_after_the_cutoff_matters():
    before = inputs(station())
    runs = {**station().runs, at(16, 1): run(at(18), 99, high=120.0), at(19): run(at(21), 99, high=130.0)}     # issued too late to count
    reports = [*station().reports, (at(18, 51), 78.0, None), (at(18, 51, 11), 140.0, 150.0), (at(18, 55), 150.0, 150.0)]
    late = nbm.Station(runs, sorted(r for r in reports if r[0] != at(18, 51)))
    assert inputs(late) == before


def test_yesterday_never_counts_as_seen_today():
    reports = [(at(5, 53), 95.0, None), (at(6, 53), 66.0, 95.0), (at(11, 53), 67.0, 93.0), (at(17, 53), 77.0, 79.0)]
    assert inputs(station(reports=reports))[0]["seen"] == 79    # the reports at 06:53 and 11:53 look back into yesterday


@pytest.mark.parametrize("runs, reports, why", [
    ({at(7): run(at(12))}, None, "forecast_unavailable"), ({at(7, day=8): run(at(12), high=88.0)}, None, "forecast_unavailable"),
    (None, [(at(5, 53), 70.0, None)], "observations_unavailable")])
def test_says_why_a_day_cannot_be_predicted(runs, reports, why):
    assert inputs(station(runs, reports)) == (None, why)


@pytest.fixture(scope="module")
def fitted():
    """Synthetic days with a known rule: the high is the forecast plus half of the morning's difference, or what was already seen."""
    rng, rows, highs = np.random.default_rng(3), [], []
    for i in range(1500):
        forecast, off = float(rng.integers(40, 95)), float(rng.normal(0, 3))
        seen = int(forecast - rng.integers(0, 12))
        rows.append({"city": ("chi", "mia")[i % 2], "day": date(2025, 1, 1) + timedelta(days=i % 365), "high": forecast,
                     "spread": 2.0, "off": off, "rise": 0.0, "gap": 0.0, "seen": seen})
        highs.append(max(int(round(forecast + 0.5 * off + rng.normal(0, 1.5))), seen))
    return nbm.HighModel(("chi", "mia")).fit(rows, highs), rows, highs


def test_fit_finds_the_rule(fitted):
    model, rows, highs = fitted
    theta = model.state()["theta"]
    assert theta["mean.off"] == pytest.approx(0.5, abs=0.06) and abs(theta["mean.intercept"]) < 0.3 and model.days == 1500
    ignorant = nbm.HighModel(("chi", "mia"), np.zeros_like(model.theta))
    assert model.loss_per_day(rows, highs).mean() < ignorant.loss_per_day(rows, highs).mean()


def test_odds_add_up_and_respect_what_was_seen(fitted):
    model, rows, _ = fitted
    row = {**rows[0], "high": 80.0, "off": 0.0, "seen": 84}
    bounds = [(None, 79), (80, 81), (82, 83), (84, 85), (86, 87), (88, None)]
    odds = model.bucket_probabilities(row, bounds)
    assert sum(odds) == pytest.approx(1.0) and odds[0] == odds[1] == 0 and odds[2] < 0.05 and odds[3] == max(odds)
    warmer = model.bucket_probabilities({**row, "seen": 70, "off": 6.0}, bounds)
    assert sum(warmer[3:]) > sum(model.bucket_probabilities({**row, "seen": 70}, bounds)[3:])


def test_a_saved_model_gives_the_same_odds(fitted):
    model, rows, highs = fitted
    again = nbm.HighModel.from_state(json.loads(json.dumps(model.state(), sort_keys=True)))    # files are saved with sorted keys
    assert np.array_equal(again.loss_per_day(rows, highs), model.loss_per_day(rows, highs))
    with pytest.raises(KeyError):
        state = model.state()
        del state["theta"]["mean.off"]
        nbm.HighModel.from_state(state)
