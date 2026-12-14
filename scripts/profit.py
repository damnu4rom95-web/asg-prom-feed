"""Правило Андрея (14.12.2026) для всех поставщиков: если с одной продажи на Проме заработок меньше 100 грн,
товар не продаём — убираем из фида. Цены НЕ поднимаем, наценки остаются как есть.

Заработок = цена − закупка − комиссия Прома. Комиссия у Андрея 10–15,5% от цены (зависит от категории
Прома, в кабинете видно, напр. 15.43% у аксессуаров, 14.08% у болтов VAG). Берём худший случай, 15,5%.
Переменные: MIN_PROFIT (100), PROM_COMMISSION (15.5).

Убранный товар, который уже был на Проме, сборщик фида оставляет «нет в наличии» (как пропавший у поставщика),
иначе при «отсутствующие — без изменений» он висел бы на Проме в наличии.
"""
import os

MIN_PROFIT = float(os.environ.get("MIN_PROFIT") or 100)
COMMISSION = float(os.environ.get("PROM_COMMISSION") or 15.5)


def profit(price, cost):
    return price * (1 - COMMISSION / 100) - cost


def drop_low(offers, group_of=lambda o: o.get("group", "")):
    """Убирает из offers ({id: {"cost", "price", ...}}) товары с заработком < MIN_PROFIT.
    Возвращает (убранные id, строки отчёта без закупок: репозиторий публичный)."""
    removed, by_grp = set(), {}
    bands = {"до 200": 0, "200–399": 0, "400–699": 0, "700–999": 0, "1000+": 0}
    total = 0
    for oid, o in list(offers.items()):
        cost, price = o.get("cost") or 0, o.get("price") or 0
        if cost <= 0 or price <= 0:
            continue
        total += 1
        if profit(price, cost) >= MIN_PROFIT:
            continue
        removed.add(oid)
        del offers[oid]
        g = group_of(o) or "—"
        by_grp[g] = by_grp.get(g, 0) + 1
        bands["до 200" if price < 200 else "200–399" if price < 400 else "400–699" if price < 700
              else "700–999" if price < 1000 else "1000+"] += 1
    rep = [f"Правило 100 грн (комиссия {COMMISSION:g}%): из {total} товаров убрано {len(removed)}, осталось {total - len(removed)}"]
    if removed:
        rep += ["  убрано по цене: " + ", ".join(f"{k} {v}" for k, v in bands.items() if v),
                "  убрано по группам: " + ", ".join(f"{k} {v}" for k, v in sorted(by_grp.items(), key=lambda x: -x[1]))]
    return removed, rep


MARK = "low-profit"


def mark_feed(path, ids):
    """Дописывает в конец YML-фида комментарий со списком убранных по правилу 100 грн (Пром комментарии
    не читает). combine_feeds.py по нему переносит такие товары в группу «на удаление»."""
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"<!-- {MARK}: {' '.join(sorted(ids))} -->\n")
