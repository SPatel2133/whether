# Experiment v8 pre-registration: does the edge survive the cost of trading, on days nobody has seen?

Status: **withdrawn 2026-12-24, before its first day.** The owner decided against a test of three months. No test day was looked at. The rest of this document is unchanged and says what was planned.

It had been registered the same day, with a first test day of 2026-12-26 and a last of 2027-03-26. The method, its fitted numbers and the trading rules are frozen. Nothing in §2 and §3 may change after
this commit. Any departure is reported as a deviation.

The values are frozen in the `[registered]` tables of `configs/v8-future.toml`. The sha256 of their canonical JSON is
`8c34396c6fb41103bc172f6511d66cee6df354526a7bb96fda22b4e395480e51`. They include the sha256 of the method's code and of the fitted numbers in `evidence/v8-future/models.json`,
`ea163afcd35f22598069ee475b306f719b634b1480209d6928b72ae2193bcded`.

## 0. The question
v7's odds beat the market's in six unseen cities, but buying at the listed price showed no profit there. A second look (§1) says why: the market does come round to v7's view during the day, by less than
it costs to get in. A patient order, which waits at the best buying price instead of paying the listed one, saves most of that cost.

**Would frozen signals, traded with patient orders, end above zero?** No real money is involved, and a yes would not promise a profit afterwards.

## 1. What was explored first
Daily highs at 08:00 and 11:00, boards with an average price gap of up to 2 cents, 2026-08-28 to 2026-12-21, forward only. In the 18 cities the method was built on it was refitted weekly. In v7's six exam
cities only the odds sealed before scoring were used. Intervals redraw whole weeks.

| After all costs, one contract | 18 building cities | 6 exam cities |
|---|---|---|
| Signals | 5,455 | 779 |
| **Pay the listed price,** cents per trade | +3.0 [+1.0, +5.0] | +0.4 [−4.5, +5.4] |
| worth at the market's own midpoint one hour later | −1.2 [−1.5, −1.0] | −1.5 [−2.3, −0.5] |
| worth at the midpoint seven hours later | +2.1 [+0.2, +3.9] | −0.7 [−4.6, +3.5] |
| **Patient order,** filled within an hour | 59% | 61% |
| cents per filled order | **+4.2 [+2.0, +6.4]** | **+4.2 [−0.8, +9.9]** |
| Control: the opposite side, same rule | −7.0 [−8.7, −5.1] | −3.4 [−9.7, +2.1] |

Also looked at, on the same boards:
- **No simple rule does it.** None of 27 rules without a weather model (buying the favourite, selling the tails, sharpening the market's odds and so on) made a profit that could be told from zero.
  Neither did the lean without the weather model (+0.2 cents, at the 100-contract fee).
- **It is not a matter of speed.** With every forecast and report arriving 10 to 30 minutes later than assumed, paying the listed price still made +2.7 cents.
- **The prices were real.** In 1,200 sampled signals, someone traded on our side at our price or better within an hour in 91% of cases. The size is small.
- **It has been shrinking.** Patient orders in all 24 cities made 262 cents a day in September, 140 in October, 108 in November and 12 in December.

**These numbers are flattered.** About 40 versions of the odds were compared on these days, patient orders were chosen after seeing them work, and the exam cities are no longer blind. That is the reason for this
test.

## 2. What is frozen
- **The odds:** v7's method (`forecast_lab/edge.py`), fitted once on all settled days of all 24 cities up to 2026-12-21 (9,368 city-day-hours). Fitted once on October 27 and left alone for eight weeks it had done
  nearly as well as with weekly refits. The training rows are kept outside the repository. Their sha256 is in the config.
- **A signal:** two minutes after the decision, on a board with an average price gap of up to 2 cents, a range and side where the frozen odds expect at least 1 cent at the listed price after Kalshi's taker fee.
- **A patient order:** one contract at the best buying price on our side at that moment, without a fee, cancelled after 60 minutes. It counts as filled only if real people then traded at a **strictly better**
  price for us, so that our place in the queue cannot matter.
- **The listed price:** one contract at the ask, with the fee of a one-contract order, rounded up to the cent.
- Everything is held to settlement.

## 3. The test
- **Days:** 2026-12-26 to 2027-03-26, 13 weeks. **Cities:** the 24 in the config.
- **Q1, the main question:** patient orders are profitable if the whole 95% interval of profit per calendar day is above zero. Days without a trade count as zero.
- **Q2, only after a yes:** the same for the listed price.
- The interval redraws whole 7-day blocks, 10,000 times, seed 20260813. Fewer than 1,000 settled busy boards give no answer.
- **Secondary, changing neither answer:** the odds against the market's; and daily lows at 21:00 (`forecast_lab/lows.py`, fitted on 12 cities, gap up to 3 cents, edge of 2 cents), a weak lead that was the best of 22 cuts.
- **Nothing is scored before the end.** Sealing refuses to run until the last day is over, and scoring runs once.

**Chance of passing Q1,** simulated from the 17 weeks seen: 0.95 if the profit is as seen (134 cents a day), 0.38 if it is half of that, 0.12 if a quarter, 0.03 if there is none. At December's level it would most likely miss.

## 4. Order of work, from 2027-03-28
Nothing has to run before then, because every source keeps its past.
1. `python scripts/v8_future.py download`, rerun until it says done. The forecast site has hourly and daily limits.
2. `python scripts/v8_future.py seal`, then commit the seal.
3. `python scripts/v8_future.py tape`, the real trades after each sealed signal.
4. `python scripts/v8_future.py score`, once, and report the answers whichever they are.

The whole order was run once on 2026-12-22 in four cities to check that it works. That day is not part of the test.

## 5. Known limits
- A real order would have been part of the market. It could have changed what others did, and nobody can check that afterwards.
- One contract a signal. Others traded a median of 7 contracts on our side within 15 minutes, so this could carry tens of dollars a day at most.
- Kalshi does not accept residents of Canada, so this is research and not a plan to trade.
- Fees and settlement source are those of December 2026. If Kalshi changes either, or starts charging for patient orders on these markets, the report says so.
- The method has seen January to March only in five cities, and the frozen numbers do not adapt to a forecast centre changing its model, apart from each forecast's own recent misses.
- Open-Meteo's archive of single runs reaches back to April 2026 today. If it is cut to less than three months, the test cannot be scored as registered.
