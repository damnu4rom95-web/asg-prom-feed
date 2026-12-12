"""Пробная выгрузка BM Parts: что есть в API, сколько товаров, склады, бренды, фото, скидка.
Фид не трогает. Пишет в папку из аргумента: bm_probe.txt (сводка) + сырые файлы.
В сырых файлах закупка, поэтому workflow публикует их только зашифрованно.
"""
import collections
import csv
import io
import json
import os
import sys
import traceback
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bm_api as bm  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
os.makedirs(OUT, exist_ok=True)
L = []


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s.split(":")[0], flush=True)  # репо публичный: в лог Actions только названия шагов
    L.append(s)


def save(name, obj):
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        if isinstance(obj, (bytes, bytearray)):
            f.write(obj.decode("utf-8", "replace"))
        elif isinstance(obj, str):
            f.write(obj)
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1)


def step(name, fn):
    try:
        return fn()
    except Exception as e:
        log(f"!! {name}: {e}")
        traceback.print_exc()
        return None


def num(x):
    try:
        return float(str(x).replace(",", ".").replace(" ", ""))
    except (TypeError, ValueError):
        return 0.0


def main():
    if not bm.TOKEN:
        sys.exit("Нет секрета BMPARTS_TOKEN")
    me = step("profile", lambda: bm.get("/profile/me"))
    save("profile.json", me or {})
    log("Профиль:", "ok" if me else "нет", "| авторизация:", "Bearer" if bm._auth[0].startswith("Bearer") else "как есть")

    wh = step("warehouses", lambda: bm.get("/company/warehouses")) or {}
    save("warehouses.json", wh)
    whs = wh.get("warehouses", []) if isinstance(wh, dict) else []
    log("Склады:", "; ".join(f"{w.get('name')} {w.get('uuid')}{' (основной)' if w.get('is_main') else ''}" for w in whs))

    cur = step("currencies", lambda: bm.get("/finance/currencies/list")) or {}
    save("currencies.json", cur)
    uah = ""
    for c in (cur.get("currencies") if isinstance(cur, dict) else cur) or []:
        if isinstance(c, dict) and any(str(v).upper() in ("UAH", "ГРН", "ГРН.") for v in c.values()):
            uah = c.get("uuid") or c.get("id") or ""
    log("Валюта UAH:", uah or "не нашёл", "| ответ:", json.dumps(cur, ensure_ascii=False)[:400])

    groups = step("groups", lambda: bm.get("/search/products/groups"))
    save("groups.json", groups or {})

    brands = step("brands", lambda: bm.get("/brands/list"))
    save("brands.json", brands or {})

    base = {"format": "json", "full_product_name": True, "show_node_uuid": True,
            "warehouses": [w["uuid"] for w in whs if w.get("uuid")]}
    if uah:
        base["currency"] = uah
    price = step("prices/list", lambda: bm.post("/prices/list", base, timeout=900)) or []
    save("price.json", price)
    nodisc = [] if os.environ.get("SKIP_NODISC") else step("prices/list no_discounts", lambda: bm.post("/prices/list", dict(base, no_discounts=True), timeout=900)) or []
    save("price_nodisc.json", nodisc)
    if not isinstance(price, list):
        log("Прайс не список:", str(price)[:300])
        price = []
    log("Товаров в прайсе (есть остаток хоть где-то):", len(price))
    if price:
        log("Пример строки:", json.dumps(price[0], ensure_ascii=False)[:600])

    # остатки по складам
    per_wh = collections.Counter()
    odesa = []
    for it in price:
        for s in it.get("in_stocks") or []:
            q = num(str(s.get("quantity", "0")).strip("<>+ "))
            if q > 0 or str(s.get("quantity", "")).strip() not in ("", "0"):
                per_wh[s.get("name")] += 1
    log("Товаров с остатком по складам:", dict(per_wh.most_common()))

    # скидка: моя цена / цена без скидки
    nd = {x.get("uuid"): num(x.get("price")) for x in nodisc if isinstance(x, dict)} if isinstance(nodisc, list) else {}
    ratios = []
    by_brand = collections.defaultdict(list)
    for it in price:
        p, b = num(it.get("price")), nd.get(it.get("uuid"), 0)
        if p > 0 and b > 0:
            ratios.append(1 - p / b)
            by_brand[it.get("brand")].append(1 - p / b)
    if ratios:
        ratios.sort()
        log(f"Скидка от цены без скидки: медиана {ratios[len(ratios)//2]:.1%}, мин {ratios[0]:.1%}, макс {ratios[-1]:.1%}, n={len(ratios)}")
    bc = collections.Counter(it.get("brand") for it in price)
    log("Брендов:", len(bc))
    log("Топ-60 брендов (товаров | медиана скидки):")
    for b, n in bc.most_common(60):
        r = sorted(by_brand.get(b, [0]))
        log(f"  {b}: {n} | {r[len(r)//2]:.0%}")

    # фото по всему каталогу
    ph = None if os.environ.get("SKIP_PHOTOS") else step("photos_link", lambda: bm.post("/lists/photos_link", {}, raw=True, timeout=900))
    if ph:
        txt = ph.decode("utf-8-sig", "replace")
        save("photos.csv", txt)
        rows = list(csv.reader(io.StringIO(txt)))
        log("Фото: строк", len(rows), "| первые:", rows[:3])
        with_photo = {r[0] for r in rows[1:] if r and len(r) >= 4 and r[3].strip()}
        log("Товаров прайса с фото:", sum(1 for it in price if it.get("uuid") in with_photo), "из", len(price))

    # карточки товаров и Prom-прайс одного бренда — посмотреть поля
    for it in price[:3]:
        u = it.get("uuid")
        d = step("product", lambda: bm.get(f"/product/{u}?oe=full&warehouses=all"))
        save(f"product_{u}.json", d or {})
        if d:
            log("Поля карточки:", list((d.get("product") or {}).keys()))
    # путь категории для каждого узла: одна карточка на узел
    first = {}
    for it in price:
        first.setdefault(it.get("node"), it.get("uuid"))
    paths = {}
    for node, u in first.items():
        d = step("node", lambda: bm.get(f"/product/{u}?output_field=all", timeout=60))
        paths[node] = ((d or {}).get("product") or {}).get("nodes") or ""
    save("nodes.json", paths)
    log("Узлов категорий:", len(paths), "| без пути:", sum(1 for v in paths.values() if not v))
    tops = collections.Counter()
    for it in price:
        tops[(paths.get(it.get("node")) or "?").split("/")[0]] += 1
    log("Верхние категории:", dict(tops.most_common()))
    if bc:
        top = "BMW" if "BMW" in bc else bc.most_common(1)[0][0]
        pr = step("prom", lambda: bm.post("/prices/prom/" + urllib.parse.quote(top), {}, raw=True, timeout=600))
        if pr:
            t = pr.decode("utf-8-sig", "replace")
            save("prom_sample.csv", t)
            rows = list(csv.reader(io.StringIO(t)))
            log(f"Prom-прайс бренда {top}: строк {len(rows)} | колонки: {rows[0] if rows else ''}")

    save("bm_probe.txt", "\n".join(L) + "\n")


if __name__ == "__main__":
    main()
