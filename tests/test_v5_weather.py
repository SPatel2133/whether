"""Experiment v5, offline: frozen before the test days, compared with v3's exact model, and scored once from a committed seal."""
import copy
import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from forecast_lab import config as C
from forecast_lab import nbm, sealed, v4
from forecast_lab.util import sha256_bytes
from scripts import v5_weather as v5

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
IDS = ["le79", "80-81", "82-83", "84-85", "86-87", "ge88"]


@pytest.fixture
def cfg():
    return copy.deepcopy(C.load(v5.CONFIG))


def test_registration_config_and_model_belong_together(cfg):
    text = v5.REGISTRATION.read_text()
    assert v4.registered_sha256(cfg) == v5.REGISTERED_SHA256 and v5.REGISTERED_SHA256 in text
    frozen = sha256_bytes(v5.model_path(cfg).read_bytes())
    assert frozen == cfg["registered"]["new_model"]["state_sha256"] and frozen in text
    assert set(v5.frozen_models(cfg)) == {"08:00", "11:00", "14:00"}


def test_the_model_never_trains_on_a_test_day(cfg):
    train, test = v5.span(cfg, "train_start", "train_end"), v5.span(cfg, "window_start", "window_end")
    assert train[-1] < test[0] and len(test) == 130
    saved = json.loads(v5.model_path(cfg).read_text())
    assert (saved["train_start"], saved["train_end"]) == (train[0].isoformat(), train[-1].isoformat())


def test_the_registration_quotes_the_exploration():
    explored, text = json.loads((ROOT / "evidence/v5-weather/exploration.json").read_text()), v5.REGISTRATION.read_text()
    for hour, got in explored.items():
        numbers = " | ".join(f"{got['log_loss'][name]:.4f}" for name in ("market", "old", "new"))
        low, high = got["ci95_block"]
        assert f"| {hour} | {got['events']:,} | {numbers} | {got['new_minus_old']:.4f} [{low:.4f}, {high:.4f}] |".replace("-", "−") in text
        assert got["old_model_reproduced"] == {"events": 150, "largest_difference": 0.0}


def test_requests_for_new_days_ask_for_no_official_highs(cfg):
    old, new = dict(v5.requests(cfg, "old")), dict(v5.requests(cfg, "new"))
    assert not any("cli" in name for name in new) and any("cli" in name for name in old)
    assert not any("sts=2026-08-14" in path or "sts=2026-09" in path for path in old.values())
    assert len(new) == len({*new}) and all("2026" in name for name in new)


def test_download_drops_later_highs_and_resumes(cfg, tmp_path):
    cfg["paths"]["data_dir"] = str(tmp_path)
    asked = []

    def archive(path):
        asked.append(path)
        return json.dumps({"results": [{"valid": "2026-08-13", "high": 90}, {"valid": "2026-08-14", "high": 91}]}).encode() if "/json/cli" in path else b"x"
    v5.download(cfg, "old", archive, lambda _: None)
    assert "2026-08-14" not in (tmp_path / "old" / "cli-chi-2026.json").read_text()
    assert v5.official_highs(cfg, "chi") == {date(2026, 8, 13): 90}
    first = len(asked)
    v5.download(cfg, "old", archive, lambda _: None)
    assert len(asked) == first == len(v5.requests(cfg, "old"))


@pytest.mark.parametrize("bucket, bounds", [("le39", (None, 39)), ("ge48", (48, None)), ("40-41", (40, 41)), ("-3--2", (-3, -2)), ("le-4", (None, -4))])
def test_parses_bucket_names(bucket, bounds):
    assert v5.parse_bounds(bucket) == bounds


def test_the_archive_reconnects_and_waits(monkeypatch):
    answers = [ConnectionResetError(), 429, 200]

    class Connection:
        def __init__(self, host, timeout):
            pass

        def request(self, *_, **__):
            self.answer = answers.pop(0)
            if isinstance(self.answer, Exception):
                raise self.answer

        def getresponse(self):
            self.status = self.answer
            return self

        def read(self):
            return b"body"

        def close(self):
            pass
    monkeypatch.setattr(v5.http.client, "HTTPSConnection", Connection)
    monkeypatch.setattr(v5.time, "sleep", lambda _: None)
    assert v5.Archive()("/x") == b"body" and answers == []
    answers[:] = [404, 200]
    with pytest.raises(SystemExit, match="HTTP 404"):
        v5.Archive()("/x")


