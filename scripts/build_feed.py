"""Берёт прайс ASG по API и собирает YML-фид для автоимпорта Prom.ua.

Секреты (Settings → Secrets and variables → Actions → Secrets):
  ASG_LOGIN, ASG_PASSWORD, ASG_SALT — логин, пароль кабинета ASG и секретная строка от менеджера.
Переменные (там же → Variables), все необязательные:
  MARKUP_PERCENT  наценка, % (по умолчанию 40, от закупки; правило Андрея 12.12: 40% на всё)
  MIN_MARGIN      минимальная наценка в гривнах (по умолчанию 0)
  MIN_STOCK       выставлять товар, только если у ASG не меньше стольких штук (по умолчанию 1)
  STOCK_RESERVE   сколько штук вычитать из остатка ASG (по умолчанию 0)
  ROUND_TO_9      1 = округлять цену вверх до ...9 (по умолчанию 1)
"""
import hashlib
import json
import math
import re
import os
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import texts  # noqa: E402
import profit  # noqa: E402
from datetime import datetime, timezone, timedelta
from xml.sax.saxutils import escape

API = "https://api-online.asg.ua/api"
LOGIN = os.environ.get("ASG_LOGIN", "").strip()
PASSWORD = os.environ.get("ASG_PASSWORD", "")
SALT = os.environ.get("ASG_SALT", "")
MARKUP = float(os.environ.get("MARKUP_PERCENT") or 40)
MIN_MARGIN = float(os.environ.get("MIN_MARGIN") or 0)
MIN_STOCK = int(os.environ.get("MIN_STOCK") or 1)
RESERVE = int(os.environ.get("STOCK_RESERVE") or 0)
ROUND_TO_9 = (os.environ.get("ROUND_TO_9") or "1") == "1"
MIN_PRICE = float(os.environ.get("MIN_PRICE") or 0)  # цена на Проме (с наценкой) не ниже, грн
BATTERY_MARKUP = float(os.environ.get("BATTERY_MARKUP_PERCENT") or 25)  # аккумуляторы, %
LOW_LIMIT = float(os.environ.get("LOW_PRICE_LIMIT") or 0)  # закупка дешевле этого —
LOW_MARKUP = float(os.environ.get("LOW_MARKUP_PERCENT") or 65)  # — наценка выше, %
ONLY_OE_PARTS = (os.environ.get("ONLY_OE_PARTS") or "1") == "1"  # запчасти и фильтры только оригинал
PARTS_TOPS = {"Запчастини", "Фільтри"}
# Андрей 12.12: отбор по категориям, не по брендам. Расходники внутри «Запчастин»
# (щётки склоочистителя, автолампы) — не запчасти, берём любого бренда.
CONSUMABLE_GROUPS = {"система склоочищення", "автолампи"}
CONSUMABLE_WORDS = re.compile(r"склоочис|стеклоочист|двірник|дворник|wiper|автолам|лампа|лампоч|bulb", re.I)


def is_consumable(path, name):
    if any(p.lower().strip() in CONSUMABLE_GROUPS for p in path):
        return True
    return bool(CONSUMABLE_WORDS.search(name or ""))
OE_BRANDS = {"TOYOTA", "LEXUS", "VAG", "VW", "VOLKSWAGEN", "AUDI", "SKODA", "SEAT", "BMW", "MINI", "MERCEDES", "MERCEDES-BENZ",
             "MB", "RENAULT", "DACIA", "NISSAN", "INFINITI", "HYUNDAI", "KIA", "HYUNDAI/KIA", "MOBIS", "FORD", "MOTORCRAFT",
             "OPEL", "GM", "CHEVROLET", "PSA", "PEUGEOT", "CITROEN", "HONDA", "MAZDA", "MITSUBISHI", "SUBARU", "SUZUKI",
             "VOLVO", "FIAT", "MOPAR", "LAND ROVER", "JAGUAR", "PORSCHE", "SSANGYONG", "CHERY", "GEELY", "ISUZU", "TESLA"}
DEL_CAT = "900000002"  # группа «АСГ на видалення»: убранные из продажи, удалить на Проме разом
MAX_OFFERS = int(os.environ.get("MAX_OFFERS") or 9000)  # лимит пакета Прома минус свои товары
OUT = sys.argv[1] if len(sys.argv) > 1 else "out/prom.yml"
PREV = sys.argv[2] if len(sys.argv) > 2 else ""  # прошлый фид, чтобы пропавшие товары стали «нет в наличии»
PREFIX = "ASG-"
ROOT_CAT = "900000001"  # id главной группы «АСГ» в фиде

