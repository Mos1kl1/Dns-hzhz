import tempfile
import unittest
from pathlib import Path

from werkzeug.security import check_password_hash

from app import create_app
from db import get_db
from tests.support import StoreTestCase


class AccessTests(StoreTestCase):
    def test_login_csrf_logout(self):
        self.assertEqual(self.client.get("/tables/products").location, "/login")
        self.assertEqual(self.client.post("/login").status_code, 400)
        self.assertEqual(self.post("/login", login="admin", password="wrong").status_code, 401)
        self.login()
        self.assertEqual(self.client.post("/employees/new").status_code, 400)
        self.assertEqual(self.client.post("/logout", data={"csrf_token": "ошибка"}).status_code, 400)
        self.assertEqual(self.post("/logout").location, "/login")
        self.assertEqual(self.client.get("/tables/employees").location, "/login")

    def test_all_tables_and_hidden_credentials(self):
        self.login()
        for name in ("products", "categories", "sales", "sale_items", "repairs", "change_history", "employees"):
            page = self.client.get("/tables/" + name)
            self.assertEqual(page.status_code, 200)
            self.assertIn("<table>", page.text)
            for forbidden in ("password_hash", "scrypt:", "admin123", "dns_store.db", "DB Browser", "<img"):
                self.assertNotIn(forbidden, page.text)
        self.assertEqual(self.client.get("/tables/sqlite_master").status_code, 404)

    def test_role_restrictions(self):
        for login in ("seller", "master"):
            self.login(login, login + "123")
            for path in ("/employees/new", "/employees/1/edit"):
                self.assertEqual(self.client.get(path).status_code, 403)
                self.assertEqual(self.post(path, role="admin", login="illegal", password="test1234",
                                           full_name="Тест", is_active="1").status_code, 403)
            for name in ("employees", "change_history"):
                self.assertEqual(self.client.get("/tables/" + name).status_code, 403)
            for name in ("products", "categories", "sales", "sale_items"):
                expected = 200 if login == "seller" else 403
                self.assertEqual(self.client.get("/tables/" + name).status_code, expected)
            self.post("/logout")

    def test_assigned_repairs_only(self):
        with self.app.app_context(), get_db() as db:
            db.execute("""INSERT INTO employees (login, full_name, password_hash, role)
                          SELECT 'other', 'Иван', password_hash, role FROM employees WHERE login = 'master'""")
            for name, technician in (("Своя", 3), ("Чужая", 4), ("Свободная", None)):
                db.execute("""INSERT INTO repairs
                    (accepted_by, customer_name, phone, device_type, model, problem, technician_id)
                    VALUES (2, ?, '000', 'ТВ', 'Тест', 'Шум', ?)""", (name, technician))
        self.login("master", "master123")
        page = self.client.get("/tables/repairs").text
        self.assertIn("Своя", page)
        self.assertNotIn("Чужая", page)
        self.assertNotIn("Свободная", page)

    def test_create_and_validate(self):
        self.login()
        data = dict(login="new", full_name="Сергей", role="seller", password="pass1234")
        for field, value in (("role", "invalid"), ("full_name", " "), ("password", "short"), ("login", "ADMIN")):
            self.assertEqual(self.post("/employees/new", **{**data, field: value}).status_code, 400)
        for role in ("seller", "technician"):
            self.assertEqual(self.post("/employees/new", **{**data, "role": role, "login": role + "2"}).status_code, 302)
            self.login(role + "2", "pass1234", self.app.test_client())
        with self.app.app_context():
            row = get_db().execute("SELECT password_hash FROM employees WHERE login='seller2'").fetchone()
            self.assertTrue(check_password_hash(row[0], "pass1234"))

    def test_change_role_reset_password_and_disable(self):
        self.login()
        other = self.app.test_client()
        self.login("seller", "seller123", other)
        self.post("/employees/2/edit", role="technician", is_active="1", password="changed123")
        self.assertEqual(other.get("/tables/products").location, "/login")
        self.assertEqual(self.post("/login", other, login="seller", password="seller123").status_code, 401)
        self.login("seller", "changed123", other)
        self.assertEqual(other.get("/tables/products").status_code, 403)
        self.post("/employees/2/edit", role="technician", is_active="0")
        self.run_command("init-db")
        self.run_command("demo-accounts")
        self.assertEqual(other.get("/tables/repairs").location, "/login")
        self.assertEqual(self.post("/login", other, login="seller", password="changed123").status_code, 401)
        self.post("/employees/2/edit", role="technician", is_active="1")
        self.login("seller", "changed123", other)

    def test_last_admin(self):
        self.login()
        for role, active in (("seller", "1"), ("admin", "0")):
            page = self.post("/employees/1/edit", role=role, is_active=active, password="changed123")
            self.assertEqual(page.status_code, 400)
            self.assertIn("последнего активного администратора", page.text)
        self.login(client=self.app.test_client())
        self.post("/employees/2/edit", role="admin", is_active="1")
        self.assertEqual(self.post("/employees/1/edit", role="seller", is_active="1").location, "/login")
        self.login("seller", "seller123")
        self.assertEqual(self.client.get("/tables/employees").status_code, 200)


class FirstAdminTests(unittest.TestCase):
    def test_create_admin_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app({"TESTING": True, "DATABASE": Path(tmp) / "new.db"})
            cli = app.test_cli_runner()
            self.assertEqual(cli.invoke(args=["init-db"]).exit_code, 0)
            args = ["create-admin", "--login", "first", "--name", "Анна"]
            passwords = "password1\npassword1\n"
            self.assertEqual(cli.invoke(args=args, input=passwords).exit_code, 0)
            args[2] = "second"
            self.assertNotEqual(cli.invoke(args=args, input=passwords).exit_code, 0)
            with app.app_context():
                rows = get_db().execute("SELECT login, role, password_hash FROM employees").fetchall()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["login"], "first")
                self.assertEqual(rows[0]["role"], "admin")
                self.assertTrue(check_password_hash(rows[0]["password_hash"], "password1"))
