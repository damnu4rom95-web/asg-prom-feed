"""Фид Vesna Auto для Prom.ua → YML, как у других поставщиков.
Готовый фид: https://raw.githubusercontent.com/damnu4rom95-web/asg-prom-feed/feed-vesna/vesna.yml
(в общий all.yml его добавляет combine.yml).

Полного прайса у поставщика нет, а публичный API умеет только поиск по номеру (он в part_search.py), поэтому
каталог читаем с сайта логином клиента (vesna_site.py; решение Андрея 22.12.2026).
Секреты: VESNA_LOGIN, VESNA_PASSWORD, VESNA_CUSTOMER_ID.
Правила Андрея — те же, что у всех поставщиков:
  - только склад Одеса, только в наличии, только с рабочими фото (логотип бренда и фото с водяным знаком поставщика не берём);
  - запчасти только оригинальные, расходники/жидкости/химия/инструмент — любых брендов (vesna_rules.py);
  - цена = закупка в грн (сайт сам считает из евро) + наценка из data/vesna_markup.csv, не ниже +25%, вверх до …9;
  - заработок с продажи меньше 100 грн — не продаём; своя группа «Vesna Auto», артикулы VA-….
Переменные (необязательные): VESNA_MAX (потолок, по умолчанию 2000), PROM_LIMIT, PROM_OWN, VESNA_WAREHOUSES.
Место на Проме считаем без Техномира: он забирает всё, что осталось, и сам ужимается при своей сборке.

python scripts/build_vesna.py out/vesna.yml [prev_vesna.yml] [all.yml]
"""
import csv
import io
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from xml.sax.saxutils import escape

from PIL import Image, UnidentifiedImageError

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_at as base  # noqa: E402  общие функции: округление, длина названия, словарь
import profit  # noqa: E402
import texts  # noqa: E402
import vesna_rules as rules  # noqa: E402
import vesna_site as site  # noqa: E402

DATA = base.DATA
PREFIX = "VA-"
ROOT_CAT = "960000000"  # главная группа «Vesna Auto» на Проме
VESNA_MAX = int(os.environ.get("VESNA_MAX") or 2000)
WAREHOUSES = {w.strip() for w in (os.environ.get("VESNA_WAREHOUSES") or "Одеса").split(",") if w.strip()}
CUR_EUR = 1  # валюта прайса; цену в гривне сайт отдаёт рядом
MIN_ROWS = 5000  # обычно ~18 тыс. строк; меньше — сайт отдал не всё, фид не трогаем

# Двойных марок в справочнике Прома нет (отчёт импорта 22.12.2026): ставим одну, в названии остаются обе
BRAND = {"MERCEDES": "Mercedes-Benz", "GENERAL MOTORS": "GM", "CITROEN/PEUGEOT": "PSA", "HYUNDAI/KIA": "Hyundai",
         "VICTOR REINZ": "Victor Reinz", "LIQUI MOLY": "Liqui Moly", "TURTLE WAX": "Turtle Wax", "WURTH": "Wurth",
         "FEBI": "Febi", "FUCHS": "Fuchs", "SHELL": "Shell"}
OEM_NAME = {"HYUNDAI/KIA": "Hyundai/Kia", "CITROEN/PEUGEOT": "Peugeot/Citroen", "GENERAL MOTORS": "GM (Opel/Chevrolet)", "VAG": "VAG (VW/Audi/Skoda/Seat)"}

with open(os.path.join(DATA, "ua_ru_vesna.txt"), encoding="utf-8") as _f:
    for _l in _f:
        if "=" in _l and not _l.startswith("#"):
            _k, _v = _l.rstrip("\n").split("=", 1)
            texts._DICT[_k.strip().lower()] = _v.strip()


def clean_brand(b):
    b = re.sub(r"\s+", " ", b or "").strip()
    return BRAND.get(b.upper()) or base.clean_brand(b)


