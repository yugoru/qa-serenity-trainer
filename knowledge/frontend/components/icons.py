"""Собственный набор SVG-иконок в палитре «кислотной пастели».

Каждая иконка нарисована под этот проект: контур — фиолетовые «чернила»,
акценты — розовый, голубой, кислотно-жёлтый и зелёный из палитры темы.
Иконки отдаются как inline-SVG (работают офлайн) и как data-URI для CSS
бокового меню.

ВАЖНО: SVG здесь обязан быть валидным XML — без дублирующихся атрибутов
(в data-URI браузер парсит строго и молча отбрасывает битую иконку).
Поэтому у каждого элемента fill и stroke заданы ровно один раз.
"""

import streamlit as st

from components.theme import ACID_GREEN, ACID_YELLOW, BLUE, INK, PINK, VIOLET

# Только геометрия штриха — цвета каждый элемент задаёт сам
_S = 'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'

ICONS: dict[str, str] = {
    # Колба-логотип: сине-розовая жидкость, кислотные пузырьки
    "logo": f'''
      <defs><linearGradient id="glq" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="{BLUE}"/><stop offset="1" stop-color="{PINK}"/>
      </linearGradient></defs>
      <path d="M9 3h6M10 3v5.5L4.8 17.6A2.4 2.4 0 0 0 6.9 21h10.2a2.4 2.4 0 0 0 2.1-3.4L14 8.5V3" fill="none" stroke="{VIOLET}" {_S}/>
      <path d="M7.6 14.5h8.8l1.9 3.6a1.4 1.4 0 0 1-1.2 1.9H6.9a1.4 1.4 0 0 1-1.2-1.9z" fill="url(#glq)" stroke="none"/>
      <circle cx="10" cy="12.2" r="1" fill="{ACID_YELLOW}" stroke="none"/>
      <circle cx="13.5" cy="10.6" r=".8" fill="{ACID_GREEN}" stroke="none"/>''',
    # Домик (Главная)
    "home": f'''
      <path d="M4.5 10.5L12 4l7.5 6.5" fill="none" stroke="{PINK}" {_S}/>
      <path d="M6 9.8V19a1.5 1.5 0 0 0 1.5 1.5h9A1.5 1.5 0 0 0 18 19V9.8" fill="{ACID_YELLOW}22" stroke="{VIOLET}" {_S}/>
      <rect x="10" y="14" width="4" height="6.5" rx="1" fill="{BLUE}66" stroke="{VIOLET}" stroke-width="1.6"/>
      <circle cx="12" cy="9.5" r="1.4" fill="{ACID_GREEN}" stroke="none"/>''',
    # Папка с документом
    "docs": f'''
      <path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2.5h8.5A1.5 1.5 0 0 1 21 9v8.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z" fill="{ACID_YELLOW}44" stroke="{VIOLET}" {_S}/>
      <path d="M8 13h8M8 16h5" fill="none" stroke="{PINK}" {_S}/>''',
    # Чат: два пузыря
    "chat": f'''
      <path d="M4 5.5A1.5 1.5 0 0 1 5.5 4h9A1.5 1.5 0 0 1 16 5.5v5a1.5 1.5 0 0 1-1.5 1.5H8l-4 3z" fill="{PINK}33" stroke="{VIOLET}" {_S}/>
      <path d="M19 9.5a1.5 1.5 0 0 1 1.5 1.5v5a1.5 1.5 0 0 1-1.5 1.5h-1v3l-3.5-3H12" fill="none" stroke="{BLUE}" {_S}/>
      <circle cx="7.5" cy="8.5" r=".9" fill="{VIOLET}" stroke="none"/><circle cx="10" cy="8.5" r=".9" fill="{VIOLET}" stroke="none"/><circle cx="12.5" cy="8.5" r=".9" fill="{VIOLET}" stroke="none"/>''',
    # Лаборатория: микроскоп
    "lab": f'''
      <path d="M9 4l6 6-3 3-6-6z" fill="{BLUE}33" stroke="{VIOLET}" {_S}/>
      <path d="M12 13l2.5 2.5M6 21h12M8.5 21a7 7 0 0 0 9-6.8" fill="none" stroke="{VIOLET}" {_S}/>
      <circle cx="7" cy="6" r="1.1" fill="{ACID_YELLOW}" stroke="none"/>
      <circle cx="17.5" cy="9.5" r="1" fill="{ACID_GREEN}" stroke="none"/>''',
    # Анализ документации: документ под лупой с находками
    "audit": f'''
      <path d="M6 3.5h8.5L18 7v9.5a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 16.5v-11A1.5 1.5 0 0 1 6 3.5z" fill="#FFFFFF" stroke="{VIOLET}" {_S}/>
      <path d="M14.5 3.5V7H18" fill="none" stroke="{VIOLET}" {_S}/>
      <path d="M7.5 8.5h6M7.5 11h6" fill="none" stroke="{BLUE}" stroke-width="1.7" stroke-linecap="round"/>
      <path d="M7.5 13.5h3.5" fill="none" stroke="{ACID_YELLOW}" stroke-width="2.2" stroke-linecap="round"/>
      <circle cx="15.5" cy="15.5" r="4" fill="{ACID_GREEN}22" stroke="{ACID_GREEN}" stroke-width="2"/>
      <path d="M18.4 18.4L21 21" fill="none" stroke="{PINK}" stroke-width="2.4" stroke-linecap="round"/>
      <path d="M14 15.5l1.1 1.1 1.9-2" fill="none" stroke="{ACID_GREEN}" {_S}/>''',
    # Тест-кейсы: планшет с галочкой и крестиком
    "cases": f'''
      <rect x="4.5" y="4" width="15" height="17" rx="2.5" fill="#FFFFFF" stroke="{VIOLET}" {_S}/>
      <rect x="8.5" y="2.2" width="7" height="3.6" rx="1.4" fill="{ACID_YELLOW}" stroke="{VIOLET}" stroke-width="1.6"/>
      <path d="M7.5 10.5l1.4 1.4 2.4-2.6" fill="none" stroke="{ACID_GREEN}" {_S}/>
      <path d="M7.6 15.6l3.2 3.2M10.8 15.6l-3.2 3.2" fill="none" stroke="{PINK}" {_S}/>
      <path d="M13.5 11h3.5M13.5 17h3.5" fill="none" stroke="{BLUE}" {_S}/>''',
    # Промпты: список с молнией
    "prompts": f'''
      <rect x="4" y="3.5" width="14" height="17" rx="2" fill="#FFFFFF" stroke="{VIOLET}" {_S}/>
      <path d="M8 8h6.5M8 12h6.5M8 16h3.5" fill="none" stroke="{BLUE}" {_S}/>
      <path d="M17.5 11.5l-2.4 3.4h2l-1.6 3.6 4-4.4h-2z" fill="{ACID_YELLOW}" stroke="{PINK}" stroke-width="1"/>''',
    # Оценка: столбики с галкой
    "eval": f'''
      <path d="M4 20V10M9.3 20V5M14.6 20v-8" fill="none" stroke="{VIOLET}" stroke-width="2.6" stroke-linecap="round"/>
      <path d="M4 20h16" fill="none" stroke="{VIOLET}" {_S}/>
      <circle cx="18.5" cy="8" r="4" fill="{ACID_GREEN}33" stroke="{ACID_GREEN}" stroke-width="2"/>
      <path d="M16.9 8l1.2 1.2 2-2.2" fill="none" stroke="{ACID_GREEN}" {_S}/>''',
    # Настройки: слайдеры
    "settings": f'''
      <path d="M4 7h16M4 12h16M4 17h16" fill="none" stroke="{VIOLET}" {_S}/>
      <circle cx="9" cy="7" r="2.2" fill="{PINK}" stroke="#FFFFFF" stroke-width="1.4"/>
      <circle cx="15" cy="12" r="2.2" fill="{ACID_YELLOW}" stroke="#FFFFFF" stroke-width="1.4"/>
      <circle cx="7" cy="17" r="2.2" fill="{BLUE}" stroke="#FFFFFF" stroke-width="1.4"/>''',
    # Статистика: пончик-диаграмма
    "stats": f'''
      <circle cx="12" cy="12" r="7.5" fill="none" stroke="{VIOLET}33" stroke-width="4"/>
      <path d="M12 4.5a7.5 7.5 0 0 1 7.3 5.8" fill="none" stroke="{PINK}" stroke-width="4" stroke-linecap="round"/>
      <path d="M19.3 13.8A7.5 7.5 0 0 1 14 19.2" fill="none" stroke="{ACID_YELLOW}" stroke-width="4" stroke-linecap="round"/>
      <path d="M9.8 19.1A7.5 7.5 0 0 1 4.6 11" fill="none" stroke="{ACID_GREEN}" stroke-width="4" stroke-linecap="round"/>''',
    # Трейс: лупа над следом
    "trace": f'''
      <circle cx="10.5" cy="10.5" r="6" fill="{BLUE}22" stroke="{VIOLET}" {_S}/>
      <path d="M15 15l5 5" fill="none" stroke="{VIOLET}" stroke-width="2.6" stroke-linecap="round"/>
      <path d="M7.5 10.5h2l1-2 1.5 3.5 1-1.5h1.5" fill="none" stroke="{PINK}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>''',
    # Учебник: открытая книга
    "book": f'''
      <path d="M12 6.5C10 4.9 7 4.4 4 4.6v13.2c3-.2 6 .3 8 1.9 2-1.6 5-2.1 8-1.9V4.6c-3-.2-6 .3-8 1.9z" fill="{ACID_YELLOW}33" stroke="{VIOLET}" {_S}/>
      <path d="M12 6.5v13.2" fill="none" stroke="{VIOLET}" {_S}/>
      <path d="M6.8 9h2.7M6.8 12h2.7M14.5 9h2.7M14.5 12h2.7" fill="none" stroke="{PINK}" stroke-width="1.6" stroke-linecap="round"/>''',
    # О проекте
    "info": f'''
      <circle cx="12" cy="12" r="8.5" fill="{VIOLET}14" stroke="{VIOLET}" {_S}/>
      <circle cx="12" cy="8" r="1.3" fill="{PINK}" stroke="none"/>
      <path d="M12 11.5V16.5" fill="none" stroke="{VIOLET}" stroke-width="2.6" stroke-linecap="round"/>''',
    # Робот (LLM)
    "llm": f'''
      <rect x="5" y="7" width="14" height="11" rx="3" fill="#FFFFFF" stroke="{VIOLET}" {_S}/>
      <path d="M12 7V4" fill="none" stroke="{VIOLET}" {_S}/>
      <circle cx="12" cy="3.5" r="1.2" fill="{ACID_YELLOW}" stroke="none"/>
      <circle cx="9" cy="12" r="1.6" fill="{BLUE}" stroke="none"/><circle cx="15" cy="12" r="1.6" fill="{PINK}" stroke="none"/>
      <path d="M9.5 15.5c1.6 1 3.4 1 5 0" fill="none" stroke="{VIOLET}" {_S}/>''',
    # Вектора (эмбеддинги): стрелки из точки
    "embed": f'''
      <circle cx="12" cy="12" r="2" fill="{VIOLET}" stroke="none"/>
      <path d="M12 12L18 6M12 12l7 3M12 12l-4 6.5M12 12L5 8" fill="none" stroke="{VIOLET}" {_S}/>
      <circle cx="18" cy="6" r="1.6" fill="{PINK}" stroke="none"/><circle cx="19" cy="15" r="1.6" fill="{ACID_GREEN}" stroke="none"/>
      <circle cx="8" cy="18.5" r="1.6" fill="{ACID_YELLOW}" stroke="none"/><circle cx="5" cy="8" r="1.6" fill="{BLUE}" stroke="none"/>''',
    # Вопросы для самопроверки: карточка с вопросом и галочкой
    "quiz": f'''
      <rect x="4" y="3.5" width="16" height="17" rx="2.5" fill="{BLUE}22" stroke="{VIOLET}" {_S}/>
      <path d="M9.6 8.6a2.4 2.4 0 1 1 3.4 2.2c-.7.3-1 .8-1 1.5v.4" fill="none" stroke="{PINK}" {_S}/>
      <circle cx="12" cy="15.6" r="1" fill="{PINK}" stroke="none"/>
      <circle cx="17.6" cy="17.6" r="3.2" fill="{ACID_GREEN}" stroke="{VIOLET}" stroke-width="1.6"/>
      <path d="M16.2 17.7l1 1 1.8-2" fill="none" stroke="{VIOLET}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>''',
    # Практические задания: мишень со стрелой
    "practice": f'''
      <circle cx="11" cy="13" r="7.5" fill="{PINK}1A" stroke="{VIOLET}" {_S}/>
      <circle cx="11" cy="13" r="4" fill="{ACID_YELLOW}55" stroke="{PINK}" {_S}/>
      <circle cx="11" cy="13" r="1.3" fill="{VIOLET}" stroke="none"/>
      <path d="M11 13l8-8M16 5h3v3" fill="none" stroke="{BLUE}" {_S}/>''',
    # Индекс: слои
    "index": f'''
      <path d="M12 3.5l8.5 4L12 11.5l-8.5-4z" fill="{PINK}33" stroke="{VIOLET}" {_S}/>
      <path d="M3.5 12l8.5 4 8.5-4" fill="none" stroke="{BLUE}" {_S}/>
      <path d="M3.5 16.5l8.5 4 8.5-4" fill="none" stroke="{ACID_GREEN}" {_S}/>''',
}

