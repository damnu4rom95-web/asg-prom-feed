"""Фид BM Parts для Prom.ua: API BM Parts → YML, как у ASG и Romax.
Готовый фид: https://raw.githubusercontent.com/damnu4rom95-web/asg-prom-feed/feed-bm/bm.yml
(в общий all.yml его добавляет combine.yml).

Секрет: BMPARTS_TOKEN (кабинет login.bm.parts → API-ключі, живёт 1 год).
Правила Андрея (12.12.2026):
  - только склад Одеса, только в наличии, только с рабочими фото (200, < 10 МБ);
  - запчасти только оригинальные, расходники/жидкости/химия/инструмент — любых брендов (bm_rules.py);
  - цена = закупка + наценка по группе/бренду из data/bm_markup.csv (не ниже +25%), округление вверх до …9;
  - своя группа «BM Parts» на Проме, артикулы BM-…, общий лимит Прома 10 000.
Переменные (необязательные): BM_MAX (потолок товаров BM, по умолчанию 2500), PROM_LIMIT, PROM_OWN.

python scripts/build_bm.py out/bm.yml [prev_bm.yml] [другие фиды…]
"""
import csv
import io
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from xml.sax.saxutils import escape
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bm_api as bm  # noqa: E402
import bm_rules  # noqa: E402
import texts  # noqa: E402
import profit  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data")
ODESA = "931B005056BAA48611F16332D6930614"
UAH = "A358000C2947F7AE11E23F5617780B16"
PREFIX = "BM-"
ROOT_CAT = "920000000"  # главная группа «BM Parts» на Проме
BM_MAX = int(os.environ.get("BM_MAX") or 2500)  # оставляем место под следующих поставщиков (Юник Трейд)
PROM_LIMIT = int(os.environ.get("PROM_LIMIT") or 10000)
PROM_OWN = int(os.environ.get("PROM_OWN") or 600)  # 449 своих + запас
MIN_MARKUP = 25.0  # комиссия Прома 10–15%: ниже не опускаемся
DEFAULT_MARKUP = 30.0
NAME_MAX = 130
PIC_MAX = 9.5 * 1024 * 1024
OUT = sys.argv[1] if len(sys.argv) > 1 else "out/bm.yml"
PREV = sys.argv[2] if len(sys.argv) > 2 else ""
OTHERS = sys.argv[3:]  # фиды других поставщиков: сколько места они занимают на Проме

# Как бренды BM Parts пишутся в справочнике Прома (дополняется по отчёту импорта)
BRAND_ALIAS = {"MERCEDES": "Mercedes-Benz", "LAND ROVER": "Land Rover", "LUK": "LuK"}

# Свой словарь укр → рус для названий BM Parts поверх общего
_BM_DICT = {}
with open(os.path.join(DATA, "ua_ru_bm.txt"), encoding="utf-8") as _f:
    for _l in _f:
        if "=" in _l and not _l.startswith("#"):
            _k, _v = _l.rstrip("\n").split("=", 1)
            _BM_DICT[_k.strip().lower()] = _v.strip()
texts._DICT.update(_BM_DICT)

_LAT2CYR = str.maketrans("aceopxyiABCEHKMOPTXy", "асеорхуіАВСЕНКМОРТХу")


def fix_mixed(s):
    """«Haбіp інcтpумeнтів» (латиница внутри русских слов) → кириллица целиком."""
    def rep(m):
        w = m.group(0)
        if re.search(r"[А-Яа-яІіЇїЄєҐґ]", w) and re.search(r"[A-Za-z]", w):
            return w.translate(_LAT2CYR)
        return w
    return re.sub(r"[A-Za-zА-Яа-яІіЇїЄєҐґ'’]+", rep, s or "")


def qty(it):
    for s in it.get("in_stocks") or []:
        if s.get("uuid") == ODESA:
            v = str(s.get("quantity", "0")).strip()
            m = re.search(r"\d+", v)
            return int(m.group(0)) if m else 0
    return 0


