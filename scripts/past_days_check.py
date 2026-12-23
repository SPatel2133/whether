"""The past-days check: v4's 14:00 test, run once on settled days that no test had used (docs/past-days-check.md).

    python scripts/past_days_check.py power      # the chance of each answer, from v3's committed results (--write saves it)
    python scripts/past_days_check.py download   # each board up to 14:00, and its results in a separate file that stays closed
    python scripts/past_days_check.py seal       # freeze the predictions without opening the results, then commit them
    python scripts/past_days_check.py score      # once, and only from a committed seal
"""
import argparse
import json
import os
import sys
import threading
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forecast_lab import collect, config, contracts, kalshi, pooled, replay, sealed, v4
from forecast_lab import evaluation as E
from forecast_lab import reasons as R
from forecast_lab.fetch import Fetcher, FetchError
from forecast_lab.service import assert_outcome_free
from forecast_lab.util import create_json, iso_utc, parse_iso, sha256_bytes, write_json, write_jsonl
from scripts import v4_power

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs" / "past-days-1400.toml"
REGISTRATION = ROOT / "docs" / "past-days-check.md"
REGISTERED_SHA256 = "9625975fa9458a768cc964a1bb014efa0f3df3c1fd951e03c01b462d3cfd2693"
HELD, STOP, INCONCLUSIVE = "held", "not worth it", "inconclusive"
RESULT_FIELDS = ("ticker", "status", "result", "expiration_value", "settlement_ts", "settlement_bounds_type")
EVENTS = (650, 600, 500)       # every board, a realistic number, and the registered minimum
V4_EVENTS = 1000               # what v4 would have with about one city-day in ten lost
MEASURED = (0.005, 0.0, -0.0025, -0.005, -0.0075, -0.01, -0.0125, -0.0154, -0.0187, -0.025)
SIMULATIONS, SIM_SEED = 5000, 20261222


def verdict(mean, upper, rule):
    """The registered answer (§3), for one result or for arrays of simulated ones."""
    held = (upper < 0) & (mean <= -rule["threshold_nats"])
    return np.where(held, HELD, np.where(mean > rule["stop_above_nats"], STOP, INCONCLUSIVE))


# ---------------------------------------------------------------- chances, before any data

def _simulate(job):
    events, sums, counts, rule = job
    return v4_power.simulate(sums, counts, events, rule["block_days"], rule["bootstrap_reps"], SIMULATIONS, SIM_SEED + events)


def chances():
    """How often each answer comes out for an assumed true gain, and v4's chance of passing for a measured one."""
    rule = config.load(CONFIG)["registered"]["decision"]
    rows = v4_power.v3_deltas()
    v4_power.check_reproduces_v3(rows)
    _, _, _, sums, counts = v4_power.five_city_days(rows)
    sizes = (*EVENTS, V4_EVENTS)
    with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        simulated = dict(zip(sizes, pool.map(_simulate, [(n, sums, counts, rule) for n in sizes])))
    answers = {}
    for n in EVENTS:
        means, uppers = simulated[n]
        answers[str(n)] = {str(effect): {name: round(float(np.mean(verdict(means + effect, uppers + effect, rule) == name)), 3)
                                         for name in (HELD, INCONCLUSIVE, STOP)} for effect in v4_power.EFFECTS}
    error = np.random.default_rng(SIM_SEED).permutation(simulated[EVENTS[0]][0])    # how far a check can be off by chance
    means, uppers = simulated[V4_EVENTS]
    passes = {str(x): round(v4_power.supported_rate(means, uppers, x - error, rule["threshold_nats"]), 2) for x in MEASURED}
    return {"simulation": {"tests_per_cell": SIMULATIONS, "bootstrap_reps": rule["bootstrap_reps"], "seed": SIM_SEED},
            "answer_rate_by_events_and_true_effect": answers, "v4_events": V4_EVENTS, "v4_pass_rate_by_measured_effect": passes}


