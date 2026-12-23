"""Emisor Brainfuck (``bfasm.BF`` + dialecto de ``indice.py``) del
decodificador JBIG2 (T.88 / ISO 14492) para el lector.

Cubre el camino más habitual de PDFs con ``/Filter /JBIG2Decode`` y
``/ImageMask``/DeviceGray de 1 bpc:

  * cabeceras de segmento leídas en tiempo de ejecución (número, tipo,
    lista de referidos, asociación de página y longitud, incluida
    ``0xFFFFFFFF`` = hasta el final del stream);
  * segmento PageInfo (48): ancho, alto, píxel por defecto y stride;
    se rechazan páginas en color y de alto infinito (franjas);
  * regiones genéricas inmediatas (38/39) aritméticas con la plantilla 0
    y el decodificador MQ de T.88 (contextos de 16 bits, tablas Qe/NMPS/
    NLPS/SWITCH, lectura de palabras con marcador sintético 0xFF90...);
  * regiones genéricas inmediatas MMR/G4 opcionales (``mmr=True``), que
    reutilizan ``ccitt.emitir_ccitt`` con geometría estática
    ``mmr_columns`` x ``mmr_rows`` (el resto de regiones MMR se rechazan);
  * composición sobre la página en OR, AND, XOR, XNOR y REPLACE con
    coordenadas con signo y recorte a la página;
  * salida empaquetada 1 bpc MSB-first, filas rellenas a byte, en
    convención PDF (1 = blanco, igual que ``Bitmap.bytes_pdf(True)``),
    con ``out_len = ceil(W/8)*H`` y ``ERR`` (0 = correcto).

Queda pendiente para una iteración posterior (se documenta en
``PENDIENTE_BF``): plantillas genéricas 1-3, TPGDON, USESKIP, GBAT de 12
píxeles, páginas de alto infinito/franjas, diccionarios de símbolos,
regiones de texto, refinamiento genérico, mediotonos, colores, Huffman
(``SDHUFF=1``/``SBHUFF=1``) y segmentos globales ``/JBIG2Globals``
(éstos se pueden pasar concatenados delante del stream de página sólo si
no contienen diccionarios, que hoy darían ``JERR_NO_SOPORTADO``).

API pública:
  - ``disposicion_jbig2_bf(work=0, *, cap=4096, mmr=False,
    mmr_columns=16, mmr_rows=16)`` -> layout (``TAM_TRABAJO``, celdas
    ``ERR``, ``out_len``..., tablas y ``_ccitt`` si ``mmr``).
  - ``emitir_jbig2_bf(b, *, src, src_len, dst, out_len, work, cap=4096,
    mmr=False, mmr_columns=16, mmr_rows=16, err=None)`` -> layout.
  - ``emitir_decodificador_jbig2_bf(b, **kw)`` alias de integración.
  - ``emitir_jbig2decode_bf(b, **kw)`` alias del puente PDF.
  - ``inspeccionar_jbig2(datos)``: lectura Python de cabeceras (sólo
    geometría/segmentos, sin decodificar píxeles) para el integrador.

Contrato: ``BF`` plano (``arena=None``, ``mapa=None``, ``solo=False``,
``hueco=False``); ``src``/``dst`` buffers contiguos por debajo de
``work``; ``src_len`` conserva la longitud del stream; ``out_len`` recibe
la longitud escrita (0 si hay error); ``cap`` acota entrada, página y
región (celdas de 64 bits, pensado para ``bf2c.py``).  El código es BF
puro de ocho órdenes con semántica estándar: los accesos indexados usan
las secuencias canónicas de ``indice.py`` con sus pasillos de corredor
libres y las operaciones de desplazamiento/máscara usan sus marcas con el
cuerpo BF lento completo, de modo que un intérprete BF genérico las
ejecuta igual; ``bf2c.py`` las reconoce y las baja a C O(1).
"""

from __future__ import annotations

import indice
from bfasm import BF

__all__ = [
    'JERR_OK', 'JERR_FORMATO', 'JERR_NO_SOPORTADO', 'JERR_PRESUPUESTO',
    'JERR_SIN_PAGINA', 'JERR_TRUNCADO', 'PENDIENTE_BF',
    'disposicion_jbig2_bf', 'tamano_jbig2_bf', 'emitir_jbig2_bf',
    'emitir_decodificador_jbig2_bf', 'emitir_jbig2decode_bf',
    'inspeccionar_jbig2', 'parametros_jbig2decode_pdf',
    '_QE', '_NMPS', '_NLPS', '_SWITCH',
]

JERR_OK = 0
JERR_FORMATO = 1
JERR_NO_SOPORTADO = 2
JERR_PRESUPUESTO = 3
JERR_SIN_PAGINA = 4
JERR_TRUNCADO = 5

PENDIENTE_BF = {
    'plantillas': 'genéricas 1-3, TPGDON, USESKIP y GBAT de 12 píxeles',
    'paginas': 'alto infinito (0xFFFFFFFF), franjas/EndOfStripe y varias páginas',
    'simbolos': 'diccionarios (0), texto (4/6/7), refinamiento (40/42/43) y Huffman',
    'mediotonos': 'patrones (16), mediotonos (20/22/23) y paleta/color',
    'globales': '/JBIG2Globals (se puede concatenar si no hay diccionarios)',
    'mmr': 'MMR sólo con geometría estática mmr_columns x mmr_rows',
}

# Tablas del decodificador aritmético MQ de T.88 (mismas que jbig2.py;
# duplicadas aquí para que este módulo no importe jbig2.py).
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

BITVAL_BF = [
    (i >> (7 - j)) & 1 for i in range(256) for j in range(8)
]
MASKPOS_BF = [1 << (7 - i) for i in range(8)]
MASKFIN_BF = [0xFF, 0x80, 0xC0, 0xE0, 0xF0, 0xF8, 0xFC, 0xFE]

# Celdas escalares fijas.
_ESC_BASE = [
    'S0', 'S1', 'S2', 'S3', 'S4', 'S5', 'S6', 'S7',
    'H0', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'H7', 'H8', 'H9',
    'AR_K', 'AR_FL', 'AR_L', 'AR_G', 'AR_T1', 'AR_T2', 'AR_T3', 'AR_T4',
    'DZ_K', 'DZ_T', 'ANC', 'R_TMP',
    'L_T', 'L_Q', 'L_R',
    'M_AHI', 'M_BHI', 'M_ALO', 'M_BLO', 'M_LTHI', 'M_EQHI', 'M_LTLO',
    'M_K',
    'C_Q', 'C_R', 'C_H', 'C_TMP', 'C_TMP2',
    'TMPK', 'TMPK2', 'REST', 'REST2', 'TMPB', 'TMPF', 'TMPF2', 'TMPI', 'TMPJ', 'MQ_TMP',
    'BYTE', 'BYTE2', 'NUM', 'FLAGS', 'RTS', 'RTSL', 'COUNT', 'SKIPB',
    'TAM_REF', 'PA_SIZE', 'REFSKIP', 'SKIPTOT', 'SEG_TIPO', 'SEG_LEN',
    'DATA_OFF', 'CUR', 'LEN', 'POS', 'ERR', 'SEG_CONT', 'ABORT',
    'PAG_W', 'PAG_H', 'PAG_STRIDE', 'PAG_BYTES', 'PAG_DEFECTO',
    'PAG_VISTA', 'PFLAGS', 'PF_BIT',
    'RW', 'RH', 'RX', 'RY', 'RFLAGS', 'RGFLAGS', 'ROP', 'RMMR',
    'RTEMPL', 'RTPGD', 'RSKIP', 'RGB12', 'RDATA', 'RSTRIDE', 'RBYTES',
    'BODY_OFF', 'BODY_LEN', 'GB0', 'GB1', 'GB2', 'GB3', 'GB4', 'GB5',
    'GB6', 'GB7', 'REG_OK', 'PIX_X', 'PIX_Y', 'PIX_REST', 'ROW_REST',
    'ROW_OFF', 'BYTE_OFF', 'BITPOS', 'OUTBYTE', 'BITS_REST', 'PD',
    'PPD', 'PLINE_IDX', 'PPLINE_IDX', 'PREV_OFF', 'PP_OFF', 'HAY_PREV',
    'HAY_PP', 'STRIDE_V', 'CONTEXTO', 'BIT', 'CTX_IDX', 'CTX_CX',
    'CTX_EST', 'CTX_MPS', 'CTX_QE', 'CTX_NMPS', 'CTX_NLPS',
    'CTX_SW', 'CTX_NEW', 'CTX_T',
    'MQ_A', 'MQ_C', 'MQ_CT', 'MQ_NW', 'MQ_NWB', 'MQ_OFF', 'MQ_BASE',
    'MQ_LEN', 'MQ_B', 'MQ_B1', 'MQ_T', 'MQ_T2', 'MQ_WORD', 'MQ_CNT',
    'MQ_REM', 'MQ_REST', 'MQ_PTR', 'MQ_I', 'MQ_LT', 'MQ_FLAG',
    'MQ_CTX', 'MQ_D', 'MQ_REN', 'MQ_ESCRIBE', 'MQ_AQ', 'MQ_CLT', 'MQ_CND', 'MQ_Q15',
    'MQ_X1', 'MQ_X2', 'MQ_X3', 'MQ_X4',
    'GI_OK', 'GI_VX', 'GI_VY', 'GI_XX', 'GI_YY', 'GI_BYTE', 'GI_IDX',
    'GI_ROWOFF', 'GI_BIT', 'GI_CNT',
    'SX0', 'SX1', 'SY0', 'SY1', 'DX0', 'DY0', 'SX', 'SY', 'DX', 'DY',
    'CNTX', 'CNTY', 'SRCBASE', 'DSTBASE', 'SRCROW', 'DSTROW',
    'SBYTE', 'SBIT', 'DBYTE', 'DBIT', 'NBIT', 'MASK', 'SRC_IDX',
    'DST_IDX', 'TMPA', 'TMPB2', 'TMPC', 'TMPD', 'TMPE', 'TMPG',
    'MMR_SLEN', 'MMR_OLEN', 'MMR_I', 'MMR_BYTE', 'MMR_DST_IDX',
    'MMR_OK', 'OUT_I', 'OUT_BYTE', 'OUT_VAL', 'CLIP_NEG', 'CLIP_MAG',
    'CLIP_AVAIL', 'CLIP_OK', 'CLIP_MPLUS',
    'CTX_IDX_S', 'CTX_OUT_S', 'CTX_VAL_S', 'CTX_USADO',
]
_ESC = list(_ESC_BASE) + ['F%d' % i for i in range(200)]

# Tablas estáticas: nombre -> valores (se indexan con indice.escribir_idx).
_TABLAS_ESC = [
    ('MASKPOS', MASKPOS_BF),
    ('MASKFIN', MASKFIN_BF),
    ('BITVAL', BITVAL_BF),
    ('QE', list(_QE)),
    ('NMPS', list(_NMPS)),
    ('NLPS', list(_NLPS)),
    ('SWITCH', list(_SWITCH)),
]


