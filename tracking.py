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

    def positions(self, seconds):
        t = self.ts.from_datetimes([datetime.fromtimestamp(int(s), timezone.utc) for s in seconds])
        with self.lock:
            errors, r, v = self.models.sgp4(t.whole, t.ut1_fraction - t.dut1/86400)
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

    def predict(self, vertices, start, minutes):
        times = np.arange(start, start+minutes*60+1, 20)
        states = self.positions(times)
        tracks = unit(states[..., 0], states[..., 1])
        results = []
        for i, enter, leave in intervals(tracks, vertices):
            pos = states[i]
            k = min(int(enter), len(times)-2)
            h, speed = pos[k, 2:] + (pos[k+1, 2:]-pos[k, 2:])*(enter-k)
            if np.isfinite(h+speed):
                results.append([self.meta[i][0], start+round(enter*20), start+round(leave*20),
                                round(h, 2), round(speed, 4)])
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
