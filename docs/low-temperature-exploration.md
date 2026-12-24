# Exploration: v7's method on daily low-temperature markets

2026-12-24. **Exploratory, not registered, and not profitable.** Written down so that a failed attempt is not hidden.

After v7 had used up the daily highs of every US city, the same method was tried on the daily lows, which no version had touched. With the sign of every temperature flipped, a low
becomes a high and v7's code runs unchanged. Decisions were made at 21:00 the evening before and at 02:00, local time.

24 cities were split in two before any result was opened. The method was built on 12: Atlanta, Boston, Dallas, Denver, Houston, Las Vegas, Minneapolis, New York, Philadelphia, San Diego,
Louisville and San Francisco. Every week from 2026-09-25 to 2026-12-21 was predicted from earlier days only.

| Decision | Boards | Market | v7's method | Difference, 95% CI | Pretend trades, edge of 1 cent |
|---|---|---|---|---|---|
| 21:00 | 874 | 1.127 | 1.107 | −0.0205 [−0.0405, +0.0011] | 1,054, +0.2 cents each, a day +3 [−27, +34] |
| 02:00 | 1,041 | 1.052 | 1.008 | −0.0446 [−0.0626, −0.0244] | 974, −1.7 cents each, a day −18 [−46, +8] |
| Both | 1,915 | 1.086 | 1.053 | −0.0336 [−0.0509, −0.0149] | 2,028, −0.7 cents each, a day −16 [−68, +34] |

**The odds are better than the market's, and trading on them does not pay.** The gap between the buying and the selling price averages 6 cents at 21:00 and 11 cents at 02:00.

The best-looking corners were at 21:00: boards with a gap of up to 3 cents (163 trades, +4.1 cents) and trades where real trading at that price was seen within half an hour (208 trades with an
edge of 2 cents, +3.8 cents). Both intervals include zero, and they are the best of 22 ways of cutting the same trades.

**The other 12 cities were not opened.** They were to be used only if the first 12 showed a clear profit, and they did not. Their results are still unread.
