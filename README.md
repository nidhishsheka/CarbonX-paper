# CarbonX
 
A carbon-credit registry with intensity-based crediting, tested on real Indian power-station data (CEA CO₂ Baseline Database v22.0) and a peer emissions benchmark (NYC LL84 2024).
 
## Requirements
 
- Python 3.9 or newer
 
## 1. Install
 
```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```
 
## 2. Build the database
 
```bash
python3 data/simulate_all.py --out cc_full.db --plants 120 --days 720 --force --admin-password "choose-a-password"
python3 scripts/import_cea.py --db cc_full.db
```
 
The first command builds a simulated market and plants and takes a few minutes. The second adds the 217 real CEA power stations and the CEA grid emission factor.
 
## 3. Run the app
 
```bash
CARBONX_DB=cc_full.db python3 wsgi.py
```
 
Open http://127.0.0.1:5000 and log in as `admin` with the password from step 2.
 
For reminders, alerts and auction expiry, run the background worker in a second terminal (with the same virtual environment active):
 
```bash
python3 -m app.platform.worker --db cc_full.db
```
 
On macOS, if port 5000 is busy, turn off AirPlay Receiver in System Settings → General → AirDrop & Handoff.
 
## 4. Run the experiments
 
```bash
python3 research/cea_intensity_experiment.py         # E1: absolute vs intensity crediting
python3 research/cea_leakage_experiment.py           # E3: grid-wide check
python3 research/nyc_repeated_splits.py --splits 20  # E2: benchmark over repeated splits (about 6 min)
python3 research/nyc_mondrian.py --splits 20         # E4: per-group intervals (about 6 min)
python3 research/agent_heldout_eval.py               # chatbot held-out evaluation
```
 
Each writes its tables and figures to its own folder under `research/`. The results are summarised in `research/PAPER_RESULTS.md` and `research/MODEL_ACCURACY.md`.
 
## 5. Run the tests (optional)
 
```bash
python3 -m pytest tests -q
```
 
## Settings (optional)
 
| Variable | Default | Meaning |
|---|---|---|
| `CARBONX_YEAR_START_MONTH` | `4` | First month of the compliance year (4 = April to March) |
| `CARBONX_PENALTY_MULTIPLE` | `2` | Penalty per missing credit, as a multiple of the recent trade price |
| `CARBONX_BENCHMARK_CAP` | `0` | `1` caps issuable credits at the peer benchmark's lower bound |
 
## Data
 
- `data/raw/cea/`: CEA CO₂ Baseline Database v22.0 and its user guide
- `research/data/`: NYC LL84 2024 building data and the UCI Steel Industry Energy Consumption dataset
 
All credits in this project are simulated and are not recognised by any registry.
 
