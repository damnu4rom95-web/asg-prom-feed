"""Склеивает фиды поставщиков (ASG, Romax, BM Parts, Автотехникс, Юник Трейд, Техномир, Vesna Auto) в один файл для Прома.

Пром в автообновлении импорта держит только одну ссылку, поэтому все поставщики
идут одним файлом. id категорий и товаров у поставщиков не пересекаются
(ASG: свои id, Romax: 910000000+, BM Parts: 920000000+, Автотехникс: 930000000+, Юник Трейд: 940000000+,
Техномир: 950000000+, Vesna Auto: 960000000+, tовары ASG-…, ROMAX-…, BM-…, AT-…, UTR-…, TM-…, VA-…).

python scripts/combine_feeds.py out/all.yml prom.yml romax.yml [...] [--prev old_all.yml]
--prev: прошлый общий фид. Товары, которые были в нём, а в новом пропали (фид поставщика
не скачался или товар исчез у поставщика), остаются в файле с «нет в наличии»: Пром при
«отсутствующие — без изменений» иначе оставил бы их в наличии.

Правило Андрея (14.12.2026): товары, где заработок с продажи < 100 грн, не продаём. Сборщики поставщиков
перечисляют их в комментарии «<!-- low-profit: … -->» в конце своего фида. Здесь такие товары, товары из
data/prom_exclude.txt (отбор под лимит Прома, 22.12.2026) и те, что уже были в группе на удаление и не вернулись
в продажу, переносятся в группу «На видалення»
без наличия, чтобы Андрей удалил их на Проме разом. Через DEL_HOLD_H часов (по умолчанию 26: хватает на ночной
импорт Прома, который меняет группы) они пропадают из файла, чтобы удалённые на Проме не создавались заново.
Когда товары попали в группу, хранится в комментарии «<!-- del-since: id=время … -->» общего фида.
"""
import os
import re
import sys
from datetime import datetime, timedelta, timezone

KIEV = timezone(timedelta(hours=2))
# Если фид поставщика не обновлялся дольше этого (часов), все его товары снимаются с наличия:
# чтобы на Проме не заказали то, чего уже нет (штрафы за отмены). Сборка идёт каждые 4 ч.
MAX_AGE_H = float(os.environ.get("MAX_FEED_AGE_H") or 9)
DEL_CAT = "990000000"
DEL_NAME = "На видалення"
DEL_HOLD_H = float(os.environ.get("DEL_HOLD_H") or 26)
DEL_FORGET_D = 60  # через столько дней id забываем


def _deleted_before():
    """data/prom_deleted_before.txt: время (unix), до которого Андрей уже удалил группу на Проме.
    Товары, попавшие в группу раньше, сразу убираем из файла, не ждём DEL_HOLD_H."""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "prom_deleted_before.txt")
    try:
        for ln in open(p, encoding="utf-8"):
            ln = ln.strip()
            if ln.isdigit():
                return int(ln)
    except OSError:
        pass
    return 0


DELETED_BEFORE = _deleted_before()


def excluded():
    """data/prom_exclude.txt: товары, которые решили не выставлять (отбор под лимит Прома, дубли поставщиков)."""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "prom_exclude.txt")
    try:
        with open(p, encoding="utf-8") as f:
            return {ln.strip() for ln in f if ln.strip() and not ln.startswith("#")}
    except OSError:
        return set()


def low_ids(path):
    try:
        s = open(path, encoding="utf-8").read()
    except OSError:
        return set()
    return {i for m in re.findall(r"<!-- low-profit:([^>]*?)-->", s) for i in m.split()}


def _q(oid):
    """«-» в id кодируем: «--» внутри XML-комментария запрещено (напр. AT-TL-COOL-CAR--37-1L), иначе фид битый."""
    return oid.replace("%", "%25").replace("-", "%2D")


def _unq(oid):
    return oid.replace("%2D", "-").replace("%25", "%")


def del_state(prev):
    """{id: unix-время, когда товар попал в группу на удаление} из прошлого общего фида."""
    try:
        s = open(prev, encoding="utf-8").read()
    except (OSError, TypeError):
        return {}
    st = {}
    for m in re.findall(r"<!-- del-since:([^>]*?)-->", s):
        for kv in m.split():
            k, _, v = kv.rpartition("=")
            if k and v.isdigit():
                st[_unq(k)] = int(v)
    return st


def to_delete_group(offers_xml, low, state, now):
    """Убранные по правилу 100 грн → группа на удаление без наличия; старше DEL_HOLD_H — из файла вон."""
    out, moved, dropped, new_state, seen = [], 0, 0, {}, set()
    for o in re.findall(r"<offer .*?</offer>", offers_xml, re.S):
        oid = re.search(r'<offer id="([^"]+)"', o).group(1)
        seen.add(oid)
        active = 'available="true"' in o and not re.search(r"<quantity_in_stock>0</quantity_in_stock>", o)
        if oid in low or (oid in state and not active):
            since = state.get(oid, now)
            new_state[oid] = since
            if now - since >= DEL_HOLD_H * 3600 or since <= DELETED_BEFORE:
                dropped += 1
                continue
            o = re.sub(r"<categoryId>[^<]*</categoryId>", f"<categoryId>{DEL_CAT}</categoryId>", unavailable(o))
            moved += 1
        out.append(o)
    # Ушедшие из всех фидов помним ещё DEL_FORGET_D дней, чтобы не вернулись через «пропавшие с прошлого раза»
    for oid, since in state.items():
        if oid not in seen and now - since < DEL_FORGET_D * 86400:
            new_state[oid] = since
    return "\n".join(out), moved, dropped, new_state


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
    low = set().union(*(low_ids(p) for p in feeds)) if feeds else set()
    low |= excluded()
    state = del_state(prev)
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
    now = int(datetime.now(KIEV).timestamp())
    body, moved, dropped, state = to_delete_group("\n".join(offs), low, state, now)
    offs = [body]
    total -= dropped
    if not moved:  # группа пустая (её могли принести «пропавшие с прошлого раза»): не держим в файле
        cats = [re.sub(rf'<category id="{DEL_CAT}"[^>]*>[^<]*</category>\n?', "", c) for c in cats]
    elif f'<category id="{DEL_CAT}"' not in "\n".join(cats):
        cats.append(f'<category id="{DEL_CAT}">{DEL_NAME}</category>')
    print(f"На удаление: в группе «{DEL_NAME}» {moved}, убрано из файла (старше {DEL_HOLD_H:g} ч) {dropped}")
    date = datetime.now(KIEV).strftime("%Y-%m-%d %H:%M")
    with open(out, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write(f'<yml_catalog date="{date}">\n<shop>\n<name>Rovex Parts</name>\n')
        f.write('<currencies><currency id="UAH" rate="1"/></currencies>\n<categories>\n')
        f.write("\n".join(cats) + "\n</categories>\n<offers>\n")
        f.write("\n".join(offs) + "\n</offers>\n</shop>\n</yml_catalog>\n")
        if state:
            f.write("<!-- del-since: " + " ".join(f"{_q(k)}={v}" for k, v in sorted(state.items())) + " -->\n")
    import xml.etree.ElementTree as ET
    try:
        ET.parse(out)  # битый XML Пром не примет: лучше упасть и оставить прошлый фид
    except ET.ParseError as e:
        raise SystemExit(f"Общий фид получился битым XML: {e}")
    print(f"Итого {total} товаров → {out}")


if __name__ == "__main__":
    main()
