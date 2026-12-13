"""Единый запуск сбора данных и интерфейса SatelliteMonitor."""
import sys
import os
import json
from dotenv import load_dotenv
import subprocess
from datetime import timezone
import math
import hashlib
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread, Lock
from urllib.parse import urlsplit, parse_qs
from skyfield.api import load, EarthSatellite
from pymongo import MongoClient
from skyfield.framelib import itrs
from datetime import datetime
import numpy as np

ROOT = Path(__file__).resolve().parent
HTML = ROOT / 'cesium_standalone.html'
APP = ROOT / 'app.py'
COLLECTOR = ROOT / 'main.py'
CACHE = ROOT / "latest_positions.json"


# Кэш моделей орбит, загружаемых по NORAD ID из каталога.
_tle_lock = Lock()
_models = {}
_ts = None


def calculate_orbit(satellite_id, epoch=None):
    global _ts
    with _tle_lock:
        if _ts is None:
            _ts = load.timescale()
        sat = _models.get(satellite_id)
        if sat is None:
            with MongoClient(os.environ['MONGODB_URI'], serverSelectionTimeoutMS=10000) as client:
                row = client['satellite_monitor']['satellites'].find_one({'_id': satellite_id, 'inactive': {'$ne': True}}, {'omm': 1})
            if row is None:
                raise KeyError(satellite_id)
            sat = EarthSatellite.from_omm(_ts, row['omm'])
            _models[satellite_id] = sat
        ts = _ts
    return orbit_geometry(sat, ts, satellite_id, epoch)


def orbit_geometry(sat, ts, satellite_id, epoch):
    # Период из среднего движения (радианы в минуту).
    period = 2 * math.pi / sat.model.no_kozai * 60
    now = ts.from_datetime(datetime.fromisoformat(epoch.replace("Z", "+00:00"))) if epoch else ts.now()
    # Замкнутая оскулирующая орбита по мгновенным координатам и скорости SGP4.
    # Это геометрическая иллюстрация орбиты, а не прогноз траектории на виток.
    state = sat.at(now)
    r, v = state.position.m, state.velocity.m_per_s
    mu = 3.986004418e14
    h = np.cross(r, v)
    normal = h / np.linalg.norm(h)
    evec = np.cross(v, h) / mu - r / np.linalg.norm(r)
    e = np.linalg.norm(evec)
    if e >= 1:
        raise ValueError('Незамкнутая орбита')
    u = evec / e if e > 1e-10 else r / np.linalg.norm(r)
    w = np.cross(normal, u)
    theta0 = np.arctan2(np.dot(r, w), np.dot(r, u))
    theta = theta0 + np.linspace(0, 2 * np.pi, 721)
    radius = np.dot(h, h) / mu / (1 + e * np.cos(theta))
    xyz = itrs.rotation_at(now) @ (radius * (u[:, None] * np.cos(theta) + w[:, None] * np.sin(theta)))
    xyz[:, 0] = itrs.rotation_at(now) @ r
    xyz[:, -1] = xyz[:, 0]
    if not np.isfinite(xyz).all():
        raise ValueError('Некорректная орбита')
    return {'satellite_id': satellite_id, 'period_minutes': period / 60,
            'points': xyz.T.tolist(), 'epoch': now.utc_iso()}


