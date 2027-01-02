"""Figuras de menos de un cuarto de píxel.

Lo que tapa cada una no llega a un nivel de color, o se queda en unos pocos, y
redondearla por su cuenta pierde casi toda la tinta: miles de ellas pegadas han de
dejar un macizo.  Las seguidas del mismo color no van al lienzo: se suma lo que
tapan de cada píxel, con 33 bits, y se componen de una vez cuando toca pintar otra
cosa o alguien va a mirar (`vuelca`).

Una figura se reparte entre los píxeles que pisa su caja.  El recorte ya va
descontado en lo que se suma.
"""
from puro import ex, igual

LLENO = 1 << 33         # un píxel: el doble del área, en 1/65536 de píxel
MOTA = 64               # lado mayor, en 1/256 px de la página
CUANTOS = 1 << 16       # píxeles con algo pendiente
HOJA = 1 << 32          # lo que se ve del papel: ver pintor.py
CELDAS = ['PV' + n for n in (
    'N',                        # píxeles con algo pendiente
    'C', 'R', 'G', 'B', 'AL',   # y de qué color y opacidad
    'LA',                       # área exacta de la letra en curso: ver letras.py
    'SI',                       # sale: se ha sumado
    'X0', 'X1', 'Y0', 'Y1', 'A',        # la figura: caja y área
    'L', 'P', 'M', 'PX', 'PY', 'A1', 'AB', 'AC', 'U', 'V', 'T', 'K', 'I',
    'D', 'E', 'SA', 'ST', 'SK', 'SU', 'H')]


