import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import local_updater
from scraper import clean_html_aggressive

from scrape_common import decode_bytes, is_useful_content, repair_mojibake


class ScrapeCommonTests(unittest.TestCase):
    def test_repairs_utf8_text_decoded_as_latin1(self):
        original = "対象店舗で最大20％ポイント還元｜三菱UFJカード セブン-イレブン"
        broken = original.encode("utf-8").decode("latin-1")

        self.assertEqual(repair_mojibake(broken), original)

    def test_decodes_utf8_without_charset(self):
        html = "<html><body>三菱UFJ 対象店舗 セブン-イレブン</body></html>"
        decoded = decode_bytes(html.encode("utf-8"), {"content-type": "text/html"})

        self.assertIn("三菱UFJ", decoded)
        self.assertIn("対象店舗", decoded)

    def test_rejects_non_official_content(self):
        self.assertFalse(is_useful_content("MUFG", "Access Denied" * 100))

    def test_accepts_expected_mufg_markers(self):
        html = "三菱UFJ 対象店舗 セブン " + ("説明文" * 300)

        self.assertTrue(is_useful_content("MUFG", html))


class MufgCacheTests(unittest.TestCase):
    def test_cache_round_trips_the_live_section_without_markup(self):
        section = "三菱UFJ 対象店舗 セブン &amp; &lt;条件&gt; " + "説明文" * 300
        html = f'<main><p>対象外の説明</p><section id="anc01">{section}</section></main>'
        with tempfile.TemporaryDirectory() as tmp, patch.object(local_updater, "CACHE_DIR", tmp), patch.object(
            local_updater.SESSION, "get", return_value=self.response(html)
        ):
            self.assertTrue(local_updater.fetch_and_save("MUFG", local_updater.URLS["MUFG"]))
            cached = (Path(tmp) / "MUFG.html").read_text(encoding="utf-8")
            self.assertIn('id="anc01"', cached)
            extracted = clean_html_aggressive(cached, "MUFG")
            self.assertEqual(extracted, clean_html_aggressive(html, "MUFG"))
            self.assertTrue(is_useful_content("MUFG", extracted))
            self.assertIn("& <条件>", extracted)
            self.assertNotIn("対象外の説明", extracted)

    def test_invalid_section_keeps_existing_cache(self):
        valid_text = "三菱UFJ 対象店舗 セブン " + "説明文" * 300
        for bad_section in ("", '<section id="anc01">Access Denied</section>'):
            html = f"<main>{valid_text}{bad_section}</main>"
            with self.subTest(bad_section=bad_section), tempfile.TemporaryDirectory() as tmp, patch.object(
                local_updater, "CACHE_DIR", tmp
            ), patch.object(local_updater.SESSION, "get", return_value=self.response(html)):
                path = Path(tmp) / "MUFG.html"
                path.write_text("existing", encoding="utf-8")
                self.assertFalse(local_updater.fetch_and_save("MUFG", local_updater.URLS["MUFG"]))
                self.assertEqual(path.read_text(encoding="utf-8"), "existing")

    @staticmethod
    def response(html):
        return Mock(content=html.encode("utf-8"), headers={"content-type": "text/html; charset=utf-8"})


if __name__ == "__main__":
    unittest.main()
