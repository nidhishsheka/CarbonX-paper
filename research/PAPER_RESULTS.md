# CarbonX paper version: results for the paper

Every number here comes from a script in this repository. Re-run the scripts to reproduce it:

| Experiment | Script | Output folder | Runtime |
|---|---|---|---|
| E1 Absolute vs intensity baselines on CEA stations | `research/cea_intensity_experiment.py` | `research/intensity_results/` | ~2 s |
| E2 Robustness of the NYC peer benchmark (repeated splits) | `research/nyc_repeated_splits.py --splits 20` | `research/robustness_results/` | ~6 min |
| E3 Where the "reduced" generation went (whole grid) | `research/cea_leakage_experiment.py` | `research/leakage_results/` | ~3 s |
| E4 Per-group (Mondrian) conformal intervals | `research/nyc_mondrian.py --splits 20` | `research/mondrian_results/` | ~6 min |
| Original single-split benchmark (faculty) | `research/train_government.py` | `research/government_results/` | ~20 s |

Data: CEA CO2 Baseline Database for the Indian Power Sector v22.0 (SHA-256 `f2341efe…eb4860`), and NYC LL84
building disclosures for report year 2024 (checksums in `research/data/dataset_checksums.json`).

---

## E1. Absolute baselines credit lower output, not cleaner output

**Setup.** All 214 grid-connected stations that report positive net generation and CO2 in both FY 2023-24
(the baseline) and FY 2025-26. FY 2023-24 is also the CCTS baseline year. Each station's target is a
reduction r applied to one of two baselines:

- Absolute rule (original CarbonX): C_abs = (1 − r)·E_b − E_a
- Intensity rule (CCTS-style): C_int = ((1 − r)·I_b − I_a)·Q_a, with I = E/Q

Here E is absolute CO2 (t) and Q is net generation (MWh). The two rules differ by an exact identity:

  C_abs − C_int = (1 − r)·I_b·(Q_b − Q_a)   (the *output effect*)

The output effect is credit awarded for generating less, however cleanly the station ran. The script
asserts this identity for every station.

**Results, FY 2023-24 → FY 2025-26** (`intensity_results/summary.csv`):

| Target r | Surplus, absolute | Surplus, intensity | Surplus only under absolute | Credits issued, absolute (Mt) | Credits issued, intensity (Mt) | Share of absolute credits from output effect |
|---:|---:|---:|---:|---:|---:|---:|
| 0% | 151 | 102 | 81 | 102.19 | 14.48 | 91.6% |
| 2% | 141 | 51 | 114 | 85.09 | 7.28 | 95.2% |
| 5% | 115 | 16 | 107 | 63.46 | 3.01 | 97.6% |
| 10% | 73 | 5 | 69 | 36.23 | 0.79 | 99.2% |
| 15% | 43 | 1 | 43 | 23.32 | 0.17 | 100.0% |

- At r = 2% (close to notified CCTS cuts), the 141 stations in absolute surplus had a median
  **−11.7% change in generation and +0.4% change in CO2 intensity**. They became slightly dirtier per MWh and
  still earned credits.
- Total generation of these 214 stations fell 5.0%. Demand is met by the grid as a whole, so output a
  station does not generate is largely generated elsewhere. The absolute rule credits this shifted
  generation as if it were a reduction, which is leakage.
- The FY 2024-25 robustness check shows the same pattern (`summary.csv`, 217 stations; at r = 2%, 90
  absolute surpluses against 46 intensity surpluses).
- Figures: `fig_output_vs_intensity_r02.png` and `fig_output_vs_intensity_r15.png`.

**In the app.** `scripts/import_cea.py` imports the 217 stations with data for FY 2023-24 and a later year as
*reported* establishments in the sector "Thermal Power (CEA)". That sector uses the intensity rule (`Sector_Basis`) with a
2% target (`--target` to change it). Net generation is stored per compliance year in `Output_Record`. Each station's CO₂
goes through the normal pipeline: activity record, then lineage record, then review, then four-eyes issuance. The yearly
neutrality cycle, issuance eligibility, report, risk score and agent all read the same allowance
(`compliance.allowance_detail`). The `/intensity` page reproduces the E1 row for r = 2% exactly
(141 vs 51 stations; 85,091,897 t vs 7,277,803 t), and `tests/test_paper_version.py` checks this.

**Caveats to state.**
- Power generation is not a CCTS obligated sector. The CCTS targets cover industries such as cement,
  aluminium, chlor-alkali, pulp & paper, refineries, petrochemicals and textiles.
