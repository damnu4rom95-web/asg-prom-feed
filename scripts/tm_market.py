"""Техномир: пробная выгрузка склада, кандидаты в фид и сверка цен с Prom.ua.

1) Склад Техномира по API (getStockPrice), валюты, справочник брендов (isOriginal).
2) Отбор по tm_rules: не-запчасти от любого бренда + оригиналы.
3) Карточки (getProductInfo) для выборки: есть ли фото, украинские названия, свойства.
4) Выборка по группам → поиск «бренд артикул» на Проме, медиана цен конкурентов.
Пишет в OUT tm_market.txt и tm_market.csv (там закупка — публикуются только шифрованно).

python scripts/tm_market.py out [N_проверки]
"""
import collections
import csv
import json
import os
import random
import re
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_check as mc  # noqa: E402
import tm_api as t  # noqa: E402
import tm_rules  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
TOTAL = int(sys.argv[2]) if len(sys.argv) > 2 else 300


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def main():
    os.makedirs(OUT, exist_ok=True)
    L = []
    items = t.stock()
    cur = t.currencies()
    rate = {c.get("currency"): f(c.get("rate")) for c in cur}
    L.append(f"Валюты: {cur}")
    brands = t.brands()
    bid = {}
    orig = set()
    for b in brands:
        bid.setdefault((b.get("brand") or "").upper(), b.get("brandId"))
        if f(b.get("isOriginal")):
            orig.add((b.get("brand") or "").upper())
    L.append(f"Брендов в справочнике: {len(brands)}, оригинальных: {len(orig)}")
    L.append(f"Склад: {len(items)} строк, в наличии {sum(1 for i in items if f(i.get('quantity')) > 0)}")
    L.append("Валюты строк: " + str(collections.Counter(i.get("currency") for i in items)))
    L.append("Пример строк: ")
    for i in items[:15]:
        L.append("  " + json.dumps(i, ensure_ascii=False))
    ratio = [f(i.get("priceForRemote")) / f(i.get("price")) for i in items if f(i.get("price")) > 0 and f(i.get("priceForRemote")) > 0]
    if ratio:
        ratio.sort()
        L.append(f"priceForRemote/price: медиана {ratio[len(ratio) // 2]:.3f}, мин {ratio[0]:.3f}, макс {ratio[-1]:.3f}")
    L.append("Кол-во шт.: " + str(collections.Counter(min(int(f(i.get("quantity"))), 10) for i in items).most_common()))

    cand, other_words, brand_cnt = [], collections.Counter(), collections.Counter()
    for i in items:
        if f(i.get("quantity")) <= 0 or f(i.get("price")) <= 0:
            continue
        b = (i.get("brand") or "").strip()
        brand_cnt[b.upper()] += 1
        d = i.get("descriptionRus") or ""
        g = tm_rules.group_of(d, b)
        if g is None and b.upper() in orig:
            g = "Оригинальные запчасти"
        if g:
            cost = f(i.get("price")) * (rate.get(i.get("currency"), 1.0) if i.get("currency") != "UAH" else 1.0)
            cand.append({"brand": b, "code": i.get("code"), "name": d, "group": g, "qty": i.get("quantity"),
                         "cost": round(cost, 2), "remote": f(i.get("priceForRemote")), "cur": i.get("currency"),
                         "orig_flag": b.upper() in orig, "orig_list": b.upper() in tm_rules.OEM_BRANDS})
        else:
            other_words[" ".join(d.lower().split()[:2])] += 1
    L.append("\nБренды на складе (топ 80): " + ", ".join(f"{k} {v}" for k, v in brand_cnt.most_common(80)))
    L.append("Оригинальные по справочнику среди них: " + ", ".join(sorted(k for k in brand_cnt if k in orig)))
    L.append("Наш список OEM, но не оригинал в справочнике: " + ", ".join(sorted(k for k in brand_cnt if k in tm_rules.OEM_BRANDS and k not in orig)))
    gc = collections.Counter(c["group"] for c in cand)
    L.append(f"\nКандидатов: {len(cand)}; по группам: {dict(gc.most_common())}")
    L.append("Не взятые, начало названия (топ 150): " + "; ".join(f"{k} {v}" for k, v in other_words.most_common(150)))
    for g in gc:
        ex = [c for c in cand if c["group"] == g][:12]
        L.append(f"  {g}: " + " | ".join(f"{c['brand']} {c['name']}" for c in ex))

    # Карточки: фото и украинские названия
    random.seed(int(time.strftime("%Y%m%d")))
    sample = random.sample(cand, min(40, len(cand)))
    with_pic = 0
    L.append("\nКарточки getProductInfo (выборка 40):")
    for c in sample:
        b = bid.get(c["brand"].upper())
        info = t.product_info(c["code"], brand_id=b) if b else {"_error": "нет brandId"}
        imgs = [x.get("image") for x in (info.get("images") or []) if isinstance(x, dict)]
        with_pic += bool(imgs)
        L.append("  " + json.dumps({"brand": c["brand"], "code": c["code"], "ua": info.get("descriptionUa"),
                                    "imgs": imgs[:3], "props": (info.get("properties") or [])[:6],
                                    "err": info.get("_error")}, ensure_ascii=False))
        time.sleep(0.5)
    L.append(f"С фото: {with_pic} из {len(sample)}")
    with open(os.path.join(OUT, "tm_market.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")

    # Сверка с Промом
    by = collections.defaultdict(list)
    for c in cand:
        by[c["group"]].append(c)
    per = max(5, TOTAL // max(1, len(by)))
    pick = []
    for k in sorted(by):
        pick += random.sample(by[k], min(per, len(by[k])))
    random.shuffle(pick)
    pick = pick[:TOTAL]
    out, errs = [], 0
    for n, it in enumerate(pick, 1):
        q = f"{it['brand']} {it['code']}"
        try:
            page = mc.fetch(q)
            errs = 0
        except Exception as e:  # noqa: BLE001
            errs += 1
            print(f"[{n}] ошибка {e}")
            if errs >= 10:
                break
            time.sleep(10)
            continue
        a = mc.norm(it["code"])
        prices = sorted(p for nm, p, co, pr in mc.parse(page)
                        if p > 0 and a and a in mc.norm(nm) and not any(o in co.lower() for o in mc.OWN))
        med = statistics.median(prices) if prices else None
        out.append(dict(it, market_n=len(prices), market_min=prices[0] if prices else "",
                        market_median=round(med, 2) if med else "",
                        markup_room=round((med / it["cost"] - 1) * 100) if med and it["cost"] else ""))
        print(f"[{n}/{len(pick)}] конкурентов: {len(prices)}", flush=True)
        time.sleep(1.5)
    cols = ["group", "brand", "code", "name", "qty", "cost", "cur", "remote", "orig_flag", "market_n", "market_min",
            "market_median", "markup_room"]
    with open(os.path.join(OUT, "tm_market.csv"), "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    L.append("\nЗапас до медианы Прома, % над закупкой (группа | с ценой / проверено | медиана | всего в группе):")
    for k in sorted(by):
        v = sorted(r["markup_room"] for r in out if r["group"] == k and r["markup_room"] != "")
        L.append(f"  {k} | {len(v)}/{sum(1 for r in out if r['group'] == k)} | {v[len(v) // 2] if v else '—'} | {len(by[k])}")
    with open(os.path.join(OUT, "tm_market.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    print(f"Готово: кандидатов {len(cand)}, проверено {len(out)}")


if __name__ == "__main__":
    main()