# Порядок пунктов бокового меню — должен совпадать со списками страниц
# в frontend/app.py: по нему CSS подставляет SVG вместо эмодзи.
# NAV_ORDER - основные страницы, SELFCHECK_ORDER - раздел самопроверки
# под отбивкой (в DOM это отдельный блок со своим заголовком).
NAV_ORDER = ["docs", "chat", "lab", "cases", "eval", "trace", "settings"]
SELFCHECK_ORDER = ["quiz", "practice"]


def nav_css() -> str:
    """CSS, заменяющий эмодзи в меню на наши SVG-иконки."""
    from urllib.parse import quote

    rules = ['''
    [data-testid="stSidebarNav"] li a { display: flex; align-items: center; }
    [data-testid="stSidebarNav"] li a span:first-child { display: none; }
    [data-testid="stSidebarNav"] li a::before {
        content: ""; display: inline-block; flex: none;
        width: 26px; height: 26px; margin-right: 10px;
        background-position: center; background-repeat: no-repeat;
        background-size: contain;
    }''']
    items = '[data-testid="stSidebarNavItems"]'
    # основные страницы - прямые li списка; раздел - li внутри блока,
    # где первым ребёнком идёт заголовок раздела (поэтому сдвиг на 1)
    selectors = [(f"{items} > li:nth-child({n})", name)
                 for n, name in enumerate(NAV_ORDER, start=1)]
    selectors += [(f"{items} > div > li:nth-child({n + 1})", name)
                  for n, name in enumerate(SELFCHECK_ORDER, start=1)]
    for selector, name in selectors:
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
               f'{ICONS[name]}</svg>')
        data_uri = "data:image/svg+xml," + quote(svg, safe="")
        rules.append(
            f'{selector} a::before {{ background-image: url("{data_uri}"); }}'
        )
    # отбивка перед разделом самопроверки
    rules.append(f'''
    [data-testid="stSidebarNavItems"] > div {{
        margin-top: 14px; padding-top: 12px; border-top: 1.5px dashed {VIOLET}55;
    }}
    [data-testid="stNavSectionHeader"] p {{
        font-size: .78rem; font-weight: 800; letter-spacing: .08em;
        text-transform: uppercase; color: {VIOLET};
    }}''')
    return "<style>" + "\n".join(rules) + "</style>"


