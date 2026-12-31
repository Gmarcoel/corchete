"""Emisores Brainfuck para fuentes embebidas: contornos, cobertura y caché.

Completa el camino de fuentes vectoriales embebidas (TrueType, CFF/Type1C,
Type1 clásico y Type3) hacia el lector Brainfuck.  Se apoya en
``fuentes_ttf.py``/``fuentes_type1.py`` como modelos de referencia,
``cobertura.py`` para el relleno con cobertura Q4.4 (16 niveles) en BF puro
y en el pasillo canónico de ``indice.py``/``fuentes_type1_bf.py`` que
``bf2c.py`` baja a ``tape[base + i]`` O(1).

API pública
-----------
Contornos
  ``contorno_normalizado(contorno)``, ``contorno_de_fuente(fuente, codigo,
  gid)``, ``aplanar_contorno(...)``, ``bbox_poligonos(...)``,
  ``contorno_a_celdas(contorno)``, ``emitir_contorno_bf(b, base, contorno)``,
  ``emitir_fuente_contornos_bf(b, fuente, base, codigos=None, ...)``.

Rasterizado BF con antialiasing
  ``emitir_rasterizar_poligonos_bf(b, poligonos, ancho, alto, modo='4bits',
  regla='nonzero', ...)`` emite con ``cobertura.emitir_relleno`` un relleno
  BF real y convierte en BF su buffer ``cov`` (0..16) a:
    - ``'4bits'``: 0..15 (16 se satura a 15);
    - ``'gris'``: 0..255 (16→255, resto c×16);
    - ``'binario'``: 0/255 con umbral 8.
  ``emitir_rasterizar_contorno_bf(b, contorno, ppem=..., ppem_y=...,
  subx=..., suby=..., matriz=..., ...)`` aplana el contorno (``Q``/``C``)
  con ``aplanar_contorno`` y delega en el anterior.  Devuelve un
  diccionario con ``lienzo``, ``salida`` (celdas de cobertura convertidas,
  fila 0 arriba), ``ancho``, ``alto``, ``izquierda``, ``arriba``, ``modo``,
  ``poligonos`` y ``bbox_px``.  El buffer convertido es in-place sobre el
  ``cov`` del ``Lienzo``.
  ``emitir_cobertura_a_gris_bf``, ``emitir_cobertura_a_binario_bf`` y
  ``emitir_empaquetar_nibbles_bf`` son conversores/empaquetadores BF
  autónomos con el pasillo de ``indice.py`` (``cov_base`` por encima de
  ``work+128``).

Caché de glifos BF (256 ranuras por defecto)
  ``crear_cache_bf(...)`` reserva tablas de metadatos (claves, validos,
  anchos, altos, izq, arr; ``ranuras`` celdas cada una) y banco de máscaras
  (``ranuras * maximo * palabras_por_fila`` celdas).  ``emitir_cache_iniciar_bf``
  limpia ``validos``.  ``emitir_cache_guardar_bf(b, marco, clave, ancho,
  alto, izquierda, arriba, celdas, ...)`` inserta una máscara empaquetada en
  nibbles (o copia desde una tabla estática).  ``emitir_cache_buscar_bf(b,
  marco, clave, slot_out, hit_out)`` calcula ``clave % ranuras`` en BF y
  devuelve acierto 0/1.  ``emitir_cache_blit_bf(b, marco, clave, pen_x,
  pen_y, color, fb_base, ancho_pagina, alto_pagina, umbral=0)`` recorre la
  ranura si acierta, extrae los nibbles, recorta a página con comparaciones
  sesgadas por ``BIAS_CACHE`` y escribe ``color`` en el framebuffer de celdas
  ``fb_base + y*ancho_pagina + x``.  ``descriptor_cache(fuente, gid, ppem,
  subx, suby, ...)`` prepara metadatos + celdas uint64 con
  ``fuentes_ttf.EmisorMascaraBF``.

Integración con ``texto.py``/``glifos.py``
  ``texto.PintorGlifoBF.emitir_cache_glifo`` delega en esta caché;
  ``texto.CacheGlifos`` usa 256 ranuras por defecto y la misma cuantización
  (ppem 1/16 px, subpíxel 1/4 px) que ``fuentes_ttf.CacheGlifos``.
  ``glifos.generar_spans_4bits`` exporta spans constantes por fila listos
  para el blit de ``PintorGlifoBF`` (camino de máscara precalculada).

Límites
  - El relleno BF consume polígonos ya aplanados en píxeles al emitir; no
    hay intérprete dinámico de curvas en BF (para tamaños variables se
    emite una máscara por cuantización o se tabulan con ``EmisorMascaraBF``).
  - La cobertura Q4.4 tiene 16 niveles; ``modo='gris'`` deriva 0..255 con
    ``c*16`` (16→255), a 1 nivel de 16 del oráculo Python.
  - Las celdas uint64 grandes (palabras de máscara con nibbles altos) son
    lentas en BF puro porque las copias recorren su valor; ``bf2c.py``
    reconoce el pasillo indexado pero no las copias.  Las pruebas usan
    glifos pequeños.
  - Sin hinting.  La caché no válida bits: si una clave hace hash a una
    ranura ocupada la sobrescribe (hash directo, como ``CacheGlifos``).
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Emisores Brainfuck reales (port runtime de fuentes_bf.py, ver fuentes_ttf.py)
# ---------------------------------------------------------------------------

from bfasm import BF
import indice
import glifos
import inflate


# ---------------------------------------------------------------------------
# Layout de cinta
# ---------------------------------------------------------------------------

def _nombres_escalares():
    nombres = []
    nombres += ['T%d' % i for i in range(8)]
    nombres += ['COND%d' % i for i in range(16)]
    nombres += ['S%d' % i for i in range(16)]
    nombres += ['AUX%d' % i for i in range(8)]
    nombres += ['COR_TMP', 'ZERO']
    nombres += ['UPM', 'NUM_GID', 'NUM_HM', 'LOCA_FMT', 'ES_CFF']
    nombres += ['T_HEAD', 'T_MAXP', 'T_HHEA', 'T_HMTX', 'T_LOCA', 'T_GLYF',
                'T_CMAP', 'T_CFF', 'T_POST']
    nombres += ['T_HEAD_LEN', 'T_MAXP_LEN', 'T_HHEA_LEN', 'T_HMTX_LEN',
                'T_LOCA_LEN', 'T_GLYF_LEN', 'T_CMAP_LEN', 'T_CFF_LEN']
    nombres += [
        'CFF_BASE', 'CFF_HDR', 'CFF_IS_CID', 'CFF_ROS', 'CFF_FDA_OFF',
        'CFF_FDS_OFF',
        'CFF_CS_OFF', 'CFF_CS_N', 'CFF_CS_OFFS', 'CFF_CS_DATA', 'CFF_CS_OSZ',
        'CFF_LSUB_OFF', 'CFF_LSUB_N', 'CFF_LSUB_OFFS', 'CFF_LSUB_DATA',
        'CFF_LSUB_OSZ', 'CFF_LSUB_BIAS',
        'CFF_GSUB_OFF', 'CFF_GSUB_N', 'CFF_GSUB_OFFS', 'CFF_GSUB_DATA',
        'CFF_GSUB_OSZ', 'CFF_GSUB_BIAS',
        'CFF_FDA_N', 'CFF_FDA_OFFS', 'CFF_FDA_DATA', 'CFF_FDA_OSZ',
        'CFF_CHARSET_OFF', 'CFF_PRIV_OFF', 'CFF_PRIV_SIZE', 'CFF_NOMINAL',
        'CFF_DEFAULT',
        'CFF_NAME_N', 'CFF_TOP_N', 'CFF_STR_N', 'CFF_TOP_OFFS',
        'CFF_TOP_DATA', 'CFF_TOP_OSZ', 'CFF_TOP_FIN',
    ]
    nombres += ['IDX_N', 'IDX_OSZ', 'IDX_OFFS', 'IDX_DATA', 'IDX_FIN',
                'IDX_START', 'IDX_END', 'IDX_A', 'IDX_B', 'IDX_C', 'IDX_D',
                'IDX_E', 'IDX_F', 'IDX_G', 'IDX_H', 'IDX_I', 'IDX_J',
                'IDX_K', 'IDX_L', 'IDX_M', 'IDX_N2', 'IDX_O', 'IDX_P']
    nombres += [
        'DIC_START', 'DIC_END', 'DIC_POS', 'DIC_B0', 'DIC_B1', 'DIC_M',
        'DIC_N', 'DIC_OP', 'DIC_ESC', 'DIC_NSTK', 'DIC_I', 'DIC_TMP',
        'STK_N', 'STK_OFF',
        'CS_POS', 'CS_END', 'CS_B0', 'CS_B1', 'CS_OP', 'CS_ESC', 'CS_M',
        'CS_N', 'CS_TMP', 'CS_TMP2', 'CS_K', 'CS_CNT', 'CS_ARG', 'CS_ARG2',
        'CS_FLAG', 'CS_FLAG2', 'CS_TERM', 'CS_STEMS', 'CS_DX_M', 'CS_DX_N',
        'CS_DY_M', 'CS_DY_N', 'CS_WIDTH_SET', 'CS_FR_DEPTH', 'CS_POS_RET',
        'CS_END_RET', 'CS_LOOP', 'CS_LTV', 'CS_NARGS', 'CS_IDX',
        'CS_VAL_M', 'CS_VAL_N', 'CS_POS2', 'CS_SUB', 'CS_FD', 'CS_T3',
        'CS_T4', 'CS_DIR', 'CS_PAR', 'CS_OP2', 'CS_IDX2', 'CS_NARGS2',
        'CS_FLAG3', 'CS_FLAG4',
    ]
    nombres += [
        'GID', 'GID_I', 'N_PUNTOS', 'N_CONT', 'PT_I', 'CONT_I', 'END_I',
        'XACT_M', 'XACT_N', 'YACT_M', 'YACT_N', 'DX_M', 'DX_N', 'DY_M',
        'DY_N', 'G_START', 'G_END', 'G_GLEN', 'TT_NCONT', 'TT_NPTS',
        'TT_POS', 'TT_INSTR', 'TT_I', 'TT_K', 'TT_B0', 'TT_F1', 'TT_F2',
        'TT_BIT', 'TT_TMP', 'TT_TMP2', 'TT_GLEN', 'TT_FLAG', 'TT_OFF',
        'TT_LEN', 'TT_EXTRA',
    ]
    # curvas de Type 2: operador, cupos y las seis diferencias de una curva
    nombres += ['PT_CLASE', 'CV_OP', 'CV_R', 'CV_ACT', 'CV_F', 'CV_L',
                'CV_RR', 'CV_HI', 'CV_HF', 'CV_ALT', 'CV_XM', 'CV_XN',
                'CV_TM', 'CV_TN']
    nombres += ['CV_D%d%s' % (i, c) for i in range(6) for c in 'MN']
    nombres += ['ANCHO_FUENTE_M', 'ANCHO_FUENTE_N', 'ANCHO_MIL', 'ANCHO_PX']
    nombres += [
        'P_PIXEL', 'COL', 'ROW', 'SX_M', 'SX_N', 'SY_M', 'SY_N', 'WIND',
        'PIX', 'FILA_BITS', 'RA_I', 'RA_J', 'RA_C', 'RA_EDGE', 'RA_X0M',
        'RA_X0N', 'RA_Y0M', 'RA_Y0N', 'RA_X1M', 'RA_X1N', 'RA_Y1M', 'RA_Y1N',
        'RA_DXM', 'RA_DXN', 'RA_DYM', 'RA_DYN', 'RA_T1M', 'RA_T1N',
        'RA_T2M', 'RA_T2N', 'RA_T3M', 'RA_T3N', 'RA_T4M', 'RA_T4N',
        'RA_T5M', 'RA_T5N', 'RA_T6M', 'RA_T6N', 'RA_T7M', 'RA_T7N',
        'RA_T8M', 'RA_T8N', 'RA_T9M', 'RA_T9N',
        'RA_XCAP_M', 'RA_XCAP_N', 'RA_DX1_M', 'RA_DX1_N', 'RA_DY1_M',
        'RA_DY1_N', 'RA_DX0_M', 'RA_DX0_N', 'RA_DY0_M', 'RA_DY0_N',
        'RA_LEFT_M', 'RA_LEFT_N', 'RA_RIGHT_M', 'RA_RIGHT_N',
        'RA_T10M', 'RA_T10N', 'RA_T11M', 'RA_T11N',
    ]
    nombres += ['FILA0', 'FILA1', 'FILA2', 'FILA3', 'FILA4', 'FILA5',
                'FILA6', 'FILA7']
    # programas de fuente en la región propia y su caché
    # (fuentes_contornos_runtime)
    nombres += ['FB_BASE', 'FB_LEN', 'FU_LISTA', 'FU_RES', 'FU_HAYENC', 'FU_SIMB',
                'FU_NOSIMB',
                'FF_SRC', 'FF_BY', 'FF_OBJ', 'FF_PASO', 'FF_I', 'FF_IND',
                'FF_T1', 'FF_T2', 'FF_BAS', 'FF_LON', 'FF_LIM', 'FF_TOPE', 'FF_OTRA',
                'FF_MAPA', 'FF_FUENTE', 'FF_N', 'FF_LIBRE', 'FF_ACT', 'AV_FINO',
                'MP_BASE', 'MP_LEN', 'SUB_U', 'SUB_S', 'SUB_M', 'SUB_RG']
    for i in range(24):
        nombres += ['FF_CLA%d' % i, 'FF_INI%d' % i, 'FF_TAM%d' % i,
                    'FF_DIC%d' % i]
    # glifos TrueType compuestos
    nombres += ['TT_INI', 'CP_N', 'CP_EST', 'CP_CUPO', 'CP_K', 'CP_IDX',
                'CP_FLG', 'CP_POS', 'CP_P0', 'CP_C0', 'CP_VM', 'CP_VN']
    nombres += ['CP_%s%s' % (v, c) for v in ('A', 'B', 'C', 'D', 'E', 'F',
                                             'X', 'Y', 'P', 'Q', 'R')
                for c in 'MN']
    # hflex, hflex1 y flex1; Private del FD en uso
    nombres += ['FX%d%s' % (i, c) for i in range(12) for c in 'MN']
    nombres += ['CFF_ENC_OFF', 'CFF_STR_OFFS', 'CFF_STR_DATA', 'CFF_STR_OSZ',
                'CFF_FD', 'CFF_FD_ACT']
    # Type 1 clásico (fuente_tipo1) y glifos hechos de letra y acento
    nombres += ['ES_T1', 'T1_ENC', 'T1_SUBT', 'T1_GLT', 'T1_PSM', 'T1_PSN',
                'T1_FLEX', 'T1_FN', 'SE_ACT', 'SE_HECHO', 'SE_SIGUE', 'SE_K',
                'SE_GID', 'SE_BASE', 'SE_ACENTO', 'SE_CLAVE', 'SE_XM',
                'SE_XN', 'SE_YM', 'SE_YN', 'SG_XM', 'SG_XN', 'SG_YM', 'SG_YN']
    # /FontMatrix que no es una escala: b, c y d entre a, en 1/65536
    nombres += ['CFF_FM', 'CFF_FMI', 'CFF_FMT', 'MT_HAY']
    nombres += ['MT_%s%s' % (v, c) for v in 'BCD' for c in 'MN']
    # avances de la fuente en uso (fuentes_contornos_runtime)
    nombres += ['FF_EPOCA', 'WA_BANCO', 'WA_ULTIMO', 'WA_SELLO'] + ['WA_%s' % c for c in 'INVFA']
    # filtros del stream de la fuente
    nombres += ['FL_%s' % x for x in ('POS', 'COD', 'OK', 'K1', 'K2', 'N',
                                      'SIG', 'ARR', 'ASC', 'ACC', 'CNT',
                                      'BY', 'DES', 'FIN', 'T1', 'T2', 'Q',
                                      'R', 'SAL')]
    nombres += ['TW%d' % i for i in range(48)]
    nombres += ['TX%d' % i for i in range(32)]
    nombres += ['W%d' % i for i in range(48)]
    nombres += ['H%d' % i for i in range(160)]
    nombres += ['CS_LLAM']
    # subrutinas que solo mueven el punto: ver _sm_mira
    nombres += ['CT_SOLO'] + ['SM_' + n for n in (
        'ACT', 'OK', 'MOV', 'PROF', 'CL', 'CLA', 'I', 'Q', 'F', 'XM', 'XN', 'YM', 'YN',
        'AM', 'AN', 'BM', 'BN', 'G', 'H', 'P', 'S', 'V')]
    if len(set(nombres)) != len(nombres):
        raise AssertionError('nombres escalares duplicados')
    return tuple(nombres)


_ESCALARES = _nombres_escalares()


BITS_SM = 6             # subrutinas que solo mueven que se recuerdan
MAX_LLAMADAS = 2000     # subrutinas que puede llamar el programa de una letra
MAX_COMPUESTOS = 6      # compuestos dentro de compuestos
CP_MARCO = 16           # celdas de cada uno en CP_PILA


def _arrays(max_puntos, max_pila, max_sub):
    return (
        ('XM', max_puntos), ('XN', max_puntos),
        ('YM', max_puntos), ('YN', max_puntos),
        ('INI_CONT', max_puntos), ('FIN_CONT', max_puntos),
        ('PILA_M', max_pila), ('PILA_N', max_pila),
        ('SUB_POS', max_sub), ('SUB_END', max_sub),
        ('TT_FLAGS', max_puntos),
        ('CP_PILA', MAX_COMPUESTOS * CP_MARCO),
        ('FILAS_ARR', 8),
        *(('SMT_' + n, 1 << BITS_SM) for n in ('CL', 'XM', 'XN', 'YM', 'YN')),
    )


def disposicion_fuentes_bf(cap_buf=4096, max_puntos=128, max_pila=48,
                           max_sub=16):
    """Devuelve el mapa de celdas de la cinta para fuentes embebidas BF.

    Claves destacadas:
      - `CORREDOR`: pasillo de `indice.py` por debajo de todas las matrices.
      - `B_<ARR>` y `N_<ARR>`: base (elemento 0) y tamano de cada matriz
        invertida (`elemento i` en `B_ARR - i`).
      - `BUF` y `B_BUF`: inicio y base invertida del buffer de bytes de la
        fuente (`CAP_BUF` bytes); para leer el byte `off` se usa
        `idx = CAP_BUF - 1 - off` con `base = B_BUF`.
      - Escalares con nombre propio (`UPM`, `NUM_GID`, `T_HEAD`, `FILA0`..,
        `W0`..) y los temporales internos `T0..T7`, `AUX0..AUX7`.
    """
    cap_buf = int(cap_buf)
    max_puntos = int(max_puntos)
    max_pila = int(max_pila)
    max_sub = int(max_sub)
    if cap_buf < 8 or max_puntos < 4 or max_pila < 8 or max_sub < 2:
        raise ValueError('dimensiones de layout demasiado pequenas')
    max_idx = max(cap_buf - 1, max_puntos - 1, max_pila - 1, max_sub - 1,
                  MAX_COMPUESTOS * CP_MARCO - 1)
    corredor = max_idx + 16
    L = {
        'CORREDOR': corredor,
        'CAP_BUF': cap_buf,
        'MAX_PUNTOS': max_puntos,
        'MAX_PILA': max_pila,
        'MAX_SUB': max_sub,
    }
    ocupado = corredor + 4
    for nombre in _ESCALARES:
        L[nombre] = ocupado
        ocupado += 1
    for nombre, tam in _arrays(max_puntos, max_pila, max_sub):
        L['B_' + nombre] = ocupado + tam - 1
        L['N_' + nombre] = tam
        ocupado += tam
    L['BUF'] = ocupado
    L['B_BUF'] = ocupado + cap_buf - 1
    L['FILAS'] = L['FILA0']
    return L


# ---------------------------------------------------------------------------
# Macros basicas sobre BF con banco de temporales T0..T7 siempre a cero
# ---------------------------------------------------------------------------

class _Ops:
    def __init__(self, b, L):
        self.b = b
        self.L = L
        self.T = [L['T%d' % i] for i in range(8)]
        self.C = [L['COND%d' % i] for i in range(16)]
        self._cdepth = 0

    def clear(self, addr):
        self.b.clear(addr)

    def set(self, addr, val):
        self.b.set(addr, int(val))

    def add(self, addr, n):
        n = int(n)
        if n == 0:
            return
        if n > 0:
            while n > 2000:
                self.b.add(addr, 2000)
                n -= 2000
            self.b.add(addr, n)
        else:
            self.sub(addr, -n)

    def sub(self, addr, n):
        n = int(n)
        if n == 0:
            return
        if n > 0:
            while n > 2000:
                self.b.sub(addr, 2000)
                n -= 2000
            self.b.sub(addr, n)
        else:
            self.add(addr, -n)

    def copy(self, src, dst):
        """dst += src; conserva src. Usa T0 (a cero)."""
        assert src != dst
        t = self.T[0]
        self.b.clear(t)
        self.b.copy(src, dst, t)
        self.b.clear(t)

    def move(self, src, dst):
        """dst += src; src = 0."""
        self.b.move(src, dst)

    def add_cell(self, dst, src):
        """dst += src conservando src."""
        if self.b._usar_intrinsecos():
            t = self.L['S7']
            self.clear(t)
            if dst != src:
                self.b.copy(src, dst, t)
            else:
                self.b.move(src, t)
                self.b.while_(t, lambda: (self.b.add(dst, 2), self.b.sub(t, 1)))
            self.clear(t)
            return
        if dst == src:
            t = self.T[0]
            self.b.clear(t)
            self.b.copy(src, t, self.T[1])
            self.b.clear(self.T[1])
            self.b.move(t, dst)
            return
        t = self.T[0]
        self.b.clear(t)
        self.b.copy(src, t, self.T[1])
        self.b.clear(self.T[1])
        self.b.move(t, dst)

    def sub_celda(self, dst, src):
        """dst -= src (mod 2^64) conservando src; coste O(src)."""
        if self.b._usar_intrinsecos():
            a = self.L['S6']
            indice.resta_rapida(self.b, a, dst, dst, src, a, a, a)
            return
        t = self.T[0]
        self.b.clear(t)
        self.b.copy(src, t, self.T[1])
        self.b.clear(self.T[1])
        self.b.at(t)
        # while t: dst -= 1; t -= 1
        def cuerpo():
            self.b.sub(dst, 1)
            self.b.sub(t, 1)
        self.b.while_(t, cuerpo)

    def if_(self, cond, body):
        self.b.if_(cond, body)

    def while_(cond, body):
        self.b.while_(cond, body)

    def _cond(self):
        d = self._cdepth
        if d >= len(self.C):
            raise RuntimeError('demasiados if anidados en el emisor')
        self._cdepth += 1
        return self.C[d]

    def if_zero(self, cond, body):
        """if cond == 0: body(); conserva cond.

        Construye el complemento booleano (1 si cond==0) en una celda COND
        propia del nivel de anidamiento, para que el cuerpo pueda llamar a
        otras macros (incluidos if anidados) sin pisar el bucle exterior.
        """
        c = self._cond()
        t = self.T[0]
        try:
            self.b.set(c, 1)
            self.b.clear(t)
            self.b.copy(cond, t, self.T[1])
            self.b.clear(self.T[1])
            self.b.if_(t, lambda: self.b.set(c, 0))
            self.b.if_(c, body)
        finally:
            self._cdepth -= 1

    def if_nonzero(self, cond, body):
        """if cond != 0: body(); conserva cond."""
        c = self._cond()
        try:
            self.b.clear(c)
            self.b.copy(cond, c, self.T[0])
            self.b.clear(self.T[0])
            self.b.if_(c, body)
        finally:
            self._cdepth -= 1

    def igual_const(self, addr, val, out):
        """out = (addr == val) sin restar con desbordamiento.

        No se usa addr-val (que seria 2^64-1 si addr<val y haria un bucle
        [-] de 2^64 pasos en BF puro): se compara con dos lt en magnitud
        pequena.  Conserva addr.
        """
        c = self.T[4]
        f1 = self.T[5]
        f2 = self.T[6]
        self.set(out, 1)
        self.set(c, int(val))
        self.lt(addr, c, f1)
        self.lt(c, addr, f2)
        self.if_nonzero(f1, lambda: self.clear(out))
        self.if_nonzero(f2, lambda: self.clear(out))
        self.b.clear(c)
        self.b.clear(f1)
        self.b.clear(f2)

    def igual_celda(self, a, c, out):
        """out = (a == c) via dos lt; conserva a y c (sin restas envueltas)."""
        f1 = self.T[5]
        f2 = self.T[6]
        self.set(out, 1)
        self.lt(a, c, f1)
        self.lt(c, a, f2)
        self.if_nonzero(f1, lambda: self.clear(out))
        self.if_nonzero(f2, lambda: self.clear(out))
        self.b.clear(f1)
        self.b.clear(f2)

    def lt(self, a, c, out):
        """out = (a < c) sin signo; conserva a y c."""
        t0, t1, t2, t3 = self.T[0], self.T[1], self.T[2], self.T[3]
        self.b.lt(a, c, out, t0, t1, t2, scratch=t3)

    def mul256(self, addr):
        """addr *= 256 (desplazamiento O(1) en bf2c; conserva el valor)."""
        if self.b._usar_intrinsecos():
            t = self.T[0]
            indice.desplazar_izq_pow2(
                self.b, anchor=self.T[7], shift=8, val=addr, out=t,
                kcell=self.T[1], t1=self.T[2])
            self.clear(addr)
            self.move(t, addr)
            return
        t = self.T[0]
        for _ in range(8):
            self.b.clear(t)
            self.b.copy(addr, t, self.T[1])
            self.b.clear(self.T[1])
            self.b.move(t, addr)

    def mul_const(self, src, k, dst):
        """dst = src * k (constante pequena); conserva src."""
        self.clear(dst)
        for _ in range(int(k)):
            self.add_cell(dst, src)

    def mul_celda(self, a, c, dst):
        """dst = a * c (sin signo); conserva a y c; coste O(a*c)."""
        assert dst != a and dst != c
        self.clear(dst)
        t = self.T[5]
        self.clear(t)
        self.copy(c, t)
        # add_cell usa T0/T1; t vive en T5.
        def paso():
            self.add_cell(dst, a)
            self.b.sub(t, 1)
        self.b.while_(t, paso)
        self.clear(t)

    def div2(self, src, out):
        """out = src // 2; conserva src; coste O(src)."""
        assert out != src
        if self.b._usar_intrinsecos():
            self.partir(src, 1, out, self.T[4])
            self.clear(self.T[4])
            return
        t = self.T[5]
        c2 = self.T[4]
        flag = self.T[6]
        self.clear(out)
        self.clear(t)
        self.copy(src, t)
        self.clear(c2)
        self.set(c2, 2)
        self.clear(flag)

        def paso():
            self.lt(t, c2, flag)
            # flag == 1 -> t es 1 (el bucle solo entra con t != 0)
            self.if_nonzero(flag, lambda: self.b.sub(t, 1))
            def mayor():
                self.b.sub(t, 2)
                self.b.add(out, 1)
            self.if_zero(flag, mayor)
            self.clear(flag)

        self.b.while_(t, paso)
        self.clear(t)
        self.clear(c2)
        self.clear(flag)

    def partir(self, src, bits, q, r):
        """q = src >> bits; r = lo que sobra.  Conserva src."""
        t = self.L
        indice.descomponer_pow2(
            self.b, anchor=t['S7'], shift=bits, val=src, q=q, rem=r,
            kcell=self.T[0], flag=self.T[1], less=self.T[2], ge=self.T[3],
            t1=self.T[5], t2=self.T[6], t3=self.T[7], t4=t['S6'])

    def por16(self, addr):
        """addr *= 16"""
        for _ in range(4):
            self.add_cell(addr, addr)

    def mul1000(self, src, dst):
        """dst = src * 1000 = (512+256+128+64+32+8)*src por bits."""
        assert dst != src
        self.clear(dst)
        p = self.T[5]
        u = self.T[6]
        self.clear(p)
        self.copy(src, p)
        for _ in range(3):
            self.add_cell(p, p)
        # p = src*2^k con k=3..9; se suma cuando el bit esta en 1000.
        for k in range(3, 10):
            if (1000 >> k) & 1:
                self.add_cell(dst, p)
            # duplicar p: u = p; p += u; u = 0
            self.clear(u)
            self.copy(p, u)
            self.b.move(u, p)
        self.clear(p)
        self.clear(u)

    def div_mod(self, num, den, q, r):
        """q = num // den, r = num % den (sin signo); conserva num y den."""
        assert q != num and q != den and r != num and r != den and q != r
        self.clear(q)
        self.clear(r)
        self.add_cell(r, num)
        seguir = self.T[5]
        flag = self.T[6]
        self.clear(seguir)
        self.set(seguir, 1)
        self.clear(flag)

        def paso():
            self.lt(r, den, flag)  # flag = (r < den)
            self.if_nonzero(flag, lambda: self.clear(seguir))
            def restar():
                self.sub_celda(r, den)
                self.b.add(q, 1)
            self.if_zero(flag, restar)

        self.b.while_(seguir, paso)
        self.clear(seguir)
        self.clear(flag)


# ---------------------------------------------------------------------------
# Lectura de bytes / enteros big-endian del buffer de fuente
# ---------------------------------------------------------------------------

def _pon(e, src, dst):
    """dst = src (copiar; limpia dst antes)."""
    e.clear(dst)
    e.copy(src, dst)


def leer_byte(e, off, out):
    """out = buffer[off] (off absoluto dentro del buffer de fuente)."""
    L = e.L
    idx = L['AUX0']
    if 'FF_ARENA' in L:
        # la fuente activa, en la región de fuentes; 0 si se sale
        _pon(e, off, idx)
        e.lt(idx, L['FB_LEN'], L['FF_T1'])
        e.add_cell(idx, L['FB_BASE'])
        e.clear(out)
        e.b.if_(L['FF_T1'], lambda: inflate.leer_dinamico(
            e.b, L['FF_ARENA'], idx, out, L['COR_TMP']))
        e.clear(idx)
        return
    e.set(idx, L['CAP_BUF'] - 1)
    e.sub_celda(idx, off)
    e.clear(L['COR_TMP'])
    indice.leer_idx(e.b, corredor=L['CORREDOR'], base=L['B_BUF'], idx=idx,
                    out=out, tmp=L['COR_TMP'])
    e.clear(idx)


def leer_u16(e, off, out):
    """out = u16 big-endian en buffer[off]."""
    L = e.L
    pos = L['AUX1']
    hi = L['AUX2']
    lo = L['AUX3']
    _pon(e, off, pos)
    e.add(pos, 1)
    leer_byte(e, off, hi)
    leer_byte(e, pos, lo)
    e.mul256(hi)
    e.clear(out)
    e.copy(hi, out)
    e.add_cell(out, lo)
    e.clear(pos)
    e.clear(hi)
    e.clear(lo)


def leer_u32(e, off, out):
    """out = u32 big-endian en buffer[off]."""
    L = e.L
    pos = L['AUX1']
    b = L['AUX2']
    _pon(e, off, pos)
    e.clear(out)
    for i in range(4):
        if i:
            e.mul256(out)
        leer_byte(e, pos, b)
        e.add_cell(out, b)
        e.add(pos, 1)
    e.clear(pos)
    e.clear(b)


def leer_s16(e, off, mag, neg):
    """mag/neg (0/1) = s16 big-endian con signo en buffer[off]."""
    L = e.L
    hi = L['AUX2']
    lo = L['AUX3']
    pos = L['AUX1']
    tmp = L['AUX4']
    flag = L['AUX5']
    c128 = L['AUX6']
    _pon(e, off, pos)
    e.add(pos, 1)
    leer_byte(e, off, hi)
    leer_byte(e, pos, lo)
    e.set(c128, 128)
    e.lt(hi, c128, flag)  # flag = hi < 128 (positivo)
    e.clear(mag)
    e.clear(neg)

    def positivo():
        _pon(e, hi, tmp)
        e.mul256(tmp)
        e.add_cell(tmp, lo)
        _pon(e, tmp, mag)

    def negativo():
        e.set(neg, 1)
        _pon(e, hi, tmp)
        e.set(L['AUX7'], 255)
        e.sub_celda(L['AUX7'], tmp)  # AUX7 = 255 - hi
        _pon(e, L['AUX7'], tmp)
        e.mul256(tmp)
        e.add(tmp, 256)
        e.sub_celda(tmp, lo)         # (255-hi)*256 + 256 - lo
        _pon(e, tmp, mag)
        e.clear(L['AUX7'])

    e.if_nonzero(flag, positivo)
    e.if_zero(flag, negativo)
    e.clear(hi)
    e.clear(lo)
    e.clear(pos)
    e.clear(tmp)
    e.clear(flag)
    e.clear(c128)


def leer_s32(e, off, mag, neg):
    """mag/neg = s32 big-endian con signo en buffer[off]."""
    L = e.L
    pos = L['AUX1']
    b = L['AUX2']
    flag = L['AUX5']
    c128 = L['AUX6']
    t = L['AUX3']
    _pon(e, off, pos)
    leer_byte(e, pos, b)
    e.set(c128, 128)
    e.lt(b, c128, flag)  # positivo si primer byte < 128
    e.clear(mag)
    e.clear(neg)

    def positivo():
        _pon(e, off, pos)
        e.clear(mag)
        for i in range(4):
            if i:
                e.mul256(mag)
            leer_byte(e, pos, b)
            e.add_cell(mag, b)
            e.add(pos, 1)
        e.clear(neg)

    def negativo():
        e.set(neg, 1)
        _pon(e, off, pos)
        e.clear(mag)
        for i in range(4):
            if i:
                e.mul256(mag)
            leer_byte(e, pos, b)
            e.set(t, 255)
            e.sub_celda(t, b)
            e.add_cell(mag, t)
            e.add(pos, 1)
        e.add(mag, 1)

    e.if_nonzero(flag, positivo)
    e.if_zero(flag, negativo)
    e.clear(pos)
    e.clear(b)
    e.clear(flag)
    e.clear(c128)
    e.clear(t)


