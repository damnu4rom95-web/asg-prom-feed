"""Есть ли фото у кандидатов Техномира, карточки которых ещё не запрашивались (photo пусто в tm_candidates.csv).
Пишет CSV «id;photo» (1/0, пусто — API не ответил), без цен.

python scripts/tm_candidates_photo.py tm_candidates.csv photos.csv
"""
import csv
import os
import sys
from concurrent.futures import ThreadPoolExecutor

SRC, DST = sys.argv[1:3]
sys.argv = sys.argv[:1]  # build_tm читает свои аргументы при импорте
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_tm as b  # noqa: E402
import tm_api as t  # noqa: E402


def main():
    bid = {}
    for x in t.brands():
        bid.setdefault(b.clean_brand((x.get("brand") or "").strip()).upper(), x.get("brandId"))
    with open(SRC, encoding="utf-8") as f:
        todo = [r for r in csv.DictReader(f, delimiter=";") if r["photo"] == ""]

    def one(r):
        i = bid.get(r["brand"].upper())
        c = b.fetch_card(i, r["article"]) if i else None
        return r["id"], "" if c is None else int(bool(c["imgs"]))

    with ThreadPoolExecutor(6) as ex, open(DST, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["id", "photo"])
        res = list(ex.map(one, todo))
        w.writerows(res)
    print(f"Проверено {len(res)}, с фото {sum(p == 1 for _, p in res)}, без ответа {sum(p == '' for _, p in res)}")


if __name__ == "__main__":
    main()
