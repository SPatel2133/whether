# v9: with Google's forecast, three yeses on unseen past days

**Registered answers: yes, yes and yes.** In 13 cities, on 100 days no version had opened, Google's WeatherNext 3 made the weather model better, the combined odds beat the market of that time, and pretend trades ended
above zero after fees. It is the first version to pass all three. It describes May to August 2026, before today's sharper market, and it rests on forecasts that Google published later. Rules:
[docs/v9-preregistration.md](../../docs/v9-preregistration.md). Registered in `5ede498`, sealed in `a7d1eca`, scored once on 2026-12-24.

## The registered test
2,577 predictions, 2026-05-06 to 2026-08-13, at 08:00 and 11:00 local time. Lower log loss is better.

| Log loss | v7's inputs | With Google | Change, 7-day 95% CI |
|---|---|---|---|
| **Weather model alone (Q1)** | 1.154 | 1.109 | **−0.0445 [−0.0627, −0.0262]** |
| Combined with the market | 1.049 | 1.035 | −0.0141 [−0.0223, −0.0062] |
| The market | 1.081 | 1.081 | |

- **Q1, is the weather model better with Google? Yes,** by 3.9%. Ten of 13 cities agree; Dallas, Houston and San Antonio get worse.
- **Q2, do the combined odds beat the market of that time? Yes:** −0.0454 [−0.0608, −0.0303], in all 13 cities.
- **Q3, would it have made money? Yes, on paper:** 6,232 pretend trades made 4.7 cents each after fees, 290 cents a day [+202, +372].
- The weather model alone does not beat the market: +0.0288 [−0.0073, +0.0623].

## Attempts to break it
Exploratory, after scoring (`scripts/v9_recheck.py`, [output](recheck.json)). An independent recount gives the same log losses. The trades below pay the harsher fee of a one-contract order.

| | Trades | Cents each, 95% CI |
|---|---|---|
| With Google | 5,326 | +4.7 [+3.1, +6.2], $250 in 100 days |
| Without Google | 4,265 | +3.2 [+1.5, +4.9] |
| 10 minutes late | 5,411 | +4.2 [+2.7, +5.6] |
| Every price 2 cents worse | 5,326 | +2.7 [+1.1, +4.2] |
| Boards with a price gap of at most 2 cents | 3,781 | +4.8 [+2.9, +6.7] |
| Without the five best days | 5,045 | +3.9 [+2.3, +5.4] |
| The opposite side of every trade | 5,320 | −10.1 [−11.7, −8.5] |
| **Learned from earlier days only, with Google** | 4,676 | **+3.9 [+1.7, +5.9]** |
| Learned from earlier days only, without Google | 3,333 | +1.7 [−0.9, +4.3] |

71% of the days ended up. All four months were positive.

## What it does not show
- **Nobody could have traded this in May to August.** WeatherNext 3 came out on 2026-08-31. Its forecasts for these days were made later, by a version that Google says had learned only from earlier years.
- **Today's market is sharper.** Its log loss fell from about 1.08 to 0.88 around 2026-09-25. On the days since then, forward only and with Google's real publishing times, the combined odds are still ahead
  (−0.020 [−0.032, −0.008]) and pretend trades made +2.5 cents [+1.1, +3.9]. Those days have been used many times, so that is a hint and not a test. December alone is not clear: +3.0 cents [−0.2, +7.5].
- **It is small.** One contract each time is about $2.50 a day. How many contracts could be had at the listed price is unknown.
- The registered fits also learned from later days. The earlier-days-only rows show that this is not where the result comes from.

## Deviations and corrections
- None in the rules. The archive lacks a few forecast runs (one 00Z, one 15Z, one empty 12Z HRRR and four 06Z sets); the frozen method treats them as missing, as before. 23 of 2,600 predictions had no usable prices or inputs.
- The registration says that v7 blends eight weather models. With Canada's RDPS and HRDPS it is ten, and with Google eleven.
- WeatherNext 3 data: Google DeepMind, CC BY 4.0.