def leer_entero_be(e, pos, nbytes, out):
    """out = entero big-endian de `nbytes` bytes (1..4) en buffer[pos]."""
    L = e.L
    p = L['IDX_I']
    k = L['IDX_J']
    b = L['IDX_K']
    _pon(e, pos, p)
    _pon(e, nbytes, k)
    e.clear(out)
    e.b.while_(k, lambda: _paso_entero_be(e, p, k, b, out))
    e.clear(p)
    e.clear(k)
    e.clear(b)


def _paso_entero_be(e, p, k, b, out):
    e.mul256(out)
    leer_byte(e, p, b)
    e.add_cell(out, b)
    e.add(p, 1)
    e.sub(k, 1)


def leer_arr(e, nombre, idx, out):
    """out = matriz indirecta nombre[idx]."""
    L = e.L
    e.b.clear(L['COR_TMP'])
    indice.leer_idx(e.b, corredor=L['CORREDOR'], base=L['B_' + nombre],
                    idx=idx, out=out, tmp=L['COR_TMP'])


def escribir_arr(e, nombre, idx, val):
    """matriz indirecta nombre[idx] = val."""
    L = e.L
    e.b.clear(L['COR_TMP'])
    indice.escribir_idx(e.b, corredor=L['CORREDOR'], base=L['B_' + nombre],
                        idx=idx, val=val, tmp=L['COR_TMP'])


# ---------------------------------------------------------------------------
# Aritmetica con signo: pares (magnitud, negativo 0/1)
# ---------------------------------------------------------------------------

def scero(e, m, n):
    e.clear(m)
    e.clear(n)


def scopiar(e, sm, sn, dm, dn):
    _pon(e, sm, dm)
    _pon(e, sn, dn)


def _sadd_body(e, am, an, bm, bn, om, on):
    S = [e.L['S%d' % i] for i in range(6)]

    def copiar_b():
        _pon(e, bm, om)
        _pon(e, bn, on)

    def a_nz():
        def ambos_nz():
            e.igual_celda(an, bn, S[2])  # misma raiz de signo

            def misma():
                _pon(e, am, om)
                e.add_cell(om, bm)
                _pon(e, an, on)

            def distinta():
                e.lt(am, bm, S[4])

                def a_menor():
                    _pon(e, bm, om)
                    e.sub_celda(om, am)
                    _pon(e, bn, on)

                def a_mayor():
                    _pon(e, am, om)
                    e.sub_celda(om, bm)
                    _pon(e, an, on)

                e.if_nonzero(S[4], a_menor)
                e.if_zero(S[4], a_mayor)

            e.if_nonzero(S[2], misma)
            e.if_zero(S[2], distinta)

        e.igual_const(bm, 0, S[1])
        e.if_nonzero(S[1], lambda: scopiar(e, am, an, om, on))
        e.if_zero(S[1], ambos_nz)

    e.igual_const(am, 0, S[0])
    e.if_nonzero(S[0], copiar_b)
    e.if_zero(S[0], a_nz)


def sadd(e, am, an, bm, bn, om, on):
    scero(e, om, on)
    _sadd_body(e, am, an, bm, bn, om, on)


def sneg(e, am, an, om, on):
    """o = -a. Usa S7."""
    _pon(e, am, om)
    e.clear(on)
    flag = e.L['S7']
    e.igual_const(am, 0, flag)

    def no_cero():
        e.igual_const(an, 0, flag)
        e.if_nonzero(flag, lambda: e.set(on, 1))

    e.if_zero(flag, no_cero)
    e.clear(flag)


def ssub(e, am, an, bm, bn, om, on):
    """o = a - b; usa S8/S9 como pareja negada temporal."""
    nm, nn = e.L['S8'], e.L['S9']
    sneg(e, bm, bn, nm, nn)
    sadd(e, am, an, nm, nn, om, on)
    e.clear(nm)
    e.clear(nn)


def smul(e, am, an, bm, bn, om, on):
    """o = a * b (signo y magnitud). Usa S0..S2."""
    S = [e.L['S%d' % i] for i in range(4)]
    scero(e, om, on)
    e.igual_const(am, 0, S[0])

    def am_nz():
        def ambos():
            if e.b._usar_intrinsecos():
                t = S[3]
                e.clear(t)
                indice.desplazar_izq_pow2(
                    e.b, anchor=e.L['S7'], shift=16, val=am, out=t,
                    kcell=e.L['S4'], t1=e.L['S5'])
                w = [e.L['S%d' % i] for i in range(8, 16)]
                indice.mul_q16(e.b, e.L['S7'], t, bm, om, w, e.L['S6'])
                e.clear(t)
            else:
                e.mul_celda(am, bm, om)
            e.clear(on)
            e.igual_celda(an, bn, S[2])
            e.if_zero(S[2], lambda: e.set(on, 1))

        e.igual_const(bm, 0, S[1])
        e.if_zero(S[1], ambos)

    e.if_zero(S[0], am_nz)


def slt(e, am, an, bm, bn, out):
    """out = 1 si a < b (signo y magnitud), si no 0; a,b sin tocar."""
    S = [e.L['S%d' % i] for i in range(8)]
    e.clear(out)
    e.igual_const(am, 0, S[0])
    e.igual_const(bm, 0, S[1])

    def a_cero():
        # 0 < b iff bm != 0 y bn == 0
        def b_nz():
            e.igual_const(bn, 0, S[3])
            e.if_nonzero(S[3], lambda: e.set(out, 1))

        e.igual_const(bm, 0, S[2])
        e.if_zero(S[2], b_nz)

    def a_nz():
        def b_cero():
            e.if_nonzero(an, lambda: e.set(out, 1))

        def b_nz():
            e.igual_celda(an, bn, S[2])

            def mismo():
                def pos():
                    e.lt(am, bm, S[4])
                    e.if_nonzero(S[4], lambda: e.set(out, 1))

                def neg():
                    e.lt(bm, am, S[4])
                    e.if_nonzero(S[4], lambda: e.set(out, 1))

                e.igual_const(an, 0, S[3])
                e.if_nonzero(S[3], pos)
                e.if_zero(S[3], neg)

            def distinto():
                e.if_nonzero(an, lambda: e.set(out, 1))

            e.if_nonzero(S[2], mismo)
            e.if_zero(S[2], distinto)

        e.igual_const(bm, 0, S[5])
        e.if_nonzero(S[5], b_cero)
        e.if_zero(S[5], b_nz)

    e.if_nonzero(S[0], a_cero)
    e.if_zero(S[0], a_nz)


# ---------------------------------------------------------------------------
# CFF: INDEX, DICT, Private, Type 2
# ---------------------------------------------------------------------------

def cff_index_meta(e, off):
    """Lee la cabecera del INDEX CFF en buffer[off] y deja en IDX_*:
    N (count), OSZ, OFFS (inicio de offsets), DATA (inicio de datos), FIN
    (offset absoluto tras el INDEX)."""
    L = e.L
    n = L['IDX_N']
    osz = L['IDX_OSZ']
    offs = L['IDX_OFFS']
    data = L['IDX_DATA']
    fin = L['IDX_FIN']
    A = L['IDX_A']
    B = L['IDX_B']
    C = L['IDX_C']
    D = L['IDX_D']
    E = L['IDX_E']
    F = L['IDX_F']
    G = L['IDX_G']
    H = L['IDX_H']
    leer_u16(e, off, n)
    e.igual_const(n, 0, A)

    def vacio():
        e.clear(osz)
        e.clear(offs)
        _pon(e, off, data)
        e.add(data, 2)
        _pon(e, data, fin)

    def lleno():
        _pon(e, off, A)
        e.add(A, 3)
        _pon(e, A, offs)
        _pon(e, off, B)
        e.add(B, 2)
        e.clear(osz)
        leer_byte(e, B, osz)
        # data = offs + (n+1)*osz
        _pon(e, n, C)
        e.add(C, 1)
        e.mul_celda(osz, C, D)
        _pon(e, offs, E)
        e.add_cell(E, D)
        _pon(e, E, data)
        # posicion del ultimo offset = offs + n*osz
        e.mul_celda(n, osz, C)
        _pon(e, offs, F)
        e.add_cell(F, C)
        e.clear(G)
        leer_entero_be(e, F, osz, G)
        _pon(e, data, H)
        e.add_cell(H, G)
        e.sub(H, 1)
        _pon(e, H, fin)

    e.if_nonzero(A, vacio)
    e.if_zero(A, lleno)


def cff_index_entrada(e, idx, start, end):
    """Con la metadata IDX_* vigente, calcula los limites absolutos de la
    entrada `idx` del INDEX: buffer[start:end]."""
    L = e.L
    offs = L['IDX_OFFS']
    osz = L['IDX_OSZ']
    data = L['IDX_DATA']
    A = L['IDX_A']
    B = L['IDX_B']
    C = L['IDX_C']
    D = L['IDX_D']
    e.mul_celda(idx, osz, C)     # C = idx*osz
    _pon(e, offs, A)
    e.add_cell(A, C)             # pos_i
    e.clear(B)
    leer_entero_be(e, A, osz, B)  # off_i
    _pon(e, A, D)
    e.add_cell(D, osz)           # pos_j
    e.clear(C)
    leer_entero_be(e, D, osz, C)  # off_j
    _pon(e, data, A)
    e.add_cell(A, B)
    e.sub(A, 1)
    _pon(e, A, start)
    _pon(e, data, D)
    e.add_cell(D, C)
    e.sub(D, 1)
    _pon(e, D, end)


def cff_bias(e, count, out):
    """out = bias de subrutinas CFF segun `count` (107/1131/32768)."""
    L = e.L
    M = L['IDX_M']
    F = L['IDX_N2']
    e.clear(out)
    e.set(M, 1240)
    e.lt(count, M, F)

    def resto():
        e.set(M, 33900)
        e.lt(count, M, F)

        def grande():
            e.set(out, 32768)

        e.if_zero(F, grande)
        e.if_nonzero(F, lambda: e.set(out, 1131))

    e.if_nonzero(F, lambda: e.set(out, 107))
    e.if_zero(F, resto)


def _saltar_real_dict(e, pos, end, run, byte, counter, q, r, flag, c16):
    """Consume un numero real DICT (nibbles hasta 0xF); max 16 bytes."""
    L = e.L
    e.set(run, 1)
    e.set(counter, 16)

    def paso():
        e.igual_const(counter, 0, flag)
        e.if_nonzero(flag, lambda: e.clear(run))
        def leer():
            e.sub(counter, 1)
            leer_byte(e, pos, byte)
            e.add(pos, 1)
            e.div_mod(byte, c16, q, r)
            e.igual_const(r, 15, flag)
            e.if_nonzero(flag, lambda: e.clear(run))
            e.igual_const(q, 15, flag)
            e.if_nonzero(flag, lambda: e.clear(run))
        e.if_zero(flag, leer)

    e.b.while_(run, paso)


def emitir_dict_cff(e, start, end, modo, buf_modo=None):
    """Interprete DICT CFF en BF (modo 'top', 'private' o 'fd').

    Lee desde `start` hasta `end` (celdas).  Los operandos se guardan en la
    pila indirecta PILA_M/PILA_N (indice DIC_NSTK).  Los operadores que
    interesan a la fuente se escriben en las celdas CFF_* del layout; los
    demas solo vacian la pila.  Conserva start/end (los copia a celdas
    propias antes de iterar).
    """
    L = e.L
    # Celdas propias (no toca W del llamador)
    H = [L['H%d' % i] for i in range(40)]
    pos, endc, b0, b1 = H[0], H[1], H[2], H[3]
    vm, vn, op, esc = H[4], H[5], H[6], H[7]
    nstk, loop, ltflag = H[8], H[9], H[10]
    t1, t2, t3, t4 = H[11], H[12], H[13], H[14]
    flag2 = H[15]
    idx = H[17]
    argm, argn = H[18], H[19]
    c139, c128, c16, c2, c255, c1, c3 = (H[30], H[31], H[32], H[33], H[34],
                                           H[35], H[36])
    e.set(c139, 139)
    e.set(c128, 128)
    e.set(c16, 16)
    e.set(c2, 2)
    e.set(c255, 255)
    e.set(c1, 1)
    e.set(c3, 3)
    _pon(e, start, pos)
    _pon(e, end, endc)
    e.clear(nstk)
    e.clear(loop)
    e.set(loop, 1)

    def push_val():
        # PILA_M[nstk]=vm; PILA_N[nstk]=vn; nstk++
        _pon(e, nstk, idx)
        escribir_arr(e, 'PILA_M', idx, vm)
        escribir_arr(e, 'PILA_N', idx, vn)
        e.add(nstk, 1)

    def cargar_arg(despl, outm, outn):
        # out = pila[nstk - 1 - despl]
        _pon(e, nstk, idx)
        e.sub_celda(idx, c1)
        for _ in range(int(despl)):
            e.sub_celda(idx, c1)
        leer_arr(e, 'PILA_M', idx, outm)
        leer_arr(e, 'PILA_N', idx, outn)

    def op_simple(code):
        # operandos de Top/Private/Font DICT
        if code == 15:  # charset
            cargar_arg(0, argm, argn)
            # si argm > 2 -> absoluto; si <=2 se guarda tal cual
            e.lt(argm, c3, flag2)
            def abs0():
                e.add_cell(argm, L['CFF_BASE'])
                _pon(e, argm, L['CFF_CHARSET_OFF'])
            def predef():
                _pon(e, argm, L['CFF_CHARSET_OFF'])
            e.if_nonzero(flag2, predef)
            e.if_zero(flag2, abs0)
        elif code == 17:  # CharStrings
            cargar_arg(0, argm, argn)
            e.add_cell(argm, L['CFF_BASE'])
            _pon(e, argm, L['CFF_CS_OFF'])
        elif code == 18:  # Private [size offset]
            cargar_arg(1, argm, argn)
            _pon(e, argm, L['CFF_PRIV_SIZE'])
            cargar_arg(0, argm, argn)
            e.add_cell(argm, L['CFF_BASE'])
            _pon(e, argm, L['CFF_PRIV_OFF'])
        elif code == 19:  # Subrs (relativo al Private)
            if modo == 'private':
                cargar_arg(0, argm, argn)
                e.add_cell(argm, L['CFF_PRIV_OFF'])
                _pon(e, argm, L['CFF_LSUB_OFF'])
        elif code == 20:  # defaultWidthX
            cargar_arg(0, argm, argn)
            _pon(e, argm, L['CFF_DEFAULT'])
        elif code == 21:  # nominalWidthX
            cargar_arg(0, argm, argn)
            _pon(e, argm, L['CFF_NOMINAL'])

    def op_escapada(code):
        if code == 30:  # ROS
            e.set(L['CFF_ROS'], 1)
            e.set(L['CFF_IS_CID'], 1)
        elif code == 36:  # FDArray
            cargar_arg(0, argm, argn)
            e.add_cell(argm, L['CFF_BASE'])
            _pon(e, argm, L['CFF_FDA_OFF'])
        elif code == 37:  # FDSelect
            cargar_arg(0, argm, argn)
            e.add_cell(argm, L['CFF_BASE'])
            _pon(e, argm, L['CFF_FDS_OFF'])

    def reset_pila():
        e.clear(nstk)

    def numero_corto():
        # b0 <= 246: val = b0 - 139
        e.lt(b0, c139, flag2)
        e.clear(vm)
        e.clear(vn)
        def neg():
            e.set(vn, 1)
            _pon(e, c139, vm)
            e.sub_celda(vm, b0)
        def posv():
            _pon(e, b0, vm)
            e.sub(vm, 139)
        e.if_nonzero(flag2, neg)
        e.if_zero(flag2, posv)
        push_val()

    def numero_dos_bytes(signo):
        # 247..250 positivo, 251..254 negativo
        _pon(e, pos, t1)
        e.sub_celda(t1, b0)  # no usado; se corrige abajo
        # b1 = byte[pos]; pos++; mag = 108 + b1 + k*256
        e.clear(t2)
        leer_byte(e, pos, t2)
        e.add(pos, 1)
        if signo > 0:
            e.set(t3, 0)
            e.set(vn, 0)
            _pon(e, b0, t4)
            e.sub(t4, 247)
        else:
            e.set(t3, 1)
            e.set(vn, 1)
            _pon(e, b0, t4)
            e.sub(t4, 251)
        _pon(e, t4, vm)
        e.set(t1, 1)
        def mul256_loop():
            e.sub_celda(t4, c1) if False else None
        # k = t4; sumar 256 k veces con bucle decrementando k
        e.set(vm, 108)
        e.add_cell(vm, t2)
        # k en t4
        def sumar256():
            e.sub(t4, 1)
            e.add(vm, 256)
        e.b.while_(t4, sumar256)

    def token():
        # b0 = byte[pos]; pos++
        e.clear(b0)
        leer_byte(e, pos, b0)
        e.add(pos, 1)
        # operator 12?
        e.igual_const(b0, 12, flag2)
        def esc12():
            e.clear(b1)
            leer_byte(e, pos, b1)
            e.add(pos, 1)
            op_escapada(b1)
            reset_pila()
        e.if_nonzero(flag2, esc12)
        def no12():
            # b0 <= 21 -> operador
            e.lt(b0, c128, flag2)  # b0 < 128 provisional
            e.igual_const(b0, 21, t4)  # no; usar lt con 22
            # comprobar b0 < 22
            e.set(c2, 22)
            e.lt(b0, c2, t4)
            e.if_nonzero(t4, lambda: (op_simple(b0) if True else None, reset_pila()))
            # Nota: op_simple recibe el codigo en runtime; se despacha por igualdad
            # de b0 dentro de op_escapada; para top/private los codigos utiles son
            # 15,17,18,19,20,21 (todos <=21), asi que se compara b0 con cada uno.
            def despues_op():
                e.set(c2, 22)
                # restaurar c2
            e.if_zero(t4, despues_op)
        # La rama anterior es un esqueleto; se reescribe abajo con despacho claro.
        return

    # --- cuerpo real del token (se genera una vez) ------------------------
    def despacho_operador(cod_cell, escaped_cell=None, es_esc=False):
        if not es_esc:
            # cod 0..21: comparar con los utiles
            e.igual_const(cod_cell, 15, flag2)
            def op15():
                cargar_arg(0, argm, argn)
                e.lt(argm, c3, flag2)  # < 3 -> predefinido (0/1/2)
                def predef():
                    _pon(e, argm, L['CFF_CHARSET_OFF'])
                def absoluto():
                    e.add_cell(argm, L['CFF_BASE'])
                    _pon(e, argm, L['CFF_CHARSET_OFF'])
                e.if_nonzero(flag2, predef)
                e.if_zero(flag2, absoluto)
            e.if_nonzero(flag2, op15)
            # 17
            e.igual_const(cod_cell, 17, flag2)
            e.if_nonzero(flag2, lambda: (cargar_arg(0, argm, argn),
                e.add_cell(argm, L['CFF_BASE']), _pon(e, argm, L['CFF_CS_OFF'])))
            # 18
            e.igual_const(cod_cell, 18, flag2)
            def op18():
                cargar_arg(1, argm, argn)
                _pon(e, argm, L['CFF_PRIV_SIZE'])
                cargar_arg(0, argm, argn)
                e.add_cell(argm, L['CFF_BASE'])
                _pon(e, argm, L['CFF_PRIV_OFF'])
            e.if_nonzero(flag2, op18)
            # 19
            if modo == 'private':
                e.igual_const(cod_cell, 19, flag2)
                def op19():
                    cargar_arg(0, argm, argn)
                    e.add_cell(argm, L['CFF_PRIV_OFF'])
                    _pon(e, argm, L['CFF_LSUB_OFF'])
                e.if_nonzero(flag2, op19)
            # 20 default
            e.igual_const(cod_cell, 20, flag2)
            e.if_nonzero(flag2, lambda: (cargar_arg(0, argm, argn),
                _pon(e, argm, L['CFF_DEFAULT'])))
            # 21 nominal
            e.igual_const(cod_cell, 21, flag2)
            e.if_nonzero(flag2, lambda: (cargar_arg(0, argm, argn),
                _pon(e, argm, L['CFF_NOMINAL'])))
        else:
            e.igual_const(cod_cell, 30, flag2)
            e.if_nonzero(flag2, lambda: (e.set(L['CFF_ROS'], 1),
                                          e.set(L['CFF_IS_CID'], 1)))
            e.igual_const(cod_cell, 36, flag2)
            e.if_nonzero(flag2, lambda: (cargar_arg(0, argm, argn),
                e.add_cell(argm, L['CFF_BASE']), _pon(e, argm, L['CFF_FDA_OFF'])))
            e.igual_const(cod_cell, 37, flag2)
            e.if_nonzero(flag2, lambda: (cargar_arg(0, argm, argn),
                e.add_cell(argm, L['CFF_BASE']), _pon(e, argm, L['CFF_FDS_OFF'])))
        reset_pila()

    def cuerpo_loop():
        e.lt(pos, endc, ltflag)
        e.if_zero(ltflag, lambda: e.clear(loop))

        def token2():
            e.clear(b0)
            leer_byte(e, pos, b0)
            e.add(pos, 1)
            # --- operador 0..21 o 12 x ---
            e.set(t4, 22)
            e.lt(b0, t4, flag2)  # flag2 = b0 < 22
            def es_op():
                e.igual_const(b0, 12, t1)
                def esc():
                    e.clear(b1)
                    leer_byte(e, pos, b1)
                    e.add(pos, 1)
                    despacho_operador(b1, es_esc=True)
                def directo():
                    despacho_operador(b0, es_esc=False)
                e.if_nonzero(t1, esc)
                e.if_zero(t1, directo)
            e.if_nonzero(flag2, es_op)
            def no_op():
                # 28 shortint
                e.igual_const(b0, 28, flag2)
                def shortint():
                    e.clear(vm)
                    e.clear(vn)
                    leer_s16(e, pos, vm, vn)
                    e.add(pos, 2)
                    push_val()
                e.if_nonzero(flag2, shortint)
                # 29 longint
                e.igual_const(b0, 29, flag2)
                def longint():
                    e.clear(vm)
                    e.clear(vn)
                    leer_s32(e, pos, vm, vn)
                    e.add(pos, 4)
                    push_val()
                e.if_nonzero(flag2, longint)
                # 30 real
                e.igual_const(b0, 30, flag2)
                def real():
                    _saltar_real_dict(e, pos, endc, H[20], H[21], H[22], H[23],
                                      H[24], H[25], c16)
                    e.clear(vm)
                    e.clear(vn)
                    push_val()
                e.if_nonzero(flag2, real)
                # 255 fixed: se salta 4 bytes y se apila 0
                e.igual_const(b0, 255, flag2)
                def fixed():
                    e.add(pos, 4)
                    e.clear(vm)
                    e.clear(vn)
                    push_val()
                e.if_nonzero(flag2, fixed)
                # resto: b0 >= 32 (numeros) o reservados 22..27,31
                e.lt(b0, t4, flag2)  # b0 < 22 imposible aqui; usar >=32
                def reservado_o_num():
                    e.set(t4, 32)
                    e.lt(b0, t4, flag2)  # b0 < 32 -> reservado 22..31
                    def reservado():
                        reset_pila()
                    e.if_nonzero(flag2, reservado)
                    def numero():
                        e.set(t4, 247)
                        e.lt(b0, t4, flag2)  # <247 -> 32..246
                        def corto():
                            e.lt(b0, c139, H[26])
                            e.clear(vm)
                            e.clear(vn)
                            def neg():
                                e.set(vn, 1)
                                _pon(e, c139, vm)
                                e.sub_celda(vm, b0)
                            def posv():
                                _pon(e, b0, vm)
                                e.sub(vm, 139)
                            e.if_nonzero(H[26], neg)
                            e.if_zero(H[26], posv)
                            push_val()
                        e.if_nonzero(flag2, corto)
                        def largo():
                            # 247..254: dos bytes; 255 ya se trato arriba
                            e.set(t4, 251)
                            e.lt(b0, t4, flag2)  # 247..250 positivo
                            def pos2():
                                _pon(e, b0, t1)
                                e.sub(t1, 247)
                                e.clear(t3)
                                leer_byte(e, pos, t3)
                                e.add(pos, 1)
                                e.set(vm, 108)
                                e.add_cell(vm, t3)
                                e.set(vn, 0)
                                def bucle():
                                    e.sub(t1, 1)
                                    e.add(vm, 256)
                                e.b.while_(t1, bucle)
                                push_val()
                            def neg2():
                                _pon(e, b0, t1)
                                e.sub(t1, 251)
                                e.clear(t3)
                                leer_byte(e, pos, t3)
                                e.add(pos, 1)
                                e.set(vm, 108)
                                e.add_cell(vm, t3)
                                e.set(vn, 1)
                                def bucle():
                                    e.sub(t1, 1)
                                    e.add(vm, 256)
                                e.b.while_(t1, bucle)
                                push_val()
                            e.if_nonzero(flag2, pos2)
                            e.if_zero(flag2, neg2)
                        e.if_zero(flag2, largo)
                    e.if_zero(flag2, numero)
                e.if_zero(flag2, reservado_o_num)
            e.if_zero(flag2, no_op)

        # OJO: la condicion de flag2 dentro de cuerpo_loop se reutiliza en
        # ramas anidadas; cada rama copia su condicion a C (if_*), y las
        # ramas siguientes recalculan flag2 antes de mirarlo.
        e.if_nonzero(ltflag, lambda: _dict_token(e, modo))

    e.b.while_(loop, cuerpo_loop)
    e.clear(loop)
    e.clear(ltflag)
    e.clear(H[26])


def _dict_token(e, modo='top'):
    """Emite un token DICT (un byte/operador) dentro del bucle de
    emitir_dict_cff.  Usa celdas H propias; conserva pos/end/nstk/loop."""
    L = e.L
    pos, endc, b0, b1 = L['H0'], L['H1'], L['H2'], L['H3']
    vm, vn = L['H4'], L['H5']
    nstk = L['H8']
    t1, t2, t3, t4 = L['H11'], L['H12'], L['H13'], L['H14']
    flag2 = L['H15']
    idx = L['H17']
    argm, argn = L['H18'], L['H19']
    c139, c16 = L['H30'], L['H32']
    c3 = L['H36']
    Hf = [L['H%d' % i] for i in range(40, 46)]

    def push_val():
        _pon(e, nstk, idx)
        escribir_arr(e, 'PILA_M', idx, vm)
        escribir_arr(e, 'PILA_N', idx, vn)
        e.add(nstk, 1)

    def cargar_arg(despl, outm, outn):
        _pon(e, nstk, idx)
        e.sub_celda(idx, L['H35'])
        for _ in range(int(despl)):
            e.sub_celda(idx, L['H35'])
        leer_arr(e, 'PILA_M', idx, outm)
        leer_arr(e, 'PILA_N', idx, outn)

    def reset_pila():
        e.clear(nstk)

    def despacho_directo(cod):
        # valores bajos: juegos de caracteres y codificaciones predefinidos
        for op, destino, predefinidos in ((15, 'CFF_CHARSET_OFF', 3),
                                          (16, 'CFF_ENC_OFF', 2)):
            e.igual_const(cod, op, flag2)
            def desplazado(destino=destino, predefinidos=predefinidos):
                cargar_arg(0, argm, argn)
                e.set(t4, predefinidos)
                e.lt(argm, t4, flag2)
                e.if_zero(flag2, lambda: e.add_cell(argm, L['CFF_BASE']))
                _pon(e, argm, L[destino])
            e.if_nonzero(flag2, desplazado)
        e.igual_const(cod, 17, flag2)
        def op17():
            cargar_arg(0, argm, argn)
            e.add_cell(argm, L['CFF_BASE'])
            _pon(e, argm, L['CFF_CS_OFF'])
        e.if_nonzero(flag2, op17)
        e.igual_const(cod, 18, flag2)
        def op18():
            cargar_arg(1, argm, argn)
            _pon(e, argm, L['CFF_PRIV_SIZE'])
            cargar_arg(0, argm, argn)
            e.add_cell(argm, L['CFF_BASE'])
            _pon(e, argm, L['CFF_PRIV_OFF'])
        e.if_nonzero(flag2, op18)
        e.igual_const(cod, 20, flag2)
        def op20():
            cargar_arg(0, argm, argn)
            _pon(e, argm, L['CFF_DEFAULT'])
        e.if_nonzero(flag2, op20)
        e.igual_const(cod, 21, flag2)
        def op21():
            cargar_arg(0, argm, argn)
            _pon(e, argm, L['CFF_NOMINAL'])
        e.if_nonzero(flag2, op21)
        if modo == 'private':
            e.igual_const(cod, 19, flag2)
            def op19():
                cargar_arg(0, argm, argn)
                e.add_cell(argm, L['CFF_PRIV_OFF'])
                _pon(e, argm, L['CFF_LSUB_OFF'])
            e.if_nonzero(flag2, op19)
        reset_pila()

    def despacho_privado(cod):
        # modo private: Subrs (19) relativo al Private
        e.igual_const(cod, 19, L['H20'])
        def op19():
            cargar_arg(0, argm, argn)
            e.add_cell(argm, L['CFF_PRIV_OFF'])
            _pon(e, argm, L['CFF_LSUB_OFF'])
        e.if_nonzero(L['H20'], op19)
        reset_pila()

    def despacho_escapado(cod):
        e.igual_const(cod, 30, flag2)
        e.if_nonzero(flag2, lambda: (e.set(L['CFF_ROS'], 1),
                                      e.set(L['CFF_IS_CID'], 1)))
        e.igual_const(cod, 36, flag2)
        def op36():
            cargar_arg(0, argm, argn)
            e.add_cell(argm, L['CFF_BASE'])
            _pon(e, argm, L['CFF_FDA_OFF'])
        e.if_nonzero(flag2, op36)
        e.igual_const(cod, 37, flag2)
        def op37():
            cargar_arg(0, argm, argn)
            e.add_cell(argm, L['CFF_BASE'])
            _pon(e, argm, L['CFF_FDS_OFF'])
        e.if_nonzero(flag2, op37)
        e.igual_const(cod, 7, flag2)
        e.if_nonzero(flag2, lambda: _pon(e, L['CFF_FMI'], L['CFF_FM']))
        reset_pila()

    def es_op():
        e.igual_const(b0, 12, t1)

        def esc():
            e.clear(b1)
            leer_byte(e, pos, b1)
            e.add(pos, 1)
            despacho_escapado(b1)

        def directo():
            despacho_directo(b0)

        e.if_nonzero(t1, esc)
        e.if_zero(t1, directo)

    def no_op():
        # dónde empieza el primer operando, por si es una matriz
        def primero():
            _pon(e, pos, L['CFF_FMI'])
            e.sub(L['CFF_FMI'], 1)
        e.if_zero(nstk, primero)
        e.igual_const(b0, 28, Hf[1])

        def shortint():
            e.clear(vm)
            e.clear(vn)
            leer_s16(e, pos, vm, vn)
            e.add(pos, 2)
            push_val()

        e.if_nonzero(Hf[1], shortint)

        def resto1():
            e.igual_const(b0, 29, Hf[2])

            def longint():
                e.clear(vm)
                e.clear(vn)
                leer_s32(e, pos, vm, vn)
                e.add(pos, 4)
                push_val()

            e.if_nonzero(Hf[2], longint)

            def resto2():
                e.igual_const(b0, 30, Hf[3])

                def real():
                    _saltar_real_dict(e, pos, endc, L['H20'], L['H21'],
                                      L['H22'], L['H23'], L['H24'], L['H25'],
                                      c16)
                    e.clear(vm)
                    e.clear(vn)
                    push_val()

                e.if_nonzero(Hf[3], real)

                def resto3():
                    e.igual_const(b0, 255, Hf[4])

                    def fixed():
                        e.add(pos, 4)
                        e.clear(vm)
                        e.clear(vn)
                        push_val()

                    e.if_nonzero(Hf[4], fixed)

                    def resto4():
                        e.set(t4, 32)
                        e.lt(b0, t4, Hf[5])  # b0 < 32 -> reservado 22..31

                        def reservado():
                            reset_pila()

                        def numero():
                            e.set(t4, 247)
                            e.lt(b0, t4, flag2)

                            def corto():
                                e.lt(b0, c139, L['H26'])
                                e.clear(vm)
                                e.clear(vn)

                                def neg():
                                    e.set(vn, 1)
                                    _pon(e, c139, vm)
                                    e.sub_celda(vm, b0)

                                def posv():
                                    _pon(e, b0, vm)
                                    e.sub(vm, 139)

                                e.if_nonzero(L['H26'], neg)
                                e.if_zero(L['H26'], posv)
                                push_val()

                            e.if_nonzero(flag2, corto)

                            def largo():
                                e.set(t4, 251)
                                e.lt(b0, t4, flag2)

                                def pos2():
                                    _pon(e, b0, t1)
                                    e.sub(t1, 247)
                                    e.clear(t3)
                                    leer_byte(e, pos, t3)
                                    e.add(pos, 1)
                                    e.set(vm, 108)
                                    e.add_cell(vm, t3)
                                    e.set(vn, 0)

                                    def bucle():
                                        e.sub(t1, 1)
                                        e.add(vm, 256)

                                    e.b.while_(t1, bucle)
                                    push_val()

                                def neg2():
                                    _pon(e, b0, t1)
                                    e.sub(t1, 251)
                                    e.clear(t3)
                                    leer_byte(e, pos, t3)
                                    e.add(pos, 1)
                                    e.set(vm, 108)
                                    e.add_cell(vm, t3)
                                    e.set(vn, 1)

                                    def bucle():
                                        e.sub(t1, 1)
                                        e.add(vm, 256)

                                    e.b.while_(t1, bucle)
                                    push_val()

                                e.if_nonzero(flag2, pos2)
                                e.if_zero(flag2, neg2)

                            e.if_zero(flag2, largo)

                        e.if_nonzero(Hf[5], reservado)
                        e.if_zero(Hf[5], numero)

                    e.if_zero(Hf[4], resto4)

                e.if_zero(Hf[3], resto3)

            e.if_zero(Hf[2], resto2)

        e.if_zero(Hf[1], resto1)

    # --- lectura del byte y despacho ---
    e.clear(b0)
    leer_byte(e, pos, b0)
    e.add(pos, 1)
    e.set(t4, 22)
    e.lt(b0, t4, Hf[0])
    e.if_nonzero(Hf[0], es_op)
    e.if_zero(Hf[0], no_op)


