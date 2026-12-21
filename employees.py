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
