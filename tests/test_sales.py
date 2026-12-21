from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from db import get_db
from tests.support import StoreTestCase


class SalesTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.login("seller", "seller123")
        self.admin = self.app.test_client()
        self.login(client=self.admin)

    def rows(self, sql, *params):
        with self.app.app_context():
            return [tuple(row) for row in get_db().execute(sql, params)]

    def snapshot(self):
        with self.app.app_context():
            return list(get_db().iterdump())

    def create(self):
        result = self.post("/sales/new", product_id=["1", "2"], quantity=["2", "1"],
                           price="1", total_kopecks="2", seller_id="1")
        self.assertEqual(result.status_code, 302)
        self.assertEqual(result.location, "/sales/1")

    def test_create_and_card(self):
        self.create()
        self.assertEqual(self.rows("SELECT seller_id,status,total_kopecks FROM sales"), [(2, "completed", 8897000)])
        self.assertEqual(self.rows("SELECT product_id,quantity,unit_price_kopecks FROM sale_items ORDER BY product_id"),
                         [(1, 2, 2499000), (2, 1, 3899000)])
        self.assertEqual(self.rows("SELECT stock FROM products WHERE id<=2 ORDER BY id"), [(5,), (3,)])
        self.assertIn('href="/sales/1"', self.client.get("/tables/sales").text)
        self.assertIn('href="/sales/1"', self.client.get("/tables/sale_items").text)
        card = self.client.get("/sales/1").text
        for field in ("TV-043", "TV-055", "88\u00a0970,00", "Илья Ладов", "Оформление"):
            self.assertIn(field, card)
        self.assertNotIn("Исправить продажу", card)
        self.assertIn("Исправить продажу", self.admin.get("/sales/1").text)

    def test_invalid_or_unavailable_lines_leave_no_sale(self):
        self.post("/products/3/archive", self.admin, archived="1")
        before = self.snapshot()
        for ids, amounts in [
            (["1", "2"], ["2", "5"]), (["1", "1"], ["2", "6"]), (["1"], []),
            (["3"], ["1"]), (["999"], ["1"]), (["1"], ["-1"]), (["1"], ["0"]),
            (["1"], ["1.5"]), (["1"], ["1" * 50]), ([""], ["1"]), ([], []),
        ]:
            with self.subTest(ids=ids, amounts=amounts):
                result = self.post("/sales/new", product_id=ids, quantity=amounts)
                self.assertEqual(result.status_code, 400)
                self.assertEqual(self.snapshot(), before)

    def test_correction_prices_stock_history_and_cancel(self):
        self.create()
        with self.app.app_context(), get_db() as db:
            db.execute("UPDATE products SET price_kopecks = 50 WHERE id IN (1, 3)")
        result = self.post("/sales/1/edit", self.admin, revision="1", reason="Заменили модель",
                           product_id=["1", "3"], quantity=["3", "2"], total_kopecks="0")
        self.assertEqual(result.status_code, 302)
        self.assertEqual(self.rows("SELECT product_id,quantity,unit_price_kopecks FROM sale_items ORDER BY product_id"),
                         [(1, 3, 2499000), (3, 2, 50)])
        self.assertEqual(self.rows("SELECT total_kopecks,seller_id FROM sales"), [(7497100, 2)])
        self.assertEqual(self.rows("SELECT stock FROM products WHERE id<=3 ORDER BY id"), [(4,), (4,), (1,)])
        self.assertEqual(self.rows("SELECT employee_id,action,reason FROM change_history ORDER BY id"),
                         [(2, "created", None), (1, "edited", "Заменили модель")])
        details = self.rows("SELECT details FROM change_history WHERE id=2")[0][0]
        for field in ("TV-043", "2 → 3", "TV-055", "1 → 0", "FR-260", "0 → 2"):
            self.assertIn(field, details)
        result = self.post("/sales/1/cancel", self.admin, revision="2", reason="Отказ клиента")
        self.assertEqual(result.status_code, 302)
        self.assertEqual(self.rows("SELECT stock FROM products WHERE id<=3 ORDER BY id"), [(7,), (4,), (3,)])
        self.assertEqual(self.rows("SELECT status,total_kopecks FROM sales"), [("cancelled", 7497100)])
        self.assertEqual(self.rows("SELECT count(*) FROM sale_items"), [(2,)])
        self.assertEqual(self.rows("SELECT employee_id,action,reason FROM change_history WHERE id=3"),
                         [(1, "cancelled", "Отказ клиента")])
        card = self.admin.get("/sales/1").text
        self.assertIn("Отказ клиента", card)
        self.assertNotIn("Отменить продажу", card)
        before = self.snapshot()
        for operation in ("cancel", "edit"):
            self.assertEqual(self.post("/sales/1/" + operation, self.admin, revision="3",
                                       reason="Повтор", product_id="1", quantity="1").status_code, 409)
        self.assertEqual(self.snapshot(), before)

    def test_failed_edit_and_rollback_after_partial_stock_update(self):
        self.create()
        before = self.snapshot()
        for reason, quantities in [(" ", ["1", "2"]), ("Много", ["1", "5"]), ("Без правок", ["2", "1"])]:
            response = self.post("/sales/1/edit", self.admin, revision="1", reason=reason,
                                 product_id=["1", "2"], quantity=quantities)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.post("/sales/1/cancel", self.admin, revision="1", reason=" ").status_code, 400)
        self.assertEqual(self.snapshot(), before)
        # Для первого товара возврат пройдёт, для второго приведёт к переполнению.
        with self.app.app_context(), get_db() as db:
            db.execute("UPDATE products SET stock=9223372036854775807 WHERE id=2")
        before = self.snapshot()
        result = self.post("/sales/1/cancel", self.admin, revision="1", reason="Возврат")
        self.assertEqual(result.status_code, 400)
        self.assertEqual(self.snapshot(), before)

    def test_archived_item_and_stale_revision(self):
        self.create()
        self.post("/products/1/archive", self.admin, archived="1")
        for qty, status in (("3", 400), ("1", 302)):
            result = self.post("/sales/1/edit", self.admin, revision="1", reason="Правка",
                               product_id=["1", "2"], quantity=[qty, "1"])
            self.assertEqual(result.status_code, status)
        self.assertEqual(self.rows("SELECT stock FROM products WHERE id=1"), [(6,)])
        before = self.snapshot()
        for operation in ("edit", "cancel"):
            result = self.post("/sales/1/" + operation, self.admin, revision="1", reason="Старая форма",
                               product_id="2", quantity="2")
            self.assertEqual(result.status_code, 409)
        self.assertEqual(self.snapshot(), before)

    def test_permissions_and_csrf(self):
        self.create()
        master = self.app.test_client()
        self.login("master", "master123", master)
        before = self.snapshot()
        for client, paths in [(self.client, ("1/edit", "1/cancel")), (self.admin, ("new",)),
                              (master, ("new", "1/edit", "1/cancel"))]:
            for path in paths:
                self.assertEqual(client.get("/sales/" + path).status_code, 403)
                response = self.post("/sales/" + path, client, product_id="1", quantity="1",
                                     reason="Правка", revision="1")
                self.assertEqual(response.status_code, 403)
        self.assertEqual(master.get("/sales/1").status_code, 403)
        self.assertEqual(self.client.post("/sales/new").status_code, 400)
        self.assertEqual(self.admin.post("/sales/1/cancel").status_code, 400)
        self.assertEqual(self.snapshot(), before)

    def test_two_sellers_competing_for_last_units(self):
        self.post("/employees/new", self.admin, full_name="Ирина Дымова", role="seller",
                  login="second", password="second123")
        second = self.app.test_client()
        self.login("second", "second123", second)
        barrier = Barrier(2)

        def buy(client):
            client.get("/sales/new")
            with client.session_transaction() as session:
                token = session["csrf"]
            barrier.wait(timeout=5)
            response = client.post("/sales/new", data={"product_id": "2", "quantity": "4",
                                                        "csrf_token": token})
            return response.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(buy, [self.client, second]))
        self.assertEqual(sorted(codes), [302, 400])
        self.assertEqual(self.rows("SELECT stock FROM products WHERE id=2"), [(0,)])
        self.assertEqual(self.rows("SELECT count(*) FROM sales"), [(1,)])
        self.assertEqual(self.rows("SELECT quantity FROM sale_items"), [(4,)])
        self.assertEqual(self.rows("SELECT count(*) FROM change_history"), [(1,)])
