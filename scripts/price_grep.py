"""Поиск по СЛОВАМ в полных прайсах поставщиков (а не в наших фидах): весь ассортимент, что есть в наличии.

python scripts/price_grep.py out "re:ламп|bulb"
python scripts/price_grep.py out "re[Автотехнікс,UTR]:ламп|bulb"   — только эти поставщики

Для каждого поставщика скачивает прайс целиком и оставляет строки, где регулярное выражение нашлось
в названии или категории. Пишет out/search.json. Цены закупочные — workflow шифрует перед публикацией.
Остатки по складам: {склад: кол-во}. mult — кратность заказа, если поставщик её сообщает.
"""
import csv
import gzip
import io
import json
import os
import re
import sys
import time
import traceback
import urllib.request
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
OUT, QUERY = sys.argv[1], sys.argv[2]
BM_ODESA = "931B005056BAA48611F16332D6930614"
BM_UAH = "A358000C2947F7AE11E23F5617780B16"
_m = re.match(r"re(?:\[([^\]]*)\])?:(.*)", QUERY.strip(), re.S)
ONLY = {x.strip() for x in (_m[1] or "").split(",") if x.strip()} if _m else set()
RX = re.compile(_m[2] if _m else QUERY.strip(), re.I)


def row(supplier, brand, article, name, price, stock, cat="", **kw):
    return dict(supplier=supplier, brand=str(brand or "").strip(), article=str(article or "").strip(),
                name=re.sub(r"\s+", " ", str(name or "")).strip(), price=price, cat=cat,
                stock={k: str(v) for k, v in stock.items() if str(v or "").strip() not in ("", "0", "-", "0.0")}, **kw)


def fnum(x):
    try:
        return float(str(x).replace(",", ".").replace(" ", "").replace("\xa0", ""))
    except ValueError:
        return 0.0


def g_asg():
    sys.argv = ["build_feed.py"]
    import build_feed as b
    b.TOKEN = b.find_token(b.call("/auth/login", {"login": b.LOGIN, "password": b.PASSWORD}))
    cats = {str(c.get("id")): c for c in b.find_list(b.call("/categories")) or []}

    def path(cid):
        out, n = [], 0
        while cid in cats and n < 9:
            out.append(str(cats[cid].get("name") or cats[cid].get("title") or ""))
            cid, n = str(cats[cid].get("parent_id") or ""), n + 1
        return "/".join(reversed(out))

    items, _ = b.fetch_prices()
    for it in items:
        p = path(str(it.get("category_id") or "")) or str(it.get("category") or "")
        yield row("ASG", it.get("brand"), it.get("article"), it.get("name"), fnum(it.get("price_currency_980")),
                  {"Одеса": it.get("count_warehouse_6"), "Склад 8": it.get("count_warehouse_118811")}, p,
                  desc=str(it.get("description") or "")[:400])


def g_utr():
    import utr_api as u
    u.login()
    head, rows = u.pricelist(in_stock=True)
    ix = {h: i for i, h in enumerate(head)}
    base = {"Артикул", "Найменування", "Бренд", "Ціна", "Валюта"}
    for r in rows:
        if len(r) < len(head):
            continue
        yield row("UTR", r[ix["Бренд"]], r[ix["Артикул"]], r[ix["Найменування"]], fnum(r[ix["Ціна"]]),
                  {h: r[i] for h, i in ix.items() if h not in base and re.search(r"обл|київ|склад|одес", h, re.I)},
                  currency=r[ix["Валюта"]] if "Валюта" in ix else "",
                  extra={h: r[i] for h, i in ix.items() if h not in base and not re.search(r"обл|київ|склад|одес", h, re.I)})


def g_tm():
    import tm_api as t
    rate = {}
    for c in t.currencies():
        rate[c.get("currency")] = fnum(c.get("rate"))
    rate["UAH"] = 1.0
    print("Курсы Техномира:", rate)
    for it in t.stock():
        yield row("Техномир", it.get("brand"), it.get("codePrinted") or it.get("code"), it.get("descriptionRus"),
                  round(fnum(it.get("price")) * rate.get(it.get("currency") or "UAH", 0), 2),
                  {"Одеса": it.get("quantity")}, currency=it.get("currency"), mult=it.get("multiplicity"))


