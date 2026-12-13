"""Тест производительности полного каталога. Только чтение MongoDB."""
import os
import math
from pathlib import Path
from time import perf_counter
from statistics import mean

from dotenv import load_dotenv
from pymongo import MongoClient
from skyfield.api import EarthSatellite, load, wgs84

REPEATS = 3


def main():
    load_dotenv(Path(__file__).resolve().parent / '.env')
    uri = os.getenv('MONGODB_URI')
    if not uri:
        raise ValueError('MONGODB_URI не найден в .env')

    # Этап 1. Подключение и чтение только необходимых полей каталога.
    with MongoClient(uri, serverSelectionTimeoutMS=10000, socketTimeoutMS=60000) as client:
        client.admin.command('ping')
        print('MongoDB подключена!', flush=True)
        start = perf_counter()
        rows = list(client['satellite_monitor']['satellites'].find({}, {'omm': 1}))
        read_time = perf_counter() - start
    print(f'Загружено: {len(rows)} | Чтение: {read_time:.3f} с', flush=True)
    if not rows:
        raise RuntimeError('Каталог пуст. Сначала запустите catalog.py')

    # Этап 2. Создаём модели один раз и оставляем их в памяти.
    ts = load.timescale()
    start = perf_counter()
    satellites = []
    model_errors = 0
    for row in rows:
        try:
            satellites.append(EarthSatellite.from_omm(ts, row['omm']))
        except Exception as exc:
            model_errors += 1
            if model_errors <= 5:
                print(f'Ошибка модели ID {row.get("_id")}: {type(exc).__name__}')
    model_time = perf_counter() - start
    print(f'Моделей: {len(satellites)} | Ошибок: {model_errors} | Время: {model_time:.3f} с', flush=True)
    if not satellites:
        raise RuntimeError('Не удалось создать ни одной модели')

    # Этап 3. Три независимых расчёта без записи в базу и JSON.
    durations = []
    for cycle in range(1, REPEATS + 1):
        t = ts.now()  # Одинаковый момент времени для всех спутников цикла.
        start = perf_counter()
        results = []
        errors = 0
        for sat in satellites:
            try:
                position = sat.at(t)
                if position.message is not None:
                    raise ValueError('Ошибка SGP4')
                point = wgs84.geographic_position_of(position)
                lat = float(point.latitude.degrees)
                lon = float(point.longitude.degrees)
                height = float(point.elevation.km)
                speed = math.hypot(*position.velocity.km_per_s)
                if not (all(math.isfinite(v) for v in (lat, lon, height, speed))
                        and -90 <= lat <= 90 and -180 <= lon <= 180
                        and height > 0 and speed > 0):
                    raise ValueError('Некорректные координаты')
                results.append((sat.model.satnum, lat, lon, height, speed))
            except Exception as exc:
                errors += 1
                if errors <= 5:
                    print(f'Ошибка расчёта ID {sat.model.satnum}: {type(exc).__name__}')
        duration = perf_counter() - start
        durations.append(duration)
        print(f'Цикл {cycle}: {duration:.3f} с | Успешно: {len(results)} | Ошибок: {errors}', flush=True)
        if cycle == 1:
            iss = next((r for r in results if r[0] == 25544), None)
            if iss:
                _, lat, lon, height, speed = iss
                print(f'МКС: {lat:.3f}°, {lon:.3f}° | H={height:.2f} км | V={speed:.3f} км/с')
    print('\n========== ИТОГИ ==========')
    print(f'Чтение каталога: {read_time:.3f} с')
    print(f'Создание моделей: {model_time:.3f} с')
    print(f'Среднее время расчёта: {mean(durations):.3f} с')
    print(f'Первый расчёт: {durations[0]:.3f} с')
    print(f'Чтение + модели + первый расчёт: {read_time + model_time + durations[0]:.3f} с')
    print('Запись в MongoDB не выполнялась.')


if __name__ == '__main__':
    main()
