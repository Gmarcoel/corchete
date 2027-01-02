"""Las letras de un mismo objeto de texto no se mezclan entre sí.

Con /TK, que es lo normal, la última se pinta sobre lo que había antes del BT y
no sobre las otras (ISO 32000, 9.3.8).  Hacer una capa de cada BT costaría una
página entera por línea; en vez de eso, la primera letra que toca un píxel
guarda en TKZ cómo estaba, y las que vengan detrás parten de ahí.

Solo está en marcha (TKA) si en el objeto puede haber algo translúcido: entre
letras opacas el resultado es el mismo.

Un `gs` dentro del texto es muy corriente y casi siempre lo deja todo opaco.  Los
que ya se sabe que no traen nada translúcido se apuntan en TKT, por su nombre y
de dónde es, y la próxima vez no cuentan.

Cada celda de TKZ es el número de la última letra que la tocó, por PNUM, más el
píxel de antes.  Los números no se repiten nunca, así que no hay nada que borrar.
Varias figuras de la misma letra (las de una Type3, las de un mosaico) se
componen entre ellas como siempre, salvo el relleno y el trazo de un contorno.
"""
from puro import ex, igual

PNUM = 1 << 40        # cabe el papel que se ve: ver HOJA en pintor.py
HOJA = 1 << 32
PRIMO = 0x9E3779B97F4A7C15
SABIDOS = 64
DE_RELEVO = [
    'TKA',                  # en marcha, en la capa de ahora
    'TKN',                  # capas que había al empezar el objeto + 1; 0, no hay
    'TKG', 'TKG0',          # la letra de ahora y la primera del objeto, por PNUM
    'TKE',                  # lo que se pinta es un contorno de letra
    'TKX',                  # el píxel: 1 parte del guardado, 2 se queda igual
    'TKC', 'TKB',           # su celda; el píxel de antes
    'TKI', 'TKJ', 'TKW',    # ver tk_mira
    'TKO1', 'TKO2', 'TKO3',
    'TKK',                  # entra en tk_mira: de dónde son los nombres
    'TKH', 'TKHN',          # huella del nombre que se lee y del último entero
    'TKP',                  # dentro de cuántos `gs` se sabrá cómo es el de TKHN
]


