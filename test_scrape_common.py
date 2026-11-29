import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import check_model
import local_updater
import scraper
from gemini_config import configured_model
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


class UpdateRecoveryTests(unittest.TestCase):
    def test_shared_default_migrates_legacy_alias_and_honors_explicit_models(self):
        for configured, expected in [
            ("", "gemini-3.8-flash"),
            ("gemini-flash-latest", "gemini-3.8-flash"),
            ("gemini-3.5-flash-lite", "gemini-3.5-flash-lite"),
        ]:
            with self.subTest(configured=configured), patch.dict(os.environ, {"GEMINI_MODEL_ID": configured}):
                self.assertEqual(configured_model(), expected)

    def test_health_check_requires_actual_json_generation(self):
        with patch.object(check_model, "create_client") as factory:
            context = factory.return_value
            generate = context.__enter__.return_value.models.generate_content
            generate.return_value.text = '{"ok": true}'
            check_model.check_model_config()
            generate.assert_called_once()
            context.__exit__.assert_called_once_with(None, None, None)

            generate.side_effect = RuntimeError("404")
            with self.assertRaisesRegex(RuntimeError, "404"):
                check_model.check_model_config()
            self.assertEqual(context.__exit__.call_count, 2)

    def test_overloaded_model_falls_back_to_another_flash_model(self):
        payload = {"error": {"code": 503, "status": "UNAVAILABLE", "message": "busy"}}
        busy = scraper.APIError(503, payload)
        with patch.object(scraper, "MODEL_ID", "gemini-3.8-flash"), patch.object(
            scraper, "get_client"
        ) as client, patch.object(scraper.time, "sleep"):
            generate = client.return_value.models.generate_content
            generate.side_effect = [busy, busy, Mock(text="ready")]
            self.assertEqual(scraper.generate_store_response("test"), "ready")
            self.assertEqual(
                [call.kwargs["model"] for call in generate.call_args_list],
                ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.6-flash"],
            )

    def test_auth_error_does_not_retry(self):
        denied = scraper.APIError(403, {"error": {"message": "denied"}})
        with patch.object(scraper, "get_client") as client:
            generate = client.return_value.models.generate_content
            generate.side_effect = denied
            with self.assertRaises(scraper.APIError):
                scraper.generate_store_response("test")
            generate.assert_called_once()

    def test_smbc_links_are_restored_from_the_source_html(self):
        items = [
            {"name": "サイゼリヤ", "official_list_url": None},
            {"name": "ケンタッキーフライドチキン", "official_list_url": None},
        ]
        scraper.attach_smbc_store_links(items, '<a href="/mem/wp/store_list/saizeriya.jsp">一覧</a>')
        self.assertEqual(items[0]["official_list_url"], "https://www.smbc-card.com/mem/wp/store_list/saizeriya.jsp")
        self.assertIsNone(items[1]["official_list_url"])

    def test_failed_generation_exits_and_keeps_existing_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            existing = '{"stores":[{"name":"既存"}]}'
            path.write_text(existing, encoding="utf-8")
            with patch.object(scraper, "DATA_FILE", path), patch.object(
                scraper, "fetch_and_extract", side_effect=[[{"name": "新規"}], None]
            ), patch.object(scraper, "REFERRAL_URLS", {}), patch.object(scraper.time, "sleep"):
                with self.assertRaises(SystemExit) as exit_error:
                    scraper.main()
            self.assertEqual(exit_error.exception.code, 1)
            self.assertEqual(path.read_text(encoding="utf-8"), existing)


if __name__ == "__main__":
    unittest.main()
