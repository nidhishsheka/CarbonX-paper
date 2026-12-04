"""Paper-version pages: the intensity-vs-absolute comparison, output records, and the peer benchmark."""
import json
import math
import os

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..auth import acting_est_id, login_required
from ..db import get_db
from ..services import compliance as K
from ..services import fiscal
from ..services import peer_benchmark as PB

bp = Blueprint("paper", __name__)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _int(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def comparison(conn, year, est_ids=None):
    """For every intensity-basis establishment with output in its baseline year and in `year`: both rules side by side.
    absolute credit = baseline x (1 - r) - emissions; intensity credit = allowance - emissions; their difference is the output effect,
    (1 - r) x baseline intensity x (baseline output - output), which the absolute rule awards for producing less."""
    q = ("SELECT e.est_id, e.est_name, e.location, r.baseline_emission_kg, r.reduction_percent FROM Establishment e "
         "JOIN Sector_Basis sb ON sb.sector = e.est_type AND sb.basis = 'intensity' JOIN Carbon_Report_View r ON r.est_id = e.est_id")
    rows = conn.execute(q + " ORDER BY e.est_name").fetchall()
    out = []
    for r in rows:
        if est_ids is not None and r["est_id"] not in est_ids:
            continue
        p = K.position(conn, r["est_id"], year)
        d = p["allowance_detail"]
        if not (p["records"] and d["allowance_set"]):
            continue
        red = float(r["reduction_percent"] or 0) / 100.0
        emis = p["emissions_kg"]
        absolute_t = (float(r["baseline_emission_kg"]) * (1 - red) - emis) / 1000.0
        intensity_t = (p["allowance_kg"] - emis) / 1000.0
        out.append({"est_id": r["est_id"], "name": r["est_name"], "location": r["location"], "baseline_year": d["baseline_year"],
                    "i_base": d["baseline_intensity"], "i_target": d["target_intensity"], "i_actual": emis / d["output"],
                    "output_change": d["output"] / d["baseline_output"] - 1, "output": d["output"], "baseline_output": d["baseline_output"], "intensity_t": intensity_t, "absolute_t": absolute_t,
                    "output_effect_t": absolute_t - intensity_t, "status": p["status"], "surplus_t": p["surplus_t"],
                    "obligation_t": p["obligation_t"]})
    s = {"n": len(out), "abs_surplus": sum(x["absolute_t"] > 0 for x in out), "int_surplus": sum(x["intensity_t"] > 0 for x in out),
         "abs_only": sum(x["absolute_t"] > 0 >= x["intensity_t"] for x in out),
         "abs_issued": sum(max(x["absolute_t"], 0) for x in out), "int_issued": sum(max(x["intensity_t"], 0) for x in out)}
    return out, s


@bp.route("/intensity")
@login_required
def intensity():
    conn = get_db()
    try:
        years = [r[0] for r in conn.execute("SELECT DISTINCT o.year FROM Output_Record o JOIN Establishment e ON e.est_id = o.est_id "
                                            "JOIN Sector_Basis sb ON sb.sector = e.est_type AND sb.basis = 'intensity' ORDER BY o.year DESC").fetchall()]
        year = _int(request.args.get("year"), years[0] if years else fiscal.current(__import__("datetime").date.today()))
        rows, s = comparison(conn, year)
        sectors = [dict(r) for r in conn.execute("SELECT sb.sector, sb.output_unit, sb.note, rp.reduction_percent FROM Sector_Basis sb "
                                                 "LEFT JOIN Current_Reduction_Policy rp ON rp.sector = sb.sector WHERE sb.basis = 'intensity'").fetchall()]
    finally:
        conn.close()
    return render_template("intensity.html", rows=rows, s=s, year=year, years=years, sectors=sectors)


@bp.route("/output", methods=["GET", "POST"])
@login_required
def output():
    """Record production for a compliance year. Intensity sectors need it for every year (and the baseline year)."""
    conn = get_db()
    try:
        admin = g.user["role"] == "admin"
        if request.method == "POST":
            est = acting_est_id(request.form.get("est_id", 0))
            year, unit = _int(request.form.get("year")), (request.form.get("unit") or "").strip()
            try:
                qty = float(request.form.get("quantity", ""))
            except ValueError:
                qty = float("nan")
            if year is None or not 2000 <= year <= 2200:
                abort(400, "year must be a compliance year between 2000 and 2200")
            if not math.isfinite(qty) or qty <= 0:
                abort(400, "quantity must be a positive number")
            if not 1 <= len(unit) <= 40:
                abort(400, "unit is required")
            if conn.execute("SELECT 1 FROM Establishment WHERE est_id = ?", (est,)).fetchone() is None:
                abort(404)
            closed = conn.execute("SELECT 1 FROM Compliance_Statement WHERE est_id = ? AND year = ?", (est, year)).fetchone()
            if closed:
                abort(409, f"{fiscal.label(year)} is closed for this establishment; its output can no longer change")
            conn.execute("INSERT INTO Output_Record (est_id, year, quantity, unit, provenance, source_ref, recorded_by) VALUES (?,?,?,?,?,?,?)",
                         (est, year, qty, unit, "reported", (request.form.get("source_ref") or "").strip()[:200] or None, g.user["username"]))
            conn.commit()
            flash(f"Output for {fiscal.label(year)} recorded.")
            return redirect(url_for("paper.output", est_id=est if admin else None))
        est = _int(request.args.get("est_id")) if admin else g.user["est_id"]
        ests = [dict(r) for r in conn.execute("SELECT est_id, est_name FROM Establishment ORDER BY est_name").fetchall()] if admin else []
        rows, unit, basis = [], None, None
        if est:
            rows = [dict(r) for r in conn.execute("SELECT * FROM Output_Record WHERE est_id = ? ORDER BY year DESC, output_id DESC", (est,)).fetchall()]
            basis, unit = K.basis(conn, est)
    finally:
        conn.close()
    return render_template("output.html", admin=admin, est=est, ests=ests, rows=rows, unit=unit, basis=basis)


def _model_card():
    cfg = PB.load_config()
    robust = None
    path = os.path.join(ROOT, "research", "robustness_results", "summary.json")
    if os.path.exists(path):
        with open(path) as f:
            robust = json.load(f)
    sub = []
    path = os.path.join(ROOT, "research", "robustness_results", "subgroup_coverage.csv")
    if os.path.exists(path):
        import csv
        with open(path) as f:
            sub = [dict(r) for r in csv.DictReader(f)]
    return cfg, robust, sub


@bp.route("/benchmark", methods=["GET", "POST"])
@login_required
def benchmark():
    conn = get_db()
    try:
        admin = g.user["role"] == "admin"
        cfg = PB.load_config()
        ests = [dict(r) for r in conn.execute("SELECT est_id, est_name FROM Establishment ORDER BY est_name").fetchall()] if admin else \
            [dict(r) for r in conn.execute("SELECT est_id, est_name FROM Establishment WHERE est_id = ?", (g.user["est_id"],)).fetchall()]
        result, error, saved, form = None, None, None, {}
        if request.method == "POST":
            form = request.form.to_dict()
            est = _int(form.get("est_id"))
            year = _int(form.get("year"))
            if est and not admin and est != g.user["est_id"]:
                abort(403)
            reported = None
            try:
                if est and year:
                    p = K.position(conn, est, year)
                    reported = p["emissions_kg"] / 1000.0 if p["records"] else None
                result = PB.predict(form, reported)
            except (PB.BenchmarkError, K.ComplianceError) as e:
                error = str(e)
            if result and est and year:
                conn.execute("INSERT INTO Benchmark_Prediction (est_id, year, model_version, expected_tco2e, lower_tco2e, upper_tco2e, inputs_json, created_by) "
                             "VALUES (?,?,?,?,?,?,?,?)", (est, year, result["model_version"], result["expected_tco2e"], result["lower_tco2e"],
                                                          result["upper_tco2e"], json.dumps(result["inputs"], sort_keys=True), g.user["username"]))
                conn.commit()
                saved = {"est_id": est, "year": year, "position": K.position(conn, est, year)}
        history = [dict(r) for r in conn.execute(
            "SELECT b.*, e.est_name FROM Benchmark_Prediction b JOIN Establishment e ON e.est_id = b.est_id "
            + ("" if admin else "WHERE b.est_id = ? ") + "ORDER BY b.prediction_id DESC LIMIT 20", () if admin else (g.user["est_id"],)).fetchall()]
    finally:
        conn.close()
    return render_template("benchmark.html", cfg=cfg, ests=ests, result=result, error=error, saved=saved, form=form, history=history,
                           cap_on=os.environ.get("CARBONX_BENCHMARK_CAP", "0") == "1", fields=PB.NUMERIC_FIELDS)


@bp.route("/benchmark/model")
def benchmark_model():
    cfg, robust, sub = _model_card()
    return render_template("benchmark_model.html", cfg=cfg, robust=robust, sub=sub)
