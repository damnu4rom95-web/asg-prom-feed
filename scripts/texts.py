"""Тексты для Прома на двух языках: перевод названий, описание по шаблону, поисковые запросы (теги)."""
import html
import os
import re

_DICT = {}
with open(os.path.join(os.path.dirname(__file__), "..", "data", "ua_ru.txt"), encoding="utf-8") as f:
    for line in f:
        if "=" in line:
            k, v = line.rstrip("\n").split("=", 1)
            _DICT[k.strip().lower()] = v.strip()

_WORD = re.compile(r"[А-Яа-яІіЇїЄєҐґ'’]+")
# Марки авто, которые встречаются в описаниях ASG (применяемость)
_MAKES = ["ACURA", "ALFA ROMEO", "AUDI", "BMW", "BYD", "CHERY", "CHEVROLET", "CHRYSLER", "CITROEN", "DACIA",
          "DAEWOO", "DAF", "DODGE", "FIAT", "FORD", "GEELY", "GREAT WALL", "HONDA", "HYUNDAI", "INFINITI", "IVECO",
          "JAGUAR", "JEEP", "KIA", "LAND ROVER", "LEXUS", "MAN", "MAZDA", "MERCEDES", "MB", "MINI", "MITSUBISHI",
          "NISSAN", "OPEL", "PEUGEOT", "PORSCHE", "RENAULT", "SCANIA", "SEAT", "SKODA", "SMART", "SSANGYONG",
          "SUBARU", "SUZUKI", "TESLA", "TOYOTA", "VAZ", "VOLVO", "VW", "VOLKSWAGEN", "ZAZ", "LADA", "DAEWOO"]
_MAKE_RE = re.compile(r"\b(" + "|".join(re.escape(m) for m in sorted(set(_MAKES), key=len, reverse=True)) + r")\b", re.I)
_MAKE_NAME = {"MB": "MERCEDES", "VW": "VOLKSWAGEN"}


def unpack(name):
    """Упаковка: «4X4L» → «4L», «1Lx12» → «1L», «(x4)» убрать."""
    c = re.sub(r"\b\d+\s*[xх]\s*(\d+(?:[.,]\d+)?\s*(?:L|Л|KG|КГ|ML|МЛ)\b)", r"\1", name or "", flags=re.I)
    c = re.sub(r"(\d(?:L|KG|ML))\s*[xх]\s*\d+\b", r"\1", c, flags=re.I)
    c = re.sub(r"\(\s*[xх]\s*\d+\s*\)|(?<=\s)[xх]\s*\d+(?=\s|$)", " ", c, flags=re.I)
    return re.sub(r"\s+", " ", c).strip()


def to_ru(text):
    """Пословный перевод укр → рус по словарю; неизвестные слова остаются как есть."""
    def rep(m):
        w = m.group(0)
        low = w.lower()
        # «до» перед числом/годом — это «до», а не «для»
        if low == "до" and re.match(r"\s*\d", text[m.end():m.end() + 3]):
            return w
        r = _DICT.get(low)
        if not r:
            return w
        if w.isupper() and len(w) > 1:
            return r.upper()
        if w[0].isupper():
            return r[0].upper() + r[1:]
        return r
    return _WORD.sub(rep, text or "")


def makes(desc):
    found = []
    for mm in _MAKE_RE.finditer(desc or ""):
        if re.match(r"[\s-]*(\d{3}|LL)", (desc or "")[mm.end():mm.end() + 5]):
            continue  # допуск «VW 504.00», «MB 229.5», а не марка
        m = mm.group(1)
        n = _MAKE_NAME.get(m.upper(), m.upper())
        if n not in found:
            found.append(n)
    return found[:5]


# Тип товара по главной группе ASG, если из названия не понять
_TOP_KIND = {
    "Акумуляторні батареї": ("акумулятор", "аккумулятор"),
    "Мастильні матеріали": ("мастило", "смазка"),
    "Фільтри": ("фільтр", "фильтр"),
    "Автохімія": ("автохімія", "автохимия"),
    "Експлуатаційні рідини": ("технічна рідина", "техническая жидкость"),
    "Аксесуари": ("автоаксесуари", "автоаксессуары"),
    "Фарби, матеріали": ("автофарба", "автокраска"),
}


