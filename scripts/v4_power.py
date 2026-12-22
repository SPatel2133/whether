"""Sample size for experiment v4, computed from v3's committed 14:00 evidence (docs/v4-preregistration.md §5).

    python scripts/v4_power.py            # recompute and check evidence/v4/power.json
    python scripts/v4_power.py --write    # regenerate it

The only outcomes read are the ones v3 already scored and committed (2025-06-24 to 2026-08-13).
"""
import argparse
import json
import math
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forecast_lab import backtest, config, pooled
from forecast_lab.util import read_jsonl, write_json

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs" / "v4-live-1400.toml"
OUTPUT = ROOT / "evidence" / "v4" / "power.json"
V3 = ROOT / "evidence" / "v3"
CITIES = ("chi", "mia", "aus", "lax", "phil")
EFFECTS = (0.0, -0.005, -0.01, -0.0125, -0.0154, -0.0187)
EVENT_GRID = tuple(range(600, 1251, 50))
TARGET_POWER = 0.80
SIMULATIONS = 5000
SIM_SEED = 20261221
Z_975, Z_80 = 1.959964, 0.841621


def v3_deltas():
    """Per-event log loss(recalibrated) - log loss(raw) at 14:00 on v3's common cohort: (date, city, event, delta)."""
    floor = config.load(ROOT / "configs" / "v3-chi-1400.toml")["models"]["prob_floor"]
    recalibrated = {row["event_id"]: row for row in read_jsonl(V3 / "pooled-1400" / "predictions.jsonl")}
    rows = []
    for city in CITIES:
        folder = V3 / f"{city}-1400" / "eval-test"
        raw = {row["event_id"]: row for row in read_jsonl(folder / "predictions.jsonl")
               if ".market_raw@" in row["model_id"] and row["mode"] == "model"}
        scored = {}
        for row in read_jsonl(folder / "evaluation_rows.jsonl"):
            scored.setdefault(row["event_id"], {})[row["family"]] = row
        for event_id, families in scored.items():
            if not all(families.get(name, {}).get("mode") == "model" and "log_loss" in families[name]
                       for name in backtest.COMMON_FAMILIES):
                continue
            base = families["market_raw"]
            winner = raw[event_id]["bucket_ids"].index(base["winner_bucket"])
            delta = pooled._log_loss(recalibrated[event_id], winner, floor) - pooled._log_loss(raw[event_id], winner, floor)
            rows.append((date.fromisoformat(base["event_date"]), city, event_id, delta))
    return sorted(rows)


def check_reproduces_v3(rows):
    """Fail unless these deltas give back the result v3 published."""
    published = json.loads((V3 / "pooled-1400" / "summary.json").read_text())["h1"]
    span = [date.fromisoformat(value) for value in published["calendar_span"]]
    again = pooled.pooled_h1_result([r[0] for r in rows], [r[3] for r in rows], start=span[0], end=span[1])
    same = (again["n"] == published["n"]
            and np.allclose([again["mean_delta"], *again["ci95_block"]],
                            [published["mean_delta"], *published["ci95_block"]], rtol=0, atol=1e-9))
    if not same:
        raise ValueError("recomputed 14:00 deltas do not reproduce evidence/v3/pooled-1400/summary.json")
    return again


def five_city_days(rows):
    """Daily sums and counts for the stretch in which all five cities were in v3's test window."""
    first = max(min(r[0] for r in rows if r[1] == city) for city in CITIES)
    last = max(r[0] for r in rows)
    kept = [r for r in rows if r[0] >= first]
    n_days = (last - first).days + 1
    sums, counts = np.zeros(n_days), np.zeros(n_days)
    for day, _, _, delta in kept:
        sums[(day - first).days] += delta
        counts[(day - first).days] += 1
    return first, last, np.array([r[3] for r in kept]), sums, counts


def bootstrap_means(sums, counts, block_days, reps, rng):
    """evaluation.block_bootstrap_means on daily totals: the same draws and the same means, without the event loop."""
    def block_totals(values):
        running = np.concatenate([[0.0], np.cumsum(np.concatenate([values, values[:block_days - 1]]))])
        return running[block_days:] - running[:-block_days]

    n_days = len(sums)
    starts = rng.integers(0, n_days, size=(reps, math.ceil(n_days / block_days)))
    return block_totals(sums)[starts].sum(1) / block_totals(counts)[starts].sum(1)


def simulate(sums, counts, n_events, block_days, reps, simulations, seed):
    """Simulated tests with no true effect: (mean, upper CI end) of each. Adding a constant effect shifts both by it."""
    rng = np.random.default_rng(seed)
    centred = sums - counts * (sums.sum() / counts.sum())
    n_days = n_events // len(CITIES)
    means, uppers = np.empty(simulations), np.empty(simulations)
    for i in range(simulations):
        starts = rng.integers(0, len(sums), size=math.ceil(n_days / 7))
        days = ((starts[:, None] + np.arange(7)) % len(sums)).ravel()[:n_days]
        s, c = centred[days], counts[days]
        means[i] = s.sum() / c.sum()
        uppers[i] = np.percentile(bootstrap_means(s, c, block_days, reps, rng), 97.5)
    return means, uppers


