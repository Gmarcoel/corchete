"""Codificación de texto, CMaps y fuentes compuestas (Type0/CID) en runtime.

Este módulo completa el camino runtime de fuentes de Corchete
(``fuentes_runtime.py``) con la parte de ISO 32000 dedicada a **codificar
cadenas y mapearlas a glifos/CID y métricas**:

* Encodings simples: StandardEncoding, WinAnsiEncoding, MacRomanEncoding,
  MacExpertEncoding, PDFDocEncoding, Symbol y ZapfDingbats, y el diccionario
  ``/Encoding << /BaseEncoding ... /Differences [ ... ] >>``.  El resultado
  por código es un punto de código Unicode (``TR_GLYPH``) y un código de la
  fuente bitmap 8x8 para el respaldo de dibujo (``TR_BMP``); la interfaz para
  el motor de contornos (``task_fonts``) es el propio ``TR_GLYPH``/``TR_CID``.
* Fuentes compuestas Type0 (CIDFontType0/CIDFontType2): ``/Encoding`` como
  nombre predefinido (Identity-H/V, UTF-16/UCS2, GBK, Big5, Shift-JIS, EUC,
  KSC/UHC, Roman) o como CMap embebido en un stream (Flate o plano).
* Intérprete de CMap en BF a partir de los bytes del stream: ``codespacerange``
  (longitudes 1/2/4 y variables), ``cidrange``, ``cidchar``, ``notdefrange``,
  ``usecmap`` (Identity-H/V y predefinidos básicos) y ``/WMode``.
* Métricas: ``/W``, ``/DW``, ``/W2``, ``/DW2`` (avance vertical y vector de
  posición ``(vx, vy)``), ``/Widths``, ``/FirstChar``, ``/LastChar``,
  ``/MissingWidth`` y ``/FontDescriptor``.  El avance horizontal y vertical se
  expone a ``lector.py`` en las mismas celdas Q8.8 del camino de texto.
* ``/ToUnicode``: se parsea como apoyo de extracción (``bfchar``/``bfrange``
  básicos, primer punto de código; las ligaduras múltiples se truncan al
  primero).  No interviene en el dibujo.

Todo es Brainfuck estándar emitido con ``bfasm.BF``; los accesos indexados a
la arena usan los idiomas canónicos de ``inflate.py`` (``bf2c.py`` los baja a
O(1); en un intérprete BF puro la caída es lenta pero correcta).  Las tablas
de codificación viven en la zona libre de la arena 20 030 000..20 099 999
(por debajo de ``CAM_STATE_LOG`` y muy por debajo de ``PDF_BASE``).  Las
celdas de estado/trabajo ocupan el hueco estático libre 10500..10999 (entre
los buffers de anotaciones que acaban en ~10141 y ``_MINI_BASE=11000``); en
el lector completo se inicializan al arrancar con ``inicializar(b)``.
"""

from __future__ import annotations

import unicodedata

import cmaps
import inflate

# ---------------------------------------------------------------------------
# 1. Tablas de codificaciones simples (Python; también oráculo de las pruebas)
# ---------------------------------------------------------------------------

MODO_STANDARD = 0
MODO_WINANSI = 1
MODO_MACROMAN = 2
MODO_MACEXPERT = 3
MODO_PDFDOC = 4
MODO_SYMBOL = 5
MODO_ZAPFDINGBATS = 6
N_MODOS_ENC = 7

NOMBRES_BASE = {
    'StandardEncoding': MODO_STANDARD,
    'WinAnsiEncoding': MODO_WINANSI,
    'MacRomanEncoding': MODO_MACROMAN,
    'MacExpertEncoding': MODO_MACEXPERT,
    'PDFDocEncoding': MODO_PDFDOC,
    'SymbolEncoding': MODO_SYMBOL,
    'ZapfDingbatsEncoding': MODO_ZAPFDINGBATS,
}

# Nombres de glifos ASCII de Adobe (32..126); los mismos que usa
# fuentes_type1.py para StandardEncoding/WinAnsi.
_NOMBRES_ASCII = (
    'space exclam quotedbl numbersign dollar percent ampersand quoteright '
    'parenleft parenright asterisk plus comma hyphen period slash zero one '
    'two three four five six seven eight nine colon semicolon less equal '
    'greater question at A B C D E F G H I J K L M N O P Q R S T U V W X Y Z '
    'bracketleft backslash bracketright asciicircum underscore quoteleft '
    'a b c d e f g h i j k l m n o p q r s t u v w x y z braceleft bar '
    'braceright asciitilde'
).split()

_NOMBRES_WIN_EXTRA = {
    128: 'Euro', 129: 'bullet', 130: 'quotesinglbase', 131: 'florin',
    132: 'quotedblbase', 133: 'ellipsis', 134: 'dagger', 135: 'daggerdbl',
    136: 'circumflex', 137: 'perthousand', 138: 'Scaron', 139: 'guilsinglleft',
    140: 'OE', 141: 'bullet', 142: 'Zcaron', 143: 'bullet',
    144: 'bullet', 145: 'quoteleft', 146: 'quoteright', 147: 'quotedblleft',
    148: 'quotedblright', 149: 'bullet', 150: 'endash', 151: 'emdash',
    152: 'tilde', 153: 'trademark', 154: 'scaron', 155: 'guilsinglright',
    156: 'oe', 157: 'bullet', 158: 'zcaron', 159: 'Ydieresis',
    160: 'space', 161: 'exclamdown', 162: 'cent', 163: 'sterling',
    164: 'currency', 165: 'yen', 166: 'brokenbar', 167: 'section',
    168: 'dieresis', 169: 'copyright', 170: 'ordfeminine',
    171: 'guillemotleft', 172: 'logicalnot', 173: 'hyphen', 174: 'registered',
    175: 'macron', 176: 'degree', 177: 'plusminus', 178: 'twosuperior',
    179: 'threesuperior', 180: 'acute', 181: 'mu', 182: 'paragraph',
    183: 'periodcentered', 184: 'cedilla', 185: 'onesuperior',
    186: 'ordmasculine', 187: 'guillemotright', 188: 'onequarter',
    189: 'onehalf', 190: 'threequarters', 191: 'questiondown',
    192: 'Agrave', 193: 'Aacute', 194: 'Acircumflex', 195: 'Atilde',
    196: 'Adieresis', 197: 'Aring', 198: 'AE', 199: 'Ccedilla',
    200: 'Egrave', 201: 'Eacute', 202: 'Ecircumflex', 203: 'Edieresis',
    204: 'Igrave', 205: 'Iacute', 206: 'Icircumflex', 207: 'Idieresis',
    208: 'Eth', 209: 'Ntilde', 210: 'Ograve', 211: 'Oacute',
    212: 'Ocircumflex', 213: 'Otilde', 214: 'Odieresis', 215: 'multiply',
    216: 'Oslash', 217: 'Ugrave', 218: 'Uacute', 219: 'Ucircumflex',
    220: 'Udieresis', 221: 'Yacute', 222: 'Thorn', 223: 'germandbls',
    224: 'agrave', 225: 'aacute', 226: 'acircumflex', 227: 'atilde',
    228: 'adieresis', 229: 'aring', 230: 'ae', 231: 'ccedilla',
    232: 'egrave', 233: 'eacute', 234: 'ecircumflex', 235: 'edieresis',
    236: 'igrave', 237: 'iacute', 238: 'icircumflex', 239: 'idieresis',
    240: 'eth', 241: 'ntilde', 242: 'ograve', 243: 'oacute',
    244: 'ocircumflex', 245: 'otilde', 246: 'odieresis', 247: 'divide',
    248: 'oslash', 249: 'ugrave', 250: 'uacute', 251: 'ucircumflex',
    252: 'udieresis', 253: 'yacute', 254: 'thorn', 255: 'ydieresis',
}

# Nombres -> Unicode (subconjunto Adobe Glyph List suficiente para
# Differences, WinAnsi/Standard, acentos, ligaduras y símbolos usuales).
NOMBRE_A_UNICODE = {}
_AGL_BASE = {
    'space': 0x20, 'exclam': 0x21, 'quotedbl': 0x22, 'numbersign': 0x23,
    'dollar': 0x24, 'percent': 0x25, 'ampersand': 0x26, 'quotesingle': 0x27,
    'quoteright': 0x2019, 'parenleft': 0x28, 'parenright': 0x29,
    'asterisk': 0x2A, 'plus': 0x2B, 'comma': 0x2C, 'hyphen': 0x2D,
    'period': 0x2E, 'slash': 0x2F, 'colon': 0x3A, 'semicolon': 0x3B,
    'less': 0x3C, 'equal': 0x3D, 'greater': 0x3E, 'question': 0x3F,
    'at': 0x40, 'bracketleft': 0x5B, 'backslash': 0x5C,
    'bracketright': 0x5D, 'asciicircum': 0x5E, 'underscore': 0x5F,
    'quoteleft': 0x2018, 'grave': 0x60, 'braceleft': 0x7B, 'bar': 0x7C,
    'braceright': 0x7D, 'asciitilde': 0x7E, 'exclamdown': 0xA1,
    'cent': 0xA2, 'sterling': 0xA3, 'currency': 0xA4, 'yen': 0xA5,
    'brokenbar': 0xA6, 'section': 0xA7, 'dieresis': 0xA8, 'copyright': 0xA9,
    'ordfeminine': 0xAA, 'guillemotleft': 0xAB, 'logicalnot': 0xAC,
    'softhyphen': 0xAD, 'registered': 0xAE, 'macron': 0xAF, 'degree': 0xB0,
    'plusminus': 0xB1, 'twosuperior': 0xB2, 'threesuperior': 0xB3,
    'acute': 0xB4, 'mu': 0xB5, 'paragraph': 0xB6, 'periodcentered': 0xB7,
    'cedilla': 0xB8, 'onesuperior': 0xB9, 'ordmasculine': 0xBA,
    'guillemotright': 0xBB, 'onequarter': 0xBC, 'onehalf': 0xBD,
    'threequarters': 0xBE, 'questiondown': 0xBF,
    'Agrave': 0xC0, 'Aacute': 0xC1, 'Acircumflex': 0xC2, 'Atilde': 0xC3,
    'Adieresis': 0xC4, 'Aring': 0xC5, 'AE': 0xC6, 'Ccedilla': 0xC7,
    'Egrave': 0xC8, 'Eacute': 0xC9, 'Ecircumflex': 0xCA, 'Edieresis': 0xCB,
    'Igrave': 0xCC, 'Iacute': 0xCD, 'Icircumflex': 0xCE, 'Idieresis': 0xCF,
    'Eth': 0xD0, 'Ntilde': 0xD1, 'Ograve': 0xD2, 'Oacute': 0xD3,
    'Ocircumflex': 0xD4, 'Otilde': 0xD5, 'Odieresis': 0xD6, 'multiply': 0xD7,
    'Oslash': 0xD8, 'Ugrave': 0xD9, 'Uacute': 0xDA, 'Ucircumflex': 0xDB,
    'Udieresis': 0xDC, 'Yacute': 0xDD, 'Thorn': 0xDE, 'germandbls': 0xDF,
    'agrave': 0xE0, 'aacute': 0xE1, 'acircumflex': 0xE2, 'atilde': 0xE3,
    'adieresis': 0xE4, 'aring': 0xE5, 'ae': 0xE6, 'ccedilla': 0xE7,
    'egrave': 0xE8, 'eacute': 0xE9, 'ecircumflex': 0xEA, 'edieresis': 0xEB,
    'igrave': 0xEC, 'iacute': 0xED, 'icircumflex': 0xEE, 'idieresis': 0xEF,
    'eth': 0xF0, 'ntilde': 0xF1, 'ograve': 0xF2, 'oacute': 0xF3,
    'ocircumflex': 0xF4, 'otilde': 0xF5, 'odieresis': 0xF6, 'divide': 0xF7,
    'oslash': 0xF8, 'ugrave': 0xF9, 'uacute': 0xFA, 'ucircumflex': 0xFB,
    'udieresis': 0xFC, 'yacute': 0xFD, 'thorn': 0xFE, 'ydieresis': 0xFF,
    'Euro': 0x20AC, 'quotesinglbase': 0x201A, 'florin': 0x0192,
    'quotedblbase': 0x201E, 'ellipsis': 0x2026, 'dagger': 0x2020,
    'daggerdbl': 0x2021, 'circumflex': 0x02C6, 'perthousand': 0x2030,
    'Scaron': 0x0160, 'guilsinglleft': 0x2039, 'OE': 0x0152,
    'Zcaron': 0x017D, 'quoteleft': 0x2018, 'quoteright': 0x2019,
    'quotedblleft': 0x201C, 'quotedblright': 0x201D, 'bullet': 0x2022,
    'endash': 0x2013, 'emdash': 0x2014, 'tilde': 0x02DC,
    'trademark': 0x2122, 'scaron': 0x0161, 'guilsinglright': 0x203A,
    'oe': 0x0153, 'zcaron': 0x017E, 'Ydieresis': 0x0178,
    'fi': 0xFB01, 'fl': 0xFB02, 'ff': 0xFB00, 'ffi': 0xFB03,
    'ffl': 0xFB04, 'dotlessi': 0x0131, 'Lslash': 0x0141, 'lslash': 0x0142,
    'fraction': 0x2044, 'breve': 0x02D8, 'dotaccent': 0x02D9,
    'hungarumlaut': 0x02DD, 'ogonek': 0x02DB, 'caron': 0x02C7,
    'minus': 0x2212, 'nbspace': 0xA0, 'nonbreakingspace': 0xA0,
    'notequal': 0x2260, 'infinity': 0x221E, 'lessequal': 0x2264,
    'greaterequal': 0x2265, 'partialdiff': 0x2202, 'summation': 0x2211,
    'product': 0x220F, 'pi': 0x03C0, 'integral': 0x222B, 'Omega': 0x03A9,
    'radical': 0x221A, 'approxequal': 0x2248, 'Delta': 0x0394,
    'lozenge': 0x25CA, 'apple': 0xF8FF, 'minusplus': 0x2213,
    'Ohm': 0x2126, 'Idotaccent': 0x0130, 'gbreve': 0x011F, 'Scedilla': 0x015E,
    'scedilla': 0x015F, 'Cacute': 0x0106, 'cacute': 0x0107,
    'Ccaron': 0x010C, 'ccaron': 0x010D, 'Dcroat': 0x0110, 'dcroat': 0x0111,
    'Eogonek': 0x0118, 'eogonek': 0x0119, 'Ecaron': 0x011A, 'ecaron': 0x011B,
    'Aogonek': 0x0104, 'aogonek': 0x0105, 'Nacute': 0x0143, 'nacute': 0x0144,
    'Ncaron': 0x0147, 'ncaron': 0x0148, 'Rcaron': 0x0158, 'rcaron': 0x0159,
    'Sacute': 0x015A, 'sacute': 0x015B, 'Zacute': 0x0179, 'zacute': 0x017A,
    'Zdotaccent': 0x017B, 'zdotaccent': 0x017C, 'Tcommaaccent': 0x0162,
    'tcommaaccent': 0x0163, 'Uring': 0x016E, 'uring': 0x016F,
    'Amacron': 0x0100, 'amacron': 0x0101, 'Emacron': 0x0112, 'emacron': 0x0113,
    'Imacron': 0x012A, 'imacron': 0x012B, 'Omacron': 0x014C, 'omacron': 0x014D,
    'Umacron': 0x016A, 'umacron': 0x016B,
    # Símbolos griegos y matemáticos usuales de Symbol
    'alpha': 0x03B1, 'beta': 0x03B2, 'gamma': 0x03B3, 'delta': 0x03B4,
    'epsilon': 0x03B5, 'zeta': 0x03B6, 'eta': 0x03B7, 'theta': 0x03B8,
    'iota': 0x03B9, 'kappa': 0x03BA, 'lambda': 0x03BB, 'nu': 0x03BD,
    'xi': 0x03BE, 'omicron': 0x03BF, 'rho': 0x03C1, 'sigma': 0x03C3,
    'tau': 0x03C4, 'upsilon': 0x03C5, 'phi': 0x03C6, 'chi': 0x03C7,
    'psi': 0x03C8, 'omega': 0x03C9, 'Alpha': 0x0391, 'Beta': 0x0392,
    'Gamma': 0x0393, 'Epsilon': 0x0395, 'Zeta': 0x0396, 'Eta': 0x0397,
    'Theta': 0x0398, 'Iota': 0x0399, 'Kappa': 0x039A, 'Lambda': 0x039B,
    'Mu': 0x039C, 'Nu': 0x039D, 'Xi': 0x039E, 'Omicron': 0x039F,
    'Pi': 0x03A0, 'Rho': 0x03A1, 'Sigma': 0x03A3, 'Tau': 0x03A4,
    'Upsilon': 0x03A5, 'Phi': 0x03A6, 'Chi': 0x03A7, 'Psi': 0x03A8,
    'Sigma1': 0x03C2, 'theta1': 0x03D1, 'phi1': 0x03D5, 'omega1': 0x03D6,
    'aleph': 0x2135, 'suchthat': 0x2203, 'universal': 0x2200,
    'existential': 0x2203, 'emptyset': 0x2205, 'intersection': 0x2229,
    'union': 0x222A, 'propersubset': 0x2282, 'propersuperset': 0x2283,
    'notsubset': 0x2284, 'reflexsubset': 0x2286, 'reflexsuperset': 0x2287,
    'circleplus': 0x2295, 'circlemultiply': 0x2297, 'perpendicular': 0x22A5,
    'dotmath': 0x22C5, 'equivalence': 0x2261, 'arrowright': 0x2192,
    'arrowleft': 0x2190, 'arrowup': 0x2191, 'arrowdown': 0x2193,
    'arrowboth': 0x2194, 'arrowupdn': 0x2195,
    'a1': 0x2701, 'a2': 0x2702, 'a3': 0x2703, 'a4': 0x2704,
    'a5': 0x260E, 'a6': 0x2706, 'a7': 0x2707, 'a8': 0x2708,
    'a9': 0x2709, 'a10': 0x261B, 'a11': 0x261E, 'a12': 0x270C,
    'a13': 0x270D, 'a14': 0x270E, 'a15': 0x270F, 'a16': 0x2710,
    'a17': 0x2711, 'a18': 0x2712, 'a19': 0x2713, 'a20': 0x2714,
}

# MacRoman: decodificación directa del códec de Python + nombres usuales.
def _tabla_por_codec(codec):
    t = {}
    for c in range(256):
        try:
            ch = bytes([c]).decode(codec)
        except Exception:
            continue
        if ch:
            t[c] = ord(ch)
    return t


_TABLA_MACROMAN = _tabla_por_codec('mac_roman')
for _c, _u in list(_TABLA_MACROMAN.items()):
    if _u < 0x20:
        _TABLA_MACROMAN.pop(_c, None)
_TABLA_MACROMAN[0x20] = 0x20
_TABLA_MACROMAN[0x7F] = 0x7F

_TABLA_WINANSI = _tabla_por_codec('cp1252')
_TABLA_WINANSI[32] = 32
for _c in range(129, 160):
    if _c not in _TABLA_WINANSI:
        _TABLA_WINANSI[_c] = 0x2022  # bullet, como en WinAnsi de facto
_TABLA_WINANSI[0xA0] = 0x20
_TABLA_WINANSI[0xAD] = 0x2D

# StandardEncoding: ASCII con comillas tipográficas en 0x27/0x60 y nombres
# altos de la tabla de Adobe.
_TABLA_STANDARD = {c: c for c in range(32, 127)}
_TABLA_STANDARD[0x27] = 0x2019
_TABLA_STANDARD[0x60] = 0x2018
_TABLA_STANDARD.update({
    0xA1: 0xA1, 0xA2: 0xA2, 0xA3: 0xA3, 0xA4: 0x2044, 0xA5: 0xA5,
    0xA6: 0x0192, 0xA7: 0xA7, 0xA8: 0xA4, 0xA9: 0x27, 0xAA: 0x201C,
    0xAB: 0xAB, 0xAC: 0x2039, 0xAD: 0x203A, 0xAE: 0xFB01, 0xAF: 0xFB02,
    0xB1: 0x2013, 0xB2: 0x2020, 0xB3: 0x2021, 0xB4: 0xB7, 0xB6: 0xB6,
    0xB7: 0x2022, 0xB8: 0x201A, 0xB9: 0x201E, 0xBA: 0x201D, 0xBB: 0xBB,
    0xBC: 0x2026, 0xBD: 0x2030, 0xBF: 0xBF, 0xC1: 0x60, 0xC2: 0xB4,
    0xC3: 0x2C6, 0xC4: 0x2DC, 0xC5: 0xAF, 0xC6: 0x2D8, 0xC7: 0x2D9,
    0xC8: 0xA8, 0xCA: 0x2DA, 0xCB: 0xB8, 0xCD: 0x2DD, 0xCE: 0x2DB,
    0xCF: 0x2C7, 0xD0: 0x2014, 0xE1: 0xC6, 0xE3: 0xAA, 0xE8: 0x141,
    0xE9: 0xD8, 0xEA: 0x152, 0xEB: 0xBA, 0xF1: 0xE6, 0xF5: 0x131,
    0xF8: 0x142, 0xF9: 0xF8, 0xFA: 0x153, 0xFB: 0xDF,
})

