"""Programas Type 1 clásicos (/FontFile) en Brainfuck.

Al cargar uno se recorre una sola vez, palabra a palabra: se descifra en su
sitio la parte de ``eexec`` (binaria o en hexadecimal) y después cada
subrutina y cada glifo.  Detrás del programa queda una tabla con lo que hace
falta para dibujar, y el resto lo hace el intérprete de ``fuentes_bf.py``, que
comparte casi todas las órdenes con Type 2.

Tabla (una celda por dato, a partir de ``T1_TAB``)::

    0..9          subrutinas, glifos, unidades por em y la matriz (MATRIZ)
    10..265       clave del nombre de cada código en la codificación propia
    266..         posición y largo de cada subrutina
    después       clave, posición y largo de cada glifo

Las posiciones se cuentan desde el principio de la fuente.  El primer byte del
programa se cambia por MARCA, que no es un byte: así se sabe que ya está hecho.
"""

from __future__ import annotations

import indice
import inflate
from fuentes_bf import _pon, leer_byte

MARCA = 1000
CABECERA = 10
MAX_SUBRS = 8000
MAX_GLIFOS = 6000
# celdas que hay que dejar libres detrás de la fuente
RESERVA = CABECERA + 256 + 2 * MAX_SUBRS + 3 * MAX_GLIFOS + 8


def _num(texto):
    """Los últimos ocho bytes de una palabra, como número."""
    return int.from_bytes(texto[-8:], 'big')


def lee(e, idx, out):
    """out = celda idx de la región de fuentes"""
    e.clear(out)
    inflate.leer_dinamico(e.b, e.L['FF_ARENA'], idx, out, e.L['COR_TMP'])


def escribe(e, idx, val):
    inflate.escribir_dinamico(e.b, e.L['FF_ARENA'], idx, val, e.L['COR_TMP'])


def _es_blanco(e, ch, out):
    """out = 1 si ch no pasa de 32"""
    c = e.L['TW39']
    e.set(out, 1)
    e.set(c, 32)
    e.lt(c, ch, e.L['TW38'])
    e.if_nonzero(e.L['TW38'], lambda: e.clear(out))


def _descifra(e, src, dst, n, r, hexa, xor_log):
    """Descifra n bytes de src en dst (posiciones absolutas) con la clave r.

    Con `hexa` cada byte son dos cifras, y n cuenta cifras y blancos.  Gasta
    src, dst, n y r."""
    L = e.L
    c, ch, cl, rh, rl, x, y, f, k = (L['TW%d' % i] for i in range(20, 29))
    alto, hay = L['TW29'], L['TW30']
    W = [L['TW%d' % i] for i in range(31, 39)]
    e.clear(hay)

    def un_byte():
        e.partir(r, 8, x, y)
        e.partir(x, 4, rh, rl)
        e.partir(c, 4, ch, cl)
        # xor de las dos mitades por tabla
        for a, bb, out in ((ch, rh, x), (cl, rl, y)):
            e.por16(a)
            e.add_cell(a, bb)
            e.clear(out)
            inflate.leer_dinamico(e.b, xor_log, a, out, L['COR_TMP'])
        e.por16(x)
        e.add_cell(x, y)
        escribe(e, dst, x)
        e.add(dst, 1)
        # r = (c + r) * 52845 + 22719, en 16 bits
        e.add_cell(r, c)
        e.set(k, 52845 * 65536)
        for w in W:
            e.clear(w)
        e.clear(y)
        indice.mul_q16(e.b, L['TW41'], r, k, y, W, L['TW40'])
        e.add(y, 22719)
        e.partir(y, 16, x, r)

    def cifra():
        # 0-9, A-F y a-f; lo demás se salta
        e.set(x, 48)
        e.lt(c, x, f)

        def desde():
            e.sub(c, 48)
            e.set(x, 10)
            e.lt(c, x, f)

            def letra():
                e.sub(c, 7)
                e.set(x, 42)
                e.lt(c, x, y)
                e.if_zero(y, lambda: e.sub(c, 32))
            e.if_zero(f, letra)
            e.set(x, 16)
            e.lt(c, x, f)

            def vale():
                def segunda():
                    e.por16(alto)
                    e.add_cell(c, alto)
                    un_byte()
                    e.clear(hay)

                def primera():
                    _pon(e, c, alto)
                    e.set(hay, 1)
                _pon(e, hay, L['TW19'])
                e.if_nonzero(L['TW19'], segunda)
                e.if_zero(L['TW19'], primera)
            e.if_nonzero(f, vale)
        e.if_zero(f, desde)

    def paso():
        lee(e, src, c)
        e.add(src, 1)
        e.if_nonzero(hexa, cifra)
        e.if_zero(hexa, un_byte)
        e.sub(n, 1)
    e.b.while_(n, paso)