def top_kind(lang, top, name):
    pair = _TOP_KIND.get(top or "")
    if not pair:
        return ""
    w = pair[0] if lang == "ua" else pair[1]
    return "" if w.split()[0][:5].lower() in (name or "").lower() else w


def oil_kind(lang, name):
    up = (name or "").upper()
    visc = re.findall(r"\b\d{1,2}W-?\d{2}\b", up)
    ua = lang == "ua"
    if re.search(r"COOLANT|ANTIFREEZE|АНТИФРИЗ|\bG1[1-3]\+*", up):
        return "антифриз"
    if re.search(r"\bATF\b|DEXRON|\bCVT\b", up):
        return "олива для АКПП" if ua else "масло для АКПП"
    if visc and re.match(r"(70|75|80|85|90)W", visc[0]):
        return "трансмісійна олива" if ua else "трансмиссионное масло"
    if visc:
        return "моторна олива" if ua else "моторное масло"
    return ""


BOX = re.compile(r"\s*[(\[]?\s*\d+\s*шт\.?\s*/\s*(?:ящ|уп|кор|пак|бл)[а-яіїє]*\.?\s*[)\]]?", re.I)


def nobox(s):
    """Продаём поштучно: убираем «(18шт./ящ.)», «(160шт/ящ)» и т.п."""
    return re.sub(r"[ \t]{2,}", " ", BOX.sub("", s or "")).strip()


def title(lang, name, top=""):
    """Если в названии нет слов, что это за товар, ставим тип впереди: «Акумулятор 60 Ah/12V …», «Моторна олива Castrol …»."""
    name = unpack(re.sub(r"\bNEW!*|!{2,}", " ", name or ""))
    if kind(name):
        return name
    t = (oil_kind(lang, name) if top == "Мастильні матеріали" else "") or top_kind(lang, top, name)
    if not t:
        return name
    return t[:1].upper() + t[1:] + " " + name.strip()


def battery(lang, name):
    """«60 Ah/12V … (1) Euro» → ёмкость, полярность."""
    m = re.search(r"(\d{2,3})\s*[AА][hч]", name or "", re.I)
    if not m:
        return []
    ah = m.group(1)
    ua = lang == "ua"
    a = "акумулятор" if ua else "аккумулятор"
    out = [f"{a} {ah}Ah", f"{a} {ah} Ah 12V", f"{a} {ah} А/год" if ua else f"{a} {ah} Ач",
           f"{a} автомобільний {ah}Ah" if ua else f"{a} автомобильный {ah}Ah", "АКБ " + ah + "Ah"]
    pol = re.search(r"\((0|1)\)", name)
    if pol:
        out.append((f"{a} {ah}Ah зворотна полярність" if pol.group(1) == "0" else f"{a} {ah}Ah пряма полярність") if ua else
                   (f"{a} {ah}Ah обратная полярность" if pol.group(1) == "0" else f"{a} {ah}Ah прямая полярность"))
    return out


def _p(s):
    return html.escape(s, quote=False)


