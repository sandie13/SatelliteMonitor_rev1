"""Векторный расчёт положений и пересечений наземной трассы с областью."""
from datetime import datetime, timezone
from threading import Lock

import numpy as np
from sgp4.api import SatrecArray
from skyfield.api import EarthSatellite, load
from skyfield.sgp4lib import theta_GMST1982


def unit(lon, lat):
    x, y = np.radians([lon, lat])
    return np.stack((np.cos(y)*np.cos(x), np.cos(y)*np.sin(x), np.sin(y)), axis=-1)


class Catalog:
    def __init__(self, rows):
        self.ts = load.timescale()
        self.sats = {}
        self.meta = []
        for row in rows:
            try:
                sat = EarthSatellite.from_omm(self.ts, row)
                sid = sat.model.satnum
                if sid in self.sats or sat.model.no_kozai <= 0:
                    continue
                self.meta.append([sid, sat.name, row['OBJECT_ID'], row['EPOCH'],
                                  round(2*np.pi / sat.model.no_kozai, 3),
                                  float(row['INCLINATION']), float(row['ECCENTRICITY'])])
                self.sats[sid] = sat
            except (ValueError, KeyError, TypeError):
                continue
        if not self.sats:
            raise ValueError('Пустой каталог')
        self.models = SatrecArray([s.model for s in self.sats.values()])
        self.lock = Lock()

    def positions(self, seconds, sid=None):
        t = self.ts.from_datetimes([datetime.fromtimestamp(float(s), timezone.utc) for s in seconds])
        with self.lock:
            models = self.models if sid is None else SatrecArray([self.sats[sid].model])
            errors, r, v = models.sgp4(t.whole, t.ut1_fraction - t.dut1/86400)
        theta, _ = theta_GMST1982(t.whole, t.ut1_fraction)
        x, y, z = r.transpose(2, 0, 1)
        lon = (np.degrees(np.arctan2(y, x)-theta)+180) % 360 - 180
        # Итерационное преобразование к геодезической широте WGS84.
        p = np.hypot(x, y)
        e2 = 0.00669437999014
        lat = np.arctan2(z, p)
        for _ in range(5):
            n = 6378.137 / np.sqrt(1-e2*np.sin(lat)**2)
            lat = np.arctan2(z + n*e2*np.sin(lat), p)
        h = p*np.cos(lat) + z*np.sin(lat) - 6378.137*np.sqrt(1-e2*np.sin(lat)**2)
        out = np.stack((lon, np.degrees(lat), h, np.linalg.norm(v, axis=2)), axis=-1)
        out[(errors != 0) | (h < 0) | ~np.isfinite(out).all(axis=2)] = np.nan
        return out

    def pass_track(self, sid, vertices, start, end, window_start, window_end):
        """Выбираем только связный участок над полигоном, пересекающий нужный интервал."""
        pad = 7200
        left = start-pad if start == window_start else start-25
        right = end+pad if end == window_end else end+25
        times = np.linspace(left, right, int(np.ceil((right-left)/2))+1)
        pos = self.positions(times, sid)[0]
        tracks = unit(pos[:, 0], pos[:, 1])[None]
        step = times[1]-times[0]
        choices = []
        for _, first, last in intervals(tracks, vertices):
            a, b = left+first*step, left+last*step
            overlap = min(b, end)-max(a, start)
            if overlap > 0:
                choices.append((overlap, a, b))
        if not choices:
            raise ValueError('Пересечение не подтверждено')
        _, a, b = max(choices)
        # Уточняем края на сетке 0,025 с, включая очень короткие пролёты.
        def refine(t, entering):
            fine = np.linspace(t-2.5, t+2.5, 201)
            segment = self.positions(fine, sid)[0]
            boundaries = [i if entering else j for _, i, j in intervals(
                unit(segment[:, 0], segment[:, 1])[None], vertices)]
            boundaries = [x for x in boundaries if 0 < x < 200]
            if not boundaries:
                return t
            return float(fine[0]+min(boundaries, key=lambda x: abs(x-100))*.025)
        open_left, open_right = abs(a-left)<.001, abs(b-right)<.001
        if not open_left:
            a = refine(a, True)
        if not open_right:
            b = refine(b, False)
        lo, hi = max(a, window_start), min(b, window_end)
        if hi <= lo:
            raise ValueError('Нет пересечения в окне')
        def line(t0, t1):
            if t1 <= t0:
                return []
            t = np.linspace(t0, t1, max(3, int(np.ceil((t1-t0)/2))+1))
            return self.positions(t, sid)[0, :, :2].tolist()
        return dict(track=line(lo, hi), before=line(a, lo), after=line(hi, b),
                    entry=a, exit=b, openLeft=bool(open_left), openRight=bool(open_right))

    def predict(self, vertices, start, minutes):
        times = np.arange(start, start+minutes*60+1, 20)
        states = self.positions(times)
        tracks = unit(states[..., 0], states[..., 1])
        results = []
        for i, enter, leave in intervals(tracks, vertices):
            # Нулевой вход означает, что объект уже был внутри в момент расчёта.
            # Если он выйдет и вернётся, повторный вход остаётся в прогнозе.
            if enter <= 0:
                continue
            pos = states[i]
            k = min(int(enter), len(times)-2)
            h, speed = pos[k, 2:] + (pos[k+1, 2:]-pos[k, 2:])*(enter-k)
            if np.isfinite(h+speed):
                # Трасса доступна сразу, даже когда уточнение границ задерживается.
                # Интерполяция единичных векторов корректна и у 180-го меридиана.
                def endpoint(t):
                    j = min(int(t), len(times)-2)
                    v = tracks[i, j]*(1-(t-j)) + tracks[i, j+1]*(t-j)
                    return [round(float(np.degrees(np.arctan2(v[1], v[0]))), 6),
                            round(float(np.degrees(np.arctan2(v[2], np.hypot(*v[:2])))), 6)]
                line = [endpoint(enter), *pos[int(enter)+1:int(np.ceil(leave)), :2].round(6).tolist(),
                        endpoint(leave)]
                results.append([self.meta[i][0], start+float(enter*20), start+float(leave*20),
                                round(h, 2), round(speed, 4), line])
        return sorted(results, key=lambda row: row[1])


