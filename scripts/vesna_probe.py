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
    rep["tree"] = v.tree(cust)
    print("дерево категорий есть")
except RuntimeError as e:
    print("дерево:", e)
print("валюты:", [(c.get("id"), c.get("abbr") or c.get("name")) for c in d.get("currencies") or [] if isinstance(c, dict)])
print("customer_default:", sorted(d.get("customer_default") or {}))
print("id клиента совпал:", (d.get("customer_default") or {}).get("customer_id") == cust)
params = d.get("customer_default") or {}
cur = params.get("sell_currency_id") or params.get("currency_id") or 978
for slug in ("va-katalog", "masla-i-zhidkosti"):
    for cc in dict.fromkeys((cur, 978, 1, 2, 3)):
        t = time.time()
        try:
            r = v.page(slug, 1, cc, cust)
            rep[f"{slug}:{cc}"] = r
            print(slug, cc, "ок", round(time.time() - t, 1), "c")
            break
        except RuntimeError as e:
            print(slug, cc, e)
json.dump(rep, open("out/probe.json", "w", encoding="utf-8"), ensure_ascii=False)
