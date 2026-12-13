"""Пробная выгрузка Автотехникс: вход, прайс, каталог, карточки товаров.
Результат в папку out/ (там закупка → workflow шифрует перед публикацией).
python scripts/at_probe.py out
"""
import csv
import io
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import at_api as at  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
os.makedirs(OUT, exist_ok=True)
log = open(os.path.join(OUT, "log.txt"), "w", encoding="utf-8")


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s[:300])
    log.write(s + "\n")
    log.flush()


def save(name, obj):
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        if isinstance(obj, (bytes, bytearray)):
            f.write(obj.decode("utf-8", "replace"))
        elif isinstance(obj, str):
            f.write(obj)
        else:
            json.dump(obj, f, ensure_ascii=False, indent=1)


def tryc(name, path, body, keep=200000):
    try:
        r = at.call(path, body)
        s = json.dumps(r, ensure_ascii=False) if not isinstance(r, str) else r
        say(f"OK {name}: {len(s)} симв.")
        save(name + ".json", s[:keep])
        return r
    except Exception as e:
        say(f"ERR {name}: {e}")
        return None


u = at.login()
say("Вход OK. Поля ответа:", sorted(k for k in u.keys() if k != "token"))
say("roles:", u.get("roles"), "comId:", u.get("comId"))

# Прайс (версия 3, CSV) — основной источник
for kind in ("csv3", "csv2"):
    try:
        b = at.price(kind)
        say(f"Прайс {kind}: {len(b)} байт, начало: {b[:200]!r}")
        save(f"price_{kind}.csv", b)
        txt = b.decode("utf-8-sig", "replace")
        if txt.lstrip().startswith("{") or txt.lstrip().startswith("http"):
            say("Похоже на ссылку/JSON:", txt[:300])
            try:
                url = json.loads(txt).get("url") if txt.lstrip().startswith("{") else txt.strip().strip('"')
                if url:
                    with urllib.request.urlopen(url, timeout=600) as r:
                        b = r.read()
                    save(f"price_{kind}_file.bin", b)
                    say("Скачан файл по ссылке:", len(b))
                    txt = b.decode("utf-8-sig", "replace")
            except Exception as e:
                say("Ссылка не скачалась:", e)
        lines = txt.splitlines()
        say(f"Строк: {len(lines)}; заголовок: {lines[0][:500] if lines else ''}")
        delim = max(";,\t|", key=lambda d: lines[0].count(d)) if lines else ";"
        rows = list(csv.reader(io.StringIO(txt), delimiter=delim))
        hdr = rows[0]
        say("Колонки:", hdr)
        for i, h in enumerate(hdr):
            vals = [r[i] for r in rows[1:] if len(r) > i]
            filled = sum(1 for v in vals if v.strip())
            uniq = len(set(vals))
            say(f"  [{i}] {h}: заполнено {filled}, разных {uniq}, пример {vals[:3]}")
        save(f"sample_{kind}.txt", "\n".join(lines[:60]))
        break
    except Exception as e:
        say(f"ERR прайс {kind}: {e}")

# Каталог (дерево групп)
tryc("catalog", "/content/Catalog?tree=true&active=true", None)
tryc("catalog_post", "/content/Catalog?tree=true&active=true", {})

# Карточки и поиск по нескольким товарам с главной страницы кабинета
for code in ["MTL 106377", "KL 33229", "EXT 6CT-60A(1)", "WY 61479", "YT-07847"]:
    slug = code.replace(" ", "_").replace("/", "_")
    tryc("card_" + slug, "/Items/ItemCard", json.dumps(code).encode())
tryc("bycode", "/items/ByCode", {"code": "MTL 106377"})
tryc("search", "/items/Search", {"query": "MOTUL 8100"})

# Товары группы «Моторні оливи» (243) — проверяем форматы запроса
for name, body in [("tree_num", 243), ("tree_obj", {"treeId": 243}), ("tree_obj2", {"id": 243}), ("tree_str", "243")]:
    r = tryc("bytree_" + name, "/items/ByTreeId", json.dumps(body).encode() if not isinstance(body, dict) else body)
    if r:
        break
say("Готово")
