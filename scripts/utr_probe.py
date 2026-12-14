"""Пробная выгрузка Юник Трейд: что есть в прайсе по API (кол-во, бренды, категории, склады, фото).
Фид не делает. Пишет в папку из аргумента utr_probe.txt, utr_price.csv, utr_items.json
(там закупка — workflow публикует только в зашифрованном виде).
"""
import collections
import concurrent.futures as cf
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import utr_api as u  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"


def num(s):
    s = str(s or "").replace(">", "").replace("<", "").replace(" ", "").replace("\xa0", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def main():
    os.makedirs(OUT, exist_ok=True)
    L = []
    u.login()
    params = u.export_params()
    vis = {b.get("title", "").upper(): b for b in params.get("visibleBrands", [])}
    L.append(f"Брендов в справочнике UTR: {len(params.get('brands', []))}, видимых: {len(vis)}, "
             f"из них оригинальных (isOriginal): {sum(1 for b in vis.values() if b.get('isOriginal'))}")
    L.append("Категории прайса (id | название | кол-во):")
    for c in params.get("categories", []):
        L.append(f"  {c.get('id')} | {c.get('title')} | {c.get('quantity')}")

    try:
        t0 = time.time()
        head, rows = u.pricelist(in_stock=True)
        print(f"прайс: {len(rows)} строк за {time.time() - t0:.0f} с", flush=True)
    except SystemExit as e:
        L.append(f"\nПРАЙС НЕ ДАЛИ: {e}")
        st = u.call("/api/storages")
        L.append(f"Склады, доступные нам: {[(x.get('id'), x.get('name')) for x in st]}")
        for name in ("utr_probe.txt",):
            open(os.path.join(OUT, name), "w", encoding="utf-8").write("\n".join(L) + "\n")
        open(os.path.join(OUT, "utr_price.csv"), "w").write("")
        open(os.path.join(OUT, "utr_items.json"), "w").write("[]")
        print("Прайс по API не дали (403), сводка справочников сохранена")
        return
    L.append(f"\nКолонки прайса: {head}")
    L.append(f"Строк (только в наличии): {len(rows)}")
    with open(os.path.join(OUT, "utr_price.csv"), "w", encoding="utf-8") as f:
        f.write(";".join(head) + "\n")
        for r in rows:
            f.write(";".join(x.replace(";", ",") for x in r) + "\n")

    low = [h.lower() for h in head]

    def col(*keys):
        for i, h in enumerate(low):
            if any(k in h for k in keys):
                return i
        return None

    i_art = next((i for i, h in enumerate(low) if h.strip() == "артикул"), col("артикул"))
    i_brand, i_name, i_price = col("бренд"), col("найменування", "наименование"), col("ціна", "цена")
    stock_cols = [i for i, h in enumerate(low) if "обл" in h or "склад" in h or "київ" in h or "одес" in h]
    L.append(f"Колонки остатков: {[head[i] for i in stock_cols]}")
    for i in stock_cols:
        L.append(f"  {head[i]}: товаров с остатком {sum(1 for r in rows if i < len(r) and num(r[i]) > 0)}")
    i_od = next((i for i in stock_cols if "одес" in low[i]), None)

    by_brand = collections.Counter(r[i_brand].strip() for r in rows if i_brand is not None and i_brand < len(r))
    L.append(f"\nБрендов в прайсе: {len(by_brand)}")
    L.append("Бренд | позиций | из них в Одесской | оригинал? (isOriginal)")
    for b, n in by_brand.most_common():
        nod = sum(1 for r in rows if r[i_brand].strip() == b and i_od is not None and num(r[i_od]) > 0)
        L.append(f"  {b} | {n} | {nod} | {'да' if vis.get(b.upper(), {}).get('isOriginal') else ''}")

    # Категория каждого товара: пакетный поиск по артикулу+бренду (до 1000 за запрос)
    items = []
    keys = [(r[i_art].strip(), r[i_brand].strip()) for r in rows if r[i_art].strip()]
    skeys = random.Random(2).sample(keys, min(10000, len(keys)))  # выборка: поиск по всему прайсу слишком долгий
    L.append(f"Категории считаются по случайной выборке {len(skeys)} из {len(keys)}")
    for k in range(0, len(skeys), 1000):
        t1 = time.time()
        chunk = skeys[k:k + 1000]
        res = u.search_batch([{"oem": a, "brand": b} for a, b in chunk])
        if k == 0:
            L.append(f"\nСырой ответ поиска (начало): {json.dumps(res, ensure_ascii=False)[:1500]}")
        if isinstance(res, dict):
            res = res.get("details") or res.get("results") or list(res.values())
        for (a, b), x in zip(chunk, res if isinstance(res, list) else []):
            ds = x.get("details") if isinstance(x, dict) else x
            if isinstance(ds, dict):
                ds = list(ds.values())
            ds = [d for d in (ds or []) if isinstance(d, dict)]
            d = next((d for d in ds if str(d.get("article", "")).upper() == a.upper()), None) or (ds[0] if ds else None)
            items.append({"article": a, "brand": b, "d": d})
        print(f"поиск {k + len(chunk)}/{len(skeys)}: {time.time() - t1:.0f} с", flush=True)
    with open(os.path.join(OUT, "utr_items.json"), "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False)
    cats = collections.Counter(((it["d"] or {}).get("category") or {}).get("name", "—") for it in items)
    L.append(f"\nНайдено поиском: {sum(1 for it in items if it['d'])} из {len(items)}")
    L.append("Категория товара (по поиску) | позиций")
    for c, n in cats.most_common():
        L.append(f"  {c} | {n}")
    if items and items[0]["d"]:
        L.append(f"\nПример ответа поиска (ключи): {sorted(items[0]['d'].keys())}")

    # Фото: адрес по бренду+артикулу на cdn.utr.ua, проверка выборки
    sample = random.Random(1).sample(keys, min(600, len(keys)))
    with cf.ThreadPoolExecutor(16) as ex:
        ok = list(ex.map(lambda ab: u.head_ok(u.photo_url(ab[1], ab[0])), sample))
    L.append(f"\nФото pic01 по адресу cdn (выборка {len(sample)}): есть у {sum(ok)}")
    pb = collections.defaultdict(lambda: [0, 0])
    for (a, b), o in zip(sample, ok):
        pb[b][0] += 1
        pb[b][1] += o
    L.append("Бренд | в выборке | с фото")
    for b, (n, o) in sorted(pb.items(), key=lambda x: -x[1][0]):
        L.append(f"  {b} | {n} | {o}")

    with open(os.path.join(OUT, "utr_probe.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print(f"Готово: строк {len(rows)}, брендов {len(by_brand)}, фото в выборке {sum(ok)}/{len(sample)}")


if __name__ == "__main__":
    main()
