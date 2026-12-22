"""Разведка каталога Vesna Auto: сохраняет сырые ответы в out/, workflow публикует их зашифрованно."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vesna_site as v

os.makedirs("out", exist_ok=True)
rep = {}
d = v.login()
print("вход есть, поля:", sorted(d)[:40])
rep["frontend"] = d
cust = int(os.environ["VESNA_CUSTOMER_ID"])
try:
    rep["tree"] = v.tree()
except RuntimeError as e:
    sys.exit(f"дерево: {e}")
nodes = []


def walk(lst, path):
    for x in lst or []:
        p = path + [x.get("url_repr") or ""]
        nodes.append((x.get("id"), p, len(x.get("sub_items") or []), x))
        walk(x.get("sub_items"), p)


res = rep["tree"].get("result") if isinstance(rep["tree"], dict) else rep["tree"]
walk(res, [])
print("узлов:", len(nodes))

TAKE = {359, 307, 360, 635, 828, 379, 303, 796, 784, 651, 641, 667, 668, 669, 670, 428, 674, 671, 648, 609, 433, 624, 672, 663, 429, 442}
rep["items"] = {}


def small(x):
    im = x.get("images") or {}
    return {"a": x["article"], "b": x["brand"], "n": x["name"], "d": x.get("description"), "sku": x.get("sku"), "g": x.get("group"),
            "eur": x.get("price"), "uah": ((x.get("price_all_curr") or {}).get("UAH") or {}).get("price_discount"),
            "obr": x.get("original_brand"), "def": x.get("is_defective"), "m": x.get("multiplicity"),
            "w": {b["name"]: b["quantity"] for b in x.get("balance") or [] if b["quantity"] != "0"},
            "pic": im.get("large") or im.get("gallery") or []}


def one(node):
    gid, p, subs, _ = node
    t = time.time()
    try:
        r = v.items(gid, 1, cust, "/".join(p) + "/", not subs)
        return gid, "/".join(p), [small(x) for x in r], f"{time.time() - t:.0f} c"
    except RuntimeError as e:
        return gid, "/".join(p), [], str(e)


from concurrent.futures import ThreadPoolExecutor  # noqa: E402
with ThreadPoolExecutor(3) as ex:
    for gid, p, r, st in ex.map(one, [n for n in nodes if n[0] in TAKE]):
        rep["items"][p] = r
        print(p, len(r), "в Одессе", sum(1 for x in r if "Одеса" in x["w"]), st)
json.dump(rep, open("out/probe.json", "w", encoding="utf-8"), ensure_ascii=False)
