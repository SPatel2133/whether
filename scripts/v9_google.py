"""Experiment v9 (docs/v9-preregistration.md): does Google's WeatherNext 3 make the weather model better on days and cities it has never seen?

Steps: nbm, readings, prices, percentiles, models, early (v7's downloads), google (needs zarr, obstore and a Google sign-in), then train, rehearse, seal, score.
"""
import argparse
import json
import math
import pickle
import subprocess
import sys
import time
import tomllib
from bisect import bisect_left
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forecast_lab import blend, edge, fresh, nbm, sealed, v4, wnext
from forecast_lab.util import create_json, iso_utc, read_jsonl, sha256_bytes, write_json, write_jsonl
from scripts import v6_new_cities as v6
from scripts import v7_forward as v7

ROOT = Path(__file__).resolve().parents[1]
CONFIG, REGISTRATION = ROOT / "configs" / "v9-google.toml", ROOT / "docs" / "v9-preregistration.md"
REGISTERED_SHA256 = "24c46c8e5f63d30728815cde8abf59aae4fde8943792f9b260c4c8e4686756f3"
METHOD = ("forecast_lab/blend.py", "forecast_lab/edge.py", "forecast_lab/wnext.py")
MODELS = {"now": edge.PeakModel, "google": wnext.GooglePeakModel}
BUCKET, STORE, VALUES = "weathernext_3_0_0_statistics", "zarr/predictions.zarr", "station_head_temperature_2m_mean"
EPOCH = datetime(2024, 1, 1, tzinfo=timezone.utc)
NWS = "according to the National Weather Service's Climatological Report (Daily)"


def load():
    return tomllib.loads(CONFIG.read_text())


def exam(cfg):
    return v7.group(cfg, "summer")


def data(cfg, name):
    return v6.folder(exam(cfg), "google") / name


# ---------------------------------------------------------------- Google's forecasts

