"""Поиск запчасти по номеру сразу у всех поставщиков — по живому наличию и «под заказ» (API, не фиды).

python scripts/part_search.py out "102748500A, OC90"

Пишет out/search.json (все найденные предложения) и out/search.xlsx (таблица для Андрея).
Там закупочные цены — workflow шифрует перед публикацией.

Сроки:
- Техномир: срок и дата из их API (deliveryTime, дни до их склада в Одессе) + вероятность поставки.
- UTR: Одеса — сегодня; другие города — 1–3 дн (оценка, переброс между складами); «Під замовлення (2-4 дні)» — как написано.
- BM Parts: Одеса — сегодня; «на інших складах» — 1–3 дн (оценка); «очікується» — без срока.
- Автотехнікс: Одеса — сегодня; другие склады — 1–3 дн (оценка).
- ASG: склад Одеса — сегодня; «Склад 8» (+) — 1–3 дн (оценка), количество не сообщают.
- Vesna Auto: Одеса — сегодня; другие склады — по дате прихода из их API. Цены в евро, курс в vesna_api.py.
- Ромакс: в их выгрузке только то, что в наличии, срок 1–2 дн (оценка).
"""
import datetime
import gzip
import hashlib
import json
import os
import re
import sys
import time
import traceback
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(__file__))

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
QUERY = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("Q", "")
os.makedirs(OUT, exist_ok=True)
UA = "Mozilla/5.0 (X11; Linux x86_64) RovexSearch/1.0"
EST = "1–3 (оценка)"


def norm(s):
    return re.sub(r"[^0-9A-ZА-ЯІЇЄ]", "", str(s or "").upper())


def variants(q):
    """Как номер может быть записан у поставщиков: как ввели, без разделителей, Tesla-формат 1027485-00-A."""
    v = [q.strip()]
    n = norm(q)
    if n and n not in v:
        v.append(n)
    m = re.fullmatch(r"(\d{7})(\d{2})([A-Z])", n)
    if m:
        v.append(f"{m[1]}-{m[2]}-{m[3]}")
    return v


def num(x):
    try:
        return float(str(x).replace(",", ".").replace(" ", "").replace(">", "").replace("<", ""))
    except (TypeError, ValueError):
        return 0.0


def qty_txt(x):
    s = str(x if x is not None else "").strip()
    return "" if s in ("-", "0", "0.0") else s


def offer(**kw):
    base = dict(supplier="", brand="", article="", name="", price=None, qty="", where="", days="", date="",
                chance="", exact=True, note="")
    base.update(kw)
    return base


# ---------------- поставщики ----------------

def s_asg(q):
    api = "https://api-online.asg.ua/api"
    lg, pw, salt = (os.environ.get(k, "").strip() for k in ("ASG_LOGIN", "ASG_PASSWORD", "ASG_SALT"))
    if not (lg and pw and salt):
        raise RuntimeError("нет секретов ASG")
    hdr = {"Content-Type": "application/json", "Accept": "application/json",
           "X-ASG-Header": hashlib.sha256((lg + salt + pw).encode()).hexdigest(), "User-Agent": UA}

    def call(path, body):
        req = urllib.request.Request(api + path, json.dumps(body).encode(), hdr, method="POST")
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)

    if "Authorization" not in s_asg.__dict__:
        t = call("/auth/login", {"login": lg, "password": pw})
        tok = t.get("access_token") or t.get("token") or (t.get("data") or {}).get("access_token") or ""
        s_asg.Authorization = tok
    hdr["Authorization"] = "Bearer " + s_asg.Authorization
    seen, res = set(), []
    for v in variants(q):
        for key in ("articles", "tecdoc_articles"):
            d = call("/prices", {"filter": {key: [v]}})
            for it in ((d.get("data") or {}).get("items") or []):
                if it.get("id") in seen:
                    continue
                seen.add(it.get("id"))
                price = num(it.get("price_currency_980"))
                od = int(num(it.get("count_warehouse_6")))
                common = dict(supplier="ASG", brand=it.get("brand", ""), article=it.get("article", ""),
                              name=re.sub(r"\s+", " ", it.get("name", "")), price=price,
                              exact=norm(it.get("article")) == norm(q) or norm(it.get("tecdoc_article")) == norm(q))
                if od > 0:
                    res.append(offer(**common, qty=str(od), where="Одеса", days="0"))
                s8 = str(it.get("count_warehouse_118811") or "").strip()
                if s8 and s8 not in ("-", "0"):
                    res.append(offer(**common, qty=s8 if s8 != "+" else "есть", where="ASG Склад 8 (под заказ)", days=EST))
                if od <= 0 and (not s8 or s8 in ("-", "0")):
                    res.append(offer(**common, qty="0", where="нет в наличии"))
    return res


