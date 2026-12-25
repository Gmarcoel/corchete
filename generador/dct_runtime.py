"""DCTDecode (JPEG baseline y progresivo SOF2) en tiempo de ejecución BF.

Emite un decodificador JPEG 8 bits en Brainfuck puro que lee la cabecera y
los datos entrópicos de la arena de paso 2 del lector (y no de una copia
estática) y escribe las muestras en la salida de imagen (`IMG_BASE +
dst_off`).  La geometría (ancho, alto, componentes, factores de muestreo,
tablas de cuantización y Huffman) se descubre en tiempo de ejecución; no se
fija al generar el programa.

Cobertura:
  - SOI, APPn/COM (se saltan; APP14 Adobe se reconoce para el transform de
    color), DQT 8/16 bits, SOF0/SOF1/SOF2, DHT con ids 0..3 DC/AC, DRI, SOS
    (interleaved completo o no interleaved Ns==1), RST0..RST7, EOI.
  - Baseline SOF0/SOF1: Huffman canónico con LUT de 8 bits + camino lento,
    desescape FF 00, relleno FF, bloques DC/AC (EOB, ZRL, RLE),
    dequantización, IDCT ISLOW entera 8x8 por bloque y volcado directo a la
    salida intercalada con submuestreo por vecino más cercano (factores
    divisibles: 4:4:4, 4:2:2, 4:2:0, 4:4:0, 4:1:1...).
  - Progresivo SOF2: pasadas DC first/refine y AC first/refine (Ss/Se/Ah/Al,
    EOBRUN, ZRL, correcciones de coeficientes) sobre una arena de
    coeficientes (una celda por coeficiente, `mag*2+signo`) alojada en
    `DCT_COEF_LOG`; al final de las pasadas se dequantiza, aplica IDCT ISLOW
    y se vuelca cada bloque.  DRI/RST se reinician también en progresivo.
  - Color: gris (1 comp), RGB crudo/YCbCr (3 comps, ColorTransform o APP14),
    CMYK crudo/YCCK (4 comps).  La conversión YCbCr se hace en una pasada
    final sobre la propia salida intercalada, sin planos de componente.
  - Errores limpios por celda `ERR` (formato/truncado/no soportado); solo
    variantes aritméticas (SOF9..), lossless (SOF3), 12 bits, DNL y SOF2
    cuando `progresivo=False` se rechazan con `ERR != 0` sin escribir salida.
  - Contrato de salida: escribe exactamente `W*H*ncomp` bytes (validado
    contra la celda `total` del lector, `I_TOT`); los accesos de escritura
    se acotan a `total` por construcción.

El código BF usa los intrínsecos canónicos de `inflate.leer_dinamico` /
`escribir_dinamico` (con caída lenta en BF puro), el desplazamiento
aritmético de `indice.descomponer_pow2` para la multiplicación runtime y
para la mitad de la IDCT (`_halve_once` con caída lenta en BF puro).
La región de trabajo vive en celdas lógicas contiguas de paso 2 (como
`ccitt.emitir_ccitt_runtime`), compartiendo el mismo bloque que CCITT en
`lector.py` (los dos decodificadores nunca se ejecutan a la vez).
"""

from __future__ import annotations

import inflate
import jpeg
from bfasm import BF, optimizar_layout as _opt_layout, _desempaquetar_trans
from jpeg import (
    _EmisorJ, _escalares_jpeg, ZIGZAG_A_NATURAL,
    JERR_OK, JERR_FORMATO, JERR_NO_SOPORTADO, JERR_GEOMETRIA,
    JERR_TRUNCADO, _TAB_R_CR, _TAB_G_CB, _TAB_G_CR, _TAB_B_CB,
)

__all__ = [
    'disposicion_runtime', 'tamano_trabajo_runtime',
    'emitir_dct_runtime', 'MAX_ANCHO_RUNTIME',
]

MAX_ANCHO_RUNTIME = 65535
# Arena de coeficientes para JPEG progresivo (SOF2): una celda lógica por
# coeficiente.  Se aloja justo después del bloque de streaming de imágenes
# grandes (STREAM_LAST_LOG = 30 379 332), dentro de la arena de paso 2 y de
# la cinta de 32 M celdas.  El lector pasa las constantes de pdfparse; estos
# valores por defecto coinciden con pdfparse.DCT_COEF_LOG/DCT_COEF_CELDAS.
# Capacidad: cubre el peor caso de una imagen que cabe en IMG_MAX (131 072
# muestras) aunque sea muy estrecha y alta (p. ej. 1 x 131072: los bloques
# 8x8 con relleno pueden superar 8 veces las muestras).
COEF_BASE_DEF = 30_379_396
COEF_CELDAS_DEF = 1_200_000

# Celdas escalares auxiliares propias (además de las de jpeg.py).
_EXTRAS = [
    'SRC_OFF', 'SRC_LEN', 'DST_OFF', 'TOT', 'W_IMG', 'H_IMG', 'NCOMP',
    'HMAX', 'VMAX', 'APP14_T', 'CT_K', 'CT_V', 'TRANS', 'MCU_COLS',
    'MCU_ROWS', 'AXI', 'AXV', 'AXT', 'RT0', 'PPM', 'PPS', 'STD_T',
    'AC_T2', 'STQ_C', 'KX_C', 'KY_C', 'QT_BASE', 'ZERO', 'SC_Y', 'SC_X',
    'SC_SX', 'SC_SY', 'SC_XS', 'SC_YS', 'SC_DX', 'SC_DY', 'SC_XX',
    'SC_YY', 'SC_ROW', 'SC_OFF', 'SAMP', 'SC_KX', 'SC_KY', 'SC_C1',
    'SC_C2', 'PROD_BYTES', 'PIXELS', 'M_ANCHOR', 'M_A', 'M_B', 'M_Q',
    'M_REM', 'M_K', 'M_FLAG', 'M_LESS', 'M_GE', 'M_T1', 'M_T2', 'M_T3',
    'M_T4', 'DIV_R', 'DIV_D', 'DIV_FLAG', 'DIV_Q2', 'DIV_LT', 'DIV_W',
    'TL_2L', 'TL_SUM', 'CID_TMP', 'CMP_C', 'CMP_OK', 'CMP_NO', 'LIM_TMP',
    'IDX_I', 'PIX_I', 'PIX_OFF', 'CT_C0', 'CT_C1', 'CT_C2', 'CT_C3',
    'CT_R', 'CT_G', 'CT_B', 'CT_SUM', 'DRI_TMP', 'RST_I', 'BCTR', 'X47', 'X53',
    # Progresivo (SOF2): almacenamiento de coeficientes y refinamiento.
    'PG_PROG', 'PG_ISBASE', 'PG_ZERO', 'PG_TOTAL', 'PG_C', 'PG_I', 'PG_J',
    'PG_K', 'PG_R', 'PG_S', 'PG_RS', 'PG_SYM', 'PG_MAG', 'PG_SGN',
    'PG_VAL', 'PG_T0', 'PG_T1', 'PG_T2', 'PG_T3', 'PG_T4', 'PG_T5',
    'PG_T6', 'PG_T7', 'PG_T8', 'PG_T9', 'PG_T10', 'PG_T11', 'PG_T12',
    'PG_IDX', 'PG_NAT', 'PG_BX', 'PG_BY', 'PG_BLKX', 'PG_BLKY',
    'PG_BX0', 'PG_BY0', 'PG_HCNT', 'PG_VCNT', 'PG_LIMX', 'PG_LIMY',
    'PG_MCUX', 'PG_MCUY', 'PG_EOBRUN', 'PG_HASNEW', 'PG_NEWM', 'PG_NEWS',
    'PG_EOB', 'PG_POW', 'PG_BIT', 'PG_COND', 'PG_COND2', 'PG_COND3',
    'PG_COND4', 'PG_FLAG', 'PG_FOUND', 'PG_CIDX', 'PG_I2', 'PG_KEND',
    'PG_BLOCK', 'PG_BLOCKS', 'PG_COEFN', 'PG_Q', 'PG_CM', 'PG_CS', 'PG_ONE',
    # Temporales del desplazamiento intrínseco (mitad rápida O(1) en bf2c
    # con caída lenta en BF puro) que acelera IDCT y coeficientes SOF2.
    'FH_ANCHOR', 'FH_Q', 'FH_REM', 'FH_K', 'FH_FLAG', 'FH_LESS', 'FH_GE',
    'FH_T1', 'FH_T2', 'FH_T3', 'FH_T4',
]
# Banderas de anidamiento del emisor (el decodificador anida bastantes
# bucles/ifs al emitir; jpeg.py usa 24 K y aquí se amplían).
_EXTRAS += ['K%d' % i for i in range(24, 224)]

_ARRAYS = [
    ('QT', 256),
    ('ZIG', 64),
    ('CMAG', 64), ('CSGN', 64), ('TMAG', 64), ('TSGN', 64), ('B64', 64),
    ('TL_LUTLEN', 2048), ('TL_LUTSYM', 2048), ('TL_VAL', 2048),
    ('TL_COUNTS', 128), ('TL_FIRST', 136), ('TL_NEXT', 136),
    ('TL_VBASE', 136),
    ('BITS', 32),
    ('LUTRCR', 256), ('LUTGCB', 256), ('LUTGCR', 256), ('LUTBCB', 256),
    ('SOFID', 4), ('SOFH', 4), ('SOFV', 4), ('SOFTQ', 4),
    ('SOFKX', 4), ('SOFKY', 4),
    ('SCANDC', 4), ('SCANAC', 4), ('PM', 4), ('PS', 4),
    ('QSEEN', 4), ('HSEEN', 8), ('CDEC', 4),
    # Progresivo: rejilla de bloques por componente y base en la arena de
    # coeficientes (una celda por coeficiente, codificado mag*2+signo).
    # BKW x BKH son los que se ven; BKS, los que ocupa una fila contando los
    # de relleno que traen las pasadas entrelazadas.
    ('BKW', 4), ('BKH', 4), ('BKS', 4), ('COFBASE', 4),
]


def disposicion_runtime(work=0):
    """Mapa lógico de celdas del decodificador DCT runtime (paso 2).

    Escalares al principio y matrices contiguas a continuación; todas dentro
    de la región de paso 2 `work..work+TAM_TRABAJO`.  Devuelve el layout
    `C` con direcciones de escalares, `C['B'][nombre]`/`C['N'][nombre]` de
    las matrices, y `TAM_TRABAJO`.
    """
    work = int(work)
    C = {'work': work, 'R': work, 'cap': 0, 'B': {}, 'N': {}, 'COR': {},
         'TMPA': {}, 'L': {}}
    nombres = list(_escalares_jpeg()) + list(_EXTRAS)
    assert len(nombres) == len(set(nombres)), 'escalares DCT duplicados'
    addr = work + 1
    for n in nombres:
        C[n] = addr
        addr += 1
    for nombre, tam in _ARRAYS:
        C['B'][nombre] = addr
        C['L'][nombre] = addr
        C['N'][nombre] = tam
        C['COR'][nombre] = addr
        C['TMPA'][nombre] = addr
        addr += tam
    C['_todos_escalares'] = nombres
    C['TAM_TRABAJO'] = addr - work
    return C


def tamano_trabajo_runtime(work=0):
    return disposicion_runtime(work=work)['TAM_TRABAJO']


_PERM_CACHE = {}


def _layout_optimo(work):
    """Layout con escalares permutados para acortar saltos del puntero.

    Emite una pasada de grabación en un BF `solo=True` (solo registra las
    transiciones del puntero entre celdas), ordena los escalares de la
    región con `bfasm.optimizar_layout` y conserva las bases de las matrices
    (el número de escalares no cambia).  Se cachea por `work`.
    """
    if work in _PERM_CACHE:
        return _PERM_CACHE[work]
    C0 = disposicion_runtime(work=work)
    nombres = list(C0['_todos_escalares'])
    lo = work + 1
    hi = lo + len(nombres)
    # Grabador: sus transiciones son las del código emitido.
    rec = BF(solo=True)
    dummy = hi + 5000
    params_dummy = {k: dummy for k in (
        'src_off', 'src_len', 'dst_off', 'total', 'w', 'h', 'ncomp',
        'ct_known', 'ct_val')}
    E = _EmisorDCT(rec, C0, src_base=dummy, dst_base=dummy,
                   out_len=dummy, src_menos_uno=True)
    E.arrancar(params_dummy)
    aristas = {}
    for u, v, w in _desempaquetar_trans(rec.trans):
        if lo <= u < hi and lo <= v < hi and u != v:
            if u > v:
                u, v = v, u
            aristas[(u, v)] = aristas.get((u, v), 0) + w
    # Convertir a nombres para optimizar sobre un índice 0..ns-1.
    idx_de = {addr: i for i, addr in enumerate(C0[n] for n in nombres)}
    trans = {}
    for (u, v), w in aristas.items():
        trans[(idx_de[u], idx_de[v])] = w
    if trans:
        pos = _opt_layout(trans, pasadas_espectrales=120,
                          pasadas_locales=40)
    else:
        pos = {}
    # Si no hay optimizador disponible, orden natural.
    if not pos:
        orden = list(range(len(nombres)))
    else:
        orden = sorted(range(len(nombres)),
                       key=lambda i: pos.get(i, len(nombres) + i))
    C = dict(C0)
    for p, i in enumerate(orden):
        C[nombres[i]] = lo + p
    C['_todos_escalares'] = nombres
    _PERM_CACHE[work] = C
    return C


