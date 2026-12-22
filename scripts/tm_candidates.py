"""Кандидаты Техномира для отбора под лимит Прома: ВСЕ товары, прошедшие правила (оригиналы + не-запчасти,
заработок ≥ 100 грн), а не только те, что влезли в фид. Фид и Пром не меняет.

Пишет out/tm_candidates.csv: id, марка, код, название, группа, цена, заработок после комиссии, шт., есть ли фото
(1/0 из кэша карточек, пусто — карточку ещё не запрашивали). Заработок раскрывает закупку, поэтому файл
публикуется только шифрованно (.github/workflows/tm_candidates.yml).

python scripts/tm_candidates.py out/ [tm_cards.json]
"""
import csv
import json
import os
import sys

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
CARDS = sys.argv[2] if len(sys.argv) > 2 else ""
sys.argv = sys.argv[:1]  # build_tm читает свои аргументы при импорте
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_tm as b  # noqa: E402
import profit  # noqa: E402
import tm_api as t  # noqa: E402
import tm_rules  # noqa: E402


def main():
    os.makedirs(OUT, exist_ok=True)
    items = t.stock()
    rate = {c.get("currency"): b.num(c.get("rate")) for c in t.currencies()}
    rate["UAH"] = 1.0
    orig = {(x.get("brand") or "").strip().upper() for x in t.brands() if b.num(x.get("isOriginal"))}
    rules = b.load_markup()
    cards = {}
    if CARDS and os.path.exists(CARDS):
        with open(CARDS, encoding="utf-8") as f:
            cards = json.load(f)
    best = {}
    for it in items:
        q = int(b.num(it.get("quantity")))
        br, code = (it.get("brand") or "").strip(), (it.get("code") or "").strip()
        desc = " ".join((it.get("descriptionRus") or "").split())
        grp = tm_rules.group_of(desc, br, orig or tm_rules.OEM_BRANDS)
        cost = b.num(it.get("price")) * (rate.get(it.get("currency") or "UAH") or 0)
        if q <= 0 or not grp or not code or cost <= 0:
            continue
        k = b.card_key(br, code)
        if k in best and best[k]["cost"] <= cost:
            continue
        best[k] = {"brand_tm": br, "code_raw": code, "name": desc, "group": grp, "cost": cost, "qty": q,
                   "price": b.retail(cost, b.markup_for(rules, grp, br, cost)), "key": k}
    offers, seen = {}, {}
    for o in best.values():  # тот же порядок, что в build_tm, чтобы совпали id
        offers[b.make_id(o["code_raw"], b.clean_brand(o["brand_tm"]), seen)] = o
    _, rep = profit.drop_low(offers)
    print("\n".join(rep))
    with open(os.path.join(OUT, "tm_candidates.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["id", "brand", "article", "name", "group", "price", "profit", "qty", "photo"])
        for oid, o in offers.items():
            c = cards.get(o["key"])
            w.writerow([oid, b.clean_brand(o["brand_tm"]), o["code_raw"], o["name"], o["group"], o["price"],
                        round(profit.profit(o["price"], o["cost"], profit.rate_of(oid))), o["qty"],
                        "" if c is None else int(bool(c.get("imgs")))])
    print(f"Кандидатов: {len(offers)}")


if __name__ == "__main__":
    main()
