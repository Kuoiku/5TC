from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PriceFetchTests(unittest.TestCase):
    def test_apk_fetch_matches_the_uncached_polymarket_queries(self):
        dart = (ROOT / "client/lib/poly_prices.dart").read_text(encoding="utf-8")
        host = (ROOT / "client/lib/desk_host_io.dart").read_text(encoding="utf-8")
        live = (ROOT / "client/lib/live.dart").read_text(encoding="utf-8")
        self.assertIn("historySeed", dart)
        self.assertIn("gammaEventsUri", dart)
        self.assertIn("'_'", dart)
        self.assertIn("positivePrice", dart)
        self.assertIn("_poly.read", host)
        self.assertIn("gammaEventsUri", host)
        self.assertNotIn("events?slug=btc-updown-5m-$start'", host)
        self.assertIn("poly_prices.dart", live)
        self.assertNotIn("twapLookbackSeconds': '60',\n      'variant': 'fiveminute',\n    });\n    final res = await http.get(uri)", live)
        self.assertIn("$key-beat", live)
        self.assertIn("$key-live", live)
        self.assertIn("final_price", live)
        host = (ROOT / "client/lib/desk_host_io.dart").read_text(encoding="utf-8")
        self.assertIn("paperHitCounts", host)
        self.assertIn("final_price", host)
        self.assertNotIn("'directionHits': 0", host)
        self.assertNotIn("'finalPrice': null", host)

    def test_desk_never_formats_a_missing_price_as_zero(self):
        script = (ROOT / "js/5tc.js").read_text(encoding="utf-8")
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("const btcPrice", script)
        self.assertIn("n > 0", script)
        self.assertNotIn("Number(state.twap.livePrice)", script)
        self.assertIn("atrasado", script)
        self.assertIn("btc(twap.livePrice)", html)
        self.assertNotIn("Number.isFinite(Number(twap.livePrice))", html)

    def test_collectors_reject_a_zero_and_retry_the_official_beat(self):
        server = (ROOT / "server.py").read_text(encoding="utf-8")
        desk = (ROOT / "lib/desk.mjs").read_text(encoding="utf-8")
        self.assertIn("def _btc_price", server)
        self.assertIn('cached("official:" + str(start), 1', server)
        self.assertIn('barrier:live:', server)
        self.assertIn("function btcPrice", desk)
        self.assertIn('cached("official:" + start, 1000', desk)
        self.assertIn("historySeed", server)
        self.assertIn("historySeed", desk)


if __name__ == "__main__":
    unittest.main(verbosity=2)
