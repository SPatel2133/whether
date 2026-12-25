"""v6: a model of the day's high that blends fresh forecasts from several weather centres (docs/v6-preregistration.md).

As in v5, the high is the larger of two things: what has already been observed, and the peak still to come. What is new is what the
peak is built from: NOAA's hourly National Blend of Models (NBM), six global models, the hourly HRRR, five-minute station readings,
and each forecast's own recent misses at that station. Every input was public at the cutoff.
"""
import math
import re
from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta, timezone

import numpy as np
from scipy.optimize import minimize
from scipy.special import ndtr

GLOBAL_MODELS = {"ifs": "ecmwf_ifs", "aifs": "ecmwf_aifs025_single", "icon": "icon_global", "ukmo": "ukmo_global_deterministic_10km",
                 "gfs": "gfs_global", "arpege": "meteofrance_arpege_world025"}
FORECASTS = ("warmest", "day_high", *GLOBAL_MODELS, "hrrr")    # each one learns from its own recent misses
BUMPS = (-1, 0, 1, 2, 3)              # how far the official high can sit from the highest report so far, in degrees F
REPORT_DELAY = timedelta(minutes=5)   # public hourly reports arrived 3.4 to 4.3 minutes after the reading on 2026-12-23
FIVE_MINUTE_DELAY = timedelta(minutes=10)
HRRR_DELAY = timedelta(minutes=105)
MEMORY_DAYS, DECAY, PRIOR_DAYS = 25, 0.93, 4


# ---------------------------------------------------------------- inputs of one city-day

def parse_bulletin(text, run):
    """(valid times, row(name)) of one station's block in NOAA's NBH or NBS text. Columns are three wide, right-aligned under UTC."""
    lines = {line[1:4]: line for line in text.splitlines() if len(line) > 5}
    ends = [match.end() for match in re.finditer(r"\d\d", lines["UTC"])]
    times, moment = [], run
    for end in ends:
        moment += timedelta(hours=(int(lines["UTC"][end - 2:end]) - moment.hour) % 24 or 24)
        times.append(moment)

    def row(name):
        cells = [lines.get(name, "")[max(0, end - 3):end].strip() for end in ends]
        return [float(cell) if re.fullmatch(r"-?\d+", cell) else None for cell in cells]
    return times, row


def _between(items, start, end):
    times = [item[0] for item in items]
    return items[bisect_left(times, start):bisect_right(times, end)]


def highest(reports, start, end):
    """Highest temperature in [start, end], with the six-hour highs that lie inside it. Reports are nbm.parse_metar rows."""
    seen = _between(reports, start, end)
    six = [high for at, _, high in seen if high is not None and at - timedelta(hours=6, minutes=10) >= start]
    return max([temperature for _, temperature, _ in seen] + six) if seen else None


def day_inputs(cut, start, hourly, daily, reports, five_minute, fallback):
    """Inputs of one city-day at a cutoff, or None. `start` is midnight, standard time.

    `hourly` and `daily` are (run, text) of the newest NBH and NBS blocks posted before the cutoff. NBS drops the day's high once the
    day is under way; `fallback` is then (high, spread) from the last older run that had it."""
    end, evening = start + timedelta(days=1), datetime(start.year, start.month, start.day, tzinfo=timezone.utc) + timedelta(days=1)
    seen = _between(reports, start, cut - REPORT_DELAY)
    if not seen:
        return None
    asof, now, _ = seen[-1]
    times, row = parse_bulletin(hourly[1], hourly[0])
    ahead = [cell for cell in zip(times, row("TMP"), row("TSD"), row("SKY")) if cell[1] is not None and asof < cell[0] <= end]
    times, row = parse_bulletin(daily[1], daily[0])
    highs = {at: (high, spread) for at, high, spread in zip(times, row("TXN"), row("XND")) if high is not None}
    day_high, spread = highs.get(evening, fallback or (None, None))
    if day_high is None or not ahead:
        return None
    peak = max(ahead, key=lambda cell: cell[1])

    def earlier(least, most):
        past = [temperature for at, temperature, _ in seen if asof - timedelta(minutes=most) <= at < asof - timedelta(minutes=least)]
        return now - past[-1] if past else 0.0
    slope = ahead[1][1] - ahead[0][1] if len(ahead) > 1 else 0.0
    fine = _between(five_minute, start, cut - FIVE_MINUTE_DELAY)
    observed = highest(reports, start, cut - REPORT_DELAY)
    return {"cut": cut, "asof": asof, "end": end, "warmest": peak[1], "warmest_sd": max(peak[2] or 2.0, 1.0),
            "lead": (peak[0] - cut).total_seconds() / 3600, "sky": (peak[3] or 0) / 100, "day_high": day_high, "spread": max(spread or 2.0, 1.0),
            "off": now + slope * (ahead[0][0] - asof).total_seconds() / 3600 - ahead[0][1], "rise": earlier(40, 75), "rise3": earlier(160, 200),
            "observed": observed, "seen": int(round(observed)), "fraction": observed - round(observed),
            "five_max": (max(temperature for _, temperature, _ in fine) if fine else observed) - observed,
            "five_now": (fine[-1][1] if fine else now) - now}


