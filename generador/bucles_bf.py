"""Bucles escritos vuelta a vuelta en una función de tipo 4.

PostScript de calculadora no tiene bucles, así que un programa que itera trae sus
vueltas una detrás de otra.  Al compilar, cada tramo que acaba en un `if` de fuera
se ejecuta con símbolos: queda un grafo de cuentas y qué deja en cada sitio de la
pila.  Si dos tramos seguidos hacen las mismas cuentas, da igual con qué palabras,
el segundo no se guarda: solo se cuenta.

  tramo A | BUC fin | cuántas veces más, ... y el grafo como código de registros

BUC repite A.  Mientras los números quepan va por el código de registros, que no
mueve la pila; si no, vuelve a pasar por A.  Una vuelta que no cumple la condición
no cambia nada, así que las demás tampoco; y si el estado se repite, el periodo
dice cómo acaba.

La vuelta también puede ser de dos tramos distintos, A B A B: el código es el de
los dos seguidos, y el que no cumple su condición se salta.  Los contadores no se
sacan de la cuenta de vueltas sino de lo que cambian en un periodo.
"""
from puro import ex, igual

UNO = 1 << 32
MIT = 1 << 63
TODO = (1 << 64) - 1

# grafo: hash, operación, sus dos nodos (o el valor), si hace falta y dónde está
CAMPOS = 6
MAX_NODOS = 96
BASE = 128              # el tope de la pila al empezar el tramo
MAX_HONDO = 32          # valores de la pila que usa una vuelta
MAX_ROLL = 32
MAX_VECES = 1 << 20
SALTA = 1               # en un COP: no copia, salta

K, IN, MUL, ADD, SUB, ABS, SEN, MOV, COP, FIN, SALE = range(1, 12)
LT, GE, EQ, NE = range(12, 16)      # la contraria es la del bit bajo

# cabecera del bucle: veces, tramo, hondo, código, estados, contadores y, si
# la vuelta es de dos tramos, dónde empieza el segundo y su código
(VECES, TRAMO, HONDO, CODIGO, EST, NEST, CON, NCON, CERO, TRAMO2,
 CODIGO2) = range(11)
CASAS = 11

NOMBRES = ['FB' + s for s in (
    # tramo: principio, el anterior y su firma, bucle abierto, si acaba
    'I', 'AN', 'FA', 'D', 'F',
    # los dos de antes de esos, y qué se espera en un bucle de dos tramos
    'AN2', 'FA2', 'AN3', 'FA3', 'DOS', 'FIR1', 'FIR2', 'CR',
    # paso de `cierra_tramo` y el tramo que toca
    'PA', 'DE', 'HA',
    # símbolos: mal, nodos, tope, condición, hondo, sitio, operación...
    'X', 'N', 'S', 'C', 'H', 'P', 'O', 'V', 'A', 'B', 'R', 'T', 'U', 'J', 'M',
    'G', 'Q', 'Z', 'E', 'W',
    # ejecución: activo, vueltas que quedan, dadas, código, guardado
    'RO', 'RL', 'RK', 'RP', 'RG', 'RT', 'RV', 'RA', 'RS',
    # si ha cambiado algo, si es de dos tramos y por dónde seguir despacio
    'RC', 'RD', 'RI')]

_M1, _M2, _M3 = 0x9E3779B97F4A7C15, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9


