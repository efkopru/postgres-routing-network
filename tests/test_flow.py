# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Behavioral tests use synthetic payloads, fake databases and mocked HTTP only."""

import copy
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import io
import json
import unittest
from unittest.mock import Mock, patch
from contextlib import redirect_stderr, redirect_stdout

import psycopg2
import requests

import flow


NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
FLOW = {"flowSegmentData": {
    "frc": "FRC2", "currentSpeed": 0, "freeFlowSpeed": 60,
    "currentTravelTime": 0, "freeFlowTravelTime": 90,
    "confidence": 0.8, "roadClosure": True,
    "coordinates": {"coordinate": [{"latitude": 33.0, "longitude": -97.0}]},
}}
INCIDENT = {
    "type": "Feature", "geometry": {"type": "Point", "coordinates": [-97.0, 33.0]},
    "properties": {"id": "synthetic-incident", "iconCategory": 8, "magnitudeOfDelay": 4,
                   "delay": 0, "startTime": "2026-01-01T00:00:00Z", "endTime": None},
}


def response(status=200, payload=None, retry_after=None):
    result = Mock(status_code=status, headers={})
    result.json.return_value = FLOW if payload is None else payload
    if retry_after is not None:
        result.headers["Retry-After"] = retry_after
    return result


class FakeDatabase:
    """Model transaction boundaries so tests distinguish rollback from commit."""

    def __init__(self, points=(), fail_write=None):
        self.points = list(points)
        self.pending = []
        self.saved = []
        self.fail_write = fail_write
        self.write_calls = 0
        self.write_commits = 0
        self.rollbacks = 0

    def __enter__(self):
        return self

    def __exit__(self, error_type, error, traceback):
        if error_type:
            self.pending.clear()
            self.rollbacks += 1
        elif self.pending:
            self.saved.extend(self.pending)
            self.pending.clear()
            self.write_commits += 1
        return False

    def cursor(self):
        cursor = Mock()
        cursor.__enter__ = Mock(return_value=cursor)
        cursor.__exit__ = Mock(return_value=False)
        cursor.fetchall.return_value = self.points

        def write(sql, rows):
            self.write_calls += 1
            if self.fail_write == self.write_calls:
                raise psycopg2.IntegrityError("Synthetic failure")
            self.pending.extend(rows)

        cursor.executemany.side_effect = write
        return cursor


