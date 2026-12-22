"""Из tm_candidates.csv делает маленький YML для market_check.py: только товары, которых нет в текущем фиде
и у которых фото есть или ещё не проверялось. Заработок и закупка сюда не попадают.

python scripts/tm_candidates_yml.py tm_candidates.csv tm.yml out.yml
"""
import csv
import re
import sys
from xml.sax.saxutils import escape, quoteattr


def main():
    src, feed, dst = sys.argv[1:4]
    with open(feed, encoding="utf-8") as f:
        have = set(re.findall(r'<offer id="([^"]+)" available="true"', f.read()))
    n = 0
    with open(src, encoding="utf-8") as f, open(dst, "w", encoding="utf-8") as o:
        o.write('<yml_catalog><shop><categories><category id="1">Техномир</category></categories><offers>\n')
        for r in csv.DictReader(f, delimiter=";"):
            if r["id"] in have or r["photo"] == "0":
                continue
            n += 1
            o.write(f'<offer id={quoteattr(r["id"])} available="true"><name>{escape(r["name"])}</name>'
                    f'<vendor>{escape(r["brand"])}</vendor><price>{r["price"]}</price><categoryId>1</categoryId>'
                    f'<param name="Код запчасти">{escape(r["article"])}</param></offer>\n')
        o.write("</offers></shop></yml_catalog>\n")
    print(f"На сверку: {n}")


if __name__ == "__main__":
    main()
