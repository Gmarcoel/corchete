"""Bajar por patrones enormes.

Si lo que se ve cabe entero en una baldosa y ahí la tapa del todo otro patrón, lo
que se ve es ese otro patrón: se cambia el uno por el otro y se vuelve a mirar.  Las
matrices se componen en coma flotante, porque a mitad de camino una celda puede medir
10^20 puntos.

`cel_ini` deja las matrices apuntadas y `baja` se llama con la matriz del patrón CELN en MP y la del contenido en MD.  Si
baja, deja CELN y CF en el patrón al que ha llegado, y en BJB la matriz del contenido
que lo usa, en 1/10^8.

Un número son tres celdas: signo, mantisa (0, o de 31 bits) y exponente de dos con
sesgo.  Las cuentas van en listas (operación, destino, a, b) que lee un solo bucle.
"""
from puro import ex, igual

SESGO = 1 << 20
BQ = 1 << 40
ALTA = 1 << 31
MEDIA = 1 << 30
MUCHAS = 1 << 20        # sesgo de los índices de baldosa
GRANDE = 4096           # píxeles de una celda para que valga la pena mirar
MAX_BAJADAS = 200

(MUL, SUMA, RESTA, DIV) = range(4)
F, P, M = 0, 6, 12      # patrón a contenido inicial, contenido que lo usa, /Matrix
TI, TJ, DET, EX, EY, E8 = range(18, 24)
T = 24                  # cuentas a medias
UU, VV = 34, 38         # esquinas de lo que se ve, en la celda
QX, QY = 42, 44         # y en puntos
R = 46
NUMEROS = 52


def _compone():
    """F = M · P"""
    c = []
    for j in (0, 1):
        for i in (0, 2, 4):
            c += [(MUL, T, M + i, P + j), (MUL, T + 1, M + i + 1, P + 2 + j),
                  (SUMA, F + i + j, T, T + 1)]
        c.append((SUMA, F + 4 + j, F + 4 + j, P + 4 + j))
    return c


def _esquinas():
    return [(DIV, q + i, q + i, s) for q, s in ((QX, EX), (QY, EY))
            for i in (0, 1)]


