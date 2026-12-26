-- Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
-- SPDX-License-Identifier: BSD-2-Clause
-- Synthetic fixture: road length reachable from A within 15 seconds, including
-- the partial edges cut where the budget runs out. At the fixture's 36 km/h
-- (22.4 mph, 10 m/s) every permitted branch reaches 492 feet (exactly 150 m):
-- all of edge 1 plus 185 feet (56.5 m) of the one-way edge 2, and all of
-- edge 5 plus the first 128 feet (39.1 m) of edge 4 driven from E. Reachable
-- road length, not an area polygon or a traffic estimate.
WITH origin AS (
    SELECT routing.nearest_vertex(ST_SetSRID(ST_Point(-97,33),4326),10) AS id
)
SELECT r.edge_id,r.travel_direction,
       round(r.start_fraction::numeric,4) AS start_fraction,
       round(r.end_fraction::numeric,4) AS end_fraction,
       round(r.seconds_from::numeric,3) AS seconds_from,
       round(r.seconds_to::numeric,3) AS seconds_to,
       round(r.meters::numeric,3) AS meters,
       ST_AsText(r.geom) AS geometry_in_travel_direction
FROM origin o CROSS JOIN LATERAL routing.reachable_edges(ARRAY[o.id],15) r
ORDER BY r.edge_id,r.travel_direction;
