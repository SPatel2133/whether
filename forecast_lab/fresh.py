"""Downloads for v6: forecasts with the minute they became public, station readings, and one-minute prices. All public, no sign-in.

- NOAA's hourly NBM text files: one station's block by partial reads. The file's own time stamp says when it was posted.
- Open-Meteo's single model runs. - The IEM archive's readings. - Kalshi's one-minute quotes, with results split off unread.
"""
import http.client
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from .blend import GLOBAL_MODELS

NBM_HOST, OPEN_METEO, KALSHI = "noaa-nbm-grib2-pds.s3.amazonaws.com", "single-runs-api.open-meteo.com", "api.elections.kalshi.com"
TITLE = re.compile(r"(?:^|\n) ?([A-Z0-9]{3,8}) +NBM +(?:V[\d.]+ +)?NB[HSP] GUIDANCE")
AGENT = {"User-Agent": "forecast-lab/0.1 (research)"}
BEFORE, WINDOW = 3300, 10000    # bytes read around a station's expected place


class Client:
    """GET over one kept-open connection per thread, with a shared minimum gap between requests."""

    def __init__(self, host, gap=0.0, waits=(0, 1, 2, 4, 8, 15, 30, 61)):
        self.host, self.gap, self.waits = host, gap, waits
        self.local, self.lock, self.next = threading.local(), threading.Lock(), 0.0

    def __call__(self, path, headers=None):
        """(status, headers, body). Statuses 200, 206, 400, 403, 404 and 416 are answers; anything else is tried again."""
        for wait in self.waits:
            time.sleep(wait)
            with self.lock:
                turn = max(time.monotonic(), self.next)
                self.next = turn + self.gap
            time.sleep(max(0.0, turn - time.monotonic()))
            try:
                if getattr(self.local, "connection", None) is None:
                    self.local.connection = http.client.HTTPSConnection(self.host, timeout=60)
                self.local.connection.request("GET", path, headers={**AGENT, **(headers or {})})
                response = self.local.connection.getresponse()
                body = response.read()
            except (OSError, http.client.HTTPException):
                self.local.connection = None
                continue
            if response.status in (200, 206, 400, 403, 404, 416):
                return response.status, response.headers, body
        raise SystemExit(f"{self.host} did not answer. Run this again to resume.")


# ---------------------------------------------------------------- NBM

def cut_block(text, station):
    """(offset, block) of one station, or None unless it is there from its title to the next title."""
    titles = list(TITLE.finditer(text))
    for title, following in zip(titles, titles[1:]):
        if title[1] == station:
            return title.start(), text[title.start():following.start()]
    return None


class NbmText:
    """Blocks of NOAA's hourly text files. Stations keep their place from run to run, so the last place is tried first."""

    def __init__(self, client=None):
        self.client, self.place = client or Client(NBM_HOST), {}

    def _read(self, key, start, length):
        status, headers, body = self.client(f"/{key}", {"Range": f"bytes={start}-{start + length}"})
        if status not in (200, 206):
            return None
        return int(headers["Content-Range"].split("/")[1]), parsedate_to_datetime(headers["Last-Modified"]), body.decode("latin1")

    def block(self, run, kind, station):
        """(time posted, text) or None. `kind` is nbh or nbs."""
        key = f"blend.{run:%Y%m%d}/{run:%H}/text/blend_{kind}tx.t{run:%H}z"
        if (kind, station) in self.place:
            start = max(0, self.place[kind, station] - BEFORE)
            part = self._read(key, start, WINDOW)
            if part is None:
                return None
            found = cut_block(part[2], station)
            if found:
                self.place[kind, station] = start + found[0]
                return part[1], found[1]
        part = self._read(key, 0, WINDOW)
        if part is None:
            return None
        low, high = 0, part[0]
        while high - low > 24000:    # names are in plain text order
            middle = (low + high) // 2
            title = TITLE.search(self._read(key, middle, 9000)[2])
            low, high = (middle, high) if title and title[1] <= station else (low, middle)
        start = max(0, low - 9000)
        part = self._read(key, start, 48000)
        found = cut_block(part[2], station)
        if not found:
            return None
        self.place[kind, station] = start + found[0]
        return part[1], found[1]

    def newest(self, cut, kind, station):
        """{run, posted, text} of the newest run that was public two minutes before the cutoff, or None."""
        for back in (1, 2, 3, 4):
            run = cut - timedelta(hours=back)
            found = self.block(run, kind, station)
            if found is None:
                continue
            late_copy = found[0] - run >= timedelta(hours=12)    # a stamp that late is a re-upload, not the first posting
            if found[0] <= cut - timedelta(minutes=2) or late_copy:
                return {"run": run.isoformat(), "posted": found[0].isoformat(), "text": found[1]}
        return None


# ---------------------------------------------------------------- the other centres

def model_run(client, places, run, models, hours):
    """[{time: [...], temperature_2m...: [...]}] in the order of `places` [(latitude, longitude)], or None if the run is not archived."""
    where = "&".join(f"{name}={','.join(str(place[i]) for place in places)}" for i, name in enumerate(("latitude", "longitude")))
    status, _, body = client(f"/v1/forecast?{where}&hourly=temperature_2m&models={models}&run={run:%Y-%m-%dT%H:00}&temperature_unit=fahrenheit"
                             f"&forecast_hours={hours}")
    return [place["hourly"] for place in json.loads(body)] if status == 200 else None


GLOBAL_RUN, HRRR_RUN = ",".join(GLOBAL_MODELS.values()), "ncep_hrrr_conus"


# ---------------------------------------------------------------- prices

PRICE_FIELDS = ("yes_bid", "yes_ask")


def slim(candle):
    """[end, bid, ask] at the end of one minute, in dollars as text. Live and archived candles name their fields differently."""
    def close(name):
        side = candle.get(name) or {}
        return side.get("close", side.get("close_dollars"))
    return [candle["end_period_ts"], *(close(name) for name in PRICE_FIELDS)]


def traded(candle):
    """slim() plus the lowest and highest price paid in that minute and the number of contracts."""
    paid = candle.get("price") or {}
    return [*slim(candle), *(paid.get(name, paid.get(f"{name}_dollars")) for name in ("low", "high")), candle.get("volume_fp") or candle.get("volume")]


def minutes(client, tickers, start, end, archive, shape=slim):
    """{ticker: [[end, bid, ask], ...]} for one board. Minutes without a change are not listed."""
    span = f"start_ts={start}&end_ts={end}&period_interval=1"
    if not archive:
        status, _, body = client(f"/trade-api/v2/markets/candlesticks?market_tickers={','.join(tickers)}&{span}")
        return {m["market_ticker"]: [shape(c) for c in m["candlesticks"]] for m in json.loads(body)["markets"]} if status == 200 else None
    prices = {}
    for ticker in tickers:
        status, _, body = client(f"/trade-api/v2/historical/markets/{ticker}/candlesticks?{span}")
        if status != 200:
            return None
        prices[ticker] = [shape(c) for c in json.loads(body)["candlesticks"]]
    return prices


def quote_at(prices, moment):
    """(bid, ask) in cents from the last minute that ended by `moment`, or None."""
    past = [row for row in prices if row[0] <= moment.timestamp()]
    if not past or past[-1][1] is None or past[-1][2] is None:
        return None
    return round(100 * float(past[-1][1]), 4), round(100 * float(past[-1][2]), 4)


def utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