def g_bm():
    import bm_api as bm
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "bm_nodes.json"),
              encoding="utf-8") as f:
        nodes = json.load(f)
    wh = bm.get("/company/warehouses")
    # ответ — список или словарь с вложенным списком складов: собираем все uuid
    ids, todo = [], [wh]
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            if isinstance(x.get("uuid"), str) and x["uuid"] not in ids:
                ids.append(x["uuid"])
            todo += list(x.values())
        elif isinstance(x, list):
            todo += x
    print("Складов BM:", len(ids))
    if BM_ODESA not in ids:
        ids.append(BM_ODESA)
    items = bm.post("/prices/list", {"format": "json", "currency": BM_UAH, "warehouses": ids,
                                     "show_node_uuid": True, "full_product_name": True}, timeout=900)
    for it in items:
        yield row("BM Parts", it.get("brand"), it.get("article"), it.get("name"), fnum(it.get("price")),
                  {s.get("name") or s.get("uuid"): s.get("quantity") for s in it.get("in_stocks") or []},
                  nodes.get(it.get("node"), ""), mult=it.get("multiplicity"))


def g_at():
    import at_api as at
    import at_rules
    at.login()
    raw = at.price("csv3").decode("utf-8-sig", "replace")
    known = {"Brand", "ItemNo", "Name", "Price", "CatItemNo", "SalesOrderMultiple"}
    # В прайсе названия вида «Автолампа 21W» без цоколя: характеристики берём из групп каталога, которые знает at_rules
    crit = {}
    for leaf, root, path in at_rules.leaves(at.call("/content/Catalog?tree=true&active=true")):
        if at_rules.group_of_leaf(leaf, root) != "Автолампы":
            continue
        for it in at.call("/items/ByTreeId", json.dumps(leaf).encode(), timeout=300) or []:
            crit[it.get("itemNo")] = f"{it.get('description') or ''} | {it.get('criteriaLine') or ''}"
    print("Характеристики Автотехникс:", len(crit))
    n = 0
    for r in csv.DictReader(io.StringIO(raw), delimiter=";"):
        if not n:
            print("Колонки Автотехникс:", list(r))
        n += 1
        yield row("Автотехнікс", r.get("Brand"), r.get("CatItemNo") or r.get("ItemNo"), r.get("Name"), fnum(r.get("Price")),
                  {k: v for k, v in r.items() if k and k not in known and re.search(r"[А-ЯІЇЄа-яіїє]", k)},
                  mult=r.get("SalesOrderMultiple"), itemNo=r.get("ItemNo"),
                  desc=crit.get(r.get("ItemNo"), ""))


def g_romax():
    req = urllib.request.Request(os.environ["ROMAX_XML_URL"].strip(), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=300) as r:
        b = r.read()
    if b[:2] == b"\x1f\x8b":
        b = gzip.decompress(b)
    root = ET.fromstring(b)
    cats = {c.get("id"): c.text or "" for c in root.iter("category")}
    for o in root.iter("offer"):
        f = {c.tag: (c.text or "") for c in o}
        yield row("Ромакс", f.get("vendor"), f.get("vendorCode"), f.get("name"), fnum(f.get("price")),
                  {"Ромакс": f.get("quantity_in_stock") or f.get("stock_quantity") or "есть"}, cats.get(f.get("categoryId"), ""))


def main():
    os.makedirs(OUT, exist_ok=True)
    rows, status = [], {}
    for name, fn in (("ASG", g_asg), ("UTR", g_utr), ("Техномир", g_tm), ("BM Parts", g_bm), ("Автотехнікс", g_at),
                     ("Ромакс", g_romax)):
        if ONLY and name not in ONLY:
            continue
        t0, total, got = time.time(), 0, []
        try:
            for r in fn():
                total += 1
                if r["stock"] and (RX.search(r["name"]) or RX.search(r["cat"])):
                    got.append(r)
            status[name] = f"ок, в прайсе {total}, подошло {len(got)}, {time.time() - t0:.0f} c"
        except BaseException as e:  # noqa: BLE001 — один поставщик не должен ломать весь поиск
            status[name] = f"ошибка после {total} строк: {str(e)[:200]}"
            traceback.print_exc()
        rows += got
        print(name, status[name], flush=True)
    with open(os.path.join(OUT, "search.json"), "w", encoding="utf-8") as f:
        json.dump({"time": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "status": status, "rows": rows}, f,
                  ensure_ascii=False)


if __name__ == "__main__":
    main()
