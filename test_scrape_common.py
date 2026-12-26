import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import local_updater
import scraper

from scrape_common import decode_bytes, extract_mufg_section_text, is_useful_content, repair_mojibake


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
            extracted = extract_mufg_section_text(cached)
            self.assertEqual(extracted, extract_mufg_section_text(html))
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


class MufgStoreParserTests(unittest.TestCase):
    # Minimal synthetic HTML models schema, not a copy of the issuer page.
    names = ["スシロー", "オーケー", "くら寿司", "アカチャンホンポ", "松屋", "松のや", "マイカリー食堂"] + [f"店舗{i:02d}" for i in range(22)]

    @classmethod
    def fixture(cls, legacy=False):
        def panel(id, names):
            alt = " ".join(f"{name} ロゴ" for name in names)
            return (f'<div class="tabCntItem" id="{id}">'
                    f'<img class="pcOnly" alt="{alt}"><img class="spOnly" alt="{alt}"></div>')
        # Each group of photos must be explicitly identified for the old layout.
        if legacy:
            cards = "<p>国際ブランド別に対象店舗を確認してください。</p>"
            subset = [n for n in cls.names if n not in ("くら寿司", "オーケー")]
            panels = ('<a href="#std">Mastercard／Visa／JCB</a>'
                      '<a href="#amex">American Express</a>' + panel("std", cls.names) + panel("amex", subset))
        else:
            cards = "<p>Mastercard／Visa／JCB／American Express ® いずれの国際ブランドも対象です。</p>"
            panels = panel("all", cls.names)
        notes = {"スシロー": ["「お持ち帰りネット注文」も対象となります。", "デリバリーは対象外となります。"],
                 "オーケー": ["ネットスーパーのご利用は対象外となります。"],
                 "アカチャンホンポ": ["QUICPayご利用分は、対象外となります。"]}
        def detail(name, lines=()):
            return f'<ul class="listType05"><li>●{name}</li></ul>' + ('<ul class="listType01">' + ''.join(f'<li>{line}</li>' for line in lines) + '</ul>' if lines else '')
        details = ''.join(detail(n, notes.get(n, [])) for n in cls.names if n not in ("松屋", "松のや", "マイカリー食堂"))
        details += detail("松屋・松のや・マイカリー食堂（店舗券売機）", ["店頭対象"]) + detail("松弁ネット", ["公式注文対象"])
        general = ('<ul><li>※グローバルポイント Walletでのスマホ決済は、本サービスの対象外です。</li>'
                   '<li>※スマホでのタッチ決済は、本サービスの対象外です。</li>'
                   '<li>※Apple Pay（QUICPay）は、JCBまたはAmerican Express ® ではご利用いただけません。</li></ul>')
        return (f'<section id="anc01"><section><h3>対象カード</h3>{cards}</section>'
                f'<section id="apuriLinkParticipatingStores">{panels}</section>'
                f'<div class="acdContent">{details}</div><section><h3>対象のご利用方法</h3><p>カード払い対象</p></section></section>{general}')

    def test_unified_brand_and_channel_rules(self):
        rows, common = scraper.parse_mufg(self.fixture())
        rows = {r["name"]: r for r in rows}
        self.assertEqual(set(rows), set(self.names))
        for r in rows.values():
            self.assertIn("American Express対象", r["conditions"]["payment_method"])
            self.assertIn("Amexも対象", r["conditions"]["note"])
        self.assertIn("お持ち帰りネット注文", rows["スシロー"]["conditions"]["note"])
        self.assertIn("デリバリーは対象外", rows["スシロー"]["conditions"]["note"])
        self.assertNotIn("お持ち帰りネット注文", rows["スシロー"]["aliases"])
        self.assertIn("ネットスーパーのご利用は対象外", rows["オーケー"]["conditions"]["note"])
        self.assertIn("QUICPayご利用分は、対象外", rows["アカチャンホンポ"]["conditions"]["note"])
        self.assertIn("JCBまたはAmerican Express", common)
        self.assertIn("スマホでのタッチ決済は、本サービスの対象外", common)

    def test_legacy_nonidentical_brand_lists(self):
        rows, _ = scraper.parse_mufg(self.fixture(legacy=True))
        rows = {r["name"]: r for r in rows}
        self.assertIn("Amexの一覧にも掲載", rows["スシロー"]["conditions"]["note"])
        self.assertIn("Amexの対象店舗一覧には掲載なし", rows["くら寿司"]["conditions"]["note"])

    def test_unidentified_or_inconsistent_lists_fail(self):
        valid = self.fixture()
        cases = {
            "missing_declaration": valid.replace("いずれの国際ブランドも対象です。", ""),
            "missing_mobile": valid.replace('class="spOnly"', 'class="other"'),
            "different_images": valid.replace("オーケー ロゴ", "", 1),
            "missing_detail": valid.replace('<ul class="listType05"><li>●店舗00</li></ul>', ""),
            "missing_payment_condition": valid.replace("※スマホでのタッチ決済は、本サービスの対象外です。", ""),
            "unlabelled_legacy": self.fixture(legacy=True).replace('>American Express</a>', '>別ブランド</a>'),
        }
        for case, bad in cases.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                scraper.parse_mufg(bad)

    def test_failed_generation_never_replaces_prior_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "data.json"
            previous = json.dumps({"meta": {}, "stores": []}).encode()
            output.write_bytes(previous)
            invalid = self.fixture().replace("いずれの国際ブランドも対象です。", "")
            with patch.object(scraper, "get_sources", return_value=("", invalid)), patch.object(scraper, "parse_smbc", return_value=[]), patch("sys.argv", ["scraper.py", "--output", str(output)]):
                with self.assertRaises(ValueError):
                    scraper.main()
            self.assertEqual(output.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