HEADER = hashlib.sha256((LOGIN + SALT + PASSWORD).encode("utf-8")).hexdigest()
TOKEN = None


def call(path, body=None, retries=5):
    for attempt in range(retries):
        req = urllib.request.Request(API + path, data=json.dumps(body or {}).encode(), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        req.add_header("X-ASG-Header", HEADER)
        if TOKEN:
            req.add_header("Authorization", "Bearer " + TOKEN)
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < retries - 1:
                wait = int(e.headers.get("Retry-After") or 10 * (attempt + 1))
                print(f"{path}: 429, жду {wait} c")
                time.sleep(wait)
                continue
            text = e.read().decode("utf-8", "replace")[:500]
            sys.exit(f"Ошибка API {path}: HTTP {e.code}. Ответ: {text}")
    sys.exit(f"Ошибка API {path}: слишком много повторов")


def find_token(obj):
    if isinstance(obj, dict):
        for k in ("access_token", "token", "jwt"):
            if isinstance(obj.get(k), str):
                return obj[k]
        for v in obj.values():
            t = find_token(v)
            if t:
                return t
    return None


def find_list(obj):
    """Первый список словарей в ответе (сами товары)."""
    if isinstance(obj, list) and (not obj or isinstance(obj[0], dict)):
        return obj
    if isinstance(obj, dict):
        for k in ("data", "items", "products", "prices", "result"):
            if k in obj:
                r = find_list(obj[k])
                if r is not None:
                    return r
        for v in obj.values():
            r = find_list(v)
            if r is not None:
                return r
    return None


def pick(it, *names, default=None):
    for n in names:
        v = it.get(n)
        if v not in (None, "", []):
            return v
    return default


def num(v):
    try:
        return float(str(v).replace(",", ".").replace(" ", ""))
    except (TypeError, ValueError):
        return 0.0


def describe(obj, depth=0):
    """Структура ответа без значений: для первой настройки сопоставления полей."""
    if isinstance(obj, dict):
        return {k: describe(v, depth + 1) for k, v in obj.items()} if depth < 4 else "{…}"
    if isinstance(obj, list):
        return [describe(obj[0], depth + 1)] if obj else []
    return type(obj).__name__


def fetch_prices():
    items, page, last, titles = [], 1, None, {}
    while True:
        data = call("/prices", {"page": page})
        if page == 1:
            print("Структура ответа /prices:", json.dumps(describe(data), ensure_ascii=False)[:3000])
            d = data.get("data") if isinstance(data, dict) else None
            if isinstance(d, dict) and isinstance(d.get("titles"), dict):
                titles = d["titles"]
        chunk = find_list(data) or []
        if not chunk:
            break
        items.extend(chunk)
        if isinstance(data, dict):
            meta = data.get("meta") or data
            last = meta.get("last_page") or meta.get("lastPage") or last
        if last and page >= int(last):
            break
        page += 1
        if page > 5000:
            break
    print(f"Получено строк прайса: {len(items)} (страниц: {page})")
    return items, titles


def fix_url(u):
    # API отдаёт ссылки на cdn.3tak.net, а там 404. Те же файлы лежат на cdn.online.asg.ua (как в каталоге ASG).
    return u.strip().replace("://cdn.3tak.net/", "://cdn.online.asg.ua/")


def _load_unknown():
    path = os.path.join(os.path.dirname(__file__), "..", "data", "prom_unknown_brands.txt")
    try:
        return {l.strip().upper() for l in open(path, encoding="utf-8") if l.strip() and not l.startswith("#")}
    except OSError:
        return set()


PROM_UNKNOWN = _load_unknown()
PIC_MAX = 9.5 * 1024 * 1024  # Пром не берёт фото больше 10 МБ


def pic_ok(u):
    """Фото должно открываться (200), быть картинкой и весить меньше 10 МБ, иначе Пром ругается."""
    for _ in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, method="HEAD"), timeout=30) as r:
                size = int(r.headers.get("Content-Length") or 0)
                return r.status == 200 and r.headers.get("Content-Type", "").startswith("image") and size < PIC_MAX
        except urllib.error.HTTPError:
            return False
        except Exception:
            time.sleep(1)
    return True  # сеть моргнула — не выкидываем фото из-за нас


