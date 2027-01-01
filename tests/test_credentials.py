import os
import random
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.TemporaryDirectory()
os.environ.setdefault("FIVETC_DB_PATH", str(Path(_TMP.name) / "cred.sqlite3"))
os.environ.setdefault("ADMIN_PASSWORD", "test-secret")

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import backfill
import server
import setup_env


class CredentialTests(unittest.TestCase):
    def test_setup_rotates_only_credential_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".env.example").write_text(
                "HOST=127.0.0.1\nADMIN_PASSWORD=CAMBIA_ESTA_CONTRASENA_LARGA\nADMIN_SESSION_SECRET=GENERA_UN_SECRETO_ALEATORIO_DE_32_O_MAS_CARACTERES\nSMTP_TO=keep@example.com\n",
                encoding="utf-8",
            )
            (root / ".env").write_text(
                "HOST=127.0.0.1\nPORT=8123\nADMIN_PASSWORD=old-password-value\nADMIN_SESSION_SECRET=old-session-secret-32chars-minimum\nADMIN_SESSION_VERSION=4\nSMTP_TO=keep@example.com\n# comentario\n",
                encoding="utf-8",
            )
            result = setup_env.rotate(root)
            text = (root / ".env").read_text(encoding="utf-8")
            values = setup_env.parse_assignments(text)
            self.assertEqual(values["HOST"], "127.0.0.1")
            self.assertEqual(values["PORT"], "8123")
            self.assertEqual(values["SMTP_TO"], "keep@example.com")
            self.assertIn("# comentario", text)
            self.assertNotEqual(values["ADMIN_PASSWORD"], "old-password-value")
            self.assertNotEqual(values["ADMIN_SESSION_SECRET"], "old-session-secret-32chars-minimum")
            self.assertNotEqual(values["ADMIN_PASSWORD"], values["ADMIN_SESSION_SECRET"])
            self.assertGreaterEqual(len(values["ADMIN_SESSION_SECRET"]), 32)
            self.assertEqual(values["ADMIN_SESSION_VERSION"], "5")
            self.assertEqual(result["password"], values["ADMIN_PASSWORD"])
            self.assertGreaterEqual(len(result["password"]), 16)

    def test_circular_blocks_keep_contiguous_days(self):
        days = [f"2026-01-{index:02d}" for index in range(1, 11)]
        rng = random.Random(3)
        picked = backfill.circular_day_blocks(days, 3, rng)
        self.assertEqual(len(picked), len(days))
        index = {day: position for position, day in enumerate(days)}
        contiguous = 0
        for left, right in zip(picked, picked[1:]):
            if (index[right] - index[left]) % len(days) == 1:
                contiguous += 1
        self.assertGreaterEqual(contiguous, len(days) - (len(days) // 3) - 1)

    def test_env_is_ignored_and_untracked(self):
        root = Path(__file__).resolve().parents[1]
        ignore = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(".env", ignore)
        self.assertTrue((root / ".env.example").is_file())


class SessionRotationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.DB_PATH = Path(os.environ["FIVETC_DB_PATH"])
        server.ADMIN_PASSWORD = "test-secret"
        server.ADMIN_SECRET = "test-session-secret-32chars-minimum!!"
        server.ADMIN_SESSION_VERSION = "1"
        server.SMTP_HOST = ""
        server.ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
        server.initialize_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.thread = __import__("threading").Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def request(self, method, path, payload=None, cookie=None):
        import http.client
        import json
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        headers = {"Host": f"127.0.0.1:{self.port}"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload)
        if cookie:
            headers["Cookie"] = cookie
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        data = response.read()
        headers_out = dict(response.getheaders())
        status = response.status
        conn.close()
        return status, data, headers_out

    def login_cookie(self) -> str:
        status, _, headers = self.request("POST", "/api/admin/login", {"password": "test-secret"})
        self.assertEqual(status, 200)
        return headers["Set-Cookie"].split(";", 1)[0]

    def test_rotating_secret_invalidates_previous_session(self):
        cookie = self.login_cookie()
        status, _, _ = self.request("GET", "/api/admin/stats", cookie=cookie)
        self.assertEqual(status, 200)
        previous = server.ADMIN_SECRET
        try:
            server.ADMIN_SECRET = "rotated-session-secret-32chars-min!!"
            status, _, _ = self.request("GET", "/api/admin/stats", cookie=cookie)
            self.assertEqual(status, 401)
        finally:
            server.ADMIN_SECRET = previous

    def test_rotating_session_version_invalidates_previous_session(self):
        cookie = self.login_cookie()
        status, _, _ = self.request("GET", "/api/admin/stats", cookie=cookie)
        self.assertEqual(status, 200)
        previous = server.ADMIN_SESSION_VERSION
        try:
            server.ADMIN_SESSION_VERSION = "2"
            status, _, _ = self.request("GET", "/api/admin/stats", cookie=cookie)
            self.assertEqual(status, 401)
        finally:
            server.ADMIN_SESSION_VERSION = previous
