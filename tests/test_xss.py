import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class XssTests(unittest.TestCase):
    def test_flutter_renders_external_text_as_text(self):
        source = (ROOT / "client/lib/main.dart").read_text(encoding="utf-8")
        self.assertIn("item['title']", source)
        self.assertIn("item['name']", source)
        self.assertNotIn("innerHTML", source)
        self.assertNotIn("HtmlElementView", source)
        desk = (ROOT / "lib/desk.mjs").read_text(encoding="utf-8")
        self.assertIn("INSERT INTO comments", desk)
        server = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn("INSERT INTO comments", server)


if __name__ == "__main__":
    unittest.main(verbosity=2)
