"""Sealing and scoring v4 on a synthetic two-week, two-city experiment. Every refusal must happen before any outcome."""
import copy
import json
import math
import random
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from forecast_lab import __main__ as cli
from forecast_lab import backtest, collect, contracts, evaluation, sealed, util, v4
from forecast_lab import config as C
from forecast_lab import reasons as R
from tests.fake_source import MIDS, FakeResponse, FakeSource
from tests.synth import markets

ROOT = Path(__file__).resolve().parents[1]
AFTER_WINDOW = datetime(2027, 1, 25, 12, tzinfo=timezone.utc)
SCORING_DAY = datetime(2027, 2, 1, 12, tzinfo=timezone.utc)
MISSED_DAY, EMPTY_BOOK_DAY = date(2027, 1, 14), date(2027, 1, 19)


class Outcomes:
    """Settled contracts for the sealed events, counting how often anyone asks."""

    def __init__(self, winners, edit=None):
        self.winners, self.edit, self.calls = winners, edit, 0

    def __call__(self, predictions):
        self.calls += 1
        settled = {}
        for prediction in predictions:
            day = date.fromisoformat(prediction["event_date"])
            settled[prediction["event_id"]] = markets(
                prediction["event_id"], (day.year, day.month, day.day), winner=self.winners(prediction),
                value=[80, 81, 83, 85, 87, 89][self.winners(prediction)])
        if self.edit:
            self.edit(settled)
        return settled


def favourite(prediction):
    return int(np.argmax(prediction["market_raw"]))


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    loaded = copy.deepcopy(C.load(ROOT / "configs" / "v4-live-1400.toml"))
    reg = loaded["registered"]
    reg.update({"window_end": "2027-01-24", "score_on": "2027-02-01", "min_events": 20})
    reg["cities"] = {code: reg["cities"][code] for code in ("mia", "phil")}
    reg["decision"]["bootstrap_reps"] = 200
    loaded["paths"] = {"capture_dir": str(tmp_path / "captures"), "evidence_dir": str(tmp_path / "evidence")}
    monkeypatch.setattr(contracts, "TWC_WORDING_CONFIRMED", True)
    return loaded


@pytest.fixture
def captured(cfg):
    """Two weeks of captures: one day nobody ran the collector, and one day one city's book was empty."""
    rng, places = random.Random(5), [v4.city(cfg, code) for code in cfg["registered"]["cities"]]
    for day in v4.window_days(cfg):
        if day == MISSED_DAY:
            continue
        source = FakeSource(cfg, places, day)
        source.mids = rng.sample(MIDS, len(MIDS))
        if day == EMPTY_BOOK_DAY:
            honest = source.candles

            def empty_miami(series, ticker, start_ts, end_ts):
                rows, meta = honest(series, ticker, start_ts, end_ts)
                if series == "KXHIGHMIA":
                    rows[1].update({"yes_bid": {"close": "0.0000"}, "yes_ask": {"close": "1.0000"}})
                return rows, meta

            source.candles = empty_miami
        clock = v4.cutoff(cfg, places[0], day) + timedelta(minutes=6)
        assert collect.run(cfg, source, lambda: clock, lambda *_: None, registered=v4.registered_sha256(cfg)) == 0
    return cfg


def do_seal(cfg, now=AFTER_WINDOW):
    return sealed.seal(cfg, now, registered=v4.registered_sha256(cfg))


def do_score(cfg, outcomes, now=SCORING_DAY, commit="abc123"):
    return sealed.score(cfg, now, outcomes, registered=v4.registered_sha256(cfg), commit_of=lambda folder: commit)


def evidence(cfg, name):
    return Path(cfg["paths"]["evidence_dir"]) / name


