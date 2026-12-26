"""Generate the demo's data from the two card issuers. No API key or LLM."""
import argparse
import json
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from scrape_common import build_session, headers_for, decode_response

URLS = {
    "SMBC": "https://www.smbc-card.com/mem/wp/vpoint_up_program/index.jsp",
    "MUFG": "https://www.cr.mufg.jp/mufgcard/point/global/save/convenience_store/index.html",
}
ALIASES = {
    "セブンイレブン": ["セブン", "セブイレ", "7-Eleven"],
    "マクドナルド": ["マック", "マクド", "McDonald's"],
    "ケンタッキーフライドチキン": ["ケンタ", "KFC"],
    "サイゼリヤ": ["サイゼ", "サイゼリア"],
    "スターバックス": ["スタバ", "Starbucks"],
    "吉野家": ["よしのや", "吉牛"],
    "餃子の王将": ["ぎょうざのおうしょう", "ぎょうざ", "王将"],
    "ローソン": ["Lawson"],
    "松屋": ["まつや"], "松のや": ["まつのや"], "ドミー": ["Domy"],
}
MUFG_LOGO_NAMES = {
    "コカコーラ自販機": "コカコーラ",
    "ピザハットオンライン": "ピザハット",
    "三和フードワン": "スーパー三和",
}


def key(s):
    return "".join(c for c in unicodedata.normalize("NFKC", s).casefold() if c.isalnum())


def text(node):
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True))


def unique(values):
    return list(dict.fromkeys(x for x in values if x))


def official_link(bank, href):
    u = urljoin(URLS[bank], href)
    if urlparse(u).scheme != "https" or urlparse(u).netloc != urlparse(URLS[bank]).netloc:
        return None
    return u


def row(bank, name):
    return {
        "name": name, "card_type": bank, "source_url": URLS[bank],
        "group": None, "aliases": list(ALIASES.get(key(name), [])),
        "conditions": {}, "official_list_url": None,
    }


def parse_smbc(html):
    s = BeautifulSoup(html, "html.parser")
    sections = [
        h.parent for h in s.select("h4.cmp-accordion__header")
        if text(h) == "対象店舗一覧" and h.parent.select_one("p.shop-note")
    ]
    if len(sections) != 2:
        raise ValueError("SMBC: expected exactly two store sections")
    rows = {}
    has_channel = set()
    for section in sections:
        header = text(section)
        if "店頭でのご利用" in header:
            channel = "payment_method"
        elif "一部モバイルオーダー未対応店舗" in header:
            channel = "mobile_order"
        else:
            raise ValueError("SMBC: unrecognized store section")
        if channel in has_channel:
            raise ValueError("SMBC: duplicated store section")
        has_channel.add(channel)
        notes = {}
        for p in section.select("p"):
            if m := re.match(r"^([0-9]+)\s+(.+)$", text(p)):
                notes[int(m[1])] = m[2]
        for entry in text(section.select_one("p.shop-note")).split("●")[1:]:
            m = re.fullmatch(r"\s*(.*?)(?:[（(]※([0-9・、,]+)[）)])?\s*", entry)
            if not m or not m[1]:
                raise ValueError("SMBC: malformed listing")
            names = [m[1]]
            refs = [int(x) for x in re.findall(r"\d+", m[2] or "")]
            for ref in refs:
                if ref not in notes:
                    raise ValueError("SMBC: missing numbered note")
            group = None
            if m[1] == "その他すかいらーくグループ飲食店":
                group = "すかいらーくグループ"
                names = re.split("、", notes[refs[0]].split("も対象です。")[0])
            for name in names:
                item = rows.setdefault(key(name), row("SMBC", name))
                if group:
                    item["group"] = group
                common = notes.get(1, "")
                special = [notes[i] for i in refs if i != 1 and not group]
                if channel == "payment_method":
                    item["conditions"][channel] = "店頭ではスマートフォンのタッチ決済が対象。"
                    item["conditions"]["note"] = " ".join(unique([common, *special]))
                    for note in special:
                        if "も対象です。" in note:
                            item["aliases"].extend(note.split("も対象です。")[0].split("、"))
                else:
                    item["conditions"][channel] = " ".join(unique(special)) if special else "公式のモバイルオーダー対象店舗一覧に掲載。"
                    if not item["conditions"].get("payment_method"):
                        item["conditions"]["payment_method"] = "店頭の対象店舗一覧には掲載なし。"
                    if any("配達サービスも対象" in v for v in special):
                        item["conditions"]["delivery"] = next(v for v in special if "配達サービスも対象" in v)
        for a in section.select("a[href]"):
            m = re.match(r"^(.+)の対象店舗一覧はこちら$", text(a))
            if m and key(m[1]) in rows:
                rows[key(m[1])]["official_list_url"] = official_link("SMBC", a["href"])
    notices = [text(p) for p in s.select("p") if "「ミニストップ」は当サービスの対象となりません。" in text(p)]
    if notices and key("ミニストップ") in rows:
        r = rows[key("ミニストップ")]["conditions"]
        r["note"] = " ".join(unique([r.get("note"), notices[0]]))
    for item in rows.values():
        item["aliases"] = unique(item["aliases"])
    if len(rows) < 25 or sum(bool(row["official_list_url"]) for row in rows.values()) < 2:
        raise ValueError("SMBC: unexpected listing size or missing store links")
    return list(rows.values())


