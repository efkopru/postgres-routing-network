# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Bounded TomTom observations, stored separately from the routing graph.

Without --execute, only display the request budget. Sampling a road does not
establish a match to the returned vendor segment and never changes route costs.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

import psycopg2
import requests
from dotenv import load_dotenv


DEFAULT_FLOW_URL = "https://api.tomtom.com/traffic/services/4/flowSegmentData/absolute/10/json"
INCIDENT_URL = "https://api.tomtom.com/traffic/services/5/incidentDetails"
INCIDENT_FIELDS = (
    "{incidents{type,geometry{type,coordinates},properties{"
    "id,iconCategory,magnitudeOfDelay,delay,events{description,code},startTime,endTime}}}"
)
MAX_ATTEMPTS = 3
MAX_RETRY_WAIT = 60


class CollectionError(Exception):
    """A safe-to-display error containing no response bodies or credentials."""


@dataclass(frozen=True)
class Config:
    api_key: str = field(repr=False)
    database: dict = field(repr=False)
    flow_url: str = DEFAULT_FLOW_URL


def validate_endpoint(url: str, *, incident: bool = False) -> str:
    """Require the expected HTTPS host and path without credentials or a query."""
    try:
        parts = urlsplit(url)
        valid = (
            parts.scheme == "https" and parts.hostname == "api.tomtom.com"
            and parts.port in (None, 443) and not parts.username
            and not parts.password and not parts.query and not parts.fragment
        )
        if incident:
            path_valid = parts.path == "/traffic/services/5/incidentDetails"
        else:
            path_valid = bool(re.fullmatch(
                r"/traffic/services/4/flowSegmentData/(absolute|relative|relative-delay)/(\d{1,2})/json",
                parts.path,
            ) and 0 <= int(parts.path.split("/")[-2]) <= 22)
    except (TypeError, ValueError):
        valid = path_valid = False
    if not valid or not path_valid:
        raise CollectionError("Invalid TomTom endpoint; use an HTTPS api.tomtom.com endpoint without credentials or query parameters.")
    return url


