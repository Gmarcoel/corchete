"""Caminos leídos de corrido.

El lector del contenido da una vuelta entera de su bucle por cada octeto, y en
un dibujo vectorial casi todos son números de `m`, `l`, `c`...  Esto lee, desde
un sitio limpio (entre operadores), todas las órdenes de camino seguidas que
encuentre, las pasa a píxeles y las entrega al pintor.

Una orden cuenta solo si está completa: sus operandos justos, sin nada raro, y
el octeto que la sigue a la vista.  A la primera que no lo esté se para donde
empezaba y la lee el camino de siempre, así que aquí no hay que saber de nada
más ni decidir qué se hace con lo mal escrito.

Pintar repite: un `f` o un `S` que vaya detrás de otro igual, sin nada entre
medias más que caminos, usa el color, el ancho y el recorte del anterior, que se
guardaron al pintarlo (`apunta`).  Cualquier otra orden los olvida, salvo las
que cambian un color RGB de relleno por otro: `rg`, y `/DeviceRGB cs` con su
`sc` o `scn`, que dejan lo mismo.

De las demás órdenes se leen aquí los operandos y se dejan apilados; si la orden
es de dos letras, se salta la primera cuando no hace nada por sí sola.  Al bucle
le queda la última letra.  Las cadenas se copian enteras a su sitio.  Dentro del
array de un `TJ` se para en cada número y en cada cadena, que hay que atenderlos.

Vive en el pintor.  Las cuentas de los puntos son las de geometria.py, con los
mismos nombres detrás de un prefijo.
"""
from geometria import CTM, OPS, PUNTOS, UNO, Geometria
from puro import ex, igual

P = 'W_'
PROPIAS = (OPS + CTM + ['P', 'N', 'T', 'U', 'A1', 'B1', 'XS', 'XM', 'YS', 'YM',
                        'NW0S', 'NW0M', 'PXW', 'PTW', 'PXH', 'PTH', 'DG', 'FR',
                        'NG', 'DN', 'DD', 'CUXS', 'CUXM', 'CUYS', 'CUYM'])
# lo que el lector pone antes de pintar: lo común, lo del relleno y lo del trazo
COMUN = ['MODO', 'MSK', 'USO', 'NIVEL', 'CLN', 'CX0', 'CY0', 'CX1', 'CY1']
DEL_RELLENO = ['RR', 'RG', 'RB', 'RA']
DEL_TRAZO = ['TR', 'TG', 'TB', 'TA', 'REMATE', 'UNION', 'INGLETE', 'ANCHO',
             'GRAIZ', 'GPXW', 'GPTW', 'GFORA', 'GFORB']
G = 'RG_'

CELDAS = [P + n for n in PROPIAS] + [
    'RO%d%s' % (i, c) for i in range(6) for c in 'SM'] + [
    G + n for n in COMUN + DEL_RELLENO + DEL_TRAZO] + [
    'RPP', 'RPQ',               # valen el último relleno y el último trazo
    'RPZ', 'RPY',               # toca pintar: 1 relleno, 2 trazo; ya se pintó
    'RPR',                      # otra pasada
    'RPE', 'RPW',               # el relleno es RGB; ha cambiado de color
    'RPB', 'RPN',               # entra: índice del primer octeto y cuántos hay
    'RPL',                      # sale: octetos ya ejecutados
    'RPF',                      # y los que faltan hasta el que no se entendió
    'RPI', 'RPC', 'RPD',        # cursor, octeto y el siguiente
    'FYN', 'FYO', 'FYD', 'FYL', 'FYQ',     # formularios ya en la cinta: ver `Abiertos`
    'RPV', 'RPO', 'RPK', 'RPH',  # sigue, operandos, orden, el número lleva cifras
    'RPT',                      # dónde empieza lo que se está leyendo
    'RPU',                      # entra: a media palabra, solo vale un blanco
    'RPA', 'RPX',               # entra: en el array de un TJ, dentro de BT
    'RPJ', 'RPM',               # entra: sitio de las cadenas y cuántas caben
    'RPS', 'RPG',               # sale: octetos de la cadena + 1; hubo una orden
    'RPB1', 'RPB2',             # sale: los dos octetos de antes
    'RPE0', 'RPE1', 'RPE2',     # la orden, letra a letra
]