- The 2% target in the app is illustrative and is not a notified target.
- CEA station data are supplied by the utilities. The CEA disclaimer limits use to "general information,
  planning and policy analysis".

## E3. The credited "reductions" reappeared elsewhere on the grid

**Setup.** This uses the same workbook and the same years. The supply side covers every station row, grouped by fuel, plus the
grid totals for renewables, imports and captive power from sheet *Results*. These add up to the published change in total supply
to within 3.2 TWh (0.2%). The target is r = 2%.

**Results** (`leakage_results/summary.json`, `fig_supply_change.png`):

| FY 2023-24 → FY 2025-26 | Value |
|---|---|
| Total supply (incl. renewables, imports, captive) | +6.5% (1,655 → 1,761 TWh) |
| Change by source | renewables +84.8 TWh, hydro +33.2, nuclear +6.5, imports +3.8, captive +2.5; coal −18.1, gas −5.4, lignite −3.5 |
| Generation given up by the 141 stations in absolute-rule surplus | 108.0 TWh |
| Generation gained by every other fossil station (14 new since the baseline included) | 86.3 TWh |
| CO₂ change of those 141 stations | −101.5 Mt |
| CO₂ change of the whole fossil fleet | **−16.5 Mt** (1,188 → 1,172 Mt) |
| Credits issued under the absolute rule | **85.1 Mt**, 5.2× the fleet's actual reduction |
| Credits issued under the intensity rule | **7.3 Mt**, below the fleet's actual reduction |
| Fleet CO₂ intensity | 0.964 → 0.972 t/MWh (slightly dirtier) |

**Reading.** India's power demand grew. The fossil fleet's output fell only 2.2%, because renewables and hydro took most of the
growth. Within the fleet, generation moved between stations: the stations the absolute rule rewards gave up 108 TWh, while other
fossil stations gained 86 TWh. The absolute rule therefore issues credits for 85 Mt when the atmosphere saw 16.5 Mt less from the
fleet. Most of what it credits came back as other stations' emissions. The intensity rule issues less than the observed fleet
reduction.

**Limits.** This is aggregate accounting. Without dispatch data it cannot say *which* station's output replaced which. Hydro
depends on rainfall, and two years is a short window. The claim is that the absolute rule's credits exceed the fleet's observed
reduction five-fold. It is not a causal estimate of leakage.

## E2. The peer benchmark over 21 property-disjoint splits

**Setup.** The pipeline is identical to `train_government.py`: same cleaning (12,183 properties), the same
15/10/15% test, calibration and validation partitions, hyperparameters tuned per split on validation, and a
split-conformal 90% interval. The published split (seeds 42/43/44) is **reproduced exactly**, with MAE
194.36 t and coverage 87.69%. Twenty further splits use seeds 1000 onwards.

**Results, 20 additional splits** (mean ± sd, with [min, max]; from `robustness_results/summary.json`):

| Metric | Value |
|---|---|
| CatBoost MAE (tCO2e) | 188.0 ± 14.5 [162.2, 214.4] |
| CatBoost R² | 0.736 ± 0.065 [0.564, 0.847] |
| Random forest MAE (tCO2e) | 196.1 ± 17.5 |
| Median baseline MAE (tCO2e) | 430.1 ± 27.5 |
| CatBoost better than random forest | 18 of 20 splits |
| 90% interval coverage | 89.8% ± 1.1% [87.7%, 92.6%] |
| Splits with coverage below 90% | 12 of 20 |
| Mean interval width (tCO2e) | 898 ± 56 |
| Over-credited share at 0% true reduction, point baseline | 45.6% ± 1.4% |
| Over-credited share at 0% true reduction, conservative (lower-bound) baseline | 5.7% ± 0.6% |
| Under-credited tonnes at 10% true reduction, point → conservative | 68.4k → 108.9k t |

- The published 87.7% coverage sits at the low end of the range. On average the interval achieves its
  nominal 90%, so the published split was unfavourable rather than the method being miscalibrated.
- **Coverage is marginal, not per property type** (`subgroup_coverage.csv`, pooled over 21 splits,
  types with ≥ 50 test rows). Multifamily housing reaches 93.7% and K-12 schools 96.3%. Several types fall
  far short: hospitals 45%, parking 52%, **manufacturing/industrial plants 60%**, non-refrigerated warehouses
  61%. Industrial sites are the ones an Indian deployment would care about most, and they are where the
  interval is least reliable. Conditional (per-type, Mondrian) conformal calibration is the obvious next step.
