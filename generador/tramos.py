"""Aristas cenidas al recorte y barrido por tramos, para las figuras anchas.

El acumulador es el de pintor.py y da los mismos números.  Cambia lo que se
visita: las aristas se cortan con la caja de recorte y cada fila apunta qué
trozos han tocado.  Entre dos trozos la
cobertura es constante y no hace falta leer el acumulador.  Las máscaras de
recorte llevan por fila la lista de sus tramos llenos o mezclados.

Una figura estrecha (o con las filas llenas de trozos) no gana nada con esto:
se barre entera, como siempre.
"""
from puro import ex, igual
from relevo import PNUM

K = 7                       # trozos por fila; con más, la fila se barre entera
ESTRECHO = 32               # columnas a partir de las que se apuntan trozos
CORTO = 8                   # tramo que no merece mirar la lista de la máscara
P20 = 1 << 20
NIVELES = 9                 # máscaras de altura máxima con lista

CELDAS = [
    'RY1', 'XL', 'XR',          # lo visible: hasta qué fila, y en 1/256 px
    'RX0', 'RX1',               # columnas que se barren
    'TROZOS',                   # 1 si se están apuntando
    'LIMITE',                   # ancho desde el que se empieza a apuntar
    'REBOSA',                   # filas con más de K trozos
    'AX0', 'AX1', 'AY0', 'AY1',                 # caja antes de esta arista
    'CARRY', 'C0',              # lo que debe la columna, y la primera
    'RQ', 'RK', 'RE', 'RM', 'RMK', 'U0', 'U1', 'KQ',
    'XX', 'E0', 'E1', 'XE', 'BU', 'SGA', 'SGB', 'CLASE',
    'CI', 'CN', 'CQ', 'CT', 'US', 'SIMPLE', 'LISO', 'MEK', 'MEV', 'MEB', 'MEW', 'MEL', 'MEH',
    'NQ', 'NN', 'UT', 'UH', 'MISMO', 'CONL',
]


