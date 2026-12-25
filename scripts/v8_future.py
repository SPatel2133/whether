"""Experiment v8 (docs/v8-preregistration.md): frozen odds, pretend-traded on days that had not happened when they were frozen.

Nothing has to run during the test: every source keeps its past. After the last day, in this order:
  download (rerun it until it says done; the forecast site has hourly and daily limits), seal, commit the seal,
  tape (the record of real trades after each sealed signal, which decides whether a patient order was filled), score.
"""
import argparse
import gzip
import json
import math
import sys
import tomllib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forecast_lab import blend, edge, fresh, lows, nbm, sealed, v4
from forecast_lab.evaluation import block_bootstrap_means
from forecast_lab.util import create_json, iso_utc, read_jsonl, sha256_bytes, write_json, write_jsonl
from scripts import v6_new_cities as v6
from scripts import v7_forward as v7

ROOT = Path(__file__).resolve().parents[1]
CONFIG, REGISTRATION = ROOT / "configs" / "v8-future.toml", ROOT / "docs" / "v8-preregistration.md"
REGISTERED_SHA256 = "8c34396c6fb41103bc172f6511d66cee6df354526a7bb96fda22b4e395480e51"
METHOD = ("forecast_lab/blend.py", "forecast_lab/edge.py", "forecast_lab/lows.py")
EVENING = 21    # local time on the day before


def load():
    return tomllib.loads(CONFIG.read_text())


def part(cfg, lead):
    """One lead in the shape that v6's and v7's functions expect."""
    reg = cfg["registered"]
    cities = {code: place | {"series": place[f"{lead}_series"]} for code, place in reg["cities"].items()}
    base = f"{cfg['paths']['data_dir']}/{lead}"
    return {"registered": {"window_start": reg["window_start"], "window_end": reg["window_end"], "cutoffs": reg[lead]["hours"], "hrrr_runs": reg["hrrr_runs"],
                           "cities": cities}, "paths": {"data_dir": base, "outcomes": f"{base}/outcomes.json"}}


def decision(place, day, hour):
    return v6.cutoff(place, day - timedelta(days=1) if hour == EVENING else day, hour)


# ---------------------------------------------------------------- download

def download_boards(cfg, workers=8):
    """One-minute quotes and trades around each decision. Results go to a separate file and are never printed."""
    client, reg, path = fresh.Client(fresh.KALSHI, gap=0.2), cfg["registered"], v6.folder(cfg, "boards")
    outcomes, jobs = {}, []
    for code, place in reg["cities"].items():
        wanted = {v6.event_id(place, day): day for day in v6.days(cfg)}
        for event, board in v6.catalogue(client, place["series"], wanted).items():
            outcomes[event] = [{field: market.get(field) for field in v6.OUTCOME_FIELDS} for market, _ in board.values()]
            jobs.append((code, wanted[event], event, board))
    write_json(ROOT / cfg["paths"]["outcomes"], outcomes)

    def one(job):
        code, day, event, board = job
        if (path / f"{event}.json").exists():
            return
        cuts = [decision(reg["cities"][code], day, hour) for hour in reg["cutoffs"]]
        start, end = int((cuts[0] - timedelta(hours=3)).timestamp()), int((cuts[-1] + timedelta(minutes=65)).timestamp())
        prices = fresh.minutes(client, sorted(board), start, end, all(flag for _, flag in board.values()), fresh.traded)
        write_json(path / f"{event}.json", {"city": code, "day": day.isoformat(), "event": event, "prices": prices,
                                            "markets": [{field: board[ticker][0].get(field) for field in v6.MARKET_FIELDS} for ticker in sorted(board)]})
    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(one, jobs))
    print("boards", len(jobs), flush=True)