def emitir_preparar(e, xor_log, base_std_log):
    """Recorre el programa activo y deja su tabla detrás.

    `xor_log` es la tabla de xor de medios bytes y `base_std_log` la de claves
    de StandardEncoding.  Deja FF_LIBRE tras la tabla (se llama recién cargada).
    """
    b, L = e.b, e.L
    T = [L['TW%d' % i] for i in range(20)]
    (pos, ch, tok, n1, n2, cuenta, signo, fase, clave, h1, h2, largo, blanco,
     f, g, q, sigue, iv, en_enc) = T[:19]
    X = [L['TX%d' % i] for i in range(24)]
    nombre, fin_tok, tab, ngl, nsub, cif, r, src, dst, ab, hexa, solo = X[:12]
    es_num, es_nom, fm, p1, p2, glt, m, cuarta = X[12:20]
    for c in T[:19] + X + [L['TX29'], L['TX30']]:
        e.clear(c)
    e.set(iv, 4)
    e.set(cif, 1)
    _pon(e, L['FB_BASE'], tab)
    e.add_cell(tab, L['FB_LEN'])
    # la tabla empieza a cero: puede haber restos de otra fuente
    e.set(X[20], CABECERA + 256 + 2 * MAX_SUBRS)
    _pon(e, tab, X[21])
    e.clear(X[22])

    def limpia():
        escribe(e, X[21], X[22])
        e.add(X[21], 1)
        e.sub(X[20], 1)
    b.while_(X[20], limpia)
    _pon(e, tab, glt)
    e.add(glt, CABECERA + 256 + 2 * MAX_SUBRS)

    def pon_tabla(k, val):
        _pon(e, tab, p1)
        e.add(p1, k)
        escribe(e, p1, val)

    def es(val, texto, accion):
        e.set(q, _num(texto))
        e.igual_celda(val, q, f)
        e.if_nonzero(f, accion)

    def fase_es(k, accion):
        e.igual_const(fase, k, g)
        e.if_nonzero(g, accion)

    def nuevo_token():
        for c in (tok, largo, h1, h2, n1, signo):
            e.clear(c)
        e.set(es_num, 1)

    def eexec():
        # tras la palabra, blancos; una cabecera PFB; y el cifrado
        def salta():
            # solo estos cuatro: el cifrado puede empezar por otro control
            leer_byte(e, pos, ch)
            e.clear(blanco)
            for v in (9, 10, 13, 32):
                e.igual_const(ch, v, f)
                e.if_nonzero(f, lambda: e.set(blanco, 1))
            e.if_nonzero(blanco, lambda: e.add(pos, 1))
            e.lt(pos, L['FB_LEN'], g)
            e.if_zero(g, lambda: e.clear(blanco))
        e.set(blanco, 1)
        b.while_(blanco, salta)
        e.igual_const(ch, 128, g)
        e.if_nonzero(g, lambda: e.add(pos, 6))
        # hexadecimal si las cuatro primeras son cifras
        e.set(hexa, 1)
        e.set(m, 4)
        _pon(e, pos, src)

        def mira():
            leer_byte(e, src, ch)
            e.add(src, 1)
            e.clear(p1)
            for lo, hi in ((47, 58), (64, 71), (96, 103)):
                e.set(q, lo)
                e.lt(q, ch, f)
                e.set(q, hi)
                e.lt(ch, q, g)
                e.if_nonzero(f, lambda: e.if_nonzero(
                    g, lambda: e.set(p1, 1)))
            e.if_zero(p1, lambda: e.clear(hexa))
            e.sub(m, 1)
        b.while_(m, mira)
        _pon(e, L['FB_BASE'], src)
        e.add_cell(src, pos)
        _pon(e, src, dst)
        _pon(e, dst, ab)
        e.lt(pos, L['FB_LEN'], g)
        e.clear(m)

        def queda():
            _pon(e, L['FB_LEN'], m)
            e.sub_celda(m, pos)
        e.if_nonzero(g, queda)
        e.set(r, 55665)
        e.set(solo, 1)          # se descifra al salir de la palabra
        # los cuatro bytes de sal se tapan después, en el mismo sitio
        e.set(cuarta, 4)

    def binario():
        """Subrutina o glifo de n2 bytes, detrás del blanco que acaba RD."""
        _pon(e, n2, m)
        _pon(e, L['FB_BASE'], src)
        e.add_cell(src, pos)
        _pon(e, src, dst)
        _pon(e, L['FB_LEN'], q)
        e.sub_celda(q, pos)
        e.lt(q, m, f)
        e.if_nonzero(f, lambda: e.clear(m))
        # posición y largo sin la sal
        _pon(e, pos, X[20])
        _pon(e, m, X[21])

        def sin_sal():
            e.lt(m, iv, f)
            e.if_nonzero(f, lambda: e.clear(X[21]))

            def quita():
                e.add_cell(X[20], iv)
                e.sub_celda(X[21], iv)
            e.if_zero(f, quita)
        e.if_nonzero(cif, sin_sal)

        def subr():
            e.set(q, MAX_SUBRS)
            e.lt(X[23], q, f)

            def cabe():
                _pon(e, X[23], p2)
                e.add_cell(p2, p2)
                e.add_cell(p2, tab)
                e.add(p2, CABECERA + 256)

                def nueva():
                    escribe(e, p2, X[20])
                    e.add(p2, 1)
                    escribe(e, p2, X[21])
                # si /Subrs viene dos veces, vale la primera
                lee(e, p2, f)
                e.if_zero(f, nueva)
                e.lt(X[23], nsub, f)
                e.if_zero(f, lambda: (_pon(e, X[23], nsub), e.add(nsub, 1)))
            e.if_nonzero(f, cabe)

        def glifo():
            e.set(q, MAX_GLIFOS)
            e.lt(ngl, q, f)

            def cabe():
                for v in (clave, X[20], X[21]):
                    escribe(e, glt, v)
                    e.add(glt, 1)
                e.add(ngl, 1)
            e.if_nonzero(f, cabe)
        fase_es(1, subr)
        fase_es(3, glifo)
        e.add_cell(pos, m)
        e.set(r, 4330)
        e.clear(hexa)
        _pon(e, cif, solo)      # se descifra al salir de la palabra

    def palabra():
        # números: tok guarda la palabra, n1 el valor, n2 el anterior
        def numero():
            _pon(e, n2, X[23])
            _pon(e, n1, n2)
            e.add(cuenta, 1)
            es(nombre, b'/lenIV', lambda: (
                _pon(e, n1, iv),
                e.if_nonzero(signo, lambda: e.clear(cif)),
                e.clear(nombre)))

        def de_nombre():
            _pon(e, tok, nombre)
            e.clear(cuenta)
            e.clear(L['TX30'])
            # clave del nombre, como fuentes_estandar.clave_nombre
            _pon(e, largo, clave)
            for _ in range(2):
                e.mul256(clave)
            e.add_cell(clave, h1)
            _pon(e, h2, p1)
            e.mul256(p1)
            for _ in range(5):
                e.sub_celda(p1, h2)
            e.add_cell(clave, p1)
            es(tok, b'/Encoding', lambda: e.set(en_enc, 1))
            es(tok, b'/FontMatrix', lambda: _pon(e, pos, fm))

            def chars():
                e.set(fase, 2)
                e.clear(en_enc)
            es(tok, b'/CharStrings', chars)

            def subrs():
                e.if_zero(fase, lambda: e.set(fase, 1))
                e.clear(en_enc)
            es(tok, b'/Subrs', subrs)

        def normal():
            _pon(e, cuenta, X[22])
            e.clear(cuenta)

            def codificacion():
                def estandar():
                    e.clear(en_enc)
                    e.set(m, 256)
                    e.clear(src)
                    _pon(e, tab, dst)
                    e.add(dst, CABECERA)

                    def copia():
                        e.clear(q)
                        inflate.leer_dinamico(b, base_std_log, src, q,
                                              L['COR_TMP'])
                        escribe(e, dst, q)
                        e.add(src, 1)
                        e.add(dst, 1)
                        e.sub(m, 1)
                    b.while_(m, copia)
                es(tok, b'StandardEncoding', estandar)

                def put():
                    e.set(q, 256)
                    e.lt(n2, q, f)

                    def dentro():
                        _pon(e, tab, p2)
                        e.add(p2, CABECERA)
                        e.add_cell(p2, n2)
                        escribe(e, p2, clave)
                    e.if_nonzero(f, dentro)
                es(tok, b'put', put)
                # tras su `def`, los `put` de los procedimientos ya no son suyos
                es(tok, b'def', lambda: e.clear(en_enc))
            e.if_nonzero(en_enc, codificacion)
            _pon(e, L['TX30'], L['TX29'])
            e.clear(L['TX30'])
            es(tok, b'dup', lambda: e.set(L['TX30'], 1))

            def en_subrs():
                # dup número largo RD
                e.igual_const(X[22], 2, X[21])
                e.if_nonzero(X[21], lambda: e.if_nonzero(
                    L['TX29'], binario))

            def en_glifos():
                e.igual_const(X[22], 1, X[21])
                e.if_nonzero(X[21], binario)
                es(tok, b'end', lambda: e.clear(sigue))
            _pon(e, fase, X[20])
            e.igual_const(X[20], 1, p1)
            e.igual_const(X[20], 3, p2)
            _pon(e, p2, L['TX24'])
            e.if_nonzero(p1, en_subrs)
            e.if_nonzero(L['TX24'], en_glifos)
            es(tok, b'begin', lambda: fase_es(2, lambda: e.set(fase, 3)))
            es(tok, b'eexec', eexec)
        e.if_nonzero(es_nom, de_nombre)

        def otra():
            _pon(e, es_num, L['TX25'])
            e.if_nonzero(L['TX25'], numero)
            e.if_zero(L['TX25'], normal)
        _pon(e, es_nom, L['TX26'])
        e.if_zero(L['TX26'], otra)

    e.lt(pos, L['FB_LEN'], sigue)
    nuevo_token()

    def paso():
        leer_byte(e, pos, ch)
        e.add(pos, 1)
        # fin de palabra: blanco o delimitador
        _es_blanco(e, ch, fin_tok)
        e.clear(blanco)
        for d in b'/[]{}()<>%':
            e.igual_const(ch, d, f)
            e.if_nonzero(f, lambda: e.set(fin_tok, 1))
        _pon(e, fin_tok, L['TX27'])

        def acaba():
            e.igual_const(ch, 47, L['TX28'])
            e.if_nonzero(largo, palabra)
            # un nombre vacío no es palabra
            nuevo_token()
            _pon(e, L['TX28'], es_nom)

            def barra():
                e.set(tok, 47)
                e.clear(es_num)
            e.if_nonzero(es_nom, barra)

        def sigue_palabra():
            e.mul256(tok)
            e.add_cell(tok, ch)
            e.add(largo, 1)
            e.set(X[20], 251)
            for h, por in ((h1, 5), (h2, 7)):
                e.mul_const(h, por, X[21])
                e.add_cell(X[21], ch)
                e.div_mod(X[21], X[20], X[22], h)
            # ¿sigue siendo un número?
            e.set(q, 47)
            e.lt(q, ch, f)
            e.set(q, 58)
            e.lt(ch, q, g)
            e.b.clear(q)
            e.b.and_(f, g, q, X[22])

            def cifra():
                e.mul_const(n1, 10, X[21])
                e.add_cell(X[21], ch)
                e.sub(X[21], 48)
                _pon(e, X[21], n1)

            def no_cifra():
                e.igual_const(ch, 45, g)
                e.if_zero(g, lambda: e.clear(es_num))
                e.if_nonzero(g, lambda: e.set(signo, 1))
            _pon(e, q, X[22])
            e.if_nonzero(X[22], cifra)
            e.if_zero(X[22], no_cifra)
        e.if_nonzero(L['TX27'], acaba)
        e.if_zero(L['TX27'], sigue_palabra)

        def descifra():
            e.clear(solo)
            _descifra(e, src, dst, m, r, hexa, xor_log)

            def tapa():
                # la sal de eexec, a blancos
                e.set(q, 32)

                def uno():
                    escribe(e, ab, q)
                    e.add(ab, 1)
                    e.sub(cuarta, 1)
                b.while_(cuarta, uno)
            _pon(e, cuarta, g)
            e.if_nonzero(g, tapa)
        _pon(e, solo, L['TX28'])
        e.if_nonzero(L['TX28'], descifra)
        e.lt(pos, L['FB_LEN'], f)
        e.if_zero(f, lambda: e.clear(sigue))
    b.while_(sigue, paso)
    # la matriz es una escala casi siempre, pero no siempre
    e.set(L['UPM'], 1000)
    e.clear(L['MT_HAY'])

    def matriz():
        e.add_cell(fm, L['FB_BASE'])
        _matriz(e, fm)
    e.if_nonzero(fm, matriz)
    for k, n in enumerate(MATRIZ):
        pon_tabla(2 + k, L[n])
    _pon(e, tab, p1)
    escribe(e, p1, nsub)
    e.add(p1, 1)
    escribe(e, p1, ngl)
    _pon(e, L['FB_BASE'], p1)
    e.set(q, MARCA)
    escribe(e, p1, q)
    _pon(e, glt, L['FF_LIBRE'])


