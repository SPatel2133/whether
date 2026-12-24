"""Experiment v6 (docs/v6-preregistration.md): do the blended weather odds add anything to the market's, in 13 cities nobody here has opened?

Steps: download (forecasts, readings, prices; results are split off unread), seal, score.
"""
import argparse
import json
import math
import sys
import tomllib
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forecast_lab import blend, fresh, nbm, pooled, sealed, v4
from forecast_lab.util import create_json, iso_utc, read_jsonl, sha256_bytes, write_json, write_jsonl
from scripts import v5_weather

ROOT = Path(__file__).resolve().parents[1]
CONFIG, REGISTRATION = ROOT / "configs" / "v6-new-cities.toml", ROOT / "docs" / "v6-preregistration.md"
REGISTERED_SHA256 = "444fa7f7eed8f1995eafbf742fbef2dda9cc0117eb5c84bf54d30f3f4bdcf4fa"
OUTCOME_FIELDS = ("ticker", "result", "status", "settlement_ts")
MARKET_FIELDS = ("ticker", "event_ticker", "floor_strike", "cap_strike", "strike_type", "open_time", "close_time", "rules_primary")
WARM_UP = 27    # days before the window, so each forecast's recent misses are known on the first day


def load():
    return tomllib.loads(CONFIG.read_text())


def days(cfg, warm_up=0):
    first, last = (date.fromisoformat(cfg["registered"][key]) for key in ("window_start", "window_end"))
    first -= timedelta(days=warm_up)
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def midnight(place, day):
    """Start of the climate day: midnight, standard time, all year."""
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc) - timedelta(hours=place["standard_offset"])


def cutoff(place, day, hour):
    return datetime(day.year, day.month, day.day, hour, tzinfo=ZoneInfo(place["timezone"])).astimezone(timezone.utc)


def event_id(place, day):
    return f"{place['series']}-{day:%y%b%d}".upper()


def folder(cfg, name):
    path = ROOT / cfg["paths"]["data_dir"] / name
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------- download

def download_nbm(cfg, workers=24):
    """The newest NBH and NBS block that was public at each cutoff."""
    text, places = fresh.NbmText(), cfg["registered"]["cities"]

    def one(job):
        code, day, hour = job
        cut = cutoff(places[code], day, hour)
        return {"city": code, "day": day.isoformat(), "cutoff": hour,
                **{kind: text.newest(cut, kind, places[code]["station"]) for kind in ("nbh", "nbs")}}
    months = defaultdict(list)
    for day in days(cfg, WARM_UP):
        months[f"{day:%Y-%m}"] += [(code, day, hour) for hour in cfg["registered"]["cutoffs"] for code in places]
    for month, jobs in months.items():
        path = folder(cfg, "nbm") / f"{month}.json"
        if not path.exists():
            first = [one(job) for job in jobs[:len(places)]]
            with ThreadPoolExecutor(workers) as pool:
                write_json(path, first + list(pool.map(one, jobs[len(places):])))
            print("NBM", month, len(jobs), flush=True)


def download_models(cfg):
    client, places = fresh.Client(fresh.OPEN_METEO, gap=0.1), [(p["lat"], p["lon"]) for p in cfg["registered"]["cities"].values()]
    path = folder(cfg, "models")
    for day in days(cfg, WARM_UP):
        for hour, models, hours in ((0, fresh.GLOBAL_RUN, 36), *((h, fresh.HRRR_RUN, 24) for h in cfg["registered"]["hrrr_runs"])):
            name = path / f"{day}-{hour:02d}.json"
            if not name.exists():
                found = fresh.model_run(client, places, datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc), models, hours)
                write_json(name, found)


