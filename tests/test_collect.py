"""The daily collector, offline: as-of only, written once, honest about misses, and free of outcomes."""
import copy
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from forecast_lab import __main__ as cli
from forecast_lab import collect, contracts, kalshi, v4
from forecast_lab import config as C
from forecast_lab import reasons as R
from forecast_lab.fetch import FetchError
from forecast_lab.service import assert_outcome_free
from tests.fake_source import LATE_TEMP, LIVE_PRICE, FakeResponse, FakeSource
from tests.synth import RULE

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "v4-live-1400.toml"
DAY = date(2027, 1, 11)  # the first test day
MIA_CUTOFF = datetime(2027, 1, 11, 19, tzinfo=timezone.utc)


def quiet(*_):
    pass


@pytest.fixture
def cfg(tmp_path):
    loaded = copy.deepcopy(C.load(CONFIG))
    loaded["paths"]["capture_dir"] = str(tmp_path / "captures")
    return loaded


@pytest.fixture
def source(cfg):
    return FakeSource(cfg, [v4.city(cfg, code) for code in cfg["registered"]["cities"]], DAY)


def at(moment, step_s=0):
    """A clock that starts at `moment` and advances by step_s each time it is read."""
    reads = iter(range(10 ** 6))
    return lambda: moment + timedelta(seconds=step_s * next(reads))


def record(cfg, code="mia", day=DAY):
    return collect.read_record(cfg, day, code)


def stored(cfg):
    root = Path(cfg["paths"]["capture_dir"])
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_capture_is_as_of_the_cutoff_and_matches_its_manifest(cfg, source):
    assert collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6), step_s=1), quiet) == 0
    manifest = record(cfg)
    assert manifest["status"] == "captured" and manifest["phase"] == "test"
    assert manifest["cutoff_utc"] == "2027-01-11T19:00:00Z"
    assert manifest["window_utc"] == ["2027-01-11T19:05:00Z", "2027-01-11T21:00:00Z"]
    assert manifest["window_utc"][0] <= manifest["started_utc"] < manifest["finished_utc"] <= manifest["window_utc"][1]
    assert manifest["market_problems"] == [] and manifest["registered_sha256"] == v4.REGISTERED_SHA256
    folder = collect.record_dir(cfg, DAY, "mia")
    assert set(manifest["files"]) == {"markets.json", "candles.json", "forecast.json", "observations.json", "snapshot.json"}
    assert collect.damaged_files(folder, manifest) == []
    assert [r["what"].split()[0] for r in manifest["requests"]] == ["markets"] + ["candles"] * 6 + ["forecast", "observations"]

    row = json.loads((folder / "snapshot.json").read_text())
    assert row["market_status"] == "complete" and row["regime"] == "TWC"
    assert all(bucket["quote_obs_utc"] == "2027-01-11T19:00:00Z" for bucket in row["buckets"])
    assert row["weather"]["selected"]["mos_daytime_max_f"] == 84.0
    assert row["weather"]["obs"]["obs_max_so_far_f"] == 72.0


def test_nothing_from_after_the_cutoff_and_no_outcome_field_is_stored(cfg, source):
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet)
    files = {name: data for name, data in stored(cfg).items() if name.startswith(f"{DAY}/mia/")}
    assert len(files) == 6
    for name, data in files.items():
        text = data.decode()
        assert str(LIVE_PRICE) not in text and str(int(LATE_TEMP)) not in text, name
        assert_outcome_free(json.loads(text))
        assert not any(f'"{field}"' in text for field in ("result", "status_code", "last_price_dollars", "settlement_ts"))
    markets = json.loads(files[f"{DAY}/mia/markets.json"])
    assert all(set(market) == set(collect.MARKET_FIELDS) for market in markets)


def test_snapshot_can_be_rebuilt_from_the_stored_files(cfg, source):
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet)
    folder = collect.record_dir(cfg, DAY, "mia")
    _, row = collect.snapshot(cfg, v4.city(cfg, "mia"), DAY, collect.read_inputs(folder))
    assert row == json.loads((folder / "snapshot.json").read_text())
    assert row["fingerprint"] == record(cfg)["snapshot_fingerprint"]