# lo que se guarda de la matriz
MATRIZ = ('UPM', 'MT_HAY') + tuple('MT_%s%s' % (v, c) for v in 'BCD'
                                   for c in 'MN')


def _numero(e, pos, val, neg, fin):
    """val = 2^40 * el número escrito en pos (absoluta), que queda detrás.

    neg = su signo; fin = 1 si no hay número en los próximos caracteres."""
    b, L = e.b, e.L
    ch, man, dec, exp, punto, sigue, nexp, t, f = (L['TW%d' % i]
                                                   for i in range(9))
    W = [L['TW%d' % i] for i in range(9, 17)]
    for c in (man, dec, exp, punto, neg, nexp, val):
        e.clear(c)
    e.set(fin, 1)

    def es_cifra(out):
        # cifra, signo o punto
        e.clear(out)
        e.set(t, 47)
        e.lt(t, ch, f)
        e.set(t, 58)
        e.lt(ch, t, W[0])
        e.b.and_(f, W[0], out, W[1])
    e.set(sigue, 20)

    def busca():
        lee(e, pos, ch)
        e.sub(sigue, 1)
        es_cifra(W[2])
        for v in b'-.':
            e.igual_const(ch, v, f)
            e.if_nonzero(f, lambda: e.set(W[2], 1))

        def aqui():
            e.clear(sigue)
            e.clear(fin)
        e.if_nonzero(W[2], aqui)
        e.if_zero(W[2], lambda: e.add(pos, 1))
    b.while_(sigue, busca)
    e.if_zero(fin, lambda: e.set(sigue, 24))

    def paso():
        lee(e, pos, ch)
        e.add(pos, 1)
        e.sub(sigue, 1)
        es_cifra(W[2])

        def cifra():
            e.igual_const(punto, 2, W[3])

            def exponente():
                e.mul_const(exp, 10, W[4])
                e.add_cell(W[4], ch)
                e.sub(W[4], 48)
                _pon(e, W[4], exp)

            def mantisa():
                # siete cifras bastan, y no se sale de la celda
                e.set(t, 1_000_000)
                e.lt(man, t, f)

                def cabe():
                    e.mul_const(man, 10, W[4])
                    e.add_cell(W[4], ch)
                    e.sub(W[4], 48)
                    _pon(e, W[4], man)
                    e.add_cell(dec, punto)
                e.if_nonzero(f, cabe)
            e.if_nonzero(W[3], exponente)
            e.if_zero(W[3], mantisa)

        def otro():
            e.clear(W[5])
            for v in b'.eE-+':
                e.igual_const(ch, v, f)

                def es(v=v):
                    e.set(W[5], 1)
                    if v == 46:
                        e.set(punto, 1)
                    elif v in b'eE':
                        e.set(punto, 2)
                    elif v == 45:
                        e.igual_const(punto, 2, W[6])
                        e.if_nonzero(W[6], lambda: e.set(nexp, 1))
                        e.if_zero(W[6], lambda: e.set(neg, 1))
                e.if_nonzero(f, es)
            e.if_zero(W[5], lambda: e.clear(sigue))
        e.if_nonzero(W[2], cifra)
        e.if_zero(W[2], otro)
    b.while_(sigue, paso)
    e.if_nonzero(nexp, lambda: e.add_cell(dec, exp))

    def resta():
        e.lt(exp, dec, f)
        e.if_nonzero(f, lambda: e.sub_celda(dec, exp))
        e.if_zero(f, lambda: e.clear(dec))
    e.if_zero(nexp, resta)
    e.set(t, 19)
    e.lt(dec, t, f)
    e.if_zero(f, lambda: (e.clear(dec), e.clear(man)))
    e.set(t, 1)

    def por10():
        e.mul_const(t, 10, W[7])
        _pon(e, W[7], t)
        e.sub(dec, 1)
    b.while_(dec, por10)
    for _ in range(40):
        e.add_cell(man, man)
    for w in W:
        e.clear(w)
    indice.div_u(b, L['TW18'], man, t, val, W)


