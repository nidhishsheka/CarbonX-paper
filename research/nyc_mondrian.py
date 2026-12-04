"""Experiment 4: per-property-type (Mondrian) conformal intervals for the NYC peer benchmark.

E2 showed the split-conformal interval covers ~90% of buildings overall but far less for some types (hospitals ~45%,
manufacturing ~60%), because one interval width is shared by every type. Mondrian conformal prediction calibrates a separate
width per group: q_g = the conformal quantile of |log residual| among calibration buildings of type g. With exchangeable data
this gives at least 90% coverage within each group (Vovk et al., 2005), at the price of wider intervals where a type is hard.

Same 21 splits and the same fitted model per split as nyc_repeated_splits.py (seeds 42/43/44, then 1000+). Only a few types have
enough calibration buildings for their own width, so groups are: each type with at least --min-cal calibration buildings, plus ONE
pooled group of all smaller types with its own width. The guarantee then holds per group (each large type, and the pooled group as
a whole), not for each small type inside the pool; per_type.csv shows how individual small types fare.

    python research/nyc_mondrian.py --splits 20 [--min-cal 30]

Outputs research/mondrian_results/: per_type.csv, per_split.csv, summary.json, fig_coverage_by_type.png
"""
import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from nyc_repeated_splits import ROOT as _R, load_clean, run_split
from train_baseline import finite_quantile

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "mondrian_results"
ALPHA = 0.1