def _facts(lang, name, desc):
    ua = lang == "ua"
    up = (name or "").upper()
    f = []
    v = re.findall(r"\b(\d{1,2}W-?\d{2})\b", up)
    if v:
        f.append(("В'язкість" if ua else "Вязкость", v[0]))
    m = re.search(r"\b(\d+(?:[.,]\d+)?)\s*(L|Л|KG|КГ|ML|МЛ)\b", up)
    if m:
        unit = {"L": "л", "Л": "л", "KG": "кг", "КГ": "кг", "ML": "мл", "МЛ": "мл"}[m.group(2)]
        f.append(("Об'єм / вага" if ua else "Объем / вес", f"{m.group(1)} {unit}"))
    m = re.search(r"(\d{2,3})\s*[AА][HЧ]", up)
    if m:
        f.append(("Ємність" if ua else "Емкость", f"{m.group(1)} А·год" if ua else f"{m.group(1)} А·ч"))
        if "12V" in up:
            f.append(("Напруга" if ua else "Напряжение", "12 В"))
        p = re.search(r"\((0|1)\)", name)
        if p:
            f.append(("Полярність" if ua else "Полярность",
                      ("зворотна (+ справа)" if p.group(1) == "0" else "пряма (+ зліва)") if ua else
                      ("обратная (+ справа)" if p.group(1) == "0" else "прямая (+ слева)")))
    specs = re.findall(r"\b(?:API|ACEA|ILSAC|JASO)[\s-]?[A-Z0-9][\w./-]{0,8}", desc or "")
    if specs:
        f.append(("Специфікації" if ua else "Спецификации", ", ".join(dict.fromkeys(x.strip(" ,.") for x in specs[:6]))))
    mk = makes(desc)
    if mk:
        f.append(("Марки авто" if ua else "Марки авто", ", ".join(mk)))
    return f


# Бренды автопроизводителей: их запчасти — оригинал
_OEM = {"BMW", "MINI", "PSA", "PEUGEOT", "CITROEN", "VAG", "VW", "VOLKSWAGEN", "AUDI", "SKODA", "SEAT", "MERCEDES",
        "MERCEDES-BENZ", "MB", "FORD", "TOYOTA", "LEXUS", "HYUNDAI", "KIA", "HYUNDAI/KIA", "MOBIS", "RENAULT", "NISSAN",
        "OPEL", "GM", "GENERAL MOTORS", "HONDA", "MAZDA", "MITSUBISHI", "SUBARU", "SUZUKI", "VOLVO", "LAND ROVER",
        "JAGUAR", "FIAT", "CHRYSLER", "MOPAR", "PORSCHE", "INFINITI", "CHEVROLET", "DACIA", "ALFA ROMEO", "JEEP"}

# Оформление «вариант C» (выбран Андреем 14.12, проверен на Проме: таблицы с заливкой и inline-стили Пром оставляет)
_INK, _ACC, _GREY = "#1d2939", "#f79009", "#e4e7ec"


def _pairs(text):
    """«Місткість: 1 л, Пляшка , Специфікація: AF Alu , Специфікація: AS» → [(Місткість, 1 л, Пляшка), (Специфікація, AF Alu, AS)]."""
    parts = [x.strip() for x in re.split(r"\s,\s|\n", text or "") if x.strip()]
    if len(parts) < 2 or sum(1 for x in parts if re.match(r"[^:]{2,40}:\s*\S", x)) < len(parts) / 2:
        return []
    rows, last = {}, None
    for x in parts:
        m = re.match(r"([^:]{2,40}):\s*(.+)", x)
        if m:
            last = m.group(1).strip()
            rows.setdefault(last, []).append(m.group(2).strip(" ,"))
        elif last:
            rows[last].append(x.strip(" ,"))
    return [(k, ", ".join(dict.fromkeys(v))[:300]) for k, v in rows.items()]


