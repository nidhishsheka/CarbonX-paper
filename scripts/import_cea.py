"""Import the CEA CO2 Baseline Database v22.0: real Indian power stations (intensity-credited) and, optionally, the grid factor.

    python3 scripts/import_cea.py --db cc_full.db                         # stations + grid factor
    python3 scripts/import_cea.py --db cc_full.db --target 2 --no-grid    # stations only, 2% intensity target

Safe to run twice (stations already imported are skipped; the grid factor is skipped if that version is active).
See app/services/cea.py for exactly what is created.
"""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DEFAULT_XLSX = os.path.join(ROOT, "data", "raw", "cea", "Baseline_Carbon_Dioxide_Emission_Database_Version_22.0.xlsx")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=os.environ.get("CARBONX_DB") or os.environ.get("DATABASE_URL") or "cc.db")
    ap.add_argument("--xlsx", default=DEFAULT_XLSX)
    ap.add_argument("--target", type=float, default=2.0, help="intensity reduction target in percent (illustrative; default 2)")
    ap.add_argument("--baseline-year", type=int, default=2024, help="fiscal year END of the baseline (2024 = FY 2023-24, the CCTS baseline)")
    ap.add_argument("--no-grid", action="store_true", help="do not make the CEA grid factor the active Electricity factor")
    ap.add_argument("--actor", default="import_cea")
    a = ap.parse_args()

    from app import dialect
    from app.db import _schema_steps, connect
    from app.services import cea
    if not dialect.is_url(a.db) and not os.path.exists(a.db):
        raise SystemExit(f"{a.db} does not exist. Build a database first (python3 data/seed.py --demo, or data/simulate_all.py).")
    conn = connect(a.db)
    try:
        _schema_steps(conn)                      # brings an older database up to the paper version's schema
        try:
            r = cea.import_stations(conn, a.xlsx, a.actor, a.target, a.baseline_year)
        except cea.CEAError as e:
            raise SystemExit(f"nothing imported: {e}")
        print(f"CEA v22.0 (sha256 {r['workbook_sha256'][:16]}...): {r['stations_in_workbook']} stations in the workbook, {r['eligible']} with "
              f"baseline-year and later data; imported {r['imported']}, already present {r['already']}.")
        print(f"Sector '{r['sector']}': intensity rule, target {r['target_percent']:g}% below FY {a.baseline_year - 1}-{a.baseline_year % 100:02d} intensity.")
        if not a.no_grid:
            g = cea.import_grid_factor(conn, a.xlsx, a.actor)
            if g is None:
                print("Grid factor: the CEA v22.0 value is already the active Electricity factor.")
            else:
                for x in g:
                    print(f"Grid factor: Electricity = {x['factor_value']} kg CO2/kWh (factor #{x['factor_id']}; previous factor kept, inactive).")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