def _matriz(e, pos):
    """UPM y MT_* de los cuatro números que hay escritos desde pos (absoluta,
    se gasta): UPM es 1/a y los otros van entre a."""
    b, L = e.b, e.L
    T = [L['TW%d' % i] for i in range(19, 34)]
    a, an, v, vn, fin, f, uno, mal = T[:8]
    W = [L['TW%d' % i] for i in range(8)]
    e.set(L['UPM'], 1000)
    e.clear(L['MT_HAY'])
    e.clear(mal)
    _numero(e, pos, a, an, fin)

    def divide(num, den, out):
        # redondeado
        e.div2(den, T[9])
        e.add_cell(T[9], num)
        for w in W:
            e.clear(w)
        e.clear(out)
        indice.div_u(b, L['TW18'], T[9], den, out, W)

    def hay():
        e.set(uno, 1 << 40)
        divide(uno, a, T[10])
        # escalas disparatadas, como si no estuviera
        e.set(f, 15)
        e.lt(f, T[10], vn)
        e.set(f, 65536)
        e.lt(T[10], f, v)
        e.if_nonzero(vn, lambda: e.if_nonzero(
            v, lambda: _pon(e, T[10], L['UPM'])))
        for k in 'BCD':
            _numero(e, pos, v, vn, fin)
            e.if_nonzero(fin, lambda: e.set(mal, 1))
            for _ in range(16):
                e.add_cell(v, v)
            divide(v, a, L['MT_%sM' % k])
            e.igual_celda(vn, an, f)
            e.clear(L['MT_%sN' % k])

            def negativo(k=k):
                e.if_nonzero(L['MT_%sM' % k],
                             lambda: e.set(L['MT_%sN' % k], 1))
            e.if_zero(f, negativo)
        # ¿hace falta?  b = c = 0 y d = a, con un margen de 1/1000
        e.set(f, 65)
        for k in 'BC':
            e.lt(f, L['MT_%sM' % k], v)
            e.if_nonzero(v, lambda: e.set(L['MT_HAY'], 1))
        _pon(e, L['MT_DM'], vn)
        e.add(vn, 65)
        e.sub(vn, 65536)
        # fuera de [-65, 65] la resta da la vuelta y también cuenta
        e.set(f, 131)
        e.lt(vn, f, v)
        e.if_zero(v, lambda: e.set(L['MT_HAY'], 1))
        e.if_nonzero(L['MT_DN'], lambda: e.set(L['MT_HAY'], 1))
        e.if_nonzero(mal, lambda: e.clear(L['MT_HAY']))
    e.if_nonzero(a, hay)


