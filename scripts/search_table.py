"""search.json (из part_search.py) → таблица Excel для Андрея.

python scripts/search_table.py search.json out.xlsx
Листы: «Сводка» (по каждому номеру и бренду: самое дешёвое, самое быстрое), «Точные» (все предложения
по точному номеру, от дешёвого), «Аналоги» (что поставщики сами показали как замену).
"""
import json
import re
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

src, dst = sys.argv[1], sys.argv[2]
d = json.load(open(src, encoding="utf-8"))

HEAD = ["Номер", "Поставщик", "Бренд", "Артикул", "Название", "Цена закупки, грн", "Кол-во", "Склад / источник",
        "Срок, дн", "Дата прихода", "Вероятность", "Примечание"]
BOLD = Font(bold=True)
HFILL = PatternFill("solid", fgColor="DDE7F5")
GREEN = PatternFill("solid", fgColor="E3F4E1")
GREY = Font(color="888888")


def in_stock(o):
    q = str(o["qty"]).strip()
    return bool(q) and q != "0" and o["where"] not in ("нет в наличии", "нет предложений")


def days(o):
    m = re.match(r"\d+", str(o["days"]))
    return int(m.group(0)) if m else 99


def row(q, o):
    return [q, o["supplier"], o["brand"], o["article"], o["name"], o["price"], o["qty"], o["where"], o["days"],
            o["date"], o["chance"], o["note"]]


def sheet(wb, title, header, rows, fills=None):
    ws = wb.create_sheet(title)
    ws.append(header)
    for c in ws[1]:
        c.font, c.fill = BOLD, HFILL
        c.alignment = Alignment(wrap_text=True, vertical="top")
    for i, r in enumerate(rows):
        ws.append(r)
        if fills and fills[i]:
            for c in ws[ws.max_row]:
                c.fill = fills[i]
    widths = {"Название": 42, "Склад / источник": 24, "Примечание": 22}
    for j, h in enumerate(header, 1):
        ws.column_dimensions[get_column_letter(j)].width = widths.get(h, max(10, min(22, len(h) + 2)))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return ws


wb = Workbook()
wb.remove(wb.active)
summary, sfills, exact_rows, efills, analog_rows = [], [], [], [], []
for qq in d["queries"]:
    q = qq["q"]
    offers = [o for o in qq["offers"] if o["price"] is not None]
    ex = [o for o in offers if o["exact"] and in_stock(o)]
    if not ex:
        summary.append([q, "—", "не найдено в наличии ни у кого", "", "", "", "", ""])
        sfills.append(None)
    by_brand = {}
    for o in ex:
        by_brand.setdefault(o["brand"].upper(), []).append(o)
    for b, lst in sorted(by_brand.items(), key=lambda kv: min(o["price"] for o in kv[1])):
        cheap = min(lst, key=lambda o: (o["price"], days(o)))
        fast = min(lst, key=lambda o: (days(o), o["price"]))
        sups = ", ".join(sorted({o["supplier"] for o in lst}))
        summary.append([q, b, f'{cheap["price"]:.2f} — {cheap["supplier"]}, {cheap["where"]}, срок {cheap["days"] or "?"}',
                        f'{fast["price"]:.2f} — {fast["supplier"]}, {fast["where"]}, срок {fast["days"] or "?"}',
                        cheap["price"], fast["price"], len(lst), sups])
        sfills.append(GREEN if days(fast) == 0 else None)
    for o in sorted([o for o in offers if o["exact"]], key=lambda o: (not in_stock(o), o["price"], days(o))):
        exact_rows.append(row(q, o))
        efills.append(GREEN if in_stock(o) and days(o) == 0 else None)
    an = sorted([o for o in offers if not o["exact"] and in_stock(o)], key=lambda o: (o["price"], days(o)))
    analog_rows += [row(q, o) for o in an[:400]]

sheet(wb, "Сводка", ["Номер", "Бренд", "Самое дешёвое", "Самое быстрое", "Мин. цена", "Цена быстрого",
                     "Предложений", "У кого есть"], summary, sfills)
sheet(wb, "Точные", HEAD, exact_rows, efills)
sheet(wb, "Аналоги", HEAD, analog_rows)
ws = wb.create_sheet("Как читать")
for line in [
    f"Поиск: {d['time']}. Цены — ЗАКУПОЧНЫЕ (без нашей наценки), в гривнах.",
    "Зелёным — есть на складе в Одессе (срок 0 = сегодня).",
    "Срок «1–3 (оценка)» — товар на другом складе поставщика, точного срока их API не даёт.",
    "Техномир: срок и вероятность поставки — из их системы (заказ у сторонних складов, часто из-за границы).",
    "Бренд важен: у Техномира под оригинальным номером бывают копии (AUTOSTARTER, SCHNIEDER и т.п.).",
    "Аналоги — то, что сами поставщики показали как замену; совместимость проверять.",
    "Статус по поставщикам:",
] + [f"  {qq['q']}: " + "; ".join(f"{k} — {v}" for k, v in qq["status"].items()) for qq in d["queries"]]:
    ws.append([line])
ws.column_dimensions["A"].width = 120
wb.save(dst)
print("ok", dst, len(summary), len(exact_rows), len(analog_rows))
