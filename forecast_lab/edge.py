"""v7: learn how far to lean away from the market's odds (docs/v7-preregistration.md).

Two steps, both refitted every week on earlier days only:
1. PeakModel, v6's shape of the day's high with exact gradients and more inputs, trained on the range the high fell in.
2. Lean: odds ~ market^a * (model / market)^b * exp(shift * t + stretch * (t^2 - 1)), where t is a range's place against the market's centre.
"""
import csv
import io
import math
import re
from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta, timezone

import numpy as np
from scipy.optimize import minimize
from scipy.special import ndtr

from . import blend

CENTRES = (*blend.GLOBAL_MODELS, "hrrr")
# 06Z runs: hours from the run to when it counts. Open-Meteo's own times on 2026-12-24 were 5.5, 4.0, 4.0, 4.5, 5.6, 6.1 and 6.4.
EARLY = {"icon": ("icon_global", 5.8), "arpege": ("meteofrance_arpege_world025", 4.5), "rdps": ("gem_regional", 4.5), "hrdps": ("gem_hrdps_continental", 5.0),
         "aifs": ("ecmwf_aifs025_single", 6.2), "ifs": ("ecmwf_ifs", 6.4), "gfs": ("gfs_global", 6.8)}
FRESH = (*(f"early_{name}" for name in EARLY), "nbp")
FLOOR = 1e-4
CLOUD = {"FEW": 0.2, "SCT": 0.45, "BKN": 0.75, "OVC": 1.0, "VV": 1.0}


# ---------------------------------------------------------------- inputs

def parse_station(text):
    """[(time, temperature, dewpoint, wind speed, wind from, cloud)] from the IEM archive's CSV of raw reports."""
    found = {}
    for line in csv.DictReader(io.StringIO(text)):
        report = line["metar"]
        exact = re.search(r"\bT([01])(\d{3})([01])(\d{3})\b", report)
        if not exact:
            continue
        wind = re.search(r"\b(\d{3}|VRB)(\d\d\d?)(?:G\d+)?KT\b", report)
        cloud = max([CLOUD[kind] for kind in re.findall(r"\b(FEW|SCT|BKN|OVC|VV)\d{3}", report)] or [0.0])
        warm, dew = ((-1) ** int(exact[i]) * int(exact[i + 1]) * 0.18 + 32 for i in (1, 3))
        found[datetime.fromisoformat(line["valid"]).replace(tzinfo=timezone.utc)] = (
            warm, dew, float(wind[2]) if wind else 0.0, 0.0 if not wind or wind[1] == "VRB" else float(wind[1]), cloud)
    return sorted((at, *values) for at, values in found.items())


def _at(hours, values, moment):
    i = bisect_right(hours, moment) - 1
    if i < 0 or i + 1 >= len(hours) or values[i] is None or values[i + 1] is None:
        return None
    part = (moment - hours[i]).total_seconds() / 3600
    return values[i] * (1 - part) + values[i + 1] * part


def _flow(degrees, speed):
    return math.cos(math.radians(degrees)) * speed / 10, math.sin(math.radians(degrees)) * speed / 10


def median_range(text):
    """(median, 10-90% width) of the first evening's high in one station's NBP block, or None."""
    lines = {line[1:7].strip(): line for line in text.splitlines() if len(line) > 8}
    hours = list(re.finditer(r"\d+", next((line for name, line in lines.items() if name.startswith("UTC")), "")))
    evening = next((match.end() for match in hours if int(match[0]) == 0), None)
    if evening is None:
        return None
    cells = [lines.get(name, "")[max(0, evening - 4):evening].strip() for name in ("TXNP1", "TXNP5", "TXNP9")]
    if not all(re.fullmatch(r"-?\d+", cell) for cell in cells):
        return None
    low, middle, high = map(float, cells)
    return middle, max(high - low, 1.0)


