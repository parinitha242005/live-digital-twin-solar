"""
Live Digital Twin - Simulated Live Feed (generation data only)
================================================================
Replays the Kaggle "Solar Power Generation Data" dataset
(https://www.kaggle.com/datasets/anikannal/solar-power-generation-data)
into MySQL one tick at a time, so it behaves like a live sensor feed.

What this version does
----------------------
* Streams BOTH plants side by side, aligned by timestamp: each step inserts the
  readings both plants have for the same 15-minute moment, then waits --speed seconds.
* Logs an alert in the `alerts` table whenever an inverter's efficiency
  (AC power / DC power) drops below 95% (WARNING) or 90% (CRITICAL), or it
  produces no AC power while receiving DC power, or it outputs nothing in
  daylight while the rest of the plant produces (CRITICAL).
  These thresholds match the v_equipment_status view in sql/views.sql.

Usage
-----
    python simulate_live_feed.py --plant both --speed 1 --loop
    python simulate_live_feed.py --plant 1 --speed 5 --loop --reset

Options
-------
--plant   1, 2, or both   (default: both)
--speed   real seconds between ticks (default: 5)
--loop    start again from the beginning when the data runs out
--reset   empty the tables before starting
"""

import argparse
import os
import time
from datetime import datetime

import mysql.connector
import pandas as pd
from dotenv import load_dotenv

load_dotenv()

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "user": os.getenv("DB_USER", "root"),
    "password": os.getenv("DB_PASSWORD", ""),
    "database": os.getenv("DB_NAME", "digital_twin"),
}

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

# Plant 1 reports DC power about 10x larger than AC in this dataset (a known
# unit quirk; measured AC/DC ratio was 0.098), so it is scaled before comparing.
DC_SCALE = {"1": 10.0, "2": 1.0}
WARN_EFF = 0.95
DAYLIGHT_DC = 300.0  # plant counts as in daylight above this average scaled DC power
CRIT_EFF = 0.90


def parse_dates(col: pd.Series) -> pd.Series:
    """Parse ISO dates first; fall back to day-first (dd-mm-yyyy) if that fails."""
    parsed = pd.to_datetime(col, format="ISO8601", errors="coerce")
    if parsed.isna().mean() > 0.5:
        parsed = pd.to_datetime(col, dayfirst=True, errors="coerce")
    return parsed


def load_plant(plant_id: str):
    """Return a list of (timestamp, rows) ticks in time order for one plant."""
    path = os.path.join(DATA_DIR, f"Plant_{plant_id}_Generation_Data.csv")
    gen = pd.read_csv(path)
    gen["DATE_TIME"] = parse_dates(gen["DATE_TIME"])
    gen = gen.dropna(subset=["DATE_TIME"]).sort_values("DATE_TIME")
    gen["PLANT_ID"] = plant_id
    return list(gen.groupby("DATE_TIME"))


def insert_generation(cursor, rows: pd.DataFrame, ingested_at: datetime):
    sql = """
        INSERT INTO plant_generation
            (plant_id, source_key, source_date_time, ingested_at,
             dc_power, ac_power, daily_yield, total_yield)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """
    values = [
        (r.PLANT_ID, r.SOURCE_KEY, r.DATE_TIME.to_pydatetime(), ingested_at,
         float(r.DC_POWER), float(r.AC_POWER), float(r.DAILY_YIELD), float(r.TOTAL_YIELD))
        for r in rows.itertuples()
    ]
    cursor.executemany(sql, values)


def find_alerts(rows: pd.DataFrame, ingested_at: datetime):
    """Return alert tuples for inverters that look unhealthy in this tick."""
    alerts = []
    scale = DC_SCALE[str(rows["PLANT_ID"].iloc[0])]
    daylight = (rows["DC_POWER"].astype(float) / scale).mean() > DAYLIGHT_DC
    for r in rows.itertuples():
        dc = float(r.DC_POWER) / DC_SCALE[r.PLANT_ID]
        ac = float(r.AC_POWER)
        if dc <= 0:
            if daylight:  # zero output while the rest of the plant produces
                alerts.append((r.PLANT_ID, r.SOURCE_KEY, ingested_at, "CRITICAL",
                               "No output in daylight while other inverters produce"))
            continue  # otherwise idle at night: not a fault
        eff = ac / dc
        if ac <= 0:
            alerts.append((r.PLANT_ID, r.SOURCE_KEY, ingested_at, "CRITICAL",
                           "No AC output while DC power is present"))
        elif eff < CRIT_EFF:
            alerts.append((r.PLANT_ID, r.SOURCE_KEY, ingested_at, "CRITICAL",
                           f"Efficiency {eff*100:.1f}% is below {CRIT_EFF*100:.0f}%"))
        elif eff < WARN_EFF:
            alerts.append((r.PLANT_ID, r.SOURCE_KEY, ingested_at, "WARNING",
                           f"Efficiency {eff*100:.1f}% is below {WARN_EFF*100:.0f}%"))
    return alerts


def insert_alerts(cursor, alerts):
    if alerts:
        cursor.executemany(
            "INSERT INTO alerts (plant_id, source_key, raised_at, severity, message) "
            "VALUES (%s, %s, %s, %s, %s)", alerts)


def run(plants, speed_seconds, loop, reset):
    conn = mysql.connector.connect(**DB_CONFIG)
    cursor = conn.cursor()

    if reset:
        for table in ("alerts", "plant_generation", "plant_weather"):
            cursor.execute(f"TRUNCATE TABLE {table}")
        conn.commit()
        print("Tables emptied.")

    # Index each plant's ticks by timestamp so both plants stay aligned in time.
    # (The two files have different numbers of missing ticks, so stepping them
    # by position would let one plant drift hours away from the other.)
    ticks = {p: dict(load_plant(p)) for p in plants}
    timeline = sorted(set().union(*[set(t) for t in ticks.values()]))
    for p, t in ticks.items():
        print(f"Plant {p}: {len(t)} ticks ({min(t)} -> {max(t)})")

    while True:
        for ts in timeline:
            now = datetime.now()
            parts = []
            for p, t in ticks.items():
                if ts not in t:
                    continue  # this plant has no reading at this time
                rows = t[ts]
                insert_generation(cursor, rows, now)
                found = find_alerts(rows, now)
                insert_alerts(cursor, found)
                parts.append(f"plant {p} ({len(found)} alert(s))")
            conn.commit()
            print(f"[{now:%Y-%m-%d %H:%M:%S}] data time {ts:%Y-%m-%d %H:%M} | " + " | ".join(parts))
            time.sleep(speed_seconds)

        if not loop:
            break
        print("Reached the end of the dataset, starting again...")

    cursor.close()
    conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Simulate a live sensor feed from the Kaggle solar dataset")
    parser.add_argument("--plant", choices=["1", "2", "both"], default="both")
    parser.add_argument("--speed", type=float, default=5.0, help="real seconds between ticks")
    parser.add_argument("--loop", action="store_true", help="start again when the data runs out")
    parser.add_argument("--reset", action="store_true", help="empty the tables before starting")
    args = parser.parse_args()
    run(["1", "2"] if args.plant == "both" else [args.plant], args.speed, args.loop, args.reset)
