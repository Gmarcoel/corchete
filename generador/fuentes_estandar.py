"""Fuentes estándar PDF (ISO 32000-1 §9.6.2.2) y su sustitución.

Este módulo es la parte Python de referencia y la fábrica de tablas para el
lector Brainfuck.  No se ejecuta en tiempo de lectura del PDF: `lector.py`
emite BF puro con las tablas y `fuentes_runtime.py` las consulta en runtime.

Cubre:

* las 14 fuentes estándar (Courier, Helvetica, Times, Symbol y ZapfDingbats
  con sus variantes Bold/Italic/Oblique/BoldItalic): anchos AFM completos
  (no solo ASCII 32..126), ascender/descender, capHeight/xHeight, bbox,
  flags, StemV, ItalicAngle y kerning básico;
* las codificaciones StandardEncoding, WinAnsiEncoding, MacRomanEncoding,
  MacExpertEncoding, SymbolSetEncoding y ZapfDingbatsEncoding, además de
  PDFDocEncoding (cadenas de texto del PDF, Anexo D.2);
* `/Encoding` como nombre o diccionario con `/BaseEncoding` y
  `/Differences`, con nombres AGL, `uniXXXX`, `uXXXX`, ligaduras (fi, fl,
  ff, ffi, ffl) y espacios especiales (space, nbspace, ...);
* `/Widths` + `/FirstChar` + `/LastChar` + `/MissingWidth` y `/FontMatrix`;
* sustitución de fuentes no embebidas por familia (serif, sans, mono),
  negrita y cursiva a partir del nombre, `/Flags` y `/ItalicAngle`;
* `/ToUnicode` para el modelo de texto (`Fuente.texto_unicode`).

Los datos métricos y las tablas normativas están en
`fuentes_estandar_datos.py`.
"""

from __future__ import annotations

import re

import fuentes_estandar_datos as _D


NOMBRES_ESTANDAR = _D.NOMBRES_ESTANDAR
GLIFOS = _D.GLIFOS
GID = _D.GID
N_GLIFOS = _D.N_GLIFOS
METRICAS = _D.METRICAS
ENCODINGS = _D.ENCODINGS
ENCODINGS_NOMBRES = _D.ENCODINGS_NOMBRES
AGL = _D.AGL
GID_ASCII = _D.GID_ASCII
UNI_RANGOS = _D.UNI_RANGOS
UNI_TAB = _D.UNI_TAB
TAM_NOMBRE = _D.TAM_NOMBRE
NOMBRE_KEYS = _D.NOMBRE_KEYS
NOMBRE_VALS = _D.NOMBRE_VALS
KERNING = _D.KERNING

ENCODINGS_PDF = (
    'StandardEncoding', 'WinAnsiEncoding', 'MacRomanEncoding',
    'MacExpertEncoding', 'SymbolSetEncoding', 'ZapfDingbatsEncoding',
)
# Índice de codificación en el runtime BF (mismo orden que ENCODINGS_PDF).
ID_ENCODING = {n: i for i, n in enumerate(ENCODINGS_PDF)}

