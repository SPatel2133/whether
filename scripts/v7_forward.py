"""Experiment v7 (docs/v7-preregistration.md): predict each week from earlier weeks only, in cities the method was never tried on.

Steps: nbm, models, readings, prices (v6's downloads), early, percentiles, then rehearse (the cities used to build it), seal, score.
"""
import argparse
import json
import math
import sys
import tomllib
from bisect import bisect_left
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forecast_lab import blend, edge, fresh, nbm, sealed, v4
from forecast_lab.util import create_json, iso_utc, read_jsonl, sha256_bytes, write_json, write_jsonl
from scripts import v5_weather
from scripts import v6_new_cities as v6

ROOT = Path(__file__).resolve().parents[1]
CONFIG, REGISTRATION = ROOT / "configs" / "v7-forward.toml", ROOT / "docs" / "v7-preregistration.md"
REGISTERED_SHA256 = "2b21906c6c47a238c509e2c962761fa0df83790a18d29916ffafd5d166e63066"
METHOD = ("forecast_lab/blend.py", "forecast_lab/edge.py")    # frozen by hash: the method is the thing under test
TWC = date(2026, 8, 14)


def load():
    return tomllib.loads(CONFIG.read_text())


def group(cfg, name):
    """One group of cities in the shape v6's functions expect."""
    part = cfg["registered"]["groups"][name]
    return {"registered": {**part, "cutoffs": cfg["registered"]["cutoffs"], "hrrr_runs": cfg["registered"]["hrrr_runs"]},
            "paths": {"data_dir": f"{cfg['paths']['data_dir']}/{name}", "outcomes": f"{cfg['paths']['data_dir']}/{name}/outcomes.json"}}


# ---------------------------------------------------------------- downloads that v6 does not have

def spots(cfg):
    return [(place["lat"], place["lon"]) for place in cfg["registered"]["cities"].values()]


def download_early(cfg):
    """The 06Z runs of seven models, one file per day."""
    client, models = fresh.Client(fresh.OPEN_METEO, gap=0.1), ",".join(column for column, _ in edge.EARLY.values())

    def one(day):
        path = v6.folder(cfg, "early") / f"{day}.json"
        if not path.exists():
            write_json(path, fresh.model_run(client, spots(cfg), datetime(day.year, day.month, day.day, 6, tzinfo=timezone.utc), models, 30))
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(one, v6.days(cfg, v6.WARM_UP)))


def download_percentiles(cfg):
    """NOAA's probability table of the day's high, 07Z run, posted a little after 08Z."""
    path, text = v6.folder(cfg, "percentiles") / "all.json", fresh.NbmText()

    def one(job):
        code, day = job
        found = text.block(datetime(day.year, day.month, day.day, 7, tzinfo=timezone.utc), "nbp", cfg["registered"]["cities"][code]["station"])
        return {"city": code, "day": day.isoformat(), "posted": found and found[0].isoformat(), "text": found and found[1]}
    if not path.exists():
        jobs = [(code, day) for day in v6.days(cfg, v6.WARM_UP) for code in cfg["registered"]["cities"]]
        first = [one(job) for job in jobs[:len(cfg["registered"]["cities"])]]
        with ThreadPoolExecutor(16) as pool:
            write_json(path, first + list(pool.map(one, jobs[len(first):])))


# ---------------------------------------------------------------- rows

def _hours(place_run, column):
    if not place_run or not place_run.get(column):
        return None
    if "hours" not in place_run:
        place_run["hours"] = [fresh.utc(text) for text in place_run["time"]]
    return place_run["hours"], place_run[column]


