"""CCITTFaxDecode (Group 3 1-D/2-D y Group 4 T.6) para PDF, orientado a
`/ImageMask` de 1 bit.

Contenido:
  - Referencia Python clara y completa: tablas de códigos blanco/negro y de
    pasada/vertical/horizontal, lector de bits MSB-first, decodificación de
    líneas 1-D y 2-D, tramado G3 (K=0 y K>0) y G4 (K<0), EOL/relleno/EOFB,
    alineado a byte, `/BlackIs1`, `/DamagedRowsBeforeError` básico,
    presupuesto y excepción limpia `CCITTError` ante datos corruptos.
  - Emisión Brainfuck con `bfasm.BF` y el dialecto de acceso indexado de
    `indice.py` para integrarla en el lector (ver más abajo).

API pública Python
------------------
  - `decodificar(datos, *, k=0, columns=1728, rows=0, black_is1=False,
                 encoded_byte_align=False, end_of_line=False,
                 end_of_block=True, damaged_rows_before_error=0,
                 presupuesto=None)` -> `ResultadoCCITT`.
      * `datos` es el stream ya pasado por los filtros anteriores (bytes).
      * `k` es `/K`: 0 = G3 1-D puro; >0 = G3 2-D mixto (EOL+etiqueta por
        línea); <0 = G4/T.6 (2-D sin EOL entre líneas, EOFB al final).
      * `columns` es `/Columns` (ancho en píxeles); `rows` es `/Rows`
        (0 = desconocido: se corta en EOFB, EOL/RTC o fin de datos).
      * `black_is1` es `/BlackIs1`.  Con `False` (valor PDF por defecto) la
        salida tiene 1 = blanco y 0 = negro; con `True`, 1 = negro y
        0 = blanco.  Los bits de relleno del último byte (si `columns` no
        es múltiplo de 8) se dejan siempre a 0.
      * `encoded_byte_align` es `/EncodedByteAlign` (solo K >= 0): tras cada
        línea se descartan los bits de relleno hasta el siguiente byte.
      * `end_of_line` es `/EndOfLine` (solo K >= 0): exige EOL entre líneas
        cuando es True; si es False se tolera un EOL opcional.
      * `end_of_block` es `/EndOfBlock` (solo K < 0): documenta la
        expectativa de EOFB; el decodificador acepta un final limpio tras
        la última fila aunque falte el EOFB si los datos se acaban.
      * `damaged_rows_before_error` es `/DamagedRowsBeforeError`: número de
        filas que se toleran corruptas (se sustituyen por una fila blanca)
        antes de fallar.  Con 0 (por defecto) la primera fila corrupta
        lanza `CCITTError`.
      * `presupuesto` es un `Presupuesto` con topes de columnas, filas,
        bytes de salida y pasos por fila.
  - `decodificar_pdf(datos, params=None, **kwargs)` -> `ResultadoCCITT`:
    igual que `decodificar`, tomando `/K`, `/Columns`, `/Rows`, `/BlackIs1`,
    `/EncodedByteAlign`, `/EndOfLine`, `/EndOfBlock` y
    `/DamagedRowsBeforeError` de un diccionario `params` (claves con o sin
    `/`, `str` o `bytes`).  Los `kwargs` explícitos tienen prioridad.
  - `normalizar_parametros(params)` -> dict de palabras clave.
  - `ResultadoCCITT`: `datos` (bytes empaquetados 1 bpc MSB-first,
    `filas * bytes_por_fila`), `columnas`, `filas`, `filas_solicitadas`,
    `k`, `black_is1`, `bytes_por_fila`, `eofb`, `filas_danadas`.
    `filas_bits()` devuelve una lista de `bytearray` con 0/1 por píxel;
    `bytes_fila(i)` devuelve los bytes empaquetados de la fila `i`.
  - `Presupuesto(max_columnas=..., max_filas=..., max_bytes=...,
    max_pasos_fila=None)`: topes de seguridad.  Por defecto 1 048 576
    columnas, 1 048 576 filas y 64 MiB de salida.  `max_pasos_fila`
    limita los códigos por línea (`8*columns + 4096` si es None) para
    cortar flujos corruptos que no avanzan.
  - `CCITTError(ValueError)`: datos truncados, código inválido, desbordes
    de línea, presupuesto agotado o filas dañadas sin tolerancia.

Conexión con `CCITTFaxDecode` y `imagenes.py`
---------------------------------------------
En el diccionario de la imagen (`/Subtype /Image`) se leen `/Width`,
`/Height`, `/ImageMask`, `/Decode`, `/Filter` y `/DecodeParms`.  Para
`/Filter /CCITTFaxDecode` (nombre o elemento del array de filtros) se
llama a:

    res = ccitt.decodificar_pdf(stream_decodificado, decode_parms,
                                columns=param_columns_o_ancho,
                                rows=param_rows_o_alto)

`res.datos` ya tiene el formato de muestras empaquetadas que espera
`imagenes.Imagen`: para `espacio='mask'`, `img.W = columnas`,
`img.H = filas`, `img.row_bytes = (W + 7) // 8` y `img.nbytes = H *
row_bytes`; se copia a la matriz `src` del `Lienzo` (o se alimenta al
consumidor de filtros) tal cual, sin desempaquetar.  El sentido de pintado
de la máscara es el de PDF: `Imagen(... espacio='mask', decode=...)`
pinta el bit 0 con `color_actual` si `/Decode [0 1]` (valor por defecto) y
el bit 1 si `/Decode [1 0]` (`invertir_mascara=True`).  Como
`/BlackIs1 false` produce 1 = blanco y 0 = negro, una máscara de tinta
negra con `/Decode [0 1]` pinta bien directamente; si `/BlackIs1 true`
los bits salen invertidos respecto a esa convención.  Para una imagen de
color gris de 1 bpc, `res.datos` también sirve como muestra DeviceGray
(0 = negro, 1 = blanco) con el mismo empaquetado.

Integración en el lector BF (`pdfparse.py`/`lector.py`):
  - `emitir_ccitt(b, *, src, dst, src_len, out_len, work, cap=4096,
    k=-1, columns=16, rows=16, black_is1=False, ...)`,
    `disposicion('ccitt', work=..., cap=..., **params)` y
    `tamano_trabajo('ccitt', cap=..., **params)` siguen el mismo contrato
    que `filtros.py`: buffers contiguos `src`/`dst` en un `bfasm.BF`
    plano, `src_len` celda con la longitud de entrada (se conserva),
    `out_len` celda donde se escribe el número de bytes de salida y una
    zona `work` contigua de al menos `tamano_trabajo` celdas.  El lector
    debe reservar `columns`, `rows`, `k`, etc. como constantes de
    generación (igual que `imagenes.py` fija la geometría) o llamar a
    `emitir_ccitt` al descubrir los `/DecodeParms` de la imagen; si el
    stream está dentro de la arena con paso 2 de `pdfparse.py`, se copia
    a `src` y se restaura `b.arena=None` como hacen los filtros de
    `filtros.py`.  La emisión BF admite K < 0 (G4/T.6), K = 0 (G3 1-D) y
    K > 0 (G3 2-D mixto con EOL + etiqueta 1-D/2-D por línea), con
    `rows > 0` y `rows == 0` (termina en EOFB/EOL/final de datos),
    `/BlackIs1`, `/EncodedByteAlign` y `/EndOfLine` (en K>=0), y produce
    1 bpc empaquetado MSB-first por fila (`ceil(columns/8)` bytes, relleno
    a 0) listo para `imagenes.Imagen(espacio='mask')` o DeviceGray 1 bpc.
    La salida BF se genera una sola vez con parámetros fijados al
    generar el programa; no usa `presupuesto` ni `DamagedRowsBeforeError`:
    ante truncamiento o código inválido pone `layout['ERR']` a 1, conserva
    las filas completas ya emitidas y corta sin colgarse.  Tamaños de
    referencia del BF (8 columnas, `cap=64`, `work` mínimo; antes de
    compactar el trie/ESMK eran 5,5 MB): G4 ≈1,3 MB, G3 1-D ≈0,6 MB,
    G3 2-D K>0 ≈2,0 MB; el trie DAG tiene 307 nodos compartidos entre
    las tres tablas y no hay tabla ESMK de 2561 celdas (el make-up se
    detecta con `VALOR >= 64`).  `layout['TAM_TRABAJO']` ronda 2,1 k
    celdas para 8 columnas; crece con `columns` (matrices REF/COD).
    Límites: la emisión BF no implementa el relleno de ceros previo a un
    EOL en G4 más allá de detectar EOL/EOFB/final; no sustituye filas
    dañadas por blancas (solo la referencia Python); no hay tope de
    pasos por fila dentro del BF (un flujo corrupto que no avance puede
    consumir bits hasta agotar `src_len`); K > 0 exige EOL entre líneas.
  - Variante runtime (`emitir_ccitt_runtime`, `disposicion_runtime`,
    `tamano_trabajo_runtime`): para el lector real, que descubre los
    `/DecodeParms` al leer el PDF.  `k` (tres banderas K<0/K=0/K>0),
    `columns`, `rows` (deben ser > 0) y las banderas `/BlackIs1`,
    `/EncodedByteAlign`, `/EndOfLine` son celdas de la cinta; la entrada
    y la salida se leen/escriben directo en la arena de paso 2
    (`PDF_BASE`/`IMG_BASE` + offset, bytes de entrada guardados como
    byte+1 con `src_menos_uno=True`) con `inflate.leer_dinamico`/
    `escribir_dinamico`.  Requiere `b.arena` y que el `work` lógico caiga
    en una región de paso 2 (en `lector.py`, `CCITT_WORK_LOG = 600 000`,
    `CCITT_WORK_CELDAS = 23 040`; 10 240 columnas máximas); dentro de la
    región las matrices se guardan contiguas en lógico (celdas alternas
    en físico) y se accede a ellas con los mismos intrínsecos, con
    marcador de tamaño constante.  Devuelve el layout con `ERR` (0 ok),
    `OUT` (bytes escritos) y `TAM_TRABAJO`.

Límites de la referencia Python:
  - No es un decodificador de fax completo fuera del perfil PDF: no
    implementa códigos de extensión no estándar (make-up > 2560), ni
    recuperación fina de G3 2-D tras error, ni relleno de ceros raro
    fuera de EOL/EOFB.  `DamagedRowsBeforeError` sustituye la fila
    dañada por blanca y, en K >= 0, reintenta tras el siguiente EOL; en
    K < 0 no hay marcador de resincronización y se rellena el resto de
    filas pedidas con blancas.
  - En K > 0 se exige EOL antes de cada línea (con relleno de ceros
    opcional) y se lee la etiqueta 1-D (1) / 2-D (0) de cada una.
  - El límite de pasos por fila evita bucles con códigos que no avanzan;
    una fila válida con muchísimos cambios puede necesitar subir
    `Presupuesto.max_pasos_fila`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

import indice
import inflate

__all__ = [
    'CCITTError', 'Presupuesto', 'ResultadoCCITT',
    'decodificar', 'decodificar_pdf', 'normalizar_parametros',
    'emitir_ccitt', 'disposicion', 'tamano_trabajo',
    'emitir_ccitt_runtime', 'disposicion_runtime',
    'tamano_trabajo_runtime', 'MAX_COLUMNAS_RUNTIME',
    'CODIGOS_1D_BLANCO', 'CODIGOS_1D_NEGRO', 'CODIGOS_2D',
    'TABLAS',
]


class CCITTError(ValueError):
    """Error de datos o de presupuesto en CCITTFaxDecode."""


# ---------------------------------------------------------------------------
# Tablas canónicas ITU-T T.4 / T.6
# ---------------------------------------------------------------------------
# Se guardan como diccionario `longitud_de_código (bits) -> valor`.  Los
# códigos son cadenas de '0'/'1' tal como aparecen en el flujo (MSB-first).

CODIGOS_1D_BLANCO = {
    # terminación 0..63
    '00110101': 0, '000111': 1, '0111': 2, '1000': 3,
    '1011': 4, '1100': 5, '1110': 6, '1111': 7,
    '10011': 8, '10100': 9, '00111': 10, '01000': 11,
    '001000': 12, '000011': 13, '110100': 14, '110101': 15,
    '101010': 16, '101011': 17, '0100111': 18, '0001100': 19,
    '0001000': 20, '0010111': 21, '0000011': 22, '0000100': 23,
    '0101000': 24, '0101011': 25, '0010011': 26, '0100100': 27,
    '0011000': 28, '00000010': 29, '00000011': 30, '00011010': 31,
    '00011011': 32, '00010010': 33, '00010011': 34, '00010100': 35,
    '00010101': 36, '00010110': 37, '00010111': 38, '00101000': 39,
    '00101001': 40, '00101010': 41, '00101011': 42, '00101100': 43,
    '00101101': 44, '00000100': 45, '00000101': 46, '00001010': 47,
    '00001011': 48, '01010010': 49, '01010011': 50, '01010100': 51,
    '01010101': 52, '00100100': 53, '00100101': 54, '01011000': 55,
    '01011001': 56, '01011010': 57, '01011011': 58, '01001010': 59,
    '01001011': 60, '00110010': 61, '00110011': 62, '00110100': 63,
    # make-up 64..1728 (múltiplos de 64)
    '11011': 64, '10010': 128, '010111': 192, '0110111': 256,
    '00110110': 320, '00110111': 384, '01100100': 448,
    '01100101': 512, '01101000': 576, '01100111': 640,
    '011001100': 704, '011001101': 768, '011010010': 832,
    '011010011': 896, '011010100': 960, '011010101': 1024,
    '011010110': 1088, '011010111': 1152, '011011000': 1216,
    '011011001': 1280, '011011010': 1344, '011011011': 1408,
    '010011000': 1472, '010011001': 1536, '010011010': 1600,
    '011000': 1664, '010011011': 1728,
    # make-up extendido 1792..2560
    '00000001000': 1792, '00000001100': 1856, '00000001101': 1920,
    '000000010010': 1984, '000000010011': 2048, '000000010100': 2112,
    '000000010101': 2176, '000000010110': 2240, '000000010111': 2304,
    '000000011100': 2368, '000000011101': 2432, '000000011110': 2496,
    '000000011111': 2560,
}

CODIGOS_1D_NEGRO = {
    # terminación 0..63
    '0000110111': 0, '010': 1, '11': 2, '10': 3,
    '011': 4, '0011': 5, '0010': 6, '00011': 7,
    '000101': 8, '000100': 9, '0000100': 10, '0000101': 11,
    '0000111': 12, '00000100': 13, '00000111': 14, '000011000': 15,
    '0000010111': 16, '0000011000': 17, '0000001000': 18,
    '00001100111': 19, '00001101000': 20, '00001101100': 21,
    '00000110111': 22, '00000101000': 23, '00000010111': 24,
    '00000011000': 25, '000011001010': 26, '000011001011': 27,
    '000011001100': 28, '000011001101': 29, '000001101000': 30,
    '000001101001': 31, '000001101010': 32, '000001101011': 33,
    '000011010010': 34, '000011010011': 35, '000011010100': 36,
    '000011010101': 37, '000011010110': 38, '000011010111': 39,
    '000001101100': 40, '000001101101': 41, '000011011010': 42,
    '000011011011': 43, '000001010100': 44, '000001010101': 45,
    '000001010110': 46, '000001010111': 47, '000001100100': 48,
    '000001100101': 49, '000001010010': 50, '000001010011': 51,
    '000000100100': 52, '000000110111': 53, '000000111000': 54,
    '000000100111': 55, '000000101000': 56, '000001011000': 57,
    '000001011001': 58, '000000101011': 59, '000000101100': 60,
    '000001011010': 61, '000001100110': 62, '000001100111': 63,
    # make-up 64..1728
    '0000001111': 64, '000011001000': 128, '000011001001': 192,
    '000001011011': 256, '000000110011': 320, '000000110100': 384,
    '000000110101': 448, '0000001101100': 512,
    '0000001101101': 576, '0000001001010': 640,
    '0000001001011': 704, '0000001001100': 768,
    '0000001001101': 832, '0000001110010': 896,
    '0000001110011': 960, '0000001110100': 1024,
    '0000001110101': 1088, '0000001110110': 1152,
    '0000001110111': 1216, '0000001010010': 1280,
    '0000001010011': 1344, '0000001010100': 1408,
    '0000001010101': 1472, '0000001011010': 1536,
    '0000001011011': 1600, '0000001100100': 1664,
    '0000001100101': 1728,
    # make-up extendido 1792..2560 (mismos códigos que el blanco)
    '00000001000': 1792, '00000001100': 1856, '00000001101': 1920,
    '000000010010': 1984, '000000010011': 2048, '000000010100': 2112,
    '000000010101': 2176, '000000010110': 2240, '000000010111': 2304,
    '000000011100': 2368, '000000011101': 2432, '000000011110': 2496,
    '000000011111': 2560,
}

# Modos 2-D: valor entero usado internamente.
PASS = 0
HORIZ = 1
VERT0 = 2
VERT_R1 = 3
VERT_L1 = 4
VERT_R2 = 5
VERT_L2 = 6
VERT_R3 = 7
VERT_L3 = 8

CODIGOS_2D = {
    '0001': PASS,
    '001': HORIZ,
    '1': VERT0,
    '011': VERT_R1,
    '010': VERT_L1,
    '000011': VERT_R2,
    '000010': VERT_L2,
    '0000011': VERT_R3,
    '0000010': VERT_L3,
}

# Deltas verticales respecto a b1 para los modos VERT_*.
_DELTA_VERTICAL = {
    VERT0: 0, VERT_R1: 1, VERT_L1: -1,
    VERT_R2: 2, VERT_L2: -2, VERT_R3: 3, VERT_L3: -3,
}

# EOL de T.4/T.6: 11 ceros y un uno (12 bits).
_EOL_BITS = '000000000001'
_EOL_LARGO = 12


def _construir_tabla(codigos: Mapping[str, int]) -> tuple[list[Optional[int]], list[int]]:
    """Tabla de prefijos: para cada prefijo de `maxbits` bits devuelve valor y longitud.

    Los códigos son libres de prefijo; se rellena todo el espacio de sufijos
    para decodificar con un único acceso `mirar(maxbits)`.
    """
    maxbits = max(len(s) for s in codigos)
    valores: list[Optional[int]] = [None] * (1 << maxbits)
    largos = [0] * (1 << maxbits)
    for bits, valor in codigos.items():
        L = len(bits)
        prefijo = int(bits, 2) << (maxbits - L)
        for k in range(1 << (maxbits - L)):
            idx = prefijo + k
            if valores[idx] is not None:
                raise AssertionError('tabla CCITT con prefijos solapados')
            valores[idx] = valor
            largos[idx] = L
    return valores, largos


_TABLA_BLANCO = _construir_tabla(CODIGOS_1D_BLANCO)
_TABLA_NEGRO = _construir_tabla(CODIGOS_1D_NEGRO)
_TABLA_2D = _construir_tabla(CODIGOS_2D)

# Nombres públicos con estructura cómoda para pruebas y emisión BF.
TABLAS = {
    'blanco': CODIGOS_1D_BLANCO,
    'negro': CODIGOS_1D_NEGRO,
    '2d': CODIGOS_2D,
}


# ---------------------------------------------------------------------------
# Lector de bits MSB-first
# ---------------------------------------------------------------------------

class _LectorBits:
    """Lector secuencial de bits MSB-first con lectura adelantada sin consumir."""

    __slots__ = ('datos', 'total', 'pos')

    def __init__(self, datos: bytes, pos: int = 0):
        self.datos = bytes(datos)
        self.total = len(self.datos) * 8
        if pos < 0:
            raise ValueError('posicion de bits negativa')
        self.pos = pos

    def restantes(self) -> int:
        r = self.total - self.pos
        return r if r > 0 else 0

    def mirar(self, n: int) -> int:
        """Devuelve los próximos `n` bits (MSB-first), con ceros si falta entrada."""
        if n <= 0:
            return 0
        pos = self.pos
        total = self.total
        datos = self.datos
        v = 0
        quedan = n
        while quedan:
            if pos >= total:
                v <<= quedan
                break
            bo = pos >> 3
            off = pos & 7
            disp = 8 - off
            if disp > quedan:
                disp = quedan
            byte = datos[bo]
            trozo = (byte >> (8 - off - disp)) & ((1 << disp) - 1)
            v = (v << disp) | trozo
            pos += disp
            quedan -= disp
        return v

    def comer(self, n: int) -> None:
        if n < 0:
            raise ValueError('consumo negativo')
        if n > self.restantes():
            raise CCITTError('fin de datos CCITT inesperado')
        self.pos += n

    def alinear_byte(self) -> None:
        """Descarta los bits que quedan hasta el siguiente byte."""
        self.pos = (self.pos + 7) & ~7
        if self.pos > self.total:
            self.pos = self.total

    def bits_restantes_ceros(self) -> bool:
        """True si lo que queda (menos de 12 bits) es todo ceros."""
        r = self.restantes()
        return r < 12 and self.mirar(r) == 0


def _decodificar_codigo(tabla, lector: _LectorBits) -> int:
    """Lee un código de una tabla de prefijos directa."""
    valores, largos = tabla
    maxbits = (len(valores)).bit_length() - 1
    if lector.restantes() <= 0:
        raise CCITTError('fin de datos CCITT inesperado')
    idx = lector.mirar(maxbits)
    valor = valores[idx]
    if valor is None:
        raise CCITTError('codigo CCITT invalido')
    L = largos[idx]
    if L > lector.restantes():
        raise CCITTError('codigo CCITT truncado al final del stream')
    lector.comer(L)
    return valor


def _leer_run_1d(lector: _LectorBits, negro: int) -> int:
    """Lee una longitud de racha 1-D (make-up(s) + terminación)."""
    tabla = _TABLA_NEGRO if negro else _TABLA_BLANCO
    total = 0
    # Un make-up válido es múltiplo de 64 y >= 64; se encadenan hasta la
    # terminación 0..63.  Se acota el número de códigos para no colgarse.
    for _ in range(80):
        v = _decodificar_codigo(tabla, lector)
        total += v
        if v < 64:
            if total > 65536:
                raise CCITTError('racha CCITT demasiado larga')
            return total
    raise CCITTError('demasiados codigos make-up en una racha')


def _leer_modo_2d(lector: _LectorBits) -> int:
    return _decodificar_codigo(_TABLA_2D, lector)


# ---------------------------------------------------------------------------
# Líneas 2-D estilo T.6 (listas de elementos de cambio)
# ---------------------------------------------------------------------------

def _add_pixeles(cod: list[int], cod_pos: int, a1: int, negro: int,
                 columns: int, estricto: bool = True) -> tuple[list[int], int]:
    """Inserta el cambio `a1` en la línea de codificación (estilo Xpdf)."""
    if a1 > cod[cod_pos]:
        if a1 > columns:
            if estricto:
                raise CCITTError('linea CCITT mas larga que Columns')
            a1 = columns
        if (cod_pos & 1) ^ negro:
            cod_pos += 1
            if cod_pos >= len(cod):
                cod.append(0)
        cod[cod_pos] = a1
    return cod, cod_pos


def _add_pixeles_neg(cod: list[int], cod_pos: int, a1: int, negro: int,
                     columns: int, estricto: bool = True) -> tuple[list[int], int]:
    """Como `_add_pixeles` pero admite retroceder (modos VL)."""
    if a1 > cod[cod_pos]:
        if a1 > columns:
            if estricto:
                raise CCITTError('linea CCITT mas larga que Columns')
            a1 = columns
        if (cod_pos & 1) ^ negro:
            cod_pos += 1
            if cod_pos >= len(cod):
                cod.append(0)
        cod[cod_pos] = a1
    elif a1 < cod[cod_pos]:
        if a1 < 0:
            if estricto:
                raise CCITTError('elemento de cambio negativo en CCITT')
            a1 = 0
        while cod_pos > 0 and a1 < cod[cod_pos - 1]:
            cod_pos -= 1
        cod[cod_pos] = a1
    return cod, cod_pos


def _ref_desde_cod(cod: list[int], cod_pos: int, columns: int) -> list[int]:
    """Construye la línea de referencia a partir de los cambios de la previa."""
    ref = [cod[j] for j in range(cod_pos + 1) if cod[j] < columns]
    ref.append(columns)
    ref.append(columns)
    return ref


def _linea_2d(ref: list[int], columns: int, lector: _LectorBits,
              pasos_max: int, estricto: bool = True) -> tuple[list[int], int]:
    """Decodifica una línea 2-D (T.4/G3 mixto y T.6/G4).

    Devuelve `(cod, cod_pos)` con los elementos de cambio de la línea: la
    lista `cod[0..cod_pos]` termina en `columns`; los segmentos alternan
    blanco (índice par) y negro (índice impar).
    """
    cod = [0]
    cod_pos = 0
    ref_pos = 0
    negro = 0
    ref = list(ref) + [columns] * 8
    pasos = 0
    while cod[cod_pos] < columns:
        pasos += 1
        if pasos > pasos_max:
            raise CCITTError('demasiados codigos en una linea CCITT')
        modo = _leer_modo_2d(lector)
        if modo == PASS:
            b2 = ref[ref_pos + 1]
            cod, cod_pos = _add_pixeles(cod, cod_pos, b2, negro, columns,
                                        estricto)
            if b2 < columns:
                ref_pos += 2
        elif modo == HORIZ:
            r1 = _leer_run_1d(lector, negro)
            r2 = _leer_run_1d(lector, negro ^ 1)
            a1 = cod[cod_pos] + r1
            cod, cod_pos = _add_pixeles(cod, cod_pos, a1, negro, columns,
                                        estricto)
            if cod[cod_pos] < columns:
                a2 = cod[cod_pos] + r2
                cod, cod_pos = _add_pixeles(cod, cod_pos, a2, negro ^ 1,
                                            columns, estricto)
            while (ref_pos < len(ref) and ref[ref_pos] <= cod[cod_pos]
                   and ref[ref_pos] < columns):
                ref_pos += 2
        else:
            delta = _DELTA_VERTICAL[modo]
            if ref_pos >= len(ref):
                raise CCITTError('referencia CCITT fuera de rango')
            objetivo = ref[ref_pos] + delta
            if delta >= 0:
                cod, cod_pos = _add_pixeles(cod, cod_pos, objetivo, negro,
                                            columns, estricto)
            else:
                cod, cod_pos = _add_pixeles_neg(
                    cod, cod_pos, objetivo, negro, columns, estricto)
            negro ^= 1
            if cod[cod_pos] < columns:
                if delta >= 0:
                    ref_pos += 1
                else:
                    ref_pos = ref_pos - 1 if ref_pos > 0 else ref_pos + 1
                while (ref_pos < len(ref) and ref[ref_pos] <= cod[cod_pos]
                       and ref[ref_pos] < columns):
                    ref_pos += 2
    return cod, cod_pos


def _linea_1d(columns: int, lector: _LectorBits,
              pasos_max: int, estricto: bool = True) -> tuple[list[int], int]:
    """Decodifica una línea 1-D alternando rachas blanco/negro."""
    cod = [0]
    cod_pos = 0
    pos = 0
    negro = 0
    pasos = 0
    while pos < columns:
        pasos += 1
        if pasos > pasos_max:
            raise CCITTError('demasiados codigos en una linea CCITT 1-D')
        r = _leer_run_1d(lector, negro)
        if r > columns - pos:
            if estricto:
                raise CCITTError('racha 1-D mas larga que Columns')
            r = columns - pos
        a1 = pos + r
        cod, cod_pos = _add_pixeles(cod, cod_pos, a1, negro, columns,
                                    estricto)
        pos = a1
        negro ^= 1
        if r == 0 and pasos > 2 * columns + 32:
            raise CCITTError('racha 1-D nula repetida')
    return cod, cod_pos


# ---------------------------------------------------------------------------
# Salida empaquetada 1 bpc MSB-first
# ---------------------------------------------------------------------------

def _empaquetar_linea(cod: list[int], cod_pos: int, columns: int,
                      black_is1: bool) -> bytes:
    """Convierte los cambios de una línea en bytes empaquetados MSB-first.

    Con `black_is1=False`: blanco -> bit 1, negro -> bit 0 (convención PDF
    por defecto).  Con `black_is1=True`: blanco -> 0, negro -> 1.  Los bits
    de relleno fuera de `columns` quedan a 0.
    """
    rb = (columns + 7) // 8
    salida = bytearray(rb)
    prev = 0
    for j in range(cod_pos + 1):
        fin = cod[j]
        if fin > columns:
            fin = columns
        if fin > prev:
            # Segmento j: índice par = blanco, impar = negro.
            es_blanco = (j & 1) == 0
            bit = (1 if es_blanco else 0) ^ (1 if black_is1 else 0)
            if bit:
                # Poner a 1 los bits [prev, fin).
                x = prev
                while x < fin:
                    if (x & 7) == 0 and x + 8 <= fin:
                        salida[x >> 3] |= 0xFF
                        x += 8
                    else:
                        salida[x >> 3] |= 0x80 >> (x & 7)
                        x += 1
        prev = fin
        if prev >= columns:
            break
    return bytes(salida)


def _fila_blanca(columns: int, black_is1: bool) -> bytes:
    """Fila toda blanca empaquetada."""
    rb = (columns + 7) // 8
    if black_is1:
        return bytes(rb)
    salida = bytearray([0xFF] * rb)
    resto = columns & 7
    if resto:
        salida[-1] &= (0xFF << (8 - resto)) & 0xFF
    return bytes(salida)


# ---------------------------------------------------------------------------
# Presupuesto y resultado
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Presupuesto:
    """Topes de seguridad del decodificador Python."""
    max_columnas: int = 1 << 20
    max_filas: int = 1 << 20
    max_bytes: int = 64 << 20
    max_pasos_fila: Optional[int] = None


@dataclass(frozen=True)
class ResultadoCCITT:
    """Resultado de `decodificar`: muestras empaquetadas 1 bpc MSB-first."""
    datos: bytes
    columnas: int
    filas: int
    filas_solicitadas: int
    k: int
    black_is1: bool
    bytes_por_fila: int
    eofb: bool = False
    filas_danadas: int = 0

    @property
    def nbits(self) -> int:
        return self.columnas * self.filas

    def bytes_fila(self, i: int) -> bytes:
        if not 0 <= i < self.filas:
            raise IndexError('fila fuera de rango')
        b = self.bytes_por_fila
        return self.datos[i * b:(i + 1) * b]

    def filas_bits(self) -> list[bytearray]:
        """Filas desempaquetadas: 0/1 por píxel (bits de muestra de salida)."""
        out = []
        rb = self.bytes_por_fila
        for y in range(self.filas):
            fila = bytearray(self.columnas)
            base = y * rb
            for x in range(self.columnas):
                fila[x] = (self.datos[base + (x >> 3)] >> (7 - (x & 7))) & 1
            out.append(fila)
        return out


# ---------------------------------------------------------------------------
# Decodificador Python
# ---------------------------------------------------------------------------

def _solo_ceros_restantes(lector: _LectorBits) -> bool:
    r = lector.restantes()
    if r == 0:
        return True
    if r <= 64:
        return lector.mirar(r) == 0
    return False


def _saltar_relleno_y_eol(lector: _LectorBits, requerido: bool,
                          max_bits: int = 1 << 20) -> bool:
    """Salta relleno de ceros y un EOL opcional/requerido.

    Devuelve True si consumió un EOL (`000000000001`), False si no había.
    Un relleno de ceros antes de EOL puede ser arbitrario; se avanza bit a
    bit mientras la ventana de 12 bits sea toda cero.
    """
    pasos = 0
    while lector.restantes() > 0 and lector.mirar(_EOL_LARGO) == 0:
        lector.comer(1)
        pasos += 1
        if pasos > max_bits:
            raise CCITTError('relleno CCITT excesivo')
    if lector.restantes() >= _EOL_LARGO and lector.mirar(_EOL_LARGO) == 1:
        lector.comer(_EOL_LARGO)
        return True
    if requerido:
        if _solo_ceros_restantes(lector):
            return False
        raise CCITTError('se esperaba EOL CCITT y no aparece')
    return False


def _resincronizar_g3(lector: _LectorBits) -> bool:
    """Tras una fila dañada en K >= 0, busca el siguiente EOL."""
    try:
        while lector.restantes() > 0:
            if lector.restantes() >= _EOL_LARGO and lector.mirar(_EOL_LARGO) == 1:
                lector.comer(_EOL_LARGO)
                return True
            lector.comer(1)
    except CCITTError:
        return False
    return False


def _normalizar_claves(params: Optional[Mapping]) -> dict:
    out = {}
    if not params:
        return out
    for clave, valor in params.items():
        if isinstance(clave, bytes):
            clave = clave.decode('latin-1')
        clave = str(clave)
        if clave.startswith('/'):
            clave = clave[1:]
        out[clave] = valor
    return out


def normalizar_parametros(params: Optional[Mapping]) -> dict:
    """Traduce un diccionario `/DecodeParms` de CCITT a kwargs de `decodificar`.

    Acepta claves `str` o `bytes` con o sin `/` inicial.  Ignora claves
    desconocidas.  Convierte booleanos y enteros con `bool()`/`int()`.
    """
    p = _normalizar_claves(params)
    out = {}
    if 'K' in p and p['K'] is not None:
        out['k'] = int(p['K'])
    if 'Columns' in p and p['Columns'] is not None:
        out['columns'] = int(p['Columns'])
    if 'Rows' in p and p['Rows'] is not None:
        out['rows'] = int(p['Rows'])
    if 'BlackIs1' in p and p['BlackIs1'] is not None:
        out['black_is1'] = bool(p['BlackIs1'])
    if 'EncodedByteAlign' in p and p['EncodedByteAlign'] is not None:
        out['encoded_byte_align'] = bool(p['EncodedByteAlign'])
    if 'EndOfLine' in p and p['EndOfLine'] is not None:
        out['end_of_line'] = bool(p['EndOfLine'])
    if 'EndOfBlock' in p and p['EndOfBlock'] is not None:
        out['end_of_block'] = bool(p['EndOfBlock'])
    if ('DamagedRowsBeforeError' in p
            and p['DamagedRowsBeforeError'] is not None):
        out['damaged_rows_before_error'] = int(
            p['DamagedRowsBeforeError'])
    return out


def _detectar_eofb(lector: _LectorBits) -> bool:
    """Consume un EOFB (dos EOL) si está al principio de los bits restantes."""
    if lector.restantes() < _EOL_LARGO:
        return False
    ventana = lector.mirar(_EOL_LARGO)
    if ventana not in (0, 1):
        return False
    if not _saltar_relleno_y_eol(lector, False):
        return False
    segundo = False
    if lector.restantes() > 0:
        segundo = _saltar_relleno_y_eol(lector, False)
    return segundo


def decodificar(datos: bytes, *, k: int = 0, columns: int = 1728,
                rows: int = 0, black_is1: bool = False,
                encoded_byte_align: bool = False,
                end_of_line: bool = False,
                end_of_block: bool = True,
                damaged_rows_before_error: int = 0,
                presupuesto: Optional[Presupuesto] = None) -> ResultadoCCITT:
    """Decodifica un stream CCITTFaxDecode como muestras 1 bpc empaquetadas.

    Ver la documentación del módulo para el significado de los parámetros.
    Lanza `CCITTError` ante datos truncados, códigos inválidos, líneas que
    exceden `columns` o presupuesto agotado.
    """
    k = int(k)
    columns = int(columns)
    rows = int(rows)
    if columns < 1:
        raise CCITTError('Columns debe ser positivo')
    if rows < 0:
        raise CCITTError('Rows no puede ser negativo')
    if damaged_rows_before_error < 0:
        raise CCITTError('DamagedRowsBeforeError no puede ser negativo')
    pres = presupuesto or Presupuesto()
    if columns > pres.max_columnas:
        raise CCITTError('Columns supera el presupuesto')
    if rows > pres.max_filas:
        raise CCITTError('Rows supera el presupuesto')
    rb = (columns + 7) // 8
    if rows and rows * rb > pres.max_bytes:
        raise CCITTError('salida CCITT supera el presupuesto de bytes')
    pasos_max = (pres.max_pasos_fila if pres.max_pasos_fila is not None
                 else 8 * columns + 4096)

    datos = bytes(datos)
    lector = _LectorBits(datos)
    salida = bytearray()
    filas_hechas = 0
    eofb = False
    danadas = 0
    tolerancia = damaged_rows_before_error

    def anotar_fila(cod: list[int], cod_pos: int) -> None:
        nonlocal filas_hechas
        if filas_hechas >= pres.max_filas:
            raise CCITTError('filas CCITT superan el presupuesto')
        if len(salida) + rb > pres.max_bytes:
            raise CCITTError('salida CCITT supera el presupuesto de bytes')
        salida.extend(_empaquetar_linea(cod, cod_pos, columns, black_is1))
        filas_hechas += 1

    def anotar_blanca() -> None:
        nonlocal filas_hechas
        if filas_hechas >= pres.max_filas:
            raise CCITTError('filas CCITT superan el presupuesto')
        if len(salida) + rb > pres.max_bytes:
            raise CCITTError('salida CCITT supera el presupuesto de bytes')
        salida.extend(_fila_blanca(columns, black_is1))
        filas_hechas += 1

    # Línea de referencia inicial: toda blanca -> [columns, columns].
    ref = [columns, columns]
    siguiente_1d = True

    if k > 0:
        # G3 2-D: EOL opcional al principio (con relleno) y etiqueta de linea.
        if lector.restantes() > 0:
            _saltar_relleno_y_eol(lector, False)
        if lector.restantes() > 0:
            if lector.restantes() < 1:
                raise CCITTError('falta etiqueta G3 2-D')
            bit = lector.mirar(1)
            lector.comer(1)
            siguiente_1d = (bit == 1)
    elif k == 0:
        # G3 1-D: tolerar relleno/EOL inicial.
        if lector.restantes() > 0:
            _saltar_relleno_y_eol(lector, False)

    while True:
        if rows and filas_hechas >= rows:
            break
        if lector.restantes() == 0 or _solo_ceros_restantes(lector):
            if rows and filas_hechas < rows:
                if tolerancia <= 0:
                    raise CCITTError(
                        'fin de datos CCITT antes de completar Rows')
                tolerancia -= 1
                danadas += 1
                while filas_hechas < rows:
                    anotar_blanca()
            break

        # Detección de EOFB en G4 al principio de línea (solo si la ventana
        # de 12 bits tiene 11 ceros y un uno, o es todo ceros de relleno).
        if k < 0 and lector.restantes() >= _EOL_LARGO:
            ventana = lector.mirar(_EOL_LARGO)
            if ventana == 1 or ventana == 0:
                eofb = _detectar_eofb(lector)
                break

        try:
            if k < 0:
                cod, cod_pos = _linea_2d(ref, columns, lector, pasos_max,
                                         estricto=True)
            elif k == 0:
                cod, cod_pos = _linea_1d(columns, lector, pasos_max,
                                         estricto=True)
            else:
                if siguiente_1d:
                    cod, cod_pos = _linea_1d(columns, lector, pasos_max,
                                             estricto=True)
                else:
                    cod, cod_pos = _linea_2d(ref, columns, lector, pasos_max,
                                             estricto=True)
            ref = _ref_desde_cod(cod, cod_pos, columns)
            anotar_fila(cod, cod_pos)
        except CCITTError:
            if tolerancia <= 0:
                raise
            tolerancia -= 1
            danadas += 1
            anotar_blanca()
            if k < 0:
                # Sin EOL entre líneas en G4: no hay resincronización fiable.
                # Se completan las filas pedidas con blancas y se termina.
                if rows:
                    while filas_hechas < rows:
                        anotar_blanca()
                break
            if not _resincronizar_g3(lector):
                if rows:
                    while filas_hechas < rows:
                        anotar_blanca()
                break
            if k > 0:
                if lector.restantes() < 1:
                    if rows:
                        while filas_hechas < rows:
                            anotar_blanca()
                    break
                bit = lector.mirar(1)
                lector.comer(1)
                siguiente_1d = (bit == 1)
            continue

        # Fin de línea: comprobaciones de EOFB/EOL/etiqueta y alineado.
        if rows and filas_hechas >= rows:
            if k < 0:
                eofb = _detectar_eofb(lector)
            break

        if k < 0:
            # G4: no hay EOL entre líneas.  Si no quedan datos, fin limpio.
            if lector.restantes() == 0:
                break
            continue

        if encoded_byte_align:
            lector.alinear_byte()

        if k == 0:
            if lector.restantes() == 0:
                break
            if _solo_ceros_restantes(lector):
                break
            _saltar_relleno_y_eol(lector, bool(end_of_line))
            if lector.restantes() == 0:
                break
            continue

        # k > 0: EOL + etiqueta de la siguiente línea.
        if lector.restantes() == 0:
            break
        if _solo_ceros_restantes(lector):
            break
        consume = _saltar_relleno_y_eol(lector, True)
        if not consume:
            if lector.restantes() == 0:
                break
            raise CCITTError('falta EOL entre lineas G3 2-D')
        if lector.restantes() < 1:
            raise CCITTError('falta etiqueta de linea G3 2-D')
        bit = lector.mirar(1)
        lector.comer(1)
        siguiente_1d = (bit == 1)

    if rows and filas_hechas < rows:
        if tolerancia <= 0:
            raise CCITTError('fin de datos CCITT antes de completar Rows')
        tolerancia -= 1
        danadas += 1
        while filas_hechas < rows:
            anotar_blanca()
    datos_salida = bytes(salida)
    return ResultadoCCITT(
        datos=datos_salida,
        columnas=columns,
        filas=filas_hechas,
        filas_solicitadas=rows,
        k=k,
        black_is1=bool(black_is1),
        bytes_por_fila=rb,
        eofb=eofb,
        filas_danadas=danadas,
    )


def decodificar_pdf(datos: bytes, params: Optional[Mapping] = None,
                    **kwargs) -> ResultadoCCITT:
    """Decodifica usando un diccionario `/DecodeParms` de PDF."""
    opciones = normalizar_parametros(params)
    opciones.update(kwargs)
    return decodificar(datos, **opciones)


# ===========================================================================
# Emisión Brainfuck (bfasm.BF + dialecto de indice.py)
# ===========================================================================

_BF_SCRATCH = ['S%d' % i for i in range(7)]
_BF_BANDERAS = ['F%d' % i for i in range(420)]
_BF_ESCALARES = [
    # lector de bits / estado general
    'POS', 'REST', 'BYTE', 'NBITS', 'ERR', 'ACT', 'SEGUIR',
    'OUT', 'OBYTE', 'OBITS', 'QUEDAN',
    # árboles y runs
    'NODO', 'VALOR', 'BIT', 'COND', 'RAIZ', 'TMPV', 'TMPH', 'CHILD',
    'TMPA', 'TMPB', 'REP', 'RUN', 'R1', 'R2',
    # línea 2-D / 1-D
    'J', 'SEG', 'END', 'DIFF', 'PREV', 'NEGRO', 'SEG_NEGRO', 'NEGRO2',
    'CUR', 'CUR2', 'MODO', 'A1', 'A2', 'B2', 'TARGET', 'IDX',
    'DNEG', 'ABSD', 'REFV', 'CODV', 'COD_POS', 'REF_POS', 'PAR',
    'POSX', 'ROW_ERR', 'HUBO_MODO', 'COND_ROW', 'COND_REF',
    'PAD', 'BITVAL', 'COLS', 'DOS', 'ZERO', 'M64',
    'SV_POS', 'SV_REST', 'SV_BYTE', 'SV_NBITS', 'SV_ERR',
    'PK_CNT', 'PK_VAL', 'EOL_OK', 'TAG1D', 'FIN_EOL', 'LOOP_AUX',
    'T0', 'L0', 'L1', 'L2', 'L3',
]

_ARBOLES_BF = None


def _construir_arboles_bf():
    """Trie compacto (DAG minimizado por subárboles idénticos) para las
    tablas 1-D blanco/negro y 2-D.

    Nodo 0 es un centinela de error (hoja falsa con VAL=1); los nodos
    internos tienen VAL=0 y las hojas VAL=valor+1.  Se fusionan los nodos
    con el mismo par (H0,H1,VAL), también entre tablas distintas: dos
    subárboles idénticos producen el mismo valor final y son
    indistinguibles al decodificar.  Devuelve (H0, H1, VAL, raices).
    """
    global _ARBOLES_BF
    if _ARBOLES_BF is not None:
        return _ARBOLES_BF
    H0 = [0]
    H1 = [0]
    VAL = [1]  # nodo 0: hoja falsa con valor 0 (el decodificador devuelve 0)
    memo = {}

    def anadir(codigos):
        # Construye el trie explícito de la tabla y lo minimiza postorden.
        hijos0 = [-1]
        hijos1 = [-1]
        vals = [-1]
        for bits, valor in codigos.items():
            nodo = 0
            for ch in bits:
                if vals[nodo] >= 0:
                    raise AssertionError('prefijo solapado en tabla CCITT')
                arr = hijos1 if ch == '1' else hijos0
                if arr[nodo] < 0:
                    arr[nodo] = len(hijos0)
                    hijos0.append(-1)
                    hijos1.append(-1)
                    vals.append(-1)
                nodo = arr[nodo]
            if vals[nodo] >= 0 or hijos0[nodo] >= 0 or hijos1[nodo] >= 0:
                raise AssertionError('codigo duplicado en tabla CCITT')
            vals[nodo] = valor

        def canon(nodo):
            if vals[nodo] >= 0:
                clave = (0, 0, vals[nodo] + 1)
            else:
                h0 = canon(hijos0[nodo]) if hijos0[nodo] >= 0 else 0
                h1 = canon(hijos1[nodo]) if hijos1[nodo] >= 0 else 0
                clave = (h0, h1, 0)
            idxn = memo.get(clave)
            if idxn is not None:
                return idxn
            idxn = len(H0)
            H0.append(clave[0])
            H1.append(clave[1])
            VAL.append(clave[2])
            memo[clave] = idxn
            return idxn

        return canon(0)

    rb = anadir(CODIGOS_1D_BLANCO)
    rn = anadir(CODIGOS_1D_NEGRO)
    r2 = anadir(CODIGOS_2D)
    _ARBOLES_BF = (H0, H1, VAL, {'blanco': rb, 'negro': rn, '2d': r2})
    return _ARBOLES_BF


def _trazo_bf(work, cap, columns, k, rows=0, extra_scalars=()):
    """Disposición de celdas para la emisión BF (mismo contrato que filtros)."""
    H0, H1, VAL, _ = _construir_arboles_bf()
    C = {'work': work, 'R': work, 'cap': cap}
    nombres = (list(_BF_SCRATCH) + list(_BF_ESCALARES) +
               list(_BF_BANDERAS) + list(extra_scalars))
    ocupado = work + 1 + cap + 16
    C['ESC_LOW'] = ocupado
    C['_TODOS'] = nombres
    for nombre in nombres:
        C[nombre] = ocupado
        ocupado += 1
    arrays = [
        ('H0', len(H0)), ('H1', len(H1)), ('VAL', len(VAL)),
        ('MSB', 256), ('SHIFTL', 256),
        ('DABS', 9), ('DNEG', 9),
        ('REF', max(8, columns + 8)), ('COD', max(8, columns + 8)),
    ]
    max_idx = max(tam - 1 for _, tam in arrays)
    A = ocupado + max_idx + 4
    C['A'] = A
    C['COR_TMP'] = A + 1
    low = A + 4
    C['B'] = {}
    C['L'] = {}
    C['N'] = {}
    for nombre, tam in arrays:
        C['L'][nombre] = low
        C['B'][nombre] = low + tam - 1
        C['N'][nombre] = tam
        low += tam
    C['TAM_TRABAJO'] = low - work + 1
    C['_valores_estaticos'] = {
        'H0': H0, 'H1': H1, 'VAL': VAL,
        'MSB': [i >> 7 for i in range(256)],
        'SHIFTL': [(i << 1) & 255 for i in range(256)],
        'DABS': [0, 0, 0, 1, 1, 2, 2, 3, 3],
        'DNEG': [0, 0, 0, 0, 1, 0, 1, 0, 1],
    }
    return C


def _comprobar_bf_plano(b):
    if b.arena is not None or b.mapa is not None or b.solo or b.hueco:
        raise ValueError('ccitt.py requiere un BF plano sin arena, '
                         'sin mapa, sin hueco y con solo=False')


def _disposicion_ccitt_interna(work, cap, k, columns, rows):
    if columns < 1:
        raise ValueError('columns debe ser positivo')
    if rows < 0:
        raise ValueError('rows no puede ser negativo')
    return _trazo_bf(work, cap, columns, k, rows)


def disposicion(filtro='ccitt', *, work=0, cap=4096, k=-1, columns=16,
                rows=16, **params):
    """Mapa de celdas de estado, árboles, matrices y corredores del BF CCITT."""
    if filtro != 'ccitt':
        raise ValueError('filtro desconocido: %r' % (filtro,))
    return _disposicion_ccitt_interna(work, cap, k, columns, rows)


def tamano_trabajo(filtro='ccitt', *, cap=4096, k=-1, columns=16, rows=16,
                   **params):
    """Número mínimo de celdas contiguas que necesita la zona `work`."""
    return _disposicion_ccitt_interna(0, cap, k, columns, rows)['TAM_TRABAJO']


class _EmisorBF:
    """Genera el decodificador CCITT en BF puro sobre un `bfasm.BF` plano."""

    def __init__(self, b, C, *, src, dst, src_len, out_len, work, cap,
                 k, columns, rows, black_is1, encoded_byte_align=False,
                 end_of_line=False, end_of_block=True):
        self.b = b
        self.C = C
        self.src = src
        self.dst = dst
        self.src_len = src_len
        self.out_len = out_len
        self.work = work
        self.cap = cap
        self.k = k
        self.columns = columns
        self.rows = rows
        self.black_is1 = bool(black_is1)
        self.encoded_byte_align = bool(encoded_byte_align)
        self.end_of_line = bool(end_of_line)
        self.end_of_block = bool(end_of_block)
        self.nflag = 0
        _H0, _H1, _VAL, raices = _construir_arboles_bf()
        self.ROOT_BLANCO = raices['blanco']
        self.ROOT_NEGRO = raices['negro']
        self.ROOT_2D = raices['2d']

    # -- ganchos para la variante de parámetros en tiempo de ejecución -------
    def si(self, cond, body):
        """if cond != 0: body(); conserva cond."""
        f = self.flag()
        self.no_cero(cond, f)
        self.b.if_(f, body)

    def _tras_fila(self):
        if self.k != 0:
            self.actualizar_ref()

    def _poner_t0_cols_mas_8(self):
        self.poner(self.C['T0'], self.columns + 8)

    def _poner_bitval(self):
        C = self.C
        b = self.b
        if self.black_is1:
            self.copiar(C['BITVAL'], C['SEG_NEGRO'])
        else:
            fblanco = self.flag()
            self.es_cero(C['SEG_NEGRO'], fblanco)
            self.clear(C['BITVAL'])
            b.if_(fblanco, lambda: b.add(C['BITVAL'], 1))

    # -- banderas y escalares -------------------------------------------------
    def flag(self):
        if self.nflag >= len(_BF_BANDERAS):
            raise AssertionError('demasiadas banderas BF')
        nombre = 'F%d' % self.nflag
        self.nflag += 1
        return self.C[nombre]

    def poner_local(self, addr, val, tmp):
        b = self.b
        b.clear(addr)
        if val <= 20:
            if val:
                b.add(addr, val)
            return
        b.clear(tmp)
        digs = str(val)
        b.add(addr, int(digs[0]))
        for ch in digs[1:]:
            d = int(ch)
            b.at(addr)
            b.emit('[')
            b.emit('-')
            b.at(tmp)
            b.emit('+' * 10)
            b.at(addr)
            b.emit(']')
            b.at(tmp)
            b.emit('[')
            b.emit('-')
            b.at(addr)
            b.emit('+')
            b.at(tmp)
            b.emit(']')
            b.at(addr)
            if d:
                b.add(addr, d)

    def poner(self, addr, val):
        self.poner_local(addr, val, self.C['S0'])

    def clear(self, addr):
        self.b.clear(addr)

    def copiar(self, dst, src):
        b = self.b
        b.clear(dst)
        b.clear(self.C['S0'])
        b.copy(src, dst, self.C['S0'])

    def sumar(self, dst, src):
        b = self.b
        b.clear(self.C['S0'])
        b.copy(src, dst, self.C['S0'])

    def restar(self, dst, src):
        self.copiar(self.C['S1'], src)
        b = self.b
        s1 = self.C['S1']
        b.while_(s1, lambda: (b.sub(s1, 1), b.sub(dst, 1)))

    def restar_const(self, dst, n):
        if n <= 200:
            self.b.sub(dst, n)
        else:
            self.poner(self.C['S1'], n)
            s1 = self.C['S1']
            b = self.b
            b.while_(s1, lambda: (b.sub(s1, 1), b.sub(dst, 1)))

    def sumar_const(self, dst, n):
        if n <= 200:
            self.b.add(dst, n)
        else:
            self.poner(self.C['S1'], n)
            self.sumar(dst, self.C['S1'])
            self.clear(self.C['S1'])

    def es_cero(self, a, out):
        C = self.C
        b = self.b
        b.clear(C['S2'])
        b.clear(C['S0'])
        b.copy(a, C['S2'], C['S0'])
        b.clear(out)
        b.add(out, 1)
        b.if_(C['S2'], lambda: b.clear(out))

    def no_cero(self, a, out):
        C = self.C
        self.es_cero(a, C['S5'])
        self.b.clear(out)
        self.b.add(out, 1)
        self.b.if_(C['S5'], lambda: self.b.clear(out))

    def igual_const(self, a, val, out):
        C = self.C
        self.copiar(C['S3'], a)
        self.restar_const(C['S3'], val)
        self.es_cero(C['S3'], out)
        self.b.clear(C['S3'])

    def igual_celda(self, a, c, out):
        C = self.C
        self.copiar(C['S3'], a)
        self.copiar(C['S4'], c)
        self.restar(C['S3'], C['S4'])
        self.es_cero(C['S3'], out)
        self.b.clear(C['S3'])
        self.b.clear(C['S4'])

    def lt(self, a, b, out):
        C = self.C
        self.b.lt(a, b, out, C['L0'], C['L1'], C['L2'], C['L3'])

    def and_(self, a, b, out):
        self.copiar(out, a)
        f = self.flag()
        self.es_cero(b, f)
        self.b.if_(f, lambda: self.b.clear(out))

    def toggle(self, cell):
        f = self.flag()
        self.es_cero(cell, f)
        self.b.clear(cell)
        self.b.if_(f, lambda: self.b.add(cell, 1))

    def doble(self, dst):
        C = self.C
        b = self.b
        b.clear(C['S1'])
        b.clear(C['S0'])
        b.copy(dst, C['S0'], C['S1'])
        b.copy(C['S0'], dst, C['S1'])
        b.clear(C['S0'])

    # -- matrices y buffers ---------------------------------------------------
    def leer_arr(self, nombre, idx, out):
        C = self.C
        indice.leer_idx(self.b, corredor=C['A'], base=C['B'][nombre],
                        idx=idx, out=out, tmp=C['COR_TMP'])

    def escribir_arr(self, nombre, idx, val):
        C = self.C
        indice.escribir_idx(self.b, corredor=C['A'], base=C['B'][nombre],
                            idx=idx, val=val, tmp=C['COR_TMP'])

    def leer_buf(self, basebuf, idx, out):
        C = self.C
        b = self.b
        R = C['R']
        tmp = C['S6']
        K = basebuf - R - 1
        b.clear(tmp)
        b.clear(R)
        b.copy(idx, R, tmp)
        b.add(R, 1)
        b.at(R)
        b.emit(indice._lectura_der(K))
        b.clear(out)
        b.copy(R, out, tmp)
        b.clear(R)

    def escribir_buf(self, basebuf, idx, val):
        C = self.C
        b = self.b
        R = C['R']
        tmp = C['S6']
        K = basebuf - R - 1
        b.clear(tmp)
        b.clear(R)
        b.copy(idx, R, tmp)
        b.add(R, 1)
        b.clear(R + 2)
        b.copy(val, R + 2, tmp)
        b.at(R)
        b.emit(indice._escritura_der(K))
        b.clear(tmp)

    # -- tablas estáticas -----------------------------------------------------
    def init_tabla(self, nombre, valores):
        C = self.C
        tam = C['N'][nombre]
        low = C['L'][nombre]
        for pos in range(tam):
            i = tam - 1 - pos
            self.poner_local(low + pos, valores[i], low + pos + 1)

    # -- lector de bits -------------------------------------------------------
    def leer_bit(self, out):
        C = self.C
        b = self.b
        f0 = self.flag()
        self.es_cero(C['NBITS'], f0)

        def cargar():
            f1 = self.flag()
            self.es_cero(C['REST'], f1)

            def sin_datos():
                self.poner(C['ERR'], 1)
                self.poner(C['BYTE'], 0)
                self.poner(C['NBITS'], 8)

            b.if_(f1, sin_datos)
            f2 = self.flag()
            self.no_cero(C['REST'], f2)

            def con_datos():
                self.leer_buf(self.src, C['POS'], C['BYTE'])
                b.add(C['POS'], 1)
                b.sub(C['REST'], 1)
                self.poner(C['NBITS'], 8)

            b.if_(f2, con_datos)

        b.if_(f0, cargar)
        self.leer_arr('MSB', C['BYTE'], out)
        self.leer_arr('SHIFTL', C['BYTE'], C['TMPA'])
        self.copiar(C['BYTE'], C['TMPA'])
        b.clear(C['TMPA'])
        b.sub(C['NBITS'], 1)

    # -- marcadores T.4/T.6 (EOL/EOFB/relleno/alineado) -----------------------
    def hay_bits(self, out):
        """out = 1 si quedan bits por leer (NBITS > 0 o REST > 0)."""
        C = self.C
        b = self.b
        f1 = self.flag()
        self.no_cero(C['NBITS'], f1)
        f2 = self.flag()
        self.no_cero(C['REST'], f2)

        def pon_uno():
            b.clear(out)
            b.add(out, 1)

        b.clear(out)
        b.if_(f1, pon_uno)
        b.if_(f2, pon_uno)

    def mirar_bits(self, n, out):
        """out = valor de los próximos n bits MSB-first sin consumirlos.

        Guarda y restaura POS/REST/BYTE/NBITS/ERR (y deja los bits leídos como
        0 si se acaba la entrada, sin contaminar ERR).  Cuesta O(n) ejecución,
        pero se emite una sola vez por punto de llamada.
        """
        C = self.C
        b = self.b
        self.copiar(C['SV_POS'], C['POS'])
        self.copiar(C['SV_REST'], C['REST'])
        self.copiar(C['SV_BYTE'], C['BYTE'])
        self.copiar(C['SV_NBITS'], C['NBITS'])
        self.copiar(C['SV_ERR'], C['ERR'])
        self.clear(out)
        self.poner(C['PK_CNT'], n)

        def paso():
            self.leer_bit(C['BIT'])
            self.doble(out)
            self.sumar(out, C['BIT'])
            b.sub(C['PK_CNT'], 1)

        b.while_(C['PK_CNT'], paso)
        self.copiar(C['POS'], C['SV_POS'])
        self.copiar(C['REST'], C['SV_REST'])
        self.copiar(C['BYTE'], C['SV_BYTE'])
        self.copiar(C['NBITS'], C['SV_NBITS'])
        self.copiar(C['ERR'], C['SV_ERR'])

    def fin_eol(self, out):
        """out = 1 si los próximos 12 bits son un EOL (000000000001) o todo
        ceros / fin de entrada.  No consume nada.

        Ningún código 2-D válido empieza con 6 ceros y ningún código 1-D
        válido con 11 ceros, así que la ventana de 12 bits distingue EOL/EOFB
        de un comienzo de línea legítimo.
        """
        C = self.C
        b = self.b
        self.mirar_bits(12, C['PK_VAL'])
        self.es_cero(C['PK_VAL'], out)
        f1 = self.flag()
        self.igual_const(C['PK_VAL'], 1, f1)

        def marca():
            b.clear(out)
            b.add(out, 1)

        b.if_(f1, marca)

    def consumir_relleno_eol(self, out):
        """Salta ceros de relleno y consume un EOL si lo encuentra.

        out = 1 si consumió un EOL (12 bits 000000000001); 0 si los próximos
        bits son otra cosa o se agotó la entrada.  Consume los ceros de
        relleno previos al EOL (o hasta el final si todo son ceros).
        """
        C = self.C
        b = self.b
        self.clear(out)
        self.hay_bits(C['LOOP_AUX'])

        def paso():
            self.mirar_bits(12, C['PK_VAL'])
            f1 = self.flag()
            self.igual_const(C['PK_VAL'], 1, f1)
            fno0 = self.flag()
            self.no_cero(C['PK_VAL'], fno0)
            f0 = self.flag()
            self.es_cero(C['PK_VAL'], f0)

            def encontrado():
                self.poner(C['PK_CNT'], 12)

                def cpaso():
                    self.leer_bit(C['BIT'])
                    b.sub(C['PK_CNT'], 1)

                b.while_(C['PK_CNT'], cpaso)
                self.poner(out, 1)
                self.clear(C['LOOP_AUX'])

            b.if_(f1, encontrado)
            b.if_(fno0, lambda: self.clear(C['LOOP_AUX']))

            def consume_cero():
                self.leer_bit(C['BIT'])
                self.hay_bits(C['LOOP_AUX'])

            b.if_(f0, consume_cero)

        b.while_(C['LOOP_AUX'], paso)

    def alinear_byte(self):
        """Descarta los bits restantes del byte actual (EncodedByteAlign)."""
        self.clear(self.C['NBITS'])
        self.clear(self.C['BYTE'])

    # -- árboles y runs 1-D ---------------------------------------------------
    def decodificar_arbol(self, out):
        """Lee un código del árbol cuya raíz está en RAIZ; NODO=0 si inválido."""
        C = self.C
        b = self.b
        NODO = C['NODO']
        self.copiar(NODO, C['RAIZ'])
        self.leer_arr('VAL', NODO, C['TMPV'])
        self.es_cero(C['TMPV'], C['COND'])
        cond = C['COND']

        def paso():
            self.leer_bit(C['BIT'])
            f0 = self.flag()
            self.es_cero(C['BIT'], f0)
            f1 = self.flag()
            self.no_cero(C['BIT'], f1)
            b.clear(C['CHILD'])

            def rama0():
                self.leer_arr('H0', NODO, C['TMPH'])
                self.copiar(C['CHILD'], C['TMPH'])

            def rama1():
                self.leer_arr('H1', NODO, C['TMPH'])
                self.copiar(C['CHILD'], C['TMPH'])

            b.if_(f0, rama0)
            b.if_(f1, rama1)
            self.copiar(NODO, C['CHILD'])
            self.leer_arr('VAL', NODO, C['TMPV'])
            self.es_cero(C['TMPV'], cond)

        b.while_(cond, paso)
        self.leer_arr('VAL', NODO, C['TMPV'])
        self.copiar(out, C['TMPV'])
        self.restar_const(out, 1)

    def leer_run(self, negro_cell, out):
        """Lee una racha 1-D (make-up(s) + terminación) del color indicado."""
        C = self.C
        b = self.b
        f0 = self.flag()
        self.es_cero(negro_cell, f0)

        def fijar_blanco():
            self.poner(C['RAIZ'], self.ROOT_BLANCO)

        def fijar_negro():
            self.poner(C['RAIZ'], self.ROOT_NEGRO)

        b.if_(f0, fijar_blanco)
        f1 = self.flag()
        self.no_cero(negro_cell, f1)
        b.if_(f1, fijar_negro)
        self.clear(out)
        self.poner(C['REP'], 1)

        def cuerpo():
            self.decodificar_arbol(C['VALOR'])
            finv = self.flag()
            self.es_cero(C['NODO'], finv)

            def invalido():
                self.poner(C['ERR'], 1)
                self.clear(C['ACT'])
                self.poner(C['ROW_ERR'], 1)
                self.clear(C['REP'])

            b.if_(finv, invalido)
            self.sumar(out, C['VALOR'])
            # Los códigos de terminación valen 0..63 y los make-up >= 64:
            # REP = 1 mientras el último valor sea make-up (sin tabla ESMK).
            fmenor = self.flag()
            self.lt(C['VALOR'], C['M64'], fmenor)
            self.es_cero(fmenor, C['REP'])

        b.while_(C['REP'], cuerpo)

    def add_pixeles(self, target, negro_cell):
        """Inserta cambio en COD (equivalente a _add_pixeles y _add_pixeles_neg)."""
        C = self.C
        b = self.b
        NODO = C['NODO']
        self.leer_arr('COD', C['COD_POS'], C['CUR'])
        fmayor = self.flag()
        self.lt(C['CUR'], target, fmayor)

        def cuerpo_mayor():
            fover = self.flag()
            self.lt(C['COLS'], target, fover)

            def sobre():
                self.copiar(target, C['COLS'])
                self.poner(C['ERR'], 1)
                self.clear(C['ACT'])
                self.poner(C['ROW_ERR'], 1)

            b.if_(fover, sobre)
            feq = self.flag()
            self.igual_celda(C['PAR'], negro_cell, feq)
            finc = self.flag()
            self.es_cero(feq, finc)  # feq es 0/1: finc=1 si par != negro

            def incrementar():
                b.add(C['COD_POS'], 1)
                self.toggle(C['PAR'])

            b.if_(finc, incrementar)
            self.escribir_arr('COD', C['COD_POS'], target)

        b.if_(fmayor, cuerpo_mayor)
        fmenor = self.flag()
        self.lt(target, C['CUR'], fmenor)

        def cuerpo_menor():
            cloop = C['COND_REF']
            self.clear(cloop)

            def recalcular():
                self.clear(cloop)
                fz = self.flag()
                self.es_cero(C['COD_POS'], fz)

                def hay_prev():
                    self.copiar(C['IDX'], C['COD_POS'])
                    b.sub(C['IDX'], 1)
                    self.leer_arr('COD', C['IDX'], C['CUR2'])
                    self.lt(target, C['CUR2'], cloop)

                fnoz = self.flag()
                self.no_cero(C['COD_POS'], fnoz)
                b.if_(fnoz, hay_prev)

            recalcular()

            def paso():
                b.sub(C['COD_POS'], 1)
                self.toggle(C['PAR'])
                recalcular()

            b.while_(cloop, paso)
            self.escribir_arr('COD', C['COD_POS'], target)

        b.if_(fmenor, cuerpo_menor)

    # -- salida empaquetada ---------------------------------------------------
    def emitir_bit(self, bit_cell):
        C = self.C
        b = self.b
        self.doble(C['OBYTE'])
        self.sumar(C['OBYTE'], bit_cell)
        b.add(C['OBITS'], 1)
        f = self.flag()
        self.igual_const(C['OBITS'], 8, f)

        def cerrar():
            self.escribir_buf(self.dst, C['OUT'], C['OBYTE'])
            b.add(C['OUT'], 1)
            self.clear(C['OBYTE'])
            self.clear(C['OBITS'])

        b.if_(f, cerrar)

    def flush_row(self):
        """Cierra el byte de fila solo si quedan bits pendientes.

        Si `columns` es múltiplo de 8, el último bit ya habrá cerrado el byte
        en `emitir_bit` (OBITS == 0) y no debe añadirse otro byte de relleno.
        """
        C = self.C
        b = self.b
        f = self.flag()
        self.no_cero(C['OBITS'], f)

        def cerrar():
            self.poner(C['PAD'], 8)
            self.restar(C['PAD'], C['OBITS'])
            pad = C['PAD']

            def paso():
                self.doble(C['OBYTE'])
                b.sub(pad, 1)

            b.while_(pad, paso)
            self.escribir_buf(self.dst, C['OUT'], C['OBYTE'])
            b.add(C['OUT'], 1)
            self.clear(C['OBYTE'])
            self.clear(C['OBITS'])

        b.if_(f, cerrar)

    def emitir_fila(self, cod_pos_cell):
        C = self.C
        b = self.b
        self.copiar(C['SEG'], cod_pos_cell)
        b.add(C['SEG'], 1)
        self.clear(C['SEG_NEGRO'])
        self.clear(C['PREV'])
        self.clear(C['J'])
        seg = C['SEG']

        def paso_seg():
            self.leer_arr('COD', C['J'], C['END'])
            self.copiar(C['DIFF'], C['END'])
            self.restar(C['DIFF'], C['PREV'])
            self._poner_bitval()

            diff = C['DIFF']

            def paso_bit():
                self.emitir_bit(C['BITVAL'])
                b.sub(diff, 1)

            b.while_(diff, paso_bit)
            self.copiar(C['PREV'], C['END'])
            self.toggle(C['SEG_NEGRO'])
            b.sub(seg, 1)
            b.add(C['J'], 1)

        b.while_(seg, paso_seg)
        self.flush_row()

    # -- avance de puntero en la línea de referencia --------------------------
    def avanzar_ref(self):
        C = self.C
        b = self.b
        cond = C['COND_REF']

        def recalcular():
            self.leer_arr('REF', C['REF_POS'], C['REFV'])
            self.leer_arr('COD', C['COD_POS'], C['CODV'])
            f1 = self.flag()
            self.lt(C['CODV'], C['REFV'], f1)  # cod < ref
            fle = self.flag()
            self.es_cero(f1, fle)  # fle=1 si ref <= cod
            f2 = self.flag()
            self.lt(C['REFV'], C['COLS'], f2)  # ref < columns
            self.and_(fle, f2, cond)

        recalcular()

        def paso():
            b.add(C['REF_POS'], 2)
            recalcular()

        b.while_(cond, paso)

    # -- filas 2-D / 1-D ------------------------------------------------------
    def decodificar_fila_2d(self):
        C = self.C
        b = self.b
        self.poner(C['COD_POS'], 0)
        self.poner(C['PAR'], 0)
        self.poner(C['REF_POS'], 0)
        self.poner(C['NEGRO'], 0)
        self.poner(C['ROW_ERR'], 0)
        self.poner(C['HUBO_MODO'], 0)
        self.escribir_arr('COD', C['COD_POS'], C['ZERO'])
        self.leer_arr('COD', C['COD_POS'], C['CUR'])
        cond = C['COND_ROW']

        def cond_loop():
            self.lt(C['CUR'], C['COLS'], cond)
            fz = self.flag()
            self.es_cero(C['ACT'], fz)
            self.b.if_(fz, lambda: self.clear(cond))

        cond_loop()

        def paso():
            # modo
            self.poner(C['RAIZ'], self.ROOT_2D)
            self.decodificar_arbol(C['MODO'])
            finv = self.flag()
            self.es_cero(C['NODO'], finv)
            fval = self.flag()
            self.no_cero(C['NODO'], fval)
            b.if_(finv, self._modo_invalido)
            b.if_(fval, self._procesar_modo)
            self.leer_arr('COD', C['COD_POS'], C['CUR'])
            cond_loop()

        b.while_(cond, paso)
        fok = self.flag()
        self.es_cero(C['ROW_ERR'], fok)

        def fila_ok():
            self.emitir_fila(C['COD_POS'])
            self._tras_fila()

        b.if_(fok, fila_ok)

    def _modo_invalido(self):
        C = self.C
        b = self.b
        fhubo = self.flag()
        self.es_cero(C['HUBO_MODO'], fhubo)
        fhubo2 = self.flag()
        self.no_cero(C['HUBO_MODO'], fhubo2)

        def fin_limpio():
            self.poner(C['ROW_ERR'], 1)
            self.clear(C['ACT'])
            self.escribir_arr('COD', C['COD_POS'], C['COLS'])

        def corrupto():
            self.poner(C['ROW_ERR'], 1)
            self.poner(C['ERR'], 1)
            self.clear(C['ACT'])
            self.escribir_arr('COD', C['COD_POS'], C['COLS'])

        b.if_(fhubo, fin_limpio)
        b.if_(fhubo2, corrupto)

    def _procesar_modo(self):
        C = self.C
        b = self.b
        self.poner(C['HUBO_MODO'], 1)
        fpass = self.flag()
        self.igual_const(C['MODO'], 0, fpass)
        b.if_(fpass, self._modo_pass)
        fhoriz = self.flag()
        self.igual_const(C['MODO'], 1, fhoriz)
        b.if_(fhoriz, self._modo_horiz)
        fmenor2 = self.flag()
        self.lt(C['MODO'], C['DOS'], fmenor2)
        fvert = self.flag()
        self.es_cero(fmenor2, fvert)
        b.if_(fvert, self._modo_vertical)

    def _modo_pass(self):
        C = self.C
        b = self.b
        self.copiar(C['IDX'], C['REF_POS'])
        b.add(C['IDX'], 1)
        self.leer_arr('REF', C['IDX'], C['B2'])
        self.add_pixeles(C['B2'], C['NEGRO'])
        flt = self.flag()
        self.lt(C['B2'], C['COLS'], flt)
        b.if_(flt, lambda: b.add(C['REF_POS'], 2))

    def _modo_horiz(self):
        C = self.C
        b = self.b
        self.leer_run(C['NEGRO'], C['R1'])
        self.copiar(C['NEGRO2'], C['NEGRO'])
        self.toggle(C['NEGRO2'])
        self.leer_run(C['NEGRO2'], C['R2'])
        self.leer_arr('COD', C['COD_POS'], C['CUR'])
        self.copiar(C['A1'], C['CUR'])
        self.sumar(C['A1'], C['R1'])
        self.add_pixeles(C['A1'], C['NEGRO'])
        self.leer_arr('COD', C['COD_POS'], C['CUR'])
        fhay = self.flag()
        self.lt(C['CUR'], C['COLS'], fhay)

        def segunda():
            self.copiar(C['A2'], C['CUR'])
            self.sumar(C['A2'], C['R2'])
            self.add_pixeles(C['A2'], C['NEGRO2'])

        b.if_(fhay, segunda)
        self.avanzar_ref()

    def _modo_vertical(self):
        C = self.C
        b = self.b
        self.leer_arr('DNEG', C['MODO'], C['DNEG'])
        self.leer_arr('DABS', C['MODO'], C['ABSD'])
        self.leer_arr('REF', C['REF_POS'], C['REFV'])
        fpos = self.flag()
        self.es_cero(C['DNEG'], fpos)

        def delta_pos():
            self.copiar(C['TARGET'], C['REFV'])
            self.sumar(C['TARGET'], C['ABSD'])

        def delta_neg():
            self.copiar(C['TARGET'], C['REFV'])
            fmen = self.flag()
            self.lt(C['REFV'], C['ABSD'], fmen)
            fno = self.flag()
            self.es_cero(fmen, fno)
            b.if_(fmen, lambda: self.clear(C['TARGET']))
            b.if_(fno, lambda: self.restar(C['TARGET'], C['ABSD']))

        b.if_(fpos, delta_pos)
        fneg = self.flag()
        self.no_cero(C['DNEG'], fneg)
        b.if_(fneg, delta_neg)
        self.add_pixeles(C['TARGET'], C['NEGRO'])
        self.toggle(C['NEGRO'])
        self.leer_arr('COD', C['COD_POS'], C['CUR'])
        fhay = self.flag()
        self.lt(C['CUR'], C['COLS'], fhay)

        def tras_vertical():
            fpos2 = self.flag()
            self.es_cero(C['DNEG'], fpos2)

            def inc_pos():
                b.add(C['REF_POS'], 1)

            def ajuste_neg():
                fz = self.flag()
                self.es_cero(C['REF_POS'], fz)
                fnoz = self.flag()
                self.es_cero(fz, fnoz)  # fnoz=1 si REF_POS != 0

                def decrementar():
                    b.sub(C['REF_POS'], 1)

                def incrementar():
                    b.add(C['REF_POS'], 1)

                b.if_(fnoz, decrementar)
                b.if_(fz, incrementar)

            b.if_(fpos2, inc_pos)
            fneg2 = self.flag()
            self.no_cero(C['DNEG'], fneg2)
            b.if_(fneg2, ajuste_neg)
            self.avanzar_ref()

        b.if_(fhay, tras_vertical)

    def actualizar_ref(self):
        C = self.C
        b = self.b
        self.poner(C['J'], 0)
        cond = C['COND_REF']
        self.lt(C['J'], C['COD_POS'], cond)

        def copiar_uno():
            self.leer_arr('COD', C['J'], C['TMPV'])
            self.escribir_arr('REF', C['J'], C['TMPV'])
            b.add(C['J'], 1)
            self.lt(C['J'], C['COD_POS'], cond)

        b.while_(cond, copiar_uno)
        # Centinelas: REF[COD_POS + t] = columns para t = 0..3
        for t in range(4):
            self.copiar(C['IDX'], C['COD_POS'])
            if t:
                self.sumar_const(C['IDX'], t)
            self.escribir_arr('REF', C['IDX'], C['COLS'])

    def decodificar_fila_1d(self):
        C = self.C
        b = self.b
        self.poner(C['COD_POS'], 0)
        self.poner(C['PAR'], 0)
        self.poner(C['NEGRO'], 0)
        self.poner(C['ROW_ERR'], 0)
        self.poner(C['POSX'], 0)
        self.escribir_arr('COD', C['COD_POS'], C['ZERO'])
        cond = C['COND_ROW']

        def cond_loop():
            self.lt(C['POSX'], C['COLS'], cond)
            fz = self.flag()
            self.es_cero(C['ACT'], fz)
            self.b.if_(fz, lambda: self.clear(cond))

        cond_loop()

        def paso():
            self.leer_run(C['NEGRO'], C['RUN'])
            ferr = self.flag()
            self.no_cero(C['ROW_ERR'], ferr)
            fnoerr = self.flag()
            self.es_cero(C['ROW_ERR'], fnoerr)

            def con_run():
                self.copiar(C['A1'], C['POSX'])
                self.sumar(C['A1'], C['RUN'])
                fover = self.flag()
                self.lt(C['COLS'], C['A1'], fover)
                fok = self.flag()
                self.es_cero(fover, fok)

                def sobre():
                    self.poner(C['ERR'], 1)
                    self.clear(C['ACT'])
                    self.poner(C['ROW_ERR'], 1)
                    self.copiar(C['POSX'], C['COLS'])

                def bien():
                    self.add_pixeles(C['A1'], C['NEGRO'])
                    self.copiar(C['POSX'], C['A1'])
                    self.toggle(C['NEGRO'])

                b.if_(fover, sobre)
                b.if_(fok, bien)

            b.if_(fnoerr, con_run)

            def forzar():
                self.copiar(C['POSX'], C['COLS'])

            b.if_(ferr, forzar)
            cond_loop()

        b.while_(cond, paso)
        fok = self.flag()
        self.es_cero(C['ROW_ERR'], fok)

        def fila_ok():
            self.emitir_fila(C['COD_POS'])
            self._tras_fila()

        b.if_(fok, fila_ok)

    def iniciar_ref(self):
        """REF[0..columns+7] = columns (línea de referencia toda blanca)."""
        C = self.C
        b = self.b
        self.poner(C['J'], 0)
        cond = C['COND_REF']

        def recalcular():
            # J < columns + 8
            self._poner_t0_cols_mas_8()
            self.lt(C['J'], C['T0'], cond)

        recalcular()

        def paso():
            self.escribir_arr('REF', C['J'], C['COLS'])
            b.add(C['J'], 1)
            recalcular()

        b.while_(cond, paso)

    def preparar_inicio(self):
        """Consume el relleno/EOL inicial opcional y la etiqueta G3 2-D."""
        C = self.C
        b = self.b
        if self.k == 0:
            self.consumir_relleno_eol(C['EOL_OK'])
        elif self.k > 0:
            self.consumir_relleno_eol(C['EOL_OK'])
            if self.rows == 0:
                self.fin_eol(C['FIN_EOL'])
                ffin = self.flag()
                self.no_cero(C['FIN_EOL'], ffin)
                b.if_(ffin, lambda: self.clear(C['ACT']))
            fgo = self.flag()
            self.no_cero(C['ACT'], fgo)

            def leer_tag():
                self.hay_bits(C['FIN_EOL'])
                fh = self.flag()
                self.no_cero(C['FIN_EOL'], fh)
                b.if_(fh, lambda: self.leer_bit(C['TAG1D']))

            b.if_(fgo, leer_tag)

    def post_line_g3(self):
        """Tras una fila G3 (K>=0): alineado opcional, EOL/fill y etiqueta."""
        C = self.C
        b = self.b
        if self.k == 0:
            if self.encoded_byte_align:
                self.alinear_byte()
            self.consumir_relleno_eol(C['EOL_OK'])
            if self.end_of_line:
                fno = self.flag()
                self.es_cero(C['EOL_OK'], fno)

                def falta():
                    if self.rows > 0:
                        self.poner(C['ERR'], 1)
                    else:
                        self.hay_bits(C['FIN_EOL'])
                        fh = self.flag()
                        self.no_cero(C['FIN_EOL'], fh)
                        b.if_(fh, lambda: self.poner(C['ERR'], 1))
                    self.clear(C['ACT'])

                b.if_(fno, falta)
            if self.rows == 0:
                fgo = self.flag()
                self.no_cero(C['ACT'], fgo)

                def check():
                    self.fin_eol(C['FIN_EOL'])
                    ffin = self.flag()
                    self.no_cero(C['FIN_EOL'], ffin)
                    b.if_(ffin, lambda: self.clear(C['ACT']))

                b.if_(fgo, check)
        else:
            self.consumir_relleno_eol(C['EOL_OK'])
            fno = self.flag()
            self.es_cero(C['EOL_OK'], fno)

            def falta_eol():
                if self.rows > 0:
                    self.poner(C['ERR'], 1)
                else:
                    self.hay_bits(C['FIN_EOL'])
                    fh = self.flag()
                    self.no_cero(C['FIN_EOL'], fh)
                    b.if_(fh, lambda: self.poner(C['ERR'], 1))
                self.clear(C['ACT'])

            b.if_(fno, falta_eol)
            if self.rows == 0:
                fgo = self.flag()
                self.no_cero(C['ACT'], fgo)

                def check():
                    self.fin_eol(C['FIN_EOL'])
                    ffin = self.flag()
                    self.no_cero(C['FIN_EOL'], ffin)
                    b.if_(ffin, lambda: self.clear(C['ACT']))

                b.if_(fgo, check)
            fgo2 = self.flag()
            self.no_cero(C['ACT'], fgo2)

            def leer_tag():
                self.hay_bits(C['FIN_EOL'])
                fh = self.flag()
                self.no_cero(C['FIN_EOL'], fh)
                b.if_(fh, lambda: self.leer_bit(C['TAG1D']))

            b.if_(fgo2, leer_tag)

    def emitir(self):
        C = self.C
        b = self.b
        self.poner(C['COLS'], self.columns)
        self.poner(C['DOS'], 2)
        self.poner(C['M64'], 64)
        self.clear(C['ZERO'])
        self.clear(C['POS'])
        self.copiar(C['REST'], self.src_len)
        self.clear(C['BYTE'])
        self.clear(C['NBITS'])
        self.clear(C['ERR'])
        self.poner(C['ACT'], 1)
        self.clear(C['OUT'])
        self.clear(C['OBYTE'])
        self.clear(C['OBITS'])
        self.clear(C['TAG1D'])
        self.clear(C['EOL_OK'])
        self.clear(C['FIN_EOL'])
        self.clear(C['PK_VAL'])
        self.clear(C['PK_CNT'])
        self.clear(C['LOOP_AUX'])
        if self.rows > 0:
            self.poner(C['QUEDAN'], self.rows)
        else:
            self.clear(C['QUEDAN'])
        self.poner(C['SEGUIR'], 1)
        if self.k != 0:
            self.iniciar_ref()
        self.preparar_inicio()

        # Bucle exterior: una fila por vuelta mientras SEGUIR != 0.
        def activo():
            # En G4 y G3 1-D con Rows desconocido (rows == 0), un EOL/EOFB o
            # el final (todo ceros) antes de una fila termina limpiamente.
            if self.rows == 0 and self.k <= 0:
                fcheck = self.flag()
                self.no_cero(C['ACT'], fcheck)

                def check_top():
                    self.fin_eol(C['FIN_EOL'])
                    ffin = self.flag()
                    self.no_cero(C['FIN_EOL'], ffin)
                    b.if_(ffin, lambda: self.clear(C['ACT']))

                b.if_(fcheck, check_top)

            fdec = self.flag()
            self.no_cero(C['ACT'], fdec)

            def decode():
                if self.k < 0:
                    self.decodificar_fila_2d()
                elif self.k == 0:
                    self.decodificar_fila_1d()
                else:
                    fone = self.flag()
                    self.no_cero(C['TAG1D'], fone)
                    fzero = self.flag()
                    self.es_cero(C['TAG1D'], fzero)
                    b.if_(fone, self.decodificar_fila_1d)
                    b.if_(fzero, self.decodificar_fila_2d)

            b.if_(fdec, decode)

            if self.rows > 0:
                b.sub(C['QUEDAN'], 1)
                fq = self.flag()
                self.es_cero(C['QUEDAN'], fq)
                self.copiar(C['SEGUIR'], C['ACT'])
                b.if_(fq, lambda: self.clear(C['SEGUIR']))
                if self.k >= 0:
                    fcont = self.flag()
                    self.no_cero(C['SEGUIR'], fcont)

                    def post():
                        self.post_line_g3()
                        self.copiar(C['SEGUIR'], C['ACT'])

                    b.if_(fcont, post)
            else:
                self.copiar(C['SEGUIR'], C['ACT'])
                if self.k >= 0:
                    fcont = self.flag()
                    self.no_cero(C['SEGUIR'], fcont)

                    def post():
                        self.post_line_g3()
                        self.copiar(C['SEGUIR'], C['ACT'])

                    b.if_(fcont, post)

        def fila():
            b.clear(C['SEGUIR'])
            fhay = self.flag()
            self.no_cero(C['ACT'], fhay)
            b.if_(fhay, activo)

        b.while_(C['SEGUIR'], fila)
        # Longitud de salida = OUT
        b.clear(self.out_len)
        b.clear(C['S0'])
        b.copy(C['OUT'], self.out_len, C['S0'])

def emitir_ccitt(b, *, src, dst, src_len, out_len, work, cap=4096,
                 k=-1, columns=16, rows=16, black_is1=False,
                 encoded_byte_align=False, end_of_line=False,
                 end_of_block=True, presupuesto=None):
    """Añade a `b` un decodificador CCITT BF (G4, G3 1-D y G3 2-D).

    Mismo contrato que `filtros.py`: `src`/`dst` buffers contiguos por debajo
    de `work`; `src_len` celda con bytes de entrada (se conserva); `out_len`
    celda donde se escribe la longitud de salida empaquetada (1 bpc MSB-first,
    `ceil(columns/8)` bytes por fila, relleno a 0); `work` zona de al menos
    `tamano_trabajo(...)` celdas.  `cap` acota entrada y salida.  Los
    parámetros CCITT se fijan en tiempo de generación (como `filtros.py` con
    predictor/columnas):
      - k < 0: G4/T.6 (2-D sin EOL entre filas; EOFB/EOL o final limpio);
      - k == 0: G3 1-D (respeta `encoded_byte_align`, consume EOL/fill y
        `end_of_line` exige EOL entre filas);
      - k > 0: G3 2-D mixto (EOL + bit de etiqueta 1-D/2-D por fila).
    Con `rows == 0` el bucle termina al ver EOFB/EOL/relleno de ceros o el
    final de los datos; con `rows > 0` emite exactamente esas filas salvo
    error.  `black_is1` invierte el bit de muestra (1 = negro).  El estado de
    error queda en `layout['ERR']` (0 = correcto) y una entrada
    truncada/corrupta corta la salida conservando las filas ya completas.
    """
    _comprobar_bf_plano(b)
    k = int(k)
    columns = int(columns)
    rows = int(rows)
    if columns < 1:
        raise ValueError('columns debe ser positivo')
    if rows < 0:
        raise ValueError('rows no puede ser negativo')
    C = _disposicion_ccitt_interna(work, cap, k, columns, rows)
    E = _EmisorBF(b, C, src=src, dst=dst, src_len=src_len, out_len=out_len,
                  work=work, cap=cap, k=k, columns=columns, rows=rows,
                  black_is1=black_is1, encoded_byte_align=encoded_byte_align,
                  end_of_line=end_of_line, end_of_block=end_of_block)
    for nombre in C['_TODOS']:
        b.clear(C[nombre])
    for nombre, valores in C['_valores_estaticos'].items():
        E.init_tabla(nombre, valores)
    E.emitir()
    return C

# ===========================================================================
# Emisión Brainfuck con parámetros en tiempo de ejecución (lector real)
# ===========================================================================

MAX_COLUMNAS_RUNTIME = 10240
CAP_RUNTIME = 0


# Celdas extra del emisor runtime, todas contiguas en la zona de trabajo:
#   RG0 AXI AXV AXT RG1 : índice/valor/temporal de los accesos dinámicos a
#                         la arena; RG0 (AXI-1) y RG1 (AXI+3) son los huecos
#                         que el intrínseco usa como pasillo (nunca se usan
#                         para otra cosa).
#   RCOLS RROWS RSRCOFF RDSTOFF RSRCLEN RKNEG RKZERO RKPOS RBIS1 REBA REOL:
#                         copias de los parámetros runtime para que toda la
#                         lógica interna quede en la zona contigua de trabajo
#                         (saltos cortos de puntero en el BF emitido).
_RT_EXTRA = ('RG0', 'AXI', 'AXV', 'AXT', 'RG1', 'RTMP',
             'RCOLS', 'RROWS', 'RSRCOFF', 'RDSTOFF', 'RSRCLEN',
             'RKNEG', 'RKZERO', 'RKPOS', 'RBIS1', 'REBA', 'REOL')


def disposicion_runtime(*, work=0, cap=CAP_RUNTIME,
                        max_columns=MAX_COLUMNAS_RUNTIME):
    """Mapa de celdas del decodificador CCITT con parámetros runtime.

    Las celdas viven en una región de paso 2 (como la arena de
    `pdfparse.py`): el elemento i de cada matriz está en `base + i` lógico,
    que el mapa físico traduce a `base_fis + 2*i`.  Así los accesos
    dinámicos de `inflate.leer_dinamico`/`escribir_dinamico` bajan en
    `bf2c.py` a un índice O(1) con un marcador de tamaño constante
    (independiente de `max_columns`) y el intérprete BF puro recorre los
    huecos impares libres de la región.  Las matrices REF/COD se dimensionan
    para `max_columns` columnas (el llamador debe comprobar en runtime que
    `columns <= max_columns`); el resto de tablas (trie DAG, DABS/DNEG,
    MSB/SHIFTL) tienen tamaño fijo.
    """
    max_columns = int(max_columns)
    if max_columns < 1:
        raise ValueError('max_columns debe ser positivo')
    H0, H1, VAL, _ = _construir_arboles_bf()
    C = {'work': work, 'R': work, 'cap': cap}
    nombres = (list(_BF_SCRATCH) + list(_BF_ESCALARES) +
               list(_BF_BANDERAS) + list(_RT_EXTRA))
    ocupado = work + 1 + cap + 16
    C['ESC_LOW'] = ocupado
    C['_TODOS'] = nombres
    for nombre in nombres:
        C[nombre] = ocupado
        ocupado += 1
    arrays = [
        ('H0', len(H0)), ('H1', len(H1)), ('VAL', len(VAL)),
        ('MSB', 256), ('SHIFTL', 256),
        ('DABS', 9), ('DNEG', 9),
        ('REF', max(8, max_columns + 8)), ('COD', max(8, max_columns + 8)),
    ]
    low = ocupado
    C['B'] = {}
    C['L'] = {}
    C['N'] = {}
    for nombre, tam in arrays:
        C['B'][nombre] = low
        C['L'][nombre] = low
        C['N'][nombre] = tam
        low += tam + 1
    C['A'] = low
    C['COR_TMP'] = low + 1
    C['TAM_TRABAJO'] = low - work + 1
    C['_valores_estaticos'] = {
        'H0': H0, 'H1': H1, 'VAL': VAL,
        'MSB': [i >> 7 for i in range(256)],
        'SHIFTL': [(i << 1) & 255 for i in range(256)],
        'DABS': [0, 0, 0, 1, 1, 2, 2, 3, 3],
        'DNEG': [0, 0, 0, 0, 1, 0, 1, 0, 1],
    }
    return C


def tamano_trabajo_runtime(*, cap=CAP_RUNTIME,
                           max_columns=MAX_COLUMNAS_RUNTIME):
    """Celdas contiguas que necesita la zona `work` del emisor runtime."""
    return disposicion_runtime(work=0, cap=cap,
                               max_columns=max_columns)['TAM_TRABAJO']


class _EmisorBFRuntime(_EmisorBF):
    """Decodificador CCITT BF con k/columns/rows/banderas en celdas runtime.

    A diferencia de `_EmisorBF`, que fija los parámetros al generar el
    programa, esta variante los lee de celdas de la cinta en tiempo de
    ejecución (para el lector de PDF que descubre `/DecodeParms` al vuelo).
    El flujo de entrada y la salida viven en la arena de paso 2 de
    `pdfparse.py`: se leen/escriben con `inflate.leer_dinamico` y
    `inflate.escribir_dinamico`, usando celdas auxiliares de la arena de
    estado como índice/valor/temporal (las celdas contiguas a un índice de
    la arena son huecos libres que el intrínseco usa como pasillo).
    """

    def __init__(self, b, C, *, work, cap, src_base, src_off, src_len,
                 dst_base, dst_off, out_len, cols, rows, kneg, kzero, kpos,
                 black_is1, encoded_byte_align, end_of_line,
                 src_menos_uno=True, sink=None):
        super().__init__(
            b, C, src=0, dst=0, src_len=src_len, out_len=out_len, work=work,
            cap=cap, k=-1, columns=C['N']['REF'], rows=1,
            black_is1=False, encoded_byte_align=False, end_of_line=False,
            end_of_block=True)
        self.src_base = src_base
        self.src_off = src_off
        self.dst_base = dst_base
        self.dst_off = dst_off
        # Origen de los parámetros runtime (celdas de la arena del parser).
        self.in_cols = cols
        self.in_rows = rows
        self.in_kneg = kneg
        self.in_kzero = kzero
        self.in_kpos = kpos
        self.in_bis1 = black_is1
        self.in_eba = encoded_byte_align
        self.in_eol = end_of_line
        self.in_src_off = src_off
        self.in_dst_off = dst_off
        self.in_src_len = src_len
        self.src_menos_uno = bool(src_menos_uno)
        # Consumidor opcional de bytes empaquetados (streaming de mascaras
        # grandes): si se da, escribir_buf llama sink(b, val) en vez de
        # escribir en la matriz de salida de la arena.
        self.sink = sink

    def copiar_param(self, dest, src):
        C = self.C
        b = self.b
        b.clear(dest)
        b.clear(C['S0'])
        b.copy(src, dest, C['S0'])

    # -- matrices en celdas alternas con accesos dinámicos de la arena --------
    def leer_arr(self, nombre, idx, out):
        C = self.C
        b = self.b
        b.clear(C['RG0'])
        b.clear(C['RG1'])
        b.clear(C['AXI'])
        b.clear(C['AXV'])
        b.clear(C['AXT'])
        b.clear(C['RTMP'])
        b.copy(idx, C['AXI'], C['RTMP'])
        inflate.leer_dinamico(b, C['B'][nombre], C['AXI'], C['AXV'],
                              C['AXT'])
        b.clear(out)
        b.clear(C['RTMP'])
        b.copy(C['AXV'], out, C['RTMP'])
        b.clear(C['AXV'])

    def escribir_arr(self, nombre, idx, val):
        C = self.C
        b = self.b
        b.clear(C['RG0'])
        b.clear(C['RG1'])
        b.clear(C['AXI'])
        b.clear(C['AXV'])
        b.clear(C['AXT'])
        b.clear(C['RTMP'])
        b.copy(idx, C['AXI'], C['RTMP'])
        b.copy(val, C['AXV'], C['RTMP'])
        inflate.escribir_dinamico(b, C['B'][nombre], C['AXI'], C['AXV'],
                                  C['AXT'])
        b.clear(C['AXV'])

    def init_tabla(self, nombre, valores):
        # Inicialización compacta: recorrido físico secuencial de la matriz
        # (paso 2 dentro de la región) con [-] + '+'*valor.  Evita saltos
        # largos de puntero del generador de decimales (el BF emitido baja
        # de ~20 MB a ~0,3 MB).  En la pasada solo=True no hay código.
        C = self.C
        b = self.b
        if b.solo:
            return
        tam = C['N'][nombre]
        base = C['B'][nombre]
        for i, val in enumerate(valores):
            pa = b._fis(base + i)
            d = pa - b.pos
            if d > 0:
                b.raw('>' * d)
            elif d < 0:
                b.raw('<' * (-d))
            b.raw('[-]')
            if val:
                b.raw('+' * val)

    # -- ganchos de parámetros runtime ---------------------------------------
    def _tras_fila(self):
        self.actualizar_ref()

    def _poner_t0_cols_mas_8(self):
        C = self.C
        self.copiar(C['T0'], C['COLS'])
        self.sumar_const(C['T0'], 8)

    def _poner_bitval(self):
        C = self.C
        b = self.b
        # black_is1: BITVAL = SEG_NEGRO (1 = negro)
        self.si(C['RBIS1'],
                lambda: self.copiar(C['BITVAL'], C['SEG_NEGRO']))

        # !black_is1: BITVAL = 1 si blanco (SEG_NEGRO == 0), si no 0
        def no_bis1():
            fz = self.flag()
            self.es_cero(C['SEG_NEGRO'], fz)
            b.clear(C['BITVAL'])
            b.if_(fz, lambda: b.add(C['BITVAL'], 1))

        fno = self.flag()
        self.es_cero(C['RBIS1'], fno)
        b.if_(fno, no_bis1)

    # -- E/S en la arena dinámica --------------------------------------------
    def leer_buf(self, basebuf, idx, out):
        C = self.C
        b = self.b
        b.clear(C['RG0'])
        b.clear(C['RG1'])
        b.clear(C['AXI'])
        b.clear(C['AXV'])
        b.clear(C['AXT'])
        b.copy(C['RSRCOFF'], C['AXI'], C['S6'])
        b.copy(idx, C['AXI'], C['S6'])
        inflate.leer_dinamico(b, self.src_base, C['AXI'], C['AXV'],
                              C['AXT'])
        if self.src_menos_uno:
            b.sub(C['AXV'], 1)
        b.clear(out)
        b.clear(C['S6'])
        b.copy(C['AXV'], out, C['S6'])
        b.clear(C['AXV'])

    def escribir_buf(self, basebuf, idx, val):
        if self.sink is not None:
            self.sink(self.b, val)
            return
        C = self.C
        b = self.b
        b.clear(C['RG0'])
        b.clear(C['RG1'])
        b.clear(C['AXI'])
        b.clear(C['AXV'])
        b.clear(C['AXT'])
        b.copy(C['RDSTOFF'], C['AXI'], C['S6'])
        b.copy(idx, C['AXI'], C['S6'])
        b.clear(C['S6'])
        b.copy(val, C['AXV'], C['S6'])
        inflate.escribir_dinamico(b, self.dst_base, C['AXI'],
                                  C['AXV'], C['AXT'])
        b.clear(C['AXV'])

    # -- preparación / post-línea con k runtime ------------------------------
    def preparar_inicio(self):
        C = self.C
        b = self.b

        def k0():
            self.consumir_relleno_eol(C['EOL_OK'])

        self.si(C['RKZERO'], k0)

        def kp():
            self.consumir_relleno_eol(C['EOL_OK'])
            fgo = self.flag()
            self.no_cero(C['ACT'], fgo)

            def leer_tag():
                self.hay_bits(C['FIN_EOL'])
                fh = self.flag()
                self.no_cero(C['FIN_EOL'], fh)
                b.if_(fh, lambda: self.leer_bit(C['TAG1D']))

            b.if_(fgo, leer_tag)

        self.si(C['RKPOS'], kp)

    def post_line_g3(self):
        C = self.C
        b = self.b

        def k0():
            self.si(C['REBA'], lambda: self.alinear_byte())
            self.consumir_relleno_eol(C['EOL_OK'])

            def eol_check():
                fno = self.flag()
                self.es_cero(C['EOL_OK'], fno)

                def falta():
                    self.poner(C['ERR'], 1)
                    self.clear(C['ACT'])

                b.if_(fno, falta)

            self.si(C['REOL'], eol_check)

        self.si(C['RKZERO'], k0)

        def kp():
            self.consumir_relleno_eol(C['EOL_OK'])
            fno = self.flag()
            self.es_cero(C['EOL_OK'], fno)

            def falta():
                self.poner(C['ERR'], 1)
                self.clear(C['ACT'])

            b.if_(fno, falta)
            fgo2 = self.flag()
            self.no_cero(C['ACT'], fgo2)

            def leer_tag():
                self.hay_bits(C['FIN_EOL'])
                fh = self.flag()
                self.no_cero(C['FIN_EOL'], fh)
                b.if_(fh, lambda: self.leer_bit(C['TAG1D']))

            b.if_(fgo2, leer_tag)

        self.si(C['RKPOS'], kp)

    def emitir(self):
        C = self.C
        b = self.b
        # Copia única de parámetros arena -> zona de trabajo contigua.
        self.copiar_param(C['RCOLS'], self.in_cols)
        self.copiar_param(C['RROWS'], self.in_rows)
        self.copiar_param(C['RKNEG'], self.in_kneg)
        self.copiar_param(C['RKZERO'], self.in_kzero)
        self.copiar_param(C['RKPOS'], self.in_kpos)
        self.copiar_param(C['RBIS1'], self.in_bis1)
        self.copiar_param(C['REBA'], self.in_eba)
        self.copiar_param(C['REOL'], self.in_eol)
        self.copiar_param(C['RSRCOFF'], self.in_src_off)
        self.copiar_param(C['RDSTOFF'], self.in_dst_off)
        self.copiar_param(C['RSRCLEN'], self.in_src_len)
        self.copiar(C['COLS'], C['RCOLS'])
        self.poner(C['DOS'], 2)
        self.poner(C['M64'], 64)
        self.clear(C['ZERO'])
        self.clear(C['POS'])
        self.copiar(C['REST'], C['RSRCLEN'])
        self.clear(C['BYTE'])
        self.clear(C['NBITS'])
        self.clear(C['ERR'])
        self.poner(C['ACT'], 1)
        self.clear(C['OUT'])
        self.clear(C['OBYTE'])
        self.clear(C['OBITS'])
        self.clear(C['TAG1D'])
        self.clear(C['EOL_OK'])
        self.clear(C['FIN_EOL'])
        self.clear(C['PK_VAL'])
        self.clear(C['PK_CNT'])
        self.clear(C['LOOP_AUX'])
        self.copiar(C['QUEDAN'], C['RROWS'])

        # Rows == 0 no puede entrar en el bucle (QUEDAN-- desbordaría):
        # se apaga ACT y la salida queda vacía (el llamador la rechaza).
        fz = self.flag()
        self.es_cero(C['QUEDAN'], fz)
        b.if_(fz, lambda: b.clear(C['ACT']))
        self.poner(C['SEGUIR'], 1)
        self.iniciar_ref()
        self.preparar_inicio()

        def activo():
            fdec = self.flag()
            self.no_cero(C['ACT'], fdec)

            def decode():
                def d2d():
                    self.decodificar_fila_2d()

                def d1d():
                    self.decodificar_fila_1d()

                self.si(C['RKNEG'], d2d)
                self.si(C['RKZERO'], d1d)

                def kpos_sel():
                    def f1():
                        self.decodificar_fila_1d()

                    def f0():
                        self.decodificar_fila_2d()

                    self.si(C['TAG1D'], f1)
                    fz1 = self.flag()
                    self.es_cero(C['TAG1D'], fz1)
                    b.if_(fz1, f0)

                self.si(C['RKPOS'], kpos_sel)

            b.if_(fdec, decode)
            b.sub(C['QUEDAN'], 1)
            fq = self.flag()
            self.es_cero(C['QUEDAN'], fq)
            self.copiar(C['SEGUIR'], C['ACT'])
            b.if_(fq, lambda: b.clear(C['SEGUIR']))
            fcont = self.flag()
            self.no_cero(C['SEGUIR'], fcont)

            def post():
                self.post_line_g3()
                self.copiar(C['SEGUIR'], C['ACT'])

            b.if_(fcont, post)

        def fila():
            b.clear(C['SEGUIR'])
            fhay = self.flag()
            self.no_cero(C['ACT'], fhay)
            b.if_(fhay, activo)

        b.while_(C['SEGUIR'], fila)
        b.clear(self.out_len)
        b.clear(C['S0'])
        b.copy(C['OUT'], self.out_len, C['S0'])


def emitir_ccitt_runtime(b, *, work, cap=CAP_RUNTIME,
                         max_columns=MAX_COLUMNAS_RUNTIME,
                         src_base, src_off, src_len,
                         dst_base, dst_off, out_len,
                         cols, rows, kneg, kzero, kpos,
                         black_is1, encoded_byte_align, end_of_line,
                         src_menos_uno=True, sink=None):
    """Añade a `b` un CCITT BF con parámetros leídos en tiempo de ejecución.

    Pensado para el runtime BF de `lector.py`/`pdfparse.py` (arena de paso
    2): `src_base`/`dst_base` son bases lógicas de la arena (p. ej.
    `PDF_BASE` e `IMG_BASE`), `src_off`/`dst_off` celdas con el
    desplazamiento de entrada/salida, `src_len` celda con la longitud de
    entrada, `out_len` celda donde se deja la longitud decodificada, `cols`
    y `rows` celdas con columnas/filas (ya validadas <= `max_columns`),
    `kneg`/`kzero`/`kpos` banderas 0/1 de la categoría de `/K`,
    `black_is1`/`encoded_byte_align`/`end_of_line` banderas 0/1.  Con
    `src_menos_uno=True` los bytes de la arena de entrada están guardados
    como byte+1 (como los lee `pdfparse.leer_pdf`).  Los accesos dinámicos
    usan las celdas contiguas AXI/AXV/AXT del propio layout (con huecos
    libres RG0/RG1), no celdas del parser.  Devuelve el layout `C` del
    emisor (con la celda `ERR` del trabajo y `OUT`/estado en `work`).
    """
    if b.arena is None:
        raise ValueError('emitir_ccitt_runtime requiere b.arena (arena de '
                         'paso 2 de pdfparse.py)')
    C = disposicion_runtime(work=work, cap=cap, max_columns=max_columns)
    E = _EmisorBFRuntime(
        b, C, work=work, cap=cap, src_base=src_base, src_off=src_off,
        src_len=src_len, dst_base=dst_base, dst_off=dst_off,
        out_len=out_len, cols=cols, rows=rows, kneg=kneg, kzero=kzero,
        kpos=kpos, black_is1=black_is1,
        encoded_byte_align=encoded_byte_align, end_of_line=end_of_line,
        src_menos_uno=src_menos_uno, sink=sink)
    for nombre in C['_TODOS']:
        b.clear(C[nombre])
    for nombre, valores in C['_valores_estaticos'].items():
        E.init_tabla(nombre, valores)
    E.emitir()
    return C