# Nombre canónico -> alias habituales (minúsculas, sin espacios).
_ALIAS = {
    'courier': 'Courier', 'courier-bold': 'Courier-Bold',
    'courier-italic': 'Courier-Oblique', 'courier-oblique': 'Courier-Oblique',
    'courier-bolditalic': 'Courier-BoldOblique',
    'courier-boldoblique': 'Courier-BoldOblique',
    'couriernew': 'Courier', 'couriernewpsmt': 'Courier',
    'couriernew-bold': 'Courier-Bold', 'couriernew-boldmt': 'Courier-Bold',
    'couriernew-italic': 'Courier-Oblique',
    'couriernew-italicmt': 'Courier-Oblique',
    'couriernew-bolditalic': 'Courier-BoldOblique',
    'couriernew-bolditalicmt': 'Courier-BoldOblique',
    'helvetica': 'Helvetica', 'helvetica-bold': 'Helvetica-Bold',
    'helvetica-italic': 'Helvetica-Oblique',
    'helvetica-oblique': 'Helvetica-Oblique',
    'helvetica-bolditalic': 'Helvetica-BoldOblique',
    'helvetica-boldoblique': 'Helvetica-BoldOblique',
    'arial': 'Helvetica', 'arialmt': 'Helvetica',
    'arial-bold': 'Helvetica-Bold', 'arial-boldmt': 'Helvetica-Bold',
    'arial-italic': 'Helvetica-Oblique', 'arial-italicmt': 'Helvetica-Oblique',
    'arial-bolditalic': 'Helvetica-BoldOblique',
    'arial-bolditalicmt': 'Helvetica-BoldOblique',
    'times': 'Times-Roman', 'times-roman': 'Times-Roman',
    'timesnewroman': 'Times-Roman', 'timesnewromanpsmt': 'Times-Roman',
    'timesnewromanps-roman': 'Times-Roman',
    'times-bold': 'Times-Bold', 'timesnewroman-bold': 'Times-Bold',
    'timesnewromanps-bold': 'Times-Bold',
    'timesnewromanps-boldmt': 'Times-Bold',
    'times-italic': 'Times-Italic', 'timesnewroman-italic': 'Times-Italic',
    'timesnewromanps-italic': 'Times-Italic',
    'timesnewromanps-italicmt': 'Times-Italic',
    'times-bolditalic': 'Times-BoldItalic',
    'timesnewroman-bolditalic': 'Times-BoldItalic',
    'timesnewromanps-bolditalic': 'Times-BoldItalic',
    'timesnewromanps-bolditalicmt': 'Times-BoldItalic',
    'symbol': 'Symbol', 'symbolmt': 'Symbol',
    'zapfdingbats': 'ZapfDingbats', 'zapfdingbats-regular': 'ZapfDingbats',
    'zapfdingbatsmt': 'ZapfDingbats',
}
# Añade los 14 nombres exactos en minúsculas.
for _n in NOMBRES_ESTANDAR:
    _ALIAS.setdefault(_n.lower(), _n)

# Nombres con su grafía real en PDF para el reconocimiento exacto en BF
# (los nombres de BaseFont distinguen mayúsculas).
_ALIAS_PDF = [
    ('Courier', 'Courier'), ('Courier-Bold', 'Courier-Bold'),
    ('Courier-Oblique', 'Courier-Oblique'),
    ('Courier-BoldOblique', 'Courier-BoldOblique'),
    ('CourierNew', 'Courier'), ('CourierNewPSMT', 'Courier'),
    ('CourierNew-Bold', 'Courier-Bold'),
    ('CourierNew-Italic', 'Courier-Oblique'),
    ('CourierNew-BoldItalic', 'Courier-BoldOblique'),
    ('Helvetica', 'Helvetica'), ('Helvetica-Bold', 'Helvetica-Bold'),
    ('Helvetica-Oblique', 'Helvetica-Oblique'),
    ('Helvetica-BoldOblique', 'Helvetica-BoldOblique'),
    ('Arial', 'Helvetica'), ('ArialMT', 'Helvetica'),
    ('Arial-Bold', 'Helvetica-Bold'), ('Arial-BoldMT', 'Helvetica-Bold'),
    ('Arial-Italic', 'Helvetica-Oblique'),
    ('Arial-ItalicMT', 'Helvetica-Oblique'),
    ('Arial-BoldItalic', 'Helvetica-BoldOblique'),
    ('Arial-BoldItalicMT', 'Helvetica-BoldOblique'),
    ('Times', 'Times-Roman'),
    ('Times-Roman', 'Times-Roman'), ('Times-Bold', 'Times-Bold'),
    ('Times-Italic', 'Times-Italic'),
    ('Times-BoldItalic', 'Times-BoldItalic'),
    ('TimesNewRoman', 'Times-Roman'),
    ('TimesNewRomanPSMT', 'Times-Roman'),
    ('TimesNewRoman-Bold', 'Times-Bold'),
    ('TimesNewRomanPS-BoldMT', 'Times-Bold'),
    ('TimesNewRoman-Italic', 'Times-Italic'),
    ('TimesNewRomanPS-ItalicMT', 'Times-Italic'),
    ('TimesNewRoman-BoldItalic', 'Times-BoldItalic'),
    ('TimesNewRomanPS-BoldItalicMT', 'Times-BoldItalic'),
    ('Symbol', 'Symbol'), ('SymbolMT', 'Symbol'),
    ('ZapfDingbats', 'ZapfDingbats'), ('ZapfDingbatsITC', 'ZapfDingbats'),
]


# Claves de hash para reconocer BaseFont en BF: (h1, h2, len) -> id+1.
def _hash_nombre(nombre):
    h1 = h2 = 0
    for ch in nombre.encode('latin-1'):
        h1 = (h1 * 5 + ch) % 251
        h2 = (h2 * 7 + ch) % 251
    return h1, h2, len(nombre)


