"""
tts_text.py - Limpieza y normalizacion de texto en español antes del TTS.

Uso rapido:
    from tts_text import prepare_tts_text, split_sentences

    texto = prepare_tts_text(respuesta_del_llm)
    for frase in split_sentences(texto):
        audio = sintetizar(frase)  # motor TTS configurado en el Gateway

Sin dependencias externas (solo libreria estandar).

Convenciones asumidas (cambialas abajo si no te sirven):
  - Numeros estilo RD/US: "1,500.50" -> coma = miles, punto = decimal.
    Si prefieres "1.500,50", llama con decimal=",".
  - Fechas dd/mm/aaaa (no mm/dd/aaaa).
  - "$" suelto = pesos (RD$ tambien). US$ / USD = dolares.
"""

from __future__ import annotations

import re

# --------------------------------------------------------------------------
# Configuracion editable
# --------------------------------------------------------------------------

# Siglas y abreviaturas -> como se deben pronunciar. Agrega las tuyas.
ACRONYMS: dict[str, str] = {
    "IA": "i a",
    "GPU": "ge pe u",
    "CPU": "ce pe u",
    "LLM": "ele ele eme",
    "API": "a pe i",
    "STT": "ese te te",
    "TTS": "te te ese",
    "USB": "u ese be",
    "SSD": "ese ese de",
    "UPS": "u pe ese",
    "PC": "pe ce",
    "TV": "te ve",
    "VRAM": "ve ram",
    "OK": "okey",
    "RD": "República Dominicana",
}

ABBREVIATIONS: dict[str, str] = {
    "Dr.": "doctor",
    "Dra.": "doctora",
    "Sr.": "señor",
    "Sra.": "señora",
    "Ud.": "usted",
    "Uds.": "ustedes",
    "etc.": "etcétera",
    "aprox.": "aproximadamente",
}

# Sustantivos femeninos comunes: para decir "una hora", "doscientas personas".
FEMININE_NOUNS = {
    "hora", "horas", "semana", "semanas", "persona", "personas", "vez", "veces",
    "página", "páginas", "tarjeta", "tarjetas", "imagen", "imágenes", "cuenta",
    "cuentas", "tienda", "tiendas", "casa", "casas", "noche", "noches", "foto",
    "fotos", "moto", "motos", "orden", "órdenes", "llamada", "llamadas",
    "respuesta", "respuestas", "pregunta", "preguntas", "palabra", "palabras",
    "línea", "líneas", "opción", "opciones", "tecla", "teclas", "unidad",
    "unidades", "versión", "versiones", "caja", "cajas", "mesa", "mesas",
    "gráfica", "gráficas", "tarea", "tareas", "nota", "notas", "voz", "voces",
}

# Palabras que NO piden apocope ("1 y 2" -> "uno y dos", no "un y dos").
NO_APOCOPE_NEXT = {
    "y", "o", "e", "u", "de", "del", "a", "al", "en", "con", "por", "para",
    "que", "se", "es", "son", "más", "menos", "pero", "si", "sí", "no",
}

# Unidades: simbolo -> (singular, plural)
UNITS: dict[str, tuple[str, str]] = {
    "km/h": ("kilómetro por hora", "kilómetros por hora"),
    "km": ("kilómetro", "kilómetros"),
    "cm": ("centímetro", "centímetros"),
    "mm": ("milímetro", "milímetros"),
    "m": ("metro", "metros"),
    "kg": ("kilogramo", "kilogramos"),
    "mg": ("miligramo", "miligramos"),
    "g": ("gramo", "gramos"),
    "ml": ("mililitro", "mililitros"),
    "l": ("litro", "litros"),
    "L": ("litro", "litros"),
    "TB": ("terabyte", "terabytes"),
    "GB": ("gigabyte", "gigabytes"),
    "MB": ("megabyte", "megabytes"),
    "KB": ("kilobyte", "kilobytes"),
    "GHz": ("gigahercio", "gigahercios"),
    "MHz": ("megahercio", "megahercios"),
    "ms": ("milisegundo", "milisegundos"),
    "W": ("vatio", "vatios"),
    "V": ("voltio", "voltios"),
    "°C": ("grado centígrado", "grados centígrados"),
    "°F": ("grado Fahrenheit", "grados Fahrenheit"),
}

