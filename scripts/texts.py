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


def _p(s):
    return html.escape(s, quote=False)


def description(lang, name, brand, article, cat, desc):
    ua = lang == "ua"
    rows = [("Бренд", brand), ("Артикул", article), ("Група" if ua else "Группа", cat)]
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


def keywords(lang, name, brand, article, cat, desc):
    ua = lang == "ua"
    cat = (cat or "").strip()
    c = (kind(name) or cat).lower()
    art2 = re.sub(r"[\s\-./]", "", article or "")
    words = [article, art2, brand, f"{brand} {article}", f"{brand} {art2}", c, f"{c} {brand}", f"{c} {article}", cat.lower(),
             (f"купити {c}" if ua else f"купить {c}"), (f"{c} ціна" if ua else f"{c} цена"),
             (f"{c} Одеса" if ua else f"{c} Одесса"), (f"{brand} купити" if ua else f"{brand} купить"),
             (f"запчастини {brand}" if ua else f"запчасти {brand}")]
    for mk in makes(desc):
        words += [f"{c} {mk}", (f"{c} для {mk}" if ua else f"{c} для {mk}")]
    short = re.sub(r"\s+", " ", re.sub(r"[()\[\]!]", " ", name or "")).strip()[:80]
    words.append(short)
    words += (["автозапчастини", "автотовари Одеса"] if ua else ["автозапчасти", "автотовары Одесса"])
    out, seen = [], set()
    for w in words:
        w = re.sub(r"\s+", " ", (w or "").replace(",", " ")).strip()
        if len(w) < 2 or w.lower() in seen:
            continue
        seen.add(w.lower())
        if len(", ".join(out + [w])) > 1000:
            break
        out.append(w)
    return ", ".join(out)
