import os
import tempfile
import threading
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright

_TMP = tempfile.TemporaryDirectory()
os.environ["FIVETC_DB_PATH"] = str(Path(_TMP.name) / "xss.sqlite3")
os.environ["ADMIN_PASSWORD"] = "test-secret"

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server

HEADLINE = '<img src=x onerror="window.__xssHeadline=1"><script>window.__xssHeadline=1</script>Titular'
DOMAIN = '"><img src=x onerror="window.__xssDomain=1">'
COMMENT = '<img src=x onerror="window.__xssComment=1"><script>window.__xssComment=1</script>comentario'
MACRO = '<img src=x onerror="window.__xssMacro=1">IPC'
WHY = '<img src=x onerror="window.__xssWhy=1">postmortem'


class XssTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.DB_PATH = Path(_TMP.name) / "xss.sqlite3"
        server.ADMIN_PASSWORD = "test-secret"
        server.ADMIN_SECRET = "test-session-secret-32chars-minimum!!"
        server.SMTP_HOST = ""
        server.ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
        server.initialize_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)
        _TMP.cleanup()

    def test_malicious_headline_and_comment_do_not_execute(self):
        dialogs = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path="/usr/bin/google-chrome",
                headless=True,
                args=["--no-sandbox"],
            )
            page = browser.new_page()
            page.on("dialog", lambda dialog: dialogs.append(dialog.message) or dialog.dismiss())
            page.add_init_script("window.__xssHeadline=0;window.__xssDomain=0;window.__xssComment=0;window.__xssMacro=0;window.__xssWhy=0;")

            def fulfill(route, payload):
                route.fulfill(status=200, content_type="application/json", body=payload)

            page.route("**/api/news", lambda route: fulfill(route, """{
                "articles": [{
                    "title": %s,
                    "url": "javascript:window.__xssHeadline=1",
                    "domain": %s,
                    "seendate": "20261231T120000Z",
                    "sourcecountry": "<svg onload=window.__xssDomain=1>"
                }]
            }""" % (__import__("json").dumps(HEADLINE), __import__("json").dumps(DOMAIN))))
            page.route("**/api/macro", lambda route: fulfill(route, """{
                "source": "XOOMAR",
                "events": [{
                    "name": %s,
                    "scheduledAt": "2026-12-31T15:00:00Z",
                    "importance": "<img src=x onerror=window.__xssMacro=1>",
                    "actual": "<script>window.__xssMacro=1</script>"
                }]
            }""" % __import__("json").dumps(MACRO)))
            page.route("**/api/paper", lambda route: fulfill(route, """{
                "resolved": 1,
                "board": {
                    "history": [{
                        "decision": "ABSTENERSE",
                        "outcome": "UP",
                        "confidence": 0.5,
                        "decisionAt": "2026-12-31T00:01:30+00:00",
                        "priceToBeat": 100,
                        "livePrice": 101,
                        "finalPrice": 102,
                        "why": %s
                    }],
                    "lessons": []
                }
            }""" % __import__("json").dumps(WHY)))

            page.goto(f"http://127.0.0.1:{self.port}/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_function("() => document.querySelectorAll('#newsList .news-item').length > 0", timeout=15000)
            page.wait_for_function("() => document.querySelector('#macroList') && document.querySelector('#macroList').innerText.includes('IPC')", timeout=15000)
            page.wait_for_function("() => document.querySelector('#historyList') && document.querySelector('#historyList').innerText.includes('postmortem')", timeout=15000)

            news_html = page.locator("#newsList").inner_html()
            news_text = page.locator("#newsList").inner_text()
            self.assertIn("Titular", news_text)
            self.assertNotIn("<script", news_html.lower())
            self.assertNotIn("<img", news_html.lower())
            hrefs = page.eval_on_selector_all("#newsList a", "els => els.map(a => a.getAttribute('href') || '')")
            self.assertTrue(all(not href.lower().startswith("javascript:") for href in hrefs))
            self.assertEqual(page.locator("#newsList img").count(), 0)
            self.assertEqual(page.locator("#newsList script").count(), 0)

            page.click("#feedbackOpen")
            page.fill("#feedbackForm textarea[name=message]", COMMENT)
            page.fill("#feedbackForm input[name=name]", '<img src=x onerror="window.__xssComment=1">')
            page.click("#feedbackForm button[type=submit]")
            page.wait_for_function("() => document.querySelector('#feedbackStatus').textContent.includes('Comentario guardado')", timeout=10000)

            page.click("#adminOpen")
            page.fill("#adminLoginForm input[name=password]", "test-secret")
            page.click("#adminLoginForm button[type=submit]")
            page.wait_for_function("() => document.querySelector('#adminStats') && !document.querySelector('#adminStats').hidden && document.querySelector('#adminStats').innerText.includes('comentario')", timeout=10000)

            admin_html = page.locator("#adminStats").inner_html()
            admin_text = page.locator("#adminStats").inner_text()
            self.assertIn("comentario", admin_text)
            self.assertNotIn("<script", admin_html.lower())
            self.assertNotIn("<img", admin_html.lower())
            self.assertEqual(page.locator("#adminStats img").count(), 0)
            self.assertEqual(page.locator("#adminStats script").count(), 0)
            self.assertEqual(page.locator("#macroList img").count(), 0)
            self.assertEqual(page.locator("#historyList img").count(), 0)

            flags = page.evaluate("""() => ({
                headline: window.__xssHeadline,
                domain: window.__xssDomain,
                comment: window.__xssComment,
                macro: window.__xssMacro,
                why: window.__xssWhy
            })""")
            browser.close()

        self.assertEqual(dialogs, [])
        self.assertEqual(flags, {"headline": 0, "domain": 0, "comment": 0, "macro": 0, "why": 0})


if __name__ == "__main__":
    unittest.main(verbosity=2)
