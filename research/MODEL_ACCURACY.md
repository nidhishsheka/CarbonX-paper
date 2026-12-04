# CarbonX paper version: every model and its measured accuracy

Measured 4 December 2026 on the paper version (tag paper-v3 plus this file). There are three kinds of data, and they mean different things:

- **Real data.** NYC LL84 2024, the UCI Steel Industry Energy Consumption dataset, and the CEA v22.0 database. These numbers are evidence about the method.
- **Simulated data with planted truth.** The full simulated database (`data/simulate_all.py --plants 120 --days 720`) plus the CEA import. The simulator knows the right answer, so these numbers show whether a model *recovers* it. They say nothing about real markets.
- **Hand-written questions** for the chatbot.

## 1. Real data

| Model | Task | Accuracy | Baseline | Verdict |
|---|---|---|---|---|
| **CatBoost peer benchmark** (NYC, 12,183 buildings) | Predict a building's annual t CO₂e | MAE 188.0 ± 14.5 t, R² 0.736 ± 0.065 over 20 splits; published split MAE 194.4 t, R² 0.677 | Random forest MAE 196.1 t; training median 430.1 t | Best model; beats the random forest in 18 of 20 splits |
| Split-conformal 90% interval (same model) | Range for a building's emissions | Coverage 89.8% ± 1.1%, mean width 898 t | Nominal 90% | Calibrated overall; per type from 45% (hospitals) to 99% |
| Mondrian interval (per group) | Same, one width per group | Coverage 90.1%; pooled small types 89.5% (was 74.1%) | Shared width | Fixes most of the per-type gap, +6% width |
| Conservative baseline (interval lower bound) | Avoid over-crediting | 5.7% of buildings over-credited | Point baseline: 45.6% | About 8 times fewer over-credited buildings |
| **CatBoost steel energy model** (faculty, UCI steel plant) | 15-minute energy use | MAE 11.14 kWh, R² 0.641; daily R² 0.416 | Weekly schedule R² 0.638; random forest 0.639 | No meaningful gain over a weekly schedule |
| Steel temporal interval | Daily energy range | Coverage 94.5% | Nominal 90% | Slightly conservative |

E1 and E3 (absolute vs intensity crediting on the CEA stations) are accounting identities, not predictive models, so they have no accuracy figure. They are verified exactly instead (Section 7 of the methodology).

## 2. Simulated data with planted truth

| Model | Task | Accuracy | Baseline / truth | Verdict |
|---|---|---|---|---|
| Price forecast (app, next day) | Next-day credit price | MAE ₹2.79, skill −0.2% over 60 backtest days | Last price, MAE ₹2.79 | Does not beat "tomorrow = today", so the app shows the last price |
| Market-intelligence forecast (lab) | Daily log return | MAE 0.0595, skill +8.2%, direction right 65.8% of days | Random walk MAE 0.0648 | Small real edge on the lab market |
| Demand elasticity | Price elasticity of demand | 2SLS −1.39 (first-stage F 78) | True −1.20; OLS −0.80 | 2SLS is close; OLS is biased toward zero, as expected |
| Regime detection | Calm vs volatile days | Agreement 61.4% | Always guessing the common regime: 61.4% | No skill |
| Anomaly detection, rules | Planted wash trades, spikes, bursts | AUC 0.958, precision 0.31, recall 0.44 | 264 flagged | Good ranking, weak on wash trades (recall 0.23) |
| Anomaly detection, Isolation Forest | Same | AUC 0.972, precision 0.53, recall 0.76 | 264 flagged | Best recall; wash-trade recall 0.99 |
| Anomaly detection, ensemble | Same | AUC 0.977, precision 0.51, recall 0.73 | 264 flagged | Best AUC |
| Causal lab, naive comparison | Effect of renewable adoption on emission intensity | −30.2% (error −12.9 points) | True effect −17.2% | Badly biased; interval misses the truth |
| Causal lab, best estimators | Same | Difference-in-differences −17.2% (error 0.0 points); AIPW with pre-period outcome −17.9% (−0.7) | True −17.2% | All 13 adjusted estimators' intervals contain the truth |
| Neural lab: LSTM / GRU / TFT | Next month's emissions per plant (log) | MAE 0.0461 / 0.0459 / 0.0459; 67% better than persistence | Ridge regression 0.0457 | Tie with ridge: Diebold–Mariano \|t\| ≤ 0.61, no significant difference |
| TFT 80% interval | Monthly range | Coverage 76.6% | Nominal 80% | Slightly narrow |
| Emissions intelligence (Insight) | Plant-month emissions | Best ML (random forest) median error 2.6%; unseen plants: linear 5.1%, CatBoost 19.0% | Physics model 1.2% | ML does not beat the physics model, because the simulator is built from that physics |

## 3. The chatbot (Agent page, offline rule-based mode)

| Test | Questions | Result |
|---|---|---|
| Routing on the built-in set (`app/agent/eval.py`) | 40 | 40 correct (100%) |
| Documentation retrieval, built-in set | 12 + 3 off-topic | hit@1 100%, hit@3 100%, off-topic rejected 3/3 |
| **Routing on new held-out questions** (`research/agent_heldout_eval.py`) | 40 | **27 correct (67.5%)** |
| **Retrieval, held-out** | 10 + 3 off-topic | **hit@1 50%, hit@3 60%**, off-topic rejected 3/3 |

The built-in set was written alongside the rules, so its 100% is an upper bound. The held-out questions were written afterwards, in ordinary phrasing ("how many carbon credits are in my account", "who is selling credits right now"), and are the honest figure. Most misses are questions that match no rule and fall back to documentation search. The mode with a language model (an API key) was not evaluated.

## 4. Not scored (no accuracy to report)

- **Risk score:** fixed weights chosen by judgement, not fitted.
- **Reference price:** a bounded rule.
- **Emission trend forecast on the Outlook page:** a linear trend with no backtest in the code.
- **Digital twin:** accounting, not prediction.

These should be described as rules or heuristics in the paper, not as models.

## Reproduce

```bash
python3 data/simulate_all.py --out cc_full.db --plants 120 --days 720 --force --admin-password x
python3 scripts/import_cea.py --db cc_full.db
python3 -m app.agent.eval                        # chatbot, built-in set
python3 research/agent_heldout_eval.py           # chatbot, held-out set
python3 -m app.neural.run --db cc_full.db --preset full
python3 research/nyc_repeated_splits.py --splits 20
python3 research/nyc_mondrian.py --splits 20
```
The price, market-intelligence, causal and insight figures come from those services' own evaluation functions, run on `cc_full.db` (`app.ml.forecast.get_price_prediction`, `app.services.market_ai.lab`, `app.causal.evaluation.true_att` with `app.services.causal.causal_study`, `app.intelligence.backtest`).