class _EmisorDCT(_EmisorJ):
    """Emisor BF del decodificador JPEG baseline con geometría runtime."""

    def __init__(self, b, C, *, src_base, dst_base, out_len,
                 src_menos_uno=True, coef_base=COEF_BASE_DEF,
                 coef_cap=COEF_CELDAS_DEF, progresivo=True):
        super().__init__(b, C, 0, C['SRC_LEN'], 0, out_len)
        self.F = jpeg._PoolJ([C['K%d' % i] for i in range(224)])
        self.src_base = int(src_base)
        self.dst_base = int(dst_base)
        self.src_menos_uno = bool(src_menos_uno)
        self.coef_base = int(coef_base)
        self.coef_cap = int(coef_cap)
        self.progresivo = bool(progresivo)
        self.in_cells = {}

    # ------------------------------------------------------------------
    # E/S dinámica sobre la arena de paso 2 (misma convención que ccitt)
    # ------------------------------------------------------------------
    def _halve_once(self, val, q):
        """Mitad rápida: q = floor(val/2), val = 0.

        Misma semántica que jpeg._EmisorJ._halve_once (el cociente queda en
        `q` y `val` a cero), pero usando el intrínseco de desplazamiento de
        indice.descomponer_pow2: O(1) en bf2c y resta repetida (BF puro) en
        el intérprete genérico.  Acelera la IDCT signo-magnitud y la lectura
        de coeficientes progresivos, que antes recorrían O(valor) celdas.
        """
        C = self.C
        b = self.b
        assert val != q
        b.clear(C['FH_ANCHOR'])
        jpeg.indice.descomponer_pow2(
            b, anchor=C['FH_ANCHOR'], shift=1, val=val,
            q=C['FH_Q'], rem=C['FH_REM'], kcell=C['FH_K'],
            flag=C['FH_FLAG'], less=C['FH_LESS'], ge=C['FH_GE'],
            t1=C['FH_T1'], t2=C['FH_T2'], t3=C['FH_T3'], t4=C['FH_T4'])
        self.copiar(q, C['FH_Q'])
        b.clear(C['FH_REM'])
        b.clear(val)

    def _leer_arena(self, base_log, idx_cell, out):
        C = self.C
        b = self.b
        b.clear(C['RT0'])
        b.clear(C['AXI'])
        b.clear(C['AXV'])
        b.clear(C['AXT'])
        b.copy(idx_cell, C['AXI'], C['RT0'])
        inflate.leer_dinamico(b, base_log, C['AXI'], C['AXV'], C['AXT'])
        b.clear(out)
        b.copy(C['AXV'], out, C['RT0'])
        b.clear(C['AXV'])
        b.clear(C['AXI'])

    def _escribir_arena(self, base_log, idx_cell, val_cell):
        C = self.C
        b = self.b
        b.clear(C['RT0'])
        b.clear(C['AXI'])
        b.clear(C['AXV'])
        b.clear(C['AXT'])
        b.copy(idx_cell, C['AXI'], C['RT0'])
        b.copy(val_cell, C['AXV'], C['RT0'])
        inflate.escribir_dinamico(b, base_log, C['AXI'], C['AXV'], C['AXT'])
        b.clear(C['AXV'])
        b.clear(C['AXI'])

    def _leer_src(self, idx_cell, out):
        C = self.C
        b = self.b
        b.clear(C['RT0'])
        b.clear(C['AXI'])
        b.clear(C['AXV'])
        b.clear(C['AXT'])
        b.copy(C['SRC_OFF'], C['AXI'], C['RT0'])
        b.copy(idx_cell, C['AXI'], C['RT0'])
        inflate.leer_dinamico(b, self.src_base, C['AXI'], C['AXV'], C['AXT'])
        if self.src_menos_uno:
            b.sub(C['AXV'], 1)
        b.clear(out)
        b.copy(C['AXV'], out, C['RT0'])
        b.clear(C['AXV'])
        b.clear(C['AXI'])

    def _escribir_dst(self, idx_cell, val_cell):
        C = self.C
        b = self.b
        b.clear(C['RT0'])
        b.clear(C['AXI'])
        b.clear(C['AXV'])
        b.clear(C['AXT'])
        b.copy(C['DST_OFF'], C['AXI'], C['RT0'])
        b.copy(idx_cell, C['AXI'], C['RT0'])
        b.copy(val_cell, C['AXV'], C['RT0'])
        inflate.escribir_dinamico(b, self.dst_base, C['AXI'], C['AXV'],
                                  C['AXT'])
        b.clear(C['AXV'])
        b.clear(C['AXI'])

    def _leer_dst(self, idx_cell, out):
        C = self.C
        b = self.b
        b.clear(C['RT0'])
        b.clear(C['AXI'])
        b.clear(C['AXV'])
        b.clear(C['AXT'])
        b.copy(C['DST_OFF'], C['AXI'], C['RT0'])
        b.copy(idx_cell, C['AXI'], C['RT0'])
        inflate.leer_dinamico(b, self.dst_base, C['AXI'], C['AXV'], C['AXT'])
        b.clear(out)
        b.copy(C['AXV'], out, C['RT0'])
        b.clear(C['AXV'])
        b.clear(C['AXI'])

    def leer_buf(self, basebuf, idx, out):
        self._leer_src(idx, out)

    def escribir_buf(self, basebuf, idx, val):
        self._escribir_dst(idx, val)

    def leer_arr(self, nombre, idx, out):
        self._leer_arena(self.C['B'][nombre], idx, out)

    def escribir_arr(self, nombre, idx, val):
        self._escribir_arena(self.C['B'][nombre], idx, val)

    # ------------------------------------------------------------------
    # Inicialización
    # ------------------------------------------------------------------
    def init_estado(self):
        C = self.C
        b = self.b
        for nombre in C['_todos_escalares']:
            b.clear(C[nombre])
        b.clear(self.out_len)

    def init_tabla_fisica(self, nombre, valores):
        C = self.C
        b = self.b
        if b.solo:
            return
        base = C['B'][nombre]
        for i, val in enumerate(valores):
            val = int(val)
            assert 0 <= val <= 2000, (nombre, i, val)
            a = base + i
            b.at(a)
            b.clear(a)
            if val:
                b.add(a, val)

    def _cero_arr(self, nombre, n):
        b = self.b
        if b.solo:
            return
        base = self.C['B'][nombre]
        for i in range(n):
            a = base + i
            b.at(a)
            b.clear(a)

    def init_tablas(self):
        self.init_tabla_fisica('ZIG', list(ZIGZAG_A_NATURAL))
        self.init_tabla_fisica('LUTRCR', [v + 256 for v in _TAB_R_CR])
        self.init_tabla_fisica('LUTGCB', [v + 256 for v in _TAB_G_CB])
        self.init_tabla_fisica('LUTGCR', [v + 256 for v in _TAB_G_CR])
        self.init_tabla_fisica('LUTBCB', [v + 256 for v in _TAB_B_CB])
        self._cero_arr('QSEEN', 4)
        self._cero_arr('HSEEN', 8)
        self._cero_arr('CDEC', 4)
        self._cero_arr('BKW', 4)
        self._cero_arr('BKH', 4)
        self._cero_arr('BKS', 4)
        self._cero_arr('COFBASE', 4)

    # ------------------------------------------------------------------
    # Utilidades runtime
    # ------------------------------------------------------------------
    def _err_si_cero(self, cell, code):
        C = self.C
        self.es_cero(cell, C['CMP_OK'])
        self.err_si(C['CMP_OK'], code)

    def _err_si_no_lt(self, cell, k, code):
        C = self.C
        self.poner(C['CMP_C'], k)
        self.lt(cell, C['CMP_C'], C['CMP_OK'])
        self.es_cero(C['CMP_OK'], C['CMP_NO'])
        self.err_si(C['CMP_NO'], code)

    def _err_si_no_cero(self, cell, code):
        C = self.C
        self.no_cero(cell, C['CMP_NO'])
        self.err_si(C['CMP_NO'], code)

    def _err_si_distinto_celda(self, a, bcell, code):
        C = self.C
        self.igual_celda(a, bcell, C['CMP_OK'])
        self.es_cero(C['CMP_OK'], C['CMP_NO'])
        self.err_si(C['CMP_NO'], code)

    def _bucle_lt(self, a_cell, b_cell, body):
        f = self.F.push()
        self.cond_lt_err(a_cell, b_cell, f)

        def paso():
            body()
            self.cond_lt_err(a_cell, b_cell, f)
        self.b.while_(f, paso)
        self.F.pop(f)

    def _bucle_lt_plano(self, a_cell, b_cell, body):
        f = self.F.push()
        self.lt(a_cell, b_cell, f)

        def paso():
            body()
            self.lt(a_cell, b_cell, f)
        self.b.while_(f, paso)
        self.F.pop(f)

    def _mul_var(self, dst, a, b_cell):
        """dst = a * b_cell (runtime, O(log) con descomponer_pow2)."""
        C = self.C
        b = self.b
        self.copiar(C['M_A'], a)
        self.copiar(C['M_B'], b_cell)
        self.poner(dst, 0)
        self.poner(C['M_ANCHOR'], 0)

        def cond(f):
            self.no_cero(C['M_B'], f)

        def paso():
            b.clear(C['M_Q'])
            b.clear(C['M_REM'])
            jpeg.indice.descomponer_pow2(
                b, anchor=C['M_ANCHOR'], shift=1, val=C['M_B'],
                q=C['M_Q'], rem=C['M_REM'], kcell=C['M_K'],
                flag=C['M_FLAG'], less=C['M_LESS'], ge=C['M_GE'],
                t1=C['M_T1'], t2=C['M_T2'], t3=C['M_T3'], t4=C['M_T4'])
            self.si(C['M_REM'], lambda: self.sumar(dst, C['M_A']))
            self.copiar(C['M_B'], C['M_Q'])
            self.doble(C['M_A'])
        self.mientras(cond, paso)

    def _div_exacta(self, q_out, rem_out, num_cell, den_cell):
        """q_out = num // den, rem_out = num % den (den > 0); preserva."""
        C = self.C
        self.es_cero(den_cell, C['DIV_FLAG'])

        def den_cero():
            self.poner(C['ERR'], JERR_FORMATO)
            self.poner(q_out, 0)
            self.poner(rem_out, 0)

        def den_ok():
            self.copiar(C['DIV_W'], num_cell)
            self.poner(C['DIV_Q2'], 0)
            # while rem >= den: rem -= den; q++
            def recomputar(f):
                self.lt(C['DIV_W'], den_cell, C['DIV_LT'])
                self.es_cero(C['DIV_LT'], f)

            def paso():
                self.restar(C['DIV_W'], den_cell)
                self.sumar_const(C['DIV_Q2'], 1)

            self.mientras(recomputar, paso)
            self.copiar(q_out, C['DIV_Q2'])
            self.copiar(rem_out, C['DIV_W'])
        self.si_celda(C['DIV_FLAG'], den_cero, den_ok)

    def _div_ceil(self, dst, num_cell, den_cell):
        """dst = ceil(num/den), num>=0, den>0."""
        C = self.C
        self.es_cero(den_cell, C['DIV_FLAG'])

        def den_cero():
            self.poner(C['ERR'], JERR_FORMATO)
            self.poner(dst, 0)

        def den_ok():
            # padded = num + den - 1
            self.copiar(C['DIV_R'], num_cell)
            self.sumar(C['DIV_R'], den_cell)
            self.restar_const(C['DIV_R'], 1)
            self.poner(C['DIV_Q2'], 0)

            def recomputar(f):
                self.lt(C['DIV_R'], den_cell, C['DIV_LT'])
                self.es_cero(C['DIV_LT'], f)

            def paso():
                self.restar(C['DIV_R'], den_cell)
                self.sumar_const(C['DIV_Q2'], 1)
            self.mientras(recomputar, paso)
            self.copiar(dst, C['DIV_Q2'])
        self.si_celda(C['DIV_FLAG'], den_cero, den_ok)

    # ------------------------------------------------------------------
    # Cabeceras en runtime
    # ------------------------------------------------------------------
    def parse_dri(self):
        C = self.C
        self.iniciar_segmento()
        self.cab_u16(C['DRI'])
        self.saltar_segmento()

    def parse_sof(self, prog=False):
        C = self.C
        if prog and not self.progresivo:
            self.poner(C['ERR'], JERR_NO_SOPORTADO)
            return
        self.poner(C['PG_PROG'], 1 if prog else 0)
        self.iniciar_segmento()
        self.cab_byte(C['PREC'])
        self.err_si_distinto(C['PREC'], 8, JERR_NO_SOPORTADO)
        self.cab_u16(C['H_STREAM'])
        self.cab_u16(C['W_STREAM'])
        self.cab_byte(C['NF_STREAM'])
        self._err_si_cero(C['W_STREAM'], JERR_FORMATO)
        self._err_si_cero(C['H_STREAM'], JERR_FORMATO)
        # Dimensiones y componentes deben coincidir con el diccionario PDF.
        self._err_si_distinto_celda(C['W_STREAM'], C['W_IMG'],
                                    JERR_GEOMETRIA)
        self._err_si_distinto_celda(C['H_STREAM'], C['H_IMG'],
                                    JERR_GEOMETRIA)
        self._err_si_distinto_celda(C['NF_STREAM'], C['NCOMP'],
                                    JERR_GEOMETRIA)
        # NF en {1,3,4}
        self.poner(C['HMAX'], 0)
        self.poner(C['VMAX'], 0)
        self.poner(C['IDX_I'], 0)

        def cuerpo():
            # cid
            self.cab_byte(C['CID_TMP'])
            self.escribir_arr('SOFID', C['IDX_I'], C['CID_TMP'])
            # H/V
            self.cab_byte(C['BYTE_A'])
            self.div16(C['TC'], C['TH'], C['BYTE_A'])
            self._err_si_cero(C['TC'], JERR_FORMATO)
            self._err_si_cero(C['TH'], JERR_FORMATO)
            self._err_si_no_lt(C['TC'], 5, JERR_FORMATO)
            self._err_si_no_lt(C['TH'], 5, JERR_FORMATO)
            # Tq
            self.cab_byte(C['TQ'])
            self._err_si_no_lt(C['TQ'], 4, JERR_NO_SOPORTADO)
            # guardar
            self.escribir_arr('SOFH', C['IDX_I'], C['TC'])
            self.escribir_arr('SOFV', C['IDX_I'], C['TH'])
            self.escribir_arr('SOFTQ', C['IDX_I'], C['TQ'])
            # HMAX = max
            self.lt(C['HMAX'], C['TC'], C['CMP_OK'])
            self.si(C['CMP_OK'], lambda: self.copiar(C['HMAX'], C['TC']))
            self.lt(C['VMAX'], C['TH'], C['CMP_OK'])
            self.si(C['CMP_OK'], lambda: self.copiar(C['VMAX'], C['TH']))
            self.sumar_const(C['IDX_I'], 1)

        self._bucle_lt(C['IDX_I'], C['NF_STREAM'], cuerpo)
        self.poner(C['SOF_VISTO'], 1)

        # Tras leer todos los componentes: validar factores divisibles y
        # calcular KX=Hmax/Hi, KY=Vmax/Vi por componente.
        self.poner(C['IDX_I'], 0)

        def cuerpo_factores():
            self.leer_arr('SOFH', C['IDX_I'], C['KX_C'])
            self.leer_arr('SOFV', C['IDX_I'], C['KY_C'])
            self._err_si_cero(C['KX_C'], JERR_FORMATO)
            self._err_si_cero(C['KY_C'], JERR_FORMATO)
            # q = HMAX / KX_C exacto
            self._div_exacta(C['DIV_Q'], C['DIV_R'], C['HMAX'],
                             C['KX_C'])
            self._err_si_no_cero(C['DIV_R'], JERR_NO_SOPORTADO)
            self.poner(C['X50'], 0)
            self.escribir_arr('SOFKX', C['IDX_I'], C['DIV_Q'])
            # q = VMAX / KY_C exacto
            self._div_exacta(C['DIV_Q'], C['DIV_R'], C['VMAX'],
                             C['KY_C'])
            self._err_si_no_cero(C['DIV_R'], JERR_NO_SOPORTADO)
            self.escribir_arr('SOFKY', C['IDX_I'], C['DIV_Q'])
            self.sumar_const(C['IDX_I'], 1)

        self._bucle_lt(C['IDX_I'], C['NF_STREAM'], cuerpo_factores)

        # mcu_cols = ceil(W / (8*Hmax)); mcu_rows = ceil(H / (8*Vmax))
        self.copiar(C['DIV_D'], C['HMAX'])
        for _ in range(3):
            self.doble(C['DIV_D'])
        self._div_ceil(C['MCU_COLS'], C['W_IMG'], C['DIV_D'])
        self.copiar(C['DIV_D'], C['VMAX'])
        for _ in range(3):
            self.doble(C['DIV_D'])
        self._div_ceil(C['MCU_ROWS'], C['H_IMG'], C['DIV_D'])
        if prog:
            self._preparar_coefs()

    def _preparar_coefs(self):
        """Calcula BKW/BKH/COFBASE por componente y pone a cero la arena de
        coeficientes (sólo SOF2)."""
        C = self.C
        self.poner(C['PG_TOTAL'], 0)
        for i in range(4):
            self.poner(C['PG_ZERO'], 0)
            self.escribir_arr('BKW', i, C['PG_ZERO'])
            self.escribir_arr('BKH', i, C['PG_ZERO'])
            self.escribir_arr('COFBASE', i, C['PG_ZERO'])
        self.poner(C['PG_I'], 0)

        def cond(f):
            self.cond_lt_err(C['PG_I'], C['NCOMP'], f)

        def cuerpo():
            self.leer_arr('SOFKX', C['PG_I'], C['PG_T0'])
            self.leer_arr('SOFKY', C['PG_I'], C['PG_T1'])
            self._err_si_cero(C['PG_T0'], JERR_FORMATO)
            self._err_si_cero(C['PG_T1'], JERR_FORMATO)
            # BKW = ceil(W / (8*KX))
            self.copiar(C['PG_T2'], C['PG_T0'])
            for _ in range(3):
                self.doble(C['PG_T2'])
            self._div_ceil(C['PG_T3'], C['W_IMG'], C['PG_T2'])
            self.escribir_arr('BKW', C['PG_I'], C['PG_T3'])
            # BKH = ceil(H / (8*KY))
            self.copiar(C['PG_T2'], C['PG_T1'])
            for _ in range(3):
                self.doble(C['PG_T2'])
            self._div_ceil(C['PG_T4'], C['H_IMG'], C['PG_T2'])
            self.escribir_arr('BKH', C['PG_I'], C['PG_T4'])
            # BKS = MCU_COLS*H ; celdas = BKS*MCU_ROWS*V*64
            self.leer_arr('SOFH', C['PG_I'], C['PG_T5'])
            self._mul_var(C['PG_T3'], C['MCU_COLS'], C['PG_T5'])
            self.escribir_arr('BKS', C['PG_I'], C['PG_T3'])
            self.leer_arr('SOFV', C['PG_I'], C['PG_T5'])
            self._mul_var(C['PG_T4'], C['MCU_ROWS'], C['PG_T5'])
            self._mul_var(C['PG_T5'], C['PG_T3'], C['PG_T4'])
            for _ in range(6):
                self.doble(C['PG_T5'])
            # COFBASE[i] = PG_TOTAL ; PG_TOTAL += celdas
            self.escribir_arr('COFBASE', C['PG_I'], C['PG_TOTAL'])
            self.sumar(C['PG_TOTAL'], C['PG_T5'])
            self.sumar_const(C['PG_I'], 1)
        self.mientras(cond, cuerpo)
        # capacidad de la arena de coeficientes (construida con dobles para
        # no emitir un literal enorme en BF)
        self.poner(C['PG_T6'], 1)
        cap = int(self.coef_cap)
        nbits = max(1, cap.bit_length())
        # construir exactamente cap si es potencia de dos; en otro caso
        # construir el mayor valor <= cap por bits (1..cap).
        self.poner(C['PG_T6'], 0)
        for bit in bin(cap)[2:]:
            self.doble(C['PG_T6'])
            if bit == '1':
                self.sumar_const(C['PG_T6'], 1)
        self.lt(C['PG_T6'], C['PG_TOTAL'], C['CMP_OK'])
        self.err_si(C['CMP_OK'], JERR_NO_SOPORTADO)
        # poner a cero los coeficientes usados (PG_TOTAL celdas)
        self.poner(C['PG_ZERO'], 0)
        self.poner(C['PG_I'], 0)

        def cond_z(f):
            self.cond_lt_err(C['PG_I'], C['PG_TOTAL'], f)

        def cuerpo_z():
            self._escribir_arena(self.coef_base, C['PG_I'], C['PG_ZERO'])
            self.sumar_const(C['PG_I'], 1)
        self.mientras(cond_z, cuerpo_z)

    def _cuerpos_marcador(self):
        C = self.C

        def sof():
            self.parse_sof(False)

        def sof_prog():
            self.parse_sof(True)

        def dqt():
            self.parse_dqt()

        def dht():
            self.parse_dht()

        def dri():
            self.parse_dri()

        def sos():
            self.parse_sos()

        def eoi():
            self.poner(C['FIN'], 1)

        def no_soportado():
            self.poner(C['ERR'], JERR_NO_SOPORTADO)
            self.poner(C['FIN'], 1)

        sof2 = sof_prog if self.progresivo else no_soportado
        return [
            (0xC0, sof), (0xC1, sof),
            (0xDB, dqt), (0xC4, dht), (0xDD, dri), (0xDA, sos),
            (0xD9, eoi),
            (0xC2, sof2), (0xC3, no_soportado),
            (0xC5, no_soportado), (0xC6, no_soportado),
            (0xC7, no_soportado), (0xC9, no_soportado),
            (0xCA, no_soportado), (0xCB, no_soportado),
            (0xCC, no_soportado), (0xCD, no_soportado),
            (0xCE, no_soportado), (0xCF, no_soportado),
        ]

    def parse_dqt(self):
        C = self.C
        self.iniciar_segmento()

        def cond(f):
            self.cond_lt_err(C['POS'], C['SEG_FIN'], f)

        def paso():
            self.cab_byte(C['VAL_B'])
            self.div16(C['PQ'], C['TQ'], C['VAL_B'])
            self._err_si_no_lt(C['PQ'], 2, JERR_FORMATO)
            self._err_si_no_lt(C['TQ'], 4, JERR_FORMATO)
            self.poner(C['T_J'], 0)
            self.poner(C['T_R'], 64)
            self.poner(C['X50'], 1024)

            def cond_k(fk):
                self.cond_lt_err(C['T_J'], C['T_R'], fk)

            def paso_k():
                # pq==0 -> 8 bits; si no, 16 bits
                self.es_cero(C['PQ'], C['CMP_OK'])
                def ocho():
                    self.cab_byte(C['VAL_C'])
                def dieciseis():
                    self.cab_u16(C['VAL_C'])
                self.si_celda(C['CMP_OK'], ocho, dieciseis)
                self._err_si_cero(C['VAL_C'], JERR_FORMATO)
                self._err_si_no_lt(C['VAL_C'], 1024, JERR_FORMATO)
                self.leer_arr('ZIG', C['T_J'], C['VAL_D'])
                self.copiar(C['X51'], C['TQ'])
                for _ in range(6):
                    self.doble(C['X51'])
                self.sumar(C['X51'], C['VAL_D'])
                self.escribir_arr('QT', C['X51'], C['VAL_C'])
                self.sumar_const(C['T_J'], 1)
            self.mientras(cond_k, paso_k)
            # marcar tabla de cuantización vista
            self.poner(C['X52'], 1)
            self.escribir_arr('QSEEN', C['TQ'], C['X52'])

        self.mientras(cond, paso)

    def construir_tabla(self, t_cell):
        C = self.C
        if t_cell != C['T_IDX']:
            self.copiar(C['T_IDX'], t_cell)
        self.copiar(C['T_256'], C['T_IDX'])
        for _ in range(8):
            self.doble(C['T_256'])
        self.copiar(C['T_16'], C['T_IDX'])
        for _ in range(4):
            self.doble(C['T_16'])
        self.copiar(C['T_17'], C['T_IDX'])
        for _ in range(4):
            self.doble(C['T_17'])
        self.sumar(C['T_17'], C['T_IDX'])
        # limpiar LUTLEN[t*256 .. +255]
        self.poner(C['T_J'], 0)
        self.poner(C['T_R'], 256)

        def cond_limpiar(f):
            self.cond_lt_err(C['T_J'], C['T_R'], f)

        def paso_limpiar():
            self.copiar(C['T_TMP'], C['T_256'])
            self.sumar(C['T_TMP'], C['T_J'])
            self.poner(C['X50'], 0)
            self.escribir_arr('TL_LUTLEN', C['T_TMP'], C['X50'])
            self.sumar_const(C['T_J'], 1)
        self.mientras(cond_limpiar, paso_limpiar)
        self.poner(C['T_CODE'], 0)
        self.poner(C['T_K'], 0)
        self.poner(C['T_L'], 1)
        self.poner(C['T_LIM'], 17)
        self.poner(C['TL_2L'], 1)

        def cond_l(f):
            self.cond_lt_err(C['T_L'], C['T_LIM'], f)

        def paso_l():
            self.copiar(C['T_TMP'], C['T_16'])
            self.sumar(C['T_TMP'], C['T_L'])
            self.restar_const(C['T_TMP'], 1)
            self.leer_arr('TL_COUNTS', C['T_TMP'], C['T_NL'])
            # 2^l
            self.doble(C['TL_2L'])
            # validar T_CODE + T_NL <= 2^l (código canónico no desbordado)
            self.copiar(C['TL_SUM'], C['T_CODE'])
            self.sumar(C['TL_SUM'], C['T_NL'])
            self.lt(C['TL_2L'], C['TL_SUM'], C['CMP_OK'])
            self.err_si(C['CMP_OK'], JERR_FORMATO)
            self.copiar(C['T_TMP'], C['T_17'])
            self.sumar(C['T_TMP'], C['T_L'])
            self.escribir_arr('TL_FIRST', C['T_TMP'], C['T_CODE'])
            self.copiar(C['T_TMP2'], C['T_CODE'])
            self.sumar(C['T_TMP2'], C['T_NL'])
            self.escribir_arr('TL_NEXT', C['T_TMP'], C['T_TMP2'])
            self.escribir_arr('TL_VBASE', C['T_TMP'], C['T_K'])
            self.poner(C['X8'], 9)
            self.lt(C['T_L'], C['X8'], C['X9'])

            def rellenar():
                self.poner(C['T_SHIFT'], 8)
                self.restar(C['T_SHIFT'], C['T_L'])
                self.poner(C['T_REPS'], 1)
                self.copiar(C['T_CNT'], C['T_SHIFT'])

                def cond_rep(fr):
                    self.no_cero(C['T_CNT'], fr)

                def paso_rep():
                    self.restar_const(C['T_CNT'], 1)
                    self.doble(C['T_REPS'])
                self.mientras(cond_rep, paso_rep)
                self.poner(C['T_J'], 0)

                def cond_j(fj):
                    self.cond_lt_err(C['T_J'], C['T_NL'], fj)

                def paso_j():
                    self.copiar(C['T_TMP2'], C['T_256'])
                    self.sumar(C['T_TMP2'], C['T_K'])
                    self.sumar(C['T_TMP2'], C['T_J'])
                    self.leer_arr('TL_VAL', C['T_TMP2'], C['T_SYM'])
                    self.copiar(C['T_CODEJ'], C['T_CODE'])
                    self.sumar(C['T_CODEJ'], C['T_J'])
                    self.copiar(C['T_CNT'], C['T_SHIFT'])

                    def cond_sh(fs):
                        self.no_cero(C['T_CNT'], fs)

                    def paso_sh():
                        self.restar_const(C['T_CNT'], 1)
                        self.doble(C['T_CODEJ'])
                    self.mientras(cond_sh, paso_sh)
                    self.poner(C['T_R'], 0)

                    def cond_r(fr):
                        self.cond_lt_err(C['T_R'], C['T_REPS'], fr)

                    def paso_r():
                        self.copiar(C['T_TMP2'], C['T_256'])
                        self.sumar(C['T_TMP2'], C['T_CODEJ'])
                        self.sumar(C['T_TMP2'], C['T_R'])
                        self.escribir_arr('TL_LUTLEN', C['T_TMP2'],
                                          C['T_L'])
                        self.escribir_arr('TL_LUTSYM', C['T_TMP2'],
                                          C['T_SYM'])
                        self.sumar_const(C['T_R'], 1)
                    self.mientras(cond_r, paso_r)
                    self.sumar_const(C['T_J'], 1)
                self.mientras(cond_j, paso_j)
            self.si(C['X9'], rellenar)
            self.sumar(C['T_CODE'], C['T_NL'])
            self.doble(C['T_CODE'])
            self.sumar(C['T_K'], C['T_NL'])
            self.sumar_const(C['T_L'], 1)
        self.mientras(cond_l, paso_l)

    def parse_dht(self):
        C = self.C
        self.iniciar_segmento()

        def cond(f):
            self.cond_lt_err(C['POS'], C['SEG_FIN'], f)

        def paso():
            self.cab_byte(C['VAL_B'])
            self.div16(C['TC'], C['TH'], C['VAL_B'])
            self._err_si_no_lt(C['TC'], 2, JERR_NO_SOPORTADO)
            self._err_si_no_lt(C['TH'], 4, JERR_NO_SOPORTADO)
            self.copiar(C['T_IDX'], C['TC'])
            self.doble(C['T_IDX'])
            self.doble(C['T_IDX'])
            self.sumar(C['T_IDX'], C['TH'])
            self.copiar(C['T_16'], C['T_IDX'])
            for _ in range(4):
                self.doble(C['T_16'])
            self.copiar(C['T_256'], C['T_IDX'])
            for _ in range(8):
                self.doble(C['T_256'])
            self.poner(C['T_J'], 0)
            for l in range(16):
                self.cab_byte(C['VAL_C'])
                self.copiar(C['T_TMP'], C['T_16'])
                if l:
                    self.sumar_const(C['T_TMP'], l)
                self.escribir_arr('TL_COUNTS', C['T_TMP'], C['VAL_C'])
                self.sumar(C['T_J'], C['VAL_C'])
            self._err_si_cero(C['T_J'], JERR_FORMATO)
            self.poner(C['T_R'], 256)
            self.lt(C['T_R'], C['T_J'], C['X6'])
            self.si(C['X6'], lambda: (
                self.poner(C['ERR'], JERR_FORMATO),
                self.poner(C['T_J'], 0)))
            self.poner(C['T_K'], 0)

            def cond_sym(fk):
                self.cond_lt_err(C['T_K'], C['T_J'], fk)

            def paso_sym():
                self.cab_byte(C['VAL_C'])
                self.copiar(C['T_TMP'], C['T_256'])
                self.sumar(C['T_TMP'], C['T_K'])
                self.escribir_arr('TL_VAL', C['T_TMP'], C['VAL_C'])
                self.sumar_const(C['T_K'], 1)
            self.mientras(cond_sym, paso_sym)
            self.construir_tabla(C['T_IDX'])
            # marcar tabla vista solo si no hay error
            self.es_cero(C['ERR'], C['CMP_OK'])
            def marca():
                self.poner(C['X50'], 1)
                self.escribir_arr('HSEEN', C['T_IDX'], C['X50'])
            self.si(C['CMP_OK'], marca)
        self.mientras(cond, paso)

    def parse_sos(self):
        C = self.C
        self.es_cero(C['PG_PROG'], C['PG_ISBASE'])

        def base():
            self._parse_sos_base()

        def prog():
            self._parse_sos_prog()
        self.si_celda(C['PG_ISBASE'], base, prog)

    def _parse_sos_prog(self):
        C = self.C
        self.iniciar_segmento()
        self.cab_byte(C['NS'])
        self._err_si_cero(C['NS'], JERR_FORMATO)
        self.lt(C['NCOMP'], C['NS'], C['CMP_OK'])
        self.err_si(C['CMP_OK'], JERR_FORMATO)
        self.copiar(C['SCAN_NS'], C['NS'])
        self.igual_celda(C['NS'], C['NCOMP'], C['SCAN_FULL'])
        # Selectores de componente (Ns entradas Ci,Td,Ta)
        self.poner(C['PG_I'], 0)

        def cond_sel(f):
            self.cond_lt_err(C['PG_I'], C['NS'], f)

        def cuerpo_sel():
            self.cab_byte(C['CID_TMP'])
            self.cab_byte(C['BYTE_A'])
            self.div16(C['TC'], C['TH'], C['BYTE_A'])
            self._err_si_no_lt(C['TC'], 4, JERR_NO_SOPORTADO)
            self._err_si_no_lt(C['TH'], 4, JERR_NO_SOPORTADO)
            self.poner(C['PG_FOUND'], 0)
            self.poner(C['PG_CIDX'], 0)
            self.poner(C['PG_I2'], 0)

            def cond_bus(f):
                self.lt(C['PG_I2'], C['NCOMP'], f)
                self.es_cero(C['PG_FOUND'], C['PG_T7'])
                self.y_logico(f, C['PG_T7'], C['PG_T8'])
                self.copiar(f, C['PG_T8'])

            def cuerpo_bus():
                self.leer_arr('SOFID', C['PG_I2'], C['X51'])
                self.igual_celda(C['CID_TMP'], C['X51'], C['X52'])

                def hit():
                    self.copiar(C['PG_CIDX'], C['PG_I2'])
                    self.poner(C['PG_FOUND'], 1)
                self.si(C['X52'], hit)
                self.sumar_const(C['PG_I2'], 1)
            self.mientras(cond_bus, cuerpo_bus)
            self._err_si_cero(C['PG_FOUND'], JERR_NO_SOPORTADO)
            # NS>1: el componente debe seguir el orden del SOF
            self.poner(C['X0'], 1)
            self.lt(C['X0'], C['NS'], C['PG_T7'])

            def multi():
                self._err_si_distinto_celda(C['PG_CIDX'], C['PG_I'],
                                            JERR_NO_SOPORTADO)
            self.si(C['PG_T7'], multi)
            # NS==1: SCAN_C = indice del componente
            self.poner(C['X0'], 1)
            self.igual_celda(C['NS'], C['X0'], C['PG_T7'])

            def uno():
                self.copiar(C['SCAN_C'], C['PG_CIDX'])
            self.si(C['PG_T7'], uno)
            self.escribir_arr('SCANDC', C['PG_CIDX'], C['TC'])
            self.escribir_arr('SCANAC', C['PG_CIDX'], C['TH'])
            self.sumar_const(C['PG_I'], 1)
        self.mientras(cond_sel, cuerpo_sel)
        # Ss, Se, Ah/Al
        self.cab_byte(C['SS'])
        self.cab_byte(C['SE'])
        self.cab_byte(C['AHAL'])
        self.copiar(C['SCAN_SS'], C['SS'])
        self.copiar(C['SCAN_SE'], C['SE'])
        self.div16(C['SCAN_AH'], C['SCAN_AL'], C['AHAL'])
        self._err_si_no_lt(C['SCAN_AL'], 14, JERR_FORMATO)
        self._err_si_no_lt(C['SCAN_AH'], 14, JERR_FORMATO)
        self.no_cero(C['SCAN_AH'], C['PG_T7'])

        def chk_ah():
            self.copiar(C['PG_T8'], C['SCAN_AL'])
            self.sumar_const(C['PG_T8'], 1)
            self.igual_celda(C['SCAN_AH'], C['PG_T8'], C['PG_T9'])
            self._err_si_cero(C['PG_T9'], JERR_FORMATO)
        self.si(C['PG_T7'], chk_ah)
        # NS>1: interleaved DC (Ns==Ncomp, Ss=Se=0)
        self.poner(C['X0'], 1)
        self.lt(C['X0'], C['NS'], C['PG_T7'])

        def chk_multi():
            self.es_cero(C['SCAN_FULL'], C['PG_T8'])
            self.err_si(C['PG_T8'], JERR_NO_SOPORTADO)
            self._err_si_no_cero(C['SS'], JERR_FORMATO)
            self._err_si_no_cero(C['SE'], JERR_FORMATO)
            self.es_cero(C['SCAN_AH'], C['PG_T8'])

            def valida_dc_todos():
                self.poner(C['PG_I'], 0)

                def cond_v(f):
                    self.cond_lt_err(C['PG_I'], C['NCOMP'], f)

                def cuerpo_v():
                    self.leer_arr('SCANDC', C['PG_I'], C['PG_T9'])
                    self.leer_arr('HSEEN', C['PG_T9'], C['PG_T10'])
                    self._err_si_cero(C['PG_T10'], JERR_FORMATO)
                    self.sumar_const(C['PG_I'], 1)
                self.mientras(cond_v, cuerpo_v)
            self.si(C['PG_T8'], valida_dc_todos)
        self.si(C['PG_T7'], chk_multi)
        # NS==1: DC o AC, first o refine
        self.poner(C['X0'], 1)
        self.igual_celda(C['NS'], C['X0'], C['PG_T7'])

        def chk_uno():
            self.lt(C['SE'], C['SS'], C['PG_T8'])
            self.err_si(C['PG_T8'], JERR_FORMATO)
            self._err_si_no_lt(C['SE'], 64, JERR_FORMATO)
            self._err_si_no_lt(C['SS'], 64, JERR_FORMATO)
            self.es_cero(C['SS'], C['PG_T8'])

            def dc_scan():
                self._err_si_no_cero(C['SE'], JERR_FORMATO)
                self.es_cero(C['SCAN_AH'], C['PG_T9'])

                def val_dc():
                    self.leer_arr('SCANDC', C['SCAN_C'], C['PG_T10'])
                    self.leer_arr('HSEEN', C['PG_T10'], C['PG_T11'])
                    self._err_si_cero(C['PG_T11'], JERR_FORMATO)
                self.si(C['PG_T9'], val_dc)

            def ac_scan():
                self.leer_arr('SCANAC', C['SCAN_C'], C['PG_T10'])
                self.sumar_const(C['PG_T10'], 4)
                self.leer_arr('HSEEN', C['PG_T10'], C['PG_T11'])
                self._err_si_cero(C['PG_T11'], JERR_FORMATO)
            self.si_celda(C['PG_T8'], dc_scan, ac_scan)
        self.si(C['PG_T7'], chk_uno)
        self.copiar(C['BPOS'], C['SEG_FIN'])
        self.copiar(C['POS'], C['SEG_FIN'])
        self.poner(C['NBITS'], 0)
        self.poner(C['HAY_MARCA'], 0)
        self.poner(C['MARCA_ENT'], 0)
        self.poner(C['SOS_VISTO'], 1)
        self.poner(C['SCAN_VISTO'], 1)
        self.poner(C['DO_DECODE'], 1)

    def _parse_sos_base(self):
        C = self.C
        self.iniciar_segmento()
        self.cab_byte(C['NS'])
        self._err_si_cero(C['NS'], JERR_FORMATO)
        # NS <= NCOMP
        self.lt(C['NCOMP'], C['NS'], C['CMP_OK'])
        self.err_si(C['CMP_OK'], JERR_FORMATO)
        self.copiar(C['SCAN_NS'], C['NS'])
        # SCAN_FULL = (NS == NCOMP)
        self.igual_celda(C['NS'], C['NCOMP'], C['SCAN_FULL'])

        def comp_full():
            self.poner(C['IDX_I'], 0)

            def cuerpo():
                self.cab_byte(C['CID_TMP'])
                self.leer_arr('SOFID', C['IDX_I'], C['X51'])
                self._err_si_distinto_celda(C['CID_TMP'], C['X51'],
                                            JERR_NO_SOPORTADO)
                self.cab_byte(C['BYTE_A'])
                self.div16(C['TC'], C['TH'], C['BYTE_A'])
                self._err_si_no_lt(C['TC'], 4, JERR_NO_SOPORTADO)
                self._err_si_no_lt(C['TH'], 4, JERR_NO_SOPORTADO)
                # HSEEN[TC] (DC) y HSEEN[4+TH] (AC)
                self.leer_arr('HSEEN', C['TC'], C['X50'])
                self._err_si_cero(C['X50'], JERR_FORMATO)
                self.copiar(C['AC_T2'], C['TH'])
                self.sumar_const(C['AC_T2'], 4)
                self.leer_arr('HSEEN', C['AC_T2'], C['X50'])
                self._err_si_cero(C['X50'], JERR_FORMATO)
                self.escribir_arr('SCANDC', C['IDX_I'], C['TC'])
                self.escribir_arr('SCANAC', C['IDX_I'], C['TH'])
                self.sumar_const(C['IDX_I'], 1)
            self._bucle_lt(C['IDX_I'], C['NCOMP'], cuerpo)

        def comp_uno():
            self.cab_byte(C['CID_TMP'])
            self.cab_byte(C['BYTE_A'])
            self.div16(C['TC'], C['TH'], C['BYTE_A'])
            self._err_si_no_lt(C['TC'], 4, JERR_NO_SOPORTADO)
            self._err_si_no_lt(C['TH'], 4, JERR_NO_SOPORTADO)
            self.poner(C['X50'], 0)
            self.poner(C['IDX_I'], 0)

            def busca():
                self.leer_arr('SOFID', C['IDX_I'], C['X51'])
                self.igual_celda(C['CID_TMP'], C['X51'], C['X52'])
                self.si(C['X52'], lambda: (
                    self.copiar(C['SCAN_C'], C['IDX_I']),
                    self.poner(C['X50'], 1)))
                self.sumar_const(C['IDX_I'], 1)
            self._bucle_lt(C['IDX_I'], C['NCOMP'], busca)
            self._err_si_cero(C['X50'], JERR_NO_SOPORTADO)
            self.leer_arr('HSEEN', C['TC'], C['X50'])
            self._err_si_cero(C['X50'], JERR_FORMATO)
            self.copiar(C['AC_T2'], C['TH'])
            self.sumar_const(C['AC_T2'], 4)
            self.leer_arr('HSEEN', C['AC_T2'], C['X50'])
            self._err_si_cero(C['X50'], JERR_FORMATO)
            self.escribir_arr('SCANDC', C['SCAN_C'], C['TC'])
            self.escribir_arr('SCANAC', C['SCAN_C'], C['TH'])

        self.si_celda(C['SCAN_FULL'], comp_full, comp_uno)
        self.cab_byte(C['SS'])
        self.cab_byte(C['SE'])
        self.cab_byte(C['AHAL'])
        self.err_si_distinto(C['SS'], 0, JERR_NO_SOPORTADO)
        self.err_si_distinto(C['SE'], 63, JERR_NO_SOPORTADO)
        self._err_si_no_cero(C['AHAL'], JERR_NO_SOPORTADO)
        self.copiar(C['BPOS'], C['SEG_FIN'])
        self.copiar(C['POS'], C['SEG_FIN'])
        self.poner(C['NBITS'], 0)
        self.poner(C['HAY_MARCA'], 0)
        self.poner(C['MARCA_ENT'], 0)
        self.poner(C['SOS_VISTO'], 1)
        self.poner(C['SCAN_VISTO'], 1)
        self.poner(C['DO_DECODE'], 1)

    def _parse_app14(self):
        """Lee APP14 Adobe: si empieza por "Adobe" y mide >=12, guarda el
        byte de transform de color (offset 11) en APP14_T y salta al final
        de segmento.  Cualquier otro APP14 se ignora."""
        C = self.C
        self.iniciar_segmento()
        self.copiar(C['X50'], C['SEG_FIN'])
        self.restar(C['X50'], C['POS'])       # longitud del payload
        self.poner(C['CMP_C'], 12)
        self.lt(C['X50'], C['CMP_C'], C['X52'])  # X52=1 si len < 12
        self.poner(C['X51'], 1)

        def len_ok():
            for ch in b'Adobe':
                self.cab_byte(C['X53'])
                self.igual_const(C['X53'], ch, C['CMP_OK'])
                self.es_cero(C['CMP_OK'], C['CMP_NO'])
                self.si(C['CMP_NO'], lambda: self.poner(C['X51'], 0))

            def match_ok():
                for _ in range(6):
                    self.cab_byte(C['X53'])
                self.cab_byte(C['APP14_T'])
            self.si(C['X51'], match_ok)
        self.si_celda(C['X52'], lambda: None, len_ok)
        self.copiar(C['POS'], C['SEG_FIN'])

    def parse_bucle_cabecera(self):
        C = self.C

        def recomputar(f):
            self.es_cero(C['ERR'], C['CND0'])
            self.es_cero(C['FIN'], C['CND1'])
            self.es_cero(C['DO_DECODE'], C['CND2'])
            self.y_logico(C['CND0'], C['CND1'], f)
            self.y_logico(f, C['CND2'], C['X0'])
            self.copiar(f, C['X0'])

        def paso():
            self.es_cero(C['PEND_MARCA'], C['ZFN'])

            def leer_nuevo():
                self.cab_byte(C['BYTE_A'])
                self.err_si_distinto(C['BYTE_A'], 0xFF, JERR_FORMATO)
                self.cab_byte(C['BYTE_B'])

                def cond_ff(f):
                    self.igual_const(C['BYTE_B'], 0xFF, f)

                def paso_ff():
                    self.cab_byte(C['BYTE_B'])
                self.mientras(cond_ff, paso_ff)
                self.copiar(C['MARKER'], C['BYTE_B'])

            def usar_pendiente():
                self.copiar(C['MARKER'], C['PEND_MARCA'])
                self.poner(C['PEND_MARCA'], 0)
            self.si_celda(C['ZFN'], leer_nuevo, usar_pendiente)
            self.poner(C['RECONOCIDO'], 0)
            for m, cuerpo in self._cuerpos_marcador():
                self.igual_const(C['MARKER'], m, C['M_TEST'])

                def hacer(cuerpo=cuerpo):
                    self.poner(C['RECONOCIDO'], 1)
                    cuerpo()
                self.si(C['M_TEST'], hacer)
            # APPn: E0 <= M <= EF (APP14 tiene lectura propia)
            self.poner(C['X0'], 0xE0)
            self.lt(C['MARKER'], C['X0'], C['X1'])
            self.es_cero(C['X1'], C['X2'])
            self.poner(C['X0'], 0xF0)
            self.lt(C['MARKER'], C['X0'], C['X3'])
            self.y_logico(C['X2'], C['X3'], C['X4'])
            self.poner(C['M_TEST'], 0)

            def app_si():
                self.poner(C['RECONOCIDO'], 1)
                self.igual_const(C['MARKER'], 0xEE, C['X5'])

                def app14():
                    self._parse_app14()

                def app_otro():
                    self.iniciar_segmento()
                    self.saltar_segmento()
                self.si_celda(C['X5'], app14, app_otro)
            self.si_celda(C['X4'], app_si, lambda: None)
            # COM FE
            self.igual_const(C['MARKER'], 0xFE, C['M_TEST'])

            def com_si():
                self.poner(C['RECONOCIDO'], 1)
                self.iniciar_segmento()
                self.saltar_segmento()
            self.si(C['M_TEST'], com_si)
            self.es_cero(C['RECONOCIDO'], C['X5'])
            self.err_si(C['X5'], JERR_NO_SOPORTADO)
        self.mientras(recomputar, paso)

    # ------------------------------------------------------------------
    # Decodificación de bloques
    # ------------------------------------------------------------------
    def extender(self):
        C = self.C
        self.poner(C['DC_MAG'], 0)
        self.poner(C['DC_SGN'], 0)
        self.es_cero(C['DC_S'], C['X20'])

        def no_cero():
            # DC_POW = 2^s
            self.poner(C['DC_POW'], 1)
            self.copiar(C['X21'], C['DC_S'])

            def dup():
                self.b.sub(C['X21'], 1)
                self.doble(C['DC_POW'])
            self.b.while_(C['X21'], dup)
            # DC_TMP = 2^(s-1)
            self.poner(C['DC_TMP'], 1)
            self.copiar(C['X21'], C['DC_S'])
            self.restar_const(C['X21'], 1)

            def dup2():
                self.b.sub(C['X21'], 1)
                self.doble(C['DC_TMP'])
            self.b.while_(C['X21'], dup2)
            self.lt(C['DC_VAL'], C['DC_TMP'], C['X22'])

            def negativo():
                self.copiar(C['DC_MAG'], C['DC_POW'])
                self.restar_const(C['DC_MAG'], 1)
                self.restar(C['DC_MAG'], C['DC_VAL'])
                self.poner(C['DC_SGN'], 1)

            def positivo():
                self.copiar(C['DC_MAG'], C['DC_VAL'])
            self.si_celda(C['X22'], negativo, positivo)
        self.si_celda(C['X20'], lambda: None, no_cero)

    def sumar_pred(self, c_cell):
        C = self.C
        self.leer_arr('PM', c_cell, C['PPM'])
        self.leer_arr('PS', c_cell, C['PPS'])
        self.es_cero(C['DC_MAG'], C['X10'])

        def pred_cero():
            self.copiar(C['PPM'], C['DC_MAG'])
            self.copiar(C['PPS'], C['DC_SGN'])

        def pred_nocero():
            self.igual_celda(C['PPS'], C['DC_SGN'], C['X12'])

            def mismo():
                self.sumar(C['PPM'], C['DC_MAG'])

            def distinto():
                self.lt(C['PPM'], C['DC_MAG'], C['X13'])
                self.lt(C['DC_MAG'], C['PPM'], C['X14'])

                def mayor_pm():
                    self.restar(C['PPM'], C['DC_MAG'])

                def menor_pm():
                    self.copiar(C['X15'], C['DC_MAG'])
                    self.restar(C['X15'], C['PPM'])
                    self.copiar(C['PPM'], C['X15'])
                    self.copiar(C['PPS'], C['DC_SGN'])
                self.si(C['X14'], mayor_pm)
                self.si(C['X13'], menor_pm)
                self.es_cero(C['X13'], C['X16'])
                self.es_cero(C['X14'], C['X17'])
                self.y_logico(C['X16'], C['X17'], C['X18'])
                self.si(C['X18'], lambda: (
                    self.poner(C['PPM'], 0),
                    self.poner(C['PPS'], 0)))
            self.si_celda(C['X12'], mismo, distinto)

        def dif_no_cero():
            self.es_cero(C['PPM'], C['X11'])
            self.si_celda(C['X11'], pred_cero, pred_nocero)
        self.si_celda(C['X10'], lambda: None, dif_no_cero)
        self.escribir_arr('PM', c_cell, C['PPM'])
        self.escribir_arr('PS', c_cell, C['PPS'])

    def idct_llm_bloque(self, c_cell):
        C = self.C
        # Pasada 1: columnas (entrada CMAG/CSGN -> TMAG/TSGN)
        def col_body():
            for v in range(8):
                self.copiar(C['ZT0'], C['ZIDX'])
                if v:
                    self.sumar_const(C['ZT0'], 8 * v)
                self.leer_arr('CMAG', C['ZT0'], C['IV%dM' % v])
                self.leer_arr('CSGN', C['ZT0'], C['IV%dS' % v])
            self.idct_1d_llm()
            for y in range(8):
                self.copiar(C['ZT0'], C['ZIDX'])
                if y:
                    self.sumar_const(C['ZT0'], 8 * y)
                self.escribir_arr('TMAG', C['ZT0'], C['IV%dM' % (36 + y)])
                self.escribir_arr('TSGN', C['ZT0'], C['IV%dS' % (36 + y)])
        self.para(C['ZIDX'], 8, col_body)

        def esc1_body():
            self.leer_arr('TMAG', C['ZIDX'], C['IV0M'])
            self.leer_arr('TSGN', C['ZIDX'], C['IV0S'])
            self.sm_descale(C['IV1M'], C['IV1S'], C['IV0M'], C['IV0S'],
                            jpeg._CONST_BITS - jpeg._PASS1_BITS)
            self.escribir_arr('TMAG', C['ZIDX'], C['IV1M'])
            self.escribir_arr('TSGN', C['ZIDX'], C['IV1S'])
        self.para(C['ZIDX'], 64, esc1_body)

        # Pasada 2: filas (TMAG/TSGN -> CMAG/CSGN)
        def fila_body():
            for x in range(8):
                self.copiar(C['ZT0'], C['ZIDY'])
                for _ in range(3):
                    self.doble(C['ZT0'])
                if x:
                    self.sumar_const(C['ZT0'], x)
                self.leer_arr('TMAG', C['ZT0'], C['IV%dM' % x])
                self.leer_arr('TSGN', C['ZT0'], C['IV%dS' % x])
            self.idct_1d_llm()
            for x in range(8):
                self.copiar(C['ZT0'], C['ZIDY'])
                for _ in range(3):
                    self.doble(C['ZT0'])
                if x:
                    self.sumar_const(C['ZT0'], x)
                self.escribir_arr('CMAG', C['ZT0'], C['IV%dM' % (36 + x)])
                self.escribir_arr('CSGN', C['ZT0'], C['IV%dS' % (36 + x)])
        self.para(C['ZIDY'], 8, fila_body)

        # Escala final y volcado a B64[0..63]
        def fila_final():
            def pixel_body():
                self.copiar(C['ZT0'], C['ZIDY'])
                for _ in range(3):
                    self.doble(C['ZT0'])
                self.sumar(C['ZT0'], C['ZIDX'])
                self.leer_arr('CMAG', C['ZT0'], C['IV0M'])
                self.leer_arr('CSGN', C['ZT0'], C['IV0S'])
                self.sm_descale(C['IV1M'], C['IV1S'], C['IV0M'],
                                C['IV0S'],
                                jpeg._CONST_BITS + jpeg._PASS1_BITS + 3)
                self.sm_a_muestra(C['ZCH0'], C['IV1M'], C['IV1S'])
                # recomputar y*8+x (sm_* puede usar ZT0 como temporal)
                self.copiar(C['ZT0'], C['ZIDY'])
                for _ in range(3):
                    self.doble(C['ZT0'])
                self.sumar(C['ZT0'], C['ZIDX'])
                self.escribir_arr('B64', C['ZT0'], C['ZCH0'])
            self.para(C['ZIDX'], 8, pixel_body)
        self.para(C['ZIDY'], 8, fila_final)

    def _volcar_bloque(self, c_cell):
        C = self.C
        b = self.b
        self.leer_arr('SOFKX', c_cell, C['SC_KX'])
        self.leer_arr('SOFKY', c_cell, C['SC_KY'])
        self.poner(C['SC_Y'], 0)

        def cond_y(f):
            self.poner(C['CMP_C'], 8)
            self.lt(C['SC_Y'], C['CMP_C'], f)

        def paso_y():
            self.poner(C['SC_X'], 0)

            def cond_x(fx):
                self.poner(C['CMP_C'], 8)
                self.lt(C['SC_X'], C['CMP_C'], fx)

            def paso_x():
                # indice B64 = y*8+x
                self.copiar(C['ZT0'], C['SC_Y'])
                for _ in range(3):
                    self.doble(C['ZT0'])
                self.sumar(C['ZT0'], C['SC_X'])
                self.leer_arr('B64', C['ZT0'], C['SAMP'])
                # sx = BX*8 + x ; sy = BY*8 + y
                self.copiar(C['SC_SX'], C['BX'])
                for _ in range(3):
                    self.doble(C['SC_SX'])
                self.sumar(C['SC_SX'], C['SC_X'])
                self.copiar(C['SC_SY'], C['BY'])
                for _ in range(3):
                    self.doble(C['SC_SY'])
                self.sumar(C['SC_SY'], C['SC_Y'])
                # xstart = sx*KX ; ystart = sy*KY
                self._mul_var(C['SC_XS'], C['SC_SX'], C['SC_KX'])
                self._mul_var(C['SC_YS'], C['SC_SY'], C['SC_KY'])
                self.poner(C['SC_DY'], 0)

                def cond_dy(fdy):
                    self.lt(C['SC_DY'], C['SC_KY'], fdy)

                def paso_dy():
                    self.copiar(C['SC_YY'], C['SC_YS'])
                    self.sumar(C['SC_YY'], C['SC_DY'])
                    self.lt(C['SC_YY'], C['H_IMG'], C['CMP_OK'])

                    def fila_ok():
                        self._mul_var(C['SC_ROW'], C['SC_YY'], C['W_IMG'])
                        self.poner(C['SC_DX'], 0)

                        def cond_dx(fdx):
                            self.lt(C['SC_DX'], C['SC_KX'], fdx)

                        def paso_dx():
                            self.copiar(C['SC_XX'], C['SC_XS'])
                            self.sumar(C['SC_XX'], C['SC_DX'])
                            self.lt(C['SC_XX'], C['W_IMG'], C['CMP_OK'])

                            def col_ok():
                                self.copiar(C['SC_OFF'], C['SC_ROW'])
                                self.sumar(C['SC_OFF'], C['SC_XX'])
                                self._mul_var(C['SC_OFF'], C['SC_OFF'],
                                              C['NCOMP'])
                                self.sumar(C['SC_OFF'], c_cell)
                                self.lt(C['SC_OFF'], C['TOT'], C['CMP_OK'])

                                def off_ok():
                                    self._escribir_dst(C['SC_OFF'],
                                                       C['SAMP'])
                                self.si(C['CMP_OK'], off_ok)
                            self.si(C['CMP_OK'], col_ok)
                            self.sumar_const(C['SC_DX'], 1)
                        self.mientras(cond_dx, paso_dx)
                    self.si(C['CMP_OK'], fila_ok)
                    self.sumar_const(C['SC_DY'], 1)
                self.mientras(cond_dy, paso_dy)
                self.sumar_const(C['SC_X'], 1)
            self.mientras(cond_x, paso_x)
            self.sumar_const(C['SC_Y'], 1)
        self.mientras(cond_y, paso_y)

    def decodificar_bloque(self, c_cell):
        C = self.C
        # Cargar tablas/índices del componente
        self.leer_arr('SCANDC', c_cell, C['STD_T'])
        self.leer_arr('SCANAC', c_cell, C['AC_T2'])
        self.sumar_const(C['AC_T2'], 4)
        self.leer_arr('SOFTQ', c_cell, C['STQ_C'])
        # DC
        self.huff_decodificar(C['STD_T'], C['DC_SYM'])
        self.copiar(C['DC_S'], C['DC_SYM'])
        self.poner(C['X0'], 12)
        self.lt(C['DC_S'], C['X0'], C['X1'])

        def s_malo():
            self.poner(C['DC_S'], 0)
            self.poner(C['ERR'], JERR_FORMATO)
        self.si_celda(C['X1'], lambda: None, s_malo)
        self.get_bits(C['DC_S'], C['DC_VAL'])
        self.extender()
        self.sumar_pred(c_cell)
        # base de la tabla de cuantización = STQ*64
        self.copiar(C['QT_BASE'], C['STQ_C'])
        for _ in range(6):
            self.doble(C['QT_BASE'])
        self.leer_arr('QT', C['QT_BASE'], C['DC_Q'])
        # producto DC: PPM * q0 (signo PPS)
        self.poner(C['ZERO'], 0)
        self.sm_mul_var(C['DC_PROD'], C['TMP_A'], C['PPM'], C['PPS'],
                        C['DC_Q'], C['ZERO'])
        # limpiar coeficientes (64)
        self.poner(C['ZIDX'], 0)

        def limpiar():
            self.poner(C['X0'], 0)
            self.escribir_arr('CMAG', C['ZIDX'], C['X0'])
            self.escribir_arr('CSGN', C['ZIDX'], C['X0'])
            self.sumar_const(C['ZIDX'], 1)
        # bucle 0..63 con constante en celda
        self.poner(C['ZIDX'], 0)
        self.poner(C['X43'], 64)

        def cond_z(f):
            self.lt(C['ZIDX'], C['X43'], f)

        def paso_z():
            self.poner(C['X0'], 0)
            self.escribir_arr('CMAG', C['ZIDX'], C['X0'])
            self.escribir_arr('CSGN', C['ZIDX'], C['X0'])
            self.sumar_const(C['ZIDX'], 1)
        self.mientras(cond_z, paso_z)
        # DC en natural 0
        self.poner(C['ZT0'], 0)
        self.escribir_arr('CMAG', C['ZT0'], C['DC_PROD'])
        self.escribir_arr('CSGN', C['ZT0'], C['TMP_A'])
        # AC
        self.poner(C['AC_K'], 1)
        self.poner(C['AC_EOF'], 0)
        self.poner(C['ZHAS'], 0)

        def cond_ac(f):
            self.poner(C['X43'], 64)
            self.lt(C['AC_K'], C['X43'], C['X10'])
            self.es_cero(C['AC_EOF'], C['X12'])
            self.y_logico(C['X10'], C['X12'], C['X13'])
            self.es_cero(C['ERR'], C['X14'])
            self.y_logico(C['X13'], C['X14'], f)

        def s_cero():
            self.es_cero(C['AC_R'], C['X21'])

            def r_cero():
                self.poner(C['AC_EOF'], 1)

            def r_no_cero():
                self.igual_const(C['AC_R'], 15, C['X22'])

                def zrl():
                    self.sumar_const(C['AC_K'], 16)
                    self.poner(C['X43'], 64)
                    self.lt(C['X43'], C['AC_K'], C['X24'])

                    def fuera():
                        self.poner(C['ERR'], JERR_FORMATO)
                        self.poner(C['AC_EOF'], 1)
                    self.si(C['X24'], fuera)

                def invalido():
                    self.poner(C['ERR'], JERR_FORMATO)
                    self.poner(C['AC_EOF'], 1)
                self.si_celda(C['X22'], zrl, invalido)
            self.si_celda(C['X21'], r_cero, r_no_cero)

        def s_no_cero():
            self.sumar(C['AC_K'], C['AC_R'])
            self.poner(C['X43'], 64)
            self.lt(C['AC_K'], C['X43'], C['X24'])

            def k_malo():
                self.poner(C['ERR'], JERR_FORMATO)
                self.poner(C['AC_EOF'], 1)

            def k_ok():
                self.poner(C['X43'], 11)
                self.lt(C['AC_S'], C['X43'], C['X25'])

                def s_malo():
                    self.poner(C['ERR'], JERR_FORMATO)
                    self.poner(C['AC_EOF'], 1)

                def s_ok():
                    self.get_bits(C['AC_S'], C['AC_V'])
                    self.copiar(C['DC_S'], C['AC_S'])
                    self.copiar(C['DC_VAL'], C['AC_V'])
                    self.extender()
                    self.leer_arr('ZIG', C['AC_K'], C['ZT0'])
                    self.copiar(C['ZT1'], C['QT_BASE'])
                    self.sumar(C['ZT1'], C['ZT0'])
                    self.leer_arr('QT', C['ZT1'], C['ZQ'])
                    self.poner(C['TMP_B'], 0)
                    self.sm_mul_var(C['DC_PROD'], C['TMP_A'],
                                    C['DC_MAG'], C['DC_SGN'],
                                    C['ZQ'], C['TMP_B'])
                    self.escribir_arr('CMAG', C['ZT0'], C['DC_PROD'])
                    self.escribir_arr('CSGN', C['ZT0'], C['TMP_A'])
                    self.poner(C['ZHAS'], 1)
                    self.sumar_const(C['AC_K'], 1)
                self.si_celda(C['X25'], s_ok, s_malo)
            self.si_celda(C['X24'], k_ok, k_malo)

        def paso_ac():
            self.huff_decodificar(C['AC_T2'], C['AC_RS'])
            self.div16(C['AC_R'], C['AC_S'], C['AC_RS'])
            self.es_cero(C['AC_S'], C['X20'])
            self.si_celda(C['X20'], s_cero, s_no_cero)
        self.mientras(cond_ac, paso_ac)
        # si no hay error: atajo DC-only exacto o IDCT completa, y volcado
        self.es_cero(C['ERR'], C['X46'])

        def bloque_ok():
            # atajo DC-only: clamp((dc + 4)>>3 con signo + 128)
            def dc_only():
                self.copiar(C['DC_T'], C['DC_PROD'])
                self.sumar_const(C['DC_T'], 4)
                self.si(C['TMP_A'], lambda: self.restar_const(C['DC_T'], 1))
                self.poner(C['DC_Q'], 0)
                self.poner(C['X2'], 8)

                def recomputar_q(f):
                    self.lt(C['DC_T'], C['X2'], C['DC_NEG'])
                    self.es_cero(C['DC_NEG'], f)

                def paso_q():
                    self.restar_const(C['DC_T'], 8)
                    self.sumar_const(C['DC_Q'], 1)
                self.mientras(recomputar_q, paso_q)
                self.copiar(C['DC_SAMP'], C['DC_Q'])

                def clamp_pos():
                    self.sumar_const(C['DC_SAMP'], 128)
                    self.poner(C['X3'], 255)
                    self.lt(C['X3'], C['DC_SAMP'], C['X4'])
                    self.si(C['X4'], lambda: self.copiar(C['DC_SAMP'],
                                                         C['X3']))

                def neg_muestra():
                    self.poner(C['X3'], 128)
                    self.lt(C['DC_Q'], C['X3'], C['X4'])

                    def menor():
                        self.poner(C['DC_SAMP'], 128)
                        self.restar(C['DC_SAMP'], C['DC_Q'])

                    def mayor_igual():
                        self.poner(C['DC_SAMP'], 0)
                    self.si_celda(C['X4'], menor, mayor_igual)
                self.si_celda(C['TMP_A'], neg_muestra, clamp_pos)
                # rellenar B64[0..63] con DC_SAMP
                self.poner(C['ZT0'], 0)
                self.poner(C['X43'], 64)

                def rellena():
                    self.escribir_arr('B64', C['ZT0'], C['DC_SAMP'])
                    self.sumar_const(C['ZT0'], 1)
                self._bucle_lt_plano(C['ZT0'], C['X43'], rellena)

            self.es_cero(C['ZHAS'], C['X47'])
            self.si_celda(C['X47'], dc_only,
                          lambda: self.idct_llm_bloque(c_cell))
            self._volcar_bloque(c_cell)
        self.si(C['X46'], bloque_ok)

    # ------------------------------------------------------------------
    # JPEG progresivo (SOF2): arena de coeficientes y pasadas
    # ------------------------------------------------------------------
    def _pg_coef_idx(self, c_cell, bx_cell, by_cell, nat_cell, out):
        """out = COFBASE[c] + (by*BKS[c] + bx)*64 + nat."""
        C = self.C
        self.leer_arr('BKS', c_cell, C['PG_T0'])
        self._mul_var(C['PG_T1'], by_cell, C['PG_T0'])
        self.sumar(C['PG_T1'], bx_cell)
        for _ in range(6):
            self.doble(C['PG_T1'])
        self.sumar(C['PG_T1'], nat_cell)
        self.leer_arr('COFBASE', c_cell, C['PG_T2'])
        self.sumar(C['PG_T1'], C['PG_T2'])
        self.copiar(out, C['PG_T1'])

    def _pg_coef_read(self, idx_cell, mag_out, sgn_out):
        """Lee un coeficiente codificado como mag*2+signo."""
        C = self.C
        self._leer_arena(self.coef_base, idx_cell, C['PG_T3'])
        # mag = floor(cod/2) ; signo = cod - 2*mag (0/1)
        self.copiar(C['PG_T4'], C['PG_T3'])
        self._halve_once(C['PG_T4'], mag_out)
        self.copiar(sgn_out, C['PG_T3'])
        self.restar(sgn_out, mag_out)
        self.restar(sgn_out, mag_out)

    def _pg_coef_write(self, idx_cell, mag_cell, sgn_cell):
        """Escribe un coeficiente como mag*2+signo (signo 0 si mag=0)."""
        C = self.C
        self.copiar(C['PG_T5'], mag_cell)
        self.es_cero(C['PG_T5'], C['PG_T4'])
        self.copiar(C['PG_T8'], sgn_cell)
        self.si(C['PG_T4'], lambda: self.poner(C['PG_T8'], 0))
        self.doble(C['PG_T5'])
        self.sumar(C['PG_T5'], C['PG_T8'])
        self._escribir_arena(self.coef_base, idx_cell, C['PG_T5'])

    def _pg_pow2(self, al_cell, out):
        C = self.C
        self.poner(out, 1)
        self.copiar(C['PG_T9'], al_cell)

        def cond(f):
            self.no_cero(C['PG_T9'], f)

        def paso():
            self.doble(out)
            self.restar_const(C['PG_T9'], 1)
        self.mientras(cond, paso)

    def _pg_bit_of(self, val_cell, al_cell, out):
        """out = bit `al` de `val_cell` (no negativo); conserva val_cell."""
        C = self.C
        self.copiar(C['PG_T6'], val_cell)
        self.copiar(C['PG_T7'], al_cell)

        def cond(f):
            self.no_cero(C['PG_T7'], f)

        def paso():
            # PG_T6 = floor(PG_T6/2) (_halve_once deja el cociente en su 2º
            # argumento y pone a cero el primero)
            self.copiar(C['PG_T8'], C['PG_T6'])
            self._halve_once(C['PG_T8'], C['PG_T6'])
            self.restar_const(C['PG_T7'], 1)
        self.mientras(cond, paso)
        # bit = PG_T6 mod 2 = PG_T6 - 2*floor(PG_T6/2)
        self.copiar(C['PG_SYM'], C['PG_T6'])
        self._halve_once(C['PG_SYM'], C['PG_T8'])
        self.copiar(out, C['PG_T6'])
        self.restar(out, C['PG_T8'])
        self.restar(out, C['PG_T8'])

    def _pg_eobrun(self, r_cell, out, restar_uno):
        """out = (1<<r) + bits(r) - (1 si restar_uno)."""
        C = self.C
        self.poner(out, 1)
        self.copiar(C['PG_T9'], r_cell)

        def cond(f):
            self.no_cero(C['PG_T9'], f)

        def paso():
            self.doble(out)
            self.restar_const(C['PG_T9'], 1)
        self.mientras(cond, paso)
        self.no_cero(r_cell, C['PG_T10'])

        def con_bits():
            self.get_bits(r_cell, C['PG_T11'])
            self.sumar(out, C['PG_T11'])
        self.si(C['PG_T10'], con_bits)
        if restar_uno:
            self.restar_const(out, 1)

    def _pg_refinar_coef(self, idx_cell, al_cell, bit_cell, modo_dc):
        """Aplica un bit de corrección a un coeficiente ya no nulo.

        Signo-magnitud: para positivos el bit `al` se mira en la magnitud;
        para negativos en (mag-1).  DC refine (OR de T.81) resta la potencia
        a la magnitud negativa; AC refine la suma.
        """
        C = self.C
        self.no_cero(bit_cell, C['PG_COND'])

        def con_bit():
            self._pg_coef_read(idx_cell, C['PG_MAG'], C['PG_SGN'])
            self._pg_pow2(al_cell, C['PG_POW'])
            self.es_cero(C['PG_MAG'], C['PG_COND2'])
            if modo_dc:
                # DC refine sobre un coeficiente nulo: 0 | (1<<Al) = 1<<Al
                def desde_cero():
                    self.copiar(C['PG_MAG'], C['PG_POW'])
                    self.poner(C['PG_SGN'], 0)
                    self._pg_coef_write(idx_cell, C['PG_MAG'], C['PG_SGN'])

                def con_mag():
                    self._signo_refinar(idx_cell, al_cell, True)
                self.si_celda(C['PG_COND2'], desde_cero, con_mag)
            else:
                def con_mag():
                    self._signo_refinar(idx_cell, al_cell, False)
                self.si_celda(C['PG_COND2'], lambda: None, con_mag)
        self.si(C['PG_COND'], con_bit)

    def _signo_refinar(self, idx_cell, al_cell, modo_dc):
        """Refina un coeficiente no nulo ya leído en PG_MAG/PG_SGN."""
        C = self.C
        self.es_cero(C['PG_SGN'], C['PG_COND3'])

        def positivo():
            self._pg_bit_of(C['PG_MAG'], al_cell, C['PG_BIT'])
            self.es_cero(C['PG_BIT'], C['PG_COND4'])

            def cambia():
                self.sumar(C['PG_MAG'], C['PG_POW'])
                self._pg_coef_write(idx_cell, C['PG_MAG'], C['PG_SGN'])
            self.si(C['PG_COND4'], cambia)

        def negativo():
            self.copiar(C['PG_VAL'], C['PG_MAG'])
            self.restar_const(C['PG_VAL'], 1)
            self._pg_bit_of(C['PG_VAL'], al_cell, C['PG_BIT'])
            self.no_cero(C['PG_BIT'], C['PG_COND4'])
            if modo_dc:
                def cambia_dc():
                    self.restar(C['PG_MAG'], C['PG_POW'])
                    self._pg_coef_write(idx_cell, C['PG_MAG'], C['PG_SGN'])
                self.si(C['PG_COND4'], cambia_dc)
            else:
                def cambia_ac():
                    self.sumar(C['PG_MAG'], C['PG_POW'])
                    self._pg_coef_write(idx_cell, C['PG_MAG'], C['PG_SGN'])
                self.si(C['PG_COND4'], cambia_ac)
        self.si_celda(C['PG_COND3'], positivo, negativo)

    def _pg_bloque_dc(self, c_cell):
        """Decodifica un bloque en una pasada DC (first o refine)."""
        C = self.C
        self.poner(C['PG_NAT'], 0)
        self._pg_coef_idx(c_cell, C['BX'], C['BY'], C['PG_NAT'],
                          C['PG_IDX'])
        self.es_cero(C['SCAN_AH'], C['PG_COND'])   # 1 si first

        def first():
            self.leer_arr('SCANDC', c_cell, C['STD_T'])
            self.huff_decodificar(C['STD_T'], C['DC_SYM'])
            self.copiar(C['DC_S'], C['DC_SYM'])
            self.poner(C['X0'], 16)
            self.lt(C['DC_S'], C['X0'], C['X1'])

            def s_malo():
                self.poner(C['ERR'], JERR_FORMATO)
            self.si_celda(C['X1'], lambda: None, s_malo)
            self.get_bits(C['DC_S'], C['DC_VAL'])
            self.extender()
            self.sumar_pred(c_cell)
            self.leer_arr('PM', c_cell, C['PG_MAG'])
            self.leer_arr('PS', c_cell, C['PG_SGN'])
            self.copiar(C['PG_T9'], C['SCAN_AL'])

            def cond_sh(f):
                self.no_cero(C['PG_T9'], f)

            def paso_sh():
                self.doble(C['PG_MAG'])
                self.restar_const(C['PG_T9'], 1)
            self.mientras(cond_sh, paso_sh)
            self._pg_coef_write(C['PG_IDX'], C['PG_MAG'], C['PG_SGN'])

        def refine():
            self.poner(C['PG_ONE'], 1)
            self.get_bits(C['PG_ONE'], C['PG_BIT'])
            self._pg_refinar_coef(C['PG_IDX'], C['SCAN_AL'], C['PG_BIT'],
                                  True)
        self.si_celda(C['PG_COND'], first, refine)

    def _pg_refinar_resto(self, c_cell):
        """Refina coeficientes no nulos desde K hasta SE (fin de bloque)."""
        C = self.C

        def cond(f):
            self.lt(C['SCAN_SE'], C['PG_K'], C['PG_T11'])
            self.es_cero(C['PG_T11'], f)
            self.es_cero(C['ERR'], C['PG_T12'])
            self.y_logico(f, C['PG_T12'], C['PG_T11'])
            self.copiar(f, C['PG_T11'])

        def paso():
            self.leer_arr('ZIG', C['PG_K'], C['PG_NAT'])
            self._pg_coef_idx(c_cell, C['BX'], C['BY'], C['PG_NAT'],
                              C['PG_IDX'])
            self._pg_coef_read(C['PG_IDX'], C['PG_MAG'], C['PG_SGN'])
            self.no_cero(C['PG_MAG'], C['PG_COND'])
            self.no_cero(C['PG_COND'], C['PG_COND2'])

            def refina():
                self.poner(C['PG_ONE'], 1)
                self.get_bits(C['PG_ONE'], C['PG_BIT'])
                self._pg_refinar_coef(C['PG_IDX'], C['SCAN_AL'],
                                      C['PG_BIT'], False)
            self.si(C['PG_COND2'], refina)
            self.sumar_const(C['PG_K'], 1)
        self.mientras(cond, paso)

    def _pg_bloque_ac(self, c_cell):
        """Decodifica un bloque en una pasada AC (first o refine)."""
        C = self.C
        self.leer_arr('SCANAC', c_cell, C['AC_T2'])
        self.sumar_const(C['AC_T2'], 4)
        self.copiar(C['PG_K'], C['SCAN_SS'])
        self.es_cero(C['SCAN_AH'], C['PG_COND'])   # 1 si first

        def first():
            # EOBRUN > 0: consumir un bloque
            self.no_cero(C['PG_EOBRUN'], C['PG_COND2'])

            def eob_previo():
                self.restar_const(C['PG_EOBRUN'], 1)

            def decodifica():
                def cond(f):
                    self.lt(C['SCAN_SE'], C['PG_K'], C['PG_T11'])
                    self.es_cero(C['PG_T11'], f)
                    self.es_cero(C['ERR'], C['PG_T12'])
                    self.y_logico(f, C['PG_T12'], C['PG_T11'])
                    self.copiar(f, C['PG_T11'])

                def paso():
                    self.huff_decodificar(C['AC_T2'], C['AC_RS'])
                    self.div16(C['PG_R'], C['PG_S'], C['AC_RS'])
                    self.es_cero(C['PG_S'], C['PG_COND3'])

                    def s_cero():
                        self.igual_const(C['PG_R'], 15, C['PG_COND4'])

                        def zrl():
                            self.sumar_const(C['PG_K'], 16)
                            self.copiar(C['PG_T11'], C['SCAN_SE'])
                            self.sumar_const(C['PG_T11'], 1)
                            self.lt(C['PG_T11'], C['PG_K'],
                                    C['PG_T12'])
                            self.err_si(C['PG_T12'], JERR_FORMATO)

                        def eob():
                            self._pg_eobrun(C['PG_R'], C['PG_EOBRUN'], True)
                            self.copiar(C['PG_K'], C['SCAN_SE'])
                            self.sumar_const(C['PG_K'], 1)
                        self.si_celda(C['PG_COND4'], zrl, eob)

                    def s_no_cero():
                        self.sumar(C['PG_K'], C['PG_R'])
                        self.lt(C['SCAN_SE'], C['PG_K'], C['PG_T12'])
                        self.err_si(C['PG_T12'], JERR_FORMATO)
                        self.poner(C['PG_T11'], 11)
                        self.lt(C['PG_S'], C['PG_T11'], C['PG_COND4'])

                        def s_ok():
                            self.get_bits(C['PG_S'], C['AC_V'])
                            self.copiar(C['DC_S'], C['PG_S'])
                            self.copiar(C['DC_VAL'], C['AC_V'])
                            self.extender()
                            self.copiar(C['PG_MAG'], C['DC_MAG'])
                            self.copiar(C['PG_SGN'], C['DC_SGN'])
                            self.copiar(C['PG_T9'], C['SCAN_AL'])

                            def cond_sh(f):
                                self.no_cero(C['PG_T9'], f)

                            def paso_sh():
                                self.doble(C['PG_MAG'])
                                self.restar_const(C['PG_T9'], 1)
                            self.mientras(cond_sh, paso_sh)
                            self.leer_arr('ZIG', C['PG_K'], C['PG_NAT'])
                            self._pg_coef_idx(c_cell, C['BX'], C['BY'],
                                              C['PG_NAT'], C['PG_IDX'])
                            self._pg_coef_write(C['PG_IDX'], C['PG_MAG'],
                                                C['PG_SGN'])
                            self.sumar_const(C['PG_K'], 1)

                        def s_malo():
                            self.poner(C['ERR'], JERR_FORMATO)
                        self.si_celda(C['PG_COND4'], s_ok, s_malo)
                    self.si_celda(C['PG_COND3'], s_cero, s_no_cero)
                self.mientras(cond, paso)
            self.si_celda(C['PG_COND2'], eob_previo, decodifica)

        def refine():
            # EOBRUN activo: refinar todo el bloque y decrementar
            self.no_cero(C['PG_EOBRUN'], C['PG_COND2'])

            def eob_activo():
                self._pg_refinar_resto(c_cell)
                self.restar_const(C['PG_EOBRUN'], 1)

            def busca():
                self.poner(C['PG_HASNEW'], 0)
                self.poner(C['PG_EOB'], 0)

                def cond(f):
                    self.lt(C['SCAN_SE'], C['PG_K'], C['PG_T11'])
                    self.es_cero(C['PG_T11'], f)
                    self.es_cero(C['ERR'], C['PG_T12'])
                    self.y_logico(f, C['PG_T12'], C['PG_T11'])
                    self.es_cero(C['PG_EOB'], C['PG_T12'])
                    self.y_logico(C['PG_T11'], C['PG_T12'], f)

                def paso():
                    self.huff_decodificar(C['AC_T2'], C['AC_RS'])
                    self.div16(C['PG_R'], C['PG_S'], C['AC_RS'])
                    self.no_cero(C['PG_S'], C['PG_COND3'])

                    def con_s():
                        self.igual_const(C['PG_S'], 1, C['PG_COND4'])
                        self._err_si_cero(C['PG_COND4'], JERR_FORMATO)
                        self.poner(C['PG_ONE'], 1)
                        self.get_bits(C['PG_ONE'], C['PG_BIT'])
                        self._pg_pow2(C['SCAN_AL'], C['PG_NEWM'])
                        # bit 1 -> +p (signo 0), bit 0 -> -p (signo 1)
                        self.poner(C['PG_NEWS'], 1)
                        self.no_cero(C['PG_BIT'], C['PG_COND4'])

                        def pos():
                            self.poner(C['PG_NEWS'], 0)
                        self.si(C['PG_COND4'], pos)
                        self.poner(C['PG_HASNEW'], 1)

                    def sin_s():
                        self.igual_const(C['PG_R'], 15, C['PG_COND4'])

                        def zrl():
                            pass

                        def eob():
                            self._pg_eobrun(C['PG_R'], C['PG_EOBRUN'], False)
                            self.poner(C['PG_EOB'], 1)
                        self.si_celda(C['PG_COND4'], zrl, eob)
                    self.si_celda(C['PG_COND3'], con_s, sin_s)
                    # si es EOB, salir sin bucle de refinamiento
                    self.es_cero(C['PG_EOB'], C['PG_T12'])

                    def con_skip():
                        # saltar r ceros históricos refinando los no nulos
                        self.poner(C['PG_FLAG'], 1)

                        def cond2(f):
                            self.lt(C['SCAN_SE'], C['PG_K'], C['PG_T11'])
                            self.es_cero(C['PG_T11'], f)
                            self.es_cero(C['ERR'], C['PG_T12'])
                            self.y_logico(f, C['PG_T12'], C['PG_T11'])
                            self.no_cero(C['PG_FLAG'], C['PG_T12'])
                            self.y_logico(C['PG_T11'], C['PG_T12'], f)

                        def paso2():
                            self.leer_arr('ZIG', C['PG_K'], C['PG_NAT'])
                            self._pg_coef_idx(c_cell, C['BX'], C['BY'],
                                              C['PG_NAT'], C['PG_IDX'])
                            self._pg_coef_read(C['PG_IDX'], C['PG_MAG'],
                                               C['PG_SGN'])
                            self.no_cero(C['PG_MAG'], C['PG_COND4'])

                            def no_nulo():
                                self.poner(C['PG_ONE'], 1)
                                self.get_bits(C['PG_ONE'], C['PG_BIT'])
                                self._pg_refinar_coef(C['PG_IDX'],
                                                      C['SCAN_AL'],
                                                      C['PG_BIT'], False)
                                self.sumar_const(C['PG_K'], 1)

                            def nulo():
                                self.es_cero(C['PG_R'], C['PG_T12'])

                                def sigue():
                                    self.restar_const(C['PG_R'], 1)
                                    self.sumar_const(C['PG_K'], 1)

                                def para():
                                    self.poner(C['PG_FLAG'], 0)
                                self.si_celda(C['PG_T12'], para, sigue)
                            self.si_celda(C['PG_COND4'], no_nulo, nulo)
                        self.mientras(cond2, paso2)
                        # fin del skip: colocar nuevo coeficiente o ZRL
                        self.no_cero(C['PG_HASNEW'], C['PG_COND4'])

                        def coloca():
                            self.lt(C['SCAN_SE'], C['PG_K'], C['PG_T12'])
                            self.err_si(C['PG_T12'], JERR_FORMATO)
                            self.leer_arr('ZIG', C['PG_K'], C['PG_NAT'])
                            self._pg_coef_idx(c_cell, C['BX'], C['BY'],
                                              C['PG_NAT'], C['PG_IDX'])
                            self._pg_coef_write(C['PG_IDX'], C['PG_NEWM'],
                                                C['PG_NEWS'])
                            self.poner(C['PG_HASNEW'], 0)
                            self.sumar_const(C['PG_K'], 1)

                        def no_coloca():
                            # ZRL: k += 1
                            self.sumar_const(C['PG_K'], 1)
                        self.si_celda(C['PG_COND4'], coloca, no_coloca)
                    self.si(C['PG_T12'], con_skip)
                self.mientras(cond, paso)
                # EOBRUN del bloque: refinar resto y decrementar
                self.no_cero(C['PG_EOBRUN'], C['PG_COND2'])

                def cierra_eob():
                    self._pg_refinar_resto(c_cell)
                    self.restar_const(C['PG_EOBRUN'], 1)
                self.si(C['PG_COND2'], cierra_eob)
            self.si_celda(C['PG_COND2'], eob_activo, busca)
        self.si_celda(C['PG_COND'], first, refine)

    def _decode_scan_prog(self):
        C = self.C
        self.poner(C['RSTESP'], 0)
        self.copiar(C['RESTA'], C['DRI'])
        self.poner(C['CUENTA'], 0)
        self.poner(C['PG_EOBRUN'], 0)
        self.poner(C['RST_I'], 0)
        self.poner(C['X0'], 0)

        def cond_p(f):
            self.poner(C['X1'], 4)
            self.lt(C['RST_I'], C['X1'], f)

        def paso_p():
            self.escribir_arr('PM', C['RST_I'], C['X0'])
            self.escribir_arr('PS', C['RST_I'], C['X0'])
            self.sumar_const(C['RST_I'], 1)
        self.mientras(cond_p, paso_p)

        def grid_full():
            self.copiar(C['LIMX'], C['MCU_COLS'])
            self.copiar(C['LIMY'], C['MCU_ROWS'])

        def grid_uno():
            self.leer_arr('SOFKX', C['SCAN_C'], C['KX_C'])
            self.leer_arr('SOFKY', C['SCAN_C'], C['KY_C'])
            self.copiar(C['DIV_D'], C['KX_C'])
            for _ in range(3):
                self.doble(C['DIV_D'])
            self._div_ceil(C['LIMX'], C['W_IMG'], C['DIV_D'])
            self.copiar(C['DIV_D'], C['KY_C'])
            for _ in range(3):
                self.doble(C['DIV_D'])
            self._div_ceil(C['LIMY'], C['H_IMG'], C['DIV_D'])
        self.si_celda(C['SCAN_FULL'], grid_full, grid_uno)
        self.poner(C['MCUY'], 0)

        def cond_y(fy):
            self.cond_lt_err(C['MCUY'], C['LIMY'], fy)

        def paso_y():
            self.poner(C['MCUX'], 0)

            def cond_x(fx):
                self.cond_lt_err(C['MCUX'], C['LIMX'], fx)

            def paso_x():
                self.es_cero(C['DRI'], C['X0'])

                def dri_no_cero():
                    self.es_cero(C['RESTA'], C['X1'])
                    self.es_cero(C['CUENTA'], C['X2'])
                    self.es_cero(C['X2'], C['X3'])
                    self.y_logico(C['X1'], C['X3'], C['X4'])

                    def reiniciar():
                        self.consumir_reinicio()
                        self.copiar(C['RESTA'], C['DRI'])
                        self.poner(C['PG_EOBRUN'], 0)
                    self.si(C['X4'], reiniciar)
                self.si_celda(C['X0'], lambda: None, dri_no_cero)

                # DC (Ss==0) o AC (Ss>0)
                self.es_cero(C['SCAN_SS'], C['PG_COND'])

                def es_dc():
                    def full_bloques():
                        self.poner(C['IDX_I'], 0)

                        def un_comp():
                            self.leer_arr('SOFH', C['IDX_I'], C['HCNT'])
                            self.leer_arr('SOFV', C['IDX_I'], C['VCNT'])
                            self._mul_var(C['BX0'], C['MCUX'], C['HCNT'])
                            self._mul_var(C['BY0'], C['MCUY'], C['VCNT'])
                            self.poner(C['BLKY'], 0)

                            def cond_by(fby):
                                self.cond_lt_err(C['BLKY'], C['VCNT'], fby)

                            def paso_by():
                                self.poner(C['BLKX'], 0)

                                def cond_bx(fbx):
                                    self.cond_lt_err(C['BLKX'], C['HCNT'],
                                                     fbx)

                                def paso_bx():
                                    self.copiar(C['BX'], C['BX0'])
                                    self.sumar(C['BX'], C['BLKX'])
                                    self.copiar(C['BY'], C['BY0'])
                                    self.sumar(C['BY'], C['BLKY'])
                                    self._pg_bloque_dc(C['IDX_I'])
                                    self.sumar_const(C['BLKX'], 1)
                                self.mientras(cond_bx, paso_bx)
                                self.sumar_const(C['BLKY'], 1)
                            self.mientras(cond_by, paso_by)
                            self.sumar_const(C['IDX_I'], 1)
                        self._bucle_lt(C['IDX_I'], C['NCOMP'], un_comp)

                    def un_bloque():
                        self.copiar(C['BX'], C['MCUX'])
                        self.copiar(C['BY'], C['MCUY'])
                        self._pg_bloque_dc(C['SCAN_C'])
                    self.si_celda(C['SCAN_FULL'], full_bloques, un_bloque)

                def es_ac():
                    self.copiar(C['BX'], C['MCUX'])
                    self.copiar(C['BY'], C['MCUY'])
                    self._pg_bloque_ac(C['SCAN_C'])
                self.si_celda(C['PG_COND'], es_dc, es_ac)
                self.sumar_const(C['CUENTA'], 1)
                self.es_cero(C['DRI'], C['X5'])

                def dec_resta():
                    self.es_cero(C['RESTA'], C['X6'])
                    self.es_cero(C['X6'], C['X7'])
                    self.si(C['X7'],
                            lambda: self.restar_const(C['RESTA'], 1))
                self.si_celda(C['X5'], lambda: None, dec_resta)
                self.sumar_const(C['MCUX'], 1)
            self.mientras(cond_x, paso_x)
            self.sumar_const(C['MCUY'], 1)
        self.mientras(cond_y, paso_y)
        # marcar componentes cubiertos por esta pasada
        self.es_cero(C['ERR'], C['CMP_OK'])

        def marca_ok():
            self.poner(C['X50'], 1)

            def full_marks():
                self.poner(C['IDX_I'], 0)

                def paso_m():
                    self.escribir_arr('CDEC', C['IDX_I'], C['X50'])
                    self.sumar_const(C['IDX_I'], 1)
                self._bucle_lt_plano(C['IDX_I'], C['NCOMP'], paso_m)

            def uno_mark():
                self.escribir_arr('CDEC', C['SCAN_C'], C['X50'])
            self.si_celda(C['SCAN_FULL'], full_marks, uno_mark)
        self.si(C['CMP_OK'], marca_ok)

    def _pg_reconstruir(self):
        """Dequantiza + IDCT + volcado de todos los bloques SOF2."""
        C = self.C
        self.poner(C['PG_C'], 0)

        def cond_c(f):
            self.lt(C['PG_C'], C['NCOMP'], f)

        def cuerpo_c():
            # límites BKW[c], BKH[c]
            self.leer_arr('BKW', C['PG_C'], C['PG_BLOCKS'])
            self.leer_arr('BKH', C['PG_C'], C['PG_T10'])
            self.poner(C['PG_BY'], 0)

            def cond_by(fy):
                self.lt(C['PG_BY'], C['PG_T10'], fy)

            def paso_by():
                self.poner(C['PG_BX'], 0)

                def cond_bx(fx):
                    self.lt(C['PG_BX'], C['PG_BLOCKS'], fx)

                def paso_bx():
                    # cargar 64 coeficientes dequantizados en CMAG/CSGN
                    self.poner(C['PG_NAT'], 0)

                    def cond_n(fn):
                        self.poner(C['CMP_C'], 64)
                        self.lt(C['PG_NAT'], C['CMP_C'], fn)

                    def paso_n():
                        self._pg_coef_idx(C['PG_C'], C['PG_BX'],
                                          C['PG_BY'], C['PG_NAT'],
                                          C['PG_IDX'])
                        self._pg_coef_read(C['PG_IDX'], C['PG_MAG'],
                                           C['PG_SGN'])
                        # q = QT[SOFTQ[c]*64 + nat]
                        self.leer_arr('SOFTQ', C['PG_C'], C['PG_Q'])
                        for _ in range(6):
                            self.doble(C['PG_Q'])
                        self.sumar(C['PG_Q'], C['PG_NAT'])
                        self.leer_arr('QT', C['PG_Q'], C['PG_CM'])
                        self.poner(C['TMP_B'], 0)
                        self.sm_mul_var(C['DC_PROD'], C['TMP_A'],
                                        C['PG_MAG'], C['PG_SGN'],
                                        C['PG_CM'], C['TMP_B'])
                        self.escribir_arr('CMAG', C['PG_NAT'],
                                          C['DC_PROD'])
                        self.escribir_arr('CSGN', C['PG_NAT'], C['TMP_A'])
                        self.sumar_const(C['PG_NAT'], 1)
                    self.mientras(cond_n, paso_n)
                    self.idct_llm_bloque(C['PG_C'])
                    self.copiar(C['BX'], C['PG_BX'])
                    self.copiar(C['BY'], C['PG_BY'])
                    self._volcar_bloque(C['PG_C'])
                    self.sumar_const(C['PG_BX'], 1)
                self.mientras(cond_bx, paso_bx)
                self.sumar_const(C['PG_BY'], 1)
            self.mientras(cond_by, paso_by)
            self.sumar_const(C['PG_C'], 1)
        self.mientras(cond_c, cuerpo_c)

    def consumir_reinicio(self):
        C = self.C
        self.poner(C['NBITS'], 0)
        self.poner(C['RSTBYTE'], 0)

        def desde_pendiente():
            self.copiar(C['RSTBYTE'], C['MARCA_ENT'])
            self.poner(C['HAY_MARCA'], 0)

        def desde_stream():
            self.leer_pos(C['BPOS'], C['RSTBYTE'])
            self.err_si_distinto(C['RSTBYTE'], 0xFF, JERR_FORMATO)
            self.leer_pos(C['BPOS'], C['RSTBYTE'])

            def cond_ff(f):
                self.igual_const(C['RSTBYTE'], 0xFF, f)

            def paso_ff():
                self.leer_pos(C['BPOS'], C['RSTBYTE'])
            self.mientras(cond_ff, paso_ff)
        self.si_celda(C['HAY_MARCA'], desde_pendiente, desde_stream)
        self.poner(C['X0'], 0xD0)
        self.sumar(C['X0'], C['RSTESP'])
        self.igual_celda(C['RSTBYTE'], C['X0'], C['X1'])
        self.es_cero(C['X1'], C['X2'])
        self.err_si(C['X2'], JERR_FORMATO)
        self.sumar_const(C['RSTESP'], 1)
        self.poner(C['X0'], 8)
        self.igual_celda(C['RSTESP'], C['X0'], C['X1'])
        self.si(C['X1'], lambda: self.poner(C['RSTESP'], 0))
        # reiniciar predictores PM/PS de los 4 componentes
        self.poner(C['RST_I'], 0)
        self.poner(C['X0'], 0)

        def cond_p(f):
            self.poner(C['X1'], 4)
            self.lt(C['RST_I'], C['X1'], f)

        def paso_p():
            self.escribir_arr('PM', C['RST_I'], C['X0'])
            self.escribir_arr('PS', C['RST_I'], C['X0'])
            self.sumar_const(C['RST_I'], 1)
        self.mientras(cond_p, paso_p)

    def decode_scan(self):
        C = self.C
        self.poner(C['RSTESP'], 0)
        self.copiar(C['RESTA'], C['DRI'])
        self.poner(C['CUENTA'], 0)
        # reiniciar predictores
        self.poner(C['RST_I'], 0)
        self.poner(C['X0'], 0)

        def cond_p(f):
            self.poner(C['X1'], 4)
            self.lt(C['RST_I'], C['X1'], f)

        def paso_p():
            self.escribir_arr('PM', C['RST_I'], C['X0'])
            self.escribir_arr('PS', C['RST_I'], C['X0'])
            self.sumar_const(C['RST_I'], 1)
        self.mientras(cond_p, paso_p)
        # rejilla
        def grid_full():
            self.copiar(C['LIMX'], C['MCU_COLS'])
            self.copiar(C['LIMY'], C['MCU_ROWS'])

        def grid_uno():
            self.leer_arr('SOFKX', C['SCAN_C'], C['KX_C'])
            self.leer_arr('SOFKY', C['SCAN_C'], C['KY_C'])
            self.copiar(C['DIV_D'], C['KX_C'])
            for _ in range(3):
                self.doble(C['DIV_D'])
            self._div_ceil(C['LIMX'], C['W_IMG'], C['DIV_D'])
            self.copiar(C['DIV_D'], C['KY_C'])
            for _ in range(3):
                self.doble(C['DIV_D'])
            self._div_ceil(C['LIMY'], C['H_IMG'], C['DIV_D'])
        self.si_celda(C['SCAN_FULL'], grid_full, grid_uno)
        self.poner(C['MCUY'], 0)

        def cond_y(fy):
            self.cond_lt_err(C['MCUY'], C['LIMY'], fy)

        def paso_y():
            self.poner(C['MCUX'], 0)

            def cond_x(fx):
                self.cond_lt_err(C['MCUX'], C['LIMX'], fx)

            def paso_x():
                # reinicio si toca
                self.es_cero(C['DRI'], C['X0'])

                def dri_no_cero():
                    self.es_cero(C['RESTA'], C['X1'])
                    self.es_cero(C['CUENTA'], C['X2'])
                    self.es_cero(C['X2'], C['X3'])
                    self.y_logico(C['X1'], C['X3'], C['X4'])

                    def reiniciar():
                        self.consumir_reinicio()
                        self.copiar(C['RESTA'], C['DRI'])
                    self.si(C['X4'], reiniciar)
                self.si_celda(C['X0'], lambda: None, dri_no_cero)

                def full_bloques():
                    self.poner(C['IDX_I'], 0)

                    def un_comp():
                        self.leer_arr('SOFH', C['IDX_I'], C['HCNT'])
                        self.leer_arr('SOFV', C['IDX_I'], C['VCNT'])
                        # BX0 = MCUX * HCNT ; BY0 = MCUY * VCNT
                        self._mul_var(C['BX0'], C['MCUX'], C['HCNT'])
                        self._mul_var(C['BY0'], C['MCUY'], C['VCNT'])
                        self.poner(C['BLKY'], 0)

                        def cond_by(fby):
                            self.cond_lt_err(C['BLKY'], C['VCNT'], fby)

                        def paso_by():
                            self.poner(C['BLKX'], 0)

                            def cond_bx(fbx):
                                self.cond_lt_err(C['BLKX'], C['HCNT'], fbx)

                            def paso_bx():
                                self.copiar(C['BX'], C['BX0'])
                                self.sumar(C['BX'], C['BLKX'])
                                self.copiar(C['BY'], C['BY0'])
                                self.sumar(C['BY'], C['BLKY'])
                                self.decodificar_bloque(C['IDX_I'])
                                self.sumar_const(C['BLKX'], 1)
                            self.mientras(cond_bx, paso_bx)
                            self.sumar_const(C['BLKY'], 1)
                        self.mientras(cond_by, paso_by)
                        self.sumar_const(C['IDX_I'], 1)
                    self._bucle_lt(C['IDX_I'], C['NCOMP'], un_comp)

                def un_bloque():
                    self.copiar(C['BX'], C['MCUX'])
                    self.copiar(C['BY'], C['MCUY'])
                    self.decodificar_bloque(C['SCAN_C'])
                self.si_celda(C['SCAN_FULL'], full_bloques, un_bloque)
                self.sumar_const(C['CUENTA'], 1)
                self.es_cero(C['DRI'], C['X5'])

                def dec_resta():
                    self.es_cero(C['RESTA'], C['X6'])
                    self.es_cero(C['X6'], C['X7'])
                    self.si(C['X7'],
                            lambda: self.restar_const(C['RESTA'], 1))
                self.si_celda(C['X5'], lambda: None, dec_resta)
                self.sumar_const(C['MCUX'], 1)
            self.mientras(cond_x, paso_x)
            self.sumar_const(C['MCUY'], 1)
        self.mientras(cond_y, paso_y)
        # marcar componentes cubiertos por esta pasada (si no hubo error)
        self.es_cero(C['ERR'], C['CMP_OK'])

        def marca_ok():
            self.poner(C['X50'], 1)

            def full_marks():
                self.poner(C['IDX_I'], 0)

                def paso_m():
                    self.escribir_arr('CDEC', C['IDX_I'], C['X50'])
                    self.sumar_const(C['IDX_I'], 1)
                self._bucle_lt_plano(C['IDX_I'], C['NCOMP'], paso_m)

            def uno_mark():
                self.escribir_arr('CDEC', C['SCAN_C'], C['X50'])
            self.si_celda(C['SCAN_FULL'], full_marks, uno_mark)
        self.si(C['CMP_OK'], marca_ok)

    # ------------------------------------------------------------------
    # Conversión de color y cierre
    # ------------------------------------------------------------------
    def _clamp_resta(self, dst, low, high=255):
        C = self.C
        self.poner(C['ZINT'], low)
        self.lt(dst, C['ZINT'], C['ZFL'])

        def menor():
            self.poner(dst, 0)

        def mayor():
            self.restar_const(dst, low)
            self.poner(C['ZINT'], high)
            self.lt(C['ZINT'], dst, C['ZFG'])

            def tope():
                self.poner(dst, high)
            self.si(C['ZFG'], tope)
        self.si_celda(C['ZFL'], menor, mayor)

    def _convertir_color(self, trans_cell):
        C = self.C
        # PIX_I = 0..PIXELS-1
        self.poner(C['PIX_I'], 0)
        self.poner(C['PIX_OFF'], 0)

        def cond_pix(f):
            self.lt(C['PIX_I'], C['PIXELS'], f)

        def paso_pix():
            # leer canales 0,1,2 desde dst[PIX_OFF + c]
            self.copiar(C['X50'], C['PIX_OFF'])
            self._leer_dst(C['X50'], C['CT_C0'])
            self.sumar_const(C['X50'], 1)
            self._leer_dst(C['X50'], C['CT_C1'])
            self.sumar_const(C['X50'], 1)
            self._leer_dst(C['X50'], C['CT_C2'])
            # R = clamp(C0 + LUTRCR[C2] - 256)
            self.copiar(C['CT_R'], C['CT_C0'])
            self.leer_arr('LUTRCR', C['CT_C2'], C['CT_SUM'])
            self.sumar(C['CT_R'], C['CT_SUM'])
            self._clamp_resta(C['CT_R'], 256)
            # G = clamp(C0 + LUTGCB[C1] + LUTGCR[C2] - 512)
            self.copiar(C['CT_G'], C['CT_C0'])
            self.leer_arr('LUTGCB', C['CT_C1'], C['CT_SUM'])
            self.sumar(C['CT_G'], C['CT_SUM'])
            self.leer_arr('LUTGCR', C['CT_C2'], C['CT_SUM'])
            self.sumar(C['CT_G'], C['CT_SUM'])
            self._clamp_resta(C['CT_G'], 512)
            # B = clamp(C0 + LUTBCB[C1] - 256)
            self.copiar(C['CT_B'], C['CT_C0'])
            self.leer_arr('LUTBCB', C['CT_C1'], C['CT_SUM'])
            self.sumar(C['CT_B'], C['CT_SUM'])
            self._clamp_resta(C['CT_B'], 256)

            def tres_comp():
                # salida RGB directa
                self.copiar(C['X50'], C['PIX_OFF'])
                self._escribir_dst(C['X50'], C['CT_R'])
                self.sumar_const(C['X50'], 1)
                self._escribir_dst(C['X50'], C['CT_G'])
                self.sumar_const(C['X50'], 1)
                self._escribir_dst(C['X50'], C['CT_B'])

            def cuatro_comp():
                # YCCK -> CMYK invirtiendo el RGB intermedio
                self.poner(C['CT_SUM'], 255)
                self.restar(C['CT_SUM'], C['CT_R'])
                self.copiar(C['X50'], C['PIX_OFF'])
                self._escribir_dst(C['X50'], C['CT_SUM'])
                self.poner(C['CT_SUM'], 255)
                self.restar(C['CT_SUM'], C['CT_G'])
                self.sumar_const(C['X50'], 1)
                self._escribir_dst(C['X50'], C['CT_SUM'])
                self.poner(C['CT_SUM'], 255)
                self.restar(C['CT_SUM'], C['CT_B'])
                self.sumar_const(C['X50'], 1)
                self._escribir_dst(C['X50'], C['CT_SUM'])
                # K queda tal cual (ya en dst[PIX_OFF+3])

            self.poner(C['X1'], 3)
            self.igual_celda(C['NCOMP'], C['X1'], C['CMP_OK'])
            self.si_celda(C['CMP_OK'], tres_comp, cuatro_comp)
            self.sumar(C['PIX_OFF'], C['NCOMP'])
            self.sumar_const(C['PIX_I'], 1)
        self.mientras(cond_pix, paso_pix)

    def _plan_trans(self):
        C = self.C
        self.poner(C['TRANS'], 0)
        # ncomp==3 -> por defecto YCbCr salvo CT=0 o APP14=0
        self.poner(C['X1'], 3)
        self.igual_celda(C['NCOMP'], C['X1'], C['X2'])

        def es3():
            self.es_cero(C['CT_K'], C['CMP_OK'])

            def ct_ausente():
                # si APP14_T == 0 -> TRANS=0; si no (o desconocido) -> 1
                self.es_cero(C['APP14_T'], C['CMP_OK'])

                def app14_cero():
                    pass
                # if APP14==0 -> TRANS=0; else TRANS=1
                self.poner(C['TRANS'], 1)

                def no_cero():
                    self.poner(C['TRANS'], 0)

                self.si(C['CMP_OK'], no_cero)

            def ct_presente():
                self.es_cero(C['CT_V'], C['CMP_OK'])

                def ct0():
                    pass
                self.poner(C['TRANS'], 1)
                self.si(C['CMP_OK'], lambda: self.poner(C['TRANS'], 0))
            self.si_celda(C['CMP_OK'], ct_ausente, ct_presente)
        self.si(C['X2'], es3)

        def es4():
            self.es_cero(C['CT_K'], C['CMP_OK'])

            def ct_ausente():
                self.poner(C['X1'], 2)
                self.igual_celda(C['APP14_T'], C['X1'], C['CMP_OK'])
                self.poner(C['TRANS'], 0)
                self.si(C['CMP_OK'], lambda: self.poner(C['TRANS'], 2))

            def ct_presente():
                self.poner(C['X1'], 1)
                self.igual_celda(C['CT_V'], C['X1'], C['CMP_OK'])
                self.poner(C['TRANS'], 0)
                self.si(C['CMP_OK'], lambda: self.poner(C['TRANS'], 2))
            self.si_celda(C['CMP_OK'], ct_ausente, ct_presente)
        self.poner(C['X1'], 4)
        self.igual_celda(C['NCOMP'], C['X1'], C['X3'])
        self.si(C['X3'], es4)

    def arrancar(self, params):
        C = self.C
        b = self.b
        # guardar celdas de parámetros del lector
        self.in_cells = dict(params)
        self.init_estado()
        # copiar parámetros runtime a celdas locales
        self.copiar(C['SRC_OFF'], params['src_off'])
        self.copiar(C['SRC_LEN'], params['src_len'])
        self.copiar(C['DST_OFF'], params['dst_off'])
        self.copiar(C['TOT'], params['total'])
        self.copiar(C['W_IMG'], params['w'])
        self.copiar(C['H_IMG'], params['h'])
        self.copiar(C['NCOMP'], params['ncomp'])
        self.copiar(C['CT_K'], params['ct_known'])
        self.copiar(C['CT_V'], params['ct_val'])
        self.init_tablas()
        self.poner(C['APP14_T'], 255)
        self.poner(C['ZERO'], 0)
        # bucle de cabeceras y pasadas
        self.poner(C['POS'], 0)
        self.emitir_soi()
        self.poner(C['DO_DECODE'], 0)
        self.poner(C['FIN'], 0)
        self.poner(C['SCAN_VISTO'], 0)
        self.poner(C['SOS_VISTO'], 0)
        self.poner(C['PG_PROG'], 0)
        # validar dimensiones/ncomp/TOT (tras emitir_soi, que parte ERR=0)
        self._err_si_cero(C['W_IMG'], JERR_GEOMETRIA)
        self._err_si_cero(C['H_IMG'], JERR_GEOMETRIA)
        self.poner(C['X1'], 1)
        self.igual_celda(C['NCOMP'], C['X1'], C['X2'])
        self.poner(C['X1'], 3)
        self.igual_celda(C['NCOMP'], C['X1'], C['X3'])
        self.poner(C['X1'], 4)
        self.igual_celda(C['NCOMP'], C['X1'], C['X4'])
        self.poner(C['X6'], 0)
        self.si(C['X2'], lambda: self.poner(C['X6'], 1))
        self.si(C['X3'], lambda: self.poner(C['X6'], 1))
        self.si(C['X4'], lambda: self.poner(C['X6'], 1))
        self.es_cero(C['X6'], C['X7'])
        self.err_si(C['X7'], JERR_NO_SOPORTADO)
        # PROD_BYTES = W * H * NCOMP
        self._mul_var(C['PROD_BYTES'], C['W_IMG'], C['H_IMG'])
        self._mul_var(C['PROD_BYTES'], C['PROD_BYTES'], C['NCOMP'])
        self._err_si_distinto_celda(C['PROD_BYTES'], C['TOT'],
                                    JERR_GEOMETRIA)
        self._mul_var(C['PIXELS'], C['W_IMG'], C['H_IMG'])

        def recomputar(f):
            self.es_cero(C['ERR'], C['ZFA'])
            self.es_cero(C['FIN'], C['ZFB'])
            self.y_logico(C['ZFA'], C['ZFB'], f)

        def paso():
            self.parse_bucle_cabecera()

            def decodificar():
                self.es_cero(C['PG_PROG'], C['PG_ISBASE'])

                def base_scan():
                    self.decode_scan()

                def prog_scan():
                    self._decode_scan_prog()
                self.si_celda(C['PG_ISBASE'], base_scan, prog_scan)
                self.poner(C['DO_DECODE'], 0)
                self.es_cero(C['ERR'], C['ZFC'])
                self.si(C['ZFC'], self.post_scan_marcador)
            self.si(C['DO_DECODE'], decodificar)
        self.mientras(recomputar, paso)
        # validaciones finales
        self.es_cero(C['ERR'], C['ZFD'])

        def final_ok():
            self.es_cero(C['SOF_VISTO'], C['ZFE'])
            self.err_si(C['ZFE'], JERR_FORMATO)
            self.es_cero(C['SCAN_VISTO'], C['ZFF'])
            self.err_si(C['ZFF'], JERR_FORMATO)
            # todos los componentes decodificados alguna vez
            self.poner(C['IDX_I'], 0)

            def cond_cd(f):
                self.cond_lt_err(C['IDX_I'], C['NCOMP'], f)

            def paso_cd():
                self.leer_arr('CDEC', C['IDX_I'], C['X50'])
                self._err_si_cero(C['X50'], JERR_FORMATO)
                self.sumar_const(C['IDX_I'], 1)
            self.mientras(cond_cd, paso_cd)
            # plan de color y salida
            self.es_cero(C['ERR'], C['CMP_OK'])

            def salir():
                # SOF2: reconstruir (dequant + IDCT + volcado) antes del
                # plan de color, que convierte sobre la salida intercalada.
                self.es_cero(C['PG_PROG'], C['PG_ISBASE'])

                def reconstruir():
                    self._pg_reconstruir()
                self.si_celda(C['PG_ISBASE'], lambda: None, reconstruir)
                self._plan_trans()
                # si TRANS !=0 convertir
                self.es_cero(C['TRANS'], C['X50'])
                self.es_cero(C['X50'], C['CMP_NO'])  # 1 si TRANS!=0
                self.si(C['CMP_NO'],
                        lambda: self._convertir_color(C['TRANS']))
                # si todo bien escribir longitud total
                self.es_cero(C['ERR'], C['CMP_OK'])

                def exito():
                    self.copiar(self.out_len, C['TOT'])
                self.si(C['CMP_OK'], exito)
            self.si(C['CMP_OK'], salir)
            # si fallo, out_len queda 0
        self.si(C['ZFD'], final_ok)


