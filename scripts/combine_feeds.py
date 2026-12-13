"""Склеивает фиды поставщиков (ASG, Romax, BM Parts, Автотехникс) в один файл для Прома.

Пром в автообновлении импорта держит только одну ссылку, поэтому все поставщики
идут одним файлом. id категорий и товаров у поставщиков не пересекаются
(ASG: свои id, Romax: 910000000+, BM Parts: 920000000+, Автотехникс: 930000000+,
tовары ASG-…, ROMAX-…, BM-…, AT-…).

python scripts/combine_feeds.py out/all.yml prom.yml romax.yml [...] [--prev old_all.yml]
--prev: прошлый общий фид. Товары, которые были в нём, а в новом пропали (фид поставщика
не скачался или товар исчез у поставщика), остаются в файле с «нет в наличии»: Пром при
«отсутствующие — без изменений» иначе оставил бы их в наличии.
"""
import os
import re
import sys
from datetime import datetime, timedelta, timezone

KIEV = timezone(timedelta(hours=2))
# Если фид поставщика не обновлялся дольше этого (часов), все его товары снимаются с наличия:
# чтобы на Проме не заказали то, чего уже нет (штрафы за отмены). Сборка идёт каждые 4 ч.
MAX_AGE_H = float(os.environ.get("MAX_FEED_AGE_H") or 9)


def feed_age_h(s):
    m = re.search(r'<yml_catalog date="([^"]+)"', s)
    if not m:
        return None
    try:
        d = datetime.strptime(m.group(1)[:16], "%Y-%m-%d %H:%M").replace(tzinfo=KIEV)
    except ValueError:
        return None
    return (datetime.now(KIEV) - d).total_seconds() / 3600


def unavailable(offers):
    """Все товары → нет в наличии, остаток 0 (карточки остаются на Проме)."""
    offers = re.sub(r'(<offer [^>]*?)available="true"', r'\1available="false"', offers)
    return re.sub(r"<quantity_in_stock>\d+</quantity_in_stock>", "<quantity_in_stock>0</quantity_in_stock>", offers)


def parts(path):
    s = open(path, encoding="utf-8").read()
    age = feed_age_h(s)
    cats = re.search(r"<categories>(.*?)</categories>", s, re.S)
    offs = re.search(r"<offers>(.*?)</offers>", s, re.S)
    if not cats or not offs:
        raise SystemExit(f"{path}: не похоже на YML-фид")
    o = offs.group(1).strip("\n")
    if age is None or age > MAX_AGE_H:
        print(f"ВНИМАНИЕ {path}: фид устарел ({'дата неизвестна' if age is None else f'{age:.1f} ч'}) → все товары сняты с наличия")
        o = unavailable(o)
    return cats.group(1).strip("\n"), o, s.count("<offer ")


def carry_over(prev, ids, cats_now):
    """Товары из прошлого общего фида, которых нет в новом → нет в наличии."""
    if not prev or not os.path.exists(prev):
        return None
    try:
        s = open(prev, encoding="utf-8").read()
    except OSError:
        return None
    gone = [o for o in re.findall(r"<offer .*?</offer>", s, re.S)
            if re.search(r'<offer id="([^"]+)"', o).group(1) not in ids]
    if not gone:
        return None
    have = set(re.findall(r'<category id="([^"]+)"', cats_now))
    need = set(re.findall(r"<categoryId>([^<]+)</categoryId>", "".join(gone)))
    old_cats = {re.search(r'id="([^"]+)"', c).group(1): c
                for c in re.findall(r"<category [^>]*>.*?</category>", s, re.S)}
    add, todo = [], list(need)
    while todo:  # категория товара и все её родители
        c = todo.pop()
        if c in have or c not in old_cats:
            continue
        have.add(c)
        add.append(old_cats[c])
        par = re.search(r'parentId="([^"]+)"', old_cats[c])
        if par:
            todo.append(par.group(1))
    return "\n".join(add), unavailable("\n".join(gone)), len(gone)


def main():
    args = sys.argv[1:]
    prev = ""
    if "--prev" in args:
        i = args.index("--prev")
        prev = args[i + 1] if i + 1 < len(args) else ""
        del args[i:i + 2]
    out, feeds = args[0], args[1:]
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
    carry = carry_over(prev, set(ids), "\n".join(cats))
    if carry:
        cats.append(carry[0])
        offs.append(carry[1])
        total += carry[2]
        print(f"Пропавшие с прошлого раза: {carry[2]} товаров → нет в наличии")
    if len(ids) != len(set(ids)):
        raise SystemExit("Повторяются id товаров между фидами")
    date = datetime.now(KIEV).strftime("%Y-%m-%d %H:%M")
    with open(out, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write(f'<yml_catalog date="{date}">\n<shop>\n<name>Rovex Parts</name>\n')
        f.write('<currencies><currency id="UAH" rate="1"/></currencies>\n<categories>\n')
        f.write("\n".join(cats) + "\n</categories>\n<offers>\n")
        f.write("\n".join(offs) + "\n</offers>\n</shop>\n</yml_catalog>\n")
    print(f"Итого {total} товаров → {out}")


if __name__ == "__main__":
    main()