def cff_entrada(e, offs, osz, data, idx, start, end):
    """Limites [start,end) de la entrada idx de un INDEX CFF dadas sus celdas
    de metadata (offs, osz, data).  Conserva todas las entradas."""
    L = e.L
    A = L['IDX_A']
    B = L['IDX_B']
    C = L['IDX_C']
    D = L['IDX_D']
    e.mul_celda(idx, osz, C)
    _pon(e, offs, A)
    e.add_cell(A, C)
    e.clear(B)
    leer_entero_be(e, A, osz, B)
    _pon(e, A, D)
    e.add_cell(D, osz)
    e.clear(C)
    leer_entero_be(e, D, osz, C)
    _pon(e, data, A)
    e.add_cell(A, B)
    e.sub(A, 1)
    _pon(e, A, start)
    _pon(e, data, D)
    e.add_cell(D, C)
    e.sub(D, 1)
    _pon(e, D, end)


# ---------------------------------------------------------------------------
# Type 2: pila, contornos, anchura opcional, bucles de operadores
# ---------------------------------------------------------------------------

def _t2_reset_stack(e):
    L = e.L
    e.clear(L['STK_N'])
    e.clear(L['STK_OFF'])


def _t2_leer_arg(e, k, outm, outn):
    """Lee pila[k + STK_OFF] (args tras la anchura opcional) en outm/outn."""
    L = e.L
    idx = L['CS_IDX']
    _pon(e, k, idx)
    e.add_cell(idx, L['STK_OFF'])
    leer_arr(e, 'PILA_M', idx, outm)
    leer_arr(e, 'PILA_N', idx, outn)


def _t2_push(e, vm, vn):
    L = e.L
    idx = L['CS_IDX']
    _pon(e, L['STK_N'], idx)
    escribir_arr(e, 'PILA_M', idx, vm)
    escribir_arr(e, 'PILA_N', idx, vn)
    e.add(L['STK_N'], 1)


def _t2_arg_count(e, out):
    L = e.L
    _pon(e, L['STK_N'], out)
    e.if_nonzero(L['STK_OFF'], lambda: e.sub(out, 1))


def _t2_paridad(e, n, out):
    L = e.L
    q = L['CS_T3']
    e.div2(n, q)
    _pon(e, n, out)
    e.sub_celda(out, q)
    e.sub_celda(out, q)
    e.clear(q)


def _t2_append_punto(e):
    L = e.L
    e.clear(L['CT_SOLO'])
    flag = L['H84']
    idx = L['H85']
    cmax = L['H86']
    e.set(cmax, L['MAX_PUNTOS'])
    e.lt(L['N_PUNTOS'], cmax, flag)

    def escribir():
        _pon(e, L['N_PUNTOS'], idx)
        escribir_arr(e, 'XM', idx, L['XACT_M'])
        escribir_arr(e, 'XN', idx, L['XACT_N'])
        escribir_arr(e, 'YM', idx, L['YACT_M'])
        escribir_arr(e, 'YN', idx, L['YACT_N'])
        # como el bit 0 de TrueType: 1 en la curva, 0 punto de control
        escribir_arr(e, 'TT_FLAGS', idx, L['PT_CLASE'])
        e.add(L['N_PUNTOS'], 1)

    e.if_nonzero(flag, escribir)
    e.clear(flag)
    e.clear(idx)
    e.clear(cmax)


def _t2_iniciar_contorno(e):
    L = e.L
    idx = L['H89']
    val = L['H90']
    _pon(e, L['N_CONT'], idx)
    _pon(e, L['N_PUNTOS'], val)
    escribir_arr(e, 'INI_CONT', idx, val)
    e.set(L['GID_I'], 1)
    e.clear(idx)
    e.clear(val)


def _t2_finalizar_contorno(e):
    L = e.L
    flag = L['H88']
    idx = L['H89']
    val = L['H90']
    e.igual_const(L['GID_I'], 0, flag)

    def hacer():
        _pon(e, L['N_CONT'], idx)
        _pon(e, L['N_PUNTOS'], val)
        e.if_nonzero(val, lambda: e.sub(val, 1))
        escribir_arr(e, 'FIN_CONT', idx, val)
        e.add(L['N_CONT'], 1)
        e.clear(L['GID_I'])

    e.if_zero(flag, hacer)
    e.clear(flag)
    e.clear(idx)
    e.clear(val)


def _t2_mover(e, dxm, dxn, dym, dyn):
    L = e.L
    tm, tn = L['H92'], L['H93']

    # dentro de un flex de Type 1 solo se mueve el punto
    def empieza():
        # detrás de otro movimiento, el contorno de un punto que dejó aquel no
        # es nada: sigue siendo el mismo, en otro sitio
        def nuevo():
            e.if_nonzero(L['GID_I'], lambda: _t2_finalizar_contorno(e))
            _t2_iniciar_contorno(e)
        e.set(L['SM_V'], 1)
        e.if_nonzero(L['CT_SOLO'], lambda: (e.sub(L['N_PUNTOS'], 1),
                                            e.clear(L['SM_V'])))
        e.b.if_(L['SM_V'], nuevo)
    e.if_zero(L['T1_FLEX'], empieza)
    sadd(e, L['XACT_M'], L['XACT_N'], dxm, dxn, tm, tn)
    _pon(e, tm, L['XACT_M'])
    _pon(e, tn, L['XACT_N'])
    sadd(e, L['YACT_M'], L['YACT_N'], dym, dyn, tm, tn)
    _pon(e, tm, L['YACT_M'])
    _pon(e, tn, L['YACT_N'])

    def pone():
        _pon(e, L['N_PUNTOS'], tm)
        _t2_append_punto(e)
        e.lt(tm, L['N_PUNTOS'], L['CT_SOLO'])
    e.if_zero(L['T1_FLEX'], pone)
    e.clear(tm)
    e.clear(tn)


# --- subrutinas que solo mueven el punto ---
# Un programa puede llamar miles de veces a una subrutina larga que no hace más
# que moverse.  La primera vez que se ejecuta una se mira si es así, y si lo es se
# apunta cuánto se mueve; las siguientes son un movimiento.

def _sm_olvida(e):
    L = e.L
    e.clear(L['SM_ACT'])
    e.clear(L['SM_CL'])
    e.set(L['SM_I'], 1 << BITS_SM)

    def una():
        e.sub(L['SM_I'], 1)
        escribir_arr(e, 'SMT_CL', L['SM_I'], L['SM_CL'])
    e.b.while_(L['SM_I'], una)


def _sm_mira(e):
    """Se acaba de entrar en una subrutina, de CS_POS a CS_END"""
    L = e.L
    f = L['SM_F']

    def larga():
        _pon(e, L['CS_POS'], L['SM_CL'])
        e.add_cell(L['SM_CL'], L['FB_BASE'])
        e.add(L['SM_CL'], 1)
        e.partir(L['SM_CL'], BITS_SM, L['SM_Q'], L['SM_I'])
        leer_arr(e, 'SMT_CL', L['SM_I'], L['SM_Q'])
        e.igual_celda(L['SM_Q'], L['SM_CL'], L['SM_H'])
        e.set(f, 1)
        for n in ('SM_H', 'SM_ACT'):
            e.if_nonzero(L[n], lambda: e.clear(f))
        e.b.if_(f, apunta)
        e.b.if_(L['SM_H'], sabida)

    def sabida():
        for n in ('XM', 'XN', 'YM', 'YN'):
            leer_arr(e, 'SMT_' + n, L['SM_I'], L['SM_' + n])
        _t2_width_consume(e, 0)
        _t2_mover(e, *(L['SM_' + n] for n in ('XM', 'XN', 'YM', 'YN')))
        _t2_reset_stack(e)
        e.set(L['SM_MOV'], 1)
        _t2_pop_frame(e)

    def apunta():
        e.set(L['SM_ACT'], 1)
        e.set(L['SM_OK'], 1)
        e.clear(L['SM_MOV'])
        _pon(e, L['CS_FR_DEPTH'], L['SM_PROF'])
        for a, d in (('SM_AM', 'XACT_M'), ('SM_AN', 'XACT_N'),
                     ('SM_BM', 'YACT_M'), ('SM_BN', 'YACT_N')):
            _pon(e, L[d], L[a])
        _pon(e, L['SM_CL'], L['SM_CLA'])

    # celdas propias en vez de un `si` dentro de otro, que aquí ya hay muchos
    _pon(e, L['CS_POS'], L['SM_Q'])
    e.add(L['SM_Q'], 64)
    e.lt(L['SM_Q'], L['CS_END'], L['SM_G'])
    for n in ('ES_T1', 'STK_N'):
        e.if_nonzero(L[n], lambda: e.clear(L['SM_G']))
    e.b.if_(L['SM_G'], larga)


def _sm_acaba(e):
    """Se va a salir de una subrutina"""
    L = e.L

    def esta():
        e.clear(L['SM_ACT'])
        e.set(L['SM_S'], 1)
        e.if_nonzero(L['STK_N'], lambda: e.clear(L['SM_S']))
        for n in ('SM_OK', 'SM_MOV'):
            e.if_zero(L[n], lambda: e.clear(L['SM_S']))
        e.b.if_(L['SM_S'], guarda)

    def guarda():
        e.partir(L['SM_CLA'], BITS_SM, L['SM_Q'], L['SM_I'])
        ssub(e, L['XACT_M'], L['XACT_N'], L['SM_AM'], L['SM_AN'],
             L['SM_XM'], L['SM_XN'])
        ssub(e, L['YACT_M'], L['YACT_N'], L['SM_BM'], L['SM_BN'],
             L['SM_YM'], L['SM_YN'])
        for n in ('XM', 'XN', 'YM', 'YN'):
            escribir_arr(e, 'SMT_' + n, L['SM_I'], L['SM_' + n])
        escribir_arr(e, 'SMT_CL', L['SM_I'], L['SM_CLA'])

    e.igual_celda(L['CS_FR_DEPTH'], L['SM_PROF'], L['SM_P'])
    e.if_zero(L['SM_ACT'], lambda: e.clear(L['SM_P']))
    e.b.if_(L['SM_P'], esta)


def _t2_abre_si_falta(e):
    L = e.L
    flag = L['H80']
    e.igual_const(L['GID_I'], 0, flag)

    def asegurar():
        _t2_iniciar_contorno(e)
        _t2_append_punto(e)

    e.if_nonzero(flag, asegurar)
    e.clear(flag)


def _t2_avanza(e, dxm, dxn, dym, dyn):
    """Suma (dx,dy) al punto actual y lo guarda en el contorno."""
    L = e.L
    tm, tn = L['H92'], L['H93']
    sadd(e, L['XACT_M'], L['XACT_N'], dxm, dxn, tm, tn)
    _pon(e, tm, L['XACT_M'])
    _pon(e, tn, L['XACT_N'])
    sadd(e, L['YACT_M'], L['YACT_N'], dym, dyn, tm, tn)
    _pon(e, tm, L['YACT_M'])
    _pon(e, tn, L['YACT_N'])
    _t2_append_punto(e)
    e.clear(tm)
    e.clear(tn)


def _t2_linea(e, dxm, dxn, dym, dyn):
    _t2_abre_si_falta(e)
    _t2_avanza(e, dxm, dxn, dym, dyn)


def _t2_width_consume(e, even_odd):
    """Consume la anchura opcional antes del primer operador que vacia pila."""
    L = e.L
    def hacer():
        e.set(L['CS_WIDTH_SET'], 1)
        _t2_paridad(e, L['STK_N'], L['CS_PAR'])
        e.igual_const(L['CS_PAR'], 1 if even_odd == 0 else 0,
                      L['CS_FLAG3'])

        def presente():
            e.clear(L['CS_T3'])
            _t2_leer_arg(e, L['CS_T3'], L['CS_ARG'], L['CS_ARG2'])
            sadd(e, L['CFF_NOMINAL'], L['ZERO'], L['CS_ARG'], L['CS_ARG2'],
                 L['ANCHO_FUENTE_M'], L['ANCHO_FUENTE_N'])
            e.set(L['STK_OFF'], 1)

        def ausente():
            _pon(e, L['CFF_DEFAULT'], L['ANCHO_FUENTE_M'])
            e.clear(L['ANCHO_FUENTE_N'])
            e.clear(L['STK_OFF'])

        e.if_nonzero(L['CS_FLAG3'], presente)
        e.if_zero(L['CS_FLAG3'], ausente)

    e.if_zero(L['CS_WIDTH_SET'], hacer)


def _t2_pop_frame(e):
    L = e.L
    idx = L['CS_IDX2']
    _sm_acaba(e)
    e.sub(L['CS_FR_DEPTH'], 1)
    _pon(e, L['CS_FR_DEPTH'], idx)
    leer_arr(e, 'SUB_POS', idx, L['CS_POS'])
    leer_arr(e, 'SUB_END', idx, L['CS_END'])
    e.clear(idx)


def _t2_numeros(e):
    """Decodifica un numero Type 2 con CS_B0 >= 32 y lo apila."""
    L = e.L
    H = [L['H%d' % i] for i in range(8, 16)]
    # H8 const, H9 flag <247, H10 flag <251, H11 flag <255,
    # H12..H15 temps
    e.set(H[0], 247)
    e.lt(L['CS_B0'], H[0], H[1])

    def corto():
        e.set(H[4], 139)
        e.lt(L['CS_B0'], H[4], H[5])
        e.clear(L['CS_VAL_M'])
        e.clear(L['CS_VAL_N'])

        def neg():
            e.set(L['CS_VAL_N'], 1)
            e.set(L['CS_VAL_M'], 139)
            e.sub_celda(L['CS_VAL_M'], L['CS_B0'])

        def pos():
            _pon(e, L['CS_B0'], L['CS_VAL_M'])
            e.sub(L['CS_VAL_M'], 139)

        e.if_nonzero(H[5], neg)
        e.if_zero(H[5], pos)
        _t2_push(e, L['CS_VAL_M'], L['CS_VAL_N'])

    def no_corto():
        e.set(H[0], 251)
        e.lt(L['CS_B0'], H[0], H[2])

        def pos2():
            _pon(e, L['CS_B0'], H[6])
            e.sub(H[6], 247)
            leer_byte(e, L['CS_POS'], H[7])
            e.add(L['CS_POS'], 1)
            e.set(L['CS_VAL_M'], 108)
            e.add_cell(L['CS_VAL_M'], H[7])
            e.set(L['CS_VAL_N'], 0)

            def bucle():
                e.sub(H[6], 1)
                e.add(L['CS_VAL_M'], 256)

            e.b.while_(H[6], bucle)
            _t2_push(e, L['CS_VAL_M'], L['CS_VAL_N'])

        def no_pos2():
            e.set(H[0], 255)
            e.lt(L['CS_B0'], H[0], H[3])

            def neg2():
                _pon(e, L['CS_B0'], H[6])
                e.sub(H[6], 251)
                leer_byte(e, L['CS_POS'], H[7])
                e.add(L['CS_POS'], 1)
                e.set(L['CS_VAL_M'], 108)
                e.add_cell(L['CS_VAL_M'], H[7])
                e.set(L['CS_VAL_N'], 1)

                def bucle():
                    e.sub(H[6], 1)
                    e.add(L['CS_VAL_M'], 256)

                e.b.while_(H[6], bucle)
                _t2_push(e, L['CS_VAL_M'], L['CS_VAL_N'])

            def fixed():
                # 16.16, redondeado a unidades enteras; en Type 1, entero
                leer_s32(e, L['CS_POS'], H[4], L['CS_VAL_N'])

                def coma_fija():
                    e.add(H[4], 32768)
                    e.partir(H[4], 16, L['CS_VAL_M'], H[5])
                e.if_zero(L['ES_T1'], coma_fija)
                e.if_nonzero(L['ES_T1'],
                             lambda: _pon(e, H[4], L['CS_VAL_M']))
                e.add(L['CS_POS'], 4)
                _t2_push(e, L['CS_VAL_M'], L['CS_VAL_N'])

            e.if_nonzero(H[3], neg2)
            e.if_zero(H[3], fixed)

        e.if_nonzero(H[2], pos2)
        e.if_zero(H[2], no_pos2)

    e.if_nonzero(H[1], corto)
    e.if_zero(H[1], no_corto)


def _t2_bucle_pares(e, accion):
    """Recorre pares (dx,dy) de la pila y llama accion(dxm,dxn,dym,dyn)."""
    L = e.L
    _pon(e, L['CS_K'], L['CS_PAR'])
    _t2_arg_count(e, L['CS_NARGS'])
    e.clear(L['CS_K'])
    e.set(L['CS_DIR'], 1)

    def cuerpo():
        _pon(e, L['CS_K'], L['CS_T3'])
        e.add(L['CS_T3'], 1)
        e.lt(L['CS_T3'], L['CS_NARGS'], L['CS_PAR'])
        e.if_zero(L['CS_PAR'], lambda: e.clear(L['CS_DIR']))

        def iteracion():
            _t2_leer_arg(e, L['CS_K'], L['CS_ARG'], L['CS_ARG2'])
            _pon(e, L['CS_K'], L['CS_T3'])
            e.add(L['CS_T3'], 1)
            _t2_leer_arg(e, L['CS_T3'], L['CS_T4'], L['CS_OP2'])
            # accion recibe (m, n, m, n); CS_OP2 se usa como celda neg de dy
            accion(L['CS_ARG'], L['CS_ARG2'], L['CS_T4'], L['CS_OP2'])
            e.add(L['CS_K'], 2)

        e.if_nonzero(L['CS_PAR'], iteracion)

    e.b.while_(L['CS_DIR'], cuerpo)
    e.clear(L['CS_DIR'])


def _t2_curvas(e):
    """Todos los operadores de curva de Type 2 (CV_OP), con sus controles.

    8 rrcurveto, 24 rcurveline, 25 rlinecurve, 26 vvcurveto, 27 hhcurveto,
    30 vhcurveto y 31 hvcurveto.  Cada curva deja dos puntos de control y el
    final; 24 y 25 mezclan además rectas.  Un solo cuerpo para todos.
    """
    L = e.L
    D = [(L['CV_D%dM' % i], L['CV_D%dN' % i]) for i in range(6)]
    K, R, F, ACT = L['CS_K'], L['CV_R'], L['CV_F'], L['CV_ACT']
    RR, HI, HF, LIN = L['CV_RR'], L['CV_HI'], L['CV_HF'], L['CV_L']

    def op_es(v, accion):
        e.igual_const(L['CV_OP'], v, F)
        e.if_nonzero(F, accion)

    def al_menos(n, accion):
        """accion() si quedan n operandos o más"""
        e.set(L['CV_TM'], n - 1)
        e.lt(L['CV_TM'], R, F)
        e.if_nonzero(F, accion)

    def toma(destinos):
        """Siguiente operando a D[i]; con (cond, i, j), a i o a j."""
        _t2_leer_arg(e, K, L['CV_TM'], L['CV_TN'])
        e.add(K, 1)

        def a(i):
            _pon(e, L['CV_TM'], D[i][0])
            _pon(e, L['CV_TN'], D[i][1])
        if isinstance(destinos, int):
            a(destinos)
        else:
            c, i, j = destinos
            e.if_nonzero(c, lambda: a(i))
            e.if_zero(c, lambda: a(j))

    _t2_arg_count(e, L['CS_NARGS'])
    e.clear(K)
    for c in (RR, L['CV_ALT'], L['CV_XM'], L['CV_XN']):
        e.clear(c)
    e.set(HI, 1)
    e.set(HF, 1)
    for v in (8, 24, 25):
        op_es(v, lambda: e.set(RR, 1))
    op_es(26, lambda: (e.clear(HI), e.clear(HF)))
    op_es(30, lambda: (e.clear(HI), e.set(L['CV_ALT'], 1)))
    op_es(31, lambda: (e.clear(HF), e.set(L['CV_ALT'], 1)))

    def impar():
        # vv y hh: un operando suelto delante es la otra coordenada
        _t2_paridad(e, L['CS_NARGS'], L['CS_PAR'])

        def suelto():
            _t2_leer_arg(e, K, L['CV_XM'], L['CV_XN'])
            e.add(K, 1)
        e.if_nonzero(L['CS_PAR'], suelto)
    op_es(26, impar)
    op_es(27, impar)
    _t2_abre_si_falta(e)
    e.set(ACT, 1)

    def curva():
        for m, n in D:
            scero(e, m, n)

        def otra_primera():
            _pon(e, L['CV_XM'], L['CV_TM'])
            _pon(e, L['CV_XN'], L['CV_TN'])
            for c, i in ((HI, 1),):
                e.if_nonzero(c, lambda: (_pon(e, L['CV_TM'], D[1][0]),
                                         _pon(e, L['CV_TN'], D[1][1])))
                e.if_zero(c, lambda: (_pon(e, L['CV_TM'], D[0][0]),
                                      _pon(e, L['CV_TN'], D[0][1])))
            e.clear(L['CV_XM'])
            e.clear(L['CV_XN'])
        e.if_zero(RR, otra_primera)
        toma((HI, 0, 1))
        e.if_nonzero(RR, lambda: toma(1))
        toma(2)
        toma(3)
        toma((HF, 4, 5))
        e.if_nonzero(RR, lambda: toma(5))

        def alterna():
            # la última puede traer la coordenada que falta
            e.igual_const(R, 5, F)
            e.if_nonzero(F, lambda: toma((HF, 5, 4)))
            _pon(e, HI, L['CV_TM'])
            _pon(e, HF, HI)
            _pon(e, L['CV_TM'], HF)
        e.if_nonzero(L['CV_ALT'], alterna)
        e.clear(L['PT_CLASE'])
        _t2_avanza(e, *D[0], *D[1])
        _t2_avanza(e, *D[2], *D[3])
        e.set(L['PT_CLASE'], 1)

    def recta():
        toma(4)
        toma(5)

    def paso():
        _pon(e, L['CS_NARGS'], R)
        e.sub_celda(R, K)
        # LIN: 0 nada, 1 recta, 2 curva
        e.clear(LIN)

        def con_rr():
            al_menos(6, lambda: e.set(LIN, 2))
            op_es(25, lambda: al_menos(8, lambda: e.set(LIN, 1)))

            def ultima_recta():
                def corta():
                    e.if_zero(LIN, lambda: e.set(LIN, 1))
                al_menos(2, corta)
            op_es(24, ultima_recta)
        e.if_nonzero(RR, con_rr)
        e.if_zero(RR, lambda: al_menos(4, lambda: e.set(LIN, 2)))
        e.igual_const(LIN, 1, F)
        e.if_nonzero(F, recta)
        e.igual_const(LIN, 2, F)
        e.if_nonzero(F, curva)
        e.if_nonzero(LIN, lambda: _t2_avanza(e, *D[4], *D[5]))
        e.if_zero(LIN, lambda: e.clear(ACT))

    e.b.while_(ACT, paso)
    e.clear(K)
    _t2_reset_stack(e)


def _t2_flex(e, cod):
    """hflex (34), hflex1 (36) o flex1 (37) -> los 12 operandos de flex."""
    L = e.L
    # de dónde sale cada operando de rrcurveto; None: cero o calculado
    orden = {34: (0, None, 1, 2, 3, None, 4, None, 5, None, 6, None),
             36: (0, 1, 2, 3, 4, None, 5, None, 6, 7, 8, None),
             37: (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, None, None)}[cod]
    D = [(L['FX%dM' % i], L['FX%dN' % i]) for i in range(12)]
    tm, tn = L['CV_TM'], L['CV_TN']
    for (m, n), k in zip(D, orden):
        scero(e, m, n)
        if k is not None:
            e.set(L['CS_K'], k)
            _t2_leer_arg(e, L['CS_K'], m, n)

    def resta_suma(dst, ejes):
        """dst = -(suma de esos operandos)"""
        scero(e, tm, tn)
        for i in ejes:
            sadd(e, tm, tn, *D[i], L['CV_XM'], L['CV_XN'])
            scopiar(e, L['CV_XM'], L['CV_XN'], tm, tn)
        sneg(e, tm, tn, *D[dst])
    if cod == 34:
        sneg(e, *D[3], *D[9])
    elif cod == 36:
        resta_suma(11, (1, 3, 9))
    else:
        # el último va en el eje que más se ha movido; el otro vuelve al
        # principio
        resta_suma(10, (0, 2, 4, 6, 8))
        resta_suma(11, (1, 3, 5, 7, 9))
        e.lt(D[11][0], D[10][0], L['CV_R'])
        e.set(L['CS_K'], 10)
        _t2_leer_arg(e, L['CS_K'], tm, tn)
        e.if_nonzero(L['CV_R'], lambda: scopiar(e, tm, tn, *D[10]))
        e.if_zero(L['CV_R'], lambda: scopiar(e, tm, tn, *D[11]))
    _t2_reset_stack(e)
    for m, n in D:
        _t2_push(e, m, n)
    e.clear(L['CS_K'])


def _t2_call_subr(e, local):
    L = e.L
    # indice = ultimo operando + bias
    # bajar STK_N en 1 y leer pila[STK_N] antes (indice STK_N-1)
    e.clear(L['CS_T3'])
    e.igual_const(L['STK_N'], 0, L['CS_FLAG4'])
    def no_vacia():
        _pon(e, L['STK_N'], L['CS_IDX'])
        e.sub(L['CS_IDX'], 1)
        leer_arr(e, 'PILA_M', L['CS_IDX'], L['CS_VAL_M'])
        leer_arr(e, 'PILA_N', L['CS_IDX'], L['CS_VAL_N'])
        e.sub(L['STK_N'], 1)
        if local:
            _t2_preparar_subr(e, 'CFF_LSUB', L['CS_VAL_M'], L['CS_VAL_N'])
        else:
            _t2_preparar_subr(e, 'CFF_GSUB', L['CS_VAL_M'], L['CS_VAL_N'])
    e.if_zero(L['CS_FLAG4'], no_vacia)
    e.clear(L['CS_IDX'])
    e.clear(L['CS_FLAG4'])
    e.clear(L['CS_T3'])


def _t2_preparar_subr(e, pref, vm, vn):
    L = e.L
    # bias + valor -> indice firmado en H16/H17
    idxm, idxn = L['H16'], L['H17']
    sadd(e, L[pref + '_BIAS'], L['ZERO'], vm, vn, idxm, idxn)
    # valido si 0 <= indice < N
    slt(e, idxm, idxn, L['ZERO'], L['ZERO'], L['H18'])  # indice < 0
    slt(e, idxm, idxn, L[pref + '_N'], L['ZERO'], L['H19'])  # indice < N
    # combinar: neg==0 y lt==1 -> if_zero(H18, if_nonzero(H19, ...))
    def no_neg():
        def si_valido():
            # profundidad < MAX_SUB
            e.set(L['H20'], L['MAX_SUB'])
            # y sin pasarse de llamadas: diez niveles de treinta no acaban
            e.igual_const(L['CS_LLAM'], MAX_LLAMADAS, L['H21'])
            e.if_nonzero(L['H21'], lambda: e.clear(L['H20']))
            e.lt(L['CS_FR_DEPTH'], L['H20'], L['H21'])

            def meter():
                _pon(e, L['CS_POS'], L['CS_POS_RET'])
                _pon(e, L['CS_END'], L['CS_END_RET'])
                idxf = L['CS_IDX2']
                _pon(e, L['CS_FR_DEPTH'], idxf)
                escribir_arr(e, 'SUB_POS', idxf, L['CS_POS_RET'])
                escribir_arr(e, 'SUB_END', idxf, L['CS_END_RET'])
                e.add(L['CS_FR_DEPTH'], 1)
                e.add(L['CS_LLAM'], 1)
                e.if_zero(L['ES_T1'], lambda: cff_entrada(
                    e, L[pref + '_OFFS'], L[pref + '_OSZ'],
                    L[pref + '_DATA'], idxm, L['CS_POS'], L['CS_END']))
                if pref == 'CFF_LSUB' and 'FF_ARENA' in L:
                    import fuente_tipo1
                    e.if_nonzero(L['ES_T1'], lambda: fuente_tipo1.entrada_subr(
                        e, idxm, L['CS_POS'], L['CS_END']))
                e.clear(idxf)
                _sm_mira(e)

            e.if_zero(L['H21'], lambda: e.clear(L['SM_OK']))
            e.if_nonzero(L['H21'], meter)

        e.if_nonzero(L['H19'], si_valido)

    e.if_zero(L['H18'], no_neg)
    for c in ('H16', 'H17', 'H18', 'H19', 'H20', 'H21'):
        e.clear(L[c])


def _seac(e, primero):
    """Glifo hecho de otros dos, por su código en StandardEncoding.

    Los cuatro últimos operandos, desde la pila[primero]: posición del acento,
    letra y acento.  Se dibujan los dos al acabar este programa."""
    import fuentes_contornos_runtime as fcr
    import fuente_tipo1
    from fuentes_runtime import FF_BASE_LOG
    L = e.L
    k, m, n = L['SE_K'], L['CV_TM'], L['CV_TN']

    def arg(i, om, on):
        e.set(L['CS_K'], primero + i)
        _t2_leer_arg(e, L['CS_K'], om, on)

    def hace():
        e.set(L['SE_HECHO'], 1)
        e.set(L['SE_ACT'], 2)
        arg(0, L['SE_XM'], L['SE_XN'])
        arg(1, L['SE_YM'], L['SE_YN'])

        def de_t1():
            # + margen izquierdo de este glifo - el del acento
            sadd(e, L['SE_XM'], L['SE_XN'], L['XACT_M'], L['XACT_N'], m, n)
            _t2_leer_arg(e, L['ZERO'], L['CV_XM'], L['CV_XN'])
            ssub(e, m, n, L['CV_XM'], L['CV_XN'], L['SE_XM'], L['SE_XN'])
        if primero:
            de_t1()
        e.set(k, 2)

        def busca():
            # primero el acento y luego la letra
            _pon(e, k, L['CS_K'])
            e.add(L['CS_K'], primero + 1)
            _t2_leer_arg(e, L['CS_K'], m, n)
            e.set(L['CV_XM'], 256)
            e.lt(m, L['CV_XM'], n)
            e.clear(L['SE_CLAVE'])
            e.if_nonzero(n, lambda: fcr._lee_ff(e, FF_BASE_LOG, m,
                                                L['SE_CLAVE']))
            _pon(e, L['SE_BASE'], L['SE_ACENTO'])
            e.clear(L['SE_BASE'])
            if primero:
                e.if_nonzero(L['SE_CLAVE'], lambda: fuente_tipo1.busca_clave(
                    e, L['SE_CLAVE'], L['SE_BASE']))
            else:
                e.if_nonzero(L['SE_CLAVE'], lambda: fcr._busca_charset(
                    e, L['SE_CLAVE'], True, L['SE_BASE']))
            e.sub(k, 1)
        e.b.while_(k, busca)
    if 'FF_ARENA' in L:
        e.if_zero(L['SE_HECHO'], hace)
    e.clear(L['CS_LOOP'])


# abs, add, sub, neg, drop, mul, dup, exch
T2_CUENTAS = (9, 10, 11, 14, 18, 24, 27, 28)


