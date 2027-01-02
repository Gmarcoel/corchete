"""Mallas de sombreado (ShadingType 4 a 7) rasterizadas en Brainfuck estándar.

Lee el flujo ya descomprimido, saca triángulos y deja una celda por píxel:
0 = la malla no lo toca; si no, 1 + R + 256 G + 65536 B, o 1 + t (0..65535)
cuando el color sale después de un solo número: con /Function o en un espacio de
un componente.

Las coordenadas van en 1/256 de píxel sumando B, como en el pintor.  Todo es sin
signo: lo que resta se acumula aparte (MLMAS/MLMEN) y lo interpolado se calcula
como media ponderada, que nunca baja de cero.
"""
import tintas
from puro import ex, igual

B = 1 << 24             # sesgo: 65536 píxeles a cada lado
LADO_PARCHE = 24        # subdivisiones como mucho por lado de un parche

# El flujo llega por trozos: ver `trozo`.
MAX_DATOS = 3_000_000
VENTANA = 32_768        # lo que el descompresor puede volver a mirar
MAX_ELEMENTO = 512      # octetos de un vértice o un parche, y de sobra
MAX_FILA = 400_000      # celdas para la fila anterior de vértices
MAX_PIXELES = 1_000_000

ENTRADAS = [
    'MLTIPO', 'MLNC', 'MLFN',       # 4..7, componentes, 1 si hay /Function
    'MLBF', 'MLBC', 'MLBK',         # bits de marca, coordenada y componente
    'MLVPR',                        # vértices por fila (tipo 5)
    'MLFIN',                        # bytes de datos que hay
    'MLACAB',                       # 1 si ya no vendrán más
    # píxel = A + u*Ux + v*Vx, con u y v en 0..1: signo y magnitud en 1/65536
    *(n + s for n in ('MLAX', 'MLUX', 'MLVX', 'MLAY', 'MLUY', 'MLVY')
      for s in 'SM'),
    *('MLD%d' % i for i in range(8)),   # /Decode de cada componente, 0..65280
    # el color lo da quien llama, vértice a vértice: si es así, y el que da
    'MLAN', 'MLKR', 'MLKG', 'MLKB',
]
SALIDAS = ['MLPIDE']        # falta un color: sus componentes, en las entradas
_VERT = ('X', 'Y', 'R', 'G', 'B')
VERTICES = ['ML%s%s' % (v, k) for v in ('N', 'A', 'I', 'U', 'L', 'P', 'Q', 'S')
            for k in _VERT]
INTERNAS = [
    'MLPOS', 'MLBYTE', 'MLQUE', 'MLEOF', 'MLVAL', 'MLCNT', 'MLFLAG', 'MLSIG',
    'MLU', 'MLV', 'MLMAS', 'MLMEN', 'MLC0', 'MLC1', 'MLC2', 'MLC3', 'MLMAX',
    *('MLTP%d' % i for i in range(6)),
    'MLNV', 'MLJ', 'MLFILA', 'MLT', 'MLK', 'MLI',
    'MLY', 'MLYF', 'MLYC', 'MLX', 'MLXF', 'MLXC', 'MLIDX', 'MLNUM', 'MLDEN',
    'MLEX', 'MLER', 'MLEG', 'MLEB', 'MLFX', 'MLFR', 'MLFG', 'MLFB',
    'MLCR', 'MLCG', 'MLCB', 'MLPU', 'MLPV', 'MLLADO', 'MLQ', 'MLW', 'MLREST',
    'MLTOPE',
    # colores del elemento ya sabidos, los que lleva, y por cuál se va
    'MLKN', 'MLKT', 'MLKI',
]
CELDAS = ENTRADAS + SALIDAS + VERTICES + INTERNAS

# (fila, columna) de cada punto de control en el orden en que viene en el flujo
ORDEN = [(0, 0), (0, 1), (0, 2), (0, 3), (1, 3), (2, 3), (3, 3), (3, 2),
         (3, 1), (3, 0), (2, 0), (1, 0), (1, 1), (1, 2), (2, 2), (2, 1)]
