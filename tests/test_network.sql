-- Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
-- SPDX-License-Identifier: BSD-2-Clause
-- Execute only in a dedicated synthetic test database after installing
-- create_routing_network.sql and sql/traffic_schema.sql.
-- psql -v ON_ERROR_STOP=1 -f tests/test_network.sql
-- All fixture and test changes roll back; no source-data reset is performed.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL plpgsql.check_asserts = on;
\ir ../sql/demo_roads.sql

CREATE FUNCTION pg_temp.expect_error(command text,expected_state text DEFAULT NULL)
RETURNS void LANGUAGE plpgsql AS $function$
DECLARE rejected boolean := false;
BEGIN
    BEGIN
        EXECUTE command;
    EXCEPTION WHEN OTHERS THEN
        IF expected_state IS NOT NULL AND SQLSTATE <> expected_state THEN RAISE; END IF;
        rejected := true;
    END;
    ASSERT rejected,format('Expected rejection: %s',command);
END;
$function$;

DO $test$
DECLARE
    a bigint := routing.nearest_vertex(ST_GeomFromText('POINT(-97 33)',4326),1);
    b bigint := routing.nearest_vertex(ST_GeomFromText('POINT(-96.999 33)',4326),1);
    c bigint := routing.nearest_vertex(ST_GeomFromText('POINT(-96.998 33)',4326),1);
    e bigint := routing.nearest_vertex(ST_GeomFromText('POINT(-97 33.001)',4326),1);
    f bigint := routing.nearest_vertex(ST_GeomFromText('POINT(-96.999 32.999)',4326),1);
    g bigint := routing.nearest_vertex(ST_GeomFromText('POINT(-97.010 33.010)',4326),1);
    result record;
BEGIN
    ASSERT (SELECT count(*) = 8 FROM routing.roads),'Expected eight synthetic roads';
    ASSERT (SELECT count(*) = 8 FROM routing.vertices),'Exact endpoint extraction';
    ASSERT (SELECT count(*) = 8 FROM routing.edges),'Every input edge retained';
    ASSERT (SELECT bool_and(abs(cost-length_m/10) < 1e-9) FROM routing.edges WHERE cost > 0),
        '36 km/h equals 10 m/s; costs must be seconds';
    ASSERT (SELECT cost > 0 AND reverse_cost = -1 FROM routing.edges WHERE id=2),'FT semantics';
    ASSERT (SELECT cost = -1 AND reverse_cost > 0 FROM routing.edges WHERE id=7),'TF semantics';
    ASSERT (SELECT cost = -1 AND reverse_cost = -1 FROM routing.edges WHERE id=6),'Closure semantics';

    SELECT * INTO result FROM routing.route_summary(a,c);
    ASSERT result.status='ok' AND result.edge_ids=ARRAY[1,2]::bigint[],'Forward route order';
    ASSERT abs(result.total_seconds-result.total_meters/10) < 1e-9,'Route time units';
    ASSERT ST_Equals(ST_StartPoint(result.geom),(SELECT geom FROM routing.vertices WHERE id=a)),
        'Route starts at requested vertex';
    ASSERT ST_Equals(ST_EndPoint(result.geom),(SELECT geom FROM routing.vertices WHERE id=c)),
        'Route ends at requested vertex';
    ASSERT abs(ST_Length(result.geom::geography)-result.total_meters) < 1e-6,'Route geometry length';
    ASSERT (SELECT max(cumulative_seconds)=result.total_seconds FROM routing.route(a,c)),
        'Cumulative time reaches summary total';

    SELECT * INTO result FROM routing.route_summary(c,a);
    ASSERT result.edge_ids=ARRAY[3,4,5]::bigint[],'FT forces longer directed return';
    ASSERT (SELECT bool_and(ST_Equals(ST_EndPoint(previous_geom),ST_StartPoint(geom)))
        FROM (SELECT geom,lag(geom) OVER (ORDER BY step) previous_geom FROM routing.route(c,a)) s
        WHERE previous_geom IS NOT NULL),'Consecutive route geometries are connected';
    SELECT * INTO result FROM routing.route_summary(b,a);
    ASSERT result.edge_ids=ARRAY[1]::bigint[],'Reverse traversal of a bidirectional edge';
    ASSERT ST_OrderingEquals(result.geom,(SELECT ST_Reverse(geom) FROM routing.roads WHERE id=1)),
        'Reverse travel reverses geometry';
    ASSERT (SELECT edge_ids=ARRAY[7]::bigint[] FROM routing.route_summary(c,f)),'TF allowed direction';
    ASSERT (SELECT status='unreachable' FROM routing.route_summary(f,c)),'TF prohibited direction';
    ASSERT (SELECT edge_ids=ARRAY[2,7]::bigint[] FROM routing.route_summary(b,f)),
        'Closed edge 6 must not become a shortcut';
    SELECT * INTO result FROM routing.route_summary(a,g);
    ASSERT result.status='unreachable' AND result.geom IS NULL AND result.total_seconds IS NULL
        AND result.edge_ids=ARRAY[]::bigint[],'Disconnected result is explicit';
    SELECT * INTO result FROM routing.route_summary(a,a);
    ASSERT result.status='same_vertex' AND result.total_seconds=0 AND result.total_meters=0
        AND result.geom IS NULL,'Same vertex is a zero-length trip';

    ASSERT (SELECT count(*)=4 AND bool_and(vertex_id=ANY(ARRAY[a,b,c,e]))
        FROM routing.reachable_nodes(a,20)),'20-second reachable vertex set';
    ASSERT (SELECT count(*)=1 AND min(vertex_id)=a AND min(travel_seconds)=0
        FROM routing.reachable_nodes(a,0)),'Zero budget includes only the origin';
    ASSERT (SELECT count(*)=1 AND min(vertex_id)=f FROM routing.reachable_nodes(f,1000)),
        'Directionally isolated origin is still returned';
