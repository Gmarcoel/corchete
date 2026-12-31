"""Repetir en fino las páginas donde el suavizado no basta.

El pintor calcula lo que cada figura tapa de un píxel y mezcla con eso.  Va bien
con pocos bordes; si por cada píxel pasan muchos, el error se acumula: dos figuras
pegadas dejan ver el fondo y las que se solapan cuentan dos veces.  Así que se
cuentan los bordes, y si pasan de unos cuantos por píxel la página se dibuja otra
vez FINOS veces más grande, a baldosas, y cada píxel sale de la media de los suyos.

  fino_mira     FINO = 1 si hace falta; deja la primera baldosa en FNK
  fino_suma     añade la baldosa dibujada; FNK = la siguiente, o 0
  fino_saca     los píxeles
  fino_suelta   en vez de fino_mira, si solo se pide una baldosa: FNF y FNC
                (la suya en píxeles finos), FNP y FNH (la página) y FNZ
"""
from puro import ex, igual

BALDOSA = 1024
DE_FINO = ['FINO', 'FNZ', 'FNW', 'FNH', 'FNA', 'FNB', 'FNC', 'FNF', 'FNK', 'FNO',
           'FNS', 'FNN', 'FNQ', 'FNX', 'FNP', 'BORDES', 'CRUCES']
BORDES = 1              # mezclas de borde por píxel
CRUCES = 6              # filas cruzadas por las aristas, por píxel
ALGUNO = 8              # pero sin una mezcla cada tantos píxeles no hay error que quitar
MUCHOS = 10 ** 6


class Fino:
    def _zona_fino(self, max_px):
        """La suma va en el último plano de recorte: ver `inicia_pagina`"""
        self.fino_px = max_px
        self.FN = self.CL + self.celdas_recorte - max_px

    def fino_cuenta(self):
        e = self.e
        e.pon('BORDES', 0)
        e.pon('CRUCES', 0)

    def fino_franja(self):
        """Filas de esta baldosa que caen en las pedidas, FNA..FNB"""
        e = self.e
        e.pon('FNO', e.FNF * BALDOSA)
        e.si(e.FNA < e.FNO, lambda: e.pon('FRY0', 0),
             lambda: e.pon('FRY0', e.FNA - e.FNO))
        e.si(e.FNB < e.FNO, lambda: e.pon('FRY1', 0),
             lambda: e.pon('FRY1', e.FNB - e.FNO))
        self._min('FRY1', e.FRY1, e.H)

    def fino_mira(self):
        e = self.e
        self.vuelca()
        # lo que se ha dibujado de verdad: la página o la franja
        self._min('FNB', e.FRY1, e.H)
        e.pon('FNA', e.FRY0)
        e.pon('FNQ', (e.FNB - e.FNA) * e.W)
        e.pon('FINO', (0 < ex(BORDES) * e.FNQ) * (
            (e.FNQ * BORDES < e.BORDES)
            + (e.FNQ * CRUCES < e.CRUCES) * (e.FNQ < e.BORDES * ALGUNO)))

        def empieza():
            e.pon('FINO', 1)
            e.pon('FNZ', 4)
            e.si(e.FNQ * MUCHOS < e.CRUCES, lambda: e.pon('FNZ', 2))
            e.pon('FNW', e.W)
            e.pon('FNP', e.W)
            e.pon('FNX', 0)
            e.pon('FNH', e.H)
            self._fino_a_cero()
            e.pon('FNA', e.FNA * e.FNZ)
            e.pon('FNB', e.FNB * e.FNZ)
            e.pon('FNC', 0)
            e.pon('FNF', e.FNA // BALDOSA)
            e.pon('FNK', e.FNF * 8 + 1)
        e.si(e.FINO, empieza)

    def _fino_a_cero(self):
        """Las FNQ sumas"""
        e = self.e
        e.pon('I', e.FNQ)
        e.mientras(e.I, lambda: (e.pon('I', e.I - 1),
                                 e.escribe(e.I + self.FN, 0)))

    def fino_suelta(self):
        """W y H ya son los de la baldosa, y ella hace de página"""
        e = self.e
        e.pon('FINO', 1)
        for n in ('FNP', 'FNH'):
            e.pon(n, getattr(e, n) // e.FNZ)
        e.pon('FNX', e.FNC // e.FNZ)
        e.pon('FNW', e.W // e.FNZ)
        e.pon('FNA', e.FNF)
        e.pon('FNB', e.FNF + e.H)
        e.pon('FNF', e.FNF // BALDOSA)
        e.pon('FNC', 0)
        e.pon('FNQ', e.FNW * (e.H // e.FNZ))
        self._fino_a_cero()

    def fino_suma(self):
        e = self.e
        self.vuelca()
        self._abre_ya()

        def filas(z):
            e.pon('Y', e.FRY0)

            def fila():
                e.pon('I', e.Y * e.W + self.LZ)
                e.pon('FNS', ((e.FNO + e.Y) // z - e.FNA // z) * e.FNW
                      + e.FNC * (BALDOSA // z) + self.FN)
                e.pon('FNN', e.W // z)

                def grupo():
                    for k in range(z):
                        e.pon('PIX', e.lee(e.I + k))
                        v = (e.PIX // 65536 % 256 * (1 << 32)
                             + e.PIX // 256 % 256 * 65536 + e.PIX % 256)
                        e.pon('FNQ', v if not k else e.FNQ + v)
                    e.escribe(e.FNS, e.lee(e.FNS) + e.FNQ)
                    e.pon('I', e.I + z)
                    e.pon('FNS', e.FNS + 1)
                    e.pon('FNN', e.FNN - 1)
                e.mientras(e.FNN, grupo)
                e.pon('Y', e.Y + 1)
            e.mientras(e.Y < e.FRY1, fila)
        e.si(igual(e.FNZ, 4), lambda: filas(4), lambda: filas(2))
        # la siguiente
        e.pon('FNC', e.FNC + 1)
        e.si(e.FNW * e.FNZ <= e.FNC * BALDOSA, lambda: (
            e.pon('FNC', 0), e.pon('FNF', e.FNF + 1)))
        e.pon('FNK', e.FNF * 8 + e.FNC + 1)
        e.si(e.FNB <= e.FNF * BALDOSA, lambda: (
            e.pon('FNK', 0),
            e.pon('FNA', e.FNA // e.FNZ), e.pon('FNB', e.FNB // e.FNZ)))

    def fino_saca(self):
        e = self.e
        e.pon('FINO', 0)
        e.pon('FNN', (e.FNB - e.FNA) * e.FNW)
        e.pon('I', 0)

        def saca(z):
            def pixel():
                e.pon('FNQ', e.lee(e.I + self.FN) + (z * z // 2) * (
                    1 + 65536 + (1 << 32)))
                for k in (1, 65536, 1 << 32):
                    e.saca((e.FNQ if k == 1 else e.FNQ // k) % 65536 // (z * z))
                e.pon('I', e.I + 1)
            e.mientras(e.I < e.FNN, pixel)
        e.si(igual(e.FNZ, 4), lambda: saca(4), lambda: saca(2))

    def fino_alto(self):
        self.e.pon('FNN', self.e.FNB - self.e.FNA)
