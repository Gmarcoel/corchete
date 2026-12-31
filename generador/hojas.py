"""Bajar por un árbol de páginas muy hondo.

El camino normal abre cada nodo por su cuenta.  Si el árbol es una cadena de miles
de niveles repartida entre flujos de objetos, eso es descomprimir los mismos flujos
una y otra vez.  Aquí, al abrir un flujo se apuntan de una vez todos los nodos que
trae, y así cada flujo se abre una vez.

NOD[n], para el objeto n: 0 no visto, 1 que lo mire el camino normal, 2 una página,
3 + p una lista que está en LIS[p]: /Count + 1 (0 si no hay), /Parent, cuántos hijos,
qué trae de lo que se hereda (un bit por clave de HEREDA), y los hijos.

Lo que no sea un diccionario corriente se queda en 1, y quien lo lee y decide es el
camino normal.  Lo mismo la página, una vez encontrada.

Una página hereda de los nodos que tiene encima.  HJR0, HJR1... son el último que
trae cada clave, o aquel desde el que se empezó a bajar, y HJUL el padre de donde se
acaba: quien suba buscando una clave salta del uno al otro.
"""
from puro import ex, igual

# lo que se hereda (ISO 32000-2, tabla 31, y lo que además mira pdfparse.py)
HEREDA = (b'MediaBox', b'Resources', b'Rotate', b'CropBox', b'UserUnit', b'Group')
CELDAS = ['HJ' + n for n in (
    'CU TA TE K P PI N VE UL MA FA VU CI SI V Q C X '    # baja
    'NS CN CF CL MX LP '                                    # lo del flujo
    'I J FI D VA KC KK NK MK NN NC NP NE TY MAL A B H L OK'  # apunta
).split()] + ['HJR%d' % k for k in range(len(HEREDA))]
CELDAS += ['HJRELLENO'] * (len(CELDAS) % 2)

MAX_HIJOS = 1024
HERMANAS = 1 << 14
FICHA = 4


def _clave(s):
    assert len(s) < 10
    n = 0
    for ch in s:
        n = n * 128 + ch
    return n


