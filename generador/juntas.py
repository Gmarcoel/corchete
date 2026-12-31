"""Aristas repetidas de un camino que no cabe en la lista.

Lo que deja una arista en el acumulador se suma, así que mil iguales son una por
mil.  Un camino de millones de aristas (ver `Pintor._vierte`) suele repetirlas: se
van juntando en una tabla por sus extremos y se suman cuando otra le quita el
sitio, o al acabar.
"""
from puro import ex, igual

PRIMO = 0x9E3779B97F4A7C15
CELDAS = ['JU' + n for n in ('PE', 'A', 'B', 'I', 'T', 'X', 'Y', 'F', 'Q')] + [
    'GFIN', 'GSI', 'GSB', 'GSN', 'GSJ']
ENTRADAS = 1 << 12
P32 = 1 << 32
SITIO_GUIONES = 100_000 # si los tramos no dejan sitio detrás
REPETIDO = 1 << 40      # peso de un tramo que ya cuenta otro igual


class Juntas:
    _con_peso = False       # se está emitiendo código que multiplica por JUPE

    def _zonas_juntas(self):
        self.JUN = self.FIN
        self.GUIS = self.JUN + 3 * ENTRADAS
        self.FIN = self.GUIS + SITIO_GUIONES

    def _junta(self):
        """La arista X0..Y1, a la tabla"""
        e = self.e
        e.pon('JUA', e.X0 * P32 + e.Y0)
        e.pon('JUB', e.X1 * P32 + e.Y1)
        e.pon('JUI', (e.JUA * PRIMO + e.JUB) * PRIMO)
        e.pon('JUI', e.JUI // (1 << 40) % ENTRADAS * 3 + self.JUN)
        e.pon('JUT', igual(e.lee(e.JUI + 1), e.JUA) * igual(e.lee(e.JUI + 2), e.JUB))

        def otra():
            self._suelta()
            e.escribe(e.JUI + 1, e.JUA)
            e.escribe(e.JUI + 2, e.JUB)
        e.si(1 - e.JUT, otra)
        e.escribe(e.JUI, e.lee(e.JUI) + 1)

    def _suelta(self):
        """Lo que haya en la entrada JUI pasa al acumulador"""
        e = self.e
        e.pon('JUPE', e.lee(e.JUI))
        e.escribe(e.JUI, 0)

        def carga():
            for k, n in ((1, '0'), (2, '1')):
                e.pon('JUT', e.lee(e.JUI + k))
                e.pon('X' + n, e.JUT // P32)
                e.pon('Y' + n, e.JUT % P32)

        def suma():
            self._con_peso = True
            carga()
            self.arista()
            e.si(e.VMU, lambda: (carga(), self._cruza()))
            self._con_peso = False
        e.si(e.JUPE, suma)

    def _sueltan_todas(self):
        e = self.e
        e.pon('JUI', self.JUN)
        e.mientras(e.JUI < self.JUN + 3 * ENTRADAS, lambda: (
            self._suelta(), e.pon('JUI', e.JUI + 3)))

    # --- lo mismo con el trazo ---
    # Lo que deja un tramo por en medio de su línea sale de él y del siguiente:
    # la marca del primero de los iguales lleva 8 por cada repetición, y la de
    # los demás, 8 por REPETIDO.  `_traza_lista` multiplica por eso.
    def _junta_trazos(self):
        """Busca los tramos repetidos entre los NT de la lista BASE"""
        e = self.e

        def una():
            self._carga(e.IS)
            for k, n in ((5, 'X'), (6, 'Y'), (7, 'A'), (8, 'B'), (9, 'F')):
                e.pon('JU' + n, e.lee(e.Q + k))
            e.pon('JUT', igual(e.FL, 0) * igual(e.JUF, 0)
                  * igual(e.JUX, e.X1) * igual(e.JUY, e.Y1))
            e.si(e.JUT, vale)
            e.pon('IS', e.IS + 1)

        def vale():
            e.pon('JUI', 0)
            for n in ('X0', 'Y0', 'X1', 'Y1', 'JUA', 'JUB'):
                e.pon('JUI', (e.JUI + getattr(e, n)) * PRIMO)
            e.pon('JUI', e.JUI // (1 << 40) % ENTRADAS * 3 + self.JUN)
            e.pon('JUQ', e.lee(e.JUI))          # 1 + el primero que cayó ahí
            e.pon('JUT', 0)

            def compara():
                e.pon('JUQ', (e.JUQ - 1) * 5 + e.BASE)
                e.pon('JUT', 1)
                for k, n in enumerate(('X0', 'Y0', 'X1', 'Y1')):
                    e.pon('JUT', e.JUT * igual(e.lee(e.JUQ + k), getattr(e, n)))
                for k, n in ((7, 'JUA'), (8, 'JUB')):
                    e.pon('JUT', e.JUT * igual(e.lee(e.JUQ + k), getattr(e, n)))
            e.si(e.JUQ, compara)
            e.si(e.JUT, lambda: (
                e.escribe(e.JUQ + 4, e.lee(e.JUQ + 4) + 8),
                e.escribe(e.Q + 4, 8 * REPETIDO)),
                 lambda: e.escribe(e.JUI, e.IS + 1))
        e.pon('IS', 0)
        e.mientras(e.IS + 1 < e.NT, una)
        e.pon('JUI', self.JUN)
        e.mientras(e.JUI < self.JUN + 3 * ENTRADAS, lambda: (
            e.escribe(e.JUI, 0), e.pon('JUI', e.JUI + 3)))

    # --- guiones que no caben ---
    def _sitio_guiones(self):
        """GBAS..GFIN: detrás de los NT tramos, o aparte si queda poco"""
        e = self.e
        e.pon('GBAS', e.NT * 5 + self.SEG2)
        e.pon('GFIN', self.SEG2 + 5 * self.max_seg)
        e.si(ex(self.max_seg // 2) < e.NT, lambda: (
            e.pon('GBAS', self.GUIS), e.pon('GFIN', self.FIN_GUIS)))

    @property
    def FIN_GUIS(self):
        return self.GUIS + SITIO_GUIONES

    def _suelta_guiones(self):
        """Con más de medio sitio ocupado, traza los guiones acabados"""
        e = self.e

        def suelta():
            e.pon('GSJ', e.GNS)
            e.pon('T', 0)
            e.mientras((1 < e.GSJ) * (1 - e.T), lambda: (
                e.pon('GSJ', e.GSJ - 1),
                e.pon('T', e.lee(e.GSJ * 5 + e.GBAS + 4) % 2)))
            e.si(e.T, traza)

        def traza():
            for a, d in (('IS', 'GSI'), ('BASE', 'GSB'), ('NT', 'GSN')):
                e.pon(d, getattr(e, a))
            e.pon('BASE', e.GBAS)
            e.pon('NT', e.GSJ)
            self._traza_lista()
            # el que está a medias, al principio
            e.pon('GNS', e.GNS - e.GSJ)
            e.pon('IS', 0)
            e.mientras(e.IS < e.GNS * 5, lambda: (
                e.escribe(e.GBAS + e.IS, e.lee(e.GSJ * 5 + e.GBAS + e.IS)),
                e.pon('IS', e.IS + 1)))
            for a, d in (('IS', 'GSI'), ('BASE', 'GSB'), ('NT', 'GSN')):
                e.pon(a, getattr(e, d))
        e.si(e.GFIN - e.GBAS < e.GNS * 10, suelta)
