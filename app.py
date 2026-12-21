import secrets
import sqlite3
from pathlib import Path

from flask import Flask, g, redirect, render_template, url_for

from auth import auth, csrf_token
from catalog import catalog
from db import close_db, init_db
from employees import ROLES, create_admin, demo_accounts, employees
from repairs import repairs
from restocks import restocks
from sales import sales
from tables import ACCESS, TITLES, display, table


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        DATABASE=Path(app.instance_path) / "dns_store.db",
        SECRET_KEY=secrets.token_hex(32),
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_HTTPONLY=True,
    )
    if test_config:
        app.config.update(test_config)

    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    app.teardown_appcontext(close_db)
    for command in (init_db, create_admin, demo_accounts):
        app.cli.add_command(command)

    app.register_blueprint(auth)
    app.register_blueprint(employees)
    app.register_blueprint(catalog)
    app.register_blueprint(sales)
    app.register_blueprint(repairs)
    app.register_blueprint(restocks)
    app.add_url_rule("/tables/<name>", "table", table)
    app.jinja_env.globals.update(roles=ROLES, titles=TITLES, access=ACCESS, csrf_token=csrf_token)
    app.add_template_filter(display)

    @app.get("/")
    def index():
        return redirect(url_for("table", name=ACCESS[g.user["role"]][0]))

    @app.errorhandler(sqlite3.OperationalError)
    def database_error(error):
        # В Python 3.10 нет sqlite_errorcode. SQLite также возвращает расширенные коды.
        code = getattr(error, "sqlite_errorcode", 0) & 0xff
        if code not in (5, 6) and str(error) not in ("database is locked", "database table is locked"):
            raise error
        title = "База данных занята. Завершите редактирование в другой программе и повторите действие."
        return render_template("error.html", title=title), 503

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(405)
    def error_page(error):
        messages = {
            400: "Форма устарела или заполнена неверно. Откройте её заново.",
            403: "У вас нет доступа к этому разделу.",
            404: "Страница не найдена.",
            405: "Это действие недоступно.",
        }
        return render_template("error.html", title=messages[error.code]), error.code

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5050, debug=False)