def download_readings(cfg):
    """Hourly reports, five-minute readings and v5's forecast of the day's high, from the IEM archive."""
    archive, span = v5_weather.Archive(), days(cfg, WARM_UP + 2)
    for code, place in cfg["registered"]["cities"].items():
        reports = v5_weather._asos(place["asos"], "metar", span[0], span[-1])
        jobs = {f"metar-{code}.csv": reports, f"five-{code}.csv": reports.replace("&report_type=3&report_type=4", "&report_type=1")}
        jobs |= {f"nbs-{code}-{a}.csv": v5_weather._mos(place["station"], "NBS", a, b) for a, b in v5_weather._quarters(span[0], span[-1])}
        for name, path in jobs.items():
            if not (folder(cfg, "readings") / name).exists():
                (folder(cfg, "readings") / name).write_bytes(archive(path))
        print("readings", code, flush=True)


def catalogue(client, series, wanted):
    """{event: {ticker: (market, archived)}} for the wanted events of one series."""
    boards = defaultdict(dict)
    for endpoint, archived in (("/historical/markets", True), ("/markets", False)):
        cursor = ""
        while True:
            _, _, body = client(f"/trade-api/v2{endpoint}?series_ticker={series}&limit=1000{'&cursor=' + cursor if cursor else ''}")
            page = json.loads(body)
            for market in page["markets"]:
                if market["event_ticker"] in wanted:
                    boards[market["event_ticker"]].setdefault(market["ticker"], (market, archived))
            cursor = page.get("cursor") or ""
            if not cursor:
                break
    return boards


def download_prices(cfg, workers=8):
    """One-minute quotes around the cutoffs. Results go to a separate file and are never printed."""
    client, reg, path = fresh.Client(fresh.KALSHI, gap=0.2), cfg["registered"], folder(cfg, "boards")
    outcomes, jobs = {}, []
    for code, place in reg["cities"].items():
        wanted = {event_id(place, day): day for day in days(cfg)}
        boards = catalogue(client, place["series"], wanted)
        print("listed", code, len(boards), "of", len(wanted), flush=True)
        for event, board in boards.items():
            outcomes[event] = [{field: market.get(field) for field in OUTCOME_FIELDS} for market, _ in board.values()]
            jobs.append((code, wanted[event], event, board))
    write_json(ROOT / cfg["paths"]["outcomes"], outcomes)

    def one(job):
        code, day, event, board = job
        name = path / f"{event}.json"
        if name.exists():
            return
        cuts = [cutoff(reg["cities"][code], day, hour) for hour in reg["cutoffs"]]
        start, end = int((cuts[0] - timedelta(hours=3)).timestamp()), int((cuts[-1] + timedelta(minutes=10)).timestamp())
        archived = all(flag for _, flag in board.values())
        prices = fresh.minutes(client, sorted(board), start, end, archived)
        write_json(name, {"city": code, "day": day.isoformat(), "event": event, "prices": prices,
                          "markets": [{field: board[ticker][0].get(field) for field in MARKET_FIELDS} for ticker in sorted(board)]})
    with ThreadPoolExecutor(workers) as pool:
        for done, _ in enumerate(pool.map(one, jobs), 1):
            if done % 200 == 0:
                print("prices", done, "of", len(jobs), flush=True)


# ---------------------------------------------------------------- inputs

def readings(cfg, code):
    """(hourly reports, five-minute readings, v5 station) of one city."""
    path = folder(cfg, "readings")
    reports = nbm.parse_metar((path / f"metar-{code}.csv").read_text())
    five = nbm.parse_metar((path / f"five-{code}.csv").read_text())
    runs = {}
    for name in sorted(path.glob(f"nbs-{code}-*.csv")):
        for issued, steps in nbm.parse_nbs(name.read_text()).items():
            runs.setdefault(issued, {}).update(steps)
    return reports, five, nbm.Station(runs, reports)


