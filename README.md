# Live Digital Twin - Simulated Live Feed

This is the "Simulated Sensors -> Python Backend -> MySQL -> Power BI" slice of your
architecture diagram, built on the Kaggle **Solar Power Generation Data** dataset
(two plants, 34 days, 15-minute intervals, 22 inverters each):
https://www.kaggle.com/datasets/anikannal/solar-power-generation-data

Instead of treating the CSVs as a static file, `simulate_live_feed.py` replays them
one timestamp at a time with a real delay between ticks, so every row lands in MySQL
stamped with the *current* wall-clock time. To anything downstream (Power BI, the API,
the GenAI assistant) it looks exactly like a live plant feed.

## 1. Get the data
Download the 4 CSVs from the Kaggle link above and place them in `data/`:
```
data/Plant_1_Generation_Data.csv
data/Plant_1_Weather_Sensor_Data.csv
data/Plant_2_Generation_Data.csv
data/Plant_2_Weather_Sensor_Data.csv
```

## 2. Install & configure
```bash
pip install -r requirements.txt
cp .env.example .env      # then edit .env with your MySQL credentials
mysql -u root -p < sql/schema.sql
```

## 3. Start the live feed
```bash
python simulate_live_feed.py --plant both --speed 5 --loop
```
- `--speed 5` = one simulated 15-minute reading arrives every 5 real seconds
  (fast enough to demo, still readable). Lower it for a denser feed, raise it
  to slow things down.
- `--loop` restarts from day 1 once the 34 days run out, so the demo never dies.
- Module-temperature values above 50°C / 65°C automatically raise WARNING /
  CRITICAL rows in the `alerts` table as they stream in - this is what should
  drive your "Active Alerts" KPI and Alert Management module.

Leave this running in a terminal during your demo - it's your stand-in for
real SCADA/sensor hardware.

## 4. Start the backend API (optional but recommended)
```bash
uvicorn api:app --reload --port 8000
```
Endpoints:
- `GET /latest` - current reading per inverter
- `GET /summary/{plant_id}` - the KPI cards from your Power BI mockup slide
  (Plant Output, Efficiency, Active Alerts, Equipment Online)
- `GET /alerts` - active alerts
- `GET /trend/{plant_id}?minutes=240` - recent history for trend charts

This is also the data your GenAI assistant should call before answering a
question, so its answers are grounded in the live table rather than the LLM's
own guesses (e.g. fetch `/summary/1` and `/alerts`, drop the JSON into the
prompt, then ask the model to summarize it in plain language).

## 5. Connect Power BI
Two options, both valid for the architecture you presented:

**A. Direct to MySQL (simplest for a student project)**
Get Data → MySQL Database → server `localhost`, database `digital_twin`.
Pull in `v_latest_generation`, `v_latest_weather`, and `alerts`. Set the
dataset to refresh (Power BI Desktop: click Refresh while the simulator is
running; Power BI Service: schedule a refresh) so the dashboard visibly
updates as new ticks arrive.

**B. Through the API**
Get Data → Web → `http://localhost:8000/summary/1` etc. Slightly more setup,
but matches the "Python Backend - API + Processing" box in your diagram more
literally, and reuses the same endpoints your GenAI assistant calls.

## Notes on the dataset itself
- Two plants, each with 22 inverters (`SOURCE_KEY`), readings every 15 minutes
  over 34 days — real Indian solar-plant data, not synthetic.
- Generation files: `DC_POWER`, `AC_POWER`, `DAILY_YIELD`, `TOTAL_YIELD`.
- Weather files: `AMBIENT_TEMPERATURE`, `MODULE_TEMPERATURE`, `IRRADIATION`.
- There's no real anomaly/fault data in this dataset, so the WARNING/CRITICAL
  thresholds in `simulate_live_feed.py` are ones I picked to make the Alert
  Management module demoable — tune them if you want alerts to fire more or
  less often during your demo.
