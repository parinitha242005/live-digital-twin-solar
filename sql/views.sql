USE digital_twin;

CREATE OR REPLACE VIEW v_equipment_status AS
SELECT
    g.plant_id,
    g.source_key AS equipment_id,
    g.ingested_at,
    g.dc_power,
    g.ac_power,
    g.daily_yield,
    g.total_yield,
    CASE WHEN g.plant_id = '1' THEN g.dc_power / 10 ELSE g.dc_power END AS dc_adjusted,
    CASE
        WHEN g.dc_power <= 0 THEN NULL
        ELSE ROUND(g.ac_power / (CASE WHEN g.plant_id = '1' THEN g.dc_power / 10 ELSE g.dc_power END) * 100, 1)
    END AS efficiency_pct,
    CASE
        WHEN g.dc_power <= 0 THEN 'IDLE'
        WHEN g.ac_power <= 0 THEN 'CRITICAL'
        WHEN g.ac_power / (CASE WHEN g.plant_id = '1' THEN g.dc_power / 10 ELSE g.dc_power END) < 0.90 THEN 'CRITICAL'
        WHEN g.ac_power / (CASE WHEN g.plant_id = '1' THEN g.dc_power / 10 ELSE g.dc_power END) < 0.95 THEN 'WARNING'
        ELSE 'NORMAL'
    END AS status,
    CASE
        WHEN g.dc_power <= 0 THEN 'Zero or negative DC input (idle or shaded)'
        WHEN g.ac_power <= 0 THEN 'Zero AC output while DC input is present (flagged for investigation)'
        WHEN g.ac_power / (CASE WHEN g.plant_id = '1' THEN g.dc_power / 10 ELSE g.dc_power END) < 0.90 THEN 'AC-to-DC efficiency below 90%'
        WHEN g.ac_power / (CASE WHEN g.plant_id = '1' THEN g.dc_power / 10 ELSE g.dc_power END) < 0.95 THEN 'AC-to-DC efficiency between 90% and 95%'
        ELSE 'Operating within normal efficiency range'
    END AS reason
FROM v_latest_generation g;