def refused(cfg, match, asked=0, **kwargs):
    """Assert that scoring refuses, that outcomes were asked for `asked` times, and that nothing was written."""
    folder = Path(cfg["paths"]["evidence_dir"])
    before = {p.name: p.read_bytes() for p in folder.glob("*")}
    outcomes = kwargs.pop("outcomes", Outcomes(favourite))
    with pytest.raises(v4.Refusal, match=match):
        do_score(cfg, outcomes, **kwargs)
    assert outcomes.calls == asked
    assert {p.name: p.read_bytes() for p in folder.glob("*")} == before


# ---------------------------------------------------------------- sealing

def test_seal_accounts_for_every_city_day_and_holds_no_outcome(captured):
    assert do_seal(captured) == {"sealed": 25, "excluded": 1, "missed": 2}
    seal = json.loads(evidence(captured, "seal.json").read_text())
    assert len(seal["city_days"]) == 28
    reasons = {(e["event_date"], e["city"]): (e["status"], e["reasons"]) for e in seal["city_days"] if e["status"] != "sealed"}
    assert reasons == {("2027-01-14", "mia"): ("missed", ["collector_not_run"]),
                       ("2027-01-14", "phil"): ("missed", ["collector_not_run"]),
                       ("2027-01-19", "mia"): ("excluded", [R.QUOTES_EMPTY_BOOK])}
    text = evidence(captured, "predictions.jsonl").read_text()
    assert util.sha256_bytes(text.encode()) == seal["predictions_sha256"]
    assert not any(word in text for word in ("winner", "result", "settle", "log_loss", "pnl"))
    assert seal["preregistration_sha256"] == util.sha256_bytes((ROOT / "docs" / "v4-preregistration.md").read_bytes())


def test_sealed_probabilities_follow_the_registered_formula(captured):
    do_seal(captured)
    alpha = captured["registered"]["model"]["alpha"]
    for row in util.read_jsonl(evidence(captured, "predictions.jsonl")):
        sharpened = [max(p, 1e-4) ** alpha for p in row["market_raw"]]
        assert row["market_recal_pooled"] == pytest.approx([p / sum(sharpened) for p in sharpened], abs=1e-9)
        assert sum(row["market_raw"]) == pytest.approx(1)


def test_frozen_model_reproduces_v3s_sealed_1400_predictions():
    model = C.load(ROOT / "configs" / "v4-live-1400.toml")["registered"]["model"]
    expected = {row["event_id"]: row for row in util.read_jsonl(ROOT / "evidence/v3/pooled-1400/predictions.jsonl")}
    checked = 0
    for row in util.read_jsonl(ROOT / "evidence/v3/chi-1400/eval-test/predictions.jsonl"):
        if ".market_raw@" in row["model_id"]:
            _, recalibrated = sealed.probabilities(row["probabilities"], model)
            assert recalibrated == pytest.approx(expected[row["event_id"]]["probabilities"], abs=1e-9)
            checked += 1
    assert checked == 185


def test_seal_refuses_while_the_window_is_open(captured):
    last_moment = v4.capture_window(captured, v4.city(captured, "mia"), date(2027, 1, 24))[1]
    with pytest.raises(v4.Refusal, match="window is open until 2027-01-24T21:00:00Z"):
        do_seal(captured, now=last_moment)
    assert not Path(captured["paths"]["evidence_dir"]).exists()


def test_seal_refuses_unconfirmed_rule_wording(captured, monkeypatch):
    monkeypatch.setattr(contracts, "TWC_WORDING_CONFIRMED", False)
    with pytest.raises(v4.Refusal, match="wording is unconfirmed"):
        do_seal(captured)
    assert not Path(captured["paths"]["evidence_dir"]).exists()


def test_seal_refuses_changed_registered_values(captured):
    registered = v4.registered_sha256(captured)
    captured["registered"]["model"]["alpha"] = 1.3
    with pytest.raises(v4.Refusal, match="not the ones that were pre-registered"):
        sealed.seal(captured, AFTER_WINDOW, registered=registered)


