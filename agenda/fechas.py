"""Detección de fechas y horas escritas en español dentro de un texto.

Solo sugiere: la persona siempre revisa y confirma antes de crear nada.
"""
import re
from dataclasses import dataclass
from datetime import date, time, timedelta

MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}
DIAS = {
    "lunes": 0, "martes": 1, "miércoles": 2, "miercoles": 2, "jueves": 3,
    "viernes": 4, "sábado": 5, "sabado": 5, "domingo": 6,
}
_MES = "|".join(MESES)
_DIA = "|".join(DIAS)
_PREF = rf"(?:(?:el\s+)?(?:{_DIA})\s+(?:d[ií]a\s+)?)?"
_NO_SIGUE = r"(?!\d|[:/.\-]\d|\s?h(?:s|oras?)?\b)"
_NO_MES = rf"(?!\s*(?:de\s+)?(?:{_MES})\b)"

F = re.I
P_ISO = re.compile(r"(?<![\d-])(20\d{2})-(\d{1,2})-(\d{1,2})(?![\d-])")
P_NUM = re.compile(
    rf"{_PREF}(?<![\d/.\-])(\d{{1,2}})[/\-.](\d{{1,2}})[/\-.](\d{{4}}|\d{{2}})(?![\d/])", F
)
P_TXT = re.compile(
    rf"{_PREF}(?<!\d)(\d{{1,2}})[º°]?\s+de\s+({_MES})(?:\s+(?:de|del)\s+(\d{{4}}))?\b", F
)
P_DIA_NUM = re.compile(
    rf"(?:el\s+)?({_DIA})\s+(?:d[ií]a\s+)?(\d{{1,2}}){_NO_SIGUE}{_NO_MES}", F
)
P_DIA = re.compile(rf"\bel\s+d[ií]a\s+(\d{{1,2}}){_NO_SIGUE}{_NO_MES}", F)
P_DM = re.compile(rf"{_PREF}(?<![\d/.\-])(\d{{1,2}})/(\d{{1,2}})(?![\d/])", F)
P_PASADO = re.compile(r"\bpasado\s+ma[ñn]ana\b", F)
P_MANANA = re.compile(
    r"(?<!\bla\s)(?<!\besta\s)(?<!\bpor\s)(?<!\bde\s)(?<!\bpasado\s)\bma[ñn]ana\b", F
)
P_DIA_SOLO = re.compile(
    rf"\b(?:el|este|pr[oó]ximo)\s+(?:pr[oó]ximo\s+|este\s+)?({_DIA})\b", F
)

H_A_LAS = re.compile(
    r"\ba\s+las?\s+(\d{1,2}|una)(?:\s*[:.h]\s*(\d{2}))?(?:\s*(?:h|hs|horas?)\b)?"
    r"(?:\s+(?:de\s+la\s+|por\s+la\s+)?(ma[ñn]ana|tarde|noche)\b)?", F
)
H_DOS_PUNTOS = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])")
H_SOLO_H = re.compile(r"(?<![\d:./])(\d{1,2})\s?(?:h|hs|horas)\b", F)

TIPOS_PALABRAS = (
    ("vista", r"vista|juicio|audiencia|se[ñn]alamiento"),
    ("plazo", r"plazo|vence|vencimiento|deadline|fecha l[ií]mite|antes del|hasta el|presentar"),
    ("llamada", r"llam"),
    ("reunion", r"reuni|cita\b|vernos|quedar|despacho"),
)


@dataclass(frozen=True)
class Candidato:
    fecha: date
    hora: time | None
    fragmento: str
    tipo: str