def rows(cfg):
    """Every city-day the model can speak about, with each forecast's own recent misses filled in."""
    places, out, observed = cfg["registered"]["cities"], [], {}
    known = {code: readings(cfg, code) for code in places}
    at = {code: [[item[0] for item in items] for items in known[code][:2]] for code in places}
    runs = {name.stem: json.loads(name.read_text()) for name in folder(cfg, "models").glob("*.json")}
    for hourly in runs.values():
        for place in hourly or []:
            place["at"] = [fresh.utc(text) for text in place["time"]]
    for code, place in places.items():
        for day in days(cfg, WARM_UP):
            start = midnight(place, day)
            whole = known[code][0][bisect_left(at[code][0], start):bisect_left(at[code][0], start + timedelta(days=1))]
            if len(whole) >= 18:
                observed[code, day] = blend.highest(whole, start, start + timedelta(days=1) - timedelta(minutes=1))
    for path in sorted(folder(cfg, "nbm").glob("*.json")):
        for block in json.loads(path.read_text()):
            code, day, hour = block["city"], date.fromisoformat(block["day"]), block["cutoff"]
            if block["nbh"] is None or block["nbs"] is None:
                continue
            place, (reports, five, station) = places[code], known[code]
            cut, texts = cutoff(place, day, hour), [(datetime.fromisoformat(block[k]["run"]), block[k]["text"]) for k in ("nbh", "nbs")]
            older, _ = nbm.day_inputs(station, day, cut, place["timezone"], 3.0, 10)
            start = midnight(place, day)
            near = [items[bisect_left(times, start):bisect_right(times, start + timedelta(days=1))] for items, times in ((reports, at[code][0]), (five, at[code][1]))]
            row = blend.day_inputs(cut, start, *texts, *near, (older["high"], older["spread"]) if older else None)
            if row is None:
                continue
            row |= {"city": code, "day": day, "cutoff": hour, "hrrr": None}
            i, world = list(places).index(code), runs.get(f"{day}-00")
            for name, column in blend.GLOBAL_MODELS.items():
                row[name] = blend.warmest_ahead(world[i]["at"], world[i].get(f"temperature_2m_{column}"), row["asof"], row["end"]) if world else None
            for run in sorted(cfg["registered"]["hrrr_runs"], reverse=True):
                fine = runs.get(f"{day}-{run:02d}")
                if fine and datetime(day.year, day.month, day.day, run, tzinfo=timezone.utc) <= cut - blend.HRRR_DELAY:
                    row["hrrr"] = blend.warmest_ahead(fine[i]["at"], fine[i]["temperature_2m"], row["asof"], row["end"])
                    break
            out.append(row)
    return blend.self_correct(out, observed)


def ladder(markets):
    """[(ticker, low, high)] in order, whole degrees with None for an open end; None unless the six ranges fit together."""
    ranges = []
    for market in markets:
        low, high = market.get("floor_strike"), market.get("cap_strike")
        if market["strike_type"] == "between":
            ranges.append((market["ticker"], int(low), int(high)))
        elif market["strike_type"] == "less":
            ranges.append((market["ticker"], None, int(high) - 1))
        elif market["strike_type"] == "greater":
            ranges.append((market["ticker"], int(low) + 1, None))
    ranges.sort(key=lambda item: -math.inf if item[1] is None else item[1])
    joined = all(a[2] is not None and b[1] == a[2] + 1 for a, b in zip(ranges, ranges[1:]))
    whole = len(ranges) == len(markets) >= 3 and ranges[0][1] is None and ranges[-1][2] is None
    return ranges if whole and joined else None


def market_odds(quotes):
    """Midpoints scaled to add up to one, or None if a quote is missing, crossed or empty."""
    if any(q is None or not 0 <= q[0] < q[1] <= 100 or q == (0, 100) for q in quotes):
        return None
    middle = np.array([(bid + ask) / 2 for bid, ask in quotes])
    return middle / middle.sum()


# ---------------------------------------------------------------- pretend trades

def fee(price_c, contracts=100):
    """Kalshi's taker fee per contract in cents, on an order of 100 contracts (docs/fees.md)."""
    return math.ceil(round(7 * contracts * (price_c / 100) * (1 - price_c / 100), 6)) / contracts


