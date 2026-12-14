"""Юник Трейд: кандидаты в фид (Одесса, не-запчасти + оригиналы) и сверка цен с Prom.ua.

1) Прайс по API, только товары с остатком в Одесской обл.
2) Категория каждого товара через пакетный поиск (кэш категорий — в публичный utr_categories.csv, без цен).
3) Отбор: категории масел/химии/аксессуаров/инструмента/ламп и т.п. от любого бренда + оригинальные бренды.
4) Выборка по категориям → поиск «бренд артикул» на Проме, медиана цен конкурентов.
Пишет в OUT: utr_categories.csv (публичный), utr_market.csv и utr_market.txt (с закупкой — только шифрованно).

python scripts/utr_market.py out [N_проверки] [старый_кэш_категорий.csv]
"""
import collections
import csv
import os
import random
import re
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_check as mc  # noqa: E402
import utr_api as u  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
TOTAL = int(sys.argv[2]) if len(sys.argv) > 2 else 400
CACHE = sys.argv[3] if len(sys.argv) > 3 else ""

# Категории UTR (поле category.name), которые берём от любого бренда. Остальное — запчасти (только оригиналы).
KEEP = ["олив", "рідин", "мастил", "антифриз", "atf", "pcmo", "hdmo", " тм", "2t/4t", "присад", "очищув", "клеї",
        "герметик", "аксесуар", "лампи", "акб", "щітка склоочисника", "головки торцеві", "ключі", "викрутки", "біти",
        "трещітки", "інструмент", "інстурмент", "обладнання", "витратні", "фарб", "догляд", "салонна", "кузовна",
        "клінінг", "світлодіодні ліхтарі", "ліхтарі", "робота з", "ароматиз", "автохім", "автокосм", "домкрат",
        "манометр", "буксир", "троси буксир", "щітки склоочисника", "дистильована", "adblue", "фреон"]
SKIP = ["фільтр", "насос", "радіатор", "ремкомплект", "р-к", "прокладка", "ліхтар задній", "фара", "компресор кондиц",
        "муфта", "датчик"]


def keep_cat(c):
    c = " " + (c or "").lower()
    return any(k in c for k in KEEP) and not any(k in c for k in SKIP)


def qty(s):
    m = re.findall(r"\d+", s or "")
    return int(m[0]) if m else 0


