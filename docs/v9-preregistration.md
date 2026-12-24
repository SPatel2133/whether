# Experiment v9 pre-registration: does Google's forecast make the weather model better?

Status: **registered 2026-12-24, before any price, station reading, forecast or result of the test days was downloaded.** Nothing in §2 and §3 may change after this commit. Any
departure is reported as a deviation.

The values are frozen in the `[registered]` tables of `configs/v9-google.toml`. The sha256 of their canonical JSON is
`24c46c8e5f63d30728815cde8abf59aae4fde8943792f9b260c4c8e4686756f3`. They include the sha256 of the code of the method:
- `forecast_lab/blend.py`: `58a51675e3fe3ef0c3b6a1f8f3b095c90b4c43b919d223a0465f6c72ffdf03ec`
- `forecast_lab/edge.py`: `e3ea6ca07e5a1cf76f1b076e11141c0259dae80e54093c67e6fda11f356b8922`
- `forecast_lab/wnext.py`: `91d5895dc3c04b6f1dd637247cbe2c32e300ec53414e62d9fab3f86abe571c2c`

## 0. The questions
v7's weather model blends eight weather models with station reports. v9 adds one input, Google DeepMind's WeatherNext 3, and changes nothing else.
1. **Is the weather model better with it?** This is the main question.
2. **Do its odds, combined with the market's prices, beat the market of that time?**
3. **Would it have made money?** Only if the second answer is yes: do pretend trades at the listed prices end above zero after fees?

No real money is involved. The market of May to August 2026 is not today's market, which has become sharper since late September.

## 1. What was explored first
Google's forecast was compared on v7's 24 cities, 2026-08-28 to 2026-12-21, every week predicted from earlier days only. These days have been used many times, so the numbers are
flattered. The first version forgot to correct Google's average miss on training days before 2026-08-14 (weather model 1.009). With that repaired, and nothing else
tried in this form (`scripts/v9_google.py rehearse`, 5,445 predictions):

| Log loss, lower is better | v7 | v9 | Change, 7-day 95% CI |
|---|---|---|---|
| Weather model alone | 1.038 | 0.979 | −0.059 [−0.075, −0.044] |
| Combined with the market | 0.899 | 0.885 | −0.014 [−0.025, −0.004] |
| The market | 0.927 | 0.927 | |

From 2026-09-25 on the weather model still gains (1.027 to 0.970), while the combined odds hardly do (0.862 to 0.860). Three other uses of Google's forecast (its miss right now, together with NOAA's AI model, and shuffled as a
control) added nothing. Its 10th and 90th percentiles are not used here.

## 2. What is frozen
**The input:** the 64-member mean of the station temperature at 2 m, hour by hour, at the grid point (0.05 degrees) nearest the airport, from the newest run that started at least 7 hours 45 minutes before
the decision. Its highest value over the rest of the day is corrected by its own misses in that city and at that hour: days 2 to 45 back, half-life 10 days, pulled towards zero by two
days' weight. The model sees the difference from NBM's corrected high.

**Two weather models,** the same but for that column: `now` (v7's) and `google`. Both learn from the same settled days of v7's 24 cities, 2025-09-28 to 2026-12-21. For each week of the
test they are fitted without the days of that week and the three days on either side. The lean towards the market is v7's, fitted the same way for each.

**The trades** are v7's: two minutes after the cutoff, buy YES at the ask or NO at one minus the bid, one contract, where the combined odds expect at least 1 cent after the taker fee.

## 3. The test
- **Cities:** Atlanta, Boston, Dallas, Washington DC, Houston, Las Vegas, Minneapolis, New Orleans, Oklahoma City, Phoenix, San Antonio, Seattle and San Francisco.
- **Days:** 2026-05-06 to 2026-08-13. **Hours:** 08:00 and 11:00 local time. At most 2,600 predictions.
- **Why these are unseen:** the young-market check opened these cities up to 2026-05-05, and v6 opened them from 2026-08-14 on. New York is left out because v1 to v3 scored it in these
  months, and Denver because its contracts did not name a station and no day has been opened to check which one was meant.
- **Q1:** log loss of `google` alone − log loss of `now` alone, both hours. Yes if the upper end of the 95% interval is below 0.
- **Q2:** log loss of the combined odds with Google − log loss of the market. Yes if the upper end is below 0.
- **Q3:** pretend profit per day. Yes only if Q2 is yes and the lower end is above 0.
- Intervals are 7-day block bootstraps, 2,000 repetitions, seed 20260813. Odds are floored at 0.0001.
- **A board counts** if its six ranges fit together, its rules name the city and the National Weather Service's daily climate report, every range has a bid and an ask at the cutoff, and the weather inputs exist.
- **Secondary, changing no answer:** combined odds with and without Google, Google's weather model against the market, both hours, each city, boards with a price gap of at most 2 cents, and both weather
  models fitted on earlier days only (five cities).
- With fewer than 2,000 predictions no score is computed.

**Chance of a yes,** simulated from §1 for these 13 cities (Q1 / Q2 / Q3): 1.00 / 0.99 / 0.97 if the gains are as seen, 0.95 / 0.62 / 0.49 if they are half of that, 0.47 / 0.24 / 0.14 at a quarter, and 0.04 / 0.06 / 0.03
if there are none.

## 4. What has been seen from the test days
Nothing of these cities. The five original cities' weather on the same dates is part of the training data, outside each week's own gap. The stations were checked on days opened earlier (January to May 2026): the
winning range matched the station's highest report on 709 of 717 days.

## 5. Order of work
1. Commit this document, the config, the code and its tests.
2. Download forecasts, readings and prices. Results go to a separate file that sealing never opens.
3. Seal the odds and the trades, and commit the seal.
4. Score once, and report all answers whichever they are.

## 6. Known limits
- **Google's forecasts for these days were published later.** WeatherNext 3 came out on 2026-08-31. Google says its archive comes from versions trained only on earlier years. That is Google's statement; it cannot be checked
  here. The gain in §1 comes almost entirely from days with real publishing times.
- **The models also learn from later days.** That is fair for asking which weather model is better. For money it is kinder than real life; the earlier-days-only fits show how much.
- These markets settled on the National Weather Service's report, those in most of the training data on The Weather Company's.
- One contract at the listed price is assumed. How many could be had is unknown.
