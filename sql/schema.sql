-- Live Digital Twin for Power Projects
-- MySQL schema for the "Central Data Layer" in the architecture diagram.
-- Run this once: mysql -u root -p < schema.sql

CREATE DATABASE IF NOT EXISTS digital_twin
    CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

USE digital_twin;

-- Inverter-level power generation readings (one row per inverter per tick)
CREATE TABLE IF NOT EXISTS plant_generation (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY,
    plant_id        VARCHAR(20)  NOT NULL,
    source_key      VARCHAR(40)  NOT NULL,   -- inverter identifier
    source_date_time DATETIME    NOT NULL,   -- original timestamp from the Kaggle dataset
    ingested_at     DATETIME     NOT NULL,   -- wall-clock time it was "received" by the pipeline
    dc_power        FLOAT,
    ac_power        FLOAT,
    daily_yield     FLOAT,
    total_yield     FLOAT,
    INDEX idx_plant_time (plant_id, ingested_at),
    INDEX idx_source_key (source_key)
) ENGINE=InnoDB;

-- Plant-level weather sensor readings (one row per plant per tick)
CREATE TABLE IF NOT EXISTS plant_weather (
    id              BIGINT AUTO_INCREMENT PRIMARY KEY,
    plant_id        VARCHAR(20)  NOT NULL,
    source_key      VARCHAR(40),
    source_date_time DATETIME    NOT NULL,
    ingested_at     DATETIME     NOT NULL,
    ambient_temperature FLOAT,
    module_temperature  FLOAT,
    irradiation          FLOAT,
    INDEX idx_plant_time (plant_id, ingested_at)
) ENGINE=InnoDB;

-- Convenience view: latest reading per inverter (what the "Equipment Monitoring"
-- module and Power BI's live cards should query)
CREATE OR REPLACE VIEW v_latest_generation AS
SELECT g.*
FROM plant_generation g
INNER JOIN (
    SELECT source_key, MAX(ingested_at) AS max_ts
    FROM plant_generation
    GROUP BY source_key
) latest
ON g.source_key = latest.source_key AND g.ingested_at = latest.max_ts;

-- Convenience view: latest weather reading per plant
CREATE OR REPLACE VIEW v_latest_weather AS
SELECT w.*
FROM plant_weather w
INNER JOIN (
    SELECT plant_id, MAX(ingested_at) AS max_ts
    FROM plant_weather
    GROUP BY plant_id
) latest
ON w.plant_id = latest.plant_id AND w.ingested_at = latest.max_ts;

-- Simple alert table populated by the ingest script when a threshold is crossed
CREATE TABLE IF NOT EXISTS alerts (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    plant_id    VARCHAR(20) NOT NULL,
    source_key  VARCHAR(40),
    raised_at   DATETIME NOT NULL,
    severity    ENUM('INFO','WARNING','CRITICAL') NOT NULL,
    message     VARCHAR(255) NOT NULL,
    resolved    BOOLEAN DEFAULT FALSE
) ENGINE=InnoDB;