# puntos interiores del tipo 6 a partir del contorno: (6 de, 3 de, 4 de, 2 de, 1 de)
_IDX = {p: k for k, p in enumerate(ORDEN)}


def _interior(i, j):
    """Fórmula de Coons para el punto (i, j) con i, j en {1, 2}."""
    a, b = (0, 3) if i == 1 else (3, 0)
    c, d = (0, 3) if j == 1 else (3, 0)
    k = _IDX
    return ([(6, k[a, j]), (6, k[i, c]), (3, k[b, j]), (3, k[i, d])],
            [(4, k[a, c]), (2, k[a, d]), (2, k[b, c]), (1, k[b, d])])


class Malla:
    """Métodos que se emiten con el emisor `e`; `base` es el índice de la arena."""

    entradas = 0            # VE de funcion_bf.py, para el emisor `e`

    def __init__(self, e, base, ancho='W', alto='H'):
        self.e = e
        self.W, self.H = getattr(e, ancho), getattr(e, alto)
        self.DATOS = base
        self.FILA = self.DATOS + MAX_DATOS
        self.PX = self.FILA + MAX_FILA
        self.PY = self.PX + 16
        self.PC = self.PY + 16          # 4 colores x 3
        self.VIEJO = self.PC + 12       # copia del parche anterior
        self.SUYOS = self.VIEJO + 44    # los 4 colores que da quien llama
        self.PIX = self.SUYOS + 12
        self.FIN = self.PIX + MAX_PIXELES

    def _v(self, v, k):
        return getattr(self.e, 'ML' + v + k)

    def _copia_v(self, dst, src):
        for k in _VERT:
            self.e.pon('ML%s%s' % (dst, k), self._v(src, k))

    # --- flujo de bits, el más significativo primero ---
    def _lee(self, bits):
        """MLVAL = siguiente entero de `bits` bits; MLEOF = 1 si no quedan"""
        e = self.e
        e.pon('MLVAL', 0)
        e.pon('MLCNT', bits)

        def trozo():
            def octeto():
                e.si(e.MLPOS < e.MLFIN,
                     lambda: e.pon('MLBYTE', e.lee(e.MLPOS + self.DATOS)),
                     lambda: (e.pon('MLBYTE', 0), e.pon('MLEOF', 1)))
                e.pon('MLPOS', e.MLPOS + 1)
                e.pon('MLQUE', 8)
            e.si(igual(e.MLQUE, 0), octeto)

            def entero():
                e.pon('MLVAL', e.MLVAL * 256 + e.MLBYTE)
                e.pon('MLQUE', 0)
                e.pon('MLCNT', e.MLCNT - 8)

            def bit():
                e.pon('MLT', ex(127) < e.MLBYTE)
                e.pon('MLVAL', e.MLVAL * 2 + e.MLT)
                e.pon('MLBYTE', e.MLBYTE * 2 % 256)
                e.pon('MLQUE', e.MLQUE - 1)
                e.pon('MLCNT', e.MLCNT - 1)
            e.si(igual(e.MLQUE, 8) * (ex(7) < e.MLCNT), entero, bit)
        e.mientras(e.MLCNT, trozo)

    def _potencia(self, bits):
        """MLMAX = 2**bits - 1"""
        e = self.e
        e.pon('MLMAX', 0)
        e.pon('MLCNT', bits)
        e.mientras(e.MLCNT, lambda: (e.pon('MLMAX', e.MLMAX * 2 + 1),
                                     e.pon('MLCNT', e.MLCNT - 1)))

    def _lee_punto(self):
        """MLNX, MLNY = siguiente punto en píxeles"""
        e = self.e
        for n in ('MLU', 'MLV'):
            self._lee(e.MLBC)
            # más de 24 bits no caben en las multiplicaciones
            e.si(ex(24) < e.MLBC, lambda: (
                e.pon('MLREST', e.MLBC - 24),
                e.mientras(e.MLREST, lambda: (
                    e.pon('MLVAL', e.MLVAL // 2),
                    e.pon('MLREST', e.MLREST - 1)))))
            e.pon(n, e.MLVAL)
        e.si(ex(24) < e.MLBC, lambda: e.pon('MLMAX', (1 << 24) - 1),
             lambda: self._potencia(e.MLBC))
        for eje in 'XY':
            e.pon('MLMAS', 0)
            e.pon('MLMEN', 0)
            for t, factor in (('A', None), ('U', 'MLU'), ('V', 'MLV')):
                s = getattr(e, 'ML%s%sS' % (t, eje))
                m = getattr(e, 'ML%s%sM' % (t, eje))
                val = m if factor is None else (
                    m * getattr(e, factor) // e.MLMAX)
                e.pon('MLT', val)
                e.si(s, lambda: e.pon('MLMEN', e.MLMEN + e.MLT),
                     lambda: e.pon('MLMAS', e.MLMAS + e.MLT))
            e.pon('MLMAS', (e.MLMAS + 128) // 256 + B)
            e.pon('MLMEN', e.MLMEN // 256)
            e.si(e.MLMEN < e.MLMAS,
                 lambda eje=eje: e.pon('MLN' + eje, e.MLMAS - e.MLMEN),
                 lambda eje=eje: e.pon('MLN' + eje, 0))
            e.si(ex(2 * B) < getattr(e, 'MLN' + eje),
                 lambda eje=eje: e.pon('MLN' + eje, 2 * B))

    def _lee_color(self):
        """MLNR, MLNG, MLNB = siguiente color (0..65280), o MLNR = t (0..65535)"""
        self.e.si(self.e.MLAN, self._color_suyo, self._color_leido)

    def _color_suyo(self):
        """El que dio quien llama; los bits se saltan"""
        e = self.e
        self._salta_bits(e.MLNC * e.MLBK)
        for i, k in enumerate('RGB'):
            e.pon('MLN' + k, e.lee(e.MLKI * 3 + (self.SUYOS + i)))
        e.pon('MLKI', e.MLKI + 1)

    def _salta_bits(self, n):
        e = self.e
        e.pon('MLCNT', n)

        def salta():
            e.pon('MLT', e.MLCNT)
            e.si(ex(32) < e.MLT, lambda: e.pon('MLT', 32))
            e.pon('MLI', e.MLCNT - e.MLT)
            self._lee(e.MLT)
            e.pon('MLCNT', e.MLI)
        e.mientras(e.MLCNT, salta)

    def _falta_color(self):
        """MLPIDE = 1 si aún no se sabe algún color del elemento que empieza en
        MLPOS.  Lo lee y vuelve al principio."""
        e = self.e
        e.pon('MLKI', 0)
        e.pon('MLPV', e.MLPOS)
        e.pon('MLPU', 2)                # números de los puntos
        e.pon('MLKT', 1)
        e.pon('MLFLAG', 0)
        e.si(1 - igual(e.MLTIPO, 5), lambda: (
            self._lee(e.MLBF), e.pon('MLFLAG', e.MLVAL % 4)))

        def parche():
            e.pon('MLKT', 4)
            e.pon('MLPU', igual(e.MLTIPO, 7) * 8 + 24)
            e.si(e.MLFLAG, lambda: (e.pon('MLKT', 2),
                                    e.pon('MLPU', e.MLPU - 8)))
        e.si(ex(5) < e.MLTIPO, parche)

        def lee():
            self._salta_bits(e.MLPU * e.MLBC + e.MLKN * (e.MLNC * e.MLBK))
            self._potencia(e.MLBK)
            e.pon('MLK', 0)

            def una():
                self._lee(e.MLBK)
                e.escribe(e.MLK + self.entradas, e.MLVAL * (1 << 32) // e.MLMAX)
                e.pon('MLK', e.MLK + 1)
            e.mientras(e.MLK < e.MLNC, una)
            e.pon('MLPIDE', 1 - e.MLEOF)
        e.si(e.MLKN < e.MLKT, lee)
        e.pon('MLPOS', e.MLPV)
        e.pon('MLQUE', 0)

    def _color_leido(self):
        e = self.e
        self._potencia(e.MLBK)
        for i in range(4):
            def comp(i=i):
                self._lee(e.MLBK)
                e.pon('MLC%d' % i, (
                    getattr(e, 'MLD%d' % (2 * i)) * (e.MLMAX - e.MLVAL)
                    + getattr(e, 'MLD%d' % (2 * i + 1)) * e.MLVAL
                    + e.MLMAX // 2) // e.MLMAX)
            e.si(ex(i) < e.MLNC, comp)
        e.pon('MLNR', e.MLC0)

        def cmyk():
            for i in range(4):
                e.pon('MLC%d' % i, getattr(e, 'MLC%d' % i) // 256)
            tintas.color(e, ['MLC%d' % i for i in range(4)],
                         ('MLNR', 'MLNG', 'MLNB'),
                         ['MLTP%d' % i for i in range(6)])
            for k in 'RGB':
                e.pon('MLN' + k, getattr(e, 'MLN' + k) * 256)
        # con dos componentes son números sueltos: el color se calcula luego
        e.si(e.MLNC < 2,
             lambda: (e.pon('MLNG', e.MLC0), e.pon('MLNB', e.MLC0)),
             lambda: (e.pon('MLNG', e.MLC1), e.pon('MLNB', e.MLC2)))
        e.si(igual(e.MLNC, 4), cmyk)

    # --- triángulos ---
    def triangulo(self):
        """Pinta el triángulo P Q S (los tres se pierden)."""
        e = self.e

        def ordena(a, b):
            def cambia():
                for k in _VERT:
                    e.pon('MLT', self._v(a, k))
                    e.pon('ML%s%s' % (a, k), self._v(b, k))
                    e.pon('ML%s%s' % (b, k), e.MLT)
            e.si(self._v(b, 'Y') < self._v(a, 'Y'), cambia)
        ordena('P', 'Q')
        ordena('Q', 'S')
        ordena('P', 'Q')

        def primera(v):
            """primer píxel cuyo centro no queda antes de v"""
            return lambda dst: e.si(
                v <= B + 128, lambda: e.pon(dst, 0),
                lambda: e.pon(dst, (v - (B + 128) + 255) // 256))
        primera(e.MLPY)('MLY')
        primera(e.MLSY)('MLYF')
        e.si(self.H < e.MLYF, lambda: e.pon('MLYF', self.H))

        def arista(a, b, sal):
            """interpola a-b en MLYC; los vértices van siempre de arriba abajo,
            así que dos triángulos vecinos sacan la misma x en su arista"""
            e.pon('MLNUM', e.MLYC - self._v(a, 'Y'))
            e.pon('MLDEN', self._v(b, 'Y') - self._v(a, 'Y'))
            for k in 'XRGB':
                e.pon('ML%s%s' % (sal, k), (
                    self._v(a, k) * (e.MLDEN - e.MLNUM)
                    + self._v(b, k) * e.MLNUM) // e.MLDEN)

        def fila():
            e.pon('MLYC', e.MLY * 256 + (B + 128))
            arista('P', 'S', 'E')
            e.si(e.MLYC < e.MLQY, lambda: arista('P', 'Q', 'F'),
                 lambda: arista('Q', 'S', 'F'))

            def cambia():
                for k in 'XRGB':
                    e.pon('MLT', getattr(e, 'MLE' + k))
                    e.pon('MLE' + k, getattr(e, 'MLF' + k))
                    e.pon('MLF' + k, e.MLT)
            e.si(e.MLFX < e.MLEX, cambia)
            primera(e.MLEX)('MLX')
            primera(e.MLFX)('MLXF')
            e.si(self.W < e.MLXF, lambda: e.pon('MLXF', self.W))
            e.pon('MLIDX', e.MLY * self.W + e.MLX + self.PIX)
            e.pon('MLDEN', e.MLFX - e.MLEX)

            def pixel():
                e.pon('MLNUM', e.MLX * 256 + (B + 128) - e.MLEX)

                def en(k):
                    return (getattr(e, 'MLE' + k) * (e.MLDEN - e.MLNUM)
                            + getattr(e, 'MLF' + k) * e.MLNUM)
                e.pon('MLCR', en('R') // e.MLDEN)

                def rgb():
                    e.pon('MLCG', (en('G') // e.MLDEN + 128) // 256)
                    e.pon('MLCB', (en('B') // e.MLDEN + 128) // 256)
                    e.pon('MLCR', (e.MLCR + 128) // 256
                          + (e.MLCB * 256 + e.MLCG) * 256)
                e.si(1 - e.MLFN, rgb)
                e.escribe(e.MLIDX, e.MLCR + 1)
                e.pon('MLIDX', e.MLIDX + 1)
                e.pon('MLX', e.MLX + 1)
            e.mientras(e.MLX < e.MLXF, pixel)
            e.pon('MLY', e.MLY + 1)
        e.mientras(e.MLY < e.MLYF, fila)

    # --- retícula: vértices por filas (tipo 5 y parches subdivididos) ---
    def _vertice_reticula(self):
        """Añade N a la retícula de MLVPR columnas; MLNV cuenta vértices."""
        e = self.e
        e.pon('MLJ', e.MLNV % e.MLVPR)
        e.pon('MLFILA', e.MLJ * 5 + self.FILA)
        for i, k in enumerate(_VERT):
            e.pon('MLU' + k, e.lee(e.MLFILA + i))
            e.escribe(e.MLFILA + i, self._v('N', k))

        def celda():
            for tres in (('I', 'U', 'L'), ('U', 'L', 'N')):
                for d, s in zip('PQS', tres):
                    self._copia_v(d, s)
                self.triangulo()
        def quiza():
            # diminuta y entre centros de píxel: no pinta nada
            for k in 'XY':
                e.pon('MLT', (self._v('N', k) + 127) // 256)
                s = ex(1)
                for v in 'IUL':
                    s = s * igual((self._v(v, k) + 127) // 256, e.MLT)
                e.si(s, lambda: e.pon('MLSIG', 0))
        e.pon('MLSIG', (e.MLVPR <= e.MLNV) * (ex(0) < e.MLJ))
        e.si(e.MLSIG, quiza)
        e.si(e.MLSIG, celda)
        self._copia_v('I', 'U')
        self._copia_v('L', 'N')
        e.pon('MLNV', e.MLNV + 1)

    # --- parches ---
    def _parche(self):
        """Lee un parche (tipos 6 y 7) y lo pinta como retícula."""
        e = self.e
        self._lee(e.MLBF)
        e.pon('MLFLAG', e.MLVAL % 4)
        # lo que se reutiliza del parche anterior
        def hereda():
            e.pon('MLI', 0)
            e.mientras(e.MLI < 44, lambda: (
                e.escribe(e.MLI + self.VIEJO, e.lee(e.MLI + self.PX)),
                e.pon('MLI', e.MLI + 1)))
            for i in range(4):
                e.pon('MLI', (e.MLFLAG * 3 + i) % 12)
                e.escribe(self.PX + i, e.lee(e.MLI + self.VIEJO))
                e.escribe(self.PY + i, e.lee(e.MLI + (self.VIEJO + 16)))
            for i in range(2):
                e.pon('MLI', (e.MLFLAG + i) % 4 * 3)
                for k in range(3):
                    e.escribe(self.PC + 3 * i + k,
                              e.lee(e.MLI + (self.VIEJO + 32 + k)))
        e.si(e.MLFLAG, hereda)
        e.si(e.MLFLAG, lambda: e.pon('MLK', 4), lambda: e.pon('MLK', 0))

        def punto():
            self._lee_punto()
            e.escribe(e.MLK + self.PX, e.MLNX)
            e.escribe(e.MLK + self.PY, e.MLNY)
            e.pon('MLK', e.MLK + 1)
        e.mientras(e.MLK < igual(e.MLTIPO, 7) * 4 + 12, punto)
        e.si(e.MLFLAG, lambda: e.pon('MLK', 2), lambda: e.pon('MLK', 0))

        def color():
            self._lee_color()
            for i, k in enumerate('RGB'):
                e.escribe(e.MLK * 3 + (self.PC + i), self._v('N', k))
            e.pon('MLK', e.MLK + 1)
        e.mientras(e.MLK < 4, color)
        e.pon('MLQUE', 0)
        e.si(1 - e.MLEOF, self._pinta_parche)

    def _pinta_parche(self):
        e = self.e

        def interiores():
            for i, j in ((1, 1), (1, 2), (2, 1), (2, 2)):
                mas, menos = _interior(i, j)
                for T in (self.PX, self.PY):
                    e.pon('MLMAS', 4)
                    for c, k in mas:
                        e.pon('MLMAS', e.MLMAS + e.lee(T + k) * c)
                    e.pon('MLMEN', 0)
                    for c, k in menos:
                        e.pon('MLMEN', e.MLMEN + e.lee(T + k) * c)
                    e.si(e.MLMAS < e.MLMEN, lambda: e.pon('MLMAS', e.MLMEN))
                    e.escribe(T + _IDX[i, j], (e.MLMAS - e.MLMEN) // 9)
        e.si(igual(e.MLTIPO, 6), interiores)

        # subdivisiones según lo que ocupa: una cada 8 píxeles
        e.pon('MLLADO', 0)
        for T in (self.PX, self.PY):
            e.pon('MLU', 2 * B)
            e.pon('MLV', 0)
            e.pon('MLI', 0)

            def mira(T=T):
                e.pon('MLT', e.lee(e.MLI + T))
                e.si(e.MLT < e.MLU, lambda: e.pon('MLU', e.MLT))
                e.si(e.MLV < e.MLT, lambda: e.pon('MLV', e.MLT))
                e.pon('MLI', e.MLI + 1)
            e.mientras(e.MLI < 16, mira)
            e.pon('MLT', (e.MLV - e.MLU) // 2048 + 2)
            e.si(e.MLLADO < e.MLT, lambda: e.pon('MLLADO', e.MLT))
        e.si(ex(LADO_PARCHE) < e.MLLADO, lambda: e.pon('MLLADO', LADO_PARCHE))
        e.pon('MLVPR', e.MLLADO + 1)
        e.pon('MLNV', 0)
        e.pon('MLPU', 0)

        def peso(n, i):
            """polinomio de Bernstein i de grado 3 en n / MLLADO, sin dividir"""
            m = e.MLLADO - n
            return (m * m * m, m * m * n * 3, m * n * n * 3, n * n * n)[i]

        def fila():
            e.pon('MLPV', 0)

            def columna():
                e.pon('MLNX', 0)
                e.pon('MLNY', 0)
                for i in range(4):
                    e.pon('MLQ', peso(e.MLPU, i))
                    for j in range(4):
                        e.pon('MLW', e.MLQ * peso(e.MLPV, j))
                        k = _IDX[i, j]
                        e.pon('MLNX', e.MLNX + e.lee(self.PX + k) * e.MLW)
                        e.pon('MLNY', e.MLNY + e.lee(self.PY + k) * e.MLW)
                e.pon('MLQ', e.MLLADO * e.MLLADO)
                e.pon('MLW', e.MLQ * e.MLQ * e.MLQ)
                e.pon('MLNX', e.MLNX // e.MLW)
                e.pon('MLNY', e.MLNY // e.MLW)
                for c, k in enumerate('RGB'):
                    P = self.PC + c
                    e.pon('MLN' + k, (
                        (e.lee(P) * (e.MLLADO - e.MLPV)
                         + e.lee(P + 3) * e.MLPV) * (e.MLLADO - e.MLPU)
                        + (e.lee(P + 9) * (e.MLLADO - e.MLPV)
                           + e.lee(P + 6) * e.MLPV) * e.MLPU) // e.MLQ)
                self._vertice_reticula()
                e.pon('MLPV', e.MLPV + 1)
            e.mientras(e.MLPV <= e.MLLADO, columna)
            e.pon('MLPU', e.MLPU + 1)
        e.mientras(e.MLPU <= e.MLLADO, fila)

    # --- entrada ---
    def empieza(self):
        """Vacía la tabla de píxeles.  Luego, `trozo` con cada parte del flujo."""
        e = self.e
        e.pon('MLI', self.W * self.H)
        e.mientras(e.MLI, lambda: (e.pon('MLI', e.MLI - 1),
                                   e.escribe(e.MLI + self.PIX, 0)))
        for n in ('MLPOS', 'MLQUE', 'MLEOF', 'MLNV', 'MLACAB', 'MLPIDE', 'MLKN'):
            e.pon(n, 0)

    def trozo(self):
        """Rasteriza los MLFIN octetos que hay en DATOS.

        Si no son los últimos (MLACAB = 0) deja para luego lo que no llegue a un
        elemento, pasa al principio los VENTANA finales y pone MLFIN = VENTANA.
        Con MLPIDE = 1 hay que volver a llamar, con el color en MLKR, MLKG y MLKB.
        """
        e = self.e

        def dado():
            for i, k in enumerate('RGB'):
                e.escribe(e.MLKN * 3 + (self.SUYOS + i),
                          getattr(e, 'MLK' + k) * 256)
            e.pon('MLKN', e.MLKN + 1)
            e.pon('MLPIDE', 0)
        e.si(e.MLPIDE, dado)

        def suelto():
            e.pon('MLFLAG', 0)
            e.si(igual(e.MLTIPO, 4), lambda: (
                self._lee(e.MLBF), e.pon('MLFLAG', e.MLVAL % 4)))
            self._lee_punto()
            self._lee_color()
            e.pon('MLQUE', 0)

            def libre():
                """tipo 4: MLNV vértices leídos del triángulo en curso (0..3)"""
                e.si(e.MLNV < 3, lambda: e.pon('MLFLAG', 3),
                     lambda: e.si(igual(e.MLFLAG, 3),
                                  lambda: e.pon('MLFLAG', 0)))
                # empieza otro, sigue por BC o sigue por AC
                e.si(igual(e.MLFLAG, 0), lambda: e.pon('MLNV', 0))
                e.si(igual(e.MLFLAG, 1), lambda: self._copia_v('A', 'I'))
                e.si(ex(0) < e.MLFLAG, lambda: e.si(
                    e.MLFLAG < 3, lambda: (self._copia_v('I', 'L'),
                                           e.pon('MLNV', 2))))
                for i, v in enumerate('AIL'):
                    e.si(igual(e.MLNV, i), lambda v=v: self._copia_v(v, 'N'))
                e.pon('MLNV', e.MLNV + 1)
                e.si(igual(e.MLNV, 3), lambda: (
                    self._copia_v('P', 'A'), self._copia_v('Q', 'I'),
                    self._copia_v('S', 'L'), self.triangulo()))
            e.si(1 - e.MLEOF, lambda: e.si(
                igual(e.MLTIPO, 4), libre, self._vertice_reticula))

        e.pon('MLTOPE', e.MLFIN)
        e.si(1 - e.MLACAB, lambda: e.pon('MLTOPE', e.MLFIN - MAX_ELEMENTO))

        def elemento():
            e.si(e.MLAN, self._falta_color)
            e.si(1 - e.MLPIDE, lambda: (
                e.pon('MLKN', 0), e.pon('MLKI', 0),
                e.si(e.MLTIPO < 6, suelto, self._parche)))
        e.mientras((e.MLPOS < e.MLTOPE) * (1 - e.MLEOF) * (1 - e.MLPIDE),
                   elemento)

        def corre():
            e.pon('MLT', e.MLFIN - VENTANA)
            e.pon('MLPOS', e.MLPOS - e.MLT)
            e.pon('MLI', 0)
            e.mientras(e.MLI < VENTANA, lambda: (
                e.escribe(e.MLI + self.DATOS,
                          e.lee(e.MLI + e.MLT + self.DATOS)),
                e.pon('MLI', e.MLI + 1)))
            e.pon('MLFIN', VENTANA)
        e.si((1 - e.MLACAB) * (1 - e.MLPIDE), corre)