class GlobeHandler(BaseHTTPRequestHandler):
    token = ""
    collection = None

    def send_json(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # Один общий снимок для всех запросов; при конфликте сохраняем предыдущий.
    snapshot_lock = Lock()
    snapshot_data = None
    snapshot_version = None
    snapshot_etag = None

    def log_message(self, fmt, *args):
        if self.path.split('?')[0] in ('/api/satellites', '/api/highlights') and len(args) > 1 and str(args[1]) in ('200', '304'):
            return
        super().log_message(fmt, *args)

    def send_satellites(self):
        cls = type(self)
        with cls.snapshot_lock:
            for attempt in range(3):
                try:
                    stat = CACHE.stat()
                    version = (stat.st_mtime_ns, stat.st_size)
                    if version != cls.snapshot_version:
                        data = CACHE.read_bytes()
                        json.loads(data)  # Проверяем целостность нового снимка.
                        cls.snapshot_data = data
                        cls.snapshot_etag = '"' + hashlib.sha256(data).hexdigest() + '"'
                        cls.snapshot_version = version
                    break
                except (OSError, ValueError):
                    time.sleep(0.03)
            data, etag = cls.snapshot_data, cls.snapshot_etag
        if data is None:
            self.send_json({'satellites': [], 'skipped': 0, 'stale': True})
            return
        if self.headers.get('If-None-Match') == etag:
            self.send_response(304)
            self.send_header('ETag', etag)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('ETag', etag)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # Отдаём только HTML глобуса, а не весь проект с .env.
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == '/api/highlights':
            try:
                self.send_json(json.loads((ROOT / 'search_highlights.json').read_text(encoding='utf-8')))
            except (OSError, ValueError):
                self.send_json({'ids': [], 'bounds': None, 'mode': ''})
            return
        if url.path == '/api/orbit':
            try:
                satellite_id = int(parse_qs(url.query)['id'][0])
                if satellite_id <= 0:
                    raise ValueError()
            except (KeyError, ValueError, IndexError):
                self.send_json({'error': 'Некорректный NORAD ID'}, 400)
                return
            try:
                self.send_json(calculate_orbit(satellite_id, parse_qs(url.query).get("epoch", [None])[0]))
            except FileNotFoundError:
                self.send_json({'error': 'Каталог пока недоступен'}, 503)
            except KeyError:
                self.send_json({'error': 'Спутник не найден в каталоге'}, 404)
            except Exception:
                self.send_json({'error': 'Не удалось рассчитать орбиту'}, 503)
            return
        if self.path.split('?', 1)[0] == '/api/satellites':
            self.send_satellites()
            return
        if self.path.split('?', 1)[0] != '/cesium_standalone.html':
            self.send_error(404)
            return
        # Подставляем только публичный токен Cesium, не содержимое .env.
        token_js = json.dumps(self.token).replace('<', r'\u003c')
        data = HTML.read_text(encoding='utf-8').replace(
            'TOKEN_PLACEHOLDER', token_js, 1
        ).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    if '--legacy' not in sys.argv:
        from dashboard import serve
        serve(orbit_geometry)
        return
    for path in (HTML, APP, COLLECTOR):
        if not path.is_file():
            raise FileNotFoundError(f'Не найден файл: {path.name}')

    # Читаем настройки из .env в корне проекта.
    load_dotenv(ROOT / '.env')
    token = (os.getenv('CESIUM_ION_TOKEN') or os.getenv('CESIUM_TOKEN')
             or os.getenv('CESIUM_API_KEY') or '').strip()
    if not token:
        raise RuntimeError('Добавьте CESIUM_ION_TOKEN в файл .env')
    if 'TOKEN_PLACEHOLDER' not in HTML.read_text(encoding='utf-8'):
        raise RuntimeError('Обновите cesium_standalone.html')
    GlobeHandler.token = token
    uri = os.getenv("MONGODB_URI")
    if not uri:
        raise RuntimeError("Добавьте MONGODB_URI в .env")
    # Удаляем снимок прошлого запуска, чтобы не показать устаревшие координаты.
    CACHE.unlink(missing_ok=True)
    (ROOT / "search_highlights.json").unlink(missing_ok=True)

    # HTTP-сервер работает в отдельном потоке того же процесса.
    with ThreadingHTTPServer(('127.0.0.1', 8000), GlobeHandler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        print('Cesium запущен: http://localhost:8000/cesium_standalone.html')
        process = None
        collector = None
        try:
            # Запускаем сбор данных отдельным процессом.
            collector = subprocess.Popen([sys.executable, "-u", str(COLLECTOR)], cwd=ROOT)
            print("Сбор данных запущен (main.py)", flush=True)
            # Используем Python из текущего виртуального окружения.
            process = subprocess.Popen([
                sys.executable, '-m', 'streamlit', 'run', str(APP),
                '--server.address=127.0.0.1', '--server.port=8501',
                '--server.headless=false',
            ], cwd=ROOT)
            # Следим за обоими процессами. Если один завершился,
            # останавливаем систему, чтобы не оставить сбор данных в фоне.
            while process.poll() is None and collector.poll() is None:
                time.sleep(0.5)
            if collector.poll() is not None:
                print(f"main.py завершился с кодом {collector.returncode}", flush=True)
            if process.poll() is not None:
                print(f"Streamlit завершился с кодом {process.returncode}", flush=True)
        except KeyboardInterrupt:
            print('Остановка SatelliteMonitor...')
        finally:
            # Сначала останавливаем оба дочерних процесса.
            for child in (collector, process):
                if child is not None and child.poll() is None:
                    child.terminate()
            for child in (collector, process):
                if child is not None:
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
            server.shutdown()
            thread.join()



if __name__ == '__main__':
    main()