def matriz_cff(e, ini, mil=False):
    """Lo mismo con los operandos de un DICT de CFF: los pone en letra detrás
    de la fuente, que ahí hay sitio, y los lee de ahí.  Con `mil`, entre mil."""
    b, L = e.b, e.L
    pos, dst, ch, quedan, f, alto, bajo, t, esc = (L['TW%d' % i]
                                                   for i in range(35, 44))
    _pon(e, ini, pos)
    _pon(e, L['FF_LIBRE'], dst)
    e.set(quedan, 6)

    def pon(v):
        e.set(t, v)
        escribe(e, dst, t)
        e.add(dst, 1)

    def operando():
        leer_byte(e, pos, ch)
        e.add(pos, 1)
        e.sub(quedan, 1)
        e.igual_const(ch, 30, esc)

        def real():
            leer_byte(e, pos, ch)
            e.add(pos, 1)
            e.partir(ch, 4, alto, bajo)
            for m in (alto, bajo):
                def nibble(m=m):
                    e.igual_const(m, 15, f)
                    e.if_nonzero(f, lambda: e.clear(esc))
                    e.set(t, 10)
                    e.lt(m, t, f)

                    def cifra():
                        _pon(e, m, t)
                        e.add(t, 48)
                        escribe(e, dst, t)
                        e.add(dst, 1)
                    e.if_nonzero(f, cifra)
                    for k, txt in ((10, b'.'), (11, b'E'), (12, b'E-'),
                                   (14, b'-')):
                        e.igual_const(m, k, f)
                        e.if_nonzero(f, lambda txt=txt: [pon(v) for v in txt])
                e.if_nonzero(esc, nibble)
        # solo los enteros de una cifra; los demás no salen en matrices
        e.if_zero(esc, lambda: (e.set(t, 139), e.lt(ch, t, f), e.if_zero(
            f, lambda: (e.set(t, 149), e.lt(ch, t, alto), e.if_nonzero(
                alto, lambda: (e.sub(ch, 91), escribe(e, dst, ch),
                               e.add(dst, 1)))))))
        b.while_(esc, real)
        for v in b'E-3' if mil else b'':
            pon(v)
        pon(32)
    b.while_(quedan, operando)
    _pon(e, L['FF_LIBRE'], pos)
    _matriz(e, pos)


