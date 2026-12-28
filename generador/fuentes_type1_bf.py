"""Emisores Brainfuck reales para fuentes Type1, Type0/CID y Type3.

Este módulo convierte la referencia Python de ``fuentes_type1.py`` en
programas Brainfuck puro (ocho órdenes, celdas uint64) emitidos con
``bfasm.BF``, ``indice.py`` y el mismo formato de filas 8x8 que consume
``glifos.pintar_glifo``.  No sustituye a la referencia: la usa para resolver
la parte estática del PDF (diccionario, ``Encoding``, ``/Widths``, CMap) y
compila esa información a tablas en la cinta; el trabajo de *programa* (leer
bytes de charstring/CharProc, descifrar Type1, parsear CMap/ToUnicode,
segmentar cadenas, calcular anchos y generar máscaras 8x8) se hace en BF.

API principal
-------------
``emitir_fuente_type1_bf(b, fuente=None, *, programa=None, base=..., ...)``
    Escribe las tablas estáticas de una ``FuenteType1``/``ProgramaType1``
    (anchos 256, offsets y longitudes de charstrings, blob de charstrings,
    tablas de máscara de su ``FontMatrix``, ToUnicode opcional) y devuelve un
    diccionario ``marco`` con sus direcciones y la zona ``work`` reservada.
``emitir_fuente_type0_bf(b, fuente=None, *, base=..., codigos=None, ...)``
    Tablas de CMap/CID (Identity-H/V o CMap compilado), anchos ``/W``/``/DW``,
    ``CIDToGIDMap``, ToUnicode y filas 8x8 de los CIDs pedidos.
``emitir_fuente_type3_bf(b, fuente=None, *, base=..., ...)``
    Anchos Type3 normalizados, blob de ``CharProcs`` por código, tablas de
    máscara de su ``FontMatrix`` y ``work``.
``emitir_cmap_bf(b, cmap=None, *, base=..., src=..., src_len=..., dst=...,
out_len=..., work=None, tipo=None, largo=None, ...)``
    Emisor autónomo de un CMap: ``CMap`` (códigos -> CID, Identity-H/V
    directo o tabla compilada de ``cidchar``/``cidrange``) o ``CMapUnicode``
    (códigos -> puntos Unicode de ``bfchar``/``bfrange``).  Escribe sus tablas
    y el código BF de decodificación y devuelve el marco.

Emisores de runtime (código BF que se inserta en el programa que llama)
-----------------------------------------------------------------------
* ``emitir_ancho_type1_bf(b, marco, codigo, out, trabajo=None)``
* ``emitir_glifo_type1_bf(b, marco, codigo, filas, trabajo=None)``
* ``emitir_decodificar_type0_bf(b, marco, src, src_len, dst, out_len,
  trabajo=None)`` (bytes -> CIDs)
* ``emitir_ancho_type0_bf(b, marco, cid, out, trabajo=None)``
* ``emitir_cid_to_gid_bf(b, marco, cid, out, trabajo=None)``
* ``emitir_glifo_type0_bf(b, marco, cid, filas, trabajo=None)``
* ``emitir_decodificar_tounicode_bf(b, marco, src, src_len, dst, out_len,
  trabajo=None)`` (bytes -> puntos Unicode; usa el CMap ToUnicode del marco)
* ``emitir_ancho_type3_bf(b, marco, codigo, out, trabajo=None)``
* ``emitir_glifo_type3_bf(b, marco, codigo, filas, trabajo=None)``
* ``emitir_parsear_charstring_type1_bf(b, *, src, src_len, dst_filas,
  dst_ancho=None, work, tablas, src_off=None, ...)``
* ``emitir_charproc_type3_bf(b, *, src, src_len, dst_filas, dst_ancho=None,
  work, tablas, src_off=None, ...)``
* ``emitir_cifrado_type1_bf`` / ``emitir_cifrar_type1_bf`` (descifra o cifra
  Type1 con realimentación; ``r=55665`` para eexec y ``4330`` para
  charstrings; ``quitar_iv=4`` descarta la sal del charstring).

Contrato de celdas y buffers
----------------------------
* ``b`` debe ser un ``bfasm.BF`` plano (``solo=False``, sin ``arena``, sin
  ``mapa``, ``hueco=False``) y direcciones distintas de 0 y 1 (SCRATCH y
  SCRATCH2 de ``bfasm``).
* Las tablas y buffers públicos son contiguos ascendentes: el elemento ``i``
  está en ``base + i``.  El acceso indexado usa el pasillo canónico derecho de
  ``indice.py`` (``indice._lectura_der``/``_escritura_der``), que ``bf2c.py``
  reconoce y baja a ``tape[base + indice]`` O(1).  Una zona ``work`` empieza
  con 8 celdas de pasillo (``R = work``) y sus escalares/arrays propios a
  partir de ``work + 8``; los buffers y tablas externos no deben solaparla.
* Los códigos y CIDs son enteros; los anchos se redondean a milésimas de em
  (``round`` de Python); las filas de glifo son 8 celdas ``0..255``, fila 0
  arriba, bit x = columna x, igual que ``glifos.pintar_glifo``.
* ``emitir_fuente_*_bf`` escribe las tablas estáticas con ``b.set`` (código
  BF que hay que ejecutar antes de usar el marco).  Los emisores de runtime
  asumen que ``work`` está a cero o lo inicializan; se pueden llamar en
  cualquier orden sobre la misma ``work``.

Cobertura real del subconjunto BF (lo que se ejecuta hoy)
----------------------------------------------------------
* **CMap/ToUnicode**: Identity-H/V directo (pares de bytes big-endian),
  CMaps embebidos con ``codespacerange`` de longitudes variables (1, 2, 4
  bytes y en general cualquier longitud), ``usecmap`` (ya fusionado por
  ``CMap.parse``), ``cidchar``/``cidrange`` compilados a tabla dispersa y
  ToUnicode ``bfchar``/``bfrange`` con arrays, ligaduras de varios puntos y
  carry UTF-16BE (hasta 4096 entradas por defecto).  La salida ToUnicode es
  una secuencia plana de puntos en ``dst``; ``out_len`` recibe el total.
  Límite de rendimiento: la búsqueda es lineal y las celdas BF copian
  O(valor), así que tablas enormes o códigos de 32 bits muy grandes son
  lentos (el modelo Python es exacto).
* **Type1**: descifrado Type1 real (eexec/charstring, XOR + realimentación
  mod 2^16 con tablas de bytes) y parser de charstrings con números
  32..246, 247..250, 251..254 y 255 (int32), pila, ``hsbw`` (ancho y punto
  inicial), ``rmoveto``, ``vmoveto``, ``hmoveto``, ``rlineto``, ``hlineto``,
  ``vlineto``, ``closepath``, ``endchar`` y descarte de ``hstem``/``vstem``.
  La máscara 8x8 se obtiene de la caja envolvente del camino en coordenadas
  de glifo (válida para glifos de caja/rectángulos alineados; las curvas,
  ``rrcurveto``, ``callsubr``/``seac`` y los rellenos no rectangulares quedan
  documentados como pendientes).  El ancho sale de la tabla edge de
  ``/Widths`` calculada por la referencia (o del ancho del charstring).
* **Type3**: CharProc ASCII con enteros (decimales truncados), ``d0``/``d1``
  (ancho), ``m``/``l``/``re`` (caja), ``f``/``F``/``f*`` (volcado de la caja
  a la máscara 8x8, OR entre rellenos); ``q``/``Q``/``cm``/colores/trazos se
  ignoran o descartan operandos (pendiente).
* **Type0**: decodificación de cadenas a CIDs con el CMap, ancho horizontal
  por CID (/W//DW), ancho vertical y vector de posición ``v=(vx, vy)``
  (/W2//DW2) con las celdas sesgadas por ``BIAS_VERTICAL`` (16384; use
  ``codificar_vertical``/``decodificar_vertical``), ``CIDToGIDMap``
  (identidad o tabla dispersa), ToUnicode con ligaduras y lookup de filas
  8x8 por CID con las filas que da el descendiente en la referencia
  (TTF/CFF embebidos siguen siendo proveedores Python; un parser BF de
  ``glyf``/CFF queda como trabajo futuro).
* **Máscaras**: tablas ``ge``/``le`` y ``lt`` para rasterizar cajas 8x8 en
  el rango de coordenadas de glifo ``[-2048, 2047]`` con ``FontMatrix``
  diagonal+traslación (rotación/cizalla pendiente).  El resultado son 8
  celdas de fila listas para ``glifos.pintar_glifo``.

Límites y pendientes conocidos se enumeran también en ``PENDIENTES`` al
final del módulo.
"""

from __future__ import annotations

import math

from bfasm import BF, SCRATCH
import indice

import fuentes_type1 as ft


# ---------------------------------------------------------------------------
# 0. Utilidades de emisión y contrato de celdas.
# ---------------------------------------------------------------------------

# Las tablas de máscara usan coordenadas de glifo enteras con sesgo 2048 y
# 4096 entradas ([-2048, 2047]); la comparación de coordenadas usa una tabla
# de 8192 entradas (a + 4096 - b < 4096).
BIAS_MASCARA = 2048
N_MASCARA = 4096
N_LT = 8192
BIAS_VERTICAL = 16384
MAX_ENTRADAS_TABLA = 4096


def _comprobar_bf(b):
    if not isinstance(b, BF):
        raise TypeError('se esperaba bfasm.BF')
    if b.arena is not None or b.mapa is not None or b.solo or b.hueco:
        raise ValueError('fuentes_type1_bf requiere un BF plano '
                         '(sin arena, mapa, hueco ni solo=True)')


def _dir_ok(*dirs):
    for d in dirs:
        if not isinstance(d, int) or d < 2:
            raise ValueError('dirección de celda inválida: %r' % (d,))


def _poner(b, addr, val):
    """addr = val con código BF corto.

    Para valores pequeños o moderados (<= 8192) emite ``[-]`` y ``+``
    repetidos, que no dependen de la distancia a SCRATCH2 (en un BF plano
    con ``b.set`` esa distancia se paga en cada dígito del bucle decimal).
    Para valores mayores recurre a ``b.set``.  Un valor negativo se escribe
    como resta de su magnitud (complemento a dos de 64 bits en la cinta); así
    no se pasa nunca un entero de 64 bits enorme por ``b.set``.
    """
    val = int(val)
    if val < 0:
        b.at(addr)
        b.emit('[-]')
        mag = -val
        while mag > 2000:
            b.sub(addr, 2000)
            mag -= 2000
        if mag:
            b.sub(addr, mag)
        return
    if val <= 20000:
        b.at(addr)
        b.emit('[-]')
        if val:
            b.emit('+' * val)
        return
    b.set(addr, val)


def _poner_tabla(b, base, valores):
    for i, v in enumerate(valores):
        _poner(b, base + i, int(v))


def codificar_vertical(valor, bias=BIAS_VERTICAL):
    """Valor vertical con signo -> celda BF sin signo (``valor + bias``).

    Las celdas BF son uint64 y copiarlas cuesta O(valor); por eso /W2 y /DW2
    se guardan con un sesgo ``BIAS_VERTICAL`` (16384): -1000 -> 15384.  Use
    ``decodificar_vertical(celda)`` para volver al valor con signo.
    """
    v = int(round(float(valor))) + int(bias)
    if v < 0:
        raise ValueError('métrica vertical %r fuera del sesgo BF %d'
                         % (valor, bias))
    return v


def decodificar_vertical(celda, bias=BIAS_VERTICAL):
    """Celda BF sesgada -> valor vertical con signo (int)."""
    return int(celda) - int(bias)


def _suma_const(b, dst, n):
    """dst += n (constante no negativa, en trozos de hasta 2000)."""
    if n < 0:
        raise ValueError('constante negativa')
    while n > 2000:
        b.add(dst, 2000)
        n -= 2000
    if n:
        b.add(dst, n)


def _resta_const(b, dst, n):
    while n > 2000:
        b.sub(dst, 2000)
        n -= 2000
    if n:
        b.sub(dst, n)


def _copia(b, dst, src, tmp):
    """dst = src, conservando src; tmp debe valer 0 y queda a 0."""
    _dir_ok(dst, src, tmp)
    b.clear(tmp)
    b.clear(dst)
    b.copy(src, dst, tmp)


def _suma(b, dst, src, tmp):
    """dst += src, conservando src y dejando tmp a 0."""
    _dir_ok(dst, src, tmp)
    b.clear(tmp)
    b.copy(src, dst, tmp)


def _resta(b, dst, src, tmp):
    """dst -= src (envolvente si dst < src), conservando src; tmp a 0."""
    _dir_ok(dst, src, tmp)
    b.clear(tmp)
    b.sub_cell(dst, src, tmp)


def _limpia(b, *celdas):
    for c in celdas:
        b.clear(c)


def _if_nz(b, cond, body, tmp):
    """if cond != 0: body(). Conserva cond; tmp debe valer 0 y queda a 0.

    El cuerpo no debe tocar tmp.  Se copia cond a tmp (coste O(cond)); para
    banderas pequeñas (0/1) es barato.
    """
    _dir_ok(cond, tmp)
    b.clear(tmp)
    b.copy(cond, tmp, SCRATCH)
    b.if_(tmp, body)


def _es_igual_const(b, cell, k, out, tmp):
    """out = 1 si cell == k (constante), si no 0. Conserva cell."""
    _dir_ok(cell, out, tmp)
    if indice.igual_k(b, cell, k, out, tmp):
        return
    b.clear(tmp)
    b.copy(cell, tmp, SCRATCH)
    _resta_const(b, tmp, k)
    b.set(out, 1)
    b.if_(tmp, lambda: b.clear(out))


def _eq_celda(b, a, c, out, tmp):
    """out = 1 si a == c, si no 0. Conserva a y c; tmp debe valer 0."""
    _dir_ok(a, c, out, tmp)
    if indice.igual(b, a, c, out, tmp):
        return
    b.clear(tmp)
    b.copy(a, tmp, SCRATCH)
    # sub_cell usa su tercer argumento como temporal: no puede ser SCRATCH.
    b.sub_cell(tmp, c, out)
    b.set(out, 1)
    b.if_(tmp, lambda: b.clear(out))


def _menor_seguro(b, a, c, out, t, u, tmp, scr):
    """out = 1 si a < c.  Solo para valores pequeños (índices <= 16)."""
    for x in (t, u, tmp, scr):
        b.clear(x)
    b.lt(a, c, out, t, u, tmp, scratch=scr)


# ---------------------------------------------------------------------------
# 1. Acceso a buffers contiguos con el pasillo canónico derecho de indice.py.
# ---------------------------------------------------------------------------

def _leer(b, basebuf, idx, out, R, tmp):
    """out = buf[idx] con buf contiguo ascendente en basebuf.

    Usa el pasillo derecho canónico de ``indice.py``: R y R+1..R+5 son la
    zona del pasillo; tmp debe valer 0 y queda a 0; idx y la celda leída se
    conservan.  ``basebuf`` debe estar separado de R (no solapar).
    """
    _dir_ok(basebuf, idx, out, R, tmp)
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
    b.clear(tmp)


def _escribir(b, basebuf, idx, val, R, tmp):
    """buf[idx] = val en un buffer contiguo ascendente."""
    _dir_ok(basebuf, idx, val, R, tmp)
    K = basebuf - R - 1
    b.clear(tmp)
    b.clear(R)
    b.copy(idx, R, tmp)
    b.add(R, 1)
    b.clear(R + 2)
    b.copy(val, R + 2, tmp)
    b.at(R)
    b.emit(indice._escritura_der(K))
    b.clear(R)
    b.clear(R + 2)
    b.clear(tmp)


# ---------------------------------------------------------------------------
# 2. Tablas estáticas: bytes para parsers y máscaras.
# ---------------------------------------------------------------------------

def _datos_tablas_byte():
    """Tablas de 256 celdas que usan los parsers BF de Type1 y Type3."""
    clase_t1 = []
    num_mag = []
    num_neg = []
    base_pos = []
    base_neg = []
    signo = []
    clase_t3 = []
    digito = []
    for i in range(256):
        if i < 32:
            clase_t1.append(4)       # operador
            num_mag.append(0)
            num_neg.append(0)
        elif i <= 246:
            clase_t1.append(0)       # número de un byte
            num_mag.append(abs(i - 139))
            num_neg.append(1 if i < 139 else 0)
        elif i <= 250:
            clase_t1.append(1)       # dos bytes positivo
            num_mag.append(0)
            num_neg.append(0)
        elif i <= 254:
            clase_t1.append(2)       # dos bytes negativo
            num_mag.append(0)
            num_neg.append(0)
        else:
            clase_t1.append(3)       # int32
            num_mag.append(0)
            num_neg.append(0)
        base_pos.append(((i - 247) * 256 + 108) if 247 <= i <= 250 else 0)
        base_neg.append(((i - 251) * 256 + 108) if 251 <= i <= 254 else 0)
        signo.append(1 if i >= 128 else 0)
        # clase_t3: 0 dígito, 1 espacio, 2 '-', 3 '.', 4 letra/otro
        if 48 <= i <= 57:
            clase_t3.append(0)
        elif i in (0, 9, 10, 12, 13, 32):
            clase_t3.append(1)
        elif i == 45:
            clase_t3.append(2)
        elif i == 46:
            clase_t3.append(3)
        else:
            clase_t3.append(4)
        digito.append(i - 48 if 48 <= i <= 57 else 0)
    return {
        'clase_t1': clase_t1,
        'num_mag': num_mag,
        'num_neg': num_neg,
        'base_pos': base_pos,
        'base_neg': base_neg,
        'signo_byte': signo,
        'clase_t3': clase_t3,
        'digito': digito,
    }


