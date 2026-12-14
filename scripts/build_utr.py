"""Фид Юник Трейд для Prom.ua: API UTR → YML, как у ASG, Romax, BM Parts и Автотехникс.
Готовый фид: https://raw.githubusercontent.com/damnu4rom95-web/asg-prom-feed/feed-utr/utr.yml
(в общий all.yml его добавляет combine.yml).

Секреты: UTR_LOGIN, UTR_PASSWORD (вход в кабинет ord24.utr.ua). Формирование прайса по API включил менеджер UTR.
Правила Андрея (12–14.12.2026):
  - наличие только «Одеська обл.» (выбрал Андрей 14.12), только с рабочими фото (200, < 10 МБ);
  - запчасти только оригинальные, масла/жидкости/химия/аксессуары/инструмент — любых брендов (utr_rules.py);
  - цена = закупка + наценка по группе/бренду из data/utr_markup.csv (не ниже +25%), округление вверх до …9;
  - заработок с продажи после комиссии Прома меньше 100 грн → товар не берём, цену не поднимаем (profit.py, Андрей 14.12);
  - своя группа «Юник Трейд» на Проме, артикулы UTR-…, общий лимит Прома 10 000.
Категории товаров (поиск API, ~35 с на 1000) кэшируются в utr_categories.csv в ветке feed-utr (без цен).
Переменные (необязательные): UTR_MAX (потолок товаров UTR, по умолчанию 2000), PROM_LIMIT, PROM_OWN.

python scripts/build_utr.py out/utr.yml [prev_utr.yml] [prev_categories.csv] [другие фиды…]
"""
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from xml.sax.saxutils import escape
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import profit  # noqa: E402
import texts  # noqa: E402
import utr_api as u  # noqa: E402
import utr_rules  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data")
STOCK_COL = "Одеська обл."
PREFIX = "UTR-"
ROOT_CAT = "940000000"  # главная группа «Юник Трейд» на Проме
UTR_MAX = int(os.environ.get("UTR_MAX") or 2000)
PROM_LIMIT = int(os.environ.get("PROM_LIMIT") or 10000)
PROM_OWN = int(os.environ.get("PROM_OWN") or 600)  # 449 своих + запас
MIN_MARKUP = 25.0  # комиссия Прома 10–15%: ниже не опускаемся
DEFAULT_MARKUP = 30.0
NAME_MAX = 130
ID_MAX = 25  # Пром: vendorCode не длиннее 25 символов
PIC_MAX = 9.5 * 1024 * 1024
PICS_PER_ITEM = 5
OUT = sys.argv[1] if len(sys.argv) > 1 else "out/utr.yml"
PREV = sys.argv[2] if len(sys.argv) > 2 else ""
PREV_CATS = sys.argv[3] if len(sys.argv) > 3 else ""
OTHERS = sys.argv[4:]  # фиды других поставщиков: сколько места они занимают на Проме

# Свой словарь укр → рус для названий UTR поверх общего
with open(os.path.join(DATA, "ua_ru_utr.txt"), encoding="utf-8") as _f:
    for _l in _f:
        if "=" in _l and not _l.startswith("#"):
            _k, _v = _l.rstrip("\n").split("=", 1)
            texts._DICT[_k.strip().lower()] = _v.strip()

# Как бренды UTR пишутся в справочнике Прома (дополняется по отчёту импорта)
BRAND_ALIAS = {"MERCEDES": "Mercedes-Benz", "LAND ROVER": "Land Rover", "LUK": "LuK", "QT-OIL": "QT-Oil",
               "TURTLE WAX": "Turtle Wax", "MAHLE ORIGINAL": "Mahle"}


def qty(s):
    m = re.search(r"\d+", s or "")
    return int(m.group(0)) if m else 0


def num(s):
    try:
        return float(str(s).replace(",", ".").replace(" ", "").replace("\xa0", ""))
    except ValueError:
        return 0.0


def load_cats():
    cats = {}
    if PREV_CATS and os.path.exists(PREV_CATS):
        with open(PREV_CATS, encoding="utf-8") as f:
            for line in f:
                p = line.rstrip("\n").split(";")
                if len(p) >= 3:
                    cats[(p[0], p[1])] = p[2]
    return cats


def fill_cats(cats, keys):
    """Категории для новых товаров: пакетный поиск API, до 1000 за запрос."""
    todo = sorted({k for k in keys if k not in cats})
    for i in range(0, len(todo), 1000):
        chunk = todo[i:i + 1000]
        res = u.search_batch([{"oem": a, "brand": b} for a, b in chunk])
        for (a, b), x in zip(chunk, res if isinstance(res, list) else []):
            ds = x.get("details") if isinstance(x, dict) else None
            ds = [d for d in (ds or []) if isinstance(d, dict)]
            d = next((d for d in ds if str(d.get("article", "")).upper() == a.upper()), None) or (ds[0] if ds else None)
            cats[(a, b)] = ((d or {}).get("category") or {}).get("name", "") if d else ""
        print(f"Категории: {min(i + 1000, len(todo))}/{len(todo)} новых", flush=True)
    return len(todo)


