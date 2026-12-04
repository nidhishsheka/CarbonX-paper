"""Experiment 3: where did the "reduced" generation go?  (CEA CO2 Baseline Database v22.0)

E1 showed that most absolute-rule credits come from stations generating less. This script checks the leakage argument
with the whole grid, from the same public workbook:

  1. Supply side, FY 2023-24 -> FY 2025-26: every station row (UNIT_NO 0) grouped by fuel, plus the grid-level renewable,
     import and captive totals from sheet 'Results'. Their changes must add up to the change in total supply.
  2. For a target r (default 2%): the generation given up by stations in absolute-rule surplus, against the generation gained
     by other fossil stations over the same years.
  3. Credits against the atmosphere: absolute-rule and intensity-rule credits issued, against the actual change in CO2 of
     the whole thermal fleet (all fossil station rows, new stations included).

    python research/cea_leakage_experiment.py [--xlsx PATH] [--target 0.02]

Outputs research/leakage_results/: supply.csv, summary.json, fig_supply_change.png. Descriptive accounting only: it shows
how much generation moved between groups, not which station's output replaced which (that would need dispatch data).
"""
import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent
DEFAULT_XLSX = ROOT.parent / "data" / "raw" / "cea" / "Baseline_Carbon_Dioxide_Emission_Database_Version_22.0.xlsx"
OUT = ROOT / "leakage_results"
BASE, PERIOD = 2024, 2026                     # fiscal-year end years: FY 2023-24 -> FY 2025-26
FOSSIL = {"COAL": "Coal", "LIGN": "Lignite", "GAS": "Gas", "NAPTHA": "Gas", "LNG": "Gas", "DISL": "Oil/diesel", "OIL": "Oil/diesel"}


def lab(end):
    return f"{end - 1}-{end % 100:02d}"


