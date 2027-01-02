from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class UITests(unittest.TestCase):
    def test_restored_desk_keeps_v111_panels(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        for needle in (
            "PRICE TO BEAT",
            "POLYMARKET",
            "RSI",
            "MACD",
            "BOLLINGER",
            "Fear &amp; Greed",
            "FUNDING RATE",
            "OPEN INTEREST",
            "MARK / INDEX",
            "CALENDARIO MACRO",
            "GDELT",
            "HISTORIAL Y LECCIONES",
            "MODELO APRENDIDO",
            "Política y privacidad",
            "Acepto",
            "policyScroll",
            "LEARN",
            "liveMatchDot",
            "beatMatchDot",
            "$0.01 por cada $1",
        ):
            self.assertIn(needle, html)
        self.assertIn("price-pair", html)
        self.assertNotIn("client/build/web", html)
        self.assertNotIn("Comprobación Polymarket", html)
        self.assertNotIn("Polymarket restringe operar", html)
        self.assertNotIn("geoBanner", html)
        self.assertNotIn("tv_chart", html)
        self.assertNotIn("TRADINGVIEW", html)
        self.assertNotIn("Gráfico TradingView", html)
        policy = html.split('id="policyGate"', 1)[1].split('class="app-shell"', 1)[0]
        self.assertIn("No envía órdenes", policy)
        self.assertIn("Estados Unidos", policy)
        desk = html.split('class="app-shell"', 1)[1].split('id="learn"', 1)[0]
        self.assertNotIn("Solo lectura", desk)
        self.assertNotIn("recomendación de compra", desk)

    def test_missing_values_are_labeled(self):
        script = (ROOT / "js/5tc.js").read_text(encoding="utf-8")
        self.assertIn("sin dato", script)
        self.assertIn("WAIT", script)
        self.assertIn("paintCache", script)
        self.assertIn("windowsTotal", script)
        self.assertIn(" ventanas", script)
        self.assertNotIn("0.05 × p", script)

    def test_model_stays_off_static_serving(self):
        server = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn('if any(part in ("model", "docs")', server)
        self.assertNotIn("client\" / \"build\" / \"web", server)

    def test_version_file(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        css = (ROOT / "css/5tc.css").read_text(encoding="utf-8")
        self.assertEqual((ROOT / "VERSION.txt").read_text(encoding="utf-8").strip(), "5TC_V2.7.1")
        self.assertIn(".main-hide { display: none !important; }", css)
        self.assertIn('id="priceSource" class="main-hide"', html)
        self.assertIn('id="heroStrikeSource" class="main-hide"', html)
        self.assertIn('class="history-panel main-hide" id="historyPanel"', html)
        self.assertIn('href="#learn"', html)
        self.assertIn('id="paperCsv"', html)
        self.assertIn('class="side-icon main-hide" href="#indicators"', html)
        self.assertIn('class="side-icon main-hide" href="#learn"', html)
        self.assertIn('id="feedbackOpen"', html)
        self.assertIn('id="sideLive"', html)
        self.assertNotIn("la lectura pública es WAIT", html)
        self.assertIn("lectura del modelo", html)
        css = (ROOT / "css/5tc.css").read_text(encoding="utf-8")
        self.assertIn("policy-scroll", css)
        self.assertIn("safe-area-inset-bottom", css)
        script = (ROOT / "js/5tc.js").read_text(encoding="utf-8")
        self.assertNotIn("loadTradingView", script)
        self.assertNotIn("chartLast", script)
        self.assertIn("bgToggle", html)
        self.assertIn("learnCycle", html)
        self.assertIn("En la web solo funciona mientras la pestaña esté abierta.", html)
        self.assertIn("paintDecisionCard", script)
        self.assertIn("windowMovePct", script)
        self.assertIn("change24h", html)
        self.assertIn("id=\"change24h\"", html)
        self.assertIn(">24h<", html)
        self.assertNotIn("SESGO BAJISTA", script)
        self.assertNotIn("SESGO ALCISTA", script)
        self.assertIn("CONTEXTO TÉCNICO", html)
        self.assertIn("DECISIÓN DEL MODELO", html)
        self.assertIn("btcText(item.priceToBeat", script)
        self.assertIn("(precio en vivo − price to beat) / price to beat", html)
        self.assertIn("anticipada", html)
        self.assertIn("bloqueo anticipado", html)
        self.assertIn("decisionEarly", html)
        self.assertIn("signalEarly", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