def prediction(event, day, hour, new, old):
    def odds(p):
        rest = (1 - p) / 5
        return [rest, rest, p, rest, rest, rest]
    return {"event_id": event, "event_date": day, "city": "chi", "cutoff": hour, "bucket_ids": IDS, "new": odds(new), "old": odds(old),
            "market": odds(.7) if hour != "11:00" else None}


@pytest.fixture
def sealed_run(cfg, tmp_path):
    """520 events whose winner is 82-83. The new model gives it `new`, the old one `old`."""
    def make(new=.5, old=.3, events=520):
        cfg["registered"]["decision"]["bootstrap_reps"] = 200
        cfg["paths"].update(evidence_dir=str(tmp_path), results=str(tmp_path / "results.jsonl"))
        days = [date(2026, 8, 14) + timedelta(days=i % 130) for i in range(events)]
        rows = [prediction(f"E{i}", days[i].isoformat(), hour, new, old) for hour in v5.cutoffs(cfg) for i in range(events)]
        (tmp_path / sealed.PREDICTIONS).write_text("".join(json.dumps(row) + "\n" for row in rows))
        (tmp_path / "results.jsonl").write_text("".join(json.dumps({"event_id": f"E{i}", "winner_bucket": "82-83", "reasons": []}) + "\n" for i in range(events)))
        (tmp_path / sealed.SEAL).write_text(json.dumps({"predictions_sha256": sha256_bytes((tmp_path / sealed.PREDICTIONS).read_bytes()),
                                                        "registered_sha256": v4.registered_sha256(cfg)}))
        return cfg
    return make


def score(cfg, commit="abc"):
    return v5.score(cfg, NOW, v4.registered_sha256(cfg), lambda folder: commit)


def test_scores_the_registered_comparison_once(sealed_run):
    cfg = sealed_run()
    summary = score(cfg)
    primary = summary["results"]["08:00"]
    assert summary["h1_supported"] and primary["n"] == 520 and primary["new_minus_old"] == pytest.approx(math.log(.3 / .5))
    assert primary["with_market_odds"]["market"] == pytest.approx(-math.log(.7)) and summary["results"]["11:00"]["with_market_odds"]["n"] == 0
    with pytest.raises(v4.Refusal, match="already been scored"):
        score(cfg)


@pytest.mark.parametrize("new, old", [(.3, .5), (.305, .3)])
def test_no_support_if_worse_or_barely_better(sealed_run, new, old):
    assert not score(sealed_run(new, old))["h1_supported"]


def test_refuses_what_is_not_registered_sealed_or_committed(sealed_run, tmp_path):
    cfg = sealed_run()
    with pytest.raises(v4.Refusal, match="not committed"):
        score(cfg, commit=None)
    with pytest.raises(v4.Refusal, match="pre-registered"):
        v5.score(cfg, NOW)
    (tmp_path / sealed.PREDICTIONS).write_text("")
    with pytest.raises(v4.Refusal, match="do not match their seal"):
        score(cfg)
    with pytest.raises(v4.Refusal, match="registered minimum is 500"):
        score(sealed_run(events=499))


def test_the_frozen_model_moves_the_right_way(cfg):
    model = v5.frozen_models(cfg)["14:00"]
    row = {"city": "chi", "day": date(2026, 7, 10), "high": 84.0, "spread": 2.0, "off": 0.0, "rise": 0.0, "gap": 0.0, "seen": 80}
    bounds = [v5.parse_bounds(b) for b in IDS]
    usual, hot, seen = (np.array(model.bucket_probabilities({**row, **change}, bounds)) for change in ({}, {"off": 5.0}, {"seen": 86}))
    assert usual.sum() == pytest.approx(1) and hot[3:].sum() > usual[3:].sum() and seen[:3].sum() < 0.01
    assert isinstance(model, nbm.HighModel)
