"""Filtros de stream PDF en streaming real (modo pull) para BF puro.

Amplía `filtros.py` con decodificadores que no materializan el stream en un
buffer acotado por `cap`: leen bytes de entrada bajo demanda con un callback
BF (`entrada(b, out, ok)`) y entregan un byte de salida por llamada
(`siguiente_flujo`).  El estado vive en una zona `work` contigua y se conserva
entre llamadas, así que se reanudan al llenar un trozo de contenido y se
pueden encadenar filtros.

Filtros pull:
  - `asciihex`: ASCIIHexDecode (pares hex, ignora blancos PDF, `>` o byte no
    válido termina, nibble impar completado con 0).
  - `ascii85`: ASCII85Decode (`!`..`u` en grupos de 5, `z` en frontera, `~>`
    o `~` termina, grupos parciales rellenados con `u` que producen n-1
    bytes; el valor del grupo se reduce módulo 2^32).
  - `runlength`: RunLengthDecode (0..127 literales, 129..255 repeticiones,
    128 fin).
  - `lzw`: LZWDecode MSB-first, 9..12 bits, Clear 256, EOD 257,
    `early_change` 0/1 constante o leído de una celda.  Diccionario con
    prefijo y sufijo empaquetados en una celda (prefijo<<12 | sufijo) y pila
    de salida indexada.

Predictor (push):
  - `disposicion_predictor`/`iniciar_predictor`/`empujar_predictor`:
    predictores TIFF 2 y PNG 10..15 de 8 bits por componente.  Consume un
    byte crudo y produce 0 bytes (el byte de tipo que precede a cada fila PNG)
    o 1 byte reconstruido.  En modo normal (`imagen=False`) la fila anterior
    se guarda en `ROWA` (tope `max_row`, por defecto 1024) y una cola `Q` de
    `colors` bytes para el arriba-izquierda; en modo `imagen=True` lee la
    salida ya escrita en `base_logica` usando `pos_cell` (índice absoluto del
    siguiente byte), sin buffer de fila.

Los intrínsecos aritméticos (`indice.menor_rapida`, `resta_rapida`,
`desplazar_izq_pow2`, `descomponer_pow2`) tienen caída lenta en BF puro; el
resto son los ocho órdenes estándar.  `filtros.py` no se modifica.
"""

from bfasm import BF
import filtros
import indice

__all__ = [
    'disposicion_flujo', 'tamano_flujo', 'iniciar_flujo', 'siguiente_flujo',
    'disposicion_predictor', 'iniciar_predictor', 'empujar_predictor',
    'MAX_FILA_PRED', 'MAX_BPP_PRED', 'LZW_MAX_ENTRADAS',
]

LZW_MAX_ENTRADAS = 4096
MAX_FILA_PRED = 1024
MAX_BPP_PRED = 32
N_FLAGS = 32

_SCR = list(filtros.SCRATCH) + ['F%d' % i for i in range(N_FLAGS)]
_ARIT = ['ARQ'] + ['A%d' % i for i in range(12)]
_COMUN = ['INB', 'INOK']

_ESCALARES = {
    'asciihex': ['FIN', 'PEND', 'NIB', 'RAW', 'CLASE', 'ESHEX', 'DIG',
                 'TMP', 'LOOP'],
    'ascii85': ['FIN', 'NOUT', 'PIDX', 'CNT', 'ACC', 'RAW', 'OK',
                'DIG', 'TMP', 'TMP2', 'T0', 'T1', 'T2', 'NPAR',
                'B0', 'B1', 'B2', 'B3', 'LOOP', 'LOOP2'],
    'runlength': ['FIN', 'MODO', 'REM', 'RAW', 'REP', 'TMP', 'TMP2',
                  'LOOP'],
    'lzw': ['FIN', 'OK', 'RAW', 'NBITS', 'CURB', 'WIDTH', 'EARLY',
            'CODE', 'BIT', 'NEXT', 'PREV', 'PREV_VALID', 'PREV_FIRST',
            'FIRST', 'TRAZA', 'SP', 'DVAL', 'DPREV', 'DSUF', 'VAL',
            'EXTRA', 'TMP', 'TMP2', 'LOOP', 'LOOP2', 'LEIDO', 'CNTG'],
}
_ARRAYS = {
    'asciihex': [],
    'ascii85': [],
    'runlength': [],
    'lzw': [('DICC', LZW_MAX_ENTRADAS), ('PILA', LZW_MAX_ENTRADAS)],
}


def _layout(work, escalares, arrays):
    C = {'work': work, 'R': work, 'cap': 0}
    nombres = list(_SCR) + list(_ARIT) + list(_COMUN) + list(escalares)
    ocupado = work + 1
    C['_TODOS'] = list(nombres)
    for nombre in nombres:
        C[nombre] = ocupado
        ocupado += 1
    max_idx = 0
    for _nombre, tam in arrays:
        if tam - 1 > max_idx:
            max_idx = tam - 1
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
    C['_libres'] = None
    return C


def disposicion_flujo(filtro, *, work=0):
    if filtro not in _ESCALARES:
        raise ValueError('filtro de flujo desconocido: %r' % (filtro,))
    return _layout(work, _ESCALARES[filtro], _ARRAYS[filtro])


def tamano_flujo(filtro):
    return disposicion_flujo(filtro, work=0)['TAM_TRABAJO']


def _prep_flags(C):
    if C['_libres'] is None:
        C['_nombres_flag'] = {'F%d' % i: 'F%d' % i for i in range(N_FLAGS)}
        C['_flag_nombre'] = {C['F%d' % i]: 'F%d' % i
                             for i in range(N_FLAGS)}
        C['_libres'] = ['F%d' % i for i in range(N_FLAGS - 1, -1, -1)]
    return C['_libres']


def _toma(C):
    libres = _prep_flags(C)
    if not libres:
        raise AssertionError('sin celdas de bandera libres')
    return C[libres.pop()]


def _suelta(C, celda):
    if isinstance(celda, str):
        celda = C[celda]
    _prep_flags(C).append(C['_flag_nombre'][celda])


def _es_flag(C, celda):
    _prep_flags(C)
    return celda in C['_flag_nombre']


def _si(b, C, cond, body):
    cond = C[cond] if isinstance(cond, str) else cond
    try:
        b.if_(cond, body)
    finally:
        if _es_flag(C, cond):
            _suelta(C, cond)


def _mientras(b, C, cond, body):
    cond = C[cond] if isinstance(cond, str) else cond
    try:
        b.while_(cond, body)
    finally:
        if _es_flag(C, cond):
            _suelta(C, cond)


# ---------------------------------------------------------------------------
# Aritmética con intrínseco + caída lenta en BF puro
# ---------------------------------------------------------------------------

