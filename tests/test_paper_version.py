"""The paper version: fiscal compliance years, intensity crediting on CEA stations, the peer benchmark, and the penalty default.

The inherited suite runs in calendar mode (conftest); every test here sets the mode it needs.
"""
import datetime
import json
import math
import os

import pytest

from app import dialect
from app.services import cea
from app.services import compliance as K
from app.services import credits as C
from app.services import emission_calc as EC
from app.services import fiscal as FY

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XLSX = os.path.join(ROOT, "data", "raw", "cea", "Baseline_Carbon_Dioxide_Emission_Database_Version_22.0.xlsx")
AFTER = datetime.date(2026, 11, 27)                     # after the FY 2025-26 deadline (30 April 2026)


@pytest.fixture
def fiscal(monkeypatch):
    monkeypatch.setenv("CARBONX_YEAR_START_MONTH", "4")


@pytest.fixture
def conn(db_path):
    c = dialect.connect(db_path)
    yield c
    c.close()


def _source(conn, name="Electricity"):
    return conn.execute("SELECT source_id FROM Emission_Source WHERE source_name = ?", (name,)).fetchone()[0]


def _activity(conn, est, period, qty, source="Electricity"):
    conn.execute("INSERT INTO Activity_Data (est_id, source_id, quantity, period) VALUES (?,?,?,?)", (est, _source(conn, source), qty, period))
    EC.sync(conn, est)
    conn.commit()


def _new_est(conn, name, sector, baseline_kg, baseline_year=2024):
    from app.services.establishments import create_establishment
    e = create_establishment(conn, name, sector, "Udupi", baseline_kg=baseline_kg, baseline_year=baseline_year)
    conn.commit()
    return e


# ------------------------------------------------------------------------------------------------ fiscal years
def test_fiscal_year_helpers(fiscal):
    assert FY.label(2026) == "FY 2025-26"
    assert FY.bounds(2026) == (datetime.date(2025, 4, 1), datetime.date(2026, 3, 31))
    assert FY.deadline(2026) == datetime.date(2026, 4, 30)
    assert [FY.year_of_period(p) for p in ("2026", "2025-04", "2025-03", "2026-03", "2026-04", "2026-Q1", "", None)] == \
        [2026, 2026, 2025, 2026, 2027, None, None, None]
    assert FY.current(datetime.date(2026, 3, 31)) == 2026 and FY.current(datetime.date(2026, 4, 1)) == 2027
    assert len(FY.periods(2026)) == 13 and FY.periods(2026)[1] == "2025-04" and FY.periods(2026)[-1] == "2026-03"


def test_calendar_mode_is_the_main_line_rule(monkeypatch):
    monkeypatch.setenv("CARBONX_YEAR_START_MONTH", "1")
    assert FY.label(2026) == "2026" and FY.deadline(2026) == datetime.date(2027, 1, 30)
    assert FY.year_of_period("2026-Q1") == 2026 and FY.year_of_period("2026-04") == 2026


def test_bad_setting_falls_back_to_april(monkeypatch):
    for v in ("13", "0", "x"):
        monkeypatch.setenv("CARBONX_YEAR_START_MONTH", v)
        assert FY.start_month() == 4


def test_sql_filter_selects_exactly_the_fiscal_year(fiscal, conn):
    est = _new_est(conn, "FY Co", "Manufacturing", 9_000_000)
    for p, q in (("2025-03", 1), ("2025-04", 10), ("2025-12", 100), ("2026-03", 1000), ("2026-04", 10000), ("2026", 100000)):
        _activity(conn, est, p, q)
    sql, ps = FY.sql_filter(2026)
    got = sorted(r[0] for r in conn.execute("SELECT period FROM Emission_Calc WHERE est_id = ? AND " + sql, (est, *ps)).fetchall())
    assert got == ["2025-04", "2025-12", "2026", "2026-03"]
    assert FY.sql_filter("not a year") == ("1 = 0", [])


