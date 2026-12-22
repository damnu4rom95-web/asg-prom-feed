"""Vesna Auto (vesna-auto.com.ua) — публичный API, документация https://api.vesna-auto.com.ua/public-api/docs/

Секреты: VESNA_KEY (vsn_…) и VESNA_CUSTOMER_ID — оба из раздела «Api» в кабинете.
Лимит 120 запросов в минуту. Цены в евро, EUR_RATE — курс из шапки кабинета (22.12.2026: 49).
"""
import json
import os
import time
import urllib.error
import urllib.request

API = "https://api.vesna-auto.com.ua/public-api"
EUR_RATE = float(os.environ.get("VESNA_EUR_RATE") or 49)


def call(path, tries=3, timeout=60, **body):
    key = os.environ.get("VESNA_KEY", "").strip()
    cid = os.environ.get("VESNA_CUSTOMER_ID", "").strip()
    if not (key and cid):
        raise RuntimeError("нет секретов VESNA_KEY / VESNA_CUSTOMER_ID")
    data = json.dumps({"customer_id": int(cid), **body}).encode()
    hdr = {"Authorization": "Token " + key, "Accept-Language": "uk", "Content-Type": "application/json",
           "User-Agent": "RovexSearch/1.0"}
    for i in range(tries):
        req = urllib.request.Request(f"{API}/{path}/", data, hdr, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r).get("data")
        except urllib.error.HTTPError as e:
            if e.code == 429 and i + 1 < tries:
                time.sleep(min(60, int(e.headers.get("Retry-After") or 10)))
                continue
            raise RuntimeError(f"Vesna {path}: {e.code} {e.read()[:200].decode('utf8', 'replace')}") from None


def search(article, cross=True):
    """Предложения по артикулу; cross=True — только заменители других брендов, без самого артикула."""
    return call("search-methods/" + ("search-by-cross" if cross else "search-by-article"), article=article) or []
