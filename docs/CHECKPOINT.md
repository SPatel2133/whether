# Continuation checkpoint

If a session ends before the release gate, resume with:

```sh
.venv/bin/python -m forecast_lab download          # resumable; cached requests are skipped
.venv/bin/python -m forecast_lab build && .venv/bin/python -m forecast_lab fit
.venv/bin/python -m forecast_lab evaluate --split test && .venv/bin/python -m forecast_lab evaluate --split audit
.venv/bin/python -m forecast_lab golden --model nyc-0800-v1.adaptive_blend@2025-10-01
.venv/bin/python -m forecast_lab audit --series KXHIGHNY --end 2026-08-13 --days 30 --offline
.venv/bin/python -m pytest -q
```

Release gates: golden real replay (tests/test_golden_real.py), explicit reveal, held-out test comparison vs fixed blend (evidence/nyc-0800-v1/eval-test/summary.json).

## V3 registered-data checkpoint

The v3 worktree is `/home/ubuntu/repos/Kalshii-v3`; its `data/cache` symlink points to the shared cache used by v2. Raw downloads stay under ignored `data/`. The pre-registration commit is `074fcdea36fc0597b3384b7774d1e8203dad00ae`; catalogue requests and bulk downloads are resumable from the cache. The registered five-city pool excludes Denver; do not download Denver.

The five confirmatory city ranges are frozen in their configs and run sequentially with two workers. Each command appends progress to that city's log:

The restarted queue is active under wrapper PID `58645`: CHI and MIA completed; AUS is downloading candles (worker PID `60668`); LAX, PHIL, and NYC remain queued. Do not start a second queue. The wrapper will continue through those cities sequentially.

```sh
cd /home/ubuntu/repos/Kalshii-v3
PYTHONPATH=. .venv/bin/python -m forecast_lab --config configs/v3-chi-0800.toml download --workers 2 >> data/work-v3-chi/download.log 2>&1
PYTHONPATH=. .venv/bin/python -m forecast_lab --config configs/v3-mia-0800.toml download --workers 2 >> data/work-v3-mia/download.log 2>&1
PYTHONPATH=. .venv/bin/python -m forecast_lab --config configs/v3-aus-0800.toml download --workers 2 >> data/work-v3-aus/download.log 2>&1
PYTHONPATH=. .venv/bin/python -m forecast_lab --config configs/v3-lax-0800.toml download --workers 2 >> data/work-v3-lax/download.log 2>&1
PYTHONPATH=. .venv/bin/python -m forecast_lab --config configs/v3-phil-0800.toml download --workers 2 >> data/work-v3-phil/download.log 2>&1
```

After all five cities finish, refresh NYC (2022-12-01 through 2026-08-13); most raw data is already cached:

```sh
cd /home/ubuntu/repos/Kalshii-v3
PYTHONPATH=. .venv/bin/python -m forecast_lab --config configs/v3-nyc-0800.toml download --workers 2 >> data/work-v3-nyc/download.log 2>&1
```

Do not launch a second copy for a city while its current download is running. If IEM reports a throttle response, stop the affected bulk run, wait/back off, and resume it with the same command; do not substitute stations. The five confirmatory ranges start at each city's preregistered `dev_start` and end on 2026-08-13.

The v2 erratum count artifact can be reproduced offline:

```sh
cd /home/ubuntu/repos/Kalshii-v3
PYTHONPATH=. .venv/bin/python scripts/v2_erratum.py
```

Before archiving v3 per-event evidence, compress the tracked JSONL files and write their checksums:

```sh
cd /home/ubuntu/repos/Kalshii-v3
PYTHONPATH=. .venv/bin/python scripts/compress_evidence.py
```

This creates deterministic `.jsonl.gz` files and `evidence/v3/CHECKSUMS.sha256`; the sealed prediction hashes remain hashes of the uncompressed bytes.

## V4 live test

