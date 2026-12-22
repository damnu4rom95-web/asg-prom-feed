"""Фид Техномира для Prom.ua: API Техномира → YML, как у ASG, Romax, BM Parts, Автотехникс и Юник Трейд.
Готовый фид: https://raw.githubusercontent.com/damnu4rom95-web/asg-prom-feed/feed-tm/tm.yml
(в общий all.yml его добавляет combine.yml).

Секрет: TEHNOMIR_TOKEN (кабинет Техномира → Управление → API; тот же токен работает в репо tehnomir-avtopro,
поэтому в кабинете его НЕ перевыпускать).
Правила Андрея (12–15.12.2026):
  - свой склад Техномира в Одессе (getStockPrice), от 1 шт., только с рабочими фото (200, < 10 МБ);
  - запчасти только оригинальные, масла/жидкости/химия/аксессуары/инструмент — любых брендов (tm_rules.py);
  - цена = закупка (USD → грн по курсу Техномира) + наценка по группе/бренду из data/tm_markup.csv
    (не ниже +25%), округление вверх до …9;
  - заработок с продажи после комиссии Прома меньше 100 грн → товар не берём, цену не поднимаем (profit.py);
  - своя группа «Техномир» на Проме, артикулы TM-…, общий лимит Прома 10 000.
Карточки товаров (getProductInfo: фото, украинское название, свойства) кэшируются в tm_cards.json
в ветке tm-cache (без цен): каждый раз дозапрашиваются только новые и часть самых старых.
Переменные (необязательные): TM_MAX (потолок товаров Техномира, по умолчанию 6500 — Андрей 15.12), PROM_LIMIT, PROM_OWN.
Место на Проме считается по общему фиду all.yml (без товаров Техномира): там ровно то, что выгружается на Пром.
Если товаров больше, чем места (отбор 22.12.2026, Андрей): не берём data/prom_exclude.txt, сначала оставляем то, что
уже выставлено, свободные места отдаём data/tm_priority.txt, потом остальным, начиная с дорогих.
Место снятых товаров освобождается только после удаления их на Проме (data/prom_deleted_before.txt), иначе лимит
пакета переполнится.

python scripts/build_tm.py out/tm.yml [prev_tm.yml] [prev_cards.json] [all.yml]
"""
import json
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
import combine_feeds  # noqa: E402
import profit  # noqa: E402
import texts  # noqa: E402
import tm_api as t  # noqa: E402
import tm_rules  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data")
PREFIX = "TM-"
ROOT_CAT = "950000000"  # главная группа «Техномир» на Проме
ORIG_SUB_CAT = "950000100"  # подгруппы оригиналов по маркам: 950000100 «Другие марки», 950000101…
TM_MAX = int(os.environ.get("TM_MAX") or 6500)
PROM_LIMIT = int(os.environ.get("PROM_LIMIT") or 10000)
PROM_OWN = int(os.environ.get("PROM_OWN") or 600)  # 449 своих + запас
MIN_MARKUP = 25.0  # комиссия Прома 10–15%: ниже не опускаемся
DEFAULT_MARKUP = 30.0
NAME_MAX = 130
ID_MAX = 25  # Пром: vendorCode не длиннее 25 символов
PIC_MAX = 9.5 * 1024 * 1024
PICS_PER_ITEM = 5
CARD_TTL_D = 30  # карточку старше стольких дней перезапрашиваем
CARD_REFRESH = 300  # не больше стольких старых карточек за запуск
OUT = sys.argv[1] if len(sys.argv) > 1 else "out/tm.yml"
PREV = sys.argv[2] if len(sys.argv) > 2 else ""
PREV_CARDS = sys.argv[3] if len(sys.argv) > 3 else ""
OTHERS = sys.argv[4:]  # фиды других поставщиков: сколько места они занимают на Проме

