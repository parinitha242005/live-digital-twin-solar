"""
Live Digital Twin - Python Backend API
========================================
The "Python Backend - API + Processing" box in your architecture diagram.
Reads from MySQL (populated live by simulate_live_feed.py) and serves:
  - /latest         current reading per inverter (Equipment Monitoring)
  - /summary/{plant} KPI cards for Power BI / dashboard (Plant Overview)
  - /alerts          active alerts (Alert Management)
  - /trend/{plant}   recent history for trend charts

Power BI can call this via a Web/JSON data source, or you can point Power BI
directly at MySQL and use this API only for the GenAI assistant's grounding
data (Selected Plant Data -> Python + GenAI, per the architecture slide).

Run:  uvicorn api:app --reload --port 8000
"""
import json
import os
from datetime import datetime, timedelta

import mysql.connector
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

load_dotenv()

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "user": os.getenv("DB_USER", "root"),
    "password": os.getenv("DB_PASSWORD", ""),
    "database": os.getenv("DB_NAME", "digital_twin"),
}

app = FastAPI(title="Digital Twin API")

# Lets the local chat page (assistant.html) call this API from the browser.
# Open to all origins because this is a local prototype; restrict it for real deployments.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

@app.get("/assistant")
def serve_assistant():
    file_path = os.path.join(os.path.dirname(__file__), "assistant.html")
    return FileResponse(file_path)


def query(sql, params=None):
    conn = mysql.connector.connect(**DB_CONFIG)
    cursor = conn.cursor(dictionary=True)
    cursor.execute(sql, params or ())
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return rows


@app.get("/latest")
def latest_generation():
    """Latest reading per inverter - feeds the Equipment Monitoring module."""
    return query("SELECT * FROM v_latest_generation ORDER BY source_key")


@app.get("/summary/{plant_id}")
def plant_summary(plant_id: str):
    """KPI cards: Plant Output, Efficiency, Active Alerts, Equipment Online."""
    gen_rows = query(
        "SELECT * FROM v_latest_generation WHERE plant_id = %s", (plant_id,)
    )
    if not gen_rows:
        raise HTTPException(status_code=404, detail="No data yet for this plant")

    weather_rows = query(
        "SELECT * FROM v_latest_weather WHERE plant_id = %s", (plant_id,)
    )

    total_ac_kw = sum(r["ac_power"] or 0 for r in gen_rows) / 1000
    online = sum(1 for r in gen_rows if (r["ac_power"] or 0) > 0)
    irradiation = weather_rows[0]["irradiation"] if weather_rows else None
    efficiency = None
    if irradiation and irradiation > 0:
        total_dc_kw = sum(r["dc_power"] or 0 for r in gen_rows) / 1000
        efficiency = round((total_ac_kw / total_dc_kw) * 100, 1) if total_dc_kw else None

    active_alerts = query(
        "SELECT COUNT(*) AS n FROM alerts WHERE plant_id = %s AND resolved = FALSE",
        (plant_id,),
    )[0]["n"]

    return {
        "plant_id": plant_id,
        "plant_output_kw": round(total_ac_kw, 1),
        "efficiency_pct": efficiency,
        "active_alerts": active_alerts,
        "equipment_online": f"{online}/{len(gen_rows)}",
        "as_of": max(r["ingested_at"] for r in gen_rows),
    }


@app.get("/alerts")
def active_alerts(plant_id: str | None = None):
    if plant_id:
        return query(
            "SELECT * FROM alerts WHERE resolved = FALSE AND plant_id = %s ORDER BY raised_at DESC",
            (plant_id,),
        )
    return query("SELECT * FROM alerts WHERE resolved = FALSE ORDER BY raised_at DESC")


@app.get("/trend/{plant_id}")
def trend(plant_id: str, minutes: int = 240):
    """Recent history for the Trend Analysis chart."""
    since = datetime.now() - timedelta(minutes=minutes)
    return query(
        """SELECT ingested_at, source_key, dc_power, ac_power
           FROM plant_generation
           WHERE plant_id = %s AND ingested_at >= %s
           ORDER BY ingested_at""",
        (plant_id, since),
    )