def s_utr(q):
    import utr_api
    if not utr_api.TOKEN:
        utr_api.login()
    seen, res = set(), []
    for v in variants(q):
        try:
            d = utr_api.call("/api/search/" + urllib.parse.quote(v, safe=""))
        except SystemExit as e:
            if "404" in str(e):
                continue
            raise
        for it in (d or {}).get("details") or []:
            if it.get("id") in seen:
                continue
            seen.add(it.get("id"))
            common = dict(supplier="UTR", brand=it.get("displayBrand") or (it.get("brand") or {}).get("name", ""),
                          article=it.get("article", ""), name=it.get("title", ""),
                          price=num((it.get("yourPriceUAH") or {}).get("amount")),
                          exact=norm(it.get("article")) == norm(q))
            rem = it.get("remains") or []
            if not rem:
                res.append(offer(**common, qty="0", where="нет в наличии"))
            for r in rem:
                name = (r.get("storage") or {}).get("name", "")
                m = re.search(r"(\d+)\s*-\s*(\d+)\s*дн", name)
                if m:
                    days = f"{m[1]}–{m[2]}"
                elif (r.get("storage") or {}).get("id") == 5 or "Одес" in name:
                    days = "0"
                else:
                    days = EST
                res.append(offer(**common, qty=str(r.get("remain", "")), where=name, days=days))
    return res


def s_tm(q):
    import tm_api
    res, seen = [], set()

    def add(items, analog_of=None):
        for it in items or []:
            key = (it.get("productId"))
            if key in seen:
                continue
            seen.add(key)
            common = dict(supplier="Техномир", brand=it.get("brand", ""), article=it.get("code", ""),
                          name=it.get("descriptionRus") or it.get("descriptionUa") or "",
                          exact=norm(it.get("code")) == norm(q))
            rests = it.get("rests") or []
            if not rests:
                res.append(offer(**common, qty="0", where="нет предложений"))
            for r in rests:
                qn = r.get("quantity")
                qtxt = (f">{qn}" if r.get("quantityType") == "MORE" else str(qn)) if qn is not None else ""
                res.append(offer(**common, price=num(r.get("price")), qty=qtxt,
                                 where=f"{r.get('priceLogo', '')} ({r.get('country', '')})",
                                 days=str(r.get("deliveryTime", "")), date=str(r.get("deliveryDate", ""))[:16],
                                 chance=f"{r.get('deliveryPercent')}%" if r.get("deliveryPercent") is not None else "",
                                 note=("возврат можно" if r.get("isReturn") else "без возврата")
                                 + (f", кратно {r['multiplicity']}" if (r.get("multiplicity") or 1) > 1 else "")))

    brands = []
    for v in variants(q):
        try:
            items = tm_api.call("/price/search", timeout=120, code=v, currency="UAH")
        except SystemExit as e:
            if "404" in str(e) or "not found" in str(e).lower():
                continue
            raise
        add(items)
        brands += [(it.get("brandId"), it.get("code")) for it in items or [] if it.get("brandId")]
    # аналоги (кроссы) — по каждому найденному бренду
    for bid, code in list(dict.fromkeys(brands))[:5]:
        try:
            add(tm_api.call("/price/search", timeout=120, code=code, brandId=bid, isShowAnalogs=1, currency="UAH"))
        except SystemExit as e:
            print("TM аналоги:", str(e)[:200])
    return res


