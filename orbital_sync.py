"""Синхронизация OMM. Запросы продолжают работать с предыдущим поколением моделей."""
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Lock, Thread

import numpy as np
import requests
from pymongo import MongoClient, UpdateOne

from catalog import URL, parse_catalog
from tracking import Catalog
from position_history import error_label

INTERVAL = 6 * 3600
CACHE = Path(__file__).with_name('.omm-cache.json')
ACTIVE = {'omm': {'$exists': True}, 'inactive': {'$ne': True}}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


def download():
    response = requests.get(URL, timeout=(15, 90))
    response.raise_for_status()
    return response.content.decode('utf-8-sig')


def client():
    return MongoClient(os.environ['MONGODB_URI'], serverSelectionTimeoutMS=7000,
                       socketTimeoutMS=60000)


def read_db():
    with client() as db:
        return [r['omm'] for r in db.satellite_monitor.satellites.find(
            ACTIVE, {'omm': 1}).sort('_id', 1)]


def save_db(records):
    """Без удаления документов. На реплике изменения видны только после commit."""
    incoming = {r['_id']: r for r in records}
    with client() as db, db.start_session() as session:
        collection = db.satellite_monitor.satellites
        with session.start_transaction():
            current = {r['_id']: r['omm'] for r in collection.find(
                ACTIVE, {'omm': 1}, session=session)}
            if len(current.keys() & incoming.keys()) < .95 * len(current):
                raise ValueError('Неполный каталог')
            ops = []
            for sid, record in incoming.items():
                if current.get(sid) == record['omm']:
                    continue
                if sid in current and epoch(current[sid]) > record['epoch']:
                    raise ValueError('В базе уже есть более свежие элементы')
                fields = {k: v for k, v in record.items() if k != '_id'}
                ops.append(UpdateOne({'_id': sid}, {'$set': fields, '$unset': {'inactive': ''}},
                                     upsert=True))
            for sid in current.keys() - incoming.keys():
                ops.append(UpdateOne({'_id': sid}, {'$set': {'inactive': True}}))
            if ops:
                collection.bulk_write(ops, ordered=True, session=session)


def epoch(row):
    t = datetime.fromisoformat(row['EPOCH'].replace('Z', '+00:00'))
    return t.astimezone(timezone.utc) if t.tzinfo else t.replace(tzinfo=timezone.utc)


class Generation:
    def __init__(self, rows, source):
        self.rows = sorted(rows, key=lambda x: int(x['NORAD_CAT_ID']))
        self.catalog = Catalog(self.rows)
        if len(self.catalog.sats) != len(self.rows):
            raise ValueError('Не все модели созданы')
        # Версия учитывает и параметры OMM, которые не отображаются в карточке.
        payload = json.dumps(self.rows, sort_keys=True, allow_nan=False).encode()
        self.version = hashlib.sha256(payload).hexdigest()[:16]
        self.meta = encode(dict(rows=self.catalog.meta, source=source, version=self.version))
        self.snapshot = {}
        self.snapshot_lock = Lock()


def prepare(text, previous, now):
    records = parse_catalog(text)
    old = {int(r['NORAD_CAT_ID']): r for r in previous}
    ids = {r['_id'] for r in records}
    if len(ids & old.keys()) < .95 * len(old):
        raise ValueError('Слишком много объектов пропало из каталога')
    kept = changed = 0
    for r in records:
        row = r['omm']
        if not row['OBJECT_NAME'].strip() or not all(np.isfinite(float(row[k])) for k in (
                'RA_OF_ASC_NODE', 'ARG_OF_PERICENTER', 'MEAN_ANOMALY', 'BSTAR',
                'MEAN_MOTION_DOT', 'MEAN_MOTION_DDOT')):
            raise ValueError('Некорректные элементы')
        before = old.get(r['_id'])
        if before is None:
            continue
        if epoch(before) > r['epoch']:
            kept += 1
            r['omm'] = before
            r.update(name=before['OBJECT_NAME'], epoch=epoch(before),
                     mean_motion=float(before['MEAN_MOTION']), period_min=1440/float(before['MEAN_MOTION']),
                     eccentricity=float(before['ECCENTRICITY']), inclination_deg=float(before['INCLINATION']))
        elif before != row:
            changed += 1
    if kept > .05 * len(records):
        raise ValueError('Устаревший ответ источника')
    generation = Generation([r['omm'] for r in records], 'CelesTrak')
    sample = generation.catalog.positions([now])
    if np.isfinite(sample[:, 0, 0]).mean() < .95:
        raise ValueError('Ошибка проверки SGP4')
    return generation, records, dict(added=len(ids-old.keys()), updated=changed,
                                     inactive=len(old.keys()-ids), retained=kept)


