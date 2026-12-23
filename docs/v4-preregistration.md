# Experiment v4 pre-registration: does the 14:00 recalibration hold up on new days?

Status: **withdrawn on 2026-12-23, before its first day.** The same pattern was checked on 641 settled events from after v3
([report](../evidence/past-days-1400/REPORT.md)). Most of the gain was gone, and the rule fixed for that check said that v4 was not worth eight
months. No v4 day was captured and nothing was scored. Everything below is the registration as it stood.

Original status: **registered 2026-12-21, not yet run.** Committed before any v4 day was captured. Every event in the test window is still in
the future, so its outcome does not exist yet. Nothing in §1 to §8 may change after this commit. The one permitted repair is the
rule-wording check in §9. Any other departure is reported as a deviation.

The values below are frozen in the `[registered]` tables of `configs/v4-live-1400.toml`. The sha256 of their canonical JSON is
`b0e8f27e6ade6b35e6a35a131dca387c3178109672078441be00db7cb8b52aae`. Sealing and scoring refuse to run if it changes.

## 0. Where the hypothesis comes from
v3 registered one test of market recalibration, at 08:00, and it was not supported. v3 then explored 11:00 and 14:00. At 14:00 the
recalibrated odds beat the raw odds by 0.0187 nats (7-day 95% CI [−0.0274, −0.0104], 1,139 events). That is a lead, not a result: it
is the best of three cutoffs, chosen after looking. (`evidence/v3/pooled-1400/summary.json` carries `"exploratory": false`. That
flag is wrong; the v3 registration §6 and the v3 report §6 both label the cutoff exploratory.)

The headline number also flatters the effect. Austin supplies 416 of the 1,139 events and has the largest gain:

| City | Events | Δ log loss at 14:00 |
|---|---|---|
| aus | 416 | −0.0287 |
| lax | 206 | −0.0273 |
| phil | 166 | −0.0143 |
| mia | 166 | −0.0090 |
| chi | 185 | +0.0005 |

A live test collects one event per city per day. On the 167 days when all five cities were in v3's test window (2026-02-28 to
2026-08-13, 833 events) the gain was 0.0154 nats. That is the number this test is planned on.

## 1. Hypothesis
There is one confirmatory hypothesis.

**H1.** Over the eligible v4 events, Δ = mean log loss(market_recal_pooled) − mean log loss(market_raw) < 0. **Supported** iff both hold:
1. the upper end of the 7-day block-bootstrap 95% CI is below 0, **and**
2. Δ ≤ −0.01 nats, the same bar v3 set.

Everything else v4 reports is secondary and cannot change this decision.

## 2. Frozen model
- **market_raw:** the bid-ask midpoint of each bucket, divided by the sum over buckets.
- **market_recal_pooled:** p_i ∝ max(market_raw_i, 0.0001)^α with **α = 1.281918531631442**.
- α is v3's 14:00 pooled fit on 2,061 development events (`evidence/v3/pooled-1400/pooled_state.json`, sha256
  `9c0dce0d3d9d3d1c63fa41f12bc25fc2716c4503b7d84087ae1406d315b89e6e`). It is not refitted on v3's test window or on any v4 day.
- **Log loss:** −ln p(winning bucket), with probabilities floored at 0.0001 and renormalized, as in v1 to v3.

## 3. Cities, cutoff and settlement source

| City | Series | Timezone | Cutoff | In Eastern time |
|---|---|---|---|---|
| chi | KXHIGHCHI | America/Chicago | 14:00 local | 15:00 |
| mia | KXHIGHMIA | America/New_York | 14:00 local | 14:00 |
| aus | KXHIGHAUS | America/Chicago | 14:00 local | 15:00 |
| lax | KXHIGHLAX | America/Los_Angeles | 14:00 local | 17:00 |
| phil | KXHIGHPHIL | America/New_York | 14:00 local | 14:00 |

These are v3's five confirmatory cities. NYC stays out because it is not in the pooled fit, and Denver because v3 dropped it.