def test_seal_happens_once(captured):
    do_seal(captured)
    before = evidence(captured, "seal.json").read_bytes()
    with pytest.raises(v4.Refusal, match="already sealed"):
        do_seal(captured, now=AFTER_WINDOW + timedelta(days=1))
    assert evidence(captured, "seal.json").read_bytes() == before


def test_damaged_or_out_of_window_records_are_excluded_not_repaired(captured):
    folder = collect.record_dir(captured, date(2027, 1, 12), "mia")
    (folder / "candles.json").write_text("{}\n")
    manifest_path = collect.record_dir(captured, date(2027, 1, 13), "mia") / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest_path.write_text(json.dumps({**manifest, "finished_utc": "2027-01-13T23:00:00Z"}))
    (collect.record_dir(captured, date(2027, 1, 15), "mia") / "manifest.json").write_text('{"status": "capt')
    (collect.record_dir(captured, date(2027, 1, 16), "mia") / "manifest.json").unlink()
    assert do_seal(captured)["excluded"] == 5
    entries = {(e["event_date"], e["city"]): e for e in json.loads(evidence(captured, "seal.json").read_text())["city_days"]}
    for day in ("2027-01-12", "2027-01-13", "2027-01-15", "2027-01-16"):
        assert entries[(day, "mia")]["reasons"] == ["record_not_intact"]


def test_quotes_off_the_cent_grid_lose_paper_trades_but_not_the_event():
    row = {"buckets": [{"bucket_id": "a", "bid": .405, "ask": .41}, {"bucket_id": "b", "bid": .55, "ask": .6}]}
    paper = {"margin": 0.05, "contracts": 1, "fee_rate": 0.07, "fee_multiplier": 1.0, "fee_sensitivity": [1.0]}
    assert sealed.paper_trades(row, [.4, .6], paper) is None


# ---------------------------------------------------------------- refusals to score

def test_refuses_before_the_registered_date(captured):
    do_seal(captured)
    refused(captured, "registered scoring date is 2027-02-01", now=datetime(2027, 1, 31, 23, 59, tzinfo=timezone.utc))


def test_refuses_without_a_seal(captured):
    refused(captured, "not sealed")


def test_refuses_below_the_registered_sample_size(captured):
    captured["registered"]["min_events"] = 26  # one more than was sealed; same value when sealed and when scored
    for manifest in Path(captured["paths"]["capture_dir"]).glob("2027-*/*/manifest.json"):
        record = json.loads(manifest.read_text())
        manifest.write_text(json.dumps({**record, "registered_sha256": v4.registered_sha256(captured)}))
    assert do_seal(captured)["sealed"] == 25
    refused(captured, "25 events are sealed and the registered minimum is 26")


def test_refuses_when_too_few_outcomes_are_valid(captured):
    do_seal(captured)

    def leave_six_unresolved(settled):
        for event_id in sorted(settled)[:6]:
            for market in settled[event_id]:
                market.update({"status": "active", "result": "", "settlement_ts": None})

    refused(captured, "19 sealed events have a valid outcome .* no score was computed", asked=1,
            outcomes=Outcomes(favourite, leave_six_unresolved))


def test_refuses_predictions_that_do_not_match_the_seal(captured):
    do_seal(captured)
    path = evidence(captured, "predictions.jsonl")
    path.write_text(path.read_text().replace('"city":"mia"', '"city":"mia" ', 1))
    refused(captured, "do not match their seal")
    path.unlink()
    refused(captured, "do not match their seal")


def test_refuses_changed_registered_values(captured):
    do_seal(captured)
    outcomes = Outcomes(favourite)
    with pytest.raises(v4.Refusal, match="not the ones that were pre-registered"):
        sealed.score(captured, SCORING_DAY, outcomes)  # this test config is not the registered one
    assert outcomes.calls == 0
    captured["registered"]["decision"]["threshold_nats"] = 0.0
    refused(captured, "seal was made under different registered values")


