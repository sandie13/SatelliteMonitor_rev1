#curl.exe --noproxy "*" https://api.ipify.org
import os
import time
import math
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from dotenv import load_dotenv
from pymongo import MongoClient
from skyfield.api import load, wgs84, EarthSatellite


# ==================================================
# НАСТРОЙКИ ПРОГРАММЫ
# ==================================================

# Количество отслеживаемых спутников
HISTORY_COUNT = 1000

# Желаемый интервал между циклами в секундах
UPDATE_INTERVAL = 5

# Интервал сохранения истории
HISTORY_INTERVAL = 10
CACHE = Path(__file__).resolve().parent / "latest_positions.json"

# Подробный вывод координат каждого спутника (True — включить)
VERBOSE = False

# Источник орбитальных данных активных спутников
TLE_URL = (
    "https://celestrak.org/NORAD/elements/"
    "gp.php?GROUP=active&FORMAT=tle"
)


# ==================================================
# ПОДКЛЮЧЕНИЕ К MONGODB
# ==================================================

# Загружаем переменные окружения из файла .env
load_dotenv()

uri = os.getenv("MONGODB_URI")

if not uri:
    raise ValueError("MONGODB_URI не найден в файле .env")

# Создаём подключение к MongoDB
client = MongoClient(
    uri,
    serverSelectionTimeoutMS=10000,
    socketTimeoutMS=15000
)

# Выбираем базу данных и коллекцию
db = client["satellite_monitor"]
collection = db["positions"]

# Счётчики выполненных циклов и сохранённых документов
cycle_count = 0
total_measurements = 0
executor = ThreadPoolExecutor(max_workers=1)
pending = None
next_write = 0
reported_errors = set()

def report_skip(satellite, reason):
    key = (satellite.model.satnum, str(reason))
    if key not in reported_errors:
        reported_errors.add(key)
        print(f"[SGP4] NORAD {key[0]} | {satellite.name} | {reason}", flush=True)


def publish_cache(batch, skipped):
    # Атомарная замена: читатель не увидит частично записанный JSON.
    payload = {"satellites": [dict(row, timestamp=row["timestamp"].isoformat())
                              for row in batch], "skipped": skipped}
    temp = CACHE.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(temp, CACHE)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.01)


def save_history(batch):
    started = time.perf_counter()
    result = collection.insert_many(batch)
    return len(result.inserted_ids), time.perf_counter() - started


def report_write(future):
    global total_measurements
    try:
        count, duration = future.result()
        total_measurements += count
        print(f"[MongoDB] Сохранено: {count} | Запись: {duration:.3f} с | Всего: {total_measurements}", flush=True)
    except Exception as exc:
        print(f"[MongoDB] Ошибка записи: {type(exc).__name__}. Пакет мог быть записан частично.", flush=True)


