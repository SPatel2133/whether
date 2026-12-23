# The past-days check: did the 14:00 pattern hold on settled days that no test has used?

Status: **registered 2026-12-22, before any of its data was downloaded.** Nothing in §2 to §5 may change after this commit, except for
the repair in §5. Any other departure is reported as a deviation.

The values below are frozen in the `[registered]` tables of `configs/past-days-1400.toml`. The sha256 of their canonical JSON is
`9625975fa9458a768cc964a1bb014efa0f3df3c1fd951e03c01b462d3cfd2693`. Sealing and scoring refuse to run if it changes.

## 0. Why, and how much it can prove
v3 found by exploring that recalibrated 14:00 odds beat the raw odds. v4 is registered to test that on future days, from January to August
2027. Before spending eight months on it, this check runs the same test on the 130 days since v3's data ended.

**It is weaker evidence than v4.** The results already existed when these rules were written, so a reader has to trust §1. In v4 nobody can
have seen them. This check is a separate experiment. It changes nothing in v4's registration, and v4 never uses these days.

## 1. What has already been seen
**No result from these days in the five cities is known to have been looked at, so no event is left out for that reason.** Checked on
2026-12-22:
- **This repository:** no file and no commit names a real event from these days in the five cities.
- **Logs of earlier sessions on this computer:** 5,766 files, 385 of them compressed. They name later events only for New York, which is not
  in this check. The same search does find earlier days, so it works. One New York result (2026-09-18) was displayed in November and
  again during this search.
- **The session that wrote this:** it read contracts for 2026-12-22 while they were open, and collected four of that day's boards for v4's
  rehearsal. It printed no prices and no results. That day is not in this check.

**What cannot be ruled out.** In November 2026, v3 downloaded full contract lists, and the archive then reached to about 2026-09-18. Those
files held results for these cities. v3's code set those days aside by settlement source before labelling or scoring, the files are gone,
and no evidence file contains a number from them. The logs found may not be all the logs there ever were.

There is also nothing left to tune: α, the cutoff, the cities and the pass mark were all fixed by v3 and v4.

## 2. The test
The same as v4 (`docs/v4-preregistration.md` §1 to §4 and §6), with one paired comparison per event:
- **Events:** daily highest temperature in Chicago, Miami, Austin, Los Angeles and Philadelphia, **2026-08-14 to 2026-12-21**. 130 days, at
  most 650 events, all settled on The Weather Company.
- **Odds:** the last hourly quotes at or before 14:00 local time. `market_raw` is the normalized midpoint. `market_recal_pooled` raises it to
  α = 1.281918531631442 and normalizes again. α is not refitted.
- **Δ:** mean log loss of the recalibrated odds minus mean log loss of the raw odds. Negative means that recalibration helped.
- **Interval:** 95%, 7-day block bootstrap, 2,000 repetitions, seed 20260813.
- **Eligible:** v4's rules, contract and quote conditions (§4, points 3 to 5). Dropped after sealing: v4's outcome conditions.

Differences from v4: the quotes are read from Kalshi's records afterwards instead of being captured on the day, no weather data is
downloaded, there is no paper trading, and there is a third possible answer.

## 3. The three possible answers
| Answer | Rule | What it means for v4 |
|---|---|---|
| **Held** | Δ ≤ −0.01 and the upper end of the interval is below 0 (v4's own rule) | v4 is worth running |
| **Not worth it** | Δ > −0.005 | recommend dropping v4 before its first day |
| **Inconclusive** | anything else | this check does not settle it; the user decides, knowing v4's chance from §4 |

**Why −0.005.** If this check measures a gain of 0.005 and nothing else is assumed, v4 has about a 1 in 4 chance of passing. Below that
gain, the chance is lower still. That is too little for eight months of collecting.

If fewer than **500** events can be scored, there is no answer at all, and the report says so.

## 4. The chances, computed before any data
From v3's published 14:00 results only: `scripts/past_days_check.py power`, saved in `evidence/past-days-1400/power.json`. Each row is 5,000
simulated checks with 650 events. With 500 events, "held" at −0.0154 falls to 0.64.

| True Δ (nats) | Held | Inconclusive | Not worth it |
|---|---|---|---|
| 0 (no gain) | 0.03 | 0.17 | 0.80 |
| −0.0050 | 0.17 | 0.35 | 0.48 |
| −0.0100 | 0.43 | 0.37 | 0.20 |
| −0.0125 | 0.57 | 0.32 | 0.11 |
| **−0.0154 (v4's planning value)** | **0.72** | 0.24 | 0.04 |
| −0.0187 (v3 headline) | 0.85 | 0.14 | 0.01 |

So if the gain is what v4 was planned on, this check still has a 28% chance of not saying "held".

What the measured Δ would mean for v4, with 1,000 v4 events and nothing else assumed:

| Measured Δ | 0 | −0.0050 | −0.0075 | −0.0100 | −0.0125 | −0.0154 | −0.0187 | −0.0250 |
|---|---|---|---|---|---|---|---|---|
| Chance that v4 passes | 0.08 | 0.25 | 0.36 | 0.49 | 0.61 | 0.74 | 0.86 | 0.97 |

## 5. Order of work
1. Commit this document, the config, the code and the chances.
2. **Download.** Boards and results go into separate files. Only counts are printed, and the results file stays closed.
3. **Audit** the boards without results: how many city-days are usable, and why the others are not.
4. **Seal** the predictions, with a hash of the unopened results, and commit the seal.
5. **Score once.** The scorer refuses without a committed seal, if anything registered changed, or if a score exists.
6. Report the answer as it comes out, whichever it is.

**The one permitted repair.** The rule text was read only on 2026-12-22, and Kalshi may have worded it differently in earlier weeks. If the audit
finds text or price formats that the parser does not recognise, their recognition may be corrected before sealing, without opening the results,
and the report says so. The conditions themselves may not change.

After scoring, no other cutoff, α, city, date range or subset may be presented as a result of this check. Δ per city and the 3-day and 14-day
intervals are reported for context and decide nothing.

## 6. Known limits
- The results existed before the rules (§0, §1).
- 130 days cover late summer to early winter. Spring is not tested, and v4 would cover January to August.
- If the check fails to hold, it cannot say whether v3's lead was luck or whether the change of settlement source in August ended it.
- Quotes are hourly closes without depth, as in v3 and v4.
