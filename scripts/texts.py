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
    for m in _MAKE_RE.findall(desc or ""):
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
    if re.search(r"\bATF\b|DEXRON|\bCVT\b", up):
        return "олива для АКПП" if ua else "масло для АКПП"
    if visc and re.match(r"(70|75|80|85|90)W", visc[0]):
        return "трансмісійна олива" if ua else "трансмиссионное масло"
    if visc:
        return "моторна олива" if ua else "моторное масло"
    return ""


def title(lang, name, top=""):
    """Если в названии нет слов, что это за товар, ставим тип впереди: «Акумулятор 60 Ah/12V …», «Моторна олива Castrol …»."""
    name = re.sub(r"\s+", " ", re.sub(r"\bNEW!*|!{2,}", " ", name or "")).strip()
    if kind(name):
        return name
    t = (oil_kind(lang, name) if top == "Мастильні матеріали" else "") or top_kind(lang, top, name)
    if not t:
        return name
    return t[:1].upper() + t[1:] + " " + name.strip()


def battery(lang, name):
    """«60 Ah/12V … (1) Euro» → ёмкость, полярность."""
    m = re.search(r"(\d{2,3})\s*A[hч]", name or "", re.I)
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


def description(lang, name, brand, article, cat, desc, top=""):
    ua = lang == "ua"
    t = kind(name) or top_kind(lang, top, "") or ""
    rows = [("Тип товару" if ua else "Тип товара", t[:1].upper() + t[1:]), ("Бренд", brand), ("Артикул", article),
            ("Група" if ua else "Группа", cat)]
    out = [f"<p><b>{_p(name)}</b></p><ul>"]
    out += [f"<li>{k}: {_p(v)}</li>" for k, v in rows if v]
    out.append("</ul>")
    if desc:
        body = desc if ua else to_ru(desc)
        title = "Застосування та характеристики" if ua else "Применение и характеристики"
        out.append(f"<p>{title}:<br>{_p(body).replace(chr(10), '<br>')}</p>")
    out.append("<p>Наявність і ціна оновлюються щодня. Перед покупкою перевірте артикул або напишіть нам, підберемо по VIN.</p>"
               if ua else
               "<p>Наличие и цена обновляются ежедневно. Перед покупкой проверьте артикул или напишите нам, подберём по VIN.</p>")
    return "".join(out)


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
        if len(out) >= 20 or len(", ".join(out + [w])) > 1000:
            break
        out.append(w)
    return ", ".join(out)
