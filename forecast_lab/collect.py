"""Daily as-of collector for experiment v4 (docs/v4-preregistration.md §4).

Each city and event date gets one record, written once: a capture made shortly after the 14:00 local cutoff, or a miss
that says why there is no capture. A record is a finished directory renamed into place, so a rerun or a second collector
cannot change it, and a missed day stays missed.

Outcomes stay out in two ways. Nothing is requested once a day's capture window has closed, which is hours before a
result can exist. And only allowlisted fields that were known at the cutoff are written: raw market records, which carry
live prices and later the result, are never stored.
"""
import json
import os
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import contracts, kalshi, replay, v4, weather
from .fetch import Fetcher, FetchError
from .service import assert_outcome_free
from .util import atomic_write, canonical_json, iso_utc, parse_iso, sha256_bytes, write_json

CAPTURED, MISSED, UNREADABLE = "captured", "missed", "unreadable"
INPUTS = ("markets", "candles", "forecast", "observations")
MARKET_FIELDS = ("ticker", "event_ticker", "strike_type", "floor_strike", "cap_strike", "rules_primary",
                 "rules_secondary", "open_time", "close_time", "created_time")
SETTLED_STATUSES = {"determined", "disputed", "amended", "finalized", "settled"}
FORECAST_LOOKBACK = timedelta(hours=36)  # weather.select_forecast looks no further back


class CaptureFailed(Exception):
    """This attempt produced nothing. `final` means that retrying today is not allowed either."""

    def __init__(self, failure, final=False):
        super().__init__(failure)
        self.failure, self.final = failure, final


class LiveSource:
    """Public read-only Kalshi and IEM endpoints. Responses go to the caller and are never cached on disk.

    All four feeds were read live on 2026-12-22 for the five cities, through fetch_inputs and snapshot, without storing
    anything. A capture before the window opens is a rehearsal."""

    def __init__(self, cfg, opener=None):
        http = cfg["http"]
        self.cfg = cfg
        self.base = cfg["sources"]["kalshi_base"]
        self.fetcher = Fetcher(cfg["paths"]["capture_dir"], http["timeout_s"], http["max_retries"], http["backoff_s"],
                               http["min_interval_s"], opener=opener, store=False)

    def markets(self, event_id):
        data, meta = self.fetcher.get_json(kalshi.PROVIDER, self.base, "/markets", {"event_ticker": event_id, "limit": 200})
        return data["markets"], meta

    def candles(self, series, ticker, start_ts, end_ts):
        rows, meta = kalshi.fetch_candles(self.fetcher, self.base, series, ticker, start_ts, end_ts,
                                          self.cfg["registered"]["quotes"]["candle_period_min"], archive=False)
        return [kalshi.live_candle(row) for row in rows], meta

    def forecast(self, station, start, end):
        params = {"station": station, "model": self.cfg["sources"]["mos_model"], "format": "csv",
                  "sts": f"{start:%Y-%m-%dT%H:%MZ}", "ets": f"{end:%Y-%m-%dT%H:%MZ}"}
        body, meta = self.fetcher.get(weather.PROVIDER, self.cfg["sources"]["iem_mos"], "", params)
        return weather.parse_mos_csv(body.decode()), meta

    def observations(self, station, start, end):
        params = {"station": station, "data": "tmpf", "tz": "Etc/UTC", "format": "onlycomma", "latlon": "no",
                  "missing": "M", "trace": "T", "direct": "no"}
        for suffix, moment in (("1", start), ("2", end)):
            params.update({f"year{suffix}": moment.year, f"month{suffix}": moment.month, f"day{suffix}": moment.day,
                           f"hour{suffix}": moment.hour, f"minute{suffix}": moment.minute})
        body, meta = self.fetcher.get(weather.PROVIDER, self.cfg["sources"]["iem_asos"], "", params)
        return weather.parse_asos_csv(body.decode()), meta


# ---------------------------------------------------------------- one capture

