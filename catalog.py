"""Импорт актуального каталога активных спутников CelesTrak."""
import csv
import io
import math
import os
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv
from pymongo import MongoClient, ReplaceOne

URL = 'https://celestrak.org/NORAD/elements/gp.php?GROUP=active&FORMAT=csv'
ROOT = Path(__file__).resolve().parent


def parse_catalog(text):
    # Проверяем весь ответ до изменения базы данных.
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    required = {'NORAD_CAT_ID', 'OBJECT_NAME', 'EPOCH', 'MEAN_MOTION',
                'ECCENTRICITY', 'INCLINATION', 'RA_OF_ASC_NODE',
                'ARG_OF_PERICENTER', 'MEAN_ANOMALY', 'BSTAR',
                'MEAN_MOTION_DOT', 'MEAN_MOTION_DDOT', 'EPHEMERIS_TYPE',
                'ELEMENT_SET_NO', 'REV_AT_EPOCH', 'CLASSIFICATION_TYPE'}
    if not required.issubset(reader.fieldnames or []):
        raise ValueError('Ответ CelesTrak не содержит ожидаемых полей CSV/OMM')
    records = {}
    imported_at = datetime.now(timezone.utc)
    for row in reader:
        sat_id = int(row['NORAD_CAT_ID'])
        motion = float(row['MEAN_MOTION'])
        ecc = float(row['ECCENTRICITY'])
        inc = float(row['INCLINATION'])
        if not all(map(math.isfinite, (motion, ecc, inc))) or not (motion > 0 and 0 <= ecc < 1 and 0 <= inc <= 180):
            raise ValueError(f'Некорректные параметры NORAD {sat_id}')
        epoch = datetime.fromisoformat(row['EPOCH'].replace('Z', '+00:00'))
        if epoch.tzinfo is None:
            epoch = epoch.replace(tzinfo=timezone.utc)
        # Сохраняем исходные поля OMM для последующего расчёта Skyfield.
        records[sat_id] = {'_id': sat_id, 'satellite_id': sat_id,
            'name': row['OBJECT_NAME'], 'epoch': epoch,
            'mean_motion': motion, 'eccentricity': ecc, 'inclination_deg': inc,
            'period_min': 1440 / motion, 'omm': row,
            'imported_at': imported_at}
    if len(records) < 1000:
        raise ValueError('Каталог неожиданно мал; база не изменена')
    return list(records.values())


def main():
    load_dotenv(ROOT / '.env')
    uri = os.getenv('MONGODB_URI')
    if not uri:
        raise ValueError('MONGODB_URI не найден в .env')
    print('Загрузка полного каталога активных спутников...')
    response = requests.get(URL, timeout=(15, 120))
    response.raise_for_status()
    records = parse_catalog(response.text)
    print(f'Получено уникальных спутников: {len(records)}')
    with MongoClient(uri, serverSelectionTimeoutMS=10000, socketTimeoutMS=120000) as client:
        client.admin.command('ping')
        collection = client['satellite_monitor']['satellites']
        # NORAD ID используется как уникальный _id: повторный импорт без дублей.
        for start in range(0, len(records), 500):
            batch = records[start:start + 500]
            collection.bulk_write([ReplaceOne({'_id': r['_id']}, r, upsert=True) for r in batch], ordered=False)
            print(f'Обработано: {min(start + 500, len(records))}/{len(records)}', flush=True)
        # Удаляем отсутствующие в новом каталоге записи только после успешной записи всех пакетов.
        removed = collection.delete_many({'imported_at': {'$lt': records[0]['imported_at']}})
        print(f'Удалено устаревших записей каталога: {removed.deleted_count}')
        print(f'Всего спутников в каталоге MongoDB: {collection.count_documents({})}')
        print('Коллекция positions не изменялась.')


if __name__ == '__main__':
    main()