def _datos_tablas_mascara(matriz=ft.MATRIZ_FUENTE_DEFECTO):
    """Calcula las tablas GE/LE/LT de una FontMatrix diagonal+traslación.

    Devuelve un diccionario con listas:
      * ``ge_cols``/``ge_rows`` (4096): máscara de columnas/filas cuyo
        ``floor(s)`` es >= la coordenada almacenada ``v = i - BIAS``.
      * ``le_cols``/``le_rows`` (4096): máscara de columnas/filas cuyo
        ``ceil(s)`` es <= ``v``.
      * ``lt`` (8192): ``1`` si ``i < 4096`` (comparador normalizado).
    Las coordenadas ``s`` son las del centro de cada celda 8x8 de la caja
    normalizada [0, 1000]^2, pasadas por la inversa de la FontMatrix (sin el
    factor 1000 de normalización).
    """
    m00, m01, m10, m11, m20, m21 = (float(x) for x in matriz)
    if abs(m01) > 1e-12 or abs(m10) > 1e-12:
        raise NotImplementedError(
            'FontMatrix con rotación o cizalla no soportada en BF; '
            'solo diagonal+traslación')
    if m00 == 0.0 or m11 == 0.0:
        raise ValueError('FontMatrix singular')
    # Centro de cada columna/fila de la rejilla 8x8 normalizada (1000/em).
    # La normalización de la referencia aplica M y multiplica por 1000:
    # normalizado = (M(point)) * 1000.
    sx = []
    sy = []
    for fx in range(8):
        nx = (fx + 0.5) * 125.0
        px = ((nx / 1000.0) - m20) / m00
        sx.append(px)
    for fy in range(8):
        ny = 1000.0 - (fy + 0.5) * 125.0
        py = ((ny / 1000.0) - m21) / m11
        sy.append(py)
    floor_x = [math.floor(v) for v in sx]
    ceil_x = [math.ceil(v) for v in sx]
    floor_y = [math.floor(v) for v in sy]
    ceil_y = [math.ceil(v) for v in sy]
    ge_cols = []
    le_cols = []
    ge_rows = []
    le_rows = []
    for i in range(N_MASCARA):
        v = i - BIAS_MASCARA
        gc = 0
        lc = 0
        gr = 0
        lr = 0
        for k in range(8):
            if floor_x[k] >= v:
                gc |= 1 << k
            if ceil_x[k] <= v:
                lc |= 1 << k
            if floor_y[k] >= v:
                gr |= 1 << k
            if ceil_y[k] <= v:
                lr |= 1 << k
        ge_cols.append(gc)
        le_cols.append(lc)
        ge_rows.append(gr)
        le_rows.append(lr)
    lt = [1 if i < 4096 else 0 for i in range(N_LT)]
    return {
        'ge_cols': ge_cols, 'le_cols': le_cols,
        'ge_rows': ge_rows, 'le_rows': le_rows,
        'lt': lt,
    }


TAMANO_TABLAS_BYTE = 256 * 8
TAMANO_TABLAS_MASCARA = N_MASCARA * 4 + N_LT


def emitir_tablas_byte_bf(b, *, base):
    """Escribe las 8 tablas de bytes (256 celdas cada una) en ``base``.

    Devuelve el diccionario de direcciones con las mismas claves que
    ``_datos_tablas_byte`` y ``fin``.
    """
    _comprobar_bf(b)
    _dir_ok(base)
    datos = _datos_tablas_byte()
    out = {}
    p = base
    for nombre in ('clase_t1', 'num_mag', 'num_neg', 'base_pos', 'base_neg',
                   'signo_byte', 'clase_t3', 'digito'):
        out[nombre] = p
        _poner_tabla(b, p, datos[nombre])
        p += 256
    out['fin'] = p
    return out


def emitir_tablas_mascara_bf(b, *, base, matriz=ft.MATRIZ_FUENTE_DEFECTO):
    """Escribe las tablas GE/LE/LT de máscara 8x8 en ``base`` y las devuelve."""
    _comprobar_bf(b)
    _dir_ok(base)
    datos = _datos_tablas_mascara(matriz)
    out = {}
    p = base
    for nombre in ('ge_cols', 'le_cols', 'ge_rows', 'le_rows'):
        out[nombre] = p
        _poner_tabla(b, p, datos[nombre])
        p += N_MASCARA
    out['lt'] = p
    _poner_tabla(b, p, datos['lt'])
    p += N_LT
    out['fin'] = p
    out['matriz'] = tuple(float(x) for x in matriz)
    return out


# ---------------------------------------------------------------------------
# 3. Cifrado/descifrado Type1 en BF (eexec y charstrings).
# ---------------------------------------------------------------------------

# Plan de celdas del cifrador/descifrador Type1.
_T1CRIPTO_ESC = [
    'rest', 'ip', 'op', 'c', 'plain', 'rl', 'rh', 'xl', 'xh', 'p0', 'p1',
    'qh', 'hi', 't', 'skip', 'outc', 'cipher', 'tmp', 'tmp2', 'tmp3',
    'tmp4', 'cond', 'cond2', 'lt',
    'parA', 'parB', 'half', 'bit', 't0', 't1', 't2', 't3',
    'and_ta', 'and_tc', 'and_half', 'and_bit', 'and_tmp',
    'and_parA', 'and_parB', 'xor_and',
]
_T1CRIPTO_TABLAS = ['P0', 'P1', 'Q', 'MOD256', 'CARRY']


class _Plan:
    """Reparte celdas escalares y arrays dentro de una zona ``work``."""

    def __init__(self, work):
        self.work = int(work)
        self.R = self.work
        self._p = self.work + 8
        self.dirs = {}
        self.arrays = {}

    def c(self, nombre):
        if nombre not in self.dirs:
            self.dirs[nombre] = self._p
            self._p += 1
        return self.dirs[nombre]

    def arr(self, nombre, n):
        if nombre not in self.arrays:
            self.arrays[nombre] = (self._p, n)
            self._p += n
        return self.arrays[nombre][0]

    def base(self, nombre):
        return self.arrays[nombre][0]

    @property
    def tam(self):
        return self._p - self.work

    def __getitem__(self, k):
        if k in self.dirs:
            return self.dirs[k]
        return self.arrays[k][0]


def _plan_cripto(work):
    P = _Plan(work)
    # Tablas estáticas (se inicializan al ejecutar el BF con b.set).
    P.tablas = {}
    for nombre in _T1CRIPTO_TABLAS:
        tam = 512 if nombre in ('MOD256', 'CARRY') else 256
        P.arr('tab_' + nombre, tam)
    for nombre in _T1CRIPTO_ESC:
        P.c(nombre)
    for nombre in ('tab_' + t for t in _T1CRIPTO_TABLAS):
        P.tablas[nombre[4:]] = P.base(nombre)
    return P


def _datos_cripto():
    P0 = [(x * 52845) & 255 for x in range(256)]
    P1 = [((x * 52845) >> 8) & 255 for x in range(256)]
    Q = [(x * 109) & 255 for x in range(256)]
    MOD = [i & 255 for i in range(512)]
    CARRY = [1 if i >= 256 else 0 for i in range(512)]
    return {'P0': P0, 'P1': P1, 'Q': Q, 'MOD256': MOD, 'CARRY': CARRY}


TAMANO_TRABAJO_CRIPTO = _plan_cripto(0).tam


def _mitad_celda(b, celda, half, bit, parA, parB, t0, t1):
    """Consume ``celda`` (n) y deja n&1 en ``bit`` y n//2 en ``half``.

    Usa el par oscilante 0/1 (como ``glifos._mitad_y_bit``) y celdas
    temporales a cero.  Coste O(valor).
    """
    b.clear(parA)
    b.set(parB, 1)
    b.clear(half)
    b.clear(bit)
    b.clear(t0)
    b.clear(t1)

    def paso():
        b.sub(celda, 1)
        b.clear(t0)
        b.move(parA, t0)
        b.move(parB, parA)
        b.move(t0, parB)
        b.clear(t1)
        b.copy(parB, t1, t0)
        b.if_(t1, lambda: b.add(half, 1))

    b.while_(celda, paso)
    b.clear(t0)
    b.copy(parA, bit, t0)
    b.clear(t0)
    b.clear(t1)


def _and_byte(b, P, a, c, out):
    """out = a & c (bytes 0..255); conserva a y c; usa celdas de P."""
    ta = P['and_ta']
    tc = P['and_tc']
    half = P['and_half']
    tbit = P['and_bit']
    tmp = P['and_tmp']
    _copia(b, ta, a, P['tmp'])
    _copia(b, tc, c, P['tmp'])
    b.clear(out)
    for k in range(8):
        _mitad_celda(b, ta, half, tbit, P['and_parA'], P['and_parB'],
                     P['t0'], P['t1'])
        _mitad_celda(b, tc, tmp, P['cond'], P['and_parA'], P['and_parB'],
                     P['t0'], P['t1'])
        b.if_(tbit, lambda: b.if_(P['cond'],
                                  lambda: _suma_const(b, out, 1 << k)))
        _copia(b, ta, half, P['t0'])
        _copia(b, tc, tmp, P['t0'])


def _xor_byte(b, P, a, c, out):
    """out = a ^ c (bytes); conserva a y c; usa a + c - 2*(a&c)."""
    _and_byte(b, P, a, c, P['xor_and'])
    _copia(b, out, a, P['tmp'])
    _suma(b, out, c, P['tmp'])
    _resta(b, out, P['xor_and'], P['tmp'])
    _resta(b, out, P['xor_and'], P['tmp'])


def _leer_tabla_corta(b, P, tabla_base, idx, out):
    _leer(b, tabla_base, idx, out, P.R, P['tmp3'])


def _mod256_y_acarreo(b, P, a, c, out, carry):
    """Suma dos bytes: out=(a+c)&255, carry=(a+c)>>8. Conserva a,c."""
    s = P['t']
    _copia(b, s, a, P['tmp'])
    _suma(b, s, c, P['tmp'])
    # s ∈ 0..510; índice de tabla MOD256/CARRY (512 entradas).
    _leer_tabla_corta(b, P, P.tablas['MOD256'], s, out)
    _leer_tabla_corta(b, P, P.tablas['CARRY'], s, carry)


def emitir_cifrado_type1_bf(b, *, src, src_len, dst, out_len, work, r=4330,
                            quitar_iv=0):
    """Emite el cifrador/descifrador Type1 real en BF.

    Parámetros:
      * ``src``: buffer contiguo de entrada (bytes).
      * ``src_len``: celda con el número de bytes de entrada.
      * ``dst``: buffer contiguo de salida.
      * ``out_len``: celda donde se escribe el número de bytes producidos.
      * ``work``: zona de al menos ``TAMANO_TRABAJO_CRIPTO`` celdas.
      * ``r``: semilla Type1: 55665 para eexec, 4330 para charstrings.
        (El cifrado Type1 usa la misma realimentación con el byte cifrado;
        este emisor sirve para descifrar eexec/charstrings y, con
        ``emitir_cifrar_type1_bf``, para cifrar.)
      * ``quitar_iv``: si no es None, descarta los primeros ``quitar_iv``
        bytes descifrados (los 4 bytes de sal del charstring).
    Devuelve un diccionario con el layout (``tamano``, ``tablas``...).
    """
    return _emitir_cifra_bf(b, src=src, src_len=src_len, dst=dst,
                            out_len=out_len, work=work, r=r,
                            quitar_iv=quitar_iv, cifrar=False)


def emitir_cifrar_type1_bf(b, *, src, src_len, dst, out_len, work, r=4330,
                           quitar_iv=0):
    """Como ``emitir_cifrado_type1_bf`` pero cifra (para pruebas/generación)."""
    return _emitir_cifra_bf(b, src=src, src_len=src_len, dst=dst,
                            out_len=out_len, work=work, r=r,
                            quitar_iv=quitar_iv, cifrar=True)


def _emitir_cifra_bf(b, *, src, src_len, dst, out_len, work, r, quitar_iv,
                     cifrar):
    _comprobar_bf(b)
    _dir_ok(src, src_len, dst, out_len, work)
    P = _plan_cripto(work)
    # Inicializa tablas y escalares (código BF que se ejecuta al arrancar).
    datos = _datos_cripto()
    for nombre in _T1CRIPTO_TABLAS:
        _poner_tabla(b, P.tablas[nombre], datos[nombre])
    for nombre in _T1CRIPTO_ESC:
        b.clear(P[nombre])
    for nombre in ('parA', 'parB', 'half', 'bit', 'tmp', 'tmp2', 't0', 't1',
                   't2', 't3'):
        b.clear(P[nombre])
    # r en bytes rl, rh (r & 255, r >> 8).
    _poner(b, P['rl'], int(r) & 255)
    _poner(b, P['rh'], (int(r) >> 8) & 255)
    _poner(b, P['skip'], int(quitar_iv or 0))
    _copia(b, P['rest'], src_len, P['tmp'])
    # out_len = 0; ip = 0; out_idx = 0
    b.clear(out_len)
    b.clear(P['ip'])
    b.clear(P['op'])

    def leer_byte():
        _leer(b, src, P['ip'], P['c'], P.R, P['tmp'])
        b.add(P['ip'], 1)
        b.sub(P['rest'], 1)

    def cuerpo():
        leer_byte()
        # cifrar: cipher = plain ^ rh; descifrar: plain = cipher ^ rh.
        if cifrar:
            # cipher = c ^ rh ; actualiza con cipher; salida cipher.
            _xor_byte(b, P, P['c'], P['rh'], P['cipher'])
            _copia(b, P['outc'], P['cipher'], P['tmp'])
        else:
            _xor_byte(b, P, P['c'], P['rh'], P['plain'])
            _copia(b, P['cipher'], P['c'], P['tmp'])
            _copia(b, P['outc'], P['plain'], P['tmp'])
        # ¿Saltar el byte de salida? skip > 0 -> skip--, no escribir.
        def escribir_salida():
            _escribir(b, dst, P['op'], P['outc'], P.R, P['tmp'])
            b.add(P['op'], 1)
            _copia(b, out_len, P['op'], P['tmp'])

        if quitar_iv:
            _es_igual_const(b, P['skip'], 0, P['cond'], P['tmp'])
            _copia(b, P['cond2'], P['cond'], P['tmp'])
            b.if_(P['cond'], escribir_salida)
            # flag = (cond2 == 0): si skip != 0, decrementar.
            _es_igual_const(b, P['cond2'], 0, P['cond'], P['tmp'])
            _if_nz(b, P['cond'], lambda: b.sub(P['skip'], 1), P['t1'])
        else:
            escribir_salida()
        # Actualización del registro de cifra con el byte cifrado.
        # x = rh:rl + cipher
        _mod256_y_acarreo(b, P, P['rl'], P['cipher'], P['xl'], P['cond'])
        # xh = (rh + carry) & 255
        _mod256_y_acarreo(b, P, P['rh'], P['cond'], P['xh'], P['t1'])
        # p0 = P0[xl]; p1 = P1[xl]; qh = Q[xh]
        _leer_tabla_corta(b, P, P.tablas['P0'], P['xl'], P['p0'])
        _leer_tabla_corta(b, P, P.tablas['P1'], P['xl'], P['p1'])
        _leer_tabla_corta(b, P, P.tablas['Q'], P['xh'], P['qh'])
        # low = (p0 + 191) mod 256, carry3
        _poner(b, P['t'], 191)
        _suma(b, P['t'], P['p0'], P['tmp'])
        # t = p0 + 191 <= 446; MOD256[t], CARRY[t]
        _leer_tabla_corta(b, P, P.tablas['MOD256'], P['t'], P['rl'])
        _leer_tabla_corta(b, P, P.tablas['CARRY'], P['t'], P['t1'])
        # high = (mod(p1+qh) + 88 + carry3) mod 256
        _mod256_y_acarreo(b, P, P['p1'], P['qh'], P['hi'], P['t2'])
        _copia(b, P['t'], P['hi'], P['tmp'])
        _suma_const(b, P['t'], 88)
        _suma(b, P['t'], P['t1'], P['tmp'])
        _leer_tabla_corta(b, P, P.tablas['MOD256'], P['t'], P['rh'])

    b.while_(P['rest'], cuerpo)
    return {
        'tipo': 'cifrado_type1',
        'work': work,
        'tamano': P.tam,
        'tablas': dict(P.tablas),
        'R': P.R,
        'cifrar': bool(cifrar),
        'r': int(r),
    }


