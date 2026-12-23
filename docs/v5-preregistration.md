# Experiment v5 pre-registration: a better weather model

Status: **registered 2026-12-23, before any forecast or observation from the test days was downloaded.** The model was frozen first. Nothing in
§2 to §5 may change after this commit. Any departure is reported as a deviation.

The values below are frozen in the `[registered]` tables of `configs/v5-weather.toml`. The sha256 of their canonical JSON is
`8c4fe53fbaeb5bd3513d4b2d79998380c174299a846ff8d3220ca0b75b57b019`. They include the sha256 of the frozen model,
`badd808ac3434b9ae2cbb7f644232313c5ef16b95f39f5d82c3afb1f30127bd8`.

## 0. What this is about, and what it is not
v3's weather model trails the market by 0.46 to 0.62 nats. It uses one GFS MOS run and allows highs below temperatures that have already been
observed. v5 replaces it. The question is only whether the new weather model is **better than the old one**.

**It is not a claim to beat the market.** The exploration says that it does not, and that adding it to the market's odds does not help (§1).

## 1. What was explored first
Both models on v3's own test events (2025-06-24 to 2026-08-13), with the new model trained only on days before them. The variant was chosen on
2025-01-01 to 2025-06-23. Reproduce with `scripts/v5_weather.py explore`; output in `evidence/v5-weather/exploration.json`.

| Local time | Events | Market | Old weather | New weather | New − old, 7-day 95% CI |
|---|---|---|---|---|---|
| 08:00 | 1,139 | 1.0771 | 1.5327 | 1.3484 | −0.1843 [−0.2495, −0.1271] |
| 11:00 | 1,139 | 0.9447 | 1.4384 | 1.2485 | −0.1900 [−0.2603, −0.1256] |
| 14:00 | 1,139 | 0.5777 | 1.1989 | 0.9787 | −0.2202 [−0.2909, −0.1465] |

In Los Angeles there was no gain at 08:00 and 11:00. Mixed with the market's odds, the new model got a weight of about 0 at every hour, and the
mixture was no better than the market's own sharpened odds.

**The baseline is exact.** The code that reruns the old model gives v3's saved odds for all 150 events checked at each hour, with no difference.

## 2. The two models
**Old:** v3's weather model for each city and hour, with the numbers it was scored with (`evidence/v3/<city>-<hour>/model_manifest.json`), the
newest GFS MOS run that is at least 7.5 hours old, and v3's observation features.

**New** (`forecast_lab/nbm.py`), one model per hour for all five cities:
- **Forecast:** the National Blend of Models, model NBS in the IEM archive. The newest run with a high for the day, and the newest run with
  temperatures. A run counts 3 hours after its issue time.
- **Reports:** METAR up to 10 minutes before the cutoff, to a tenth of a degree C, with the six-hour highs that lie inside the day.
- **The high is the larger of two things:** what has been observed so far, with a bump of −1 to 2 °F, and the peak still to come. The peak is
  normal around NBM's high, shifted by city, season, how far the temperature is off the forecast, its last-hour change and the gap between NBM's
  high and its warmest remaining hour. Its width follows NBM's own spread. A second bell, 2.5 times as wide, allows for surprises.
- **Training:** 5,840 city-days, 2023-06-01 to 2026-08-13, on the official NWS highs. Frozen in `evidence/v5-weather/model.json`.

## 3. The test
- **Events:** the 641 boards of the past-days check, 2026-08-14 to 2026-12-21, in Chicago, Miami, Austin, Los Angeles and Philadelphia. An event
  counts at an hour if both models have their inputs.
- **Measure:** log loss of each model's odds for the board's temperature ranges, floored at 0.0001. Δ = new − old.
- **H1, the only confirmatory hypothesis:** at **08:00**, the cutoff that v1 to v3 registered, Δ ≤ −0.05 and the upper end of the 95% interval is
  below 0. The interval is a 7-day block bootstrap, 2,000 repetitions, seed 20260813, as in v3 and v4.
- **Secondary:** the same comparison at 11:00 and 14:00, Δ by city, the 3-day and 14-day intervals, and the market's log loss at each hour for
  scale. None of these changes the answer to H1.
- If fewer than 500 events can be scored at an hour, no score is computed.

**Chance of passing**, simulated from the explored events (640 events): 0.996 if the true gain is the explored one, 0.66 if it is half of that, and
0.04 if there is none.

## 4. What has been seen from the test days
- **Results:** they were opened on 2026-12-23 for the past-days check, which scored only the market's odds at 14:00. One day's settled value was
  displayed (Los Angeles, 2026-10-22). No weather model was involved.
- **Forecasts and observations:** none was downloaded before this commit.
- **Official highs:** the archive sends whole years, so a first download contained them up to 2026-12-21. They were not used or displayed and were
  deleted. The downloader now drops them before anything is stored.

The results existed before this registration, so this is weaker evidence than a test on future days.

## 5. Order of work
1. Commit this document, the config, the code and the frozen model.
2. Download the test days' forecasts and reports.
3. Seal both models' odds, and commit the seal.
4. Score once, and report the answer whichever it is.

## 6. Known limits
- The new model predicts the official NWS high. These events settled on The Weather Company's figure for the same stations, which can differ. The
  old model has the same handicap.
- NBM changes over time. The frozen model learned from several versions of it.
- The lags of 3 hours and 10 minutes are assumptions. Neither archive records when a product could first be read.