# ---------------------------------------------------------------- download

def _input_path(cfg, day, code):
    return Path(cfg["paths"]["input_dir"]) / f"{day.isoformat()}-{code}.json"


def _fetcher(cfg, opener):
    made = Fetcher.from_config(cfg)
    made.opener = opener or made.opener
    return made


def _value_format(value):
    try:
        return "whole number" if float(value).is_integer() else "decimal"
    except (TypeError, ValueError):
        return "none" if value in (None, "") else "other"


def download(cfg, say=print, opener=None, workers=4):
    """Store every board as it stood at the cutoff and, separately, its results. Safe to rerun. Prints counts only."""
    base, period = cfg["sources"]["kalshi_base"], cfg["registered"]["quotes"]["candle_period_min"]
    places = [v4.city(cfg, code) for code in cfg["registered"]["cities"]]
    wanted = {contracts.event_ticker(place["series"], day): (day, place) for place in places for day in v4.window_days(cfg)}
    boards = {}
    for place in places:
        for archive in (True, False):    # older days are in the archive, which wins where both have a contract
            markets, _ = kalshi.fetch_catalogue(_fetcher(cfg, opener), base, place["series"], archive=archive)
            for market in markets:
                if market.get("event_ticker") in wanted:
                    boards.setdefault(market["event_ticker"], {}).setdefault(market["ticker"], (market, archive))
    say(f"{len(boards)} of {len(wanted)} events are listed, with {sum(map(len, boards.values()))} contracts")

    local, failures = threading.local(), Counter()

    def prices(job):
        event_id, ticker = job
        day, place = wanted[event_id]
        market, archive = boards[event_id][ticker]
        opened, cut = int(parse_iso(market["open_time"]).timestamp()), int(v4.cutoff(cfg, place, day).timestamp())
        if opened > cut:
            return job, []
        if not hasattr(local, "fetcher"):
            local.fetcher = _fetcher(cfg, opener)
        try:
            rows, _ = kalshi.fetch_candles(local.fetcher, base, place["series"], ticker, opened, cut, period, archive=archive)
        except FetchError as error:
            failures[error.failure_class] += 1
            return job, None
        return job, [row if archive else kalshi.live_candle(row) for row in rows if int(row["end_period_ts"]) <= cut]

    jobs = [(event_id, ticker) for event_id in sorted(boards) for ticker in sorted(boards[event_id])]
    candles = {}
    with ThreadPoolExecutor(workers) as pool:
        for done, (job, rows) in enumerate(pool.map(prices, jobs), 1):
            candles[job] = rows
            if done % 500 == 0:
                say(f"prices: {done} of {len(jobs)} contracts")
    if failures:
        raise SystemExit(f"{sum(failures.values())} price requests failed ({dict(failures)}). Nothing was stored. Run this again to "
                         "resume.")

    results, statuses, formats = {}, Counter(), Counter()
    for event_id, board in sorted(boards.items()):
        day, place = wanted[event_id]
        inputs = {"markets": [{field: board[ticker][0].get(field) for field in collect.MARKET_FIELDS} for ticker in sorted(board)],
                  "candles": {ticker: candles[event_id, ticker] for ticker in sorted(board)}, "forecast": [], "observations": []}
        assert_outcome_free(inputs)
        write_json(_input_path(cfg, day, place["code"]), inputs)
        results[event_id] = [{field: board[ticker][0].get(field) for field in RESULT_FIELDS} for ticker in sorted(board)]
        statuses.update(row["status"] for row in results[event_id])
        formats.update({_value_format(row["expiration_value"]) for row in results[event_id]})
    write_json(cfg["paths"]["outcome_file"], results)
    say(f"stored {len(results)} boards and {sum(map(len, candles.values()))} hourly prices; contract statuses {dict(statuses)}; "
        f"format of the settled value, by event {dict(formats)}")
    return len(results)


# ---------------------------------------------------------------- seal