def _layout_jbig2(work, cap, mmr=False, mmr_columns=16, mmr_rows=16):
    if cap < 8:
        raise ValueError('cap debe ser >= 8')
    C = {'work': work, 'R': work, 'cap': cap, 'B': {}, 'L': {}, 'N': {},
         'COR': {}, 'ARRTMP': {}}
    ocupado = work + 1 + cap + 16
    C['ESC_LOW'] = ocupado
    for n in _ESC:
        C[n] = ocupado
        ocupado += 1
    _tam_tab = {n: len(v) for n, v in _TABLAS_ESC}
    # primero las matrices pequeñas y muy usadas; BITVAL (2048) y CTX
    # (65536) al final para que sus pasillos no alejen a las demás.
    arrays = [(n, _tam_tab[n]) for n in
              ('MASKPOS', 'MASKFIN', 'QE', 'NMPS', 'NLPS', 'SWITCH')]
    arrays += [('PAGE', cap), ('REG', cap), ('ROWMAP', cap),
               ('BITVAL', _tam_tab['BITVAL'])]
    C['MMR_SRC'] = None
    C['MMR_DST'] = None
    C['MMR_WORK'] = None
    C['_ccitt'] = None
    C['_ccitt_tam'] = 0

    def coloca(nombre, tam):
        nonlocal ocupado
        if tam < 1:
            tam = 1
        ocupado += tam + 4
        cor = ocupado
        tmp = cor + 1
        low = cor + 3
        base = low + tam - 1
        C['COR'][nombre] = cor
        C['ARRTMP'][nombre] = tmp
        C['L'][nombre] = low
        C['B'][nombre] = base
        C['N'][nombre] = tam
        ocupado = base + 3

    for nombre, tam in arrays:
        coloca(nombre, tam)
    if mmr:
        import ccitt
        tam_cc = ccitt.disposicion('ccitt', work=0, cap=cap, k=-1,
                                   columns=int(mmr_columns),
                                   rows=int(mmr_rows))['TAM_TRABAJO']
        # Buffers contiguos de ccitt inmediatamente por debajo de su work.
        C['MMR_SRC'] = ocupado
        ocupado += cap + 16
        C['MMR_DST'] = ocupado
        ocupado += cap + 16
        C['MMR_WORK'] = ocupado
        ocupado += tam_cc
        C['_ccitt_tam'] = tam_cc
    # CTX (65536 contextos) al final, con el pasillo estándar de coloca()
    # para que el corredor de indice.py sea válido también en un intérprete
    # BF genérico.  Las celdas de intercambio viven en el bloque escalar.
    coloca('CTX', 65536)
    C['TAM_TRABAJO'] = ocupado - work + 1
    return C


def disposicion_jbig2_bf(work=0, *, cap=4096, mmr=False, mmr_columns=16,
                         mmr_rows=16):
    """Mapa de celdas BF del decodificador JBIG2 emitido.

    ``work`` es la dirección física de la zona de trabajo (debe ser >= 8 y
    quedar por encima de ``src``/``dst``).  ``cap`` acota la longitud del
    stream, la página y cada región (bytes empaquetados).  Con ``mmr=True``
    reserva el bloque de ``ccitt.emitir_ccitt`` para G4 de geometría fija
    ``mmr_columns`` x ``mmr_rows``.
    """
    if work < 8:
        raise ValueError('work debe ser >= 8 (celdas 0 y 1 de bfasm)')
    if mmr and (int(mmr_columns) < 1 or int(mmr_rows) < 1):
        raise ValueError('mmr_columns y mmr_rows deben ser positivos')
    C = _layout_jbig2(work, int(cap), bool(mmr), int(mmr_columns),
                      int(mmr_rows))
    C.update({
        'cap': int(cap), 'mmr': bool(mmr),
        'mmr_columns': int(mmr_columns), 'mmr_rows': int(mmr_rows),
        'bytes_salida_max': int(cap),
    })
    return C


def tamano_jbig2_bf(*, cap=4096, mmr=False, mmr_columns=16, mmr_rows=16):
    return disposicion_jbig2_bf(8, cap=cap, mmr=mmr,
                                mmr_columns=mmr_columns,
                                mmr_rows=mmr_rows)['TAM_TRABAJO']


