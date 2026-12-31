"""Lo que ya se sabe y no hace falta volver a mirar.

Una tabla de clave a valor: qué da cada condición de capas (/OCMD o /VE) ya
evaluada, y qué contenidos de página son solo blancos.  Lo apuntado no se quita
nunca: quien relee un contenido desde el principio cuenta con que se decida igual.
Y un vistazo a los blancos del trozo de contenido recién leído.
"""
from puro import ex, igual

ENTRADAS = 1 << 13
PRUEBAS = 8
PRIMO = 0x9E3779B97F4A7C15
CELDAS = ['MM' + n for n in ('CL', 'T', 'V', 'I', 'N', 'Q', 'A', 'Z', 'C')]
# lo que se saca del diccionario de un formulario, por /Resources y nombre
FORMAS = 64
FORMA_CLAVE = ('FORM_CURRES', 'NAME_HASH', 'NAME_LEN')
FORMA_DATOS = (
    ['FORM_' + n for n in ('OK', 'OK2', 'OBJ', 'OFF', 'RESPOS', 'OCULTO',
                           'BBOX_OK', 'GRUPO_S', 'GRUPO_I', 'GRUPO_K', 'GRUPO_CS')]
    + ['MAT%s%d' % (c, i) for c in 'SMV' for i in range(6)]
    + ['BBOX_%s%d' % (c, i) for c in 'SMV' for i in range(4)])
FICHA = len(FORMA_CLAVE) + len(FORMA_DATOS)
CELDAS += ['MF%d' % i for i in range(FICHA)]
# tipos de clave
CAPA, CAPA_DIRECTA, EXPRESION, BLANCOS = range(1, 5)


class Memo:
    def __init__(self, e, base, trozo):
        self.e, self.tabla, self.trozo = e, base, trozo
        self.formas = base + 2 * (ENTRADAS + PRUEBAS)
        self.FIN = self.formas + FORMAS * FICHA

    def _sitio(self):
        """MMI = la entrada de (MMT, MMCL), o la libre donde iría; MMQ = 0: ni eso"""
        e = self.e
        e.pon('MMQ', e.MMCL * 8 + e.MMT)
        e.pon('MMI', e.MMQ * PRIMO)
        e.pon('MMI', e.MMI // (1 << 40) % ENTRADAS * 2 + self.tabla)
        e.pon('MMN', PRUEBAS)

        def una():
            e.pon('MMC', e.lee(e.MMI))
            e.pon('MMN', e.MMN - 1)
            e.si(igual(e.MMC, 0) + igual(e.MMC, e.MMQ), lambda: e.pon('MMN', 0),
                 lambda: e.si(e.MMN, lambda: e.pon('MMI', e.MMI + 2),
                              lambda: e.pon('MMQ', 0)))
        e.mientras(e.MMN, una)

    def busca(self):
        """MMV = valor + 1, o 0 si no se sabe"""
        e = self.e
        self._sitio()
        e.pon('MMV', 0)
        e.si(e.MMQ, lambda: e.pon('MMV', e.lee(e.MMI + 1)))

    def apunta(self):
        e = self.e
        self._sitio()
        e.si(e.MMQ, lambda: (e.escribe(e.MMI, e.MMQ),
                             e.escribe(e.MMI + 1, e.MMV + 1)))

    def _forma(self):
        e = self.e
        e.pon('MMI', ((e.MF0 * PRIMO + e.MF1) * PRIMO + e.MF2) * PRIMO)
        e.pon('MMI', e.MMI // (1 << 40) % FORMAS * FICHA + self.formas)

    def forma_busca(self):
        """MMV = 1 si está la de MF0..MF2, y sus datos en las demás"""
        e = self.e
        self._forma()
        e.pon('MMV', 0 < e.MF0)
        for k in range(len(FORMA_CLAVE)):
            e.pon('MMV', e.MMV * igual(e.lee(e.MMI + k), getattr(e, 'MF%d' % k)))
        e.si(e.MMV, lambda: [e.pon('MF%d' % k, e.lee(e.MMI + k))
                             for k in range(len(FORMA_CLAVE), FICHA)] and None)

    def forma_apunta(self):
        self._forma()
        for k in range(FICHA):
            self.e.escribe(self.e.MMI + k, getattr(self.e, 'MF%d' % k))

    def blancos(self):
        """MMA pasa al primer octeto del trozo que no es un blanco, o a MMZ"""
        e = self.e
        e.pon('MMV', 1)

        def uno():
            e.pon('MMC', e.lee(e.MMA + self.trozo))

            def otro():
                e.pon('MMV', 0)
                for k in (0, 9, 10, 12, 13):
                    e.si(igual(e.MMC, k), lambda: e.pon('MMV', 1))
            e.si(1 - igual(e.MMC, 32), otro)
            e.si(e.MMV, lambda: e.pon('MMA', e.MMA + 1))
        e.mientras((e.MMA < e.MMZ) * e.MMV, uno)
