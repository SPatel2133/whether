"""After v6 was scored: v5's frozen model on the same 13 cities, for scale. Exploratory, because v6's registration did not plan it.

Both models were frozen before any reading, price or result of these cities was downloaded, and neither was trained on them."""
import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forecast_lab import config, nbm, replay
from scripts import v5_weather as v5
from scripts import v6_new_cities as v6


def main():
    cfg, evidence = v6.load(), v6.ROOT / "evidence" / "v6-new-cities"
    models, places = v5.frozen_models(config.load(v5.CONFIG)), cfg["registered"]["cities"]
    stations = {code: v6.readings(cfg, code)[2] for code in places}
    rows = {(r["event"], r["cutoff"]): r for r in v6.read_jsonl(evidence / "evaluation_rows.jsonl")}
    outcomes, compared = json.loads((v6.ROOT / cfg["paths"]["outcomes"]).read_text()), []
    for p in v6.read_jsonl(evidence / "predictions.jsonl"):
        day, hour, zone = date.fromisoformat(p["day"]), f"{p['cutoff']:02d}:00", places[p["city"]]["timezone"]
        inputs, _ = nbm.day_inputs(stations[p["city"]], day, replay.cutoff_utc(day, hour, zone), zone, 3.0, 10)
        if inputs is None:
            continue
        board = json.loads((v6.folder(cfg, "boards") / f"{p['event']}.json").read_text())
        odds = models[hour].bucket_probabilities({"city": p["city"], "day": day, **inputs}, [(low, up) for _, low, up in v6.ladder(board["markets"])])
        won = p["tickers"].index(next(r["ticker"] for r in outcomes[p["event"]] if r["result"] == "yes"))
        compared.append({**rows[p["event"], p["cutoff"]], "v5": -math.log(max(odds[won], cfg["registered"]["prob_floor"]))})

    def summary(part):
        found = v6.interval(cfg["registered"]["decision"], [date.fromisoformat(r["day"]) for r in part], [r["model"] - r["v5"] for r in part])
        return {"predictions": len(part), **{k: round(float(np.mean([r[k] for r in part])), 4) for k in ("market", "v5", "model")}, "model_minus_v5": found}
    result = {"note": "Exploratory: computed after v6 was scored.", "overall": summary(compared),
              "by_cutoff": {str(h): summary([r for r in compared if r["cutoff"] == h]) for h in (8, 11)},
              "by_city": {c: summary([r for r in compared if r["city"] == c]) for c in places}}
    (evidence / "against_v5.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result["overall"]), json.dumps(result["by_cutoff"]))
    print("cities where v6 beats v5:", sum(x["model"] < x["v5"] for x in result["by_city"].values()), "of", len(places))


if __name__ == "__main__":
    main()