# Как бренды Техномира пишутся в справочнике Прома (дополняется по отчёту импорта)
BRAND_ALIAS = {"MERCEDES BENZ": "Mercedes-Benz", "LAND ROVER": "Land Rover", "MOBIS": "Mobis",
               "GENERAL MOTORS": "General Motors", "KGM / SSANG YONG": "SsangYong", "MOPAR PARTS": "Mopar",
               "CITROEN / PEUGEOT": "Peugeot", "ALFA/FIAT/LANCIA": "Fiat", "MANN FILTER": "Mann-Filter"}


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def load_markup():
    """data/tm_markup.csv: «группа;бренд;наценка;от закупки, грн». Пустое поле = любое.
    Бренд+группа главнее, потом бренд, потом группа; среди равных — правило с самым большим порогом «от закупки»,
    который не больше закупки товара."""
    rules = []
    try:
        with open(os.path.join(DATA, "tm_markup.csv"), encoding="utf-8-sig") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if not line or line.lower().startswith("группа;"):
                    continue
                g, b, m, lo = (line.split(";") + ["", "", "", ""])[:4]
                try:
                    rules.append((g.strip().lower(), b.strip().upper(), float(m.replace(",", ".")),
                                  float(lo.replace(",", ".") or 0)))
                except ValueError:
                    pass
    except FileNotFoundError:
        pass
    return rules


def markup_for(rules, group, brand, cost):
    best, score = DEFAULT_MARKUP, (-1, -1)
    for g, b, m, lo in rules:
        if (g and g != group.lower()) or (b and b != brand.upper()) or cost < lo:
            continue
        sc = ((2 if b else 0) + (1 if g else 0), lo)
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
    """Фото живое: 200, картинка (JPEG/PNG/WEBP по первым байтам — хранилище Техномира отдаёт
    Content-Type application/octet-stream), меньше 10 МБ."""
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": t.UA, "Range": "bytes=0-11"})
            with urllib.request.urlopen(req, timeout=30) as r:
                head = r.read(12)
                if r.status not in (200, 206):
                    return False
                size = r.headers.get("Content-Range", "").split("/")[-1] if r.status == 206 else r.headers.get("Content-Length")
                is_img = head[:3] == b"\xff\xd8\xff" or head[:8] == b"\x89PNG\r\n\x1a\n" or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
                return is_img and int(size or 0) < PIC_MAX
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410):
                return False
            time.sleep(2)
        except Exception:  # noqa: BLE001
            time.sleep(2)
    return False


def card_key(brand, code):
    return f"{brand.upper()}|{code}"


def fetch_card(brand_id, code):
    info = t.product_info(code, brand_id=brand_id)
    if info.get("_error"):
        return None
    imgs = []
    for x in info.get("images") or []:
        u = x.get("image") if isinstance(x, dict) else x
        if u and u not in imgs:
            imgs.append(u if u.startswith("http") else "https://www.tehnomir.com.ua" + ("" if u.startswith("/") else "/") + u)
    props = [(str(p.get("name", "")).strip(), str(p.get("value", "")).strip()) for p in info.get("properties") or []
             if isinstance(p, dict) and p.get("name") and p.get("value")]
    return {"ua": (info.get("descriptionUa") or "").strip(), "ru": (info.get("descriptionRus") or "").strip(),
            "imgs": imgs[:PICS_PER_ITEM * 2], "props": props[:25], "t": int(time.time())}


# Свойство «position» из карточек Техномира (англ.) → «Расположение»; остальные свойства не выводим
_POS = {"front": ("передний", "передній"), "rear": ("задний", "задній"), "left": ("левый", "лівий"),
        "right": ("правый", "правий"), "upper": ("верхний", "верхній"), "lower": ("нижний", "нижній"),
        "driver side": ("левый (сторона водителя)", "лівий (сторона водія)"),
        "passenger side": ("правый (сторона пассажира)", "правий (сторона пасажира)"),
        "inner": ("внутренний", "внутрішній"), "outer": ("наружный", "зовнішній"), "center": ("центральный", "центральний")}


def params_of(props, lang):
    i = 1 if lang == "ua" else 0
    out = []
    for k, v in props or []:
        if k.lower() != "position":
            continue
        words, rest = [], v.lower().strip()
        while rest:
            m = next((p for p in sorted(_POS, key=len, reverse=True) if rest.startswith(p)), None)
            if not m:
                words = []
                break
            words.append(_POS[m][i])
            rest = rest[len(m):].strip(" ,/")
        if words:
            out.append(("Розташування" if i else "Расположение", ", ".join(words)))
    return out or None


