
import os
import json
import time
from pathlib import Path
import streamlit as st
import streamlit.components.v1 as components
from datetime import datetime, timezone, timedelta
import pandas as pd
from search import current_search, history_search
from analytics import render_analytics

from dotenv import load_dotenv
from pymongo import MongoClient


# ==========================================
# НАСТРОЙКА ИНТЕРФЕЙСА
# ==========================================

st.set_page_config(
    page_title="SatelliteMonitor",
    page_icon="🛰️",
    layout="wide"
)

st.title("🛰️ SatelliteMonitor")

st.write(
    "Информационная система мониторинга и анализа "
    "пространственно-временных данных об искусственных "
    "спутниках Земли."
)


# ==========================================
# ПОДКЛЮЧЕНИЕ К MONGODB
# ==========================================

# Загружаем переменные окружения из файла .env
load_dotenv(Path(__file__).resolve().parent / ".env")


# Сохраняем подключение между обновлениями интерфейса,
# чтобы не создавать новое подключение каждый раз
@st.cache_resource
def connect_to_mongodb():

    uri = os.getenv("MONGODB_URI")

    if not uri:
        raise ValueError("Не задана переменная MONGODB_URI")

    client = MongoClient(
        uri,
        serverSelectionTimeoutMS=10000,
        tz_aware=True
    )

    # Проверяем доступность базы данных
    client.admin.command("ping")

    return client


# MongoDB используется только для статистики истории.
# При ошибке подключения карта продолжает работать.
collection = None
total_documents = None
mongo_available = False
try:
    client = connect_to_mongodb()
    db = client["satellite_monitor"]
    collection = db["positions"]
    # Быстрая оценка количества документов без сканирования истории.
    total_documents = collection.estimated_document_count(maxTimeMS=3000)
    mongo_available = True
except Exception:
    pass

# ==========================================
# ПОЛУЧЕНИЕ АКТУАЛЬНЫХ КООРДИНАТ ИЗ КЭША
# ==========================================

cache_path = Path(__file__).resolve().parent / "latest_positions.json"
latest_positions = []
cache_status = "Ожидание первого расчёта координат."
try:
    payload = json.loads(cache_path.read_text(encoding="utf-8"))
    latest_positions = payload["satellites"]
    if not isinstance(latest_positions, list):
        raise ValueError("Некорректный формат кэша")
    cache_status = ("Кэш устарел: проверьте сборщик данных."
                    if time.time() - cache_path.stat().st_mtime > 15 else None)
except FileNotFoundError:
    latest_positions = []
except (OSError, ValueError, KeyError, TypeError):
    latest_positions = []
    cache_status = "Кэш временно недоступен. Обновите данные."

total_satellites = len(latest_positions)


# ==========================================
# ОБЩАЯ ИНФОРМАЦИЯ
# ==========================================

col1, col2, col3 = st.columns(3)

col1.metric("Спутников в снимке", total_satellites)
col2.metric("Документов (оценка)", total_documents if total_documents is not None else "—")
col3.metric("База данных", "MongoDB")

if mongo_available:
    st.success("Подключение к MongoDB установлено")
else:
    st.warning("Статистика MongoDB недоступна. Карта работает независимо.")
if cache_status:
    st.info(cache_status)

# Кнопка ручного обновления данных
if "map_revision" not in st.session_state:
    st.session_state.map_revision = 0
if st.button("🔄 Обновить данные"):
    st.session_state.map_revision += 1
    st.rerun()


# ==========================================
# ВКЛАДКИ ПРИЛОЖЕНИЯ
# ==========================================

tab1, tab2, tab3 = st.tabs([
    "Карта спутников",
    "Аналитика",
    "Пространственный поиск"
])


# ==========================================
# КАРТА СПУТНИКОВ
# ==========================================

with tab1:

    st.header("Карта спутников")

    st.caption(
        "Актуальные рассчитанные положения спутников. "
        "Нажмите на спутник для просмотра информации."
    )

    # HTTP-сервер запускается автоматически из run.py.
    # Загружаем готовую страницу Cesium через iframe.
    # Токен Cesium подставляется сервером при загрузке страницы.
    components.iframe(
        src=f"http://localhost:8000/cesium_standalone.html?v={st.session_state.map_revision}",
        height=800,
        scrolling=False
    )


# ==========================================
# АНАЛИТИКА
# ==========================================

with tab2:

    st.header("Анализ данных")

    render_analytics(latest_positions, collection if mongo_available else None, cache_status)


# ==========================================
# ПРОСТРАНСТВЕННЫЙ ПОИСК
# ==========================================