class Tramos:
    # mientras se emite `ejecuta`: las aristas de los demás van sin apuntar
    _cenidas = False

    def _zonas_tramos(self, max_lado):
        self.lado_t = max_lado + 2
        self.TL = self.FIN                      # trozos de cada fila
        self.TLX = self.TL + 8 * self.lado_t    # una lista de máscara, aparte
        self.RL = self.TLX + 8                  # tramos de cada máscara
        self.FIN = self.RL + 8 * self.lado_t * NIVELES

    def _region(self):
        """Lo que se verá del camino.  Empieza una figura."""
        e = self.e
        e.pon('RY1', (e.CX0 < e.CX1) * e.CY1)
        e.pon('XL', e.CX0 * 256 + self.B)
        e.pon('XR', e.CX1 * 256 + self.B)
        e.pon('TROZOS', 0)
        e.pon('LIMITE', ESTRECHO)

    # --- aristas ---
    def _arista_cenida(self):
        """La arista ya va hacia abajo, con YT < YE dentro de lo visible."""
        e, B = self.e, self.B
        self._min('U', e.X0, e.X1)
        self._max('V', e.X0, e.X1)
        # la caja de antes, por si es esta arista la que la ensancha
        for a, c in (('AX0', 'MINX'), ('AX1', 'MAXX'), ('AY0', 'MINY'),
                     ('AY1', 'MAXY')):
            e.pon(a, getattr(e, c))
        self._crece_caja()
        e.si(e.MINX + e.LIMITE < e.MAXX, self._ensancha)
        # Si cabe entera y no hay que apuntar trozos, como siempre.  A la
        # derecha de lo visible no cubre nada.
        e.si(e.TROZOS + (e.U < e.XL) + (e.XR < e.V),
             lambda: e.si(e.U < e.XR,
                          lambda: self._baja_arista(self._tramo_cenido)),
             lambda: self._baja_arista(self._tramo))

    def _tramo_cenido(self):
        """Como `_tramo`, entre XL y XR"""
        e, B = self.e, self.B
        self._min('U', e.XA, e.XB)
        self._max('V', e.XA, e.XB)

        def dentro():
            e.pon('CARRY', 0)
            e.pon('ACU', 0)
            e.pon('C', e.U)
            e.pon('L', e.V - e.U)

            def por_la_izquierda():
                e.pon('ACU', (e.XL - e.U) * e.HH // e.L)
                e.pon('CARRY', e.ACU * 512)
                e.pon('C', e.XL)
            e.si(e.U < e.XL, por_la_izquierda)
            self._min('VV', e.V, e.XR)
            e.pon('COL', (e.C - B) // 256)
            e.pon('C0', e.COL)
            e.pon('SIGUE', 1)

            def columna():
                self._min('NX', e.COL * 256 + (B + 256), e.VV)
                e.si(e.NX < e.V,
                     lambda: e.pon('T', (e.NX - e.U) * e.HH // e.L),
                     lambda: e.pon('T', e.HH))
                e.pon('D', e.T - e.ACU)
                e.pon('ACU', e.T)
                e.pon('F', e.D * ((e.C + e.NX) - (e.COL * 512 + 2 * B)))
                # lo que esta columna deja a la siguiente va en CARRY
                self._acumula(self._celda(e.COL), e.CARRY + e.D * 512 - e.F)
                e.pon('CARRY', e.F)
                e.pon('C', e.NX)
                e.pon('COL', e.COL + 1)
                e.pon('SIGUE', e.C < e.VV)
            e.mientras(e.SIGUE, columna)
            e.si(e.CARRY, lambda: self._acumula(self._celda(e.COL), e.CARRY))
            e.si(e.TROZOS, self._toca)

        def fuera_izquierda():
            self._acumula(self._celda(e.CX0), e.HH * 512)
            e.pon('C0', e.CX0)
            e.pon('COL', e.CX0)
            e.si(e.TROZOS, self._toca)
        e.si(e.V <= e.XL, fuera_izquierda,
             lambda: e.si(e.U < e.XR, dentro))

    # --- trozos tocados ---
    def _ensancha(self):
        """La figura pasa a ser ancha: lo de antes cuenta como un trozo."""
        e = self.e
        e.pon('TROZOS', 1)
        e.pon('LIMITE', P20)
        e.pon('REBOSA', 0)
        # lo de fuera de lo visible está en la primera columna o en ninguna
        for n, v in (('U0', e.AX0), ('U1', e.AX1)):
            self._max(n, v, e.CX0)
            self._min(n, getattr(e, n), e.CX1)
        e.mientras(e.AY0 < e.AY1, lambda: (
            e.escribe(e.AY0 * 8 + self.TL, 1),
            e.escribe(e.AY0 * 8 + (self.TL + 1), e.U0 * P20 + e.U1),
            e.pon('AY0', e.AY0 + 1)))

    def _toca(self):
        """Apunta en la fila R - 1 las columnas C0..COL"""
        e = self.e
        e.pon('RQ', e.R * 8 + (self.TL - 8))
        e.pon('RK', e.lee(e.RQ))

        def anade():
            e.pon('RK', e.RK + 1)
            e.escribe(e.RQ, e.RK)
            e.si(e.RK <= K, lambda: e.escribe(e.RQ + e.RK, e.C0 * P20 + e.COL),
                 llena)

        def llena():
            e.pon('REBOSA', e.REBOSA + 1)
            e.si(e.MAXY < e.REBOSA * 2 + e.MINY, self._desiste)

        def ultimo():
            e.pon('RE', e.lee(e.RQ + e.RK))
            e.pon('U0', e.RE // P20)
            e.pon('U1', e.RE % P20)

            def junta():
                self._min('U0', e.U0, e.C0)
                self._max('U1', e.U1, e.COL)
                e.escribe(e.RQ + e.RK, e.U0 * P20 + e.U1)
            e.si((e.C0 <= e.U1 + 1) * (e.U0 <= e.COL + 1), junta, anade)
        e.si(e.RK, lambda: e.si(e.RK <= K, ultimo), anade)

    def _desiste(self):
        """Más de media figura llena de trozos: se barrerá entera."""
        e = self.e
        e.pon('TROZOS', 0)
        e.pon('KQ', e.MINY)
        e.mientras(e.KQ < e.MAXY, lambda: (
            e.escribe(e.KQ * 8 + self.TL, 0), e.pon('KQ', e.KQ + 1)))

    # --- barrido ---
    def _con_lista(self, n):
        """¿Tiene sitio para su lista la máscara del nivel n?"""
        return n * self.e.H <= self.lado_t * NIVELES

    def _dir_lista(self, n):
        e = self.e
        return ((n - 1) * e.H + e.Y) * 8 + self.RL

    def _tramos(self, segmento, huecos, antes=None, despues=None):
        """Llama a segmento() con SGA..SGB y CLASE, de izquierda a derecha.

        CLASE: 0 cobertura constante A, y la máscara hay que leerla; 1 lo mismo
        con la máscara llena; 2 trozo tocado: hay que leer el acumulador; 3 la
        máscara vale cero (solo se llama si se piden los `huecos`).
        """
        e = self.e
        self._max('RX0', e.CX0, e.MINX)
        self._min('RX1', e.CX1, e.MAXX)
        e.pon('CONL', self._con_lista(e.CLN))
        e.pon('Y', e.MINY)

        def fila():
            for n in 'PNA':
                e.pon(n, 0)
            e.pon('XX', e.RX0)
            e.pon('RQ', e.Y * 8 + self.TL)
            e.pon('RK', e.lee(e.RQ))
            e.pon('BU', e.Y * e.W)

            def toda():
                e.pon('RK', 1)
                self._min('U0', e.RX0, e.RX1)
                e.escribe(e.RQ + 1, e.U0 * P20 + e.RX1)
            e.si(e.RK, lambda: (e.escribe(e.RQ, 0),
                                e.si(ex(K) < e.RK, toda)))
            e.pon('CI', 1)
            e.pon('CN', 0)
            e.si(e.CLN * e.CONL, lambda: (
                e.pon('CQ', self._dir_lista(e.CLN)),
                e.pon('CN', e.lee(e.CQ))))
            if antes:
                antes()
            self._otro_trozo()

            def tocado():
                self._max('SGA', e.E0, e.XX)
                e.pon('SGB', e.E1 + 1)
                e.pon('CLASE', 2)
                self._max('XX', e.XX, e.SGB)
                self._otro_trozo()
                e.si(e.SGA < e.SGB, segmento)

            def mira_lista():
                e.pon('CLASE', 3)
                e.mientras((e.CI <= e.CN) * (
                    e.lee(e.CQ + e.CI) // 2 % P20 <= e.SGA),
                    lambda: e.pon('CI', e.CI + 1))

                def hay():
                    e.pon('CT', e.lee(e.CQ + e.CI))
                    e.pon('US', e.CT // (2 * P20))
                    e.si(e.US <= e.SGA, lambda: (
                        e.pon('CLASE', e.CT % 2),
                        self._min('SGB', e.SGB, e.CT // 2 % P20)),
                        lambda: self._min('SGB', e.SGB, e.US))
                e.si(e.CI <= e.CN, hay)

            def constante():
                e.pon('SGA', e.XX)
                self._min('SGB', e.E0, e.RX1)
                e.pon('CLASE', 1 - (0 < e.CLN))

                def decide():
                    e.si(e.CLN * e.CONL * (e.SGA + CORTO <= e.SGB), mira_lista)
                    e.pon('XX', e.SGB)
                    if huecos:
                        segmento()
                    else:
                        e.si(e.CLASE < 3, segmento)
                if huecos:
                    decide()
                else:
                    e.si(e.A, decide, lambda: e.pon('XX', e.SGB))
            e.mientras((e.XX < e.RX1) + (e.E0 < P20),
                       lambda: e.si(e.XX < e.E0, constante, tocado))
            if despues:
                despues()
            e.pon('Y', e.Y + 1)
        e.mientras(e.Y < e.MAXY, fila)

    def _otro_trozo(self):
        """E0, E1 = trozo pendiente más a la izquierda (E0 = 2^20: ninguno)

        Selección directa: son siete como mucho y casi siempre dos.
        """
        e = self.e
        e.pon('RM', 1 << 40)

        def elige():
            e.pon('KQ', e.RK)

            def mira():
                e.pon('RE', e.lee(e.RQ + e.KQ))
                e.si(e.RE < e.RM, lambda: (e.pon('RM', e.RE),
                                           e.pon('RMK', e.KQ)))
                e.pon('KQ', e.KQ - 1)
            e.mientras(e.KQ, mira)
            # el último ocupa su sitio
            e.escribe(e.RQ + e.RMK, e.lee(e.RQ + e.RK))
            e.pon('RK', e.RK - 1)
        e.si(e.RK, elige)
        e.pon('E0', e.RM // P20)
        e.pon('E1', e.RM % P20)

    def _recorre(self, pixel):
        """pixel() en cada X de SGA..SGB, integrando si es un trozo tocado"""
        e = self.e
        e.pon('X', e.SGA)
        e.pon('I', e.BU + e.X)
        e.pon('FILA', ((e.Y - e.REJY) * e.REJA + e.REJC + e.X) * 2 + self.ACC)

        def col():
            def integra():
                self._integra()
                e.pon('FILA', e.FILA + 2)
            e.si(igual(e.CLASE, 2), integra)
            # la última columna puede ser ya la de fuera
            e.si(e.X < e.RX1, pixel)
            e.pon('X', e.X + 1)
            e.pon('I', e.I + 1)
        e.mientras(e.X < e.SGB, col)

    def _llena(self, base, v):
        """Las celdas SGA..SGB de la fila, desde `base`, a v"""
        e = self.e
        e.pon('I', e.BU + e.SGA + base)
        e.pon('XE', e.BU + e.SGB + base)
        e.mientras(e.I < e.XE, lambda: (e.escribe(e.I, v),
                                        e.pon('I', e.I + 1)))

    def _pinta_tramos(self):
        """Como `pinta`, si es ancha; COLOR y BCL ya están"""
        e = self.e
        e.pon('SIMPLE', igual(e.ALFA, 255) * igual(e.MODO + e.KNO + e.MSK + e.TKA, 0))
        e.pon('LISO', (0 < e.ALFA) * igual(e.MODO + e.KNO + e.MSK, 0)
              * (1 - e.TKA * e.TKE * (e.TCUB < 255)))
        e.pon('MEK', 1 << 62)       # lo de debajo del último; MEV, cómo quedó
        self._tramos(lambda: e.si(
            e.SIMPLE * igual(e.CLASE, 1) * igual(e.A, 255),
            lambda: self._llena(self.LZ, e.COLOR),
            self._mezcla_tramo), False)

    def _mezcla_tramo(self):
        """Un tramo que no es opaco del todo.  Si es liso (entero, del mismo color
        y sin modo), cómo queda un píxel solo depende de lo que hubiera debajo,
        que casi siempre es lo mismo que en el anterior: se recuerda"""
        e = self.e
        e.pon('MEL', e.LISO * igual(e.CLASE, 1) * igual(e.A, 255))
        e.pon('MEH', 0)

        def mira():
            e.pon('MEB', e.lee(e.I + self.LZ))
            e.pon('MEW', 0)
            # las letras, como en `_tk_pixel`: parten de lo de antes del texto
            e.si(e.TKA, lambda: (
                e.pon('TKC', e.lee(e.I + self.TKZ)),
                e.pon('MEW', e.TKC < e.TKG0),
                e.si((1 - e.MEW) * (e.TKE + (e.TKC < e.TKG)), lambda: (
                    e.pon('MEB', e.TKC % PNUM), e.pon('MEW', 1)))))
            e.pon('MEH', igual(e.MEB, e.MEK))
            e.si(e.MEH, lambda: (
                e.si(e.MEW, lambda: e.escribe(e.I + self.TKZ, e.TKG + e.MEB)),
                e.escribe(e.I + self.LZ, e.MEV)))

        def pixel():
            e.si(e.MEL, mira)
            e.si((0 < e.A) * (1 - e.MEH), self.compone)
            e.si(e.MEL * (1 - e.MEH), lambda: (
                e.pon('MEK', e.MEB), e.pon('MEV', e.lee(e.I + self.LZ))))
        self._recorre(pixel)

    # --- máscaras ---
    # Fila de una máscara: cuántos tramos y, por cada uno, (desde * 2^20 +
    # hasta) * 2 + llena.  Lo que no está en la lista vale cero.
    def _sin_lista(self, llena=0):
        """La máscara NIVEL, escrita por otro medio: que siempre se lea, o que
        está llena."""
        e = self.e

        def marca():
            e.pon('Y', e.CY0)
            e.mientras(e.Y < e.CY1, lambda: (
                e.pon('NQ', self._dir_lista(e.NIVEL)),
                e.escribe(e.NQ, 1), e.escribe(e.NQ + 1, e.W * 2 + llena),
                e.pon('Y', e.Y + 1)))
        e.si(self._con_lista(e.NIVEL), marca)

    def _apunta_tramo(self, a, b_, t):
        """Añade a la fila en curso [a, b) con clase t (1 llena, 0 mezclada)"""
        e = self.e

        def otro():
            self._suelta_tramo()
            e.pon('U0', a)
            e.pon('UT', t)
            e.pon('UH', 1)
        e.si(e.UH * igual(e.U1, a) * igual(e.UT, t), lambda: None, otro)
        e.pon('U1', b_)

    def _suelta_tramo(self):
        e = self.e

        def pone():
            e.pon('NN', e.NN + 1)

            def junta():
                # uno solo que lo abarca todo y no promete nada
                e.pon('NN', 1)
                e.escribe(e.NQ + 1, (e.lee(e.NQ + 1) // (2 * P20) * P20
                                     + e.U1) * 2)
            e.si(e.NN <= K, lambda: e.escribe(
                e.NQ + e.NN, (e.U0 * P20 + e.U1) * 2 + e.UT), junta)
        e.si(e.UH, pone)
        e.pon('UH', 0)

    def _recorta_tramos(self):
        """Como `recorta`, si es ancha; NIVEL, BCL y BCLN ya están"""
        e = self.e
        e.pon('MISMO', igual(e.CLN, e.NIVEL))

        def antes():
            e.pon('NQ', self._dir_lista(e.NIVEL))
            e.pon('NN', 0)
            e.pon('UH', 0)

            def aparta():
                # la lista nueva va en el sitio de la que se está leyendo
                e.pon('KQ', e.CN)
                e.mientras(e.KQ, lambda: (
                    e.escribe(e.KQ + self.TLX, e.lee(e.CQ + e.KQ)),
                    e.pon('KQ', e.KQ - 1)))
                e.pon('CQ', self.TLX)
            e.si(e.MISMO, aparta)

        def despues():
            self._suelta_tramo()
            e.escribe(e.NQ, e.NN)

        def pixel():
            e.pon('B0', e.A)
            e.si(e.CLN * e.A, lambda: self._por(e.lee(e.BCL + e.I)))
            # lo pendiente que deja de verse entero, ahora
            e.si(e.VIG * (e.A < 255), lambda: e.si(
                igual(e.lee(e.BCL + e.I), 255),
                lambda: e.escribe(e.I + self.LZ, e.VCOL)))
            e.escribe(e.BCLN + e.I, e.A)
            e.si(e.A, lambda: self._apunta_tramo(e.X, e.X + 1,
                                                 igual(e.A, 255)))
            e.pon('A', e.B0)

        def copia():
            e.pon('I', e.BU + e.SGA)
            e.pon('XE', e.BU + e.SGB)
            e.mientras(e.I < e.XE, lambda: (
                e.escribe(e.BCLN + e.I, e.lee(e.BCL + e.I)),
                e.pon('I', e.I + 1)))

        def lleno():
            # la máscara se queda como estaba
            e.si(e.CLASE < 2, lambda: self._apunta_tramo(
                e.SGA, e.SGB, e.CLASE))
            e.si(1 - e.MISMO, lambda: e.si(
                e.CLASE, lambda: self._llena(e.BCLN, (e.CLASE < 3) * 255),
                copia))

        def vacio():
            e.si(e.VIG * igual(e.CLASE, 1),
                 lambda: self._llena(self.LZ, e.VCOL))
            # lo que ya era cero no se vuelve a escribir
            e.si((e.CLASE < 3) + (1 - e.MISMO),
                 lambda: self._llena(e.BCLN, 0))
        self._tramos(lambda: e.si(
            igual(e.CLASE, 2) + (0 < e.A) * (e.A < 255)
            + e.VIG * igual(e.CLASE + e.A, 0),
            lambda: self._recorre(pixel),
            lambda: e.si(e.A, lleno, vacio)), True, antes, despues)