def test_refuses_a_seal_that_hides_a_city_day(captured):
    do_seal(captured)
    seal = json.loads(evidence(captured, "seal.json").read_text())
    evidence(captured, "seal.json").write_text(json.dumps({**seal, "city_days": seal["city_days"][1:]}))
    refused(captured, "does not account for every registered city-day")


def test_refuses_an_uncommitted_seal(captured):
    do_seal(captured)
    refused(captured, "not committed to git", commit=None)


def test_refuses_to_score_twice(captured):
    do_seal(captured)
    do_score(captured, Outcomes(favourite))
    refused(captured, "scored once")


@pytest.mark.parametrize("command,now,message", [
    ("seal", datetime(2027, 1, 20, tzinfo=timezone.utc), "the test window is open"),
    ("score", datetime(2027, 1, 30, tzinfo=timezone.utc), "the registered scoring date is 2027-02-01"),
    ("score", SCORING_DAY, "the predictions are not sealed"),
])
def test_commands_print_the_refusal_and_exit_with_code_2(captured, monkeypatch, capsys, command, now, message):
    monkeypatch.setattr(cli, "_cfg", lambda args: captured)
    monkeypatch.setattr(cli, "_utc_now", lambda: now)
    monkeypatch.setattr(v4, "require_registered", lambda cfg, registered: None)  # this is not the registered config
    monkeypatch.setattr(sealed, "KalshiOutcomes", lambda cfg: lambda predictions: pytest.fail("asked for outcomes"))
    with pytest.raises(SystemExit) as stopped:
        cli.main([command])
    assert stopped.value.code == 2
    assert capsys.readouterr().err.startswith(f"REFUSED: {message}")


# ---------------------------------------------------------------- scoring

def test_score_matches_an_independent_calculation(captured):
    do_seal(captured)
    rng = random.Random(11)
    picks = {}
    outcomes = Outcomes(lambda p: picks.setdefault(p["event_id"], rng.choice([favourite(p), rng.randrange(6)])))
    summary = do_score(captured, outcomes)
    predictions = util.read_jsonl(evidence(captured, "predictions.jsonl"))
    dates, deltas = [], []
    for p in predictions:
        winner, losses = picks[p["event_id"]], []
        for family in ("market_recal_pooled", "market_raw"):
            floored = [max(value, 1e-4) for value in p[family]]
            losses.append(-math.log(floored[winner] / sum(floored)))
        dates.append(date.fromisoformat(p["event_date"]))
        deltas.append(losses[0] - losses[1])
    h1 = summary["h1"]
    assert outcomes.calls == 1 and h1["n"] == len(predictions) == 25
    assert h1["mean_delta"] == pytest.approx(sum(deltas) / 25, abs=1e-12)
    window = (date(2027, 1, 11), date(2027, 1, 24))
    assert h1["ci95_block"] == pytest.approx(evaluation.block_bootstrap(dates, deltas, 7, 200, 20260813, *window))
    assert h1["supported"] == (h1["ci95_block"][1] < 0 and h1["mean_delta"] <= -0.01)
    assert summary["seal_commit"] == "abc123" and summary["coverage"] == {"sealed": 25, "excluded": 1, "missed": 2}
    assert sum(city["n"] for city in summary["secondary"]["by_city"].values()) == 25