def intervals(tracks, vertices):
    """Пересечения малых дуг большого круга, в единицах шага времени.

    Гномоническая проекция переводит дуги в прямые. Учитываем даже
    два пересечения за один шаг для небольших и невыпуклых областей.
    """
    poly = unit(*np.asarray(vertices).T)
    center = poly.mean(axis=0)
    center /= np.linalg.norm(center)
    axis = np.cross(center, poly[0] - poly[1])
    axis /= np.linalg.norm(axis)
    basis = np.stack((axis, np.cross(center, axis), center), axis=1)
    points = poly @ basis
    if not np.all(points[:, 2] > 0.17):
        raise ValueError('Слишком большая область')
    xy = points[:, :2]/points[:, 2:]
    # Сферическая шапка вокруг полигона с запасом на движение за 20 секунд.
    near = np.any(tracks @ center > np.cos(np.arccos(points[:, 2].min()) + .04), axis=1)
    ids = np.flatnonzero(near)
    proj = tracks[near] @ basis
    x, y, z = proj.transpose(2, 0, 1)
    valid = z > .05
    x = np.where(valid, x / np.maximum(z, .05), np.nan)
    y = np.where(valid, y / np.maximum(z, .05), np.nan)
    dx, dy = np.diff(x), np.diff(y)
    inside = np.zeros(len(ids), dtype=bool)
    events = [[] for _ in ids]
    for (a, b), (c, d) in zip(xy, np.roll(xy, -1, axis=0)):
        if b != d:
            inside ^= ((b > y[:, 0]) != (d > y[:, 0])) & (x[:, 0] < a+(y[:, 0]-b)*(c-a)/(d-b))
        px, py = a-x[:, :-1], b-y[:, :-1]
        denom = dx*(d-b)-dy*(c-a)
        with np.errstate(divide='ignore', invalid='ignore'):
            t = (px*(d-b)-py*(c-a))/denom
            u = (px*dy-py*dx)/denom
        for i, k in zip(*np.where((t >= 0) & (t < 1) & (u >= 0) & (u < 1))):
            f = t[i, k]
            events[i].append(k + f*z[i, k]/((1-f)*z[i, k+1]+f*z[i, k]))
    for i, crossings in enumerate(events):
        if inside[i]:
            crossings.append(0)
        if len(crossings) % 2:
            crossings.append(tracks.shape[1]-1)
        crossings.sort()
        for start, stop in zip(crossings[::2], crossings[1::2]):
            if stop > start and np.isfinite(tracks[ids[i], int(start):int(stop)+1]).all():
                yield ids[i], start, stop
