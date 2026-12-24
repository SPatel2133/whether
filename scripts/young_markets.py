"""Are young markets beatable? Rules in docs/young-markets-check.md. Steps: download (results split off unread), seal, score."""
import json
import math
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forecast_lab import config, fresh, nbm
from forecast_lab.util import create_json, read_jsonl, sha256_bytes, write_json, write_jsonl
from scripts import v5_weather as v5
from scripts import v6_new_cities as v6

ROOT = Path(__file__).resolve().parents[1]
DATA, OUT = ROOT / "data" / "young", ROOT / "evidence" / "young-markets"
LAUNCH = {"atl": "2026-02-04", "bos": "2026-02-05", "dal": "2026-02-11", "dc": "2026-01-14", "hou": "2026-02-11", "lv": "2026-01-14", "min": "2026-02-04", "nola": "2026-01-14",
          "okc": "2026-02-11", "phx": "2026-02-04", "satx": "2026-02-11", "sea": "2026-01-14", "sfo": "2026-01-14"}
AGES, HOURS, TRAINED_UNTIL = {"young": (0, 28), "grown up": (56, 84)}, (8, 11), date(2026, 1, 10)


def days(code):
    first = date.fromisoformat(LAUNCH[code])
    return {first + timedelta(days=i): age for age, (a, b) in AGES.items() for i in range(a, b)}


def download():
    """Readings and forecasts from the IEM archive, prices and real trades around each decision from Kalshi."""
    places, boards = v6.load()["registered"]["cities"], DATA / "boards"
    boards.mkdir(parents=True, exist_ok=True)
    client, outcomes, jobs = fresh.Client(fresh.KALSHI, gap=0.2), {}, []
    for code in LAUNCH:
        wanted = {v6.event_id(places[code], day): day for day in days(code)}
        for event, board in v6.catalogue(client, places[code]["series"], wanted).items():
            outcomes[event] = [{field: market.get(field) for field in v6.OUTCOME_FIELDS} for market, _ in board.values()]
            jobs.append((code, wanted[event], event, board))
    write_json(DATA / "outcomes.json", outcomes)
    print("boards listed", len(jobs), flush=True)

    def one(job):
        code, day, event, board = job
        if (boards / f"{event}.json").exists():
            return
        cuts = [v6.cutoff(places[code], day, hour) for hour in HOURS]
        prices = fresh.minutes(client, sorted(board), int(cuts[0].timestamp()) - 10800, int(cuts[-1].timestamp()) + 3900, True, fresh.traded)
        write_json(boards / f"{event}.json", {"city": code, "day": day.isoformat(), "event": event, "prices": prices,
                                              "markets": [{f: board[t][0].get(f) for f in v6.MARKET_FIELDS} for t in sorted(board)]})
    with ThreadPoolExecutor(6) as pool:
        for done, _ in enumerate(pool.map(one, jobs), 1):
            if done % 200 == 0:
                print("prices", done, flush=True)
    archive = v5.Archive()
    for code in LAUNCH:
        span, place = sorted(days(code)), places[code]
        first, last = span[0] - timedelta(days=2), span[-1]
        files = {f"metar-{code}.csv": v5._asos(place["asos"], "metar", first, last)}
        files |= {f"nbs-{code}-{a}.csv": v5._mos(place["station"], "NBS", a, b) for a, b in v5._quarters(first, last)}
        for name, path in files.items():
            if not (DATA / name).exists():
                (DATA / name).write_bytes(archive(path))
        print("readings", code, flush=True)


def station(code):
    runs = {}
    for path in sorted(DATA.glob(f"nbs-{code}-*.csv")):
        for issued, steps in nbm.parse_nbs(path.read_text()).items():
            runs.setdefault(issued, {}).update(steps)
    return nbm.Station(runs, nbm.parse_metar((DATA / f"metar-{code}.csv").read_text()))