def rows(cfg):
    """v6's rows with v7's inputs added. No price and no result is read here."""
    places, out, observed = cfg["registered"]["cities"], [], {}
    codes = list(places)
    base = v6.rows(cfg)
    blocks = {(b["city"], b["day"], b["cutoff"]): b["nbh"] for path in v6.folder(cfg, "nbm").glob("*.json") for b in json.loads(path.read_text())}
    tables = {(t["city"], t["day"]): t for t in json.loads((v6.folder(cfg, "percentiles") / "all.json").read_text())}
    station = {code: edge.parse_station((v6.folder(cfg, "readings") / f"metar-{code}.csv").read_text()) for code in codes}
    for code, place in places.items():
        reports = nbm.parse_metar((v6.folder(cfg, "readings") / f"metar-{code}.csv").read_text())
        times = [report[0] for report in reports]
        for day in v6.days(cfg, v6.WARM_UP):
            start = v6.midnight(place, day)
            whole = reports[bisect_left(times, start):bisect_left(times, start + timedelta(days=1))]
            observed[code, day] = blend.highest(whole, start, start + timedelta(days=1) - timedelta(minutes=1)) if len(whole) >= 18 else None
    stored, moments = {}, {code: [report[0] for report in station[code]] for code in codes}

    def run(folder, name, code, column):
        key = (folder, name)
        if key not in stored:
            path = v6.folder(cfg, folder) / f"{name}.json"
            stored[key] = json.loads(path.read_text()) if path.exists() else None
        found = stored[key]
        return _hours(found[codes.index(code)], column) if found else None
    for row in base:
        code, day = row["city"], row["day"]
        runs = {name: run("models", f"{day}-00", code, f"temperature_2m_{column}") for name, column in blend.GLOBAL_MODELS.items()}
        newest = [hour for hour in cfg["registered"]["hrrr_runs"]
                  if datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc) <= row["cut"] - blend.HRRR_DELAY and run("models", f"{day}-{hour:02d}", code, "temperature_2m")]
        runs["hrrr"] = run("models", f"{day}-{max(newest):02d}", code, "temperature_2m") if newest else None
        early = {name: run("early", str(day), code, f"temperature_2m_{column}") for name, (column, _) in edge.EARLY.items()}
        table, block = tables.get((code, day.isoformat())), blocks[code, day.isoformat(), row["cutoff"]]
        usable = table and table["text"] and datetime.fromisoformat(table["posted"]) <= row["cut"] - timedelta(minutes=2)
        today = slice(bisect_left(moments[code], row["end"] - timedelta(days=1)), bisect_left(moments[code], row["end"]))
        out.append(edge.enrich(row, station[code][today], (datetime.fromisoformat(block["run"]), block["text"]), {k: v for k, v in runs.items() if v},
                               {k: v for k, v in early.items() if v}, edge.median_range(table["text"]) if usable else None))
    return edge.compare(out, observed)


def with_boards(cfg, made, skipped):
    """Add each settled Weather Company board to its row: ranges, tickers and the market's odds. No result is read."""
    index, reg = {(row["city"], row["day"], row["cutoff"]): row for row in made}, cfg["registered"]
    for path in sorted(v6.folder(cfg, "boards").glob("*.json")):
        board = json.loads(path.read_text())
        day, place, ranges = date.fromisoformat(board["day"]), reg["cities"][board["city"]], v6.ladder(board["markets"])
        if ranges is None or len(ranges) != 6 or not all(place["phrase"] in m["rules_primary"] and "The Weather Company" in m["rules_primary"] for m in board["markets"]):
            skipped["board not as registered"] += len(reg["cutoffs"])
            continue
        for hour in reg["cutoffs"]:
            row = index.get((board["city"], day, hour))
            market = v6.market_odds([fresh.quote_at(board["prices"].get(ticker, []), v6.cutoff(place, day, hour)) for ticker, _, _ in ranges])
            if row is None or market is None:
                skipped["no weather inputs" if row is None else "no usable prices"] += 1
                continue
            row |= {"event": board["event"], "tickers": [ticker for ticker, _, _ in ranges], "bounds": [(low, up) for _, low, up in ranges], "market": market.tolist()}
            row["later"] = [fresh.quote_at(board["prices"].get(ticker, []), row["cut"] + timedelta(minutes=2)) for ticker, _, _ in ranges]


def training_rows(cfg):
    """Every settled day of the cities the method was built on, with the range the high fell in."""
    out = []
    for name in cfg["registered"]["train_groups"]:
        part = group(cfg, name)
        made = rows(part)
        with_boards(part, made, Counter())
        outcomes = json.loads((ROOT / part["paths"]["outcomes"]).read_text())
        official, older = {}, {}
        if name == "five":    # before the Weather Company: official highs, and v3's boards where there was one
            five = v5_weather.config.load(v5_weather.CONFIG)
            for code in part["registered"]["cities"]:
                official |= {(code, day): high for day, high in v5_weather.official_highs(five, code).items() if day < TWC}
                for hour in cfg["registered"]["cutoffs"]:
                    older |= {(code, day, hour): (bounds, winner, market) for day, bounds, winner, market, _ in v5_weather.v3_events(code, f"{hour:02d}:00")}
        for row in made:
            if "event" in row:
                won = [i for i, ticker in enumerate(row["tickers"]) if any(o["ticker"] == ticker and o["result"] == "yes" for o in outcomes[row["event"]])]
                if len(won) == 1:
                    out.append(row | {"win": won[0], "low": row["bounds"][won[0]][0], "up": row["bounds"][won[0]][1]})
            elif (row["city"], row["day"]) in official:
                high = official[row["city"], row["day"]]
                out.append(row | {"low": high, "up": high})
                if (row["city"], row["day"], row["cutoff"]) in older:
                    bounds, winner, market = older[row["city"], row["day"], row["cutoff"]]
                    out[-1] |= {"bounds": bounds, "win": winner, "market": np.maximum(market, edge.FLOOR).tolist()}
    return out


