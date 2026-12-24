"""v9: Google's forecast as one more input. Everything here is made up; no network."""
import copy
import json
import math
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from forecast_lab import edge, v4, wnext
from scripts import v9_google as v9
from tests.test_v7 import history

UTC = timezone.utc


def test_a_run_counts_only_once_public():
    cut = datetime(2026, 6, 1, 12, tzinfo=UTC)
    hourly = {cut - timedelta(hours=h) for h in range(40)}
    assert wnext.newest(cut, hourly) == datetime(2026, 6, 1, 4, tzinfo=UTC)
    assert wnext.newest(cut, {datetime(2026, 6, 1, 5, tzinfo=UTC), datetime(2026, 5, 31, 18, tzinfo=UTC)}) == datetime(2026, 5, 31, 18, tzinfo=UTC)
    assert wnext.newest(cut + timedelta(minutes=45), hourly) == datetime(2026, 6, 1, 5, tzinfo=UTC)
    assert wnext.newest(cut, set()) is None


def test_only_the_rest_of_the_day_is_read():
    start = datetime(2026, 6, 1, 4, tzinfo=UTC)
    hourly = [99.0] * 7 + [70.0, 80.0, 75.0] + [99.0] * 38    # 12Z is the eighth value
    assert wnext.warmest_ahead(start, hourly, start + timedelta(hours=8), start + timedelta(hours=10)) == 80.0
    assert wnext.warmest_ahead(start, [math.nan] * 48, start, start + timedelta(hours=9)) is None
    assert wnext.warmest_ahead(start, hourly, start + timedelta(hours=60), start + timedelta(hours=70)) is None


def rows(n=30, miss=3.0):
    out, runs, seen = [], {}, {}
    for i in range(n):
        day = date(2026, 6, 1) + timedelta(days=i)
        cut = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
        out.append({"city": "aaa", "day": day, "cutoff": 8, "cut": cut, "end": cut + timedelta(hours=17), "warmest": 80.0, "fix_warmest": 1.0, "others": -0.5})
        runs["aaa", day, 8] = (cut - timedelta(hours=8), [80.0] * 48)
        seen["aaa", day] = 80.0 + miss
    return out, runs, seen


def test_google_learns_its_own_miss_from_finished_days_only():
    made, runs, seen = rows()
    base = [row["google"] for row in wnext.add_google(copy.deepcopy(made), runs, seen)]
    assert base[0] == base[1] == -1.0 and base[2] > -1.0 and base[-1] == pytest.approx(3.0 * (1 - 2 / (2 + sum(.5 ** (b / 10) for b in range(2, 30)))) - 1.0)
    late = {key: value if key[1] <= date(2026, 6, 28) else 150.0 for key, value in seen.items()}
    assert wnext.add_google(copy.deepcopy(made), runs, late)[-1]["google"] == base[-1]    # 30 June reads nothing after 28 June
    del runs["aaa", date(2026, 6, 30), 8]
    assert wnext.add_google(made, runs, seen)[-1]["google"] == -0.5


def test_same_method_as_v7_apart_from_the_new_column():
    past = history(days=40)
    week = [row | {"google": 0.0} for row in past[-6:]]
    past = [row | {"google": 0.0} for row in past[:-10]]
    for ours, theirs in zip(wnext.predict_week(past, week, edge.PeakModel), edge.predict_week(past, week)):
        assert np.array_equal(ours, theirs)
    plain, more = edge.PeakModel.inputs(week), wnext.GooglePeakModel.inputs(week)
    assert more[2].shape[1] == plain[2].shape[1] + 1 and np.array_equal(more[2][:, :-1], plain[2]) and np.array_equal(more[3], plain[3])


def test_a_week_never_learns_from_its_own_days(monkeypatch):
    asked = []
    monkeypatch.setattr(wnext, "predict_week", lambda known, week, peak: asked.append([row["day"] for row in known]) or (np.ones((len(week), 6)) / 6,) * 2)
    start = date(2026, 6, 8)
    known = [{"cutoff": 8, "day": date(2026, 5, 20) + timedelta(days=i)} for i in range(50)]
    v9._share(known, [{"cutoff": 8, "day": start, "event": "E"}])
    assert v9._week((8, start, "google", False))[0][0] == ("E", 8) and v9._week((8, start, "google", True)) and v9._week((11, start, "google", True)) == []
    assert max(d for d in asked[0] if d < start) == date(2026, 6, 4) and min(d for d in asked[0] if d > start) == date(2026, 6, 18)
    assert max(asked[1]) == date(2026, 6, 6)