def parse_mufg(html):
    s = BeautifulSoup(html, "html.parser").select_one("#anc01")
    if s is None:
        raise ValueError("MUFG: missing #anc01")
    category = r"(?:コンビニ|自販機|カフェ・飲食店|ライフスタイル|スーパー)"

    def logo_names(alt):
        names = set()
        tail = alt.split("対象店舗によっては")[0]
        for m in re.finditer(r"\s*(.*?)\s+ロゴ(?:※[0-9]+)?", tail):
            name = re.sub(r"^" + category + r"\s+", "", m[1].strip())
            names.add(key(name))
        return names

    card_sections = [h.parent for h in s.select("h3") if text(h) == "対象カード"]
    explicit_all = len(card_sections) == 1 and bool(re.search(
        r"Mastercard／Visa／JCB／American Express\s*®?\s*いずれの国際ブランドも対象です。",
        text(card_sections[0])))
    store_section = s.select_one("#apuriLinkParticipatingStores")
    panels = store_section.select(".tabCntItem") if store_section else []
    panel_names = []
    for panel in panels:
        images = [i for i in panel.select("img") if " ロゴ" in i.get("alt", "")]
        # Desktop/mobile images are variants of a single store list, not brand tabs.
        if len(images) != 2 or {tuple(i.get("class", [])) for i in images} != {("pcOnly",), ("spOnly",)}:
            raise ValueError("MUFG: missing or ambiguous responsive store images")
        if images[0]["alt"] != images[1]["alt"]:
            raise ValueError("MUFG: inconsistent desktop/mobile store lists")
        panel_names.append(logo_names(images[0]["alt"]))
    if len(panel_names) == 1 and explicit_all:
        std = amex = panel_names[0]
        unified = True
    elif len(panel_names) == 2 and not explicit_all:
        # Historical layout: both lists must be positively identified by tab labels.
        # Do not assign international brands by list size alone.
        panels_by_id = {p.get("id"): names for p, names in zip(panels, panel_names)}
        by_brand = {}
        for a in store_section.select("a[href], [aria-controls]"):
            target = a.get("aria-controls") or a.get("href", "").removeprefix("#")
            if target not in panels_by_id:
                continue
            label = text(a)
            if all(x in label for x in ("Mastercard", "Visa", "JCB")) and "American Express" not in label:
                brand = "std"
            elif "American Express" in label or "アメリカン・エキスプレス" in label:
                brand = "amex"
            else:
                continue
            if brand in by_brand and by_brand[brand] != panels_by_id[target]:
                raise ValueError("MUFG: inconsistent legacy brand labels")
            by_brand[brand] = panels_by_id[target]
        if set(by_brand) != {"std", "amex"}:
            raise ValueError("MUFG: missing historical brand labels")
        std, amex = by_brand["std"], by_brand["amex"]
        if not amex < std:
            raise ValueError("MUFG: unexpected brand lists")
        unified = False
    else:
        raise ValueError("MUFG: missing or ambiguous brand tabs")
    if len(std) < 25 or len(amex) < 10:
        raise ValueError("MUFG: unexpected brand lists")
    rows = {}
    net_conditions = []
    common = next((text(h.parent) for h in s.select("h3") if text(h) == "対象のご利用方法"), "")
    if not common:
        raise ValueError("MUFG: missing general payment conditions")
    common = common.removeprefix("対象のご利用方法 ").strip()
    if unified:
        global_notes = [text(li) for li in BeautifulSoup(html, "html.parser").select("li")
                        if text(li).startswith("※Apple Pay（QUICPay）は、JCBまたはAmerican Express") or
                        text(li).startswith("※スマホでのタッチ決済は、本サービスの対象外です。") or
                        text(li).startswith("※グローバルポイント Walletでのスマホ決済は、本サービスの対象外です。")]
        if len(unique(global_notes)) != 3:
            raise ValueError("MUFG: missing global payment conditions")
        common = " ".join([common, *unique(global_notes)])
    for section in s.select(".acdContent"):
        heads = section.select(":scope > ul.listType05")
        if not heads:
            continue
        intro = [text(u) for u in heads[0].find_previous_siblings("ul", class_="listType02")]
        for ul in heads:
            heading = text(ul)
            if not heading.startswith("●"):
                raise ValueError("MUFG: malformed listing")
            title = heading.removeprefix("●").strip()
            notes, links = list(intro), []
            for sib in ul.find_next_siblings():
                if "listType05" in sib.get("class", []):
                    break
                if "listType01" in sib.get("class", []):
                    notes.extend(text(li) for li in sib.select("li"))
                    links.extend(official_link("MUFG", a["href"]) for a in sib.select("a[href]"))
            if title.startswith("松弁ネット"):
                net_conditions = notes
                continue
            if title.startswith("松屋・松のや・マイカリー食堂"):
                names = ["松屋", "松のや", "マイカリー食堂"]
            else:
                names = [title]
            for name in names:
                item = row("MUFG", name)
                k = key(name)
                logo = MUFG_LOGO_NAMES.get(k, k)
                store_logos = {logo}
                if unified and k == key("三和・フードワン"):
                    store_logos = {key("スーパー三和"), key("フードワン")}
                    item["aliases"].extend(["スーパー三和", "フードワン"])
                if not store_logos <= std:
                    raise ValueError(f"MUFG: {name} not in Mastercard/Visa/JCB tab")
                item["conditions"]["payment_method"] = "Mastercard／Visa／JCB／American Express対象。各店舗・利用方法の条件に従います。" if unified else "Mastercard／Visa／JCB対象。"
                brand = ("Amexも対象。" if unified else
                         "Amexの一覧にも掲載。" if store_logos <= amex else "Amexの対象店舗一覧には掲載なし。")
                item["conditions"]["note"] = " ".join(unique([brand, *notes]))
                item["official_list_url"] = next((x for x in links if x), None)
                for note in notes:
                    if re.search(r"(も対象|各店が対象)", note):
                        item["aliases"].extend(re.findall(r"「([^」]+)」", note))
                item["aliases"] = unique(a for a in item["aliases"] if a != "お持ち帰りネット注文")
                rows[k] = item
    for name in ("松屋", "松のや", "マイカリー食堂"):
        if not net_conditions or key(name) not in rows:
            raise ValueError("MUFG: missing Matsuya channel conditions")
        rows[key(name)]["conditions"]["mobile_order"] = " ".join(net_conditions)
    if unified:
        covered_logos = {MUFG_LOGO_NAMES.get(key(r["name"]), key(r["name"])) for r in rows.values()}
        covered_logos.update(key(a) for r in rows.values() for a in r["aliases"])
        if std - covered_logos:
            raise ValueError("MUFG: listed stores missing detail rows or aliases")
    if len(rows) < 25:
        raise ValueError("MUFG: unexpected listing size")
    return list(rows.values()), common


