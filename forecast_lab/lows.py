"""Daily lows for v8 (docs/v8-preregistration.md), written as if they were highs.

The sign of every temperature is flipped, so the day's low becomes its high and v7's two steps (edge.PeakModel and edge.Lean) run unchanged.
A decision can fall on the evening before the day it is about. Everything read was public at the decision.
"""
import math
import re
from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta, timezone

import numpy as np

from . import blend, edge

# Hours from a run to when it counts. Open-Meteo's own times on 2026-12-24 were 0.2 to 0.6 hours shorter.
DELAYS = {"ifs": ("ecmwf_ifs", 6.4), "aifs": ("ecmwf_aifs025_single", 6.2), "icon": ("icon_global", 5.8), "ukmo": ("ukmo_global_deterministic_10km", 7.3),
          "gfs": ("gfs_global", 6.8), "arpege": ("meteofrance_arpege_world025", 4.5), "hrrr": ("ncep_hrrr_conus", 1.75), "rdps": ("gem_regional", 4.5),
          "hrdps": ("gem_hrdps_continental", 5.0)}
NOTHING_SEEN = -150.0    # far below any flipped temperature: the day has not begun


def percentiles(text):
    """[10%, median, 90%] of the first morning's low in one station's NBP block, or None."""
    lines = {line[1:7].strip(): line for line in text.splitlines() if len(line) > 8}
    morning = next((match.end() for match in re.finditer(r"\d+", lines.get("UTC", "")) if int(match[0]) == 12), None)
    cells = [lines.get(name, "")[max(0, (morning or 0) - 4):morning].strip() for name in ("TXNP1", "TXNP5", "TXNP9")]
    return [float(cell) for cell in cells] if morning and all(re.fullmatch(r"-?\d+", cell) for cell in cells) else None


def flipped(values):
    return [None if value is None else -value for value in values]


def day_row(cut, start, station, five_minute, hourly, daily, table, runs):
    """One city-day at one decision, or None. `start` is midnight, standard time.

    `station` is edge.parse_station's list and `five_minute` [(time, temperature)]; `hourly` and `daily` are (run, text) of NBH and NBS, `table` is
    percentiles() or None, `runs` maps a centre to its runs, newest first: [(run, hours, temperatures)]."""
    end, times = start + timedelta(days=1), [report[0] for report in station]
    last = bisect_right(times, cut - blend.REPORT_DELAY)
    if last < 4 or cut - times[last - 1] > timedelta(hours=3):
        return None
    asof, now = times[last - 1], -station[last - 1][1]
    valid, cells = blend.parse_bulletin(hourly[1], hourly[0])
    later, daily_cells = blend.parse_bulletin(daily[1], daily[0])

    def steps(moments, row, after):
        return [(at, -warm, sd, sky) for at, warm, sd, sky in zip(moments, row("TMP"), row("TSD"), row("SKY")) if warm is not None and at > after]
    path = steps(valid, cells, asof)
    path += steps(later, daily_cells, path[-1][0] if path else asof)    # three-hourly steps where the hourly ones end
    ahead = [step for step in path if max(asof, start) <= step[0] <= end]
    if not ahead:
        return None
    dawn = datetime(start.year, start.month, start.day, 12, tzinfo=timezone.utc)
    official = {at: (low, sd) for at, low, sd in zip(later, daily_cells("TXN"), daily_cells("XND")) if low is not None}.get(dawn)
    if official is None:    # NBS drops the night's low once the night is under way
        official = (table[1], (table[2] - table[0]) / 2.56) if table else (-max(step[1] for step in ahead), 2.5)
    peak = max(ahead, key=lambda step: step[1])
    seen = station[bisect_left(times, start):last]
    observed = max(-report[1] for report in seen) if seen else NOTHING_SEEN
    recent = station[max(0, last - 12):last]

    def earlier(least, most):
        return next((now + report[1] for report in reversed(recent) if asof - timedelta(minutes=most) <= report[0] < asof - timedelta(minutes=least)), 0.0)
    known = [(at, -warm) for at, warm in five_minute if at <= cut - blend.FIVE_MINUTE_DELAY]
    today = [warm for at, warm in known if at >= start]
    slope = path[1][1] - path[0][1] if len(path) > 1 else 0.0
    row = {"cut": cut, "asof": asof, "end": end, "warmest": peak[1], "warmest_sd": max(peak[2] or 2.0, 1.0), "lead": max((peak[0] - cut).total_seconds() / 3600, 0),
           "sky": (peak[3] or 0) / 100, "day_high": -official[0], "spread": max(official[1] or 2.0, 1.0),
           "off": now + slope * (path[0][0] - asof).total_seconds() / 3600 - path[0][1], "rise": earlier(40, 75), "rise3": earlier(160, 200),
           "observed": observed, "seen": int(round(observed)), "fraction": observed - round(observed) if seen else 0.0,
           "five_max": max(today) - observed if today and seen else 0.0, "five_now": known[-1][1] - now if known else 0.0, "today": {}, "latest": {}}
    for name, (_, delay) in DELAYS.items():
        row[name] = None
        for run, hours, temperatures in runs.get(name, []):
            if cut - run < timedelta(hours=delay):
                continue
            values = flipped(temperatures)
            night = [value for at, value in zip(hours, values) if value is not None and max(asof, start - timedelta(minutes=1)) < at <= end]
            if len(night) < 12:
                continue
            row[name] = max(night)
            errors = [-report[1] - forecast for report in station[max(0, last - 8):last] if report[0] >= asof - timedelta(hours=4)
                      and (forecast := edge._at(hours, values, report[0])) is not None]
            if errors:
                row["today"][name], row["latest"][name] = float(np.mean(errors)), float(errors[-1])
            break
    _, warm, dew, wind, origin, _ = station[last - 1]
    row["south"], row["west"] = edge._flow(origin, min(wind, 20))
    row |= {"dry": warm - dew, "wind": wind, "cloud": float(np.mean([report[5] for report in station[max(0, last - 4):last]]))}

    def soon(name):
        return [value for at, value in zip(valid, cells(name)) if value is not None and 0 <= (at - cut).total_seconds() / 3600 <= 12]

    def average(values, default):
        return float(np.mean(values)) if values else default
    speed, origins = average(soon("WSP"), 7), soon("WDR")
    row |= {"next_cloud": average(soon("SKY"), 40) / 100, "next_rain": max(soon("P01") or [0]) / 100, "next_wind": speed,
            "next_dry": average([a - b for a, b in zip(soon("TMP"), soon("DPT"))], 15),
            "next_south": average([math.cos(math.radians(10 * v)) for v in origins], 0) * speed / 10,
            "next_west": average([math.sin(math.radians(10 * v)) for v in origins], 0) * speed / 10,
            "warm_hours": sum(step[1] >= peak[1] - 1 for step in ahead),
            **{f"early_{name}": row.get(name) if name in ("rdps", "hrdps") else None for name in edge.EARLY},
            "nbp": -table[1] if table else None, "nbp_width": max(table[2] - table[0], 1.0) if table else None}
    return row


def turned(ranges):
    """[(ticker, low, high)] of a board of lows as ranges of the flipped temperature, in rising order."""
    return [(ticker, None if high is None else -high, None if low is None else -low) for ticker, low, high in ranges][::-1]
