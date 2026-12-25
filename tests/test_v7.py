"""v7: learning how far to lean away from the market, week by week. Everything here is made up; no network."""
import copy
import json
import math
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from forecast_lab import blend, edge, v4
from scripts import v7_forward as v7

UTC = timezone.utc
CUT = datetime(2026, 9, 1, 16, tzinfo=UTC)
END = datetime(2026, 9, 2, 6, tzinfo=UTC)
HOURLY = (datetime(2026, 9, 1, 15, tzinfo=UTC), " KXXX   NBM V5.0 NBH GUIDANCE    9/01/2026  1500 UTC\n UTC  16 17 18 19 20 21\n TMP  80 82 85 88 90 91\n DPT  60 60 61 61 60 60\n"
          " SKY  10 10 20 20 30 40\n WDR  18 18 18 18 18 18\n WSP  10 10 10 10 10 10\n P01   0  0  5  0  0  0\n")
STATION = [(END - timedelta(days=1) + timedelta(hours=h, minutes=53), 60.0 + 2 * h, 55.0, 5.0, 180.0, 0.2) for h in range(24)]
HOURS = [datetime(2026, 9, 1, tzinfo=UTC) + timedelta(hours=h) for h in range(36)]
BASE = {"cut": CUT, "asof": STATION[8][0], "end": END, "warmest": 91.0, "warmest_sd": 2.0, "lead": 5.0, "sky": 0.3, "day_high": 92.0, "spread": 2.0, "off": 0.5,
        "rise": 2.0, "rise3": 6.0, "observed": 76.0, "seen": 76, "fraction": 0.0, "five_max": 0.4, "five_now": 0.0, "yesterday": 0.0, "others": 0.0,
        "european": 0.0, "hrrr_gap": 0.0, "disagreement": 1.0, "cutoff": 11, "city": "aaa", "day": date(2026, 9, 1),
        **{name: 91.0 for name in edge.CENTRES}, **{f"fix_{name}": 0.0 for name in blend.FORECASTS}}


def rich(row=BASE, station=STATION, early=None, table=(92.0, 5.0)):
    runs = {name: (HOURS, [70.0] * 36) for name in edge.CENTRES}
    return edge.enrich(row, station, HOURLY, runs, early if early is not None else {name: (HOURS, [90.0] * 36) for name in edge.EARLY}, table)


def test_station_report_and_percentiles():
    text = "station,valid,metar\nXXX,2026-09-01 12:53,KXXX 011253Z 18012G20KT 10SM FEW020 BKN050 21/M01 A3000 RMK AO2 T02061011\n"
    (at, warm, dew, wind, origin, cloud), = edge.parse_station(text)
    assert (round(warm, 1), round(dew, 1), wind, origin, cloud) == (69.1, 30.0, 12, 180, 0.75) and at.hour == 12
    table = " KXXX    NBM V5.0 NBP GUIDANCE\n UTC    00  12| 00  12\n TXNP1  95  76| 92  71\n TXNP5  97  78| 94  73\n TXNP9 101  80| 96  77\n"
    assert edge.median_range(table) == (97, 6) and edge.median_range(table.replace(" 97 ", "    ")) is None


def test_nothing_after_the_last_counted_report_is_read():
    seen = rich()
    late = [report if report[0] <= BASE["asof"] else (report[0], 150.0, 150.0, 50.0, 0.0, 1.0) for report in STATION]
    assert rich(station=late) == seen
    assert seen["today"]["ifs"] == pytest.approx(np.mean([r[1] - 70 for r in STATION if BASE["asof"] - timedelta(hours=4) <= r[0] <= BASE["asof"]]))
    assert seen["next_rain"] == 0.05 and seen["next_dry"] == pytest.approx(np.mean([20, 22, 24, 27, 30, 31]) / 1)


def test_early_runs_count_only_once_published():
    at = {hour: rich({**BASE, "cut": datetime(2026, 9, 1, hour, tzinfo=UTC)}) for hour in (12, 13)}
    known = {hour: {name for name in edge.EARLY if row[f"early_{name}"] is not None} for hour, row in at.items()}
    assert known[12] == {"icon", "arpege", "rdps", "hrdps"} and known[13] == set(edge.EARLY)


def history(days=70, cities=("aaa", "bbb"), seed=0, edge_size=1.0):
    """Made-up boards. The market is centred one degree too warm; the model's inputs know the truth."""
    rng, out = np.random.default_rng(seed), []
    for i in range(days):
        for city in cities:
            shift = float(rng.normal(0, 2))
            high = int(round(91 + shift + rng.normal(0, 1)))
            row = rich({**BASE, "city": city, "day": date(2026, 9, 1) + timedelta(days=i), "hrrr_gap": shift, "others": shift})
            bounds = [(None, 86), (87, 88), (89, 90), (91, 92), (93, 94), (95, None)]
            middle = np.array([85.5, 87.5, 89.5, 91.5, 93.5, 95.5])
            market = np.exp(-((middle - 91 - shift - edge_size) ** 2) / 4) + 0.01
            win = next(k for k, (low, up) in enumerate(bounds) if (low is None or high >= low) and (up is None or high <= up))
            out.append(row | {"bounds": bounds, "market": (market / market.sum()).tolist(), "win": win, "low": bounds[win][0], "up": bounds[win][1],
                              "event": f"{city}{i}", "tickers": [f"{city}{i}-{k}" for k in range(6)], "later": [(40.0, 42.0)] * 6})
    observed = {(row["city"], row["day"]): 91.0 for row in out}
    return edge.compare(out, observed)