# Monedas: simbolo (en mayusculas) -> (singular, plural)
CURRENCIES: dict[str, tuple[str, str]] = {
    "RD$": ("peso", "pesos"),
    "DOP": ("peso", "pesos"),
    "$": ("peso", "pesos"),
    "US$": ("dólar", "dólares"),
    "U$S": ("dólar", "dólares"),
    "USD": ("dólar", "dólares"),
    "EUR": ("euro", "euros"),
    "€": ("euro", "euros"),
}

MONTHS = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
    "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]

# --------------------------------------------------------------------------
# Numeros a palabras (español)
# --------------------------------------------------------------------------

_UNI = [
    "cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho",
    "nueve", "diez", "once", "doce", "trece", "catorce", "quince",
    "dieciséis", "diecisiete", "dieciocho", "diecinueve", "veinte",
    "veintiuno", "veintidós", "veintitrés", "veinticuatro", "veinticinco",
    "veintiséis", "veintisiete", "veintiocho", "veintinueve",
]
_DEC = ["", "", "", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta",
        "ochenta", "noventa"]
_CENT = ["", "ciento", "doscientos", "trescientos", "cuatrocientos",
         "quinientos", "seiscientos", "setecientos", "ochocientos",
         "novecientos"]


def _one(apo: bool, fem: bool) -> str:
    return "una" if fem else ("un" if apo else "uno")


def _below_1000(n: int, apo: bool = False, fem: bool = False) -> str:
    if n == 0:
        return ""
    if n == 100:
        return "cien"
    h, r = divmod(n, 100)
    words: list[str] = []
    if h:
        c = _CENT[h]
        words.append(c.replace("ientos", "ientas") if fem else c)
    if r:
        if r < 30:
            if r == 1:
                words.append(_one(apo, fem))
            elif r == 21:
                words.append("veintiuna" if fem else ("veintiún" if apo else "veintiuno"))
            else:
                words.append(_UNI[r])
        else:
            t, u = divmod(r, 10)
            w = _DEC[t]
            if u:
                w += " y " + (_one(apo, fem) if u == 1 else _UNI[u])
            words.append(w)
    return " ".join(words)


def _words(n: int, apo: bool, fem: bool) -> str:
    if n < 1000:
        return _below_1000(n, apo, fem)
    if n < 1_000_000:
        th, rest = divmod(n, 1000)
        head = "mil" if th == 1 else _below_1000(th, True, fem) + " mil"
        return head + (" " + _below_1000(rest, apo, fem) if rest else "")
    m, rest = divmod(n, 1_000_000)
    head = "un millón" if m == 1 else _words(m, True, False) + " millones"
    return head + (" " + _words(rest, apo, fem) if rest else "")


def number_to_words(n: int, apocope: bool = False, feminine: bool = False) -> str:
    """123 -> 'ciento veintitrés'. Soporta hasta 999 999 999 999."""
    if n < 0:
        return "menos " + number_to_words(-n, apocope, feminine)
    if n == 0:
        return "cero"
    if n >= 10**12:
        return " ".join(_UNI[int(d)] for d in str(n))
    return _words(n, apocope, feminine)


def _decimal_to_words(frac: str) -> str:
    """'05' -> 'cero cinco'; '25' -> 'veinticinco'."""
    zeros = len(frac) - len(frac.lstrip("0"))
    rest = frac.lstrip("0")
    parts = ["cero"] * zeros
    if rest:
        parts.append(number_to_words(int(rest)))
    return " ".join(parts)


# --------------------------------------------------------------------------
# Parseo de numeros
# --------------------------------------------------------------------------

_NUM = r"\d[\d.,]*\d|\d"