def persist(records):
    if os.getenv('MONGODB_URI'):
        save_db(records)


class Synchronizer:
    def __init__(self, generation, last=None, counts=None):
        self.pending = None
        self.current = generation
        self.stop = Event()
        self.lock = Lock()
        self.status = dict(last=last, next=(last or 0)+INTERVAL if last else int(time.time()),
                           counts=counts, state='ok' if last else 'waiting', warning=None)

    def cache(self):
        tmp = CACHE.with_suffix('.tmp')
        tmp.write_bytes(encode(dict(rows=self.current.rows, version=self.current.version,
                                    last=self.status['last'], counts=self.status['counts'])))
        tmp.replace(CACHE)

    @classmethod
    def startup(cls):
        saved = {}
        try:
            data = json.loads(CACHE.read_bytes())
            saved = data if isinstance(data, dict) else {'rows': data}
        except (ValueError, OSError):
            pass
        current = None
        if os.getenv('MONGODB_URI'):
            try:
                current = Generation(read_db(), 'MongoDB')
            except Exception as exc:
                print('MongoDB:', type(exc).__name__)
        if current is None and saved.get('rows'):
            try:
                current = Generation(saved['rows'], 'Локальная копия')
            except (ValueError, TypeError, KeyError):
                pass
        if current is None:
            current, records, counts = prepare(download(), [], int(time.time()))
            sync = cls(current, int(time.time()), counts)
            try:
                persist(records)
            except Exception as exc:
                print('MongoDB:', type(exc).__name__)
                sync.status.update(state='error', next=int(time.time())+300,
                                   warning='Каталог доступен локально. MongoDB — '+error_label(exc))
        elif saved.get('version') == current.version:
            sync = cls(current, saved.get('last'), saved.get('counts'))
        else:
            sync = cls(current)
        try:
            sync.cache()
        except OSError:
            sync.status['warning'] = 'Не удалось сохранить локальную копию'
        return sync

    def refresh(self):
        if not self.lock.acquire(False):
            return
        try:
            self.status = dict(self.status, state='running', warning=None)
            stage = 'Загрузка CelesTrak'
            try:
                if self.pending and self.pending[0] > time.time():
                    _, candidate, records, counts = self.pending
                else:
                    self.pending = None
                    text = download()
                    stage = 'Проверка каталога'
                    candidate, records, counts = prepare(text, self.current.rows, int(time.time()))
                    self.pending = (time.time()+INTERVAL, candidate, records, counts)
                stage = 'Запись MongoDB'
                persist(records)
            except Exception as exc:
                delay = 300 if self.pending else INTERVAL
                self.status = dict(self.status, state='error', next=int(time.time())+delay,
                                   warning=stage+' — '+error_label(exc)+'. Сохранены предыдущие данные.')
                print(self.status['warning'], flush=True)
                return
            self.pending = None
            self.current = candidate
            now = int(time.time())
            self.status = dict(state='ok', last=now, next=now+INTERVAL, counts=counts, warning=None)
            try:
                self.cache()
            except OSError:
                self.status = dict(self.status, warning='Не удалось сохранить локальную копию')
            print('Синхронизация завершена', counts, flush=True)
        finally:
            self.lock.release()

    def run(self):
        while not self.stop.is_set():
            delay = self.status['next'] - time.time()
            if delay <= 0:
                self.refresh()
            else:
                self.stop.wait(min(delay, 60))

    def start(self):
        Thread(target=self.run, name='orbital-sync', daemon=True).start()