def main():
    os.makedirs(OUT, exist_ok=True)
    u.login()
    params = u.export_params()
    orig = {b.get("title", "").upper() for b in params.get("visibleBrands", []) if b.get("isOriginal")}
    head, rows = u.pricelist(in_stock=True)
    i_utr, i_art, i_name, i_brand = head.index("Артикул UTR"), head.index("Артикул"), head.index("Найменування"), head.index("Бренд")
    i_price, i_od = head.index("Ціна"), head.index("Одеська обл.")
    od = [r for r in rows if len(r) > i_od and qty(r[i_od]) > 0]
    print(f"Прайс: {len(rows)}, с остатком в Одесской обл.: {len(od)}", flush=True)

    cats = {}
    if CACHE and os.path.exists(CACHE):
        for r in csv.reader(open(CACHE, encoding="utf-8"), delimiter=";"):
            if len(r) >= 3:
                cats[(r[0], r[1])] = r[2]
    todo = [(r[i_art].strip(), r[i_brand].strip()) for r in od if (r[i_art].strip(), r[i_brand].strip()) not in cats]
    for k in range(0, len(todo), 1000):
        chunk = todo[k:k + 1000]
        res = u.search_batch([{"oem": a, "brand": b} for a, b in chunk])
        for (a, b), x in zip(chunk, res if isinstance(res, list) else []):
            ds = x.get("details") if isinstance(x, dict) else None
            ds = [d for d in (ds or []) if isinstance(d, dict)]
            d = next((d for d in ds if str(d.get("article", "")).upper() == a.upper()), None) or (ds[0] if ds else None)
            cats[(a, b)] = ((d or {}).get("category") or {}).get("name", "") if d else ""
        print(f"категории: {min(k + 1000, len(todo))}/{len(todo)}", flush=True)
    with open(os.path.join(OUT, "utr_categories.csv"), "w", encoding="utf-8") as f:
        for (a, b), c in sorted(cats.items()):
            f.write(f"{a};{b};{c}\n")

    L = []
    allc = collections.Counter(cats.get((r[i_art].strip(), r[i_brand].strip()), "") for r in od)
    L.append("Все категории товаров в Одессе (категория | позиций | берём?):")
    for c, n in allc.most_common():
        L.append(f"  {c or '—'} | {n} | {'да' if keep_cat(c) else ''}")
    cand = []
    for r in od:
        a, b = r[i_art].strip(), r[i_brand].strip()
        c = cats.get((a, b), "")
        if keep_cat(c) or b.upper() in orig:
            cand.append({"utr": r[i_utr], "article": a, "brand": b, "name": r[i_name].strip(), "cat": c or "—",
                         "orig": b.upper() in orig, "cost": mc_num(r[i_price]), "qty": r[i_od]})
    L.append(f"\nКандидатов в фид: {len(cand)} (оригиналов {sum(1 for c in cand if c['orig'])})")

    # Сверка с Промом: выборка по категориям
    by = collections.defaultdict(list)
    for c in cand:
        by["Оригінал" if c["orig"] else c["cat"]].append(c)
    random.seed(int(time.strftime("%Y%m%d")))
    per = max(3, TOTAL // max(1, len(by)))
    pick = []
    for k in sorted(by):
        pick += random.sample(by[k], min(per, len(by[k])))
    random.shuffle(pick)
    pick = pick[:TOTAL]
    out, errs = [], 0
    for n, it in enumerate(pick, 1):
        q = f"{it['brand']} {it['article']}"
        try:
            page = mc.fetch(q)
            errs = 0
        except Exception as e:
            errs += 1
            print(f"[{n}] ошибка {e}")
            if errs >= 10:
                break
            time.sleep(10)
            continue
        a = mc.norm(it["article"])
        prices = sorted(p for nm, p, co, pr in mc.parse(page)
                        if p > 0 and a and a in mc.norm(nm) and not any(o in co.lower() for o in mc.OWN))
        med = statistics.median(prices) if prices else None
        it2 = dict(it, market_n=len(prices), market_min=prices[0] if prices else "",
                   market_median=round(med, 2) if med else "",
                   markup_room=round((med / it["cost"] - 1) * 100) if med and it["cost"] else "")
        out.append(it2)
        print(f"[{n}/{len(pick)}] найдено конкурентов: {len(prices)}", flush=True)
        time.sleep(1.5)
    cols = ["utr", "brand", "article", "cat", "orig", "name", "qty", "cost", "market_n", "market_min", "market_median",
            "markup_room"]
    with open(os.path.join(OUT, "utr_market.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    g = collections.defaultdict(list)
    for r in out:
        if r["markup_room"] != "":
            g["Оригінал" if r["orig"] else r["cat"]].append(r["markup_room"])
    L.append("\nЗапас до медианы Прома, % над закупкой (группа | с ценой рынка / проверено | медиана запаса):")
    for k in sorted(by):
        v = sorted(g.get(k, []))
        L.append(f"  {k} | {len(v)}/{sum(1 for r in out if ('Оригінал' if r['orig'] else r['cat']) == k)} | "
                 f"{v[len(v) // 2] if v else '—'} | всего в группе {len(by[k])}")
    with open(os.path.join(OUT, "utr_market.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print(f"Готово: кандидатов {len(cand)}, проверено на Проме {len(out)}")


def mc_num(s):
    try:
        return float(str(s).replace(",", ".").replace(" ", ""))
    except ValueError:
        return 0.0


if __name__ == "__main__":
    main()
