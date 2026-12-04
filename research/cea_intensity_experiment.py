"""Experiment 1: absolute vs intensity baselines on real Indian power-station data (CEA v22.0).

Reads the CEA workbook directly (independent of the app database), so the result can be reproduced
from the public file alone:

    python research/cea_intensity_experiment.py [--xlsx PATH]

For each grid-connected station with positive net generation and CO2 in both the baseline and the
compliance year, and for each target r:

    absolute credit   C_abs = (1 - r) * E_b - E_a
    intensity credit  C_int = ((1 - r) * I_b - I_a) * Q_a,      I = E / Q
    output effect     C_abs - C_int = (1 - r) * I_b * (Q_b - Q_a)          (exact identity)

E = absolute CO2 (t), Q = net generation (MWh). The output effect is credit the absolute rule awards for
generating less, independent of how cleanly the station ran. Baseline FY 2023-24 follows the CCTS
compliance mechanism; power generation itself is not a CCTS obligated sector, so this is a
methodological demonstration on real data, not a compliance assessment.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent
DEFAULT_XLSX = ROOT.parent / "data" / "raw" / "cea" / "Baseline_Carbon_Dioxide_Emission_Database_Version_22.0.xlsx"
OUT = ROOT / "intensity_results"
TARGETS = [0.0, 0.02, 0.05, 0.10, 0.15]   # 2-5% is the order of magnitude of notified CCTS GEI cuts
BASE_END, PERIODS = 2024, [2025, 2026]    # fiscal-year end years: FY 2023-24 -> FY 2024-25, FY 2025-26
PUBLISHED_FY26_WEIGHTED_AVG = 0.675        # User Guide v22.0, Table S (incl. RES, captive, cross-border)


def fy(end):
    return f"FY {end - 1}-{end % 100:02d}"


def read_stations(path):
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb["Data"]
    header = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
    # verify the column layout instead of trusting fixed offsets
    col = {}
    for end in [BASE_END] + PERIODS:
        label = f"{end - 1}-{end % 100:02d}"
        gen = next(i for i, h in enumerate(header) if h and str(h).startswith(label) and "Net" in str(h))
        assert "Absolute" in str(header[gen + 1]), f"unexpected layout at {label}"
        col[end] = (gen, gen + 1)
    recs = []
    for r in ws.iter_rows(min_row=2, values_only=True):
        if not r[1] or r[2] != 0:            # UNIT_NO == 0 are station totals
            continue
        rec = {"s_no": r[0], "name": str(r[1]).strip(), "state": r[5], "sector": r[6],
               "type": str(r[8]).strip() if r[8] else None, "fuel": r[9], "capacity_mw": r[4]}
        for end, (g, e) in col.items():
            rec[f"Q_{end}"] = r[g] * 1000 if isinstance(r[g], (int, float)) else np.nan   # GWh -> MWh
            rec[f"E_{end}"] = r[e] if isinstance(r[e], (int, float)) else np.nan
        recs.append(rec)
    results = wb["Results"]
    grid = None
    for row in results.iter_rows(values_only=True):
        v = [x for x in row if x is not None]
        if v and str(v[0]).startswith("Weighted Average Grid Emission Rate (Incl. RES,Captive)"):
            grid = float(v[-1])               # last value of the incl.-imports block = FY 2025-26
    return pd.DataFrame(recs), grid


def evaluate(d, base, period, r):
    ok = (d[f"Q_{base}"] > 0) & (d[f"E_{base}"] > 0) & (d[f"Q_{period}"] > 0) & (d[f"E_{period}"] > 0)
    x = d[ok].copy()
    Qb, Eb, Qa, Ea = x[f"Q_{base}"], x[f"E_{base}"], x[f"Q_{period}"], x[f"E_{period}"]
    x["I_base"], x["I_actual"] = Eb / Qb, Ea / Qa
    x["output_change"] = Qa / Qb - 1
    x["intensity_change"] = x.I_actual / x.I_base - 1
    x["C_abs"] = (1 - r) * Eb - Ea
    x["C_int"] = ((1 - r) * x.I_base - x.I_actual) * Qa
    x["output_effect"] = (1 - r) * x.I_base * (Qb - Qa)
    assert np.allclose(x.C_abs, x.C_int + x.output_effect, rtol=1e-9, atol=1e-6)
    x["target"], x["base_fy"], x["period_fy"] = r, fy(base), fy(period)
    abs_s, int_s = x.C_abs > 0, x.C_int > 0
    summary = {
        "baseline": fy(base), "period": fy(period), "target": r, "stations": int(len(x)),
        "surplus_absolute": int(abs_s.sum()), "surplus_intensity": int(int_s.sum()),
        "surplus_absolute_only": int((abs_s & ~int_s).sum()),
        "surplus_intensity_only": int((~abs_s & int_s).sum()),
        "issued_absolute_tCO2": float(x.C_abs.clip(lower=0).sum()),
        "issued_intensity_tCO2": float(x.C_int.clip(lower=0).sum()),
        "owed_absolute_tCO2": float((-x.C_abs).clip(lower=0).sum()),
        "owed_intensity_tCO2": float((-x.C_int).clip(lower=0).sum()),
        # of the credits the absolute rule issues, how much is output effect (by station, capped at the credit)
        "issued_absolute_from_output_effect_tCO2": float(
            np.minimum(x.C_abs.clip(lower=0), x.output_effect.clip(lower=0)).sum()),
        "median_output_change_abs_surplus": float(x.loc[abs_s, "output_change"].median()) if abs_s.any() else None,
        "median_intensity_change_abs_surplus": float(x.loc[abs_s, "intensity_change"].median()) if abs_s.any() else None,
        "total_generation_change": float(Qa.sum() / Qb.sum() - 1),
    }
    return x, summary


def plot(x, r, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7, 5))
    clip = lambda s: s.clip(-1, 1.5) * 100
    a = x.C_abs > 0
    ax.scatter(clip(x.output_change[~a]), clip(x.intensity_change[~a]), s=14, c="#9aa5b1", label="Deficit (absolute rule)")
    ax.scatter(clip(x.output_change[a]), clip(x.intensity_change[a]), s=22, c="#c2410c", label="Surplus (absolute rule)")
    ax.axhline(-r * 100, color="#1d4ed8", lw=1.2, ls="--", label=f"Intensity target (−{r:.0%})")
    ax.axvline(0, color="#475569", lw=0.6)
    ax.set_xlabel(f"Change in net generation, {x.base_fy.iat[0]} → {x.period_fy.iat[0]} (%)")
    ax.set_ylabel("Change in CO₂ intensity (%)")
    ax.set_title("CEA stations: absolute-rule surpluses come from lower output")
    ax.legend(frameon=False, fontsize=9)
    ax.text(0.99, 0.02, "Changes above +150% drawn at +150%. Below the dashed line = intensity-rule surplus.",
            transform=ax.transAxes, ha="right", va="bottom", fontsize=7.5, color="#475569")
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--xlsx", type=Path, default=DEFAULT_XLSX)
    args = p.parse_args()
    OUT.mkdir(exist_ok=True)
    sha = hashlib.sha256(args.xlsx.read_bytes()).hexdigest()
    d, grid = read_stations(args.xlsx)
    assert abs(grid - PUBLISHED_FY26_WEIGHTED_AVG) < 0.0005, f"grid factor {grid} != published 0.675"

    summaries, frames = [], []
    for period in PERIODS:
        for r in TARGETS:
            x, s = evaluate(d, BASE_END, period, r)
            summaries.append(s)
            frames.append(x)
            if period == 2026 and r == 0.15:
                plot(x, r, OUT / "fig_output_vs_intensity_r15.png")
            if period == 2026 and r == 0.02:
                plot(x, r, OUT / "fig_output_vs_intensity_r02.png")
    pd.DataFrame(summaries).to_csv(OUT / "summary.csv", index=False)
    cols = ["s_no", "name", "state", "sector", "fuel", "capacity_mw", "base_fy", "period_fy", "target",
            "I_base", "I_actual", "output_change", "intensity_change", "C_abs", "C_int", "output_effect"]
    pd.concat(frames)[cols].to_csv(OUT / "stations.csv", index=False)
    meta = {"workbook": args.xlsx.name, "workbook_sha256": sha,
            "grid_weighted_avg_FY2025_26_incl_imports": grid,
            "station_rows": int(len(d)), "baseline": fy(BASE_END), "periods": [fy(p) for p in PERIODS],
            "targets": TARGETS,
            "notes": ["Station rows = UNIT_NO 0 in sheet 'Data'; net generation GWh converted to MWh",
                      "Absolute CO2 per station as published by CEA; data supplied by utilities",
                      "Power generation is not a CCTS obligated sector; targets are illustrative",
                      "Lower output at one station is generally met by other stations (leakage); "
                      "the absolute rule credits it anyway"]}
    (OUT / "run_metadata.json").write_text(json.dumps(meta, indent=2))
    show = pd.DataFrame(summaries)[["period", "target", "stations", "surplus_absolute", "surplus_intensity",
                                    "surplus_absolute_only", "issued_absolute_tCO2", "issued_intensity_tCO2",
                                    "issued_absolute_from_output_effect_tCO2", "total_generation_change"]]
    with pd.option_context("display.width", 200, "display.float_format", "{:,.3f}".format):
        print(show.to_string(index=False))
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
