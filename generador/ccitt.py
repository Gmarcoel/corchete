"""CCITTFaxDecode (faxes, T.4 y T.6), sobre el emisor del pintor.

De una fila no se guardan los píxeles, sino dónde cambia el color, que es como
la describen las normas.  La lista empieza en blanco: los cambios pares son a
negro y los impares a blanco.  Dos cambios en el mismo sitio no son ninguno, así
que se quitan los dos.  Al final van tres topes con el ancho.

De la fila de arriba solo hace falta b1: el primer cambio a la derecha de a0 que
sea hacia el color contrario al que se lleva, es decir, el primero de su paridad.

Los bits pendientes son un número, FXAC, con el siguiente arriba del todo.
"""
from puro import ex, igual

# Tablas de las normas: los bits tal como llegan y lo que mide el tramo.
CODIGOS_1D_BLANCO = {
    # terminación 0..63
    '00110101': 0, '000111': 1, '0111': 2, '1000': 3,
    '1011': 4, '1100': 5, '1110': 6, '1111': 7,
    '10011': 8, '10100': 9, '00111': 10, '01000': 11,
    '001000': 12, '000011': 13, '110100': 14, '110101': 15,
    '101010': 16, '101011': 17, '0100111': 18, '0001100': 19,
    '0001000': 20, '0010111': 21, '0000011': 22, '0000100': 23,
    '0101000': 24, '0101011': 25, '0010011': 26, '0100100': 27,
    '0011000': 28, '00000010': 29, '00000011': 30, '00011010': 31,
    '00011011': 32, '00010010': 33, '00010011': 34, '00010100': 35,
    '00010101': 36, '00010110': 37, '00010111': 38, '00101000': 39,
    '00101001': 40, '00101010': 41, '00101011': 42, '00101100': 43,
    '00101101': 44, '00000100': 45, '00000101': 46, '00001010': 47,
    '00001011': 48, '01010010': 49, '01010011': 50, '01010100': 51,
    '01010101': 52, '00100100': 53, '00100101': 54, '01011000': 55,
    '01011001': 56, '01011010': 57, '01011011': 58, '01001010': 59,
    '01001011': 60, '00110010': 61, '00110011': 62, '00110100': 63,
    # make-up 64..1728 (múltiplos de 64)
    '11011': 64, '10010': 128, '010111': 192, '0110111': 256,
    '00110110': 320, '00110111': 384, '01100100': 448,
    '01100101': 512, '01101000': 576, '01100111': 640,
    '011001100': 704, '011001101': 768, '011010010': 832,
    '011010011': 896, '011010100': 960, '011010101': 1024,
    '011010110': 1088, '011010111': 1152, '011011000': 1216,
    '011011001': 1280, '011011010': 1344, '011011011': 1408,
    '010011000': 1472, '010011001': 1536, '010011010': 1600,
    '011000': 1664, '010011011': 1728,
    # make-up extendido 1792..2560
    '00000001000': 1792, '00000001100': 1856, '00000001101': 1920,
    '000000010010': 1984, '000000010011': 2048, '000000010100': 2112,
    '000000010101': 2176, '000000010110': 2240, '000000010111': 2304,
    '000000011100': 2368, '000000011101': 2432, '000000011110': 2496,
    '000000011111': 2560,
}

