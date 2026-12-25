"""v8: two frozen leads on future days, and daily lows written as highs. Everything here is made up; no network."""
import copy
import json
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from forecast_lab import edge, fresh, lows, v4
from scripts import v6_new_cities as v6
from scripts import v8_future as v8

UTC = timezone.utc
START = datetime(2027, 1, 10, 6, tzinfo=UTC)         # midnight in Chicago
CUT = datetime(2027, 1, 10, 3, tzinfo=UTC)           # 21:00 the evening before
AFTER = datetime(2027, 4, 1, tzinfo=UTC)
STATION = [(START - timedelta(hours=24) + timedelta(hours=h, minutes=53), 40.0 - h / 2, 30.0, 5.0, 180.0, 0.2) for h in range(48)]
FIVE = [(at, warm) for at, warm, *_ in STATION]
CLOCK = " UTC  " + " ".join(f"{(3 + h) % 24:02d}" for h in range(25))
HOURLY = (datetime(2027, 1, 10, 2, tzinfo=UTC), CLOCK + "\n TMP  " + " ".join(f"{30 - min(h, 10) + max(h - 10, 0)}" for h in range(25)) + "\n TSD  " + " ".join([" 2"] * 25) + "\n")
DAILY = (datetime(2027, 1, 10, 2, tzinfo=UTC), " UTC  06 09 12 15 18 21 00 03 06\n TXN        19          44\n XND         2           3\n TMP  27 24 21 25 30 34 30 28 26\n")
HOURS = [datetime(2027, 1, 9, 18, tzinfo=UTC) + timedelta(hours=h) for h in range(40)]


def row(station=STATION, five=FIVE, daily=DAILY, table=(15.0, 19.0, 23.0), runs=None, cut=CUT):
    runs = runs if runs is not None else {"ifs": [(HOURS[0], HOURS, [25.0] * 39 + [18.0])], "hrrr": [(HOURS[0], HOURS, [22.0] * 40)]}
    return lows.day_row(cut, START, station, five, HOURLY, daily, table, runs)


def test_a_low_is_a_high_upside_down():
    found = row()
    assert found["warmest"] == -20 and found["day_high"] == -19 and found["nbp"] == -19 and found["nbp_width"] == 8
    assert found["observed"] == lows.NOTHING_SEEN and found["ifs"] == -25 and found["gfs"] is None
    assert lows.turned([("a", None, 18), ("b", 19, 20), ("c", 21, None)]) == [("c", None, -21), ("b", -20, -19), ("a", -18, None)]


def test_nothing_after_the_decision_is_read():
    late = [report if report[0] <= CUT - timedelta(minutes=5) else (report[0], -40.0, -50.0, 40.0, 0.0, 1.0) for report in STATION]
    five = [reading if reading[0] <= CUT - timedelta(minutes=10) else (reading[0], -40.0) for reading in FIVE]
    assert row(late, five) == row()
    fresh_run = {"ifs": [(CUT - timedelta(hours=6), HOURS, [0.0] * 40), (HOURS[0], HOURS, [25.0] * 40)]}
    assert row(runs=fresh_run)["ifs"] == -25    # a run six hours old was not out yet


def test_what_was_already_seen_counts_once_the_day_has_begun():
    found = row(cut=START + timedelta(hours=2))
    assert found["observed"] == pytest.approx(-(40 - 25 / 2)) and found["asof"] > START
    without = (DAILY[0], DAILY[1].replace(" 19 ", "    "))
    assert row(daily=without)["day_high"] == -19 and row(daily=without, table=None)["day_high"] == -20


def test_low_percentiles():
    text = " KXXX    NBM  NBP GUIDANCE\n UTC    12  00| 12  00\n TXNP1  15  40| 14  41\n TXNP5  19  44| 18  45\n TXNP9  23  48| 22  49\n"
    assert lows.percentiles(text) == [15, 19, 23] and lows.percentiles(text.replace(" 19 ", "    ")) is None