def fetch_inputs(cfg, place, day, source):
    """What was known at the cutoff, and nothing else. Returns (inputs, request log, failed context sources)."""
    cut = v4.cutoff(cfg, place, day)
    cut_ts = int(cut.timestamp())
    event_id = contracts.event_ticker(place["series"], day)
    requests, context_failures = [], {}

    def log(what, meta):
        requests.append({"what": what, **{key: meta.get(key) for key in ("url", "retrieved_utc", "sha256", "bytes")}})

    raw, meta = source.markets(event_id)
    log("markets", meta)
    if any(market.get("result") or market.get("settlement_ts") or market.get("expiration_value")
           or market.get("status") in SETTLED_STATUSES for market in raw):
        raise CaptureFailed("outcome_visible", final=True)
    markets = sorted(({field: market.get(field) for field in MARKET_FIELDS} for market in raw
                      if market.get("event_ticker") == event_id), key=lambda market: market["ticker"])
    if not markets:
        raise CaptureFailed("no_contracts_listed")

    candles = {}
    for market in markets:
        opened = int(parse_iso(market["open_time"]).timestamp())
        rows = []
        if opened <= cut_ts:
            rows, meta = source.candles(place["series"], market["ticker"], opened, cut_ts)
            log(f"candles {market['ticker']}", meta)
        candles[market["ticker"]] = [row for row in rows if int(row["end_period_ts"]) <= cut_ts]

    def weather_context(what, fetch, *request):
        try:
            rows, meta = fetch(*request)
        except (FetchError, ValueError, KeyError, TypeError) as error:  # the registered test does not need weather
            context_failures[what] = getattr(error, "failure_class", "malformed_payload")
            return []
        log(what, meta)
        return rows

    last_obs = cut - timedelta(minutes=cfg["weather"]["obs_latency_min"])
    day_start, _ = weather.lst_day_bounds(day, place["timezone"])
    forecast = weather_context("forecast", source.forecast, place["mos"], cut - FORECAST_LOOKBACK, cut)
    observations = weather_context("observations", source.observations, place["asos"], day_start, last_obs)
    inputs = {
        "markets": markets,
        "candles": candles,
        "forecast": [{**row, "runtime": iso_utc(row["runtime"].timestamp()), "ftime": iso_utc(row["ftime"].timestamp())}
                     for row in forecast if row["runtime"] <= cut],
        "observations": [[iso_utc(valid.timestamp()), temp] for valid, temp in observations if valid <= last_obs],
    }
    return inputs, requests, context_failures


def snapshot(cfg, place, day, inputs):
    """The as-of feature row, built from stored inputs alone so that sealing can rebuild it. Returns (rules, row)."""
    cut = v4.cutoff(cfg, place, day)
    context = {"day_window": cfg["weather"]["day_window"], "tz": place["timezone"]}
    rules, _ = contracts.normalize_event(contracts.event_ticker(place["series"], day), inputs["markets"], cut,
                                         station_phrase=place["phrase"], regime=cfg["registered"]["regime"])
    runs = weather.index_runs([{**row, "runtime": parse_iso(row["runtime"]), "ftime": parse_iso(row["ftime"])}
                               for row in inputs["forecast"]])
    forecast = weather.select_forecast(runs, day, cut, cfg["weather"]["lag_h"], local_day=True, station=place["mos"], **context)
    row = replay.build_snapshot(rules, inputs["candles"], forecast, cut, cfg["registered"]["quotes"],
                                scenario="live_capture", feature_version=cfg["feature_version"])
    row["weather"]["obs"] = weather.observation_summary(
        [(parse_iso(valid), temp) for valid, temp in inputs["observations"]], day, cut,
        cfg["weather"]["obs_latency_min"], **context)
    row["fingerprint"] = replay.snapshot_fingerprint(row)
    return rules, row


def market_problems(rules, row):
    """Every reason this event would not be eligible (pre-registration §4). Weather is context and never one of them."""
    return sorted({*rules["reasons"], *(bucket["disposition"] for bucket in row["buckets"] if bucket["disposition"] != "ok")})


# ---------------------------------------------------------------- records

def record_dir(cfg, day, code):
    return Path(cfg["paths"]["capture_dir"]) / day.isoformat() / code


def read_record(cfg, day, code):
    """The day's manifest, or None if there is no record. A damaged record still counts as one: it is never replaced."""
    folder = record_dir(cfg, day, code)
    if not folder.exists():
        return None
    try:
        return json.loads((folder / "manifest.json").read_text())
    except (OSError, ValueError):
        return {"status": UNREADABLE}


def read_inputs(folder):
    return {name: json.loads((folder / f"{name}.json").read_text()) for name in INPUTS}


def damaged_files(folder, manifest):
    """Stored files that are missing or no longer match the manifest."""
    return sorted(name for name, meta in manifest["files"].items()
                  if not (folder / name).is_file() or sha256_bytes((folder / name).read_bytes()) != meta["sha256"])


def write_once(folder, contents, manifest):
    """Publish a finished record in one step. Returns False, changing nothing, if the record already exists."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=folder.parent, prefix=f".{folder.name}-"))
    try:
        files = {}
        for name, content in contents.items():
            assert_outcome_free(content)
            data = (canonical_json(content) + "\n").encode()
            atomic_write(staging / name, data)
            files[name] = {"sha256": sha256_bytes(data), "bytes": len(data)}
        write_json(staging / "manifest.json", {**manifest, "files": files})
        try:
            os.rename(staging, folder)  # refuses to replace a directory that has files in it
        except OSError:
            if folder.exists():
                return False
            raise
        return True
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def attempt_log(cfg, day, code):
    return Path(cfg["paths"]["capture_dir"]) / "attempts" / f"{day.isoformat()}-{code}.jsonl"


def log_attempt(cfg, day, code, now, event):
    path = attempt_log(cfg, day, code)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as stream:
        stream.write(canonical_json({"utc": iso_utc(now.timestamp()), "event": event}) + "\n")


def read_attempts(cfg, day, code):
    path, attempts = attempt_log(cfg, day, code), []
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            attempts.append(json.loads(line))
        except ValueError:  # a line cut short by a crash must not block the collector
            attempts.append({"event": "unreadable log line"})
    return attempts


def record_miss(cfg, place, day, now, reason=None):
    attempts = read_attempts(cfg, day, place["code"])
    if reason is None:
        reason = "every_attempt_failed" if attempts else "collector_not_run"
    return write_once(record_dir(cfg, day, place["code"]), {}, {
        "status": MISSED, "reason": reason, "city": place["code"], "event_date": day.isoformat(),
        "event_id": contracts.event_ticker(place["series"], day), "recorded_utc": iso_utc(now.timestamp()),
        "attempts": attempts})


def record_missed_days(cfg, now):
    """Write a miss for every test day whose capture window closed without a record. Returns the new ones."""
    new = []
    for code in cfg["registered"]["cities"]:
        place = v4.city(cfg, code)
        for day in v4.window_days(cfg):
            if v4.capture_window(cfg, place, day)[1] >= now:
                break
            if read_record(cfg, day, code) is None and record_miss(cfg, place, day, now):
                new.append((day, code))
    return new


# ---------------------------------------------------------------- one pass

def describe(error):
    """A short failure name: ours or the fetcher's if there is one, else the error itself (say, an unknown payload shape)."""
    known = getattr(error, "failure", None) or getattr(error, "failure_class", None)
    return known or f"{type(error).__name__}: {error}"[:200]