def _limpia_arit(b, C):
    for i in range(12):
        b.clear(C['A%d' % i])


def _lt(b, C, x, y, out):
    indice.menor_rapida(b, anchor=C['ARQ'], a=x, bb=y, out=out,
                        t=C['A0'], u=C['A1'], tmp=C['A2'],
                        scratch=C['A3'])
    for i in range(4):
        b.clear(C['A%d' % i])


def _resta(b, C, dst, x, y):
    indice.resta_rapida(b, anchor=C['ARQ'], dst=dst, a=x, bb=y,
                        t0=C['A0'], t1=C['A1'], t2=C['A2'])
    for i in range(3):
        b.clear(C['A%d' % i])


def _shift_izq(b, C, shift, val, out):
    b.clear(out)
    b.clear(C['A0'])
    b.clear(C['A1'])
    indice.desplazar_izq_pow2(b, anchor=C['ARQ'], shift=shift, val=val,
                             out=out, kcell=C['A0'], t1=C['A1'])
    b.clear(C['A0'])
    b.clear(C['A1'])


def _split(b, C, shift, val, q, rem):
    b.clear(q)
    b.clear(rem)
    _limpia_arit(b, C)
    indice.descomponer_pow2(b, anchor=C['ARQ'], shift=shift, val=val,
                           q=q, rem=rem, kcell=C['A0'], flag=C['A1'],
                           less=C['A2'], ge=C['A3'], t1=C['A4'],
                           t2=C['A5'], t3=C['A6'], t4=C['A7'])
    for i in range(8):
        b.clear(C['A%d' % i])


def _poner_const(b, C, addr, val):
    b.clear(addr)
    if val:
        if val <= 128:
            b.add(addr, val)
        else:
            b.set(addr, val)


def _copia(b, C, dst, src):
    filtros._copiar(b, C, dst, src)


def _suma(b, C, dst, src):
    assert dst != src
    filtros._sumar(b, C, dst, src)


def _doble(b, C, dst):
    _shift_izq(b, C, 1, dst, C['A8'])
    _copia(b, C, dst, C['A8'])
    b.clear(C['A8'])


def _igu_const(b, C, x, k, out):
    filtros._igual_const(b, C, x, k, out)


def _es_cero(b, C, x, out):
    b.clear(out)
    b.set(out, 1)
    b.clear(C['S5'])
    b.clear(C['S6'])
    b.copy(x, C['S5'], C['S6'])
    _si(b, C, C['S5'], lambda: b.clear(out))
    b.clear(C['S6'])


def _no_cero(b, C, x, out):
    b.clear(out)
    b.clear(C['S5'])
    b.clear(C['S6'])
    b.copy(x, C['S5'], C['S6'])
    def si():
        b.set(out, 1)
    _si(b, C, C['S5'], si)
    b.clear(C['S6'])


def _no_bool(b, C, x, out):
    _poner_const(b, C, out, 1)
    b.clear(C['A8'])
    b.clear(C['A9'])
    b.copy(x, C['A8'], C['A9'])
    _si(b, C, C['A8'], lambda: b.clear(out))
    b.clear(C['A9'])


def _igual_celda(b, C, x, y, out):
    _resta(b, C, C['A9'], x, y)
    _es_cero(b, C, C['A9'], out)


def _menor_o_igual(b, C, x, y, out):
    tmp = _toma(C)
    _lt(b, C, y, x, tmp)
    _no_bool(b, C, tmp, out)
    _suelta(C, tmp)


def _leer_arr(b, C, nombre, idx, out):
    b.clear(C['COR_TMP'])
    indice.leer_idx(b, corredor=C['A'], base=C['B'][nombre], idx=idx,
                    out=out, tmp=C['COR_TMP'])


def _escribir_arr(b, C, nombre, idx, val):
    b.clear(C['COR_TMP'])
    indice.escribir_idx(b, corredor=C['A'], base=C['B'][nombre], idx=idx,
                        val=val, tmp=C['COR_TMP'])


def _iniciar_comun(b, C):
    for nombre in C['_TODOS']:
        b.clear(C[nombre])


# ---------------------------------------------------------------------------
# ASCIIHexDecode
# ---------------------------------------------------------------------------

def _clasificar_hex(b, C, raw, clase, dig, eshex):
    b.clear(clase)
    b.clear(dig)
    b.clear(eshex)
    for k in (0, 9, 10, 12, 13, 32):
        c = _toma(C)
        _igu_const(b, C, raw, k, c)
        _si(b, C, c, lambda: _poner_const(b, C, clase, 1))
    for lo, base in ((48, 48), (65, 55), (97, 87)):
        _poner_const(b, C, C['A8'], lo)
        c1 = _toma(C)
        _menor_o_igual(b, C, C['A8'], raw, c1)
        _poner_const(b, C, C['A8'], lo + 10)
        c2 = _toma(C)
        _lt(b, C, raw, C['A8'], c2)
        b.clear(C['A8'])
        c3 = _toma(C)
        b.and_(c1, c2, c3, C['A8'])
        _suelta(C, c1)
        _suelta(C, c2)
        def rango(base=base):
            c4 = _toma(C)
            _es_cero(b, C, clase, c4)
            def pon():
                _poner_const(b, C, eshex, 1)
                _poner_const(b, C, C['A8'], base)
                _resta(b, C, dig, raw, C['A8'])
            _si(b, C, c4, pon)
        _si(b, C, c3, rango)