def emitir_abrir(e):
    """Lee la tabla ya hecha de la fuente activa a las celdas T1_*."""
    L = e.L
    p = L['TW0']
    e.set(L['ES_T1'], 1)
    e.set(L['ES_CFF'], 1)
    for n in ('CFF_ROS', 'CFF_LSUB_BIAS', 'CFF_GSUB_N', 'CFF_FD_ACT'):
        e.clear(L[n])
    _pon(e, L['FB_BASE'], p)
    e.add_cell(p, L['FB_LEN'])
    _pon(e, p, L['T1_ENC'])
    e.add(L['T1_ENC'], CABECERA)
    _pon(e, L['T1_ENC'], L['T1_SUBT'])
    e.add(L['T1_SUBT'], 256)
    _pon(e, L['T1_SUBT'], L['T1_GLT'])
    e.add(L['T1_GLT'], 2 * MAX_SUBRS)
    for n in ('CFF_LSUB_N', 'CFF_CS_N') + MATRIZ:
        lee(e, p, L[n])
        e.add(p, 1)


def busca_clave(e, clave, out):
    """out = 1 + número del glifo de esa clave; 0 si no está."""
    b, L = e.b, e.L
    pos, quedan, v, f = (L['TW%d' % i] for i in range(4))
    e.clear(out)
    _pon(e, L['T1_GLT'], pos)
    _pon(e, L['CFF_CS_N'], quedan)

    def paso():
        lee(e, pos, v)
        e.add(pos, 3)
        e.sub(quedan, 1)
        e.igual_celda(v, clave, f)

        def es():
            _pon(e, L['CFF_CS_N'], out)
            e.sub_celda(out, quedan)
            e.clear(quedan)
        e.if_nonzero(f, es)
    b.while_(quedan, paso)