def s_bm(q):
    import bm_api
    res, seen = [], set()
    for v in variants(q):
        d = bm_api.get("/search/products?q=" + urllib.parse.quote(v, safe=""))
        prods = (d or {}).get("products") or {}
        if isinstance(prods, list):
            prods = {str(i): p for i, p in enumerate(prods)}
        for uid, p in prods.items():
            if uid in seen:
                continue
            seen.add(uid)
            common = dict(supplier="BM Parts", brand=p.get("brand", ""), article=p.get("article", ""),
                          name=p.get("name", ""), price=num(p.get("price")),
                          exact=norm(p.get("article")) == norm(q))
            got = False
            for s in p.get("in_stocks") or []:
                if qty_txt(s.get("quantity")):
                    got = True
                    res.append(offer(**common, qty=qty_txt(s.get("quantity")), where=s.get("name", ""),
                                     days="0" if "Одес" in (s.get("name") or "") else EST))
            o = p.get("in_others") or {}
            if qty_txt(o.get("quantity")):
                got = True
                res.append(offer(**common, qty=qty_txt(o.get("quantity")), where="BM: на інших складах", days=EST))
            w = p.get("in_waiting") or {}
            if qty_txt(w.get("quantity")):
                got = True
                res.append(offer(**common, qty=qty_txt(w.get("quantity")), where="BM: очікується", days="?"))
            if not got:
                res.append(offer(**common, qty="0", where="нет в наличии"))
    return res


def s_at(q):
    import at_api
    if not at_api._token[0]:
        at_api.login()
    res, seen = [], set()
    for v in variants(q):
        d = at_api.call("/items/search", json.dumps(v).encode(), tries=2)
        for it in (d or {}).get("items") or [] if isinstance(d, dict) else []:
            if it.get("itemNo") in seen:
                continue
            seen.add(it.get("itemNo"))
            no = it.get("itemNo", "")
            art = no.split(" ", 1)[1] if " " in no else no
            common = dict(supplier="Автотехнікс", brand=it.get("brand", ""), article=art,
                          name=it.get("description", ""), price=num(it.get("price")),
                          exact=norm(art) == norm(q) or (norm(it.get("sCode")) == norm(q) and
                                                          norm(it.get("sBrand")) == norm(it.get("brand"))),
                          note=f"РРЦ {it.get('retail')}" if it.get("retail") else "")
            try:
                st = json.loads(it.get("stock") or "{}").get("Stock") or []
            except ValueError:
                st = []
            got = False
            for s in st:
                if num(s.get("Q")) > 0 or str(s.get("Q", "")).startswith(">"):
                    got = True
                    res.append(offer(**common, qty=str(s.get("Q")), where=s.get("L", ""),
                                     days="0" if "Одес" in s.get("L", "") else EST))
            if not got:
                res.append(offer(**common, qty="0", where="нет в наличии"))
    return res


_romax = []


def s_romax(q):
    url = os.environ.get("ROMAX_XML_URL", "").strip()
    if not url:
        raise RuntimeError("нет ROMAX_XML_URL")
    if not _romax:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=300) as r:
            b = r.read()
        if b[:2] == b"\x1f\x8b":
            b = gzip.decompress(b)
        for o in ET.fromstring(b).iter("offer"):
            f = {c.tag: (c.text or "") for c in o}
            _romax.append(f)
    nq = norm(q)
    res = []
    for f in _romax:
        codes = [f.get("vendorCode", ""), f.get("article", ""), f.get("barcode", "")]
        if not any(c and norm(c) == nq for c in codes) and (len(nq) < 6 or nq not in norm(f.get("name", ""))):
            continue
        res.append(offer(supplier="Ромакс", brand=f.get("vendor", ""), article=f.get("vendorCode", ""),
                         name=f.get("name", ""), price=num(f.get("price")),
                         qty=f.get("quantity_in_stock") or f.get("stock_quantity") or "есть",
                         where="Ромакс", days="1–2 (оценка)", exact=any(c and norm(c) == nq for c in codes)))
    return res