def test_position_counts_april_to_march_and_uses_the_fiscal_deadline(fiscal, conn):
    est = _new_est(conn, "FY Co", "Manufacturing", 9_000_000)
    for p, q in (("2025-03", 1), ("2025-04", 10), ("2026-03", 1000), ("2026-04", 10000)):
        _activity(conn, est, p, q)
    factor = conn.execute("SELECT factor_value FROM Emission_Factor WHERE source_id = ? AND is_active = 1", (_source(conn),)).fetchone()[0]
    p = K.position(conn, est, 2026, AFTER)
    assert p["records"] == 2 and p["emissions_kg"] == pytest.approx(1010 * factor)
    assert p["deadline"] == "2026-04-30" and p["year_label"] == "FY 2025-26" and p["year_ended"]
    assert K.position(conn, est, 2027, AFTER)["emissions_kg"] == pytest.approx(10000 * factor)
    assert K.focus_year(conn, est, AFTER) == 2027
    assert K.years(conn, est, AFTER)[:3] == [2027, 2026, 2025]


def test_close_year_waits_for_the_fiscal_deadline(fiscal, conn):
    with pytest.raises(K.ComplianceError):
        K.close_year(conn, 2026, "admin", datetime.date(2026, 4, 30))
    assert K.close_year(conn, 2026, "admin", datetime.date(2026, 5, 1))["closed"] > 0


def test_surrender_rejects_a_year_that_has_not_begun(fiscal, conn):
    est = _new_est(conn, "Early", "Manufacturing", 1000)
    with pytest.raises(K.ComplianceError, match="begun"):
        K.surrender(conn, est, 2027, 1, "admin", datetime.date(2026, 3, 31))     # FY 2026-27 starts 1 April 2026


def test_emission_forecast_restarts_its_running_total_in_april(fiscal):
    from app.ml.emissions import forecast_series
    periods = ["2025-10", "2025-11", "2025-12", "2026-01", "2026-02"]
    r = forecast_series(periods, [100.0] * 5, actual_total=500.0, allowed_limit=10_000, horizon=3, annual=True)
    cum = [s["cumulative_kg"] for s in r["steps"]]                  # 2026-03 continues FY 2025-26, 2026-04 starts FY 2026-27
    assert cum[0] == pytest.approx(600, rel=1e-6) and cum[1] == pytest.approx(100, rel=1e-6)


# ------------------------------------------------------------------------------------------------ intensity rule
def test_absolute_sectors_keep_the_main_line_allowance(fiscal, conn):
    for r in conn.execute("SELECT est_id, allowed_limit FROM Carbon_Report_View").fetchall():
        d = K.allowance_detail(conn, r["est_id"], 2026)
        assert d["basis"] == "absolute"
        if d["allowance_set"]:
            assert d["allowance_kg"] == pytest.approx(float(r["allowed_limit"]))


def test_intensity_allowance_scales_with_output_and_needs_it(fiscal, conn, monkeypatch):
    conn.execute("INSERT INTO Sector_Basis (sector, basis, output_unit) VALUES ('Test Kiln', 'intensity', 't clinker')")
    conn.execute("INSERT INTO Reduction_Policy (sector, reduction_percent, effective_year) VALUES ('Test Kiln', 10, 2024)")
    est = _new_est(conn, "Kiln Co", "Test Kiln", 100_000)                    # 100 t in FY 2023-24
    _activity(conn, est, "2026", 50_000, "Diesel")
    emis = K.position(conn, est, 2026, AFTER)["emissions_kg"]
    p = K.position(conn, est, 2026, AFTER)
    assert p["status"] == "no_output" and not p["allowance_set"] and p["obligation_t"] == 0 and p["surplus_t"] == 0
    conn.execute("INSERT INTO Output_Record (est_id, year, quantity, unit, recorded_by) VALUES (?, 2024, 1000, 't clinker', 't')", (est,))
    assert K.position(conn, est, 2026, AFTER)["allowance_detail"]["missing"] == "output"
    conn.execute("INSERT INTO Output_Record (est_id, year, quantity, unit, recorded_by) VALUES (?, 2026, 1500, 't clinker', 't')", (est,))
    p = K.position(conn, est, 2026, AFTER)
    allow = 100_000 / 1000 * 0.9 * 1500                                    # baseline intensity x (1 - r) x output
    assert p["allowance_kg"] == pytest.approx(allow)
    gap = emis - allow
    assert p["obligation_t"] == (math.ceil(gap / 1000 - 1e-9) if gap > 0 else 0)
    assert p["surplus_t"] == (math.floor(-gap / 1000 + 1e-9) if gap < 0 else 0)
    conn.execute("INSERT INTO Output_Record (est_id, year, quantity, unit, recorded_by) VALUES (?, 2026, 3000, 't clinker', 't')", (est,))
    assert K.position(conn, est, 2026, AFTER)["allowance_kg"] == pytest.approx(2 * allow)  # the latest figure counts
    conn.commit()