def test_traded_prices_are_kept_for_both_kinds_of_candle():
    live = {"end_period_ts": 1, "yes_bid": {"close_dollars": "0.1"}, "yes_ask": {"close_dollars": "0.2"}, "price": {"low_dollars": "0.1", "high_dollars": "0.2"}, "volume_fp": "3"}
    old = {"end_period_ts": 1, "yes_bid": {"close": "0.1"}, "yes_ask": {"close": "0.2"}, "price": {"low": None, "high": None}, "volume": "0"}
    assert fresh.traded(live) == [1, "0.1", "0.2", "0.1", "0.2", "3"] and fresh.traded(old) == [1, "0.1", "0.2", None, None, "0"]


def test_evening_decisions_fall_on_the_day_before():
    place = {"timezone": "America/Chicago"}
    assert v8.decision(place, date(2027, 1, 10), 21) == CUT and v8.decision(place, date(2027, 1, 10), 8) == datetime(2027, 1, 10, 14, tzinfo=UTC)


def small():
    cfg = copy.deepcopy(v8.load())
    cfg["registered"]["highs"]["min_busy_boards"] = cfg["registered"]["lows"]["min_busy_boards"] = 30
    cfg["registered"]["decision"]["bootstrap_reps"] = 500
    return cfg


def predictions(rate, lead="highs", busy=True, through=True):
    """80 days with one signal each: buy YES at 52, or wait at 50. `rate` of 10 days win. Trades print at 49 if `through`."""
    made, results, tape = [], {}, {}
    for i in range(80):
        event = f"{lead}{i}"
        made.append({"lead": lead, "event": event, "city": "atl", "day": (date(2026, 12, 26) + timedelta(days=i)).isoformat(), "cutoff": 8, "tickers": ["a", "b"], "busy": busy,
                     "gap_c": 1, "from": 0, "market": [0.5, 0.5], "final": [0.6, 0.4], "signals": [[0, "yes", 52, 50]]})
        results[event] = [{"ticker": "a", "result": "yes" if i % 10 < rate else "no"}, {"ticker": "b", "result": "no" if i % 10 < rate else "yes"}]
        tape[f"{event}|8|0"] = [[30, 51], [600, 49 if through else 50]]
    return made, results, tape


def test_a_patient_order_needs_a_strictly_better_real_trade_in_time():
    assert v8.one_contract_fee(50) == 2 and v8.one_contract_fee(5) == 1
    yes, no = [0, "yes", 52, 50], [0, "no", 52, 50]    # NO at 50 is YES at 50 from the other side
    assert v8.outcome(yes, 0, [[10, 49.9]], 60) == (46, 50) and v8.outcome(yes, 1, [[10, 49.9]], 60) == (-54, -50)
    assert v8.outcome(yes, 0, [[10, 50], [3601, 40]], 60) == (46, None) == v8.outcome(yes, 0, [], 60)
    assert v8.outcome(no, 1, [[10, 50.1]], 60) == (46, 50) and v8.outcome(no, 1, [[10, 49]], 60) == (46, None)
    assert v8.outcome([0, "yes", 1, 0], 0, [[10, -1]], 60)[1] is None    # nothing can wait at zero


def test_patient_orders_answer_first_and_every_calendar_day_counts():
    good, one, tape = predictions(8)
    bad, two, more = predictions(4, "lows")
    _, answer = v8.grade(small(), good + bad, {"highs": one, "lows": two}, tape | more)
    assert answer["patient_orders_profitable"] and answer["listed_price_profitable"] and not answer["lows"]["patient"]["above_zero"]
    patient = answer["highs"]["patient"]
    assert patient["trades"] == 80 and patient["total_dollars"] == pytest.approx((64 * 50 - 16 * 50) / 100)
    assert patient["per_day_c"]["mean"] == pytest.approx(2400 / 91, abs=1e-4)    # 91 days, 11 of them without a board
    assert answer["highs"]["listed"]["total_dollars"] == pytest.approx((64 * 46 - 16 * 54) / 100)


def test_without_fills_nothing_is_claimed():
    made, results, tape = predictions(8, through=False)
    _, answer = v8.grade(small(), made, {"highs": results, "lows": {}}, tape)
    assert not answer["patient_orders_profitable"] and not answer["listed_price_profitable"]    # the listed price is asked only after a yes
    assert answer["highs"]["listed"]["above_zero"] and answer["highs"]["patient"]["trades"] == 0


