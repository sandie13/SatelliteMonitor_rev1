
import os

from dotenv import load_dotenv
from pymongo import MongoClient

# Загружаем переменные из файла .env
load_dotenv()

# Получаем строку подключения
uri = os.getenv("MONGODB_URI")

if not uri:
    raise ValueError("Не найдена переменная MONGODB_URI в файле .env")

# Подключаемся к MongoDB
client = MongoClient(uri, serverSelectionTimeoutMS=10000)

try:
    client.admin.command("ping")
    print("Успешное подключение к MongoDB!")

    db = client["satellite_monitor"]
    collection = db["positions"]

    print("База данных: satellite_monitor")
    print("Коллекция: positions")

finally:
    client.close()