def clave_nombre(nombre):
    """Clave de 64 bits del nombre para la tabla hash BF."""
    h1, h2, l = _hash_nombre(nombre)
    return h1 + 251 * h2 + (l << 16)


def slot_nombre(nombre):
    h1, h2, l = _hash_nombre(nombre)
    return (h1 + 251 * h2 + 257 * l) & (_D.TAM_NOMBRE - 1)


def _normalizar_nombre(basefont):
    s = str(basefont or '').strip()
    if s.startswith('/'):
        s = s[1:]
    # Prefijo de subconjunto ABCDEF+
    m = re.match(r'^[A-Z]{6}\+(.+)$', s)
    if m:
        s = m.group(1)
    return s


def resolver_estandar(basefont, flags=0, italic_angle=0.0, descriptor=None,
                      font_weight=None):
    """Devuelve el nombre canónico de una fuente estándar o su sustituto.

    Para un nombre conocido (o alias: Arial, TimesNewRoman, CourierNew...)
    devuelve el canónico.  Para un nombre desconocido elige por familia
    (`/Flags` bits 1 FixedPitch y 2 Serif), negrita (bit 18 ForceBold,
    `/FontWeight` o el nombre) y cursiva (bit 7 Italic, `/ItalicAngle` o el
    nombre).  Así una fuente no embebida se sustituye por serif, sans o
    monoespaciada con la variante Bold/Italic más cercana.
    """
    crudo = _normalizar_nombre(basefont)
    bajo = crudo.lower().replace(' ', '')
    if bajo in _ALIAS:
        return _ALIAS[bajo]
    # Alias sin guiones ni sufijos PS.
    compacto = bajo.replace('-', '').replace('_', '')
    for k, v in _ALIAS.items():
        if k.replace('-', '') == compacto:
            return v
    desc = descriptor if isinstance(descriptor, dict) else {}
    try:
        flags = int(flags or 0)
    except (TypeError, ValueError):
        flags = 0
    try:
        ang = float(italic_angle if italic_angle is not None else 0.0)
    except (TypeError, ValueError):
        ang = 0.0
    if font_weight is None:
        font_weight = desc.get('FontWeight', 0)
    try:
        peso = float(font_weight or 0)
    except (TypeError, ValueError):
        peso = 0.0
    # Familia: serif / mono / sans.
    es_mono = bool(flags & 1) or any(
        x in bajo for x in ('courier', 'mono', 'consol', 'menlo', 'fixed'))
    es_serif = bool(flags & 2) or any(
        x in bajo for x in ('times', 'serif', 'georgia', 'garamond',
                            'palatino', 'cambria', 'book', 'roman'))
    if es_mono:
        familia = 'Courier'
    elif es_serif:
        familia = 'Times'
    else:
        familia = 'Helvetica'
    negrita = bool(flags & (1 << 18)) or peso >= 600 or any(
        x in bajo for x in ('bold', 'black', 'heavy', 'semibold', 'demi'))
    cursiva = bool(flags & 64) or abs(ang) > 0.01 or any(
        x in bajo for x in ('italic', 'oblique', 'slanted'))
    if familia == 'Courier':
        if negrita and cursiva:
            return 'Courier-BoldOblique'
        if negrita:
            return 'Courier-Bold'
        if cursiva:
            return 'Courier-Oblique'
        return 'Courier'
    if familia == 'Times':
        if negrita and cursiva:
            return 'Times-BoldItalic'
        if negrita:
            return 'Times-Bold'
        if cursiva:
            return 'Times-Italic'
        return 'Times-Roman'
    if negrita and cursiva:
        return 'Helvetica-BoldOblique'
    if negrita:
        return 'Helvetica-Bold'
    if cursiva:
        return 'Helvetica-Oblique'
    return 'Helvetica'


def metricas(nombre):
    """Métricas básicas y anchos AFM de una fuente estándar (o sustituto)."""
    canon = resolver_estandar(nombre) if nombre not in METRICAS else nombre
    m = dict(METRICAS[canon])
    m['nombre'] = canon
    m['anchos'] = _anchos_por_nombre(canon)
    m['kerning'] = dict(KERNING.get(m['familia'], {}))
    return m


def _anchos_por_nombre(canon):
    if canon.startswith('Courier'):
        return {g: 600 for g in GLIFOS}
    inv = {gid: g for g, gid in GID.items()}
    return {inv[gid]: w for gid, w in _D.ANCHOS[canon].items()}