def _asciihex_siguiente(b, C, entrada, out, ok):
    b.clear(out)
    b.clear(ok)
    cfin = _toma(C)
    _es_cero(b, C, C['FIN'], cfin)
    def activo():
        c = _toma(C)
        b.set(c, 1)
        def vuelta():
            b.set(c, 0)
            entrada(b, C['INB'], C['INOK'])
            c1 = _toma(C)
            _es_cero(b, C, C['INOK'], c1)
            def eof():
                c2 = _toma(C)
                _no_cero(b, C, C['PEND'], c2)
                def par():
                    _copia(b, C, C['TMP'], C['NIB'])
                    for _ in range(4):
                        _doble(b, C, C['TMP'])
                    _copia(b, C, out, C['TMP'])
                    _poner_const(b, C, C['PEND'], 0)
                    _poner_const(b, C, ok, 1)
                _si(b, C, c2, par)
                _poner_const(b, C, C['FIN'], 1)
            _si(b, C, c1, eof)
            c3 = _toma(C)
            _es_cero(b, C, C['FIN'], c3)
            def proceso():
                _clasificar_hex(b, C, C['INB'], C['CLASE'], C['DIG'],
                                C['ESHEX'])
                c4 = _toma(C)
                _no_cero(b, C, C['ESHEX'], c4)
                c4n = _toma(C)
                _es_cero(b, C, C['ESHEX'], c4n)
                def hexdig():
                    c5 = _toma(C)
                    _es_cero(b, C, C['PEND'], c5)
                    c6 = _toma(C)
                    _no_cero(b, C, C['PEND'], c6)
                    def primero():
                        _copia(b, C, C['NIB'], C['DIG'])
                        _poner_const(b, C, C['PEND'], 1)
                        b.set(c, 1)
                    _si(b, C, c5, primero)
                    def segundo():
                        _copia(b, C, C['TMP'], C['NIB'])
                        for _ in range(4):
                            _doble(b, C, C['TMP'])
                        _suma(b, C, C['TMP'], C['DIG'])
                        _copia(b, C, out, C['TMP'])
                        _poner_const(b, C, C['PEND'], 0)
                        _poner_const(b, C, ok, 1)
                    _si(b, C, c6, segundo)
                _si(b, C, c4, hexdig)
                def no_hex():
                    c8 = _toma(C)
                    _igu_const(b, C, C['CLASE'], 1, c8)
                    def blanco():
                        _poner_const(b, C, c, 1)
                    _si(b, C, c8, blanco)
                    c9 = _toma(C)
                    _igu_const(b, C, C['CLASE'], 1, c9)
                    c10 = _toma(C)
                    _es_cero(b, C, c9, c10)
                    _suelta(C, c9)
                    def termina():
                        c11 = _toma(C)
                        _no_cero(b, C, C['PEND'], c11)
                        def par():
                            _copia(b, C, C['TMP'], C['NIB'])
                            for _ in range(4):
                                _doble(b, C, C['TMP'])
                            _copia(b, C, out, C['TMP'])
                            _poner_const(b, C, C['PEND'], 0)
                            _poner_const(b, C, ok, 1)
                        _si(b, C, c11, par)
                        _poner_const(b, C, C['FIN'], 1)
                    _si(b, C, c10, termina)
                _si(b, C, c4n, no_hex)
            _si(b, C, c3, proceso)
        try:
            b.while_(c, vuelta)
        finally:
            _suelta(C, c)
    _si(b, C, cfin, activo)


# ---------------------------------------------------------------------------
# ASCII85Decode
# ---------------------------------------------------------------------------

def _a85_mul_add(b, C, dig):
    _shift_izq(b, C, 6, C['ACC'], C['T0'])
    _shift_izq(b, C, 4, C['ACC'], C['T1'])
    _shift_izq(b, C, 2, C['ACC'], C['T2'])
    _copia(b, C, C['TMP'], C['T0'])
    _suma(b, C, C['TMP'], C['T1'])
    _suma(b, C, C['TMP'], C['T2'])
    _suma(b, C, C['TMP'], C['ACC'])
    _suma(b, C, C['TMP'], dig)
    _copia(b, C, C['ACC'], C['TMP'])


def _a85_extraer(b, C):
    _copia(b, C, C['TMP'], C['ACC'])
    _split(b, C, 8, C['TMP'], C['TMP2'], C['B3'])
    _copia(b, C, C['TMP'], C['TMP2'])
    _split(b, C, 8, C['TMP'], C['TMP2'], C['B2'])
    _copia(b, C, C['TMP'], C['TMP2'])
    _split(b, C, 8, C['TMP'], C['TMP2'], C['B1'])
    _copia(b, C, C['TMP'], C['TMP2'])
    _split(b, C, 8, C['TMP'], C['TMP2'], C['B0'])


def _a85_preparar_parcial(b, C):
    _copia(b, C, C['NPAR'], C['CNT'])
    c = _toma(C)
    _poner_const(b, C, c, 1)
    def relleno():
        _poner_const(b, C, c, 0)
        _poner_const(b, C, C['TMP'], 5)
        _resta(b, C, C['TMP2'], C['TMP'], C['CNT'])
        c1 = _toma(C)
        _no_cero(b, C, C['TMP2'], c1)
        def no_lleno():
            _poner_const(b, C, C['DIG'], 84)
            _a85_mul_add(b, C, C['DIG'])
            b.add(C['CNT'], 1)
            _poner_const(b, C, c, 1)
        _si(b, C, c1, no_lleno)
    try:
        b.while_(c, relleno)
    finally:
        _suelta(C, c)
    _a85_extraer(b, C)
    _poner_const(b, C, C['CNT'], 0)
    _poner_const(b, C, C['ACC'], 0)
    _copia(b, C, C['TMP'], C['NPAR'])
    b.sub(C['TMP'], 1)
    _copia(b, C, C['NOUT'], C['TMP'])
    _poner_const(b, C, C['PIDX'], 0)


def _a85_pop(b, C, out, ok):
    for k, nombre in enumerate(('B0', 'B1', 'B2', 'B3')):
        c = _toma(C)
        _igu_const(b, C, C['PIDX'], k, c)
        _si(b, C, c, lambda nombre=nombre: _copia(b, C, out, C[nombre]))
    _poner_const(b, C, ok, 1)
    b.add(C['PIDX'], 1)
    b.sub(C['NOUT'], 1)


