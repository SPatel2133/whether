"""The past-days check, offline: v4's test on another window, results kept closed until the seal is committed, scored once."""
import copy
import json
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import numpy as np
import pytest

from forecast_lab import config as C
from forecast_lab import contracts, sealed, v4
from forecast_lab import reasons as R
from forecast_lab.service import assert_outcome_free
from scripts import past_days_check as check
from tests.fake_source import MIDS, FakeResponse
from tests.synth import TWC_RULE, candle, markets

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 23, 6, tzinfo=timezone.utc)
FIRST = date(2026, 8, 14)
UNLISTED, EMPTY_BOOK, NEW_WORDING = date(2026, 8, 16), date(2026, 8, 18), date(2026, 8, 25)


@pytest.fixture
def cfg(tmp_path):
    loaded = copy.deepcopy(C.load(check.CONFIG))
    reg = loaded["registered"]
    reg.update({"window_end": "2026-08-27", "min_events": 20})
    reg["cities"] = {code: reg["cities"][code] for code in ("mia", "phil")}
    reg["decision"]["bootstrap_reps"] = 200
    loaded["http"]["min_interval_s"] = 0
    loaded["paths"] = {"cache_dir": str(tmp_path / "cache"), "input_dir": str(tmp_path / "inputs"),
                       "outcome_file": str(tmp_path / "results.json"), "evidence_dir": str(tmp_path / "evidence")}
    return loaded


class Kalshi:
    """Two weeks of settled boards. The first week is in the archive, the second in the live list, in the live price format."""

    def __init__(self, cfg, winner):
        self.cfg, self.asked, self.boards = cfg, [], {}
        for code in cfg["registered"]["cities"]:
            place = v4.city(cfg, code)
            for i, day in enumerate(v4.window_days(cfg) + [date(2026, 8, 28)]):    # the last day is outside the window
                event = contracts.event_ticker(place["series"], day)
                rule = "Something new." if (code, day) == ("phil", NEW_WORDING) else TWC_RULE
                board = markets(event, (day.year, day.month, day.day), winner=winner, value=[80, 81, 83, 85, 87, 89][winner],
                                rule=rule, place=place["phrase"])
                if (code, day) != ("mia", UNLISTED):
                    self.boards[event] = (i < 7, place, day, board)

    def __call__(self, request, timeout):
        url = urlsplit(request.full_url)
        path, query = url.path.split("/trade-api/v2")[1], dict(parse_qsl(url.query))
        self.asked.append((path, query))
        archive = path.startswith("/historical")
        if not path.endswith("/candlesticks"):
            listed = [market for old, place, _, board in self.boards.values()
                      if old == archive and place["series"] == query["series_ticker"] for market in board]
            return FakeResponse(json.dumps({"cursor": "", "markets": listed}).encode())
        ticker = path.split("/")[-2]
        in_archive, place, day, board = self.boards[ticker.rsplit("-", 1)[0]]
        cut = int(v4.cutoff(self.cfg, place, day).timestamp())
        assert archive == in_archive and int(query["end_ts"]) == cut    # never asks for anything after the cutoff
        mid = MIDS[[m["ticker"] for m in board].index(ticker)]
        rows = [candle(cut - 3600, mid, mid + .02, trade=mid, vol=5), candle(cut, max(mid - .01, 0), mid + .01, trade=mid, vol=9),
                candle(cut + 3600, .73, .74, trade=.73, vol=99)]
        if (place["code"], day) == ("phil", EMPTY_BOOK):
            rows[1] = candle(cut, 0, 1)
        if not archive:
            rows = [{"end_period_ts": r["end_period_ts"], "volume_fp": r["volume"], "open_interest_fp": r["open_interest"],
                     **{side: {"close_dollars": r[side]["close"]} for side in ("yes_bid", "yes_ask", "price")}} for r in rows]
        return FakeResponse(json.dumps({"candlesticks": rows}).encode())


def run_to_seal(cfg, winner=2):
    kalshi, said = Kalshi(cfg, winner), []
    check.download(cfg, said.append, kalshi)
    check.seal(cfg, NOW, v4.registered_sha256(cfg))
    return kalshi, said


def score(cfg, commit="abc123"):
    return check.score(cfg, NOW, v4.registered_sha256(cfg), lambda folder: commit)