def decide(rule, model, mix, quotes):
    """[(range index, side, price)] where both sets of odds see an edge after the fee."""
    trades = []
    for i, quote in enumerate(quotes):
        if quote is None:
            continue
        bid, ask = quote
        for side, price, chance in (("yes", ask, lambda p: 100 * p), ("no", 100 - bid, lambda p: 100 - 100 * p)):
            if 1 <= price <= 99 and all(chance(odds[i]) - price - fee(price) >= rule[key] for odds, key in ((model, "model_edge_c"), (mix, "mix_edge_c"))):
                trades.append((i, side, round(price, 4)))
    return trades


def profit(trades, winner):
    """Cents per one contract of each trade, after fees."""
    return [(100 if (i == winner) == (side == "yes") else 0) - price - fee(price) for i, side, price in trades]


# ---------------------------------------------------------------- seal and score

def frozen(cfg):
    data = (ROOT / cfg["paths"]["evidence_dir"] / "model.json").read_bytes()
    if sha256_bytes(data) != cfg["registered"]["model"]["sha256"]:
        raise v4.Refusal("the saved model is not the registered one")
    return {int(hour): blend.BlendModel.from_state(state) for hour, state in json.loads(data).items()}


def seal(cfg, now, registered=None):
    """Freeze odds and pretend trades for every board, once. The file with the results is not opened."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    out, reg = ROOT / cfg["paths"]["evidence_dir"], cfg["registered"]
    if (out / sealed.SEAL).exists():
        raise v4.Refusal("the predictions are already sealed")
    models, inputs = frozen(cfg), {(row["city"], row["day"], row["cutoff"]): row for row in rows(cfg)}
    predictions, skipped, boards = [], Counter(), sorted(folder(cfg, "boards").glob("*.json"))
    for path in boards:
        board = json.loads(path.read_text())
        place, day, ranges = reg["cities"][board["city"]], date.fromisoformat(board["day"]), ladder(board["markets"])
        if ranges is None or not all(place["phrase"] in m["rules_primary"] and "The Weather Company" in m["rules_primary"] for m in board["markets"]):
            skipped["board not as registered"] += len(reg["cutoffs"])
            continue
        for hour in reg["cutoffs"]:
            cut, row = cutoff(place, day, hour), inputs.get((board["city"], day, hour))
            quotes = [fresh.quote_at(board["prices"].get(ticker, []), cut) for ticker, _, _ in ranges]
            market = market_odds(quotes)
            if row is None or market is None:
                skipped["no weather inputs" if row is None else "no usable prices"] += 1
                continue
            model = np.array(models[hour].bucket_probabilities(row, [(low, high) for _, low, high in ranges]))
            mix = blend.mixed(market, model, reg["model"]["weights"][f"h{hour:02d}"], reg["prob_floor"])
            later = [fresh.quote_at(board["prices"].get(ticker, []), cut + timedelta(minutes=reg["trades"]["delay_min"])) for ticker, _, _ in ranges]
            predictions.append({"event": board["event"], "city": board["city"], "day": board["day"], "cutoff": hour, "tickers": [t for t, _, _ in ranges],
                                "market": [round(float(p), 7) for p in market], "model": [round(float(p), 7) for p in model],
                                "mix": [round(float(p), 7) for p in mix], "trades": decide(reg["trades"], model, mix, later)})
    write_jsonl(out / sealed.PREDICTIONS, predictions)
    record = {"experiment_id": cfg["experiment_id"], "sealed_utc": iso_utc(now.timestamp()), "registered_sha256": v4.registered_sha256(cfg),
              "registration_sha256": sha256_bytes(REGISTRATION.read_bytes()), "predictions_sha256": sha256_bytes((out / sealed.PREDICTIONS).read_bytes()),
              "boards": len(boards), "predictions": len(predictions), "trades": sum(len(p["trades"]) for p in predictions), "skipped": dict(skipped)}
    create_json(out / sealed.SEAL, record)
    return record


def interval(rule, when, values, block_days=None):
    result = pooled.pooled_h1_result(when, np.asarray(values, float), block_days or rule["block_days"], [], rule["bootstrap_reps"], rule["seed"])
    return {"mean": round(result["mean_delta"], 5), "ci95": [round(x, 5) for x in result["ci95_block"]]}


def score(cfg, now, registered=None, commit_of=sealed.seal_commit):
    """Open the results once, and answer both registered questions."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    out, reg = ROOT / cfg["paths"]["evidence_dir"], cfg["registered"]
    record, floor, rule = json.loads((out / sealed.SEAL).read_text()), reg["prob_floor"], reg["decision"]
    if (out / sealed.SUMMARY).exists():
        raise v4.Refusal("already scored")
    if sha256_bytes((out / sealed.PREDICTIONS).read_bytes()) != record["predictions_sha256"] or not commit_of(out):
        raise v4.Refusal("the seal is broken or not committed")
    outcomes, scored, unsettled = json.loads((ROOT / cfg["paths"]["outcomes"]).read_text()), [], 0
    for p in read_jsonl(out / sealed.PREDICTIONS):
        won = [row["ticker"] for row in outcomes[p["event"]] if row["result"] == "yes"]
        if len(won) != 1 or any(row["result"] not in ("yes", "no") for row in outcomes[p["event"]]):
            unsettled += 1
            continue
        winner = p["tickers"].index(won[0])
        loss = {name: -math.log(max(p[name][winner], floor)) for name in ("market", "model", "mix")}
        scored.append({"event": p["event"], "city": p["city"], "day": p["day"], "cutoff": p["cutoff"], **{k: round(v, 6) for k, v in loss.items()},
                       "trades": len(p["trades"]), "profit_c": round(sum(profit(p["trades"], winner)), 4)})
    if len(scored) < reg["min_predictions"]:
        raise v4.Refusal(f"only {len(scored)} predictions can be scored")

    def summary(part):
        when = [date.fromisoformat(r["day"]) for r in part]
        by_day = defaultdict(float)
        for r in part:
            by_day[r["day"]] += r["profit_c"]
        calendar = [d for d in days(cfg) if any(r["day"] == d.isoformat() for r in part)]
        gain = interval(rule, when, [r["mix"] - r["market"] for r in part])
        money = interval(rule, calendar, [by_day[d.isoformat()] for d in calendar])
        trades = sum(r["trades"] for r in part)
        return {"predictions": len(part), "log_loss": {k: round(float(np.mean([r[k] for r in part])), 4) for k in ("market", "model", "mix")},
                "mix_minus_market": gain, "trades": trades, "profit_total_dollars": round(sum(r["profit_c"] for r in part) / 100, 2),
                "profit_per_trade_c": round(sum(r["profit_c"] for r in part) / max(trades, 1), 3), "profit_per_day_c": money}
    overall = summary(scored)
    better = overall["mix_minus_market"]["ci95"][1] < 0
    result = {"experiment_id": cfg["experiment_id"], "scored_utc": iso_utc(now.timestamp()), "unsettled": unsettled, "overall": overall,
              "adds_information": better, "makes_pretend_money": bool(better and overall["profit_per_day_c"]["ci95"][0] > 0),
              "by_cutoff": {str(h): summary([r for r in scored if r["cutoff"] == h]) for h in reg["cutoffs"] if any(r["cutoff"] == h for r in scored)},
              "by_city": {code: summary([r for r in scored if r["city"] == code]) for code in reg["cities"] if any(r["city"] == code for r in scored)}}
    write_jsonl(out / "evaluation_rows.jsonl", scored)
    create_json(out / sealed.SUMMARY, result)
    return result


STEPS = {"nbm": download_nbm, "models": download_models, "readings": download_readings, "prices": download_prices}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=[*STEPS, "seal", "score"])
    step, cfg, now = parser.parse_args().step, load(), datetime.now(timezone.utc)
    try:
        print(json.dumps((seal if step == "seal" else score)(cfg, now), indent=1) if step in ("seal", "score") else STEPS[step](cfg) or "done")
    except v4.Refusal as refusal:
        raise SystemExit(f"Refused: {refusal}") from None


if __name__ == "__main__":
    main()
