# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Pure helpers of the interactive map's data exporter, on small synthetic values (no database)."""
import base64
from datetime import date
from decimal import Decimal
import gzip
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest

from tools.interactive_map import export_map_data as exporter

Piece = exporter.Piece
LON0, LAT0 = -97.03605, 32.57408
FIGURES = Path(__file__).resolve().parents[1] / "tools" / "figures"


def piece(direction, f0, f1, seconds_from, seconds_to, edge_id=7, start=3, meters=0.0):
    return Piece(edge_id, direction, start, f0, f1, seconds_from, seconds_to, meters)


def figure_script(name):
    """A figure script loaded as a module; nothing runs, its main() is guarded."""
    spec = importlib.util.spec_from_file_location(f"figure_{name[:2]}", FIGURES / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def squeeze(sql):
    return " ".join(sql.split())


class QuantizationTests(unittest.TestCase):
    def test_a_coordinate_comes_back_within_half_a_step(self):
        for value in (-97.03605, -96.7969931, -96.4009077, -96.80000499, -96.800005):
            steps = exporter.quantize(value, LON0)
            self.assertIsInstance(steps, int)
            self.assertLessEqual(abs(exporter.dequantize(steps, LON0) - value), 0.5e-5 + 1e-9, value)
        self.assertEqual(exporter.quantize(LON0, LON0), 0)
        self.assertEqual(exporter.quantize(LON0 + 3 * exporter.STEP, LON0), 3)

    def test_a_line_keeps_its_ends_and_drops_repeated_steps(self):
        coords = (-97.0, 32.6, -97.000001, 32.600001, -96.99, 32.61, -96.990002, 32.610002, -96.990001, 32.610001)
        self.assertEqual(exporter.quantize_line(coords, LON0, LAT0),
                         [(3605, 2592), (4605, 3592)])

    def test_a_line_shorter_than_one_step_keeps_two_points(self):
        line = exporter.quantize_line((-97.0, 32.6, -97.000001, 32.600001), LON0, LAT0)
        self.assertEqual(line, [(3605, 2592), (3605, 2592)])

    def test_a_loop_keeps_its_far_point(self):
        line = exporter.quantize_line((-97.0, 32.6, -96.99, 32.61, -97.0, 32.6), LON0, LAT0)
        self.assertEqual(line, [(3605, 2592), (4605, 3592), (3605, 2592)])

    def test_a_single_point_is_not_a_line(self):
        with self.assertRaises(ValueError):
            exporter.quantize_line((-97.0, 32.6), LON0, LAT0)

    def test_connected_lines_share_their_end_step(self):
        first = exporter.quantize_line((-97.0, 32.6, -96.9876543, 32.6123456), LON0, LAT0)
        second = exporter.quantize_line((-96.9876543, 32.6123456, -96.98, 32.62), LON0, LAT0)
        self.assertEqual(first[-1], second[0])


class GeometryStreamTests(unittest.TestCase):
    LINES = [[(10, 20), (15, 18), (15, 40)], [(65535, 0), (65530, 7)], [(3, 3), (3, 3)],
             [(100, 100), (32867, 100), (100, 100)]]

    def test_delta_streams_round_trip(self):
        vertex_count, first_xy, delta_xy = exporter.encode_lines(self.LINES)
        self.assertEqual(vertex_count, [3, 2, 2, 3])
        self.assertEqual(first_xy, [10, 20, 65535, 0, 3, 3, 100, 100])
        self.assertEqual(delta_xy, [5, -2, 0, 22, -5, 7, 0, 0, 32767, 0, -32767, 0])
        self.assertEqual(len(delta_xy), 2 * (sum(vertex_count) - len(self.LINES)))
        self.assertEqual(exporter.decode_lines(vertex_count, first_xy, delta_xy), self.LINES)

    def test_streams_round_trip_through_their_records(self):
        streams = exporter.encode_lines(self.LINES)
        records = [exporter.pack_array(name, dtype, values) for (name, dtype), values in
                   zip((("vertex_count", "u16"), ("first_xy", "u16"), ("delta_xy", "i16")), streams)]
        self.assertEqual(exporter.decode_lines(*map(exporter.unpack, records)), self.LINES)

    def test_left_over_deltas_are_an_error(self):
        vertex_count, first_xy, delta_xy = exporter.encode_lines(self.LINES)
        with self.assertRaises(ValueError):
            exporter.decode_lines(vertex_count, first_xy, delta_xy + [1, 1])

    def test_wkb_line_coordinates(self):
        wkb = struct.pack("<BII4d", 1, 2, 2, -97.0, 32.6, -96.99, 32.61)
        self.assertEqual(exporter.parse_linestring_wkb(wkb), (-97.0, 32.6, -96.99, 32.61))
        for bad in (struct.pack("<BII2d", 1, 1, 1, -97.0, 32.6),             # a point
                    struct.pack(">BII4d", 0, 2, 2, -97.0, 32.6, -96.99, 32.61),  # big-endian
                    wkb[:-8], b""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                exporter.parse_linestring_wkb(bad)


class TypedArrayTests(unittest.TestCase):
    def test_records_are_little_endian_gzip_base64(self):
        record = exporter.pack_array("first_xy", "u16", [1, 258, 65535])
        self.assertEqual({k: record[k] for k in ("name", "dtype", "length")},
                         {"name": "first_xy", "dtype": "u16", "length": 3})
        self.assertEqual(gzip.decompress(base64.b64decode(record["gzip_base64"])), b"\x01\x00\x02\x01\xff\xff")
        self.assertEqual(gzip.decompress(base64.b64decode(exporter.pack_array("d", "i16", [-2, 3])["gzip_base64"])),
                         b"\xfe\xff\x03\x00")
        self.assertEqual(gzip.decompress(base64.b64decode(exporter.pack_array("e", "u32", [70000])["gzip_base64"])),
                         b"\x70\x11\x01\x00")
        self.assertEqual(gzip.decompress(base64.b64decode(exporter.pack_array("f", "u8", [0, 255])["gzip_base64"])),
                         b"\x00\xff")
        self.assertEqual(exporter.unpack(exporter.pack_array("g", "f32", [0.5, -2.0])), [0.5, -2.0])

    def test_equal_values_give_equal_text(self):
        values = list(range(0, 60000, 7))
        self.assertEqual(exporter.pack_array("a", "u16", values), exporter.pack_array("a", "u16", values))
        self.assertEqual(exporter.unpack(exporter.pack_array("a", "u16", values)), values)

    def test_a_value_out_of_range_stops_the_export(self):
        for dtype, value in (("u16", 65536), ("u16", -1), ("i16", 32768), ("u8", 256), ("u32", 2 ** 32)):
            with self.subTest(dtype=dtype, value=value), self.assertRaises(exporter.ExportError):
                exporter.pack_array("x", dtype, [0, value])

    def test_name_list_record(self):
        names = ["", "Marilla Street", "North César Chávez Boulevard", "I-30 / US 67"]
        record = exporter.pack_json("names", names)
        self.assertEqual((record["dtype"], record["length"]), ("json", 4))
        text = gzip.decompress(base64.b64decode(record["gzip_base64"])).decode("utf-8")
        self.assertEqual(json.loads(text), names)
        self.assertIn("César", text)
        self.assertEqual(exporter.unpack(record), names)


class RoadNameTests(unittest.TestCase):
    def test_interstates_take_a_hyphen(self):
        self.assertEqual(exporter.ref_label("I 35E"), "I-35E")
        self.assertEqual(exporter.ref_label("I 635"), "I-635")
        self.assertEqual(exporter.ref_label("I 35E Express"), "I-35E Express")

    def test_other_routes_keep_the_space(self):
        for ref in ("US 67", "TX 121", "Loop 12", "FM 1389", "Spur 408", "PGBT"):
            self.assertEqual(exporter.ref_label(ref), ref)
        self.assertEqual(exporter.ref_label("Interstate 30 Frontage"), "Interstate 30 Frontage")
        self.assertEqual(exporter.ref_label("I Street"), "I Street")

    def test_shared_routes_are_separated_by_a_slash(self):
        self.assertEqual(exporter.ref_label("I 30;US 67"), "I-30 / US 67")
        self.assertEqual(exporter.ref_label("US 67; I 35E"), "US 67 / I-35E")
        self.assertEqual(exporter.ref_label("FM 688;"), "FM 688")

    def test_name_before_ref_before_unnamed(self):
        self.assertEqual(exporter.display_name("South R L Thornton Freeway", "I 35E"), "South R L Thornton Freeway")
        self.assertEqual(exporter.display_name(None, "I 20"), "I-20")
        self.assertEqual(exporter.display_name("", "US 175"), "US 175")
        self.assertEqual(exporter.display_name("I 35E Express", "I 35E Express"), "I-35E Express")
        self.assertEqual(exporter.display_name(None, None), "")
        self.assertEqual(exporter.display_name("  ", ""), "")

    def test_road_classes(self):
        self.assertEqual([exporter.road_class(h) for h in
                          ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
                           "secondary_link", "tertiary", "tertiary_link", "residential", "unclassified",
                           "living_street")],
                         [0, 1, 2, 2, 2, 2, 3, 3, 4, 4, 5, 5, 5])

    def test_flag_bits(self):
        self.assertEqual(exporter.edge_flags("B", False, False, False, False), 0)
        self.assertEqual(exporter.edge_flags("FT", False, False, False, False), 1)
        self.assertEqual(exporter.edge_flags("TF", False, False, False, False), 2)
        self.assertEqual(exporter.edge_flags("N", False, False, False, False), 3)
        self.assertEqual(exporter.edge_flags("B", True, False, False, False), 4)
        self.assertEqual(exporter.edge_flags("B", False, True, False, False), 8)
        self.assertEqual(exporter.edge_flags("B", False, False, True, False), 16)
        self.assertEqual(exporter.edge_flags("FT", True, True, False, True), 1 + 4 + 8 + 32)


class PieceTimeTests(unittest.TestCase):
    def test_a_forward_piece_is_entered_at_f0(self):
        forward = piece("forward", 0.0, 0.5, 100.0, 160.0)
        self.assertEqual(exporter.oriented_times(forward), (100.0, 160.0))
        self.assertAlmostEqual(exporter.time_at(forward, 0.25), 130.0)
        self.assertAlmostEqual(exporter.time_at(forward, 0.4), 148.0)

    def test_a_reverse_piece_is_entered_at_f1(self):
        reverse = piece("reverse", 0.5, 1.0, 100.0, 160.0)
        self.assertEqual(exporter.oriented_times(reverse), (160.0, 100.0))
        self.assertAlmostEqual(exporter.time_at(reverse, 0.75), 130.0)
        self.assertAlmostEqual(exporter.time_at(reverse, 0.9), 112.0)

    def test_two_pieces_of_one_edge_meet_at_the_same_time(self):
        # A 60 s edge reached at 100 s from its start and at 120 s from its end: arrivals meet
        # at fraction 2/3, at 140 s from either side.
        meet = 2 / 3
        forward = piece("forward", 0.0, meet, 100.0, 140.0)
        reverse = piece("reverse", meet, 1.0, 120.0, 140.0)
        self.assertEqual(exporter.oriented_times(forward)[1], exporter.oriented_times(reverse)[0])

    def test_stored_times(self):
        self.assertEqual(exporter.quantize_seconds(0.0), 0)
        self.assertEqual(exporter.quantize_seconds(221.578), 22158)
        self.assertEqual(exporter.quantize_seconds(480.0), 48000)
        self.assertEqual(exporter.quantize_seconds(480.00000000001), 48000)
        self.assertEqual(exporter.quantize_seconds(None), 65535)
        for seconds in (-1.0, 480.01, 700.0):
            with self.subTest(seconds=seconds), self.assertRaises(exporter.ExportError):
                exporter.quantize_seconds(seconds)


class LostIntervalTests(unittest.TestCase):
    def test_interval_difference(self):
        difference = exporter.interval_difference
        self.assertEqual(difference([(0, 1)], []), [(0, 1)])
        self.assertEqual(difference([(0, 1)], [(0.2, 0.4), (0.6, 1.0)]), [(0, 0.2), (0.4, 0.6)])
        self.assertEqual(difference([(0, 1)], [(0, 1)]), [])
        self.assertEqual(difference([(0.2, 0.5)], [(0, 0.3)]), [(0.3, 0.5)])
        self.assertEqual(difference([(0.2, 0.5)], [(0.5, 1.0)]), [(0.2, 0.5)])
        self.assertEqual(difference([(0, 0.4), (0.6, 1)], [(0.3, 0.7)]), [(0, 0.3), (0.7, 1)])

    def test_rounding_noise_is_not_a_difference(self):
        self.assertEqual(exporter.interval_difference([(0, 0.5)], [(0, 0.5 - 1e-12)]), [])
        self.assertEqual(exporter.interval_difference([(0, 0.5)], [(0, 0.5 - 1e-6)]), [(0.5 - 1e-6, 0.5)])

    def test_merged_spans(self):
        self.assertEqual(exporter.merge_spans([(0.5, 1.0), (0.0, 0.5)]), [(0.0, 1.0)])
        self.assertEqual(exporter.merge_spans([(0.0, 0.3), (0.6, 1.0), (0.2, 0.4)]), [(0.0, 0.4), (0.6, 1.0)])
        self.assertEqual(exporter.merge_spans([]), [])

    def test_lost_parts_keep_the_open_times_at_the_cut(self):
        forward = piece("forward", 0.0, 0.8, 100.0, 180.0)
        (f0, f1, t0, t1), = exporter.lost_parts(forward, [(0.0, 0.5)])
        self.assertEqual((f0, f1), (0.5, 0.8))
        self.assertAlmostEqual(t0, 150.0)
        self.assertEqual(t1, 180.0)
        reverse = piece("reverse", 0.2, 1.0, 100.0, 180.0)
        (f0, f1, t0, t1), = exporter.lost_parts(reverse, [(0.6, 1.0)])
        self.assertEqual((f0, f1), (0.2, 0.6))
        self.assertEqual(t0, 180.0)
        self.assertAlmostEqual(t1, 140.0)

    def test_an_edge_unreached_with_the_bridges_closed_is_lost_whole(self):
        forward = piece("forward", 0.0, 1.0, 300.0, 320.0)
        self.assertEqual(exporter.lost_parts(forward, ()), [(0.0, 1.0, 300.0, 320.0)])
        self.assertEqual(exporter.lost_parts(forward, [(0.0, 1.0)]), [])

    def test_lost_length_is_open_minus_closed(self):
        length = 200.0
        open_pieces = [piece("forward", 0.0, 0.55, 400.0, 444.0), piece("reverse", 0.55, 1.0, 408.0, 444.0)]
        closed_pieces = [piece("forward", 0.0, 0.25, 460.0, 480.0)]
        closed_spans = exporter.merge_spans((p.f0, p.f1) for p in closed_pieces)
        lost = [part for p in open_pieces for part in exporter.lost_parts(p, closed_spans)]
        self.assertEqual([(f0, f1) for f0, f1, _, _ in lost], [(0.25, 0.55), (0.55, 1.0)])
        open_m = sum(length * (p.f1 - p.f0) for p in open_pieces)
        closed_m = sum(length * (p.f1 - p.f0) for p in closed_pieces)
        self.assertAlmostEqual(sum(length * (f1 - f0) for f0, f1, _, _ in lost), open_m - closed_m)


class PartitionTests(unittest.TestCase):
    def test_pieces_and_the_road_between_them_fill_the_span(self):
        forward = piece("forward", 0.0, 0.4, 100.0, 140.0)
        reverse = piece("reverse", 0.7, 1.0, 200.0, 230.0)
        parts = exporter.partition_span(0.0, 1.0, [reverse, forward])
        self.assertEqual([(a, b) for a, b, _ in parts], [(0.0, 0.4), (0.4, 0.7), (0.7, 1.0)])
        self.assertEqual([p.direction if p else None for _, _, p in parts], ["forward", None, "reverse"])
        self.assertAlmostEqual(sum(b - a for a, b, _ in parts), 1.0)

    def test_pieces_are_clipped_to_the_in_city_stretch(self):
        forward = piece("forward", 0.0, 0.4, 100.0, 140.0)
        reverse = piece("reverse", 0.4, 1.0, 110.0, 170.0)
        parts = exporter.partition_span(0.25, 0.9, [forward, reverse])
        self.assertEqual([(a, b) for a, b, _ in parts], [(0.25, 0.4), (0.4, 0.9)])
        self.assertAlmostEqual(exporter.time_at(forward, 0.25), 125.0)
        self.assertAlmostEqual(exporter.time_at(reverse, 0.9), 120.0)

    def test_an_unreached_stretch_is_one_part(self):
        self.assertEqual(exporter.partition_span(0.1, 0.6, []), [(0.1, 0.6, None)])

    def test_band_lengths_cut_a_piece_where_time_crosses_a_bound(self):
        self.assertEqual(exporter.band_lengths(100.0, 200.0, 280.0, [0, 240, 480]), [50.0, 50.0])
        self.assertEqual(exporter.band_lengths(100.0, 280.0, 200.0, [0, 240, 480]), [50.0, 50.0])
        self.assertEqual(exporter.band_lengths(90.0, 30.0, 60.0, [0, 60, 120]), [90.0, 0.0])
        bands = exporter.band_lengths(480.0, 0.0, 480.0, [60 * k for k in range(9)])
        self.assertEqual(bands, [60.0] * 8)
        self.assertEqual(exporter.band_lengths(100.0, 100.0, 500.0, [0, 300]), [50.0])  # the rest is past the bounds

    def test_a_piece_without_duration_falls_in_one_band(self):
        self.assertEqual(exporter.band_lengths(5.0, 120.0, 120.0, [0, 120, 240]), [0.0, 5.0])
        self.assertEqual(exporter.band_lengths(5.0, 240.0, 240.0, [0, 120, 240]), [0.0, 5.0])


class TimeCurveTests(unittest.TestCase):
    """Road length by time limit: the curves behind the map's time slider and the report's graphs."""

    def test_a_part_counts_up_to_the_point_where_the_limit_falls(self):
        self.assertEqual(exporter.time_curve([(100.0, 0.0, 60.0)], step=15, budget=60), [0.0, 25.0, 50.0, 75.0, 100.0])
        self.assertEqual(exporter.time_curve([(100.0, 60.0, 0.0)], step=15, budget=60), [0.0, 25.0, 50.0, 75.0, 100.0])
        self.assertEqual(exporter.time_curve([(40.0, 20.0, 40.0)], step=15, budget=60), [0.0, 0.0, 20.0, 40.0, 40.0])

    def test_parts_add_up_and_time_past_the_budget_is_left_out(self):
        curve = exporter.time_curve([(100.0, 0.0, 60.0), (10.0, 15.0, 15.0), (100.0, 30.0, 90.0)], step=15, budget=60)
        self.assertEqual(curve, [0.0, 25.0, 60.0, 110.0, 160.0])

    def test_the_last_step_ends_at_the_budget(self):
        curve = exporter.time_curve([(8.0, 480.0, 480.0), (32.0, 448.0, 480.0)])
        self.assertEqual(len(curve), 480 // exporter.CURVE_STEP_S + 1)
        self.assertEqual((curve[-2], curve[-1]), (17.0, 40.0))
        self.assertEqual(exporter.time_curve([]), [0.0] * len(curve))

    def test_every_recorded_minute_is_a_step(self):
        for seconds in (*exporter.DRIVE_BANDS_S, exporter.STATION_THRESHOLD_S, exporter.BUDGET_S, 60):
            self.assertEqual(seconds % exporter.CURVE_STEP_S, 0)

    def test_a_curve_keeps_its_meters_beside_the_shown_text(self):
        self.assertEqual(exporter.curve_value([0.0, 1609.344, 2689541.8432586803]),
                         {"meters": [0.0, 1609.344, 2689541.843], "shown": ["0.0 mi", "1.0 mi", "1,671.2 mi"]})


class StoredPieceTests(unittest.TestCase):
    def test_fractions_are_whole_steps(self):
        self.assertEqual(exporter.quantize_span(0.0, 1.0), (0, 65535))
        self.assertEqual(exporter.quantize_span(0.25, 0.5), (16384, 32768))

    def test_a_piece_shorter_than_a_step_is_widened_to_one(self):
        self.assertEqual(exporter.quantize_span(0.5, 0.5 + 1e-7), (32768, 32769))
        self.assertEqual(exporter.quantize_span(0.0, 1e-7), (0, 1))
        self.assertEqual(exporter.quantize_span(1.0 - 1e-7, 1.0), (65534, 65535))

    def test_unordered_fractions_stop_the_export(self):
        for f0, f1 in ((0.6, 0.4), (-0.1, 0.5), (0.5, 1.2)):
            with self.subTest(f0=f0, f1=f1), self.assertRaises(exporter.ExportError):
                exporter.quantize_span(f0, f1)

    def test_a_set_is_ordered_by_edge_then_fraction(self):
        parts = [(5, 0.5, 1.0, 160.0, 100.0, 2), (2, 0.0, 1.0, 10.0, 20.5, 0), (5, 0.0, 0.5, 90.0, 160.0, 1),
                 (9, 0.25, 0.75, None, None, None)]
        records, widened = exporter.encode_set("stations", parts, stations=True)
        values = {record["name"]: exporter.unpack(record) for record in records}
        self.assertEqual(list(values), ["stations_edge", "stations_f", "stations_t", "stations_station"])
        self.assertEqual([record["dtype"] for record in records], ["u32", "u16", "u16", "u8"])
        self.assertEqual(values["stations_edge"], [2, 5, 5, 9])
        self.assertEqual(values["stations_f"], [0, 65535, 0, 32768, 32768, 65535, 16384, 49151])
        self.assertEqual(values["stations_t"], [1000, 2050, 9000, 16000, 16000, 10000, 65535, 65535])
        self.assertEqual(values["stations_station"], [0, 1, 2, 255])
        self.assertEqual(widened, 0)
        fractions = values["stations_f"]
        self.assertTrue(all(fractions[i] < fractions[i + 1] for i in range(0, len(fractions), 2)))

    def test_a_set_without_stations_has_three_records(self):
        records, widened = exporter.encode_set("lost", [(1, 0.5, 0.5 + 1e-8, 300.0, 300.0, None)])
        self.assertEqual([record["name"] for record in records], ["lost_edge", "lost_f", "lost_t"])
        self.assertEqual(exporter.unpack(records[1]), [32768, 32769])
        self.assertEqual(widened, 1)


class ShownValueTests(unittest.TestCase):
    def test_lengths_keep_their_meters_beside_the_shown_text(self):
        self.assertEqual(exporter.miles_value(2689541.8432586803),
                         {"meters": 2689541.843, "shown": "1,671.2 mi", "shown_long": "1,671.2 miles"})
        self.assertEqual(exporter.miles_value(4132.4545809117235, 2),
                         {"meters": 4132.455, "shown": "2.57 mi", "shown_long": "2.57 miles"})
        self.assertEqual(exporter.feet_value(122.85613509),
                         {"meters": 122.856, "shown": "403 ft", "shown_long": "403 feet"})

    def test_a_shown_difference_uses_the_shown_numbers(self):
        opened, closed = exporter.miles_value(2689541.8432586803), exporter.miles_value(2432962.1496796804)
        lost = exporter.shown_number(opened["shown"]) - exporter.shown_number(closed["shown"])
        self.assertEqual(lost, Decimal("159.4"))
        value = exporter.miles_value(256579.69357899996, number=f"{lost:,.1f}")
        self.assertEqual((value["shown"], value["shown_long"]), ("159.4 mi", "159.4 miles"))
        self.assertEqual(exporter.shown_number("1,671.2"), Decimal("1671.2"))

    def test_times_and_changes(self):
        self.assertEqual(exporter.time_value(220.57809469348726), {"seconds": 220.578, "shown": "3:41"})
        self.assertEqual(exporter.time_value(275.2659667346185)["shown"], "4:35")
        self.assertEqual(exporter.signed(54.687872041131214, ".1f"), "+54.7")
        self.assertEqual(exporter.signed(-9.539903393662208, ".1f"), "−9.5")
        self.assertEqual(exporter.signed(0, ".1f"), "±0.0")

    def test_snapshot_date(self):
        self.assertEqual(exporter.ap_date(date(2026, 12, 6)), "Dec. 6, 2026")
        self.assertEqual(exporter.ap_date(date(2027, 5, 21)), "May 21, 2027")
        self.assertEqual(exporter.ap_date(date(2027, 9, 1)), "Sept. 1, 2027")


class FileTextTests(unittest.TestCase):
    RECORDS = [{"format": 1, "file": "meta"}, {"name": "credits", "value": {"map": "© OpenStreetMap contributors"}},
               {"name": "labels", "value": [{"name": "Oak Cliff", "kind": "place", "lon": -96.85672, "lat": 32.72406}]}]

    def test_one_record_per_line(self):
        for spaced in (False, True):
            text = exporter.records_text(self.RECORDS, spaced)
            lines = text.split("\n")
            self.assertEqual((lines[0], lines[-2], lines[-1]), ("[", "]", ""))
            self.assertEqual(len(lines), len(self.RECORDS) + 3)
            self.assertNotIn("\r", text)
            self.assertEqual(json.loads(text), self.RECORDS)
            self.assertEqual([json.loads(line.rstrip(",")) for line in lines[1:-2]], self.RECORDS)
        self.assertIn("©", exporter.records_text(self.RECORDS))

    def test_not_a_number_is_refused(self):
        with self.assertRaises(ValueError):
            exporter.records_text([{"name": "x", "value": float("nan")}])

    def test_files_are_written_with_lf_ends_and_no_leftovers(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "data"
            sizes = exporter.write_files(out, {"meta.json": (self.RECORDS, True), "reach.json": (self.RECORDS, False)})
            self.assertEqual(sorted(path.name for path in out.iterdir()), ["meta.json", "reach.json"])
            for name, size in sizes.items():
                raw = (out / name).read_bytes()
                self.assertEqual(len(raw), size)
                self.assertNotIn(b"\r", raw)
                self.assertEqual(json.loads(raw.decode("utf-8")), self.RECORDS)
            self.assertGreater(sizes["meta.json"], sizes["reach.json"])   # meta.json is written with spaces

    def test_saved_rows_are_read_back_only_when_they_are_a_keyed_object(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "stations.json"
            self.assertIsNone(exporter.read_cache(path))
            for text in ("", "{not json", "[1, 2]", '{"rows": []}'):
                path.write_text(text, encoding="utf-8")
                self.assertIsNone(exporter.read_cache(path), text)
            path.write_text('{"key": {"layout": 1}, "rows": [[1, "forward"]]}', encoding="utf-8")
            self.assertEqual(exporter.read_cache(path), {"key": {"layout": 1}, "rows": [[1, "forward"]]})


class ContextGeometryTests(unittest.TestCase):
    def test_rings_are_rounded_closed_and_free_of_repeats(self):
        ring = [[-96.7000001, 32.8], [-96.7, 32.8000004], [-96.69, 32.8], [-96.69, 32.81], [-96.7, 32.8]]
        self.assertEqual(exporter.clean_ring(ring), [[-96.7, 32.8], [-96.69, 32.8], [-96.69, 32.81], [-96.7, 32.8]])
        self.assertIsNone(exporter.clean_ring([[-96.7, 32.8], [-96.700001, 32.8], [-96.7, 32.800001], [-96.7, 32.8]]))

    def test_polygons_keep_holes_and_drop_collapsed_parts(self):
        outer = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]
        hole = [[0.2, 0.2], [0.2, 0.4], [0.4, 0.4], [0.2, 0.2]]
        speck = [[5.0, 5.0], [5.000001, 5.0], [5.0, 5.000001], [5.0, 5.0]]
        text = json.dumps({"type": "MultiPolygon", "coordinates": [[outer, hole, speck], [speck]]})
        self.assertEqual(exporter.clean_polygons(text), [[outer, hole]])
        self.assertEqual(exporter.clean_polygons(json.dumps({"type": "Polygon", "coordinates": [outer]})), [[outer]])
        with self.assertRaises(exporter.ExportError):
            exporter.clean_polygons(json.dumps({"type": "Point", "coordinates": [0, 0]}))

    def test_lines(self):
        text = json.dumps({"type": "LineString", "coordinates": [[0.0, 0.0], [0.000001, 0.0], [1.0, 1.0]]})
        self.assertEqual(exporter.clean_lines(text), [[[0.0, 0.0], [1.0, 1.0]]])
        text = json.dumps({"type": "MultiLineString", "coordinates": [[[0.0, 0.0], [0.000001, 0.0]], [[2, 2], [3, 3]]]})
        self.assertEqual(exporter.clean_lines(text), [[[2, 2], [3, 3]]])


class FigureValueTests(unittest.TestCase):
    FIGURE = {"figure": "05-fire-station-reach",
              "displayed": {"total_in_city": {"value_m": 8416513.03, "shown_mi": "5,229.8"},
                            "length_by_minute": {"rows": [{"value_m": 1.0}, {"value_m": 2.0}]}}}

    def test_a_recorded_value_is_found_by_its_path(self):
        self.assertEqual(exporter.recorded(self.FIGURE, "displayed.total_in_city.shown_mi"), "5,229.8")
        self.assertEqual(exporter.recorded(self.FIGURE, "displayed.length_by_minute.rows.1.value_m"), 2.0)

    def test_a_missing_value_names_the_file_and_the_path(self):
        for path in ("displayed.within_4_min.value_m", "displayed.length_by_minute.rows.2.value_m",
                     "displayed.length_by_minute.rows.first.value_m"):
            with self.subTest(path=path), self.assertRaises(exporter.ExportError) as caught:
                exporter.recorded(self.FIGURE, path)
            self.assertIn("05-fire-station-reach.json", str(caught.exception))
            self.assertIn(path, str(caught.exception))

    def test_checks_keep_both_values_and_report_failures(self):
        checks = exporter.Checks()
        checks.close("reach", 2689541.84, 2689541.8432586803, 0.05)
        checks.same("shown", "1,671.2 mi", "1,671.2 mi")
        self.assertEqual(checks.failures(), [])
        checks.close("trip", 220.7, 220.578, 0.05, "s")
        checks.same("pieces", 31472, 31473)
        failures = checks.failures()
        self.assertEqual(len(failures), 2)
        self.assertIn("220.700 s here, 220.578 s expected", failures[0])
        self.assertIn("31472 here, 31473 expected", failures[1])
        self.assertEqual([ok for ok, *_ in checks.rows], [True, True, False, False])


class FigureLogicTests(unittest.TestCase):
    """The exporter repeats parameters and SQL of figures 04 to 06 so that the map shows the
    figures' numbers; these tests fail when one side changes without the other."""

    def test_figure_04_start_and_city_split(self):
        figure = figure_script("04-drive-time")
        self.assertEqual((exporter.ORIGIN_PLACE, exporter.ORIGIN_SNAP_M, exporter.BUDGET_S, exporter.CITY_WIKIDATA),
                         (figure.ORIGIN_PLACE, figure.SNAP_M, figure.BUDGET_S, figure.CITY_WIKIDATA))
        self.assertEqual(exporter.DRIVE_BANDS_S, tuple(to_s for _band, _from_s, to_s in figure.BANDS))
        self.assertEqual(squeeze(exporter.Q_ORIGIN), squeeze(figure.Q_ORIGIN))
        self.assertEqual(squeeze(exporter.Q_CITY_SPLIT), squeeze(figure.Q_CITY_SPLIT))
        # the exporter's snap query also returns the place's own position
        self.assertEqual(squeeze(exporter.Q_SNAP).replace(", ST_X(p.geom), ST_Y(p.geom)", ""),
                         squeeze(figure.Q_SNAP))

    def test_figure_05_stations_and_in_city_intervals(self):
        figure = figure_script("05-fire-station-reach")
        self.assertEqual((exporter.BUDGET_S, exporter.STATION_THRESHOLD_S, exporter.STATION_SNAP_M,
                          exporter.CITY_WIKIDATA, exporter.PIECE_COLUMNS),
                         (figure.BUDGET_S, figure.THRESHOLD_S, figure.SNAP_MAX_M, figure.CITY_WIKIDATA,
                          figure.PIECE_COLUMNS))
        for name in ("CITY_SQL", "EDGES_IN_CITY_SQL", "EDGE_INTERVALS_SQL", "INTERVAL_CHECK_SQL"):
            with self.subTest(sql=name):
                self.assertEqual(squeeze(getattr(exporter, name)), squeeze(getattr(figure, name)))
        # the same station list, without the address column the map never reads
        self.assertEqual(squeeze(exporter.STATIONS_SQL),
                         squeeze(figure.STATIONS_SQL).replace("s.address, ", "").replace("f.address, ", ""))
        self.assertNotIn("address", exporter.STATIONS_SQL + exporter.Q_STATIONS)
        call = "routing.reachable_edges(ARRAY(SELECT vid FROM st WHERE vid IS NOT NULL ORDER BY vid), 480)"
        self.assertIn(call, squeeze(exporter.Q_STATION_REACH))
        self.assertIn(call, squeeze(figure.REACH_SQL))
        self.assertEqual(squeeze(exporter.Q_SNAP_MEDIAN), squeeze(figure.SQL["snap_median_m"]))
        self.assertEqual(squeeze(exporter.Q_CITY_TOTAL), squeeze(figure.SQL["total_in_city_m"]))
        self.assertEqual(squeeze(exporter.Q_CLOSED_LANES), squeeze(figure.SQL["closed_both_ways"]))

    def test_figure_06_scenario(self):
        figure = figure_script("06-bridge-closure")
        self.assertEqual((exporter.CLOSED_IDS, exporter.START_PLACE, exporter.END_PLACE, exporter.TRIP_SNAP_M,
                          exporter.BUDGET_S, exporter.CORRIDOR_REF, exporter.CROSSING_RADIUS_M, exporter.RIVER),
                         (figure.CLOSED_IDS, figure.START_PLACE, figure.END_PLACE, figure.SNAP_M,
                          figure.BUDGET_S, figure.CORRIDOR_REF, figure.CROSSING_RADIUS_M, figure.RIVER))
        for name in ("Q_PLACE", "Q_VERTEX", "Q_SUMMARY", "Q_COSTS", "Q_CODES", "Q_STATE", "Q_UPDATE", "Q_REBUILD",
                     "Q_CROSSINGS"):
            with self.subTest(sql=name):
                self.assertEqual(squeeze(getattr(exporter, name)), squeeze(getattr(figure, name)))
        # the river-bank split is a local of the figure's main()
        source = squeeze((FIGURES / "06-bridge-closure.py").read_text(encoding="utf-8"))
        self.assertIn(squeeze(exporter.Q_BANK), source)

    def test_figure_06_interval_arithmetic_and_labels(self):
        figure = figure_script("06-bridge-closure")
        spans = [[0.0, 0.4], [0.5, 1.0]]
        for cut in ([], [[0.0, 1.0]], [[0.1, 0.2], [0.35, 0.6]], [[0.0, 0.4 - 1e-12]], [[0.4, 0.5]], [[0.9, 1.0]]):
            with self.subTest(cut=cut):
                self.assertEqual(exporter.interval_difference(spans, cut),
                                 [tuple(span) for span in figure.subtract(spans, cut)])
        pieces = [[0.5, 1.0], [0.0, 0.5], [0.2, 0.3], [0.75, 0.8]]
        self.assertEqual(exporter.merge_spans(pieces), [tuple(span) for span in figure.merge(pieces)])
        for ref in ("I 35E", "I 635", "US 67", "TX 121", "Loop 12", "I 35E Express"):
            self.assertEqual(exporter.ref_label(ref), figure.ref_label(ref))
        self.assertEqual(exporter.signed(-9.54, ".1f"), figure.signed(-9.54, ".1f"))
        self.assertEqual(exporter.MIN_SPAN, 1e-9)


if __name__ == "__main__":
    unittest.main()
