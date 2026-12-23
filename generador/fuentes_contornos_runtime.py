"""Contornos runtime de fuentes TrueType simple y CFF/Type1C en Brainfuck.

Reutiliza los emisores BF ya probados de ``fuentes_bf.py`` (parser sfnt/CFF,
intérprete Type 2 y lector ``glyf`` simple) colocando su layout plano en una
region lineal propia del lector.  Carga el stream de ``/FontFile2`` o
``/FontFile3`` (plano o Flate simple, ya descomprimido en ``FR_BUF``) en el
buffer ``BUF`` del layout, parsea la fuente en tiempo de ejecución y resuelve
``codigo -> GID`` (Identity-H directo o cmap formato 4/12 para fuentes
simples con tabla Unicode).

Límites: TrueType simple (sin compuestos); CFF por cuerdas (los operadores de
curva del parser de ``fuentes_bf`` no subdividen); Type1 clásico y CFF simple
sin cmap usan el camino de caja existente; buffer de fuente acotado a 16 KiB.
"""

from __future__ import annotations

import fuentes_bf as fbf
from bfasm import SCRATCH
from fuentes_runtime import FR_BUF_LOG, FR_BUF_CAP, FR_ENC_UC_LOG
import inflate

_L_CACHE = {}
BASE_FUENTES = 30_000_000


def disposicion(cap_buf=FR_BUF_CAP, max_puntos=128, max_pila=48, max_sub=16):
    key = (cap_buf, max_puntos, max_pila, max_sub)
    if key not in _L_CACHE:
        L = fbf.disposicion_fuentes_bf(cap_buf=cap_buf, max_puntos=max_puntos,
                                       max_pila=max_pila, max_sub=max_sub)
        # El layout de fuentes_bf usa direcciones relativas; desplazarlas a
        # la region lineal propia evita solapes con el resto del lector.
        const = {'CAP_BUF', 'MAX_PUNTOS', 'MAX_PILA', 'MAX_SUB'}
        escalares = set(fbf._ESCALARES)
        for k, v in list(L.items()):
            if (isinstance(v, int) and k not in const
                    and not (k.startswith('N_') and k not in escalares)):
                L[k] = BASE_FUENTES + v
        L['FIN'] = max(v for v in L.values() if isinstance(v, int)) + 1
        _L_CACHE[key] = L
    return _L_CACHE[key]


disposicion_fuentes_bf = disposicion


