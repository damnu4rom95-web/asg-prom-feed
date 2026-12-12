"""Берёт XML-выгрузку Romax (кабинет b2b.romaxgroup.com.ua → «XML вивантаження», цена «ваша ціна +0%»)
и собирает YML-фид для автоимпорта Prom.ua по тем же правилам, что и ASG.
Готовый фид для Прома: https://raw.githubusercontent.com/damnu4rom95-web/asg-prom-feed/feed-romax/romax.yml

Секреты (Settings → Secrets and variables → Actions → Secrets):
  ROMAX_XML_URL — выгрузка «Rovex — Prom (закупка, GitHub)»: закупочные цены, поэтому только в секретах.
  ROMAX_RRP_URL — выгрузка «Rovex — РРЦ (GitHub)»: те же товары с РРЦ.
Цена на Проме = РРЦ Romax; в фид идут только товары со скидкой от РРЦ не меньше ROMAX_MIN_DISCOUNT (30%).
Переменные (там же → Variables), все необязательные:
  ROMAX_SECTIONS  главные разделы Romax через запятую (по умолчанию все)
  PROM_LIMIT      лимит товаров пакета Прома (по умолчанию 10000)
  PROM_OWN        своих товаров на Проме + запас (по умолчанию 600)
"""
import math
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from xml.sax.saxutils import escape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import texts  # noqa: E402

URL = os.environ.get("ROMAX_XML_URL", "").strip()
RRP_URL = os.environ.get("ROMAX_RRP_URL", "").strip()  # вторая выгрузка Romax: те же товары с РРЦ
# Romax (Андрей, 12.12.2026): продаём по РРЦ Romax и только товары, где закупка дешевле РРЦ хотя бы на 30%.
# Наценка +50% (общее правило) здесь не годится: у Romax скидка от РРЦ ~20–25%, +50% выходит дороже рынка.
MIN_DISCOUNT = float(os.environ.get("ROMAX_MIN_DISCOUNT") or 30)  # %, скидка от РРЦ не меньше
SECTIONS = {s.strip().lower() for s in (os.environ.get("ROMAX_SECTIONS") or "").split(",") if s.strip()}
PROM_LIMIT = int(os.environ.get("PROM_LIMIT") or 10000)
PROM_OWN = int(os.environ.get("PROM_OWN") or 600)  # 449 своих товаров + запас
OUT = sys.argv[1] if len(sys.argv) > 1 else "out/romax.yml"
PREV = sys.argv[2] if len(sys.argv) > 2 else ""  # прошлый фид Romax: пропавшие товары → «нет в наличии»
ASG = sys.argv[3] if len(sys.argv) > 3 else ""  # текущий фид ASG: сколько места он занимает на Проме
PREFIX = "ROMAX-"
ROOT_CAT = "910000000"  # главная группа «Ромакс» на Проме
CAT_BASE = 910000000  # id групп Romax сдвинуты, чтобы не пересечься с группами ASG
# Бренды, которые Пром пишет по-другому: {"НАПИСАНИЕ ROMAX": "как в справочнике Прома"}
BRAND_ALIAS = {"HOGERT": "Hogert Technik", "HÖGERT": "Hogert Technik", "HOEGERT": "Hogert Technik",
               "WD40": "WD-40", "WD 40": "WD-40",
               "OBOR": "Greys"}  # Obor — модель покрышек Greys, не бренд


def _load_unknown():
    # Бренды, которых нет в справочнике Прома: бренд в карточке оставляем,
    # но не шлём «Код запчасти»/«Производитель», иначе ошибка «Неизвестный производитель»
    out = set()
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
    for fn in ("prom_unknown_brands.txt", "prom_unknown_brands_romax.txt"):
        try:
            with open(os.path.join(base, fn), encoding="utf-8") as f:
                out |= {l.strip().upper() for l in f if l.strip() and not l.startswith("#")}
        except FileNotFoundError:
            pass
    return out


PROM_UNKNOWN = _load_unknown()
# Укр. слова, которые встречаются в русских названиях Romax (дополнение к общему словарю)
_UA_RU_ROMAX = {"стрічка": "лента", "ягідный": "ягодный", "гріпсы": "грипсы", "універсальный": "универсальный",
                "крило": "крыло", "заднє": "заднее", "велосипедне": "велосипедное", "сідло": "седло",
                "чорне": "черное"}


def ru_name(n):
    n = texts.to_ru(n)
    n = re.sub(r"[А-Яа-яЁёІіЇїЄєҐґ']+", lambda m: _keep_case(m.group(0), _UA_RU_ROMAX.get(m.group(0).lower())), n)
    return dedupe_code(n)


