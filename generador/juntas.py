"""Aristas repetidas de un camino que no cabe en la lista.

Lo que deja una arista en el acumulador se suma, así que mil iguales son una por
mil.  Un camino de millones de aristas (ver `Pintor._vierte`) suele repetirlas: se
van juntando en una tabla por sus extremos y se suman cuando otra le quita el
sitio, o al acabar.
"""
from puro import ex, igual

PRIMO = 0x9E3779B97F4A7C15
CELDAS = ['JU' + n for n in ('PE', 'A', 'B', 'I', 'T', 'X', 'F', 'Q', 'R', 'S', 'SE')] + [
    'GFIN', 'GSI', 'GSB', 'GSN', 'GSJ']
ENTRADAS = 1 << 12
P32 = 1 << 32
SITIO_GUIONES = 100_000 # si los tramos no dejan sitio detrás
TRAMOS = 1 << 15        # los de un trazo que se recuerdan
POCOS = 8               # en menos no se miran


class Juntas:
    _con_peso = False       # se está emitiendo código que multiplica por JUPE

    def _zonas_juntas(self):
        self.JUN = self.FIN
        self.GUIS = self.JUN + 3 * ENTRADAS
        self.JUTR = self.GUIS + SITIO_GUIONES
        self.FIN = self.JUTR + 4 * TRAMOS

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

    # --- tramos repetidos de un trazo ---
    # Un trazo que vuelve a pasar por donde ya pasó no pone más tinta, y en el
    # acumulador su borde se sumaría otra vez.  De cada tramo se apuntan el
    # cuadro, que es el mismo en los dos sentidos, y todo lo que deja si no
    # depende más que de él y del que le sigue.
    def _trazo_nuevo(self):
        """Lo apuntado era de otro trazo"""
        self.e.pon('JUSE', self.e.JUSE + 1)

    def _repetido(self, a, b, c):
        """JUT = esas tres celdas ya estaban apuntadas; si no, quedan"""
        e = self.e
        e.pon('JUI', ((ex(a) * PRIMO + b) * PRIMO + c) * PRIMO)
        e.pon('JUI', e.JUI // (1 << 40) % TRAMOS * 4 + self.JUTR)
        e.pon('JUT', igual(e.lee(e.JUI), e.JUSE))
        for k, v in enumerate((a, b, c)):
            e.si(e.JUT, lambda: e.pon('JUT', igual(e.lee(e.JUI + (k + 1)), v)))
        e.si(1 - e.JUT, lambda: [
            e.escribe(e.JUI + k, v) for k, v in enumerate((e.JUSE, a, b, c))])

    def _mira_repetido(self):
        """El tramo IS, recién cargado: JUR = 1 si su cuadro ya está puesto, 2 si
        lo está todo lo suyo"""
        e = self.e
        e.pon('JUA', e.X0 * P32 + e.Y0)
        e.pon('JUB', e.X1 * P32 + e.Y1)
        e.pon('JUX', 0)
        e.pon('JUF', 1)
        e.si(e.IS + 1 < e.NT, lambda: (
            e.pon('JUX', e.lee(e.Q + 7) * P32 + e.lee(e.Q + 8)),
            e.pon('JUF', e.lee(e.Q + 9))))

        def ultimo():
            # uno suelto y abierto: se dibuja igual de un lado que del otro
            e.pon('JUX', igual(e.FL, 1))
            e.pon('JUF', e.JUX)
            e.si(e.JUB < e.JUA, lambda: (
                e.pon('JUQ', e.JUA), e.pon('JUA', e.JUB), e.pon('JUB', e.JUQ)))
        e.si(e.JUF % 2 + (3 < e.JUF), ultimo, lambda: e.pon('JUF', 1))

        def todo():
            self._repetido(e.JUA, e.JUB, e.JUX)
            e.pon('JUR', e.JUT * 2)
        e.si(e.JUF, todo)

        def cuadro():
            e.si(e.JUB < e.JUA, lambda: (
                e.pon('JUQ', e.JUA), e.pon('JUA', e.JUB), e.pon('JUB', e.JUQ)))
            e.pon('JUX', 2)
            self._repetido(e.JUA, e.JUB, e.JUX)
            e.pon('JUR', e.JUT)
        e.si(igual(e.JUR, 0), cuadro)

    def _union_repetida(self):
        """La de los tramos IS - 1 y JS, este ya cargado: JUS = 2 si ya está puesta,
        en un sentido o en el otro.  JUS = 1 si no consta pero el primer tramo sí
        se había puesto: entonces no hay que descontar lo que se pisan, que
        hacerlo dos veces deja un agujero"""
        e = self.e
        e.pon('JUQ', e.IS * 5 - 5 + e.BASE)
        e.pon('JUA', e.lee(e.JUQ) * P32 + e.lee(e.JUQ + 1))
        e.pon('JUB', e.X1 * P32 + e.Y1)
        e.si(e.JUB < e.JUA, lambda: (
            e.pon('JUQ', e.JUA), e.pon('JUA', e.JUB), e.pon('JUB', e.JUQ)))
        # la marca alta es para que no case con un tramo
        e.pon('JUX', e.PXX * P32 + e.PYY + (1 << 63))
        self._repetido(e.JUA, e.JUB, e.JUX)
        e.pon('JUS', e.JUT * 2)
        e.si((1 - e.JUT) * (0 < e.JUR), lambda: e.pon('JUS', 1))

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
