"""JBIG2 (``JBIG2Decode`` / ITU-T T.88 / ISO 14492) en Python puro.

Implementa un decodificador práctico de flujo JBIG2 tal como lo usan los
PDF: cabeceras de segmento, página (con franjas), regiones genéricas
(plantillas 0-3, TPGDON y MMR/G4), regiones genéricas de refinamiento
(plantillas 0/1 sin TPGRON), diccionarios de símbolos aritméticos
(``SDHUFF=0``, con o sin ``SDREFAGG``), regiones de texto aritméticas y
los segmentos auxiliares (fin de página/franja/fichero, comentarios,
perfiles).  El MQ aritmético es el de T.88 (convenciones de software,
contextos de 1 byte: índice + MPS), distinto del MQ de JPEG 2000 aunque
comparta tabla Qe.

API pública:
  - ``decodificar_jbig2(datos, decode_parms=None, *, globales=None,
    invertir=True, max_pixeles=None)`` -> ``ResultadoJBIG2``.
    ``datos`` es el stream de página; ``globales`` (o
    ``decode_parms['JBIG2Globals']``) es el stream de segmentos globales
    (diccionarios de símbolos compartidos).  ``.datos`` / ``.pixeles``
    son la imagen empaquetada MSB-first, una fila por byte múltiplo, en
    convención PDF (1 = blanco) si ``invertir=True``; ``.bitmap`` es el
    ``Bitmap`` interno (1 = negro) y ``.componentes``/``.paginas`` dan
    acceso a los mapas de bits de cada página.
  - ``decodificar(datos, **kw)`` alias.
  - ``normalizar_parametros(params)`` para ``/DecodeParms`` (extrae
    ``JBIG2Globals`` si viene en bytes/bytearray).
  - ``es_jbig2(datos, parametros=None)`` heurística suave (cabecera de
    segmento plausible; JBIG2 no tiene firma mágica).
  - Clases/utilitarios expuestos: ``Bitmap``, ``SegmentoJBIG2``,
    ``INS_INFINITO``, ``parsear_segmentos``.

Límites/prototipo (errores claros ``JBIG2NoSoportado``):
  - Diccionarios con ``SDHUFF=1`` (Huffman), tablas de Huffman propias y
    regiones de texto con ``SBHUFF=1`` no se implementan.
  - ``TPGRON=1`` en refinamiento, diccionarios de patrones (tipo 16),
    regiones de mediotono (20/22/23) y segmentos de color no se decodifican.
  - ``RGN``/contextos retenidos: se ignoran banderas no soportadas o se
    lanzan errores; si un segmento no implementado es imprescindible, el
    resultado puede quedar sin esa región (se anota en ``advertencias``).
  - Página con ``height=0xFFFFFFFF``: se crece dinámicamente; la altura
    final es la máxima fila tocada (o ``EndOfStripe`` si lo hay).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math

__all__ = [
    'JBIG2Error', 'JBIG2NoSoportado', 'ResultadoJBIG2', 'SegmentoJBIG2',
    'Bitmap', 'parsear_segmentos', 'decodificar_jbig2', 'decodificar',
    'normalizar_parametros', 'es_jbig2', 'MqJbig2',
]

# Códigos de segmento
SEG_DICCIONARIO_SIMBOLOS = 0
SEG_TEXTO_INTERMEDIO = 4
SEG_TEXTO_INMEDIATO = 6
SEG_TEXTO_INMEDIATO_SIN_PERDIDA = 7
SEG_DICCIONARIO_PATRONES = 16
SEG_MEDIOTONO_INTERMEDIO = 20
SEG_MEDIOTONO_INMEDIATO = 22
SEG_MEDIOTONO_INMEDIATO_SIN_PERDIDA = 23
SEG_GENERICO_INTERMEDIO = 36
SEG_GENERICO_INMEDIATO = 38
SEG_GENERICO_INMEDIATO_SIN_PERDIDA = 39
SEG_REFINAMIENTO_INTERMEDIO = 40
SEG_REFINAMIENTO_INMEDIATO = 42
SEG_REFINAMIENTO_INMEDIATO_SIN_PERDIDA = 43
SEG_INFO_PAGINA = 48
SEG_FIN_PAGINA = 49
SEG_FIN_FRANJA = 50
SEG_FIN_FICHERO = 51
SEG_PERFILES = 52
SEG_TABLAS = 53
SEG_PALETA_COLOR = 54
SEG_EXTENSION = 62

# Operadores de composición
COMP_OR = 0
COMP_AND = 1
COMP_XOR = 2
COMP_XNOR = 3
COMP_REPLACE = 4

INS_INFINITO = 0xFFFFFFFF


class JBIG2Error(ValueError):
    """Flujo JBIG2 inválido o truncado."""


class JBIG2NoSoportado(JBIG2Error):
    """Característica legal de JBIG2 fuera de este subconjunto."""


# ---------------------------------------------------------------------------
# Tabla Qe / estados del decodificador aritmético MQ de T.88
# ---------------------------------------------------------------------------
# (Qe, NMPS, NLPS, SWITCH)
_QE = (
    0x5601, 0x3401, 0x1801, 0x0AC1, 0x0521, 0x0221, 0x5601, 0x5401,
    0x4801, 0x3801, 0x3001, 0x2401, 0x1C01, 0x1601, 0x5601, 0x5401,
    0x5101, 0x4801, 0x3801, 0x3401, 0x3001, 0x2801, 0x2401, 0x2201,
    0x1C01, 0x1801, 0x1601, 0x1401, 0x1201, 0x1101, 0x0AC1, 0x09C1,
    0x08A1, 0x0521, 0x0441, 0x02A1, 0x0221, 0x0141, 0x0111, 0x0085,
    0x0049, 0x0025, 0x0015, 0x0009, 0x0005, 0x0001, 0x5601,
)
_NMPS = (
    1, 2, 3, 4, 5, 38, 7, 8, 9, 10, 11, 12, 13, 29, 15, 16, 17, 18, 19,
    20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36,
    37, 38, 39, 40, 41, 42, 43, 44, 45, 45, 46,
)
_NLPS = (
    1, 6, 9, 12, 29, 33, 6, 14, 14, 14, 17, 18, 20, 21, 14, 14, 15, 16,
    17, 18, 19, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32,
    33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 46,
)
_SWITCH = (
    1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0,
)
# XORs sobre el byte de contexto (índice en bits 0-6, MPS en bit 7)
_MPS_XOR = tuple(i ^ _NMPS[i] for i in range(47))
_LPS_XOR = tuple(i ^ _NLPS[i] ^ (_SWITCH[i] << 7) for i in range(47))


class MqJbig2:
    """Decodificador aritmético MQ de JBIG2 (T.88, convenciones software).

    Los contextos se guardan como ``bytearray``; cada byte es
    ``estado (0..46) | (mps << 7)`` igual que ``Jbig2ArithCx`` de jbig2dec.
    Se traduce el algoritmo de ``jbig2_arith.c`` (tabla de 47 estados y
    lectura de palabras de 32 bits con marcador sintético 0xFF90...).
    """

    __slots__ = ('datos', 'n', 'offset', 'C', 'A', 'CT', 'next_word',
                 'next_word_bytes', 'err')

    def __init__(self, datos):
        self.datos = bytes(datos)
        self.n = len(self.datos)
        self.offset = 0
        self.err = False
        word, cnt = self._get_word(0)
        self.next_word = word
        self.next_word_bytes = cnt
        self.offset += cnt
        if cnt == 0:
            # Flujo vacío: comportarse como marcador sintético (todo 1s)
            self.next_word = 0xFF900000
            self.next_word_bytes = 2
        # Figura F.1 de jbig2dec
        self.C = (~(self.next_word >> 8)) & 0xFF0000
        self.A = 0x8000
        self.CT = 0
        self._bytein()
        self.C = (self.C << 7) & 0xFFFFFFFF
        self.CT -= 7
        self.A = 0x8000

    def _get_word(self, offset):
        if offset >= self.n:
            return 0, 0
        trozo = self.datos[offset:offset + 4]
        v = 0
        for b in trozo:
            v = (v << 8) | b
        v <<= 8 * (4 - len(trozo))
        return v, len(trozo)

    def _bytein(self):
        # Traducción de jbig2_arith_bytein (Figura F.3)
        B = (self.next_word >> 24) & 0xFF
        if B == 0xFF:
            if self.next_word_bytes <= 1:
                word, cnt = self._get_word(self.offset)
                self.next_word = word
                self.next_word_bytes = cnt
                if cnt == 0:
                    self.next_word = 0xFF900000
                    self.next_word_bytes = 2
                    self.C = (self.C + 0xFF00) & 0xFFFFFFFF
                    self.CT = 8
                    return
                self.offset += cnt
                B1 = (self.next_word >> 24) & 0xFF
                if B1 > 0x8F:
                    self.CT = 8
                    self.next_word = 0xFF000000 | (self.next_word >> 8)
                    self.next_word_bytes = 2
                    self.offset -= 1
                else:
                    self.C = (self.C + 0xFE00 - (B1 << 9)) & 0xFFFFFFFF
                    self.CT = 7
            else:
                B1 = (self.next_word >> 16) & 0xFF
                if B1 > 0x8F:
                    self.CT = 8
                else:
                    self.next_word_bytes -= 1
                    self.next_word = (self.next_word << 8) & 0xFFFFFFFF
                    self.C = (self.C + 0xFE00 - (B1 << 9)) & 0xFFFFFFFF
                    self.CT = 7
        else:
            self.next_word = (self.next_word << 8) & 0xFFFFFFFF
            self.next_word_bytes -= 1
            if self.next_word_bytes == 0:
                word, cnt = self._get_word(self.offset)
                self.next_word = word
                self.next_word_bytes = cnt
                if cnt == 0:
                    self.next_word = 0xFF900000
                    self.next_word_bytes = 2
                    self.C = (self.C + 0xFF00) & 0xFFFFFFFF
                    self.CT = 8
                    return
                self.offset += cnt
            B = (self.next_word >> 24) & 0xFF
            self.C = (self.C + 0xFF00 - (B << 8)) & 0xFFFFFFFF
            self.CT = 8

    def _renormd(self):
        # Figura E.18
        C = self.C
        A = self.A
        CT = self.CT
        while True:
            if CT == 0:
                self.C = C
                self._bytein()
                C = self.C
                CT = self.CT
            A = (A << 1) & 0xFFFFFFFF
            C = (C << 1) & 0xFFFFFFFF
            CT -= 1
            if A & 0x8000:
                break
        self.A = A
        self.C = C
        self.CT = CT

    def decodificar(self, ctx, indice):
        """Decodifica un bit usando ``ctx`` (bytearray de contextos) en ``indice``."""
        cx = ctx[indice]
        est = cx & 0x7F
        if est >= 47:
            est = 46
        mps = cx >> 7
        qe = _QE[est]
        self.A -= qe
        A = self.A
        C = self.C
        if (C >> 16) < A:
            if (A & 0x8000) == 0:
                # MPS_EXCHANGE, Figura E.16
                if A < qe:
                    D = 1 - mps
                    ctx[indice] = cx ^ _LPS_XOR[est]
                else:
                    D = mps
                    ctx[indice] = cx ^ _MPS_XOR[est]
                self._renormd()
                return D
            return mps
        # LPS_EXCHANGE, Figura E.17
        C = (C - (A << 16)) & 0xFFFFFFFF
        self.C = C
        if A < qe:
            A = qe
            D = mps
            ctx[indice] = cx ^ _MPS_XOR[est]
        else:
            A = qe
            D = 1 - mps
            ctx[indice] = cx ^ _LPS_XOR[est]
        self.A = A
        self._renormd()
        return D


def _nuevo_ctx_int():
    return bytearray(512)


def _decodificar_entero(arith, iax):
    """Decodificador de enteros aritméticos A.2; devuelve ``(valor, oob)``."""
    PREV = 1
    S = arith.decodificar(iax, PREV)
    PREV = (PREV << 1) | S
    bit = arith.decodificar(iax, PREV)
    PREV = (PREV << 1) | bit
    if bit:
        bit = arith.decodificar(iax, PREV)
        PREV = (PREV << 1) | bit
        if bit:
            bit = arith.decodificar(iax, PREV)
            PREV = (PREV << 1) | bit
            if bit:
                bit = arith.decodificar(iax, PREV)
                PREV = (PREV << 1) | bit
                if bit:
                    bit = arith.decodificar(iax, PREV)
                    PREV = (PREV << 1) | bit
                    if bit:
                        n_tail = 32
                        offset = 4436
                    else:
                        n_tail = 12
                        offset = 340
                else:
                    n_tail = 8
                    offset = 84
            else:
                n_tail = 6
                offset = 20
        else:
            n_tail = 4
            offset = 4
    else:
        n_tail = 2
        offset = 0
    V = 0
    for _ in range(n_tail):
        bit = arith.decodificar(iax, PREV)
        PREV = ((PREV << 1) & 511) | (PREV & 256) | bit
        V = (V << 1) | bit
    if V > 0x7FFFFFFF - offset:
        V = 0x7FFFFFFF
    else:
        V += offset
    if S:
        V = -V
    return V, (S == 1 and V == 0)


class ContextoIAID:
    """Contexto del decodificador IAID (A.3)."""
    __slots__ = ('largo', 'ctx')

    def __init__(self, largo):
        if largo < 0 or largo > 31:
            raise JBIG2Error('SBSYMCODELEN inválido %d' % largo)
        self.largo = largo
        self.ctx = bytearray(1 << largo)

    def decodificar(self, arith):
        PREV = 1
        for _ in range(self.largo):
            D = arith.decodificar(self.ctx, PREV)
            PREV = (PREV << 1) | D
        return PREV - (1 << self.largo)


# ---------------------------------------------------------------------------
# Bitmap interno (1 = negro, MSB-first, filas alineadas a byte)
# ---------------------------------------------------------------------------

class Bitmap:
    """Mapa de bits 1 = negro, filas MSB-first rellenas a byte."""
    __slots__ = ('w', 'h', 'stride', 'datos')

    def __init__(self, w, h, relleno=0):
        if w < 0 or h < 0:
            raise JBIG2Error('Bitmap con tamaño negativo %dx%d' % (w, h))
        self.w = int(w)
        self.h = int(h)
        self.stride = (self.w + 7) // 8
        n = self.stride * self.h
        self.datos = bytearray((0xFF if relleno else 0x00) for _ in range(n)) \
            if self.stride else bytearray()
        if relleno and self.stride:
            self._mascarar_borde()

    def _mascarar_borde(self):
        if not self.stride:
            return
        sobra = self.w & 7
        if sobra:
            # Bits de relleno a 0 (blanco interno) para no ensuciar contextos
            mascara = (0xFF << (8 - sobra)) & 0xFF
            for y in range(self.h):
                self.datos[y * self.stride + self.stride - 1] &= mascara

    @classmethod
    def desde_bytes(cls, datos, w, h):
        b = cls(w, h)
        st = b.stride
        if len(datos) < st * h:
            raise JBIG2Error('bytes insuficientes para bitmap %dx%d' % (w, h))
        for y in range(h):
            b.datos[y * st:(y + 1) * st] = bytes(datos[y * st:(y + 1) * st])
        b._mascarar_borde()
        return b

    def copiar(self):
        b = Bitmap(0, 0)
        b.w = self.w
        b.h = self.h
        b.stride = self.stride
        b.datos = bytearray(self.datos)
        return b

    def crecer(self, alto, relleno=0):
        """Aumenta la altura (filas nuevas con ``relleno``)."""
        if alto <= self.h:
            return
        st = self.stride
        dst = bytearray(st * alto)
        dst[:st * self.h] = self.datos
        if relleno and st:
            byte_r = 0xFF
            for y in range(self.h, alto):
                off = y * st
                for x in range(st):
                    dst[off + x] = byte_r
            # re-mascarar borde de filas nuevas
            sobra = self.w & 7
            if sobra:
                mascara = (0xFF << (8 - sobra)) & 0xFF
                for y in range(self.h, alto):
                    dst[y * st + st - 1] &= mascara
        self.datos = dst
        self.h = alto

    def get(self, x, y):
        if x < 0 or y < 0 or x >= self.w or y >= self.h or not self.stride:
            return 0
        return (self.datos[y * self.stride + (x >> 3)] >> (7 - (x & 7))) & 1

    def set(self, x, y, v):
        if x < 0 or y < 0 or x >= self.w or y >= self.h or not self.stride:
            return
        idx = y * self.stride + (x >> 3)
        m = 1 << (7 - (x & 7))
        if v:
            self.datos[idx] |= m
        else:
            self.datos[idx] &= ~m & 0xFF

    def limpiar(self, valor=0):
        if not self.stride:
            self.datos = bytearray()
            return
        if valor:
            self.datos[:] = b'\xff' * (self.stride * self.h)
            self._mascarar_borde()
        else:
            self.datos[:] = b'\x00' * (self.stride * self.h)

    def componer(self, src, x0, y0, op=COMP_OR):
        """Compone ``src`` en ``self`` en (x0, y0) con op de Tabla 11."""
        if src is None or not self.stride or not src.stride:
            return
        # permitir coordenadas negativas
        if x0 >= self.w or y0 >= self.h or x0 + src.w <= 0 or y0 + src.h <= 0:
            return
        if op > 4:
            raise JBIG2Error('operador de composición inválido %d' % op)
        for y in range(src.h):
            dy = y0 + y
            if dy < 0 or dy >= self.h:
                continue
            for x in range(src.w):
                dx = x0 + x
                if dx < 0 or dx >= self.w:
                    continue
                b = src.get(x, y)
                if op == COMP_OR:
                    if b:
                        self.set(dx, dy, 1)
                elif op == COMP_AND:
                    if not b:
                        self.set(dx, dy, 0)
                elif op == COMP_XOR:
                    if b:
                        self.set(dx, dy, self.get(dx, dy) ^ 1)
                elif op == COMP_XNOR:
                    if not b:
                        self.set(dx, dy, self.get(dx, dy) ^ 1)
                else:  # REPLACE
                    self.set(dx, dy, b)

    def bytes_internos(self):
        return bytes(self.datos)

    def bytes_pdf(self, invertir=True):
        """Bytes empaquetados MSB-first en convención PDF (1 = blanco por defecto)."""
        if not invertir:
            return bytes(self.datos)
        st = self.stride
        w = self.w
        h = self.h
        out = bytearray(st * h)
        if st == 0:
            return bytes(out)
        sobra = w & 7
        for y in range(h):
            off = y * st
            for i in range(st):
                v = self.datos[off + i] ^ 0xFF
                out[off + i] = v
            # los bits de relleno del último byte también son 1 (blanco)
            if sobra:
                # tras invertir, los bits sobrantes ya son 1 si internos eran 0
                pass
        return bytes(out)


# ---------------------------------------------------------------------------
# Cabeceras de segmento
# ---------------------------------------------------------------------------

@dataclass
class SegmentoJBIG2:
    numero: int
    flags: int
    tipo: int
    referidos: list = field(default_factory=list)
    pagina: int = 0
    longitud: int = 0
    datos: bytes = b''
    offset: int = 0
    offset_datos: int = 0
    diferido: bool = False
    retenido: bool = False


def parsear_segmentos(datos, *, base=0):
    """Parsea cabeceras de segmento de ``datos`` y devuelve lista de ``SegmentoJBIG2``."""
    d = bytes(datos)
    n = len(d)
    pos = 0
    segs = []
    while pos < n:
        # Algunos generadores rellenan con ceros al final
        if pos + 11 > n:
            if all(b == 0 for b in d[pos:]):
                break
            raise JBIG2Error('cabecera de segmento truncada en offset %d' % (base + pos))
        extra = 0
        if d[pos] == 0 and d[pos + 1] == 0 and d[pos + 2] == 0 and d[pos + 3] == 0:
            # segmento 0 podría ser válido; sólo cortar si todo el resto es 0
            if all(b == 0 for b in d[pos:]):
                break
        numero = int.from_bytes(d[pos:pos + 4], 'big')
        flags = d[pos + 4]
        rts = d[pos + 5]
        if (rts & 0xE0) == 0xE0:
            rtsl = int.from_bytes(d[pos + 5:pos + 9], 'big')
            count = rtsl & 0x1FFFFFFF
            off = pos + 9 + (count + 8) // 8
        else:
            count = rts >> 5
            off = pos + 6
        tam_ref = 1 if numero <= 256 else (2 if numero <= 65536 else 4)
        pa_size = 4 if (flags & 0x40) else 1
        if off + count * tam_ref + pa_size + 4 > n:
            raise JBIG2Error('cabecera de segmento %d truncada' % numero)
        referidos = []
        for _ in range(count):
            v = int.from_bytes(d[off:off + tam_ref], 'big')
            referidos.append(v)
            off += tam_ref
        pagina = int.from_bytes(d[off:off + pa_size], 'big')
        off += pa_size
        longitud = int.from_bytes(d[off:off + 4], 'big')
        off += 4
        if longitud == INS_INFINITO:
            longitud = n - off
            if longitud > 0x7FFFFFFF:
                longitud = 0x7FFFFFFF
        if off + longitud > n:
            # tolerar ligera truncación? Error claro salvo si el stream acaba
            if off >= n:
                longitud = 0
            else:
                raise JBIG2Error('segmento %d declara %d bytes y solo quedan %d'
                                 % (numero, longitud, n - off))
        seg = SegmentoJBIG2(
            numero=numero, flags=flags, tipo=flags & 0x3F,
            referidos=referidos, pagina=pagina, longitud=longitud,
            datos=d[off:off + longitud], offset=base + pos,
            offset_datos=base + off, diferido=bool(flags & 0x80),
            retenido=bool(flags & 0x40) and False)
        segs.append(seg)
        pos = off + longitud
        if seg.tipo == SEG_FIN_FICHERO and seg.diferido:
            break
    return segs


# ---------------------------------------------------------------------------
# Lectura de enteros con signo / utilidades
# ---------------------------------------------------------------------------

def _u16(d, p):
    if p + 2 > len(d):
        raise JBIG2Error('datos truncados')
    return int.from_bytes(d[p:p + 2], 'big')


def _i16(d, p):
    v = _u16(d, p)
    return v - 0x10000 if v & 0x8000 else v


def _u32(d, p):
    if p + 4 > len(d):
        raise JBIG2Error('datos truncados')
    return int.from_bytes(d[p:p + 4], 'big')


def _s8(v):
    return v - 256 if v >= 128 else v


# ---------------------------------------------------------------------------
# Decodificación de regiones genéricas (aritmética y MMR)
# ---------------------------------------------------------------------------

def _bit(row, x):
    """Lee un bit de una fila empaquetada MSB-first; fuera de rango = 0."""
    if x < 0 or x >= len(row) * 8:
        return 0
    return (row[x >> 3] >> (7 - (x & 7))) & 1


def _leer_region_info(d):
    if len(d) < 17:
        raise JBIG2Error('cabecera de región truncada (%d < 17)' % len(d))
    w = _u32(d, 0)
    h = _u32(d, 4)
    x = _u32(d, 8)
    y = _u32(d, 12)
    flags = d[16]
    return w, h, x, y, flags


class _ParamsGenerico:
    __slots__ = ('mmr', 'plantilla', 'tpgdon', 'usar_skip', 'gbat')

    def __init__(self, mmr=0, plantilla=0, tpgdon=0, usar_skip=0,
                 gbat=None):
        self.mmr = mmr
        self.plantilla = plantilla
        self.tpgdon = tpgdon
        self.usar_skip = usar_skip
        self.gbat = list(gbat) if gbat is not None else [0] * 8
        # valores nominales de Tabla 12 si no se pasan
        if gbat is None:
            if plantilla == 0:
                self.gbat = [3, -1, -3, -1, 2, -2, -2, -2]
            else:
                self.gbat = [2, -1, 0, 0, 0, 0, 0, 0]


def _tam_ctx_generico(plantilla):
    return {0: 1 << 16, 1: 1 << 13, 2: 1 << 10, 3: 1 << 10}[plantilla]


def _decodificar_generico_arith(imagen, arith, params, stats=None,
                                 rellenar_skip=None):
    """Decodifica una región genérica aritmética en ``imagen`` (Bitmap)."""
    plantilla = params.plantilla
    gbat = params.gbat
    GBW = imagen.w
    GBH = imagen.h
    if GBW <= 0 or GBH <= 0:
        return stats
    if stats is None:
        stats = bytearray(_tam_ctx_generico(plantilla))
    rows = [bytearray(imagen.stride) for _ in range(GBH)]
    # Si la imagen tenía contenido previo (no es el caso normal), copiarlo
    if any(imagen.datos):
        for y in range(GBH):
            rows[y][:] = imagen.datos[y * imagen.stride:(y + 1) * imagen.stride]
    g0, g1 = gbat[0], gbat[1]
    g2, g3 = (gbat[2], gbat[3]) if len(gbat) >= 4 else (0, 0)
    g4, g5 = (gbat[4], gbat[5]) if len(gbat) >= 6 else (0, 0)
    g6, g7 = (gbat[6], gbat[7]) if len(gbat) >= 8 else (0, 0)
    ltp = 0
    ctx_ltp = {0: 0x9B25, 1: 0x0795, 2: 0x00E5, 3: 0x0195}[plantilla]

    def get_img(xx, yy):
        if yy < 0 or yy >= GBH or xx < 0 or xx >= GBW:
            return 0
        return (rows[yy][xx >> 3] >> (7 - (xx & 7))) & 1

    for y in range(GBH):
        if params.tpgdon:
            bit = arith.decodificar(stats, ctx_ltp)
            ltp ^= bit
            if ltp:
                if y > 0:
                    rows[y][:] = rows[y - 1]
                # else fila ya a ceros
                continue
        out_byte = 0
        bits_rest = 8
        pd = 0
        ppd = 0
        pline_idx = 0
        ppline_idx = 0
        rowprev = rows[y - 1] if y >= 1 else None
        rowpp = rows[y - 2] if y >= 2 else None
        if rowprev is not None:
            pd = rowprev[0] << 8
            if GBW > 8:
                pd |= rowprev[1] if len(rowprev) > 1 else 0
                pline_idx = 2
            else:
                pline_idx = 1
        if rowpp is not None:
            ppd = rowpp[0] << 8
            if GBW > 8:
                ppd |= rowpp[1] if len(rowpp) > 1 else 0
                ppline_idx = 2
            else:
                ppline_idx = 1
        row = rows[y]
        for x in range(GBW):
            if params.usar_skip and rellenar_skip is not None and \
                    rellenar_skip.get(x, y):
                bit = 0
            else:
                if plantilla == 0:
                    CONTEXT = out_byte & 0x000F
                    CONTEXT |= get_img(x + g0, y + g1) << 4
                    CONTEXT |= (pd >> 8) & 0x03E0
                    CONTEXT |= get_img(x + g2, y + g3) << 10
                    CONTEXT |= get_img(x + g4, y + g5) << 11
                    CONTEXT |= (ppd >> 2) & 0x7000
                    CONTEXT |= get_img(x + g6, y + g7) << 15
                elif plantilla == 1:
                    CONTEXT = out_byte & 0x0007
                    CONTEXT |= get_img(x + g0, y + g1) << 3
                    CONTEXT |= (pd >> 9) & 0x01F0
                    CONTEXT |= (ppd >> 4) & 0x1E00
                elif plantilla == 2:
                    CONTEXT = out_byte & 0x0003
                    CONTEXT |= get_img(x + g0, y + g1) << 2
                    CONTEXT |= (pd >> 11) & 0x0078
                    CONTEXT |= (ppd >> 7) & 0x0380
                else:
                    CONTEXT = out_byte & 0x000F
                    CONTEXT |= get_img(x + g0, y + g1) << 4
                    CONTEXT |= (pd >> 9) & 0x03E0
                bit = arith.decodificar(stats, CONTEXT)
            pd = (pd << 1) & 0xFFFFFFFF
            ppd = (ppd << 1) & 0xFFFFFFFF
            out_byte = ((out_byte << 1) | bit) & 0xFF
            bits_rest -= 1
            if bit:
                row[x >> 3] |= 1 << (7 - (x & 7))
            if bits_rest == 0:
                bits_rest = 8
                if x + 9 < GBW and rowprev is not None:
                    if pline_idx < len(rowprev):
                        pd |= rowprev[pline_idx]
                    pline_idx += 1
                    if rowpp is not None:
                        if ppline_idx < len(rowpp):
                            ppd |= rowpp[ppline_idx]
                        ppline_idx += 1
    for y in range(GBH):
        imagen.datos[y * imagen.stride:(y + 1) * imagen.stride] = rows[y]
    imagen._mascarar_borde()
    return stats


def _decodificar_generico_mmr(datos, w, h):
    """Decodifica MMR (T.6) en un Bitmap 1=negro con ``ccitt.py``."""
    try:
        import ccitt
    except Exception as exc:  # pragma: no cover
        raise JBIG2Error('MMR requiere ccitt.py: %s' % exc)
    res = ccitt.decodificar(bytes(datos), k=-1, columns=w, rows=h,
                            black_is1=True, end_of_block=False)
    b = Bitmap(w, h)
    filas = res.bytes_por_fila if hasattr(res, 'bytes_por_fila') else (w + 7) // 8
    datos_out = res.datos
    # ccitt empaqueta cada fila en ceil(w/8) bytes (o los que diga res);
    # nuestro Bitmap usa el mismo stride.
    if filas == b.stride:
        b.datos[:] = datos_out[:b.stride * h]
    else:
        for y in range(h):
            for x in range(w):
                bit = 0
                idx = y * filas + (x >> 3)
                if idx < len(datos_out):
                    bit = (datos_out[idx] >> (7 - (x & 7))) & 1
                if bit:
                    b.set(x, y, 1)
    b._mascarar_borde()
    return b


def decodificar_region_generica(datos_segmento, filas_override=None,
                                imagen_previa=None):
    """Decodifica un segmento genérico inmediato/intermedio (7.4.6).

    Devuelve ``(bitmap, x, y, op, flags, resto_datos)``; si ``imagen_previa``
    se pasa, se decodifica sobre ella (uso interno de diccionarios).
    """
    w, h, x, y, op_flags = _leer_region_info(datos_segmento)
    if filas_override is not None and filas_override <= h:
        h = filas_override
    if w > 1000000 or h > 1000000:
        raise JBIG2Error('región genérica absurda %dx%d' % (w, h))
    d = datos_segmento
    if len(d) < 18:
        raise JBIG2Error('segmento genérico sin flags (%d)' % len(d))
    seg_flags = d[17]
    if (seg_flags >> 5) & 1:
        raise JBIG2NoSoportado('GBAT de 12 píxeles (T.88 enmienda 2)')
    mmr = seg_flags & 1
    plantilla = (seg_flags & 6) >> 1
    tpgdon = (seg_flags & 8) >> 3
    usar_skip = (seg_flags & 16) >> 4
    if mmr:
        gbat = None
        off = 18
    else:
        gbat_bytes = 8 if plantilla == 0 else 2
        if len(d) < 18 + gbat_bytes:
            raise JBIG2Error('segmento genérico sin GBAT')
        raw = d[18:18 + gbat_bytes]
        gbat = [0] * 8
        for i in range(0, gbat_bytes, 2):
            gbat[i] = _s8(raw[i])
            gbat[i + 1] = _s8(raw[i + 1])
        off = 18 + gbat_bytes
    if usar_skip:
        raise JBIG2NoSoportado('región genérica con USESKIP/SKIP')
    cuerpo = d[off:]
    if imagen_previa is not None:
        bmp = imagen_previa
    else:
        bmp = Bitmap(w, h)
    if mmr:
        # En diccionarios (imagen_previa) con MMR no se usa este camino
        m = _decodificar_generico_mmr(cuerpo, w, h)
        if imagen_previa is not None:
            return m, x, y, op_flags & 7, op_flags, b''
        return m, x, y, op_flags & 7, op_flags, b''
    params = _ParamsGenerico(0, plantilla, tpgdon, 0, gbat)
    arith = MqJbig2(cuerpo)
    _decodificar_generico_arith(bmp, arith, params)
    return bmp, x, y, op_flags & 7, op_flags, b''


# ---------------------------------------------------------------------------
# Refinamiento genérico (7.4.7)
# ---------------------------------------------------------------------------

def decodificar_refinamiento(imagen, arith, referencia, dx, dy, plantilla=0,
                             grat=None, stats=None, tpgron=0):
    """Decodifica una región de refinamiento genérica sobre ``imagen``.

    ``referencia`` es un ``Bitmap``; ``dx``, ``dy`` = GRREFERENCEDX/Y;
    ``plantilla`` 0/1; ``grat`` (4 bytes con signo) se usa con plantilla 0.
    ``tpgron`` distinto de 0 no se implementa.
    """
    if tpgron:
        raise JBIG2NoSoportado('TPGRON=1 en refinamiento genérico')
    if stats is None:
        stats = bytearray(1 << (10 if plantilla else 13))
    if grat is None:
        grat = [0, 0, 0, 0]
    else:
        grat = [_s8(x) for x in grat]
    g0, g1, g2, g3 = (grat + [0, 0, 0, 0])[:4]
    GRW, GRH = imagen.w, imagen.h
    ref = referencia

    def rget(rx, ry):
        return ref.get(rx, ry) if ref is not None else 0

    if plantilla == 0:
        for y in range(GRH):
            for x in range(GRW):
                CONTEXT = 0
                CONTEXT |= imagen.get(x - 1, y) << 0
                CONTEXT |= imagen.get(x + 1, y - 1) << 1
                CONTEXT |= imagen.get(x, y - 1) << 2
                CONTEXT |= imagen.get(x + g0, y + g1) << 3
                CONTEXT |= rget(x - dx + 1, y - dy + 1) << 4
                CONTEXT |= rget(x - dx, y - dy + 1) << 5
                CONTEXT |= rget(x - dx - 1, y - dy + 1) << 6
                CONTEXT |= rget(x - dx + 1, y - dy) << 7
                CONTEXT |= rget(x - dx, y - dy) << 8
                CONTEXT |= rget(x - dx - 1, y - dy) << 9
                CONTEXT |= rget(x - dx + 1, y - dy - 1) << 10
                CONTEXT |= rget(x - dx, y - dy - 1) << 11
                CONTEXT |= rget(x - dx + g2, y - dy + g3) << 12
                bit = arith.decodificar(stats, CONTEXT)
                if bit:
                    imagen.set(x, y, 1)
    else:
        for y in range(GRH):
            for x in range(GRW):
                CONTEXT = 0
                CONTEXT |= imagen.get(x - 1, y) << 0
                CONTEXT |= imagen.get(x + 1, y - 1) << 1
                CONTEXT |= imagen.get(x, y - 1) << 2
                CONTEXT |= imagen.get(x - 1, y - 1) << 3
                CONTEXT |= rget(x - dx + 1, y - dy + 1) << 4
                CONTEXT |= rget(x - dx, y - dy + 1) << 5
                CONTEXT |= rget(x - dx + 1, y - dy) << 6
                CONTEXT |= rget(x - dx, y - dy) << 7
                CONTEXT |= rget(x - dx - 1, y - dy) << 8
                CONTEXT |= rget(x - dx, y - dy - 1) << 9
                bit = arith.decodificar(stats, CONTEXT)
                if bit:
                    imagen.set(x, y, 1)
    return stats


def decodificar_region_refinamiento(datos_segmento, referencia, arith=None):
    """Decodifica un segmento de refinamiento genérico (40/42/43)."""
    w, h, x, y, op_flags = _leer_region_info(datos_segmento)
    if len(datos_segmento) < 18:
        raise JBIG2Error('segmento de refinamiento truncado')
    seg_flags = datos_segmento[17]
    if seg_flags & 0xFC:
        pass  # bits reservados; se ignoran
    plantilla = seg_flags & 1
    tpgron = 1 if (seg_flags & 2) else 0
    off = 18
    grat = [0, 0, 0, 0]
    if not plantilla:
        if len(datos_segmento) < 22:
            raise JBIG2Error('refinamiento sin GRAT')
        grat = [_s8(x) for x in datos_segmento[off:off + 4]]
        off += 4
    cuerpo = datos_segmento[off:]
    if arith is None:
        arith = MqJbig2(cuerpo)
    img = Bitmap(w, h)
    stats = decodificar_refinamiento(img, arith, referencia, 0, 0,
                                     plantilla, grat, None, tpgron)
    return img, x, y, op_flags & 7, op_flags, stats, arith


# ---------------------------------------------------------------------------
# Diccionarios de símbolos (7.4.2) y regiones de texto (7.4.3)
# ---------------------------------------------------------------------------

class _EstadoTexto:
    """Contextos aritméticos persistentes de una región/diccionario."""
    __slots__ = ('IADT', 'IAFS', 'IADS', 'IAIT', 'IAID', 'IARI',
                 'IARDW', 'IARDH', 'IARDX', 'IARDY')

    def __init__(self, nsyms, con_refinamiento=True):
        self.IADT = _nuevo_ctx_int()
        self.IAFS = _nuevo_ctx_int()
        self.IADS = _nuevo_ctx_int()
        self.IAIT = _nuevo_ctx_int()
        largo = 0
        while (1 << largo) < max(1, nsyms):
            largo += 1
        self.IAID = ContextoIAID(min(largo, 31))
        self.IARI = _nuevo_ctx_int()
        self.IARDW = _nuevo_ctx_int()
        self.IARDH = _nuevo_ctx_int()
        self.IARDX = _nuevo_ctx_int()
        self.IARDY = _nuevo_ctx_int()


def decodificar_texto(arith, params, dicts, imagen, estado, gr_stats,
                      sbrat=None):
    """Decodifica una región de texto aritmética (6.4) sobre ``imagen``.

    ``params`` es un dict con las claves de flags ya interpretadas;
    ``dicts`` lista de listas de ``Bitmap``; ``estado`` un ``_EstadoTexto``;
    ``gr_stats`` el array de contextos de refinamiento compartido.
    Devuelve ``gr_stats``.
    """
    sbhuff = params.get('SBHUFF', 0)
    if sbhuff:
        raise JBIG2NoSoportado('región de texto con SBHUFF=1')
    sbnum = params['SBNUMINSTANCES']
    sbref = params.get('SBREFINE', 0)
    sbstrips = params.get('SBSTRIPS', 1)
    refcorner = params.get('REFCORNER', 0)
    transposed = params.get('TRANSPOSED', 0)
    combop = params.get('SBCOMBOP', COMP_OR)
    defpixel = params.get('SBDEFPIXEL', 0)
    dsoffset = params.get('SBDSOFFSET', 0)
    sbrtemplate = params.get('SBRTEMPLATE', 0)
    if sbrat is None:
        sbrat = [0, 0, 0, 0]
    sbrat = [_s8(x) for x in sbrat]
    imagen.limpiar(defpixel)
    nsyms = sum(len(d) for d in dicts)
    # lista plana de glifos
    glifos = []
    for d in dicts:
        glifos.extend(d)

    stript, oob = _decodificar_entero(arith, estado.IADT)
    if oob:
        raise JBIG2Error('STRIPT fuera de rango')
    stript *= -sbstrips
    firsts = 0
    ninstances = 0
    first_symbol = True
    curs = 0
    while ninstances < sbnum:
        dt, oob = _decodificar_entero(arith, estado.IADT)
        if oob:
            raise JBIG2Error('DT fuera de rango')
        dt *= sbstrips
        stript += dt
        first_symbol = True
        while True:
            if first_symbol:
                dfs, oob = _decodificar_entero(arith, estado.IAFS)
                if oob:
                    raise JBIG2Error('DFS fuera de rango')
                firsts += dfs
                curs = firsts
                first_symbol = False
            else:
                if ninstances > sbnum:
                    break
                ids, oob = _decodificar_entero(arith, estado.IADS)
                if oob:
                    break  # fin de franja
                curs += ids + dsoffset
            if sbstrips == 1:
                curt = 0
            else:
                curt, oob = _decodificar_entero(arith, estado.IAIT)
                if oob:
                    raise JBIG2Error('CURT fuera de rango')
            T = stript + curt
            ID = estado.IAID.decodificar(arith)
            IB = glifos[ID] if 0 <= ID < len(glifos) else None
            if sbref:
                RI, oob = _decodificar_entero(arith, estado.IARI)
                if oob:
                    raise JBIG2Error('RI fuera de rango')
            else:
                RI = 0
            if RI:
                RDW, oob1 = _decodificar_entero(arith, estado.IARDW)
                RDH, oob2 = _decodificar_entero(arith, estado.IARDH)
                RDX, oob3 = _decodificar_entero(arith, estado.IARDX)
                RDY, oob4 = _decodificar_entero(arith, estado.IARDY)
                if oob1 or oob2 or oob3 or oob4:
                    raise JBIG2Error('refinamiento de texto fuera de rango')
                if IB is not None:
                    nw = IB.w + RDW
                    nh = IB.h + RDH
                    if nw < 0 or nh < 0:
                        raise JBIG2Error('glifo refinado de tamaño negativo')
                    refimg = Bitmap(nw, nh)
                    if gr_stats is None:
                        gr_stats = bytearray(1 << (10 if sbrtemplate else 13))
                    gr_stats = decodificar_refinamiento(
                        refimg, arith, IB, (RDW >> 1) + RDX,
                        (RDH >> 1) + RDY, sbrtemplate, sbrat, gr_stats)
                    IB = refimg
            if (not transposed) and refcorner > 1 and IB is not None:
                curs += IB.w - 1
            elif transposed and not (refcorner & 1) and IB is not None:
                curs += IB.h - 1
            S = curs
            if not transposed:
                if refcorner == 0:
                    x, y = S, T
                elif refcorner == 1:
                    x, y = (S - IB.w + 1 if IB else S + 1), T
                elif refcorner == 2:
                    x, y = S, (T - IB.h + 1 if IB else T + 1)
                else:
                    x, y = ((S - IB.w + 1 if IB else S + 1),
                            (T - IB.h + 1 if IB else T + 1))
            else:
                if refcorner == 0:
                    x, y = T, S
                elif refcorner == 1:
                    x, y = (T - IB.w + 1 if IB else T + 1), S
                elif refcorner == 2:
                    x, y = T, (S - IB.h + 1 if IB else S + 1)
                else:
                    x, y = ((T - IB.w + 1 if IB else T + 1),
                            (S - IB.h + 1 if IB else S + 1))
            if IB is not None:
                imagen.componer(IB, x, y, combop)
                if (not transposed) and refcorner < 2:
                    curs += IB.w - 1
                elif transposed and (refcorner & 1):
                    curs += IB.h - 1
            ninstances += 1
            if ninstances >= sbnum:
                break
    return gr_stats


def decodificar_diccionario_simbolos(datos_segmento, dicts_entrada,
                                     resultados_por_num=None):
    """Decodifica un diccionario de símbolos (segmento tipo 0).

    Devuelve lista de ``Bitmap`` exportados.  Soporta ``SDHUFF=0`` y
    ``SDREFAGG=0/1`` (agregado de una instancia por refinamiento; el
    agregado de varias instancias usa la región de texto aritmética).
    """
    d = datos_segmento
    if len(d) < 10:
        raise JBIG2Error('diccionario de símbolos truncado')
    flags = _u16(d, 0)
    sdhuff = flags & 1
    sdrefagg = (flags >> 1) & 1
    sdtemplate = (flags >> 10) & 3
    sdrtemplate = (flags >> 12) & 1
    if sdhuff:
        raise JBIG2NoSoportado('diccionario de símbolos con SDHUFF=1')
    if flags & 0x0100:
        raise JBIG2NoSoportado('contextos genéricos retenidos en diccionario')
    if flags & 0x000c or flags & 0x0030:
        # bits de tablas Huffman no nulos con SDHUFF=0: inválido
        pass
    sdat_bytes = 8 if sdtemplate == 0 else 2
    if len(d) < 2 + sdat_bytes:
        raise JBIG2Error('diccionario sin SDAT')
    sdat = [_s8(x) for x in d[2:2 + sdat_bytes]]
    gbat = [0] * 8
    gbat[:len(sdat)] = sdat
    off = 2 + sdat_bytes
    sdrat = [0, 0, 0, 0]
    if sdrefagg and not sdrtemplate:
        if len(d) < off + 4:
            raise JBIG2Error('diccionario sin SDRAT')
        sdrat = [_s8(x) for x in d[off:off + 4]]
        off += 4
    if len(d) < off + 8:
        raise JBIG2Error('diccionario sin recuentos de símbolos')
    numex = _u32(d, off)
    numnew = _u32(d, off + 4)
    off += 8
    insyms = []
    for dic in dicts_entrada:
        insyms.extend(dic)
    ninsyms = len(insyms)
    if numnew > 1000000 or numex > 2000000:
        raise JBIG2Error('diccionario con recuentos absurdo (%d/%d)' % (numex, numnew))
    cuerpo = d[off:]
    arith = MqJbig2(cuerpo)
    IADH = _nuevo_ctx_int()
    IADW = _nuevo_ctx_int()
    IAEX = _nuevo_ctx_int()
    IAAI = _nuevo_ctx_int()
    total_syms = ninsyms + numnew
    largo = 0
    while (1 << largo) < max(1, total_syms):
        largo += 1
    iaid = ContextoIAID(min(largo, 31))
    iardx = _nuevo_ctx_int()
    iardy = _nuevo_ctx_int()
    # Contextos de texto/agregado si SDREFAGG
    if sdrefagg:
        tparams = {'SBHUFF': 0, 'SBREFINE': 1, 'SBSTRIPS': 1,
                   'SBDEFPIXEL': 0, 'SBCOMBOP': COMP_OR, 'TRANSPOSED': 0,
                   'REFCORNER': 0, 'SBDSOFFSET': 0,
                   'SBRTEMPLATE': sdrtemplate}
        estado_txt = _EstadoTexto(total_syms)
        gr_stats = bytearray(1 << (10 if sdrtemplate else 13))
    else:
        tparams = None
        estado_txt = None
        gr_stats = None
    gb_stats = bytearray({0: 1 << 16, 1: 1 << 13, 2: 1 << 10,
                          3: 1 << 10}[sdtemplate])
    nuevos = []
    hcheight = 0
    nsymsdecoded = 0
    while nsymsdecoded < numnew:
        hcdh, oob = _decodificar_entero(arith, IADH)
        if oob:
            raise JBIG2Error('HCDH fuera de rango')
        hcheight += hcdh
        if hcheight < 0:
            raise JBIG2Error('altura de clase negativa')
        symwidth = 0
        while True:
            dw, oob = _decodificar_entero(arith, IADW)
            if oob:
                break
            if nsymsdecoded >= numnew:
                break
            symwidth += dw
            if symwidth < 0:
                raise JBIG2Error('ancho de símbolo negativo')
            if nsymsdecoded >= numnew:
                break
            if symwidth > 65535 or hcheight > 65535:
                raise JBIG2Error('símbolo demasiado grande')
            if not sdrefagg:
                img = Bitmap(symwidth, hcheight)
                p = _ParamsGenerico(0, sdtemplate, 0, 0, gbat)
                gb_stats = _decodificar_generico_arith(img, arith, p,
                                                       gb_stats)
                nuevos.append(img)
            else:
                nref, oob = _decodificar_entero(arith, IAAI)
                if oob or nref <= 0:
                    raise JBIG2Error('número de instancias agregadas inválido')
                if nref > 1:
                    # region de texto compuesta de símbolos de entrada/nuevos
                    dicts_agg = [insyms, nuevos]
                    imagen = Bitmap(symwidth, hcheight)
                    tparams['SBNUMINSTANCES'] = nref
                    # un estado de texto por diccionario: se comparte
                    gr_stats = decodificar_texto(
                        arith, tparams, dicts_agg, imagen, estado_txt,
                        gr_stats, sdrat)
                    nuevos.append(imagen)
                else:
                    rid = iaid.decodificar(arith)
                    rdx, oob1 = _decodificar_entero(arith, iardx)
                    rdy, oob2 = _decodificar_entero(arith, iardy)
                    if oob1 or oob2:
                        raise JBIG2Error('refinamiento de símbolo fuera de rango')
                    if rid < ninsyms:
                        ref = insyms[rid]
                    else:
                        idxn = rid - ninsyms
                        ref = nuevos[idxn] if idxn < len(nuevos) else None
                    img = Bitmap(symwidth, hcheight)
                    gr_stats = decodificar_refinamiento(
                        img, arith, ref, rdx, rdy, sdrtemplate, sdrat,
                        gr_stats)
                    nuevos.append(img)
            nsymsdecoded += 1
    # Exportar símbolos: runs alternos (no exportado / exportado)
    exportados = []
    i = 0
    exflag = 0
    limite = ninsyms + numnew
    todos = insyms + nuevos
    runs_vacios = 0
    while i < limite:
        run, oob = _decodificar_entero(arith, IAEX)
        if oob:
            raise JBIG2Error('EXRUNLENGTH fuera de rango')
        if run < 0:
            raise JBIG2Error('run de exportación negativo')
        if run > limite - i:
            run = limite - i
        if run == 0:
            runs_vacios += 1
            if runs_vacios > 64:
                raise JBIG2Error('demasiados runs vacíos al exportar símbolos')
        else:
            runs_vacios = 0
        if exflag:
            for k in range(run):
                if len(exportados) < numex and i + k < len(todos):
                    exportados.append(todos[i + k])
        i += run
        exflag ^= 1
    return exportados


# ---------------------------------------------------------------------------
# Página y decodificador de flujo
# ---------------------------------------------------------------------------

@dataclass
class PaginaJBIG2:
    numero: int = 0
    ancho: int = 0
    alto: int = 0
    alto_infinito: bool = False
    flags: int = 0
    xres: int = 0
    yres: int = 0
    franjas: bool = False
    tam_franja: int = 0
    end_row: int = 0
    imagen: Bitmap | None = None
    defecto: int = 0
    completada: bool = False
    comp_op_defecto: int = COMP_OR

    def asegurar_alto(self, alto):
        if self.imagen is None:
            return
        if alto > self.imagen.h:
            if alto > 200000:
                raise JBIG2Error('página demasiado alta (%d)' % alto)
            self.imagen.crecer(alto, self.defecto)


class _Decodificador:
    def __init__(self, max_pixeles=None):
        self.resultados = {}     # numero segmento -> lista Bitmap | Bitmap
        self.dicts_por_num = {}
        self.paginas = {}
        self.orden_paginas = []
        self.pagina_actual = None
        self.max_pixeles = max_pixeles
        self.advertencias = []
        self.total_pixeles = 0
        self.ignorar_pagina = False

    def _limitar(self, w, h):
        if w <= 0 or h <= 0:
            return
        self.total_pixeles += w * h
        if self.max_pixeles is not None and self.total_pixeles > self.max_pixeles:
            raise JBIG2Error('JBIG2 excede max_pixeles=%d' % self.max_pixeles)
        if w > 1000000 or h > 1000000:
            raise JBIG2Error('región JBIG2 absurda %dx%d' % (w, h))

    def _nueva_pagina(self, seg, d):
        if len(d) < 19:
            raise JBIG2Error('PageInfo truncado')
        w = _u32(d, 0)
        h = _u32(d, 4)
        xr = _u32(d, 8)
        yr = _u32(d, 12)
        flags = d[16]
        if flags & 0x80:
            raise JBIG2NoSoportado('página JBIG2 en color (color segments)')
        striping = _i16(d, 17)
        franjas = bool(striping & 0x8000)
        tam_franja = (striping & 0x7FFF) if franjas else 0
        alto_inf = (h == INS_INFINITO)
        if alto_inf:
            if not franjas:
                franjas = True
                tam_franja = 0x7FFF
            # el alto final se decide dinámicamente
            alto_init = 0
        else:
            alto_init = h
        self._limitar(w, alto_init if alto_init else 1)
        defecto = 1 if (flags & 4) else 0
        # operador por defecto: bits 3-4? En jbig2dec los segmentos traen su
        # propio operador; usamos OR por defecto y respetamos el de cada región.
        compdef = (flags >> 3) & 3
        if compdef > 4:
            compdef = COMP_OR
        p = PaginaJBIG2(numero=seg.pagina, ancho=w, alto=(h if not alto_inf else 0),
                        alto_infinito=alto_inf, flags=flags, xres=xr,
                        yres=yr, franjas=franjas, tam_franja=tam_franja,
                        imagen=Bitmap(w, alto_init, defecto), defecto=defecto,
                        comp_op_defecto=compdef)
        self.paginas[seg.pagina] = p
        self.orden_paginas.append(seg.pagina)
        self.pagina_actual = p

    def _componer_en_pagina(self, img, x, y, op):
        p = self.pagina_actual
        if p is None:
            # buscar página por asociación del segmento actual? se usa la
            # última página creada
            if self.orden_paginas:
                p = self.paginas[self.orden_paginas[-1]]
            else:
                raise JBIG2Error('región sin PageInfo previo')
        if p.imagen is None:
            return
        # crecimiento si la página es de alto infinito (franjas)
        if p.alto_infinito:
            alto_necesario = y + img.h
            if p.end_row > 0:
                alto_necesario = max(alto_necesario, min(p.end_row, y + img.h))
            if y >= 0x7FFFFFFF:
                return
            # limitar el crecimiento al final de la franja conocida si existe
            if p.franjas and p.end_row == 0 and p.tam_franja > 0:
                # hasta nueva orden, crecer por la región
                pass
            if alto_necesario > p.imagen.h:
                self._limitar(0, 0)
                p.asegurar_alto(alto_necesario)
        elif y >= p.alto:
            return
        p.imagen.componer(img, x, y, op)

    def _buscar_referencia(self, seg):
        # Regla de jbig2dec: primer segmento referido con resultado Bitmap
        for ref in seg.referidos:
            r = self.resultados.get(ref)
            if isinstance(r, Bitmap):
                return r
        return None

    def _dicts_referidos(self, seg):
        out = []
        for ref in seg.referidos:
            r = self.resultados.get(ref)
            if isinstance(r, list):
                out.append(r)
        return out

    def procesar_segmentos(self, segs, es_global=False):
        for seg in segs:
            t = seg.tipo
            if seg.diferido:
                # Los segmentos diferidos se retienen hasta ser referidos; en
                # PDF los globales suelen ser diferidos/non-retain.  Se procesan
                # igualmente si no son inmediatos.
                pass
            if t == SEG_INFO_PAGINA:
                if es_global:
                    # Un PageInfo en globales es raro; se ignora su página
                    continue
                self._nueva_pagina(seg, seg.datos)
            elif t == SEG_FIN_PAGINA:
                if self.pagina_actual is not None:
                    self.pagina_actual.completada = True
            elif t == SEG_FIN_FRANJA:
                if self.pagina_actual is not None and len(seg.datos) >= 4:
                    fin = _u32(seg.datos, 0)
                    self.pagina_actual.end_row = fin
                    if self.pagina_actual.alto_infinito:
                        self.pagina_actual.asegurar_alto(min(fin, 200000))
            elif t == SEG_FIN_FICHERO:
                # fin de fichero lógico; en PDF puede haber más segmentos de
                # página después? Normalmente termina el stream.
                pass
            elif t == SEG_DICCIONARIO_SIMBOLOS:
                dicts = self._dicts_referidos(seg)
                try:
                    res = decodificar_diccionario_simbolos(seg.datos, dicts,
                                                           self.resultados)
                except JBIG2NoSoportado as exc:
                    self.advertencias.append('segmento %d: %s' % (seg.numero, exc))
                    res = []
                self.resultados[seg.numero] = res
                self.dicts_por_num[seg.numero] = res
            elif t in (SEG_GENERICO_INTERMEDIO, SEG_GENERICO_INMEDIATO,
                       SEG_GENERICO_INMEDIATO_SIN_PERDIDA):
                if len(seg.datos) < 18:
                    raise JBIG2Error('segmento genérico %d truncado' % seg.numero)
                filas = None  # segment rows no implementado por ahora
                gw, gh = _u32(seg.datos, 0), _u32(seg.datos, 4)
                self._limitar(gw, gh)
                try:
                    img, x, y, op, oflags, _ = decodificar_region_generica(
                        seg.datos, filas)
                except JBIG2NoSoportado as exc:
                    self.advertencias.append('segmento %d: %s' % (seg.numero, exc))
                    continue
                if seg.numero not in self.resultados or t == SEG_GENERICO_INTERMEDIO:
                    pass
                if t == SEG_GENERICO_INTERMEDIO:
                    self.resultados[seg.numero] = img
                else:
                    if not es_global:
                        self._componer_en_pagina(img, x, y, op)
                    # se conserva por si un refinamiento lo referencia
                    self.resultados[seg.numero] = img
            elif t in (SEG_REFINAMIENTO_INTERMEDIO,
                       SEG_REFINAMIENTO_INMEDIATO,
                       SEG_REFINAMIENTO_INMEDIATO_SIN_PERDIDA):
                ref = self._buscar_referencia(seg)
                if ref is None:
                    ref = self.pagina_actual.imagen if self.pagina_actual else None
                if ref is None:
                    raise JBIG2Error('refinamiento sin imagen de referencia')
                rw, rh = _u32(seg.datos, 0), _u32(seg.datos, 4)
                self._limitar(rw, rh)
                if rw > 1000000 or rh > 1000000:
                    raise JBIG2Error('refinamiento absurdo %dx%d' % (rw, rh))
                try:
                    img, x, y, op, oflags, stats, arith = \
                        decodificar_region_refinamiento(seg.datos, ref)
                except JBIG2NoSoportado as exc:
                    self.advertencias.append('segmento %d: %s' % (seg.numero, exc))
                    continue
                if t == SEG_REFINAMIENTO_INTERMEDIO:
                    self.resultados[seg.numero] = img
                else:
                    if not es_global:
                        self._componer_en_pagina(img, x, y, op)
                    self.resultados[seg.numero] = img
            elif t in (SEG_TEXTO_INTERMEDIO, SEG_TEXTO_INMEDIATO,
                       SEG_TEXTO_INMEDIATO_SIN_PERDIDA):
                try:
                    img, x, y, op, oflags = self._decodificar_seg_texto(seg)
                except JBIG2NoSoportado as exc:
                    self.advertencias.append('segmento %d: %s' % (seg.numero, exc))
                    continue
                if t == SEG_TEXTO_INTERMEDIO:
                    self.resultados[seg.numero] = img
                else:
                    if not es_global:
                        self._componer_en_pagina(img, x, y, op)
                    self.resultados[seg.numero] = img
            elif t in (SEG_DICCIONARIO_PATRONES, SEG_MEDIOTONO_INTERMEDIO,
                       SEG_MEDIOTONO_INMEDIATO,
                       SEG_MEDIOTONO_INMEDIATO_SIN_PERDIDA):
                self.advertencias.append(
                    'segmento %d tipo %d (patrones/mediotono) no implementado'
                    % (seg.numero, t))
            elif t in (SEG_PERFILES, SEG_TABLAS, SEG_EXTENSION,
                       SEG_PALETA_COLOR):
                pass
            else:
                self.advertencias.append('segmento %d tipo %d desconocido'
                                         % (seg.numero, t))

    def _decodificar_seg_texto(self, seg):
        d = seg.datos
        if len(d) < 17:
            raise JBIG2Error('TextRegion truncado')
        w, h, x, y, rflags = _leer_region_info(d)
        if rflags & 8:
            raise JBIG2NoSoportado('región de texto en color')
        off = 17
        if len(d) < off + 2:
            raise JBIG2Error('TextRegion sin flags')
        flags = _u16(d, off)
        off += 2
        sbhuff = flags & 1
        sbref = (flags >> 1) & 1
        logsbstrips = (flags & 0x000C) >> 2
        sbstrips = 1 << logsbstrips
        refcorner = (flags & 0x0030) >> 4
        transposed = 1 if (flags & 0x0040) else 0
        sbcombop = (flags & 0x0180) >> 7
        sbdefpixel = 1 if (flags & 0x0200) else 0
        dsoffset = (flags & 0x7C00) >> 10
        if dsoffset > 0x0F:
            dsoffset -= 0x20
        sbrtemplate = 1 if (flags & 0x8000) else 0
        if sbhuff:
            raise JBIG2NoSoportado('TextRegion con SBHUFF=1')
        sbrat = [0, 0, 0, 0]
        if sbref and not sbrtemplate:
            if len(d) < off + 4:
                raise JBIG2Error('TextRegion sin SBRAT')
            sbrat = [_s8(v) for v in d[off:off + 4]]
            off += 4
        if len(d) < off + 4:
            raise JBIG2Error('TextRegion sin SBNUMINSTANCES')
        numinst = _u32(d, off)
        off += 4
        if numinst > 10000000:
            raise JBIG2Error('TextRegion con %d instancias absurdo' % numinst)
        dicts = self._dicts_referidos(seg)
        nsyms = sum(len(dd) for dd in dicts)
        cuerpo = d[off:]
        arith = MqJbig2(cuerpo)
        estado = _EstadoTexto(nsyms)
        gr_stats = bytearray(1 << (10 if sbrtemplate else 13))
        params = {
            'SBHUFF': 0, 'SBREFINE': sbref, 'SBSTRIPS': sbstrips,
            'REFCORNER': refcorner, 'TRANSPOSED': transposed,
            'SBCOMBOP': sbcombop, 'SBDEFPIXEL': sbdefpixel,
            'SBDSOFFSET': dsoffset, 'SBRTEMPLATE': sbrtemplate,
            'SBNUMINSTANCES': numinst,
        }
        self._limitar(w, h)
        img = Bitmap(w, h)
        gr_stats = decodificar_texto(arith, params, dicts, img, estado,
                                     gr_stats, sbrat)
        return img, x, y, rflags & 7, rflags


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------

@dataclass
class ResultadoJBIG2:
    ancho: int = 0
    alto: int = 0
    stride: int = 0
    datos: bytes = b''
    pixeles: bytes = b''
    bitmap: Bitmap | None = None
    componentes: list = field(default_factory=list)
    paginas: list = field(default_factory=list)
    n_paginas: int = 0
    bpc: int = 1
    invertido: bool = True
    advertencias: list = field(default_factory=list)
    segmentos: list = field(default_factory=list)
    diccionarios: dict = field(default_factory=dict)
    resumen: dict = field(default_factory=dict)


def normalizar_parametros(params):
    """Normaliza ``/DecodeParms`` de JBIG2Decode (dict con o sin ``/``)."""
    out = {}
    if params is None:
        return out
    if not isinstance(params, dict):
        return out
    for k, v in params.items():
        if isinstance(k, bytes):
            k = k.decode('latin-1')
        k = str(k)
        if k.startswith('/'):
            k = k[1:]
        if k == 'JBIG2Globals' and isinstance(v, (bytes, bytearray, memoryview)):
            v = bytes(v)
        elif isinstance(v, (bytes, bytearray)):
            try:
                v = v.decode('latin-1')
            except Exception:
                pass
        out[k] = v
    return out


def es_jbig2(datos, parametros=None):
    """Heurística: cabecera de segmento plausible (tipo de página/diccionario)."""
    if not datos or len(datos) < 11:
        return False
    try:
        segs = parsear_segmentos(bytes(datos)[:4096])
    except Exception:
        return False
    for s in segs:
        if s.tipo in (SEG_INFO_PAGINA, SEG_DICCIONARIO_SIMBOLOS,
                      SEG_GENERICO_INMEDIATO, SEG_GENERICO_INMEDIATO_SIN_PERDIDA,
                      SEG_TEXTO_INMEDIATO, SEG_TEXTO_INMEDIATO_SIN_PERDIDA):
            return True
    return False


def decodificar_jbig2(datos, decode_parms=None, *, globales=None,
                      invertir=True, max_pixeles=None, pagina=None):
    """Decodifica un stream JBIG2 (``JBIG2Decode``) y devuelve ``ResultadoJBIG2``.

    - ``datos``: segmentos de página (o un JBIG2 completo).
    - ``globales``: bytes del stream global (``/JBIG2Globals``); si es None
      se mira ``decode_parms['JBIG2Globals']``.
    - ``invertir``: True (convención PDF: bit 1 = blanco) o False (bitmap
      interno JBIG2: bit 1 = negro).
    - ``pagina``: número de página a devolver (None = primera por orden de
      aparición de PageInfo).
    - ``max_pixeles``: tope opcional de píxeles totales entre regiones.
    """
    d = bytes(datos)
    parms = normalizar_parametros(decode_parms)
    if globales is None:
        g = parms.get('JBIG2Globals')
        globales = bytes(g) if isinstance(g, (bytes, bytearray, memoryview)) else None
    dec = _Decodificador(max_pixeles=max_pixeles)
    segs_globales = []
    if globales:
        segs_globales = parsear_segmentos(globales)
        dec.procesar_segmentos(segs_globales, es_global=True)
    segs_pagina = parsear_segmentos(d)
    dec.procesar_segmentos(segs_pagina, es_global=False)
    # elegir página
    p = None
    if pagina is not None:
        p = dec.paginas.get(pagina)
        if p is None and isinstance(pagina, int) and 0 <= pagina < len(dec.orden_paginas):
            p = dec.paginas[dec.orden_paginas[pagina]]
    elif dec.orden_paginas:
        p = dec.paginas[dec.orden_paginas[0]]
    elif dec.pagina_actual is not None:
        p = dec.pagina_actual
    if p is None or p.imagen is None:
        raise JBIG2Error('JBIG2 sin PageInfo/página decodificable')
    bmp = p.imagen
    # si la página tenía alto infinito y nunca se tocó, usar tamaño de franja
    alto = bmp.h if bmp.h else (p.tam_franja if p.tam_franja else 0)
    if alto and bmp.h != alto:
        bmp.crecer(alto, p.defecto)
    datos_pdf = bmp.bytes_pdf(invertir)
    paginas = []
    for num in dec.orden_paginas:
        q = dec.paginas[num]
        paginas.append({
            'numero': num, 'ancho': q.ancho, 'alto': q.imagen.h if q.imagen else 0,
            'bitmap': q.imagen,
            'datos': q.imagen.bytes_pdf(invertir) if q.imagen else b'',
        })
    resumen = {
        'segmentos_globales': [(s.numero, s.tipo, s.longitud) for s in segs_globales],
        'segmentos_pagina': [(s.numero, s.tipo, s.longitud) for s in segs_pagina],
        'paginas': [num for num in dec.orden_paginas],
        'diccionarios': {k: len(v) for k, v in dec.dicts_por_num.items()},
    }
    res = ResultadoJBIG2(
        ancho=bmp.w, alto=bmp.h, stride=bmp.stride, datos=datos_pdf,
        pixeles=datos_pdf, bitmap=bmp, componentes=[bmp],
        paginas=paginas, n_paginas=len(paginas), bpc=1,
        invertido=bool(invertir), advertencias=list(dec.advertencias),
        segmentos=segs_pagina, diccionarios=dict(dec.dicts_por_num),
        resumen=resumen)
    return res


def decodificar(datos, **kw):
    """Alias de ``decodificar_jbig2``."""
    return decodificar_jbig2(datos, **kw)


# ---------------------------------------------------------------------------
# Emisor Brainfuck (jbig2_bf.py): reexporta su API pública
# ---------------------------------------------------------------------------
from jbig2_bf import (  # noqa: E402
    JERR_OK, JERR_FORMATO, JERR_NO_SOPORTADO, JERR_PRESUPUESTO,
    JERR_SIN_PAGINA, JERR_TRUNCADO, PENDIENTE_BF,
    disposicion_jbig2_bf, tamano_jbig2_bf, emitir_jbig2_bf,
    emitir_decodificador_jbig2_bf, emitir_jbig2decode_bf,
    inspeccionar_jbig2, parametros_jbig2decode_pdf,
)
__all__.extend([
    'JERR_OK', 'JERR_FORMATO', 'JERR_NO_SOPORTADO', 'JERR_PRESUPUESTO',
    'JERR_SIN_PAGINA', 'JERR_TRUNCADO', 'PENDIENTE_BF',
    'disposicion_jbig2_bf', 'tamano_jbig2_bf', 'emitir_jbig2_bf',
    'emitir_decodificador_jbig2_bf', 'emitir_jbig2decode_bf',
    'inspeccionar_jbig2', 'parametros_jbig2decode_pdf',
])
