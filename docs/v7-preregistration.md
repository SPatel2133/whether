# Experiment v7 pre-registration: learn how far to lean away from the market

Status: **registered 2026-12-24, before any price, station reading or result of the exam cities was downloaded.** The method's code was frozen first. Nothing in §2 and §3
may change after this commit. Any departure is reported as a deviation.

The values are frozen in the `[registered]` tables of `configs/v7-forward.toml`. The sha256 of their canonical JSON is
`2b21906c6c47a238c509e2c962761fa0df83790a18d29916ffafd5d166e63066`. They include the sha256 of the code of the method:
- `forecast_lab/blend.py`: `58a51675e3fe3ef0c3b6a1f8f3b095c90b4c43b919d223a0465f6c72ffdf03ec`
- `forecast_lab/edge.py`: `e3ea6ca07e5a1cf76f1b076e11141c0259dae80e54093c67e6fda11f356b8922`

## 0. The questions
v6 forecast the weather, mixed its odds with the market's by one fixed weight, and failed in 13 new cities. v7 changes three things: it learns directly how far to lean away from
the market, it learns from 18 cities, and it is refitted every week on earlier days. The test asks, in this order:
1. **Does it beat the market?** Are its odds better than the market's own?
2. **Would it have made money?** Only if the first answer is yes: do pretend trades at the listed prices end above zero after fees?

No real money is involved. A yes to the second question would describe past prices. It would not promise a profit.

## 1. What was explored first
On the 18 cities of v3 to v6, all of whose results were already open. About 40 variants of the inputs, the lean and the trading rule were compared, first on held-out weeks and then
forward only. The first idea, terms for each city, did not help and was dropped. So were LAMP and GFS MOS, and patient orders at the bid, which lost money.

The registered method on those cities, 2026-08-28 to 2026-12-21, every week predicted from earlier days only (`scripts/v7_forward.py rehearse`):

| Local time | Predictions | Market | v7's weather model | v7 | v7 − market, 7-day 95% CI |
|---|---|---|---|---|---|
| Both | 4,131 | 0.920 | 1.038 | 0.898 | −0.0222 [−0.0311, −0.0134] |
| 08:00 | | 0.969 | 1.090 | 0.952 | −0.0174 [−0.0265, −0.0085] |
| 11:00 | | 0.871 | 0.987 | 0.844 | −0.0270 [−0.0376, −0.0166] |

6,301 pretend trades made +3.0 cents each, 164 cents a day [+47, +284]. **These numbers are flattered,** because the method was chosen on the same days. v6 looked good on its
own cities too.

## 2. What is frozen
**Weekly refit.** Each block of seven days from 2026-08-28 is predicted by a method fitted on the 18 training cities only, on days at least two days before the block. The exam
cities' own results are never used.

**Step 1, a weather model** (`PeakModel`): v6's shape of the day's high, trained on the range the high fell in. Its inputs are v6's, and also
- how far each centre's forecast has missed so far that day, against what is usual for the station and hour;
- wind, cloud and humidity at the station, and NBM's cloud, rain, wind and humidity for the next nine hours;
- the 06Z runs of ICON, ARPEGE, AIFS, IFS, GFS and Canada's RDPS and HRDPS, each only after a delay slightly longer than Open-Meteo's own published time (4.5 to 6.8 hours);
- NOAA's probability table (NBP) of its 07Z run.

**Step 2, the lean** (`Lean`): odds ∝ market^a × (model / market)^b × a shift and a stretch, with nine numbers in all, fitted on odds that step 1 gave blind.

**The trades:** two minutes after the cutoff, buy YES at the ask or NO at one minus the bid, one contract, where v7's odds expect at least 1 cent after Kalshi's taker fee. Every
trade is held to settlement.

## 3. The exam
- **Cities:** Denver, Newark, New York, San Diego, Louisville and Trenton. No version has been run on Denver, Newark, San Diego, Louisville or Trenton. v1 to v3 studied New York on days up to 2026-08-13; none of its later
  days has been opened, except one result shown by accident (2026-09-18), which is left out.
- **Days:** 2026-08-28, the first day with boards in all six, to 2026-12-21. **Hours:** 08:00 and 11:00 local time. At most 1,390 predictions.
- **Q1:** Δ = log loss of v7 − log loss of the market, over both hours. Yes if the upper end of the 95% interval is below 0.
- **Q2:** pretend profit per day, all cities and both hours. Yes only if Q1 is yes and the lower end of the 95% interval is above 0.
- Intervals are 7-day block bootstraps, 2,000 repetitions, seed 20260813. Odds are floored at 0.0001. Boards count under the same conditions as in v6.
- **Secondary, changing neither answer:** both hours, each city, and `scripts/v7_recheck.py exam`.
- With fewer than 1,000 predictions no score is computed.

**Chance of passing,** simulated from the rehearsal (Q1 / Q2): 0.92 / 0.63 if the gains are as seen, 0.50 / 0.24 if they are half of that, 0.06 / 0.02 if there are none.

## 4. What has been seen from the exam cities
Station names, the number of boards and the wording of their rules. The 06Z forecasts were downloaded just before this commit; they hold no reading, price or result.

## 5. Order of work
1. Commit this document, the config and the code.
2. Download readings, the other forecasts and prices. Results go to a separate file that sealing never opens.
3. Seal the odds and the trades, and commit the seal.
4. Score once, and report both answers whichever they are.

## 6. Known limits
- The exam's days had settled before this registration, and they are the same calendar days the method was chosen on, in other cities. A mild month for forecasters anywhere is
  a mild month everywhere. Only future days can remove that doubt, so a yes here still needs a test on days after 2026-12-24.
- Newark, New York and Trenton are close to each other and to Philadelphia.
- One contract at the listed price is assumed. How many could be had is unknown.
