"""Fuentes ya leídas, para no releerlas en cada Tf.

Un texto corriente cambia de fuente cientos de veces por página y leer una es
recorrer su diccionario, sus anchos, su codificación y las tablas del programa.
Aquí queda lo que dejó cada lectura (una «foto»: tablas y celdas sueltas) y al
volver a la fuente se repone.  También a qué objeto lleva cada nombre de /Font.

La clave de una foto es el objeto, no dónde se leyó: los comprimidos se copian
en otro sitio en cada página.  Una foto deja de valer si se vacía el búfer de
programas, que es donde apunta.
"""
from puro import ex, igual

FOTOS = 48
MARCO = 1 << 16         # celdas por foto
CABEZA = 16             # clave, época, serie y cuántas entradas tiene cada tabla
SUELTAS = 512           # desde aquí, las tablas
BANCO = 1 << 16         # avances por foto
NOMBRES = 256
POR_NOMBRE = 4
ENTRADAS = 4096         # de cada tabla; con más no hay foto: se relee
PRIMO = 0x9E3779B97F4A7C15
CELDAS = ['FO' + n for n in ('CL', 'EP', 'SE', 'HAY', 'T', 'SIG', 'I', 'V', 'A', 'B', 'SR',
                             'N', 'K', 'RE', 'NO', 'LA')]
VARIAS = 7
CELDAS += ['FON%d' % i for i in range(VARIAS)]