class ConfigurationTests(unittest.TestCase):
    def test_default_run_never_opens_database_or_network(self):
        with patch("flow.psycopg2.connect") as database, patch("flow.requests.Session") as network:
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(flow.main([]), 0)
        database.assert_not_called()
        network.assert_not_called()
        self.assertIn("30 HTTP attempts", output.getvalue())

    def test_missing_configuration_is_actionable_without_values(self):
        with self.assertRaises(flow.CollectionError) as error:
            flow.read_config({"TOMTOM_API_KEY": "private-key"})
        self.assertIn("DB_HOST", str(error.exception))
        self.assertNotIn("private-key", str(error.exception))

    def test_config_repr_and_bad_port_do_not_expose_secrets(self):
        env = {"TOMTOM_API_KEY": "secret-key", "DB_HOST": "localhost", "DB_NAME": "test",
               "DB_USER": "test", "DB_PASSWORD": "secret-password"}
        config = flow.read_config(env)
        self.assertNotIn("secret", repr(config))
        with self.assertRaises(flow.CollectionError) as error:
            flow.read_config({**env, "DB_PORT": "secret-invalid-value"})
        self.assertNotIn("secret", str(error.exception))

    def test_endpoint_rejects_secret_leaking_destinations(self):
        for endpoint in (
            flow.DEFAULT_FLOW_URL.replace("https:", "http:"),
            flow.DEFAULT_FLOW_URL.replace("api.tomtom.com", "api.tomtom.com.evil.example"),
            flow.DEFAULT_FLOW_URL.replace("api.tomtom.com", "secret@api.tomtom.com"),
            flow.DEFAULT_FLOW_URL + "?key=secret",
            flow.DEFAULT_FLOW_URL.replace("/10/", "/99/"),
        ):
            with self.subTest(endpoint=endpoint), self.assertRaises(flow.CollectionError):
                flow.validate_endpoint(endpoint)
        self.assertEqual(flow.validate_endpoint(flow.DEFAULT_FLOW_URL), flow.DEFAULT_FLOW_URL)

    def test_invalid_request_budget_and_incident_region_fail_before_execution(self):
        for args in (["--max-segments", "1001"], ["--request-interval", "nan"],
                     ["--incidents"], ["--min-speed-kph", "-1"]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                flow.parse_args(args)
        self.assertEqual(flow.validate_bbox((-97.1, 32.9, -97.0, 33.0)), (-97.1, 32.9, -97.0, 33.0))
        for bbox in ((-97, 33, -98, 34), (0, 0, 1, 1), (-180, -90, 180, 90),
                     (-97, 33, float("inf"), 34)):
            with self.subTest(bbox=bbox), self.assertRaises(flow.CollectionError):
                flow.validate_bbox(bbox)

    def test_database_errors_are_sanitized(self):
        with patch("flow.load_dotenv"), patch("flow.read_config", return_value=flow.Config("key", {})), \
                patch("flow.psycopg2.connect", side_effect=psycopg2.OperationalError("password=secret")), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as error:
            self.assertEqual(flow.main(["--execute"]), 1)
        self.assertNotIn("secret", error.getvalue())
        self.assertIn("Database operation failed", error.getvalue())


class HttpTests(unittest.TestCase):
    def client(self, responses):
        session, sleep = Mock(), Mock()
        session.get.side_effect = responses
        return flow.TomTomClient("secret-key", session, sleep=sleep, clock=lambda: 0), session, sleep

    def test_rate_limit_retries_respect_header_and_close_responses(self):
        limited, good = response(429, retry_after="5"), response()
        client, session, sleep = self.client([limited, good])
        self.assertEqual(client.get_json(flow.DEFAULT_FLOW_URL, {"unit": "KMPH"}), FLOW)
        self.assertEqual(session.get.call_count, 2)
        self.assertIn(5, [call.args[0] for call in sleep.call_args_list])
        limited.close.assert_called_once()
        good.close.assert_called_once()
        self.assertFalse(session.get.call_args.kwargs["allow_redirects"])
        self.assertEqual(session.get.call_args.kwargs["timeout"], (5, 30))

    def test_long_retry_after_aborts_without_early_retry(self):
        client, session, _ = self.client([response(429, retry_after="3600")])
        with self.assertRaises(flow.CollectionError):
            client.get_json(flow.DEFAULT_FLOW_URL, {})
        self.assertEqual(session.get.call_count, 1)

    def test_http_date_retry_after_supported(self):
        client, _, _ = self.client([])
        header = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30))
        delay = client._retry_delay(response(429, retry_after=header), 0)
        self.assertGreater(delay, 25)
        self.assertLessEqual(delay, 30)

    def test_exceptions_never_disclose_key_and_attempt_count_is_bounded(self):
        client, session, _ = self.client([
            requests.ConnectionError("https://api.tomtom.com/?key=secret-key")
        ] * flow.MAX_ATTEMPTS)
        with self.assertRaises(flow.CollectionError) as error:
            client.get_json(flow.DEFAULT_FLOW_URL, {})
        self.assertNotIn("secret-key", str(error.exception))
        self.assertEqual(session.get.call_count, flow.MAX_ATTEMPTS)

    def test_permanent_http_errors_and_redirects_are_not_retried(self):
        for status in (302, 400, 403):
            with self.subTest(status=status):
                client, session, _ = self.client([response(status)])
                with self.assertRaises(flow.CollectionError):
                    client.get_json(flow.DEFAULT_FLOW_URL, {})
                self.assertEqual(session.get.call_count, 1)

    def test_invalid_json_fails_without_disclosing_response(self):
        bad = response()
        bad.json.side_effect = ValueError("private server body")
        client, _, _ = self.client([bad])
        with self.assertRaises(flow.CollectionError) as error:
            client.get_json(flow.DEFAULT_FLOW_URL, {})
        self.assertNotIn("private", str(error.exception))