class _EmisorJB:
    """Emite el decodificador JBIG2 en BF puro sobre un BF plano."""

    def __init__(self, b, C, *, src, dst, src_len, out_len, cap,
                 mmr=False, mmr_columns=16, mmr_rows=16):
        self.b = b
        self.C = C
        self.src = int(src)
        self.dst = int(dst)
        self.src_len = int(src_len)
        self.out_len = int(out_len)
        self.cap = int(cap)
        self.mmr = bool(mmr)
        self.mmr_columns = int(mmr_columns)
        self.mmr_rows = int(mmr_rows)
        self.F = ['F%d' % i for i in range(200)]
        self._fpool = list(reversed(self.F))

    # -- temporales / banderas ---------------------------------------------
    def _fpush(self):
        if not self._fpool:
            raise RuntimeError('se agotaron las banderas del emisor JBIG2')
        return self.C[self._fpool.pop()]

    def _fpop(self, f):
        # recuperar el nombre a partir de la direccion
        for n in self.F:
            if self.C[n] == f:
                self._fpool.append(n)
                return
        raise AssertionError('bandera desconocida')

    # -- operaciones de celda ------------------------------------------------
    def poner(self, addr, val):
        b = self.b
        assert 0 <= val <= 0xFFFFFFFFFFFFFFFF, val
        b.clear(addr)
        if val == 0:
            return
        if val <= 20:
            b.add(addr, val)
            return
        # Construye val por bits (duplicando y sumando 1): lineal en BF
        # estándar (también O(1) en bf2c) y mucho más rápida que la
        # construcción decimal cuando el valor es grande.
        bits = bin(val)[2:]
        b.add(addr, 1)
        for ch in bits[1:]:
            self.doble(addr)
            if ch == '1':
                b.add(addr, 1)

    def set_peq(self, addr, val):
        self.b.clear(addr)
        if val:
            self.b.add(addr, val)

    def copiar(self, dst, src):
        if dst == src:
            return
        b = self.b
        s0 = self.C['S0']
        b.clear(dst)
        b.clear(s0)
        b.copy(src, dst, s0)

    def sumar(self, dst, src):
        if dst == src:
            self.doble(dst)
            return
        s0 = self.C['S0']
        self.b.clear(s0)
        self.b.copy(src, dst, s0)

    def restar(self, dst, src):
        if dst == src:
            self.b.clear(dst)
            return
        self.copiar(self.C['S1'], src)
        s1 = self.C['S1']
        self.b.while_(s1, lambda: (self.b.sub(s1, 1), self.b.sub(dst, 1)))

    def sumar_const(self, dst, n):
        if n == 0:
            return
        if 0 < n <= 200:
            self.b.add(dst, n)
            return
        if n < 0:
            self.restar_const(dst, -n)
            return
        tmp = self.C['S2']
        self.poner(tmp, n)
        self.sumar(dst, tmp)
        self.b.clear(tmp)

    def restar_const(self, dst, n):
        if n == 0:
            return
        if n < 0:
            self.sumar_const(dst, -n)
            return
        if n <= 200:
            self.b.sub(dst, n)
            return
        tmp = self.C['S2']
        self.poner(tmp, n)
        self.restar(dst, tmp)
        self.b.clear(tmp)

    def doble(self, addr):
        s5 = self.C['S5']
        self.copiar(s5, addr)
        self.sumar(addr, s5)
        self.b.clear(s5)

    def doble_n(self, addr, n):
        for _ in range(n):
            self.doble(addr)

    def es_cero(self, a, out):
        s2 = self.C['S2']
        self.copiar(s2, a)
        self.poner(out, 1)
        self.b.if_(s2, lambda: self.b.clear(out))

    def no_cero(self, a, out):
        s3 = self.C['S3']
        self.es_cero(a, out)
        self.copiar(s3, out)
        self.es_cero(s3, out)

    def igual_const(self, a, val, out):
        s3 = self.C['S3']
        self.copiar(s3, a)
        self.restar_const(s3, val)
        self.es_cero(s3, out)
        self.b.clear(s3)

    def igual_celda(self, a, c, out):
        s3 = self.C['S3']
        s4 = self.C['S4']
        self.copiar(s3, a)
        self.copiar(s4, c)
        self.restar(s3, s4)
        self.es_cero(s3, out)
        self.b.clear(s3)
        self.b.clear(s4)

    def si(self, cond, body):
        """if cond != 0: body(); consume cond."""
        self.b.if_(cond, body)

    def si_cond(self, cond, body):
        """if cond != 0: body(); conserva cond."""
        f = self._fpush()
        self.no_cero(cond, f)
        self.b.if_(f, body)
        self._fpop(f)

    def si_cero(self, cond, body):
        """if cond == 0: body(); conserva cond."""
        f = self._fpush()
        self.es_cero(cond, f)
        self.b.if_(f, body)
        self._fpop(f)

    def si_celda(self, cond, si_body, no_body):
        f1 = self._fpush()
        f2 = self._fpush()
        self.no_cero(cond, f1)
        self.es_cero(cond, f2)
        self.b.if_(f1, si_body)
        self.b.if_(f2, no_body)
        self._fpop(f2)
        self._fpop(f1)

    def mientras(self, recomputar, body):
        f = self._fpush()
        recomputar(f)
        def paso():
            body()
            recomputar(f)
        self.b.while_(f, paso)
        self._fpop(f)

    def y_logico(self, a, b, out):
        f = self._fpush()
        self.poner(out, 0)
        self.no_cero(a, f)
        self.b.if_(f, lambda: self.no_cero(b, out))
        self._fpop(f)

    def o_logico(self, a, b, out):
        self.poner(out, 0)
        self.si_cond(a, lambda: self.poner(out, 1))
        self.si_cond(b, lambda: self.poner(out, 1))

    # -- aritmética con intrínsecos de indice.py -----------------------------
    def shift_der(self, val, sh, q, rem):
        assert 1 <= sh <= 16
        C = self.C
        indice.descomponer_pow2(
            self.b, anchor=C['ANC'], shift=sh, val=val, q=q, rem=rem,
            kcell=C['AR_K'], flag=C['AR_FL'], less=C['AR_L'], ge=C['AR_G'],
            t1=C['AR_T1'], t2=C['AR_T2'], t3=C['AR_T3'], t4=C['AR_T4'])

    def shift_izq(self, val, sh, out):
        assert 1 <= sh <= 16
        C = self.C
        indice.desplazar_izq_pow2(
            self.b, anchor=C['ANC'], shift=sh, val=val, out=out,
            kcell=C['DZ_K'], t1=C['DZ_T'])

    def mask32(self, v):
        C = self.C
        self.shift_der(v, 16, C['C_Q'], C['C_R'])
        self.shift_der(C['C_Q'], 16, C['C_H'], C['C_TMP'])
        self.shift_izq(C['C_TMP'], 16, C['C_H'])
        self.sumar(C['C_R'], C['C_H'])
        self.copiar(v, C['C_R'])

    def campo(self, v, sh, width, out):
        """out = (v >> sh) & ((1 << width) - 1); 0<=sh,width<=16."""
        C = self.C
        if sh:
            self.shift_der(v, sh, C['C_Q'], C['C_R'])
            src = C['C_Q']
        else:
            self.copiar(C['C_Q'], v)
            src = C['C_Q']
        self.shift_der(src, width, C['C_H'], C['C_TMP'])
        self.copiar(out, C['C_TMP'])

    def sumar_campo(self, dst, v, sh, width, pos):
        C = self.C
        self.campo(v, sh, width, C['C_TMP2'])
        if pos:
            self.shift_izq(C['C_TMP2'], pos, C['C_TMP'])
            self.sumar(dst, C['C_TMP'])
        else:
            self.sumar(dst, C['C_TMP2'])

    def sumar_bit(self, dst, bitcell, pos):
        if pos == 0:
            self.sumar(dst, bitcell)
            return
        C = self.C
        self.shift_izq(bitcell, pos, C['C_TMP'])
        self.sumar(dst, C['C_TMP'])

    def lt16(self, a, b, out):
        """out = 1 si a < b; a,b < 2^16; O(1) en bf2c."""
        C = self.C
        self.copiar(C['L_T'], a)
        self.sumar_const(C['L_T'], 65536)
        self.restar(C['L_T'], b)
        self.shift_der(C['L_T'], 16, C['L_Q'], C['L_R'])
        self.es_cero(C['L_Q'], out)

    def lt_const16(self, a, k, out):
        C = self.C
        if k <= 0:
            self.poner(out, 0)
            return
        if k >= 65536:
            self.poner(out, 1)
            return
        self.copiar(C['L_T'], a)
        self.sumar_const(C['L_T'], 65536 - k)
        self.shift_der(C['L_T'], 16, C['L_Q'], C['L_R'])
        self.es_cero(C['L_Q'], out)

    def lt32(self, a, b, out):
        """out = 1 si a < b (sin signo, a,b < 2^32)."""
        C = self.C
        self.shift_der(a, 16, C['M_AHI'], C['M_ALO'])
        self.shift_der(b, 16, C['M_BHI'], C['M_BLO'])
        self.lt16(C['M_AHI'], C['M_BHI'], C['M_LTHI'])
        self.igual_celda(C['M_AHI'], C['M_BHI'], C['M_EQHI'])
        self.lt16(C['M_ALO'], C['M_BLO'], C['M_LTLO'])
        self.copiar(out, C['M_LTHI'])
        self.si(C['M_EQHI'], lambda: self.copiar(out, C['M_LTLO']))

    def lt_const(self, a, k, out):
        C = self.C
        if k <= 0:
            self.poner(out, 0)
        elif k >= 0x100000000:
            self.poner(out, 1)
        else:
            self.poner(C['M_K'], k)
            self.lt32(a, C['M_K'], out)

    def le_const(self, a, k, out):
        self.lt_const(a, k + 1, out)

    # -- acceso a buffers y matrices -----------------------------------------
    def arr_leer(self, nombre, idx, out):
        C = self.C
        indice.leer_idx(self.b, corredor=C['COR'][nombre],
                        base=C['B'][nombre], idx=idx, out=out,
                        tmp=C['ARRTMP'][nombre])

    def arr_escribir(self, nombre, idx, val):
        C = self.C
        indice.escribir_idx(self.b, corredor=C['COR'][nombre],
                            base=C['B'][nombre], idx=idx, val=val,
                            tmp=C['ARRTMP'][nombre])

    def ctx_leer(self, idx_cell, out):
        C = self.C
        self.copiar(C['CTX_IDX_S'], idx_cell)
        indice.leer_idx(self.b, corredor=C['COR']['CTX'],
                        base=C['B']['CTX'], idx=C['CTX_IDX_S'],
                        out=C['CTX_OUT_S'], tmp=C['ARRTMP']['CTX'])
        self.copiar(out, C['CTX_OUT_S'])

    def ctx_escribir(self, idx_cell, val):
        C = self.C
        self.copiar(C['CTX_IDX_S'], idx_cell)
        self.copiar(C['CTX_VAL_S'], val)
        indice.escribir_idx(self.b, corredor=C['COR']['CTX'],
                            base=C['B']['CTX'], idx=C['CTX_IDX_S'],
                            val=C['CTX_VAL_S'], tmp=C['ARRTMP']['CTX'])

    def buf_leer(self, basebuf, idx, out):
        b = self.b
        C = self.C
        R = C['R']
        tmp = C['R_TMP']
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

    def buf_escribir(self, basebuf, idx, val):
        b = self.b
        C = self.C
        R = C['R']
        tmp = C['R_TMP']
        K = basebuf - R - 1
        b.clear(tmp)
        b.clear(R)
        b.copy(idx, R, tmp)
        b.add(R, 1)
        b.clear(R + 2)
        b.copy(val, R + 2, tmp)
        b.at(R)
        b.emit(indice._escritura_der(K))

    def src_leer(self, idx, out):
        self.buf_leer(self.src, idx, out)

    def dst_escribir(self, idx, val):
        self.buf_escribir(self.dst, idx, val)

    def init_tabla(self, nombre, valores):
        C = self.C
        tam = C['N'][nombre]
        assert len(valores) == tam, (nombre, len(valores), tam)
        base = C['B'][nombre]
        tmp = base + 2
        for i in range(tam):
            addr = base - i
            v = int(valores[i])
            C['S0'] = C['S0']  # sin efecto
            self._poner_local(addr, v, tmp)

    def _poner_local(self, addr, val, tmp):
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
        b.clear(tmp)

    # -- utilidades de lectura del stream ------------------------------------
    def leer_byte_cur(self, cur_addr, out):
        """out = src[cur_addr]; no modifica cur_addr."""
        self.src_leer(cur_addr, out)

    def leer_u32_cur(self, cur_addr, out):
        C = self.C
        self.poner(out, 0)
        for _ in range(4):
            self.src_leer(cur_addr, C['TMPB'])
            self.sumar_const(cur_addr, 1)
            self.doble_n(out, 8)
            self.sumar(out, C['TMPB'])

    def leer_u32_pos(self, out):
        """out = u32 BE en src[POS]; POS += 4."""
        C = self.C
        self.poner(out, 0)
        for _ in range(4):
            self.src_leer(C['POS'], C['TMPB'])
            self.sumar_const(C['POS'], 1)
            self.doble_n(out, 8)
            self.sumar(out, C['TMPB'])

    def marcar_error(self, code):
        self.poner(self.C['ERR'], code)

    def error_stop(self, code):
        self.marcar_error(code)
        self.copiar(self.C['POS'], self.src_len)

    def ok_rest(self, minimo, ok_body, code):
        """rest = src_len - POS; si rest >= minimo -> ok_body; si no error."""
        C = self.C
        self.copiar(C['REST'], self.src_len)
        self.restar(C['REST'], C['POS'])
        self.lt_const(C['REST'], minimo, C['TMPF'])
        self.si_celda(C['TMPF'], lambda: self.error_stop(code), ok_body)

    # -- MQ T.88 -------------------------------------------------------------
    def mq_get_word(self):
        """MQ_WORD/ MQ_CNT = get_word(MQ_OFF) sobre [MQ_BASE, MQ_BASE+MQ_LEN)."""
        C = self.C
        self.lt32(C['MQ_OFF'], C['MQ_LEN'], C['MQ_LT'])
        self.poner(C['MQ_REM'], 0)
        def calc_rem():
            self.copiar(C['MQ_REM'], C['MQ_LEN'])
            self.restar(C['MQ_REM'], C['MQ_OFF'])
        self.si(C['MQ_LT'], calc_rem)
        self.poner(C['MQ_CNT'], 4)
        self.lt_const(C['MQ_REM'], 4, C['MQ_FLAG'])
        self.si(C['MQ_FLAG'], lambda: self.copiar(C['MQ_CNT'], C['MQ_REM']))
        self.poner(C['MQ_WORD'], 0)
        self.copiar(C['MQ_REST'], C['MQ_CNT'])
        self.copiar(C['MQ_PTR'], C['MQ_BASE'])
        self.sumar(C['MQ_PTR'], C['MQ_OFF'])
        def paso():
            self.src_leer(C['MQ_PTR'], C['BYTE'])
            self.sumar_const(C['MQ_PTR'], 1)
            self.doble_n(C['MQ_WORD'], 8)
            self.sumar(C['MQ_WORD'], C['BYTE'])
            self.restar_const(C['MQ_REST'], 1)
        self.b.while_(C['MQ_REST'], paso)
        # alinear a la izquierda los bytes leídos (Python: v <<= 8*(4-cnt))
        for k, sh in ((1, 24), (2, 16), (3, 8)):
            self.igual_const(C['MQ_CNT'], k, C['MQ_FLAG'])
            def alinea(sh=sh):
                self.doble_n(C['MQ_WORD'], sh)
            self.si(C['MQ_FLAG'], alinea)

    def _mq_c_suma(self, const_add):
        C = self.C
        self.sumar_const(C['MQ_C'], const_add)
        self.mask32(C['MQ_C'])

    def _mq_c_add_sub(self, const_add, val, sh):
        C = self.C
        self.sumar_const(C['MQ_C'], const_add)
        self.shift_izq(val, sh, C['TMPA'])
        self.restar(C['MQ_C'], C['TMPA'])
        self.mask32(C['MQ_C'])

    def _bytein_normal_fin(self):
        C = self.C
        # B = NW >> 24
        self.shift_der(C['MQ_NW'], 16, C['C_Q'], C['C_R'])
        self.shift_der(C['C_Q'], 8, C['C_H'], C['C_TMP'])
        self.copiar(C['MQ_B'], C['C_H'])
        self._mq_c_add_sub(0xFF00, C['MQ_B'], 8)
        self.set_peq(C['MQ_CT'], 8)

    def _bytein_eof(self):
        C = self.C
        self.poner(C['MQ_NW'], 0xFF900000)
        self.set_peq(C['MQ_NWB'], 2)
        self._mq_c_suma(0xFF00)
        self.set_peq(C['MQ_CT'], 8)

    def _bytein_carga_normal(self):
        C = self.C
        self.mq_get_word()
        self.copiar(C['MQ_NW'], C['MQ_WORD'])
        self.copiar(C['MQ_NWB'], C['MQ_CNT'])
        # if CNT == 0 -> EOF else OFF += CNT; normal_fin
        self.es_cero(C['MQ_CNT'], C['MQ_FLAG'])
        def tras():
            self.sumar(C['MQ_OFF'], C['MQ_CNT'])
            self._bytein_normal_fin()
        self.si_celda(C['MQ_FLAG'], self._bytein_eof, tras)

    def _bytein_no_ff(self):
        C = self.C
        self.shift_izq(C['MQ_NW'], 8, C['TMPA'])
        self.mask32(C['TMPA'])
        self.copiar(C['MQ_NW'], C['TMPA'])
        self.restar_const(C['MQ_NWB'], 1)
        self.es_cero(C['MQ_NWB'], C['MQ_FLAG'])
        self.si_celda(C['MQ_FLAG'], self._bytein_carga_normal,
                      self._bytein_normal_fin)

    def _bytein_ff(self):
        C = self.C
        self.lt_const(C['MQ_NWB'], 2, C['MQ_FLAG'])
        self.si_celda(C['MQ_FLAG'], self._bytein_ff_corto,
                      self._bytein_ff_largo)

    def _bytein_ff_corto(self):
        C = self.C
        self.mq_get_word()
        self.copiar(C['MQ_NW'], C['MQ_WORD'])
        self.copiar(C['MQ_NWB'], C['MQ_CNT'])
        self.es_cero(C['MQ_CNT'], C['MQ_FLAG'])
        def tras():
            self.sumar(C['MQ_OFF'], C['MQ_CNT'])
            # B1 = NW >> 24
            self.shift_der(C['MQ_NW'], 16, C['C_Q'], C['C_R'])
            self.shift_der(C['C_Q'], 8, C['C_H'], C['C_TMP'])
            self.copiar(C['MQ_B1'], C['C_H'])
            # B1 > 0x8F  <=>  not (B1 < 0x90)
            self.lt_const(C['MQ_B1'], 0x90, C['MQ_TMP'])
            def mayor():
                self.set_peq(C['MQ_CT'], 8)
                # NW = 0xFF000000 | (NW >> 8)
                self.shift_der(C['MQ_NW'], 8, C['C_Q'], C['C_R'])
                self.sumar_const(C['C_Q'], 0xFF000000)
                self.copiar(C['MQ_NW'], C['C_Q'])
                self.set_peq(C['MQ_NWB'], 2)
                self.restar_const(C['MQ_OFF'], 1)
            def menor():
                self._mq_c_add_sub(0xFE00, C['MQ_B1'], 9)
                self.set_peq(C['MQ_CT'], 7)
            self.si_celda(C['MQ_TMP'], menor, mayor)
        self.si_celda(C['MQ_FLAG'], self._bytein_eof, tras)

    def _bytein_ff_largo(self):
        C = self.C
        # B1 = (NW >> 16) & 0xFF
        self.shift_der(C['MQ_NW'], 16, C['C_Q'], C['C_R'])
        self.shift_der(C['C_Q'], 8, C['C_H'], C['C_TMP'])
        self.copiar(C['MQ_B1'], C['C_TMP'])
        self.lt_const(C['MQ_B1'], 0x90, C['MQ_TMP'])
        def mayor():
            self.set_peq(C['MQ_CT'], 8)
        def menor():
            self.restar_const(C['MQ_NWB'], 1)
            self.shift_izq(C['MQ_NW'], 8, C['TMPA'])
            self.mask32(C['TMPA'])
            self.copiar(C['MQ_NW'], C['TMPA'])
            self._mq_c_add_sub(0xFE00, C['MQ_B1'], 9)
            self.set_peq(C['MQ_CT'], 7)
        self.si_celda(C['MQ_TMP'], menor, mayor)

    def mq_bytein(self):
        C = self.C
        self.shift_der(C['MQ_NW'], 16, C['C_Q'], C['C_R'])
        self.shift_der(C['C_Q'], 8, C['C_H'], C['C_TMP'])
        self.copiar(C['MQ_B'], C['C_H'])
        self.igual_const(C['MQ_B'], 0xFF, C['MQ_FLAG'])
        self.si_celda(C['MQ_FLAG'], self._bytein_ff, self._bytein_no_ff)

    def mq_init(self):
        C = self.C
        self.poner(C['MQ_OFF'], 0)
        self.mq_get_word()
        self.copiar(C['MQ_NW'], C['MQ_WORD'])
        self.copiar(C['MQ_NWB'], C['MQ_CNT'])
        self.copiar(C['MQ_OFF'], C['MQ_CNT'])
        self.es_cero(C['MQ_CNT'], C['MQ_FLAG'])
        self.si(C['MQ_FLAG'], lambda: (
            self.poner(C['MQ_NW'], 0xFF900000),
            self.set_peq(C['MQ_NWB'], 2)))
        # C = (~(NW >> 8)) & 0xFF0000 = (0xFF - (NW >> 24)) << 16
        self.shift_der(C['MQ_NW'], 16, C['C_Q'], C['C_R'])
        self.shift_der(C['C_Q'], 8, C['C_H'], C['C_TMP'])
        # B = NW>>24 = C_H ; C = (255 - B) << 16
        self.poner(C['TMPA'], 255)
        self.restar(C['TMPA'], C['C_H'])
        self.shift_izq(C['TMPA'], 16, C['TMPB'])
        self.copiar(C['MQ_C'], C['TMPB'])
        self.poner(C['MQ_A'], 0x8000)
        self.set_peq(C['MQ_CT'], 0)
        self.mq_bytein()
        self.shift_izq(C['MQ_C'], 7, C['TMPA'])
        self.mask32(C['TMPA'])
        self.copiar(C['MQ_C'], C['TMPA'])
        self.restar_const(C['MQ_CT'], 7)
        self.poner(C['MQ_A'], 0x8000)

    def mq_renorm(self):
        C = self.C
        self.poner(C['MQ_REN'], 1)
        def paso():
            # si CT == 0 llama a bytein (sin usar una celda de control compartida)
            f = self._fpush()
            self.es_cero(C['MQ_CT'], f)
            self.b.if_(f, self.mq_bytein)
            self._fpop(f)
            self.doble(C['MQ_A'])
            self.shift_izq(C['MQ_C'], 1, C['TMPA'])
            self.mask32(C['TMPA'])
            self.copiar(C['MQ_C'], C['TMPA'])
            self.restar_const(C['MQ_CT'], 1)
            self.shift_der(C['MQ_A'], 15, C['C_Q'], C['C_R'])
            self.es_cero(C['C_Q'], C['MQ_REN'])
        self.b.while_(C['MQ_REN'], paso)

    def _ctx_actualiza_mps(self, idx_cell):
        C = self.C
        self.shift_izq(C['CTX_MPS'], 7, C['TMPA'])
        self.sumar(C['TMPA'], C['CTX_NMPS'])
        self.copiar(C['CTX_NEW'], C['TMPA'])
        self.poner(C['MQ_ESCRIBE'], 1)

    def _ctx_actualiza_lps(self, idx_cell):
        C = self.C
        self.es_cero(C['CTX_SW'], C['MQ_T2'])
        def sw0():
            self.copiar(C['CTX_NEW'], C['CTX_MPS'])
        def sw1():
            self.poner(C['CTX_NEW'], 1)
            self.restar(C['CTX_NEW'], C['CTX_MPS'])
        self.si_celda(C['MQ_T2'], sw0, sw1)
        self.shift_izq(C['CTX_NEW'], 7, C['TMPA'])
        self.sumar(C['TMPA'], C['CTX_NLPS'])
        self.copiar(C['CTX_NEW'], C['TMPA'])
        self.poner(C['MQ_ESCRIBE'], 1)

    def _poner_d(self, out_bit, es_mps):
        C = self.C
        if es_mps:
            self.copiar(out_bit, C['CTX_MPS'])
        else:
            self.poner(C['TMPA'], 1)
            self.restar(C['TMPA'], C['CTX_MPS'])
            self.copiar(out_bit, C['TMPA'])

    def mq_decode(self, idx_cell, out_bit):
        """Decodifica un bit MQ con contexto idx_cell -> out_bit (0/1)."""
        C = self.C
        self.copiar(C['CTX_IDX_S'], idx_cell)
        indice.leer_idx(self.b, corredor=C['COR']['CTX'],
                        base=C['B']['CTX'], idx=C['CTX_IDX_S'],
                        out=C['CTX_OUT_S'], tmp=C['ARRTMP']['CTX'])
        self.copiar(C['CTX_CX'], C['CTX_OUT_S'])
        self.shift_der(C['CTX_CX'], 7, C['C_Q'], C['C_R'])
        self.copiar(C['CTX_MPS'], C['C_Q'])
        self.copiar(C['CTX_EST'], C['C_R'])
        self.lt_const(C['CTX_EST'], 47, C['TMPF'])
        self.si_celda(C['TMPF'], lambda: None,
                      lambda: self.poner(C['CTX_EST'], 46))
        self.arr_leer('QE', C['CTX_EST'], C['CTX_QE'])
        self.arr_leer('NMPS', C['CTX_EST'], C['CTX_NMPS'])
        self.arr_leer('NLPS', C['CTX_EST'], C['CTX_NLPS'])
        self.arr_leer('SWITCH', C['CTX_EST'], C['CTX_SW'])
        self.restar(C['MQ_A'], C['CTX_QE'])
        self.shift_der(C['MQ_C'], 16, C['C_Q'], C['C_R'])
        self.lt16(C['C_Q'], C['MQ_A'], C['MQ_CND'])
        self.lt16(C['MQ_A'], C['CTX_QE'], C['MQ_AQ'])
        self.shift_der(C['MQ_A'], 15, C['C_Q'], C['C_R'])
        self.copiar(C['MQ_Q15'], C['C_Q'])
        self.poner(C['MQ_REN'], 0)
        self.poner(C['MQ_ESCRIBE'], 0)

        def b1_lps_fn():
            self._poner_d(out_bit, False)
            self._ctx_actualiza_lps(idx_cell)
            self.poner(C['MQ_REN'], 1)

        def b1_mps_fn():
            self._poner_d(out_bit, True)
            self._ctx_actualiza_mps(idx_cell)
            self.poner(C['MQ_REN'], 1)

        def rama1():
            self.es_cero(C['MQ_Q15'], C['MQ_TMP'])
            def bit_clear():
                self.si_celda(C['MQ_AQ'], b1_lps_fn, b1_mps_fn)
            def bit_set():
                self._poner_d(out_bit, True)
            self.si_celda(C['MQ_TMP'], bit_clear, bit_set)

        def rama2():
            self.shift_izq(C['MQ_A'], 16, C['TMPA'])
            self.restar(C['MQ_C'], C['TMPA'])
            self.mask32(C['MQ_C'])
            self.copiar(C['MQ_A'], C['CTX_QE'])
            def a_lt_qe():
                self._poner_d(out_bit, True)
                self._ctx_actualiza_mps(idx_cell)
            def a_ge_qe():
                self._poner_d(out_bit, False)
                self._ctx_actualiza_lps(idx_cell)
            self.si_celda(C['MQ_AQ'], a_lt_qe, a_ge_qe)
            self.poner(C['MQ_REN'], 1)

        self.si_celda(C['MQ_CND'], rama1, rama2)
        def escribe_ctx():
            self.copiar(C['CTX_VAL_S'], C['CTX_NEW'])
            indice.escribir_idx(self.b, corredor=C['COR']['CTX'],
                                base=C['B']['CTX'], idx=C['CTX_IDX_S'],
                                val=C['CTX_VAL_S'], tmp=C['ARRTMP']['CTX'])
        self.si(C['MQ_ESCRIBE'], escribe_ctx)
        self.si(C['MQ_REN'], self.mq_renorm)

    # -- imagen vecina (plantilla 0) -----------------------------------------
    def get_img(self, gx, gy, out):
        """out = píxel de REG en (PIX_X+gx, PIX_Y+gy); gx,gy con bias +128."""
        C = self.C
        self.poner(out, 0)
        self.copiar(C['GI_VX'], C['PIX_X'])
        self.sumar(C['GI_VX'], gx)
        self.lt_const(C['GI_VX'], 128, C['TMPF'])
        def x_ok():
            self.restar_const(C['GI_VX'], 128)
            self.lt32(C['GI_VX'], C['RW'], C['TMPF2'])
            def x_dentro():
                self.copiar(C['GI_VY'], C['PIX_Y'])
                self.sumar(C['GI_VY'], gy)
                self.lt_const(C['GI_VY'], 128, C['TMPF'])
                def y_ok():
                    self.restar_const(C['GI_VY'], 128)
                    self.lt32(C['GI_VY'], C['RH'], C['TMPF2'])
                    def y_dentro():
                        self.arr_leer('ROWMAP', C['GI_VY'], C['GI_ROWOFF'])
                        self.shift_der(C['GI_VX'], 3, C['C_Q'], C['C_R'])
                        self.copiar(C['GI_BIT'], C['C_R'])
                        self.copiar(C['GI_IDX'], C['GI_ROWOFF'])
                        self.sumar(C['GI_IDX'], C['C_Q'])
                        self.arr_leer('REG', C['GI_IDX'], C['GI_BYTE'])
                        self.shift_izq(C['GI_BYTE'], 3, C['C_TMP'])
                        self.sumar(C['C_TMP'], C['GI_BIT'])
                        self.arr_leer('BITVAL', C['C_TMP'], out)
                    self.si_celda(C['TMPF2'], y_dentro, lambda: None)
                self.si_celda(C['TMPF'], lambda: None, y_ok)
            self.si_celda(C['TMPF2'], x_dentro, lambda: None)
        self.si_celda(C['TMPF'], lambda: None, x_ok)

    def _inicializar_region_buffers(self):
        """Limpia REG y ROWMAP para una región; deja CTX a cero."""
        C = self.C
        # REG[0..RBYTES) = 0
        self.poner(C['TMPK'], 0)
        self.poner(C['OUT_I'], 0)
        self.copiar(C['TMPI'], C['RBYTES'])
        def limpia_reg():
            self.arr_escribir('REG', C['OUT_I'], C['TMPK'])
            self.sumar_const(C['OUT_I'], 1)
            self.restar_const(C['TMPI'], 1)
        self.b.while_(C['TMPI'], limpia_reg)
        # ROWMAP[y] = y*RSTRIDE
        self.poner(C['OUT_I'], 0)
        self.poner(C['ROW_OFF'], 0)
        self.copiar(C['TMPI'], C['RH'])
        def llena_rowmap():
            self.arr_escribir('ROWMAP', C['OUT_I'], C['ROW_OFF'])
            self.sumar(C['ROW_OFF'], C['RSTRIDE'])
            self.sumar_const(C['OUT_I'], 1)
            self.restar_const(C['TMPI'], 1)
        self.b.while_(C['TMPI'], llena_rowmap)
        # CTX[0..65536) = 0.  Al empezar el trabajo la zona work está a cero
        # (contrato), así que la primera región puede saltarse el barrido;
        # las regiones siguientes sí deben limpiar los contextos.
        def limpia_ctx():
            self.poner(C['CTX_IDX_S'], 0)
            self.poner(C['CTX_VAL_S'], 0)
            self.poner(C['TMPI'], 65536)
            def paso_ctx():
                indice.escribir_idx(self.b, corredor=C['COR']['CTX'],
                                    base=C['B']['CTX'],
                                    idx=C['CTX_IDX_S'],
                                    val=C['CTX_VAL_S'],
                                    tmp=C['ARRTMP']['CTX'])
                self.sumar_const(C['CTX_IDX_S'], 1)
                self.restar_const(C['TMPI'], 1)
            self.b.while_(C['TMPI'], paso_ctx)
        self.si_cond(C['CTX_USADO'], limpia_ctx)
        self.poner(C['CTX_USADO'], 1)

    def _init_fila(self):
        """Prepara pd/ppd/pline_idx al principio de cada fila (y=PIX_Y)."""
        C = self.C
        self.poner(C['HAY_PREV'], 0)
        self.poner(C['HAY_PP'], 0)
        self.poner(C['PD'], 0)
        self.poner(C['PPD'], 0)
        self.poner(C['PLINE_IDX'], 0)
        self.poner(C['PPLINE_IDX'], 0)
        self.lt_const(C['PIX_Y'], 1, C['TMPF'])
        def hay_prev():
            self.poner(C['HAY_PREV'], 1)
            self.copiar(C['PREV_OFF'], C['ROW_OFF'])
            self.restar(C['PREV_OFF'], C['RSTRIDE'])
            self.lt_const(C['PIX_Y'], 2, C['TMPF'])
            def hay_pp():
                self.poner(C['HAY_PP'], 1)
                self.copiar(C['PP_OFF'], C['PREV_OFF'])
                self.restar(C['PP_OFF'], C['RSTRIDE'])
            self.si_celda(C['TMPF'], lambda: None, hay_pp)
        self.si_celda(C['TMPF'], lambda: None, hay_prev)
        # cargar pd/ppd de filas previas
        def carga_pd():
            self.arr_leer('REG', C['PREV_OFF'], C['TMPB'])
            self.shift_izq(C['TMPB'], 8, C['TMPA'])
            self.copiar(C['PD'], C['TMPA'])
            self.lt_const(C['RW'], 9, C['TMPF'])
            def solo_uno():
                self.set_peq(C['PLINE_IDX'], 1)
            def dos():
                self.copiar(C['TMPA'], C['PREV_OFF'])
                self.sumar_const(C['TMPA'], 1)
                self.arr_leer('REG', C['TMPA'], C['TMPB2'])
                self.sumar(C['PD'], C['TMPB2'])
                self.set_peq(C['PLINE_IDX'], 2)
            self.si_celda(C['TMPF'], solo_uno, dos)
        def carga_ppd():
            self.arr_leer('REG', C['PP_OFF'], C['TMPB'])
            self.shift_izq(C['TMPB'], 8, C['TMPA'])
            self.copiar(C['PPD'], C['TMPA'])
            self.lt_const(C['RW'], 9, C['TMPF'])
            def solo_uno():
                self.set_peq(C['PPLINE_IDX'], 1)
            def dos():
                self.copiar(C['TMPA'], C['PP_OFF'])
                self.sumar_const(C['TMPA'], 1)
                self.arr_leer('REG', C['TMPA'], C['TMPB2'])
                self.sumar(C['PPD'], C['TMPB2'])
                self.set_peq(C['PPLINE_IDX'], 2)
            self.si_celda(C['TMPF'], solo_uno, dos)
        self.si_cond(C['HAY_PREV'], carga_pd)
        self.si_cond(C['HAY_PP'], carga_ppd)

    def _decodir_region_arit(self):
        C = self.C
        self.copiar(C['MQ_BASE'], C['BODY_OFF'])
        self.copiar(C['MQ_LEN'], C['BODY_LEN'])
        self._inicializar_region_buffers()
        self.mq_init()
        self.poner(C['PIX_Y'], 0)
        self.copiar(C['ROW_REST'], C['RH'])
        self.poner(C['ROW_OFF'], 0)
        def fila():
            self._init_fila()
            self.poner(C['PIX_X'], 0)
            self.copiar(C['PIX_REST'], C['RW'])
            self.copiar(C['BYTE_OFF'], C['ROW_OFF'])
            self.poner(C['BITPOS'], 0)
            self.poner(C['OUTBYTE'], 0)
            self.set_peq(C['BITS_REST'], 8)
            def pixel():
                # CONTEXTO plantilla 0
                self.poner(C['CONTEXTO'], 0)
                self.sumar_campo(C['CONTEXTO'], C['OUTBYTE'], 0, 4, 0)
                self.get_img(C['GB0'], C['GB1'], C['TMPB'])
                self.sumar_bit(C['CONTEXTO'], C['TMPB'], 4)
                self.sumar_campo(C['CONTEXTO'], C['PD'], 13, 5, 5)
                self.get_img(C['GB2'], C['GB3'], C['TMPB'])
                self.sumar_bit(C['CONTEXTO'], C['TMPB'], 10)
                self.get_img(C['GB4'], C['GB5'], C['TMPB'])
                self.sumar_bit(C['CONTEXTO'], C['TMPB'], 11)
                self.sumar_campo(C['CONTEXTO'], C['PPD'], 14, 3, 12)
                self.get_img(C['GB6'], C['GB7'], C['TMPB'])
                self.sumar_bit(C['CONTEXTO'], C['TMPB'], 15)
                self.mq_decode(C['CONTEXTO'], C['BIT'])
                # out_byte = ((out_byte<<1)|bit) & 0xFF
                self.shift_izq(C['OUTBYTE'], 1, C['TMPA'])
                self.sumar(C['TMPA'], C['BIT'])
                self.shift_der(C['TMPA'], 8, C['C_Q'], C['C_R'])
                self.copiar(C['OUTBYTE'], C['C_R'])
                # si BIT: poner bit en REG[BYTE_OFF]
                def bit_uno():
                    self.arr_leer('REG', C['BYTE_OFF'], C['TMPB'])
                    self.arr_leer('MASKPOS', C['BITPOS'], C['TMPB2'])
                    self.sumar(C['TMPB'], C['TMPB2'])
                    self.arr_escribir('REG', C['BYTE_OFF'], C['TMPB'])
                self.si(C['BIT'], bit_uno)
                # pd/ppd << 1
                self.doble(C['PD'])
                self.doble(C['PPD'])
                # bitpos / byte_off
                self.sumar_const(C['BITPOS'], 1)
                self.igual_const(C['BITPOS'], 8, C['TMPF'])
                def cierra_byte():
                    self.poner(C['BITPOS'], 0)
                    self.sumar_const(C['BYTE_OFF'], 1)
                self.si(C['TMPF'], cierra_byte)
                # bits_rest
                self.restar_const(C['BITS_REST'], 1)
                self.es_cero(C['BITS_REST'], C['TMPF'])
                def reinicia_bits():
                    self.set_peq(C['BITS_REST'], 8)
                    # if x+9 < RW and HAY_PREV:
                    self.copiar(C['TMPA'], C['PIX_X'])
                    self.sumar_const(C['TMPA'], 9)
                    self.lt32(C['TMPA'], C['RW'], C['TMPF'])
                    def append():
                        # pline
                        self.lt32(C['PLINE_IDX'], C['RSTRIDE'], C['TMPF2'])
                        def lee_pd():
                            self.copiar(C['TMPA'], C['PREV_OFF'])
                            self.sumar(C['TMPA'], C['PLINE_IDX'])
                            self.arr_leer('REG', C['TMPA'], C['TMPB'])
                            self.sumar(C['PD'], C['TMPB'])
                        self.si(C['TMPF2'], lee_pd)
                        self.sumar_const(C['PLINE_IDX'], 1)
                        def append_pp():
                            self.lt32(C['PPLINE_IDX'], C['RSTRIDE'], C['TMPF2'])
                            def lee_pp():
                                self.copiar(C['TMPA'], C['PP_OFF'])
                                self.sumar(C['TMPA'], C['PPLINE_IDX'])
                                self.arr_leer('REG', C['TMPA'], C['TMPB'])
                                self.sumar(C['PPD'], C['TMPB'])
                            self.si(C['TMPF2'], lee_pp)
                            self.sumar_const(C['PPLINE_IDX'], 1)
                        self.si_cond(C['HAY_PP'], append_pp)
                    self.si_celda(C['TMPF'], lambda: self.si_cond(C['HAY_PREV'], append), lambda: None)
                self.si(C['TMPF'], reinicia_bits)
                # x++
                self.sumar_const(C['PIX_X'], 1)
                self.restar_const(C['PIX_REST'], 1)
            self.b.while_(C['PIX_REST'], pixel)
            # fin fila
            self.sumar(C['ROW_OFF'], C['RSTRIDE'])
            self.sumar_const(C['PIX_Y'], 1)
            self.restar_const(C['ROW_REST'], 1)
        self.b.while_(C['ROW_REST'], fila)

    # -- composición sobre la página -----------------------------------------
    def clipear(self, coord, reg_dim, page_dim, s0, s1, d0, ok):
        """Recorta una coordenada con signo (u32) a la página.

        Deja s0..s1 rango de origen, d0 coordenada destino inicial y ok=1
        si hay intersección.
        """
        C = self.C
        self.poner(ok, 0)
        self.lt_const(coord, 0x80000000, C['TMPF'])
        def vacio():
            self.poner(s0, 0)
            self.poner(s1, 0)
            self.poner(d0, 0)
            self.poner(ok, 0)
        def no_neg():
            self.copiar(C['CLIP_MAG'], coord)
            self.lt32(C['CLIP_MAG'], page_dim, C['CLIP_OK'])
            def valido():
                self.poner(s0, 0)
                self.copiar(d0, C['CLIP_MAG'])
                self.copiar(C['CLIP_AVAIL'], page_dim)
                self.restar(C['CLIP_AVAIL'], C['CLIP_MAG'])
                self.lt32(reg_dim, C['CLIP_AVAIL'], C['TMPF2'])
                def si_menor():
                    self.copiar(s1, reg_dim)
                def si_mayor():
                    self.copiar(s1, C['CLIP_AVAIL'])
                self.si_celda(C['TMPF2'], si_menor, si_mayor)
                self.poner(ok, 1)
            self.si_celda(C['CLIP_OK'], valido, vacio)
        def neg():
            self.poner(C['TMPK'], 4294967296)
            self.copiar(C['CLIP_MAG'], C['TMPK'])
            self.restar(C['CLIP_MAG'], coord)
            self.lt32(C['CLIP_MAG'], reg_dim, C['CLIP_OK'])
            def valido():
                self.copiar(s0, C['CLIP_MAG'])
                self.poner(d0, 0)
                self.copiar(C['CLIP_MPLUS'], C['CLIP_MAG'])
                self.sumar(C['CLIP_MPLUS'], page_dim)
                self.lt32(reg_dim, C['CLIP_MPLUS'], C['TMPF2'])
                def si_menor():
                    self.copiar(s1, reg_dim)
                def si_mayor():
                    self.copiar(s1, C['CLIP_MPLUS'])
                self.si_celda(C['TMPF2'], si_menor, si_mayor)
                self.poner(ok, 1)
            self.si_celda(C['CLIP_OK'], valido, vacio)
        self.si_celda(C['TMPF'], no_neg, neg)

    def _nbit_operacion(self):
        """NBIT = SBIT op DBIT según ROP (0 OR,1 AND,2 XOR,3 XNOR,4 REPLACE)."""
        C = self.C
        def op_or():
            self.copiar(C['NBIT'], C['DBIT'])
            self.si_cond(C['SBIT'], lambda: self.poner(C['NBIT'], 1))
        def op_and():
            self.poner(C['NBIT'], 0)
            self.si_cond(C['DBIT'], lambda: self.copiar(C['NBIT'], C['SBIT']))
        def op_xor():
            self.copiar(C['NBIT'], C['DBIT'])
            def invierte():
                self.poner(C['TMPA'], 1)
                self.restar(C['TMPA'], C['NBIT'])
                self.copiar(C['NBIT'], C['TMPA'])
            self.si_cond(C['SBIT'], invierte)
        def op_xnor():
            op_xor()
            self.poner(C['TMPA'], 1)
            self.restar(C['TMPA'], C['NBIT'])
            self.copiar(C['NBIT'], C['TMPA'])
        def op_repl():
            self.copiar(C['NBIT'], C['SBIT'])
        def elige():
            self.igual_const(C['ROP'], 0, C['TMPF'])
            self.si_celda(C['TMPF'], op_or, no_or)
        def no_or():
            self.igual_const(C['ROP'], 1, C['TMPF'])
            self.si_celda(C['TMPF'], op_and, no_and)
        def no_and():
            self.igual_const(C['ROP'], 2, C['TMPF'])
            self.si_celda(C['TMPF'], op_xor, no_xor)
        def no_xor():
            self.igual_const(C['ROP'], 3, C['TMPF'])
            self.si_celda(C['TMPF'], op_xnor, op_repl)
        elige()

    def componer(self):
        C = self.C
        self.clipear(C['RX'], C['RW'], C['PAG_W'],
                     C['SX0'], C['SX1'], C['DX0'], C['CLIP_OK'])
        self.clipear(C['RY'], C['RH'], C['PAG_H'],
                     C['SY0'], C['SY1'], C['DY0'], C['CLIP_OK'])
        self.lt32(C['SX0'], C['SX1'], C['TMPF'])
        def hay_x():
            self.lt32(C['SY0'], C['SY1'], C['TMPF2'])
            def hay_y():
                # SRCBASE = SY0 * RSTRIDE
                self.poner(C['SRCBASE'], 0)
                self.copiar(C['SY'], C['SY0'])
                def mul_src():
                    self.sumar(C['SRCBASE'], C['RSTRIDE'])
                    self.restar_const(C['SY'], 1)
                self.b.while_(C['SY'], mul_src)
                # DSTBASE = DY0 * PAG_STRIDE
                self.poner(C['DSTBASE'], 0)
                self.copiar(C['DY'], C['DY0'])
                def mul_dst():
                    self.sumar(C['DSTBASE'], C['PAG_STRIDE'])
                    self.restar_const(C['DY'], 1)
                self.b.while_(C['DY'], mul_dst)
                self.copiar(C['CNTY'], C['SY1'])
                self.restar(C['CNTY'], C['SY0'])
                def fila_c():
                    self.copiar(C['SX'], C['SX0'])
                    self.copiar(C['DX'], C['DX0'])
                    self.copiar(C['CNTX'], C['SX1'])
                    self.restar(C['CNTX'], C['SX0'])
                    def pixel_c():
                        # bit de REG
                        self.shift_der(C['SX'], 3, C['C_Q'], C['C_R'])
                        self.copiar(C['TMPA'], C['C_R'])
                        self.copiar(C['SRC_IDX'], C['SRCBASE'])
                        self.sumar(C['SRC_IDX'], C['C_Q'])
                        self.arr_leer('REG', C['SRC_IDX'], C['SBYTE'])
                        self.shift_izq(C['SBYTE'], 3, C['C_TMP'])
                        self.sumar(C['C_TMP'], C['TMPA'])
                        self.arr_leer('BITVAL', C['C_TMP'], C['SBIT'])
                        # byte y bit destino
                        self.shift_der(C['DX'], 3, C['C_Q'], C['C_R'])
                        self.copiar(C['TMPB'], C['C_R'])
                        self.copiar(C['DST_IDX'], C['DSTBASE'])
                        self.sumar(C['DST_IDX'], C['C_Q'])
                        self.arr_leer('PAGE', C['DST_IDX'], C['DBYTE'])
                        self.shift_izq(C['DBYTE'], 3, C['C_TMP'])
                        self.sumar(C['C_TMP'], C['TMPB'])
                        self.arr_leer('BITVAL', C['C_TMP'], C['DBIT'])
                        self._nbit_operacion()
                        self.igual_celda(C['NBIT'], C['DBIT'], C['TMPI'])
                        def escribe():
                            self.arr_leer('MASKPOS', C['TMPB'], C['MASK'])
                            def pon():
                                self.sumar(C['DBYTE'], C['MASK'])
                            def quita():
                                self.restar(C['DBYTE'], C['MASK'])
                            self.si_celda(C['NBIT'], pon, quita)
                            self.arr_escribir('PAGE', C['DST_IDX'], C['DBYTE'])
                        self.si_celda(C['TMPI'], lambda: None, escribe)
                        self.sumar_const(C['SX'], 1)
                        self.sumar_const(C['DX'], 1)
                        self.restar_const(C['CNTX'], 1)
                    self.b.while_(C['CNTX'], pixel_c)
                    self.sumar(C['SRCBASE'], C['RSTRIDE'])
                    self.sumar(C['DSTBASE'], C['PAG_STRIDE'])
                    self.restar_const(C['CNTY'], 1)
                self.b.while_(C['CNTY'], fila_c)
            self.si_celda(C['TMPF2'], hay_y, lambda: None)
        self.si_celda(C['TMPF'], hay_x, lambda: None)

    # -- manejadores de segmentos --------------------------------------------
    def handler_skip(self):
        pass

    def handler_pagina(self):
        C = self.C
        self.lt_const(C['LEN'], 19, C['TMPF'])
        def parse():
            self.copiar(C['CUR'], C['DATA_OFF'])
            self.leer_u32_cur(C['CUR'], C['RW'])   # ancho
            self.leer_u32_cur(C['CUR'], C['RH'])   # alto
            self.sumar_const(C['CUR'], 8)          # xres, yres
            self.leer_byte_cur(C['CUR'], C['PFLAGS'])
            self.sumar_const(C['CUR'], 1)
            # bit 7 (color) -> no soportado
            self.campo(C['PFLAGS'], 7, 1, C['PF_BIT'])
            def color_mal():
                self.error_stop(JERR_NO_SOPORTADO)
            def ok_color():
                # ya hay página?
                def ya_vista():
                    self.error_stop(JERR_NO_SOPORTADO)
                def primera():
                    # alto != 0xFFFFFFFF (infinito)  <=>  (alto+1) mod 2^32 != 0
                    self.copiar(C['TMPA'], C['RH'])
                    self.sumar_const(C['TMPA'], 1)
                    self.mask32(C['TMPA'])
                    self.es_cero(C['TMPA'], C['TMPF'])
                    def alto_inf():
                        self.error_stop(JERR_NO_SOPORTADO)
                    def alto_finito():
                        # W>0 y H>0
                        self.lt_const(C['RW'], 1, C['TMPF'])
                        self.lt_const(C['RH'], 1, C['TMPF2'])
                        self.y_logico(C['TMPF'], C['TMPF2'], C['PF_BIT'])
                        def cero_mal():
                            self.error_stop(JERR_FORMATO)
                        def dims_ok():
                            # cotas: W <= 8*cap, H <= cap
                            self.le_const(C['RW'], self.cap * 8, C['TMPF'])
                            def w_mal():
                                self.error_stop(JERR_PRESUPUESTO)
                            def w_ok():
                                self.le_const(C['RH'], self.cap, C['TMPF'])
                                def h_mal():
                                    self.error_stop(JERR_PRESUPUESTO)
                                def h_ok():
                                    # stride = (W+7)>>3
                                    self.copiar(C['RSTRIDE'], C['RW'])
                                    self.sumar_const(C['RSTRIDE'], 7)
                                    self.shift_der(C['RSTRIDE'], 3, C['C_Q'], C['C_R'])
                                    self.copiar(C['RSTRIDE'], C['C_Q'])
                                    # RBYTES = stride * H
                                    self.poner(C['RBYTES'], 0)
                                    self.copiar(C['TMPA'], C['RH'])
                                    def mul():
                                        self.sumar(C['RBYTES'], C['RSTRIDE'])
                                        self.restar_const(C['TMPA'], 1)
                                    self.b.while_(C['TMPA'], mul)
                                    self.le_const(C['RBYTES'], self.cap, C['TMPF'])
                                    def bytes_mal():
                                        self.error_stop(JERR_PRESUPUESTO)
                                    def bytes_ok():
                                        self._fijar_pagina()
                                    self.si_celda(C['TMPF'], bytes_ok, bytes_mal)
                                self.si_celda(C['TMPF'], h_ok, h_mal)
                            self.si_celda(C['TMPF'], w_ok, w_mal)
                        self.si_celda(C['PF_BIT'], cero_mal, dims_ok)
                    self.si_celda(C['TMPF'], alto_inf, alto_finito)
                self.si_celda(C['PAG_VISTA'], ya_vista, primera)
            self.si_celda(C['PF_BIT'], color_mal, ok_color)
        self.si_celda(C['TMPF'], lambda: self.error_stop(JERR_FORMATO), parse)

    def _fijar_pagina(self):
        C = self.C
        self.copiar(C['PAG_W'], C['RW'])
        self.copiar(C['PAG_H'], C['RH'])
        self.copiar(C['PAG_STRIDE'], C['RSTRIDE'])
        self.copiar(C['PAG_BYTES'], C['RBYTES'])
        self.poner(C['PAG_VISTA'], 1)
        self.campo(C['PFLAGS'], 2, 1, C['PAG_DEFECTO'])
        # llenar PAGE con píxel por defecto
        def llenar_cero():
            self.poner(C['TMPK'], 0)
            self.poner(C['OUT_I'], 0)
            self.copiar(C['TMPI'], C['PAG_BYTES'])
            def paso():
                self.arr_escribir('PAGE', C['OUT_I'], C['TMPK'])
                self.sumar_const(C['OUT_I'], 1)
                self.restar_const(C['TMPI'], 1)
            self.b.while_(C['TMPI'], paso)
        def llenar_uno():
            self.poner(C['TMPK'], 255)
            self.poner(C['OUT_I'], 0)
            self.copiar(C['TMPI'], C['PAG_BYTES'])
            def paso():
                self.arr_escribir('PAGE', C['OUT_I'], C['TMPK'])
                self.sumar_const(C['OUT_I'], 1)
                self.restar_const(C['TMPI'], 1)
            self.b.while_(C['TMPI'], paso)
            # mascarar bits sobrantes del último byte de cada fila
            self.copiar(C['TMPB'], C['PAG_W'])
            self.shift_der(C['TMPB'], 3, C['C_Q'], C['C_R'])
            self.copiar(C['TMPB'], C['C_R'])  # W & 7
            self.es_cero(C['TMPB'], C['TMPF'])
            def con_resto():
                self.arr_leer('MASKFIN', C['TMPB'], C['MASK'])
                self.copiar(C['TMPA'], C['PAG_STRIDE'])
                self.restar_const(C['TMPA'], 1)
                self.copiar(C['TMPI'], C['PAG_H'])
                def fila():
                    self.arr_escribir('PAGE', C['TMPA'], C['MASK'])
                    self.sumar(C['TMPA'], C['PAG_STRIDE'])
                    self.restar_const(C['TMPI'], 1)
                self.b.while_(C['TMPI'], fila)
            self.si_celda(C['TMPF'], lambda: None, con_resto)
        self.si_celda(C['PAG_DEFECTO'], llenar_uno, llenar_cero)

    def _validar_tam_region(self, dentro):
        """Valida RW/RH (no vacía, cotas, RSTRIDE, RBYTES) y llama dentro()."""
        C = self.C
        # vacía?
        self.lt_const(C['RW'], 1, C['TMPF'])
        self.lt_const(C['RH'], 1, C['TMPF2'])
        self.y_logico(C['TMPF'], C['TMPF2'], C['PF_BIT'])
        def dims():
            self.le_const(C['RW'], self.cap * 8, C['TMPF'])
            def w_ok():
                self.le_const(C['RH'], self.cap, C['TMPF'])
                def h_ok():
                    self.copiar(C['RSTRIDE'], C['RW'])
                    self.sumar_const(C['RSTRIDE'], 7)
                    self.shift_der(C['RSTRIDE'], 3, C['C_Q'], C['C_R'])
                    self.copiar(C['RSTRIDE'], C['C_Q'])
                    self.poner(C['RBYTES'], 0)
                    self.copiar(C['TMPA'], C['RH'])
                    def mul():
                        self.sumar(C['RBYTES'], C['RSTRIDE'])
                        self.restar_const(C['TMPA'], 1)
                    self.b.while_(C['TMPA'], mul)
                    self.le_const(C['RBYTES'], self.cap, C['TMPF'])
                    def okbytes():
                        dentro()
                    def malbytes():
                        self.error_stop(JERR_PRESUPUESTO)
                    self.si_celda(C['TMPF'], okbytes, malbytes)
                def h_mal():
                    self.error_stop(JERR_PRESUPUESTO)
                self.si_celda(C['TMPF'], h_ok, h_mal)
            def w_mal():
                self.error_stop(JERR_PRESUPUESTO)
            self.si_celda(C['TMPF'], w_ok, w_mal)
        # si dims == 0 (alguna dim 0) -> región vacía: no hacer nada
        self.si_celda(C['PF_BIT'], lambda: None, dims)

    def _region_arit(self):
        C = self.C
        # plantilla 0, sin TPGDON/USESKIP/GBAT12
        self.es_cero(C['RTEMPL'], C['TMPF'])
        def tpl_ok():
            self.es_cero(C['RTPGD'], C['TMPF'])
            def tpgd_ok():
                self.es_cero(C['RSKIP'], C['TMPF'])
                def skip_ok():
                    self.es_cero(C['RGB12'], C['TMPF'])
                    def gb12_ok():
                        self.lt_const(C['LEN'], 26, C['TMPF'])
                        def len_mal():
                            self.error_stop(JERR_FORMATO)
                        def len_ok():
                            self.copiar(C['CUR'], C['DATA_OFF'])
                            self.sumar_const(C['CUR'], 18)
                            for n in range(8):
                                self.src_leer(C['CUR'], C['BYTE'])
                                self.sumar_const(C['CUR'], 1)
                                self.sumar_const(C['BYTE'], 128)
                                self.shift_der(C['BYTE'], 8, C['C_Q'], C['C_R'])
                                self.copiar(C['GB%d' % n], C['C_R'])
                            self.copiar(C['BODY_OFF'], C['DATA_OFF'])
                            self.sumar_const(C['BODY_OFF'], 26)
                            self.copiar(C['BODY_LEN'], C['LEN'])
                            self.restar_const(C['BODY_LEN'], 26)
                            def dentro():
                                self._decodir_region_arit()
                                self.componer()
                            self._validar_tam_region(dentro)
                        self.si_celda(C['TMPF'], len_mal, len_ok)
                    def gb12_mal():
                        self.error_stop(JERR_NO_SOPORTADO)
                    self.si_celda(C['TMPF'], gb12_ok, gb12_mal)
                def skip_mal():
                    self.error_stop(JERR_NO_SOPORTADO)
                self.si_celda(C['TMPF'], skip_ok, skip_mal)
            def tpgd_mal():
                self.error_stop(JERR_NO_SOPORTADO)
            self.si_celda(C['TMPF'], tpgd_ok, tpgd_mal)
        def tpl_mal():
            self.error_stop(JERR_NO_SOPORTADO)
        self.si_celda(C['TMPF'], tpl_ok, tpl_mal)

    def _region_mmr(self):
        C = self.C
        if not self.mmr:
            self.error_stop(JERR_NO_SOPORTADO)
            return
        import ccitt
        # geometría estática mmr_columns x mmr_rows
        self.poner(C['TMPK'], self.mmr_columns)
        self.igual_celda(C['RW'], C['TMPK'], C['TMPF'])
        def w_ok():
            self.poner(C['TMPK'], self.mmr_rows)
            self.igual_celda(C['RH'], C['TMPK'], C['TMPF'])
            def h_ok():
                self.copiar(C['BODY_OFF'], C['DATA_OFF'])
                self.sumar_const(C['BODY_OFF'], 18)
                self.copiar(C['BODY_LEN'], C['LEN'])
                self.restar_const(C['BODY_LEN'], 18)
                self.le_const(C['BODY_LEN'], self.cap, C['TMPF'])
                def blen_ok():
                    def dentro():
                        # copiar cuerpo a MMR_SRC
                        self.poner(C['OUT_I'], 0)
                        self.copiar(C['TMPI'], C['BODY_LEN'])
                        def copia():
                            self.copiar(C['TMPA'], C['BODY_OFF'])
                            self.sumar(C['TMPA'], C['OUT_I'])
                            self.src_leer(C['TMPA'], C['TMPB'])
                            self.buf_escribir(C['MMR_SRC'], C['OUT_I'], C['TMPB'])
                            self.sumar_const(C['OUT_I'], 1)
                            self.restar_const(C['TMPI'], 1)
                        self.b.while_(C['TMPI'], copia)
                        self.copiar(C['MMR_SLEN'], C['BODY_LEN'])
                        self.poner(C['MMR_OLEN'], 0)
                        lay_cc = ccitt.emitir_ccitt(
                            self.b, src=C['MMR_SRC'], dst=C['MMR_DST'],
                            src_len=C['MMR_SLEN'], out_len=C['MMR_OLEN'],
                            work=C['MMR_WORK'], cap=self.cap, k=-1,
                            columns=self.mmr_columns, rows=self.mmr_rows,
                            black_is1=True, end_of_block=False)
                        # ccitt error?
                        self.es_cero(lay_cc['ERR'], C['TMPF'])
                        def cc_ok():
                            # comprobar longitud de salida == RBYTES
                            self.igual_celda(C['MMR_OLEN'], C['RBYTES'], C['TMPF'])
                            def ol_ok():
                                self.poner(C['OUT_I'], 0)
                                self.copiar(C['TMPI'], C['RBYTES'])
                                def copia2():
                                    self.buf_leer(C['MMR_DST'], C['OUT_I'], C['TMPB'])
                                    self.arr_escribir('REG', C['OUT_I'], C['TMPB'])
                                    self.sumar_const(C['OUT_I'], 1)
                                    self.restar_const(C['TMPI'], 1)
                                self.b.while_(C['TMPI'], copia2)
                                self.componer()
                            def ol_mal():
                                self.error_stop(JERR_FORMATO)
                            self.si_celda(C['TMPF'], ol_ok, ol_mal)
                        def cc_mal():
                            self.error_stop(JERR_FORMATO)
                        self.si_celda(C['TMPF'], cc_ok, cc_mal)
                    self._validar_tam_region(dentro)
                def blen_mal():
                    self.error_stop(JERR_PRESUPUESTO)
                self.si_celda(C['TMPF'], blen_ok, blen_mal)
            def h_mal():
                self.error_stop(JERR_NO_SOPORTADO)
            self.si_celda(C['TMPF'], h_ok, h_mal)
        def w_mal():
            self.error_stop(JERR_NO_SOPORTADO)
        self.si_celda(C['TMPF'], w_ok, w_mal)

    def handler_generico(self):
        C = self.C
        self.lt_const(C['LEN'], 18, C['TMPF'])
        def header_ok():
            self.copiar(C['CUR'], C['DATA_OFF'])
            self.leer_u32_cur(C['CUR'], C['RW'])
            self.leer_u32_cur(C['CUR'], C['RH'])
            self.leer_u32_cur(C['CUR'], C['RX'])
            self.leer_u32_cur(C['CUR'], C['RY'])
            self.leer_byte_cur(C['CUR'], C['RFLAGS'])
            self.sumar_const(C['CUR'], 1)
            self.leer_byte_cur(C['CUR'], C['RGFLAGS'])
            self.sumar_const(C['CUR'], 1)
            self.shift_der(C['RFLAGS'], 3, C['C_Q'], C['C_R'])
            self.copiar(C['ROP'], C['C_R'])
            self.lt_const(C['ROP'], 5, C['TMPF'])
            def rop_ok():
                # página presente
                self.si_celda(C['PAG_VISTA'], lambda: self._flags_region(),
                              lambda: self.error_stop(JERR_SIN_PAGINA))
            def rop_mal():
                self.error_stop(JERR_NO_SOPORTADO)
            self.si_celda(C['TMPF'], rop_ok, rop_mal)
        self.si_celda(C['TMPF'], lambda: self.error_stop(JERR_FORMATO),
                      header_ok)

    def _flags_region(self):
        C = self.C
        self.campo(C['RGFLAGS'], 0, 1, C['RMMR'])
        self.campo(C['RGFLAGS'], 1, 2, C['RTEMPL'])
        self.campo(C['RGFLAGS'], 3, 1, C['RTPGD'])
        self.campo(C['RGFLAGS'], 4, 1, C['RSKIP'])
        self.campo(C['RGFLAGS'], 5, 1, C['RGB12'])
        self.si_celda(C['RMMR'], self._region_mmr, self._region_arit)

    # -- bucle de segmentos y salida -----------------------------------------
    def _dispatch(self):
        C = self.C
        def prueba(tipo, handler, resto):
            self.igual_const(C['SEG_TIPO'], tipo, C['TMPF'])
            self.si_celda(C['TMPF'], handler, resto)
        def check_generico():
            self.igual_const(C['SEG_TIPO'], 38, C['TMPF'])
            self.igual_const(C['SEG_TIPO'], 39, C['TMPF2'])
            self.o_logico(C['TMPF'], C['TMPF2'], C['TMPB'])
            self.si_celda(C['TMPB'], self.handler_generico,
                          lambda: self.error_stop(JERR_NO_SOPORTADO))
        def tras_pagina():
            prueba(48, self.handler_pagina, check_generico)
        tipos_skip = (49, 50, 51, 52, 53, 54, 62, 36)
        def cadena(i):
            if i == len(tipos_skip):
                return tras_pagina
            t = tipos_skip[i]
            return lambda: prueba(t, self.handler_skip, cadena(i + 1))
        cadena(0)()

    def cuerpo_segmento(self):
        C = self.C
        def parse():
            # número
            self.leer_u32_pos(C['NUM'])
            self.src_leer(C['POS'], C['FLAGS'])
            self.sumar_const(C['POS'], 1)
            self.src_leer(C['POS'], C['RTS'])
            self.sumar_const(C['POS'], 1)
            # tam_ref según NUM
            self.le_const(C['NUM'], 256, C['TMPF'])
            def le256():
                self.set_peq(C['TAM_REF'], 1)
            def gt256():
                self.le_const(C['NUM'], 65536, C['TMPF'])
                def le65536():
                    self.set_peq(C['TAM_REF'], 2)
                def mayor():
                    self.set_peq(C['TAM_REF'], 4)
                self.si_celda(C['TMPF'], le65536, mayor)
            self.si_celda(C['TMPF'], le256, gt256)
            # flags -> tipo, pa_size
            self.campo(C['FLAGS'], 0, 6, C['SEG_TIPO'])
            self.campo(C['FLAGS'], 6, 1, C['TMPF'])
            self.set_peq(C['PA_SIZE'], 1)
            self.si(C['TMPF'], lambda: self.sumar_const(C['PA_SIZE'], 3))
            # rts -> count, skipb
            self.lt_const(C['RTS'], 224, C['TMPF'])
            def rts_corto():
                self.campo(C['RTS'], 5, 3, C['COUNT'])
                self.poner(C['SKIPB'], 0)
            def rts_largo():
                self.campo(C['RTS'], 0, 5, C['RTSL'])
                self.doble_n(C['RTSL'], 24)
                for _ in range(3):
                    self.src_leer(C['POS'], C['BYTE'])
                    self.sumar_const(C['POS'], 1)
                    self.doble_n(C['RTSL'], 8)
                    self.sumar(C['RTSL'], C['BYTE'])
                self.copiar(C['COUNT'], C['RTSL'])
                self.copiar(C['SKIPB'], C['COUNT'])
                self.sumar_const(C['SKIPB'], 8)
                self.shift_der(C['SKIPB'], 3, C['C_Q'], C['C_R'])
                self.copiar(C['SKIPB'], C['C_Q'])
            self.si_celda(C['TMPF'], rts_corto, rts_largo)
            # refskip = count * tam_ref
            self.copiar(C['REFSKIP'], C['COUNT'])
            self.igual_const(C['TAM_REF'], 1, C['TMPF'])
            def no_uno():
                self.igual_const(C['TAM_REF'], 2, C['TMPF2'])
                def cuatro():
                    self.doble(C['REFSKIP'])
                    self.doble(C['REFSKIP'])
                def dos():
                    self.doble(C['REFSKIP'])
                self.si_celda(C['TMPF2'], dos, cuatro)
            self.si_celda(C['TMPF'], lambda: None, no_uno)
            # total = refskip + skipb + pa_size + 4
            self.copiar(C['SKIPTOT'], C['REFSKIP'])
            self.sumar(C['SKIPTOT'], C['SKIPB'])
            self.sumar(C['SKIPTOT'], C['PA_SIZE'])
            self.sumar_const(C['SKIPTOT'], 4)
            self.copiar(C['REST'], self.src_len)
            self.restar(C['REST'], C['POS'])
            self.lt32(C['REST'], C['SKIPTOT'], C['TMPF'])
            def cabe():
                self.restar_const(C['SKIPTOT'], 4)
                self.sumar(C['POS'], C['SKIPTOT'])
                self.leer_u32_pos(C['SEG_LEN'])
                self.copiar(C['DATA_OFF'], C['POS'])
                # LEN = SEG_LEN o resto si 0xFFFFFFFF
                self.poner(C['TMPK'], 0xFFFFFFFF)
                self.igual_celda(C['SEG_LEN'], C['TMPK'], C['TMPF'])
                def es_inf():
                    self.copiar(C['LEN'], self.src_len)
                    self.restar(C['LEN'], C['POS'])
                def normal():
                    self.copiar(C['LEN'], C['SEG_LEN'])
                self.si_celda(C['TMPF'], es_inf, normal)
                # validar LEN <= src_len - POS
                self.copiar(C['REST2'], self.src_len)
                self.restar(C['REST2'], C['POS'])
                self.lt32(C['REST2'], C['LEN'], C['TMPF'])
                def trunca():
                    self.error_stop(JERR_TRUNCADO)
                def valido():
                    self._dispatch()
                    # avanzar POS si no hubo error
                    self.si_cero(C['ERR'],
                                 lambda: self.sumar(C['POS'], C['LEN']))
                self.si_celda(C['TMPF'], trunca, valido)
            def corto():
                self.error_stop(JERR_TRUNCADO)
            self.si_celda(C['TMPF'], corto, cabe)
        self.ok_rest(11, parse, JERR_TRUNCADO)

    def recalcular_cont(self):
        C = self.C
        self.lt32(C['POS'], self.src_len, C['TMPF'])
        self.es_cero(C['ERR'], C['TMPF2'])
        self.y_logico(C['TMPF'], C['TMPF2'], C['SEG_CONT'])

    def volcar_salida(self):
        C = self.C
        # si ERR==0: comprobar página y volcar PAGE invertido (1=blanco)
        self.es_cero(C['ERR'], C['TMPF'])
        def ok():
            self.si_celda(C['PAG_VISTA'],
                          lambda: self._volcar_pagina(),
                          lambda: self.marcar_error(JERR_SIN_PAGINA))
        self.si_celda(C['TMPF'], ok, lambda: None)
        # out_len = PAG_BYTES si ERR==0 (y página volcada), si no 0
        self.es_cero(C['ERR'], C['TMPF'])
        def escribe_len():
            self.copiar(self.out_len, C['PAG_BYTES'])
        def cero():
            self.poner(self.out_len, 0)
        self.si_celda(C['TMPF'], escribe_len, cero)

    def _volcar_pagina(self):
        C = self.C
        self.poner(C['OUT_I'], 0)
        self.copiar(C['TMPI'], C['PAG_BYTES'])
        def paso():
            self.arr_leer('PAGE', C['OUT_I'], C['OUT_BYTE'])
            self.poner(C['OUT_VAL'], 255)
            self.restar(C['OUT_VAL'], C['OUT_BYTE'])
            self.dst_escribir(C['OUT_I'], C['OUT_VAL'])
            self.sumar_const(C['OUT_I'], 1)
            self.restar_const(C['TMPI'], 1)
        self.b.while_(C['TMPI'], paso)

    def emitir(self):
        b = self.b
        C = self.C
        # limpiar escalares, corredores y temporales de indice
        for n in _ESC:
            b.clear(C[n])
        for nombre in C['N']:
            b.clear(C['COR'][nombre])
            b.clear(C['ARRTMP'][nombre])
        b.clear(C['R'])
        b.clear(C['R'] + 2)
        b.clear(self.out_len)
        b.clear(C['ERR'])
        b.clear(C['SEG_CONT'])
        # inicializar tablas estáticas
        for nombre, valores in _TABLAS_ESC:
            self.init_tabla(nombre, valores)
        # comprobar src_len <= cap
        self.le_const(self.src_len, self.cap, C['TMPF'])
        def src_ok():
            self.poner(C['SEG_CONT'], 1)
            # si src_len == 0 no entrar
            self.lt_const(self.src_len, 1, C['TMPF'])
            self.si(C['TMPF'], lambda: b.clear(C['SEG_CONT']))
        def src_mal():
            self.poner(C['ERR'], JERR_PRESUPUESTO)
        self.si_celda(C['TMPF'], src_ok, src_mal)
        def cuerpo():
            self.cuerpo_segmento()
            self.recalcular_cont()
        b.while_(C['SEG_CONT'], cuerpo)
        self.volcar_salida()
        # limpiar posible R residual
        b.clear(C['R'])


