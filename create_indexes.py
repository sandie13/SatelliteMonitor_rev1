
import os
from dotenv import load_dotenv
from pymongo import MongoClient, ASCENDING, GEOSPHERE

# Загружаем переменные окружения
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

    # 1. Пространственный индекс
    # Поиск спутников внутри географической зоны
    index = collection.create_index([
        ("location", GEOSPHERE)
    ])
    print(f"Индекс создан или уже существует: {index}")

    # 2. Временной индекс
    # Поиск записей за определённый период времени
    index = collection.create_index([
        ("timestamp", ASCENDING)
    ])
    print(f"Индекс создан или уже существует: {index}")

    # 3. Составной индекс спутника и времени
    # Получение истории движения конкретного спутника
    index = collection.create_index([
        ("satellite_id", ASCENDING),
        ("timestamp", ASCENDING)
    ])
    print(f"Индекс создан или уже существует: {index}")

    # 4. Пространственно-временной индекс
    # Поиск спутников в заданной зоне за определённое время
    index = collection.create_index([
        ("location", GEOSPHERE),
        ("timestamp", ASCENDING)
    ])
    print(f"Индекс создан или уже существует: {index}")

    # Выводим список всех индексов коллекции
    print("\nСписок индексов:")

    for index in collection.list_indexes():
        print(index["name"], index["key"])

finally:
    # Закрываем подключение
    client.close()
    print("\nПодключение к MongoDB закрыто.")