def emitir_cargar(b, pars, fr, L):
    """Copia el stream de fuente activo a ``L['BUF']`` y lo parsea."""
    c = fr.c
    e = fbf._Ops(b, L)
    b.clear(c['FR_TMP'])
    b.clear(c['FR_TMP2'])
    b.copy(c['FR_ST_LEN'], c['FR_TMP2'], SCRATCH)
    b.clear(c['FR_TMP3']); b.set(c['FR_TMP3'], L['CAP_BUF'])
    pars.menor('FR_TMP3', 'FR_TMP2', 'FR_TMP4')
    def cap():
        b.clear(c['FR_TMP2']); b.set(c['FR_TMP2'], L['CAP_BUF'])
    pars.si('FR_TMP4', cap)
    b.clear(c['FR_FLAG'])
    pars.menor('FR_TMP', 'FR_TMP2', 'FR_FLAG')

    def vuelta():
        def plano():
            b.clear(c['FR_POS'])
            b.copy(c['FR_ST_DATA'], c['FR_POS'], SCRATCH)
            b.copy(c['FR_TMP'], c['FR_POS'], SCRATCH)
            pars.leer_pdf('FR_POS', 'FR_C')

        def flate():
            b.clear(c['FR_TMP4'])
            inflate.leer_dinamico(b, FR_BUF_LOG, c['FR_TMP'], c['FR_C'],
                                  c['FR_TMP4'])
        pars.es_cero('FR_ST_FLT', 'FR_F1')
        pars.si('FR_F1', plano)
        b.clear(c['FR_F1'])
        b.is_nonzero(c['FR_ST_FLT'], c['FR_F1'], c['FR_TMP4'], SCRATCH)
        b.if_(c['FR_F1'], flate)
        b.clear(c['FR_I']); b.set(c['FR_I'], L['CAP_BUF'] - 1)
        b.clear(c['FR_TMP4'])
        b.sub_cell(c['FR_I'], c['FR_TMP'], c['FR_TMP4'])
        import indice as _idx
        _idx.escribir_idx(b, corredor=L['CORREDOR'], base=L['B_BUF'],
                          idx=c['FR_I'], val=c['FR_C'], tmp=L['COR_TMP'])
        b.clear(c['FR_I'])
        b.add(c['FR_TMP'], 1)
        b.clear(c['FR_FLAG'])
        pars.menor('FR_TMP', 'FR_TMP2', 'FR_FLAG')

    b.while_(c['FR_FLAG'], vuelta)
    # detectar CFF suelto (byte 0 == 1) o sfnt
    b.clear(L['W0']); b.clear(L['W1'])
    fbf.leer_byte(e, L['W0'], L['W1'])
    e.igual_const(L['W1'], 1, L['W2'])

    def raw_cff():
        for nombre in ('T_HEAD', 'T_MAXP', 'T_HHEA', 'T_HMTX', 'T_LOCA',
                       'T_GLYF', 'T_CMAP', 'T_CFF', 'NUM_HM'):
            e.clear(L[nombre])
        e.clear(L['CFF_BASE'])
        e.set(L['UPM'], 1000)
        e.set(L['LOCA_FMT'], 0)
        e.set(L['ES_CFF'], 1)
        e.set(L['CFF_BASE'], 0)
        fbf.emitir_parsear_cff(e)

    def sfnt():
        fbf.emitir_parsear_sfnt(e)
    e.if_nonzero(L['W2'], raw_cff)
    e.if_zero(L['W2'], sfnt)
    for n in ('W0', 'W1', 'W2'):
        b.clear(L[n])


def _sumar16(e, cell):
    """cell = (cell + 65535) mod 65536 (ya viene de suma < 131070)."""
    W = e.L['W18']
    e.set(W, 65536)
    e.lt(cell, W, e.L['W19'])
    def resta():
        e.sub_celda(cell, W)
    e.if_zero(e.L['W19'], resta)


def _gid_cmap4(e, cp, sub, out):
    b = e.b; L = e.L
    W = [L['W%d' % (20 + i)] for i in range(12)]
    H = [L['H%d' % (40 + i)] for i in range(20)]
    e.clear(out)
    e.clear(W[0]); e.copy(sub, W[0]); e.add(W[0], 6)
    fbf.leer_u16(e, W[0], W[1])        # segCountX2
    e.div2(W[1], H[0])                 # segCount
    # bases: start = sub+16+segCountX2 ; delta=+16+2x ; range=+16+3x
    e.clear(H[1]); e.copy(sub, H[1]); e.add(H[1], 16)
    e.add_cell(H[1], W[1])             # startBase
    e.clear(H[2]); e.copy(H[1], H[2]); e.add_cell(H[2], W[1])  # deltaBase
    e.clear(H[3]); e.copy(H[2], H[3]); e.add_cell(H[3], W[1])  # rangeBase
    e.clear(H[4])                      # i
    e.clear(H[5]); b.set(H[5], 1)      # seguir
    def paso():
        b.clear(H[5])
        e.lt(H[4], H[0], H[6])         # i < segCount
        def cuerpo():
            # end = u16(sub+14+2*i)
            e.clear(W[2]); e.copy(sub, W[2]); e.add(W[2], 14)
            e.clear(W[3]); e.copy(H[4], W[3]); e.add_cell(W[3], W[3])
            e.add_cell(W[2], W[3])
            fbf.leer_u16(e, W[2], W[4])
            e.lt(W[4], cp, H[7])       # end < cp -> siguiente
            def siguiente():
                b.add(H[4], 1)
                b.set(H[5], 1)
            def en_seg():
                # delta
                e.clear(W[5]); e.copy(H[2], W[5]); e.add_cell(W[5], W[3])
                fbf.leer_u16(e, W[5], H[9])
                # rangeOffset y su direccion
                e.clear(W[5]); e.copy(H[3], W[5]); e.add_cell(W[5], W[3])
                fbf.leer_u16(e, W[5], H[10])
                e.igual_const(H[10], 0, H[11])
                def directo():
                    e.clear(out); e.copy(cp, out); e.add_cell(out, H[9])
                    _sumar16(e, out)
                def indirecto():
                    e.clear(W[7]); e.copy(W[5], W[7])
                    e.add_cell(W[7], H[10])
                    e.clear(H[12]); e.copy(cp, H[12])
                    e.sub_celda(H[12], W[6])
                    e.add_cell(H[12], H[12])
                    e.add_cell(W[7], H[12])
                    fbf.leer_u16(e, W[7], out)
                    e.igual_const(out, 0, H[13])
                    def suma():
                        e.add_cell(out, H[9])
                        _sumar16(e, out)
                    e.if_zero(H[13], suma)
                e.if_nonzero(H[11], directo)
                e.if_zero(H[11], indirecto)
                b.clear(H[5])
            def dentro():
                # start = u16(startBase+2*i)
                e.clear(W[5]); e.copy(H[1], W[5]); e.add_cell(W[5], W[3])
                fbf.leer_u16(e, W[5], W[6])
                e.lt(cp, W[6], H[8])   # cp < start -> siguiente
                e.if_nonzero(H[8], siguiente)
                e.if_zero(H[8], en_seg)
            e.if_nonzero(H[7], siguiente)
            e.if_zero(H[7], dentro)
        e.if_nonzero(H[6], cuerpo)
    b.while_(H[5], paso)