def evening_blocks(cfg, workers=20):
    """NBH and NBS as public at the evening decision, and the 19Z probability table, one file per month."""
    text, places = fresh.NbmText(), cfg["registered"]["cities"]

    def one(job):
        code, day = job
        cut, station = decision(places[code], day, EVENING), places[code]["station"]
        table = text.block((cut - timedelta(hours=12)).replace(hour=19), "nbp", station)
        return {"city": code, "day": day.isoformat(), **{kind: text.newest(cut, kind, station) for kind in ("nbh", "nbs")},
                "nbp": table and {"posted": table[0].isoformat(), "text": table[1]}}
    months = defaultdict(list)
    for day in v6.days(cfg, v6.WARM_UP):
        months[f"{day:%Y-%m}"] += [(code, day) for code in places]
    for month, jobs in months.items():
        path = v6.folder(cfg, "nbm") / f"{month}.json"
        if not path.exists():
            first = [one(job) for job in jobs[:len(places)]]
            with ThreadPoolExecutor(workers) as pool:
                write_json(path, first + list(pool.map(one, jobs[len(places):])))
            print("evening NBM", month, flush=True)


def evening_models(cfg):
    """Nine models' 18Z run of the day before and 00Z run of the day. A model without that run is left out and the rest are kept."""
    client, places = fresh.Client(fresh.OPEN_METEO, gap=0.1), cfg["registered"]["cities"]
    spots = [(place["lat"], place["lon"]) for place in places.values()]

    def one(run):
        path = v6.folder(cfg, "models") / f"{run:%Y-%m-%d-%H}.json"
        if path.exists():
            return
        wanted, found = [column for column, _ in lows.DELAYS.values()], None
        found = fresh.model_run(client, spots, run, ",".join(wanted), 40)
        if found is None:
            single = {column: fresh.model_run(client, spots, run, column, 40) for column in wanted}
            kept = {column: answer for column, answer in single.items() if answer}
            found = [{"time": next(iter(kept.values()))[i]["time"], **{f"temperature_2m_{column}": answer[i]["temperature_2m"] for column, answer in kept.items()}}
                     for i in range(len(spots))] if kept else None
        write_json(path, found)
    midnights = [datetime(day.year, day.month, day.day, tzinfo=timezone.utc) for day in v6.days(cfg, v6.WARM_UP)]
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(one, [run for at in midnights for run in (at - timedelta(hours=6), at)]))


def download(cfg):
    highs, evenings = part(cfg, "highs"), part(cfg, "lows")
    for name, step, target in (("prices of the highs", download_boards, highs), ("prices of the lows", download_boards, evenings), ("NBM", v6.download_nbm, highs),
                               ("evening NBM", evening_blocks, evenings), ("percentiles", v7.download_percentiles, highs), ("readings", v6.download_readings, highs),
                               ("models", v6.download_models, highs), ("06Z models", v7.download_early, highs), ("evening models", evening_models, evenings)):
        step(target)
        print(name, "done", flush=True)


# ---------------------------------------------------------------- rows

def low_rows(cfg, readings):
    """Rows of the lows, sign flipped, with each forecast's own recent misses. No price and no result is read here."""
    places, out, observed, stored = cfg["registered"]["cities"], [], {}, {}
    codes = list(places)
    blocks = {(b["city"], b["day"]): b for path in v6.folder(cfg, "nbm").glob("*.json") for b in json.loads(path.read_text())}

    def run_of(at, code, column):
        if at not in stored:
            path = v6.folder(cfg, "models") / f"{at:%Y-%m-%d-%H}.json"
            stored[at] = json.loads(path.read_text()) if path.exists() else None
            for place in stored[at] or []:
                place["hours"] = [fresh.utc(text) for text in place["time"]]
        found = stored[at] and stored[at][codes.index(code)]
        return (at, found["hours"], found[f"temperature_2m_{column}"]) if found and found.get(f"temperature_2m_{column}") else None
    for code, place in places.items():
        station = edge.parse_station((readings / f"metar-{code}.csv").read_text())
        five = [(at, warm) for at, warm, _ in nbm.parse_metar((readings / f"five-{code}.csv").read_text())]
        for day in v6.days(cfg, v6.WARM_UP):
            start, block = v6.midnight(place, day), blocks.get((code, day.isoformat()))
            whole = [report for report in station if start <= report[0] < start + timedelta(days=1)]
            observed[code, day] = max(-report[1] for report in whole) if len(whole) >= 18 else None
            if not block or not block["nbh"] or not block["nbs"]:
                continue
            cut, near = decision(place, day, EVENING), (start - timedelta(days=1), start + timedelta(days=1))
            table = block["nbp"] and datetime.fromisoformat(block["nbp"]["posted"]) <= cut - timedelta(minutes=2) and lows.percentiles(block["nbp"]["text"])
            midnight = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
            runs = {name: [found for at in (midnight, midnight - timedelta(hours=6)) if (found := run_of(at, code, column))] for name, (column, _) in lows.DELAYS.items()}
            texts = [(datetime.fromisoformat(block[kind]["run"]), block[kind]["text"]) for kind in ("nbh", "nbs")]
            row = lows.day_row(cut, start, [r for r in station if near[0] <= r[0] < near[1]], [r for r in five if near[0] <= r[0] < near[1]], *texts, table or None, runs)
            if row:
                out.append(row | {"city": code, "day": day, "cutoff": EVENING})
    blend.self_correct(out, observed)
    return edge.compare(out, observed)


