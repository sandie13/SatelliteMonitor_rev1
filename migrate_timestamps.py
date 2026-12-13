
import os
from dotenv import load_dotenv
from pymongo import MongoClient

# Загружаем переменные окружения из файла .env
load_dotenv()

# Получаем строку подключения к MongoDB
uri = os.getenv("MONGODB_URI")

if not uri:
    raise ValueError("Не найдена переменная MONGODB_URI")

# Подключаемся к MongoDB
client = MongoClient(uri, serverSelectionTimeoutMS=10000)

try:
    # Проверяем подключение
    client.admin.command("ping")
    print("MongoDB подключена!")

    # Выбираем базу данных и коллекцию
    db = client["satellite_monitor"]
    collection = db["positions"]

    # Находим документы, в которых дата хранится как строка
    query = {
        "timestamp": {"$type": "string"}
    }

    # Подсчитываем количество старых документов
    count = collection.count_documents(query)
    print(f"Документов для обновления: {count}")

    # Преобразуем текстовые даты в BSON Date
    # Преобразование выполняется на стороне MongoDB
    result = collection.update_many(
        query,
        [
            {
                "$set": {
                    "timestamp": {
                        "$dateFromString": {
                            "dateString": "$timestamp",
                            "format": "%Y-%m-%d %H:%M:%S",
                            "timezone": "UTC"
                        }
                    }
                }
            }
        ]
    )

    print(f"Обновлено документов: {result.modified_count}")

    # Проверяем количество оставшихся текстовых дат
    remaining = collection.count_documents(query)
    print(f"Осталось текстовых дат: {remaining}")

    # Подсчитываем документы с правильным типом даты
    valid = collection.count_documents({
        "timestamp": {"$type": "date"}
    })

    print(f"Документов с BSON Date: {valid}")
    print(f"Всего документов: {collection.count_documents({})}")

    if remaining == 0:
        print("Миграция завершена!")
    else:
        print("Миграция выполнена не полностью!")

finally:
    # Закрываем подключение к MongoDB
    client.close()
    print("Подключение к MongoDB закрыто.")