- The conservative baseline cuts over-crediting about eightfold, but under-credits real reductions by
  roughly 60% more tonnes. That trade-off is a design choice and should be presented as one.

## E4. One interval width per group instead of one for all

**Setup.** This uses the same 21 splits and the same fitted model as E2. Split-conformal prediction gives a 90% guarantee *on
average over all buildings* (marginal). Mondrian conformal prediction (Vovk et al., 2005) calibrates a separate width per group,
so the guarantee holds within each group.

**Calibrating each type on its own is not possible with this data.** Only three types (Multifamily Housing, K-12 School,
Office) have at least 30 calibration buildings in every split, and Hotel has that in 13 of 21. The groups are therefore those
large types, each with its own width, and **one pooled group for the 64 smaller types**, with its own width.

**Results** (mean ± sd over 20 further splits; `mondrian_results/summary.json`, `per_type.csv`, `fig_coverage_by_type.png`):

| | One width (E2) | Width per group |
|---|---|---|
| Overall coverage | 89.8% ± 1.1% | 90.1% ± 1.2% |
| Coverage, pooled small types | **74.1% ± 3.5%** | **89.5% ± 3.2%** |
| Coverage, large types | 93.6% ± 0.9% | 90.2% ± 1.1% |
| Types (≥ 50 pooled test rows) below 85% | 18 of 33 | 8 of 33 |
| Worst type | Hospital 45% | Urgent care 76% (Hospital 78%) |
| Manufacturing/industrial plants | 60% | 79% |
| Mean interval width | 898 t | 949 t (+6%) |
| Over-credited share, conservative baseline, 0% true reduction | 5.7% | 5.9% |

**Reading.** One shared width hides a split: large residential and school buildings are over-covered (94–96%), while
heterogeneous types such as hospitals, parking, clinics and factories are badly under-covered. Calibrating per group restores
nominal coverage for the pooled group as a whole. It roughly halves the shortfall for the worst types, at a 6% average cost in
width and with no loss in the over-crediting protection. A gap remains *within* the pool: hospitals and factories still sit near
78–79%, because the pool mixes easy and hard types. Closing it needs more calibration data per type (more years, or a larger
calibration share) or a difficulty-scaled score. For an Indian deployment, the lesson is that per-type validity has to be shown,
not assumed.

**In the app.** `/benchmark` runs the model and can save the result against an establishment and compliance year
(`Benchmark_Prediction`). `/benchmark/model` shows this table and the per-type coverage. With `CARBONX_BENCHMARK_CAP=1`,
a saved benchmark caps that year's *issuable surplus* at floor((lower bound − emissions) / 1 t). It never changes a
deficit. The cap is off by default because the model is NYC-trained and not validated for Indian establishments.
With it off, a benchmark never changes credits, and a test enforces both behaviours.

## Policy grounding (cite primary sources before submission)

- The CCTS compliance mechanism sets GHG emission-intensity targets per obligated entity, with
  FY 2023-24 as the baseline year and 2025-26 and 2026-27 as the first compliance years.
- Entities that beat their target earn Carbon Credit Certificates. Entities that miss it must surrender
  credits to cover the shortfall.
- The penalty in the app (2 × the recent volume-weighted trade price per missing credit, `CARBONX_PENALTY_MULTIPLE`) follows what was reported for the
  2025 draft GEI target rules. Confirm it against the final notified rules (MoEFCC, Gazette) before citing.
- Compliance years in the app run April to March and are named by the year they end in (2026 = FY 2025-26), as in the
  CEA database and the CCTS (`CARBONX_YEAR_START_MONTH`, default 4).

Secondary sources used so far (replace with the Gazette notifications where possible):
ICAP, *Indian Carbon Credit Trading Scheme* (icapcarbonaction.com/en/node/1140); Down To Earth, *India sets first-ever GHG
emission intensity targets under CCTS*; Argus Media, *India consults industries on emission intensity targets* (23 April 2025);
Columbia CGEP, *India* (energypolicy.columbia.edu/publications/india/).

## Threats to validity

- **E1** uses one country's power sector, two compliance years, station-level totals and utility-reported
  data. It measures how much credit each rule assigns; it cannot measure true abatement.
- **E3** is aggregate accounting over two fiscal years without dispatch data. It bounds what the credits could
  represent; it is not a causal estimate of leakage.
- **E4** gives a per-group guarantee for the large types and for the pooled small types as a whole, not for each small type.
- **E2** is cross-sectional, for one year and one city, using self-reported data. It has no future-year
  test, and coverage is marginal only.
- Credits in the app are simulated. There is no registry, verifier or approved methodology.
