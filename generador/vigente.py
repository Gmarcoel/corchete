"""El relleno vigente: un fondo que quizá nadie llegue a ver.

Un rectángulo opaco que tapa todo lo visible deja el mismo color donde la
máscara de recorte vale 255, y lo que hubiera debajo da igual.  Se apunta el
color y no se escribe: si llega otro igual, lo sustituye; si el recorte se
estrecha, se escribe solo lo que queda fuera.  Donde la máscara está a medias
la mezcla depende del orden, y se hace en el momento.

Quien lea o escriba el lienzo, o reescriba una máscara, llama antes a
`vuelca`.
"""
from puro import ex, igual

P20 = 1 << 20

CELDAS = [
    'VIG', 'VCOL',              # hay color pendiente, y cuál
    'VCLN', 'VX0', 'VY0', 'VX1', 'VY1',         # dónde: recorte y caja
    'TAPA',                     # el relleno en curso es uno de estos
    'ZX0', 'ZY0', 'ZX1', 'ZY1', 'ZK',           # zona que se recorre
]
CAJA = ('X0', 'Y0', 'X1', 'Y1')


class Vigente:
    def vuelca(self):
        """Deja el lienzo al día"""
        e = self.e

        def todo():
            for n in CAJA:
                e.pon('Z' + n, getattr(e, 'V' + n))
            self._vuelca_zona()
            e.pon('VIG', 0)
        e.si(e.VIG, todo)
        self._polvo_sopla()

    def _apunta_zona(self):
        """Lo vigente vale para el recorte activo"""
        e = self.e
        e.pon('VCLN', e.CLN)
        for n in CAJA:
            e.pon('V' + n, getattr(e, 'C' + n))

    def _otro_recorte(self):
        """Si lo pendiente es de otro recorte, al lienzo.  Empieza `ejecuta`."""
        e = self.e
        mismo = igual(e.VCLN, e.CLN)
        for n in CAJA:
            mismo = mismo * igual(getattr(e, 'V' + n), getattr(e, 'C' + n))
        e.si(e.VIG, lambda: e.si(1 - mismo, self.vuelca))

    def _vuelca_fuera(self):
        """La caja ha encogido: escribe lo pendiente que se queda fuera"""
        e = self.e

        def marco():
            # arriba, abajo, izquierda y derecha
            e.pon('ZK', 0)

            def lado():
                for n in CAJA:
                    e.pon('Z' + n, getattr(e, 'V' + n))
                e.si(igual(e.ZK, 0), lambda: e.pon('ZY1', e.CY0))
                e.si(igual(e.ZK, 1), lambda: e.pon('ZY0', e.CY1))

                def medio():
                    e.pon('ZY0', e.CY0)
                    e.pon('ZY1', e.CY1)
                    e.si(igual(e.ZK, 2), lambda: e.pon('ZX1', e.CX0),
                         lambda: e.pon('ZX0', e.CX1))
                e.si(ex(1) < e.ZK, medio)
                self._vuelca_zona()
                e.pon('ZK', e.ZK + 1)
            e.mientras(e.ZK < 4, lado)
            self._apunta_zona()
        e.si((e.CX0 < e.CX1) * (e.CY0 < e.CY1), marco, self.vuelca)

    def _vuelca_zona(self):
        """VCOL en los píxeles de la zona con la máscara VCLN a 255"""
        e = self.e

        def uno():
            e.si(igual(e.lee((e.VCLN - 1) * e.NPX + self.CL + e.I), 255),
                 lambda: e.escribe(e.I + self.LZ, e.VCOL))
        self._por_zona(lambda: self._llena(self.LZ, e.VCOL), uno)

    def _por_zona(self, lleno, uno):
        """lleno() en cada tramo de la zona con la máscara a 255 (SGA..SGB);
        uno() en los píxeles de los que hay que mirarla (I)"""
        e = self.e
        e.pon('Y', e.ZY0)

        def tramo():
            def mezclado():
                e.pon('I', e.BU + e.SGA)
                e.pon('XE', e.BU + e.SGB)
                e.mientras(e.I < e.XE, lambda: (uno(), e.pon('I', e.I + 1)))
            e.si(e.CLASE, lleno, mezclado)

        def fila():
            e.pon('BU', e.Y * e.W)
            # sin lista es un tramo solo, de la clase que diga si hay máscara
            e.pon('CN', 1)
            e.pon('CI', 1)
            e.pon('CONL', self._con_lista(e.VCLN) * e.VCLN)
            e.pon('CLASE', igual(e.VCLN, 0))
            e.pon('SGA', e.ZX0)
            e.pon('SGB', e.ZX1)
            e.si(e.CONL, lambda: (
                e.pon('CQ', self._dir_lista(e.VCLN)),
                e.pon('CN', e.lee(e.CQ))))

            def siguiente():
                def de_lista():
                    e.pon('CT', e.lee(e.CQ + e.CI))
                    self._max('SGA', e.CT // (2 * P20), e.ZX0)
                    self._min('SGB', e.CT // 2 % P20, e.ZX1)
                    e.pon('CLASE', e.CT % 2)
                e.si(e.CONL, de_lista)
                tramo()
                e.pon('CI', e.CI + 1)
            e.mientras(e.CI <= e.CN, siguiente)
            e.pon('Y', e.Y + 1)
        e.mientras(e.Y < e.ZY1, fila)

    def _tapa_todo(self):
        """RECTO: ¿el rectángulo del camino, MNX..MCY, cubre lo visible y nada
        de lo de debajo cuenta?"""
        e, B = self.e, self.B
        e.pon('RECTO', e.RECTO * (e.MNX <= e.XL) * (e.XR <= e.MCX)
              * (e.MNY <= e.CY0 * 256 + B) * (e.CY1 * 256 + B <= e.MCY)
              * (e.CX0 < e.CX1) * (e.CY0 < e.CY1))

    def _vigente(self):
        """COLOR pasa a ser el pendiente; lo que haya a medias, ahora"""
        e = self.e
        e.si(e.PVN, self.vuelca)
        self._cambia()
        e.pon('COLOR', (e.CB * 256 + e.CG) * 256 + e.CR)
        self._apunta_zona()
        e.pon('VCOL', e.COLOR)
        e.pon('VIG', 1)

        def medios():
            e.pon('BCL', (e.CLN - 1) * e.NPX + self.CL)
            for n in CAJA:
                e.pon('Z' + n, getattr(e, 'V' + n))

            def uno():
                e.pon('A', e.lee(e.BCL + e.I))

                def mezcla():
                    e.pon('A', 255)
                    self.compone()
                e.si(e.A * (e.A < 255), mezcla)
            self._por_zona(lambda: None, uno)
        e.si(e.CLN, medios)
