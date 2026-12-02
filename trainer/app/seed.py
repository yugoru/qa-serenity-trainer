"""Deterministic seed data: catalog, promo codes, users, reviews."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import Connection, text

from .db import truncate_all
from .security import hash_password

# id, title, category, price, discount_price, stock, bulky, cost_price, description
PRODUCTS: list[tuple] = [
    ("SR-1001", "Перчатки садовые хлопковые", "Сад", 100, None, 200, False, 40, "Хлопковые перчатки с латексным покрытием ладони."),
    ("SR-1002", "Семена газонной травы, 1 кг", "Сад", 350, None, 100, False, 150, "Смесь для солнечных и полутенистых участков."),
    ("SR-1003", "Лейка пластиковая, 5 л", "Сад", 700, None, 50, False, 300, "Лейка со съёмным рассеивателем."),
    ("SR-1004", "Секатор с храповым механизмом", "Сад", 1500, None, 40, False, 700, "Режет ветки до 20 мм без усилия."),
    ("SR-1005", "Набор садовых инструментов, 5 предметов", "Сад", 3000, None, 30, False, 1400, "Совок, грабли, рыхлитель, вилка и чехол."),
    ("SR-1006", "Кашпо керамическое, 3 л", "Дом", 650, None, 60, False, 280, "Глазурованное кашпо с поддоном."),
    ("SR-1007", "Свеча ароматическая \"Лаванда\"", "Дом", 50, None, 300, False, 15, "Соевый воск, 20 часов горения."),
    ("SR-1008", "Шланг поливочный, 20 м", "Сад", 1250, 990, 25, False, 520, "Армированный шланг, выдерживает до 20 бар."),
    ("SR-1009", "Плед флисовый 130x170", "Текстиль", 1800, 1290, 35, False, 600, "Мягкий флис, не скатывается."),
    ("SR-1010", "Набор полотенец, 3 шт.", "Текстиль", 1490, None, 45, False, 650, "Махровые полотенца из хлопка."),
    ("SR-1011", "Гирлянда уличная, 10 м", "Освещение", 990, 790, 40, False, 350, "Влагозащищённая гирлянда на 100 ламп."),
    ("SR-1012", "Фонарь садовый на солнечной батарее", "Освещение", 450, None, 1, False, 180, "Последний экземпляр партии."),
    ("SR-1013", "Термос, 1 л", "Кухня", 1100, None, 0, False, 450, "Держит тепло 24 часа."),
    ("SR-1014", "Мангал складной стальной", "Мебель для дачи", 4500, None, 10, True, 2100, "Сталь 2 мм, на 8 шампуров."),
    ("SR-1015", "Шезлонг деревянный", "Мебель для дачи", 6900, 5900, 8, True, 3000, "Сосна, пять положений спинки."),
    ("SR-1016", "Теплица поликарбонатная 3x4 м", "Сад", 24900, None, 5, True, 14000, "Каркас из оцинкованной трубы."),
    ("SR-1017", "Газонокосилка электрическая", "Сад", 12500, None, 7, True, 7600, "1600 Вт, ширина скоса 38 см."),
    ("SR-1018", "Гамак с каркасом", "Мебель для дачи", 5400, None, 6, True, 2600, "Нагрузка до 120 кг."),
    ("SR-1019", "Кружка эмалированная", "Кухня", 300, None, 120, False, 110, "Объём 400 мл."),
    ("SR-1020", "Набор прищепок, 20 шт.", "Дом", 150, None, 200, False, 50, "Пластиковые прищепки с пружиной."),
    ("SR-1021", "Ящик для рассады", "Сад", 250, None, 80, False, 90, "Ящик с поддоном, 60x20 см."),
    ("SR-1022", "Удобрение универсальное, 2 кг", "Сад", 400, 320, 90, False, 140, "Для овощей, цветов и газона."),
    ("SR-1023", "Скатерть льняная", "Текстиль", 2200, None, 20, False, 900, "Лён, 140x180 см."),
    ("SR-1024", "Кофейник гейзерный", "Кухня", 2600, 2100, 15, False, 1100, "Алюминий, на 6 чашек."),
    ("SR-1025", "Опрыскиватель ранцевый, 12 л", "Сад", 3500, None, 12, False, 1700, "Регулируемый факел распыла."),
    ("SR-1026", "Подушка декоративная", "Текстиль", 900, None, 50, False, 350, "Съёмный чехол на молнии."),
    ("SR-1027", "Светильник настольный", "Освещение", 2500, None, 18, False, 1100, "Тёплый свет, диммер."),
    ("SR-1028", "Корзина плетёная", "Дом", 1200, None, 25, False, 500, "Ива, с ручками."),
    ("SR-1029", "Табурет складной", "Мебель для дачи", 1000, None, 30, False, 420, "Нагрузка до 100 кг."),
    ("SR-1030", "Зонт садовый, 2,7 м", "Мебель для дачи", 3900, 3200, 9, True, 1800, "С наклоном купола и утяжелителем."),
]

PROMO_CODES = [
    ("SERENITY10", "percent", 10, True),
    ("SUMMER15", "percent", 15, True),
    ("GARDEN300", "fixed", 300, True),
    ("WINTER2025", "percent", 20, False),
]

SEED_PASSWORD = "Garden2026"

# email, phone, push, loyalty points
USERS = [
    ("anna@serenity.test", "+79990000001", True, 500),
    ("boris@serenity.test", None, False, 0),
    ("vera@serenity.test", "+79990000003", True, 1000),
    ("gleb@serenity.test", None, False, 0),
]

# Gleb has a saved cart (for BR-5 merge scenarios)
SAVED_CARTS = {"gleb@serenity.test": [("SR-1001", 2), ("SR-1019", 1)]}

REVIEWS = [
    ("SR-1004", "Анна", 5, "Режет легко, рука не устаёт.", True),
    ("SR-1004", "Борис", 4, "Хороший секатор, но тугая пружина.", True),
    ("SR-1004", "Покупатель", 1, "Ещё не получил, но уже недоволен.", False),
    ("SR-1015", "Вера", 5, "Удобный, собрался за 10 минут.", True),
]


def seed(conn: Connection, now: datetime) -> None:
    truncate_all(conn)
    conn.execute(text("INSERT INTO sys_state (id, showcase_synced_at) VALUES (1, :n)"), {"n": now})
    for i, (pid, title, cat, price, disc, stock, bulky, cost, descr) in enumerate(PRODUCTS):
        conn.execute(
            text(
                "INSERT INTO products (id, sort, title, category, description, price, discount_price, cost_price,"
                " stock, showcase_in_stock, bulky) VALUES (:id, :sort, :title, :cat, :d, :p, :dp, :c, :s, :s > 0, :b)"
            ),
            {"id": pid, "sort": i, "title": title, "cat": cat, "d": descr, "p": Decimal(price),
             "dp": Decimal(disc) if disc is not None else None, "c": Decimal(cost), "s": stock, "b": bulky},
        )
    for code, kind, value, active in PROMO_CODES:
        conn.execute(
            text("INSERT INTO promo_codes (code, kind, value, active) VALUES (:c, :k, :v, :a)"),
            {"c": code, "k": kind, "v": Decimal(value), "a": active},
        )
    pw = hash_password(SEED_PASSWORD, salt=b"serenity-seed-salt")
    for email, phone, push, points in USERS:
        uid = conn.execute(
            text(
                "INSERT INTO users (email, password_hash, phone, push_notifications, status, created_at, loyalty_points)"
                " VALUES (:e, :pw, :ph, :push, 'active', :n, :pts) RETURNING id"
            ),
            {"e": email, "pw": pw, "ph": phone, "push": push, "n": now - timedelta(days=90), "pts": points},
        ).scalar_one()
        if points:
            conn.execute(
                text("INSERT INTO loyalty_tx (user_id, delta, reason, created_at) VALUES (:u, :d, 'initial', :n)"),
                {"u": uid, "d": points, "n": now - timedelta(days=90)},
            )
        if email in SAVED_CARTS:
            cart_id = conn.execute(text("INSERT INTO carts (user_id) VALUES (:u) RETURNING id"), {"u": uid}).scalar_one()
            for pid, qty in SAVED_CARTS[email]:
                conn.execute(
                    text("INSERT INTO cart_items (cart_id, product_id, quantity) VALUES (:c, :p, :q)"),
                    {"c": cart_id, "p": pid, "q": qty},
                )
    for pid, author, rating, body, published in REVIEWS:
        conn.execute(
            text(
                "INSERT INTO reviews (product_id, author, rating, body, published, created_at)"
                " VALUES (:p, :a, :r, :b, :pub, :n)"
            ),
            {"p": pid, "a": author, "r": rating, "b": body, "pub": published, "n": now - timedelta(days=10)},
        )
