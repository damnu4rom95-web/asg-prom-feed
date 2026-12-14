"""Правило Андрея (14.12.2026) для всех поставщиков: с одной продажи на Проме заработок не меньше 100 грн.

Заработок = цена − закупка − комиссия Прома. Комиссия у Андрея 10–15,5% от цены (зависит от категории
Прома, в кабинете видно, напр. 15.43% у аксессуаров, 14.08% у болтов VAG). Берём худший случай, 15,5%.

Минимальная цена = (закупка + 100) / (1 − 0,155), вверх до …9.
Если минимальная цена выше РРЦ поставщика — что делать решает MIN_PROFIT_OVER_RRP:
  raise — ставим выше РРЦ (по правилу 100 грн);
  hide  — товар «нет в наличии» (на Проме остаётся, но не продаётся).
Переменные: MIN_PROFIT (100), PROM_COMMISSION (15.5), MIN_PROFIT_OVER_RRP (raise).
"""
import math
import os

MIN_PROFIT = float(os.environ.get("MIN_PROFIT") or 100)
COMMISSION = float(os.environ.get("PROM_COMMISSION") or 15.5)
OVER_RRP = (os.environ.get("MIN_PROFIT_OVER_RRP") or "raise").strip().lower()


def up9(p):
    p = math.ceil(p)
    if p % 10 != 9:
        p = p - p % 10 + 9
    return p


def min_price(cost):
    return up9((cost + MIN_PROFIT) / (1 - COMMISSION / 100))


def profit(price, cost):
    return price * (1 - COMMISSION / 100) - cost


def apply(offers, group_of=lambda o: o.get("group", "")):
    """Поднимает цены до минимума 100 грн заработка. offers: {id: {"cost", "price", "qty", "rrp"?}}.
    Возвращает строки отчёта (без закупок: репозиторий публичный)."""
    n_all = n_up = n_rrp = n_hidden = 0
    rises, by_grp, bands = [], {}, {"до 200": 0, "200–399": 0, "400–699": 0, "700+": 0}
    for o in offers.values():
        cost, price = o.get("cost") or 0, o.get("price") or 0
        if cost <= 0 or price <= 0 or o.get("qty", 1) <= 0:
            continue
        n_all += 1
        need = min_price(cost)
        if price >= need:
            continue
        n_up += 1
        g = group_of(o) or "—"
        by_grp[g] = by_grp.get(g, 0) + 1
        bands["до 200" if price < 200 else "200–399" if price < 400 else "400–699" if price < 700 else "700+"] += 1
        rrp = o.get("rrp") or 0
        if rrp and need > rrp:
            n_rrp += 1
            if OVER_RRP == "hide":
                o["qty"] = 0
                n_hidden += 1
                continue
        rises.append(need / price - 1)
        o["price"] = need
    rises.sort()
    med = rises[len(rises) // 2] * 100 if rises else 0
    return [f"Правило 100 грн (комиссия {COMMISSION:g}%): в наличии с закупкой {n_all}, цену подняли {n_up - n_hidden}"
            f" (медиана +{med:.0f}%), из них выше РРЦ {n_rrp}" + (f", скрыто (нет в наличии) {n_hidden}" if n_hidden else ""),
            "  по старой цене: " + ", ".join(f"{k} {v}" for k, v in bands.items()),
            "  по группам: " + ", ".join(f"{k} {v}" for k, v in sorted(by_grp.items(), key=lambda x: -x[1]))]