def test_rerun_makes_no_request_and_changes_no_byte(cfg, source):
    clock = MIA_CUTOFF + timedelta(minutes=6)
    collect.run(cfg, source, at(clock), quiet)
    before, calls = stored(cfg), len(source.calls)
    source.mids = (.5, .1, .1, .1, .1, .1)  # the market moved; the record must not
    collect.run(cfg, source, at(clock + timedelta(minutes=10)), quiet)
    assert len(source.calls) == calls and stored(cfg) == before


def test_second_collector_racing_the_first_cannot_overwrite_it(cfg, source):
    clock = at(MIA_CUTOFF + timedelta(minutes=6))
    rival = FakeSource(cfg, list(source.places.values()), DAY)
    rival.mids = (.5, .1, .1, .1, .1, .1)
    first = {}

    def rival_finishes_first():
        collect.run(cfg, rival, clock, quiet)
        first.update({name: data for name, data in stored(cfg).items() if name.startswith(f"{DAY}/")})

    source.hook = rival_finishes_first
    lines = []
    assert collect.run(cfg, source, clock, lines.append) == 0
    assert any("already recorded by another run" in line for line in lines)
    after = {name: data for name, data in stored(cfg).items() if name.startswith(f"{DAY}/")}
    assert all(after[name] == data for name, data in first.items())
    assert not list(Path(cfg["paths"]["capture_dir"]).glob(f"{DAY}/.*"))  # no staging directory left behind


def test_each_city_is_due_only_in_its_own_window(cfg, source):
    lines = []
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=10)), lines.append)
    assert [code for code in cfg["registered"]["cities"] if record(cfg, code)] == ["mia", "phil"]
    assert f"{DAY} lax: not due until 2027-01-11T22:05:00Z" in lines
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(hours=1, minutes=5)), quiet)
    assert record(cfg, "chi") and record(cfg, "aus") and not record(cfg, "lax")


def test_cutoffs_follow_daylight_saving(cfg):
    lax = v4.city(cfg, "lax")
    assert v4.cutoff(cfg, lax, date(2027, 3, 13)).hour == 22 and v4.cutoff(cfg, lax, date(2027, 3, 14)).hour == 21


def test_day_without_a_run_is_a_miss_and_is_never_backfilled(cfg, source):
    lines = []
    next_morning = datetime(2027, 1, 12, 13, tzinfo=timezone.utc)
    collect.run(cfg, source, at(next_morning), lines.append)
    assert source.calls == []  # a closed day is recorded without asking anyone about it
    missed = record(cfg)
    assert missed["status"] == "missed" and missed["reason"] == "collector_not_run" and missed["attempts"] == []
    assert missed["recorded_utc"] == "2027-01-12T13:00:00Z"
    assert f"{DAY} mia: missed, collector_not_run" in lines
    before = stored(cfg)
    collect.run(cfg, source, at(next_morning + timedelta(minutes=5)), quiet)
    assert source.calls == [] and stored(cfg) == before
    assert collect.coverage(cfg) == {"captured": 0, "missed": 5, "unreadable": 0}


def test_failed_attempts_are_kept_with_the_miss(cfg, source):
    source.fail["candles"] = "http_503"
    clock = MIA_CUTOFF + timedelta(minutes=6)
    assert collect.run(cfg, source, at(clock), quiet) == 2  # mia and phil
    assert record(cfg) is None
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(hours=2, minutes=1)), quiet)
    missed = record(cfg)
    assert missed["reason"] == "every_attempt_failed"
    assert [attempt["event"] for attempt in missed["attempts"]] == ["started", "http_503"]


def test_failure_can_be_retried_inside_the_window(cfg, source):
    source.fail["markets"] = "network"
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet)
    source.fail.clear()
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=16)), quiet)
    assert record(cfg)["status"] == "captured"


