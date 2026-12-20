"""Один атомарный снимок всех корректных позиций каждые 10 секунд."""
from collections import deque
import os
import time
import zlib
from datetime import datetime, timezone
from threading import Thread

import numpy as np
from pymongo.errors import DuplicateKeyError, OperationFailure

INTERVAL = 10
QUOTA = 512_000_000
HIGH = QUOTA * 96 // 100
BLOCKS = 128
# NORAD и четыре целых значения: долгота, широта, высота, скорость.
SCALE = np.array([100000, 100000, 1000, 100000])


def measurements(generation, second):
    catalog = generation.catalog
    pos = catalog.positions([second])[:, 0]
    ids = np.array([m[0] for m in catalog.meta], dtype=np.int64)
    scaled = np.rint(pos*SCALE)
    valid = (np.isfinite(pos).all(axis=1) & (pos[:, 2] > 0) & (pos[:, 3] > 0)
             & (np.abs(pos[:, 0]) <= 180) & (np.abs(pos[:, 1]) <= 90)
             & (np.abs(scaled) <= 2147483647).all(axis=1))
    if not valid.any():
        raise ValueError('Нет корректных позиций')
    data = np.column_stack((ids[valid], scaled[valid])).astype('<i4')
    blocks = {}
    buckets = data[:, 0] % BLOCKS
    for i in np.unique(buckets):
        # Побайтовое чередование улучшает сжатие старших байтов.
        chunk = data[buckets == i].view('u1').T.copy()
        blocks[str(i)] = zlib.compress(chunk.tobytes(), 1)
    return dict(_id=second, timestamp=datetime.fromtimestamp(second, timezone.utc),
                version=generation.version, count=len(data), blocks=blocks,
                missing=ids[~valid].tolist())


def samples(collection, sid, start, end):
    key = str(sid % BLOCKS)
    cursor = collection.find({'_id': {'$gte': start, '$lte': end}},
                             {'blocks.'+key: 1}).sort('_id', 1).batch_size(1024)
    yield from unpack_frames(cursor, sid)


def unpack_frames(frames, sid):
    key = str(sid % BLOCKS)
    for frame in frames:
        block = frame.get('blocks', {}).get(key)
        if block:
            data = np.frombuffer(zlib.decompress(block), dtype='u1').reshape(20, -1).T.copy().view('<i4')
            match = data[data[:, 0] == sid]
            if len(match):
                lon, lat, h, v = match[0, 1:]/SCALE
                yield [frame['_id'], h, v, lon, lat]


def oldest_batch(db, second):
    """Только архив координат. Защищаем последнюю минуту даже при внешнем дефиците места."""
    cutoff = second - 60
    frame = db.position_frames.find_one({'_id': {'$lt': cutoff}}, {'_id': 1}, sort=[('_id', 1)])
    until = datetime.fromtimestamp(frame['_id'] if frame else cutoff, timezone.utc)
    query = {'timestamp': {'$lt': until}}
    old = list(db.positions.find(query, {'_id': 1}).sort('timestamp', 1).limit(2000))
    if old:
        return db.positions.delete_many({'_id': {'$in': [r['_id'] for r in old]}}).deleted_count
    if frame:
        # Не перескакиваем через более старые записи из старого формата.
        limit = db.positions.find_one({'timestamp': {'$gte': until}}, {'timestamp': 1},
                                      sort=[('timestamp', 1)])
        if limit:
            cutoff = min(cutoff, int(limit['timestamp'].replace(tzinfo=timezone.utc).timestamp())+1)
        batch = list(db.position_frames.find({'_id': {'$lt': cutoff}},
                                              {'count': 1}).sort('_id', 1).limit(8))
        if batch:
            result = db.position_frames.delete_many({'_id': {'$in': [r['_id'] for r in batch]}})
            if result.deleted_count == len(batch):
                return sum(r['count'] for r in batch)
    return 0


def storage_usage(db):
    """На Atlas учитываем все базы. В других окружениях показываем оценку."""
    try:
        return int(db.command('atlasSize')['atlasSize']), 'cluster'
    except (OperationFailure, KeyError):
        info = db.command('dbStats', maxTimeMS=3000)
        return int(info['dataSize'] + info['indexSize']), 'database'