def _parse_number(tok: str, decimal: str) -> tuple[int, str] | None:
    """Devuelve (parte_entera, parte_decimal) o None si el formato es raro."""
    thousands = "," if decimal == "." else "."
    if tok.count(decimal) > 1:
        return None
    int_part, _, frac = tok.partition(decimal)
    if thousands in int_part:
        if not re.fullmatch(r"\d{1,3}(?:" + re.escape(thousands) + r"\d{3})+", int_part):
            return None
        int_part = int_part.replace(thousands, "")
    if thousands in frac or not int_part.isdigit() or (frac and not frac.isdigit()):
        return None
    return int(int_part), frac


def _read_number(tok: str, decimal: str, apo=False, fem=False) -> str:
    parsed = _parse_number(tok, decimal)
    if parsed is None:  # p. ej. versiones "1.2.3": leer por partes
        parts = [p for p in re.split(r"[.,]", tok) if p]
        return " punto ".join(number_to_words(int(p)) for p in parts)
    i, frac = parsed
    if frac:
        apo = fem = False
    out = number_to_words(i, apo, fem)
    if frac:
        out += " coma " + _decimal_to_words(frac)
    return out


def _next_word(text: str, pos: int) -> str | None:
    m = re.match(r"\s+([A-Za-zÁÉÍÓÚáéíóúÑñ]+)", text[pos:])
    return m.group(1).lower() if m else None


# --------------------------------------------------------------------------
# Limpieza de formato (markdown, emojis, URLs...)
# --------------------------------------------------------------------------

_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF"
    "\U0000FE00-\U0000FE0F\U0000200D\U000020E3]+"
)


def strip_formatting(text: str) -> str:
    # Bloques de codigo: no se leen
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)                       # HTML
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)          # imagenes
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)       # [texto](url) -> texto
    text = re.sub(r"https?://\S+|www\.\S+", " ", text)         # URLs sueltas
    text = re.sub(r"`([^`]*)`", r"\1", text)                   # `codigo` -> codigo

    lines: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.fullmatch(r"[-=_*\s|:]{3,}", s):                 # separadores y filas --- de tablas
            continue
        if "|" in s:                                           # filas de tabla
            s = ", ".join(c.strip() for c in s.strip("|").split("|") if c.strip())
        s = re.sub(r"^#{1,6}\s*", "", s)                       # encabezados
        s = re.sub(r"^>\s*", "", s)                            # citas
        s = re.sub(r"^(?:[-*•+]|\d+[.)])\s+", "", s)           # vinetas y listas numeradas
        if s and s[-1] not in ".!?…:;,":
            s += "."                                           # cada linea = una frase
        lines.append(s)
    text = " ".join(lines)

    text = re.sub(r"(\*\*|__|\*|_|~~)", "", text)              # negrita/cursiva/tachado
    text = _EMOJI.sub(" ", text)
    return text


# --------------------------------------------------------------------------
# Normalizacion (fechas, horas, dinero, numeros, siglas)
# --------------------------------------------------------------------------

def _digits(s: str) -> str:
    return " ".join(_UNI[int(d)] for d in s)


def _norm_phones(text: str) -> str:
    pat = re.compile(r"(?<![\d.,])(?:\+?1[\s-])?\(?(\d{3})\)?[\s-](\d{3})[\s-](\d{4})(?!\d)")
    return pat.sub(lambda m: ", ".join(_digits(g) for g in m.groups()) + ",", text)


def _date_words(d: int, mo: int, y: int) -> str | None:
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    day = "primero" if d == 1 else number_to_words(d)
    return f"{day} de {MONTHS[mo - 1]} de {number_to_words(y)}"