def test_capture_that_finishes_after_the_window_is_not_stored(cfg, source):
    lax_cutoff = v4.cutoff(cfg, v4.city(cfg, "lax"), DAY)
    moment, lines = [lax_cutoff + timedelta(minutes=119)], []  # every other city has already closed
    source.hook = lambda: moment.append(lax_cutoff + timedelta(minutes=121))  # the first request takes two minutes
    assert collect.run(cfg, source, lambda: moment[-1], lines.append) == 1
    assert record(cfg, "lax") is None and f"{DAY} lax: FAILED, finished_after_window; no retry today" in lines
    collect.run(cfg, source, lambda: moment[-1], quiet)
    assert record(cfg, "lax")["reason"] == "every_attempt_failed"
    assert [attempt["event"] for attempt in record(cfg, "lax")["attempts"]] == ["started", "finished_after_window"]


def test_visible_outcome_ends_the_day_without_being_written(cfg, source):
    source.settled = True
    assert collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet) == 2
    assert record(cfg)["status"] == "missed" and record(cfg)["reason"] == "outcome_visible"
    text = b"".join(stored(cfg).values()).decode()
    assert '"yes"' not in text and "expiration_value" not in text and "result" not in text
    calls = len(source.calls)
    source.settled = False
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=16)), quiet)
    assert len(source.calls) == calls and record(cfg)["reason"] == "outcome_visible"


@pytest.mark.parametrize("failing", ["forecast", "observations"])
def test_missing_weather_is_noted_and_does_not_lose_the_market_capture(cfg, source, failing):
    source.fail[failing] = "http_500"
    assert collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet) == 0
    manifest = record(cfg)
    assert manifest["context_failures"] == {failing: "http_500"} and manifest["market_problems"] == []


def test_garbled_weather_does_not_lose_the_market_capture(cfg, source):
    source.forecast = lambda *request: {}["runtime"]  # an unexpected page: the parser trips
    source.observations = lambda *request: {}["valid"]
    assert collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet) == 0
    assert record(cfg)["context_failures"] == {"forecast": "malformed_payload", "observations": "malformed_payload"}


def test_unknown_rule_wording_is_captured_word_for_word_and_reported(cfg, source):
    source.rule = source.rule.replace("according to The Weather Company", "per The Weather Company's daily summary")
    lines = []
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), lines.append)
    assert record(cfg)["market_problems"] == [R.UNKNOWN_RULE_WORDING]
    assert any("not usable as it stands: unknown_rule_wording" in line for line in lines)
    markets = json.loads((collect.record_dir(cfg, DAY, "mia") / "markets.json").read_text())
    assert "per The Weather Company's daily summary" in markets[0]["rules_primary"]


def test_every_run_says_that_the_wording_is_unconfirmed_until_it_is(cfg, source, monkeypatch):
    lines = []
    monkeypatch.setattr(contracts, "TWC_WORDING_CONFIRMED", False)
    collect.run(cfg, source, at(MIA_CUTOFF), lines.append)
    assert "still unconfirmed" in lines[-1]
    monkeypatch.setattr(contracts, "TWC_WORDING_CONFIRMED", True)
    collect.run(cfg, source, at(MIA_CUTOFF), lines.append)
    assert "test days so far" in lines[-1]


def test_nws_contracts_are_flagged_as_the_other_regime(cfg, source):
    source.rule = RULE
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet)
    assert R.OTHER_REGIME in record(cfg)["market_problems"]


def test_a_surprise_in_one_city_does_not_stop_the_others(cfg, source):
    honest = source.markets
    source.markets = lambda event_id: 1 / 0 if "MIA" in event_id else honest(event_id)
    lines = []
    assert collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), lines.append) == 1
    assert record(cfg, "mia") is None and record(cfg, "phil")["status"] == "captured"
    assert any("mia: FAILED, ZeroDivisionError: division by zero" in line for line in lines)


