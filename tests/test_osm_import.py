# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Mapping rules of the OpenStreetMap importer, on small synthetic OSM records."""

import unittest

from tools import import_osm_roads as osm


def way(way_id, nodes, **tags):
    return {"type": "way", "id": way_id, "nodes": nodes, "tags": {"highway": "residential", **tags}}


class MaxspeedTests(unittest.TestCase):
    def test_units(self):
        self.assertAlmostEqual(osm.parse_maxspeed("35 mph"), 35 * 1.609344)
        self.assertAlmostEqual(osm.parse_maxspeed("35mph"), 35 * 1.609344)
        self.assertEqual(osm.parse_maxspeed("50"), 50)  # OSM default unit is km/h
        self.assertEqual(osm.parse_maxspeed("50 km/h"), 50)

    def test_ambiguous_values_are_not_guessed(self):
        for value in (None, "", "none", "signals", "30 mph;40 mph", "US:urban", "0", "-5", "999"):
            self.assertIsNone(osm.parse_maxspeed(value), value)

    def test_bare_numbers_follow_the_chosen_unit(self):
        self.assertAlmostEqual(osm.parse_maxspeed("75", bare_unit="mph"), 75 * 1.609344)
        self.assertEqual(osm.parse_maxspeed("75 km/h", bare_unit="mph"), 75)
        speed, note = osm.posted_speed({"highway": "motorway", "maxspeed": "75"}, "mph")
        self.assertAlmostEqual(speed, 75 * 1.609344)
        self.assertEqual(note, "bare number read as mph")
        self.assertEqual(osm.posted_speed({"highway": "motorway", "maxspeed": "75 mph"}, "mph")[1], "")

    def test_implausible_posted_values_on_major_roads_are_replaced(self):
        self.assertEqual(osm.posted_speed({"highway": "secondary", "maxspeed": "5 mph"}),
                         (None, "implausible posted value replaced"))
        # Slow limits on local streets are plausible (campuses, parks) and kept.
        self.assertAlmostEqual(osm.posted_speed({"highway": "residential", "maxspeed": "5 mph"})[0],
                               5 * 1.609344)
        self.assertAlmostEqual(osm.posted_speed({"highway": "secondary", "maxspeed": "10 mph"})[0],
                               10 * 1.609344)
        self.assertEqual(osm.posted_speed({"highway": "primary", "maxspeed": "fast"}),
                         (None, "unparseable maxspeed"))


class DirectionTests(unittest.TestCase):
    def test_explicit_tags(self):
        self.assertEqual(osm.one_way_code({"oneway": "yes"})[0], "FT")
        self.assertEqual(osm.one_way_code({"oneway": "-1"})[0], "TF")
        self.assertEqual(osm.one_way_code({"oneway": "no", "highway": "motorway"})[0], "B")
        self.assertEqual(osm.one_way_code({"oneway": "reversible"})[0], "N")

    def test_implied_and_default(self):
        self.assertEqual(osm.one_way_code({"junction": "roundabout"}), ("FT", "implied by roundabout"))
        self.assertEqual(osm.one_way_code({"highway": "motorway"}), ("FT", "implied by motorway"))
        self.assertEqual(osm.one_way_code({"highway": "motorway_link"}), ("B", "untagged two-way"))
        self.assertEqual(osm.one_way_code({"oneway": "maybe"}), ("B", "unrecognized oneway value"))


class AccessTests(unittest.TestCase):
    def test_hierarchy(self):
        self.assertTrue(osm.car_access({}))
        self.assertFalse(osm.car_access({"access": "private"}))
        self.assertTrue(osm.car_access({"access": "no", "motor_vehicle": "yes"}))
        self.assertFalse(osm.car_access({"motor_vehicle": "no", "access": "yes"}))
        self.assertTrue(osm.car_access({"access": "destination"}))


