"""Funciones de tipo 4 larguísimas, muchos píxeles a la vez.

Un programa con cientos de miles de operaciones seguidas, sin `if`, se va en leer
instrucciones.  Aquí cada instrucción se lee una vez por tira de píxeles:

  * `traduce` busca en el programa el primer tramo largo de cuentas con enteros (dup,
    exch, pop, copy, index, roll, add, mul, mod, and y xor), lo sigue con símbolos y
    lo deja como cuentas entre columnas.  Lo que solo mueve la pila desaparece, y un
    producto, dos sumas y el resto salen juntos.
  * `corre_lote` hace cada cuenta para toda la tira.

Lo de antes y lo de después del tramo va píxel a píxel por el camino de siempre, y
la tira en la que algún número no sea un entero pequeño, entera.

Un valor de la pila es  A * B + C + K  (o A * M + C + K, si B es 0), con A, B y C
columnas; o eso mismo sin la C y con ella mezclada por `xor`.
"""
from puro import ex, igual

UNO = 1 << 32
ANCHO = 1024            # píxeles de una tira
PASO = ANCHO + 40       # de una columna a otra
COLUMNAS = 25           # la 0 es de ceros; hasta ENTRADAS, lo que había en la pila
ENTRADAS = 8
MAX_ALTO = 16           # valores de la pila al llegar al tramo
MIN_CUENTAS = 256
MAX_CUENTAS = 260_000
MITAD = 32              # donde empieza la pila de símbolos
TOPE_ENTERO = 1 << 14   # de lo que entra
H = 1 << 45             # para dividir multiplicando

T, A, B, M, C, KK, U = range(7)         # campos de un símbolo; U = cota
SIMBOLO = 7
CUENTA = 8              # clase, A, B o M, C, K, módulo, su inversa, destino
(MODB, MODM, XORB, XORM) = range(1, 5)

SY = 0                                  # pila de símbolos
UL = SY + SIMBOLO * 2 * MITAD           # columnas en uso
SA = UL + COLUMNAS                      # columnas que quedan en la pila
XT = SA + 2 * MITAD                     # xor de seis en seis bits
CO = XT + 4096                          # columnas
GU = CO + COLUMNAS * PASO               # la pila de cada píxel al llegar
CU = GU + MAX_ALTO * PASO               # cuentas
TOTAL = CU + CUENTA * MAX_CUENTAS

NOMBRES = ['FQ' + s for s in (
    # del tramo: función, si vale, dónde empieza y acaba, entradas, salidas y
    # hasta qué cuenta
    'FU', 'OK', 'DE', 'HA', 'NE', 'NS', 'CU',
    # traducción
    'P', 'O', 'V', 'S', 'B', 'E', 'N', 'MAL', 'I', 'J', 'D', 'T', 'W', 'IN', 'Z2', 'CA',
    # símbolos en curso
    '1T', '1A', '1B', '1M', '1C', '1K', '1U',
    '2T', '2A', '2B', '2M', '2C', '2K', '2U', 'C1', 'C2', 'M1', 'M2',
    # cuentas
    'PA', 'PB', 'PC', 'PD', 'FI', 'X', 'Y', 'Z', 'R', 'L',
    # la tira: paso, píxel, cuántos, alto de la pila, siguiente y coordenadas
    'FA', 'K', 'C', 'AL', 'QX', 'QY', 'U', 'DU', 'VV', 'DV', 'QN', 'PX', 'PY', 'SI')]


