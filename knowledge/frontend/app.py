"""Точка входа frontend knowledge: единое меню для всех страниц.

Этот файл выполняется при каждом переходе между страницами, поэтому тема
и SVG-иконки меню применяются до отрисовки навигации.

Запуск:  streamlit run frontend/app.py
"""

import streamlit as st

from components.theme import apply_theme

st.set_page_config(page_title="Workbench Knowledge", page_icon="🧪", layout="wide")
apply_theme()

# Порядок страниц должен совпадать с NAV_ORDER в components/icons.py
pages = [
    st.Page("views/docs.py", title="Документы", icon="📂", default=True),
    st.Page("views/chat.py", title="Ответ ассистента", icon="💬"),
    st.Page("views/lab.py", title="Поиск", icon="🔬"),
    st.Page("views/generators.py", title="Генераторы", icon="🧫"),
    st.Page("views/evaluation.py", title="Eval", icon="📈"),
    st.Page("views/trace.py", title="Трейсы", icon="🔍"),
    st.Page("views/settings.py", title="Настройки LLM", icon="⚙️"),
]

st.navigation(pages, expanded=True).run()
