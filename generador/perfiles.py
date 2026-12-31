"""Perfiles ICC de RGB hechos con tres curvas y una matriz, leídos del PDF.

Del perfil salen tres tablas de 256 (octeto -> luz, 1/2^16), la matriz de ahí a
sRGB lineal y, común a todos, la vuelta a octeto (GA).  El que se queda a un par
de tonos de sRGB no se apunta y sigue por donde siempre.
  sitio    3 * 256 de luz y 9 de la matriz, por filas
Los demás perfiles (con tablas, de gris o de tintas) van por su /N.
"""
from fractions import Fraction

from puro import ex, igual

UNO = 1 << 32
CRUDO = 8192                # celdas para el perfil sin mirar, a ocho octetos
MATRIZ = 768
SITIO = MATRIZ + 9
VUELTA = 4096               # pasos de luz de GA
TAGS = (b'rXYZ', b'gXYZ', b'bXYZ', b'rTRC', b'gTRC', b'bTRC')
NOMBRES = ['FI' + s for s in ('R', 'N', 'P', 'S', 'E', 'M', 'Q', 'T', 'K', 'U', 'V',
                              'J', 'H', 'CO', 'CN', 'CG', 'CA', 'CB', 'CS', 'CD',
                              'CL', 'CF', 'X', 'Y', 'Z', 'OK', 'D')
           ] + ['FIO%d' % i for i in range(6)]
# XYZ D50 a sRGB lineal
D50 = ((3.1338561, -1.6168667, -.4906146), (-.9787684, 1.9161415, .0334540),
       (.0719453, -.2289914, 1.4052427))
MUESTRAS = (32, 128, 224)
TONOS = 2.5                 # lo que se perdona al comparar con sRGB


def _luz(v):
    v /= 255
    return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4


def _con_signo(v, uno):
    return round(v * uno) % (1 << 64)