def read(path):
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb["Data"]
    header = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
    col = {}
    for end in (BASE, PERIOD):
        g = next(i for i, h in enumerate(header) if h and str(h).startswith(lab(end)) and "Net" in str(h))
        assert "Absolute" in str(header[g + 1])
        col[end] = g
    num = lambda v: float(v) if isinstance(v, (int, float)) else 0.0      # noqa: E731
    rows = []
    for r in ws.iter_rows(min_row=2, values_only=True):
        if not r[1] or r[2] != 0:
            continue
        typ = str(r[8] or "").strip().upper()
        fuel = str(r[9] or "").strip().upper()
        group = "Hydro" if typ == "HYDRO" else "Nuclear" if typ == "NUCLEAR" else FOSSIL.get(fuel, "Other thermal")
        rec = {"s_no": r[0], "name": str(r[1]).strip(), "group": group}
        for end, g in col.items():
            rec[f"Q{end}"] = num(r[g]) * 1000.0            # GWh -> MWh
            rec[f"E{end}"] = num(r[g + 1])                 # t CO2
        rows.append(rec)
    grid = {}
    years = None
    for r in wb["Results"].iter_rows(values_only=True):
        v = [x for x in r if x is not None]
        if not v:
            continue
        name = str(v[0]).strip()
        if years is None and name == "2016-17" and len(v) > 5:            # header of the GENERATION DATA block
            years = [name] + [str(x) for x in v[1:]]
        elif years and name in ("Net Renewable Generation (GWh)", "Net Import (GWh)", "Captive power Injected into grid (GWh)",
                                "Total Net Generation (including Imports, RE and Captive) (GWh)"):
            vals = dict(zip(years, v[1:1 + len(years)]))
            grid[name] = {end: float(vals[lab(end)]) * 1000.0 for end in (BASE, PERIOD)}   # GWh -> MWh
    return pd.DataFrame(rows), grid


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", type=Path, default=DEFAULT_XLSX)
    ap.add_argument("--target", type=float, default=0.02)
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    sha = hashlib.sha256(a.xlsx.read_bytes()).hexdigest()
    d, grid = read(a.xlsx)
    r = a.target

    # 1. supply by group
    sup = d.groupby("group")[[f"Q{BASE}", f"Q{PERIOD}"]].sum()
    for name, key in (("Renewables (grid total)", "Net Renewable Generation (GWh)"), ("Imports", "Net Import (GWh)"),
                      ("Captive injected", "Captive power Injected into grid (GWh)")):
        sup.loc[name] = [grid[key][BASE], grid[key][PERIOD]]
    sup["change_MWh"] = sup[f"Q{PERIOD}"] - sup[f"Q{BASE}"]
    total = grid["Total Net Generation (including Imports, RE and Captive) (GWh)"]
    residual = (total[PERIOD] - total[BASE]) - sup["change_MWh"].sum()
    sup = sup.sort_values("change_MWh")
    sup.to_csv(OUT / "supply.csv")

    # 2. stations compared in E1 (positive output and CO2 in both years), absolute-rule surplus vs the rest
    ok = (d[f"Q{BASE}"] > 0) & (d[f"E{BASE}"] > 0) & (d[f"Q{PERIOD}"] > 0) & (d[f"E{PERIOD}"] > 0)
    x = d[ok].copy()
    x["Ib"], x["Ia"] = x[f"E{BASE}"] / x[f"Q{BASE}"], x[f"E{PERIOD}"] / x[f"Q{PERIOD}"]
    x["C_abs"] = (1 - r) * x[f"E{BASE}"] - x[f"E{PERIOD}"]
    x["C_int"] = ((1 - r) * x.Ib - x.Ia) * x[f"Q{PERIOD}"]
    surplus = x[x.C_abs > 0]
    given_up = (surplus[f"Q{BASE}"] - surplus[f"Q{PERIOD}"]).clip(lower=0).sum()
    fossil = d[d.group.isin(set(FOSSIL.values()))]
    others = fossil[~fossil.s_no.isin(surplus.s_no)]
    others_gain = (others[f"Q{PERIOD}"] - others[f"Q{BASE}"]).clip(lower=0).sum()
    others_net = (others[f"Q{PERIOD}"] - others[f"Q{BASE}"]).sum()
    new_fossil = fossil[(fossil[f"Q{BASE}"] <= 0) & (fossil[f"Q{PERIOD}"] > 0)]

    # 3. credits vs the atmosphere
    fleet_co2 = {end: float(fossil[f"E{end}"].sum()) for end in (BASE, PERIOD)}
    fleet_q = {end: float(fossil[f"Q{end}"].sum()) for end in (BASE, PERIOD)}
    s = {
        "workbook_sha256": sha, "baseline": f"FY {lab(BASE)}", "period": f"FY {lab(PERIOD)}", "target": r,
        "total_supply_MWh": total, "total_supply_change": total[PERIOD] / total[BASE] - 1,
        "supply_reconciliation_residual_MWh": residual,
        "abs_surplus_stations": int(len(surplus)),
        "generation_given_up_by_abs_surplus_stations_MWh": float(given_up),
        "generation_gained_by_other_fossil_stations_MWh": float(others_gain),
        "net_change_other_fossil_stations_MWh": float(others_net),
        "new_fossil_stations_since_baseline": int(len(new_fossil)),
        "new_fossil_stations_generation_MWh": float(new_fossil[f"Q{PERIOD}"].sum()),
        "fossil_fleet_generation_change": fleet_q[PERIOD] / fleet_q[BASE] - 1,
        "fossil_fleet_CO2_t": fleet_co2,
        "fossil_fleet_CO2_change_t": fleet_co2[PERIOD] - fleet_co2[BASE],
        "fossil_fleet_intensity_t_per_MWh": {k: fleet_co2[k] / fleet_q[k] for k in fleet_co2},
        "credits_issued_absolute_t": float(x.C_abs.clip(lower=0).sum()),
        "credits_issued_intensity_t": float(x.C_int.clip(lower=0).sum()),
        "abs_surplus_stations_CO2_change_t": float((surplus[f"E{PERIOD}"] - surplus[f"E{BASE}"]).sum()),
    }
    (OUT / "summary.json").write_text(json.dumps(s, indent=2))

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7, 4.2))
    shown = sup[sup["change_MWh"].abs() > 0]
    tw = shown["change_MWh"] / 1e6
    ax.barh(shown.index, tw, color=["#c2410c" if v < 0 else "#1d4ed8" for v in tw])
    ax.axvline(0, color="#475569", lw=0.8)
    ax.set_xlim(tw.min() - 12, tw.max() + 12)
    ax.set_xlabel(f"Change in net generation, FY {lab(BASE)} → FY {lab(PERIOD)} (TWh)")
    ax.set_title("India: supply grew while some stations generated less")
    for i, v in enumerate(tw):
        ax.text(v + (1 if v >= 0 else -1), i, f"{v:+.1f}", va="center", ha="left" if v >= 0 else "right", fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "fig_supply_change.png", dpi=200)
    plt.close(fig)

    with pd.option_context("display.float_format", "{:,.0f}".format):
        print(sup.to_string())
    print(json.dumps(s, indent=2))


if __name__ == "__main__":
    main()
