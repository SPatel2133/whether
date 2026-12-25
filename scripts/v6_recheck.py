"""Try to break v6's result after scoring: an independent recount, slower and dearer trades, one city left out, two halves, and a placebo.

Exploratory. It reads the sealed predictions, the stored prices and the opened results, and changes neither registered answer.
"""
import json
import math
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import v6_new_cities as v6

HALF = "2026-10-18"


def spread(by_day, reps=4000, seed=11):
    """Mean per day with a 95% interval that resamples whole calendar weeks. Written apart from the registered one."""
    order = sorted(by_day)
    first = date.fromisoformat(order[0]).toordinal()
    weeks = defaultdict(list)
    for day in order:
        weeks[(date.fromisoformat(day).toordinal() - first) // 7].append(by_day[day])
    blocks, rng = list(weeks.values()), np.random.default_rng(seed)
    means = []
    for _ in range(reps):
        chosen = [blocks[i] for i in rng.integers(0, len(blocks), len(blocks))]
        flat = [x for block in chosen for x in block]
        means.append(sum(a for a, _ in flat) / sum(n for _, n in flat))
    everything = [x for block in blocks for x in block]
    return sum(a for a, _ in everything) / sum(n for _, n in everything), *np.quantile(means, [0.025, 0.975])


def line(name, by_day, unit, digits=4):
    mean, low, high = spread(by_day)
    print(f"{name:34s} {mean:+.{digits}f} [{low:+.{digits}f}, {high:+.{digits}f}] {unit}")


def main():
    cfg = v6.load()
    reg, evidence = cfg["registered"], v6.ROOT / cfg["paths"]["evidence_dir"]
    outcomes = json.loads((v6.ROOT / cfg["paths"]["outcomes"]).read_text())
    predictions = [json.loads(text) for text in (evidence / "predictions.jsonl").read_text().splitlines()]
    winner = {event: [row["ticker"] for row in rows if row["result"] == "yes"] for event, rows in outcomes.items()}
    kept = [p for p in predictions if len(winner[p["event"]]) == 1]
    boards = {p["event"]: json.loads((v6.folder(cfg, "boards") / f"{p['event']}.json").read_text())["prices"] for p in kept}
    calendar = [d.isoformat() for d in v6.days(cfg)]

    def gain(p, odds):
        i = p["tickers"].index(winner[p["event"]][0])
        return math.log(max(p["market"][i], 1e-4)) - math.log(max(odds[i], 1e-4))

    def losses(part, odds=lambda p: p["mix"]):
        by_day = defaultdict(lambda: (0.0, 0))
        for p in part:
            total, n = by_day[p["day"]]
            by_day[p["day"]] = (total + gain(p, odds(p)), n + 1)
        return by_day

    def money(part, delay=2, extra=0.0):
        by_day = {day: (0.0, 1) for day in calendar if any(p["day"] == day for p in part)}
        for p in part:
            zone = ZoneInfo(reg["cities"][p["city"]]["timezone"])
            moment = datetime.combine(date.fromisoformat(p["day"]), datetime.min.time(), zone).replace(hour=p["cutoff"]) + timedelta(minutes=delay)
            for i, ticker in enumerate(p["tickers"]):
                past = [row for row in boards[p["event"]].get(ticker, []) if row[0] <= moment.timestamp()]
                if not past or past[-1][1] is None or past[-1][2] is None:
                    continue
                won = ticker == winner[p["event"]][0]
                for price, chance, pays in ((100 * float(past[-1][2]), lambda o: o[i], won), (100 - 100 * float(past[-1][1]), lambda o: 1 - o[i], not won)):
                    cost = price + math.ceil(round(7 * price * (1 - price / 100), 6)) / 100
                    if 1 <= price <= 99 and 100 * chance(p["model"]) - cost >= 5 and 100 * chance(p["mix"]) - cost >= 1:
                        by_day[p["day"]] = (by_day[p["day"]][0] + (100 if pays else 0) - cost - extra, 1)
        return by_day
    print(f"{len(kept)} predictions")
    line("recount: mix minus market", losses(kept), "nats, below zero is better")
    line("recount: pretend profit", money(kept), "cents a day", 1)
    print("--- harder trading")
    for name, options in (("5 minutes later", {"delay": 5}), ("10 minutes later", {"delay": 10}), ("1 cent worse on every trade", {"extra": 1}),
                          ("2 cents worse on every trade", {"extra": 2})):
        line(name, money(kept, **options), "cents a day", 1)
    print("--- leaving out one city: smallest gain and smallest profit")
    cities = sorted({p["city"] for p in kept})
    without = {c: [p for p in kept if p["city"] != c] for c in cities}
    weakest = max(cities, key=lambda c: spread(losses(without[c]), 10)[0])
    line(f"gain without {weakest}", losses(without[weakest]), "nats")
    poorest = min(cities, key=lambda c: spread(money(without[c]), 10)[0])
    line(f"profit without {poorest}", money(without[poorest]), "cents a day", 1)
    print("--- two halves")
    for name, part in (("to Oct 17", [p for p in kept if p["day"] < HALF]), ("from Oct 18", [p for p in kept if p["day"] >= HALF])):
        line(f"gain {name}", losses(part), "nats")
        line(f"profit {name}", money(part), "cents a day", 1)
    print("--- placebo: the model's odds taken from the same city and hour a week earlier")
    index = {(p["city"], p["day"], p["cutoff"]): p for p in kept}
    fake = []
    for p in kept:
        old = index.get((p["city"], (date.fromisoformat(p["day"]) - timedelta(days=7)).isoformat(), p["cutoff"]))
        if old:
            odds = v6.blend.mixed(np.array(p["market"]), np.array(old["model"]), reg["model"]["weights"][f"h{p['cutoff']:02d}"], 1e-4)
            fake.append({**p, "model": old["model"], "mix": odds.tolist()})
    line("placebo gain", losses(fake), "nats, should not be below zero")
    line("placebo profit", money(fake), "cents a day, should not be above zero", 1)


if __name__ == "__main__":
    main()
