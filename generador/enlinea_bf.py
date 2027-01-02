"""Imágenes en línea: `BI diccionario ID datos EI` (ISO 32000-2, 8.9.7).

Autómata que recibe el contenido octeto a octeto desde que se ha visto `BI`.  El
diccionario se copia, con las claves y los filtros abreviados ya enteros, detrás
del fichero (zona de los objetos sacados de flujos), y los datos a una arena.  Lo
demás es de imagen_do.py, que los lee como los de cualquier otra imagen:

    ILPIDE = 1   diccionario completo; hay que llamar a `il_mide`
    ILPIDE = 2   datos completos; se puede pintar

Cada llamada gasta lo que pueda del trozo de contenido que hay en la cinta.  Dónde
acaban los datos lo dice su medida, si van sin filtro, o el propio flujo, si son
Flate: `Salta` lo recorre sin sacar nada.  En los demás se busca un EI que no lleve
detrás más datos.

Se emite con el emisor del pintor.
"""
import bodega
import infla
from puro import ex, igual

DIC = 6144              # octetos del diccionario, con su paleta
DATOS = 400_000         # octetos codificados; los demás, a lo que quede de la bodega
VISTA = 10              # los que se miran detrás de un EI

CELDAS = [
    'ILC',              # octeto que llega
    'ILEST',            # 0 nada, 1 diccionario, 2 datos, 3 a por el EI
    'ILPIDE', 'ILFIN',  # 1 al consumir el EI
    'ILAUX',            # sitio del diccionario
    'ILN', 'ILTIP', 'ILNOM', 'ILLAR', 'ILINI', 'ILPAR', 'ILESC', 'ILCOM', 'ILD',
    'ILQ', 'ILTGT', 'ILMOD', 'ILCR', 'ILM', 'ILVAL', 'ILLEN', 'ILNET', 'ILNO',
    'ILCF',             # el filtro, y en RunLengthDecode lo que queda de tramo
    'ILB', 'ILR',       # entra: índice del octeto que sigue y cuántos quedan
    'ILBI', 'ILL',      # el primero; sale: los gastados
    'ILORG',            # entra: lo que ocupa el PDF en la bodega
    'ILTOPE',           # octetos que caben
    'ILGRA',            # la bodega está cogida
    'ILFAL', 'ILK', 'ILBIEN',
    'ILTOCA',           # el ILEST de esta vuelta
]
FUERA = ('ILC', 'ILAUX', 'ILB', 'ILR', 'ILBI', 'ILL', 'ILORG')

# Tabla 91 y tabla 92: abreviaturas.  Las de los espacios de color y la de
# /Interpolate (que no se usa) se quedan como están.
ENTEROS = {
    b'BPC': b'BitsPerComponent', b'CS': b'ColorSpace', b'D': b'Decode',
    b'DP': b'DecodeParms', b'F': b'Filter', b'H': b'Height', b'IM': b'ImageMask',
    b'W': b'Width', b'L': b'Length',
    b'AHx': b'ASCIIHexDecode', b'A85': b'ASCII85Decode', b'LZW': b'LZWDecode',
    b'Fl': b'FlateDecode', b'RL': b'RunLengthDecode', b'CCF': b'CCITTFaxDecode',
    b'DCT': b'DCTDecode'}


def _num(s):
    return int.from_bytes(s, 'big')