def warmest_ahead(hours, temperatures, start, end):
    """Highest forecast in (start, end], or None."""
    ahead = [temperature for at, temperature in zip(hours, temperatures or []) if temperature is not None and start < at <= end]
    return max(ahead) if ahead else None


def self_correct(rows, observed):
    """Add each forecast's average miss over the past weeks, yesterday's miss, and how the other centres differ from NBM.

    `observed` maps (city, day) to the highest report of that finished day. Only days before the row's own day are read."""
    index = {(row["city"], row["cutoff"], row["day"]): row for row in rows}
    for row in rows:
        def miss(name, back):
            day = row["day"] - timedelta(days=back)
            then, high = index.get((row["city"], row["cutoff"], day)), observed.get((row["city"], day))
            return None if then is None or high is None or then.get(name) is None else high - max(then[name], then["observed"])
        for name in FORECASTS:
            total = weight = 0.0
            for back in range(1, MEMORY_DAYS + 1):
                error = miss(name, back)
                if error is not None and row.get(name) is not None:
                    total, weight = total + DECAY ** back * min(max(error, -8), 8), weight + DECAY ** back
            row[f"fix_{name}"] = total / (weight + PRIOR_DAYS * DECAY ** 5)
        row["yesterday"] = min(max(miss("warmest", 1) or 0.0, -6), 6)
        base = row["warmest"] + row["fix_warmest"]
        gaps = {name: row[name] + row[f"fix_{name}"] - base for name in (*GLOBAL_MODELS, "hrrr") if row.get(name) is not None}

        def average(names):
            found = [gaps[name] for name in names if name in gaps]
            return float(np.clip(np.mean(found), -6, 6)) if found else 0.0
        row["others"], row["european"], row["hrrr_gap"] = average(GLOBAL_MODELS), average(("ifs", "aifs")), average(("hrrr",))
        row["disagreement"] = float(np.std([0.0, *gaps.values()])) if len(gaps) >= 3 else 1.0
    return rows


# ---------------------------------------------------------------- the model