def _ascii85_siguiente(b, C, entrada, out, ok):
    b.clear(out)
    b.clear(ok)
    c0 = _toma(C)
    _no_cero(b, C, C['NOUT'], c0)
    _si(b, C, c0, lambda: _a85_pop(b, C, out, ok))
    c1 = _toma(C)
    _es_cero(b, C, ok, c1)
    def sin_salida():
        cfin = _toma(C)
        _es_cero(b, C, C['FIN'], cfin)
        def activo():
            c = _toma(C)
            _poner_const(b, C, c, 1)
            def vuelta():
                entrada(b, C['INB'], C['INOK'])
                c2 = _toma(C)
                _es_cero(b, C, C['INOK'], c2)
                c2n = _toma(C)
                _no_cero(b, C, C['INOK'], c2n)
                def eof():
                    c3 = _toma(C)
                    _no_cero(b, C, C['CNT'], c3)
                    _si(b, C, c3, lambda: _a85_preparar_parcial(b, C))
                    _poner_const(b, C, C['FIN'], 1)
                _si(b, C, c2, eof)
                def hay_byte():
                    # digito 33..117
                    c5 = _toma(C)
                    _poner_const(b, C, C['TMP'], 33)
                    _menor_o_igual(b, C, C['TMP'], C['INB'], c5)
                    c6 = _toma(C)
                    _poner_const(b, C, C['TMP'], 117)
                    _menor_o_igual(b, C, C['INB'], C['TMP'], c6)
                    c7 = _toma(C)
                    b.and_(c5, c6, c7, C['TMP'])
                    _suelta(C, c5)
                    _suelta(C, c6)
                    c7n = _toma(C)
                    _es_cero(b, C, c7, c7n)
                    b.clear(C['TMP'])
                    def es_dig():
                        _poner_const(b, C, C['TMP'], 33)
                        _resta(b, C, C['TMP2'], C['INB'], C['TMP'])
                        _a85_mul_add(b, C, C['TMP2'])
                        b.add(C['CNT'], 1)
                        c8 = _toma(C)
                        _igu_const(b, C, C['CNT'], 5, c8)
                        def completo():
                            _a85_extraer(b, C)
                            _poner_const(b, C, C['CNT'], 0)
                            _poner_const(b, C, C['ACC'], 0)
                            _poner_const(b, C, C['NOUT'], 4)
                            _poner_const(b, C, C['PIDX'], 0)
                        _si(b, C, c8, completo)
                    _si(b, C, c7, es_dig)
                    def no_dig():
                        # blancos
                        c11 = _toma(C)
                        _poner_const(b, C, c11, 0)
                        for k in (0, 9, 10, 12, 13, 32):
                            ck = _toma(C)
                            _igu_const(b, C, C['INB'], k, ck)
                            def marca():
                                _poner_const(b, C, c11, 1)
                            _si(b, C, ck, marca)
                        c12 = _toma(C)
                        _es_cero(b, C, c11, c12)
                        c13 = _toma(C)
                        _no_cero(b, C, c11, c13)
                        def no_blanco():
                            c14 = _toma(C)
                            _igu_const(b, C, C['INB'], 122, c14)
                            c15 = _toma(C)
                            _es_cero(b, C, c14, c15)
                            def es_z():
                                c16 = _toma(C)
                                _es_cero(b, C, C['CNT'], c16)
                                def ceros():
                                    for n in ('B0', 'B1', 'B2', 'B3'):
                                        _poner_const(b, C, C[n], 0)
                                    _poner_const(b, C, C['NOUT'], 4)
                                    _poner_const(b, C, C['PIDX'], 0)
                                _si(b, C, c16, ceros)
                            _si(b, C, c14, es_z)
                            def no_z():
                                c17 = _toma(C)
                                _igu_const(b, C, C['INB'], 126, c17)
                                def fin_tilde():
                                    c18 = _toma(C)
                                    _no_cero(b, C, C['CNT'], c18)
                                    _si(b, C, c18,
                                        lambda: _a85_preparar_parcial(b, C))
                                    _poner_const(b, C, C['FIN'], 1)
                                _si(b, C, c17, fin_tilde)
                            _si(b, C, c15, no_z)
                        _si(b, C, c12, no_blanco)
                    _si(b, C, c7n, no_dig)
                _si(b, C, c2n, hay_byte)
                # LOOP = (NOUT == 0 && FIN == 0)
                ca = _toma(C)
                cb = _toma(C)
                _es_cero(b, C, C['NOUT'], ca)
                _es_cero(b, C, C['FIN'], cb)
                cc = _toma(C)
                b.and_(ca, cb, cc, C['TMP'])
                _suelta(C, ca)
                _suelta(C, cb)
                _poner_const(b, C, c, 0)
                _si(b, C, cc, lambda: _poner_const(b, C, c, 1))
            try:
                b.while_(c, vuelta)
            finally:
                _suelta(C, c)
            c21 = _toma(C)
            _no_cero(b, C, C['NOUT'], c21)
            _si(b, C, c21, lambda: _a85_pop(b, C, out, ok))
        _si(b, C, cfin, activo)
    _si(b, C, c1, sin_salida)


# ---------------------------------------------------------------------------
# RunLengthDecode
# ---------------------------------------------------------------------------

def _runlength_siguiente(b, C, entrada, out, ok):
    b.clear(out)
    b.clear(ok)
    cfin = _toma(C)
    _es_cero(b, C, C['FIN'], cfin)
    def activo():
        c = _toma(C)
        _poner_const(b, C, c, 1)
        def vuelta():
            _poner_const(b, C, c, 0)
            c1 = _toma(C)
            _igu_const(b, C, C['MODO'], 1, c1)
            c5 = _toma(C)
            _igu_const(b, C, C['MODO'], 2, c5)
            c7 = _toma(C)
            _es_cero(b, C, C['MODO'], c7)
            def literal():
                entrada(b, C['INB'], C['INOK'])
                c2 = _toma(C)
                _es_cero(b, C, C['INOK'], c2)
                _si(b, C, c2, lambda: _poner_const(b, C, C['FIN'], 1))
                c3 = _toma(C)
                _no_cero(b, C, C['INOK'], c3)
                def sale():
                    _copia(b, C, out, C['INB'])
                    _poner_const(b, C, ok, 1)
                    b.sub(C['REM'], 1)
                    c4 = _toma(C)
                    _es_cero(b, C, C['REM'], c4)
                    _si(b, C, c4,
                        lambda: _poner_const(b, C, C['MODO'], 0))
                _si(b, C, c3, sale)
            _si(b, C, c1, literal)
            def repetido():
                _copia(b, C, out, C['REP'])
                _poner_const(b, C, ok, 1)
                b.sub(C['REM'], 1)
                c6 = _toma(C)
                _es_cero(b, C, C['REM'], c6)
                _si(b, C, c6, lambda: _poner_const(b, C, C['MODO'], 0))
            _si(b, C, c5, repetido)
            def cabecera():
                entrada(b, C['INB'], C['INOK'])
                c8 = _toma(C)
                _es_cero(b, C, C['INOK'], c8)
                _si(b, C, c8, lambda: _poner_const(b, C, C['FIN'], 1))
                c9 = _toma(C)
                _no_cero(b, C, C['INOK'], c9)
                def hay():
                    _copia(b, C, C['RAW'], C['INB'])
                    c10 = _toma(C)
                    _igu_const(b, C, C['RAW'], 128, c10)
                    _si(b, C, c10,
                        lambda: _poner_const(b, C, C['FIN'], 1))
                    c11 = _toma(C)
                    _igu_const(b, C, C['RAW'], 128, c11)
                    c12 = _toma(C)
                    _es_cero(b, C, c11, c12)
                    _suelta(C, c11)
                    def nofin():
                        c13 = _toma(C)
                        _poner_const(b, C, C['TMP'], 128)
                        _lt(b, C, C['RAW'], C['TMP'], c13)
                        def lit():
                            _copia(b, C, C['REM'], C['RAW'])
                            b.add(C['REM'], 1)
                            _poner_const(b, C, C['MODO'], 1)
                            _poner_const(b, C, c, 1)
                        _si(b, C, c13, lit)
                        c14 = _toma(C)
                        _poner_const(b, C, C['TMP'], 128)
                        _lt(b, C, C['RAW'], C['TMP'], c14)
                        c15 = _toma(C)
                        _es_cero(b, C, c14, c15)
                        _suelta(C, c14)
                        def rep():
                            entrada(b, C['INB'], C['INOK'])
                            c16 = _toma(C)
                            _es_cero(b, C, C['INOK'], c16)
                            _si(b, C, c16,
                                lambda: _poner_const(b, C, C['FIN'], 1))
                            c17 = _toma(C)
                            _no_cero(b, C, C['INOK'], c17)
                            def valor():
                                _copia(b, C, C['REP'], C['INB'])
                                _poner_const(b, C, C['TMP'], 257)
                                _resta(b, C, C['REM'], C['TMP'], C['RAW'])
                                _poner_const(b, C, C['MODO'], 2)
                                _poner_const(b, C, c, 1)
                            _si(b, C, c17, valor)
                        _si(b, C, c15, rep)
                    _si(b, C, c12, nofin)
                _si(b, C, c9, hay)
            _si(b, C, c7, cabecera)
        try:
            b.while_(c, vuelta)
        finally:
            _suelta(C, c)
    _si(b, C, cfin, activo)