CODIGOS_1D_NEGRO = {
    # terminación 0..63
    '0000110111': 0, '010': 1, '11': 2, '10': 3,
    '011': 4, '0011': 5, '0010': 6, '00011': 7,
    '000101': 8, '000100': 9, '0000100': 10, '0000101': 11,
    '0000111': 12, '00000100': 13, '00000111': 14, '000011000': 15,
    '0000010111': 16, '0000011000': 17, '0000001000': 18,
    '00001100111': 19, '00001101000': 20, '00001101100': 21,
    '00000110111': 22, '00000101000': 23, '00000010111': 24,
    '00000011000': 25, '000011001010': 26, '000011001011': 27,
    '000011001100': 28, '000011001101': 29, '000001101000': 30,
    '000001101001': 31, '000001101010': 32, '000001101011': 33,
    '000011010010': 34, '000011010011': 35, '000011010100': 36,
    '000011010101': 37, '000011010110': 38, '000011010111': 39,
    '000001101100': 40, '000001101101': 41, '000011011010': 42,
    '000011011011': 43, '000001010100': 44, '000001010101': 45,
    '000001010110': 46, '000001010111': 47, '000001100100': 48,
    '000001100101': 49, '000001010010': 50, '000001010011': 51,
    '000000100100': 52, '000000110111': 53, '000000111000': 54,
    '000000100111': 55, '000000101000': 56, '000001011000': 57,
    '000001011001': 58, '000000101011': 59, '000000101100': 60,
    '000001011010': 61, '000001100110': 62, '000001100111': 63,
    # make-up 64..1728
    '0000001111': 64, '000011001000': 128, '000011001001': 192,
    '000001011011': 256, '000000110011': 320, '000000110100': 384,
    '000000110101': 448, '0000001101100': 512,
    '0000001101101': 576, '0000001001010': 640,
    '0000001001011': 704, '0000001001100': 768,
    '0000001001101': 832, '0000001110010': 896,
    '0000001110011': 960, '0000001110100': 1024,
    '0000001110101': 1088, '0000001110110': 1152,
    '0000001110111': 1216, '0000001010010': 1280,
    '0000001010011': 1344, '0000001010100': 1408,
    '0000001010101': 1472, '0000001011010': 1536,
    '0000001011011': 1600, '0000001100100': 1664,
    '0000001100101': 1728,
    # make-up extendido 1792..2560 (mismos códigos que el blanco)
    '00000001000': 1792, '00000001100': 1856, '00000001101': 1920,
    '000000010010': 1984, '000000010011': 2048, '000000010100': 2112,
    '000000010101': 2176, '000000010110': 2240, '000000010111': 2304,
    '000000011100': 2368, '000000011101': 2432, '000000011110': 2496,
    '000000011111': 2560,
}


# Modos de T.6: 1..7 vertical (4 = V0), 8 paso, 9 horizontal
MODOS = {'1': 4, '011': 5, '010': 3, '000011': 6, '000010': 2, '0000011': 7,
         '0000010': 1, '0001': 8, '001': 9}
PASO = 8

MAX_COLUMNAS = 65_536
VENTANA = 1 << 15               # octetos que da `fx_sirve` cada vez
JUNTOS = 8                      # octetos por celda de lo que sale
BITS = 13                       # el código más largo
TABLA = 1 << BITS

CELDAS = ['FX' + n for n in (
    # lo que pone quien llama: entrada, octetos, ancho, filas, K = 0, K > 0,
    # /BlackIs1, /EncodedByteAlign, /EndOfLine y dónde dejarlo
    'IN', 'LE', 'CO', 'FI', 'K0', 'KP', 'NG', 'AL', 'EL', 'SA',
    'MA',                       # lo que llevan de más los octetos de entrada
    'OT',                       # octetos que han salido, de filas enteras
    'AC', 'AV', 'FN', 'P', 'E', 'I', 'J', 'N', 'T', 'VA', 'UD', 'LA', 'LB',
    'A', 'ST', 'BT', 'NE', 'IB', 'X', 'M', 'R', 'K', 'WR', 'OB', 'NB', 'PK')]
CELDAS += ['FXRELLENO'] * (len(CELDAS) % 2)