def _gid_cmap12(e, cp, sub, out):
    b = e.b; L = e.L
    W = [L['W%d' % (20 + i)] for i in range(10)]
    H = [L['H%d' % (40 + i)] for i in range(20)]
    e.clear(out)
    e.clear(W[0]); e.copy(sub, W[0]); e.add(W[0], 12)
    fbf.leer_u32(e, W[0], H[0])        # nGroups
    e.clear(H[1])                      # i
    e.clear(H[2]); b.set(H[2], 1)      # seguir
    def paso():
        b.clear(H[2])
        e.lt(H[1], H[0], H[3])
        def cuerpo():
            e.clear(W[1]); e.copy(H[1], W[1])
            e.set(W[2], 12); e.mul_celda(W[1], W[2], W[3])
            e.clear(W[4]); e.copy(sub, W[4]); e.add(W[4], 16)
            e.add_cell(W[4], W[3])
            fbf.leer_u32(e, W[4], W[5])    # startChar
            e.clear(W[6]); e.copy(W[4], W[6]); e.add(W[6], 4)
            fbf.leer_u32(e, W[6], W[7])    # endChar
            e.clear(W[8]); e.copy(W[4], W[8]); e.add(W[8], 8)
            fbf.leer_u32(e, W[8], W[9])    # startGlyph
            e.lt(cp, W[5], H[4])           # cp < start
            e.lt(W[7], cp, H[5])           # end < cp
            b.clear(H[6]); b.or_(H[4], H[5], H[6], H[7])
            def dentro():
                e.clear(out); e.copy(W[9], out)
                e.clear(H[8]); e.copy(cp, H[8]); e.sub_celda(H[8], W[5])
                e.add_cell(out, H[8])
                b.clear(H[2])
            def fuera():
                b.add(H[1], 1)
                b.set(H[2], 1)
            e.if_zero(H[6], dentro)
            e.if_nonzero(H[6], fuera)
        e.if_nonzero(H[3], cuerpo)
    b.while_(H[2], paso)