def node_paths(items):
    fn = os.path.join(DATA, "bm_nodes.json")
    with open(fn, encoding="utf-8") as f:
        paths = json.load(f)
    missing = {}
    for it in items:
        n = it.get("node")
        if n and n not in paths:
            missing.setdefault(n, it["uuid"])
    for n, u in missing.items():
        try:
            paths[n] = (bm.get(f"/product/{u}", timeout=60).get("product") or {}).get("nodes") or ""
        except Exception as e:  # noqa: BLE001
            print("Категория не получена:", e)
            paths[n] = ""
    if missing:
        print(f"Новых категорий BM Parts: {len(missing)}")
    return paths


def load_markup():
    """data/bm_markup.csv: «группа;бренд;наценка[;от закупки]». Пустое поле = любое; бренд+группа главнее, потом бренд, потом группа;
    среди равных — правило с самым большим порогом «от закупки», не больше закупки товара."""
    rules = []
    try:
        with open(os.path.join(DATA, "bm_markup.csv"), encoding="utf-8-sig") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if not line or line.lower().startswith("группа;"):
                    continue
                g, b, m, lo = (line.split(";") + ["", "", "", ""])[:4]
                try:
                    rules.append((g.strip().lower(), b.strip().upper(), float(m.replace(",", ".")),
                                  float(lo.replace(",", ".").strip() or 0)))
                except ValueError:
                    pass
    except FileNotFoundError:
        pass
    return rules


def markup_for(rules, group, brand, cost=0):
    best, score = DEFAULT_MARKUP, (-1, -1)
    for g, b, m, lo in rules:
        if (g and g != group.lower()) or (b and b != brand.upper()) or cost < lo:
            continue
        sc = ((2 if b else 0) + (1 if g else 0), lo)
        if sc > score:
            best, score = m, sc
    return max(best, MIN_MARKUP)


def retail(cost, markup):
    p = math.ceil(cost * (1 + markup / 100))
    if p % 10 != 9:
        p = p - p % 10 + 9
    return p


def pic_ok(u):
    for _ in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, method="HEAD"), timeout=30) as r:
                size = int(r.headers.get("Content-Length") or 0)
                return r.status == 200 and r.headers.get("Content-Type", "").startswith("image") and size < PIC_MAX
        except urllib.error.HTTPError:
            return False
        except Exception:  # noqa: BLE001
            pass
    return True  # сеть моргнула — не выкидываем фото из-за нас


def photos(brands):
    raw = bm.post("/lists/photos_link", {"brands": sorted(brands)}, raw=True, timeout=900)
    out = {}
    for r in csv.reader(io.StringIO(raw.decode("utf-8-sig", "replace"))):
        if len(r) >= 4 and r[3].strip() and len(r[0].strip()) == 32:
            u = bm.photo_url(r[3])
            lst = out.setdefault(r[0].strip(), [])
            if u not in lst and len(lst) < 10:
                lst.append(u)
    return out


ID_MAX = 25  # Пром: vendorCode не длиннее 25 символов


def make_id(article, brand, seen):
    """BM-<артикул>, не длиннее 25 символов; повтор артикула у другого бренда → суффикс бренда."""
    art = re.sub(r"[^0-9A-Za-z.\-]", "", article)
    oid = (PREFIX + art)[:ID_MAX]
    if oid in seen:
        suf = "-" + re.sub(r"[^0-9A-Za-z]", "", brand)[:4].upper()
        oid = (PREFIX + art)[:ID_MAX - len(suf)] + suf
    n = 2
    while oid in seen:
        suf = f"-{n}"
        oid = (PREFIX + art)[:ID_MAX - len(suf)] + suf
        n += 1
    seen[oid] = 1
    return oid


# Рекламные материалы BM Parts (баннеры и т.п.) — не товары
_NOT_GOODS = re.compile(r"^\s*(банер|баннер|banner)", re.I)


def fit_name(n):
    n = re.sub(r"\s+", " ", n).strip()
    if len(n) <= NAME_MAX:
        return n
    c = n[:NAME_MAX + 1]
    c = c[: c.rfind(" ")] if " " in c else c
    return c[:NAME_MAX].rstrip(" ,.;:-–/(")


