from flask import abort, g, render_template

from db import get_db

TITLES = {'employees': 'Сотрудники'}
ACCESS = {'admin': ('employees',), 'seller': (), 'technician': ()}

def table(name):
    if name not in TITLES:
        abort(404)
    role = g.user["role"]
    if name not in ACCESS[role]:
        abort(403)
    if name == "employees":
        employees = get_db().execute(
            "SELECT id, full_name, login, role, is_active, created_at FROM employees ORDER BY id"
        ).fetchall()
        return render_template("employees.html", active=name, title=TITLES[name], employees=employees)

    abort(404)


def display(value, column, table_name):
    return value