def _city_day(cfg, place, day):
    """(coverage entry, prediction or None), from the stored board alone. Same eligibility as v4 §4, points 3 to 5."""
    entry, path = {"event_date": day.isoformat(), "city": place["code"], "input_sha256": None}, _input_path(cfg, day, place["code"])
    if not path.exists():
        return {**entry, "status": "excluded", "reasons": [R.MISSING_CATALOGUE]}, None
    data = path.read_bytes()
    entry["input_sha256"] = sha256_bytes(data)
    rules, row = collect.snapshot(cfg, place, day, json.loads(data))
    vector = replay.market_vector(row)
    problems = collect.market_problems(rules, row) or ([] if vector else [R.QUOTES_UNAVAILABLE])
    if problems:
        return {**entry, "status": "excluded", "reasons": problems}, None
    raw, recalibrated = sealed.probabilities(vector, cfg["registered"]["model"])
    return {**entry, "status": "sealed", "reasons": []}, {
        "event_id": row["event_id"], "event_date": entry["event_date"], "city": place["code"], "cutoff_utc": row["cutoff_utc"],
        "snapshot_fingerprint": row["fingerprint"], "input_sha256": entry["input_sha256"],
        "buckets": [{key: bucket[key] for key in ("bucket_id", "ticker", "lo", "hi")} for bucket in row["buckets"]],
        "market_raw": raw, "market_recal_pooled": recalibrated}


def audit(cfg):
    """Every city-day with its status, and the predictions. Never opens the results."""
    places = [v4.city(cfg, code) for code in cfg["registered"]["cities"]]
    pairs = [_city_day(cfg, place, day) for day in v4.window_days(cfg) for place in places]
    return [entry for entry, _ in pairs], [prediction for _, prediction in pairs if prediction]


