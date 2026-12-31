"""Inflate del contenido de las páginas, sobre el emisor del pintor.

`flate.py` sirve para cualquier entrada y consumidor, pero pasa por una máquina
de estados por octeto.  Aquí la entrada es la ventana del PDF y la salida el trozo
de contenido, las dos en la arena por la que ya pasa el pintor, y el bucle de los
símbolos cabe entero en variables locales de C.

Los bits pendientes son un número, ZLAC, con el siguiente abajo del todo.  Cada
paso gasta 48 como mucho (15 + 5 + 15 + 13), así que se rellena hasta tener 49 y
no se vuelve a mirar.  Si la ventana se acaba antes, `corre` vuelve para que quien
llama traiga la siguiente; si se acaba el flujo, los bits que faltan son ceros de
mentira, y gastar uno lo da por terminado.

Un árbol son tres tablas: la de los 10 bits siguientes; cuántos códigos hay de
cada longitud; y los símbolos ordenados, para los códigos más largos.  Un símbolo
es longitud del código + 16 clase + 64 bits extra + 1024 valor.
"""
from flate import DBASE, DEXTRA, LBASE, LEXTRA, ORDEN_CL
from puro import ex, igual

CELDAS = ['ZL' + n for n in (
    # lo que pone y recoge quien llama
    'IN', 'WR', 'IR', 'SA', 'CA', 'OT', 'OM', 'US', 'FA',
    'AC', 'AV', 'FN', 'RE', 'Q', 'TO', 'VA', 'PA',
    'BF', 'LE', 'SR', 'W', 'K', 'BY', 'E', 'X', 'P', 'D', 'L', 'IX', 'R', 'C',
    'T', 'N', 'LB', 'EN', 'I', 'J', 'V', 'HL', 'HD', 'HC', 'PV')]
ESTADO = list(CELDAS)
CELDAS.append('ZLBA')           # dónde empieza la salida: ver `corre_en`
CELDAS += ['ZLRELLENO'] * (len(CELDAS) % 2)

LITERAL, LARGO, FIN_BLOQUE, MAL = range(4)
CABECERA, BLOQUE, SIMBOLOS, CRUDO, FIN, LARGOS_CL, LARGOS = range(7)
RAIZ = 1024
VENTANA = 32768
CUANTOS = RAIZ                  # en el árbol: códigos de cada longitud
ORDENADOS = RAIZ + 16           # y sus símbolos
ARBOL = ORDENADOS + 288