def enrich(row, station, hourly, runs, early, percentiles):
    """Add to a v6 row what else was known at its cutoff. Everything read is at or before the row's last counted report, or already published.

    `runs` maps a centre to (hours, temperatures) of the run v6 used, `early` a name to the same for the 06Z run,
    `hourly` is (run, text) of the NBH block and `percentiles` a (median, width) of NBP or None."""
    times = [report[0] for report in station]
    seen = station[bisect_left(times, row["end"] - timedelta(days=1)):bisect_right(times, row["asof"])]
    out = dict(row, today={}, latest={})
    for name, (hours, values) in runs.items():
        errors = [report[1] - forecast for report in seen if report[0] >= row["asof"] - timedelta(hours=4)
                  and (forecast := _at(hours, values, report[0])) is not None]
        if errors:
            out["today"][name], out["latest"][name] = float(np.mean(errors)), float(errors[-1])
    _, warm, dew, wind, origin, _ = seen[-1] if seen else (None, row["observed"], row["observed"] - 15, 5.0, 0.0, 0.3)
    out["south"], out["west"] = _flow(origin, min(wind, 20))
    out |= {"dry": warm - dew, "wind": wind, "cloud": float(np.mean([report[5] for report in seen[-4:]])) if seen else 0.3}
    valid, cells = blend.parse_bulletin(hourly[1], hourly[0])

    def ahead(name):
        return [value for at, value in zip(valid, cells(name)) if value is not None and 0 <= (at - row["cut"]).total_seconds() / 3600 <= 9 and at <= row["end"]]

    def average(values, default):
        return float(np.mean(values)) if values else default
    speed, origins = average(ahead("WSP"), 7), ahead("WDR")
    out |= {"next_cloud": average(ahead("SKY"), 40) / 100, "next_rain": max(ahead("P01") or [0]) / 100, "next_wind": speed,
            "next_dry": average([a - b for a, b in zip(ahead("TMP"), ahead("DPT"))], 15),
            "next_south": average([math.cos(math.radians(10 * v)) for v in origins], 0) * speed / 10,
            "next_west": average([math.sin(math.radians(10 * v)) for v in origins], 0) * speed / 10,
            "warm_hours": sum(value >= row["warmest"] - 1 for at, value in zip(valid, cells("TMP")) if value is not None and row["cut"] <= at <= row["end"])}
    six = (row["end"] - timedelta(hours=12)).replace(hour=6, minute=0)
    for name, (_, delay) in EARLY.items():
        known = early.get(name) if row["cut"] - six >= timedelta(hours=delay) else None
        out[f"early_{name}"] = blend.warmest_ahead(*known, row["asof"], row["end"]) if known else None
    out["nbp"], out["nbp_width"] = percentiles or (None, None)
    return out


def compare(rows, observed):
    """Second pass over all rows: subtract what is usual for a station and hour. Only earlier days are read."""
    index = {(row["city"], row["cutoff"], row["day"]): row for row in rows}
    for row in rows:
        earlier = [(back, index.get((row["city"], row["cutoff"], row["day"] - timedelta(days=back)))) for back in range(1, blend.MEMORY_DAYS + 1)]
        earlier = [(blend.DECAY ** back, row["day"] - timedelta(days=back), then) for back, then in earlier if then is not None]
        for source in ("today", "latest"):
            for name in CENTRES:
                usual = [(weight, then[source][name]) for weight, _, then in earlier if name in then[source]]
                usual = sum(w * x for w, x in usual) / (sum(w for w, _ in usual) + 1.5)
                row[f"{source}_{name}"] = float(np.clip(row[source][name] - usual, -8, 8)) if name in row[source] else 0.0
        yesterday = index.get((row["city"], row["cutoff"], row["day"] - timedelta(days=1)))
        row["change"] = float(np.clip(row["warmest"] - yesterday["warmest"], -25, 25)) / 10 if yesterday else 0.0
        base, known = row["warmest"] + row["fix_warmest"], []
        for name in FRESH:
            misses = [(weight, float(np.clip(observed[row["city"], day] - max(then[name], then["observed"]), -8, 8)))
                      for weight, day, then in earlier if then[name] is not None and observed.get((row["city"], day)) is not None]
            fix = sum(w * x for w, x in misses) / (sum(w for w, _ in misses) + blend.PRIOR_DAYS * blend.DECAY ** 5)
            row[f"gap_{name}"] = float(np.clip(row[name] + fix - base, -6, 6)) if row[name] is not None else None
            known += [row[f"gap_{name}"]] if row[name] is not None else []
        middle = float(np.mean(known)) if known else row["others"]
        for name in FRESH:
            row[f"gap_{name}"] = middle if row[f"gap_{name}"] is None else row[f"gap_{name}"]
        row["fresh"] = float(np.mean([row[f"gap_{name}"] for name in FRESH]))
    return rows