def test_scorer_returns_v3s_published_1400_result_when_given_v3s_predictions(cfg):
    """The same code that will score v4, on the one dataset whose answer is already known."""
    published = json.loads((ROOT / "evidence/v3/pooled-1400/summary.json").read_text())["h1"]
    reg = cfg["registered"]
    reg["cities"] = C.load(ROOT / "configs/v4-live-1400.toml")["registered"]["cities"]
    reg.update({"window_start": published["calendar_span"][0], "window_end": published["calendar_span"][1],
                "score_on": "2026-08-20", "min_events": published["n"]})
    reg["decision"]["bootstrap_reps"] = 2000
    predictions, winners = [], {}
    for code in reg["cities"]:
        folder = ROOT / f"evidence/v3/{code}-1400/eval-test"
        families = {}
        for row in util.read_jsonl(folder / "evaluation_rows.jsonl"):
            families.setdefault(row["event_id"], {})[row["family"]] = row
        for row in util.read_jsonl(folder / "predictions.jsonl"):
            scored = families[row["event_id"]]
            if ".market_raw@" not in row["model_id"] or not all("log_loss" in scored[f] for f in backtest.COMMON_FAMILIES):
                continue
            raw, recalibrated = sealed.probabilities(row["probabilities"], reg["model"])
            winners[row["event_id"]] = scored["market_raw"]["winner_bucket"]
            predictions.append({"event_id": row["event_id"], "event_date": scored["market_raw"]["event_date"], "city": code,
                                "buckets": [{"bucket_id": b, "ticker": b, "lo": None, "hi": None} for b in row["bucket_ids"]],
                                "market_raw": raw, "market_recal_pooled": recalibrated, "paper_trades": None})
    util.write_jsonl(evidence(cfg, "predictions.jsonl"), predictions)
    util.write_json(evidence(cfg, "seal.json"), {
        "registered_sha256": v4.registered_sha256(cfg), "counts": {},
        "predictions_sha256": util.sha256_bytes(evidence(cfg, "predictions.jsonl").read_bytes()),
        "city_days": [{"event_date": day.isoformat(), "city": code} for day in v4.window_days(cfg) for code in reg["cities"]]})

    def outcomes(rows):
        return {row["event_id"]: [{"ticker": b["ticker"], "status": "finalized", "settlement_ts": "2026-08-14T12:00:00Z",
                                   "result": "yes" if b["ticker"] == winners[row["event_id"]] else "no"}
                                  for b in row["buckets"]] for row in rows}

    summary = do_score(cfg, outcomes, now=datetime(2026, 8, 20, tzinfo=timezone.utc))
    assert summary["h1"]["n"] == published["n"] == 1139
    assert summary["h1"]["mean_delta"] == pytest.approx(published["mean_delta"], abs=1e-9)
    assert summary["h1"]["ci95_block"] == pytest.approx(published["ci95_block"], abs=1e-9)
    for days, interval in published["sensitivity"].items():
        assert summary["h1"]["sensitivity"][days] == pytest.approx(interval, abs=1e-9)


def test_paper_profit_is_settled_with_fees_and_slippage_from_the_sealed_trades(captured):
    captured["registered"]["paper"]["margin"] = 0.0
    for manifest in Path(captured["paths"]["capture_dir"]).glob("2027-*/*/manifest.json"):
        record = json.loads(manifest.read_text())
        manifest.write_text(json.dumps({**record, "registered_sha256": v4.registered_sha256(captured)}))
    do_seal(captured)
    summary = do_score(captured, Outcomes(favourite))
    predictions = util.read_jsonl(evidence(captured, "predictions.jsonl"))
    for scenario, sealed_as, slip in (("fee_1x", "fee_1x", 0), ("fee_1x_slippage_1c", "fee_1x", 1), ("fee_0x", "fee_0x", 0)):
        total = trades = 0
        for p in predictions:
            winner = p["buckets"][favourite(p)]["bucket_id"]
            for trade in p["paper_trades"][sealed_as]:
                price = trade["quoted_price_c"] + slip
                fee = 0 if scenario == "fee_0x" else math.ceil(0.07 * price * (100 - price) / 100 - 1e-9)
                total += ((trade["bucket_id"] == winner) == (trade["side"] == "YES")) - (price + fee) / 100
                trades += 1
        result = summary["secondary"]["paper"]["scenarios"][scenario]
        assert trades > 0 and result["trades"] == trades and result["pnl"] == pytest.approx(total)
    assert backtest.fee_cents(50) == 2


@pytest.mark.parametrize("winners,supported", [(favourite, True), (lambda p: int(np.argmin(p["market_raw"])), False)])
def test_conclusion_follows_the_registered_rule(captured, winners, supported):
    do_seal(captured)
    summary = do_score(captured, Outcomes(winners))
    assert summary["h1"]["supported"] is supported
    assert summary["conclusion"].startswith("H1 is supported." if supported else "H1 is not supported")


