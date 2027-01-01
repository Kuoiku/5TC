import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class XssTests(unittest.TestCase):
    def test_desk_escapes_external_text(self):
        source = (ROOT / "js/5tc.js").read_text(encoding="utf-8")
        self.assertIn("escapeHTML(a.title", source)
        self.assertIn("escapeHTML(ev.name)", source)
        self.assertIn("const escapeHTML", source)
        desk = (ROOT / "lib/desk.mjs").read_text(encoding="utf-8")
        self.assertIn("INSERT INTO comments", desk)
        server = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn("INSERT INTO comments", server)


if __name__ == "__main__":
    unittest.main(verbosity=2)