# ---------------------------------------------------------------------------
# LZWDecode
# ---------------------------------------------------------------------------

def _lzw_actualizar_ancho(b, C):
    for w in (9, 10, 11):
        c = _toma(C)
        _igu_const(b, C, C['WIDTH'], w, c)
        def si(w=w):
            _poner_const(b, C, C['TMP'], 1 << w)
            _resta(b, C, C['TMP2'], C['TMP'], C['EARLY'])
            c1 = _toma(C)
            _igual_celda(b, C, C['NEXT'], C['TMP2'], c1)
            _si(b, C, c1, lambda w=w: (
                _poner_const(b, C, C['WIDTH'], w + 1)))
        _si(b, C, c, si)


def _lzw_apilar(b, C, codigo):
    _copia(b, C, C['TRAZA'], codigo)
    _poner_const(b, C, C['SP'], 0)
    c = _toma(C)
    _poner_const(b, C, C['TMP'], 256)
    c1 = _toma(C)
    _lt(b, C, C['TRAZA'], C['TMP'], c1)
    _no_bool(b, C, c1, c)
    _suelta(C, c1)
    def vuelta():
        _leer_arr(b, C, 'DICC', C['TRAZA'], C['DVAL'])
        _split(b, C, 12, C['DVAL'], C['DPREV'], C['DSUF'])
        _escribir_arr(b, C, 'PILA', C['SP'], C['DSUF'])
        b.add(C['SP'], 1)
        _copia(b, C, C['TRAZA'], C['DPREV'])
        _poner_const(b, C, C['TMP'], 256)
        c2 = _toma(C)
        _lt(b, C, C['TRAZA'], C['TMP'], c2)
        _no_bool(b, C, c2, c)
        _suelta(C, c2)
    try:
        b.while_(c, vuelta)
    finally:
        _suelta(C, c)
    _copia(b, C, C['FIRST'], C['TRAZA'])
    _escribir_arr(b, C, 'PILA', C['SP'], C['TRAZA'])
    b.add(C['SP'], 1)


def _lzw_anadir(b, C, sufijo):
    c = _toma(C)
    _poner_const(b, C, C['TMP'], 4096)
    _lt(b, C, C['NEXT'], C['TMP'], c)
    def si():
        _shift_izq(b, C, 12, C['PREV'], C['DVAL'])
        _suma(b, C, C['DVAL'], sufijo)
        _escribir_arr(b, C, 'DICC', C['NEXT'], C['DVAL'])
        b.add(C['NEXT'], 1)
        _lzw_actualizar_ancho(b, C)
    _si(b, C, c, si)


