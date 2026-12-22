"""Каталог сайта Vesna Auto (vesna-auto.com.ua) — для фида.
В публичном API (vesna_api.py) нет списка товаров, полного прайса поставщик по API не даёт. Поэтому
входим так же, как сайт, логином клиента (решение Андрея 22.12.2026, как у Автотехникса).
Секреты: VESNA_LOGIN, VESNA_PASSWORD, VESNA_CUSTOMER_ID.
"""
import json
import os
import time
import urllib.error
import urllib.request

BASE = "https://api.vesna-auto.com.ua"
UA = "RovexPromFeed/1.0"  # своё имя; стандартное имя Python сайт не пускает
_token = [""]
_cfg = {}


def call(path, body=None, tries=4, timeout=120):
    data = None if body is None else json.dumps(body).encode()
    last = None
    for i in range(tries):
        req = urllib.request.Request(BASE + path, data=data, method="GET" if data is None else "POST")
        req.add_header("User-Agent", UA)
        req.add_header("Accept", "application/json")
        req.add_header("Accept-Language", "uk")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if _token[0]:
            req.add_header("Authorization", "Token " + _token[0])
        wait = 5 * (i + 1)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            # тело ответа в открытый лог не пишем (там могут быть данные клиента), только текст отказа
            try:
                det = str(json.loads(e.read()).get("detail") or "")[:150]
            except Exception:  # noqa: BLE001
                det = ""
            last = f"HTTP {e.code} {path.split('?')[0]} {det}"
            if e.code in (400, 401, 403, 404):
                break
            if e.code == 429:
                wait = min(60, int(e.headers.get("Retry-After") or 20))
        except Exception as e:  # noqa: BLE001 — сеть
            last = f"{type(e).__name__} {path}"
        time.sleep(wait)
    raise RuntimeError(last)


def login():
    lg = os.environ.get("VESNA_LOGIN", "").strip()
    pw = os.environ.get("VESNA_PASSWORD", "").strip()
    if not lg or not pw:
        raise SystemExit("Нет секретов VESNA_LOGIN / VESNA_PASSWORD")
    r = call("/rest-auth/login/", {"username": lg, "password": pw}, tries=2)
    if not r.get("key"):
        raise SystemExit("Вход не удался: в ответе нет ключа")
    _token[0] = r["key"]
    d = call("/api/get-frontend-data/", {"customer_id": None}).get("data") or {}
    _cfg.update(d)
    return d


def tree():
    """Дерево обычного каталога кабинета (/va-cat/), который открыт клиенту.
    Новый каталог (/api/catalog-tree/, /api/search-by-category/) поставщик держит только для тестировщиков — не используем."""
    return call("/api/get-product-group-tree/", {})


def page(group_id, n, currency, customer, rows=30, path=None, leaf=False, in_stock=True):
    return call("/api/search-by-product-group/", {
        "product_group_id": group_id, "page_number": n, "customer_id": customer, "sell_currency_id": currency,
        "rows_per_page": rows, "product_name": None, "node_path": path, "leaf": leaf,
        "show_mode": "ON_STOCK" if in_stock else None, "brands": [], "arrival_of_goods_id": None, "ready": True})


def items(group_id, currency, customer, path, leaf, rows=200):
    """Все товары группы в наличии (на любом складе): [строка каталога]."""
    out, n = [], 1
    while True:
        r = page(group_id, n, currency, customer, rows=rows, path=path, leaf=leaf)
        res = r.get("results") or []
        out += res
        if not res or n >= int(r.get("num_of_pages") or 1):
            return out
        n += 1
        time.sleep(0.3)
