
import os
from dotenv import load_dotenv
from pymongo import MongoClient

# Загружаем настройки подключения
load_dotenv()
uri = os.getenv("MONGODB_URI")

if not uri:
    raise ValueError("Не найдена переменная MONGODB_URI")

# Подключаемся к MongoDB
client = MongoClient(uri, serverSelectionTimeoutMS=10000)

try:
    client.admin.command("ping")
    print("MongoDB подключена!")

    collection = client["satellite_monitor"]["positions"]

    # Условие поиска некорректных документов
    query = {"altitude_km": 0}

    # Подсчитываем количество документов до очистки
    total_before = collection.count_documents({})
    invalid_count = collection.count_documents(query)

    print(f"Всего документов: {total_before}")
    print(f"Документов с нулевой высотой: {invalid_count}")

    # Запрашиваем подтверждение удаления
    if invalid_count > 0:
        confirm = input("Удалить некорректные документы? (y/n): ")

        if confirm.lower() == "y":

            # Удаляем все документы с нулевой высотой
            result = collection.delete_many(query)

            print(f"Удалено документов: {result.deleted_count}")

        else:
            print("Удаление отменено.")

    # Проверяем состояние базы после очистки
    print("\n========== РЕЗУЛЬТАТ ==========")

    print(f"Осталось некорректных документов: "
          f"{collection.count_documents(query)}")

    print(f"Всего документов в базе: "
          f"{collection.count_documents({})}")

finally:
    client.close()
    print("Подключение к MongoDB закрыто.")