def icon(name: str, size: int = 46) -> str:
    """Вернуть inline-SVG иконку заданного размера."""
    body = ICONS.get(name, ICONS["info"])
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" '
            f'role="img" aria-hidden="true">{body}</svg>')


def page_header(icon_name: str, title: str, subtitle: str | None = None) -> None:
    """Шапка страницы: крупная фирменная иконка + градиентный заголовок."""
    subtitle_html = (
        f'<p class="page-subtitle">{subtitle}</p>' if subtitle else ""
    )
    st.markdown(
        f'''<div class="page-header">
              <div class="page-header-icon">{icon(icon_name, 46)}</div>
              <div><h1>{title}</h1>{subtitle_html}</div>
            </div>''',
        unsafe_allow_html=True,
    )


def section_header(icon_name: str, title: str) -> None:
    """Подзаголовок секции с иконкой (например, блоки статуса на Главной)."""
    st.markdown(
        f'''<div class="section-header">{icon(icon_name, 30)}
            <h3 style="margin:0">{title}</h3></div>''',
        unsafe_allow_html=True,
    )


def step_badge(number: int, title: str) -> None:
    """Шаг онбординга: градиентный кружок с номером + заголовок."""
    st.markdown(
        f'''<div class="section-header">
              <span class="step-badge" style="color:{INK}">{number}</span>
              <h3 style="margin:0">{title}</h3></div>''',
        unsafe_allow_html=True,
    )


def validate_icons_xml() -> list[str]:
    """Проверить, что каждая иконка — валидный XML (используется в тестах)."""
    import xml.etree.ElementTree as ET

    broken = []
    for name in ICONS:
        svg = f'<svg xmlns="http://www.w3.org/2000/svg">{ICONS[name]}</svg>'
        try:
            ET.fromstring(svg)
        except ET.ParseError:
            broken.append(name)
    return broken
