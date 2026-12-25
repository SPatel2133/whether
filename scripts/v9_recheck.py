"""Exploratory checks of v9 after it was scored (evidence/v9-google/REPORT.md). None of them changes a registered answer.

A recount that shares no scoring code, later and worse prices, months, the opposite side, the largest cities and days left out, and the money question for a
method that has only learned from earlier days."""
import json
import math
import pickle
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forecast_lab import fresh, wnext
from forecast_lab.util import read_jsonl, write_json
from scripts import v6_new_cities as v6
from scripts import v7_forward as v7
from scripts import v9_google as v9


def cost(price):
    """One contract, taker fee rounded up to a whole cent: harsher than the registered fee, which is spread over 100 contracts."""
    return price + math.ceil(round(7 * price / 100 * (1 - price / 100), 6))


def spread(values, days):
    first = min(days)
    weeks = np.array([(day - first).days // 7 for day in days])
    sums = np.array([[np.sum(np.asarray(values)[weeks == w]), np.sum(weeks == w)] for w in range(weeks.max() + 1)])
    drawn = sums[np.random.default_rng(1).integers(0, len(sums), (4000, len(sums)))].sum(axis=1)
    return [round(float(np.mean(values)), 2), *(round(float(x), 2) for x in np.quantile(drawn[:, 0] / drawn[:, 1], [0.025, 0.975]))]


def main():
    cfg = v9.load()
    part = v9.exam(cfg)
    lines = list(read_jsonl(v9.ROOT / cfg["paths"]["evidence_dir"] / "predictions.jsonl"))
    won = {event: [i["ticker"] for i in board if i["result"] == "yes"] for event, board in json.loads((v9.ROOT / part["paths"]["outcomes"]).read_text()).items()}
    boards = {path.stem: json.loads(path.read_text())["prices"] for path in v6.folder(part, "boards").glob("*.json")}

    def trades(odds, minutes=2, worse=0.0, flip=False, keep=lambda p: True, least=1.0):
        """[(day, city, cents)] at the price listed `minutes` after the cutoff."""
        out = []
        for p in filter(keep, lines):
            day, winner = date.fromisoformat(p["day"]), won[p["event"]][0]
            moment = v6.cutoff(part["registered"]["cities"][p["city"]], day, p["cutoff"]) + timedelta(minutes=minutes)
            for i, ticker in enumerate(p["tickers"]):
                quote = fresh.quote_at(boards[p["event"]].get(ticker, []), moment)
                for side in ((0, 1) if quote else ()):
                    price, chance = ((quote[1], odds(p)[i]) if side == 0 else (100 - quote[0], 1 - odds(p)[i]))
                    if 1 <= price <= 99 and 100 * chance - cost(price) >= least:
                        paid, hit = (price + worse, ticker == winner) if side == 0 else (price + worse, ticker != winner)
                        if flip:
                            paid, hit = (100 - quote[0] if side == 0 else quote[1]) + worse, not hit
                        if paid <= 99:
                            out.append((day, p["city"], (100 if hit else 0) - cost(paid)))
        return out

    def told(items):
        return {"trades": len(items), "cents_each": spread([c for _, _, c in items], [d for d, _, _ in items]), "dollars": round(sum(c for _, _, c in items) / 100, 2)}
    google, plain = (lambda p: p["final_google"]), (lambda p: p["final_now"])
    out = {"recount_log_loss": {key: round(float(np.mean([-math.log(max(p[key][p["tickers"].index(won[p["event"]][0])], 1e-4)) for p in lines])), 4)
                                for key in ("market", "model_now", "model_google", "final_now", "final_google")}}
    out["one-contract fee"] = {"google": told(trades(google)), "now": told(trades(plain))}
    out["5 minutes late"], out["10 minutes late"] = told(trades(google, 5)), told(trades(google, 10))
    out["1 cent worse"], out["2 cents worse"] = told(trades(google, worse=1)), told(trades(google, worse=2))
    out["opposite side of every trade"] = told(trades(google, flip=True))
    out["price gap 2c or less"] = told(trades(google, keep=lambda p: p["gap_c"] <= 2))
    out["by month"] = {m: {"google": told(trades(google, keep=lambda p, m=m: p["day"][:7] == m)), "market_error": round(float(np.mean(
        [-math.log(max(p["market"][p["tickers"].index(won[p["event"]][0])], 1e-4)) for p in lines if p["day"][:7] == m])), 3)} for m in ("2026-05", "2026-06", "2026-07", "2026-08")}
    every, by_city, by_day = trades(google), Counter(), Counter()
    for day, city, cents in every:
        by_city[city] += cents
        by_day[day] += cents
    best = by_city.most_common(1)[0][0]
    out["without the best city"] = {"city": best, **told([t for t in every if t[1] != best])}
    top = {day for day, _ in by_day.most_common(5)}
    out["without the five best days"] = told([t for t in every if t[0] not in top])
    out["days that ended up"] = round(sum(c > 0 for c in by_day.values()) / len(by_day), 3)
    # the money question for a method that knew only earlier days: five cities, and no Weather Company market yet
    target, known = v7.rows(part), pickle.loads(v9.data(cfg, "train.pkl").read_bytes())
    wnext.add_google(target, v9.google_runs(v9.data(cfg, "google.json")), v9.observed_highs(part))
    v9.with_boards(part, target, Counter())
    start, end = (date.fromisoformat(part["registered"][key]) for key in ("window_start", "window_end"))
    _, earlier = v9.predict(known, target, start, end, True)
    for name in ("now", "google"):
        def odds(p, name=name):
            return earlier[p["event"], p["cutoff"]][name][0]
        pairs = defaultdict(list)
        for p in lines:
            w = p["tickers"].index(won[p["event"]][0])
            pairs["d"].append(date.fromisoformat(p["day"]))
            pairs["x"].append(1000 * (math.log(max(p["market"][w], 1e-4)) - math.log(max(odds(p)[w], 1e-4))))
        out[f"earlier days only, {name}"] = {"combined_minus_market_x1000": spread(pairs["x"], pairs["d"]), **told(trades(odds))}
    write_json(v9.ROOT / cfg["paths"]["evidence_dir"] / "recheck.json", out)
    print(json.dumps(out, indent=0))


if __name__ == "__main__":
    main()
