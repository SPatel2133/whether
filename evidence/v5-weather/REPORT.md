# v5: the new weather model is better than the old one

**Registered answer: supported.** At 08:00, on 636 events from 2026-08-14 to 2026-12-21, the NBM-based weather model has a log loss of 1.333, against
1.501 for v3's weather model. Δ = −0.167 nats, 95% CI [−0.235, −0.099]. The bar was −0.05 with the interval below 0.

**It does not beat the market,** which scores 0.979 on the same events. The new model closes about a third of the gap.

Rules, and what had already been seen: [docs/v5-preregistration.md](../../docs/v5-preregistration.md).

## Result
| Local time | Events | Market | Old weather | New weather | New − old, 7-day 95% CI | Meets the bar |
|---|---|---|---|---|---|---|
| **08:00, the registered test** | 636 | 0.979 | 1.501 | **1.333** | **−0.167 [−0.235, −0.099]** | **yes** |
| 11:00, secondary | 636 | 0.878 | 1.362 | 1.297 | −0.065 [−0.135, +0.009] | no |
| 14:00, secondary | 636 | 0.454 | 1.105 | 0.901 | −0.204 [−0.297, −0.113] | yes |

- **At 11:00 the gain is not established.** It is a third of what the exploration showed, and the interval includes 0. Nothing in this test says
  why.
- At 08:00 the answer is the same with 3-day blocks [−0.238, −0.099] and 14-day blocks [−0.223, −0.116].
- The share of the old model's gap to the market that is closed: 32% at 08:00, 13% at 11:00, 31% at 14:00.

New − old by city, for context only:

| Local time | chi | mia | aus | lax | phil |
|---|---|---|---|---|---|
| 08:00 | −0.160 | −0.178 | −0.140 | −0.266 | −0.092 |
| 11:00 | −0.176 | +0.054 | −0.165 | +0.006 | −0.045 |
| 14:00 | −0.265 | −0.137 | −0.189 | −0.348 | −0.082 |

## How sure is this?
- The gain at 08:00 is large and holds in every city, and it is close to what the exploration found on 1,139 earlier events (−0.184).
- The results of these days existed before the registration, so this is weaker evidence than a test on future days. The model was frozen before
  any forecast or observation from these days was downloaded.
- In the exploration, mixing this model with the market's odds did not help at any hour. That was not tested again here.

## What was done
1. The rules, the code and the frozen model were committed in `6c06e88`.
2. The forecasts and reports for the test days were downloaded: 30 files from the IEM archive.
3. Both models' odds were sealed and committed in `4b461e3`. Five of the 641 boards have no usable NBM forecast and are left out, all from
   2026-11-04.
4. They were scored once, on 2026-12-23 at 05:47 UTC.
5. Separate code that shares nothing with the scorer gives the same three differences, with intervals that agree to within 0.003.

**Deviations:** none.

## Files
`model.json` (the frozen model), `exploration.json`, `predictions.jsonl` and `seal.json` (frozen before scoring), `evaluation_rows.jsonl`,
`summary.json` (the score). Forecasts, reports and prices are not committed.
