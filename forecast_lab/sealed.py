"""Sealing and scoring of experiment v4 (docs/v4-preregistration.md §6 to §8).

seal() turns the captured days into frozen predictions and paper trades, without outcomes, once, after the window closes.
score() checks every registered condition first and only then asks for outcomes. A Refusal means that nothing was scored.
"""
import json
import subprocess
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import numpy as np

from . import backtest as B
from . import collect, contracts, kalshi, pooled, replay, v4
from . import evaluation as E
from . import models as M
from . import reasons as R
from .fetch import Fetcher
from .util import create_json, iso_utc, parse_iso, read_jsonl, sha256_bytes, write_jsonl
from .v4 import Refusal

PREDICTIONS, SEAL, SUMMARY = "predictions.jsonl", "seal.json", "summary.json"
PREREGISTRATION = Path(__file__).resolve().parents[1] / "docs" / "v4-preregistration.md"


# ---------------------------------------------------------------- sealing

def probabilities(market_vector, model):
    """The two registered families for one board: (market_raw, market_recal_pooled)."""
    raw = M.validate_probs(market_vector)
    recalibrated = M.recal_probs(raw, model["alpha"], model["prob_floor"])
    return tuple([round(float(p), 12) for p in family] for family in (raw, recalibrated))


def paper_trades(row, probs, paper):
    """Label-blind decisions per fee scenario, or None if a quote is not on a whole cent."""
    try:
        bids, asks = B.quote_cents(row["buckets"])
    except ValueError:
        return None
    decisions = {}
    for scale in paper["fee_sensitivity"]:
        chosen = B.decide(probs, bids, asks, paper["margin"], scale * paper["fee_multiplier"], paper["fee_rate"], paper["contracts"])
        decisions[f"fee_{scale:g}x"] = [{"bucket_id": row["buckets"][trade["bucket_index"]]["bucket_id"], "side": trade["side"],
                                         "quoted_price_c": trade["quoted_price_c"]} for trade in chosen]
    return decisions


def _intact(cfg, place, day, folder, record):
    """Whether a capture is readable, unaltered, made inside its window and made under these registered values."""
    if record["status"] != collect.CAPTURED or collect.damaged_files(folder, record):
        return False
    opens, closes = v4.capture_window(cfg, place, day)
    in_window = opens <= parse_iso(record["started_utc"]) <= parse_iso(record["finished_utc"]) <= closes
    return in_window and record["registered_sha256"] == v4.registered_sha256(cfg)


def _city_day(cfg, place, day):
    """(coverage entry, prediction or None) for one registered city and day, from its stored record alone."""
    folder = collect.record_dir(cfg, day, place["code"])
    record = collect.read_record(cfg, day, place["code"])
    manifest = folder / "manifest.json"
    entry = {"event_date": day.isoformat(), "city": place["code"],
             "record_sha256": sha256_bytes(manifest.read_bytes()) if manifest.is_file() else None}
    if record["status"] == collect.MISSED:
        return {**entry, "status": "missed", "reasons": [record["reason"]]}, None
    if not _intact(cfg, place, day, folder, record):
        return {**entry, "status": "excluded", "reasons": ["record_not_intact"]}, None
    rules, row = collect.snapshot(cfg, place, day, collect.read_inputs(folder))
    vector = replay.market_vector(row)
    problems = collect.market_problems(rules, row) or ([] if vector else [R.QUOTES_UNAVAILABLE])
    if problems:
        return {**entry, "status": "excluded", "reasons": problems}, None
    raw, recalibrated = probabilities(vector, cfg["registered"]["model"])
    return {**entry, "status": "sealed", "reasons": []}, {
        "event_id": row["event_id"], "event_date": entry["event_date"], "city": place["code"], "cutoff_utc": row["cutoff_utc"],
        "snapshot_fingerprint": row["fingerprint"], "record_sha256": entry["record_sha256"],
        "buckets": [{key: bucket[key] for key in ("bucket_id", "ticker", "lo", "hi")} for bucket in row["buckets"]],
        "market_raw": raw, "market_recal_pooled": recalibrated,
        "paper_trades": paper_trades(row, recalibrated, cfg["registered"]["paper"])}


def seal(cfg, now, registered=v4.REGISTERED_SHA256):
    """Freeze every eligible event's predictions and paper trades. Refuses until the window has closed, and runs once."""
    v4.require_registered(cfg, registered)
    folder = Path(cfg["paths"]["evidence_dir"])
    places = [v4.city(cfg, code) for code in cfg["registered"]["cities"]]
    closes = max(v4.capture_window(cfg, place, v4.window(cfg)[1])[1] for place in places)
    if (folder / SEAL).exists():
        raise Refusal("the predictions are already sealed")
    if now <= closes:
        raise Refusal(f"the test window is open until {iso_utc(closes.timestamp())}")
    if cfg["registered"]["regime"] == contracts.TWC and not contracts.TWC_WORDING_CONFIRMED:
        raise Refusal("the Weather Company rule wording is unconfirmed; see docs/settlement-regimes.md")
    collect.record_missed_days(cfg, now)
    results = [_city_day(cfg, place, day) for day in v4.window_days(cfg) for place in places]
    coverage = [entry for entry, _ in results]
    predictions = [prediction for _, prediction in results if prediction]
    write_jsonl(folder / PREDICTIONS, predictions)
    counts = {status: sum(entry["status"] == status for entry in coverage) for status in ("sealed", "excluded", "missed")}
    create_json(folder / SEAL, {
        "experiment_id": cfg["experiment_id"], "sealed_utc": iso_utc(now.timestamp()),
        "predictions_sha256": sha256_bytes((folder / PREDICTIONS).read_bytes()),
        "registered_sha256": v4.registered_sha256(cfg), "config_sha256": cfg["_sha256"],
        "preregistration_sha256": sha256_bytes(PREREGISTRATION.read_bytes()),
        "rules_parser": contracts.TWC_PARSE_VERSION, "counts": counts, "city_days": coverage})
    return counts


