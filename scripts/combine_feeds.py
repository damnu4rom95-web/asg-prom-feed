"""Склеивает фиды поставщиков (ASG, Romax, BM Parts) в один файл для Прома.

Пром в автообновлении импорта держит только одну ссылку, поэтому все поставщики
идут одним файлом. id категорий и товаров у поставщиков не пересекаются
(ASG: свои id, Romax: 910000000+, BM Parts: 920000000+, товары ASG-…, ROMAX-…, BM-…).

python scripts/combine_feeds.py out/all.yml prom.yml romax.yml [...]
"""
import re
import sys
import time


def parts(path):
    s = open(path, encoding="utf-8").read()
    cats = re.search(r"<categories>(.*?)</categories>", s, re.S)
    offs = re.search(r"<offers>(.*?)</offers>", s, re.S)
    if not cats or not offs:
        raise SystemExit(f"{path}: не похоже на YML-фид")
    return cats.group(1).strip("\n"), offs.group(1).strip("\n"), s.count("<offer ")


def main():
    out, feeds = sys.argv[1], sys.argv[2:]
    cats, offs, total = [], [], 0
    for p in feeds:
        try:
            c, o, n = parts(p)
        except (OSError, SystemExit) as e:
            print(f"Пропуск {p}: {e}")
            continue
        cats.append(c)
        offs.append(o)
        total += n
        print(f"{p}: {n} товаров")
    if not offs:
        raise SystemExit("Нет ни одного фида")
    ids = re.findall(r'<offer id="([^"]+)"', "\n".join(offs))
    if len(ids) != len(set(ids)):
        raise SystemExit("Повторяются id товаров между фидами")
    date = time.strftime("%Y-%m-%d %H:%M")
    with open(out, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write(f'<yml_catalog date="{date}">\n<shop>\n<name>Rovex Parts</name>\n')
        f.write('<currencies><currency id="UAH" rate="1"/></currencies>\n<categories>\n')
        f.write("\n".join(cats) + "\n</categories>\n<offers>\n")
        f.write("\n".join(offs) + "\n</offers>\n</shop>\n</yml_catalog>\n")
    print(f"Итого {total} товаров → {out}")


if __name__ == "__main__":
    main()