class Salta(infla.Infla):
    """Recorre un flujo que llega a trozos hasta donde acaba, sin descomprimirlo"""
    VENTANA = len(infla.ESTADO)     # en su sitio, el estado propio
    TAM = infla.Infla.TAM - infla.VENTANA + VENTANA

    def _mio(self, guarda):
        for k, n in enumerate(infla.ESTADO):
            if guarda:
                self.e.escribe(self.VEN + k, getattr(self.e, n))
            else:
                self.e.pon(n, self.e.lee(self.VEN + k))

    def empieza(self):
        self.guarda()
        self.inicia()
        self._mio(True)
        self.repone()

    def sigue(self):
        """Gasta de ILB; deja en ILK los octetos y ILBIEN = 1 si ha acabado bien,
        2 si estaba mal, y en ILFAL los que ha leído de más"""
        e = self.e
        self.guarda()
        self._mio(False)
        e.pon('ZLIN', e.ILB)
        e.pon('ZLRE', e.ILR)
        e.pon('ZLUS', 0)
        e.pon('ZLQ', 1)
        e.pon('ZLVA', 1)
        e.pon('ILBIEN', 0)
        pasos = {infla.CABECERA: self._cabecera, infla.BLOQUE: self._bloque,
                 infla.SIMBOLOS: self._simbolos, infla.CRUDO: self._crudo,
                 infla.LARGOS_CL: self._largos_cl, infla.LARGOS: self._largos}

        def vuelta():
            self._llena()

            def paso():
                e.pon('ZLPA', e.ZLFA)
                for k, f in pasos.items():
                    e.si(igual(e.ZLPA, k), f)
                e.si(igual(e.ZLFA, infla.FIN), lambda: e.pon('ZLVA', 0))
            e.si(e.ZLAV < 49, lambda: e.pon('ZLVA', 0), paso)
        e.mientras(e.ZLVA, vuelta)
        e.pon('ILK', e.ZLUS)
        e.pon('ILFAL', e.ZLAV // 8)
        e.si(igual(e.ZLFA, infla.FIN) * (1 - e.ILBIEN),
             lambda: e.pon('ILBIEN', 2))
        self._mio(True)
        self.repone()

    def _llena(self):
        e = self.e
        e.mientras((e.ZLAV < 49) * (0 < e.ZLRE), lambda: (
            e.pon('ZLAC', e.ZLAC + e.lee(e.ZLIN) * e.lee(e.ZLAV + self.POT)),
            e.pon('ZLAV', e.ZLAV + 8), e.pon('ZLIN', e.ZLIN + 1),
            e.pon('ZLRE', e.ZLRE - 1), e.pon('ZLUS', e.ZLUS + 1)))

    def _fin_de_bloque(self):
        super()._fin_de_bloque()
        self.e.si(self.e.ZLBF, lambda: self.e.pon('ILBIEN', 1))

    def _crudo(self):
        e = self.e
        e.mientras((0 < e.ZLLE) * (7 < e.ZLAV), lambda: (
            self._gasta(8), e.pon('ZLLE', e.ZLLE - 1), e.pon('ZLW', e.ZLW + 1)))
        e.pon('ZLK', e.ZLLE)
        e.si(e.ZLRE < e.ZLK, lambda: e.pon('ZLK', e.ZLRE))
        for n, s in (('IN', 1), ('US', 1), ('W', 1), ('RE', 0), ('LE', 0)):
            v = getattr(e, 'ZL' + n)
            e.pon('ZL' + n, v + e.ZLK if s else v - e.ZLK)
        e.si(e.ZLLE < 1, self._fin_de_bloque)

    def _simbolos(self):
        """ZLW cuenta lo que habría salido: una copia no puede venir de antes"""
        e = self.e

        def para():
            e.pon('ZLPA', 0)

        def mal():
            e.pon('ZLFA', infla.FIN)
            para()

        def extra(d):
            e.pon('ZLX', e.ZLE // 64 % 16)
            e.pon(d, e.ZLE // 1024 + e.ZLAC % e.lee(e.ZLX + self.POT))
            self._gasta_var(e.ZLX)

        def largo():
            extra('ZLLE')
            self._simbolo(self.DD)

            def distancia():
                extra('ZLD')
                e.si(e.ZLW < e.ZLD, mal)
                e.pon('ZLW', e.ZLW + e.ZLLE)
            e.si(igual(e.ZLE // 16 % 4, infla.LARGO), distancia, mal)
            e.pon('ZLLE', 0)

        def otro():
            self._simbolo(self.LL)
            e.pon('ZLV', e.ZLE // 16 % 4)

            def raro():
                e.si(igual(e.ZLV, infla.LARGO), largo)
                e.si(igual(e.ZLV, infla.FIN_BLOQUE), lambda: (
                    self._fin_de_bloque(), para()))
                e.si(igual(e.ZLV, infla.MAL), mal)
            e.si(e.ZLV, raro, lambda: e.pon('ZLW', e.ZLW + 1))
        e.pon('ZLPA', 1)
        e.mientras(e.ZLPA, lambda: (
            self._llena(), e.si(e.ZLAV < 49, para, otro)))
        # `sigue` mira la fase con ZLPA: que no case con las que quedan
        e.pon('ZLPA', infla.FIN)


class EnLinea:
    def __init__(self, e, datos, bodega, salta):
        self.e, self.DAT, self.BOD, self.salta = e, datos, bodega, salta

    def il_empieza(self):
        """ILAUX ya puesto"""
        e = self.e
        for n in CELDAS:
            if n not in FUERA:
                e.pon(n, 0)
        e.pon('ILTOPE', DATOS)
        e.si(e.ILORG < bodega.MAX, lambda: e.pon(
            'ILTOPE', ex(DATOS + bodega.MAX) - e.ILORG))
        e.pon('ILGRA', 1)       # que nadie la llene a medias
        e.pon('ILEST', 1)
        self._pon(b'<<')

    def _pon(self, cadena):
        """Añade al diccionario octetos o una expresión; llevan +1"""
        e = self.e
        for ch in cadena if isinstance(cadena, bytes) else [cadena]:
            e.escribe(e.ILAUX + e.ILN, ch + 1)
            e.pon('ILN', e.ILN + 1)

    def il_paso(self):
        """ILC y lo que siga, hasta que haya algo que pedir"""
        e = self.e
        e.pon('ILFIN', 0)
        e.pon('ILPIDE', 0)
        e.pon('ILBI', e.ILB)

        def uno():
            e.pon('ILTOCA', e.ILEST)
            e.si(igual(e.ILTOCA, 1), self._diccionario)
            e.si(igual(e.ILTOCA, 2), self._datos)
            e.si(igual(e.ILTOCA, 3), self._final)
            e.si(igual(e.ILTOCA, 4), self._suma)
        uno()
        e.mientras((0 < e.ILEST) * (1 - (0 < e.ILPIDE)) * (0 < e.ILR), lambda: (
            e.pon('ILC', e.lee(e.ILB)), e.pon('ILB', e.ILB + 1),
            e.pon('ILR', e.ILR - 1), uno()))
        e.pon('ILL', e.ILB - e.ILBI)

    def _blanco(self):
        c = self.e.ILC
        return (c < 33) * (igual(c, 0) + igual(c, 9) + igual(c, 10)
                           + igual(c, 12) + igual(c, 13) + igual(c, 32))

    # --- diccionario ---
    def _diccionario(self):
        e = self.e

        def cadena():
            self._pon(e.ILC)
            e.si(e.ILESC, lambda: e.pon('ILESC', 0), lambda: (
                e.pon('ILESC', igual(e.ILC, 92)),
                e.pon('ILPAR', e.ILPAR + igual(e.ILC, 40)
                      - igual(e.ILC, 41))))

        def comentario():
            e.si(igual(e.ILC, 10) + igual(e.ILC, 13), lambda: e.pon('ILCOM', 0))

        def suelto():
            e.pon('ILD', self._blanco() + sum(
                (igual(e.ILC, d) for d in b'/[]<>()%{}'[1:]), igual(e.ILC, 47)))
            e.si(e.ILD, delimitador, letra)

        def letra():
            e.si(igual(e.ILTIP, 0), lambda: (
                e.pon('ILTIP', 2), e.pon('ILNOM', 0), e.pon('ILLAR', 0)))
            e.si(e.ILLAR < 4, lambda: (
                e.pon('ILNOM', e.ILNOM * 256 + e.ILC),
                e.pon('ILLAR', e.ILLAR + 1)))
            self._pon(e.ILC)

        def delimitador():
            e.si(igual(e.ILTIP, 1) * (e.ILLAR < 4), nombre)
            e.si(igual(e.ILTIP, 2) * igual(e.ILNOM, _num(b'ID')), datos, sigue)

        def nombre():
            for corto, largo in ENTEROS.items():
                e.si(igual(e.ILNOM, _num(corto)), lambda largo=largo: (
                    e.pon('ILN', e.ILINI + 1), self._pon(largo)))

        def datos():
            e.pon('ILN', e.ILN - 2)
            self._pon(b' >> ')
            e.pon('ILCR', igual(e.ILC, 13))
            e.pon('ILEST', 2)
            e.pon('ILPIDE', 1)

        def sigue():
            e.pon('ILTIP', igual(e.ILC, 47))
            e.pon('ILNOM', 0)
            e.pon('ILLAR', 0)
            e.pon('ILINI', e.ILN)
            e.pon('ILPAR', igual(e.ILC, 40))
            e.pon('ILCOM', igual(e.ILC, 37))
            # de varios blancos seguidos basta uno
            e.pon('ILD', self._blanco())
            e.si(e.ILD, lambda: e.pon(
                'ILD', e.lee(e.ILAUX + e.ILN - 1) < 34))
            e.si((1 - e.ILCOM) * (1 - e.ILD), lambda: self._pon(e.ILC))
        e.si(e.ILPAR, cadena, lambda: e.si(e.ILCOM, comentario, suelto))
        # uno que no cabe se corta: lo que falte, faltará
        e.si(ex(DIC - 40) < e.ILN, lambda: e.pon('ILN', DIC - 40))

    def il_mide(self):
        """Con IMW, IMH, IMNC, IMBPC, ILNET (filtros), ILLEN (/Length) e ILVAL
        (0: no se va a pintar) decide cómo se sabrá dónde acaban los datos"""
        e = self.e
        e.pon('ILMOD', 1)
        e.pon('ILM', 1)
        e.pon('ILQ', 0)
        e.si((ex(1 << 20) < e.IMW) + (ex(1 << 20) < e.IMH),
             lambda: e.pon('ILVAL', 0))

        def medida():
            e.si(e.ILNET, lambda: e.pon('ILTGT', e.ILLEN), lambda: e.pon(
                'ILTGT', (e.IMW * e.IMNC * e.IMBPC + 7) // 8 * e.IMH))
            e.pon('ILMOD', igual(e.ILTGT, 0))
            # RunLengthDecode lleva su propia marca de fin
            e.si(igual(e.ILNET, 1) * igual(e.ILCF, 4), lambda: (
                e.pon('ILMOD', 2), e.pon('ILCF', 0)))
        e.si(e.ILVAL, medida)
        e.si(igual(e.ILNET, 1) * igual(e.ILCF, 1), lambda: (
            e.pon('ILMOD', 3), self.salta.empieza()))

    # --- datos ---
    def _apunta(self, v):
        """Uno más, con su +1"""
        e = self.e
        e.si(e.ILQ < DATOS, lambda: e.escribe(e.ILQ + self.DAT, v),
             lambda: e.si(e.ILQ < e.ILTOPE, lambda: e.escribe(
                 e.ILQ + e.ILORG + (self.BOD - DATOS), v),
                 lambda: e.pon('ILVAL', 0)))
        e.pon('ILQ', e.ILQ + 1)

    def _flate(self):
        """Desde ILC mismo, que es el de antes de ILB"""
        e = self.e
        e.pon('ILB', e.ILB - 1)
        e.pon('ILR', e.ILR + 1)
        self.salta.sigue()
        e.pon('ILR', e.ILR - e.ILK)
        e.mientras(e.ILK, lambda: (
            self._apunta(e.lee(e.ILB) + 1), e.pon('ILB', e.ILB + 1),
            e.pon('ILK', e.ILK - 1)))

        def acabado():
            # lo leído de más se devuelve, si es de este trozo; si no, ya se
            # sabe que es de la suma
            e.pon('ILK', e.ILB - e.ILBI)
            e.si(e.ILFAL < e.ILK, lambda: e.pon('ILK', e.ILFAL))
            e.pon('ILB', e.ILB - e.ILK)
            e.pon('ILR', e.ILR + e.ILK)
            e.pon('ILQ', e.ILQ - e.ILK)
            e.pon('ILK', e.ILFAL - e.ILK)

            def bien():
                e.pon('ILEST', 4)
                e.pon('ILM', 5 < e.ILK)
                e.pon('ILFAL', 0)
                e.si(e.ILK < 4, lambda: e.pon('ILFAL', 4 - e.ILK),
                     lambda: e.pon('ILEST', 3))
            e.pon('ILM', 0)
            e.si(igual(e.ILBIEN, 1), bien, lambda: e.pon('ILMOD', 1))
        e.si(e.ILBIEN, acabado)

    def _suma(self):
        """Los cuatro octetos de Adler-32, que alguno se deja: entonces ya
        viene el EI"""
        e = self.e
        e.pon('ILD', self._blanco())
        e.si(e.ILD * igual(e.ILM, 3), self._acaba, lambda: (
            e.pon('ILM', e.ILD + (1 - e.ILD) * (
                igual(e.ILC, 69) * igual(e.ILM, 1) * 2
                + igual(e.ILC, 73) * igual(e.ILM, 2) * 3)),
            e.si(e.ILFAL, lambda: e.pon('ILFAL', e.ILFAL - 1)),
            e.si((e.ILFAL < 1) * (e.ILM < 2), lambda: (
                e.pon('ILM', 0), e.pon('ILEST', 3)))))

    def _hay_mas_datos(self):
        """ILK = 1 si lo que viene no puede ser contenido"""
        e = self.e
        e.pon('ILK', 0)
        e.pon('ILFAL', 0)

        def mira():
            e.pon('ILD', e.lee(e.ILB + e.ILFAL))
            e.pon('ILFAL', e.ILFAL + 1)
            e.si((ex(126) < e.ILD) + (e.ILD < 32) * (1 - (
                igual(e.ILD, 0) + igual(e.ILD, 9) + igual(e.ILD, 10)
                + igual(e.ILD, 12) + igual(e.ILD, 13))),
                lambda: e.pon('ILK', 1))
            # una cadena o un comentario pueden llevar cualquier cosa
            e.si(igual(e.ILD, 40) + igual(e.ILD, 37) + e.ILK,
                 lambda: e.pon('ILFAL', VISTA))
        e.mientras((e.ILFAL < VISTA) * (e.ILFAL < e.ILR), mira)

    def _datos(self):
        e = self.e

        def octeto():
            e.si(igual(e.ILMOD, 3), self._flate, suelto)

        def suelto():
            self._apunta(e.ILC + 1)
            e.si(e.ILMOD, lambda: e.si(
                igual(e.ILMOD, 2), tramo, busca), lambda: e.si(
                igual(e.ILQ, e.ILTGT), lambda: (e.pon('ILEST', 3),
                                                e.pon('ILM', 0))))

        def acabado():
            e.pon('ILEST', 3)
            e.pon('ILM', 0)

        def tramo():
            def cabeza():
                e.si(e.ILC < 128, lambda: e.pon('ILCF', e.ILC + 1),
                     lambda: e.si(igual(e.ILC, 128), acabado,
                                  lambda: e.pon('ILCF', 1)))
            e.si(e.ILCF, lambda: e.pon('ILCF', e.ILCF - 1), cabeza)

        def busca():
            """El filtro no se sabe dónde acaba: un EI entre blancos.  Detrás
            de un fax o de `~>` vale también pegado a los datos"""
            e.pon('ILD', self._blanco())

            def blanco():
                e.pon('ILK', 1)
                e.si(igual(e.ILM, 3) + igual(e.ILM, 5), self._hay_mas_datos)
                e.si(e.ILK, lambda: e.pon('ILM', 1), lambda: (
                    e.pon('ILQ', e.ILQ - 3 - igual(e.ILM, 3)), self._acaba()))

            def otro():
                e.pon('ILD', igual(e.ILM, 6) + igual(e.ILCF, 7))
                e.pon('ILD', igual(e.ILC, 69) * (
                    igual(e.ILM, 1) * 2 + (1 - igual(e.ILM, 1)) * (0 < e.ILD) * 4))
                e.si(e.ILD, lambda: e.pon('ILM', e.ILD), lambda: e.pon(
                    'ILM', igual(e.ILC, 73) * (
                        igual(e.ILM, 2) * 3 + igual(e.ILM, 4) * 5)
                    + igual(e.ILC, 62) * 6))
            e.si(e.ILD, blanco, otro)
        # tras `ID` va un blanco; si es CR LF, son dos octetos
        e.pon('ILNO', e.ILCR * igual(e.ILC, 10))
        e.pon('ILCR', 0)
        e.si(1 - e.ILNO, octeto)

    def _acaba(self):
        e = self.e
        e.pon('ILEST', 0)
        e.pon('ILFIN', 1)
        e.pon('ILGRA', ex(DATOS) < e.ILQ)
        e.pon('ILPIDE', e.ILVAL * (0 < e.ILQ) * 2)

    def _final(self):
        e = self.e
        e.si(e.ILM * igual(e.ILC, 73), self._acaba,
             lambda: e.pon('ILM', igual(e.ILC, 69)))