def _lzw_siguiente(b, C, entrada, out, ok):
    b.clear(out)
    b.clear(ok)
    cfin = _toma(C)
    _es_cero(b, C, C['FIN'], cfin)
    def activo():
        c = _toma(C)
        _poner_const(b, C, c, 1)
        def vuelta():
            _poner_const(b, C, c, 0)
            c1 = _toma(C)
            _no_cero(b, C, C['SP'], c1)
            def pop():
                b.sub(C['SP'], 1)
                _leer_arr(b, C, 'PILA', C['SP'], out)
                _poner_const(b, C, ok, 1)
            _si(b, C, c1, pop)
            c2 = _toma(C)
            _es_cero(b, C, ok, c2)
            def resto():
                c3 = _toma(C)
                _no_cero(b, C, C['EXTRA'], c3)
                def extra():
                    _poner_const(b, C, C['EXTRA'], 0)
                    _copia(b, C, out, C['PREV_FIRST'])
                    _poner_const(b, C, ok, 1)
                _si(b, C, c3, extra)
                c4 = _toma(C)
                _es_cero(b, C, ok, c4)
                def sin_extra():
                    c5 = _toma(C)
                    _es_cero(b, C, C['FIN'], c5)
                    def lee_codigo():
                        _poner_const(b, C, C['CODE'], 0)
                        _poner_const(b, C, C['CNTG'], 0)
                        _poner_const(b, C, C['LEIDO'], 1)
                        cl = _toma(C)
                        _poner_const(b, C, cl, 1)
                        def bit_loop():
                            _poner_const(b, C, cl, 0)
                            c6 = _toma(C)
                            _es_cero(b, C, C['NBITS'], c6)
                            def carga():
                                entrada(b, C['INB'], C['INOK'])
                                c7 = _toma(C)
                                _es_cero(b, C, C['INOK'], c7)
                                def eof():
                                    _poner_const(b, C, C['FIN'], 1)
                                    _poner_const(b, C, C['LEIDO'], 0)
                                    _poner_const(b, C, C['CNTG'], 1000)
                                _si(b, C, c7, eof)
                                c8 = _toma(C)
                                _no_cero(b, C, C['INOK'], c8)
                                def hay():
                                    _copia(b, C, C['CURB'], C['INB'])
                                    _poner_const(b, C, C['NBITS'], 8)
                                _si(b, C, c8, hay)
                            _si(b, C, c6, carga)
                            c9 = _toma(C)
                            _no_cero(b, C, C['LEIDO'], c9)
                            def paso():
                                c10 = _toma(C)
                                _poner_const(b, C, C['TMP'], 128)
                                _lt(b, C, C['CURB'], C['TMP'], c10)
                                _no_bool(b, C, c10, C['BIT'])
                                _suelta(C, c10)
                                _copia(b, C, C['TMP2'], C['CURB'])
                                _suma(b, C, C['TMP2'], C['CURB'])
                                c11 = _toma(C)
                                _poner_const(b, C, C['TMP'], 256)
                                _lt(b, C, C['TMP2'], C['TMP'], c11)
                                _no_bool(b, C, c11, C['TMP'])
                                _suelta(C, c11)
                                _si(b, C, C['TMP'],
                                    lambda: b.sub(C['TMP2'], 256))
                                _copia(b, C, C['CURB'], C['TMP2'])
                                b.sub(C['NBITS'], 1)
                                _shift_izq(b, C, 1, C['CODE'], C['TMP'])
                                _copia(b, C, C['CODE'], C['TMP'])
                                _suma(b, C, C['CODE'], C['BIT'])
                                b.add(C['CNTG'], 1)
                                c12 = _toma(C)
                                _copia(b, C, C['TMP'], C['WIDTH'])
                                _lt(b, C, C['CNTG'], C['TMP'], c12)
                                _si(b, C, c12,
                                    lambda: _poner_const(b, C, cl, 1))
                            _si(b, C, c9, paso)
                        try:
                            b.while_(cl, bit_loop)
                        finally:
                            _suelta(C, cl)
                        c13 = _toma(C)
                        _no_cero(b, C, C['LEIDO'], c13)
                        def procesa():
                            c14 = _toma(C)
                            _igu_const(b, C, C['CODE'], 256, c14)
                            def clear():
                                _poner_const(b, C, C['NEXT'], 258)
                                _poner_const(b, C, C['WIDTH'], 9)
                                _poner_const(b, C, C['PREV_VALID'], 0)
                                _poner_const(b, C, C['SP'], 0)
                                _poner_const(b, C, C['EXTRA'], 0)
                                _poner_const(b, C, c, 1)
                            _si(b, C, c14, clear)
                            c15 = _toma(C)
                            _igu_const(b, C, C['CODE'], 256, c15)
                            c16 = _toma(C)
                            _es_cero(b, C, c15, c16)
                            _suelta(C, c15)
                            def no_clear():
                                c17 = _toma(C)
                                _igu_const(b, C, C['CODE'], 257, c17)
                                def eod():
                                    _poner_const(b, C, C['FIN'], 1)
                                _si(b, C, c17, eod)
                                c18 = _toma(C)
                                _igu_const(b, C, C['CODE'], 257, c18)
                                c19 = _toma(C)
                                _es_cero(b, C, c18, c19)
                                _suelta(C, c18)
                                def no_eod():
                                    c20 = _toma(C)
                                    _es_cero(b, C, C['PREV_VALID'], c20)
                                    c23 = _toma(C)
                                    _no_cero(b, C, C['PREV_VALID'], c23)
                                    def primero():
                                        c21 = _toma(C)
                                        _poner_const(b, C, C['TMP'], 256)
                                        _lt(b, C, C['CODE'], C['TMP'], c21)
                                        def ok1():
                                            _copia(b, C, out, C['CODE'])
                                            _poner_const(b, C, ok, 1)
                                            _copia(b, C, C['PREV'], C['CODE'])
                                            _copia(b, C, C['PREV_FIRST'],
                                                   C['CODE'])
                                            _poner_const(b, C,
                                                         C['PREV_VALID'], 1)
                                        _si(b, C, c21, ok1)
                                        c21n = _toma(C)
                                        _poner_const(b, C, C['TMP'], 256)
                                        _lt(b, C, C['CODE'], C['TMP'], c21n)
                                        c21b = _toma(C)
                                        _es_cero(b, C, c21n, c21b)
                                        _suelta(C, c21n)
                                        _si(b, C, c21b, lambda:
                                            _poner_const(b, C, C['FIN'], 1))
                                    def continuar():
                                        c24 = _toma(C)
                                        _igual_celda(b, C, C['CODE'],
                                                     C['NEXT'], c24)
                                        c25 = _toma(C)
                                        _lt(b, C, C['CODE'], C['NEXT'], c25)
                                        cne = _toma(C)
                                        _es_cero(b, C, c24, cne)
                                        cnlt = _toma(C)
                                        _es_cero(b, C, c25, cnlt)
                                        cbad = _toma(C)
                                        b.and_(cne, cnlt, cbad, C['TMP'])
                                        _suelta(C, cne)
                                        _suelta(C, cnlt)
                                        def especial():
                                            _poner_const(b, C, C['EXTRA'], 1)
                                            _lzw_apilar(b, C, C['PREV'])
                                            _lzw_anadir(b, C, C['PREV_FIRST'])
                                            _copia(b, C, C['PREV'], C['CODE'])
                                            _poner_const(b, C, c, 1)
                                        _si(b, C, c24, especial)
                                        def normal():
                                            _lzw_apilar(b, C, C['CODE'])
                                            _lzw_anadir(b, C, C['FIRST'])
                                            _copia(b, C, C['PREV_FIRST'],
                                                   C['FIRST'])
                                            _copia(b, C, C['PREV'], C['CODE'])
                                            _poner_const(b, C, c, 1)
                                        _si(b, C, c25, normal)
                                        _si(b, C, cbad, lambda:
                                            _poner_const(b, C, C['FIN'], 1))
                                    _si(b, C, c20, primero)
                                    _si(b, C, c23, continuar)
                                _si(b, C, c19, no_eod)
                            _si(b, C, c16, no_clear)
                        _si(b, C, c13, procesa)
                    _si(b, C, c5, lee_codigo)
                _si(b, C, c4, sin_extra)
            _si(b, C, c2, resto)
        try:
            b.while_(c, vuelta)
        finally:
            _suelta(C, c)
    _si(b, C, cfin, activo)


# ---------------------------------------------------------------------------
# API de iniciar/siguiente
# ---------------------------------------------------------------------------

def iniciar_flujo(b, C, filtro, *, early_change=True,
                  early_change_cell=None):
    _iniciar_comun(b, C)
    if filtro in ('asciihex', 'ascii85', 'runlength'):
        return C
    if filtro == 'lzw':
        _poner_const(b, C, C['WIDTH'], 9)
        _poner_const(b, C, C['NEXT'], 258)
        if early_change_cell is None:
            _poner_const(b, C, C['EARLY'], 1 if early_change else 0)
        else:
            _copia(b, C, C['EARLY'], early_change_cell)
        return C
    raise ValueError('filtro de flujo desconocido: %r' % (filtro,))


def siguiente_flujo(b, C, filtro, *, entrada, out, ok):
    if filtro == 'asciihex':
        _asciihex_siguiente(b, C, entrada, out, ok)
    elif filtro == 'ascii85':
        _ascii85_siguiente(b, C, entrada, out, ok)
    elif filtro == 'runlength':
        _runlength_siguiente(b, C, entrada, out, ok)
    elif filtro == 'lzw':
        _lzw_siguiente(b, C, entrada, out, ok)
    else:
        raise ValueError('filtro de flujo desconocido: %r' % (filtro,))
    return C


# ---------------------------------------------------------------------------
# Predictor TIFF/PNG (push)
# ---------------------------------------------------------------------------

