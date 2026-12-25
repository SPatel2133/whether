"""Data for the playable demo (docs/demo/index.html), from v9's committed evidence only.

days.json holds the odds of every 08:00 board and no result. results.json holds the winning range of each, and the page asks for it only when a visitor
clicks Reveal. The winner is worked out from the committed scores: it is the one range whose odds give every score of that line.
"""
import argparse
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence" / "v9-google"
SETS = ("market", "model_now", "model_google", "final_now", "final_google", "past_only_now", "past_only_google")


def lines(name):
    return [json.loads(text) for text in (EVIDENCE / name).read_text(encoding="utf-8").splitlines()]


def lowest(tickers):
    """First degree of the second range. The six ranges are: below it, four of two degrees each, and everything above."""
    middle = [float(re.search(r"-B([\d.]+)$", ticker).group(1)) for ticker in tickers[1:5]]
    assert [b - a for a, b in zip(middle, middle[1:])] == [2, 2, 2] and "-T" in tickers[0] and "-T" in tickers[5]
    return int(middle[0] - 0.5)


def winner(prediction, scores):
    fits = [i for i in range(6) if all(abs(-math.log(max(prediction[key][i], 1e-4)) - scores[key]) < 2e-5 for key in SETS)]
    assert len(fits) == 1, prediction["event"]
    return fits[0]


def build():
    scores = {(row["event"], row["cutoff"]): row for row in lines("evaluation_rows.jsonl")}
    days, results = [], {}
    for p in lines("predictions.jsonl"):
        if p["cutoff"] == 8:
            key = f"{p['city']}-{p['day']}"
            days.append({"city": p["city"], "day": p["day"], "low": lowest(p["tickers"]),
                         **{name: [round(x, 3) for x in p[key_]] for name, key_ in (("market", "market"), ("weather", "model_google"), ("whether", "final_google"))}})
            results[key] = winner(p, scores[p["event"], 8])
    days.sort(key=lambda d: (d["city"], d["day"]))
    return days, dict(sorted(results.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "demo" / "data")
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    days, results = build()
    (out / "days.json").write_text(json.dumps(days, separators=(",", ":")) + "\n", encoding="utf-8")
    (out / "results.json").write_text(json.dumps(results, separators=(",", ":")) + "\n", encoding="utf-8")
    print(len(days), "boards")


if __name__ == "__main__":
    main()