def read_config(environ=None) -> Config:
    env = os.environ if environ is None else environ
    required = ("TOMTOM_API_KEY", "DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD")
    missing = [name for name in required if not env.get(name, "").strip()]
    if missing:
        raise CollectionError("Missing configuration: " + ", ".join(missing))
    try:
        port = int(env.get("DB_PORT", "5432"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise CollectionError("DB_PORT must be an integer between 1 and 65535.") from None
    sslmode = env.get("DB_SSLMODE", "prefer")
    if sslmode not in {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}:
        raise CollectionError("Invalid DB_SSLMODE.")
    return Config(
        api_key=env["TOMTOM_API_KEY"],
        database={"host": env["DB_HOST"], "dbname": env["DB_NAME"],
                  "user": env["DB_USER"], "password": env["DB_PASSWORD"],
                  "port": port, "sslmode": sslmode, "connect_timeout": 10},
        flow_url=validate_endpoint(env.get("TOMTOM_TRAFFIC_FLOW_URL") or DEFAULT_FLOW_URL),
    )


def _number(value, name, *, minimum=0, maximum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise CollectionError(f"Invalid numeric field: {name}.")
    if value < minimum or (maximum is not None and value > maximum):
        raise CollectionError(f"Out-of-range field: {name}.")
    return value


def validate_bbox(bbox):
    """Require a small, non-wrapping EPSG:4326 region for one incident request."""
    if len(bbox) != 4:
        raise CollectionError("The incident bounding box requires four coordinates.")
    west, south, east, north = bbox
    for value, name, low, high in (
        (west, "west", -180, 180), (east, "east", -180, 180),
        (south, "south", -90, 90), (north, "north", -90, 90),
    ):
        _number(value, name, minimum=low, maximum=high)
    if not west < east or not south < north:
        raise CollectionError("Bounding box corners must be ordered west,south,east,north.")
    # Conservative margin under the documented 10,000 km2 API maximum.
    area_km2 = 6371.009 ** 2 * math.radians(east - west) * (
        math.sin(math.radians(north)) - math.sin(math.radians(south))
    )
    if east - west > 1 or north - south > 1 or area_km2 > 9000:
        raise CollectionError("Incident region must span at most one degree per axis and 9,000 square kilometres.")
    return tuple(bbox)


class TomTomClient:
    """HTTPS client with bounded retries and credential-free error messages."""

    def __init__(self, api_key, session, interval=1.0, sleep=time.sleep, clock=time.monotonic):
        self.api_key = api_key
        self.session = session
        self.interval = _number(interval, "request interval", minimum=0.1, maximum=60)
        self.sleep, self.clock = sleep, clock
        self.last_attempt = None

    def _retry_delay(self, response, attempt):
        header = response.headers.get("Retry-After") if response is not None else None
        if header:
            try:
                delay = float(header)
            except ValueError:
                try:
                    target = parsedate_to_datetime(header)
                    if target.tzinfo is None:
                        target = target.replace(tzinfo=timezone.utc)
                    delay = (target - datetime.now(timezone.utc)).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    delay = 2 ** attempt
            if not math.isfinite(delay) or delay > MAX_RETRY_WAIT:
                raise CollectionError("TomTom requested a long retry delay; stop this run and retry later.")
            return max(self.interval, delay, 0)
        return max(self.interval, 2 ** attempt)

    def get_json(self, url, params, *, incident=False):
        validate_endpoint(url, incident=incident)
        for attempt in range(MAX_ATTEMPTS):
            if self.last_attempt is not None:
                self.sleep(max(0, self.interval - (self.clock() - self.last_attempt)))
            self.last_attempt = self.clock()
            response = None
            try:
                response = self.session.get(
                    url, params={**params, "key": self.api_key},
                    timeout=(5, 30), allow_redirects=False,
                )
                status = response.status_code
                if status == 200:
                    try:
                        payload = response.json()
                    except ValueError:
                        raise CollectionError("TomTom returned invalid JSON.") from None
                    if not isinstance(payload, dict):
                        raise CollectionError("TomTom returned an invalid JSON document.")
                    return payload
                if status not in {429, 500, 502, 503, 504}:
                    raise CollectionError(f"TomTom request failed (HTTP {status}); no observations saved.")
            except requests.RequestException:
                # requests exceptions can include URLs containing the API key.
                if attempt == MAX_ATTEMPTS - 1:
                    raise CollectionError("TomTom connection failed after bounded retries; no observations saved.") from None
            finally:
                if response is not None:
                    response.close()
            if attempt == MAX_ATTEMPTS - 1:
                raise CollectionError("TomTom request failed after bounded retries; no observations saved.")
            self.sleep(self._retry_delay(response, attempt))
        raise AssertionError("unreachable")


def get_sample_points(conn, max_segments, min_speed_kph):
    """Interpolate along each canonical WGS84 line, preserving its actual shape."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT id, ST_Y(point), ST_X(point)
            FROM (
                SELECT id, ST_LineInterpolatePoint(geom, 0.5) AS point
                FROM routing.roads
                WHERE speed_kph >= %s AND one_way <> 'N'
                ORDER BY id LIMIT %s
            ) AS samples ORDER BY id
        """, (min_speed_kph, max_segments))
        return cur.fetchall()


def parse_flow(road_id, payload, sampled_at):
    data = payload.get("flowSegmentData")
    if not isinstance(data, dict):
        raise CollectionError("TomTom response is missing flowSegmentData.")
    values = [_number(data.get(name), name) for name in (
        "currentSpeed", "freeFlowSpeed", "currentTravelTime", "freeFlowTravelTime"
    )]
    confidence = _number(data.get("confidence"), "confidence", maximum=1)
    if not isinstance(data.get("roadClosure"), bool):
        raise CollectionError("TomTom response is missing a valid roadClosure field.")
    frc = data.get("frc")
    if not isinstance(frc, str) or not re.fullmatch(r"FRC[0-7]", frc):
        raise CollectionError("TomTom response is missing a valid frc field.")
    return (road_id, sampled_at, *values, confidence, data["roadClosure"], frc,
            json.dumps(payload, allow_nan=False))


def _timestamp(value):
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
        return parsed
    except (AttributeError, TypeError, ValueError):
        raise CollectionError("TomTom returned an invalid incident timestamp.") from None


def _geometry(geometry):
    if not isinstance(geometry, dict) or geometry.get("type") not in {"Point", "LineString"}:
        raise CollectionError("Unsupported or missing incident geometry.")
    coords = geometry.get("coordinates")
    points = [coords] if geometry["type"] == "Point" else coords
    if not isinstance(points, list) or len(points) < (1 if geometry["type"] == "Point" else 2):
        raise CollectionError("Invalid incident coordinates.")
    for pair in points:
        if not isinstance(pair, list) or len(pair) != 2:
            raise CollectionError("Incident coordinates must be longitude/latitude pairs.")
        _number(pair[0], "longitude", minimum=-180, maximum=180)
        _number(pair[1], "latitude", minimum=-90, maximum=90)
    return json.dumps(geometry, allow_nan=False)


def parse_incidents(payload, observed_at):
    incidents = payload.get("incidents")
    if not isinstance(incidents, list):
        raise CollectionError("TomTom response is missing the incidents list.")
    rows = []
    for incident in incidents:
        if not isinstance(incident, dict) or not isinstance(incident.get("properties"), dict):
            raise CollectionError("Invalid incident record.")
        props = incident["properties"]
        incident_id = props.get("id")
        if not isinstance(incident_id, str) or not incident_id.strip():
            raise CollectionError("TomTom incident is missing properties.id.")
        icon, magnitude = props.get("iconCategory"), props.get("magnitudeOfDelay")
        if type(icon) is not int or icon not in {*range(12), 14}:
            raise CollectionError("Invalid incident iconCategory.")
        if type(magnitude) is not int or not 0 <= magnitude <= 4:
            raise CollectionError("Invalid incident magnitudeOfDelay category.")
        delay_seconds = props.get("delay")
        if delay_seconds is not None:
            _number(delay_seconds, "incident delay")
        rows.append((incident_id, observed_at, _timestamp(props.get("startTime")),
                     _timestamp(props.get("endTime")), icon, magnitude, delay_seconds,
                     _geometry(incident.get("geometry")), json.dumps(incident, allow_nan=False)))
    return rows


def save_observations(conn, flow_rows, incident_rows):
    """Commit the complete validated batch once; failures roll back both tables."""
    with conn:
        with conn.cursor() as cur:
            if flow_rows:
                cur.executemany("""
                    INSERT INTO routing.traffic_flow AS existing
                    (road_id, sampled_at, current_speed_kph, free_flow_speed_kph,
                     current_travel_time_s, free_flow_travel_time_s, confidence,
                     road_closure, frc, raw_json)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                    ON CONFLICT (road_id) DO UPDATE SET
                        sampled_at = EXCLUDED.sampled_at,
                        current_speed_kph = EXCLUDED.current_speed_kph,
                        free_flow_speed_kph = EXCLUDED.free_flow_speed_kph,
                        current_travel_time_s = EXCLUDED.current_travel_time_s,
                        free_flow_travel_time_s = EXCLUDED.free_flow_travel_time_s,
                        confidence = EXCLUDED.confidence, road_closure = EXCLUDED.road_closure,
                        frc = EXCLUDED.frc, raw_json = EXCLUDED.raw_json
                    WHERE existing.sampled_at <= EXCLUDED.sampled_at
                """, flow_rows)
            if incident_rows:
                cur.executemany("""
                    INSERT INTO routing.traffic_incidents AS existing
                    (incident_id, observed_at, start_time, end_time, icon_category,
                     magnitude_of_delay, delay_seconds, geom, raw_json)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),%s::jsonb)
                    ON CONFLICT (incident_id) DO UPDATE SET
                        observed_at = EXCLUDED.observed_at, start_time = EXCLUDED.start_time,
                        end_time = EXCLUDED.end_time, icon_category = EXCLUDED.icon_category,
                        magnitude_of_delay = EXCLUDED.magnitude_of_delay,
                        delay_seconds = EXCLUDED.delay_seconds,
                        geom = EXCLUDED.geom, raw_json = EXCLUDED.raw_json
                    WHERE existing.observed_at <= EXCLUDED.observed_at
                """, incident_rows)


def run_collection(conn, client, config, args):
    # End the read transaction before waiting on external requests.
    with conn:
        points = get_sample_points(conn, args.max_segments, args.min_speed_kph)
    flow_rows = []
    for road_id, lat, lon in points:
        _number(lat, "sample latitude", minimum=-90, maximum=90)
        _number(lon, "sample longitude", minimum=-180, maximum=180)
        payload = client.get_json(config.flow_url, {"point": f"{lat},{lon}", "unit": "KMPH"})
        flow_rows.append(parse_flow(road_id, payload, datetime.now(timezone.utc)))
    incident_rows = []
    if args.incidents:
        payload = client.get_json(INCIDENT_URL, {
            "bbox": ",".join(str(value) for value in args.bbox),
            "fields": INCIDENT_FIELDS, "language": "en-US", "timeValidityFilter": "present",
        }, incident=True)
        incident_rows = parse_incidents(payload, datetime.now(timezone.utc))
    save_observations(conn, flow_rows, incident_rows)
    return len(flow_rows), len(incident_rows)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Allow paid API requests and database writes.")
    parser.add_argument("--max-segments", type=int, default=10, help="Maximum flow samples (0..1000; default 10).")
    parser.add_argument("--min-speed-kph", type=float, default=40, help="Filter canonical speed_kph (default 40).")
    parser.add_argument("--request-interval", type=float, default=1, help="Minimum seconds between attempts (0.1..60).")
    parser.add_argument("--incidents", action="store_true", help="Also fetch one explicitly bounded incident region.")
    parser.add_argument("--bbox", nargs=4, type=float, metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    args = parser.parse_args(argv)
    if not 0 <= args.max_segments <= 1000:
        parser.error("--max-segments must be between 0 and 1000")
    try:
        _number(args.min_speed_kph, "minimum speed", maximum=300)
        _number(args.request_interval, "request interval", minimum=0.1, maximum=60)
        if args.incidents and args.bbox is None:
            raise CollectionError("--incidents requires --bbox WEST SOUTH EAST NORTH.")
        if args.bbox is not None:
            if not args.incidents:
                raise CollectionError("--bbox requires --incidents.")
            args.bbox = validate_bbox(args.bbox)
    except CollectionError as exc:
        parser.error(str(exc))
    return args


def main(argv=None):
    args = parse_args(argv)
    request_count = args.max_segments + int(args.incidents)
    print(f"Budget: at most {request_count} logical requests, {request_count * MAX_ATTEMPTS} HTTP attempts including retries.")
    if not args.execute:
        print("Dry run: no database connection, API requests or writes. --execute enables collection.")
        return 0
    conn = None
    try:
        load_dotenv(Path(__file__).with_name(".env"))
        config = read_config()
        conn = psycopg2.connect(**config.database)
        with requests.Session() as session:
            client = TomTomClient(config.api_key, session, args.request_interval)
            flows, incidents = run_collection(conn, client, config, args)
        print(f"Processed batch: {flows} flow samples and {incidents} incident observations. Routing costs were not changed.")
        return 0
    except CollectionError as exc:
        print(f"Collection stopped: {exc}", file=sys.stderr)
        return 1
    except psycopg2.Error:
        print("Database operation failed. Check configuration and schema; verify batch state before retrying.", file=sys.stderr)
        return 1
    except (ValueError, OSError):
        print("Configuration or payload processing failed; no observation batch was committed.", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    sys.exit(main())
