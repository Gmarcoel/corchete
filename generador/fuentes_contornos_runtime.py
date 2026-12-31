"""Contornos runtime de fuentes TrueType y CFF en Brainfuck.

Une los emisores de ``fuentes_bf.py`` (parser sfnt/CFF, intérprete Type 2 y
lector ``glyf``) con el lector de PDF:

- carga el stream de ``/FontFile2`` o ``/FontFile3`` (plano o Flate), leyendo
  el PDF por ventanas, en la región de fuentes (``FF_BUF_LOG``).  Las fuentes
  quedan una detrás de otra y no se vuelven a descomprimir al reelegirlas; si
  no cabe otra, se empieza de cero.  Los ``/CIDToGIDMap`` van al mismo sitio;
- resuelve ``código -> GID`` como manda ISO 32000 (9.6.6.4 y 9.7.4.2): por
  Unicode, por el código o por el nombre del glifo en las simples, y por el CID
  en las compuestas.  Lo resuelto se guarda por ranura.

Los programas Type 1 clásicos (``/FontFile``) los prepara ``fuente_tipo1.py``.

Límites: de filtros, Flate, ASCIIHex, ASCII85 y uno de estos con Flate
detrás, sin predictor; de cmap, solo los formatos 0, 4, 6 y 12; en una fuente TrueType los
nombres de ``/Differences`` se buscan primero por su Unicode y luego en ``post``.
"""

from __future__ import annotations

import fuente_tipo1
import fuentes_bf as fbf
from fuentes_bf import _pon, leer_byte, leer_u16, leer_u32
from bfasm import SCRATCH
from fuentes_runtime import (FF_BUF_LOG, FF_BUF_CAP, FF_BUF_LLENO, FF_RANURAS, FF_CG_LOG,
                             FF_CLAVE_LOG, FF_GNUM_LOG, FF_BASE_LOG, FF_SID_LOG,
                             FF_MAC_LOG, FF_XOR_LOG, FF_ANCHO_LOG,
                             FF_POST_LOG, FF_RES_LOG)
import fuentes_reserva
import indice
import inflate

_L_CACHE = {}
BASE_FUENTES = 30_000_000