def card(lang, title, chips, lead, rows, about, tip, feats, q=""):
    """HTML описания: тёмная шапка, 4 плитки, текст, таблица характеристик, описание, блок-подсказка, преимущества."""
    ua = lang == "ua"
    td = "padding:8px 10px;border:1px solid " + _GREY
    out = [f'<table style="width:100%;border-collapse:collapse"><tbody><tr><td style="background:{_INK};color:#ffffff;padding:14px 16px">'
           f'<span style="color:{_ACC};font-size:12px;letter-spacing:2px"><b>ROVEX · {"АВТОТОВАРИ" if ua else "АВТОТОВАРЫ"}</b></span><br>'
           f'<span style="font-size:19px;color:#ffffff"><b>{_p(title)}</b></span></td></tr></tbody></table>']
    chips = [c for c in chips if c][:4]
    if chips:
        w = 100 // len(chips)
        out.append('<table style="width:100%;border-collapse:collapse;margin-top:6px"><tbody><tr>' + "".join(
            f'<td style="width:{w}%;padding:10px 6px;text-align:center;background:#f2f4f7;border:3px solid #fff;font-size:13px;color:{_INK}"><b>{_p(c)}</b></td>'
            for c in chips) + "</tr></tbody></table>")
    out.append(f'<p style="font-size:15px;line-height:1.55;color:#344054">{lead}</p>')
    head = f'<p style="font-size:16px;color:{_INK};border-bottom:2px solid {_ACC};padding-bottom:4px"><b>%s</b></p>'
    out.append(head % "ХАРАКТЕРИСТИКИ")
    out.append('<table style="width:100%;border-collapse:collapse;font-size:14px"><tbody>' + "".join(
        f'<tr><td style="{td};background:#f9fafb;color:#475467;width:40%">{_p(k)}</td><td style="{td}">{_p(v)}</td></tr>'
        for k, v in rows if k and v) + "</tbody></table>")
    if about:
        out.append(head % ("ОПИС" if ua else "ОПИСАНИЕ"))
        out.append(f'<p style="font-size:14px;line-height:1.55;color:#344054">{_p(about).replace(chr(10), "<br>")}</p>')
    q = q or ("Не впевнені, що підійде?" if ua else "Не уверены, что подойдёт?")
    out.append(f'<table style="width:100%;border-collapse:collapse;margin-top:16px"><tbody><tr><td style="background:{_INK};color:#ffffff;'
               f'padding:12px 14px;font-size:14px;line-height:1.6"><b><span style="color:{_ACC}">{q}</span></b><br>{_p(tip)}</td></tr></tbody></table>')
    out.append('<table style="width:100%;border-collapse:collapse;margin-top:6px;font-size:13px;text-align:center"><tbody><tr>' + "".join(
        f'<td style="padding:10px 4px;border:1px solid {_GREY};color:#344054;text-align:center">{i}<br>{t}</td>' for i, t in feats)
               + "</tr></tbody></table>")
    return "".join(out)