def _inversa():
    """UU, VV = las cuatro esquinas en la celda"""
    c = [(MUL, T, F, F + 3), (MUL, T + 1, F + 1, F + 2), (RESTA, DET, T, T + 1)]
    for k in range(4):
        c += [(RESTA, T + 2, QX + k % 2, F + 4), (RESTA, T + 3, QY + k // 2, F + 5),
              (MUL, T, T + 2, F + 3), (MUL, T + 1, T + 3, F + 2),
              (RESTA, T, T, T + 1), (DIV, UU + k, T, DET),
              (MUL, T, T + 3, F), (MUL, T + 1, T + 2, F + 1),
              (RESTA, T, T, T + 1), (DIV, VV + k, T, DET)]
    return c


def _corre_baldosa():
    c = []
    for j in (0, 1):
        c += [(MUL, T, TI, F + j), (MUL, T + 1, TJ, F + 2 + j),
              (SUMA, F + 4 + j, F + 4 + j, T), (SUMA, F + 4 + j, F + 4 + j, T + 1)]
    return c


def _a_pixeles():
    return ([(MUL, R + i, F + i, EY if i % 2 else EX) for i in range(6)]
            + [(MUL, P + i, P + i, E8) for i in range(6)])


PROGRAMAS = dict(compone=_compone(), esquinas=_esquinas(), inversa=_inversa(),
                 baldosa=_corre_baldosa(), pixeles=_a_pixeles())
LARGO = sum(map(len, PROGRAMAS.values())) * 4
MATRICES = 3 * NUMEROS + LARGO + 1       # las de los patrones, como en MP
MAX_PATRONES = 256
GUARDADO = MATRICES + 18 * MAX_PATRONES  # F y P de antes de tapar algo
TOTAL = GUARDADO + 36

CELDAS = (['BJ' + n for n in (
    'N', 'HAY', 'S', 'M', 'X', 'D', 'I', 'C', 'Q', 'QF', 'OP', 'AS', 'AM', 'AX',
    'BS', 'BM', 'BX', 'T', 'U', 'V', 'SIG', 'OK', 'HIJ', 'I0', 'J0', 'XS', 'YS',
    'X0', 'X1', 'Y0', 'Y1', 'NX0', 'NX1', 'NY0', 'NY1', 'G', 'W', 'PAR', 'TOC',
    'TIP', 'L', 'R', 'A', 'B', 'DEB', 'CHI', 'PON', 'OPA', 'SU', 'SC', 'SN')]
    + ['BJP%d' % i for i in range(6)]
    + ['BJB%d%s' % (i, s) for i in range(6) for s in 'SM'])


class Bajada:
    """Parte de `mosaico.Pintor`.  BJA = su sitio en la arena."""

    # ==================================================================
    # números
    # ==================================================================
    def _bj(self, i, k=0):
        return ex(i) * 3 + (self.BJA + k)

    def _bj_lee(self, i, p):
        for k, n in enumerate('SMX'):
            self.e.pon(p + n, self.e.lee(self._bj(i, k)))

    def _bj_deja(self, i):
        """El número i = BJS, BJM, BJX, puesto en su sitio"""
        e = self.e
        e.mientras(ex(ALTA - 1) < e.BJM, lambda: (
            e.pon('BJM', e.BJM // 2), e.pon('BJX', e.BJX + 1)))
        e.mientras((0 < e.BJM) * (e.BJM < MEDIA), lambda: (
            e.pon('BJM', e.BJM * 2), e.pon('BJX', e.BJX - 1)))
        e.si(igual(e.BJM, 0), lambda: (e.pon('BJS', 0), e.pon('BJX', 0)))
        for k, n in enumerate('SMX'):
            e.escribe(self._bj(i, k), getattr(e, 'BJ' + n))

    def _bj_programa(self, nombre):
        """Hace la lista de cuentas: solo apunta cuál, ver `_bj_corre`"""
        n = self.BJA + 3 * NUMEROS + 1
        for k, c in PROGRAMAS.items():
            if k == nombre:
                self.e.pon('BJQ', n)
                self.e.pon('BJQF', n + 4 * len(c))
            n += 4 * len(c)
        self._bj_corre()

    def _bj_corre(self):
        e = self.e

        def una():
            e.pon('BJOP', e.lee(e.BJQ))
            self._bj_lee(e.lee(e.BJQ + 2), 'BJA')
            self._bj_lee(e.lee(e.BJQ + 3), 'BJB')
            e.pon('BJI', e.lee(e.BJQ + 1))
            e.pon('BJQ', e.BJQ + 4)

            def por():
                e.pon('BJM', e.BJAM * e.BJBM // MEDIA)
                e.pon('BJX', e.BJAX + e.BJBX + 30 - SESGO)
                e.pon('BJS', (e.BJAS + e.BJBS) % 2)

            def entre():
                e.pon('BJM', 0)
                e.si(e.BJBM, lambda: e.pon('BJM', e.BJAM * ALTA // e.BJBM))
                e.pon('BJX', e.BJAX + SESGO - 31 - e.BJBX)
                e.pon('BJS', (e.BJAS + e.BJBS) % 2)

            def mas():
                e.si(igual(e.BJOP, RESTA), lambda: e.pon('BJBS', 1 - e.BJBS))
                # A, el de mayor exponente
                e.si(e.BJAX < e.BJBX, lambda: [
                    (e.pon('BJT', getattr(e, 'BJA' + n)),
                     e.pon('BJA' + n, getattr(e, 'BJB' + n)),
                     e.pon('BJB' + n, e.BJT)) for n in 'SMX'])
                e.pon('BJT', e.BJAX - e.BJBX)
                e.si(ex(40) < e.BJT, lambda: (e.pon('BJT', 0), e.pon('BJBM', 0)))
                # con guarda de 16 bits
                e.pon('BJAM', e.BJAM * 65536)
                e.pon('BJBM', e.BJBM * 65536)
                e.mientras(e.BJT, lambda: (e.pon('BJBM', e.BJBM // 2),
                                           e.pon('BJT', e.BJT - 1)))
                e.pon('BJS', e.BJAS)
                e.pon('BJX', e.BJAX - 16)

                def distintos():
                    e.si(e.BJAM < e.BJBM,
                         lambda: (e.pon('BJM', e.BJBM - e.BJAM),
                                  e.pon('BJS', e.BJBS)),
                         lambda: e.pon('BJM', e.BJAM - e.BJBM))
                e.si(igual(e.BJAS, e.BJBS),
                     lambda: e.pon('BJM', e.BJAM + e.BJBM), distintos)
            e.si(igual(e.BJOP, MUL), por)
            e.si(igual(e.BJOP, DIV), entre)
            e.si(igual(e.BJOP, SUMA) + igual(e.BJOP, RESTA), mas)
            self._bj_deja(e.BJI)
        e.mientras(e.BJQ < e.BJQF, una)

    def _bj_carga(self, i):
        """El número i = BJS, BJM · 2^(BJX - SESGO) · 10^(BJD - 64)"""
        e = self.e
        e.pon('BJI', i)
        self._bj_deja(e.BJI)

        def diez():
            e.si(ex(64) < e.BJD,
                 lambda: (e.pon('BJM', e.BJM * 10), e.pon('BJD', e.BJD - 1)),
                 lambda: (e.pon('BJM', (e.BJM * (1 << 30) + 5) // 10),
                          e.pon('BJX', e.BJX - 30), e.pon('BJD', e.BJD + 1)))
            self._bj_deja(e.BJI)
        e.mientras((1 - igual(e.BJD, 64)) * (0 < e.BJM), diez)

    def _bj_fijo(self, i, bits):
        """BJS, BJM = el número i por 2^bits, hacia cero; BJC = no cabe"""
        e = self.e
        self._bj_lee(i, 'BJ')
        e.pon('BJX', e.BJX + bits)

        def grande():
            e.pon('BJT', e.BJX - SESGO)
            e.si(ex(28) < e.BJT, lambda: (e.pon('BJC', 1), e.pon('BJT', 0)))
            e.mientras(e.BJT, lambda: (e.pon('BJM', e.BJM * 2),
                                       e.pon('BJT', e.BJT - 1)))

        def chico():
            e.pon('BJT', ex(SESGO) - e.BJX)
            e.si(ex(32) < e.BJT, lambda: (e.pon('BJM', 0), e.pon('BJT', 0)))
            e.mientras(e.BJT, lambda: (e.pon('BJM', e.BJM // 2),
                                       e.pon('BJT', e.BJT - 1)))
        e.si(e.BJM, lambda: e.si(ex(SESGO - 1) < e.BJX, grande, chico))

    # ==================================================================
    # la bajada
    # ==================================================================
    def baja_apunta(self):
        """La matriz del patrón CELN, que está en MP"""
        for i in range(6):
            for k, n in enumerate('SME'):
                self.e.escribe(self.e.CELN * 18 + (self.BJA + MATRICES + 3 * i + k),
                               self._c('MP%d%s' % (i, n)))

    def baja_mira(self):
        """Antes de `cel_matriz`, que estropea MP: se apunta /Matrix"""
        for i in range(6):
            self.e.pon('BJP%d' % i, self._c('MP%dM' % i))
        self.e.pon('BJN', 0)

    def baja(self):
        """Después: si la celda es enorme, a ver si se puede bajar"""
        e = self.e
        e.pon('CTAB', self._ficha(e.CELN))
        e.pon('BJHAY', 0)
        for i in range(4):
            e.si(ex(70) < self._c('MP%dE' % i), lambda: e.pon('BJHAY', 1))
            e.si(ex(GRANDE << 20) < self._c('CF%dM' % i) // (1 << 10)
                 * (e.lee(e.CTAB + 5) // (1 << 10)), lambda: e.pon('BJHAY', 1))
        # las demás, si llevan otro dentro: uno en otro caben muchos.  Ahí lo que
        # toca el borde en menos de 1/2^17 de celda no cuenta
        e.pon('BJCHI', 1 - e.BJHAY)

        def lleva_otro():
            self._lee_ficha()
            e.pon('LDE', e.LP)
            e.mientras((e.LDE < e.LFIN) * (1 - e.BJHAY), lambda: (
                e.pon('BJHAY', ex(self.HIJO - 1) < e.lee(e.LDE + 3)),
                e.pon('LDE', e.lee(e.LDE))))
        e.si(e.BJCHI, lleva_otro)
        e.si(e.BJHAY * (e.CX0 < e.CX1) * (e.CY0 < e.CY1), self._baja)

    def _baja(self):
        e = self.e
        zona = self.BJA + 3 * NUMEROS

        def prepara():
            n = zona + 1
            for c in PROGRAMAS.values():
                for v in c:
                    for x in v:
                        e.escribe(n, x)
                        n += 1
            e.escribe(zona, 1)
        e.si(igual(e.lee(zona), 0), prepara)

        def carga(i, s, m, bits, dec):
            for n, v in (('BJS', s), ('BJM', m), ('BJX', SESGO - bits),
                         ('BJD', dec)):
                e.pon(n, v)
            self._bj_carga(i)
        for i in range(6):
            carga(P + i, self._c('MD%dS' % i), self._c('MD%dM' % i), 0, 60)
            carga(M + i, self._c('MP%dS' % i), self._c('BJP%d' % i), 16,
                  self._c('MP%dE' % i))
        carga(EX, 0, e.MEX, 0, 60)
        carga(EY, 0, e.MEY, 0, 60)
        carga(E8, 0, 1, 0, 72)
        self._min('BJU', e.CX1, e.W)
        self._min('BJV', e.CY1, e.H)
        for i, v in ((QX, e.CX0), (QX + 1, e.BJU), (QY, e.H - e.CY0),
                     (QY + 1, e.H - e.BJV)):
            carga(i, 0, v, 0, 64)
        self._bj_programa('esquinas')
        self._bj_programa('compone')
        e.pon('BJSIG', 1)
        # BJSU: lo que se deja arriba lleva algo debajo del hijo, y si el hijo no
        # acaba tapándolo del todo hay que volver
        e.pon('BJSU', 0)
        e.pon('BJOPA', 0)

        def copia(de, a):
            e.pon('BJL', 0)
            e.mientras(e.BJL < 36, lambda: (
                e.escribe(e.BJL + (self.BJA + a), e.lee(e.BJL + (self.BJA + de))),
                e.pon('BJL', e.BJL + 1)))

        def un_nivel():
            e.pon('BJSIG', 0)
            self._bj_programa('inversa')
            self._donde_cae()
            e.pon('BJHIJ', 0)
            e.pon('BJOPA', 0)
            e.si(e.BJOK, self._que_lo_tapa)
            e.pon('BJOPA', e.BJOPA * e.BJOK)
            e.si(e.BJOK * (0 < e.BJHIJ), al_hijo)

        def al_hijo():
            e.si(e.BJDEB * (1 - e.BJSU), lambda: (
                e.pon('BJSU', 1), e.pon('BJSC', e.CELN), e.pon('BJSN', e.BJN),
                copia(3 * F, GUARDADO)))
            for i, (n, d) in enumerate((('BJI0', 'BJXS'), ('BJJ0', 'BJYS'))):
                self._distancia('BJU', self._c(n), MUCHAS)
                e.pon('BJV', self._c(n) < MUCHAS)
                carga(TI + i, e.BJV, e.BJU * self._c(d), 16, 64)
            self._bj_programa('baldosa')
            for k in range(18):
                e.escribe(self.BJA + 3 * P + k, e.lee(self.BJA + 3 * F + k))
            e.pon('CELN', e.BJHIJ - 1)
            e.pon('BJL', 0)

            def uno():
                e.pon('BJU', (e.CELN * 6 + e.BJL) * 3 + (self.BJA + MATRICES))
                carga(e.BJL + M, e.lee(e.BJU), e.lee(e.BJU + 1), 16,
                      e.lee(e.BJU + 2))
                e.pon('BJL', e.BJL + 1)
            e.mientras(e.BJL < 6, uno)
            self._bj_programa('compone')
            e.pon('BJN', e.BJN + 1)
            e.pon('BJSIG', e.BJN < MAX_BAJADAS)
        e.mientras(e.BJSIG, un_nivel)
        e.si(e.BJSU * (1 - e.BJOPA), lambda: (
            e.pon('CELN', e.BJSC), e.pon('BJN', e.BJSN),
            copia(GUARDADO, 3 * F)))
        e.si(e.BJN, self._deja_matrices)

    def _deja_matrices(self):
        e = self.e
        self._bj_programa('pixeles')
        e.pon('BJC', 0)
        for i in range(6):
            self._bj_fijo(R + i, 24)
            if i == 5:              # la Y va hacia abajo
                self._cero_sn()
                self._suma_sn(0, e.H * (1 << 24))
                self._suma_sn(e.BJS + 1, e.BJM)
                self._sm_de_sn('CF5')
            else:
                e.pon('CF%dS' % i, (e.BJS + i % 2) % 2)
                e.pon('CF%dM' % i, e.BJM)
            self._bj_fijo(P + i, 0)
            e.pon('BJB%dS' % i, e.BJS)
            e.pon('BJB%dM' % i, e.BJM)
        self.mira_celda()

    def _donde_cae(self):
        """Lo que se ve, en unidades de la lista, si cae en una sola baldosa"""
        e = self.e
        e.pon('CTAB', self._ficha(e.CELN))
        self._lee_ficha()
        e.pon('BJXS', e.lee(e.CTAB + 13))
        e.pon('BJYS', e.lee(e.CTAB + 14))
        e.pon('BJC', 0)
        for eje, base in (('X', UU), ('Y', VV)):
            a, z = 'BJ%s0' % eje, 'BJ%s1' % eje
            e.pon(a, 2 * BQ)
            e.pon(z, 0)
            for k in range(4):
                self._bj_fijo(base + k, 16)
                e.si(ex(1 << 38) < e.BJM, lambda: (e.pon('BJC', 1),
                                                   e.pon('BJM', 0)))
                e.si(e.BJS, lambda: e.pon('BJM', ex(BQ) - e.BJM),
                     lambda: e.pon('BJM', e.BJM + BQ))
                self._min(a, self._c(a), e.BJM)
                self._max(z, self._c(z), e.BJM)
        # baldosas que no se pisen
        e.pon('BJOK', (1 - e.BJC) * (0 < e.BJXS) * (0 < e.BJYS)
              * (e.JBX <= e.LSX) * (e.JBY <= e.LSY))

        def dentro():
            for eje, i0, paso, lado in (('X', 'BJI0', e.BJXS, e.JBX),
                                        ('Y', 'BJJ0', e.BJYS, e.JBY)):
                a, z = 'BJ%s0' % eje, 'BJ%s1' % eje
                for n in (a, z):
                    e.pon(n, self._c(n) + paso * MUCHAS - self._c('J%s0' % eje))
                e.pon('BJU', e.JD // (1 << 17) + 1)
                e.si(e.BJCHI * (self._c(a) + e.BJU * 2 < self._c(z)),
                     lambda a=a, z=z: (e.pon(a, self._c(a) + e.BJU),
                                       e.pon(z, self._c(z) - e.BJU)))
                e.pon(i0, self._c(a) // paso)
                e.si(1 - igual(self._c(i0), self._c(z) // paso),
                     lambda: e.pon('BJOK', 0))
                n0, n1 = 'BJN%s0' % eje, 'BJN%s1' % eje
                e.pon(n0, (self._c(a) % paso) * (1 << 20) // e.JD + self.B - 2)
                e.pon(n1, (self._c(z) % paso) * (1 << 20) // e.JD + self.B + 3)
                e.si((self._c(n0) < self.B) + (lado + self.B < self._c(n1)),
                     lambda: e.pon('BJOK', 0))
        e.si(e.BJOK, dentro)

    def _que_lo_tapa(self):
        """BJHIJ = 1 + el patrón que tapa lo que se ve y no tiene nada encima.
        BJDEB = hay algo debajo de él; BJOPA = lo tapa un color, o él.
        BJOK = 0 si algo lo pinta a medias"""
        e = self.e
        e.pon('BJDEB', 0)
        e.pon('BJPON', 0)
        e.pon('LDE', e.LP)

        def trazo():
            e.pon('BJTIP', e.lee(e.LDE + 1))
            e.pon('BJG', 0)
            e.si(igual(e.BJTIP, 2), lambda: e.pon('BJG', e.lee(e.LDE + 5) + 1))
            e.pon('BJW', 1 << 20)
            e.pon('BJPAR', 0)
            e.pon('BASE', e.LDE + self.FICHA)
            e.pon('IS', 0)
            e.mientras((e.IS < e.lee(e.LDE + 4)) * e.BJOK, segmento)

            def dentro():
                # un recorte no cambia lo que hay; un relleno, sí
                e.si(igual(e.BJTIP, 1), lambda: e.si(
                    igual(e.lee(e.LDE + 15), 255), tapa,
                    lambda: e.pon('BJOK', 0)))

            def tapa():
                e.pon('BJT', e.lee(e.LDE + 3))
                e.pon('BJHIJ', 0)
                e.pon('BJOPA', 1)
                e.pon('BJDEB', e.BJPON)
                e.pon('BJPON', 1)

                def hijo():
                    e.pon('BJOPA', 0)
                    e.pon('BJT', e.BJT - self.HIJO)
                    # solo los que traen su color
                    e.si(igual(e.lee(self._ficha(e.BJT) + 12), 1),
                         lambda: e.pon('BJHIJ', e.BJT + 1))
                e.si(ex(self.HIJO - 1) < e.BJT, hijo)
            e.si(igual(e.lee(e.LDE + 2), 2), lambda: e.pon('BJT', e.BJPAR),
                 lambda: e.pon('BJT', 1 - igual(e.BJW, 1 << 20)))
            e.si(1 - igual(e.BJTIP, 2), lambda: e.si(e.BJT, dentro, lambda: e.si(
                igual(e.BJTIP, 3), lambda: e.pon('BJOK', 0))))
            e.pon('LDE', e.lee(e.LDE))

        def segmento():
            self._carga(e.IS)
            e.pon('IS', e.IS + 1)
            e.pon('BJTOC', 1)
            for c in 'XY':
                self._min('BJU', self._c(c + '0'), self._c(c + '1'))
                self._max('BJV', self._c(c + '0'), self._c(c + '1'))
                e.si((e.BJV + e.BJG < self._c('BJN%s0' % c))
                     + (self._c('BJN%s1' % c) + e.BJG < e.BJU),
                     lambda: e.pon('BJTOC', 0))
            recto = igual(e.X0, e.X1) + igual(e.Y0, e.Y1)

            def lado():
                """BJA = esquinas a un lado de la recta"""
                e.pon('BJA', 0)
                for x in (e.BJNX0 - e.BJG, e.BJNX1 + e.BJG):
                    for y in (e.BJNY0 - e.BJG, e.BJNY1 + e.BJG):
                        cruz(x, y)
                        e.pon('BJA', e.BJA + (e.N < e.P))
                e.si(igual(e.BJA, 0) + igual(e.BJA, 4),
                     lambda: e.pon('BJTOC', 0))
            e.si(e.BJTOC * igual(recto, 0), lado)
            # y la punta de un inglete cerca
            e.si(e.BJG * igual(recto, 0), punta)
            e.si(e.BJTOC, lambda: e.pon('BJOK', 0))
            # vueltas, desde la esquina hacia la derecha
            y = e.BJNY0
            e.pon('BJU', (e.Y0 <= y) * (y < e.Y1))
            e.pon('BJV', (e.Y1 <= y) * (y < e.Y0))
            e.si(e.BJU + e.BJV, vuelta)

        def punta():
            for k in '01':
                e.pon('BJA', e.BJG * 5)
                e.si((self._c('X' + k) < e.BJNX1 + e.BJA)
                     * (e.BJNX0 < self._c('X' + k) + e.BJA)
                     * (self._c('Y' + k) < e.BJNY1 + e.BJA)
                     * (e.BJNY0 < self._c('Y' + k) + e.BJA),
                     lambda: e.pon('BJTOC', 1))

        def cruz(x, y):
            """P, N: (X1-X0)(y-Y0) - (Y1-Y0)(x-X0), en dos sumas"""
            e.pon('BJL', x)
            e.pon('BJR', y)
            e.pon('P', e.X1 * e.BJR + e.X0 * e.Y0)
            e.pon('P', e.P + e.Y1 * e.X0 + e.Y0 * e.BJL)
            e.pon('N', e.X1 * e.Y0 + e.X0 * e.BJR)
            e.pon('N', e.N + e.Y1 * e.BJL + e.Y0 * e.X0)

        def vuelta():
            cruz(e.BJNX0, e.BJNY0)
            # la cruza a la derecha del punto
            e.pon('BJT', e.BJU * (e.N < e.P) + e.BJV * (e.P < e.N))

            def si():
                e.pon('BJPAR', 1 - e.BJPAR)
                e.pon('BJW', e.BJW + e.BJU - e.BJV)
            e.si(e.BJT, si)
        e.mientras((e.LDE < e.LFIN) * e.BJOK, trazo)
