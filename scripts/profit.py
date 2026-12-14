"""Правило Андрея (14.12.2026) для всех поставщиков: если с одной продажи на Проме заработок меньше 100 грн,
товар не продаём — убираем из фида. Цены НЕ поднимаем, наценки остаются как есть.

Заработок = цена − закупка − комиссия Прома. Комиссия у Андрея 10–15,5% от цены (зависит от категории
Прома). Андрей: считать по реальной ставке товара, источник — его таблица ставок Прома
(data/prom_commission.csv: категория → «Єдина комісія», до и с 01.01.2027). Категория Прома каждого товара —
data/prom_sku_cat.csv (снято из кабинета). Категории без % в таблице (оплата за переход) — ставка из кабинета
(data/prom_rates.csv). Товара нет нигде (новый) — худший случай 15,5%.
Переменные: MIN_PROFIT (100), PROM_COMMISSION (15.5).

Убранный товар, который уже был на Проме, сборщик фида оставляет «нет в наличии» (как пропавший у поставщика),
иначе при «отсутствующие — без изменений» он висел бы на Проме в наличии.
"""
import os
from datetime import date

MIN_PROFIT = float(os.environ.get("MIN_PROFIT") or 100)
COMMISSION = float(os.environ.get("PROM_COMMISSION") or 15.5)  # если ставки товара не знаем
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
SWITCH = date(2027, 1, 1)  # с этой даты у Прома новые ставки


def _rows(name):
    try:
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            return [ln.rstrip("\n").split(";") for ln in f if ln.strip() and not ln.startswith("#")]
    except OSError:
        return []


def _num(x):
    try:
        return float(x)
    except ValueError:
        return None


# Главный источник — таблица Андрея: категория Прома → «Єдина комісія» (до/с 01.01.2027)
TABLE = {r[0]: (_num(r[2]), _num(r[3])) for r in _rows("prom_commission.csv") if len(r) >= 4}
SKU_CAT = {r[0]: r[1] for r in _rows("prom_sku_cat.csv") if len(r) >= 2}  # артикул → категория Прома (из кабинета)
# Ставка из кабинета: только для категорий, которых нет в таблице (там оплата за переход, а не %)
CABINET = {r[0]: _num(r[1]) for r in _rows("prom_rates.csv") if len(r) >= 2}


def rate_of(oid, today=None):
    t = TABLE.get(SKU_CAT.get(oid, ""))
    if t:
        r = t[1] if (today or date.today()) >= SWITCH else t[0]
        if r is not None:
            return r
    return CABINET.get(oid) or COMMISSION


def profit(price, cost, rate=COMMISSION):
    return price * (1 - rate / 100) - cost


def drop_low(offers, group_of=lambda o: o.get("group", "")):
    """Убирает из offers ({id: {"cost", "price", ...}}) товары с заработком < MIN_PROFIT.
    Возвращает (убранные id, строки отчёта без закупок: репозиторий публичный)."""
    removed, by_grp = set(), {}
    bands = {"до 200": 0, "200–399": 0, "400–699": 0, "700–999": 0, "1000+": 0}
    total = known = 0
    for oid, o in list(offers.items()):
        cost, price = o.get("cost") or 0, o.get("price") or 0
        if cost <= 0 or price <= 0:
            continue
        total += 1
        known += oid in SKU_CAT or oid in CABINET
        if profit(price, cost, rate_of(oid)) >= MIN_PROFIT:
            continue
        removed.add(oid)
        del offers[oid]
        g = group_of(o) or "—"
        by_grp[g] = by_grp.get(g, 0) + 1
        bands["до 200" if price < 200 else "200–399" if price < 400 else "400–699" if price < 700
              else "700–999" if price < 1000 else "1000+"] += 1
    rep = [f"Правило 100 грн (реальная ставка Прома у {known}, у остальных {COMMISSION:g}%): из {total} товаров убрано {len(removed)}, осталось {total - len(removed)}"]
    if removed:
        rep += ["  убрано по цене: " + ", ".join(f"{k} {v}" for k, v in bands.items() if v),
                "  убрано по группам: " + ", ".join(f"{k} {v}" for k, v in sorted(by_grp.items(), key=lambda x: -x[1]))]
    return removed, rep


MARK = "low-profit"


def mark_feed(path, ids):
    """Дописывает в конец YML-фида комментарий со списком убранных по правилу 100 грн (Пром комментарии
    не читает). combine_feeds.py по нему переносит такие товары в группу «на удаление»."""
    with open(path, "a", encoding="utf-8") as f:
        # «--» внутри XML-комментария запрещено (и «-» в конце): такие id пропускаем, иначе фид не прочитать
        ok = sorted(i for i in ids if "--" not in i and not i.endswith("-"))
        f.write(f"<!-- {MARK}: {' '.join(ok)} -->\n")