_ESC_PRED = [
    'PNG', 'DIN', 'TIPO', 'ESPERA', 'BPP', 'ROWBYTES', 'COL',
    'HAYUP', 'QP', 'ERR', 'RAW', 'OK', 'TMP', 'TMP2', 'TMP3', 'LEFT',
    'UP', 'UL', 'VA', 'VB', 'VC', 'PRED', 'SUM', 'PA', 'PB', 'PC',
    'RECON', 'COLORS', 'COLUMNS', 'IDXZ', 'IDX',
    'PAD0', 'PAD1', 'PAD2', 'PAD3', 'PAD4', 'PAD5', 'PAD6', 'PAD7',
]


def disposicion_predictor(*, work=0, max_row=MAX_FILA_PRED,
                          max_bpp=MAX_BPP_PRED, imagen=False,
                          base_logica=None):
    C = _layout(work, _ESC_PRED,
                [('Q', max_bpp)] + ([] if imagen else [('ROWA', max_row)]))
    C['max_row'] = int(max_row)
    C['max_bpp'] = int(max_bpp)
    C['imagen'] = bool(imagen)
    C['base_logica'] = base_logica
    C['pos_cell'] = None
    return C


def _pred_set_tipo_runtime(b, C, pred_cell):
    _poner_const(b, C, C['PNG'], 0)
    _poner_const(b, C, C['DIN'], 0)
    _poner_const(b, C, C['TIPO'], 0)
    c = _toma(C)
    _igu_const(b, C, pred_cell, 2, c)
    _si(b, C, c, lambda: _poner_const(b, C, C['TIPO'], 1))
    for p in range(10, 15):
        c = _toma(C)
        _igu_const(b, C, pred_cell, p, c)
        def fijo(p=p):
            _poner_const(b, C, C['PNG'], 1)
            _poner_const(b, C, C['TIPO'], p - 10)
        _si(b, C, c, fijo)
    c = _toma(C)
    _igu_const(b, C, pred_cell, 15, c)
    def optimo():
        _poner_const(b, C, C['PNG'], 1)
        _poner_const(b, C, C['DIN'], 1)
        _poner_const(b, C, C['TIPO'], 0)
    _si(b, C, c, optimo)
    # validez 2, 10..15
    v = _toma(C)
    _poner_const(b, C, v, 0)
    for p in [2] + list(range(10, 16)):
        c = _toma(C)
        _igu_const(b, C, pred_cell, p, c)
        def vale():
            _poner_const(b, C, v, 1)
        _si(b, C, c, vale)
    cvinv = _toma(C)
    _es_cero(b, C, v, cvinv)
    _suelta(C, v)
    _si(b, C, cvinv, lambda: _poner_const(b, C, C['ERR'], 1))


def _pred_mul_colores(b, C, colors_cell, columns_cell):
    _copia(b, C, C['BPP'], colors_cell)
    _poner_const(b, C, C['ROWBYTES'], 0)
    c = _toma(C)
    _es_cero(b, C, colors_cell, c)
    _si(b, C, c, lambda: _poner_const(b, C, C['ERR'], 1))
    c = _toma(C)
    _es_cero(b, C, columns_cell, c)
    _si(b, C, c, lambda: _poner_const(b, C, C['ERR'], 1))
    c = _toma(C)
    _poner_const(b, C, C['TMP'], C['max_bpp'])
    _lt(b, C, C['TMP'], colors_cell, c)
    _si(b, C, c, lambda: _poner_const(b, C, C['ERR'], 1))
    c = _toma(C)
    _poner_const(b, C, C['TMP'], C['max_row'])
    _lt(b, C, C['TMP'], columns_cell, c)
    _si(b, C, c, lambda: _poner_const(b, C, C['ERR'], 1))
    cval = _toma(C)
    _es_cero(b, C, C['ERR'], cval)
    def mul():
        _copia(b, C, C['TMP2'], columns_cell)
        def suma():
            _suma(b, C, C['ROWBYTES'], colors_cell)
            b.sub(C['TMP2'], 1)
        b.while_(C['TMP2'], suma)
    _si(b, C, cval, mul)
    c = _toma(C)
    _poner_const(b, C, C['TMP'], C['max_row'])
    _lt(b, C, C['TMP'], C['ROWBYTES'], c)
    _si(b, C, c, lambda: _poner_const(b, C, C['ERR'], 1))


def iniciar_predictor(b, C, *, predictor=None, predictor_cell=None,
                      colors=1, colors_cell=None, columns=1,
                      columns_cell=None, pos_cell=None):
    if C.get('imagen'):
        C['pos_cell'] = pos_cell
        if C.get('base_logica') is None:
            raise ValueError('predictor imagen requiere base_logica')
    _iniciar_comun(b, C)
    if predictor_cell is not None:
        _pred_set_tipo_runtime(b, C, predictor_cell)
    else:
        if predictor not in (2, 10, 11, 12, 13, 14, 15):
            raise ValueError('predictor no soportado: %r' % (predictor,))
        if predictor >= 10:
            _poner_const(b, C, C['PNG'], 1)
        if predictor in (10, 11, 12, 13, 14):
            _poner_const(b, C, C['TIPO'], predictor - 10)
        elif predictor == 15:
            _poner_const(b, C, C['DIN'], 1)
        else:
            _poner_const(b, C, C['TIPO'], 1)
    if colors_cell is None:
        _poner_const(b, C, C['COLORS'], int(colors))
    else:
        _copia(b, C, C['COLORS'], colors_cell)
    if columns_cell is None:
        _poner_const(b, C, C['COLUMNS'], int(columns))
    else:
        _copia(b, C, C['COLUMNS'], columns_cell)
    _pred_mul_colores(b, C, C['COLORS'], C['COLUMNS'])
    _poner_const(b, C, C['COL'], 0)
    _poner_const(b, C, C['HAYUP'], 0)
    _poner_const(b, C, C['QP'], 0)
    _copia(b, C, C['ESPERA'], C['PNG'])


def _pred_absdiff(b, C, x, y, out):
    c = _toma(C)
    _lt(b, C, x, y, c)
    def si():
        _resta(b, C, C['TMP'], y, x)
        _copia(b, C, out, C['TMP'])
    _si(b, C, c, si)
    c2 = _toma(C)
    _lt(b, C, x, y, c2)
    c3 = _toma(C)
    _es_cero(b, C, c2, c3)
    _suelta(C, c2)
    def otro():
        _resta(b, C, C['TMP'], x, y)
        _copia(b, C, out, C['TMP'])
    _si(b, C, c3, otro)


