from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from db import get_db
from tests.support import StoreTestCase


class RestockTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.login("seller", "seller123")
        self.admin = self.app.test_client()
        self.login(client=self.admin)

    def rows(self, sql):
        with self.app.app_context():
            return [tuple(row) for row in get_db().execute(sql)]

    def create(self):
        response = self.post("/restocks/new", product_id=["1", "7"], quantity=["3", "2"],
                             supplier_id=["2", "1"], comment="Нужны для витрины")
        self.assertEqual(response.status_code, 302)
        return response.location

    def change(self, url, status, comment=""):
        return self.post(url + "/status", self.admin, status=status, comment=comment)

    def stock(self):
        return self.rows("SELECT stock FROM products WHERE id IN (1,7) ORDER BY id")

    def test_supplier_snapshot_and_receipt(self):
        self.assertEqual(self.rows("SELECT count(*) FROM suppliers"), [(2,)])
        url = self.create()
        self.assertEqual(self.rows("SELECT product_id,supplier_id,quantity FROM restock_items ORDER BY product_id"),
                         [(1, 1, 3), (7, 2, 2)])
        response = self.post("/products/1/edit", self.admin, name="Люмен 43 Лайт", sku="TV-043",
                             stock="7", original_stock="7", price="24990", category_id="1", supplier_id="2")
        self.assertEqual(response.status_code, 302)
        self.run_command("init-db")
        self.assertEqual(self.rows("SELECT supplier_id FROM products WHERE id=1"), [(2,)])
        self.assertIn("Волга БытТехника", self.client.get(url).text)
        self.assertEqual(self.stock(), [(7,), (24,)])
        self.assertEqual(self.change(url, "received").status_code, 409)
        self.assertEqual(self.change(url, "approved").status_code, 302)
        self.assertEqual(self.stock(), [(7,), (24,)])
        self.assertEqual(self.change(url, "received").status_code, 302)
        self.assertEqual(self.change(url, "received").status_code, 409)
        self.assertEqual(self.change(url, "cancelled").status_code, 409)
        self.assertEqual(self.stock(), [(10,), (26,)])
        self.assertEqual(self.rows("SELECT employee_id,status FROM restock_history ORDER BY id"),
                         [(2, "pending"), (1, "approved"), (1, "received")])
        history = self.admin.get("/tables/change_history").text
        self.assertIn('href="/restocks/1"', history)
        self.assertIn("7 → 10", history)
        self.assertIn("24 → 26", history)

    def test_roles_and_direct_stock_changes(self):
        url = self.create()
        master = self.app.test_client()
        self.login("master", "master123", master)
        for path in (url, "/tables/restocks", "/restocks/new"):
            self.assertEqual(master.get(path).status_code, 403)
        self.assertEqual(self.post(url + "/status", master, status="approved").status_code, 403)
        self.assertEqual(self.post("/restocks/new", self.admin, product_id="1", quantity="1").status_code, 403)
        self.assertEqual(self.admin.post(url + "/status", data={"status": "approved"}).status_code, 400)
        for target in ("approved", "rejected", "received"):
            self.assertEqual(self.post(url + "/status", status=target).status_code, 403)
        self.post("/employees/new", self.admin, full_name="Ирина Дымова", role="seller",
                  login="other", password="other123")
        other = self.app.test_client()
        self.login("other", "other123", other)
        self.assertEqual(other.get(url).status_code, 404)
        self.assertNotIn('href="/restocks/1"', other.get("/tables/restocks").text)
        self.assertEqual(self.post(url + "/status", other, status="cancelled").status_code, 404)
        self.assertEqual(self.post("/products/1/restock", self.admin, quantity="3").status_code, 404)
        result = self.post("/products/1/edit", self.admin, name="ТВ", price="1", sku="TV-043",
                           category_id="1", supplier_id="1", stock="10", original_stock="7")
        self.assertEqual(result.status_code, 400)
        self.assertEqual(self.stock(), [(7,), (24,)])

    def test_cancel_reject_and_roll_back_archived_item(self):
        first = self.create()
        self.assertEqual(self.post(first + "/status", status="cancelled").status_code, 302)
        self.assertEqual(self.change(first, "approved").status_code, 409)
        second = self.create()
        self.change(second, "rejected", "Уже заказано")
        self.assertIn("Уже заказано", self.client.get(second).text)
        self.assertEqual(self.change(second, "approved").status_code, 409)
        third = self.create()
        self.change(third, "approved")
        self.assertEqual(self.post(third + "/status", status="cancelled").status_code, 409)
        self.post("/products/7/archive", self.admin, archived="1")
        self.change(third, "received")
        self.assertIn("в архиве", self.admin.get(third).text)
        self.assertEqual(self.rows("SELECT status FROM restock_requests ORDER BY id"),
                         [("cancelled",), ("rejected",), ("approved",)])
        self.change(third, "cancelled")
        self.assertEqual(self.stock(), [(7,), (24,)])
        self.assertEqual(self.rows("SELECT count(*) FROM restock_history WHERE status='received'"), [(0,)])

    def test_bad_rows_do_not_create_requests(self):
        for ids, amounts in [([], []), (["1", "1"], ["2", "3"]), (["1"], []),
                             (["1", "7"], ["1", "-1"]), (["1", "999"], ["1", "3"])]:
            response = self.post("/restocks/new", product_id=ids, quantity=amounts)
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.rows("SELECT count(*) FROM restock_requests"), [(0,)])
        self.assertEqual(self.rows("SELECT count(*) FROM restock_history"), [(0,)])

    def test_concurrent_confirmation(self):
        url = self.create()
        self.change(url, "approved")
        second = self.app.test_client()
        self.login(client=second)
        barrier = Barrier(2)

        def confirm(client):
            client.get(url)
            with client.session_transaction() as session:
                token = session["csrf"]
            barrier.wait(timeout=5)
            return client.post(url + "/status", data={"csrf_token": token, "status": "received"}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(confirm, [self.admin, second])), [302, 409])
        self.assertEqual(self.stock(), [(10,), (26,)])
