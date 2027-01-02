"""Cobertura de un camino enorme que se pisa a sí mismo.

El acumulador del pintor suma áreas con signo: es exacto si nada se pisa, pero
lo que se pisa cuenta dos veces.  Para los caminos que se vierten (ver
`Pintor._vierte`) se cuentan además las vueltas en 128 muestras por píxel, cuatro
filas de 32: cada arista deja su signo en la primera muestra a su derecha.  Al
pintar, donde alguna muestra tiene más de una vuelta, el área se corrige por lo
que las muestras dicen que se pisa.

Los contadores van de cuatro en cuatro por celda, en los planos de recorte que
no se usan.  Cada uno lleva LUGAR // 2 sumado para no bajar de cero.
"""
from puro import ex, igual

CELDAS_DE_VUELTAS = [
    'VMU',                  # se están contando
    'VBA', 'VAN', 'VW', 'VJ', 'VJ1', 'VX', 'VPA', 'VV0', 'VCU', 'VSW', 'VMA',
    'VSOS',                 # tanta figura en su caja que quizá se pise
    'VDI', 'VDES',          # alguna muestra ha dado más vueltas de las que caben
    'VME', 'VC', 'VK2', 'VAC', 'VCO', 'VQ', *['VW%d' % s for s in range(4)],
    # ver _si_se_anulan: área del subcamino, y por giros áreas y cuántos
    'VGA', 'VGP', 'VGN', 'VGKP', 'VGKN',
    'VGX0', 'VGX1', 'VGY0', 'VGY1', 'VHX0', 'VHX1', 'VHY0', 'VHY1',
]
MUCHAS = 200                # aristas desde las que se mira si se anulan
GIRO = 1 << 62              # el cero de VGA
FILAS, COLS, POR = 4, 32, 4
LUGAR = 1 << 15
QUIETO = sum((LUGAR // 2) * LUGAR ** k for k in range(POR))
LLENO = 256 * 512         # como en pintor.py
CERO = 1 << 30              # el cero de las sumas de vueltas


class Vueltas:
    def _ex_celda(self):
        """VAN = celdas por fila de muestras"""
        self.e.pon('VAN', self.e.W * (COLS // POR))

    def _empieza_vueltas(self):
        """Si hay planos libres, a contar.  Ya está la región."""
        e = self.e
        self._ex_celda()
        e.pon('VMU', 0)
        e.pon('VDES', 0)
        e.pon('U', 0)
        e.si(e.CY0 < e.RY1, lambda: e.pon('U', (e.RY1 - e.CY0) * FILAS * e.VAN))
        self._max('V', e.CLN, e.NIVEL)
        e.pon('V', e.V + 1 + e.USO)
        e.si(e.V < e.NPL, lambda: e.pon('V', (e.NPL - e.V) * e.NPX),
             lambda: e.pon('V', 0))

        def cabe():
            e.pon('VMU', 1)
            self._max('VBA', e.CLN, e.NIVEL)
            e.pon('VBA', (e.VBA + 1) * e.NPX + self.CL)
            e.pon('Q', e.VBA)
            e.pon('V', e.VBA + e.U)
            e.pon('OVFO', 0)            # puede estar ahí: ver repite.py
            e.mientras(e.Q < e.V, lambda: (e.escribe(e.Q, ex(QUIETO)),
                                           e.pon('Q', e.Q + 1)))
        e.si(e.U * (e.U <= e.V), cabe)

    def _si_se_anulan(self):
        """Piezas pegadas y con giros contrarios: en el píxel de la junta sus áreas
        se restan.  Si el camino lleva muchas de los dos giros y suman parecido (los
        huecos de las letras no llegan) se cuentan las vueltas, solo en su caja."""
        e, B = self.e, self.B
        for n in ('VGP', 'VGN', 'VGKP', 'VGKN', 'IS', 'VGX1', 'VGY1'):
            e.pon(n, 0)
        for n in ('VGX0', 'VGY0'):
            e.pon(n, 1 << 40)
        e.pon('VGA', GIRO)

        def cierra():
            e.si(ex(GIRO) < e.VGA, lambda: (
                e.pon('VGP', e.VGP + (e.VGA - GIRO) // 256),
                e.pon('VGKP', e.VGKP + 1)))
            e.si(e.VGA < ex(GIRO), lambda: (
                e.pon('VGN', e.VGN + (ex(GIRO) - e.VGA) // 256),
                e.pon('VGKN', e.VGKN + 1)))
            e.pon('VGA', GIRO)

        def una():
            self._carga(e.IS)
            e.si(e.FL % 2, cierra)
            e.si(e.Y0 < e.Y1,
                 lambda: e.pon('VGA', e.VGA + (e.X0 + e.X1) * (e.Y1 - e.Y0)),
                 lambda: e.pon('VGA', e.VGA - (e.X0 + e.X1) * (e.Y0 - e.Y1)))
            for d, a in (('X', 'X0'), ('Y', 'Y0')):
                self._min('VG%s0' % d, getattr(e, 'VG%s0' % d), getattr(e, a))
                self._max('VG%s1' % d, getattr(e, 'VG%s1' % d), getattr(e, a))
            e.pon('IS', e.IS + 1)
        e.mientras(e.IS < e.NS, una)
        cierra()
        for d in 'XY':
            for k, mas in (('0', 0), ('1', 511)):
                n = 'VG%s%s' % (d, k)
                v = getattr(e, n)
                e.si(v < B, lambda n=n: e.pon(n, 0),
                     lambda n=n, v=v, mas=mas: e.pon(n, (v + mas - B) // 256))
                e.pon('VH' + d + k, getattr(e, 'C' + d + k))

        def cine():
            for d in 'XY':
                self._max('C%s0' % d, getattr(e, 'C%s0' % d), getattr(e, 'VG%s0' % d))
                self._min('C%s1' % d, getattr(e, 'C%s1' % d), getattr(e, 'VG%s1' % d))
            self._region()

        def cuenta():
            cine()
            self._empieza_vueltas()

        def quiza():
            # el doble de las áreas, entre 256, contra un cuarto de la caja
            e.pon('VSOS', (0 < e.VGX1 - e.VGX0) * (0 < e.VGY1 - e.VGY0) * (
                (e.VGX1 - e.VGX0) * (e.VGY1 - e.VGY0) * (2 * 256 // 4)
                < e.VGP + e.VGN))
            e.si(e.VSOS, cine)
        e.si((15 < e.VGKP) * (15 < e.VGKN) * (e.VGP < e.VGN * 3)
             * (e.VGN < e.VGP * 3), cuenta,
             lambda: e.si(31 < e.VGKP + e.VGKN, quiza))

    def _cuenta_si_se_pisa(self):
        """Las aristas ya están en el acumulador.  Muchas piezas del mismo giro que se
        pisan a medias dejan píxeles con más área de la que cabe: si son bastantes,
        se pasa otra vez el camino por las muestras."""
        e = self.e
        e.pon('VCU', 0)
        e.pon('VSW', 0)
        e.pon('Y', e.MINY)

        def fila():
            e.pon('P', 0)
            e.pon('N', 0)
            e.pon('X', e.MINX)
            e.pon('FILA', (e.Y * (e.W + 1) + e.X) * 2 + self.ACC)

            def col():
                e.pon('P', e.P + e.lee(e.FILA))
                e.pon('N', e.N + e.lee(e.FILA + 1))
                e.si(e.P < e.N, lambda: e.pon('M', e.N - e.P),
                     lambda: e.pon('M', e.P - e.N))
                e.pon('VCU', e.VCU + (0 < e.M))
                e.pon('VSW', e.VSW + (ex(LLENO + LLENO // 8) < e.M))
                e.pon('FILA', e.FILA + 2)
                e.pon('X', e.X + 1)
            e.mientras(e.X < e.MAXX, col)
            e.pon('Y', e.Y + 1)
        e.mientras(e.Y < e.MAXY, fila)

        def otra():
            e.pon('IS', 0)
            e.mientras(e.IS < e.NS, lambda: (
                self._carga(e.IS), self._cruza(), e.pon('IS', e.IS + 1)))
        e.si(e.VCU < e.VSW * 16, lambda: (
            self._empieza_vueltas(), e.si(e.VMU, otra)))

    def _caja_de_antes(self):
        for n in ('X0', 'X1', 'Y0', 'Y1'):
            self.e.pon('C' + n, getattr(self.e, 'VH' + n))

    def _cruza(self):
        """Deja la arista (X0,Y0)-(X1,Y1) en las muestras"""
        e, B = self.e, self.B

        def cambia():
            e.pon('S', 1)
            for a, b in (('X0', 'X1'), ('Y0', 'Y1')):
                e.pon('T', getattr(e, a))
                e.pon(a, getattr(e, b))
                e.pon(b, e.T)
        e.pon('S', 0)
        e.si(e.Y1 < e.Y0, cambia)
        self._max('YT', e.Y0, e.CY0 * 256 + B)
        self._min('YE', e.Y1, e.RY1 * 256 + B)

        def visible():
            # filas de muestras que corta: están a 32, 96, 160 y 224
            e.pon('VJ', (e.YT - B + 31) // 64)
            e.pon('VJ1', (e.YE - B + 31) // 64)
            if self._con_peso:
                e.si(LUGAR // 4 <= e.JUPE, lambda: e.pon('VDES', 1))
            e.si(e.VJ < e.VJ1, corta)

        def corta():
            e.pon('SD', e.X1 < e.X0)
            e.si(e.SD, lambda: e.pon('DX', e.X0 - e.X1),
                 lambda: e.pon('DX', e.X1 - e.X0))
            e.pon('DY', e.Y1 - e.Y0)
            e.pon('U', e.CX0 * COLS)        # lo de la izquierda, en el borde
            e.pon('V', e.CX1 * COLS)
            e.pon('VQ', (e.VJ - e.CY0 * FILAS) * e.VAN + e.VBA)
            e.si(e.DX + e.DY < 1 << 22, lambda: baja(65536), lambda: baja(16))

        def baja(uno):
            e.pon('VPA', e.DX * uno * 64 // e.DY)
            e.pon('T', (e.VJ * 64 + (B + 32) - e.Y0) * e.DX * uno // e.DY)
            # la muestra k está en (k + 1/2) / 32
            e.pon('VX', e.X0 * uno + 4 * uno)
            e.si(e.SD, lambda: e.pon('VX', e.VX - e.T),
                 lambda: e.pon('VX', e.VX + e.T))

            def fila():
                e.si(e.VX < ex(B * uno), lambda: e.pon('T', 0),
                     lambda: e.pon('T', (e.VX - ex(B * uno)) // (8 * uno)))
                e.si(e.T < e.U, lambda: e.pon('T', e.U))

                def deja():
                    e.pon('Q', e.T // POR + e.VQ)
                    e.pon('T', e.T % POR)
                    for k in range(POR):
                        e.si(igual(e.T, k), lambda k=k: e.pon(
                            'VV0', LUGAR ** k))
                    if self._con_peso:
                        e.pon('VDI', e.VV0)
                        e.pon('VV0', e.VV0 * e.JUPE)
                    e.si(e.S, lambda: e.escribe(e.Q, e.lee(e.Q) - e.VV0),
                         lambda: e.escribe(e.Q, e.lee(e.Q) + e.VV0))
                    if self._con_peso:
                        # cerca de no caber en su sitio
                        e.pon('VDI', e.lee(e.Q) // e.VDI % LUGAR)
                        e.si((e.VDI < LUGAR // 4) + (LUGAR // 4 * 3 <= e.VDI),
                             lambda: e.pon('VDES', 1))
                e.si(e.T < e.V, deja)
                e.si(e.SD, lambda: e.pon('VX', e.VX - e.VPA),
                     lambda: e.pon('VX', e.VX + e.VPA))
                e.pon('VQ', e.VQ + e.VAN)
                e.pon('VJ', e.VJ + 1)
            e.mientras(e.VJ < e.VJ1, fila)
        e.si(e.YT < e.YE, visible)

    def _acaba_vueltas(self, lleno):
        """Corrige el acumulador con las muestras.  Queda como si lo que se pisa
        contara una vez.  Si alguna muestra ha dado más vueltas de las que caben
        (VDES) no se sabe, y se queda el área."""
        e = self.e
        e.pon('VMU', 0)
        e.si(1 - e.VDES, lambda: self._corrige_vueltas(lleno))

    def _corrige_vueltas(self, lleno):
        e = self.e
        e.si(e.TROZOS, self._desiste)
        e.pon('Y', e.CY0)

        def cuenta(w):
            """Una muestra, o las que haya hasta VK2, con w vueltas"""
            def alguna():
                e.pon('VSW', e.VSW + e.VK2 * w - e.VK2 * CERO)
                e.si(e.REGLA, lambda: e.pon('VCU', e.VCU + e.VK2 * (w % 2)),
                     lambda: e.pon('VCU', e.VCU + e.VK2))
                e.si(w < CERO, lambda: e.pon('VME', 1),
                     lambda: e.pon('VMA', 1))
            e.si(1 - igual(w, CERO), alguna)

        def pixel():
            e.pon('VCU', 0)
            e.pon('VSW', CERO)
            e.pon('VMA', 0)
            e.pon('VME', 0)
            for s in range(FILAS):
                w = 'VW%d' % s

                def celda(s=s, w=w):
                    e.pon('T', e.lee(e.VQ + e.VAN * s + e.VC))
                    ww = getattr(e, w)

                    def quieta():
                        e.pon('VK2', POR)
                        cuenta(ww)

                    def cambia():
                        e.pon('VK2', 1)
                        for k in range(POR):
                            e.pon(w, ww + e.T % LUGAR - LUGAR // 2)
                            e.pon('T', e.T // LUGAR)
                            cuenta(ww)
                    e.si(igual(e.T, ex(QUIETO)), quieta, cambia)
                    e.pon('VC', e.VC + 1)
                e.pon('VC', 0)
                e.mientras(e.VC < COLS // POR, celda)
            e.pon('VQ', e.VQ + COLS // POR)
            # el área exacta
            e.pon('P', e.P + e.lee(e.FILA))
            e.pon('N', e.N + e.lee(e.FILA + 1))
            e.si(e.P < e.N, lambda: e.pon('M', e.N - e.P),
                 lambda: e.pon('M', e.P - e.N))
            e.si(e.VSW < CERO, lambda: e.pon('VSW', CERO - e.VSW),
                 lambda: e.pon('VSW', e.VSW - CERO))
            muestras = lambda: e.pon('M', e.VCU * (lleno // (FILAS * COLS)))

            def se_pisa():
                e.si(e.VMA * e.VME + e.REGLA, muestras,
                     lambda: e.pon('M', e.M * e.VCU // e.VSW))
            e.si(1 - igual(e.VSW, e.VCU), se_pisa)
            e.si(ex(lleno) < e.M, lambda: e.pon('M', lleno))
            deja()

        def deja():
            """El acumulador guarda lo que cambia de un píxel al siguiente"""
            e.escribe(e.FILA, 0)
            e.escribe(e.FILA + 1, 0)
            e.si(e.VAC < e.M, lambda: e.escribe(e.FILA, e.M - e.VAC),
                 lambda: e.escribe(e.FILA + 1, e.VAC - e.M))
            e.pon('VAC', e.M)
            e.pon('FILA', e.FILA + 2)

        def fila():
            for n in ('P', 'N', 'VAC'):
                e.pon(n, 0)
            for s in range(FILAS):
                e.pon('VW%d' % s, CERO)
            e.pon('X', e.CX0)
            e.pon('FILA', (e.Y * (e.W + 1) + e.X) * 2 + self.ACC)
            e.pon('VQ', (e.Y - e.CY0) * FILAS * e.VAN + e.X * (COLS // POR)
                  + e.VBA)
            e.mientras(e.X < e.CX1, lambda: (pixel(), e.pon('X', e.X + 1)))
            e.pon('M', 0)
            deja()
            e.pon('Y', e.Y + 1)
        e.mientras(e.Y < e.RY1, fila)
        for a, z in (('MINX', e.CX0), ('MAXX', e.CX1), ('MINY', e.CY0),
                     ('MAXY', e.RY1)):
            e.pon(a, z)