class Fax:
    TAM = 3 * TABLA + 256 + 64 + 2 * (MAX_COLUMNAS + 8)

    def __init__(self, e, base, pdf, salida, ventana):
        """`base`, `pdf`, `salida` y `ventana` son índices de la arena."""
        self.e, self.pdf, self.salida = e, pdf, salida
        self.ventana = ventana
        for nombre, n in (('MOD', TABLA), ('BLA', TABLA), ('NEG', TABLA),
                          ('COD', 256), ('POT', 64),
                          ('L1', MAX_COLUMNAS + 8), ('L2', MAX_COLUMNAS + 8)):
            setattr(self, nombre, base)
            base += n
        self.FIN = base

    def _tablas(self):
        """Tres tablas por los 13 bits siguientes: largo + 16 (valor + 1), o 0"""
        e = self.e
        e.pon('FXI', 0)
        e.pon('FXP', 1)
        e.mientras(e.FXI < 57, lambda: (
            e.escribe(e.FXI + self.POT, e.FXP), e.pon('FXP', e.FXP * 2),
            e.pon('FXI', e.FXI + 1)))
        e.pon('FXI', 0)
        e.mientras(e.FXI < 3 * TABLA, lambda: (
            e.escribe(e.FXI + self.MOD, 0), e.pon('FXI', e.FXI + 1)))
        todos = [(((k * TABLA + (int(c, 2) << (BITS - len(c)))) << 16)
                  + len(c) + 16 * (v + 1))
                 for k, t in enumerate((MODOS, CODIGOS_1D_BLANCO,
                                        CODIGOS_1D_NEGRO))
                 for c, v in t.items()]
        assert len(todos) <= 256
        for i, v in enumerate(todos):
            e.escribe(self.COD + i, v)
        e.pon('FXI', 0)

        def uno():
            e.pon('FXE', e.lee(e.FXI + self.COD))
            e.pon('FXJ', e.FXE // 65536)
            e.pon('FXE', e.FXE % 65536)
            e.pon('FXN', e.lee(BITS - e.FXE % 16 + self.POT))
            e.mientras(e.FXN, lambda: (
                e.escribe(e.FXJ + self.MOD, e.FXE), e.pon('FXJ', e.FXJ + 1),
                e.pon('FXN', e.FXN - 1)))
            e.pon('FXI', e.FXI + 1)
        e.mientras(e.FXI < len(todos), uno)

    # --- bits ---
    def _llena(self):
        """Al menos 49 bits; pasado el final son ceros, y FXFN los cuenta"""
        e = self.e

        def octeto():
            e.pon('FXAC', e.FXAC * 256)
            e.si(e.FXLE, lambda: (
                e.pon('FXAC', e.FXAC + e.lee(e.FXIN + self.pdf) - e.FXMA),
                e.pon('FXIN', e.FXIN + 1), e.pon('FXLE', e.FXLE - 1)),
                lambda: e.pon('FXFN', e.FXFN + 8))
            e.pon('FXAV', e.FXAV + 8)
        e.mientras(e.FXAV < 49, octeto)

    def _gasta(self, n):
        """n es expresión y no lleva FXAV; si no había tantos, se acabó"""
        e = self.e
        e.pon('FXAV', e.FXAV - n)
        e.pon('FXAC', e.FXAC % e.lee(e.FXAV + self.POT))
        e.si(e.FXAV < e.FXFN, lambda: e.pon('FXVA', 0))

    def _mira(self, n):
        """los n (constante) bits siguientes"""
        e = self.e
        return e.FXAC // e.lee(e.FXAV - n + self.POT)

    def _codigo(self, tabla):
        """FXM = valor + 1 del código que sigue; sin él, FXM = 0 y se acabó"""
        e = self.e
        self._llena()
        e.pon('FXE', e.lee(self._mira(BITS) + tabla))
        e.pon('FXM', e.FXE // 16)
        e.pon('FXE', e.FXE % 16)
        e.si(e.FXE, lambda: self._gasta(e.FXE), lambda: e.pon('FXVA', 0))

    # --- principio de fila ---
    def _alinea(self):
        e = self.e
        e.pon('FXT', e.FXAV % 8)
        self._gasta(e.FXT)

    def _empieza_fila(self):
        """FXUD = 1 si la fila va suelta y 0 si va según la de arriba"""
        e = self.e

        def etiqueta():
            self._llena()
            e.pon('FXUD', self._mira(1))
            self._gasta(ex(1))

        def fin_de_linea():
            """Once ceros o más y un uno.  Dos seguidos son el final"""
            def cero():
                self._gasta(ex(1))
                self._llena()
            e.mientras(igual(self._mira(1), 0) * e.FXVA, cero)
            self._gasta(ex(1))
            e.pon('FXN', e.FXN + 1)
            e.si(e.FXKP, etiqueta)
            e.si(ex(1) < e.FXN, lambda: e.pon('FXVA', 0))
            self._llena()

        def grupo3():
            e.pon('FXUD', 1)
            e.pon('FXN', 0)
            e.si(e.FXAL * (1 - e.FXEL), self._alinea)
            self._llena()
            e.mientras(igual(self._mira(11), 0) * e.FXVA, fin_de_linea)

            def sin_marca():
                e.si(e.FXAL, self._alinea)
                e.si(e.FXKP, etiqueta)
            e.si(e.FXN < 1, sin_marca)

        def grupo4():
            e.pon('FXUD', 0)
            e.si(e.FXAL, self._alinea)
        e.si(e.FXK0 + e.FXKP, grupo3, grupo4)

    # --- la fila ---
    def _pinta(self):
        """Lleva a0 (FXA) hasta FXX con el color que toca"""
        e = self.e
        e.si(e.FXCO < e.FXX, lambda: e.pon('FXX', e.FXCO))
        e.pon('FXR', e.FXX - e.FXA)

        def trozo():
            e.pon('FXK', 8 - e.FXNB)
            e.si(e.FXR < e.FXK, lambda: e.pon('FXK', e.FXR))
            e.pon('FXP', e.lee(e.FXK + self.POT))
            e.pon('FXOB', e.FXOB * e.FXP + e.FXBT * (e.FXP - 1))
            e.pon('FXNB', e.FXNB + e.FXK)
            e.pon('FXR', e.FXR - e.FXK)
            e.si(igual(e.FXNB, 8), self._octeto)
        e.mientras(e.FXR, trozo)
        e.pon('FXA', e.FXX)
        e.pon('FXST', 0)

    def _octeto(self):
        e = self.e
        e.pon('FXPK', e.FXPK * 256 + e.FXOB)
        e.pon('FXWR', e.FXWR + 1)
        e.si(igual(e.FXWR % JUNTOS, 0), lambda: e.escribe(
            e.FXWR // JUNTOS + (self.salida - 1), e.FXPK))
        e.pon('FXOB', 0)
        e.pon('FXNB', 0)

    def _cambia(self):
        """Pinta hasta FXX y cambia de color ahí"""
        e = self.e
        self._pinta()
        e.pon('FXBT', 1 - e.FXBT)
        e.pon('FXNE', 1 - e.FXNE)
        e.pon('FXT', 0)
        e.si(e.FXN, lambda: e.pon(
            'FXT', igual(e.lee(e.FXLA + e.FXN - 1), e.FXA)))
        e.si(e.FXT, lambda: e.pon('FXN', e.FXN - 1),
             lambda: e.si(e.FXA < e.FXCO, lambda: (
                 e.escribe(e.FXLA + e.FXN, e.FXA),
                 e.pon('FXN', e.FXN + 1))))

    def _tramo(self):
        """Un tramo del color que toca, con sus códigos de 64 en 64"""
        e = self.e
        e.pon('FXX', e.FXA)
        e.pon('FXJ', 1)

        def codigo():
            e.si(e.FXNE, lambda: self._codigo(self.NEG),
                 lambda: self._codigo(self.BLA))
            e.pon('FXJ', (ex(64) < e.FXM) * e.FXVA)
            e.si(e.FXM, lambda: e.pon('FXX', e.FXX + e.FXM - 1))
        e.mientras(e.FXJ, codigo)
        self._cambia()

    def _modo(self):
        """Un modo de T.6"""
        e = self.e

        def b1():
            # antes del primer píxel, a0 está a su izquierda: vale un cambio en 0
            e.mientras((e.lee(e.FXLB + e.FXIB) + e.FXST <= e.FXA)
                       * (e.lee(e.FXLB + e.FXIB) < e.FXCO),
                       lambda: e.pon('FXIB', e.FXIB + 2))

        def vertical():
            e.pon('FXX', e.lee(e.FXLB + e.FXIB) + e.FXM)
            # a1 no puede quedar a la izquierda de a0
            e.si(e.FXX < e.FXA + 4, lambda: (
                e.pon('FXVA', 0), e.pon('FXX', e.FXA + 4)))
            e.pon('FXX', e.FXX - 4)
            self._cambia()
            # la otra paridad: el de antes puede servir, el anterior a ese ya no
            e.si(e.FXIB, lambda: e.pon('FXIB', e.FXIB - 1),
                 lambda: e.pon('FXIB', 1))

        def paso():
            e.pon('FXX', e.lee(e.FXLB + e.FXIB + 1))
            self._pinta()

        def con_b1():
            b1()
            e.si(e.FXM < PASO, vertical, paso)
        self._codigo(self.MOD)
        e.pon('FXM', e.FXM - e.FXVA)
        e.si(e.FXVA, lambda: e.si(
            e.FXM < PASO + 1, con_b1, lambda: (self._tramo(), self._tramo())))

    def _topes(self, lista):
        for k in range(3):
            self.e.escribe(lista + k, self.e.FXCO)

    def _fila(self):
        e = self.e
        self._empieza_fila()
        for n, v in (('A', 0), ('ST', 1), ('NE', 0), ('N', 0), ('IB', 0),
                     ('OB', 0), ('NB', 0), ('BT', 1 - e.FXNG),
                     ('WR', e.FXSA + e.FXOT)):
            e.pon('FX' + n, v)
        e.mientras((e.FXA < e.FXCO) * e.FXVA,
                   lambda: e.si(e.FXUD, self._tramo, self._modo))

        def entera():
            e.si(e.FXNB, lambda: (
                e.pon('FXOB', e.FXOB * e.lee(8 - e.FXNB + self.POT)),
                self._octeto()))
            e.pon('FXOT', e.FXWR - e.FXSA)
            self._topes(e.FXLA + e.FXN)
            e.pon('FXT', e.FXLA)
            e.pon('FXLA', e.FXLB)
            e.pon('FXLB', e.FXT)
            e.pon('FXFI', e.FXFI - 1)
        e.si(e.FXVA, entera)

    def corre(self):
        """Hasta FXFI filas de FXCO píxeles, a un bit y cada una en octetos
        enteros, de ocho en ocho por celda.  Con datos cortados o rotos quedan
        las filas de antes."""
        e = self.e
        self._tablas()
        for n in ('AC', 'AV', 'FN', 'OT', 'WR', 'PK'):
            e.pon('FX' + n, 0)
        e.pon('FXLA', self.L1)
        e.pon('FXLB', self.L2)
        self._topes(e.FXLB)
        e.pon('FXVA', ex(0) < e.FXCO)
        e.mientras((ex(0) < e.FXFI) * e.FXVA, self._fila)
        # la celda a medias
        e.pon('FXOB', 0)
        e.mientras(e.FXWR % JUNTOS, self._octeto)

    def fx_sirve(self):
        """Octetos desde el IMFPOS (0 el primero), con +1, en la ventana
        (IMWPOS, IMWLEN)"""
        e = self.e
        e.pon('IMWPOS', self.ventana)
        e.pon('IMWLEN', 0)
        e.pon('FXI', e.IMFPOS // JUNTOS + self.salida)

        def celda():
            e.pon('FXPK', e.lee(e.FXI))
            e.pon('FXI', e.FXI + 1)
            for k in range(JUNTOS):
                e.escribe(e.IMWLEN + (self.ventana + k), e.FXPK
                          // (1 << 8 * (JUNTOS - 1 - k)) % 256 + 1)
            e.pon('IMWLEN', e.IMWLEN + JUNTOS)
        e.mientras((e.IMWLEN < VENTANA)
                   * (e.IMFPOS + e.IMWLEN < e.IMFFIN), celda)