def with_low_boards(cfg, made, skipped):
    index, places = {(row["city"], row["day"]): row for row in made}, cfg["registered"]["cities"]
    for path in sorted(v6.folder(cfg, "boards").glob("*.json")):
        board = json.loads(path.read_text())
        ranges, row = v6.ladder(board["markets"]), index.get((board["city"], date.fromisoformat(board["day"])))
        named = all(places[board["city"]]["phrase"] in m["rules_primary"] and "The Weather Company" in m["rules_primary"] for m in board["markets"])
        if ranges is None or len(ranges) != 6 or not named or not board["prices"]:
            skipped["board not as registered"] += 1
            continue
        ranges = lows.turned(ranges)
        quotes = [fresh.quote_at(board["prices"].get(ticker, []), row["cut"]) for ticker, _, _ in ranges] if row else []
        market = v6.market_odds(quotes) if row else None
        if market is None:
            skipped["no usable prices" if row else "no weather inputs"] += 1
            continue
        row |= {"event": board["event"], "tickers": [ticker for ticker, _, _ in ranges], "bounds": [(low, up) for _, low, up in ranges], "market": market.tolist(),
                "later": [fresh.quote_at(board["prices"].get(ticker, []), row["cut"] + timedelta(minutes=2)) for ticker, _, _ in ranges]}


# ---------------------------------------------------------------- the frozen models

def fit(rows, blocks=6, gap=3):
    """edge.predict_week's two steps on all given rows, keeping the fitted numbers."""
    def peak(chosen):
        return edge.PeakModel().fit(edge.PeakModel.inputs(chosen), [row["low"] for row in chosen], [row["up"] for row in chosen])
    boards = [row for row in rows if "market" in row]
    days = np.array([row["day"].toordinal() for row in boards])
    edges = np.quantile(days, np.linspace(0, 1, blocks + 1)).astype(int)
    edges[0], edges[-1] = min(row["day"].toordinal() for row in rows), max(days) + 1
    known, blind = [], []
    for start, end in zip(edges, edges[1:]):
        held = [row for row in boards if start <= row["day"].toordinal() < end]
        if held:
            rest = [row for row in rows if row["day"].toordinal() < start - gap or row["day"].toordinal() >= end + gap]
            known += held
            blind.append(peak(rest).odds(edge.PeakModel.inputs(held), [row["bounds"] for row in held]))
    use = [i for i, row in enumerate(known) if row["ifs"] is not None]
    lean = edge.Lean().fit(edge.Lean.inputs([known[i] for i in use], np.vstack(blind)[use]), np.array([known[i]["win"] for i in use]))
    return {"peak": peak(rows).theta.tolist(), "lean": lean.theta.tolist(), "rows": len(rows), "last_day": max(row["day"] for row in rows).isoformat()}


def apply(state, rows):
    """(final odds, weather model's odds) from frozen numbers."""
    peak, lean = edge.PeakModel(), edge.Lean()
    peak.theta, lean.theta = np.array(state["peak"]), np.array(state["lean"])
    model = peak.odds(edge.PeakModel.inputs(rows), [row["bounds"] for row in rows])
    return lean.odds(edge.Lean.inputs(rows, model)), edge.scaled(model)


