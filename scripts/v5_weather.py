"""Experiment v5: is the NBM-based weather model better than v3's? (docs/v5-preregistration.md)

    python scripts/v5_weather.py download-old    # forecasts, reports and official highs up to 2026-08-13
    python scripts/v5_weather.py explore         # what the registration is based on: both models on v3's test events
    python scripts/v5_weather.py fit             # freeze the new model on every day up to 2026-08-13
    python scripts/v5_weather.py download-new    # forecasts and reports for the test days, for both models
    python scripts/v5_weather.py seal            # freeze both models' odds, then commit them
    python scripts/v5_weather.py score           # once, and only from a committed seal
"""
import argparse
import copy
import http.client
import json
import math
import re
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta, timezone
from functools import partial
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forecast_lab import collect, config, nbm, pooled, replay, sealed, v4, weather
from forecast_lab import evaluation as E
from forecast_lab import models as M
from forecast_lab.util import create_json, iso_utc, read_jsonl, sha256_bytes, write_json, write_jsonl
from scripts import v4_power

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs" / "v5-weather.toml"
REGISTRATION = ROOT / "docs" / "v5-preregistration.md"
REGISTERED_SHA256 = "8c4fe53fbaeb5bd3513d4b2d79998380c174299a846ff8d3220ca0b75b57b019"
HOST = "mesonet.agron.iastate.edu"
EXPLORE_TRAIN_END = date(2025, 6, 23)     # the day before the first v3 test event
CHECK_FROM = date(2026, 7, 15)            # v3 days on which the old model is reproduced


def cutoffs(cfg):
    return [cfg["registered"]["primary_cutoff"], *cfg["registered"]["secondary_cutoffs"]]


def span(cfg, start, end):
    first, last = (date.fromisoformat(cfg["registered"][key]) for key in (start, end))
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


# ---------------------------------------------------------------- download

class Archive:
    """The IEM archive over one connection that stays open: it refuses more than a few new connections in a row."""

    def __init__(self, waits=(0, 5, 10, 20, 30, 45, 60)):
        self.connection, self.waits = None, waits

    def __call__(self, path):
        problem = None
        for wait in self.waits:
            time.sleep(wait)
            try:
                if self.connection is None:
                    self.connection = http.client.HTTPSConnection(HOST, timeout=60)
                self.connection.request("GET", path, headers={"User-Agent": "forecast-lab/0.1 (research)"})
                response = self.connection.getresponse()
                body = response.read()
            except (OSError, http.client.HTTPException) as error:
                problem = type(error).__name__
                self.connection.close()
                self.connection = None
                continue
            if response.status == 200:
                time.sleep(0.4)
                return body
            problem = f"HTTP {response.status}"
            if response.status not in (429, 500, 502, 503, 504):
                break
        raise SystemExit(f"{problem} for {path[:90]}. Run this again to resume.")


def _mos(station, model, first, last):
    return f"/cgi-bin/request/mos.py?station={station}&model={model}&sts={first}T00:00Z&ets={last}T23:00Z&format=csv"


def _asos(station, data, first, last):
    end = last + timedelta(days=1)
    return (f"/cgi-bin/request/asos.py?station={station}&data={data}&year1={first.year}&month1={first.month}&day1={first.day}"
            f"&year2={end.year}&month2={end.month}&day2={end.day}&tz=Etc/UTC&format=onlycomma&latlon=no&missing=M&trace=T"
            f"&direct=no&report_type=3&report_type=4")


