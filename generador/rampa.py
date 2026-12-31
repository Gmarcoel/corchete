"""Degradados axiales y radiales, píxel a píxel dentro del pintor.

Quien llama deja la caja, cómo cambian t (axial) o u y v (radial, y el /BBox) por
columna y por fila en 1/2^40, y corre `rampa_empieza` y `rampa`.  Los colores van
en una tabla de TONOS: cuando falta uno, `rampa` para con RMPFAL = 1 y el t en RMPT;
se apunta con `rampa_apunta` y se vuelve a llamar, que sigue donde estaba.
"""
from geometria import TONOS, Geometria
from puro import ex, igual

DEL_RADIAL = (['P', 'N', 'T', 'U', 'V', 'S', 'A1', 'B1', 'QA', 'QB']
              + ['RC%d' % i for i in range(6)] + ['REXT0', 'REXT1']
              + ['RH', 'RR', 'RD', 'RAS', 'RA', 'RE', 'RRAIZ', 'RCONC']
              + ['R%s%s' % (n, c) for n in ('UX', 'UY', 'DR', 'PX', 'PY', 'LX',
                                            'LY', 'X', 'B', 'Q', 'C', 'T')
                 for c in 'SM'] + ['RG', 'RF', 'RHAY'])
LINEAS = 'TUV'
DE_RAMPA = (['RMPX0', 'RMPY0', 'RMPX1', 'RMPY1',    # caja en píxeles
             'RMPRAD', 'RMPEX0', 'RMPEX1',         # es radial; /Extend
             'RMPBB', 'RMPBX0', 'RMPBX1', 'RMPBY0', 'RMPBY1',    # /BBox
             'RMPFON', 'RMPFR', 'RMPFG', 'RMPFB',   # /Background de un patrón
             'RMPR', 'RMPG', 'RMPB', 'RMPVAL',      # color que se apunta; 0: no hay
             'RMPT', 'RMPM', 'RMPFAL', 'RMPGEN', 'RMPX', 'RMPY', 'RMPI', 'RMPN', 'RMPP']
            # valor en la esquina, lo que suma cada columna y cada fila, el del
            # principio de la fila y el del píxel
            + ['RMP%s%s' % (n, c) for n in LINEAS for c in 'OXYFA']
            + ['RQ' + n for n in DEL_RADIAL])
MEDIO = 1 << 63             # corre el cero para comparar números con signo
FUERTE = 1 << 24            # en la tabla: no se pinta


class _Vista:
    """El emisor del pintor, con las celdas del radial cambiadas de nombre"""
    def __init__(self, e):
        self._e = e

    def __getattr__(self, n):
        return getattr(self._e, 'RQ' + n if n in DEL_RADIAL else n)

    def pon(self, d, v):
        self._e.pon('RQ' + d if d in DEL_RADIAL else d, v)


class _Radial:
    RUNI, RT = Geometria.RUNI, Geometria.RT
    _cero, _suma = Geometria._cero, Geometria._suma
    _resta64, _par_sm = Geometria._resta64, Geometria._par_sm
    _raiz, _radial_raiz = Geometria._raiz, Geometria._radial_raiz
    _radial_t = Geometria._radial_t
    radial_prepara, radial = Geometria.radial_prepara, Geometria.radial

    def __init__(self, e):
        self.e = _Vista(e)


