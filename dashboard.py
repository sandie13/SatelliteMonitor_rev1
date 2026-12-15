"""Локальный интерфейс мониторинга."""
import json
import mimetypes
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
from pymongo import MongoClient, timeout
from pymongo.errors import AutoReconnect
from skyfield.api import wgs84
from datetime import datetime, timezone, timedelta
from functools import lru_cache

from orbital_sync import Synchronizer, encode
from position_history import Recorder, samples, unpack_frames

ROOT = Path(__file__).resolve().parent
WEB = ROOT / 'monitor'


@lru_cache(maxsize=1)
def history_client():
    return MongoClient(os.environ['MONGODB_URI'], serverSelectionTimeoutMS=8000,
                       socketTimeoutMS=12000)


def read_history(sid, hours, summary=False, recorder=None):
    end = datetime.now(timezone.utc)
    since = end-timedelta(hours=hours) if hours else datetime.fromtimestamp(0, timezone.utc)
    query = {'satellite_id': sid, 'timestamp': {'$gte': since, '$lte': end}}
    start = int(since.timestamp())
    values = {}
    warnings = []
    def frames(db):
        for t, h, v, _, _ in samples(db.position_frames, sid, start, int(end.timestamp())):
            values[t] = [h, v]

    def legacy(db):
        cursor = db.positions.find(query, {'_id': 0, 'timestamp': 1, 'altitude_km': 1,
                                             'speed_km_s': 1}).sort('timestamp', 1)
        for row in cursor:
            t = row['timestamp'].replace(tzinfo=timezone.utc).timestamp()
            values.setdefault(t, [row['altitude_km'], row['speed_km_s']])

    if os.getenv('MONGODB_URI'):
        # Единый бюджет времени. Сбой старой коллекции не скрывает новые снимки.
        with timeout(45 if hours is None else 18):
            for reader, name in [(frames, 'position_frames'), (legacy, 'positions')]:
                for attempt in range(2):
                    try:
                        reader(history_client().satellite_monitor)
                        break
                    except Exception as exc:
                        if isinstance(exc, AutoReconnect) and attempt == 0:
                            continue
                        print('История', name, type(exc).__name__, flush=True)
                        warnings.append(name)
                        break
    else:
        warnings.append('no_config')
    cached = 0
    if recorder is not None and (warnings or recorder.status['state'] == 'error'):
        for t, h, v, _, _ in unpack_frames(list(recorder.recent), sid):
            if start <= t <= end.timestamp() and t not in values:
                values[t] = [h, v]
                cached += 1
    if not summary and warnings and not values:
        raise RuntimeError('Не удалось прочитать архив')
    if not summary:
        times = sorted(values)
        return [[t, *values[t]] for t in (times if hours is None else times[-5000:])]
    if not values:
        return dict(rows=[], count=0, warnings=warnings, cached=cached)
    if hours is None:
        # Полная детализация для просмотра каждой серии в собственном масштабе.
        times = sorted(values)
        series = []
        for i, t in enumerate(times):
            if not i or t-times[i-1] > 60:
                series.append([i, i+1])
            else:
                series[-1][1] = i+1
        data = np.asarray(list(values.values()))
        return dict(rows=[[t, *values[t]] for t in times], count=len(times), step=1,
                    series=series, end=times[-1], warnings=warnings, cached=cached,
                    limits=np.stack((data.min(axis=0), data.max(axis=0)), axis=1).tolist())
    step = {1: 1, 6: 1, 24: 60, 168: 300}[hours]
    groups = {}
    for t in sorted(values):
        h, v = values[t]
        bucket = groups.setdefault(t//step, [t, 0, 0, 0])
        bucket[1] += h
        bucket[2] += v
        bucket[3] += 1
    data = np.array(list(values.values()))
    return dict(rows=[[t, h/n, v/n] for t, h, v, n in groups.values()],
                count=len(values), step=step, end=max(values), warnings=warnings, cached=cached,
                limits=np.stack((data.min(axis=0), data.max(axis=0)), axis=1).tolist())


def parse_vertices(args):
    vertices = np.asarray(json.loads(args['area'][0]), dtype=float)
    if (vertices.ndim != 2 or vertices.shape[1] != 2 or not 3 <= len(vertices) <= 48
            or not np.all(np.abs(vertices) <= [180, 90])):
        raise ValueError()
    return vertices


def serve(orbit_geometry):
    print('Загрузка каталога…', flush=True)
    load_dotenv(ROOT / '.env')
    sync = Synchronizer.startup()
    files = {'/'+p.relative_to(WEB).as_posix(): p for p in WEB.rglob('*')
             if p.suffix in ('.js', '.css', '.json', '.html', '.jpg')}
    files['/'] = WEB / 'index.html'
    forecast_lock = Lock()
    recorder = Recorder(sync, history_client)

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
                generation = sync.current
                catalog, version = generation.catalog, generation.version
                if url.path == '/sync':
                    return self.reply(encode(dict(sync.status, recording=recorder.status)))
                if url.path == '/catalog':
                    return self.reply(generation.meta)
                if args.get('version', [version])[0] != version:
                    return self.reply(b'{}', status=409)
                if url.path == '/positions':
                    snapshot = generation.snapshot
                    with generation.snapshot_lock:
                        if now-snapshot.get('time', 0) >= 2:
                            values = catalog.positions([now])[:, 0]
                            data = [v if np.isfinite(v[0]) else None for v in values.round(5).tolist()]
                            snapshot.update(time=now, data=encode(dict(time=now, rows=data, version=version)))
                        body = snapshot['data']
                    return self.reply(body)
                if url.path == '/orbit':
                    sid = int(args['id'][0])
                    epoch = args['epoch'][0]
                    with catalog.lock:
                        orbit = orbit_geometry(catalog.sats[sid], catalog.ts, sid, epoch)
                    return self.reply(encode(orbit))
                if url.path == '/track':
                    sid = int(args['id'][0])
                    start, end = float(args['start'][0]), float(args['end'][0])
                    if not (0 <= end-start <= 1800 and abs(start-now) <= 86400):
                        raise ValueError()
                    if 'area' in args:
                        vertices = parse_vertices(args)
                        left, right = int(args['left'][0]), int(args['right'][0])
                        if not (left <= start <= end <= right and right-left <= 1800):
                            raise ValueError()
                        return self.reply(encode(catalog.pass_track(sid, vertices, start, end, left, right)))
                    times = catalog.ts.from_datetimes([
                        datetime.fromtimestamp(t, timezone.utc)
                        for t in np.linspace(start, end, max(3, (end-start)//4+1))])
                    with catalog.lock:
                        geo = wgs84.geographic_position_of(catalog.sats[sid].at(times))
                    return self.reply(encode(np.stack([geo.longitude.degrees,
                                                       geo.latitude.degrees], axis=1).tolist()))
                if url.path == '/history':
                    sid = int(args['id'][0])
                    hours = None if args['hours'][0] == 'all' else int(args['hours'][0])
                    if sid not in catalog.sats or hours not in (None, 1, 6, 24, 168):
                        raise ValueError()
                    try:
                        data = read_history(sid, hours, args.get('summary') == ['1'], recorder)
                        return self.reply(encode(data))
                    except Exception as exc:
                        print('Ошибка истории:', type(exc).__name__, flush=True)
                        return self.reply(encode({'error': 'history_read'}), status=503)
                if url.path == '/forecast':
                    vertices = parse_vertices(args)
                    minutes = int(args['minutes'][0])
                    if minutes not in (5, 15, 30):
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
        sync.start()
        recorder.start()
        print(f'{len(sync.current.rows)} спутников • {url}', flush=True)
        if '--no-browser' not in sys.argv:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            sync.stop.set()
