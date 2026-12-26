-- Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
-- SPDX-License-Identifier: BSD-2-Clause
-- Install in a dedicated database with PostGIS and pgRouting 3.8+ available.
-- Run with psql -v ON_ERROR_STOP=1 -f create_routing_network.sql.
-- Does not change public.tomtom. Import normalized roads separately, then call
-- routing.rebuild_network(), or load sql/demo_roads.sql.
-- API reference: https://docs.pgrouting.org/latest/en/pgr_extractVertices.html
BEGIN;
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgrouting;
CREATE SCHEMA IF NOT EXISTS routing;

-- Each row is an ALREADY NODED, 2D road segment. At-grade connections must have
-- identical endpoint coordinates. No snapping or intersection splitting occurs.
-- Interior crossings are not junctions. Equal XY endpoints are joined even if
-- they represent different bridge/tunnel levels. Normalize connectivity upstream
-- or use a model with authoritative vertex IDs for these cases.
-- FT follows digitization, TF opposes it, B permits both, N permits neither.
-- Turn restrictions, access classes, penalties and live traffic are not modeled.
CREATE TABLE IF NOT EXISTS routing.roads (
    id bigint PRIMARY KEY CHECK (id > 0),
    geom geometry(LineString,4326) NOT NULL,
    speed_kph double precision NOT NULL
        CHECK (speed_kph > 0 AND speed_kph < 'Infinity'::double precision),
    one_way text NOT NULL CHECK (one_way IN ('B','FT','TF','N')),
    CONSTRAINT roads_usable_geometry CHECK (
        NOT ST_IsEmpty(geom) AND ST_IsValid(geom) AND ST_NDims(geom) = 2
        AND ST_XMin(Box3D(geom)) >= -180 AND ST_XMax(Box3D(geom)) <= 180
        AND ST_YMin(Box3D(geom)) >= -90 AND ST_YMax(Box3D(geom)) <= 90
        AND ST_Length(geom::geography) > 0
        AND ST_Length(geom::geography) < 'Infinity'::double precision
        AND NOT ST_Equals(ST_StartPoint(geom),ST_EndPoint(geom))
    )
);
CREATE INDEX IF NOT EXISTS roads_geom_gix ON routing.roads USING gist(geom);
CREATE TABLE IF NOT EXISTS routing.vertices (
    id bigint PRIMARY KEY,
    geom geometry(Point,4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS vertices_geom_gix ON routing.vertices USING gist(geom);
CREATE INDEX IF NOT EXISTS vertices_geography_gix ON routing.vertices USING gist((geom::geography));
CREATE TABLE IF NOT EXISTS routing.edges (
    id bigint PRIMARY KEY,
    source bigint NOT NULL REFERENCES routing.vertices(id),
    target bigint NOT NULL REFERENCES routing.vertices(id),
    geom geometry(LineString,4326) NOT NULL,
    length_m double precision NOT NULL CHECK (length_m > 0),
    cost double precision NOT NULL CHECK (cost = -1 OR (cost > 0 AND cost < 'Infinity'::float8)),
    reverse_cost double precision NOT NULL
        CHECK (reverse_cost = -1 OR (reverse_cost > 0 AND reverse_cost < 'Infinity'::float8))
);
CREATE INDEX IF NOT EXISTS edges_source_idx ON routing.edges(source);
CREATE INDEX IF NOT EXISTS edges_target_idx ON routing.edges(target);
CREATE INDEX IF NOT EXISTS edges_geom_gix ON routing.edges USING gist(geom);
CREATE TABLE IF NOT EXISTS routing.network_state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    is_current boolean NOT NULL DEFAULT false,
    built_at timestamptz,
    road_count bigint
);
INSERT INTO routing.network_state(singleton) VALUES (true) ON CONFLICT DO NOTHING;

CREATE OR REPLACE FUNCTION routing.invalidate_network()
RETURNS trigger LANGUAGE plpgsql AS $function$
BEGIN
    UPDATE routing.network_state SET is_current = false WHERE singleton;
    RETURN NULL;
END;
$function$;
DROP TRIGGER IF EXISTS roads_changed ON routing.roads;
CREATE TRIGGER roads_changed AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE
    ON routing.roads FOR EACH STATEMENT EXECUTE FUNCTION routing.invalidate_network();

CREATE OR REPLACE FUNCTION routing.rebuild_network()
RETURNS bigint LANGUAGE plpgsql AS $function$
DECLARE edge_count bigint;
BEGIN
    LOCK TABLE routing.roads IN SHARE ROW EXCLUSIVE MODE;
    IF NOT EXISTS (SELECT 1 FROM routing.roads) THEN
        RAISE EXCEPTION 'routing.roads is empty; import normalized roads first';
    END IF;
    -- DELETE preserves the previous graph for readers with an older MVCC
    -- snapshot. TRUNCATE could expose empty derived tables to a reader whose
    -- snapshot still sees network_state.is_current=true. Rebuilds therefore
    -- produce more row versions and WAL; no source table is modified.
    DELETE FROM routing.edges;
    DELETE FROM routing.vertices;
    INSERT INTO routing.vertices(id,geom)
    SELECT id,geom FROM pgr_extractVertices('SELECT id,geom FROM routing.roads ORDER BY id');
    INSERT INTO routing.edges(id,source,target,geom,length_m,cost,reverse_cost)
    SELECT r.id,s.id,t.id,r.geom,m.length_m,
        CASE WHEN r.one_way IN ('B','FT') THEN m.length_m * 3.6 / r.speed_kph ELSE -1 END,
        CASE WHEN r.one_way IN ('B','TF') THEN m.length_m * 3.6 / r.speed_kph ELSE -1 END
    FROM routing.roads r
    JOIN routing.vertices s ON s.geom = ST_StartPoint(r.geom)
    JOIN routing.vertices t ON t.geom = ST_EndPoint(r.geom)
    CROSS JOIN LATERAL (SELECT ST_Length(r.geom::geography) AS length_m) m;
    GET DIAGNOSTICS edge_count = ROW_COUNT;
    IF edge_count <> (SELECT count(*) FROM routing.roads) THEN
        RAISE EXCEPTION 'Endpoint assignment failed; transaction rollback retains the previous graph';
    END IF;
    UPDATE routing.network_state
    SET is_current = true,built_at = clock_timestamp(),road_count = edge_count WHERE singleton;
    ANALYZE routing.vertices;
    ANALYZE routing.edges;
    RETURN edge_count;
END;
$function$;

CREATE OR REPLACE FUNCTION routing.require_current_network()
RETURNS void LANGUAGE plpgsql STABLE AS $function$
BEGIN
    IF NOT COALESCE((SELECT is_current FROM routing.network_state WHERE singleton),false) THEN
        RAISE EXCEPTION 'Routing network missing or stale; call routing.rebuild_network()';
    END IF;
END;
$function$;

-- Derived vertex IDs can change after input edits. Resolve them again after a
-- rebuild. Geography distance is measured in meters; no unbounded nearest match.
CREATE OR REPLACE FUNCTION routing.nearest_vertex(
    location geometry,max_distance_m double precision DEFAULT 1000
)
RETURNS bigint LANGUAGE plpgsql STABLE AS $function$
DECLARE vertex_id bigint;
BEGIN
    PERFORM routing.require_current_network();
    IF location IS NULL OR ST_SRID(location) <> 4326
       OR GeometryType(location) <> 'POINT' OR ST_IsEmpty(location)
       OR ST_NDims(location) <> 2
       OR NOT (ST_X(location) BETWEEN -180 AND 180 AND ST_Y(location) BETWEEN -90 AND 90)
       OR max_distance_m IS NULL OR max_distance_m <= 0
       OR NOT (max_distance_m < 'Infinity'::float8) THEN
        RAISE EXCEPTION 'Expected a valid 2D EPSG:4326 point and finite positive snap distance';
    END IF;
    SELECT v.id INTO vertex_id FROM routing.vertices v
    WHERE ST_DWithin(v.geom::geography,location::geography,max_distance_m)
    ORDER BY ST_Distance(v.geom::geography,location::geography),v.id LIMIT 1;
    IF vertex_id IS NULL THEN RAISE EXCEPTION 'No network vertex within % meters',max_distance_m; END IF;
    RETURN vertex_id;
END;
$function$;

-- One row per edge in travel order. Omit pgRouting's terminal edge=-1 row.
-- Reverse traversal reverses geometry. Unreachable/same-vertex trips have no edges.
CREATE OR REPLACE FUNCTION routing.route(start_vertex bigint,end_vertex bigint)
RETURNS TABLE (
    step integer,edge_id bigint,from_vertex bigint,to_vertex bigint,
    seconds double precision,cumulative_seconds double precision,
    meters double precision,geom geometry(LineString,4326)
)
LANGUAGE plpgsql STABLE AS $function$
BEGIN
    PERFORM routing.require_current_network();
    IF start_vertex IS NULL OR end_vertex IS NULL
       OR NOT EXISTS (SELECT 1 FROM routing.vertices WHERE id = start_vertex)
       OR NOT EXISTS (SELECT 1 FROM routing.vertices WHERE id = end_vertex) THEN
        RAISE EXCEPTION 'Start and end vertex must exist in the current routing network';
    END IF;
    IF start_vertex = end_vertex THEN RETURN; END IF;
    RETURN QUERY
    WITH path AS (
        SELECT d.path_seq,d.node,lead(d.node) OVER (ORDER BY d.path_seq) AS next_node,
               d.edge,d.cost,d.agg_cost
        FROM pgr_dijkstra(
            'SELECT id,source,target,cost,reverse_cost FROM routing.edges ORDER BY id',
            start_vertex,end_vertex,directed := true) d
    )
    SELECT p.path_seq,e.id,p.node,p.next_node,p.cost,p.agg_cost+p.cost,
           e.length_m,CASE WHEN p.node = e.source THEN e.geom ELSE ST_Reverse(e.geom) END
    FROM path p JOIN routing.edges e ON e.id = p.edge ORDER BY p.path_seq;
END;
$function$;

CREATE OR REPLACE FUNCTION routing.route_summary(start_vertex bigint,end_vertex bigint)
RETURNS TABLE (
    status text,total_seconds double precision,total_meters double precision,
    edge_ids bigint[],geom geometry(LineString,4326)
)
LANGUAGE sql STABLE AS $function$
    WITH steps AS MATERIALIZED (SELECT * FROM routing.route(start_vertex,end_vertex))
    SELECT CASE WHEN start_vertex = end_vertex THEN 'same_vertex'
                WHEN count(*) = 0 THEN 'unreachable' ELSE 'ok' END,
           CASE WHEN start_vertex = end_vertex THEN 0::float8 ELSE sum(seconds) END,
           CASE WHEN start_vertex = end_vertex THEN 0::float8 ELSE sum(meters) END,
           COALESCE(array_agg(edge_id ORDER BY step),ARRAY[]::bigint[]),
           ST_MakeLine(geom ORDER BY step)::geometry(LineString,4326)
    FROM steps;
$function$;

-- Reachable vertices in seconds. Does not interpolate partial edges and is not
-- an isochrone polygon or a traffic-adjusted result.
CREATE OR REPLACE FUNCTION routing.reachable_nodes(start_vertex bigint,budget_seconds double precision)
RETURNS TABLE (vertex_id bigint,travel_seconds double precision,geom geometry(Point,4326))
LANGUAGE plpgsql STABLE AS $function$
BEGIN
    PERFORM routing.require_current_network();
    IF start_vertex IS NULL OR NOT EXISTS (SELECT 1 FROM routing.vertices WHERE id = start_vertex) THEN
        RAISE EXCEPTION 'Start vertex must exist in the current routing network';
    END IF;
    IF budget_seconds IS NULL OR budget_seconds < 0 OR NOT (budget_seconds < 'Infinity'::float8) THEN
        RAISE EXCEPTION 'Budget must be finite, nonnegative seconds';
    END IF;
    -- Include the origin even if every adjacent edge is prohibited.
    RETURN QUERY
    WITH reached AS (
        SELECT d.node,d.agg_cost FROM pgr_drivingDistance(
            'SELECT id,source,target,cost,reverse_cost FROM routing.edges ORDER BY id',
            start_vertex,budget_seconds,directed := true) d
        UNION SELECT start_vertex,0::float8
    )
    SELECT r.node,r.agg_cost,v.geom FROM reached r
    JOIN routing.vertices v ON v.id = r.node ORDER BY r.agg_cost,r.node;
END;
$function$;

-- Drive-time reach along the network, including partial edges, from one or
-- more start vertices (the nearest start wins). Every returned row is a
-- directed piece of one edge whose geometry runs in travel direction:
-- seconds_from applies at its first point and seconds_to (<= budget) at its
-- last; time grows linearly with geodesic distance along the piece. When both
-- ends of a two-way edge are reached, the edge is divided where arrivals from
-- either end take equally long, so each point belongs to its fastest piece.
-- One-way and closed edges are traversed only in permitted directions.
-- Fractions refer to the stored geometry (source to target). The result is
-- reachable road length, not an area polygon, and uses modeled base costs.
CREATE OR REPLACE FUNCTION routing.reachable_edges(start_vertices bigint[],budget_seconds double precision)
RETURNS TABLE (
    edge_id bigint,travel_direction text,nearest_start bigint,
    start_fraction double precision,end_fraction double precision,
    seconds_from double precision,seconds_to double precision,
    meters double precision,geom geometry(LineString,4326)
)
LANGUAGE plpgsql STABLE AS $function$
BEGIN
    PERFORM routing.require_current_network();
    IF start_vertices IS NULL OR cardinality(start_vertices) = 0
       OR array_position(start_vertices,NULL) IS NOT NULL
       OR EXISTS (SELECT 1 FROM unnest(start_vertices) s(id)
                  WHERE NOT EXISTS (SELECT 1 FROM routing.vertices v WHERE v.id = s.id)) THEN
        RAISE EXCEPTION 'Start vertices must be a nonempty array of vertices in the current routing network';
    END IF;
    IF budget_seconds IS NULL OR budget_seconds < 0 OR NOT (budget_seconds < 'Infinity'::float8) THEN
        RAISE EXCEPTION 'Budget must be finite, nonnegative seconds';
    END IF;
    RETURN QUERY
    WITH starts AS (
        SELECT DISTINCT s.id FROM unnest(start_vertices) s(id)
    ),
    reached AS (
        -- Earliest arrival per vertex; ties go to the lowest start ID.
        SELECT DISTINCT ON (r.node) r.node,r.start_vid,r.agg_cost
        FROM (
            SELECT d.node,d.start_vid,d.agg_cost FROM pgr_drivingDistance(
                'SELECT id,source,target,cost,reverse_cost FROM routing.edges ORDER BY id',
                (SELECT array_agg(id ORDER BY id) FROM starts),budget_seconds,directed := true) d
            UNION ALL SELECT id,id,0::float8 FROM starts
        ) r
        ORDER BY r.node,r.agg_cost,r.start_vid
    ),
    candidate AS (
        SELECT e.id,e.geom,e.length_m,e.cost,e.reverse_cost,
               rs.agg_cost AS a_source,rs.start_vid AS source_start,
               rt.agg_cost AS a_target,rt.start_vid AS target_start
        FROM routing.edges e
        LEFT JOIN reached rs ON rs.node = e.source
        LEFT JOIN reached rt ON rt.node = e.target
        WHERE (rs.node IS NOT NULL AND e.cost > 0) OR (rt.node IS NOT NULL AND e.reverse_cost > 0)
    ),
    split AS (
        -- Fraction where forward and reverse arrivals meet (both directions usable).
        SELECT c.*,CASE
            WHEN c.a_source IS NOT NULL AND c.cost > 0 AND c.a_target IS NOT NULL AND c.reverse_cost > 0
            THEN least(1::float8,greatest(0::float8,
                 (c.a_target + c.reverse_cost - c.a_source) / (c.cost + c.reverse_cost)))
        END AS meet
        FROM candidate c
    ),
    pieces AS (
        SELECT s.id,'forward'::text AS direction,s.source_start AS nearest,
               0::float8 AS f0,
               least(1::float8,(budget_seconds - s.a_source) / s.cost,coalesce(s.meet,1::float8)) AS f1,
               s.a_source AS t0,s.cost AS piece_cost,s.geom AS edge_geom,s.length_m AS edge_m
        FROM split s WHERE s.a_source IS NOT NULL AND s.cost > 0
        UNION ALL
        SELECT s.id,'reverse',s.target_start,
               greatest(0::float8,1 - (budget_seconds - s.a_target) / s.reverse_cost,coalesce(s.meet,0::float8)),
               1::float8,
               s.a_target,s.reverse_cost,s.geom,s.length_m
        FROM split s WHERE s.a_target IS NOT NULL AND s.reverse_cost > 0
    )
    -- A budget that runs out a hair past a vertex leaves a piece so short that
    -- the substring collapses to a point; such sub-millimeter pieces are omitted.
    SELECT p.id,p.direction,p.nearest,p.f0,p.f1,p.t0,
           CASE WHEN p.direction = 'forward' THEN p.t0 + p.f1 * p.piece_cost
                ELSE p.t0 + (1 - p.f0) * p.piece_cost END,
           p.edge_m * (p.f1 - p.f0),
           g.piece::geometry(LineString,4326)
    FROM pieces p
    CROSS JOIN LATERAL (
        SELECT CASE WHEN p.direction = 'forward'
                    THEN ST_LineSubstring(p.edge_geom::geography,p.f0,p.f1)::geometry
                    ELSE ST_Reverse(ST_LineSubstring(p.edge_geom::geography,p.f0,p.f1)::geometry)
               END AS piece
    ) g
    WHERE p.f1 > p.f0 AND p.edge_m * (p.f1 - p.f0) >= 0.001
      AND GeometryType(g.piece) = 'LINESTRING'
    ORDER BY p.id,p.direction;
END;
$function$;
COMMIT;
