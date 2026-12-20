"""Проверки синхронизации без внешних запросов и записи в MongoDB."""
import csv
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import orbital_sync as sync

NOW = 1704110400
MODEL = dict(OBJECT_NAME='TEST', OBJECT_ID='2024-001A', NORAD_CAT_ID='12345',
             EPOCH='2024-01-01T00:00:00.000000', INCLINATION='52.3',
             RA_OF_ASC_NODE='16', ECCENTRICITY='.0008', ARG_OF_PERICENTER='45',
             MEAN_ANOMALY='30', MEAN_MOTION='15.0', BSTAR='.0001',
             MEAN_MOTION_DOT='0', MEAN_MOTION_DDOT='0', EPHEMERIS_TYPE='0',
             ELEMENT_SET_NO='999', REV_AT_EPOCH='1', CLASSIFICATION_TYPE='U')


def feed(rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=MODEL)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(MODEL, NORAD_CAT_ID=str(i)) for i in range(1000, 2000)]
        self.first = sync.Generation(self.rows, 'test')
        self.manager = sync.Synchronizer(self.first, NOW-sync.INTERVAL)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for override in (patch.object(sync, 'CACHE', Path(directory.name)/'catalog.json'),
                         patch.object(sync.time, 'time', return_value=NOW),
                         patch.dict(sync.os.environ, {'MONGODB_URI': ''})):
            override.start()
            self.addCleanup(override.stop)

    def test_schedule_and_restart(self):
        rows = self.rows[1:]+[MODEL]
        rows[0] = dict(rows[0], MEAN_ANOMALY='44')
        rows[1] = dict(rows[1], EPOCH='2023-12-30T00:00:00.000000')
        def fetch():
            self.assertIs(self.manager.current, self.first)
            self.manager.stop.set()
            return feed(rows)
        with patch.object(sync, 'download', side_effect=fetch) as download:
            self.manager.run()
            download.assert_called_once()
        self.assertNotEqual(self.first.version, self.manager.current.version)
        self.assertEqual(self.manager.status['counts'], dict(added=1, updated=1, inactive=1, retained=1))
        self.assertIn(1000, self.first.catalog.sats)
        self.assertNotIn(1000, self.manager.current.catalog.sats)
        self.assertEqual(self.manager.current.rows[1]['EPOCH'], MODEL['EPOCH'])
        restored = sync.Synchronizer.startup()
        self.assertEqual(restored.status['next'], NOW+21600)
        self.assertEqual(restored.current.version, self.manager.current.version)
        self.assertEqual(restored.status['counts'], self.manager.status['counts'])

    def test_bad_source_retains_last_good_snapshot(self):
        self.manager.cache()
        saved = sync.CACHE.read_bytes()
        for result in [TimeoutError(), '<html>error</html>', feed(self.rows[:-1]),
                       feed([dict(r, BSTAR='NaN') for r in self.rows]),
                       feed([dict(r, EPOCH='2023-01-01T00:00:00.000000') for r in self.rows])]:
            with patch.object(sync, 'download', side_effect=[result]), patch.object(sync, 'persist') as db:
                self.manager.refresh()
                db.assert_not_called()
            self.assertEqual(self.manager.status['state'], 'error')
            self.assertEqual(self.manager.status['last'], NOW-sync.INTERVAL)
            self.assertEqual(self.manager.status['next'], NOW+21600)
            self.assertIs(self.manager.current, self.first)
            self.assertEqual(saved, sync.CACHE.read_bytes())

    def test_write_failure_and_recovery(self):
        with patch.object(sync, 'download', return_value=feed(self.rows)) as download:
            with patch.object(sync, 'persist', side_effect=RuntimeError()):
                self.manager.refresh()
            self.assertIs(self.manager.current, self.first)
            self.assertEqual(self.manager.status['state'], 'error')
            self.manager.refresh()
            self.assertEqual(self.manager.status['state'], 'ok')
            download.assert_called_once()
            self.assertEqual(self.manager.status['counts']['updated'], 0)

    def test_concurrent_refresh_is_skipped(self):
        with self.manager.lock, patch.object(sync, 'download') as download:
            self.manager.refresh()
            download.assert_not_called()


if __name__ == '__main__':
    unittest.main()