# ---------------------------------------------------------------- predictions

SHARED = {}


def _share(train, target):
    SHARED.update(train=train, target=target)


def _week(job):
    hour, start = job
    past = [row for row in SHARED["train"] if row["cutoff"] == hour and row["day"] < start - timedelta(days=1)]
    week = [row for row in SHARED["target"] if row["cutoff"] == hour and start <= row["day"] < start + timedelta(days=7)]
    if not week:
        return []
    final, model = edge.predict_week(past, week)
    return [(row, odds, ours) for row, odds, ours in zip(week, final, model)]


def forward(cfg, train, target, start, end, workers=8):
    """Every week between two days, predicted from settled days at least two days before it."""
    jobs = [(hour, start + timedelta(days=i)) for hour in cfg["registered"]["cutoffs"] for i in range(0, (end - start).days + 1, 7)]
    target = [row for row in target if "event" in row and start <= row["day"] <= end]
    with ProcessPoolExecutor(workers, initializer=_share, initargs=(train, target)) as pool:
        done = [item for part in pool.map(_week, jobs) for item in part]
    rule, out = cfg["registered"]["trades"], []
    for row, odds, ours in sorted(done, key=lambda item: (item[0]["cutoff"], item[0]["event"])):
        out.append({"event": row["event"], "city": row["city"], "day": row["day"].isoformat(), "cutoff": row["cutoff"], "tickers": row["tickers"],
                    "market": [round(float(p), 7) for p in row["market"]], "model": [round(float(p), 7) for p in ours], "final": [round(float(p), 7) for p in odds],
                    "trades": v6.decide({"model_edge_c": -1000, "mix_edge_c": rule["edge_c"]}, ours, odds, row["later"])})
    return out


def grade(cfg, predictions, outcomes):
    """(one line per prediction, the registered summary)."""
    floor, rule, graded, unsettled = edge.FLOOR, cfg["registered"]["decision"], [], 0
    for p in predictions:
        won = [row["ticker"] for row in outcomes[p["event"]] if row["result"] == "yes"]
        if len(won) != 1 or any(row["result"] not in ("yes", "no") for row in outcomes[p["event"]]):
            unsettled += 1
            continue
        winner = p["tickers"].index(won[0])
        graded.append({"event": p["event"], "city": p["city"], "day": p["day"], "cutoff": p["cutoff"], "trades": len(p["trades"]),
                       **{k: round(-math.log(max(p[k][winner], floor)), 6) for k in ("market", "model", "final")}, "profit_c": round(sum(v6.profit(p["trades"], winner)), 4)})

    def summary(part):
        by_day = defaultdict(float)
        for r in part:
            by_day[date.fromisoformat(r["day"])] += r["profit_c"]
        calendar, trades, cents = sorted(by_day), sum(r["trades"] for r in part), sum(r["profit_c"] for r in part)
        return {"predictions": len(part), "log_loss": {k: round(float(np.mean([r[k] for r in part])), 4) for k in ("market", "model", "final")},
                "final_minus_market": v6.interval(rule, [date.fromisoformat(r["day"]) for r in part], [r["final"] - r["market"] for r in part]),
                "trades": trades, "profit_total_dollars": round(cents / 100, 2), "profit_per_trade_c": round(cents / max(trades, 1), 3),
                "profit_per_day_c": v6.interval(rule, calendar, [by_day[day] for day in calendar])}
    overall = summary(graded)
    better = overall["final_minus_market"]["ci95"][1] < 0
    return graded, {"unsettled": unsettled, "overall": overall, "beats_the_market": better,
                    "makes_pretend_money": bool(better and overall["profit_per_day_c"]["ci95"][0] > 0),
                    "by_cutoff": {str(h): summary([r for r in graded if r["cutoff"] == h]) for h in sorted({r["cutoff"] for r in graded})},
                    "by_city": {c: summary([r for r in graded if r["city"] == c]) for c in sorted({r["city"] for r in graded})}}