class Hojas:
    """`base`: celdas a cero, que `limpia` deja otra vez a cero."""

    def __init__(self, e, base, celdas, objetos, tipo, valor, nuevo,
                 texto, numeros, sitios, hermanas):
        self.hermanas = hermanas
        self.e, self.NOD, self.objetos = e, base, objetos
        self.LIS = base + objetos
        self.tope = celdas - objetos - FICHA - MAX_HIJOS - 8
        assert self.tope > 1_000_000
        self.tipo, self.valor, self.nuevo = tipo, valor, nuevo
        self.texto, self.numeros, self.sitios = texto, numeros, sitios

    # --- bajar ---
    def empieza(self):
        """Desde el nodo HJCU, buscando su página HJTA"""
        e = self.e
        for n, v in [('TE', e.HJTA), ('K', 0), ('UL', 0), ('MA', 0), ('FA', 1),
                     ('VU', 1), ('CI', 0), ('VE', 0)] + [
                         ('R%d' % k, e.HJCU) for k in range(len(HEREDA))]:
            e.pon('HJ' + n, v)

    def prepara(self):
        """Una vez por página.  La zona es de varios: puede haber quedado algo"""
        e = self.e
        e.pon('HJMX', 0)
        e.pon('HJLP', 0)
        e.pon('HJI', 0)
        e.mientras(e.HJI < self.objetos, lambda: (
            e.si(e.lee(e.HJI + self.NOD), lambda: e.escribe(
                e.HJI + self.NOD, 0)), e.pon('HJI', e.HJI + 1)))

    def baja(self):
        """Hasta acabar (HJPI = 0) o necesitar el objeto HJN (HJPI = 1)"""
        e = self.e
        pon, lee = e.pon, e.lee
        pon('HJPI', 0)
        pon('HJSI', 1)

        def para():
            pon('HJSI', 0)

        def pide(n):
            pon('HJN', n)
            pon('HJPI', 1)
            para()

        def deja():                 # este nodo, entero, al camino normal
            pon('HJTA', e.HJTE)
            para()

        def sale():                 # se deja HJCU por su hijo HJQ
            pon('HJX', lee(e.HJP + self.LIS + 3))
            e.si(e.HJX, lambda: [
                e.si(e.HJX // (1 << k) % 2,
                     lambda k=k: pon('HJR%d' % k, e.HJCU))
                for k in range(len(HEREDA))])
            pon('HJUL', e.HJCU)
            pon('HJCU', e.HJQ)
            pon('HJTE', e.HJTA)
            pon('HJK', 0)
            pon('HJVE', 0)

        def siguiente():
            pon('HJK', e.HJK + 1)

        def desciende():
            sale()
            # Brent, como en ciclo_paso
            e.si(igual(e.HJCU, e.HJMA), lambda: (pon('HJCI', 1), para()))
            pon('HJFA', e.HJFA - 1)
            e.si(igual(e.HJFA, 0), lambda: (
                pon('HJMA', e.HJCU), pon('HJVU', e.HJVU * 2),
                pon('HJFA', e.HJVU)))
            e.si(1 - igual(lee(e.HJV + self.LIS - 3 + 1), e.HJUL), para)

        def lista():
            pon('HJC', lee(e.HJV + self.LIS - 3))

            def con_cuenta():
                pon('HJC', e.HJC - 1)
                e.si(e.HJC < e.HJTA, lambda: (
                    pon('HJTA', e.HJTA - e.HJC), siguiente()), desciende)
            e.si(igual(e.HJQ, e.HJCU), siguiente,
                 lambda: e.si(ex(0) < e.HJC, con_cuenta, desciende))

        def pagina():
            e.si(igual(e.HJTA, 1), lambda: (sale(), para()), lambda: (
                pon('HJTA', e.HJTA - 1), siguiente()))

        def hijo():
            pon('HJQ', lee(e.HJP + e.HJK + self.LIS + FICHA))
            pon('HJV', lee(e.HJQ + self.NOD))
            e.si(ex(2) < e.HJV, lista, lambda: e.si(
                igual(e.HJV, 2), pagina, lambda: e.si(
                    e.HJV, deja, lambda: pide(e.HJQ))))

        def nodo():                 # se acaba de llegar a HJCU
            pon('HJV', lee(e.HJCU + self.NOD))

            def es_lista():
                pon('HJP', e.HJV - 3)
                pon('HJVE', 1)
            e.si(ex(2) < e.HJV, es_lista, lambda: e.si(
                e.HJV, para, lambda: pide(e.HJCU)))

        def paso():
            e.si(e.HJVE, lambda: e.si(
                e.HJK < lee(e.HJP + self.LIS + 2), hijo, deja), nodo)
        e.mientras(e.HJSI, paso)

    def marca(self):
        """El objeto HJN, si sigue sin verse, al camino normal"""
        e = self.e
        self._mayor(e.HJN)
        e.si(igual(e.lee(e.HJN + self.NOD), 0),
             lambda: e.escribe(e.HJN + self.NOD, 1))

    def _mayor(self, n):
        e = self.e
        e.si(e.HJMX < n, lambda: e.pon('HJMX', n))

    # --- lo que valen los hijos por los que se pasa de largo ---
    def sabe(self):
        """HJX = lo apuntado del objeto HJN, 0 si nada"""
        e = self.e
        e.pon('HJQ', e.lee(e.HJN % HERMANAS + self.hermanas))
        e.pon('HJX', e.HJQ // (1 << 32) * igual(e.HJQ % (1 << 32), e.HJN))

    def aprende(self):
        e = self.e
        e.pon('HJQ', e.HJN % HERMANAS + self.hermanas)
        e.si(e.HJX < 1 << 31, lambda: e.escribe(e.HJQ, e.HJX * (1 << 32) + e.HJN))

    def limpia(self):
        e = self.e
        e.pon('HJI', 0)
        e.mientras(e.HJI <= e.HJMX, lambda: (
            e.escribe(e.HJI + self.NOD, 0), e.pon('HJI', e.HJI + 1)))
        e.pon('HJI', 0)
        e.mientras(e.HJI < e.HJLP, lambda: (
            e.escribe(e.HJI + self.LIS, 0), e.pon('HJI', e.HJI + 1)))

    # --- apuntar ---
    def apunta(self):
        """Los objetos del flujo HJNS, que tiene HJCN y está descomprimido: los
        datos empiezan en HJCF y acaban en HJCL"""
        e = self.e
        pon, lee = e.pon, e.lee
        pon('HJI', 0)

        def objeto():
            pon('HJN', lee(e.HJI + self.numeros))
            pon('HJOK', 0)
            e.si(e.HJN < self.objetos, lambda: pon('HJOK', igual(
                lee(e.HJN + self.valor), e.HJNS) * igual(
                lee(e.HJN + self.tipo) % self.nuevo, e.HJI + 3)
                * igual(lee(e.HJN + self.NOD), 0)))
            e.si(e.HJOK, uno)
            pon('HJI', e.HJI + 1)

        def uno():
            pon('HJJ', lee(e.HJI + self.sitios) + e.HJCF)
            pon('HJFI', e.HJCL)
            e.si(e.HJI + 1 < e.HJCN, lambda: pon(
                'HJFI', lee(e.HJI + self.sitios + 1) + e.HJCF))
            e.si(e.HJCL < e.HJFI, lambda: pon('HJFI', e.HJCL))
            for n in ('D', 'VA', 'KC', 'KK', 'NK', 'MK', 'NN', 'NC', 'NP',
                      'TY', 'MAL'):
                pon('HJ' + n, 0)
            pon('HJNE', 0)
            pon('HJMAL', e.HJLP > self.tope)
            pon('HJSI', 1 - e.HJMAL)
            e.mientras(e.HJSI, self._ficha)
            self._mayor(e.HJN)
            # 1 si no se entiende o no es ni una cosa ni la otra
            pon('HJX', 1)

            def bien():
                e.si(e.HJKK, lista, lambda: e.si(
                    igual(e.HJTY, _clave(b'Pages')), lambda: None,
                    lambda: pon('HJX', 2)))

            def lista():
                pon('HJX', e.HJLP + 3)
                for k, v in enumerate((e.HJNC, e.HJNP, e.HJNK, e.HJNE)):
                    e.escribe(e.HJLP + self.LIS + k, v)
                pon('HJLP', e.HJLP + e.HJNK + FICHA)
            e.si(e.HJMAL, lambda: None, bien)
            e.escribe(e.HJN + self.NOD, e.HJX)
        e.mientras(e.HJI < e.HJCN, objeto)

    def _lee_letra(self):
        """HJA: la letra de HJJ, o 0 si se acaba el objeto"""
        e = self.e
        e.pon('HJA', 0)
        e.si(e.HJJ < e.HJFI, lambda: e.pon('HJA', e.lee(e.HJJ + self.texto)))

    def _palabra(self):
        """HJH, HJL: lo que hay hasta un blanco o un delimitador.  HJNN: su
        valor si son cifras, y HJOK si lo son"""
        e = self.e
        pon = e.pon
        for n in ('H', 'L', 'NN'):
            pon('HJ' + n, 0)
        pon('HJOK', 1)
        pon('HJX', 1)

        def letra():
            pon('HJL', e.HJL + 1)
            e.si(e.HJL < 10, lambda: pon('HJH', e.HJH * 128 + e.HJA),
                 lambda: pon('HJH', 1))
            e.si((ex(47) < e.HJA) * (e.HJA < 58) * (e.HJL < 16),
                 lambda: pon('HJNN', e.HJNN * 10 + e.HJA - 48),
                 lambda: pon('HJOK', 0))
            e.si(igual(e.HJA, 35) + (ex(127) < e.HJA),
                 lambda: pon('HJMAL', 1))
            pon('HJJ', e.HJJ + 1)
            mira()

        def mira():
            self._lee_letra()
            # ( ) / < > [ ] { } % y los blancos
            pon('HJX', ex(32) < e.HJA)
            e.si(e.HJX * (e.HJA < 48), lambda: pon('HJX', 1 - (
                igual(e.HJA, 47) + igual(e.HJA, 40) + igual(e.HJA, 41)
                + igual(e.HJA, 37))))
            e.si(ex(59) < e.HJA, lambda: pon('HJX', 1 - (
                igual(e.HJA, 60) + igual(e.HJA, 62) + igual(e.HJA, 91)
                + igual(e.HJA, 93) + igual(e.HJA, 123) + igual(e.HJA, 125))))
        mira()
        e.mientras(e.HJX, letra)

    def _ficha(self):
        """Un trozo del objeto.  HJD: profundidad; HJVA: falta el valor de la
        clave HJKC; HJB: cuántos trozos lleva ese valor"""
        e = self.e
        pon = e.pon

        def mal():
            pon('HJMAL', 1)

        def avanza(n=1):
            pon('HJJ', e.HJJ + n)

        def valor():                # empieza un valor
            pon('HJVA', 0)

        def nombre():
            avanza()
            self._palabra()

            def clave():
                pon('HJKC', 0)
                for k, s in enumerate((b'Type', b'Kids', b'Count', b'Parent')):
                    e.si(igual(e.HJH, _clave(s)), lambda k=k: pon('HJKC', k + 1))
                # repetida: que decida el camino normal
                e.si(igual(e.HJKC, 2), lambda: (
                    e.si(e.HJKK, mal), pon('HJKK', 1)))
                e.si(igual(e.HJKC, 3), lambda: e.si(e.HJNC, mal))
                e.si(igual(e.HJKC, 1), lambda: e.si(e.HJTY, mal))
                for k, s in enumerate(HEREDA):
                    e.si(igual(e.HJH, _clave(s)) * (
                        1 - e.HJNE // (1 << k) % 2),
                         lambda k=k: pon('HJNE', e.HJNE + (1 << k)))
                pon('HJVA', 1)
                pon('HJB', 0)

            def dato():
                valor()

                def tipo():
                    pon('HJTY', e.HJH)
                    # de otra cosa: no hace falta leer más
                    e.si(igual(e.HJH, _clave(b'Page'))
                         + igual(e.HJH, _clave(b'Pages')), lambda: None, mal)
                e.si(igual(e.HJKC, 1), tipo, lambda: e.si(e.HJKC, mal))
            e.si(igual(e.HJD, 1), lambda: e.si(e.HJVA, dato, clave),
                 lambda: e.si(igual(e.HJKC, 2), mal))

        def suelta():               # número, R, true...
            self._palabra()
            e.si(igual(e.HJL, 0), mal)

            def arriba():
                valor()
                pon('HJB', e.HJB + 1)
                e.si(igual(e.HJKC, 3), lambda: e.si(
                    igual(e.HJB, 1) * e.HJOK, lambda: pon('HJNC', e.HJNN + 1),
                    mal))
                e.si(igual(e.HJKC, 4) * igual(e.HJB, 1), lambda: e.si(
                    e.HJOK, lambda: pon('HJNP', e.HJNN), mal))
                e.si(igual(e.HJKC, 2) + igual(e.HJKC, 1), mal)

            def en_lista():         # n g R
                def numero():
                    e.si(igual(e.HJMK, 0), lambda: pon('HJQ', e.HJNN))
                    pon('HJMK', e.HJMK + 1)

                def erre():
                    e.si(igual(e.HJH, 82) * igual(e.HJMK, 2)
                         * (e.HJNK < MAX_HIJOS) * (e.HJQ < self.objetos),
                         lambda: (e.escribe(
                             e.HJLP + e.HJNK + self.LIS + FICHA, e.HJQ),
                             pon('HJNK', e.HJNK + 1), pon('HJMK', 0)), mal)
                e.si(e.HJOK, numero, erre)
            e.si(igual(e.HJD, 1), arriba, lambda: e.si(
                igual(e.HJKC, 2), en_lista))

        def doble(ch, cuerpo):
            """cuerpo() si la siguiente es la misma; si no, mal"""
            avanza()
            self._lee_letra()
            e.si(igual(e.HJA, ch), lambda: (avanza(), cuerpo()), mal)

        def abre():
            e.si(igual(e.HJD, 1), lambda: (valor(), e.si(e.HJKC, mal)))
            e.si(ex(1) < e.HJD, lambda: e.si(igual(e.HJKC, 2), mal))
            pon('HJD', e.HJD + 1)

        def cierra():
            e.si(ex(0) < e.HJD, lambda: pon('HJD', e.HJD - 1), mal)
            e.si(igual(e.HJD, 0), lambda: pon('HJSI', 0))

        def lista():
            avanza()
            e.si(igual(e.HJD, 0), mal)
            e.si(igual(e.HJD, 1), lambda: (valor(), e.si(
                e.HJKC * (1 - igual(e.HJKC, 2)), mal)), lambda: e.si(
                igual(e.HJKC, 2), mal))
            pon('HJD', e.HJD + 1)

        def fin_lista():
            avanza()
            # las listas solo acaban dentro del diccionario
            e.si(ex(1) < e.HJD, lambda: pon('HJD', e.HJD - 1), mal)
            e.si(e.HJMK, mal)
            # detrás de /Kids [...] viene otra clave
            e.si(igual(e.HJD, 1), lambda: pon('HJKC', 0))

        def raro():
            casos = ((60, lambda: doble(60, abre)), (62, lambda: doble(62, cierra)),
                     (91, lista), (93, fin_lista))
            pon('HJX', 0)
            pon('HJC', e.HJA)
            for ch, cuerpo in casos:
                e.si(igual(e.HJC, ch), lambda cuerpo=cuerpo: (
                    pon('HJC', 0), cuerpo()))
            # paréntesis, comentario, llaves o el final
            e.si(e.HJC, lambda: e.si(
                igual(e.HJC, 40) + igual(e.HJC, 41) + igual(e.HJC, 37)
                + igual(e.HJC, 123) + igual(e.HJC, 125), mal, suelta))

        def algo():
            e.si(igual(e.HJA, 47), nombre, raro)
            e.si(igual(e.HJD, 0), lambda: pon('HJSI', 0))
            e.si(e.HJMAL, lambda: pon('HJSI', 0))

        self._lee_letra()
        e.si(e.HJJ < e.HJFI, lambda: e.si(e.HJA < 33, avanza, algo),
             lambda: (mal(), pon('HJSI', 0)))