# ---------------------------------------------------------------- step 1

class PeakModel:
    """P(high <= degree). The high is the larger of what was seen, with a small bump, and a peak still to come."""

    def __init__(self, ridge=2.0):
        self.ridge = ridge

    @staticmethod
    def inputs(rows):
        def column(name, low=-1e9, high=1e9):
            return np.clip(np.array([row[name] for row in rows], float), low, high)
        ones = np.ones(len(rows))
        season = 2 * np.pi * np.array([row["day"].timetuple().tm_yday for row in rows]) / 365.25
        off, lead, base = column("off", -8, 8), column("lead", 0), column("warmest") + column("fix_warmest")
        near, latest = 1 / (1 + lead), np.mean([column(f"latest_{name}") for name in blend.GLOBAL_MODELS], axis=0)
        gap = column("day_high") - column("warmest")
        centres = {name: np.array([np.clip(row[name] + row[f"fix_{name}"] - b, -6, 6) if row.get(name) is not None else row["others"]
                                   for row, b in zip(rows, base)]) for name in blend.GLOBAL_MODELS}
        next_cloud, cloud = column("next_cloud"), column("cloud")
        next_dry, next_wind = column("next_dry", 0, 50) / 20, column("next_wind", 0, 25) / 10
        mean = [ones, gap, off, off * near, column("rise", -6, 8), column("rise3", -10, 15) / 3, column("five_now", -4, 4), column("sky"), column("fix_warmest"),
                column("fix_day_high") - column("fix_warmest"), column("yesterday") / 2, column("hrrr_gap"), np.cos(season), np.sin(season), *centres.values(),
                *(column(f"today_{name}") for name in CENTRES), *(column(f"latest_{name}") for name in CENTRES), latest * near, column("latest_hrrr") * near,
                column("south"), column("west"), cloud, next_cloud, column("next_rain"), column("next_south"), column("next_west"), column("dry", 0, 50) / 20, next_dry,
                column("wind", 0, 25) / 10, next_wind, column("change"), cloud - next_cloud, *(column(f"gap_{name}") for name in FRESH)]
        width = [ones, np.log(column("warmest_sd")), np.log(column("spread")), np.log1p(lead), np.abs(off) / 5, np.abs(gap) / 3, column("disagreement") - 1,
                 np.cos(season), np.sin(season), next_cloud, column("next_rain"), cloud, next_dry, next_wind, column("warm_hours", 0, 8) / 4,
                 np.std([column(f"today_{name}") for name in CENTRES], axis=0), np.abs(column("latest_hrrr")) / 3, np.abs(column("change")),
                 np.log(np.array([row["nbp_width"] or 5.0 for row in rows]) / 5)]
        bump = [ones, column("five_max", -2, 3), column("fraction")]
        return column("warmest"), column("seen").astype(int), *(np.column_stack(part) for part in (mean, width, bump))

    @staticmethod
    def _cdf(degree, inputs, theta, slopes=False):
        warmest, seen, mean, width, bump = inputs
        m, w, n = mean.shape[1], width.shape[1], len(seen)
        size = np.exp(width @ theta[m:m + w])
        z = (degree + 0.5 - warmest - mean @ theta[:m]) / size
        share = 1 / (1 + math.exp(-theta[m + w]))
        q, narrow, broad = 0.25 * share, ndtr(z), ndtr(z / 2.5)
        peak = (1 - q) * narrow + q * broad
        scores = np.column_stack([np.zeros(n), bump @ theta[m + w + 1:].reshape(3, -1)])
        chance = np.exp(scores - scores.max(axis=1, keepdims=True))
        chance /= chance.sum(axis=1, keepdims=True)
        inside = np.arange(len(blend.BUMPS)) < np.clip(degree - seen - blend.BUMPS[0] + 1, 0, len(blend.BUMPS))[:, None]
        step = (chance * inside).sum(axis=1)
        if not slopes:
            return peak * step
        density = ((1 - q) * np.exp(-z * z / 2) + q * np.exp(-z * z / 12.5) / 2.5) / math.sqrt(2 * math.pi) * step
        return peak * step, (-density / size, -density * z, step * (broad - narrow) * 0.25 * share * (1 - share),
                             peak[:, None] * chance[:, 1:] * (inside[:, 1:] - step[:, None]))

    def fit(self, inputs, low, high):
        """Maximum likelihood of low <= high of the day <= high, whole degrees, None for an open end."""
        _, _, mean, width, bump = inputs
        m, w, k = mean.shape[1], width.shape[1], len(blend.BUMPS) - 1
        closed = [np.array([x is not None for x in side], float) for side in (low, high)]
        edges = [np.array([0 if x is None else x - 1 for x in low]), np.array([0 if x is None else x for x in high])]
        brake = np.concatenate([np.full(m + w + 1 + k, self.ridge), np.full(2 * k, 0.3)])

        def objective(theta):
            (below, a), (upto, b) = (self._cdf(edge, inputs, theta, True) for edge in edges)
            chance = np.where(closed[1] > 0, upto, 1.0) - below * closed[0]
            pull = -np.where(chance > 1e-9, 1 / np.maximum(chance, 1e-9), 0.0)
            pieces = [pull * (y * closed[1] - x * closed[0]) if x.ndim == 1 else pull[:, None] * (y * closed[1][:, None] - x * closed[0][:, None])
                      for x, y in zip(a, b)]
            gradient = np.concatenate([mean.T @ pieces[0], width.T @ pieces[1], [pieces[2].sum()], (bump.T @ pieces[3]).ravel()])
            return -np.log(np.maximum(chance, 1e-9)).sum() + brake @ theta ** 2, gradient + 2 * brake * theta
        first = np.zeros(m + w + 1 + 3 * k)
        first[m], first[m + w], first[m + w + 1:m + w + 1 + k] = math.log(1.8), -1.0, (3.0, 2.0, 0.0, -1.0)
        self.theta = minimize(objective, first, jac=True, method="L-BFGS-B", options={"maxiter": 300}).x
        return self

    def odds(self, inputs, bounds):
        """One line of odds per row. Every board has the same number of ranges, the outer two open."""
        steps = [np.zeros(len(bounds)), *(self._cdf(np.array([b[i][0] - 1 for b in bounds]), inputs, self.theta) for i in range(1, len(bounds[0]))),
                 np.ones(len(bounds))]
        return np.maximum(np.diff(np.column_stack(steps), axis=1), FLOOR)