def clave_propia(e, cod, clave):
    """clave = la de ese código en la codificación de la fuente"""
    L = e.L
    p, c = L['TW0'], L['TW1']
    e.clear(clave)
    e.set(c, 256)
    e.lt(cod, c, L['TW2'])

    def dentro():
        _pon(e, L['T1_ENC'], p)
        e.add_cell(p, cod)
        lee(e, p, clave)
    e.if_nonzero(L['TW2'], dentro)


def entrada_glifo(e, gid, ini, fin):
    """Límites del programa del glifo gid (contando desde 1)."""
    L = e.L
    p, t = L['TW0'], L['TW1']
    e.sub(gid, 1)
    _pon(e, gid, p)
    e.add_cell(p, gid)
    e.add_cell(p, gid)
    e.add(gid, 1)
    e.add_cell(p, L['T1_GLT'])
    e.add(p, 1)
    _limites(e, p, t, ini, fin)


def entrada_subr(e, k, ini, fin):
    L = e.L
    p, t = L['TW0'], L['TW1']
    _pon(e, k, p)
    e.add_cell(p, k)
    e.add_cell(p, L['T1_SUBT'])
    _limites(e, p, t, ini, fin)


def _limites(e, p, t, ini, fin):
    lee(e, p, ini)
    e.add(p, 1)
    lee(e, p, t)
    _pon(e, ini, fin)
    e.add_cell(fin, t)