END;
$test$;
SELECT 'PASS: directed paths, units, geometry, closures and reachable nodes' AS result;

-- Partial-edge reach. At 36 km/h (10 m/s) a 15-second budget covers exactly
-- 150 m along every permitted branch: A->B plus 56.5 m of one-way edge 2, and
-- A->E plus the first 39.1 m of edge 4 travelled from E. Edge 2 cannot be
-- entered from C, closed edge 6 never appears, and edge 7 only runs C->F.
DO $test$
DECLARE
    a bigint := routing.nearest_vertex(ST_GeomFromText('POINT(-97 33)',4326),1);
    c bigint := routing.nearest_vertex(ST_GeomFromText('POINT(-96.998 33)',4326),1);
    e bigint := routing.nearest_vertex(ST_GeomFromText('POINT(-97 33.001)',4326),1);
    f bigint := routing.nearest_vertex(ST_GeomFromText('POINT(-96.999 32.999)',4326),1);
BEGIN
    ASSERT (SELECT abs(sum(meters)-150*2) < 1e-6 FROM routing.reachable_edges(ARRAY[a],15)),
        '15 seconds at 10 m/s reaches 150 m along each of two branches';
    ASSERT (SELECT array_agg(edge_id ORDER BY edge_id)=ARRAY[1,2,4,5]::bigint[]
        FROM routing.reachable_edges(ARRAY[a],15)),'Reached edges';
    ASSERT (SELECT travel_direction='forward' AND start_fraction=0 AND end_fraction=1
        AND abs(seconds_to-seconds_from-meters/10) < 1e-9
        FROM routing.reachable_edges(ARRAY[a],15) WHERE edge_id=1),'Complete edge piece';
    ASSERT (SELECT travel_direction='forward' AND end_fraction < 1 AND abs(seconds_to-15) < 1e-9
        AND abs(ST_Length(geom::geography)-meters) < 1e-6
        AND ST_Equals(ST_StartPoint(geom),(SELECT geom FROM routing.vertices WHERE id=
            (SELECT source FROM routing.edges WHERE id=2)))
        FROM routing.reachable_edges(ARRAY[a],15) WHERE edge_id=2),'One-way edge cut at the budget';
    ASSERT (SELECT travel_direction='reverse' AND end_fraction=1 AND abs(seconds_to-15) < 1e-9
        AND ST_Equals(ST_StartPoint(geom),(SELECT geom FROM routing.vertices WHERE id=e))
        FROM routing.reachable_edges(ARRAY[a],15) WHERE edge_id=4),
        'Reverse piece starts at the reached end and runs in travel direction';
    ASSERT (SELECT bool_and(seconds_from <= seconds_to AND seconds_to <= 15 + 1e-9)
        FROM routing.reachable_edges(ARRAY[a],15)),'Times grow along pieces and respect the budget';
    -- Two starts: each reaches 50 m along each permitted direction; C cannot
    -- travel the one-way edge 2 backwards but can travel edge 7 towards F.
    ASSERT (SELECT abs(sum(meters)-50*4) < 1e-6 AND count(*)=4
        FROM routing.reachable_edges(ARRAY[a,c],5)),'Multi-start reach';
    ASSERT (SELECT array_agg(edge_id ORDER BY edge_id)=ARRAY[1,3,5,7]::bigint[]
        AND bool_and(nearest_start=CASE WHEN edge_id IN (1,5) THEN a ELSE c END)
        FROM routing.reachable_edges(ARRAY[a,c,c],5)),'Nearest start labels; duplicates ignored';
    ASSERT (SELECT count(*)=0 FROM routing.reachable_edges(ARRAY[a],0)),'Zero budget has no length';
    -- A budget that ends a hair past B leaves a sub-millimeter piece on edge 2;
    -- it is omitted instead of failing as a point geometry.
    ASSERT (SELECT array_agg(edge_id ORDER BY edge_id)=ARRAY[1,5]::bigint[]
        FROM routing.reachable_edges(ARRAY[a],(SELECT cost FROM routing.edges WHERE id=1)+1e-10)),
        'Degenerate pieces are omitted';
    ASSERT (SELECT count(*)=0 FROM routing.reachable_edges(ARRAY[f],1000)),
        'No piece leaves F: edge 7 is TF and edge 6 is closed';
    -- Both ends reached: edge 1 is split where arrivals from A and B meet.
    ASSERT (SELECT abs(sum(meters)-(SELECT length_m FROM routing.edges WHERE id=1)) < 1e-6
        AND count(*)=2 AND abs(max(seconds_to)-min(seconds_to)) < 1e-9
        FROM routing.reachable_edges(ARRAY[a,(SELECT target FROM routing.edges WHERE id=1)],100)
        WHERE edge_id=1),'Edge reached from both ends is covered once, split at equal arrival time';
