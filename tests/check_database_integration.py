# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Opt-in real-database checks; requires an unchanged, empty-observation demo.

Set ROUTING_TEST_DSN to a dedicated synthetic database with the SQL installed.
Never contacts TomTom. Rebuilds derived tables and temporarily writes synthetic
observations. Run directly, after tests/test_network.sql, not via discovery.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import flow
import psycopg2


EXPECTED = [
    (1, "LINESTRING(-97 33,-96.999 33)", 36.0, "B"),
    (2, "LINESTRING(-96.999 33,-96.998 33)", 36.0, "FT"),
    (3, "LINESTRING(-96.998 33,-96.998 33.001)", 36.0, "B"),
    (4, "LINESTRING(-96.998 33.001,-97 33.001)", 36.0, "B"),
    (5, "LINESTRING(-97 33.001,-97 33)", 36.0, "B"),
    (6, "LINESTRING(-96.999 33,-96.999 32.999)", 36.0, "N"),
    (7, "LINESTRING(-96.999 32.999,-96.998 33)", 36.0, "TF"),
    (8, "LINESTRING(-97.01 33.01,-97.009 33.01)", 36.0, "B"),
]


def check(dsn):
    conn = psycopg2.connect(dsn)
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,ST_AsText(geom),speed_kph,one_way FROM routing.roads ORDER BY id")
                if cur.fetchall() != EXPECTED:
                    raise RuntimeError("Integration checks require the unchanged synthetic fixture.")
                for table in ("routing.traffic_flow", "routing.traffic_incidents"):
                    cur.execute("SELECT count(*) FROM " + table)
                    if cur.fetchone()[0]:
                        raise RuntimeError("Integration checks require empty observation tables.")
        check_snapshot(dsn, conn)
        check_ingestion(conn)
    finally:
        conn.close()


def check_snapshot(dsn, writer):
    reader = psycopg2.connect(dsn)
    reader.set_session(isolation_level="REPEATABLE READ", readonly=True)
    try:
        # Establish a snapshot without locking the derived tables first.
        with reader.cursor() as cur:
            cur.execute("SELECT is_current FROM routing.network_state WHERE singleton")
            assert cur.fetchone() == (True,)
        with writer:
            with writer.cursor() as cur:
                cur.execute("SELECT routing.rebuild_network()")
                assert cur.fetchone() == (8,)
        with reader.cursor() as cur:
            cur.execute("""SELECT edge_ids FROM routing.route_summary(
                routing.nearest_vertex(ST_GeomFromText('POINT(-97 33)',4326),1),
                routing.nearest_vertex(ST_GeomFromText('POINT(-96.998 33)',4326),1))""")
            assert cur.fetchone() == ([1, 2],), "Older snapshot lost its route after rebuild"
        print("PASS: concurrent rebuild preserves the older repeatable-read route")
    finally:
        reader.rollback()
        reader.close()


def check_ingestion(conn):
    now = datetime.now(timezone.utc)
    payload = {"flowSegmentData": {"currentSpeed": 20, "freeFlowSpeed": 36,
        "currentTravelTime": 18, "freeFlowTravelTime": 10, "confidence": 0.9,
        "roadClosure": False, "frc": "FRC3"}}
    incident = {"incidents": [{"type": "Feature", "geometry": {
        "type": "Point", "coordinates": [-97, 33]}, "properties": {
        "id": "synthetic-python", "iconCategory": 6, "magnitudeOfDelay": 2,
        "delay": 75, "startTime": None, "endTime": None}}]}
    try:
        with conn:
            points = flow.get_sample_points(conn, 10, 0)
            assert len(points) == 7 and all(p[0] != 6 for p in points)
        incidents = flow.parse_incidents(incident, now)
        flow.save_observations(conn, [flow.parse_flow(1, payload, now)], incidents)
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_speed_kph, frc FROM routing.traffic_flow WHERE road_id=1")
                assert cur.fetchone() == (20.0, "FRC3")
                cur.execute("SELECT delay_seconds, magnitude_of_delay, ST_SRID(geom), GeometryType(geom) FROM routing.traffic_incidents WHERE incident_id='synthetic-python'")
                assert cur.fetchone() == (75.0, 2, 4326, "POINT")
        flow.save_observations(conn, [flow.parse_flow(1, payload, now-timedelta(minutes=1))], [])
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT sampled_at FROM routing.traffic_flow WHERE road_id=1")
                assert cur.fetchone()[0] == now
        invalid = list(incidents[0])
        invalid[2], invalid[3] = now, now-timedelta(days=1)
        try:
            flow.save_observations(conn, [flow.parse_flow(1, payload, now+timedelta(seconds=1))], [tuple(invalid)])
        except psycopg2.errors.CheckViolation:
            pass
        else:
            raise AssertionError("Expected invalid incident batch to fail")
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT sampled_at FROM routing.traffic_flow WHERE road_id=1")
                assert cur.fetchone()[0] == now, "Failed batch did not roll back flow update"
        print("PASS: sample query, observation upserts, delay units, geometry, older-write protection, atomic rollback")
    finally:
        with conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM routing.traffic_flow WHERE road_id=1")
                cur.execute("DELETE FROM routing.traffic_incidents WHERE incident_id='synthetic-python'")


if __name__ == "__main__":
    if not os.environ.get("ROUTING_TEST_DSN"):
        raise SystemExit("Set ROUTING_TEST_DSN for a dedicated synthetic test database.")
    check(os.environ["ROUTING_TEST_DSN"])
