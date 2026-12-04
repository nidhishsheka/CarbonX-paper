"""Real Indian power-station data from the CEA CO2 Baseline Database (v22.0), imported as REPORTED establishments.

What an import does (all-or-nothing, and safe to run twice: stations already imported are skipped):
  * reads the station rows (UNIT_NO 0) of sheet 'Data' and checks the column layout against the header text;
  * keeps stations with positive net generation and CO2 in the baseline year and at least one later year;
  * creates one establishment per station in the sector SECTOR, which uses the INTENSITY basis (Sector_Basis) with an illustrative
    reduction target (Reduction_Policy). Power generation is not a CCTS obligated sector: this is a demonstration on real data;
  * baseline = the station's absolute CO2 in the baseline year; output (MWh net generation) for every available year in Output_Record;
  * emissions for each later year as an Activity_Data row of the source 'Reported CO2 (CEA)' (factor 1 kg per kg), so the figures go
    through the normal pipeline: Emission_Record trigger -> Emission_Calc lineage -> review -> issuance;
  * CEA_Station records which workbook row (and file hash) each establishment came from.
Optionally the CEA weighted-average grid factor becomes the active Electricity factor through factors.import_rows (old factor kept,
inactive). Years are compliance years named by the year they end in, the CEA convention: 2026 = FY 2025-26.
"""
import hashlib
import math

from . import emission_calc as EC
from . import factors
from .establishments import create_establishment

SECTOR = "Thermal Power (CEA)"
OUTPUT_UNIT = "MWh net generation"
SOURCE_NAME = "Reported CO2 (CEA)"
SOURCE_UNIT = "kg CO2"
VERSION = "CEA CO2 Baseline Database v22.0"
GRID_SERIES = "Weighted Average Grid Emission Rate (Incl. RES,Captive)"
FIRST_FY_END = 2018                     # the workbook's station columns start at FY 2017-18


class CEAError(ValueError):
    pass


def _label(end):
    return f"{end - 1}-{end % 100:02d}"


