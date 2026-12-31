"""CMap predefinidos: de los códigos de GBK, Big5, Shift-JIS, UTF-16... al CID.

Los datos son los de Adobe (cmaps_datos.py, licencia-cmaps.txt).  En el programa
van empaquetados de siete en siete octetos por celda y, la primera vez que una
fuente pide uno, se reparte en una tabla suya: índice del código -> CID.
"""
import base64
import zlib

from puro import ex, igual

NOMBRES = [
    'H', 'V', 'EUC-H', 'EUC-V', '90ms-RKSJ-H', '90ms-RKSJ-V',
    '90msp-RKSJ-H', '90msp-RKSJ-V', '90pv-RKSJ-H', '83pv-RKSJ-H',
    'Add-RKSJ-H', 'Add-RKSJ-V', 'Ext-RKSJ-H', 'Ext-RKSJ-V',
    'UniJIS-UTF16-H', 'UniJIS-UTF16-V', 'UniJIS2004-UTF16-H',
    'UniJIS2004-UTF16-V', 'UniJISX0213-UTF32-H', 'UniJISX0213-UTF32-V',
    'UniJIS-UCS2-H', 'UniJIS-UCS2-V', 'UniJIS-UCS2-HW-H', 'UniJIS-UCS2-HW-V',
    'GB-EUC-H', 'GB-EUC-V', 'GBpc-EUC-H', 'GBpc-EUC-V', 'GBK-EUC-H',
    'GBK-EUC-V', 'GBKp-EUC-H', 'GBKp-EUC-V', 'GBK2K-H', 'GBK2K-V',
    'UniGB-UTF16-H', 'UniGB-UTF16-V', 'UniGB-UCS2-H', 'UniGB-UCS2-V',
    'B5pc-H', 'B5pc-V', 'ETen-B5-H', 'ETen-B5-V', 'ETenms-B5-H',
    'ETenms-B5-V', 'HKscs-B5-H', 'HKscs-B5-V', 'CNS-EUC-H', 'CNS-EUC-V',
    'UniCNS-UTF16-H', 'UniCNS-UTF16-V', 'UniCNS-UCS2-H', 'UniCNS-UCS2-V',
    'KSC-EUC-H', 'KSC-EUC-V', 'KSCpc-EUC-H', 'KSCms-UHC-H', 'KSCms-UHC-V',
    'KSCms-UHC-HW-H', 'KSCms-UHC-HW-V',
    'UniKS-UTF16-H', 'UniKS-UTF16-V', 'UniKS-UCS2-H', 'UniKS-UCS2-V',
]
NUMERO = {n: i + 1 for i, n in enumerate(NOMBRES)}
JUNTOS = 7                      # octetos por celda en el programa
LARGOS = 0x10000                # aquí empiezan los códigos de cuatro octetos
CELDAS = ['CM' + n for n in ('ID', 'COD', 'LEN', 'CID', 'HAY', 'TA', 'I', 'N', 'W',
                             'Q', 'P', 'C', 'V', 'M', 'Y', 'K', 'F', 'HI', 'LO')]


def indice_de(n, c):
    """Sitio en la tabla del código c, de n octetos."""
    if n < 4 or c < 0x30000:
        return c
    hi, lo = c >> 16, c & 0xffff
    if 0xd800 <= hi < 0xdc00:               # UTF-16
        return LARGOS + (hi - 0xd800) * 1024 + lo - 0xdc00
    if hi == 0x8ea1:                        # EUC de Taiwán
        return lo
    if hi == 0x8ea2:
        return LARGOS + lo
    assert 0x8130 <= hi <= 0x8239, hex(c)   # GB 18030
    return (LARGOS + (((hi >> 8) - 0x81) * 10 + (hi & 255) - 0x30) * 1260
            + ((lo >> 8) - 0x81) * 10 + (lo & 255) - 0x30)