def test_quiet_boards_do_not_count_and_too_few_give_no_answer():
    made, results, tape = predictions(8, busy=False)
    _, answer = v8.grade(small(), made, {"highs": results, "lows": {}}, tape)
    assert answer["patient_orders_profitable"] is None and answer["highs"] == {"busy_boards": 0, "unsettled": 0} == answer["lows"]
    assert v8.price_gap([(10, 12), None, (50, 54)]) == 3 and v8.price_gap([None]) is None


def test_signals_carry_the_price_a_patient_order_would_wait_at():
    rows = [row() | {"city": "atl", "day": date(2027, 1, 10), "cutoff": 21, "event": "E", "tickers": list("abcdef"), "market": [0.1, 0.1, 0.2, 0.3, 0.2, 0.1],
                     "bounds": [(None, -25), (-24, -23), (-22, -21), (-20, -19), (-18, -17), (-16, None)], "later": [(10, 11)] * 6, "yesterday": 0.0}]
    edge.compare(v8.blend.self_correct(rows, {}), {})
    made, = v8.predict(v8.load()["registered"], "lows", {"lows": {"21": v8.frozen(v8.load())["lows"]["21"]}}, rows)
    assert made["busy"] and made["from"] == int((CUT + timedelta(minutes=2)).timestamp()) and made["signals"]
    assert all((price, rest) == ((11, 10) if side == "yes" else (90, 89)) for _, side, price, rest in made["signals"])


def test_seal_waits_for_the_last_day_and_refuses_changes(monkeypatch, tmp_path):
    cfg = v8.load()
    digest = v4.registered_sha256(cfg)
    with pytest.raises(v4.Refusal, match="runs until"):
        v8.seal(cfg, datetime(2027, 3, 26, 23, tzinfo=UTC), digest)
    with pytest.raises(v4.Refusal, match="registered"):
        v8.seal(cfg, AFTER, "0" * 64)
    monkeypatch.setitem(cfg["registered"], "method", {})
    with pytest.raises(v4.Refusal, match="method"):
        v8.seal(cfg, AFTER, v4.registered_sha256(cfg))
    cfg = v8.load()
    cfg["registered"]["models_sha256"] = "0" * 64
    with pytest.raises(v4.Refusal, match="models"):
        v8.frozen(cfg)


def test_score_needs_the_whole_record_of_real_trades(tmp_path, monkeypatch):
    cfg = small()
    cfg["paths"] = {"data_dir": "data", "evidence_dir": "evidence"}
    monkeypatch.setattr(v8, "ROOT", tmp_path)
    (tmp_path / "evidence").mkdir()
    made, _, tape = predictions(8)
    v8.write_jsonl(tmp_path / "evidence" / "predictions.jsonl", made)
    digest = v6.sha256_bytes((tmp_path / "evidence" / "predictions.jsonl").read_bytes())
    (tmp_path / "evidence" / "seal.json").write_text(json.dumps({"predictions_sha256": digest}))
    tape.popitem()
    v8.write_json(tmp_path / "data" / "tape.json", tape)
    with pytest.raises(v4.Refusal, match="not complete"):
        v8.score(cfg, AFTER, v4.registered_sha256(cfg), lambda path: "commit")
    with pytest.raises(v4.Refusal, match="seal"):
        v8.score(cfg, AFTER, v4.registered_sha256(cfg), lambda path: None)


def test_registration_config_method_and_models_belong_together():
    cfg = v8.load()
    reg, text = cfg["registered"], v8.REGISTRATION.read_text()
    assert v4.registered_sha256(cfg) == v8.REGISTERED_SHA256 and v8.REGISTERED_SHA256 in text and reg["models_sha256"] in text
    assert {name: v6.sha256_bytes((v8.ROOT / name).read_bytes()) for name in v8.METHOD} == reg["method"]
    assert (date.fromisoformat(reg["window_end"]) - date.fromisoformat(reg["window_start"])).days + 1 == 91 and len(reg["cities"]) == 24
    models = v8.frozen(cfg)
    for lead in ("highs", "lows"):
        assert set(models[lead]) == {str(hour) for hour in reg[lead]["hours"]}
        assert all(state["last_day"] < reg["window_start"] and np.isfinite(state["peak"]).all() and len(state["lean"]) == 9 for state in models[lead].values())
    assert json.dumps(reg["highs"]["hours"]) == "[8, 11]" and edge.FLOOR == 1e-4