class Relevo:
    def _zona_relevo(self, max_px):
        self.TKZ = self.FIN
        self.TKT = self.TKZ + max_px
        self.FIN = self.TKT + SABIDOS

    def relevo_pagina(self):
        e = self.e
        for n in ('TKN', 'TKA', 'TKE', 'TKX', 'TKP'):
            e.pon(n, 0)
        # los números no dan la vuelta: si van por la mitad, de cero
        e.pon('TKI', self.TKT + SABIDOS)
        e.pon('TKJ', self.TKT)
        e.si(ex(1 << 61) < e.TKG, lambda: (
            e.pon('TKG', 0), e.pon('TKJ', self.TKZ)))
        e.mientras(e.TKJ < e.TKI, lambda: (
            e.pon('TKI', e.TKI - 1), e.escribe(e.TKI, 0)))

    def _tk_sitio(self):
        return self.e.TKHN // (1 << 40) % SABIDOS + self.TKT

    def tk_aprende(self):
        """El `gs` de TKHN no trae nada translúcido"""
        self.e.escribe(self._tk_sitio(), self.e.TKHN)

    def tk_mira(self):
        """TKW = puede haber un `gs` que no se conoce antes del ET; mira TKJ
        octetos desde TKI.  Si lo que hay se acaba antes, puede."""
        e = self.e
        e.pon('TKW', 2)
        for n in ('TKO1', 'TKO2'):
            e.pon(n, 0)
        e.pon('TKH', e.TKK)
        e.pon('TKHN', 0)
        e.pon('TKP', 1)
        e.pon('TKJ', e.TKJ + e.TKI)

        def octeto():
            e.pon('TKO3', e.TKO2)
            e.pon('TKO2', e.TKO1)
            e.pon('TKO1', e.lee(e.TKI))
            e.pon('TKI', e.TKI + 1)
            e.si(e.TKO1 < 33,
                 lambda: e.si(ex(32) < e.TKO2, lambda: e.pon('TKHN', e.TKH)),
                 lambda: e.si(igual(e.TKO1, ord('/')), lambda: e.pon('TKH', e.TKK),
                              lambda: e.pon('TKH', (e.TKH + e.TKO1 + 1) * PRIMO)))
            e.si(igual(e.TKO1, ord('s')) * igual(e.TKO2, ord('g')) * (e.TKO3 < 33),
                 lambda: e.si(igual(e.lee(self._tk_sitio()), e.TKHN),
                              lambda: e.pon('TKP', e.TKP + 1),
                              lambda: e.pon('TKW', 1)))
            e.si(igual(e.TKO1, ord('T')) * igual(e.TKO2, ord('E')), fin)

        def fin():
            """Que no sea de una palabra"""
            e.si((e.TKO3 < 48) + igual(e.TKO3, ord(']')) + igual(e.TKO3, ord('>')),
                 lambda: e.si((e.TKI < e.TKJ) * (ex(32) < e.lee(e.TKI)),
                              lambda: None, lambda: e.pon('TKW', 0)))
        e.mientras((e.TKI < e.TKJ) * igual(e.TKW, 2), octeto)
        e.si(1 - igual(e.TKW, 1), lambda: e.pon('TKP', 0))

    def tk_empieza(self):
        e = self.e
        e.pon('TKN', e.NCAPA + 1)
        self.tk_letra()
        e.pon('TKG0', e.TKG)
        self._tk_ajusta()

    def tk_letra(self):
        self.e.pon('TKG', self.e.TKG + PNUM)

    def tk_acaba(self):
        for n in ('TKN', 'TKA', 'TKP'):
            self.e.pon(n, 0)

    def _tk_ajusta(self):
        """Dentro de otra capa no hay nada que relevar; en la que sustituye, ya
        sustituyen todas"""
        e = self.e
        e.pon('TKA', igual(e.TKN, e.NCAPA + 1) * igual(e.KNO, 0))

    def _tk_pixel(self):
        """Qué se hace con el píxel I, que vale PIX: TKX; y apunta la letra"""
        e = self.e
        e.pon('TKC', e.lee(e.I + self.TKZ))

        def junto():
            e.pon('TKX', 2 * igual(e.A, 0))

        def nuevo():
            e.escribe(e.I + self.TKZ, e.TKG + e.PIX)
            junto()

        def releva():
            # no se acumula sobre las otras letras: no cuenta para `fino_mira`
            e.pon('BORDES', e.BORDES - (e.FO < 255))
            e.pon('TKB', e.TKC % PNUM)
            e.escribe(e.I + self.TKZ, e.TKG + e.TKB)
            # lo que no llega a cubrir por fino, tampoco quita
            e.si(e.TKE * (e.TCUB < 255), lambda: e.pon(
                'FO', (e.FO * e.TCUB + 127) // 255))
            # donde cubre del todo no queda nada del de ahora: como siempre, pero
            # sobre el guardado
            e.si((ex(254) < e.FO) * (0 < e.A), lambda: e.pon('PIX', e.TKB), parte)

        def parte():
            self._max('FO', e.FO, e.A)
            # opaca y sin mezcla, lo de debajo da igual
            e.si(e.MODO + (e.A < e.FO), lambda: e.pon('TKX', 1), junto)
        e.si(e.TKC < e.TKG0, nuevo,
             lambda: e.si(e.TKE + (e.TKC < e.TKG), releva, junto))

    def _tk_compone(self):
        """SR SG SB con A sobre el píxel guardado, TKB, en la parte FO que cubre;
        en el resto queda el de ahora, CO"""
        e = self.e

        def mezcla():
            e.pon('TKC', e.TKB)
            self._desglosa('CO', 'FR', 'FG', 'FB', 'AB')
            self._desglosa('TKB', 'LA', 'LB', 'LM', 'AA')
            e.pon('AB', e.AB * (255 - e.FO))
            e.pon('AA', e.AA * (e.FO - e.A))
            e.pon('DD', e.A * 255 + e.AB + e.AA)

            def pone():
                for d, c, f in (('SR', e.FR, e.LA), ('SG', e.FG, e.LB),
                                ('SB', e.FB, e.LM)):
                    e.pon(d, (getattr(e, d) * e.A * 255 + c * e.AB + f * e.AA
                              + e.DD // 2) // e.DD)
                e.escribe(e.I + self.LZ, (((255 - (e.DD + 127) // 255) * 256
                                           + e.SB) * 256 + e.SG) * 256 + e.SR)
            e.si(e.DD, pone, lambda: e.escribe(e.I + self.LZ, 255 << 24))
            # la que no pinta nada deja el papel como estaba
            e.si((e.A < 1) * igual(e.FO, 255), lambda: e.escribe(e.I + self.LZ, e.TKC))

        def en_la_hoja():
            """En la página, con el papel ya debajo, es una media sin más"""
            e.pon('AB', 255 - e.FO)
            e.pon('AA', e.FO - e.A)
            e.pon('DD', 0)
            for k, c in ((0, e.SR), (8, e.SG), (16, e.SB)):
                e.pon('DD', e.DD + (
                    c * e.A + e.CO // (1 << k) % 256 * e.AB
                    + e.TKB // (1 << k) % 256 * e.AA + 127) // 255 * (1 << k))
            e.pon('DD', e.DD + (e.CO // HOJA * e.AB + e.TKB // HOJA * e.AA
                                + 127) // 255 * HOJA)
            e.escribe(e.I + self.LZ, e.DD)
        e.si(igual(e.TKX, 1), lambda: e.si(
            (ex(HOJA - 1) < e.CO) + (ex(HOJA - 1) < e.TKB), en_la_hoja, mezcla))
        e.pon('TKX', 0)
