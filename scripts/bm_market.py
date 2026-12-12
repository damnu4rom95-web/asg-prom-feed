"""Сверка закупки BM Parts (склад Одеса, товары по bm_rules) с ценами конкурентов на Prom.ua.
Ищет на Проме «бренд артикул», берёт чужие предложения с этим артикулом в названии, медиану цены.
Пишет bm_market.csv (по товарам) и bm_market.txt (по группам/брендам: рынок / закупка).
В выходе закупка — workflow публикует только зашифрованно.

python scripts/bm_market.py out [N]
"""
import collections
import csv
import json
import os
import random
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bm_api as bm  # noqa: E402
import bm_rules  # noqa: E402
import market_check as mc  # noqa: E402

ODESA = "931B005056BAA48611F16332D6930614"
UAH = "A358000C2947F7AE11E23F5617780B16"
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")


def qty(it, wh):
    for s in it.get("in_stocks") or []:
        if s.get("uuid") == wh:
            v = str(s.get("quantity", "0")).strip()
            if v.startswith(">"):
                return 99
            try:
                return float(v)
            except ValueError:
                return 0
    return 0


def node_paths(items):
    with open(os.path.join(DATA, "bm_nodes.json"), encoding="utf-8") as f:
        paths = json.load(f)
    for it in items:
        n = it.get("node")
        if n and n not in paths:
            try:
                d = bm.get(f"/product/{it['uuid']}", timeout=60)
                paths[n] = (d.get("product") or {}).get("nodes") or ""
            except Exception as e:
                print("узел", e)
                paths[n] = ""
    return paths


def load():
    items = bm.post("/prices/list", {"format": "json", "currency": UAH, "warehouses": [ODESA],
                                     "show_node_uuid": True, "full_product_name": True}, timeout=900)
    paths = node_paths(items)
    out = []
    for it in items:
        if qty(it, ODESA) <= 0:
            continue
        path = paths.get(it.get("node"), "")
        g = bm_rules.group_of(path, it.get("brand"))
        if g:
            out.append({"uuid": it["uuid"], "brand": it.get("brand") or "", "article": it.get("article") or "",
                        "name": it.get("name") or "", "group": g, "path": path, "cost": float(it.get("price") or 0)})
    return out


def main():
    outdir = sys.argv[1] if len(sys.argv) > 1 else "out"
    total = int(sys.argv[2]) if len(sys.argv) > 2 else 600
    os.makedirs(outdir, exist_ok=True)
    items = load()
    print("Кандидатов:", len(items))
    by = collections.defaultdict(list)
    for it in items:
        key = (it["group"], it["brand"] if it["group"] == "Оригинальные запчасти" else "")
        by[key].append(it)
    random.seed(20261212)
    per = max(8, total // max(1, len(by)))
    pick = []
    for k in sorted(by):
        pick += random.sample(by[k], min(len(by[k]), per))
    rows, blocked = [], 0
    for i, it in enumerate(pick, 1):
        q = f"{it['brand']} {it['article']}".strip()
        try:
            page = mc.fetch(q)
        except Exception as e:
            print(f"[{i}] ошибка {e}")
            blocked += 1
            if blocked >= 10:
                break
            time.sleep(10)
            continue
        blocked = 0
        found = mc.parse(page)
        a = mc.norm(it["article"])
        prices = sorted(p for n, p, c, pres in found
                        if p > 0 and a and len(a) >= 3 and a in mc.norm(n) and not any(o in c.lower() for o in mc.OWN))
        med = statistics.median(prices) if prices else None
        rows.append({**it, "market_n": len(prices), "market_min": prices[0] if prices else "",
                     "market_median": round(med, 2) if med else "",
                     "ratio": round(med / it["cost"], 3) if med and it["cost"] else ""})
        print(f"[{i}/{len(pick)}] найдено {len(found)}, с артикулом {len(prices)}")
        time.sleep(1.5)
    cols = ["uuid", "group", "brand", "article", "name", "cost", "market_n", "market_min", "market_median", "ratio", "path"]
    with open(os.path.join(outdir, "bm_market.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    lines = [f"Кандидатов (Одеса): {len(items)}; проверено {len(rows)}; с ценой рынка {sum(1 for r in rows if r['ratio'])}",
             "Группа | бренд | товаров в фиде | проверено с рынком | рынок/закупка: 25% / медиана / 75% | мин.рынок/закупка медиана"]
    cnt = collections.Counter((it["group"], it["brand"] if it["group"] == "Оригинальные запчасти" else "") for it in items)
    agg = collections.defaultdict(list)
    aggmin = collections.defaultdict(list)
    for r in rows:
        if r["ratio"]:
            k = (r["group"], r["brand"] if r["group"] == "Оригинальные запчасти" else "")
            agg[k].append(r["ratio"])
            aggmin[k].append(r["market_min"] / r["cost"])
    for k in sorted(cnt):
        v = sorted(agg.get(k, []))
        m = sorted(aggmin.get(k, []))
        if v:
            lines.append(f"{k[0]} | {k[1]} | {cnt[k]} | {len(v)} | {v[len(v)//4]:.2f} / {statistics.median(v):.2f} / "
                         f"{v[3*len(v)//4]:.2f} | {statistics.median(m):.2f}")
        else:
            lines.append(f"{k[0]} | {k[1]} | {cnt[k]} | 0 | — | —")
    with open(os.path.join(outdir, "bm_market.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("Готово")


if __name__ == "__main__":
    main()