def _canon(nombre):
    if nombre in METRICAS:
        return nombre
    return resolver_estandar(nombre)


def ancho_glifo(nombre, glifo):
    """Ancho AFM (milésimas de em) de un nombre de glifo en una fuente."""
    canon = _canon(nombre)
    if canon.startswith('Courier'):
        return 600
    if isinstance(glifo, int):
        return _D.ANCHOS[canon].get(glifo, 0)
    gid = GID.get(str(glifo).lstrip('/'))
    if gid is None:
        return 0
    return _D.ANCHOS[canon].get(gid, 0)


def ascender(nombre):
    return METRICAS[_canon(nombre)]['ascender']


def descender(nombre):
    return METRICAS[_canon(nombre)]['descender']


def kerning(nombre, izquierda, derecha):
    """Kerning básico AFM (milésimas de em) entre dos nombres de glifo."""
    canon = _canon(nombre)
    fam = METRICAS[canon]['familia']
    return KERNING.get(fam, {}).get((str(izquierda).lstrip('/'),
                                     str(derecha).lstrip('/')), 0)


# ---------------------------------------------------------------------------
# Nombres de glifo <-> Unicode (AGL, uniXXXX, uXXXX, ligaduras, gNN)
# ---------------------------------------------------------------------------

_UNI_RE = re.compile(r'^uni([0-9A-Fa-f]{4})+$')
_U_RE = re.compile(r'^u([0-9A-Fa-f]{4,6})$')
_G_RE = re.compile(r'^(?:g|cid|glyph)(\d+)$')

# Espacios especiales y nombres de la lista AGL que glyphlist.js no incluye
# con ese alias (ISO 32000-1, Anexo D y AGL de Adobe).
_AGL_EXTRA = {
    'nbspace': 0x00A0, 'nonbreakingspace': 0x00A0,
    'enspace': 0x2002, 'emspace': 0x2003, 'threespace': 0x2004,
    'fourspace': 0x2005, 'sixspace': 0x2006, 'figurespace': 0x2007,
    'punctuationspace': 0x2008, 'thinspace': 0x2009, 'hairspace': 0x200A,
    'zerowidthspace': 0x200B, 'softhyphen': 0x00AD,
    'nonbreakinghyphen': 0x2011, 'figuredash': 0x2012,
    'twodotenleader': 0x2025, 'onedotenleader': 0x2024,
    'colonmonetary': 0x20A1, 'franc': 0x20A3, 'lira': 0x20A4,
    'peseta': 0x20A7, 'dong': 0x20AB, 'won': 0x20A9,
    'afii61352': 0x2116, 'estimated': 0x212E,
    'commaaccent': 0x0326, 'breve': 0x02D8, 'caron': 0x02C7,
    'circumflex': 0x02C6, 'dotaccent': 0x02D9, 'hungarumlaut': 0x02DD,
    'ogonek': 0x02DB, 'ring': 0x02DA, 'tilde': 0x02DC,
    'Delta': 0x2206, 'Omega': 0x2126, 'mu': 0x00B5, 'pi': 0x03C0,
}


def nombre_glifo_a_unicode(nombre):
    """Convierte un nombre de glifo PDF en texto Unicode, o None.

    Acepta nombres AGL (incluidas ligaduras fi/fl/ff/ffi/ffl y espacios
    especiales), `uniXXXX` (varios grupos de 4 hex), `uXXXX`..`uXXXXXX`,
    sufijos `.alt`/`.sc` y devuelve None para `gNN`, `cidNN`, `.notdef` o
    nombres desconocidos (no se inventa un punto de código).
    """
    if nombre is None:
        return None
    n = str(nombre)
    if n.startswith('/'):
        n = n[1:]
    if not n or n == '.notdef':
        return None
    if n in AGL:
        return chr(AGL[n])
    if n in _AGL_EXTRA:
        return chr(_AGL_EXTRA[n])
    # Quita sufijos de variante (A.sc, a.alt, ...).
    if '.' in n:
        base = n.split('.', 1)[0]
        if base in AGL:
            return chr(AGL[base])
        n = base
    if _UNI_RE.match(n):
        hexa = n[3:]
        try:
            return ''.join(chr(int(hexa[i:i + 4], 16))
                           for i in range(0, len(hexa), 4))
        except ValueError:
            return None
    if _U_RE.match(n):
        try:
            return chr(int(n[1:], 16))
        except ValueError:
            return None
    if _G_RE.match(n):
        return None
    return None


