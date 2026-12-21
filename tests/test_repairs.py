from db import get_db
from tests.support import StoreTestCase


class RepairTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.login("seller", "seller123")
        self.master = self.app.test_client()
        self.admin = self.app.test_client()
        self.login("master", "master123", self.master)
        self.login(client=self.admin)
        self.data = dict(customer_name="Ева Ладова", phone="+7 (000) 000-01-23",
                         device_type="Планшет", model="Луч 12", problem="Не включается",
                         technician_id="3")

    def create(self, **kwargs):
        response = self.post("/repairs/new", **{**self.data, **kwargs})
        self.assertEqual(response.status_code, 302, response.text)
        return response.location

    def rows(self, sql):
        with self.app.app_context():
            return [tuple(row) for row in get_db().execute(sql)]

    def snapshot(self):
        with self.app.app_context():
            return list(get_db().iterdump())

    def test_from_intake_to_issue(self):
        url = self.create(technician_id="")
        self.assertEqual(self.master.get(url).status_code, 404)
        self.assertEqual(self.post(url + "/edit", revision="1", technician_id="3",
                                   problem="Нет питания", phone="70000000456").status_code, 302)
        self.assertIn("Нет питания", self.master.get(url).text)
        for version, status, extra in [
            ("2", "diagnostics", {"diagnosis": "Неисправен разъём"}),
            ("3", "in_repair", {}),
            ("4", "ready", {"work_done": "Заменён разъём", "cost": "1234,05"}),
        ]:
            response = self.post(url + "/edit", self.master, revision=version, status=status, **extra)
            self.assertEqual(response.status_code, 302, response.text)
        self.assertIn("Выдать устройство", self.client.get(url).text)
        self.assertNotIn("Выдать устройство", self.master.get(url).text)
        self.assertEqual(self.post(url + "/issue", revision="5").status_code, 302)
        self.assertEqual(self.rows("SELECT status,accepted_by,technician_id,cost_kopecks,serial_number FROM repairs"),
                         [("issued", 2, 3, 123405, None)])
        self.assertEqual(self.rows("SELECT employee_id,action FROM change_history ORDER BY id"),
                         [(2, "intake"), (2, "repair_edit"), (3, "progress"), (3, "progress"),
                          (3, "progress"), (2, "issue")])
        card = self.client.get(url).text
        for text in ("Принят", "Диагностика", "В ремонте", "Готов к выдаче", "Выдан",
                     "Неисправен разъём", "Заменён разъём", "1\u00a0234,05", "70000000456"):
            self.assertIn(text, card)
        self.assertIn('href="/repairs/1"', self.admin.get("/tables/change_history").text)
        before = self.snapshot()
        self.assertEqual(self.post(url + "/issue", revision="6").status_code, 409)
        self.assertEqual(self.post(url + "/cancel", self.admin, revision="6").status_code, 409)
        self.assertEqual(self.post(url + "/edit", self.master, revision="6", cost="1").status_code, 403)
        self.assertEqual(self.post(url + "/edit", revision="6", phone="70000000000").status_code, 403)
        self.assertEqual(self.snapshot(), before)

    def test_master_isolation_reassignment_and_search(self):
        url = self.create(serial_number="S-567")
        self.post("/employees/new", self.admin, full_name="Другой мастер", role="technician",
                  login="other", password="other123")
        other = self.app.test_client()
        self.login("other", "other123", other)
        for term in ("№ 1", "ЕВА", "0000123", "лУч", "s-567", "планшет"):
            params = {"q": term, "status": "accepted"}
            page = self.master.get("/tables/repairs", query_string=params)
            self.assertIn('href="/repairs/1"', page.text)
            self.assertNotIn('href="/repairs/1"', other.get("/tables/repairs", query_string=params).text)
        self.assertNotIn("Ладова", self.client.get("/tables/repairs?status=issued").text)
        self.assertEqual(other.get(url).status_code, 404)
        self.assertEqual(other.get(url + "/edit").status_code, 404)
        self.assertEqual(self.post(url + "/edit", other, revision="1", cost="10").status_code, 404)
        self.assertEqual(self.post(url + "/edit", revision="1", technician_id="4").status_code, 302)
        self.assertEqual(self.master.get(url).status_code, 404)
        self.assertEqual(self.post(url + "/edit", self.master, revision="1", status="diagnostics").status_code, 404)
        self.assertIn("Другой мастер", other.get(url).text)

    def test_illegal_operations_and_fields(self):
        url = self.create()
        before = self.snapshot()
        for client, data in [
            (self.client, {"diagnosis": "Подмена"}), (self.client, {"status": "ready"}),
            (self.client, {"cost": "1"}), (self.master, {"customer_name": "Подмена"}),
            (self.master, {"technician_id": "1"}), (self.admin, {"accepted_by": "1"}),
        ]:
            self.assertEqual(self.post(url + "/edit", client, revision="1", **data).status_code, 403)
        for client in (self.master, self.admin):
            self.assertEqual(self.post(url + "/issue", client, revision="1").status_code, 403)
            self.assertEqual(client.get("/repairs/new").status_code, 403)
        for client in (self.client, self.master):
            self.assertEqual(self.post(url + "/cancel", client, revision="1").status_code, 403)
        for status in ("in_repair", "ready", "issued", "cancelled", "other"):
            self.assertEqual(self.post(url + "/edit", self.master, revision="1", status=status).status_code, 400)
        self.assertEqual(self.post(url + "/issue", revision="1").status_code, 409)
        self.assertEqual(self.master.post(url + "/edit", data={"status": "ready"}).status_code, 400)
        self.assertEqual(self.snapshot(), before)

    def test_validation_and_conflict(self):
        self.post("/employees/3/edit", self.admin, role="technician", is_active="0")
        for field, value in [("technician_id", "3"), ("technician_id", "2"), ("technician_id", "999"),
                             ("customer_name", " "), ("phone", "abc"), ("problem", "")]:
            data = {**self.data, "technician_id": "", field: value}
            self.assertEqual(self.post("/repairs/new", **data).status_code, 400)
        self.assertEqual(self.rows("SELECT count(*) FROM repairs"), [(0,)])
        url = self.create(technician_id="")
        self.assertEqual(self.post(url + "/edit", self.admin, status="diagnostics", revision="1").status_code, 400)
        self.assertEqual(self.post(url + "/edit", self.admin, cost="-1", revision="1").status_code, 400)
        self.assertEqual(self.post(url + "/edit", self.admin, cost="0", revision="1").status_code, 302)
        self.assertEqual(self.post(url + "/edit", revision="1", model="Другая").status_code, 409)
        self.assertEqual(self.rows("SELECT cost_kopecks,model FROM repairs"), [(0, "Луч 12")])

    def test_admin_cancel(self):
        url = self.create()
        self.assertEqual(self.post(url + "/edit", self.master, status="diagnostics", revision="1").status_code, 302)
        self.assertEqual(self.post(url + "/edit", self.master, status="accepted", revision="2").status_code, 400)
        self.assertEqual(self.post(url + "/cancel", self.admin, revision="2", reason="Отказ клиента").status_code, 302)
        self.assertIn("Отказ клиента", self.client.get(url).text)
        self.assertIn("Отменён", self.client.get("/tables/repairs?status=cancelled").text)
        self.assertEqual(self.post(url + "/edit", self.admin, revision="3", status="ready").status_code, 403)
        self.assertEqual(self.post(url + "/edit", self.admin, revision="3", model="Луч 13").status_code, 302)
        self.assertEqual(self.rows("SELECT status,model FROM repairs"), [("cancelled", "Луч 13")])
        self.assertEqual(self.rows("SELECT count(*) FROM change_history"), [(4,)])