def capture(cfg, place, day, source, clock):
    """Make today's capture for one city. Returns a line to show, or raises and stores nothing."""
    opens, closes = v4.capture_window(cfg, place, day)
    started = clock()
    log_attempt(cfg, day, place["code"], started, "started")
    inputs, requests, context_failures = fetch_inputs(cfg, place, day, source)
    rules, row = snapshot(cfg, place, day, inputs)
    finished = clock()
    if finished > closes:
        raise CaptureFailed("finished_after_window")
    problems = market_problems(rules, row)
    written = write_once(
        record_dir(cfg, day, place["code"]),
        {**{f"{name}.json": inputs[name] for name in INPUTS}, "snapshot.json": row},
        {"status": CAPTURED, "city": place["code"], "event_date": day.isoformat(), "event_id": row["event_id"],
         "phase": "test" if day >= v4.window(cfg)[0] else "rehearsal", "cutoff_utc": row["cutoff_utc"],
         "window_utc": [iso_utc(opens.timestamp()), iso_utc(closes.timestamp())],
         "started_utc": iso_utc(started.timestamp()), "finished_utc": iso_utc(finished.timestamp()),
         "requests": requests, "context_failures": context_failures, "market_problems": problems,
         "snapshot_fingerprint": row["fingerprint"], "registered_sha256": v4.registered_sha256(cfg),
         "config_sha256": cfg["_sha256"]})
    if not written:
        return "already recorded by another run"
    return "captured" + (f", but not usable as it stands: {', '.join(problems)}" if problems else "")


def run(cfg, source, clock, say=print, registered=v4.REGISTERED_SHA256):
    """One safe-to-repeat pass: record past misses, then capture every city that is due. Returns how many captures failed."""
    v4.require_registered(cfg, registered)
    for day, code in record_missed_days(cfg, clock()):
        say(f"{day} {code}: missed, {read_record(cfg, day, code)['reason']}")
    failed = 0
    for code in cfg["registered"]["cities"]:
        place = v4.city(cfg, code)
        day = clock().astimezone(ZoneInfo(place["timezone"])).date()
        opens, closes = v4.capture_window(cfg, place, day)
        existing = read_record(cfg, day, code)
        if day > v4.window(cfg)[1]:
            result = "the test window is over"
        elif existing:
            result = f"already {existing['status']}"
        elif clock() < opens:
            result = f"not due until {iso_utc(opens.timestamp())}"
        elif clock() > closes:
            result = "too late today"
        else:
            try:
                result = capture(cfg, place, day, source, clock)
            except Exception as error:  # this runs unattended: whatever goes wrong in one city, the others go on
                failed += 1
                failure, final = describe(error), getattr(error, "final", False)
                log_attempt(cfg, day, code, clock(), failure)
                if final:
                    record_miss(cfg, place, day, clock(), failure)
                retry = not final and clock() < closes
                result = f"FAILED, {failure}; " + (f"rerun before {iso_utc(closes.timestamp())}" if retry else "no retry today")
        say(f"{day} {code}: {result}")
    tally = coverage(cfg)
    unreadable = f", {tally[UNREADABLE]} unreadable" if tally[UNREADABLE] else ""
    say(f"test days so far: {tally[CAPTURED]} captured, {tally[MISSED]} missed{unreadable}. "
        f"The test needs {cfg['registered']['min_events']} scored events by {cfg['registered']['window_end']}.")
    if not contracts.TWC_WORDING_CONFIRMED:
        say("The Weather Company rule wording is still unconfirmed, and sealing will refuse. See docs/settlement-regimes.md.")
    return failed


def coverage(cfg):
    """How many city-days of the test window have each kind of record. Carries no outcome information."""
    tally = {CAPTURED: 0, MISSED: 0, UNREADABLE: 0}
    for day in v4.window_days(cfg):
        for code in cfg["registered"]["cities"]:
            record = read_record(cfg, day, code)
            if record:
                tally[record["status"]] += 1
    return tally