class Infla:
    VENTANA = VENTANA

    def __init__(self, e, base, pdf, salida):
        """`base`, `pdf` y `salida` son índices de la arena."""
        self.e, self.pdf, self.salida = e, pdf, salida
        for nombre, n in (('LL', ARBOL), ('DD', ARBOL), ('LENS', 320),
                          ('SIG', 16), ('OFF', 16), ('POT', 64), ('ORD', 19),
                          ('ELL', 288), ('ED', 32), ('VEN', self.VENTANA),
                          ('SALVA', len(ESTADO))):
            setattr(self, nombre, base)
            base += n
        self.FIN = base

    TAM = (2 * ARBOL + 320 + 16 + 16 + 64 + 19 + 288 + 32 + VENTANA
           + len(ESTADO))

    # Las celdas son las mismas para todos: quien descomprime algo con otro
    # flujo a medias lo guarda antes y lo repone al acabar.
    def guarda(self):
        for k, n in enumerate(ESTADO):
            self.e.escribe(self.SALVA + k, getattr(self.e, n))

    def repone(self):
        for k, n in enumerate(ESTADO):
            self.e.pon(n, self.e.lee(self.SALVA + k))

    def inicia(self):
        """Empieza otro flujo"""
        e = self.e
        for n in ('AC', 'AV', 'FN', 'LE', 'W', 'BF', 'SR'):
            e.pon('ZL' + n, 0)
        e.pon('ZLFA', CABECERA)
        e.pon('ZLI', 0)
        e.pon('ZLP', 1)
        e.mientras(e.ZLI < 57, lambda: (
            e.escribe(e.ZLI + self.POT, e.ZLP), e.pon('ZLP', e.ZLP * 2),
            e.pon('ZLI', e.ZLI + 1)))
        e.pon('ZLI', 0)
        e.mientras(e.ZLI < 256, lambda: (
            e.escribe(e.ZLI + self.ELL, e.ZLI * 1024),
            e.pon('ZLI', e.ZLI + 1)))
        ll = [16 * FIN_BLOQUE]
        ll += [16 * LARGO + 64 * x + 1024 * v for x, v in zip(LEXTRA, LBASE)]
        ll += [16 * MAL] * 2
        dd = [16 * LARGO + 64 * x + 1024 * v for x, v in zip(DEXTRA, DBASE)]
        dd += [16 * MAL] * 2
        for donde, vals in ((self.ELL + 256, ll), (self.ED, dd),
                            (self.ORD, ORDEN_CL)):
            for i, v in enumerate(vals):
                e.escribe(donde + i, v)

    # --- bits ---
    def _llena(self):
        e = self.e
        e.mientras((e.ZLAV < 49) * (0 < e.ZLRE), lambda: (
            e.pon('ZLAC', e.ZLAC + (e.lee(e.ZLIN + self.pdf) - 1)
                  * e.lee(e.ZLAV + self.POT)),
            e.pon('ZLAV', e.ZLAV + 8), e.pon('ZLIN', e.ZLIN + 1),
            e.pon('ZLRE', e.ZLRE - 1), e.pon('ZLUS', e.ZLUS + 1)))
        e.si((e.ZLAV < 49) * (1 - e.ZLQ), lambda: (
            e.pon('ZLAV', e.ZLAV + 48), e.pon('ZLFN', e.ZLFN + 48)))

    def _gasta(self, n):
        """n, constante"""
        e = self.e
        e.pon('ZLAC', e.ZLAC // (1 << n))
        e.pon('ZLAV', e.ZLAV - n)

    def _gasta_var(self, n):
        """n es expresión y no lleva ZLP; ZLP = 2**n"""
        e = self.e
        e.pon('ZLP', e.lee(n + self.POT))
        e.pon('ZLAC', e.ZLAC // e.ZLP)
        e.pon('ZLAV', e.ZLAV - n)

    # --- árboles ---
    def _simbolo(self, arbol):
        """ZLE = el símbolo que toca, y lo gasta"""
        e = self.e
        e.pon('ZLE', e.lee(e.ZLAC % RAIZ + arbol))

        def lento():
            for n, v in (('D', 0), ('IX', 0), ('L', 1), ('R', e.ZLAC)):
                e.pon('ZL' + n, v)

            def otra():
                e.pon('ZLD', e.ZLD * 2 + e.ZLR % 2)
                e.pon('ZLR', e.ZLR // 2)
                e.pon('ZLC', e.lee(e.ZLL + (arbol + CUANTOS)))
                e.si(e.ZLD < e.ZLC, lambda: e.pon(
                    'ZLE', e.lee(e.ZLIX + e.ZLD + (arbol + ORDENADOS)) + e.ZLL),
                    lambda: (e.pon('ZLD', e.ZLD - e.ZLC),
                             e.pon('ZLIX', e.ZLIX + e.ZLC),
                             e.pon('ZLL', e.ZLL + 1)))
            e.mientras((e.ZLE < 1) * (e.ZLL < 16), otra)
            e.si(e.ZLE < 1, lambda: e.pon('ZLE', 16 * MAL))
        e.si(e.ZLE < 1, lento)
        e.pon('ZLL', e.ZLE % 16)
        self._gasta_var(e.ZLL)

    def _construye(self):
        """Árbol en ZLT con las longitudes de ZLN símbolos, desde ZLLB, y lo que
        vale cada uno, desde ZLEN"""
        e = self.e
        e.pon('ZLI', ORDENADOS)
        e.mientras(e.ZLI, lambda: (
            e.pon('ZLI', e.ZLI - 1), e.escribe(e.ZLI + e.ZLT, 0)))

        def cuenta():
            e.pon('ZLL', e.lee(e.ZLI + e.ZLLB))
            e.si(e.ZLL, lambda: e.escribe(
                e.ZLL + e.ZLT + CUANTOS,
                e.lee(e.ZLL + e.ZLT + CUANTOS) + 1))
            e.pon('ZLI', e.ZLI + 1)
        e.mientras(e.ZLI < e.ZLN, cuenta)
        for n, v in (('L', 1), ('C', 0), ('IX', 0)):
            e.pon('ZL' + n, v)

        def longitud():
            e.escribe(e.ZLL + self.SIG, e.ZLC)
            e.escribe(e.ZLL + self.OFF, e.ZLIX)
            e.pon('ZLK', e.lee(e.ZLL + e.ZLT + CUANTOS))
            e.pon('ZLC', (e.ZLC + e.ZLK) * 2)
            e.pon('ZLIX', e.ZLIX + e.ZLK)
            e.pon('ZLL', e.ZLL + 1)
        e.mientras(e.ZLL < 16, longitud)
        e.pon('ZLI', 0)

        def reparte():
            e.pon('ZLC', e.lee(e.ZLL + self.SIG))
            e.escribe(e.ZLL + self.SIG, e.ZLC + 1)
            e.pon('ZLIX', e.lee(e.ZLL + self.OFF))
            e.escribe(e.ZLL + self.OFF, e.ZLIX + 1)
            e.pon('ZLE', e.lee(e.ZLI + e.ZLEN))
            e.escribe(e.ZLIX + e.ZLT + ORDENADOS, e.ZLE)

            def directo():
                e.pon('ZLR', 0)
                e.pon('ZLK', e.ZLL)
                e.mientras(e.ZLK, lambda: (
                    e.pon('ZLR', e.ZLR * 2 + e.ZLC % 2),
                    e.pon('ZLC', e.ZLC // 2), e.pon('ZLK', e.ZLK - 1)))
                e.pon('ZLP', e.lee(e.ZLL + self.POT))
                e.mientras(e.ZLR < RAIZ, lambda: (
                    e.escribe(e.ZLR + e.ZLT, e.ZLE + e.ZLL),
                    e.pon('ZLR', e.ZLR + e.ZLP)))
            e.si(e.ZLL < 11, directo)
        e.mientras(e.ZLI < e.ZLN, lambda: (
            e.pon('ZLL', e.lee(e.ZLI + e.ZLLB)), e.si(e.ZLL, reparte),
            e.pon('ZLI', e.ZLI + 1)))

    def _los_dos(self):
        """Los árboles del bloque: ZLHL y ZLHD longitudes en LENS"""
        e = self.e
        for t, n, lb, en in ((self.LL, e.ZLHL, ex(self.LENS), self.ELL),
                             (self.DD, e.ZLHD, e.ZLHL + self.LENS, self.ED)):
            for c, v in (('T', t), ('N', n), ('LB', lb), ('EN', en)):
                e.pon('ZL' + c, v)
            self._construye()
        e.pon('ZLFA', SIMBOLOS)

    # --- pasos ---
    def corre(self):
        """Descomprime hasta llenar la salida, gastar la ventana o acabar.

        Entrada: ZLIN en la ventana del PDF, con ZLWR octetos delante, y ZLIR los
        que le quedan al flujo.  Salida: desde ZLSA hasta ZLCA, sin pasar de
        ZLOM - ZLOT en total.  Deja ZLUS, octetos leídos, y ZLFA = FIN al acabar.
        """
        e = self.e
        e.pon('ZLUS', 0)
        e.pon('ZLVA', 1)
        e.pon('ZLRE', e.ZLIR)
        e.si(e.ZLWR < e.ZLRE, lambda: e.pon('ZLRE', e.ZLWR))
        e.pon('ZLQ', e.ZLRE < e.ZLIR)
        e.pon('ZLTO', e.ZLCA)
        e.si(e.ZLSA + e.ZLOM < e.ZLTO + e.ZLOT,
             lambda: e.pon('ZLTO', e.ZLSA + e.ZLOM - e.ZLOT))
        pasos = {CABECERA: self._cabecera, BLOQUE: self._bloque,
                 SIMBOLOS: self._simbolos, CRUDO: self._crudo,
                 LARGOS_CL: self._largos_cl, LARGOS: self._largos}

        def vuelta():
            self._llena()

            def paso():
                e.pon('ZLPA', e.ZLFA)
                for k, f in pasos.items():
                    e.si(igual(e.ZLPA, k), f)
                e.si(e.ZLAV < e.ZLFN, lambda: e.pon('ZLFA', FIN))
                e.si(igual(e.ZLFA, FIN), lambda: e.pon('ZLVA', 0))
            e.si(e.ZLAV < 49, lambda: e.pon('ZLVA', 0), paso)
        e.mientras(e.ZLVA, vuelta)

    def corre_en(self):
        """`corre` con ZLSA y ZLCA contados desde ZLBA"""
        e = self.e
        e.pon('ZLSA', e.ZLSA + e.ZLBA)
        e.pon('ZLCA', e.ZLCA + e.ZLBA)
        self.corre()
        e.pon('ZLSA', e.ZLSA - e.ZLBA)

    def _cabecera(self):
        """La de zlib, si la hay"""
        e = self.e
        e.pon('ZLK', e.ZLAC % 256)
        e.pon('ZLBY', e.ZLAC // 256 % 256)
        e.si(igual(e.ZLK % 16, 8) * (e.ZLK < 128) * (1 - e.ZLBY // 32 % 2)
             * igual((e.ZLK * 256 + e.ZLBY) % 31, 0), lambda: self._gasta(16))
        e.pon('ZLFA', BLOQUE)

    def _fin_de_bloque(self):
        self.e.pon('ZLFA', self.e.ZLBF * (FIN - BLOQUE) + BLOQUE)

    def _bloque(self):
        e = self.e
        e.pon('ZLBF', e.ZLAC % 2)
        e.pon('ZLK', e.ZLAC // 2 % 4)
        self._gasta(3)

        def crudo():
            e.pon('ZLL', e.ZLAV % 8)
            self._gasta_var(e.ZLL)
            e.pon('ZLLE', e.ZLAC % 65536)
            self._gasta(32)
            e.pon('ZLFA', CRUDO)
            e.si(e.ZLLE < 1, self._fin_de_bloque)

        def fijo():
            e.pon('ZLI', 0)
            e.mientras(e.ZLI < 320, lambda: (
                e.escribe(e.ZLI + self.LENS,
                          8 + (143 < e.ZLI) - (255 < e.ZLI) * 2
                          + (279 < e.ZLI) - (287 < e.ZLI) * 3),
                e.pon('ZLI', e.ZLI + 1)))
            e.pon('ZLHL', 288)
            e.pon('ZLHD', 32)
            self._los_dos()

        def dinamico():
            e.pon('ZLHL', e.ZLAC % 32 + 257)
            e.pon('ZLHD', e.ZLAC // 32 % 32 + 1)
            e.pon('ZLHC', e.ZLAC // 1024 % 16 + 4)
            self._gasta(14)
            self._borra_largos()
            e.pon('ZLFA', LARGOS_CL)
        e.si(e.ZLK < 1, crudo)
        e.si(igual(e.ZLK, 1), fijo)
        e.si(igual(e.ZLK, 2), dinamico)
        e.si(igual(e.ZLK, 3), lambda: e.pon('ZLFA', FIN))

    def _borra_largos(self):
        e = self.e
        e.pon('ZLI', 320)
        e.mientras(e.ZLI, lambda: (
            e.pon('ZLI', e.ZLI - 1), e.escribe(e.ZLI + self.LENS, 0)))

    def _largos_cl(self):
        """Una longitud de los códigos de longitudes"""
        e = self.e
        e.escribe(e.lee(e.ZLI + self.ORD) + self.LENS, e.ZLAC % 8)
        self._gasta(3)
        e.pon('ZLI', e.ZLI + 1)

        def todas():
            # valen lo que los 19 primeros literales
            for c, v in (('T', self.DD), ('N', 19), ('LB', self.LENS),
                         ('EN', self.ELL)):
                e.pon('ZL' + c, v)
            self._construye()
            self._borra_largos()
            e.pon('ZLPV', 0)
            e.pon('ZLFA', LARGOS)
        e.si(e.ZLHC <= e.ZLI, todas)

    def _largos(self):
        """Una longitud, o una racha"""
        e = self.e
        self._simbolo(self.DD)
        e.pon('ZLV', e.ZLE // 1024)
        e.pon('ZLN', 1)

        def racha():
            def copia():
                e.pon('ZLN', e.ZLAC % 4 + 3)
                self._gasta(2)
            e.si(igual(e.ZLV, 16), copia, lambda: e.pon('ZLPV', 0))

            def ceros(n, mas):
                e.pon('ZLN', e.ZLAC % (1 << n) + mas)
                self._gasta(n)
            e.si(igual(e.ZLV, 17), lambda: ceros(3, 3))
            e.si(igual(e.ZLV, 18), lambda: ceros(7, 11))
        e.si(e.ZLV < 16, lambda: e.pon('ZLPV', e.ZLV), racha)
        e.pon('ZLK', e.ZLHL + e.ZLHD)
        e.mientras((0 < e.ZLN) * (e.ZLI < e.ZLK), lambda: (
            e.escribe(e.ZLI + self.LENS, e.ZLPV), e.pon('ZLI', e.ZLI + 1),
            e.pon('ZLN', e.ZLN - 1)))
        e.si(e.ZLK <= e.ZLI, self._los_dos)
        e.si(igual(e.ZLE // 16 % 4, MAL), lambda: e.pon('ZLFA', FIN))

    def _saca_uno(self):
        """ZLBY a la ventana y a la salida, donde cabe"""
        e = self.e
        e.escribe(e.ZLW + self.VEN, e.ZLBY)
        e.escribe(e.ZLSA + self.salida, e.ZLBY)
        e.pon('ZLSA', e.ZLSA + 1)
        e.pon('ZLW', (e.ZLW + 1) % VENTANA)

    def _crudo(self):
        e = self.e

        def uno():
            e.pon('ZLBY', e.ZLAC % 256)
            self._gasta(8)
            e.si(e.ZLFN <= e.ZLAV, self._saca_uno)
            e.pon('ZLLE', e.ZLLE - 1)
            e.si(e.ZLLE < 1, self._fin_de_bloque)
        e.si(e.ZLSA < e.ZLTO, uno, lambda: e.pon('ZLVA', 0))

    def _simbolos(self):
        """Mientras haya bits, sitio y bloque"""
        e = self.e

        def para():
            e.pon('ZLPA', 0)

        def acaba(fase):
            e.pon('ZLLE', 0)
            e.pon('ZLFA', fase)
            para()

        def copia():
            e.pon('ZLK', e.ZLTO - e.ZLSA)
            for v in (e.ZLLE, VENTANA - e.ZLSR, VENTANA - e.ZLW):
                e.pon('ZLX', v)
                e.si(e.ZLX < e.ZLK, lambda: e.pon('ZLK', e.ZLX))
            e.pon('ZLLE', e.ZLLE - e.ZLK)
            e.mientras(e.ZLK, lambda: (
                e.pon('ZLBY', e.lee(e.ZLSR + self.VEN)),
                e.escribe(e.ZLW + self.VEN, e.ZLBY),
                e.escribe(e.ZLSA + self.salida, e.ZLBY),
                e.pon('ZLSR', e.ZLSR + 1), e.pon('ZLW', e.ZLW + 1),
                e.pon('ZLSA', e.ZLSA + 1), e.pon('ZLK', e.ZLK - 1)))
            e.pon('ZLSR', e.ZLSR % VENTANA)
            e.pon('ZLW', e.ZLW % VENTANA)

        def extra(d):
            """d = valor de ZLE más sus bits extra"""
            e.pon('ZLX', e.ZLE // 64 % 16)
            e.pon(d, e.ZLE // 1024 + e.ZLAC % e.lee(e.ZLX + self.POT))
            self._gasta_var(e.ZLX)

        def largo():
            extra('ZLLE')
            self._simbolo(self.DD)

            def distancia():
                extra('ZLD')
                e.pon('ZLSR', (e.ZLW + VENTANA - e.ZLD) % VENTANA)
            e.si(igual(e.ZLE // 16 % 4, LARGO), distancia, lambda: acaba(FIN))
            e.si(e.ZLAV < e.ZLFN, lambda: acaba(FIN))

        def otro():
            self._simbolo(self.LL)
            # el camino lento usa ZLC
            e.pon('ZLV', e.ZLE // 16 % 4)
            e.si(e.ZLAV < e.ZLFN, lambda: e.pon('ZLV', MAL))

            def raro():
                e.si(igual(e.ZLV, LARGO), largo)
                e.si(igual(e.ZLV, FIN_BLOQUE), lambda: (
                    self._fin_de_bloque(), para()))
                e.si(igual(e.ZLV, MAL), lambda: acaba(FIN))
            e.si(e.ZLV, raro, lambda: (
                e.pon('ZLBY', e.ZLE // 1024), self._saca_uno()))

        def vuelta():
            def con_sitio():
                def lee():
                    self._llena()
                    # sin bits: `corre` lo ve y vuelve
                    e.si(e.ZLAV < 49, para, otro)
                e.si(e.ZLLE, copia, lee)
            e.si(e.ZLSA < e.ZLTO, con_sitio,
                 lambda: (e.pon('ZLVA', 0), para()))
        e.pon('ZLPA', 1)
        e.mientras(e.ZLPA, vuelta)
        # `corre` mira la fase con ZLPA: que no case con las que quedan
        e.pon('ZLPA', FIN)
