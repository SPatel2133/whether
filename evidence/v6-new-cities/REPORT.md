# v6: a much better weather model that still adds nothing to the market

**Registered answers: no and no.** On 13 cities that no earlier version had used, mixing the model's odds with the market's was not better than the market alone, and
the pretend trades lost money. Rules: [docs/v6-preregistration.md](../../docs/v6-preregistration.md). Registered in `1843f43`, sealed in `fb10075`, scored once on
2026-12-23 (US Eastern).

## The registered test
3,324 predictions, 2026-08-14 to 2026-12-21, at 08:00 and 11:00 local time. Lower log loss is better.

| | Market | Model | Mix | Mix − market, 7-day 95% CI |
|---|---|---|---|---|
| **Both hours (Q1)** | 0.927 | 1.143 | 0.933 | **+0.0063 [−0.0010, +0.0140]** |
| 08:00 | 0.976 | 1.207 | 0.992 | +0.0167 [+0.0075, +0.0263] |
| 11:00 | 0.878 | 1.078 | 0.874 | −0.0040 [−0.0115, +0.0040] |

- **Q1, does it add information? No.** The interval does not lie below zero. At 08:00 the mix was worse than the market.
- **Q2, would it have made money? No.** 2,511 pretend trades lost 2.0 cents each after fees, $50.90 in total: −39.5 cents a day [−89.5, +8.2].

## The five explored cities had said otherwise
There, the same code had given −0.0157 [−0.0259, −0.0044] nats and +3.2 cents a trade, and all fifteen trading rules tried had been positive. It did not carry over.
Those cities had been looked at many times, the model has terms fitted to each of them, and the registered rule was the best of the fifteen. This is what the
untouched cities were for.

## Attempts to explain it away
From `scripts/v6_recheck.py`, committed before any result was opened. An independent recount agrees with both answers.
- **Trading later or dearer** makes it worse: −51.8 cents a day at ten minutes, −58.9 with one cent added to every price.
- **Leaving out one city** does not rescue it. Dallas and Phoenix alone looked good, which is not evidence with 13 cities to choose from.
- **Two halves:** +18.5 cents a day to October 17, then −96.5 [−157.4, −41.8]. The model's own error stayed level. The market's fell from 1.01 in September to 0.85 in
  December. No fault was found in the inputs.
- **Placebo,** the odds of a week earlier: far worse, as it should be. So the model does know something. The market already knew it.

## What did improve: the weather model
Not part of the registration, computed after scoring with `scripts/v6_against_v5.py`. Both models had been frozen before any reading, price or result of these cities
was downloaded, and neither was trained on them.

| Local time | Predictions | v5 | v6 | v6 − v5, 7-day 95% CI |
|---|---|---|---|---|
| Both | 3,315 | 1.391 | 1.143 | −0.248 [−0.298, −0.202] |
| 08:00 | 1,651 | 1.416 | 1.208 | −0.208 [−0.251, −0.167] |
| 11:00 | 1,664 | 1.366 | 1.078 | −0.288 [−0.356, −0.228] |

**v6 is better in all 13 cities** and closes about half of v5's gap to the market (0.927).

## Limits
- All of these days had settled before the registration, so this is weaker evidence than a test on future days.
- One contract per trade at the listed price. How many could be had is unknown.
- Three HRRR runs were missing from the archive and were left blank. 26 predictions fell out because the rules of August 14 did not name a station, 26 for missing inputs
  and 4 for missing prices.
- **Departures from the registration:** none in the rules. The downloads were interrupted by rate limits, so prices were asked for more slowly and forecasts partly in reverse
  order of days.

These 13 cities are now used up for testing this idea.