class Rampa:
    def _zonas_rampa(self):
        self.TRP = self.FIN
        self.FIN += TONOS

    def rampa_empieza(self):
        e = self.e
        self.vuelca()
        self._cambia()
        self._min('RMPX1', e.RMPX1, e.W)
        self._min('RMPY1', e.RMPY1, e.H)
        # solo la franja que toca, salvo en una textura, que va en su esquina
        e.si(igual(e.GRDEN, 0), lambda: (
            self._max('RMPY0', e.RMPY0, e.FRY0),
            self._min('RMPY1', e.RMPY1, e.FRY1)))
        e.pon('RMPGEN', e.RMPGEN + 1)
        e.pon('RMPX', e.RMPX0)
        e.pon('RMPY', e.RMPY0)
        e.pon('RMPFAL', 0)
        for n in LINEAS:
            v = lambda c, n=n: getattr(e, 'RMP' + n + c)
            e.pon('RMP%sF' % n, v('O') + v('X') * e.RMPX0 + v('Y') * e.RMPY0)
            e.pon('RMP%sA' % n, v('F'))

        def radial():
            for i, c in enumerate(('REXT0', 'REXT1')):
                e.pon('RQ' + c, getattr(e, 'RMPEX%d' % i))
            _Radial(e).radial_prepara()
        e.si(e.RMPRAD, radial)

    def rampa_apunta(self):
        """El color de RMPI es RMPR RMPG RMPB, o ninguno si RMPVAL es 0"""
        e = self.e
        e.escribe(e.RMPI + self.TRP, (
            (e.RMPGEN * 2 + (1 - e.RMPVAL)) * FUERTE
            + (e.RMPB * 256 + e.RMPG) * 256 + e.RMPR))
        e.pon('RMPFAL', 0)

    def rampa(self):
        e = self.e
        e.si(e.CLN, lambda: e.pon('BCL', (e.CLN - 1) * e.NPX + self.CL))
        # donde la máscara suave es cero no hace falta ni el color
        e.pon('RMPM', 0)
        e.si(e.MSK * (1 - e.KNO), lambda: e.pon('RMPM', self._plano(e.MSK)))

        def fila():
            e.pon('I', e.RMPY * e.W + e.RMPX)
            e.mientras((e.RMPX < e.RMPX1) * (1 - e.RMPFAL), self._rampa_pixel)

            def baja():
                e.pon('RMPX', e.RMPX0)
                e.pon('RMPY', e.RMPY + 1)
                for n in LINEAS:
                    e.pon('RMP%sF' % n, getattr(e, 'RMP%sF' % n)
                          + getattr(e, 'RMP%sY' % n))
                    e.pon('RMP%sA' % n, getattr(e, 'RMP%sF' % n))
            e.si(1 - e.RMPFAL, baja)
        e.mientras((e.RMPY < e.RMPY1) * (1 - e.RMPFAL), fila)

    def _rampa_pixel(self):
        e = self.e
        e.pon('A', 255)
        e.si(e.CLN, lambda: e.pon('A', e.lee(e.BCL + e.I)))
        e.si(e.RMPM, lambda: e.pon('A', e.lee(e.RMPM + e.I) * e.A))
        e.si(e.A, self._rampa_color)

        def avanza():
            e.pon('RMPX', e.RMPX + 1)
            e.pon('I', e.I + 1)
            e.pon('RMPTA', e.RMPTA + e.RMPTX)
            e.si(e.RMPRAD + e.RMPBB, lambda: (e.pon('RMPUA', e.RMPUA + e.RMPUX),
                                            e.pon('RMPVA', e.RMPVA + e.RMPVX)))
        e.si(1 - e.RMPFAL, avanza)

    def _rampa_color(self):
        e = self.e
        e.pon('RMPN', 1)

        def en_caja():
            for v, a, b in ((e.RMPUA, e.RMPBX0, e.RMPBX1),
                            (e.RMPVA, e.RMPBY0, e.RMPBY1)):
                e.pon('T', v + MEDIO)
                e.pon('U', a + MEDIO)
                e.pon('V', b + MEDIO)
                e.pon('RMPN', e.RMPN * (1 - (e.T < e.U)) * (e.T < e.V))
        e.si(e.RMPBB, en_caja)

        def axial():
            e.pon('T', e.RMPTA + MEDIO)

            def antes():
                # hasta una unidad de 1/2^32 por debajo cuenta como cero
                e.si(e.T < MEDIO - 255, lambda: e.pon('RMPN', e.RMPEX0))
                e.pon('RMPT', 0)

            def despues():
                e.pon('RMPT', (e.T - MEDIO) // 256)
                e.si(ex(1 << 32) < e.RMPT, lambda: (e.pon('RMPT', 1 << 32),
                                                   e.pon('RMPN', e.RMPEX1)))
            e.si(e.T < MEDIO, antes, despues)

        def radial():
            e.pon('RQQA', e.RMPUA)
            e.pon('RQQB', e.RMPVA)
            _Radial(e).radial()
            e.pon('RMPN', e.RQQB)
            e.pon('RMPT', e.RQQA)
        e.si(e.RMPN, lambda: e.si(e.RMPRAD, radial, axial))

        def busca():
            e.pon('RMPI', (e.RMPT * (TONOS - 1) + (1 << 31)) // (1 << 32))
            e.pon('RMPP', e.lee(e.RMPI + self.TRP))
            e.pon('T', e.RMPP // FUERTE)

            def sabido():
                e.si(e.T % 2, lambda: e.pon('RMPN', 0))
                e.pon('COLOR', e.RMPP % FUERTE)
                e.pon('CR', e.RMPP % 256)
                e.pon('CG', e.RMPP // 256 % 256)
                e.pon('CB', e.RMPP // 65536 % 256)

            def falta():
                e.pon('RMPFAL', 1)
                e.pon('RMPN', 0)
                e.pon('RMPT', e.RMPI * (1 << 32) // (TONOS - 1))
            e.si(igual(e.T // 2, e.RMPGEN), sabido, falta)
        e.si(e.RMPN, busca)

        def fondo():
            for c in 'RGB':
                e.pon('C' + c, getattr(e, 'RMPF' + c))
            e.pon('COLOR', (e.CB * 256 + e.CG) * 256 + e.CR)
            e.pon('RMPN', 1)
        e.si((1 - e.RMPN) * e.RMPFON * (1 - e.RMPFAL), fondo)
        e.pon('A', 255)
        e.si(e.RMPN, self.compone)