def supported_rate(means, uppers, effect, threshold):
    return float(np.mean((uppers + effect < 0) & (means + effect <= -threshold)))


def power_row(job):
    """Share of simulated tests that meet the H1 rule, for one sample size and every assumed true effect."""
    n_events, sums, counts, rule = job
    means, uppers = simulate(sums, counts, n_events, rule["block_days"], rule["bootstrap_reps"],
                             SIMULATIONS, SIM_SEED + n_events)
    return {str(effect): round(supported_rate(means, uppers, effect, rule["threshold_nats"]), 3) for effect in EFFECTS}


def paper_profit(n_events):
    """Why profit is not a hypothesis: events needed to detect v3's own 14:00 profit estimate."""
    trades = [t for t in read_jsonl(V3 / "pooled-1400" / "trades.jsonl")
              if t["strategy"] == "market_recal_pooled" and t["scenario"] == "fee_1x"]
    by_event = {}
    for trade in trades:
        by_event[trade["event_id"]] = by_event.get(trade["event_id"], 0.0) + trade["pnl"]
    values = np.array([*by_event.values(), *([0.0] * (n_events - len(by_event)))])
    mean, sd = float(values.mean()), float(values.std(ddof=1))
    return {"mean_per_event": round(mean, 4), "sd_per_event": round(sd, 4), "trades": len(trades),
            "events_for_80pct_power": int(math.ceil(((Z_975 + Z_80) * sd / mean) ** 2 / 100) * 100)}


def variance(rows):
    """Everything that does not involve random simulation."""
    v3 = check_reproduces_v3(rows)
    first, last, deltas, sums, counts = five_city_days(rows)
    mean, sd, n = float(deltas.mean()), float(deltas.std(ddof=1)), len(deltas)
    same_day = math.sqrt(((sums - counts * mean) ** 2).sum()) / n / (sd / math.sqrt(n))
    return {
        "v3_1400": {"events": v3["n"], "mean_delta": round(v3["mean_delta"], 4),
                    "ci95_block7": [round(x, 4) for x in v3["ci95_block"]],
                    "sd_per_event": round(float(np.std([r[3] for r in rows], ddof=1)), 4)},
        "by_city": {city: {"events": sum(r[1] == city for r in rows),
                           "mean_delta": round(float(np.mean([r[3] for r in rows if r[1] == city])), 4)}
                    for city in CITIES},
        "five_city_days": {"first": first.isoformat(), "last": last.isoformat(), "days": len(sums), "events": n,
                           "mean_delta": round(mean, 4), "sd_per_event": round(sd, 4),
                           "same_day_design_effect": round(same_day ** 2, 2)},
        "paper_profit_1x_fees": paper_profit(v3["n"]),
    }


def calculate():
    registered = config.load(CONFIG)["registered"]
    rule = registered["decision"]
    rows = v3_deltas()
    result = variance(rows)
    _, _, _, sums, counts = five_city_days(rows)
    planning = result["five_city_days"]["mean_delta"]
    if planning not in EFFECTS:
        raise ValueError(f"planning effect {planning} is missing from the effect grid")
    jobs = [(n_events, sums, counts, rule) for n_events in EVENT_GRID]  # each cell has its own seed
    with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        table = {str(job[0]): row for job, row in zip(jobs, pool.map(power_row, jobs))}
    enough = [n for n in EVENT_GRID if all(table[str(m)][str(planning)] >= TARGET_POWER for m in EVENT_GRID if m >= n)]
    start, end = (date.fromisoformat(registered[key]) for key in ("window_start", "window_end"))
    capacity = ((end - start) + timedelta(days=1)).days * len(CITIES)
    design = result["five_city_days"]["same_day_design_effect"]
    result.update({
        "planning_effect": planning,
        "target_power": TARGET_POWER,
        "decision_rule": f"7-day CI upper end < 0 and mean <= -{rule['threshold_nats']}",
        "normal_approximation_events": math.ceil(
            design * (result["five_city_days"]["sd_per_event"] * (Z_975 + Z_80) / planning) ** 2),
        "simulation": {"tests_per_cell": SIMULATIONS, "bootstrap_reps": rule["bootstrap_reps"], "seed": SIM_SEED,
                       "supported_rate_by_events_and_true_effect": table},
        "required_events": min(enough),
        "required_full_days": min(enough) // len(CITIES),
        "window": {"days": capacity // len(CITIES), "possible_events": capacity,
                   "share_that_may_be_missed": round(1 - min(enough) / capacity, 3)},
    })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="regenerate evidence/v4/power.json")
    args = parser.parse_args()
    result = calculate()
    print(json.dumps(result, indent=2))
    if args.write:
        write_json(OUTPUT, result)
        print(f"wrote {OUTPUT.relative_to(ROOT)}")
    elif json.loads(OUTPUT.read_text()) != json.loads(json.dumps(result)):
        sys.exit("recomputed power calculation differs from evidence/v4/power.json")


if __name__ == "__main__":
    main()
