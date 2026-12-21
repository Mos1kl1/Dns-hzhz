import re
import tempfile
import unittest
from pathlib import Path

from app import create_app


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = create_app({"TESTING": True, "DATABASE": Path(tmp.name) / "test.db"})
        self.cli = self.app.test_cli_runner()
        self.run_command("init-db")
        self.run_command("demo-accounts")
        self.client = self.app.test_client()

    def run_command(self, command):
        result = self.cli.invoke(args=[command])
        self.assertEqual(result.exit_code, 0, result.exception)

    def post(self, url, client=None, **data):
        client = client or self.client
        page = client.get("/", follow_redirects=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)[1]
        return client.post(url, data=dict(data, csrf_token=token))

    def login(self, name="admin", password="admin123", client=None):
        response = self.post("/login", client, login=name, password=password)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/")