def test_events_without_a_clean_outcome_are_dropped_and_listed(captured):
    do_seal(captured)

    def spoil(settled):
        late, void, double, missing = sorted(settled)[:4]
        for market in settled[late]:
            market["settlement_ts"] = "2027-02-02T00:00:00Z"  # finalized after the scoring date
        for market in settled[void]:
            market["result"] = "void"
        for market in settled[double][:2]:
            market["result"] = "yes"
        del settled[missing]

    summary = do_score(captured, Outcomes(favourite, spoil))
    assert summary["h1"]["n"] == 21
    assert sorted(summary["dropped_after_sealing"].values()) == sorted([
        [R.SETTLEMENT_UNRESOLVED], [R.SETTLEMENT_EXCEPTIONAL], [R.SETTLEMENT_EXCEPTIONAL], [R.MISSING_CATALOGUE]])


def test_result_does_not_depend_on_how_late_the_command_runs(captured):
    do_seal(captured)
    first = do_score(captured, Outcomes(favourite))
    for name in ("summary.json", "outcomes.jsonl", "evaluation_rows.jsonl", "trades.jsonl"):
        evidence(captured, name).unlink()
    later = do_score(captured, Outcomes(favourite), now=SCORING_DAY + timedelta(days=40))
    assert {**first, "scored_utc": None} == {**later, "scored_utc": None}


def test_seal_commit_requires_an_unchanged_committed_seal(tmp_path):
    def git(*args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", *identity, *args], cwd=tmp_path, check=True, capture_output=True)

    assert sealed.seal_commit(tmp_path) is None  # not a repository
    git("init")
    for name in ("predictions.jsonl", "seal.json"):
        (tmp_path / name).write_text("sealed\n")
    assert sealed.seal_commit(tmp_path) is None  # untracked
    git("add", ".")
    assert sealed.seal_commit(tmp_path) is None  # staged only
    git("commit", "-m", "seal")
    assert len(sealed.seal_commit(tmp_path)) == 40
    (tmp_path / "predictions.jsonl").write_text("edited\n")
    assert sealed.seal_commit(tmp_path) is None


def test_create_json_never_replaces(tmp_path):
    util.create_json(tmp_path / "once.json", {"a": 1})
    with pytest.raises(FileExistsError):
        util.create_json(tmp_path / "once.json", {"a": 2})
    assert json.loads((tmp_path / "once.json").read_text()) == {"a": 1} and len(list(tmp_path.iterdir())) == 1


def test_outcome_reader_joins_archive_and_live_listings_for_sealed_events_only(tmp_path):
    urls = []

    def opener(request, timeout):
        urls.append(request.full_url)
        archived = "/historical/" in request.full_url
        listing = [{"ticker": "E1-A", "event_ticker": "E1", "result": "yes" if archived else "stale"},
                   {"ticker": "X-A", "event_ticker": "X", "result": "yes"}]
        return FakeResponse(json.dumps({"markets": listing if archived else listing + [
            {"ticker": "E2-A", "event_ticker": "E2", "result": "no"}]}).encode())

    live = copy.deepcopy(C.load(ROOT / "configs" / "v4-live-1400.toml"))
    live["paths"]["evidence_dir"] = str(tmp_path / "evidence")
    live["http"]["min_interval_s"] = 0
    found = sealed.KalshiOutcomes(live, opener=opener)([{"event_id": "E1", "city": "mia"}, {"event_id": "E2", "city": "mia"}])
    assert {event: [m["result"] for m in rows] for event, rows in found.items()} == {"E1": ["yes"], "E2": ["no"]}
    assert len(urls) == 2 and all("series_ticker=KXHIGHMIA" in url for url in urls)
    assert not (tmp_path / "evidence").exists()