def load_markup():
    """data/utr_markup.csv: «группа;бренд;наценка». Пустое поле = любое; бренд+группа главнее, потом бренд, потом группа."""
    rules = []
    try:
        with open(os.path.join(DATA, "utr_markup.csv"), encoding="utf-8-sig") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if not line or line.lower().startswith("группа;"):
                    continue
                g, b, m = (line.split(";") + ["", "", ""])[:3]
                try:
                    rules.append((g.strip().lower(), b.strip().upper(), float(m.replace(",", "."))))
                except ValueError:
                    pass
    except FileNotFoundError:
        pass
    return rules


def markup_for(rules, group, brand):
    best, score = DEFAULT_MARKUP, -1
    for g, b, m in rules:
        if (g and g != group.lower()) or (b and b != brand.upper()):
            continue
        sc = (2 if b else 0) + (1 if g else 0)
        if sc > score:
            best, score = m, sc
    return max(best, MIN_MARKUP)


def retail(cost, markup):
    """Закупка + наценка, вверх до …9."""
    p = math.ceil(cost * (1 + markup / 100))
    if p % 10 != 9:
        p = p - p % 10 + 9
    return p


def pic_ok(url):
    """Фото живое: 200, картинка, < 10 МБ. Пробуем HEAD, если CDN его не любит — GET первого байта."""
    for method, hdr in (("HEAD", {}), ("HEAD", {}), ("GET", {"Range": "bytes=0-0"}), ("GET", {"Range": "bytes=0-0"})):
        try:
            req = urllib.request.Request(url, method=method, headers={"User-Agent": u.UA, **hdr})
            with urllib.request.urlopen(req, timeout=30) as r:
                if r.status not in (200, 206) or not r.headers.get("Content-Type", "").startswith("image"):
                    return False
                size = r.headers.get("Content-Range", "").split("/")[-1] if r.status == 206 else r.headers.get("Content-Length")
                return int(size or 0) < PIC_MAX
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return False
        except Exception:  # noqa: BLE001
            time.sleep(2)  # CDN UTR иногда рвёт соединение под нагрузкой: повторяем, а не выкидываем товар
    return False


def item_pics(brand, article):
    """Фото товара на cdn.utr.ua: pic01, pic02, … пока есть."""
    out = []
    for n in range(1, PICS_PER_ITEM + 1):
        url = u.photo_url(brand, article, n)
        if not pic_ok(url):
            break
        out.append(url)
    return out


def make_id(article, brand, seen):
    """UTR-<артикул>, не длиннее 25 символов; повтор артикула у другого бренда → суффикс бренда."""
    # без «--» (ломает XML-комментарий в фиде) и без дефиса/точки по краям
    art = re.sub(r"-{2,}", "-", re.sub(r"[^0-9A-Za-z.\-]", "", article)).strip(".-")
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


def with_brand(name, brand, article=""):
    """Бренд в названии всегда: если UTR его не написал — добавляем в конец.
    Короткое название («Акумулятор EXIDE») дополняем артикулом, чтобы было понятно, что за товар."""
    if brand and brand.lower() not in name.lower():
        name = f"{name} {brand}"
    if article and len(name.split()) <= 3 and article.lower() not in name.lower():
        name = f"{name} {article}"
    return name


