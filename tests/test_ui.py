from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]

class UITests(unittest.TestCase):
    def test_required_single_page_modules(self):
        html = (ROOT / 'index.html').read_text(encoding='utf-8')
        self.assertIn('BTC / USDT', html)
        self.assertIn('tv_chart', html)
        self.assertIn('POLYMARKET', html)
        self.assertIn('NEWS STREAM', html)
        self.assertIn('/js/engine.js', html)
        self.assertIn('/js/5tc.js', html)
        self.assertIn('ABSTENERSE', html)
        self.assertIn('SESIÓN COSTA RICA', html)
        self.assertIn('id="strikeLabel"', html)
        self.assertIn('id="heroStrikeValue"', html)
        self.assertIn('PRICE TO BEAT', html)
        js = (ROOT / 'js/5tc.js').read_text(encoding='utf-8')
        self.assertIn('function startClock()', js)
        self.assertNotIn('await refreshCore(true)', js)
        self.assertIn('function scheduleTradingView()', js)
        self.assertIn('hide_side_toolbar: true', js)
        self.assertNotIn("setInterval(() => loadTwap().catch(() => {}), 2000)", js)
        self.assertIn("'&':'&amp;'", js)
        self.assertIn("'<' : '&lt;'".replace(' ', ''), js.replace(' ', ''))
        self.assertIn("'>':'&gt;'", js)
        self.assertIn("'\"':'&quot;'", js)
        self.assertNotIn("'&':'&'", js)
        self.assertIn('safeHttpUrl', js)
        self.assertIn("parsed.protocol === 'http:' || parsed.protocol === 'https:'", js)
        self.assertNotIn("polyLink').href = p.url", js)
        self.assertIn('CALENDARIO MACRO', html)
        self.assertIn('/api/paper.csv', html)
        self.assertIn('P(UP) EXPERIMENTAL', html)
        self.assertIn('id="geoBanner"', html)
        self.assertIn('id="paperSummary"', html)
        self.assertIn('id="modelPanel"', html)
        self.assertIn('id="priceCheck"', html)
        self.assertIn('id="historyPanel"', html)
        self.assertIn('id="windowCountBadge"', html)
        self.assertIn('title="Ventanas recolectadas"', html)
        self.assertIn('windowCountBadge', js)
        self.assertIn('Comprobación Polymarket', html)
        self.assertIn('MODELO APRENDIDO', html)
        css = (ROOT / 'css/5tc.css').read_text(encoding='utf-8')
        self.assertNotIn('.feed-state b{display:none}', css.replace(' ', ''))
        self.assertIn('.feed-state.offline .pulse', css)
        self.assertIn('id="sideLiveText"', html)
        self.assertIn('5TC SENTINEL', html)
        self.assertNotIn('TSUNADE', html)
        self.assertIn('LECTURA TÉCNICA (NO PROBABILIDAD)', html)
        self.assertNotIn('MARK / SPOT BASIS', html)
        self.assertNotIn('MARKETDESK', html)
        self.assertNotIn('AAPL', html)

    def test_all_js_id_references_exist(self):
        html = (ROOT / 'index.html').read_text(encoding='utf-8')
        js = (ROOT / 'js/5tc.js').read_text(encoding='utf-8')
        ids = set(re.findall(r'\bid="([^"]+)"', html))
        used = set(re.findall(r"\$\('([^']+)'\)", js))
        self.assertEqual(sorted(used - ids), [])

    def test_no_local_marketdesk_assets(self):
        files = {str(p.relative_to(ROOT)) for p in ROOT.rglob('*') if p.is_file()}
        self.assertNotIn('js/app.js', files)
        self.assertNotIn('js/market-data.js', files)
        self.assertNotIn('js/snapshot-data.js', files)

if __name__ == '__main__':
    unittest.main(verbosity=2)