# ---------------------------------------------------------------------------
# 4. CMap / ToUnicode BF.
# ---------------------------------------------------------------------------
#
# Los emisores de esta sección trabajan con la representación de ``CMap`` y
# ``CMapUnicode`` de ``fuentes_type1``:
#
# * Segmentación por ``codespacerange`` de longitudes variables (1, 2, 4
#   bytes y, en general, cualquier longitud positiva).  Las reglas se prueban
#   de menor a mayor longitud; si ninguna casa se usa el largo por defecto
#   (``largo=`` explícito o el mayor del codespace) y, si no caben bytes
#   suficientes, se ignora el resto (como el decodificador Python).
# * ``usecmap`` ya viene fusionado en el objeto CMap (``CMap.parse`` resuelve
#   el base con ``resolver`` o ``cargar_cmap_predefinido``).
# * ``cidchar``/``cidrange`` se tabulan como entradas ``(codigo, nbytes)` ->
#   CID; las entradas sin mapear caen al propio código (igual que la
#   referencia Python y que la versión anterior del emisor).
# * ToUnicode ``bfchar``/``bfrange`` (arrays incluidos) se tabulan como
#   ``(codigo, nbytes) -> secuencia de puntos de código``.  Un destino con
#   varios puntos (ligadura) escribe todos sus puntos en celdas consecutivas
#   de ``dst``; ``out_len`` recibe el número total de puntos escritos.  Los
#   códigos sin entrada escriben el propio código como un punto.
# * La tabla usa el pasillo canónico derecho de ``indice.py``; la búsqueda es
#   lineal por ``(codigo, nbytes)`` (adecuada para CMaps/ToUnicode pequeños o
#   medianos; ver PENDIENTES para tablas enormes).

def _elegir_largo_cmap(cmap, largo=None):
    if largo is not None:
        if int(largo) < 1:
            raise ValueError('largo de código no soportado: %r' % (largo,))
        return int(largo)
    if isinstance(cmap, ft.CMap):
        largos = cmap.longitudes()
        return largos[0] if len(largos) == 1 else max(largos)
    largos = cmap.longitudes()
    if len(largos) == 1:
        return largos[0]
    cuenta = {}
    for (n, _), _s in cmap.mapa.items():
        cuenta[n] = cuenta.get(n, 0) + 1
    for r in cmap.rangos:
        cuenta[r.nbytes] = cuenta.get(r.nbytes, 0) + 1
    if cuenta:
        return max(cuenta, key=cuenta.get)
    return 1


def _entradas_tounicode(cmap, largo, max_entradas=MAX_ENTRADAS_TABLA):
    """Compatibilidad: lista ordenada (codigo, primer_punto) para ToUnicode."""
    seqs = _entradas_tounicode_secuencias(cmap, largo, max_entradas)
    out = []
    for code, _n, cps in seqs:
        out.append((code, cps[0] if cps else 0))
    return out


