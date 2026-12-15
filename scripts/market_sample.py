"""Выборка из общего фида для сверки с Промом: N товаров на поставщика (0 = все).

python scripts/market_sample.py all.yml part.yml N
Поставщик = префикс id товара (ASG-, BM-, TM-…). Выборка случайная, но одинаковая в течение месяца.
"""
import random
import sys
import time
import xml.etree.ElementTree as ET


def main():
    src, dst, per = sys.argv[1], sys.argv[2], int(sys.argv[3])
    tree = ET.parse(src)
    offers = tree.getroot().find(".//offers")
    by = {}
    for off in list(offers):
        if off.get("available") == "true":
            by.setdefault((off.get("id") or "").split("-")[0], []).append(off)
    random.seed(int(time.strftime("%Y%m")))
    keep = set()
    for sup, lst in sorted(by.items()):
        pick = lst if per <= 0 or len(lst) <= per else random.sample(lst, per)
        keep.update(id(o) for o in pick)
        print(f"{sup}: {len(pick)} из {len(lst)}")
    for off in list(offers):
        if id(off) not in keep:
            offers.remove(off)
    tree.write(dst, encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    main()
