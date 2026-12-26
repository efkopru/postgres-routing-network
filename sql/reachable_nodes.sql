-- Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
-- SPDX-License-Identifier: BSD-2-Clause
-- Reachable synthetic vertices within 20 seconds. A graph result, not a polygon,
-- road-coverage surface or current-traffic service area.
WITH origin AS (
    SELECT routing.nearest_vertex(ST_SetSRID(ST_Point(-97,33),4326),10) AS id
)
SELECT r.vertex_id,r.travel_seconds,ST_AsGeoJSON(r.geom) AS vertex_geojson
FROM origin o CROSS JOIN LATERAL routing.reachable_nodes(o.id,20) r
ORDER BY r.travel_seconds,r.vertex_id;