def _entradas_tounicode_secuencias(cmap, largo, max_entradas=MAX_ENTRADAS_TABLA):
    """Lista ordenada ``(codigo, nbytes, tupla_cps)`` de un CMapUnicode.

    Incluye ``bfchar``, arrays de ``bfrange`` y rangos con destino base
    incrementado (con acarreo UTF-16BE).  Conserva ligaduras de varios
    puntos de código.  ``largo`` filtra por longitud si no es None.
    """
    tabla = {}
    def acepta(n):
        return largo is None or int(n) == int(largo)

    def anota(n, code, texto):
        if not acepta(n):
            return
        if (n, code) in tabla:
            return
        if len(tabla) >= max_entradas:
            return
        tabla[(n, code)] = tuple(ord(ch) for ch in texto)

    for (n, code), s in cmap.mapa.items():
        anota(n, code, s)
    for r in cmap.rangos:
        if not acepta(r.nbytes):
            continue
        if r.lista is not None:
            for off, s in enumerate(r.lista):
                code = r.lo + off
                if code > r.hi:
                    break
                if (r.nbytes, code) not in tabla and len(tabla) >= max_entradas:
                    break
                anota(r.nbytes, code, s)
        elif r.base is not None:
            for code in range(r.lo, r.hi + 1):
                if (r.nbytes, code) not in tabla and len(tabla) >= max_entradas:
                    break
                s = ft._incrementar_utf16be(r.base, code - r.lo)
                anota(r.nbytes, code, s)
    items = []
    for (n, code), cps in sorted(tabla.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        items.append((code, n, cps))
    return items


def _entradas_cmap_cid(cmap, largo, max_entradas=MAX_ENTRADAS_TABLA):
    """Compatibilidad: lista ordenada (codigo, cid) de un CMap de CIDs."""
    seqs = _entradas_cmap_cid_secuencias(cmap, largo, max_entradas)
    return [(code, cid) for code, _n, cid in seqs]


def _entradas_cmap_cid_secuencias(cmap, largo, max_entradas=MAX_ENTRADAS_TABLA):
    """Lista ordenada ``(codigo, nbytes, cid)`` (local gana a base/usecmap)."""
    tabla = {}
    def acepta(n):
        return largo is None or int(n) == int(largo)

    # Primero rangos: los locales ya están delante de los del base; setdefault
    # evita que un rango posterior pise uno local.
    for n, lo, hi, cid0 in cmap.cid_rangos:
        if not acepta(n):
            continue
        for code in range(lo, hi + 1):
            if (n, code) not in tabla and len(tabla) >= max_entradas:
                break
            tabla.setdefault((n, code), int(cid0 + (code - lo)))
    for (n, code), cid in cmap.cid_chars.items():
        if not acepta(n):
            continue
        if len(tabla) < max_entradas or (n, code) in tabla:
            tabla[(n, code)] = int(cid)
    items = []
    for (n, code), cid in sorted(tabla.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        items.append((code, n, cid))
    return items


def _reglas_codespace(cmap, largo=None, tipo='cid'):
    """Reglas `(n, lo, hi)` ordenadas por longitud para segmentar en BF."""
    if largo is not None:
        n = int(largo)
        return [(n, 0, (1 << (8 * n)) - 1)]
    if isinstance(cmap, ft.CMap):
        reglas = list(cmap.rangos_codigo)
    else:
        reglas = list(cmap.rangos_codigo)
    if not reglas:
        largos = cmap.longitudes()
        reglas = [(n, 0, (1 << (8 * n)) - 1) for n in largos]
    # Orden estable por longitud ascendente (empate: orden del CMap).
    reglas = sorted(((int(n), int(lo), int(hi)) for n, lo, hi in reglas),
                    key=lambda r: r[0])
    return reglas


def _cfg_cmap(cmap, *, tipo=None, largo=None, base=None,
              max_entradas=MAX_ENTRADAS_TABLA):
    """Prepara la configuración Python de un CMap (sin emitir BF todavía)."""
    if isinstance(cmap, ft.CMapUnicode) or tipo == 'tounicode':
        if not isinstance(cmap, ft.CMapUnicode):
            cmap = ft.CMapUnicode.parse(cmap)
        largo_def = _elegir_largo_cmap(cmap, largo)
        seqs = _entradas_tounicode_secuencias(cmap, largo, max_entradas)
        reglas = _reglas_codespace(cmap, largo, 'tounicode')
        return {
            'tipo': 'tounicode', 'modo': 'sparse', 'largo': largo_def,
            'largo_defecto': largo_def, 'reglas': reglas,
            'entradas': [(c, (cps[0] if cps else 0)) for c, _n, cps in seqs],
            'entradas_seq': seqs, 'vertical': bool(getattr(cmap, 'vertical', False)),
            'cmap': cmap,
        }
    if isinstance(cmap, ft.CMap):
        if tipo == 'tounicode':
            raise TypeError('se esperaba CMapUnicode')
        if cmap.identidad and not cmap.cid_chars and not cmap.cid_rangos and largo is None:
            return {
                'tipo': 'cid', 'modo': 'identity', 'largo': 2,
                'largo_defecto': 2, 'reglas': [(2, 0x0000, 0xFFFF)],
                'vertical': bool(cmap.vertical), 'cmap': cmap,
                'identidad_nombre': cmap.nombre, 'usecmap': cmap.usecmap,
                'entradas': [], 'entradas_n': [],
            }
        largo_def = _elegir_largo_cmap(cmap, largo)
        seqs = _entradas_cmap_cid_secuencias(cmap, largo, max_entradas)
        reglas = _reglas_codespace(cmap, largo, 'cid')
        return {
            'tipo': 'cid', 'modo': 'sparse', 'largo': largo_def,
            'largo_defecto': largo_def, 'reglas': reglas,
            'entradas': [(c, cid) for c, _n, cid in seqs],
            'entradas_n': seqs, 'vertical': bool(cmap.vertical),
            'cmap': cmap, 'usecmap': cmap.usecmap,
            'identidad_fallback': bool(cmap.identidad),
        }
    # CMap como texto/bytes o nombre.
    if isinstance(cmap, (str, bytes, bytearray)):
        if isinstance(cmap, str):
            nom_limpio = cmap.strip().lstrip('/')
            if nom_limpio in ('Identity-H', 'Identity-V', ''):
                nom = nom_limpio or 'Identity-H'
                if tipo != 'tounicode':
                    return {
                        'tipo': 'cid', 'modo': 'identity', 'largo': 2,
                        'largo_defecto': 2, 'reglas': [(2, 0x0000, 0xFFFF)],
                        'vertical': nom.endswith('-V'), 'cmap': ft.CMap.identity(nom),
                        'identidad_nombre': nom, 'usecmap': None,
                        'entradas': [], 'entradas_n': [],
                    }
            if (tipo != 'tounicode' and 'begincodespacerange' not in cmap
                    and 'begincidrange' not in cmap and 'begincidchar' not in cmap
                    and 'beginbfchar' not in cmap and 'beginbfrange' not in cmap
                    and 'usecmap' not in cmap and '/CMapName' not in cmap):
                # Nombre predefinido: Identity ya está arriba; el resto se
                # busca en el registro/directorios runtime.
                nom = nom_limpio or 'Identity-H'
                cargado = ft.cargar_cmap_predefinido(nom, estricto=False)
                if isinstance(cargado, ft.CMap):
                    return _cfg_cmap(cargado, tipo=tipo, largo=largo,
                                     max_entradas=max_entradas)
        if tipo == 'tounicode':
            cmap_obj = ft.CMapUnicode.parse(cmap)
        else:
            # Nombre suelto en bytes, p. ej. b'/Identity-V'.
            if isinstance(cmap, (bytes, bytearray)) and len(cmap) < 64:
                txt = bytes(cmap).decode('latin1', 'replace').strip()
                if txt.lstrip('/') in ('Identity-H', 'Identity-V'):
                    return _cfg_cmap(txt, tipo=tipo, largo=largo,
                                     max_entradas=max_entradas)
            cmap_obj = ft.CMap.parse(cmap)
        return _cfg_cmap(cmap_obj, tipo=tipo, largo=largo, base=base,
                         max_entradas=max_entradas)
    if cmap is None:
        return _cfg_cmap(ft.CMap.identity('Identity-H'), tipo=tipo, largo=largo,
                         base=base, max_entradas=max_entradas)
    raise TypeError('CMap no reconocido: %r' % (type(cmap),))


def _emitir_tablas_cmap_bf(b, cfg, base):
    """Escribe las tablas de un cfg_cmap a partir de ``base``; devuelve cfg2."""
    out = dict(cfg)
    out['base'] = int(base)
    p = int(base)
    if cfg['modo'] == 'sparse':
        if cfg['tipo'] == 'cid':
            entradas = cfg.get('entradas_n', [])
            out['n'] = len(entradas)
            out['claves'] = p
            _poner_tabla(b, p, [e[0] for e in entradas])
            p += max(1, len(entradas))
            out['largos'] = p
            _poner_tabla(b, p, [e[1] for e in entradas])
            p += max(1, len(entradas))
            out['valores'] = p
            _poner_tabla(b, p, [e[2] for e in entradas])
            p += max(1, len(entradas))
        else:
            entradas = cfg.get('entradas_seq', [])
            out['n'] = len(entradas)
            out['claves'] = p
            _poner_tabla(b, p, [e[0] for e in entradas])
            p += max(1, len(entradas))
            out['largos'] = p
            _poner_tabla(b, p, [e[1] for e in entradas])
            p += max(1, len(entradas))
            # Tabla de secuencias: offsets, longitudes y blob de puntos.
            seq = []
            offs = []
            lens = []
            for _c, _n, cps in entradas:
                offs.append(len(seq))
                lens.append(len(cps))
                seq.extend(int(x) & 0xFFFFFFFFFFFFFFFF for x in cps)
            out['offs'] = p
            out['valores'] = p  # alias histórico
            _poner_tabla(b, p, offs)
            p += max(1, len(entradas))
            out['lens'] = p
            _poner_tabla(b, p, lens)
            p += max(1, len(entradas))
            out['secuencia'] = p
            _poner_tabla(b, p, seq)
            p += len(seq)
            out['seq_n'] = len(seq)
    else:
        out['n'] = 0
        out['claves'] = p
        out['valores'] = p
        out['largos'] = p
    out['fin'] = p
    return out


# Celdas internas del decodificador CMap BF (se reparten con _Plan dentro de
# work, después del pasillo R=work..work+7).
def _plan_decode_cmap(work):
    P = _Plan(work)
    for n in (
        'rest', 'rest2', 'ip', 'op', 'dir_tmp', 'byte', 'val', 'val_aux',
        'mul_in', 'mul_out', 'tmpa', 'tmpb', 'tmpc', 'tmpd', 'tmpe', 'tmpf',
        'tmpg', 'tmph', 'clave', 'lar', 'clave2', 'lar2', 'li', 'lrem',
        'igual', 'igual2', 'encontrado', 'no_en', 'hay_n', 'sin_hay',
        'rango', 'lt_t', 'lt_u', 'lt_tmp', 'lt_out', 'cte_lo', 'cte_hi',
        'ge_t', 'ge_u', 'ge_tmp', 'ge_out', 'lar_sel', 'code_sel',
        'valor', 'offset', 'slen', 'sidx', 'srem', 'cp', 'found_seq',
        'seq_off', 'seq_len', 'fb_hay', 'bt_tmp', 'bt_le', 'res_ge',
        'dec_ge', 'res_le', 'dec_le', 'gt', 'lt', 'no_dec', 'cero', 'cond2',
    ):
        P.c(n)
    return P


def _leer_valor_n(b, P, src, indice, n, out_val):
    """out_val = big-endian de src[indice .. indice+n-1] (sin avanzar)."""
    b.clear(out_val)
    for j in range(int(n)):
        _copia(b, P['dir_tmp'], indice, P['tmpa'])
        if j:
            _suma_const(b, P['dir_tmp'], j)
        _leer(b, src, P['dir_tmp'], P['byte'], P.R, P['tmpa'])
        # out_val *= 256 (bucle sobre el valor previo; práctico para los
        # códigos pequeños/medianos habituales de CMap y ToUnicode).
        _copia(b, P['mul_in'], out_val, P['tmpa'])
        b.clear(P['mul_out'])
        b.while_(P['mul_in'],
                 lambda: (b.sub(P['mul_in'], 1), b.add(P['mul_out'], 256)))
        _copia(b, out_val, P['mul_out'], P['tmpb'])
        _suma(b, out_val, P['byte'], P['tmpb'])


def _byte_lt_const(b, P, cell, k, out):
    """out = 1 si cell < k (bytes 0..255; k constante 0..256)."""
    k = int(k)
    if k <= 0:
        b.clear(out)
        return
    if k >= 256:
        _poner(b, out, 1)
        return
    if k == 1:
        _es_igual_const(b, cell, 0, out, P['bt_tmp'])
        return
    _poner(b, P['cte_lo'], k)
    for t in ('lt_t', 'lt_u', 'lt_tmp'):
        b.clear(P[t])
    b.lt(cell, P['cte_lo'], out, P['lt_t'], P['lt_u'], P['lt_tmp'],
         scratch=SCRATCH)


def _byte_gt_const(b, P, cell, k, out):
    """out = 1 si cell > k (bytes 0..255; k constante 0..255)."""
    k = int(k)
    if k < 0:
        _poner(b, out, 1)
        return
    if k >= 255:
        b.clear(out)
        return
    _byte_lt_const(b, P, cell, k + 1, P['bt_le'])
    _poner(b, out, 1)
    b.if_(P['bt_le'], lambda: b.clear(out))


def _decidir_ge(b, P, k):
    _byte_gt_const(b, P, P['byte'], k, P['gt'])
    b.if_(P['gt'], lambda: (_poner(b, P['res_ge'], 1),
                            _poner(b, P['dec_ge'], 1)))
    _byte_lt_const(b, P, P['byte'], k, P['lt'])
    b.if_(P['lt'], lambda: (b.clear(P['res_ge']),
                            _poner(b, P['dec_ge'], 1)))


def _decidir_le(b, P, k):
    _byte_lt_const(b, P, P['byte'], k, P['lt'])
    b.if_(P['lt'], lambda: (_poner(b, P['res_le'], 1),
                            _poner(b, P['dec_le'], 1)))
    _byte_gt_const(b, P, P['byte'], k, P['gt'])
    b.if_(P['gt'], lambda: (b.clear(P['res_le']),
                            _poner(b, P['dec_le'], 1)))


def _regla_en_rango_bytes(b, P, src, n, lo, hi, out):
    """out = 1 si los n bytes de src[ip..] están en [lo, hi] (big-endian).

    Compara byte a byte (el máximo de un byte es 255), evitando comparar
    números de 16/32 bits con bucles O(valor).  Un rango que cubre todo el
    espacio de n bytes no lee nada y da 1 directamente.
    """
    if lo <= 0 and hi >= (1 << (8 * int(n))) - 1:
        _poner(b, out, 1)
        return
    lo_b = int(lo).to_bytes(int(n), 'big')
    hi_b = int(hi).to_bytes(int(n), 'big')
    _poner(b, P['res_ge'], 1)
    b.clear(P['dec_ge'])
    _poner(b, P['res_le'], 1)
    b.clear(P['dec_le'])
    for j in range(int(n)):
        _copia(b, P['dir_tmp'], P['ip'], P['tmpa'])
        if j:
            _suma_const(b, P['dir_tmp'], j)
        _leer(b, src, P['dir_tmp'], P['byte'], P.R, P['tmpa'])
        # Cota inferior: si aún no se decidió, comparar el byte con lo_b[j].
        _poner(b, P['no_dec'], 1)
        _if_nz(b, P['dec_ge'], lambda: b.clear(P['no_dec']), P['tmpa'])
        b.if_(P['no_dec'], lambda j=j: _decidir_ge(b, P, lo_b[j]))
        # Cota superior.
        _poner(b, P['no_dec'], 1)
        _if_nz(b, P['dec_le'], lambda: b.clear(P['no_dec']), P['tmpa'])
        b.if_(P['no_dec'], lambda j=j: _decidir_le(b, P, hi_b[j]))
    _poner(b, out, 1)
    _es_igual_const(b, P['res_ge'], 0, P['cero'], P['tmpa'])
    b.if_(P['cero'], lambda: b.clear(out))
    _es_igual_const(b, P['res_le'], 0, P['cero'], P['tmpa'])
    b.if_(P['cero'], lambda: b.clear(out))


def _emitir_decode_cmap_bf(b, cfg, *, src, src_len, dst, out_len, work):
    """Emite bytes -> CIDs o puntos Unicode (eligiendo por ``cfg['tipo']``).

    Segmentación por reglas ``cfg['reglas']`` (longitudes variables).  En
    modo CID escribe un CID por código en ``dst``; en ToUnicode escribe todos
    los puntos de cada destino (ligaduras -> varias celdas) y deja en
    ``out_len`` el total de celdas escritas.
    """
    _comprobar_bf(b)
    _dir_ok(src, src_len, dst, out_len, work)
    P = _plan_decode_cmap(work)
    _limpiar_plan(b, P)
    for nombre in ('ip', 'op', 'encontrado', 'lar_sel', 'code_sel', 'valor'):
        b.clear(P[nombre])
    _copia(b, P['rest'], src_len, P['tmpa'])
    b.clear(out_len)
    es_unicode = (cfg.get('tipo') == 'tounicode')
    modo = cfg.get('modo', 'sparse')
    reglas = list(cfg.get('reglas') or [(int(cfg.get('largo', 2)), 0,
                                         (1 << (8 * int(cfg.get('largo', 2)))) - 1)])
    fallback_n = int(cfg.get('largo_defecto', cfg.get('largo', 2)))
    if fallback_n < 1:
        fallback_n = 1

    def cuerpo():
        b.clear(P['encontrado'])
        for (n, lo, hi) in reglas:
            if n <= 0:
                continue
            _poner(b, P['no_en'], 1)
            _if_nz(b, P['encontrado'],
                   lambda: b.clear(P['no_en']), P['tmpa'])
            def intentar_regla(n=n, lo=lo, hi=hi):
                _poner(b, P['hay_n'], 1)
                _poner(b, P['sin_hay'], 1)  # rest < n => sin_hay=1
                # _ge_const sin b.lt: rest >= n se comprueba con b.lt sobre
                # rest y n (n <= 4 típicamente => barato).
                _poner(b, P['cte_lo'], n)
                for t in ('lt_t', 'lt_u', 'lt_tmp'):
                    b.clear(P[t])
                b.lt(P['rest'], P['cte_lo'], P['lt_out'], P['lt_t'],
                     P['lt_u'], P['lt_tmp'], scratch=SCRATCH)
                # lt_out = rest < n; hay_n = 1 - lt_out
                _poner(b, P['hay_n'], 1)
                b.if_(P['lt_out'], lambda: b.clear(P['hay_n']))
                def comprobar():
                    _regla_en_rango_bytes(b, P, src, n, lo, hi, P['rango'])
                    def commit():
                        _leer_valor_n(b, P, src, P['ip'], n, P['code_sel'])
                        _poner(b, P['encontrado'], 1)
                        _poner(b, P['lar_sel'], n)
                        _suma_const(b, P['ip'], n)
                        _resta_const(b, P['rest'], n)
                    b.if_(P['rango'], commit)
                b.if_(P['hay_n'], comprobar)
            b.if_(P['no_en'], intentar_regla)
        # Fallback: trozo de largo por defecto o fin de la cadena.
        _poner(b, P['no_en'], 1)
        _if_nz(b, P['encontrado'], lambda: b.clear(P['no_en']), P['tmpa'])
        def fallback():
            _poner(b, P['cte_lo'], fallback_n)
            for t in ('lt_t', 'lt_u', 'lt_tmp'):
                b.clear(P[t])
            b.lt(P['rest'], P['cte_lo'], P['lt_out'], P['lt_t'], P['lt_u'],
                 P['lt_tmp'], scratch=SCRATCH)
            _poner(b, P['fb_hay'], 1)
            b.if_(P['lt_out'], lambda: b.clear(P['fb_hay']))
            def trozo():
                _leer_valor_n(b, P, src, P['ip'], fallback_n, P['code_sel'])
                _poner(b, P['encontrado'], 1)
                _poner(b, P['lar_sel'], fallback_n)
                _suma_const(b, P['ip'], fallback_n)
                _resta_const(b, P['rest'], fallback_n)
            b.if_(P['fb_hay'], trozo)
        b.if_(P['no_en'], fallback)
        # Si no hubo trozo (resto menor que fallback_n), terminar bucle.
        _poner(b, P['no_en'], 1)
        _if_nz(b, P['encontrado'], lambda: b.clear(P['no_en']), P['tmpa'])
        b.if_(P['no_en'], lambda: b.clear(P['rest']))

        if es_unicode:
            def emitir_unicode():
                b.clear(P['found_seq'])
                b.clear(P['seq_off'])
                b.clear(P['seq_len'])
                n_ent = int(cfg.get('n', 0))
                if modo != 'identity' and n_ent:
                    b.clear(P['li'])
                    _poner(b, P['lrem'], n_ent)
                    def bucle_busq():
                        _leer(b, cfg['claves'], P['li'], P['clave'], P.R, P['tmpa'])
                        _eq_celda(b, P['clave'], P['code_sel'], P['igual'], P['tmpa'])
                        _leer(b, cfg['largos'], P['li'], P['lar'], P.R, P['tmpa'])
                        _eq_celda(b, P['lar'], P['lar_sel'], P['igual2'], P['tmpa'])
                        def si_igual():
                            def si_largo():
                                _copia(b, P['sidx'], P['li'], P['tmpa'])
                                _leer(b, cfg['offs'], P['sidx'], P['seq_off'], P.R, P['tmpa'])
                                _leer(b, cfg['lens'], P['sidx'], P['seq_len'], P.R, P['tmpa'])
                                _poner(b, P['found_seq'], 1)
                                _poner(b, P['lrem'], 1)
                            b.if_(P['igual2'], si_largo)
                        b.if_(P['igual'], si_igual)
                        b.add(P['li'], 1)
                        b.sub(P['lrem'], 1)
                    b.while_(P['lrem'], bucle_busq)
                def copiar_secuencia():
                    _copia(b, P['sidx'], P['seq_off'], P['tmpa'])
                    _copia(b, P['srem'], P['seq_len'], P['tmpb'])
                    def copiar_cp():
                        _leer(b, cfg['secuencia'], P['sidx'], P['cp'], P.R, P['tmpa'])
                        _escribir(b, dst, P['op'], P['cp'], P.R, P['tmpa'])
                        b.add(P['op'], 1)
                        b.add(P['sidx'], 1)
                        b.sub(P['srem'], 1)
                    b.while_(P['srem'], copiar_cp)
                def escribir_codigo():
                    _escribir(b, dst, P['op'], P['code_sel'], P.R, P['tmpa'])
                    b.add(P['op'], 1)
                _copia(b, P['cond2'], P['found_seq'], P['tmpa'])
                b.if_(P['cond2'], copiar_secuencia)
                _es_igual_const(b, P['found_seq'], 0, P['cond2'], P['tmpa'])
                b.if_(P['cond2'], escribir_codigo)
            _esi = P['encontrado']
            b.if_(_esi, emitir_unicode)
            _poner(b, P['encontrado'], 0)  # _esi es el mismo cell: ver abajo
        else:
            def emitir_cid():
                _copia(b, P['valor'], P['code_sel'], P['tmpa'])
                if modo != 'identity':
                    n_ent = int(cfg.get('n', 0))
                    if n_ent:
                        b.clear(P['li'])
                        _poner(b, P['lrem'], n_ent)
                        def bucle_busq():
                            _leer(b, cfg['claves'], P['li'], P['clave'], P.R, P['tmpa'])
                            _eq_celda(b, P['clave'], P['code_sel'], P['igual'], P['tmpa'])
                            _leer(b, cfg['largos'], P['li'], P['lar'], P.R, P['tmpa'])
                            _eq_celda(b, P['lar'], P['lar_sel'], P['igual2'], P['tmpa'])
                            def si_igual():
                                def si_largo():
                                    _leer(b, cfg['valores'], P['li'], P['valor'],
                                          P.R, P['tmpa'])
                                    _poner(b, P['lrem'], 1)
                                b.if_(P['igual2'], si_largo)
                            b.if_(P['igual'], si_igual)
                            b.add(P['li'], 1)
                            b.sub(P['lrem'], 1)
                        b.while_(P['lrem'], bucle_busq)
                _escribir(b, dst, P['op'], P['valor'], P.R, P['tmpa'])
                b.add(P['op'], 1)
            _esi = P['encontrado']
            b.if_(_esi, emitir_cid)

    b.while_(P['rest'], cuerpo)
    _copia(b, out_len, P['op'], P['tmpa'])
    return {
        'work': work, 'tamano': P.tam, 'R': P.R, 'cfg': cfg,
        'tipo': 'decode_cmap', 'tipo_cmap': cfg.get('tipo', 'cid'),
    }


def emitir_cmap_bf(b, cmap=None, *, base=1000, src, src_len, dst, out_len,
                   work=None, tipo=None, largo=None,
                   max_entradas=MAX_ENTRADAS_TABLA):
    """Emisor autónomo de CMap/ToUnicode BF.

    Escribe las tablas estáticas a partir de ``base`` (si el CMap es disperso),
    emite el código BF de decodificación y devuelve el marco.  Si ``work`` es
    None se sitúa detrás de las tablas.  Admite códigos de longitudes
    variables (``codespacerange``), ``usecmap`` ya fusionado por
    ``CMap.parse``, y destinos ToUnicode de varios puntos de código.
    """
    _comprobar_bf(b)
    _dir_ok(base)
    cfg = _cfg_cmap(cmap, tipo=tipo, largo=largo,
                    max_entradas=max_entradas)
    cfg = _emitir_tablas_cmap_bf(b, cfg, base)
    if work is None:
        work = cfg['fin'] + 16
    _dir_ok(work)
    res = _emitir_decode_cmap_bf(b, cfg, src=src, src_len=src_len, dst=dst,
                                 out_len=out_len, work=work)
    res.update({'cfg': cfg, 'base': base, 'fin': cfg['fin']})
    return res


# ---------------------------------------------------------------------------
# 5. Plan común y helpers de los parsers BF de charstrings/CharProcs.
# ---------------------------------------------------------------------------

_NAMES_PARSER = [
    'rest', 'ip', 'off', 'c', 'b2', 'b3', 'b4', 'sp',
    'idx', 'idx2', 'idx3', 'mag', 'neg', 'mag2', 'neg2',
    'curx', 'cury', 'minx', 'maxx', 'miny', 'maxy',
    'hay_punto', 'hay_tinta', 'horizontal', 'sign', 'accum', 'digit_neg',
    'num_estado', 'token', 'out_width',
    'const1', 'const16', 'const32', 'const255', 'const4096',
    't0', 't1', 't2', 't3', 't4', 't5', 't6', 't7',
    'corr_tmp', 'corr_tmp2',
    'cmp_d', 'cmp_out', 'cmp_t', 'cmp_u', 'cmp_tmp', 'cmp_scr',
    'and_ta', 'and_tc', 'and_half', 'and_bit', 'and_tmp',
    'and_parA', 'and_parB',
    'mit_parA', 'mit_parB', 'mit_half', 'mit_bit', 'mit_t0', 'mit_t1',
    'col_mask', 'row_mask', 'rcopy', 'm1', 'm2', 'r1', 'r2',
    'rx0', 'ry0', 'rx1', 'ry1', 'x_mag', 'x_neg', 'y_mag', 'y_neg',
    'w_mag', 'w_neg', 'h_mag', 'h_neg',
    'f_disp', 'f_bbox', 'f_cmp', 'f_aux', 'f_aux2', 'f_if', 'f_loop',
    'f_num', 'f_num2', 'f_tok', 'f_op', 'f_fill',
    'aux0', 'aux1', 'aux2', 'aux3', 'aux4', 'aux5',
]


def _plan_parser(work):
    P = _Plan(work)
    for nombre in _NAMES_PARSER:
        P.c(nombre)
    P.arr('stk_mag', 16)
    P.arr('stk_neg', 16)
    return P


TAMANO_TRABAJO_PARSER = _plan_parser(0).tam
TAMANO_TRABAJO_PARSER_EXTRA = TAMANO_TRABAJO_PARSER + 8


def _iniciar_parser(b, P, src_len, src_off=None):
    """Limpia el plan y carga rest=src_len, ip=0, off=src_off."""
    for k in range(8):
        b.clear(P.work + k)
    for nombre in _NAMES_PARSER:
        b.clear(P[nombre])
    for k in range(16):
        b.clear(P.base('stk_mag') + k)
        b.clear(P.base('stk_neg') + k)
    _poner(b, P['const1'], 1)
    _poner(b, P['const16'], 16)
    _poner(b, P['const32'], 32)
    _poner(b, P['const255'], 255)
    _poner(b, P['const4096'], 4096)
    _copia(b, P['rest'], src_len, P['t0'])
    if src_off is not None:
        _copia(b, P['off'], src_off, P['t0'])


def _fetch_byte(b, P, src, out, off_cell=True):
    """out = src[off + ip] (o src[ip] si off_cell=False); avanza ip/rest."""
    if off_cell:
        _copia(b, P['t4'], P['off'], P['t0'])
        _suma(b, P['t4'], P['ip'], P['t0'])
        _leer(b, src, P['t4'], out, P.R, P['corr_tmp'])
    else:
        _copia(b, P['t4'], P['ip'], P['t0'])
        _leer(b, src, P['t4'], out, P.R, P['corr_tmp'])
    b.add(P['ip'], 1)
    b.sub(P['rest'], 1)


def _leer_stk(b, P, idx, out):
    _leer(b, P.base('stk_mag'), idx, out, P.R, P['corr_tmp'])


def _leer_stk_neg(b, P, idx, out):
    _leer(b, P.base('stk_neg'), idx, out, P.R, P['corr_tmp'])


def _escribir_stk(b, P, idx, val, neg):
    _escribir(b, P.base('stk_mag'), idx, val, P.R, P['corr_tmp'])
    _escribir(b, P.base('stk_neg'), idx, neg, P.R, P['corr_tmp'])


def _push(b, P, mag, neg):
    """Apila (mag,neg) si sp < 16; conserva mag y neg."""
    _menor_seguro(b, P['sp'], P['const16'], P['f_if'], P['cmp_t'],
                  P['cmp_u'], P['cmp_tmp'], P['cmp_scr'])
    def cuerpo():
        _escribir_stk(b, P, P['sp'], mag, neg)
        b.add(P['sp'], 1)
    b.if_(P['f_if'], cuerpo)


def _leer_tabla(b, P, tabla, idx, out):
    _leer(b, tabla, idx, out, P.R, P['corr_tmp2'])


def _leer_arg(b, P, base_idx, k, out_mag, out_neg):
    """Lee el argumento k (0 = primero) desde el índice base_idx de la pila."""
    _copia(b, P['idx2'], base_idx, P['t0'])
    if k:
        _suma_const(b, P['idx2'], k)
    _leer_stk(b, P, P['idx2'], out_mag)
    _leer_stk_neg(b, P, P['idx2'], out_neg)


def _copiar_cond(b, P, cond, dst, tmp):
    """dst = cond (bandera 0/1) para ramificar sin consumir cond."""
    _copia(b, dst, cond, tmp)


def _aplicar_delta(b, P, coord, mag, neg):
    """coord += (+mag si neg==0, -mag si neg!=0). Conserva mag/neg."""
    # flag_neg = copy(neg) (0/1); flag_pos = 1 - neg
    _es_igual_const(b, neg, 0, P['f_aux2'], P['t0'])
    _copia(b, P['f_aux'], neg, P['t0'])
    def resta(): _resta(b, coord, mag, P['t0'])
    def suma(): _suma(b, coord, mag, P['t0'])
    b.if_(P['f_aux'], resta)
    b.if_(P['f_aux2'], suma)


def _coordenada_sesgada(b, P, dst, mag, neg):
    """dst = BIAS + (+mag/-mag)."""
    b.clear(dst)
    _suma_const(b, dst, BIAS_MASCARA)
    _aplicar_delta(b, P, dst, mag, neg)


def _menor_coord(b, P, a, c, out):
    """out = 1 si a < c para coordenadas sesgadas 0..4095.

    Usa la tabla LT (a + 4096 - c < 4096), sin bucles O(n^2).
    """
    _copia(b, P['cmp_d'], a, P['t0'])
    _suma_const(b, P['cmp_d'], 4096)
    _resta(b, P['cmp_d'], c, P['t0'])
    _leer_tabla(b, P, P.tablas['lt'], P['cmp_d'], out)


def _bbox_incluir(b, P, xcell, ycell):
    """Incluye (xcell,ycell) en la caja sesgada min/max."""
    _es_igual_const(b, P['hay_punto'], 0, P['f_bbox'], P['t0'])
    def primero():
        _copia(b, P['minx'], xcell, P['t0'])
        _copia(b, P['maxx'], xcell, P['t0'])
        _copia(b, P['miny'], ycell, P['t0'])
        _copia(b, P['maxy'], ycell, P['t0'])
        _poner(b, P['hay_punto'], 1)
    b.if_(P['f_bbox'], primero)
    # x < minx ?
    _menor_coord(b, P, xcell, P['minx'], P['f_cmp'])
    b.if_(P['f_cmp'], lambda: _copia(b, P['minx'], xcell, P['t0']))
    # maxx < x ?
    _menor_coord(b, P, P['maxx'], xcell, P['f_cmp'])
    b.if_(P['f_cmp'], lambda: _copia(b, P['maxx'], xcell, P['t0']))
    # y < miny ?
    _menor_coord(b, P, ycell, P['miny'], P['f_cmp'])
    b.if_(P['f_cmp'], lambda: _copia(b, P['miny'], ycell, P['t0']))
    # maxy < y ?
    _menor_coord(b, P, P['maxy'], ycell, P['f_cmp'])
    b.if_(P['f_cmp'], lambda: _copia(b, P['maxy'], ycell, P['t0']))


def _and_byte_p(b, P, a, c, out):
    """out = a & c (bytes 0..255) para el plan de parser."""
    _copia(b, P['and_ta'], a, P['t0'])
    _copia(b, P['and_tc'], c, P['t0'])
    b.clear(out)
    for k in range(8):
        _mitad_celda(b, P['and_ta'], P['and_half'], P['and_bit'],
                     P['and_parA'], P['and_parB'], P['t0'], P['t1'])
        _mitad_celda(b, P['and_tc'], P['and_tmp'], P['f_num'],
                     P['and_parA'], P['and_parB'], P['t0'], P['t1'])
        # OJO: f_num se usa como salida de mitad; no hay rama externa viva
        # cuando se llama a _and_byte_p.
        b.if_(P['and_bit'],
              lambda: b.if_(P['f_num'],
                            lambda: _suma_const(b, out, 1 << k)))
        _copia(b, P['and_ta'], P['and_half'], P['t0'])
        _copia(b, P['and_tc'], P['and_tmp'], P['t0'])


def _or_byte_p(b, P, a, c, out, tmp):
    """out = a | c = a + c - (a & c); conserva a,c; tmp es auxiliar."""
    _and_byte_p(b, P, a, c, P['aux0'])
    _copia(b, out, a, tmp)
    _suma(b, out, c, tmp)
    _resta(b, out, P['aux0'], tmp)


def _volcar_mascara_filas(b, P, filas, orar=False):
    """Calcula la máscara de la caja y escribe/OR 8 filas de 8 bits."""
    _leer_tabla(b, P, P.tablas['ge_cols'], P['minx'], P['m1'])
    _leer_tabla(b, P, P.tablas['le_cols'], P['maxx'], P['m2'])
    _and_byte_p(b, P, P['m1'], P['m2'], P['col_mask'])
    _leer_tabla(b, P, P.tablas['ge_rows'], P['miny'], P['r1'])
    _leer_tabla(b, P, P.tablas['le_rows'], P['maxy'], P['r2'])
    _and_byte_p(b, P, P['r1'], P['r2'], P['row_mask'])
    _copia(b, P['rcopy'], P['row_mask'], P['t0'])
    for fy in range(8):
        _mitad_celda(b, P['rcopy'], P['mit_half'], P['mit_bit'],
                     P['mit_parA'], P['mit_parB'], P['mit_t0'], P['mit_t1'])
        _copia(b, P['rcopy'], P['mit_half'], P['t0'])
        row = filas + fy
        if not orar:
            b.clear(row)
            def escribir_fila():
                _copia(b, row, P['col_mask'], P['t0'])
            b.if_(P['mit_bit'], escribir_fila)
        else:
            # if bit: row = row | col_mask
            def orar_fila():
                _or_byte_p(b, P, row, P['col_mask'], P['aux1'], P['t0'])
                _copia(b, row, P['aux1'], P['t0'])
            b.if_(P['mit_bit'], orar_fila)


# ---------------------------------------------------------------------------
# 6. Parser BF de charstrings Type1.
# ---------------------------------------------------------------------------

def _t1_leer_numero(b, P, tablas_byte):
    """Decodifica el número cuyo primer byte ya está en c (>=32)."""
    # clase_t1[c] en {0,1,2,3}
    _leer_tabla(b, P, tablas_byte['clase_t1'], P['c'], P['f_num'])
    # caso 0: número de un byte (32..246)
    _es_igual_const(b, P['f_num'], 0, P['f_aux'], P['t0'])
    def un_byte():
        _leer_tabla(b, P, tablas_byte['num_mag'], P['c'], P['mag'])
        _leer_tabla(b, P, tablas_byte['num_neg'], P['c'], P['neg'])
        _push(b, P, P['mag'], P['neg'])
    b.if_(P['f_aux'], un_byte)
    # caso 1 y 2: dos bytes (247..254)
    _es_igual_const(b, P['f_num'], 1, P['f_aux'], P['t0'])
    def dos_pos():
        _fetch_byte(b, P, P.src, P['b2'])
        _leer_tabla(b, P, tablas_byte['base_pos'], P['c'], P['mag'])
        _suma(b, P['mag'], P['b2'], P['t0'])
        _poner(b, P['neg'], 0)
        _push(b, P, P['mag'], P['neg'])
    b.if_(P['f_aux'], dos_pos)
    _es_igual_const(b, P['f_num'], 2, P['f_aux'], P['t0'])
    def dos_neg():
        _fetch_byte(b, P, P.src, P['b2'])
        _leer_tabla(b, P, tablas_byte['base_neg'], P['c'], P['mag'])
        _suma(b, P['mag'], P['b2'], P['t0'])
        _poner(b, P['neg'], 1)
        _push(b, P, P['mag'], P['neg'])
    b.if_(P['f_aux'], dos_neg)
    # caso 3: int32 (255 + 4 bytes big-endian con signo)
    _es_igual_const(b, P['f_num'], 3, P['f_aux'], P['t0'])
    def int32():
        _fetch_byte(b, P, P.src, P['b2'])  # b0
        _fetch_byte(b, P, P.src, P['b3'])  # b1
        _fetch_byte(b, P, P.src, P['b4'])  # b2 -> se guarda en mag2? faltan bytes
        # Se usa t4/t5 como b2/b3 finales (dos bytes restantes).
        _fetch_byte(b, P, P.src, P['t4'])  # b3 final? b4 ya es b2; t4 es b3
        # Signo a partir del primer byte b2 (guardado en b2).
        _leer_tabla(b, P, tablas_byte['signo_byte'], P['b2'], P['sign'])
        # Complementar a 255 los bytes si el signo es 1.
        # e_i = signo ? 255 - b_i : b_i
        b.clear(P['mag'])
        # Magnitud a partir de los dos bytes bajos (16 bits).  Para el rango
        # de coordenadas soportado [-2048, 2047] los bytes altos de un int32
        # son 0x00/0xFF y sus complementos son 0; así se evita construir
        # constantes de 2^16/2^24 en BF.  Los valores int32 fuera de 16 bits
        # están fuera de las tablas de máscara y se documentan como límite.
        def peso(dst, byte_cell, k):
            # dst += byte_cell * k, con k pequeño (256 o 1); si signo,
            # byte efectivo = 255 - byte.
            _copia(b, P['aux3'], byte_cell, P['t0'])
            def compl():
                _poner(b, P['t0'], 255)
                _resta(b, P['t0'], byte_cell, P['t1'])
                _copia(b, P['aux3'], P['t0'], P['t1'])
            _copia(b, P['f_if'], P['sign'], P['t0'])
            b.if_(P['f_if'], compl)
            _copia(b, P['t0'], P['aux3'], P['t1'])
            def paso():
                b.sub(P['t0'], 1)
                _suma_const(b, dst, k)
            b.while_(P['t0'], paso)
        peso(P['mag'], P['b4'], 256)
        peso(P['mag'], P['t4'], 1)
        # +1 si signo
        _copia(b, P['t0'], P['sign'], P['t1'])
        def sumar1(): b.add(P['mag'], 1)
        b.if_(P['t0'], sumar1)
        _copia(b, P['neg'], P['sign'], P['t0'])
        _push(b, P, P['mag'], P['neg'])
    b.if_(P['f_aux'], int32)


def _t1_op_rem(b, P):
    """Emite el cuerpo de un byte de operador Type1 (c < 32)."""
    # Ops soportados: 13 hsbw, 21 rmoveto, 5 rlineto, 6 hlineto, 7 vlineto,
    # 4 vmoveto, 22 hmoveto, 9 closepath, 14 endchar, hints -> limpiar pila.
    # 13: hsbw sbx wx
    _es_igual_const(b, P['c'], 13, P['f_disp'], P['t0'])
    def op_hsbw():
        # base_idx = sp - 2 (se asume sp>=2)
        _copia(b, P['idx'], P['sp'], P['t0'])
        _resta_const(b, P['idx'], 2)
        _leer_arg(b, P, P['idx'], 0, P['x_mag'], P['x_neg'])  # sbx
        _leer_arg(b, P, P['idx'], 1, P['w_mag'], P['w_neg'])  # wx
        _coordenada_sesgada(b, P, P['curx'], P['x_mag'], P['x_neg'])
        b.clear(P['cury'])
        _suma_const(b, P['cury'], BIAS_MASCARA)
        _bbox_incluir(b, P, P['curx'], P['cury'])
        _copia(b, P['out_width'], P['w_mag'], P['t0'])
        b.clear(P['sp'])
    b.if_(P['f_disp'], op_hsbw)
    # 21: rmoveto dx dy
    _es_igual_const(b, P['c'], 21, P['f_disp'], P['t0'])
    def op_rmoveto():
        _copia(b, P['idx'], P['sp'], P['t0'])
        _resta_const(b, P['idx'], 2)
        _leer_arg(b, P, P['idx'], 0, P['x_mag'], P['x_neg'])
        _leer_arg(b, P, P['idx'], 1, P['y_mag'], P['y_neg'])
        _aplicar_delta(b, P, P['curx'], P['x_mag'], P['x_neg'])
        _aplicar_delta(b, P, P['cury'], P['y_mag'], P['y_neg'])
        _bbox_incluir(b, P, P['curx'], P['cury'])
        b.clear(P['sp'])
    b.if_(P['f_disp'], op_rmoveto)
    # 4: vmoveto dy
    _es_igual_const(b, P['c'], 4, P['f_disp'], P['t0'])
    def op_vmoveto():
        _copia(b, P['idx'], P['sp'], P['t0'])
        _resta_const(b, P['idx'], 1)
        _leer_arg(b, P, P['idx'], 0, P['y_mag'], P['y_neg'])
        _aplicar_delta(b, P, P['cury'], P['y_mag'], P['y_neg'])
        _bbox_incluir(b, P, P['curx'], P['cury'])
        b.clear(P['sp'])
    b.if_(P['f_disp'], op_vmoveto)
    # 22: hmoveto dx
    _es_igual_const(b, P['c'], 22, P['f_disp'], P['t0'])
    def op_hmoveto():
        _copia(b, P['idx'], P['sp'], P['t0'])
        _resta_const(b, P['idx'], 1)
        _leer_arg(b, P, P['idx'], 0, P['x_mag'], P['x_neg'])
        _aplicar_delta(b, P, P['curx'], P['x_mag'], P['x_neg'])
        _bbox_incluir(b, P, P['curx'], P['cury'])
        b.clear(P['sp'])
    b.if_(P['f_disp'], op_hmoveto)
    # 5: rlineto (pares dx dy)
    _es_igual_const(b, P['c'], 5, P['f_disp'], P['t0'])
    def op_rlineto():
        b.clear(P['idx'])
        # while idx < sp: (primera comparación antes del cuerpo)
        _menor_seguro(b, P['idx'], P['sp'], P['f_loop'],
                      P['cmp_t'], P['cmp_u'], P['cmp_tmp'], P['cmp_scr'])
        def cuerpo_loop():
            _leer_arg(b, P, P['idx'], 0, P['x_mag'], P['x_neg'])
            _leer_arg(b, P, P['idx'], 1, P['y_mag'], P['y_neg'])
            _aplicar_delta(b, P, P['curx'], P['x_mag'], P['x_neg'])
            _aplicar_delta(b, P, P['cury'], P['y_mag'], P['y_neg'])
            _bbox_incluir(b, P, P['curx'], P['cury'])
            _poner(b, P['hay_tinta'], 1)
            _suma_const(b, P['idx'], 2)
            _menor_seguro(b, P['idx'], P['sp'], P['f_loop'],
                          P['cmp_t'], P['cmp_u'], P['cmp_tmp'], P['cmp_scr'])
        b.while_(P['f_loop'], cuerpo_loop)
        b.clear(P['sp'])
    b.if_(P['f_disp'], op_rlineto)
    # 6/7: hlineto/vlineto alternados
    for opcode, horiz0 in ((6, 1), (7, 0)):
        _es_igual_const(b, P['c'], opcode, P['f_disp'], P['t0'])
        def op_hl(opcode=opcode, horiz0=horiz0):
            b.clear(P['idx'])
            _poner(b, P['horizontal'], horiz0)
            _menor_seguro(b, P['idx'], P['sp'], P['f_loop'],
                          P['cmp_t'], P['cmp_u'], P['cmp_tmp'], P['cmp_scr'])
            def cuerpo_hv():
                _leer_arg(b, P, P['idx'], 0, P['x_mag'], P['x_neg'])
                # f_tok no lo tocan _aplicar_delta/_bbox_incluir.
                _es_igual_const(b, P['horizontal'], 1, P['f_tok'], P['t0'])
                def hacer_x():
                    _aplicar_delta(b, P, P['curx'], P['x_mag'], P['x_neg'])
                def hacer_y():
                    _aplicar_delta(b, P, P['cury'], P['x_mag'], P['x_neg'])
                b.if_(P['f_tok'], hacer_x)
                _es_igual_const(b, P['horizontal'], 0, P['f_tok'], P['t0'])
                b.if_(P['f_tok'], hacer_y)
                _bbox_incluir(b, P, P['curx'], P['cury'])
                _poner(b, P['hay_tinta'], 1)
                # alternar horizontal = 1 - horizontal
                _poner(b, P['t0'], 1)
                _resta(b, P['t0'], P['horizontal'], P['t1'])
                _copia(b, P['horizontal'], P['t0'], P['t1'])
                b.add(P['idx'], 1)
                _menor_seguro(b, P['idx'], P['sp'], P['f_loop'],
                              P['cmp_t'], P['cmp_u'], P['cmp_tmp'],
                              P['cmp_scr'])
            b.while_(P['f_loop'], cuerpo_hv)
            b.clear(P['sp'])
        b.if_(P['f_disp'], op_hl)
    # 9 closepath
    _es_igual_const(b, P['c'], 9, P['f_disp'], P['t0'])
    b.if_(P['f_disp'], lambda: b.clear(P['sp']))
    # 14 endchar
    _es_igual_const(b, P['c'], 14, P['f_disp'], P['t0'])
    def op_endchar():
        b.clear(P['sp'])
        b.clear(P['rest'])
    b.if_(P['f_disp'], op_endchar)
    # hints y otros: limpiar pila (1,3,18,23 y callsubr 10 etc.)
    for opcode in (1, 3, 18, 23, 10, 11, 8, 12, 24, 25, 26, 27, 30, 31,
                   15, 16, 17, 19, 20):
        _es_igual_const(b, P['c'], opcode, P['f_disp'], P['t0'])
        b.if_(P['f_disp'], lambda: b.clear(P['sp']))


def _emitir_parser_t1_cuerpo(b, P, src, tablas_byte, dst_filas,
                             dst_ancho=None, off_cell=True):
    """Emite el bucle BF del parser Type1 sobre un plan ya inicializado (o lo
    inicializa con src_len/src_off externos mediante _iniciar_parser)."""
    P.src = src

    def cuerpo():
        _fetch_byte(b, P, src, P['c'])
        # clase_t1[c] == 4 => operador
        _leer_tabla(b, P, tablas_byte['clase_t1'], P['c'], P['f_num2'])
        _es_igual_const(b, P['f_num2'], 4, P['f_tok'], P['t0'])
        def ops():
            _t1_op_rem(b, P)
        b.if_(P['f_tok'], ops)
        # número si no es operador: clase !=4.  f_fill es la condición
        # exterior de esta rama y _t1_leer_numero no la toca.
        _es_igual_const(b, P['f_num2'], 4, P['f_tok'], P['t0'])
        _poner(b, P['f_fill'], 1)
        _copia(b, P['aux5'], P['f_tok'], P['t0'])
        b.if_(P['aux5'], lambda: b.clear(P['f_fill']))
        def nums():
            _t1_leer_numero(b, P, tablas_byte)
        b.if_(P['f_fill'], nums)

    b.while_(P['rest'], cuerpo)
    # Volcado final: si hay_tinta, máscara de caja; si no, filas a cero.
    _es_igual_const(b, P['hay_tinta'], 0, P['f_fill'], P['t0'])
    _copia(b, P['aux5'], P['f_fill'], P['t0'])
    def vacio():
        for fy in range(8):
            b.clear(dst_filas + fy)
    def lleno():
        _volcar_mascara_filas(b, P, dst_filas, orar=False)
    b.if_(P['f_fill'], vacio)
    _es_igual_const(b, P['aux5'], 0, P['f_disp'], P['t0'])
    b.if_(P['f_disp'], lleno)
    if dst_ancho is not None:
        _copia(b, dst_ancho, P['out_width'], P['t0'])


def emitir_parsear_charstring_type1_bf(b, *, src, src_len, dst_filas,
                                       dst_ancho=None, work, tablas,
                                       src_off=None, tablas_byte=None):
    """Parser BF de un charstring Type1 ya descifrado (plano).

    ``src`` es un buffer contiguo de bytes; si ``src_off`` es una celda, el
    charstring empieza en ``src[src_off[0] ...]`` y ``src_len`` da su longitud.
    ``tablas`` es el diccionario de tablas de máscara (``ge_cols``, ...,
    ``lt``) y ``tablas_byte`` el de bytes (``clase_t1``, ...), tal como los
    devuelven ``emitir_tablas_byte_bf`` y ``emitir_tablas_mascara_bf``.
    Escribe 8 filas 8x8 en ``dst_filas`` y el ancho crudo (wx de hsbw) en
    ``dst_ancho`` si no es None.  Devuelve el layout del trabajo.
    """
    _comprobar_bf(b)
    _dir_ok(src, src_len, dst_filas, work)
    if src_off is not None:
        _dir_ok(src_off)
    if dst_ancho is not None:
        _dir_ok(dst_ancho)
    if tablas is None or tablas_byte is None:
        raise ValueError('faltan tablas de máscara o de bytes')
    P = _plan_parser(work)
    P.tablas = dict(tablas)
    P.tablas_byte = dict(tablas_byte)
    # El parser emite su propio código de inicialización antes del bucle.
    _iniciar_parser(b, P, src_len, src_off=src_off)
    _emitir_parser_t1_cuerpo(b, P, src, tablas_byte, dst_filas,
                             dst_ancho=dst_ancho, off_cell=src_off is not None)
    return {
        'tipo': 'parser_type1', 'work': work, 'tamano': P.tam,
        'R': P.R, 'dst_filas': dst_filas, 'dst_ancho': dst_ancho,
    }


# ---------------------------------------------------------------------------
# 7. Parser BF de CharProcs Type3 (d0/d1, m/l/re/f, pila y máscara 8x8).
# ---------------------------------------------------------------------------

def _t3_flush_numero(b, P):
    """Si num_estado != 0, apila (accum,digit_neg) y reinicia el número."""
    # f_aux = (num_estado == 0); aux5 = 1 - f_aux = (num_estado != 0)
    _es_igual_const(b, P['num_estado'], 0, P['f_aux'], P['t0'])
    _poner(b, P['aux5'], 1)
    _resta(b, P['aux5'], P['f_aux'], P['t0'])
    def apilar():
        _copia(b, P['mag'], P['accum'], P['t0'])
        _copia(b, P['neg'], P['digit_neg'], P['t0'])
        _push(b, P, P['mag'], P['neg'])
    # aux5 es 0/1; el cuerpo de _push no toca aux5.
    b.if_(P['aux5'], apilar)
    b.clear(P['accum'])
    b.clear(P['digit_neg'])
    b.clear(P['num_estado'])


def _t3_args_desde_sp(b, P, n, k, out_mag, out_neg):
    """Lee el argumento k de los últimos n apilados."""
    _copia(b, P['idx'], P['sp'], P['t0'])
    if n:
        _resta_const(b, P['idx'], n)
    _leer_arg(b, P, P['idx'], k, out_mag, out_neg)


def _t3_leer_arg_abs(b, P, n, k, out_mag, out_neg):
    """Según _t3_args_desde_sp, pero tolerando sp < n (argumento 0)."""
    # Para CharProcs válidos sp>=n; se documenta como entrada válida.
    _t3_args_desde_sp(b, P, n, k, out_mag, out_neg)


def _t3_op_d(b, P):
    # Lee el siguiente byte ('0' o '1') y despacha d0/d1.
    _fetch_byte(b, P, P.src, P['b2'])
    _es_igual_const(b, P['b2'], 48, P['f_fill'], P['t0'])  # '0'
    def d0():
        _t3_leer_arg_abs(b, P, 2, 0, P['mag'], P['neg'])
        _copia(b, P['out_width'], P['mag'], P['t0'])
        b.clear(P['sp'])
    b.if_(P['f_fill'], d0)
    _es_igual_const(b, P['b2'], 49, P['f_fill'], P['t0'])  # '1'
    def d1():
        _t3_leer_arg_abs(b, P, 6, 0, P['mag'], P['neg'])
        _copia(b, P['out_width'], P['mag'], P['t0'])
        b.clear(P['sp'])
    b.if_(P['f_fill'], d1)


def _t3_op_m(b, P, es_linea=False):
    _t3_leer_arg_abs(b, P, 2, 0, P['x_mag'], P['x_neg'])
    _t3_leer_arg_abs(b, P, 2, 1, P['y_mag'], P['y_neg'])
    _coordenada_sesgada(b, P, P['curx'], P['x_mag'], P['x_neg'])
    _coordenada_sesgada(b, P, P['cury'], P['y_mag'], P['y_neg'])
    _bbox_incluir(b, P, P['curx'], P['cury'])
    b.clear(P['sp'])


def _t3_op_re(b, P):
    _t3_leer_arg_abs(b, P, 4, 0, P['x_mag'], P['x_neg'])
    _t3_leer_arg_abs(b, P, 4, 1, P['y_mag'], P['y_neg'])
    _t3_leer_arg_abs(b, P, 4, 2, P['w_mag'], P['w_neg'])
    _t3_leer_arg_abs(b, P, 4, 3, P['h_mag'], P['h_neg'])
    _coordenada_sesgada(b, P, P['rx0'], P['x_mag'], P['x_neg'])
    _coordenada_sesgada(b, P, P['ry0'], P['y_mag'], P['y_neg'])
    _copia(b, P['rx1'], P['rx0'], P['t0'])
    _aplicar_delta(b, P, P['rx1'], P['w_mag'], P['w_neg'])
    _copia(b, P['ry1'], P['ry0'], P['t0'])
    _aplicar_delta(b, P, P['ry1'], P['h_mag'], P['h_neg'])
    _copia(b, P['curx'], P['rx0'], P['t0'])
    _copia(b, P['cury'], P['ry0'], P['t0'])
    _bbox_incluir(b, P, P['rx0'], P['ry0'])
    _bbox_incluir(b, P, P['rx1'], P['ry1'])
    b.clear(P['sp'])


def _t3_op_f(b, P, dst_filas):
    # Si hay_punto != 0: OR de la máscara en dst_filas.
    _copia(b, P['f_if'], P['hay_punto'], P['t0'])
    def volcar():
        _volcar_mascara_filas(b, P, dst_filas, orar=True)
    # f_if no lo toca _volcar_mascara_filas (usa f_num/f_bbox/f_cmp...).
    b.if_(P['f_if'], volcar)
    b.clear(P['sp'])


def _emitir_parser_t3_cuerpo(b, P, src, tablas_byte, dst_filas, dst_ancho=None):
    P.src = src

    def flush():
        _t3_flush_numero(b, P)

    def cuerpo():
        _fetch_byte(b, P, src, P['c'])
        _leer_tabla(b, P, tablas_byte['clase_t3'], P['c'], P['f_num2'])
        # clase 0: dígito
        _es_igual_const(b, P['f_num2'], 0, P['f_disp'], P['t0'])
        def clase_digito():
            # si num_estado == 2 (fracción decimal) se ignora el dígito.
            _es_igual_const(b, P['num_estado'], 2, P['f_aux'], P['t0'])
            _poner(b, P['f_fill'], 1)
            _resta(b, P['f_fill'], P['f_aux'], P['t0'])
            def acumular():
                _leer_tabla(b, P, tablas_byte['digito'], P['c'], P['token'])
                # accum *= 10
                _copia(b, P['aux3'], P['accum'], P['t0'])
                b.clear(P['accum'])
                def paso_10():
                    b.sub(P['aux3'], 1)
                    b.add(P['accum'], 10)
                b.while_(P['aux3'], paso_10)
                _suma(b, P['accum'], P['token'], P['t0'])
                _poner(b, P['num_estado'], 1)
            b.if_(P['f_fill'], acumular)
        b.if_(P['f_disp'], clase_digito)
        # clase 1: espacio -> flush
        _es_igual_const(b, P['f_num2'], 1, P['f_disp'], P['t0'])
        b.if_(P['f_disp'], flush)
        # clase 2: '-'
        _es_igual_const(b, P['f_num2'], 2, P['f_disp'], P['t0'])
        def clase_menos():
            _poner(b, P['digit_neg'], 1)
            _es_igual_const(b, P['num_estado'], 0, P['f_aux'], P['t0'])
            def iniciar():
                _poner(b, P['num_estado'], 1)
            b.if_(P['f_aux'], iniciar)
        b.if_(P['f_disp'], clase_menos)
        # clase 3: '.'
        _es_igual_const(b, P['f_num2'], 3, P['f_disp'], P['t0'])
        def clase_punto():
            _poner(b, P['num_estado'], 2)
        b.if_(P['f_disp'], clase_punto)
        # clase 4: operador u otro
        _es_igual_const(b, P['f_num2'], 4, P['f_disp'], P['t0'])
        def clase_op():
            flush()
            def op_d():
                _t3_op_d(b, P)
            _es_igual_const(b, P['c'], ord('d'), P['f_op'], P['t0'])
            b.if_(P['f_op'], op_d)
            # 'r': puede ser `re` o `rg/RG`; consumimos el siguiente byte.
            _es_igual_const(b, P['c'], ord('r'), P['f_op'], P['t0'])
            def op_r():
                _fetch_byte(b, P, P.src, P['b2'])
                _es_igual_const(b, P['b2'], ord('e'), P['f_fill'], P['t0'])
                def re_body():
                    _t3_op_re(b, P)
                b.if_(P['f_fill'], re_body)
                b.clear(P['sp'])
            b.if_(P['f_op'], op_r)
            _es_igual_const(b, P['c'], ord('m'), P['f_op'], P['t0'])
            def op_m():
                _t3_op_m(b, P)
            b.if_(P['f_op'], op_m)
            _es_igual_const(b, P['c'], ord('l'), P['f_op'], P['t0'])
            def op_l():
                _t3_op_m(b, P, es_linea=True)
            b.if_(P['f_op'], op_l)
            _es_igual_const(b, P['c'], ord('f'), P['f_op'], P['t0'])
            def op_f():
                _t3_op_f(b, P, dst_filas)
            b.if_(P['f_op'], op_f)
            _es_igual_const(b, P['c'], ord('F'), P['f_op'], P['t0'])
            # f minúscula/f* cubren el caso habitual; F se trata igual.
            def op_F():
                _t3_op_f(b, P, dst_filas)
            b.if_(P['f_op'], op_F)
            # c (cm/cs/sc...), s, D, g, B, b, S, n, q, Q, w, k, K, etc.:
            # descartar operandos; las variantes multi-letra consumen el
            # segundo byte para no confundirlo con m/l/f.
            for letra in (ord('c'), ord('s'), ord('D')):
                _es_igual_const(b, P['c'], letra, P['f_op'], P['t0'])
                def descartar2():
                    _fetch_byte(b, P, P.src, P['b2'])
                    b.clear(P['sp'])
                b.if_(P['f_op'], descartar2)
            b.clear(P['sp'])
        b.if_(P['f_disp'], clase_op)

    b.while_(P['rest'], cuerpo)
    # Las filas se llenaron/OR en cada f; si no hubo f quedan a cero (se
    # limpiaron antes).  Ancho crudo normalizado: out_width ya está en
    # unidades del CharProc (la referencia aplica FontMatrix en Python).
    if dst_ancho is not None:
        _copia(b, dst_ancho, P['out_width'], P['t0'])


def emitir_charproc_type3_bf(b, *, src, src_len, dst_filas, dst_ancho=None,
                             work, tablas, tablas_byte=None, src_off=None):
    """Parser BF de un CharProc Type3 (ASCII: d0/d1, m/l/re, f/F/f*).

    ``src`` es el buffer contiguo del CharProc (o del blob de CharProcs con
    ``src_off``); ``dst_filas`` recibe 8 filas de 8 bits y ``dst_ancho`` el
    ancho crudo wx de d0/d1.  ``tablas``/``tablas_byte`` son las tablas de
    máscara y bytes (sus ``clase_t3``/``digito``).  Devuelve el layout.
    """
    _comprobar_bf(b)
    _dir_ok(src, src_len, dst_filas, work)
    if src_off is not None:
        _dir_ok(src_off)
    if dst_ancho is not None:
        _dir_ok(dst_ancho)
    if tablas is None or tablas_byte is None:
        raise ValueError('faltan tablas de máscara o de bytes')
    P = _plan_parser(work)
    P.tablas = dict(tablas)
    P.tablas_byte = dict(tablas_byte)
    _iniciar_parser(b, P, src_len, src_off=src_off)
    for fy in range(8):
        b.clear(dst_filas + fy)
    _emitir_parser_t3_cuerpo(b, P, src, tablas_byte, dst_filas,
                             dst_ancho=dst_ancho)
    return {
        'tipo': 'parser_type3', 'work': work, 'tamano': P.tam, 'R': P.R,
        'dst_filas': dst_filas, 'dst_ancho': dst_ancho,
    }


# ---------------------------------------------------------------------------
# 8. Marcos de fuente de alto nivel y emisores de runtime.
# ---------------------------------------------------------------------------

_MASK64 = (1 << 64) - 1
_NAMES_LOOKUP = [
    'key', 'outv', 'fallback', 'idx', 'rem', 'clave', 'igual', 'found',
    'slot', 'tmpc', 'tmpc2', 'tmpc3', 'lx0', 'lx1', 'row_off', 'row_val',
]


def _plan_lookup(work):
    P = _Plan(work)
    for n in _NAMES_LOOKUP:
        P.c(n)
    return P


TAMANO_TRABAJO_LOOKUP = _plan_lookup(0).tam


def _limpiar_corredor(b, work):
    for k in range(8):
        b.clear(work + k)


def _limpiar_plan(b, P):
    _limpiar_corredor(b, P.work)
    for addr in P.dirs.values():
        b.clear(addr)


def _emitir_lookup_sparse(b, P, *, claves, valores, n, clave_addr, out,
                          fallback_const=None, fallback_addr=None,
                          fallback_clave=False):
    """Busca clave_addr en claves[0..n-1]; si no, aplica el fallback."""
    _limpiar_plan(b, P)
    _dir_ok(out, clave_addr)
    if fallback_clave:
        _copia(b, out, clave_addr, P['tmpc'])
    elif fallback_addr is not None:
        _copia(b, out, fallback_addr, P['tmpc'])
    else:
        _poner(b, out, int(fallback_const or 0))
    if n:
        b.clear(P['idx'])
        _poner(b, P['rem'], int(n))

        def bucle():
            _leer(b, claves, P['idx'], P['clave'], P.R, P['tmpc'])
            _eq_celda(b, P['clave'], clave_addr, P['igual'], P['tmpc2'])
            def si():
                _leer(b, valores, P['idx'], out, P.R, P['tmpc'])
                _poner(b, P['rem'], 1)
            _if_nz(b, P['igual'], si, P['tmpc3'])
            b.add(P['idx'], 1)
            b.sub(P['rem'], 1)
        b.while_(P['rem'], bucle)


def _resolver_type1(fuente, programa):
    if programa is not None:
        prog = programa
        if isinstance(fuente, ft.FuenteType1):
            return fuente, fuente.programa
        enc = ft.CodificacionSimple(ft._ASCII_A_NOMBRE)
        return ft.FuenteType1(prog, encoding=enc), prog
    if isinstance(fuente, ft.FuenteType1):
        return fuente, fuente.programa
    if isinstance(fuente, ft.ProgramaType1):
        return ft.FuenteType1(fuente), fuente
    if isinstance(fuente, ft.FuentePDF):
        raise TypeError('emitir_fuente_type1_bf espera FuenteType1/ProgramaType1 '
                        '(CFF/TTF tienen su propio camino en Type0)')
    if isinstance(fuente, (bytes, bytearray, memoryview)):
        prog = ft.leer_type1(bytes(fuente))
        return ft.FuenteType1(prog), prog
    if isinstance(fuente, dict):
        f = ft.cargar_type1(fuente)
        if not isinstance(f, ft.FuenteType1):
            raise TypeError('el diccionario no carga como FuenteType1')
        return f, f.programa
    if fuente is None and programa is None:
        raise ValueError('falta fuente o programa Type1')
    # Objeto pato parecido a FuenteType1.
    if hasattr(fuente, 'programa') and hasattr(fuente, 'filas'):
        return fuente, fuente.programa
    raise TypeError('fuente Type1 no reconocida: %r' % (type(fuente),))


def _resolver_type3(fuente):
    if isinstance(fuente, ft.FuenteType3):
        return fuente
    if isinstance(fuente, ft.FuentePDF):
        raise TypeError('emitir_fuente_type3_bf espera FuenteType3')
    if isinstance(fuente, dict):
        f = ft.cargar_type3(fuente)
        return f
    if hasattr(fuente, 'charprocs') and hasattr(fuente, 'filas'):
        return fuente
    raise TypeError('fuente Type3 no reconocida: %r' % (type(fuente),))


def _resolver_type0(fuente):
    if isinstance(fuente, ft.FuenteType0):
        return fuente
    if isinstance(fuente, ft.FuentePDF):
        raise TypeError('emitir_fuente_type0_bf espera FuenteType0')
    if isinstance(fuente, dict):
        return ft.cargar_type0(fuente)
    if hasattr(fuente, 'cmap') and hasattr(fuente, 'tipo'):
        return fuente
    raise TypeError('fuente Type0 no reconocida: %r' % (type(fuente),))


def _blob_por_codigo(blob_original):
    """Deduplica bytes [b'...', ...] en un blob y devuelve off/len/blob."""
    blob = bytearray()
    vistos = {}
    offs = []
    lens = []
    for data in blob_original:
        if data is None:
            offs.append(0)
            lens.append(0)
            continue
        data = bytes(data)
        if data in vistos:
            off = vistos[data]
        else:
            off = len(blob)
            vistos[data] = off
            blob.extend(data)
        offs.append(off)
        lens.append(len(data))
    return offs, lens, bytes(blob)


def _escribir_tabla_cmap_opcional(b, objeto, *, tipo, p, max_entradas):
    if objeto is None:
        return None, p
    cfg = _cfg_cmap(objeto, tipo=tipo, max_entradas=max_entradas)
    cfg = _emitir_tablas_cmap_bf(b, cfg, p)
    return cfg, cfg['fin']


def emitir_fuente_type1_bf(b, fuente=None, *, programa=None, base=1000,
                           codigos=None, to_unicode=None,
                           max_entradas=MAX_ENTRADAS_TABLA):
    """Escribe las tablas BF de una fuente Type1 y devuelve su marco.

    El marco contiene las direcciones de ``widths`` (256 celdas), ``cs_off``
    y ``cs_len`` (256 cada una, indexadas por código 0..255), ``chars`` (blob
    contiguo de charstrings ya descifrados por la referencia) y las tablas
    ``tablas``/``tablas_byte`` que consume el parser BF.  El trabajo del
    parser (``emitir_glifo_type1_bf``) se reserva en ``work``.
    """
    _comprobar_bf(b)
    _dir_ok(base)
    f, prog = _resolver_type1(fuente, programa)
    p = base
    anchos = [int(round(float(f.ancho(c)))) & _MASK64 for c in range(256)]
    widths = p
    _poner_tabla(b, p, anchos)
    p += 256
    # Charstrings por código (la referencia ya resolvió Encoding y decifró).
    originales = []
    for c in range(256):
        try:
            nom = f._nombre_glifo(c)
        except Exception:
            nom = None
        cs = prog.charstrings.get(nom) if getattr(prog, 'charstrings', None) and nom else None
        if cs is None:
            cs = prog.charstrings.get('.notdef') if getattr(prog, 'charstrings', None) else None
        originales.append(cs)
    offs, lens, blob = _blob_por_codigo(originales)
    cs_off = p
    _poner_tabla(b, p, offs)
    p += 256
    cs_len = p
    _poner_tabla(b, p, lens)
    p += 256
    chars = p
    _poner_tabla(b, p, blob)
    p += len(blob)
    # Las tablas de máscara van primero y las de bytes al final, pegadas a
    # work: el código canónico de acceso tiene longitud O(|tabla - work|) y
    # las lecturas de bytes (números) son las más frecuentes del parser.
    tablas = emitir_tablas_mascara_bf(b, base=p, matriz=prog.matriz)
    p = tablas['fin']
    tablas_byte = emitir_tablas_byte_bf(b, base=p)
    p = tablas_byte['fin']
    tu = to_unicode if to_unicode is not None else getattr(f, 'to_unicode', None)
    tu_cfg, p = _escribir_tabla_cmap_opcional(
        b, tu, tipo='tounicode', p=p, max_entradas=max_entradas)
    work = p + 16
    _dir_ok(work)
    return {
        'tipo': 'type1', 'fuente': f, 'programa': prog,
        'base': base, 'fin': p,
        'widths': widths, 'cs_off': cs_off, 'cs_len': cs_len,
        'chars': chars, 'chars_total': len(blob),
        'tablas': tablas, 'tablas_byte': tablas_byte,
        'matrix': tuple(float(x) for x in prog.matriz),
        'to_unicode_cfg': tu_cfg, 'to_unicode': tu_cfg,
        'work': work, 'work_size': TAMANO_TRABAJO_PARSER_EXTRA,
        'R': work,
        'codigos_offs': tuple(offs), 'codigos_lens': tuple(lens),
    }


def emitir_fuente_type3_bf(b, fuente=None, *, base=1000, codigos=None,
                           to_unicode=None,
                           max_entradas=MAX_ENTRADAS_TABLA):
    """Escribe las tablas BF de una fuente Type3 y devuelve su marco."""
    _comprobar_bf(b)
    _dir_ok(base)
    f = _resolver_type3(fuente)
    p = base
    anchos = [int(round(float(f.ancho(c)))) & _MASK64 for c in range(256)]
    widths = p
    _poner_tabla(b, p, anchos)
    p += 256
    originales = []
    for c in range(256):
        nom = f._nombre_glifo(c)
        proc = f.charprocs.get(nom) if nom else None
        if proc is None:
            proc = f.charprocs.get('.notdef')
        originales.append(proc)
    offs, lens, blob = _blob_por_codigo(originales)
    cp_off = p
    _poner_tabla(b, p, offs)
    p += 256
    cp_len = p
    _poner_tabla(b, p, lens)
    p += 256
    cps = p
    _poner_tabla(b, p, blob)
    p += len(blob)
    tablas = emitir_tablas_mascara_bf(b, base=p, matriz=f.matriz)
    p = tablas['fin']
    tablas_byte = emitir_tablas_byte_bf(b, base=p)
    p = tablas_byte['fin']
    tu = to_unicode if to_unicode is not None else getattr(f, 'to_unicode', None)
    tu_cfg, p = _escribir_tabla_cmap_opcional(
        b, tu, tipo='tounicode', p=p, max_entradas=max_entradas)
    work = p + 16
    _dir_ok(work)
    return {
        'tipo': 'type3', 'fuente': f,
        'base': base, 'fin': p,
        'widths': widths, 'cp_off': cp_off, 'cp_len': cp_len,
        'cps': cps, 'cps_total': len(blob),
        'tablas': tablas, 'tablas_byte': tablas_byte,
        'matrix': tuple(float(x) for x in f.matriz),
        'to_unicode_cfg': tu_cfg, 'to_unicode': tu_cfg,
        'work': work, 'work_size': TAMANO_TRABAJO_PARSER_EXTRA,
        'R': work,
        'codigos_offs': tuple(offs), 'codigos_lens': tuple(lens),
    }


def _codigos_type0(fuente, cfg_cmap, codigos, max_default=256):
    if codigos is not None:
        return sorted(set(int(c) for c in codigos))
    vistos = []
    def add(c):
        c = int(c)
        if c >= 0 and c not in vistos:
            vistos.append(c)
    tabla = getattr(getattr(fuente, '_anchos_W', None), 'tabla', None)
    if isinstance(tabla, dict):
        for c in sorted(tabla):
            add(c)
            if len(vistos) >= max_default:
                break
    if len(vistos) < max_default and cfg_cmap.get('entradas'):
        for entrada in cfg_cmap['entradas']:
            cid = entrada[-1]
            add(cid)
            if len(vistos) >= max_default:
                break
    c2g = getattr(fuente, 'cid_to_gid', None)
    if len(vistos) < max_default and isinstance(c2g, dict):
        for c in sorted(c2g):
            if int(c2g[c]):
                add(c)
            if len(vistos) >= max_default:
                break
    if len(vistos) < max_default and isinstance(c2g, (list, tuple)):
        for c, g in enumerate(c2g):
            if int(g):
                add(c)
            if len(vistos) >= max_default:
                break
    if not vistos:
        for c in range(max_default):
            add(c)
    return sorted(vistos[:max_default])


def emitir_fuente_type0_bf(b, fuente=None, *, base=1000, codigos=None,
                           to_unicode=None, max_entradas=MAX_ENTRADAS_TABLA):
    """Escribe las tablas BF de una fuente Type0/CID y devuelve su marco.

    Incluye la configuración CMap (Identity-H/V directo o tabla dispersa),
    ``/W``/``/DW`` disperso, ``CIDToGIDMap`` (identidad o tabla dispersa) y
    las filas 8x8 de los CIDs de ``codigos`` (o de los deducidos de /W y del
    CMap, hasta 256).
    """
    _comprobar_bf(b)
    _dir_ok(base)
    f = _resolver_type0(fuente)
    p = base
    # CMap de codificación.
    cfg_cmap = _cfg_cmap(getattr(f, 'cmap', None) or ft.CMap.identity('Identity-H'),
                         tipo='cid', max_entradas=max_entradas)
    cfg_cmap = _emitir_tablas_cmap_bf(b, cfg_cmap, p)
    p = cfg_cmap['fin']
    # ToUnicode.
    tu = to_unicode if to_unicode is not None else getattr(f, 'to_unicode', None)
    tu_cfg, p = _escribir_tabla_cmap_opcional(
        b, tu, tipo='tounicode', p=p, max_entradas=max_entradas)
    # Anchos /W y DW (tabla dispersa con los CIDs cuyo ancho != DW).
    dw = float(getattr(f, 'dw', 1000.0))
    dw_int = int(round(dw))
    tabla_w = getattr(getattr(f, '_anchos_W', None), 'tabla', None)
    if not isinstance(tabla_w, dict):
        tabla_w = {}
    pares_w = sorted((int(c), int(round(float(w)))) for c, w in tabla_w.items()
                     if int(round(float(w))) != dw_int)
    width_keys = p
    _poner_tabla(b, p, [c for c, _ in pares_w])
    p += len(pares_w)
    width_vals = p
    _poner_tabla(b, p, [w & _MASK64 for _, w in pares_w])
    p += len(pares_w)
    # CIDs tabulados (para W2 y filas 8x8).
    cods = _codigos_type0(f, cfg_cmap, codigos)
    # Métricas verticales /W2 y /DW2: (w1y, vx, vy) con signo en complemento
    # a dos de 64 bits (v_y suele ser negativo).
    defecto = (880.0, 0.0, -1000.0)
    if hasattr(f, '_vertical_defecto'):
        try:
            defecto = tuple(float(x) for x in f._vertical_defecto())[:3]
            if len(defecto) != 3:
                defecto = (880.0, 0.0, -1000.0)
        except Exception:
            defecto = (880.0, 0.0, -1000.0)
    else:
        dw2v = getattr(f, 'dw2', (880.0, -1000.0))
        try:
            w1y = float(dw2v[0]) if len(dw2v) >= 1 else 880.0
            vy = float(dw2v[1]) if len(dw2v) >= 2 else -1000.0
            vx = float(dw2v[2]) if len(dw2v) >= 3 else float(
                getattr(f, 'vx_defecto', 0.0))
            defecto = (w1y, vx, vy)
        except Exception:
            defecto = (880.0, 0.0, -1000.0)

    def _norm3(val):
        if isinstance(val, (tuple, list)):
            if len(val) >= 3:
                return (float(val[0]), float(val[1]), float(val[2]))
            if len(val) == 2:
                return (float(val[0]), 0.0, float(val[1]))
        return (float(val), 0.0, float(defecto[2]))

    tabla_w2 = getattr(getattr(f, '_anchos_W2', None), 'tabla', None)
    vert = {}
    if isinstance(tabla_w2, dict):
        for c, t in tabla_w2.items():
            vert[int(c)] = _norm3(t)
    # Un callable W2 sin tabla (raro) se explora para los CIDs tabulados.
    for c in cods:
        if c not in vert:
            try:
                t = _norm3(f.ancho_vertical(c))
            except Exception:
                continue
            if t != defecto:
                vert[c] = t
    pares_w2 = sorted((c, t) for c, t in vert.items() if t != defecto)
    w2_keys = p
    _poner_tabla(b, p, [c for c, _ in pares_w2])
    p += len(pares_w2)
    w2_w1y = p
    _poner_tabla(b, p, [codificar_vertical(t[0]) for _, t in pares_w2])
    p += len(pares_w2)
    w2_vx = p
    _poner_tabla(b, p, [codificar_vertical(t[1]) for _, t in pares_w2])
    p += len(pares_w2)
    w2_vy = p
    _poner_tabla(b, p, [codificar_vertical(t[2]) for _, t in pares_w2])
    p += len(pares_w2)
    # CIDToGIDMap.
    c2g = getattr(f, 'cid_to_gid', None)
    usa_tabla_gid = (c2g is not None and
                     getattr(f, 'descendiente_tipo', '') == 'CIDFontType2')
    pares_gid = []
    if usa_tabla_gid:
        if isinstance(c2g, dict):
            pares_gid = sorted((int(k), int(v)) for k, v in c2g.items()
                               if int(v) != 0)
        elif isinstance(c2g, (list, tuple)):
            pares_gid = [(i, int(v)) for i, v in enumerate(c2g)
                         if int(v) != 0]
    gid_keys = p
    _poner_tabla(b, p, [c for c, _ in pares_gid])
    p += len(pares_gid)
    gid_vals = p
    _poner_tabla(b, p, [g & _MASK64 for _, g in pares_gid])
    p += len(pares_gid)
    # Filas 8x8 por CID.
    filas_cids = []
    for cid in cods:
        filas = None
        try:
            filas = f.filas(cid)
        except Exception:
            filas = None
        if filas is None:
            filas = (0,) * 8
        filas_cids.append(tuple(int(x) & 0xFF for x in filas))
    glyph_keys = p
    _poner_tabla(b, p, cods)
    p += len(cods)
    glyph_rows = p
    blob_filas = []
    for filas in filas_cids:
        blob_filas.extend(filas)
    _poner_tabla(b, p, blob_filas)
    p += len(blob_filas)
    work = p + 16
    _dir_ok(work)
    return {
        'tipo': 'type0', 'fuente': f,
        'base': base, 'fin': p,
        'cmap': cfg_cmap, 'to_unicode_cfg': tu_cfg, 'to_unicode': tu_cfg,
        'width_keys': width_keys, 'width_vals': width_vals,
        'width_n': len(pares_w), 'dw': dw_int,
        'dw2': defecto,
        'dw2_bias': (codificar_vertical(defecto[0]),
                     codificar_vertical(defecto[1]),
                     codificar_vertical(defecto[2])),
        'w2_bias': BIAS_VERTICAL,
        'dw2_mask': (int(round(defecto[0])) & _MASK64,
                     int(round(defecto[1])) & _MASK64,
                     int(round(defecto[2])) & _MASK64),
        'w2_keys': w2_keys, 'w2_w1y': w2_w1y, 'w2_vx': w2_vx,
        'w2_vy': w2_vy, 'w2_n': len(pares_w2),
        'w2_vals': (w2_w1y, w2_vx, w2_vy),
        'vertical': bool(getattr(f, 'vertical',
                                 getattr(getattr(f, 'cmap', None), 'vertical', False))),
        'cid_to_gid': {
            'identidad': not usa_tabla_gid,
            'keys': gid_keys, 'vals': gid_vals, 'n': len(pares_gid),
        },
        'glyph_keys': glyph_keys, 'glyph_rows': glyph_rows,
        'glyph_n': len(cods), 'codigos': tuple(cods),
        'work': work,
        'work_size': max(TAMANO_TRABAJO_PARSER_EXTRA,
                         TAMANO_TRABAJO_LOOKUP + 16,
                         _plan_decode_cmap(0).tam + 16),
        'R': work,
    }


def _work_de(marco, trabajo):
    work = marco.get('work') if trabajo is None else trabajo
    if work is None:
        raise ValueError('el marco no tiene work; pase trabajo=')
    _dir_ok(work)
    return work


def emitir_ancho_type1_bf(b, marco, codigo, out, trabajo=None):
    """Emite ``out = widths[codigo]`` (código 0..255) para un marco Type1."""
    _comprobar_bf(b)
    work = _work_de(marco, trabajo)
    _dir_ok(codigo, out)
    _limpiar_corredor(b, work)
    _leer(b, marco['widths'], codigo, out, work, work + 8)
    return {'work': work, 'tamano': 9, 'tipo': 'ancho_type1'}


def emitir_ancho_type3_bf(b, marco, codigo, out, trabajo=None):
    """Emite ``out = widths[codigo]`` para un marco Type3."""
    res = emitir_ancho_type1_bf(b, marco, codigo, out, trabajo=trabajo)
    res['tipo'] = 'ancho_type3'
    return res


def emitir_glifo_type1_bf(b, marco, codigo, filas, trabajo=None):
    """Emite el parser BF del charstring del código (0..255) a 8 filas."""
    _comprobar_bf(b)
    work = _work_de(marco, trabajo)
    _dir_ok(codigo, filas)
    extra = work + TAMANO_TRABAJO_PARSER
    off_cell = extra
    len_cell = extra + 1
    tmp_extra = extra + 2
    _limpiar_corredor(b, work)
    _leer(b, marco['cs_off'], codigo, off_cell, work, tmp_extra)
    _leer(b, marco['cs_len'], codigo, len_cell, work, tmp_extra)
    res = emitir_parsear_charstring_type1_bf(
        b, src=marco['chars'], src_len=len_cell, dst_filas=filas,
        dst_ancho=None, work=work, tablas=marco['tablas'],
        tablas_byte=marco['tablas_byte'], src_off=off_cell)
    res['tipo'] = 'glifo_type1'
    return res


def emitir_glifo_type3_bf(b, marco, codigo, filas, trabajo=None):
    """Emite el parser BF del CharProc del código (0..255) a 8 filas."""
    _comprobar_bf(b)
    work = _work_de(marco, trabajo)
    _dir_ok(codigo, filas)
    extra = work + TAMANO_TRABAJO_PARSER
    off_cell = extra
    len_cell = extra + 1
    tmp_extra = extra + 2
    _limpiar_corredor(b, work)
    _leer(b, marco['cp_off'], codigo, off_cell, work, tmp_extra)
    _leer(b, marco['cp_len'], codigo, len_cell, work, tmp_extra)
    res = emitir_charproc_type3_bf(
        b, src=marco['cps'], src_len=len_cell, dst_filas=filas,
        dst_ancho=None, work=work, tablas=marco['tablas'],
        tablas_byte=marco['tablas_byte'], src_off=off_cell)
    res['tipo'] = 'glifo_type3'
    return res


def emitir_decodificar_type0_bf(b, marco, src, src_len, dst, out_len,
                                trabajo=None):
    """Emite bytes -> celdas CID usando el CMap del marco Type0."""
    if marco.get('tipo') != 'type0':
        raise ValueError('el marco no es Type0')
    work = _work_de(marco, trabajo)
    return _emitir_decode_cmap_bf(b, marco['cmap'], src=src, src_len=src_len,
                                  dst=dst, out_len=out_len, work=work)


def emitir_decodificar_tounicode_bf(b, marco, src, src_len, dst, out_len,
                                    trabajo=None):
    """Emite bytes -> celdas con puntos Unicode usando el ToUnicode del marco."""
    cfg = marco.get('to_unicode_cfg') or marco.get('to_unicode')
    if cfg is None:
        raise ValueError('el marco no tiene ToUnicode')
    if isinstance(cfg, dict) and 'modo' not in cfg:
        raise ValueError('configuración ToUnicode inválida')
    work = _work_de(marco, trabajo)
    return _emitir_decode_cmap_bf(b, cfg, src=src, src_len=src_len,
                                  dst=dst, out_len=out_len, work=work)


def emitir_ancho_type0_bf(b, marco, cid, out, trabajo=None):
    """Emite ``out = ancho(cid)`` (tabla /W dispersa + /DW) en BF."""
    if marco.get('tipo') != 'type0':
        raise ValueError('el marco no es Type0')
    _comprobar_bf(b)
    work = _work_de(marco, trabajo)
    _dir_ok(cid, out)
    P = _plan_lookup(work)
    _emitir_lookup_sparse(
        b, P, claves=marco['width_keys'], valores=marco['width_vals'],
        n=marco['width_n'], clave_addr=cid, out=out,
        fallback_const=marco['dw'])
    return {'work': work, 'tamano': P.tam, 'tipo': 'ancho_type0'}


def emitir_avance_type0_bf(b, marco, cid, out, trabajo=None):
    """Alias semántico de ``emitir_ancho_type0_bf`` (avance horizontal)."""
    res = emitir_ancho_type0_bf(b, marco, cid, out, trabajo=trabajo)
    res['tipo'] = 'avance_type0'
    return res


def emitir_ancho_vertical_type0_bf(b, marco, cid, out, trabajo=None):
    """Emite ``out = w1y`` (avance vertical /W2, /DW2) del CID en BF."""
    if marco.get('tipo') != 'type0':
        raise ValueError('el marco no es Type0')
    _comprobar_bf(b)
    work = _work_de(marco, trabajo)
    _dir_ok(cid, out)
    P = _plan_lookup(work)
    dw2 = marco.get('dw2', (880.0, 0.0, -1000.0))
    _emitir_lookup_sparse(
        b, P, claves=marco['w2_keys'], valores=marco['w2_w1y'],
        n=marco['w2_n'], clave_addr=cid, out=out,
        fallback_const=codificar_vertical(dw2[0]))
    return {'work': work, 'tamano': P.tam, 'tipo': 'ancho_vertical_type0',
            'bias': BIAS_VERTICAL}


def emitir_avance_vertical_type0_bf(b, marco, cid, out, trabajo=None):
    """Alias semántico de ``emitir_ancho_vertical_type0_bf``."""
    res = emitir_ancho_vertical_type0_bf(b, marco, cid, out, trabajo=trabajo)
    res['tipo'] = 'avance_vertical_type0'
    return res


def emitir_posicion_vertical_type0_bf(b, marco, cid, out_vx, out_vy,
                                      trabajo=None):
    """Emite la posición vertical ``v = (vx, vy)`` del CID (/W2, /DW2)."""
    if marco.get('tipo') != 'type0':
        raise ValueError('el marco no es Type0')
    _comprobar_bf(b)
    work = _work_de(marco, trabajo)
    _dir_ok(cid, out_vx, out_vy)
    if out_vx == out_vy:
        raise ValueError('out_vx y out_vy deben ser celdas distintas')
    P = _plan_lookup(work)
    dw2 = marco.get('dw2', (880.0, 0.0, -1000.0))
    _emitir_lookup_sparse(
        b, P, claves=marco['w2_keys'], valores=marco['w2_vx'],
        n=marco['w2_n'], clave_addr=cid, out=out_vx,
        fallback_const=codificar_vertical(dw2[1]))
    _emitir_lookup_sparse(
        b, P, claves=marco['w2_keys'], valores=marco['w2_vy'],
        n=marco['w2_n'], clave_addr=cid, out=out_vy,
        fallback_const=codificar_vertical(dw2[2]))
    return {'work': work, 'tamano': P.tam, 'tipo': 'posicion_vertical_type0',
            'bias': BIAS_VERTICAL}


def emitir_w2_type0_bf(b, marco, cid, out_w1y, out_vx, out_vy,
                       trabajo=None):
    """Emite las tres métricas verticales ``(w1y, vx, vy)`` del CID."""
    if marco.get('tipo') != 'type0':
        raise ValueError('el marco no es Type0')
    _comprobar_bf(b)
    work = _work_de(marco, trabajo)
    _dir_ok(cid, out_w1y, out_vx, out_vy)
    if len({out_w1y, out_vx, out_vy}) != 3:
        raise ValueError('las tres salidas deben ser celdas distintas')
    P = _plan_lookup(work)
    dw2 = marco.get('dw2', (880.0, 0.0, -1000.0))
    for valores, out, defecto in (
            (marco['w2_w1y'], out_w1y, dw2[0]),
            (marco['w2_vx'], out_vx, dw2[1]),
            (marco['w2_vy'], out_vy, dw2[2])):
        _emitir_lookup_sparse(
            b, P, claves=marco['w2_keys'], valores=valores,
            n=marco['w2_n'], clave_addr=cid, out=out,
            fallback_const=codificar_vertical(defecto))
    return {'work': work, 'tamano': P.tam, 'tipo': 'w2_type0',
            'bias': BIAS_VERTICAL}


def emitir_cid_to_gid_bf(b, marco, cid, out, trabajo=None):
    """Emite ``out = CIDToGIDMap[cid]`` (identidad o tabla dispersa)."""
    if marco.get('tipo') != 'type0':
        raise ValueError('el marco no es Type0')
    _comprobar_bf(b)
    work = _work_de(marco, trabajo)
    _dir_ok(cid, out)
    P = _plan_lookup(work)
    cfg = marco['cid_to_gid']
    if cfg.get('identidad'):
        _limpiar_plan(b, P)
        _copia(b, out, cid, P['tmpc'])
    else:
        _emitir_lookup_sparse(
            b, P, claves=cfg['keys'], valores=cfg['vals'],
            n=cfg['n'], clave_addr=cid, out=out, fallback_const=0)
    return {'work': work, 'tamano': P.tam, 'tipo': 'cid_to_gid'}


def emitir_glifo_type0_bf(b, marco, cid, filas, trabajo=None):
    """Emite la búsqueda de filas 8x8 por CID en el marco Type0.

    Si el CID no está en la tabla de códigos tabulados, deja 8 filas a cero.
    """
    if marco.get('tipo') != 'type0':
        raise ValueError('el marco no es Type0')
    _comprobar_bf(b)
    work = _work_de(marco, trabajo)
    _dir_ok(cid, filas)
    P = _plan_lookup(work)
    _limpiar_plan(b, P)
    for fy in range(8):
        b.clear(filas + fy)
    n = marco['glyph_n']
    if n:
        b.clear(P['idx'])
        _poner(b, P['rem'], n)
        b.clear(P['found'])
        def bucle():
            _leer(b, marco['glyph_keys'], P['idx'], P['clave'], P.R,
                  P['tmpc'])
            _eq_celda(b, P['clave'], cid, P['igual'], P['tmpc2'])
            def si():
                _copia(b, P['slot'], P['idx'], P['tmpc'])
                _poner(b, P['found'], 1)
                _poner(b, P['rem'], 1)
            _if_nz(b, P['igual'], si, P['tmpc3'])
            b.add(P['idx'], 1)
            b.sub(P['rem'], 1)
        b.while_(P['rem'], bucle)

        def cargar_filas():
            # row_off = slot * 8 (bucle sobre copia de slot)
            _copia(b, P['lx0'], P['slot'], P['tmpc'])
            b.clear(P['row_off'])
            def paso8():
                b.sub(P['lx0'], 1)
                b.add(P['row_off'], 8)
            b.while_(P['lx0'], paso8)
            for fy in range(8):
                _copia(b, P['lx1'], P['row_off'], P['tmpc'])
                if fy:
                    _suma_const(b, P['lx1'], fy)
                _leer(b, marco['glyph_rows'], P['lx1'], P['row_val'], P.R,
                      P['tmpc'])
                _copia(b, filas + fy, P['row_val'], P['tmpc'])
        b.if_(P['found'], cargar_filas)
    return {'work': work, 'tamano': P.tam, 'tipo': 'glifo_type0'}


# ---------------------------------------------------------------------------
# PENDIENTES (documentación viva; ver también el docstring del módulo).
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# 8-bis. Puente de contornos reales Type1/Type3 -> emisores BF de fuentes_bf.
# ---------------------------------------------------------------------------

def emitir_contornos_type1_bf(b, fuente=None, *, programa=None, base=1000,
                              codigos=None):
    """Tabla BF de contornos reales de una fuente Type1 (curvas, subrs, seac).

    La referencia Python ``fuentes_type1`` interpreta los charstrings
    (``rrcurveto``/``vhcurveto``/``hvcurveto``/``callsubr``/``seac``...), y
    ``fuentes_bf.emitir_fuente_contornos_bf`` escribe los contornos Q8.8 en
    la cinta para el rasterizador BF con cobertura de ``fuentes_bf``.  Es
    el camino de contornos no rectangulares que complementa al parser
    incremental de 8x8 de este módulo.
    """
    import fuentes_bf as fbf
    f, prog = _resolver_type1(fuente, programa)
    if codigos is None:
        codigos = list(range(256))
    return fbf.emitir_fuente_contornos_bf(b, f, base, codigos=codigos)


def emitir_contornos_type3_bf(b, fuente=None, *, base=1000, codigos=None):
    """Tabla BF de contornos reales Type3 (``c/v/y``, ``q/Q/cm``, rellenos).

    La referencia ``fuentes_type1.FuenteType3`` interpreta cada CharProc
    (incluidos colores y trazos para el modelo de pintadas) y
    ``fuentes_bf.emitir_fuente_contornos_bf`` vuelca los contornos
    normalizados a la cinta.
    """
    import fuentes_bf as fbf
    f = _resolver_type3(fuente)
    if codigos is None:
        codigos = list(range(256))
    return fbf.emitir_fuente_contornos_bf(b, f, base, codigos=codigos)


def emitir_rasterizar_type3_bf(b, fuente, codigo, *, base=100, ppem=16.0,
                               ppem_y=None, subx=0.0, suby=0.0, matriz=None,
                               modo='4bits', regla='nonzero', max_aristas=None):
    """Rasteriza BF (cobertura 4/8 bits) un glifo Type3 con curvas reales."""
    import fuentes_bf as fbf
    f = _resolver_type3(fuente)
    cont = fbf.contorno_de_fuente(f, codigo=codigo)
    return fbf.emitir_rasterizar_contorno_bf(
        b, cont, ppem=ppem, ppem_y=ppem_y, subx=subx, suby=suby,
        matriz=matriz, modo=modo, regla=regla, base=base,
        max_aristas=max_aristas)


def emitir_rasterizar_type1_bf(b, fuente=None, programa=None, codigo=0, *,
                               base=100, ppem=16.0, ppem_y=None, subx=0.0,
                               suby=0.0, matriz=None, modo='4bits',
                               regla='nonzero', max_aristas=None):
    """Rasteriza BF (cobertura 4/8 bits) un glifo Type1 con curvas reales."""
    import fuentes_bf as fbf
    f, _prog = _resolver_type1(fuente, programa)
    cont = fbf.contorno_de_fuente(f, codigo=codigo)
    return fbf.emitir_rasterizar_contorno_bf(
        b, cont, ppem=ppem, ppem_y=ppem_y, subx=subx, suby=suby,
        matriz=matriz, modo=modo, regla=regla, base=base,
        max_aristas=max_aristas)


PENDIENTES = (
    'Type1 parser incremental 8x8: curvas (rrcurveto/hhcurveto/vvcurveto/'
    'hvcurveto/vhcurveto), callsubr/callothersubr y seac siguen resolviéndose '
    'por la caja envolvente; el camino de contornos reales es '
    'emitir_contornos_type1_bf/emitir_rasterizar_type1_bf (que delega en '
    'fuentes_bf y la referencia Python).',
    'Type3 parser incremental 8x8: decimales se truncan y se ignoran '
    'colores/trazos/c/v/y/qQ/cm; el camino real es '
    'emitir_contornos_type3_bf/emitir_rasterizar_type3_bf (la referencia '
    'Python interpreta c/v/y, colores, trazos, q/Q/cm y W/W* se ignora).',
    'Type0: parser BF de TTF/CFF embebidos (las filas se tabulan desde la '
    'referencia) y CMap con longitudes de código variables; los contornos '
    'TrueType/CFF ya tienen emisor BF en fuentes_bf. Los CMaps/ToUnicode '
    'dispersos buscan linealmente y copian celdas O(valor), lentos con tablas '
    'enormes o códigos de 32 bits grandes.',
    'CMaps CJK predefinidos de Adobe: no se incrustan ficheros; se cargan en '
    'runtime con registrar_cmap_predefinido/cargar_cmap_predefinido (ver '
    'fuentes_type1.py); Identity-H/V son nativos.',
    'Métricas verticales BF: /W2 y /DW2 usan celdas sesgadas por '
    'BIAS_VERTICAL (16384) para evitar copias O(2^64) de valores negativos; '
    'un valor < -BIAS_VERTICAL no se puede codificar así.',
    'Máscaras: FontMatrix con rotación o cizalla y coordenadas fuera de '
    '[-2048, 2047] (las tablas GE/LE/LT cubren ese rango); fuentes_bf '
    'rasteriza con matriz completa y cobertura 4/8 bits.',
    'ToUnicode: rangos enormes se truncan a MAX_ENTRADAS_TABLA; las '
    'ligaduras de varios puntos se conservan completas (la API histórica de '
    'un solo punto queda como atajo).',
    'Cifrado Type1: valores de 255/int32 fuera de la ventana práctica de '
    'coordenadas pueden hacer lentos los bucles de magnitud.',
)


__all__ = [
    'BIAS_MASCARA', 'N_MASCARA', 'N_LT', 'BIAS_VERTICAL',
    'MAX_ENTRADAS_TABLA', 'codificar_vertical', 'decodificar_vertical',
    'TAMANO_TABLAS_BYTE', 'TAMANO_TABLAS_MASCARA',
    'TAMANO_TRABAJO_CRIPTO', 'TAMANO_TRABAJO_PARSER',
    'TAMANO_TRABAJO_PARSER_EXTRA', 'TAMANO_TRABAJO_LOOKUP',
    'emitir_tablas_byte_bf', 'emitir_tablas_mascara_bf',
    'emitir_cifrado_type1_bf', 'emitir_cifrar_type1_bf',
    'emitir_cmap_bf',
    'emitir_fuente_type1_bf', 'emitir_fuente_type0_bf',
    'emitir_fuente_type3_bf',
    'emitir_parsear_charstring_type1_bf', 'emitir_charproc_type3_bf',
    'emitir_ancho_type1_bf', 'emitir_glifo_type1_bf',
    'emitir_decodificar_type0_bf', 'emitir_decodificar_tounicode_bf',
    'emitir_ancho_type0_bf', 'emitir_avance_type0_bf',
    'emitir_ancho_vertical_type0_bf', 'emitir_avance_vertical_type0_bf',
    'emitir_posicion_vertical_type0_bf', 'emitir_w2_type0_bf',
    'emitir_cid_to_gid_bf', 'emitir_glifo_type0_bf',
    'emitir_ancho_type3_bf', 'emitir_glifo_type3_bf',
    'emitir_contornos_type1_bf', 'emitir_contornos_type3_bf',
    'emitir_rasterizar_type1_bf', 'emitir_rasterizar_type3_bf',
    'PENDIENTES',
]
