"""Grupos de transparencia pequeños que se repiten: texturas con pirámide.

Un grupo aislado no depende de lo que tiene debajo, así que su dibujo es siempre
el mismo si lo son el formulario y el estado gráfico con que se abre.  Cuando una
página lleva ya PRONTO grupos abiertos y uno de ellos ha salido pequeño REPES
veces, se dibuja en grande una sola vez (T píxeles de lado) y cada copia pequeña
se muestrea de ahí, del nivel de la pirámide que toque a su tamaño.  Además de
ahorrar trabajo es más fiel: componer capas de menos de un píxel, una dentro de
otra, pierde tinta en cada una.

La textura se pinta en una esquina del lienzo, en una capa como cualquier otra.
Lleva un borde transparente de un texel, y cada texel son dos celdas con dos
números de 16 bits cada una (rojo y verde, azul y alfa), con el color ya
multiplicado por el alfa: así se promedian de dos en dos.
"""
from puro import ex, igual

CELDAS = [
    'GRS',              # huella de lo que decide el dibujo
    'GRP',              # el grupo se puede guardar: lo dice quien llama
    'GRTW', 'GRTH',     # lo que ocupa en la textura, en 1/256 de texel
    'GRV',              # 0 se abre como siempre, 1 ya está, 2 se abre en grande
    'GRN', 'GRNO',      # grupos vistos; algo no cupo: no se guarda más
    'GRFR',             # la página va por franjas
    'GRDEN',            # texturas que se están pintando
    'GRCERO', 'GRUNO',  # se ha trazado con grosor cero; lo que mide ahí un píxel
    'GRQ',              # el que se va a abrir es para guardarlo
    'GRK', 'GRI', 'GRC', 'GRD', 'GRE', 'GRLIB', 'GRNE',
    'GRXA', 'GRXB', 'GRYA', 'GRYB',
    'GREX', 'GREY', 'GRFX', 'GRFY', 'GRDT', 'GRNG', 'GRM', 'GRT_',
    'GRUX', 'GRUY', 'GRVX', 'GRVY',     # lo que avanza la textura por píxel
    'GRU', 'GRW', 'GRU0', 'GRW0', 'GRL', 'GRLA', 'GRPX', 'GRPY',
    'GRFU', 'GRFV', 'GRA0', 'GRA1', 'GRB0', 'GRB1',
]
PRONTO = 100
REPES = 32
T = 128
LADO = 64 * 256         # en 1/256 px
ENTRADAS = 1 << 12
CAMPOS = 5              # huella, veces, textura, GRTW y GRTH
NIVELES = 8             # de T a 1
TAM = sum(2 * ((T >> k) + 2) ** 2 for k in range(NIVELES))
TEXTURAS = 64
PRIMO = 0x9E3779B97F4A7C15
PUNTOS = [c + p for p in 'ABC' for c in ('BX', 'BY')]
FICHA = ['GRK', 'GRTW', 'GRTH'] + PUNTOS
MEDIO = 1 << 63
SESGO = 1024            # en texeles: para no bajar de cero