def test_registered_values_are_v4s_apart_from_the_dates_and_the_third_answer():
    mine, theirs = (C.load(ROOT / "configs" / name)["registered"] for name in ("past-days-1400.toml", "v4-live-1400.toml"))
    for key in ("regime", "cutoff_local", "model", "quotes", "cities"):
        assert mine[key] == theirs[key]
    assert {**theirs["decision"], "stop_above_nats": -0.005} == mine["decision"]
    assert v4.registered_sha256(C.load(check.CONFIG)) == check.REGISTERED_SHA256
    assert check.REGISTERED_SHA256 in check.REGISTRATION.read_text()
    days = v4.window_days(C.load(check.CONFIG))
    assert (len(days), days[0], days[-1]) == (130, FIRST, date(2026, 12, 21))
    assert days[-1] < v4.window(C.load(ROOT / "configs" / "v4-live-1400.toml"))[0]
    v3 = json.loads((ROOT / "evidence/v3/pooled-1400/summary.json").read_text())["h1"]["calendar_span"]
    assert date.fromisoformat(v3[1]) < days[0]


def test_v4s_registration_is_untouched():
    v4.require_registered(C.load(ROOT / "configs" / "v4-live-1400.toml"))


@pytest.mark.parametrize("mean, upper, answer", [
    (-0.0154, -0.001, check.HELD), (-0.0100, -0.0001, check.HELD), (-0.0154, 0.0, check.INCONCLUSIVE), (-0.0099, -0.001, check.INCONCLUSIVE),
    (-0.0050, 0.006, check.INCONCLUSIVE), (-0.0049, 0.006, check.STOP), (0.0, 0.01, check.STOP), (0.02, 0.03, check.STOP)])
def test_the_three_answers(mean, upper, answer):
    rule = C.load(check.CONFIG)["registered"]["decision"]
    assert check.verdict(mean, upper, rule) == answer


def test_download_keeps_results_apart_and_prints_none(cfg):
    kalshi, said = Kalshi(cfg, 2), []
    assert check.download(cfg, said.append, kalshi) == 27
    stored = sorted(Path(cfg["paths"]["input_dir"]).glob("*.json"))
    assert len(stored) == 27 and not (Path(cfg["paths"]["input_dir"]) / "2026-08-28-mia.json").exists()
    for path in stored:
        inputs = json.loads(path.read_text())
        assert_outcome_free(inputs)
        day, code = date.fromisoformat(path.name[:10]), path.stem[11:]
        cut = v4.cutoff(cfg, v4.city(cfg, code), day).timestamp()
        assert len(inputs["markets"]) == 6 and all(len(rows) == 2 and rows[-1]["end_period_ts"] == cut for rows in inputs["candles"].values())
    assert "27 of 28 events are listed" in said[0] and "'finalized': 162" in said[-1] and "'whole number': 27" in said[-1]
    assert not any(word in " ".join(said) for word in ("yes", "83", "B83"))
    before = len(kalshi.asked)
    check.download(cfg, said.append, kalshi)
    assert len(kalshi.asked) == before    # a second run comes from the cache


def test_a_failed_request_stores_nothing(cfg, monkeypatch):
    kalshi = Kalshi(cfg, 2)
    cfg["http"].update({"max_retries": 0, "backoff_s": 0})

    def flaky(request, timeout):
        if "KXHIGHPHIL-26AUG20-T81" in request.full_url:
            raise ConnectionResetError
        return kalshi(request, timeout)
    with pytest.raises(SystemExit, match="1 price requests failed"):
        check.download(cfg, lambda _: None, flaky)
    assert not Path(cfg["paths"]["input_dir"]).exists() and not Path(cfg["paths"]["outcome_file"]).exists()


def test_seal_accounts_for_every_city_day_without_reading_results(cfg):
    check.download(cfg, lambda _: None, Kalshi(cfg, 2))
    Path(cfg["paths"]["outcome_file"]).write_text("not even JSON")
    counts = check.seal(cfg, NOW, v4.registered_sha256(cfg))
    record = json.loads((Path(cfg["paths"]["evidence_dir"]) / sealed.SEAL).read_text())
    assert counts == {"sealed": 25, "excluded": 3} and len(record["city_days"]) == 28
    why = {(e["event_date"], e["city"]): e["reasons"] for e in record["city_days"] if e["reasons"]}
    assert set(why) == {(UNLISTED.isoformat(), "mia"), (EMPTY_BOOK.isoformat(), "phil"), (NEW_WORDING.isoformat(), "phil")}
    assert why[UNLISTED.isoformat(), "mia"] == [R.MISSING_CATALOGUE]
    with pytest.raises(v4.Refusal, match="already sealed"):
        check.seal(cfg, NOW, v4.registered_sha256(cfg))