def make_id(code, brand, seen):
    """TM-<артикул>, не длиннее 25 символов; повтор артикула у другого бренда → суффикс бренда."""
    art = re.sub(r"-{2,}", "-", re.sub(r"[^0-9A-Za-z.\-]", "", code)).strip(".-")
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


def with_brand(name, brand, article):
    """Название = «описание бренд артикул»: у Техномира описание короткое («Трубка топливная»),
    без бренда и артикула покупатель запчасть не найдёт."""
    name = name[:1].upper() + name[1:]
    if brand and brand.lower() not in name.lower():
        name = f"{name} {brand}"
    if article and article.lower() not in name.lower():
        name = f"{name} {article}"
    return name


def _load_unknown():
    out = set()
    for fn in ("prom_unknown_brands.txt", "prom_unknown_brands_tm.txt"):
        try:
            with open(os.path.join(DATA, fn), encoding="utf-8") as f:
                out |= {l.strip().upper() for l in f if l.strip() and not l.startswith("#")}
        except FileNotFoundError:
            pass
    return out


def count_offers(path):
    """Товары в фиде, кроме товаров Техномира."""
    try:
        return sum(1 for o in ET.parse(path).getroot().iter("offer") if not o.get("id", "").startswith(PREFIX))
    except (OSError, ET.ParseError):
        return 0


def load_priority():
    try:
        with open(os.path.join(DATA, "tm_priority.txt"), encoding="utf-8") as f:
            ids = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    except FileNotFoundError:
        ids = []
    return {oid: n for n, oid in enumerate(ids)}


def rank_key(live, priority):
    """Кого оставить, если не влезает: не-запчасти (лампы, щётки, химия — их мало и они ходовые), потом уже
    выставленные (чтобы товары не мелькали туда-сюда), потом список отбора по баллу, потом остальные от дорогих."""
    def key(x):
        oid, o = x
        if o["group"] != "Оригинальные запчасти":
            return (0, -o["price"])
        if oid in live:
            return (1, -o["price"])
        if oid in priority:
            return (2, priority[oid])
        return (3, -o["price"])
    return key


def feed_ids(path, available=None):
    """id товаров фида; available=True — только те, что в наличии."""
    try:
        return {o.get("id", "") for o in ET.parse(path).getroot().iter("offer")
                if available is None or (o.get("available") == "true") == available}
    except (OSError, ET.ParseError):
        return set()