def _t1_escape(e, cod):
    """Órdenes 12 x propias de Type 1 (y la división, que es de los dos)."""
    L = e.L
    n, i = L['CS_K'], L['CS_IDX']
    am, an, bm, bn = L['CV_XM'], L['CV_XN'], L['CV_TM'], L['CV_TN']

    def cima(k, om, on):
        # pila[STK_N - k]
        _pon(e, L['STK_N'], i)
        e.sub(i, k)
        leer_arr(e, 'PILA_M', i, om)
        leer_arr(e, 'PILA_N', i, on)

    def al_menos(k, accion):
        e.set(L['CV_L'], k - 1)
        e.lt(L['CV_L'], L['STK_N'], L['CV_R'])
        e.if_nonzero(L['CV_R'], accion)

    def division():
        cima(1, bm, bn)
        cima(2, am, an)
        e.sub(L['STK_N'], 2)
        e.div2(bm, L['CV_L'])
        e.add_cell(am, L['CV_L'])
        W = [L['TW%d' % j] for j in range(8)]
        for w in W:
            e.clear(w)
        e.clear(L['CV_L'])
        indice.div_u(e.b, L['TW9'], am, bm, L['CV_L'], W)
        e.add_cell(an, bn)
        e.igual_const(an, 1, L['CV_R'])
        _t2_push(e, L['CV_L'], L['CV_R'])

    def otra_subr():
        cima(1, am, an)                 # cuál
        cima(2, bm, bn)                 # cuántos datos
        e.sub(L['STK_N'], 2)
        e.lt(L['STK_N'], bm, L['CV_R'])
        e.if_nonzero(L['CV_R'], lambda: _pon(e, L['STK_N'], bm))
        e.sub_celda(L['STK_N'], bm)

        def dato():
            _pon(e, L['STK_N'], i)
            leer_arr(e, 'PILA_M', i, L['T1_PSM'])
            leer_arr(e, 'PILA_N', i, L['T1_PSN'])
        e.if_nonzero(bm, dato)

        def abre():
            _t2_abre_si_falta(e)
            e.set(L['T1_FLEX'], 1)
            e.clear(L['T1_FN'])

        def punto():
            # el primero es de referencia; el tercero y el sexto, de la curva
            def pone():
                e.clear(L['PT_CLASE'])
                for k in (3, 6):
                    e.igual_const(L['T1_FN'], k, L['CV_R'])
                    e.if_nonzero(L['CV_R'], lambda: e.set(L['PT_CLASE'], 1))
                _t2_append_punto(e)
                e.set(L['PT_CLASE'], 1)
            e.if_nonzero(L['T1_FN'], pone)
            e.add(L['T1_FN'], 1)
        for k, accion in ((0, lambda: e.clear(L['T1_FLEX'])), (1, abre),
                          (2, lambda: e.if_nonzero(L['T1_FLEX'], punto))):
            e.igual_const(am, k, L['CV_L'])
            e.if_nonzero(L['CV_L'], accion)

    def margen():
        # sbw: margen (x, y) y avance (x, y)
        _t2_leer_arg(e, L['ZERO'], am, an)
        e.set(n, 1)
        _t2_leer_arg(e, n, bm, bn)
        sadd(e, am, an, L['SE_XM'], L['SE_XN'], L['XACT_M'], L['XACT_N'])
        sadd(e, bm, bn, L['SE_YM'], L['SE_YN'], L['YACT_M'], L['YACT_N'])
    def cuenta():
        # con uno (abs, neg, dup, drop) o con dos (add, sub, mul, exch)
        cima(1, bm, bn)
        e.sub(L['STK_N'], 1)
        if cod in (10, 11, 24, 28):
            cima(1, am, an)
            e.sub(L['STK_N'], 1)
        rm, rn = L['TW10'], L['TW11']
        if cod == 9:
            e.clear(bn)
        elif cod == 10:
            sadd(e, am, an, bm, bn, rm, rn)
        elif cod == 11:
            ssub(e, am, an, bm, bn, rm, rn)
        elif cod == 14:
            sneg(e, bm, bn, rm, rn)
        elif cod == 24:
            smul(e, am, an, bm, bn, rm, rn)
        if cod in (9, 27, 28):
            _t2_push(e, bm, bn)
        if cod == 27:
            _t2_push(e, bm, bn)
        elif cod == 28:
            _t2_push(e, am, an)
        elif cod in (10, 11, 14, 24):
            _t2_push(e, rm, rn)
    if cod in T2_CUENTAS:
        al_menos(2 if cod in (10, 11, 24, 28) else 1, cuenta)
    elif cod == 6:
        al_menos(5, lambda: _seac(e, 1))
    elif cod == 7:
        margen()
    elif cod == 12:
        al_menos(2, division)
    elif cod == 16:
        al_menos(2, otra_subr)
    elif cod == 17:
        _t2_push(e, L['T1_PSM'], L['T1_PSN'])


def _t2_operadores(e):
    L = e.L
    def eq_accion(val, accion):
        e.igual_const(L['CS_B0'], val, L['CS_FLAG3'])
        e.if_nonzero(L['CS_FLAG3'], accion)

    def stems_consumir():
        _t2_width_consume(e, 0)
        _t2_arg_count(e, L['CS_NARGS'])
        e.div2(L['CS_NARGS'], L['CS_CNT'])
        e.add_cell(L['CS_STEMS'], L['CS_CNT'])
        _t2_reset_stack(e)

    def hintmask():
        _t2_width_consume(e, 0)
        _t2_arg_count(e, L['CS_NARGS'])
        e.div2(L['CS_NARGS'], L['CS_CNT'])
        e.add_cell(L['CS_STEMS'], L['CS_CNT'])
        # nb = (stems + 7) // 8
        _pon(e, L['CS_STEMS'], L['CS_ARG'])
        e.add(L['CS_ARG'], 7)
        e.div2(L['CS_ARG'], L['CS_T3'])
        e.div2(L['CS_T3'], L['CS_ARG2'])
        e.div2(L['CS_ARG2'], L['CS_ARG'])
        e.add_cell(L['CS_POS'], L['CS_ARG'])
        _t2_reset_stack(e)

    def ultimos(n):
        """CS_K = primero de los n últimos operandos: hay fuentes que repiten
        la anchura delante de cada moveto"""
        _t2_arg_count(e, L['CS_K'])
        e.set(L['CV_F'], n)
        e.lt(L['CS_K'], L['CV_F'], L['CV_R'])
        e.if_nonzero(L['CV_R'], lambda: e.set(L['CS_K'], n))
        e.sub(L['CS_K'], n)

    def justo(n):
        # ¿sin nada de más en la pila?
        e.set(L['SM_MOV'], 1)
        e.igual_const(L['STK_N'], n, L['CV_F'])
        e.if_zero(L['CV_F'], lambda: e.clear(L['SM_OK']))

    def rmoveto():
        justo(2)
        _t2_width_consume(e, 0)
        ultimos(2)
        _t2_leer_arg(e, L['CS_K'], L['CS_DX_M'], L['CS_DX_N'])
        e.add(L['CS_K'], 1)
        _t2_leer_arg(e, L['CS_K'], L['CS_DY_M'], L['CS_DY_N'])
        _t2_mover(e, L['CS_DX_M'], L['CS_DX_N'], L['CS_DY_M'], L['CS_DY_N'])
        _t2_reset_stack(e)

    def hmoveto():
        justo(1)
        _t2_width_consume(e, 1)
        ultimos(1)
        _t2_leer_arg(e, L['CS_K'], L['CS_DX_M'], L['CS_DX_N'])
        scero(e, L['CS_DY_M'], L['CS_DY_N'])
        _t2_mover(e, L['CS_DX_M'], L['CS_DX_N'], L['CS_DY_M'], L['CS_DY_N'])
        _t2_reset_stack(e)

    def vmoveto():
        justo(1)
        _t2_width_consume(e, 1)
        ultimos(1)
        _t2_leer_arg(e, L['CS_K'], L['CS_DY_M'], L['CS_DY_N'])
        scero(e, L['CS_DX_M'], L['CS_DX_N'])
        _t2_mover(e, L['CS_DX_M'], L['CS_DX_N'], L['CS_DY_M'], L['CS_DY_N'])
        _t2_reset_stack(e)

    def rlineto():
        def acc(dxm, dxn, dym, dyn):
            _t2_linea(e, dxm, dxn, dym, dyn)
        _t2_bucle_pares(e, acc)
        _t2_reset_stack(e)

    def hlineto():
        _t2_arg_count(e, L['CS_NARGS'])
        e.clear(L['CS_K'])
        e.set(L['CS_FLAG4'], 1)  # horizontal activo
        e.set(L['CS_DIR'], 1)

        def cuerpo():
            e.lt(L['CS_K'], L['CS_NARGS'], L['CS_PAR'])
            e.if_zero(L['CS_PAR'], lambda: e.clear(L['CS_DIR']))

            def it():
                _t2_leer_arg(e, L['CS_K'], L['CS_ARG'], L['CS_ARG2'])
                scero(e, L['CS_DX_M'], L['CS_DX_N'])
                scero(e, L['CS_DY_M'], L['CS_DY_N'])
                def horiz():
                    _pon(e, L['CS_ARG'], L['CS_DX_M'])
                    _pon(e, L['CS_ARG2'], L['CS_DX_N'])
                def vert():
                    _pon(e, L['CS_ARG'], L['CS_DY_M'])
                    _pon(e, L['CS_ARG2'], L['CS_DY_N'])
                e.if_nonzero(L['CS_FLAG4'], horiz)
                e.if_zero(L['CS_FLAG4'], vert)
                _t2_linea(e, L['CS_DX_M'], L['CS_DX_N'],
                          L['CS_DY_M'], L['CS_DY_N'])
                # alternar
                e.igual_const(L['CS_FLAG4'], 0, L['CS_T4'])
                def poner1():
                    e.set(L['CS_FLAG4'], 1)
                def poner0():
                    e.clear(L['CS_FLAG4'])
                e.if_nonzero(L['CS_T4'], poner1)
                e.if_zero(L['CS_T4'], poner0)
                e.add(L['CS_K'], 1)

            e.if_nonzero(L['CS_PAR'], it)

        e.b.while_(L['CS_DIR'], cuerpo)
        e.clear(L['CS_DIR'])
        e.clear(L['CS_K'])
        e.clear(L['CS_FLAG4'])
        _t2_reset_stack(e)

    def vlineto():
        # reutiliza hlineto con flag inicial 0
        _t2_arg_count(e, L['CS_NARGS'])
        e.clear(L['CS_K'])
        e.clear(L['CS_FLAG4'])
        e.set(L['CS_DIR'], 1)

        def cuerpo():
            e.lt(L['CS_K'], L['CS_NARGS'], L['CS_PAR'])
            e.if_zero(L['CS_PAR'], lambda: e.clear(L['CS_DIR']))

            def it():
                _t2_leer_arg(e, L['CS_K'], L['CS_ARG'], L['CS_ARG2'])
                scero(e, L['CS_DX_M'], L['CS_DX_N'])
                scero(e, L['CS_DY_M'], L['CS_DY_N'])
                def horiz():
                    _pon(e, L['CS_ARG'], L['CS_DX_M'])
                    _pon(e, L['CS_ARG2'], L['CS_DX_N'])
                def vert():
                    _pon(e, L['CS_ARG'], L['CS_DY_M'])
                    _pon(e, L['CS_ARG2'], L['CS_DY_N'])
                e.if_nonzero(L['CS_FLAG4'], horiz)
                e.if_zero(L['CS_FLAG4'], vert)
                _t2_linea(e, L['CS_DX_M'], L['CS_DX_N'],
                          L['CS_DY_M'], L['CS_DY_N'])
                e.igual_const(L['CS_FLAG4'], 0, L['CS_T4'])
                e.if_nonzero(L['CS_T4'], lambda: e.set(L['CS_FLAG4'], 1))
                e.if_zero(L['CS_T4'], lambda: e.clear(L['CS_FLAG4']))
                e.add(L['CS_K'], 1)

            e.if_nonzero(L['CS_PAR'], it)

        e.b.while_(L['CS_DIR'], cuerpo)
        e.clear(L['CS_DIR'])
        e.clear(L['CS_K'])
        e.clear(L['CS_FLAG4'])
        _t2_reset_stack(e)

    def endchar():
        _t2_width_consume(e, 0)
        _t2_finalizar_contorno(e)

        def compuesto():
            # con cuatro operandos es el seac de Type 1, sin el margen
            _t2_arg_count(e, L['CS_NARGS'])
            e.igual_const(L['CS_NARGS'], 4, L['CV_F'])
            e.if_nonzero(L['CV_F'], lambda: _seac(e, 0))
        e.if_zero(L['ES_T1'], compuesto)
        _t2_reset_stack(e)
        e.clear(L['CS_LOOP'])
        e.set(L['CS_TERM'], 1)

    def escape():
        leer_byte(e, L['CS_POS'], L['CS_B1'])
        e.add(L['CS_POS'], 1)
        # flex son dos rrcurveto y un umbral que sobra; los otros tres se
        # ponen antes en esa forma
        for cod in (34, 36, 37):
            e.igual_const(L['CS_B1'], cod, L['CV_F'])
            e.if_nonzero(L['CV_F'], lambda cod=cod: _t2_flex(e, cod))
        e.set(L['CV_F'], 33)
        e.lt(L['CV_F'], L['CS_B1'], L['CV_R'])
        e.set(L['CV_F'], 38)
        e.lt(L['CS_B1'], L['CV_F'], L['CV_L'])
        e.b.clear(L['CV_F'])
        e.b.and_(L['CV_R'], L['CV_L'], L['CV_F'], L['CV_HI'])
        e.if_nonzero(L['CV_F'], lambda: e.set(L['CV_OP'], 8))

        def otras():
            # las que dejan algo en la pila, y las que la vacían
            e.set(L['CV_ACT'], 1)
            for cod in (12, 16, 17, 6, 7) + T2_CUENTAS:
                def es(cod=cod):
                    _t1_escape(e, cod)
                    if cod not in (6, 7):
                        e.clear(L['CV_ACT'])
                e.igual_const(L['CS_B1'], cod, L['CV_F'])
                e.if_nonzero(L['CV_F'], es)
            e.if_nonzero(L['CV_ACT'], lambda: _t2_reset_stack(e))
            e.clear(L['CV_ACT'])
        e.if_zero(L['CV_F'], otras)

    def cierra():
        e.if_nonzero(L['ES_T1'], lambda: _t2_finalizar_contorno(e))
        _t2_reset_stack(e)

    def margen():
        # hsbw: margen izquierdo y avance
        def pone():
            _t2_leer_arg(e, L['ZERO'], L['CV_TM'], L['CV_TN'])
            sadd(e, L['CV_TM'], L['CV_TN'], L['SE_XM'], L['SE_XN'],
                 L['XACT_M'], L['XACT_N'])
            scopiar(e, L['SE_YM'], L['SE_YN'], L['YACT_M'], L['YACT_N'])
        e.if_nonzero(L['ES_T1'], pone)
        _t2_reset_stack(e)

    e.clear(L['CV_OP'])

    def otra(val, accion):
        eq_accion(val, lambda: (e.clear(L['SM_OK']), accion()))
    otra(1, stems_consumir)
    otra(3, stems_consumir)
    otra(18, stems_consumir)
    otra(23, stems_consumir)
    otra(19, hintmask)
    otra(20, hintmask)
    eq_accion(21, rmoveto)
    eq_accion(22, hmoveto)
    eq_accion(4, vmoveto)
    otra(5, rlineto)
    otra(6, hlineto)
    otra(7, vlineto)
    otra(14, endchar)
    otra(12, escape)
    otra(9, cierra)
    otra(13, margen)
    eq_accion(10, lambda: _t2_call_subr(e, True))
    eq_accion(29, lambda: _t2_call_subr(e, False))
    def retorno():
        e.igual_const(L['CS_FR_DEPTH'], 0, L['CS_FLAG4'])
        e.if_zero(L['CS_FLAG4'], lambda: _t2_pop_frame(e))
        e.clear(L['CS_FLAG4'])
    eq_accion(11, retorno)
    for code in (8, 24, 25, 26, 27, 30, 31):
        otra(code, lambda: _pon(e, L['CS_B0'], L['CV_OP']))
    e.if_nonzero(L['CV_OP'], lambda: _t2_curvas(e))
    # desconocidos: se limpia la pila
    for code in (0, 2, 15, 16, 17):
        otra(code, lambda: _t2_reset_stack(e))


def emitir_type2_gid(e, gid):
    """Interpreta el charstring de `gid` (celda), de Type 2 o de Type 1, y
    deja contorno, puntos y anchura en el layout.  Requiere la fuente ya
    parseada.  En Type 1 los glifos se cuentan desde 1."""
    L = e.L
    sitio = [L['SE_' + n] for n in ('XM', 'XN', 'YM', 'YN')]
    guarda = [L['SG_' + n] for n in ('XM', 'XN', 'YM', 'YN')]
    for c in sitio + [L[n] for n in ('SE_ACT', 'SE_HECHO', 'SE_BASE',
                                     'SE_ACENTO', 'N_PUNTOS', 'N_CONT',
                                     'GID_I', 'PT_I')]:
        e.clear(c)
    e.set(L['PT_CLASE'], 1)
    _pon(e, gid, L['SE_GID'])
    e.set(L['SE_SIGUE'], 1)

    def programa():
        # el glifo y, si está hecho de otros dos, la letra y el acento
        _un_programa(e, L['SE_GID'])
        e.clear(L['SE_SIGUE'])
        e.igual_const(L['SE_ACT'], 2, L['SE_K'])

        def letra():
            _pon(e, L['SE_BASE'], L['SE_GID'])
            for a, g in zip(sitio, guarda):
                _pon(e, a, g)
                e.clear(a)

        def acento():
            _pon(e, L['SE_ACENTO'], L['SE_GID'])
            for a, g in zip(sitio, guarda):
                _pon(e, g, a)

        def otro():
            e.if_nonzero(L['SE_K'], letra)
            e.if_zero(L['SE_K'], acento)
            e.sub(L['SE_ACT'], 1)
            e.set(L['SE_SIGUE'], 1)
        e.if_nonzero(L['SE_ACT'], otro)
    e.b.while_(L['SE_SIGUE'], programa)
    e.if_nonzero(L['MT_HAY'], lambda: _aplica_matriz(e))


def _aplica_matriz(e):
    """Pasa los puntos por la matriz de la fuente, ya entre su primer número."""
    L = e.L
    i, n, am, an, bm, bn, pm, pn = (L['TW%d' % k] for k in range(8))
    sm, sn, r = L['TW8'], L['TW9'], L['TW10']
    e.clear(i)
    _pon(e, L['N_PUNTOS'], n)

    def producto(vm, vn, k):
        smul(e, vm, vn, L['MT_%sM' % k], L['MT_%sN' % k], pm, pn)
        e.add(pm, 32768)
        e.partir(pm, 16, sm, r)
        _pon(e, sm, pm)

    def punto():
        leer_arr(e, 'XM', i, am)
        leer_arr(e, 'XN', i, an)
        leer_arr(e, 'YM', i, bm)
        leer_arr(e, 'YN', i, bn)
        producto(bm, bn, 'C')
        sadd(e, am, an, pm, pn, sm, sn)
        escribir_arr(e, 'XM', i, sm)
        escribir_arr(e, 'XN', i, sn)
        producto(bm, bn, 'D')
        _pon(e, pm, bm)
        _pon(e, pn, bn)
        producto(am, an, 'B')
        sadd(e, bm, bn, pm, pn, sm, sn)
        escribir_arr(e, 'YM', i, sm)
        escribir_arr(e, 'YN', i, sn)
        e.add(i, 1)
        e.sub(n, 1)
    e.b.while_(n, punto)


def _un_programa(e, gid):
    """Añade al contorno lo que dibuja un programa, desde (SE_X, SE_Y)."""
    L = e.L
    for a, d in (('SE_XM', 'XACT_M'), ('SE_XN', 'XACT_N'),
                 ('SE_YM', 'YACT_M'), ('SE_YN', 'YACT_N')):
        _pon(e, L[a], L[d])
    for n in ('T1_FLEX', 'STK_N', 'STK_OFF', 'CS_FR_DEPTH', 'CS_STEMS',
              'CS_TERM', 'CS_LLAM', 'CT_SOLO', 'SM_ACT'):
        e.clear(L[n])
    # Type 1 no trae la anchura en la pila
    _pon(e, L['ES_T1'], L['CS_WIDTH_SET'])
    e.if_zero(L['ES_T1'], lambda: _cff_private(e, gid))
    _pon(e, L['CFF_DEFAULT'], L['ANCHO_FUENTE_M'])
    e.clear(L['ANCHO_FUENTE_N'])
    # validez gid < CFF_CS_N
    e.lt(gid, L['CFF_CS_N'], L['H0'])

    def desde_uno():
        e.lt(L['CFF_CS_N'], gid, L['H1'])
        e.igual_const(gid, 0, L['H0'])
        e.add_cell(L['H1'], L['H0'])
        e.igual_const(L['H1'], 0, L['H0'])
    e.if_nonzero(L['ES_T1'], desde_uno)
    e.clear(L['CS_LOOP'])
    e.clear(L['CS_POS'])
    e.clear(L['CS_END'])

    def valido():
        e.if_zero(L['ES_T1'], lambda: cff_entrada(
            e, L['CFF_CS_OFFS'], L['CFF_CS_OSZ'], L['CFF_CS_DATA'], gid,
            L['CS_POS'], L['CS_END']))
        if 'FF_ARENA' in L:
            import fuente_tipo1
            e.if_nonzero(L['ES_T1'], lambda: fuente_tipo1.entrada_glifo(
                e, gid, L['CS_POS'], L['CS_END']))
        e.set(L['CS_LOOP'], 1)

    e.if_nonzero(L['H0'], valido)
    e.clear(L['H0'])

    def cuerpo():
        e.lt(L['CS_POS'], L['CS_END'], L['CS_LTV'])
        def fin():
            e.igual_const(L['CS_FR_DEPTH'], 0, L['CS_FLAG4'])
            def fin_real():
                e.clear(L['CS_LOOP'])
            def pop():
                _t2_pop_frame(e)
            e.if_nonzero(L['CS_FLAG4'], fin_real)
            e.if_zero(L['CS_FLAG4'], pop)
            e.clear(L['CS_FLAG4'])
        e.if_zero(L['CS_LTV'], fin)

        def token():
            e.clear(L['CS_B0'])
            leer_byte(e, L['CS_POS'], L['CS_B0'])
            e.add(L['CS_POS'], 1)
            e.igual_const(L['CS_B0'], 28, L['H2'])

            def short28():
                e.clear(L['CS_VAL_M'])
                e.clear(L['CS_VAL_N'])
                leer_s16(e, L['CS_POS'], L['CS_VAL_M'], L['CS_VAL_N'])
                e.add(L['CS_POS'], 2)
                _t2_push(e, L['CS_VAL_M'], L['CS_VAL_N'])

            e.if_nonzero(L['H2'], short28)

            def no28():
                e.set(L['H0'], 32)
                e.lt(L['CS_B0'], L['H0'], L['H7'])

                def ops():
                    _t2_operadores(e)

                def nums():
                    _t2_numeros(e)

                e.if_nonzero(L['H7'], ops)
                e.if_zero(L['H7'], nums)

            e.if_zero(L['H2'], no28)
            e.clear(L['H2'])

        e.if_nonzero(L['CS_LTV'], token)

    e.b.while_(L['CS_LOOP'], cuerpo)
    e.clear(L['CS_LOOP'])
    e.clear(L['CS_LTV'])
    e.clear(L['CS_TERM'])


def emitir_parsear_cff(e):
    """Parsea una fuente CFF/Type1C completa en tiempo de ejecucion.

    Requiere el programa CFF en el buffer (BUF) y `CFF_BASE` con su offset
    absoluto dentro del buffer (0 si es CFF suelto; T_CFF si es OpenType).
    Deja listas las celdas CFF_* y NUM_GID."""
    L = e.L
    for nombre in (
        'CFF_HDR', 'CFF_IS_CID', 'CFF_ROS', 'CFF_FDA_OFF', 'CFF_FDS_OFF',
        'CFF_CS_OFF', 'CFF_CS_N', 'CFF_CS_OFFS', 'CFF_CS_DATA',
        'CFF_CS_OSZ', 'CFF_LSUB_OFF', 'CFF_LSUB_N', 'CFF_LSUB_OFFS',
        'CFF_LSUB_DATA', 'CFF_LSUB_OSZ', 'CFF_LSUB_BIAS', 'CFF_GSUB_OFF',
        'CFF_GSUB_N', 'CFF_GSUB_OFFS', 'CFF_GSUB_DATA', 'CFF_GSUB_OSZ',
        'CFF_GSUB_BIAS', 'CFF_FDA_N', 'CFF_FDA_OFFS', 'CFF_FDA_DATA',
        'CFF_FDA_OSZ', 'CFF_CHARSET_OFF', 'CFF_PRIV_OFF', 'CFF_PRIV_SIZE',
        'CFF_NOMINAL', 'CFF_DEFAULT', 'CFF_NAME_N', 'CFF_TOP_N',
        'CFF_STR_N', 'CFF_TOP_OFFS', 'CFF_TOP_DATA', 'CFF_TOP_OSZ',
        'CFF_TOP_FIN', 'NUM_GID', 'CFF_ENC_OFF', 'CFF_FM', 'CFF_FMI',
        'MT_HAY',
    ):
        e.clear(L[nombre])
    W = [L['W%d' % i] for i in range(16)]
    # tamano de cabecera CFF: byte[CFF_BASE+2]
    _pon(e, L['CFF_BASE'], W[1])
    e.add(W[1], 2)
    e.clear(W[2])
    leer_byte(e, W[1], W[2])
    _pon(e, L['CFF_BASE'], W[0])
    e.add_cell(W[0], W[2])
    # Name INDEX
    cff_index_meta(e, W[0])
    _pon(e, L['IDX_N'], L['CFF_NAME_N'])
    _pon(e, L['IDX_FIN'], W[0])
    # Top INDEX
    cff_index_meta(e, W[0])
    e.clear(W[3])  # indice 0
    cff_index_entrada(e, W[3], W[4], W[5])  # bounds del Top DICT
    _pon(e, L['IDX_FIN'], W[0])
    # String INDEX
    cff_index_meta(e, W[0])
    _pon(e, L['IDX_N'], L['CFF_STR_N'])
    _pon(e, L['IDX_OFFS'], L['CFF_STR_OFFS'])
    _pon(e, L['IDX_DATA'], L['CFF_STR_DATA'])
    _pon(e, L['IDX_OSZ'], L['CFF_STR_OSZ'])
    _pon(e, L['IDX_FIN'], W[0])
    # Global Subrs INDEX
    _pon(e, W[0], L['CFF_GSUB_OFF'])
    cff_index_meta(e, W[0])
    _pon(e, L['IDX_N'], L['CFF_GSUB_N'])
    _pon(e, L['IDX_OFFS'], L['CFF_GSUB_OFFS'])
    _pon(e, L['IDX_DATA'], L['CFF_GSUB_DATA'])
    _pon(e, L['IDX_OSZ'], L['CFF_GSUB_OSZ'])
    cff_bias(e, L['CFF_GSUB_N'], L['CFF_GSUB_BIAS'])
    _pon(e, L['IDX_FIN'], W[0])
    # Top DICT
    emitir_dict_cff(e, W[4], W[5], 'top')
    _pon(e, L['CFF_FM'], L['CFF_FMT'])
    e.if_nonzero(L['CFF_FM'], lambda: _cff_matriz(e))
    # CharStrings INDEX
    cff_index_meta(e, L['CFF_CS_OFF'])
    _pon(e, L['IDX_N'], L['CFF_CS_N'])
    _pon(e, L['IDX_OFFS'], L['CFF_CS_OFFS'])
    _pon(e, L['IDX_DATA'], L['CFF_CS_DATA'])
    _pon(e, L['IDX_OSZ'], L['CFF_CS_OSZ'])
    _pon(e, L['IDX_N'], L['NUM_GID'])
    _sm_olvida(e)
    # el Private (con varios en las fuentes CID) se lee al pedir un glifo
    e.clear(L['CFF_FD_ACT'])


def _cff_matriz(e, mil=False):
    """UPM y MT_* del /FontMatrix cuyos operandos empiezan en CFF_FM."""
    if 'FF_ARENA' in e.L:
        import fuente_tipo1
        fuente_tipo1.matriz_cff(e, e.L['CFF_FM'], mil)


def _cff_matriz_doble(e):
    """La del Font DICT (CFF_FM) por la de la fuente (CFF_FMT).  Si las dos
    son la entera, sale una escala disparatada y vale una."""
    L = e.L
    upm, hay, q, r = (L['W%d' % i] for i in range(12, 16))
    _cff_matriz(e, True)
    _pon(e, L['UPM'], upm)
    _pon(e, L['MT_HAY'], hay)

    def derecha():
        _pon(e, L['CFF_FMT'], L['CFF_FM'])
        _cff_matriz(e)
        e.mul_celda(L['UPM'], upm, q)
        e.add(q, 500)
        e.set(r, 1000)
        e.div_mod(q, r, upm, L['UPM'])
        _pon(e, upm, L['UPM'])
    e.if_zero(hay, derecha)


def _cff_fd_del_gid(e, gid):
    """CFF_FD = 1 + número de Font DICT del glifo (1 si la fuente no es CID)."""
    L = e.L
    fd = L['CFF_FD']
    W = [L['W%d' % i] for i in range(16)]
    e.set(fd, 1)

    def cid():
        leer_byte(e, L['CFF_FDS_OFF'], W[0])
        e.igual_const(W[0], 0, W[1])
        e.igual_const(W[0], 3, W[2])

        def uno_por_glifo():
            _pon(e, L['CFF_FDS_OFF'], W[3])
            e.add(W[3], 1)
            e.add_cell(W[3], gid)
            leer_byte(e, W[3], W[4])
            e.add_cell(fd, W[4])

        def por_tramos():
            # nRanges, y (primero u16, fd u8) hasta pasar de gid
            _pon(e, L['CFF_FDS_OFF'], W[3])
            e.add(W[3], 1)
            leer_u16(e, W[3], W[5])
            e.add(W[3], 2)

            def tramo():
                leer_u16(e, W[3], W[6])
                e.lt(gid, W[6], W[7])

                def vale():
                    e.add(W[3], 2)
                    leer_byte(e, W[3], W[4])
                    e.add(W[3], 1)
                    e.sub(W[5], 1)
                e.if_zero(W[7], vale)
                e.if_nonzero(W[7], lambda: e.clear(W[5]))
            e.clear(W[4])
            e.b.while_(W[5], tramo)
            e.add_cell(fd, W[4])
        e.if_nonzero(W[1], uno_por_glifo)
        e.if_nonzero(W[2], por_tramos)

    def con_select():
        e.if_nonzero(L['CFF_FDS_OFF'], cid)
    e.if_nonzero(L['CFF_ROS'], con_select)


def _cff_private(e, gid):
    """Deja en CFF_* el Private y las subrutinas locales del glifo."""
    L = e.L
    W = [L['W%d' % i] for i in range(16)]
    _cff_fd_del_gid(e, gid)
    e.igual_celda(L['CFF_FD'], L['CFF_FD_ACT'], W[7])

    def carga():
        _pon(e, L['CFF_FD'], L['CFF_FD_ACT'])
        for n in ('CFF_LSUB_OFF', 'CFF_LSUB_N', 'CFF_LSUB_OFFS',
                  'CFF_LSUB_DATA', 'CFF_LSUB_OSZ', 'CFF_NOMINAL',
                  'CFF_DEFAULT'):
            e.clear(L[n])

        def cid():
            _pon(e, L['CFF_FD'], W[9])
            e.sub(W[9], 1)
            cff_index_meta(e, L['CFF_FDA_OFF'])
            _pon(e, L['IDX_N'], L['CFF_FDA_N'])
            e.lt(W[9], L['CFF_FDA_N'], W[8])

            def fda():
                cff_index_entrada(e, W[9], W[10], W[11])
                e.clear(L['CFF_FM'])
                emitir_dict_cff(e, W[10], W[11], 'fd')

                def suya():
                    # si no la trae la fuente, la de cada Font DICT
                    e.set(L['UPM'], 1000)
                    e.clear(L['MT_HAY'])
                    e.if_nonzero(L['CFF_FM'], lambda: _cff_matriz(e))
                e.if_zero(L['CFF_FMT'], suya)
                e.if_nonzero(L['CFF_FMT'], lambda: e.if_nonzero(
                    L['CFF_FM'], lambda: _cff_matriz_doble(e)))
            e.if_nonzero(W[8], fda)

        def con_fda():
            e.if_nonzero(L['CFF_FDA_OFF'], cid)
        e.if_nonzero(L['CFF_ROS'], con_fda)

        def privado():
            _pon(e, L['CFF_PRIV_OFF'], W[14])
            e.add_cell(W[14], L['CFF_PRIV_SIZE'])
            emitir_dict_cff(e, L['CFF_PRIV_OFF'], W[14], 'private')
        e.if_nonzero(L['CFF_PRIV_OFF'], privado)

        def localsubrs():
            cff_index_meta(e, L['CFF_LSUB_OFF'])
            _pon(e, L['IDX_N'], L['CFF_LSUB_N'])
            _pon(e, L['IDX_OFFS'], L['CFF_LSUB_OFFS'])
            _pon(e, L['IDX_DATA'], L['CFF_LSUB_DATA'])
            _pon(e, L['IDX_OSZ'], L['CFF_LSUB_OSZ'])
        e.if_nonzero(L['CFF_LSUB_OFF'], localsubrs)
        cff_bias(e, L['CFF_LSUB_N'], L['CFF_LSUB_BIAS'])
    e.if_zero(W[7], carga)


# ---------------------------------------------------------------------------
# sfnt: directorio de tablas, head/maxp/hhea/hmtx, loca/glyf simple, cmap 4
# ---------------------------------------------------------------------------