class BlendModel:
    """P(high) at one cutoff. City terms are fitted for the training cities and are zero anywhere else."""

    def __init__(self, cities, theta=None):
        self.cities, self.theta, self.names = list(cities), theta, None

    def _design(self, rows):
        def column(name, low=-math.inf, high=math.inf):
            return np.clip(np.array([row[name] for row in rows], float), low, high)
        city = {f"city_{code}": np.array([row["city"] == code for row in rows], float) for code in self.cities}
        season = 2 * np.pi * np.array([row["day"].timetuple().tm_yday for row in rows]) / 365.25
        ones, off, lead = np.ones(len(rows)), column("off", -8, 8), column("lead", 0)
        gap = column("day_high") - column("warmest")
        mean = {"intercept": ones, **city, "cos": np.cos(season), "sin": np.sin(season), "day_high_gap": gap, "off": off, "off_near": off / (1 + lead),
                "rise": column("rise", -6, 8), "rise3": column("rise3", -10, 15) / 3, "five_now": column("five_now", -4, 4), "sky": column("sky"),
                "fix": column("fix_warmest"), "fix_gap": column("fix_day_high") - column("fix_warmest"), "yesterday": column("yesterday") / 2,
                "others": column("others"), "european": column("european"), "hrrr": column("hrrr_gap")}
        width = {"intercept": ones, **city, "warmest_sd": np.log(column("warmest_sd")), "spread": np.log(column("spread")), "lead": np.log1p(lead),
                 "abs_off": np.abs(off) / 5, "abs_gap": np.abs(gap) / 3, "disagreement": column("disagreement") - 1}
        bump = {"intercept": ones, "five_max": column("five_max", -2, 3), "fraction": column("fraction")}
        names = [*(f"mean.{k}" for k in mean), *(f"log_width.{k}" for k in width), "wide_tail", *(f"bump.{k}.{b:+d}" for k in bump for b in BUMPS[1:])]
        if self.theta is not None and names != self.names:
            raise ValueError("the saved numbers belong to a different design")
        self.names = names
        return (column("warmest"), *(np.column_stack(list(part.values())) for part in (mean, width, bump)), column("seen").astype(int))

    def _cdf(self, degree, design, theta):
        """P(high <= degree): the peak still to come is a normal with a second, wider bell; nothing can end below what was seen."""
        warmest, mean, width, bump, seen = design
        m, w = mean.shape[1], width.shape[1]
        z = (degree + 0.5 - warmest - mean @ theta[:m]) / np.exp(width @ theta[m:m + w])
        wide = 0.25 / (1 + math.exp(-theta[m + w]))
        still_to_come = (1 - wide) * ndtr(z) + wide * ndtr(z / 2.5)
        scores = np.column_stack([np.zeros(len(seen)), bump @ theta[m + w + 1:].reshape(bump.shape[1], -1)])
        chances = np.exp(scores - scores.max(axis=1, keepdims=True))
        steps = np.column_stack([np.zeros(len(seen)), np.cumsum(chances, axis=1) / chances.sum(axis=1, keepdims=True)])
        return still_to_come * steps[np.arange(len(seen)), np.clip(degree - seen - BUMPS[0] + 1, 0, len(BUMPS))]

    def fit(self, rows, highs):
        """Maximum likelihood on official highs in whole degrees, with city terms pulled towards the shared ones."""
        design, highs = self._design(rows), np.asarray(highs)
        m, w, n = design[1].shape[1], design[2].shape[1], len(self.cities)

        def objective(theta):
            chance = self._cdf(highs, design, theta) - self._cdf(highs - 1, design, theta)
            shift, scale, sloped = theta[1:1 + n], theta[m + 1:m + 1 + n], theta[m + w + len(BUMPS):]
            return -np.log(np.maximum(chance, 1e-9)).sum() + shift @ shift + 2 * scale @ scale + 0.01 * theta @ theta + 0.3 * sloped @ sloped
        first = np.zeros(len(self.names))
        first[m], first[m + w], first[m + w + 1:m + w + len(BUMPS)] = math.log(1.8), -1.0, (3.0, 2.0, 0.0, -1.0)
        self.theta = minimize(objective, first, method="L-BFGS-B", options={"maxiter": 250}).x
        return self

    def bucket_probabilities(self, row, bounds):
        """P(low <= high <= up) for each (low, up) range of whole degrees. None is an open end."""
        design = self._design([row])

        def at_most(degree):
            return float(self._cdf(np.array([degree]), design, self.theta)[0])
        return [(1.0 if up is None else at_most(up)) - (0.0 if low is None else at_most(low - 1)) for low, up in bounds]

    def state(self):
        return {"cities": self.cities, "names": self.names, "theta": [float(value) for value in self.theta]}

    @classmethod
    def from_state(cls, state):
        model = cls(state["cities"], np.array(state["theta"]))
        model.names = list(state["names"])
        return model


def mixed(market, model, weights, floor):
    """The market's odds and the model's, multiplied together with fixed weights."""
    logs = weights[0] * np.log(np.maximum(market, floor)) + weights[1] * np.log(np.maximum(model, floor))
    odds = np.exp(logs - logs.max())
    odds = np.maximum(odds / odds.sum(), floor)
    return odds / odds.sum()
