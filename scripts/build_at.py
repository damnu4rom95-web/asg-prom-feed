"""Фид Автотехникс (ЕСО-Автотехнікс) для Prom.ua → YML, как у ASG, Romax и BM Parts.
Готовый фид: https://raw.githubusercontent.com/damnu4rom95-web/asg-prom-feed/feed-at/at.yml
(в общий all.yml его добавляет combine.yml).

Официального API нет: входим в сервис сайта autotechnics.ua/b2b логином клиента (at_api.py).
Секреты: AT_LOGIN, AT_PASSWORD.
Правила Андрея (12–13.12.2026):
  - только склад Одеса, только в наличии, только с рабочими фото (200, < 10 МБ);
  - запчасти только оригинальные, расходники/жидкости/химия/инструмент — любых брендов (at_rules.py);
  - цена = закупка + наценка по группе/бренду из data/at_markup.csv (не ниже +25%), но не дороже
    РРЦ самого Автотехникса (если РРЦ даёт хотя бы +25%), округление вверх до …9;
  - своя группа «Автотехнікс» на Проме, артикулы AT-…, общий лимит Прома 10 000.
Переменные (необязательные): AT_MAX (потолок товаров, по умолчанию 3000), PROM_LIMIT, PROM_OWN.

python scripts/build_at.py out/at.yml [prev_at.yml] [другие фиды…]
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
import at_api as at  # noqa: E402
import at_rules  # noqa: E402
import texts  # noqa: E402
import profit  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data")
PREFIX = "AT-"
ROOT_CAT = "930000000"  # главная группа «Автотехнікс» на Проме
AT_MAX = int(os.environ.get("AT_MAX") or 3000)
PROM_LIMIT = int(os.environ.get("PROM_LIMIT") or 10000)
PROM_OWN = int(os.environ.get("PROM_OWN") or 600)
MIN_MARKUP = 25.0  # комиссия Прома 10–15%: ниже не опускаемся
DEFAULT_MARKUP = 30.0
NAME_MAX = 130
PIC_MAX = 9.5 * 1024 * 1024
IMG = "https://img2.ad.ua/imgs/"
OUT = sys.argv[1] if len(sys.argv) > 1 else "out/at.yml"
PREV = sys.argv[2] if len(sys.argv) > 2 else ""
OTHERS = sys.argv[3:]

# Как бренды Автотехникса пишутся в справочнике Прома (дополняется по отчёту импорта)
BRAND_ALIAS = {"MERCEDES": "Mercedes-Benz", "MAGNETI": "Magneti Marelli", "VICT_REINZ": "Victor Reinz", "KROON OIL": "Kroon-Oil", "LIQUI MOLY": "Liqui Moly",
               "WYNN'S": "Wynn's", "MOTUL": "Motul", "CASTROL": "Castrol", "MOBIL": "Mobil", "TOTAL": "Total",
               "ARAL": "Aral", "YATO": "Yato", "OSRAM": "Osram", "PHILIPS": "Philips", "BOSCH": "Bosch",
               "NEOLUX": "Neolux", "NARVA": "Narva", "VALEO": "Valeo", "HELLA": "Hella", "VARTA": "Varta",
               "KARCHER": "Karcher", "TOYA": "Toya", "VOREL": "Vorel", "STHOR": "Sthor", "PERMATEX": "Permatex",
               "ENERGIZER": "Energizer", "EXTREME": "Extreme", "MITSUBISHI": "Mitsubishi", "TOYOTA": "Toyota",
               "RENAULT": "Renault", "NISSAN": "Nissan", "HONDA": "Honda", "MAZDA": "Mazda", "SUBARU": "Subaru",
               "SUZUKI": "Suzuki", "FORD": "Ford", "CHERY": "Chery", "MOBIS": "Hyundai/Kia (Mobis)"}
# Свой словарь укр → рус для названий Автотехникса поверх общего
for _fn in ("ua_ru_bm.txt", "ua_ru_at.txt"):
    with open(os.path.join(DATA, _fn), encoding="utf-8") as _f:
        for _l in _f:
            if "=" in _l and not _l.startswith("#"):
                _k, _v = _l.rstrip("\n").split("=", 1)
                texts._DICT[_k.strip().lower()] = _v.strip()


def ru_name(ua):
    """Перевод названия + согласование рода после «Масло …» («Масло трансмиссионная» → «…ое»)."""
    r = texts.to_ru(ua)
    r = re.sub(r"\b(Масло|масло) (\w+?)(ая|яя)\b", lambda m: f"{m.group(1)} {m.group(2)}{'ое' if m.group(3) == 'ая' else 'ее'}", r)
    return r


OEM_NAME = {"MOBIS": "Hyundai/Kia", "PSA": "PSA (Peugeot/Citroen)", "VAG": "VAG (VW/Audi/Skoda/Seat)",
            "GM": "GM (Opel/Chevrolet)", "MOPAR": "Mopar (Chrysler/Jeep/Fiat)"}
BRAND_ALIAS["MOBIS"] = "Mobis"


def qty_odesa(stock_json):
    try:
        st = json.loads(stock_json or "{}").get("Stock") or []
    except ValueError:
        return 0
    for s in st:
        if s.get("L") == "Одеса" or s.get("C") == "ОДС1":
            return qnum(s.get("Q"))
    return 0


def qnum(v):
    v = str(v or "").strip()
    if v.startswith(">"):
        return 10
    m = re.search(r"\d+", v)
    return int(m.group(0)) if m else 0


def load_price():
    """Прайс клиента (CSV v3): артикул → бренд, название, закупка, остаток Одеса, код производителя."""
    raw = at.price("csv3").decode("utf-8-sig", "replace")
    out = {}
    for r in csv.DictReader(io.StringIO(raw), delimiter=";"):
        no = (r.get("ItemNo") or "").strip()
        if not no:
            continue
        try:
            cost = float((r.get("Price") or "0").replace(",", "."))
        except ValueError:
            cost = 0
        out[no] = {"brand": (r.get("Brand") or "").strip(), "name": (r.get("Name") or "").strip(), "cost": cost,
                   "qty": qnum(r.get("Одеса")), "code": (r.get("CatItemNo") or "").strip(),
                   "mult": float((r.get("SalesOrderMultiple") or "1").replace(",", ".") or 1)}
    return out


def pic_url(p):
    p = (p or "").split("?")[0].strip()
    if not p or "nopicture" in p.lower() or "no_foto" in p.lower() or re.search(r"logo", p, re.I):
        return ""
    return IMG + p.replace("tcd/", "tcd-pic/", 1)


def tree_items(price):
    """Товары из групп каталога сайта, которые берём (at_rules), с фото, РРЦ и характеристиками."""
    tree = at.call("/content/Catalog?tree=true&active=true")
    items = {}
    for leaf, root, path in at_rules.leaves(tree):
        grp = at_rules.group_of_leaf(leaf, root)
        if not grp:
            continue
        try:
            lst = at.call("/items/ByTreeId", json.dumps(leaf).encode(), timeout=300)
        except Exception as e:  # noqa: BLE001
            print(f"Группа {leaf} ({path}) не получена: {e}")
            continue
        for it in lst or []:
            no = it.get("itemNo")
            if no and no in price and no not in items:
                items[no] = {"grp": grp, "path": path, "desc": it.get("description") or "",
                             "pics": [pic_url(it.get("firstPic"))], "retail": float(it.get("retail") or 0),
                             "crit": it.get("criteriaLine") or "", "discontinued": it.get("discontinued")}
    return items


def oem_items(price, have):
    """Оригинальные запчасти в наличии в Одессе: карточка товара (фото, группа, РРЦ)."""
    nos = [no for no, p in price.items()
           if p["brand"].upper() in at_rules.OEM_BRANDS and p["qty"] > 0 and p["cost"] > 0 and no not in have]

    def card(no):
        try:
            return no, at.call("/Items/ItemCard", json.dumps(no).encode(), timeout=60, tries=2)
        except Exception:  # noqa: BLE001
            return no, None
    out = {}
    with ThreadPoolExecutor(6) as ex:
        for no, c in ex.map(card, nos):
            if not isinstance(c, dict):
                continue
            it = c.get("item") or {}
            pics = [pic_url(p) for p in (c.get("pictures") or [])]
            out[no] = {"grp": "Оригинальные запчасти", "path": " / ".join(x for x in (it.get("groupCode"), it.get("subGroupCode")) if x),
                       "desc": it.get("description") or "", "pics": [p for p in pics if p][:10],
                       "retail": float(it.get("retail") or 0), "crit": it.get("criteriaLine") or "",
                       "discontinued": it.get("discontinued")}
    print(f"Оригиналов в Одессе: {len(nos)}, карточек получено {len(out)}")
    return out


def load_markup():
    """data/at_markup.csv: «группа;бренд;наценка[;от закупки]». Пустое поле = любое; бренд+группа главнее, потом бренд, потом группа;
    среди равных — правило с самым большим порогом «от закупки», не больше закупки товара."""
    rules = []
    try:
        with open(os.path.join(DATA, "at_markup.csv"), encoding="utf-8-sig") as f:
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


def up9(x):
    p = math.ceil(x)
    if p % 10 != 9:
        p = p - p % 10 + 9
    return p


def our_price(cost, markup, rrp):
    p = cost * (1 + markup / 100)
    if rrp >= cost * (1 + MIN_MARKUP / 100):
        p = min(p, rrp)  # не дороже РРЦ поставщика
    return up9(p)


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


def make_name(desc, brand, code, oem, grp=""):
    """«Олива моторна 8100 X-clean+ 5W-30 5л Motul 106377»; у оригиналов «… Toyota (оригінал) 04152-YZZA1»."""
    desc = re.sub(r"\s+", " ", desc or "").strip()
    b = OEM_NAME.get(brand.upper(), clean_brand(brand)) if oem else clean_brand(brand)
    parts = [desc]
    if b and b.lower() not in desc.lower():
        parts.append(b)
    # у масел/химии «код» бывает служебный («5W30 SU TR K 1L») — его не ставим
    junk = grp in ("Масла", "Жидкости", "Автохимия и уход") and code.count(" ") >= 2
    if code and not junk and code.replace(" ", "").lower() not in desc.replace(" ", "").lower():
        parts.append(code)
    n = " ".join(parts)
    return n[:1].upper() + n[1:]


def _load_unknown():
    out = set()
    for fn in ("prom_unknown_brands.txt", "prom_unknown_brands_bm.txt", "prom_unknown_brands_at.txt"):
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
    at.login()
    price = load_price()
    if len(price) < 20000:
        sys.exit(f"Автотехникс отдал подозрительно мало товаров ({len(price)}), фид не трогаю")
    info = tree_items(price)
    info.update(oem_items(price, info))
    rules = load_markup()
    stats = {"в прайсе": len(price), "наших групп": len(info), "нет в Одессе": 0, "без цены": 0, "без фото": 0}
    picked = []
    for no, inf in info.items():
        p = price[no]
        if p["qty"] <= 0:
            stats["нет в Одессе"] += 1
            continue
        if p["cost"] <= 0:
            stats["без цены"] += 1
            continue
        picked.append((no, p, inf))
    urls = sorted({u for _, _, inf in picked for u in inf["pics"] if u})
    with ThreadPoolExecutor(24) as ex:
        good = dict(zip(urls, ex.map(pic_ok, urls)))
    print(f"Фото проверено {len(urls)}, плохих {sum(1 for g in good.values() if not g)}")

    unknown = _load_unknown()
    offers = {}
    groups = {g: str(int(ROOT_CAT) + i) for i, g in enumerate(at_rules.GROUPS, 1)}
    for no, p, inf in picked:
        ph = [u for u in inf["pics"] if u and good.get(u)]
        if not ph:
            stats["без фото"] += 1
            continue
        oem = inf["grp"] == "Оригинальные запчасти"
        brand = clean_brand(p["brand"])
        code = p["code"] or no
        oid = (PREFIX + re.sub(r"[^0-9A-Za-z.\-]", "", no.replace(" ", "-")))[:25]
        if oid in offers:
            continue
        name_ua = fit_name(texts.nobox(make_name(inf["desc"] or p["name"], p["brand"], code, oem, inf["grp"])))
        name_ru = fit_name(texts.nobox(ru_name(name_ua)))
        offers[oid] = {"article": code, "brand": brand, "cat": groups[inf["grp"]], "group": inf["grp"],
                       "cost": p["cost"], "rrp": inf["retail"], "qty": p["qty"], "pics": ph,
                       "price": our_price(p["cost"], markup_for(rules, inf["grp"], p["brand"], p["cost"]), inf["retail"]),
                       "name_ua": name_ua, "name_ru": name_ru, "path": inf["path"], "crit": inf["crit"],
                       "known": brand.upper() not in unknown and p["brand"].upper() not in unknown}
    low, profit_rep = profit.drop_low(offers)  # Андрей 14.12: заработок с продажи < 100 грн — не продаём

    kept = {}
    if PREV and os.path.exists(PREV):
        try:
            for off in ET.parse(PREV).getroot().iter("offer"):
                oid = off.get("id", "")
                if oid.startswith(PREFIX) and oid not in offers:
                    kept[oid] = off
        except ET.ParseError:
            print("Прошлый фид не читается")
    others = sum(count_offers(p) for p in OTHERS)
    room = max(min(AT_MAX, PROM_LIMIT - PROM_OWN - others) - len(kept), 0)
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
    outdir = os.path.dirname(OUT) or "."
    with open(os.path.join(outdir, "at_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")
    # Закупка — только в отдельный файл, который workflow публикует зашифрованно
    if os.environ.get("AT_COST_CSV"):
        with open(os.environ["AT_COST_CSV"], "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["id", "группа", "бренд", "артикул", "название", "закупка", "РРЦ", "наша цена", "остаток"])
            for oid, o in offers.items():
                w.writerow([oid, o["group"], o["brand"], o["article"], o["name_ua"], o["cost"], o["rrp"], o["price"], o["qty"]])


def write_yml(offers, kept, groups):
    now = datetime.now(timezone(timedelta(hours=2))).strftime("%Y-%m-%d %H:%M")
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(f'<?xml version="1.0" encoding="UTF-8"?>\n<yml_catalog date="{now}">\n<shop>\n')
        f.write('<name>Rovex</name>\n<currencies><currency id="UAH" rate="1"/></currencies>\n<categories>\n')
        f.write(f'<category id="{ROOT_CAT}">Автотехнікс</category>\n')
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
            cat_ua = o["path"].split(" / ")[-1] if o["path"] else o["group"]
            d_ru = texts.description("ru", o["name_ru"], o["brand"], o["article"], texts.to_ru(cat_ua), o["crit"])
            d_ua = texts.description("ua", o["name_ua"], o["brand"], o["article"], cat_ua, o["crit"])
            f.write(f"<description><![CDATA[{d_ru}]]></description>\n<description_ua><![CDATA[{d_ua}]]></description_ua>\n")
            kw_ru = texts.keywords("ru", o["name_ru"], o["brand"], o["article"], texts.to_ru(cat_ua), o["crit"])
            kw_ua = texts.keywords("ua", o["name_ua"], o["brand"], o["article"], cat_ua, o["crit"])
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
