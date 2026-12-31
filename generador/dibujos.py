"""Dibujos de las letras Type3, ya localizados y descomprimidos.

Una letra así es un trocito de contenido con su nombre: hay que buscarla en la
codificación, luego en /CharProcs, luego en el fichero, y descomprimirla.  En un
PDF viejo de TeX son todas, tres mil por página.  Aquí queda el resultado, y las
siguientes veces solo se copia a donde iba a acabar.  Vale para la página en curso.
"""
from puro import ex, igual

ENTRADAS = 1024
CAMPOS = 5              # clave, página y época, objeto, largo y sitio
RESERVA = 1 << 18
LARGO = 1 << 13         # los más largos no se guardan
PRIMO = 0x9E3779B97F4A7C15
CELDAS = ['GT' + n for n in ('CL', 'PA', 'EP', 'OB', 'LE', 'CA', 'DS', 'I', 'S', 'US',
                             'A', 'B', 'N', 'HAY')]


class Dibujos:
    """`base`: índice en la arena; `form`: el del búfer de los formularios"""

    def __init__(self, e, base, form):
        self.e, self.tabla, self.form = e, base, form
        self.datos = base + ENTRADAS * CAMPOS
        self.FIN = self.datos + RESERVA

    def _copia(self):
        """GTLE celdas de GTA a GTB"""
        e = self.e
        e.pon('GTN', e.GTLE)

        def pasa(n):
            for k in range(n):
                e.escribe(e.GTB + k, e.lee(e.GTA + k))
            for c in ('GTA', 'GTB'):
                e.pon(c, getattr(e, c) + n)
            e.pon('GTN', e.GTN - n)
        e.mientras(3 < e.GTN, lambda: pasa(4))
        e.mientras(e.GTN, lambda: pasa(1))

    def busca(self):
        """GTHAY = se sabe el dibujo GTCL (fuente * 256 + letra) y cabe en GTCA.
        Queda en el octeto GTDS de los formularios: GTLE octetos, del objeto GTOB."""
        e = self.e
        e.pon('GTCL', e.GTCL + 1)
        e.pon('GTPA', e.FOSR * (1 << 24) + e.GTEP)
        e.pon('GTI', e.GTCL * PRIMO)
        e.pon('GTI', e.GTI // (1 << 40) % ENTRADAS * CAMPOS + self.tabla)
        e.pon('GTHAY', igual(e.lee(e.GTI), e.GTCL) * igual(e.lee(e.GTI + 1), e.GTPA))

        def esta():
            e.pon('GTLE', e.lee(e.GTI + 3))
            e.pon('GTHAY', e.GTLE <= e.GTCA)
        e.si(e.GTHAY, esta)

        def toma():
            e.pon('GTOB', e.lee(e.GTI + 2))
            e.pon('GTA', e.lee(e.GTI + 4))
            e.pon('GTB', e.GTDS + self.form)
            self._copia()
        e.si(e.GTHAY, toma)

    def guarda(self):
        """El que se buscaba ya está ahí: GTLE octetos, del objeto GTOB"""
        e = self.e

        def cabe():
            def lleno():
                e.pon('GTUS', 0)
                e.pon('GTEP', (e.GTEP + 1) % (1 << 24))
                e.pon('GTPA', e.FOSR * (1 << 24) + e.GTEP)
            e.si(ex(RESERVA) < e.GTUS + e.GTLE, lleno)
            e.pon('GTB', e.GTUS + self.datos)
            for k, v in enumerate((e.GTCL, e.GTPA, e.GTOB, e.GTLE, e.GTB)):
                e.escribe(e.GTI + k, v)
            e.pon('GTA', e.GTDS + self.form)
            e.pon('GTUS', e.GTUS + e.GTLE)
            self._copia()
        e.si(e.GTLE < LARGO, cabe)