def test_corrupt_files_never_block_later_captures(cfg, source):
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet)
    (collect.record_dir(cfg, DAY, "mia") / "manifest.json").write_text('{"status": "capt')
    (collect.record_dir(cfg, DAY, "phil") / "manifest.json").unlink()
    log = collect.attempt_log(cfg, DAY, "lax")
    log.write_text('{"event":"started","utc":"2027-01-11T22:05:00Z"}\n{"event":"netw')
    tomorrow = DAY + timedelta(days=1)
    fresh = FakeSource(cfg, list(source.places.values()), tomorrow)
    assert collect.run(cfg, fresh, at(v4.cutoff(cfg, v4.city(cfg, "mia"), tomorrow) + timedelta(minutes=6)), quiet) == 0
    assert record(cfg, "mia", tomorrow)["status"] == "captured"
    assert record(cfg, "mia") == record(cfg, "phil") == {"status": "unreadable"}  # neither repaired nor replaced
    assert collect.coverage(cfg)["unreadable"] == 2
    assert [attempt["event"] for attempt in record(cfg, "lax")["attempts"]] == ["started", "unreadable log line"]


def test_unlisted_event_fails_and_is_retried(cfg, source):
    source.markets = lambda event_id: ([], {})
    assert collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet) == 2
    assert record(cfg) is None
    assert "no_contracts_listed" in collect.attempt_log(cfg, DAY, "mia").read_text()


def test_days_before_the_window_are_rehearsals_and_days_after_it_are_ignored(cfg):
    places = [v4.city(cfg, code) for code in cfg["registered"]["cities"]]
    early = date(2027, 1, 5)
    collect.run(cfg, FakeSource(cfg, places, early), at(v4.cutoff(cfg, places[1], early) + timedelta(minutes=6)), quiet)
    assert record(cfg, "mia", early)["phase"] == "rehearsal"
    assert set(collect.coverage(cfg).values()) == {0}

    late = FakeSource(cfg, places, date(2027, 8, 23))
    lines = []
    collect.run(cfg, late, at(datetime(2027, 8, 23, 18, 6, tzinfo=timezone.utc)), lines.append)
    assert late.calls == [] and "2027-08-23 mia: the test window is over" in lines
    assert collect.coverage(cfg) == {"captured": 0, "missed": 224 * 5, "unreadable": 0}


def test_nobody_is_asked_about_a_rehearsal_day_once_its_window_has_closed(cfg):
    early = date(2027, 1, 5)
    source = FakeSource(cfg, [v4.city(cfg, code) for code in cfg["registered"]["cities"]], early)
    lines = []
    late = v4.cutoff(cfg, v4.city(cfg, "lax"), early) + timedelta(minutes=121)
    assert collect.run(cfg, source, at(late), lines.append) == 0
    assert source.calls == [] and "2027-01-05 lax: too late today" in lines


def test_damage_to_a_stored_file_is_detected(cfg, source):
    collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet)
    folder = collect.record_dir(cfg, DAY, "mia")
    (folder / "candles.json").write_text("{}\n")
    (folder / "forecast.json").unlink()
    assert collect.damaged_files(folder, record(cfg)) == ["candles.json", "forecast.json"]


def test_collector_refuses_changed_registered_values(cfg, source):
    cfg["registered"]["cutoff_local"] = "13:00"
    with pytest.raises(v4.Refusal):
        collect.run(cfg, source, at(MIA_CUTOFF + timedelta(minutes=6)), quiet)
    assert source.calls == [] and not Path(cfg["paths"]["capture_dir"]).exists()


def test_event_ticker_round_trips():
    assert contracts.event_ticker("KXHIGHCHI", DAY) == "KXHIGHCHI-27JAN11"
    for offset in range(0, 400, 13):
        day = DAY + timedelta(days=offset)
        assert contracts.event_date_from_ticker(contracts.event_ticker("KXHIGHCHI", day)) == day


def raw_live_candle(**changes):
    """The live endpoint's real shape: every price is a decimal-dollar string and there is no plain `close`."""
    prices = {f"{name}_dollars": "0.4500" for name in ("open", "high", "low", "close")}
    return {"end_period_ts": 7, "yes_bid": prices, "yes_ask": {**prices, "close_dollars": "0.4700"},
            "price": {**prices, "mean_dollars": "0.4500", "previous_dollars": "0.4400"},
            "volume_fp": "3.00", "open_interest_fp": "12.00", **changes}