def _load_unknown():
    out = set()
    for fn in ("prom_unknown_brands.txt", "prom_unknown_brands_utr.txt"):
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
    u.login()
    params = u.export_params()
    oem = {b.get("title", "").upper() for b in params.get("visibleBrands", []) if b.get("isOriginal")}
    head, rows = u.pricelist(in_stock=True)
    if len(rows) < 1000:
        sys.exit(f"UTR отдал подозрительно мало товаров ({len(rows)}), фид не трогаю")
    i_art, i_name, i_brand = head.index("Артикул"), head.index("Найменування"), head.index("Бренд")
    i_price, i_stock = head.index("Ціна"), head.index(STOCK_COL)
    i_cur = head.index("Валюта") if "Валюта" in head else None

    stats = {"в прайсе": len(rows), "нет в Одессе": 0, "аналоги/не наше": 0, "без цены": 0, "без фото": 0}
    od = []
    for r in rows:
        if len(r) <= i_stock or qty(r[i_stock]) <= 0:
            stats["нет в Одессе"] += 1
            continue
        od.append(r)
    cats = load_cats()
    new = fill_cats(cats, [(r[i_art].strip(), r[i_brand].strip()) for r in od])
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(os.path.join(os.path.dirname(OUT) or ".", "utr_categories.csv"), "w", encoding="utf-8") as f:
        for (a, b), c in sorted(cats.items()):
            f.write(f"{a};{b};{c}\n")

    rules = load_markup()
    picked = []
    for r in od:
        a, b = r[i_art].strip(), r[i_brand].strip()
        cat = cats.get((a, b), "")
        grp = utr_rules.group_of(cat, b, oem)
        if not grp:
            stats["аналоги/не наше"] += 1
            continue
        cost = num(r[i_price])
        if cost <= 0 or (i_cur is not None and r[i_cur].strip().upper() not in ("UAH", "ГРН", "")):
            stats["без цены"] += 1
            continue
        price = retail(cost, markup_for(rules, grp, b))
        picked.append((a, b, r[i_name].strip(), cat, grp, cost, qty(r[i_stock]), price))
    unknown = _load_unknown()
    groups = {g: str(int(ROOT_CAT) + i) for i, g in enumerate(utr_rules.GROUPS, 1)}
    offers, seen = {}, {}
    for a, b, name, cat, grp, cost, q, price in picked:
        brand = clean_brand(b)
        oid = make_id(a, brand, seen)
        name_ua = fit_name(with_brand(texts.nobox(name), brand, a))
        name_ru = fit_name(with_brand(texts.nobox(texts.to_ru(name)), brand, a))
        offers[oid] = {"article": a, "brand": brand, "cat": groups[grp], "group": grp, "cat_ua": cat or grp,
                       "price": price, "cost": cost, "qty": q, "pics": [], "utr_brand": b,
                       "name_ua": name_ua, "name_ru": name_ru, "known": brand.upper() not in unknown}

    # Правило Андрея 14.12: заработок с продажи после комиссии Прома < 100 грн — не продаём
    low, profit_rep = profit.drop_low(offers)
    with ThreadPoolExecutor(8) as ex:
        pics = dict(zip(offers, ex.map(lambda o: item_pics(o["utr_brand"], o["article"]), offers.values())))
    for oid in list(offers):
        if pics[oid]:
            offers[oid]["pics"] = pics[oid]
        else:
            stats["без фото"] += 1
            del offers[oid]

    # Пропавшие с прошлого раза (продали, нет фото…) уже есть на Проме: «нет в наличии», а не удаление
    kept = {}
    if PREV and os.path.exists(PREV):
        try:
            for off in ET.parse(PREV).getroot().iter("offer"):
                oid = off.get("id", "")
                if oid.startswith(PREFIX) and oid not in offers and len(oid) <= ID_MAX:
                    kept[oid] = off
        except ET.ParseError:
            print("Прошлый фид не читается")
    others = sum(count_offers(p) for p in OTHERS)
    room = max(min(UTR_MAX, PROM_LIMIT - PROM_OWN - others) - len(kept), 0)
    cut_n = 0
    if len(offers) > room:
        cut_n = len(offers) - room
        offers = dict(sorted(offers.items(), key=lambda x: -x[1]["price"])[:room])
    write_yml(offers, kept, groups)
    profit.mark_feed(OUT, low)
    by = {}
    for o in offers.values():
        by[o["group"]] = by.get(o["group"], 0) + 1
    rep = ["Итог: " + ", ".join(f"{k} {v}" for k, v in stats.items()) + f", новых категорий {new}",
           f"В фиде {len(offers)} (+ {len(kept)} пропавших «нет в наличии»), другие поставщики {others}, место {room}, отрезано {cut_n}",
           *profit_rep,
           "По группам: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items(), key=lambda x: -x[1]))]
    print("\n".join(rep))
    with open(os.path.join(os.path.dirname(OUT) or ".", "utr_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")


def write_yml(offers, kept, groups):
    now = datetime.now(timezone(timedelta(hours=2))).strftime("%Y-%m-%d %H:%M")
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(f'<?xml version="1.0" encoding="UTF-8"?>\n<yml_catalog date="{now}">\n<shop>\n')
        f.write('<name>Rovex</name>\n<currencies><currency id="UAH" rate="1"/></currencies>\n<categories>\n')
        f.write(f'<category id="{ROOT_CAT}">Юник Трейд</category>\n')
        for name, cid in groups.items():
            f.write(f'<category id="{cid}" parentId="{ROOT_CAT}">{escape(name)}</category>\n')
        f.write("</categories>\n<offers>\n")
        for oid, o in offers.items():
            f.write(f'<offer id="{escape(oid)}" available="true">\n')
            f.write(f"<name>{escape(o['name_ru'])}</name>\n<name_ua>{escape(o['name_ua'])}</name_ua>\n")
            f.write(f"<price>{o['price']}</price>\n<currencyId>UAH</currencyId>\n<categoryId>{o['cat']}</categoryId>\n")
            for p in o["pics"]:
                f.write(f"<picture>{escape(p)}</picture>\n")
            if o["brand"]:
                f.write(f"<vendor>{escape(o['brand'])}</vendor>\n")
            f.write(f"<vendorCode>{escape(oid)}</vendorCode>\n<quantity_in_stock>{o['qty']}</quantity_in_stock>\n")
            if o["brand"] and o["known"]:
                f.write(f'<param name="Код запчасти">{escape(o["article"])}</param>\n')
                f.write(f'<param name="Производитель">{escape(o["brand"])}</param>\n')
            cat_ua = o["cat_ua"]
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