with tab3:

    st.header("Пространственно-временной поиск")

    mode = st.radio("Источник данных", ["Текущий снимок", "История MongoDB"], horizontal=True)
    kind = st.radio("Тип поиска", ["По спутнику", "По параметрам"], horizontal=True)
    with st.form("satellite_search"):
        name = st.text_input("Название (или часть названия)")
        norad = st.text_input("NORAD ID (необязательно)")
        if kind == "По параметрам":
            a, b = st.columns(2)
            south = a.number_input("Минимальная широта", -90.0, 90.0, -90.0)
            north = b.number_input("Максимальная широта", -90.0, 90.0, 90.0)
            west = a.number_input("Минимальная долгота", -180.0, 180.0, -180.0)
            east = b.number_input("Максимальная долгота", -180.0, 180.0, 180.0)
            hmin = a.number_input("Минимальная высота, км", min_value=0.0, value=0.0)
            hmax = b.number_input("Максимальная высота, км", min_value=0.0, value=100000.0)
            vmin = a.number_input("Минимальная скорость, км/с", min_value=0.0, value=0.0)
            vmax = b.number_input("Максимальная скорость, км/с", min_value=0.0, value=20.0)
        else:
            st.caption("Поиск по имени или NORAD ID без географических ограничений.")
        hours = st.number_input("История за последние N часов", 1, 168, 1) if mode == "История MongoDB" else 1
        submit = st.form_submit_button("Найти спутники")
    if submit:
        try:
            if kind == "По параметрам" and (south > north or west > east or hmin > hmax or vmin > vmax):
                raise ValueError("Минимальные границы должны быть не больше максимальных.")
            sid = int(norad) if norad.strip() else None
            if sid is not None and sid <= 0:
                raise ValueError("NORAD ID должен быть положительным.")
            if kind == "По спутнику" and sid is None and not name.strip():
                raise ValueError("Введите имя или NORAD ID.")
            bounds, altitude, speed = ((south, north, west, east), (hmin, hmax), (vmin, vmax)) if kind == "По параметрам" else (None, None, None)
            with st.spinner("Выполняется поиск..."):
                if mode == "Текущий снимок":
                    # Читаем снимок непосредственно при нажатии кнопки.
                    if time.time() - cache_path.stat().st_mtime > 15:
                        raise ValueError("Снимок устарел. Проверьте мониторинг.")
                    snapshot = json.loads(cache_path.read_text(encoding="utf-8"))["satellites"]
                    rows = current_search(snapshot, bounds, altitude, speed, name.strip(), sid)
                    total, unique = len(rows), len({r["satellite_id"] for r in rows})
                    match_ids = sorted({r["satellite_id"] for r in rows})
                    rows = rows[:1000]
                else:
                    if collection is None:
                        raise ValueError("MongoDB недоступна.")
                    end = datetime.now(timezone.utc)
                    rows, total, unique, match_ids = history_search(collection, bounds, altitude, speed,
                                                         end-timedelta(hours=hours), end, name.strip(), sid)
            st.session_state["search_result"] = ((mode, kind), rows, total, unique, match_ids, bounds)
        except Exception as exc:
            st.session_state.pop("search_result", None)
            st.error(f"Поиск не выполнен: {exc if isinstance(exc, ValueError) else type(exc).__name__}")
    result = st.session_state.get("search_result")
    if result and result[0] == (mode, kind):
        _, rows, total, unique, match_ids, result_bounds = result
        a, b = st.columns(2)
        a.metric("Найдено измерений", total)
        b.metric("Уникальных спутников", unique)
        if rows:
            st.caption(f"Показано {len(rows)} строк из {total}. Время измерений — UTC.")
            columns = ["satellite_id", "name", "timestamp", "latitude", "longitude", "altitude_km", "speed_km_s"]
            st.dataframe(pd.DataFrame(rows).reindex(columns=columns), hide_index=True)
        else:
            st.info("Совпадений нет.")

        if st.button("Подсветить результаты на карте"):
            # Передаём все найденные ID, а не только первые 1000 строк таблицы.
            target = cache_path.parent / "search_highlights.json"
            tmp = target.with_suffix(".tmp")
            tmp.write_text(json.dumps({"ids": match_ids, "bounds": result_bounds,
                                       "mode": mode, "revision": datetime.now(timezone.utc).isoformat()}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, target)
            st.success("Подсветка передана. Перейдите во вкладку «Карта спутников».")
    if st.button("Сбросить подсветку на карте"):
        (cache_path.parent / "search_highlights.json").unlink(missing_ok=True)
        st.success("Подсветка сброшена.")
