"""Отчёт для Андрея: скидка ASG от РРЦ (1 − закупка/РРЦ) по брендам и группам и список позиций со скидкой от 30%.
Фид ASG не трогает. Берёт тот же прайс по API, что и build_feed.py (секреты ASG_LOGIN, ASG_PASSWORD, ASG_SALT).
Пишет в папку из аргумента: asg_margin.txt (сводка) и asg_rrp30.csv (позиции со скидкой ≥ 30%).
"""
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_feed as bf  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
MIN_DISCOUNT = 0.30


def main():
    if not (bf.LOGIN and bf.PASSWORD and bf.SALT):
        sys.exit("Не заданы секреты ASG")
    bf.TOKEN = bf.find_token(bf.call("/auth/login", {"login": bf.LOGIN, "password": bf.PASSWORD}))
    cats = {}
    for c in bf.find_list(bf.call("/categories")) or []:
        cid = str(bf.pick(c, "id", "category_id", default=""))
        if cid:
            cats[cid] = (str(bf.pick(c, "name", "title", default=cid)), str(bf.pick(c, "parent_id", "parentId", default="") or ""))

    def top_of(cid):
        seen = set()
        while cid in cats and cats[cid][1] in cats and cid not in seen:
            seen.add(cid)
            cid = cats[cid][1]
        return cats.get(cid, ("", ""))[0]

    items, titles = bf.fetch_prices()
    stock_fields, cost_field, rrp_field = bf.map_fields(items, titles)
    lines = []
    # Какие колонки цен есть у ASG и во сколько раз они больше закупки: чтобы было видно, где РРЦ
    price_keys = sorted(k for k in items[0] if k.startswith("price"))
    lines.append("Колонки цен ASG (название | во сколько раз больше закупки, медиана):")
    for k in price_keys:
        rs = sorted(bf.num(it.get(k)) / bf.num(it.get(cost_field)) for it in items
                    if bf.num(it.get(cost_field)) > 0 and bf.num(it.get(k)) > 0)
        med = f"{rs[len(rs) // 2]:.2f}" if rs else "—"
        lines.append(f"  {k} «{titles.get(k, '')}» | {med}")
    if not rrp_field:
        # Нет колонки с «РРЦ/МРЦ» в названии: берём самую высокую цену, которая выше закупки (обычно базовая/роздрібна)
        best = None
        for k in price_keys:
            if k == cost_field:
                continue
            rs = sorted(bf.num(it.get(k)) / bf.num(it.get(cost_field)) for it in items
                        if bf.num(it.get(cost_field)) > 0 and bf.num(it.get(k)) > 0)
            if rs and rs[len(rs) // 2] > 1.01 and (best is None or rs[len(rs) // 2] > best[1]):
                best = (k, rs[len(rs) // 2])
        rrp_field = best[0] if best else ""
        lines.append(f"Колонки «РРЦ» нет, за РРЦ взята: {rrp_field} «{titles.get(rrp_field, '')}»")
    else:
        lines.append(f"РРЦ: {rrp_field} «{titles.get(rrp_field, '')}»")
    lines.append(f"Закупка: {cost_field} «{titles.get(cost_field, '')}»")
    if not rrp_field:
        lines.append("РРЦ в прайсе ASG не найдена")
        write(lines, [])
        return

    # МРЦ у ASG есть только у части товаров (в основном масла); у остальных за РРЦ берём «Базову ціну» ASG
    base_field = next((k for k in price_keys if "базов" in str(titles.get(k, "")).lower()), "")
    lines.append(f"Где МРЦ нет, за РРЦ берётся: {base_field} «{titles.get(base_field, '')}»")
    rows = []
    for it in items:
        cost, rrp = bf.num(it.get(cost_field)), bf.num(it.get(rrp_field))
        src = "МРЦ"
        if rrp <= 0 and base_field:
            rrp, src = bf.num(it.get(base_field)), "Базова"
        if cost <= 0 or rrp <= 0:
            continue
        qty = int(sum(bf.num(str(it.get(k)).replace(">", "").replace("<", "")) for k in stock_fields))
        cat = str(bf.pick(it, "category_id", "categoryId", "category", default=""))
        rows.append({
            "d": 1 - cost / rrp, "rrp": rrp, "cost": cost, "qty": qty,
            "brand": bf.clean_brand(str(bf.pick(it, "brand", "producer", "manufacturer", "vendor", default=""))) or "Без бренду",
            "article": str(bf.pick(it, "article", "articul", "code", "sku", default="")).strip(),
            "name": str(bf.pick(it, "name", "title", "product_name", default="")).strip(),
            "top": top_of(cat), "cat": cats.get(cat, ("", ""))[0], "src": src,
        })
    good = [r for r in rows if r["d"] >= MIN_DISCOUNT]
    lines += ["", f"Позиций с закупкой и РРЦ: {len(rows)}, из них в наличии в Одессе: {sum(1 for r in rows if r['qty'] > 0)}",
              f"РРЦ из МРЦ: {sum(1 for r in rows if r['src'] == 'МРЦ')}, из Базовой цены: {sum(1 for r in rows if r['src'] != 'МРЦ')}",
              f"Скидка от РРЦ ≥30%: {len(good)} (в наличии в Одессе: {sum(1 for r in good if r['qty'] > 0)}), "
              f"≥25%: {sum(1 for r in rows if r['d'] >= 0.25)}",
              f"Из ≥30%: РРЦ от 500 грн {sum(1 for r in good if r['rrp'] >= 500)}, от 1000 грн {sum(1 for r in good if r['rrp'] >= 1000)}", ""]

    def table(title, key):
        g = {}
        for r in rows:
            g.setdefault(r[key], []).append(r)
        lines.append(f"== {title}: позиций | средняя скидка | медиана | ≥30% шт. | ≥30% и в наличии | ≥30% и РРЦ≥1000 ==")
        for k, v in sorted(g.items(), key=lambda x: -sum(1 for r in x[1] if r["d"] >= MIN_DISCOUNT)):
            ds = sorted(r["d"] for r in v)
            n30 = sum(1 for d in ds if d >= MIN_DISCOUNT)
            if n30 == 0 and len(v) < 50:
                continue
            lines.append(f"{k} | {len(v)} | {sum(ds) / len(ds):.0%} | {ds[len(ds) // 2]:.0%} | {n30} | "
                         f"{sum(1 for r in v if r['d'] >= MIN_DISCOUNT and r['qty'] > 0)} | "
                         f"{sum(1 for r in v if r['d'] >= MIN_DISCOUNT and r['rrp'] >= 1000)}")
        lines.append("")
    table("Главные группы", "top")
    table("Бренды", "brand")
    table("Группы", "cat")
    write(lines, sorted(good, key=lambda r: (-(r["qty"] > 0), -r["d"])))


def write(lines, good):
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "asg_margin.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(OUT, "asg_rrp30.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Артикул", "Бренд", "Название", "Главная группа", "Группа", "РРЦ, грн", "Скидка от РРЦ, %",
                    "Остаток Одесса", "РРЦ взята из"])
        for r in good:
            w.writerow([r["article"], r["brand"], r["name"], r["top"], r["cat"], f"{r['rrp']:.0f}",
                        f"{r['d'] * 100:.0f}", r["qty"], r["src"]])
    pass  # в лог ничего: репозиторий открытый


if __name__ == "__main__":
    main()