def _keep_case(w, r):
    if not r:
        return w
    return r[0].upper() + r[1:] if w[0].isupper() else r


def dedupe_code(n):
    """«… (GR70210) (GR70210)» и «… GR19910 (GR19910)» → артикул один раз в конце."""
    m = re.search(r"\(([^()]{1,40})\)\s*$", n)
    if not m:
        return n
    code = m.group(1)
    body = n[:m.start()].rstrip()
    body = re.sub(r"(\s*\(?%s\)?)+$" % re.escape(code), "", body).rstrip(" ,")
    return f"{body} ({code})"


NAME_MAX = 130  # Пром обрезает названия длиннее 130 символов


def fit_name(n, limit=NAME_MAX):
    """Укоротить название до limit по целому слову, сохранив артикул «(…)» в конце."""
    n = re.sub(r"\s+", " ", n).strip()
    if len(n) <= limit:
        return n
    m = re.search(r"\s(\([^()]{1,40}\))$", n)
    tail = " " + m.group(1) if m else ""
    body = n[: m.start()] if m else n
    room = limit - len(tail)
    cut_ = body[:room + 1]
    if " " in cut_:
        cut_ = cut_[: cut_.rfind(" ")]
    cut_ = cut_[:room].rstrip(" ,.;:-–/(")
    return cut_ + tail


_RU_UA = {}
# Свой словарь рус → укр по словам из названий Romax (data/ru_ua_romax.txt) главнее обратного словаря ASG
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "ru_ua_romax.txt"), encoding="utf-8") as _f:
    for _line in _f:
        if "=" in _line:
            _k, _v = _line.rstrip("\n").split("=", 1)
            _RU_UA[_k.strip().lower()] = _v.strip()
for _ua, _ru in texts._DICT.items():
    if _ru and " " not in _ru:
        _RU_UA.setdefault(_ru.lower(), _ua)


def to_ua(t):
    """Пословный перевод рус → укр по тому же словарю (обратно); неизвестные слова остаются."""
    def rep(m):
        w = m.group(0)
        if m.start() and t[m.start() - 1].isdigit():
            return w  # «5000К», «12В», «35мм»: единицы после числа не переводим
        r = _RU_UA.get(w.lower())
        if not r:
            return w
        if w.isupper() and len(w) > 1:
            return r.upper()
        return r[0].upper() + r[1:] if w[0].isupper() else r
    return re.sub(r"[А-Яа-яЁёІіЇїЄєҐґ'’]+", rep, t or "")


def cut(t, n=2500):
    """Описание не длиннее n знаков, по концу предложения: иначе фид не влезает в GitHub."""
    if len(t) <= n:
        return t
    t = t[:n]
    i = max(t.rfind(". "), t.rfind(".\n"))
    return t[: i + 1] if i > n // 2 else t


_BOX = re.compile(r"\s*[(\[]?\s*\d+\s*шт\.?\s*/\s*(?:ящ|уп|кор|пач)[а-яіїє]*\.?\s*[)\]]?", re.I)


def no_box(name):
    """Продаём поштучно (Андрей 12.12): «(18шт./ящ.)» из названия убираем."""
    return re.sub(r"\s{2,}", " ", _BOX.sub("", name or "")).strip(" -,")


def load_rrp():
    if not RRP_URL:
        sys.exit("Не задан секрет ROMAX_RRP_URL (выгрузка Romax с РРЦ)")
    return {off.get("id", ""): num(text(off, "price")) for off in ET.fromstring(download(RRP_URL)).iter("offer")}


def num(v):
    try:
        return float(str(v).replace(",", ".").replace(" ", "").replace("\xa0", ""))
    except (TypeError, ValueError):
        return 0.0


def clean_brand(b):
    b = re.sub(r"\s+", " ", b or "").strip()
    return BRAND_ALIAS.get(b.upper(), b)


def download(url=None):
    url = url or URL
    if not url:
        sys.exit("Не задан секрет ROMAX_XML_URL")
    last = None
    for i in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (feed-builder)"})
            with urllib.request.urlopen(req, timeout=300) as r:
                data = r.read()
            if b"<offer" not in data:
                raise ValueError("в выгрузке нет товаров")
            return data
        except Exception as e:  # noqa: BLE001
            last = e
            print(f"Romax не отдал выгрузку ({e}), повтор через {30 * (i + 1)} с")
            time.sleep(30 * (i + 1))
    sys.exit(f"Выгрузка Romax недоступна: {last}")


def text(el, *tags):
    for t in tags:
        v = el.findtext(t)
        if v and v.strip():
            return v.strip()
    return ""


