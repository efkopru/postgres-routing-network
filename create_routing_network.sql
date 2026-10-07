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
COMMIT;