def _norm_dates(text: str) -> str:
    def dmy(m: re.Match) -> str:
        return _date_words(int(m[1]), int(m[2]), int(m[3])) or m[0]

    def iso(m: re.Match) -> str:
        return _date_words(int(m[3]), int(m[2]), int(m[1])) or m[0]

    text = re.sub(r"(?<![\d/.-])(\d{1,2})[/-](\d{1,2})[/-](\d{4})(?![\d/])", dmy, text)
    return re.sub(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", iso, text)


def _period(h24: int) -> str:
    if h24 == 12:
        return "del mediodía"
    if 1 <= h24 <= 5:
        return "de la madrugada"
    if 6 <= h24 <= 11:
        return "de la mañana"
    if 13 <= h24 <= 18:
        return "de la tarde"
    return "de la noche"


def _norm_times(text: str) -> str:
    pat = re.compile(
        r"(?<![\d:])((?:a\s+)?las?\s+)?(\d{1,2}):(\d{2})\s?"
        r"(?:(a\.\s?m\.|p\.\s?m\.|[ap]\s?m(?![A-Za-z])))?(?![\d:])",
        re.I,
    )

    def repl(m: re.Match) -> str:
        h, mi = int(m[2]), int(m[3])
        if h > 23 or mi > 59:
            return m[0]
        raw = m[4]
        mer = re.sub(r"[.\s]", "", raw).lower() if raw else None
        h24 = h
        if mer == "pm" and h < 12:
            h24 = h + 12
        elif mer == "am" and h == 12:
            h24 = 0
        h12 = h24 % 12 or 12
        hour = "la una" if h12 == 1 else f"las {number_to_words(h12)}"
        if m[1] and m[1].lower().startswith("a "):
            hour = "a " + hour
        if mi == 0:
            minutes = " en punto"
        elif mi == 15:
            minutes = " y cuarto"
        elif mi == 30:
            minutes = " y media"
        else:
            minutes = " y " + number_to_words(mi)
        period = " " + _period(h24) if (mer or h24 > 12 or h24 == 0) else ""
        end = "." if raw and raw.endswith(".") else ""
        return hour + minutes + period + end

    return pat.sub(repl, text)


def _money(int_part: int, frac: str, names: tuple[str, str]) -> str:
    sing, plur = names
    if int_part == 1:
        txt = f"un {sing}"
    else:
        de = " de" if int_part and int_part % 1_000_000 == 0 else ""
        txt = f"{number_to_words(int_part, apocope=True)}{de} {plur}"
    cents = int(frac[:2].ljust(2, "0")) if frac else 0
    if cents:
        txt += f" con {number_to_words(cents, apocope=True)} centavo{'s' if cents != 1 else ''}"
    return txt


def _norm_currency(text: str, decimal: str) -> str:
    syms = "|".join(re.escape(s) for s in sorted(CURRENCIES, key=len, reverse=True))

    def prefix(m: re.Match) -> str:
        parsed = _parse_number(m[2], decimal)
        if parsed is None:
            return m[0]
        return _money(parsed[0], parsed[1], CURRENCIES[m[1].upper()])

    def suffix(m: re.Match) -> str:
        parsed = _parse_number(m[1], decimal)
        if parsed is None:
            return m[0]
        return _money(parsed[0], parsed[1], CURRENCIES[m[2].upper()])

    text = re.sub(rf"(?<![\w$])({syms})\s?({_NUM})", prefix, text, flags=re.I)
    return re.sub(rf"(?<![\w.,])({_NUM})\s?(USD|DOP|EUR|€)(?![A-Za-z])", suffix, text, flags=re.I)


def _norm_percent(text: str, decimal: str) -> str:
    return re.sub(
        rf"(?<![\w.,])({_NUM})\s?%",
        lambda m: _read_number(m[1], decimal) + " por ciento",
        text,
    )


def _norm_numbers_and_units(text: str, decimal: str) -> str:
    unit_alt = "|".join(re.escape(u) for u in sorted(UNITS, key=len, reverse=True))
    pat = re.compile(rf"(?<![\w.,/])({_NUM})(?:\s?({unit_alt})(?![A-Za-z°]))?(?![\w])")

    def repl(m: re.Match) -> str:
        tok, unit = m[1], m[2]
        parsed = _parse_number(tok, decimal)
        if unit:
            sing, plur = UNITS[unit]
            is_one = parsed is not None and parsed == (1, "")
            return _read_number(tok, decimal, apo=True) + " " + (sing if is_one else plur)
        nxt = _next_word(m.string, m.end())
        fem = nxt in FEMININE_NOUNS if nxt else False
        apo = bool(nxt) and nxt not in NO_APOCOPE_NEXT
        out = _read_number(tok, decimal, apo=apo, fem=fem)
        if apo and parsed and not parsed[1] and parsed[0] and parsed[0] % 1_000_000 == 0:
            out += " de"  # "dos millones de personas"
        return out

    return pat.sub(repl, text)


def _norm_words(text: str, extra: dict[str, str] | None) -> str:
    table = {**ABBREVIATIONS}
    for k, v in table.items():
        text = re.sub(rf"(?<!\w){re.escape(k)}", v, text)
    acr = {**ACRONYMS, **(extra or {})}
    for k, v in acr.items():
        text = re.sub(rf"(?<![\w$]){re.escape(k)}(?!\w)", v, text)
    return text


def _tidy(text: str) -> str:
    text = text.replace("&", " y ").replace("+", " más ")
    text = re.sub(r"\s*[\(\[\{]\s*", ", ", text)                # (aclaracion) -> pausa
    text = re.sub(r"\s*[\)\]\}]\s*", ", ", text)
    text = re.sub(r"\s+[-–—]\s+", ", ", text)                   # guiones como pausa
    text = re.sub(r"[#*_`~^<>|\\]", " ", text)                  # simbolos sueltos
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", text)         # ",," -> ","
    text = re.sub(r"[,;:]\s*([.!?…])", r"\1", text)             # ",." -> "."
    text = re.sub(r"([.!?])(\s*\.)+", r"\1", text)
    text = re.sub(r"^[\s,;:]+", "", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    if text and text[-1] not in ".!?…":
        text += "."
    return text


# --------------------------------------------------------------------------
# API publica
# --------------------------------------------------------------------------

def prepare_tts_text(
    text: str,
    *,
    decimal: str = ".",
    extra_replacements: dict[str, str] | None = None,
) -> str:
    """Limpia y normaliza `text` para que el TTS lo lea de forma natural.

    decimal: separador decimal de tus numeros ("." estilo RD/US, "," estilo ES).
    extra_replacements: siglas/palabras propias, p. ej. {"Ollama": "olama"}.
    """
    text = strip_formatting(text)
    text = _norm_phones(text)
    text = _norm_dates(text)
    text = _norm_times(text)
    text = _norm_currency(text, decimal)
    text = _norm_percent(text, decimal)
    text = _norm_numbers_and_units(text, decimal)
    text = _norm_words(text, extra_replacements)
    return _tidy(text)


def split_sentences(text: str, max_chars: int = 220, min_chars: int = 25) -> list[str]:
    """Divide en frases para sintetizar de a una (streaming).

    Une frases muy cortas (suenan entrecortadas) y parte las muy largas
    por comas.
    """
    pieces: list[str] = []
    for p in re.split(r"(?<=[.!?…])\s+", text.strip()):
        while len(p) > max_chars:
            cut = p.rfind(", ", 0, max_chars)
            by_comma = cut >= 40
            if not by_comma:
                cut = p.rfind(" ", 0, max_chars)
                if cut <= 0:
                    cut = max_chars
            head = p[: cut + 1] if by_comma else p[:cut]
            pieces.append(head.strip())
            p = p[cut + 2 :] if by_comma else p[cut + 1 :]
        if p.strip():
            pieces.append(p.strip())

    merged: list[str] = []
    buf = ""
    for p in pieces:
        buf = f"{buf} {p}".strip()
        if len(buf) >= min_chars:
            merged.append(buf)
            buf = ""
    if buf:
        if merged:
            merged[-1] += " " + buf
        else:
            merged.append(buf)
    return merged


if __name__ == "__main__":
    demo = """## Resumen
**Hola**, tu pedido de RD$1,500.50 llegará el 05/12/2026 a las 3:30 pm.
- Tienes 1 mensaje y 21 notificaciones 😀
- La GPU usa 8 GB de VRAM al 85% (aprox. 62 °C)
Más info en https://ejemplo.com o llama al 809-555-1234.
"""
    out = prepare_tts_text(demo)
    print(out)
    print(split_sentences(out))