def strip_html(s):
    s = re.sub(r"<br\s*/?>|</p>|</li>", "\n", s or "", flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n", s).strip()


def prom_count(path):
    """Сколько товаров в фиде (ASG): они занимают место в пакете Прома."""
    if not path or not os.path.exists(path):
        return 0
    try:
        return sum(1 for _ in ET.parse(path).getroot().iter("offer"))
    except ET.ParseError:
        return 0


def description(lang, name, brand, article, params, desc):
    ua = lang == "ua"
    if not ua:
        params = [(texts.to_ru(k), texts.to_ru(v)) for k, v in params]
    rows = [("Бренд", brand), ("Артикул", article)] + params[:25]
    out = [f"<h2>{escape(name)}</h2>"]
    if desc:
        out.append("<p>" + escape(desc).replace("\n", "<br>") + "</p>")
    elif brand:
        out.append(f"<p>{escape(name)} — товар бренду {escape(brand)}.</p>" if ua else f"<p>{escape(name)} — товар бренда {escape(brand)}.</p>")
    out.append("<h3>Характеристики</h3><table><tbody>")
    out += [f"<tr><td><b>{escape(k)}</b></td><td>{escape(v)}</td></tr>" for k, v in rows if k and v]
    out.append("</tbody></table>")
    out.append("<h3>" + ("Чому варто купити у нас" if ua else "Почему стоит купить у нас") + "</h3><ul>")
    pts = (["Товар від перевіреного постачальника", "Актуальні ціна та наявність, оновлення кожні 4 години",
            "Швидка відправка по всій Україні", "Допоможемо з вибором — пишіть або телефонуйте"]
           if ua else
           ["Товар от проверенного поставщика", "Актуальные цена и наличие, обновление каждые 4 часа",
            "Быстрая отправка по всей Украине", "Поможем с выбором — пишите или звоните"])
    out += [f"<li>{x}</li>" for x in pts]
    out.append("</ul>")
    return "".join(out)


def main():
    root = ET.fromstring(download())
    rrp = load_rrp()
    cats = {}  # id → (название, родитель)
    for c in root.iter("category"):
        cid = c.get("id") or ""
        if cid:
            cats[cid] = ((c.text or "").strip(), c.get("parentId") or "")

    def top_of(cid):
        seen = set()
        while cats.get(cid, ("", ""))[1] in cats and cid not in seen:
            seen.add(cid)
            cid = cats[cid][1]
        return cats.get(cid, ("", ""))[0]

    costs = {}
    stats = {"всего": 0, "без цены": 0, "без фото": 0, "не тот раздел": 0}
    tops, offers = {}, {}
    fields = set()
    for off in root.iter("offer"):
        stats["всего"] += 1
        fields.update(ch.tag for ch in off)
        cost = num(text(off, "price"))
        pics = [p.text.strip() for p in off.findall("picture") if p.text and p.text.strip()][:10]
        cat = text(off, "categoryId")
        top = top_of(cat)
        costs[off.get("id", "")] = (cost, text(off, "vendor") or "Без бренду", top, cats.get(cat, ("", ""))[0])
        tops[top] = tops.get(top, 0) + 1
        if cost <= 0:
            stats["без цены"] += 1
            continue
        if not pics:
            stats["без фото"] += 1
            continue
        r = rrp.get(off.get("id", ""), 0)
        if r <= 0 or (1 - cost / r) * 100 < MIN_DISCOUNT:
            stats["скидка от РРЦ < %d%%" % MIN_DISCOUNT] = stats.get("скидка от РРЦ < %d%%" % MIN_DISCOUNT, 0) + 1
            continue
        if SECTIONS and top.lower() not in SECTIONS:
            stats["не тот раздел"] += 1
            continue
        article = text(off, "vendorCode", "article", "sku") or off.get("id", "")
        oid = PREFIX + re.sub(r"\s+", "", off.get("id") or article)
        qty_txt = text(off, "quantity_in_stock", "stock_quantity", "quantity", "count")
        avail = (off.get("available") or "true").lower() != "false"
        qty = int(num(qty_txt)) if qty_txt else (1 if avail else 0)
        if not avail:
            qty = 0
        params = []
        for p in off.findall("param"):
            k, v = (p.get("name") or "").strip(), (p.text or "").strip()
            if k and v and k not in ("Код запчасти", "Производитель", "Бренд"):
                params.append((k, v + (f" {p.get('unit')}" if p.get("unit") else "")))
        # У Romax в выгрузке для Прома название и описание бывают только на одном языке: второй переводим по словарю
        name_ru, name_ua = ru_name(text(off, "name")), text(off, "name_ua")  # у Romax в рус. названиях бывают укр. слова
        if not name_ua or name_ua == name_ru:
            name_ua = to_ua(name_ru)
        name_ua = dedupe_code(name_ua)
        desc_ru, desc_ua = cut(strip_html(text(off, "description"))), cut(strip_html(text(off, "description_ua")))
        if desc_ua == desc_ru:
            desc_ua = ""  # перевод словарём даёт суржик: в укр. описании только характеристики (они у Romax на укр.)
        if not desc_ru:
            desc_ru = texts.to_ru(desc_ua)
        offers[oid] = {
            "article": article, "brand": clean_brand(text(off, "vendor", "brand")), "cat": cat, "top": top,
            "price": math.ceil(r), "qty": max(qty, 0), "pics": pics, "params": params,
            "name_ua": fit_name(no_box(texts.unpack(name_ua))), "name_ru": fit_name(no_box(texts.unpack(name_ru))), "desc_ua": desc_ua, "desc_ru": desc_ru,
        }
    report = [f"Теги товара в выгрузке Romax: {sorted(fields)}",
              "Разделы Romax (с ценой, всего): " + ", ".join(f"{k} {v}" for k, v in sorted(tops.items(), key=lambda x: -x[1]))]
    if not offers:
        sys.exit("После фильтров не осталось ни одного товара, фид не обновляю")

    # Товары из прошлого фида, которых Romax больше не отдаёт (нет остатка и т.п.): «нет в наличии».
    kept = {}
    if PREV and os.path.exists(PREV):
        try:
            prev_root = ET.parse(PREV).getroot()
            # Фиды до 12.12 13:30 были пробными (все 6 463 товара, на Пром не грузились): их не учитываем
            if (prev_root.get("date") or "") < "2026-12-12 13:30":
                prev_root = ET.Element("x")
            for off in prev_root.iter("offer"):
                oid = off.get("id", "")
                # Было в фиде (а значит, на Проме), теперь нет: Romax не отдаёт или скидка стала < 30% → «нет в наличии»
                if oid.startswith(PREFIX) and oid not in offers:
                    kept[oid] = {"keep": off}
        except ET.ParseError:
            print("Прошлый фид не читается, пропускаю")

    # Потолок пакета Прома: свои товары + ASG + Romax не больше лимита.
    asg = prom_count(ASG)
    room = max(PROM_LIMIT - PROM_OWN - asg - len(kept), 0)
    report.append(f"Лимит Прома {PROM_LIMIT}: своих с запасом {PROM_OWN}, ASG {asg}, пропавших Romax {len(kept)} → места {room}")
    if len(offers) > room:
        report.append(f"Не влезло, отрезаны самые дешёвые: {len(offers) - room}")
        offers = dict(sorted(offers.items(), key=lambda x: -x[1]["price"])[:room])
    in_stock = sum(1 for o in offers.values() if o["qty"] > 0)
    used = {}
    for o in offers.values():
        used[o["top"]] = used.get(o["top"], 0) + 1
    offers.update(kept)
    write_yml(offers, cats)
    margin_report(costs, rrp)
    report += ["По разделам в фиде: " + ", ".join(f"{k} {v}" for k, v in sorted(used.items(), key=lambda x: -x[1])),
               "Итог: " + ", ".join(f"{k}: {v}" for k, v in stats.items())
               + f", в фиде: {len(offers)}, в наличии: {in_stock}, пропало у Romax: {len(kept)}, место на Проме: {room}"]
    print("\n".join(report))
    with open(os.path.join(os.path.dirname(OUT) or ".", "romax_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")


def margin_report(costs, rrp):
    """Скидка Romax от РРЦ (1 − закупка/РРЦ) по брендам, разделам и группам: где есть смысл продавать по РРЦ."""
    rows = []
    for oid, (cost, brand, top, cat) in costs.items():
        r = rrp.get(oid, 0)
        if cost > 0 and r > 0:
            rows.append((1 - cost / r, r, brand, top, cat))
    lines = [f"Товаров с закупкой и РРЦ: {len(rows)}",
             f"Скидка от РРЦ ≥30%: {sum(1 for d, *_ in rows if d >= 0.30)}, ≥25%: {sum(1 for d, *_ in rows if d >= 0.25)}",
             f"Из них (≥30%) с РРЦ от 1000 грн: {sum(1 for d, r, *_ in rows if d >= 0.30 and r >= 1000)}", ""]

    def table(title, idx):
        g = {}
        for row in rows:
            g.setdefault(row[idx], []).append(row)
        lines.append(f"== {title}: товаров | средняя скидка | медиана | ≥30% шт. | ≥30% и РРЦ≥1000 шт. ==")
        for k, v in sorted(g.items(), key=lambda x: -sum(1 for d, *_ in x[1] if d >= 0.30)):
            ds = sorted(d for d, *_ in v)
            lines.append(f"{k} | {len(v)} | {sum(ds) / len(ds):.0%} | {ds[len(ds) // 2]:.0%} | "
                         f"{sum(1 for d in ds if d >= 0.30)} | {sum(1 for d, r, *_ in v if d >= 0.30 and r >= 1000)}")
        lines.append("")
    table("Разделы", 3)
    table("Бренды", 2)
    table("Группы", 4)
    with open(os.path.join(os.path.dirname(OUT) or ".", "romax_margin.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines[:3]))


def cat_id(cid):
    return str(CAT_BASE + int(cid)) if cid.isdigit() and int(cid) < 10000000 else "rx" + cid


def write_yml(offers, cats):
    now = datetime.now(timezone(timedelta(hours=2))).strftime("%Y-%m-%d %H:%M")
    os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(f'<?xml version="1.0" encoding="UTF-8"?>\n<yml_catalog date="{now}">\n<shop>\n')
        f.write('<name>Rovex</name>\n<currencies><currency id="UAH" rate="1"/></currencies>\n<categories>\n')
        # Все группы Romax внутри одной главной группы «Ромакс»: на Проме их легко найти и удалить разом.
        f.write(f'<category id="{ROOT_CAT}">Ромакс</category>\n')
        for cid, (name, parent) in cats.items():
            pid = cat_id(parent) if parent in cats else ROOT_CAT
            f.write(f'<category id="{cat_id(cid)}" parentId="{pid}">{escape(name)}</category>\n')
        f.write("</categories>\n<offers>\n")
        for oid, o in offers.items():
            if "keep" in o:
                el = o["keep"]
                el.set("available", "false")
                q = el.find("quantity_in_stock")
                if q is not None:
                    q.text = "0"
                f.write(ET.tostring(el, encoding="unicode").strip() + "\n")
                continue
            avail = "true" if o["qty"] > 0 else "false"
            f.write(f'<offer id="{escape(oid)}" available="{avail}">\n')
            f.write(f"<name>{escape(o['name_ru'])}</name>\n<name_ua>{escape(o['name_ua'])}</name_ua>\n")
            f.write(f"<price>{o['price']}</price>\n<currencyId>UAH</currencyId>\n")
            if o["cat"] in cats:
                f.write(f"<categoryId>{cat_id(o['cat'])}</categoryId>\n")
            for u in o["pics"]:
                f.write(f"<picture>{escape(u)}</picture>\n")
            if o["brand"]:
                f.write(f"<vendor>{escape(o['brand'])}</vendor>\n")
            f.write(f"<vendorCode>{escape(oid)}</vendorCode>\n")
            f.write(f"<quantity_in_stock>{o['qty']}</quantity_in_stock>\n")
            # «Код запчасти» и «Производитель» — только для брендов, которые есть в справочнике Прома
            if o["brand"] and o["brand"].upper() not in PROM_UNKNOWN:
                f.write(f'<param name="Код запчасти">{escape(o["article"])}</param>\n')
                f.write(f'<param name="Производитель">{escape(o["brand"])}</param>\n')
            for k, v in o["params"]:
                f.write(f'<param name="{escape(k, {chr(34): "&quot;"})}">{escape(v)}</param>\n')
            cat_ua = cats.get(o["cat"], ("", ""))[0]
            d_ru = description("ru", o["name_ru"], o["brand"], o["article"], o["params"], o["desc_ru"])
            d_ua = description("ua", o["name_ua"], o["brand"], o["article"], o["params"], o["desc_ua"])
            f.write(f"<description><![CDATA[{d_ru.replace(']]>', '')}]]></description>\n")
            f.write(f"<description_ua><![CDATA[{d_ua.replace(']]>', '')}]]></description_ua>\n")
            kw_ru = texts.keywords("ru", o["name_ru"], o["brand"], o["article"], texts.to_ru(cat_ua), o["desc_ru"])
            kw_ua = texts.keywords("ua", o["name_ua"], o["brand"], o["article"], cat_ua, o["desc_ua"])
            f.write(f"<keywords>{escape(kw_ru)}</keywords>\n<keywords_ua>{escape(kw_ua)}</keywords_ua>\n")
            f.write("</offer>\n")
        f.write("</offers>\n</shop>\n</yml_catalog>\n")


if __name__ == "__main__":
    main()
