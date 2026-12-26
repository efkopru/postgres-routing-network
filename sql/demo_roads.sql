-- Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
-- SPDX-License-Identifier: BSD-2-Clause
-- Wholly synthetic coordinates and attributes. Use a dedicated demo database.
-- Run with psql -v ON_ERROR_STOP=1 --single-transaction -f sql/demo_roads.sql.
-- Reruns accept exactly this fixture; any other existing input is rejected.
DO $fixture$
BEGIN
    IF EXISTS (SELECT 1 FROM routing.roads) AND (
        (SELECT count(*) FROM routing.roads) <> 8 OR EXISTS (
            SELECT 1 FROM routing.roads r FULL JOIN (VALUES
              (1::bigint,'LINESTRING(-97 33,-96.999 33)',36::float8,'B'),
              (2,'LINESTRING(-96.999 33,-96.998 33)',36,'FT'),
              (3,'LINESTRING(-96.998 33,-96.998 33.001)',36,'B'),
              (4,'LINESTRING(-96.998 33.001,-97 33.001)',36,'B'),
              (5,'LINESTRING(-97 33.001,-97 33)',36,'B'),
              (6,'LINESTRING(-96.999 33,-96.999 32.999)',36,'N'),
              (7,'LINESTRING(-96.999 32.999,-96.998 33)',36,'TF'),
              (8,'LINESTRING(-97.010 33.010,-97.009 33.010)',36,'B')
            ) f(id,wkt,speed_kph,one_way) ON r.id=f.id
            WHERE r.id IS NULL OR f.id IS NULL
               OR NOT ST_OrderingEquals(r.geom,ST_GeomFromText(f.wkt,4326))
               OR r.speed_kph <> f.speed_kph OR r.one_way <> f.one_way
        )
    ) THEN
        RAISE EXCEPTION 'Demo requires empty routing.roads or the unchanged eight-row fixture';
    END IF;
END;
$fixture$;
INSERT INTO routing.roads(id,geom,speed_kph,one_way)
SELECT id,ST_GeomFromText(wkt,4326),speed_kph,one_way FROM (VALUES
    (1::bigint,'LINESTRING(-97 33,-96.999 33)',36::float8,'B'),
    (2,'LINESTRING(-96.999 33,-96.998 33)',36,'FT'),
    (3,'LINESTRING(-96.998 33,-96.998 33.001)',36,'B'),
    (4,'LINESTRING(-96.998 33.001,-97 33.001)',36,'B'),
    (5,'LINESTRING(-97 33.001,-97 33)',36,'B'),
    (6,'LINESTRING(-96.999 33,-96.999 32.999)',36,'N'),
    (7,'LINESTRING(-96.999 32.999,-96.998 33)',36,'TF'),
    (8,'LINESTRING(-97.010 33.010,-97.009 33.010)',36,'B')
) f(id,wkt,speed_kph,one_way) ON CONFLICT(id) DO NOTHING;
SELECT routing.rebuild_network() AS demo_edge_count;