END;
$test$;
SELECT 'PASS: partial-edge reach, one-way pieces, multiple starts' AS result;

CREATE TEMP TABLE edges_before AS SELECT * FROM routing.edges;
CREATE TEMP TABLE vertices_before AS SELECT * FROM routing.vertices;
SELECT routing.rebuild_network();
DO $test$
BEGIN
    ASSERT NOT EXISTS ((SELECT * FROM routing.edges EXCEPT SELECT * FROM edges_before)
        UNION ALL (SELECT * FROM edges_before EXCEPT SELECT * FROM routing.edges)),
        'Rebuild preserves exact edge values';
    ASSERT NOT EXISTS ((SELECT * FROM routing.vertices EXCEPT SELECT * FROM vertices_before)
        UNION ALL (SELECT * FROM vertices_before EXCEPT SELECT * FROM routing.vertices)),
        'Rebuild preserves vertex IDs for unchanged input';
END;
$test$;
\ir ../sql/demo_roads.sql
SELECT 'PASS: deterministic rebuild and fixture rerun' AS result;

-- Invalid source inputs are rejected at ingestion instead of receiving invented costs.
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('LINESTRING(-97 33,-96.99 33)',4326),0,'B')$sql$,'23514');
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('LINESTRING(-97 33,-96.99 33)',4326),-1,'B')$sql$,'23514');
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('LINESTRING(-97 33,-96.99 33)',4326),'NaN','B')$sql$,'23514');
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('LINESTRING(-97 33,-96.99 33)',4326),'Infinity','B')$sql$,'23514');
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('LINESTRING(-97 33,-96.99 33)',4326),36,'unknown')$sql$,'23514');
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('LINESTRING EMPTY',4326),36,'B')$sql$,'23514');
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('LINESTRING(-97 33,-97 33)',4326),36,'B')$sql$,'23514');
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('LINESTRING(-97 33,-96.99 33)',3857),36,'B')$sql$);
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('MULTILINESTRING((-97 33,-96.99 33))',4326),36,'B')$sql$);
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('LINESTRING Z(-97 33 1,-96.99 33 2)',4326),36,'B')$sql$);
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (1,ST_GeomFromText('LINESTRING(-97 33,-96.99 33)',4326),36,'B')$sql$,'23505');
SELECT pg_temp.expect_error($sql$INSERT INTO routing.roads VALUES
    (90,ST_GeomFromText('LINESTRING(181 33,182 33)',4326),36,'B')$sql$,'23514');
