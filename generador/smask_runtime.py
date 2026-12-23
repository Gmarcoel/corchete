"""SMask de luminosidad con degradados (ShadingType 2/3 + FunctionType 2).

Emisor BF independiente del parser de contenido.  La aritmetica Q16.16/Q40 y
la raiz cuadrada se apoyan en `sombreado_runtime._Gen` sobre un juego propio
de celdas en la region lineal (no comparte estado SH_* con el operador `sh`).

Tabla de descriptores (16 x 32 celdas, lineal 154488..154999):
  campo  0: tipo de sombreado (2 axial, 3 radial)
  campo  1: componentes de color (1 gris, 3 RGB)
  campos 2..7: coords en DISPOSITIVO Q16.16 (axial x0,y0,x1,y1; radial
               x0,y0,r0,x1,y1,r1), transformadas una vez por
               `emitir_transformar_descriptor_gs`
  campos 8..10: C0 de FunctionType 2 (Q16.16; gris repite)
  campos 11..14: C1 y campo 14 = N (Q16.16)
  campo 15: valido

El descriptor se crea al parsear `/G` de un ExtGState (pdfparse.py) y se
transforma a dispositivo con la CTM vigente al aplicar `gs`.  La evaluacion
por pixel sigue ISO 32000-1 8.7.4.5 y la funcion 2 `C0 + t^N (C1-C0)`.
Limites documentados: la transformacion de un radial bajo CTM no uniforme se
resuelve con la norma de la primera fila (exacta con rotacion + escala
uniforme); el parametro N se evalua con raices cuadradas sucesivas para su
parte fraccionaria binaria (16 bits).
"""

import types

import indice
import sombreado_runtime as _sr

DESC_MAX = 16
DESC_STRIDE = 32
DESC_CORR = 154_480
DESC_BASE = DESC_CORR + 8 + DESC_MAX * DESC_STRIDE - 1
EVAL_BASE = 155_100

_NOMBRES = list(_sr.NOMBRES)
for _extra in (
        'SH_TB0', 'SH_TB1', 'SH_TB2', 'SH_TB3', 'SH_TB4', 'SH_TB5',
        'SH_TB6', 'SH_TB7', 'SH_TB8', 'SH_TB9', 'SH_TB10', 'SH_TB11',
        'SH_TB12', 'SH_TB13', 'SH_TB14', 'SH_TB15',
        'SH_S0', 'SH_S1', 'SH_S2', 'SH_S3', 'SH_S4', 'SH_S5', 'SH_S6',
        'SH_S7', 'SH_W0', 'SH_W1', 'SH_W2', 'SH_W3', 'SH_W4', 'SH_W5',
        'SH_W6', 'SH_W7', 'SH_W8', 'SH_W9', 'SH_W10', 'SH_W11', 'SH_W12',
        'SH_W13', 'SH_W14', 'SH_W15', 'SH_L0', 'SH_L1', 'SH_AT0', 'SH_AT1',
        'SH_AT2', 'SH_AT3', 'SH_P0', 'SH_P1', 'SH_P2', 'SH_P3', 'SH_P4',
        'SH_P5', 'SH_KQ0', 'SH_KQ1', 'SH_KQ2', 'SH_KQ3', 'SH_KQ255',
        'SH_K63', 'SH_KH16', 'SH_K16', 'SH_KOPL', 'SH_KBIAS'):
    if _extra not in _NOMBRES:
        _NOMBRES.append(_extra)
MAP = {n: EVAL_BASE + i for i, n in enumerate(_NOMBRES)}
WORK_BASE = EVAL_BASE + len(_NOMBRES) + 8
_NAMES_W = [
    'ID', 'TIPO', 'NCOMP', 'X', 'Y', 'P0', 'P1', 'P2', 'P3', 'P4', 'P5',
    'T', 'DX', 'DY', 'DR', 'FX', 'FY', 'A', 'B', 'C', 'D', 'SQ', 'DEN',
    'NUM', 'TMP1', 'TMP2', 'TMP3', 'TMP4', 'FLAG', 'FLAG2', 'ROOT', 'POW',
    'FRAC', 'NN', 'Q', 'BIT',
    'C0R', 'C0G', 'C0B', 'C1R', 'C1G', 'C1B', 'VALR', 'VALG', 'VALB',
    'M0', 'M1', 'M2', 'M3', 'M4', 'M5', 'TQ',
]
W = {n: WORK_BASE + i for i, n in enumerate(_NAMES_W)}
IDX_ANCHOR = WORK_BASE + len(W) + 2
IDX_KC = IDX_ANCHOR + 1
IDX_T1 = IDX_ANCHOR + 2
IDX_TMP = IDX_ANCHOR + 4
IDX_CELL = IDX_ANCHOR + 20
CONSTS = {'C03': 19661, 'C059': 38666, 'C011': 7209}
_CONST_CELLS = {k: IDX_ANCHOR + 8 + i for i, k in enumerate(CONSTS)}
assert max(_CONST_CELLS.values()) + 2 < 157_300, (WORK_BASE, len(W))
assert DESC_BASE < EVAL_BASE