def emitir_parsear_sfnt(e):
    """Parsea el directorio sfnt y las tablas basicas en tiempo de ejecucion.

    Si hay tabla `CFF ` y no `glyf`, marca ES_CFF, fija CFF_BASE=T_CFF y
    llama a `emitir_parsear_cff`.  Si hay `glyf`+`loca`, deja los offsets de
    las tablas para el lector glyph.  Requiere los bytes de la fuente en el
    buffer del layout y `ESPECIAL` T_* a cero (se inicializan aqui)."""
    L = e.L
    for nombre in ('T_HEAD', 'T_MAXP', 'T_HHEA', 'T_HMTX', 'T_LOCA',
                   'T_GLYF', 'T_CMAP', 'T_CFF', 'T_POST', 'ES_CFF', 'CFF_BASE',
                   'NUM_GID', 'NUM_HM'):
        e.clear(L[nombre])
    e.set(L['UPM'], 1000)
    e.set(L['LOCA_FMT'], 1)
    W = [L['W%d' % i] for i in range(32)]
    # numTables en byte 4; pos = 12.  En una colección (`ttcf`), la primera
    e.clear(W[2])
    leer_byte(e, W[2], W[1])
    e.igual_const(W[1], ord('t'), W[3])

    def coleccion():
        e.set(W[0], 2)
        leer_byte(e, W[0], W[1])
        e.igual_const(W[1], ord('c'), W[3])

        def desplazada():
            e.set(W[0], 12)
            leer_u32(e, W[0], W[2])
        e.if_nonzero(W[3], desplazada)
    e.if_nonzero(W[3], coleccion)
    _pon(e, W[2], W[0])
    e.add(W[0], 4)
    leer_u16(e, W[0], W[1])  # W1 = numTables (contador)
    e.add(W[2], 12)          # W2 = pos
    # bucle por entrada de tabla
    def cuerpo_tabla():
        # tag en 4 bytes W4..W7
        _pon(e, W[2], W[8])
        for j in range(4):
            e.clear(W[4 + j])
            leer_byte(e, W[8], W[4 + j])
            e.add(W[8], 1)
        # offset u32 en pos+8
        _pon(e, W[2], W[9])
        e.add(W[9], 8)
        e.clear(W[10])
        leer_u32(e, W[9], W[10])
        # comparar tags
        def igual_tag(tag, destino):
            bytes_tag = tag if isinstance(tag, (bytes, bytearray)) else tag.encode()
            def nivel(j):
                e.igual_const(W[4 + j], bytes_tag[j], W[12])
                if j + 1 < 4:
                    e.if_nonzero(W[12], lambda j=j: nivel(j + 1))
                else:
                    e.if_nonzero(W[12], lambda: _pon(e, W[10], L[destino]))
            nivel(0)
        for tag, destino in (
            (b'head', 'T_HEAD'), (b'maxp', 'T_MAXP'), (b'hhea', 'T_HHEA'),
            (b'hmtx', 'T_HMTX'), (b'loca', 'T_LOCA'), (b'glyf', 'T_GLYF'),
            (b'cmap', 'T_CMAP'), (b'CFF ', 'T_CFF'),
            (b'post', 'T_POST'),
        ):
            e.igual_const(W[4], tag[0], W[13])
            if tag[0] == tag[1] or True:
                pass
            def match(tag=tag, destino=destino):
                # W4 ya coincide; seguir con bytes 1..3
                def nivel(j):
                    e.igual_const(W[4 + j], tag[j], W[12])
                    if j + 1 < 4:
                        e.if_nonzero(W[12], lambda j=j: nivel(j + 1))
                    else:
                        e.if_nonzero(W[12], lambda: _pon(e, W[10], L[destino]))
                nivel(1)
            # Solo intentar si el primer byte coincide (W13==1)
            e.if_nonzero(W[13], match)
        e.add(W[2], 16)
        e.sub(W[1], 1)
    e.b.while_(W[1], cuerpo_tabla)
    e.clear(W[1])
    e.clear(W[2])
    # head.unitsPerEm en head+18; head.indexToLocFormat en head+50
    e.igual_const(L['T_HEAD'], 0, W[14])
    def head_ok():
        _pon(e, L['T_HEAD'], W[15])
        e.add(W[15], 18)
        leer_u16(e, W[15], L['UPM'])
        e.igual_const(L['UPM'], 0, W[16])
        e.if_nonzero(W[16], lambda: e.set(L['UPM'], 1000))
        _pon(e, L['T_HEAD'], W[15])
        e.add(W[15], 50)
        leer_s16(e, W[15], W[17], W[18])
        _pon(e, W[17], L['LOCA_FMT'])
        # sin el número mágico (0x5F0F3CF5) en su sitio no es una tabla head
        _pon(e, L['T_HEAD'], W[15])
        e.add(W[15], 12)
        leer_u16(e, W[15], W[17])
        e.igual_const(W[17], 0x5F0F, W[16])
        e.if_zero(W[16], lambda: e.clear(L['T_HEAD']))
    e.if_zero(W[14], head_ok)
    e.igual_const(L['T_MAXP'], 0, W[14])
    def maxp_ok():
        _pon(e, L['T_MAXP'], W[15])
        e.add(W[15], 4)
        leer_u16(e, W[15], L['NUM_GID'])
    e.if_zero(W[14], maxp_ok)
    e.igual_const(L['T_HHEA'], 0, W[14])
    def hhea_ok():
        _pon(e, L['T_HHEA'], W[15])
        e.add(W[15], 34)
        leer_u16(e, W[15], L['NUM_HM'])
    e.if_zero(W[14], hhea_ok)
    # CFF en OpenType: T_CFF != 0 y T_GLYF == 0
    e.igual_const(L['T_CFF'], 0, W[19])
    e.igual_const(L['T_GLYF'], 0, W[20])
    def es_cff_otto():
        e.set(L['ES_CFF'], 1)
        _pon(e, L['T_CFF'], L['CFF_BASE'])
        emitir_parsear_cff(e)
    e.if_zero(W[19], lambda: e.if_nonzero(W[20], es_cff_otto))


def _doble(e, addr, tmp):
    """addr *= 2 (duplicacion); tmp debe ser distinta y queda a 0."""
    _pon(e, addr, tmp)
    e.move(tmp, addr)


def bit_de(e, val, bit, out):
    """out = (val >> bit) & 1; conserva val.  Usa S10..S12."""
    S10, S11, S12 = e.L['S10'], e.L['S11'], e.L['S12']
    if e.b._usar_intrinsecos():
        # el bit es el resto de partir por dos lo que queda tras quitar `bit`
        _pon(e, val, S11)
        if bit:
            e.partir(val, int(bit), S11, S10)
        e.partir(S11, 1, S12, S10)
        _pon(e, S10, out)
        for c in (S10, S11, S12):
            e.clear(c)
        return
    _pon(e, val, S10)
    for _ in range(int(bit)):
        e.div2(S10, S11)
        _pon(e, S11, S10)
    e.div2(S10, S12)
    _pon(e, S10, out)
    e.sub_celda(out, S12)
    e.sub_celda(out, S12)
    e.clear(S10)
    e.clear(S11)
    e.clear(S12)


def _parsear_flags_tt(e):
    """Lee la lista de flags TrueType (con REPEAT) a TT_FLAGS[0..N_PUNTOS)."""
    L = e.L
    W0, W1, W6, W7, W8, W9, W10, W11 = [L['W%d' % i] for i in
                                         (4, 5, 6, 7, 8, 9, 10, 11)]
    _pon(e, L['TT_INI'], L['TT_I'])
    e.set(W6, 1)

    def cuerpo():
        e.lt(L['TT_I'], L['N_PUNTOS'], W7)
        e.if_zero(W7, lambda: e.clear(W6))

        def paso():
            e.clear(L['TT_B0'])
            leer_byte(e, L['TT_POS'], L['TT_B0'])
            e.add(L['TT_POS'], 1)
            escribir_arr(e, 'TT_FLAGS', L['TT_I'], L['TT_B0'])
            e.add(L['TT_I'], 1)
            bit_de(e, L['TT_B0'], 3, W8)

            def con_rep():
                e.clear(W9)
                leer_byte(e, L['TT_POS'], W9)
                e.add(L['TT_POS'], 1)

                def rep_loop():
                    e.sub(W9, 1)
                    e.lt(L['TT_I'], L['N_PUNTOS'], W11)

                    def guardar():
                        escribir_arr(e, 'TT_FLAGS', L['TT_I'], L['TT_B0'])
                        e.add(L['TT_I'], 1)

                    e.if_nonzero(W11, guardar)

                e.b.while_(W9, rep_loop)

            e.if_nonzero(W8, con_rep)

        e.if_nonzero(W7, paso)

    e.b.while_(W6, cuerpo)
    e.clear(W6)
    e.clear(W7)


def _decodificar_eje_tt(e, bit_short, bit_same, arr_m, arr_n, es_y):
    """Decodifica un eje de coordenadas TrueType (x o y) a las matrices."""
    L = e.L
    cur_m = L['YACT_M'] if es_y else L['XACT_M']
    cur_n = L['YACT_N'] if es_y else L['XACT_N']
    W = [L['W%d' % i] for i in range(16)]
    FLAG, SHORT, SAME, MAG, NEG, TM, TN, cond, rem = W[:9]
    _pon(e, L['TT_INI'], L['TT_I'])
    e.clear(cur_m)
    e.clear(cur_n)
    e.set(rem, 1)

    def cuerpo():
        e.lt(L['TT_I'], L['N_PUNTOS'], cond)
        e.if_zero(cond, lambda: e.clear(rem))

        def paso():
            leer_arr(e, 'TT_FLAGS', L['TT_I'], FLAG)
            bit_de(e, FLAG, bit_short, SHORT)
            bit_de(e, FLAG, bit_same, SAME)

            def corto():
                e.clear(MAG)
                leer_byte(e, L['TT_POS'], MAG)
                e.add(L['TT_POS'], 1)
                e.igual_const(SAME, 0, NEG)  # neg = 1 si no es same/pos

            def largo():
                def es_cero():
                    e.clear(MAG)
                    e.clear(NEG)

                def leer16():
                    e.clear(MAG)
                    e.clear(NEG)
                    leer_s16(e, L['TT_POS'], MAG, NEG)
                    e.add(L['TT_POS'], 2)

                e.if_nonzero(SAME, es_cero)
                e.if_zero(SAME, leer16)

            e.if_nonzero(SHORT, corto)
            e.if_zero(SHORT, largo)
            sadd(e, cur_m, cur_n, MAG, NEG, TM, TN)
            _pon(e, TM, cur_m)
            _pon(e, TN, cur_n)
            escribir_arr(e, arr_m, L['TT_I'], cur_m)
            escribir_arr(e, arr_n, L['TT_I'], cur_n)
            e.add(L['TT_I'], 1)

        e.if_nonzero(cond, paso)

    e.b.while_(rem, cuerpo)
    e.clear(rem)
    e.clear(cond)
    e.clear(FLAG)
    e.clear(SHORT)
    e.clear(SAME)
    e.clear(MAG)
    e.clear(NEG)


def emitir_preparar_glyph_tt(e, gid, coloca=None):
    """Contorno de un glifo TrueType, simple o compuesto, en XM/XN/YM/YN,
    TT_FLAGS e INI_CONT/FIN_CONT; deja N_PUNTOS, N_CONT y GID_I=0.

    Los compuestos se recorren con una pila en CP_PILA (hasta MAX_COMPUESTOS
    uno dentro de otro): cada componente se añade detrás de los anteriores y se
    transforma al terminarlo.  `coloca` ejecuta el programa del compuesto, que
    está en CP_POS, sobre los puntos que van desde CP_C0.
    """
    L = e.L
    b = e.b
    for nombre in ('N_PUNTOS', 'N_CONT', 'GID_I', 'XACT_M', 'XACT_N',
                   'YACT_M', 'YACT_N', 'G_START', 'G_END', 'G_GLEN',
                   'TT_NCONT', 'TT_NPTS', 'TT_POS', 'TT_I', 'CP_N'):
        e.clear(L[nombre])
    if gid != L['GID']:
        _pon(e, gid, L['GID'])   # conserva el gid del llamador si es otra celda
    gid = L['GID']
    W = [L['W%d' % i] for i in range(48)]
    H = [L['H%d' % i] for i in range(100, 110)]
    est, cupo = L['CP_EST'], L['CP_CUPO']
    # estados: 1 entra en GID, 2 lo ha terminado, 3 lee otro componente
    e.set(est, 1)
    e.set(cupo, 400)

    def entra():
        e.set(est, 2)
        e.lt(gid, L['NUM_GID'], W[0])

        def con_loca():
            e.if_nonzero(L['T_GLYF'], lambda: _calcular_loca_tt(e, gid, W))
        e.if_nonzero(W[0], lambda: e.if_nonzero(L['T_LOCA'], con_loca))

    def termina():
        e.igual_const(L['CP_N'], 0, H[1])
        e.if_nonzero(H[1], lambda: e.clear(est))
        e.if_zero(H[1], lambda: _tt_acaba_componente(e, coloca))

    def paso():
        _pon(e, est, H[0])
        for n, cuerpo in ((1, entra), (2, termina),
                          (3, lambda: _tt_lee_componente(e))):
            e.igual_const(H[0], n, H[2])
            e.if_nonzero(H[2], cuerpo)
        e.sub(cupo, 1)
        e.if_zero(cupo, lambda: e.clear(est))
    b.while_(est, paso)
    for n in ('CP_N', 'CP_CUPO', 'W0'):
        e.clear(L[n])


# marco de CP_PILA: por dónde va la lectura, banderas, primer punto del
# compuesto, primer punto del componente y su transformación
_CP_CAMPOS = ('CP_POS', 'CP_FLG', 'CP_C0', 'CP_P0', 'CP_AM', 'CP_AN', 'CP_BM',
              'CP_BN', 'CP_CM', 'CP_CN', 'CP_DM', 'CP_DN', 'CP_EM', 'CP_EN',
              'CP_FM', 'CP_FN')
assert len(_CP_CAMPOS) == CP_MARCO


def _tt_marco(e, guarda, campos=_CP_CAMPOS):
    """Guarda o carga el marco CP_N - 1."""
    L = e.L
    _pon(e, L['CP_N'], L['CP_IDX'])
    e.sub(L['CP_IDX'], 1)
    e.por16(L['CP_IDX'])
    for i, n in enumerate(_CP_CAMPOS):
        if n in campos:
            (escribir_arr if guarda else leer_arr)(e, 'CP_PILA', L['CP_IDX'],
                                                   L[n])
        e.add(L['CP_IDX'], 1)


def _tt_lee_componente(e):
    """Lee el registro del componente en curso y pasa a su glifo."""
    L = e.L
    pos, fl = L['CP_POS'], L['CP_FLG']
    b1, b2 = L['H102'], L['H103']
    _tt_marco(e, False, ('CP_POS', 'CP_C0'))
    leer_u16(e, pos, fl)
    e.add(pos, 2)
    leer_u16(e, pos, L['GID'])
    e.add(pos, 2)
    _pon(e, L['N_PUNTOS'], L['CP_P0'])
    for v in 'ABCDEF':
        scero(e, L['CP_%sM' % v], L['CP_%sN' % v])
    e.set(L['CP_AM'], 16384)
    e.set(L['CP_DM'], 16384)
    # argumentos: palabras o bytes, desplazamientos (con signo) o puntos
    bit_de(e, fl, 0, b1)
    bit_de(e, fl, 1, b2)
    for v in 'EF':
        m, n = L['CP_%sM' % v], L['CP_%sN' % v]

        def palabra():
            e.if_nonzero(b2, lambda: leer_s16(e, pos, m, n))
            e.if_zero(b2, lambda: leer_u16(e, pos, m))
            e.add(pos, 2)

        def octeto():
            leer_byte(e, pos, m)
            e.add(pos, 1)

            def signo():
                e.set(L['H104'], 128)
                e.lt(m, L['H104'], L['H105'])

                def resta():
                    e.set(L['H104'], 256)
                    e.sub_celda(L['H104'], m)
                    _pon(e, L['H104'], m)
                    e.set(n, 1)
                e.if_zero(L['H105'], resta)
            e.if_nonzero(b2, signo)
        e.if_nonzero(b1, palabra)
        e.if_zero(b1, octeto)

    def f2_14(*vs):
        for v in vs:
            leer_s16(e, pos, L['CP_%sM' % v], L['CP_%sN' % v])
            e.add(pos, 2)

    def una():
        f2_14('A')
        scopiar(e, L['CP_AM'], L['CP_AN'], L['CP_DM'], L['CP_DN'])
    for bit, lee in ((3, una), (6, lambda: f2_14('A', 'D')),
                     (7, lambda: f2_14('A', 'B', 'C', 'D'))):
        bit_de(e, fl, bit, b1)
        e.if_nonzero(b1, lee)
    _tt_marco(e, True)
    e.set(L['CP_EST'], 1)


def _tt_acaba_componente(e, coloca=None):
    """Coloca los puntos del componente que acaba de terminar."""
    L = e.L
    b = e.b
    P = {v: (L['CP_%sM' % v], L['CP_%sN' % v]) for v in 'ABCDEFXYPQR'}
    k, cond = L['CP_K'], L['CP_VM']
    _tt_marco(e, False)

    def punto(idx, guarda=False):
        for arr, c in (('XM', 'CP_XM'), ('XN', 'CP_XN'), ('YM', 'CP_YM'),
                       ('YN', 'CP_YN')):
            (escribir_arr if guarda else leer_arr)(e, arr, idx, L[c])

    def recorre(cambia):
        _pon(e, L['CP_P0'], k)
        e.lt(k, L['N_PUNTOS'], cond)

        def uno():
            punto(k)
            cambia()
            punto(k, True)
            e.add(k, 1)
            e.lt(k, L['N_PUNTOS'], cond)
        b.while_(cond, uno)

    def lineal():
        def eje(dst, a, c):
            """dst = (x*a + y*c) / 16384 redondeado"""
            smul(e, *P['X'], *P[a], *P['P'])
            smul(e, *P['Y'], *P[c], *P['Q'])
            sadd(e, *P['P'], *P['Q'], *P['R'])
            e.add(P['R'][0], 8192)
            e.partir(P['R'][0], 14, dst[0], L['CP_VN'])
            _pon(e, P['R'][1], dst[1])

        def cambia():
            nx = (L['H106'], L['H107'])
            eje(nx, 'A', 'C')
            eje((L['H108'], L['H109']), 'B', 'D')
            scopiar(e, *nx, *P['X'])
            scopiar(e, L['H108'], L['H109'], *P['Y'])
        recorre(cambia)
    for bit in (3, 6, 7):
        bit_de(e, L['CP_FLG'], bit, L['H104'])
        if bit == 3:
            e.clear(L['H105'])
        e.add_cell(L['H105'], L['H104'])
    e.if_nonzero(L['H105'], lineal)

    def por_puntos():
        # E y F son dos puntos que han de coincidir: el de lo ya colocado y
        # el del componente
        e.add_cell(P['E'][0], L['CP_C0'])
        punto(P['E'][0])
        scopiar(e, *P['X'], *P['P'])
        scopiar(e, *P['Y'], *P['Q'])
        e.add_cell(P['F'][0], L['CP_P0'])
        punto(P['F'][0])
        ssub(e, *P['P'], *P['X'], *P['E'])
        ssub(e, *P['Q'], *P['Y'], *P['F'])
    bit_de(e, L['CP_FLG'], 1, L['H104'])
    e.if_zero(L['H104'], por_puntos)

    def mueve():
        def cambia():
            for v, d in (('X', 'E'), ('Y', 'F')):
                sadd(e, *P[v], *P[d], *P['P'])
                scopiar(e, *P['P'], *P[v])
        recorre(cambia)
    _pon(e, P['E'][0], L['H105'])
    e.add_cell(L['H105'], P['F'][0])
    e.if_nonzero(L['H105'], mueve)
    # ¿queda otro componente?
    bit_de(e, L['CP_FLG'], 5, L['H104'])
    e.if_nonzero(L['H104'], lambda: e.set(L['CP_EST'], 3))

    def sube():
        if coloca is not None:
            bit_de(e, L['CP_FLG'], 8, L['H105'])
            e.if_nonzero(L['H105'], coloca)
        e.sub(L['CP_N'], 1)
        e.set(L['CP_EST'], 2)
    e.if_zero(L['H104'], sube)


def _tt_abre_compuesto(e, ini):
    """Mete en la pila el compuesto cuya cabecera está en `ini`."""
    L = e.L
    e.set(L['H104'], MAX_COMPUESTOS)
    e.lt(L['CP_N'], L['H104'], L['H105'])

    def mete():
        e.add(L['CP_N'], 1)
        _pon(e, ini, L['CP_POS'])
        e.add(L['CP_POS'], 10)
        _pon(e, L['N_PUNTOS'], L['CP_C0'])
        _tt_marco(e, True, ('CP_POS', 'CP_C0'))
        e.set(L['CP_EST'], 3)
    e.if_nonzero(L['H105'], mete)


def _calcular_loca_tt(e, gid, W):
    L = e.L
    # G_START / G_END con loca formato 0 (u16*2) o 1 (u32)
    e.igual_const(L['LOCA_FMT'], 0, W[3])

    def corto():
        _pon(e, L['T_LOCA'], W[4])
        e.set(W[5], 2)
        e.mul_celda(gid, W[5], W[6])
        e.add_cell(W[4], W[6])
        leer_u16(e, W[4], W[7])
        e.add(W[4], 2)
        leer_u16(e, W[4], W[8])
        _doble(e, W[7], W[9])
        _doble(e, W[8], W[9])
        _pon(e, W[7], L['G_START'])
        _pon(e, W[8], L['G_END'])

    def largo():
        _pon(e, L['T_LOCA'], W[4])
        e.set(W[5], 4)
        e.mul_celda(gid, W[5], W[6])
        e.add_cell(W[4], W[6])
        leer_u32(e, W[4], W[7])
        e.add(W[4], 4)
        leer_u32(e, W[4], W[8])
        _pon(e, W[7], L['G_START'])
        _pon(e, W[8], L['G_END'])

    e.if_nonzero(W[3], corto)
    e.if_zero(W[3], largo)
    # rango no vacio y longitud >= 10
    e.lt(L['G_START'], L['G_END'], W[10])

    def con_rango():
        _pon(e, L['G_END'], W[11])
        e.sub_celda(W[11], L['G_START'])  # G_GLEN
        e.set(W[13], 10)
        e.lt(W[11], W[13], W[12])  # W12 = len < 10
        def con_len():
            _pon(e, W[11], L['G_GLEN'])
            # ini absoluto en glyf = T_GLYF + G_START
            _pon(e, L['T_GLYF'], W[14])
            e.add_cell(W[14], L['G_START'])
            # ncont = s16 al inicio del glifo
            leer_s16(e, W[14], W[15], W[16])
            e.igual_const(W[15], 0, W[17])  # mag == 0
            e.igual_const(W[16], 0, W[18])  # neg == 0
            e.set(W[19], L['MAX_PUNTOS'])
            e.lt(W[15], W[19], W[20])       # mag < MAX_PUNTOS
            def ncont_ok():
                _pon(e, W[15], L['TT_NCONT'])
                # ultimo endpoint en ini+10+2*(ncont-1)
                _pon(e, W[14], W[21])
                e.add(W[21], 10)
                _pon(e, L['TT_NCONT'], W[23])
                e.if_nonzero(W[23], lambda: e.sub(W[23], 1))
                e.set(W[24], 2)
                e.mul_celda(W[23], W[24], W[22])
                e.add_cell(W[21], W[22])
                leer_u16(e, W[21], W[25])
                _pon(e, W[25], W[26])
                e.add(W[26], 1)  # npts
                e.add_cell(W[26], L['N_PUNTOS'])  # con los que ya hubiera
                e.set(W[27], L['MAX_PUNTOS'])
                e.add(W[27], 1)
                e.lt(W[26], W[27], W[28])  # npts < max+1
                def npts_ok():
                    _pon(e, L['N_PUNTOS'], L['TT_INI'])
                    _pon(e, L['N_CONT'], W[29])
                    _pon(e, L['TT_INI'], W[31])
                    _pon(e, L['TT_NCONT'], W[30])
                    _pon(e, W[14], W[32])
                    e.add(W[32], 10)

                    def cuerpo_end():
                        leer_u16(e, W[32], W[33])
                        e.add_cell(W[33], L['TT_INI'])
                        e.add(W[32], 2)
                        escribir_arr(e, 'FIN_CONT', W[29], W[33])
                        escribir_arr(e, 'INI_CONT', W[29], W[31])
                        _pon(e, W[33], W[31])
                        e.add(W[31], 1)
                        e.add(W[29], 1)
                        e.sub(W[30], 1)

                    e.b.while_(W[30], cuerpo_end)
                    _pon(e, W[26], L['N_PUNTOS'])
                    e.add_cell(L['N_CONT'], L['TT_NCONT'])
                    # posicion de flags = ini + 10 + 2*ncont + 2 + instrLen
                    _pon(e, W[14], L['TT_POS'])
                    e.add(L['TT_POS'], 10)
                    e.set(W[24], 2)
                    e.mul_celda(L['TT_NCONT'], W[24], W[35])
                    e.add_cell(L['TT_POS'], W[35])
                    leer_u16(e, L['TT_POS'], W[36])
                    e.add(L['TT_POS'], 2)
                    e.add_cell(L['TT_POS'], W[36])
                    _parsear_flags_tt(e)
                    _decodificar_eje_tt(e, 1, 4, 'XM', 'XN', False)
                    _decodificar_eje_tt(e, 2, 5, 'YM', 'YN', True)

                e.if_nonzero(W[28], npts_ok)
            e.if_nonzero(W[20], lambda: e.if_zero(W[17], lambda: e.if_nonzero(W[18], ncont_ok)))
            e.if_zero(W[18], lambda: _tt_abre_compuesto(e, W[14]))
        e.if_zero(W[12], con_len)

    e.if_nonzero(W[10], con_rango)


# ---------------------------------------------------------------------------
# Rasterizador BF a mascara 8x8 binaria (ppem=8, linea base fila 6)
# ---------------------------------------------------------------------------

def emitir_rasterizar_8x8(e):
    """Rellena FILA0..FILA7 con el glifo en una mascara 8x8 binaria.

    Para el pixel (col, fila) se evalua el winding number en el centro de
    pixel muestreado a ppem 8 con la linea base en la fila 6, igual que
    `FuentePDF.proveedor_glifo` (muestreo en el centro, sin antialias):
        x_font = (2*col + 1) * P / 2      (P = unitsPerEm // 8)
        y_font = (11 - 2*fila) * P / 2
    Se trabaja con todas las coordenadas multiplicadas por 2.  Los puntos
    estan en las matrices XM/XN/YM/YN con magnitud+signo y los contornos en
    INI_CONT/FIN_CONT (regla nonzero, soporta huecos)."""
    L = e.L
    W = [L['W%d' % i] for i in range(48)]
    def r(nombre):
        return L['RA_' + nombre]
    # P = UPM // 8 (tres divisiones por 2)
    e.div2(L['UPM'], W[40])
    e.div2(W[40], W[41])
    e.div2(W[41], L['P_PIXEL'])
    e.igual_const(L['P_PIXEL'], 0, W[40])
    e.if_nonzero(W[40], lambda: e.set(L['P_PIXEL'], 1))
    # W0/W1 = winding (mag, neg); W2/W3 = SX; W4/W5 = SY;
    # W6/W7 = paso 2P (mag, 0); W8 = col; W9 = cols restantes;
    # W10 = bitmask; W11 = filas restantes; W12 = fila;
    # W13 = c; W14 = contornos restantes; W15 = ini; W16 = fin;
    # W17 = i; W18 = puntos restantes; W19 = j; W20..W24 flags/consts.
    _pon(e, L['P_PIXEL'], W[6])
    _doble(e, W[6], W[43])  # W6 = 2P
    e.clear(W[7])
    e.set(W[23], 1)
    e.clear(W[24])
    # SY = 11*P (positivo)
    e.mul_const(L['P_PIXEL'], 11, W[4])
    e.clear(W[5])
    e.set(W[11], 8)
    e.clear(W[12])

    def cuerpo_fila():
        # SX = P
        _pon(e, L['P_PIXEL'], W[2])
        e.clear(W[3])
        e.clear(L['FILA_BITS'])
        e.clear(W[8])
        e.set(W[9], 8)
        e.set(W[10], 1)

        def cuerpo_col():
            # WIND = 0
            e.clear(W[0])
            e.clear(W[1])
            # contornos
            e.clear(W[13])
            _pon(e, L['N_CONT'], W[14])

            def cuerpo_contorno():
                _pon(e, W[13], W[43])
                leer_arr(e, 'INI_CONT', W[43], W[15])
                leer_arr(e, 'FIN_CONT', W[43], W[16])
                _pon(e, W[15], W[17])
                _pon(e, W[16], W[18])
                e.sub_celda(W[18], W[15])  # fin-ini
                e.add(W[18], 1)            # numero de puntos
                def cuerpo_punto():
                    # j = (i < fin) ? i+1 : ini
                    e.lt(W[17], W[16], W[21])
                    def jmas():
                        _pon(e, W[17], W[19])
                        e.add(W[19], 1)
                    def jinicio():
                        _pon(e, W[15], W[19])
                    e.if_nonzero(W[21], jmas)
                    e.if_zero(W[21], jinicio)
                    # cargar puntos i y j
                    def cargar(idx, sufijo):
                        for base, arr in (('X', 'XM'), ('X', 'XN'),
                                          ('Y', 'YM'), ('Y', 'YN')):
                            pass
                    leer_arr(e, 'XM', W[17], r('X0M'))
                    leer_arr(e, 'XN', W[17], r('X0N'))
                    leer_arr(e, 'YM', W[17], r('Y0M'))
                    leer_arr(e, 'YN', W[17], r('Y0N'))
                    leer_arr(e, 'XM', W[19], r('X1M'))
                    leer_arr(e, 'XN', W[19], r('X1N'))
                    leer_arr(e, 'YM', W[19], r('Y1M'))
                    leer_arr(e, 'YN', W[19], r('Y1N'))
                    # Las muestras SX/SY estan multiplicadas por 2: los
                    # puntos tambien se duplican (solo la magnitud).
                    for celda in (r('X0M'), r('Y0M'), r('X1M'), r('Y1M')):
                        _doble(e, celda, r('T10M'))
                    # isLeft = (x1-x0)*(sy-y0) - (sx-x0)*(y1-y0)
                    ssub(e, W[2], W[3], r('X0M'), r('X0N'), r('T4M'), r('T4N'))
                    ssub(e, W[4], W[5], r('Y0M'), r('Y0N'), r('T1M'), r('T1N'))
                    ssub(e, r('X1M'), r('X1N'), r('X0M'), r('X0N'), r('T2M'), r('T2N'))
                    smul(e, r('T2M'), r('T2N'), r('T1M'), r('T1N'), r('T3M'), r('T3N'))
                    ssub(e, r('Y1M'), r('Y1N'), r('Y0M'), r('Y0N'), r('T5M'), r('T5N'))
                    smul(e, r('T4M'), r('T4N'), r('T5M'), r('T5N'), r('T6M'), r('T6N'))
                    ssub(e, r('T3M'), r('T3N'), r('T6M'), r('T6N'), r('T7M'), r('T7N'))
                    # y0 <= sy ?  (W20 = sy < y0)
                    slt(e, W[4], W[5], r('Y0M'), r('Y0N'), W[20])

                    def y0_le():
                        slt(e, W[4], W[5], r('Y1M'), r('Y1N'), W[21])

                        def sy_lt_y1():
                            # isLeft > 0 ?
                            slt(e, L['ZERO'], L['ZERO'], r('T7M'), r('T7N'), W[22])

                            def inc():
                                sadd(e, W[0], W[1], W[23], W[24], r('T8M'), r('T8N'))
                                _pon(e, r('T8M'), W[0])
                                _pon(e, r('T8N'), W[1])

                            e.if_nonzero(W[22], inc)

                        e.if_nonzero(W[21], sy_lt_y1)

                    def y0_gt():
                        slt(e, W[4], W[5], r('Y1M'), r('Y1N'), W[21])

                        def y1_le():
                            slt(e, r('T7M'), r('T7N'), L['ZERO'], L['ZERO'], W[22])

                            def dec():
                                # restar 1: WIND - 1
                                ssub(e, W[0], W[1], W[23], W[24], r('T8M'), r('T8N'))
                                _pon(e, r('T8M'), W[0])
                                _pon(e, r('T8N'), W[1])

                            e.if_nonzero(W[22], dec)

                        e.if_zero(W[21], y1_le)

                    e.if_zero(W[20], y0_le)
                    e.if_nonzero(W[20], y0_gt)
                    e.add(W[17], 1)
                    e.sub(W[18], 1)

                e.b.while_(W[18], cuerpo_punto)
                e.sub(W[14], 1)
                e.add(W[13], 1)

            e.b.while_(W[14], cuerpo_contorno)
            # si winding != 0 -> tinta: FILA_BITS |= BITMASK
            e.igual_const(W[0], 0, W[22])
            e.if_zero(W[22], lambda: e.add_cell(L['FILA_BITS'], W[10]))
            # avanzar SX += 2P
            sadd(e, W[2], W[3], W[6], W[7], r('T8M'), r('T8N'))
            _pon(e, r('T8M'), W[2])
            _pon(e, r('T8N'), W[3])
            _doble(e, W[10], r('T9M'))
            e.add(W[8], 1)
            e.sub(W[9], 1)

        e.b.while_(W[9], cuerpo_col)
        escribir_arr(e, 'FILAS_ARR', W[12], L['FILA_BITS'])
        # SY -= 2P
        ssub(e, W[4], W[5], W[6], W[7], r('T9M'), r('T9N'))
        _pon(e, r('T9M'), W[4])
        _pon(e, r('T9N'), W[5])
        e.add(W[12], 1)
        e.sub(W[11], 1)

    e.b.while_(W[11], cuerpo_fila)
    # copiar FILAS_ARR[0..7] a FILA0..FILA7 (celdas consecutivas)
    for i in range(8):
        e.clear(W[42])
        e.set(W[42], i)
        leer_arr(e, 'FILAS_ARR', W[42], W[43])
        _pon(e, W[43], L['FILA%d' % i])


# ---------------------------------------------------------------------------
# Anchos: hmtx / CFF, /Widths, /W y /DW
# ---------------------------------------------------------------------------