def clean_name(n):
    """Название сайта без служебных хвостов: «, шт», «>> - кратн. 10 шт», «12x1 lt (1 л)», лишние пробелы."""
    n = re.sub(r"\s+", " ", n or "").strip()
    n = re.sub(r"[\"'<>]*>>.*$|<<", " ", n)
    n = re.sub(r"\.?\s*\d+\s*[xх]\s*\d+\s*lt\b", " ", n, flags=re.I)
    n = re.sub(r",\s*шт\.?\s*$", "", n, flags=re.I)
    n = re.sub(r"^(олива|масло) двигуна\b", "Олива моторна", n, flags=re.I)  # так ищут на Проме
    n = n.replace("_", " ").replace("\u2011", "-")
    n = re.sub(r"\s+([,.;)])", r"\1", n)
    return re.sub(r"\s+", " ", n).strip(" ,;/")


def make_name(name, brand, article, oem):
    b = OEM_NAME.get(brand.upper(), clean_brand(brand)) if oem else clean_brand(brand)
    parts = [name]
    low = name.lower()
    if b and b.lower() not in low and clean_brand(brand).lower() not in low:
        parts.append(b)
    if article.replace(" ", "").lower() not in low.replace(" ", ""):
        parts.append(article)
    n = " ".join(parts)
    return n[:1].upper() + n[1:]


def photos(it):
    im = it.get("images") or {}
    out = []
    for u in im.get("large") or im.get("gallery") or []:
        u = str(u).split("?")[0]
        # /files_media/brand/ — логотип марки вместо фото; large_… — съёмка поставщика с его водяным знаком
        if "/files_media/photo/" in u and "/large_" not in u and u not in out:
            out.append(u)
    return out[:10]


def pic_ok(u):
    """Фото открывается, меньше 10 МБ и это не логотип-полоска (у части масел вместо фото логотип бренда)."""
    req = urllib.request.Request(u, headers={"User-Agent": site.UA})
    for _ in range(2):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read(int(base.PIC_MAX) + 1)
            if len(data) > base.PIC_MAX:
                return False
            w, h = Image.open(io.BytesIO(data)).size
            return min(w, h) >= 150 and w / h < 3
        except (urllib.error.HTTPError, UnidentifiedImageError):
            return False
        except Exception:  # noqa: BLE001 — сеть
            pass
    return True  # сеть моргнула — не выкидываем фото из-за нас


def qty(it):
    return sum(base.qnum(b.get("quantity")) for b in it.get("balance") or [] if b.get("name") in WAREHOUSES)


def cost_uah(it):
    v = ((it.get("price_all_curr") or {}).get("UAH") or {}).get("price_discount")
    return float(v or 0)


def load():
    """Все товары в наличии из нужных групп: [(метка группы, строка каталога)], без повторов."""
    customer = int(os.environ["VESNA_CUSTOMER_ID"])
    t = site.tree()
    todo = rules.nodes(t.get("result") if isinstance(t, dict) else t)
    if len(todo) < 10:
        sys.exit(f"Каталог сайта изменился: нашлось только {len(todo)} нужных групп, фид не трогаю")
    out, seen = [], set()
    with ThreadPoolExecutor(3) as ex:
        got = ex.map(lambda n: (n, site.items(n[0], CUR_EUR, customer, n[1], n[2])), todo)
        for (_, path, _, label), rows in got:
            print(f"{path}: {len(rows)}")
            for it in rows:
                key = it.get("product_id") or (it.get("brand"), it.get("article"))
                if key not in seen:
                    seen.add(key)
                    out.append((label, it))
    return out


