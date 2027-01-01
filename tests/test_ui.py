from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class UITests(unittest.TestCase):
    def test_flutter_desk_keeps_the_approved_surface(self):
        source = (ROOT / "client/lib/main.dart").read_text(encoding="utf-8")
        self.assertIn("Política y privacidad", source)
        self.assertIn("Acepto y entro", source)
        self.assertIn("policyAccepted", source)
        self.assertIn("WAIT", source)
        self.assertIn("Price to beat", source)
        self.assertIn("Precio en vivo", source)
        self.assertIn("Learn", source)
        self.assertIn("Fundamental", source)
        self.assertIn("Derivados", source)
        self.assertIn("GDELT", source)
        self.assertIn("Comentarios", source)
        self.assertNotIn("TradingView", source)
        self.assertNotIn("Comprobación Polymarket", source)
        self.assertNotIn("ABSTENERSE", source)
        self.assertNotIn("geoblock", source.lower())

    def test_public_decision_hides_internal_panels(self):
        source = (ROOT / "client/lib/main.dart").read_text(encoding="utf-8")
        self.assertNotIn("MODELO APRENDIDO", source)
        self.assertNotIn("paperSummary", source)
        self.assertIn("reading == 'WAIT' ? null", source)

    def test_version_file(self):
        self.assertEqual((ROOT / "VERSION.txt").read_text(encoding="utf-8").strip(), "5TC_V2.0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