class ParsingTests(unittest.TestCase):
    def test_flow_closure_and_vendor_segment_are_preserved(self):
        row = flow.parse_flow(15, FLOW, NOW)
        self.assertEqual(row[:2], (15, NOW))
        self.assertEqual(row[2], 0)
        self.assertEqual(row[7:9], (True, "FRC2"))
        self.assertEqual(json.loads(row[9]), FLOW)

    def test_invalid_flow_fields_fail_entire_record(self):
        for field, invalid in (("confidence", 1.1), ("currentSpeed", -1),
                               ("currentSpeed", float("nan")), ("freeFlowSpeed", True),
                               ("roadClosure", None), ("frc", None)):
            data = copy.deepcopy(FLOW)
            data["flowSegmentData"][field] = invalid
            with self.subTest(field=field, invalid=invalid), self.assertRaises(flow.CollectionError):
                flow.parse_flow(1, data, NOW)

    def test_incident_uses_properties_id_and_categorical_magnitude(self):
        row = flow.parse_incidents({"incidents": [INCIDENT]}, NOW)[0]
        self.assertEqual(row[0], "synthetic-incident")
        self.assertEqual(row[5], 4)
        self.assertEqual(row[6], 0)
        self.assertEqual(json.loads(row[8])["properties"]["delay"], 0)
        self.assertEqual(row[2], NOW)
        self.assertIsNone(row[3])
        self.assertIn("properties{id,", flow.INCIDENT_FIELDS)

    def test_line_and_point_incidents_supported(self):
        line = copy.deepcopy(INCIDENT)
        line["geometry"] = {"type": "LineString", "coordinates": [[-97.0, 33.0], [-97.1, 33.1]]}
        rows = flow.parse_incidents({"incidents": [INCIDENT, line]}, NOW)
        self.assertEqual([json.loads(row[7])["type"] for row in rows], ["Point", "LineString"])

    def test_incident_delay_seconds_remain_distinct_and_nullable(self):
        data = copy.deepcopy(INCIDENT)
        data["properties"]["delay"] = 120
        row = flow.parse_incidents({"incidents": [data]}, NOW)[0]
        self.assertEqual(row[5:7], (4, 120))
        del data["properties"]["delay"]
        self.assertIsNone(flow.parse_incidents({"incidents": [data]}, NOW)[0][6])
        data["properties"]["delay"] = -5
        with self.assertRaises(flow.CollectionError):
            flow.parse_incidents({"incidents": [data]}, NOW)

    def test_missing_id_and_invalid_coordinates_are_rejected(self):
        missing_id = copy.deepcopy(INCIDENT)
        missing_id["id"] = missing_id["properties"].pop("id")
        bad_coords = copy.deepcopy(INCIDENT)
        bad_coords["geometry"]["coordinates"] = [33, -197]
        bad_time = copy.deepcopy(INCIDENT)
        bad_time["properties"]["endTime"] = "2026-01-01T00:00:00"
        for incident in (missing_id, bad_coords, bad_time):
            with self.subTest(incident=incident), self.assertRaises(flow.CollectionError):
                flow.parse_incidents({"incidents": [incident]}, NOW)
        self.assertEqual(flow.parse_incidents({"incidents": []}, NOW), [])


class BatchTests(unittest.TestCase):
    def args(self):
        return flow.parse_args(["--max-segments", "1", "--incidents", "--bbox", "-97.1", "32.9", "-97", "33"])

    def test_all_fetches_validated_before_single_write_commit(self):
        database = FakeDatabase([(1, 33.0, -97.0)])
        client = Mock()
        client.get_json.side_effect = [FLOW, {"incidents": [INCIDENT]}]
        counts = flow.run_collection(database, client, flow.Config("key", {}), self.args())
        self.assertEqual(counts, (1, 1))
        self.assertEqual(database.write_commits, 1)
        self.assertEqual(len(database.saved), 2)
        self.assertEqual(client.get_json.call_args_list[0].args[1], {"point": "33.0,-97.0", "unit": "KMPH"})

    def test_late_http_or_payload_failure_saves_no_flow_rows(self):
        for failure in (flow.CollectionError("Synthetic HTTP error"), {"unexpected": []}):
            database = FakeDatabase([(1, 33.0, -97.0)])
            client = Mock()
            client.get_json.side_effect = [FLOW, failure]
            with self.subTest(failure=failure), self.assertRaises(flow.CollectionError):
                flow.run_collection(database, client, flow.Config("key", {}), self.args())
            self.assertEqual(database.write_calls, 0)
            self.assertEqual(database.saved, [])

    def test_database_failure_rolls_back_both_observation_types(self):
        database = FakeDatabase(fail_write=2)
        with self.assertRaises(psycopg2.IntegrityError):
            flow.save_observations(database, [flow.parse_flow(1, FLOW, NOW)],
                                   flow.parse_incidents({"incidents": [INCIDENT]}, NOW))
        self.assertEqual(database.saved, [])
        self.assertEqual(database.pending, [])
        self.assertEqual(database.write_commits, 0)
        self.assertEqual(database.rollbacks, 1)


if __name__ == "__main__":
    unittest.main()
