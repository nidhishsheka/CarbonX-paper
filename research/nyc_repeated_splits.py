"""Experiment 2: robustness of the NYC peer benchmark over repeated property-disjoint splits.

The published result (train_government.py) uses one split (seeds 42/43/44). This script repeats the
same pipeline -- identical cleaning, partition sizes, hyperparameter grid, calibration and simulation --
over several split seeds, and checks that the original seeds reproduce the published numbers.

    python research/nyc_repeated_splits.py --splits 10

Outputs (research/robustness_results/): per_split.csv, summary.json, subgroup_coverage.csv
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
from catboost import CatBoostRegressor
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import GroupShuffleSplit
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder

from train_baseline import finite_quantile

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "robustness_results"
NUMS = ['largest_property_use_type_1', '_2nd_largest_property_use_1', '_3rd_largest_property_use_1',
        'year_built', 'number_of_buildings', 'occupancy']
CATS = ['primary_property_type_self', 'borough']


def load_clean(path, year=None):
    """Identical filters to train_government.py."""
    raw = pd.read_csv(path, dtype=str)
    yr = pd.to_numeric(raw.report_year, errors='coerce')
    counts = yr.value_counts()
    chosen = year or int(counts[counts >= 1000].index.max())
    d = raw[yr == chosen].copy()
    for col in NUMS + ['total_location_based_ghg']:
        d[col] = pd.to_numeric(d[col].str.replace(',', '', regex=False), errors='coerce')
    d = d[d.total_location_based_ghg.notna() & (d.total_location_based_ghg >= 0) & d.property_id.notna()]
    d = d[d.largest_property_use_type_1 > 0]
    d = d[d.parent_property_id.fillna('Not Available').isin(
        ['Not Available', 'Not Applicable: Standalone Property', '0', ''])]
    for col in ['alert_energy_meter_has_less', 'alert_energy_meter_has_gaps']:
        d = d[~d[col].fillna('').str.lower().isin(['yes', 'true'])]
    d = d[d.metered_areas_energy.fillna('').str.lower().isin(['whole building', 'whole property'])]
    d = d[~d.estimated_values_energy.fillna('').str.lower().isin(['yes', 'true'])]
    d = d.drop_duplicates().copy()
    d = d[~d.property_id.duplicated(keep=False)].reset_index(drop=True)
    for c in NUMS:
        d.loc[d[c] < 0, c] = np.nan
    d.loc[(d.occupancy > 100), 'occupancy'] = np.nan
    d.loc[(d.year_built < 1600) | (d.year_built > chosen), 'year_built'] = np.nan
    return d, chosen


def run_split(d, seeds, tune=True, fixed=None, return_parts=False):
    X = d[NUMS + CATS].copy()
    X[CATS] = X[CATS].fillna('Unknown').astype(str)
    y = np.log1p(d.total_location_based_ghg.to_numpy())
    idx, groups = np.arange(len(d)), d.property_id

    def split(ids, fraction, seed):
        a, b = next(GroupShuffleSplit(n_splits=1, test_size=fraction, random_state=seed)
                    .split(ids, groups=groups.iloc[ids]))
        return ids[a], ids[b]
    s1, s2, s3 = seeds
    remain, test = split(idx, .15, s1)
    remain, cal = split(remain, .10 / .85, s2)
    train, val = split(remain, .15 / .75, s3)
    med = X.iloc[train][NUMS].median().fillna(0)
    X[NUMS] = X[NUMS].fillna(med)

    cb = lambda depth, it: CatBoostRegressor(iterations=it, depth=depth, learning_rate=.05, loss_function='RMSE',
                                             random_seed=42, verbose=False, thread_count=4,
                                             allow_writing_files=False)
    if tune:
        tuning = []
        for depth in [4, 6, 8]:
            for it in [400, 800]:
                m = cb(depth, it)
                m.fit(X.iloc[train], y[train], cat_features=CATS)
                tuning.append({'depth': depth, 'iterations': it,
                               'mae': mean_absolute_error(y[val], m.predict(X.iloc[val]))})
        best = min(tuning, key=lambda r: r['mae'])
    else:
        best = fixed
    fit = np.concatenate([train, val])
    m = cb(best['depth'], best['iterations'])
    m.fit(X.iloc[fit], y[fit], cat_features=CATS)
    rf = make_pipeline(ColumnTransformer([
        ('nums', SimpleImputer(strategy='median'), NUMS),
        ('cats', OneHotEncoder(handle_unknown='ignore', sparse_output=False), CATS)]),
        RandomForestRegressor(n_estimators=300, min_samples_leaf=5, max_depth=18, n_jobs=4, random_state=42))
    rf.fit(X.iloc[fit], y[fit])

    actual = np.expm1(y[test])
    row = {'seeds': f"{s1}/{s2}/{s3}", 'depth': best['depth'], 'iterations': best['iterations']}
    for name, lp in {'Median': np.full(len(test), np.median(y[fit])), 'RandomForest': rf.predict(X.iloc[test]),
                     'CatBoost': m.predict(X.iloc[test])}.items():
        pred = np.maximum(np.expm1(lp), 0)
        row[f'{name}_MAE'] = mean_absolute_error(actual, pred)
        row[f'{name}_RMSE'] = float(np.sqrt(mean_squared_error(actual, pred)))
        row[f'{name}_R2'] = r2_score(actual, pred)
    q = finite_quantile(np.abs(y[cal] - m.predict(X.iloc[cal])), .1)
    lp = m.predict(X.iloc[test])
    point, lo, hi = np.maximum(np.expm1(lp), 0), np.maximum(np.expm1(lp - q), 0), np.maximum(np.expm1(lp + q), 0)
    inside = (actual >= lo) & (actual <= hi)
    row['coverage'] = float(inside.mean())
    row['mean_width'] = float(np.mean(hi - lo))
    for frac in [0, .1, .2]:
        sim = actual * (1 - frac)
        truth = actual - sim
        for name, base in {'Point': point, 'Conservative': lo}.items():
            est = np.maximum(base - sim, 0)
            tag = f"{name}_r{int(frac * 100)}"
            row[f'{tag}_overcredited_share'] = float((est > truth + 1e-9).mean())
            row[f'{tag}_over_t'] = float(np.maximum(est - truth, 0).sum())
            row[f'{tag}_under_t'] = float(np.maximum(truth - est, 0).sum())
    sub = pd.DataFrame({'property_type': d.primary_property_type_self.iloc[test].fillna('Unknown').values,
                        'inside': inside, 'seeds': row['seeds']})
    if return_parts:                               # for nyc_mondrian.py: the same fitted model's calibration and test predictions
        ptype = d.primary_property_type_self.fillna('Unknown')
        parts = {'y_cal': y[cal], 'pred_cal': m.predict(X.iloc[cal]), 'type_cal': ptype.iloc[cal].values,
                 'y_test': y[test], 'pred_test': lp, 'type_test': ptype.iloc[test].values, 'q_marginal': q}
        return row, sub, parts
    return row, sub


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--data', type=Path, default=ROOT / 'data/NYC_building_emissions_government.csv')
    p.add_argument('--splits', type=int, default=10)
    p.add_argument('--no-tune', action='store_true', help='reuse the published hyperparameters (faster)')
    args = p.parse_args()
    OUT.mkdir(exist_ok=True)
    d, year = load_clean(args.data)
    published = json.loads((ROOT / 'government_results/government_run_metadata.json').read_text())
    pub_metrics = pd.read_csv(ROOT / 'government_results/government_model_metrics.csv').set_index('model')
    assert len(d) == published['clean_rows'], (len(d), published['clean_rows'])

    seed_sets = [(42, 43, 44)] + [(1000 + 3 * i, 1001 + 3 * i, 1002 + 3 * i) for i in range(args.splits)]
    rows, subs = [], []
    for k, seeds in enumerate(seed_sets):
        t = time.time()
        row, sub = run_split(d, seeds, tune=not args.no_tune, fixed=published['selected_model'])
        row['is_published_split'] = k == 0
        rows.append(row)
        subs.append(sub)
        print(f"split {row['seeds']:>15}: CatBoost MAE {row['CatBoost_MAE']:7.2f}  R2 {row['CatBoost_R2']:.3f}  "
              f"coverage {row['coverage']:.3f}  ({time.time() - t:.0f}s)", flush=True)

    per = pd.DataFrame(rows)
    per.to_csv(OUT / 'per_split.csv', index=False)
    first = per.iloc[0]
    reproduced = {
        'CatBoost_MAE': [float(first.CatBoost_MAE), float(pub_metrics.loc['CatBoost', 'MAE_tCO2e'])],
        'coverage': [float(first.coverage), float(published['test_coverage'])],
    }
    rep = per[~per.is_published_split]
    stat = lambda c: {'mean': float(rep[c].mean()), 'sd': float(rep[c].std(ddof=1)),
                      'min': float(rep[c].min()), 'max': float(rep[c].max())}
    keys = ['CatBoost_MAE', 'CatBoost_RMSE', 'CatBoost_R2', 'RandomForest_MAE', 'RandomForest_R2', 'Median_MAE',
            'coverage', 'mean_width', 'Point_r0_overcredited_share', 'Conservative_r0_overcredited_share',
            'Point_r10_under_t', 'Conservative_r10_under_t']
    summary = {
        'report_year': year, 'clean_rows': int(len(d)), 'additional_splits': int(len(rep)),
        'tuned_per_split': not args.no_tune,
        'published_split_reproduced (ours, published)': reproduced,
        'catboost_beats_rf_in_splits': int((rep.CatBoost_MAE < rep.RandomForest_MAE).sum()),
        'splits_with_coverage_below_nominal': int((rep.coverage < 0.9).sum()),
        'stats_over_additional_splits': {k: stat(k) for k in keys},
    }
    (OUT / 'summary.json').write_text(json.dumps(summary, indent=2))

    allsub = pd.concat(subs)
    g = allsub.groupby('property_type').inside.agg(['mean', 'size']).rename(
        columns={'mean': 'coverage', 'size': 'test_rows_pooled'})
    g = g[g.test_rows_pooled >= 50].sort_values('coverage')
    g.to_csv(OUT / 'subgroup_coverage.csv')
    print(json.dumps(summary, indent=2))
    print(g.to_string())


if __name__ == '__main__':
    main()
