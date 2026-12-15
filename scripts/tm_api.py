"""Клиент API Техномира (api.tehnomir.com.ua, документация: tehnomir.com.ua/index.php?r=swagger/index).
Все методы — POST с JSON, токен в теле (apiToken). Секрет: TEHNOMIR_TOKEN (тот же токен, что в репо tehnomir-avtopro).
"""
import json
import os
import time
import urllib.error
import urllib.request

API = "https://api.tehnomir.com.ua"
TOKEN = os.environ.get("TEHNOMIR_TOKEN", "").strip()
UA = "Mozilla/5.0 (compatible; rovex-prom-feed/1.0)"


def call(method, timeout=600, **params):
    if not TOKEN:
        raise SystemExit("Не задан секрет TEHNOMIR_TOKEN")
    body = json.dumps({"apiToken": TOKEN, **params}).encode()
    req = urllib.request.Request(API + method, data=body, headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": UA})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            break
        except urllib.error.HTTPError as e:
            msg = e.read()[:500].decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(10 * (attempt + 1))
                continue
            raise SystemExit(f"Техномир API {method}: HTTP {e.code} {msg}")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt < 3:
                time.sleep(10 * (attempt + 1))
                continue
            raise SystemExit(f"Техномир API {method}: {e}")
    if not data.get("success"):
        raise SystemExit(f"Техномир API {method}: {str(data)[:500]}")
    return data.get("data")


def stock():
    """Свой склад Техномира: [{productId, brand, code, descriptionRus, quantity, price, currency, priceForRemote…}]."""
    return call("/price/getStockPrice") or []


def currencies():
    return call("/info/getCurrencies") or []


def product_info(code, brand_id=None, brand=None):
    """Карточка: descriptionUa/Rus, images [{image}], properties. Бренд — id (brandId) или название."""
    p = {"code": code}
    if brand_id:
        p["brandId"] = brand_id
    elif brand:
        p["brand"] = brand
    try:
        return call("/info/getProductInfo", timeout=60, **p) or {}
    except SystemExit as e:
        return {"_error": str(e)[:200]}


def brands():
    return call("/info/getBrands") or []