# ---------------------------------------------------------------- step 2

def scaled(odds, floor=FLOOR):
    odds = np.maximum(np.asarray(odds, float), floor)
    return odds / odds.sum(axis=1, keepdims=True)


class Lean:
    """A few numbers that say how far, and in which direction, to move the market's odds."""

    def __init__(self, brake=30.0):
        self.brake = brake

    @staticmethod
    def inputs(rows, model):
        market = scaled([row["market"] for row in rows])
        middle = np.array([[b[0][1] - 0.5, *((low + up) / 2 for low, up in b[1:-1]), b[-1][0] + 0.5] for b in (row["bounds"] for row in rows)])
        centre = (market * middle).sum(axis=1)
        size = np.sqrt((market * (middle - centre[:, None]) ** 2).sum(axis=1) + 0.5)
        base, seen = np.array([row["warmest"] + row["fix_warmest"] for row in rows]), np.array([row["observed"] for row in rows])
        views = [base, *(base + np.array([row[name] for row in rows]) for name in ("others", "hrrr_gap", "fresh", "gap_nbp"))]
        views = np.column_stack([np.clip((np.maximum(view, seen) - centre) / size, -3, 3) for view in views])
        ours, theirs = scaled(model, 1e-3), np.maximum(market, 1e-3)
        return np.log(market), np.log(ours) - np.log(theirs), (middle - centre[:, None]) / size[:, None], views, np.column_stack([np.ones(len(rows)), np.log(size)])

    @staticmethod
    def _odds(inputs, theta):
        market, against, place, views, shape = inputs
        n = views.shape[1]
        logs = theta[0] * market + theta[1] * against + (views @ theta[2:2 + n])[:, None] * place + (shape @ theta[2 + n:])[:, None] * (place ** 2 - 1)
        odds = np.exp(logs - logs.max(axis=1, keepdims=True))
        return odds / odds.sum(axis=1, keepdims=True)

    def fit(self, inputs, winners):
        market, against, place, views, shape = inputs
        line, first = np.arange(len(winners)), np.zeros(2 + views.shape[1] + shape.shape[1])
        first[0] = 1.0
        ease = np.ones(len(first))
        ease[1] = 0.5

        def objective(theta):
            odds, away = self._odds(inputs, theta), (theta - first) * ease
            wrong = odds.copy()
            wrong[line, winners] -= 1
            gradient = np.concatenate([[(wrong * market).sum(), (wrong * against).sum()], views.T @ (wrong * place).sum(axis=1),
                                       shape.T @ (wrong * (place ** 2 - 1)).sum(axis=1)])
            return -np.log(odds[line, winners]).sum() + self.brake * away @ away, gradient + 2 * self.brake * away * ease
        self.theta = minimize(objective, first, jac=True, method="L-BFGS-B").x
        return self

    def odds(self, inputs):
        return scaled(self._odds(inputs, self.theta))