try:

    # Проверяем подключение к базе данных
    client.admin.command("ping")

    print("MongoDB подключена!")


    # ==================================================
    # ЗАГРУЗКА ОРБИТАЛЬНЫХ ДАННЫХ
    # ==================================================

    # Загружаем полный каталог один раз при запуске.
    ts = load.timescale()
    satellites = []
    for row in db["satellites"].find({"inactive": {"$ne": True}}, {"omm": 1}).sort("_id", 1):
        try:
            satellites.append(EarthSatellite.from_omm(ts, row["omm"]))
        except Exception as exc:
            print(f"Ошибка модели {row['_id']}: {type(exc).__name__}")
    if not satellites:
        raise RuntimeError("Каталог пуст: запустите catalog.py")
    # Фиксированная выборка истории: МКС и первые NORAD ID.
    satellites.sort(key=lambda sat: (sat.model.satnum != 25544, sat.model.satnum))
    history_ids = {sat.model.satnum for sat in satellites[:HISTORY_COUNT]}
    print(f"Моделей: {len(satellites)} | История: {len(history_ids)}", flush=True)

    # ==================================================
    # ПОДГОТОВКА К СБОРУ ДАННЫХ
    # ==================================================

    # Создаём объект шкалы времени Skyfield
    # Запоминаем момент запуска мониторинга
    start_time = time.perf_counter()

    print("\nНачало мониторинга спутников")
    print("Для остановки нажмите Ctrl+C")


    # ==================================================
    # ОСНОВНОЙ ЦИКЛ МОНИТОРИНГА
    # ==================================================

    while True:

        # Запоминаем время начала текущего цикла
        cycle_start = time.perf_counter()

        # Получаем текущее время один раз для всех спутников
        current_time = ts.now()

        # Преобразуем время Skyfield в объект datetime (UTC)
        timestamp = current_time.utc_datetime()

        # Время, прошедшее с начала мониторинга
        elapsed_seconds = round(
            cycle_start - start_time, 2
        )

        # Создаём пустой список документов текущего цикла
        batch = []

        # Засекаем время вычисления координат и подготовки документов
        calculation_start = time.perf_counter()

        # Рассчитываем параметры каждого спутника
        for satellite in satellites:

            # Рассчитываем положение спутника
            position = satellite.at(current_time)

            # Получаем географические координаты спутника
            # и его высоту над эллипсоидом WGS84
            if position.message is not None:
                report_skip(satellite, position.message)
                continue
            point = wgs84.geographic_position_of(position)
            latitude_obj, longitude_obj = point.latitude, point.longitude

            latitude = float(latitude_obj.degrees)
            longitude = float(longitude_obj.degrees)

            # Рассчитываем высоту спутника над Землёй
            height = float(point.elevation.km)

            # Получаем составляющие вектора скорости
            velocity = position.velocity.km_per_s

            # Рассчитываем модуль вектора скорости
            speed = math.sqrt(
                velocity[0] ** 2
                + velocity[1] ** 2
                + velocity[2] ** 2
            )

            # Пропускаем некорректные результаты расчёта
            if not all(
                math.isfinite(value)
                for value in (latitude, longitude, height, speed)
            ):
                report_skip(satellite, "NaN или Inf")
                continue

            # Формируем документ для MongoDB
            measurement = {
                "satellite_id": satellite.model.satnum,
                "name": satellite.name,
                "timestamp": timestamp,
                "elapsed_seconds": elapsed_seconds,
                "latitude": latitude,
                "longitude": longitude,
                "altitude_km": height,
                "speed_km_s": speed,
                "tle_epoch": satellite.epoch.utc_strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),

                # Географические координаты в формате GeoJSON
                # Используются для пространственных запросов MongoDB
                "location": {
                    "type": "Point",
                    "coordinates": [longitude, latitude]
                }
            }
            # Проверяем корректность рассчитанных параметров
            if not (
                    math.isfinite(measurement["latitude"])
                    and math.isfinite(measurement["longitude"])
                    and math.isfinite(measurement["altitude_km"])
                    and math.isfinite(measurement["speed_km_s"])
                    and -90 <= measurement["latitude"] <= 90
                    and -180 <= measurement["longitude"] <= 180
                    and measurement["altitude_km"] > 0
                    and measurement["speed_km_s"] > 0
            ):
                report_skip(satellite, "Параметры вне допустимого диапазона")
                continue

            # Добавляем корректный документ в общий пакет
            batch.append(measurement)

        calculation_duration = time.perf_counter() - calculation_start

        # Публикуем актуальные координаты независимо от MongoDB.
        cache_start = time.perf_counter()
        try:
            publish_cache(batch, len(satellites) - len(batch))
        except PermissionError:
            print("[WARNING] Кэш занят; сохраняем предыдущий снимок", flush=True)
        cache_duration = time.perf_counter() - cache_start

        # Забираем результат предыдущей фоновой записи, если она закончилась.
        if pending is not None and pending.done():
            report_write(pending)
            pending = None

        # Не создаём бесконечную очередь, если база не успевает.
        if cycle_start >= next_write:
            next_write = cycle_start + HISTORY_INTERVAL
            if pending is not None:
                print("[WARNING] Пакет истории пропущен: предыдущая запись ещё выполняется", flush=True)
            elif any(row["satellite_id"] in history_ids for row in batch):
                pending = executor.submit(save_history, [row for row in batch if row["satellite_id"] in history_ids])
        cycle_count += 1

        # При необходимости выводим координаты каждого спутника
        if VERBOSE:
            for measurement in batch:
                print(
                    f"{measurement['name']:<25} | "
                    f"Lat: {measurement['latitude']:>8.3f} | "
                    f"Lon: {measurement['longitude']:>8.3f} | "
                    f"H: {measurement['altitude_km']:>8.2f} км | "
                    f"V: {measurement['speed_km_s']:.3f} км/с"
                )

        # Время активной работы цикла без ожидания следующего запуска
        work_duration = time.perf_counter() - cycle_start
        print(
            f"\nЦикл №{cycle_count} | UTC: {timestamp}\n"
            f"Спутников: {len(satellites)} | В кэше: {len(batch)} | "
            f"Пропущено: {len(satellites) - len(batch)}\n"
            f"Расчёт координат: {calculation_duration:.3f} с\n"
            f"Обновление кэша: {cache_duration:.3f} с\n"
            f"Время работы цикла: {work_duration:.3f} с\n"
            f"Всего записано: {total_measurements}",
            flush=True
        )

        # Учитываем также время вывода статистики в терминал
        cycle_duration = time.perf_counter() - cycle_start
        if cycle_duration > UPDATE_INTERVAL:
            print(f"[WARNING] Интервал превышен на "
                  f"{cycle_duration - UPDATE_INTERVAL:.3f} с", flush=True)
        else:
            print("[OK] Интервал сбора соблюдён", flush=True)

        cycle_duration = time.perf_counter() - cycle_start

        # Компенсируем время вычислений и записи в базу,
        # чтобы интервал между циклами был близок к заданному
        sleep_time = max(
            0, UPDATE_INTERVAL - cycle_duration
        )

        time.sleep(sleep_time)


except KeyboardInterrupt:

    print("\nСбор данных завершён пользователем.")


finally:

    # Дожидаемся уже запущенной записи перед закрытием подключения.
    executor.shutdown(wait=True)
    if pending is not None:
        report_write(pending)

    # Выводим итоговую статистику текущего запуска
    print("\n========== ИТОГИ МОНИТОРИНГА ==========")

    print(f"Выполнено циклов: {cycle_count}")
    print(f"Сохранено документов: {total_measurements}")

    # Закрываем подключение к MongoDB
    client.close()

    print("Подключение к MongoDB закрыто.")
