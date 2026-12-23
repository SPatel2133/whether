# Past-days check: the 14:00 gain mostly disappeared on later days

**Registered answer: not worth it.** On 641 settled events from 2026-08-14 to 2026-12-21, recalibrated 14:00 odds beat the raw odds by only
0.0032 nats, 95% CI [−0.0142, +0.0079]. The rule fixed before the download says that a gain below 0.005 means the live test (v4) is not worth
eight months. **Recommendation: drop v4 before its first day.** v4 is still registered and has not started; the owner decides.

Rules, and what had already been seen: [docs/past-days-check.md](../../docs/past-days-check.md).

## Result
| | v3 at 14:00, exploratory | This check |
|---|---|---|
| Events | 1,139 | 641 |
| Δ log loss (negative means recalibration helped) | −0.0187 | **−0.0032** |
| 7-day 95% CI | [−0.0274, −0.0104] | [−0.0142, +0.0079] |

Mean log loss was 0.4523 raw and 0.4491 recalibrated. To count as "held", Δ had to be −0.01 or lower with the whole interval below 0. Neither is
true. With 3-day blocks the interval is [−0.0149, +0.0093], and with 14-day blocks [−0.0118, +0.0059].

## How sure is this?
- **Fairly sure that the gain is not as large as v4 assumed.** If it were 0.0154 nats, this answer would come out about 4% of the time, and the
  interval just excludes that value.
- **Not sure that there is no gain.** Zero is inside the interval, and so is the 0.01 that v4 asks for. If the true gain were exactly 0.01, this
  answer would come out about 20% of the time.
- **v4 would probably fail.** With this measured gain and nothing else assumed, it would pass about 18% of the time.
- It is weaker evidence than a live test, because the results existed before the rules were written.

## By city, for context only
| City | Events | Δ here | Δ in v3 at 14:00 |
|---|---|---|---|
| chi | 128 | −0.0054 | +0.0005 |
| mia | 128 | −0.0042 | −0.0090 |
| aus | 128 | +0.0077 | −0.0287 |
| lax | 129 | −0.0200 | −0.0273 |
| phil | 128 | +0.0062 | −0.0143 |

Austin had v3's largest gain and went the other way here. Los Angeles stayed strong, but choosing the best of five cities afterwards is the kind of
selection this check was meant to rule out. It is not a finding.

## What was done
1. The rules, code and chances were committed in `35fa358`, before any of this data was downloaded.
2. 650 boards were downloaded: 3,900 contracts and 110,938 hourly prices. Kalshi's rate limit refused one request five times; a rerun fetched it.
3. The boards were audited without results: 641 were usable. The other nine are from 2026-08-14 and 2026-08-15, the first days of the new
   settlement source. Their rules leave out the station code or the space before it. The permitted parser repair was not used.
4. The predictions were sealed and committed in `c70150f`, with a hash of the unopened results.
5. They were scored once, on 2026-12-23 at 04:52 UTC. No event was dropped after sealing. One settled value (Los Angeles, 2026-10-22) reads
   "70° to 71°" instead of a number. Exactly one contract won, so it counts; without it Δ is −0.0030.
6. Separate code that shares nothing with the scorer recomputed the result from the stored boards. The mean is the same and the interval agrees to
   within 0.0003.

**Deviations:** none. One test was added after registration (`f3baba7`). No registered file changed.

## What it cannot say
- Whether v3's lead was luck, being the best of three cutoffs, or whether the change of settlement source in August ended it.
- Whether the gain comes back in spring, which is not in these 130 days.

## Files
`predictions.jsonl` and `seal.json` (frozen before scoring), `evaluation_rows.jsonl`, `outcomes.jsonl`, `summary.json` (the score), `power.json` (the
chances computed beforehand). Raw Kalshi payloads are not committed.