Every v4 event settles on The Weather Company data, because Kalshi stopped using the NWS on 2026-08-14. α was fitted on NWS-settled
days. So v4 asks whether the gain carries over to the contracts that exist now. If it does not, v4 cannot tell whether the source
change or luck in v3 is the reason. NWS-settled events are never added to the v4 sample.

## 4. Window and eligibility
Event dates **2027-01-11 to 2027-08-22**: 224 days, 32 whole weeks, 1,120 possible events. Days between 2026-08-14 and the window are
never part of the test. Captures made before the window opens are rehearsals of the collector and are never sealed or scored.

An event is eligible iff all of these hold. None of them needs an outcome.
1. **Captured on the day.** The collector captured it between 5 and 120 minutes after its cutoff. A day that was not captured is
   recorded as missed, with the reason. Missed days are never filled in later.
2. **Intact.** The stored files match the SHA-256 hashes in the day's manifest, and the manifest was written under these registered
   values.
3. **Rules.** Every contract's rule text names The Weather Company, does not name the National Weather Service, and gives the city's
   station phrase, the event date and one temperature range.
4. **Whole board.** The contracts listed and open at the cutoff cover every whole-degree temperature exactly once.
5. **Quotes.** Every contract has a quote as of the cutoff: the close of the last hourly candle ending at or before it, at most 24 h
   old, with bid ≤ ask. If the latest candle shows bid 0 and ask 1, the book is empty and the event is out.

The forecast and the observations are captured for context. Missing weather data does not exclude an event, because H1 uses market
prices only.

After sealing, an event is dropped only if Kalshi had not finalized it by the end of the scoring date (UTC), if it does not have
exactly one winner, or if the settled value falls outside the winning bucket. Dropped events are listed with the reason.

## 5. Sample size
On v3's five-city days the per-event standard deviation of Δ is 0.1458 nats, more than nine times the effect. Events on the same day are
slightly correlated (design effect 1.11). `scripts/v4_power.py` builds 5,000 synthetic tests per cell from those days, in 7-day
blocks, shifts them to an assumed true effect, and applies the full H1 rule. Output: `evidence/v4/power.json`.

Chance that H1 is supported:

| True Δ (nats) | 850 events | 1,000 events | 1,100 events |
|---|---|---|---|
| 0 (no gain) | 0.022 | 0.014 | 0.010 |
| −0.0050 | 0.154 | 0.141 | 0.130 |
| −0.0100 | 0.481 | 0.494 | 0.498 |
| −0.0125 | 0.654 | 0.687 | 0.701 |
| **−0.0154 (planned)** | **0.809** | 0.847 | 0.868 |
| −0.0187 (v3 headline) | 0.915 | 0.949 | 0.962 |

**Registered minimum: 850 scored events**, the smallest size with at least 80% power at −0.0154. That is 170 days with all five cities
captured. The window holds 1,120 events, so up to 24% of city-days can be lost. Every eligible event in the window is scored, not
only the first 850.

The test is weak against small gains. If the true gain is 0.0125 nats, it is supported about two times in three, and more days barely
help because of the 0.01 bar.

## 6. Analysis
Paired moving-block bootstrap over the calendar dates of the window, circular, with all cities' events on a date kept together:
7-day blocks, 2,000 repetitions, seed 20260813, the same code as v3 (`pooled.pooled_h1_result`). 3-day and 14-day blocks are reported
as sensitivity and decide nothing. Also reported without a decision: each family's mean log loss, and Δ per city.

## 7. Fees, slippage and paper trading (secondary)
Historical paper simulation only; no orders. The rules are v3 §4 with v3's frozen 14:00 pooled margin, m = 0.05. For each bucket,
1 contract, at most one side:
- Buy YES if p_i − ask_i − fee(ask_i) ≥ m. Buy NO if bid_i − p_i − fee(1 − bid_i) ≥ m, at price 1 − bid_i. If both qualify, neither.
- **Fee:** ceil-to-cent(0.07 × C × P × (1 − P)), multiplier 1 (`docs/fees.md`). The same formula is used even if Kalshi changes its
  schedule during the window; a change would be reported next to the result.