BLANCOS = (0, 9, 10, 12, 13, 32)
# órdenes cuya primera letra no hace nada hasta que llega la segunda
DOBLES = ('Tm Td TD Tc Tw Tz TL Tr Ts Tf T* Tj TJ cm rg RG gs cs CS sc SC sh ET '
          'Do').split()


class _Renombra:
    """El emisor del pintor visto con los nombres de geometria.py"""
    def __init__(self, e):
        self.__dict__['_e'] = e

    def _n(self, n):
        return P + n if n in PROPIAS else n

    def __getattr__(self, n):
        return getattr(self._e, self._n(n))

    def pon(self, n, v):
        self._e.pon(self._n(n), v)


class _Puntos(Geometria):
    def __init__(self, e):
        self.e = _Renombra(e)

    def _punto(self, d):
        self._a_pixel(d)        # el pintor está aquí: no hace falta empaquetar


class Rapido:
    def __init__(self, pintor):
        self.pin, self.e = pintor, pintor.e
        self.g = _Puntos(pintor.e)

    def _octeto(self):
        """RPC = el octeto del cursor, o 256 si no queda"""
        e = self.e
        e.si(e.RPI < e.RPN, lambda: e.pon('RPC', e.lee(e.RPB + e.RPI)),
             lambda: e.pon('RPC', 256))

    def _avanza(self):
        self.e.pon('RPI', self.e.RPI + 1)
        self._octeto()

    def _para(self):
        self.e.pon('RPV', 0)

    def _numero(self):
        e, g = self.e, self.g.e
        g.pon('DN', 0)
        g.pon('DD', 0)
        g.pon('NG', igual(e.RPC, 45))
        g.pon('FR', 0)
        e.pon('RPH', 0)
        e.si(igual(e.RPC, 45) + igual(e.RPC, 43), self._avanza)
        e.pon('RPK', 1)

        def otro():
            def cifra():
                g.pon('DG', e.RPC - 48)
                self.g.cifra()
                e.pon('RPH', 1)
                self._avanza()

            def punto():
                e.si(igual(e.RPC, 46) * (1 - g.FR),
                     lambda: (g.pon('FR', 1), self._avanza()),
                     lambda: e.pon('RPK', 0))
            e.si((47 < e.RPC) * (e.RPC < 58), cifra, punto)
        e.mientras(e.RPK, otro)
        for i in range(5, 0, -1):
            for c in 'SM':
                g.pon('OP%d%s' % (i, c), getattr(g, 'OP%d%s' % (i - 1, c)))
        g.mientras(g.DD < 8, lambda: (g.pon('DN', g.DN * 10),
                                      g.pon('DD', g.DD + 1)))
        g.pon('OP0M', g.DN)
        g.pon('OP0S', g.NG * (0 < g.DN))
        e.pon('RPO', e.RPO + 1)
        # sin cifras, con signo o punto pegados detrás, o de más
        for k in (43, 45, 46):
            e.si(igual(e.RPC, k), lambda: e.pon('RPH', 0))
        # al final de lo que hay puede faltarle un trozo
        e.si(igual(e.RPC, 256), lambda: e.pon('RPH', 0))
        e.si(1 - e.RPH, lambda: (self._quita(), self._para()),
             lambda: e.si(e.RPA, lambda: (e.pon('RPT', e.RPI), self._para())))

    def _es_blanco(self, c, d):
        e = self.e
        e.pon(d, 0)
        for k in BLANCOS:
            e.si(igual(getattr(e, c), k), lambda: e.pon(d, 1))

    def _prefijo(self):
        """Una orden de otros: se salta lo que no hace nada por sí solo"""
        e = self.e

        def mira():
            for i in range(3):
                e.pon('RPE%d' % i, e.lee(e.RPB + e.RPT + i))
            self._es_blanco('RPE2', 'RPD')
            e.pon('RPK', 0)
            for a in dict.fromkeys(x[0] for x in DOBLES):
                def con(a=a):
                    for x in DOBLES:
                        if x[0] == a:
                            e.si(igual(e.RPE1, ord(x[1])),
                                 lambda: e.pon('RPK', 1))
                e.si(igual(e.RPE0, ord(a)), con)
            e.si(e.RPD * e.RPK, lambda: (
                e.pon('RPB1', e.RPE0), e.pon('RPT', e.RPT + 1),
                e.pon('RPI', e.RPT)))
        e.si(e.RPT + 2 < e.RPN, mira)

    def _cadena(self):
        """Entre paréntesis, tal cual; con algo raro la lee el otro"""
        e = self.e
        e.pon('RPD', 0)
        e.pon('RPK', 1)
        self._avanza()

        def guarda():
            e.si(e.RPD < e.RPM,
                 lambda: (e.escribe(e.RPJ + e.RPD, e.RPC),
                          e.pon('RPD', e.RPD + 1), self._avanza()),
                 lambda: (e.pon('RPK', 0), e.pon('RPC', 0)))

        def otro():
            def barra():
                self._avanza()
                e.pon('RPK', igual(e.RPC, 40) + igual(e.RPC, 41)
                      + igual(e.RPC, 92))
                e.si(e.RPK, guarda)
            e.si(igual(e.RPC, 92), barra, lambda: e.si(
                igual(e.RPC, 40) + igual(e.RPC, 41) + igual(e.RPC, 256),
                lambda: e.pon('RPK', 0), guarda))
        e.mientras(e.RPK, otro)
        self._cierra(41)

    def _cifra_hexa(self):
        """RPH = lo que vale el octeto, o 16"""
        e = self.e
        e.pon('RPH', 16)
        e.si((47 < e.RPC) * (e.RPC < 58), lambda: e.pon('RPH', e.RPC - 48))
        e.si((64 < e.RPC) * (e.RPC < 71), lambda: e.pon('RPH', e.RPC - 55))
        e.si((96 < e.RPC) * (e.RPC < 103), lambda: e.pon('RPH', e.RPC - 87))

    def _hexa(self):
        e = self.e
        e.pon('RPD', 0)
        e.pon('RPK', 1)
        self._avanza()

        def par():
            self._cifra_hexa()

            def segunda():
                e.pon('RPE0', e.RPH)
                self._avanza()
                self._cifra_hexa()
                e.si((e.RPH < 16) * (e.RPD < e.RPM), lambda: (
                    e.escribe(e.RPJ + e.RPD, e.RPE0 * 16 + e.RPH),
                    e.pon('RPD', e.RPD + 1), self._avanza()),
                    # un número impar de cifras, o un blanco en medio
                    lambda: (e.pon('RPK', 0), e.pon('RPC', 0)))
            e.si(e.RPH < 16, segunda, lambda: e.pon('RPK', 0))
        e.mientras(e.RPK, par)
        self._cierra(62)

    def _cierra(self, k):
        """La cadena vale si ha acabado con su cierre y algo la sigue"""
        e = self.e
        e.pon('RPK', igual(e.RPC, k))
        e.si(e.RPK, self._avanza)
        e.si(e.RPK * (e.RPC < 256),
             lambda: (e.pon('RPS', e.RPD + 1),
                      e.si(e.RPA, lambda: (e.pon('RPT', e.RPI),
                                           self._para()))),
             self._para)

    def _orden(self):
        """Una letra: RPK = la orden, si es de camino y está completa"""
        e, g = self.e, self.g
        e.pon('RPK', 0)
        e.pon('RPH', 0)

        def color():
            e.pon('RPK', 10)
            e.pon('RPH', 3)

        def espacio():
            def tras_s():
                self._avanza()

                def tras_c():
                    color()
                    e.pon('RPD', e.RPI + 1)
                    e.si(e.RPD < e.RPN, lambda: e.si(
                        igual(e.lee(e.RPB + e.RPD), ord('n')), self._avanza))
                e.si(igual(e.RPC, ord('c')), tras_c)
            e.si(igual(e.RPC, ord('s')), tras_s)
            e.si(igual(e.RPC, ord('/')), nombre)

        def nombre():
            e.pon('RPD', 1)
            for k in b'DeviceRGB':
                e.si(e.RPD, lambda k=k: (
                    self._avanza(), e.pon('RPD', igual(e.RPC, k))))

            def blancos():
                self._avanza()
                e.pon('RPD', igual(e.RPC, 32) + igual(e.RPC, 10)
                      + igual(e.RPC, 13))
                e.mientras(e.RPD, lambda: (
                    self._avanza(),
                    e.pon('RPD', 1 + igual(e.RPC, 32) + igual(e.RPC, 10)
                          + igual(e.RPC, 13)),
                    e.pon('RPD', e.RPD - 1),
                    # detrás del blanco: `cs`
                    e.si(igual(e.RPC, ord('c')), lambda: (
                        self._avanza(),
                        e.si(igual(e.RPC, ord('s')),
                             lambda: e.pon('RPK', 11))))))
            e.si(e.RPD, blancos)
        # orden: letra, operandos y número para el pintor
        for letra, n, op in (('c', 6, 4), ('l', 2, 2), ('m', 2, 1), ('h', 0, 3),
                             ('v', 4, 6), ('y', 4, 7)):
            e.si(igual(e.RPC, ord(letra)), lambda n=n, op=op: (
                e.pon('RPK', op), e.pon('RPH', n)))
        e.si(igual(e.RPC, ord('r')), lambda: (
            self._avanza(),
            e.si(igual(e.RPC, ord('e')), lambda: (
                e.pon('RPK', 5), e.pon('RPH', 4))),
            e.si(igual(e.RPC, ord('g')) * e.RPE, color)),
            lambda: e.si(e.RPE, espacio))
        e.si(igual(e.RPC, ord('f')) * e.RPP, lambda: e.pon('RPK', 8))
        e.si(igual(e.RPC, ord('S')) * e.RPQ, lambda: e.pon('RPK', 9))
        e.si(1 - igual(e.RPO, e.RPH), lambda: e.pon('RPK', 0))

        def mira():
            # detrás, un blanco o un número; `cm`, `cs` y demás no son esto
            e.pon('RPI', e.RPI + 1)
            self._octeto()
            e.pon('RPD', (47 < e.RPC) * (e.RPC < 58))
            for k in (0, 9, 10, 12, 13, 32, 43, 45, 46):
                e.si(igual(e.RPC, k), lambda: e.pon('RPD', 1))
            e.si(1 - e.RPD, lambda: (e.pon('RPK', 0),
                                     e.pon('RPI', e.RPI - 1)))
        e.si(e.RPK, mira)

        def hace():
            e.pon('RPT', e.RPI)
            e.pon('RPO', 0)
            e.pon('RPG', 1)
            e.si(9 < e.RPK, pinta_de, lambda: e.si(
                7 < e.RPK, lambda: (e.pon('RPZ', e.RPK - 7), self._para()),
                camino))

        def pinta_de():
            # `cs` empieza en negro
            for i, n in ((2, 'RR'), (1, 'RG'), (0, 'RB')):
                m = getattr(g.e, 'OP%dM' % i)
                e.pon(G + n, 0)
                e.si(igual(e.RPK, 10) * (1 - getattr(g.e, 'OP%dS' % i)),
                     lambda n=n, m=m: e.si(
                         m < UNO,
                         lambda: e.pon(G + n, (m * 255 + UNO // 2) // UNO),
                         lambda: e.pon(G + n, 255)))
            e.pon('RPW', 1)

        def camino():
            e.si(igual(e.RPK, 4), g.tres)
            e.si((0 < e.RPK) * (e.RPK < 3), g.uno)
            e.si(igual(e.RPK, 5), g.rectangulo)

            def dos():
                g._par('M', ['OP3'], ['OP2'])
                g._par('O', ['OP1'], ['OP0'])
                # v: M ya es el segundo control; y: el segundo es el final
                for c in ('XS', 'XM', 'YS', 'YM'):
                    e.si(igual(e.RPK, 6),
                         lambda c=c: e.pon('N' + c, getattr(e, 'M' + c)),
                         lambda c=c: e.pon('N' + c, getattr(e, 'O' + c)))
                g._actual()
                e.si(igual(e.RPK, 7), lambda: e.pon('RPK', 4))
            e.si(5 < e.RPK, dos)
            e.pon('OP', e.RPK)
            self.pin.orden()
            e.si(e.VPIDE, self._para)
        e.si(e.RPK, hace, lambda: (self._para(), self._prefijo()))

    def _copia(self, nombres, guarda):
        for n in nombres:
            a, b = (G + n, n) if guarda else (n, G + n)
            self.e.pon(a, getattr(self.e, b))

    def apunta(self):
        """Se va a pintar: guarda con qué, por si se repite"""
        e = self.e
        self._copia(COMUN, True)
        e.si(e.RELLENA, lambda: (self._copia(DEL_RELLENO, True),
                                 e.pon('RPP', 1)))
        e.si(e.TRAZA, lambda: (self._copia(DEL_TRAZO, True),
                               e.pon('RPQ', 1)))

    def _repite(self):
        e = self.e
        self._copia(COMUN, False)
        for n in ('PAR', 'RECORTA', 'RELLENA', 'TRAZA'):
            e.pon(n, 0)
        e.si(igual(e.RPZ, 1),
             lambda: (self._copia(DEL_RELLENO, False), e.pon('RELLENA', 1)),
             lambda: (self._copia(DEL_TRAZO, False), e.pon('TRAZA', 1)))
        self.pin.ejecuta()
        e.pon('RPY', 1)
        e.pon('RPR', 1)

    def corre(self):
        e = self.e
        for n in ('RPI', 'RPT', 'RPO', 'RPY', 'RPW', 'RPS', 'RPG'):
            e.pon(n, 0)
        for n in ('RPB1', 'RPB2'):
            e.pon(n, 32)
        e.pon('RPR', 1)

        def pasada():
            e.pon('RPR', 0)
            e.pon('RPZ', 0)
            self._lee()
            e.si(e.RPZ, self._repite)
        e.mientras(e.RPR, pasada)
        # el que no se entendió también se salta: hasta ahí no se vuelve a probar
        e.pon('RPL', e.RPT)
        e.pon('RPF', e.RPI + 1 - e.RPL)
        e.si(e.RPA * (e.RPO + e.RPS), lambda: e.pon('RPF', 0))
        e.pon('RPR', e.RPO)
        self._devuelve()

    def _lee(self):
        e = self.e
        e.pon('RPV', 1)
        self._octeto()

        def entra():
            self._es_blanco('RPC', 'RPV')
            e.pon('RPU', 0)
        e.si(e.RPU, entra)

        def reparte():
            e.pon('RPT', e.RPI)
            e.pon('RPD', (47 < e.RPC) * (e.RPC < 58) + igual(e.RPC, 43)
                  + igual(e.RPC, 45) + igual(e.RPC, 46))

            def otra_cosa():
                e.pon('RPD', 0)
                for k in (0, 9, 10, 12, 13, 32):
                    e.si(igual(e.RPC, k), lambda: e.pon('RPD', 1))

                def no_blanco():
                    e.si(igual(e.RPC, 40) * e.RPX, self._cadena,
                         lambda: e.si(igual(e.RPC, 60) * e.RPX, self._hexa,
                                      sin_cadena))

                def sin_cadena():
                    e.si(e.RPA, self._para, lambda: e.si(
                        igual(e.RPC, 37), comentario, self._orden))
                e.si(e.RPD, self._avanza, no_blanco)

            def comentario():
                e.pon('RPD', 1)
                e.mientras(e.RPD, lambda: (
                    self._avanza(),
                    e.pon('RPD', (e.RPC < 256) * (1 - igual(e.RPC, 10))
                          * (1 - igual(e.RPC, 13)))))
            e.si(e.RPD, lambda: e.si(e.RPO < 6, self._numero, self._para),
                 otra_cosa)
            e.si(igual(e.RPC, 256), self._para)
        e.mientras(e.RPV, reparte)

    def _devuelve(self):
        e = self.e

        # la pila, como estaba antes de los operandos que se van a releer: una
        # orden a la que le falte alguno usa los de la anterior
        for i in range(6):
            for c in 'SM':
                e.pon('RO%d%s' % (i, c), getattr(self.g.e, 'OP%d%s' % (i, c)))
        e.mientras(e.RPO, self._quita)

    def _quita(self):
        e = self.e
        for i in range(5):
            for c in 'SM':
                self.g.e.pon('OP%d%s' % (i, c),
                             getattr(self.g.e, 'OP%d%s' % (i + 1, c)))
        e.pon('RPO', e.RPO - 1)

    def saca(self):
        """El siguiente operando apilado, del más viejo al último: RPE0 y RPE1
        son su signo y su magnitud; RPE2 y RPH, su parte entera y su centésima"""
        e = self.e
        e.pon('RPR', e.RPR - 1)
        for i in range(6):
            e.si(igual(e.RPR, i), lambda i=i: (
                e.pon('RPE0', getattr(e, 'RO%dS' % i)),
                e.pon('RPE1', getattr(e, 'RO%dM' % i))))
        e.pon('RPE2', e.RPE1 // UNO)
        e.pon('RPH', e.RPE1 // (UNO // 100) % 100)
        e.si(9999999 < e.RPE2, lambda: e.pon('RPE2', 9999999))


class Abiertos:
    """Contenidos de formularios que siguen enteros en la cinta.

    Cada formulario abierto se descomprime detrás del que lo llama, así que un
    grupo que repite el mismo dibujo lo descomprime siempre en el mismo sitio.
    Se apunta por nivel qué hay (objeto, dónde y cuánto); escribir en un nivel
    pisa ese y los de dentro, que se olvidan.
    """
    CAMPOS = 4

    def __init__(self, pintor, tabla, niveles):
        self.e, self.T, self.n = pintor.e, tabla, niveles

    def _sitio(self):
        self.e.pon('FYQ', self.e.FYN * self.CAMPOS + self.T)

    def busca(self):
        """FYL = octetos + 1 si el objeto FYO está en FYD en el nivel FYN"""
        e = self.e
        self._sitio()
        e.pon('FYL', 0)
        e.si(igual(e.lee(e.FYQ), e.FYO), lambda: e.si(
            igual(e.lee(e.FYQ + 1), e.FYD),
            lambda: e.pon('FYL', e.lee(e.FYQ + 2))))

    def olvida(self):
        """Lo del nivel FYN y los de dentro"""
        e = self.e
        self._sitio()
        e.mientras(e.FYQ < self.T + self.CAMPOS * self.n, lambda: (
            e.escribe(e.FYQ + 2, 0), e.pon('FYQ', e.FYQ + self.CAMPOS)))

    def apunta(self):
        """FYL octetos del objeto FYO en FYD"""
        e = self.e
        self._sitio()
        e.escribe(e.FYQ, e.FYO)
        e.escribe(e.FYQ + 1, e.FYD)
        e.escribe(e.FYQ + 2, e.FYL + 1)