def _quarters(first, last):
    while first <= last:
        month = first.month + 3
        following = date(first.year + (month - 1) // 12, (month - 1) % 12 + 1, 1)
        yield first, min(following - timedelta(days=1), last)
        first = following


def requests(cfg, which):
    """[(file name, path)]. Old days carry official highs for training; new days carry none."""
    jobs = []
    for code, place in cfg["registered"]["cities"].items():
        if which == "old":
            days = span(cfg, "train_start", "train_end")
            for year in range(days[0].year, days[-1].year + 1):
                first, last = max(days[0], date(year, 1, 1)), min(days[-1], date(year, 12, 31))
                jobs += [(f"cli-{code}-{year}.json", f"/json/cli.py?station={place['mos']}&year={year}"),
                         (f"metar-{code}-{year}.csv", _asos(place["asos"], "metar", first, last))]
            check = CHECK_FROM - timedelta(days=2)
        else:
            days = span(cfg, "window_start", "window_end")
            days = [days[0] - timedelta(days=2), *days]
            check = days[0]
            jobs.append((f"metar-{code}-{days[0]}.csv", _asos(place["asos"], "metar", days[0], days[-1])))
        jobs += [(f"nbs-{code}-{a}.csv", _mos(place["mos"], "NBS", a, b)) for a, b in _quarters(days[0], days[-1])]
        jobs += [(f"gfs-{code}-{a}.csv", _mos(place["mos"], "GFS", a, b)) for a, b in _quarters(check, days[-1])]
        jobs.append((f"tmpf-{code}-{check}.csv", _asos(place["asos"], "tmpf", check, days[-1])))
    return jobs


def download(cfg, which, archive=None, say=print):
    folder, archive, new = Path(cfg["paths"]["data_dir"]) / which, archive or Archive(), 0
    folder.mkdir(parents=True, exist_ok=True)
    jobs = requests(cfg, which)
    for name, path in jobs:
        if (folder / name).exists():
            continue
        body = archive(path)
        if name.startswith("cli-"):    # the service sends whole years; later days are dropped before anything is stored
            results = [row for row in json.loads(body)["results"] if row["valid"] <= cfg["registered"]["train_end"]]
            body = json.dumps({"results": results}).encode()
        draft = folder / f"{name}.part"
        draft.write_bytes(body)
        draft.rename(folder / name)
        new += 1
        if new % 10 == 0:
            say(f"{new} files downloaded")
    say(f"{which} days: {len(jobs)} files, {new} new")


# ---------------------------------------------------------------- both models

def _texts(cfg, folders, pattern):
    return [path.read_text() for folder in folders for path in sorted((Path(cfg["paths"]["data_dir"]) / folder).glob(pattern))]


def load_station(cfg, code, *folders):
    runs, reports = {}, set()
    for text in _texts(cfg, folders, f"nbs-{code}-*.csv"):
        for issued, steps in nbm.parse_nbs(text).items():
            runs.setdefault(issued, {}).update(steps)
    for text in _texts(cfg, folders, f"metar-{code}-*.csv"):
        reports.update(nbm.parse_metar(text))
    return nbm.Station(runs, sorted(reports, key=lambda report: (report[0], report[1])))


def official_highs(cfg, code):
    rows = [row for text in _texts(cfg, ("old",), f"cli-{code}-*.json") for row in json.loads(text)["results"]]
    return {date.fromisoformat(row["valid"]): int(row["high"]) for row in rows if isinstance(row["high"], int)}


def new_row(cfg, station, code, cutoff, day):
    """(the new model's inputs for one city-day, None), or (None, why not)."""
    reg = cfg["registered"]
    place, new = reg["cities"][code], reg["new_model"]
    inputs, why = nbm.day_inputs(station, day, replay.cutoff_utc(day, cutoff, place["timezone"]), place["timezone"],
                                 new["lag_h"], new["obs_latency_min"])
    return ({"city": code, "day": day, **inputs}, None) if inputs else (None, why)


def training(cfg, cutoff, last):
    rows, highs = [], []
    for code in cfg["registered"]["cities"]:
        station, official = load_station(cfg, code, "old"), official_highs(cfg, code)
        for day in span(cfg, "train_start", "train_end"):
            row = new_row(cfg, station, code, cutoff, day)[0] if day <= last and day in official else None
            if row:
                rows.append(row)
                highs.append(official[day])
    return rows, highs


class OldModel:
    """v3's weather model for one city and cutoff, from its saved state."""

    def __init__(self, cfg, code, cutoff, *folders):
        name = f"{code}-{cutoff.replace(':', '')}"
        self.settings, self.place, self.cutoff = cfg["registered"]["old_model"], cfg["registered"]["cities"][code], cutoff
        self.v3 = config.load(ROOT / "configs" / f"v3-{name}.toml")
        state = json.loads((ROOT / "evidence" / "v3" / name / "model_manifest.json").read_text())["upstream"]
        self.model, self.support = M.WeatherModel.from_state(state["weather"]), M.Support(*state["support"])
        forecasts = [row for text in _texts(cfg, folders, f"gfs-{code}-*.csv") for row in weather.parse_mos_csv(text)]
        self.runs = weather.index_runs(forecasts)
        self.observations = sorted({row for text in _texts(cfg, folders, f"tmpf-{code}-*.csv") for row in weather.parse_asos_csv(text)})

    def __call__(self, day, bounds):
        """Probabilities for one board, or None without a forecast."""
        cut, tz, window = replay.cutoff_utc(day, self.cutoff, self.place["timezone"]), self.place["timezone"], self.settings["day_window"]
        chosen = weather.select_forecast(self.runs, day, cut, self.settings["lag_h"], local_day=True, day_window=window, tz=tz,
                                         station=self.place["mos"])
        if chosen["status"] != "available":
            return None
        since = cut - timedelta(days=2)
        near = [row for row in self.observations if since <= row[0] <= cut]
        chosen["obs"] = weather.observation_summary(near, day, cut, self.settings["obs_latency_min"], tz=tz, day_window=window)
        nx, extras, _ = E.weather_inputs(self.v3, {"weather": chosen})
        buckets = self.support.bucket_matrix([{"lo": low, "hi": up} for low, up in bounds])
        return (buckets @ self.model.pmf(self.support, nx, M.doy(day), extras)).tolist()


# ---------------------------------------------------------------- exploration on v3's test events

def parse_bounds(bucket_id):
    if bucket_id[:2] in ("le", "ge"):
        return (None, int(bucket_id[2:])) if bucket_id[:2] == "le" else (int(bucket_id[2:]), None)
    return tuple(int(x) for x in re.fullmatch(r"(-?\d+)-(-?\d+)", bucket_id).groups())


def v3_events(code, cutoff):
    """v3's scored events: [(day, bounds, winner index, market odds, old weather odds)]."""
    folder = ROOT / "evidence" / "v3" / f"{code}-{cutoff.replace(':', '')}" / "eval-test"
    odds, winners = {}, {}
    for row in read_jsonl(folder / "predictions.jsonl"):
        family = row["model_id"].split(".")[1].split("@")[0]
        if row["mode"] == "model" and family in ("market_raw", "weather"):
            odds.setdefault(row["event_id"], {})[family] = row
    for row in read_jsonl(folder / "evaluation_rows.jsonl"):
        if row["winner_bucket"] is not None:    # v3 has one exceptional settlement
            winners[row["event_id"]] = (date.fromisoformat(row["event_date"]), row["winner_bucket"])
    events = []
    for event_id, families in odds.items():
        if len(families) == 2 and event_id in winners:
            (day, winner), ids = winners[event_id], families["market_raw"]["bucket_ids"]
            events.append((day, [parse_bounds(b) for b in ids], ids.index(winner), families["market_raw"]["probabilities"],
                           families["weather"]["probabilities"]))
    return sorted(events, key=lambda event: event[0])


def _floored(p, floor):
    return M.floor_normalize(np.asarray(p, float), floor)


def _mixed(row, a, b, floor):
    logs = a * np.log(row["market"]) + b * np.log(row["new"])
    return _floored(np.exp(logs - logs.max()) / np.exp(logs - logs.max()).sum(), floor)


def mixture(rows, floor, folds=8):
    """Does weather add anything to the market? Weights are fitted on the other blocks of time and judged on the held-out one."""
    first, last = rows[0]["day"], rows[-1]["day"]
    edges = [first + timedelta(days=round(i * ((last - first).days + 1) / folds)) for i in range(folds + 1)]
    out, weights = [], []

    def best(train, start, with_weather):
        def objective(w):
            a, b = w if with_weather else (w[0], 0.0)
            return np.mean([-math.log(_mixed(r, a, b, floor)[r["winner"]]) for r in train]) + 0.002 * ((a - 1) ** 2 + b ** 2)
        found = minimize(objective, start, method="Nelder-Mead", options={"maxiter": 160, "xatol": 1e-3, "fatol": 1e-6}).x
        return tuple(found) if with_weather else (found[0], 0.0)
    for a, b in zip(edges, edges[1:]):
        train = [r for r in rows if not a - timedelta(days=3) <= r["day"] < b + timedelta(days=3)]
        sharper, both = best(train, (1.0,), False), best(train, (1.0, 0.0), True)
        weights.append(both)
        for r in rows:
            if a <= r["day"] < b:
                out.append((r["day"], *(-math.log(_mixed(r, *w, floor)[r["winner"]]) for w in (sharper, both))))
    return np.mean(weights, axis=0).round(3).tolist(), [o[0] for o in out], np.array([o[2] - o[1] for o in out])


def chance_to_pass(cfg, rows, gains):
    """How often a 640-event test would pass if the true gain were the explored one, half of it, or nothing.

    Simulated from the stretch of v3's test in which all five cities were live, as for v4."""
    rule, cities = cfg["registered"]["decision"], cfg["registered"]["cities"]
    first, last = max(min(r["day"] for r in rows if r["city"] == code) for code in cities), rows[-1]["day"]
    sums, counts = np.zeros((last - first).days + 1), np.zeros((last - first).days + 1)
    for row, gain in zip(rows, gains):
        if row["day"] >= first:
            sums[(row["day"] - first).days] += gain
            counts[(row["day"] - first).days] += 1
    means, uppers = v4_power.simulate(sums, counts, 640, rule["block_days"], rule["bootstrap_reps"], 2000, rule["seed"])
    explored = float(np.mean(gains))
    return {f"{effect:.4f}": round(v4_power.supported_rate(means, uppers, effect, rule["threshold_nats"]), 3)
            for effect in (explored, explored / 2, 0.0)}


def explore_cutoff(cfg, cutoff):
    floor, rule = cfg["registered"]["prob_floor"], cfg["registered"]["decision"]
    model = nbm.HighModel(cfg["registered"]["cities"]).fit(*training(cfg, cutoff, EXPLORE_TRAIN_END))
    rows, missing, reproduced = [], 0, []
    for code in cfg["registered"]["cities"]:
        station, old = load_station(cfg, code, "old"), OldModel(cfg, code, cutoff, "old")
        for day, bounds, winner, market, saved in v3_events(code, cutoff):
            row, _ = new_row(cfg, station, code, cutoff, day)
            if day >= CHECK_FROM:
                again = old(day, bounds)
                reproduced.append(float(np.max(np.abs(np.array(again) - saved))) if again else 1.0)
            if row is None:
                missing += 1
                continue
            rows.append({"day": day, "city": code, "winner": winner, "market": _floored(market, floor), "old": _floored(saved, floor),
                         "new": _floored(model.bucket_probabilities(row, bounds), floor)})
    rows.sort(key=lambda r: r["day"])
    loss = {name: np.array([-math.log(r[name][r["winner"]]) for r in rows]) for name in ("market", "old", "new")}
    settings = (rule["block_days"], rule["block_sensitivity"], rule["bootstrap_reps"], rule["seed"])
    gain = pooled.pooled_h1_result([r["day"] for r in rows], loss["new"] - loss["old"], *settings, h1_threshold=rule["threshold_nats"])
    weights, days, added = mixture(rows, floor)
    mixed = pooled.pooled_h1_result(days, added, *settings)
    return cutoff, {"events": len(rows), "without_inputs": missing, "log_loss": {k: round(float(v.mean()), 4) for k, v in loss.items()},
                    "new_minus_old": round(gain["mean_delta"], 4), "ci95_block": [round(x, 4) for x in gain["ci95_block"]],
                    "chance_to_pass_by_true_gain": chance_to_pass(cfg, rows, loss["new"] - loss["old"]),
                    "by_city_new_minus_old": {c: round(float(np.mean([d for d, r in zip(loss["new"] - loss["old"], rows) if r["city"] == c])), 4)
                                              for c in cfg["registered"]["cities"]},
                    "mixed_with_market": {"weights_market_and_weather": weights, "minus_sharpened_market": round(mixed["mean_delta"], 4),
                                          "ci95_block": [round(x, 4) for x in mixed["ci95_block"]]},
                    "old_model_reproduced": {"events": len(reproduced), "largest_difference": round(max(reproduced), 9)}}


def explore(cfg):
    with ProcessPoolExecutor(3) as pool:
        return dict(pool.map(partial(explore_cutoff, cfg), cutoffs(cfg)))


# ---------------------------------------------------------------- freeze, seal, score

def fit(cfg):
    last, models = date.fromisoformat(cfg["registered"]["train_end"]), {}
    for cutoff in cutoffs(cfg):
        rows, highs = training(cfg, cutoff, last)
        models[cutoff] = nbm.HighModel(cfg["registered"]["cities"]).fit(rows, highs).state()
    return {"experiment_id": cfg["experiment_id"], "train_start": cfg["registered"]["train_start"],
            "train_end": cfg["registered"]["train_end"], "models": models}


def model_path(cfg):
    return ROOT / cfg["paths"]["evidence_dir"] / "model.json"


def frozen_models(cfg):
    data = model_path(cfg).read_bytes()
    if sha256_bytes(data) != cfg["registered"]["new_model"]["state_sha256"]:
        raise v4.Refusal("the saved model is not the registered one")
    return {cutoff: nbm.HighModel.from_state(state) for cutoff, state in json.loads(data)["models"].items()}


def market_odds(cfg, board, cutoff):
    """The market's odds at a cutoff, from the stored prices of the past-days check. None if they are not here or not usable."""
    if cutoff == "14:00":
        return board["market_raw"]
    path = Path(cfg["paths"]["prices"]) / f"{board['event_date']}-{board['city']}.json"
    if not path.exists():
        return None
    past = copy.deepcopy(config.load(ROOT / "configs" / "past-days-1400.toml"))
    past["registered"]["cutoff_local"] = cutoff
    rules, row = collect.snapshot(past, v4.city(past, board["city"]), date.fromisoformat(board["event_date"]), json.loads(path.read_text()))
    return None if collect.market_problems(rules, row) else replay.market_vector(row)


def seal(cfg, now, registered=None):
    """Freeze both models' odds for every board of the test days, once, without reading a result."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    folder = ROOT / cfg["paths"]["evidence_dir"]
    if (folder / sealed.SEAL).exists():
        raise v4.Refusal("the predictions are already sealed")
    models, boards = frozen_models(cfg), list(read_jsonl(ROOT / cfg["paths"]["boards"]))
    predictions, missing = [], Counter()
    for code in cfg["registered"]["cities"]:
        station = load_station(cfg, code, "new")
        for cutoff in cutoffs(cfg):
            old = OldModel(cfg, code, cutoff, "new")
            for board in (b for b in boards if b["city"] == code):
                day, bounds = date.fromisoformat(board["event_date"]), [(b["lo"], b["hi"]) for b in board["buckets"]]
                row, why = new_row(cfg, station, code, cutoff, day)
                before = old(day, bounds)
                if row is None or before is None:
                    missing[f"{cutoff} {why or 'old model has no forecast'}"] += 1
                    continue
                market = market_odds(cfg, board, cutoff)
                missing[f"{cutoff} no usable market odds"] += market is None
                predictions.append({
                    "event_id": board["event_id"], "event_date": board["event_date"], "city": code, "cutoff": cutoff,
                    "bucket_ids": [b["bucket_id"] for b in board["buckets"]],
                    "new": [round(p, 7) for p in models[cutoff].bucket_probabilities(row, bounds)], "old": [round(p, 7) for p in before],
                    "market": None if market is None else [round(float(p), 7) for p in market],
                    "inputs": {key: round(value, 3) for key, value in row.items() if key not in ("city", "day")}})
    predictions.sort(key=lambda p: (p["cutoff"], p["event_id"]))
    write_jsonl(folder / sealed.PREDICTIONS, predictions)
    record = {"experiment_id": cfg["experiment_id"], "sealed_utc": iso_utc(now.timestamp()),
              "predictions_sha256": sha256_bytes((folder / sealed.PREDICTIONS).read_bytes()),
              "registered_sha256": v4.registered_sha256(cfg), "registration_sha256": sha256_bytes(REGISTRATION.read_bytes()),
              "boards": len(boards), "predictions_by_cutoff": dict(Counter(p["cutoff"] for p in predictions)),
              "not_predicted": {key: n for key, n in sorted(missing.items()) if n}}
    create_json(folder / sealed.SEAL, record)
    return record


def _mean(values):
    return float(np.mean(values)) if values else None


def score(cfg, now, registered=None, commit_of=sealed.seal_commit):
    """Compare the two models once. Refuses unless everything registered and sealed is intact and committed."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    reg, folder = cfg["registered"], ROOT / cfg["paths"]["evidence_dir"]
    if not (folder / sealed.SEAL).exists():
        raise v4.Refusal("the predictions are not sealed")
    if (folder / sealed.SUMMARY).exists():
        raise v4.Refusal("v5 has already been scored, and it is scored once")
    record = json.loads((folder / sealed.SEAL).read_text())
    if sha256_bytes((folder / sealed.PREDICTIONS).read_bytes()) != record["predictions_sha256"]:
        raise v4.Refusal("the predictions do not match their seal")
    commit = commit_of(folder)
    if not commit:
        raise v4.Refusal("the seal is not committed to git as it stands")
    winners = {row["event_id"]: row["winner_bucket"] for row in read_jsonl(ROOT / cfg["paths"]["results"]) if E.label_ok(row)}
    rows = []
    for p in read_jsonl(folder / sealed.PREDICTIONS):
        if p["event_id"] in winners:
            winner = p["bucket_ids"].index(winners[p["event_id"]])
            rows.append({key: p[key] for key in ("event_id", "event_date", "city", "cutoff")} | {
                name: E.score(p[name], winner, reg["prob_floor"])["log_loss"] if p[name] else None for name in ("new", "old", "market")})
    rule, results = reg["decision"], {}
    for cutoff in cutoffs(cfg):
        here = [row for row in rows if row["cutoff"] == cutoff]
        if len(here) < reg["min_events"]:
            raise v4.Refusal(f"{len(here)} events at {cutoff} and the registered minimum is {reg['min_events']}; no score was computed")
        gain = pooled.pooled_h1_result(
            [row["event_date"] for row in here], [row["new"] - row["old"] for row in here], rule["block_days"], rule["block_sensitivity"],
            rule["bootstrap_reps"], rule["seed"], reg["window_start"], reg["window_end"], h1_threshold=rule["threshold_nats"])
        priced = [row for row in here if row["market"] is not None]
        results[cutoff] = {
            "n": gain["n"], "log_loss": {name: _mean([row[name] for row in here]) for name in ("new", "old")},
            "new_minus_old": gain["mean_delta"], "ci95_block": gain["ci95_block"], "sensitivity": gain["sensitivity"],
            "better": gain["h1_supported"],
            "with_market_odds": {"n": len(priced), **{name: _mean([row[name] for row in priced]) for name in ("new", "old", "market")}},
            "by_city_new_minus_old": {code: _mean([row["new"] - row["old"] for row in here if row["city"] == code])
                                      for code in reg["cities"]}}
    primary = reg["primary_cutoff"]
    summary = {"experiment_id": cfg["experiment_id"], "scored_utc": iso_utc(now.timestamp()), "seal_commit": commit,
               "registered_sha256": record["registered_sha256"], "primary_cutoff": primary, "threshold_nats": rule["threshold_nats"],
               "h1_supported": results[primary]["better"], "results": results}
    write_jsonl(folder / "evaluation_rows.jsonl", rows)
    create_json(folder / sealed.SUMMARY, summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=("download-old", "explore", "fit", "download-new", "seal", "score"))
    parser.add_argument("--write", action="store_true", help="explore and fit: save the output under evidence/v5-weather/")
    args = parser.parse_args()
    cfg, now = config.load(CONFIG), datetime.now(timezone.utc)
    try:
        if args.step.startswith("download"):
            if args.step == "download-new":
                v4.require_registered(cfg, REGISTERED_SHA256)
            return download(cfg, args.step.split("-")[1])
        if args.step in ("explore", "fit"):
            result = {"explore": explore, "fit": fit}[args.step](cfg)
            if args.write:
                write_json(ROOT / cfg["paths"]["evidence_dir"] / {"explore": "exploration.json", "fit": "model.json"}[args.step], result)
        else:
            result = {"seal": seal, "score": score}[args.step](cfg, now)
        print(json.dumps(result, indent=2))
    except v4.Refusal as refusal:
        sys.exit(f"refused: {refusal}")


if __name__ == "__main__":
    main()
