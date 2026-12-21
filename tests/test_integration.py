import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app import create_app
from db import get_db
from tests.support import StoreTestCase


class SetupTests(unittest.TestCase):
    def test_new_database_preserves_user_changes_on_second_init(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "instance" / "dns_store.db"
            app = create_app({"TESTING": True, "DATABASE": path})
            self.assertEqual(app.test_client().get("/").status_code, 503)
            self.assertFalse(path.exists())
            cli = app.test_cli_runner()
            self.assertEqual(cli.invoke(args=["init-db"]).exit_code, 0)
            self.assertTrue(path.is_file())
            with app.app_context(), get_db() as db:
                self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT count(*) FROM products").fetchone()[0], 12)
                self.assertEqual(db.execute("SELECT count(*) FROM categories").fetchone()[0], 6)
                db.execute("UPDATE products SET stock=0, is_archived=1 WHERE id=2")
                db.execute("UPDATE categories SET name='ТВ' WHERE id=1")
            with closing(sqlite3.connect(path)) as external:
                snapshot = list(external.iterdump())
                self.assertEqual(cli.invoke(args=["init-db"]).exit_code, 0)
                self.assertEqual(list(external.iterdump()), snapshot)
                self.assertEqual(external.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(external.execute("PRAGMA integrity_check").fetchone(), ("ok",))


class IntegrationTests(StoreTestCase):
    def test_invalid_record_numbers(self):
        self.login()
        for path in ("/employees/{}/edit", "/products/{}/edit", "/restocks/{}",
                     "/categories/{}/edit", "/sales/{}", "/repairs/{}"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path.format(2**63)).status_code, 404)

    def set_short_db_timeout(self):
        @self.app.before_request
        def shorten_timeout():
            get_db().execute("PRAGMA busy_timeout = 100")

    def test_restock_never_reports_success_on_rollback(self):
        self.set_short_db_timeout()
        self.login()
        seller = self.app.test_client()
        self.login("seller", "seller123", seller)
        self.post("/restocks/new", seller, product_id="1", quantity="3")
        self.post("/restocks/1/status", status="approved")
        with closing(sqlite3.connect(self.app.config["DATABASE"])) as lock:
            lock.execute("BEGIN")
            lock.execute("SELECT * FROM products").fetchall()
            result = self.post("/restocks/1/status", status="received")
            lock.rollback()
            self.assertEqual(result.status_code, 503)
            self.assertNotIn("Товары получены", result.text)
            self.assertEqual(lock.execute("SELECT stock FROM products WHERE id=1").fetchone(), (7,))
            self.assertEqual(self.post("/restocks/1/status", status="received").status_code, 302)
            self.assertEqual(lock.execute("SELECT stock FROM products WHERE id=1").fetchone(), (10,))

    def test_database_locked_rollback_and_retry(self):
        self.set_short_db_timeout()
        self.login("seller", "seller123")
        data = dict(product_id=["1", "2"], quantity=["2", "1"])
        with closing(sqlite3.connect(self.app.config["DATABASE"])) as reader:
            before = list(reader.iterdump())
            # Другое приложение читает данные и не завершило транзакцию.
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM products").fetchall()
            result = self.post("/sales/new", **data)
            self.assertEqual(result.status_code, 503)
            self.assertIn("База данных занята", result.text)
            reader.rollback()
            self.assertEqual(list(reader.iterdump()), before)
            self.assertEqual(self.post("/sales/new", **data).status_code, 302)
            self.assertEqual(reader.execute("SELECT count(*) FROM sales").fetchone(), (1,))
            self.assertEqual(reader.execute("SELECT stock FROM products WHERE id=1").fetchone(), (5,))

    def test_repair_sale_history_interleaved_and_price_frozen(self):
        self.login("seller", "seller123")
        admin = self.app.test_client()
        self.login(client=admin)
        master = self.app.test_client()
        self.login("master", "master123", master)
        self.assertEqual(self.post("/sales/new", product_id="1", quantity="2").status_code, 302)
        self.assertEqual(self.post("/repairs/new", customer_name="Ирина", phone="70000000000",
                                   device_type="Ноутбук", model="Нота", problem="Шум",
                                   technician_id="3").status_code, 302)
        self.assertEqual(self.post("/products/1/edit", admin, price="12,05", stock="5", original_stock="5",
                                   name="Люмен 43 Лайт", sku="TV-043", category_id="1", supplier_id="1").status_code, 302)
        self.assertEqual(self.post("/sales/1/edit", admin, revision="1", reason="Ошибка количества",
                                   product_id="1", quantity="1").status_code, 302)
        self.assertEqual(self.post("/repairs/1/edit", master, revision="2", status="diagnostics").status_code, 302)
        self.assertEqual(self.post("/sales/1/cancel", admin, revision="3", reason="Отказ").status_code, 302)
        with closing(sqlite3.connect(self.app.config["DATABASE"])) as db:
            self.assertEqual(db.execute("SELECT stock,price_kopecks FROM products WHERE id=1").fetchone(), (7, 1205))
            self.assertEqual(db.execute("SELECT unit_price_kopecks FROM sale_items").fetchone(), (2499000,))
            self.assertEqual(db.execute("SELECT sale_id,repair_id,action FROM change_history ORDER BY id").fetchall(),
                             [(1, None, "created"), (None, 1, "intake"), (1, None, "edited"),
                              (None, 1, "progress"), (1, None, "cancelled")])
        self.assertNotIn("Ошибка количества", master.get("/repairs/1").text)
        self.assertNotIn("Диагностика", self.client.get("/sales/1").text)
