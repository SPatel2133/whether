# Settlement regimes

Kalshi has settled these temperature series from two sources. They are kept apart everywhere in this project.

| Regime | Source named in the rules | Event dates | Rule wording |
|---|---|---|---|
| `NWS` | National Weather Service, Climatological Report (Daily) | up to 2026-08-13 | read from archived contracts in v1 to v3 |
| `TWC` | The Weather Company | from 2026-08-14 | read from 30 open contracts on 2026-12-22 |

## How an event gets its regime
- A contract belongs to the one source its rule text names. A text that names both sources, or neither, is `UNKNOWN` and the event is
  excluded as `missing_rule_evidence`. So is an event whose contracts name different sources (`MIXED`).
- A config accepts one regime (`regime`, NWS by default). Events from the other one are excluded as `other_regime`.
- Fitting, evaluation, backtests and pooling stop with an error if they are handed rows from another regime, or cities whose configs
  disagree.
- Under `TWC`, every contract's text must match the known sentence in full, including the event date. Anything else is excluded as
  `unknown_rule_wording`. If Kalshi changes the sentence, events are lost instead of mislabelled.

One rule is stricter for old data too: a text naming both sources used to count as NWS and is now rejected. In v3 the last event in
every city whose rules named the NWS was 2026-08-13, so no later text names both. Whether an earlier text did could not be checked when
this was written, because the raw Kalshi cache was not available.

## The Weather Company wording
On 2026-12-22 (UTC) the rule text of the 30 open contracts for that day, six in each v4 city, was read from Kalshi's public API. Only
rule text and contract terms were kept; prices were dropped unseen, and no result existed yet. All 30 use one sentence, which
`RE_TWC_RULE` in `forecast_lab/contracts.py` spells out. The tests rebuild each sentence and compare it with the hash of the real one
(`tests/fixtures/weather_company_rules.json`).

| City | Station in the new rules | v3 station |
|---|---|---|
| chi | Chicago (CLIMDW) | Chicago Midway |
| mia | Miami (CLIMIA) | Miami International Airport |
| aus | Austin (CLIAUS) | Austin Bergstrom |
| lax | Los Angeles (CLILAX) | Los Angeles Airport |
| phil | Philadelphia (CLIPHL) | Philadelphia International Airport |

The codes are those of the NWS climate reports for the same stations, so what changed is who reports the temperature, not where.

The parser first carried a guess: the NWS sentence with the source swapped. The guess was wrong. Because it was strict, it would have
rejected every event, which is how a wrong guess is meant to fail.

**Still unknown.** The text does not say which hours the day covers or how fractions of a degree are rounded. It does say that the final
value can differ from preliminary readings, and that Kalshi sets a last fair price if no data arrives. An event settled that way has no
single winner, so scoring drops it.

## If the wording changes again
The collector prints `unknown_rule_wording` and still stores the text word for word, so no day is lost.
1. Set `TWC_WORDING_CONFIRMED = False` in `forecast_lab/contracts.py`. Sealing refuses while it is.
2. Read the new text. Correct `RE_TWC_RULE` and, if needed, the phrases under `[stations]` in `configs/v4-live-1400.toml`.
3. Update the fixture and `TWC_RULE` in `tests/synth.py`, and set the flag back to `True`, in one commit.
4. Use the rule text only. Do not open prices or results while doing this (`docs/v4-preregistration.md` §9).
