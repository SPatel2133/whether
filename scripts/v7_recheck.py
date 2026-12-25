"""Try to break v7's result: an independent recount, slower and dearer trades, one city left out, two halves, one trade per board, and a placebo.

Exploratory. `rehearsal` runs it on the cities the method was built on, `exam` on the sealed ones after scoring. It changes no registered answer.
"""
import json
import math
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import v7_forward as v7
from scripts.v6_recheck import line, spread


def main(which):
    cfg = v7.load()
    reg = cfg["registered"]
    names = reg["train_groups"] if which == "rehearsal" else [reg["exam_group"]]
    path = v7.ROOT / cfg["paths"]["data_dir"] / "rehearsal.jsonl" if which == "rehearsal" else v7.ROOT / cfg["paths"]["evidence_dir"] / "predictions.jsonl"
    places, winner, prices = {}, {}, {}
    for name in names:
        part = v7.group(cfg, name)
        places |= part["registered"]["cities"]
        for event, rows in json.loads((v7.ROOT / part["paths"]["outcomes"]).read_text()).items():
            winner[event] = [row["ticker"] for row in rows if row["result"] == "yes"]
        for board in (v7.v6.folder(part, "boards")).glob("*.json"):
            prices[board.stem] = board
    kept = [p for p in map(json.loads, path.read_text().splitlines()) if len(winner[p["event"]]) == 1]
    boards = {event: json.loads(prices[event].read_text())["prices"] for event in {p["event"] for p in kept}}
    middle = sorted({p["day"] for p in kept})[len({p["day"] for p in kept}) // 2]

    def losses(part, key="final"):
        by_day = defaultdict(lambda: (0.0, 0))
        for p in part:
            i = p["tickers"].index(winner[p["event"]][0])
            total, n = by_day[p["day"]]
            by_day[p["day"]] = (total + math.log(max(p["market"][i], 1e-4)) - math.log(max(p[key][i], 1e-4)), n + 1)
        return by_day

    def money(part, delay=2, extra=0.0, least=reg["trades"]["edge_c"], one=False):
        by_day, trades = {p["day"]: (0.0, 1) for p in part}, 0
        for p in part:
            moment = datetime.combine(date.fromisoformat(p["day"]), datetime.min.time(), ZoneInfo(places[p["city"]]["timezone"])).replace(hour=p["cutoff"])
            moment, found = (moment + timedelta(minutes=delay)).timestamp(), []
            for i, ticker in enumerate(p["tickers"]):
                past = [row for row in boards[p["event"]].get(ticker, []) if row[0] <= moment]
                if not past or past[-1][1] is None or past[-1][2] is None:
                    continue
                won = ticker == winner[p["event"]][0]
                for price, chance, pays in ((100 * float(past[-1][2]), p["final"][i], won), (100 - 100 * float(past[-1][1]), 1 - p["final"][i], not won)):
                    cost = price + math.ceil(round(7 * price * (1 - price / 100), 6)) / 100
                    if 1 <= price <= 99 and 100 * chance - cost >= least:
                        found.append((100 * chance - cost, (100 if pays else 0) - cost - extra))
            for _, gain in sorted(found, reverse=True)[:1 if one else None]:
                by_day[p["day"]] = (by_day[p["day"]][0] + gain, 1)
                trades += 1
        return by_day, trades

    def cash(name, part, **options):
        by_day, trades = money(part, **options)
        line(f"{name} ({trades} trades)", by_day, "cents a day", 1)
    print(f"{len(kept)} predictions, {which}")
    line("recount: final minus market", losses(kept), "nats, below zero is better")
    cash("recount: pretend profit", kept)
    print("--- harder trading")
    for name, options in (("5 minutes later", {"delay": 5}), ("9 minutes later", {"delay": 9}), ("1 cent worse", {"extra": 1}), ("2 cents worse", {"extra": 2}),
                          ("only the best trade per board", {"one": True}), ("edge of 2 cents", {"least": 2}), ("edge of 4 cents", {"least": 4})):
        cash(name, kept, **options)
    print("--- leaving out the most helpful city")
    without = {c: [p for p in kept if p["city"] != c] for c in {p["city"] for p in kept}}
    weakest = max(without, key=lambda c: spread(losses(without[c]), 10)[0])
    poorest = min(without, key=lambda c: spread(money(without[c])[0], 10)[0])
    line(f"without {weakest}", losses(without[weakest]), "nats")
    cash(f"without {poorest}", without[poorest])
    print("--- two halves")
    for name, part in ((f"before {middle}", [p for p in kept if p["day"] < middle]), (f"from {middle}", [p for p in kept if p["day"] >= middle])):
        line(name, losses(part), "nats")
        cash(name, part)
    print("--- placebo: the same lean, taken from this city and hour a week earlier")
    index, fake = {(p["city"], p["day"], p["cutoff"]): p for p in kept}, []
    for p in kept:
        old = index.get((p["city"], (date.fromisoformat(p["day"]) - timedelta(days=7)).isoformat(), p["cutoff"]))
        if old:
            odds = [m * f / max(o, 1e-4) for m, f, o in zip(p["market"], old["final"], old["market"])]
            fake.append({**p, "final": [x / sum(odds) for x in odds]})
    line("placebo", losses(fake), "nats, should not be below zero")
    cash("placebo", fake)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "exam")