SELECT pg_temp.expect_error('SELECT * FROM routing.route(999999,999998)');
SELECT pg_temp.expect_error('SELECT * FROM routing.route_summary(NULL,NULL)');
SELECT pg_temp.expect_error('SELECT * FROM routing.reachable_nodes(999999,20)');
SELECT pg_temp.expect_error('SELECT * FROM routing.reachable_nodes((SELECT min(id) FROM routing.vertices),-1)');
SELECT pg_temp.expect_error($sql$SELECT * FROM routing.reachable_nodes((SELECT min(id) FROM routing.vertices),'NaN')$sql$);
SELECT pg_temp.expect_error('SELECT * FROM routing.reachable_edges(NULL,20)');
SELECT pg_temp.expect_error('SELECT * FROM routing.reachable_edges(ARRAY[]::bigint[],20)');
SELECT pg_temp.expect_error('SELECT * FROM routing.reachable_edges(ARRAY[NULL]::bigint[],20)');
SELECT pg_temp.expect_error('SELECT * FROM routing.reachable_edges(ARRAY[999999]::bigint[],20)');
SELECT pg_temp.expect_error('SELECT * FROM routing.reachable_edges(ARRAY[(SELECT min(id) FROM routing.vertices)],-1)');
SELECT pg_temp.expect_error($sql$SELECT * FROM routing.reachable_edges(ARRAY[(SELECT min(id) FROM routing.vertices)],'NaN')$sql$);
SELECT pg_temp.expect_error($sql$SELECT * FROM routing.reachable_edges(ARRAY[(SELECT min(id) FROM routing.vertices)],'Infinity')$sql$);
SELECT pg_temp.expect_error($sql$SELECT routing.nearest_vertex(ST_GeomFromText('POINT(0 0)',4326),10)$sql$);
SELECT pg_temp.expect_error($sql$SELECT routing.nearest_vertex(ST_GeomFromText('POINT(-97 33)',3857),10)$sql$);
SELECT pg_temp.expect_error($sql$SELECT routing.nearest_vertex(ST_GeomFromText('POINT(-97 33)',4326),'Infinity')$sql$);
SELECT 'PASS: invalid inputs and unbounded/off-network snapping rejected' AS result;

UPDATE routing.roads SET speed_kph=18 WHERE id=1;
SELECT pg_temp.expect_error('SELECT * FROM routing.route(1,2)');
SELECT routing.rebuild_network();
DO $test$
BEGIN
    ASSERT (SELECT abs(e.cost-b.cost*2) < 1e-9 FROM routing.edges e JOIN edges_before b USING(id) WHERE id=1),
        'Halving speed doubles cost after rebuild';
END;
$test$;
UPDATE routing.roads SET speed_kph=36 WHERE id=1;
SELECT routing.rebuild_network();
SELECT 'PASS: edited input invalidates graph; rebuild updates speed costs' AS result;

-- Traffic observations must not silently become graph costs. Rows are synthetic.
INSERT INTO routing.traffic_flow VALUES
    (1,CURRENT_TIMESTAMP-interval '1 minute',0,36,0,10,1,true,'FRC0','{}'),
    (2,CURRENT_TIMESTAMP-interval '1 hour',20,36,18,10,0.9,false,'FRC1','{}');
INSERT INTO routing.traffic_incidents
    (incident_id,observed_at,start_time,end_time,icon_category,magnitude_of_delay,geom,raw_json) VALUES
    ('synthetic-current',CURRENT_TIMESTAMP-interval '1 minute',NULL,NULL,6,3,NULL,'{}'),
    ('synthetic-expired',CURRENT_TIMESTAMP-interval '1 minute',NULL,CURRENT_TIMESTAMP-interval '1 second',6,3,NULL,'{}'),
    ('synthetic-stale',CURRENT_TIMESTAMP-interval '1 hour',NULL,NULL,6,3,NULL,'{}');
DO $test$
BEGIN
    ASSERT (SELECT count(*)=1 AND min(road_id)=1 FROM routing.current_traffic_flow),'Flow freshness';
    ASSERT (SELECT count(*)=1 AND min(incident_id)='synthetic-current' FROM routing.current_traffic_incidents),
        'Incident freshness and known expiry';
    ASSERT (SELECT cost>0 AND reverse_cost>0 FROM routing.edges WHERE id=1),
        'Unverified closure observation does not change graph';
    ASSERT (SELECT is_current FROM routing.network_state WHERE singleton),
        'Observation ingestion is independent of base network';
END;
$test$;
SELECT 'PASS: observation freshness and separation from routing costs' AS result;
DELETE FROM routing.roads;
SELECT pg_temp.expect_error('SELECT routing.rebuild_network()');
DO $test$
BEGIN
    ASSERT (SELECT count(*)=8 FROM routing.edges),'Empty-input rebuild must preserve prior derived graph';
    ASSERT NOT (SELECT is_current FROM routing.network_state WHERE singleton),
        'Preserved graph remains unavailable while input is empty';
END;
$test$;
SELECT 'PASS: empty input rejected without replacing derived graph' AS result;
ROLLBACK;
SELECT 'All synthetic routing assertions passed; test changes rolled back.' AS result;