def clean_brand(b):
    b = re.sub(r"\s+", " ", b or "").strip()
    return BRAND_ALIAS.get(b.upper(), b)


def _load_unknown():
    out = set()
    for fn in ("prom_unknown_brands.txt", "prom_unknown_brands_bm.txt"):
        try:
            with open(os.path.join(DATA, fn), encoding="utf-8") as f:
                out |= {l.strip().upper() for l in f if l.strip() and not l.startswith("#")}
        except FileNotFoundError:
            pass
    return out


def count_offers(path):
    try:
        return sum(1 for _ in ET.parse(path).getroot().iter("offer"))
    except (OSError, ET.ParseError):
        return 0


def main():
    items = bm.post("/prices/list", {"format": "json", "currency": UAH, "warehouses": [ODESA],
                                     "show_node_uuid": True, "full_product_name": True}, timeout=900)
    if not isinstance(items, list) or len(items) < 1000:
        sys.exit(f"BM Parts отдал подозрительно мало товаров ({len(items) if isinstance(items, list) else items!r:.200}), фид не трогаю")
    paths = node_paths(items)
    rules = load_markup()
    stats = {"в прайсе": len(items), "нет в Одессе": 0, "аналоги/не наше": 0, "без цены": 0, "без фото": 0}
    picked = []
    for it in items:
        q = qty(it)
        if q <= 0:
            stats["нет в Одессе"] += 1
            continue
        path = paths.get(it.get("node"), "")
        grp = bm_rules.group_of(path, it.get("brand"))
        if grp and (_NOT_GOODS.search(it.get("name") or "") or _NOT_GOODS.search(it.get("article") or "")):
            grp = None  # баннеры BM Parts: не товар
        if not grp:
            stats["аналоги/не наше"] += 1
            continue
        cost = float(it.get("price") or 0)
        if cost <= 0:
            stats["без цены"] += 1
            continue
        picked.append((it, q, path, grp, cost))
    pics = photos({it.get("brand") for it, *_ in picked if it.get("brand")})
    urls = sorted({u for it, *_ in picked for u in pics.get(it["uuid"], [])})
    with ThreadPoolExecutor(24) as ex:
        good = dict(zip(urls, ex.map(pic_ok, urls)))
    print(f"Фото проверено {len(urls)}, плохих {sum(1 for g in good.values() if not g)}")

    unknown = _load_unknown()
    offers, seen_art = {}, {}
    # id групп постоянные: товары «нет в наличии» из прошлого фида ссылаются на них
    groups = {g: str(int(ROOT_CAT) + i) for i, g in enumerate(bm_rules.GROUPS, 1)}
    for it, q, path, grp, cost in picked:
        ph = [u for u in pics.get(it["uuid"], []) if good.get(u)]
        if not ph:
            stats["без фото"] += 1
            continue
        brand = clean_brand(it.get("brand"))
        article = (it.get("article") or "").strip()
        oid = make_id(article, brand, seen_art)
        name_ua = fit_name(texts.nobox(fix_mixed(it.get("name") or "")))
        name_ru = fit_name(texts.nobox(texts.to_ru(name_ua)))
        cat = groups[grp]
        offers[oid] = {"article": article, "brand": brand, "cat": cat, "group": grp, "cost": cost,
                       "price": retail(cost, markup_for(rules, grp, brand, cost)), "qty": q, "pics": ph,
                       "name_ua": name_ua, "name_ru": name_ru, "path": path, "known": brand.upper() not in unknown}

    low, profit_rep = profit.drop_low(offers)  # Андрей 14.12: заработок с продажи < 100 грн — не продаём
    # Пропавшие с прошлого раза (продали, нет фото…) уже есть на Проме: «нет в наличии», а не удаление
    kept = {}
    if PREV and os.path.exists(PREV):
        try:
            for off in ET.parse(PREV).getroot().iter("offer"):
                oid = off.get("id", "")
                # id длиннее 25 Пром не принял (баннеры 12.12): на Проме их нет, не тащим дальше
                if oid.startswith(PREFIX) and oid not in offers and len(oid) <= ID_MAX:
                    kept[oid] = off
        except ET.ParseError:
            print("Прошлый фид не читается")
    others = sum(count_offers(p) for p in OTHERS)
    room = max(min(BM_MAX, PROM_LIMIT - PROM_OWN - others) - len(kept), 0)
    cut_n = 0
    if len(offers) > room:
        cut_n = len(offers) - room
        offers = dict(sorted(offers.items(), key=lambda x: -x[1]["price"])[:room])
    write_yml(offers, kept, groups)
    profit.mark_feed(OUT, low)
    by = {}
    for o in offers.values():
        by[o["group"]] = by.get(o["group"], 0) + 1
    rep = ["Итог: " + ", ".join(f"{k} {v}" for k, v in stats.items()),
           f"В фиде {len(offers)} (+ {len(kept)} пропавших «нет в наличии»), другие поставщики {others}, место {room}, отрезано {cut_n}",
           "По группам: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items(), key=lambda x: -x[1]))] + profit_rep
    print("\n".join(rep))
    with open(os.path.join(os.path.dirname(OUT) or ".", "bm_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")


def write_yml(offers, kept, groups):
    now = datetime.now(timezone(timedelta(hours=2))).strftime("%Y-%m-%d %H:%M")
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(f'<?xml version="1.0" encoding="UTF-8"?>\n<yml_catalog date="{now}">\n<shop>\n')
        f.write('<name>Rovex</name>\n<currencies><currency id="UAH" rate="1"/></currencies>\n<categories>\n')
        f.write(f'<category id="{ROOT_CAT}">BM Parts</category>\n')
        for name, cid in groups.items():
            f.write(f'<category id="{cid}" parentId="{ROOT_CAT}">{escape(name)}</category>\n')
        f.write("</categories>\n<offers>\n")
        for oid, o in offers.items():
            f.write(f'<offer id="{escape(oid)}" available="true">\n')
            f.write(f"<name>{escape(o['name_ru'])}</name>\n<name_ua>{escape(o['name_ua'])}</name_ua>\n")
            f.write(f"<price>{o['price']}</price>\n<currencyId>UAH</currencyId>\n<categoryId>{o['cat']}</categoryId>\n")
            for u in o["pics"]:
                f.write(f"<picture>{escape(u)}</picture>\n")
            if o["brand"]:
                f.write(f"<vendor>{escape(o['brand'])}</vendor>\n")
            f.write(f"<vendorCode>{escape(oid)}</vendorCode>\n<quantity_in_stock>{o['qty']}</quantity_in_stock>\n")
            if o["brand"] and o["known"]:
                f.write(f'<param name="Код запчасти">{escape(o["article"])}</param>\n')
                f.write(f'<param name="Производитель">{escape(o["brand"])}</param>\n')
            cat_ua = o["path"].split("/")[-1] if o["path"] else o["group"]
            d_ru = texts.description("ru", o["name_ru"], o["brand"], o["article"], texts.to_ru(cat_ua), "")
            d_ua = texts.description("ua", o["name_ua"], o["brand"], o["article"], cat_ua, "")
            f.write(f"<description><![CDATA[{d_ru}]]></description>\n<description_ua><![CDATA[{d_ua}]]></description_ua>\n")
            kw_ru = texts.keywords("ru", o["name_ru"], o["brand"], o["article"], texts.to_ru(cat_ua), "")
            kw_ua = texts.keywords("ua", o["name_ua"], o["brand"], o["article"], cat_ua, "")
            f.write(f"<keywords>{escape(kw_ru)}</keywords>\n<keywords_ua>{escape(kw_ua)}</keywords_ua>\n")
            f.write("</offer>\n")
        for oid, el in kept.items():
            el.set("available", "false")
            q = el.find("quantity_in_stock")
            if q is not None:
                q.text = "0"
            f.write(ET.tostring(el, encoding="unicode").strip() + "\n")
        f.write("</offers>\n</shop>\n</yml_catalog>\n")


if __name__ == "__main__":
    main()