# ---------------------------------------------------------------- week by week

def predict_week(past, week, blocks=6, gap=3):
    """(final odds, model odds) for the rows of one week, from settled earlier rows only.

    The lean must learn from odds the model gave blind, so the past is cut into blocks and each block is predicted by a model fitted on the others."""
    def fitted(rows):
        return PeakModel().fit(PeakModel.inputs(rows), [row["low"] for row in rows], [row["up"] for row in rows])
    boards = [row for row in past if "market" in row]
    days = np.array([row["day"].toordinal() for row in boards])
    edges = np.quantile(days, np.linspace(0, 1, blocks + 1)).astype(int)
    edges[0], edges[-1] = min(row["day"].toordinal() for row in past), max(days) + 1
    known, blind = [], []
    for start, end in zip(edges, edges[1:]):
        held = [row for row in boards if start <= row["day"].toordinal() < end]
        rest = [row for row in past if row["day"].toordinal() < start - gap or row["day"].toordinal() >= end + gap]
        if held:
            known += held
            blind.append(fitted(rest).odds(PeakModel.inputs(held), [row["bounds"] for row in held]))
    use = [i for i, row in enumerate(known) if row["ifs"] is not None]
    lean = Lean().fit(Lean.inputs([known[i] for i in use], np.vstack(blind)[use]), np.array([known[i]["win"] for i in use]))
    model = fitted(past).odds(PeakModel.inputs(week), [row["bounds"] for row in week])
    return lean.odds(Lean.inputs(week, model)), scaled(model)
