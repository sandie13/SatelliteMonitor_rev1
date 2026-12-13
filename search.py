"""Поиск по текущему снимку и накопленной истории спутников."""
import re
from analyze_db import build_filter


def current_search(rows, bounds, altitude, speed, name='', satellite_id=None):
    # Прямоугольник задаётся широтами и долготами, включая границы.
    south, north, west, east = bounds or (-90, 90, -180, 180)
    altitude = altitude or (-float("inf"), float("inf"))
    speed = speed or (-float("inf"), float("inf"))
    return [r for r in rows if
            south <= r['latitude'] <= north and west <= r['longitude'] <= east
            and altitude[0] <= r['altitude_km'] <= altitude[1]
            and speed[0] <= r['speed_km_s'] <= speed[1]
            and name.casefold() in r['name'].casefold()
            and (satellite_id is None or r['satellite_id'] == satellite_id)]


def history_search(collection, bounds, altitude, speed, start, end,
                   name='', satellite_id=None, limit=1000):
    # Используем временной индекс и существующий конструктор запроса.
    # Числовые границы обеспечивают ту же геометрию, что и текущий поиск.
    altitude = altitude or (None, None)
    speed = speed or (None, None)
    query = build_filter(start_time=start, end_time=end,
                         min_altitude=altitude[0], max_altitude=altitude[1],
                         min_speed=speed[0], max_speed=speed[1], satellite_id=satellite_id)
    if bounds is not None:
        south, north, west, east = bounds
        query['latitude'] = {'$gte': south, '$lte': north}
        query['longitude'] = {'$gte': west, '$lte': east}
    if name:
        query['name'] = {'$regex': re.escape(name), '$options': 'i'}
    # Считаем все совпадения, а не только строки ограниченной таблицы.
    stats = list(collection.aggregate([
        {'$match': query},
        {'$group': {'_id': '$satellite_id', 'count': {'$sum': 1}}},
    ], maxTimeMS=15000))
    rows = list(collection.find(query, {'_id': 0}).sort('timestamp', -1).limit(limit).max_time_ms(15000))
    return rows, sum(r['count'] for r in stats), len(stats), [r['_id'] for r in stats]
