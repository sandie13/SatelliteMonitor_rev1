"""Локальный интерфейс мониторинга. Доступ к каталогу только на чтение."""
import json
import mimetypes
import hashlib
import os
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit, parse_qs

import numpy as np
from dotenv import load_dotenv
from pymongo import MongoClient
from skyfield.api import wgs84
from datetime import datetime, timezone, timedelta
from functools import lru_cache

from catalog import URL, parse_catalog
from tracking import Catalog

ROOT = Path(__file__).resolve().parent
WEB = ROOT / 'monitor'
CACHE = ROOT / '.omm-cache.json'


def read_catalog():
    load_dotenv(ROOT / '.env')
    if os.getenv('MONGODB_URI'):
        try:
            with MongoClient(os.environ['MONGODB_URI'], serverSelectionTimeoutMS=6000,
                             socketTimeoutMS=20000) as client:
                rows = [r['omm'] for r in client.satellite_monitor.satellites.find(
                    {'omm': {'$exists': True}}, {'omm': 1}).sort('_id', 1)]
                if rows:
                    return rows, 'MongoDB'
        except Exception as exc:
            print('MongoDB:', type(exc).__name__)
    if CACHE.exists():
        try:
            return json.loads(CACHE.read_bytes()), 'Локальная копия'
        except (ValueError, OSError):
            pass
    import requests
    response = requests.get(URL, timeout=(10, 90))
    response.raise_for_status()
    return [r['omm'] for r in parse_catalog(response.text)], 'CelesTrak'


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


@lru_cache(maxsize=1)
def history_client():
    return MongoClient(os.environ['MONGODB_URI'], serverSelectionTimeoutMS=5000,
                       socketTimeoutMS=12000)


def read_history(sid, hours):
    end = datetime.now(timezone.utc)
    query = {'satellite_id': sid, 'timestamp': {'$gte': end-timedelta(hours=hours), '$lte': end}}
    collection = history_client().satellite_monitor.positions
    cursor = collection.find(query, {'timestamp': 1, 'altitude_km': 1, 'speed_km_s': 1}
                             ).sort('timestamp', -1).limit(5000).max_time_ms(10000)
    return [[int(r['timestamp'].replace(tzinfo=timezone.utc).timestamp()),
             r['altitude_km'], r['speed_km_s']] for r in cursor][::-1]


def serve(orbit_geometry):
    print('Загрузка каталога…', flush=True)
    rows, source = read_catalog()
    catalog = Catalog(rows)
    if source != 'Локальная копия':
        try:
            tmp = CACHE.with_suffix('.tmp')
            tmp.write_bytes(encode(rows))
            tmp.replace(CACHE)
        except OSError:
            print('Не удалось обновить локальную копию')
    version = hashlib.sha256(encode(catalog.meta)).hexdigest()[:16]
    meta = encode(dict(rows=catalog.meta, source=source, version=version))
    files = {'/'+p.relative_to(WEB).as_posix(): p for p in WEB.rglob('*')
             if p.suffix in ('.js', '.css', '.json', '.html', '.jpg')}
    files['/'] = WEB / 'index.html'
    forecast_lock = Lock()
    snapshot_lock = Lock()
    snapshot = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            if len(args) > 1 and str(args[1]) != '200' and not self.path.startswith('/api/'):
                super().log_message(fmt, *args)

        def reply(self, body, mime='application/json', status=200):
            self.send_response(status)
            self.send_header('Content-Type', mime if mime.startswith('image/') else mime+'; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except ConnectionError:
                pass

        def do_GET(self):
            url = urlsplit(self.path)
            args = parse_qs(url.query)
            now = int(time.time())
            try:
                if url.path in files:
                    file = files[url.path]
                    return self.reply(file.read_bytes(), mimetypes.guess_type(file)[0] or 'text/plain')
                if url.path == '/catalog':
                    return self.reply(meta)
                if url.path == '/positions':
                    with snapshot_lock:
                        if now-snapshot.get('time', 0) >= 2:
                            values = catalog.positions([now])[:, 0]
                            data = [v if np.isfinite(v[0]) else None for v in values.round(5).tolist()]
                            snapshot.update(time=now, data=encode(dict(time=now, rows=data, version=version)))
                    return self.reply(snapshot['data'])
                if url.path == '/orbit':
                    sid = int(args['id'][0])
                    epoch = args['epoch'][0]
                    with catalog.lock:
                        orbit = orbit_geometry(catalog.sats[sid], catalog.ts, sid, epoch)
                    return self.reply(encode(orbit))
                if url.path == '/track':
                    sid = int(args['id'][0])
                    start, end = int(args['start'][0]), int(args['end'][0])
                    if not (0 <= end-start <= 1800 and abs(start-now) <= 86400):
                        raise ValueError()
                    times = catalog.ts.from_datetimes([
                        datetime.fromtimestamp(t, timezone.utc)
                        for t in np.linspace(start, end, max(3, (end-start)//4+1))])
                    with catalog.lock:
                        geo = wgs84.geographic_position_of(catalog.sats[sid].at(times))
                    return self.reply(encode(np.stack([geo.longitude.degrees,
                                                       geo.latitude.degrees], axis=1).tolist()))
                if url.path == '/history':
                    sid = int(args['id'][0])
                    hours = int(args['hours'][0])
                    if sid not in catalog.sats or hours not in (1, 6, 24, 168):
                        raise ValueError()
                    try:
                        data = read_history(sid, hours)
                    except Exception:
                        return self.reply(b'{}', status=503)
                    return self.reply(encode(data))
                if url.path == '/forecast':
                    vertices = np.asarray(json.loads(args['area'][0]), dtype=float)
                    minutes = int(args['minutes'][0])
                    if (minutes not in (5, 15, 30) or vertices.ndim != 2 or
                            vertices.shape[1] != 2 or not 3 <= len(vertices) <= 48 or
                            not np.all(np.abs(vertices) <= [180, 90])):
                        raise ValueError()
                    if not forecast_lock.acquire(False):
                        return self.reply(b'{}', status=429)
                    try:
                        rows = catalog.predict(vertices, now, minutes)
                        return self.reply(encode(dict(start=now, end=now+minutes*60, rows=rows)))
                    finally:
                        forecast_lock.release()
                self.send_error(404)
            except (KeyError, ValueError, TypeError, OverflowError, IndexError):
                self.reply(b'{}', status=400)

    with ThreadingHTTPServer(('127.0.0.1', 8000), Handler) as server:
        url = 'http://127.0.0.1:8000/'
        print(f'{len(catalog.sats)} спутников • {source} • {url}', flush=True)
        if '--no-browser' not in sys.argv:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