def unicode_a_nombre(cp, con_uni=True):
    """Nombre AGL (o `uniXXXX`) de un punto de código Unicode."""
    if isinstance(cp, str):
        if len(cp) != 1:
            return None
        cp = ord(cp)
    for n, v in AGL.items():
        if v == cp:
            return n
    for n, v in _AGL_EXTRA.items():
        if v == cp:
            return n
    if con_uni and 0 <= cp <= 0xFFFF:
        return 'uni%04X' % cp
    return None


# ---------------------------------------------------------------------------
# Codificaciones simples (código 0..255 -> nombre de glifo / gid / Unicode)
# ---------------------------------------------------------------------------

class EncodingSimple:
    """Codificación de fuente simple: base + `/Differences`.

    `mapa` es una lista de 256 nombres de glifo (o None).  Se construye desde
    un nombre (`/WinAnsiEncoding`, ...), desde el diccionario `/Encoding` de
    un PDF (`/BaseEncoding` + `/Differences`) o manualmente.
    """

    def __init__(self, nombre='StandardEncoding', nombres=None,
                 diferencias=None, base=None):
        self.base = base or nombre
        if nombres is None:
            nombres = self._nombres_de(self.base)
        self.mapa = list(nombres)
        self.diferencias = []
        if diferencias:
            self.aplicar_diferencias(diferencias)

    @staticmethod
    def _nombres_de(nombre):
        clave = nombre if nombre in ENCODINGS else None
        if clave is None:
            bajo = str(nombre or '').lower()
            for k in ENCODINGS:
                if k.lower() == bajo or k.lower().replace('encoding', '') == bajo:
                    clave = k
                    break
        if clave is None:
            # Por defecto de las fuentes de texto: StandardEncoding.
            clave = 'StandardEncoding'
        return list(ENCODINGS_NOMBRES[clave])

    @classmethod
    def desde_nombre(cls, nombre):
        return cls(nombre=nombre)

    @classmethod
    def desde_pdf(cls, valor, resolver=None, base_por_defecto='StandardEncoding'):
        """Construye desde el valor PDF de `/Encoding`.

        Acepta nombre (`/WinAnsiEncoding`), diccionario (`<< /BaseEncoding
        /WinAnsiEncoding /Differences [65 /Aacute ...] >>`) o cadena.  Si el
        valor es None se usa `base_por_defecto`.
        """
        if callable(resolver):
            valor = resolver(valor)
        if valor is None:
            return cls(nombre=base_por_defecto)
        if isinstance(valor, (bytes, bytearray)):
            valor = valor.decode('latin-1', 'replace')
        if isinstance(valor, str):
            v = valor.strip()
            if v.startswith('<<'):
                # Diccionario como texto: base y Differences muy simples.
                base = base_por_defecto
                m = re.search(r'/BaseEncoding\s*/([A-Za-z0-9]+)', v)
                if m:
                    base = m.group(1)
                difs = []
                md = re.search(r'/Differences\s*\[(.*?)\]', v, re.S)
                if md:
                    for tok in re.findall(r'/[^\s\[\]<>()]+|-?\d+', md.group(1)):
                        if tok.startswith('/'):
                            difs.append(tok[1:])
                        else:
                            difs.append(int(tok))
                return cls(nombre=base, diferencias=difs)
            return cls(nombre=v.lstrip('/'))
        if isinstance(valor, dict):
            base = valor.get('BaseEncoding') or valor.get('base')
            if isinstance(base, (bytes, bytearray)):
                base = base.decode('latin-1')
            if isinstance(base, str):
                base = base.lstrip('/')
            base = base or base_por_defecto
            difs = valor.get('Differences', valor.get('diferencias'))
            if isinstance(difs, (bytes, bytearray)):
                difs = difs.decode('latin-1')
            return cls(nombre=base, diferencias=difs)
        return cls(nombre=base_por_defecto)

    def aplicar_diferencias(self, diferencias):
        if isinstance(diferencias, (bytes, bytearray)):
            diferencias = diferencias.decode('latin-1')
        if isinstance(diferencias, str):
            tokens = []
            for tok in re.findall(r'/[^\s\[\]<>()]+|-?\d+', diferencias):
                tokens.append(tok[1:] if tok.startswith('/') else int(tok))
            diferencias = tokens
        codigo = 0
        for item in diferencias:
            if isinstance(item, (bytes, bytearray)):
                item = item.decode('latin-1')
            if isinstance(item, (int, float)):
                codigo = int(item)
            elif isinstance(item, str):
                nombre = item.lstrip('/')
                self.mapa[codigo & 0xFF] = nombre
                self.diferencias.append((codigo & 0xFF, nombre))
                codigo += 1

    def nombre(self, codigo):
        return self.mapa[int(codigo) & 0xFF]

    def gid(self, codigo):
        n = self.nombre(codigo)
        if n is None:
            return 0
        return GID.get(n, 0)

    def a_nombre(self, codigo):
        return self.nombre(codigo)

    def a_unicode(self, codigo):
        n = self.nombre(codigo)
        if n is None:
            return None
        return nombre_glifo_a_unicode(n)

    def codigo_de_nombre(self, nombre):
        nombre = str(nombre).lstrip('/')
        for i, n in enumerate(self.mapa):
            if n == nombre:
                return i
        return None

    def codificar(self, texto):
        """Cadena Unicode -> bytes en esta codificación (None si falta)."""
        inv = {}
        for i in range(256):
            u = self.a_unicode(i)
            if u is not None and len(u) == 1:
                inv.setdefault(ord(u), i)
        salida = bytearray()
        for ch in texto:
            if ord(ch) in inv:
                salida.append(inv[ord(ch)])
            else:
                raise UnicodeEncodeError(self.base, texto, 0, 1,
                                         'sin glifo para %r' % ch)
        return bytes(salida)