def read_rows(path):
    with gzip.open(path, "rt") as file:
        return [row | {"day": date.fromisoformat(row["day"])} for row in map(json.loads, file)]


def fit_all(cfg):
    """How the frozen numbers were made, from the two training files named in the registration."""
    models = {}
    for lead in ("highs", "lows"):
        path = ROOT / cfg["paths"]["data_dir"] / f"training-{lead}.jsonl.gz"
        rows = read_rows(path)
        models[lead] = {str(hour): fit([row for row in rows if row["cutoff"] == hour]) for hour in cfg["registered"][lead]["hours"]}
    return models


def frozen(cfg):
    data = (ROOT / cfg["paths"]["evidence_dir"] / "models.json").read_bytes()
    if sha256_bytes(data) != cfg["registered"]["models_sha256"]:
        raise v4.Refusal("the saved models are not the registered ones")
    return json.loads(data)


# ---------------------------------------------------------------- seal and score

def price_gap(quotes):
    """Average cents between the buying and the selling price, or None without a quote."""
    known = [ask - bid for quote in quotes if quote for bid, ask in [quote]]
    return float(np.mean(known)) if known else None


def predict(rule, lead, models, rows):
    """Odds for every board, and trades only on boards that are busy enough."""
    out, first, last = [], date.fromisoformat(rule["window_start"]), date.fromisoformat(rule["window_end"])
    for hour, state in models[lead].items():
        chosen = [row for row in rows if row["cutoff"] == int(hour) and "event" in row and first <= row["day"] <= last]
        if not chosen:
            continue
        final, model = apply(state, chosen)
        for row, odds, ours in zip(chosen, final, model):
            space = price_gap(row["later"])
            busy = space is not None and space <= rule[lead]["most_gap_c"]
            signals = v6.decide({"model_edge_c": -1000, "mix_edge_c": rule[lead]["edge_c"]}, ours, odds, row["later"]) if busy else []
            out.append({"lead": lead, "event": row["event"], "city": row["city"], "day": row["day"].isoformat(), "cutoff": row["cutoff"], "tickers": row["tickers"], "busy": busy,
                        "gap_c": space and round(space, 3), "from": int((row["cut"] + timedelta(minutes=2)).timestamp()),
                        "market": [round(float(p), 7) for p in row["market"]], "final": [round(float(p), 7) for p in odds],
                        "signals": [[i, side, price, round(row["later"][i][0] if side == "yes" else 100 - row["later"][i][1], 4)] for i, side, price in signals]})
    return out


