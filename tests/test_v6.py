"""v6: the blended model, its downloads and the sealed test of 13 new cities. Everything here is made up; no network."""
import copy
import json
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from forecast_lab import blend, fresh, v4
from scripts import v6_new_cities as v6

UTC = timezone.utc
START = datetime(2026, 9, 1, 6, tzinfo=UTC)          # midnight, Central Standard Time
CUT = datetime(2026, 9, 1, 16, tzinfo=UTC)           # 11:00 daylight time
HOURLY = (" KXXX   NBM V5.0 NBH GUIDANCE    9/01/2026  1500 UTC\n UTC  16 17 18 19 20 21 22 23 00 01\n TMP  80 82 85 88 90 91 90 88 85 82\n"
          " TSD   1  1  2  2  2  3  2  2  2  2\n SKY  10 10 20 20 30 40 30 30 30 30\n")
DAILY = (" KXXX    NBM  NBS GUIDANCE    9/01/2026  1200 UTC\n DT /SEP   1/SEP   2\n UTC  18 21 00 03 06 09 12\n TXN        92          70\n XND         2           1\n")
RUNS = ((datetime(2026, 9, 1, 15, tzinfo=UTC), HOURLY), (datetime(2026, 9, 1, 12, tzinfo=UTC), DAILY))
REPORTS = [(START + timedelta(hours=h, minutes=53), 70.0 + h, None) for h in range(24)]


def inputs(reports=REPORTS, five=(), cut=CUT, runs=RUNS, fallback=None):
    return blend.day_inputs(cut, START, *runs, list(reports), list(five), fallback)


def row(**changes):
    base = inputs()
    base |= {"city": "aus", "day": date(2026, 9, 1), "cutoff": 11, "hrrr": 93.0, **{name: 92.0 for name in blend.GLOBAL_MODELS}}
    return blend.self_correct([base | changes], {})[0]


def test_bulletin_columns_and_midnight():
    times, cells = blend.parse_bulletin(HOURLY, RUNS[0][0])
    assert times[0] == datetime(2026, 9, 1, 16, tzinfo=UTC) and times[8] == datetime(2026, 9, 2, 0, tzinfo=UTC)
    assert cells("TMP")[5] == 91 and cells("XYZ") == [None] * 10
    times, cells = blend.parse_bulletin(DAILY, RUNS[1][0])
    assert dict(zip(times, cells("TXN")))[datetime(2026, 9, 2, 0, tzinfo=UTC)] == 92


def test_nothing_after_the_cutoff_is_read():
    seen = inputs()
    late = [(at, 120.0, 120.0) if at > CUT - blend.REPORT_DELAY else (at, t, six) for at, t, six in REPORTS]
    five = [(CUT - timedelta(minutes=m), 130.0, None) for m in (9, 5, 0, -5)]
    assert inputs(late, five) == seen
    assert inputs(REPORTS, [(CUT - timedelta(minutes=10), 81.0, None)])["five_max"] == pytest.approx(81.0 - seen["observed"])


def test_day_high_falls_back_only_when_the_new_run_has_none():
    without = (RUNS[0], (RUNS[1][0], DAILY.replace(" 92 ", "    ")))
    assert inputs(fallback=(60.0, 3.0))["day_high"] == 92
    assert inputs(runs=without, fallback=(60.0, 3.0))["day_high"] == 60 and inputs(runs=without) is None
    assert inputs([]) is None


def test_self_correction_reads_only_earlier_days():
    days = [date(2026, 9, 1) + timedelta(days=i) for i in range(5)]
    rows = [row() | {"day": day} for day in days]
    observed = {("aus", day): 95.0 for day in days}
    before = [r["fix_warmest"] for r in blend.self_correct(copy.deepcopy(rows), observed)]
    assert before[0] == 0 and 0 < before[1] < before[4] < 4
    changed = blend.self_correct(copy.deepcopy(rows), observed | {("aus", days[3]): 40.0, ("aus", days[4]): 40.0})
    assert [r["fix_warmest"] for r in changed][:4] == before[:4] and changed[4]["fix_warmest"] < before[4]


def model():
    rng, rows, highs = np.random.default_rng(3), [], []
    for i in range(160):
        shift = float(rng.normal(0, 2))
        rows.append(row(city=("aus", "chi")[i % 2], day=date(2026, 6, 1) + timedelta(days=i % 60), hrrr=93.0 + shift))
        highs.append(int(round(92 + shift + rng.normal(0, 0.8))))
    return blend.BlendModel(["aus", "chi"]).fit(rows, highs)