class Polvo:
    def _zona_polvo(self, max_px):
        self.PVS = self.FIN             # lo que lleva cada píxel
        self.PVI = self.PVS + max_px    # cuáles llevan algo
        self.FIN = self.PVI + CUANTOS + 8

    def _mota(self):
        """PVL = lo que puede medir; en fino, lo mismo de la página"""
        e = self.e
        e.pon('PVL', MOTA)
        e.si(e.FINO, lambda: e.pon('PVL', e.FNZ * MOTA))

    def _polvo_camino(self):
        """PVSI = el relleno del camino, con CR CG CB y ALFA, era una mota"""
        e, B = self.e, self.B
        e.pon('PVSI', 0)
        self._mota()
        e.pon('Q', e.ORI)
        for d, k in (('PVX0', 0), ('PVY0', 1)):
            e.pon(d, e.lee(e.Q + k))
            e.pon(d[:3] + '1', getattr(e, d))
        e.pon('PVU', e.PVX0 - 4096)     # cerca, para que nada baje de cero
        e.pon('PVV', e.PVY0 - 4096)
        e.pon('PVP', 0)
        e.pon('PVM', 0)
        e.pon('PVK', e.NS)

        def tramo():
            for k, n in enumerate(('X0', 'Y0', 'X1', 'Y1')):
                e.pon(n, e.lee(e.Q + k))
            for c in 'XY':
                v = getattr(e, c + '1')
                self._min('PV%s0' % c, getattr(e, 'PV%s0' % c), v)
                self._max('PV%s1' % c, getattr(e, 'PV%s1' % c), v)
            e.pon('PVK', e.PVK - 1)
            e.pon('Q', e.Q + 5)

            def area():
                e.pon('PVP', e.PVP + (e.X0 - e.PVU) * (e.Y1 - e.PVV))
                e.pon('PVM', e.PVM + (e.X1 - e.PVU) * (e.Y0 - e.PVV))
            e.si((e.PVX1 <= e.PVX0 + e.PVL) * (e.PVY1 <= e.PVY0 + e.PVL), area,
                 lambda: (e.pon('PVK', 0), e.pon('PVL', 0)))
        e.mientras(e.PVK, tramo)

        def mota():
            e.si(e.PVP < e.PVM, lambda: e.pon('PVA', e.PVM - e.PVP),
                 lambda: e.pon('PVA', e.PVP - e.PVM))
            e.pon('PVA', e.PVA * 65536)
            e.si(e.PVLA, lambda: e.pon('PVA', e.PVLA))
            self._polvo_echa()
        e.si((0 < e.PVL) * (ex(B) <= e.PVX0) * (ex(B) <= e.PVY0), mota)

    def _polvo_echa(self):
        """Suma PVA, repartida por la caja PVX0..PVY1; PVSI = 1 si había algo"""
        e, B = self.e, self.B

        def echa():
            e.pon('PVSI', 1)
            self._abre_ya()
            self._ver_nuevo()
            e.pon('PVT', ((e.ALFA * 256 + e.CB) * 256 + e.CG) * 256 + e.CR)
            e.si((0 < e.PVN) * (1 - igual(e.PVT, e.PVC)) + (ex(CUANTOS) < e.PVN), self.vuelca)
            e.pon('PVC', e.PVT)
            for d, c in (('PVR', e.CR), ('PVG', e.CG), ('PVB', e.CB),
                         ('PVAL', e.ALFA)):
                e.pon(d, c)
            # PVT = lo que se pasa al píxel siguiente, de PVU
            for c, p in (('X', 'PVPX'), ('Y', 'PVPY')):
                a, z = getattr(e, 'PV%s0' % c), getattr(e, 'PV%s1' % c)
                e.pon(p, (a - B) // 256)
                e.pon('PVV' if c == 'Y' else 'PVU', 0)
                e.si(getattr(e, p) * 256 + (B + 256) < z, lambda: e.pon(
                    'PVV' if c == 'Y' else 'PVU',
                    (z - B - 256 - getattr(e, p) * 256) * 65536 // (z - a)))
            e.pon('PVAB', e.PVA // 65536 * e.PVV + e.PVA % 65536 * e.PVV // 65536)
            e.pon('PVA', e.PVA - e.PVAB)
            e.pon('PVK', 2)

            def fila():
                e.pon('PVAC', e.PVA // 65536 * e.PVU + e.PVA % 65536 * e.PVU // 65536)
                e.pon('PVA', e.PVA - e.PVAC)
                self._polvo_pixel('PVA', 0)
                e.si(e.PVAC, lambda: self._polvo_pixel('PVAC', 1))
                e.pon('PVA', e.PVAB)
                e.pon('PVPY', e.PVPY + 1)
                e.pon('PVK', (e.PVK - 1) * (0 < e.PVAB))
            e.mientras(e.PVK, fila)
        e.si(e.PVA, echa)

    def _polvo_pixel(self, a, dx):
        """Lo que dice la celda `a`, al píxel PVPX + dx, PVPY"""
        e = self.e

        def dentro():
            e.pon('PVI', e.PVPY * e.W + e.PVPX + dx)
            e.si(e.CLN, lambda: e.pon(a, getattr(e, a) * e.lee(
                (e.CLN - 1) * e.NPX + self.CL + e.PVI) // 255))

            def suma():
                e.pon('PVT', e.lee(e.PVI + self.PVS))
                e.si(igual(e.PVT, 0), lambda: (
                    e.escribe(e.PVN + self.PVI, e.PVI), e.pon('PVN', e.PVN + 1)))
                e.escribe(e.PVI + self.PVS, e.PVT + getattr(e, a))
            e.si(getattr(e, a), suma)
        x = e.PVPX + dx
        e.si((e.CX0 <= x) * (x < e.CX1) * (e.CY0 <= e.PVPY) * (e.PVPY < e.CY1)
             * (x < e.W) * (e.PVPY < e.H), dentro)

    def _polvo_sopla(self):
        """Lo pendiente, al lienzo"""
        e = self.e

        def pixel():
            e.pon('PVN', e.PVN - 1)
            e.pon('PVI', e.lee(e.PVN + self.PVI))
            e.pon('PVD', e.lee(e.PVI + self.PVS))
            e.escribe(e.PVI + self.PVS, 0)
            e.pon('PVI', e.PVI + self.LZ)

            def capa():
                # si pasa de un píxel lleno, van unas encima de otras
                self._min('PVE', e.PVD, ex(LLENO))
                e.pon('PVD', (e.PVD - e.PVE) * (e.PVAL < 255))
                e.pon('PVE', (e.PVE * e.PVAL + LLENO // 2) // LLENO)
                e.si(e.PVE, mezcla)
            e.mientras(e.PVD, capa)

        def mezcla():
            """Como `compone`, sin modo, recorte ni máscara"""
            e.pon('BORDES', e.BORDES + (e.PVE < 255))
            e.pon('PVSA', e.lee(e.PVI))
            # lo que hay pesa 255 * 255, o su opacidad si es de una capa
            e.pon('PVST', 255 * (255 - e.PVE))
            e.pon('PVH', e.PVSA // HOJA)
            e.si(e.PVH, lambda: (
                e.pon('PVSA', e.PVSA % HOJA),
                e.pon('PVH', (e.PVH * (255 - e.PVE) + 127) // 255 * HOJA)))
            e.si(ex(0xFFFFFF) < e.PVSA, lambda: e.pon(
                'PVST', (255 - e.PVSA // (1 << 24)) * (255 - e.PVE)))
            e.pon('PVSK', e.PVE * 255 + e.PVST)
            e.pon('PVSU', (255 - (e.PVSK + 127) // 255) * (1 << 24))
            for k, c in ((0, e.PVR), (8, e.PVG), (16, e.PVB)):
                e.pon('PVSU', e.PVSU + (
                    c * 255 * e.PVE + e.PVSA // (1 << k) % 256 * e.PVST
                    + e.PVSK // 2) // e.PVSK * (1 << k))
            e.escribe(e.PVI, e.PVSU + e.PVH)
        e.mientras(e.PVN, pixel)