def emitir_dct_runtime(b, *, work, src_base, src_off, src_len,
                       dst_base, dst_off, out_len, total, w, h, ncomp,
                       ct_known, ct_val, src_menos_uno=True,
                       coef_base=COEF_BASE_DEF, coef_cap=COEF_CELDAS_DEF,
                       progresivo=True):
    """Añade a `b` (BF con arena de paso 2) un decodificador DCT runtime.

    `src_off`/`src_len` apuntan al stream JPEG dentro de `src_base` (bytes
    guardados como byte+1 con `src_menos_uno=True`), `dst_off` a la salida
    en `dst_base`, `total` es `I_TOT` y `w`/`h`/`ncomp` la geometría del
    diccionario de imagen PDF.  `out_len` recibe el total de bytes escritos
    (0 si falla).  `coef_base`/`coef_cap` reservan la arena de coeficientes
    del JPEG progresivo (SOF2); `progresivo=False` conserva el rechazo
    limpio de SOF2.  Devuelve el layout `C` con la celda `C['ERR']`
    (0 = ok).
    """
    if b.arena is None:
        raise ValueError('emitir_dct_runtime requiere b.arena')
    C = _layout_optimo(work=work)
    E = _EmisorDCT(b, C, src_base=src_base, dst_base=dst_base,
                   out_len=out_len, src_menos_uno=src_menos_uno,
                   coef_base=coef_base, coef_cap=coef_cap,
                   progresivo=progresivo)
    E.arrancar({
        'src_off': src_off, 'src_len': src_len,
        'dst_off': dst_off, 'total': total,
        'w': w, 'h': h, 'ncomp': ncomp,
        'ct_known': ct_known, 'ct_val': ct_val,
    })
    return C