# ---------------------------------------------------------------- scoring

class KalshiOutcomes:
    """Settled contracts of the sealed events. The only v4 code that reads results. score() calls it after every check.

    Not yet run against the real service."""

    def __init__(self, cfg, opener=None):
        http = cfg["http"]
        self.cfg = cfg
        self.fetcher = Fetcher(cfg["paths"]["evidence_dir"], http["timeout_s"], http["max_retries"], http["backoff_s"],
                               http["min_interval_s"], opener=opener, store=False)

    def __call__(self, predictions):
        wanted = {prediction["event_id"] for prediction in predictions}
        found = {}
        for code in sorted({prediction["city"] for prediction in predictions}):
            series = self.cfg["registered"]["cities"][code]["series"]
            for archive in (True, False):  # old days move to the archive; it wins where both have a contract
                markets, _ = kalshi.fetch_catalogue(self.fetcher, self.cfg["sources"]["kalshi_base"], series, archive=archive)
                for market in markets:
                    if market.get("event_ticker") in wanted:
                        found.setdefault(market["event_ticker"], {}).setdefault(market["ticker"], market)
        return {event_id: list(contracts_by_ticker.values()) for event_id, contracts_by_ticker in found.items()}


def seal_commit(folder):
    """The git commit holding the seal exactly as it is on disk, or None."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=folder, capture_output=True, text=True)

    files = (PREDICTIONS, SEAL)
    if git("ls-files", "--error-unmatch", *files).returncode or git("diff", "--quiet", "HEAD", "--", *files).returncode:
        return None
    return git("log", "-1", "--format=%H", "--", SEAL).stdout.strip() or None


def check_ready(cfg, now, registered, commit_of):
    """Every condition that can be checked without an outcome. Returns (seal, its commit, predictions) or refuses."""
    v4.require_registered(cfg, registered)
    reg, folder = cfg["registered"], Path(cfg["paths"]["evidence_dir"])
    if now.astimezone(timezone.utc).date() < date.fromisoformat(reg["score_on"]):
        raise Refusal(f"the registered scoring date is {reg['score_on']}")
    if not (folder / SEAL).exists():
        raise Refusal("the predictions are not sealed")
    if (folder / SUMMARY).exists():
        raise Refusal("v4 has already been scored, and it is scored once")
    sealed = json.loads((folder / SEAL).read_text())
    if sealed["registered_sha256"] != v4.registered_sha256(cfg):
        raise Refusal("the seal was made under different registered values")
    if not (folder / PREDICTIONS).exists() or sha256_bytes((folder / PREDICTIONS).read_bytes()) != sealed["predictions_sha256"]:
        raise Refusal("the predictions do not match their seal")
    expected = {(day.isoformat(), code) for day in v4.window_days(cfg) for code in reg["cities"]}
    if {(entry["event_date"], entry["city"]) for entry in sealed["city_days"]} != expected:
        raise Refusal("the seal does not account for every registered city-day")
    predictions = read_jsonl(folder / PREDICTIONS)
    distinct = len({prediction["event_id"] for prediction in predictions})
    if distinct != len(predictions):
        raise Refusal("the sealed predictions repeat an event")
    if distinct < reg["min_events"]:
        raise Refusal(f"{distinct} events are sealed and the registered minimum is {reg['min_events']}; the test is not completed")
    commit = commit_of(folder)
    if not commit:
        raise Refusal("the seal is not committed to git as it stands; commit it first, because scoring cannot be undone")
    return sealed, commit, predictions


def label_of(prediction, markets, deadline):
    label = contracts.make_label(prediction["event_id"], markets, prediction)
    if not markets:
        label["reasons"] = [R.MISSING_CATALOGUE]
    elif label["settlement_ts"] and parse_iso(label["settlement_ts"]) >= deadline:  # the same answer however late this runs
        label["reasons"] = sorted({*label["reasons"], R.SETTLEMENT_UNRESOLVED})
    return label


def paper_results(cfg, predictions, labels):
    """Secondary, and never part of the decision: the sealed paper trades settled after fees and slippage."""
    reg = cfg["registered"]
    paper, rule = reg["paper"], reg["decision"]
    slipped = f"fee_1x_slippage_{paper['slippage_cents']}c"
    scenarios = [(f"fee_{scale:g}x", scale, 0) for scale in paper["fee_sensitivity"]] + [(slipped, 1.0, paper["slippage_cents"])]
    usable = [prediction for prediction in predictions if prediction["paper_trades"] is not None]
    results, settled_trades = {}, []
    for name, scale, slippage in scenarios:
        events, trades = [], []
        for prediction in usable:
            settled = B.settle(prediction["paper_trades"][f"fee_{scale:g}x"], labels[prediction["event_id"]]["winner_bucket"],
                               slippage, scale * paper["fee_multiplier"], paper["fee_rate"], paper["contracts"])
            events.append({"event_id": prediction["event_id"], "date": prediction["event_date"],
                           "pnl": sum(trade["pnl"] for trade in settled)})
            trades += [{"event_id": prediction["event_id"], "date": prediction["event_date"], "city": prediction["city"],
                        "scenario": name, **trade} for trade in settled]
        results[name] = B._metrics(events, trades, 0, rule["block_days"], rule["block_sensitivity"], rule["bootstrap_reps"],
                                   rule["seed"], *v4.window(cfg))
        settled_trades += trades
    lower = results["fee_1x"]["ci95_block"][0]
    profitable = lower is not None and lower > 0 and results[slipped]["mean_pnl_per_event"] > 0
    return {"events_without_whole_cent_quotes": len(predictions) - len(usable), "scenarios": results,
            "decision": "profitable" if profitable else "no supported profit"}, settled_trades


def score(cfg, now, outcomes, registered=v4.REGISTERED_SHA256, commit_of=seal_commit):
    """Score v4 once. `outcomes` maps sealed predictions to settled contracts and is not called until every check passes."""
    sealed, commit, predictions = check_ready(cfg, now, registered, commit_of)
    reg, folder = cfg["registered"], Path(cfg["paths"]["evidence_dir"])
    rule, floor = reg["decision"], reg["model"]["prob_floor"]
    deadline = datetime.combine(date.fromisoformat(reg["score_on"]) + timedelta(days=1), time.min, timezone.utc)
    markets = outcomes(predictions)
    labels = {p["event_id"]: label_of(p, markets.get(p["event_id"], []), deadline) for p in predictions}
    valid = [prediction for prediction in predictions if E.label_ok(labels[prediction["event_id"]])]
    if len(valid) < reg["min_events"]:
        raise Refusal(f"{len(valid)} sealed events have a valid outcome and the registered minimum is {reg['min_events']}; "
                      "the test is not completed and no score was computed")

    rows = []
    for prediction in valid:
        label = labels[prediction["event_id"]]
        winner = E.winner_index(prediction, label)
        raw, recalibrated = (E.score(prediction[family], winner, floor)["log_loss"]
                             for family in (reg["model"]["baseline"], reg["model"]["candidate"]))
        rows.append({"event_id": prediction["event_id"], "event_date": prediction["event_date"], "city": prediction["city"],
                     "winner_bucket": label["winner_bucket"], "log_loss_raw": raw, "log_loss_recalibrated": recalibrated,
                     "delta": recalibrated - raw})
    h1 = pooled.pooled_h1_result([row["event_date"] for row in rows], [row["delta"] for row in rows], rule["block_days"],
                                 rule["block_sensitivity"], rule["bootstrap_reps"], rule["seed"], *v4.window(cfg),
                                 h1_threshold=rule["threshold_nats"])
    paper, trades = paper_results(cfg, valid, labels)
    by_city = {}
    for code in reg["cities"]:
        deltas = [row["delta"] for row in rows if row["city"] == code]
        by_city[code] = {"n": len(deltas), "mean_delta": float(np.mean(deltas)) if deltas else None}
    scored = {row["event_id"] for row in rows}
    summary = {
        "experiment_id": cfg["experiment_id"], "scored_utc": iso_utc(now.timestamp()), "seal_commit": commit,
        "registered_sha256": sealed["registered_sha256"], "predictions_sha256": sealed["predictions_sha256"],
        "h1": {**{key: h1[key] for key in ("n", "mean_delta", "ci95_block", "block_days", "sensitivity", "calendar_span")},
               "threshold_nats": rule["threshold_nats"], "supported": h1["h1_supported"]},
        "conclusion": ("H1 is supported." if h1["h1_supported"] else
                       "H1 is not supported: the 14:00 lead from v3 did not replicate."),
        "secondary": {
            "mean_log_loss": {key: float(np.mean([row[key] for row in rows])) for key in ("log_loss_raw", "log_loss_recalibrated")},
            "by_city": by_city,
            "paper": paper},
        "coverage": sealed["counts"],
        "dropped_after_sealing": {event_id: label["reasons"] for event_id, label in labels.items() if event_id not in scored},
    }
    write_jsonl(folder / "outcomes.jsonl", [labels[prediction["event_id"]] for prediction in predictions])
    write_jsonl(folder / "evaluation_rows.jsonl", rows)
    write_jsonl(folder / "trades.jsonl", trades)
    create_json(folder / SUMMARY, summary)
    return summary