def _convertir_a_mil(e, src_m, src_n, out_mil):
    """out_mil = src_m * 1000 // UPM (src positivo; exacto si UPM==1000)."""
    L = e.L
    H70, H71, H72, H73, H74 = (L['H%d' % i] for i in range(70, 75))
    e.igual_const(L['UPM'], 1000, H70)

    def exacto():
        _pon(e, src_m, out_mil)

    def general():
        e.igual_const(L['UPM'], 0, H71)
        def con_upm():
            e.clear(H72)
            e.mul1000(src_m, H72)
            e.clear(H73)
            e.clear(H74)
            e.div_mod(H72, L['UPM'], H73, H74)
            _pon(e, H73, out_mil)
        def sin_upm():
            _pon(e, src_m, out_mil)
        e.if_zero(H71, con_upm)
        e.if_nonzero(H71, sin_upm)

    e.if_nonzero(H70, exacto)
    e.if_zero(H70, general)
    e.clear(H70)
    e.clear(H71)
    e.clear(H72)
    e.clear(H73)
    e.clear(H74)


def emitir_ancho_gid_bf(e, gid, out_m, out_n):
    """out_m/out_n (magnitud, signo 0/1) = avance del gid en unidades de
    fuente: hmtx si T_HMTX!=0; si no, anchura Type 2 del charstring CFF."""
    L = e.L
    if gid != L['GID']:
        _pon(e, gid, L['GID'])
    gid = L['GID']
    H48, H49, H50, H51, H52, H53, H54 = (L['H%d' % i] for i in range(48, 55))
    e.clear(out_m)
    e.clear(out_n)
    e.igual_const(L['T_HMTX'], 0, H48)
    # flag H48 == 1 -> no hay hmtx; se usa si ES_CFF
    def hmtx_body():
        e.igual_const(L['NUM_HM'], 0, H50)
        def hm_ok():
            e.lt(gid, L['NUM_HM'], H51)  # H51 = gid < NUM_HM
            def gmenor():
                _pon(e, gid, H52)
            def gmayor():
                _pon(e, L['NUM_HM'], H52)
                e.sub(H52, 1)
            e.if_nonzero(H51, gmenor)
            e.if_zero(H51, gmayor)
            e.set(H53, 4)
            e.mul_celda(H52, H53, H54)
            _pon(e, L['T_HMTX'], H50)
            e.add_cell(H50, H54)
            leer_u16(e, H50, H51)
            _pon(e, H51, out_m)
            e.clear(out_n)
        e.if_zero(H50, hm_ok)

    def sin_hmtx():
        e.igual_const(L['ES_CFF'], 0, H49)
        def cff_body():
            emitir_type2_gid(e, gid)
            _pon(e, L['ANCHO_FUENTE_M'], out_m)
            _pon(e, L['ANCHO_FUENTE_N'], out_n)
        e.if_zero(H49, cff_body)

    e.if_zero(H48, hmtx_body)
    e.if_nonzero(H48, sin_hmtx)
    for c in (H48, H49, H50, H51, H52, H53, H54):
        e.clear(c)


def emitir_ancho_gid_mil_bf(e, gid, out_mil):
    """out_mil = ancho del gid en milésimas de em (hmtx o CFF)."""
    L = e.L
    tmp_m, tmp_n = L['CS_ARG'], L['CS_ARG2']
    emitir_ancho_gid_bf(e, gid, tmp_m, tmp_n)
    _convertir_a_mil(e, tmp_m, tmp_n, out_mil)


def emitir_ancho_simple_bf(e, codigo, out, *, first_char=0, widths=None,
                           missing_width=0, gid_cell=None):
    """Resuelve `/Widths`/`/FirstChar`/`/MissingWidth` en BF.

    `widths` es una secuencia Python (los enteros de `/Widths` tal como los
    tiene el diccionario PDF); se emite una cadena de comparaciones
    `codigo == first_char+i -> out = widths[i]`.  Si `widths is None` y se da
    `gid_cell`, se usa el avance de la fuente (hmtx/CFF) convertido a
    milésimas de em; si no, `out = missing_width`."""
    L = e.L
    flag = L['H50']
    e.set(out, int(round(missing_width)))
    if widths is not None:
        for i, w in enumerate(widths):
            if w is None:
                continue
            val = int(round(float(w)))
            e.igual_const(codigo, int(first_char) + i, flag)
            e.if_nonzero(flag, lambda val=val: e.set(out, val))
        e.clear(flag)
        return
    if gid_cell is not None:
        emitir_ancho_gid_mil_bf(e, gid_cell, out)
    e.clear(flag)


def emitir_ancho_cid_bf(e, cid, out, *, W=None, DW=1000, missing_width=None):
    """Resuelve `/W` (las dos formas: `c [w...]` y `c1 c2 w`) y `/DW`.

    `W` es la estructura Python ya normalizada (lista de enteros y listas,
    como `[1, [700, 800], 5, 7, 400]`); `out` recibe el ancho (por defecto
    `DW`)."""
    L = e.L
    flag1 = L['H50']
    flag2 = L['H51']
    cb = L['H52']
    c2b = L['H53']
    e.set(out, int(round(DW)))
    if not W:
        e.clear(flag1); e.clear(flag2); e.clear(cb); e.clear(c2b)
        return
    reglas = []
    i = 0
    while i < len(W):
        c1 = int(W[i]); i += 1
        if i < len(W) and isinstance(W[i], (list, tuple)):
            ws = [int(round(float(x))) for x in W[i]]
            i += 1
            reglas.append((c1, None, ws))
        else:
            c2 = int(W[i]); w = int(round(float(W[i + 1]))); i += 2
            reglas.append((c1, c2, w))
    for c1, c2, ws in reglas:
        if c2 is None:
            for j, w in enumerate(ws):
                e.igual_const(cid, c1 + j, flag1)
                e.if_nonzero(flag1, lambda w=w: e.set(out, w))
        else:
            e.set(cb, c1)
            e.set(c2b, c2)
            e.lt(cid, cb, flag1)  # cid < c1
            def en_rango():
                e.lt(c2b, cid, flag2)  # c2 < cid
                def dentro():
                    e.set(out, ws)
                e.if_zero(flag2, dentro)
            e.if_zero(flag1, en_rango)
    for c in (flag1, flag2, cb, c2b):
        e.clear(c)


# ---------------------------------------------------------------------------
# cmap formato 4 y CID->GID CFF
# ---------------------------------------------------------------------------

def _emitir_cmap4_gid_bf_viejo(e, cp, gid_out):
    """out = gid para el punto de codigo `cp` segun la mejor subtabla
    formato 4 de la tabla cmap (empates: (3,1) > (0,x) > (3,x)).  Soporta
    idRangeOffset 0 y glyphIdArray.  Si no hay tabla o no hay caracter -> 0."""
    L = e.L
    # H48 = cp interno, H49 = gid interno; H50..H99 temporales
    H = [L['H%d' % i] for i in range(50, 100)]
    _pon(e, cp, L['H48'])
    cp = L['H48']
    g = L['H49']
    e.clear(g)
    e.clear(gid_out)
    flag_cmap = H[0]
    e.igual_const(L['T_CMAP'], 0, flag_cmap)

    def con_cmap():
        # H1 = pos=T_CMAP+2; H2 = numRecords
        _pon(e, L['T_CMAP'], H[1])
        e.add(H[1], 2)
        leer_u16(e, H[1], H[2])
        # mejor: H3=suboff, H4=score; bucle: H5=i, H6=restantes, H7=8
        e.clear(H[3]); e.clear(H[4])
        e.clear(H[5])
        _pon(e, H[2], H[6])
        e.set(H[7], 8)
        e.set(H[60], 3); e.set(H[61], 1); e.set(H[62], 6)
        e.set(H[63], 4); e.set(H[64], 2); e.set(H[65], 0)
        e.set(H[66], 4); e.set(H[67], 8); e.set(H[68], 0)

        def cuerpo_rec():
            # posrec = T_CMAP+4+8*i -> H8
            _pon(e, L['T_CMAP'], H[8])
            e.add(H[8], 4)
            e.mul_celda(H[5], H[7], H[9])
            e.add_cell(H[8], H[9])
            leer_u16(e, H[8], H[10])          # platform
            _pon(e, H[8], H[11]); e.add(H[11], 2)
            leer_u16(e, H[11], H[12])         # encoding
            _pon(e, H[8], H[13]); e.add(H[13], 4)
            leer_u32(e, H[13], H[14])         # suboff relativo a cmap
            _pon(e, L['T_CMAP'], H[15])
            e.add_cell(H[15], H[14])
            leer_u16(e, H[15], H[16])         # format
            e.igual_const(H[16], 4, H[17])
            def es4():
                e.clear(H[18])  # score
                # platform==3 & encoding==1 -> 6
                e.igual_const(H[10], 3, H[19])
                e.igual_const(H[12], 1, H[20])
                def plat3_enc1():
                    e.igual_const(H[12], 1, H[21])
                    e.if_nonzero(H[21], lambda: e.set(H[18], 6))
                e.if_nonzero(H[19], plat3_enc1)
                # platform==0 -> 4
                e.igual_const(H[10], 0, H[21])
                e.if_nonzero(H[21], lambda: e.set(H[18], 4))
                # platform==3 (no 3,1) -> 2
                def p3_otro():
                    e.igual_const(H[12], 1, H[21])
                    e.if_zero(H[21], lambda: e.set(H[18], 2))
                e.if_nonzero(H[19], p3_otro)
                # if score > best_score -> actualizar
                e.lt(H[4], H[18], H[22])
                def mejor():
                    _pon(e, H[14], H[3])
                    _pon(e, H[18], H[4])
                e.if_nonzero(H[22], mejor)
            e.if_nonzero(H[17], es4)
            e.add(H[5], 1)
            e.sub(H[6], 1)

        e.b.while_(H[6], cuerpo_rec)
        # si H3==0 no hay subtabla 4
        e.igual_const(H[3], 0, H[23])
        def hay_sub():
            # base = T_CMAP + best_off -> H24
            _pon(e, L['T_CMAP'], H[24])
            e.add_cell(H[24], H[3])
            _pon(e, H[24], H[25]); e.add(H[25], 6)
            leer_u16(e, H[25], H[26])  # seg_x2
            e.div2(H[26], H[27])       # segCount H27
            e.igual_const(H[27], 0, H[28])
            def con_seg():
                # off_fin = base+14 -> H28
                _pon(e, H[24], H[28]); e.add(H[28], 14)
                # off_ini = fin + 2*seg + 2 -> H29
                e.set(H[67], 2)
                e.mul_celda(H[27], H[67], H[30])
                _pon(e, H[28], H[29]); e.add_cell(H[29], H[30]); e.add(H[29], 2)
                _pon(e, H[29], H[31]); e.add_cell(H[31], H[30])  # delta
                _pon(e, H[31], H[32]); e.add_cell(H[32], H[30])  # range
                # H33 = i, H34 = restantes, H35 = encontrado flag
                e.clear(H[33]); _pon(e, H[27], H[34]); e.clear(H[35])
                e.set(H[66], 4)
                def cuerpo_seg():
                    # if encontrado != 0 -> no hacer nada; se procesa solo si H35==0
                    # i*2 -> H36
                    e.mul_celda(H[33], H[67], H[36])
                    # fin = u16[off_fin + 2i] -> H37
                    _pon(e, H[28], H[37]); e.add_cell(H[37], H[36])
                    leer_u16(e, H[37], H[38])
                    # end < cp? H39 = lt(fin, cp)
                    e.lt(H[38], cp, H[39])
                    def revisar():
                        # ini = u16[off_ini + 2i] -> H40
                        _pon(e, H[29], H[40]); e.add_cell(H[40], H[36])
                        leer_u16(e, H[40], H[41])
                        e.lt(cp, H[41], H[42])  # cp < ini?
                        def en_rango():
                            # delta s16[off_delta+2i] -> H43 mag, H44 neg
                            _pon(e, H[31], H[45]); e.add_cell(H[45], H[36])
                            leer_s16(e, H[45], H[43], H[44])
                            # range u16[off_range+2i] -> H46
                            _pon(e, H[32], H[47]); e.add_cell(H[47], H[36])
                            leer_u16(e, H[47], H[46])
                            e.igual_const(H[46], 0, H[48])
                            def rango0():
                                _sadd_cp_delta(e, cp, H[43], H[44], g)
                            def rango_nz():
                                # pos = off_range + 2i + range + 2*(cp-ini)
                                _pon(e, H[32], H[52]); e.add_cell(H[52], H[36])
                                e.add_cell(H[52], H[46])
                                # diff = cp - ini -> H53
                                _pon(e, cp, H[53])
                                e.sub_celda(H[53], H[41])
                                _doble(e, H[53], H[54])
                                e.add_cell(H[52], H[53])
                                leer_u16(e, H[52], H[55])
                                e.igual_const(H[55], 0, H[56])
                                def g_nz():
                                    _pon(e, H[55], H[57])
                                    e.clear(H[58])
                                    _sadd_cp_delta(e, H[57], H[43], H[44], g)
                                e.if_zero(H[56], g_nz)
                            e.if_nonzero(H[48], rango0)
                            e.if_zero(H[48], rango_nz)
                            e.set(H[35], 1)
                        e.if_zero(H[42], en_rango)
                    e.if_zero(H[39], revisar)
                    # solo procesar si H35==0
                    # (nota: se rehace la condicion para no pisar H35 dentro)
                    e.add(H[33], 1)
                    e.sub(H[34], 1)

                # bucle externo con guarda H35==0: envolvemos cuerpo_seg en un if
                # reemitiendo con la condicion al principio
                def cuerpo_seg_guardado():
                    e.igual_const(H[35], 0, H[59])
                    def hacer():
                        e.mul_celda(H[33], H[67], H[36])
                        _pon(e, H[28], H[37]); e.add_cell(H[37], H[36])
                        leer_u16(e, H[37], H[38])
                        e.lt(H[38], cp, H[39])
                        def revisar():
                            _pon(e, H[29], H[40]); e.add_cell(H[40], H[36])
                            leer_u16(e, H[40], H[41])
                            e.lt(cp, H[41], H[42])
                            def en_rango():
                                _pon(e, H[31], H[45]); e.add_cell(H[45], H[36])
                                leer_s16(e, H[45], H[43], H[44])
                                _pon(e, H[32], H[47]); e.add_cell(H[47], H[36])
                                leer_u16(e, H[47], H[46])
                                e.igual_const(H[46], 0, H[48])
                                def rango0():
                                    _sadd_cp_delta(e, cp, H[43], H[44], g)
                                def rango_nz():
                                    _pon(e, H[32], H[52]); e.add_cell(H[52], H[36])
                                    e.add_cell(H[52], H[46])
                                    _pon(e, cp, H[53])
                                    e.sub_celda(H[53], H[41])
                                    _doble(e, H[53], H[54])
                                    e.add_cell(H[52], H[53])
                                    leer_u16(e, H[52], H[55])
                                    e.igual_const(H[55], 0, H[56])
                                    def g_nz():
                                        _sadd_cp_delta(e, H[55], H[43], H[44], g)
                                    e.if_zero(H[56], g_nz)
                                e.if_nonzero(H[48], rango0)
                                e.if_zero(H[48], rango_nz)
                                e.set(H[35], 1)
                            e.if_zero(H[42], en_rango)
                        e.if_zero(H[39], revisar)
                    e.if_zero(H[59], hacer)
                    e.add(H[33], 1)
                    e.sub(H[34], 1)
                # usar cuerpo_seg_guardado en lugar del anterior
                e.b.while_(H[34], cuerpo_seg_guardado)
            e.if_zero(H[28], con_seg)
        e.if_zero(H[23], hay_sub)
    # ejecutar con_cmap si flag_cmap==0 (T_CMAP != 0)
    def sin_cmap():
        pass
    e.if_zero(flag_cmap, con_cmap)
    _pon(e, g, gid_out)
    for c in [L['H48'], L['H49']] + H:
        e.clear(c)


def _sadd_cp_delta(e, cp_cell, dm, dn, out):
    """out = (cp + delta) mod 2^16, con cp entero no negativo y delta
    signo/magnitud (dm,dn).  Escribe solo la magnitud en `out` (los cmap
    validos dan un gid en 0..65535)."""
    L = e.L
    H = [L['H%d' % i] for i in range(90, 97)]
    sadd(e, cp_cell, L['ZERO'], dm, dn, H[0], H[1])
    # si negativo: sumar 65536; si >= 65536: restar 65536
    e.igual_const(H[1], 0, H[2])
    def no_neg():
        e.set(H[3], 65536)
        e.lt(H[0], H[3], H[4])
        def menor():
            _pon(e, H[0], out)
        def grande():
            _pon(e, H[0], out)
            e.sub_celda(out, H[3])
        e.if_nonzero(H[4], menor)
        e.if_zero(H[4], grande)
    def neg():
        e.set(H[3], 65536)
        e.lt(H[0], H[3], H[4])
        def chico():
            e.clear(out)
            e.add_cell(out, H[3])
            e.sub_celda(out, H[0])
        def grande():
            e.clear(out)
        e.if_nonzero(H[4], chico)
        e.if_zero(H[4], grande)
    e.if_nonzero(H[2], no_neg)
    e.if_zero(H[2], neg)
    for c in H[:5]:
        e.clear(c)


def _sadd_cp_delta2(e, cp_cell, dm, dn, out):
    """out = (cp + delta) mod 2^16 (forma basica para cmap 4)."""
    L = e.L
    h = lambda n: L['H%d' % n]
    sadd(e, cp_cell, L['ZERO'], dm, dn, h(150), h(151))
    e.igual_const(h(151), 0, h(152))

    def no_neg():
        # si cp+delta < 2^16 se copia; si no, se resta 2^16 una vez
        e.set(h(153), 65536)
        e.lt(h(150), h(153), h(154))
        def menor():
            _pon(e, h(150), out)
        def grande():
            _pon(e, h(150), out)
            e.sub_celda(out, h(153))
        e.if_nonzero(h(154), menor)
        e.if_zero(h(154), grande)

    def neg():
        # 65536 - magnitud (la magnitud es -(cp+delta))
        e.set(h(153), 65536)
        e.lt(h(150), h(153), h(154))
        def chico():
            _pon(e, h(153), out)
            e.sub_celda(out, h(150))
        def grande():
            e.clear(out)
        e.if_nonzero(h(154), chico)
        e.if_zero(h(154), grande)

    e.if_nonzero(h(152), no_neg)
    e.if_zero(h(152), neg)
    for n in range(150, 156):
        e.clear(h(n))


def emitir_cmap4_gid_bf(e, cp, gid_out):
    """out = gid para `cp` segun la mejor subtabla cmap formato 4.

    Prioridad de subtablas: (3,1) puntua 6, (0,x) 4, (3,x) 2; se elige la
    de mayor puntuacion (la primera con ese maximo).  Soporta
    idRangeOffset==0 (idDelta) y glyphIdArray.  Si no hay cmap o no hay
    entrada, gid_out = 0.  Conserva cp; escribe gid_out."""
    L = e.L
    h = lambda n: L['H%d' % n]
    _pon(e, cp, h(48))
    cp = h(48)
    g = h(49)
    e.clear(g)
    e.clear(gid_out)
    e.igual_const(L['T_CMAP'], 0, h(50))

    def con_cmap():
        # numRecords en T_CMAP+2
        _pon(e, L['T_CMAP'], h(53))
        e.add(h(53), 2)
        leer_u16(e, h(53), h(54))
        e.clear(h(55)); e.clear(h(56))          # best_off, best_score
        e.clear(h(57)); _pon(e, h(54), h(58))   # i, restantes
        e.set(h(59), 8)                          # const 8
        e.set(h(68), 2)                          # const 2
        e.set(h(69), 4)                          # const 4

        def rec():
            # posrec = T_CMAP + 4 + 8*i
            _pon(e, L['T_CMAP'], h(60)); e.add(h(60), 4)
            e.mul_celda(h(57), h(59), h(61)); e.add_cell(h(60), h(61))
            leer_u16(e, h(60), h(62))            # platform
            _pon(e, h(60), h(63)); e.add(h(63), 2)
            leer_u16(e, h(63), h(64))            # encoding
            _pon(e, h(60), h(65)); e.add(h(65), 4)
            leer_u32(e, h(65), h(66))            # suboff
            _pon(e, L['T_CMAP'], h(67)); e.add_cell(h(67), h(66))
            leer_u16(e, h(67), h(80))            # format (h80 reutil)
            e.igual_const(h(80), 4, h(81))
            def es4():
                e.clear(h(81))                   # score
                # platform == 3 -> enc==1 ? 6 : 2
                e.igual_const(h(62), 3, h(82))
                def plat3():
                    e.igual_const(h(64), 1, h(83))
                    def e1():
                        e.set(h(81), 6)
                    def otro():
                        e.set(h(81), 2)
                    e.if_nonzero(h(83), e1)
                    e.if_zero(h(83), otro)
                e.if_nonzero(h(82), plat3)
                # platform == 0 -> 4
                e.igual_const(h(62), 0, h(84))
                e.if_nonzero(h(84), lambda: e.set(h(81), 4))
                # score > best_score ?
                e.lt(h(56), h(81), h(85))
                def mejor():
                    _pon(e, h(66), h(55))
                    _pon(e, h(81), h(56))
                e.if_nonzero(h(85), mejor)
            e.if_nonzero(h(81), es4)
            e.add(h(57), 1)
            e.sub(h(58), 1)

        e.b.while_(h(58), rec)
        e.igual_const(h(55), 0, h(86))
        def hay_sub():
            # base = T_CMAP + best_off
            _pon(e, L['T_CMAP'], h(70)); e.add_cell(h(70), h(55))
            _pon(e, h(70), h(71)); e.add(h(71), 6)
            leer_u16(e, h(71), h(72))            # seg_x2
            e.div2(h(72), h(73))                 # seg
            e.igual_const(h(73), 0, h(74))
            def con_seg():
                e.mul_celda(h(73), h(68), h(77))  # 2*seg
                _pon(e, h(70), h(75)); e.add(h(75), 14)  # off_fin
                _pon(e, h(75), h(76)); e.add_cell(h(76), h(77)); e.add(h(76), 2)  # off_ini
                _pon(e, h(76), h(78)); e.add_cell(h(78), h(77))  # off_delta
                _pon(e, h(78), h(79)); e.add_cell(h(79), h(77))  # off_range
                e.clear(h(80)); _pon(e, h(73), h(81))  # seg_i, seg_rem
                e.clear(h(82))                         # found
                def seg_body():
                    e.igual_const(h(82), 0, h(83))
                    def activo():
                        e.mul_celda(h(80), h(68), h(84))  # two_i
                        _pon(e, h(75), h(85)); e.add_cell(h(85), h(84))
                        leer_u16(e, h(85), h(86))         # end
                        e.lt(h(86), cp, h(87))            # end < cp ?
                        def revisar():
                            _pon(e, h(76), h(85)); e.add_cell(h(85), h(84))
                            leer_u16(e, h(85), h(88))     # start
                            e.lt(cp, h(88), h(89))        # cp < start ?
                            def enrango():
                                _pon(e, h(78), h(85)); e.add_cell(h(85), h(84))
                                leer_s16(e, h(85), h(90), h(91))  # delta
                                _pon(e, h(79), h(85)); e.add_cell(h(85), h(84))
                                leer_u16(e, h(85), h(92))     # idRangeOffset
                                e.igual_const(h(92), 0, h(93))
                                def r0():
                                    _sadd_cp_delta2(e, cp, h(90), h(91), g)
                                def relleno():
                                    # pos = off_range + two_i + ro + 2*(cp-start)
                                    _pon(e, h(79), h(94))
                                    e.add_cell(h(94), h(84))
                                    e.add_cell(h(94), h(92))
                                    _pon(e, cp, h(95))
                                    e.sub_celda(h(95), h(88))
                                    _doble(e, h(95), h(96))
                                    e.add_cell(h(94), h(95))
                                    leer_u16(e, h(94), h(97))  # glyph
                                    e.igual_const(h(97), 0, h(98))
                                    def gok():
                                        _sadd_cp_delta2(e, h(97), h(90), h(91), g)
                                    e.if_zero(h(98), gok)
                                e.if_nonzero(h(93), r0)
                                e.if_zero(h(93), relleno)
                                e.set(h(82), 1)
                            e.if_zero(h(89), enrango)
                        e.if_zero(h(87), revisar)
                    e.if_nonzero(h(83), activo)
                    e.add(h(80), 1)
                    e.sub(h(81), 1)
                e.b.while_(h(81), seg_body)
            e.if_zero(h(74), con_seg)
        e.if_zero(h(86), hay_sub)

    e.if_zero(h(50), con_cmap)
    _pon(e, g, gid_out)
    for n in range(48, 99):
        e.clear(h(n))


def emitir_cid_a_gid_bf(e, cid, gid_out):
    """CID -> GID en CFF: identidad si no es CID-keyed o charset predefinido;
    charset formato 0 (lista de SIDs/CIDs) si es CID-keyed."""
    L = e.L
    h = lambda n: L['H%d' % n]
    _pon(e, cid, h(50))
    cid = h(50)
    g = h(51)
    e.clear(g)
    e.clear(gid_out)
    # no CID -> identidad si cid < NUM_GID
    e.igual_const(L['CFF_ROS'], 0, h(52))
    def no_cid():
        e.lt(cid, L['NUM_GID'], h(53))
        def ok():
            _pon(e, cid, g)
        e.if_nonzero(h(53), ok)
    e.if_nonzero(h(52), no_cid)
    def si_cid():
        # charset predefinido <= 2 -> identidad si cid < NUM_GID
        e.set(h(54), 3)
        e.lt(L['CFF_CHARSET_OFF'], h(54), h(55))
        def predef():
            e.lt(cid, L['NUM_GID'], h(56))
            def ok():
                _pon(e, cid, g)
            e.if_nonzero(h(56), ok)
        def real():
            leer_byte(e, L['CFF_CHARSET_OFF'], h(57))
            e.igual_const(h(57), 0, h(58))
            def fmt0():
                # gid=1..NUM_GID-1; pos = off+1 + 2*(gid-1)
                e.clear(h(59))          # gid
                e.set(h(60), 1)         # siguiente gid
                _pon(e, L['CFF_CHARSET_OFF'], h(61)); e.add(h(61), 1)  # pos
                e.set(h(62), 1)         # continuar
                def loop():
                    e.lt(h(60), L['NUM_GID'], h(63))
                    e.if_zero(h(63), lambda: e.clear(h(62)))
                    def it():
                        leer_u16(e, h(61), h(64))
                        e.add(h(61), 2)
                        e.igual_celda(h(64), cid, h(65))
                        def match():
                            _pon(e, h(60), g)
                            e.clear(h(62))
                        e.if_nonzero(h(65), match)
                        e.add(h(60), 1)
                    e.if_nonzero(h(63), it)
                e.b.while_(h(62), loop)
            e.if_nonzero(h(58), fmt0)
        e.if_nonzero(h(55), predef)
        e.if_zero(h(55), real)
    e.if_zero(h(52), si_cid)
    _pon(e, g, gid_out)
    for n in range(50, 66):
        e.clear(h(n))


# ---------------------------------------------------------------------------
# API publica de emision
# ---------------------------------------------------------------------------

def escribir_fuente_en_cinta(b, layout, datos, base=0):
    """Vuelca bytes de una fuente en el buffer del layout con b.set."""
    datos = bytes(datos)
    L = layout
    if base < 0 or base + len(datos) > L['CAP_BUF']:
        raise ValueError('la fuente no cabe en CAP_BUF=%d' % L['CAP_BUF'])
    for i, byte in enumerate(datos):
        b.set(L['BUF'] + base + i, byte)
    return len(datos)


def emitir_fuente_sfnt_bf(b, datos=None, layout=None, *, cap_buf=4096,
                          max_puntos=128, max_pila=48, max_sub=16,
                          escribir_datos=True, parsear=True):
    """Emite en `b` (bfasm.BF) el soporte TrueType/OpenType en BF real.

    - `layout`: si es None se crea con `disposicion_fuentes_bf(...)`.
    - `datos`: bytes de la fuente (sfnt/TTF/OTF/TTC).  Si se da y
      `escribir_datos=True`, se vuelcan en `layout['BUF']` con `b.set`.
      Si es None, se emite solo el parser: los bytes deben estar ya en el
      buffer de la cinta (FontFile2/FontFile3 leidos en tiempo de ejecucion).
    - `parsear=True`: emite el parser BF de sfnt (directorio, head/maxp/hhea,
      loca/glyf, cmap y CFF/OTTO) en tiempo de ejecucion.
    Devuelve el diccionario `layout`."""
    if layout is None:
        layout = disposicion_fuentes_bf(cap_buf=cap_buf, max_puntos=max_puntos,
                                       max_pila=max_pila, max_sub=max_sub)
    if datos is not None and escribir_datos:
        escribir_fuente_en_cinta(b, layout, datos, 0)
    if parsear:
        e = _Ops(b, layout)
        emitir_parsear_sfnt(e)
    return layout


def emitir_fuente_cff_bf(b, datos=None, layout=None, *, cap_buf=4096,
                         max_puntos=128, max_pila=48, max_sub=16, base=0,
                         escribir_datos=True, parsear=True):
    """Emite en `b` el soporte CFF/Type1C suelto (o CFF embebido con `base`).

    Vuelca `datos` en `BUF+base`, inicializa `UPM=1000`, `ES_CFF=1`,
    `CFF_BASE=base` y parsea INDEX/DICT/Top/Private/charset/CharStrings
    (ver `emitir_parsear_cff`).  Devuelve `layout`."""
    if layout is None:
        layout = disposicion_fuentes_bf(cap_buf=cap_buf, max_puntos=max_puntos,
                                       max_pila=max_pila, max_sub=max_sub)
    if datos is not None and escribir_datos:
        escribir_fuente_en_cinta(b, layout, datos, base)
    if parsear:
        e = _Ops(b, layout)
        for nombre in ('T_HEAD', 'T_MAXP', 'T_HHEA', 'T_HMTX', 'T_LOCA',
                       'T_GLYF', 'T_CMAP', 'T_CFF', 'NUM_HM'):
            e.clear(layout[nombre])
        e.set(layout['UPM'], 1000)
        e.set(layout['LOCA_FMT'], 0)
        e.set(layout['ES_CFF'], 1)
        e.set(layout['CFF_BASE'], int(base))
        emitir_parsear_cff(e)
    return layout


def emitir_glyph_bf(b, layout, gid=None, *, gid_cell=None, filas=None,
                    destino=None, rasterizar=True, con_ancho=True,
                    coloca=None):
    """Emite BF para preparar (y rasterizar) el glifo `gid`.

    - `gid` (int) escribe la constante en `layout['GID']`; alternativa
      `gid_cell` con una celda de la cinta.
    - Segun `ES_CFF`: llama al lector glyf TrueType (simple) o al interprete
      Type 2 CFF; deja el contorno en XM/XN/YM/YN + INI_CONT/FIN_CONT, los
      anchos en ANCHO_FUENTE_M/N y ANCHO_MIL (si `con_ancho`).
    - Si `rasterizar`: ejecuta el rasterizador 8x8 y deja las filas en
      FILA0..FILA7 (y en `filas`, base de 8 celdas consecutivas, si se da).
    - `destino`: dict opcional con los argumentos de `glifos.pintar_glifo`
      (fb, ancho, alto, origen_x, origen_y, escala, color, corredor,
      trabajo) para pintar el glifo en el framebuffer de texto.
    Devuelve `layout`."""
    if gid is None and gid_cell is None:
        raise ValueError('se necesita gid o gid_cell')
    L = layout
    e = _Ops(b, L)
    if gid is not None:
        e.set(L['GID'], int(gid))
    else:
        _pon(e, gid_cell, L['GID'])
        e.clear(gid_cell) if False else None
    h150 = L['H150']
    e.igual_const(L['ES_CFF'], 0, h150)  # 1 si TrueType/glyf

    def camino_tt():
        emitir_preparar_glyph_tt(e, L['GID'], coloca)
        if con_ancho:
            emitir_ancho_gid_bf(e, L['GID'], L['CS_ARG'], L['CS_ARG2'])
            _pon(e, L['CS_ARG'], L['ANCHO_FUENTE_M'])
            _pon(e, L['CS_ARG2'], L['ANCHO_FUENTE_N'])
            _convertir_a_mil(e, L['ANCHO_FUENTE_M'], L['ANCHO_FUENTE_N'],
                             L['ANCHO_MIL'])

    def camino_cff():
        emitir_type2_gid(e, L['GID'])
        if con_ancho:
            _convertir_a_mil(e, L['ANCHO_FUENTE_M'], L['ANCHO_FUENTE_N'],
                             L['ANCHO_MIL'])

    e.if_nonzero(h150, camino_tt)
    e.if_zero(h150, camino_cff)
    e.clear(h150)

    if rasterizar:
        emitir_rasterizar_8x8(e)
        if filas is not None:
            for i in range(8):
                tmp = L['H50']
                e.clear(tmp)
                _pon(e, L['FILA%d' % i], L['H51'])
                _pon(e, L['H51'], filas + i)
    if destino is not None:
        d = dict(destino)
        emitir_pintar_glyph_bf(
            b, L, d['fb'], d['ancho'], d['alto'], d['origen_x'],
            d['origen_y'], d['escala'], d['color'], d['corredor'],
            d['trabajo'])
    return L


def emitir_pintar_glyph_bf(b, layout, fb, ancho, alto, origen_x, origen_y,
                           escala, color, corredor, trabajo):
    """Pinta las 8 filas de `layout['FILA0']` en el framebuffer lineal de
    `glifos.py` (fb + y*ancho + x), escaladas `escala` veces y recortadas,
    mediante `glifos.pintar_glifo` (el mismo idioma de framebuffer/texto)."""
    glifos.pintar_glifo(b, fb, ancho, alto, origen_x, origen_y, escala,
                        layout['FILAS'], color, corredor, trabajo)