class Lotes:
    """Parte de `funcion_lee.Lectura`, que pone en LO dónde empieza su trozo"""

    LO = 0

    def _lo(self, t, i=0):
        return ex(self.B + self.LO + t) + i

    def _sim(self, i, campo):
        return self._lo(SY + campo, i * SIMBOLO)

    def _fila(self, i, k):
        """El píxel k de la columna i"""
        return self._lo(CO, i * PASO) + k

    def _falla(self):
        self.e.pon('FQMAL', 1)

    # ==================================================================
    # traducción
    # ==================================================================
    def _nueva(self):
        """FQD = una columna que no use nadie más que el símbolo FQL"""
        e = self.e
        e.pon('FQI', 0)
        # las de entrada que aún no se han pedido no se tocan
        e.mientras(e.FQI < COLUMNAS, lambda: (
            e.escribe(self._lo(UL, e.FQI),
                      igual(e.FQI, 0) + (e.FQE < e.FQI) * (e.FQI < 1 + ENTRADAS)),
            e.pon('FQI', e.FQI + 1)))
        e.pon('FQI', e.FQB)

        def ocupa():
            for c in (A, B, C):
                e.escribe(self._lo(UL, e.lee(self._sim(e.FQI, c))), 1)
        e.mientras(e.FQI < e.FQS, lambda: (
            e.si(1 - igual(e.FQI, e.FQL), ocupa), e.pon('FQI', e.FQI + 1)))
        e.pon('FQD', 1)
        e.mientras((e.FQD < COLUMNAS) * e.lee(self._lo(UL, e.FQD)),
                   lambda: e.pon('FQD', e.FQD + 1))
        e.si(COLUMNAS - 1 < e.FQD, lambda: (self._falla(), e.pon('FQD', 1)))

    def _anota(self):
        """El símbolo de FQL, como cuenta: queda en una columna.  Si FQV, el
        resto de dividir por él"""
        e = self.e
        self._nueva()
        self._lee_simbolo(1, e.FQL)
        # sin módulo vale uno mayor que la cota
        e.pon('FQW', e.FQV)
        e.si(igual(e.FQV, 0), lambda: e.pon('FQW', e.FQ1U + 1))
        # que ni la cuenta ni la inversa se salgan; con xor, un módulo de 4096
        e.si(((1 << 31) - 1 < e.FQ1U) + ((1 << 18) - 1 < e.FQ1U // e.FQW)
             + e.FQV * ((1 << 14) < e.FQV)
             + (1 < e.FQ1T), self._falla)
        e.si(e.FQ1T, lambda: e.si(
            (0 < ex(4096) % e.FQW) + igual(e.FQV, 0), self._falla))
        e.pon('FQJ', self._lo(CU, e.FQCU * CUENTA))
        # sin módulo, la inversa es cero: no se resta nada
        e.pon('FQR', 0)
        e.si(e.FQV, lambda: e.pon('FQR', ex(H) // e.FQW + 1))
        e.pon('FQT', e.FQ1T * 2 + 2)
        e.pon('FQI', e.FQ1M)
        e.si(e.FQ1B, lambda: (e.pon('FQT', e.FQT - 1),
                              e.pon('FQI', self._fila(e.FQ1B, 0))))
        for k, v in enumerate((e.FQT, self._fila(e.FQ1A, 0), e.FQI,
                               self._fila(e.FQ1C, 0), e.FQ1K, e.FQW,
                               e.FQR, self._fila(e.FQD, 0))):
            e.escribe(e.FQJ + k, v)
        e.pon('FQCU', e.FQCU + 1)
        e.si(MAX_CUENTAS - 1 < e.FQCU, self._falla)
        for k, v in enumerate((0, 0, 0, 0, e.FQD, 0, e.FQW - 1)):
            e.escribe(self._sim(e.FQL, k), v)

    def _lee_simbolo(self, n, i):
        for k, c in enumerate('TABMCKU'):
            self.e.pon('FQ%d%s' % (n, c), self.e.lee(self._sim(i, k)))

    def _pon_simbolo(self, n, i):
        for k, c in enumerate('TABMCKU'):
            self.e.escribe(self._sim(i, k), getattr(self.e, 'FQ%d%s' % (n, c)))

    def _asegura(self):
        """Que haya FQN símbolos: los que falten, entradas por debajo de todo"""
        e = self.e

        def pide():
            e.pon('FQE', e.FQE + 1)
            e.pon('FQB', e.FQB - 1)
            for k, v in enumerate((0, 0, 0, 0, e.FQE, 0, TOPE_ENTERO - 1)):
                e.escribe(self._sim(e.FQB, k), v)
        e.si(MITAD // 2 < e.FQN, self._falla)
        e.mientras((e.FQS < e.FQB + e.FQN) * (e.FQE < ENTRADAS), pide)
        e.si(e.FQS < e.FQB + e.FQN, self._falla)

    def _traduce_una(self, COD):
        """La instrucción de FQP.  Si algún símbolo tiene que estar en una
        columna y no lo está, solo hace eso: se vuelve a intentar.

        2 es el símbolo de arriba y 1 el de debajo.  FQL = el que hay que anotar
        (0, ninguno); con FQV la instrucción es ese resto y no se repite"""
        e = self.e
        e.pon('FQO', e.lee(e.FQP))
        op = lambda *ns: sum((igual(e.FQO, COD[n]) for n in ns), ex(0))
        for n in 'VLXR':
            e.pon('FQ' + n, 0)
        # FQT = clase: 1 literal, 2 nada, 3 dos símbolos, 4 uno, 5 con cuántos
        e.pon('FQY', op('LIT') + op('NOP') * 2 + op(
            'add', 'mul', 'mod', 'and', 'xor', 'exch') * 3
            + op('dup', 'pop', 'cvi') * 4 + op('index', 'copy', 'roll') * 5)
        e.si(igual(e.FQY, 0), self._falla)
        e.pon('FQN', (2 < e.FQY) + igual(e.FQY, 3) + op('roll'))
        self._asegura()
        si = lambda cond, f: e.si(cond * (1 - e.FQMAL), f)
        si(igual(e.FQY, 1), self._literal)
        si(2 < e.FQY, lambda: self._lee_simbolo(2, e.FQS - 1))
        si((2 < e.FQY) * (1 < e.FQN), lambda: self._lee_simbolo(1, e.FQS - 2))
        # de cada uno, si es una constante y si hay que anotarlo para usarlo
        for n in (1, 2):
            g = lambda c: getattr(e, 'FQ%d%s' % (n, c))
            e.pon('FQC%d' % n, igual(g('T') + g('A') + g('C'), 0))
            e.pon('FQM%d' % n, 0 < g('T') + g('A') + g('K') * g('C'))
        quita = lambda n: e.pon('FQS', e.FQS - n)
        cima = lambda k: e.pon('FQL', e.FQS - k)

        # --- uno ---
        def dup():
            e.si(e.FQM2, lambda: cima(1), lambda: (
                self._pon_simbolo(2, e.FQS), e.pon('FQS', e.FQS + 1)))
        si(op('pop'), lambda: quita(1))
        si(op('dup'), dup)
        # al principio del tramo lo que hay puede no ser entero
        si(op('cvi'), lambda: e.si(e.FQ2T + igual(e.FQCU, 0), self._falla))

        # --- con cuántos ---
        def cuantos():
            e.pon('FQN', e.FQ2K)

            def rueda():
                e.pon('FQR', e.FQ2K)
                e.pon('FQX', e.FQ2T)
                e.pon('FQN', e.FQ1K)
                e.si(igual(e.FQC1, 0), self._falla)
            e.si(op('roll'), rueda)
            e.si(e.FQ2A + e.FQ2C + (0 < e.FQ2T) * (1 - op('roll')), self._falla)
            e.pon('FQW', e.FQN + op('index'))       # símbolos que toca
            e.pon('FQN', e.FQW + 1 + op('roll'))
        si(igual(e.FQY, 5), cuantos)
        si(igual(e.FQY, 5), self._asegura)

        def copia():
            """FQZ2 de los FQW de debajo del número, repetidos"""
            quita(1)
            e.pon('FQZ2', e.FQW)
            e.si(op('index'), lambda: e.pon('FQZ2', 1))
            e.pon('FQJ', e.FQS)

            def uno():
                self._lee_simbolo(1, e.FQS - e.FQW)
                e.si(e.FQ1T + e.FQ1A + e.FQ1K * e.FQ1C, lambda: (
                    e.pon('FQL', e.FQS - e.FQW), e.pon('FQZ2', 0)), lambda: (
                    self._pon_simbolo(1, e.FQS), e.pon('FQS', e.FQS + 1),
                    e.pon('FQZ2', e.FQZ2 - 1)))
            e.mientras(e.FQZ2, uno)
            # a medias no: se anota ese y se empieza otra vez
            e.si(e.FQL, lambda: e.pon('FQS', e.FQJ + 1))
            # el sitio que hay que anotar, sin contar lo ya repetido
            e.si(e.FQL * (e.FQJ < e.FQL + 1),
                 lambda: e.pon('FQL', e.FQL - e.FQW))
        si(op('index', 'copy'), copia)

        def gira():
            quita(2)

            def vuelta():
                """el de arriba baja a lo más hondo"""
                self._lee_simbolo(1, e.FQS - 1)
                e.pon('FQI', e.FQS - 1)

                def corre():
                    for k in range(SIMBOLO):
                        e.escribe(self._sim(e.FQI, k),
                                  e.lee(self._sim(e.FQI - 1, k)))
                    e.pon('FQI', e.FQI - 1)
                e.mientras(e.FQS - e.FQW < e.FQI, corre)
                self._pon_simbolo(1, e.FQI)
                e.pon('FQR', e.FQR - 1)

            def cuantas():
                e.pon('FQR', e.FQR % e.FQW)
                e.si(e.FQX * e.FQR, lambda: e.pon('FQR', e.FQW - e.FQR))
            e.si(e.FQW, cuantas, lambda: e.pon('FQR', 0))
            e.mientras(e.FQR, vuelta)
        si(op('roll'), gira)

        # --- dos: el resultado queda en 1 ---
        # 2, el que es más sencillo; para el resto, el módulo
        def cambia():
            for c in ['1' + c for c in 'TABMCKU'] + ['C1', 'M1']:
                o = c.replace('1', '2')
                e.pon('FQT', getattr(e, 'FQ' + c))
                e.pon('FQ' + c, getattr(e, 'FQ' + o))
                e.pon('FQ' + o, e.FQT)
            e.pon('FQX', 1)
        si(op('add', 'mul', 'xor') * e.FQM2 * (1 - e.FQM1)
           + op('mul', 'and') * e.FQC1 * (1 - e.FQC2), cambia)
        # dónde están ahora 1 y 2
        ese1 = lambda: cima(ex(2) - e.FQX)
        ese2 = lambda: cima(e.FQX + 1)
        si(op('exch'), lambda: (self._pon_simbolo(2, e.FQS - 2),
                                self._pon_simbolo(1, e.FQS - 1)))
        si(op('add') * (0 < e.FQ1T + e.FQ2T)
           + op('xor') * (0 < e.FQC1 + e.FQC2), self._falla)

        def suma():
            e.si((0 < e.FQ1A) * (0 < e.FQ2A), ese2, lambda: e.si(
                (0 < e.FQ1C) * (0 < e.FQ2C), lambda: e.si(
                    e.FQ1A, ese1, lambda: e.si(e.FQ2A, ese2, por_uno))))
            e.si(igual(e.FQL, 0), junta)

        def por_uno():
            """la columna de 1, como producto"""
            e.pon('FQ1A', e.FQ1C)
            e.pon('FQ1B', 0)
            e.pon('FQ1M', 1)
            e.pon('FQ1C', 0)

        def junta():
            e.si(e.FQ2A, lambda: [e.pon('FQ1' + c, getattr(e, 'FQ2' + c))
                                  for c in 'ABM'])
            for c in 'CKU':
                e.pon('FQ1' + c, getattr(e, 'FQ1' + c) + getattr(e, 'FQ2' + c))
        si(op('add'), suma)

        def producto():
            def por_k():
                e.si(e.FQC1, lambda: e.pon('FQ1K', e.FQ1K * e.FQ2K), lambda: (
                    por_uno(), e.pon('FQ1M', e.FQ2K)))
            e.si(e.FQM1, ese1, lambda: e.si(e.FQM2, ese2, lambda: (
                e.si(e.FQC2, por_k, lambda: (
                    por_uno(), e.pon('FQ1B', e.FQ2C))),
                e.pon('FQ1U', e.FQ1U * e.FQ2U))))
        si(op('mul'), producto)

        def mezcla():
            def ya():
                e.si(e.FQ1C, por_uno)
                e.pon('FQ1C', e.FQ2C)
                e.pon('FQ1T', e.FQ1T + 1)
                e.pon('FQ1U', e.FQ1U + e.FQ2U)
            e.si(e.FQM2, ese2, lambda: e.si(
                (0 < e.FQ1A) * (0 < e.FQ1C), ese1, ya))
        si(op('xor'), mezcla)

        def resto():
            e.pon('FQV', e.FQ2K + op('and'))
            e.si((1 - e.FQC2) + (e.FQV < 2), lambda: (
                self._falla(), e.pon('FQV', 2)))
            # `and` con una máscara: potencia de dos
            e.si(op('and') * (0 < ex(1 << 16) % e.FQV), self._falla)
            e.pon('FQL', e.FQS - 2)
            # si el número ya es menor y está solo, sobra
            e.si((e.FQ1U < e.FQV) * (1 - e.FQM1), lambda: (
                e.pon('FQV', 0), e.pon('FQL', 0)))
        si(op('mod', 'and'), resto)
        si(op('add', 'mul', 'xor', 'mod', 'and') * (igual(e.FQL, 0)
                                                     + (0 < e.FQV)), lambda: (
            quita(1), self._pon_simbolo(1, e.FQS - 1),
            e.si((1 << 31) - 1 < e.FQ1U, self._falla)))
        e.pon('FQZ2', 0)
        si(0 < e.FQL, lambda: (e.pon('FQZ2', igual(e.FQV, 0)), self._anota()))

    def _literal(self):
        e = self.e
        e.pon('FQT', e.lee(e.FQP + 1))
        for c in 'TABMC':
            e.pon('FQ1' + c, 0)
        # T = 2: negativo, que solo vale para `roll`
        e.si((1 << 63) - 1 < e.FQT, lambda: (
            self._neg('FQT'), e.pon('FQ1T', 2)))
        e.si((e.FQT % UNO) + ((1 << 48) - 1 < e.FQT), self._falla)
        e.pon('FQ1K', e.FQT // UNO)
        e.pon('FQ1U', e.FQ1K)
        self._pon_simbolo(1, e.FQS)
        e.pon('FQS', e.FQS + 1)
        e.si(2 * MITAD - 4 < e.FQS, self._falla)

    def _apunta_corte(self):
        """Si toda la pila son columnas, hasta aquí puede llegar el tramo"""
        e = self.e
        campo = lambda c: e.lee(self._sim(e.FQI, c))

        def cada(cuerpo):
            e.pon('FQI', e.FQB)
            e.mientras(e.FQI < e.FQS, lambda: (
                cuerpo(), e.pon('FQI', e.FQI + 1)))
        e.pon('FQT', 0)
        cada(lambda: e.pon('FQT', e.FQT + campo(T) + campo(A) + campo(KK)
                           + igual(campo(C), 0)))

        def vale():
            cada(lambda: e.escribe(self._lo(SA, e.FQI - e.FQB), campo(C)))
            e.pon('FQHA', e.FQP)
            e.pon('FQNE', e.FQE)
            e.pon('FQNS', e.FQS - e.FQB)
            e.pon('FQIN', e.FQCU)
        e.si(igual(e.FQT, 0), vale)

    def traduce(self, COD):
        """FQOK = la función FENO tiene un tramo que vale la pena"""
        e = self.e
        e.pon('FQOK', 0)
        e.pon('FQP', e.lee(self._k('datos')))
        e.pon('FQFI', e.FQP + e.lee(self._k('datos', 1)))
        e.pon('FQZ', 0)         # si hay tramo empezado

        def empieza():
            e.pon('FQZ', 1)
            e.pon('FQDE', e.FQP)
            for n, v in (('S', MITAD), ('B', MITAD), ('E', 0), ('MAL', 0),
                         ('CU', 0), ('IN', 0)):
                e.pon('FQ' + n, v)

        def paso():
            e.si(igual(e.FQZ, 0), empieza)
            e.pon('FQCA', e.FQCU)
            self._traduce_una(COD)

            def bien():
                # FQZ2 = se ha anotado algo y hay que repetirla
                e.pon('FQP', e.FQP + 2)
                # solo se mira al apuntar una cuenta
                e.si(e.FQCA < e.FQCU, self._apunta_corte)

            def mal():
                e.pon('FQZ', 0)
                e.si(MIN_CUENTAS < e.FQIN, lambda: (
                    e.pon('FQOK', 1), e.pon('FQFI', e.FQP)),
                    lambda: (
                        # los saltos y los bucles, enteros
                        e.pon('FQT', e.lee(e.FQP)),
                        e.pon('FQP', e.FQP + 2),
                        e.si(igual(e.FQT, COD['JF']) + igual(e.FQT, COD['JMP'])
                             + igual(e.FQT, COD['BUC']),
                             lambda: e.pon('FQP', e.lee(e.FQP - 1)))))
            e.si(e.FQMAL, mal, lambda: e.si(igual(e.FQZ2, 0), bien))
        # con menos instrucciones no puede haber nada
        e.si(e.lee(self._k('datos', 1)) < 8 * MIN_CUENTAS,
             lambda: e.pon('FQFI', e.FQP))
        e.mientras(e.FQP < e.FQFI, paso)
        e.si(igual(e.FQOK, 0) * e.FQZ * (MIN_CUENTAS < e.FQIN),
             lambda: e.pon('FQOK', 1))
        e.si(e.FQOK, self._prepara_lote)

    def _prepara_lote(self):
        """Ceros, y la tabla de xor"""
        e = self.e
        e.pon('FQCU', e.FQIN)
        e.pon('FQI', 0)
        e.mientras(e.FQI < ANCHO + 4, lambda: (
            e.escribe(self._fila(0, e.FQI), 0), e.pon('FQI', e.FQI + 1)))
        e.pon('FQI', 0)

        def uno():
            e.pon('FQX', e.FQI // 64)
            e.pon('FQY', e.FQI % 64)
            e.pon('FQT', 0)
            e.pon('FQW', 1)
            e.mientras(e.FQW < 64, lambda: (
                e.pon('FQT', e.FQT + igual(e.FQX % 2 + e.FQY % 2, 1) * e.FQW),
                e.pon('FQX', e.FQX // 2), e.pon('FQY', e.FQY // 2),
                e.pon('FQW', e.FQW * 2)))
            e.escribe(self._lo(XT, e.FQI), e.FQT)
            e.pon('FQI', e.FQI + 1)
        e.mientras(e.FQI < 4096, uno)

    # ==================================================================
    # cuentas
    # ==================================================================
    def corre_lote(self):
        """Las cuentas del tramo para los FQC primeros píxeles"""
        e = self.e
        e.pon('FQP', self._lo(CU))
        e.pon('FQI', e.FQP + e.FQCU * CUENTA)

        def cuenta():
            p = e.FQP
            for n, k in (('FQO', 0), ('FQPA', 1), ('FQPB', 2), ('FQPC', 3),
                         ('FQX', 4), ('FQW', 5), ('FQV', 6), ('FQPD', 7)):
                e.pon(n, e.lee(p + k))
            e.pon('FQFI', e.FQPD + e.FQC)
            e.pon('FQP', p + CUENTA)

            def bucle(cuadro, columna):
                def f():
                    e.mientras(e.FQPD < e.FQFI, lambda: (
                        [cuadro(i, columna) for i in range(4)],
                        [e.pon(n, getattr(e, n) + 4)
                         for n in ('FQPA', 'FQPC', 'FQPD')
                         + (('FQPB',) if columna else ())]))
                return f

            def base(i, columna):
                """FQZ = A * B + K"""
                e.pon('FQZ', e.lee(e.FQPA + i)
                      * (e.lee(e.FQPB + i) if columna else e.FQPB) + e.FQX)

            def resto(i, columna):
                base(i, columna)
                e.pon('FQZ', e.FQZ + e.lee(e.FQPC + i))
                e.escribe(e.FQPD + i, e.FQZ - e.FQZ * e.FQV // H * e.FQW)

            def mezcla(i, columna):
                base(i, columna)
                e.pon('FQZ', e.FQZ % 4096)
                e.pon('FQR', e.FQZ % 64)
                e.pon('FQY', e.lee(e.FQPC + i) % 4096)
                e.pon('FQT', e.FQY % 64)
                e.pon('FQZ', e.lee(self._lo(
                    XT, e.FQZ - e.FQR + e.FQY // 64)) * 64
                    + e.lee(self._lo(XT, e.FQR * 64 + e.FQT)))
                # el módulo divide a 4096
                e.escribe(e.FQPD + i, e.FQZ - e.FQZ * e.FQV // H * e.FQW)
            e.si(e.FQO < XORB,
                 lambda: e.si(e.FQO < MODM, bucle(resto, True),
                              bucle(resto, False)),
                 lambda: e.si(e.FQO < XORM, bucle(mezcla, True),
                              bucle(mezcla, False)))
        e.mientras(e.FQP < e.FQI, cuenta)

    # ==================================================================
    # la tira
    # ==================================================================
    # FQFA: 1 se junta la pila de cada píxel al llegar al tramo; 3, el píxel FQK
    # sigue tras él.  Quien pide el color deja en FQQN los píxeles que quedan en la
    # fila (0 = sin tiras), en FQPX y FQPY dónde está, y en FQU, FQDU, FQVV y FQDV
    # las coordenadas y lo que cambian, con 40 bits de fracción.
    def _pon_entradas(self):
        """Las del píxel FQK"""
        e = self.e
        for i, (u, d) in enumerate((('FQU', 'FQDU'), ('FQVV', 'FQDV'))):
            e.pon('FEX', getattr(e, u) + getattr(e, d) * e.FQK)
            self._abs('FEX', 'FES')
            e.pon('FEX', e.FEX // 256)
            e.si(e.FES * (0 < e.FEX), lambda: self._neg('FEX'))
            e.escribe(self._dir(0, i), e.FEX)

    def empieza_tira(self, COD):
        e = self.e

        def nueva():
            def mira():
                e.pon('FQFU', 1)
                e.pon('FQOK', 0)
                e.pon('FENO', 0)
                e.si(e.FSLIS, lambda: e.si(igual(e.lee(e.FSLIS), 1), lambda: (
                    e.pon('FENO', e.lee(e.FSLIS + 1)))))
                e.si(e.FENO, lambda: e.si(
                    self._num('FunctionType'), lambda: e.si(
                        igual(self._val('FunctionType'), 4 * UNO),
                        lambda: self.traduce(COD))))
            e.si(igual(e.FQFU, 0), mira)

            def junta():
                e.pon('FQFA', 1)
                e.pon('FQK', 0)
                e.pon('FQMAL', 0)
                e.pon('FQAL', 0)
                e.pon('FQC', e.FQQN)
                e.si(ANCHO < e.FQC, lambda: e.pon('FQC', ANCHO))
            e.si(e.FQOK, junta)

        def otra():
            e.pon('FQFA', 3)
        e.si((e.FQK < e.FQC) * igual(e.FQPX, e.FQQX) * igual(e.FQPY, e.FQQY),
             otra, nueva)
        e.si(e.FQFA, self._pon_entradas)

    def sigue_tira(self):
        """Tras el píxel FQK: FQSI = hay que calcular otro"""
        e = self.e

        def juntado():
            e.pon('FQK', e.FQK + 1)
            e.si(e.FQMAL + igual(e.FQK, e.FQC), lambda: (
                e.pon('FQK', 0),
                e.si(e.FQMAL, lambda: None, self._columnas),
                # si algo no cuadra, por el camino de siempre
                e.si(e.FQMAL, lambda: (e.pon('FQFA', 0), e.pon('FQOK', 0),
                                       e.pon('FQC', 0)),
                     lambda: e.pon('FQFA', 3))))
            self._pon_entradas()
            e.pon('FQSI', 1)

        def hecho():
            e.pon('FQK', e.FQK + 1)
            e.pon('FQQX', e.FQPX + 1)
            e.pon('FQQY', e.FQPY)
        e.si(igual(e.FQFA, 1), juntado, hecho)

    def _columnas(self):
        """Lo que había en la pila, a las columnas de entrada; y las cuentas"""
        e = self.e
        e.si(e.FQAL < e.FQNE, self._falla)
        e.pon('FQD', 1)

        def una():
            e.pon('FQI', 0)
            e.pon('FQPA', self._lo(GU, (e.FQAL - e.FQD) * PASO))

            def dato():
                e.pon('FQX', e.lee(e.FQPA + e.FQI))
                e.si(e.FQX % UNO + (TOPE_ENTERO * UNO - 1 < e.FQX), self._falla)
                e.escribe(self._fila(e.FQD, e.FQI), e.FQX // UNO)
                e.pon('FQI', e.FQI + 1)
            e.mientras(e.FQI < e.FQC, dato)
            e.pon('FQD', e.FQD + 1)
        e.mientras((e.FQD < e.FQNE + 1) * (1 - e.FQMAL), una)
        e.si(1 - e.FQMAL, self.corre_lote)

    def guarda_pila(self):
        """La pila del píxel FQK, que ha llegado al tramo"""
        e = self.e
        e.si(igual(e.FQK, 0), lambda: e.pon('FQAL', e.FESP))
        e.si((1 - igual(e.FQAL, e.FESP)) + (MAX_ALTO < e.FESP)
             + (1 - e.FNOK) + (1 - igual(e.FEPC, e.FQDE)), self._falla)
        e.pon('FQI', 0)

        def uno():
            e.si(e.lee(self._dir(self.PILA + 1, e.FQI * 2)), self._falla)
            e.escribe(self._lo(GU, e.FQI * PASO) + e.FQK,
                      e.lee(self._dir(self.PILA, e.FQI * 2)))
            e.pon('FQI', e.FQI + 1)
        e.mientras((e.FQI < e.FESP) * (1 - e.FQMAL), uno)

    def pon_pila(self):
        """Lo contrario, con lo que deja el tramo"""
        e = self.e
        e.pon('FEPC', e.FQHA)
        e.pon('FESP', 0)

        def mete(v):
            e.escribe(self._dir(self.PILA, e.FESP * 2), v)
            e.escribe(self._dir(self.PILA + 1, e.FESP * 2), 0)
            e.pon('FESP', e.FESP + 1)
        e.mientras(e.FESP < e.FQAL - e.FQNE, lambda: mete(
            e.lee(self._lo(GU, e.FESP * PASO) + e.FQK)))
        e.pon('FQI', 0)
        e.mientras(e.FQI < e.FQNS, lambda: (
            mete(e.lee(self._fila(e.lee(self._lo(SA, e.FQI)), e.FQK)) * UNO),
            e.pon('FQI', e.FQI + 1)))
