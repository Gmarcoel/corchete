"""Programas TrueType de los glifos compuestos.

Hay fuentes que guardan trazos sueltos y dejan que el programa del glifo los
estire y los ponga en su sitio.  Aquí se ejecutan a una unidad por píxel, así
que el redondeo no pasa de media unidad; lo que se mueva menos que UPM/256 es
solo ajuste a la rejilla y no se toca.

Los números con signo van con sesgo B y no salen de [0, 2^32); las componentes
de los vectores (F2.14), con sesgo V.  Un punto son cinco celdas: x e y
originales, x e y actuales, y qué ejes se han tocado.  Un índice que se sale va
a parar a un punto que no es de nadie.  Todo tiene tope: lo que lo pase deja el
glifo como estaba.
"""
from puro import igual

B, M, V = 1 << 31, 1 << 32, 1 << 15
LEJOS = 1 << 24             # coordenada más grande, en 1/64
FUNCIONES, CVT, ALMACEN, PILA = 4096, 8192, 4096, 8192
LLAMADAS, CREPUSCULO, PUNTOS = 32, 512, 2052
PASOS_FUENTE, PASOS_GLIFO = 400_000, 100_000
FALLOS = 3                  # glifos malos antes de dejar la fuente
GUARDA = 16                 # celdas bajo la pila: cabe lo que saca una orden

_ESTADO = ('CUT', 'MIN', 'SWC', 'SWV', 'FLP', 'INH')
CELDAS = ['TI' + n for n in (
    # lo que da quien llama
    'BAS', 'LEN', 'UPM', 'OBJ', 'MAX',
    'POS', 'N', 'C', 'XM', 'XN', 'YM', 'YN', 'ON', 'I', 'FIN', 'OK',
    'HMT', 'NHM', 'GID', 'AV', 'NN', 'MED',
    # la fuente preparada
    'LIS', 'KBA', 'KLE', 'KOB', 'FPG', 'FPL', 'PRE', 'PRL', 'CVT', 'CVL',
    'NF', 'NC', 'NS', 'NT', 'FAL', 'FAS',
    # la máquina
    'IP', 'FI', 'SIG', 'OP', 'LON', 'NP', 'SP', 'MAL', 'QUE', 'SK', 'HON', 'PRO',
    'R0', 'R1', 'R2', 'Z0', 'Z1', 'Z2', 'LOO', 'PX', 'PY', 'FX', 'FY', 'DX', 'DY',
    'FM', 'FG', 'PER', 'PHA', 'THR',
    # trabajo de una orden
    'A', 'B', 'D', 'E', 'F', 'G', 'H', 'J', 'K', 'S', 'X', 'Y', 'T', 'U', 'W',
    'PA', 'RA', 'DO', 'DC', 'ME', 'MD', 'RE', 'MN', 'PU', 'MV', 'MA', 'MK', 'MX',
    'MT', 'NO', 'VE', 'DEJ', 'DEA', 'DED')]
CELDAS += ['TI' + p + n for p in ('G', 'K') for n in _ESTADO]


def dif(a, b):
    """a - b, los tres con sesgo"""
    return (a + 3 * B - b) % M