@app.get("/equipment")
def equipment(plant_id: str | None = None):
    """Per-inverter status (NORMAL / WARNING / CRITICAL / IDLE)."""
    if plant_id:
        return query("SELECT * FROM v_equipment_status WHERE plant_id = %s ORDER BY equipment_id", (plant_id,))
    return query("SELECT * FROM v_equipment_status ORDER BY plant_id, equipment_id")


@app.get("/kpi")
def kpi():
    """Plant-level KPI cards."""
    return query("SELECT * FROM v_plant_kpi")


class Question(BaseModel):
    question: str


def build_context():
    kpis = query("SELECT * FROM v_plant_kpi")
    flagged = query(
        """SELECT plant_id, equipment_id, status, reason, ac_power, efficiency_pct
           FROM v_equipment_status WHERE status IN ('WARNING','CRITICAL')
           ORDER BY (status = 'CRITICAL') DESC, plant_id, equipment_id LIMIT 15"""
    )
    return {"plant_kpis": kpis, "equipment_needing_attention": flagged}


def rule_based_answer(ctx, question=""):
    """Template answer built from live data. Picks a topic from keywords in the question."""
    q = question.lower()
    kpis, flagged = ctx["plant_kpis"], ctx["equipment_needing_attention"]
    if not kpis:
        return "No live data has arrived yet. Start the simulator first."

    if any(w in q for w in ("attention", "fault", "alert", "problem", "issue", "critical", "warning", "offline", "down")):
        total = sum(int(k["active_alerts"] or 0) for k in kpis)
        if not flagged:
            return "No inverters are flagged right now. Every reporting inverter looks healthy."
        lines = [f"{total} inverter(s) are flagged right now (showing up to {len(flagged)}):"]
        lines += [f"- Plant {e['plant_id']}, inverter {e['equipment_id']}: {e['status']} ({e['reason']})" for e in flagged]
        return "\n".join(lines)

    if "efficien" in q:
        return "\n".join(f"Plant {k['plant_id']} efficiency is {k['efficiency_pct']}%." for k in kpis if k["efficiency_pct"] is not None) \
            or "Efficiency is not available right now (no sunlight, so the plants are idle)."

    if any(w in q for w in ("output", "power", "generat", "kw", "production", "produc")):
        return "\n".join(f"Plant {k['plant_id']} is producing {float(k['plant_output_kw']):.0f} kW." for k in kpis)

    parts = [
        f"Plant {k['plant_id']}: {float(k['plant_output_kw']):.0f} kW, efficiency {k['efficiency_pct']}%, "
        f"{k['equipment_online']}/{k['equipment_total']} inverters online, {k['active_alerts']} flagged."
        for k in kpis
    ]
    return "\n".join(parts)


@app.post("/ask")
def ask(q: Question):
    """GenAI assistant: answers grounded ONLY in the live plant data."""
    ctx = build_context()
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        return {"answer": rule_based_answer(ctx, q.question), "mode": "rule-based (no API key set)"}
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=api_key)
        msg = client.messages.create(
            model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
            max_tokens=500,
            system=(
                "You are the assistant for a solar power plant digital twin. "
                "Answer using ONLY the JSON plant data provided. If the data does not "
                "contain the answer, say so. Be concise and plain-spoken."
            ),
            messages=[{"role": "user",
                       "content": "Plant data:\n" + json.dumps(ctx, default=str) + "\n\nQuestion: " + q.question}],
        )
        return {"answer": msg.content[0].text, "mode": "genai"}
    except Exception as e:
        return {"answer": rule_based_answer(ctx, q.question), "mode": "rule-based (GenAI error: " + type(e).__name__ + ")"}


@app.get("/health")
def health():
    return {"status": "ok"}
