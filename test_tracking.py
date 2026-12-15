"""Автономная проверка геометрии, включая область на линии смены дат."""
import unittest
from datetime import datetime, timezone

import numpy as np
from skyfield.api import wgs84

from tracking import Catalog, intervals, unit


class TrackingTest(unittest.TestCase):
    def passes(self, points, vertices):
        track = unit(*np.array(points).T)
        return list(intervals(track[None], vertices))

    def test_short_pass(self):
        region = [(-.1,-1),(.1,-1),(.1,1),(-.1,1)]
        for polygon in (region, region[::-1]):
            [(sid, start, end)] = self.passes([(-.5,0),(.5,0)], polygon)
            self.assertEqual(sid, 0)
            self.assertAlmostEqual(start, .4, places=4)
            self.assertAlmostEqual(end, .6, places=4)

    def test_antimeridian(self):
        region = [(179,-1),(-179,-1),(-179,1),(179,1)]
        self.assertEqual(self.passes([(179.5,0),(-179.5,0)], region), [(0,0,1)])
        self.assertFalse(self.passes([(0,0),(1,0)], region))

    def test_polar_region(self):
        region = [(-120,80),(0,80),(120,80)]
        self.assertEqual(self.passes([(0,89),(180,89)], region), [(0,0,1)])

    def test_concave(self):
        region = [(-.4,-1),(.4,-1),(.4,1),(.2,1),(.2,-.5),(-.2,-.5),(-.2,1),(-.4,1)]
        self.assertEqual(len(self.passes([(-.5,0),(.5,0)], region)), 2)

    def test_invalid_samples(self):
        region = [(-1,-1),(1,-1),(1,1),(-1,1)]
        self.assertFalse(self.passes([(0,0),(np.nan,np.nan)], region))

    def test_full_path_when_window_starts_and_ends_inside(self):
        class Linear:
            def positions(self, seconds, sid):
                lon = (np.array(seconds)-1000)*.05
                return np.stack((lon, lon*0), axis=-1)[None]
        area = [(-1,-1),(1,-1),(1,1),(-1,1)]
        path = Catalog.pass_track(Linear(), 1, area, 995, 1005, 995, 1005)
        self.assertAlmostEqual(path['entry'], 980, places=4)
        self.assertAlmostEqual(path['exit'], 1020, places=4)
        self.assertEqual(path['before'][-1], path['track'][0])
        self.assertEqual(path['after'][0], path['track'][-1])
        self.assertFalse(path['openLeft'] or path['openRight'])

    def test_selected_segment_in_concave_region(self):
        class Linear:
            def positions(self, seconds, sid):
                lon = (np.array(seconds)-1000)*.05
                return np.stack((lon, lon*0), axis=-1)[None]
        region = [(-.4,-1),(.4,-1),(.4,1),(.2,1),(.2,-.5),(-.2,-.5),(-.2,1),(-.4,1)]
        path = Catalog.pass_track(Linear(), 1, region, 1004, 1008, 990, 1010)
        self.assertAlmostEqual(path['entry'], 1004, places=4)
        self.assertAlmostEqual(path['exit'], 1008, places=4)
        self.assertFalse(path['before'] or path['after'])

    def test_forecast_skips_current_and_keeps_reentry(self):
        class Crossing:
            meta = [[1], [2]]
            def positions(self, seconds):
                states = np.zeros((2, len(seconds), 4))
                states[:, :, 2:] = [430, 7.6]
                # Первый аппарат уже внутри, второй выходит и возвращается.
                states[1, 1:4, 0] = 2
                states[1, 5:, 0] = -2
                return states
        region = [(-1,-1),(1,-1),(1,1),(-1,1)]
        rows = Catalog.predict(Crossing(), region, 1000, 5)
        self.assertEqual(len(rows), 1)
        sid, enter, leave, _, _, line = rows[0]
        self.assertEqual(sid, 2)
        self.assertTrue(1000 < enter < leave)
        self.assertAlmostEqual(line[0][0], 1, places=3)
        self.assertAlmostEqual(line[-1][0], -1, places=3)

    def test_positions(self):
        # Синтетическая низкая орбита для сравнения с эталонным расчётом Skyfield.
        model = dict(OBJECT_NAME='TEST', OBJECT_ID='2024-001A', NORAD_CAT_ID='12345',
                     EPOCH='2024-01-01T00:00:00.000000', INCLINATION='52.3',
                     RA_OF_ASC_NODE='16', ECCENTRICITY='.0008', ARG_OF_PERICENTER='45',
                     MEAN_ANOMALY='30', MEAN_MOTION='15.0', BSTAR='.0001',
                     MEAN_MOTION_DOT='0', MEAN_MOTION_DDOT='0', EPHEMERIS_TYPE='0',
                     ELEMENT_SET_NO='999', REV_AT_EPOCH='1', CLASSIFICATION_TYPE='U')
        cat = Catalog([model])
        t = datetime(2024, 1, 1, 12, tzinfo=timezone.utc)
        state = cat.sats[12345].at(cat.ts.from_datetime(t))
        geo = wgs84.geographic_position_of(state)
        ref = [geo.longitude.degrees, geo.latitude.degrees, geo.elevation.km, state.speed().km_per_s]
        np.testing.assert_allclose(cat.positions([t.timestamp()])[0, 0], ref, atol=1e-6, rtol=0)


if __name__ == '__main__':
    unittest.main()