def description(lang, name, brand, article, cat, desc, top="", params=None, odesa=True, translate=True):
    """Описание товара для Прома (вариант C). Только факты из данных поставщика, без выдуманных свойств."""
    ua = lang == "ua"
    name = re.sub(r"\s*,\s*", ", ", name or "").strip(" ,")
    t = re.sub(r"\s*,\s*", ", ", kind(name) or top_kind(lang, top, "") or "")
    tcap = t[:1].upper() + t[1:]
    oem = (brand or "").strip().upper() in _OEM
    up = (name or "").upper()
    visc = re.findall(r"\b\d{1,2}W-?\d{2}\b", up)
    pairs = [] if params else _pairs(desc)
    about = "" if pairs or not desc or desc.strip() in ("#", "-") else (desc if ua or not translate else to_ru(desc)).strip()
    if pairs and not ua:
        pairs = [(to_ru(k), to_ru(v)) for k, v in pairs]
    rows = [("Тип товару" if ua else "Тип товара", tcap),
            ("Бренд", f"{brand} ({'оригінал' if ua else 'оригинал'})" if oem else brand), ("Артикул", article)]
    rows += _facts(lang, name, "" if params else desc)
    rows += [(k, v) for k, v in (params or [])[:25]]
    have = {k for k, _ in rows}
    rows += [(k, v) for k, v in pairs if k not in have][:20]
    # Плитки: оригинал/бренд, артикул и 2 главных факта
    facts = dict(rows)
    chips = [f"{'Оригінал' if ua else 'Оригинал'} {brand}" if oem else brand, article]
    for k in ("В'язкість", "Вязкость", "Об'єм / вага", "Объем / вес", "Ємність", "Емкость", "Марки авто"):
        v = facts.get(k) or ""
        v = v if len(v) <= 24 else v.split(",")[0]
        if v and len(chips) < 4 and v.upper() != (brand or "").upper():
            chips.append(v)
    mk = makes(desc)
    if len(chips) < 4 and mk and not any("Марки" in k for k, _ in rows):
        chips.append(" / ".join(m.title() for m in mk[:2]))
    short = tcap if len(tcap) <= 24 else " ".join(tcap.split(",")[0].split()[:2])
    if len(chips) < 4 and short and len(short) <= 24:
        chips.append(short)
    stock = (("Товар у наявності на складі в Одесі" if odesa else "Товар у наявності") if ua else
             ("Товар в наличии на складе в Одессе" if odesa else "Товар в наличии"))
    fluid = bool(visc or oil_kind(lang, name))
    if oem:
        lead = (f"{_p(tcap or 'Товар')} — оригінальний товар <b>{_p(brand)}</b>, артикул <b>{_p(article)}</b>. {stock}, ціна та наявність оновлюються кожні 4 години."
                if ua else
                f"{_p(tcap or 'Товар')} — оригинальный товар <b>{_p(brand)}</b>, артикул <b>{_p(article)}</b>. {stock}, цена и наличие обновляются каждые 4 часа.")
    else:
        lead = (f"{_p(tcap or 'Товар')} від бренду <b>{_p(brand)}</b>, артикул <b>{_p(article)}</b>. {stock}, ціна та наявність оновлюються кожні 4 години."
                if ua else
                f"{_p(tcap or 'Товар')} от бренда <b>{_p(brand)}</b>, артикул <b>{_p(article)}</b>. {stock}, цена и наличие обновляются каждые 4 часа.")
    part = (oem or mk) and not fluid
    if part:
        tip = (f"Звірте артикул {article} з каталогом або надішліть VIN-код у чат — перевіримо, чи підходить деталь до вашого авто." if ua else
               f"Сверьте артикул {article} с каталогом или пришлите VIN-код в чат — проверим, подходит ли деталь к вашему авто.")
    elif fluid:
        tip = ("Потрібні в'язкість і допуски вказані в сервісній книжці авто. Не впевнені — напишіть нам у чат, підкажемо." if ua else
               "Нужные вязкость и допуски указаны в сервисной книжке авто. Не уверены — напишите нам в чат, подскажем.")
    else:
        tip = ("Напишіть нам у чат на Промі — підкажемо та допоможемо з вибором." if ua else
               "Напишите нам в чат на Проме — подскажем и поможем с выбором.")
    feats = [("📦", ("Склад в Одесі" if odesa else "В наявності") if ua else ("Склад в Одессе" if odesa else "В наличии")),
             ("🔍", "Підбір за VIN" if ua else "Подбор по VIN") if part else ("💬", "Консультація в чаті" if ua else "Консультация в чате"),
             ("🚚", "Відправка по Україні" if ua else "Отправка по Украине")]
    q = "" if part or fluid else ("Є питання по товару?" if ua else "Есть вопросы по товару?")
    return card(lang, name, chips, lead, rows, about, tip, feats, q)


def kind(name):
    """Что за товар, словами из названия: «Гальмівні колодки до дисків» и т.п."""
    runs = re.findall(r"[А-Яа-яІіЇїЄєҐґ'’]+(?:[ ,\-]+[А-Яа-яІіЇїЄєҐґ'’]+)*", name or "")
    runs = [r for r in runs if len(r) > 3]
    return max(runs, key=len).strip(" ,-") if runs else ""