def seal(cfg, now, registered=None):
    """Freeze odds and signals of both leads, once, after the last day. Results are not opened."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    out, reg, skipped = ROOT / cfg["paths"]["evidence_dir"], cfg["registered"], {"highs": Counter(), "lows": Counter()}
    if (out / sealed.SEAL).exists():
        raise v4.Refusal("the predictions are already sealed")
    if now.date() <= date.fromisoformat(reg["window_end"]):
        raise v4.Refusal(f"the test runs until {reg['window_end']}")
    if {name: sha256_bytes((ROOT / name).read_bytes()) for name in METHOD} != reg["method"]:
        raise v4.Refusal("the method is not the registered one")
    models, highs, evenings = frozen(cfg), part(cfg, "highs"), part(cfg, "lows")
    rows = {"highs": v7.rows(highs), "lows": low_rows(evenings, v6.folder(highs, "readings"))}
    v7.with_boards(highs, rows["highs"], skipped["highs"])
    with_low_boards(evenings, rows["lows"], skipped["lows"])
    predictions = [p for lead in ("highs", "lows") for p in predict(reg, lead, models, rows[lead])]
    write_jsonl(out / sealed.PREDICTIONS, predictions)
    record = {"experiment_id": cfg["experiment_id"], "sealed_utc": iso_utc(now.timestamp()), "registered_sha256": v4.registered_sha256(cfg),
              "registration_sha256": sha256_bytes(REGISTRATION.read_bytes()), "predictions_sha256": sha256_bytes((out / sealed.PREDICTIONS).read_bytes()),
              **{lead: {"boards": sum(p["lead"] == lead for p in predictions), "busy": sum(p["lead"] == lead and p["busy"] for p in predictions),
                        "signals": sum(len(p["signals"]) for p in predictions if p["lead"] == lead), "skipped": dict(skipped[lead])} for lead in ("highs", "lows")}}
    create_json(out / sealed.SEAL, record)
    return record


def download_tape(cfg, workers=8):
    """Every real trade in the hour after each sealed signal: {event|hour|range: [[seconds later, YES price in cents], ...]}."""
    out, client, wait = ROOT / cfg["paths"]["evidence_dir"], fresh.Client(fresh.KALSHI, gap=0.2), 60 * cfg["registered"]["patient"]["wait_min"]
    path = ROOT / cfg["paths"]["data_dir"] / "tape.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    jobs = {f"{p['event']}|{p['cutoff']}|{i}": (p["tickers"][i], p["from"]) for p in read_jsonl(out / sealed.PREDICTIONS) for i, *_ in p["signals"]}

    def one(job):
        name, (ticker, start) = job
        for endpoint in ("/historical/trades", "/markets/trades"):    # a contract is in one of the two, by age
            status, _, body = client(f"/trade-api/v2{endpoint}?ticker={ticker}&min_ts={start}&max_ts={start + wait}&limit=1000")
            trades = json.loads(body).get("trades", []) if status == 200 else []
            if trades:
                return name, sorted([round(datetime.fromisoformat(t["created_time"].replace("Z", "+00:00")).timestamp() - start, 1), round(100 * float(t["yes_price_dollars"]), 4)]
                                    for t in trades)
        return name, []
    with ThreadPoolExecutor(workers) as pool:
        known |= dict(pool.map(one, [job for job in jobs.items() if job[0] not in known]))
    write_json(path, known)
    print("signals with a record of real trades", sum(bool(trades) for trades in known.values()), "of", len(jobs))


def one_contract_fee(price_c):
    """Kalshi's taker fee on an order of one contract: rounded up to the whole cent (docs/fees.md)."""
    return math.ceil(round(7 * price_c / 100 * (1 - price_c / 100), 6))


def outcome(signal, winner, trades, wait_min):
    """(cents made by paying the listed price, cents made by a patient order or None if it was not filled).

    The patient order waits at the best buying price on our side, without a fee. It counts as filled only if real people then traded at a strictly better
    price for us, so that our place in the queue cannot matter."""
    i, side, price, rest = signal
    paid = 100 if (i == winner) == (side == "yes") else 0
    ours = [yes if side == "yes" else 100 - yes for seconds, yes in trades if 0 <= seconds <= 60 * wait_min]
    filled = rest >= 1 and min(ours, default=999) < rest - 1e-6
    return paid - price - one_contract_fee(price), paid - rest if filled else None


def interval(rule, days, values):
    """Mean per calendar day and the registered interval, whole weeks redrawn."""
    means = block_bootstrap_means(days, np.asarray(values, float), rule["block_days"], rule["bootstrap_reps"], rule["seed"], min(days), max(days))
    tail = 100 * (1 - rule["confidence"]) / 2
    return {"mean": round(float(np.mean(values)), 5), "interval": [round(float(x), 5) for x in np.nanpercentile(means, [tail, 100 - tail])]}