def test_a_year_closed_without_output_is_not_reported(fiscal, conn):
    conn.execute("INSERT INTO Sector_Basis (sector, basis, output_unit) VALUES ('Test Kiln', 'intensity', 't')")
    est = _new_est(conn, "Silent Kiln", "Test Kiln", 100_000)
    _activity(conn, est, "2026", 50_000, "Diesel")
    K.close_year(conn, 2026, "admin", AFTER)
    st = conn.execute("SELECT status FROM Compliance_Statement WHERE est_id = ? AND year = 2026", (est,)).fetchone()
    assert st["status"] == "no_report"


# ------------------------------------------------------------------------------------------------ CEA data
@pytest.fixture
def cea_db(fiscal, conn):
    r = cea.import_stations(conn, XLSX, "test", target_percent=2.0)
    return conn, r


def test_cea_import_creates_reported_intensity_stations(cea_db):
    conn, r = cea_db
    assert r["stations_in_workbook"] == 589 and r["eligible"] == r["imported"] == 217
    assert r["workbook_sha256"].startswith("f2341efe03d2")
    n = conn.execute("SELECT COUNT(*) FROM CEA_Station").fetchone()[0]
    assert n == 217
    prov = {x[0] for x in conn.execute("SELECT p.provenance FROM CEA_Station s JOIN Est_Provenance p ON p.est_id = s.est_id").fetchall()}
    assert prov == {"reported"}
    assert EC.verify(conn)["ok"]
    again = cea.import_stations(conn, XLSX, "test")
    assert again["imported"] == 0 and again["already"] == 217


def test_cea_figures_match_the_workbook(cea_db):
    conn, _ = cea_db
    stations, _grid, _ = cea.read_workbook(XLSX)
    by_no = {s["s_no"]: s for s in stations}
    for s_no, est in conn.execute("SELECT s_no, est_id FROM CEA_Station ORDER BY s_no LIMIT 40").fetchall():
        s = by_no[s_no]
        q_b, e_b = s["years"][2024]
        p = K.position(conn, est, 2026, AFTER)
        if 2026 not in s["years"]:
            assert p["status"] in ("no_report", "no_data")
            continue
        q_a, e_a = s["years"][2026]
        assert p["emissions_kg"] == pytest.approx(e_a * 1000)
        assert p["allowance_kg"] == pytest.approx(e_b / q_b * 0.98 * q_a * 1000)


def test_intensity_page_reproduces_experiment_e1(cea_db, app, make_user, login_as):
    """research/cea_intensity_experiment.py, FY 2025-26 at a 2% target: 141 vs 51 stations in surplus, 85.1 Mt vs 7.28 Mt."""
    conn, _ = cea_db
    from app.web.paper import comparison
    rows, s = comparison(conn, 2026)
    assert (s["n"], s["abs_surplus"], s["int_surplus"], s["abs_only"]) == (214, 141, 51, 114)
    assert s["abs_issued"] == pytest.approx(85_091_897, rel=1e-6) and s["int_issued"] == pytest.approx(7_277_803, rel=1e-6)
    for x in rows:                                       # the output effect is exactly (1 - r) x baseline intensity x (Q_b - Q_a)
        assert x["output_effect_t"] == pytest.approx(0.98 * x["i_base"] * (x["baseline_output"] - x["output"]) / 1000, rel=1e-6, abs=1e-6)
    make_user("ana", role="admin")
    html = login_as("ana").get("/intensity?year=2026").get_data(as_text=True)
    assert "85,091,897 t" in html and "7,277,803 t" in html


