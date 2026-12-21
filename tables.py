from flask import abort, g, render_template

from catalog import category_list, product_list
from db import get_db

TITLES = {'products': 'Товары', 'categories': 'Категории', 'employees': 'Сотрудники'}
ACCESS = {'admin': ('products', 'categories', 'employees'), 'seller': ('products', 'categories'), 'technician': ()}

def table(name):
    if name not in TITLES:
        abort(404)
    role = g.user["role"]
    if name not in ACCESS[role]:
        abort(403)
    if name == "products":
        return product_list()
    if name == "categories":
        return category_list()
    if name == "employees":
        employees = get_db().execute(
            "SELECT id, full_name, login, role, is_active, created_at FROM employees ORDER BY id"
        ).fetchall()
        return render_template("employees.html", active=name, title=TITLES[name], employees=employees)

    abort(404)


def display(value, column, table_name):
    if column.endswith(", ₽"):
        rubles = f"{value // 100:,}".replace(",", "\u00a0")
        return f"{rubles},{value % 100:02d}"
    return value