def seal(cfg, now, registered=None):
    """Freeze the predictions, once. The results are hashed here, so they cannot change later, but not read."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    folder = Path(cfg["paths"]["evidence_dir"])
    if (folder / sealed.SEAL).exists():
        raise v4.Refusal("the predictions are already sealed")
    city_days, predictions = audit(cfg)
    write_jsonl(folder / sealed.PREDICTIONS, predictions)
    counts = Counter(entry["status"] for entry in city_days)
    create_json(folder / sealed.SEAL, {
        "experiment_id": cfg["experiment_id"], "sealed_utc": iso_utc(now.timestamp()),
        "predictions_sha256": sha256_bytes((folder / sealed.PREDICTIONS).read_bytes()),
        "results_sha256": sha256_bytes(Path(cfg["paths"]["outcome_file"]).read_bytes()),
        "registered_sha256": v4.registered_sha256(cfg), "config_sha256": cfg["_sha256"],
        "registration_sha256": sha256_bytes(REGISTRATION.read_bytes()), "rules_parser": contracts.TWC_PARSE_VERSION,
        "counts": dict(counts), "city_days": city_days})
    return counts


# ---------------------------------------------------------------- score

def score(cfg, now, registered=None, commit_of=sealed.seal_commit):
    """Open the results, once, after every condition holds."""
    seal_record, commit, predictions = sealed.check_ready(cfg, now, registered or REGISTERED_SHA256, commit_of)
    data = Path(cfg["paths"]["outcome_file"]).read_bytes()
    if sha256_bytes(data) != seal_record["results_sha256"]:
        raise v4.Refusal("the stored results are not the ones that were there when the predictions were sealed")
    reg, folder = cfg["registered"], Path(cfg["paths"]["evidence_dir"])
    rule, model = reg["decision"], reg["model"]
    deadline = datetime.combine(date.fromisoformat(reg["score_on"]) + timedelta(days=1), time.min, timezone.utc)
    results = json.loads(data)
    labels = {p["event_id"]: sealed.label_of(p, results.get(p["event_id"], []), deadline) for p in predictions}
    rows = []
    for prediction in predictions:
        label = labels[prediction["event_id"]]
        if not E.label_ok(label):
            continue
        winner = E.winner_index(prediction, label)
        raw, recalibrated = (E.score(prediction[family], winner, model["prob_floor"])["log_loss"]
                             for family in (model["baseline"], model["candidate"]))
        rows.append({"event_id": prediction["event_id"], "event_date": prediction["event_date"], "city": prediction["city"],
                     "winner_bucket": label["winner_bucket"], "log_loss_raw": raw, "log_loss_recalibrated": recalibrated,
                     "delta": recalibrated - raw})
    if len(rows) < reg["min_events"]:
        raise v4.Refusal(f"{len(rows)} events have a valid result and the registered minimum is {reg['min_events']}; no score was computed")
    h1 = pooled.pooled_h1_result([row["event_date"] for row in rows], [row["delta"] for row in rows], rule["block_days"],
                                 rule["block_sensitivity"], rule["bootstrap_reps"], rule["seed"], *v4.window(cfg),
                                 h1_threshold=rule["threshold_nats"])
    scored = {row["event_id"] for row in rows}
    by_city = {code: [row["delta"] for row in rows if row["city"] == code] for code in reg["cities"]}
    summary = {
        "experiment_id": cfg["experiment_id"], "scored_utc": iso_utc(now.timestamp()), "seal_commit": commit,
        "registered_sha256": seal_record["registered_sha256"], "predictions_sha256": seal_record["predictions_sha256"],
        "result": {**{key: h1[key] for key in ("n", "mean_delta", "ci95_block", "block_days", "sensitivity", "calendar_span")},
                   "threshold_nats": rule["threshold_nats"], "stop_above_nats": rule["stop_above_nats"],
                   "answer": str(verdict(h1["mean_delta"], h1["ci95_block"][1], rule))},
        "secondary": {
            "mean_log_loss": {key: float(np.mean([row[key] for row in rows])) for key in ("log_loss_raw", "log_loss_recalibrated")},
            "by_city": {code: {"n": len(d), "mean_delta": float(np.mean(d)) if d else None} for code, d in by_city.items()}},
        "coverage": seal_record["counts"],
        "excluded_before_sealing": dict(Counter(reason for entry in seal_record["city_days"] for reason in entry["reasons"])),
        "dropped_after_sealing": {event_id: label["reasons"] for event_id, label in labels.items() if event_id not in scored}}
    write_jsonl(folder / "evaluation_rows.jsonl", rows)
    write_jsonl(folder / "outcomes.jsonl", [labels[prediction["event_id"]] for prediction in predictions])
    create_json(folder / sealed.SUMMARY, summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=("power", "download", "audit", "seal", "score"))
    parser.add_argument("--write", action="store_true", help="power: save evidence/past-days-1400/power.json")
    args = parser.parse_args()
    cfg, now = config.load(CONFIG), datetime.now(timezone.utc)
    saved = ROOT / cfg["paths"]["evidence_dir"] / "power.json"
    try:
        if args.step == "power":
            result = chances()
            print(json.dumps(result, indent=2))
            if args.write:
                write_json(saved, result)
            elif json.loads(saved.read_text()) != json.loads(json.dumps(result)):
                sys.exit("the recomputed chances differ from the committed ones")
        elif args.step == "download":
            v4.require_registered(cfg, REGISTERED_SHA256)
            download(cfg)
        elif args.step == "audit":
            city_days, _ = audit(cfg)
            print(dict(Counter(entry["status"] for entry in city_days)))
            print(dict(Counter(f"{entry['city']}: {reason}" for entry in city_days for reason in entry["reasons"])))
        elif args.step == "seal":
            print(dict(seal(cfg, now)))
        else:
            print(json.dumps(score(cfg, now), indent=2))
    except v4.Refusal as refusal:
        sys.exit(f"refused: {refusal}")


if __name__ == "__main__":
    main()
