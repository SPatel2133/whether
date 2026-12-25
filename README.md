# Whether?

Can a model beat Kalshi weather markets?

**A well-measured null:** Pre-registered on 1,140 events in 5 cities, recalibration Δ = −0.0063 nats [−0.0146, +0.0016] was not supported. No supported profit after fees: −$0.0010/event [−$0.0049, +$0.0028].

**A better weather model:** [v5](evidence/v5-weather/REPORT.md) cuts the weather model's log loss at 08:00 from 1.50 to 1.33 on 636 later events, in a
test registered before their forecasts were downloaded (Δ = −0.167 nats [−0.235, −0.099]). The market is still better, at 0.98.

**The best trading lead, checked again:** v3's strongest exploratory gain, sharpening the market's odds at 14:00, shrank from 0.019 to 0.003 nats
[−0.014, +0.008] on 641 later events ([report](evidence/past-days-1400/REPORT.md)). The eight-month live test planned for it was withdrawn.

![Paper P&L per strategy after fees](docs/figures/pnl_0800.svg)

[Live demo](https://spatel2133.github.io/whether/demo/) · [Full report](evidence/v3/REPORT.md)

[![CI](https://github.com/SPatel2133/whether/actions/workflows/ci.yml/badge.svg)](https://github.com/SPatel2133/whether/actions/workflows/ci.yml)

Research only: public read-only data, no trading, no credentials.

Kalshi lists daily contracts on each city's high temperature. This project rewinds every historical market to a fixed
morning cutoff. It rebuilds exactly what was knowable then: order-book quotes, the latest NWS forecast that had been
published, and observations so far. It then compares the market against weather models, learned blends, and fee-aware paper
trading strategies, all under pre-registered, leakage-guarded evaluation. Building the measurement carefully enough to
trust a null result is the point of the project.

## Results

| Experiment | Question | Held-out result |
|---|---|---|
| [v1](evidence/nyc-0800-v1/REPORT.md) NYC, 287 events | Does an adaptive market + weather blend beat a fixed blend? | No: Δ = +0.0001 nats, 95% CI [−0.00005, +0.0003]. The fixed blend puts 100% weight on the market. |
| [v2](evidence/nyc-0800-v2/REPORT.md) NYC, 287 events | Do a full-day forecast proxy and morning observations help? | Weather model improves by 0.16 nats (CI [−0.22, −0.10]), but it still trails the market (1.44 vs 0.99), and blends stay ≈ market. |
| [v3](evidence/v3/REPORT.md) 5 new cities, 1,140 events | Pre-registered: does sharpening market odds (p^α, α ≈ 1.2) help, and is it profitable after fees? | Log loss Δ = −0.0063, CI [−0.0146, +0.0016]: not supported. P&L = −$0.0010 per event, CI [−0.0049, +0.0028]: no supported profit. A post-hoc leak-free rerun (pooled fit only on data before the first test day) agrees. |
| [v4](docs/v4-preregistration.md) the same 5 cities, future days | Pre-registered: does v3's exploratory 14:00 gain hold on new days? | **Withdrawn before its first day**, because of the next row. |
| [Past-days check](evidence/past-days-1400/REPORT.md) the same 5 cities, 641 events after v3 | Registered before the download, but the results already existed: did the 14:00 gain hold on later days? | Mostly not: Δ = −0.0032, CI [−0.0142, +0.0079], against a pass mark of −0.01. |
| [v5](evidence/v5-weather/REPORT.md) the same 5 cities, 636 events after v3 | Registered with a frozen model: is an NBM-based weather model better than v3's? | Yes: Δ = −0.167 nats at 08:00, CI [−0.235, −0.099]. It still trails the market by 0.35. |
| [v6](evidence/v6-new-cities/REPORT.md) 13 cities no version had used, 3,324 predictions | Registered with a frozen model: do fresher, blended forecasts add anything to the market's odds, and is it profitable after fees? | No and no: Δ = +0.0063 nats, CI [−0.0010, +0.0140]; −2.0 cents per pretend trade. As a weather model it beats v5 in all 13 cities (log loss 1.39 → 1.14, exploratory) |
| [v7](evidence/v7-forward/REPORT.md) 6 more cities, 1,314 predictions, refitted weekly on earlier days of 18 others | Registered with frozen code: does learning how far to lean away from the market beat it, and is it profitable after fees? | Yes: Δ = −0.035 nats, CI [−0.064, −0.006]. Profit not shown: +0.7 cents per pretend trade, CI includes zero. The gain sits in thinly traded boards |
| [v9](evidence/v9-google/REPORT.md) 13 cities, 100 days no version had opened (May to August 2026), 2,577 predictions | Registered with frozen code: does Google's WeatherNext 3 make the weather model better, do the combined odds beat the market of that time, and is it profitable after fees? | Yes, yes and yes, on paper: weather model Δ = −0.0445 nats, CI [−0.0627, −0.0262]; combined odds against the market Δ = −0.0454, CI [−0.0608, −0.0303]; pretend trades +4.7¢ each. The market has become sharper since, and Google's forecasts for those days were published later |

v3's weather model loses money (−$0.053 per event), and buying the favourite breaks even before fees but loses after them.
Later in the day the market's lead over the weather model *grows*, from 0.46 to 0.62 nats. The exploratory 14:00 cutoff shows
the strongest calibration gain (Δ −0.019, CI excludes 0). That was a lead and not a result, and most of it was gone on later days.

## v5: a better weather model

v3's weather model used one GFS MOS run and allowed highs below temperatures that had already been observed. v5
([`forecast_lab/nbm.py`](forecast_lab/nbm.py)) takes the day's high as the larger of two things:
- **What has been observed so far**, from METAR reports to a tenth of a degree.
- **The peak still to come**, centred on the newest National Blend of Models forecast, shifted by how the day has compared with that forecast so far,
  and as wide as the forecast's own spread suggests.

| Local time | Market | v3 weather | v5 weather | v5 − v3, 95% CI |
|---|---|---|---|---|
| 08:00 (registered test) | 0.979 | 1.501 | **1.333** | −0.167 [−0.235, −0.099] |
| 11:00 | 0.878 | 1.362 | 1.297 | −0.065 [−0.135, +0.009], not established |
| 14:00 | 0.454 | 1.105 | 0.901 | −0.204 [−0.297, −0.113] |

It does not beat the market. On v3's earlier events, mixing it with the market's odds did not help either: the fitted weight on weather was about 0.

## v4: registered, then withdrawn

[v4](docs/v4-preregistration.md) was a live test of the 14:00 lead on 224 future days. A check on 641 past days came first, with its rules and three
possible answers fixed before the download. It answered "not worth it", so v4 was withdrawn before its first day. The parts work and are tested:
- **A sample size from v3's own variance**, by simulating the full decision rule (`scripts/v4_power.py`).
- **A daily collector** that stores quotes, forecast and observations as of the cutoff, one write-once record per city and day with SHA-256
  manifests. It never reads outcomes. It captured four cities in a rehearsal on 2026-12-22.
- **Sealed scoring** that refuses to run early, on too few events, without a committed seal, or twice. The past-days check and v5 use the same seal.

Notes on running it: [docs/CHECKPOINT.md](docs/CHECKPOINT.md#v4-live-test).

## How it works

```
Kalshi archive (catalogue + hourly candles)    IEM: GFS MOS forecasts, ASOS observations
          │                                                │
          ▼                                                ▼
 rules parser ── settlement regime, station, buckets   strict as-of selector (runtime + 7.5 h lag,
          │                                              obs ≤ cutoff − 10 min, NWS LST climate day)
          └──────────────► as-of snapshot at 08:00 local ◄─┘   (labels kept in a separate file)
                                   │
          market · recalibrated market · weather (censored-normal) · coherent · fixed / adaptive blends
                                   │
          chronological 5-fold OOF fit ─► frozen state ─► sealed test predictions (sha256 before scoring)
                                   │
          log loss + calendar-block bootstrap CIs      fee-aware paper backtest (label-blind decisions)
```

Engineering choices worth a look:
- **Leakage guards.** Each feature row is built only from data timestamped before the cutoff. Labels live in a separate file, and the
  decision function has no label argument; a test asserts this. Pre-reveal API responses are checked against an allowlist.
- **Pre-registration.** v3 committed its hypotheses, splits, thresholds and strategy rules
  ([docs/v3-preregistration.md](docs/v3-preregistration.md)) before any test scoring. Development fits and frozen trading margins
  were committed next, then test scoring, and the commit history shows that order.
- **Statistics.** Paired moving-block bootstrap over calendar dates (7-day primary, 3- and 14-day sensitivity). Same-date events
  across cities stay in one block because weather is correlated. Holm correction for per-city tests.
- **Realistic costs.** Kalshi's official taker fee, ceil-to-cent(0.07·C·P·(1−P)) ([docs/fees.md](docs/fees.md)), with 0×/2× fee,
  +1¢ slippage and liquidity sensitivities.
- **Reproducibility.** Every HTTP response is cached by request key with sha256 manifests. Rebuilds are byte-identical (tests check
  feature hashes and golden replay fingerprints), and the per-event evidence is committed as deterministic gzip with checksums.
- **Data audit findings, fixed rather than ignored.** Kalshi switched settlement source from the NWS to The Weather Company on
  2026-08-14, so v1 to v3 score only NWS days, everything after them scores only Weather Company days, and the code refuses to mix them
  ([docs/settlement-regimes.md](docs/settlement-regimes.md)). Candles appear only when the order book changes, so quotes carry forward under a
  24 h freshness rule. Empty books are excluded. The NWS climate day runs midnight to midnight *standard* time, which v2 got wrong
  and v3 corrects ([docs/v2-erratum.md](docs/v2-erratum.md)).

## Playable demo

[spatel2133.github.io/whether/demo](https://spatel2133.github.io/whether/demo/): pick a city and a past morning, guess the high, and compare the market's odds with this project's. Plain HTML, CSS and JavaScript in
`docs/demo/index.html`, with no build step and nothing loaded from other sites. `scripts/build_demo_v9.py` makes its data from the committed evidence of v9, and `tests/test_demo_v9.py` checks every figure on the page
against it. The first version's replay is kept at `docs/demo/v3.html`.

## Replay demo

A local standard-library server with a plain HTML/JS page. It rewinds a real market to 08:00, shows the market odds, the
forecast and the model's forecast, and then reveals the settled outcome on request. It also supports what-if toggles (hide the
latest quote, delay the forecast) and threshold queries.

![Replay demo](docs/figures/demo.png)

```sh
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m forecast_lab --config configs/v3-nyc-0800.toml demo --model v3-nyc-0800.adaptive_blend@2025-10-01
# open http://127.0.0.1:8765/
```

The demo and full rebuilds need the local data cache (`python -m forecast_lab --config <config> download`, about 1 h per city). Raw
Kalshi and IEM payloads are not committed because their redistribution terms are unclear.

## Reproduce

```sh
.venv/bin/python -m pytest -q          # offline; tests that need the data cache skip without it
.venv/bin/python -m ruff check .
.venv/bin/python scripts/make_figures.py   # figures from committed evidence
.venv/bin/python scripts/v4_power.py       # recompute and check v4's sample size
.venv/bin/python scripts/past_days_check.py power   # recompute the chances registered for the past-days check
.venv/bin/python scripts/v5_weather.py download-old && .venv/bin/python scripts/v5_weather.py explore   # both weather models on v3's events
```

Full pipeline commands (download → build → fit → evaluate → backtest → pooled) are in [docs/CHECKPOINT.md](docs/CHECKPOINT.md);
experiment specs are in [docs/experiment.md](docs/experiment.md), [docs/v3-preregistration.md](docs/v3-preregistration.md),
[docs/v4-preregistration.md](docs/v4-preregistration.md), [docs/past-days-check.md](docs/past-days-check.md) and
[docs/v5-preregistration.md](docs/v5-preregistration.md).

## Limitations

- Fills are assumed in full at the quoted bid/ask; the candles carry no depth. This is the main optimism in the backtest.
- MOS publication time is assumed to be runtime + 7.5 h (archive timestamps record model runtime only), with an 11 h strict rerun.
- The current fee schedule (effective 2026-07-07) is applied to the whole history.
- v1 to v3 exclude Weather Company days, Denver and some ambiguous older rule wordings by design.
- The past-days check cannot say whether v3's 14:00 lead was luck or ended when the settlement source changed.
- The past-days check and v5 used days whose results already existed when their rules were registered.

## Layout

| Path | Contents |
|---|---|
| `forecast_lab/` | `fetch` (cache, retries), `kalshi`, `contracts` (rules → buckets/labels), `weather` (MOS/ASOS), `nbm` (v5's weather model), `blend` and `fresh` (v6's model and downloads), `edge` (v7's lean away from the market), `wnext` (v9's Google input), `replay` (as-of snapshot), `dataset`, `models`, `evaluation`, `backtest`, `pooled`, `service` + `demo`; for v4: `v4` (registered values), `collect`, `sealed` |
| `configs/` | one frozen TOML per experiment / city / cutoff |
| `evidence/` | reports, summaries, sealed predictions, trades, checksums |
| `docs/` | experiment specs, pre-registration, fees, erratum, figures |
| `tests/` | offline synthetic tests and real-cache regression tests |

MIT licensed.
