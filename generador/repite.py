"""Lo mismo otra vez en el mismo sitio: ver si ya no cambia nada.

VER dice qué hay en el lienzo: cada cosa que pinta le da un número nuevo.  Un
formulario (o un `sh`) con el mismo estado gráfico hace siempre lo mismo a partir
del mismo lienzo, así que si dibujarlo lo ha dejado como estaba, otra vez seguida
tampoco hará nada.  Eso se sabe porque dentro no se pintó, o porque se compara el
lienzo de antes con el de después; cuando no ha cambiado, VER vuelve a ser el que
era.  La comparación cuesta: solo se hace en las repeticiones 1, 2, 4, 8..., y
pasadas unas cuantas, una por cada POR_FOTO dibujos.

Hay una ficha por nivel de formularios, con lo último que se dibujó en él.
"""
from grupos import PRIMO
from puro import ex, igual

CELDAS = [
    'VER', 'VERC',              # qué lienzo es; el último número que se ha dado
    'OVN',                      # la ficha: el nivel
    'OVOB',                     # objeto del formulario; 0: no vale para esto
    'OVFORM',                   # es un formulario, no un `sh`
    'OVV',                      # sale: 1 no hace falta
    'OVIG',                     # sale: el mismo objeto en el mismo sitio
    'OVD', 'OVU', 'OVC', 'OVX',
    'OVNF', 'OVNE',             # fotos hechas, y dibujos empezados
    'OVFO', 'OVPL',             # ficha + 1 de quien hizo la foto, y su plano
]
NIVELES = 64
FOTOS = 32
POR_FOTO = 256
MINIMO = 4 * 256        # lado, en 1/256 px
#        huella, VER al acabar, no cambia nada, repeticiones, VER al empezar,
#        se está dibujando y se mira al acabar, objeto con sitio
CAMPOS = 7