def disposicion(cap_buf=None, max_puntos=2048, max_pila=48, max_sub=16):
    """Celdas del parser de fuentes.

    Sin `cap_buf` la fuente se lee de la región de fuentes; con él, de un
    búfer propio de ese tamaño en L['BUF'] (pruebas sueltas).
    """
    key = (cap_buf, max_puntos, max_pila, max_sub)
    if key not in _L_CACHE:
        L = fbf.disposicion_fuentes_bf(cap_buf=cap_buf or 8,
                                       max_puntos=max_puntos,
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
        if cap_buf is None:
            L['FF_ARENA'] = FF_BUF_LOG
        _L_CACHE[key] = L
    return _L_CACHE[key]


disposicion_fuentes_bf = disposicion


# ---------------------------------------------------------------------------
# Carga
# ---------------------------------------------------------------------------

def _lee_ff(e, base, idx, out):
    """out = tabla[idx] de la región de fuentes"""
    e.clear(out)
    inflate.leer_dinamico(e.b, base, idx, out, e.L['COR_TMP'])


def _escribe_ff(e, base, idx, val):
    inflate.escribir_dinamico(e.b, base, idx, val, e.L['COR_TMP'])


def _olvida_ranura(e, ranura):
    """Borra los GID resueltos de la ranura (celda)."""
    L = e.L
    n, idx = L['FF_T2'], L['FF_IND']
    _pon(e, ranura, idx)
    e.mul256(idx)
    e.set(n, 256)
    e.clear(L['FF_BY'])

    def paso():
        _escribe_ff(e, FF_CG_LOG, idx, L['FF_BY'])
        e.add(idx, 1)
        e.sub(n, 1)
    e.b.while_(n, paso)


# Avances de cada fuente guardada: una celda por código o CID, con el sello de la
# fuente (múltiplo de 2^32) más el avance en millonésimas de em.  Al cambiar de
# fuente basta con cambiar de sello.

def olvida_anchos(b):
    L = disposicion()
    e = fbf._Ops(b, L)
    e.set(L['WA_V'], 1 << 32)
    # nunca se repite, aunque se reponga una fuente de antes (fotos.py)
    e.add_cell(L['WA_ULTIMO'], L['WA_V'])
    _pon(e, L['WA_ULTIMO'], L['WA_SELLO'])


def guarda_ancho(b, primero, ultimo, avance):
    """Mismo avance (celda, en millonésimas) para los códigos de un tramo."""
    L = disposicion()
    e = fbf._Ops(b, L)
    i, n, v, f = (L['WA_%s' % c] for c in 'INVF')
    e.clear(n)
    e.lt(ultimo, primero, f)

    def tramo():
        _pon(e, primero, i)
        _pon(e, ultimo, n)
        e.set(f, 65535)
        e.lt(f, n, v)
        e.if_nonzero(v, lambda: e.set(n, 65535))
        e.add(n, 1)
        e.lt(i, n, f)
        e.if_nonzero(f, lambda: e.sub_celda(n, i))
        e.if_zero(f, lambda: e.clear(n))
    e.if_zero(f, tramo)
    _pon(e, avance, v)
    e.add_cell(v, L['WA_SELLO'])
    e.add_cell(i, L['WA_BANCO'])

    def uno():
        _escribe_ff(e, FF_ANCHO_LOG, i, v)
        e.add(i, 1)
        e.sub(n, 1)
    b.while_(n, uno)


def guarda_ancho_v8(b, codigo, v8):
    """Lo mismo para un código, con el avance en 1/10^8 de milésima."""
    L = disposicion()
    e = fbf._Ops(b, L)
    w = [L['H%d' % i] for i in range(140, 147)]
    for x in w:
        e.clear(x)
    e.clear(L['WA_A'])
    e.set(L['WA_F'], 100_000)
    indice.div_u(b, L['H147'], v8, L['WA_F'], L['WA_A'], w)
    guarda_ancho(b, codigo, codigo, L['WA_A'])


def lee_ancho(b, codigo, avance, hay):
    """hay = 1 y el avance en millonésimas si la fuente lo da."""
    L = disposicion()
    e = fbf._Ops(b, L)
    v, f = L['WA_V'], L['WA_F']
    e.clear(hay)
    e.clear(avance)
    e.set(v, 65536)
    e.lt(codigo, v, f)

    def dentro():
        _pon(e, codigo, L['WA_I'])
        e.add_cell(L['WA_I'], L['WA_BANCO'])
        _lee_ff(e, FF_ANCHO_LOG, L['WA_I'], v)
        e.lt(v, L['WA_SELLO'], f)

        def suyo():
            _pon(e, v, avance)
            e.sub_celda(avance, L['WA_SELLO'])
            e.set(hay, 1)
        e.if_zero(f, suyo)
    e.if_nonzero(f, dentro)


def avance_fino(b, milesimas, codigo, L):
    """AV_FINO = avance del código en 1/65536 de em (0: no se sabe)."""
    e = fbf._Ops(b, L)
    v, d, w = L['H138'], L['H139'], [L['H%d' % i] for i in range(140, 147)]
    e.mul1000(milesimas, v)
    lee_ancho(b, codigo, L['WA_A'], L['WA_N'])

    def con_decimales():
        # si es el mismo avance; puede venir de otro sitio
        e.sub_celda(L['WA_A'], v)
        e.set(d, 1000)
        e.lt(L['WA_A'], d, L['WA_F'])
        e.if_nonzero(L['WA_F'], lambda: e.add_cell(v, L['WA_A']))
    e.if_nonzero(L['WA_N'], con_decimales)
    for _ in range(10):
        e.add_cell(v, v)
    e.add(v, 7812)
    e.set(d, 15625)
    for x in w:
        e.clear(x)
    e.clear(L['AV_FINO'])
    indice.div_u(b, L['H147'], v, d, L['AV_FINO'], w)
    e.clear(d)


def avance_por_cuerpo(b, cuerpo, out, L):
    """out = cuerpo * AV_FINO; sin AV_FINO deja out como está."""
    e = fbf._Ops(b, L)
    w = [L['H%d' % i] for i in range(138, 148)]

    def fino():
        for x in w:
            e.clear(x)
        e.clear(out)
        indice.mul_q16(b, w[9], cuerpo, L['AV_FINO'], out, w, w[8])
    e.if_nonzero(L['AV_FINO'], fino)


def _busca_ranura(e):
    """FF_BAS, FF_LON (0 si no está) y FF_I de lo cargado desde FF_OBJ."""
    L = e.L
    e.clear(L['FF_LON'])
    for k in range(FF_RANURAS):
        e.igual_celda(L['FF_CLA%d' % k], L['FF_OBJ'], L['FF_T1'])

        def es(k=k):
            _pon(e, L['FF_INI%d' % k], L['FF_BAS'])
            _pon(e, L['FF_TAM%d' % k], L['FF_LON'])
            e.set(L['FF_I'], k)
        e.if_nonzero(L['FF_T1'], es)


def _tope(e, tope, celda, t):
    """celda = min(celda, tope)"""
    e.lt(tope, celda, t)
    e.if_nonzero(t, lambda: _pon(e, tope, celda))


def _vacia(e):
    L = e.L
    e.clear(L['FF_N'])
    e.clear(L['FF_LIBRE'])
    e.add(L['FF_EPOCA'], 1)
    for k in range(FF_RANURAS):
        for n in ('FF_CLA', 'FF_INI', 'FF_TAM', 'FF_DIC'):
            e.clear(L['%s%d' % (n, k)])


def _filtros(e, pars, fr):
    """Lee /Filter (nombre o lista, directo o por referencia) y deja FL_ASC
    (2 ASCIIHex, 3 ASCII85, 0 nada), FR_ST_FLT y FR_ST_CAN."""
    b, L, c = e.b, e.L, fr.c
    for n in ('FL_POS', 'FL_COD', 'FL_OK', 'FL_BY'):
        c[n] = L[n]
    e.clear(L['FL_ASC'])
    pars.resolver_valor_clave('FF_OBJ', b'/Filter', 'FL_POS', 'FL_OK')

    def hay():
        for n in ('FL_K1', 'FL_K2', 'FL_N', 'FL_ARR'):
            e.clear(L[n])
        e.set(L['FL_SIG'], 1)
        pars.leer_pdf('FL_POS', 'FL_BY')
        e.igual_const(L['FL_BY'], 91, L['FL_T1'])

        def lista():
            e.set(L['FL_ARR'], 1)
            e.add(L['FL_POS'], 1)
        e.if_nonzero(L['FL_T1'], lista)

        def uno():
            e.clear(L['FL_SIG'])
            pars.leer_nombre_filtro('FL_POS', 'FL_COD', 'FL_OK')

            def nombre():
                e.add(L['FL_N'], 1)
                e.igual_const(L['FL_N'], 1, L['FL_T1'])
                e.if_nonzero(L['FL_T1'],
                             lambda: _pon(e, L['FL_COD'], L['FL_K1']))
                e.if_zero(L['FL_T1'],
                          lambda: _pon(e, L['FL_COD'], L['FL_K2']))
                e.set(L['FL_T2'], 4)
                e.lt(L['FL_N'], L['FL_T2'], L['FL_SIG'])
                e.if_zero(L['FL_ARR'], lambda: e.clear(L['FL_SIG']))
            e.if_nonzero(L['FL_OK'], nombre)
        b.while_(L['FL_SIG'], uno)
        # clase = 256*N + 16*K1 + K2, con los códigos de leer_nombre_filtro
        cod = L['FL_COD']
        e.clear(cod)
        for n in ('FL_N', 'FL_K1', 'FL_K2'):
            e.por16(cod)
            e.add_cell(cod, L[n])
        e.clear(c['FR_ST_CAN'])
        e.clear(c['FR_ST_FLT'])
        for clase, asc, flt in ((0, 0, 0), (0x110, 0, 1), (0x120, 2, 0),
                                (0x130, 3, 0), (0x221, 2, 1),
                                (0x231, 3, 1)):
            e.igual_const(cod, clase, L['FL_T1'])

            def es(asc=asc, flt=flt):
                e.set(c['FR_ST_CAN'], 1)
                e.set(c['FR_ST_FLT'], flt)
                e.set(L['FL_ASC'], asc)
            e.if_nonzero(L['FL_T1'], es)
    e.if_nonzero(L['FL_OK'], hay)


def _de_ascii(e, pars, fr):
    """Pasa a bytes el stream en ASCIIHex o ASCII85: los deja en FL_DES, al
    final del búfer, y pone ahí FR_ST_DATA y FR_ST_LEN."""
    b, L, c = e.b, e.L, fr.c
    by, acc, cnt = L['FL_BY'], L['FL_ACC'], L['FL_CNT']
    t1, t2, q, r = L['FL_T1'], L['FL_T2'], L['FL_Q'], L['FL_R']
    n, sal = L['FL_N'], L['FL_SAL']

    def saca(bits):
        """los FL_N bytes altos de FL_ACC, de `bits`+8 bits"""
        def otro():
            # partir llega a 16 bits de una vez
            _pon(e, acc, q)
            e.clear(r)
            if bits:
                e.partir(acc, 16, t1, r)
                e.partir(t1, bits - 16, q, t2)
                e.mul256(t2)
                e.mul256(t2)
                e.add_cell(r, t2)
            e.partir(q, 8, t1, t2)
            e.set(t1, FF_BUF_CAP)
            e.lt(sal, t1, q)
            e.if_nonzero(q, lambda: (
                _escribe_ff(e, FF_BUF_LOG, sal, t2), e.add(sal, 1)))
            _pon(e, r, acc)
            if bits:
                e.mul256(acc)
            e.sub(n, 1)
        b.while_(n, otro)
        e.clear(acc)
        e.clear(cnt)

    def entre(lo, hi, out):
        """out = lo <= byte < hi"""
        e.set(t1, lo)
        e.lt(by, t1, t2)
        e.set(t1, hi)
        e.lt(by, t1, out)
        e.if_nonzero(t2, lambda: e.clear(out))

    def hexa():
        def cifra(resta):
            e.por16(acc)
            e.add_cell(acc, by)
            e.sub(acc, resta)
            e.add(cnt, 1)
        for lo, hi, resta in ((48, 58, 48), (65, 71, 55), (97, 103, 87)):
            entre(lo, hi, q)
            _pon(e, q, L['FL_OK'])
            e.if_nonzero(L['FL_OK'], lambda resta=resta: cifra(resta))
        e.igual_const(cnt, 2, L['FL_OK'])
        e.if_nonzero(L['FL_OK'], lambda: (e.set(n, 1), saca(0)))

    def cifra85():
        _pon(e, acc, q)
        e.clear(acc)
        for _ in range(85):
            e.add_cell(acc, q)
        e.add_cell(acc, by)
        e.sub(acc, 33)
        e.add(cnt, 1)

    def a85():
        entre(33, 118, q)
        _pon(e, q, L['FL_OK'])
        e.if_nonzero(L['FL_OK'], cifra85)
        e.igual_const(cnt, 5, L['FL_OK'])
        e.if_nonzero(L['FL_OK'], lambda: (e.set(n, 4), saca(24)))
        # z: cuatro ceros
        e.igual_const(by, 122, L['FL_OK'])
        e.if_nonzero(cnt, lambda: e.clear(L['FL_OK']))
        e.if_nonzero(L['FL_OK'], lambda: (e.set(n, 4), saca(24)))

    def cola_hexa():
        e.por16(acc)
        e.set(n, 1)
        saca(0)

    def cola85():
        # faltan cifras: se completa con «u» y se sacan cnt-1 bytes
        _pon(e, cnt, n)
        e.sub(n, 1)
        e.set(by, 117)
        e.set(t1, 5)
        e.lt(cnt, t1, L['FL_SIG'])

        def rellena():
            cifra85()
            e.set(t1, 5)
            e.lt(cnt, t1, L['FL_SIG'])
        b.while_(L['FL_SIG'], rellena)
        saca(24)

    # lo que sale nunca pasa del texto, salvo por las z: algo de margen
    e.set(L['FL_DES'], FF_BUF_CAP - 12_288)
    e.lt(L['FL_DES'], c['FR_ST_LEN'], t1)
    e.if_nonzero(t1, lambda: _pon(e, L['FL_DES'], c['FR_ST_LEN']))
    e.sub_celda(L['FL_DES'], c['FR_ST_LEN'])
    _pon(e, L['FL_DES'], sal)
    e.clear(acc)
    e.clear(cnt)
    _pon(e, c['FR_ST_DATA'], L['FL_POS'])
    _pon(e, c['FR_ST_LEN'], L['FL_FIN'])

    def paso():
        e.sub(L['FL_FIN'], 1)
        pars.leer_pdf('FL_POS', 'FL_BY')
        e.add(L['FL_POS'], 1)
        for clase, cierre, cuerpo in ((2, 62, hexa), (3, 126, a85)):
            e.igual_const(L['FL_ASC'], clase, L['FL_ARR'])

            def suyo(cierre=cierre, cuerpo=cuerpo):
                e.igual_const(by, cierre, L['FL_SIG'])
                e.if_nonzero(L['FL_SIG'], lambda: e.clear(L['FL_FIN']))
                e.if_zero(L['FL_SIG'], cuerpo)
            e.if_nonzero(L['FL_ARR'], suyo)
    b.while_(L['FL_FIN'], paso)

    def cola():
        e.igual_const(L['FL_ASC'], 2, L['FL_ARR'])
        e.if_nonzero(L['FL_ARR'], cola_hexa)
        e.if_zero(L['FL_ARR'], cola85)
    e.if_nonzero(cnt, cola)
    _pon(e, L['FL_DES'], c['FR_ST_DATA'])
    _pon(e, sal, c['FR_ST_LEN'])
    e.sub_celda(c['FR_ST_LEN'], L['FL_DES'])


def _trae(e, pars, fr):
    """Descomprime el stream del objeto FF_OBJ en una ranura nueva."""
    b, L, c = e.b, e.L, fr.c
    for n in ('FF_SRC', 'FF_BY', 'FF_OBJ', 'FF_LIBRE', 'FF_TOPE'):
        c[n] = L[n]
    fr._abrir_fontfile('FF_OBJ', inflar=False)
    _filtros(e, pars, fr)

    def trae_byte():
        """FF_BY = byte FF_SRC del PDF, por ventanas, o de lo ya pasado de
        ASCII a bytes"""
        e.if_zero(L['FL_ASC'], lambda: pars.leer_pdf('FF_SRC', 'FF_BY'))
        e.if_nonzero(L['FL_ASC'], lambda: _lee_ff(
            e, FF_BUF_LOG, L['FF_SRC'], L['FF_BY']))

    def lee(_b, _C, idx, out):
        _pon(e, idx, L['FF_SRC'])
        trae_byte()
        _pon(e, L['FF_BY'], out)

    def intento():
        e.clear(L['FF_OTRA'])
        # sin ranura, o sin sitio para la tabla de una Type 1
        e.set(L['FF_LIM'], FF_BUF_LLENO - fuente_tipo1.RESERVA)
        e.igual_const(L['FF_N'], FF_RANURAS, L['FF_T1'])
        e.lt(L['FF_LIBRE'], L['FF_LIM'], L['FF_T2'])
        e.if_zero(L['FF_T2'], lambda: e.set(L['FF_T1'], 1))
        e.if_nonzero(L['FF_T1'], lambda: _vacia(e))
        # la última puede pasarse, y mucho: las chinas enteras miden 20 MB
        e.set(L['FF_LIM'], FF_BUF_CAP - fuente_tipo1.RESERVA)
        # ni para lo que se ha dejado al final
        e.if_nonzero(L['FL_ASC'], lambda: _tope(e, c['FR_ST_DATA'],
                                                L['FF_LIM'], L['FF_T1']))
        _pon(e, L['FF_LIM'], L['FF_TOPE'])
        e.sub_celda(L['FF_LIM'], L['FF_LIBRE'])

        def flate():
            if pars.infla2 is not None:
                e.if_zero(L['FL_ASC'], del_pdf)
                e.if_nonzero(L['FL_ASC'], octeto_a_octeto)
            else:
                octeto_a_octeto()

        def del_pdf():
            pars.descomprime('FR_ST_DATA', 'FR_ST_LEN', 'letras',
                             'FF_LIBRE', 'FF_TOPE')
            _pon(e, c['IA_SA'], L['FF_IND'])

        def octeto_a_octeto():
            inflate.emitir_inflate(
                b, FF_BUF_LOG, c['FR_ST_LEN'], FF_BUF_LOG, L['FF_IND'],
                fr._a_inflate_work(), src_off=c['FR_ST_DATA'],
                dst_off=L['FF_LIBRE'], limite_entrada=c['FR_ST_LEN'],
                limite_salida=L['FF_LIM'], src_leer=lee)

        def plano():
            _pon(e, L['FF_LIBRE'], L['FF_IND'])
            _pon(e, c['FR_ST_LEN'], L['FF_T2'])
            e.lt(L['FF_LIM'], L['FF_T2'], L['FF_T1'])
            e.if_nonzero(L['FF_T1'], lambda: _pon(e, L['FF_LIM'], L['FF_T2']))
            _pon(e, c['FR_ST_DATA'], L['FF_SRC'])

            def copia():
                trae_byte()
                _escribe_ff(e, FF_BUF_LOG, L['FF_IND'], L['FF_BY'])
                e.add(L['FF_SRC'], 1)
                e.add(L['FF_IND'], 1)
                e.sub(L['FF_T2'], 1)
            b.while_(L['FF_T2'], copia)
        e.if_nonzero(c['FR_ST_FLT'], flate)
        e.if_zero(c['FR_ST_FLT'], plano)
        _pon(e, L['FF_IND'], L['FF_LON'])
        e.sub_celda(L['FF_LON'], L['FF_LIBRE'])
        # ¿ha llenado lo que quedaba?  Con el búfer vacío ya no hay más sitio
        e.lt(L['FF_LON'], L['FF_LIM'], L['FF_T1'])

        def lleno():
            def repite():
                _vacia(e)
                e.set(L['FF_OTRA'], 1)
                e.clear(L['FF_LON'])
            e.if_nonzero(L['FF_LIBRE'], repite)
        e.if_zero(L['FF_T1'], lleno)

        def apunta():
            _pon(e, L['FF_LIBRE'], L['FF_BAS'])
            _pon(e, L['FF_N'], L['FF_I'])
            for k in range(FF_RANURAS):
                e.igual_const(L['FF_N'], k, L['FF_T1'])

                def es(k=k):
                    for n, v in (('FF_CLA', 'FF_OBJ'), ('FF_INI', 'FF_BAS'),
                                 ('FF_TAM', 'FF_LON')):
                        _pon(e, L[v], L['%s%d' % (n, k)])
                    e.clear(L['FF_DIC%d' % k])
                e.if_nonzero(L['FF_T1'], es)
            _pon(e, L['FF_IND'], L['FF_LIBRE'])
            e.add(L['FF_N'], 1)
        e.if_nonzero(L['FF_LON'], apunta)

    e.clear(L['FF_LON'])
    _pon(e, c['FR_ST_OK'], L['FF_OTRA'])
    e.if_zero(c['FR_ST_CAN'], lambda: e.clear(L['FF_OTRA']))

    def pasa():
        # escribe donde quizá haya otras fuentes: se olvidan si las pisa
        _de_ascii(e, pars, fr)
        e.lt(c['FR_ST_DATA'], L['FF_LIBRE'], L['FF_T1'])
        e.if_nonzero(L['FF_T1'], lambda: _vacia(e))
    e.if_zero(L['FF_OTRA'], lambda: e.clear(L['FL_ASC']))
    e.if_nonzero(L['FL_ASC'], pasa)
    b.while_(L['FF_OTRA'], intento)


def emitir_cargar(b, pars, fr, L):
    """Deja activa la fuente incrustada del objeto FR_FF (clase FR_KIND).

    Pone FR_ACTIVA si se puede usar y FU_LISTA si tiene contornos.
    """
    c, st = fr.c, fr.st
    e = fbf._Ops(b, L)
    for n in ('FB_LEN', 'MP_LEN', 'FF_MAPA', 'FU_LISTA'):
        e.clear(L[n])
    b.clear(c['FR_F1'])
    def carga():
        def mapa():
            # solo si es un stream; /Identity no necesita nada
            trt = fr.trt
            pars.scan_key_dict(trt._n('DESC_OBJ'), b'/CIDToGIDMap',
                          'FR_POS', 'FR_FOUND')

            def hay():
                fr._resolver_ref('FR_POS', 'FR_NEW')
                pars.si('FR_OK', lambda: _pon(e, c['FR_NEW'], L['FF_MAPA']))
            pars.si('FR_FOUND', hay)
            b.clear(c['FR_NEW'])
        e.igual_const(st['FR_TIPO'], 5, L['FF_T1'])
        e.if_nonzero(L['FF_T1'], mapa)
        _pon(e, c['FR_FF'], L['FF_FUENTE'])
        # mapa, fuente y otra vez los dos, por si al cargar uno se tiró el
        # otro; en la quinta se mira si el mapa sigue ahí
        e.set(L['FF_PASO'], 5)

        def paso():
            bit = L['W0']
            fbf.bit_de(e, L['FF_PASO'], 0, bit)
            e.if_nonzero(bit, lambda: _pon(e, L['FF_MAPA'], L['FF_OBJ']))
            e.if_zero(bit, lambda: _pon(e, L['FF_FUENTE'], L['FF_OBJ']))
            e.clear(L['FF_LON'])

            def algo():
                _busca_ranura(e)
                e.igual_const(L['FF_PASO'], 1, L['W1'])
                e.if_zero(L['W1'], lambda: e.if_zero(
                    L['FF_LON'], lambda: _trae(e, pars, fr)))
            e.if_nonzero(L['FF_OBJ'], algo)

            def es_mapa():
                _pon(e, L['FF_BAS'], L['MP_BASE'])
                _pon(e, L['FF_LON'], L['MP_LEN'])

            def es_fuente():
                _pon(e, L['FF_BAS'], L['FB_BASE'])
                _pon(e, L['FF_LON'], L['FB_LEN'])
                _pon(e, L['FF_I'], L['FF_ACT'])
            fbf.bit_de(e, L['FF_PASO'], 0, bit)
            e.if_nonzero(bit, es_mapa)
            e.if_zero(bit, es_fuente)
            e.sub(L['FF_PASO'], 1)
        b.while_(L['FF_PASO'], paso)
        e.if_nonzero(L['FB_LEN'], lambda: _prepara(e, pars, fr))
    carga()


def emitir_duena(b, fr):
    """Los GID resueltos de la ranura valen mientras no cambie el diccionario
    de fuente que la usa."""
    L, c = disposicion(), fr.c
    e = fbf._Ops(b, L)
    e.clear(L['FF_BAS'])
    for k in range(FF_RANURAS):
        e.igual_const(L['FF_ACT'], k, L['FF_T1'])

        def es(k=k):
            e.igual_celda(L['FF_DIC%d' % k], c['FO_CLAVE'], L['FF_T2'])
            e.if_zero(L['FF_T2'], lambda: e.set(L['FF_BAS'], 1))
            _pon(e, c['FO_CLAVE'], L['FF_DIC%d' % k])
        e.if_nonzero(L['FF_T1'], es)
    e.if_nonzero(L['FF_BAS'], lambda: _olvida_ranura(e, L['FF_ACT']))


def _prepara(e, pars, fr):
    """Lee las tablas de la fuente activa y lo que hace falta del PDF."""
    b, L, c = e.b, e.L, fr.c
    fr._st_set('FR_ACTIVA', 1)
    _pon(e, L['FF_ACT'], L['FF_I'])
    emitir_duena(b, fr)
    # CFF suelto (empieza por 1), Type 1 (por % o por la marca PFB) o sfnt
    e.clear(L['W0'])
    leer_byte(e, L['W0'], L['W1'])
    e.clear(L['ES_T1'])
    e.clear(L['H148'])
    for v in (37, 128):
        e.igual_const(L['W1'], v, L['H149'])
        e.if_nonzero(L['H149'], lambda: e.set(L['H148'], 1))
    e.if_nonzero(L['H148'], lambda: fuente_tipo1.emitir_preparar(
        e, FF_XOR_LOG, FF_BASE_LOG))
    e.clear(L['W0'])
    leer_byte(e, L['W0'], L['W1'])
    e.igual_const(L['W1'], fuente_tipo1.MARCA, L['H148'])
    e.igual_const(L['W1'], 1, L['H149'])
    # las tablas de una fuente no valen para la siguiente
    for nombre in ('T_HEAD', 'T_LOCA', 'T_GLYF', 'T_CMAP', 'CFF_CS_N'):
        e.clear(L[nombre])

    def cff():
        for nombre in ('T_HEAD', 'T_MAXP', 'T_HHEA', 'T_HMTX', 'T_LOCA',
                       'T_GLYF', 'T_CMAP', 'T_CFF', 'T_POST', 'NUM_HM', 'LOCA_FMT',
                       'CFF_BASE'):
            e.clear(L[nombre])
        e.set(L['UPM'], 1000)
        e.set(L['ES_CFF'], 1)
        fbf.emitir_parsear_cff(e)
    e.if_nonzero(L['H149'], cff)
    e.if_nonzero(L['H148'], lambda: fuente_tipo1.emitir_abrir(e))
    e.if_zero(L['H149'], lambda: e.if_zero(
        L['H148'], lambda: fbf.emitir_parsear_sfnt(e)))
    _elige_cmap(e)

    # contornos: charstrings, o glyf con su loca y su head
    def tt():
        e.if_nonzero(L['T_GLYF'], lambda: e.if_nonzero(
            L['T_LOCA'], lambda: e.if_nonzero(
                L['T_HEAD'], lambda: e.set(L['FU_LISTA'], 1))))
    e.if_zero(L['ES_CFF'], tt)
    e.if_nonzero(L['ES_CFF'], lambda: e.if_nonzero(
        L['CFF_CS_N'], lambda: e.set(L['FU_LISTA'], 1)))
    # la que no se puede dibujar cuenta como no incrustada
    e.if_zero(L['FU_LISTA'], lambda: fr._st_set('FR_ACTIVA', 0))
    # ¿simbólica? ¿con /Encoding?
    fr._leer_flags('FR_B')
    fbf.bit_de(e, c['FR_B'], 2, L['FU_SIMB'])
    e.igual_const(L['FU_SIMB'], 0, L['FU_NOSIMB'])
    pars.scan_key_dict('FR_OBJ', b'/Encoding', 'FR_POS', 'FR_FOUND')
    _pon(e, c['FR_FOUND'], L['FU_HAYENC'])
    e.if_nonzero(L['FU_HAYENC'], lambda: e.clear(L['FU_SIMB']))
    b.clear(c['FR_B'])


def _elige_cmap(e):
    """SUB_U, SUB_S y SUB_M: subtablas Unicode, simbólica (3,0) y Mac (1,0)."""
    b, L = e.b, e.L
    W = [L['W%d' % i] for i in range(20)]
    for n in ('SUB_U', 'SUB_S', 'SUB_M', 'SUB_RG'):
        e.clear(L[n])

    def hay():
        _pon(e, L['T_CMAP'], W[0])
        e.add(W[0], 2)
        leer_u16(e, W[0], W[1])
        e.add(W[0], 2)

        def registro():
            leer_u16(e, W[0], W[2])      # plataforma
            e.add(W[0], 2)
            leer_u16(e, W[0], W[3])      # codificación
            e.add(W[0], 2)
            leer_u32(e, W[0], W[4])
            e.add(W[0], 4)
            e.add_cell(W[4], L['T_CMAP'])
            leer_u16(e, W[4], W[5])
            e.clear(W[6])
            for f in (0, 4, 6, 12):
                e.igual_const(W[5], f, W[7])
                e.if_nonzero(W[7], lambda: e.set(W[6], 1))
            # rango entre las Unicode: (3,10) 3, (3,1) 2, (0,*) 1
            e.clear(W[8])

            def de_windows():
                e.igual_const(W[3], 0, W[7])
                e.if_nonzero(W[7], lambda: _pon(e, W[4], L['SUB_S']))
                for enc, rg in ((10, 3), (1, 2)):
                    e.igual_const(W[3], enc, W[7])
                    e.if_nonzero(W[7], lambda rg=rg: e.set(W[8], rg))

            def de_mac():
                e.igual_const(W[3], 0, W[7])
                e.if_nonzero(W[7], lambda: _pon(e, W[4], L['SUB_M']))

            def vale():
                for p, cuerpo in ((3, de_windows), (1, de_mac),
                                  (0, lambda: e.set(W[8], 1))):
                    e.igual_const(W[2], p, W[9])
                    e.if_nonzero(W[9], cuerpo)
                e.lt(L['SUB_RG'], W[8], W[7])

                def mejor():
                    _pon(e, W[8], L['SUB_RG'])
                    _pon(e, W[4], L['SUB_U'])
                e.if_nonzero(W[7], mejor)
            e.if_nonzero(W[6], vale)
            e.sub(W[1], 1)
        b.while_(W[1], registro)
    e.if_nonzero(L['T_CMAP'], hay)


# ---------------------------------------------------------------------------
# código -> GID
# ---------------------------------------------------------------------------

def _busca_cmap(e, sub, cp, out):
    """out = GID de cp en la subtabla (formatos 0, 4, 6 y 12); 0 si no está."""
    b, L = e.b, e.L
    W = [L['W%d' % (20 + i)] for i in range(16)]
    pos, fmt, n, f, ini, fin, val = W[:7]
    e.clear(out)
    leer_u16(e, sub, fmt)

    def relativo(dst, k):
        _pon(e, sub, dst)
        e.add(dst, k)

    def f0():
        e.set(n, 256)
        e.lt(cp, n, f)

        def dentro():
            relativo(pos, 6)
            e.add_cell(pos, cp)
            leer_byte(e, pos, out)
        e.if_nonzero(f, dentro)

    def f6():
        relativo(pos, 6)
        leer_u16(e, pos, ini)
        e.add(pos, 2)
        leer_u16(e, pos, n)
        e.add_cell(n, ini)
        e.lt(cp, ini, f)

        def desde():
            e.lt(cp, n, f)

            def dentro():
                e.add(pos, 2)
                _pon(e, cp, val)
                e.sub_celda(val, ini)
                e.add_cell(val, val)
                e.add_cell(pos, val)
                leer_u16(e, pos, out)
            e.if_nonzero(f, dentro)
        e.if_zero(f, desde)

    def f4():
        # primer segmento cuyo final no se queda corto
        x2, tope = W[8], W[9]
        relativo(pos, 6)
        leer_u16(e, pos, x2)
        relativo(pos, 14)
        _pon(e, pos, tope)
        e.add_cell(tope, x2)
        e.lt(pos, tope, n)

        def busca():
            leer_u16(e, pos, fin)
            e.lt(fin, cp, n)

            def otro():
                e.add(pos, 2)
                e.lt(pos, tope, n)
            e.if_nonzero(n, otro)
        b.while_(n, busca)
        e.lt(pos, tope, f)

        def segmento():
            e.add(pos, 2)
            e.add_cell(pos, x2)
            leer_u16(e, pos, ini)
            e.lt(cp, ini, f)

            def dentro():
                delta, rango = W[10], W[11]
                e.add_cell(pos, x2)
                leer_u16(e, pos, delta)
                e.add_cell(pos, x2)
                leer_u16(e, pos, rango)

                def por_tabla():
                    e.add_cell(pos, rango)
                    _pon(e, cp, val)
                    e.sub_celda(val, ini)
                    e.add_cell(val, val)
                    e.add_cell(pos, val)
                    leer_u16(e, pos, out)
                    e.if_nonzero(out, lambda: e.add_cell(out, delta))

                def directo():
                    _pon(e, cp, out)
                    e.add_cell(out, delta)
                e.if_nonzero(rango, por_tabla)
                e.if_zero(rango, directo)
                _pon(e, out, val)
                e.partir(val, 16, n, out)
                e.clear(n)
            e.if_zero(f, dentro)
        e.if_nonzero(f, segmento)

    def f12():
        relativo(pos, 12)
        leer_u32(e, pos, n)
        e.add(pos, 4)

        def grupo():
            leer_u32(e, pos, ini)
            e.add(pos, 4)
            leer_u32(e, pos, fin)
            e.add(pos, 4)
            e.sub(n, 1)
            e.lt(fin, cp, f)
            e.if_nonzero(f, lambda: e.add(pos, 4))

            def aqui():
                e.clear(n)
                e.lt(cp, ini, f)

                def dentro():
                    leer_u32(e, pos, out)
                    e.add_cell(out, cp)
                    e.sub_celda(out, ini)
                e.if_zero(f, dentro)
            e.if_zero(f, aqui)
        b.while_(n, grupo)
    for v, cuerpo in ((0, f0), (4, f4), (6, f6), (12, f12)):
        e.igual_const(fmt, v, W[12])
        e.if_nonzero(W[12], cuerpo)


def _gid_truetype(e, cod, uni, out):
    """Simple con cmap: prueba el Unicode, el código, 0xF000 + código y la Mac;
    en las simbólicas sin /Encoding, el Unicode va el último.  Si no es
    simbólica, un nombre /gN que no esté en post es el glifo N."""
    b, L = e.b, e.L
    k, modo, sub, cp, f = (L['H%d' % i] for i in range(40, 45))
    e.clear(k)
    e.set(L['H45'], 1)
    num = L['H50']
    _lee_ff(e, FF_GNUM_LOG, cod, num)
    e.if_zero(L['FU_NOSIMB'], lambda: e.clear(num))
    e.if_nonzero(num, lambda: e.clear(L['H45']))

    def intento():
        e.clear(L['H45'])
        _pon(e, k, modo)
        e.add_cell(modo, L['FU_SIMB'])
        e.igual_const(modo, 4, f)
        e.if_nonzero(f, lambda: e.clear(modo))
        e.clear(sub)
        _pon(e, cod, cp)

        def unicode():
            # sin nombre conocido, el código tal cual
            e.if_nonzero(uni, lambda: _pon(e, uni, cp))
            _pon(e, L['SUB_U'], sub)

        def simbolo():
            _pon(e, L['SUB_S'], sub)

        def simbolo_f0():
            _pon(e, L['SUB_S'], sub)
            e.add(cp, 0xF000)

        def mac():
            _pon(e, L['SUB_M'], sub)

            def convierte():
                # el código Mac del Unicode: ASCII, o el de la tabla
                e.set(L['H46'], 128)
                e.lt(uni, L['H46'], f)
                e.if_nonzero(f, lambda: _pon(e, uni, cp))

                def alto():
                    i, v = L['H47'], L['H48']
                    e.clear(i)

                    def mira():
                        _lee_ff(e, FF_MAC_LOG, i, v)
                        e.igual_celda(v, uni, f)

                        def es():
                            _pon(e, i, cp)
                            e.add(cp, 128)
                        e.if_nonzero(f, es)
                        e.add(i, 1)
                        e.sub(L['H46'], 1)
                    b.while_(L['H46'], mira)
                e.if_zero(f, alto)
            e.if_nonzero(L['FU_HAYENC'], lambda: e.if_nonzero(uni, convierte))
        for v, cuerpo in enumerate((unicode, simbolo, simbolo_f0, mac)):
            e.igual_const(modo, v, L['H49'])
            e.if_nonzero(L['H49'], cuerpo)
        e.if_nonzero(sub, lambda: _busca_cmap(e, sub, cp, out))
        e.add(k, 1)

        def otro():
            e.set(f, 4)
            e.lt(k, f, L['H45'])
        e.if_zero(out, otro)
    b.while_(L['H45'], intento)

    def sin_cmap():
        _pon(e, L['SUB_U'], f)
        e.add_cell(f, L['SUB_S'])
        e.add_cell(f, L['SUB_M'])
        e.if_zero(f, lambda: _pon(e, cod, out))
    e.if_zero(out, lambda: _busca_post(e, cod, out))

    def por_numero():
        e.sub(num, 1)
        e.lt(num, L['NUM_GID'], f)
        e.if_nonzero(f, lambda: _pon(e, num, out))
        e.clear(num)
    e.if_zero(out, lambda: e.if_nonzero(num, por_numero))
    e.if_zero(out, sin_cmap)


def _clave_cadena(e, ini, n, out, W):
    """out = clave de los `n` bytes de la fuente desde `ini`, como
    fuentes_estandar.clave_nombre; deja `ini` detrás y `n` a cero."""
    h1, h2, ch, t = W[:4]
    _pon(e, n, out)
    for _ in range(2):
        e.mul256(out)
    e.clear(h1)
    e.clear(h2)
    e.set(W[4], 251)

    def letra():
        leer_byte(e, ini, ch)
        for h, mul in ((h1, 5), (h2, 7)):
            e.mul_const(h, mul, W[5])
            e.add_cell(W[5], ch)
            e.div_mod(W[5], W[4], W[6], h)
        e.add(ini, 1)
        e.sub(n, 1)
    e.b.while_(n, letra)
    e.add_cell(out, h1)
    _pon(e, h2, t)
    e.mul256(t)
    for _ in range(5):
        e.sub_celda(t, h2)
    e.add_cell(out, t)


def _busca_post(e, cod, out):
    """out = GID con el nombre que el PDF da al código, por la tabla post
    (formato 2); 0 si no está."""
    b, L = e.b, e.L
    W = [L['W%d' % i] for i in range(16)]
    clave, num, pos, fin, k, f, v, n = W[:8]
    idx = W[8]
    _lee_ff(e, FF_CLAVE_LOG, cod, clave)
    e.if_zero(L['FU_HAYENC'], lambda: e.clear(clave))
    e.if_zero(L['T_POST'], lambda: e.clear(clave))

    def formato():
        leer_u16(e, L['T_POST'], v)
        e.igual_const(v, 2, f)
        e.if_zero(f, lambda: e.clear(clave))
    e.if_nonzero(clave, formato)

    def busca():
        # el índice del nombre: en los estándar o en las cadenas propias
        e.clear(idx)
        e.clear(k)
        e.set(n, 258)

        def estandar():
            _lee_ff(e, FF_POST_LOG, k, v)
            e.igual_celda(v, clave, f)

            def es():
                _pon(e, k, idx)
                e.set(n, 1)
            e.if_nonzero(f, es)
            e.add(k, 1)
            e.sub(n, 1)
        b.while_(n, estandar)
        _pon(e, L['T_POST'], pos)
        e.add(pos, 32)
        leer_u16(e, pos, num)
        e.add(pos, 2)

        def propias():
            _pon(e, pos, fin)
            e.add_cell(fin, num)
            e.add_cell(fin, num)
            e.set(k, 258)
            # como mucho tantas cadenas como glifos
            _pon(e, num, n)

            def cadena():
                leer_byte(e, fin, W[9])
                e.add(fin, 1)
                _clave_cadena(e, fin, W[9], v, [L['H%d' % i]
                                                for i in range(60, 67)])
                e.igual_celda(v, clave, f)
                e.sub(n, 1)

                def es():
                    _pon(e, k, idx)
                    e.clear(n)
                e.if_nonzero(f, es)
                e.add(k, 1)
            b.while_(n, cadena)
        e.if_zero(idx, propias)

        def glifos():
            e.clear(k)
            _pon(e, num, n)

            def uno():
                leer_u16(e, pos, v)
                e.add(pos, 2)
                e.igual_celda(v, idx, f)
                e.sub(n, 1)

                def es():
                    _pon(e, k, out)
                    e.clear(n)
                e.if_nonzero(f, es)
                e.add(k, 1)
            b.while_(n, uno)
        e.if_nonzero(idx, glifos)
    e.if_nonzero(clave, busca)


def _clave_de_sid(e, sid, out):
    """out = clave del nombre: la de la tabla, o la de su cadena en la fuente."""
    b, L = e.b, e.L
    W = [L['W%d' % i] for i in range(12)]
    h1, h2, ch, ini, fin, f, n, t = W[:8]
    e.set(n, 391)
    e.lt(sid, n, f)
    e.if_nonzero(f, lambda: _lee_ff(e, FF_SID_LOG, sid, out))

    def propia():
        _pon(e, sid, t)
        e.sub(t, 391)
        e.clear(out)
        e.lt(t, L['CFF_STR_N'], f)

        def esta():
            fbf.cff_entrada(e, L['CFF_STR_OFFS'], L['CFF_STR_OSZ'],
                            L['CFF_STR_DATA'], t, ini, fin)
            _pon(e, fin, n)
            e.sub_celda(n, ini)
            _clave_cadena(e, ini, n, out, [h1, h2, ch, t] + W[8:11])
        e.if_nonzero(f, esta)
    e.set(n, 391)
    e.lt(sid, n, f)
    e.if_zero(f, propia)


def _busca_charset(e, buscado, por_nombre, out):
    """out = GID cuyo SID (o CID) es `buscado`; por nombre compara claves."""
    b, L = e.b, e.L
    H = [L['H%d' % i] for i in range(60, 72)]
    fmt, pos, g, sid, quedan, f, sigue, clave = H[:8]
    e.clear(out)
    e.set(g, 1)
    e.clear(quedan)
    e.clear(sid)
    e.set(f, 3)
    e.lt(L['CFF_CHARSET_OFF'], f, H[8])       # predefinido: SID = GID
    _pon(e, L['CFF_CHARSET_OFF'], pos)
    e.if_zero(H[8], lambda: leer_byte(e, L['CFF_CHARSET_OFF'], fmt))
    e.add(pos, 1)
    e.lt(g, L['CFF_CS_N'], sigue)

    def glifo():
        def seguido():
            e.add(sid, 1)
            e.if_zero(H[8], lambda: e.sub(quedan, 1))

        def tramo():
            leer_u16(e, pos, sid)
            e.add(pos, 2)

            def con_resto():
                e.igual_const(fmt, 1, f)

                def uno():
                    leer_byte(e, pos, quedan)
                    e.add(pos, 1)

                def dos():
                    leer_u16(e, pos, quedan)
                    e.add(pos, 2)
                e.if_nonzero(f, uno)
                e.if_zero(f, dos)
            e.if_nonzero(fmt, con_resto)
        _pon(e, quedan, H[9])
        e.add_cell(H[9], H[8])
        e.if_nonzero(H[9], seguido)
        e.if_zero(H[9], tramo)
        if por_nombre:
            _clave_de_sid(e, sid, clave)
        e.igual_celda(clave if por_nombre else sid, buscado, f)
        e.if_nonzero(f, lambda: _pon(e, g, out))
        e.add(g, 1)
        e.lt(g, L['CFF_CS_N'], sigue)
        e.if_nonzero(f, lambda: e.clear(sigue))
    b.while_(sigue, glifo)


# Codificación predefinida Expert de CFF: (primer código, último, SID del primero)
EXPERT = (
    (32, 32, 1), (33, 34, 229), (36, 43, 231), (44, 46, 13), (47, 47, 99),
    (48, 57, 239), (58, 59, 27), (60, 63, 249), (65, 69, 253), (73, 73, 258),
    (76, 79, 259), (82, 84, 263), (86, 86, 266), (87, 88, 109), (89, 91, 267),
    (93, 126, 270), (161, 163, 304), (166, 170, 307), (172, 172, 312),
    (175, 175, 313), (178, 179, 314), (182, 184, 316), (188, 188, 158),
    (189, 189, 155), (190, 190, 163), (191, 197, 319), (200, 200, 326),
    (201, 201, 150), (202, 202, 164), (203, 203, 169), (204, 255, 327))


def _gid_cff_simple(e, cod, out):
    """Por el nombre que da el PDF y, si no da ninguno, por la codificación de
    la propia fuente."""
    b, L = e.b, e.L
    clave = L['H40']
    W = [L['W%d' % i] for i in range(12)]
    e.clear(out)
    _lee_ff(e, FF_CLAVE_LOG, cod, clave)

    def tipo1():
        e.if_zero(clave, lambda: fuente_tipo1.clave_propia(e, cod, clave))
        e.if_nonzero(clave, lambda: fuente_tipo1.busca_clave(e, clave, out))
        e.clear(clave)

    def interna():
        def tabla():
            # formato (bit 7: suplemento), cuántos, y códigos sueltos (0) o
            # tramos (1)
            pos, fmt, n, g, primero, resto, f = W[:7]
            _pon(e, L['CFF_ENC_OFF'], pos)
            leer_byte(e, pos, primero)
            e.partir(primero, 7, W[10], fmt)
            e.add(pos, 1)
            leer_byte(e, pos, n)
            e.add(pos, 1)
            e.set(g, 1)

            def entrada():
                leer_byte(e, pos, primero)
                e.add(pos, 1)
                e.clear(resto)

                def tramo():
                    leer_byte(e, pos, resto)
                    e.add(pos, 1)
                e.if_nonzero(fmt, tramo)
                e.lt(cod, primero, f)

                def desde():
                    _pon(e, primero, W[7])
                    e.add_cell(W[7], resto)
                    e.lt(W[7], cod, f)

                    def aqui():
                        _pon(e, cod, out)
                        e.sub_celda(out, primero)
                        e.add_cell(out, g)
                    e.if_zero(f, aqui)
                e.if_zero(f, desde)
                e.add_cell(g, resto)
                e.add(g, 1)
                e.sub(n, 1)
            b.while_(n, entrada)

            def suplemento():
                # cuántos, y (código u8, SID u16)
                leer_byte(e, pos, n)
                e.add(pos, 1)

                def otro():
                    leer_byte(e, pos, primero)
                    e.add(pos, 1)
                    e.igual_celda(primero, cod, f)
                    e.if_nonzero(f, lambda: leer_u16(e, pos, L['H41']))
                    e.add(pos, 2)
                    e.sub(n, 1)
                b.while_(n, otro)
                e.if_nonzero(L['H41'],
                             lambda: _clave_de_sid(e, L['H41'], clave))
            e.clear(L['H41'])
            e.if_nonzero(W[10], suplemento)
        e.set(W[8], 1)
        e.lt(W[8], L['CFF_ENC_OFF'], W[9])
        e.if_nonzero(W[9], tabla)

        def predefinida():
            def experta():
                sid, tope, f, g = L['H41'], W[0], W[1], W[2]
                e.clear(sid)
                for a, z, s in EXPERT:
                    e.set(tope, a)
                    e.lt(cod, tope, f)
                    e.set(tope, z)
                    e.lt(tope, cod, g)
                    e.add_cell(f, g)

                    def aqui(a=a, s=s):
                        _pon(e, cod, sid)
                        e.sub(sid, a)
                        e.add(sid, s)
                    e.if_zero(f, aqui)
                e.if_nonzero(sid, lambda: _clave_de_sid(e, sid, clave))
                e.clear(sid)
            e.igual_const(L['CFF_ENC_OFF'], 1, W[8])
            e.if_nonzero(W[8], experta)
            e.if_zero(L['CFF_ENC_OFF'],
                      lambda: _lee_ff(e, FF_BASE_LOG, cod, clave))
        e.if_zero(W[9], predefinida)
    e.if_nonzero(L['ES_T1'], tipo1)

    def tipo2():
        e.if_zero(clave, interna)
        e.if_nonzero(clave, lambda: _busca_charset(e, clave, True, out))
        # sin nombre es .notdef, que puede estar repetido en el charset
        e.if_zero(clave, lambda: e.if_zero(
            out, lambda: _busca_charset(e, clave, False, out)))
    e.if_zero(L['ES_T1'], tipo2)


def emitir_reserva(b, fr):
    """Contornos propios para la fuente sin incrustar que se acaba de elegir."""
    fuentes_reserva.emitir_elegir(fbf._Ops(b, disposicion()), fr,
                                  FF_RES_LOG, FF_BUF_LOG)


def emitir_ancho_reserva(b, L, gid, out):
    fuentes_reserva.emitir_ancho(fbf._Ops(b, L), FF_RES_LOG, gid,
                                 FF_BUF_LOG, out)


def emitir_gid_actual(b, pars, fr, L, code_cell, out_gid):
    """GID del código actual: el de la cadena o, en las Type0, el CID."""
    e = fbf._Ops(b, L)
    es = L['H129']
    _pon(e, L['FU_RES'], es)
    e.if_nonzero(es, lambda: fuentes_reserva.emitir_gid(
        e, fr, code_cell, out_gid, FF_RES_LOG))
    e.if_zero(L['FU_RES'], lambda: _gid_incrustada(
        b, pars, fr, L, code_cell, out_gid))


def _gid_incrustada(b, pars, fr, L, code_cell, out_gid):
    e = fbf._Ops(b, L)
    st = fr.st
    uni = fr.trt._a('GLYPH')
    cod, idx, v, bajo, f = (L['H%d' % i] for i in range(130, 135))
    b.clear(out_gid)
    _pon(e, code_cell, cod)
    # lo ya resuelto: código * 65536 + GID + 1, en la ranura de la fuente
    e.partir(cod, 8, v, bajo)
    _pon(e, L['FF_ACT'], idx)
    e.mul256(idx)
    e.add_cell(idx, bajo)
    _lee_ff(e, FF_CG_LOG, idx, v)
    e.partir(v, 16, f, bajo)
    e.igual_celda(f, cod, L['H135'])
    e.clear(L['H136'])
    e.if_nonzero(L['H135'], lambda: e.if_nonzero(
        bajo, lambda: e.set(L['H136'], 1)))

    def conocido():
        _pon(e, bajo, out_gid)
        e.sub(out_gid, 1)

    def resuelve():
        g = L['H137']
        e.clear(g)

        def de_cid():
            def cff():
                e.if_nonzero(L['CFF_ROS'],
                             lambda: _busca_charset(e, cod, False, g))
                e.if_zero(L['CFF_ROS'], lambda: _pon(e, cod, g))

            def tt():
                def por_mapa():
                    pos = L['W0']
                    _pon(e, cod, pos)
                    e.add_cell(pos, pos)
                    e.lt(pos, L['MP_LEN'], L['W1'])

                    def dentro():
                        e.add_cell(pos, L['MP_BASE'])
                        _lee_ff(e, FF_BUF_LOG, pos, g)
                        e.mul256(g)
                        e.add(pos, 1)
                        _lee_ff(e, FF_BUF_LOG, pos, L['W2'])
                        e.add_cell(g, L['W2'])
                    e.if_nonzero(L['W1'], dentro)
                e.if_nonzero(L['MP_LEN'], por_mapa)
                e.if_zero(L['MP_LEN'], lambda: _pon(e, cod, g))
            # un OpenType con CFF también lleva mapa; un CFF suelto, no
            e.set(L['W3'], 1)
            e.if_nonzero(L['ES_CFF'], lambda: (
                e.if_zero(L['MP_LEN'], lambda: e.clear(L['W3'])),
                e.if_zero(L['T_CFF'], lambda: e.clear(L['W3']))))
            _pon(e, L['W3'], L['W4'])
            e.if_nonzero(L['W3'], tt)
            e.if_zero(L['W4'], cff)

        def simple():
            def cff():
                e.if_zero(L['CFF_ROS'], lambda: _gid_cff_simple(e, cod, g))
                e.if_nonzero(L['CFF_ROS'], lambda: _pon(e, cod, g))
            e.if_nonzero(L['ES_CFF'], cff)
            e.if_zero(L['ES_CFF'], lambda: _gid_truetype(e, cod, uni, g))
        e.if_nonzero(st['FR_CODE2'], de_cid)
        e.if_zero(st['FR_CODE2'], simple)
        _pon(e, g, out_gid)
        _pon(e, cod, v)
        for _ in range(2):
            e.mul256(v)
        e.add_cell(v, g)
        e.add(v, 1)
        _escribe_ff(e, FF_CG_LOG, idx, v)
    e.if_nonzero(L['H136'], conocido)
    e.if_zero(L['H136'], resuelve)