def grade(cfg, predictions, outcomes, tape):
    """The registered answers: patient orders on the highs first, the listed price only after a yes. The lows are secondary."""
    reg, answer, graded = cfg["registered"], {}, []
    first, last = date.fromisoformat(reg["window_start"]), date.fromisoformat(reg["window_end"])
    calendar = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    for lead in ("highs", "lows"):
        by_day, gains, unsettled = {"patient": defaultdict(float), "listed": defaultdict(float)}, [], 0
        orders, filled, signals = Counter(), 0, 0
        for p in (p for p in predictions if p["lead"] == lead and p["busy"]):
            won = [row["ticker"] for row in outcomes[lead][p["event"]] if row["result"] == "yes"]
            if len(won) != 1 or any(row["result"] not in ("yes", "no") for row in outcomes[lead][p["event"]]):
                unsettled += 1
                continue
            winner, day = p["tickers"].index(won[0]), date.fromisoformat(p["day"])
            gains.append((day, float(np.log(max(p["market"][winner], edge.FLOOR)) - np.log(max(p["final"][winner], edge.FLOOR)))))
            made = [outcome(signal, winner, tape[f"{p['event']}|{p['cutoff']}|{signal[0]}"], reg["patient"]["wait_min"]) for signal in p["signals"]]
            signals, filled = signals + len(made), filled + sum(rest is not None for _, rest in made)
            listed, patient = sum(take for take, _ in made), sum(rest for _, rest in made if rest is not None)
            by_day["listed"][day] += listed
            by_day["patient"][day] += patient
            graded.append({"lead": lead, "event": p["event"], "day": p["day"], "city": p["city"], "cutoff": p["cutoff"], "signals": len(made),
                           "filled": sum(rest is not None for _, rest in made), "listed_c": round(listed, 4), "patient_c": round(patient, 4), "final_minus_market": round(gains[-1][1], 6)})
        orders |= {"patient": filled, "listed": signals}
        result = {"busy_boards": len(gains), "unsettled": unsettled}
        if len(gains) >= reg[lead]["min_busy_boards"]:
            for way, days in by_day.items():    # every calendar day counts, also those without a trade
                money = interval(reg["decision"], calendar, [days.get(day, 0.0) for day in calendar])
                result[way] = {"trades": orders[way], "per_trade_c": round(sum(days.values()) / max(orders[way], 1), 3), "total_dollars": round(sum(days.values()) / 100, 2),
                               "per_day_c": money, "above_zero": money["interval"][0] > 0}
            result["final_minus_market"] = interval(reg["decision"], [day for day, _ in gains], [gain for _, gain in gains])
        answer[lead] = result
    main_result = answer["highs"]
    patient = main_result["patient"]["above_zero"] if "patient" in main_result else None
    return graded, {"patient_orders_profitable": patient, "listed_price_profitable": bool(patient and main_result["listed"]["above_zero"]) if patient is not None else None, **answer}


def score(cfg, now, registered=None, commit_of=sealed.seal_commit):
    """Open the results once."""
    v4.require_registered(cfg, registered or REGISTERED_SHA256)
    out = ROOT / cfg["paths"]["evidence_dir"]
    record = json.loads((out / sealed.SEAL).read_text())
    if (out / sealed.SUMMARY).exists():
        raise v4.Refusal("already scored")
    if sha256_bytes((out / sealed.PREDICTIONS).read_bytes()) != record["predictions_sha256"] or not commit_of(out):
        raise v4.Refusal("the seal is broken or not committed")
    predictions, path = list(read_jsonl(out / sealed.PREDICTIONS)), ROOT / cfg["paths"]["data_dir"] / "tape.json"
    tape = json.loads(path.read_text()) if path.exists() else {}
    if any(f"{p['event']}|{p['cutoff']}|{i}" not in tape for p in predictions for i, *_ in p["signals"]):
        raise v4.Refusal("the record of real trades is not complete: run the tape step")
    outcomes = {lead: json.loads((ROOT / part(cfg, lead)["paths"]["outcomes"]).read_text()) for lead in ("highs", "lows")}
    graded, answer = grade(cfg, predictions, outcomes, tape)
    result = {"experiment_id": cfg["experiment_id"], "scored_utc": iso_utc(now.timestamp()), **answer}
    write_jsonl(out / "evaluation_rows.jsonl", graded)
    create_json(out / sealed.SUMMARY, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["download", "seal", "tape", "score"])
    step, cfg, now = parser.parse_args().step, load(), datetime.now(timezone.utc)
    try:
        if step == "download":
            if now.date() <= date.fromisoformat(cfg["registered"]["window_end"]) + timedelta(days=1):
                raise v4.Refusal(f"the test runs until {cfg['registered']['window_end']}; download two days after it")
            download(cfg)
            print("done")
        elif step == "tape":
            download_tape(cfg)
        else:
            print(json.dumps((seal if step == "seal" else score)(cfg, now), indent=1))
    except v4.Refusal as refusal:
        raise SystemExit(f"Refused: {refusal}") from None


if __name__ == "__main__":
    main()
