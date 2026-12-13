"""Клиент сайта Автотехникс (autotechnics.ua/b2b, сервис ecom.ad.ua/api).
Официального API у поставщика нет: входим так же, как сайт, логином и паролем клиента.
Секреты: AT_LOGIN, AT_PASSWORD (вводит Андрей в GitHub).
"""
import json
import os
import time
import urllib.error
import urllib.request

BASE = "https://ecom.ad.ua/api"
COM_ID = int(os.environ.get("AT_COM_ID") or 15)  # 15 = ЕСО-Автотехнікс
IMG = "https://img2.ad.ua/imgs/content/"
UA = "Mozilla/5.0 (X11; Linux x86_64) RovexPromFeed/1.0"
_token = [""]


def call(path, body=None, raw=False, tries=4, timeout=600, method="POST"):
    url = path if path.startswith("http") else BASE + path
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    last = None
    for i in range(tries):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("User-Agent", UA)
        req.add_header("Accept", "application/json, text/plain, */*")
        req.add_header("Accept-Language", "uk")
        req.add_header("Origin", "https://autotechnics.ua")
        req.add_header("Referer", "https://autotechnics.ua/b2b/")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if _token[0]:
            req.add_header("Authorization", "Bearer " + _token[0])
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                if raw:
                    return b
                try:
                    return json.loads(b)
                except ValueError:
                    return b.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            msg = e.read()[:300].decode("utf-8", "replace")
            last = f"HTTP {e.code} {path}: {msg}"
            if e.code in (400, 401, 403, 404):
                break
        except Exception as e:  # сеть
            last = f"{type(e).__name__} {path}: {e}"
        time.sleep(5 * (i + 1))
    raise RuntimeError(last)


def login():
    lg = os.environ.get("AT_LOGIN", "").strip()
    pw = os.environ.get("AT_PASSWORD", "").strip()
    if not lg or not pw:
        raise SystemExit("Нет секретов AT_LOGIN / AT_PASSWORD")
    r = call("/user/login", {"comId": COM_ID, "login": lg, "pwd": pw})
    if not isinstance(r, dict) or not r.get("token"):
        raise RuntimeError("Вход не удался: " + str(r)[:200])
    _token[0] = r["token"]
    return r


def price(kind="csv3"):
    """Прайс клиента, как кнопка «Завантажити прайс-лист» (txt/csv/xlsx, версии 1–3)."""
    return call("/itemSet/downloadPrice", json.dumps(kind).encode(), raw=True)
