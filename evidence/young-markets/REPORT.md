# Are young markets beatable? No.

Rules: [docs/young-markets-check.md](../../docs/young-markets-check.md), registered in `de31f17`. Predictions sealed in `60bbad4`, scored once on 2026-12-24.

In 13 cities whose markets launched in January and February 2026, pretend trades in the first 28 days **lost 2.4 cents each** [−5.1, +0.4] over 1,317 trades. The registered answer is no.

| | Trades | Cents per trade, 95% interval | Model − market, log loss | Mix − market |
|---|---|---|---|---|
| **Young,** days 1 to 28 | 1,317 | **−2.4 [−5.1, +0.4]** | +0.155 | +0.022 |
| at a price where real people traded within the hour | 1,249 | −3.3 [−6.1, −0.4] | | |
| **Grown up,** days 57 to 84 | 1,599 | −4.0 [−6.3, −1.4] | +0.269 | +0.069 |

A separate recount agrees. The first week came out even (−0.2 cents, 319 trades).

## Why August had looked so good
The idea came from four cities launched in August 2026, where sealed v7 trades made +10.5 cents each in the first four weeks (115 trades). Two things differ:
- **Those boards were barely priced.** The gap between the buying and the selling price averaged 63 cents in weeks 1 and 2 and 12 cents in weeks 3 and 4. The January launches started at 6 cents and were at 3 from week 2.
- **The model here is weaker.** v7's forecasts are not archived before April 2026, so v5's weather model was used.

So this says that these launches could not be beaten with that model. It does not show what v7 would have done. On the 60 young trades with a price gap above 8 cents the result was +13 cents, too few to mean
anything, and picked after looking.