def test_model_learns_saves_and_respects_what_was_seen():
    fitted, bounds = model(), [(None, 78), (79, 88), (89, 90), (91, 92), (93, 94), (95, None)]
    warm, cool = (fitted.bucket_probabilities(row(hrrr=h), bounds) for h in (96.0, 90.0))
    assert sum(warm) == pytest.approx(1) and warm[-1] > cool[-1] + 0.2
    assert fitted.bucket_probabilities(row(seen=90, observed=90.0), bounds)[1] < 1e-9    # 79-88 is gone once 90 was seen
    again = blend.BlendModel.from_state(json.loads(json.dumps(fitted.state(), sort_keys=True)))
    assert again.bucket_probabilities(row(city="new"), bounds) == fitted.bucket_probabilities(row(city="new"), bounds)
    again.names = again.names[::-1]
    with pytest.raises(ValueError):
        again.bucket_probabilities(row(), bounds)


class Files:
    """A pretend NOAA bucket: {run hour: minutes from run to posting}."""

    def __init__(self, posted):
        self.posted = posted
        filler = "".join(f"\n {name}   NBM V5.0 NBH GUIDANCE    x\n UTC  16\n{'.' * 2900}" for name in ("KAAA", "KBBB", "KXXX", "KYYY", "KZZZ"))
        self.text = (" " * 200 + filler).encode()

    def __call__(self, path, headers):
        hour = int(path.split("/")[2])
        if hour not in self.posted:
            return 404, {}, b""
        start, end = map(int, headers["Range"][6:].split("-"))
        stamp = datetime(2026, 9, 1, hour, tzinfo=UTC) + timedelta(minutes=self.posted[hour])
        return 206, {"Content-Range": f"bytes 0-1/{len(self.text)}", "Last-Modified": stamp.strftime("%a, %d %b %Y %H:%M:%S GMT")}, self.text[start:end + 1]


def test_newest_run_must_have_been_posted():
    assert fresh.NbmText(Files({15: 41, 14: 41})).newest(CUT, "nbh", "KXXX")["run"].startswith("2026-09-01T15")
    late = fresh.NbmText(Files({15: 59, 14: 41})).newest(CUT, "nbh", "KXXX")
    assert late["run"].startswith("2026-09-01T14") and late["text"].lstrip().startswith("KXXX")
    assert fresh.NbmText(Files({})).newest(CUT, "nbh", "KXXX") is None


def test_quotes_are_the_last_known_ones():
    prices = [[int(CUT.timestamp()) - 60, "0.40", "0.42"], [int(CUT.timestamp()) + 60, "0.90", "0.92"]]
    assert fresh.quote_at(prices, CUT) == (40, 42) and fresh.quote_at(prices, CUT + timedelta(minutes=2)) == (90, 92)
    assert fresh.quote_at(prices, CUT - timedelta(hours=1)) is None
    live = {"end_period_ts": 1, "yes_bid": {"close_dollars": "0.1"}, "yes_ask": {"close_dollars": "0.2"}, "result": "yes"}
    assert fresh.slim(live) == [1, "0.1", "0.2"]


def test_ladder_and_market_odds():
    markets = [{"ticker": "b", "strike_type": "between", "floor_strike": 91, "cap_strike": 92}, {"ticker": "g", "strike_type": "greater", "floor_strike": 92},
               {"ticker": "l", "strike_type": "less", "cap_strike": 91}]
    assert v6.ladder(markets) == [("l", None, 90), ("b", 91, 92), ("g", 93, None)]
    assert v6.ladder(markets[:2]) is None and v6.ladder([{**markets[0], "floor_strike": 90}, *markets[1:]]) is None
    assert v6.market_odds([(10, 20), (40, 50), (30, 50)]).sum() == pytest.approx(1)
    assert v6.market_odds([(10, 20), None, (30, 50)]) is None and v6.market_odds([(0, 100), (40, 50), (30, 50)]) is None