def generate(smbc, mufg, previous=None):
    smbc_rows = parse_smbc(smbc)
    mufg_rows, mufg_general = parse_mufg(mufg)
    previous = previous or {}
    for bank, rows in (("SMBC", smbc_rows), ("MUFG", mufg_rows)):
        old_count = sum(item.get("card_type") == bank for item in previous.get("stores", []))
        if old_count and len(rows) * 100 < old_count * 85:
            raise ValueError(f"{bank}: unexpected count drop {old_count} -> {len(rows)}")
    meta = {"mufg_general": mufg_general}
    for bank, label in (("SMBC", "三井住友カード"), ("MUFG", "三菱UFJカード")):
        k = bank.lower()
        url = os.environ.get(f"{bank}_REFERRAL_URL") or previous.get("meta", {}).get(f"{k}_url")
        if url and (urlparse(url).scheme != "https" or not urlparse(url).hostname):
            raise ValueError(f"{bank}: invalid referral URL")
        meta[f"{k}_url"] = url or URLS[bank]
        meta[f"{k}_catch"] = f"{label}の発行・特典を見る" if url and url != URLS[bank] else f"{label}の公式条件"
    return {"meta": meta, "stores": smbc_rows + mufg_rows}


def get_sources(smbc_path=None, mufg_path=None):
    with build_session() as session:
        sources = []
        for bank, path in (("SMBC", smbc_path), ("MUFG", mufg_path)):
            if path:
                sources.append(path.read_bytes())
                continue
            resp = session.get(URLS[bank], timeout=25, headers=headers_for(bank))
            resp.raise_for_status()
            sources.append(decode_response(resp))
            print(f"{bank}: official HTML fetched ({len(resp.content)} bytes)", flush=True)
        return sources


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--smbc", type=Path)
    p.add_argument("--mufg", type=Path)
    p.add_argument("--output", type=Path, default=Path(__file__).with_name("data.json"))
    p.add_argument("--check-sources", action="store_true")
    args = p.parse_args()
    previous = json.loads(args.output.read_text(encoding="utf-8")) if args.output.is_file() else {}
    data = generate(*get_sources(args.smbc, args.mufg), previous)
    if not args.check_sources:
        dest = args.output.with_suffix(".tmp")
        dest.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        dest.replace(args.output)
    counts = [sum(item["card_type"] == bank for item in data["stores"]) for bank in URLS]
    print(f"Validated SMBC {counts[0]} / MUFG {counts[1]}", flush=True)


if __name__ == "__main__":
    main()
