"""Разведка: как у каждого поставщика искать товар по номеру (документация + пробные запросы).
Вывод в out/ (там закупочные цены — workflow шифрует перед публикацией).
"""
import hashlib
import json
import os
import re
import sys
import traceback
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
ARTS = (sys.argv[2] if len(sys.argv) > 2 else "OC90,11427953129,W712/75").split(",")
os.makedirs(OUT, exist_ok=True)
UA = "Mozilla/5.0 (X11; Linux x86_64) RovexSearch/1.0"


def save(name, data):
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        f.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1)[:400000])


def fetch(url, data=None, headers=None, method=None, timeout=60):
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:3000].decode("utf-8", "replace")
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}"


def step(name, fn):
    try:
        save(name + ".txt", fn())
    except BaseException as e:
        save(name + ".err.txt", traceback.format_exc() + "\n" + repr(e))


# --- документация ---
def docs():
    res = {}
    for u in ["https://developer.bm.parts/openapi.json", "https://developer.bm.parts/api/openapi.json",
              "https://api.bm.parts/openapi.json", "https://developer.bm.parts/"]:
        res[u] = fetch(u)
    for u in ["https://tehnomir.com.ua/index.php?r=swagger/json-schema"]:
        res[u] = fetch(u)
    for u in ["https://utrua.atlassian.net/wiki/rest/api/content?spaceKey=APIDOC&limit=100&expand=body.storage",
              "https://utrua.atlassian.net/wiki/spaces/APIDOC/overview"]:
        res[u] = fetch(u)
    return "\n\n".join(f"##### {u}\nHTTP {c}\n{t[:300000]}" for u, (c, t) in res.items())


def at_bundle():
    out = []
    c, html = fetch("https://autotechnics.ua/b2b/")
    out.append(f"index HTTP {c} len {len(html)}\n{html[:3000]}")
    js = set(re.findall(r'(?:src|href)="([^"]+\.js)"', html))
    for j in js:
        u = j if j.startswith("http") else "https://autotechnics.ua" + (j if j.startswith("/") else "/b2b/" + j)
        c, t = fetch(u, timeout=120)
        eps = sorted(set(re.findall(r'["\'`](/?[A-Za-z]+/[A-Za-z/]+[A-Za-z?=&]*)["\'`]', t)))
        eps = [e for e in eps if re.search(r"(?i)search|item|find|analog|cross|stock|price|deliv|term|order", e)]
        out.append(f"\n##### {u} HTTP {c} len {len(t)}\n" + "\n".join(eps[:800]))
        for m in re.finditer(r"(?i).{200}(search|analog|cross).{200}", t):
            out.append("CTX: " + m.group(0).replace("\n", " "))
            if len(out) > 400:
                break
    return "\n".join(out)


# --- пробные поиски ---
def asg():
    api = "https://api-online.asg.ua/api"
    lg, pw, salt = (os.environ.get(k, "").strip() for k in ("ASG_LOGIN", "ASG_PASSWORD", "ASG_SALT"))
    hdr = {"Content-Type": "application/json", "Accept": "application/json",
           "X-ASG-Header": hashlib.sha256((lg + salt + pw).encode()).hexdigest()}
    c, t = fetch(api + "/auth/login", json.dumps({"login": lg, "password": pw}).encode(), hdr)
    tok = re.search(r'"(?:access_token|token)"\s*:\s*"([^"]+)"', t)
    hdr["Authorization"] = "Bearer " + (tok.group(1) if tok else "")
    out = [f"login {c}"]
    for a in ARTS:
        for body in ({"filter": {"articles": [a]}}, {"filter": {"tecdoc_articles": [a]}}, {"articles": [a]}):
            c, t = fetch(api + "/prices", json.dumps(body).encode(), hdr)
            out.append(f"\n##### {a} {json.dumps(body)} HTTP {c}\n{t[:20000]}")
    return "\n".join(out)


def utr():
    import utr_api
    utr_api.login()
    out = []
    for a in ARTS:
        for path, body in ((f"/api/search/{urllib.parse.quote(a, safe='')}", None),
                           ("/api/search", {"details": [{"oem": a}]})):
            try:
                r = utr_api.call(path, body)
                out.append(f"\n##### {a} {path} {body}\n" + json.dumps(r, ensure_ascii=False)[:30000])
            except BaseException as e:
                out.append(f"\n##### {a} {path} ERR {e}")
    return "\n".join(out)


def tm():
    import tm_api
    out = []
    for a in ARTS:
        for params in ({"code": a}, {"code": a, "isShowAnalogs": 1}):
            try:
                r = tm_api.call("/price/search", timeout=120, **params)
                out.append(f"\n##### {a} {params}\n" + json.dumps(r, ensure_ascii=False)[:30000])
            except BaseException as e:
                out.append(f"\n##### {a} {params} ERR {e}")
    return "\n".join(out)


def bm():
    import bm_api
    out = []
    for a in ARTS:
        q = urllib.parse.quote(a, safe="")
        for p in (f"/search/products?q={q}", f"/search/products?query={q}", f"/products/search?q={q}",
                  f"/search?q={q}"):
            try:
                r = bm_api.get(p)
                out.append(f"\n##### {p}\n" + json.dumps(r, ensure_ascii=False)[:30000])
            except BaseException as e:
                out.append(f"\n##### {p} ERR {e}")
    return "\n".join(out)


def at():
    import at_api
    at_api.login()
    out = []
    for a in ARTS:
        for p, body in (("/items/search", json.dumps(a).encode()), ("/Items/ItemCard", json.dumps(a).encode()),
                        (f"/items/search?text={urllib.parse.quote(a)}", None),
                        (f"/search?text={urllib.parse.quote(a)}", None)):
            try:
                r = at_api.call(p, body, tries=1, method="POST" if body else "GET")
                out.append(f"\n##### {p}\n" + json.dumps(r, ensure_ascii=False)[:30000])
            except BaseException as e:
                out.append(f"\n##### {p} ERR {e}")
    return "\n".join(out)


import urllib.parse  # noqa: E402

for name, fn in (("docs", docs), ("at_bundle", at_bundle), ("asg", asg), ("utr", utr), ("tm", tm), ("bm", bm), ("at", at)):
    step(name, fn)
print("готово", os.listdir(OUT))
