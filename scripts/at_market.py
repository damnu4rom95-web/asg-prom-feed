"""Сверка цен Автотехникса с ценами конкурентов на Prom.ua (только с GitHub-раннеров!).
Берёт at_cost.csv из сборки (build_at.py с AT_COST_CSV), ищет на Проме «бренд артикул»,
медиана чужих цен с этим артикулом в названии. Пишет at_market.csv и at_market.txt
(по группам: рынок/закупка, РРЦ/закупка, наша цена/рынок). В выходе закупка — только зашифрованно.

python scripts/at_market.py out/at_cost.csv out [N]
"""
import collections
import csv
import os
import random
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_check as mc  # noqa: E402


def main():
    src, outdir = sys.argv[1], sys.argv[2]
    total = int(sys.argv[3]) if len(sys.argv) > 3 else 500
    os.makedirs(outdir, exist_ok=True)
    with open(src, encoding="utf-8") as f:
        items = list(csv.DictReader(f, delimiter=";"))
    for it in items:
        it["cost"] = float(it["закупка"])
        it["rrp"] = float(it["РРЦ"] or 0)
        it["our"] = float(it["наша цена"])
    key = lambda it: (it["группа"], it["бренд"] if it["группа"] == "Оригинальные запчасти" else "")  # noqa: E731
    by = collections.defaultdict(list)
    for it in items:
        by[key(it)].append(it)
    random.seed(20261213)
    per = max(8, total // max(1, len(by)))
    pick = []
    for k in sorted(by):
        pick += random.sample(by[k], min(len(by[k]), per))
    rows, blocked = [], 0
    for i, it in enumerate(pick, 1):
        q = f"{it['бренд']} {it['артикул']}".strip()
        try:
            page = mc.fetch(q)
        except Exception as e:  # noqa: BLE001
            print(f"[{i}] ошибка {e}")
            blocked += 1
            if blocked >= 10:
                break
            time.sleep(10)
            continue
        blocked = 0
        found = mc.parse(page)
        a = mc.norm(it["артикул"])
        prices = sorted(p for n, p, c, pres in found
                        if p > 0 and a and len(a) >= 3 and a in mc.norm(n) and not any(o in c.lower() for o in mc.OWN))
        med = statistics.median(prices) if prices else None
        rows.append({**it, "market_n": len(prices), "market_min": prices[0] if prices else "",
                     "market_median": round(med, 2) if med else "",
                     "ratio": round(med / it["cost"], 3) if med and it["cost"] else ""})
        print(f"[{i}/{len(pick)}] найдено {len(found)}, с артикулом {len(prices)}")
        time.sleep(1.5)
    cols = ["id", "группа", "бренд", "артикул", "название", "cost", "rrp", "our", "market_n", "market_min", "market_median", "ratio"]
    with open(os.path.join(outdir, "at_market.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    cnt = collections.Counter(key(it) for it in items)
    lines = [f"Товаров в фиде: {len(items)}; проверено {len(rows)}; с ценой рынка {sum(1 for r in rows if r['ratio'])}",
             "Группа | бренд | в фиде | с рынком | рынок/закупка 25%/мед/75% | мин.рынок/закупка мед | РРЦ/закупка мед | наша/рынок мед"]
    agg, amin, arrp, aour = (collections.defaultdict(list) for _ in range(4))
    for it in items:
        if it["rrp"]:
            arrp[key(it)].append(it["rrp"] / it["cost"])
    for r in rows:
        if r["ratio"]:
            k = key(r)
            agg[k].append(r["ratio"])
            amin[k].append(r["market_min"] / r["cost"])
            aour[k].append(r["our"] / r["market_median"])
    for k in sorted(cnt):
        v = sorted(agg.get(k, []))
        rr = statistics.median(arrp[k]) if arrp.get(k) else 0
        if v:
            lines.append(f"{k[0]} | {k[1]} | {cnt[k]} | {len(v)} | {v[len(v)//4]:.2f}/{statistics.median(v):.2f}/{v[3*len(v)//4]:.2f}"
                         f" | {statistics.median(amin[k]):.2f} | {rr:.2f} | {statistics.median(aour[k]):.2f}")
        else:
            lines.append(f"{k[0]} | {k[1]} | {cnt[k]} | 0 | — | — | {rr:.2f} | —")
    with open(os.path.join(outdir, "at_market.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