def keywords(lang, name, brand, article, cat, desc, top=""):
    """Теги только из того, что есть в названии товара (+ марки авто из применяемости)."""
    ua = lang == "ua"
    name = re.sub(r"\s+", " ", name or "").strip()
    k = (kind(name) or top_kind(lang, top, name)).lower()
    # упаковка: «4X4L» → «4L», «1Lx12» → «1L», «(x4)» и «x4» убираем
    clean = re.sub(r"\b\d+\s*[xх]\s*(\d+(?:[.,]\d+)?\s*(?:L|Л|KG|КГ|ML|МЛ)\b)", r"\1", name, flags=re.I)
    clean = re.sub(r"(\d(?:L|KG|ML))\s*[xх]\s*\d+\b", r"\1", clean, flags=re.I)
    clean = re.sub(r"\(?\s*[xх]\s*\d+\s*\)?(?=\s|$)|[()\[\]!]|\bNEW\b", " ", clean, flags=re.I)
    clean = re.sub(r"\s+", " ", clean).strip(" -,")
    art2 = re.sub(r"[\s\-./]", "", article or "")
    visc = re.findall(r"\b\d{1,2}W-?\d{2}\b", name, re.I)
    words = [clean, name, article, art2, f"{brand} {article}", brand, k, f"{k} {brand}"]
    if k and k not in name.lower():
        words += [f"{k} {clean}", f"{k} {brand} {clean}"]
    words += battery(lang, name)
    # Название без артикула и куски названия: «VipOil Classic 10W-40», «Classic 10W-40 5L»…
    toks = [t for t in clean.split() if t.upper() != (article or "").upper() and t != "-"]
    bare = " ".join(toks)
    words.append(bare)
    for n in (2, 3, 4):
        if len(toks) > n:
            words += [" ".join(toks[:n]), " ".join(toks[-n:])]
    for v in visc:
        words += [v.upper(), f"{brand} {v.upper()}"]
        if k:
            words.append(f"{k} {v.upper()}")
    for mk in makes(desc):
        if k:
            words.append(f"{k} {mk}")
    # Из описания: что это за товар («Олива моторна», «Мастило пластичне»), допуски (API SP, ACEA C3, VW 504.00)
    d = desc or ""
    dk = kind(d.split("\n")[0]).lower() if d else ""
    if dk and len(dk) <= 40 and dk != k:
        words += [dk, f"{dk} {brand}"] + [f"{dk} {v.upper()}" for v in visc[:1]]
    for sp in re.findall(r"\b(?:API|ACEA|ILSAC|VW|MB|BMW LL|DEXOS|JASO)[\s-]?[A-Z0-9][\w./-]{0,10}", d)[:4]:
        words += [sp.strip(" ,."), f"{brand} {sp.strip(' ,.')}"]
    # Тип масла по названию, если в тексте не сказано: моторное / трансмиссионное / для АКПП
    up = name.upper()
    oilkind = ""
    if re.search(r"\bATF\b|DEXRON|CVT", up):
        oilkind = "олива для АКПП" if ua else "масло для АКПП"
    elif visc and re.match(r"(70|75|80|85|90)W", visc[0].upper()):
        oilkind = "трансмісійна олива" if ua else "трансмиссионное масло"
    elif visc:
        oilkind = "моторна олива" if ua else "моторное масло"
    if oilkind:
        words += [oilkind, f"{oilkind} {brand}"] + [f"{oilkind} {v.upper()}" for v in visc[:1]]
    if visc:
        oil = "олива" if ua else "масло"
        words += [f"{oil} {visc[0].upper()}", f"{oil} {brand} {visc[0].upper()}"]
    what = k or bare
    if what:
        words += [(f"купити {what}" if ua else f"купить {what}"), (f"{what} ціна" if ua else f"{what} цена")]
    if k:
        words += [(f"купити {k} {brand}" if ua else f"купить {k} {brand}"), (f"{k} {brand} ціна" if ua else f"{k} {brand} цена")]
    # добивка до 10+ тегов теми же словами из названия
    words += [f"{brand} {bare}", f"{bare} {brand}", f"{art2} {brand}", (f"купити {brand} {article}" if ua else f"купить {brand} {article}"),
              (f"{brand} {article} ціна" if ua else f"{brand} {article} цена"), (f"{brand} {bare} ціна" if ua else f"{brand} {bare} цена"),
              (f"купити {brand}" if ua else f"купить {brand}")]
    out, seen = [], set()
    for w in words:
        w = re.sub(r"\s+", " ", (w or "").replace(",", " ")).strip()
        if len(w) < 2 or w.lower() in seen:
            continue
        if brand and w.lower().count(brand.lower().split()[0]) > 1:
            continue  # «Elring Elring …» не нужно
        seen.add(w.lower())
        if len(out) >= 30 or len(", ".join(out + [w])) > 1000:
            break
        out.append(w)
    return ", ".join(out)
