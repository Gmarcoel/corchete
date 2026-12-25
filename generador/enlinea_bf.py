"""Imágenes en línea: `BI diccionario ID datos EI` (ISO 32000-2, 8.9.7).

Autómata que recibe el contenido octeto a octeto desde que se ha visto `BI`.  El
diccionario se copia, con las claves y los filtros abreviados ya enteros, detrás
del fichero (zona de los objetos sacados de flujos), y los datos a una arena.  Lo
demás es de imagen_do.py, que los lee como los de cualquier otra imagen:

    ILPIDE = 1   diccionario completo; hay que llamar a `il_mide`
    ILPIDE = 2   datos completos; se puede pintar

Se emite con el emisor del pintor.
"""
from puro import ex, igual

DIC = 6144              # octetos del diccionario, con su paleta
DATOS = 400_000         # octetos codificados

CELDAS = [
    'ILC',              # octeto que llega
    'ILEST',            # 0 nada, 1 diccionario, 2 datos, 3 a por el EI
    'ILPIDE', 'ILFIN',  # 1 al consumir el EI
    'ILAUX',            # sitio del diccionario
    'ILN', 'ILTIP', 'ILNOM', 'ILLAR', 'ILINI', 'ILPAR', 'ILESC', 'ILCOM', 'ILD',
    'ILQ', 'ILTGT', 'ILMOD', 'ILCR', 'ILM', 'ILVAL', 'ILLEN', 'ILNET', 'ILNO',
]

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


class EnLinea:
    def __init__(self, e, datos):
        self.e, self.DAT = e, datos

    def il_empieza(self):
        """ILAUX ya puesto"""
        e = self.e
        for n in CELDAS:
            if n not in ('ILC', 'ILAUX'):
                e.pon(n, 0)
        e.pon('ILEST', 1)
        self._pon(b'<<')

    def _pon(self, cadena):
        """Añade al diccionario octetos o una expresión; llevan +1"""
        e = self.e
        for ch in cadena if isinstance(cadena, bytes) else [cadena]:
            e.escribe(e.ILAUX + e.ILN, ch + 1)
            e.pon('ILN', e.ILN + 1)

    def il_paso(self):
        e = self.e
        e.pon('ILFIN', 0)
        e.pon('ILPIDE', 0)
        e.pon('ILD', e.ILEST)
        e.si(igual(e.ILD, 1), self._diccionario)
        e.si(igual(e.ILD, 2), self._datos)
        e.si(igual(e.ILD, 3), self._final)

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
            e.si(1 - e.ILCOM, lambda: self._pon(e.ILC))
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
        e.si(e.ILVAL, medida)

    # --- datos ---
    def _datos(self):
        e = self.e

        def octeto():
            e.si(e.ILQ < DATOS, lambda: e.escribe(e.ILQ + self.DAT, e.ILC + 1),
                 lambda: e.pon('ILVAL', 0))
            e.pon('ILQ', e.ILQ + 1)
            e.si(e.ILMOD, busca, lambda: e.si(
                igual(e.ILQ, e.ILTGT), lambda: (e.pon('ILEST', 3),
                                                e.pon('ILM', 0))))

        def busca():
            """El filtro no se sabe dónde acaba: un EI entre blancos"""
            e.pon('ILD', self._blanco())

            def blanco():
                e.si(igual(e.ILM, 3), lambda: (
                    e.pon('ILQ', e.ILQ - 4), self._acaba()),
                    lambda: e.pon('ILM', 1))
            e.si(e.ILD, blanco, lambda: e.si(
                igual(e.ILM, 1) * igual(e.ILC, 69), lambda: e.pon('ILM', 2),
                lambda: e.si(igual(e.ILM, 2) * igual(e.ILC, 73),
                             lambda: e.pon('ILM', 3),
                             lambda: e.pon('ILM', 0))))
        # tras `ID` va un blanco; si es CR LF, son dos octetos
        e.pon('ILNO', e.ILCR * igual(e.ILC, 10))
        e.pon('ILCR', 0)
        e.si(1 - e.ILNO, octeto)

    def _acaba(self):
        e = self.e
        e.pon('ILEST', 0)
        e.pon('ILFIN', 1)
        e.pon('ILPIDE', e.ILVAL * (0 < e.ILQ) * 2)

    def _final(self):
        e = self.e
        e.si(e.ILM * igual(e.ILC, 73), self._acaba,
             lambda: e.pon('ILM', igual(e.ILC, 69)))
