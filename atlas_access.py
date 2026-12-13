import os
import requests
from dotenv import load_dotenv

# Загружаем настройки из файла .env
load_dotenv()

CLIENT_ID = os.getenv("ATLAS_CLIENT_ID")
CLIENT_SECRET = os.getenv("ATLAS_CLIENT_SECRET")
PROJECT_ID = os.getenv("ATLAS_PROJECT_ID")

# Проверяем наличие необходимых переменных
if not all([CLIENT_ID, CLIENT_SECRET, PROJECT_ID]):
    raise ValueError("Не заполнены настройки Atlas API в .env")

# Создаём HTTP-сессию без использования прокси
session = requests.Session()
session.trust_env = False


# Получаем текущий публичный IP-адрес
def get_public_ip():
    response = session.get(
        "https://api.ipify.org",
        timeout=15
    )

    response.raise_for_status()
    return response.text.strip()


# Получаем токен авторизации MongoDB Atlas
def get_access_token():
    response = session.post(
        "https://cloud.mongodb.com/api/oauth/token",
        auth=(CLIENT_ID, CLIENT_SECRET),
        data={"grant_type": "client_credentials"},
        timeout=15
    )

    response.raise_for_status()

    return response.json()["access_token"]


# Получаем список разрешённых IP-адресов базы данных
def get_access_list(token):
    url = (
        "https://cloud.mongodb.com/api/atlas/v2/"
        f"groups/{PROJECT_ID}/accessList"
    )

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.atlas.2023-01-01+json"
    }

    response = session.get(
        url,
        headers=headers,
        timeout=15
    )

    print(f"Код ответа Atlas API: {response.status_code}")

    response.raise_for_status()

    return response.json()


# Проверяем работу модуля при самостоятельном запуске
if __name__ == "__main__":

    try:
        ip = get_public_ip()
        print(f"Текущий публичный IP: {ip}")

        token = get_access_token()
        print("Токен авторизации успешно получен!")

        access_list = get_access_list(token)
        print("Доступ к Atlas API получен!")

        print("\nСписок разрешённых адресов:")

        for entry in access_list.get("results", []):
            address = entry.get("cidrBlock") or entry.get("ipAddress")
            print(address)

    except requests.RequestException as error:
        print(f"Ошибка подключения к Atlas API: {error}")