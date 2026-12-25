# v7: better odds than the market in six new cities, but no edge shown where one could trade

**Registered answers: yes, and no.** In six cities the method was never tried on, its odds were better than the market's. Pretend trades ended $10 ahead, which is not
distinguishable from zero. A look at where the gain sits shows that it comes from thinly traded boards. Rules: [docs/v7-preregistration.md](../../docs/v7-preregistration.md).
Registered in `1747d09`, sealed in `5c564ac`, scored once on 2026-12-24.

## The registered exam
1,314 predictions in Denver, Newark, New York, San Diego, Louisville and Trenton, 2026-08-28 to 2026-12-21. Every week was predicted by a method fitted on 18 other cities, on
earlier days only. Lower log loss is better.

| | Market | v7 | v7 − market, 7-day 95% CI |
|---|---|---|---|
| **Both hours (Q1)** | 0.949 | 0.914 | **−0.0347 [−0.0637, −0.0059]** |
| 08:00 | 0.995 | 0.958 | −0.0364 [−0.0691, −0.0065] |
| 11:00 | 0.906 | 0.873 | −0.0330 [−0.0624, −0.0035] |

- **Q1, does it beat the market? Yes.** The interval lies below zero. Five of six cities agree; Denver does not.
- **Q2, would it have made money? Not shown.** 1,525 pretend trades made 0.7 cents each after fees, $10.00 in total: +8.6 cents a day [−35.5, +49.3].

## Why the yes is weaker than it looks
Exploratory, after scoring. The market's odds are midpoints between the buying and the selling price. Where those are far apart, the midpoint is a poor statement of what anyone
believes, and easy to improve on paper.

| Average gap between the two prices | 18 building cities: Δ, cents per trade | 6 exam cities: Δ, cents per trade |
|---|---|---|
| Up to 2 cents | −0.0232 [−0.0313, −0.0146], +3.6 | **+0.0153 [−0.0185, +0.0562], −0.7** |
| 2 to 4 cents | −0.0197 [−0.0342, −0.0021], +1.0 | −0.0373 [−0.0610, −0.0124], +0.6 |
| Over 4 cents | (29 boards) | −0.0729 [−0.1200, −0.0301], +3.3 |

In Newark, San Diego, Louisville and Trenton the gap averaged 11 to 15 cents. **On the boards one could trade at a fair price, the gain of the building cities did not appear.** With 459
predictions that is not proof of the opposite either. One Louisville day (2026-11-23), on which both the market and v7 were sure of the wrong range, accounts for the whole
+0.0153.

## Attempts to break it
From `scripts/v7_recheck.py`, committed before any result was opened ([output](exam-recheck.txt)). An independent recount agrees.
- Without Trenton, Q1's interval touches zero: −0.0284 [−0.0611, +0.0019].
- Five minutes later the pretend trades lose 10 cents a day, with one cent added to each price 5 cents.
- The placebo, last week's lean, is far worse than the market, as it should be.

## What it was built on
On the 18 building cities the same code, forward only, gave −0.0222 [−0.0311, −0.0134] and +3.0 cents a trade ([rehearsal.json](rehearsal.json)). About 40 variants had been compared on
those days, so that number is flattered.

## Limits
- All of these days had settled before the registration, and they are the calendar days the method was chosen on. Only days after 2026-12-24 can settle the question.
- One contract at the listed price is assumed.
- One San Diego board (2026-11-17) settled without a single winner and does not count.
- **Departures from the registration:** none in the rules. The last forecasts were downloaded in three stretches of days at once.