def _comprobar_bf_plano(b):
    if b.arena is not None or b.mapa is not None or b.solo or b.hueco:
        raise ValueError('jbig2_bf.py requiere un BF plano sin arena, '
                         'sin mapa, sin hueco y con solo=False')


def emitir_jbig2_bf(b, *, src, src_len, dst, out_len, work, cap=4096,
                    mmr=False, mmr_columns=16, mmr_rows=16, err=None):
    """Añade a ``b`` el decodificador JBIG2 BF (ver docstring del módulo).

    Contrato común con ``filtros.py``/``jpeg.py``/``ccitt.py``: ``src`` es
    el buffer contiguo con el stream (cabeceras de segmento + PageInfo +
    regiones genéricas), ``src_len`` la celda con su longitud (se conserva),
    ``dst`` el buffer contiguo de salida y ``out_len`` la celda donde se
    escribe la longitud (0 si ``layout['ERR'] != 0``).  ``work`` es una zona
    contigua de ``disposicion_jbig2_bf(...)['TAM_TRABAJO']`` celdas (a
    cero al empezar).  La salida es 1 bpc MSB-first en convención PDF
    (1 = blanco), ``ceil(ancho/8)*alto`` bytes.

    Códigos de ``ERR``: ``JERR_OK``, ``JERR_FORMATO``, ``JERR_NO_SOPORTADO``,
    ``JERR_PRESUPUESTO``, ``JERR_SIN_PAGINA``, ``JERR_TRUNCADO``.
    """
    _comprobar_bf_plano(b)
    if work < 8:
        raise ValueError('work debe ser >= 8')
    cap = int(cap)
    if cap < 8:
        raise ValueError('cap debe ser >= 8')
    if cap > (1 << 24):
        raise ValueError('cap demasiado grande para la cinta de bf2c')
    C = disposicion_jbig2_bf(work=work, cap=cap, mmr=bool(mmr),
                             mmr_columns=int(mmr_columns),
                             mmr_rows=int(mmr_rows))
    E = _EmisorJB(b, C, src=src, dst=dst, src_len=src_len, out_len=out_len,
                  cap=cap, mmr=bool(mmr), mmr_columns=int(mmr_columns),
                  mmr_rows=int(mmr_rows))
    E.emitir()
    if err is not None and err != C['ERR']:
        E.copiar(err, C['ERR'])
    return C


