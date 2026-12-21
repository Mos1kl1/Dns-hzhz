import sqlite3

import click
from flask import current_app, g
from flask.cli import with_appcontext

MAX_INTEGER = 2**63 - 1

# Категория, артикул, название, цена в копейках, остаток в штуках.
DEMO_PRODUCTS = [
    ("Телевизоры", "TV-043", "Люмен 43 Лайт", 2_499_000, 7),
    ("Телевизоры", "TV-055", "Люмен 55 Плюс", 3_899_000, 4),
    ("Холодильники", "FR-260", "Северика 260", 3_149_000, 3),
    ("Холодильники", "FR-340", "Северика 340 Тихий", 4_399_000, 5),
    ("Комплектующие для ПК", "PC-016", "Модуль памяти Вектор 16 ГБ", 459_000, 18),
    ("Комплектующие для ПК", "PC-512", "Накопитель Вектор 512 ГБ", 379_000, 9),
    ("Мыши", "MS-110", "Кликса М110", 89_900, 24),
    ("Мыши", "MS-210", "Кликса М210", 149_900, 15),
    ("Клавиатуры", "KB-080", "Тактон 80", 249_000, 12),
    ("Клавиатуры", "KB-104", "Тактон 104", 319_000, 10),
    ("Гарнитуры", "HS-100", "Сонора 100", 189_900, 8),
    ("Гарнитуры", "HS-200", "Сонора 200", 279_900, 6),
]


def get_db():
    if "db" not in g:
        db = sqlite3.connect(current_app.config["DATABASE"])
        db.row_factory = sqlite3.Row
        # Встроенный SQLite lower() не меняет регистр кириллицы.
        db.create_function("casefold", 1, str.casefold, deterministic=True)
        db.execute("PRAGMA foreign_keys = ON")
        g.db = db
    return g.db


def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def setup_suppliers(db):
    names = ("Волга БытТехника", "Спектр Комплект")
    db.executemany("INSERT INTO suppliers (name) VALUES (?) ON CONFLICT(name) DO NOTHING",
                   [(name,) for name in names])
    suppliers = dict(db.execute("SELECT name, id FROM suppliers"))
    home, pc = (suppliers[name] for name in names)
    columns = {row["name"] for row in db.execute("PRAGMA table_info(products)")}
    if "supplier_id" not in columns:
        db.execute("ALTER TABLE products ADD COLUMN supplier_id INTEGER REFERENCES suppliers(id)")
    db.execute("""UPDATE products SET supplier_id =
                  CASE WHEN category_id IN (SELECT id FROM categories WHERE name IN ('Телевизоры','Холодильники'))
                       THEN ? ELSE ? END WHERE supplier_id IS NULL""", (home, pc))
    return home, pc


def load_demo(db, home, pc):
    categories = {}
    for category, sku, name, price, stock in DEMO_PRODUCTS:
        if category not in categories:
            cursor = db.execute("INSERT INTO categories (name) VALUES (?)", (category,))
            categories[category] = cursor.lastrowid
        db.execute(
            """INSERT INTO products (sku, name, category_id, supplier_id, price_kopecks, stock)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (sku, name, categories[category], home if category in ("Телевизоры", "Холодильники") else pc,
             price, stock),
        )


@click.command("init-db")
@with_appcontext
def init_db():
    with current_app.open_resource("schema.sql", mode="r", encoding="utf-8") as file:
        schema = file.read()

    db = get_db()
    with db:
        # Блокируем запись до проверки пустоты, чтобы два запуска не загрузили данные дважды.
        db.executescript("BEGIN IMMEDIATE;\n" + schema)
        # Обновление базы первого этапа без пересоздания таблицы сотрудников.
        columns = {row["name"] for row in db.execute("PRAGMA table_info(employees)")}
        if "session_version" not in columns:
            db.execute("ALTER TABLE employees ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1")
        home, pc = setup_suppliers(db)
        empty = db.execute("SELECT NOT EXISTS (SELECT 1 FROM categories)").fetchone()[0]
        if empty:
            load_demo(db, home, pc)

    click.echo(f"Файл базы данных: {current_app.config['DATABASE']}")
    click.echo("Демоданные загружены." if empty else "Существующие данные сохранены.")