class Interprete:
    def __init__(self, e, base, fuente):
        self.e, self.fuente = e, fuente
        p = base
        for n, k in (('F', 2 * FUNCIONES), ('CV', CVT), ('CK', CVT),
                     ('AL', ALMACEN), ('AK', ALMACEN), ('GU', GUARDA),
                     ('PI', PILA + 300), ('LL', 4 * LLAMADAS),
                     ('CERO', 5), ('NADIE', 5), ('Z0', 5 * CREPUSCULO),
                     ('Z1', 5 * PUNTOS), ('ON', PUNTOS), ('CO', PUNTOS)):
            setattr(self, n, p)
            p += k
        self.FIN = p

    # --- piezas ---
    def c(self, n):
        return getattr(self.e, 'TI' + n)

    def pon(self, n, v):
        self.e.pon('TI' + n, v)

    def saca(self, *ns):
        e = self.e
        for n in ns:
            self.pon('SP', e.TISP - 1)
            self.pon(n, e.lee(e.TISP))

    def mete(self, v):
        e = self.e
        e.escribe(e.TISP, v)
        self.pon('SP', e.TISP + 1)

    def signo(self, n, mag, sig):
        """mag y sig: |n| y si es negativo"""
        e, x = self.e, self.c(n)
        e.si(x < B, lambda: (self.pon(mag, B - x), self.pon(sig, 1)),
             lambda: (self.pon(mag, x - B), self.pon(sig, 0)))

    def punto(self, n, zona, i):
        """n = dirección del punto i (con sesgo) de la zona"""
        e, i, z = self.e, self.c(i), self.c(zona)

        def dentro():
            e.si(z, lambda: self.pon(n, (i - B) * 5 + self.Z1),
                 lambda: self.pon(n, (i - B) * 5 + self.Z0))
        self.pon(n, self.NADIE)
        self.pon('W', e.TINT)
        e.si(z, lambda: self.pon('W', e.TIN + e.TIMED))
        e.si((B <= i) * (i < e.TIW + B), dentro)

    def proyecta(self, n, vx, vy):
        """n = (TIX, TIY) sobre el vector; coordenadas con sesgo"""
        e = self.e
        vx, vy = self.c(vx), self.c(vy)
        self.pon(n, (e.TIX * vx + e.TIY * vy + ((1 << 47) + (1 << 50) + 8192)
                     - (e.TIX + e.TIY) * V - (vx + vy) * B) // 16384
                 - ((1 << 36) - B))

    def mide(self, n, p, r, donde, vec):
        """n = p - r proyectado; donde: 0 original, 2 actual"""
        e = self.e
        for k, x in enumerate('XY'):
            self.pon(x, e.lee(p + donde + k) + B - e.lee(r + donde + k))
        self.proyecta(n, vec + 'X', vec + 'Y')

    def por(self, d, f):
        """d * f / 16384: número por componente"""
        return (d * f + ((1 << 46) + (1 << 50) + 8192) - d * V - f * B) \
            // 16384 - ((1 << 36) - B)

    def bueno(self, n):
        """una coordenada no puede irse muy lejos"""
        e, x = self.e, self.c(n)
        e.si((x < B - LEJOS) + (B + LEJOS < x),
             lambda: (self.pon('MAL', 1), self.pon(n, B)))

    def u16(self, a):
        return self.e.lee(a) * 256 + self.e.lee(a + 1)

    def s16(self, a):
        return (self.u16(a) + V) % 65536 + (B - V)

    def copia(self, de, a, n):
        e = self.e
        self.pon('I', 0)
        e.mientras(e.TII < n, lambda: (e.escribe(e.TII + a, e.lee(e.TII + de)),
                                       self.pon('I', e.TII + 1)))

    def llena(self, a, n, v):
        e = self.e
        self.pon('I', 0)
        e.mientras(e.TII < n, lambda: (e.escribe(e.TII + a, v),
                                       self.pon('I', e.TII + 1)))

    # --- entrada y salida ---
    def entra_punto(self):
        """el punto TII, con TIXM, TIXN, TIYM, TIYN y TION"""
        e = self.e
        self.pon('T', e.TII * 5 + self.Z1)
        for k, x in enumerate('XY'):
            m, n = self.c(x + 'M'), self.c(x + 'N')
            e.si(1 - (m < 1 << 17), lambda: (self.pon('MAL', 1),
                                             self.pon(x + 'M', 0)))
            self.pon('A', B + m * 64)
            e.si(n, lambda: self.pon('A', B - m * 64))
            e.escribe(e.TIT + k, e.TIA)
            e.escribe(e.TIT + k + 2, e.TIA)
        e.escribe(e.TIT + 4, 0)
        e.escribe(e.TII + self.ON, e.TION)

    def entra_contorno(self):
        """TIFIN: último punto del contorno TIC, contado desde el primero"""
        e = self.e
        e.escribe(e.TIC + self.CO, e.TIFIN)
        self.pon('C', e.TIC + 1)

    def sale_punto(self):
        e = self.e
        self.pon('T', e.TII * 5 + self.Z1)
        for k, x in enumerate('XY'):
            self.pon('A', (e.lee(e.TIT + k + 2) + 32) // 64 + (B - B // 64))
            self.signo('A', x + 'M', x + 'N')
        self.pon('ON', e.lee(e.TII + self.ON))

    def mira_fuente(self):
        """TIOK = 0 si es la de la última vez y no sirve"""
        e = self.e
        self.pon('BAS', e.TIBAS + self.fuente)
        self.pon('MAL', 0)
        self.pon('C', 0)
        e.si(igual(e.TIKBA, e.TIBAS) * igual(e.TIKLE, e.TILEN)
             * igual(e.TIKOB, e.TIOBJ),
             lambda: None, lambda: self.pon('LIS', 0))
        self.pon('OK', e.TILIS < 2)

    def coloca(self):
        """Ejecuta el programa que hay en TIPOS; TIOK = 1 si mueve algo"""
        e = self.e
        self.pon('OK', 0)
        self.pon('FIN', e.TIBAS + e.TILEN)
        self.pon('FAS', 3)
        self.pon('NN', e.TIN)
        e.si(e.TILIS, lambda: None, self._fuente)
        self._avance()
        e.si(e.TIMAL + (1 < e.TILIS), lambda: self.pon('FAS', 0))
        e.mientras(e.TIFAS, self._fase)
        e.si(igual(e.TILIS, 1) * (1 - e.TIMAL), self._mira)

    def _avance(self):
        """El de hmtx, para los puntos de las medidas"""
        e = self.e
        self.pon('AV', 0)

        def lee():
            self.pon('A', e.TIGID)
            e.si(e.TINHM <= e.TIA, lambda: self.pon('A', e.TINHM - 1))
            self.pon('A', e.TIA * 4 + e.TIBAS + e.TIHMT)
            e.si(e.TIA + 1 < e.TIFIN, lambda: self.pon('AV', self.u16(e.TIA)))
        e.si((0 < e.TIHMT) * (0 < e.TINHM), lee)

    def _fuente(self):
        """Fuente nueva: tablas a su sitio, y a empezar por fpgm"""
        e = self.e
        for a, b in (('KBA', 'BAS'), ('KLE', 'LEN'), ('KOB', 'OBJ')):
            self.pon(a, self.c(b))
        self._directorio()
        self.pon('FAS', 1)
        self.pon('LIS', 1)
        self.pon('FAL', 0)
        for n, k, tope in (('NT', 16, CREPUSCULO), ('NS', 18, ALMACEN),
                           ('NF', 20, FUNCIONES)):
            self.pon(n, 0)
            e.si((0 < e.TIMAX) * (e.TIMAX + 32 <= e.TILEN), lambda: self.pon(
                n, self.u16(e.TIBAS + e.TIMAX + k)))
            e.si(tope < self.c(n), lambda: self.pon(n, tope))
        self.pon('NC', e.TICVL // 2)
        e.si(CVT < e.TINC, lambda: self.pon('NC', CVT))
        e.si(e.TILEN < e.TICVT + e.TINC * 2, lambda: self.pon('NC', 0))
        self.llena(self.F, e.TINF * 2, 0)
        self.llena(self.AL, e.TINS, B)
        self.llena(self.CERO, 5 * CREPUSCULO + 10, B)
        self.pon('I', 0)
        self.pon('A', e.TIBAS + e.TICVT)

        def una():
            e.escribe(e.TII + self.CV, (self.u16(e.TIA) + V) % 65536 * 64
                      + (B - V * 64))
            self.pon('A', e.TIA + 2)
            self.pon('I', e.TII + 1)
        e.mientras(e.TII < e.TINC, una)
        for n, v in (('CUT', B + 68), ('MIN', B + 64), ('SWC', B), ('SWV', B),
                     ('FLP', 1), ('INH', 0)):
            self.pon('K' + n, v)

    def _directorio(self):
        """Dónde están fpgm, prep y cvt y cuánto miden"""
        e = self.e
        u32 = lambda a: self.u16(a) * 65536 + self.u16(a + 2)
        tablas = (('FPG', 'FPL', b'fpgm'), ('PRE', 'PRL', b'prep'),
                  ('CVT', 'CVL', b'cvt '))
        for a, n, _ in tablas:
            self.pon(a, 0)
            self.pon(n, 0)
        self.pon('A', e.TIBAS)
        # en una colección, la primera
        e.si(igual(u32(e.TIA), int.from_bytes(b'ttcf', 'big')),
             lambda: self.pon('A', e.TIBAS + u32(e.TIA + 12) % (1 << 20)))
        self.pon('I', self.u16(e.TIA + 4) % 256)
        self.pon('A', e.TIA + 12)

        def una():
            self.pon('W', u32(e.TIA))
            for a, n, t in tablas:
                e.si(igual(e.TIW, int.from_bytes(t, 'big')), lambda: (
                    self.pon(a, u32(e.TIA + 8)), self.pon(n, u32(e.TIA + 12))))
            self.pon('A', e.TIA + 16)
            self.pon('I', e.TII - 1)
        e.mientras(e.TII * (e.TIA + 16 <= e.TIFIN), una)

    def _fase(self):
        """Una de las tres ejecuciones: 1 fpgm, 2 prep, 3 el glifo"""
        e = self.e
        for k, a, n in ((1, 'FPG', 'FPL'), (2, 'PRE', 'PRL')):
            e.si(igual(e.TIFAS, k), lambda: (
                self.pon('IP', e.TIBAS + self.c(a)),
                self.pon('FI', e.TIIP + self.c(n)),
                self.pon('QUE', PASOS_FUENTE)))

        def glifo():
            self.copia(self.CK, self.CV, e.TINC)
            self.copia(self.AK, self.AL, e.TINS)
            self.pon('IP', e.TIBAS + e.TIPOS + 2)
            self.pon('FI', e.TIIP + self.u16(e.TIBAS + e.TIPOS))
            self.pon('QUE', PASOS_GLIFO)
            # detrás de los puntos, los cuatro de las medidas
            self.pon('N', e.TINN)
            self.pon('T', e.TIN * 5 + self.Z1)
            self.pon('MED', 4)
            for k in range(4):
                for j in range(5):
                    v = 0 if j == 4 else B
                    if k == 1 and j in (0, 2):
                        v = B + e.TIAV * 64
                    e.escribe(e.TIT + 5 * k + j, v)
        # fpgm y prep no ven los puntos de ningún glifo
        self.pon('N', 0)
        self.pon('MED', 0)
        e.si(igual(e.TIFAS, 3), glifo)
        e.si(e.TIFIN < e.TIFI, lambda: self.pon('MAL', 1))
        for n in _ESTADO:
            self.pon('G' + n, self.c('K' + n))
        for n in ('SK', 'PRO', 'DEJ'):
            self.pon(n, 0)
        for n in ('R0', 'R1', 'R2'):
            self.pon(n, B)
        for n in ('Z0', 'Z1', 'Z2', 'LOO'):
            self.pon(n, 1)
        for n in 'PFD':
            self.pon(n + 'X', V + 16384)
            self.pon(n + 'Y', V)
        self.pon('FM', 16384)
        self.pon('FG', 0)
        self._rejilla(64, 0, 32)
        self.pon('SP', self.PI)
        e.mientras((e.TIIP < e.TIFI) * (1 - e.TIMAL), self._paso)
        e.si(e.TISK + e.TIPRO, lambda: self.pon('MAL', 1))

        def acaba_prep():
            self.copia(self.CV, self.CK, e.TINC)
            self.copia(self.AL, self.AK, e.TINS)
            for n in _ESTADO:
                self.pon('K' + n, self.c('G' + n))
            e.si(e.TIKINH, lambda: self.pon('LIS', 2))

        def mal():
            e.si(e.TIFAS < 3, lambda: self.pon('LIS', 2),
                 lambda: self.pon('FAL', e.TIFAL + 1))
            e.si(1 - (e.TIFAL < FALLOS), lambda: self.pon('LIS', 2))
        e.si(e.TIMAL, mal, lambda: e.si(igual(e.TIFAS, 2), acaba_prep))
        self.pon('FAS', (e.TIFAS + 1) % 4 * igual(e.TILIS, 1) * (1 - e.TIMAL))

    def _mira(self):
        """¿Ha movido algo más de lo que da ajustar a la rejilla?"""
        e = self.e
        self.pon('T', self.Z1)
        self.pon('I', e.TIN)
        self.pon('W', e.TIUPM // 4 + 64)

        def uno():
            for k in (0, 1):
                self.pon('A', e.lee(e.TIT + k) + B - e.lee(e.TIT + k + 2))
                e.si((e.TIA + e.TIW < B) + (B + e.TIW < e.TIA),
                     lambda: self.pon('OK', 1))
            self.pon('T', e.TIT + 5)
            self.pon('I', e.TII - 1)
        e.mientras(e.TII, uno)

    # --- una orden ---
    def _paso(self):
        e = self.e
        self.pon('OP', e.lee(e.TIIP))
        self.pon('LON', 1)
        self.pon('NP', 0)               # octetos que apila
        self.pon('T', e.TIIP + 1)       # y dónde empiezan
        self.pon('S', 0)                # de dos en dos

        def largas():
            self.pon('NP', e.lee(e.TIT))
            self.pon('T', e.TIT + 1)
            self.pon('S', e.TIOP - 64)
            self.pon('LON', e.TINP * (e.TIS + 1) + 2)

        def cortas():
            self.pon('S', (e.TIOP - 176) // 8)
            self.pon('NP', e.TIOP % 8 + 1)
            self.pon('LON', e.TINP * (e.TIS + 1) + 1)
        e.si(igual(e.TIOP // 2, 32), largas)
        e.si(igual(e.TIOP // 16, 11), cortas)
        self.pon('SIG', e.TIIP + e.TILON)
        e.si(e.TIDEJ, self._resto, lambda: e.si(
            e.TIFI < e.TISIG, lambda: self.pon('MAL', 1),
            lambda: e.si(e.TISK, self._salta, lambda: e.si(
                1 < e.TILON, self._apila, self._ejecuta))))
        self.pon('IP', e.TISIG)
        e.si(e.TIQUE, lambda: self.pon('QUE', e.TIQUE - 1),
             lambda: self.pon('MAL', 1))
        e.si((e.TISP < self.PI) + (self.PI + PILA < e.TISP),
             lambda: self.pon('MAL', 1))

    def _apila(self):
        e = self.e

        def uno():
            e.si(e.TIS, lambda: (self.mete(self.s16(e.TIT)),
                                 self.pon('T', e.TIT + 2)),
                 lambda: (self.mete(e.lee(e.TIT) + B),
                          self.pon('T', e.TIT + 1)))
            self.pon('NP', e.TINP - 1)
        e.mientras(e.TINP, uno)

    def _salta(self):
        """TISK: 1 busca ELSE o EIF, 2 solo EIF, 3 ENDF"""
        e = self.e

        def condicion():
            e.si(igual(e.TIOP, 0x58), lambda: self.pon('HON', e.TIHON + 1))
            e.si(igual(e.TIOP, 0x59), lambda: e.si(
                e.TIHON, lambda: self.pon('HON', e.TIHON - 1),
                lambda: self.pon('SK', 0)))
            e.si(igual(e.TIOP, 0x1b) * igual(e.TISK, 1) * (1 - (0 < e.TIHON)),
                 lambda: self.pon('SK', 0))
        e.si(igual(e.TISK, 3), lambda: e.si(
            igual(e.TIOP, 0x2d), lambda: self.pon('SK', 0)), condicion)

    def _resto(self):
        """La otra mitad de ALIGNPTS"""
        e = self.e
        self.pon('A', e.TIDED)
        self.pon('MA', e.TIDEA)
        self.pon('MK', 1)
        self.pon('MX', 0)
        self.pon('MT', 1)
        self.pon('SIG', e.TIIP)
        self.pon('DEJ', 0)
        self._mueve()

    def _rejilla(self, per, pha, thr):
        self.pon('PER', per)
        self.pon('PHA', pha)
        self.pon('THR', 4 * per + thr - pha)

    def _ejecuta(self):
        e = self.e
        for n in ('ME', 'MD', 'RE', 'MN', 'PU', 'MV', 'NO', 'VE', 'MX'):
            self.pon(n, 0)
        self.pon('MT', 1)
        self.pon('MK', 1)
        self.pon('H', e.TIOP % 2)
        self._arbol(self._ordenes())
        e.si(e.TIME, self._medida)
        e.si(e.TIMD, self._muldiv)
        e.si(e.TIRE, self._redondea)
        e.si(e.TIMN, self._minimo)
        e.si(e.TIPU, self._empuja)
        e.si(e.TIMV, self._mueve)

        def original():
            for k in (0, 1):
                e.escribe(e.TIPA + k, e.lee(e.TIPA + k + 2))
        # SCFS en el crepúsculo: la original también
        e.si(igual(e.TIME, 9) * (1 - e.TIZ2), original)
        e.mientras(e.TINO, self._norma)
        e.si(e.TIVE, self._cruce)

    def _arbol(self, L):
        """L: (primer código, qué hacer), por orden"""
        e = self.e
        if len(L) == 1:
            L[0][1]()
            return
        m = len(L) // 2
        e.si(e.TIOP < L[m][0], lambda: self._arbol(L[:m]),
             lambda: self._arbol(L[m:]))

    # --- colas comunes ---
    def _medida(self):
        """TIME: 1 poner al rp0, 2 alinear, 3 IP, 4 MDRP, 5 MIRP, 6 MDAP,
        7 MIAP, 8 GC, 9 SCFS, 10 MD, 11 ALIGNPTS"""
        e = self.e
        self.mide('DO', e.TIPA, e.TIRA, 0, 'D')
        self.mide('DC', e.TIPA, e.TIRA, 2, 'P')
        self.pon('B', e.TIDC)
        self.pon('MA', e.TIPA)
        self.pon('MV', 1)

        def ip():
            self.punto('G', 'Z1', 'R2')
            self.mide('E', e.TIG, e.TIRA, 0, 'D')
            self.mide('F', e.TIG, e.TIRA, 2, 'P')

            def con():
                self.pon('A', e.TIDO)
                self.pon('G', e.TIB)
                self.pon('B', e.TIF)
                self.pon('K', e.TIE)
                self.pon('MD', 2)
            e.si(igual(e.TIDO, B), lambda: self.pon('A', B), lambda: e.si(
                igual(e.TIE, B),
                lambda: self.pon('A', (e.TIDO + e.TIF + B) % M), con))

        def unico(v):
            """el ancho único, si anda cerca"""
            e.si(igual(e.TIDO // B, 0), lambda: self.pon('A', 2 * B - v),
                 lambda: self.pon('A', v))

        def mdrp():
            self.pon('A', e.TIDO)
            self.signo('A', 'E', 'W')
            self.pon('E', e.TIE + B)
            self._cerca('E', 'GSWV')
            e.si(e.TIF + B < e.TIGSWC, lambda: unico(e.TIGSWV))
            self.pon('RE', e.TIOP // 4 % 2)
            self.pon('MN', e.TIOP // 8 % 2)

        def mirp():
            self._cerca('A', 'GSWV')
            e.si(e.TIF + B < e.TIGSWC, lambda: e.si(
                e.TIA < B, lambda: self.pon('A', 2 * B - e.TIGSWV),
                lambda: self.pon('A', e.TIGSWV)))
            e.si(e.TIGFLP * (1 - igual(e.TIA // B, e.TIDO // B)),
                 lambda: self.pon('A', (2 * B - e.TIA) % M))

            def corte():
                self._cerca('A', 'DO')
                e.si(igual(e.TIZ0, e.TIZ1) * (e.TIGCUT < e.TIF + B),
                     lambda: self.pon('A', e.TIDO))
                self.pon('RE', 1)
            e.si(e.TIOP // 4 % 2, corte)
            self.pon('MN', e.TIOP // 8 % 2)

        def miap():
            def corte():
                self._cerca('A', 'DC')
                e.si(e.TIGCUT < e.TIF + B, lambda: self.pon('A', e.TIDC))
                self.pon('RE', 1)
            e.si(e.TIH, corte)

        def mira(par):
            """a la pila: la distancia original o la actual"""
            self.pon('MV', 0)
            self.pon('PU', 1)
            e.si(igual(e.TIH, par), lambda: self.pon('A', e.TIDO),
                 lambda: self.pon('A', e.TIDC))

        def alignpts():
            # la mitad hacia cada lado; el otro punto, en la vuelta siguiente
            self.signo('DC', 'E', 'W')
            self.pon('E', e.TIE // 2)
            e.si(e.TIW, lambda: (self.pon('A', B + e.TIE),
                                 self.pon('DED', B - e.TIE)),
                 lambda: (self.pon('A', B - e.TIE),
                          self.pon('DED', B + e.TIE)))
            self.pon('B', B)
            self.pon('DEA', e.TIRA)
            self.pon('DEJ', 1)
        casos = [lambda: None, lambda: self.pon('A', B), ip, mdrp, mirp,
                 lambda: (self.pon('A', e.TIDC), self.pon('RE', e.TIH)), miap, lambda: mira(1),
                 lambda: None, lambda: mira(0), alignpts]
        for k, f in enumerate(casos, 1):
            e.si(igual(e.TIME, k), f)

    def _cerca(self, a, b):
        """TIF = |a - b|"""
        a, b = self.c(a), self.c(b)
        self.e.si(a < b, lambda: self.pon('F', b - a),
                  lambda: self.pon('F', a - b))

    def _muldiv(self):
        """TIA = TIA * TIB / TIK; TIMD: 1 a secas, 2 redondeado (y luego se
        mueve desde TIG)"""
        e = self.e
        self.signo('A', 'E', 'W')
        self.signo('B', 'F', 'X')
        self.signo('K', 'T', 'Y')

        def va():
            self.pon('E', (e.TIE * e.TIF + e.TIT // 2 * (e.TIMD - 1)) // e.TIT % B)
            e.si((e.TIW + e.TIX + e.TIY) % 2, lambda: self.pon('A', B - e.TIE),
                 lambda: self.pon('A', B + e.TIE))
        e.si(e.TIT, va, lambda: self.pon('MAL', 1))
        self.pon('B', e.TIG)

    def _redondea(self):
        e = self.e
        self.signo('A', 'E', 'W')
        self.pon('E', (e.TIE + e.TITHR) // e.TIPER * e.TIPER + e.TIPHA)
        self.pon('F', e.TIPER * 4)
        e.si(e.TIE < e.TIF, lambda: self.pon('E', e.TIPHA),
             lambda: self.pon('E', (e.TIE - e.TIF) % B))
        e.si(e.TIW, lambda: self.pon('A', B - e.TIE),
             lambda: self.pon('A', B + e.TIE))

    def _minimo(self):
        e = self.e
        self.pon('E', 2 * B - e.TIGMIN)
        e.si(e.TIDO < B,
             lambda: e.si(e.TIE < e.TIA, lambda: self.pon('A', e.TIE)),
             lambda: e.si(e.TIA < e.TIGMIN, lambda: self.pon('A', e.TIGMIN)))

    def _empuja(self):
        """TIPU: 1 TIA, 2 si es impar, 3 si es par"""
        e = self.e
        self.pon('E', igual(e.TIA % 128, 64))
        e.si(igual(e.TIPU, 2), lambda: self.pon('A', e.TIE + B))
        e.si(igual(e.TIPU, 3), lambda: self.pon('A', B + 1 - e.TIE))
        self.mete(e.TIA)

    def _mueve(self):
        """TIMK puntos desde TIMA, menos TIMX: TIA - TIB sobre la proyección
        (TIMV = 1), o TIA a lo largo del vector de libertad (2)"""
        e = self.e
        e.si(igual(e.TIMV, 1), lambda: self.pon('A', dif(e.TIA, e.TIB)))
        self.signo('A', 'E', 'W')
        self.pon('F', e.TIFM)
        self.pon('G', e.TIFG)
        e.si(igual(e.TIMV, 2), lambda: (self.pon('F', 16384), self.pon('G', 0)))
        for n, v in (('X', 'FX'), ('Y', 'FY')):
            v = self.c(v)
            self.pon('T', e.TIW + e.TIG)
            e.si(v < V, lambda: (self.pon('U', V - v), self.pon('T', e.TIT + 1)),
                 lambda: self.pon('U', v - V))
            self.pon('U', (e.TIE * e.TIU + e.TIF // 2) // e.TIF % B)
            e.si(e.TIT % 2, lambda: self.pon(n, B - e.TIU),
                 lambda: self.pon(n, B + e.TIU))

        def uno():
            for k, (n, v) in enumerate((('X', 'FX'), ('Y', 'FY'))):
                def eje():
                    self.pon('U', e.lee(e.TIMA + 2 + k) + self.c(n))
                    e.si(e.TIU < B, lambda: self.pon('U', B))
                    self.pon('U', e.TIU - B)
                    self.bueno('U')
                    e.escribe(e.TIMA + 2 + k, e.TIU)

                    def toca():
                        self.pon('U', e.lee(e.TIMA + 4) % 4)
                        self.pon('U', e.TIU // 2 * 2 + 1 if k == 0
                                 else e.TIU % 2 + 2)
                        e.escribe(e.TIMA + 4, e.TIU)
                    e.si(e.TIMT, toca)
                e.si(1 - igual(self.c(v), V), eje)

        def vuelta():
            e.si(1 - igual(e.TIMA, e.TIMX), uno)
            self.pon('MA', e.TIMA + 5)
            self.pon('MK', e.TIMK - 1)
        e.mientras(e.TIMK, vuelta)

    def _norma(self):
        """(TIX, TIY), con sesgo B, a longitud 1, y al vector que diga TINO:
        1 proyección, 2 libertad, 3 proyección y luego (TIJ, TIK) a la
        original, 4 solo la original"""
        e = self.e
        self.signo('X', 'E', 'W')
        self.signo('Y', 'F', 'U')
        e.si(igual(e.TIE + e.TIF, 0), lambda: (self.pon('E', 1),
                                               self.pon('W', 0)))
        e.mientras(((1 << 27) < e.TIE) + ((1 << 27) < e.TIF), lambda: (
            self.pon('E', e.TIE // 2), self.pon('F', e.TIF // 2)))
        e.mientras((e.TIE < 1 << 26) * (e.TIF < 1 << 26), lambda: (
            self.pon('E', e.TIE * 2), self.pon('F', e.TIF * 2)))
        # raíz de la suma de cuadrados, bit a bit
        self.pon('S', e.TIE * e.TIE + e.TIF * e.TIF)
        self.pon('T', 0)
        self.pon('G', 1 << 28)

        def bit():
            self.pon('A', e.TIT + e.TIG)
            e.si(1 - (e.TIS < e.TIA * e.TIA), lambda: self.pon('T', e.TIA))
            self.pon('G', e.TIG // 2)
        e.mientras(e.TIG, bit)
        for n, m, s in (('X', 'E', 'W'), ('Y', 'F', 'U')):
            self.pon(m, (self.c(m) * 16384 + e.TIT // 2) // e.TIT)
            e.si(self.c(s), lambda: self.pon(n, V - self.c(m)),
                 lambda: self.pon(n, V + self.c(m)))
        for cual, v in (('D', (1, 3, 4)), ('P', (1, 3)), ('F', (2,))):
            e.si(sum((igual(e.TINO, k) for k in v[1:]), igual(e.TINO, v[0])),
                 lambda: [self.pon(cual + x, self.c(x)) for x in 'XY'] and None)

        def otra():
            self.pon('X', e.TIJ)
            self.pon('Y', e.TIK)
            self.pon('NO', 4)
        e.si(igual(e.TINO, 3), otra, lambda: self.pon('NO', 0))
        self.pon('VE', 1)

    def _cruce(self):
        """TIFM, TIFG: proyección por libertad; si casi se anula, 1"""
        e = self.e
        self.pon('A', e.TIPX * e.TIFX + e.TIPY * e.TIFY + (1 << 32)
                 + 2 * V * V - (e.TIPX + e.TIPY + e.TIFX + e.TIFY) * V)
        e.si(e.TIA < 1 << 32, lambda: (self.pon('A', (1 << 32) - e.TIA),
                                       self.pon('FG', 1)),
             lambda: (self.pon('A', e.TIA - (1 << 32)), self.pon('FG', 0)))
        self.pon('FM', e.TIA // 16384)
        e.si(e.TIFM < 1024, lambda: (self.pon('FM', 16384), self.pon('FG', 0)))

    # --- las órdenes ---
    def _indice(self, n, tope):
        """1 si TIn, con sesgo, está en [0, tope); si está, se le quita"""
        e, x = self.e, self.c(n)
        self.pon('U', (B <= x) * (x < tope + B))
        e.si(e.TIU, lambda: self.pon(n, x - B))
        return e.TIU

    def _par(self, p, zp, ip, r, zr, ir):
        self.punto(p, zp, ip)
        self.punto(r, zr, ir)

    def _linea(self):
        """SPVTL, SFVTL y SDPVTL"""
        e = self.e
        self.saca('A', 'B')
        self._par('PA', 'Z1', 'B', 'RA', 'Z2', 'A')
        for x, y, k in (('X', 'Y', 2), ('J', 'K', 0)):
            for j, n in enumerate((x, y)):
                self.pon(n, e.lee(e.TIPA + k + j) + B - e.lee(e.TIRA + k + j))
            nulo = igual(self.c(x), B) * igual(self.c(y), B)

            def gira():
                self.pon('U', self.c(x))
                self.pon(x, 2 * B - self.c(y))
                self.pon(y, e.TIU)
            e.si(nulo, lambda: self.pon(x, B + 1), lambda: e.si(e.TIH, gira))

    def _isect(self):
        e = self.e
        W = 1 << 23

        def cerca(n):
            """n con sesgo W en vez de B"""
            x = self.c(n)
            e.si((B - W < x) * (x < B + W), lambda: self.pon(n, x - (B - W)),
                 lambda: (self.pon('MAL', 1), self.pon(n, W)))

        def det(n, a, b, c, d):
            """n = a*b - c*d, con sesgo 2^48"""
            a, b, c, d = map(self.c, (a, b, c, d))
            self.pon(n, a * b + (1 << 48) + (c + d) * W - c * d - (a + b) * W)
        self.saca('D', 'B', 'E', 'F', 'A')
        # recta F-E en zp1, recta B-D en zp0, punto A en zp2
        self.punto('MA', 'Z2', 'A')
        for n, z in (('F', 'Z1'), ('E', 'Z1'), ('B', 'Z0'), ('D', 'Z0')):
            self.punto('G', z, n)
            self.pon(n, e.TIG)
        for x, k in (('X', 2), ('Y', 3)):
            for n, a, b in (('J' if k == 2 else 'K', 'E', 'F'),
                            ('S' if k == 2 else 'T', 'D', 'B'),
                            ('PA' if k == 2 else 'RA', 'B', 'F')):
                self.pon(n, e.lee(self.c(a) + k) + B - e.lee(self.c(b) + k))
                cerca(n)
        det('DO', 'K', 'S', 'J', 'T')       # las dos direcciones
        det('DC', 'RA', 'S', 'PA', 'T')     # y lo que hay que andar
        self.pon('G', e.TIDO)
        c = 1 << 48
        e.si(e.TIDO < c, lambda: (self.pon('G', c - e.TIDO), self.pon('H', 1)),
             lambda: (self.pon('G', e.TIDO - c), self.pon('H', 0)))
        e.si(e.TIDC < c, lambda: (self.pon('DC', c - e.TIDC),
                                  self.pon('H', e.TIH + 1)),
             lambda: self.pon('DC', e.TIDC - c))
        # casi paralelas: a medio camino de los cuatro
        self.pon('A', e.TIJ * e.TIS + e.TIK * e.TIT + c + 2 * W * W
                 - (e.TIJ + e.TIS + e.TIK + e.TIT) * W)
        e.si(e.TIA < c, lambda: self.pon('A', c - e.TIA),
             lambda: self.pon('A', e.TIA - c))

        def corta():
            for k, n in ((2, 'J'), (3, 'K')):
                n = self.c(n)
                self.pon('U', e.TIH)
                e.si(n < W, lambda: (self.pon('X', W - n),
                                     self.pon('U', e.TIU + 1)),
                     lambda: self.pon('X', n - W))
                self.pon('X', e.TIDC // 256 * e.TIX // (e.TIG // 256) % B)
                self.pon('Y', e.lee(e.TIF + k))
                e.si(e.TIU % 2, lambda: e.si(
                    e.TIX < e.TIY, lambda: self.pon('Y', e.TIY - e.TIX),
                    lambda: self.pon('Y', 0)),
                    lambda: self.pon('Y', e.TIY + e.TIX))
                self.bueno('Y')
                e.escribe(e.TIMA + k, e.TIY)

        def medio():
            for k in (2, 3):
                e.escribe(e.TIMA + k, (e.lee(e.TIF + k) + e.lee(e.TIE + k)
                                       + e.lee(e.TIB + k) + e.lee(e.TID + k)) // 4)
        e.si((e.TIA < e.TIG * 19) * (256 < e.TIG), corta, medio)
        e.escribe(e.TIMA + 4, 3)

    def _iup(self):
        """TIH: 1 en x, 0 en y.  Lo no tocado sigue a los tocados vecinos"""
        e = self.e
        self.pon('D', 1 - e.TIH)            # celda de la coordenada
        self.pon('S', 0)                    # contorno
        self.pon('A', self.Z1)              # su primer punto
        toc = lambda p: e.lee(p + 4) // (e.TID + 1) % 2

        def contorno():
            self.pon('U', e.lee(e.TIS + self.CO))
            e.si(e.TIU < e.TIN, lambda: None, lambda: self.pon('U', e.TIN - 1))
            self.pon('B', e.TIU * 5 + self.Z1)      # el último
            self.pon('E', e.TIA)
            e.mientras((e.TIE <= e.TIB) * (1 - toc(e.TIE)),
                       lambda: self.pon('E', e.TIE + 5))
            e.si(e.TIE <= e.TIB, tramos)
            self.pon('A', e.TIB + 5)
            self.pon('S', e.TIS + 1)

        def avanza(n):
            e.si(self.c(n) < e.TIB, lambda: self.pon(n, self.c(n) + 5),
                 lambda: self.pon(n, e.TIA))

        def tramos():
            self.pon('F', e.TIE)            # de TIF a TIG, los dos tocados
            self.pon('K', 1)

            def tramo():
                self.pon('G', e.TIF)
                avanza('G')
                e.mientras(1 - toc(e.TIG), lambda: avanza('G'))
                self.pon('J', e.TIF)
                avanza('J')
                e.si(1 - igual(e.TIJ, e.TIG), entre)
                self.pon('F', e.TIG)
                self.pon('K', 1 - igual(e.TIF, e.TIE))
            e.mientras(e.TIK, tramo)

        def entre():
            # X, Y: de dónde a dónde iban; T, U: a dónde han ido
            for n, m, p in (('X', 'T', 'F'), ('Y', 'U', 'G')):
                self.pon(n, e.lee(self.c(p) + e.TID))
                self.pon(m, e.lee(self.c(p) + e.TID + 2))
            e.si(e.TIY < e.TIX, lambda: (
                self.pon('W', e.TIX), self.pon('X', e.TIY), self.pon('Y', e.TIW),
                self.pon('W', e.TIT), self.pon('T', e.TIU), self.pon('U', e.TIW)))
            e.mientras(1 - igual(e.TIJ, e.TIG), uno)

        def uno():
            self.pon('W', e.lee(e.TIJ + e.TID))

            def dentro():
                self.pon('W', e.TIW - e.TIX)
                self.pon('DO', e.TIY - e.TIX)
                medio = e.TIDO // 2
                e.si(e.TIU < e.TIT, lambda: self.pon('W', e.TIT - (
                    e.TIW * (e.TIT - e.TIU) + medio) // e.TIDO),
                    lambda: self.pon('W', e.TIT + (
                        e.TIW * (e.TIU - e.TIT) + medio) // e.TIDO))
            e.si(e.TIW <= e.TIX, lambda: self.pon('W', e.TIW + e.TIT - e.TIX),
                 lambda: e.si(e.TIY <= e.TIW,
                              lambda: self.pon('W', e.TIW + e.TIU - e.TIY),
                              dentro))
            self.bueno('W')
            e.escribe(e.TIJ + e.TID + 2, e.TIW)
            avanza('J')
        e.si(e.TIN, lambda: e.mientras(e.TIS < e.TIC, contorno))
        self._cuesta(e.TIN // 4)

    def _cuesta(self, n):
        e = self.e
        self.pon('U', n)
        e.si(e.TIU < e.TIQUE, lambda: self.pon('QUE', e.TIQUE - e.TIU),
             lambda: self.pon('MAL', 1))

    def _ordenes(self):
        e, pon, saca, mete = self.e, self.pon, self.saca, self.mete

        def nada():
            pass

        def mala():
            pon('MAL', 1)

        def ejes():
            # 0,1 los dos; 2,3 proyección; 4,5 libertad
            for x, v in (('X', e.TIH), ('Y', 1 - e.TIH)):
                pon(x, V + v * 16384)
            e.si(e.TIOP < 4, lambda: [pon(n + x, self.c(x))
                                      for n in 'PD' for x in 'XY'] and None)
            e.si((e.TIOP < 2) + (3 < e.TIOP),
                 lambda: [pon('F' + x, self.c(x)) for x in 'XY'] and None)
            pon('VE', 1)

        def de_pila():
            saca('Y', 'X')
            for n in 'XY':
                pon(n, (self.c(n) + V) % 65536 + (B - V))
            e.si(igual(e.TIX, B) * igual(e.TIY, B), lambda: pon('X', B + 1))
            pon('NO', e.TIH + 1)

        def a_pila(a, b):
            mete(self.c(a) + (B - V))
            mete(self.c(b) + (B - V))

        def rp(k):
            saca('R%d' % k)

        def zonas():
            saca('A')
            e.si(self._indice('A', 2), nada, lambda: (mala(), pon('A', 0)))
            for k in range(3):
                e.si(igual(e.TIOP, 0x13 + k) + igual(e.TIOP, 0x16),
                     lambda: pon('Z%d' % k, e.TIA))

        def sloop():
            saca('A')
            e.si(self._indice('A', 65536), lambda: pon('LOO', e.TIA), mala)

        def jmp():
            pon('E', e.TIIP + e.TIA)
            e.si((e.TIBAS + B <= e.TIE) * (e.TIE <= e.TIFI + B),
                 lambda: pon('SIG', e.TIE - B), mala)

        def jr():
            saca('B', 'A')
            e.si(igual(igual(e.TIB, B), e.TIH), jmp)

        def busca(k):
            pon('SK', k)
            pon('HON', 0)

        def cindex():
            saca('A')
            pon('E', e.TISP - self.GU)
            e.si((B < e.TIA) * (e.TIA + GUARDA <= e.TIE + B), lambda: mete(
                e.lee(e.TISP + B - e.TIA)), mala)

        def mindex():
            saca('A')
            pon('E', e.TISP - self.GU)

            def va():
                pon('E', e.TISP + B - e.TIA)
                pon('F', e.lee(e.TIE))
                pon('G', e.TISP - 1)
                self._cuesta((e.TIG - e.TIE) // 4)
                e.mientras(e.TIE < e.TIG, lambda: (
                    e.escribe(e.TIE, e.lee(e.TIE + 1)), pon('E', e.TIE + 1)))
                e.escribe(e.TIG, e.TIF)
            e.si((B < e.TIA) * (e.TIA + GUARDA <= e.TIE + B), va, mala)

        def funcion(n):
            """TIA: la función; TIE su sitio en la tabla"""
            e.si(self._indice('A', e.TINF),
                 lambda: (pon('E', e.TIA * 2 + self.F), n()), mala)

        def fdef():
            saca('A')

            def va():
                e.escribe(e.TIE, e.TISIG)
                e.escribe(e.TIE + 1, e.TIFI)
                busca(3)
            funcion(va)

        def llama():
            pon('B', B + 1)
            saca('A')
            e.si(igual(e.TIOP, 0x2a), lambda: saca('B'))

            def va():
                pon('G', e.lee(e.TIE))

                def entra():
                    pon('F', e.TIPRO * 4 + self.LL)
                    for k, v in enumerate((e.TISIG, e.TIFI, e.TIB - B, e.TIE)):
                        e.escribe(e.TIF + k, v)
                    pon('PRO', e.TIPRO + 1)
                    pon('SIG', e.TIG)
                    pon('FI', e.lee(e.TIE + 1))
                e.si((0 < e.TIG) * (e.TIPRO < LLAMADAS),
                     lambda: e.si(B < e.TIB, entra), mala)
            funcion(va)

        def endf():
            def va():
                pon('F', e.TIPRO * 4 + (self.LL - 4))
                pon('G', e.lee(e.TIF + 2) - 1)
                e.escribe(e.TIF + 2, e.TIG)
                pon('E', e.lee(e.TIF + 3))
                e.si(e.TIG, lambda: (pon('SIG', e.lee(e.TIE)),
                                     pon('FI', e.lee(e.TIE + 1))),
                     lambda: (pon('SIG', e.lee(e.TIF)),
                              pon('FI', e.lee(e.TIF + 1)),
                              pon('PRO', e.TIPRO - 1)))
            e.si(e.TIPRO, va, mala)

        def mide(k, p, zp, r=None, zr=None):
            """prepara la medida de un punto contra otro, o contra el origen"""
            self.punto('PA', zp, p)
            if r:
                self.punto('RA', zr, r)
            else:
                pon('RA', self.CERO)
            pon('ME', k)

        def alignpts():
            saca('A', 'B')
            mide(11, 'A', 'Z1', 'B', 'Z0')

        def utp():
            saca('A')
            self.punto('PA', 'Z0', 'A')
            pon('E', e.lee(e.TIPA + 4) % 4)
            e.si(1 - igual(e.TIFX, V), lambda: pon('E', e.TIE // 2 * 2))
            e.si(1 - igual(e.TIFY, V), lambda: pon('E', e.TIE % 2))
            e.escribe(e.TIPA + 4, e.TIE)

        def mdap():
            saca('A')
            mide(6, 'A', 'Z0')
            pon('R0', e.TIA)
            pon('R1', e.TIA)

        def cvt(v):
            """TIA = la medida TIA de la tabla, o v() si no está"""
            e.si(self._indice('A', e.TINC),
                 lambda: pon('A', e.lee(e.TIA + self.CV)), v)

        def miap():
            saca('A', 'D')
            cvt(mala)
            self.punto('PA', 'Z0', 'D')

            def nace():
                for k, f in enumerate((e.TIFX, e.TIFY)):
                    pon('E', self.por(e.TIA, f))
                    self.bueno('E')
                    e.escribe(e.TIPA + k, e.TIE)
                    e.escribe(e.TIPA + k + 2, e.TIE)
            e.si(e.TIZ0, nada, nace)
            pon('RA', self.CERO)
            pon('ME', 7)
            pon('R0', e.TID)
            pon('R1', e.TID)

        def repite(cuerpo):
            """las que gastan TILOO: un punto por vuelta"""
            e.si(e.TILOO, cuerpo)
            e.si(1 < e.TILOO, lambda: (pon('LOO', e.TILOO - 1),
                                       pon('SIG', e.TIIP)),
                 lambda: pon('LOO', 1))

        def desplaza():
            """TIA = lo que se ha movido el punto de referencia, TIMX"""
            e.si(e.TIH, lambda: self.punto('MX', 'Z0', 'R1'),
                 lambda: self.punto('MX', 'Z1', 'R2'))
            for k, x in enumerate('XY'):
                pon(x, e.lee(e.TIMX + 2 + k) + B - e.lee(e.TIMX + k))
            self.proyecta('A', 'PX', 'PY')
            pon('B', B)
            pon('MV', 1)

        def shp():
            def va():
                saca('D')
                desplaza()
                pon('MX', 0)
                self.punto('MA', 'Z2', 'D')
            repite(va)

        def zona_entera():
            e.si(e.TIZ2, lambda: (pon('MA', self.Z1), pon('MK', e.TIN)),
                 lambda: (pon('MA', self.Z0), pon('MK', e.TINT)))

        def shc():
            saca('D')
            desplaza()

            def va():
                pon('F', 0)
                e.si(e.TID, lambda: pon('F', e.lee(e.TID + self.CO - 1) + 1))
                pon('G', e.lee(e.TID + self.CO) + 1)
                pon('MA', e.TIF * 5 + self.Z1)
                pon('MK', 0)
                e.si((e.TIF < e.TIG) * (e.TIG <= e.TIN),
                     lambda: pon('MK', e.TIG - e.TIF))
            zona_entera()
            e.si(e.TIZ2, lambda: e.si(self._indice('D', e.TIC), va, mala))
            self._cuesta(e.TIMK // 8)

        def shz():
            saca('D')
            desplaza()
            zona_entera()
            pon('MT', 0)
            self._cuesta(e.TIMK // 8)

        def shpix():
            saca('A')

            def va():
                saca('D')
                self.punto('MA', 'Z2', 'D')
                pon('MV', 2)
                # la cantidad sigue en la pila para el punto siguiente
                e.si(1 < e.TILOO, lambda: mete(e.TIA))
            repite(va)

        def ip():
            repite(lambda: (saca('D'), mide(3, 'D', 'Z2', 'R1', 'Z0')))

        def alignrp():
            repite(lambda: (saca('D'), mide(2, 'D', 'Z1', 'R0', 'Z0')))

        def nace_junto(d):
            """en el crepúsculo, el punto sale de su referencia"""
            for k, f in enumerate((e.TIFX, e.TIFY)):
                pon('E', self.por(d, f))
                pon('E', (e.lee(e.TIRA + k) + e.TIE + B) % M)
                self.bueno('E')
                e.escribe(e.TIPA + k, e.TIE)
                e.escribe(e.TIPA + k + 2, e.TIE)

        def referencias(si_no):
            pon('R1', e.TIR0)
            pon('R2', e.TID)
            e.si(si_no, lambda: pon('R0', e.TID))

        def msirp():
            saca('A', 'D')
            mide(1, 'D', 'Z1', 'R0', 'Z0')
            e.si(e.TIZ1, nada, lambda: nace_junto(e.TIA))
            referencias(e.TIH)

        def mdrp():
            saca('D')
            mide(4, 'D', 'Z1', 'R0', 'Z0')
            referencias(e.TIOP // 16 % 2)

        def mirp():
            saca('A', 'D')
            e.si(igual(e.TIA, B - 1), lambda: pon('A', B), lambda: cvt(mala))
            mide(5, 'D', 'Z1', 'R0', 'Z0')
            e.si(e.TIZ1, nada, lambda: nace_junto(e.TIA))
            referencias(e.TIOP // 16 % 2)

        def ws():
            saca('A', 'B')
            e.si(self._indice('B', e.TINS),
                 lambda: e.escribe(e.TIB + self.AL, e.TIA))

        def rs():
            saca('B')
            pon('A', B)
            e.si(self._indice('B', e.TINS),
                 lambda: pon('A', e.lee(e.TIB + self.AL)))
            mete(e.TIA)

        def wcvt(entero):
            saca('A', 'B')
            if entero:
                pon('A', (e.TIA * 64 + B) % M)
            e.si(self._indice('B', e.TINC),
                 lambda: e.escribe(e.TIB + self.CV, e.TIA))

        def rcvt():
            saca('A')
            cvt(lambda: pon('A', B))
            mete(e.TIA)

        def gc():
            saca('D')
            mide(8, 'D', 'Z2')

        def scfs():
            saca('A', 'D')
            mide(9, 'D', 'Z2')

        def md():
            saca('D', 'A')
            # 0x49 da la actual y 0x4a la original
            mide(10, 'A', 'Z0', 'D', 'Z1')

        def dos(v):
            def f():
                saca('B', 'A')
                mete(v(e.TIA, e.TIB))
            return f

        def una(v):
            def f():
                saca('A')
                mete(v(e.TIA))
            return f

        def cero(x):
            return igual(x, B)

        def escala(k):
            def f():
                saca('B', 'A')
                pon('K', B + 64)
                if k == 1:          # DIV: A * 64 / B
                    pon('K', e.TIB)
                    pon('B', B + 64)
                pon('MD', k)
                pon('PU', 1)
            return f

        def redondo(k):
            def f():
                saca('A')
                pon('RE', 1)
                pon('PU', k)
            return f

        def delta():
            saca('A')
            pon('E', e.TISP - self.GU)
            e.si((B <= e.TIA) * (e.TIA * 2 + GUARDA <= e.TIE + 2 * B),
                 lambda: pon('SP', e.TISP - (e.TIA - B) * 2), mala)

        def super_():
            saca('A')
            pon('A', e.TIA % 256)
            pon('E', 64)
            e.si(e.TIH, lambda: pon('E', 45))
            pon('F', e.TIA // 64)
            pon('G', e.TIE)
            e.si(igual(e.TIF, 0), lambda: pon('G', e.TIE // 2))
            e.si(igual(e.TIF, 2), lambda: pon('G', e.TIE * 2))
            pon('F', e.TIA % 16)
            pon('A', e.TIG * (e.TIA // 16 % 4) // 4)
            # el umbral va con cuatro periodos de más y sin la fase
            e.si(e.TIF, lambda: pon('F', e.TIG * (e.TIF + 28) // 8),
                 lambda: pon('F', e.TIG * 5 - 1))
            pon('PER', e.TIG)
            pon('PHA', e.TIA)
            pon('THR', e.TIF - e.TIA)

        def info():
            saca('A')
            pon('E', B)
            e.si(e.TIA % 2, lambda: pon('E', B + 35))
            e.si(e.TIA // 32 % 2, lambda: pon('E', e.TIE + 4096))
            mete(e.TIE)

        def rueda():
            saca('A', 'B', 'D')
            mete(e.TIB)
            mete(e.TIA)
            mete(e.TID)

        def instctrl():
            saca('A', 'B')
            e.si(igual(e.TIA, B + 1) * igual(e.TIFAS, 2),
                 lambda: pon('GINH', 1 - cero(e.TIB)))

        def flippt():
            def va():
                saca('A')
                e.si(self._indice('A', e.TIN), lambda: e.escribe(
                    e.TIA + self.ON, 1 - e.lee(e.TIA + self.ON) % 2))
            repite(va)

        def fliprg():
            saca('A', 'B')

            def va():
                self._cuesta((e.TIA - B) // 8)
                pon('E', e.TIB - B)
                e.mientras(e.TIE + B <= e.TIA, lambda: (
                    e.escribe(e.TIE + self.ON, e.TIH), pon('E', e.TIE + 1)))
            e.si((B <= e.TIB) * (e.TIB <= e.TIA) * (e.TIA < e.TIN + B), va)

        def estado(n):
            return lambda: saca('G' + n)

        L = [(0x00, ejes), (0x06, lambda: (self._linea(), pon('NO', 1))),
             (0x08, lambda: (self._linea(), pon('NO', 2))), (0x0a, de_pila),
             (0x0c, lambda: a_pila('PX', 'PY')),
             (0x0d, lambda: a_pila('FX', 'FY')),
             (0x0e, lambda: (pon('FX', e.TIPX), pon('FY', e.TIPY),
                             pon('VE', 1))),
             (0x0f, self._isect)]
        L += [(0x10 + k, lambda k=k: rp(k)) for k in range(3)]
        L += [(0x13, zonas), (0x17, sloop),
              (0x18, lambda: self._rejilla(64, 0, 32)),
              (0x19, lambda: self._rejilla(64, 32, 32)),
              (0x1a, estado('MIN')), (0x1b, lambda: busca(2)),
              (0x1c, lambda: (saca('A'), jmp())), (0x1d, estado('CUT')),
              (0x1e, estado('SWC')),
              (0x1f, lambda: (saca('A'), pon('GSWV', (e.TIA * 64 + B) % M))),
              (0x20, lambda: (saca('A'), mete(e.TIA), mete(e.TIA))),
              (0x21, lambda: saca('A')), (0x22, lambda: pon('SP', self.PI)),
              (0x23, lambda: (saca('A', 'B'), mete(e.TIA), mete(e.TIB))),
              (0x24, lambda: (pon('A', e.TISP - self.PI + B), mete(e.TIA))),
              (0x25, cindex), (0x26, mindex), (0x27, alignpts), (0x28, mala),
              (0x29, utp), (0x2a, llama), (0x2c, fdef), (0x2d, endf),
              (0x2e, mdap), (0x30, self._iup), (0x32, shp), (0x34, shc),
              (0x36, shz), (0x38, shpix), (0x39, ip), (0x3a, msirp),
              (0x3c, alignrp), (0x3d, lambda: self._rejilla(32, 0, 16)),
              (0x3e, miap), (0x40, mala), (0x42, ws), (0x43, rs),
              (0x44, lambda: wcvt(False)), (0x45, rcvt), (0x46, gc),
              (0x48, scfs), (0x49, md), (0x4b, lambda: mete(e.TIUPM + B)),
              (0x4c, lambda: mete(e.TIUPM * 64 + B)),
              (0x4d, lambda: pon('GFLP', 1)), (0x4e, lambda: pon('GFLP', 0)),
              (0x4f, lambda: saca('A')),
              (0x50, dos(lambda a, b: B + (a < b))),
              (0x51, dos(lambda a, b: B + 1 - (b < a))),
              (0x52, dos(lambda a, b: B + (b < a))),
              (0x53, dos(lambda a, b: B + 1 - (a < b))),
              (0x54, dos(lambda a, b: B + igual(a, b))),
              (0x55, dos(lambda a, b: B + 1 - igual(a, b))),
              (0x56, redondo(2)), (0x57, redondo(3)),
              (0x58, lambda: (saca('A'), e.si(cero(e.TIA), lambda: busca(1)))),
              (0x59, nada),
              (0x5a, dos(lambda a, b: B + (1 - cero(a)) * (1 - cero(b)))),
              (0x5b, dos(lambda a, b: B + 1 - cero(a) * cero(b))),
              (0x5c, una(lambda a: B + cero(a))), (0x5d, delta),
              (0x5e, lambda: saca('A')),
              (0x60, dos(lambda a, b: (a + b + B) % M)), (0x61, dos(dif)),
              (0x62, escala(1)), (0x63, escala(2)),
              (0x64, lambda: (saca('A'), self.signo('A', 'E', 'W'),
                              mete((e.TIE + B) % M))),
              (0x65, una(lambda a: (2 * B - a) % M)),
              (0x66, una(lambda a: a // 64 * 64)),
              (0x67, una(lambda a: (a + 63) // 64 * 64 % M)),
              (0x68, redondo(1)), (0x6c, nada), (0x70, lambda: wcvt(True)),
              (0x71, delta), (0x76, super_), (0x78, jr),
              (0x7a, lambda: self._rejilla(1, 0, 0)), (0x7b, mala),
              (0x7c, lambda: self._rejilla(64, 0, 63)),
              (0x7d, lambda: self._rejilla(64, 0, 0)),
              (0x7e, lambda: saca('A')), (0x80, flippt), (0x81, fliprg),
              (0x83, mala), (0x85, lambda: saca('A')),
              (0x86, lambda: (self._linea(), pon('NO', 3))), (0x88, info),
              (0x89, lambda: (saca('A'), busca(3))),
              (0x8a, rueda),
              (0x8b, lambda: (saca('B', 'A'), e.si(
                  e.TIA < e.TIB, lambda: pon('A', e.TIB)), mete(e.TIA))),
              (0x8c, lambda: (saca('B', 'A'), e.si(
                  e.TIB < e.TIA, lambda: pon('A', e.TIB)), mete(e.TIA))),
              (0x8d, lambda: saca('A')), (0x8e, instctrl), (0x8f, mala),
              (0xc0, mdrp), (0xe0, mirp)]
        assert [k for k, _ in L] == sorted(k for k, _ in L)
        return L