def main():
    items = t.stock()
    if len(items) < 1000:
        sys.exit(f"Техномир отдал подозрительно мало товаров ({len(items)}), фид не трогаю")
    rate = {c.get("currency"): num(c.get("rate")) for c in t.currencies()}
    rate["UAH"] = 1.0
    brands = t.brands()
    bid, orig = {}, set()
    for b in brands:
        name = (b.get("brand") or "").strip().upper()
        bid.setdefault(name, b.get("brandId"))
        if num(b.get("isOriginal")):
            orig.add(name)

    stats = {"на складе": len(items), "нет в наличии": 0, "аналоги/не наше": 0, "без цены": 0, "без фото": 0}
    rules = load_markup()
    best = {}
    for it in items:
        q = int(num(it.get("quantity")))
        if q <= 0:
            stats["нет в наличии"] += 1
            continue
        b, code = (it.get("brand") or "").strip(), (it.get("code") or "").strip()
        desc = re.sub(r"\s+", " ", it.get("descriptionRus") or "").strip()
        grp = tm_rules.group_of(desc, b, orig or tm_rules.OEM_BRANDS)
        if not grp or not code:
            stats["аналоги/не наше"] += 1
            continue
        r = rate.get(it.get("currency") or "UAH")
        cost = num(it.get("price")) * (r or 0)
        if cost <= 0:
            stats["без цены"] += 1
            continue
        k = card_key(b, code)
        if k in best and best[k]["cost"] <= cost:
            continue
        best[k] = {"brand_tm": b, "code": it.get("codePrinted") or code, "code_raw": code, "desc": desc,
                   "group": grp, "cost": round(cost, 2), "qty": q, "price": retail(cost, markup_for(rules, grp, b, cost))}

    unknown = _load_unknown()
    groups = {g: str(int(ROOT_CAT) + i) for i, g in enumerate(tm_rules.GROUPS, 1)}
    offers, seen = {}, {}
    for k, o in best.items():
        brand = clean_brand(o["brand_tm"])
        oid = make_id(o["code_raw"], brand, seen)
        cat = groups[o["group"]]
        if o["group"] == "Оригинальные запчасти":
            cat = str(int(ORIG_SUB_CAT) + tm_rules.orig_sub(o["brand_tm"]))
        offers[oid] = dict(o, brand=brand, cat=cat, key=k, known=brand.upper() not in unknown)

    # Правило Андрея 14.12: заработок с продажи после комиссии Прома < 100 грн — не продаём
    low, profit_rep = profit.drop_low(offers)
    # Отбор под лимит Прома: снятые товары не берём, combine_feeds.py переносит их в группу на удаление
    exclude = combine_feeds.excluded()
    stats["сняты отбором"] = sum(oid in exclude for oid in offers)
    offers = {oid: o for oid, o in offers.items() if oid not in exclude}
    rank = rank_key(feed_ids(PREV, True) if PREV else set(), load_priority())

    # Товаров у Техномира в разы больше, чем места на Проме: карточки и фото проверяем только у самых
    # дорогих (на них больше заработок) — с запасом вдвое на товары без фото.
    others = sum(count_offers(p) for p in OTHERS)
    room0 = max(min(TM_MAX, PROM_LIMIT - PROM_OWN - others), 0)
    if len(offers) > room0 * 2:
        stats["не влезло по лимиту"] = len(offers) - room0 * 2
        offers = dict(sorted(offers.items(), key=rank)[:room0 * 2])

    # Карточки: фото, украинское название, свойства (кэш без цен)
    cards = {}
    if PREV_CARDS and os.path.exists(PREV_CARDS):
        try:
            cards = json.load(open(PREV_CARDS, encoding="utf-8"))
        except ValueError:
            cards = {}
    now = time.time()
    need = [o for o in offers.values() if o["key"] not in cards]
    old = sorted((o for o in offers.values() if o["key"] in cards and now - cards[o["key"]].get("t", 0) > CARD_TTL_D * 86400),
                 key=lambda o: cards[o["key"]].get("t", 0))[:CARD_REFRESH]
    todo = [o for o in need + old if bid.get(o["brand_tm"].upper())]
    print(f"Карточки: в кэше {len(cards)}, новых {len(need)}, обновить {len(old)}", flush=True)
    with ThreadPoolExecutor(6) as ex:
        got = list(ex.map(lambda o: fetch_card(bid[o["brand_tm"].upper()], o["code_raw"]), todo))
    for o, c in zip(todo, got):
        if c is not None:
            cards[o["key"]] = c
    print(f"Карточки: получено {sum(c is not None for c in got)} из {len(todo)}, с фото "
          f"{sum(1 for o in offers.values() if (cards.get(o['key']) or {}).get('imgs'))} из {len(offers)}", flush=True)
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(os.path.join(os.path.dirname(OUT) or ".", "tm_cards.json"), "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in cards.items() if now - v.get("t", 0) < 180 * 86400}, f, ensure_ascii=False)

    def live_pics(o):
        c = cards.get(o["key"]) or {}
        out = []
        for u in c.get("imgs", []):
            if pic_ok(u):
                out.append(u)
            if len(out) >= PICS_PER_ITEM:
                break
        return out

    with ThreadPoolExecutor(8) as ex:
        pics = dict(zip(offers, ex.map(live_pics, offers.values())))
    for oid in list(offers):
        o = offers[oid]
        if not pics[oid]:
            stats["без фото"] += 1
            del offers[oid]
            continue
        c = cards.get(o["key"]) or {}
        o["pics"] = pics[oid]
        o["props"] = c.get("props") or []
        ru = c.get("ru") or o["desc"]
        ua = c.get("ua") or ru
        o["name_ru"] = fit_name(with_brand(texts.nobox(ru), o["brand"], o["code"]))
        o["name_ua"] = fit_name(with_brand(texts.nobox(ua), o["brand"], o["code"]))

    # Пропавшие с прошлого раза (продали, нет фото…) уже есть на Проме: «нет в наличии», а не удаление
    kept = {}
    state = {}
    for p in OTHERS:
        state.update(combine_feeds.del_state(p))
    if PREV and os.path.exists(PREV):
        try:
            for off in ET.parse(PREV).getroot().iter("offer"):
                oid = off.get("id", "")
                if state.get(oid, now) <= combine_feeds.DELETED_BEFORE:
                    continue  # Андрей уже удалил его на Проме: место свободно
                if oid.startswith(PREFIX) and oid not in offers and len(oid) <= ID_MAX:
                    kept[oid] = off
        except ET.ParseError:
            print("Прошлый фид не читается")
    # Ушли из файла, но на Проме ещё не удалены: место пока занимают
    in_files = set(kept) | set(offers) | set().union(*(feed_ids(p) for p in OTHERS))
    waiting = sum(since > combine_feeds.DELETED_BEFORE and oid not in in_files for oid, since in state.items())
    room = max(min(TM_MAX, PROM_LIMIT - PROM_OWN - others) - len(kept) - waiting, 0)
    cut_n = 0
    if len(offers) > room:
        cut_n = len(offers) - room
        offers = dict(sorted(offers.items(), key=rank)[:room])
    write_yml(offers, kept, groups)
    profit.mark_feed(OUT, low)
    by = {}
    for o in offers.values():
        by[o["group"]] = by.get(o["group"], 0) + 1
    rep = ["Итог: " + ", ".join(f"{k} {v}" for k, v in stats.items()),
           f"В фиде {len(offers)} (+ {len(kept)} пропавших «нет в наличии»), другие поставщики {others}, ждут удаления на Проме {waiting}, место {room}, отрезано {cut_n}",
           *profit_rep,
           "По группам: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items(), key=lambda x: -x[1]))]
    print("\n".join(rep))
    with open(os.path.join(os.path.dirname(OUT) or ".", "tm_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")
    if not offers:
        sys.exit("В фиде Техномира 0 товаров, не публикую")


def write_yml(offers, kept, groups):
    now = datetime.now(timezone(timedelta(hours=2))).strftime("%Y-%m-%d %H:%M")
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(f'<?xml version="1.0" encoding="UTF-8"?>\n<yml_catalog date="{now}">\n<shop>\n')
        f.write('<name>Rovex</name>\n<currencies><currency id="UAH" rate="1"/></currencies>\n<categories>\n')
        f.write(f'<category id="{ROOT_CAT}">Техномир</category>\n')
        for name, cid in groups.items():
            f.write(f'<category id="{cid}" parentId="{ROOT_CAT}">{escape(name)}</category>\n')
        orig_cat = groups["Оригинальные запчасти"]
        used = {o["cat"] for o in offers.values()}
        for i, name in enumerate(["Другие марки"] + [n for n, _ in tm_rules.ORIG_SUB]):
            cid = str(int(ORIG_SUB_CAT) + i)
            if cid in used:
                f.write(f'<category id="{cid}" parentId="{orig_cat}">{escape(name)}</category>\n')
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
                f.write(f'<param name="Код запчасти">{escape(o["code"])}</param>\n')
                f.write(f'<param name="Производитель">{escape(o["brand"])}</param>\n')
            grp = o["group"]
            d_ru = texts.description("ru", o["name_ru"], o["brand"], o["code"], grp, "", params=params_of(o.get("props"), "ru"))
            d_ua = texts.description("ua", o["name_ua"], o["brand"], o["code"], grp, "", params=params_of(o.get("props"), "ua"))
            f.write(f"<description><![CDATA[{d_ru}]]></description>\n<description_ua><![CDATA[{d_ua}]]></description_ua>\n")
            kw_ru = texts.keywords("ru", o["name_ru"], o["brand"], o["code"], grp, "")
            kw_ua = texts.keywords("ua", o["name_ua"], o["brand"], o["code"], grp, "")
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
