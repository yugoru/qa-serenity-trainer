"""Точка входа frontend: единое меню для всех страниц.

Архитектура st.navigation: этот файл выполняется при КАЖДОМ переходе
между страницами, поэтому тема и SVG-иконки меню применяются до отрисовки
навигации — меню одно на всё приложение и не «мигает» при переключении.

Запуск:  streamlit run frontend/app.py
"""

import streamlit as st

from components.theme import apply_theme

st.set_page_config(page_title="QA RAG Studio", page_icon="🧪", layout="wide")
apply_theme()

# Порядок страниц здесь должен совпадать с NAV_ORDER в components/icons.py —
# по нему CSS подставляет фирменные SVG-иконки в меню
pages = [
    st.Page("views/home.py", title="Главная", icon="🏠", default=True),
    st.Page("views/docs.py", title="Документы", icon="📂"),
    st.Page("views/chat.py", title="Чат", icon="💬"),
    st.Page("views/lab.py", title="Поисковая лаборатория", icon="🔬"),
    st.Page("views/analysis.py", title="Анализ документации", icon="🔎"),
    st.Page("views/cases.py", title="Тест-кейсы", icon="🧫"),
    st.Page("views/prompts.py", title="Промпты", icon="📋"),
    st.Page("views/evaluation.py", title="Оценка", icon="📈"),
    st.Page("views/settings.py", title="Настройки", icon="⚙️"),
    st.Page("views/stats.py", title="Статистика", icon="📊"),
    st.Page("views/trace.py", title="Трейс запроса", icon="🔍"),
    st.Page("views/book.py", title="Учебник", icon="📖"),
    st.Page("views/about.py", title="О проекте", icon="ℹ️"),
]

# expanded=True — показывать все пункты сразу, без свёртки «View N more»
st.navigation(pages, expanded=True).run()