def rehearse(cfg):
    """The cities the method was built on, forward only. Exploratory: these days were looked at many times."""
    train = training_rows(cfg)
    reg = cfg["registered"]
    outcomes = {k: v for name in reg["train_groups"] for k, v in json.loads((ROOT / group(cfg, name)["paths"]["outcomes"]).read_text()).items()}
    predictions = forward(cfg, train, train, date.fromisoformat(reg["rehearsal_start"]), date.fromisoformat(reg["window_end"]))
    graded, summary = grade(cfg, predictions, outcomes)
    write_jsonl(ROOT / cfg["paths"]["data_dir"] / "rehearsal.jsonl", predictions)
    write_jsonl(ROOT / cfg["paths"]["data_dir"] / "rehearsal_rows.jsonl", graded)
    return summary


# ---------------------------------------------------------------- seal and score

def method_sha256():
    return {name: sha256_bytes((ROOT / name).read_bytes()) for name in METHOD}


def seal(cfg, now, registered=None):
    """Freeze odds and pretend trades for the exam cities, once. Their results are not opened."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    out, reg, skipped = ROOT / cfg["paths"]["evidence_dir"], cfg["registered"], Counter()
    if (out / sealed.SEAL).exists():
        raise v4.Refusal("the predictions are already sealed")
    if method_sha256() != reg["method"]:
        raise v4.Refusal("the method is not the registered one")
    exam = group(cfg, reg["exam_group"])
    target = rows(exam)
    with_boards(exam, target, skipped)
    target = [row for row in target if [row["city"], row["day"].isoformat()] not in reg["left_out"]]
    predictions = forward(cfg, training_rows(cfg), target, date.fromisoformat(reg["window_start"]), date.fromisoformat(reg["window_end"]))
    write_jsonl(out / sealed.PREDICTIONS, predictions)
    record = {"experiment_id": cfg["experiment_id"], "sealed_utc": iso_utc(now.timestamp()), "registered_sha256": v4.registered_sha256(cfg),
              "registration_sha256": sha256_bytes(REGISTRATION.read_bytes()), "predictions_sha256": sha256_bytes((out / sealed.PREDICTIONS).read_bytes()),
              "predictions": len(predictions), "trades": sum(len(p["trades"]) for p in predictions), "skipped_in_all_downloaded_days": dict(skipped)}
    create_json(out / sealed.SEAL, record)
    return record


def score(cfg, now, registered=None, commit_of=sealed.seal_commit):
    """Open the exam cities' results once."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    out, reg = ROOT / cfg["paths"]["evidence_dir"], cfg["registered"]
    record = json.loads((out / sealed.SEAL).read_text())
    if (out / sealed.SUMMARY).exists():
        raise v4.Refusal("already scored")
    if sha256_bytes((out / sealed.PREDICTIONS).read_bytes()) != record["predictions_sha256"] or not commit_of(out):
        raise v4.Refusal("the seal is broken or not committed")
    if record["predictions"] < reg["min_predictions"]:
        raise v4.Refusal(f"only {record['predictions']} predictions")
    outcomes = json.loads((ROOT / group(cfg, reg["exam_group"])["paths"]["outcomes"]).read_text())
    graded, result = grade(cfg, list(read_jsonl(out / sealed.PREDICTIONS)), outcomes)
    result = {"experiment_id": cfg["experiment_id"], "scored_utc": iso_utc(now.timestamp()), **result}
    write_jsonl(out / "evaluation_rows.jsonl", graded)
    create_json(out / sealed.SUMMARY, result)
    return result


DOWNLOADS = {"nbm": v6.download_nbm, "models": v6.download_models, "readings": v6.download_readings, "prices": v6.download_prices,
             "early": download_early, "percentiles": download_percentiles}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=[*DOWNLOADS, "rehearse", "seal", "score"])
    parser.add_argument("--group", help="which cities to download; the exam cities if left out")
    args, cfg, now = parser.parse_args(), load(), datetime.now(timezone.utc)
    try:
        if args.step in DOWNLOADS:
            DOWNLOADS[args.step](group(cfg, args.group or cfg["registered"]["exam_group"]))
            print(args.step, "done")
        else:
            print(json.dumps(rehearse(cfg) if args.step == "rehearse" else (seal if args.step == "seal" else score)(cfg, now), indent=1))
    except v4.Refusal as refusal:
        raise SystemExit(f"Refused: {refusal}") from None


if __name__ == "__main__":
    main()