class Grupos:
    def _zonas_grupos(self, max_capas):
        self.GRTAB = self.FIN
        self.GRR = self.GRTAB + ENTRADAS * CAMPOS
        self.GRB = self.GRR + len(FICHA) * (max_capas + 2)
        self.FIN = self.GRB + TEXTURAS * TAM

    def _grupos_vacia(self):
        e = self.e
        e.pon('GRI', self.GRTAB + ENTRADAS * CAMPOS)
        e.mientras(ex(self.GRTAB) < e.GRI, lambda: (
            e.pon('GRI', e.GRI - CAMPOS), e.escribe(e.GRI, 0)))
        e.pon('GRNE', 0)
        e.pon('GRLIB', self.GRB)

    def grupos_pagina(self):
        e = self.e
        e.si(e.GRNE + igual(e.GRLIB, 0), self._grupos_vacia)
        for n in ('GRN', 'GRNO', 'GRQ', 'GRV', 'GRDEN'):
            e.pon(n, 0)
        # por franjas, desde el primero: que todas dibujen igual
        e.pon('GRFR', ex(1) < e.FRT)
        e.si(e.GRFR, lambda: e.pon('GRN', PRONTO))

    # --- huella ---
    def grupo_empieza(self):
        self.e.pon('GRS', 0)

    def grupo_mezcla(self):
        """GVAL también cuenta"""
        self._mezcla(self.e.GVAL)

    def grupo_guiones(self):
        """y los guiones vigentes: cuántos, fase y longitudes"""
        e = self.e
        e.pon('GRC', e.lee(self.GUIV) + 2)
        e.mientras(e.GRC, lambda: (
            e.pon('GRC', e.GRC - 1), self._mezcla(e.lee(e.GRC + self.GUIV))))

    def _mezcla(self, v):
        self.e.pon('GRS', (self.e.GRS + v + 1) * PRIMO)

    # --- antes de abrir un formulario ---
    def _extremos(self, c):
        """GR<c>A y GR<c>B, los del /BBox en pantalla (1/256 px)"""
        e = self.e
        a, b, c_ = (getattr(e, 'B%s%s' % (c, j)) for j in 'ABC')
        e.pon('GRC', a + c_ - b)
        ini, fin = 'GR%sA' % c, 'GR%sB' % c
        for n in (ini, fin):
            e.pon(n, e.GRC)
        for p in (a, b, c_):
            self._min(ini, getattr(e, ini), p)
            self._max(fin, getattr(e, fin), p)

    def grupo_busca(self):
        """Mira el formulario cuyo /BBox son las esquinas PAQM, PAQN y PAQO.

        CLN y CX0..CY1 traen el recorte de fuera; ALFA, MODO y MSK, cómo se
        compone.  Deja GRV.
        """
        e = self.e
        self._puntos_de_paquete()
        self._extremos('X')
        self._extremos('Y')
        e.pon('GRV', 0)
        e.pon('GRQ', 0)
        for ini, fin, a, b in ((e.GRXA, e.GRXB, e.CX0, e.CX1),
                               (e.GRYA, e.GRYB, e.CY0, e.CY1)):
            # del todo fuera del recorte no pinta nada
            e.si((fin < a * 256 + self.B) + (ex(b) * 256 + self.B < ini)
                 + (ex(b) <= a), lambda: e.pon('GRV', 1))
        e.pon('GRN', e.GRN + e.GRP)
        # en fino, lo mismo de la página
        e.pon('GRE', LADO)
        e.si(e.FINO, lambda: e.pon('GRE', e.FNZ * LADO))

        def grande():
            e.pon('GRV', 2)
            e.pon('GRQ', 1)

            def uno():
                e.pon('GRCERO', 0)
                self._max('GRC', e.GRXB - e.GRXA, e.GRYB - e.GRYA)
                self._max('GRUNO', e.GRTW, e.GRTH)
                e.pon('GRUNO', e.GRUNO * 256 * (1 + (e.FNZ - 1) * (0 < e.FINO)) // (e.GRC + 1))
            e.si(igual(e.GRDEN, 0), uno)

        def repetido():
            e.pon('GRK', e.GRS)
            e.si(igual(e.GRK, 0), lambda: e.pon('GRK', 1))
            self._grupo_sitio()
            e.pon('GRV', 0)

            def apunta():
                e.si(ex(ENTRADAS * 3 // 4) < e.GRNE, lambda: (
                    self._grupos_vacia(), self._grupo_sitio()))
                for k, v in enumerate((e.GRK, 1, 0, e.GRTW, e.GRTH)):
                    e.escribe(e.GRI + k, v)
                e.pon('GRNE', e.GRNE + 1)
                e.si(e.GRFR, conocido)

            def conocido():
                e.pon('GRC', e.lee(e.GRI + 1))
                e.si((e.GRC < REPES) * (1 - e.GRFR), lambda: e.escribe(e.GRI + 1, e.GRC + 1),
                     lambda: e.si(e.lee(e.GRI + 2),
                                  lambda: (self._grupo_compone(),
                                           e.pon('GRV', 1)),
                                  grande))
            e.si(e.GRC, lambda: e.si(e.lee(e.GRI + 1) < REPES + 1, conocido), apunta)
        e.si(e.GRP * (1 - e.GRV) * (1 - e.GRNO) * (ex(PRONTO) < e.GRN)
             * (e.GRXB <= e.GRXA + e.GRE) * (e.GRYB <= e.GRYA + e.GRE)
             * (ex(T + 1) < e.W) * (ex(T + 1) < e.H), repetido)

    def _grupo_sitio(self):
        """GRI = la entrada de GRK, o la libre donde iría; GRC = está"""
        e = self.e
        e.pon('GRI', (e.GRK // (1 << 24) % ENTRADAS) * CAMPOS + self.GRTAB)
        e.pon('GRC', e.lee(e.GRI))

        def otra():
            e.pon('GRI', e.GRI + CAMPOS)
            e.si(ex(self.GRR) <= e.GRI, lambda: e.pon('GRI', self.GRTAB))
            e.pon('GRC', e.lee(e.GRI))
        e.mientras(e.GRC * (1 - igual(e.GRC, e.GRK)), otra)
        e.pon('GRC', 0 < e.GRC)

    # --- la capa ---
    def _grupo_abre(self):
        """La capa NCAPA se acaba de abrir: apunta si se guardará"""
        e = self.e
        e.pon('GRI', e.NCAPA * len(FICHA) + self.GRR)
        e.escribe(e.GRI, 0)
        e.si(e.GRQ, lambda: [e.escribe(e.GRI + k, getattr(e, n))
                             for k, n in enumerate(FICHA)])
        e.pon('GRDEN', e.GRDEN + e.GRQ)
        e.pon('GRQ', 0)

    def _grupo_cierra(self):
        """Lo apuntado de la capa que se acaba de quitar; GRK 0 si nada"""
        e = self.e
        e.pon('GRI', e.NCAPA * len(FICHA) + (self.GRR + len(FICHA)))
        e.pon('GRK', e.lee(e.GRI))
        e.si(e.GRK, lambda: [e.pon(n, e.lee(e.GRI + k))
                             for k, n in enumerate(FICHA) if k]
             + [e.pon('GRDEN', e.GRDEN - 1)])

    def _grupo_guarda(self):
        """La capa de la caja PX0..PY1 pasa a textura y el lienzo se repone"""
        e = self.e
        e.si(ex(self.GRB + (TEXTURAS - 1) * TAM) < e.GRLIB, self._grupos_vacia)
        self._grupo_sitio()
        e.pon('GRD', e.GRLIB)
        e.pon('GRLIB', e.GRLIB + TAM)
        e.pon('GRNE', e.GRNE + 1 - e.GRC)
        for k, v in enumerate((e.GRK, REPES, e.GRD, e.GRTW, e.GRTH)):
            e.escribe(e.GRI + k, v)
        e.pon('GRC', e.GRLIB)
        e.mientras(ex(e.GRD) < e.GRC, lambda: (
            e.pon('GRC', e.GRC - 1), e.escribe(e.GRC, 0)))

        def pixel():
            e.pon('PIX', e.lee(e.I + self.LZ))
            e.escribe(e.I + self.LZ, e.lee(e.PLA + e.I))

            def pinta():
                self._desglosa('PIX', 'CR', 'CG', 'CB', 'A')
                # la columna 1 es la x de la izquierda; la fila 1, la de abajo
                e.pon('GRC', ((e.H - 1 - e.Y) * (T + 2) + e.X) * 2 + e.GRD)
                e.escribe(e.GRC, e.CR * e.A + e.CG * e.A * (1 << 32))
                e.escribe(e.GRC + 1, e.CB * e.A + e.A * (255 << 32))
            e.si((e.PIX < VACIO) * (0 < e.X) * (e.X <= T) * (e.Y <= e.H - 2)
                 * (ex(e.H) <= e.Y + (T + 1)), pinta)
        self._en_caja(pixel)
        self._piramide()

    def _piramide(self):
        """Cada nivel, la media de cuatro texeles del anterior"""
        e = self.e
        e.pon('GRLA', T + 2)            # lado del nivel de partida, con borde
        e.pon('GRE', e.GRD)

        def nivel():
            e.pon('GRM', e.GRLA // 2 + 1)
            e.pon('GRT_', e.GRLA * e.GRLA * 2 + e.GRE)      # el que se llena
            e.pon('GRPY', 1)

            def fila():
                e.pon('GRPX', 1)
                e.pon('GRC', ((e.GRPY * 2 - 1) * e.GRLA + 1) * 2 + e.GRE)
                e.pon('GRI', (e.GRPY * e.GRM + 1) * 2 + e.GRT_)

                def texel():
                    for k in (0, 1):
                        e.pon('GRA0', e.lee(e.GRC + k) + e.lee(e.GRC + (2 + k))
                              + e.lee(e.GRLA * 2 + e.GRC + k)
                              + e.lee(e.GRLA * 2 + e.GRC + (2 + k))
                              + (2 + (2 << 32)))
                        e.escribe(e.GRI + k, e.GRA0 // (1 << 34) * (1 << 32)
                                  + e.GRA0 % (1 << 32) // 4)
                    e.pon('GRC', e.GRC + 4)
                    e.pon('GRI', e.GRI + 2)
                    e.pon('GRPX', e.GRPX + 1)
                e.mientras(e.GRPX < e.GRM - 1, texel)
                e.pon('GRPY', e.GRPY + 1)
            e.mientras(e.GRPY < e.GRM - 1, fila)
            e.pon('GRE', e.GRT_)
            e.pon('GRLA', e.GRM)
        e.mientras(ex(3) < e.GRLA, nivel)

    def _grupo_no_sirve(self):
        """Lo que se acaba de guardar lleva líneas de un píxel, que no encogen con lo
        demás: las próximas copias se dibujan"""
        e = self.e
        self._grupo_sitio()
        e.si(e.GRC, lambda: e.escribe(e.GRI + 1, REPES + 1))

    # --- la copia ---
    def _paso(self, d, v, lado, al_reves):
        """d = ±v * lado / GRDT en 1/65536 de texel por píxel, en complemento a dos"""
        e = self.e
        e.pon('GRM', v)
        e.pon('GRC', (e.GRNG + al_reves) % 2)
        e.si(ex(MEDIO - 1) < e.GRM, lambda: (
            e.pon('GRM', 0 - e.GRM), e.pon('GRC', 1 - e.GRC)))
        e.pon(d, e.GRM * lado * 65536 // e.GRDT)
        e.si(e.GRC, lambda: e.pon(d, 0 - getattr(e, d)))

    def _grupo_compone(self):
        """La textura de la entrada GRI sobre el lienzo, en el paralelogramo de
        esquinas BXA.. BYC"""
        e = self.e
        e.pon('GRD', e.lee(e.GRI + 2))
        e.pon('GRTW', e.lee(e.GRI + 3))
        e.pon('GRTH', e.lee(e.GRI + 4))
        self._extremos('X')
        self._extremos('Y')
        e.pon('GREX', e.BXB - e.BXA)
        e.pon('GREY', e.BYB - e.BYA)
        e.pon('GRFX', e.BXC - e.BXB)
        e.pon('GRFY', e.BYC - e.BYB)
        e.pon('GRDT', e.GREX * e.GRFY - e.GREY * e.GRFX)
        e.pon('GRNG', ex(MEDIO - 1) < e.GRDT)
        e.si(e.GRNG, lambda: e.pon('GRDT', 0 - e.GRDT))
        e.pon('PVSI', 0)
        self._mota()
        e.si((0 < e.GRDT) * igual(e.MODO + e.KNO + e.MSK, 0) * (0 < e.ALFA)
             * (e.GRXB <= e.GRXA + e.PVL) * (e.GRYB <= e.GRYA + e.PVL)
             * (ex(self.B) <= e.GRXA) * (ex(self.B) <= e.GRYA), self._copia_mota)
        e.si((0 < e.GRDT) * (1 - e.PVSI), lambda: (
            self.vuelca(), self._cambia(), self._copia()))

    def _copia_mota(self):
        """Una copia tan pequeña que solo cuenta su tinta: la media de la textura"""
        e = self.e
        alto = self._alto_piramide
        for k in (0, 1):
            e.pon('GRA%d' % k, e.lee(e.GRD + (alto + k)))
        e.pon('GRT_', e.GRA1 // (1 << 32))

        def hay():
            for d, v in (('CR', e.GRA0 % (1 << 32)), ('CG', e.GRA0 // (1 << 32)),
                         ('CB', e.GRA1 % (1 << 32))):
                e.pon(d, (v * 255 + e.GRT_ // 2) // e.GRT_)
                self._min(d, getattr(e, d), 255)
            # lo que no ocupa de la textura no cuenta
            e.pon('PVA', e.GRDT * (1 << 17) * e.GRT_ // (255 * 255)
                  * (T * T * 256) // (e.GRTW * e.GRTH) * 256)
            for c in 'XY':
                for d, n in (('0', 'A'), ('1', 'B')):
                    e.pon('PV%s%s' % (c, d), getattr(e, 'GR%s%s' % (c, n)))
            self._polvo_echa()
        e.si(e.GRT_, hay)

    @property
    def _alto_piramide(self):
        """Dónde está el único texel del último nivel"""
        lado, n = T + 2, 0
        for _ in range(NIVELES - 1):
            n, lado = n + 2 * lado * lado, lado // 2 + 1
        assert lado == 3
        return n + 2 * (lado + 1)

    def _copia(self):
        e = self.e
        # nivel: el de lado más parecido al de la copia
        e.pon('GRLA', T + 2)
        e.pon('GRL', 0)
        e.pon('GRM', e.GRTW * e.GRTH)
        e.pon('GRT_', e.GRDT)

        def otro():
            e.pon('GRD', e.GRLA * e.GRLA * 2 + e.GRD)
            e.pon('GRLA', e.GRLA // 2 + 1)
            e.pon('GRL', e.GRL + 1)
            e.pon('GRT_', e.GRT_ * 4)
            e.pon('GRDT', e.GRDT * 2)
        e.mientras((e.GRL < NIVELES - 1) * (e.GRT_ * 2 <= e.GRM), otro)
        self._paso('GRUX', e.GRFY, e.GRTW, 0)
        self._paso('GRUY', e.GRFX, e.GRTW, 1)
        self._paso('GRVX', e.GREY, e.GRTH, 1)
        self._paso('GRVY', e.GREX, e.GRTH, 0)
        # la caja, con un píxel de más, dentro del recorte y de la página
        for d, a, lo in (('PX0', e.GRXA, e.CX0), ('PY0', e.GRYA, e.CY0)):
            e.pon(d, a // 256)
            self._max(d, getattr(e, d), ex(lo) + (self.B // 256 + 1))
            e.pon(d, getattr(e, d) - (self.B // 256 + 1))
            self._max(d, getattr(e, d), lo)
        for d, a, hi, tope in (('PX1', e.GRXB, e.CX1, e.W),
                               ('PY1', e.GRYB, e.CY1, e.H)):
            e.pon(d, a // 256 + 2)
            self._max(d, getattr(e, d), self.B // 256)
            e.pon(d, getattr(e, d) - self.B // 256)
            self._min(d, getattr(e, d), hi)
            self._min(d, getattr(e, d), tope)
        # el centro del primer píxel
        e.pon('GRPX', e.PX0 * 256 + (self.B + 128) - e.BXA)
        e.pon('GRPY', e.PY0 * 256 + (self.B + 128) - e.BYA)
        for d, x, y in (('GRU0', e.GRUX, e.GRUY), ('GRW0', e.GRVX, e.GRVY)):
            # y medio texel menos, que es donde está el centro del primero
            e.pon(d, (e.GRPX * x + e.GRPY * y + (1 << 50)) // 256
                  - ((1 << 42) + 32768) + SESGO * 65536)
        e.si(e.CLN, lambda: e.pon('BCL', (e.CLN - 1) * e.NPX + self.CL))
        e.pon('GRPY', e.PY0)

        def fila():
            e.pon('I', e.GRPY * e.W + e.PX0)
            e.pon('GRPX', e.PX0)
            e.pon('GRU', e.GRU0)
            e.pon('GRW', e.GRW0)

            def pixel():
                e.pon('GRXA', e.GRU // 65536)
                e.pon('GRYA', e.GRW // 65536)
                e.si((ex(SESGO - 2) < e.GRXA) * (e.GRXA < e.GRLA + (SESGO - 2))
                     * (ex(SESGO - 2) < e.GRYA)
                     * (e.GRYA < e.GRLA + (SESGO - 2)), self._muestra)
                e.pon('GRU', e.GRU + e.GRUX)
                e.pon('GRW', e.GRW + e.GRVX)
                e.pon('I', e.I + 1)
                e.pon('GRPX', e.GRPX + 1)
            e.mientras(e.GRPX < e.PX1, pixel)
            e.pon('GRU0', e.GRU0 + e.GRUY)
            e.pon('GRW0', e.GRW0 + e.GRVY)
            e.pon('GRPY', e.GRPY + 1)
        e.mientras(e.GRPY < e.PY1, fila)

    def _muestra(self):
        """Bilineal de los cuatro texeles y a componer"""
        e = self.e
        e.pon('GRC', ((e.GRYA - (SESGO - 1)) * e.GRLA + e.GRXA - (SESGO - 1)) * 2
              + e.GRD)
        e.pon('GRE', e.GRLA * 2 + e.GRC)
        e.pon('GRFU', e.GRU // 256 % 256)
        e.pon('GRFV', e.GRW // 256 % 256)
        for k in (0, 1):
            e.pon('GRA%d' % k,
                  (e.lee(e.GRC + k) * (256 - e.GRFU)
                   + e.lee(e.GRC + (2 + k)) * e.GRFU) * (256 - e.GRFV))
            e.pon('GRB%d' % k,
                  (e.lee(e.GRE + k) * (256 - e.GRFU)
                   + e.lee(e.GRE + (2 + k)) * e.GRFU) * e.GRFV)
            e.pon('GRA%d' % k, getattr(e, 'GRA%d' % k) + getattr(e, 'GRB%d' % k))
        e.pon('GRT_', e.GRA1 // (1 << 48))
        e.pon('A', (e.GRT_ + 127) // 255)

        def pinta():
            for d, v in (('CR', e.GRA0 % (1 << 32)), ('CG', e.GRA0 // (1 << 32)),
                         ('CB', e.GRA1 % (1 << 32))):
                e.pon(d, (ex(v) // 65536 * 255 + e.GRT_ // 2) // e.GRT_)
                self._min(d, getattr(e, d), 255)
            e.pon('COLOR', (e.CB * 256 + e.CG) * 256 + e.CR)
            self.compone()
        e.si(e.A, pinta)


VACIO = 255 << 24       # como en pintor.py