def test_trades_need_both_edges_and_pay_the_fee():
    rule = {"model_edge_c": 5, "mix_edge_c": 1}
    quotes = [(38, 40), (58, 60), None]
    assert v6.fee(50) == 1.75
    assert v6.decide(rule, [0.50, 0.50, 0], [0.45, 0.55, 0], quotes) == [(0, "yes", 40), (1, "no", 42)]
    assert v6.decide(rule, [0.45, 0.55, 0], [0.45, 0.55, 0], quotes) == []
    assert v6.decide(rule, [0.50, 0.50, 0], [0.42, 0.58, 0], quotes) == []
    won, lost = v6.profit([(0, "yes", 40), (1, "no", 42)], 0), v6.profit([(0, "yes", 40), (1, "no", 42)], 1)
    assert won == [pytest.approx(60 - v6.fee(40)), pytest.approx(58 - v6.fee(42))] and lost == [pytest.approx(-40 - v6.fee(40)), pytest.approx(-42 - v6.fee(42))]


@pytest.fixture
def sealed_test(tmp_path, monkeypatch):
    """A small sealed experiment: 60 days of one city, with odds and trades already frozen."""
    cfg = v6.load()
    cfg["registered"]["cities"], cfg["registered"]["min_predictions"] = {"atl": cfg["registered"]["cities"]["atl"]}, 50
    cfg["paths"] = {"data_dir": "data", "outcomes": "outcomes.json", "evidence_dir": "evidence"}
    monkeypatch.setattr(v6, "ROOT", tmp_path)
    (tmp_path / "evidence").mkdir()
    predictions, outcomes = [], {}
    for i, day in enumerate(v6.days(cfg)[:60]):
        event, tickers = f"E{i}", [f"E{i}-A", f"E{i}-B"]
        predictions.append({"event": event, "city": "atl", "day": day.isoformat(), "cutoff": 8, "tickers": tickers, "market": [0.5, 0.5],
                            "model": [0.7, 0.3], "mix": [0.6, 0.4], "trades": [[0, "yes", 50]]})
        outcomes[event] = [{"ticker": tickers[0], "result": "yes" if i % 10 else "no"}, {"ticker": tickers[1], "result": "no" if i % 10 else "yes"}]
    v6.write_jsonl(tmp_path / "evidence" / "predictions.jsonl", predictions)
    v6.write_json(tmp_path / "outcomes.json", outcomes)
    seal = {"predictions_sha256": v6.sha256_bytes((tmp_path / "evidence" / "predictions.jsonl").read_bytes())}
    v6.write_json(tmp_path / "evidence" / "seal.json", seal)
    return cfg, tmp_path, v4.registered_sha256(cfg), datetime(2026, 12, 23, tzinfo=UTC)


def test_score_answers_both_questions_once(sealed_test):
    cfg, folder, digest, now = sealed_test
    result = v6.score(cfg, now, digest, lambda path: "commit")
    assert result["adds_information"] and result["makes_pretend_money"] and result["overall"]["trades"] == 60
    assert result["overall"]["profit_total_dollars"] == pytest.approx((54 * 50 - 6 * 50 - 60 * 1.75) / 100)
    with pytest.raises(v4.Refusal, match="already scored"):
        v6.score(cfg, now, digest, lambda path: "commit")


def test_score_refuses_changes(sealed_test):
    cfg, folder, digest, now = sealed_test
    with pytest.raises(v4.Refusal, match="seal"):
        v6.score(cfg, now, digest, lambda path: None)
    with pytest.raises(v4.Refusal, match="registered"):
        v6.score(cfg, now, "0" * 64, lambda path: "commit")
    path = folder / "evidence" / "predictions.jsonl"
    path.write_text(path.read_text().replace("0.6,", "0.9,", 1))
    with pytest.raises(v4.Refusal, match="seal"):
        v6.score(cfg, now, digest, lambda path: "commit")
    assert not (folder / "evidence" / "summary.json").exists()


def test_registered_values_and_frozen_model():
    cfg = v6.load()
    assert v4.registered_sha256(cfg) == v6.REGISTERED_SHA256 and v6.REGISTERED_SHA256 in v6.REGISTRATION.read_text()
    assert set(v6.frozen(cfg)) == set(cfg["registered"]["cutoffs"]) and cfg["registered"]["model"]["sha256"] in v6.REGISTRATION.read_text()
    assert not set(cfg["registered"]["cities"]) & {*cfg["registered"]["model"]["training_cities"], "nyc", "den"}
