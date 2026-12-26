# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Fire-station GeoJSON parsing for tools/load_fire_stations.py (no database needed)."""
import unittest

from tools import load_fire_stations as stations


def feature(objectid="600235", station="44", geometry=None, **extra):
    properties = {"objectid": objectid, "station_num": station, "add_fullname": "2025 LAGOW ST",
                  "zip5": "75223", "date_modified": "2021-08-03T05:00:00.000Z", **extra}
    return {"type": "Feature", "properties": properties,
            "geometry": geometry or {"type": "Point", "coordinates": [-96.7517934, 32.7759359]}}


class ParseStationsTests(unittest.TestCase):
    def test_maps_the_city_fields(self):
        rows = stations.parse_stations({"type": "FeatureCollection", "features": [feature(), feature("600236", "TR")]})
        self.assertEqual([r["station_num"] for r in rows], ["44", "TR"])
        self.assertEqual(rows[0]["objectid"], 600235)
        self.assertEqual(rows[0]["address"], "2025 LAGOW ST")
        self.assertAlmostEqual(rows[0]["lon"], -96.7517934)
        self.assertAlmostEqual(rows[0]["lat"], 32.7759359)

    def test_rejects_non_points_missing_numbers_and_duplicates(self):
        line = {"type": "LineString", "coordinates": [[-96.7, 32.7], [-96.8, 32.8]]}
        for features in ([feature(geometry=line)], [feature(station=" ")], [feature(), feature()], []):
            with self.subTest(features=features), self.assertRaises(ValueError):
                stations.parse_stations({"type": "FeatureCollection", "features": features})

    def test_rejects_other_documents_and_bad_coordinates(self):
        with self.assertRaises(ValueError):
            stations.parse_stations({"type": "Feature"})
        with self.assertRaises(ValueError):
            stations.parse_stations({"type": "FeatureCollection",
                                     "features": [feature(geometry={"type": "Point", "coordinates": [196.1, 32.7]})]})


if __name__ == "__main__":
    unittest.main()