def error_label(exc):
    if is_quota_error(exc):
        return 'Atlas отклонил запись из-за лимита хранилища'
    code = getattr(exc, 'code', None)
    if code == 13:
        return 'Недостаточно прав MongoDB (13)'
    if code == 18 or 'bad auth' in str(exc).lower():
        return 'Ошибка авторизации MongoDB'
    return type(exc).__name__ + (f' ({code})' if code else '')


def is_quota_error(error):
    message = str(error).lower()
    return any(s in message for s in ('space quota', 'storage quota', 'disk quota exceeded',
                                       'storage limit', 'over your quota'))


def insert_frame(db, frame):
    try:
        result = db.position_frames.insert_one(frame)
        if not result.acknowledged:
            raise RuntimeError('Запись не подтверждена')
        return frame['count']
    except DuplicateKeyError:
        return 0


class Recorder:
    def __init__(self, sync, client):
        self.recent = deque(maxlen=60)
        self.sync = sync
        self.client = client
        self.status = dict(state='waiting', interval=INTERVAL, quota=QUOTA, high=HIGH,
                           last=None, batch=0, total=0, failures=0, skipped=0, missing=[], removed=0)
        self.rotate = os.getenv('HISTORY_ROTATION') == '1'
        self.rotating = False
        self.status.update(rotation=self.rotate)
        self.stats_due = 0

    def start(self):
        if not os.getenv('MONGODB_URI'):
            self.status.update(state='off')
            return
        Thread(target=self.run, name='position-history', daemon=True).start()

    def trim(self, db, second):
        removed = oldest_batch(db, second)
        self.status = dict(self.status, removed=self.status['removed']+removed)
        self.stats_due = 0
        return removed

    def record(self, second):
        frame = measurements(self.sync.current, second)
        # До десяти минут расчётов для просмотра во время перебоев связи.
        self.recent.append(frame)
        db = self.client().satellite_monitor
        if second >= self.stats_due:
            self.stats_due = second+60
            try:
                used, scope = storage_usage(db)
                self.status = dict(self.status, measured=second, used=used, scope=scope)
            except Exception as exc:
                self.status = dict(self.status, measured=None, used=None, scope=None)
                print('Статистика MongoDB:', error_label(exc), flush=True)
            else:
                if self.rotate:
                    threshold = QUOTA * (70 if self.rotating else 80) // 100
                    self.rotating = used >= threshold
                    if self.rotating:
                        self.trim(db, second)
        if not self.rotate and (self.status.get('used') or 0) >= HIGH:
            self.status = dict(self.status, state='error',
                               error='Пауза при 96% квоты. Освободите место в Atlas.')
            return
        try:
            inserted = insert_frame(db, frame)
        except OperationFailure as exc:
            if not self.rotate or not is_quota_error(exc) or self.stats_due == 0:
                raise
            if not self.trim(db, second):
                raise
            inserted = insert_frame(db, frame)
        if not inserted:
            frame = db.position_frames.find_one({'_id': second}, {'count': 1, 'missing': 1})
        self.status = dict(self.status, state='ok', error=None, last=second, batch=frame['count'],
                           total=self.status['total']+inserted, missing=frame['missing'])

    def run(self):
        due = int(time.time())//INTERVAL*INTERVAL
        while not self.sync.stop.is_set():
            now = int(time.time())
            if now < due:
                self.sync.stop.wait(min(due-now, INTERVAL))
                continue
            second = now//INTERVAL*INTERVAL
            self.status = dict(self.status, skipped=self.status['skipped']+(second-due)//INTERVAL)
            try:
                self.record(second)
            except Exception as exc:
                msg = error_label(exc)
                self.status = dict(self.status, state='error', error=msg,
                                   failures=self.status['failures']+1)
                if self.status['failures'] % 30 == 1:
                    print('Ошибка записи position_frames:', msg, flush=True)
            due = second + INTERVAL
