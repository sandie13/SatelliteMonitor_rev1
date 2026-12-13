import streamlit as st
import streamlit.components.v1 as components

# Настройки страницы
st.set_page_config(
    page_title="Cesium iframe test",
    layout="wide"
)

st.title("🌍 Тест трёхмерного глобуса")

# Адрес отдельной HTML-страницы с Cesium
cesium_url = "http://localhost:8000/cesium_standalone.html"

# Встраиваем страницу в интерфейс Streamlit
components.iframe(
    src=cesium_url,
    height=800,
    scrolling=False
)