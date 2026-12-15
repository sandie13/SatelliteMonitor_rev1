"""Проверки кодирования истории и ротации без доступа к рабочей базе."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from datetime import datetime, timezone

import numpy as np
from pymongo.errors import DuplicateKeyError, OperationFailure

from position_history import Recorder, measurements, samples, oldest_batch, HIGH


class Cursor(list):
    def sort(self, *args):
        return self

    def limit(self, n):
        return self[:n]

    def batch_size(self, n):
        return self


def generation():
    meta = [[i] for i in [*range(1, 2001), 50825]]
    values = np.tile([33., 55., 400., 7.5], (len(meta), 1, 1))
    values[-1] = [-87.12345, 37.9754, 402.443, 7.6743]
    values[0] = np.nan
    return SimpleNamespace(version='test', catalog=SimpleNamespace(meta=meta, positions=lambda seconds: values))


class HistoryTest(unittest.TestCase):
    def test_roundtrip(self):
        frame = measurements(generation(), 1000)
        self.assertEqual(frame['count'], 2000)
        self.assertEqual(frame['missing'], [1])
        collection = Mock()
        collection.find.return_value = Cursor([frame])
        self.assertEqual(list(samples(collection, 50825, 0, 1000)),
                         [[1000, 402.443, 7.6743, -87.12345, 37.9754]])
        self.assertFalse(list(samples(collection, 1, 0, 1000)))

    def test_oldest_first(self):
        db = Mock()
        db.position_frames.find_one.return_value = {'_id': 100}
        db.positions.find.return_value = Cursor([{'_id': 10}, {'_id': 11}])
        db.positions.delete_many.return_value.deleted_count = 2
        self.assertEqual(oldest_batch(db, 1000), 2)
        db.positions.find.assert_called_with({'timestamp': {'$lt': datetime.fromtimestamp(100, timezone.utc)}}, {'_id': 1})
        db.positions.delete_many.assert_called_once_with({'_id': {'$in': [10, 11]}})
        db.position_frames.delete_many.assert_not_called()
        db.positions.find.return_value = Cursor()
        db.positions.find_one.return_value = None
        db.position_frames.find.return_value = Cursor([{'_id': 100, 'count': 16958}])
        db.position_frames.delete_many.return_value.deleted_count = 1
        self.assertEqual(oldest_batch(db, 1000), 16958)
        db.position_frames.delete_many.assert_called_once_with({'_id': {'$in': [100]}})
        db.satellites.delete_many.assert_not_called()

    def setUp(self):
        self.db = Mock()
        self.writer = Recorder(Mock(current=generation()), lambda: SimpleNamespace(satellite_monitor=self.db))
        self.db.command.return_value = dict(dataSize=HIGH-1, indexSize=0)

    @patch('position_history.oldest_batch', return_value=2000)
    def test_limit(self, trim):
        self.writer.record(1000)
        trim.assert_not_called()
        self.db.command.return_value['indexSize'] = 1
        self.writer.record(1060)
        trim.assert_called_once_with(self.db, 1060)
        self.assertEqual(self.writer.status['removed'], 2000)

    @patch('position_history.oldest_batch', return_value=1000)
    def test_quota_only(self, trim):
        insert = self.db.position_frames.insert_one
        insert.side_effect = [OperationFailure('not authorized'), OperationFailure('over your space quota'), Mock()]
        with self.assertRaises(OperationFailure):
            self.writer.record(1000)
        trim.assert_not_called()
        self.writer.record(1010)
        trim.assert_called_once()
        self.assertEqual(self.writer.status['total'], 2000)

    @patch.dict('os.environ', {'MONGODB_URI': 'test'})
    @patch('dashboard.history_client')
    def test_history_partial_failure_and_cache(self, make_client):
        from dashboard import read_history
        import time
        now = int(time.time()) - 1
        db = make_client.return_value.satellite_monitor
        frame = measurements(generation(), now)
        db.position_frames.find.return_value = Cursor([frame])
        db.positions.find.side_effect = OperationFailure('legacy')
        result = read_history(50825, 1, True, self.writer)
        self.assertEqual(result['warnings'], ['positions'])
        self.assertEqual(result['count'], 1)
        self.writer.recent.append(frame)
        db.position_frames.find.side_effect = OperationFailure('offline')
        result = read_history(50825, 1, True, self.writer)
        self.assertEqual(result['cached'], 1)
        self.assertEqual(result['rows'][0][1], 402.443)

    @patch.dict('os.environ', {'MONGODB_URI': 'test'})
    @patch('dashboard.history_client')
    def test_history_retries_connection(self, make_client):
        from dashboard import read_history
        from pymongo.errors import AutoReconnect
        db = make_client.return_value.satellite_monitor
        db.position_frames.find.side_effect = [AutoReconnect(), Cursor()]
        db.positions.find.return_value = Mock()
        db.positions.find.return_value.sort.return_value = []
        result = read_history(50825, 1, True, self.writer)
        self.assertEqual(result['warnings'], [])
        self.assertEqual(result['count'], 0)
        self.assertEqual(db.position_frames.find.call_count, 2)

    @patch.dict('os.environ', {'MONGODB_URI': 'test'})
    @patch('dashboard.history_client')
    def test_all_history_includes_old_data_and_separates_sessions(self, make_client):
        from dashboard import read_history
        import time
        now = int(time.time()) - 1
        db = make_client.return_value.satellite_monitor
        db.position_frames.find.return_value = Cursor([measurements(generation(), now)])
        start = now - 12*86400
        db.positions.find.return_value.sort.return_value = [
            dict(timestamp=datetime.fromtimestamp(start+i*10, timezone.utc),
                 altitude_km=400, speed_km_s=7.6) for i in range(5001)]
        result = read_history(50825, None, True, self.writer)
        self.assertEqual(result['series'], [[0, 5001], [5001, 5002]])
        self.assertEqual(result['count'], 5002)
        self.assertEqual(result['rows'][0][0], start)
        self.assertEqual(result['end'], now)
        self.assertEqual(db.positions.find.call_args.args[0]['satellite_id'], 50825)

    def test_duplicate(self):
        self.db.position_frames.insert_one.side_effect = DuplicateKeyError('duplicate')
        self.db.position_frames.find_one.return_value = {'count': 2000, 'missing': [1]}
        self.writer.record(1000)
        self.assertEqual(self.writer.status['total'], 0)