**Withdrawn on 2026-12-23, before its first day**, because of the past-days check (`evidence/past-days-1400/REPORT.md`). Do not schedule the
collector. The steps below are kept because the collector, the seal and the scorer work and could serve another live test, which would need
its own registration. `CFG` is `configs/v4-live-1400.toml`.

Run it from a permanent checkout, not a temporary worktree. Captures go to `data/v4/captures/`, which git ignores and which cannot be
downloaded again later. Back that folder up.

1. **Rehearse before 2027-01-11.** Run `python -m forecast_lab --config CFG collect` inside a city's capture window. In Eastern time:
   14:05 to 16:00 for Miami and Philadelphia, 15:05 to 17:00 for Chicago and Austin, 17:05 to 19:00 for Los Angeles. Days before the
   window are stored as rehearsals and never scored. All the feeds were read once on 2026-12-22 without recording anything, but no full
   capture has been stored yet, so read every line it prints. `captured` with nothing after it is what you want. If a line says
   `outcome_visible` or `invalid_bucket_partition`, contracts are closing before the cutoff: look into that before the window opens.
2. **Watch the rule wording.** It was read from open contracts on 2026-12-22. If a line says `unknown_rule_wording` or `other_regime`,
   Kalshi has changed the text: follow `docs/settlement-regimes.md`.
3. **Schedule it** every ten minutes from 14:00 to 19:00 Eastern, every day, on a machine that is awake then. Extra runs do nothing. A
   capture that fails is retried by the next run. At least 850 of the 1,120 city-days are needed.
4. **Seal** after 19:00 Eastern on 2027-08-22: `python -m forecast_lab --config CFG seal`, then commit `evidence/v4/`.
5. **Score** on 2027-08-30: `python -m forecast_lab --config CFG score`, then commit `evidence/v4/` and write the report, whatever it says.
   Update the README and the v4 line in `docs/demo/index.html` in the same change; a test fails until the page is updated.

Do not look up results for the window before step 5.

## V5 weather model

Scored on 2026-12-23 (`evidence/v5-weather/REPORT.md`): supported at 08:00. The frozen model is `evidence/v5-weather/model.json`, one per cutoff.
`scripts/v5_weather.py` has every step. The IEM archive refuses more than a few new connections in a row and slows down large requests, so
the downloader keeps one connection open and can be rerun. Its data goes to `data/v5-weather/`, which git ignores.

## v6: blended forecasts, 13 new cities
Scored on 2026-12-23 (`evidence/v6-new-cities/REPORT.md`): no to both registered questions. `scripts/v6_new_cities.py` has every step (nbm, models, readings, prices,
seal, score), `scripts/v6_recheck.py` the attempts to break the result and `scripts/v6_against_v5.py` the comparison with v5. Data goes to `data/v6-new/`, which git
ignores. Open-Meteo allows 10,000 calls a day, counted per city, so the forecasts of 13 cities take two days.

## v7: learning how far to lean away from the market
Scored on 2026-12-24 (`evidence/v7-forward/REPORT.md`): better odds than the market in six new cities, profit not shown. `scripts/v7_forward.py` has every step
(`--group` chooses the cities to download), `scripts/v7_recheck.py` the attempts to break it. The method is `forecast_lab/edge.py`, frozen by hash in the config. Data goes to
`data/v7/`, which git ignores. Every source it reads stays available afterwards, so a test on future days needs no daily collector.

## v9: Google's WeatherNext 3
Scored on 2026-12-24 (`evidence/v9-google/REPORT.md`): three yeses on unseen days from May to August 2026. `scripts/v9_google.py` has every step, `scripts/v9_recheck.py` the attempts to break it. The method is
`forecast_lab/wnext.py` on top of `edge.py`, frozen by hash. The `google` step needs `zarr`, `obstore`, an account Google has approved for WeatherNext, and `gcloud auth login`; the bucket is free to read. Data goes to `data/v9-google/`.
Not yet built in: Google's 10th to 90th percentile range as a width input, which helped on days already used.