def test_cea_issuance_is_capped_by_the_intensity_surplus_and_needs_verification(cea_db):
    conn, _ = cea_db
    est = next(e for (e,) in conn.execute("SELECT est_id FROM CEA_Station ORDER BY s_no").fetchall()
               if K.position(conn, e, 2026, AFTER)["surplus_t"] > 0)
    el = C.eligibility(conn, est, 2026)
    assert el["surplus_t"] == K.position(conn, est, 2026)["surplus_t"] and el["unverified_records"] == 1 and not el["eligible"]
    cid = conn.execute("SELECT calc_id FROM Emission_Calc WHERE est_id = ? AND period = '2026'", (est,)).fetchone()[0]
    EC.attach_evidence(conn, cid, "CEA v22.0 station row", "ab" * 32, "plant")
    EC.review(conn, cid, "verifier", "verified")
    conn.commit()
    el = C.eligibility(conn, est, 2026)
    assert el["eligible"] and el["headroom_t"] == el["surplus_t"]


def test_cea_grid_factor_import(fiscal, conn):
    out = cea.import_grid_factor(conn, XLSX, "test")
    assert out[0]["factor_value"] == pytest.approx(0.6751)
    row = conn.execute("SELECT f.factor_value, m.version FROM Emission_Factor f JOIN Emission_Source s ON s.source_id = f.source_id "
                       "JOIN Factor_Meta m ON m.factor_id = f.factor_id WHERE s.source_name = 'Electricity' AND f.is_active = 1").fetchone()
    assert row["version"] == "CEA v22.0 FY 2025-26"
    assert cea.import_grid_factor(conn, XLSX, "test") is None                   # already active
    _s, grid, _ = cea.read_workbook(XLSX)
    assert round(grid[2026], 3) == 0.675                                          # User Guide v22.0, Table S


def test_cea_rejects_a_wrong_workbook(tmp_path, conn):
    from openpyxl import Workbook
    wb = Workbook()
    wb.save(tmp_path / "x.xlsx")
    with pytest.raises(cea.CEAError):
        cea.import_stations(conn, str(tmp_path / "x.xlsx"), "t")
    assert conn.execute("SELECT COUNT(*) FROM CEA_Station").fetchone()[0] == 0


# ------------------------------------------------------------------------------------------------ peer benchmark
def _save_benchmark(conn, est, year, lower_t):
    conn.execute("INSERT INTO Benchmark_Prediction (est_id, year, model_version, expected_tco2e, lower_tco2e, upper_tco2e, inputs_json, created_by) "
                 "VALUES (?, ?, 'test', ?, ?, ?, '{}', 'test')", (est, year, lower_t * 2, lower_t, lower_t * 4))
    conn.commit()


def test_benchmark_changes_nothing_unless_the_cap_is_on(fiscal, conn, monkeypatch):
    est = _new_est(conn, "Office Co", "Manufacturing", 200_000)
    _activity(conn, est, "2026", 30_000)
    before = K.position(conn, est, 2026, AFTER)
    assert before["surplus_t"] > 10
    emis_t = before["emissions_kg"] / 1000
    _save_benchmark(conn, est, 2026, emis_t + 5.5)
    monkeypatch.delenv("CARBONX_BENCHMARK_CAP", raising=False)
    assert K.position(conn, est, 2026, AFTER)["surplus_t"] == before["surplus_t"]
    monkeypatch.setenv("CARBONX_BENCHMARK_CAP", "1")
    p = K.position(conn, est, 2026, AFTER)
    assert p["surplus_t"] == 5 and p["surplus_uncapped_t"] == before["surplus_t"] and p["benchmark_capped"]
    assert C.eligibility(conn, est, 2026)["surplus_t"] == 5