DF_TIPO, DF_NCOMP = 0, 1
DF_COORD0 = 2
DF_C0 = 8
DF_C1 = 11
DF_N = 14
DF_VALID = 15


class _CMap(dict):
    def __getitem__(self, k):
        if isinstance(k, int):
            return k
        return dict.__getitem__(self, k)


_CMAP = _CMap(MAP)


def _gen(b):
    fake = types.SimpleNamespace(b=b, c=_CMAP)
    return _sr._Gen(fake)


def inicializar_constantes(b):
    """Emite una vez las constantes de `_Gen` y de la funcion 2."""
    _gen(b).init_constantes()
    for k, cell in _CONST_CELLS.items():
        b.clear(cell)
        b.set(cell, CONSTS[k])


def _sqrt_largo(g, val, out):
    """Raiz Q16.16 por Newton con 48 iteraciones (q16_sqrt fija 24 y no
    converge para discriminantes radiales grandes en dispositivo)."""
    b = g.b
    g.slt(val, 'SH_KQ0', 'SH_S0')
    g.eq0(val, 'SH_S1')
    g.clr(out)
    g.not_b('SH_S1', 'SH_S2')
    g.not_b('SH_S0', 'SH_S3')
    b.clear(g.c['SH_Z0'])
    g.band('SH_S2', 'SH_S3', 'SH_S4')
    def calcula():
        g.cp(val, 'SH_TB0')
        g.slt(val, 'SH_KQ1', 'SH_S0')
        g.if_('SH_S0', lambda: g.cp('SH_KQ1', 'SH_TB0'))
        g.setc('SH_TB1', 48)
        def paso():
            g.q16_div(val, 'SH_TB0', 'SH_TB2')
            g.add('SH_TB0', 'SH_TB2')
            g.shr('SH_TB2', 1, 'SH_S0', 'SH_S1')
            g.cp('SH_S0', 'SH_TB0')
            b.sub(g.c['SH_TB1'], 1)
        b.while_(g.c['SH_TB1'], paso)
        g.cp('SH_TB0', out)
    g.if_('SH_S4', calcula)


def _poner_idx(b, id_cell, mult, campo, out):
    """out = id_cell * mult + campo (mult potencia de 2, O(1) en bf2c)."""
    assert id_cell != out, (id_cell, out)
    mult = int(mult)
    assert mult > 0 and (mult & (mult - 1)) == 0, mult
    shift = mult.bit_length() - 1
    if shift == 0:
        b.clear(out)
        b.copy(id_cell, out, IDX_TMP)
    else:
        assert shift <= 16, mult
        indice.desplazar_izq_pow2(
            b, anchor=IDX_ANCHOR, shift=shift, val=id_cell, out=out,
            kcell=IDX_KC, t1=IDX_T1)
    if campo:
        b.add(out, campo)


def _idx_desc(b, id0_cell, campo, out):
    _poner_idx(b, id0_cell, DESC_STRIDE, campo, out)


def leer_desc(b, id0_cell, campo, out):
    _idx_desc(b, id0_cell, campo, IDX_CELL)
    indice.leer_idx(b, corredor=DESC_CORR, base=DESC_BASE,
                    idx=IDX_CELL, out=out, tmp=IDX_TMP)


def escribir_desc(b, id0_cell, campo, val_cell):
    _idx_desc(b, id0_cell, campo, IDX_CELL)
    indice.escribir_idx(b, corredor=DESC_CORR, base=DESC_BASE,
                        idx=IDX_CELL, val=val_cell, tmp=IDX_TMP)