class PintorGlifoBF:
    """Adaptador a `glifos.pintar_glifo` para el texto vectorial BF.

    Sustituye al `PintorGlifoBF` de `texto.py` (ausente en esta copia):
    `pintar` toma las 8 filas recien rasterizadas en `layout['FILA0']` y las
    escala/pinta en el framebuffer lineal con la misma convencion `SESGO`
    (coordenadas de origen sesgadas +512) de `glifos.pintar_glifo`."""

    def __init__(self, layout):
        self.layout = layout
        self.filas = layout['FILAS']

    def pintar(self, b, fb, ancho, alto, origen_x, origen_y, escala, color,
               corredor, trabajo):
        glifos.pintar_glifo(b, fb, ancho, alto, origen_x, origen_y, escala,
                            self.filas, color, corredor, trabajo)


DISENO_BF_FUENTES = r"""
Diseno exacto de las fuentes vectoriales BF (entrega actual)
============================================================

1. Layout (`disposicion_fuentes_bf`)
-----------------------------------
- Corredor unico `CORREDOR` de indice.py por debajo de todas las matrices;
  matrices invertidas elementos en `B_<ARR>-i` (XM,XN,YM,YN, INI_CONT,
  FIN_CONT, PILA_M,PILA_N, SUB_POS,SUB_END, TT_FLAGS, FILAS_ARR).
- Buffer de bytes `BUF[0..CAP_BUF-1]`; lectura de byte `off` con
  indice.leer_idx usando `idx = CAP_BUF-1-off` y `base = B_BUF`.
- Escalares con nombre (`UPM`, `NUM_GID`, `NUM_HM`, `LOCA_FMT`, `ES_CFF`,
  offsets `T_HEAD..T_CFF`, estado `CFF_*`, `CS_*`, `TT_*`, `ANCHO_*`,
  `FILA0..FILA7` consecutivas) y bancos de temporales `T0..T7`, `COND*`
  (uno por nivel de if anidado), `AUX*`, `IDX_*`, `S*` (signo/magnitud),
  `W0..W47`, `H0..H159`.
- `bfasm.BF` sin mapa: todas las celdas son 64 bits sin signo.

2. Que se genera de verdad en BF
--------------------------------
- `emitir_fuente_sfnt_bf`: parser sfnt (numTables, tags comparados byte a
  byte, offsets u32), head.unitsPerEm/indexToLocFormat, maxp.numGlyphs,
  hhea.numberOfHMetrics; deteccion CFF; llama a `emitir_parsear_cff`.
- `emitir_fuente_cff_bf`: cabecera CFF, INDEX (Name/Top/String/GlobalSubrs/
  CharStrings/LocalSubrs/FDArray), DICT (Top/Private/FontDICT; enteros
  28/29, cortos 32..254, reales 30 saltados), charset (offset guardado),
  Private (defaultWidthX/nominalWidthX/Subrs), bias 107/1131/32768.
- `emitir_glyph_bf`: bifurca ES_CFF; en TrueType llama a
  `emitir_preparar_glyph_tt` + `emitir_ancho_gid_bf` (hmtx); en CFF a
  `emitir_type2_gid` (rmoveto/hmoveto/vmoveto/rlineto/hlineto/vlineto/
  rrcurveto por cuerda/endchar, hstem*/vstem*/hintmask/cntrmask,
  callsubr/callgsubr/return, anchura opcional) + anchura Type 2; convierte
  a milésimas de em (`*1000/UPM`, exacto si UPM=1000) y rasteriza.
- `emitir_rasterizar_8x8`: mascara binaria 8x8 a ppem=8 con linea base en
  fila 6; winding nonzero con productos cruzados signo/magnitud; soporta
  contornos con huecos y coordenadas negativas; salida en FILA0..FILA7,
  compatible con glifos.pintar_glifo / PintorGlifoBF.
- Anchos: `emitir_ancho_simple_bf` (`/FirstChar`,`/Widths`,`/MissingWidth`),
  `emitir_ancho_cid_bf` (`/W` en sus dos formas y `/DW`),
  `emitir_ancho_gid_bf` (hmtx o CFF) y `emitir_cmap4_gid_bf` (cmap 4,
  idRangeOffset 0 o glyphIdArray, prioridad de subtablas) y
  `emitir_cid_a_gid_bf` (charset formato 0).

3. Extensiones previstas (no prosa: puntos de enganche en el codigo)
---------------------------------------------------------------------
- Curvas TrueType: en `_parsear_flags_tt` guardar bit on-curve (bit0) y
  en `_decodificar_eje_tt` insertar puntos medios entre controles
  consecutivos; o pre-subdividir cuadraticas (4-8 tramos) en el emisor.
- Type 2 curvas: sustituir `_t2_accion_curva_cuerda` por el lector de 6
  argumentos y la sustitucion de De Casteljau en 4 tramos con sadd/smul
  (los operadores 24..27/30/31 usan la misma pila `STK`).
- Antialias: cambiar `emitir_rasterizar_8x8` por 4 subfilas y cobertura
  horizontal analitica (16 niveles) o 4x4 muestras -> nibbles por pixel en
  `Mascara.celdas_64('nibbles')`; el puente a framebuffer pasaria a mezcla
  `dst = (dst*(16-a)+rgb*a)>>4` con cargas RGB empaquetadas.
- Cache: 256 ranuras de 64x64 a 4 bits = 256 celdas/ranura; clave entera
  `(id_fuente,gid,ppem16,qx,qy)` y hash directo; `EmisorMascaraBF` ya
  define `clave_bf`/`preparar`/`escribir_mascara_bf` como oraculo.
- Rendimiento: `bf2c.py` reconoce las secuencias de indice.py y las baja a
  O(1); la multiplicacion por 256 en BF puro es unaria (`mul256`) y se
  puede sustituir por desplazamientos de bytes o tablas de 256 entradas.
  El rango de coordenadas actual usa comparaciones unarias de b.lt; un
  comparador binario de 16/32 bits fijo haria independiente el coste de la
  magnitud de las coordenadas.
- CFF CID: FDSelect formato 3 y varios Font DICT; CFF2; seac; FontMatrix
  por FD (normalizar puntos al leer).
"""





import math

from bfasm import BF
import cobertura as co
import fuentes_ttf as ftt
import fuentes_type1_bf as ftb

RANURAS_CACHE = 256
MAX_GLIFO = 64
PALABRAS_POR_FILA = 4
BIAS_CACHE = 64
MASK64 = (1 << 64) - 1
SESGO_PAGINA = BIAS_CACHE

OP_M = 1
OP_L = 2
OP_Q = 3
OP_C = 4
OP_Z = 5
ESCALA_CONTORNO = 256.0




def _menor_const(b, a, k, out, t, u, tmp, scr, kcell):
    """out = 1 si ``a < k`` (k constante); limpia temporales y ``kcell``.

    ``bfasm.BF.lt`` compara dos celdas, no una celda con un entero; este
    envoltorio materializa ``k`` en ``kcell`` y deja sus temporales a cero.
    """
    for c in (t, u, tmp, scr, kcell):
        b.clear(c)
    ftb._poner(b, kcell, int(k) & MASK64)
    b.lt(a, kcell, out, t, u, tmp, scratch=scr)


# ---------------------------------------------------------------------------
# 0. Contornos y aplanado
# ---------------------------------------------------------------------------

def contorno_normalizado(contorno):
    """Normaliza contornos a comandos ``M/L/Q/C/Z``.

    Acepta listas de comandos en mayúsculas (modelo ``fuentes_ttf``) o
    minúsculas ``m/l/c/h`` (modelo ``fuentes_type1``); ``h`` se convierte en
    ``Z``.  Una lista de contornos (lista de listas) se concatena.
    """
    out = []
    if not contorno:
        return out
    if isinstance(contorno[0], list):
        for c in contorno:
            out.extend(contorno_normalizado(c))
        return out
    for cmd in contorno:
        if not cmd:
            continue
        op = cmd[0]
        if op in ('m', 'M'):
            out.append(('M', float(cmd[1]), float(cmd[2])))
        elif op in ('l', 'L'):
            out.append(('L', float(cmd[1]), float(cmd[2])))
        elif op in ('q', 'Q'):
            out.append(('Q', float(cmd[1]), float(cmd[2]),
                        float(cmd[3]), float(cmd[4])))
        elif op in ('c', 'C'):
            out.append(('C', float(cmd[1]), float(cmd[2]),
                        float(cmd[3]), float(cmd[4]),
                        float(cmd[5]), float(cmd[6])))
        elif op in ('z', 'Z', 'h', 'H'):
            if not out or out[-1][0] != 'Z':
                out.append(('Z',))
    return out


def contorno_de_fuente(fuente, codigo=None, gid=None):
    """Extrae un contorno normalizado de una fuente de los modelos Python."""
    if isinstance(fuente, (list, tuple)):
        if not fuente or isinstance(fuente[0], tuple):
            return contorno_normalizado(fuente)
    if fuente is None:
        return []
    if hasattr(fuente, 'contorno_gid') and (gid is not None or codigo is not None):
        try:
            return contorno_normalizado(fuente.contorno_gid(
                gid if gid is not None else codigo))
        except Exception:
            pass
    if codigo is not None and hasattr(fuente, 'gid_de_codigo'):
        try:
            g = fuente.gid_de_codigo(codigo)
            return contorno_normalizado(fuente.contorno_gid(g))
        except Exception:
            pass
    if codigo is not None and hasattr(fuente, 'glifo'):
        g = fuente.glifo(codigo)
        if g is not None:
            if hasattr(g, 'contornos'):
                return contorno_normalizado(g.contornos)
            if getattr(g, 'pintadas', None):
                cs = []
                for pt in g.pintadas:
                    cs.extend(pt.contornos)
                return contorno_normalizado(cs)
            if isinstance(g, list):
                return contorno_normalizado(g)
    if hasattr(fuente, 'contorno_gid'):
        try:
            return contorno_normalizado(fuente.contorno_gid(
                gid if gid is not None else (codigo or 0)))
        except Exception:
            pass
    return []


def aplanar_contorno(contorno, unidades_em=1000.0, ppem=16.0, ppem_y=None,
                     subx=0.0, suby=0.0, matriz=None, tolerancia=0.2):
    """Aplana un contorno a polígonos en píxeles (float).

    Con ``matriz`` (6 componentes, ``u=A*x+C*y+E, v=B*x+D*y+F``) se usa
    directamente; si no, ``u=subx+x*ppem/em`` y
    ``v=suby-y*ppem_y/em`` (Y de glifo arriba → Y de pantalla abajo).  El
    aplanado adaptativo de cuadráticas/cúbicas es el de ``fuentes_ttf``.
    """
    cont = contorno_normalizado(contorno)
    if not cont:
        return []
    if matriz is not None:
        if len(matriz) != 6:
            raise ValueError('matriz debe tener 6 componentes')
        A, B, C, D, E, F = (float(v) for v in matriz)
    else:
        px = float(ppem) / float(unidades_em or 1000.0)
        py = float(ppem if ppem_y is None else ppem_y) / float(
            unidades_em or 1000.0)
        A, B, C, D, E, F = px, 0.0, 0.0, -py, float(subx), float(suby)
    cont_px = ftt.transformar_contorno(cont, A, B, C, D, E, F)
    return ftt.contorno_a_poligonos(cont_px, tolerancia=tolerancia)


def bbox_poligonos(poligonos):
    """Caja ``(xmin, ymin, xmax, ymax)`` de polígonos en píxeles."""
    xs = [x for p in poligonos for x, _ in p]
    ys = [y for p in poligonos for _, y in p]
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


# ---------------------------------------------------------------------------
# 1. Contornos estáticos en la cinta
# ---------------------------------------------------------------------------

def contorno_a_celdas(contorno, escala=ESCALA_CONTORNO):
    """Codifica comandos en celdas uint64 de 4 celdas por comando.

    ``M/L`` → ``(op, x, y, 0)``; ``Q`` → ``(OP_Q, cx, cy, 0)`` seguido de
    ``(OP_L, x, y, 0)``; ``C`` → dos ``OP_C`` (control 1 y 2) y un ``OP_L``
    final; ``Z`` → ``(OP_Z, 0, 0, 0)``.  Coordenadas en Q8.8 con signo
    (250 = 1.0) convertidas a uint64.
    """
    celdas = []

    def q(v):
        return int(round(float(v) * escala)) & MASK64

    for cmd in contorno_normalizado(contorno):
        op = cmd[0]
        if op == 'M':
            celdas.extend([OP_M, q(cmd[1]), q(cmd[2]), 0])
        elif op == 'L':
            celdas.extend([OP_L, q(cmd[1]), q(cmd[2]), 0])
        elif op == 'Q':
            celdas.extend([OP_Q, q(cmd[1]), q(cmd[2]), 0])
            celdas.extend([OP_L, q(cmd[3]), q(cmd[4]), 0])
        elif op == 'C':
            celdas.extend([OP_C, q(cmd[1]), q(cmd[2]), 0])
            celdas.extend([OP_C, q(cmd[3]), q(cmd[4]), 0])
            celdas.extend([OP_L, q(cmd[5]), q(cmd[6]), 0])
        elif op == 'Z':
            celdas.extend([OP_Z, 0, 0, 0])
    return celdas


def emitir_contorno_bf(b, base, contorno, escala=ESCALA_CONTORNO):
    """Escribe un contorno estático en la cinta desde ``base``.

    Layout: ``base+0`` celdas de comando, ``base+1`` comandos, ``base+2``
    escala (256 = Q8.8), ``base+3`` reservado y ``base+4...`` las celdas de
    ``contorno_a_celdas``.  Devuelve ``{'base','fin','celdas','n_comandos',
    'escala'}``.
    """
    ftb._comprobar_bf(b)
    ftb._dir_ok(base)
    celdas = contorno_a_celdas(contorno, escala)
    for i, v in enumerate([len(celdas),
                           sum(1 for c in contorno_normalizado(contorno)),
                           int(escala) & MASK64, 0] + list(celdas)):
        b.set(base + i, int(v) & MASK64)
    return {'base': base, 'fin': base + 4 + len(celdas), 'celdas': celdas,
            'n_comandos': sum(1 for c in contorno_normalizado(contorno)),
            'escala': escala}


def emitir_fuente_contornos_bf(b, fuente, base, codigos=None, to_unicode=None):
    """Tabla BF de contornos y anchos de una fuente embebida.

    Escribe: ``widths`` (256 celdas por código), ``offsets`` y ``lens`` (256
    entradas para ``codigos``), ``codigos_tabla`` (256), ``contornos`` (blob
    de celdas Q8.8 deduplicado) y opcionalmente la tabla ToUnicode (mismo
    formato que ``fuentes_type1_bf.emitir_cmap_bf``).  ``codigos`` por
    defecto es 0..255.  Acepta ``FuenteSfnt``/``FuenteCFF`` (por
    ``gid_de_codigo``/``contorno_gid``), ``FuentePDF`` de ``fuentes_type1``
    (``glifo(codigo)``) o listas de contornos ya normalizados.
    """
    ftb._comprobar_bf(b)
    ftb._dir_ok(base)
    if codigos is None:
        codigos = list(range(256))
    codigos = [int(c) for c in codigos][:256]
    p = base
    widths = p
    anchos = []
    for c in range(256):
        try:
            w = fuente.ancho(c)
            w = int(round(float(w))) if isinstance(w, (int, float)) else 0
        except Exception:
            w = 0
        anchos.append(w & MASK64)
    ftb._poner_tabla(b, p, anchos)
    p += 256
    offs = []
    lens = []
    vistos = {}
    blob = []
    for i in range(256):
        if i >= len(codigos):
            offs.append(0); lens.append(0)
            continue
        celdas = contorno_a_celdas(contorno_de_fuente(fuente, codigo=codigos[i],
                                                      gid=codigos[i]))
        clave = tuple(celdas)
        off = vistos.get(clave)
        if off is None:
            off = len(blob)
            vistos[clave] = off
            blob.extend(celdas)
        offs.append(off); lens.append(len(celdas))
    offsets = p
    ftb._poner_tabla(b, p, offs); p += 256
    lens_base = p
    ftb._poner_tabla(b, p, lens); p += 256
    cods_base = p
    ftb._poner_tabla(b, p, [c & MASK64 for c in codigos] +
                     [0] * (256 - len(codigos)))
    p += 256
    conts_base = p
    ftb._poner_tabla(b, p, blob); p += len(blob)
    tu_cfg = None
    if to_unicode is not None:
        try:
            cfg = ftb._cfg_cmap(to_unicode, tipo='tounicode',
                                max_entradas=ftb.MAX_ENTRADAS_TABLA)
            cfg = ftb._emitir_tablas_cmap_bf(b, cfg, p)
            tu_cfg = cfg
            p = cfg['fin']
        except Exception:
            tu_cfg = None
    work = p + 16
    ftb._dir_ok(work)
    return {'tipo': 'contornos', 'fuente': fuente, 'base': base, 'fin': p,
            'widths': widths, 'offsets': offsets, 'lens': lens_base,
            'codigos_tabla': cods_base, 'contornos': conts_base,
            'n_codigos': len(codigos), 'blob_total': len(blob),
            'to_unicode_cfg': tu_cfg, 'work': work}


# ---------------------------------------------------------------------------
# 2. Rasterizado BF con cobertura 4/8 bits
# ---------------------------------------------------------------------------

def _convertir_cov_bf(b, L, buf, n, modo):
    """Convierte in-place `n` celdas de cobertura 0..16 en BF."""
    T0 = L.c('T0'); T1 = L.c('T1'); T2 = L.c('T2'); T3 = L.c('T3')
    T4 = L.c('T4'); T5 = L.c('T5'); T6 = L.c('T6'); T7 = L.c('T7')
    T8 = L.c('T8'); T9 = L.c('T9')
    for c in (T0, T1, T2, T3, T4, T5, T6, T7, T8, T9):
        b.clear(c)
    cont = T0
    idx = T1
    val = T2
    aux = T3
    cond = T4
    tmp = T5
    b.set(cont, int(n))
    b.clear(idx)

    def paso():
        co.idx_get(b, L, buf, idx, val)
        if modo == '4bits':
            ftb._es_igual_const(b, val, 16, cond, tmp)
            def sat():
                b.set(val, 15)
            b.if_(cond, sat)
        elif modo == 'binario':
            _menor_const(b, val, 8, cond, aux, T6, tmp, T7, T8)
            b.set(aux, 255)
            b.if_(cond, lambda: b.clear(aux))
            ftb._copia(b, val, aux, tmp)
        else:  # gris
            ftb._es_igual_const(b, val, 16, cond, tmp)
            def lleno():
                b.set(val, 255)
            b.if_(cond, lleno)
            ftb._es_igual_const(b, val, 255, cond, tmp)
            b.not_(cond, T9, tmp)
            def normal():
                ftb._copia(b, aux, val, tmp)  # aux = val
                b.clear(val)
                b.while_(aux, lambda: (b.sub(aux, 1),
                                       ftb._suma_const(b, val, 16)))
            b.if_(T9, normal)
        co.idx_set(b, L, buf, idx, val)
        b.add(idx, 1)
        b.sub(cont, 1)

    b.while_(cont, paso)


def emitir_rasterizar_poligonos_bf(b, poligonos, ancho, alto, *,
                                   modo='4bits', regla='nonzero', base=100,
                                   origen_x=0, origen_y=0, max_aristas=None):
    """Emite relleno BF real (``cobertura.emitir_relleno``) y convierte.

    ``poligonos`` son listas de vértices en píxeles (float) relativas a
    ``(origen_x, origen_y)`` = esquina superior izquierda de la máscara; se
    cuantizan a Q4.4 y se pasan a ``cobertura.Lienzo`` de ``ancho x alto``.
    El buffer ``cov`` del lienzo queda convertido in-place según ``modo``
    (ver docstring del módulo).  Devuelve ``(L, desc)`` con ``desc['salida']
    == L.cov``.
    """
    if modo not in ('4bits', 'gris', 'binario'):
        raise ValueError("modo debe ser '4bits', 'gris' o 'binario'")
    if regla not in ('nonzero', 'evenodd'):
        raise ValueError("regla debe ser 'nonzero' o 'evenodd'")
    ancho = int(ancho); alto = int(alto)
    if ancho <= 0 or alto <= 0:
        raise ValueError('ancho y alto deben ser positivos')
    polis = []
    for poly in poligonos:
        q = [(int(round((float(x) - origen_x) * 16.0)),
              int(round((float(y) - origen_y) * 16.0))) for x, y in poly]
        if len(q) >= 2:
            polis.append(q)
    aristas = sum(len(p) for p in polis)
    if max_aristas is None:
        max_aristas = max(4, aristas)
    if aristas > max_aristas:
        raise ValueError('más aristas (%d) que max_aristas (%d)'
                         % (aristas, max_aristas))
    L = co.Lienzo(ancho, alto, base=base, origen_x=0, origen_y=0,
                  max_aristas=max_aristas, con_cov=True, con_fb=False)
    co.emitir_relleno(b, L, polis, regla=regla)
    _convertir_cov_bf(b, L, L.cov, ancho * alto, modo)
    return L, {'lienzo': L, 'salida': L.cov, 'ancho': ancho, 'alto': alto,
               'modo': modo, 'regla': regla, 'max_aristas': max_aristas,
               'poligonos_q44': polis}


def emitir_rasterizar_contorno_bf(b, contorno, *, ppem=16.0, ppem_y=None,
                                  subx=0.0, suby=0.0, matriz=None,
                                  modo='4bits', regla='nonzero', base=100,
                                  tolerancia=0.2, unidades_em=1000.0,
                                  origen_x=None, origen_y=None,
                                  max_aristas=None):
    """Aplana un contorno y emite su relleno BF con cobertura 4/8 bits.

    Con ``origen_x``/``origen_y`` None se usa la esquina entera de la caja
    envolvente (``floor``); si se pasan, se usan tal cual (en píxeles).
    Devuelve el diccionario de ``emitir_rasterizar_poligonos_bf`` más
    ``izquierda``, ``arriba``, ``bbox_px`` y ``poligonos`` (en píxeles); si
    el contorno está vacío devuelve ``salida=None`` y ``lienzo=None``.
    """
    polis = aplanar_contorno(contorno, unidades_em=unidades_em, ppem=ppem,
                             ppem_y=ppem_y, subx=subx, suby=suby,
                             matriz=matriz, tolerancia=tolerancia)
    if not polis:
        return {'lienzo': None, 'salida': None, 'ancho': 0, 'alto': 0,
                'izquierda': 0, 'arriba': 0, 'modo': modo, 'poligonos': [],
                'bbox_px': None}
    bb = bbox_poligonos(polis)
    x0 = int(math.floor(bb[0])) if origen_x is None else int(origen_x)
    y0 = int(math.floor(bb[1])) if origen_y is None else int(origen_y)
    x1 = int(math.ceil(bb[2]))
    y1 = int(math.ceil(bb[3]))
    ancho = max(0, x1 - x0)
    alto = max(0, y1 - y0)
    if ancho <= 0 or alto <= 0:
        return {'lienzo': None, 'salida': None, 'ancho': ancho, 'alto': alto,
                'izquierda': x0, 'arriba': y0, 'modo': modo,
                'poligonos': polis, 'bbox_px': bb}
    L, desc = emitir_rasterizar_poligonos_bf(
        b, polis, ancho, alto, modo=modo, regla=regla, base=base,
        origen_x=x0, origen_y=y0, max_aristas=max_aristas)
    desc.update({'izquierda': x0, 'arriba': y0, 'bbox_px': bb,
                 'poligonos': polis})
    return desc


def emitir_cobertura_a_gris_bf(b, cov_base, n, salida=None, work=100000):
    """Copia ``n`` celdas cov 0..16 a gris 0..255 con pasillo canónico."""
    ftb._comprobar_bf(b)
    ftb._dir_ok(cov_base, work)
    if cov_base < work + 128:
        raise ValueError('cov_base debe superar work+128')
    if salida is None:
        salida = cov_base
    R = work; tmp = work + 8; idx = work + 9; val = work + 10
    cont = work + 11; aux = work + 12; cond = work + 13; tmp2 = work + 14
    otro = work + 15
    for c in (R, tmp, idx, val, cont, aux, cond, tmp2, otro):
        b.clear(c)
    b.set(cont, int(n)); b.clear(idx)

    def paso():
        ftb._leer(b, cov_base, idx, val, R, tmp)
        ftb._es_igual_const(b, val, 16, cond, tmp2)
        b.if_(cond, lambda: b.clear(val) or b.set(val, 255))
        # si no era 16 (val 0..15): val *= 16
        ftb._es_igual_const(b, val, 255, tmp2, otro)
        b.not_(tmp2, cond, otro)
        def normal():
            ftb._copia(b, aux, val, otro)
            b.clear(val)
            b.while_(aux, lambda: (b.sub(aux, 1),
                                   ftb._suma_const(b, val, 16)))
        b.if_(cond, normal)
        ftb._escribir(b, salida, idx, val, R, tmp)
        b.add(idx, 1)
        b.sub(cont, 1)

    b.while_(cont, paso)
    return {'salida': salida, 'n': int(n), 'work': work}


def emitir_cobertura_a_binario_bf(b, cov_base, n, umbral=8, salida=None,
                                  work=100000):
    """Umbraliza cobertura 0..16 a 0/255 en BF (``val >= umbral``)."""
    ftb._comprobar_bf(b)
    ftb._dir_ok(cov_base, work)
    if cov_base < work + 128:
        raise ValueError('cov_base debe superar work+128')
    if salida is None:
        salida = cov_base
    R = work; tmp = work + 8; idx = work + 9; val = work + 10
    cont = work + 11; t = work + 12; u = work + 13; cond = work + 14
    tmp2 = work + 15; aux = work + 16
    for c in (R, tmp, idx, val, cont, t, u, cond, tmp2, aux):
        b.clear(c)
    b.set(cont, int(n)); b.clear(idx)

    def paso():
        ftb._leer(b, cov_base, idx, val, R, tmp)
        _menor_const(b, val, int(umbral), cond, t, u, tmp2, R, aux)
        b.set(aux, 255)
        b.if_(cond, lambda: b.clear(aux))
        ftb._escribir(b, salida, idx, aux, R, tmp)
        b.add(idx, 1)
        b.sub(cont, 1)

    b.while_(cont, paso)
    return {'salida': salida, 'n': int(n), 'umbral': int(umbral),
            'work': work}


def emitir_empaquetar_nibbles_bf(b, cov_base, salida, ancho, alto,
                                 palabras_por_fila=None, work=100000):
    """Empaqueta cov 0..15 (celdas) en palabras uint64 de 16 nibbles.

    Recorre ``alto`` filas y ``nwords`` palabras; cada palabra recoge hasta
    16 píxeles (los que queden dentro de ``ancho``) en bits
    ``4*(x%16)``.  Las celdas fuera de ``ancho`` quedan a cero.
    ``cov_base`` y ``salida`` deben superar ``work+128``.
    """
    ftb._comprobar_bf(b)
    nwords = ((ancho + 15) // 16 if palabras_por_fila is None
              else int(palabras_por_fila))
    if nwords < 1:
        raise ValueError('palabras_por_fila debe ser positivo')
    if cov_base < work + 128:
        raise ValueError('cov_base debe superar work+128')
    ftb._dir_ok(salida, work)
    R = work; tmp = work + 8; idx = work + 9; val = work + 10
    cond = work + 11; t = work + 12; u = work + 13; tmp2 = work + 14
    tmp3 = work + 15; fila = work + 16; widx = work + 17; pword = work + 18
    peso = work + 19; dentro = work + 20; cont = work + 21; col = work + 22
    rest = work + 23; prod = work + 24; off = work + 25
    nibrest = work + 26; palrest = work + 27
    for c in (R, tmp, idx, val, cond, t, u, tmp2, tmp3, fila, widx, pword,
              peso, dentro, cont, col, rest, prod, off, nibrest, palrest):
        b.clear(c)
    b.clear(fila)
    b.clear(widx)
    b.clear(col)
    b.clear(idx)
    b.set(rest, int(alto))

    def paso_fila():
        b.clear(widx)
        b.clear(col)
        b.clear(pword)
        b.clear(peso)
        b.clear(dentro)
        b.set(peso, 1)
        b.clear(cont)
        # pword/off se acumulan por palabra dentro del bucle de 16 píxeles.
        # Recorremos exactamente nwords*16 posiciones; col controla si se
        # lee cobertura y se rellena `peso <<= 4`.
        b.set(cont, 0)
        b.clear(pword)
        b.clear(peso)
        b.clear(dentro)
        b.set(peso, 1)
        b.clear(off)

        def paso_palabra():
            b.clear(pword)
            b.clear(peso)
            b.clear(dentro)
            b.set(peso, 1)
            b.set(nibrest, 16)

            def paso_nibble():
                # si col < ancho: leer cov[idx] y sat a 15, sumar val*peso
                _menor_const(b, col, int(ancho), cond, t, u, tmp2, R, tmp3)
                def leer():
                    ftb._leer(b, cov_base, idx, val, R, tmp)
                    ftb._es_igual_const(b, val, 16, tmp2, tmp3)
                    b.if_(tmp2, lambda: b.clear(val) or b.set(val, 15))
                    # pword += peso * val (bucle val veces sumando peso)
                    # peso puede ser grande: _suma copia peso (valor grande);
                    # en BF puro es costoso pero correcto.
                    b.clear(tmp2)
                    b.copy(val, tmp2, t)
                    def sumar():
                        b.sub(tmp2, 1)
                        b.clear(t)
                        b.copy(peso, t, tmp3)
                        ftb._suma(b, pword, t, tmp3)
                    b.while_(tmp2, sumar)
                    b.add(idx, 1)
                    b.add(col, 1)
                    # peso *= 16 (sumar peso 16 veces); sólo hace falta
                    # mientras queden píxeles dentro de `ancho`.
                    b.clear(u)
                    b.clear(tmp2)
                    for _ in range(16):
                        ftb._suma(b, u, peso, tmp2)
                    ftb._copia(b, peso, u, tmp2)
                b.if_(cond, leer)
                b.add(dentro, 1)
                b.sub(nibrest, 1)

            b.while_(nibrest, paso_nibble)
            # salida[fila*nwords + widx] = pword
            ftb._copia(b, off, fila, tmp)
            b.clear(prod)
            b.clear(tmp2)
            b.clear(t)
            b.copy(off, t, tmp2)
            def mult():
                b.sub(t, 1)
                ftb._suma_const(b, prod, nwords)
            b.while_(t, mult)
            ftb._suma(b, prod, widx, tmp)
            # escritura de pword puede ser costosa si es uint64 grande
            ftb._escribir(b, salida, prod, pword, R, tmp)
            b.add(widx, 1)

        # nwords está fijo por emisión: contador propio (no usar celdas
        # que _menor_const/_suma usen como temporales).
        b.clear(palrest)
        b.set(palrest, nwords)
        def rep_palabra():
            paso_palabra()
            b.sub(palrest, 1)
        b.while_(palrest, rep_palabra)
        b.add(fila, 1)
        b.sub(rest, 1)

    b.while_(rest, paso_fila)
    return {'salida': salida, 'palabras_por_fila': nwords, 'alto': int(alto),
            'ancho': int(ancho), 'celdas': int(alto) * nwords, 'work': work}


# ---------------------------------------------------------------------------
# 3. Caché BF de glifos
# ---------------------------------------------------------------------------

def descriptor_cache(fuente, gid, ppem, subx=0.0, suby=0.0, modo='4bits',
                     muestras=4, clave=None):
    """Prepara metadatos y celdas uint64 de un glifo para la caché BF.

    Usa ``fuentes_ttf.EmisorMascaraBF.preparar`` (rasteriza con el modelo
    Python cuantizado a ppem 1/16 px y subpíxel 1/4 px) y devuelve ``clave``
    entera (FNV-1a de la clave compacta si no se pasa), ``ancho``, ``alto``,
    ``izquierda``, ``arriba``, ``celdas`` (palabras empaquetadas en nibbles),
    ``palabras_por_fila``, ``modo`` y ``descripcion`` original.
    """
    em = ftt.EmisorMascaraBF(modo=modo, muestras=muestras)
    desc = em.preparar(fuente, gid, ppem, subx, suby)
    if clave is None:
        k = desc.get('clave')
        h = 2166136261
        for v in (k if isinstance(k, (tuple, list)) else (k or gid,)):
            h = ((h ^ (int(v) & 0xFFFFFFFF)) * 16777619) & 0x7FFFFFFF
        clave = h
    return {'clave': int(clave), 'ancho': int(desc['ancho']),
            'alto': int(desc['alto']), 'izquierda': int(desc['izquierda']),
            'arriba': int(desc['arriba']), 'celdas': list(desc['celdas']),
            'palabras_por_fila': int(desc['palabras_por_fila']),
            'modo': desc['modo'], 'descripcion': desc}


_METADATOS = ('claves', 'validos', 'anchos', 'altos', 'izq', 'arr')