def vesna_days(delivery):
    """Дней до прихода по дате из API; нет даты — оценка."""
    d = str((delivery or {}).get("delivery_date") or "")[:10]
    try:
        t = datetime.date.fromisoformat(d)
    except ValueError:
        return EST
    return str(max(0, (t - datetime.datetime.now(ZoneInfo("Europe/Kyiv")).date()).days))


def s_vesna(q):
    import vesna_api
    res, seen = [], set()
    for v in variants(q):
        # search-by-cross отдаёт только заменители, сам искомый артикул — отдельным запросом
        for it in vesna_api.search(v, cross=False) + vesna_api.search(v):
            key = (it.get("sku"), it.get("brand"), it.get("article"))
            if key in seen:
                continue
            seen.add(key)
            eur = num(it.get("price"))
            mult = it.get("min_order_quantity") or 1
            common = dict(supplier="Vesna Auto", brand=it.get("brand", ""), article=it.get("article", ""),
                          name=it.get("name", ""), price=round(eur * vesna_api.EUR_RATE, 2) if eur else None,
                          exact=norm(it.get("article")) == norm(q),
                          note=f"{eur} € × {vesna_api.EUR_RATE:g}" + (f", кратно {mult}" if mult > 1 else ""))
            got = False
            for b in it.get("balance") or []:
                if not qty_txt(b.get("quantity")):
                    continue
                got = True
                dl = b.get("delivery") or {}
                res.append(offer(**common, qty=qty_txt(b.get("quantity")), where=b.get("name", ""),
                                 days="0" if "Одес" in (b.get("name") or "") else vesna_days(dl),
                                 date=str(dl.get("delivery_date") or "")[:16].replace("T", " ")))
            if not got:
                res.append(offer(**common, qty="0", where="нет в наличии"))
    return res


SUPPLIERS = [("ASG", s_asg), ("UTR", s_utr), ("Техномир", s_tm), ("BM Parts", s_bm), ("Автотехнікс", s_at),
             ("Ромакс", s_romax), ("Vesna Auto", s_vesna)]

# Поставщики, которых не опрашивать (например, сайт лежит и каждый запрос ждёт таймаута)
SKIP = {x.strip() for x in os.environ.get("SKIP", "").split(",") if x.strip()}


def in_stock(o):
    q = str(o["qty"]).strip()
    return bool(q) and q not in ("0",) and o["where"] not in ("нет в наличии", "нет предложений")


def days_key(o):
    m = re.match(r"\d+", str(o["days"]))
    return int(m.group(0)) if m else 99


def main():
    queries = [x.strip() for x in re.split(r"[,;\n]+", QUERY) if x.strip()]
    if not queries:
        sys.exit("Нет номера: передайте номер(а) через запятую")
    result = {"time": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "queries": []}
    for q in queries:
        offers, status = [], {}
        for name, fn in SUPPLIERS:
            if name in SKIP:
                status[name] = "пропущен"
                continue
            t0 = time.time()
            try:
                got = fn(q)
                offers += got
                status[name] = f"ок, {len(got)} строк, {time.time() - t0:.0f} c"
            except BaseException as e:  # noqa: BLE001 — один поставщик не должен ломать весь поиск
                status[name] = "ошибка: " + str(e)[:200]
                traceback.print_exc()
        offers.sort(key=lambda o: (not o["exact"], not in_stock(o), o["price"] is None, o["price"] or 0, days_key(o)))
        result["queries"].append({"q": q, "status": status, "offers": offers})
        print(q, status)
    with open(os.path.join(OUT, "search.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
