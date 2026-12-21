import re
import sqlite3

from tests.support import StoreTestCase


class CatalogTests(StoreTestCase):
    def row(self, sql, *params):
        # Читаем с диска в независимом соединении после завершения запроса.
        db = sqlite3.connect(self.app.config["DATABASE"])
        try:
            return db.execute(sql, params).fetchone()
        finally:
            db.close()

    def product_data(self, **changes):
        return dict({"sku": "ТСТ-01", "name": "Проверка", "category_id": "1", "supplier_id": "1",
                     "price": "12,05", "stock": "0"}, **changes)

    def receive(self, product_id, quantity):
        seller = self.app.test_client()
        self.login("seller", "seller123", seller)
        response = self.post("/restocks/new", seller, product_id=str(product_id), quantity=quantity)
        self.assertEqual(response.status_code, 302)
        for status in ("approved", "received"):
            result = self.post(response.location + "/status", status=status)
            self.assertEqual(result.status_code, 302)

    def test_create_edit_restock_and_reopen(self):
        self.login()
        response = self.post("/products/new", **self.product_data())
        self.assertEqual(response.status_code, 302)
        product_id, price, stock = self.row(
            "SELECT id,price_kopecks,stock FROM products WHERE sku=?", "ТСТ-01")
        self.assertEqual((price, stock), (1205, 0))
        url = f"/products/{product_id}"
        self.assertIn('value="12,05"', self.client.get(url + "/edit").text)
        edit = self.product_data(original_stock="0", stock="0", price="3.9", sku="ТСТ-02",
                                 name="Новое имя", category_id="2")
        self.assertEqual(self.post(url + "/edit", **edit).status_code, 302)
        self.receive(product_id, "7")
        self.run_command("init-db")
        self.assertEqual(self.row("SELECT sku,name,category_id,price_kopecks,stock FROM products WHERE id=?",
                                  product_id), ("ТСТ-02", "Новое имя", 2, 390, 7))

    def test_search_and_category_filter(self):
        self.login("seller", "seller123")
        for query, found, absent in [
            ({"q": "лЮмЕн 43"}, "TV-043", "TV-055"),
            ({"q": "fr-34"}, "Северика 340", "Северика 260"),
            ({"category": "4"}, "Кликса", "Северика"),
            ({"q": "Северика", "category": "4"}, "не найдено", "FR-340"),
            ({"q": "%"}, "не найдено", "TV-043"),
        ]:
            page = self.client.get("/tables/products", query_string=query)
            self.assertEqual(page.status_code, 200)
            self.assertIn(found, page.text)
            self.assertNotIn(absent, page.text)
            self.assertNotIn("Добавить товар", page.text)
            self.assertNotIn("Пополнить", page.text)
        self.assertEqual(self.client.get("/tables/products?category=abc").status_code, 400)

    def test_duplicate_sku_and_invalid_fields(self):
        self.login()
        for field, value in [("sku", " tv-043 "), ("sku", " "), ("name", ""),
                             ("category_id", "999"), ("category_id", "abc"), ("price", "1.999"),
                             ("price", "-1"), ("price", "NaN"), ("price", "9" * 17),
                             ("stock", "-1"), ("stock", "2.5"), ("stock", "9" * 19)]:
            with self.subTest(field=field, value=value):
                data = self.product_data(**{field: value})
                self.assertEqual(self.post("/products/new", **data).status_code, 400)
        self.assertEqual(self.row("SELECT count(*) FROM products"), (12,))
        self.post("/products/new", **self.product_data())
        self.assertEqual(self.post("/products/new", **self.product_data(sku="тст-01")).status_code, 400)
        for changes in ({"sku": "TV-055"}, {"stock": "-1"}):
            self.assertEqual(self.post("/products/1/edit", **self.product_data(original_stock="7", **changes)).status_code, 400)
        self.assertEqual(self.row("SELECT sku,stock FROM products WHERE id=1"), ("TV-043", 7))

    def test_restock_validation_and_stale_edit(self):
        self.login()
        seller = self.app.test_client()
        self.login("seller", "seller123", seller)
        for amount in ("-10", "0", "0.5", "9223372036854775807"):
            self.assertEqual(self.post("/restocks/new", seller, product_id="1", quantity=amount).status_code, 400)
        self.assertEqual(self.row("SELECT stock FROM products WHERE id=1"), (7,))
        self.receive(1, "3")
        response = self.post("/products/1/edit", **self.product_data(original_stock="7"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("Остаток изменился", response.text)
        self.assertEqual(self.row("SELECT sku,stock FROM products WHERE id=1"), ("TV-043", 10))

    def test_archive_and_restore(self):
        self.login()
        seller = self.app.test_client()
        self.login("seller", "seller123", seller)
        self.assertEqual(self.client.post("/products/1/archive", data={"archived": "1"}).status_code, 400)
        self.assertEqual(self.post("/products/1/archive", archived="1").status_code, 302)
        self.assertNotIn("TV-043", seller.get("/tables/products").text)
        self.assertEqual(seller.get("/tables/products?status=archived").status_code, 403)
        self.assertIn("TV-043", self.client.get("/tables/products?status=archived").text)
        self.assertEqual(self.post("/restocks/new", seller, product_id="1", quantity="1").status_code, 400)
        self.assertEqual(self.post("/products/new", **self.product_data(sku="tv-043")).status_code, 400)
        self.assertEqual(self.row("SELECT stock,is_archived FROM products WHERE id=1"), (7, 1))
        self.post("/products/1/archive", archived="0")
        self.assertIn("TV-043", seller.get("/tables/products").text)

    def test_categories_in_id_order_after_rename_and_add(self):
        self.login()
        self.post("/categories/1/edit", name="Яркие экраны")
        self.post("/categories/new", name="Акустика")
        page = self.client.get("/tables/categories")
        self.assertEqual(re.findall(r"<td>([0-9]+)</td>", page.text), list("1234567"))
        self.assertIn('href="/tables/products?category=1">Яркие экраны</a>', page.text)
        self.assertIn('href="/tables/products?category=7">Акустика</a>', page.text)

    def test_categories(self):
        self.login()
        self.assertEqual(self.post("/categories/new", name="Акустика").status_code, 302)
        self.assertEqual(self.post("/categories/new", name=" акустика ").status_code, 400)
        self.assertEqual(self.post("/categories/1/edit", name="Акустика").status_code, 400)
        self.assertEqual(self.post("/categories/1/edit", name="ТВ").status_code, 302)
        page = self.client.get("/tables/products?category=1")
        self.assertIn("<td>ТВ</td>", page.text)
        self.assertIn("TV-043", page.text)

    def test_admin_only(self):
        for login in ("seller", "master"):
            self.login(login, login + "123")
            for path in ("/products/new", "/products/1/edit",
                         "/categories/new", "/categories/1/edit"):
                self.assertEqual(self.client.get(path).status_code, 403)
                self.assertEqual(self.post(path, **self.product_data(quantity="4", original_stock="7")).status_code, 403)
            self.assertEqual(self.post("/products/1/archive", archived="1").status_code, 403)
            self.post("/logout")
        self.assertEqual(self.row("SELECT stock,is_archived FROM products WHERE id=1"), (7, 0))