class Cmaps:
    """`base`: índice en la arena.  Ahí, dónde empieza la tabla de cada uno (0 si
    no está puesta) y cuánto mide; los empaquetados; y las tablas."""

    def __init__(self, e, base):
        from cmaps_datos import CMAPS
        self.e, self.base = e, base
        self.hijos = {n: {n} for n in NOMBRES}
        self.datos, self.medida = {}, {}
        for n in reversed(NOMBRES):
            padre, tramos, ultimo, paq = CMAPS[n]
            self.medida[n] = ultimo + 1
            d = zlib.decompress(base64.b85decode(paq))
            self.datos[n] = tramos, [
                int.from_bytes(d[i:i + JUNTOS], 'little')
                for i in range(0, len(d), JUNTOS)]
            if padre:
                self.hijos[padre] |= self.hijos[n]
        # la tabla llega hasta donde llegue la de aquel del que sale
        for n in NOMBRES:
            padre = CMAPS[n][0]
            if padre:
                self.medida[n] = max(self.medida[n], self.medida[padre])
        self.medidas = base + len(NOMBRES) + 1
        self.paq = self.medidas + len(NOMBRES) + 1
        self.sitio, p = {}, self.paq + max(len(w) for _, w in
                                           self.datos.values()) + 2
        for n in NOMBRES:
            self.sitio[n] = p
            p += self.medida[n]
        self.FIN = p

    def falta(self):
        """CMHAY = hay que poner la tabla de CMID"""
        e = self.e
        e.pon('CMHAY', 0)
        e.si(e.CMID, lambda: e.pon(
            'CMHAY', igual(e.lee(e.CMID + self.base), 0)))

    def reserva(self):
        """Apunta la tabla de CMID, que empieza en CMTA"""
        e = self.e
        for n in NOMBRES:
            e.si(igual(e.CMID, NUMERO[n]), lambda: (
                e.pon('CMTA', self.sitio[n]), e.pon('CMN', self.medida[n])))
        e.escribe(e.CMID + self.base, e.CMTA)
        e.escribe(e.CMID + self.medidas, e.CMN)

    def lleva(self, n):
        """CMHAY = la tabla de CMID pasa por los tramos del CMap n"""
        e = self.e
        e.pon('CMHAY', 0)
        for h in sorted(NUMERO[x] for x in self.hijos[n]):
            e.si(igual(e.CMID, h), lambda: e.pon('CMHAY', 1))

    def _numero(self):
        """CMV = el siguiente número empaquetado"""
        e = self.e
        e.pon('CMV', 0)
        e.pon('CMM', 1)
        e.pon('CMK', 1)

        def otro():
            def palabra():
                e.pon('CMW', e.lee(e.CMP))
                e.pon('CMP', e.CMP + 1)
                e.pon('CMQ', JUNTOS)
            e.si(igual(e.CMQ, 0), palabra)
            e.pon('CMQ', e.CMQ - 1)
            e.pon('CMY', e.CMW % 256)
            e.pon('CMW', e.CMW // 256)
            e.pon('CMK', 0)
            e.si(127 < e.CMY, lambda: (e.pon('CMK', 1),
                                       e.pon('CMY', e.CMY - 128)))
            e.pon('CMV', e.CMV + e.CMY * e.CMM)
            e.pon('CMM', e.CMM * 128)
        e.mientras(e.CMK, otro)

    def reparte(self, n):
        """Los tramos de n, ya en su sitio, a la tabla CMTA"""
        e = self.e
        e.pon('CMN', self.datos[n][0])
        e.pon('CMP', self.paq)
        e.pon('CMQ', 0)
        e.pon('CMC', 1 << 32)               # el CID que tocaría
        e.pon('CMI', e.CMTA)

        def tramo():
            self._numero()
            e.pon('CMF', e.CMV % 4)
            e.pon('CMI', e.CMI + e.CMV // 4)
            e.pon('CMLEN', 1)
            e.si(e.CMF % 2, lambda: (self._numero(),
                                     e.pon('CMLEN', e.CMV + 2)))

            def borra():
                def una():
                    e.escribe(e.CMI, 0)
                    e.pon('CMI', e.CMI + 1)
                    e.pon('CMLEN', e.CMLEN - 1)
                e.mientras(e.CMLEN, una)

            def pone():
                self._numero()
                e.si(e.CMV % 2, lambda: e.pon('CMC', e.CMC - e.CMV // 2 - 1),
                     lambda: e.pon('CMC', e.CMC + e.CMV // 2))

                def una():
                    e.escribe(e.CMI, e.CMC - (1 << 32))
                    e.pon('CMI', e.CMI + 1)
                    e.pon('CMC', e.CMC + 1)
                    e.pon('CMLEN', e.CMLEN - 1)
                e.mientras(e.CMLEN, una)
            e.si(1 < e.CMF, borra, pone)
            e.pon('CMN', e.CMN - 1)
        e.mientras(e.CMN, tramo)

    def busca(self):
        """CMCID = el del código CMCOD, de CMLEN octetos, en el CMap CMID"""
        e = self.e
        e.pon('CMI', e.CMCOD)

        def largo():
            e.pon('CMHI', e.CMCOD // 65536)
            e.pon('CMLO', e.CMCOD % 65536)
            e.pon('CMI', 1 << 32)
            e.si((0xd7ff < e.CMHI) * (e.CMHI < 0xdc00) * (0xdbff < e.CMLO),
                 lambda: e.pon('CMI', (e.CMHI - 0xd800) * 1024 + e.CMLO
                               + LARGOS - 0xdc00))
            e.si(igual(e.CMHI, 0x8ea1), lambda: e.pon('CMI', e.CMLO))
            e.si(igual(e.CMHI, 0x8ea2), lambda: e.pon('CMI', e.CMLO + LARGOS))
            e.si((0x812f < e.CMHI) * (e.CMHI < 0x823a) * (0x812f < e.CMLO),
                 lambda: e.pon('CMI', (
                     (e.CMHI // 256 - 0x81) * 10 + e.CMHI % 256 - 0x30) * 1260
                     + (e.CMLO // 256 - 0x81) * 10 + e.CMLO % 256 - 0x30
                     + LARGOS))
        e.si((3 < e.CMLEN) * (0x2ffff < e.CMCOD), largo)
        e.pon('CMCID', 0)
        e.si(e.CMI < e.lee(e.CMID + self.medidas), lambda: e.pon(
            'CMCID', e.lee(e.lee(e.CMID + self.base) + e.CMI)))


def emitir_carga(b, cm, a, cond):
    """Pone la tabla del CMap `cond`, si hace falta.  `a` es la dirección lógica
    de `cm.base`; las constantes se escriben ahí."""
    from fuentes_reserva import _constante
    c = cm.cmaps
    hay = cm.celda('CMHAY')
    cm.pon('CMID', cond)
    cm.corre(c.falta)

    def carga():
        b.clear(hay)
        cm.corre(c.reserva)
        for n in NOMBRES:
            cm.corre(lambda: c.lleva(n))

            def suyo():
                b.clear(hay)
                for i, w in enumerate(c.datos[n][1]):
                    b.at(a + c.paq - c.base + i)
                    b.emit(_constante(w))
                cm.corre(lambda: c.reparte(n))
                b.clear(hay)
            b.while_(hay, suyo)
    b.while_(hay, carga)