def filter_pics(offers):
    from concurrent.futures import ThreadPoolExecutor
    urls = sorted({u for o in offers.values() for u in o["pics"]})
    with ThreadPoolExecutor(24) as ex:
        good = dict(zip(urls, ex.map(pic_ok, urls)))
    bad = [u for u, g in good.items() if not g]
    dropped = 0
    for oid in list(offers):
        o = offers[oid]
        o["pics"] = [u for u in o["pics"] if good.get(u, True)]
        if not o["pics"]:
            # Товар уже может быть на Проме: не выкидываем (иначе завис бы в наличии), а снимаем с наличия
            o["qty"] = 0
            dropped += 1
    print(f"Проверено фото: {len(urls)}, плохих (не 200 / >10 МБ): {len(bad)}, без рабочих фото (сняты с наличия): {dropped}", bad[:5])


def check_pics(urls):
    ok = 0
    for u in urls:
        try:
            with urllib.request.urlopen(urllib.request.Request(u, method="HEAD"), timeout=30) as r:
                ok += r.status == 200 and r.headers.get("Content-Type", "").startswith("image")
        except Exception:
            pass
    print(f"Проверка фото: открываются {ok} из {len(urls)}", urls[:2])


def fetch_images(ids):
    pics = {}
    for i in range(0, len(ids), 100):
        part = ids[i:i + 100]
        data = call("/product-images", {"product_ids": part, "search_by_id": True})
        if i == 0:
            print("Структура ответа /product-images:", json.dumps(describe(data), ensure_ascii=False)[:1500])
        rows = find_list(data)
        if rows:
            for r in rows:
                pid = str(pick(r, "product_id", "id", "productId", default=""))
                urls = pick(r, "original_images", "images", "url", "image", "image_url", "src", "link", default=[])
                if isinstance(urls, str):
                    urls = [urls]
                if pid:
                    pics.setdefault(pid, []).extend(fix_url(u) for u in urls if isinstance(u, str) and u.startswith("http"))
        elif isinstance(data, dict):
            src = data.get("data", data)
            if isinstance(src, dict):
                for pid, urls in src.items():
                    if isinstance(urls, str):
                        urls = [urls]
                    if isinstance(urls, list):
                        pics.setdefault(str(pid), []).extend(u for u in urls if isinstance(u, str))
    return pics


def clean_brand(b):
    """«CHAMPION_» → «CHAMPION», «Bi-Power L» → «Bi-Power», «LEMBERG battery» → «LEMBERG»: Пром знает бренды без хвостов."""
    b = re.sub(r"[_\s]+$", "", b.strip())
    b = re.sub(r"\s+(L|battery|filters?)$", "", b, flags=re.I)
    b = re.sub(r"\s+(GmbH|AG|Ltd|LLC|S\.?A\.?)$", "", b, flags=re.I)
    return BRAND_ALIAS.get(b.strip().upper(), b.strip())


# Бренды, которые Пром не узнаёт в написании ASG
BRAND_ALIAS = {}  # G-Pard: в справочнике Прома нет ни G-Pard, ни GPARD — оставляем как у ASG


MIN_GROUP_MARKUP = float(os.environ.get("MIN_GROUP_MARKUP") or 25)  # ниже не опускаемся: комиссия Прома 10–15%
MARKUP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "asg_markup.csv")


def load_markup_rules():
    """Строки «бренд;группа;наценка». Пустое поле = любое. Группа — название любой категории ASG
    на пути товара (главная группа, подгруппа или сама категория). Бренд главнее группы,
    более глубокая группа главнее общей."""
    rules = []
    try:
        with open(MARKUP_FILE, encoding="utf-8-sig") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if not line or line.lower().startswith("бренд;"):
                    continue
                b, g, m, lo = (line.split(";") + ["", "", "", ""])[:4]
                try:
                    rules.append((b.strip().upper(), g.strip().lower(), float(m.replace(",", ".")),
                                  float(lo.replace(",", ".").strip() or 0)))
                except ValueError:
                    continue
    except FileNotFoundError:
        pass
    return rules


def markup_for(rules, brand, path, cost=0):
    """path — названия категорий от главной группы до категории товара.
    4-я колонка «от закупки»: правило действует, если закупка не меньше порога; среди равных — с большим порогом."""
    brand = (brand or "").upper().strip()
    path = [p.lower().strip() for p in path]
    best, score = None, (-1, -1)
    for b, g, m, lo in rules:
        if b and b != brand:
            continue
        if g and g not in path:
            continue
        if cost < lo:
            continue
        sc = ((100 if b else 0) + (path.index(g) + 1 if g else 0), lo)
        if sc > score:
            best, score = m, sc
    return best


