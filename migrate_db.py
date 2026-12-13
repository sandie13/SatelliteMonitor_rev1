
import os
from dotenv import load_dotenv
from pymongo import MongoClient

# Загружаем настройки подключения из файла .env
load_dotenv()
uri = os.getenv("MONGODB_URI")

if not uri:
    raise ValueError("Не задан MONGODB_URI")

# Подключаемся к MongoDB
client = MongoClient(uri, serverSelectionTimeoutMS=10000)

try:
    client.admin.command("ping")
    print("MongoDB подключена!")

    # Выбираем базу данных и коллекцию
    db = client["satellite_monitor"]
    collection = db["positions"]

    # Ищем старые документы без поля location
    # с корректными числовыми координатами
    query = {
        "location": {"$exists": False},
        "latitude": {
            "$type": "number",
            "$gte": -90,
            "$lte": 90
        },
        "longitude": {
            "$type": "number",
            "$gte": -180,
            "$lte": 180
        }
    }

    count = collection.count_documents(query)
    print(f"Документов для обновления: {count}")

    # Добавляем GeoJSON на основании существующих координат
    result = collection.update_many(
        query,
        [
            {
                "$set": {
                    "location": {
                        "type": "Point",
                        "coordinates": [
                            "$longitude",
                            "$latitude"
                        ]
                    }
                }
            }
        ]
    )

    # Выводим результаты обновления
    print(f"Обновлено документов: {result.modified_count}")

    # Проверяем количество документов без GeoJSON
    remaining = collection.count_documents(
        {"location": {"$exists": False}}
    )

    print(f"Осталось без GeoJSON: {remaining}")
    print("Миграция завершена!")

finally:
    client.close()
    print("Подключение к MongoDB закрыто.")
