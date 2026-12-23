"""Subsistema de texto portable y helpers de Brainfuck para el lector.

Este módulo reúne dos capas que comparten la misma semántica:

1. **Modelo de referencia en Python** (sin dependencias): matrices afines,
   estado de texto PDF, operadores `BT/ET`, `Tf`, `Td/TD`, `Tm`, `T*`, `TL`,
   `Tc`, `Tw`, `Tz`, `Ts`, `Tr`, `Tj`, `TJ`, `'`, `"`, `q/Q`, decodificación
   de cadenas (literales con escapes/octales/paréntesis anidados y
   hexadecimales), anchos de las 14 fuentes estándar (tabla AFM Helvetica
   para ASCII; interfaz para `/Widths`, `/W`/`/DW` y fuentes embebidas) y
   pintado de glifos 8x8 sobre un framebuffer RGB. Sirve para probar y
   documentar el comportamiento sin reconstruir el lector.

2. **Helpers de Brainfuck** que emiten código con `bfasm.BF`:
   - `pintar_glifo_fb`: blit de un glifo 8x8 escalado (ancho y alto por
     celda independientes) sobre el framebuffer lineal de la arena, con
     recorte a página, usando el marco dinámico O(1) de `inflate.py`
     (`leer_dinamico`/`escribir_dinamico`) y celdas de estado de arena.
   - `leer_celda` / `escribir_celda`: acceso indexado a una matriz de la
     arena (framebuffer, paleta o buffer de cadenas).
   - Utilidades SWAR para máscaras de cobertura de 4 bits (documentadas y
     probadas en Python; el blit BF del lector usa bitmap 8x8 binario).

Límites deliberados de esta pasada (documentados también en README.md):
  - Las métricas de las 14 fuentes estándar, codificaciones (Standard,
    WinAnsi, MacRoman, MacExpert, Symbol, ZapfDingbats), `/Differences`
    (AGL, uniXXXX, uXXXX, ligaduras), `/Widths`/`/MissingWidth`,
    `/FontMatrix` de Type3, sustitución por familia y `/ToUnicode` están en
    `fuentes_estandar.py`; `Fuente` los usa en el modelo Python y
    `fuentes_runtime.py` los consulta en runtime BF (los glifos no
    embebidos siguen siendo el bitmap 8x8 de respaldo).
  - El blit BF es exacto para matrices de texto con ejes alineados
    (traslación, escala, y giros de 90 grados aproximados por la caja
    envolvente); el modelo Python soporta la matriz afín completa.
  - `CacheGlifos` (y su alias `CacheGlifosPersistente`) es una caché LRU
    persistente entre páginas por `(fuente, gid, ppem, subx, suby, flags)`
    con cuantización 1/16 px y 1/4 px, tope de bytes e invalidación por
    fuente; la crea `lector.crear_caches_persistentes` y sobrevive al cambio
    de página/zoom.  El camino BF de texto sigue usando el bitmap 8x8
    estático y el blit por página; la caché de máscaras de cobertura 4 bits
    y el texto subpíxel por área son el modelo de referencia.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import math
import struct

import fuentes
import fuentes_estandar as _fe
import inflate


# ---------------------------------------------------------------------------
# 1. Matrices afines [a b c d e f] con la convención de fila de PDF:
#    x' = a*x + c*y + e ; y' = b*x + d*y + f.
# ---------------------------------------------------------------------------

IDENTIDAD = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mul_afin(A, B):
    """Devuelve A*B (aplicar A y luego B), como `cm` de PDF."""
    a, b, c, d, e, f = A
    a2, b2, c2, d2, e2, f2 = B
    return (
        a * a2 + b * c2,
        a * b2 + b * d2,
        c * a2 + d * c2,
        c * b2 + d * d2,
        e * a2 + f * c2 + e2,
        e * b2 + f * d2 + f2,
    )


def traslacion(tx, ty):
    return (1.0, 0.0, 0.0, 1.0, tx, ty)


def escalado(sx, sy=None):
    if sy is None:
        sy = sx
    return (sx, 0.0, 0.0, sy, 0.0, 0.0)


def aplicar(M, x, y):
    a, b, c, d, e, f = M
    return a * x + c * y + e, b * x + d * y + f


# ---------------------------------------------------------------------------
# 2. Métricas de fuentes estándar y fuentes PDF.
# ---------------------------------------------------------------------------

# Anchuras AFM de Helvetica (milésimas de em) para ASCII imprimible 32..126.
# Fuente: métricas AFM de Adobe Core 14 (ISO 32000-1). El código 32 es el espacio.
ANCHOS_HELVETICA = {
    32: 278, 33: 278, 34: 355, 35: 556, 36: 556, 37: 889, 38: 667, 39: 191,
    40: 333, 41: 333, 42: 389, 43: 584, 44: 278, 45: 333, 46: 278, 47: 278,
    48: 556, 49: 556, 50: 556, 51: 556, 52: 556, 53: 556, 54: 556, 55: 556,
    56: 556, 57: 556, 58: 278, 59: 278, 60: 584, 61: 584, 62: 584, 63: 556,
    64: 1015, 65: 667, 66: 667, 67: 722, 68: 722, 69: 667, 70: 611, 71: 778,
    72: 722, 73: 278, 74: 500, 75: 667, 76: 556, 77: 833, 78: 722, 79: 778,
    80: 667, 81: 778, 82: 722, 83: 667, 84: 611, 85: 722, 86: 667, 87: 944,
    88: 667, 89: 667, 90: 611, 91: 278, 92: 278, 93: 278, 94: 469, 95: 556,
    96: 333, 97: 556, 98: 556, 99: 500, 100: 556, 101: 556, 102: 278,
    103: 556, 104: 556, 105: 222, 106: 222, 107: 500, 108: 222, 109: 833,
    110: 556, 111: 556, 112: 556, 113: 556, 114: 333, 115: 500, 116: 278,
    117: 556, 118: 500, 119: 722, 120: 500, 121: 500, 122: 500, 123: 334,
    124: 260, 125: 334, 126: 584,
}

# Alfabeto latino-1 (WinAnsi) básico para códigos 160..255 de Helvetica.
# Sólo se cubren las letras acentuadas más comunes; el resto cae a 556.
_ANCHOS_LATIN1 = {
    160: 278, 161: 333, 162: 556, 163: 556, 164: 556, 165: 556, 166: 260,
    167: 556, 168: 333, 169: 737, 170: 370, 171: 556, 172: 584, 173: 333,
    174: 737, 175: 333, 176: 400, 177: 584, 178: 333, 179: 333, 180: 333,
    181: 556, 182: 537, 183: 278, 184: 333, 185: 333, 186: 365, 187: 556,
    188: 834, 189: 834, 190: 834, 191: 611,
    192: 667, 193: 667, 194: 667, 195: 667, 196: 667, 197: 667, 198: 1000,
    199: 722, 200: 667, 201: 667, 202: 667, 203: 667, 204: 278, 205: 278,
    206: 278, 207: 278, 208: 722, 209: 722, 210: 778, 211: 778, 212: 778,
    213: 778, 214: 778, 215: 584, 216: 778, 217: 722, 218: 722, 219: 722,
    220: 722, 221: 667, 222: 667, 223: 611, 224: 556, 225: 556, 226: 556,
    227: 556, 228: 556, 229: 556, 230: 889, 231: 500, 232: 556, 233: 556,
    234: 556, 235: 556, 236: 278, 237: 278, 238: 278, 239: 278, 240: 556,
    241: 556, 242: 556, 243: 556, 244: 556, 245: 556, 246: 556, 247: 584,
    248: 611, 249: 556, 250: 556, 251: 556, 252: 556, 253: 556, 254: 556,
    255: 556,
}


def tabla_anchos_estandar(nombre, encoding=None, differences=None):
    """Tupla de 256 anchos AFM (milésimas de em) de una fuente estándar.

    Usa las métricas completas de `fuentes_estandar` (las 14 fuentes) y la
    codificación pedida (`/Encoding`, `/Differences`); sin `encoding` usa la
    codificación propia de la fuente (StandardEncoding para Courier,
    Helvetica y Times; SymbolSetEncoding/ZapfDingbatsEncoding para Symbol y
    ZapfDingbats).
    """
    return _fe.tabla_anchos_estandar(nombre or 'Helvetica', encoding,
                                     differences)


def ancho_bf(codigo):
    """Avance Helvetica en coma fija 8.8 (0..256) para el lector BF."""
    if 32 <= codigo <= 126:
        return (ANCHOS_HELVETICA[codigo] * 256 + 500) // 1000
    if codigo == 32:
        return (278 * 256 + 500) // 1000
    return (556 * 256 + 500) // 1000


def ancho_estandar(codigo, nombre=None, encoding=None, differences=None):
    """Ancho AFM (milésimas de em) de un código simple."""
    return _fe.ancho_estandar(codigo, nombre or 'Helvetica', encoding,
                              differences)


@dataclass
class Fuente:
    """Fuente PDF de cara al modelo de texto.

    Para fuentes simples `anchos` es una tupla/lista de 256 enteros (milésimas
    de em) o None para usar la tabla estándar de `basefont`. Para fuentes CID
    (`tipo='cid'`, p. ej. Type0 Identity-H) `anchos_cid` puede ser una función
    `cid -> ancho` o un diccionario; `dw` es el ancho por defecto (1000).
    `glifo(codigo)` devuelve las 8 filas 8x8: en esta pasada las fuentes
    embebidas usan la sustitución 8x8 de `fuentes.py`; el contorno escalable
    (TrueType `glyf`, CFF Type2) entra por `proveedor_glifo(codigo)`.
    """
    nombre: str = 'F1'
    basefont: str = 'Helvetica'
    tipo: str = 'simple'
    primeros: int = 0
    widths: list | None = None
    missing_width: int = 0
    dw: int = 1000
    anchos_cid: object | None = None
    proveedor_glifo: object | None = None
    tamano_bytes: int = 1
    encoding: object | None = None
    differences: object | None = None
    to_unicode: object | None = None
    font_matrix: object | None = None

    def _enc(self):
        if isinstance(self.encoding, _fe.EncodingSimple):
            enc = self.encoding
        else:
            canon = _fe.resolver_estandar(self.basefont)
            enc = _fe.EncodingSimple(
                nombre=self.encoding or _fe.METRICAS[canon]['encoding'])
        if self.differences:
            enc = _fe.EncodingSimple(nombre=enc.base, nombres=enc.mapa,
                                     diferencias=self.differences)
        return enc

    def ancho(self, codigo):
        if self.tipo == 'cid':
            if callable(self.anchos_cid):
                w = self.anchos_cid(codigo)
            elif isinstance(self.anchos_cid, dict):
                w = self.anchos_cid.get(codigo)
            else:
                w = None
            return self.dw if w is None else w
        if self.widths is not None:
            i = codigo - self.primeros
            if 0 <= i < len(self.widths) and self.widths[i] is not None:
                return self.widths[i]
            if self.widths and self.missing_width:
                return self.missing_width
            # Compatibilidad histórica: sin MissingWidth explícito se cae a
            # las métricas estándar del código (el test clásico lo espera).
            return ancho_estandar(codigo, self.basefont, self.encoding,
                                  self.differences)
        return ancho_estandar(codigo, self.basefont, self.encoding,
                              self.differences)

    def decodificar(self, datos):
        """Convierte bytes de una cadena PDF en códigos de glifo.

        Simple: un byte = un código (0..255). CID Identity-H/V: dos bytes
        big-endian = un CID.  `/Encoding` y `/Differences` se usan en
        `glifo`/`texto_unicode`/`ancho`; el código de glifo sigue siendo el
        byte de la cadena.
        """
        if self.tipo == 'cid':
            return [(datos[i] << 8) | datos[i + 1]
                    for i in range(0, len(datos) - 1, 2)]
        return list(datos)

    def texto_unicode(self, datos):
        """Texto Unicode de una cadena usando `/ToUnicode` o `/Encoding`."""
        if self.to_unicode is not None:
            tu = self.to_unicode
            if hasattr(tu, 'decodificar'):
                return tu.decodificar(datos)
            if hasattr(tu, 'texto'):
                out = []
                if self.tipo == 'cid':
                    for i in range(0, len(datos) - 1, 2):
                        c = (datos[i] << 8) | datos[i + 1]
                        out.append(tu.texto(c, 2) or '')
                else:
                    for b in datos:
                        out.append(tu.texto(b, 1) or '')
                return ''.join(out)
            if isinstance(tu, dict):
                if self.tipo == 'cid':
                    return ''.join(tu.get((datos[i] << 8) | datos[i + 1], '')
                                   for i in range(0, len(datos) - 1, 2))
                return ''.join(tu.get(b, '') for b in datos)
        enc = self._enc()
        if self.tipo == 'cid':
            return ''.join(chr((datos[i] << 8) | datos[i + 1])
                           for i in range(0, len(datos) - 1, 2))
        return ''.join(enc.a_unicode(b) or '' for b in datos)

    def nombre_glifo(self, codigo):
        enc = self._enc()
        return enc.nombre(int(codigo) & 0xFF)

    def glifo(self, codigo):
        if self.proveedor_glifo is not None:
            filas = self.proveedor_glifo(codigo)
            if filas is not None:
                return filas
        enc = self._enc()
        nombre = enc.nombre(int(codigo) & 0xFF)
        if nombre is not None:
            gid = _fe.GID.get(nombre, 0)
            ascii_code = _fe.GID_ASCII[gid] if gid else 0
            if 32 <= ascii_code <= 126:
                return fuentes.filas(ascii_code)
            return fuentes.VACIO
        return fuentes.filas(codigo)


def fuentes_estandar():
    """Diccionario con las 14 fuentes estándar (nombres y alias habituales)."""
    nombres = (
        'Courier', 'Courier-Bold', 'Courier-Oblique', 'Courier-BoldOblique',
        'Helvetica', 'Helvetica-Bold', 'Helvetica-Oblique',
        'Helvetica-BoldOblique', 'Times-Roman', 'Times-Bold', 'Times-Italic',
        'Times-BoldItalic', 'Symbol', 'ZapfDingbats', 'Arial', 'ArialMT',
    )
    return {n: Fuente(nombre=n, basefont=n) for n in nombres}


def anchos_desde_widths(widths, first_char=0, missing=0):
    """Interfaz `/Widths`, `/FirstChar`, `/LastChar`, `/MissingWidth`."""
    return {
        'first': int(first_char),
        'widths': [int(w) for w in widths],
        'missing': int(missing),
    }


def anchos_desde_W(W, DW=1000):
    """Interfaz `/W` `/DW` de fuentes CID -> función cid -> ancho.

    `W` es la lista de PDF tal cual: `[c [w1 w2 ...] c1 c2 w ...]`.
    """
    tabla = {}
    i = 0
    while i < len(W):
        c = int(W[i])
        if i + 1 < len(W) and isinstance(W[i + 1], (list, tuple)):
            for j, w in enumerate(W[i + 1]):
                tabla[c + j] = int(w)
            i += 2
        else:
            c2 = int(W[i + 1])
            w = int(W[i + 2])
            for k in range(c, c2 + 1):
                tabla[k] = w
            i += 3

    def consulta(cid):
        return tabla.get(cid, DW)
    return consulta


# ---------------------------------------------------------------------------
# 3. Cadenas PDF: literales con escapes/octales/paréntesis y hexadecimales.
# ---------------------------------------------------------------------------

_ESCAPES = {
    ord('n'): 10, ord('r'): 13, ord('t'): 9, ord('b'): 8, ord('f'): 12,
    ord('('): 40, ord(')'): 41, ord('\\'): 92,
}


def decodificar_literal(datos, pos=0):
    """Decodifica una cadena literal `( ... )` desde `datos[pos]` (tras `(`).

    Devuelve `(bytes, siguiente_pos)`; reconoce escapados, octales de 1..3
    cifras, continuaciones de línea y paréntesis anidados.
    """
    salida = bytearray()
    nivel = 1
    i = pos
    n = len(datos)
    while i < n and nivel:
        c = datos[i]
        i += 1
        if c == 92:  # barra
            if i >= n:
                break
            c2 = datos[i]
            i += 1
            if c2 in _ESCAPES:
                salida.append(_ESCAPES[c2])
            elif 48 <= c2 <= 55:
                val = c2 - 48
                for _ in range(2):
                    if i < n and 48 <= datos[i] <= 55:
                        val = val * 8 + (datos[i] - 48)
                        i += 1
                    else:
                        break
                salida.append(val & 0xFF)
            elif c2 == 13:
                if i < n and datos[i] == 10:
                    i += 1
            elif c2 == 10:
                pass
            else:
                salida.append(c2)
        elif c == 40:
            nivel += 1
            salida.append(40)
        elif c == 41:
            nivel -= 1
            if nivel:
                salida.append(41)
        else:
            salida.append(c)
    return bytes(salida), i


def decodificar_hex(datos):
    """Decodifica una cadena hexadecimal `<...>` (sin los delimitadores)."""
    digitos = []
    for c in datos:
        if 48 <= c <= 57:
            digitos.append(c - 48)
        elif 65 <= c <= 70:
            digitos.append(c - 55)
        elif 97 <= c <= 102:
            digitos.append(c - 87)
    if len(digitos) % 2:
        digitos.append(0)
    return bytes((digitos[i] << 4) | digitos[i + 1]
                 for i in range(0, len(digitos), 2))


# ---------------------------------------------------------------------------
# 4. Estado de texto PDF completo (modelo de referencia).
# ---------------------------------------------------------------------------

def _redondear(v):
    return int(math.floor(v + 0.5)) if v >= 0 else -int(math.floor(-v + 0.5))


@dataclass
class EstadoGrafico:
    ctm: tuple = IDENTIDAD
    color_relleno: tuple = (0, 0, 0)
    color_trazo: tuple = (0, 0, 0)
    grosor: float = 1.0
    # Parámetros del estado de texto (los guarda q/Q):
    fuente: Fuente = field(default_factory=Fuente)
    fs: float = 0.0
    tc: float = 0.0
    tw: float = 0.0
    th: float = 1.0
    tl: float = 0.0
    tr: int = 0
    ts: float = 0.0


@dataclass
class EstadoTexto:
    """Máquina de estado de texto; `pintar` es un callback opcional.

    `pintar(estado, fuente, codigo, trm_celdas, color)` recibe la matriz de
    dispositivo de la celda unidad del glifo 8x8 en píxeles de pantalla:
    `M = [fs*th/10, 0, 0, fs/10, 0, ts] * Tm * CTM * S`, donde `S` lleva de
    puntos de página a píxeles con el eje Y invertido.
    """
    ancho_px: int = 1000
    alto_px: int = 1000
    ancho_pt: float = 100.0
    alto_pt: float = 100.0
    gs: EstadoGrafico = field(default_factory=EstadoGrafico)
    pila: list = field(default_factory=list)
    tm: tuple = IDENTIDAD
    tlm: tuple = IDENTIDAD
    en_texto: bool = False
    pintar: object | None = None

    def matriz_pantalla(self):
        sx = self.ancho_px / self.ancho_pt
        sy = self.alto_px / self.alto_pt
        S = (sx, 0.0, 0.0, -sy, 0.0, float(self.alto_px))
        return mul_afin(self.gs.ctm, S)

    def trm(self):
        """Matriz que lleva celdas de glifo (u derecha, w arriba) a pantalla."""
        g = self.gs
        floc = (g.fs * g.th / 10.0, 0.0, 0.0, g.fs / 10.0, 0.0, g.ts)
        return mul_afin(mul_afin(floc, self.tm), self.matriz_pantalla())

    # --- operadores gráficos que afectan al texto -------------------------
    def q(self):
        self.pila.append(replace(self.gs))

    def Q(self):
        if self.pila:
            self.gs = self.pila.pop()

    def cm(self, a, b, c, d, e, f):
        self.gs.ctm = mul_afin((a, b, c, d, e, f), self.gs.ctm)

    def rg(self, r, g, bl):
        self.gs.color_relleno = (_canal(r), _canal(g), _canal(bl))

    def g(self, gris):
        v = _canal(gris)
        self.gs.color_relleno = (v, v, v)

    # --- operadores de texto ----------------------------------------------
    def BT(self):
        self.tm = IDENTIDAD
        self.tlm = IDENTIDAD
        self.en_texto = True

    def ET(self):
        self.en_texto = False

    def Tf(self, fuente, tam):
        self.gs.fuente = fuente
        self.gs.fs = float(tam)

    def Tc(self, v):
        self.gs.tc = float(v)

    def Tw(self, v):
        self.gs.tw = float(v)

    def Tz(self, v):
        self.gs.th = float(v) / 100.0

    def TL(self, v):
        self.gs.tl = float(v)

    def Ts(self, v):
        self.gs.ts = float(v)

    def Tr(self, v):
        self.gs.tr = int(v)

    def Td(self, tx, ty):
        self.tlm = mul_afin(traslacion(tx, ty), self.tlm)
        self.tm = self.tlm

    def TD(self, tx, ty):
        self.gs.tl = -float(ty)
        self.Td(tx, ty)

    def Tm(self, a, b, c, d, e, f):
        self.tm = self.tlm = (float(a), float(b), float(c),
                              float(d), float(e), float(f))

    def Tstar(self):
        self.Td(0.0, -self.gs.tl)

    def _avanzar_tx(self, tx):
        # Tm = T(0,0,tx,0) * Tm
        self.tm = mul_afin(traslacion(tx, 0.0), self.tm)

    def avanzar(self, w0, codigo, kerning=0.0):
        g = self.gs
        es_espacio = (codigo == 32 and g.fuente.tipo != 'cid')
        tw = g.tw if es_espacio else 0.0
        tx = ((w0 / 1000.0 - kerning / 1000.0) * g.fs + g.tc + tw) * g.th
        self._avanzar_tx(tx)

    def mostrar(self, codigos):
        g = self.gs
        for codigo in codigos:
            # Tr 3 = invisible; Tr 7 = solo recorte (no pinta en el modelo).
            if g.tr not in (3, 7) and g.fs != 0:
                if self.pintar is not None:
                    self.pintar(self, g.fuente, codigo, self.trm(),
                                g.color_relleno)
            self.avanzar(g.fuente.ancho(codigo), codigo)

    def Tj(self, datos):
        self.mostrar(self.gs.fuente.decodificar(datos))

    def TJ(self, elementos):
        """`elementos`: lista de bytes (cadenas) y números (ajustes)."""
        for el in elementos:
            if isinstance(el, (bytes, bytearray)):
                self.mostrar(self.gs.fuente.decodificar(el))
            else:
                # número: desplaza -(adj/1000)*fs*th (antes del siguiente)
                self._avanzar_tx((-float(el) / 1000.0) * self.gs.fs
                                 * self.gs.th)

    def comilla(self, datos):
        self.Tstar()
        self.Tj(datos)

    def comilla_doble(self, aw, ac, datos):
        self.gs.tw = float(aw)
        self.gs.tc = float(ac)
        self.comilla(datos)


def _canal(v):
    v = float(v)
    if v <= 0:
        return 0
    if v >= 1:
        return 255
    return int(math.floor(v * 255.0 + 0.5))


# ---------------------------------------------------------------------------
# 5. Framebuffer de referencia y blit de glifos 8x8 (RGB + cobertura).
# ---------------------------------------------------------------------------

def pintar_glifo_rect(buf, w, h, codigo, x0, y0, cw, ch, rgb):
    """Pinta un glifo 8x8 escalado (cw x ch por celda) en un RGB `buf`.

    `buf` es un bytearray de w*h*3; `x0,y0` es la esquina superior izquierda
    en píxeles enteros (admite negativos). Mezcla opaca directa.
    """
    filas = fuentes.filas(codigo)
    r, g, b = rgb
    for ry, mascara in enumerate(filas):
        if not mascara:
            continue
        ya = y0 + ry * ch
        yb = ya + ch
        if yb <= 0 or ya >= h:
            continue
        for rx in range(8):
            if not (mascara >> rx) & 1:
                continue
            xa = x0 + rx * cw
            xb = xa + cw
            if xb <= 0 or xa >= w:
                continue
            xa = max(0, xa)
            xb = min(w, xb)
            ya2 = max(0, ya)
            yb2 = min(h, yb)
            for yy in range(ya2, yb2):
                base = (yy * w + xa) * 3
                for xx in range(xb - xa):
                    i = base + xx * 3
                    buf[i] = r
                    buf[i + 1] = g
                    buf[i + 2] = b


def pintar_glifo_afin(buf, w, h, codigo, M, rgb):
    """Blit afín completo de referencia: cada píxel destino se evalúa con la
    inversa de `M` contra el bitmap 8x8 (útil para giros y cizalla)."""
    a, b, c, d, e, f = M
    det = a * d - b * c
    if abs(det) < 1e-12:
        return
    inv = (d / det, -b / det, -c / det, a / det,
           (c * f - d * e) / det, (b * e - a * f) / det)
    corners = [aplicar(M, u, vv) for u in (0, 8) for vv in (0, 8)]
    xs = [p[0] for p in corners]
    ys = [p[1] for p in corners]
    x_lo = max(0, int(math.floor(min(xs))))
    x_hi = min(w, int(math.ceil(max(xs))))
    y_lo = max(0, int(math.floor(min(ys))))
    y_hi = min(h, int(math.ceil(max(ys))))
    filas = fuentes.filas(codigo)
    r, g, bl = rgb
    for yy in range(y_lo, y_hi):
        py = yy + 0.5
        for xx in range(x_lo, x_hi):
            px = xx + 0.5
            u, vv = aplicar(inv, px, py)
            if not (0 <= u < 8 and 0 <= vv < 8):
                continue
            col = int(u)
            fila_top = int(vv)
            fila_bmp = 7 - fila_top  # w arriba = fila 0 del bitmap
            if 0 <= fila_bmp < 8 and (filas[fila_bmp] >> col) & 1:
                i = (yy * w + xx) * 3
                buf[i] = r
                buf[i + 1] = g
                buf[i + 2] = bl


# ---------------------------------------------------------------------------
# 6. SWAR y caché de máscaras de cobertura 4 bits (estructura de referencia).
# ---------------------------------------------------------------------------

def haszero_nibble(word):
    """Devuelve máscara con el bit alto de cada nibble que era 0."""
    word &= 0xFFFFFFFFFFFFFFFF
    return ((word - 0x1111111111111111) & ~word & 0x8888888888888888) \
        & 0xFFFFFFFFFFFFFFFF


def empaquetar_nibbles(valores):
    """Empaqueta hasta 16 coberturas 0..15 en un uint64 (nibble 0 = bits 0..3)."""
    w = 0
    for i, v in enumerate(valores[:16]):
        w |= (int(v) & 0xF) << (4 * i)
    return w


def runs_nibbles_no_nulos(word):
    """Lista de pares [x0, x1) de nibbles contiguos != 0 en un uint64."""
    runs = []
    i = 0
    while i < 16:
        if (word >> (4 * i)) & 0xF:
            j = i
            while j < 16 and (word >> (4 * j)) & 0xF:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    return runs


@dataclass
class EntradaCache:
    clave: tuple
    ancho: int
    alto: int
    izquierda: int
    arriba: int
    filas: list = field(default_factory=list)
    visitas: int = 1
    peso: int = 0
    clave_compacta: int = 0


class CacheGlifos:
    """Caché persistente LRU de glifos rasterizados entre páginas.

    La clave es ``(fuente, gid, ppem, subx, suby, flags)`` con ``ppem``
    cuantizado a 1/16 px y los desplazamientos subpíxel ``subx``/``suby`` a
    1/4 px (parte fraccionaria).  El objeto está pensado para crearse una
    sola vez por sesión (``lector.py`` lo hace en ``construir`` y en
    ``crear_caches_persistentes``) y conservarse al cambiar de página o
    hacer zoom: un glifo ya rasterizado a un tamaño/subpíxel no se vuelve a
    rasterizar.  Se acota por entradas (``capacidad``/``ranuras``) y
    opcionalmente por bytes (``max_bytes``).  Un glifo más grande que el tope
    de bytes no se cachea pero se devuelve igual (``rechazos``).

    ``buscar`` acepta la tupla normalizada de ``clave()``; los métodos
    ``*_glifo`` aceptan los componentes crudos.  ``guardar`` mantiene la
    firma histórica ``(clave, ancho, alto, izquierda, arriba, filas)``.
    """

    def __init__(self, ranuras=256, max_bytes=None, capacidad=None,
                 persistente=True, nombre='glifos'):
        self.ranuras = max(1, int(ranuras))
        self.capacidad = max(1, int(capacidad if capacidad is not None
                                    else ranuras))
        self.max_bytes = None if max_bytes is None else max(1, int(max_bytes))
        self.persistente = bool(persistente)
        self.nombre = nombre
        self.entradas = {}      # clave normalizada -> EntradaCache (orden LRU)
        self._por_compacta = {}
        self.reloj = 0
        self.aciertos = 0
        self.fallos = 0
        self.desalojos = 0
        self.rechazos = 0
        self.bytes = 0

    # -- claves ------------------------------------------------------------
    @staticmethod
    def cuantizar(ppem, subx=0.0, suby=0.0):
        """Cuantiza ppem a 1/16 px y subx/suby a cuartos de píxel."""
        p = max(0.0, float(ppem))
        tq = int(math.floor(p * 16.0 + 0.5))
        fx = float(subx) % 1.0
        fy = float(suby) % 1.0
        qx = int(math.floor(fx * 4.0 + 0.5)) % 4
        qy = int(math.floor(fy * 4.0 + 0.5)) % 4
        return tq / 16.0, qx / 4.0, qy / 4.0

    @staticmethod
    def clave(fuente, gid, ppem, subx=0.0, suby=0.0, flags=0):
        """Clave normalizada ``(fuente, gid, ppem_q, subx_q, suby_q, flags)``.

        ``ppem`` (tamaño en píxeles por em, o ``tamano_px`` en la API
        histórica) se guarda como entero 1/16 px; ``subx``/``suby`` como
        enteros 0..3 de cuarto de píxel.  Así la clave es determinista y no
        depende de ``hash()``."""
        tq = int(math.floor(max(0.0, float(ppem)) * 16.0 + 0.5))
        fx = float(subx) % 1.0
        fy = float(suby) % 1.0
        qx = int(math.floor(fx * 4.0 + 0.5)) % 4
        qy = int(math.floor(fy * 4.0 + 0.5)) % 4
        return (fuente, int(gid), int(tq), int(qx), int(qy), int(flags))

    @staticmethod
    def clave_compacta(fuente, gid, ppem, subx=0.0, suby=0.0, flags=0):
        """Empaqueta una clave de glifo en 64 bits (fuente/gid/ppem/subx/suby).

        Los campos usados son: hash o id de fuente (24 bits), gid (16 bits),
        ppem en 1/16 px (16 bits, hasta 4095 px), subx/suby (2 bits cada uno)
        y flags (4 bits).  Se usa como índice rápido en los volcados de caché
        entre procesos/páginas; la colisión se comprueba con la clave completa.
        """
        from cache_persistente import hash_estable, empaquetar_clave_campos
        tq = int(math.floor(max(0.0, float(ppem)) * 16.0 + 0.5)) & 0xFFFF
        fx = float(subx) % 1.0
        fy = float(suby) % 1.0
        qx = int(math.floor(fx * 4.0 + 0.5)) % 4
        qy = int(math.floor(fy * 4.0 + 0.5)) % 4
        if isinstance(fuente, (bytes, bytearray)):
            idf = hash_estable(bytes(fuente)) & 0xFFFFFF
        elif isinstance(fuente, str):
            idf = hash_estable(fuente) & 0xFFFFFF
        elif isinstance(fuente, int):
            idf = fuente & 0xFFFFFF
        else:
            idf = hash_estable(getattr(fuente, 'nombre', type(fuente).__name__),
                               repr(getattr(fuente, 'basefont', ''))) & 0xFFFFFF
        return empaquetar_clave_campos(
            (idf, int(gid) & 0xFFFF, tq, qx, qy, int(flags) & 0xF),
            (24, 16, 16, 2, 2, 4))

    def _normalizar(self, clave):
        if isinstance(clave, int):
            ent = self._por_compacta.get(clave)
            if ent is not None:
                return ent.clave
            return clave
        return tuple(clave) if len(clave) == 6 else tuple(clave)

    # -- búsqueda / guardado ------------------------------------------------
    def buscar(self, clave):
        clave = tuple(clave)
        ent = self.entradas.get(clave)
        if ent is not None:
            self.aciertos += 1
            self.reloj += 1
            ent.visitas += 1
            # LRU: mover al final (dict conserva orden de inserción)
            self.entradas.pop(clave, None)
            self.entradas[clave] = ent
            return ent
        self.fallos += 1
        return None

    buscar_glifo = None  # se define abajo para aceptar componentes crudos

    def _peso_filas(self, filas, ancho=0, alto=0):
        if isinstance(filas, (bytes, bytearray, memoryview)):
            return len(filas)
        if isinstance(filas, (list, tuple)):
            # filas como celdas/bytes: estimación conservadora
            return max(1, len(filas) * (max(1, int(ancho) + 7) // 8
                                        if alto else 1))
        return max(1, int(ancho) * int(alto))

    def guardar(self, clave, ancho, alto, izquierda, arriba, filas):
        clave = tuple(clave)
        peso = self._peso_filas(filas, ancho, alto)
        if self.max_bytes is not None and peso > self.max_bytes:
            self.rechazos += 1
            if clave in self.entradas:
                self._quitar(clave)
            # El glifo es demasiado grande para la caché, pero el llamante
            # debe seguir dibujándolo: se devuelve la entrada sin almacenar.
            self.reloj += 1
            return EntradaCache(clave, int(ancho), int(alto), int(izquierda),
                                int(arriba), filas, 1, peso)
        if clave in self.entradas:
            self._quitar(clave)
        ent = EntradaCache(clave, int(ancho), int(alto), int(izquierda),
                           int(arriba), filas, 1, peso)
        self.entradas[clave] = ent
        self.bytes += peso
        self.reloj += 1
        self._podar()
        if self.max_bytes is not None and peso > self.max_bytes:
            self.rechazos += 1
            return ent
        return ent

    def guardar_glifo(self, fuente, gid, ppem, subx, suby, ancho, alto,
                       izquierda, arriba, filas, flags=0):
        clave = self.clave(fuente, gid, ppem, subx, suby, flags)
        return self.guardar(clave, ancho, alto, izquierda, arriba, filas)

    def _quitar(self, clave):
        ent = self.entradas.pop(clave, None)
        if ent is not None:
            self.bytes -= ent.peso
            if self.bytes < 0:
                self.bytes = 0

    def _podar(self):
        while len(self.entradas) > self.capacidad or (
                self.max_bytes is not None and self.bytes > self.max_bytes):
            if not self.entradas:
                break
            clave, ent = next(iter(self.entradas.items()))
            self.entradas.pop(clave, None)
            self.bytes -= ent.peso
            self.desalojos += 1
        if self.bytes < 0:
            self.bytes = 0

    def obtener(self, fuente, gid, ppem, subx=0.0, suby=0.0,
                rasterizar=None, flags=0):
        """Devuelve la entrada cacheada o la crea con ``rasterizar()``.

        ``rasterizar`` es una fábrica sin argumentos (o que acepte los
        valores cuantizados) que devuelve ``(ancho, alto, izquierda, arriba,
        filas)``; el glifo resultante se guarda bajo la clave cuantizada.
        """
        clave = self.clave(fuente, gid, ppem, subx, suby, flags)
        ent = self.buscar(clave)
        if ent is not None:
            return ent
        if rasterizar is None:
            return None
        if callable(rasterizar):
            try:
                datos = rasterizar()
            except TypeError:
                pq, sx, sy = self.cuantizar(ppem, subx, suby)
                datos = rasterizar(pq, sx, sy)
        else:
            datos = rasterizar
        if isinstance(datos, EntradaCache):
            return self.guardar(clave, datos.ancho, datos.alto,
                                datos.izquierda, datos.arriba, datos.filas)
        ancho, alto, izquierda, arriba, filas = datos
        return self.guardar(clave, ancho, alto, izquierda, arriba, filas)

    def obtener_glifo(self, fuente, gid, ppem, subx, suby, rasterizar=None,
                      flags=0):
        return self.obtener(fuente, gid, ppem, subx, suby, rasterizar,
                            flags=flags)

    def limpiar(self):
        self.entradas.clear()
        self._por_compacta.clear()
        self.reloj = 0
        self.aciertos = 0
        self.fallos = 0
        self.desalojos = 0
        self.rechazos = 0
        self.bytes = 0

    def invalidar_fuente(self, fuente):
        """Elimina las entradas de una fuente (p. ej. al soltar un Form)."""
        fuera = [k for k in self.entradas if k[0] == fuente]
        for k in fuera:
            self._quitar(k)
        return len(fuera)

    def estadisticas(self):
        total = self.aciertos + self.fallos
        return {
            'nombre': self.nombre,
            'persistente': self.persistente,
            'ranuras': self.capacidad,
            'aciertos': self.aciertos,
            'fallos': self.fallos,
            'desalojos': self.desalojos,
            'rechazos': self.rechazos,
            'entradas': len(self.entradas),
            'bytes': self.bytes,
            'tasa_aciertos': (self.aciertos / total) if total else 0.0,
        }

    @property
    def slots(self):
        """Compatibilidad: lista de entradas ocupadas en orden de uso."""
        return list(self.entradas.values())


def _buscar_glifo_componentes(self, fuente, gid, ppem, subx=0.0, suby=0.0,
                              flags=0):
    return self.buscar(self.clave(fuente, gid, ppem, subx, suby, flags))


CacheGlifos.buscar_glifo = _buscar_glifo_componentes
CacheGlifos.obtener_glifo_cache = CacheGlifos.obtener_glifo
CacheGlifosPersistente = CacheGlifos


# ---------------------------------------------------------------------------
# 7. Helpers de Brainfuck: acceso dinámico a la arena y blit de glifos.
# ---------------------------------------------------------------------------

def _mov(d):
    if d > 0:
        return '>' * d
    return '<' * (-d)


def escribir_celda(b, base_log, idx, val, tmp):
    """base_log[idx] = val en la arena; conserva idx y val."""
    inflate.escribir_dinamico(b, base_log, idx, val, tmp)


def leer_celda(b, base_log, idx, out, tmp):
    """out = base_log[idx] en la arena; conserva idx. out/tmp en la arena."""
    inflate.leer_dinamico(b, base_log, idx, out, tmp)


class PintorGlifoBF:
    """Emite el blit BF de un glifo 8x8 escalado sobre el framebuffer.

    Reutiliza las utilidades aritméticas de `glifos` (celdas de trabajo
    `W..W+47`, comparaciones y rectángulos recortados) pero:
      - lee las 8 filas del glifo de 8 celdas estáticas (`filas`), sin
        pasillo `idx_get` (no compatible con el layout compacto);
      - permite ancho y alto de celda independientes (`cw`, `ch`);
      - escribe cada píxel con `escribir_dinamico` en el framebuffer de la
        arena (`fb_log`), con `idx`, `val` y `tmp` en celdas de arena.
    """

    def __init__(self, fb_log):
        self.fb_log = fb_log

    def emitir_con_pagina(self, b, work, filas, origen_x, origen_y, cw, ch,
                          color, idx_arena, val_arena, tmp_arena,
                          page_w_cell, page_h_cell,
                          cond, tmp_sel, tmp_sel2, clip=None):
        """Versión completa: límites de página en celdas estáticas.

        `clip` opcional = (flag_cell, x0, y0, x1, y1): si flag!=0 el
        rectángulo del glifo se intersecta con el clip [x0,x1)x[y0,y1) en
        coordenadas de pantalla (lo usa el pase de anotaciones de lector.py).
        """
        import glifos
        g = glifos
        W = work
        for i in range(g.TAMANO_TRABAJO):
            b.clear(W + i)
        g._poner_constante(b, W + g._T_BAJO, g.SESGO)
        # ALTO_X = SESGO + ancho_px ; ALTO_Y = SESGO + alto_px
        g._copiar_celda(b, page_w_cell, W + g._T_ALTO_X, W + g._T_TMP0)
        g._sumar_constante(b, W + g._T_ALTO_X, g.SESGO)
        g._copiar_celda(b, page_h_cell, W + g._T_ALTO_Y, W + g._T_TMP0)
        g._sumar_constante(b, W + g._T_ALTO_Y, g.SESGO)
        g._poner_constante(b, W + g._T_CONT_Y, 8)
        b.clear(W + g._T_Y)
        b.clear(W + g._T_YS)

        # Celdas para incrementos de fila/columna (cw/ch se conservan)
        # usamos W+_T_WIDTH como ancho actual y W+_T_GAP como hueco temporal;
        # para el incremento vertical copiamos ch a W+_T_ROWS? no: usamos
        # _restar? Mejor: XS+=cw, YS+=ch con _sumar_celda y una celda extra
        # tmp_sel para no destruir cw/ch.
        def escribir_pixel():
            # idx_arena = W+_T_IDX ; val = color
            g._copiar_celda(b, W + g._T_IDX, idx_arena, tmp_arena)
            g._copiar_celda(b, color, val_arena, tmp_arena)
            inflate.escribir_dinamico(b, self.fb_log, idx_arena, val_arena,
                                      tmp_arena)

        def rellenar_rect():
            tmp = W + g._T_TMP0
            # BX0 = origen_x + XS ; BX1 = BX0 + cw
            g._copiar_celda(b, origen_x, W + g._T_BX0, tmp)
            g._sumar_celda(b, W + g._T_BX0, W + g._T_XS, tmp)
            g._copiar_celda(b, W + g._T_BX0, W + g._T_BX1, tmp)
            g._sumar_celda(b, W + g._T_BX1, cw, tmp)
            # BY0 = origen_y + YS ; BY1 = BY0 + ch
            g._copiar_celda(b, origen_y, W + g._T_BY0, tmp)
            g._sumar_celda(b, W + g._T_BY0, W + g._T_YS, tmp)
            g._copiar_celda(b, W + g._T_BY0, W + g._T_BY1, tmp)
            g._sumar_celda(b, W + g._T_BY1, ch, tmp)

            def recortar_eje(b0, b1, c0, c1):
                g._copiar_celda(b, b0, c0, tmp)
                g._menor(b, W, b0, W + g._T_BAJO, W + g._T_COND1)
                b.if_(W + g._T_COND1,
                      lambda: g._copiar_celda(b, W + g._T_BAJO, c0, tmp))
                g._copiar_celda(b, W + g._T_ALTO_X, c1, tmp)
                g._menor(b, W, b1, W + g._T_ALTO_X, W + g._T_COND1)
                b.if_(W + g._T_COND1,
                      lambda: g._copiar_celda(b, b1, c1, tmp))

            # Eje X con ALTO_X
            g._copiar_celda(b, W + g._T_BX0, W + g._T_CX0, tmp)
            g._menor(b, W, W + g._T_BX0, W + g._T_BAJO, W + g._T_COND1)
            b.if_(W + g._T_COND1,
                  lambda: g._copiar_celda(b, W + g._T_BAJO, W + g._T_CX0, tmp))
            g._copiar_celda(b, W + g._T_ALTO_X, W + g._T_CX1, tmp)
            g._menor(b, W, W + g._T_BX1, W + g._T_ALTO_X, W + g._T_COND1)
            b.if_(W + g._T_COND1,
                  lambda: g._copiar_celda(b, W + g._T_BX1, W + g._T_CX1, tmp))
            # Eje Y con ALTO_Y
            g._copiar_celda(b, W + g._T_BY0, W + g._T_CY0, tmp)
            g._menor(b, W, W + g._T_BY0, W + g._T_BAJO, W + g._T_COND1)
            b.if_(W + g._T_COND1,
                  lambda: g._copiar_celda(b, W + g._T_BAJO, W + g._T_CY0, tmp))
            g._copiar_celda(b, W + g._T_ALTO_Y, W + g._T_CY1, tmp)
            g._menor(b, W, W + g._T_BY1, W + g._T_ALTO_Y, W + g._T_COND1)
            b.if_(W + g._T_COND1,
                  lambda: g._copiar_celda(b, W + g._T_BY1, W + g._T_CY1, tmp))

            if clip is not None:
                cflag, cx0, cy0, cx1, cy1 = clip
                tclip = W + g._T_TMP1
                b.clear(tclip)
                b.copy(cflag, tclip, tmp)
                def recorta_clip():
                    # CX0 = max(CX0, cx0); CX1 = min(CX1, cx1)
                    g._menor(b, W, W + g._T_CX0, cx0, W + g._T_COND1)
                    b.if_(W + g._T_COND1,
                          lambda: g._copiar_celda(b, cx0, W + g._T_CX0, tmp))
                    g._menor(b, W, cx1, W + g._T_CX1, W + g._T_COND1)
                    b.if_(W + g._T_COND1,
                          lambda: g._copiar_celda(b, cx1, W + g._T_CX1, tmp))
                    # CY0 = max(CY0, cy0); CY1 = min(CY1, cy1)
                    g._menor(b, W, W + g._T_CY0, cy0, W + g._T_COND1)
                    b.if_(W + g._T_COND1,
                          lambda: g._copiar_celda(b, cy0, W + g._T_CY0, tmp))
                    g._menor(b, W, cy1, W + g._T_CY1, W + g._T_COND1)
                    b.if_(W + g._T_COND1,
                          lambda: g._copiar_celda(b, cy1, W + g._T_CY1, tmp))
                b.if_(tclip, recorta_clip)

            g._menor(b, W, W + g._T_CX0, W + g._T_CX1, W + g._T_COND1)
            g._menor(b, W, W + g._T_CY0, W + g._T_CY1, W + g._T_COND2)

            def dentro():
                funcs = g
                tmp = W + funcs._T_TMP0
                funcs._copiar_celda(b, W + funcs._T_CX1, W + funcs._T_WIDTH, tmp)
                funcs._restar_celda(b, W + funcs._T_WIDTH, W + funcs._T_CX0, tmp)
                funcs._copiar_celda(b, W + funcs._T_CX0, W + funcs._T_GAP, tmp)
                # GAP = CX0 + ancho_px - CX1
                funcs._sumar_celda(b, W + funcs._T_GAP, page_w_cell, tmp)
                funcs._restar_celda(b, W + funcs._T_GAP, W + funcs._T_CX1, tmp)
                funcs._copiar_celda(b, W + funcs._T_CY1, W + funcs._T_ROWS, tmp)
                funcs._restar_celda(b, W + funcs._T_ROWS, W + funcs._T_CY0, tmp)
                funcs._copiar_celda(b, W + funcs._T_CX0, W + funcs._T_AX, tmp)
                funcs._restar_celda(b, W + funcs._T_AX, W + funcs._T_BAJO, tmp)
                funcs._copiar_celda(b, W + funcs._T_CY0, W + funcs._T_AY, tmp)
                funcs._restar_celda(b, W + funcs._T_AY, W + funcs._T_BAJO, tmp)
                b.clear(W + funcs._T_IDX)
                funcs._copiar_celda(b, W + funcs._T_AY, W + funcs._T_NX, tmp)

                def multiplicar_fila():
                    b.sub(W + funcs._T_NX, 1)
                    funcs._sumar_celda(b, W + funcs._T_IDX, page_w_cell, tmp)

                b.while_(W + funcs._T_NX, multiplicar_fila)
                funcs._sumar_celda(b, W + funcs._T_IDX, W + funcs._T_AX, tmp)

                def pintar_fila():
                    funcs._copiar_celda(b, W + funcs._T_WIDTH, W + funcs._T_NX, tmp)

                    def pintar_pixel():
                        escribir_pixel()
                        b.add(W + funcs._T_IDX, 1)
                        b.sub(W + funcs._T_NX, 1)

                    b.while_(W + funcs._T_NX, pintar_pixel)
                    funcs._sumar_celda(b, W + funcs._T_IDX, W + funcs._T_GAP, tmp)
                    b.sub(W + funcs._T_ROWS, 1)

                b.while_(W + funcs._T_ROWS, pintar_fila)

            b.if_(W + g._T_COND1, lambda: b.if_(W + g._T_COND2, dentro))

        def cuerpo_y():
            # selecciona la fila Y de las ocho estáticas
            b.clear(W + g._T_ROW)
            for k in range(8):
                def copia(k=k):
                    b.clear(W + g._T_ROW)
                    g._copiar_celda(b, filas[k], W + g._T_ROW, tmp_sel)
                b.eq_char(W + g._T_Y, k, cond, tmp_sel, tmp_sel2)
                b.if_(cond, copia)
            g._poner_constante(b, W + g._T_CONT_X, 8)
            b.clear(W + g._T_X)
            b.clear(W + g._T_XS)

            def cuerpo_x():
                g._mitad_y_bit(b, W, W + g._T_ROW)
                g._copiar_celda(b, W + g._T_HALF, W + g._T_ROW, W + g._T_TMP3)

                def si_tinta():
                    rellenar_rect()

                b.if_(W + g._T_BIT, si_tinta)
                b.add(W + g._T_X, 1)
                g._sumar_celda(b, W + g._T_XS, cw, tmp_sel)
                b.sub(W + g._T_CONT_X, 1)

            b.while_(W + g._T_CONT_X, cuerpo_x)
            b.add(W + g._T_Y, 1)
            g._sumar_celda(b, W + g._T_YS, ch, tmp_sel)
            b.sub(W + g._T_CONT_Y, 1)

        b.while_(W + g._T_CONT_Y, cuerpo_y)

    def emitir_cache_glifo(self, b, marco, clave, pen_x, pen_y, color_cell,
                           ancho_pagina, alto_pagina, umbral=0):
        """Blit de un glifo de la caché BF de 256 ranuras en el framebuffer.

        Delegación fina a ``fuentes_bf.emitir_cache_blit_bf`` con
        ``fb_arena=True``: ``marco`` es un ``fuentes_bf.MarcoCacheBF``,
        ``clave`` la clave cuantizada (entero o celda), ``pen_x``/``pen_y``
        el origen de pluma entero y ``color_cell`` la celda (de arena) con el
        índice de paleta/color a escribir.  Recorta a página y respeta la
        cobertura 4 bits con umbral.  En BF puro la caché y el blit son
        código emitido por ``fuentes_bf``; ``bf2c`` baja las escrituras
        dinámicas del framebuffer a O(1).
        """
        import fuentes_bf
        return fuentes_bf.emitir_cache_blit_bf(
            b, marco, clave, pen_x, pen_y, color_cell, self.fb_log,
            ancho_pagina, alto_pagina, umbral=umbral, fb_arena=True)