def emitir_decodificador_jbig2_bf(b, **kw):
    """Alias de ``emitir_jbig2_bf`` para el integrador."""
    return emitir_jbig2_bf(b, **kw)


def emitir_jbig2decode_bf(b, **kw):
    """Puente directo ``/Filter /JBIG2Decode`` -> ``emitir_jbig2_bf``."""
    return emitir_jbig2_bf(b, **kw)


def inspeccionar_jbig2(datos):
    """Lee sólo cabeceras de segmento y PageInfo (no decodifica píxeles).

    Devuelve ``{'segmentos': [(numero, tipo, pagina, longitud), ...],
    'paginas': [{'numero', 'ancho', 'alto', 'flags'}, ...]}``.  Ayuda al
    integrador a conocer la geometría antes de reservar buffers; el
    decodificador BF vuelve a leer todo en tiempo de ejecución.
    """
    d = bytes(datos)
    n = len(d)
    pos = 0
    segmentos = []
    paginas = []
    while pos < n:
        if pos + 6 > n:
            break
        numero = int.from_bytes(d[pos:pos + 4], 'big')
        flags = d[pos + 4]
        rts = d[pos + 5]
        if (rts & 0xE0) == 0xE0:
            if pos + 9 > n:
                break
            rtsl = int.from_bytes(d[pos + 5:pos + 9], 'big')
            count = rtsl & 0x1FFFFFFF
            off = pos + 9 + (count + 8) // 8
        else:
            count = rts >> 5
            off = pos + 6
        tam_ref = 1 if numero <= 256 else (2 if numero <= 65536 else 4)
        pa_size = 4 if (flags & 0x40) else 1
        off += count * tam_ref
        if off + pa_size + 4 > n:
            break
        pagina = int.from_bytes(d[off:off + pa_size], 'big')
        off += pa_size
        longitud = int.from_bytes(d[off:off + 4], 'big')
        off += 4
        if longitud == 0xFFFFFFFF:
            longitud = n - off
        if off + longitud > n:
            longitud = max(0, n - off)
        tipo = flags & 0x3F
        segmentos.append((numero, tipo, pagina, longitud))
        if tipo == 48 and longitud >= 19:
            w = int.from_bytes(d[off:off + 4], 'big')
            h = int.from_bytes(d[off + 4:off + 8], 'big')
            pf = d[off + 16]
            paginas.append({'numero': pagina, 'ancho': w, 'alto': h,
                            'flags': pf})
        pos = off + longitud
        if tipo == 51 and (flags & 0x80):
            break
    return {'segmentos': segmentos, 'paginas': paginas,
            'n': len(segmentos), 'bytes': n}


def parametros_jbig2decode_pdf(decode_parms=None, *, width=None, height=None):
    """Normaliza ``/DecodeParms`` de JBIG2Decode para el puente BF.

    Devuelve ``{'globales': bytes|None, 'ancho': width, 'alto': height,
    'decode_parms': dict_norm}``.  El emisor BF actual no consume
    diccionarios de símbolos globales; se documenta para el integrador.
    """
    d = {}
    if isinstance(decode_parms, dict):
        for k, v in decode_parms.items():
            if isinstance(k, bytes):
                k = k.decode('latin-1')
            k = str(k)
            if k.startswith('/'):
                k = k[1:]
            d[k] = v
    g = d.get('JBIG2Globals')
    globales = bytes(g) if isinstance(g, (bytes, bytearray, memoryview)) else None
    return {'globales': globales, 'ancho': width, 'alto': height,
            'decode_parms': d}
