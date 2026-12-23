"""A model of the day's high built on the National Blend of Models, NBM (docs/v5-preregistration.md).

The high is the larger of two things: what has already been observed, and the peak still to come. The peak is a normal
distribution around NBM's own forecast of the high, shifted by how the day has compared with the forecast so far, and as
wide as NBM's own spread suggests. Every input is known at the cutoff: a forecast counts only some hours after its issue
time, and an observation only some minutes after it was made.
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

from .weather import lst_day_bounds

TENTHS = re.compile(r"\bT([01])(\d{3})[01]\d{3}\b")         # temperature to a tenth of a degree C, in the remarks
SIX_HOUR_HIGH = re.compile(r"\s1([01])(\d{3})\b")           # highest temperature of the past six hours, in the remarks
WHOLE = re.compile(r"\s(M?\d\d)/(?:M?\d\d)?\s")             # whole degrees C, in the body
OLDEST_RUN = timedelta(hours=30)
BUMPS = (-1, 0, 1, 2)    # how far the official high can sit from the highest report so far, in degrees F


def _utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def _fahrenheit(sign, tenths):
    return (-1 if sign == "1" else 1) * int(tenths) / 10 * 9 / 5 + 32


def parse_nbs(text):
    """{issue time: {valid time: (temperature, high of the day, its spread)}} from the IEM archive's CSV of model NBS."""
    runs = {}
    for row in csv.DictReader(io.StringIO(text)):
        runs.setdefault(_utc(row["runtime"]), {})[_utc(row["ftime"])] = tuple(
            float(row[key]) if row[key] else None for key in ("tmp", "txn", "xnd"))
    return runs


def parse_metar(text):
    """[(time, temperature, highest of the past six hours or None)] in F from the IEM archive's CSV of raw reports."""
    reports = set()
    for row in csv.DictReader(io.StringIO(text)):
        report = row["metar"]
        remarks = report.split("RMK", 1)[1] if "RMK" in report else ""
        exact, whole, six = TENTHS.search(remarks), WHOLE.search(report), SIX_HOUR_HIGH.search(remarks)
        if exact:
            temperature = _fahrenheit(*exact.groups())
        elif whole:
            temperature = float(whole[1].replace("M", "-")) * 9 / 5 + 32
        else:
            continue
        reports.add((_utc(row["valid"]), temperature, _fahrenheit(*six.groups()) if six else None))
    return sorted(reports, key=lambda report: (report[0], report[1]))


class Station:
    """One station's forecasts and reports, in time order."""

    def __init__(self, runs, reports):
        self.runs, self.issued = runs, sorted(runs)
        self.reports, self.times = reports, [report[0] for report in reports]


def _at(temps, moment):
    """Forecast temperature at a moment, interpolated between the forecast's three-hour steps."""
    steps = sorted(temps)
    i = bisect_right(steps, moment)
    if i == 0 or i == len(steps):
        return temps[steps[0 if i == 0 else -1]]
    before, after = steps[i - 1], steps[i]
    return temps[before] + (temps[after] - temps[before]) * ((moment - before) / (after - before))


def day_inputs(station, day, cutoff, tz, lag_h, latency_min):
    """(what the model needs for one day, None), or (None, why it cannot be had). Uses nothing from after the cutoff."""
    start = lst_day_bounds(day, tz)[0]
    high_at = datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(days=1)    # NBM files the high here
    newest = bisect_right(station.issued, cutoff - timedelta(hours=lag_h)) - 1
    path = source = None
    for i in range(newest, -1, -1):
        if station.issued[i] < cutoff - OLDEST_RUN:
            break
        run = station.runs[station.issued[i]]
        if path is None and sum(step[0] is not None for step in run.values()) >= 3:
            path = i          # the newest run with temperatures
        if run.get(high_at, (None, None))[1] is not None:
            source = run      # the newest run with the day's high, which can be an older one
            break
    if source is None or path is None:
        return None, "forecast_unavailable"
    seen = station.reports[bisect_left(station.times, start):bisect_right(station.times, cutoff - timedelta(minutes=latency_min))]
    if not seen:
        return None, "observations_unavailable"

    temps = {}
    for i in (path - 1, path):    # the newest run can start after now, so the one before it fills in the hours up to there
        if i >= 0:
            temps.update({valid: step[0] for valid, step in station.runs[station.issued[i]].items() if step[0] is not None})
    now, temperature, _ = seen[-1]
    expected = _at(temps, now)
    ahead = max([temps[valid] for valid in temps if now < valid <= high_at + timedelta(hours=3)], default=expected)
    an_hour_ago = [t for moment, t, _ in seen if now - timedelta(minutes=75) <= moment < now - timedelta(minutes=40)]
    six_hour = [high for moment, _, high in seen if high is not None and moment - timedelta(hours=6, minutes=10) >= start]
    _, high, spread = source[high_at]
    return {"high": high, "spread": max(spread or 2.0, 1.0), "off": temperature - expected,
            "rise": temperature - an_hour_ago[-1] if an_hour_ago else 0.0, "gap": high - ahead,
            "seen": int(round(max([t for _, t, _ in seen] + six_hour))),
            "age_h": (cutoff - station.issued[path]).total_seconds() / 3600}, None