def read_workbook(path):
    """-> (stations, grid, sha256). stations: [{s_no, name, state, fuel, type, capacity_mw, years: {fy_end: (mwh, t_co2)}}];
    grid: {fy_end: t CO2 per MWh}, the weighted average including imports."""
    from openpyxl import load_workbook
    with open(path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    wb = load_workbook(path, read_only=True, data_only=True)
    if "Data" not in wb.sheetnames or "Results" not in wb.sheetnames:
        raise CEAError("not a CEA CO2 Baseline Database workbook (sheets 'Data' and 'Results' are required)")
    ws = wb["Data"]
    header = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
    cols = {}
    for end in range(FIRST_FY_END, 2100):
        lab = _label(end)
        gen = next((i for i, h in enumerate(header) if h and str(h).startswith(lab) and "Net" in str(h)), None)
        if gen is None:
            break
        if "Absolute" not in str(header[gen + 1] or ""):
            raise CEAError(f"unexpected column layout for {lab}")
        cols[end] = gen
    if not cols:
        raise CEAError("no fiscal-year columns found in sheet 'Data'")
    num = lambda v: float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None   # noqa: E731
    stations = []
    for r in ws.iter_rows(min_row=2, values_only=True):
        if not r[1] or r[2] != 0:
            continue
        years = {}
        for end, g in cols.items():
            q, e = num(r[g]), num(r[g + 1])
            if q and e and q > 0 and e > 0:
                years[end] = (q * 1000.0, e)                     # GWh -> MWh; absolute CO2 in tonnes
        stations.append({"s_no": int(r[0]), "name": str(r[1]).strip(), "state": r[5], "type": r[8], "fuel": r[9],
                         "capacity_mw": num(r[4]), "years": years})
    grid, labels = {}, None
    for row in wb["Results"].iter_rows(values_only=True):
        v = [x for x in row if x is not None]
        if not v:
            continue
        if labels is None and str(v[0]).startswith("Emission Factors (tCO2/MWh)"):
            cut = next((i for i, x in enumerate(v) if i and isinstance(x, str) and "incl. Imports" in x), None)
            labels = [x for x in v[cut + 1:]] if cut else None       # fiscal-year labels of the block that includes imports
        elif labels and str(v[0]).strip() == GRID_SERIES:
            cut = next((i for i, x in enumerate(v) if i and isinstance(x, str)), None)
            block = [float(x) for x in v[cut + 1:]] if cut else []
            for lab, val in zip(labels, block):
                if isinstance(lab, str) and len(lab) == 7 and lab[:4].isdigit():
                    grid[int(lab[:4]) + 1] = val
    return stations, grid, sha


def _ensure_reference(conn, target_percent, baseline_year, sha):
    conn.execute("INSERT INTO Sector_Basis (sector, basis, output_unit, note) VALUES (?, 'intensity', ?, ?) ON CONFLICT (sector) DO NOTHING",
                 (SECTOR, OUTPUT_UNIT, "CEA stations: credits = (target intensity - actual intensity) x net generation. "
                                       "Illustrative target; power generation is not a CCTS obligated sector."))
    if conn.execute("SELECT 1 FROM Reduction_Policy WHERE sector = ?", (SECTOR,)).fetchone() is None:
        conn.execute("INSERT INTO Reduction_Policy (sector, reduction_percent, effective_year) VALUES (?, ?, ?)",
                     (SECTOR, float(target_percent), int(baseline_year)))
    src = conn.execute("SELECT source_id FROM Emission_Source WHERE source_name = ?", (SOURCE_NAME,)).fetchone()
    if src is None:
        sid = conn.execute("INSERT INTO Emission_Source (source_name, unit) VALUES (?, ?)", (SOURCE_NAME, SOURCE_UNIT)).lastrowid
        fid = conn.execute("INSERT INTO Emission_Factor (source_id, factor_value, effective_year, is_active) VALUES (?, 1.0, ?, 1)",
                           (sid, int(baseline_year))).lastrowid
        conn.execute("INSERT INTO Factor_Meta (factor_id, version, source_ref, geography, note) VALUES (?, ?, ?, ?, ?)",
                     (fid, "v22.0", f"{VERSION}: station CO2 as published (reported by the utilities); the quantity is already kg CO2, "
                                    f"so the factor is 1", "India", f"workbook sha256 {sha[:16]}"))
        conn.execute("INSERT INTO Source_Scope (source_id, scope) VALUES (?, 1) ON CONFLICT (source_id) DO NOTHING", (sid,))
        return sid
    return src["source_id"]


def import_stations(conn, path, actor, target_percent=2.0, baseline_year=2024, limit=None):
    """Import every eligible station not imported yet. Returns a summary. Commits; rolls back everything on any error."""
    if not 0 <= float(target_percent) < 100:
        raise CEAError("target must be a percentage between 0 and 100")
    stations, grid, sha = read_workbook(path)
    eligible = [s for s in stations if baseline_year in s["years"] and any(y > baseline_year for y in s["years"])]
    if limit:
        eligible = eligible[:int(limit)]
    done = {r[0] for r in conn.execute("SELECT s_no FROM CEA_Station").fetchall()}
    created, est_ids = 0, []
    try:
        sid = _ensure_reference(conn, target_percent, baseline_year, sha)
        for s in eligible:
            if s["s_no"] in done:
                continue
            q_b, e_b = s["years"][baseline_year]
            est = create_establishment(conn, s["name"], SECTOR, s["state"] or "India", baseline_kg=e_b * 1000.0, baseline_year=baseline_year)
            conn.execute("INSERT INTO CEA_Station (est_id, s_no, station_name, state, fuel, capacity_mw, workbook_sha256) VALUES (?,?,?,?,?,?,?)",
                         (est, s["s_no"], s["name"], s["state"], s["fuel"], s["capacity_mw"], sha))
            for end, (mwh, _t) in sorted(s["years"].items()):
                conn.execute("INSERT INTO Output_Record (est_id, year, quantity, unit, provenance, source_ref, recorded_by) "
                             "VALUES (?, ?, ?, ?, 'reported', ?, ?)", (est, end, mwh, OUTPUT_UNIT, f"{VERSION}, FY {_label(end)}", actor))
            for end, (_mwh, t_co2) in sorted(s["years"].items()):
                if end > baseline_year:
                    conn.execute("INSERT INTO Activity_Data (est_id, source_id, quantity, period) VALUES (?, ?, ?, ?)",
                                 (est, sid, t_co2 * 1000.0, str(end)))
            est_ids.append(est)
            created += 1
        EC.mark_provenance(conn, est_ids, "reported")
        EC.seed_metadata(conn)
        for est in est_ids:
            EC.sync(conn, est)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {"stations_in_workbook": len(stations), "eligible": len(eligible), "imported": created, "already": len(done & {s["s_no"] for s in eligible}),
            "sector": SECTOR, "target_percent": float(target_percent), "baseline_year": baseline_year, "workbook_sha256": sha, "grid": grid}


def import_grid_factor(conn, path, actor, year=None):
    """Make the CEA weighted-average grid factor (incl. RES, captive and imports) of a fiscal year the active Electricity factor.
    Skips when that exact version is already active. Returns the factors.import_rows result or None."""
    _stations, grid, _sha = read_workbook(path)
    if not grid:
        raise CEAError("grid emission rate not found in sheet 'Results'")
    year = int(year or max(grid))
    if year not in grid:
        raise CEAError(f"no grid factor for FY {_label(year)}")
    version = f"CEA v22.0 FY {_label(year)}"
    active = conn.execute("SELECT m.version FROM Emission_Factor f JOIN Emission_Source s ON s.source_id = f.source_id "
                          "LEFT JOIN Factor_Meta m ON m.factor_id = f.factor_id WHERE LOWER(s.source_name) = 'electricity' AND f.is_active = 1").fetchone()
    if active is not None and active["version"] == version:
        return None
    row = {"source_name": "Electricity", "factor_value": str(round(grid[year], 4)), "effective_year": str(year), "version": version,
           "source_ref": f"{VERSION}, User Guide Table S: weighted average grid emission rate incl. RES, captive and cross-border "
                         f"(t CO2/MWh = kg CO2/kWh), FY {_label(year)}", "geography": "India (all-India grid)"}
    return factors.import_rows(conn, [row], actor)
