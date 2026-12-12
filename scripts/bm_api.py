"""Клиент API BM Parts (https://developer.bm.parts). Токен — секрет BMPARTS_TOKEN."""
import json
import os
import re
import time
import urllib.error
import urllib.request

BASE = "https://api.bm.parts"
TOKEN = os.environ.get("BMPARTS_TOKEN", "").strip()
UA = "RovexPromFeed/1.0"
_auth = [TOKEN]  # как слать токен: как есть или «Bearer …» (подбирается по первому ответу)


def call(method, path, body=None, raw=False, tries=4, timeout=300):
    url = path if path.startswith("http") else BASE + path
    data = json.dumps(body).encode() if body is not None else None
    last = None
    for i in range(tries):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", _auth[0])
        req.add_header("User-Agent", UA)
        req.add_header("Accept", "application/json, text/csv, */*")
        if data is not None:
            req.add_header("Content-Type", "application/json")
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
            if e.code in (401, 403) and not _auth[0].startswith("Bearer "):
                _auth[0] = "Bearer " + TOKEN
                continue
            if e.code in (400, 401, 403, 404, 422):
                raise RuntimeError(last)
        except Exception as e:  # сеть
            last = f"{type(e).__name__} {path}: {e}"
        time.sleep(5 * (i + 1))
    raise RuntimeError(last)


def get(path, **kw):
    return call("GET", path, **kw)


def post(path, body=None, **kw):
    return call("POST", path, body if body is not None else {}, **kw)


def photo_url(raw_path, size="1920x1920"):
    """photo\\o\\p\\x.jpeg → https://cdn.bm.parts/photos/1920x1920/o/p/x.jpeg"""
    if not raw_path:
        return ""
    p = raw_path.strip().replace("\\\\", "/").replace("\\", "/")
    p = re.sub(r"^https?://cdn\.bm\.parts/", "", p).lstrip("/")
    if p.startswith("photos/"):
        return "https://cdn.bm.parts/" + p
    if p.startswith("photo/"):
        p = p[len("photo/"):]
    # Оригиналы бывают по 4000 px и тяжёлые: берём 1920 (Пром не берёт фото больше 10 МБ)
    return f"https://cdn.bm.parts/photos/{size}/{p}"
