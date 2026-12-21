import secrets
from pathlib import Path

from flask import (
    Blueprint, abort, current_app, g, redirect, render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash

from db import get_db

auth = Blueprint("auth", __name__)


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def current_employee():
    if "employee_id" not in session:
        return None
    return get_db().execute(
        """SELECT id, full_name, role FROM employees
           WHERE id = ? AND session_version = ? AND is_active = 1""",
        (session["employee_id"], session.get("version")),
    ).fetchone()


def require_admin():
    if g.user["role"] != "admin":
        abort(403)


def begin_admin_write(db):
    # После захвата блокировки повторно проверяем права на случай параллельной правки.
    db.execute("BEGIN IMMEDIATE")
    user = current_employee()
    if not user or user["role"] != "admin":
        abort(403)


@auth.before_app_request
def check_request():
    if request.endpoint in (None, "static"):
        return
    if not Path(current_app.config["DATABASE"]).is_file() or not get_db().execute(
        """SELECT 1 FROM pragma_table_info('employees') WHERE name = 'session_version'
           AND EXISTS (SELECT 1 FROM pragma_table_info('products') WHERE name = 'supplier_id')"""
    ).fetchone():
        return render_template("setup.html"), 503

    g.user = current_employee()
    if g.user is None and "employee_id" in session:
        session.clear()
    if g.user is None and request.endpoint != "auth.login":
        return redirect(url_for("auth.login"))

    if request.method not in ("GET", "HEAD", "OPTIONS"):
        token = session.get("csrf")
        submitted = request.form.get("csrf_token", "")
        if not token or not secrets.compare_digest(token.encode(), submitted.encode()):
            abort(400)


@auth.after_app_request
def prevent_cached_pages(response):
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


@auth.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("index"))

    login_name = request.form.get("login", "").strip()
    if request.method == "POST":
        password = request.form.get("password", "")
        employee = get_db().execute(
            "SELECT id, password_hash, session_version FROM employees WHERE login = ? AND is_active = 1",
            (login_name,),
        ).fetchone()
        if employee and check_password_hash(employee["password_hash"], password):
            session.clear()
            session.update(employee_id=employee["id"], version=employee["session_version"])
            return redirect(url_for("index"))

        return render_template("login.html", title="Вход в систему", login=login_name,
                               error="Неверный логин или пароль, либо учётная запись отключена."), 401
    return render_template("login.html", title="Вход в систему")


@auth.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
