"""Google's WeatherNext 3 as one more input of v7's weather model (docs/v9-preregistration.md). Everything else is v7's, unchanged.

The input is Google's forecast of the station temperature, the mean of 64 members, hour by hour, from the newest run that was already public.
"""
import math
from datetime import timedelta

import numpy as np

from . import edge

DELAY = timedelta(hours=7, minutes=45)    # Google's documented delay on Cloud Storage; since September 2026 the files were really there after 6.1 to 6.8 hours
FIRST_BACK, MEMORY_DAYS, HALF_LIFE, PRIOR_DAYS = 2, 45, 10, 2.0


def newest(cut, ready):
    """Start of the newest run that was public at `cut`, or None. `ready` holds the starts of all runs that exist."""
    hour = (cut - DELAY).replace(minute=0, second=0, microsecond=0)
    return next((hour - timedelta(hours=back) for back in range(30) if hour - timedelta(hours=back) in ready), None)


def warmest_ahead(start, hourly, cut, end):
    """Highest forecast from the cutoff to the end of the day. The first of the hourly values belongs to one hour after the start of the run."""
    ahead = [value for i, value in enumerate(hourly, 1) if cut <= start + timedelta(hours=i) <= end]
    return max(ahead) if ahead and not any(math.isnan(value) for value in ahead) else None


def add_google(rows, runs, observed):
    """Add `google`: Google's high after correcting its own recent misses in that city and at that hour, minus NBM's corrected high.

    `runs` maps (city, day, cutoff) to (start, hourly values). `observed` maps (city, day) to the highest report of a finished day; only days at least two before the row's own are read."""
    highs = {}
    for row in rows:
        found = runs.get((row["city"], row["day"], row["cutoff"]))
        highs[row["city"], row["day"], row["cutoff"]] = found and warmest_ahead(*found, row["cut"], row["end"])
    for row in rows:
        high, total, weight = highs[row["city"], row["day"], row["cutoff"]], 0.0, 0.0
        for back in range(FIRST_BACK, MEMORY_DAYS + 1):
            day = row["day"] - timedelta(days=back)
            then, seen = highs.get((row["city"], day, row["cutoff"])), observed.get((row["city"], day))
            if then is not None and seen is not None:
                share = 0.5 ** (back / HALF_LIFE)
                total, weight = total + share * (seen - then), weight + share
        row["google"] = row["others"] if high is None else float(np.clip(high + total / (weight + PRIOR_DAYS) - row["warmest"] - row["fix_warmest"], -8, 8))
    return rows


class GooglePeakModel(edge.PeakModel):
    """v7's weather model with one more column."""

    @staticmethod
    def inputs(rows):
        warmest, seen, mean, width, bump = edge.PeakModel.inputs(rows)
        return warmest, seen, np.column_stack([mean, [row["google"] for row in rows]]), width, bump


def predict_week(past, week, peak, blocks=6, gap=3):
    """edge.predict_week with a choice of weather model: (final odds, model odds) for the rows of one week. `past` holds the rows it may learn from."""
    def fitted(rows):
        return peak().fit(peak.inputs(rows), [row["low"] for row in rows], [row["up"] for row in rows])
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
            blind.append(fitted(rest).odds(peak.inputs(held), [row["bounds"] for row in held]))
    use = [i for i, row in enumerate(known) if row["ifs"] is not None]
    lean = edge.Lean().fit(edge.Lean.inputs([known[i] for i in use], np.vstack(blind)[use]), np.array([known[i]["win"] for i in use]))
    model = fitted(past).odds(peak.inputs(week), [row["bounds"] for row in week])
    return lean.odds(edge.Lean.inputs(week, model)), edge.scaled(model)
