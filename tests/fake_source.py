"""An offline stand-in for collect.LiveSource. Its answers include things a collector must refuse to keep."""
from datetime import timedelta

from forecast_lab import contracts, v4
from forecast_lab.fetch import FetchError
from tests.synth import TWC_RULE, candle, markets

LIVE_PRICE = 0.7321  # a price from after the cutoff
LATE_TEMP = 987.0    # an observation or forecast run from after the cutoff
MIDS = (.03, .07, .60, .20, .07, .03)


class FakeResponse:
    """What urllib hands back, for testing the real HTTP code without a network."""

    status = 200

    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return self.body


class FakeSource:
    def __init__(self, cfg, places, day, rule=TWC_RULE):
        self.calls, self.fail, self.settled, self.mids, self.hook = [], {}, False, MIDS, None
        self.cfg, self.day, self.rule = cfg, day, rule
        self.places = {contracts.event_ticker(place["series"], day): place for place in places}

    def _answer(self, what, payload):
        self.calls.append(what)
        if self.hook:
            hook, self.hook = self.hook, None
            hook()
        if what in self.fail:
            raise FetchError(self.fail[what], "https://example.test", "synthetic failure")
        return payload, {"url": f"https://example.test/{what}", "retrieved_utc": "synthetic", "sha256": "0" * 64, "bytes": 1}

    def _cutoff(self, event_id):
        return v4.cutoff(self.cfg, self.places[event_id], self.day)

    def markets(self, event_id):
        place = self.places[event_id]
        records = markets(event_id, (self.day.year, self.day.month, self.day.day),
                          rule=self.rule.replace("Central Park, New York", place["phrase"]))
        for record in records:
            for field in ("result", "settlement_ts", "expiration_value"):
                record[field] = record[field] if self.settled else ""
            record.update({"status": "finalized" if self.settled else "active", "last_price_dollars": f"{LIVE_PRICE:.4f}",
                           "yes_bid_dollars": f"{LIVE_PRICE:.4f}", "previous_price_dollars": f"{LIVE_PRICE:.4f}"})
        return self._answer("markets", records)

    def candles(self, series, ticker, start_ts, end_ts):
        event_id = ticker.rsplit("-", 1)[0]
        cut = int(self._cutoff(event_id).timestamp())
        assert end_ts == cut  # the collector never asks for anything later
        order = [m["ticker"] for m in markets(event_id, (self.day.year, self.day.month, self.day.day))]
        mid = self.mids[order.index(ticker)]
        return self._answer("candles", [candle(cut - 7200, mid, mid + .02, trade=mid, vol=5),
                                        candle(cut, max(mid - .01, 0), mid + .01, trade=mid, vol=9),
                                        candle(cut + 3600, LIVE_PRICE, LIVE_PRICE + .01, trade=LIVE_PRICE, vol=99)])

    def forecast(self, station, start, end):
        rows = []
        for runtime, high in ((end - timedelta(hours=13), 84.0), (end + timedelta(hours=1), LATE_TEMP)):
            midnight = runtime.replace(hour=0, minute=0) + timedelta(days=1)
            rows.append({"runtime": runtime, "ftime": midnight, "station": station, "model": "GFS", "n_x": high, "tmp": None})
        return self._answer("forecast", rows)

    def observations(self, station, start, end):
        return self._answer("observations", [(start, 61.0), (end, 72.0), (end + timedelta(minutes=5), LATE_TEMP)])
