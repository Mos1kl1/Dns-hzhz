import re
import sqlite3

import click
from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from flask.cli import with_appcontext
from werkzeug.security import generate_password_hash

from auth import begin_admin_write, require_admin
from db import MAX_INTEGER, get_db

employees = Blueprint("employees", __name__, url_prefix="/employees")
ROLES = {"admin": "Администратор", "seller": "Продавец", "technician": "Мастер"}
DEMO = (
    ("Анна Мирова", "admin", "admin123", "admin"),
    ("Илья Ладов", "seller", "seller123", "seller"),
    ("Олег Тихов", "master", "master123", "technician"),
)


def password_hash(password):
    if not 8 <= len(password) <= 128 or not password.strip():
        raise ValueError("Введите пароль длиной от 8 до 128 символов.")
    return generate_password_hash(password)


def insert_employee(db, name, login, password, role):
    if not 1 <= len(name.strip()) <= 100:
        raise ValueError("Введите имя сотрудника длиной до 100 символов.")
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,40}", login):
        raise ValueError("Для логина используйте до 40 латинских букв, цифр, точек, дефисов или подчёркиваний.")
    if role not in ROLES:
        raise ValueError("Выберите роль сотрудника.")
    try:
        db.execute(
            "INSERT INTO employees (full_name, login, password_hash, role) VALUES (?, ?, ?, ?)",
            (name.strip(), login, password_hash(password), role),
        )
    except sqlite3.IntegrityError as exc:
        raise ValueError("Этот логин уже занят.") from exc


@click.command("create-admin")
@click.option("--login", prompt="Логин")
@click.option("--name", prompt="Имя сотрудника")
@click.password_option(prompt="Пароль", confirmation_prompt="Повторите пароль")
@with_appcontext
def create_admin(login, name, password):
    """Создать первого администратора."""
    db = get_db()
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM employees WHERE role = 'admin' AND is_active = 1").fetchone():
                raise click.ClickException("Администратор уже создан. Добавляйте сотрудников через ИС.")
            insert_employee(db, name, login.strip(), password, "admin")
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo("Администратор создан.")


@click.command("demo-accounts")
@with_appcontext
def demo_accounts():
    """Добавить отсутствующие учебные аккаунты, сохранив существующие."""
    db = get_db()
    with db:
        db.execute("BEGIN IMMEDIATE")
        for name, login, password, role in DEMO:
            if db.execute("SELECT 1 FROM employees WHERE login = ?", (login,)).fetchone():
                click.echo(f"{login} — уже существует, оставлен без изменений.")
                continue
            insert_employee(db, name, login, password, role)
            click.echo(f"{login} — создан.")


employees.before_request(require_admin)


def back_to_list():
    return redirect(url_for("table", name="employees"))


@employees.route("/new", methods=["GET", "POST"])
def create():
    error = None
    if request.method == "POST":
        try:
            with get_db() as db:
                begin_admin_write(db)
                insert_employee(db, request.form.get("full_name", ""), request.form.get("login", "").strip(),
                                request.form.get("password", ""), request.form.get("role"))
        except ValueError as exc:
            error = str(exc)
        else:
            flash("Сотрудник добавлен.")
            return back_to_list()
    return render_template("employee_form.html", active="employees", title="Новый сотрудник",
                           employee=None, error=error), 400 if error else 200


def update_employee(db, employee_id, role, active, password):
    if role not in ROLES or active not in ("0", "1"):
        raise ValueError("Проверьте роль и состояние учётной записи.")
    new_hash = password_hash(password) if password else None
    db.execute(
        """UPDATE employees SET role = ?, is_active = ?, password_hash = COALESCE(?, password_hash),
           session_version = session_version + 1 WHERE id = ?""",
        (role, int(active), new_hash, employee_id),
    )
    if not db.execute("SELECT 1 FROM employees WHERE role = 'admin' AND is_active = 1").fetchone():
        # Выход из блока with db по исключению откатит изменение целиком.
        raise ValueError("Нельзя отключить последнего активного администратора или сменить ему роль.")


@employees.route("/<int:employee_id>/edit", methods=["GET", "POST"])
def edit(employee_id):
    if employee_id > MAX_INTEGER:
        abort(404)
    db = get_db()
    employee = db.execute(
        "SELECT id, full_name, login, role, is_active FROM employees WHERE id = ?", (employee_id,)
    ).fetchone()
    if employee is None:
        abort(404)

    error = None
    if request.method == "POST":
        try:
            with db:
                begin_admin_write(db)
                update_employee(db, employee_id, request.form.get("role"), request.form.get("is_active"),
                                request.form.get("password", ""))
        except ValueError as exc:
            error = str(exc)
        else:
            if employee_id == g.user["id"]:
                session.clear()
                flash("Ваша учётная запись изменена. Войдите заново.")
                return redirect(url_for("auth.login"))
            flash("Изменения сохранены.")
            return back_to_list()
    return render_template("employee_form.html", active="employees", title="Изменение сотрудника",
                           employee=employee, error=error), 400 if error else 200