class Repite:
    def _zonas_repite(self, max_capas):
        self.RPT = self.FIN
        self.VERS = self.RPT + NIVELES * CAMPOS      # por capa: el de debajo y el suyo
        self.VERN = self.VERS + 2 * (max_capas + 2)  # por nivel de recorte
        self.FIN = self.VERN + 64

    def repite_pagina(self):
        e = self.e
        e.pon('OVD', NIVELES * CAMPOS)
        e.mientras(e.OVD, lambda: (
            e.pon('OVD', e.OVD - 1), e.escribe(e.OVD + self.RPT, 0)))
        for n in ('OVFO', 'OVNF', 'OVNE'):
            e.pon(n, 0)
        self._cambia()

    def _cambia(self):
        """Se va a pintar"""
        self._abre_ya()
        self._ver_nuevo()

    def _ver_nuevo(self):
        self.e.pon('VERC', self.e.VERC + 1)
        self.e.pon('VER', self.e.VERC)

    def _ficha_ov(self):
        self.e.pon('OVD', self.e.OVN * CAMPOS + self.RPT)

    # --- con las capas ---
    def _ver_abre(self):
        """La capa NCAPA, recién abierta, está vacía"""
        e = self.e
        e.escribe(e.NCAPA * 2 + self.VERS, e.VER)
        self._ver_nuevo()
        e.escribe(e.NCAPA * 2 + (self.VERS + 1), e.VER)
        # si la capa pisa la foto, se deja
        e.si(e.OVPL <= e.USO, lambda: e.pon('OVFO', 0))

    def _ver_repone(self):
        """Se quita la capa que era la NCAPA + 1: lo de debajo no ha cambiado"""
        self.e.pon('VER', self.e.lee(self.e.NCAPA * 2 + (self.VERS + 2)))

    def _ver_cierra(self):
        """Lo mismo, pero la capa se compone encima: si sigue vacía, tampoco"""
        e = self.e
        e.pon('OVC', igual(e.VER, e.lee(e.NCAPA * 2 + (self.VERS + 3))))
        self._ver_repone()
        e.si(1 - e.OVC, self._cambia)

    # --- antes y después ---
    def repite_ojea(self):
        """Lo barato: el objeto y dónde cae su /BBox"""
        e = self.e
        self._ficha_ov()
        e.escribe(e.OVD + 5, 0)
        e.pon('OVX', 0)
        for v in (e.OVOB, e.PAQM, e.PAQN, e.PAQO):
            e.pon('OVX', (e.OVX + v + 1) * PRIMO)
        e.si(igual(e.OVOB, 0), lambda: e.pon('OVX', 0))
        # los diminutos se juntan antes de redondear: uno solo no cambia nada, pero
        # muchos sí
        e.si(e.OVFORM, lambda: (
            self._puntos_de_paquete(), self._extremos('X'), self._extremos('Y'),
            e.si((e.GRXB < e.GRXA + MINIMO) + (e.GRYB < e.GRYA + MINIMO),
                 lambda: e.pon('OVX', 0))))
        e.pon('OVIG', igual(e.lee(e.OVD + 6), e.OVX) * (0 < e.OVX))
        e.si(1 - e.OVIG, lambda: (
            e.escribe(e.OVD + 6, e.OVX), e.escribe(e.OVD, 0)))

    def repite_mira(self):
        """GRS es la huella de todo lo que decide el dibujo.  OVV = 1: nada"""
        e = self.e
        self._ficha_ov()
        # el recorte de fuera es el mismo si no se ha vuelto a escribir
        e.pon('OVX', 0)
        e.si(e.CLN, lambda: e.pon('OVX', e.lee(e.CLN + self.VERN)))
        self._mezcla(e.OVX)
        e.pon('OVV', 0)
        e.pon('OVC', 0)

        def misma():
            e.pon('OVV', e.lee(e.OVD + 2))
            e.pon('OVC', e.lee(e.OVD + 3) + 1)
        e.si(igual(e.lee(e.OVD), e.GRS) * igual(e.lee(e.OVD + 1), e.VER), misma)

        def empieza():
            e.pon('OVNE', e.OVNE + 1)
            e.escribe(e.OVD, e.GRS)
            e.escribe(e.OVD + 2, 0)
            e.escribe(e.OVD + 3, e.OVC)
            e.escribe(e.OVD + 4, e.VER)
            e.escribe(e.OVD + 5, 1)
            e.pon('OVU', e.OVC)
            e.si(e.OVC, lambda: e.mientras(
                igual(e.OVU % 2, 0), lambda: e.pon('OVU', e.OVU // 2)))
            e.si(igual(e.OVU, 1) * (e.USO + e.NIVEL + e.CLN + 8 < e.NPL)
                 * (e.OVNF < e.OVNE // POR_FOTO + FOTOS), self._foto)
        e.si(1 - e.OVV, empieza)

    def _foto(self):
        """El lienzo, a un plano libre lejos de las capas y de los recortes"""
        e = self.e
        self.vuelca()
        self._abre_ya()
        e.pon('OVNF', e.OVNF + 1)
        e.pon('OVFO', e.OVN + 1)
        e.pon('OVPL', e.USO + (e.NPL - e.USO - e.NIVEL - e.CLN) // 2)
        e.pon('OVX', self._plano(e.OVPL))
        e.pon('OVU', e.NPX)
        e.mientras(e.OVU, lambda: (
            e.pon('OVU', e.OVU - 1),
            e.escribe(e.OVX + e.OVU, e.lee(e.OVU + self.LZ))))

    def _nivel_nuevo(self, nivel):
        """Se va a escribir ese nivel de recorte"""
        e = self.e
        e.pon('VERC', e.VERC + 1)
        e.escribe(ex(nivel) + self.VERN, e.VERC)
        # ¿pisa la foto?
        e.si(e.NPL - e.OVPL < nivel, lambda: e.pon('OVFO', 0))

    def repite_acaba(self):
        """Lo que empezó en la ficha OVN ya está dibujado"""
        e = self.e
        self._ficha_ov()

        def acaba():
            e.escribe(e.OVD + 5, 0)

            def compara():
                self.vuelca()
                self._abre_ya()
                e.pon('OVFO', 0)
                e.pon('OVX', self._plano(e.OVPL))
                e.pon('OVU', e.NPX)
                e.pon('OVC', 1)
                e.mientras(e.OVU, lambda: (
                    e.pon('OVU', e.OVU - 1),
                    e.si(1 - igual(e.lee(e.OVX + e.OVU), e.lee(e.OVU + self.LZ)),
                         lambda: (e.pon('OVC', 0), e.pon('OVU', 0)))))
                e.si(e.OVC, lambda: e.pon('VER', e.lee(e.OVD + 4)))
            e.si(igual(e.OVFO, e.OVN + 1), compara)
            e.escribe(e.OVD + 1, e.VER)
            e.escribe(e.OVD + 2, igual(e.VER, e.lee(e.OVD + 4)))
        e.si(e.lee(e.OVD + 5), acaba)
