"""Contornos de letra ya hechos, para no releer la fuente en cada una.

Una letra repetida con la misma fuente y la misma matriz da los mismos tramos,
corridos un número entero de 1/256 de píxel.  Se guardan vistos desde el origen,
tras las curvas, y cada vez se copian donde toca.  Se construyen igual estén o
no guardados, así que el dibujo no depende de lo que hubiera.

Con cada una va si se ve: la que en total tapa menos de 1/512 de píxel no puede
cambiar ningún color, por muchas veces que se pinte.

Las de cuerpo diminuto sí, si son muchas: las junta polvo.py.  A esas se les mide el
área con la matriz 256 veces más fina (LETZ), y va también con ellas.
"""
from hojas import HERMANAS
from puro import ex, igual

ENTRADAS = 1 << 13
CAMPOS = 9              # GID y fuente, objeto y UPM, matriz x4, sitio,
                        # tramos * 2 + no se ve, y área si es diminuta
RESERVA = 1 << 20       # dos celdas por tramo
PRIMO = 0x9E3779B97F4A7C15
DE_LETRAS = ['LETZ', 'LETU', 'LETE', 'LETG', 'LETF', 'LETO', 'LETH', 'LETI', 'LETK', 'LETN', 'LETL', 'LETHAY',
             'LETC', 'LETQ', 'LETV', 'LETW',
             'LETS', 'LETNO', 'LETA', 'LETT', 'LETX0', 'LETX1', 'LETY0', 'LETY1']
LADO = 1 << 30