class Perfiles:
    # --- lo que pide y lo que llega ---
    def perfil(self):
        """El de la etapa FPA, cuyo diccionario ya se ha leído"""
        e = self.e
        e.pon('FIE', e.FPA)
        e.pon('FENO', e.lee(e.lee(e.FIE + 1) + 1))

        def de_rgb():
            e.pon('FIP', e.lee(self._k('datos')))
            e.pon('FIS', 0)
            e.pon('FEI', 0)
            e.mientras(e.FEI < e.FNDN, lambda: (
                e.si(igual(e.lee(self._dir(self.DI, e.FEI * 2)), e.FIP),
                     lambda: e.pon('FIS', e.lee(self._dir(self.DI + 1, e.FEI * 2)))),
                e.pon('FEI', e.FEI + 1)))
            e.si(e.FIS, self._aplica_perfil, pide)

        def pide():
            # las tablas, donde los colores aunque sea de un sombreado
            e.pon('FIM', e.FNAL)
            e.pon('FIR', e.FNAL + SITIO)
            e.si(e.FSVA, lambda: (e.pon('FIM', e.FSVA), e.pon('FIR', e.FNAL)))
            e.pon('FIN', 0)
            e.si((e.FNDN < self.MAX_DIR) * (e.FIR + CRUDO < e.FNFI)
                 * (e.FIM + SITIO < self.fin), lambda: (
                e.pon('FLTAB', 2), e.pon('FLPOS', e.FIP), e.pon('FLPI', 3)))
        e.si(e.FENO, lambda: e.si(self._num('N'), lambda: e.si(
            igual(self._val('N'), 3 * UNO), de_rgb)))

    def _aplica_perfil(self):
        e = self.e
        e.si(ex(1) < e.FIS, lambda: (e.escribe(e.FIE, self.CALRGB),
                                     e.escribe(e.FIE + 4, e.FIS)))

    def octeto_perfil(self):
        e = self.e

        def cabe():
            e.pon('FIQ', e.FIR + e.FIN // 8)
            e.pon('FIT', e.FIN % 8)
            e.si(e.FIT, lambda: e.escribe(e.FIQ, e.lee(e.FIQ) + e.FNBY
                                          * self._potencia256(e.FIT)),
                 lambda: e.escribe(e.FIQ, e.FNBY))
            e.pon('FIN', e.FIN + 1)
        e.si(e.FIN < 8 * CRUDO, cabe)

    def _numero_be(self, d, donde, n):
        """d = los n octetos que empiezan en `donde`"""
        e = self.e
        e.pon('FIQ', donde)
        e.pon(d, 0)
        for _ in range(n):
            e.pon(d, getattr(e, d) * 256 + e.lee(e.FIR + e.FIQ // 8)
                  // self._potencia256(e.FIQ % 8) % 256)
            e.pon('FIQ', e.FIQ + 1)

    def cierra_perfil(self):
        """Ya está entero: a las tablas, si hace falta"""
        e = self.e
        e.pon('FIS', 1)
        e.pon('FIOK', 0)
        for i in range(6):
            e.pon('FIO%d' % i, 0)

        def cabecera():
            self._numero_be('FIU', ex(16), 4)
            self._numero_be('FIV', ex(20), 4)
            e.pon('FIOK', igual(e.FIU, int.from_bytes(b'RGB ', 'big'))
                  * igual(e.FIV, int.from_bytes(b'XYZ ', 'big')))

        def indice():
            self._numero_be('FIK', ex(128), 4)
            e.si(ex(100) < e.FIK, lambda: e.pon('FIK', 100))
            e.pon('FIJ', 132)

            def uno():
                self._numero_be('FIU', e.FIJ, 4)
                self._numero_be('FIV', e.FIJ + 4, 4)
                for i, t in enumerate(TAGS):
                    e.si(igual(e.FIU, int.from_bytes(t, 'big'))
                         * (e.FIV + (20 if t[1:] == b'XYZ' else 14) <= e.FIN),
                         lambda i=i: e.pon('FIO%d' % i, e.FIV))
                e.pon('FIJ', e.FIJ + 12)
                e.pon('FIK', e.FIK - 1)
            e.mientras(e.FIK, uno)
            for i in range(6):
                e.si(igual(getattr(e, 'FIO%d' % i), 0),
                     lambda: e.pon('FIOK', 0))
        e.si(ex(132) < e.FIN, cabecera)
        e.si(e.FIOK, indice)

        def mira():
            self._matriz_perfil()
            self._distinto()
            e.si(e.FIOK, propio)

        def propio():
            self._curvas(None)
            self._vuelta()
            e.pon('FIS', e.FIM)
            e.si(e.FSVA, lambda: e.pon('FSVA', e.FIM + SITIO),
                 lambda: e.pon('FNAL', e.FIM + SITIO))
        e.si(e.FIOK, mira)
        e.escribe(self._dir(self.DI, e.FNDN * 2), e.FIP)
        e.escribe(self._dir(self.DI + 1, e.FNDN * 2), e.FIS)
        e.pon('FNDN', e.FNDN + 1)
        self._aplica_perfil()

    # --- cuentas ---
    def _matriz_perfil(self):
        e = self.e
        for i in range(3):
            for k, d in enumerate(('FIX', 'FIY', 'FIZ')):
                self._numero_be(d, getattr(e, 'FIO%d' % i) + (8 + 4 * k), 4)
                self._signo32(d)
            for c in range(3):
                s = sum((getattr(e, d) * _con_signo(D50[c][k], 1 << 16)
                         for k, d in enumerate(('FIX', 'FIY', 'FIZ'))), ex(0))
                # entre 2^16, con signo
                e.pon('FIU', s + (1 << 62))
                e.escribe(e.FIM + (MATRIZ + 3 * c + i),
                          e.FIU // (1 << 16) + ((1 << 64) - (1 << 46)))

    def _signo32(self, d):
        e = self.e
        e.si(ex((1 << 31) - 1) < getattr(e, d), lambda: e.pon(
            d, getattr(e, d) + ((1 << 64) - (1 << 32))))

    def _prepara_curva(self, o):
        """La que empieza en `o`: tabla de FICN números en FICO, o, con
        FICN = 0, (CA x + CB)^CG + CS, y CL x + CF por debajo de CD"""
        e = self.e
        self._numero_be('FIU', o, 4)
        for n, v in (('CN', 0), ('CG', UNO), ('CA', UNO), ('CB', 0), ('CS', 0),
                     ('CD', 0), ('CL', 0), ('CF', 0)):
            e.pon('FI' + n, v)
        e.pon('FICO', o + 12)

        def tabla():
            self._numero_be('FICN', o + 8, 4)

            def potencia():
                self._numero_be('FICG', o + 12, 2)
                e.pon('FICG', e.FICG * (UNO >> 8))
                e.pon('FICN', 0)
            e.si(igual(e.FICN, 1), potencia)
            # la que se sale del perfil no vale
            e.si(e.FIN < e.FICO + e.FICN * 2, lambda: e.pon('FIOK', 0))

        def formula():
            self._numero_be('FIT', o + 8, 2)

            def lee(k, d):
                self._numero_be(d, o + (12 + 4 * k), 4)
                self._signo32(d)
                e.pon(d, getattr(e, d) * (UNO >> 16))
            lee(0, 'FICG')
            e.si(e.FIT, lambda: (lee(1, 'FICA'), lee(2, 'FICB')))
            e.si(igual(e.FIT, 2), lambda: lee(3, 'FICS'))
            e.si(ex(2) < e.FIT, lambda: (lee(3, 'FICL'), lee(4, 'FICD')))
            e.si(igual(e.FIT, 4), lambda: (lee(5, 'FICS'), lee(6, 'FICF')))
            e.si(ex(4) < e.FIT, lambda: e.pon('FIOK', 0))
        e.si(igual(e.FIU, int.from_bytes(b'curv', 'big')), tabla,
             lambda: e.si(igual(e.FIU, int.from_bytes(b'para', 'big')),
                          formula, lambda: e.pon('FIOK', 0)))

    def _punto(self):
        """FIV = la curva en FIH, de 0 a 255, en 1/2^16"""
        e = self.e

        def tabla():
            e.pon('FIT', e.FIH * (e.FICN - 1))
            e.pon('FIU', e.FICO + e.FIT // 255 * 2)
            self._numero_be('FIX', e.FIU, 2)
            # el último no tiene siguiente
            e.pon('FIY', e.FIX)
            e.si(e.FIT % 255, lambda: self._numero_be('FIY', e.FIU + 2, 2))
            e.pon('FIV', (e.FIX * (ex(255) - e.FIT % 255) + e.FIY * (e.FIT % 255)
                          + 127) // 255)
            e.pon('FIV', e.FIV + e.FIV // (1 << 15))

        def formula():
            e.pon('FIX', e.FIH * UNO // 255)
            e.pon('FEX', e.FIX)

            def recta():
                e.pon('FEY', e.FICL)
                self._mul()
                e.pon('FEX', e.FEX + e.FICF)

            def curva():
                e.pon('FEY', e.FICA)
                self._mul()
                e.pon('FEX', e.FEX + e.FICB)
                e.si(self._es_neg(e.FEX), lambda: e.pon('FEX', 0))
                e.pon('FEY', e.FICG)
                self._potencia()
                e.pon('FEX', e.FEX + e.FICS)
            e.si(self._menor(e.FIX, e.FICD), recta, curva)
            self._acota('FEX', 0, UNO)
            e.pon('FIV', (e.FEX + (1 << 15)) // (1 << 16))
        e.si(e.FICN, tabla, formula)

    def _curvas(self, muestras):
        """Las tres tablas; solo en `muestras`, si las hay"""
        e = self.e
        for i in range(3):
            o = getattr(e, 'FIO%d' % (3 + i))

            def calcula(i=i, o=o):
                self._prepara_curva(o)

                def pon(h):
                    e.pon('FIH', h)
                    self._punto()
                    e.escribe(e.FIM + (256 * i) + e.FIH, e.FIV)
                if muestras:
                    e.si(e.FIOK, lambda: [pon(h) for h in muestras])
                else:
                    e.pon('FIJ', 0)
                    e.mientras(e.FIJ < 256, lambda: (
                        pon(e.FIJ), e.pon('FIJ', e.FIJ + 1)))

            def copia(i=i):
                e.pon('FIJ', 0)
                e.mientras(e.FIJ < 256, lambda: (
                    e.escribe(e.FIM + (256 * i) + e.FIJ,
                              e.lee(e.FIM + (256 * i - 256) + e.FIJ)),
                    e.pon('FIJ', e.FIJ + 1)))
            if i and not muestras:
                e.si(igual(o, getattr(e, 'FIO%d' % (2 + i))), copia, calcula)
            else:
                calcula()

    def _distinto(self):
        """FIOK = algún color de prueba se va más de TONOS de sRGB"""
        e = self.e
        self._curvas(MUESTRAS)

        def prueba():
            e.pon('FID', 0)
            e.pon('FIJ', 0)

            def color():
                cifras = (e.FIJ % 3, e.FIJ // 3 % 3, e.FIJ // 9)
                for c, d in zip(cifras, ('FIX', 'FIY', 'FIZ')):
                    e.pon(d, c * (MUESTRAS[1] - MUESTRAS[0]) + MUESTRAS[0])
                for c, d in enumerate(('FIX', 'FIY', 'FIZ')):
                    self._fila_perfil('FIU', e.FIM, c, ('FIX', 'FIY', 'FIZ'))
                    for h in MUESTRAS:
                        quiere = round(_luz(h) * UNO)
                        margen = round((_luz(h + TONOS) - _luz(h - TONOS)) / 2 * UNO)
                        e.si(igual(getattr(e, d), h)
                             * (ex(2 * margen) < e.FIU + (margen - quiere) % (1 << 64)),
                             lambda: e.pon('FID', 1))
                e.pon('FIJ', e.FIJ + 1)
            e.mientras((e.FIJ < 27) * igual(e.FID, 0), color)
            e.pon('FIOK', e.FID)
        assert MUESTRAS[2] - MUESTRAS[1] == MUESTRAS[1] - MUESTRAS[0]
        e.si(e.FIOK, prueba)

    def _fila_perfil(self, d, sitio, c, de):
        """d = la fila c de la matriz por la luz de los octetos `de`"""
        e = self.e
        e.pon(d, 0)
        for i, n in enumerate(de):
            e.pon(d, getattr(e, d) + e.lee(sitio + 256 * i + getattr(e, n))
                  * e.lee(sitio + (MATRIZ + 3 * c + i)))

    def _vuelta(self):
        """GA, si no está hecha"""
        e = self.e

        def haz():
            e.pon('FIJ', 0)
            e.pon('FIH', 0)

            def tono():
                # la luz que separa este tono del siguiente
                e.pon('FEX', (e.FIH * 2 + 1) * UNO // 510)

                def curva():
                    e.pon('FEX', (e.FEX + round(Fraction(55, 1000) * UNO))
                          * 1000 // 1055)
                    e.pon('FEY', round(Fraction(24, 10) * UNO))
                    self._potencia()
                e.si(ex(round(Fraction('0.04045') * UNO)) < e.FEX, curva,
                     lambda: e.pon('FEX', e.FEX * 100 // 1292))
                e.pon('FIU', e.FEX * VUELTA // UNO + 1)
                e.si(igual(e.FIH, 255) + (ex(VUELTA) < e.FIU),
                     lambda: e.pon('FIU', VUELTA + 1))
                e.mientras(e.FIJ < e.FIU, lambda: (
                    e.escribe(self._dir(self.GA, e.FIJ), e.FIH),
                    e.pon('FIJ', e.FIJ + 1)))
                e.pon('FIH', e.FIH + 1)
            e.mientras(e.FIH < 256, tono)
        e.si(igual(e.lee(self._dir(self.GA + VUELTA)), 0), haz)

    # --- uso ---
    def _de_perfil(self):
        """Las entradas, por el perfil de la etapa FNET"""
        e = self.e
        e.pon('FIS', e.lee(e.FNET + 4))
        for i, d in enumerate(('FIX', 'FIY', 'FIZ')):
            self._a_byte(d, e.lee(self._dir(self.VE + i)))
        aplica(e, e.FIS, ex(self.B + self.GA), ('FIX', 'FIY', 'FIZ'),
               ('FKR', 'FKG', 'FKB'), ('FKR', 'FKG', 'FKB'))

    def imagen_perfil(self):
        """FNVAL = el perfil del espacio FNESP, o 0; FNOK = es el de la base de
        un Indexed"""
        e = self.e
        e.pon('FNVAL', 0)
        e.pon('FNET', e.FNESP)
        e.pon('FNOK', igual(e.lee(e.FNET), self.INDEXADO))
        e.si(e.FNOK, lambda: e.pon('FNET', e.FNET + self.ETAPA))
        e.si(igual(e.lee(e.FNET), self.CALRGB),
             lambda: e.pon('FNVAL', e.lee(e.FNET + 4)))
        e.si(igual(e.FNVAL, 0), lambda: e.pon('FNOK', 0))


def aplica(e, sitio, vuelta, de, a, t):
    """a = los octetos `de` por el perfil de `sitio`; `a` puede ser `de` si las
    tres celdas t son otras"""
    for c, d in enumerate(t):
        v = ex(0)
        for i, n in enumerate(de):
            v = v + (e.lee(sitio + 256 * i + getattr(e, n))
                     * e.lee(sitio + (MATRIZ + 3 * c + i)))
        e.pon(d, v)
    for n, d in zip(t, a):
        # negativo o de más
        e.si(ex((1 << 63) - 1) < getattr(e, n), lambda n=n: e.pon(n, 0))
        e.pon(n, (getattr(e, n) + (1 << 19)) // (1 << 20))
        e.si(ex(VUELTA) < getattr(e, n), lambda n=n: e.pon(n, VUELTA))
        e.pon(d, e.lee(vuelta + getattr(e, n)))