# PDFDocEncoding (ISO 32000, D.2): Latin-1 con especiales 0x18..0x1F y
# 0x80..0xA0; el resto coincide con Latin-1.
_TABLA_PDFDOC = {c: c for c in range(32, 127)}
_TABLA_PDFDOC.update({
    0x18: 0x2D8, 0x19: 0x2C7, 0x1A: 0x2C6, 0x1B: 0x2D9, 0x1C: 0x2DD,
    0x1D: 0x2DB, 0x1E: 0x2DA, 0x1F: 0x2DC,
    0x80: 0x2022, 0x81: 0x2020, 0x82: 0x2021, 0x83: 0x2026,
    0x84: 0x2014, 0x85: 0x2013, 0x86: 0x0192, 0x87: 0x2044,
    0x88: 0x2039, 0x89: 0x203A, 0x8A: 0x2212, 0x8B: 0x2030,
    0x8C: 0x201E, 0x8D: 0x201C, 0x8E: 0x201D, 0x8F: 0x2018,
    0x90: 0x2019, 0x91: 0x201A, 0x92: 0x2122, 0x93: 0xFB01,
    0x94: 0xFB02, 0x95: 0x0141, 0x96: 0x0152, 0x97: 0x0160,
    0x98: 0x0178, 0x99: 0x017D, 0x9A: 0x0131, 0x9B: 0x0142,
    0x9C: 0x0153, 0x9D: 0x0161, 0x9E: 0x017E, 0xA0: 0x20AC,
})
for _c in range(0xA1, 256):
    _TABLA_PDFDOC.setdefault(_c, _c)

# Symbol: tabla básica de la fuente Symbol (ISO 32000, D.5).
_TABLA_SYMBOL = {
    0x20: 0x20, 0x21: 0x21, 0x22: 0x2200, 0x23: 0x23, 0x24: 0x2203,
    0x25: 0x25, 0x26: 0x26, 0x27: 0x220B, 0x28: 0x28, 0x29: 0x29,
    0x2A: 0x2217, 0x2B: 0x2B, 0x2C: 0x2C, 0x2D: 0x2212, 0x2E: 0x2E,
    0x2F: 0x2F, 0x30: 0x30, 0x31: 0x31, 0x32: 0x32, 0x33: 0x33,
    0x34: 0x34, 0x35: 0x35, 0x36: 0x36, 0x37: 0x37, 0x38: 0x38,
    0x39: 0x39, 0x3A: 0x3A, 0x3B: 0x3B, 0x3C: 0x3C, 0x3D: 0x3D,
    0x3E: 0x3E, 0x3F: 0x3F, 0x40: 0x2245, 0x41: 0x391, 0x42: 0x392,
    0x43: 0x3A7, 0x44: 0x394, 0x45: 0x395, 0x46: 0x3A6, 0x47: 0x393,
    0x48: 0x397, 0x49: 0x399, 0x4A: 0x3D1, 0x4B: 0x39A, 0x4C: 0x39B,
    0x4D: 0x39C, 0x4E: 0x39D, 0x4F: 0x39F, 0x50: 0x3A0, 0x51: 0x398,
    0x52: 0x3A1, 0x53: 0x3A3, 0x54: 0x3A4, 0x55: 0x3A5, 0x56: 0x3C2,
    0x57: 0x3A9, 0x58: 0x39E, 0x59: 0x3A8, 0x5A: 0x396, 0x5B: 0x5B,
    0x5C: 0x2234, 0x5D: 0x5D, 0x5E: 0x22A5, 0x5F: 0x5F, 0x60: 0xF8E5,
    0x61: 0x3B1, 0x62: 0x3B2, 0x63: 0x3C7, 0x64: 0x3B4, 0x65: 0x3B5,
    0x66: 0x3C6, 0x67: 0x3B3, 0x68: 0x3B7, 0x69: 0x3B9, 0x6A: 0x3D5,
    0x6B: 0x3BA, 0x6C: 0x3BB, 0x6D: 0x3BC, 0x6E: 0x3BD, 0x6F: 0x3BF,
    0x70: 0x3C0, 0x71: 0x3B8, 0x72: 0x3C1, 0x73: 0x3C3, 0x74: 0x3C4,
    0x75: 0x3C5, 0x76: 0x3D6, 0x77: 0x3C9, 0x78: 0x3BE, 0x79: 0x3C8,
    0x7A: 0x3B6, 0x7B: 0x7B, 0x7C: 0x7C, 0x7D: 0x7D, 0x7E: 0x223C,
    0xA0: 0x20AC, 0xA1: 0x3D2, 0xA2: 0x2032, 0xA3: 0x2264, 0xA4: 0x2044,
    0xA5: 0x221E, 0xA6: 0x192, 0xA7: 0x2663, 0xA8: 0x2666, 0xA9: 0x2665,
    0xAA: 0x2660, 0xAB: 0x2194, 0xAC: 0x2190, 0xAD: 0x2191, 0xAE: 0x2192,
    0xAF: 0x2193, 0xB0: 0xB0, 0xB1: 0xB1, 0xB2: 0x2033, 0xB3: 0x2265,
    0xB4: 0xD7, 0xB5: 0x221D, 0xB6: 0x2202, 0xB7: 0x2022, 0xB8: 0xF7,
    0xB9: 0x2260, 0xBA: 0x2261, 0xBB: 0x2248, 0xBC: 0x2026, 0xBD: 0xF8E6,
    0xBE: 0xF8E7, 0xBF: 0x21B5, 0xC0: 0x2135, 0xC1: 0x2111, 0xC2: 0x211C,
    0xC3: 0x2118, 0xC4: 0x2297, 0xC5: 0x2295, 0xC6: 0x2205, 0xC7: 0x2229,
    0xC8: 0x222A, 0xC9: 0x2283, 0xCA: 0x2287, 0xCB: 0x2284, 0xCC: 0x2282,
    0xCD: 0x2286, 0xCE: 0x2208, 0xCF: 0x2209, 0xD0: 0x2220, 0xD1: 0x2207,
    0xD2: 0xAE, 0xD3: 0xA9, 0xD4: 0x2122, 0xD5: 0x220F, 0xD6: 0x221A,
    0xD7: 0x22C5, 0xD8: 0xAC, 0xD9: 0x2227, 0xDA: 0x2228, 0xDB: 0x21D4,
    0xDC: 0x21D0, 0xDD: 0x21D1, 0xDE: 0x21D2, 0xDF: 0x21D3, 0xE0: 0x25CA,
    0xE1: 0x2329, 0xE2: 0xAE, 0xE3: 0xA9, 0xE4: 0x2122, 0xE5: 0x2211,
    0xE6: 0xF8E8, 0xE7: 0xF8E9, 0xE8: 0xF8EA, 0xE9: 0x222B, 0xEA: 0x232A,
    0xEB: 0x222B, 0xEC: 0x222B, 0xED: 0x222B, 0xEE: 0x222B, 0xEF: 0x222B,
    0xF1: 0x2320, 0xF2: 0xF8EB, 0xF3: 0xF8EC, 0xF4: 0xF8ED, 0xF5: 0xF8EE,
    0xF6: 0xF8EF, 0xF7: 0xF8F0, 0xF8: 0xF8F1, 0xF9: 0xF8F2, 0xFA: 0xF8F3,
    0xFB: 0xF8F4, 0xFC: 0x2321, 0xFD: 0xF8F5, 0xFE: 0xF8F6, 0xFF: 0xF8F7,
}
# ZapfDingbats: espacio y algunos dingbats frecuentes; el resto cae a 0.
_TABLA_ZAPF = {0x20: 0x20, 0x21: 0x2701, 0x22: 0x2702, 0x23: 0x2703,
               0x24: 0x2704, 0x25: 0x260E, 0x26: 0x2706, 0x27: 0x2707,
               0x28: 0x2708, 0x29: 0x2709, 0x2A: 0x261B, 0x2B: 0x261E,
               0x2C: 0x270C, 0x2D: 0x270D, 0x2E: 0x270E, 0x2F: 0x270F,
               0x30: 0x2710, 0x31: 0x2711, 0x32: 0x2712, 0x33: 0x2713,
               0x34: 0x2714, 0x35: 0x2715, 0x36: 0x2716, 0x37: 0x2717,
               0x38: 0x2718, 0x39: 0x2719, 0x3A: 0x271A, 0x3B: 0x271B,
               0x3C: 0x271C, 0x3D: 0x271D, 0x3E: 0x271E, 0x3F: 0x271F,
               0x40: 0x2720, 0x41: 0x2721, 0x42: 0x2722, 0x43: 0x2723,
               0x44: 0x2724, 0x45: 0x2725, 0x46: 0x2726, 0x47: 0x2727,
               0x48: 0x2605, 0x49: 0x2729, 0x4A: 0x272A, 0x4B: 0x272B,
               0x4C: 0x272C, 0x4D: 0x272D, 0x4E: 0x272E, 0x4F: 0x272F,
               0x50: 0x2730, 0x51: 0x2731, 0x52: 0x2732, 0x53: 0x2733,
               0x54: 0x2734, 0x55: 0x2735, 0x56: 0x2736, 0x57: 0x2737,
               0x58: 0x2738, 0x59: 0x2739, 0x5A: 0x273A, 0x5B: 0x273B,
               0x5C: 0x273C, 0x5D: 0x273D, 0x5E: 0x273E, 0x5F: 0x273F,
               0x60: 0x2740, 0x61: 0x2741, 0x62: 0x2742, 0x63: 0x2743,
               0x64: 0x2744, 0x65: 0x2745, 0x66: 0x2746, 0x67: 0x2747,
               0x68: 0x2748, 0x69: 0x2749, 0x6A: 0x274A, 0x6B: 0x274B,
               0x6C: 0x25CF, 0x6D: 0x274D, 0x6E: 0x25A0, 0x6F: 0x274F,
               0x70: 0x2750, 0x71: 0x2751, 0x72: 0x2752, 0x73: 0x25B2,
               0x74: 0x25BC, 0x75: 0x25C6, 0x76: 0x2756, 0x77: 0x25D7,
               0x78: 0x2758, 0x79: 0x2759, 0x7A: 0x275A, 0x7B: 0x275B,
               0x7C: 0x275C, 0x7D: 0x275D, 0x7E: 0x275E}

# MacExpertEncoding: tabla básica (nombres expertos -> Unicode aproximado).
# Se cubren los códigos con equivalente Unicode habitual; el resto, 0.
_TABLA_MACEXPERT = {
    0x20: 0x20, 0x21: 0x21, 0x22: 0x201C, 0x23: 0x23, 0x24: 0x24,
    0x25: 0x25, 0x26: 0x26, 0x27: 0x2018, 0x28: 0x28, 0x29: 0x29,
    0x2A: 0x2A, 0x2B: 0x2B, 0x2C: 0x2C, 0x2D: 0x2D, 0x2E: 0x2E,
    0x2F: 0x2F, 0x30: 0x30, 0x31: 0x31, 0x32: 0x32, 0x33: 0x33,
    0x34: 0x34, 0x35: 0x35, 0x36: 0x36, 0x37: 0x37, 0x38: 0x38,
    0x39: 0x39, 0x3A: 0x3A, 0x3B: 0x3B, 0x3C: 0x3C, 0x3D: 0x3D,
    0x3E: 0x3E, 0x3F: 0x3F, 0x40: 0x40, 0x41: 0x41, 0x42: 0x42,
    0x43: 0x43, 0x44: 0x44, 0x45: 0x45, 0x46: 0x46, 0x47: 0x47,
    0x48: 0x48, 0x49: 0x49, 0x4A: 0x4A, 0x4B: 0x4B, 0x4C: 0x4C,
    0x4D: 0x4D, 0x4E: 0x4E, 0x4F: 0x4F, 0x50: 0x50, 0x51: 0x51,
    0x52: 0x52, 0x53: 0x53, 0x54: 0x54, 0x55: 0x55, 0x56: 0x56,
    0x57: 0x57, 0x58: 0x58, 0x59: 0x59, 0x5A: 0x5A, 0x5B: 0x5B,
    0x5C: 0x5C, 0x5D: 0x5D, 0x5E: 0x5E, 0x5F: 0x5F, 0x60: 0x2018,
    0x61: 0x61, 0x62: 0x62, 0x63: 0x63, 0x64: 0x64, 0x65: 0x65,
    0x66: 0x66, 0x67: 0x67, 0x68: 0x68, 0x69: 0x69, 0x6A: 0x6A,
    0x6B: 0x6B, 0x6C: 0x6C, 0x6D: 0x6D, 0x6E: 0x6E, 0x6F: 0x6F,
    0x70: 0x70, 0x71: 0x71, 0x72: 0x72, 0x73: 0x73, 0x74: 0x74,
    0x75: 0x75, 0x76: 0x76, 0x77: 0x77, 0x78: 0x78, 0x79: 0x79,
    0x7A: 0x7A, 0x7B: 0x7B, 0x7C: 0x7C, 0x7D: 0x7D, 0x7E: 0x7E,
}

TABLAS = {
    MODO_STANDARD: _TABLA_STANDARD,
    MODO_WINANSI: _TABLA_WINANSI,
    MODO_MACROMAN: _TABLA_MACROMAN,
    MODO_MACEXPERT: _TABLA_MACEXPERT,
    MODO_PDFDOC: _TABLA_PDFDOC,
    MODO_SYMBOL: _TABLA_SYMBOL,
    MODO_ZAPFDINGBATS: _TABLA_ZAPF,
}

# Los afiiNNNNN de la lista de Adobe, por tramos: (primero, cuántos, Unicode)
AFII = (
    (10017, 6, 0x410), (10023, 1, 0x401), (10024, 26, 0x416),
    (10050, 1, 0x490), (10051, 11, 0x402), (10062, 1, 0x40E),
    (10065, 6, 0x430), (10071, 1, 0x451), (10072, 26, 0x436),
    (10098, 1, 0x491), (10099, 11, 0x452), (10110, 1, 0x45E),
    (10145, 1, 0x40F), (10146, 1, 0x462), (10147, 1, 0x472),
    (10148, 1, 0x474), (10193, 1, 0x45F), (10194, 1, 0x463),
    (10195, 1, 0x473), (10196, 1, 0x475), (57388, 1, 0x60C),
    (57392, 10, 0x660), (57403, 1, 0x61B), (57407, 1, 0x61F),
    (57409, 26, 0x621), (57440, 7, 0x640), (57448, 11, 0x648),
    (57470, 1, 0x647), (57664, 27, 0x5D0), (61352, 1, 0x2116))

# Mapa nombre -> Unicode (construido a partir de AGL y de las tablas).
NOMBRE_A_UNICODE.update(_AGL_BASE)
for _ini, _n, _u in AFII:
    NOMBRE_A_UNICODE.update(('afii%05d' % (_ini + _k), _u + _k)
                            for _k in range(_n))
for _c, _n in _NOMBRES_WIN_EXTRA.items():
    if _n in NOMBRE_A_UNICODE:
        continue
    if _c in _TABLA_WINANSI:
        NOMBRE_A_UNICODE[_n] = _TABLA_WINANSI[_c]
# Asegurar nombres inversos de tablas conocidas
for _c, _n in _NOMBRES_WIN_EXTRA.items():
    if _c in _TABLA_WINANSI and _n not in NOMBRE_A_UNICODE:
        NOMBRE_A_UNICODE[_n] = _TABLA_WINANSI[_c]
# Las letras se llaman como son; las cifras, por su nombre inglés
for _c in (*range(65, 91), *range(97, 123)):
    NOMBRE_A_UNICODE.setdefault(chr(_c), _c)
for _c, _n in enumerate(('zero', 'one', 'two', 'three', 'four', 'five', 'six',
                         'seven', 'eight', 'nine'), 48):
    NOMBRE_A_UNICODE.setdefault(_n, _c)


def unicode_de_nombre(nombre):
    """Nombre de glifo PDF -> punto de código Unicode (0 si se desconoce)."""
    if not nombre:
        return 0
    if isinstance(nombre, bytes):
        nombre = nombre.decode('latin1', 'replace')
    nombre = nombre.lstrip('/')
    if nombre.startswith('uni') and len(nombre) >= 7:
        try:
            return int(nombre[3:7], 16)
        except ValueError:
            pass
    if nombre.startswith('u') and 5 <= len(nombre) <= 7:
        try:
            return int(nombre[1:], 16)
        except ValueError:
            pass
    if nombre in NOMBRE_A_UNICODE:
        return NOMBRE_A_UNICODE[nombre]
    base = nombre.split('.', 1)[0]
    if base in NOMBRE_A_UNICODE:
        return NOMBRE_A_UNICODE[base]
    # Nombres compuestos con guion bajo (A_B) -> concatenación del primero
    if '_' in base:
        return unicode_de_nombre(base.split('_', 1)[0])
    try:
        u = unicodedata.lookup(base)
        if u:
            return ord(u)
    except Exception:
        pass
    return 0


def default_unicode(modo, codigo):
    if 32 <= codigo <= 126:
        return codigo
    if modo in (MODO_WINANSI, MODO_PDFDOC) and 160 <= codigo <= 255:
        return codigo
    return 0


def tabla_efectiva(modo):
    """Devuelve lista de 256 enteros (código -> Unicode) de un modo base."""
    t = TABLAS.get(modo, {})
    return [int(t.get(c, default_unicode(modo, c))) for c in range(256)]


def overrides_encoding(modo):
    """Entradas (código, unicode) que difieren de la regla por defecto."""
    tabla = tabla_efectiva(modo)
    out = []
    for c in range(256):
        u = tabla[c]
        if u != default_unicode(modo, c):
            out.append((c, u))
    return out


def unicode_a_ascii(u):
    """Aproximación al glifo 8x8 de ``fuentes.py`` para dibujar texto."""
    if 32 <= u <= 126:
        return u
    if u <= 0:
        return 0
    try:
        ch = chr(u)
        norm = unicodedata.normalize('NFD', ch)
        base = norm[0] if norm else ''
        if base and 32 <= ord(base) <= 126:
            return ord(base)
    except Exception:
        pass
    mapa = {
        0x20AC: 0x45, 0x2022: 0x6F, 0x2013: 0x2D, 0x2014: 0x2D,
        0x2018: 0x27, 0x2019: 0x27, 0x201C: 0x22, 0x201D: 0x22,
        0x2026: 0x2E, 0xFB01: 0x66, 0xFB02: 0x66, 0x2212: 0x2D,
        0x00A0: 0x20, 0x00AD: 0x2D, 0x03A9: 0x57, 0x03C0: 0x70,
    }
    return mapa.get(u, 0)


def hash_nombre(nombre):
    """Checksum (longitud, h1, h2) usado por el runtime para nombres de
    glifo; h1 = suma de bytes, h2 = 9·h2 + h1 a cada byte."""
    if isinstance(nombre, str):
        nombre = nombre.encode('latin1')
    h1 = 0
    h2 = 0
    for c in nombre:
        h1 += c
        h2 = (9 * h2 + h1) % 2 ** 64
    return len(nombre), h1, h2


# Tabla de nombres de glifo (subconjunto AGL) que el runtime reconoce por
# checksum.  Incluye los nombres de las tablas simples y alias frecuentes.
_NOMBRES_GLIFO = sorted(set(
    list(NOMBRE_A_UNICODE.keys()) +
    list(_NOMBRES_WIN_EXTRA.values()) +
    ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M',
     'N', 'O', 'P', 'Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z',
     'a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j', 'k', 'l', 'm',
     'n', 'o', 'p', 'q', 'r', 's', 't', 'u', 'v', 'w', 'x', 'y', 'z',
     'zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven',
     'eight', 'nine', 'f_i', 'f_l', 'f_f', 'f_f_i', 'f_f_l']
))
ENTRADAS_NOMBRE_GLIFO = []
_HASHES_VISTOS = {}
for _n in _NOMBRES_GLIFO:
    _u = unicode_de_nombre(_n)
    if not _u:
        continue
    _h = hash_nombre(_n)
    if _h in _HASHES_VISTOS:
        continue
    _HASHES_VISTOS[_h] = _n
    ENTRADAS_NOMBRE_GLIFO.append((_h[0], _h[1], _h[2], _u))