def made_up(n=120, good=0.6):
    out, winners = [], {}
    rng = np.random.default_rng(1)
    for i in range(n):
        w, day = int(rng.integers(0, 6)), date(2026, 5, 6) + timedelta(days=i % 90)

        def odds(top):
            return [top if j == w else (1 - top) / 5 for j in range(6)]
        event = f"E{i}"
        out.append({"event": event, "city": "aaa", "day": day.isoformat(), "cutoff": 8 if i % 2 else 11, "tickers": [f"{event}-{j}" for j in range(6)], "gap_c": 1.0, "market": odds(0.4),
                    "model_now": odds(0.3), "final_now": odds(0.4), "trades_now": [], "model_google": odds(good), "final_google": odds(good), "trades_google": [[w, "yes", 40.0]]})
        winners[event] = f"{event}-{w}"
    return out, winners


def test_grade_answers_the_three_questions():
    cfg = v9.load()
    lines, winners = made_up()
    graded, result = v9.grade(cfg, lines, winners | {"E0": None})
    assert result["unsettled"] == 1 and len(graded) == 119
    assert result["google_makes_the_weather_model_better"] and result["beats_the_market_of_that_time"] and result["makes_pretend_money"]
    assert result["overall"]["weather_model_google_minus_now"]["mean"] == pytest.approx(math.log(0.3 / 0.6), abs=1e-5)
    assert result["overall"]["trades_google"]["cents_per_trade"] == pytest.approx(60 - 1.68, abs=0.01)
    _, worse = v9.grade(cfg, *made_up(good=0.2))
    assert not (worse["google_makes_the_weather_model_better"] or worse["beats_the_market_of_that_time"] or worse["makes_pretend_money"])


def test_boards_must_settle_on_the_weather_service(tmp_path, monkeypatch):
    part = {"registered": {"cutoffs": [8, 11], "cities": {"atl": v9.exam(v9.load())["registered"]["cities"]["atl"]}}, "paths": {"data_dir": str(tmp_path)}}
    monkeypatch.setattr(v9.v6, "folder", lambda cfg, name: tmp_path)
    day = date(2026, 6, 1)
    for rules in ("recorded at Atlanta for Jun 1, 2026, is 80-81 " + v9.NWS, "recorded at Atlanta for Jun 1, 2026, by The Weather Company"):
        markets = [{"ticker": f"T{i}", "strike_type": "less" if i == 0 else "greater" if i == 5 else "between", "floor_strike": None if i == 0 else 87 if i == 5 else 78 + 2 * i, "cap_strike": 80 if i == 0 else None if i == 5
                    else 79 + 2 * i, "rules_primary": rules} for i in range(6)]
        at = int(v9.v6.cutoff(part["registered"]["cities"]["atl"], day, 8).timestamp()) - 60
        (tmp_path / "b.json").write_text(json.dumps({"city": "atl", "day": "2026-06-01", "event": "E", "markets": markets, "prices": {f"T{i}": [[at, "0.10", "0.20"]] for i in range(6)}}))
        made, skipped = [{"city": "atl", "day": day, "cutoff": 8}], v9.Counter()
        v9.with_boards(part, made, skipped)
        assert ("event" in made[0]) == ("National" in rules) and skipped["board not as registered"] == (0 if "National" in rules else 2)


def test_seal_and_score_refuse_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(v9, "ROOT", tmp_path)
    cfg = v9.load()
    now, digest = datetime(2026, 12, 25, tzinfo=UTC), v4.registered_sha256(cfg)
    changed = copy.deepcopy(cfg)
    changed["registered"]["trades"]["edge_c"] = 5
    for step in (v9.seal, v9.score):
        with pytest.raises(v4.Refusal, match="registered"):
            step(changed, now, digest)
    monkeypatch.setattr(v9, "method_sha256", lambda: {})
    with pytest.raises(v4.Refusal, match="method"):
        v9.seal(cfg, now, digest)
    out = tmp_path / cfg["paths"]["evidence_dir"]
    out.mkdir(parents=True)
    (out / "predictions.jsonl").write_text("{}\n")
    (out / "seal.json").write_text(json.dumps({"predictions": 2600, "predictions_sha256": "0" * 64}))
    with pytest.raises(v4.Refusal, match="seal is broken"):
        v9.score(cfg, now, digest, lambda path: "abc")


def test_registration_config_and_method_belong_together():
    cfg = v9.load()
    text = v9.REGISTRATION.read_text()
    assert v4.registered_sha256(cfg) == v9.REGISTERED_SHA256 and v9.REGISTERED_SHA256 in text
    assert v9.method_sha256() == cfg["registered"]["method"] and all(digest in text for digest in cfg["registered"]["method"].values())