- **Slippage:** decisions use the quoted price; the +1¢ scenario then fills one cent worse. Scenarios: 0×, 1× and 2× fees, and 1× with +1¢.
- If a quote is not on a whole cent, that event has no paper trades. It still counts for H1.
- Reported as "profitable" only if the 7-day CI lower end of mean P&L per event is above 0 at 1× fees and the mean is above 0 with
  +1¢ slippage. Otherwise "no supported profit".

This is not a hypothesis because it cannot be tested at this size. Detecting v3's own 14:00 estimate (+$0.0042 per event, standard
deviation $0.11) with 80% power needs about 5,600 events, over three years at five a day.

## 8. Sealing, the scoring date, and what counts as failure
**Sealing.** After the window closes, one command writes every eligible event's two probability vectors and paper trades to
`evidence/v4/predictions.jsonl`, and writes its sha256 and the status of all 1,120 city-days to `evidence/v4/seal.json`. The seal is
written once and committed before scoring.

**Scoring date: 2027-08-30, once.** The scorer refuses to run before that date, without a seal, if the seal is not committed to git, if
the predictions do not match it, if it does not account for every city-day, if fewer than 850 events are sealed, if the registered
values changed, or if a score already exists. All of that is checked before it requests any outcome. It then refuses to compute a
score if fewer than 850 sealed events have a valid outcome. Running it later than the scoring date gives the same result.

No outcome is collected and no interim score is computed before then. The counts of captured and missed days may be watched at any
time, because they carry no outcome.

**What counts as failure:**
- **Not supported:** either H1 condition fails. The report then says that v3's 14:00 lead did not replicate, as prominently as it would
  have reported a success. No other cutoff, α, threshold, subset of cities or extra window may be offered as confirmation of it.
- **Not completed:** fewer than 850 valid events, or changed registered values. No score is computed, and the report says that the
  test did not finish.
- Paper profit or loss cannot rescue either case.

If H1 is supported, it means the recalibrated odds were better calibrated at 14:00. It does not mean they make money.

## 9. The one permitted repair: confirming the new rule wording
**The exact text of the Weather Company rules is not in this repository, so it is unconfirmed here.** The repository records only that
those rules name The Weather Company and start on 2026-08-14. The station phrases in `[stations]` were read from NWS rules. The parser
assumes the old sentence with the source swapped, and marks that path as unconfirmed.

The collector stores each day's rule text word for word. Before sealing, someone must read a real one, correct the parser and the
station phrases to match, and commit that with the real text as a test fixture. Sealing refuses until then. The commit may change only
how the text is recognised. It may not change the criteria in §4, and no price or outcome may be used in making it.

If the new contracts no longer ask for one station's highest temperature on one day, v4 is cancelled and reported as cancelled.

**Repair made on 2026-12-22 (UTC), before any capture.** The rule text of the 30 open contracts for that day in the five cities was read.
The assumed sentence was wrong, so the parser pattern and the station phrases were corrected. The contracts still ask for one station's
highest temperature on one day, and their codes name the same five stations as v3 (CLIMDW, CLIMIA, CLIAUS, CLILAX, CLIPHL). No price
or result was used. §1 to §8 and the registered values are unchanged. Details: `docs/settlement-regimes.md`.

## 10. Known limits
- Capture times come from the clock of the machine that runs the collector. Pushing the repository is what gives them an outside date.
- The window runs from January to August. Autumn is not tested.
- Quotes are hourly candle closes without depth, as in v3. If Kalshi publishes the 14:00 candle more than five minutes late, a live
  capture uses the one before it, where v3's archive would have had the later one.
- City-days lost because the computer was off are assumed to be unrelated to the outcome.
