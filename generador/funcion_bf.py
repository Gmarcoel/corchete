"""Funciones PDF (tipos 0, 2, 3 y 4) y espacios de color, en Brainfuck estándar.

Una sola rutina para los sombreados, las tintas (Separation y DeviceN), las
funciones de transferencia y los colores de `sc` y `scn`.

`funcion_lee.py` copia a la arena los números de cada diccionario del PDF y pasa
los bytes de cada stream por `octeto`; el resto es de aquí.

Los valores son Q32.32 en complemento a dos, uno por celda.  En un tipo 4, los
que no caben llevan además un exponente (ver `_ancha`).
  nodo     (sitio, cuántos) por cada clave de CLAVES, y los datos
  lista    cuántas funciones y sus nodos: una, o una por componente
  espacio  hasta ETAPAS pasos (clase, nodo, n, tope, tabla): los Indexed y las
           tintas que haya por delante y, al final, un espacio de verdad
"""
from fractions import Fraction

import perfiles
import tintas
from bucles_bf import NOMBRES as NOMBRES_BUCLES, Bucles
from lotes_bf import NOMBRES as NOMBRES_LOTES, Lotes
from puro import ex, igual

F = 32
UNO = 1 << F
MIT = 1 << 63
TODO = (1 << 64) - 1

CLAVES = ('FunctionType', 'Domain', 'Range', 'C0', 'C1', 'N', 'Size',
          'BitsPerSample', 'Encode', 'Decode', 'Functions', 'Bounds',
          'WhitePoint', 'Gamma', 'Matrix')
DATOS = len(CLAVES)
NODO = 2 * (DATOS + 1)

# clases de espacio
(GRIS, RGB, CMYK, CALGRIS, CALRGB, LAB, INDEXADO, TINTA, ICC, PATRON,
 NADA) = range(11)
ETAPAS = 6
ETAPA = 5

MAX_COMP = 32
MAX_PILA = 100          # la norma pide 100
MAX_DIR = 64
SESGO = 4096            # del exponente de un número ancho
MAX_EXP = 1100

# posiciones desde la base
VE = 0                          # entradas
VS = VE + MAX_COMP              # salidas
VT = VS + MAX_COMP              # salidas de una función de la lista
PI = VT + MAX_COMP              # pila: valor y si es lógico
PT = PI + 2 * (MAX_PILA + 4)    # copia para roll
AB = PT + 2 * (MAX_PILA + 4)    # llaves abiertas
LLAVE = 256                     # dónde abre, y los bloques que había
CE = AB + 64                    # bloques cerrados: abre, cierra
NI = CE + 256                   # tipo 3 por los que se ha pasado
DI = NI + 32                    # lo ya cargado: posición y sitio
PO = DI + 2 * MAX_DIR           # potencias de 256
TB = PO + 8                     # tablas de bucles_bf
SE = TB + Bucles.TAM             # senos de 0 a 90 grados
PASOS = 4096
GA = SE + PASOS + 1             # de luz a octeto: ver perfiles
CABEZA = GA + perfiles.VUELTA + 1

OPS = ('abs add and atan bitshift ceiling copy cos cvi cvr div dup eq exch exp '
       'false floor ge gt idiv index le ln log lt mod mul ne neg not or pop '
       'roll round sin sqrt sub true truncate xor').split()
NOP, LIT, JF, JMP = range(4)
COD = {n: i + 4 for i, n in enumerate(OPS)}
BUC = len(OPS) + 4
CODIGOS = dict(COD, NOP=NOP, LIT=LIT, JF=JF, JMP=JMP, BUC=BUC)
_ARG = dict(copy=1, dup=1, pop=1, index=1, false=0, true=0, abs=1, ceiling=1,
            cos=1, cvi=1, cvr=1, floor=1, ln=1, log=1, neg=1, round=1, sin=1,
            sqrt=1, truncate=1)
_ARG['not'] = 1


def resumen(palabra):
    h = 0
    for c in palabra.encode():
        h = (h * 31 + c) % 1048573
    return h


assert len({resumen(p) for p in OPS + ['if', 'ifelse']}) == len(OPS) + 2


def q(v):
    """Constante Q32.32"""
    return round(Fraction(v) * UNO) % (1 << 64)


NOMBRES = (
    ['FN' + s for s in ('AL', 'FI', 'ND', 'DN', 'POS', 'CLA', 'VAL', 'BY', 'OK',
                        'LIS', 'ESP', 'ET', 'NE', 'NS', 'PA', 'BAD')]
    # compilador
    + ['FC' + s for s in ('ES', 'EN', 'FR', 'DD', 'NG', 'HA', 'OP', 'PC', 'AB',
                          'CE', 'T', 'DE', 'BA')]
    # evaluador
    + ['FE' + s for s in ('NO', 'I', 'J', 'K', 'M', 'L', 'NI', 'NT', 'LC', 'PC',
                          'PF', 'OP', 'AR', 'SP', 'A', 'AT', 'B', 'BT', 'R',
                          'RT', 'QU', 'PO', 'X', 'Y', 'Z', 'S', 'S2', 'U', 'V',
                          'W', 'T', 'G', 'H', 'D0', 'D1', 'P0', 'P1', 'IX',
                          'KA', 'BP', 'BI', 'MX', 'C', 'N', 'SN')]
    # números anchos: exponentes de A, B y el resultado, signo, qué falta por
    # hacer, redondeo y si ha salido alguno
    + ['FW' + s for s in 'ABKSFRH']
    + NOMBRES_BUCLES
    + NOMBRES_LOTES
    + perfiles.NOMBRES
    + ['FKX', 'FKY', 'FKZ', 'FKR', 'FKG', 'FKB', 'FKU', 'FKV', 'FKW', 'FKA',
       'FKC', 'FKD'])
if len(NOMBRES) % 2:
    NOMBRES.append('FNPAR')