def convertir_q8a16(b, mag_cell, sign_cell, out):
    """Q8.8 sin signo + signo (0/1) -> Q16.16 con signo (complemento a 2)."""
    indice.desplazar_izq_pow2(
        b, anchor=IDX_ANCHOR, shift=8, val=mag_cell, out=out,
        kcell=IDX_KC, t1=IDX_T1)
    b.clear(W['TMP1'])
    b.clear(W['FLAG'])
    b.copy(sign_cell, W['FLAG'], IDX_TMP)
    def negativo():
        b.clear(W['TMP2'])
        b.sub_cell(W['TMP2'], out, IDX_TMP)
        b.clear(out)
        b.copy(W['TMP2'], out, IDX_TMP)
    b.if_(W['FLAG'], negativo)


def emitir_transformar_descriptor_gs(b, desc1_cell, d_ctm):
    """Transforma el descriptor 1-based `desc1_cell` de usuario a dispositivo
    con la CTM (tiras decimales `d_ctm[0..5]`).  Si desc1==0 no hace nada."""
    b.is_nonzero(desc1_cell, W['FLAG'], IDX_TMP, 0)
    def haz():
        g = _gen(b)
        b.clear(W['ID'])
        b.copy(desc1_cell, W['ID'], IDX_TMP)
        b.sub(W['ID'], 1)
        for i in range(6):
            g._strip_q40(d_ctm[i], W['TQ'])
            g.to_q16_q40(W['TQ'], W['M%d' % i])
        leer_desc(b, W['ID'], DF_TIPO, W['TIPO'])
        for i in range(6):
            leer_desc(b, W['ID'], DF_COORD0 + i, W['P%d' % i])
        def es_radial():
            g.q16_mul(W['M0'], W['M0'], W['TMP1'])
            g.q16_mul(W['M1'], W['M1'], W['TMP2'])
            b.clear(W['TMP3'])
            b.copy(W['TMP1'], W['TMP3'], IDX_TMP)
            b.copy(W['TMP2'], W['TMP3'], IDX_TMP)
            _sqrt_largo(g, W['TMP3'], W['TMP1'])
            g.q16_mul(W['P2'], W['TMP1'], W['P2'])
            g.q16_mul(W['P5'], W['TMP1'], W['P5'])
            g.q16_mul(W['M0'], W['P0'], W['TMP1'])
            g.q16_mul(W['M2'], W['P1'], W['TMP2'])
            b.clear(W['TMP4'])
            b.copy(W['TMP1'], W['TMP4'], IDX_TMP)
            b.copy(W['TMP2'], W['TMP4'], IDX_TMP)
            b.copy(W['M4'], W['TMP4'], IDX_TMP)
            g.q16_mul(W['M1'], W['P0'], W['TMP1'])
            g.q16_mul(W['M3'], W['P1'], W['TMP2'])
            b.clear(W['TMP3'])
            b.copy(W['TMP1'], W['TMP3'], IDX_TMP)
            b.copy(W['TMP2'], W['TMP3'], IDX_TMP)
            b.copy(W['M5'], W['TMP3'], IDX_TMP)
            b.clear(W['P0']); b.copy(W['TMP4'], W['P0'], IDX_TMP)
            b.clear(W['P1']); b.copy(W['TMP3'], W['P1'], IDX_TMP)
            # segundo centro (P3,P4)
            g.q16_mul(W['M0'], W['P3'], W['TMP1'])
            g.q16_mul(W['M2'], W['P4'], W['TMP2'])
            b.clear(W['TMP4'])
            b.copy(W['TMP1'], W['TMP4'], IDX_TMP)
            b.copy(W['TMP2'], W['TMP4'], IDX_TMP)
            b.copy(W['M4'], W['TMP4'], IDX_TMP)
            g.q16_mul(W['M1'], W['P3'], W['TMP1'])
            g.q16_mul(W['M3'], W['P4'], W['TMP2'])
            b.clear(W['TMP3'])
            b.copy(W['TMP1'], W['TMP3'], IDX_TMP)
            b.copy(W['TMP2'], W['TMP3'], IDX_TMP)
            b.copy(W['M5'], W['TMP3'], IDX_TMP)
            b.clear(W['P3']); b.copy(W['TMP4'], W['P3'], IDX_TMP)
            b.clear(W['P4']); b.copy(W['TMP3'], W['P4'], IDX_TMP)
        def es_axial():
            # transformar (P0,P1)-> nuevos; usar TMP4/TMP3 y luego P2/P3
            g.q16_mul(W['M0'], W['P0'], W['TMP1'])
            g.q16_mul(W['M2'], W['P1'], W['TMP2'])
            b.clear(W['TMP4'])
            b.copy(W['TMP1'], W['TMP4'], IDX_TMP)
            b.copy(W['TMP2'], W['TMP4'], IDX_TMP)
            b.copy(W['M4'], W['TMP4'], IDX_TMP)
            g.q16_mul(W['M1'], W['P0'], W['TMP1'])
            g.q16_mul(W['M3'], W['P1'], W['TMP2'])
            b.clear(W['TMP3'])
            b.copy(W['TMP1'], W['TMP3'], IDX_TMP)
            b.copy(W['TMP2'], W['TMP3'], IDX_TMP)
            b.copy(W['M5'], W['TMP3'], IDX_TMP)
            b.clear(W['P0']); b.copy(W['TMP4'], W['P0'], IDX_TMP)
            b.clear(W['P1']); b.copy(W['TMP3'], W['P1'], IDX_TMP)
            g.q16_mul(W['M0'], W['P2'], W['TMP1'])
            g.q16_mul(W['M2'], W['P3'], W['TMP2'])
            b.clear(W['TMP4'])
            b.copy(W['TMP1'], W['TMP4'], IDX_TMP)
            b.copy(W['TMP2'], W['TMP4'], IDX_TMP)
            b.copy(W['M4'], W['TMP4'], IDX_TMP)
            g.q16_mul(W['M1'], W['P2'], W['TMP1'])
            g.q16_mul(W['M3'], W['P3'], W['TMP2'])
            b.clear(W['TMP3'])
            b.copy(W['TMP1'], W['TMP3'], IDX_TMP)
            b.copy(W['TMP2'], W['TMP3'], IDX_TMP)
            b.copy(W['M5'], W['TMP3'], IDX_TMP)
            b.clear(W['P2']); b.copy(W['TMP4'], W['P2'], IDX_TMP)
            b.clear(W['P3']); b.copy(W['TMP3'], W['P3'], IDX_TMP)
        b.eq_char(W['TIPO'], 3, W['FLAG2'], W['TMP1'], W['TMP2'])
        b.if_(W['FLAG2'], es_radial)
        b.eq_char(W['TIPO'], 2, W['FLAG2'], W['TMP1'], W['TMP2'])
        b.if_(W['FLAG2'], es_axial)
        for i in range(6):
            escribir_desc(b, W['ID'], DF_COORD0 + i, W['P%d' % i])
        b.clear(W['TMP1']); b.add(W['TMP1'], 1)
        escribir_desc(b, W['ID'], DF_VALID, W['TMP1'])
    b.if_(W['FLAG'], haz)