def seal():
    """Odds and trades for every board. The file with the results is not opened."""
    places, cfg, skipped, out = v6.load()["registered"]["cities"], config.load(v5.CONFIG), Counter(), []
    models = {hour: nbm.HighModel(cfg["registered"]["cities"]).fit(*v5.training(cfg, f"{hour:02d}:00", TRAINED_UNTIL)) for hour in HOURS}
    stations = {code: station(code) for code in LAUNCH}
    for path in sorted((DATA / "boards").glob("*.json")):
        board = json.loads(path.read_text())
        code, day, ranges = board["city"], date.fromisoformat(board["day"]), v6.ladder(board["markets"])
        for hour in HOURS:
            cut = v6.cutoff(places[code], day, hour)
            inputs, _ = nbm.day_inputs(stations[code], day, cut, places[code]["timezone"], 3.0, 10)
            quotes = [fresh.quote_at(board["prices"].get(t, []), cut) for t, _, _ in ranges] if ranges and board["prices"] else []
            market = v6.market_odds(quotes) if quotes else None
            if inputs is None or market is None:
                skipped["no forecast" if inputs is None else "no usable prices"] += 1
                continue
            model = np.maximum(models[hour].bucket_probabilities({"city": code, "day": day, **inputs}, [(a, b) for _, a, b in ranges]), 1e-4)
            mix = np.sqrt(np.maximum(market, 1e-4) * model)
            mix, trades, start = mix / mix.sum(), [], cut + timedelta(minutes=2)
            for i, (ticker, _, _) in enumerate(ranges):
                quote = fresh.quote_at(board["prices"][ticker], start)
                for side, price, chance in ((("yes", quote[1], mix[i]), ("no", 100 - quote[0], 1 - mix[i])) if quote else ()):
                    if 1 <= price <= 99 and 100 * chance - price - fee(price) >= 1:
                        real = any(row[5] and float(row[5]) > 0 and row[3] is not None and start.timestamp() < row[0] <= start.timestamp() + 3600
                                   and (100 * float(row[3]) if side == "yes" else 100 - 100 * float(row[4])) <= price + 1e-6 for row in board["prices"][ticker])
                        trades.append([i, side, round(price, 4), real])
            out.append({"event": board["event"], "city": code, "day": board["day"], "age": days(code)[day], "week": (day - date.fromisoformat(LAUNCH[code])).days // 7, "cutoff": hour,
                        "tickers": [t for t, _, _ in ranges], "gap_c": round(float(np.mean([b - a for a, b in quotes])), 2), "market": [round(float(p), 6) for p in market],
                        "model": [round(float(p / model.sum()), 6) for p in model], "mix": [round(float(p), 6) for p in mix], "trades": trades})
    write_jsonl(OUT / "predictions.jsonl", out)
    create_json(OUT / "seal.json", {"predictions_sha256": sha256_bytes((OUT / "predictions.jsonl").read_bytes()), "boards": len(out), "trades": sum(len(p["trades"]) for p in out),
                                    "skipped": dict(skipped), "rules_sha256": sha256_bytes((ROOT / "docs" / "young-markets-check.md").read_bytes())})
    print(json.loads((OUT / "seal.json").read_text()), dict(Counter(p["age"] for p in out)))


def fee(price_c):
    """Taker fee of a one-contract order, rounded up to the cent (docs/fees.md)."""
    return math.ceil(round(7 * price_c / 100 * (1 - price_c / 100), 6))


def score():
    seal_record, outcomes = json.loads((OUT / "seal.json").read_text()), json.loads((DATA / "outcomes.json").read_text())
    if (OUT / "summary.json").exists() or sha256_bytes((OUT / "predictions.jsonl").read_bytes()) != seal_record["predictions_sha256"]:
        raise SystemExit("already scored, or the seal is broken")
    trades, losses = defaultdict(list), defaultdict(list)
    for p in read_jsonl(OUT / "predictions.jsonl"):
        won = [row["ticker"] for row in outcomes[p["event"]] if row["result"] == "yes"]
        if len(won) != 1:
            continue
        w, block = p["tickers"].index(won[0]), (p["city"], p["week"])
        for name in ("model", "mix"):
            losses[p["age"], name].append((block, math.log(max(p["market"][w], 1e-4)) - math.log(max(p[name][w], 1e-4))))
        for i, side, price, real in p["trades"]:
            cents = (100 if (i == w) == (side == "yes") else 0) - price - fee(price)
            trades[p["age"]].append((block, cents))
            if real:
                trades[p["age"] + ", price seen in a real trade"].append((block, cents))

    def interval(items):
        blocks = defaultdict(lambda: [0.0, 0])
        for block, value in items:
            blocks[block][0] += value
            blocks[block][1] += 1
        sums, rng = np.array(list(blocks.values())), np.random.default_rng(20260813)
        chosen = sums[rng.integers(0, len(sums), (10000, len(sums)))].sum(axis=1)
        return {"n": len(items), "mean": round(sums[:, 0].sum() / sums[:, 1].sum(), 4), "ci95": [round(float(x), 4) for x in np.quantile(chosen[:, 0] / chosen[:, 1], [0.025, 0.975])]}
    result = {"cents_per_trade": {k: interval(v) for k, v in trades.items()}, "log_loss_minus_market": {f"{age}, {name}": interval(v) for (age, name), v in losses.items()}}
    result["young_markets_beatable"] = result["cents_per_trade"]["young"]["ci95"][0] > 0
    create_json(OUT / "summary.json", result)
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    {"download": download, "seal": seal, "score": score}[sys.argv[1]]()