def test_predictions_are_the_same_for_archived_and_recent_days(cfg):
    run_to_seal(cfg)
    rows = [json.loads(line) for line in (Path(cfg["paths"]["evidence_dir"]) / sealed.PREDICTIONS).read_text().splitlines()]
    raw = np.array([row["market_raw"] for row in rows])
    assert np.allclose(raw, raw[0]) and {row["event_date"] < "2026-08-21" for row in rows} == {True, False}
    sharper = raw[0] ** cfg["registered"]["model"]["alpha"]
    assert np.allclose(rows[0]["market_recal_pooled"], sharper / sharper.sum(), atol=1e-9)


@pytest.mark.parametrize("winner, answer", [(2, check.HELD), (1, check.STOP)])
def test_scores_once_and_reports_what_comes_out(cfg, winner, answer):
    run_to_seal(cfg, winner)
    summary = score(cfg)
    assert summary["result"]["answer"] == answer and summary["result"]["n"] == 25 and summary["dropped_after_sealing"] == {}
    assert (summary["result"]["mean_delta"] < 0) == (winner == 2)
    assert summary["excluded_before_sealing"][R.MISSING_CATALOGUE] == 1
    with pytest.raises(v4.Refusal, match="already been scored"):
        score(cfg)


@pytest.mark.parametrize("spoil, message", [
    (lambda cfg, p: p["outcome_file"].write_text("{}"), "not the ones that were there"),
    (lambda cfg, p: (p["evidence_dir"] / sealed.PREDICTIONS).write_text(""), "do not match their seal"),
    (lambda cfg, p: cfg["registered"]["model"].update(alpha=1.5), "different registered values"),
    (lambda cfg, p: cfg["registered"].update(min_events=26), "different registered values")])
def test_refuses_before_scoring_if_anything_changed(cfg, spoil, message):
    run_to_seal(cfg)
    spoil(cfg, {key: Path(value) for key, value in cfg["paths"].items()})
    with pytest.raises(v4.Refusal, match=message):
        score(cfg)
    assert not (Path(cfg["paths"]["evidence_dir"]) / sealed.SUMMARY).exists()


def test_refuses_an_uncommitted_seal_and_changed_registered_values(cfg):
    run_to_seal(cfg)
    with pytest.raises(v4.Refusal, match="not committed"):
        score(cfg, commit=None)
    with pytest.raises(v4.Refusal, match="not the ones that were pre-registered"):
        check.score(cfg, NOW)


def test_unsettled_events_are_dropped_with_a_reason(cfg):
    kalshi = Kalshi(cfg, 2)
    late = (NOW + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for contract in kalshi.boards["KXHIGHMIA-26AUG20"][3]:
        contract["settlement_ts"] = late
    check.download(cfg, lambda _: None, kalshi)
    check.seal(cfg, NOW, v4.registered_sha256(cfg))
    assert score(cfg)["dropped_after_sealing"] == {"KXHIGHMIA-26AUG20": [R.SETTLEMENT_UNRESOLVED]}


def test_no_score_if_too_few_results_are_valid(cfg):
    cfg["registered"]["min_events"] = 25    # exactly as many as are sealed
    kalshi = Kalshi(cfg, 2)
    kalshi.boards["KXHIGHMIA-26AUG20"][3][0]["result"] = ""
    check.download(cfg, lambda _: None, kalshi)
    check.seal(cfg, NOW, v4.registered_sha256(cfg))
    with pytest.raises(v4.Refusal, match="24 events have a valid result and the registered minimum is 25"):
        score(cfg)
    assert not (Path(cfg["paths"]["evidence_dir"]) / sealed.SUMMARY).exists()


def test_committed_chances_come_from_the_script_and_match_the_registration():
    done = subprocess.run([sys.executable, str(ROOT / "scripts/past_days_check.py"), "power"], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    saved = json.loads((ROOT / "evidence/past-days-1400/power.json").read_text())
    planned = saved["answer_rate_by_events_and_true_effect"]["650"]["-0.0154"]
    text = check.REGISTRATION.read_text()
    assert f"| **−0.0154 (v4's planning value)** | **{planned['held']:.2f}** | {planned['inconclusive']:.2f} | {planned['not worth it']:.2f} |" in text
    assert "| " + " | ".join(f"{saved['v4_pass_rate_by_measured_effect'][x]:.2f}" for x in ("0.0", "-0.005", "-0.0075", "-0.01")) in text
