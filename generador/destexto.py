"""Streams envueltos en texto (ASCII85Decode, ASCIIHexDecode), desenvueltos en su sitio.

Con el PDF entero en la cinta, la primera vez que se abre un stream así se
decodifica encima de sí mismo, lo que sobra se rellena con espacios y el filtro
se borra de su diccionario.  A partir de ahí es un stream como otro cualquiera,
y las imágenes, las fuentes o las funciones no tienen que saber nada.

El texto ocupa más que lo que lleva dentro, salvo por la `z` de ASCII85, que son
cuatro ceros en una letra: si por ella se fuera a pisar lo que aún no se ha
leído, lo que sale espera en una cola.  Si ni así, el stream se deja como está.
"""
from puro import ex, igual

CELDAS = ['TX' + n for n in ('TIPO', 'INI', 'FIN', 'I', 'W', 'C', 'N', 'V', 'SIG', 'OK',
                             'QE', 'QS')]
COLA = 1024


class Destexto:
    """`pdf`: posición del primer octeto (+1) del PDF; `cola`: COLA celdas"""

    def __init__(self, e, pdf, cola):
        self.e, self.pdf, self.cola = e, pdf, cola
        self.espera = False

    def _lee(self):
        e = self.e
        # donde no hay octeto se lee un cero, que no es de nadie
        e.pon('TXC', e.lee(e.TXI + self.pdf))
        e.pon('TXI', e.TXI + 1)

    def _da(self, x):
        e = self.e
        if self.espera:
            e.escribe(e.TXQE % COLA + self.cola, ex(x) + 1)
            e.pon('TXQE', e.TXQE + 1)
            return
        e.escribe(e.TXW + self.pdf, ex(x) + 1)
        e.pon('TXW', e.TXW + 1)

    def _sale(self, hasta):
        """Lo que espera en la cola, mientras no llegue a `hasta`"""
        e = self.e

        def uno():
            e.escribe(e.TXW + self.pdf, e.lee(e.TXQS % COLA + self.cola))
            e.pon('TXW', e.TXW + 1)
            e.pon('TXQS', e.TXQS + 1)
        e.mientras((e.TXQS < e.TXQE) * (e.TXW < hasta), uno)

    def _recorre(self, letra):
        e = self.e
        e.pon('TXI', e.TXINI)
        e.pon('TXW', e.TXINI)
        e.pon('TXN', 0)
        e.pon('TXV', 0)
        e.pon('TXSIG', e.TXI < e.TXFIN)

        def una():
            self._lee()
            letra()
            if self.espera:
                self._sale(e.TXI)
            e.pon('TXSIG', e.TXSIG * (e.TXI < e.TXFIN))
        e.mientras(e.TXSIG, una)

    def _mira(self):
        """TXOK = 2 si la salida alcanzaría a la entrada, y 0 si tanto que no
        cabe en la cola"""
        e = self.e

        def cifra():
            e.pon('TXN', e.TXN + 1)
            e.si(igual(e.TXN, 5), lambda: (e.pon('TXN', 0),
                                          e.pon('TXW', e.TXW + 4)))

        def otra():
            e.si(igual(e.TXC, 123), lambda: e.pon('TXW', e.TXW + 4))
            e.si(igual(e.TXC, 127), lambda: e.pon('TXSIG', 0))

        def letra():
            e.si((33 < e.TXC) * (e.TXC < 119), cifra, otra)
            e.si(e.TXI < e.TXW, lambda: e.pon('TXOK', 2))
            e.si(e.TXI + COLA - 8 < e.TXW,
                 lambda: (e.pon('TXOK', 0), e.pon('TXSIG', 0)))
        self._recorre(letra)
        e.si(e.TXFIN < e.TXW + 4, lambda: e.pon('TXOK', 0))

    def _a85(self):
        e = self.e

        def cuatro(n):
            for k in range(n):
                self._da(e.TXV // (1 << 8 * (3 - k)) % 256)

        def cifra():
            e.pon('TXV', e.TXV * 85 + e.TXC - 34)
            e.pon('TXN', e.TXN + 1)
            e.si(igual(e.TXN, 5), lambda: (cuatro(4), e.pon('TXN', 0),
                                          e.pon('TXV', 0)))

        def otra():
            e.si(igual(e.TXC, 123) * igual(e.TXN, 0),
                 lambda: [self._da(0) for _ in range(4)])
            e.si(igual(e.TXC, 127), lambda: e.pon('TXSIG', 0))
        self._recorre(lambda: e.si((33 < e.TXC) * (e.TXC < 119), cifra, otra))

        # el último grupo, a medias
        for n in (2, 3, 4):
            def resto(n=n):
                for _ in range(5 - n):
                    e.pon('TXV', e.TXV * 85 + 84)
                cuatro(n - 1)
                e.pon('TXN', 0)
            e.si(igual(e.TXN, n), resto)

    def _hex(self):
        e = self.e

        def cifra(resta):
            e.pon('TXV', e.TXV * 16 + e.TXC - resta)
            e.pon('TXN', e.TXN + 1)
            e.si(igual(e.TXN, 2), lambda: (self._da(e.TXV % 256), e.pon('TXN', 0),
                                          e.pon('TXV', 0)))

        def letra():
            c = e.TXC
            e.si((48 < c) * (c < 59), lambda: cifra(49))
            e.si((65 < c) * (c < 72), lambda: cifra(56))
            e.si((97 < c) * (c < 104), lambda: cifra(88))
            e.si(igual(c, 63), lambda: e.pon('TXSIG', 0))
        self._recorre(letra)
        e.si(igual(e.TXN, 1), lambda: self._da(e.TXV * 16 % 256))

    def tx_quita(self):
        """TXTIPO 1 ASCII85, 2 hexadecimal; de TXINI a TXFIN.  TXOK, si se ha
        hecho."""
        e = self.e
        e.pon('TXOK', 1)
        e.si(igual(e.TXTIPO, 1), self._mira)

        def con_cola():
            self.espera = True
            e.pon('TXQE', 0)
            e.pon('TXQS', 0)
            self._a85()
            self._sale(e.TXFIN)
            self.espera = False

        def hace():
            e.si(igual(e.TXTIPO, 1),
                 lambda: e.si(igual(e.TXOK, 2), con_cola, self._a85), self._hex)
            e.mientras(e.TXW < e.TXFIN, lambda: self._da(32))
            e.pon('TXOK', 1)
        e.si(e.TXOK, hace)


def quita_texto(pars, off, corre):
    """Lo de arriba con el stream del objeto que empieza en la celda `off`."""
    b, c = pars.b, pars.c
    si, poner, copiar = pars.si, pars.poner, pars.copiar

    def blancos(de, hasta):
        """Espacios desde `de`, que avanza, hasta `hasta`"""
        pars.menor(de, hasta, 'XT_G')
        poner('XT_C', 33)

        def uno():
            pars.dyn_escribir(pars.PDF, de, 'XT_C')
            b.add(c[de], 1)
            pars.menor(de, hasta, 'XT_G')
        b.while_(c['XT_G'], uno)

    def palabra(donde, texto, acaba):
        copiar(donde, acaba)
        pars.consumir_palabra(acaba, texto, 'XT_F')

    def lista():
        poner('XT_ARR', 1)
        b.add(c['XT_P'], 1)
        pars.saltar_ws('XT_P')

    def nombre():
        # la barra y la A, y luego cuál es
        for t, k in ((b'/ASCII85Decode', 1), (b'/ASCIIHexDecode', 2),
                     (b'/A85', 1), (b'/AHx', 2)):
            def prueba(t=t, k=k):
                palabra('XT_P', t, 'XT_Q')
                si('XT_F', lambda: (poner('XT_T', k), copiar('XT_Q', 'XT_E')))
            pars.si_cero('XT_T', prueba)

    def parametros():
        """Los del filtro que se va han de ser `null`; si no, no se toca"""
        pars.saltar_ws('XT_D')
        pars.leer_pdf('XT_D', 'XT_C')
        pars.igual('XT_C', 91, 'XT_G')
        poner('XT_F', 0)

        def de_lista():
            b.add(c['XT_D'], 1)
            pars.saltar_ws('XT_D')
            palabra('XT_D', b'null', 'XT_DE')
        si('XT_G', de_lista)
        pars.si_cero('XT_F', lambda: poner('XT_T', 0))

    def decodifica():
        pars.scan_key('XT_OFF', b'stream', b'endobj', 'XT_S', 'XT_F')
        poner('XT_L', 0)
        if pars.rango is not None:
            pars._si_addr(pars.rango, lambda: si('XT_F', pars.trae_entero))
        si('XT_F', lambda: (
            pars.saltar_fin_linea('XT_S'),
            pars.leer_longitud_clave('XT_OFF', 'XT_L', 'XT_F')))
        pars.sumar('XT_S', 'XT_L')
        pars.menor('LENR', 'XT_L', 'XT_F')
        si('XT_F', lambda: copiar('LENR', 'XT_L'))
        corre({'TXTIPO': 'XT_T', 'TXINI': 'XT_S', 'TXFIN': 'XT_L'}, 'XT_F')
        si('XT_F', borra)

    def borra():
        si('XT_DE', lambda: blancos('XT_D', 'XT_DE'))
        # si no queda ningún otro filtro, fuera también la clave
        copiar('XT_E', 'XT_Q')
        poner('XT_F', 0)

        def queda():
            pars.saltar_ws('XT_Q')
            pars.leer_pdf('XT_Q', 'XT_C')
            pars.igual('XT_C', 93, 'XT_F')
            si('XT_F', lambda: b.add(c['XT_Q'], 1))
        si('XT_ARR', queda)
        pars.si_cero('XT_ARR', lambda: poner('XT_F', 1))
        si('XT_F', lambda: (copiar('XT_K', 'XT_P'), copiar('XT_Q', 'XT_E')))
        blancos('XT_P', 'XT_E')
        poner('XT_SIG', 1)

    def uno():
        poner('XT_SIG', 0)
        for n in ('XT_T', 'XT_ARR', 'XT_DE'):
            poner(n, 0)
        pars.scan_key('XT_OFF', b'/Filter', b'stream', 'XT_P', 'XT_F')

        def hay():
            copiar('XT_P', 'XT_K')
            b.sub(c['XT_K'], len(b'/Filter'))
            pars.saltar_ws('XT_P')
            pars.leer_pdf('XT_P', 'XT_C')
            pars.igual('XT_C', 91, 'XT_G')
            si('XT_G', lista)
            copiar('XT_P', 'XT_Q')
            b.add(c['XT_Q'], 1)
            pars.leer_pdf('XT_Q', 'XT_C')
            pars.igual('XT_C', ord('A'), 'XT_G')
            si('XT_G', nombre)
        si('XT_F', hay)

        def con_parametros():
            pars.scan_key('XT_OFF', b'/DecodeParms', b'stream', 'XT_D', 'XT_G')
            si('XT_G', parametros)
        si('XT_T', con_parametros)
        si('XT_T', decodifica)

    pars.menor(off, 'LENR', 'XT_SIG')
    if pars.rango is not None:
        # por ventanas solo vale si luego se puede traer entero
        def grande():
            poner('XT_G', pars.PDF_TOPE)
            pars.menor('LENR', 'XT_G', 'XT_F')
            pars.y('XT_F', 'XT_SIG', 'XT_SIG')
        pars._si_addr(pars.rango, grande)
    b.while_(c['XT_SIG'], uno)
