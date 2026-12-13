import os
import json
import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv

load_dotenv()
token = os.getenv('CESIUM_ION_TOKEN') or os.getenv('CESIUM_TOKEN') or os.getenv('CESIUM_API_KEY')

st.set_page_config(page_title='Cesium test', layout='wide')
st.title('Тест стандартного глобуса Cesium')
if not token:
    st.error('Токен Cesium не найден в .env. Проверь имя переменной CESIUM_ION_TOKEN.')
    st.stop()

html = r'''
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<script src="https://cesium.com/downloads/cesiumjs/releases/1.148.1/Build/Cesium/Cesium.js"></script>
<link rel="stylesheet" href="https://cesium.com/downloads/cesiumjs/releases/1.148.1/Build/Cesium/Widgets/widgets.css">
<style>
html, body, #cesiumContainer { width:100%; height:100%; margin:0; overflow:hidden; }
#status { position:absolute; top:8px; left:8px; z-index:100; background:#222; color:white; padding:8px; font:14px monospace; white-space:pre-wrap; pointer-events:none; }
</style>
</head>
<body>
<div id="cesiumContainer"></div>
<div id="status">Начало теста...</div>
<script>
const status = document.getElementById('status');
function log(message) { status.textContent += '\n' + message; }
window.addEventListener('error', e => log('JS: ' + e.message));
window.addEventListener('unhandledrejection', e => log('Promise: ' + String(e.reason)));
try {
    log('Cesium: ' + Cesium.VERSION);
    // Используем публичный токен Cesium ion.
    Cesium.Ion.defaultAccessToken = TOKEN_PLACEHOLDER;
    // Стандартный глобус без изменения камеры и геометрии.
    const viewer = new Cesium.Viewer('cesiumContainer');
    viewer.scene.renderError.addEventListener((scene, error) => log('Render: ' + String(error)));
    log('Viewer создан. Ожидается Земля.');
} catch (error) {
    log('Ошибка: ' + String(error));
    console.error(error);
}
</script>
</body>
</html>
'''
html = html.replace('TOKEN_PLACEHOLDER', json.dumps(token).replace('<', '\\u003c'))
components.html(html, height=700, scrolling=False)