def encoding_estandar(nombre='StandardEncoding'):
    return EncodingSimple(nombre=nombre)


# ---------------------------------------------------------------------------
# PDFDocEncoding (Anexo D.2): cadenas de texto del PDF, no de fuentes
# ---------------------------------------------------------------------------

_PDFDOC_ESPECIAL = {
    0x18: 0x02D8, 0x19: 0x02C7, 0x1A: 0x02C6, 0x1B: 0x02D9,
    0x1C: 0x02DD, 0x1D: 0x02DB, 0x1E: 0x02DA, 0x1F: 0x02DC,
    0x80: 0x2022, 0x81: 0x2020, 0x82: 0x2021, 0x83: 0x2026,
    0x84: 0x2014, 0x85: 0x2013, 0x86: 0x0192, 0x87: 0x2044,
    0x88: 0x2039, 0x89: 0x203A, 0x8A: 0x2212, 0x8B: 0x2030,
    0x8C: 0x201E, 0x8D: 0x201C, 0x8E: 0x201D, 0x8F: 0x2018,
    0x90: 0x2019, 0x91: 0x201A, 0x92: 0x2122, 0x93: 0xFB01,
    0x94: 0xFB02, 0x95: 0x0141, 0x96: 0x0152, 0x97: 0x0160,
    0x98: 0x0178, 0x99: 0x017D, 0x9A: 0x0131, 0x9B: 0x0142,
    0x9C: 0x0153, 0x9D: 0x0161, 0x9E: 0x017E, 0xA0: 0x20AC,
}
# 0xA1..0xFF coincide con Latin-1 salvo 0xAD (guion blando), que en
# PDFDocEncoding es un guion normal? La tabla ISO deja 0xA0=Euro y el resto
# igual que Latin-1; 0x7F y 0x9F no están definidos.
PDFDOC_ENCODING = tuple(
    _PDFDOC_ESPECIAL.get(i, i if 0x20 <= i <= 0x7E or 0xA1 <= i <= 0xFF
                         else (i if i < 0x18 else 0xFFFD))
    for i in range(256)
)


def pdfdoc_a_unicode(byte):
    return chr(PDFDOC_ENCODING[int(byte) & 0xFF])


def pdfdoc_decode(datos):
    return ''.join(chr(PDFDOC_ENCODING[b]) for b in bytes(datos))


def pdfdoc_encode(texto):
    inv = {}
    for i, cp in enumerate(PDFDOC_ENCODING):
        if cp != 0xFFFD:
            inv.setdefault(cp, i)
    return bytes(inv.get(ord(ch), ord('?')) for ch in texto)


# ---------------------------------------------------------------------------
# Anchuras estándar: AFM + Widths/FirstChar/MissingWidth + FontMatrix
# ---------------------------------------------------------------------------