def test_benchmark_cap_never_touches_a_deficit(fiscal, conn, monkeypatch):
    monkeypatch.setenv("CARBONX_BENCHMARK_CAP", "1")
    est = _new_est(conn, "Over Co", "Manufacturing", 1_000)
    _activity(conn, est, "2026", 30_000)
    before = K.position(conn, est, 2026, AFTER)
    _save_benchmark(conn, est, 2026, 0.001)
    after = K.position(conn, est, 2026, AFTER)
    assert after["obligation_t"] == before["obligation_t"] > 0 and after["surplus_t"] == 0


def test_benchmark_page_saves_and_reports(fiscal, app, make_user, login_as, db_path):
    make_user("ana", role="admin")
    c = login_as("ana")
    r = c.post("/benchmark", data={"primary_property_type_self": "Office", "borough": "MANHATTAN", "largest_property_use_type_1": "50000",
                                   "est_id": "1", "year": "2026"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Saved for this establishment and FY 2025-26" in html and "No credits were changed" in html
    conn = dialect.connect(db_path)
    row = conn.execute("SELECT * FROM Benchmark_Prediction WHERE est_id = 1 AND year = 2026").fetchone()
    assert row is not None and row["lower_tco2e"] < row["expected_tco2e"] < row["upper_tco2e"]
    assert json.loads(row["inputs_json"])["primary_property_type_self"] == "Office"
    conn.close()
    assert "Unsupported property type" in c.post("/benchmark", data={"primary_property_type_self": "Spaceport",
                                                                      "largest_property_use_type_1": "10"}).get_data(as_text=True)
    assert app.test_client().get("/benchmark/model").status_code == 200           # public, like /methodology


def test_a_company_can_only_benchmark_itself(fiscal, app, make_user, login_as):
    make_user("co", est_id=1)
    c = login_as("co")
    r = c.post("/benchmark", data={"primary_property_type_self": "Office", "largest_property_use_type_1": "1000", "est_id": "2", "year": "2026"})
    assert r.status_code == 403


# ------------------------------------------------------------------------------------------------ output page
def test_output_page_rules(fiscal, app, make_user, login_as, db_path):
    make_user("co", est_id=1)
    c = login_as("co")
    ok = c.post("/output", data={"est_id": "2", "year": "2026", "quantity": "1200", "unit": "t"})   # est_id is ignored for companies
    assert ok.status_code == 302
    conn = dialect.connect(db_path)
    assert conn.execute("SELECT est_id, quantity, recorded_by FROM Output_Record").fetchall()[0][:] == (1, 1200.0, "co")
    for bad in ({"year": "2026", "quantity": "nan", "unit": "t"}, {"year": "2026", "quantity": "-1", "unit": "t"},
                {"year": "1999", "quantity": "1", "unit": "t"}, {"year": "2026", "quantity": "1", "unit": ""}):
        assert c.post("/output", data=bad).status_code == 400
    K.close_year(conn, 2026, "admin", AFTER)
    conn.close()
    assert c.post("/output", data={"year": "2026", "quantity": "5", "unit": "t"}).status_code == 409
    assert "FY 2025-26" in c.get("/output").get_data(as_text=True)


# ------------------------------------------------------------------------------------------------ penalty
def test_penalty_multiple_defaults_to_two(monkeypatch):
    monkeypatch.delenv("CARBONX_PENALTY_MULTIPLE", raising=False)
    assert K.penalty_multiple() == 2.0
    monkeypatch.setenv("CARBONX_PENALTY_MULTIPLE", "3")
    assert K.penalty_multiple() == 3.0
    for bad in ("x", "-1", "nan", "inf"):
        monkeypatch.setenv("CARBONX_PENALTY_MULTIPLE", bad)
        assert K.penalty_multiple() == 2.0


def test_pages_render_in_fiscal_mode(fiscal, cea_db, app, make_user, login_as):
    make_user("ana", role="admin")
    c = login_as("ana")
    for path in ("/compliance?year=2026", "/report", "/methodology", "/accounting?year=2026", "/output?est_id=1", "/intensity?year=2025"):
        r = c.get(path)
        assert r.status_code == 200, path
    assert "FY 2025-26" in c.get("/compliance?year=2026").get_data(as_text=True)
    assert "April to March" in c.get("/methodology").get_data(as_text=True)