def _ymd(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _sin_anio(d, m, ref):
    """Fecha sin año: la próxima vez que ocurre. Si fue hace poco, se considera pasada."""
    f = _ymd(ref.year, m, d)
    if f is None:
        return None
    if f < ref:
        if (ref - f).days <= 60:
            return None
        f = _ymd(ref.year + 1, m, d)
    return f


def _proximo_dia_mes(dia, ref, dia_semana=None, meses=3):
    y, m = ref.year, ref.month
    for _ in range(meses + 1):
        f = _ymd(y, m, dia)
        if f and f >= ref and (dia_semana is None or f.weekday() == dia_semana):
            return f
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return None


def _proximo_dia_semana(dia_semana, ref):
    return ref + timedelta(days=((dia_semana - ref.weekday()) % 7) or 7)


def _anio(texto):
    a = int(texto)
    return 2000 + a if a < 100 else a


def _limpiar(texto):
    """Quita lo citado de mensajes anteriores y las cabeceras reenviadas."""
    lineas = []
    for linea in texto.splitlines():
        s = linea.strip()
        if re.match(r"^-{2,}.*(original|reenviado|forwarded)", s, F):
            break
        if s.startswith(">"):
            continue
        if re.search(r"(escribi[oó]|wrote)\s*:\s*$", s, F):
            continue
        if re.match(r"^(de|from|enviado|sent|para|to|cc|asunto|subject)\s*:", s, F):
            continue
        lineas.append(linea)
    texto = "\n".join(lineas)
    texto = re.sub(r"[ \t\xa0]+", " ", texto)
    return re.sub(r"(?<!\n)\n(?!\n)", " ", texto)


def _a_24h(hora, minuto, franja=None, a_las=False):
    if hora > 23 or minuto > 59:
        return None
    if franja:
        franja = franja.lower()
        if franja in ("tarde", "noche") and hora < 12:
            hora += 12
    elif a_las and 1 <= hora <= 7:
        hora += 12  # "a las 5" en un despacho es la tarde, no la madrugada
    return time(hora, minuto)


def _buscar_hora(texto, ini, fin, limite_sig, limite_prev):
    """Hora escrita justo después de la fecha o, si no, justo antes."""
    ventana = texto[fin : min(fin + 70, limite_sig)]
    corte = re.search(r"[.!?]\s|\n\n", ventana)
    if corte:
        ventana = ventana[: corte.start()]
    previa = texto[max(limite_prev, ini - 30) : ini]
    for ventana_actual, ultimo in ((ventana, False), (previa, True)):
        encontradas = []
        for m in H_A_LAS.finditer(ventana_actual):
            h = 1 if m.group(1).lower() == "una" else int(m.group(1))
            t = _a_24h(h, int(m.group(2) or 0), m.group(3), a_las=True)
            if t:
                encontradas.append((m.start(), t))
        for patron in (H_DOS_PUNTOS,):
            for m in patron.finditer(ventana_actual):
                t = _a_24h(int(m.group(1)), int(m.group(2)))
                if t:
                    encontradas.append((m.start(), t))
        for m in H_SOLO_H.finditer(ventana_actual):
            t = _a_24h(int(m.group(1)), 0)
            if t:
                encontradas.append((m.start(), t))
        if encontradas:
            encontradas.sort()
            return (encontradas[-1] if ultimo else encontradas[0])[1]
    return None


def adivinar_tipo(fragmento):
    for tipo, patron in TIPOS_PALABRAS:
        if re.search(patron, fragmento, F):
            return tipo
    return "reunion"


def _fragmento(texto, ini, fin):
    a, b = max(0, ini - 35), min(len(texto), fin + 50)
    while a > 0 and not texto[a - 1].isspace():
        a -= 1
    while b < len(texto) and not texto[b].isspace():
        b += 1
    s = " ".join(texto[a:b].split())
    return ("…" if a > 0 else "") + s + ("…" if b < len(texto) else "")


def detectar_fechas(texto, referencia, maximo=8):
    """Devuelve las fechas (futuras respecto a `referencia`) que aparecen en el
    texto, con su hora si la hay. `referencia` es el día en que se escribió el
    texto: "mañana" se cuenta desde ahí."""
    texto = _limpiar(texto or "")
    hallazgos = []  # (inicio, fin, fecha)

    def solapa(a, b):
        return any(a < fin and b > ini for ini, fin, _ in hallazgos)

    def anadir(m, fecha):
        # Una fecha que no se puede resolver (pasada, inexistente...) también
        # ocupa su hueco, para que otro patrón no la reinterprete por su cuenta.
        if not solapa(m.start(), m.end()):
            hallazgos.append((m.start(), m.end(), fecha))

    for m in P_ISO.finditer(texto):
        anadir(m, _ymd(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in P_NUM.finditer(texto):
        anadir(m, _ymd(_anio(m.group(3)), int(m.group(2)), int(m.group(1))))
    for m in P_TXT.finditer(texto):
        mes = MESES[m.group(2).lower()]
        d = int(m.group(1))
        anadir(m, _ymd(int(m.group(3)), mes, d) if m.group(3) else _sin_anio(d, mes, referencia))
    for m in P_DIA_NUM.finditer(texto):
        anadir(m, _proximo_dia_mes(int(m.group(2)), referencia, DIAS[m.group(1).lower()]))
    for m in P_DIA.finditer(texto):
        anadir(m, _proximo_dia_mes(int(m.group(1)), referencia, meses=1))
    for m in P_DM.finditer(texto):
        anadir(m, _sin_anio(int(m.group(1)), int(m.group(2)), referencia))
    for m in P_PASADO.finditer(texto):
        anadir(m, referencia + timedelta(days=2))
    for m in P_MANANA.finditer(texto):
        anadir(m, referencia + timedelta(days=1))
    for m in P_DIA_SOLO.finditer(texto):
        anadir(m, _proximo_dia_semana(DIAS[m.group(1).lower()], referencia))

    hallazgos = sorted(h for h in hallazgos if h[2] is not None)
    horizonte = referencia + timedelta(days=730)
    resultado, vistos = [], set()
    for i, (ini, fin, fecha) in enumerate(hallazgos):
        if not (referencia <= fecha <= horizonte):
            continue
        sig = hallazgos[i + 1][0] if i + 1 < len(hallazgos) else len(texto)
        prev = hallazgos[i - 1][1] if i else 0
        hora = _buscar_hora(texto, ini, fin, sig, prev)
        if (fecha, hora) in vistos:
            continue
        vistos.add((fecha, hora))
        frag = _fragmento(texto, ini, fin)
        resultado.append(Candidato(fecha, hora, frag, adivinar_tipo(frag)))
    return resultado[:maximo]