def _clamp01(g, val_cell):
    g.slt(val_cell, 'SH_KQ0', W['FLAG'])
    def cero():
        g.setc(val_cell, 0)
    g.b.if_(W['FLAG'], cero)
    g.slt('SH_KQ1', val_cell, W['FLAG'])
    def uno():
        g.setc(val_cell, 1 << 16)
    g.b.if_(W['FLAG'], uno)


def emitir_evaluar_mascara(b, desc1_cell, x_cell, y_cell, out_cell):
    """Evalua la luminosidad 0..255 del descriptor 1-based `desc1_cell` en
    el pixel de dispositivo `(x_cell, y_cell)` y la deja en `out_cell`."""
    g = _gen(b)
    b.clear(W['ID'])
    b.copy(desc1_cell, W['ID'], IDX_TMP)
    b.sub(W['ID'], 1)
    leer_desc(b, W['ID'], DF_TIPO, W['TIPO'])
    leer_desc(b, W['ID'], DF_NCOMP, W['NCOMP'])
    for i in range(6):
        leer_desc(b, W['ID'], DF_COORD0 + i, W['P%d' % i])
    for k, n in enumerate(('C0R', 'C0G', 'C0B')):
        leer_desc(b, W['ID'], DF_C0 + k, W[n])
    for k, n in enumerate(('C1R', 'C1G', 'C1B')):
        leer_desc(b, W['ID'], DF_C1 + k, W[n])
    leer_desc(b, W['ID'], DF_N, W['NN'])
    indice.desplazar_izq_pow2(b, anchor=IDX_ANCHOR, shift=16, val=x_cell,
                              out=W['X'], kcell=IDX_KC, t1=IDX_T1)
    indice.desplazar_izq_pow2(b, anchor=IDX_ANCHOR, shift=16, val=y_cell,
                              out=W['Y'], kcell=IDX_KC, t1=IDX_T1)
    b.set(W['TMP1'], 32768)
    b.copy(W['TMP1'], W['X'], IDX_TMP)
    b.copy(W['TMP1'], W['Y'], IDX_TMP)
    b.clear(W['TMP1'])
    b.clear(W['TMP2'])
    b.clear(W['T'])

    def evalua_axial():
        g.sub_u(W['DX'], W['P2'], W['P0'])
        g.sub_u(W['DY'], W['P3'], W['P1'])
        g.q16_mul(W['DX'], W['DX'], W['TMP1'])
        g.q16_mul(W['DY'], W['DY'], W['TMP2'])
        b.clear(W['DEN'])
        b.copy(W['TMP1'], W['DEN'], IDX_TMP)
        b.copy(W['TMP2'], W['DEN'], IDX_TMP)
        b.is_zero(W['DEN'], W['FLAG'], IDX_TMP, 0)
        def den_ok():
            g.sub_u(W['FX'], W['X'], W['P0'])
            g.sub_u(W['FY'], W['Y'], W['P1'])
            g.q16_mul(W['FX'], W['DX'], W['TMP1'])
            g.q16_mul(W['FY'], W['DY'], W['TMP2'])
            b.clear(W['NUM'])
            b.copy(W['TMP1'], W['NUM'], IDX_TMP)
            b.copy(W['TMP2'], W['NUM'], IDX_TMP)
            g.q16_div(W['NUM'], W['DEN'], W['T'])
            _clamp01(g, W['T'])
        b.not_(W['FLAG'], W['FLAG2'], IDX_TMP, 0)
        b.if_(W['FLAG2'], den_ok)

    def evalua_radial():
        g.sub_u(W['DX'], W['P3'], W['P0'])
        g.sub_u(W['DY'], W['P4'], W['P1'])
        g.sub_u(W['DR'], W['P5'], W['P2'])
        g.sub_u(W['FX'], W['X'], W['P0'])
        g.sub_u(W['FY'], W['Y'], W['P1'])
        g.q16_mul(W['DX'], W['DX'], W['TMP1'])
        g.q16_mul(W['DY'], W['DY'], W['TMP2'])
        b.clear(W['A'])
        b.copy(W['TMP1'], W['A'], IDX_TMP)
        b.copy(W['TMP2'], W['A'], IDX_TMP)
        g.q16_mul(W['DR'], W['DR'], W['TMP1'])
        g.sub_u(W['A'], W['A'], W['TMP1'])
        g.q16_mul(W['FX'], W['DX'], W['TMP1'])
        g.q16_mul(W['FY'], W['DY'], W['TMP2'])
        b.clear(W['TMP3'])
        b.copy(W['TMP1'], W['TMP3'], IDX_TMP)
        b.copy(W['TMP2'], W['TMP3'], IDX_TMP)
        g.q16_mul(W['P2'], W['DR'], W['TMP1'])
        b.clear(W['B'])
        b.copy(W['TMP3'], W['B'], IDX_TMP)
        b.copy(W['TMP1'], W['B'], IDX_TMP)
        g.dbl(W['B'])
        g.neg(W['B'], W['B'])
        g.q16_mul(W['FX'], W['FX'], W['TMP1'])
        g.q16_mul(W['FY'], W['FY'], W['TMP2'])
        b.clear(W['C'])
        b.copy(W['TMP1'], W['C'], IDX_TMP)
        b.copy(W['TMP2'], W['C'], IDX_TMP)
        g.q16_mul(W['P2'], W['P2'], W['TMP1'])
        g.sub_u(W['C'], W['C'], W['TMP1'])
        g.q16_mul(W['B'], W['B'], W['TMP1'])
        g.q16_mul(W['A'], W['C'], W['TMP2'])
        g.dbl(W['TMP2']); g.dbl(W['TMP2'])
        g.sub_u(W['D'], W['TMP1'], W['TMP2'])
        g.slt(W['D'], 'SH_KQ0', W['FLAG'])
        def d_pos():
            _sqrt_largo(g, W['D'], W['SQ'])
            b.clear(W['DEN'])
            b.copy(W['A'], W['DEN'], IDX_TMP)
            g.dbl(W['DEN'])
            g.neg(W['B'], W['NUM'])
            g.sub_u(W['NUM'], W['NUM'], W['SQ'])
            b.is_zero(W['DEN'], W['FLAG2'], IDX_TMP, 0)
            def den_ok():
                g.q16_div(W['NUM'], W['DEN'], W['T'])
                g.q16_mul(W['T'], W['DR'], W['TMP1'])
                b.clear(W['TMP2'])
                b.copy(W['P2'], W['TMP2'], IDX_TMP)
                b.copy(W['TMP1'], W['TMP2'], IDX_TMP)
                g.slt(W['TMP2'], 'SH_KQ0', W['FLAG2'])
                def otra_raiz():
                    g.neg(W['B'], W['NUM'])
                    b.copy(W['SQ'], W['NUM'], IDX_TMP)
                    g.q16_div(W['NUM'], W['DEN'], W['T'])
                b.if_(W['FLAG2'], otra_raiz)
                _clamp01(g, W['T'])
            b.not_(W['FLAG2'], W['TMP3'], IDX_TMP, 0)
            b.if_(W['TMP3'], den_ok)
        b.not_(W['FLAG'], W['FLAG2'], IDX_TMP, 0)
        b.if_(W['FLAG2'], d_pos)

    b.clear(W['TMP1']); b.clear(W['TMP2'])
    b.eq_char(W['TIPO'], 2, W['FLAG'], W['TMP1'], W['TMP2'])
    b.if_(W['FLAG'], evalua_axial)
    b.clear(W['TMP1']); b.clear(W['TMP2'])
    b.eq_char(W['TIPO'], 3, W['FLAG'], W['TMP1'], W['TMP2'])
    b.if_(W['FLAG'], evalua_radial)

    g.shr(W['NN'], 16, W['TMP1'], W['FRAC'])
    b.set(W['POW'], 1 << 16)
    def mul_pow_t():
        g.q16_mul(W['POW'], W['T'], W['POW'])
        b.sub(W['TMP1'], 1)
    b.while_(W['TMP1'], mul_pow_t)
    b.clear(W['ROOT'])
    b.copy(W['T'], W['ROOT'], IDX_TMP)
    def paso_frac():
        indice.descomponer_pow2(b, anchor=IDX_ANCHOR, shift=1,
                                val=W['FRAC'], q=W['Q'], rem=W['BIT'],
                                kcell=IDX_KC, flag=W['FLAG'],
                                less=W['FLAG2'], ge=W['TMP1'],
                                t1=W['TMP2'], t2=W['TMP3'],
                                t3=W['TMP4'], t4=W['D'])
        b.clear(W['FRAC']); b.copy(W['Q'], W['FRAC'], IDX_TMP)
        def con_bit():
            g.q16_mul(W['POW'], W['ROOT'], W['POW'])
        b.if_(W['BIT'], con_bit)
        _sqrt_largo(g, W['ROOT'], W['ROOT'])
    b.while_(W['FRAC'], paso_frac)

    def evalua_gris():
        g.sub_u(W['TMP1'], W['C1R'], W['C0R'])
        g.q16_mul(W['POW'], W['TMP1'], W['TMP2'])
        b.clear(W['VALR'])
        b.copy(W['C0R'], W['VALR'], IDX_TMP)
        b.copy(W['TMP2'], W['VALR'], IDX_TMP)
        g.q16_byte(W['VALR'], out_cell)
    def evalua_rgb():
        for c0, c1, val in (('C0R', 'C1R', 'VALR'),
                            ('C0G', 'C1G', 'VALG'),
                            ('C0B', 'C1B', 'VALB')):
            g.sub_u(W['TMP1'], W[c1], W[c0])
            g.q16_mul(W['POW'], W['TMP1'], W['TMP2'])
            b.clear(W[val])
            b.copy(W[c0], W[val], IDX_TMP)
            b.copy(W['TMP2'], W[val], IDX_TMP)
        g.q16_mul(W['VALR'], _CONST_CELLS['C03'], W['TMP1'])
        g.q16_mul(W['VALG'], _CONST_CELLS['C059'], W['TMP2'])
        b.clear(W['TMP3'])
        b.copy(W['TMP1'], W['TMP3'], IDX_TMP)
        b.copy(W['TMP2'], W['TMP3'], IDX_TMP)
        g.q16_mul(W['VALB'], _CONST_CELLS['C011'], W['TMP1'])
        b.copy(W['TMP1'], W['TMP3'], IDX_TMP)
        g.q16_byte(W['TMP3'], out_cell)
    b.clear(W['TMP1']); b.clear(W['TMP2'])
    b.eq_char(W['NCOMP'], 1, W['FLAG'], W['TMP1'], W['TMP2'])
    b.if_(W['FLAG'], evalua_gris)
    b.clear(W['TMP1']); b.clear(W['TMP2'])
    b.eq_char(W['NCOMP'], 1, W['FLAG'], W['TMP1'], W['TMP2'])
    b.not_(W['FLAG'], W['FLAG2'], IDX_TMP, 0)
    b.if_(W['FLAG2'], evalua_rgb)