class Fotos:
    """`base`: índice en la arena; `fijas`: (índice, celdas); `varias`:
    (índice, celdas por entrada, entradas como mucho)."""

    def __init__(self, e, base, fijas, varias):
        varias = [(t, k, min(n, ENTRADAS)) for t, k, n in varias]
        self.e, self.base, self.fijas, self.varias = e, base, fijas, varias
        assert len(varias) == VARIAS
        self.nombres = base + FOTOS * MARCO
        self.FIN = self.nombres + NOMBRES * POR_NOMBRE
        assert (SUELTAS + sum(n for _, n in fijas)
                + sum(k * n for _, k, n in varias)) <= MARCO

    def _copia(self, guarda, tabla, dentro, n):
        """n celdas entre la tabla (índice) y la foto (desplazamiento)"""
        e = self.e
        de, a = 'FOA', 'FOB'
        if guarda:
            de, a = a, de
        # FOA está en la foto y FOB en la tabla
        e.pon('FOA', e.FOI + dentro)
        e.pon('FOB', ex(tabla))
        e.pon('FON', n)
        de, a = getattr(e, de), getattr(e, a)

        def cuatro():
            for k in range(4):
                e.escribe(a + k, e.lee(de + k))
            e.pon('FOA', e.FOA + 4)
            e.pon('FOB', e.FOB + 4)
            e.pon('FON', e.FON - 4)
        e.mientras(3 < e.FON, cuatro)

        def una():
            e.escribe(a, e.lee(de))
            e.pon('FOA', e.FOA + 1)
            e.pon('FOB', e.FOB + 1)
            e.pon('FON', e.FON - 1)
        e.mientras(e.FON, una)

    def _tablas(self, guarda):
        e, d = self.e, SUELTAS
        for tabla, n in self.fijas:
            self._copia(guarda, tabla, d, ex(n))
            d += n
        for i, (tabla, k, n) in enumerate(self.varias):
            cuantas = getattr(e, 'FON%d' % i)
            e.si(cuantas, lambda: self._copia(guarda, tabla, d, cuantas * k))
            d += k * n

    def busca(self):
        """FOHAY = hay foto de FOCL que valga; si la hay, repone las tablas y
        deja FOI en la primera celda suelta y FOT en su número."""
        e = self.e
        e.pon('FOHAY', 0)
        e.pon('FOK', 0)
        e.pon('FOI', self.base)

        def mira():
            def suya():
                e.pon('FOV', e.lee(e.FOI + 2))
                e.pon('FOHAY', igual(e.lee(e.FOI + 1), e.FOEP)
                      * (igual(e.FOV, 0) + igual(e.FOV, e.FOSR)))
                e.si(e.FOHAY, lambda: (e.pon('FOT', e.FOK), e.pon('FOB', e.FOI)))
            e.pon('FOV', e.lee(e.FOI))
            e.si(igual(e.FOV, e.FOCL), suya)
            e.pon('FOK', e.FOK + 1)
            e.pon('FOI', e.FOI + MARCO)
        e.mientras(ex(e.FOK) < ex(FOTOS) - e.FOHAY * FOTOS, mira)

        def repone():
            e.pon('FOI', e.FOB)
            for i in range(VARIAS):
                e.pon('FON%d' % i, e.lee(e.FOI + 3 + i))
            self._tablas(False)
            e.pon('FOI', e.FOI + CABEZA)
        e.si(e.FOHAY, repone)

    # --- claves; una posición del fichero va tal cual, más uno ---
    def clave_copia(self):
        """FOCL = la del objeto FOV del flujo de objetos FOCL"""
        e = self.e
        e.pon('FOCL', e.FOCL * (1 << 24) + e.FOV + (1 << 62))

    def clave_suelta(self):
        """FOCL = la de lo que está en FOCL, solo en esta página"""
        e = self.e
        e.pon('FOCL', e.FOSR * (1 << 36) + e.FOCL + (1 << 61))

    def pagina(self):
        self.e.pon('FOSR', self.e.FOSR + 1)

    def para_siempre(self):
        self.e.pon('FOSE', 0)

    def para_esta_pagina(self):
        self.e.pon('FOSE', self.e.FOSR)

    def banco(self):
        self.e.pon('FOV', self.e.FOT * BANCO)

    def hueco(self):
        """FOT = la foto que se va a hacer; la que hubiera ya no vale."""
        e = self.e
        e.pon('FOT', e.FOSIG)
        e.pon('FOSIG', e.FOSIG + 1)
        e.si(igual(e.FOSIG, FOTOS), lambda: e.pon('FOSIG', 0))
        e.escribe(e.FOT * MARCO + self.base, 0)

    def guarda(self):
        """Foto FOT de FOCL, con FON0.. entradas en cada tabla que varía; vale
        para cualquier página si FOSE es 0.  Deja FOI en la primera suelta."""
        e = self.e
        e.pon('FOI', e.FOT * MARCO + self.base)
        e.pon('FOK', sum((ex(n) < getattr(e, 'FON%d' % i)
                          for i, (_, _, n) in enumerate(self.varias)), ex(0)))
        e.si(e.FOK, lambda: [e.pon(n, 0) for n in ['FOCL'] + [
            'FON%d' % i for i in range(VARIAS)]])
        for k, n in enumerate(['FOCL', 'FOEP', 'FOSE']
                              + ['FON%d' % i for i in range(VARIAS)]):
            e.escribe(e.FOI + k, getattr(e, n))
        self._tablas(True)
        e.pon('FOI', e.FOI + CABEZA)

    def deja(self):
        e = self.e
        e.escribe(e.FOI, e.FOV)
        e.pon('FOI', e.FOI + 1)

    def toma(self):
        e = self.e
        e.pon('FOV', e.lee(e.FOI))
        e.pon('FOI', e.FOI + 1)

    # --- nombre de /Font -> objeto, solo en la página en curso ---
    def _sitio(self):
        e = self.e
        e.pon('FOK', ((e.FORE * 31 + e.FONO) * 31 + e.FOLA) * PRIMO)
        e.pon('FOK', e.FOK // (1 << 40) % NOMBRES * POR_NOMBRE + self.nombres)

    def nombre_busca(self):
        """FOV = objeto del nombre FONO, de FOLA letras, en los recursos FORE;
        0 si no se sabe."""
        e = self.e
        self._sitio()
        e.pon('FOV', 0)
        e.si(igual(e.lee(e.FOK), e.FOSR * (1 << 40) + e.FORE)
             * igual(e.lee(e.FOK + 1), e.FONO) * igual(e.lee(e.FOK + 2), e.FOLA),
             lambda: e.pon('FOV', e.lee(e.FOK + 3)))

    def nombre_guarda(self):
        e = self.e
        self._sitio()
        for k, v in enumerate((e.FOSR * (1 << 40) + e.FORE, e.FONO, e.FOLA, e.FOV)):
            e.escribe(e.FOK + k, v)