def test_live_candles_are_read_in_dollars():
    parsed = kalshi.parse_candle(kalshi.live_candle(raw_live_candle()))
    assert parsed == {"end_ts": 7, "bid": 0.45, "ask": 0.47, "trade_close": 0.45, "volume": 3.0, "open_interest": 12.0}
    untraded = kalshi.live_candle(raw_live_candle(price={"previous_dollars": "0.4400"}, volume_fp="0.00"))
    assert kalshi.parse_candle(untraded)["trade_close"] is None


@pytest.mark.parametrize("changes", [
    {"yes_bid": {"close": 45}}, {"yes_bid": {"close_dollars": 45}}, {"yes_bid": {"close_dollars": "45"}},
    {"yes_ask": {"close_dollars": "45.00"}}, {"yes_ask": {"close_dollars": None}}, {"yes_ask": {}}, {"price": {"close_dollars": 0.45}},
])
def test_a_changed_live_price_format_is_an_error_not_a_price(changes):
    with pytest.raises(ValueError):
        kalshi.live_candle(raw_live_candle(**changes))


def test_live_source_asks_for_nothing_past_the_cutoff_and_writes_nothing(cfg):
    urls = []
    bodies = {"/markets?": b'{"markets": []}',
              "/candlesticks?": json.dumps({"candlesticks": [raw_live_candle()]}).encode(),
              "mos.py": b"runtime,ftime,station,model,n_x,tmp\n2027-01-11 06:00:00,2027-01-12 00:00:00,KMIA,GFS,80,\n",
              "asos.py": b"station,valid,tmpf\nMIA,2027-01-11 18:00,71.0\nMIA,2027-01-11 18:20,M\n"}

    def opener(request, timeout):
        urls.append(request.full_url)
        return FakeResponse(next(body for key, body in bodies.items() if key in request.full_url))

    cfg["http"]["min_interval_s"] = 0
    live = collect.LiveSource(cfg, opener=opener)
    assert live.markets("KXHIGHMIA-27JAN11")[0] == []
    rows, meta = live.candles("KXHIGHMIA", "KXHIGHMIA-27JAN11-T80", 100, 200)
    assert kalshi.parse_candle(rows[0])["bid"] == 0.45 and meta["sha256"] and meta["path"] is None
    assert live.forecast("KMIA", MIA_CUTOFF - timedelta(hours=36), MIA_CUTOFF)[0][0]["n_x"] == 80.0
    assert live.observations("MIA", MIA_CUTOFF, MIA_CUTOFF)[0] == [(datetime(2027, 1, 11, 18, tzinfo=timezone.utc), 71.0)]
    assert "event_ticker=KXHIGHMIA-27JAN11" in urls[0]
    assert "/series/KXHIGHMIA/markets/KXHIGHMIA-27JAN11-T80/candlesticks" in urls[1] and "end_ts=200" in urls[1]
    assert "ets=2027-01-11T19%3A00Z" in urls[2] and "hour2=19" in urls[3] and "minute2=0" in urls[3]
    assert not Path(cfg["paths"]["capture_dir"]).exists()


def test_live_failures_keep_their_type(cfg):
    def opener(request, timeout):
        raise ConnectionError("offline")

    cfg["http"].update({"max_retries": 0, "backoff_s": 0, "min_interval_s": 0})
    with pytest.raises(FetchError) as caught:
        collect.LiveSource(cfg, opener=opener).markets("KXHIGHMIA-27JAN11")
    assert caught.value.failure_class == "network" and not Path(cfg["paths"]["capture_dir"]).exists()


def test_collect_command_exits_nonzero_when_a_capture_fails(cfg, source, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_cfg", lambda args: cfg)
    monkeypatch.setattr(cli, "_utc_now", lambda: MIA_CUTOFF + timedelta(minutes=6))
    monkeypatch.setattr(collect, "LiveSource", lambda loaded: source)
    source.fail["markets"] = "network"
    with pytest.raises(SystemExit) as stopped:
        cli.main(["collect"])
    assert stopped.value.code == 1 and "FAILED, network" in capsys.readouterr().out
    source.fail.clear()
    cli.main(["collect"])
    assert "2 captured, 0 missed" in capsys.readouterr().out
