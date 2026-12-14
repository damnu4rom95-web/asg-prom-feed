"""Клиент API Юник Трейд (order24-api.utr.ua). Документация: utrua.atlassian.net/wiki/spaces/APIDOC
Секреты: UTR_LOGIN, UTR_PASSWORD.
"""
import csv
import io
import json
import os
import time
import urllib.error
import urllib.request

API = "https://order24-api.utr.ua"
FINGERPRINT = "rovex-prom-feed-github"  # своя строка, чтобы не выбивать вход в кабинет
LOGIN = os.environ.get("UTR_LOGIN", "").strip()
PASSWORD = os.environ.get("UTR_PASSWORD", "").strip()
TOKEN = ""
UA = "Mozilla/5.0 (feed-builder)"


def call(path, body=None, method=None, raw=False, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method or ("POST" if data else "GET"))
    req.add_header("User-Agent", UA)
    req.add_header("Language", "ua")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if TOKEN:
        req.add_header("Authorization", "Bearer " + TOKEN)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                return b if raw else json.loads(b.decode("utf-8") or "null")
        except urllib.error.HTTPError as e:
            msg = e.read()[:300].decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(10 * (attempt + 1))
                continue
            raise SystemExit(f"UTR API {path}: HTTP {e.code} {msg}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < 3:
                time.sleep(10 * (attempt + 1))
                continue
            raise SystemExit(f"UTR API {path}: {e}")


def login():
    global TOKEN
    if not (LOGIN and PASSWORD):
        raise SystemExit("Не заданы секреты UTR_LOGIN / UTR_PASSWORD")
    r = call(f"/api/login_check?browser_fingerprint={FINGERPRINT}", {"email": LOGIN, "password": PASSWORD})
    TOKEN = r["token"]


def export_params():
    return call("/api/pricelists/export-params")


def pricelist(in_stock=True, wait=900):
    """Заказывает прайс (csv, только в наличии, с артикулом UTR), ждёт, скачивает, удаляет у них. Возвращает (заголовок, строки)."""
    req = call("/api/pricelists/export-request", {
        "format": "csv", "inStock": in_stock, "utrArticle": True, "showScancode": True,
        "categoriesId": [], "modelsId": [], "visibleBrandsId": [],
    })
    pid = req["id"]
    t0 = time.time()
    item = None
    while time.time() - t0 < wait:
        time.sleep(15)
        lst = call("/api/pricelists")
        item = next((x for x in lst if x.get("id") == pid), None)
        if item and item.get("status") in ("complete", "error"):
            break
    if not item or item.get("status") != "complete":
        raise SystemExit(f"Прайс UTR не сформирован: {item and item.get('status')}")
    body = call(f"/api/pricelists/export/{item['token']}", raw=True, timeout=600)
    try:
        call(f"/api/pricelists/delete/{pid}", method="DELETE")
    except SystemExit:
        pass
    text = body.decode("utf-8-sig", "replace")
    sample = text[:5000]
    delim = ";" if sample.count(";") > sample.count(",") else ","
    if sample.count("\t") > sample.count(delim):
        delim = "\t"
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    return rows[0], rows[1:]


def search_batch(details):
    """details: [{"oem":..,"brand":..}] или [{"id":..}], до 1000 за запрос."""
    return call("/api/search", {"details": details}, timeout=300)


def photo_url(brand, article, n=1):
    slug = brand.strip().lower().replace(" ", "-")
    art = article.strip()
    return f"https://cdn.utr.ua/images/images/akeneo/{slug}/{art}/{art}-pic{n:02d}.jpg"


def head_ok(url, max_bytes=10 * 1024 * 1024):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            size = int(r.headers.get("Content-Length") or 0)
            return r.status == 200 and (size == 0 or size <= max_bytes) and "image" in r.headers.get("Content-Type", "image")
    except Exception:
        return False