class SplittingTests(unittest.TestCase):
    def test_split_only_at_shared_nodes(self):
        ways = {1: [10, 11, 12, 13], 2: [20, 12, 21]}
        points = osm.split_points(ways)
        self.assertEqual(osm.split_way(ways[1], points), [[10, 11, 12], [12, 13]])
        self.assertEqual(osm.split_way(ways[2], points), [[20, 12], [12, 21]])

    def test_crossing_without_shared_node_is_not_a_junction(self):
        # A bridge (way 2) passes over way 1 without sharing a node.
        ways = {1: [10, 11, 12], 2: [20, 21, 22]}
        points = osm.split_points(ways)
        self.assertEqual(osm.split_way(ways[1], points), [[10, 11, 12]])
        self.assertEqual(osm.split_way(ways[2], points), [[20, 21, 22]])

    def test_closed_ways_get_distinct_endpoints(self):
        ring = [1, 2, 3, 4, 1]
        pieces = osm.split_way(ring, osm.split_points({7: ring}))
        self.assertEqual(pieces, [[1, 2, 3], [3, 4, 1]])
        self.assertTrue(all(piece[0] != piece[-1] for piece in pieces))

    def test_revisited_node_splits_and_repeats_are_removed(self):
        lollipop = [1, 2, 3, 4, 2, 5]
        pieces = osm.split_way(lollipop, osm.split_points({7: lollipop}))
        self.assertEqual(pieces, [[1, 2], [2, 3, 4], [4, 2], [2, 5]])
        self.assertEqual(osm.split_way([1, 1, 2, 2, 3], {1, 3}), [[1, 2, 3]])


class SegmentTests(unittest.TestCase):
    def setUp(self):
        self.nodes = {i: (-96.80 + i * 1e-3, 32.78) for i in range(1, 7)}
        self.nodes[9] = (-96.799, 32.781)

    def test_build_segments_ids_speeds_and_exclusions(self):
        ways = {
            100: way(100, [1, 2, 3], maxspeed="35 mph", oneway="yes"),
            200: way(200, [2, 9]),
            300: way(300, [4, 5], access="private"),
            400: way(400, [5, 6], highway="footway"),
        }
        segments, defaults, stats, included, _ = osm.build_segments(self.nodes, ways)
        by_id = {s["id"]: s for s in segments}
        self.assertEqual(sorted(by_id), [100001, 100002, 200001])
        self.assertEqual(by_id[100001]["one_way"], "FT")
        self.assertAlmostEqual(by_id[100001]["speed_kph"], 35 * 1.609344)
        self.assertEqual(by_id[100001]["speed_source"], "posted maxspeed")
        # Too few tagged residential ways for a class median: Texas urban default.
        self.assertEqual(by_id[200001]["speed_source"], "Texas urban prima facie")
        self.assertAlmostEqual(by_id[200001]["speed_kph"], 30 * 1.609344)
        self.assertEqual(stats["excluded: no car access"], 1)
        self.assertEqual(stats["excluded: not a drive class"], 1)
        self.assertTrue(by_id[100001]["wkt"].startswith("SRID=4326;LINESTRING("))

    def test_class_median_needs_enough_tagged_ways(self):
        samples = {"primary": [(40 * 1.609344, 100.0)] * 30 + [(50 * 1.609344, 10.0)] * 5}
        defaults = osm.class_speed_defaults(samples)
        self.assertEqual(defaults["primary"]["mph"], 40)
        self.assertEqual(defaults["primary"]["source"], "class median")
        self.assertEqual(defaults["secondary"]["source"], "Texas urban prima facie")

    def test_untagged_ramps_use_the_fixed_ramp_speed(self):
        samples = {"motorway_link": [(65 * 1.609344, 100.0)] * 40}
        ramp = osm.class_speed_defaults(samples)["motorway_link"]
        self.assertEqual((ramp["mph"], ramp["source"], ramp["tagged_ways"]), (45, "ramp default", 40))

    def test_speed_notes_reach_segments(self):
        ways = {500: way(500, [1, 2], highway="secondary", maxspeed="5 mph"),
                600: way(600, [3, 4], highway="motorway", maxspeed="75", oneway="yes")}
        segments, _, stats, _, _ = osm.build_segments(self.nodes, ways, bare_unit="mph")
        by_id = {s["id"]: s for s in segments}
        self.assertEqual(by_id[500001]["speed_note"], "implausible posted value replaced")
        self.assertEqual(by_id[500001]["speed_source"], "Texas urban prima facie")
        self.assertEqual(by_id[600001]["speed_note"], "bare number read as mph")
        self.assertAlmostEqual(by_id[600001]["speed_kph"], 75 * 1.609344)
        self.assertEqual(stats["speed: implausible posted value replaced"], 1)


if __name__ == "__main__":
    unittest.main()