class Letras:
    def _zonas_letras(self):
        self.LTAB = self.FIN
        self.LTB = self.LTAB + ENTRADAS * CAMPOS
        self.HER = self.LTB + RESERVA           # la usa hojas.py
        self.FIN = self.HER + HERMANAS

    def _clave_de_letra(self):
        e = self.e
        return [(e.LETE * (1 << 16) + e.LETG) * (1 << 32) + e.LETF + 1, (e.LETO * 2 + e.LETZ) * (1 << 24) + e.UPM] + [
            getattr(e, 'T%dM' % k) * 2 + getattr(e, 'T%dS' % k) for k in range(4)]

    def letra_busca(self):
        """LETHAY = la letra LETG de la fuente LETF, LETO ya está hecha.

        Si está, queda como camino, detrás del que hubiera a medias.  Si no,
        toca dar sus puntos a `contorno` y acabar con `letra_guarda`.

        LETE cambia al vaciar el búfer de programas: LETF ya es otra.

        Con LETS (solo se rellena), LETNO dice que no se vería: ni se copia.
        """
        e = self.e
        clave = self._clave_de_letra()
        e.pon('PVLA', 0)
        e.pon('LETH', 0)
        for v in clave:
            e.pon('LETH', (e.LETH + v) * PRIMO)
            e.pon('LETH', e.LETH // (1 << 29) + e.LETH)
        e.pon('LETI', (e.LETH // (1 << 40) % ENTRADAS) * CAMPOS + self.LTAB)
        e.pon('LETHAY', 0)
        e.pon('LETC', 1)

        def mira():
            e.pon('LETC', 0 < e.lee(e.LETI))

            def esta():
                e.pon('LETHAY', 1)
                for k, v in enumerate(clave):
                    e.si(e.LETHAY, lambda k=k, v=v: (
                        e.pon('LETV', v),
                        e.pon('LETHAY', igual(e.lee(e.LETI + k), e.LETV))))
                e.pon('LETC', 1 - e.LETHAY)

                def otra():
                    e.pon('LETI', e.LETI + CAMPOS)
                    e.si(ex(self.LTB) <= e.LETI, lambda: e.pon('LETI', self.LTAB))
                e.si(e.LETC, otra)
            e.si(e.LETC, esta)
        e.mientras(e.LETC, mira)

        def saca():
            self._aparta()
            e.pon('PVLA', e.lee(e.LETI + 8))
            e.pon('LETK', e.lee(e.LETI + 6) + self.LTB)
            e.pon('LETQ', e.lee(e.LETI + 7) // 2 * 2 + e.LETK)

            def tramo():
                e.pon('LETV', e.lee(e.LETK))
                e.pon('LETW', e.lee(e.LETK + 1))
                e.pon('X0', e.LETV % LADO)
                e.pon('Y0', e.LETV // LADO)
                e.pon('X1', e.LETW % LADO)
                e.pon('Y1', e.LETW // LADO % LADO)
                e.pon('FL', e.LETW // (LADO * LADO))
                self._corre_letra()
                self._guarda_camino(e.FL)
                e.pon('LETK', e.LETK + 2)
            e.mientras(e.LETK < e.LETQ, tramo)
            self._acaba_letra()
        e.pon('LETNO', 0)
        e.si(e.LETHAY * e.LETS, lambda: e.pon('LETNO', e.lee(e.LETI + 7) % 2))
        e.si(e.LETHAY * (1 - e.LETNO), saca)

    def _corre_letra(self):
        """Lleva X0, Y0, X1 e Y1 a su sitio, T4 y T5"""
        e = self.e
        lejos = self._tope()
        for c, k in (('X', 4), ('Y', 5)):
            t, s = getattr(e, 'T%dM' % k), getattr(e, 'T%dS' % k)

            def menos(c=c, t=t):
                for n in (c + '0', c + '1'):
                    v = getattr(e, n)
                    e.si(v < t + (self.B - lejos), lambda: e.pon(n, self.B - lejos),
                         lambda: e.pon(n, v - t))

            def mas(c=c, t=t):
                for n in (c + '0', c + '1'):
                    self._min(n, getattr(e, n) + t, ex(self.B + lejos))
            e.si(s, menos, mas)

    def _acaba_letra(self):
        e = self.e
        for n in ('CUX', 'CUY', 'SUX', 'SUY'):
            e.pon(n, self.B)
        e.pon('INICIO', e.NS)
        e.pon('NULO', 0)
        e.pon('MOVIDO', 0)

    def letra_guarda(self):
        # sin puntos no hay letra: el camino sería el de fuera
        self.e.si(self.e.APART, self._letra_guarda)

    def _letra_guarda(self):
        """El camino es la letra que buscó `letra_busca`, vista desde el origen:
        la apunta y la lleva a su sitio."""
        e = self.e

        def cabe():
            def vacia():
                e.pon('LETI', self.LTB)
                e.mientras(ex(self.LTAB) < e.LETI, lambda: (
                    e.pon('LETI', e.LETI - CAMPOS), e.escribe(e.LETI, 0)))
                e.pon('LETN', 0)
                e.pon('LETL', 0)
                e.pon('LETI', (e.LETH // (1 << 40) % ENTRADAS) * CAMPOS + self.LTAB)
            e.si((ex(RESERVA) < e.NS * 2 + e.LETL)
                 + (ex(ENTRADAS * 3 // 4) < e.LETN), vacia)
            self._mira_si_se_ve()
            e.pon('PVLA', e.LETU * e.LETZ)
            for k, v in enumerate(self._clave_de_letra() + [e.LETL, e.NS * 2 + e.LETNO, e.PVLA]):
                e.escribe(e.LETI + k, v)
            e.pon('LETN', e.LETN + 1)
        e.pon('LETHAY', (e.NS < RESERVA // 64) * (0 < e.NS))
        e.si(e.LETHAY, cabe)
        e.pon('IS', 0)
        e.pon('BASE', e.ORI)

        def encoge():
            for n in ('X0', 'Y0', 'X1', 'Y1'):
                e.pon(n, (getattr(e, n) - (self.B - (1 << 26) - 128)) // 256
                      + (self.B - (1 << 18)))

        def tramo():
            self._carga(e.IS)
            e.si(e.LETZ, encoge)

            def apunta():
                e.pon('LETK', e.LETL + self.LTB)
                e.escribe(e.LETK, e.Y0 * LADO + e.X0)
                e.escribe(e.LETK + 1, (e.FL * LADO + e.Y1) * LADO + e.X1)
                e.pon('LETL', e.LETL + 2)
            e.si(e.LETHAY, apunta)
            self._corre_letra()
            e.pon('LETQ', e.IS * 5 + e.ORI)
            for k, n in enumerate(('X0', 'Y0', 'X1', 'Y1')):
                e.escribe(e.LETQ + k, getattr(e, n))
            e.pon('IS', e.IS + 1)
        e.mientras(e.IS < e.NS, tramo)
        self._acaba_letra()
        e.pon('LETNO', 0)

    def _mira_si_se_ve(self):
        """LETNO = cabe en un cuarto de píxel y tapa menos de 1/512"""
        e = self.e
        for n in 'XY':
            e.pon('LET%s0' % n, 2 * self.B)
            e.pon('LET%s1' % n, 0)
        e.pon('LETT', 0)
        e.pon('LETU', 0)
        e.pon('LETA', 0)

        def suma():
            """El doble del área de cada subcamino, sin signo"""
            e.pon('LETU', e.LETU + e.LETA)
            e.si(ex((1 << 63) - 1) < e.LETA, lambda: e.pon('LETA', 0 - e.LETA))
            e.pon('LETT', e.LETT + e.LETA)
            e.pon('LETA', 0)
        e.pon('IS', 0)
        e.pon('BASE', e.ORI)

        def tramo():
            self._carga(e.IS)
            e.si(e.FL % 2, suma)
            e.pon('LETA', e.LETA + e.X0 * e.Y1 - e.X1 * e.Y0)
            for n in 'XY':
                self._min('LET%s0' % n, getattr(e, 'LET%s0' % n), getattr(e, n + '1'))
                self._max('LET%s1' % n, getattr(e, 'LET%s1' % n), getattr(e, n + '1'))
            e.pon('IS', e.IS + 1)
        e.mientras(e.IS < e.NS, tramo)
        suma()
        e.si(ex((1 << 63) - 1) < e.LETU, lambda: e.pon('LETU', 0 - e.LETU))
        e.pon('LETNO', (1 - e.LETZ) * (e.LETT < 256) * (e.LETX1 < e.LETX0 + 64)
              * (e.LETY1 < e.LETY0 + 64))