def emitir_gid_actual(b, pars, fr, L, code_cell, out_gid):
    """Resuelve el GID del codigo actual (ya con Type0 emparejado)."""
    c = fr.c
    st = fr.st
    e = fbf._Ops(b, L)
    b.clear(out_gid)
    b.clear(c['FR_F1']); b.copy(st['FR_CODE2'], c['FR_F1'], SCRATCH)
    def code2():
        b.clear(out_gid); b.copy(code_cell, out_gid, SCRATCH)
    b.if_(c['FR_F1'], code2)
    b.clear(c['FR_F1'])
    b.is_zero(st['FR_CODE2'], c['FR_F1'], c['FR_TMP4'], SCRATCH)
    def simple():
        b.clear(c['FR_I']); b.copy(code_cell, c['FR_I'], SCRATCH)
        b.clear(c['FR_C']); b.clear(c['FR_TMP4'])
        inflate.leer_dinamico(b, FR_ENC_UC_LOG, c['FR_I'], c['FR_C'],
                              c['FR_TMP4'])
        e.igual_const(L['T_CMAP'], 0, c['FR_F2'])

        def con_cmap():
            W = [L['W%d' % i] for i in range(20)]
            H = [L['H%d' % i] for i in range(40)]
            # numTables en T_CMAP+2
            e.clear(H[0]); e.copy(L['T_CMAP'], H[0]); e.add(H[0], 2)
            fbf.leer_u16(e, H[0], H[1])
            e.clear(H[2])                  # i
            e.clear(H[3])                  # sub
            e.clear(H[4])                  # fmt
            e.clear(H[5]); b.set(H[5], 1)  # seguir mientras i<num y sub==0
            def busca():
                b.clear(H[5])
                e.lt(H[2], H[1], H[6])
                def cuerpo():
                    # rec = T_CMAP+4+8*i
                    e.clear(W[0]); e.copy(L['T_CMAP'], W[0]); e.add(W[0], 4)
                    e.clear(W[6]); e.copy(H[2], W[6])
                    for _ in range(3):
                        e.add_cell(W[6], W[6])
                    e.add_cell(W[0], W[6])
                    fbf.leer_u16(e, W[0], W[1])   # platform
                    e.clear(W[2]); e.copy(W[0], W[2]); e.add(W[2], 2)
                    fbf.leer_u16(e, W[2], W[3])   # encoding (no usado)
                    e.clear(W[4]); e.copy(W[0], W[4]); e.add(W[4], 4)
                    fbf.leer_u32(e, W[4], W[5])   # offset
                    e.clear(W[7]); e.copy(L['T_CMAP'], W[7])
                    e.add_cell(W[7], W[5])
                    fbf.leer_u16(e, W[7], W[8])   # format
                    e.igual_const(W[8], 4, W[9])
                    e.igual_const(W[8], 12, W[10])
                    b.clear(W[11]); b.or_(W[9], W[10], W[11], W[12])
                    e.igual_const(W[1], 3, W[13])
                    e.igual_const(W[1], 0, W[14])
                    b.clear(W[15]); b.or_(W[13], W[14], W[15], W[16])
                    b.clear(W[17]); b.and_(W[11], W[15], W[17], W[16])
                    def toma():
                        b.clear(H[3]); b.copy(W[7], H[3], SCRATCH)
                        b.clear(H[4]); b.copy(W[8], H[4], SCRATCH)
                    b.if_(W[17], toma)
                    b.add(H[2], 1)
                    e.lt(H[2], H[1], H[18])
                    e.igual_const(H[3], 0, H[19])
                    b.clear(H[5]); b.and_(H[18], H[19], H[5], H[20])
                e.if_nonzero(H[6], cuerpo)
            b.while_(H[5], busca)
            e.igual_const(H[4], 4, H[21])
            def f4():
                _gid_cmap4(e, c['FR_C'], H[3], out_gid)
            e.if_nonzero(H[21], f4)
            e.igual_const(H[4], 12, H[21])
            def f12():
                _gid_cmap12(e, c['FR_C'], H[3], out_gid)
            e.if_nonzero(H[21], f12)
        e.if_zero(c['FR_F2'], con_cmap)

        def sin_cmap():
            b.clear(out_gid); b.copy(code_cell, out_gid, SCRATCH)
        e.if_nonzero(c['FR_F2'], sin_cmap)
    b.if_(c['FR_F1'], simple)