ENTRADAS_NOMBRE_GLIFO.sort()

# ---------------------------------------------------------------------------
# 2. CMaps predefinidos básicos
# ---------------------------------------------------------------------------

# Modos internos del decodificador predefinido.
CM_IDENTIDAD = 1     # Identity-H / Identity-V: 2 bytes -> CID = código
CM_UTF16 = 2         # UTF-16BE (incluye pares suplentes de 4 bytes)
CM_UCS2 = 3          # UCS-2 (2 bytes -> CID = código Unicode)
CM_GBK = 4           # GBK / GBpc / GB-EUC / GBK2K (1 y 2 bytes)
CM_BIG5 = 5          # Big5 / ETen / CNS-EUC (1 y 2 bytes)
CM_SJIS = 6          # Shift-JIS/RKSJ (1 y 2 bytes)
CM_EUC = 7           # EUC japonés (1, 2 y 3 bytes)
CM_KSC = 8           # KSC/UHC coreano (1 y 2 bytes)
CM_ROMAN = 9         # Roman (1 byte)
CM_UTF32 = 10        # UTF-32BE (4 bytes)
CM_GB18030 = 11      # GBK2K (1, 2 y 4 bytes)
CM_CNS = 12          # EUC de Taiwán (1, 2 y 4 bytes)
CM_JIS = 13          # H y V (2 bytes)

# Rangos de codespace por defecto de cada modo predefinido:
# (nbytes, lo, hi).  Se usan en BF cuando el CMap no trae codespacerange
# propio (CMap predefinido por nombre) y como respaldo tras usecmap.
RANGOS_PREDEFINIDOS = {
    CM_IDENTIDAD: [(2, 0x0000, 0xFFFF)],
    CM_UTF16: [(2, 0x0000, 0xFFFF)],      # los suplentes se alargan a 4
    CM_UCS2: [(2, 0x0000, 0xFFFF)],
    CM_GBK: [(1, 0x00, 0x7F), (2, 0x8100, 0xFEFE)],
    CM_BIG5: [(1, 0x00, 0x7F), (2, 0x8100, 0xFEFE)],
    CM_SJIS: [(1, 0x00, 0x80), (1, 0xA0, 0xDF), (1, 0xFD, 0xFF),
              (2, 0x8100, 0x9FFC), (2, 0xE040, 0xFCFC)],
    CM_EUC: [(1, 0x00, 0x7F), (2, 0x8EA1, 0x8EDF),
             (2, 0xA1A1, 0xFEFE), (3, 0x8FA1A1, 0x8FFEFE)],
    CM_KSC: [(1, 0x00, 0x7F), (2, 0x8100, 0xFEFE)],
    CM_ROMAN: [(1, 0x00, 0xFF)],
    CM_UTF32: [(4, 0x00000000, 0x7FFFFFFF)],
    CM_GB18030: [(1, 0x00, 0x7F), (2, 0x8140, 0xFEFE),
                 (4, 0x81308130, 0xFE39FE39)],
    CM_CNS: [(1, 0x00, 0x7F), (2, 0xA1A1, 0xFEFE),
             (4, 0x8EA1A1A1, 0x8EA7FEFE)],
    CM_JIS: [(2, 0x2121, 0x7E7E)],
}


def clasificar_cmap_predefinido(nombre):
    """Nombre de CMap predefinido -> (modo_base, vertical, wmode).

    Se reconocen Identity-H/V, UTF-16/UCS2/UTF-32, GBK/GB-EUC/GBpc,
    Big5/ETen/CNS/HKscs, Shift-JIS/RKSJ, EUC, KSC/UHC y Roman.  Un nombre
    desconocido degrada a Identity-H/V según el sufijo.
    """
    nom = (nombre or '').lstrip('/').strip()
    sup = nom.upper()
    vertical = sup.endswith('-V') or sup.endswith('-VW') or sup.endswith('V') and sup.startswith('IDENTITY')
    # Heurística de sufijo: los CMap de escritura vertical terminan en -V.
    vertical = sup.endswith('-V')
    if sup in ('IDENTITY-H', 'IDENTITY-V'):
        return CM_IDENTIDAD, vertical, 1 if vertical else 0
    if sup in ('H', 'V'):
        return CM_JIS, sup == 'V', 1 if sup == 'V' else 0
    if 'GBK2K' in sup:
        return CM_GB18030, vertical, 1 if vertical else 0
    if 'CNS-EUC' in sup:
        return CM_CNS, vertical, 1 if vertical else 0
    if 'UTF32' in sup or 'UTF-32' in sup:
        return CM_UTF32, vertical, 1 if vertical else 0
    if 'UTF16' in sup or 'UTF-16' in sup:
        return CM_UTF16, vertical, 1 if vertical else 0
    if 'UCS2' in sup or 'UCS-2' in sup:
        return CM_UCS2, vertical, 1 if vertical else 0
    if 'RKSJ' in sup:
        return CM_SJIS, vertical, 1 if vertical else 0
    if sup in ('EUC-H', 'EUC-V'):
        return CM_EUC, vertical, 1 if vertical else 0
    if 'GBK' in sup or 'GB-EUC' in sup or 'GBPC' in sup or 'GB2K' in sup:
        return CM_GBK, vertical, 1 if vertical else 0
    if 'B5' in sup or 'CNS' in sup or 'ETEN' in sup or 'HKSCS' in sup:
        return CM_BIG5, vertical, 1 if vertical else 0
    if 'KSC' in sup or 'UHC' in sup or 'KOREAN' in sup:
        return CM_KSC, vertical, 1 if vertical else 0
    if 'ROMAN' in sup:
        return CM_ROMAN, vertical, 1 if vertical else 0
    # Desconocido: Identity-H/V según el sufijo.
    return CM_IDENTIDAD, vertical, 1 if vertical else 0


# Nombres predefinidos conocidos (para comparar en runtime con (len,h1,h2)).
NOMBRES_CMAP_PREDEFINIDOS = ['Identity-H', 'Identity-V'] + cmaps.NOMBRES + [
    'UniKR-UTF16-H', 'UniKR-UTF16-V', 'Roman', 'Roman-H', 'Roman-V',
]
# Tabla de codificación: (len, h1, h2) -> (modo, vertical).
HASH_A_MODO_CMAP = {}
for _n in NOMBRES_CMAP_PREDEFINIDOS:
    _m, _v, _w = clasificar_cmap_predefinido(_n)
    HASH_A_MODO_CMAP[hash_nombre(_n)] = (_m, 1 if _v else 0)

# ---------------------------------------------------------------------------
# 3. Interfaz Python de alto nivel (oráculo)
# ---------------------------------------------------------------------------

class CodificacionRuntime:
    """Modelo Python de la codificación/métricas que emite el runtime BF."""

    def __init__(self, modo=MODO_STANDARD, diferencias=None):
        self.modo = modo
        self.diferencias = dict(diferencias or {})
        self.base = tabla_efectiva(modo)

    @classmethod
    def desde_pdf(cls, encoding, basefont=''):
        if encoding is None:
            bf = (basefont or '').lstrip('/')
            if 'ZapfDingbats' in bf:
                return cls(MODO_ZAPFDINGBATS)
            if 'Symbol' in bf:
                return cls(MODO_SYMBOL)
            return cls(MODO_STANDARD)
        if isinstance(encoding, str):
            return cls(NOMBRES_BASE.get(encoding.lstrip('/'), MODO_STANDARD))
        if isinstance(encoding, dict):
            base = encoding.get('/BaseEncoding') or encoding.get('BaseEncoding')
            res = cls(NOMBRES_BASE.get(str(base).lstrip('/'), MODO_STANDARD)
                      if base else MODO_STANDARD)
            difs = encoding.get('/Differences', encoding.get('Differences', []))
            codigo = 0
            for item in difs or []:
                if isinstance(item, (int, float)):
                    codigo = int(item)
                else:
                    res.diferencias[codigo & 0xFF] = unicode_de_nombre(item)
                    codigo += 1
            return res
        return cls(MODO_STANDARD)

    def unicode(self, codigo):
        codigo &= 0xFF
        if codigo in self.diferencias:
            return self.diferencias[codigo]
        return self.base[codigo]

    def ascii(self, codigo):
        return unicode_a_ascii(self.unicode(codigo))


