-- Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
-- SPDX-License-Identifier: BSD-2-Clause
-- Example queries on the Dallas OpenStreetMap network loaded by
-- tools/import_osm_roads.py. Times are modeled free-flow seconds from posted
-- speed limits or documented class defaults: no traffic, signals or turns.
-- PostGIS measures in meters; results are reported in miles (1 mi = 1,609.344 m).
-- Vertex ids are derived, so every query resolves them from coordinates.
--   psql -X -h localhost -p 5441 -U postgres -d routing_dallas -v ON_ERROR_STOP=1 -f sql/dallas_examples.sql

-- 1. The same two corners, both directions (figure 03). The outbound trip uses
--    the one-way Houston Street Viaduct; the return has to cross elsewhere.
WITH a AS (SELECT routing.nearest_vertex(ST_SetSRID(ST_Point(-96.808345,32.774445),4326),15) AS v),
     b AS (SELECT routing.nearest_vertex(ST_SetSRID(ST_Point(-96.816033,32.762528),4326),15) AS v)
SELECT 'outbound' AS trip,s.status,round(s.total_seconds::numeric,1) AS seconds,
       round((s.total_meters/1609.344)::numeric,2) AS miles
FROM a,b,routing.route_summary(a.v,b.v) s
UNION ALL
SELECT 'return',s.status,round(s.total_seconds::numeric,1),round((s.total_meters/1609.344)::numeric,2)
FROM a,b,routing.route_summary(b.v,a.v) s;

-- 2. Road length reachable from Dallas City Hall in 2, 4, 6 and 8 modeled
--    minutes (figure 04), splitting each piece at the band edges by time:
--    miles first reached in each band, and the running total up to its end.
WITH o AS (
    SELECT routing.nearest_vertex(geom,150) AS v FROM osm.places WHERE name = 'Dallas City Hall'
), pieces AS (
    SELECT r.* FROM o CROSS JOIN LATERAL routing.reachable_edges(ARRAY[o.v],480) r
), bands(lo,hi) AS (VALUES (0,120),(120,240),(240,360),(360,480)),
in_band AS (
    SELECT lo,hi,sum(p.meters * greatest(0,
           least(1,(hi - p.seconds_from)/nullif(p.seconds_to - p.seconds_from,0)) -
           greatest(0,(lo - p.seconds_from)/nullif(p.seconds_to - p.seconds_from,0)))) AS m
    FROM pieces p CROSS JOIN bands
    WHERE p.seconds_to > p.seconds_from
    GROUP BY lo,hi
)
SELECT hi/60 AS up_to_minutes,
       round((m/1609.344)::numeric,1) AS miles_in_band,
       round((sum(m) OVER (ORDER BY lo)/1609.344)::numeric,1) AS miles_up_to
FROM in_band ORDER BY lo;

-- 3. Share of road length inside the city within 4 modeled minutes of the
--    nearest of the 59 numbered fire stations (figure 05; station points from
--    City of Dallas Open Data, loaded as ref.fire_stations). An edge that lies
--    wholly inside the limits, including one running along the limit line,
--    counts in full; only edges that cross the limit are clipped. Clipping
--    every reached piece instead would drop about half a mile of road that
--    lies exactly on the city limit.
WITH stations AS (
    SELECT array_agg(DISTINCT routing.nearest_vertex(geom,300)) AS v
    FROM ref.fire_stations WHERE station_num ~ '^[0-9]+$'
), city AS (
    SELECT geom FROM osm.boundaries WHERE wikidata = 'Q16557'
), in_city AS (
    SELECT e.id, e.length_m, e.geom, ST_CoveredBy(e.geom,c.geom) AS covered
    FROM routing.edges e, city c WHERE ST_Intersects(e.geom,c.geom)
), reached AS (
    SELECT sum(CASE WHEN x.covered THEN r.meters
                    ELSE ST_Length(ST_Intersection(r.geom,c.geom)::geography) END) AS m
    FROM stations s CROSS JOIN LATERAL routing.reachable_edges(s.v,240) r
    JOIN in_city x ON x.id = r.edge_id, city c
), total AS (
    SELECT sum(CASE WHEN x.covered THEN x.length_m
                    ELSE ST_Length(ST_Intersection(x.geom,c.geom)::geography) END) AS m
    FROM in_city x, city c
)
SELECT round((reached.m/1609.344)::numeric,1) AS miles_within_4_min,
       round((total.m/1609.344)::numeric,1) AS miles_in_city,
       round((100*reached.m/total.m)::numeric,1) AS percent
FROM reached,total;

-- 4. A closure is an input edit: mark segments closed ('N'), rebuild, rerun,
--    and roll back (figure 06 does this for I-35E's six Trinity River bridge
--    segments; 90961544001, the reversible express lanes, is already closed).
-- BEGIN;
-- UPDATE routing.roads SET one_way = 'N'
--  WHERE id IN (28030655001,28030726001,90961544001,558596543001,449914968001,558596548001);
-- SELECT routing.rebuild_network();
-- ... rerun routes or reach ...
-- ROLLBACK;