class Funciones(Bucles, Lotes, perfiles.Perfiles):
    """`e` es el emisor; `base` y `total`, su trozo de la arena."""

    cabeza = CABEZA
    TB, PILA = TB, PI
    GA, DI, VE, MAX_DIR, ETAPA = GA, DI, VE, MAX_DIR, ETAPA
    CALRGB, INDEXADO = CALRGB, INDEXADO

    def __init__(self, e, base, total):
        self.e, self.B, self.fin = e, base, base + total
        # con menos sitio que esto se olvida lo cargado
        self.margen = (total - self.cabeza) // 2

    # --- arena ---
    def _dir(self, t, i=0):
        return ex(self.B + t) + i

    def _k(self, clave, campo=0):
        """Campo de una clave en el nodo FENO"""
        k = DATOS if clave == 'datos' else CLAVES.index(clave)
        return self.e.FENO + (2 * k + campo)

    def _val(self, clave, i=0):
        e = self.e
        return e.lee(e.lee(self._k(clave)) + i)

    def _num(self, clave):
        return self.e.lee(self._k(clave, 1))

    # ==================================================================
    # carga
    # ==================================================================
    def vacia(self):
        """Olvida todo lo cargado"""
        e = self.e
        e.pon('FNAL', self.B + self.cabeza)
        e.pon('FNFI', self.fin)
        e.pon('FNDN', 0)
        for k in range(8):
            e.escribe(self._dir(PO + k), 1 << 8 * k)

    def busca(self):
        """FNVAL = sitio de lo que se cargó desde la posición FNPOS; si no
        estaba, 0, y queda apuntado que empieza en FNAL."""
        e = self.e
        e.si(igual(e.FNAL, 0) + (ex(self.fin - self.margen) < e.FNAL)
             + igual(e.FNDN, MAX_DIR), self.vacia)
        e.pon('FNVAL', 0)
        e.pon('FEI', 0)

        def mira():
            e.si(igual(e.lee(self._dir(DI, e.FEI * 2)), e.FNPOS),
                 lambda: e.pon('FNVAL', e.lee(self._dir(DI + 1, e.FEI * 2))))
            e.pon('FEI', e.FEI + 1)
        e.mientras(e.FEI < e.FNDN, mira)

        def apunta():
            e.escribe(self._dir(DI, e.FNDN * 2), e.FNPOS)
            e.escribe(self._dir(DI + 1, e.FNDN * 2), e.FNAL)
            e.pon('FNDN', e.FNDN + 1)
        e.si(igual(e.FNVAL, 0), apunta)

    def _mete(self, v):
        """Un valor más en la arena"""
        e = self.e
        e.si(e.FNAL < e.FNFI, lambda: (e.escribe(e.FNAL, v),
                                       e.pon('FNAL', e.FNAL + 1)),
             lambda: e.pon('FNBAD', 1))

    def apunta_lista(self):
        """Lista de funciones vacía en FNAL: cuántas y sus nodos"""
        e = self.e
        e.pon('FNLIS', e.FNAL)
        e.escribe(e.FNAL, 0)
        e.pon('FNAL', e.FNAL + (1 + MAX_COMP))

    def clave(self):
        """Empieza la clave número FNCLA del nodo"""
        e = self.e
        e.escribe(e.FNND + e.FNCLA * 2, e.FNAL)
        e.escribe(e.FNND + e.FNCLA * 2 + 1, 0)

    def numero(self):
        """Un número más de esa clave: FNVAL"""
        e = self.e
        self._mete(e.FNVAL)
        e.escribe(e.FNND + e.FNCLA * 2 + 1,
                  e.lee(e.FNND + e.FNCLA * 2 + 1) + 1)

    # --- stream: el texto de un tipo 4 se compila según llega ---
    def abre_datos(self):
        e = self.e
        e.pon('FENO', e.FNND)
        e.escribe(self._k('datos'), e.FNAL)
        e.pon('FCT', 0)
        e.si(self._num('FunctionType'),
             lambda: e.pon('FCT', igual(self._val('FunctionType'), 4 * UNO)))
        e.si(e.FCT, lambda: e.pon('FCES', 1), lambda: e.pon('FCES', 0))
        for n in ('FCAB', 'FCBA', 'FCCE', 'FNBAD', 'FCHA'):
            e.pon(n, 0)
        self.abre_tramos()

    def octeto(self):
        """Las muestras, de ocho en ocho por celda"""
        e = self.e

        def muestra():
            e.pon('FCDD', e.FCHA % 8)
            e.si(e.FCDD, lambda: e.escribe(e.FNAL - 1, e.lee(e.FNAL - 1)
                                           + e.FNBY * self._potencia256(e.FCDD)),
                 lambda: self._mete(e.FNBY))
            e.pon('FCHA', e.FCHA + 1)
        e.si(e.FCES, self._letra, muestra)

    def _potencia256(self, k):
        return self.e.lee(self._dir(PO, k))

    def cierra_datos(self):
        e = self.e

        def compilado():
            e.pon('FNBY', 32)
            self._letra()
            e.pon('FCHA', e.FNAL - e.lee(self._k('datos')))
        e.si(e.FCES, compilado)
        e.escribe(self._k('datos', 1), e.FCHA)
        e.si(e.FNBAD, lambda: e.escribe(self._k('datos', 1), 0))

    # FCES: 1 entre palabras, 2 número, 3 palabra, 4 comentario
    def _letra(self):
        e = self.e
        e.si(igual(e.FCES, 4), lambda: e.si(
            igual(e.FNBY, 10) + igual(e.FNBY, 13), lambda: e.pon('FCES', 1)),
            self._letra_viva)

    def _letra_viva(self):
        e = self.e
        c = e.FNBY

        def empieza():
            e.pon('FCEN', 0)
            e.pon('FCFR', 0)
            e.pon('FCDD', 0)
            e.pon('FCHA', 0)
            e.pon('FCDE', 0)
            e.pon('FCNG', igual(c, 45))
            e.si((ex(42) < c) * (c < 58), lambda: e.pon('FCES', 2),
                 lambda: e.pon('FCES', 3))

        def sigue():
            e.si(igual(e.FCES, 1), empieza)

            def cifra():
                e.si(igual(c, 46), lambda: e.pon('FCFR', 1))

                def suma():
                    def decimal():
                        def cabe():
                            e.pon('FCHA', e.FCHA * 10 + (c - 48))
                            e.pon('FCDD', e.FCDD + 1)
                        e.si(e.FCDD < 9, cabe)

                    def entera():
                        # las cifras que no caben se cuentan
                        e.pon('FCT', e.FCEN * 10 + (c - 48))
                        e.si(igual(e.FCDE, 0) * (e.FCT < (1 << 31)),
                             lambda: e.pon('FCEN', e.FCT),
                             lambda: e.pon('FCDE', e.FCDE + 1))
                    e.si(e.FCFR, decimal, entera)
                e.si((ex(47) < c) * (c < 58), suma)
            e.si(igual(e.FCES, 2), cifra, lambda: e.pon(
                'FCHA', (e.FCHA * 31 + c) % 1048573))

        def corta():
            e.si(igual(e.FCES, 2), self._cierra_numero)
            e.si(igual(e.FCES, 3), self._cierra_palabra)
            e.pon('FCES', 1)
            e.si(igual(c, 37), lambda: e.pon('FCES', 4))
            e.si(igual(c, 123), self._abre)
            e.si(igual(c, 125), self._cierra)
        e.si((c < 33) + igual(c, 37) + igual(c, 123) + igual(c, 125),
             corta, sigue)

    def _instruccion(self, op, arg):
        self._mete(op)
        self._mete(arg)

    def _cierra_numero(self):
        e = self.e
        e.pon('FCT', 1)
        e.mientras(e.FCDD, lambda: (e.pon('FCT', e.FCT * 10),
                                    e.pon('FCDD', e.FCDD - 1)))
        e.pon('FCEN', e.FCEN * UNO + (e.FCHA * UNO + e.FCT // 2) // e.FCT)
        e.si(e.FCNG * (0 < e.FCEN),
             lambda: e.pon('FCEN', ex(TODO) - e.FCEN + 1))
        self._instruccion(LIT, e.FCEN)
        e.mientras(e.FCDE, lambda: (self._instruccion(LIT, 10 * UNO),
                                    self._instruccion(COD['mul'], 0),
                                    e.pon('FCDE', e.FCDE - 1)))

    def _cierra_palabra(self):
        e = self.e
        e.pon('FCOP', 0)
        e.pon('FBF', 0)
        for n in OPS:
            e.si(igual(e.FCHA, resumen(n)), lambda n=n: e.pon('FCOP', COD[n]))

        def bloque(i, campo):
            return e.lee(self._dir(CE + campo, (e.FCCE - i) * 2))

        def con_if():
            # {A} if: si es falso, al final de A
            e.escribe(bloque(1, 0), JF)
            e.escribe(bloque(1, 0) + 1, bloque(1, 1))
            e.pon('FCCE', e.FCCE - 1)
            e.pon('FBF', 1)

        def con_ifelse():
            # {A} {B} ifelse: si es falso, a B; tras A, al final de B
            e.escribe(bloque(2, 0), JF)
            e.escribe(bloque(2, 0) + 1, bloque(1, 0))
            e.escribe(bloque(2, 1), JMP)
            e.escribe(bloque(2, 1) + 1, bloque(1, 1))
            e.pon('FCCE', e.FCCE - 2)
            e.pon('FBF', 1)
        mal = lambda: e.pon('FNBAD', 1)
        e.si(igual(e.FCOP, COD['sin']) + igual(e.FCOP, COD['cos']), self._senos)
        e.si(e.FCOP, lambda: self._instruccion(e.FCOP, 0),
             lambda: e.si(igual(e.FCHA, resumen('if')),
                          lambda: e.si(e.FCBA < e.FCCE, con_if, mal),
                          lambda: e.si(igual(e.FCHA, resumen('ifelse'))
                                       * (e.FCBA + 1 < e.FCCE), con_ifelse, mal)))
        # fuera de todo `if`: un tramo, que puede ser otra vuelta del anterior
        e.si(e.FBF * igual(e.FCAB, 1) * (1 - e.FNBAD),
             lambda: self.cierra_tramo(CODIGOS))

    def _abre(self):
        e = self.e

        def cabe():
            e.escribe(self._dir(AB, e.FCAB), e.FNAL * LLAVE + e.FCBA)
            # los bloques de fuera no valen para los `if` de dentro
            e.pon('FCBA', e.FCCE)
            e.pon('FCAB', e.FCAB + 1)
        e.si(e.FCAB < 64, cabe, lambda: e.pon('FNBAD', 1))
        self._instruccion(NOP, 0)

    def _cierra(self):
        e = self.e

        def cabe():
            e.pon('FCAB', e.FCAB - 1)
            e.pon('FCT', e.lee(self._dir(AB, e.FCAB)))
            e.pon('FCCE', e.FCBA)
            e.pon('FCBA', e.FCT % LLAVE)
            e.escribe(self._dir(CE, e.FCCE * 2), e.FCT // LLAVE)
            e.escribe(self._dir(CE + 1, e.FCCE * 2), e.FNAL)
            e.pon('FCCE', e.FCCE + 1)
        e.si((0 < e.FCAB) * (e.FCCE < 128), cabe, lambda: e.pon('FNBAD', 1))
        self._instruccion(NOP, 0)

    # --- espacio de color ---
    def abre_espacio(self):
        """FNESP = espacio en blanco en FNAL"""
        e = self.e
        e.pon('FNESP', e.FNAL)
        e.pon('FNET', e.FNAL)
        e.pon('FEI', 0)
        e.mientras(e.FEI < ETAPAS * ETAPA, lambda: (
            e.escribe(e.FNAL + e.FEI, 0), e.pon('FEI', e.FEI + 1)))
        e.pon('FNAL', e.FNAL + ETAPAS * ETAPA)
        e.pon('FEI', 0)
        e.mientras(e.FEI < ETAPAS, lambda: (
            e.escribe(e.FNESP + e.FEI * ETAPA, NADA),
            e.pon('FEI', e.FEI + 1)))

    def etapa(self):
        """Apunta el paso (FNCLA, FNNE componentes); FNOK = caben más"""
        e = self.e
        e.escribe(e.FNET, e.FNCLA)
        e.escribe(e.FNET + 2, e.FNNE)
        # la función de una tinta es una lista de una
        self.apunta_lista()
        e.escribe(e.FNET + 1, e.FNLIS)
        e.pon('FNOK', e.FNET < e.FNESP + (ETAPAS - 1) * ETAPA)
        e.si(e.FNOK, lambda: e.pon('FNET', e.FNET + ETAPA))

    def abre_tabla(self):
        """Los colores del Indexed recién apuntado; FNVAL es su índice mayor"""
        e = self.e
        e.escribe(e.FNET - (ETAPA - 3), e.FNVAL)
        e.escribe(e.FNET - (ETAPA - 4), e.FNAL)

    def tabla(self):
        self._mete(self.e.FNBY)

    # ==================================================================
    # cuentas con signo
    # ==================================================================
    def _neg(self, n):
        self.e.pon(n, ex(TODO) - getattr(self.e, n) + 1)

    @staticmethod
    def _es_neg(v):
        return ex(TODO >> 1) < v

    @staticmethod
    def _menor(a, b):
        return (ex(a) + MIT) < (ex(b) + MIT)

    def _abs(self, n, s):
        """n = |n|, s = si era negativo"""
        e = self.e
        e.pon(s, self._es_neg(getattr(e, n)))
        e.si(getattr(e, s), lambda: self._neg(n))

    def _mul(self):
        """FEX = FEX * FEY en Q32.32; gasta FEY, FES, FES2, FEU, FEV, FEW"""
        e = self.e
        self._abs('FEX', 'FES')
        self._abs('FEY', 'FES2')
        self._mul_abs()

    def _mul_abs(self):
        """Lo mismo con los signos ya en FES y FES2"""
        e = self.e
        e.pon('FEU', e.FEX // UNO)
        e.pon('FEV', e.FEX % UNO)
        e.pon('FEW', e.FEY % UNO)
        e.pon('FEY', e.FEY // UNO)
        e.pon('FEX', e.FEU * e.FEY % UNO * UNO + e.FEU * e.FEW
              + e.FEV * e.FEY + e.FEV * e.FEW // UNO)
        e.si(igual(e.FES + e.FES2, 1), lambda: self._neg('FEX'))

    def _div(self):
        """FEX = FEX / FEY en Q32.32, truncado; entre cero, cero"""
        e = self.e
        self._abs('FEX', 'FES')
        self._abs('FEY', 'FES2')
        self._div_abs()

    def _div_abs(self, entero=True):
        """Con los signos ya en FES y FES2 y, si no `entero`, FEU = FEX // FEY"""
        e = self.e

        def haz():
            if entero:
                e.pon('FEU', e.FEX // e.FEY)
            e.pon('FEV', e.FEX % e.FEY)

            def corto():
                for _ in range(2):
                    e.pon('FEV', e.FEV * 65536)
                    e.pon('FEU', e.FEU * 65536 + e.FEV // e.FEY)
                    e.pon('FEV', e.FEV % e.FEY)

            def largo():
                e.pon('FEW', F)

                def bit():
                    e.pon('FEV', e.FEV * 2)
                    e.pon('FEU', e.FEU * 2)
                    e.si(e.FEY <= e.FEV, lambda: (
                        e.pon('FEV', e.FEV - e.FEY),
                        e.pon('FEU', e.FEU + 1)))
                    e.pon('FEW', e.FEW - 1)
                e.mientras(e.FEW, bit)
            e.si(e.FEY < (1 << 48), corto, largo)
            e.pon('FEX', e.FEU)
            e.si(igual(e.FES + e.FES2, 1), lambda: self._neg('FEX'))
        e.si(e.FEY, haz, lambda: e.pon('FEX', 0))

    def _log2(self):
        """FEX = log2(FEX), con FEX > 0"""
        e = self.e
        e.pon('FEW', 32 * UNO)       # exponente con sesgo 32
        # mantisa de 2^31 a 2^32
        e.mientras(e.FEX < (1 << 31), lambda: (e.pon('FEX', e.FEX * 2),
                                               e.pon('FEW', e.FEW - UNO)))
        e.mientras(ex(UNO - 1) < e.FEX, lambda: (e.pon('FEX', e.FEX // 2),
                                                 e.pon('FEW', e.FEW + UNO)))
        e.pon('FEW', e.FEW - UNO)
        e.pon('FEV', UNO // 2)

        def bit():
            e.pon('FEX', e.FEX * e.FEX // (1 << 31))
            e.si(ex(UNO - 1) < e.FEX, lambda: (
                e.pon('FEX', e.FEX // 2), e.pon('FEW', e.FEW + e.FEV)))
            e.pon('FEV', e.FEV // 2)
        e.mientras(e.FEV, bit)
        e.pon('FEX', e.FEW + (TODO - 32 * UNO + 1))

    def _exp2(self):
        """FEX = 2^FEX, sin pasar de 2^31"""
        e = self.e
        # con sesgo 64 el exponente no es negativo
        e.si(self._menor(e.FEX, q(-40)), lambda: e.pon('FEX', q(-40)))
        e.si(self._menor(q(31), e.FEX), lambda: e.pon('FEX', q(31)))
        e.pon('FEX', e.FEX + 64 * UNO)
        e.pon('FEU', e.FEX // UNO)
        e.pon('FEV', e.FEX % UNO)
        e.pon('FEX', 1 << 31)
        for k in range(1, 31):
            c = round(2 ** (31 + 2.0 ** -k))

            def con(c=c, k=k):
                e.pon('FEX', (e.FEX * c + (1 << 30)) // (1 << 31))
                e.pon('FEV', e.FEV - (UNO >> k))
            e.si(ex((UNO >> k) - 1) < e.FEV, con)
        # FEX en 2^-31, y el resultado en 2^-32: exponente - 64 + 1
        e.si(e.FEU < 63,
             lambda: e.mientras(e.FEU < 63, lambda: (
                 e.pon('FEX', e.FEX // 2), e.pon('FEU', e.FEU + 1))),
             lambda: e.mientras(ex(63) < e.FEU, lambda: (
                 e.pon('FEX', e.FEX * 2), e.pon('FEU', e.FEU - 1))))

    def _potencia(self, exp2=None):
        """FEX = FEX ^ FEY; de base negativa, solo con exponente entero"""
        e = self.e
        exp2 = exp2 or (lambda: (self._mul(), self._exp2()))

        def cero():
            e.pon('FEX', igual(e.FEY, 0) * UNO)

        def otro():
            e.pon('FEG', 0)

            def negativa():
                self._neg('FEX')
                e.pon('FEG', e.FEY // UNO % 2)
            e.si(self._es_neg(e.FEX), negativa)

            def general():
                e.pon('FEH', e.FEY)
                self._log2()
                e.pon('FEY', e.FEH)
                exp2()
            e.si(igual(e.FEY, UNO), lambda: None, general)
            e.si(e.FEG, lambda: self._neg('FEX'))
        e.si(e.FEX, otro, cero)

    def _raiz(self):
        """FEX = raíz de FEX (0 si es negativo)"""
        e = self.e

        def haz():
            e.pon('FEU', 0)
            e.mientras(e.FEX < (1 << 60), lambda: (
                e.pon('FEX', e.FEX * 4), e.pon('FEU', e.FEU + 1)))
            e.pon('FEV', 0)
            e.pon('FEW', 1 << 31)

            def bit():
                e.pon('FEV', e.FEV + e.FEW)
                e.si(e.FEX < e.FEV * e.FEV, lambda: e.pon('FEV', e.FEV - e.FEW))
                e.pon('FEW', e.FEW // 2)
            e.mientras(e.FEW, bit)
            e.pon('FEX', e.FEV * 65536)
            e.mientras(e.FEU, lambda: (e.pon('FEX', e.FEX // 2),
                                       e.pon('FEU', e.FEU - 1)))
        e.si(self._es_neg(e.FEX) + igual(e.FEX, 0),
             lambda: e.pon('FEX', 0), haz)

    # giros elementales, en grados; el resultado final se escala
    _GIROS = 32

    @staticmethod
    def _angulo(k):
        import math
        return round(math.degrees(math.atan(2.0 ** -k)) * UNO)

    def _senos(self):
        """La tabla de senos, si no está hecha"""
        e = self.e

        def uno():
            e.pon('FEX', e.FESN * (90 * UNO) // PASOS)
            self._gira()
            e.escribe(self._dir(SE, e.FESN), e.FEX)
            e.pon('FESN', e.FESN + 1)
        e.mientras(e.FESN < PASOS + 1, uno)

    def _seno(self):
        """FEX = seno de FEX grados: el de la tabla más el desarrollo hasta el
        segundo orden, que en un paso de tabla deja 2^-36"""
        import math
        e = self.e
        self._abs('FEX', 'FES')
        e.pon('FEX', e.FEX % (360 * UNO))
        e.si(ex(180 * UNO) <= e.FEX, lambda: (
            e.pon('FEX', e.FEX - 180 * UNO), e.pon('FES', 1 - e.FES)))
        e.si(ex(90 * UNO) < e.FEX, lambda: e.pon(
            'FEX', ex(180 * UNO) - e.FEX))
        e.pon('FEX', e.FEX * PASOS // 90)
        e.pon('FEU', e.FEX // UNO)
        # lo que falta, en radianes de 40 bits
        H = 1 << 40
        e.pon('FEV', e.FEX % UNO * round(math.pi / 2 / PASOS * H) // UNO)
        e.pon('FEX', e.lee(self._dir(SE, e.FEU)))

        def resto():
            e.pon('FEW', e.lee(self._dir(SE, ex(PASOS) - e.FEU)))
            e.pon('FEU', e.FEV * e.FEV // (2 * H))
            e.pon('FEU', e.FEX * e.FEU // H)
            e.pon('FEX', e.FEX + e.FEW * e.FEV // H)
            e.pon('FEX', e.FEX - e.FEU)
        e.si(e.FEV, resto)
        e.si(e.FES * (0 < e.FEX), lambda: self._neg('FEX'))

    def _coseno(self):
        """FEX = coseno de FEX grados"""
        e = self.e
        self._abs('FEX', 'FES')
        e.pon('FEX', e.FEX % (360 * UNO) + 90 * UNO)
        self._seno()

    def _gira(self):
        """FEY = coseno y FEX = seno de FEX grados, paso a paso"""
        e = self.e
        self._abs('FEX', 'FES')
        e.pon('FEX', e.FEX % (360 * UNO))
        e.si(e.FES * (0 < e.FEX), lambda: e.pon('FEX', ex(360 * UNO) - e.FEX))
        # FEU = cuadrante; los múltiplos de 90, exactos
        e.pon('FEU', e.FEX // (90 * UNO))
        e.pon('FEX', e.FEX % (90 * UNO))

        def gira():
            import math
            k = 1.0
            for i in range(self._GIROS):
                k /= math.sqrt(1 + 4.0 ** -i)
            M = 1 << 40                 # sesgo, para no llevar signos
            e.pon('FEV', round(k * UNO))    # coseno, siempre positivo
            e.pon('FEW', M)                 # seno
            e.pon('FEX', e.FEX + M)         # ángulo que queda
            for i in range(self._GIROS):
                p, a = 1 << i, self._angulo(i)
                # W >> i con sesgo; la división es de la magnitud
                e.pon('FES', e.FEW < M)
                e.si(e.FES, lambda p=p: e.pon('FES2', (ex(M) - e.FEW) // p),
                     lambda p=p: e.pon('FES2', (e.FEW - M) // p))
                e.pon('FEZ', e.FEV // p)

                def mas(a=a):
                    e.si(e.FES, lambda: e.pon('FEV', e.FEV + e.FES2),
                         lambda: e.pon('FEV', e.FEV - e.FES2))
                    e.pon('FEW', e.FEW + e.FEZ)
                    e.pon('FEX', e.FEX - a)

                def menos(a=a):
                    e.si(e.FES, lambda: e.pon('FEV', e.FEV - e.FES2),
                         lambda: e.pon('FEV', e.FEV + e.FES2))
                    e.pon('FEW', e.FEW - e.FEZ)
                    e.pon('FEX', e.FEX + a)
                e.si(e.FEX < M, menos, mas)
            e.pon('FEY', e.FEV)
            e.si(e.FEW < M, lambda: e.pon('FEX', 0),
                 lambda: e.pon('FEX', e.FEW - M))
        # por encima de 45 se gira el complementario: así el coseno de los
        # pasos intermedios no baja de cero
        e.pon('FEH', ex(45 * UNO) < e.FEX)
        e.si(e.FEH, lambda: e.pon('FEX', ex(90 * UNO) - e.FEX))
        e.si(e.FEX, gira, lambda: (e.pon('FEY', UNO), e.pon('FEX', 0)))
        e.si(e.FEH, lambda: (e.pon('FEV', e.FEX), e.pon('FEX', e.FEY),
                             e.pon('FEY', e.FEV)))

        def cuarto():
            e.pon('FEV', e.FEX)
            e.pon('FEX', e.FEY)
            e.pon('FEY', e.FEV)
            self._neg('FEY')
            e.pon('FEU', e.FEU - 1)
        e.mientras(e.FEU, cuarto)

    def _atan(self):
        """FEX = ángulo de (FEY = den, FEX = num), de 0 a 360 grados"""
        e = self.e
        self._abs('FEX', 'FEG')
        self._abs('FEY', 'FEH')
        # |num| y |den| cerca de 2^40
        e.pon('FEZ', 0)

        def escala():
            tope = lambda: (e.FEX < (1 << 40)) * (e.FEY < (1 << 40))
            e.mientras(tope(), lambda: (e.pon('FEX', e.FEX * 2),
                                        e.pon('FEY', e.FEY * 2)))
            e.mientras((ex(1 << 42) < e.FEX) + (ex(1 << 42) < e.FEY), lambda: (
                e.pon('FEX', e.FEX // 2), e.pon('FEY', e.FEY // 2)))
            M = 1 << 50
            e.pon('FEW', e.FEX + M)
            e.pon('FEV', e.FEY)
            for i in range(self._GIROS):
                p, a = 1 << i, self._angulo(i)
                e.pon('FES', e.FEW < M)
                e.si(e.FES, lambda p=p: e.pon('FES2', (ex(M) - e.FEW) // p),
                     lambda p=p: e.pon('FES2', (e.FEW - M) // p))
                e.pon('FEU', e.FEV // p)
                e.pon('FEV', e.FEV + e.FES2)
                # el ángulo lleva sesgo de un UNO
                e.si(e.FES, lambda a=a: (e.pon('FEW', e.FEW + e.FEU),
                                         e.pon('FEZ', e.FEZ - a)),
                     lambda a=a: (e.pon('FEW', e.FEW - e.FEU),
                                  e.pon('FEZ', e.FEZ + a)))

        def casos():
            e.pon('FEZ', 90 * UNO)
            e.si(e.FEX, escala)
            # en los ejes, exacto
            e.si(igual(e.FEY, 0), lambda: e.pon('FEZ', 180 * UNO))
            e.pon('FEZ', e.FEZ - 90 * UNO)
        e.si(e.FEX + e.FEY, casos)
        e.si(e.FEH, lambda: e.pon('FEZ', ex(180 * UNO) - e.FEZ))
        e.si(e.FEG * (0 < e.FEZ), lambda: e.pon('FEZ', ex(360 * UNO) - e.FEZ))
        e.pon('FEX', e.FEZ)

    # ==================================================================
    # evaluador
    # ==================================================================
    def evalua(self):
        """Lista FNLIS sobre VE -> VS, FNNS componentes; FNOK = se pudo"""
        e = self.e
        e.pon('FNOK', 0 < e.lee(e.FNLIS))
        e.pon('FNNS', 0)
        e.pon('FELC', 0)
        # las de una entrada la cambian: hay que devolverla
        e.pon('FEBP', e.lee(self._dir(VE)))

        def una():
            e.pon('FEBP', e.lee(self._dir(VE)))
            e.pon('FENO', e.lee(e.FNLIS + e.FELC + 1))
            e.pon('FELC', e.FELC + 1)
            self._una()
            e.escribe(self._dir(VE), e.FEBP)
            # detrás de lo que dieran las anteriores
            e.pon('FEI', 0)

            def pasa():
                e.escribe(self._dir(VS, e.FNNS), e.lee(self._dir(VT, e.FEI)))
                e.pon('FEI', e.FEI + 1)
                e.pon('FNNS', e.FNNS + 1)
            e.mientras((e.FEI < e.FENT) * (e.FNNS < MAX_COMP), pasa)
        e.mientras(e.FNOK * (e.FELC < e.lee(e.FNLIS)), una)

    def _una(self):
        """La función FENO sobre VE -> VT, FENT componentes"""
        e = self.e
        e.pon('FENI', 0)
        e.pon('FENT', 0)
        e.pon('FEOP', 3)

        def tipo():
            e.pon('FEOP', NADA)
            e.si(e.FENO, lambda: e.si(
                self._num('FunctionType'),
                lambda: e.pon('FEOP', self._val('FunctionType') // UNO)))
            e.si(igual(e.FEOP, NADA), lambda: e.pon('FNOK', 0))

        def paso():
            tipo()

            def tres():
                e.escribe(self._dir(NI, e.FENI), e.FENO)
                e.pon('FENI', e.FENI + 1)
                self._tipo3()
            e.si(igual(e.FEOP, 3), tres)
            e.si(igual(e.FENI, 32), lambda: e.pon('FNOK', 0))
        e.mientras(igual(e.FEOP, 3) * e.FNOK, paso)
        e.si(e.FNOK, lambda: (self._recorta_entradas(), self._base()))
        e.si(e.FNOK, self._recorta_salidas)

        def fuera():
            e.pon('FENI', e.FENI - 1)
            e.pon('FENO', e.lee(self._dir(NI, e.FENI)))
            self._recorta_salidas()
        e.mientras(e.FNOK * (0 < e.FENI), fuera)

    def _base(self):
        e = self.e
        e.si(igual(e.FEOP, 2), self._tipo2,
             lambda: e.si(igual(e.FEOP, 0), self._tipo0,
                          lambda: e.si(igual(e.FEOP, 4), self._tipo4,
                                       lambda: e.pon('FNOK', 0))))

    def _acota(self, n, lo, hi):
        """n = n dentro de [lo, hi]"""
        e = self.e
        e.pon('FED0', lo)
        e.pon('FED1', hi)
        e.si(self._menor(getattr(e, n), e.FED0), lambda: e.pon(n, e.FED0))
        e.si(self._menor(e.FED1, getattr(e, n)), lambda: e.pon(n, e.FED1))

    def _recorta(self, vector, clave):
        e = self.e
        e.pon('FEI', 0)

        def uno():
            e.pon('FEX', e.lee(self._dir(vector, e.FEI)))
            self._acota('FEX', self._val(clave, e.FEI * 2),
                        self._val(clave, e.FEI * 2 + 1))
            e.escribe(self._dir(vector, e.FEI), e.FEX)
            e.pon('FEI', e.FEI + 1)
        e.mientras((e.FEI < self._num(clave) // 2) * (e.FEI < MAX_COMP), uno)

    def _recorta_entradas(self):
        self._recorta(VE, 'Domain')

    def _recorta_salidas(self):
        self._recorta(VT, 'Range')

    def _interpola(self):
        """FEX = P0 + (X - D0) * (P1 - P0) / (D1 - D0)"""
        e = self.e
        e.pon('FEX', e.FEX - e.FED0)
        e.pon('FEZ', e.FED1 - e.FED0)

        def haz():
            # el recorrido entero, sin división
            def general():
                e.pon('FEY', e.FEZ)
                self._div()
            e.si(igual(e.FEZ, UNO), lambda: None, general)
            e.pon('FEY', e.FEP1 - e.FEP0)
            self._mul()
            e.pon('FEX', e.FEX + e.FEP0)
        e.si(e.FEZ, haz, lambda: e.pon('FEX', e.FEP0))

    # --- tipo 3 ---
    def _tipo3(self):
        e = self.e
        self._recorta_entradas()
        e.pon('FEX', e.lee(self._dir(VE)))
        e.pon('FEK', self._num('Functions'))
        e.pon('FEI', 0)
        e.pon('FEJ', 1)

        def busca():
            e.pon('FEJ', 0)
            e.si((e.FEI + 1 < e.FEK) * (e.FEI < self._num('Bounds')),
                 lambda: e.si(self._menor(e.FEX, self._val('Bounds', e.FEI)),
                              lambda: None,
                              lambda: (e.pon('FEI', e.FEI + 1),
                                       e.pon('FEJ', 1))))
        e.mientras(e.FEJ, busca)

        def dentro():
            e.si(e.FEI, lambda: e.pon('FED0', self._val('Bounds', e.FEI - 1)),
                 lambda: e.pon('FED0', self._val('Domain')))
            e.si(e.FEI + 1 < e.FEK,
                 lambda: e.pon('FED1', self._val('Bounds', e.FEI)),
                 lambda: e.pon('FED1', self._val('Domain', 1)))
            e.pon('FEP0', 0)
            e.pon('FEP1', UNO)
            e.si(e.FEI * 2 + 1 < self._num('Encode'), lambda: (
                e.pon('FEP0', self._val('Encode', e.FEI * 2)),
                e.pon('FEP1', self._val('Encode', e.FEI * 2 + 1))))
            self._interpola()
            e.escribe(self._dir(VE), e.FEX)
            e.pon('FENO', self._val('Functions', e.FEI))
        e.si(e.FEI < e.FEK, dentro, lambda: e.pon('FNOK', 0))

    # --- tipo 2 ---
    def _tipo2(self):
        e = self.e
        e.pon('FEX', e.lee(self._dir(VE)))
        e.pon('FEY', UNO)
        e.si(self._num('N'), lambda: e.pon('FEY', self._val('N')))
        self._potencia()
        e.pon('FEA', e.FEX)
        e.pon('FENT', self._num('C0'))
        e.si(e.FENT < self._num('C1'), lambda: e.pon('FENT', self._num('C1')))
        e.si(igual(e.FENT, 0), lambda: e.pon('FENT', 1))
        e.si(ex(MAX_COMP) < e.FENT, lambda: e.pon('FENT', MAX_COMP))
        e.pon('FEI', 0)

        def uno():
            e.pon('FEP0', 0)
            e.si(e.FEI < self._num('C0'),
                 lambda: e.pon('FEP0', self._val('C0', e.FEI)))
            e.pon('FEP1', UNO)
            e.si(e.FEI < self._num('C1'),
                 lambda: e.pon('FEP1', self._val('C1', e.FEI)))
            e.pon('FEX', e.FEA)
            e.pon('FEY', e.FEP1 - e.FEP0)
            self._mul()
            e.escribe(self._dir(VT, e.FEI), e.FEP0 + e.FEX)
            e.pon('FEI', e.FEI + 1)
        e.mientras(e.FEI < e.FENT, uno)

    # --- tipo 0 ---
    MAX_LADOS = 10      # entradas entre dos muestras; en las demás, la más cerca

    def _tipo0(self):
        """Interpolación lineal en todas las entradas.

        Solo se recorren las que caen entre dos muestras: PI guarda, de cada
        una, su salto en la tabla y su fracción en 1/2^30.
        """
        e = self.e
        e.pon('FENT', self._num('Range') // 2)
        e.pon('FEM', self._num('Domain') // 2)
        e.pon('FEBI', 8)
        e.si(self._num('BitsPerSample'),
             lambda: e.pon('FEBI', self._val('BitsPerSample') // UNO))
        e.si(igual(e.FENT, 0) + igual(e.FEM, 0) + (self._num('Size') < e.FEM)
             + igual(e.FEBI, 0) + (ex(32) < e.FEBI)
             + igual(e.lee(self._k('datos', 1)), 0),
             lambda: e.pon('FNOK', 0), self._muestras)

    def _muestras(self):
        e = self.e
        e.pon('FEIX', 0)        # muestra de la esquina baja
        e.pon('FEL', 1)         # salto de la entrada
        e.pon('FEKA', 0)        # entradas entre dos muestras
        e.pon('FEI', 0)

        def entrada():
            e.pon('FET', self._val('Size', e.FEI))      # Q32
            e.pon('FEX', e.lee(self._dir(VE, e.FEI)))
            e.pon('FED0', self._val('Domain', e.FEI * 2))
            e.pon('FED1', self._val('Domain', e.FEI * 2 + 1))
            e.pon('FEP0', 0)
            e.pon('FEP1', e.FET - UNO)
            e.si(e.FEI * 2 + 1 < self._num('Encode'), lambda: (
                e.pon('FEP0', self._val('Encode', e.FEI * 2)),
                e.pon('FEP1', self._val('Encode', e.FEI * 2 + 1))))
            self._interpola()
            self._acota('FEX', 0, e.FET - UNO)
            e.pon('FEIX', e.FEIX + e.FEX // UNO * e.FEL)

            def entre():
                e.si(e.FEKA < self.MAX_LADOS, lambda: (
                    e.escribe(self._dir(PI, e.FEKA * 2), e.FEL),
                    e.escribe(self._dir(PI + 1, e.FEKA * 2), e.FEX % UNO // 4),
                    e.pon('FEKA', e.FEKA + 1)),
                    lambda: e.si(ex(UNO // 2 - 1) < e.FEX % UNO,
                                 lambda: e.pon('FEIX', e.FEIX + e.FEL)))
            e.si(ex(3) < e.FEX % UNO, entre)
            e.pon('FEL', e.FEL * (e.FET // UNO))
            e.pon('FEI', e.FEI + 1)
        e.mientras(e.FEI < e.FEM, entrada)
        e.pon('FEMX', 1)        # valor mayor de una muestra, más uno
        e.pon('FEI', e.FEBI)
        e.mientras(e.FEI, lambda: (e.pon('FEMX', e.FEMX * 2),
                                   e.pon('FEI', e.FEI - 1)))
        e.pon('FEK', 1)         # esquinas
        e.pon('FEI', e.FEKA)
        e.mientras(e.FEI, lambda: (e.pon('FEK', e.FEK * 2),
                                   e.pon('FEI', e.FEI - 1)))
        def una_a_una():
            e.pon('FEJ', 0)
            e.mientras(e.FEJ < e.FENT, lambda: (self._componente(),
                                                e.pon('FEJ', e.FEJ + 1)))
        e.si((ex(3) < e.FEKA) * (e.FNAL + 2 * self.ESQUINAS < e.FNFI),
             self._por_ejes, una_a_una)

    ESQUINAS = 1 << MAX_LADOS

    def _por_ejes(self):
        """Lo mismo que `_componente` si hay muchas esquinas: se leen una vez y se
        juntan de dos en dos, una entrada cada vez.  Van donde aún no hay nada
        cargado: primero qué muestra es cada una y luego lo que vale."""
        e = self.e
        sitio, valor = e.FNAL, e.FNAL + self.ESQUINAS
        e.escribe(sitio, e.FEIX)
        e.pon('FEC', 1)
        e.pon('FEI', 0)

        def dobla():
            e.pon('FEW', e.lee(self._dir(PI, e.FEI * 2)))
            e.pon('FEU', 0)
            e.mientras(e.FEU < e.FEC, lambda: (
                e.escribe(sitio + e.FEC + e.FEU, e.lee(sitio + e.FEU) + e.FEW),
                e.pon('FEU', e.FEU + 1)))
            e.pon('FEC', e.FEC * 2)
            e.pon('FEI', e.FEI + 1)
        e.mientras(e.FEI < e.FEKA, dobla)

        def junta():
            e.pon('FEI', e.FEI - 1)
            e.pon('FEC', e.FEC // 2)
            e.pon('FEW', e.lee(self._dir(PI + 1, e.FEI * 2)))
            e.pon('FEU', 0)
            e.mientras(e.FEU < e.FEC, lambda: (
                e.escribe(valor + e.FEU, (
                    e.lee(valor + e.FEU) * (ex(1 << 30) - e.FEW)
                    + e.lee(valor + e.FEU + e.FEC) * e.FEW) // (1 << 30)),
                e.pon('FEU', e.FEU + 1)))

        def componente():
            e.pon('FEC', 0)
            e.mientras(e.FEC < e.FEK, lambda: (
                e.pon('FEU', e.lee(sitio + e.FEC)), self._muestra(),
                e.escribe(valor + e.FEC,
                          e.FEZ * (1 << 30) // (e.FEMX - 1)),
                e.pon('FEC', e.FEC + 1)))
            e.pon('FEI', e.FEKA)
            e.mientras(e.FEI, junta)
            e.pon('FEX', e.lee(valor) * 4)
            self._salida_de_tabla()
            e.pon('FEJ', e.FEJ + 1)
        e.pon('FEJ', 0)
        e.mientras(e.FEJ < e.FENT, componente)

    def _componente(self):
        """VT[FEJ]: suma de las esquinas por su peso (los pesos suman 2^30)"""
        e = self.e
        e.pon('FEA', 0)
        e.pon('FEC', 0)

        def esquina():
            e.pon('FEX', 1 << 30)
            e.pon('FEU', e.FEIX)
            e.pon('FEV', e.FEC)
            e.pon('FEI', 0)

            def lado():
                e.pon('FEW', e.lee(self._dir(PI + 1, e.FEI * 2)))
                e.si(e.FEV % 2,
                     lambda: e.pon('FEU', e.FEU + e.lee(self._dir(PI, e.FEI * 2))),
                     lambda: e.pon('FEW', ex(1 << 30) - e.FEW))
                e.pon('FEX', e.FEX * e.FEW // (1 << 30))
                e.pon('FEV', e.FEV // 2)
                e.pon('FEI', e.FEI + 1)
            e.mientras(e.FEI < e.FEKA, lado)
            e.si(e.FEX, lambda: (self._muestra(),
                                 e.pon('FEA', e.FEA + e.FEX * e.FEZ)))
            e.pon('FEC', e.FEC + 1)
        e.mientras(e.FEC < e.FEK, esquina)
        # de 0..MX-1 a /Decode, que por omisión es /Range
        e.pon('FEX', e.FEA // (e.FEMX - 1) * 4)
        self._salida_de_tabla()

    def _salida_de_tabla(self):
        """VT[FEJ] = FEX, de 0 a 1, por /Decode o /Range"""
        e = self.e

        def decode(clave):
            e.pon('FEP0', self._val(clave, e.FEJ * 2))
            e.pon('FEP1', self._val(clave, e.FEJ * 2 + 1))
        e.si(e.FEJ * 2 + 1 < self._num('Decode'), lambda: decode('Decode'),
             lambda: decode('Range'))
        # los pesos se truncan: el tope, exacto
        e.si(ex(UNO - 65) < e.FEX, lambda: e.pon('FEX', UNO))
        e.pon('FEY', e.FEP1 - e.FEP0)
        self._mul()
        e.escribe(self._dir(VT, e.FEJ), e.FEP0 + e.FEX)

    def _muestra(self):
        """FEZ = componente FEJ de la muestra FEU"""
        e = self.e
        e.pon('FEU', (e.FEU * e.FENT + e.FEJ) * e.FEBI)     # en bits
        e.pon('FET', e.FEU % 8 + e.FEBI)        # bits hasta el final
        e.pon('FEU', e.FEU // 8)
        e.pon('FEZ', 0)
        e.pon('FEW', 0)

        def octeto():
            e.pon('FEZ', e.FEZ * 256)
            e.si(e.FEU < e.lee(self._k('datos', 1)), lambda: e.pon(
                'FEZ', e.FEZ + e.lee(e.lee(self._k('datos')) + e.FEU // 8)
                // self._potencia256(e.FEU % 8) % 256))
            e.pon('FEU', e.FEU + 1)
            e.pon('FEW', e.FEW + 8)
        e.mientras(e.FEW < e.FET, octeto)
        e.pon('FEW', e.FEW - e.FET)
        e.mientras(e.FEW, lambda: (e.pon('FEZ', e.FEZ // 2),
                                   e.pon('FEW', e.FEW - 1)))
        e.pon('FEZ', e.FEZ % e.FEMX)

    # --- tipo 4 ---
    amplio = False      # con exponentes: ver `_ancha`

    def _tipo4(self):
        """Si algo no cabe en Q32.32, otra vez entera con exponentes"""
        e = self.e
        e.pon('FWH', 0)
        self._programa()

        def otra_vez():
            e.pon('FNOK', 1)
            self.amplio = True
            self._programa()
            self.amplio = False
        # juntando una tira, se deja para el camino de siempre
        e.si(igual(e.FQFA, 1) * e.FWH, lambda: (
            e.pon('FWH', 0), e.pon('FQMAL', 1)))
        e.si(e.FWH, otra_vez)

    def _desborda(self):
        self.e.pon('FWH', 1)
        self.e.pon('FNOK', 0)

    def _programa(self):
        e = self.e
        e.pon('FENT', self._num('Range') // 2)
        e.si(ex(MAX_COMP) < e.FENT, lambda: e.pon('FENT', MAX_COMP))
        e.pon('FESP', 0)
        e.pon('FBRO', 0)
        e.mientras((e.FESP < self._num('Domain') // 2) * (e.FESP < MAX_COMP),
                   lambda: (e.escribe(self._dir(PI, e.FESP * 2),
                                      e.lee(self._dir(VE, e.FESP))),
                            e.escribe(self._dir(PI + 1, e.FESP * 2), 0),
                            e.pon('FESP', e.FESP + 1)))
        e.pon('FEPC', e.lee(self._k('datos')))
        e.pon('FEPF', e.FEPC + e.lee(self._k('datos', 1)))
        e.si(igual(e.FEPC, e.FEPF), lambda: e.pon('FNOK', 0))
        if not self.amplio:
            # la tira de píxeles se para en el tramo largo, o sigue tras él
            e.si(igual(e.FQFA, 1), lambda: e.pon('FEPF', e.FQDE))
            e.si(igual(e.FQFA, 3), self.pon_pila)
        e.mientras((e.FEPC < e.FEPF) * e.FNOK, self._instr)
        if not self.amplio:
            e.si(igual(e.FQFA, 1), self.guarda_pila)
        e.si(e.FESP < e.FENT, lambda: e.pon('FNOK', 0))

        def salida():
            e.pon('FEI', 0)
            sitio = (e.FESP - e.FENT + e.FEI) * 2

            def una():
                e.pon('FEA', e.lee(self._dir(PI, sitio)))
                if self.amplio:
                    e.pon('FEAT', e.lee(self._dir(PI + 1, sitio)))
                    self._satura('FEA', 'FEAT')
                e.escribe(self._dir(VT, e.FEI), e.FEA)
                e.pon('FEI', e.FEI + 1)
            e.mientras(e.FEI < e.FENT, una)
        e.si(e.FNOK, salida)

    def _instr(self):
        """Una instrucción: quita FEQU valores y, si FEPO, pone FER (FERT)"""
        e = self.e
        e.pon('FEOP', e.lee(e.FEPC))
        e.pon('FEAR', e.lee(e.FEPC + 1))
        e.pon('FEPC', e.FEPC + 2)
        e.pon('FEQU', 0)
        e.pon('FEPO', 0)
        e.pon('FER', 0)
        e.pon('FERT', 0)
        for n in ('FEA', 'FEAT', 'FEB', 'FEBT'):
            e.pon(n, 0)
        e.si(e.FESP, lambda: (
            e.pon('FEA', e.lee(self._dir(PI, (e.FESP - 1) * 2))),
            e.pon('FEAT', e.lee(self._dir(PI + 1, (e.FESP - 1) * 2)))))
        e.si(1 < e.FESP, lambda: (
            e.pon('FEB', e.lee(self._dir(PI, (e.FESP - 2) * 2))),
            e.pon('FEBT', e.lee(self._dir(PI + 1, (e.FESP - 2) * 2)))))
        if self.amplio:
            for n, t in (('FWA', 'FEAT'), ('FWB', 'FEBT')):
                e.pon(n, 0)
                e.si(1 < getattr(e, t),
                     lambda n=n, t=t: e.pon(n, getattr(e, t) - 1))
            e.pon('FWF', 0)
            e.pon('FWR', 0)
        ramas = [(NOP, lambda: None),
                 (LIT, lambda: (e.pon('FER', e.FEAR), e.pon('FEPO', 1))),
                 (JF, self._salta_si_no),
                 (JMP, lambda: e.pon('FEPC', e.FEAR))]
        for n in OPS:
            ramas.append((COD[n], lambda n=n: self._operador(n)))
        ramas.append((BUC, self._bucle))

        def reparte(rs):
            if len(rs) == 1:
                rs[0][1]()
                return
            m = len(rs) // 2
            e.si(e.FEOP < rs[m][0], lambda: reparte(rs[:m]),
                 lambda: reparte(rs[m:]))
        reparte(ramas)
        if self.amplio:
            e.si(e.FWF, self._ancha)
        e.si(e.FESP < e.FEQU, lambda: e.pon('FNOK', 0),
             lambda: e.pon('FESP', e.FESP - e.FEQU))

        def pone():
            e.escribe(self._dir(PI, e.FESP * 2), e.FER)
            e.escribe(self._dir(PI + 1, e.FESP * 2), e.FERT)
            e.pon('FESP', e.FESP + 1)
        e.si(e.FEPO, lambda: e.si(e.FESP < MAX_PILA, pone,
                                  lambda: e.pon('FNOK', 0)))

    def _salta_si_no(self):
        e = self.e
        e.pon('FEQU', 1)
        e.si(igual(e.FEA, 0), lambda: e.pon('FEPC', e.FEAR))

    def _operador(self, n):
        e = self.e
        e.pon('FEQU', _ARG.get(n, 2))

        def haz():
            if self.amplio and n in ('and', 'or', 'xor', 'not', 'bitshift',
                                     'index', 'copy', 'roll'):
                self._satura('FEA', 'FEAT')
                if _ARG.get(n, 2) == 2:
                    self._satura('FEB', 'FEBT')
            amplio = getattr(self, '_an_' + n, None) if self.amplio else None
            (amplio or getattr(self, '_op_' + n))()
        e.si(1 - (e.FESP < _ARG.get(n, 2)), haz)

    def _da(self, v, logico=0):
        e = self.e
        e.pon('FER', v)
        e.pon('FERT', logico)
        e.pon('FEPO', 1)

    # --- números anchos ---
    # Uno que no cabe en Q32.32 es celda * 2^k, con |celda| de 2^62 a 2^63, y
    # lleva k + 1 donde los demás dicen si son lógicos.
    def _satura(self, n, t):
        """El número n, de clase t, sin exponente"""
        e = self.e
        e.si(1 < getattr(e, t), lambda: (
            e.si(self._es_neg(getattr(e, n)), lambda: e.pon(n, MIT + 1),
                 lambda: e.pon(n, MIT - 1)),
            e.pon(t, 0)))

    def _clase(self):
        """La de A si es ancho; si no, número"""
        return (1 < self.e.FEAT) * self.e.FEAT if self.amplio else 0

    def _magnitudes(self):
        """FEX, FES = |B| y su signo; FEY, FES2 = los de A"""
        e = self.e
        e.pon('FEX', e.FEB)
        e.pon('FEY', e.FEA)
        self._abs('FEX', 'FES')
        self._abs('FEY', 'FES2')

    def _pide_fija(self):
        """A, ancho, a las celdas de `_fija`"""
        e = self.e
        e.pon('FEX', e.FEA)
        self._abs('FEX', 'FWS')
        e.pon('FWK', e.FWA + SESGO)
        e.pon('FWF', 1)

    def _ancha(self):
        """FER, FERT = lo que falte según FWF: 1 nada, 2 producto, 3 suma o
        4 cociente de FEX * 2^FWB y FEY * 2^FWA, de signos FES y FES2"""
        e = self.e

        def mitad(n, k, de=1):
            e.pon(n, getattr(e, n) // 2)
            e.pon(k, getattr(e, k) + de)

        def doble(n, k, de=1):
            e.pon(n, getattr(e, n) * 2)
            e.pon(k, getattr(e, k) - de)
        signo = lambda: e.pon('FWS', igual(e.FES + e.FES2, 1))

        def producto():
            signo()
            e.pon('FWK', e.FWA + e.FWB + (SESGO + F))

            def haz():
                for n in ('FEX', 'FEY'):
                    e.mientras(getattr(e, n) < (1 << 62),
                               lambda: doble(n, 'FWK'))
                # los 64 bits altos
                e.pon('FEU', e.FEX % UNO)
                e.pon('FEV', e.FEY % UNO)
                e.pon('FEX', e.FEX // UNO)
                e.pon('FEY', e.FEY // UNO)
                e.pon('FEX', e.FEX * e.FEY + (e.FEX * e.FEV // UNO
                                              + e.FEY * e.FEU // UNO))
            e.si((0 < e.FEX) * (0 < e.FEY), haz, lambda: e.pon('FEX', 0))

        def suma():
            e.mientras(e.FWA < e.FWB, lambda: mitad('FEY', 'FWA'))
            e.mientras(e.FWB < e.FWA, lambda: mitad('FEX', 'FWB'))
            e.pon('FWK', e.FWA + SESGO)
            e.pon('FWS', e.FES)
            e.si(igual(e.FES, e.FES2), lambda: e.pon('FEX', e.FEX + e.FEY),
                 lambda: e.si(e.FEX < e.FEY, lambda: (
                     e.pon('FWS', e.FES2), e.pon('FEX', e.FEY - e.FEX)),
                     lambda: e.pon('FEX', e.FEX - e.FEY)))

        def cociente():
            signo()
            e.pon('FWK', e.FWB + (SESGO + F) - e.FWA)

            def haz():
                e.mientras(e.FEX < (1 << 62), lambda: doble('FEX', 'FWK'))
                e.mientras(UNO - 1 < e.FEY, lambda: mitad('FEY', 'FWK', -1))
                e.mientras(e.FEY < (1 << 31), lambda: doble('FEY', 'FWK', -1))
                e.pon('FEX', e.FEX // e.FEY)
            e.si(e.FEX * igual(e.FEY, 0), lambda: e.pon('FEX', 0))
            e.si(e.FEX, haz)
        for k, f in ((2, producto), (3, suma), (4, cociente)):
            e.si(igual(e.FWF, k), f)
        self._fija()

    def _fija(self):
        """FER, FERT = FEX * 2^(FWK - SESGO), redondeado según FWR (1 hacia
        cero, 2 abajo, 3 arriba, 4 al más cercano) y con el signo FWS"""
        e = self.e
        mitad = lambda: (e.pon('FEX', e.FEX // 2), e.pon('FWK', e.FWK + 1))
        cabe = lambda: e.mientras(MIT - 1 < e.FEX, mitad)

        def redondea():
            # FEY = uno, a la escala de FEX
            e.pon('FEY', UNO)
            e.pon('FEU', e.FWK - SESGO)
            e.mientras(e.FEU, lambda: (e.pon('FEY', e.FEY // 2),
                                       e.pon('FEU', e.FEU - 1)))
            e.pon('FEV', e.FEX % e.FEY)
            e.pon('FEX', e.FEX - e.FEV)
            e.pon('FEU', 0)
            e.si(e.FEV, lambda: (
                e.si(igual(e.FWR, 2), lambda: e.pon('FEU', e.FWS)),
                e.si(igual(e.FWR, 3), lambda: e.pon('FEU', 1 - e.FWS)),
                e.si(igual(e.FWR, 4), lambda: e.pon(
                    'FEU', e.FEY < e.FEV * 2 + 1 - e.FWS))))
            e.si(e.FEU, lambda: e.pon('FEX', e.FEX + e.FEY))
            cabe()

        def haz():
            cabe()
            e.mientras((e.FWK < SESGO) * (0 < e.FEX), mitad)
            e.mientras((SESGO < e.FWK) * (e.FEX < (1 << 62)), lambda: (
                e.pon('FEX', e.FEX * 2), e.pon('FWK', e.FWK - 1)))
            e.si(e.FWR * (e.FWK < SESGO + F), redondea)
            e.si(SESGO + MAX_EXP < e.FWK, lambda: e.pon('FWK', SESGO + MAX_EXP))
            e.pon('FER', e.FEX)
            e.si(e.FWS * (0 < e.FER), lambda: self._neg('FER'))
            e.si(SESGO < e.FWK, lambda: e.pon('FERT', e.FWK - (SESGO - 1)))
        e.pon('FER', 0)
        e.pon('FERT', 0)
        e.pon('FEPO', 1)
        e.si(e.FEX, haz)

    def _suma(self, v):
        lejos = lambda v: MIT - 1 < v + (1 << 62)
        self.e.si(lejos(self.e.FEA) + lejos(self.e.FEB), self._desborda,
                  lambda: self._da(v))

    def _op_add(self): self._suma(self.e.FEA + self.e.FEB)
    def _op_sub(self): self._suma(self.e.FEB - self.e.FEA)

    def _op_mul(self):
        e = self.e
        self._magnitudes()
        e.pon('FEU', e.FEX // UNO)
        e.pon('FEG', e.FEY // UNO)

        def cabe():
            e.pon('FEX', e.FEB)
            e.pon('FEY', e.FEA)
            self._da(self._producto())
        e.si((1 << 31) - 1 < (e.FEU + 1) * (e.FEG + 1), self._desborda, cabe)

    def _op_div(self):
        e = self.e
        self._magnitudes()
        e.pon('FEU', 0)
        e.si(e.FEY, lambda: e.pon('FEU', e.FEX // e.FEY))
        e.si((1 << 31) - 1 < e.FEU, self._desborda,
             lambda: (self._div_abs(False), self._da(e.FEX)))

    def _an_mul(self):
        self._magnitudes()
        self.e.pon('FWF', 2)

    def _an_add(self):
        self._magnitudes()
        self.e.pon('FWF', 3)

    def _an_sub(self):
        self._magnitudes()
        self.e.pon('FES2', 1 - self.e.FES2)
        self.e.pon('FWF', 3)

    def _an_div(self):
        self._magnitudes()
        self.e.pon('FWF', 4)

    def _an_idiv(self):
        self._an_div()
        self.e.pon('FWR', 1)

    def _op_exp(self):
        """La base de más de 2^31 no llega aquí; el resultado sí"""
        e = self.e
        e.pon('FEX', e.FEB)
        e.pon('FEY', e.FEA)

        def exp2():
            self._abs('FEX', 'FES')
            self._abs('FEY', 'FES2')
            # el logaritmo no pasa de 32, pero el exponente es cualquiera
            e.si((1 << 31) - 1 < (e.FEX // UNO + 1) * (e.FEY // UNO + 1),
                 lambda: (e.pon('FEX', 40 * UNO),
                          e.si(igual(e.FES + e.FES2, 1),
                               lambda: self._neg('FEX'))),
                 self._mul_abs)
            e.si(self._menor(31 * UNO - 1, e.FEX), lambda: e.pon('FWH', 1))
            self._exp2()
        self._potencia(exp2)
        e.si(e.FWH, self._desborda, lambda: self._da(e.FEX))

    def _an_exp(self):
        """Por logaritmos: el del resultado dice si cabe"""
        e = self.e
        self._satura('FEA', 'FEAT')
        e.pon('FEX', e.FEB)
        e.pon('FEY', e.FEA)
        e.pon('FWK', e.FWB + SESGO)

        def exp2():
            e.pon('FEX', e.FEX + e.FWB * UNO)
            e.pon('FWK', SESGO)
            self._abs('FEX', 'FES')
            self._abs('FEY', 'FES2')
            tope = 2 * MAX_EXP * UNO
            e.si((1 << 31) - 1 < (e.FEX // UNO + 1) * (e.FEY // UNO + 1),
                 lambda: (e.pon('FEX', tope),
                          e.si(igual(e.FES + e.FES2, 1),
                               lambda: self._neg('FEX'))),
                 self._mul_abs)
            e.si(self._menor(tope, e.FEX), lambda: e.pon('FEX', tope))

            def largo():
                e.pon('FWK', e.FEX // UNO + (SESGO - 30))
                e.pon('FEX', e.FEX % UNO + 30 * UNO)
            e.si(self._menor(31 * UNO - 1, e.FEX), largo)
            self._exp2()
        self._potencia(exp2)
        e.si(igual(e.FWK, SESGO), lambda: self._da(e.FEX), lambda: (
            self._abs('FEX', 'FWS'), e.pon('FWF', 1)))

    def _op_atan(self):
        e = self.e
        e.pon('FEX', e.FEB)
        e.pon('FEY', e.FEA)
        self._atan()
        self._da(e.FEX)

    def _an_atan(self):
        """Solo cuenta la proporción"""
        e = self.e
        self._magnitudes()
        e.mientras(e.FWA < e.FWB, lambda: (e.pon('FEY', e.FEY // 2),
                                           e.pon('FWA', e.FWA + 1)))
        e.mientras(e.FWB < e.FWA, lambda: (e.pon('FEX', e.FEX // 2),
                                           e.pon('FWB', e.FWB + 1)))
        e.si(e.FES * (0 < e.FEX), lambda: self._neg('FEX'))
        e.si(e.FES2 * (0 < e.FEY), lambda: self._neg('FEY'))
        self._atan()
        self._da(e.FEX)

    def _op_dup(self):
        self._da(self.e.FEA, self.e.FEAT)
        self.e.pon('FEQU', 0)
    def _op_pop(self): pass
    def _op_true(self): self._da(UNO, 1)
    def _op_false(self): self._da(0, 1)
    def _op_cvr(self): self._da(self.e.FEA, self._clase())

    def _op_neg(self):
        self._da(self.e.FEA, self._clase())
        self._neg('FER')

    def _op_abs(self):
        self._da(self.e.FEA, self._clase())
        self._abs('FER', 'FES')

    def _op_exch(self):
        e = self.e
        self._da(e.FEB, e.FEBT)
        e.pon('FEQU', 1)
        e.escribe(self._dir(PI, (e.FESP - 2) * 2), e.FEA)
        e.escribe(self._dir(PI + 1, (e.FESP - 2) * 2), e.FEAT)

    def _entero(self, modo):
        """cvi y truncate, hacia cero; floor, ceiling y round"""
        e = self.e
        if self.amplio:
            self._pide_fija()
            e.pon('FWR', ('cero', 'suelo', 'techo', 'medio').index(modo) + 1)
            return
        e.pon('FEX', e.FEA)
        if modo == 'cero':
            self._abs('FEX', 'FES')
            e.pon('FEX', e.FEX // UNO * UNO)
            e.si(e.FES, lambda: self._neg('FEX'))
        else:
            mas = {'suelo': 0, 'techo': UNO - 1, 'medio': UNO // 2}[modo]
            e.pon('FEX', (e.FEX + (MIT + mas)) // UNO * UNO + MIT)
        self._da(e.FEX)

    def _op_cvi(self): self._entero('cero')
    def _op_truncate(self): self._entero('cero')
    def _op_floor(self): self._entero('suelo')
    def _op_ceiling(self): self._entero('techo')
    def _op_round(self): self._entero('medio')

    def _op_idiv(self):
        e = self.e
        self._magnitudes()
        e.si(e.FEY, lambda: e.pon('FEX', e.FEX // e.FEY * UNO),
             lambda: e.pon('FEX', 0))
        e.si(igual(e.FES + e.FES2, 1), lambda: self._neg('FEX'))
        self._da(e.FEX)

    def _op_mod(self):
        """El resto lleva el signo de B"""
        e = self.e
        self._magnitudes()
        e.si(e.FEY, lambda: e.pon('FEX', e.FEX % e.FEY),
             lambda: e.pon('FEX', 0))
        e.si(e.FES, lambda: self._neg('FEX'))
        self._da(e.FEX)

    def _an_mod(self):
        e = self.e
        self._magnitudes()

        def resto():
            e.pon('FEX', e.FEX % e.FEY)
            e.pon('FWK', e.FWA + SESGO)
            e.mientras(e.FWA < e.FWB, lambda: (
                e.pon('FEX', e.FEX * 2 % e.FEY), e.pon('FWB', e.FWB - 1)))
        # con menos exponente que A, B ya es el resto
        e.pon('FWK', e.FWB + SESGO)
        e.si(e.FEY, lambda: e.si(1 - (e.FWB < e.FWA), resto),
             lambda: e.pon('FEX', 0))
        e.pon('FWS', e.FES)
        e.pon('FWF', 1)

    def _unaria(self, metodo):
        e = self.e
        e.pon('FEX', e.FEA)
        metodo()
        self._da(e.FEX)

    def _op_sqrt(self): self._unaria(self._raiz)

    def _an_sqrt(self):
        e = self.e
        e.pon('FEX', e.FEA)
        e.si(self._es_neg(e.FEX), lambda: e.pon('FEX', 0))
        e.si(e.FWA % 2, lambda: (e.pon('FWA', e.FWA + 1),
                                 e.pon('FEX', e.FEX // 2)))
        self._raiz()
        e.pon('FWK', e.FWA // 2 + SESGO)
        e.pon('FWS', 0)
        e.pon('FWF', 1)

    def _grados(self):
        """FEA, si es ancho, sin las vueltas enteras"""
        e = self.e

        def haz():
            self._abs('FEA', 'FES')
            e.pon('FEA', e.FEA % (360 * UNO))
            e.mientras(e.FWA, lambda: (
                e.pon('FEA', e.FEA * 2 % (360 * UNO)),
                e.pon('FWA', e.FWA - 1)))
            e.si(e.FES * (0 < e.FEA), lambda: self._neg('FEA'))
        if self.amplio:
            e.si(e.FWA, haz)

    def _op_sin(self):
        self._grados()
        self._unaria(self._seno)

    def _op_cos(self):
        self._grados()
        self._unaria(self._coseno)

    def _logaritmo(self, factor):
        e = self.e

        def haz():
            self._log2()
            if self.amplio:
                e.pon('FEX', e.FEX + e.FWA * UNO)
            e.pon('FEY', q(factor))
            self._mul()
        e.pon('FEX', e.FEA)
        e.si(self._es_neg(e.FEX) + igual(e.FEX, 0),
             lambda: e.pon('FEX', 0), haz)
        self._da(e.FEX)

    def _op_ln(self): self._logaritmo(0.6931471805599453)
    def _op_log(self): self._logaritmo(0.3010299956639812)

    def _iguales(self):
        e = self.e
        v = igual(e.FEA, e.FEB)
        return v * igual(e.FWA, e.FWB) if self.amplio else v

    def _op_eq(self): self._da(self._iguales() * UNO, 1)
    def _op_ne(self): self._da((1 - self._iguales()) * UNO, 1)

    def _ordena(self, a, b, no):
        """a < b, o lo contrario; entre anchos manda el de más exponente"""
        e = self.e
        va, vb, ka, kb = (getattr(e, p + n) for p in ('FE', 'FW')
                          for n in (a, b))
        menor = self._menor(va, vb)
        if self.amplio:
            e.pon('FEX', menor)
            e.si(ka < kb, lambda: e.pon('FEX', 1 - self._es_neg(vb)))
            e.si(kb < ka, lambda: e.pon('FEX', self._es_neg(va)))
            menor = e.FEX
        self._da((1 - menor if no else menor) * UNO, 1)

    def _op_lt(self): self._ordena('B', 'A', False)
    def _op_gt(self): self._ordena('A', 'B', False)
    def _op_ge(self): self._ordena('B', 'A', True)
    def _op_le(self): self._ordena('A', 'B', True)

    def _op_not(self):
        e = self.e
        # entero: complemento a uno de sus 32 bits
        e.si(e.FEAT, lambda: self._da(ex(UNO) - e.FEA, 1),
             lambda: self._da((ex(UNO - 1) - e.FEA // UNO) * UNO))

    def _bit_a_bit(self, cual):
        e = self.e
        e.pon('FEU', e.FEA // UNO)
        e.pon('FEV', e.FEB // UNO)
        e.pon('FEW', UNO)
        e.pon('FEX', 0)

        def bit():
            s = e.FEU % 2 + e.FEV % 2
            e.si({'and': igual(s, 2), 'or': 0 < s, 'xor': igual(s, 1)}[cual],
                 lambda: e.pon('FEX', e.FEX + e.FEW))
            e.pon('FEU', e.FEU // 2)
            e.pon('FEV', e.FEV // 2)
            e.pon('FEW', e.FEW * 2)
        e.mientras(e.FEU + e.FEV, bit)
        self._da(e.FEX, e.FEAT * e.FEBT)

    def _op_and(self): self._bit_a_bit('and')
    def _op_or(self): self._bit_a_bit('or')
    def _op_xor(self): self._bit_a_bit('xor')

    def _op_bitshift(self):
        e = self.e
        e.pon('FEX', e.FEB // UNO)
        e.pon('FEY', e.FEA)
        self._abs('FEY', 'FES')
        e.pon('FEY', e.FEY // UNO)
        e.si(ex(32) < e.FEY, lambda: e.pon('FEY', 32))
        e.mientras(e.FEY, lambda: (
            e.si(e.FES, lambda: e.pon('FEX', e.FEX // 2),
                 lambda: e.pon('FEX', e.FEX * 2 % UNO)),
            e.pon('FEY', e.FEY - 1)))
        self._da(e.FEX * UNO)

    def _op_index(self):
        e = self.e
        e.pon('FEI', e.FEA // UNO)
        e.si(self._es_neg(e.FEA) + (e.FESP < e.FEI + 2),
             lambda: e.pon('FNOK', 0),
             lambda: self._da(
                 e.lee(self._dir(PI, (e.FESP - 2 - e.FEI) * 2)),
                 e.lee(self._dir(PI + 1, (e.FESP - 2 - e.FEI) * 2))))

    def _op_copy(self):
        e = self.e
        e.pon('FEN', e.FEA // UNO)
        e.pon('FEQU', 0)

        def haz():
            e.pon('FESP', e.FESP - 1)
            e.pon('FEI', 0)
            e.mientras(e.FEI < e.FEN, lambda: (
                [e.escribe(self._dir(PI + k, (e.FESP + e.FEI) * 2),
                           e.lee(self._dir(PI + k,
                                           (e.FESP + e.FEI - e.FEN) * 2)))
                 for k in (0, 1)],
                e.pon('FEI', e.FEI + 1)))
            e.pon('FESP', e.FESP + e.FEN)
        e.si(self._es_neg(e.FEA) + (e.FESP < e.FEN + 1)
             + (ex(MAX_PILA) < e.FESP + e.FEN),
             lambda: e.pon('FNOK', 0), haz)

    def _op_roll(self):
        e = self.e
        e.pon('FEN', e.FEB // UNO)      # cuántos
        e.pon('FEQU', 0)

        def haz():
            e.pon('FESP', e.FESP - 2)
            e.pon('FEX', e.FEA)
            self._abs('FEX', 'FES')
            e.pon('FEJ', e.FEX // UNO % e.FEN)
            e.si(e.FES * (0 < e.FEJ), lambda: e.pon('FEJ', e.FEN - e.FEJ))
            for ida in (1, 0):
                e.pon('FEI', 0)
                pila = lambda k: self._dir(PI + k,
                                           (e.FESP - e.FEN + e.FEI) * 2)
                copia = lambda k: self._dir(
                    PT + k, (e.FEI + e.FEJ) % e.FEN * 2 if ida else e.FEI * 2)
                e.mientras(e.FEI < e.FEN, lambda: (
                    [e.escribe(copia(k), e.lee(pila(k))) if ida
                     else e.escribe(pila(k), e.lee(copia(k))) for k in (0, 1)],
                    e.pon('FEI', e.FEI + 1)))
        e.si(self._es_neg(e.FEB) + (e.FESP < e.FEN + 2),
             lambda: e.pon('FNOK', 0),
             lambda: e.si(e.FEN, haz, lambda: e.pon('FESP', e.FESP - 2)))

    # ==================================================================
    # color
    # ==================================================================
    def _olvida_ultimo(self):
        pass

    def resuelve(self):
        """Las entradas VE por la lista FNLIS (0 = ninguna) y de ahí al espacio
        FNESP -> FKR, FKG, FKB en 0..255; FNOK = se pudo.  Sin espacio
        conocido manda el número de salidas."""
        e = self.e
        clase = e.lee(e.FNET)
        self._olvida_ultimo()
        e.pon('FNOK', 1)
        e.pon('FNNS', 0)
        e.pon('FNET', e.FNESP)
        e.pon('FNPA', 1)

        def funcion():
            self.evalua()
            e.pon('FEI', 0)
            e.mientras(e.FEI < e.FNNS, lambda: (
                e.escribe(self._dir(VE, e.FEI), e.lee(self._dir(VS, e.FEI))),
                e.pon('FEI', e.FEI + 1)))
            # si da menos de las que hacen falta
            e.mientras(e.FEI < 4, lambda: (
                e.escribe(self._dir(VE, e.FEI), 0), e.pon('FEI', e.FEI + 1)))

        def sin_calculo():
            e.pon('FNCLA', clase)
            e.si(igual(e.FNCLA, INDEXADO), self._indexado)
            e.pon('FNET', e.FNET + ETAPA)

        def etapa():
            e.pon('FNCLA', NADA)

            def mira():
                e.mientras(igual(clase, INDEXADO) + igual(clase, PATRON),
                           sin_calculo)
                e.pon('FNCLA', clase)
            e.si(e.FNET, mira)

            def tinta():
                e.pon('FNLIS', e.lee(e.FNET + 1))
                e.pon('FNET', e.FNET + ETAPA)
                e.pon('FNPA', 1)

            def final():
                e.si(igual(e.FNCLA, ICC), lambda: (
                    self._comps_icc(), e.pon('FNCLA', e.FNNE // 2)))

                def por_salidas():
                    for n, k in ((1, GRIS), (3, RGB), (4, CMYK)):
                        e.si(igual(e.FNNS, n),
                             lambda k=k: e.pon('FNCLA', k))
                e.si(igual(e.FNCLA, NADA), por_salidas)
                self._ultimo()
            e.si(igual(e.FNCLA, TINTA), tinta, final)

        def paso():
            e.pon('FNPA', 0)
            e.si(e.FNLIS, funcion)
            e.si(e.FNOK, etapa)
        e.mientras(e.FNPA, paso)

    def _comps_icc(self):
        """FNNE = /N del perfil de la etapa FNET: 1, 3 o 4"""
        e = self.e
        e.pon('FNNE', 3)
        e.pon('FENO', e.lee(e.lee(e.FNET + 1) + 1))
        e.si(e.FENO, lambda: e.si(self._num('N'), lambda: e.pon(
            'FNNE', self._val('N') // UNO)))
        e.si((ex(4) < e.FNNE) + igual(e.FNNE, 0) + igual(e.FNNE, 2),
             lambda: e.pon('FNNE', 3))

    def componentes(self):
        """FNNE = cuántos componentes lleva la etapa FNET"""
        e = self.e
        c = e.lee(e.FNET)
        e.pon('FNNE', 3)
        e.si(igual(c, GRIS) + igual(c, CALGRIS) + igual(c, INDEXADO),
             lambda: e.pon('FNNE', 1))
        e.si(igual(c, CMYK), lambda: e.pon('FNNE', 4))
        e.si(igual(c, TINTA), lambda: e.pon('FNNE', e.lee(e.FNET + 2)))
        e.si(igual(c, ICC), self._comps_icc)

    def componentes_espacio(self):
        self.e.pon('FNET', self.e.FNESP)
        self.e.si(igual(self.e.lee(self.e.FNET), PATRON),
                  lambda: self.e.pon('FNET', self.e.FNET + ETAPA))
        self.componentes()

    def _indexado(self):
        e = self.e
        e.pon('FEX', e.lee(self._dir(VE)))
        e.si(self._es_neg(e.FEX), lambda: e.pon('FEX', 0))
        e.pon('FEK', (e.FEX + UNO // 2) // UNO)
        e.si(e.lee(e.FNET + 3) < e.FEK, lambda: e.pon('FEK', e.lee(e.FNET + 3)))
        e.pon('FEL', e.lee(e.FNET + 4))
        # componentes del espacio base, la etapa siguiente
        e.pon('FNET', e.FNET + ETAPA)
        self.componentes()
        e.pon('FENO', 0)
        e.si(igual(e.lee(e.FNET), LAB),
             lambda: e.pon('FENO', e.lee(e.lee(e.FNET + 1) + 1)))
        e.pon('FNET', e.FNET - ETAPA)
        e.pon('FEI', 0)

        def uno():
            e.pon('FEX', e.lee(e.FEL + e.FEK * e.FNNE + e.FEI)
                  * ex(UNO) // 255)

            def de_lab():
                # L va de 0 a 100; a y b, en /Range
                e.pon('FEP0', 0)
                e.pon('FEP1', 100 * UNO)

                def ab():
                    e.pon('FEP0', q(-100))
                    e.si(ex(3) < self._num('Range'), lambda: (
                        e.pon('FEP0', self._val('Range', e.FEI * 2 - 2)),
                        e.pon('FEP1', self._val('Range', e.FEI * 2 - 1))))
                e.si(e.FEI, ab)
                e.pon('FEY', e.FEP1 - e.FEP0)
                self._mul()
                e.pon('FEX', e.FEX + e.FEP0)
            e.si(e.FENO, de_lab)
            e.escribe(self._dir(VE, e.FEI), e.FEX)
            e.pon('FEI', e.FEI + 1)
        e.mientras(e.FEI < e.FNNE, uno)

    def _a_byte(self, d, v):
        """d = v, de 0 a 1, en 0..255"""
        e = self.e
        e.pon('FEX', v)
        e.si(self._es_neg(e.FEX), lambda: e.pon('FEX', 0))
        e.si(ex(UNO) < e.FEX, lambda: e.pon('FEX', UNO))
        e.pon(d, (e.FEX * 255 + UNO // 2) // UNO)

    def _cmyk_a_rgb(self):
        """FKR, FKG, FKB = color de las tintas FKR, FKG, FKB, FKW (0..255)"""
        e = self.e
        tintas.color(e, ('FKR', 'FKG', 'FKB', 'FKW'), ('FKR', 'FKG', 'FKB'),
                     ('FKX', 'FKY', 'FKZ', 'FKU', 'FKV', 'FKA'))

    def _ultimo(self):
        e = self.e
        v = lambda i: e.lee(self._dir(VE + i))

        def gris():
            self._a_byte('FKR', v(0))
            e.pon('FKG', e.FKR)
            e.pon('FKB', e.FKR)

        def rgb():
            for i, d in enumerate(('FKR', 'FKG', 'FKB')):
                self._a_byte(d, v(i))

        def cmyk():
            for i, d in enumerate(('FKR', 'FKG', 'FKB', 'FKW')):
                self._a_byte(d, v(i))
            self._cmyk_a_rgb()

        def calibrado():
            e.pon('FENO', e.lee(e.lee(e.FNET + 1) + 1))
            e.si(e.FENO, lambda: e.si(igual(e.FNCLA, LAB), self._lab,
                                      self._cal), lambda: e.pon('FNOK', 0))
        e.si(igual(e.FNCLA, GRIS), gris)
        e.si(igual(e.FNCLA, RGB), rgb)
        e.si(igual(e.FNCLA, CMYK), cmyk)
        e.pon('FNPA', igual(e.FNCLA, CALRGB) * e.lee(e.FNET + 4))
        e.si(e.FNPA, self._de_perfil, lambda: e.si(
            igual(e.FNCLA, CALGRIS) + igual(e.FNCLA, CALRGB)
            + igual(e.FNCLA, LAB), calibrado))
        e.pon('FNPA', 0)
        e.si(ex(LAB) < e.FNCLA, lambda: e.pon('FNOK', 0))

    # --- espacios con blanco propio ---
    def _gamma(self, d, i, j):
        """d = componente i, de 0 a 1, elevado al número j de /Gamma"""
        e = self.e
        e.pon('FEX', e.lee(self._dir(VE + i)))
        self._acota('FEX', 0, UNO)
        e.pon('FEY', UNO)
        e.si(ex(j) < self._num('Gamma'),
             lambda: e.pon('FEY', self._val('Gamma', j)))
        self._potencia()
        e.pon(d, e.FEX)

    def _cal(self):
        """CalGray y CalRGB"""
        e = self.e

        def gris():
            # sobre su blanco: un gris neutro
            self._gamma('FKX', 0, 0)
            e.pon('FEX', e.FKX)
            self._curva('FKR')
            e.pon('FKG', e.FKR)
            e.pon('FKB', e.FKR)

        def color():
            for i, d in enumerate(('FKU', 'FKV', 'FKW')):
                self._gamma(d, i, i)
            for j, d in enumerate(('FKX', 'FKY', 'FKZ')):
                def con_matriz(j=j, d=d):
                    e.pon('FEA', 0)
                    for i, c in enumerate(('FKU', 'FKV', 'FKW')):
                        e.pon('FEX', getattr(e, c))
                        e.pon('FEY', self._val('Matrix', 3 * i + j))
                        self._mul()
                        e.pon('FEA', e.FEA + e.FEX)
                    e.pon(d, e.FEA)
                c = ('FKU', 'FKV', 'FKW')[j]
                e.si(ex(8) < self._num('Matrix'), con_matriz,
                     lambda d=d, c=c: e.pon(d, getattr(e, c)))
            self._xyz()
        e.si(igual(e.FNCLA, CALGRIS), gris, color)

    def _lab(self):
        e = self.e
        v = lambda i: e.lee(self._dir(VE + i))
        for i, d in enumerate(('FKU', 'FKV', 'FKW')):
            e.pon('FEX', v(i))
            if i == 0:
                self._acota('FEX', 0, 100 * UNO)
            else:
                e.pon('FED0', q(-100))
                e.pon('FED1', 100 * UNO)
                e.si(ex(3) < self._num('Range'), lambda i=i: (
                    e.pon('FED0', self._val('Range', 2 * i - 2)),
                    e.pon('FED1', self._val('Range', 2 * i - 1))))
                self._acota('FEX', e.FED0, e.FED1)
            e.pon(d, e.FEX)

        def entre(n, k):
            """n = n / k, con signo"""
            self._abs(n, 'FES')
            e.pon(n, getattr(e, n) // k)
            e.si(e.FES, lambda: self._neg(n))
        e.pon('FKU', (e.FKU + 16 * UNO) // 116)
        entre('FKV', 500)
        entre('FKW', 200)
        e.pon('FKX', e.FKU + e.FKV)
        e.pon('FKY', e.FKU)
        e.pon('FKZ', e.FKU - e.FKW)
        for j, d in enumerate(('FKX', 'FKY', 'FKZ')):
            def cubo(d=d):
                for _ in range(2):
                    e.pon('FEY', getattr(e, d))
                    self._mul()

            def recta():
                e.pon('FEX', e.FEX - q(Fraction(4, 29)))
                e.pon('FEY', q(Fraction(108, 841)))
                self._mul()
            e.pon('FEX', getattr(e, d))
            e.si(self._menor(e.FEX, q(Fraction(6, 29))), recta, cubo)
            e.pon('FEY', UNO)
            e.si(ex(j) < self._num('WhitePoint'),
                 lambda j=j: e.pon('FEY', self._val('WhitePoint', j)))
            self._mul()
            e.pon(d, e.FEX)
        self._xyz()

    # Bradford, y XYZ (D65) a sRGB lineal
    _BRAD = ((.8951, .2664, -.1614), (-.7502, 1.7135, .0367),
             (.0389, -.0685, 1.0296))
    _D65 = (.95047, 1.0, 1.08883)
    _SRGB = ((3.2404542, -1.5371385, -.4985314),
             (-.9692660, 1.8760108, .0415560),
             (.0556434, -.2040259, 1.0572252))

    def _matriz(self, m, src, dst):
        """dst = m * src; dst no puede ser src"""
        e = self.e
        for fila, d in zip(m, dst):
            e.pon('FEA', 0)
            for k, s in zip(fila, src):
                e.pon('FEX', s if not isinstance(s, str) else getattr(e, s))
                e.pon('FEY', q(k))
                self._mul()
                e.pon('FEA', e.FEA + e.FEX)
            e.pon(d, e.FEA)

    def _xyz(self):
        """FKX, FKY, FKZ sobre /WhitePoint -> FKR, FKG, FKB"""
        e = self.e
        B = [[Fraction(str(v)) for v in f] for f in self._BRAD]
        # inversa de B por la matriz de sRGB, en una sola
        def inversa(m):
            d = sum(m[0][i] * (m[1][(i + 1) % 3] * m[2][(i + 2) % 3]
                               - m[1][(i + 2) % 3] * m[2][(i + 1) % 3])
                    for i in range(3))
            return [[(m[(j + 1) % 3][(i + 1) % 3] * m[(j + 2) % 3][(i + 2) % 3]
                      - m[(j + 1) % 3][(i + 2) % 3] * m[(j + 2) % 3][(i + 1) % 3])
                     / d for j in range(3)] for i in range(3)]
        S = [[Fraction(str(v)) for v in f] for f in self._SRGB]
        I = inversa(B)
        fin = [[sum(S[i][k] * I[k][j] for k in range(3)) for j in range(3)]
               for i in range(3)]
        cono = [sum(B[i][k] * Fraction(str(self._D65[k])) for k in range(3))
                for i in range(3)]
        # sin blanco, el de sRGB
        for i, d in enumerate(('FKU', 'FKV', 'FKW')):
            e.pon(d, q(Fraction(str(self._D65[i]))))
            e.si(ex(i) < self._num('WhitePoint'),
                 lambda i=i, d=d: e.pon(d, self._val('WhitePoint', i)))
        self._matriz(B, ('FKU', 'FKV', 'FKW'), ('FKA', 'FKC', 'FKD'))
        self._matriz(B, ('FKX', 'FKY', 'FKZ'), ('FKU', 'FKV', 'FKW'))
        for d, w, k in zip(('FKU', 'FKV', 'FKW'), ('FKA', 'FKC', 'FKD'), cono):
            e.pon('FEX', getattr(e, d))
            e.pon('FEY', getattr(e, w))
            self._div()
            e.pon('FEY', q(k))
            self._mul()
            e.pon(d, e.FEX)
        self._matriz(fin, ('FKU', 'FKV', 'FKW'), ('FKX', 'FKY', 'FKZ'))
        for s, d in zip(('FKX', 'FKY', 'FKZ'), ('FKR', 'FKG', 'FKB')):
            e.pon('FEX', getattr(e, s))
            self._curva(d)

    def _curva(self, d):
        """d = FEX lineal en sRGB, 0..255"""
        e = self.e
        self._acota('FEX', 0, UNO)

        def alto():
            e.pon('FEY', q(Fraction(10, 24)))
            self._potencia()
            e.pon('FEX', e.FEX * 1055 // 1000 - q(Fraction(55, 1000)))
        e.si(e.FEX < q(Fraction('0.0031308')),
             lambda: e.pon('FEX', e.FEX * 1292 // 100), alto)
        self._a_byte(d, e.FEX)