class Bucles:
    """Parte de `funcion_bf.Funciones`; las tablas empiezan en self.TB"""

    TAM = CAMPOS * (MAX_NODOS + 1) + 2 * BASE + BASE + MAX_ROLL + MAX_HONDO

    def _nd(self, n, campo):
        return ex(self.B + self.TB + campo) + n * CAMPOS

    def _pl(self, i):
        return ex(self.B + self.TB + CAMPOS * (MAX_NODOS + 1)) + i

    def _sal(self, i):
        """De cada sitio de la pila: 1 si es un contador; luego, su origen"""
        return self._pl(2 * BASE) + i

    def _tmp(self, i):
        return self._pl(3 * BASE) + i

    def _uso(self, i):
        """Qué hacen con el sitio i los dos tramos de una vuelta: 0 nada, 1
        suma de una constante, 2 leerlo, 4 cambiarlo"""
        return self._tmp(MAX_ROLL - (BASE - MAX_HONDO)) + i

    def _mal(self):
        self.e.pon('FBX', 1)

    def _para(self, n, tope, cuerpo):
        e = self.e
        e.pon(n, 0)
        e.mientras(getattr(e, n) < tope, lambda: (
            cuerpo(), e.pon(n, getattr(e, n) + 1)))

    # --- compilación ---
    def abre_tramos(self):
        for n, v in (('FBI', self.e.FNAL), ('FBFA', 0), ('FBD', 0),
                     ('FBFA2', 0), ('FBFA3', 0), ('FBDOS', 0)):
            self.e.pon(n, v)

    def _hace_nodo(self, d, op, a, b=0, hoja=False):
        """d = el nodo (op, a, b), nuevo o el que ya lo calculaba"""
        e = self.e
        e.pon('FBU', a)
        e.pon('FBJ', b)
        if hoja:
            e.pon('FBG', ex(op) * _M3 + e.FBU * _M1)
        else:
            e.pon('FBG', ex(op) * _M3 + e.lee(self._nd(e.FBU, 0)) * _M1)
            e.si(e.FBJ, lambda: e.pon(
                'FBG', e.FBG + e.lee(self._nd(e.FBJ, 0)) * _M2))
        e.pon('FBG', e.FBG % UNO * _M2 + e.FBG // UNO * _M3 + 1)
        e.escribe(self._nd(0, 0), e.FBG)
        e.pon('FBZ', e.FBN)
        e.mientras(1 - igual(e.lee(self._nd(e.FBZ, 0)), e.FBG),
                   lambda: e.pon('FBZ', e.FBZ - 1))

        def nuevo():
            def cabe():
                e.pon('FBN', e.FBN + 1)
                e.pon('FBZ', e.FBN)
                for k, v in enumerate((e.FBG, op, e.FBU, e.FBJ, 0, 0)):
                    e.escribe(self._nd(e.FBZ, k), v)
            e.si(e.FBN < MAX_NODOS, cabe, lambda: (self._mal(),
                                                   e.pon('FBZ', 1)))
        e.si(igual(e.FBZ, 0), nuevo)
        e.pon(d, e.FBZ)

    def _op(self, n):
        return self.e.lee(self._nd(n, 1))

    def _mira(self, d, i):
        """d = nodo que hay en el sitio i de la pila"""
        e = self.e
        e.pon('FBW', i)
        e.pon(d, e.lee(self._pl(e.FBW)))

        def entrada():
            self._hace_nodo(d, IN, ex(BASE - 1) - e.FBW, hoja=True)
            e.escribe(self._pl(e.FBW), getattr(e, d))
        e.si(igual(getattr(e, d), 0), entrada)
        e.si(e.FBW < BASE - e.FBH, lambda: e.pon('FBH', ex(BASE) - e.FBW))

    def _saca(self, d):
        e = self.e
        e.si(e.FBS < BASE - MAX_HONDO + 1, lambda: (self._mal(),
                                                    e.pon('FBS', BASE)))
        e.pon('FBS', e.FBS - 1)
        self._mira(d, e.FBS)

    def _empuja(self, n):
        e = self.e
        e.escribe(self._pl(e.FBS), n)
        e.pon('FBS', e.FBS + 1)
        e.si(2 * BASE - 2 < e.FBS, lambda: (self._mal(), e.pon('FBS', BASE)))

    def _saca_entero(self, d, tope):
        """d = número entero de la pila, de 0 a tope, y FBE = si es negativo"""
        e = self.e
        self._saca('FBA')
        e.pon(d, e.lee(self._nd(e.FBA, 2)))
        self._abs(d, 'FBE')
        e.si((1 - igual(self._op(e.FBA), K)) + (0 < getattr(e, d) % UNO)
             + (ex(tope * UNO) < getattr(e, d)),
             lambda: (self._mal(), e.pon(d, 0)))
        e.pon(d, getattr(e, d) // UNO)

    def _simbolo(self, COD):
        """Ejecuta con símbolos la instrucción de FBP"""
        e = self.e
        op = {n: igual(e.FBO, c) for n, c in COD.items()}
        e.pon('FBO', e.lee(e.FBP))
        e.pon('FBV', e.lee(e.FBP + 1))
        e.pon('FBR', 0)         # nodo que se mete al final
        e.pon('FBQ', 0)         # cuenta que hay que hacer con FBB y FBA

        def salta():
            def si_no():
                self._saca('FBC')
                e.si(self._op(e.FBC) < LT, self._mal)
                self._intacta()
            # al NOP con que se cierra el bloque
            e.si(e.FBC + (1 - igual(e.FBV + 2, e.FBHA)), self._mal, si_no)

        def index():
            self._saca_entero('FBT', MAX_HONDO)
            e.si(e.FBE + (e.FBS < BASE - MAX_HONDO + 1 + e.FBT), self._mal,
                 lambda: self._mira('FBR', e.FBS - 1 - e.FBT))

        def copy():
            self._saca_entero('FBT', MAX_HONDO)
            e.pon('FBM', e.FBT)
            e.si(e.FBE + (e.FBS < BASE - MAX_HONDO + e.FBT),
                 lambda: (self._mal(), e.pon('FBM', 0)))
            e.mientras(e.FBM, lambda: (
                self._mira('FBA', e.FBS - e.FBT), self._empuja(e.FBA),
                e.pon('FBM', e.FBM - 1)))

        def roll():
            self._saca_entero('FBM', 1 << 20)
            e.pon('FBQ', e.FBE)
            self._saca_entero('FBT', MAX_ROLL - 1)

            def haz():
                e.pon('FBM', e.FBM % e.FBT)
                e.si(e.FBQ, lambda: e.pon('FBM', (e.FBT - e.FBM) % e.FBT))
                self._para('FBR', e.FBT, lambda: (
                    self._mira('FBA', e.FBS - e.FBT + e.FBR),
                    e.escribe(self._tmp(e.FBR), e.FBA)))
                self._para('FBR', e.FBT, lambda: e.escribe(
                    self._pl(e.FBS - e.FBT + (e.FBR + e.FBM) % e.FBT),
                    e.lee(self._tmp(e.FBR))))
            e.si(e.FBE + (e.FBS < BASE - MAX_HONDO + e.FBT), self._mal,
                 lambda: e.si(e.FBT, haz))
            e.pon('FBQ', 0)
            e.pon('FBR', 0)

        def niega():
            """neg: con lo de dentro del revés, o cero menos él"""
            self._saca('FBA')

            def resta():
                e.pon('FBB', e.lee(self._nd(e.FBA, 3)))
                e.pon('FBA', e.lee(self._nd(e.FBA, 2)))
            e.si(igual(self._op(e.FBA), SUB), resta,
                 lambda: self._hace_nodo('FBB', K, 0, hoja=True))
            e.pon('FBQ', SUB)

        def contraria():
            self._saca('FBA')
            e.pon('FBQ', self._op(e.FBA))
            e.si(e.FBQ < LT, self._mal)
            e.pon('FBQ', e.FBQ + 1 - e.FBQ % 2 * 2)
            e.pon('FBB', e.lee(self._nd(e.FBA, 2)))
            e.pon('FBA', e.lee(self._nd(e.FBA, 3)))

        def dos(cual, vuelta=False):
            def f():
                self._saca('FBB' if vuelta else 'FBA')
                self._saca('FBA' if vuelta else 'FBB')
                e.pon('FBQ', cual)
            return f
        casos = {
            'LIT': lambda: self._hace_nodo('FBR', K, e.FBV, hoja=True),
            'JF': salta, 'index': index, 'copy': copy, 'roll': roll,
            'pop': lambda: self._saca('FBA'),
            'dup': lambda: (self._saca('FBR'), self._empuja(e.FBR)),
            'exch': lambda: (self._saca('FBA'), self._saca('FBR'),
                             self._empuja(e.FBA)),
            'neg': niega, 'not': contraria,
            'abs': lambda: (self._saca('FBB'), e.pon('FBA', 0),
                            e.pon('FBQ', ABS)),
            'sin': lambda: (self._saca('FBB'), e.pon('FBA', 0),
                            e.pon('FBQ', SEN)),
            'add': dos(ADD), 'sub': dos(SUB), 'mul': dos(MUL),
            'lt': dos(LT), 'gt': dos(LT, True),
            'ge': dos(GE), 'le': dos(GE, True), 'eq': dos(EQ), 'ne': dos(NE),
            'NOP': lambda: None, 'cvr': lambda: None}
        e.pon('FBM', 1)
        for n in casos:
            e.si(op[n], lambda: e.pon('FBM', 0))
        e.si(e.FBM, self._mal)
        for n, f in casos.items():
            if n not in ('NOP', 'cvr'):
                e.si(op[n], f)
        e.si(e.FBQ, self._cuenta)
        e.si(e.FBR, lambda: self._empuja(e.FBR))
        e.pon('FBP', e.FBP + 2)

    def _cuenta(self):
        """FBR = nodo de FBB (op FBQ) FBA, escrito siempre igual"""
        e = self.e
        val = lambda n: e.lee(self._nd(n, 2))
        es_k = lambda n: igual(self._op(n), K)
        # no se opera con lógicos (el nodo 0 es que no hay)
        e.si((LT - 1 < self._op(e.FBB))
             + (0 < e.FBA) * (LT - 1 < self._op(e.FBA)), self._mal)
        # restar una constante es sumar la contraria
        e.si(igual(e.FBQ, SUB) * es_k(e.FBA), lambda: (
            e.pon('FBT', ex(0) - val(e.FBA)),
            self._hace_nodo('FBA', K, e.FBT, hoja=True), e.pon('FBQ', ADD)))

        def suma():
            def constantes():
                e.pon('FBT', val(e.FBA) + val(e.FBB))
                self._hace_nodo('FBR', K, e.FBT, hoja=True)
            e.si(es_k(e.FBA) * es_k(e.FBB), constantes)
            for a, b in (('FBA', 'FBB'), ('FBB', 'FBA')):
                a, b = getattr(e, a), getattr(e, b)
                e.si(igual(e.FBR, 0) * es_k(a) * igual(val(a), 0),
                     lambda b=b: e.pon('FBR', b))
            e.si(igual(e.FBR, 0) * igual(e.FBA, e.FBB), lambda: (
                self._hace_nodo('FBA', K, 2 * UNO, hoja=True), e.pon('FBQ', MUL)))
        e.si(igual(e.FBQ, ADD), suma)

        def crea():
            # en las que da igual el orden, primero el de hash menor
            e.si((igual(e.FBQ, ADD) + igual(e.FBQ, MUL) + (GE < e.FBQ))
                 * (e.lee(self._nd(e.FBA, 0)) < e.lee(self._nd(e.FBB, 0))),
                 lambda: (e.pon('FBT', e.FBA), e.pon('FBA', e.FBB),
                          e.pon('FBB', e.FBT)))
            self._hace_nodo('FBR', e.FBQ, e.FBB, e.FBA)
        e.si(igual(e.FBR, 0), crea)

    def _cambia(self, i):
        """FBA = nodo del sitio i; FBT = si no es lo que había al empezar"""
        e = self.e
        e.pon('FBA', e.lee(self._pl(i)))
        e.pon('FBT', 0)
        e.si(e.FBA, lambda: e.pon('FBT', 1 - igual(self._op(e.FBA), IN)
                                  * igual(e.lee(self._nd(e.FBA, 2)) + i,
                                          BASE - 1)))

    def _cambios(self, cuerpo):
        """cuerpo() con cada sitio FBM que cambia; su nodo es FBA"""
        e = self.e
        e.pon('FBM', BASE - MAX_HONDO)
        e.mientras(e.FBM < BASE, lambda: (
            self._cambia(e.FBM), e.si(e.FBT, cuerpo),
            e.pon('FBM', e.FBM + 1)))

    def _intacta(self):
        """Hasta la condición la pila no puede haber cambiado"""
        e = self.e
        e.si(1 - igual(e.FBS, BASE), self._mal)
        self._cambios(self._mal)

    def _simula(self, COD):
        """El grafo del tramo de FBDE a FBHA; FBX si no vale"""
        e = self.e
        for n, v in (('X', 0), ('N', 0), ('S', BASE), ('C', 0), ('H', 0)):
            e.pon('FB' + n, v)
        self._para('FBM', 2 * BASE, lambda: e.escribe(self._pl(e.FBM), 0))
        e.pon('FBP', e.FBDE)
        e.mientras((e.FBP < e.FBHA) * (1 - e.FBX), lambda: self._simbolo(COD))

    def cierra_tramo(self, COD):
        """El tramo de FBI a FNAL acaba en un `if` de fuera.

        Por pasos, para que cada cosa esté una sola vez en el programa: 1 mira
        qué es; 6 lo cambia por un bucle; y para uno de dos tramos, 2 y 3 ven
        qué sitios usan, y 4 y 5 sacan el código"""
        e = self.e
        e.pon('FBPA', 1)
        e.pon('FBDE', e.FBI)
        e.pon('FBHA', e.FNAL)

        def paso():
            self._simula(COD)
            e.si(igual(e.FBPA, 1), lambda: self._mira_tramo(COD))
            e.si(1 < e.FBPA, lambda: e.si(igual(e.FBPA, 7), lambda: (
                self._empieza_dos()), lambda: self._saca_tramo(COD)))
        e.mientras(e.FBPA, paso)

    def _mira_tramo(self, COD):
        """FBPA = 0, 6 o 7, si son dos"""
        e = self.e
        e.pon('FBPA', 0)
        e.si(igual(e.FBC, 0) + (1 - igual(e.FBS, BASE)), self._mal)
        e.pon('FBV', 0)

        def firma():
            e.pon('FBV', e.lee(self._nd(e.FBC, 0)))

            def uno():
                e.si(LT - 1 < self._op(e.FBA), self._mal)
                e.pon('FBV', (e.FBV + e.FBM) * _M1
                      + e.lee(self._nd(e.FBA, 0)))
                e.pon('FBV', e.FBV % UNO * _M2 + e.FBV // UNO * _M3 + 1)
            self._cambios(uno)
        e.si(1 - e.FBX, firma)
        e.si(e.FBX, lambda: e.pon('FBV', 0))

        def mas_hondo():
            hondo = e.FBD + HONDO
            e.si(e.lee(hondo) < e.FBH, lambda: e.escribe(hondo, e.FBH))

        def cuenta_una():
            veces = e.FBD + VECES
            e.escribe(veces, e.lee(veces) + 1)
            mas_hondo()

        def otra_vez():
            e.pon('FNAL', e.FBI)
            cuenta_una()
            # cuando no quepan más, un bucle nuevo
            e.si(MAX_VECES < e.lee(e.FBD + VECES) + 2,
                 lambda: e.pon('FBFA', 0))

        def distinto():
            # lo que hay antes de un bucle ya no está seguido
            e.si(e.FBD, lambda: e.pon('FBFA', 0))
            for a, b in (('3', '2'), ('2', '')):
                for n in ('FBFA', 'FBAN'):
                    e.pon(n + a, getattr(e, n + b))
            e.pon('FBFA', e.FBV)
            e.pon('FBAN', e.FBI)
            e.pon('FBI', e.FNAL)
            e.pon('FBD', 0)
            e.pon('FBDOS', 0)

        def suelto():
            e.si((0 < e.FBV) * igual(e.FBV, e.FBFA),
                 lambda: e.si(e.FBD, otra_vez,
                                  lambda: e.pon('FBPA', 6)),
                 lambda: e.si(
                     (0 < e.FBV) * (0 < e.FBFA) * igual(e.FBV, e.FBFA2)
                     * igual(e.FBFA, e.FBFA3) * igual(e.FBD, 0),
                     lambda: e.pon('FBPA', 7), distinto))

        def primero():
            """en un bucle de dos, ¿otra vez el primero?"""
            e.si((0 < e.FBV) * igual(e.FBV, e.FBFIR1), lambda: (
                mas_hondo(), e.pon('FBDOS', 2), e.pon('FBAN', e.FBI),
                e.pon('FBI', e.FNAL)), distinto)

        def segundo():
            def si():
                e.pon('FNAL', e.FBAN)
                e.pon('FBI', e.FNAL)
                cuenta_una()
                e.pon('FBDOS', 1)
                e.si(MAX_VECES < e.lee(e.FBD + VECES) + 2, lambda: (
                    e.pon('FBDOS', 0), e.pon('FBD', 0),
                    e.pon('FBFA', 0), e.pon('FBFA2', 0)))

            def no():
                e.pon('FBD', 0)
                e.pon('FBFA', e.FBFIR1)
                distinto()
                e.pon('FBFA3', 0)
            e.si((0 < e.FBV) * igual(e.FBV, e.FBFIR2), si, no)
        e.si(e.FBDOS, lambda: e.si(e.FBDOS < 2, primero, segundo), suelto)

    def _empieza_dos(self):
        """Los tramos de FBAN y FBI son otra vez los de FBAN3 y FBAN2: en su
        sitio irá un bucle sobre estos"""
        e = self.e
        e.pon('FBFIR1', e.FBFA)
        e.pon('FBFIR2', e.FBV)
        e.pon('FBF', 0)
        self._para('FBM', MAX_HONDO, lambda: e.escribe(
            self._uso(e.FBM + (BASE - MAX_HONDO)), 0))
        e.pon('FBPA', 2)
        self._el_primero()

    def _el_primero(self):
        self.e.pon('FBDE', self.e.FBAN3)
        self.e.pon('FBHA', self.e.FBAN2)

    def _el_segundo(self):
        self.e.pon('FBDE', self.e.FBAN2)
        self.e.pon('FBHA', self.e.FBAN)

    def _usos(self):
        """Apunta lo que hace este tramo con cada sitio"""
        e = self.e
        suma = lambda v: e.escribe(self._uso(e.FBM),
                                   e.lee(self._uso(e.FBM)) + v)
        self._cambios(lambda: e.si(
            e.lee(self._sal(e.FBM)), lambda: suma(1), lambda: suma(8)))
        e.pon('FBZ', 1)

        def lee():
            e.pon('FBM', ex(BASE - 1) - e.lee(self._nd(e.FBZ, 2)))
            suma(64)
        e.mientras(e.FBZ < e.FBN + 1, lambda: (
            e.si(igual(self._op(e.FBZ), IN)
                 * (0 < e.lee(self._nd(e.FBZ, 4))), lee),
            e.pon('FBZ', e.FBZ + 1)))
        # FBF = lo más hondo de los dos
        e.si(e.FBF < e.FBH, lambda: e.pon('FBF', e.FBH))

    def _saca_tramo(self, COD):
        """Un paso, del 2 al 6, y el que sigue"""
        e = self.e
        paso = e.FBPA
        dos = (paso < 4) + igual(paso, 6)       # hay que ver los contadores
        self._para('FBM', BASE, lambda: e.escribe(self._sal(e.FBM), 0))
        e.si(dos, lambda: self._cambios(self._candidato))
        self._marcas()
        e.si(paso < 4, self._usos)

        def cabecera():
            # el tramo que se repite, y el que lo ocupaba
            e.si(igual(paso, 6), lambda: (
                e.pon('FNAL', e.FBI), e.pon('FBR', e.FBAN),
                e.pon('FBQ', 0)), lambda: (
                e.pon('FNAL', e.FBAN), e.pon('FBR', e.FBAN3),
                e.pon('FBQ', e.FBAN2), e.pon('FBH', e.FBF)))
            self._instruccion(COD['BUC'], 0)
            e.pon('FBD', e.FNAL)
            for v in (1, e.FBR, e.FBH) + (0,) * (CASAS + MAX_HONDO - 3):
                self._mete(v)
            e.escribe(e.FBD + TRAMO2, e.FBQ)
        e.si(igual(paso, 3) + igual(paso, 6), cabecera)
        e.si(3 < paso, self._seccion)
        fin = lambda: self._registro_nuevo(FIN, 0)

        def fin_uno():
            fin()
            e.escribe(e.FBCR + 3, e.FNAL)
            self._registro_nuevo(SALE, 0)
            guardado = self._tmp(e.FBM - (BASE - MAX_HONDO))
            self._listas(lambda si: (self._cambia(e.FBM), e.pon(
                'FBT', e.FBT * igual(0 < e.lee(self._sal(e.FBM)), si)),
                e.pon('FBA', si * e.lee(self._nd(e.lee(guardado), 2)))))

        def fin_dos():
            # si no se cumple la condición, a lo que siga
            e.escribe(e.FBCR + 3, e.FNAL)
            e.si(igual(paso, 5), lambda: (
                fin(), e.pon('FBA', 0), e.pon('FBDOS', 1),
                self._listas(lambda si: (
                    e.pon('FBT', e.lee(self._uso(e.FBM))),
                    e.pon('FBT', (0 < e.FBT % 64) * igual(e.FBT < 8, si))))))
        e.si(igual(paso, 6), fin_uno)
        e.si(igual(paso, 4) + igual(paso, 5), fin_dos)
        e.si(4 < paso, lambda: e.pon('FBPA', 0), lambda: (
            e.pon('FBPA', paso + 1),
            e.si(igual(paso, 4), self._el_primero, self._el_segundo)))

    def _listas(self, mira):
        """Los sitios que cambian y los contadores: `mira(si es contador)` deja
        en FBT si el sitio FBM va, y en FBA su dato.  Y se acaba el bucle"""
        e = self.e
        for lista, cuantos, si in ((EST, NEST, 0), (CON, NCON, 1)):
            e.escribe(e.FBD + lista, e.FNAL)
            e.pon('FBM', BASE - MAX_HONDO)

            def uno(cuantos=cuantos, si=si):
                mira(si)
                e.si(e.FBT, lambda: (
                    self._mete(self._casa(ex(BASE - 1) - e.FBM)),
                    self._mete(e.FBA),
                    e.escribe(e.FBD + cuantos, e.lee(e.FBD + cuantos) + 1)))
                e.pon('FBM', e.FBM + 1)
            e.mientras(e.FBM < BASE, uno)
        e.escribe(e.FBD - 1, e.FNAL)
        e.pon('FBI', e.FNAL)

    def _casa(self, k):
        return self.e.FBD + CASAS + k

    def _registro_nuevo(self, op, a, b=0):
        for v in (op, a, b, 0):
            self._mete(v)

    def _candidato(self):
        """_sal(FBM) = si el sitio es un contador: él más una constante, que
        queda en _tmp.  Las marcas dirán si nadie más lo mira"""
        e = self.e
        e.pon('FBQ', 0)
        for x, y in ((2, 3), (3, 2)):
            a, b = (e.lee(self._nd(e.FBA, c)) for c in (x, y))
            e.si(igual(self._op(e.FBA), ADD), lambda a=a, b=b: e.si(
                igual(self._op(a), IN)
                * igual(e.lee(self._nd(a, 2)) + e.FBM, BASE - 1)
                * igual(self._op(b), K), lambda: e.si(
                    e.lee(self._nd(b, 2)) + (1 << 41) < (1 << 42),
                    lambda: (e.pon('FBQ', a), e.pon('FBR', b)))))
        e.escribe(self._sal(e.FBM), e.FBQ)
        e.escribe(self._tmp(e.FBM - (BASE - MAX_HONDO)), e.FBR)

    def _marcas(self):
        """Lo que hace falta calcular en cada caso"""
        e = self.e
        marca = lambda n: self._nd(n, 4)

        def marcas():
            """1 lo que hace falta para el resultado; 2, para la condición"""
            e.escribe(marca(e.FBC), 2)
            self._cambios(lambda: e.si(
                igual(e.lee(self._sal(e.FBM)), 0),
                lambda: e.si(igual(e.lee(marca(e.FBA)), 0),
                             lambda: e.escribe(marca(e.FBA), 1))))
            e.pon('FBZ', e.FBN)

            def nodo():
                e.pon('FBT', e.lee(marca(e.FBZ)))

                def usa():
                    for c in (2, 3):
                        e.pon('FBU', e.lee(self._nd(e.FBZ, c)))
                        e.si(e.lee(marca(e.FBU)) < e.FBT,
                             lambda: e.escribe(marca(e.FBU), e.FBT))
                e.si((0 < e.FBT) * (IN < self._op(e.FBZ)), usa)
                e.pon('FBZ', e.FBZ - 1)
            e.mientras(e.FBZ, nodo)
            self._cambios(lambda: e.si(
                e.lee(marca(e.lee(self._sal(e.FBM)))),
                lambda: e.escribe(self._sal(e.FBM), 0)))
        e.escribe(marca(0), 0)
        marcas()
        e.escribe(marca(0), 0)
        marcas()

    def _seccion(self):
        """Las constantes del tramo y su código, que se apunta en la cabecera;
        en FBCR queda dónde está su condición"""
        e = self.e
        marca = lambda n: self._nd(n, 4)
        sitio = lambda n: e.lee(self._nd(n, 5))
        casa, registro = self._casa, self._registro_nuevo

        # dónde está cada valor
        e.pon('FBZ', 1)

        def hoja():
            e.si(igual(self._op(e.FBZ), IN), lambda: e.escribe(
                self._nd(e.FBZ, 5), casa(e.lee(self._nd(e.FBZ, 2)))))
            e.si(igual(self._op(e.FBZ), K), lambda: (
                e.escribe(self._nd(e.FBZ, 5), e.FNAL),
                self._mete(e.lee(self._nd(e.FBZ, 2)))))
            e.pon('FBZ', e.FBZ + 1)
        segundo = igual(e.FBPA, 5)
        # el primero sigue por aquí: que se salte las constantes
        e.si(segundo, lambda: (e.pon('FBCR', e.FNAL),
                               registro(COP, e.FBD + CERO, SALTA)))
        e.mientras(e.FBZ < e.FBN + 1, hoja)
        e.si(segundo, lambda: (e.escribe(e.FBCR + 3, e.FNAL),
                               e.escribe(e.FBD + CODIGO2, e.FNAL)),
             lambda: e.escribe(e.FBD + CODIGO, e.FNAL))

        def cuenta():
            e.pon('FBU', e.lee(self._nd(e.FBZ, 2)))
            e.pon('FBJ', e.lee(self._nd(e.FBZ, 3)))
            registro(self._op(e.FBZ), sitio(e.FBU), sitio(e.FBJ))
            e.escribe(self._nd(e.FBZ, 5), e.FNAL - 1)
        e.escribe(self._nd(0, 5), e.FBD + CERO)
        e.pon('FBQ', 2)

        def fase():
            e.pon('FBZ', 1)
            e.mientras(e.FBZ < e.FBN + 1, lambda: (
                e.si(igual(e.lee(marca(e.FBZ)), e.FBQ) * (IN < self._op(e.FBZ))
                     * (1 - igual(e.FBZ, e.FBC)), cuenta),
                e.pon('FBZ', e.FBZ + 1)))
            # la condición, entre lo suyo y lo demás
            e.si(igual(e.FBQ, 2), lambda: (e.pon('FBZ', e.FBC), e.pon('FBCR', e.FNAL),
                                         cuenta()))
            e.pon('FBQ', e.FBQ - 1)
        e.mientras(e.FBQ, fase)

        # el estado nuevo, cuando ya está todo; lo que solo cambia de sitio,
        # antes a un lado
        normal = lambda f: self._cambios(lambda: e.si(
            igual(e.lee(self._sal(e.FBM)), 0), f))
        guardado = lambda: self._tmp(e.FBM - (BASE - MAX_HONDO))

        def aparta():
            e.pon('FBU', sitio(e.FBA))
            e.si(igual(self._op(e.FBA), IN), lambda: (
                registro(COP, e.FBU), e.pon('FBU', e.FNAL - 1)))
            e.escribe(guardado(), e.FBU)
        normal(aparta)
        normal(lambda: registro(MOV, e.lee(guardado()),
                                casa(ex(BASE - 1) - e.FBM)))

    # --- ejecución ---
    def _bucle(self):
        """La instrucción BUC: FEPC está en la cabecera y FEAR, tras el bucle"""
        e = self.e

        def entra():
            e.pon('FBRO', 1)
            e.pon('FBD', e.FEPC)
            e.pon('FBRL', e.lee(e.FBD + VECES))
            e.pon('FBRI', e.lee(e.FBD + TRAMO))
            if not self.amplio:
                self._rapido()
        e.si(igual(e.FBRO, 0), entra)
        e.si(e.FBRL, lambda: (e.pon('FBRL', e.FBRL - 1),
                              e.pon('FBA', e.FBRI),
                              e.pon('FBRI', e.lee(e.FEPC + TRAMO)),
                              e.pon('FEPC', e.FBA)),
             lambda: (e.pon('FBRO', 0), e.pon('FEPC', e.FEAR)))

    def _rapido(self):
        """Da vueltas por el código de registros.  FBRL = las que falten"""
        e = self.e
        pila = lambda c: self._dir(self.PILA + c, (e.FESP - 1 - e.FBM) * 2)
        casa = e.FBD + CASAS + e.FBM
        e.pon('FBRG', 1 - (e.FESP < e.lee(e.FBD + HONDO)))

        def carga():
            e.pon('FBA', e.lee(pila(0)))
            e.si(e.lee(pila(1)) + (MIT - 1 < e.FBA + (1 << 62)),
                 lambda: e.pon('FBRG', 0))
            e.escribe(casa, e.FBA)
        e.si(e.FBRG, lambda: self._para('FBM', e.lee(e.FBD + HONDO), carga))

        def corre():
            e.pon('FBRP', e.lee(e.FBD + CODIGO))
            e.pon('FBRK', 0)
            e.pon('FBRT', 1)
            e.pon('FBRV', 0)
            e.pon('FBRS', 0)
            e.pon('FBRC', 0)
            e.pon('FBRD', e.lee(e.FBD + CODIGO2))
            e.pon('FBRA', e.FBD + CERO)
            e.si(e.lee(e.FBD + NEST),
                 lambda: e.pon('FBRA', e.lee(e.lee(e.FBD + EST))))
            e.pon('FBE', 1)

            def vuelta():
                e.pon('FBE', 0)
                e.pon('FBRG', 1)
                e.mientras(e.FBRG, self._registro)
                e.si(e.FBE, self._otra_vuelta)
            e.mientras(e.FBE, vuelta)
            # los contadores, de una vez
            e.si(e.FBRD, lambda: e.si(
                e.FBRD < e.FBRP + 1,
                lambda: e.pon('FBRI', e.lee(e.FBD + TRAMO2))),
                lambda: self._cada_contador(lambda: e.escribe(
                    e.lee(e.FBA), e.lee(e.lee(e.FBA))
                    + e.lee(e.FBA + 1) * e.FBRK)))
            self._para('FBM', e.lee(e.FBD + HONDO),
                       lambda: e.escribe(pila(0), e.lee(casa)))
        e.si(e.FBRG, corre)

    def _cada_contador(self, cuerpo):
        """cuerpo() con FBA = dónde se apunta: su casa y una constante"""
        e = self.e
        self._para('FBM', e.lee(e.FBD + NCON), lambda: (
            e.pon('FBA', e.lee(e.FBD + CON) + e.FBM * 2), cuerpo()))

    def _registro(self):
        """Una instrucción: operación, dónde están A y B, y su resultado"""
        e = self.e
        e.pon('FBO', e.lee(e.FBRP))
        e.pon('FEX', e.lee(e.lee(e.FBRP + 1)))
        para = lambda: e.pon('FBRG', 0)
        otro = lambda: e.pon('FEY', e.lee(e.lee(e.FBRP + 2)))
        sale = lambda v: (e.escribe(e.FBRP + 3, v), pasa())
        pasa = lambda: e.pon('FBRP', e.FBRP + 4)
        # si no cabe, la vuelta se da por el otro camino
        cabe = lambda n: e.pon('FBG', (e.FEX + (1 << n) < (1 << n + 1))
                                  * (e.FEY + (1 << n) < (1 << n + 1)))

        def mul():
            otro()
            cabe(47)

            def con_cuidado():
                """uno es grande: basta con que quepa el producto"""
                for d, n in (('FBT', 'FEX'), ('FBU', 'FEY')):
                    e.pon(d, getattr(e, n))
                    e.si(self._es_neg(getattr(e, d)), lambda d=d: self._neg(d))
                    e.pon(d, getattr(e, d) // UNO + 1)
                e.pon('FBG', e.FBT * e.FBU < (1 << 31))
            e.si(1 - e.FBG, con_cuidado)
            e.si(e.FBG, lambda: sale(self._producto()), para)

        def suma(resta):
            def f():
                otro()
                cabe(62)
                e.si(e.FBG, lambda: sale(e.FEX - e.FEY if resta
                                         else e.FEX + e.FEY), para)
            return f

        def mueve():
            e.escribe(e.lee(e.FBRP + 2), e.FEX)
            pasa()

        def modulo():
            e.si(self._es_neg(e.FEX), lambda: self._neg('FEX'))
            sale(e.FEX)

        def seno():
            self._seno()
            sale(e.FEX)

        def copia():
            """el valor, o salto por encima de las constantes"""
            e.si(igual(e.lee(e.FBRP + 2), SALTA),
                 lambda: e.pon('FBRP', e.lee(e.FBRP + 3)),
                 lambda: sale(e.FEX))

        def compara(menor, no):
            def f():
                otro()
                v = (self._menor(e.FEX, e.FEY) if menor
                     else igual(e.FEX, e.FEY))
                # sin condición no cambia nada
                fuera = lambda: e.pon('FBRP', e.lee(e.FBRP + 3))
                sigue = lambda: (e.pon('FBRC', 1), pasa())
                e.si(v, *((fuera, sigue) if no else (sigue, fuera)))
            return f
        ramas = [(MUL, mul), (ADD, suma(False)), (SUB, suma(True)),
                 (ABS, modulo), (SEN, seno), (MOV, mueve), (COP, copia),
                 (FIN, lambda: (para(), e.pon('FBE', 1))),
                 (SALE, lambda: (para(), e.pon('FBRL', 0))), (LT, compara(True, False)),
                 (GE, compara(True, True)), (EQ, compara(False, False)),
                 (NE, compara(False, True))]

        def reparte(rs):
            if len(rs) == 1:
                rs[0][1]()
                return
            m = len(rs) // 2
            e.si(e.FBO < rs[m][0], lambda: reparte(rs[:m]),
                 lambda: reparte(rs[m:]))
        reparte(ramas)

    def _producto(self):
        """FEX * FEY en Q32.32, redondeado hacia abajo, si cabe"""
        e = self.e
        alto = lambda v: (v + MIT) // UNO + (TODO + 1 - (1 << 31))
        e.pon('FBT', e.FEX % UNO * (e.FEY % UNO) // UNO)
        e.pon('FBU', alto(e.FEY))
        e.pon('FBT', e.FBT + e.FEX % UNO * e.FBU)
        e.pon('FBU', alto(e.FEX))
        return e.FBT + e.FBU * e.FEY

    def _otra_vuelta(self):
        """Una vuelta más.  Se guarda el estado en las potencias de dos: si
        vuelve, sobran los periodos enteros que queden"""
        e = self.e
        e.pon('FBRL', e.FBRL - 1)
        e.pon('FBRK', e.FBRK + 1)
        # FBP = dónde se apunta el sitio FBM del estado y lo que se guardó de él
        dato = lambda: e.pon('FBP', e.lee(e.FBD + EST) + e.FBM * 2)

        def repite():
            e.pon('FBG', 1)
            self._para('FBM', e.lee(e.FBD + NEST), lambda: (
                dato(), e.pon('FBA', e.lee(e.lee(e.FBP))),
                e.pon('FBB', e.lee(e.FBP + 1)),
                e.si(1 - igual(e.FBA, e.FBB),
                     lambda: e.pon('FBG', 0))))

            def periodo():
                e.pon('FBA', e.FBRL % (e.FBRK - e.FBRS))
                e.pon('FBB', (e.FBRL - e.FBA) // (e.FBRK - e.FBRS))
                e.pon('FBC', e.FBA)
                # en el de dos tramos cuenta lo que ha cambiado cada uno
                e.si(e.FBRD, lambda: self._cada_contador(lambda: e.escribe(
                    e.lee(e.FBA), e.lee(e.lee(e.FBA)) + e.FBB
                    * (e.lee(e.lee(e.FBA)) - e.lee(e.FBA + 1)))))
                e.pon('FBA', e.FBC)
                e.pon('FBRK', e.FBRK + e.FBRL - e.FBA)
                e.pon('FBRL', e.FBA)
                e.pon('FBRS', 0)
                e.pon('FBRT', 0)
            e.si(e.FBG, periodo)
        e.si(e.FBRS, lambda: e.si(igual(e.lee(e.FBRA), e.FBRV), repite))

        def guarda():
            e.pon('FBRS', e.FBRK)
            e.pon('FBRT', e.FBRK * 2)
            e.pon('FBRV', e.lee(e.FBRA))
            self._para('FBM', e.lee(e.FBD + NEST),
                       lambda: (dato(), e.escribe(
                           e.FBP + 1, e.lee(e.lee(e.FBP)))))
            e.si(e.FBRD, lambda: self._cada_contador(lambda: e.escribe(
                e.FBA + 1, e.lee(e.lee(e.FBA)))))
        e.si(igual(e.FBRK, e.FBRT), guarda)
        # si no se cumplió ninguna condición, ya no se va a cumplir
        e.si(e.FBRC, lambda: e.pon('FBRC', 0), lambda: e.pon('FBRL', 0))
        e.pon('FBRP', e.lee(e.FBD + CODIGO))
        e.pon('FBE', 0 < e.FBRL)
