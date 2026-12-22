# Settlement regimes

Kalshi has settled these temperature series from two sources. They are kept apart everywhere in this project.

| Regime | Source named in the rules | Event dates | Rule wording |
|---|---|---|---|
| `NWS` | National Weather Service, Climatological Report (Daily) | up to 2026-08-13 | read from archived contracts in v1 to v3 |
| `TWC` | The Weather Company | from 2026-08-14 | **unconfirmed**: no real text is in this repository |

## How an event gets its regime
- A contract belongs to the one source its rule text names. A text that names both sources, or neither, is `UNKNOWN` and the event is
  excluded as `missing_rule_evidence`. So is an event whose contracts name different sources (`MIXED`).
- A config accepts one regime (`regime`, NWS by default). Events from the other one are excluded as `other_regime`.
- Fitting, evaluation, backtests and pooling stop with an error if they are handed rows from another regime, or cities whose configs
  disagree.
- Under `TWC`, every contract's text must match the assumed sentence in full, including the event date. Anything else is excluded as
  `unknown_rule_wording`. A guess that is wrong therefore loses events instead of mislabelling them.

One rule is stricter for old data too: a text naming both sources used to count as NWS and is now rejected. In v3 the last event in
every city whose rules named the NWS was 2026-08-13, so no later text names both. Whether an earlier text did could not be checked when
this was written, because the raw Kalshi cache was not available.

## What is unconfirmed
The parser assumes the NWS sentence with the source swapped:

> If the highest temperature recorded in *station* for *Month D, YYYY* as reported by The Weather Company, is *between a-b° / greater
> than n° / less than n°*, then the market resolves to Yes.

Nobody has compared that with a real contract. Also unknown: how the new rules name each station, which hours their day covers, and how
they round fractions of a degree. Records parsed this way carry `wording_confirmed: false` and the parser version
`rules-twc-v1-unconfirmed`, and v4 cannot be sealed while that is so.

## How to confirm it
1. Get a real rule text for each city. The v4 collector stores them word for word.
2. Compare it with `RE_TWC_RULE` in `forecast_lab/contracts.py` and the phrases under `[stations]` in `configs/v4-live-1400.toml`.
3. In one commit: correct both, add the real text to `tests/test_regimes.py`, and set `TWC_WORDING_CONFIRMED = True`.
4. Use the rule text only. Do not open prices or results while doing this (`docs/v4-preregistration.md` §9).
