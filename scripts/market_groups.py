"""Сводка сверки с Промом по группам: python scripts/market_groups.py market_all.csv > market_groups.csv

Наша закупка в открытом фиде не видна, поэтому оценивается как цена / (1 + наценка по текущим правилам
data/*_markup.csv). Колонки: n — товаров, with_mkt — с ценой рынка, med_diff% — медиана «мы против рынка»,
cheaper% — доля, где мы дешевле рынка больше чем на 5%, pricier15% — дороже больше чем на 15%,
cur_m — текущая наценка (медиана), impl_m — наценка, при которой цена была бы на 3% ниже медианы рынка.
Только публичные цены, закупок в файле нет. Romax продаётся по РРЦ — наценки нет.
"""
import collections
import csv
import os
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_at  # noqa: E402
import build_bm  # noqa: E402
import build_feed  # noqa: E402
import build_tm  # noqa: E402
import build_utr  # noqa: E402
import build_vesna  # noqa: E402

RULES = {"ASG": build_feed.load_markup_rules(), "BM": build_bm.load_markup(), "AT": build_at.load_markup(),
         "TM": build_tm.load_markup(), "UTR": build_utr.load_markup(),
         "VA": build_vesna.load_markup()}


def markup(sup, r, cost):
    brand, cat, top = (r["brand"] or "").upper(), r["cat"], r["top"]
    if sup == "ASG":
        m = build_feed.markup_for(RULES["ASG"], brand, [top, cat], cost)
        if m is None:
            m = build_feed.BATTERY_MARKUP if top == "Акумуляторні батареї" else build_feed.MARKUP
        return max(m, build_feed.MIN_GROUP_MARKUP)
    if sup == "BM":
        return build_bm.markup_for(RULES["BM"], cat, brand, cost)
    if sup == "AT":
        return build_at.markup_for(RULES["AT"], cat, brand, cost)
    if sup == "VA":
        return build_vesna.markup_for(RULES["VA"], cat, brand, cost)
    if sup == "UTR":
        return build_utr.markup_for(RULES["UTR"], cat, brand)
    if sup == "TM":
        grp = "Оригинальные запчасти" if top == "Оригинальные запчасти" else cat
        return build_tm.markup_for(RULES["TM"], grp, brand, cost)
    return None


def est(sup, r, price):
    """Наценка и закупка, согласованные друг с другом (пороги «от закупки»)."""
    m = markup(sup, r, price / 1.4)
    if m is None:
        return None, None
    for _ in range(4):
        cost = price / (1 + m / 100)
        m2 = markup(sup, r, cost)
        if m2 == m:
            break
        m = m2
    return m, price / (1 + m / 100)


def main():
    rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8-sig"), delimiter=";"))
    agg = collections.defaultdict(list)
    for r in rows:
        sup = r["id"].split("-")[0]
        price = float(r["price"])
        med = float(r["market_median"]) if r["market_median"] else None
        m, cost = est(sup, r, price)
        key = (sup, r["top"] if sup == "ROMAX" else r["cat"])
        if sup == "TM" and r["top"] == "Оригинальные запчасти":
            band = "<500" if cost < 500 else "500-2000" if cost < 2000 else ">2000"
            key = (sup, f"{r['cat']} {band}")
        agg[key].append((price, med, m, cost))
    w = csv.writer(sys.stdout, delimiter=";")
    w.writerow(["sup", "group", "n", "with_mkt", "med_diff%", "cheaper%", "pricier15%", "cur_m", "impl_m"])
    for k in sorted(agg):
        lst = agg[k]
        wm = [x for x in lst if x[1]]
        if not wm:
            w.writerow([*k, len(lst), 0, "", "", "", "", ""])
            continue
        d = [x[0] / x[1] - 1 for x in wm]
        has_m = wm[0][2] is not None
        impl = [0.97 * x[1] / x[3] - 1 for x in wm] if has_m else []
        w.writerow([*k, len(lst), len(wm), round(st.median(d) * 100),
                    round(sum(v < -0.05 for v in d) / len(d) * 100), round(sum(v > 0.15 for v in d) / len(d) * 100),
                    round(st.median(x[2] for x in wm)) if has_m else "РРЦ",
                    round(st.median(impl) * 100) if impl else ""])


if __name__ == "__main__":
    main()