def retail(cost, rrp, markup=None):
    # Правило Андрея (12.12): 40% на все позиции; ступень LOW_* выключена (LOW_PRICE_LIMIT=0)
    if markup is None:
        markup = LOW_MARKUP if cost < LOW_LIMIT else MARKUP
    price = max(cost * (1 + markup / 100), cost + MIN_MARGIN)
    if rrp:
        price = max(price, rrp)
    price = math.ceil(price)
    if ROUND_TO_9 and price % 10 != 9:
        price = price - price % 10 + 9
    return price


def map_fields(items, titles):
    """По названиям колонок из ответа ASG определяем склад Одесса и закупочную цену."""
    keys = sorted(items[0].keys())
    print("Названия колонок ASG:", json.dumps(titles, ensure_ascii=False))
    t = {k: str(titles.get(k, "")).lower() for k in keys}
    env_stock = [x.strip() for x in os.environ.get("STOCK_FIELDS", "").split(",") if x.strip()]
    stock = env_stock or [k for k in keys if k.startswith("count") and ("одес" in t[k] or "odes" in t[k])]
    cost = os.environ.get("COST_FIELD", "").strip() or next(
        (k for k in keys if k.startswith("price") and ("знижк" in t[k] or "скидк" in t[k])), "") or (
        # «Ціна UAH» = цена закупки для этого клиента (ниже «Базової ціни»)
        "price_currency_980" if "price_currency_980" in keys else "")
    rrp = os.environ.get("RRP_FIELD", "").strip() or next(
        (k for k in keys if k.startswith("price") and any(w in t[k] for w in ("мрц", "ррц", "рекоменд"))), "")
    for k in keys:
        if k.startswith("count"):
            vals = {}
            for it in items:
                v = str(it.get(k))
                vals[v] = vals.get(v, 0) + 1
            top = sorted(vals.items(), key=lambda x: -x[1])[:12]
            print(f"Значения {k} ({titles.get(k, '')}):", top)
    for k in keys:
        if k.startswith("price"):
            print(f"Примеры {k} ({titles.get(k, '')}):", [it.get(k) for it in items[:5]])
    for k in keys:
        if k.startswith("count") and k not in stock:
            for mark in ("+", "-"):
                ex = [it for it in items if str(it.get(k)) == mark][:5]
                print(f"Примеры {k}={mark}:", [(it.get("article"), it.get("brand"), str(it.get("name"))[:40],
                                              {s_: it.get(s_) for s_ in stock}) for it in ex])
    if stock:
        zero = sum(1 for it in items if all(num(it.get(s_)) <= 0 for s_ in stock))
        print(f"Товаров с нулём в Одессе: {zero}")
    print(f"Склад для наличия: {stock or 'НЕ НАЙДЕН'}; закупка: {cost or 'НЕ НАЙДЕНА'}; РРЦ: {rrp or 'нет'}")
    return stock, cost, rrp


def stock_of(it):
    """Количество «в наличии» на складе. Если ASG отдаёт только признак, считаем 0 / MIN_STOCK."""
    for k in ("in_stock", "stock", "quantity", "qty", "count", "available_quantity", "rest"):
        if k in it:
            v = it[k]
            if isinstance(v, bool):
                return MIN_STOCK + RESERVE if v else 0
            if isinstance(v, dict):
                return int(sum(num(x) for x in v.values()))
            if isinstance(v, list):
                return int(sum(num(pick(x, "quantity", "qty", "count", default=0)) for x in v if isinstance(x, dict)))
            return int(num(str(v).replace(">", "").replace("<", "")))
    return 0