class _Trabajo:
    """Celdas de trabajo junto al corredor R=work (8 de pasillo + escalares)."""

    NOMBRES = (
        'slot', 'rem', 'q', 'flag', 'flag2', 'flag3', 'tmp', 'tmp2', 'tmp3',
        'tmp4', 'tmp5', 't', 'u', 'v', 'w', 'x', 'y', 'idx', 'base', 'val',
        'acc', 'dst', 'src', 'ch', 'prod', 'off', 'row', 'col', 'word',
        'nib', 'a', 'cnt', 'rowbase', 'wordbase', 'pix', 'coef', 'resid',
        'k', 'cont', 'cont2', 'aux', 'aux2', 'aux3', 'x0', 'y0', 'widx',
        'nibw', 'maskidx', 'yabs', 'xabs', 'resto', 'words', 'qu', 're',
        'palo', 'pags', 'vis',
    )

    def __init__(self, work):
        self.work = int(work)
        self.R = self.work
        self.dirs = {}
        p = self.work + 8
        for n in self.NOMBRES:
            self.dirs[n] = p
            p += 1
        # Zona aislada para el pasillo dinámico de inflate.escribir_dinamico
        # (fb_arena=True): 8 celdas de guarda antes y 8 después.
        p += 8
        self.dirs['ar_idx'] = p
        self.dirs['ar_val'] = p + 1
        self.dirs['ar_tmp'] = p + 2
        p += 10
        self.tam = p - self.work

    def __getitem__(self, k):
        return self.dirs[k]


class MarcoCacheBF:
    """Direcciones de la caché BF de glifos (ver ``crear_cache_bf``)."""

    def __init__(self, base, work, ranuras, maximo, palabras_por_fila):
        self.base = int(base)
        self.work = int(work)
        self.ranuras = int(ranuras)
        self.maximo = int(maximo)
        self.palabras_por_fila = int(palabras_por_fila)
        p = self.base
        self.dirs = {}
        for nombre in _METADATOS:
            self.dirs[nombre] = p
            p += self.ranuras
        self.mascaras = p
        self.estrato = self.maximo * self.palabras_por_fila
        p += self.ranuras * self.estrato
        self.fin = p
        self._W = None

    def W(self):
        if self._W is None:
            self._W = _Trabajo(self.work)
        return self._W

    def __getitem__(self, k):
        if k in self.dirs:
            return self.dirs[k]
        if k == 'mascaras':
            return self.mascaras
        raise KeyError(k)


def crear_cache_bf(b, base, work=None, ranuras=RANURAS_CACHE,
                   maximo=MAX_GLIFO, palabras_por_fila=PALABRAS_POR_FILA):
    """Reserva la caché BF de glifos y devuelve su ``MarcoCacheBF``.

    No emite código: el llamador usa ``emitir_cache_iniciar_bf`` una vez y
    después guarda/busca/blitea.  ``work`` (corredor, escalares y zona aislada del pasillo dinámico)
    debe quedar por debajo de ``base``; por defecto ``base-128``.
    """
    ftb._comprobar_bf(b)
    if work is None:
        work = int(base) - 128
    ftb._dir_ok(work)
    if ranuras < 1 or maximo < 1 or palabras_por_fila < 1:
        raise ValueError('parámetros de caché inválidos')
    if work + _Trabajo(work).tam > int(base):
        raise ValueError('work no cabe antes de base')
    return MarcoCacheBF(base, work, ranuras, maximo, palabras_por_fila)


def emitir_cache_iniciar_bf(b, marco):
    """Pone a cero los indicadores ``validos`` de todas las ranuras."""
    ftb._comprobar_bf(b)
    for i in range(marco.ranuras):
        b.clear(marco['validos'] + i)
    return marco


def _limpiar(b, W):
    for k in range(8):
        b.clear(W.work + k)
    for n in W.NOMBRES:
        b.clear(W[n])


def _valor_a_celda(b, W, valor, dst):
    """dst = valor (entero o celda); conserva valor; dst no puede ser valor."""
    b.clear(dst)
    if isinstance(valor, int):
        ftb._poner(b, dst, int(valor) & MASK64)
    else:
        ftb._copia(b, dst, valor, W['tmp'])


def _mod_ranuras(b, marco, W, clave, slot_out):
    """slot_out = clave % ranuras; conserva clave (entero o celda)."""
    _limpiar(b, W)
    if isinstance(clave, int):
        ftb._poner(b, slot_out, int(clave) & MASK64)
    else:
        ftb._copia(b, slot_out, clave, W['tmp'])
    # flag_ge en W['t']: 1 si slot >= ranuras
    def marcar_ge():
        _menor_const(b, slot_out, int(marco.ranuras), W['flag'],
                     W['t'], W['u'], W['tmp'], W['tmp2'], W['palo'])
        b.clear(W['t'])
        b.set(W['t'], 1)
        b.if_(W['flag'], lambda: b.clear(W['t']))
    marcar_ge()

    def paso():
        ftb._resta_const(b, slot_out, int(marco.ranuras))
        marcar_ge()
    b.while_(W['t'], paso)


def emitir_cache_buscar_bf(b, marco, clave, slot_out, hit_out, work=None):
    """Busca ``clave``: ``slot_out = clave % ranuras`` y ``hit_out`` 0/1.

    ``clave`` es un entero o una celda y se conserva.  ``slot_out`` y
    ``hit_out`` deben ser celdas distintas entre sí y de ``clave``.
    """
    ftb._comprobar_bf(b)
    ftb._dir_ok(slot_out, hit_out)
    if slot_out == hit_out or slot_out == clave or hit_out == clave:
        raise ValueError('slot_out/hit_out/clave deben ser celdas distintas')
    W = marco.W()
    _mod_ranuras(b, marco, W, clave, W['slot'])
    b.clear(W['tmp'])
    ftb._copia(b, slot_out, W['slot'], W['tmp'])
    b.clear(W['tmp'])
    ftb._leer(b, marco['validos'], W['slot'], W['flag'], W.work, W['tmp'])
    b.clear(hit_out)

    def si_valido():
        b.clear(W['tmp'])
        ftb._leer(b, marco['claves'], W['slot'], W['ch'], W.work, W['tmp'])
        ftb._copia(b, W['q'], W['ch'], W['tmp'])
        if isinstance(clave, int):
            ftb._resta_const(b, W['q'], int(clave) & MASK64)
        else:
            ftb._resta(b, W['q'], clave, W['tmp'])
        b.set(hit_out, 1)
        b.if_(W['q'], lambda: b.clear(hit_out))
    b.if_(W['flag'], si_valido)
    return {'slot': slot_out, 'hit': hit_out, 'marco': marco}


def emitir_cache_guardar_bf(b, marco, clave, ancho, alto, izquierda, arriba,
                            celdas=None, work=None, celdas_base=None):
    """Inserta/sobrescribe una ranura en la caché BF.

    ``clave``/``ancho``/``alto`` pueden ser enteros o celdas.  ``izquierda``
    y ``arriba`` enteros se sesgan con ``BIAS_CACHE`` (si son celdas se
    guardan tal cual, ya sesgadas).  ``celdas`` es la lista de palabras
    nibble (se escriben desde el inicio de la ranura) o None con
    ``celdas_base=(dir, n)`` para copiar ``n`` celdas estáticas.
    """
    ftb._comprobar_bf(b)
    if celdas is None and celdas_base is None:
        raise ValueError('faltan celdas o celdas_base')
    W = marco.W()
    _mod_ranuras(b, marco, W, clave, W['slot'])
    # metadatos: se usa W['val'] para enteros y la celda original si no.
    datos = [
        ('claves', clave),
        ('anchos', ancho),
        ('altos', alto),
        ('izq', ((int(izquierda) + BIAS_CACHE) & MASK64
                 if isinstance(izquierda, int) else izquierda)),
        ('arr', ((int(arriba) + BIAS_CACHE) & MASK64
                 if isinstance(arriba, int) else arriba)),
    ]
    for nombre, v in datos:
        if isinstance(v, int):
            ftb._poner(b, W['val'], int(v) & MASK64)
            v = W['val']
        ftb._escribir(b, marco[nombre], W['slot'], v, W.work, W['tmp'])
    ftb._poner(b, W['val'], 1)
    ftb._escribir(b, marco['validos'], W['slot'], W['val'], W.work,
                  W['tmp'])
    # base = slot*estrato (índice relativo dentro de mascaras)
    b.clear(W['base'])
    ftb._copia(b, W['cnt'], W['slot'], W['tmp'])
    def sumar_estrato():
        b.sub(W['cnt'], 1)
        ftb._suma_const(b, W['base'], marco.estrato)
    b.while_(W['cnt'], sumar_estrato)
    if celdas is not None:
        for i, valor in enumerate(celdas):
            b.clear(W['off'])
            b.set(W['off'], i)
            ftb._poner(b, W['val'], int(valor) & MASK64)
            ftb._suma(b, W['off'], W['base'], W['tmp'])
            ftb._escribir(b, marco.mascaras, W['off'], W['val'], W.work,
                          W['tmp'])
    else:
        if isinstance(celdas_base, tuple):
            base_src, n = celdas_base
        else:
            base_src, n = celdas_base, 0
        b.clear(W['idx'])
        ftb._poner(b, W['cnt'], int(n))
        def copiar():
            ftb._leer(b, base_src, W['idx'], W['val'], W.work, W['tmp'])
            b.clear(W['off'])
            ftb._copia(b, W['off'], W['base'], W['tmp'])
            ftb._escribir(b, marco.mascaras, W['off'], W['val'], W.work,
                          W['tmp'])
            b.add(W['idx'], 1)
            b.add(W['base'], 1)
            b.sub(W['cnt'], 1)
        b.while_(W['cnt'], copiar)
    return marco


def _divmod16_bf(b, W, x, q_out, r_out):
    """q_out = x >> 4, r_out = x & 15 para x de celda (conserva x).

    Implementado con restas sucesivas de 16 y comparación `lt`; válido para
    valores pequeños/medios (los nibbles de máscara que usa la prueba).  En
    BF puro el coste es O(x/16); ``bf2c`` puede reconocer el idioma y
    bajarlo a un desplazamiento si se sustituye por el intrínseco ARIT.
    """
    b.clear(W['tmp'])
    ftb._copia(b, r_out, x, W['tmp'])
    b.clear(q_out)
    def x_lt_16(flag):
        _menor_const(b, r_out, 16, flag, W['t'], W['u'], W['tmp'],
                     W['tmp2'], W['palo'])
    # flag_ge en W['t'] = 1 - flag_lt
    def marcar_ge():
        x_lt_16(W['flag'])
        b.clear(W['t'])
        b.set(W['t'], 1)
        b.if_(W['flag'], lambda: b.clear(W['t']))
    marcar_ge()
    def paso():
        ftb._resta_const(b, r_out, 16)
        b.add(q_out, 1)
        marcar_ge()
    b.while_(W['t'], paso)


def _siguiente_nibble(b, W, word, nib, resto):
    """nib = word & 15; resto = word >> 4 (conserva word)."""
    _divmod16_bf(b, W, word, W['prod'], nib)
    b.clear(W['tmp'])
    ftb._copia(b, resto, W['prod'], W['tmp'])


def _visible_bf(b, W, val, limite_bias, out):
    """out = 1 si BIAS <= val < limite_bias (comparaciones con sesgo)."""
    # Celda auxiliar W['flag3'] para no colisionar con out (que a veces es
    # W['flag'] del llamador).
    _menor_const(b, val, SESGO_PAGINA, W['flag3'], W['t'], W['u'],
                 W['tmp'], W['tmp2'], W['palo'])
    b.set(out, 1)
    b.if_(W['flag3'], lambda: b.clear(out))
    _menor_const(b, val, int(limite_bias), W['flag3'], W['t'], W['u'],
                 W['tmp'], W['tmp2'], W['palo'])
    b.clear(W['t'])
    b.set(W['t'], 1)
    b.if_(W['flag3'], lambda: b.clear(W['t']))
    b.if_(W['t'], lambda: b.clear(out))


def emitir_cache_blit_bf(b, marco, clave, pen_x, pen_y, color, fb_base,
                         ancho_pagina, alto_pagina, umbral=0, work=None,
                         fb_arena=False):
    """Blit BF de la ranura de ``clave`` a un framebuffer de celdas.

    Si la clave no está, no escribe.  ``pen_x``/``pen_y`` son enteros ≥0:
    origen de pluma en píxeles de página.  Para cada fila/palabra/nibble de
    la máscara almacenada en la ranura, si el nibble es ``> umbral`` y la
    posición (con ``izquierda``/``arriba`` almacenados sesgados con
    ``BIAS_CACHE``) cae dentro de la página, escribe ``color`` (entero o
    celda) en ``fb_base + y*ancho_pagina + x``.  El framebuffer es directo
    (celda por píxel); para el framebuffer de texto en arena se usa
    ``texto.PintorGlifoBF.emitir_cache_glifo``.
    """
    ftb._comprobar_bf(b)
    ftb._dir_ok(fb_base)
    if not isinstance(pen_x, int) or not isinstance(pen_y, int):
        raise TypeError('pen_x/pen_y deben ser enteros')
    W = marco.W()
    _mod_ranuras(b, marco, W, clave, W['slot'])
    # hit en W['flag2']
    b.clear(W['tmp'])
    ftb._leer(b, marco['validos'], W['slot'], W['flag'], W.work, W['tmp'])
    b.clear(W['flag2'])

    def comprobar():
        b.clear(W['tmp'])
        ftb._leer(b, marco['claves'], W['slot'], W['ch'], W.work, W['tmp'])
        ftb._copia(b, W['q'], W['ch'], W['tmp'])
        if isinstance(clave, int):
            ftb._resta_const(b, W['q'], int(clave) & MASK64)
        else:
            ftb._resta(b, W['q'], clave, W['tmp'])
        b.set(W['flag2'], 1)
        b.if_(W['q'], lambda: b.clear(W['flag2']))
    b.if_(W['flag'], comprobar)

    def blit():
        # ancho en W['coef'], alto en W['resid'], x0/y0 sesgados
        b.clear(W['tmp'])
        ftb._leer(b, marco['anchos'], W['slot'], W['coef'], W.work,
                  W['tmp'])
        b.clear(W['tmp'])
        ftb._leer(b, marco['altos'], W['slot'], W['resid'], W.work,
                  W['tmp'])
        b.clear(W['tmp'])
        ftb._leer(b, marco['izq'], W['slot'], W['x0'], W.work, W['tmp'])
        ftb._suma_const(b, W['x0'], int(pen_x))
        b.clear(W['tmp'])
        ftb._leer(b, marco['arr'], W['slot'], W['y0'], W.work, W['tmp'])
        ftb._suma_const(b, W['y0'], int(pen_y))
        # índice base de la ranura dentro de mascaras = slot*estrato
        b.clear(W['base'])
        ftb._copia(b, W['cnt'], W['slot'], W['tmp'])
        def mult_slot():
            b.sub(W['cnt'], 1)
            ftb._suma_const(b, W['base'], marco.estrato)
        b.while_(W['cnt'], mult_slot)
        b.clear(W['row'])
        ftb._copia(b, W['yabs'], W['y0'], W['tmp'])

        def paso_fila():
            # comprobar y visible: yabs en [BIAS, BIAS+alto_pagina)
            _visible_bf(b, W, W['yabs'], SESGO_PAGINA + int(alto_pagina),
                        W['vis'])
            def fila_visible():
                # words = ceil(ancho/16): divmod16(ancho+15)
                ftb._copia(b, W['acc'], W['coef'], W['tmp'])
                ftb._suma_const(b, W['acc'], 15)
                _divmod16_bf(b, W, W['acc'], W['q'], W['re'])
                # q es words
                ftb._copia(b, W['wordbase'], W['base'], W['tmp'])
                b.clear(W['col'])
                ftb._copia(b, W['words'], W['q'], W['tmp'])
                def paso_palabra():
                    b.clear(W['tmp'])
                    ftb._leer(b, marco.mascaras, W['wordbase'], W['word'],
                              W.work, W['tmp'])
                    ftb._poner(b, W['a'], 16)
                    def paso_nibble():
                        # si col < ancho procesar nibble
                        for c in (W['t'], W['u'], W['tmp'], W['tmp2']):
                            b.clear(c)
                        b.lt(W['col'], W['coef'], W['flag'], W['t'],
                             W['u'], W['tmp'], scratch=W['tmp2'])
                        def procesar():
                            b.clear(W['tmp'])
                            _siguiente_nibble(b, W, W['word'], W['nib'],
                                              W['resto'])
                            b.clear(W['tmp'])
                            ftb._copia(b, W['word'], W['resto'], W['tmp'])
                            if int(umbral) == 0:
                                ftb._es_igual_const(b, W['nib'], 0,
                                                    W['flag'], W['tmp'])
                                b.not_(W['flag'], W['flag2'], W['tmp'])
                                # flag2 = 1 si nib != 0
                            else:
                                _menor_const(b, W['nib'], int(umbral) + 1,
                                             W['flag'], W['t'], W['u'],
                                             W['tmp'], W['tmp2'], W['palo'])
                                b.not_(W['flag'], W['flag2'], W['tmp'])
                            def pintar():
                                ftb._copia(b, W['xabs'], W['x0'], W['tmp'])
                                ftb._suma(b, W['xabs'], W['col'], W['tmp'])
                                _visible_bf(b, W, W['xabs'],
                                            SESGO_PAGINA + int(ancho_pagina),
                                            W['flag'])
                                def pintar2():
                                    ftb._copia(b, W['pix'], W['xabs'],
                                               W['tmp'])
                                    ftb._resta_const(b, W['pix'],
                                                     SESGO_PAGINA)
                                    ftb._copia(b, W['dst'], W['yabs'],
                                               W['tmp'])
                                    ftb._resta_const(b, W['dst'],
                                                     SESGO_PAGINA)
                                    ftb._copia(b, W['t'], W['dst'], W['tmp'])
                                    b.clear(W['prod'])
                                    def mult():
                                        b.sub(W['t'], 1)
                                        ftb._suma_const(
                                            b, W['prod'],
                                            int(ancho_pagina))
                                    b.while_(W['t'], mult)
                                    ftb._suma(b, W['prod'], W['pix'],
                                              W['tmp'])
                                    if isinstance(color, int):
                                        ftb._poner(b, W['val'],
                                                   int(color) & MASK64)
                                        val_cell = W['val']
                                    else:
                                        val_cell = color
                                    if fb_arena:
                                        # Framebuffer en la arena (p. ej.
                                        # texto.FB_LOG): escritura dinámica
                                        # O(1) reconocida por bf2c.  Se usan
                                        # celdas propias con guarda para no
                                        # pisar el estado del blit.
                                        import inflate as _inf
                                        b.clear(W['tmp'])
                                        ftb._copia(b, W['ar_idx'], W['prod'],
                                                   W['tmp'])
                                        b.clear(W['tmp'])
                                        ftb._copia(b, W['ar_val'], val_cell,
                                                   W['tmp'])
                                        b.clear(W['ar_tmp'])
                                        _inf.escribir_dinamico(
                                            b, fb_base, W['ar_idx'],
                                            W['ar_val'], W['ar_tmp'])
                                    else:
                                        ftb._escribir(b, fb_base, W['prod'],
                                                      val_cell, W.work,
                                                      W['tmp'])
                                b.if_(W['flag'], pintar2)
                            b.if_(W['flag2'], pintar)
                        b.if_(W['flag'], procesar)
                        b.add(W['col'], 1)
                        b.sub(W['a'], 1)
                    b.while_(W['a'], paso_nibble)
                    b.add(W['wordbase'], 1)
                    b.sub(W['words'], 1)
                b.while_(W['words'], paso_palabra)
            b.if_(W['vis'], fila_visible)
            ftb._suma_const(b, W['base'], marco.palabras_por_fila)
            b.add(W['row'], 1)
            b.add(W['yabs'], 1)
            b.sub(W['resid'], 1)

        b.while_(W['resid'], paso_fila)

    b.if_(W['flag2'], blit)
    return marco


# ---------------------------------------------------------------------------
# Fachada y runtime BF para CMaps y fuentes CID (Type0)
# ---------------------------------------------------------------------------

import fuentes_type1 as ft
import fuentes_type1_bf as fb

# ---------------------------------------------------------------------------
# Reexportaciones del modelo Python
# ---------------------------------------------------------------------------

CMap = ft.CMap
CMapUnicode = ft.CMapUnicode
FuenteType0 = ft.FuenteType0
anchos_desde_W = ft.anchos_desde_W
anchos_desde_W2 = ft.anchos_desde_W2
cargar_type0 = ft.cargar_type0
CMAPS_PREDEFINIDOS = ft.CMAPS_PREDEFINIDOS
CMAPS_CJK = ft.CMAPS_CJK
CMAPS_REGISTRADOS = ft.CMAPS_REGISTRADOS
CMAPS_UNICODE_REGISTRADOS = ft.CMAPS_UNICODE_REGISTRADOS
CMAP_DIRECTORIOS = ft.CMAP_DIRECTORIOS
directorios_cmap_predefinidos = ft.directorios_cmap_predefinidos
registrar_cmap_predefinido = ft.registrar_cmap_predefinido
registrar_cmap = ft.registrar_cmap
registrar_cmap_unicode = ft.registrar_cmap_unicode
cargar_cmap_predefinido = ft.cargar_cmap_predefinido
cmaps_disponibles = ft.cmaps_disponibles
cmap_desde_valor = ft.cmap_desde_valor
cargar_cmap = ft.cargar_cmap_predefinido

MAX_ENTRADAS_TABLA = fb.MAX_ENTRADAS_TABLA
BIAS_VERTICAL = fb.BIAS_VERTICAL
codificar_vertical = fb.codificar_vertical
decodificar_vertical = fb.decodificar_vertical


# ---------------------------------------------------------------------------
# API Python de alto nivel sobre una fuente Type0 / FuentePDF CID
# ---------------------------------------------------------------------------

def _metricas_cid(fuente):
    m = getattr(fuente, 'metricas', None)
    if m is not None and hasattr(m, 'ancho'):
        return m
    return None


def decodificar_cadena(fuente, datos):
    """Bytes de cadena PDF -> lista de CIDs (o códigos) de la fuente."""
    if hasattr(fuente, 'decodificar'):
        return list(fuente.decodificar(datos))
    raise TypeError('la fuente no expone decodificar()')


def mapear_codigos(fuente, datos):
    """Bytes -> lista de ``(codigo, nbytes, cid)``."""
    if hasattr(fuente, 'mapear_codigos'):
        return list(fuente.mapear_codigos(datos))
    return [(int(c), 1, int(c)) for c in decodificar_cadena(fuente, datos)]


def decodificar_detallado(fuente, datos):
    """Lista de diccionarios por código con CID, GID, anchos y posición v."""
    if hasattr(fuente, 'decodificar_detallado'):
        return list(fuente.decodificar_detallado(datos))
    out = []
    for code, n, cid in mapear_codigos(fuente, datos):
        w1y, vx, vy = metricas_vertical(fuente, cid)
        out.append({
            'codigo': int(code), 'nbytes': int(n),
            'bytes': int(code).to_bytes(int(n), 'big'),
            'cid': int(cid), 'gid': int(seleccionar_gid(fuente, cid)),
            'ancho': avance(fuente, cid),
            'ancho_vertical': w1y, 'w1y': w1y,
            'vx': vx, 'vy': vy, 'posicion': (vx, vy),
        })
    return out


def avance(fuente, cid, vertical=False):
    """Ancho horizontal (o ``(w1y, vx, vy)`` si ``vertical=True``) del CID."""
    if vertical:
        return metricas_vertical(fuente, cid)
    if hasattr(fuente, 'ancho'):
        return float(fuente.ancho(cid))
    m = _metricas_cid(fuente)
    return float(m.ancho(cid)) if m is not None else 0.0


def avances(fuente, datos, vertical=False):
    """Avanza una cadena: lista de anchos o de triples verticales."""
    if hasattr(fuente, 'avances'):
        return list(fuente.avances(datos, vertical=vertical))
    cids = decodificar_cadena(fuente, datos)
    if vertical:
        return [metricas_vertical(fuente, c) for c in cids]
    return [avance(fuente, c) for c in cids]


def metricas_vertical(fuente, cid):
    """``(w1y, vx, vy)`` del CID según /W2 y /DW2."""
    for nombre in ('ancho_vertical', 'metricas_vertical'):
        fn = getattr(fuente, nombre, None)
        if callable(fn):
            r = fn(cid)
            if isinstance(r, (tuple, list)):
                if len(r) >= 3:
                    return (float(r[0]), float(r[1]), float(r[2]))
                if len(r) == 2:
                    return (float(r[0]), 0.0, float(r[1]))
            return (float(r), 0.0, -1000.0)
    m = _metricas_cid(fuente)
    if m is not None and hasattr(m, 'ancho_vertical'):
        return tuple(float(x) for x in m.ancho_vertical(cid))
    return (880.0, 0.0, -1000.0)


def ancho_vertical(fuente, cid):
    """Avance vertical ``w1y`` del CID."""
    return metricas_vertical(fuente, cid)[0]


def posicion_vertical(fuente, cid):
    """Vector de posición vertical ``(vx, vy)`` del CID."""
    _, vx, vy = metricas_vertical(fuente, cid)
    return (vx, vy)


def seleccionar_gid(fuente, cid):
    """CID -> GID aplicando /CIDToGIDMap o el charset CFF."""
    for nombre in ('seleccionar_gid', 'gid_de_cid', 'gid'):
        fn = getattr(fuente, nombre, None)
        if callable(fn):
            return int(fn(cid))
    if hasattr(fuente, 'mapa_cid'):
        return int(fuente.mapa_cid.gid(cid))
    return int(cid)


def seleccionar_glifo(fuente, cid):
    """Glifo del CID (``Contorno``/``Glifo`` o filas 8x8 según la fuente)."""
    for nombre in ('seleccionar_glifo', 'glifo'):
        fn = getattr(fuente, nombre, None)
        if callable(fn):
            try:
                return fn(cid)
            except Exception:
                continue
    return None


def info_glifo(fuente, cid):
    """Resumen de selección: CID, GID, anchos horizontal/vertical y ``v``."""
    if hasattr(fuente, 'info_glifo'):
        return dict(fuente.info_glifo(cid))
    w1y, vx, vy = metricas_vertical(fuente, cid)
    return {
        'cid': int(cid), 'gid': seleccionar_gid(fuente, cid),
        'ancho': avance(fuente, cid), 'w1y': w1y,
        'vx': vx, 'vy': vy, 'posicion': (vx, vy),
        'vertical': bool(getattr(fuente, 'vertical', False)),
    }


# ---------------------------------------------------------------------------
# Reexportaciones y atajos de los emisores BF
# ---------------------------------------------------------------------------

emitir_cmap_bf = fb.emitir_cmap_bf


def emitir_cmap_cid_bf(b, cmap=None, *, base=1000, src, src_len, dst,
                       out_len, work=None, largo=None,
                       max_entradas=MAX_ENTRADAS_TABLA):
    """Emisor BF de CMap de codificación (códigos -> CIDs)."""
    return fb.emitir_cmap_bf(b, cmap, base=base, src=src, src_len=src_len,
                             dst=dst, out_len=out_len, work=work,
                             tipo='cid', largo=largo,
                             max_entradas=max_entradas)


def emitir_cmap_unicode_bf(b, cmap=None, *, base=1000, src, src_len, dst,
                           out_len, work=None, largo=None,
                           max_entradas=MAX_ENTRADAS_TABLA):
    """Emisor BF de ToUnicode (códigos -> secuencia plana de puntos)."""
    return fb.emitir_cmap_bf(b, cmap, base=base, src=src, src_len=src_len,
                             dst=dst, out_len=out_len, work=work,
                             tipo='tounicode', largo=largo,
                             max_entradas=max_entradas)


emitir_fuente_type0_bf = fb.emitir_fuente_type0_bf
emitir_type0_bf = fb.emitir_fuente_type0_bf
emitir_decodificar_type0_bf = fb.emitir_decodificar_type0_bf
emitir_decodificar_cadena_bf = fb.emitir_decodificar_type0_bf
emitir_decodificar_tounicode_bf = fb.emitir_decodificar_tounicode_bf
emitir_ancho_type0_bf = fb.emitir_ancho_type0_bf
emitir_avance_bf = fb.emitir_ancho_type0_bf
emitir_avance_type0_bf = fb.emitir_avance_type0_bf
emitir_ancho_vertical_type0_bf = fb.emitir_ancho_vertical_type0_bf
emitir_avance_vertical_bf = fb.emitir_ancho_vertical_type0_bf
emitir_avance_vertical_type0_bf = fb.emitir_avance_vertical_type0_bf
emitir_w2_type0_bf = fb.emitir_w2_type0_bf
emitir_w2_bf = fb.emitir_w2_type0_bf
emitir_posicion_vertical_type0_bf = fb.emitir_posicion_vertical_type0_bf
emitir_posicion_vertical_bf = fb.emitir_posicion_vertical_type0_bf
emitir_cid_to_gid_bf = fb.emitir_cid_to_gid_bf
emitir_seleccionar_gid_bf = fb.emitir_cid_to_gid_bf
emitir_glifo_type0_bf = fb.emitir_glifo_type0_bf
emitir_seleccionar_glifo_bf = fb.emitir_glifo_type0_bf
emitir_ancho_type0_bf_directo = fb.emitir_ancho_type0_bf

# Tablas internas útiles para pruebas/inspección.
emitir_tablas_cmap_bf = fb._emitir_tablas_cmap_bf
emitir_decode_cmap_bf = fb._emitir_decode_cmap_bf
cfg_cmap = fb._cfg_cmap


PENDIENTES = (
    'CMaps CJK predefinidos de Adobe: no se incrustan ficheros; se cargan en '
    'runtime con cargar_cmap_predefinido desde CMAPS_REGISTRADOS o un '
    'directorio de CMaps (CORCHETE_CMAP_DIR/PDF_ARENA_CMAP_DIR).',
    'Búsqueda BF lineal en tablas CMap/ToUnicode dispersas; códigos de 32 '
    'bits muy grandes hacen lentos los bucles de celdas (el modelo Python es '
    'exacto).',
    'Glifos TrueType/CFF embebidos: los contornos/filas 8x8 se obtienen de '
    'la referencia Python; el parser BF de glyf/CFF sigue pendiente en '
    'fuentes_type1_bf.py.',
)


__all__ = [
    'RANURAS_CACHE',
    'MAX_GLIFO',
    'PALABRAS_POR_FILA',
    'BIAS_CACHE',
    'SESGO_PAGINA',
    'OP_M',
    'OP_L',
    'OP_Q',
    'OP_C',
    'OP_Z',
    'ESCALA_CONTORNO',
    'contorno_normalizado',
    'contorno_de_fuente',
    'aplanar_contorno',
    'bbox_poligonos',
    'contorno_a_celdas',
    'emitir_contorno_bf',
    'emitir_fuente_contornos_bf',
    'emitir_rasterizar_poligonos_bf',
    'emitir_rasterizar_contorno_bf',
    'emitir_cobertura_a_gris_bf',
    'emitir_cobertura_a_binario_bf',
    'emitir_empaquetar_nibbles_bf',
    'descriptor_cache',
    'MarcoCacheBF',
    'crear_cache_bf',
    'emitir_cache_iniciar_bf',
    'emitir_cache_buscar_bf',
    'emitir_cache_guardar_bf',
    'emitir_cache_blit_bf',
    'CMap',
    'CMapUnicode',
    'FuenteType0',
    'anchos_desde_W',
    'anchos_desde_W2',
    'cargar_type0',
    'CMAPS_PREDEFINIDOS',
    'CMAPS_CJK',
    'CMAPS_REGISTRADOS',
    'CMAPS_UNICODE_REGISTRADOS',
    'CMAP_DIRECTORIOS',
    'directorios_cmap_predefinidos',
    'registrar_cmap_predefinido',
    'registrar_cmap',
    'registrar_cmap_unicode',
    'cargar_cmap_predefinido',
    'cmaps_disponibles',
    'cmap_desde_valor',
    'cargar_cmap',
    'MAX_ENTRADAS_TABLA',
    'BIAS_VERTICAL',
    'codificar_vertical',
    'decodificar_vertical',
    'decodificar_cadena',
    'mapear_codigos',
    'decodificar_detallado',
    'avance',
    'avances',
    'metricas_vertical',
    'ancho_vertical',
    'posicion_vertical',
    'seleccionar_gid',
    'seleccionar_glifo',
    'info_glifo',
    'emitir_cmap_bf',
    'emitir_cmap_cid_bf',
    'emitir_cmap_unicode_bf',
    'emitir_fuente_type0_bf',
    'emitir_type0_bf',
    'emitir_decodificar_type0_bf',
    'emitir_decodificar_cadena_bf',
    'emitir_decodificar_tounicode_bf',
    'emitir_ancho_type0_bf',
    'emitir_avance_bf',
    'emitir_avance_type0_bf',
    'emitir_ancho_vertical_type0_bf',
    'emitir_avance_vertical_bf',
    'emitir_avance_vertical_type0_bf',
    'emitir_w2_type0_bf',
    'emitir_w2_bf',
    'emitir_posicion_vertical_type0_bf',
    'emitir_posicion_vertical_bf',
    'emitir_cid_to_gid_bf',
    'emitir_seleccionar_gid_bf',
    'emitir_glifo_type0_bf',
    'emitir_seleccionar_glifo_bf',
    'emitir_tablas_cmap_bf',
    'emitir_decode_cmap_bf',
    'cfg_cmap',
    'PENDIENTES',
    'disposicion_fuentes_bf',
    'escribir_fuente_en_cinta',
    'emitir_fuente_sfnt_bf',
    'emitir_fuente_cff_bf',
    'emitir_glyph_bf',
    'emitir_pintar_glyph_bf',
    'PintorGlifoBF',
    'emitir_ancho_simple_bf',
    'emitir_ancho_cid_bf',
    'emitir_ancho_gid_bf',
    'emitir_ancho_gid_mil_bf',
    'emitir_cmap4_gid_bf',
    'emitir_cid_a_gid_bf',
    'emitir_parsear_sfnt',
    'emitir_parsear_cff',
    'emitir_dict_cff',
    'emitir_type2_gid',
    'emitir_preparar_glyph_tt',
    'emitir_rasterizar_8x8',
    'DISENO_BF_FUENTES',
]
