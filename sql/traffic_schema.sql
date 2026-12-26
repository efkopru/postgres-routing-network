-- Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
-- SPDX-License-Identifier: BSD-2-Clause
-- Latest observations, separate from base routing costs. A point request can
-- return a nearby vendor segment. road_id identifies the sampled source road;
-- it is NOT a verified segment map match. No routing function uses these tables.
BEGIN;
CREATE TABLE IF NOT EXISTS routing.traffic_flow (
    road_id bigint PRIMARY KEY REFERENCES routing.roads(id) ON DELETE CASCADE,
    sampled_at timestamptz NOT NULL,
    current_speed_kph double precision NOT NULL CHECK (current_speed_kph >= 0 AND current_speed_kph < 'Infinity'::float8),
    free_flow_speed_kph double precision NOT NULL CHECK (free_flow_speed_kph >= 0 AND free_flow_speed_kph < 'Infinity'::float8),
    current_travel_time_s double precision NOT NULL CHECK (current_travel_time_s >= 0 AND current_travel_time_s < 'Infinity'::float8),
    free_flow_travel_time_s double precision NOT NULL CHECK (free_flow_travel_time_s >= 0 AND free_flow_travel_time_s < 'Infinity'::float8),
    confidence double precision NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    road_closure boolean NOT NULL,
    frc text NOT NULL,
    raw_json jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS routing.traffic_incidents (
    incident_id text PRIMARY KEY,
    observed_at timestamptz NOT NULL,
    start_time timestamptz,
    end_time timestamptz,
    icon_category integer NOT NULL,
    magnitude_of_delay integer NOT NULL,
    delay_seconds double precision
        CHECK (delay_seconds >= 0 AND delay_seconds < 'Infinity'::float8),
    geom geometry(Geometry,4326),
    raw_json jsonb NOT NULL,
    CHECK (end_time IS NULL OR start_time IS NULL OR end_time >= start_time)
);
ALTER TABLE routing.traffic_incidents ADD COLUMN IF NOT EXISTS delay_seconds double precision
    CHECK (delay_seconds >= 0 AND delay_seconds < 'Infinity'::float8);
CREATE INDEX IF NOT EXISTS traffic_incidents_geom_gix ON routing.traffic_incidents USING gist(geom);
-- Fifteen minutes is a demo freshness policy, not a vendor guarantee. Failure
-- leaves the latest stored observation intact; these views screen by timestamp.
CREATE OR REPLACE VIEW routing.current_traffic_flow AS
SELECT * FROM routing.traffic_flow
WHERE sampled_at > CURRENT_TIMESTAMP - interval '15 minutes' AND sampled_at <= CURRENT_TIMESTAMP;
CREATE OR REPLACE VIEW routing.current_traffic_incidents AS
SELECT * FROM routing.traffic_incidents
WHERE observed_at > CURRENT_TIMESTAMP - interval '15 minutes' AND observed_at <= CURRENT_TIMESTAMP
  AND (end_time IS NULL OR end_time > CURRENT_TIMESTAMP);
COMMIT;