class MetricasCID:
    """Modelo Python de /W, /DW, /W2, /DW2 para las pruebas."""

    def __init__(self, W=None, DW=1000, W2=None, DW2=None):
        self.DW = float(DW)
        self.w = []
        i = 0
        W = W or []
        while i < len(W):
            c = int(W[i])
            i += 1
            if i < len(W) and isinstance(W[i], (list, tuple)):
                for k, v in enumerate(W[i]):
                    self.w.append((c + k, c + k, float(v)))
                i += 1
            elif i + 1 < len(W):
                c2 = int(W[i]); w = float(W[i + 1]); i += 2
                self.w.append((c, c2, w))
        self.DW2 = (880.0, 0.0, -1000.0)
        if DW2:
            self.DW2 = (float(DW2[0]), 0.0,
                        float(DW2[1]) if len(DW2) > 1 else -1000.0)
        self.w2 = []
        i = 0
        W2 = W2 or []
        while i < len(W2):
            c = int(W2[i]); i += 1
            if i < len(W2) and isinstance(W2[i], (list, tuple)):
                arr = W2[i]; i += 1
                k = 0
                while k + 2 < len(arr):
                    cid = c + (k // 3)
                    self.w2.append((cid, cid, float(arr[k]),
                                    float(arr[k + 1]), float(arr[k + 2])))
                    k += 3
            elif i + 4 < len(W2):
                c2 = int(W2[i]); w1y = float(W2[i + 1]); vx = float(W2[i + 2])
                vy = float(W2[i + 3]); i += 4
                self.w2.append((c, c2, w1y, vx, vy))

    def ancho(self, cid):
        for lo, hi, w in self.w:
            if lo <= cid <= hi:
                return w
        return self.DW

    def vertical(self, cid):
        for lo, hi, w1y, vx, vy in self.w2:
            if lo <= cid <= hi:
                return (w1y, vx, vy)
        return self.DW2

# ---------------------------------------------------------------------------
# 4. Emisor BF en runtime (TextureRuntime)
# ---------------------------------------------------------------------------

# Zona de arena propia, con las demás tablas de la fuente en uso.
TABLAS_LOG = 100_000_000        # antes van las de fuentes_runtime
ARENA_TXTC = TABLAS_LOG + 1536
MAX_RANGOS = 64
MAX_CIDR = 16_384
MAX_CIDC = 32_768
UC_MAX = 64                     # CMap que se siguen por /UseCMap
MAX_NOTDEF = 64
MAX_W2 = 1024
MAX_ENC_OV = 256
MAX_DIF = 256
MAX_UNI = 1024
MAX_NOMBRES = 512

CS_RANGOS = ARENA_TXTC
CS_CIDR = CS_RANGOS + MAX_RANGOS * 10
CS_CIDC = CS_CIDR + MAX_CIDR * 5
CS_NOTDEF = CS_CIDC + MAX_CIDC * 4
CS_W2 = CS_NOTDEF + MAX_NOTDEF * 5
CS_NOMBRES = CS_W2 + MAX_W2 * 8
ENC_COUNTS = CS_NOMBRES + MAX_NOMBRES * 4
CS_ENC = ENC_COUNTS + 16
CS_UNI = CS_ENC + 7 * 512
CS_NAMEBUF = CS_UNI + MAX_UNI * 4
CS_DIF = CS_NAMEBUF + 32
ARENA_TXTC_FIN = CS_DIF + MAX_DIF * 2

# Modos de CMap predefinido se importan de las constantes CM_*.
BASE_BIAS = 32768
C_CHARS = 'TXTC_'

# Lista de todos los nombres de celdas persistentes/temporales que usa el
# emisor.  Se registran en pars.c (el diccionario de celdas del lector) y
# ocupan direcciones fijas del hueco estático libre 10500..10999; el lector
# las pone a cero en ``inicializar`` y cada ``Tf`` reinicia las de estado.
_CELDAS = [
    # estado persistente de la fuente seleccionada
    'CMAP_ACTIVA', 'VERTICAL', 'BASE_MODE', 'CMAP_IDENT', 'WMODE_SET',
    'ES_TYPE0', 'NRANGOS', 'NCIDR', 'NCIDC', 'NND',
    'CN', 'CODE', 'CODE_LEN', 'IS_SPACE', 'CID', 'GLYPH', 'BMP',
    'MAPEO_OK', 'GID', 'VERTICAL_OK',
    'DW', 'DW2_W', 'DW2_VX', 'DW2_VY', 'W_N', 'W2_N',
    'SIMPLE', 'METRICA', 'ENC_MODE', 'DIF_N', 'FIRST', 'LAST', 'MISSING',
    'W1Y_S', 'W1Y_M', 'VX_S', 'VX_M', 'VY_S', 'VY_M',
    'UNI_N', 'USE_BASE_MODE', 'USE_IDENT', 'DESC_OBJ',
    # estado del parser de CMap
    'TOK_KIND', 'TV', 'TN', 'TNEG', 'TNIB', 'SEC',
    'ST1_V', 'ST1_N', 'ST2_V', 'ST2_N', 'SECV', 'SECN',
    'WMODE_PEND', 'ULT_NOMBRE', 'OFF', 'LIM', 'ANY_HEX',
    # cadena de /UseCMap
    'UC_HIJO', 'UC_OBJ', 'UC_N', 'UC_K', 'UC_HAY', 'UC_SIGUE', 'UC_LEIDO',
    # estado de ToUnicode
    'TU_SEC', 'TU_CODE', 'TU_N', 'TU_V', 'TU_CNT',
    # temporales / trabajo
    'T0', 'T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'T8', 'T9',
    'A0', 'A1', 'A2', 'A3', 'A4', 'A5', 'A6', 'A7', 'A8', 'A9',
    'I', 'J', 'K', 'FLAG', 'FLAG2', 'FLAG3', 'FLAG4', 'ACC', 'ACC2',
    'IDX', 'VAL', 'OUT', 'POS', 'POS2', 'OK', 'OK2', 'FOUND',
    'SI', 'SJ', 'SK', 'NTOT', 'AUX', 'AUX2', 'CNT', 'REM', 'LIN',
    'BIAS', 'K1000', 'K256', 'K32768', 'K32', 'K127', 'K255',
    'K46', 'K45', 'K91', 'K93', 'K47', 'K60', 'K62', 'K37', 'K39',
    'K34', 'K48', 'K57', 'K65', 'K70', 'K97', 'K102', 'K3', 'K4',
    'K8', 'K16', 'K24', 'K0', 'K1', 'K2',
    'NB0', 'NB1', 'NB2', 'NB3', 'NB4', 'NB5', 'NB6', 'NB7',
    'NB8', 'NB9', 'NB10', 'NB11', 'NB12', 'NB13', 'NB14', 'NB15',
    'TMPX', 'KC1', 'KC2',
    'S_ANC', 'S_Q', 'S_REM', 'S_KC', 'S_FL', 'S_L', 'S_GE',
    'S_1', 'S_2', 'S_3', 'S_4',
    'NMODO', 'NVERT', 'NIDENT', 'NCMID', 'CM_ID', 'WMODE_VAL', 'TSTAGE',
    'WCID', 'WMAG', 'WSGN', 'W1Y_WS', 'VX_WS', 'VY_WS',
    'DW2_WS', 'DW2_VXS', 'DW2_VYS', 'K125', 'K159', 'K160', 'K33', 'K58',
    'K48', 'K57', 'K95', 'K9', 'K10', 'K13', 'K40', 'K41', 'K44',
    'W1Y_TM', 'W1Y_TS', 'VX_TM', 'VX_TS', 'VY_TM', 'VY_TS',
    'W_LO', 'W_HI', 'W_I', 'W_FOUND',
    'HEX_T', 'HEX_T2', 'HEX_A', 'HEX_B', 'HEX_C',
    'SAVE0', 'SAVE1', 'SAVE2', 'SAVE3', 'SAVE4', 'SAVE5', 'SAVE6', 'SAVE7',
    'SAVE8', 'SAVE9', 'SAVE10', 'SAVE11', 'SAVE12', 'SAVE13', 'SAVE14',
    'SAVE15', 'HOOK_T', 'CMPA', 'CMPB', 'EST_C', 'EST_P', 'TU_MODE', 'UNI',
]

import re as _re
for _m in _re.finditer(r"'([A-Z][A-Z0-9_]*)'", ""):
    pass


TEXTO_BASE = 30_400_000
TEXTO_END = TEXTO_BASE + 512


class TextoRuntime:
    """Emite en BF el soporte runtime de codificación, CMaps y métricas."""

    def __init__(self, fr):
        self.fr = fr
        self.cm = None          # los CMap predefinidos (cmaps.py)
        self.pars = fr.pars
        self.b = fr.b
        self.c = fr.c
        self.st = fr.st
        self._ext = {}
        if 'TX_STR_BYTE' in self.st:
            self._ext['TX_STR_BYTE'] = int(self.st['TX_STR_BYTE'])
        self._sig = TEXTO_BASE
        self._nombres = {}
        self._depth = 0
        self._ult = None
        for n in _CELDAS:
            self._a(n)

    # ------------------------------------------------------------------
    # celdas y utilidades BF
    # ------------------------------------------------------------------
    def _a(self, nombre):
        if isinstance(nombre, int):
            return nombre
        if isinstance(nombre, str) and nombre == 'TX_STR_BYTE':
            return self._ext['TX_STR_BYTE']
        if isinstance(nombre, str) and nombre == 'LEN':
            return self.c['LEN']
        if isinstance(nombre, str) and nombre.startswith('FR_'):
            if nombre in self.c:
                return self.c[nombre]
            if nombre in self.st:
                return int(self.st[nombre])
            raise KeyError(nombre)
        clave = nombre
        if clave in self._nombres:
            return self._nombres[clave]
        pn = 'TXTC_' + nombre
        a = self._sig
        self._sig += 1
        assert a < TEXTO_END, ('demasiadas celdas TXTC', nombre, a)
        self.c[pn] = a
        self._nombres[clave] = a
        return a

    def _n(self, nombre):
        if isinstance(nombre, str) and (
                nombre == 'LEN' or nombre.startswith('FR_')):
            return nombre
        if nombre == 'TX_STR_BYTE':
            raise KeyError('TX_STR_BYTE es celda externa; copiala antes')
        self._a(nombre)
        return 'TXTC_' + nombre

    def _set(self, nombre, val):
        self._ult = None
        a = self._a(nombre)
        self.b.clear(a)
        if val:
            self.b.set(a, int(val))

    def _clear(self, *nombres):
        self._ult = None
        b = self.b
        for n in nombres:
            b.clear(self._a(n))

    def _cp(self, dst, src):
        self._ult = None
        if dst == src:
            return
        b = self.b
        d, s, t = self._a(dst), self._a(src), self._a('T0')
        b.clear(d); b.clear(t)
        b.copy(s, d, t)
        b.clear(t)

    def _add(self, nombre, n):
        self._ult = None
        a = self._a(nombre)
        if n > 0:
            while n > 2000:
                self.b.add(a, 2000); n -= 2000
            if n:
                self.b.add(a, int(n))
        elif n < 0:
            n = -n
            while n > 2000:
                self.b.sub(a, 2000); n -= 2000
            if n:
                self.b.sub(a, int(n))

    def _mul_const(self, nombre, k):
        """nombre *= k (k entero pequeno/medio); conserva si k==1."""
        if k == 1:
            return
        a = self._a(nombre)
        t = self._a('T1')
        b = self.b
        b.clear(t)
        self._cp('T1', nombre)
        b.clear(a)
        for _ in range(int(k)):
            b.copy(self._a('T1'), a, self._a('T0'))
        b.clear(t)

    def _igual_val(self, a, val, out):
        self._ult = None
        val = int(val)
        if val <= 2000:
            self.pars.igual(self._n(a), val, self._n(out))
        else:
            self._set('KC1', val)
            self.pars.celdas_iguales(self._n(a), self._n('KC1'),
                                     self._n(out))

    def _igual(self, a, bb, out):
        self._ult = None
        self.pars.celdas_iguales(self._n(a), self._n(bb), self._n(out))

    def _menor(self, a, bb, out):
        self._ult = None
        if isinstance(a, int):
            self._set('KC1', a); a = 'KC1'
        if isinstance(bb, int):
            self._set('KC2', bb); bb = 'KC2'
        self.pars.menor(self._n(a), self._n(bb), self._n(out))

    def _ge(self, a, lo, out):
        self._ult = None
        """out = (a >= lo), sin bajo 0 en lo-1."""
        if isinstance(lo, int):
            self._set('KC2', lo); lo = 'KC2'
        self._menor(a, lo, 'CMPA')
        self._no('CMPA', out)

    def _si(self, cond, fn):
        d = self._depth
        save = 'SAVE%d' % d
        self._cp(save, cond)
        self._depth = d + 1
        self.pars.si(self._n(cond), fn)
        self._depth = d
        self._ult = (d, cond, save)

    def _si_no(self, cond, fn):
        u = self._ult
        self._ult = None
        if u is not None and u[0] == self._depth and u[1] == cond:
            self.pars.si_cero(self._n(u[2]), fn)
        else:
            self.pars.si_cero(self._n(cond), fn)

    def _and(self, a, bb, out):
        self._ult = None
        self.pars.y(self._n(a), self._n(bb), self._n(out))

    def _or(self, a, bb, out):
        self._ult = None
        self.pars.o(self._n(a), self._n(bb), self._n(out))

    def _no(self, a, out):
        self._ult = None
        self.pars.no(self._n(a), self._n(out))

    def _leer_arena(self, base, idx_name, out_name):
        t = self._a('T5')
        self.b.clear(t)
        inflate.leer_dinamico(self.b, int(base), self._a(idx_name),
                              self._a(out_name), t)

    def _escribir_arena(self, base, idx_name, val_name):
        wi = self._a('A0'); wv = self._a('A1'); t = self._a('T5')
        self._cp('A0', idx_name)
        self._cp('A1', val_name)
        self.b.clear(t)
        inflate.escribir_dinamico(self.b, int(base), wi, wv, t)

    def _leer_pdf(self, pos, out):
        self._ult = None
        self.pars.leer_pdf(self._n(pos), self._n(out))

    def _saltar_ws(self, pos):
        self._ult = None
        self.pars.saltar_ws(self._n(pos))

    def _leer_entero(self, pos, out, ok):
        self._ult = None
        self.pars.leer_entero(self._n(pos), self._n(out), self._n(ok))

    def _es_delim(self, byte_name, out):
        self.pars._es_delim(self._n(byte_name), self._n(out))

    def _scan_key(self, start, clave, parada, out, found):
        self._ult = None
        st = start if start.startswith('FR_') else self._n(start)
        if parada is None:
            self.pars.scan_key_dict(st, clave, self._n(out), self._n(found))
            return
        self.pars.scan_key(st, clave, parada, self._n(out), self._n(found))

    def _valor_clave(self, start, clave, out, found):
        """Como `_scan_key`, pero el valor puede ser una referencia."""
        self._ult = None
        self.pars.resolver_valor_clave(self._n(start), clave, self._n(out),
                                       self._n(found), None)

    def _milli_en_lista(self):
        """Número de una lista a ACC, ACC2 y SECN; puede ser `N G R`."""
        pars = self.pars
        pos = self._n('POS')
        self._ult = None
        pars._asegurar_celdas('RL_INI', 'RL_SIG')
        pars.copiar(pos, 'RL_INI')
        self._leer_milli_signed('POS', 'ACC', 'SECN', 'OK')
        pars.ref_en_lista('RL_INI', pos, 'RL_SIG')

        def otra():
            pars.copiar('RL_INI', pos)
            self._ult = None
            self._leer_milli_signed('POS', 'ACC', 'SECN', 'OK')
            pars.copiar('RL_SIG', pos)
        pars.si('RL_SIG', otra)
        self._ult = None

    def _leer_nombre(self, pos_name, ok_name='OK'):
        """Lee un nombre PDF desde pos (tras '/') a CS_NAMEBUF y calcula
        (len, h1, h2) en CODE_LEN/ACC/ACC2.  Deja ok=1 si hay nombre."""
        b = self.b
        self._set('CODE_LEN', 0)
        self._set('ACC', 0)
        self._set('ACC2', 0)
        self._set(ok_name, 0)
        self._set('FLAG', 1)
        def cuerpo():
            self._clear('FLAG')
            self._menor(pos_name, 'LEN', 'F1')
            def dentro():
                self._leer_pdf(pos_name, 'T2')
                self._es_delim('T2', 'F2')
                def no_delim():
                    self._menor('CODE_LEN', 32, 'F3')
                    def guarda():
                        # buf[len] = byte
                        self._cp('IDX', 'CODE_LEN')
                        self._cp('VAL', 'T2')
                        self._escribir_arena(CS_NAMEBUF, 'IDX', 'VAL')
                        # h1 += byte ; h2 = 9 * h2 + h1 ; len++
                        self._add('ACC', 0)
                        b.clear(self._a('T3'))
                        self._copy_to_t3('T2')
                        b.copy(self._a('T3'), self._a('ACC'), self._a('T0'))
                        b.clear(self._a('T3'))
                        b.clear(self._a('T4'))
                        b.copy(self._a('ACC'), self._a('T4'), self._a('T0'))
                        for _ in range(8):
                            b.copy(self._a('ACC2'), self._a('T4'), self._a('T0'))
                        b.copy(self._a('T4'), self._a('ACC2'), self._a('T0'))
                        b.clear(self._a('T4'))
                        self._add('CODE_LEN', 1)
                        self._add(pos_name, 1)
                        self._set('FLAG', 1)
                    self._si('F3', guarda)
                self._si_no('F2', no_delim)
            self._si('F1', dentro)
        b.while_(self._a('FLAG'), cuerpo)
        # ok = len > 0
        self._menor('K0', 'CODE_LEN', ok_name)

    def _copy_to_t3(self, src_name):
        b = self.b; t = self._a('T0'); s = self._a(src_name); d = self._a('T3')
        b.clear(t); b.clear(d); b.copy(s, d, t); b.clear(t)

    def _leer_nombre_hash(self, pos_name, ok_name='OK'):
        """Como _leer_nombre pero además devuelve h=[CODE_LEN,ACC,ACC2]."""
        self._leer_nombre(pos_name, ok_name)

    # ------------------------------------------------------------------
    # inicializacion de tablas en arena y reinicio de estado
    # ------------------------------------------------------------------
    def inicializar(self, cargar_tablas=True):
        """Emite la inicialización de tablas (una vez al arrancar el lector).

        Las tablas de encoding/nombres se emiten como cadenas de
        comparaciones en mapear_codigo_simple/_buscar_nombre_glifo; aqui solo
        se limpian las celdas y se fijan las constantes.
        """
        b = self.b
        for n in _CELDAS:
            b.clear(self._a(n))
        self._set('BIAS', BASE_BIAS)
        self._set('K0', 0); self._set('K1', 1); self._set('K2', 2)
        self._set('K1000', 1000)
        self._set('K256', 256)
        self._set('K32768', 32768)
        self._set('K32', 32); self._set('K127', 127); self._set('K255', 255)
        self._set('K3', 3); self._set('K4', 4); self._set('K8', 8)
        self._set('K16', 16); self._set('K125', 125)
        self._set('K159', 159); self._set('K160', 160)
        self._set('K33', 33); self._set('K58', 58); self._set('K48', 48)
        self._set('K57', 57); self._set('K95', 95); self._set('K9', 9)
        self._set('K10', 10); self._set('K13', 13); self._set('K40', 40)
        self._set('K41', 41); self._set('K44', 44)
        # Las tablas de encoding y nombres de glifo se emiten como
        # comparaciones en mapear_codigo_simple/_buscar_nombre_glifo.
        # Estado inicial por defecto (sin fuente): 1 byte, sin CMap.
        self._set('CODE_LEN', 1)

    _ESTADO_REINICIO = (
        'CMAP_ACTIVA', 'VERTICAL', 'BASE_MODE', 'CMAP_IDENT', 'WMODE_SET',
        'ES_TYPE0', 'NRANGOS', 'NCIDR', 'NCIDC', 'NND',
        'CN', 'CODE', 'CODE_LEN', 'IS_SPACE', 'CID', 'GLYPH', 'BMP',
        'MAPEO_OK', 'GID', 'VERTICAL_OK', 'DW', 'DW2_W', 'DW2_VX',
        'DW2_VY', 'DW2_WS', 'DW2_VXS', 'DW2_VYS', 'W_N', 'W2_N',
        'SIMPLE', 'METRICA', 'ENC_MODE',
        'DIF_N', 'FIRST', 'LAST', 'MISSING', 'W1Y_S', 'W1Y_M', 'VX_S',
        'VX_M', 'VY_S', 'VY_M', 'UNI_N', 'USE_BASE_MODE', 'USE_IDENT',
        'DESC_OBJ', 'TOK_KIND', 'TV', 'TN', 'TNEG', 'TNIB', 'SEC',
        'ST1_V', 'ST1_N', 'ST2_V', 'ST2_N', 'SECV', 'SECN', 'WMODE_PEND',
        'ULT_NOMBRE', 'OFF', 'LIM', 'ANY_HEX', 'TU_SEC', 'TU_CODE',
        'TU_N', 'TU_V', 'TU_CNT', 'TU_MODE', 'UNI', 'NMODO', 'NVERT', 'NIDENT',
        'NCMID', 'CM_ID', 'WMODE_VAL', 'TSTAGE', 'WCID', 'WMAG', 'WSGN',
        'W1Y_WS', 'VX_WS', 'VY_WS', 'NDEF_TMP',
    )

    def reiniciar_estado(self):
        """Reinicia el estado por fuente y los acumuladores de código."""
        for n in self._ESTADO_REINICIO:
            self.b.clear(self._a(n))
        # constantes que pueden faltar si no se llamo a inicializar
        self._set('BIAS', BASE_BIAS)
        self._set('K0', 0); self._set('K1', 1); self._set('K2', 2)
        self._set('K1000', 1000); self._set('K256', 256)
        self._set('K32768', 32768)
        self._set('K32', 32); self._set('K127', 127); self._set('K255', 255)
        self._set('K3', 3); self._set('K4', 4); self._set('K8', 8)
        self._set('K16', 16); self._set('K125', 125)
        self._set('K159', 159); self._set('K160', 160)
        self._set('K33', 33); self._set('K58', 58); self._set('K48', 48)
        self._set('K57', 57); self._set('K95', 95); self._set('K9', 9)
        self._set('K10', 10); self._set('K13', 13); self._set('K40', 40)
        self._set('K41', 41); self._set('K44', 44)
        # valores por defecto ISO 32000
        self._set('DW', 1000)
        self._set('DW2_W', 1000)
        self._set('DW2_VX', 0)
        self._set('DW2_VY', 880)
        self._set('DW2_WS', 1)
        self._set('DW2_VXS', 0)
        self._set('DW2_VYS', 0)
        self._set('CODE_LEN', 1)

    def reiniciar_codigo(self):
        """Olvida un código multibyte a medias (fin de cadena/array)."""
        self._clear('CN', 'CODE', 'CODE_LEN', 'IS_SPACE', 'MAPEO_OK')
        self._set('CODE_LEN', 1)

    # ------------------------------------------------------------------
    # tabla de nombres de glifo (Differences) en runtime
    # ------------------------------------------------------------------
    def _buscar_nombre_glifo(self):
        """Con (CODE_LEN, ACC, ACC2) de un nombre en CS_NAMEBUF -> GLYPH.

        Si no esta en la tabla intenta uniXXXX / uXXXX; si no, GLYPH=codigo
        original (lo fija el llamador). Devuelve FLAG=1 si encontro Unicode.
        """
        b = self.b
        self._clear('GLYPH', 'FLAG')
        # uniXXXX (len 7, primeros bytes 'u','n','i')
        self._igual_val('CODE_LEN', 7, 'F1')
        def prueba_uni():
            self._leer_buf_a('T2', 0); self._igual_val('T2', ord('u'), 'F2')
            self._and('F1', 'F2', 'F3')
            def pref():
                self._leer_buf_a('T2', 1); self._igual_val('T2', ord('n'), 'F2')
                self._and('F3', 'F2', 'F4')
                def pref2():
                    self._leer_buf_a('T2', 2); self._igual_val('T2', ord('i'), 'F2')
                    self._and('F4', 'F2', 'F3')
                    def hex4():
                        self._set('T4', 0)
                        for k in range(3, 7):
                            self._leer_buf_a('T2', k)
                            self._hex_nibble('T2', 'T3', 'F2')
                            def acc():
                                self._mul_const('T4', 16)
                                self.b.copy(self._a('T3'), self._a('T4'), self._a('T0'))
                            self._si('F2', acc)
                        self._cp('GLYPH', 'T4')
                        self._set('FLAG', 1)
                    self._si('F3', hex4)
                self._si('F4', pref2)
            self._si('F3', pref)
        self._si('F1', prueba_uni)
        # uXXXX..XXXXXX (5..7)
        self._menor('K4', 'CODE_LEN', 'F1')
        self._menor('CODE_LEN', 'K8', 'F2')
        self._and('F1', 'F2', 'F3')
        def prueba_u():
            self._leer_buf_a('T2', 0); self._igual_val('T2', ord('u'), 'F2')
            self._and('F3', 'F2', 'F4')
            def hexu():
                self._set('T4', 0)
                self._set('T5', 1)
                for k in range(1, 7):
                    self._set('T5', k)
                    self._menor('T5', 'CODE_LEN', 'F2')
                    def paso(k=k):
                        self._set('IDX', k)
                        self._leer_arena(CS_NAMEBUF, 'IDX', 'T3')
                        self._hex_nibble('T3', 'T5', 'F4')
                        def acc():
                            self._mul_const('T4', 16)
                            self.b.copy(self._a('T5'), self._a('T4'), self._a('T0'))
                        self._si('F4', acc)
                    self._si('F2', paso)
                self._cp('GLYPH', 'T4')
                self._set('FLAG', 1)
            self._si('F4', hexu)
        self._si('F3', prueba_u)
        # tabla de nombres (checksum length,h1,h2) como cadena de
        # comparaciones BF: sin tablas que inicializar en arena.
        for ln, h1, h2, u in ENTRADAS_NOMBRE_GLIFO:
            def prueba_tabla(ln=ln, h1=h1, h2=h2, u=u):
                self._igual_val('CODE_LEN', ln, 'F1')
                def chk1():
                    self._igual_val('ACC', h1, 'F2')
                    def chk2():
                        self._igual_val('ACC2', h2, 'F3')
                        def hit():
                            self._set('GLYPH', u)
                            self._set('FLAG', 1)
                        self._si('F3', hit)
                    self._si('F2', chk2)
                self._si('F1', chk1)
            self._si_no('FLAG', prueba_tabla)

    def _leer_buf_a(self, out_name, idx):
        if isinstance(idx, int):
            self._set('IDX', idx)
        else:
            self._cp('IDX', idx)
        self._leer_arena(CS_NAMEBUF, 'IDX', out_name)
        # out_name T2 normal: si se paso indice en T2 se pisaria; se evita
        # usando T2 solo con indices constantes (ver llamadas).

    def _hex_nibble(self, byte_name, out_name, ok_name):
        """Nibble hexadecimal del byte; ok=1 si es hex; out=valor."""
        self._clear(ok_name)
        self._set(out_name, 0)
        for lo, hi, base in ((48, 57, 48), (65, 70, 55), (97, 102, 87)):
            self._set('HEX_T', lo - 1)
            self._menor('HEX_T', byte_name, 'HEX_A')
            self._set('HEX_T2', hi + 1)
            self._menor(byte_name, 'HEX_T2', 'HEX_B')
            self._and('HEX_A', 'HEX_B', 'HEX_C')
            def pon(base=base):
                self._cp(out_name, byte_name)
                self._add(out_name, -base)
                self._set(ok_name, 1)
            self._si('HEX_C', pon)

    def _menor_val(self, val, a, out):
        """out = (val < a)."""
        self._set('F4', int(val) - 1)
        self._menor('F4', a, out)

    # ------------------------------------------------------------------
    # comparacion de nombres en CS_NAMEBUF
    # ------------------------------------------------------------------
    def _buf_igual(self, texto, out):
        if isinstance(texto, str):
            texto = texto.encode('latin1')
        self._igual_val('CODE_LEN', len(texto), out)
        for i, ch in enumerate(texto):
            def mira(i=i, ch=ch):
                self._set('IDX', i)
                self._leer_arena(CS_NAMEBUF, 'IDX', 'T8')
                self._igual_val('T8', ch, 'F1')
                self._si_no('F1', lambda: self._clear(out))
            self._si(out, mira)

    def _buf_sufijo(self, texto, out):
        if isinstance(texto, str):
            texto = texto.encode('latin1')
        n = len(texto)
        self._set('T9', n)
        self._menor('T9', 'CODE_LEN', 'F1')  # n < len (estricto) o <=?
        # permitir len == n comparando tambien
        self._igual('T9', 'CODE_LEN', 'F2')
        self._or('F1', 'F2', out)
        self._cp('T4', 'CODE_LEN')
        self._si(out, lambda: self._add('T4', -n))   # inicio = len - n
        for i, ch in enumerate(texto):
            def mira(i=i, ch=ch):
                self._cp('IDX', 'T4')
                self._add('IDX', i)
                self._leer_arena(CS_NAMEBUF, 'IDX', 'T8')
                self._igual_val('T8', ch, 'F1')
                self._si_no('F1', lambda: self._clear(out))
            self._si(out, mira)

    def _clasificar_encoding_buf(self):
        self._set('ENC_MODE', MODO_STANDARD)
        for nombre, modo in (
                ('WinAnsiEncoding', MODO_WINANSI),
                ('MacRomanEncoding', MODO_MACROMAN),
                ('MacExpertEncoding', MODO_MACEXPERT),
                ('PDFDocEncoding', MODO_PDFDOC),
                ('StandardEncoding', MODO_STANDARD),
                ('SymbolEncoding', MODO_SYMBOL),
                ('ZapfDingbatsEncoding', MODO_ZAPFDINGBATS)):
            self._buf_igual(nombre, 'F1')
            def pon(modo=modo):
                self._set('ENC_MODE', modo)
            self._si('F1', pon)

    def _clasificar_cmap_buf(self):
        """Clasifica el nombre de CS_NAMEBUF en BASE_MODE/VERTICAL.

        Devuelve FOUND=1 si es un nombre predefinido conocido.
        """
        self._clear('FOUND')
        for nombre in NOMBRES_CMAP_PREDEFINIDOS:
            self._buf_igual(nombre, 'F1')
            def pon(nombre=nombre):
                modo, vert = HASH_A_MODO_CMAP[hash_nombre(nombre)]
                self._set('BASE_MODE', modo)
                self._set('CM_ID', cmaps.NUMERO.get(nombre, 0))
                # 2: el código es el Unicode
                self._set('CMAP_IDENT', {CM_IDENTIDAD: 1, CM_UCS2: 2,
                                         CM_UTF16: 2,
                                         CM_UTF32: 2}.get(modo, 0))
                if vert:
                    self._set('VERTICAL', 1)
                self._set('FOUND', 1)
            self._si('F1', pon)

    # ------------------------------------------------------------------
    # /Encoding y metricas de fuentes simples
    # ------------------------------------------------------------------
    def _parsear_encoding_dict(self, pos_inicio):
        """Parsea << /BaseEncoding ... /Differences [...] >> desde pos."""
        self._cp('POS2', pos_inicio)
        # /BaseEncoding
        self._scan_key('POS2', b'/BaseEncoding', None, 'POS', 'FOUND')
        def hay_base():
            self._saltar_ws('POS')
            self._leer_pdf('POS', 'T2')
            self._igual_val('T2', 47, 'F1')
            def barra():
                self._add('POS', 1)
                self._leer_nombre('POS', 'OK')
                def ok():
                    self._clasificar_encoding_buf()
                self._si('OK', ok)
            self._si('F1', barra)
        self._si('FOUND', hay_base)
        # /Differences
        self._scan_key('POS2', b'/Differences', None, 'POS', 'FOUND')
        self._si('FOUND', lambda: self._parsear_differences('POS'))

    def _parsear_differences(self, pos_name):
        b = self.b
        self._saltar_ws(pos_name)
        self._leer_pdf(pos_name, 'T2')
        self._igual_val('T2', 91, 'F1')  # '['
        def arr():
            self._add(pos_name, 1)
            self._set('NTOT', 0)
            self._set('FLAG2', 1)
            def bucle():
                self._clear('FLAG2')
                self._saltar_ws(pos_name)
                self._menor(pos_name, 'LEN', 'F1')
                def dentro():
                    self._leer_pdf(pos_name, 'T2')
                    # ']' -> fin
                    self._igual_val('T2', 93, 'F1')
                    def fin():
                        self._add(pos_name, 1)
                    self._si('F1', fin)
                    self._si_no('F1', lambda: self._paso_dif(pos_name))
                self._si('F1', dentro)
            b.while_(self._a('FLAG2'), bucle)
        self._si('F1', arr)

    def _paso_dif(self, pos_name):
        b = self.b
        self._leer_pdf(pos_name, 'T2')
        # nombre '/'
        self._igual_val('T2', 47, 'F1')
        def es_nombre():
            self._add(pos_name, 1)
            self._leer_nombre(pos_name, 'OK')
            def ok():
                self._buscar_nombre_glifo()
                # append (NTOT, GLYPH) si cabe
                self._menor('DIF_N', MAX_DIF, 'F2')
                def app():
                    # idx = 2*DIF_N
                    self._cp('IDX', 'DIF_N'); self._mul_const('IDX', 2)
                    self._cp('VAL', 'NTOT')
                    self._escribir_arena(CS_DIF, 'IDX', 'VAL')
                    self._cp('IDX', 'DIF_N'); self._mul_const('IDX', 2)
                    self._add('IDX', 1)
                    self._cp('VAL', 'GLYPH')
                    self._escribir_arena(CS_DIF, 'IDX', 'VAL')
                    self._add('DIF_N', 1)
                self._si('F2', app)
                self._add('NTOT', 1)
                self._set('FLAG2', 1)
            self._si('OK', ok)
        self._si('F1', es_nombre)
        self._si_no('F1', lambda: self._paso_dif_num(pos_name))

    def _paso_dif_num(self, pos_name):
        # digito o signo -> entero que fija el codigo actual
        self._leer_pdf(pos_name, 'T2')
        self._set('T9', 1)
        self._menor('T2', 48, 'F1')
        self._igual_val('T2', 45, 'F2')
        self._igual_val('T2', 43, 'F3')
        self._or('F2', 'F3', 'F4')
        # si es digit o signo
        self._menor_val(48, 'T2', 'F2')   # 48 <= T2
        self._menor('T2', 58, 'F3')       # T2 <= 57
        self._and('F2', 'F3', 'F4')
        self._igual_val('T2', 45, 'F3')
        self._igual_val('T2', 43, 'F2')
        self._or('F4', 'F3', 'FLAG3')
        self._or('FLAG3', 'F2', 'FLAG4')
        def es_num():
            self._leer_entero(pos_name, 'ACC', 'OK')
            def ok():
                self._cp('NTOT', 'ACC')
                self._set('FLAG2', 1)
            self._si('OK', ok)
        self._si('FLAG4', es_num)
        self._si_no('FLAG4', lambda: (self._add(pos_name, 1),
                                   self._set('FLAG2', 1)))

    def _parsear_num_milli(self, pos_name, out_name):
        """Lee un numero PDF (entero o decimal) -> *1000 en out."""
        b = self.b
        self._saltar_ws(pos_name)
        self._set('OK', 0)
        self._set('ACC', 0)
        self._set('SECN', 0)  # signo
        self._leer_pdf(pos_name, 'T2')
        self._igual_val('T2', 45, 'F1')
        def menos():
            self._set('SECN', 1)
            self._add(pos_name, 1)
        self._si('F1', menos)
        self._igual_val('T2', 43, 'F1')
        def mas():
            self._add(pos_name, 1)
        self._si('F1', mas)
        # parte entera
        self._set('FLAG2', 1)
        def ent():
            self._clear('FLAG2')
            self._leer_pdf(pos_name, 'T2')
            self._menor_val(48, 'T2', 'F1')
            self._menor('T2', 58, 'F2')
            self._and('F1', 'F2', 'F3')
            def dig():
                # ACC = ACC*10 + (T2-48)
                self._cp('T3', 'ACC')
                self._mul_const('ACC', 10)
                self._cp('T4', 'T2'); self._add('T4', -48)
                b.copy(self._a('T4'), self._a('ACC'), self._a('T0'))
                self._add('OK', 1)
                self._add(pos_name, 1)
                self._set('FLAG2', 1)
            self._si('F3', dig)
        b.while_(self._a('FLAG2'), ent)
        # fraccion (hasta 3 digitos) -> mil
        self._set('ACC2', 0)
        self._leer_pdf(pos_name, 'T2')
        self._igual_val('T2', 46, 'F1')
        def frac():
            self._add(pos_name, 1)
            self._set('IDX', 100)
            # leer digitos y acumular ACC2 += dig*peso
            self._set('J', 0)
            while False:
                pass
            def tres():
                for peso in (100, 10, 1):
                    self._menor('J', 3, 'F2')
                    def lee(peso=peso):
                        self._leer_pdf(pos_name, 'T2')
                        self._menor_val(48, 'T2', 'F1')
                        self._menor('T2', 58, 'F3')
                        self._and('F1', 'F3', 'F4')
                        def dig():
                            self._cp('T4', 'T2'); self._add('T4', -48)
                            for _ in range(peso):
                                b.copy(self._a('T4'), self._a('ACC2'), self._a('T0'))
                            self._add('J', 1)
                            self._add(pos_name, 1)
                        self._si('F4', dig)
                    self._si('F2', lee)
            tres()
            # las demás cifras se saltan
            self._set('FLAG2', 1)
            def resto():
                self._clear('FLAG2')
                self._leer_pdf(pos_name, 'T2')
                self._menor_val(48, 'T2', 'F1')
                self._menor('T2', 58, 'F3')
                self._and('F1', 'F3', 'F4')
                def dig():
                    self._add(pos_name, 1)
                    self._set('FLAG2', 1)
                self._si('F4', dig)
            b.while_(self._a('FLAG2'), resto)
        self._si('F1', frac)
        # out = parte entera (1/1000 em); las milésimas quedan en ACC2
        self._cp(out_name, 'ACC')
        # signo se expone en SECN (1 negativo)
        self._clear('FLAG2', 'F1', 'F2', 'F3', 'F4')

    def seleccionar_simple(self):
        """Parsea /BaseFont, /Encoding(/BaseEncoding,/Differences) y
        metricas simples en la fuente FR_OBJ.  Deja SIMPLE=1."""
        b = self.b
        self._set('SIMPLE', 1)
        self._set('ENC_MODE', MODO_STANDARD)
        self._clear('DIF_N', 'GLYPH', 'BMP', 'METRICA', 'FIRST', 'LAST',
                    'MISSING')
        # /BaseFont -> Symbol / ZapfDingbats por defecto
        self._scan_key('FR_OBJ', b'/BaseFont', None, 'POS', 'FOUND')
        def hay_bf():
            self._saltar_ws('POS')
            self._leer_pdf('POS', 'T2')
            self._igual_val('T2', 47, 'F1')
            def barra():
                self._add('POS', 1)
                self._leer_nombre('POS', 'OK')
                def ok():
                    self._buf_sufijo('Symbol', 'F2')
                    def sym():
                        self._set('ENC_MODE', MODO_SYMBOL)
                    self._si('F2', sym)
                    self._buf_sufijo('ZapfDingbats', 'F2')
                    def zapf():
                        self._set('ENC_MODE', MODO_ZAPFDINGBATS)
                    self._si('F2', zapf)
                self._si('OK', ok)
            self._si('F1', barra)
        self._si('FOUND', hay_bf)
        # /Encoding
        self._scan_key('FR_OBJ', b'/Encoding', None, 'POS', 'FOUND')
        def hay_enc():
            self._saltar_ws('POS')
            self._leer_pdf('POS', 'T2')
            self._igual_val('T2', 47, 'F1')
            def es_nombre():
                self._add('POS', 1)
                self._leer_nombre('POS', 'OK')
                def ok():
                    self._clasificar_encoding_buf()
                self._si('OK', ok)
            self._si('F1', es_nombre)
            self._si_no('F1', lambda: self._enc_no_nombre())
        self._si('FOUND', hay_enc)
        # metricas simples
        for clave, destino in ((b'/FirstChar', 'FIRST'),
                               (b'/LastChar', 'LAST')):
            self._scan_key('FR_OBJ', clave, None, 'POS', 'FOUND')
            def hay(clave=clave, destino=destino):
                self._saltar_ws('POS')
                self._leer_entero('POS', 'ACC', 'OK')
                def ok():
                    self._cp(destino, 'ACC')
                self._si('OK', ok)
            self._si('FOUND', hay)
        self._scan_key('FR_OBJ', b'/Widths', None, 'POS', 'FOUND')
        def hay_w():
            self._set('METRICA', 1)
        self._si('FOUND', hay_w)
        # /MissingWidth esta en el FontDescriptor (FR_DESC si existe) o en FR_OBJ
        for obj in ('FR_DESC', 'FR_OBJ'):
            self._scan_key(obj, b'/MissingWidth', None, 'POS', 'FOUND')
            def hay(obj=obj):
                self._saltar_ws('POS')
                self._leer_pdf('POS', 'T2')
                self._set('T9', 1)
                # usar leer_num_fijo (Q8.8) y pasar a mil enteras
                self.pars.leer_num_fijo(self._n('POS'), 'FR_S', 'FR_M', self._n('OK'))
                def ok():
                    self.fr._shr8('FR_M', self._n('ACC'))
                    self._cp('MISSING', 'ACC')
                self._si('OK', ok)
            self._si('FOUND', hay)
        self._parsear_tounicode_si_existe('FR_OBJ')
        # valores si faltan
        self._set('OK', 0)

    def _enc_no_nombre(self):
        # dict inline '<<' o referencia indirecta
        self._leer_pdf('POS', 'T2')
        self._igual_val('T2', 60, 'F1')  # '<'
        def dict_inline():
            self._parsear_encoding_dict('POS')
        self._si('F1', dict_inline)
        self._si_no('F1', lambda: self._enc_ref())

    def _enc_ref(self):
        # puede ser 'N G R'
        self.pars.parsear_ref(self._n('POS'), self._n('ACC'), self._n('OK'))
        def hay():
            self.pars.resolver_objeto_off(self._n('ACC'), self._n('POS2'), self._n('OK2'))
            def obj():
                self._parsear_encoding_dict('POS2')
            self._si('OK2', obj)
        self._si('OK', hay)

    # ------------------------------------------------------------------
    # mapeo de codigo simple -> GLIFO (Unicode) / BMP (8x8)
    # ------------------------------------------------------------------
    def mapear_codigo_simple(self, code_name='TX_STR_BYTE'):
        b = self.b
        self._cp('NTOT', code_name)
        code_orig = code_name
        code_name = 'NTOT'
        self._clear('GLYPH', 'BMP', 'FLAG', 'MAPEO_OK')
        # 1) Differences
        self._set('J', 0)
        self._set('FLAG2', 1)
        def bucle_dif():
            self._clear('FLAG2')
            self._menor('J', 'DIF_N', 'F1')
            def dentro():
                self._cp('IDX', 'J'); self._mul_const('IDX', 2)
                self._leer_arena(CS_DIF, 'IDX', 'T7')
                self._igual('T7', code_name, 'F2')
                def hit():
                    self._cp('IDX', 'J'); self._mul_const('IDX', 2)
                    self._add('IDX', 1)
                    self._leer_arena(CS_DIF, 'IDX', 'T7')
                    self._cp('GLYPH', 'T7')
                    self._set('FLAG', 1)
                self._si('F2', hit)
                self._add('J', 1)
                self._set('FLAG2', 1)
            self._si('F1', dentro)
        b.while_(self._a('FLAG2'), bucle_dif)
        # 2) si no hay Difference: regla por defecto + overrides de ENC_MODE
        def base():
            # default: 32..126 -> code ; (mode 1 o 4) y 160..255 -> code
            self._clear('GLYPH')
            self._set('T9', 31); self._menor('T9', code_name, 'F1')
            self._menor(code_name, 'K127', 'F2')
            self._and('F1', 'F2', 'F3')
            self._cp('T7', code_name)
            def pon(): self._cp('GLYPH', 'T7')
            self._si('F3', pon)
            # modos con Latin-1 identidad
            self._igual_val('ENC_MODE', MODO_WINANSI, 'F1')
            self._igual_val('ENC_MODE', MODO_PDFDOC, 'F2')
            self._or('F1', 'F2', 'F3')
            self._set('T9', 159); self._menor('T9', code_name, 'F1')
            self._menor(code_name, 'K256', 'F2')
            self._and('F1', 'F2', 'F4')
            self._and('F3', 'F4', 'F3')
            self._cp('T7', code_name)
            self._si('F3', pon)
            # overrides de cada modo base como cadena de comparaciones
            for modo in range(N_MODOS_ENC):
                self._igual_val('ENC_MODE', modo, 'F1')
                def aplica_modo(modo=modo):
                    for c, u in overrides_encoding(modo):
                        self._igual_val(code_name, c, 'F2')
                        def pon_u(u=u):
                            self._set('GLYPH', u)
                        self._si('F2', pon_u)
                self._si('F1', aplica_modo)
            self._clear('T6', 'T7', 'T8')
        self._si_no('FLAG', base)
        # BMP: ASCII imprimible si GLYPH esta en 32..126; si no 0
        self._clear('BMP')
        self._set('T9', 32); self._menor('T9', 'GLYPH', 'F1')
        self._menor('GLYPH', 'K127', 'F2')
        self._and('F1', 'F2', 'F3')
        def pon_bmp():
            self._cp('BMP', 'GLYPH')
        self._si('F3', pon_bmp)
        self._clear('CODE_LEN')
        self._set('CODE_LEN', 1)
        self._buscar_unicode('NTOT', 'CODE_LEN')
        self._set('MAPEO_OK', 1)

    # ------------------------------------------------------------------
    # aritmetica de metricas y prefijos
    # ------------------------------------------------------------------
    def _shr(self, val_name, shift, out_name):
        """out = val >> shift (shift 8/16/24); conserva val."""
        import indice
        b = self.b
        a = self._a
        if shift == 24:
            self._clear('S_L')
            self._shr(val_name, 16, 'S_L')
            self._shr('S_L', 8, out_name)
            return
        assert shift in (8, 16)
        for n in ('S_ANC', 'S_Q', 'S_REM', 'S_KC', 'S_FL', 'S_L', 'S_GE',
                  'S_1', 'S_2', 'S_3', 'S_4'):
            b.clear(a(n))
        indice.descomponer_pow2(
            b, anchor=a('S_ANC'), shift=shift, val=a(val_name),
            q=a('S_Q'), rem=a('S_REM'), kcell=a('S_KC'), flag=a('S_FL'),
            less=a('S_L'), ge=a('S_GE'), t1=a('S_1'), t2=a('S_2'),
            t3=a('S_3'), t4=a('S_4'))
        self._cp(out_name, 'S_Q')
        self._clear('S_Q', 'S_REM', 'S_L', 'S_GE')

    def _q88_desde_milli(self, sgn_name, mag_name, out_s, out_m):
        """out_m = mag*256/1000 (Q8.8), out_s = signo (0 si mag=0)."""
        b = self.b
        self._clear('T7')
        # T7 = mag * 32 (5 doblados)
        self._cp('T7', mag_name)
        for _ in range(5):
            self._clear('T8')
            b.copy(self._a('T7'), self._a('T8'), self._a('T0'))
            b.copy(self._a('T8'), self._a('T7'), self._a('T0'))
            self._clear('T8')
        self._clear('T9')  # cociente
        self._set('FLAG2', 1)
        def bucle():
            self._clear('FLAG2')
            self._menor('T7', 'K125', 'F1')  # T7 < 125 ?
            def resta():
                self._add('T7', -125)
                self._add('T9', 1)
                self._set('FLAG2', 1)
            self._si_no('F1', resta)
        b.while_(self._a('FLAG2'), bucle)
        self._clear(out_s)
        self._clear(out_m)
        self._cp(out_m, 'T9')
        self._menor('K0', mag_name, 'F1')  # 0 < mag
        def pon():
            self._cp(out_s, sgn_name)
        self._si('F1', pon)
        self._clear('T7', 'T8', 'T9')

    def _leer_milli_signed(self, pos_name, val_name, sgn_name, ok_name):
        self._parsear_num_milli(pos_name, 'ACC')
        self._cp(val_name, 'ACC')
        self._cp(sgn_name, 'SECN')
        self._menor('K0', 'OK', ok_name)

    # ------------------------------------------------------------------
    # /W, /W2, /DW2 del CIDFont
    # ------------------------------------------------------------------
    def _append_w(self):
        """Avance ACC (y milésimas en ACC2) para los CID de SECV a NTOT."""
        import fuentes_bf
        import fuentes_contornos_runtime as fcr
        self._ult = None
        L = fcr.disposicion()
        e = fuentes_bf._Ops(self.b, L)
        # un avance negativo no tiene sentido en horizontal
        e.if_nonzero(self._a('SECN'), lambda: (
            e.clear(self._a('ACC')), e.clear(self._a('ACC2'))))
        e.mul1000(self._a('ACC'), L['WA_A'])
        e.add_cell(L['WA_A'], self._a('ACC2'))
        fcr.guarda_ancho(self.b, self._a('SECV'), self._a('NTOT'), L['WA_A'])

    def _append_w2(self):
        """Añade a CS_W2: lo=SECV, hi=NTOT, w1y=(ACC,SECN),
        vx=(T3,T4), vy=(T5,T6) -- se pasan ya en ST1/... celdas."""
        # Se usan celdas dedicadas: ST1_V/ST1_N = vx, ST2_V/ST2_N = vy,
        # ACC/SECN = w1y.
        self._menor('W2_N', MAX_W2, 'F1')
        def dentro():
            base_off = 8
            for campo, mag, sgn in (
                    (0, None, None), (1, None, None),
                    (2, 'WMAG', 'W1Y_WS'), (3, None, None),
                    (4, 'ST1_V', 'ST1_N'), (5, None, None),
                    (6, 'ST2_V', 'ST2_N')):
                self._cp('IDX', 'W2_N'); self._mul_const('IDX', base_off)
                self._add('IDX', campo)
                if campo == 0:
                    self._cp('VAL', 'SECV')
                elif campo == 1:
                    self._cp('VAL', 'NTOT')
                elif campo in (3, 5, 7):
                    self._clear('VAL')
                else:
                    self._cp('VAL', mag)
                self._escribir_arena(CS_W2, 'IDX', 'VAL')
            # signos: campos 3 (w1y), 5 (vx), 7 (vy)
            for campo, sgn in ((3, 'W1Y_WS'), (5, 'ST1_N'), (7, 'ST2_N')):
                self._cp('IDX', 'W2_N'); self._mul_const('IDX', base_off)
                self._add('IDX', campo)
                self._cp('VAL', sgn)
                self._escribir_arena(CS_W2, 'IDX', 'VAL')
            self._add('W2_N', 1)
        self._si('F1', dentro)

    def _parsear_W(self, obj_name, tabla_w2=False):
        """Parsea /W (o /W2) del CIDFont en obj_name."""
        b = self.b
        clave = b'/W2' if tabla_w2 else b'/W'
        contador = 'W2_N' if tabla_w2 else 'W_N'
        self._set(contador, 0)
        self._valor_clave(obj_name, clave, 'POS', 'FOUND')
        def hay():
            self._saltar_ws('POS')
            self._leer_pdf('POS', 'T2')
            self._igual_val('T2', 91, 'F1')  # '['
            def arr():
                self._add('POS', 1)
                self._set('SEC', 1)  # bucle exterior activo
                while_body = None
                def exterior():
                    self._clear('SEC')
                    self._saltar_ws('POS')
                    self._menor('POS', 'LEN', 'F1')
                    def dentro():
                        self._leer_pdf('POS', 'T2')
                        self._igual_val('T2', 93, 'F2')  # ']'
                        def fin():
                            self._add('POS', 1)
                        self._si('F2', fin)
                        def no_fin():
                            self._leer_entero('POS', 'SECV', 'OK')
                            def c1_ok():
                                self._saltar_ws('POS')
                                self._ult = None
                                self.pars.valor_en_lista(self._n('POS'),
                                                         'RL_FIN')
                                self._leer_pdf('POS', 'T2')
                                self._igual_val('T2', 91, 'F1')  # lista?
                                def lista():
                                    self._add('POS', 1)
                                    self._cp('NTOT', 'SECV')
                                    self._set('ST1_V', 1)
                                    def bucle_lista():
                                        self._clear('ST1_V')
                                        self._saltar_ws('POS')
                                        self._menor('POS', 'LEN', 'F2')
                                        def dentro_l():
                                            self._leer_pdf('POS', 'T2')
                                            self._igual_val('T2', 93, 'F3')
                                            def cierra():
                                                self._add('POS', 1)
                                            self._si('F3', cierra)
                                            def numero():
                                                self._milli_en_lista()
                                                def si_num():
                                                    # cada entrada vale para su CID
                                                    self._cp('SECV', 'NTOT')
                                                    if not tabla_w2:
                                                        self._append_w()
                                                    else:
                                                        # W2: guardar w1y y leer vx, vy
                                                        self._cp('WMAG', 'ACC')
                                                        self._cp('W1Y_WS', 'SECN')
                                                        self._leer_milli_signed(
                                                            'POS', 'ST1_V', 'ST1_N', 'OK')
                                                        def vx_ok():
                                                            self._leer_milli_signed(
                                                                'POS', 'ST2_V', 'ST2_N', 'OK')
                                                            def vy_ok():
                                                                self._cp('ACC', 'WMAG')
                                                                self._cp('SECN', 'W1Y_WS')
                                                                self._append_w2()
                                                            self._si('OK', vy_ok)
                                                        self._si('OK', vx_ok)
                                                    self._add('NTOT', 1)
                                                    self._set('ST1_V', 1)
                                                self._si('OK', si_num)
                                            self._si_no('F3', numero)
                                        self._si('F2', dentro_l)
                                    b.while_(self._a('ST1_V'), bucle_lista)
                                    self._ult = None
                                    self.pars.si('RL_FIN', lambda: self.pars.copiar(
                                        'RL_FIN', self._n('POS')))
                                    self._set('SEC', 1)
                                def rango():
                                    # c1 c2 w (y para W2: w1y vx vy)
                                    self._leer_entero('POS', 'NTOT', 'OK')
                                    self._ult = None
                                    self.pars.si('RL_FIN', lambda: self.pars.copiar(
                                        'RL_FIN', self._n('POS')))
                                    def c2_ok():
                                        self._milli_en_lista()
                                        def w_ok():
                                            if not tabla_w2:
                                                self._append_w()
                                            else:
                                                # tras w1y vienen vx y vy
                                                self._cp('WMAG', 'ACC')
                                                self._cp('W1Y_WS', 'SECN')
                                                self._leer_milli_signed(
                                                    'POS', 'ST1_V', 'ST1_N', 'OK')
                                                self._leer_milli_signed(
                                                    'POS', 'ST2_V', 'ST2_N', 'OK')
                                                self._cp('ACC', 'WMAG')
                                                self._cp('SECN', 'W1Y_WS')
                                                self._append_w2()
                                            self._set('SEC', 1)
                                        self._si('OK', w_ok)
                                    self._si('OK', c2_ok)
                                self._si('F1', lista)
                                self._si_no('F1', rango)
                            self._si('OK', c1_ok)
                        self._si_no('F2', no_fin)
                    self._si('F1', dentro)
                b.while_(self._a('SEC'), exterior)
            self._si('F1', arr)
        self._si('FOUND', hay)

    def _parsear_DW2(self, obj_name):
        self._set('DW2_W', 1000); self._set('DW2_WS', 1)
        self._set('DW2_VX', 0); self._set('DW2_VXS', 0)
        self._set('DW2_VY', 880); self._set('DW2_VYS', 0)
        self._valor_clave(obj_name, b'/DW2', 'POS', 'FOUND')
        def hay():
            self._saltar_ws('POS')
            self._leer_pdf('POS', 'T2')
            self._igual_val('T2', 91, 'F1')
            def arr():
                self._add('POS', 1)
                self._leer_milli_signed('POS', 'ACC', 'SECN', 'OK')
                def vy():
                    self._cp('DW2_VY', 'ACC'); self._cp('DW2_VYS', 'SECN')
                    self._leer_milli_signed('POS', 'ACC', 'SECN', 'OK')
                    def w1():
                        self._cp('DW2_W', 'ACC'); self._cp('DW2_WS', 'SECN')
                    self._si('OK', w1)
                self._si('OK', vy)
            self._si('F1', arr)
        self._si('FOUND', hay)

    # ------------------------------------------------------------------
    # decodificacion de codigos Type0 (CMap en arena)
    # ------------------------------------------------------------------
    def _rangos_predefinidos(self, modo):
        """Añade a CS_RANGOS los codespace por defecto de un modo base."""
        for n, lo, hi in RANGOS_PREDEFINIDOS.get(modo, []):
            self._append_codespace_const(n, lo, hi)
        if modo == CM_UTF16:
            self._append_codespace_const(4, 0xD800DC00, 0xDBFFDFFF)
            self._set('BASE_MODE', CM_UTF16)

    def _append_codespace_const(self, n, lo, hi):
        self._menor('NRANGOS', MAX_RANGOS, 'F1')
        def dentro():
            base = 'NRANGOS'
            self._cp('IDX', base); self._mul_const('IDX', 10)
            self._cp('VAL', 'ST1_N'); self._set('ST1_N', n)
            self._cp('VAL', 'ST1_N')
            self._escribir_arena(CS_RANGOS, 'IDX', 'VAL')
            # escribir desde celdas constantes via SECV/NTOT
            self._set('SECV', lo); self._set('NTOT', hi)
            self._cp('IDX', base); self._mul_const('IDX', 10); self._add('IDX', 1)
            self._cp('VAL', 'SECV'); self._escribir_arena(CS_RANGOS, 'IDX', 'VAL')
            self._cp('IDX', base); self._mul_const('IDX', 10); self._add('IDX', 2)
            self._cp('VAL', 'NTOT'); self._escribir_arena(CS_RANGOS, 'IDX', 'VAL')
            # prefijos
            self._cp('T3', 'SECV'); self._cp('T4', 'NTOT')
            for k, off in ((1, 3), (2, 5), (3, 7)):
                sh = 8 * k
                if sh <= 24:
                    self._shr('SECV', sh, 'T7')
                    self._shr('NTOT', sh, 'T8')
                    self._cp('IDX', base); self._mul_const('IDX', 10); self._add('IDX', off)
                    self._cp('VAL', 'T7'); self._escribir_arena(CS_RANGOS, 'IDX', 'VAL')
                    self._cp('IDX', base); self._mul_const('IDX', 10); self._add('IDX', off + 1)
                    self._cp('VAL', 'T8'); self._escribir_arena(CS_RANGOS, 'IDX', 'VAL')
            self._add('NRANGOS', 1)
        self._si('F1', dentro)

    def _append_codespace_stream(self):
        """Añade rango (ST1: n,lo; TV: hi) desde el parser de CMap."""
        self._menor('NRANGOS', MAX_RANGOS, 'F1')
        def dentro():
            # usar ST2_V como n temporal? guardar n=ST1_N en ST2_N
            self._cp('ST2_N', 'ST1_N')
            self._cp('NTOT', 'TV')  # hi en NTOT temporal
            self._set('SECV', 0); self._cp('SECV', 'ST1_V')  # lo
            # reutilizar _append_codespace_const con celdas: escribir a mano
            self._cp('IDX', 'NRANGOS'); self._mul_const('IDX', 10)
            self._cp('VAL', 'ST2_N'); self._escribir_arena(CS_RANGOS, 'IDX', 'VAL')
            self._cp('IDX', 'NRANGOS'); self._mul_const('IDX', 10); self._add('IDX', 1)
            self._cp('VAL', 'ST1_V'); self._escribir_arena(CS_RANGOS, 'IDX', 'VAL')
            self._cp('IDX', 'NRANGOS'); self._mul_const('IDX', 10); self._add('IDX', 2)
            self._cp('VAL', 'NTOT'); self._escribir_arena(CS_RANGOS, 'IDX', 'VAL')
            for k, off in ((1, 3), (2, 5), (3, 7)):
                self._shr('ST1_V', 8 * k, 'T7')
                self._shr('NTOT', 8 * k, 'T8')
                self._cp('IDX', 'NRANGOS'); self._mul_const('IDX', 10); self._add('IDX', off)
                self._cp('VAL', 'T7'); self._escribir_arena(CS_RANGOS, 'IDX', 'VAL')
                self._cp('IDX', 'NRANGOS'); self._mul_const('IDX', 10); self._add('IDX', off + 1)
                self._cp('VAL', 'T8'); self._escribir_arena(CS_RANGOS, 'IDX', 'VAL')
            self._add('NRANGOS', 1)
        self._si('F1', dentro)

    def _append_cid_entrada(self, base_arena, contador, max_n, stride,
                            vals_spec):
        """Añade una entrada a CS_CIDR/CS_CIDC/CS_NOTDEF con vals_spec:
        lista de (offset, cell_name o None)."""
        self._menor(contador, max_n, 'F1')
        def dentro():
            for off, nombre in vals_spec:
                self._cp('IDX', contador); self._mul_const('IDX', stride)
                self._add('IDX', off)
                if nombre is None:
                    self._clear('VAL')
                else:
                    self._cp('VAL', nombre)
                self._escribir_arena(base_arena, 'IDX', 'VAL')
            self._add(contador, 1)
        self._si('F1', dentro)

    def _aplicar_base_runtime(self):
        """Añade los codespace del BASE_MODE actual (predefinido/usecmap)."""
        for modo in (CM_IDENTIDAD, CM_UTF16, CM_UCS2, CM_GBK, CM_BIG5,
                     CM_SJIS, CM_EUC, CM_KSC, CM_ROMAN, CM_UTF32,
                     CM_GB18030, CM_CNS, CM_JIS):
            self._igual_val('BASE_MODE', modo, 'F1')
            def aplica(modo=modo):
                for n, lo, hi in RANGOS_PREDEFINIDOS[modo]:
                    self._append_codespace_const(n, lo, hi)
                if modo == CM_UTF16:
                    self._append_codespace_const(4, 0xD800DC00, 0xDBFFDFFF)
            self._si('F1', aplica)

    def _codigo_estado(self, out_completo, out_prefijo):
        """Con CN/CODE: completa si algun rango n==CN contiene CODE;
        prefijo si algun rango n>CN podria continuar con mas bytes."""
        self._set(out_completo, 0)
        self._set(out_prefijo, 0)
        self._set('J', 0)
        self._set('FLAG2', 1)
        def bucle():
            self._clear('FLAG2')
            self._menor('J', 'NRANGOS', 'F1')
            def dentro():
                self._cp('IDX', 'J'); self._mul_const('IDX', 10)
                self._leer_arena(CS_RANGOS, 'IDX', 'T6')  # n
                self._igual('T6', 'CN', 'F2')
                def completo():
                    self._cp('IDX', 'J'); self._mul_const('IDX', 10); self._add('IDX', 1)
                    self._leer_arena(CS_RANGOS, 'IDX', 'T7')  # lo
                    self._cp('IDX', 'J'); self._mul_const('IDX', 10); self._add('IDX', 2)
                    self._leer_arena(CS_RANGOS, 'IDX', 'T8')  # hi
                    self._ge('CODE', 'T7', 'F3')  # lo <= CODE
                    # CODE <= hi -> CODE < hi+1
                    self._cp('T5', 'T8'); self._add('T5', 1)
                    self._menor('CODE', 'T5', 'F4')
                    self._and('F3', 'F4', 'F1')
                    def si(): self._set(out_completo, 1)
                    self._si('F1', si)
                self._si('F2', completo)
                # prefijo: CN < T6
                self._menor('CN', 'T6', 'F2')
                def posible():
                    # elegir offsets segun CN (1..3)
                    self._set('T9', 0)  # offset par
                    for cn, off in ((1, 3), (2, 5), (3, 7)):
                        self._igual_val('CN', cn, 'F3')
                        def pon(off=off):
                            self._set('T9', off)
                        self._si('F3', pon)
                    # si CN no esta en 1..3, T9=0 y off 0..1 es n/lo: evitarlo
                    self._menor('K0', 'T9', 'F3')
                    def lee_pref():
                        self._cp('IDX', 'J'); self._mul_const('IDX', 10)
                        self.b.copy(self._a('T9'), self._a('IDX'), self._a('T0'))
                        self._leer_arena(CS_RANGOS, 'IDX', 'T7')  # lo_pref
                        self._cp('IDX', 'J'); self._mul_const('IDX', 10)
                        self.b.copy(self._a('T9'), self._a('IDX'), self._a('T0'))
                        self._add('IDX', 1)
                        self._leer_arena(CS_RANGOS, 'IDX', 'T8')  # hi_pref
                        self._ge('CODE', 'T7', 'F3')
                        self._cp('T5', 'T8'); self._add('T5', 1)
                        self._menor('CODE', 'T5', 'F4')
                        self._and('F3', 'F4', 'F1')
                        def si(): self._set(out_prefijo, 1)
                        self._si('F1', si)
                    self._si('F3', lee_pref)
                self._si('F2', posible)
                self._add('J', 1)
                self._set('FLAG2', 1)
            self._si('F1', dentro)
        self.b.while_(self._a('FLAG2'), bucle)
        # UTF-16: un sustituto alto (D800..DBFF) en 2 bytes espera al bajo
        self._igual_val('BASE_MODE', CM_UTF16, 'F1')
        self._igual_val('CN', 2, 'F2')
        self._and('F1', 'F2', 'F3')
        def sustituto():
            self._set('T4', 0xD7FF)
            self._menor('T4', 'CODE', 'F1')      # 0xD7FF < CODE -> >=D800
            self._cp('T5', 'CODE'); self._add('T5', 1)
            self._set('T6', 0xDC00)
            self._menor('T5', 'T6', 'F2')        # CODE < 0xDBFF? CODE+1 < DC00 -> <=DBFF
            self._and('F1', 'F2', 'F4')
            def espera():
                self._set(out_completo, 0)
                self._set(out_prefijo, 1)
            self._si('F4', espera)
        self._si('F3', sustituto)
        self._clear('T4', 'T5', 'T6', 'T7', 'T8', 'T9')

    def _decodificar_cid(self):
        """CODE/CODE_LEN -> CID (tablas cidchar, cidrange, notdefrange,
        luego base UTF-16/UTF-32 o identidad)."""
        self._clear('CID', 'FLAG')
        # cidchar (stride 4: n, code, cid, 0)
        self._set('J', 0); self._set('FLAG2', 1)
        def bc():
            self._clear('FLAG2')
            self._menor('J', 'NCIDC', 'F1')
            def dentro():
                self._cp('IDX', 'J'); self._mul_const('IDX', 4)
                self._leer_arena(CS_CIDC, 'IDX', 'T6')
                self._igual('T6', 'CODE_LEN', 'F2')
                def mira():
                    self._cp('IDX', 'J'); self._mul_const('IDX', 4); self._add('IDX', 1)
                    self._leer_arena(CS_CIDC, 'IDX', 'T6')
                    self._igual('T6', 'CODE', 'F3')
                    def hit():
                        self._cp('IDX', 'J'); self._mul_const('IDX', 4); self._add('IDX', 2)
                        self._leer_arena(CS_CIDC, 'IDX', 'T6')
                        self._cp('CID', 'T6'); self._set('FLAG', 1)
                    self._si('F3', hit)
                self._si('F2', mira)
                self._add('J', 1); self._set('FLAG2', 1)
            self._si('F1', dentro)
        self.b.while_(self._a('FLAG2'), bc)
        # cidrange (stride 5: n, lo, hi, cid0, 0)
        def rangos(base_arena, contador, solo_si_falta):
            # entre ellos manda el último: los del padre van antes
            self._cp('UC_HAY', 'FLAG')
            self._set('J', 0); self._set('FLAG2', 1)
            def br():
                self._clear('FLAG2')
                self._menor('J', contador, 'F1')
                def dentro():
                    def procesar():
                        self._cp('IDX', 'J'); self._mul_const('IDX', 5)
                        self._leer_arena(base_arena, 'IDX', 'T6')
                        self._igual('T6', 'CODE_LEN', 'F2')
                        def mira_lo():
                            self._cp('IDX', 'J'); self._mul_const('IDX', 5); self._add('IDX', 1)
                            self._leer_arena(base_arena, 'IDX', 'T7')  # lo
                            self._ge('CODE', 'T7', 'F3')
                            def mira_hi():
                                self._cp('IDX', 'J'); self._mul_const('IDX', 5); self._add('IDX', 2)
                                self._leer_arena(base_arena, 'IDX', 'T8')  # hi
                                self._cp('T5', 'T8'); self._add('T5', 1)
                                self._menor('CODE', 'T5', 'F4')
                                self._and('F3', 'F4', 'F1')
                                def hit():
                                    # cid = cid0 + (CODE - lo); en los
                                    # notdefrange, el mismo para todos
                                    self._cp('IDX', 'J'); self._mul_const('IDX', 5); self._add('IDX', 3)
                                    self._leer_arena(base_arena, 'IDX', 'T9')  # cid0
                                    self._cp('CID', 'T9')
                                    if base_arena != CS_NOTDEF:
                                        self._cp('T4', 'CODE')
                                        self.pars.restar(self._n('T4'), self._n('T7'))
                                        self.b.copy(self._a('T4'), self._a('CID'), self._a('T0'))
                                    self._set('FLAG', 1)
                                self._si('F1', hit)
                            self._si('F3', mira_hi)
                        self._si('F2', mira_lo)
                    if solo_si_falta:
                        self._si_no('UC_HAY', procesar)
                    else:
                        procesar()
                    self._add('J', 1); self._set('FLAG2', 1)
                self._si('F1', dentro)
            self.b.while_(self._a('FLAG2'), br)
        rangos(CS_CIDR, 'NCIDR', True)
        rangos(CS_NOTDEF, 'NND', True)
        # base: UTF-16 4 bytes -> punto Unicode; resto identidad
        def base():
            self._igual_val('BASE_MODE', CM_UTF16, 'F1')
            self._igual_val('CODE_LEN', 4, 'F2')
            self._and('F1', 'F2', 'F3')
            def utf16_4():
                # high = (CODE >> 16) - 0xD800 ; low = (CODE & 0xFFFF)-0xDC00
                self._shr('CODE', 16, 'T6')
                self._cp('T7', 'CODE')
                self.pars.restar(self._n('T7'), self._n('T6')) if False else None
                # T8 = T6 << 16 via desplazar_izq_pow2
                import indice
                self._clear('T8')
                self._clear('TMPX', 'KC1')
                indice.desplazar_izq_pow2(
                    self.b, anchor=self._a('TMPX'), shift=16,
                    val=self._a('T6'), out=self._a('T8'),
                    kcell=self._a('KC1'), t1=self._a('T0'))
                self._cp('T7', 'CODE')
                self.pars.restar(self._n('T7'), self._n('T8'))  # low16
                self._add('T6', -0xD800)
                self._add('T7', -0xDC00)
                # CID = 0x10000 + (T6 << 10) + T7
                for _ in range(10):
                    self._clear('T8')
                    self.b.copy(self._a('T6'), self._a('T8'), self._a('T0'))
                    self.b.copy(self._a('T8'), self._a('T6'), self._a('T0'))
                self._cp('CID', 'T6')
                self.b.copy(self._a('T7'), self._a('CID'), self._a('T0'))
                self._add('CID', 0x10000)
                self._set('FLAG', 1)
            self._si('F3', utf16_4)
            self._igual_val('FLAG', 0, 'F1')
            def ident():
                self._clear('CID')
                self._cp('CID', 'CODE')
                # en las cuatro colecciones de Adobe, el ASCII va del CID 1 al 95
                self._igual_val('BASE_MODE', CM_UCS2, 'F2')
                self._igual_val('BASE_MODE', CM_UTF16, 'F3')
                self._si('F3', lambda: self._set('F2', 1))
                self._ge('CODE', 0x20, 'F3')
                self._and('F2', 'F3', 'F4')
                self._menor('CODE', 0x7F, 'F3')
                self._and('F3', 'F4', 'F2')
                self._si('F2', lambda: self._add('CID', -31))
            self._si('F1', ident)

        def tabla():
            for celda, n in (('CMCOD', 'CODE'), ('CMLEN', 'CODE_LEN'),
                             ('CMID', 'CM_ID')):
                self.cm.pon(celda, self._a(n))
            self.cm.corre(self.cm.cmaps.busca)
            self.cm.saca('CMCID', self._a('CID'))
            self._set('FLAG', 1)
        if self.cm is not None:
            self._cp('F1', 'CM_ID')
            self._si('FLAG', lambda: self._clear('F1'))
            self._si('F1', tabla)
        self._si_no('FLAG', base)
        self._clear('T4', 'T5', 'T6', 'T7', 'T8', 'T9')

    def alimentar_byte(self, byte_name, show_name):
        self._alimentar_byte(byte_name, show_name)

    def _alimentar_byte(self, byte_name, show_name):
        """Consume un byte de cadena; si completa codigo deja show=1 y
        TX_STR_BYTE con el codigo (posiblemente multibyte)."""
        b = self.b
        self._igual_val('CMAP_ACTIVA', 0, 'F1')
        def simple():
            self._cp('CODE', byte_name)
            self._cp('SECV', byte_name)
            self._clear('CODE_LEN')
            self._set('CODE_LEN', 1)
            self._igual_val('SECV', 32, 'IS_SPACE')
        self._si('F1', simple)
        def cmap():
            self._igual_val('CN', 0, 'F1')
            def primero():
                self._cp('CODE', byte_name)
                self._set('CN', 1)
            def siguiente():
                self._clear('T6')
                # CODE = CODE*256 + byte
                for _ in range(8):
                    self._cp('T7', 'CODE')
                    self._clear('T8')
                    b.copy(self._a('T7'), self._a('T8'), self._a('T0'))
                    self._clear('T7')
                    b.copy(self._a('T8'), self._a('CODE'), self._a('T0'))
                self._cp('T9', byte_name)
                b.copy(self._a('T9'), self._a('CODE'), self._a('T0'))
                self._add('CN', 1)
            self._si('F1', primero)
            self._si_no('F1', siguiente)
            self._codigo_estado('EST_C', 'EST_P')  # EST_C completo, EST_P prefijo
            # si completo -> emitir codigo
            def completo():
                self._cp('CODE_LEN', 'CN')
                self._cp(byte_name, 'CODE')
                self._clear('IS_SPACE')
                self._igual_val('CN', 1, 'F1')
                def un_byte():
                    self._igual_val('CODE', 32, 'IS_SPACE')
                self._si('F1', un_byte)
                # limpiar CN para el siguiente codigo (CODE se conserva)
                self._clear('CN')
                self._set('FLAG4', 1)
            self._clear('FLAG4')
            self._si('EST_C', completo)
            def no_completo():
                # si no hay prefijo o CN>=4 -> forzar emision del codigo
                self._menor('K4', 'CN', 'F1')
                self._igual_val('CN', 4, 'F2')
                self._or('F1', 'F2', 'F3')
                # CN >= 4
                def forzar():
                    self._cp('CODE_LEN', 'CN')
                    self._cp(byte_name, 'CODE')
                    self._clear('IS_SPACE')
                    self._clear('CN')
                    self._set('FLAG4', 1)
                    self._set(show_name, 1)
                self._si('F3', forzar)
                def espera():
                    self._clear(show_name)
                self._si_no('F3', espera)
            self._si_no('EST_C', no_completo)
        self._si_no('F1', cmap)
        # Para simple, show ya venia a 1; para cmap solo si FLAG4
        self._igual_val('CMAP_ACTIVA', 0, 'F1')
        def asegura_show_simple():
            self._set(show_name, 1)
        self._si('F1', asegura_show_simple)
        def asegura_show_cmap():
            self._igual_val('FLAG4', 1, 'F1')
            self._si('F1', lambda: self._set(show_name, 1))
        self._si_no('F1', asegura_show_cmap)

    # ------------------------------------------------------------------
    # parser de CMap embebido (stream ya abierto en FR_ST_*)
    # ------------------------------------------------------------------
    def _stream_byte(self, out_name):
        self.fr._leer_stream_byte(self._n('OFF'), self._n(out_name))

    def _cmap_leer_token(self):
        """Lee un identificador/nombre desde OFF a CS_NAMEBUF y calcula
        (CODE_LEN, ACC, ACC2).  No consume el delimitador final."""
        b = self.b
        self._set('CODE_LEN', 0); self._set('ACC', 0); self._set('ACC2', 0)
        self._set('FLAG', 1)
        def cuerpo():
            self._clear('FLAG')
            self._menor('OFF', 'LIM', 'F1')
            def dentro():
                self._stream_byte('T2')
                self._es_delim('T2', 'F2')
                def sigue():
                    self._menor('CODE_LEN', 31, 'F3')
                    def guarda():
                        self._cp('IDX', 'CODE_LEN')
                        self._cp('VAL', 'T2')
                        self._escribir_arena(CS_NAMEBUF, 'IDX', 'VAL')
                        b.clear(self._a('T3'))
                        b.copy(self._a('T2'), self._a('T3'), self._a('T0'))
                        b.copy(self._a('T3'), self._a('ACC'), self._a('T0'))
                        b.clear(self._a('T4'))
                        b.copy(self._a('ACC'), self._a('T4'), self._a('T0'))
                        for _ in range(8):
                            b.copy(self._a('ACC2'), self._a('T4'), self._a('T0'))
                        b.copy(self._a('T4'), self._a('ACC2'), self._a('T0'))
                        self._add('CODE_LEN', 1)
                    self._si('F3', guarda)
                    self._add('OFF', 1)
                    self._set('FLAG', 1)
                self._si_no('F2', sigue)
            self._si('F1', dentro)
        b.while_(self._a('FLAG'), cuerpo)
        self._clear('T3', 'T4', 'FLAG')

    def _cmap_parse_hex(self):
        b = self.b
        self._set('TV', 0); self._set('TN', 0); self._set('TNIB', 0)
        self._add('OFF', 1)  # tras '<'
        self._set('FLAG', 1)
        def cuerpo():
            self._clear('FLAG')
            self._menor('OFF', 'LIM', 'F1')
            def dentro():
                self._stream_byte('T2')
                self._igual_val('T2', 62, 'F2')  # '>'
                def cierra():
                    self._add('OFF', 1)
                self._si('F2', cierra)
                def no_cierra():
                    self._add('OFF', 1)
                    self._set('FLAG', 1)
                    self._hex_nibble('T2', 'T3', 'F4')
                    def guarda():
                        # TNIB alterna 0/1; TN = bytes acumulados (max 4)
                        self._igual_val('TNIB', 0, 'F1')
                        def abre():
                            self._set('TNIB', 1)
                            self._menor('TN', 4, 'F2')
                            def shl4():
                                for _ in range(4):
                                    self._cp('T6', 'TV')
                                    b.copy(self._a('T6'), self._a('TV'), self._a('T0'))
                                b.copy(self._a('T3'), self._a('TV'), self._a('T0'))
                            self._si('F2', shl4)
                        def cierra_nib():
                            self._set('TNIB', 0)
                            self._menor('TN', 4, 'F2')
                            def shl4():
                                for _ in range(4):
                                    self._cp('T6', 'TV')
                                    b.copy(self._a('T6'), self._a('TV'), self._a('T0'))
                                b.copy(self._a('T3'), self._a('TV'), self._a('T0'))
                                self._add('TN', 1)
                            self._si('F2', shl4)
                        self._si('F1', abre)
                        self._si_no('F1', cierra_nib)
                    self._si('F4', guarda)
                self._si_no('F2', no_cierra)
            self._si('F1', dentro)
        b.while_(self._a('FLAG'), cuerpo)
        # nibble alto suelto -> completar byte con 0
        self._igual_val('TNIB', 1, 'F1')
        def impar():
            self._menor('TN', 4, 'F2')
            def shl():
                for _ in range(4):
                    self._cp('T6', 'TV')
                    b.copy(self._a('T6'), self._a('TV'), self._a('T0'))
                self._add('TN', 1)
            self._si('F2', shl)
        self._si('F1', impar)
        self._clear('TNIB', 'T6', 'T7')
        # si TN>0, hay token HEX
        self._menor('K0', 'TN', 'F1')
        self._si('F1', self._cmap_token_hex)

    def _cmap_parse_int(self):
        b = self.b
        self._set('TV', 0); self._set('TNEG', 0)
        self._menor('OFF', 'LIM', 'F1')
        def dentro():
            self._stream_byte('T2')
            self._igual_val('T2', 45, 'F1')  # '-'
            def menos():
                self._set('TNEG', 1)
                self._add('OFF', 1)
            self._si('F1', menos)
            self._igual_val('T2', 43, 'F2')  # '+'
            def mas():
                self._add('OFF', 1)
            self._si('F2', mas)
            self._set('FLAG', 1)
            def digloop():
                self._clear('FLAG')
                self._menor('OFF', 'LIM', 'F1')
                def d():
                    self._stream_byte('T2')
                    self._set('T4', 47); self._menor('T4', 'T2', 'F2')
                    self._menor('T2', 'K58', 'F3')
                    self._and('F2', 'F3', 'F4')
                    def paso():
                        self._cp('T3', 'T2'); self._add('T3', -48)
                        self._cp('T6', 'TV')
                        self._clear('TV')
                        for _ in range(10):
                            b.copy(self._a('T6'), self._a('TV'), self._a('T0'))
                        b.copy(self._a('T3'), self._a('TV'), self._a('T0'))
                        self._add('OFF', 1)
                        self._set('FLAG', 1)
                    self._si('F4', paso)
                self._si('F1', d)
            b.while_(self._a('FLAG'), digloop)
            self._clear('FLAG')
        self._si('F1', dentro)
        self._cmap_token_int()

    def _cmap_token_hex(self):
        self._igual_val('TU_MODE', 1, 'F1')
        self._si('F1', self._tu_token_hex)
        self._si_no('F1', self._cmap_token_hex_cid)

    def _cmap_token_hex_cid(self):
        self._igual_val('SEC', 1, 'F1')
        def codespace():
            self._igual_val('TSTAGE', 0, 'F2')
            def primero():
                self._cp('ST1_V', 'TV'); self._cp('ST1_N', 'TN')
                self._set('TSTAGE', 1)
            def segundo():
                self._append_codespace_stream()
                self._set('TSTAGE', 0)
            self._si('F2', primero)
            self._si_no('F2', segundo)
        self._si('F1', codespace)
        self._igual_val('SEC', 3, 'F1')
        def cidchar():
            self._igual_val('TSTAGE', 0, 'F2')
            def primero():
                self._cp('ST1_V', 'TV'); self._cp('ST1_N', 'TN')
                self._set('TSTAGE', 1)
            self._si('F2', primero)
        self._si('F1', cidchar)
        self._igual_val('SEC', 2, 'F1')
        self._igual_val('SEC', 4, 'F2')
        self._or('F1', 'F2', 'F3')
        def rangos():
            self._igual_val('TSTAGE', 0, 'F4')
            def primero():
                self._cp('ST1_V', 'TV'); self._cp('ST1_N', 'TN')
                self._set('TSTAGE', 1)
            self._si('F4', primero)
            def segundo():
                self._igual_val('TSTAGE', 1, 'F4')
                def guarda():
                    self._cp('ST2_V', 'TV'); self._cp('ST2_N', 'TN')
                    self._set('TSTAGE', 2)
                self._si('F4', guarda)
            self._si_no('F4', segundo)
        self._si('F3', rangos)

    def _cmap_token_int(self):
        self._igual_val('TU_MODE', 1, 'F1')
        self._si('F1', lambda: None)
        self._si_no('F1', self._cmap_token_int_cid)

    def _cmap_token_int_cid(self):
        self._igual_val('WMODE_PEND', 1, 'F1')
        def wmode():
            self._set('VERTICAL', 0)
            self._igual_val('TV', 1, 'F2')
            self._si('F2', lambda: self._set('VERTICAL', 1))
            self._set('WMODE_SET', 1)
            self._clear('WMODE_PEND')
        self._si('F1', wmode)
        self._si_no('F1', lambda: self._cmap_token_int_resto())

    def _cmap_token_int_resto(self):
        self._igual_val('SEC', 2, 'F1')
        def cidrange():
            self._igual_val('TSTAGE', 2, 'F2')
            def app():
                self._append_cid_entrada(
                    CS_CIDR, 'NCIDR', MAX_CIDR, 5,
                    [(0, 'ST1_N'), (1, 'ST1_V'), (2, 'ST2_V'),
                     (3, 'TV'), (4, None)])
                self._clear('TSTAGE', 'ST1_N', 'ST2_N')
            self._si('F2', app)
        self._si('F1', cidrange)
        self._igual_val('SEC', 3, 'F1')
        def cidchar():
            self._igual_val('TSTAGE', 1, 'F2')
            def app():
                self._append_cid_entrada(
                    CS_CIDC, 'NCIDC', MAX_CIDC, 4,
                    [(0, 'ST1_N'), (1, 'ST1_V'), (2, 'TV'), (3, None)])
                self._clear('TSTAGE', 'ST1_N')
            self._si('F2', app)
        self._si('F1', cidchar)
        self._igual_val('SEC', 4, 'F1')
        def notdef():
            self._igual_val('TSTAGE', 2, 'F2')
            def app():
                self._append_cid_entrada(
                    CS_NOTDEF, 'NND', MAX_NOTDEF, 5,
                    [(0, 'ST1_N'), (1, 'ST1_V'), (2, 'ST2_V'),
                     (3, 'TV'), (4, None)])
                self._clear('TSTAGE', 'ST1_N', 'ST2_N')
            self._si('F2', app)
        self._si('F1', notdef)

    def _cmap_token_name(self):
        self._igual_val('TU_MODE', 1, 'F1')
        self._si('F1', lambda: None)
        self._si_no('F1', self._cmap_token_name_cid)

    def _cmap_token_name_cid(self):
        self._clear('ULT_NOMBRE', 'NMODO', 'NVERT', 'NIDENT', 'NCMID')
        self._buf_igual('WMode', 'F1')
        def es_wmode():
            self._set('WMODE_PEND', 1)
            self._set('ULT_NOMBRE', 1)
        self._si('F1', es_wmode)
        self._si_no('F1', self._cmap_clasificar_nombre)

    def _cmap_clasificar_nombre(self):
        for nombre in NOMBRES_CMAP_PREDEFINIDOS:
            self._buf_igual(nombre, 'F1')
            def pon(nombre=nombre):
                modo, vert = HASH_A_MODO_CMAP[hash_nombre(nombre)]
                self._set('NMODO', modo)
                self._set('NCMID', cmaps.NUMERO.get(nombre, 0))
                self._set('NVERT', 1 if vert else 0)
                self._set('NIDENT', 1 if modo == CM_IDENTIDAD else 0)
                self._set('ULT_NOMBRE', 2)
            self._si('F1', pon)
        # nombre desconocido con sufijo -V -> Identity-V
        self._igual_val('ULT_NOMBRE', 0, 'F1')
        def quizas_v():
            self._buf_sufijo('-V', 'F2')
            def v():
                self._set('NMODO', CM_IDENTIDAD)
                self._set('NVERT', 1)
                self._set('NIDENT', 1)
                self._set('ULT_NOMBRE', 2)
            self._si('F2', v)
        self._si('F1', quizas_v)

    def _aplicar_usecmap(self):
        self._igual_val('ULT_NOMBRE', 2, 'F1')
        def aplica():
            self._cp('BASE_MODE', 'NMODO')
            self._cp('CM_ID', 'NCMID')
            self._cp('CMAP_IDENT', 'NIDENT')
            self._igual_val('NVERT', 1, 'F2')
            self._igual_val('WMODE_SET', 0, 'F3')
            self._and('F2', 'F3', 'F4')
            def vert(): self._set('VERTICAL', 1)
            self._si('F4', vert)
            self._aplicar_base_runtime()
        self._si('F1', aplica)

    def _cmap_token_keyword(self):
        self._igual_val('TU_MODE', 1, 'F1')
        self._si('F1', self._tu_token_keyword)
        self._si_no('F1', self._cmap_token_keyword_cid)

    def _cmap_token_keyword_cid(self):
        for kw in ('begincodespacerange', 'endcodespacerange'):
            self._buf_igual(kw, 'F1')
            def f(kw=kw):
                self._set('SEC', 1 if kw.startswith('begin') else 0)
                self._set('TSTAGE', 0)
                self._clear('ST1_N', 'ST2_N')
            self._si('F1', f)
        for kw, sec in (('begincidrange', 2), ('endcidrange', 0),
                        ('begincidchar', 3), ('endcidchar', 0),
                        ('beginnotdefrange', 4), ('endnotdefrange', 0)):
            self._buf_igual(kw, 'F1')
            def f(sec=sec):
                self._set('SEC', sec)
                self._set('TSTAGE', 0)
                self._clear('ST1_N', 'ST2_N')
            self._si('F1', f)
        self._buf_igual('usecmap', 'F1')
        self._si('F1', self._aplicar_usecmap)

    def _tu_token_keyword(self):
        for kw, sec in (('beginbfchar', 5), ('endbfchar', 0),
                        ('beginbfrange', 6), ('endbfrange', 0)):
            self._buf_igual(kw, 'F1')
            def f(sec=sec):
                self._set('SEC', sec)
                self._clear('TU_SEC', 'ST1_N', 'ST2_N')
            self._si('F1', f)

    def _primer_utf16(self, tv_name, tn_name, out_name):
        """Primer codepoint UTF-16BE de un hex destino de ToUnicode."""
        self._cp(out_name, tv_name)
        self._set('T6', 2)
        self._menor('T6', tn_name, 'F1')
        def shift():
            self._igual_val(tn_name, 3, 'F2')
            def s8():
                self._shr(tv_name, 8, out_name)
            def s16():
                self._shr(tv_name, 16, out_name)
            self._si('F2', s8)
            self._si_no('F2', s16)
        self._si('F1', shift)

    def _append_uni(self, n_name, code_name, uni_name):
        self._menor('UNI_N', MAX_UNI, 'F1')
        def dentro():
            for off, src in ((0, n_name), (1, code_name),
                             (2, uni_name), (3, None)):
                self._cp('IDX', 'UNI_N'); self._mul_const('IDX', 4)
                self._add('IDX', off)
                if src is None:
                    self._clear('VAL')
                else:
                    self._cp('VAL', src)
                self._escribir_arena(CS_UNI, 'IDX', 'VAL')
            self._add('UNI_N', 1)
        self._si('F1', dentro)

    def _tu_corchete(self):
        """'[' tras <lo> <hi> abre la lista de destinos y ']' la cierra."""
        for ch, de, a in ((91, 2, 3), (93, 3, 0)):
            self._igual_val('T2', ch, 'F1')
            self._igual_val('TU_SEC', de, 'F2')
            self._and('F1', 'F2', 'F3')
            self._si('F3', lambda a=a: self._set('TU_SEC', a))

    def _tu_token_hex(self):
        self._igual_val('SEC', 5, 'F1')
        def bfchar():
            self._igual_val('TU_SEC', 0, 'F2')
            def src():
                self._cp('ST1_V', 'TV'); self._cp('ST1_N', 'TN')
                self._set('TU_SEC', 1)
            def dst():
                self._primer_utf16('TV', 'TN', 'UNI')
                self._append_uni('ST1_N', 'ST1_V', 'UNI')
                self._clear('TU_SEC')
            self._si('F2', src)
            self._si_no('F2', dst)
        self._si('F1', bfchar)
        self._igual_val('SEC', 6, 'F1')
        def bfrange():
            self._igual_val('TU_SEC', 0, 'F2')
            def lo():
                self._cp('ST1_V', 'TV'); self._cp('ST1_N', 'TN')
                self._set('TU_SEC', 1)
            def no_lo():
                self._igual_val('TU_SEC', 1, 'F3')
                def hi():
                    self._cp('ST2_V', 'TV'); self._cp('ST2_N', 'TN')
                    self._set('TU_SEC', 2)
                def rango():
                    # <lo> <hi> <destino>; vacío si hi < lo
                    self._cp('TU_CODE', 'ST1_V')
                    self._ge('ST2_V', 'ST1_V', 'FLAG2')
                    def bucle():
                        self._append_uni('ST1_N', 'TU_CODE', 'UNI')
                        self._add('UNI', 1)
                        self._menor('TU_CODE', 'ST2_V', 'F4')
                        self._menor('UNI_N', MAX_UNI, 'F2')
                        self._and('F4', 'F2', 'FLAG2')
                        self._add('TU_CODE', 1)
                    self.b.while_(self._a('FLAG2'), bucle)
                    self._clear('TU_SEC')
                def elemento():
                    # <lo> <hi> [<d0> <d1> ...]: un destino por código
                    self._ge('ST2_V', 'ST1_V', 'F4')
                    self._si('F4', lambda: self._append_uni(
                        'ST1_N', 'ST1_V', 'UNI'))
                    self._add('ST1_V', 1)
                def dst():
                    self._primer_utf16('TV', 'TN', 'UNI')
                    self._igual_val('TU_SEC', 3, 'F4')
                    self._si('F4', elemento)
                    self._si_no('F4', rango)
                self._si('F3', hi)
                self._si_no('F3', dst)
            self._si('F2', lo)
            self._si_no('F2', no_lo)
        self._si('F1', bfrange)

    def _parsear_tounicode_si_existe(self, obj_name='FR_OBJ'):
        self._clear('UNI_N', 'UNI', 'TU_SEC')
        self._scan_key(obj_name, b'/ToUnicode', None, 'POS', 'FOUND')
        def hay():
            self.pars.parsear_ref(self._n('POS'), self._n('ACC'),
                                  self._n('OK'))
            def ok():
                self.pars.resolver_objeto_off(
                    self._n('ACC'), self._n('POS2'), self._n('OK2'))
                def obj():
                    self.fr._abrir_fontfile(self._n('POS2'))
                    self._igual_val('FR_ST_OK', 1, 'F1')
                    def leido():
                        self._parsear_cmap_stream(True)
                    self._si('F1', leido)
                self._si('OK2', obj)
            self._si('OK', ok)

            def nombre():
                # /Identity-H: los códigos ya son Unicode
                self._saltar_ws('POS')
                self._leer_pdf('POS', 'T2')
                self._igual_val('T2', 47, 'F1')
                self._si('F1', lambda: self._set('CMAP_IDENT', 2))
            self._si_no('OK', nombre)
        self._si('FOUND', hay)

    def _buscar_unicode(self, code_name, len_name):
        self._clear('UNI')
        self._set('J', 0)
        self._set('FLAG2', 1)
        def bucle():
            self._clear('FLAG2')
            self._menor('J', 'UNI_N', 'F1')
            def dentro():
                self._cp('IDX', 'J'); self._mul_const('IDX', 4)
                self._leer_arena(CS_UNI, 'IDX', 'T6')
                self._igual('T6', len_name, 'F2')
                def mira():
                    self._cp('IDX', 'J'); self._mul_const('IDX', 4); self._add('IDX', 1)
                    self._leer_arena(CS_UNI, 'IDX', 'T6')
                    self._igual('T6', code_name, 'F3')
                    def hit():
                        self._cp('IDX', 'J'); self._mul_const('IDX', 4); self._add('IDX', 2)
                        self._leer_arena(CS_UNI, 'IDX', 'T6')
                        self._cp('UNI', 'T6')
                    self._si('F3', hit)
                self._si('F2', mira)
                self._add('J', 1); self._set('FLAG2', 1)
            self._si('F1', dentro)
        self.b.while_(self._a('FLAG2'), bucle)

    def _parsear_cmap_stream(self, tounicode=False):
        b = self.b
        if tounicode:
            self._set('TU_MODE', 1)
            self._clear('TU_SEC', 'ST1_N', 'ST2_N', 'SEC')
        else:
            # las tablas las vacía `seleccionar_type0`: se suman las del padre
            self._clear('SEC', 'TSTAGE',
                        'ST1_N', 'ST2_N', 'ST1_V', 'ST2_V', 'WMODE_SET',
                        'WMODE_PEND', 'ULT_NOMBRE', 'NMODO', 'NVERT', 'NIDENT')
        self._cp('LIM', 'FR_ST_LEN')

        self._set('OFF', 0)
        self._set('FLAG', 1)
        def bucle():
            self._clear('FLAG')
            self._menor('OFF', 'LIM', 'F1')
            def dentro():
                self._stream_byte('T2')
                # ws <= 32
                self._menor('T2', 33, 'F2')
                def ws():
                    self._add('OFF', 1); self._set('FLAG', 1)
                self._si('F2', ws)
                def no_ws():
                    self._igual_val('T2', 60, 'F1')  # '<'
                    def hex_():
                        self._cmap_parse_hex(); self._set('FLAG', 1)
                    self._si('F1', hex_)
                    def no_hex():
                        self._igual_val('T2', 47, 'F1')  # '/'
                        def nombre():
                            self._add('OFF', 1)
                            self._cmap_leer_token()
                            self._cmap_token_name()
                            self._set('FLAG', 1)
                        self._si('F1', nombre)
                        def no_nombre():
                            # digito / signo
                            self._set('T4', 47); self._menor('T4', 'T2', 'F1')
                            self._menor('T2', 'K58', 'F2')
                            self._and('F1', 'F2', 'F3')
                            self._igual_val('T2', 45, 'F1')
                            self._igual_val('T2', 43, 'F2')
                            self._or('F1', 'F2', 'F4')
                            self._or('F3', 'F4', 'F3')
                            def numero():
                                self._cmap_parse_int(); self._set('FLAG', 1)
                            self._si('F3', numero)
                            def no_num():
                                # letra A-Z / a-z -> keyword
                                self._set('T4', 64); self._menor('T4', 'T2', 'F1')
                                self._menor('T2', 91, 'F2')
                                self._and('F1', 'F2', 'F3')
                                self._set('T4', 96); self._menor('T4', 'T2', 'F1')
                                self._menor('T2', 123, 'F2')
                                self._and('F1', 'F2', 'F4')
                                self._or('F3', 'F4', 'F3')
                                def letra():
                                    self._cmap_leer_token()
                                    self._cmap_token_keyword()
                                    self._set('FLAG', 1)
                                self._si('F3', letra)
                                def otro():
                                    self._igual_val('T2', 37, 'F1')  # '%'
                                    def coment():
                                        self._add('OFF', 1)
                                        self._set('T5', 1)
                                        def cl():
                                            self._clear('T5')
                                            self._menor('OFF', 'LIM', 'F2')
                                            def cld():
                                                self._stream_byte('T3')
                                                self._igual_val('T3', 10, 'F3')
                                                self._igual_val('T3', 13, 'F4')
                                                self._or('F3', 'F4', 'FLAG2')
                                                def av():
                                                    self._add('OFF', 1)
                                                    self._set('T5', 1)
                                                self._si_no('FLAG2', av)
                                            self._si('F2', cld)
                                        b.while_(self._a('T5'), cl)
                                        self._set('FLAG', 1)
                                    self._si('F1', coment)
                                    def no_com():
                                        self._igual_val('T2', 40, 'F1')  # '('
                                        def literal():
                                            self._add('OFF', 1)
                                            self._set('T5', 1)
                                            def cl():
                                                self._clear('T5')
                                                self._menor('OFF', 'LIM', 'F2')
                                                def cld():
                                                    self._stream_byte('T3')
                                                    self._add('OFF', 1)
                                                    self._igual_val('T3', 41, 'F3')
                                                    def fin(): self._clear('T5')
                                                    self._si('F3', fin)
                                                    def nofin():
                                                        self._igual_val('T3', 92, 'F4')
                                                        def esc():
                                                            self._add('OFF', 1)
                                                        self._si('F4', esc)
                                                        self._set('T5', 1)
                                                    self._si_no('F3', nofin)
                                                self._si('F2', cld)
                                            b.while_(self._a('T5'), cl)
                                            self._set('FLAG', 1)
                                        self._si('F1', literal)
                                        def otro2():
                                            if tounicode:
                                                self._tu_corchete()
                                            self._add('OFF', 1)
                                            self._set('FLAG', 1)
                                        self._si_no('F1', otro2)
                                    self._si_no('F1', no_com)
                                self._si_no('F3', otro)
                            self._si_no('F3', no_num)
                        self._si_no('F1', no_nombre)
                    self._si_no('F1', no_hex)
                self._si_no('F2', no_ws)
            self._si('F1', dentro)
        b.while_(self._a('FLAG'), bucle)
        if tounicode:
            self._clear('TU_MODE', 'TU_SEC', 'ST1_N', 'ST2_N', 'SEC')
        self._clear('T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'FLAG')

    # ------------------------------------------------------------------
    # seleccion y mapeo Type0 + metricas /W /W2 /DW2
    # ------------------------------------------------------------------
    def _fallback_identity(self):
        self._set('BASE_MODE', CM_IDENTIDAD)
        self._set('CMAP_IDENT', 1)
        self._aplicar_base_runtime()

    def _cmaps_incrustados(self):
        """Los CMap de POS2: antes, los que hereda con /UseCMap, del más lejano al
        más cercano, y lo que diga cada uno se suma y manda sobre lo anterior."""
        b = self.b

        def sube():
            # UC_OBJ = el CMap del que hereda, si lo hay
            self._clear('UC_HAY')
            self._scan_key('UC_OBJ', b'/UseCMap', None, 'POS', 'FOUND')

            def hay():
                self._saltar_ws('POS')
                self.pars.parsear_ref(self._n('POS'), self._n('ACC'),
                                      self._n('OK'))
                self._si('OK', lambda: self.pars.resolver_objeto_off(
                    self._n('ACC'), self._n('UC_OBJ'), self._n('UC_HAY')))
            self._si('FOUND', hay)

        def otro():
            sube()

            def si():
                self._add('UC_N', 1)
                self._menor('UC_N', UC_MAX, 'UC_SIGUE')
            self._clear('UC_SIGUE')
            self._si('UC_HAY', si)
        self._cp('UC_HIJO', 'POS2')
        self._cp('UC_OBJ', 'POS2')
        self._set('UC_N', 0)
        self._set('UC_SIGUE', 1)
        b.while_(self._a('UC_SIGUE'), otro)
        self._add('UC_N', 1)
        self._set('UC_LEIDO', 0)

        def lee():
            self._add('UC_N', -1)
            self._cp('UC_OBJ', 'UC_HIJO')
            self._cp('UC_K', 'UC_N')
            b.while_(self._a('UC_K'), lambda: (sube(), self._add('UC_K', -1)))
            self.fr._abrir_fontfile(self._n('UC_OBJ'))
            self._igual_val('FR_ST_OK', 1, 'F1')

            def leido():
                self._parsear_cmap_stream()
                self._set('UC_LEIDO', 1)
            self._si('F1', leido)
        self._cp('UC_SIGUE', 'UC_N')
        b.while_(self._a('UC_SIGUE'), lambda: (
            lee(), self._cp('UC_SIGUE', 'UC_N')))
        # sin codespace: 2 bytes completos (o base ya por usecmap)
        self._igual_val('NRANGOS', 0, 'F1')
        self._si('F1', lambda: self._append_codespace_const(2, 0, 0xFFFF))
        self._igual_val('UC_LEIDO', 0, 'F1')
        self._si('F1', self._fallback_identity)

    def seleccionar_type0(self, obj_name='FR_OBJ'):
        self._set('ES_TYPE0', 1)
        self._set('CMAP_ACTIVA', 1)
        self._clear('NRANGOS', 'NCIDR', 'NCIDC', 'NND', 'W_N', 'W2_N',
                    'BASE_MODE', 'CMAP_IDENT', 'CM_ID', 'VERTICAL', 'WMODE_SET',
                    'WMODE_PEND', 'ULT_NOMBRE', 'DIF_N', 'GLYPH', 'CID',
                    'GID', 'MAPEO_OK', 'SEC', 'TSTAGE')
        self._set('DW', 1000)
        self._set('DW2_W', 1000); self._set('DW2_WS', 1)
        self._set('DW2_VX', 0); self._set('DW2_VXS', 0)
        self._set('DW2_VY', 880); self._set('DW2_VYS', 0)
        # /Encoding
        self._scan_key(obj_name, b'/Encoding', None, 'POS', 'FOUND')
        def hay_enc():
            self._saltar_ws('POS')
            self._leer_pdf('POS', 'T2')
            self._igual_val('T2', 47, 'F1')
            def nombre():
                self._add('POS', 1)
                self._leer_nombre('POS', 'OK')
                def ok():
                    self._clasificar_cmap_buf()
                    self._igual_val('FOUND', 1, 'F1')
                    def conocido():
                        self._aplicar_base_runtime()
                    self._si('F1', conocido)
                    def desconocido():
                        self._fallback_identity()
                        self._buf_sufijo('-V', 'F2')
                        def v():
                            self._set('VERTICAL', 1)
                        self._si('F2', v)
                    self._si_no('F1', desconocido)
                self._si('OK', ok)
            self._si('F1', nombre)
            def no_nombre():
                self._leer_pdf('POS', 'T2')
                self._set('T4', 47); self._menor('T4', 'T2', 'F1')  # digito?
                self._menor('T2', 58, 'F2')
                self._and('F1', 'F2', 'F3')
                def ref():
                    self.pars.parsear_ref(self._n('POS'), self._n('ACC'),
                                          self._n('OK'))
                    def hay():
                        self.pars.resolver_objeto_off(
                            self._n('ACC'), self._n('POS2'), self._n('OK2'))
                        def obj():
                            self._cmaps_incrustados()
                        self._si('OK2', obj)
                    self._si('OK', hay)
                self._si('F3', ref)
                def sin_ref():
                    self._fallback_identity()
                self._si_no('F3', sin_ref)
            self._si_no('F1', no_nombre)
        self._si('FOUND', hay_enc)
        self._si_no('FOUND', self._fallback_identity)
        if self.cm is not None:
            cmaps.emitir_carga(self.b, self.cm, self.cm.base, self._a('CM_ID'))
        # metricas del descendiente
        self._clear('W_N', 'W2_N')
        import fuentes_contornos_runtime as fcr
        fcr.olvida_anchos(self.b)
        self.fr._leer_dw(self._n('DESC_OBJ'))
        self._cp('DW', 'FR_DW')
        self._parsear_DW2('DESC_OBJ')
        self._parsear_W('DESC_OBJ', False)
        self._parsear_W('DESC_OBJ', True)
        # /MissingWidth en el descriptor (o en el propio descendiente)
        self._clear('MISSING')
        self._scan_key('FR_DESC', b'/MissingWidth', None, 'POS',
                       'FOUND')
        def hay_miss():
            self._saltar_ws('POS')
            self._parsear_num_milli('POS', 'ACC')
            self._menor('K0', 'OK', 'F1')
            self._si('F1', lambda: self._cp('MISSING', 'ACC'))
        self._si('FOUND', hay_miss)
        # /CIDToGIDMap: 1 = Identity; 2 = stream (interfaz para task_fonts)
        self._scan_key('DESC_OBJ', b'/CIDToGIDMap', None, 'POS',
                       'FOUND')
        def hay_map():
            self._saltar_ws('POS')
            self._leer_pdf('POS', 'T2')
            self._igual_val('T2', 47, 'F1')
            def idn():
                self._set('GID', 1)
            self._si('F1', idn)
            def stream():
                self._set('GID', 2)
                self._set('NDEF_TMP', 1)
            self._si_no('F1', stream)
        self._si('FOUND', hay_map)
        self._clear('GID', 'NDEF_TMP') if False else None
        # GID=1/2 era solo marca temporal; el GID del glifo se calcula al mapear
        # (se guarda en NDEF_TMP: 1 identity, 2 stream)
        self._parsear_tounicode_si_existe('FR_OBJ')
        self._clear('T2', 'T3', 'T4')
        self._set('MAPEO_OK', 0)
        self.reiniciar_codigo()

    def seleccionar_type0_cidmap_marca(self):
        pass

    def mapear_codigo_type0(self, code_name='TX_STR_BYTE'):
        self._decodificar_cid()
        self._cp('GLYPH', 'CID')
        self._cp('GID', 'CID')
        self._buscar_unicode('CODE', 'CODE_LEN')
        # si habia /CIDToGIDMap stream, se expone NDEF_TMP=2 (GID=Cid provisional)
        self._set('MAPEO_OK', 1)

    def mapear_codigo(self, code_name='TX_STR_BYTE'):
        self._igual_val('CMAP_ACTIVA', 0, 'F1')
        def simple():
            self.mapear_codigo_simple(code_name)
        def cmap():
            self.mapear_codigo_type0(code_name)
        self._si('F1', simple)
        self._si_no('F1', cmap)

    def _buscar_w(self, cid_name):
        import fuentes_bf
        import fuentes_contornos_runtime as fcr
        self._cp('WMAG', 'DW')
        self._clear('WSGN')
        self._ult = None
        L = fcr.disposicion()
        e = fuentes_bf._Ops(self.b, L)
        fcr.lee_ancho(self.b, self._a(cid_name), L['WA_A'], L['WA_N'])

        def suyo():
            for x in range(140, 147):
                e.clear(L['H%d' % x])
            e.set(L['WA_F'], 1000)
            e.clear(self._a('WMAG'))
            fcr.indice.div_u(self.b, L['H147'], L['WA_A'], L['WA_F'],
                             self._a('WMAG'),
                             [L['H%d' % x] for x in range(140, 147)])
        e.if_nonzero(L['WA_N'], suyo)

    def _buscar_w2(self, cid_name):
        self._cp('W1Y_TM', 'DW2_W'); self._cp('W1Y_TS', 'DW2_WS')
        # sin /W2, vx es la mitad del ancho horizontal
        self._set('VX_TM', 0); self._set('VX_TS', 0)
        self._cp('T7', 'WMAG')
        def mitad():
            self._add('T7', -1)
            self._menor('K0', 'T7', 'F1')
            self._si('F1', lambda: self._add('T7', -1))
            self._add('VX_TM', 1)
        self.b.while_(self._a('T7'), mitad)
        self._cp('VY_TM', 'DW2_VY'); self._cp('VY_TS', 'DW2_VYS')
        self._set('J', 0)
        self._set('FLAG2', 1)
        def bucle():
            self._clear('FLAG2')
            self._menor('J', 'W2_N', 'F1')
            def dentro():
                self._cp('IDX', 'J'); self._mul_const('IDX', 8)
                self._leer_arena(CS_W2, 'IDX', 'W_LO')
                self._cp('IDX', 'J'); self._mul_const('IDX', 8); self._add('IDX', 1)
                self._leer_arena(CS_W2, 'IDX', 'W_HI')
                self._ge(cid_name, 'W_LO', 'F2')
                self._cp('T5', 'W_HI'); self._add('T5', 1)
                self._menor(cid_name, 'T5', 'F3')
                self._and('F2', 'F3', 'F4')
                def hit():
                    for off, mag, sgn in (
                            (2, 'W1Y_TM', 'W1Y_TS'),
                            (4, 'VX_TM', 'VX_TS'),
                            (6, 'VY_TM', 'VY_TS')):
                        self._cp('IDX', 'J'); self._mul_const('IDX', 8)
                        self._add('IDX', off)
                        self._leer_arena(CS_W2, 'IDX', mag)
                        self._cp('IDX', 'J'); self._mul_const('IDX', 8)
                        self._add('IDX', off + 1)
                        self._leer_arena(CS_W2, 'IDX', sgn)
                self._si('F4', hit)
                self._add('J', 1); self._set('FLAG2', 1)
            self._si('F1', dentro)
        self.b.while_(self._a('FLAG2'), bucle)

    def ancho_type0(self, tx_w0_s, tx_w0_m, code_addr):
        self._igual_val('MAPEO_OK', 1, 'F1')
        def con():
            self._cp('WCID', 'CID')
        def sin():
            self._cp('WCID', code_addr)
        self._si('F1', con)
        self._si_no('F1', sin)
        self._buscar_w('WCID')
        self._q88_desde_milli('WSGN', 'WMAG', tx_w0_s, tx_w0_m)
        self._clear('W1Y_S', 'W1Y_M', 'VX_S', 'VX_M', 'VY_S', 'VY_M')
        def vertical():
            self._buscar_w2('WCID')
            self._q88_desde_milli('W1Y_TS', 'W1Y_TM', 'W1Y_S', 'W1Y_M')
            self._q88_desde_milli('VX_TS', 'VX_TM', 'VX_S', 'VX_M')
            self._q88_desde_milli('VY_TS', 'VY_TM', 'VY_S', 'VY_M')
        self._igual_val('VERTICAL', 1, 'F1')
        self._si('F1', vertical)
        # NO_DRAW: ancho 0 o codigo simple 0/32
        self._clear('FR_NO_DRAW')
        self._menor('K0', 'WMAG', 'F1')
        def marca():
            self._set('FR_NO_DRAW', 1)
        self._si_no('F1', marca)
        self._cp('W_HI', code_addr)
        self._igual_val('CODE_LEN', 1, 'F1')
        def un():
            self._igual_val('W_HI', 0, 'F2')
            self._igual_val('W_HI', 32, 'F3')
            self._or('F2', 'F3', 'F4')
            self._si('F4', marca)
        self._si('F1', un)

    def ancho_simple(self, tx_w0_s, tx_w0_m, code_name='TX_STR_BYTE'):
        self._cp('W_LO', code_name)
        code_name = 'W_LO'
        self._set('WSGN', 0)
        self._clear('WMAG')
        self._igual_val('METRICA', 0, 'F1')
        def sin_tabla():
            self._cp('WMAG', 'MISSING')
        self._si('F1', sin_tabla)
        def con_tabla():
            # si code < FIRST o code > LAST -> MISSING
            self._menor(code_name, 'FIRST', 'F1')
            self._menor('LAST', code_name, 'F2')
            self._or('F1', 'F2', 'F3')
            def fuera():
                self._cp('WMAG', 'MISSING')
            self._si('F3', fuera)
            def dentro():
                self._cp('IDX', code_name)
                self._leer_arena(TABLAS_LOG, 'IDX', 'WMAG')
            self._si_no('F3', dentro)
        self._si_no('F1', con_tabla)
        self._q88_desde_milli('WSGN', 'WMAG', tx_w0_s, tx_w0_m)
        self._clear('FR_NO_DRAW')
        self._menor('K0', 'WMAG', 'F1')
        def marca(): self._set('FR_NO_DRAW', 1)
        self._si_no('F1', marca)
        self._igual_val(code_name, 0, 'F1')
        self._igual_val(code_name, 32, 'F2')
        self._or('F1', 'F2', 'F3')
        self._si('F3', marca)
        self._clear('W1Y_S', 'W1Y_M', 'VX_S', 'VX_M', 'VY_S', 'VY_M')
