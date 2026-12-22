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
rep["pages"] = {}
root = nodes[0]
leaves = [n for n in nodes if not n[2]]
for (gid, p, subs, _), rows in [(root, 30), (root, 200)] + [(l, 30) for l in leaves[:: max(1, len(leaves) // 5)][:5]]:
    t = time.time()
    try:
        r = v.page(gid, 1, 1, cust, rows=rows, path="/".join(p) + "/", leaf=not subs)
        rep["pages"][f"{gid}:{rows}"] = r
        print(rows, "/".join(p), "ок", round(time.time() - t, 1), "c", list(r)[:8])
    except RuntimeError as e:
        print("/".join(p), e)
json.dump(rep, open("out/probe.json", "w", encoding="utf-8"), ensure_ascii=False)