def main():
    global TOKEN
    if not (LOGIN and PASSWORD and SALT):
        sys.exit("Не заданы секреты ASG_LOGIN, ASG_PASSWORD или ASG_SALT")
    TOKEN = find_token(call("/auth/login", {"login": LOGIN, "password": PASSWORD}))
    if not TOKEN:
        sys.exit("Вход в API ASG не удался: токен не получен")
    print("Вход в API ASG выполнен")

    cats_raw = find_list(call("/categories")) or []
    cats = {}
    for c in cats_raw:
        cid = str(pick(c, "id", "category_id", default=""))
        if cid:
            cats[cid] = (str(pick(c, "name", "title", default=cid)), str(pick(c, "parent_id", "parentId", default="") or ""))

    items, titles = fetch_prices()
    if not items:
        sys.exit("ASG вернул пустой прайс, фид не обновляю")
    print("Поля товара:", sorted(items[0].keys()))
    stock_fields, cost_field, rrp_field = map_fields(items, titles)
    if not cats:
        for it in items:
            cid = str(it.get("category_id") or "")
            if cid:
                cats.setdefault(cid, (str(it.get("category") or cid), ""))
    print("Категорий:", len(cats))

    offers, stats = {}, {"всего": 0, "с ценой": 0, "с фото": 0, "с описанием": 0, "выставлено": 0}
    for it in items:
        stats["всего"] += 1
        pid = str(pick(it, "id", "product_id", default=""))
        article = str(pick(it, "article", "articul", "code", "sku", default=pid)).strip()
        if not article:
            continue
        cost = num(it.get(cost_field)) if cost_field else 0.0
        rrp = num(it.get(rrp_field)) if rrp_field else 0.0
        if cost > 0:
            stats["с ценой"] += 1
        desc = str(pick(it, "description", "descr", "info", default="") or "")
        if desc:
            stats["с описанием"] += 1
        # Только склад Одесса: остальные склады (доставка) не учитываем вообще.
        qty_asg = int(sum(num(str(it.get(k)).replace(">", "").replace("<", "")) for k in stock_fields))
        qty = qty_asg - RESERVE if qty_asg >= MIN_STOCK else 0
        if cost <= 0:
            qty = 0
        oid = PREFIX + article.replace(" ", "")
        offers[oid] = {
            "pid": pid,
            "article": article,
            "name": str(pick(it, "name", "title", "product_name", default=article)).strip(),
            "brand": clean_brand(str(pick(it, "brand", "producer", "manufacturer", "vendor", default=""))),
            "cat": str(pick(it, "category_id", "categoryId", "category", default="")),
            "price": retail(cost, rrp) if cost > 0 else 0,
            "cost": cost,
            "rrp": rrp,
            "qty": max(qty, 0),
            "desc": desc,
            "pics": [],
        }
        if qty > 0:
            stats["выставлено"] += 1

    pics = fetch_images([o["pid"] for o in offers.values() if o["pid"]])
    all_ids_nophoto = set(offers)
    no_photo = 0
    for oid in list(offers):
        o = offers[oid]
        o["pics"] = pics.get(o["pid"], [])[:10]
        if o["pics"]:
            stats["с фото"] += 1
        else:
            # Без фото Пром товар не примет: в фид не берём.
            if o["qty"] > 0:
                stats["выставлено"] -= 1
            del offers[oid]
            no_photo += 1
    print(f"Без фото, не попали в фид: {no_photo}")
    all_ids = set(offers) | all_ids_nophoto
    check_pics([o["pics"][0] for o in list(offers.values())[:: max(1, len(offers) // 20)]][:20])

    def top_of(cid):
        seen_ = set()
        while cid in cats and cats[cid][1] in cats and cid not in seen_:
            seen_.add(cid)
            cid = cats[cid][1]
        return cats.get(cid, ("", ""))[0]

    def path_of(cid):
        out, seen_ = [], set()
        while cid in cats and cid not in seen_:
            seen_.add(cid)
            out.append(cats[cid][0])
            cid = cats[cid][1]
        return out[::-1]

    removed = {}
    if ONLY_OE_PARTS:
        for oid in list(offers):
            o = offers[oid]
            if top_of(o["cat"]) in PARTS_TOPS and o["brand"].upper().strip() not in OE_BRANDS \
                    and not is_consumable(path_of(o["cat"]), o["name"]):
                removed[oid] = offers.pop(oid)
        print(f"Аналоговые запчасти и фильтры убраны: {len(removed)}")
        print("Расходники из «Запчастин» оставлены (щётки, лампы):",
              sum(1 for o in offers.values() if top_of(o["cat"]) in PARTS_TOPS
                  and o["brand"].upper().strip() not in OE_BRANDS))
    # Андрей 12.12: аккумуляторы +25% (конкуренты дешевле), остальное +MARKUP
    for o in offers.values():
        if o["cost"] > 0 and top_of(o["cat"]) == "Акумуляторні батареї":
            o["price"] = retail(o["cost"], o["rrp"], BATTERY_MARKUP)
    # Андрей 12.12: наценка по группам под рынок Прома (data/asg_markup.csv, сверка market_check)
    rules = load_markup_rules()
    if rules:
        hits = 0
        for o in offers.values():
            m = markup_for(rules, o["brand"], path_of(o["cat"]), o["cost"])
            if m is not None and o["cost"] > 0:
                o["price"] = retail(o["cost"], o["rrp"], max(m, MIN_GROUP_MARKUP))
                hits += 1
        print(f"Наценка по группам: правил {len(rules)}, применено к {hits} товарам")
    # Андрей 14.12: где заработок с продажи после комиссии Прома < 100 грн — не продаём (убираем из фида).
    # Убранные выпадают из all_ids, поэтому уже бывшие на Проме ниже станут «нет в наличии».
    low, rep = profit.drop_low(offers, lambda o: top_of(o["cat"]))
    all_ids -= low
    print("\n".join(rep))
    tops = {}
    for o in offers.values():
        t = top_of(o["cat"])
        tops[t] = tops.get(t, 0) + 1
    print("По группам:", sorted(tops.items(), key=lambda x: -x[1]))

    cheap = [oid for oid, o in offers.items() if o["price"] <= 0 or o["price"] < MIN_PRICE]  # без цены Пром не примет
    for oid in cheap:
        del offers[oid]
    filter_pics(offers)
    print(f"Дешевле {MIN_PRICE:.0f} грн, не попали в фид: {len(cheap)}")

    # Товары из прошлого фида, которых ASG больше не отдаёт: оставляем «нет в наличии».
    gone, kept = 0, {}
    if PREV and os.path.exists(PREV):
        try:
            for off in ET.parse(PREV).getroot().iter("offer"):
                oid = off.get("id", "")
                # Без фото такой товар на Пром не попадал, держать его в фиде незачем.
                # Только то, что ASG перестал отдавать совсем (не отсечённое ценой/фото): ставим «нет в наличии».
                if (oid.startswith(PREFIX) and oid not in all_ids and off.find("picture") is not None
                        and off.findtext("categoryId") != DEL_CAT):  # удалённые с Прома не возвращаем
                    for tag in ("name", "name_ua", "description", "description_ua", "keywords", "keywords_ua"):
                        el = off.find(tag)
                        if el is not None and el.text:
                            el.text = texts.nobox(el.text)
                            if tag in ("name", "description", "keywords"):
                                el.text = texts.to_ru(el.text)
                    kept[oid] = {"keep": off}
                    gone += 1
        except ET.ParseError:
            print("Прошлый фид не читается, пропускаю")

    # Потолок по лимиту Прома: пропавшие уже висят на Проме и занимают место, остальное — самые дорогие.
    room = max(MAX_OFFERS - len(kept), 0)
    if len(offers) > room:
        top = sorted(offers.items(), key=lambda x: -x[1]["price"])[:room]
        print(f"Лимит {MAX_OFFERS}: отрезано самых дешёвых {len(offers) - room}")
        offers = dict(top)
    stats["выставлено"] = sum(1 for o in offers.values() if o["qty"] > 0)
    stats["в фиде"] = len(offers) + len(kept)
    offers.update(kept)
    # Убранные запчасти: в группу «АСГ на видалення», без наличия — чтобы на Проме удалить разом.
    # Только те, что уже были загружены на Пром (иначе Пром создаст их заново).
    on_prom = set()
    lst = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "on_prom_ids.txt")
    if os.path.exists(lst):
        on_prom = set(open(lst, encoding="utf-8").read().split())
    removed = {k: v for k, v in removed.items() if k in on_prom}
    for oid, o in removed.items():
        o["qty"] = 0
        o["cat"] = DEL_CAT
        offers[oid] = o
    stats["на удаление"] = len(removed)
    write_yml(offers, cats)
    profit.mark_feed(OUT, low)
    print("Итог:", ", ".join(f"{k}: {v}" for k, v in stats.items()), f", пропало у ASG: {gone}")


def write_yml(offers, cats):
    now = datetime.now(timezone(timedelta(hours=2))).strftime("%Y-%m-%d %H:%M")
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(f'<?xml version="1.0" encoding="UTF-8"?>\n<yml_catalog date="{now}">\n<shop>\n')
        f.write("<name>Rovex Parts</name>\n<currencies><currency id=\"UAH\" rate=\"1\"/></currencies>\n<categories>\n")
        # Все группы ASG внутри одной главной группы «АСГ»: на Проме их легко найти и удалить разом.
        f.write(f'<category id="{ROOT_CAT}">АСГ</category>\n')
        f.write(f'<category id="{DEL_CAT}">АСГ на видалення</category>\n')
        for cid, (name, parent) in cats.items():
            pid_ = parent if parent and parent in cats else ROOT_CAT
            f.write(f'<category id="{escape(cid)}" parentId="{escape(pid_)}">{escape(name)}</category>\n')
        f.write("</categories>\n<offers>\n")
        for oid, o in offers.items():
            if "keep" in o:
                el = o["keep"]
                el.set("available", "false")
                if not any(pp.get("name") == "Код запчасти" for pp in el.findall("param")):
                    pc = ET.SubElement(el, "param", name="Код запчасти")
                    pc.text = (el.findtext("vendorCode") or "").replace(PREFIX, "", 1)
                    if el.findtext("vendor") and clean_brand(el.findtext("vendor")).upper() not in PROM_UNKNOWN:
                        pv = ET.SubElement(el, "param", name="Производитель")
                        pv.text = clean_brand(el.findtext("vendor"))
                if clean_brand(el.findtext("vendor") or "").upper() in PROM_UNKNOWN:
                    for pp in el.findall("param"):
                        if pp.get("name") in ("Код запчасти", "Производитель"):
                            el.remove(pp)
                q = el.find("quantity_in_stock")
                if q is not None:
                    q.text = "0"
                f.write(ET.tostring(el, encoding="unicode").strip() + "\n")
                continue
            avail = "true" if o["qty"] > 0 else "false"
            f.write(f'<offer id="{escape(oid)}" available="{avail}">\n')
            cat_name = cats.get(o["cat"], ("", ""))[0]
            top_id = o["cat"]
            while cats.get(top_id, ("", ""))[1] in cats:
                top_id = cats[top_id][1]
            top = cats.get(top_id, ("", ""))[0]
            o["name"], o["desc"] = texts.nobox(o["name"]), texts.nobox(o["desc"] or "")
            name_ua = texts.title("ua", o["name"], top)
            name_ru = texts.title("ru", texts.to_ru(o["name"]), top)

            f.write(f"<name>{escape(name_ru)}</name>\n<name_ua>{escape(name_ua)}</name_ua>\n")
            f.write(f"<price>{o['price']}</price>\n<currencyId>UAH</currencyId>\n")
            if o["cat"] in cats or o["cat"] == DEL_CAT:
                f.write(f"<categoryId>{escape(o['cat'])}</categoryId>\n")
            for u in o["pics"]:
                f.write(f"<picture>{escape(u)}</picture>\n")
            known = o["brand"] and o["brand"].upper() not in PROM_UNKNOWN
            if o["brand"]:  # бренд в карточке оставляем всегда (решение Андрея)
                f.write(f"<vendor>{escape(o['brand'])}</vendor>\n")
            f.write(f"<vendorCode>{escape(oid)}</vendorCode>\n")
            f.write(f"<quantity_in_stock>{o['qty']}</quantity_in_stock>\n")
            # Пром для автотоваров требует характеристики «Код запчасти» и «Производитель»
            if known:
                f.write(f'<param name="Код запчасти">{escape(o["article"])}</param>\n')
                f.write(f'<param name="Производитель">{escape(o["brand"])}</param>\n')
            args = (o["brand"], o["article"], cat_name, o["desc"])
            d_ru = texts.description("ru", name_ru, o["brand"], o["article"], texts.to_ru(cat_name), o["desc"], top)
            d_ua = texts.description("ua", name_ua, *args, top)
            f.write(f"<description><![CDATA[{d_ru.replace(']]>', '')}]]></description>\n")
            f.write(f"<description_ua><![CDATA[{d_ua.replace(']]>', '')}]]></description_ua>\n")
            f.write(f"<keywords>{escape(texts.keywords('ru', name_ru, o['brand'], o['article'], texts.to_ru(cat_name), texts.to_ru(o['desc']), top))}</keywords>\n")
            f.write(f"<keywords_ua>{escape(texts.keywords('ua', name_ua, *args, top))}</keywords_ua>\n")
            f.write("</offer>\n")
        f.write("</offers>\n</shop>\n</yml_catalog>\n")


if __name__ == "__main__":
    main()
