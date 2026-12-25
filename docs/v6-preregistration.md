# Experiment v6 pre-registration: do blended weather odds add anything to the market's?

Status: **registered 2026-12-23, before any price, result or station reading of the 13 test cities was downloaded.** The model, the weights and the
trading rule were frozen first. Nothing in §2 and §3 may change after this commit. Any departure is reported as a deviation.

The values are frozen in the `[registered]` tables of `configs/v6-new-cities.toml`. The sha256 of their canonical JSON is
`444fa7f7eed8f1995eafbf742fbef2dda9cc0117eb5c84bf54d30f3f4bdcf4fa`. They include the sha256 of the frozen model,
`528fa9f52b5c1b70a6ad12fa6f4e7ccf7d0dc27c053ac0ec603dd10c61c5d392`.

## 0. The questions
v5's weather model was better than v3's, but added nothing to the market's odds. v6 gives the model fresher and more independent forecasts. The test asks,
in this order:
1. **Does it add information?** Are the market's odds, mixed with the model's, better than the market's odds alone?
2. **Would it have made money?** Only if the first answer is yes: do pretend trades at the listed prices end above zero after fees?

No real money is involved. A yes to the second question would describe past prices. It would not promise a profit.

## 1. What was explored first
On the five cities of v3 to v5 (Austin, Chicago, Los Angeles, Miami, Philadelphia). Designs were compared on held-out blocks of 2026-04-03 to 2026-08-13. The model
saw official highs up to 2026-08-13 only. These are its results on 2026-08-14 to 2026-12-21, from this test's own code:

| Local time | Predictions | Market | v5 | v6 | Mix | Mix − market, 7-day 95% CI |
|---|---|---|---|---|---|---|
| 08:00 | 634 | 0.976 | 1.334 | 1.078 | 0.964 | −0.0114 [−0.0256, +0.0027] |
| 11:00 | 642 | 0.877 | 1.297 | 0.949 | 0.857 | −0.0201 [−0.0307, −0.0092] |

v5's column is on the 632 and 636 events both models could score. At 14:00 v6 also beat v5 (0.609 against 0.901, market 0.454), but the mix was no better than the
market and every trading rule lost, so 14:00 is left out here.

**Pretend trades at 08:00 and 11:00 together:** 877 trades, +3.2 cents each, +21.5 cents per day [−3.4, +46.5]. That interval includes zero. Fifteen settings of the two
edges were tried and all were positive, from +0.9 to +3.3 cents per trade. **The registered setting is the best of the fifteen,** so its result is flattered.

These five cities were looked at many times. They cannot confirm anything, which is why the test uses other cities.

## 2. What is frozen
**The model** (`forecast_lab/blend.py`), one per hour, trained on the five cities. City terms are zero in a new city. As in v5 the high is the larger of what was
already observed and the peak still to come. The peak now comes from:
- NOAA's hourly National Blend of Models, the newest run whose own time stamp shows it was posted two minutes before the cutoff;
- the 00Z runs of ECMWF IFS and AIFS, ICON, UKMO, GFS and ARPEGE, and the newest HRRR run (09, 12 or 15Z) that is at least 105 minutes old;
- each forecast's own misses at that station and hour over the 25 days before, and yesterday's miss;
- hourly reports up to 5 minutes and five-minute readings up to 10 minutes before the cutoff.

**The mix:** market^a × model^b, scaled to add up to one. (a, b) is (0.8572, 0.3731) at 08:00 and (0.9242, 0.2856) at 11:00, fitted on five-city events before 2026-08-14.

**The trades:** two minutes after the cutoff, buy YES at the ask or NO at one minus the bid, one contract, where the model sees at least 5 cents and the mix at least 1 cent
after Kalshi's taker fee (rate for orders of 100 contracts). Every trade is held to settlement.

## 3. The test
- **Cities:** Atlanta, Boston, Dallas, Washington DC, Houston, Las Vegas, Minneapolis, New Orleans, Oklahoma City, Phoenix, San Antonio, Seattle and San Francisco. No earlier
  version used them. New York is out because v1 and v2 used it, and Denver because v3 planned to.
- **Days:** 2026-08-14 to 2026-12-21, 130 days, all settled on The Weather Company. **Hours:** 08:00 and 11:00 local time. At most 3,380 predictions.
- **A prediction counts** if the board's six ranges fit together, its rules name the registered station and The Weather Company, all six quotes exist at the cutoff and
  the model has its inputs.
- **Q1, adds information:** Δ = log loss of the mix − log loss of the market, over both hours. Yes if the upper end of the 95% interval is below 0.
- **Q2, pretend money:** profit per calendar day, all cities and both hours. Yes only if Q1 is yes and the lower end of the 95% interval is above 0.
- Intervals are 7-day block bootstraps, 2,000 repetitions, seed 20260813, as in v3 to v5. Odds are floored at 0.0001.
- **Secondary, changing neither answer:** both hours separately, each city, and the model alone.
- With fewer than 2,000 predictions no score is computed.

**Chance of passing,** simulated from the five-city days (Q1 / Q2): 1.00 / 0.96 if the gains are as explored, 0.80 / 0.44 if they are half of that, 0.04 / 0.01 if there
are none.

## 4. What has been seen from the 13 cities
Station names and the wording of one open contract each. Forecast files (NBM) were being downloaded when this was committed; they hold no observation, price or
result. The events had already settled, so this is weaker evidence than a test on future days.

## 5. Order of work
1. Commit this document, the config, the code and the frozen model.
2. Download readings, the other forecasts and prices. Results go to a separate file that sealing never opens.
3. Seal the odds and the trades, and commit the seal.
4. Score once, and report both answers whichever they are.

## 6. Known limits
- A pretend trade assumes that one contract could be had at the listed price two minutes later. How many more could be had is unknown.
- Open-Meteo records when a run started, not when it was published. The delays of 105 minutes for HRRR and at least 12 hours for the global runs are assumptions.
- The same weather can reach several of the cities. Whole weeks are resampled together to allow for that.