def anchos_desde_widths(widths, first_char=0, last_char=None, missing=0,
                        base=None, nombre='Helvetica', encoding=None,
                        differences=None):
    """Tabla de 256 anchos combinando `/Widths` y las métricas estándar.

    - Si `widths` es None se usan los anchos AFM de la fuente estándar
      `nombre` según `encoding`/`differences` (sin aplicar kerning: en PDF
      el kerning se expresa con ajustes de `TJ`, no con la tabla AFM).
    - Si `widths` está presente, `widths[i]` es el ancho del código
      `first_char + i`; los códigos fuera de `[first_char, last_char]` usan
      `missing` (`/MissingWidth`, 0 por defecto), como manda ISO 32000.
    """
    canon = _canon(nombre)
    enc = (encoding if isinstance(encoding, EncodingSimple)
           else EncodingSimple(nombre=encoding or METRICAS[canon]['encoding']))
    if differences:
        enc = EncodingSimple(nombre=enc.base, nombres=enc.mapa,
                             diferencias=differences)
    tabla = [0] * 256
    if widths is None:
        for c in range(256):
            g = enc.nombre(c)
            if g is not None:
                tabla[c] = ancho_glifo(canon, g)
        return tabla
    n = len(widths)
    if last_char is None:
        last_char = first_char + n - 1
    for c in range(256):
        if first_char <= c <= last_char and c - first_char < n:
            w = widths[c - first_char]
            tabla[c] = int(round(w)) if w is not None else int(missing)
        else:
            tabla[c] = int(missing)
    return tabla


def tabla_anchos_estandar(nombre, encoding=None, differences=None):
    """Tupla de 256 anchos AFM (milésimas de em) de una estándar."""
    return tuple(anchos_desde_widths(None, nombre=nombre, encoding=encoding,
                                     differences=differences))


def ancho_estandar(codigo, nombre=None, encoding=None, differences=None):
    """Ancho AFM (milésimas de em) de un código simple."""
    canon = _canon(nombre or 'Helvetica')
    enc = (encoding if isinstance(encoding, EncodingSimple)
           else EncodingSimple(nombre=encoding or METRICAS[canon]['encoding']))
    if differences:
        enc = EncodingSimple(nombre=enc.base, nombres=enc.mapa,
                             diferencias=differences)
    g = enc.nombre(int(codigo) & 0xFF)
    if g is None:
        return 0
    return ancho_glifo(canon, g)


def ancho_efectivo(nombre, codigo, widths=None, first_char=0,
                   missing_width=0, encoding=None, differences=None,
                   font_matrix=None):
    """Ancho final (milésimas de em) aplicando Widths/MissingWidth/FontMatrix.

    Para Type3, `font_matrix` (a,b,c,d,e,f) escala el ancho en espacio de
    glifo a espacio de texto (a*1000 milésimas de em).
    """
    canon = _canon(nombre)
    w = None
    if widths is not None:
        i = int(codigo) - int(first_char)
        if 0 <= i < len(widths) and widths[i] is not None:
            w = float(widths[i])
        else:
            w = float(missing_width)
    else:
        w = float(ancho_estandar(codigo, canon, encoding, differences))
    if font_matrix is not None:
        try:
            w *= float(font_matrix[0]) * 1000.0
        except (TypeError, ValueError, IndexError):
            pass
    return int(round(w))


# ---------------------------------------------------------------------------
# ToUnicode (para el modelo Python; el runtime BF no lo usa para pintar)
# ---------------------------------------------------------------------------

class ToUnicode:
    """Mapa código (simple o CID) -> texto Unicode a partir de un CMap ToUnicode.

    Reutiliza `fuentes_type1.CMapUnicode` cuando está disponible (parsea
    `beginbfchar`/`beginbfrange`, arrays y ligaduras); si no, acepta un
    diccionario `codigo -> str` o `codigo -> punto de código`.
    """

    def __init__(self, mapa=None, cmap=None):
        self.mapa = {}
        if isinstance(mapa, dict):
            for k, v in mapa.items():
                self.mapa[int(k)] = (v if isinstance(v, str) else chr(int(v)))
        self.cmap = cmap

    @classmethod
    def parse(cls, datos):
        if isinstance(datos, (bytes, bytearray)):
            texto = bytes(datos).decode('latin-1', 'replace')
        else:
            texto = str(datos)
        try:
            import fuentes_type1 as _t1
            cmap = _t1.CMapUnicode.parse(bytes(datos) if isinstance(
                datos, (bytes, bytearray)) else texto.encode('latin-1'))
            obj = cls(cmap=cmap)
            return obj
        except Exception:
            pass
        # Analizador mínimo de bfchar/bfrange para no depender del módulo.
        mapa = {}
        for m in re.finditer(
                r'beginbfchar(.*?)endbfchar', texto, re.S):
            for a, b in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>',
                                   m.group(1)):
                mapa[int(a, 16)] = _hex_utf16be(b)
        for m in re.finditer(
                r'beginbfrange(.*?)endbfrange', texto, re.S):
            cuerpo = m.group(1)
            for a, b, c in re.findall(
                    r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>',
                    cuerpo):
                lo, hi, dst = int(a, 16), int(b, 16), int(c, 16)
                for k in range(lo, min(hi, lo + 65535) + 1):
                    mapa[k] = chr(dst + (k - lo))
        return cls(mapa=mapa)

    def texto(self, codigo, nbytes=1):
        if self.cmap is not None:
            try:
                return self.cmap.texto(int(codigo), int(nbytes))
            except Exception:
                pass
        return self.mapa.get(int(codigo))

    def decodificar(self, datos):
        out = []
        if self.cmap is not None:
            try:
                return self.cmap.decodificar(bytes(datos))
            except Exception:
                pass
        for b in bytes(datos):
            out.append(self.mapa.get(b, chr(b)))
        return ''.join(out)