def _pred_calcular(b, C):
    _poner_const(b, C, C['PRED'], 0)
    for k in range(5):
        c = _toma(C)
        _igu_const(b, C, C['TIPO'], k, c)
        if k == 0:
            _si(b, C, c, lambda: _poner_const(b, C, C['PRED'], 0))
        elif k == 1:
            _si(b, C, c, lambda: _copia(b, C, C['PRED'], C['VA']))
        elif k == 2:
            _si(b, C, c, lambda: _copia(b, C, C['PRED'], C['VB']))
        elif k == 3:
            def mitad():
                _copia(b, C, C['SUM'], C['VA'])
                _suma(b, C, C['SUM'], C['VB'])
                _split(b, C, 1, C['SUM'], C['PRED'], C['TMP'])
            _si(b, C, c, mitad)
        else:
            def paeth():
                _pred_absdiff(b, C, C['VB'], C['VC'], C['PA'])
                _pred_absdiff(b, C, C['VA'], C['VC'], C['PB'])
                _copia(b, C, C['TMP'], C['VA'])
                _suma(b, C, C['TMP'], C['VB'])
                _copia(b, C, C['TMP2'], C['VC'])
                _suma(b, C, C['TMP2'], C['VC'])
                _pred_absdiff(b, C, C['TMP'], C['TMP2'], C['PC'])
                ca = _toma(C)
                _menor_o_igual(b, C, C['PA'], C['PB'], ca)
                cb = _toma(C)
                _menor_o_igual(b, C, C['PA'], C['PC'], cb)
                c1 = _toma(C)
                b.and_(ca, cb, c1, C['TMP'])
                _suelta(C, ca)
                _suelta(C, cb)
                c2 = _toma(C)
                _menor_o_igual(b, C, C['PB'], C['PC'], c2)
                _copia(b, C, C['PRED'], C['VC'])
                _si(b, C, c2, lambda: _copia(b, C, C['PRED'], C['VB']))
                _si(b, C, c1, lambda: _copia(b, C, C['PRED'], C['VA']))
            _si(b, C, c, paeth)


def empujar_predictor(b, C, raw_in, out, ok):
    """Consume un byte crudo y deja 0 o 1 bytes reconstruidos en `out`.

    `ok=1` si `out` lleva un byte; `ok=0` si era el byte de tipo de una fila
    PNG (descartado) o si ERR!=0.
    """
    b.clear(out)
    b.clear(ok)
    cerr = _toma(C)
    _es_cero(b, C, C['ERR'], cerr)
    def activo():
        cesp = _toma(C)
        _no_cero(b, C, C['ESPERA'], cesp)
        cespn = _toma(C)
        _es_cero(b, C, C['ESPERA'], cespn)
        def espera_tag():
            cdin = _toma(C)
            _no_cero(b, C, C['DIN'], cdin)
            def din():
                _poner_const(b, C, C['TIPO'], 0)
                for k in range(5):
                    ck = _toma(C)
                    _igu_const(b, C, raw_in, k, ck)
                    def fija(k=k):
                        _poner_const(b, C, C['TIPO'], k)
                    _si(b, C, ck, fija)
            _si(b, C, cdin, din)
            _poner_const(b, C, C['ESPERA'], 0)
        _si(b, C, cesp, espera_tag)
        def dato():
            _copia(b, C, C['RAW'], raw_in)
            # UL = (COL >= BPP) ? Q[QP] : 0
            _poner_const(b, C, C['UL'], 0)
            cul = _toma(C)
            _menor_o_igual(b, C, C['BPP'], C['COL'], cul)
            _si(b, C, cul, lambda: _leer_arr(b, C, 'Q', C['QP'],
                                             C['UL']))
            # UP
            _poner_const(b, C, C['UP'], 0)
            cup = _toma(C)
            _no_cero(b, C, C['HAYUP'], cup)
            def hay_up():
                if C.get('imagen'):
                    for _n in ('IDXZ', 'PAD0', 'PAD1', 'PAD2', 'PAD3',
                               'PAD4', 'PAD5', 'PAD6', 'PAD7'):
                        b.clear(C[_n])
                    _resta(b, C, C['IDX'], C['pos_cell'], C['ROWBYTES'])
                    import inflate as _inf
                    _inf.leer_dinamico(b, C['base_logica'], C['IDX'],
                                       C['UP'], C['TMP3'])
                else:
                    _leer_arr(b, C, 'ROWA', C['COL'], C['UP'])
            _si(b, C, cup, hay_up)
            # guardar UP en Q[QP] y avanzar QP (wrap en BPP)
            _escribir_arr(b, C, 'Q', C['QP'], C['UP'])
            b.add(C['QP'], 1)
            cw = _toma(C)
            _igual_celda(b, C, C['QP'], C['BPP'], cw)
            _si(b, C, cw, lambda: _poner_const(b, C, C['QP'], 0))
            # LEFT
            _poner_const(b, C, C['LEFT'], 0)
            cl = _toma(C)
            _menor_o_igual(b, C, C['BPP'], C['COL'], cl)
            def hay_izq():
                if C.get('imagen'):
                    for _n in ('IDXZ', 'PAD0', 'PAD1', 'PAD2', 'PAD3',
                               'PAD4', 'PAD5', 'PAD6', 'PAD7'):
                        b.clear(C[_n])
                    _resta(b, C, C['IDX'], C['pos_cell'], C['BPP'])
                    import inflate as _inf
                    _inf.leer_dinamico(b, C['base_logica'], C['IDX'],
                                       C['LEFT'], C['TMP3'])
                else:
                    _resta(b, C, C['TMP'], C['COL'], C['BPP'])
                    _leer_arr(b, C, 'ROWA', C['TMP'], C['LEFT'])
            _si(b, C, cl, hay_izq)
            _copia(b, C, C['VA'], C['LEFT'])
            _copia(b, C, C['VB'], C['UP'])
            _copia(b, C, C['VC'], C['UL'])
            _pred_calcular(b, C)
            _suma(b, C, C['RAW'], C['PRED'])
            c256 = _toma(C)
            _poner_const(b, C, C['TMP'], 256)
            _lt(b, C, C['RAW'], C['TMP'], c256)
            _no_bool(b, C, c256, C['TMP2'])
            _suelta(C, c256)
            _si(b, C, C['TMP2'], lambda: b.sub(C['RAW'], 256))
            _copia(b, C, C['RECON'], C['RAW'])
            if not C.get('imagen'):
                _escribir_arr(b, C, 'ROWA', C['COL'], C['RECON'])
            _copia(b, C, out, C['RECON'])
            _poner_const(b, C, ok, 1)
            b.add(C['COL'], 1)
            cfin = _toma(C)
            _igual_celda(b, C, C['COL'], C['ROWBYTES'], cfin)
            def fin_fila():
                _poner_const(b, C, C['COL'], 0)
                _poner_const(b, C, C['HAYUP'], 1)
                _copia(b, C, C['ESPERA'], C['PNG'])
            _si(b, C, cfin, fin_fila)
        _si(b, C, cespn, dato)
    _si(b, C, cerr, activo)