def test_compare_reads_only_earlier_days():
    rows = history(6)
    fresh_rows = [{k: v for k, v in row.items() if not k.startswith("gap_")} for row in rows]
    observed = {(row["city"], row["day"]): 91.0 for row in rows}
    changed = observed | {key: 120.0 for key in observed if key[1] >= date(2026, 9, 4)}
    one, two = (edge.compare(copy.deepcopy(fresh_rows), seen) for seen in (observed, changed))
    for a, b in zip(one, two):
        assert (a["gap_nbp"] == b["gap_nbp"]) == (a["day"] <= date(2026, 9, 4))


def test_slopes_are_exact():
    rows = history(30)
    inputs, model = edge.PeakModel.inputs(rows), edge.PeakModel()
    model.fit(inputs, [r["low"] for r in rows], [r["up"] for r in rows])
    theta, degree, step = model.theta + 0.05, np.array([r["up"] or 95 for r in rows]), 1e-6
    _, (by_mean, by_width, by_share, by_bump) = model._cdf(degree, inputs, theta, True)
    m, w = inputs[2].shape[1], inputs[3].shape[1]
    for i, exact in ((0, by_mean * inputs[2][:, 0]), (m, by_width * inputs[3][:, 0]), (m + w, by_share), (m + w + 1, by_bump[:, 0] * inputs[4][:, 0])):
        up, down = theta.copy(), theta.copy()
        up[i], down[i] = up[i] + step, down[i] - step
        assert np.allclose((model._cdf(degree, inputs, up) - model._cdf(degree, inputs, down)) / (2 * step), exact, atol=1e-6)


def test_learns_to_lean_only_when_there_is_something_to_learn():
    for size, better in ((1.0, True), (0.0, False)):
        rows = history(90, edge_size=size)
        past, week = [r for r in rows if r["day"] < date(2026, 11, 20)], [r for r in rows if r["day"] >= date(2026, 11, 21)]
        final, model = edge.predict_week(past, week)
        assert np.allclose(final.sum(axis=1), 1) and np.allclose(model.sum(axis=1), 1)
        market, won = edge.scaled([r["market"] for r in week]), np.array([r["win"] for r in week])
        gain = np.mean(np.log(final[np.arange(len(week)), won]) - np.log(market[np.arange(len(week)), won]))
        assert gain > 0.05 if better else abs(gain) < 0.06


def test_forward_ignores_everything_from_two_days_before_a_week():
    cfg, rows = v7.load(), history(50)
    start = date(2026, 10, 10)
    spoiled = [row | ({"win": 0, "low": None, "up": 86} if row["day"] >= start - timedelta(days=1) else {}) for row in copy.deepcopy(rows)]
    one, two = (v7.forward(cfg, train, rows, start, start + timedelta(days=6), workers=1) for train in (rows, spoiled))
    assert one == two and len(one) == 14 and {p["cutoff"] for p in one} == {11}


def test_grade_counts_fees_and_answers_in_order():
    cfg = v7.load()
    predictions, outcomes = [], {}
    for i in range(60):
        event = f"E{i}"
        predictions.append({"event": event, "city": "den", "day": (date(2026, 9, 1) + timedelta(days=i)).isoformat(), "cutoff": 8, "tickers": ["a", "b"],
                            "market": [0.5, 0.5], "model": [0.6, 0.4], "final": [0.6, 0.4], "trades": [[0, "yes", 50]]})
        outcomes[event] = [{"ticker": "a", "result": "yes" if i % 5 else "no"}, {"ticker": "b", "result": "no" if i % 5 else "yes"}]
    graded, summary = v7.grade(cfg, predictions, outcomes)
    assert summary["beats_the_market"] and summary["makes_pretend_money"] and len(graded) == 60
    assert summary["overall"]["profit_total_dollars"] == pytest.approx((48 * 50 - 12 * 50 - 60 * 1.75) / 100)
    worse = [p | {"final": [0.4, 0.6]} for p in predictions]
    assert not v7.grade(cfg, worse, outcomes)[1]["makes_pretend_money"]    # money alone is not enough
    outcomes["E0"][0]["result"] = "scalar"
    assert v7.grade(cfg, predictions, outcomes)[1]["unsettled"] == 1


def test_seal_and_score_refuse_changes(tmp_path, monkeypatch):
    cfg, now = v7.load(), datetime(2026, 12, 24, tzinfo=UTC)
    digest = v4.registered_sha256(cfg)
    cfg["paths"] = {"data_dir": "data", "evidence_dir": "evidence"}
    with pytest.raises(v4.Refusal, match="registered"):
        v7.seal(cfg, now, "0" * 64)
    monkeypatch.setattr(v7, "method_sha256", lambda: {})
    monkeypatch.setattr(v7, "ROOT", tmp_path)
    with pytest.raises(v4.Refusal, match="method"):
        v7.seal(cfg, now, digest)
    (tmp_path / "evidence").mkdir()
    (tmp_path / "evidence" / "predictions.jsonl").write_text("{}\n")
    (tmp_path / "evidence" / "seal.json").write_text(json.dumps({"predictions_sha256": "x", "predictions": 1}))
    with pytest.raises(v4.Refusal, match="seal"):
        v7.score(cfg, now, digest, lambda path: "commit")


def test_registration_config_and_method_belong_together():
    cfg = v7.load()
    text, groups = v7.REGISTRATION.read_text(), cfg["registered"]["groups"]
    assert v4.registered_sha256(cfg) == v7.REGISTERED_SHA256 and v7.REGISTERED_SHA256 in text
    assert v7.method_sha256() == cfg["registered"]["method"] and all(digest in text for digest in v7.method_sha256().values())
    trained = {code for name in cfg["registered"]["train_groups"] for code in groups[name]["cities"]}
    assert len(trained) == 18 and not trained & set(groups[cfg["registered"]["exam_group"]]["cities"])
    assert math.isclose(sum(edge.scaled([[0.2, 0.3, 0.5]])[0]), 1)
