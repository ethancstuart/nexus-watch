"""Public geographic coverage must never depend on an owner's watch point."""
from datetime import datetime, timezone
import json
import unittest
from urllib.parse import parse_qs, urlsplit

from api._live.adapters import usgs

AT = '2026-11-30T13:30:41Z'
END_MS = int(datetime(2026, 11, 30, 13, 30, 41, tzinfo=timezone.utc).timestamp() * 1000)


def feature(id, lon, lat, mag, time=END_MS - 3600000):
    return {'type': 'Feature', 'id': id, 'properties': {
        'mag': mag, 'time': time, 'updated': time, 'magType': 'ml',
        'place': 'Issuer place', 'title': 'Issuer title', 'type': 'earthquake',
        'url': 'https://earthquake.usgs.gov/earthquakes/eventpage/' + id,
    }, 'geometry': {'type': 'Point', 'coordinates': [lon, lat, 5]}}


def parse(features):
    raw = json.dumps({'type': 'FeatureCollection', 'features': features}).encode()
    return usgs.parse(raw, AT)


class UsgsTests(unittest.TestCase):
    def test_california_wide_and_worldwide_magnitude_boundaries(self):
        rows = parse([
            feature('north-ca', -123, 41, 2.5), feature('central-ca', -120, 37, 2.5),
            feature('south-ca', -116, 33, 2.5), feature('ca-small', -120, 37, 2.49),
            feature('world-threshold', 140, 35, 4.5), feature('world-small', 140, 35, 4.49),
            feature('world-large', -70, -30, 6),
        ])
        self.assertEqual({r['issuer_id'] for r in rows}, {'north-ca', 'central-ca', 'south-ca', 'world-threshold', 'world-large'})
        ca = next(r for r in rows if r['issuer_id'] == 'north-ca')
        self.assertEqual(ca['rule_sets'], ['california_bbox_m2.5'])
        self.assertEqual(ca['watch_keys'], ['region:california', 'topic:earth-wellbeing'])
        world = next(r for r in rows if r['issuer_id'] == 'world-threshold')
        self.assertEqual(world['rule_sets'], ['world_m4.5'])
        for row in rows:
            self.assertNotIn('distance_km', row)
            self.assertNotIn('distance_basis', row)
            self.assertEqual(row['watch_hits'], [])
            self.assertFalse('south bay' in json.dumps(row).lower())
            self.assertFalse('manhattan beach' in json.dumps(row).lower())

    def test_bounding_region_is_inclusive_without_a_point_or_radius(self):
        rows = parse([
            feature('sw', -124.5, 32.5, 2.5), feature('ne', -114, 42, 2.5),
            feature('west', -124.501, 37, 2.5), feature('east', -113.999, 37, 2.5),
            feature('south', -120, 32.499, 2.5), feature('north', -120, 42.001, 2.5),
        ])
        self.assertEqual({r['issuer_id'] for r in rows}, {'sw', 'ne'})

    def test_seven_day_window_preserves_issuer_times(self):
        rows = parse([
            feature('at-start', 140, 35, 4.5, END_MS - 7 * 86400000),
            feature('too-old', 140, 35, 4.5, END_MS - 7 * 86400000 - 1),
            feature('at-end', 140, 35, 4.5, END_MS),
            feature('future', 140, 35, 4.5, END_MS + 1),
        ])
        self.assertEqual({r['issuer_id'] for r in rows}, {'at-start', 'at-end'})
        last = next(r for r in rows if r['issuer_id'] == 'at-end')
        self.assertEqual(last['issuer_time_ms'], END_MS)
        self.assertIn(str(END_MS), last['time']['text'])

    def test_request_fetches_worldwide_catalogue_without_user_location(self):
        url = usgs.query_url(datetime(2026, 11, 30, 13, 30, 41, tzinfo=timezone.utc))
        self.assertEqual(parse_qs(urlsplit(url).query), {
            'format': ['geojson'], 'starttime': ['2026-11-23T13:30:41'],
            'minmagnitude': ['2.5'], 'orderby': ['time'],
        })
