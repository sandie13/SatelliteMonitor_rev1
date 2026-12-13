
import os
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv
from pymongo import MongoClient


# ==================================================
# 1. ОБЩАЯ СТАТИСТИКА БАЗЫ ДАННЫХ
# ==================================================

def get_general_stats(collection):

    # Формируем запрос на получение общей статистики
    pipeline = [
        {
            "$group": {
                "_id": None,
                "total": {"$sum": 1},
                "satellites": {"$addToSet": "$satellite_id"},
                "first_timestamp": {"$min": "$timestamp"},
                "last_timestamp": {"$max": "$timestamp"}
            }
        },
        {
            "$project": {
                "_id": 0,
                "total": 1,
                "satellite_count": {"$size": "$satellites"},
                "first_timestamp": 1,
                "last_timestamp": 1
            }
        }
    ]

    # Выполняем агрегацию в MongoDB
    result = list(collection.aggregate(pipeline))

    return result[0] if result else None


# ==================================================
# 2. СТАТИСТИКА ПО КАЖДОМУ СПУТНИКУ
# ==================================================

def get_satellite_stats(collection, query=None):

    # Если условия поиска не заданы,
    # анализируем все документы
    if query is None:
        query = {}

    pipeline = [
        {
            "$match": query
        },
        {
            "$group": {
                "_id": "$satellite_id",
                "name": {"$first": "$name"},
                "count": {"$sum": 1},
                "avg_altitude": {"$avg": "$altitude_km"},
                "min_altitude": {"$min": "$altitude_km"},
                "max_altitude": {"$max": "$altitude_km"},
                "avg_speed": {"$avg": "$speed_km_s"},
                "min_speed": {"$min": "$speed_km_s"},
                "max_speed": {"$max": "$speed_km_s"}
            }
        },
        {
            "$sort": {"name": 1}
        }
    ]

    return list(collection.aggregate(pipeline))


# ==================================================
# 3. ФОРМИРОВАНИЕ УСЛОВИЙ ПОИСКА
# ==================================================

def build_filter(
        polygon=None,
        start_time=None,
        end_time=None,
        min_altitude=None,
        max_altitude=None,
        min_speed=None,
        max_speed=None,
        satellite_id=None
):

    query = {}

    # Пространственная фильтрация
    if polygon is not None:
        query["location"] = {
            "$geoWithin": {
                "$geometry": {
                    "type": "Polygon",
                    "coordinates": [polygon]
                }
            }
        }

    # Фильтрация по времени
    if start_time is not None or end_time is not None:

        query["timestamp"] = {}

        if start_time is not None:
            query["timestamp"]["$gte"] = start_time

        if end_time is not None:
            query["timestamp"]["$lte"] = end_time

    # Фильтрация по высоте
    if min_altitude is not None or max_altitude is not None:

        query["altitude_km"] = {}

        if min_altitude is not None:
            query["altitude_km"]["$gte"] = min_altitude

        if max_altitude is not None:
            query["altitude_km"]["$lte"] = max_altitude

    # Фильтрация по скорости
    if min_speed is not None or max_speed is not None:

        query["speed_km_s"] = {}

        if min_speed is not None:
            query["speed_km_s"]["$gte"] = min_speed

        if max_speed is not None:
            query["speed_km_s"]["$lte"] = max_speed

    # Фильтрация по идентификатору спутника
    if satellite_id is not None:
        query["satellite_id"] = satellite_id

    return query


# ==================================================
# 4. АНАЛИЗ ОТФИЛЬТРОВАННЫХ ДАННЫХ
# ==================================================

def get_filtered_stats(collection, query):

    # Получаем статистику по спутникам,
    # соответствующим условиям поиска
    satellites = get_satellite_stats(collection, query)

    # Считаем общее количество найденных измерений
    total = sum(item["count"] for item in satellites)

    return {
        "total": total,
        "satellite_count": len(satellites),
        "satellites": satellites
    }


# ==================================================
# 5. ВЫВОД СТАТИСТИКИ В КОНСОЛЬ
# ==================================================

def print_satellite_stats(stats):

    if not stats:
        print("Спутники не найдены.")
        return

    print(
        f"{'Спутник':<30} | "
        f"{'Записей':>8} | "
        f"{'H ср., км':>10} | "
        f"{'H мин., км':>10} | "
        f"{'H макс., км':>11} | "
        f"{'V ср., км/с':>11}"
    )

    print("-" * 100)

    for item in stats:
        print(
            f"{item['name']:<30} | "
            f"{item['count']:>8} | "
            f"{item['avg_altitude']:>10.2f} | "
            f"{item['min_altitude']:>10.2f} | "
            f"{item['max_altitude']:>11.2f} | "
            f"{item['avg_speed']:>11.3f}"
        )


# ==================================================
# 6. ОСНОВНАЯ ФУНКЦИЯ ПРОГРАММЫ
# ==================================================

def main():

    # Загружаем настройки из файла .env
    load_dotenv()
    uri = os.getenv("MONGODB_URI")

    if not uri:
        raise ValueError("Не найдена переменная MONGODB_URI")

    # Подключаемся к MongoDB
    client = MongoClient(
        uri,
        serverSelectionTimeoutMS=10000,
        tz_aware=True
    )

    try:

        client.admin.command("ping")
        print("MongoDB подключена!")

        collection = client["satellite_monitor"]["positions"]

        # ------------------------------------------
        # Общая статистика
        # ------------------------------------------

        print("\n========== ОБЩАЯ СТАТИСТИКА ==========")

        general = get_general_stats(collection)

        if general is None:
            print("База данных пуста.")
            return

        print(f"Всего документов: {general['total']}")
        print(f"Уникальных спутников: {general['satellite_count']}")
        print(f"Начало наблюдений: {general['first_timestamp']}")
        print(f"Конец наблюдений: {general['last_timestamp']}")

        # ------------------------------------------
        # Статистика по каждому спутнику
        # ------------------------------------------

        print("\n========== СТАТИСТИКА ПО СПУТНИКАМ ==========")

        satellite_stats = get_satellite_stats(collection)

        print_satellite_stats(satellite_stats)

        # ------------------------------------------
        # Задаём географическую область
        # ------------------------------------------

        # Прямоугольная область, охватывающая
        # значительную часть Европы
        # Формат координат: [долгота, широта]

        polygon = [
            [-15, 35],
            [45, 35],
            [45, 72],
            [-15, 72],
            [-15, 35]
        ]

        # Определяем временной диапазон
        end_time = datetime.now(timezone.utc)
        start_time = end_time - timedelta(hours=24)

        # Формируем комбинированный запрос
        query = build_filter(
            polygon=polygon,
            start_time=start_time,
            end_time=end_time,
            min_altitude=500,
            max_altitude=2000,
            min_speed=7
        )

        # Выполняем анализ
        result = get_filtered_stats(collection, query)

        print("\n========== АНАЛИЗ ГЕОГРАФИЧЕСКОЙ ЗОНЫ ==========")

        print("Область: часть Европы")
        print("Период: последние 24 часа")
        print("Высота: от 500 до 2000 км")
        print("Скорость: от 7 км/с")

        print(f"\nНайдено документов: {result['total']}")
        print(f"Уникальных спутников: {result['satellite_count']}")

        print_satellite_stats(result["satellites"])

    finally:

        client.close()
        print("\nПодключение к MongoDB закрыто.")


# Запускаем main только при непосредственном
# запуске файла analyze_db.py

if __name__ == "__main__":
    main()
