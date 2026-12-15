"""Сверка цен фида ASG с ценами конкурентов на Prom.ua.

Берёт случайную выборку товаров из фида (по каждой категории), ищет на Проме
«бренд + артикул», оставляет только чужие предложения с этим артикулом в названии
и считает медиану цены. Закупка оценивается как цена фида / наценка (её и так
В отчёт идут только публичные данные: наша цена из фида и цены конкурентов на Проме.

python scripts/market_check.py prom.yml out/  [N_всего] [k/N]
N_всего = 0 — все товары фида; k/N — взять только каждую N-ю позицию, начиная с k (для параллельных джобов).
"""
import csv
import html
import json
import os
import random
import re
import statistics
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

OWN = ("rovex",)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def norm(s):
    return re.sub(r"[^0-9a-zа-яіїєґ]", "", (s or "").lower())


def fetch(q):
    url = "https://prom.ua/ua/search?" + urllib.parse.urlencode({"search_term": q})
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "uk,ru;q=0.8"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def parse(page):
    """Список (название, цена, продавец). Prom кладёт данные выдачи в JSON внутри страницы."""
    out = []
    for m in re.finditer(r"window\.ApolloCacheState\s*=\s*(\{.*?\});?\s*</script>", page, re.S):
        try:
            data = json.loads(m.group(1))
        except Exception:
            continue
        companies = {}
        for d in _walk(data):
            if d.get("__typename") == "Company" and d.get("id") is not None:
                companies[f"Company:{d['id']}"] = d.get("name") or ""
        for d in _walk(data):
            if d.get("__typename") != "Product":
                continue
            name = d.get("name") or d.get("nameForCatalog") or ""
            price = d.get("price") or d.get("discountedPrice")
            try:
                price = float(str(price).replace(",", ".").replace(" ", ""))
            except Exception:
                continue
            comp = d.get("company")
            cname = ""
            if isinstance(comp, dict):
                cname = comp.get("name") or companies.get(comp.get("__ref", ""), "")
            presence = str(d.get("presence") or d.get("presenceTitle") or "")
            out.append((name, price, cname, presence))
    if out:
        return out
    # Запасной разбор по разметке карточек
    for card in re.split(r'data-qaid="product_block"', page)[1:]:
        nm = re.search(r'data-qaid="product_name"[^>]*>(.*?)<', card, re.S)
        pr = re.search(r'data-qaid="product_price"[^>]*data-qaprice="([\d.,]+)"', card) or \
            re.search(r'data-qaid="product_price"[^>]*>\s*<span[^>]*>([\d\s.,]+)<', card)
        co = re.search(r'data-qaid="company_name"[^>]*>(.*?)<', card, re.S)
        if nm and pr:
            try:
                price = float(pr.group(1).replace(" ", "").replace("\xa0", "").replace(",", "."))
            except ValueError:
                continue
            out.append((html.unescape(nm.group(1)).strip(), price,
                        html.unescape(co.group(1)).strip() if co else "", ""))
    return out


def load_feed(path):
    root = ET.parse(path).getroot()
    cats = {c.get("id"): (c.text or "", c.get("parentId")) for c in root.iter("category")}
    items = []
    for off in root.iter("offer"):
        if off.get("available") != "true":
            continue
        params = {p.get("name"): (p.text or "") for p in off.findall("param")}
        cat = off.findtext("categoryId") or ""
        cname, parent = cats.get(cat, ("", None))
        top = cats.get(parent, ("", None))[0] if parent else ""
        price = float(off.findtext("price") or 0)
        art = params.get("Код запчасти") or re.sub(r"^[A-Z]+-", "", off.get("id") or "")
        items.append({
            "id": off.get("id"), "name": off.findtext("name") or "", "brand": off.findtext("vendor") or "",
            "article": art, "cat": cname, "top": top, "price": price,
        })
    return items


def sample(items, total):
    by = {}
    for it in items:
        by.setdefault((it["top"], it["cat"]), []).append(it)
    random.seed(int(time.strftime("%Y%m")))
    per = max(2, total // max(1, len(by)))
    pick = []
    for k in sorted(by):
        grp = by[k]
        pick += random.sample(grp, min(len(grp), per))
    random.shuffle(pick)
    return pick[:total]


def main():
    feed, outdir = sys.argv[1], sys.argv[2]
    total = int(sys.argv[3]) if len(sys.argv) > 3 else 400
    os.makedirs(outdir, exist_ok=True)
    items = load_feed(feed)
    if total > 0:
        items = sample(items, total)
    if len(sys.argv) > 4:
        k, n = (int(x) for x in sys.argv[4].split("/"))
        items = sorted(items, key=lambda it: it["id"])[k::n]
    rows, debug_saved, blocked, empty = [], False, 0, 0
    for i, it in enumerate(items, 1):
        q = f"{it['brand']} {it['article']}".strip()
        try:
            page = fetch(q)
        except Exception as e:
            print(f"[{i}] {q}: ошибка {e}")
            blocked += 1
            if blocked >= 10:
                print("Слишком много ошибок подряд, стоп")
                break
            time.sleep(10)
            continue
        blocked = 0
        found = parse(page)
        empty = 0 if found else empty + 1
        if empty >= 25:
            print("25 пустых выдач подряд — похоже на блок Прома, стоп")
            break
        if not found and not debug_saved:
            with open(os.path.join(outdir, "debug_page.html"), "w", encoding="utf-8") as f:
                f.write(page)
            debug_saved = True
        a = norm(it["article"])
        hits = [(p, c) for n, p, c, pres in found
                if p > 0 and a and a in norm(n) and not any(o in c.lower() for o in OWN)]
        prices = sorted(p for p, c in hits)
        med = statistics.median(prices) if prices else None
        rows.append({**it, "market_n": len(prices), "market_min": prices[0] if prices else "",
                     "market_median": round(med, 2) if med else "",
                     "our_vs_market_%": round((it["price"] / med - 1) * 100) if med else "",
                     "market_sellers": len({c for p, c in hits}),
                     "parsed_total": len(found)})
        print(f"[{i}/{len(items)}] {q}: найдено {len(found)}, с артикулом {len(prices)}, медиана {med}")
        time.sleep(1.5)
    cols = ["id", "brand", "article", "top", "cat", "name", "price", "market_n", "market_min",
            "market_median", "our_vs_market_%", "market_sellers", "parsed_total"]
    with open(os.path.join(outdir, "asg_market.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    ok = [r for r in rows if r["market_median"]]
    print(f"Итого: проверено {len(rows)}, с ценами рынка {len(ok)}")


if __name__ == "__main__":
    main()
