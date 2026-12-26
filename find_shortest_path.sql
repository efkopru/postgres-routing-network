-- Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
-- SPDX-License-Identifier: BSD-2-Clause
-- Synthetic demo coordinates. Run create_routing_network.sql, then
-- sql/demo_roads.sql first. Bounded vertex snapping does not model access legs
-- from input points or snap to a position partway along an edge.
WITH endpoints AS (
    SELECT routing.nearest_vertex(ST_SetSRID(ST_Point(-97.000,33.000),4326),10) AS start_id,
           routing.nearest_vertex(ST_SetSRID(ST_Point(-96.998,33.000),4326),10) AS end_id
)
SELECT r.status,r.total_seconds,r.total_meters,r.edge_ids,
       ST_AsGeoJSON(r.geom) AS route_geojson
FROM endpoints e CROSS JOIN LATERAL routing.route_summary(e.start_id,e.end_id) r;

-- Ordered steps on the longer return route, which respects the one-way edge.
WITH endpoints AS (
    SELECT routing.nearest_vertex(ST_SetSRID(ST_Point(-96.998,33.000),4326),10) AS start_id,
           routing.nearest_vertex(ST_SetSRID(ST_Point(-97.000,33.000),4326),10) AS end_id
)
SELECT r.step,r.edge_id,r.from_vertex,r.to_vertex,r.seconds,
       r.cumulative_seconds,r.meters,ST_AsText(r.geom) AS geometry_in_travel_direction
FROM endpoints e CROSS JOIN LATERAL routing.route(e.start_id,e.end_id) r ORDER BY r.step;
