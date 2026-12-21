from flask import abort, g, render_template

from catalog import category_list, product_list
from db import get_db
from repairs import ACTIONS as REPAIR_ACTIONS, repair_list
from restocks import STATUSES as RESTOCK_STATUSES, request_list
from sales import ACTIONS, money

TITLES = {
    "products": "Товары",
    "categories": "Категории",
    "restocks": "Заявки на пополнение",
    "sales": "Продажи",
    "sale_items": "Позиции продаж",
    "repairs": "Заявки на ремонт",
    "change_history": "История изменений",
    "employees": "Сотрудники",
}
ACCESS = {
    "admin": tuple(TITLES),
    "seller": ("products", "categories", "restocks", "sales", "sale_items", "repairs"),
    "technician": ("repairs",),
}

# Заголовки таблиц задаются в запросах. Имена таблиц и полей из URL в SQL не попадают.
QUERIES = {
    "sales": """
        SELECT s.id AS "№", s.created_at AS "Дата продажи", e.full_name AS "Продавец",
               s.status AS "Статус", s.total_kopecks AS "Сумма, ₽"
        FROM sales s JOIN employees e ON e.id = s.seller_id ORDER BY s.id DESC""",
    "sale_items": """
        SELECT i.sale_id AS "№ продажи", p.sku AS "Артикул", p.name AS "Товар",
               i.quantity AS "Количество", i.unit_price_kopecks AS "Цена, ₽", s.status AS "Статус"
        FROM sale_items i JOIN products p ON p.id = i.product_id
        JOIN sales s ON s.id = i.sale_id ORDER BY i.sale_id DESC, p.id""",
    "change_history": """
        WITH events AS (
            SELECT id, changed_at, employee_id, sale_id, repair_id, NULL AS restock_id, action, details, reason
            FROM change_history
            UNION ALL
            SELECT id, changed_at, employee_id, NULL, NULL, request_id, 'restock_' || status, details, comment
            FROM restock_history
        )
        SELECT row_number() OVER (ORDER BY h.changed_at, h.restock_id IS NOT NULL, h.id) AS "№",
               h.changed_at AS "Дата", e.full_name AS "Сотрудник",
               h.sale_id AS "№ продажи", h.repair_id AS "№ ремонта", h.restock_id AS "№ пополнения",
               h.action AS "Действие", h.details AS "Изменения", h.reason AS "Комментарий"
        FROM events h JOIN employees e ON e.id = h.employee_id ORDER BY "№" DESC""",
}

def table(name):
    if name not in TITLES:
        abort(404)
    role = g.user["role"]
    if name not in ACCESS[role]:
        abort(403)
    if name == "restocks":
        return request_list()
    if name == "repairs":
        return repair_list()
    if name == "products":
        return product_list()
    if name == "categories":
        return category_list()
    if name == "employees":
        employees = get_db().execute(
            "SELECT id, full_name, login, role, is_active, created_at FROM employees ORDER BY id"
        ).fetchall()
        return render_template("employees.html", active=name, title=TITLES[name], employees=employees)

    cursor = get_db().execute(QUERIES[name])
    columns = [field[0] for field in cursor.description]
    return render_template("table.html", active=name, title=TITLES[name],
                           columns=columns, rows=cursor.fetchall())


def display(value, column, table_name):
    if value is None:
        return "—"
    if column.endswith(", ₽"):
        return money(value)
    if column == "Действие":
        if value.startswith("restock_"):
            return RESTOCK_STATUSES[value.removeprefix("restock_")]
        return REPAIR_ACTIONS.get(value, ACTIONS.get(value, value))
    if column == "Статус":
        return {"cancelled": "Отменена", "completed": "Проведена"}.get(value, value)
    return value