def download_google(cfg, workers=40):
    """Hourly mean at each airport's grid point, for the newest public run of each decision. The stored bucket is free to read."""
    import zarr
    from obstore.store import GCSStore

    def token():
        text = subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True, text=True, check=True).stdout.strip()
        return {"token": text, "expires_at": datetime.now(timezone.utc) + timedelta(minutes=30)}
    store = zarr.storage.ObjectStore(GCSStore(BUCKET, prefix=STORE, credential_provider=token), read_only=True)
    group, part = zarr.open_group(store, mode="r", path="res_0p05", use_consolidated=False), exam(cfg)
    done = group["is_processed"][:]
    index = {EPOCH + timedelta(hours=int(hour)): i for i, hour in enumerate(group["init_time"][:]) if done[i]}
    lat, lon, values, pieces, out = group["lat"][:], group["lon"][:], group[VALUES], defaultdict(list), []
    for code, place in part["registered"]["cities"].items():
        y, x = int(np.abs(lat - place["lat"]).argmin()), int(np.abs(lon - place["lon"] % 360).argmin())
        for day in v6.days(part, v6.WARM_UP):
            for hour in part["registered"]["cutoffs"]:
                run = wnext.newest(v6.cutoff(place, day, hour), index)
                if run is not None:
                    pieces[run, y // 45, x // 45].append((code, day, hour, y % 45, x % 45))

    def one(key):
        run, tall, wide = key
        for attempt in range(6):
            try:
                box = np.asarray(values[index[run], 0:48, tall * 45:min(tall * 45 + 45, len(lat)), wide * 45:wide * 45 + 45], float) * 1.8 - 459.67
                return [{"city": c, "day": d.isoformat(), "cutoff": h, "run": run.isoformat(), "hourly": np.round(box[:, y, x], 2).tolist()} for c, d, h, y, x in pieces[key]]
            except Exception as error:    # any network fault: wait and ask again
                problem = error
                time.sleep(1 + 2 * attempt)
        raise problem
    print("pieces", len(pieces), flush=True)
    with ThreadPoolExecutor(workers) as pool:
        for n, found in enumerate(pool.map(one, sorted(pieces)), 1):
            out += found
            if n % 500 == 0:
                print("google", n, flush=True)
    write_json(data(cfg, "google.json"), out)


def google_runs(path):
    return {(r["city"], date.fromisoformat(r["day"]), r["cutoff"]): (datetime.fromisoformat(r["run"]), r["hourly"]) for r in json.loads(Path(path).read_text())}


# ---------------------------------------------------------------- rows

def observed_highs(part):
    """{(city, day): highest report} of every finished day with at least 18 reports, from the station readings alone."""
    out = {}
    for code, place in part["registered"]["cities"].items():
        reports = nbm.parse_metar((v6.folder(part, "readings") / f"metar-{code}.csv").read_text())
        times = [report[0] for report in reports]
        for day in v6.days(part, v6.WARM_UP):
            start = v6.midnight(place, day)
            whole = reports[bisect_left(times, start):bisect_left(times, start + timedelta(days=1))]
            if len(whole) >= 18:
                out[code, day] = blend.highest(whole, start, start + timedelta(days=1) - timedelta(minutes=1))
    return out


def with_boards(part, made, skipped):
    """v7.with_boards for the boards that settled on the National Weather Service's report. No result is read."""
    index = {(row["city"], row["day"], row["cutoff"]): row for row in made}
    for path in sorted(v6.folder(part, "boards").glob("*.json")):
        board = json.loads(path.read_text())
        day, place, ranges = date.fromisoformat(board["day"]), part["registered"]["cities"][board["city"]], v6.ladder(board["markets"])
        if ranges is None or len(ranges) != 6 or not all(f"recorded at {place['name']} for" in m["rules_primary"] and NWS in m["rules_primary"] for m in board["markets"]):
            skipped["board not as registered"] += 2
            continue
        for hour in part["registered"]["cutoffs"]:
            row, cut = index.get((board["city"], day, hour)), v6.cutoff(place, day, hour)
            market = v6.market_odds([fresh.quote_at(board["prices"].get(ticker, []), cut) for ticker, _, _ in ranges])
            if row is None or market is None:
                skipped["no weather inputs" if row is None else "no usable prices"] += 1
                continue
            row |= {"event": board["event"], "tickers": [t for t, _, _ in ranges], "bounds": [(low, up) for _, low, up in ranges], "market": market.tolist()}
            row["later"] = [fresh.quote_at(board["prices"].get(t, []), cut + timedelta(minutes=2)) for t, _, _ in ranges]


def train(cfg):
    """Every settled day of v7's 24 cities, with Google's forecast added."""
    seventh = v7.load()
    seventh["registered"]["train_groups"] = ["five", "thirteen", "exam"]
    rows, observed = v7.training_rows(seventh), {}
    for name in seventh["registered"]["train_groups"]:
        observed |= observed_highs(v7.group(seventh, name))
    rows = [row for row in rows if [row["city"], row["day"].isoformat()] not in seventh["registered"]["left_out"]]
    wnext.add_google(rows, google_runs(data(cfg, "google-train.json")), observed)
    data(cfg, "train.pkl").write_bytes(pickle.dumps(rows))
    return {"rows": len(rows), "boards": sum("market" in row for row in rows), "days with a corrected Google forecast": len(observed)}


# ---------------------------------------------------------------- predictions

SHARED = {}


def _share(known, target):
    SHARED.update(known=known, target=target)


def _week(job):
    """One hour, one week, one weather model. `past` learns from earlier days only; otherwise from every day more than three days away from the week."""
    hour, start, name, past = job
    week = [row for row in SHARED["target"] if row["cutoff"] == hour and start <= row["day"] < start + timedelta(days=7)]
    known = [row for row in SHARED["known"] if row["cutoff"] == hour and
             (row["day"] < start - timedelta(days=1) if past else row["day"] < start - timedelta(days=3) or row["day"] >= start + timedelta(days=10))]
    if not week:
        return []
    final, model = wnext.predict_week(known, week, MODELS[name])
    return [((row["event"], hour), name, final[i], model[i]) for i, row in enumerate(week)]


def predict(known, target, start, end, past, workers=4):
    """{(event, cutoff): {"now": (final, model), "google": (final, model)}}"""
    target = [row for row in target if "event" in row and start <= row["day"] <= end]
    jobs = [(hour, start + timedelta(days=i), name, past) for hour in (8, 11) for i in range(0, (end - start).days + 1, 7) for name in MODELS]
    out = defaultdict(dict)
    with ProcessPoolExecutor(workers, initializer=_share, initargs=(known, target)) as pool:
        for part in pool.map(_week, jobs):
            for key, name, final, model in part:
                out[key][name] = (final, model)
    return target, out


def written(cfg, target, odds, earlier=None):
    rule, out = {"model_edge_c": -1000, "mix_edge_c": cfg["registered"]["trades"]["edge_c"]}, []
    for row in sorted(target, key=lambda r: (r["cutoff"], r["event"])):
        found, line = odds[row["event"], row["cutoff"]], {"event": row["event"], "city": row["city"], "day": row["day"].isoformat(), "cutoff": row["cutoff"], "tickers": row["tickers"]}
        line |= {"market": row["market"], "gap_c": round(float(np.mean([q[1] - q[0] for q in row["later"] if q] or [100])), 3)}
        for name in MODELS:
            line |= {f"model_{name}": found[name][1], f"final_{name}": found[name][0], f"trades_{name}": v6.decide(rule, found[name][1], found[name][0], row["later"])}
            if earlier:
                line[f"past_only_{name}"] = earlier[row["event"], row["cutoff"]][name][1]
        out.append({key: [round(float(p), 7) for p in value] if isinstance(value, (list, np.ndarray)) and key != "tickers" and not key.startswith("trades") else value
                    for key, value in line.items()})
    return out


def grade(cfg, predictions, winners):
    """(one line per prediction, the registered summary). `winners` maps an event to the ticker that won, or nothing if it did not settle on exactly one."""
    rule, graded = cfg["registered"]["decision"], []
    sets = [key for key in predictions[0] if key == "market" or key.startswith(("model_", "final_", "past_only_"))]
    for p in predictions:
        if winners.get(p["event"]) is None:
            continue
        w = p["tickers"].index(winners[p["event"]])
        graded.append({key: p[key] for key in ("event", "city", "day", "cutoff", "gap_c")} | {key: round(-math.log(max(p[key][w], edge.FLOOR)), 6) for key in sets}
                      | {f"cents_{name}": [round(c, 4) for c in v6.profit(p[f"trades_{name}"], w)] for name in MODELS})

    def change(part, a, b):
        return v6.interval(rule, [date.fromisoformat(r["day"]) for r in part], [r[a] - r[b] for r in part])

    def summary(part):
        out = {"predictions": len(part), "log_loss": {key: round(float(np.mean([r[key] for r in part])), 4) for key in sets},
               "weather_model_google_minus_now": change(part, "model_google", "model_now"), "weather_model_google_minus_market": change(part, "model_google", "market"),
               "combined_google_minus_market": change(part, "final_google", "market"), "combined_now_minus_market": change(part, "final_now", "market"),
               "combined_google_minus_now": change(part, "final_google", "final_now")}
        if "past_only_now" in sets:
            out["past_only_google_minus_now"] = change(part, "past_only_google", "past_only_now")
        for name in MODELS:
            by_day = defaultdict(float)
            for r in part:
                by_day[date.fromisoformat(r["day"])] += sum(r[f"cents_{name}"])
            calendar, trades = sorted(by_day), sum(len(r[f"cents_{name}"]) for r in part)
            out[f"trades_{name}"] = {"trades": trades, "cents_per_trade": round(sum(by_day.values()) / max(trades, 1), 3), "cents_per_day": v6.interval(rule, calendar, [by_day[d] for d in calendar])}
        return out
    overall = summary(graded)
    beats = overall["combined_google_minus_market"]["ci95"][1] < 0
    return graded, {"unsettled": len(predictions) - len(graded), "overall": overall,
                    "google_makes_the_weather_model_better": overall["weather_model_google_minus_now"]["ci95"][1] < 0, "beats_the_market_of_that_time": beats,
                    "makes_pretend_money": bool(beats and overall["trades_google"]["cents_per_day"]["ci95"][0] > 0),
                    "by_cutoff": {str(h): summary([r for r in graded if r["cutoff"] == h]) for h in (8, 11)},
                    "price_gap_2c_or_less": summary([r for r in graded if r["gap_c"] <= 2]) if sum(r["gap_c"] <= 2 for r in graded) > 100 else None,
                    "by_city": {c: summary([r for r in graded if r["city"] == c]) for c in sorted({r["city"] for r in graded})}}


def rehearse(cfg):
    """The same comparison on v7's 24 cities, forward only. Exploratory: these days were used many times."""
    known = pickle.loads(data(cfg, "train.pkl").read_bytes())
    target, odds = predict(known, known, date(2026, 8, 28), date(2026, 12, 21), True)
    predictions = written(cfg, [row for row in target if "later" in row], odds)
    win = {(row["event"]): row["tickers"][row["win"]] for row in known if "event" in row}
    graded, result = grade(cfg, predictions, win)
    write_jsonl(data(cfg, "rehearsal_rows.jsonl"), graded)
    return result


# ---------------------------------------------------------------- seal and score

def method_sha256():
    return {name: sha256_bytes((ROOT / name).read_bytes()) for name in METHOD}


def seal(cfg, now, registered=None):
    """Freeze every odd and pretend trade, once. The results are not opened."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    out, part, skipped = ROOT / cfg["paths"]["evidence_dir"], exam(cfg), Counter()
    if (out / sealed.SEAL).exists():
        raise v4.Refusal("the predictions are already sealed")
    if method_sha256() != cfg["registered"]["method"]:
        raise v4.Refusal("the method is not the registered one")
    target, known = v7.rows(part), pickle.loads(data(cfg, "train.pkl").read_bytes())
    wnext.add_google(target, google_runs(data(cfg, "google.json")), observed_highs(part))
    with_boards(part, target, skipped)
    start, end = (date.fromisoformat(part["registered"][key]) for key in ("window_start", "window_end"))
    target, odds = predict(known, target, start, end, False)
    _, earlier = predict(known, target, start, end, True)
    write_jsonl(out / sealed.PREDICTIONS, written(cfg, target, odds, earlier))
    lines = list(read_jsonl(out / sealed.PREDICTIONS))
    record = {"experiment_id": cfg["experiment_id"], "sealed_utc": iso_utc(now.timestamp()), "registered_sha256": v4.registered_sha256(cfg),
              "registration_sha256": sha256_bytes(REGISTRATION.read_bytes()), "predictions_sha256": sha256_bytes((out / sealed.PREDICTIONS).read_bytes()),
              "predictions": len(lines), "trades": {name: sum(len(p[f"trades_{name}"]) for p in lines) for name in MODELS}, "skipped": dict(skipped)}
    create_json(out / sealed.SEAL, record)
    return record


def score(cfg, now, registered=None, commit_of=sealed.seal_commit):
    """Open the results once."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    out = ROOT / cfg["paths"]["evidence_dir"]
    record = json.loads((out / sealed.SEAL).read_text())
    if (out / sealed.SUMMARY).exists():
        raise v4.Refusal("already scored")
    if sha256_bytes((out / sealed.PREDICTIONS).read_bytes()) != record["predictions_sha256"] or not commit_of(out):
        raise v4.Refusal("the seal is broken or not committed")
    if record["predictions"] < cfg["registered"]["min_predictions"]:
        raise v4.Refusal(f"only {record['predictions']} predictions")
    winners = {}
    for event, board in json.loads((ROOT / exam(cfg)["paths"]["outcomes"]).read_text()).items():
        won = [row["ticker"] for row in board if row["result"] == "yes"]
        winners[event] = won[0] if len(won) == 1 and all(row["result"] in ("yes", "no") for row in board) else None
    graded, result = grade(cfg, list(read_jsonl(out / sealed.PREDICTIONS)), winners)
    result = {"experiment_id": cfg["experiment_id"], "scored_utc": iso_utc(now.timestamp()), **result}
    write_jsonl(out / "evaluation_rows.jsonl", graded)
    create_json(out / sealed.SUMMARY, result)
    return result


def main():
    steps = {"train": train, "rehearse": rehearse}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=[*v7.DOWNLOADS, "google", *steps, "seal", "score"])
    args, cfg, now = parser.parse_args(), load(), datetime.now(timezone.utc)
    try:
        if args.step in v7.DOWNLOADS:
            v7.DOWNLOADS[args.step](exam(cfg))
            print(args.step, "done")
        elif args.step == "google":
            download_google(cfg)
        else:
            print(json.dumps(steps[args.step](cfg) if args.step in steps else (seal if args.step == "seal" else score)(cfg, now), indent=1))
    except v4.Refusal as refusal:
        raise SystemExit(f"Refused: {refusal}") from None


if __name__ == "__main__":
    main()