class HighModel:
    """P(high) for one cutoff. Rows are day_inputs() plus `city` and `day`."""

    def __init__(self, cities, theta=None, days=0, loss=None):
        self.cities, self.theta, self.days, self.loss = list(cities), theta, days, loss
        self.mean = ["intercept", *self.cities, "cos", "sin", "off", "rise", "gap"]
        self.width = ["intercept", *self.cities, "log_spread", "abs_off"]

    def _design(self, rows):
        def column(key):
            return np.array([row[key] for row in rows], float)
        ones = np.ones(len(rows))
        city = [np.array([row["city"] == code for row in rows], float) for code in self.cities]
        season = 2 * np.pi * np.array([row["day"].timetuple().tm_yday for row in rows]) / 365.25
        mean = np.column_stack([ones, *city, np.cos(season), np.sin(season), column("off"), column("rise"), column("gap")])
        width = np.column_stack([ones, *city, np.log(column("spread")), np.abs(column("off")) / 5])
        return column("high"), mean, width, column("seen").astype(int)

    def _cdf(self, degree, design, theta):
        """P(high <= degree). A second, wider bell keeps surprises possible, and nothing can end below what was seen."""
        high, mean, width, seen = design
        m, w = mean.shape[1], width.shape[1]
        z = (degree + 0.5 - high - mean @ theta[:m]) / np.exp(width @ theta[m:m + w])
        wide = 0.25 / (1 + math.exp(-theta[m + w]))
        still_to_come = (1 - wide) * ndtr(z) + wide * ndtr(z / 2.5)
        bump = np.exp(np.concatenate([[0.0], theta[m + w + 1:]]))
        observed = np.concatenate([[0.0], np.cumsum(bump / bump.sum())])
        return still_to_come * observed[np.clip(degree - seen - BUMPS[0] + 1, 0, len(BUMPS))]

    def _probability(self, degree, design, theta):
        return self._cdf(degree, design, theta) - self._cdf(degree - 1, design, theta)

    def fit(self, rows, highs):
        """Maximum likelihood on official highs in whole degrees, with city terms pulled towards the shared ones."""
        design, highs = self._design(rows), np.asarray(highs)
        m, w = len(self.mean), len(self.width)
        cities = slice(1, 1 + len(self.cities))

        def objective(theta):
            loss = -np.log(np.maximum(self._probability(highs, design, theta), 1e-9)).sum()
            shift, scale = theta[:m][cities], theta[m:m + w][cities]
            return loss + shift @ shift + 2 * scale @ scale + 0.01 * theta @ theta

        first = np.zeros(m + w + len(BUMPS))
        first[m], first[m + w], first[m + w + 1:] = math.log(2.3), -1.0, (3.0, 2.0, 0.0)
        found = minimize(objective, first, method="L-BFGS-B", options={"maxiter": 400})
        self.theta, self.days, self.loss = found.x, len(rows), float(found.fun)
        return self

    def loss_per_day(self, rows, highs, floor=1e-4):
        """-ln P(official high) per day, in whole degrees."""
        return -np.log(np.maximum(self._probability(np.asarray(highs), self._design(rows), self.theta), floor))

    def bucket_probabilities(self, row, bounds):
        """P(low <= high <= up) for each (low, up) range of whole degrees. None is an open end."""
        design = self._design([row])

        def at_most(degree):
            return float(self._cdf(np.array([degree]), design, self.theta)[0])
        return [(1.0 if up is None else at_most(up)) - (0.0 if low is None else at_most(low - 1)) for low, up in bounds]

    def _names(self):
        return [*(f"mean.{name}" for name in self.mean), *(f"log_width.{name}" for name in self.width), "wide_tail",
                *(f"bump.{bump:+d}" for bump in BUMPS[1:])]

    def state(self):
        return {"cities": self.cities, "days": self.days, "loss": self.loss,
                "theta": {name: float(value) for name, value in zip(self._names(), self.theta, strict=True)}}

    @classmethod
    def from_state(cls, state):
        model = cls(state["cities"], days=state["days"], loss=state["loss"])
        model.theta = np.array([state["theta"][name] for name in model._names()])    # by name: a saved file sorts its keys
        return model
