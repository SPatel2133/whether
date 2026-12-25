# Check: are young markets beatable?

Registered 2026-12-24, before any price, reading or result of these days was downloaded. Only the launch dates were looked up.

**Where the idea comes from.** v7's sealed odds, in the four cities whose markets launched in late August 2026: pretend trades made +10.5 cents each in the first four weeks (115 trades, 95% interval +2.4 to
+20.3) and lost afterwards. That was noticed after scoring, so it proves nothing by itself.

**The fresh days.** 13 other cities launched between 2026-01-14 and 2026-02-11 (Atlanta, Boston, Dallas, Washington DC, Houston, Las Vegas, Minneapolis, New Orleans, Oklahoma City, Phoenix, San Antonio,
Seattle, San Francisco). No version has opened a day of theirs before 2026-08-14.

**Rules, fixed now.**
- **Young** = the first 28 days of each city's market. **Grown up** = days 57 to 84, for comparison.
- **Model:** v5's weather model, fitted again on the five original cities from 2023-06-01 to 2026-01-10 only, so it knows nothing from after the first launch. (v7 cannot be used: its forecasts are archived
  from April 2026 on.) It is weaker than v7.
- **Odds:** market and model multiplied with equal powers of one half.
- **Trades:** two minutes after 08:00 and 11:00 local time, buy at the listed price wherever those odds expect at least 1 cent after the fee of a one-contract order. One contract, held to settlement.
- **Answer:** young markets are beatable if the whole 95% interval of profit per trade over the young days is above zero. The interval redraws city-weeks, 10,000 times, seed 20260813.
- **Secondary:** the same for grown-up days; the difference; the odds against the market's; and only trades at whose price or better real people traded within an hour.
- Scored once.