def intervals(parts, min_cal):
    res = np.abs(parts["y_cal"] - parts["pred_cal"])
    tcal = pd.Series(parts["type_cal"])
    q_marg = parts["q_marginal"]
    counts = tcal.value_counts()
    big = set(counts[counts >= min_cal].index)
    small_mask = (~tcal.isin(big)).values
    q_pool = finite_quantile(res[small_mask], ALPHA) if small_mask.sum() >= min_cal else q_marg
    q_type, fallback = {}, set()
    for t in pd.unique(np.concatenate([parts["type_test"], tcal.values])):
        if t in big:
            q_type[t] = finite_quantile(res[(tcal == t).values], ALPHA)
        else:                                       # pooled group: every type too small to calibrate on its own
            q_type[t] = q_pool
            fallback.add(t)
    q_m = np.array([q_type[t] for t in parts["type_test"]])
    lp, actual = parts["pred_test"], np.expm1(parts["y_test"])
    out = {}
    for name, q in (("marginal", np.full(len(lp), q_marg)), ("mondrian", q_m)):
        lo, hi = np.maximum(np.expm1(lp - q), 0), np.maximum(np.expm1(lp + q), 0)
        inside = (actual >= lo) & (actual <= hi)
        est = np.maximum(lo - actual, 0)                    # conservative baseline, 0% true reduction: credits are pure over-credit
        sim = actual * 0.9                                   # 10% true reduction
        under = np.maximum((actual - sim) - np.maximum(lo - sim, 0), 0)
        pooled = np.array([t in fallback for t in parts["type_test"]])
        out[name] = {"inside": inside, "width": hi - lo, "over_share": (est > 1e-9).mean(), "under10_t": under.sum(),
                     "pooled_inside": inside[pooled].mean() if pooled.any() else np.nan,
                     "large_inside": inside[~pooled].mean() if (~pooled).any() else np.nan}
    return out, fallback


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--splits", type=int, default=20)
    ap.add_argument("--min-cal", type=int, default=30)
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    d, year = load_clean(_R / "data/NYC_building_emissions_government.csv")
    seeds = [(42, 43, 44)] + [(1000 + 3 * i, 1001 + 3 * i, 1002 + 3 * i) for i in range(a.splits)]
    per_split, per_row, fallbacks = [], [], {}
    for s in seeds:
        t0 = time.time()
        _row, _sub, parts = run_split(d, s, return_parts=True)
        r, fb = intervals(parts, a.min_cal)
        for t in fb:
            fallbacks[t] = fallbacks.get(t, 0) + 1
        per_split.append({"seeds": "/".join(map(str, s)),
                          **{f"{k}_{m}": (float(np.mean(v[m])) if m in ("inside", "width") else float(v[m]))
                             for k, v in r.items() for m in ("inside", "width", "over_share", "under10_t", "pooled_inside", "large_inside")}})
        per_row.append(pd.DataFrame({"property_type": parts["type_test"], "split": per_split[-1]["seeds"],
                                     "marginal_inside": r["marginal"]["inside"], "mondrian_inside": r["mondrian"]["inside"],
                                     "marginal_width": r["marginal"]["width"], "mondrian_width": r["mondrian"]["width"]}))
        ps = per_split[-1]
        print(f"split {ps['seeds']:>15}: coverage marginal {ps['marginal_inside']:.3f} mondrian {ps['mondrian_inside']:.3f}  "
              f"width {ps['marginal_width']:.0f} -> {ps['mondrian_width']:.0f}  ({time.time() - t0:.0f}s)", flush=True)
    sp = pd.DataFrame(per_split)
    sp.to_csv(OUT / "per_split.csv", index=False)
    rows = pd.concat(per_row)
    g = rows.groupby("property_type").agg(test_rows_pooled=("marginal_inside", "size"),
                                          coverage_marginal=("marginal_inside", "mean"), coverage_mondrian=("mondrian_inside", "mean"),
                                          width_marginal=("marginal_width", "mean"), width_mondrian=("mondrian_width", "mean"))
    g["pooled_in_splits"] = [fallbacks.get(t, 0) for t in g.index]
    big = g[g.test_rows_pooled >= 50].sort_values("coverage_marginal")
    big.to_csv(OUT / "per_type.csv")
    rep = sp.iloc[1:]
    stat = lambda c: {"mean": float(rep[c].mean()), "sd": float(rep[c].std(ddof=1))}   # noqa: E731
    summary = {
        "report_year": year, "additional_splits": int(len(rep)), "min_calibration_per_type": a.min_cal, "alpha": ALPHA,
        "overall": {k: stat(k) for k in sp.columns if k != "seeds"},
        "types_with_50plus_pooled_test_rows": int(len(big)),
        "types_below_85pct": {"marginal": int((big.coverage_marginal < 0.85).sum()), "mondrian": int((big.coverage_mondrian < 0.85).sum())},
        "worst_type_coverage": {"marginal": [big.coverage_marginal.idxmin(), float(big.coverage_marginal.min())],
                                "mondrian": [big.coverage_mondrian.idxmin(), float(big.coverage_mondrian.min())]},
        "types_with_own_width_in_every_split": sorted(set(g.index) - set(fallbacks)),
        "pooled_types_count": len(fallbacks),
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, default=str))

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    show = big.sort_values("coverage_marginal")
    fig, ax = plt.subplots(figsize=(7.5, 0.32 * len(show) + 1.4))
    yy = np.arange(len(show))
    ax.scatter(show.coverage_marginal * 100, yy, c="#c2410c", label="One width for all types (marginal)", zorder=3)
    ax.scatter(show.coverage_mondrian * 100, yy, c="#1d4ed8", marker="D", s=22, label="Width per group (Mondrian: large types + pooled rest)", zorder=3)
    for i, (a_, b_) in enumerate(zip(show.coverage_marginal, show.coverage_mondrian)):
        ax.plot([a_ * 100, b_ * 100], [i, i], color="#94a3b8", lw=1, zorder=2)
    ax.axvline(90, color="#475569", ls="--", lw=1)
    ax.set_yticks(yy)
    ax.set_yticklabels(show.index, fontsize=8)
    ax.set_xlabel("Coverage of the 90% interval on held-out buildings (%), pooled over 21 splits")
    ax.legend(frameon=False, fontsize=8, loc="lower right")
    fig.tight_layout()
    fig.savefig(OUT / "fig_coverage_by_type.png", dpi=200)
    plt.close(fig)
    with pd.option_context("display.width", 200, "display.float_format", "{:,.3f}".format):
        print(big.to_string())
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