def load_markup():
    out = []
    with open(os.path.join(DATA, "vesna_markup.csv"), encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line or line.lower().startswith("группа;"):
                continue
            g, b, m, lo = (line.split(";") + ["", "", ""])[:4]
            out.append((g.strip().lower(), b.strip().upper(), float(m), float(lo or 0)))
    return out


markup_for = base.markup_for


def others_count(path):
    """Товары общего фида, которые займут место раньше нас: все, кроме своих и Техномира."""
    try:
        return sum(1 for o in ET.parse(path).getroot().iter("offer")
                   if not o.get("id", "").startswith((PREFIX, "TM-")))
    except (OSError, ET.ParseError):
        return 0


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else "out/vesna.yml"
    prev = sys.argv[2] if len(sys.argv) > 2 else ""
    all_yml = sys.argv[3] if len(sys.argv) > 3 else ""
    site.login()
    rows = load()
    if len(rows) < MIN_ROWS:
        sys.exit(f"Сайт отдал подозрительно мало товаров ({len(rows)}), фид не трогаю")
    stats = {"в наличии на всех складах": len(rows), "не наши группы": 0, "нет в Одессе": 0, "уценка": 0,
             "продаётся упаковкой": 0, "без цены": 0, "без фото": 0}
    picked = []
    for label, it in rows:
        name = clean_name(it.get("name"))
        grp = rules.group_of(name, it.get("brand") or "", label)
        if not grp:
            stats["не наши группы"] += 1
        elif qty(it) <= 0:
            stats["нет в Одессе"] += 1
        elif it.get("is_defective"):
            stats["уценка"] += 1
        elif int(it.get("multiplicity") or 1) > 1 or "кратн" in (it.get("name") or "").lower():
            stats["продаётся упаковкой"] += 1
        elif cost_uah(it) <= 0:
            stats["без цены"] += 1
        elif not photos(it):
            stats["без фото"] += 1
        else:
            picked.append((grp, name, it))
    unknown = base._load_unknown()
    markup = load_markup()
    groups = {g: str(int(ROOT_CAT) + i) for i, g in enumerate(rules.GROUPS, 1)}
    offers = {}
    for grp, name, it in picked:
        raw_brand, article = (it.get("brand") or "").strip(), re.sub(r"\s+", " ", it.get("article") or "").strip()
        brand = clean_brand(raw_brand)
        oid = (PREFIX + re.sub(r"-{2,}", "-", re.sub(r"[^0-9A-Za-z.\-]", "", re.sub(r"[ /]", "-", article))))[:25].rstrip("-")
        if oid in offers:  # одинаковый артикул у разных брендов
            oid = (oid[:22] + "-" + re.sub(r"[^0-9A-Z]", "", raw_brand.upper())[:2])[:25]
            if oid in offers:
                continue
        name_ua = base.fit_name(texts.nobox(make_name(name, raw_brand, article, grp == "Оригинальные запчасти")))
        cost = cost_uah(it)
        offers[oid] = {"article": article, "brand": brand, "group": grp, "cat": groups[grp], "cost": cost, "qty": qty(it),
                       "pics": photos(it), "price": base.our_price(cost, markup_for(markup, grp, raw_brand, cost), 0),
                       "name_ua": name_ua, "name_ru": base.fit_name(texts.nobox(base.ru_name(name_ua))),
                       "known": brand.upper() not in unknown and raw_brand.upper() not in unknown}
    low, profit_rep = profit.drop_low(offers)
    # Фото проверяем только у прошедших правило 100 грн: так сборка быстрее
    urls = sorted({u for o in offers.values() for u in o["pics"]})
    with ThreadPoolExecutor(8) as ex:
        good = dict(zip(urls, ex.map(pic_ok, urls)))
    print(f"Фото проверено {len(urls)}, плохих {sum(1 for g in good.values() if not g)}")
    for oid, o in list(offers.items()):
        o["pics"] = [u for u in o["pics"] if good[u]]
        if not o["pics"]:
            stats["без фото"] += 1
            del offers[oid]

    kept = {}
    if prev and os.path.exists(prev):
        try:
            for off in ET.parse(prev).getroot().iter("offer"):
                oid = off.get("id", "")
                if oid.startswith(PREFIX) and oid not in offers:
                    kept[oid] = off
        except ET.ParseError:
            print("Прошлый фид не читается")
    others = others_count(all_yml)
    room = max(min(VESNA_MAX, base.PROM_LIMIT - base.PROM_OWN - others) - len(kept), 0)
    cut_n = max(len(offers) - room, 0)
    if cut_n:
        offers = dict(sorted(offers.items(), key=lambda x: -x[1]["price"])[:room])
    write_yml(out_path, offers, kept, groups)
    profit.mark_feed(out_path, low)

    by = {}
    for o in offers.values():
        by[o["group"]] = by.get(o["group"], 0) + 1
    rep = ["Итог: " + ", ".join(f"{k} {v}" for k, v in stats.items()),
           f"В фиде {len(offers)} (+ {len(kept)} пропавших «нет в наличии»), место {room}, отрезано {cut_n}",
           "По группам: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items(), key=lambda x: -x[1]))] + profit_rep
    print("\n".join(rep))
    with open(os.path.join(os.path.dirname(out_path) or ".", "vesna_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")
    if os.environ.get("VESNA_COST_CSV"):  # закупка: только локально или зашифрованно, репозиторий публичный
        with open(os.environ["VESNA_COST_CSV"], "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["id", "группа", "бренд", "артикул", "название", "закупка", "наша цена", "остаток"])
            for oid, o in offers.items():
                w.writerow([oid, o["group"], o["brand"], o["article"], o["name_ua"], o["cost"], o["price"], o["qty"]])


def write_yml(path, offers, kept, groups):
    now = datetime.now(timezone(timedelta(hours=2))).strftime("%Y-%m-%d %H:%M")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(f'<?xml version="1.0" encoding="UTF-8"?>\n<yml_catalog date="{now}">\n<shop>\n')
        f.write('<name>Rovex</name>\n<currencies><currency id="UAH" rate="1"/></currencies>\n<categories>\n')
        f.write(f'<category id="{ROOT_CAT}">Vesna Auto</category>\n')
        for name, cid in groups.items():
            f.write(f'<category id="{cid}" parentId="{ROOT_CAT}">{escape(name)}</category>\n')
        f.write("</categories>\n<offers>\n")
        for oid, o in offers.items():
            f.write(f'<offer id="{escape(oid)}" available="true">\n')
            f.write(f"<name>{escape(o['name_ru'])}</name>\n<name_ua>{escape(o['name_ua'])}</name_ua>\n")
            f.write(f"<price>{o['price']}</price>\n<currencyId>UAH</currencyId>\n<categoryId>{o['cat']}</categoryId>\n")
            for u in o["pics"]:
                f.write(f"<picture>{escape(u)}</picture>\n")
            f.write(f"<vendor>{escape(o['brand'])}</vendor>\n")
            f.write(f"<vendorCode>{escape(oid)}</vendorCode>\n<quantity_in_stock>{o['qty']}</quantity_in_stock>\n")
            if o["known"]:
                f.write(f'<param name="Код запчасти">{escape(o["article"])}</param>\n')
                f.write(f'<param name="Производитель">{escape(o["brand"])}</param>\n')
            for lang, tag in (("ru", ""), ("ua", "_ua")):
                cat = o["group"] if lang == "ru" else GROUP_UA[o["group"]]
                d = texts.description(lang, o["name_" + lang], o["brand"], o["article"], cat, "")
                f.write(f"<description{tag}><![CDATA[{d}]]></description{tag}>\n")
            for lang, tag in (("ru", ""), ("ua", "_ua")):
                cat = o["group"] if lang == "ru" else GROUP_UA[o["group"]]
                k = texts.keywords(lang, o["name_" + lang], o["brand"], o["article"], cat, "")
                f.write(f"<keywords{tag}>{escape(k)}</keywords{tag}>\n")
            f.write("</offer>\n")
        for el in kept.values():
            el.set("available", "false")
            q = el.find("quantity_in_stock")
            if q is not None:
                q.text = "0"
            f.write(ET.tostring(el, encoding="unicode").strip() + "\n")
        f.write("</offers>\n</shop>\n</yml_catalog>\n")


GROUP_UA = {"Оригинальные запчасти": "Оригінальні запчастини", "Масла": "Оливи", "Жидкости": "Рідини",
            "Автохимия и уход": "Автохімія та догляд", "Аксессуары": "Аксесуари", "Аккумуляторы": "Акумулятори",
            "Автолампы": "Автолампи", "Щётки стеклоочистителя": "Щітки склоочисника", "Инструмент": "Інструмент"}

if __name__ == "__main__":
    main()