def _hex_utf16be(h):
    raw = bytes.fromhex(h if len(h) % 2 == 0 else '0' + h)
    return raw.decode('utf-16-be', 'replace')


def cargar_to_unicode(datos):
    return ToUnicode.parse(datos)


# ---------------------------------------------------------------------------
# Datos compactos para el emisor BF (fuentes_runtime.py)
# ---------------------------------------------------------------------------
# las que piden la Times de siempre y no la Times New Roman
CLASICAS = ('Times', 'Times-Roman', 'Times-Bold', 'Times-Italic',
            'Times-BoldItalic')


def datos_bf():
    """Tablas numéricas que necesita el runtime Brainfuck.

    Devuelve un diccionario con:
      `enc`: 6 tablas de 256 gids (0 = desconocido);
      `anchos`: por fuente no Courier (ids 4..13) dict gid -> ancho;
      `gid_ascii`: ascii 0..127 por gid;
      `uni`: tabla densa uni -> gid para UNI_RANGOS;
      `nombre_keys`/`nombre_vals`: tabla hash abierta de nombres de glifo;
      `fuentes`: lista de (h1, h2, len, font_id) para BaseFont y alias.
    """
    enc = [list(ENCODINGS[n]) for n in ENCODINGS_PDF]
    anchos = {}
    for i, n in enumerate(NOMBRES_ESTANDAR):
        if n.startswith('Courier'):
            continue
        anchos[i] = dict(_D.ANCHOS[n])
    # Claves de BaseFont: nombres canónicos y alias -> id canónico.
    fuentes = []
    for nombre, canon in _ALIAS_PDF:
        fid = NOMBRES_ESTANDAR.index(canon)
        h1, h2, l = _hash_nombre(nombre)
        fuentes.append((h1, h2, l, fid))
    # Quita duplicados exactos.
    vistas = set()
    fuentes_unicas = []
    for f in fuentes:
        if f[:3] not in vistas:
            vistas.add(f[:3])
            fuentes_unicas.append(f)
    return {
        'enc': enc,
        'anchos': anchos,
        'gid_ascii': list(GID_ASCII),
        'uni_rangos': UNI_RANGOS,
        'uni': list(UNI_TAB),
        'nombre_keys': list(NOMBRE_KEYS),
        'nombre_vals': list(NOMBRE_VALS),
        'fuentes': fuentes_unicas,
    }


__all__ = [
    'NOMBRES_ESTANDAR', 'METRICAS', 'ENCODINGS', 'ENCODINGS_PDF', 'ID_ENCODING',
    'GLIFOS', 'GID', 'N_GLIFOS', 'AGL', 'KERNING', 'EncodingSimple',
    'PDFDOC_ENCODING', 'ToUnicode', 'resolver_estandar', 'sustituto_estandar',
    'metricas', 'ancho_glifo', 'ascender', 'descender', 'kerning',
    'nombre_glifo_a_unicode', 'unicode_a_nombre', 'pdfdoc_a_unicode',
    'pdfdoc_decode', 'pdfdoc_encode', 'anchos_desde_widths',
    'tabla_anchos_estandar', 'ancho_estandar', 'ancho_efectivo',
    'cargar_to_unicode', 'encoding_estandar', 'datos_bf', 'clave_nombre',
    'slot_nombre',
]
# Alias pedido por el enunciado.
sustituto_estandar = resolver_estandar
