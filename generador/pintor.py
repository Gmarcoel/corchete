"""Pintor único: cada objeto se rasteriza y se compone al momento sobre un lienzo RGB.

Sustituye a los dos pintores antiguos (ranuras diferidas y acumulador denso), que
perdían objetos al mezclarse.  Aquí no hay límite de formas ni de segmentos.

Geometría en 1/256 de píxel, sumando `sesgo` para que nunca haya negativos.
Cobertura por área firmada: cada arista deja en su fila cuánto cubre a su derecha
y un barrido por filas lo integra.  Lo positivo y lo negativo van en celdas
separadas, porque un negativo en Brainfuck es un número enorme.

Un píxel cubierto del todo suma LLENO = 256 * 512.
"""
from geometria import FORMA, PAQUETE
from grupos import CELDAS as DE_GRUPOS, Grupos
from letras import DE_LETRAS, Letras
from puro import Emisor, ex, igual
from fino import DE_FINO, Fino
from juntas import CELDAS as DE_JUNTAS, Juntas, POCOS
from polvo import CELDAS as DE_POLVO, Polvo
from rampa import DE_RAMPA, Rampa
from relevo import DE_RELEVO, Relevo
from repite import CELDAS as DE_REPITE, Repite
from tramos import CELDAS as DE_TRAMOS, Tramos
from vueltas import CELDAS_DE_VUELTAS, MUCHAS, Vueltas
from vigente import CELDAS as DE_VIGENTE, Vigente

import math

LLENO = 256 * 512
MARGEN = 1 << 23        # holgura para sumar anchos sin bajar de cero
BPLUMA = 1 << 30        # sesgo de los puntos vistos desde la pluma: ver _pluma
FINURA_GLIFO = 8        # ver Pintor._orden
SN = 1 << 20            # sesgo de los vectores normales (ancho/2 <= SN)

ENTRADAS = [
    'OP',                           # orden de camino: 1 m, 2 l, 3 h, 4 c, 5 re
    'MXS', 'MXM', 'MYS', 'MYM',     # punto en 1/256 px: signo y magnitud
    'NXS', 'NXM', 'NYS', 'NYM',     # segundo punto (c y re)
    'OXS', 'OXM', 'OYS', 'OYM',     # tercer punto (c y re)
    'RELLENA', 'TRAZA', 'RECORTA',  # qué hace `ejecuta`; RECORTA 1 no-cero, 2 par
    'PAR',                          # regla del relleno
    'RR', 'RG', 'RB', 'RA',         # color y opacidad del relleno
    'TR', 'TG', 'TB', 'TA',         # color y opacidad del trazo
    'ANCHO',                        # ancho del trazo en 1/256 px
    'REMATE', 'UNION', 'INGLETE',   # J, j y M (en centésimas)
    'GRAIZ', 'GPXW', 'GPTW',        # escala de los guiones: ver geometria.py
    'GFORA', 'GFORB',
    'GVAL', 'GSIG', 'GNIV',         # un número de `d` y nivel de q: ver guion_*
    'W', 'H',                       # tamaño del lienzo en píxeles
    'X0', 'Y0', 'X1', 'Y1',         # arista, 1/256 px + sesgo
    'REGLA',                        # 0 no-cero, 1 par-impar
    'ALFA', 'CR', 'CG', 'CB',       # color y opacidad 0..255
    'PI', 'PR', 'PG', 'PB',         # píxel suelto: índice y color
    'NVL', 'VIS',                   # nivel que se consulta en PI; 1 si se ve
    'NIVEL',                        # nivel de recorte que escribe `recorta`
]
ESTADO = [
    'NS', 'INICIO',                 # segmentos y primero del subcamino actual
    'CUX', 'CUY', 'SUX', 'SUY',     # punto actual y principio del subcamino
    'MINX', 'MAXX', 'MINY', 'MAXY',  # columnas y filas con aristas (fin excluido)
    'CLN', 'CX0', 'CY0', 'CX1', 'CY1',  # recorte: nivel (0 = solo caja) y caja
]
INTERNAS = [
    'S', 'DX', 'DY', 'SD', 'YT', 'YE', 'YN', 'XA', 'XB', 'R', 'HH', 'FILA',
    'U', 'V', 'VV', 'L', 'C', 'NX', 'COL', 'T', 'ACU', 'F', 'D', 'SIGUE',
    'X', 'Y', 'P', 'N', 'A', 'M', 'I', 'IA', 'PIX', 'COLOR', 'B0', 'G0',
    'R0', 'EN_Y', 'NPX', 'BCL', 'BCLN',
    'PASO', 'BASE', 'NT', 'IS', 'JS', 'Q', 'FL', 'PRIM', 'ULT', 'CERR',
    'FASE', 'HW', 'LEN', 'AX', 'AY', 'V2', 'NXA', 'NYA', 'NXB', 'NYB',
    'PXX', 'PYY', 'NPOL', 'KK', 'DOT', 'CRUZ', 'RECTO',
    'MNX', 'MNY', 'MCX', 'MCY', 'GI', 'GREM', 'GON', 'GPOS', 'GNS', 'GST',
    'GN', 'GFASE', 'GCONT', 'GTOT', 'BXA', 'BYA', 'BXB', 'BYB', 'BXC', 'BYC', 'TOT', 'KC',
    'UC', 'DEN', 'LENA', 'SENO', 'MEDX', 'MEDY', 'ARX', 'ARY', 'BRX', 'BRY',
    'ARCO',
]
# van las últimas para no alejar del marco a las que más se usan
MAX_GUIONES = 4096
FILA_GUIONES = MAX_GUIONES + 2   # cuántos, fase y longitudes
SITIO_Q = 1 << 18              # para las filas de todos los q
MAX_Q = 512                    # niveles de q
FILA_Q = 81                    # celdas del estado: ver `pila_guarda`
IGUALES = FILA_Q - 1            # la última: cuántos `q` idénticos van detrás
MAX_HONDO = 512                # formularios que se apartan: ver `desliza`
CONTORNO = [
    'MOVIDO',                       # el subcamino solo tiene su `m`
    'TRANS',                        # hay función /TR para la máscara
    'SMIN', 'SNS', 'SPX0', 'SPY0', 'SPX1', 'SPY1', 'SPF',   # ver _simplifica
    'GBAS', 'GDIV', 'GFIL', 'GCAE', 'GDESDE',
    *('GM%d%s' % (k, c) for k in range(4) for c in 'SM'),
    'JCLN', 'JCX0', 'JCY0', 'JCX1', 'JCY1', 'JUNTO',   # ver _objeto_unico
    'ORI',                          # dónde empieza el camino actual
    'APART', 'APNS', 'APINI', 'APCX', 'APCY', 'APSX', 'APSY',  # camino apartado
    'KPEN', 'KQX', 'KQY', 'KRX', 'KRY',     # controles pendientes del contorno
    'KABRE', 'KFUE', 'KFX', 'KFY',  # falta el primer punto; empezó fuera de curva
    'NULO',                         # el subcamino solo tiene un tramo nulo
    'PEND',                         # hay un `ejecuta` aplazado (de quien llama)
    'CCL', 'CPRI', 'CFIN',          # punto de `contorno`: ver allí
    'T0S', 'T0M', 'T1S', 'T1M', 'T2S', 'T2M',   # matriz del glifo, 1/256 px
    'T3S', 'T3M', 'T4S', 'T4M', 'T5S', 'T5M',
    'UPM',                          # unidades por em
    'KPX', 'KPY', 'KCL', 'KPASO', 'KPOS',
    'ACUMULA', 'TACU',              # recorte por texto: ver recorta_texto
    'DEF', 'DQA', 'DQB', 'DQC', 'DQS', 'DRAD', 'DDET',  # ver _pluma
    'DTAU', 'DDEL', 'DL1', 'DL2', 'DF1', 'DF2',
    'GUSI', 'GUTO',                 # guiones: lo pintado y el total, en usuario
    'VERT', 'ENTERO',               # hay camino ya acumulado: ver _vierte
    # y el trazo de ese camino, en su propio acumulador: lo hay; entra: ya se
    # sabe con qué se trazaría; sale: hace falta saberlo
    'VTZ', 'VLISTO', 'VPIDE', 'VK',
    'VFIR', 'VNOF',                 # con qué se trazaría; con qué no hizo falta
    'VMINX', 'VMINY', 'VMAXX', 'VMAXY', 'VTROZOS', 'VLIMITE',
    'REJA', 'REJY', 'REJC',            # rejilla del acumulador: ver _a_medida
]
# mezcla, máscaras y capas: ver «capas» más abajo
CAPAS = [
    'PAQM', 'PAQN', 'PAQO',         # M, N y O empaquetados: ver geometria.py
    'CONSERVA',                     # `ejecuta` solo saca la cobertura: ver allí
    'MODO',                         # modo de mezcla, 0..15 en el orden de MODOS
    'MSK',                          # plano de la máscara suave (0 = no hay)
    'USO',                          # planos ocupados por capas y máscaras
    'NPL',                          # planos que caben
    'FRK', 'FRT', 'FRY0', 'FRY1',   # franja: ver `franja`
    'NCAPA', 'AIS', 'KNO',          # capas abiertas; la actual: aislada, sustituye
    'CAPA_I', 'CAPA_K',             # lo mismo para la que se abre
    'TIPO',                         # máscara: 1 luminosidad, 2 alfa
    'FO', 'CO', 'AB', 'AF', 'DD', 'NV',
    'TCUB',                         # lo que tapa el trazo, de 255
    'FR', 'FG', 'FB', 'SR', 'SG', 'SB', 'ZR', 'ZG', 'ZB', 'VB', 'VS', 'VR',
    'LA', 'LB', 'LM', 'LN', 'LO', 'LS', 'LL', 'KC2', 'ECH',
    'PX0', 'PY0', 'PX1', 'PY1', 'PLA', 'AA',
    'CAPA_S', 'SINP',               # capa sin plano: ver `abre_capa`
    'HOJ', 'HOW',                   # el papel bajo el píxel: ver `compone`
    # capas aún sin abrir de verdad: ver _abre_ya; la que se quita era de esas
    # planos apartados: cuántos, cuántos tienen que quedar y dónde va el siguiente
    'APN', 'APQ', 'APP',
    'API', 'APV', 'APL', 'APB', 'APC', 'APA_', 'APX', 'APY', 'APT', 'APF',
    'SINAB', 'CVAC', 'SAQ', 'SAX', 'SAZ', 'SAY', 'SAF', 'SAP', 'SAI',
    # el píxel anterior de una capa que se cierra
    'UPIX', 'UDEB', 'UMSK', 'URES', 'UBOR', 'UVAL', 'UMIS',
]
MODOS = ('Normal', 'Multiply', 'Screen', 'Overlay', 'Darken', 'Lighten',
         'ColorDodge', 'ColorBurn', 'HardLight', 'SoftLight', 'Difference',
         'Exclusion', 'Hue', 'Saturation', 'Color', 'Luminosity')
VACIO = 255 << 24       # píxel de una capa sin pintar
# En la página el color ya lleva el papel debajo, y por encima de HOJA va cuánto
# de él se ve todavía, de 255: ver `compone`
HOJA = 1 << 32
PAPEL = 255 * HOJA + 0xFFFFFF
MAX_CAPAS = 300
FUERA = 1 << 14         # más que cualquier columna
FINO = 64               # el trazo más estrecho que se dibuja, en 1/256 px


class Pintor(Tramos, Vigente, Grupos, Vueltas, Letras, Rampa, Fino, Repite,
             Juntas, Polvo, Relevo):
    def __init__(self, max_px, max_lado, sesgo=1 << 27, celdas_recorte=None,
                 max_seg=300_000, otras=(), origen=0, recorte=None):
        self.e = Emisor(ENTRADAS + ESTADO + INTERNAS + CONTORNO
                        + CELDAS_DE_VUELTAS + CAPAS + DE_TRAMOS + DE_VIGENTE + DE_GRUPOS
                        + DE_LETRAS + DE_RAMPA + DE_FINO + DE_REPITE + DE_JUNTAS
                        + DE_POLVO + DE_RELEVO
                        + list(otras))
        self.B = sesgo
        # la arena puede empezar lejos: lo de en medio es de otros
        self.ACC = origen
        self.LZ = self.ACC + 2 * (max_px + max_lado + 2)
        self.TRIG = self.LZ + max_px
        self.POL = self.TRIG + 32
        self.TCAPA = self.POL + 80      # 8 celdas por capa abierta
        # filas de guiones: la que se lee, la del trazo en píxeles y la vigente.
        # Las que guarda cada q van seguidas, con lo que mide cada una: GUIP dice
        # dónde empiezan
        self.GUI = self.TCAPA + 8 * (MAX_CAPAS + 2)
        self.GUIV = self.GUI + 2 * FILA_GUIONES
        self.GUIP = self.GUI + 3 * FILA_GUIONES
        self.GUIQ = self.GUIP + MAX_Q
        self.TRF = self.GUIQ + SITIO_Q + 2 * MAX_Q      # función /TR
        self.PILA = self.TRF + 256      # los q que no caben en las celdas
        self.SEG = self.PILA + FILA_Q * (MAX_Q + MAX_HONDO)
        self.max_seg = max_seg
        self.SEG2 = self.SEG + 5 * max_seg
        self.FIN = self.SEG2 + 5 * max_seg
        self._zonas_grupos(MAX_CAPAS)
        # niveles de recorte, capas y máscaras: `recorte` es dónde, si no van aquí
        self.CL = self.FIN if recorte is None else recorte
        self.celdas_recorte = celdas_recorte or 8 * max_px
        if recorte is None:
            self.FIN += self.celdas_recorte
        self._zona_fino(max_px)
        self._zonas_tramos(max_lado)
        # el del trazo de un camino que no cabe: ver _vierte
        self.ACC2 = self.FIN
        self.TL2 = self.ACC2 + self.LZ - self.ACC
        self.FIN = self.TL2 + self.TLX - self.TL
        self._zonas_letras()
        self._zonas_rampa()
        self._zonas_repite(MAX_CAPAS)
        self._zonas_juntas()
        self._zona_polvo(max_px)
        self._zona_relevo(max_px)

    # --- utilidades ---
    def _min(self, dst, a, b):
        e = self.e
        e.si(ex(a) < ex(b), lambda: e.pon(dst, a), lambda: e.pon(dst, b))

    def _max(self, dst, a, b):
        e = self.e
        e.si(ex(a) < ex(b), lambda: e.pon(dst, b), lambda: e.pon(dst, a))

    def _acumula(self, i, v):
        """acc[i] += v"""
        e = self.e
        e.pon('IA', i)
        e.escribe(e.IA, e.lee(e.IA) + (ex(v) * e.JUPE if self._con_peso else v))

    # --- página y camino ---
    def franja(self):
        """FRY0..FRY1 = filas que hacen falta: todas, o el trozo FRK de FRT.
        Quien dibuja una página lenta puede repartirla entre varios procesos"""
        e = self.e
        e.si(e.FRT, lambda: (e.pon('FRY0', e.H * e.FRK // e.FRT),
                             e.pon('FRY1', e.H * (e.FRK + 1) // e.FRT)),
             lambda: (e.pon('FRY0', 0), e.pon('FRY1', 999999)))
        e.si(e.FINO, self.fino_franja)

    def inicia_pagina(self):
        """Lienzo blanco y sin recorte. Necesita W y H."""
        e = self.e
        e.pon('NPX', e.W * e.H)
        self.franja()
        self.fino_cuenta()
        e.pon('I', e.NPX)

        def blanco():
            e.pon('I', e.I - 1)
            e.escribe(e.I + self.LZ, PAPEL)
        e.mientras(e.I, blanco)
        for k in range(32):
            e.escribe(self.TRIG + k,
                      1024 + round(1024 * math.cos(2 * math.pi * k / 32)))
        self.sin_recorte()
        self.camino_vacio()
        self._rejilla_entera()
        e.pon('ORI', self.SEG)
        e.pon('APART', 0)
        e.pon('NULO', 0)
        e.pon('PEND', 0)
        e.si(e.VERT, self._tira_vertido)
        e.si(e.VTZ, self._tira_trazo)
        e.pon('VNOF', 0)
        e.pon('TCUB', 255)
        # en fino, el último es de la suma
        e.pon('NPL', (ex(self.celdas_recorte) - self.fino_px * e.FINO)
              // e.NPX)
        e.escribe(self.GUI, 0)
        e.escribe(self.GUI + 2 * FILA_GUIONES, 0)
        for n in ('MODO', 'MSK', 'USO', 'NCAPA', 'KNO', 'CONSERVA', 'TRANS',
                  'VIG', 'SINAB', 'APN', 'APQ', 'APP'):
            e.pon(n, 0)
        self.relevo_pagina()
        self.grupos_pagina()
        self.repite_pagina()
        e.pon('AIS', 1)
        e.pon('ACUMULA', 0)
        e.pon('TACU', 0)
        self.nuevo_camino()

    def sin_recorte(self):
        e = self.e
        e.pon('CLN', 0)
        e.pon('CX0', 0)
        e.pon('CY0', 0)
        e.pon('CX1', e.W)
        e.pon('CY1', e.H)

    def camino_vacio(self):
        e = self.e
        e.pon('MINX', e.W)
        e.pon('MINY', e.H)
        e.pon('MAXX', 0)
        e.pon('MAXY', 0)

    # --- rejilla ---
    # La columna C de la fila R está en ((R - REJY) * REJA + REJC + C) * 2.  Una
    # letra en una rejilla del ancho de la página toca una línea de memoria fría
    # por fila; en una a su medida, todas usan siempre el mismo rincón.
    def _rejilla_entera(self):
        e = self.e
        e.pon('REJA', e.W + 1)
        e.pon('REJY', 0)
        e.pon('REJC', 0)

    def _a_medida(self):
        """Rejilla para los NS segmentos de la lista BASE, si son pocos y ocupan
        poco.  El acumulador ha de estar vacío."""
        e, B = self.e, self.B

        def mide():
            for n in 'XY':
                e.pon('MN' + n, 2 * B)
                e.pon('MC' + n, 0)
            e.pon('IS', 0)

            def uno():
                self._carga(e.IS)
                for n in 'XY':
                    for k in '01':
                        v = getattr(e, n + k)
                        self._min('MN' + n, v, getattr(e, 'MN' + n))
                        self._max('MC' + n, v, getattr(e, 'MC' + n))
                e.pon('IS', e.IS + 1)
            e.mientras(e.IS < e.NS, uno)
            for n in ('MNX', 'MNY', 'MCX'):
                v = getattr(e, n)
                e.si(v < B, lambda n=n: e.pon(n, 0),
                     lambda n=n, v=v: e.pon(n, (v - B) // 256))
            # lo de fuera se apunta en la primera columna visible
            self._min('MNX', e.MNX, e.CX0)
            self._max('MCX', e.MCX + 1, e.CX0)
            self._min('MCX', e.MCX, e.W)
            self._max('MNY', e.MNY, e.CY0)

            def cabe():
                e.pon('REJA', e.MCX - e.MNX + 3)
                e.pon('REJY', e.MNY)
                e.pon('REJC', FUERA - e.MNX)
            e.si((e.MCX + e.MCX < e.MNX + e.MNX + e.W) * (e.MNX <= e.MCX), cabe)
        e.si((e.NS < 400) * (1 - e.ENTERO) * (1 - e.VMU) * (1 - e.VSOS), mide)

    # --- aristas ---
    def arista(self):
        """Suma al acumulador la arista (X0,Y0)-(X1,Y1)."""
        e, B = self.e, self.B

        def cambia():
            e.pon('S', 1)
            for a, b in (('X0', 'X1'), ('Y0', 'Y1')):
                e.pon('T', getattr(e, a))
                e.pon(a, getattr(e, b))
                e.pon(b, e.T)

        e.pon('S', 0)
        e.si(e.Y1 < e.Y0, cambia)
        a, z, sigue = 0, e.H, self._arista_visible
        if self._cenidas:
            a, z, sigue = e.CY0, e.RY1, self._arista_cenida
        self._max('YT', e.Y0, a * 256 + B)
        self._min('YE', e.Y1, z * 256 + B)
        e.si(e.YT < e.YE, sigue)

    def _arista_visible(self):
        e, B = self.e, self.B
        self._min('U', e.X0, e.X1)
        self._max('V', e.X0, e.X1)
        self._crece_caja()
        self._baja_arista(self._tramo)

    def _baja_arista(self, tramo):
        """De YT a YE, fila a fila"""
        e, B = self.e, self.B
        e.pon('CRUCES', e.CRUCES + (e.YE - e.YT) // 256 + 1)
        e.pon('DX', e.V - e.U)
        e.pon('SD', e.X1 < e.X0)
        e.pon('DY', e.Y1 - e.Y0)

        def x_en(dst, y):
            e.pon('T', (y - e.Y0) * e.DX // e.DY)
            e.si(e.SD, lambda: e.pon(dst, e.X0 - e.T),
                 lambda: e.pon(dst, e.X0 + e.T))

        e.pon('XA', e.X0)
        e.si(e.Y0 < e.YT, lambda: x_en('XA', e.YT))
        e.pon('FILA', (e.R - e.REJY) * e.REJA + e.REJC)

        def fila():
            e.pon('R', e.R + 1)
            self._min('YN', e.R * 256 + B, e.YE)
            x_en('XB', e.YN)
            e.pon('HH', e.YN - e.YT)
            tramo()
            e.pon('XA', e.XB)
            e.pon('YT', e.YN)
            e.pon('FILA', e.FILA + e.REJA)
        e.mientras(e.YT < e.YE, fila)

    def _crece_caja(self):
        """Caja de columnas y filas tocadas, con la arista U..V, YT..YE"""
        e, B = self.e, self.B
        e.si(e.U < B, lambda: e.pon('T', 0),
             lambda: e.pon('T', (e.U - B) // 256))
        e.si(e.T < e.MINX, lambda: e.pon('MINX', e.T))
        e.si(e.V < B, lambda: e.pon('T', 1),
             lambda: e.pon('T', (e.V - B) // 256 + 1))
        e.si(e.W < e.T, lambda: e.pon('T', e.W))
        e.si(e.MAXX < e.T, lambda: e.pon('MAXX', e.T))
        e.pon('R', (e.YT - B) // 256)
        e.si(e.R < e.MINY, lambda: e.pon('MINY', e.R))
        e.pon('T', (e.YE - B + 255) // 256)
        e.si(e.MAXY < e.T, lambda: e.pon('MAXY', e.T))

    def _celda(self, col):
        e = self.e
        return (e.FILA + col) * 2 + e.S + self.ACC

    def _tramo(self):
        """Trozo de arista dentro de una fila: de XA a XB, con altura HH."""
        e, B = self.e, self.B
        self._min('U', e.XA, e.XB)
        self._max('V', e.XA, e.XB)

        def dentro():
            e.pon('L', e.V - e.U)
            e.pon('ACU', 0)
            e.pon('C', e.U)

            def entra_por_la_izquierda():
                e.pon('ACU', (ex(B) - e.U) * e.HH // e.L)
                self._acumula(self._celda(0), e.ACU * 512)
                e.pon('C', B)
            e.si(e.U < B, entra_por_la_izquierda)
            self._min('VV', e.V, e.W * 256 + B)
            e.pon('COL', (e.C - B) // 256)
            e.pon('SIGUE', 1)

            def columna():
                self._min('NX', e.COL * 256 + (B + 256), e.VV)
                e.si(e.NX < e.V,
                     lambda: e.pon('T', (e.NX - e.U) * e.HH // e.L),
                     lambda: e.pon('T', e.HH))
                e.pon('D', e.T - e.ACU)
                e.pon('ACU', e.T)
                # suma de las fracciones de x en los dos extremos: 0..512
                e.pon('F', (e.C + e.NX) - (e.COL * 512 + 2 * B))
                e.si(e.D, lambda: (
                    self._acumula(self._celda(e.COL), e.D * (512 - e.F)),
                    self._acumula(self._celda(e.COL + 1), e.D * e.F)))
                e.pon('C', e.NX)
                e.pon('COL', e.COL + 1)
                e.pon('SIGUE', e.C < e.VV)
            e.mientras(e.SIGUE, columna)

        def fuera_izquierda():
            self._acumula(self._celda(0), e.HH * 512)

        e.si(e.V <= B, fuera_izquierda,
             lambda: e.si(e.U < e.W * 256 + B, dentro))

    # --- barrido ---
    def _barre(self, pixel):
        """Integra el acumulador, lo deja a cero y llama a pixel() con A 0..255.

        pixel() ve X, Y e I (posición en el lienzo) y solo se llama dentro de la
        caja de recorte.
        """
        e = self.e
        dentro = (e.CX0 <= e.X) * (e.X < e.CX1)
        if not self._cenidas:       # ceñidas, no se salen de las filas visibles
            dentro = e.EN_Y * dentro
        e.pon('Y', e.MINY)

        def fila():
            e.pon('P', 0)
            e.pon('N', 0)
            e.pon('A', 0)
            e.pon('X', e.MINX)
            e.pon('I', e.Y * e.W + e.X)
            e.pon('FILA', ((e.Y - e.REJY) * e.REJA + e.REJC + e.X) * 2 + self.ACC)
            if not self._cenidas:
                e.pon('EN_Y', (e.CY0 <= e.Y) * (e.Y < e.CY1))

            def col():
                self._integra()
                e.si(dentro, pixel)
                e.pon('X', e.X + 1)
                e.pon('I', e.I + 1)
                e.pon('FILA', e.FILA + 2)
            e.mientras(e.X <= e.MAXX, col)
            e.pon('Y', e.Y + 1)
        e.mientras(e.Y < e.MAXY, fila)

    def _integra(self):
        """Suma a P y N lo que haya en FILA, lo borra y pone A"""
        e = self.e
        e.pon('T', e.lee(e.FILA))
        e.pon('D', e.lee(e.FILA + 1))

        def cambia():
            e.si(e.T, lambda: e.escribe(e.FILA, 0))
            e.si(e.D, lambda: e.escribe(e.FILA + 1, 0))
            e.pon('P', e.P + e.T)
            e.pon('N', e.N + e.D)
            self._cobertura()
        e.si(e.T + e.D, cambia)

    def _cobertura(self):
        """A = cobertura 0..255 de |P - N| según la regla."""
        e = self.e
        e.si(e.P < e.N, lambda: e.pon('M', e.N - e.P),
             lambda: e.pon('M', e.P - e.N))

        def par():
            e.pon('M', e.M % (2 * LLENO))
            e.si(ex(LLENO) < e.M, lambda: e.pon('M', 2 * LLENO - e.M))
        e.si(e.REGLA, par,
             lambda: e.si(ex(LLENO) < e.M, lambda: e.pon('M', LLENO)))
        e.pon('A', (e.M * 255 + LLENO // 2) // LLENO)

    def _por(self, x):
        """A = A * x / 255 redondeado"""
        e = self.e
        e.pon('A', (e.A * x + 127) // 255)

    def pinta(self):
        """Pinta el camino acumulado con (CR,CG,CB) y ALFA, y lo vacía."""
        e = self.e
        self._cambia()
        e.pon('COLOR', (e.CB * 256 + e.CG) * 256 + e.CR)
        e.si(e.CLN, lambda: e.pon('BCL', (e.CLN - 1) * e.NPX + self.CL))
        self._segun_ancho(lambda: self._barre(lambda: e.si(e.A, self.compone)),
                          self._pinta_tramos)
        self.camino_vacio()

    def _segun_ancho(self, entera, por_tramos):
        e = self.e
        if not self._cenidas:
            return entera()

        def barre():
            # con todo a la izquierda de lo visible, está en la columna CX0
            e.si(e.MAXX < e.CX0, lambda: e.pon('MAXX', e.CX0))
            entera()
        e.si(e.TROZOS, por_tramos, barre)

    def compone(self):
        """Mezcla COLOR en el píxel I con cobertura A; conserva A."""
        e = self.e
        e.pon('B0', e.A)
        e.si(e.CLN, lambda: self._por(e.lee(e.BCL + e.I)))
        e.pon('FO', e.A)
        e.si(e.MSK, lambda: self._por(e.lee(self._plano(e.MSK) + e.I)))
        e.si(e.ALFA < 255, lambda: self._por(e.ALFA))

        def mezcla():
            e.pon('BORDES', e.BORDES + (e.FO < 255))
            e.pon('PIX', e.lee(e.I + self.LZ))
            e.si(e.TKA, self._tk_pixel)
            e.si(e.TKX, self._general, lambda: e.si(
                e.MODO + e.KNO + (ex(0xFFFFFF) < e.PIX), con_fondo, opaco))

        def con_fondo():
            # sobre el papel no hay con qué fundirse: es blanco, pero la página
            # empieza transparente (ISO 32000, 11.4.7)
            e.pon('HOJ', ex(HOJA - 1) < e.PIX)
            e.si(e.HOJ, lambda: (
                e.pon('HOJ', 1 + (0 < e.MODO) * (e.PIX < PAPEL)),
                e.pon('HOW', e.PIX // HOJA * (255 - e.A))))
            e.si(igual(e.HOJ, 2), self._del_papel)
            e.si(igual(e.HOJ, 1), opaco, self._general)
            e.si(e.HOJ, al_papel)

        def al_papel():
            e.pon('PIX', e.lee(e.I + self.LZ))

            def transparente():
                self._desglosa('PIX', 'FR', 'FG', 'FB', 'AB')
                e.pon('HOW', (255 - e.AB) * 255)
                for c in ('FR', 'FG', 'FB'):
                    self._min(c, (getattr(e, c) * e.AB + 127) // 255
                              + 255 - e.AB, 255)
                e.pon('PIX', (e.FB * 256 + e.FG) * 256 + e.FR)
            e.si(igual(e.HOJ, 2), transparente)
            e.escribe(e.I + self.LZ, (e.HOW + 127) // 255 * HOJA + e.PIX)

        def opaco():
            e.pon('M', 255 - e.A)
            e.pon('R0', (e.PIX % 256 * e.M + e.CR * e.A + 127) // 255)
            e.pon('PIX', e.PIX // 256)
            e.pon('G0', (e.PIX % 256 * e.M + e.CG * e.A + 127) // 255)
            e.pon('PIX', e.PIX // 256)
            e.pon('PIX', (e.PIX % 256 * e.M + e.CB * e.A + 127) // 255)
            e.escribe(e.I + self.LZ, (e.PIX * 256 + e.G0) * 256 + e.R0)

        e.si((e.A < 255) + e.MODO + e.TKA,
             lambda: e.si(e.A + (e.KNO + e.TKA) * e.FO, mezcla),
             lambda: e.escribe(e.I + self.LZ, e.COLOR))
        e.pon('A', e.B0)

    # --- capas ---
    # En el lienzo, el byte alto de cada celda es 255 - alfa: lo que pinta quien
    # solo sabe de RGB queda opaco.  Un grupo de transparencia pinta en ese mismo
    # lienzo: al abrirlo se guarda lo que había en un plano (desde el final de la
    # región de recortes) y se vacía; al cerrarlo se repone y se compone encima.
    # Una máscara suave ocupa otro plano, con su valor 0..255.
    def _plano(self, n):
        e = self.e
        return (e.NPL - n) * e.NPX + self.CL

    def _del_papel(self):
        """PIX, de la página y con papel debajo, como píxel de una capa"""
        e = self.e
        e.pon('DD', e.PIX // HOJA)
        for d in ('LA', 'LB', 'LM'):
            e.pon(d, e.PIX % 256)
            e.pon('PIX', e.PIX // 256)
            e.si(getattr(e, d) < e.DD, lambda d=d: e.pon(d, e.DD))

        def quita():
            for d in ('LA', 'LB', 'LM'):
                e.pon(d, ((getattr(e, d) - e.DD) * 255 + (255 - e.DD) // 2)
                      // (255 - e.DD))
            e.pon('PIX', ((e.DD * 256 + e.LM) * 256 + e.LB) * 256 + e.LA)
        e.si(e.DD < 255, quita, lambda: e.pon('PIX', VACIO))

    def _desglosa(self, pix, r, g, b_, a):
        """Celda de lienzo -> tres canales y alfa; gasta `pix`"""
        e = self.e
        for d in (r, g, b_):
            e.pon(d, getattr(e, pix) % 256)
            e.pon(pix, getattr(e, pix) // 256)
        e.pon(a, 255 - getattr(e, pix))

    def _fondo(self):
        """FR FG FB AF = lo que hay debajo del píxel I, para los modos de mezcla

        PIX trae el píxel de la capa.  Si no es aislada, debajo está lo que
        guardó al abrirse, y así hasta una aislada o la página.
        """
        e = self.e
        e.si(e.KNO, lambda: e.pon('PIX', VACIO))
        self._desglosa('PIX', 'FR', 'FG', 'FB', 'AF')
        e.pon('NV', e.NCAPA * (1 - e.AIS))

        def nivel():
            e.pon('Q', e.NV * 8 + self.TCAPA)
            e.pon('PIX', e.lee(e.Q + 6))
            e.si(e.PIX, lambda: e.pon('PIX', e.lee(self._plano(e.PIX) + e.I)),
                 lambda: e.pon('PIX', VACIO))
            # dentro de un grupo que sustituye, el fondo es el que tenía al
            # abrirse, no lo que lleve pintado
            e.si(ex(1) < e.NV, lambda: e.si(
                e.lee(e.Q - 3), lambda: e.pon('PIX', VACIO)))
            e.si(ex(HOJA - 1) < e.PIX, self._del_papel)
            self._desglosa('PIX', 'LA', 'LB', 'LM', 'AA')
            e.pon('AA', e.AA * (255 - e.AF))
            e.pon('DD', e.AF * 255 + e.AA)

            def une():
                for c, x in (('FR', e.LA), ('FG', e.LB), ('FB', e.LM)):
                    e.pon(c, (getattr(e, c) * e.AF * 255 + x * e.AA + e.DD // 2)
                          // e.DD)
            e.si(e.DD, une)
            e.pon('AF', (e.DD + 127) // 255)
            e.pon('NV', e.NV - 1)
            # con el fondo ya opaco no hace falta bajar más
            e.si(e.NV, lambda: e.pon(
                'NV', e.NV * (1 - e.lee(e.NV * 8 + self.TCAPA + 4))
                * (e.AF < 255)))
        e.mientras(e.NV, nivel)

    def _general(self):
        """Fórmula completa: fondo con alfa, modo de mezcla y sustitución."""
        e = self.e
        for d, c in (('SR', e.CR), ('SG', e.CG), ('SB', e.CB)):
            e.pon(d, c)
        e.pon('CO', e.PIX)

        def modo():
            e.si(e.TKX, lambda: (
                e.pon('PIX', e.TKB),
                e.si(ex(HOJA - 1) < e.PIX, self._del_papel)))
            self._fondo()

            def aplica():
                self._mezcla_modo()
                for d, z in (('SR', e.ZR), ('SG', e.ZG), ('SB', e.ZB)):
                    e.pon(d, (getattr(e, d) * (255 - e.AF) + z * e.AF + 127)
                          // 255)
            e.si(e.AF, aplica)
        # sobre el papel o sin nada que pintar, no hay con qué
        e.si(e.MODO * (1 - (0 < e.TKX) * (1 - igual(e.TKX, 1) * (e.TKB < PAPEL))), modo)
        e.si(e.TKX, self._tk_compone, self._sobre_lo_que_hay)

    def _sobre_lo_que_hay(self):
        e = self.e
        e.pon('PIX', e.CO)
        self._desglosa('PIX', 'FR', 'FG', 'FB', 'AB')
        # una figura en un grupo que sustituye borra lo anterior donde pisa
        e.si(1 - e.KNO, lambda: e.pon('FO', e.A),
             lambda: e.pon('FO', (e.FO * e.TCUB + 127) // 255))
        e.pon('AB', e.AB * (255 - e.FO))
        e.pon('DD', e.A * 255 + e.AB)

        def pone():
            for d, c in (('SR', e.FR), ('SG', e.FG), ('SB', e.FB)):
                e.pon(d, (getattr(e, d) * e.A * 255 + c * e.AB + e.DD // 2)
                      // e.DD)
            e.escribe(e.I + self.LZ, (((255 - (e.DD + 127) // 255) * 256
                                       + e.SB) * 256 + e.SG) * 256 + e.SR)
        e.si(e.DD, pone, lambda: e.escribe(e.I + self.LZ, VACIO))

    def _mezcla_modo(self):
        """ZR ZG ZB = B(fondo FR FG FB, color SR SG SB) según MODO"""
        e = self.e

        def separables():
            e.pon('KC2', 0)

            def canal():
                e.pon('VB', e.FR)
                e.pon('VS', e.SR)
                self._canal()
                # tres vueltas: cada canal vuelve a su sitio
                for a, b_, c in (('FR', 'FG', 'FB'), ('SR', 'SG', 'SB')):
                    e.pon('T', getattr(e, a))
                    e.pon(a, getattr(e, b_))
                    e.pon(b_, getattr(e, c))
                    e.pon(c, e.T)
                e.pon('ZR', e.ZG)
                e.pon('ZG', e.ZB)
                e.pon('ZB', e.VR)
                e.pon('KC2', e.KC2 + 1)
            e.mientras(e.KC2 < 3, canal)
        e.si(e.MODO < 12, separables, self._no_separables)

    def _canal(self):
        """VR = B(VB, VS) en un canal"""
        e = self.e
        e.pon('ECH', e.MODO)
        # Overlay es HardLight con los papeles cambiados
        e.si(igual(e.ECH, 3), lambda: (
            e.pon('T', e.VB), e.pon('VB', e.VS), e.pon('VS', e.T),
            e.pon('ECH', 8)))
        b_, s = e.VB, e.VS

        def pon(x):
            return lambda: e.pon('VR', x)

        def aclara():
            e.si(s < 255, lambda: self._min(
                'VR', (b_ * 255 + (255 - s) // 2) // (255 - s), 255), pon(255))
            e.si(1 - (0 < b_), pon(0))

        def quema():
            def algo():
                e.pon('T', ((255 - b_) * 255 + s // 2) // s)
                e.si(ex(255) < e.T, lambda: e.pon('T', 255))
                e.pon('VR', 255 - e.T)
            e.si(s, algo, pon(0))
            e.si(ex(254) < b_, pon(255))

        def fuerte():
            def claro():
                e.pon('T', s * 2 - 255)
                e.pon('VR', b_ + e.T - (b_ * e.T + 127) // 255)
            e.si(s < 128, pon((b_ * s * 2 + 127) // 255), claro)

        def suave():
            def oscurece():
                e.pon('VR', b_ - ((255 - s * 2) * b_ * (255 - b_) + 32512) // 65025)

            def aclara_():
                def raiz():
                    e.pon('V2', b_ * 1020)
                    e.pon('LEN', e.V2)
                    self._newton()
                    e.pon('T', (e.LEN + 1) // 2)
                e.si(b_ < 64, lambda: e.pon(
                    'T', (b_ * b_ * b_ * 16 + b_ * 260100 - b_ * b_ * 3060
                          + 32512) // 65025), raiz)
                e.si(e.T < b_, lambda: e.pon('T', b_))
                e.pon('VR', b_ + ((s * 2 - 255) * (e.T - b_) + 127) // 255)
            e.si(s < 128, oscurece, aclara_)

        casos = (
            (1, pon((b_ * s + 127) // 255)),
            (2, pon(b_ + s - (b_ * s + 127) // 255)),
            (4, lambda: self._min('VR', b_, s)),
            (5, lambda: self._max('VR', b_, s)),
            (6, aclara), (7, quema), (8, fuerte), (9, suave),
            (10, lambda: e.si(b_ < s, pon(s - b_), pon(b_ - s))),
            (11, pon((b_ * 255 + s * 255 - b_ * s * 2 + 127) // 255)))
        for m, f in casos:
            e.si(igual(e.ECH, m), f)

    def _lum(self, d, r, g, b_):
        """d = luminosidad de un color, en 1/100"""
        self.e.pon(d, r * 30 + g * 59 + b_ * 11)

    def _no_separables(self):
        """Hue, Saturation, Color y Luminosity.

        Z arranca del color cuyo tono manda; si toca, se le pone la saturación
        del otro, y al final la luminosidad que corresponda.
        """
        e = self.e
        fondo = (e.FR, e.FG, e.FB)
        color = (e.SR, e.SG, e.SB)
        zz = ('ZR', 'ZG', 'ZB')

        def extremos(ch):
            """LN, LO = mínimo y máximo"""
            self._min('LN', ch[0], ch[1])
            self._min('LN', e.LN, ch[2])
            self._max('LO', ch[0], ch[1])
            self._max('LO', e.LO, ch[2])

        def toma(ch):
            for z, c in zip(zz, ch):
                e.pon(z, c)
        # Hue y Color parten del color; Saturation y Luminosity, del fondo
        e.si(e.MODO % 2, lambda: toma(fondo), lambda: toma(color))
        e.si(igual(e.MODO, 15), lambda: self._lum('LL', *color),
             lambda: self._lum('LL', *fondo))

        def satura():
            e.si(igual(e.MODO, 12), lambda: extremos(fondo),
                 lambda: extremos(color))
            e.pon('LS', e.LO - e.LN)
            extremos((e.ZR, e.ZG, e.ZB))
            e.pon('LO', e.LO - e.LN)
            for z in zz:
                e.si(e.LO, lambda z=z: e.pon(
                    z, ((getattr(e, z) - e.LN) * e.LS + e.LO // 2) // e.LO),
                    lambda z=z: e.pon(z, 0))
        e.si(e.MODO < 14, satura)
        # en 1/100 y con 51200 de sesgo, para no bajar de cero
        self._lum('LM', e.ZR, e.ZG, e.ZB)
        for z in zz:
            e.pon(z, getattr(e, z) * 100 + 51200 + e.LL - e.LM)
        extremos((e.ZR, e.ZG, e.ZB))
        e.pon('LM', e.LL + 51200)

        def acerca(num, den):
            def hace():
                for z in zz:
                    zc = getattr(e, z)
                    e.si(zc < e.LM,
                         lambda z=z, zc=zc: e.pon(
                             z, e.LM - (e.LM - zc) * num // den),
                         lambda z=z, zc=zc: e.pon(
                             z, e.LM + (zc - e.LM) * num // den))
            return hace
        e.si(e.LN < 51200, acerca(e.LL, e.LM - e.LN))
        e.si(ex(76700) < e.LO, acerca(25500 - e.LL, e.LO - e.LM))
        for z in zz:
            e.si(getattr(e, z) < 51200, lambda z=z: e.pon(z, 51200))
            e.pon(z, (getattr(e, z) - 51150) // 100)
            e.si(ex(255) < getattr(e, z), lambda z=z: e.pon(z, 255))

    def _en_caja(self, pixel):
        """pixel() con I recorriendo la caja PX0 PY0 PX1 PY1"""
        e = self.e
        e.pon('Y', e.PY0)

        def fila():
            e.pon('X', e.PX0)
            e.pon('I', e.Y * e.W + e.X)

            def col():
                pixel()
                e.pon('X', e.X + 1)
                e.pon('I', e.I + 1)
            e.mientras(e.X < e.PX1, col)
            e.pon('Y', e.Y + 1)
        e.mientras(e.Y < e.PY1, fila)

    def _caja_de_recorte(self):
        """PX0..PY1 = CX0..CY1; sin recorte llega más allá de la página"""
        e = self.e
        for d, c in (('PX0', e.CX0), ('PY0', e.CY0)):
            e.pon(d, c)
        self._min('PX1', e.CX1, e.W)
        self._min('PY1', e.CY1, e.H)

    def abre_capa(self):
        """Empieza una capa vacía en la caja de recorte; VIS = se ha podido.

        USO y NIVEL (el nivel que usaría el próximo recorte) dicen lo que hay
        ocupado por cada extremo.  El lienzo no se toca hasta que se pinta algo:
        muchas se cierran vacías.

        Con CAPA_S, la que se abre dentro de otra aún vacía no ocupa plano, que
        debajo no hay nada que guardar: SINP.
        """
        e = self.e
        self.vuelca()
        self._caja_de_recorte()
        e.pon('SINP', e.CAPA_S * (0 < e.NCAPA) * (0 < e.SINAB) * (1 - e.GRQ))
        e.pon('CAPA_S', 0)

        def cabe():
            e.pon('Q', e.NCAPA * 8 + self.TCAPA)
            e.pon('SINP', (e.lee(e.Q) <= e.PX0) * (e.lee(e.Q + 1) <= e.PY0))
            e.si(e.SINP, lambda: e.pon('SINP', (e.PX1 <= e.lee(e.Q + 2))
                                       * (e.PY1 <= e.lee(e.Q + 3))))
        e.si(e.SINP, cabe)
        e.pon('VIS', (e.USO + e.NIVEL < e.NPL + e.SINP * e.NPL)
              * (e.NCAPA < MAX_CAPAS))

        def abre():
            e.pon('USO', e.USO + 1 - e.SINP)
            e.pon('NCAPA', e.NCAPA + 1)
            e.pon('AIS', e.CAPA_I)
            e.pon('KNO', e.CAPA_K)
            e.pon('Q', e.NCAPA * 8 + self.TCAPA)
            for k, c in enumerate((e.PX0, e.PY0, e.PX1, e.PY1, e.AIS, e.KNO,
                                   e.USO * (1 - e.SINP))):
                e.escribe(e.Q + k, c)
            e.pon('SINAB', e.SINAB + 1)
            # una textura se lee entera al cerrar
            e.si(e.GRQ, self._abre_ya)
            self._grupo_abre()
            self._ver_abre()
            self._tk_ajusta()
        e.si(e.VIS, abre, lambda: (e.pon('GRQ', 0), e.pon('GRNO', 1)))

    def _abre_ya(self):
        """Se va a pintar: guarda lo de debajo de las capas pendientes y las vacía,
        de fuera adentro"""
        e = self.e

        def una():
            e.pon('SAQ', (e.NCAPA + 1 - e.SINAB) * 8 + self.TCAPA)
            e.pon('SAP', self._plano(e.lee(e.SAQ + 6)))
            e.pon('SAY', e.lee(e.SAQ + 1))
            e.pon('SAZ', e.lee(e.SAQ + 3))
            # sin plano, la de fuera acaba de vaciarse
            e.si(igual(e.lee(e.SAQ + 6), 0), lambda: e.pon('SAZ', 0))

            def fila():
                e.pon('SAI', e.SAY * e.W)
                e.pon('SAF', e.SAI + e.lee(e.SAQ + 2))
                e.pon('SAI', e.SAI + e.lee(e.SAQ))
                e.mientras(e.SAI < e.SAF, lambda: (
                    e.escribe(e.SAP + e.SAI, e.lee(e.SAI + self.LZ)),
                    e.escribe(e.SAI + self.LZ, VACIO),
                    e.pon('SAI', e.SAI + 1)))
                e.pon('SAY', e.SAY + 1)
            e.mientras(e.SAY < e.SAZ, fila)
            e.pon('SINAB', e.SINAB - 1)
        e.mientras(e.SINAB, una)

    def _saca_capa(self):
        """Quita la capa de encima: PX0..PY1 su caja, PLA su plano; CVAC = nadie
        ha pintado en ella y el lienzo está como antes de abrirla"""
        e = self.e
        self.vuelca()
        e.pon('Q', e.NCAPA * 8 + self.TCAPA)
        for k, d in enumerate(('PX0', 'PY0', 'PX1', 'PY1')):
            e.pon(d, e.lee(e.Q + k))
        e.pon('PLA', self._plano(e.lee(e.Q + 6)))
        e.pon('SINP', igual(e.lee(e.Q + 6), 0))
        e.pon('NCAPA', e.NCAPA - 1)
        e.pon('CVAC', 0 < e.SINAB)
        e.pon('SINAB', e.SINAB - e.CVAC)
        e.pon('AIS', 1)
        e.pon('KNO', 0)
        e.si(e.NCAPA, lambda: (e.pon('AIS', e.lee(e.Q - 4)),
                               e.pon('KNO', e.lee(e.Q - 3))))
        self._tk_ajusta()

    def cierra_capa(self):
        """Compone la capa sobre lo de debajo con ALFA, MODO y MSK.

        El recorte ya lo llevan puesto sus figuras, salvo si se guarda para
        otras veces: ver grupos.py.  Ese viene en CLN y CX0..CY1.
        """
        e = self.e
        self._saca_capa()
        self._ver_cierra()
        self._grupo_cierra()

        # lo mismo sobre lo mismo da lo mismo, salvo que cuente lo de más abajo
        e.pon('UMIS', (1 - (0 < e.MODO) * (0 < e.NCAPA) * (1 - e.AIS)) * (1 - e.TKA))
        e.pon('UPIX', 1 << 40)

        def pixel():
            e.pon('PIX', e.lee(e.I + self.LZ))
            e.si(e.SINP, lambda: e.pon('UVAL', VACIO),
                 lambda: e.pon('UVAL', e.lee(e.PLA + e.I)))
            e.escribe(e.I + self.LZ, e.UVAL)
            e.si(e.PIX < VACIO, visible)

        def visible():
            e.pon('AA', 255)
            e.si(e.MSK, lambda: e.pon('AA', e.lee(self._plano(e.MSK) + e.I)))
            e.si(e.AA + e.KNO, lambda: e.si(
                igual(e.PIX, e.UPIX) * igual(e.UVAL, e.UDEB)
                * igual(e.AA, e.UMSK) * e.UMIS,
                lambda: e.escribe(e.I + self.LZ, e.URES), distinto))

        def distinto():
            e.pon('UPIX', e.PIX)
            e.pon('UDEB', e.UVAL)
            e.pon('UMSK', e.AA)
            e.pon('COLOR', e.PIX % (1 << 24))
            self._desglosa('PIX', 'CR', 'CG', 'CB', 'A')
            self.compone()
            e.pon('URES', e.lee(e.I + self.LZ))
        # opaca y sola en una vacía, ya está donde tiene que estar
        e.si(e.SINP * igual(e.ALFA, 255) * igual(e.MSK + e.KNO + e.GRK, 0)
             * (igual(e.MODO, 0) + e.AIS), lambda: e.pon('CVAC', 1))
        e.si(e.CVAC, lambda: e.pon('CLN', 0), lambda: e.si(
            e.GRK, lambda: (self._grupo_guarda(), self._grupo_compone(),
                            e.si(e.GRCERO, self._grupo_no_sirve)),
            lambda: (e.pon('CLN', 0), e.pon('UBOR', e.BORDES),
                     self._en_caja(pixel),
                     # una capa transparente no es un borde; los de dentro ya
                     # se contaron al pintarlos
                     e.pon('BORDES', e.UBOR))))
        # si algo no cupo, lo guardado puede no estar entero
        e.si(e.GRNO * e.GRNE, self._grupos_vacia)

    def transfiere(self):
        """Un valor de la función /TR de una máscara: GNIV pasa a GVAL."""
        e = self.e
        e.escribe(e.GNIV + self.TRF, e.GVAL)
        e.pon('TRANS', 1)

    def cierra_mascara(self):
        """Convierte la capa en la máscara MSK; TIPO, y el fondo en PR PG PB.

        Solo vale dentro de la caja de recorte vigente, CX0..CY1: mientras dure
        la máscara, el recorte no puede crecer.
        """
        e = self.e
        self.vuelca()
        e.pon('BCLN', self._plano(e.MSK))

        def valor(r, g, b_):
            return (r * 30 + g * 59 + b_ * 11 + 50) // 100
        # fuera de la capa solo está el fondo
        e.pon('AA', igual(e.TIPO, 1) * valor(e.PR, e.PG, e.PB))
        e.si(e.TRANS, lambda: e.pon('AA', e.lee(e.AA + self.TRF)))
        self._caja_de_recorte()
        self._en_caja(lambda: e.escribe(e.BCLN + e.I, e.AA))
        self._saca_capa()
        self._ver_repone()
        e.pon('UPIX', 1 << 40)

        def pixel():
            e.pon('PIX', e.lee(e.I + self.LZ))
            e.escribe(e.I + self.LZ, e.lee(e.PLA + e.I))
            e.si(1 - igual(e.PIX, e.UPIX), otro)
            e.escribe(e.BCLN + e.I, e.A)

        def otro():
            e.pon('UPIX', e.PIX)
            self._desglosa('PIX', 'CR', 'CG', 'CB', 'A')

            def luz():
                for c, f in (('CR', e.PR), ('CG', e.PG), ('CB', e.PB)):
                    e.pon(c, (getattr(e, c) * e.A + f * (255 - e.A) + 127)
                          // 255)
                e.pon('A', valor(e.CR, e.CG, e.CB))
            e.si(igual(e.TIPO, 1), luz)
            e.si(e.TRANS, lambda: e.pon('A', e.lee(e.A + self.TRF)))
        # si nadie ha pintado, todo es fondo y ya está puesto
        e.si(1 - e.CVAC, lambda: self._en_caja(pixel))
        e.pon('TRANS', 0)

    # --- planos apartados ---
    # Cuando no caben más, la máscara de un q ocupa el plano de la de fuera, que
    # se guarda comprimido en APA y vuelve con su Q: es una pila.  Solo cambia lo
    # que hay dentro del recorte, y solo eso se guarda.  Cada celda es un tramo de
    # píxeles iguales, valor + 2^34 · cuántos, o tres cortos de 20 bits.
    APA = APAFIN = None         # lo pone quien reparte la cinta

    def aparta_plano(self):
        """Guarda el plano USO dentro de CX0..CY1.  VIS = ha cabido"""
        e = self.e
        self.vuelca()
        # las capas sin abrir aún escribirían en él
        e.si(e.SINAB, self._abre_ya)
        self._caja_de_recorte()
        e.pon('VIS', 1)
        e.pon('API', e.APP)
        for n in ('APV', 'APL', 'APB', 'APC'):
            e.pon(n, 0)

        def celda(v):
            e.si(e.API + self.APA + 16 < self.APAFIN, lambda: (
                e.escribe(e.API + self.APA, v), e.pon('API', e.API + 1)),
                lambda: e.pon('VIS', 0))

        def cortos():
            celda(e.APB + (1 << 62))
            e.pon('APB', 0)
            e.pon('APC', 0)

        def tramo():
            def corto():
                e.pon('APB', e.APB * (1 << 20) + e.APL * 256 + e.APV)
                e.pon('APC', e.APC + 1)
                e.si(igual(e.APC, 3), cortos)
            e.si((e.APL < 4096) * (e.APV < 256), corto, lambda: (
                e.si(e.APC, cortos), celda(e.APL * (1 << 34) + e.APV)))

        def fila():
            e.pon('APA_', self._plano(e.USO) + e.APY * e.W)
            e.pon('APF', e.APA_ + e.PX1)
            e.pon('APA_', e.APA_ + e.PX0)

            def pixel():
                e.pon('APT', e.lee(e.APA_))

                def otro():
                    e.si(e.APL, tramo)
                    e.pon('APV', e.APT)
                    e.pon('APL', 0)
                e.si(igual(e.APT, e.APV), lambda: None, otro)
                e.pon('APL', e.APL + 1)
                e.pon('APA_', e.APA_ + 1)
            e.mientras(e.APA_ < e.APF, pixel)
            e.pon('APY', e.APY + 1)
        e.pon('APY', e.PY0)
        e.mientras((e.APY < e.PY1) * e.VIS, fila)
        e.si(e.APL, tramo)
        e.si(e.APC, cortos)

        def hecho():
            for k, v in enumerate((e.APP, e.USO, e.PX0, e.PY0, e.PX1, e.PY1)):
                e.escribe(e.API + (self.APA + k), v)
            e.pon('APP', e.API + 6)
            e.pon('APN', e.APN + 1)
        e.si(e.VIS, hecho)

    def repone_planos(self):
        """Q: vuelven los planos que se apartaron dentro; quedan APQ"""
        e = self.e

        def uno():
            e.pon('API', e.APP + (self.APA - 6))
            for k, n in enumerate(('APP', 'APB', 'APC', 'APY', 'APX', 'APF')):
                e.pon(n, e.lee(e.API + k))
            e.pon('API', e.APP + self.APA)
            e.si(e.APX <= e.APC, lambda: (      # caja vacía
                e.pon('APX', e.APC), e.pon('APF', 0)))
            e.pon('APX', e.APX - e.APC)         # ancho de la caja
            e.pon('APF', self._plano(e.APB) + e.APF * e.W + e.APC)
            e.pon('APA_', self._plano(e.APB) + e.APY * e.W + e.APC)
            e.pon('APY', e.APX)                 # lo que queda de la fila
            e.si(igual(e.APX, 0), lambda: e.pon('APF', 0))

            def celda():
                e.pon('APT', e.lee(e.API))
                e.pon('API', e.API + 1)

                def largo():
                    e.pon('APL', e.APT // (1 << 34))
                    e.pon('APV', e.APT % (1 << 34))
                    llena()

                def tres():
                    for k in (2, 1, 0):
                        e.pon('APV', e.APT // (1 << 20 * k) % (1 << 20))
                        e.pon('APL', e.APV // 256)
                        e.pon('APV', e.APV % 256)
                        llena()
                e.si(e.APT < (1 << 62), largo, tres)

            def llena():
                e.mientras(e.APL, punto)

            def punto():
                e.escribe(e.APA_, e.APV)
                e.pon('APA_', e.APA_ + 1)
                e.pon('APL', e.APL - 1)
                e.pon('APY', e.APY - 1)
                e.si(igual(e.APY, 0), lambda: (
                    e.pon('APY', e.APX), e.pon('APA_', e.APA_ + e.W - e.APX)))
            e.mientras(e.APA_ < e.APF, celda)
            e.pon('APN', e.APN - 1)
        e.si(e.APQ < e.APN, self.vuelca)
        e.mientras(e.APQ < e.APN, uno)

    def suelto(self):
        """Compone el píxel PI con PR PG PB, ALFA, MODO, MSK y el recorte CLN."""
        e = self.e
        self.vuelca()
        self._cambia()
        for d, c in (('CR', e.PR), ('CG', e.PG), ('CB', e.PB), ('I', e.PI)):
            e.pon(d, c)
        e.pon('COLOR', (e.CB * 256 + e.CG) * 256 + e.CR)
        e.si(e.CLN, lambda: e.pon('BCL', (e.CLN - 1) * e.NPX + self.CL))
        e.pon('A', 255)
        self.compone()

    def recorta(self):
        """Interseca el recorte con el camino acumulado y deja el resultado en NIVEL.

        NIVEL puede ser el nivel activo (se reescribe) o uno libre (el anterior
        se conserva para cuando Q lo recupere).
        """
        e = self.e
        self._max('CX0', e.CX0, e.MINX)
        self._max('CY0', e.CY0, e.MINY)
        self._min('CX1', e.CX1, e.MAXX)
        self._min('CY1', e.CY1, e.MAXY)
        if self._cenidas:
            # lo pendiente sigue si la máscara se reescribe en su sitio
            e.si(e.VIG, lambda: e.si(e.TROZOS * igual(e.CLN, e.NIVEL),
                                     self._vuelca_fuera, self.vuelca))
        e.si(e.CLN, lambda: e.pon('BCL', (e.CLN - 1) * e.NPX + self.CL))
        e.pon('T', e.NPL - e.USO)
        e.si(e.T < e.NIVEL, lambda: e.pon('NIVEL', e.T))
        e.pon('BCLN', (e.NIVEL - 1) * e.NPX + self.CL)
        self._nivel_nuevo(e.NIVEL)

        def pixel():
            e.pon('B0', e.A)
            e.si(e.CLN * e.A, lambda: self._por(e.lee(e.BCL + e.I)))
            e.escribe(e.BCLN + e.I, e.A)
            e.pon('A', e.B0)
        self._segun_ancho(lambda: (self._barre(pixel), self._sin_lista()),
                          self._recorta_tramos)
        e.pon('CLN', e.NIVEL)
        self.camino_vacio()

    def saca_lienzo(self):
        e = self.e
        self.vuelca()
        self._abre_ya()
        # solo las filas pedidas
        e.pon('I', e.FRY0 * e.W)
        e.si(e.FRT, lambda: e.pon('FRY1', e.FRY1 * e.W),
             lambda: e.pon('FRY1', e.NPX))

        def pixel():
            e.pon('PIX', e.lee(e.I + self.LZ))
            e.saca(e.PIX % 256)
            e.saca(e.PIX // 256 % 256)
            e.saca(e.PIX // 65536 % 256)
            e.pon('I', e.I + 1)
        e.mientras(e.I < e.FRY1, pixel)

    # --- píxeles sueltos, para quien componga por su cuenta ---
    def lee_pixel(self):
        """PR PG PB = lienzo[PI]"""
        e = self.e
        self.vuelca()
        self._abre_ya()
        e.pon('PIX', e.lee(e.PI + self.LZ))
        e.pon('PR', e.PIX % 256)
        e.pon('PIX', e.PIX // 256)
        e.pon('PG', e.PIX % 256)
        e.pon('PB', e.PIX // 256 % 256)

    def escribe_pixel(self):
        e = self.e
        self.vuelca()
        self._cambia()
        e.escribe(e.PI + self.LZ, (e.PB * 256 + e.PG) * 256 + e.PR)

    def se_ve(self):
        """VIS = el píxel PI pasa la máscara del nivel NVL (0 = no hay)"""
        e = self.e
        e.pon('VIS', 1)
        e.si(e.NVL, lambda: e.pon(
            'VIS', ex(0) < e.lee((e.NVL - 1) * e.NPX + self.CL + e.PI)))

    def trozo(self, *pasos):
        """Texto suelto de unas órdenes, con el puntero en 0 al entrar y salir."""
        e = self.e
        assert e.pos == 0 and not e.out
        for p in pasos:
            p()
        t = e.texto()
        e.out = []
        return t

    # --- camino guardado: 5 celdas por segmento (x0 y0 x1 y1 marca) ---
    # marca: 1 empieza subcamino, +2 lo cierra, 4 cierre implícito (no se traza)
    def nuevo_camino(self):
        e = self.e
        e.pon('NS', 0)
        e.pon('VLISTO', 0)
        e.pon('INICIO', 0)
        for n in ('CUX', 'CUY', 'SUX', 'SUY'):
            e.pon(n, self.B)

    def _punto(self):
        """(MXS,MXM),(MYS,MYM) -> X1, Y1 con sesgo y acotado"""
        e = self.e
        tope = self.B - MARGEN if self.B > 2 * MARGEN else self.B - 1
        for s, m, d in (('MXS', 'MXM', 'X1'), ('MYS', 'MYM', 'Y1')):
            mm = getattr(e, m)
            e.si(ex(tope) < mm, lambda m=m: e.pon(m, tope))
            e.si(getattr(e, s), lambda d=d, mm=mm: e.pon(d, self.B - mm),
                 lambda d=d, mm=mm: e.pon(d, mm + self.B))

    def _guarda(self, n, base, marca, fin):
        """segmento[n] = X0 Y0 X1 Y1 marca; n es una celda y avanza"""
        e = self.e
        nn = getattr(e, n)

        def cabe():
            e.pon('Q', nn * 5 + base)
            for k, c in enumerate((e.X0, e.Y0, e.X1, e.Y1, marca)):
                e.escribe(e.Q + k, c)
            e.pon(n, nn + 1)
        e.si(nn * 5 + base < fin, cabe)

    def _guarda_camino(self, marca):
        self._guarda('NS', self.e.ORI, marca, self.SEG2)

    def _vierte(self):
        """El camino ya no cabe: lo guardado pasa al acumulador, que es lo que
        haría `ejecuta` al rellenar o recortar, y se sigue con la lista vacía.

        Los subcaminos acabados se van y el que está a medias pasa al principio
        de la lista.  Si es él solo el que no cabe se queda el último tramo, para
        que lo que venga no parezca el primero.

        Todavía no se sabe si se va a trazar: por si acaso, lo que haría el trazo
        va a otro acumulador.  Si el anterior así de largo no se trazó, y desde
        entonces no se ha trazado nada ni ha cambiado el trazo, se ahorra.
        """
        e = self.e
        self._min('CX1', e.CX1, e.W)
        self._min('CY1', e.CY1, e.H)
        e.si(1 - e.VERT, lambda: (
            self._region(), self._empieza_vueltas(),
            e.pon('VFIR', (((e.TR * 256 + e.TG) * 256 + e.TB) * (1 << 36))
                  + e.ANCHO + 1)))
        e.pon('VERT', 1)
        e.si(e.INICIO, lambda: e.pon('VK', e.INICIO),
             lambda: e.pon('VK', e.NS - (e.INICIO < e.NS)))
        antes, self._cenidas = self._cenidas, True
        e.pon('BASE', e.ORI)
        e.pon('IS', 0)
        e.mientras(e.IS < e.VK, lambda: (
            self._carga(e.IS), self._junta(), e.pon('IS', e.IS + 1)))
        self._sueltan_todas()
        e.si(e.VLISTO * (1 - igual(e.VFIR, e.VNOF)), self._vierte_trazo)
        self._cenidas = antes
        e.pon('BASE', e.ORI)
        e.pon('VPIDE', e.NS)
        e.pon('IS', e.VK)
        e.pon('NS', 0)
        e.pon('INICIO', 0)
        e.mientras(e.IS < e.VPIDE, lambda: (
            self._carga(e.IS), self._guarda_camino(e.FL),
            e.pon('IS', e.IS + 1)))
        e.pon('VPIDE', 0)

    def _vierte_trazo(self):
        e = self.e
        self._cambia_acumulador()

        def primero():
            self.camino_vacio()
            self._region()
        e.si(1 - e.VTZ, primero)
        e.pon('VTZ', 1)
        e.pon('BASE', e.ORI)
        e.pon('NT', e.VK)
        self._prepara_guiones()
        self._contorno_del_trazo()
        self._cambia_acumulador()

    def _contorno_del_trazo(self):
        """Acumula el trazo de los NT segmentos de la lista BASE"""
        e = self.e
        self._pluma()
        self._simplifica()
        e.si(e.GN, self._guiones)
        self._traza_lista()

    def _cambia_acumulador(self):
        """El del trazo por el normal, y al revés.  Solo las filas visibles."""
        e = self.e

        def zona(a, z, d):
            e.pon('Q', a)

            def una():
                e.pon('T', e.lee(e.Q))
                e.escribe(e.Q, e.lee(e.Q + d))
                e.escribe(e.Q + d, e.T)
                e.pon('Q', e.Q + 1)
            e.mientras(e.Q < z, una)
        self._min('U', e.CY1 + 2, e.H + 1)
        e.pon('U', e.U * (e.W + 1) * 2 + self.ACC)
        self._min('U', e.U, self.LZ)        # detrás está el lienzo
        zona(e.CY0 * (e.W + 1) * 2 + self.ACC, e.U, self.ACC2 - self.ACC)
        zona(self.TL, self.TLX, self.TL2 - self.TL)
        for n in ('MINX', 'MINY', 'MAXX', 'MAXY', 'TROZOS', 'LIMITE'):
            e.pon('T', getattr(e, n))
            e.pon(n, getattr(e, 'V' + n))
            e.pon('V' + n, e.T)

    def _tira_trazo(self):
        e = self.e
        e.pon('VTZ', 0)
        self._trazo_nuevo()
        for a, z in ((self.ACC2, self.TL2), (self.TL2, self.TL2 + self.TLX - self.TL)):
            e.pon('Q', a)
            e.mientras(e.Q < z, lambda: (e.escribe(e.Q, 0), e.pon('Q', e.Q + 1)))

    def _tira_vertido(self):
        """Lo vertido no se ha usado"""
        e = self.e
        e.pon('VERT', 0)
        e.pon('VMU', 0)
        for a, z in ((self.ACC, self.LZ), (self.TL, self.TLX)):
            e.pon('Q', a)
            e.mientras(e.Q < z, lambda: (e.escribe(e.Q, 0), e.pon('Q', e.Q + 1)))
        self.camino_vacio()

    def _cierre_implicito(self):
        e = self.e

        def cierra():
            e.pon('X0', e.CUX)
            e.pon('Y0', e.CUY)
            e.pon('X1', e.SUX)
            e.pon('Y1', e.SUY)
            self._guarda_camino(4)
        e.si((e.INICIO < e.NS) * (1 - igual(e.CUX, e.SUX) * igual(e.CUY, e.SUY)),
             cierra)

    def mueve(self):
        """m"""
        self._cierre_implicito()
        self._punto()
        self._mueve_a()

    def _mueve_a(self):
        e = self.e
        for a, c in (('CUX', 'X1'), ('CUY', 'Y1'), ('SUX', 'X1'), ('SUY', 'Y1')):
            e.pon(a, getattr(e, c))
        e.pon('INICIO', e.NS)
        e.pon('MOVIDO', 1)

    def linea(self):
        """l"""
        self._punto()
        self._linea_a()

    def _linea_a(self):
        e = self.e
        e.pon('X0', e.CUX)
        e.pon('Y0', e.CUY)
        e.pon('FL', igual(e.INICIO, e.NS))
        e.pon('MOVIDO', 0)
        # los tramos nulos solo cuentan si abren el subcamino (un punto), y
        # solo mientras no llegue otro que no lo sea: ese ocupa su sitio
        e.pon('T', igual(e.X0, e.X1) * igual(e.Y0, e.Y1))
        e.si(e.NULO * (1 - e.T) * (1 - e.FL), lambda: (
            e.pon('NS', e.NS - 1), e.pon('FL', 1)))
        e.pon('NULO', e.NULO * (1 - e.FL) * e.T + e.FL * e.T)
        e.si(e.FL + 1 - e.T, lambda: self._guarda_camino(e.FL))
        e.pon('CUX', e.X1)
        e.pon('CUY', e.Y1)

    def _fija(self, s, m, d):
        e = self.e
        tope = self.B - MARGEN if self.B > 2 * MARGEN else self.B - 1
        mm = getattr(e, m)
        e.si(ex(tope) < mm, lambda: e.pon(m, tope))
        e.si(getattr(e, s), lambda: e.pon(d, self.B - mm),
             lambda: e.pon(d, mm + self.B))

    def orden(self):
        """Ejecuta OP con los puntos M, N y O.

        re: M, N y O son tres esquinas seguidas y la cuarta sale de ellas.
        c:  M y N son los controles y O el final.  6 es lo mismo (v), con el
        punto actual como primer control.
        """
        e = self.e
        e.si((ex(self.max_seg - 100) < e.NS) * (1 - e.APART)
             * igual(e.TACU, 0), self._vierte)
        e.pon('VPIDE', (ex(self.max_seg - 400) < e.NS) * (1 - e.VLISTO))
        for p, q in (('M', 'A'), ('N', 'B'), ('O', 'C')):
            for c in 'XY':
                self._fija(p + c + 'S', p + c + 'M', 'B' + c + q)
        e.si(igual(e.OP, 6), lambda: (
            e.pon('BXA', e.CUX), e.pon('BYA', e.CUY), e.pon('OP', 4)))
        self._orden()

    def orden_paquete(self):
        """`orden` con los puntos en PAQM, PAQN y PAQO"""
        self._abre_paquete()
        self.orden()

    def _abre_paquete(self):
        e = self.e
        for p in 'MNO':
            q = getattr(e, 'PAQ' + p)
            for c, v in (('X', q % PAQUETE), ('Y', q // PAQUETE)):
                e.pon('T', v)
                e.pon(p + c + 'S', e.T % 2)
                e.pon(p + c + 'M', e.T // 2)

    def _puntos_de_paquete(self):
        """(BXA,BYA), (BXB,BYB) y (BXC,BYC) = PAQM, PAQN y PAQO"""
        self._abre_paquete()
        for p, q in (('M', 'A'), ('N', 'B'), ('O', 'C')):
            for c in 'XY':
                self._fija(p + c + 'S', p + c + 'M', 'B' + c + q)

    def _orden(self, finura=32):
        """OP con los puntos ya en (BXA,BYA), (BXB,BYB) y (BXC,BYC)

        Con `finura` 32 la cuerda se aparta hasta 0,1 px; con 8, 0,025.
        """
        e = self.e

        def empieza():
            self._cierre_implicito()
            e.pon('X1', e.BXA)
            e.pon('Y1', e.BYA)
            self._mueve_a()

        def cuantos():
            """TOT tramos, según lo que se curve"""
            e.pon('LEN', 0)
            for c in 'XY':
                p0 = getattr(e, 'CU' + c)
                a, b_, f = (getattr(e, 'B' + c + k) for k in 'ABC')
                for u, v, w in ((p0, a, b_), (a, b_, f)):
                    e.pon('U', u + w)
                    e.pon('V', v + v)
                    e.si(e.U < e.V, lambda: e.pon('T', e.V - e.U),
                         lambda: e.pon('T', e.U - e.V))
                    e.si(e.LEN < e.T, lambda: e.pon('LEN', e.T))
            e.mientras((e.TOT * e.TOT * finura < e.LEN) * (e.TOT < 64),
                       lambda: e.pon('TOT', e.TOT + 1))
            e.pon('DEN', e.TOT * e.TOT * e.TOT)
            for c in 'XY':          # P0 se pierde al avanzar CUX, CUY
                e.pon('PXX' if c == 'X' else 'PYY', getattr(e, 'CU' + c))

        e.si(igual(e.OP, 1) + igual(e.OP, 5), empieza)
        e.pon('TOT', igual(e.OP, 2) + igual(e.OP, 4) + igual(e.OP, 5) * 3)
        e.si(igual(e.OP, 4), cuantos)
        e.pon('KC', 1)

        def tramo():
            def curva():
                e.pon('UC', e.TOT - e.KC)
                e.pon('A', e.UC * e.UC * e.UC)
                e.pon('M', e.UC * e.UC * e.KC * 3)
                e.pon('N', e.UC * e.KC * e.KC * 3)
                e.pon('P', e.KC * e.KC * e.KC)
                for d, p0, c in (('X1', e.PXX, 'X'), ('Y1', e.PYY, 'Y')):
                    a, b_, f = (getattr(e, 'B' + c + k) for k in 'ABC')
                    e.pon(d, (p0 * e.A + a * e.M + b_ * e.N + f * e.P
                              + e.DEN // 2) // e.DEN)

            def recta():
                e.pon('X1', e.BXA)
                e.pon('Y1', e.BYA)
                e.si(igual(e.OP, 5), lambda: (
                    e.si(igual(e.KC, 1), lambda: (
                        e.pon('X1', e.BXB), e.pon('Y1', e.BYB))),
                    e.si(igual(e.KC, 2), lambda: (
                        e.pon('X1', e.BXC), e.pon('Y1', e.BYC))),
                    e.si(igual(e.KC, 3), lambda: (
                        self._cuarta('X1', e.BXA, e.BXB, e.BXC),
                        self._cuarta('Y1', e.BYA, e.BYB, e.BYC)))))
            e.si(igual(e.OP, 4), curva, recta)
            self._linea_a()
            e.pon('KC', e.KC + 1)
        e.mientras(e.KC <= e.TOT, tramo)
        e.si(igual(e.OP, 3) + igual(e.OP, 5), self.cierra)

    # --- contornos de glifo ---
    def _aparta(self):
        """Guarda el camino a medio construir y empieza otro detrás.

        Con texto entre `re` y `f` el camino sigue vivo; `ejecuta` lo repone.
        """
        e = self.e

        def guarda():
            for a, c in self._APARTADO:
                e.pon(a, getattr(e, c))
            e.pon('APART', 1)
        e.si(1 - e.APART, guarda)
        # y detrás de los glifos que esperan para recortar
        e.pon('ORI', (e.APNS + e.TACU) * 5 + self.SEG)
        self.nuevo_camino()

    _APARTADO = (('APNS', 'NS'), ('APINI', 'INICIO'), ('APCX', 'CUX'),
                 ('APCY', 'CUY'), ('APSX', 'SUX'), ('APSY', 'SUY'))

    def recorta_texto(self):
        """El camino pasa a ser el de todos los glifos pintados con ACUMULA.

        El siguiente `ejecuta` recorta con su unión y repone lo apartado.
        """
        e = self.e
        e.pon('T0M', e.TACU)
        e.pon('TACU', 0)
        self._aparta()
        e.pon('NS', e.T0M)
        e.pon('INICIO', e.NS)

    def _repone(self):
        e = self.e
        for a, c in self._APARTADO:
            e.pon(c, getattr(e, a))
        e.pon('ORI', self.SEG)
        e.pon('APART', 0)
        e.pon('NULO', 0)

    def _tope(self):
        return self.B - MARGEN if self.B > 2 * MARGEN else self.B - 1

    def _a_pantalla(self, d, a, c):
        """d = (x*a + y*c)/UPM en 1/256 px, con sesgo y acotado.  A medias se
        redondea hacia arriba, también lo negativo: da igual correrlo después"""
        e = self.e
        e.pon('P', 0)
        e.pon('N', 0)
        for v, vs, m in (('MXM', 'MXS', a), ('MYM', 'MYS', c)):
            e.pon('T', getattr(e, v) * getattr(e, 'T%dM' % m))
            s = getattr(e, 'T%dS' % m)
            e.si((s + getattr(e, vs)) % 2,
                 lambda: e.pon('N', e.N + e.T), lambda: e.pon('P', e.P + e.T))
        tope = self._tope()

        def lejos():
            e.si(ex(tope) < e.T, lambda: e.pon('T', tope))

        def menos():
            e.pon('T', (e.N - e.P + (e.UPM - 1) // 2) // e.UPM)
            lejos()
            e.pon(d, self.B - e.T)

        def mas():
            e.pon('T', (e.P - e.N + e.UPM // 2) // e.UPM)
            lejos()
            e.pon(d, e.T + self.B)
        e.si(e.P < e.N, menos, mas)

    def contorno(self):
        """Añade al camino un punto de un contorno de glifo.

        M es el punto en unidades de fuente y T0..T3 la matriz [a b c d] en 1/256 px
        por em; T4 y T5, el sitio, los pone `letra_guarda`.  CCL: 0 en la curva, 1 control cuadrático (TrueType),
        2 control cúbico (CFF).  CPRI: 1 empieza contorno, 2 empieza glifo.
        CFIN: 1 último punto del contorno, que se cierra.

        El glifo se construye detrás del camino que hubiera a medias; el
        siguiente `ejecuta` pinta solo el glifo y repone lo apartado.
        """
        e = self.e

        def abre():
            for n in ('KPEN', 'KFUE'):
                e.pon(n, 0)
            e.pon('KABRE', 1)
        e.si(igual(e.CPRI, 2), self._aparta)
        e.si(e.CPRI, abre)
        self._a_pantalla('KPX', 0, 2)
        self._a_pantalla('KPY', 1, 3)
        e.pon('KCL', e.CCL)
        e.pon('KPASO', 1)

        def medio(qx, qy):
            e.pon('BXC', (qx + e.KPX) // 2)
            e.pon('BYC', (qy + e.KPY) // 2)
            e.pon('KPOS', 1)

        def a_punto():
            e.pon('BXC', e.KPX)
            e.pon('BYC', e.KPY)

        def une():
            """OP y controles para ir hasta BXC, BYC con lo pendiente"""
            e.pon('OP', 2)

            def cuadratica():
                e.pon('OP', 4)
                for c in 'XY':
                    q = getattr(e, 'KQ' + c)
                    e.pon('B%sA' % c, (q * 2 + getattr(e, 'CU' + c) + 1) // 3)
                    e.pon('B%sB' % c, (q * 2 + getattr(e, 'B%sC' % c) + 1) // 3)

            def cubica():
                e.pon('OP', 4)
                for c in 'XY':
                    e.pon('B%sA' % c, getattr(e, 'KQ' + c))
                    e.pon('B%sB' % c, getattr(e, 'KR' + c))
            e.si(igual(e.KPEN, 1), cuadratica)
            e.si(igual(e.KPEN, 2), cubica)
            e.pon('KPEN', 0)

        def primero():
            def fuera():
                def recuerda():
                    e.pon('KFX', e.KPX)
                    e.pon('KFY', e.KPY)
                    e.pon('KFUE', 1)

                def empieza_en_medio():
                    medio(e.KFX, e.KFY)
                    e.pon('OP', 1)
                e.si(e.KFUE, empieza_en_medio, recuerda)
            e.si(e.KCL, fuera, lambda: (a_punto(), e.pon('OP', 1)))
            e.si(e.OP, lambda: e.pon('KABRE', 0))

        def otro():
            # KPOS: 1 el punto pasa a control pendiente, 2 hay que unir
            def control():
                def segundo():
                    e.pon('KRX', e.KPX)
                    e.pon('KRY', e.KPY)
                    e.pon('KPEN', 2)
                e.si(igual(e.KCL, 2) * igual(e.KPEN, 1), segundo,
                     lambda: e.si(e.KPEN, lambda: (medio(e.KQX, e.KQY),
                                                   e.pon('KPOS', 3)),
                                  lambda: e.pon('KPOS', 1)))
            e.si(e.KCL, control, lambda: (a_punto(), e.pon('KPOS', 2)))

        def paso():
            e.pon('OP', 0)
            e.pon('KPOS', 0)

            def punto():
                e.si(e.KABRE, primero, otro)

            def final():
                e.pon('BXC', e.SUX)
                e.pon('BYC', e.SUY)
                e.pon('KPOS', 2 * (0 < e.KPEN))
            e.si(e.KPASO < 3, punto)
            e.si(igual(e.KPASO, 3), final)
            e.si(ex(1) < e.KPOS, une)
            e.si(igual(e.KPASO, 4), lambda: e.pon('OP', 3))
            e.si(e.OP < 3, lambda: (e.pon('BXA', e.BXC), e.pon('BYA', e.BYC)))
            self._orden(finura=FINURA_GLIFO * (1 + 255 * e.LETZ))

            def pendiente():
                e.pon('KQX', e.KPX)
                e.pon('KQY', e.KPY)
                e.pon('KPEN', 1)
            e.si(e.KPOS % 2, pendiente)

            # tras el último punto: el primero si era un control, y cerrar
            e.pon('KPASO', (e.KPASO + 1) * e.CFIN)
            e.si(igual(e.KPASO, 2), lambda: e.si(
                e.KFUE * (1 - e.KABRE),
                lambda: (e.pon('KPX', e.KFX), e.pon('KPY', e.KFY),
                         e.pon('KCL', 1)),
                lambda: e.pon('KPASO', 3)))
            e.si((ex(2) < e.KPASO) * e.KABRE + (ex(4) < e.KPASO),
                 lambda: e.pon('KPASO', 0))
        e.mientras(e.KPASO, paso)

    def _cuarta(self, d, a, b_, c):
        """d = a + c - b, sin bajar de cero"""
        e = self.e
        e.pon('U', a + c)
        e.si(b_ < e.U, lambda: e.pon(d, e.U - b_), lambda: e.pon(d, 0))

    def cierra(self):
        """h"""
        e = self.e

        def hay():
            def marca():
                e.pon('Q', e.NS * 5 + e.ORI - 1)
                e.escribe(e.Q, e.lee(e.Q) + 2)

            def tramo():
                e.pon('X0', e.CUX)
                e.pon('Y0', e.CUY)
                e.pon('X1', e.SUX)
                e.pon('Y1', e.SUY)
                self._guarda_camino(2)
            e.si(igual(e.CUX, e.SUX) * igual(e.CUY, e.SUY), marca, tramo)
            e.pon('CUX', e.SUX)
            e.pon('CUY', e.SUY)

        def solo():     # m h: un punto
            for d, c in (('X0', 'SUX'), ('Y0', 'SUY'),
                         ('X1', 'SUX'), ('Y1', 'SUY')):
                e.pon(d, getattr(e, c))
            self._guarda_camino(3)
        e.si(e.INICIO < e.NS, hay, lambda: e.si(e.MOVIDO, solo))
        e.pon('MOVIDO', 0)
        e.pon('INICIO', e.NS)

    def _carga(self, i):
        """X0 Y0 X1 Y1 FL = segmento i de la lista BASE"""
        e = self.e
        e.pon('Q', ex(i) * 5 + e.BASE)
        for k, n in enumerate(('X0', 'Y0', 'X1', 'Y1', 'FL')):
            e.pon(n, e.lee(e.Q + k))

    # --- trazo ---
    def _normal(self):
        """NXB, NYB = normal de (X0,Y0)-(X1,Y1) con longitud HW, más SN; LEN"""
        e = self.e
        e.si(e.X0 < e.X1, lambda: e.pon('AX', e.X1 - e.X0),
             lambda: e.pon('AX', e.X0 - e.X1))
        e.si(e.Y0 < e.Y1, lambda: e.pon('AY', e.Y1 - e.Y0),
             lambda: e.pon('AY', e.Y0 - e.Y1))
        e.pon('LEN', 0)
        e.si(e.AX + e.AY, self._raiz)

        def reparte():
            e.pon('T', (e.AY * e.HW + e.LEN // 2) // e.LEN)
            e.si(e.Y0 < e.Y1, lambda: e.pon('NXB', SN - e.T),
                 lambda: e.pon('NXB', e.T + SN))
            e.pon('T', (e.AX * e.HW + e.LEN // 2) // e.LEN)
            e.si(e.X1 < e.X0, lambda: e.pon('NYB', SN - e.T),
                 lambda: e.pon('NYB', e.T + SN))
        e.si(e.LEN, reparte)

    def _raiz(self):
        """LEN = parte entera de la raíz de AX^2 + AY^2 (Newton desde arriba)"""
        e = self.e
        e.pon('V2', e.AX * e.AX + e.AY * e.AY)
        e.pon('LEN', e.AX + e.AY)
        self._newton()

    def _newton(self):
        """LEN = raíz entera de V2, bajando desde el LEN que traiga"""
        e = self.e
        e.pon('SIGUE', 1)

        def paso():
            e.pon('T', (e.LEN + e.V2 // e.LEN) // 2)
            e.pon('SIGUE', e.T < e.LEN)
            e.si(e.SIGUE, lambda: e.pon('LEN', e.T))
        e.mientras(e.SIGUE, paso)

    def ancho(self):
        """ANCHO = raíz del |determinante| de (M, N), las columnas ya escaladas

        Con una escala desigual sale la media geométrica de los dos ejes.
        """
        e = self.e
        e.pon('U', e.MXM * e.NYM)
        e.pon('V', e.MYM * e.NXM)
        e.si(igual((e.MXS + e.NYS) % 2, (e.MYS + e.NXS) % 2),
             lambda: e.si(e.U < e.V, lambda: e.pon('U', e.V - e.U),
                          lambda: e.pon('U', e.U - e.V)),
             lambda: e.pon('U', e.U + e.V))
        # busca por mitades: 2**17 / 256 = 512 px de ancho como mucho
        e.pon('ANCHO', 0)
        e.pon('V', 1 << 16)

        def paso():
            e.pon('T', e.ANCHO + e.V)
            e.si(e.T * e.T <= e.U, lambda: e.pon('ANCHO', e.T))
            e.pon('V', e.V // 2)
        e.mientras(e.V, paso)

    def _vertice(self, x, y):
        e = self.e
        e.escribe(e.NPOL * 2 + self.POL, x)
        e.escribe(e.NPOL * 2 + (self.POL + 1), y)
        e.pon('NPOL', e.NPOL + 1)

    def _circulo(self):
        """Círculo de radio HW en (PXX,PYY), en el sentido de los demás trozos"""
        e = self.e
        e.pon('KK', 0)

        def vuelta():
            self._vertice(
                e.lee(e.KK + self.TRIG) * e.HW // 1024 + e.PXX - e.HW,
                e.lee((e.KK + 8) % 32 + self.TRIG) * e.HW // 1024 + e.PYY - e.HW)
            e.pon('KK', e.KK + 1)
        e.mientras(e.KK < 32, vuelta)

    def _semicirculo(self, final):
        """Medio círculo en (PXX,PYY) hacia fuera; no pisa el tramo."""
        e = self.e
        # vector de avance con sesgo: (ny, -nx) al final, (-ny, nx) al principio
        if final:
            e.pon('AX', e.NYB)
            e.pon('AY', 2 * SN - e.NXB)
        else:
            e.pon('AX', 2 * SN - e.NYB)
            e.pon('AY', e.NXB)
        e.pon('KK', 0)

        def vuelta():
            # P + n*cos + d*sen; al principio se recorre al revés
            k = e.KK if final else 16 - e.KK
            e.pon('U', e.lee(ex(k) + self.TRIG))
            e.pon('V', e.lee((ex(k) + 24) % 32 + self.TRIG))

            def eje(p, n, d):
                return ((p * 1024 + n * e.U + d * e.V + 2048 * SN)
                        - (n + d) * 1024 - (e.U + e.V) * SN) // 1024
            self._vertice(eje(e.PXX, e.NXB, e.AX), eje(e.PYY, e.NYB, e.AY))
            e.pon('KK', e.KK + 1)
        e.mientras(e.KK < 17, vuelta)

    def _remate(self, final):
        """Remate en (PXX,PYY) con la normal NXB,NYB; el sentido lo da `final`."""
        e = self.e

        def cuadrado():
            # avance d = (ny, -nx); en el principio se resta
            if final:
                e.pon('U', e.PXX + e.NYB - SN)
                e.pon('V', e.PYY + SN - e.NXB)
                a, b_ = (e.PXX, e.PYY), (e.U, e.V)
            else:
                e.pon('U', e.PXX + SN - e.NYB)
                e.pon('V', e.PYY + e.NXB - SN)
                a, b_ = (e.U, e.V), (e.PXX, e.PYY)
            self._cuadro(a, b_)
        e.si(igual(e.REMATE, 1), lambda: self._semicirculo(final))
        e.si(igual(e.REMATE, 2), cuadrado)

    def _cuadro(self, a, b_):
        e = self.e
        for (x, y), s in ((a, 1), (b_, 1), (b_, 0), (a, 0)):
            if s:
                self._vertice(x + e.NXB - SN, y + e.NYB - SN)
            else:
                self._vertice(x + SN - e.NXB, y + SN - e.NYB)

    def _une(self):
        """Unión en (PXX,PYY) entre las normales NXA,NYA y NXB,NYB."""
        e = self.e
        # productos con sesgo: solo se comparan sumas de positivos
        e.pon('U', e.NXA * e.NYB + (e.NYA + e.NXB) * SN)
        e.pon('V', e.NYA * e.NXB + (e.NXA + e.NYB) * SN)
        e.pon('CRUZ', e.V < e.U)
        e.pon('T', igual(e.U, e.V))
        e.si(e.CRUZ, lambda: e.pon('SENO', e.U - e.V),
             lambda: e.pon('SENO', e.V - e.U))
        # DOT = HW^2 + n1.n2, que nunca es negativo salvo redondeo
        e.pon('U', e.NXA * e.NXB + e.NYA * e.NYB + e.HW * e.HW + 2 * SN * SN)
        e.pon('V', (e.NXA + e.NXB + e.NYA + e.NYB) * SN)
        e.si(e.V < e.U, lambda: e.pon('DOT', e.U - e.V),
             lambda: e.pon('DOT', 0))
        def afina():
            """Casi opuestas, DOT es resta de números parecidos: sale mejor de
            SENO^2 / (HW^2 - n1.n2)."""
            e.pon('KK', e.HW // 4096 + 1)
            e.pon('U', e.SENO // e.KK)
            e.pon('DOT', e.U * e.U
                  // ((e.HW * e.HW * 2 - e.DOT) // e.KK // e.KK + 1))
        e.si(e.DOT * 8 < e.HW * e.HW, afina)
        # seguidos en línea recta: no hay hueco que tapar
        e.pon('T', e.T * (e.HW * e.HW < e.DOT))

        def esquina():
            def lado(primera, fuera=True):
                nx, ny = ((e.NXA, e.NYA) if primera else (e.NXB, e.NYB))
                menos = (lambda: self._vertice(e.PXX + SN - nx, e.PYY + SN - ny))
                mas = (lambda: self._vertice(e.PXX + nx - SN, e.PYY + ny - SN))
                e.si(e.CRUZ, *((menos, mas) if fuera else (mas, menos)))

            def punta():
                for a, b_, p, d in (('NXA', 'NXB', 'PXX', 'U'),
                                    ('NYA', 'NYB', 'PYY', 'V')):
                    s = getattr(e, a) + getattr(e, b_)
                    pp = getattr(e, p)
                    e.pon('KK', s)
                    e.pon('T', e.KK < 2 * SN)
                    e.si(e.T, lambda: e.pon('KK', 2 * SN - e.KK),
                         lambda: e.pon('KK', e.KK - 2 * SN))
                    e.pon('KK', e.KK * (e.HW * e.HW) // e.DOT)
                    # hasta media página de sesgo: dirección exacta y a tiro
                    # de cualquier punto que se vea
                    e.si(ex(self.B // 2) < e.KK,
                         lambda: e.pon('KK', self.B // 2))
                    e.si(igual(e.T, e.CRUZ), lambda: e.pon(d, pp + e.KK),
                         lambda: e.pon(d, pp - e.KK))
                self._vertice(e.U, e.V)

            def arco():
                """Puntos intermedios del arco de fuera, de cuarto en cuarto.

                Hasta 90 grados salen tres, de mezclar n1 y n2 en octavos.  Con
                más, el arco se parte en la prolongación del primer tramo y
                salen quince: n1 y n2 casi opuestas no se pueden mezclar.
                """
                e.pon('ARCO', 8 + (e.DOT < e.HW * e.HW) * 8)
                # avance del primer tramo, con el signo que luego pone CRUZ
                e.si(e.CRUZ,
                     lambda: (e.pon('MEDX', 2 * SN - e.NYA),
                              e.pon('MEDY', e.NXA)),
                     lambda: (e.pon('MEDX', e.NYA),
                              e.pon('MEDY', 2 * SN - e.NXA)))
                e.pon('KK', 3 - e.ARCO // 8)

                def entre(a, b_):
                    for d, n in zip(('ARX', 'ARY', 'BRX', 'BRY'), a + b_):
                        e.pon(d, getattr(e, n))

                def punto():
                    # T = peso del extremo A..R; 8 - T, el de B..R
                    e.si(e.CRUZ, lambda: e.pon('T', e.KK),
                         lambda: e.pon('T', e.ARCO - e.KK))
                    n1, n2, m = ('NXA', 'NYA'), ('NXB', 'NYB'), ('MEDX', 'MEDY')
                    e.si(igual(e.ARCO, 8), lambda: entre(n1, n2),
                         lambda: e.si(e.T < 8, lambda: entre(m, n2),
                                      lambda: (entre(n1, m),
                                               e.pon('T', e.T - 8))))
                    for a, b_, d, s in (('ARX', 'BRX', 'AX', 'U'),
                                        ('ARY', 'BRY', 'AY', 'V')):
                        # sesgo 8*SN
                        e.pon(d, getattr(e, a) * e.T + getattr(e, b_) * (8 - e.T))
                        e.pon(s, getattr(e, d) < 8 * SN)
                        e.si(getattr(e, s), lambda d=d: e.pon(d, 8 * SN - getattr(e, d)),
                             lambda d=d: e.pon(d, getattr(e, d) - 8 * SN))
                    self._raiz()
                    for d, s, p in (('AX', 'U', 'PXX'), ('AY', 'V', 'PYY')):
                        pp = getattr(e, p)
                        e.pon(d, (getattr(e, d) * e.HW + e.LEN // 2) // e.LEN)
                        e.si(igual(getattr(e, s), e.CRUZ),
                             lambda d=d, pp=pp: e.pon(d, pp + getattr(e, d)),
                             lambda d=d, pp=pp: e.pon(d, pp - getattr(e, d)))
                    self._vertice(e.AX, e.AY)
                    e.pon('KK', e.KK + 3 - e.ARCO // 8)
                e.mientras(e.KK < e.ARCO, punto)

            def ingle():
                """Corte de los dos bordes de dentro, si cae dentro de ambos.

                Sin él los tramos se pisan junto al corte, y en un píxel a
                medio cubrir lo pisado contaría dos veces.
                """
                for a, b_, p, d in (('NXA', 'NXB', 'PXX', 'U'),
                                    ('NYA', 'NYB', 'PYY', 'V')):
                    pp = getattr(e, p)
                    e.pon('KK', getattr(e, a) + getattr(e, b_))
                    e.pon('T', e.KK < 2 * SN)
                    e.si(e.T, lambda: e.pon('KK', 2 * SN - e.KK),
                         lambda: e.pon('KK', e.KK - 2 * SN))
                    e.pon('KK', e.KK * (e.HW * e.HW) // e.DOT)
                    e.si(igual(e.T, e.CRUZ), lambda: e.pon(d, pp - e.KK),
                         lambda: e.pon(d, pp + e.KK))
                self._vertice(e.U, e.V)

            # lado de fuera, y vuelta por el de dentro: así se descuenta lo que
            # los dos tramos se pisan y queda el contorno exacto
            # el corte de dentro queda a SENO*HW/DOT del vértice; como mucho a
            # medio tramo, para no cruzarse con el del otro extremo
            e.pon('LENA', e.LENA * (e.LENA < e.LEN) + e.LEN * (e.LEN <= e.LENA))
            e.si(e.CRUZ, lambda: lado(False), lambda: lado(True))
            e.si(igual(e.UNION, 1), arco)
            e.si(igual(e.UNION, 0) * (0 < e.DOT) *
                 (e.HW * e.HW * 20000 // e.INGLETE // e.INGLETE <= e.DOT), punta)
            # con n1 y n2 casi opuestas el redondeo movería demasiado el corte
            e.pon('ARCO', 0)
            e.si(e.HW * e.HW < e.DOT * 8, lambda: e.pon(
                'ARCO', e.SENO * e.HW // e.DOT * 2 <= e.LENA))

            def dentro():
                e.si(e.CRUZ,
                     lambda: (lado(True), lado(True, False)),
                     lambda: (lado(False), lado(False, False)))
                e.si(e.ARCO, ingle)
                e.si(e.CRUZ, lambda: lado(False, False),
                     lambda: lado(True, False))

            def centro():
                # un tramo más corto que lo pisado: restarlo abriría un hueco
                e.si(e.CRUZ, lambda: lado(True), lambda: lado(False))
                self._vertice(e.PXX, e.PYY)
            e.si((e.SENO <= e.LENA * e.HW) * igual(e.JUS, 0), dentro, centro)
        e.si(1 - e.T, esquina)

    def _traza_lista(self):
        """Acumula el contorno de los NT segmentos de la lista BASE."""
        e = self.e
        e.pon('IS', 0)
        e.pon('PRIM', 0)

        def segmento():
            self._carga(e.IS)
            e.pon('JUR', 0)
            e.si((POCOS <= e.NT) * (e.FL < 4), self._mira_repetido)
            e.si(igual(e.JUR, 2), lambda: (
                e.si(e.FL % 2, lambda: e.pon('PRIM', e.IS)),
                e.pon('IS', e.IS + 1)), entero)

        def entero():
            e.pon('CERR', e.FL // 2 % 2)
            e.pon('FASE', e.FL < 4)
            e.si(e.FL % 2, lambda: e.pon('PRIM', e.IS))
            e.pon('IS', e.IS + 1)
            e.pon('ULT', 1)

            def mira():
                e.pon('FL', e.lee(e.IS * 5 + e.BASE + 4))
                e.pon('ULT', (e.FL % 2) + (3 < e.FL))
            e.si(e.IS < e.NT, mira)

            def fase():
                e.pon('NPOL', 0)
                e.pon('JS', e.IS - 1)

                def elige():
                    e.si(e.ULT, lambda: e.si(e.CERR,
                                             lambda: e.pon('JS', e.PRIM)),
                         lambda: e.pon('JS', e.IS))
                e.si(igual(e.FASE, 2), elige)
                e.si(igual(e.FASE, 3), lambda: e.pon('JS', e.PRIM))
                self._carga(e.JS)
                self._normal()

                def tres():
                    e.pon('PXX', e.X0)
                    e.pon('PYY', e.Y0)
                    e.si(e.LEN, lambda: self._remate(False))
                    e.pon('FASE', 0)

                def dos():
                    def remata():
                        self._remate(True)
                        e.pon('FASE', 3)

                    def junta():
                        e.pon('JUS', 0)
                        e.si((POCOS <= e.NT) * (0 < e.LEN), self._union_repetida)
                        e.si((0 < e.LEN) * (e.JUS < 2), self._une)
                        e.pon('FASE', 0)
                    e.si(e.ULT * (1 - e.CERR), remata, junta)

                def uno():
                    e.pon('PXX', e.X1)
                    e.pon('PYY', e.Y1)

                    def tramo():
                        e.si(igual(e.JUR, 0), lambda: self._cuadro(
                            (e.X0, e.Y0), (e.X1, e.Y1)))
                        e.pon('NXA', e.NXB)
                        e.pon('NYA', e.NYB)
                        e.pon('LENA', e.LEN)
                        e.pon('FASE', 2)

                    def punto():
                        def solo():
                            e.pon('NXB', SN)
                            e.pon('NYB', e.HW + SN)
                            # sin dirección, el remate cuadrado no pinta
                            e.si(igual(e.REMATE, 1), self._circulo)
                        e.si((e.FL % 2) * e.ULT, solo)
                        e.pon('FASE', 0)
                    e.si(e.LEN, tramo, punto)

                e.si(igual(e.FASE, 3), tres,
                     lambda: e.si(igual(e.FASE, 2), dos, uno))

                e.si(e.DEF, self._poligono_a_pagina)
                e.pon('KK', 0)

                def lado():
                    e.pon('Q', e.KK * 2 + self.POL)
                    e.pon('X0', e.lee(e.Q))
                    e.pon('Y0', e.lee(e.Q + 1))
                    e.pon('KK', e.KK + 1)
                    e.pon('Q', (e.KK % e.NPOL) * 2 + self.POL)
                    e.pon('X1', e.lee(e.Q))
                    e.pon('Y1', e.lee(e.Q + 1))
                    self.arista()
                e.mientras(e.KK < e.NPOL, lado)
            e.mientras(e.FASE, fase)
        e.mientras(e.IS < e.NT, segmento)

    # --- pluma deformada ---
    def _pluma(self):
        """Deja HW y la lista BASE listas para trazar.

        Con escalas distintas en cada eje, o inclinación, la pluma es una
        elipse.  De la matriz S solo cuenta (S St)^1/2: el giro y el reflejo
        no cambian un círculo.  Q, esa raíz por medio ancho, es simétrica
        (DQA DQB / DQB DQC, DQS el signo de DQB) y sus dos valores propios son
        los semiejes, que se llevan a FINO / 2 como poco.  El camino pasa a
        DRAD * Q^-1, donde la pluma es un círculo de radio DRAD, y los
        vértices vuelven a la pantalla con Q / DRAD.
        """
        e = self.e
        e.pon('DEF', 0)
        e.si(e.GFORA + e.GFORB, self._elipse)

        def redonda():
            # el de grosor 0 es el más fino que se vea: un píxel, de los de
            # la página y no de los que se dibujan en fino (fino.py)
            def un_pixel():
                e.pon('ANCHO', 256)
                e.si(e.FINO, lambda: e.pon('ANCHO', 256 * e.FNZ))
                # una textura no sabe de píxeles de la página: ver grupos.py
                e.si(e.GRDEN, lambda: (e.pon('ANCHO', e.GRUNO), e.pon('GRCERO', 1)))
            e.si(e.ANCHO < FINO, lambda: e.si(
                igual(e.ANCHO, 0),
                un_pixel, lambda: e.pon('ANCHO', FINO)))
            e.si(ex(2 * SN - 2) < e.ANCHO, lambda: e.pon('ANCHO', 2 * SN - 2))
            e.pon('HW', e.ANCHO // 2)
        e.si(e.DEF, self._a_la_pluma, redonda)

    def _elipse(self):
        """Q y DEF; DEF se queda a cero si la elipse no llega a FINO."""
        e = self.e
        uno = 1 << 24
        medio, tope = FINO // 2 * 256, (SN - 1) * 256
        # S St, en 1/2^24; el determinante es uno
        e.pon('DQA', e.GM0M * e.GM0M + e.GM2M * e.GM2M)
        e.pon('DQC', e.GM1M * e.GM1M + e.GM3M * e.GM3M)
        e.pon('U', e.GM0M * e.GM1M)
        e.pon('V', e.GM2M * e.GM3M)
        # la y de la pantalla va hacia abajo: cambia el signo
        e.pon('DQS', igual(e.GM0S, e.GM1S))
        e.si(igual((e.GM0S + e.GM1S) % 2, (e.GM2S + e.GM3S) % 2),
             lambda: e.pon('DQB', e.U + e.V),
             lambda: e.si(e.U < e.V,
                          lambda: (e.pon('DQB', e.V - e.U),
                                   e.pon('DQS', 1 - e.DQS)),
                          lambda: e.pon('DQB', e.U - e.V)))

        def raiz(d, v):
            e.pon('V2', v)
            e.pon('LEN', 0)
            e.si(e.V2, lambda: (e.pon('LEN', 1 << 31), self._newton()))
            e.pon(d, e.LEN)
        # suma y resta de los valores propios de la raíz, en 1/2^20
        self._max('DL1', e.DQA + e.DQC, 2 * uno)
        raiz('DDEL', (e.DL1 - 2 * uno) * 65536)
        raiz('DTAU', (e.DL1 + 2 * uno) * 65536)
        # semiejes y Q en 1/256 de unidad
        e.pon('DL1', e.ANCHO * (e.DTAU + e.DDEL) // (1 << 14))
        e.pon('DL2', e.ANCHO * (e.DTAU - e.DDEL) // (1 << 14))
        for n, k in (('DQA', uno), ('DQB', 0), ('DQC', uno)):
            e.pon('T', (getattr(e, n) + k) * 65536 // e.DTAU)
            e.pon(n, e.ANCHO * e.T // (1 << 13))
        for d, v in (('DF1', e.DL1), ('DF2', e.DL2)):
            self._max(d, v, medio)
            self._min(d, getattr(e, d), tope)

        def cenida():
            e.pon('U', e.DF1 - e.DF2)
            e.pon('V', e.DL1 - e.DL2 + igual(e.DL1, e.DL2))
            for n in ('DQA', 'DQC'):
                self._max('T', getattr(e, n), e.DL2)
                e.pon(n, (e.T - e.DL2) * e.U // e.V + e.DF2)
            e.pon('DQB', e.DQB * e.U // e.V)

        def vale():
            e.si(2 - igual(e.DF1, e.DL1) - igual(e.DF2, e.DL2), cenida)
            for n in ('DQA', 'DQB', 'DQC'):
                e.pon(n, (getattr(e, n) + 128) // 256)
            e.pon('DDET', e.DQA * e.DQC - e.DQB * e.DQB)
            e.pon('DEF', 1)
        e.si(ex(medio) < e.DL1, vale)

    def _a_la_pluma(self):
        """Copia el camino tras la segunda lista, visto desde la pluma."""
        e = self.e
        # el punto más alejado, para que nada desborde
        e.pon('V', 1)
        e.pon('IS', 0)

        def mira():
            self._carga(e.IS)
            for n in ('X0', 'Y0', 'X1', 'Y1'):
                c = getattr(e, n)
                e.si(c < self.B, lambda: e.pon('T', self.B - c),
                     lambda: e.pon('T', c - self.B))
                self._max('V', e.V, e.T)
            e.pon('IS', e.IS + 1)
        e.mientras(e.IS < e.NT, mira)
        e.pon('U', e.DF2 // 256)
        self._min('DRAD', e.DF1 // 64 + 4, e.U * 128)
        self._min('DRAD', e.DRAD, ex(1 << 29) // e.V * e.U)
        self._min('DRAD', e.DRAD, SN - 1)
        e.pon('HW', e.DRAD)
        e.pon('IS', 0)

        def pasa():
            self._carga(e.IS)
            for k in '01':
                x, y = getattr(e, 'X' + k), getattr(e, 'Y' + k)
                for d, a, u, v in (('AX', e.DQC, x, y), ('AY', e.DQA, y, x)):
                    self._combina(a, u, v, 1 - e.DQS, self.B)
                    e.pon('T', e.T // e.DDET * e.DRAD + (
                        e.T % e.DDET * e.DRAD + e.DDET // 2) // e.DDET)
                    self._con_signo(d, BPLUMA)
                e.pon('X' + k, e.AX)
                e.pon('Y' + k, e.AY)
            e.pon('Q', e.IS * 5 + self.SEG2)
            for k, n in enumerate(('X0', 'Y0', 'X1', 'Y1', 'FL')):
                e.escribe(e.Q + k, getattr(e, n))
            e.pon('IS', e.IS + 1)
        self._min('NT', e.NT, (self.CL - self.SEG2) // 5 - 1)
        e.mientras(e.IS < e.NT, pasa)
        e.pon('BASE', self.SEG2)

    def _combina(self, a, u, v, neg, sesgo):
        """T = |a*u + b*v|, KC = 1 si es negativo; b es DQB, negativa si `neg`

        u y v llevan `sesgo`, y el resultado no.
        """
        e = self.e
        e.pon('P', a * u)
        e.pon('N', a * sesgo)
        e.si(neg, lambda: (e.pon('P', e.P + e.DQB * sesgo),
                           e.pon('N', e.N + e.DQB * v)),
             lambda: (e.pon('P', e.P + e.DQB * v),
                      e.pon('N', e.N + e.DQB * sesgo)))
        e.pon('KC', e.P < e.N)
        e.si(e.KC, lambda: e.pon('T', e.N - e.P), lambda: e.pon('T', e.P - e.N))

    def _con_signo(self, d, sesgo):
        e = self.e
        e.si(e.KC, lambda: e.pon(d, sesgo - e.T), lambda: e.pon(d, e.T + sesgo))

    def _a_pagina(self, dx, dy, x, y):
        """(dx, dy) = el punto (x, y) de la pluma en la pantalla"""
        e = self.e
        tope = self.B - MARGEN if self.B > 2 * MARGEN else self.B - 1
        for d, a, u, v in ((dx, e.DQA, x, y), (dy, e.DQC, y, x)):
            self._combina(a, u, v, e.DQS, BPLUMA)
            e.pon('T', (e.T + e.DRAD // 2) // e.DRAD)
            self._min('T', e.T, tope)
            self._con_signo(d, self.B)

    def _poligono_a_pagina(self):
        e = self.e
        e.pon('KK', 0)

        def uno():
            e.pon('Q', e.KK * 2 + self.POL)
            e.pon('X0', e.lee(e.Q))
            e.pon('Y0', e.lee(e.Q + 1))
            self._a_pagina('X1', 'Y1', e.X0, e.Y0)
            e.escribe(e.Q, e.X1)
            e.escribe(e.Q + 1, e.Y1)
            e.pon('KK', e.KK + 1)
        e.mientras(e.KK < e.NPOL, uno)

    # --- guiones ---
    # Las longitudes van en unidades de usuario (1/10^8) y pasan a píxeles al
    # trazar, con la CTM de ese momento.
    def guion_mete(self):
        """Añade GVAL a la lista que se está leyendo."""
        e = self.e
        e.pon('GFIL', e.lee(self.GUI))
        e.si(e.GFIL < MAX_GUIONES, lambda: (
            e.escribe(e.GFIL + (self.GUI + 2), e.GVAL),
            e.escribe(self.GUI, e.GFIL + 1)))

    def guion_vacia(self):
        """Empieza otra lista."""
        self.e.escribe(self.GUI, 0)

    def _copia_guiones(self, de, a):
        """Copia una fila; `de` y `a` son sus posiciones"""
        e = self.e
        e.pon('GFIL', e.lee(de) + 2)

        def una():
            e.pon('GFIL', e.GFIL - 1)
            e.escribe(ex(a) + e.GFIL, e.lee(ex(de) + e.GFIL))
        e.mientras(e.GFIL, una)

    def _nivel_guiones(self):
        return self.e.lee(self.e.GNIV + self.GUIP)

    def guion_guarda(self):
        """q: apila los guiones en el nivel GNIV"""
        e = self.e
        e.pon('GDESDE', self.GUIQ)
        e.si(e.GNIV, lambda: (
            e.pon('GDESDE', e.lee(e.GNIV + (self.GUIP - 1))),
            e.pon('GDESDE', e.GDESDE + e.lee(e.GDESDE) + 2)))
        e.escribe(e.GNIV + self.GUIP, e.GDESDE)
        # si no queda sitio para todos, este se guarda sin ninguno
        e.si(e.GDESDE + e.lee(self.GUIV) < self.GUIQ + SITIO_Q,
             lambda: self._copia_guiones(self.GUIV, e.GDESDE),
             lambda: e.escribe(e.GDESDE, 0))
        self.e.escribe(self.e.GNIV * FILA_Q + (self.PILA + IGUALES), 0)

    def _iguales(self):
        return (self.e.GNIV - 1) * FILA_Q + (self.PILA + IGUALES)

    def iguales_suma(self):
        """Un `q` detrás de otro guarda lo mismo: basta contarlo en el nivel de
        encima, GNIV - 1.  GVAL = 1 si se ha podido."""
        e = self.e
        e.pon('GVAL', (0 < e.GNIV) * (e.GNIV < MAX_Q + 1))
        e.si(e.GVAL, lambda: e.escribe(
            self._iguales(), e.lee(self._iguales()) + 1))

    def iguales_lee(self):
        """GVAL = los que quedan en el nivel GNIV - 1"""
        e = self.e
        e.pon('GVAL', 0)
        e.si((0 < e.GNIV) * (e.GNIV < MAX_Q + 1),
             lambda: e.pon('GVAL', e.lee(self._iguales())))

    def iguales_pone(self):
        e = self.e
        e.escribe(self._iguales(), e.GVAL - 1)

    def guion_repone(self):
        """Q"""
        self.e.pon('GDESDE', self._nivel_guiones())
        self._copia_guiones(self.e.GDESDE, self.GUI + 2 * FILA_GUIONES)

    def pila_guarda(self, k):
        """La celda k del estado, en GVAL, al nivel GNIV"""
        e = self.e
        e.escribe(e.GNIV * FILA_Q + (self.PILA + k), e.GVAL)

    def pila_lee(self, k):
        e = self.e
        e.pon('GVAL', e.lee(e.GNIV * FILA_Q + (self.PILA + k)))

    def guion_fija(self):
        """d: la lista leída pasa a ser la vigente, con la fase GVAL (GSIG)."""
        e = self.e
        e.pon('GTOT', 0)
        e.pon('GFIL', e.lee(self.GUI))
        e.mientras(e.GFIL, lambda: (
            e.pon('GFIL', e.GFIL - 1),
            e.pon('GTOT', e.GTOT + e.lee(e.GFIL + (self.GUI + 2)))))

        def dentro():
            # con un número impar, el dibujo se repite cada dos vueltas
            e.pon('GVAL', e.GVAL % (e.GTOT * 2))
            e.si(e.GSIG * (0 < e.GVAL),
                 lambda: e.pon('GVAL', e.GTOT * 2 - e.GVAL))
        e.si(e.GTOT, dentro)
        e.escribe(self.GUI + 1, e.GVAL)
        self._copia_guiones(self.GUI, self.GUI + 2 * FILA_GUIONES)

    def _a_65536(self, d):
        """d = la longitud U (1/10^8 de usuario) en 1/65536 px"""
        e = self.e
        uno, tope = 10 ** 8, 10 ** 13
        e.pon('V', e.GRAIZ)
        e.pon('L', e.U // uno)
        e.pon('C', e.V // uno)

        def cabe():
            e.pon('T', (e.U % uno) * (e.V % uno) // uno
                  + (e.U % uno) * e.C + e.L * e.V)
            e.si(ex(tope) < e.T, lambda: e.pon('T', tope))
        e.si(e.L * e.C < 100000, cabe, lambda: e.pon('T', tope))
        e.pon(d, (e.T * e.GPXW * 256 // e.GPTW * 256 + 5000) // 10000)

    def _prepara_guiones(self):
        """GN, GTOT y las longitudes en píxeles; GN queda a 0 si no se ven.

        Un dibujo de menos de un cuarto de píxel no se distingue: se traza
        seguido y con la opacidad en proporción a lo que tapa.
        """
        e = self.e
        vigente, pix = self.GUI + 2 * FILA_GUIONES, self.GUI + FILA_GUIONES
        e.pon('GN', e.lee(vigente))
        e.pon('GTOT', 0)
        e.pon('GREM', 0)                # lo pintado
        e.pon('GI', 0)
        e.pon('GUSI', 0)
        e.pon('GUTO', 0)

        def una():
            e.pon('U', e.lee(e.GI + (vigente + 2)))
            e.pon('GUTO', e.GUTO + e.U)
            e.si(1 - e.GI % 2, lambda: e.pon('GUSI', e.GUSI + e.U))
            self._a_65536('GST')
            e.escribe(e.GI + (pix + 2), e.GST)
            e.pon('GTOT', e.GTOT + e.GST)
            e.si(1 - e.GI % 2, lambda: e.pon('GREM', e.GREM + e.GST))
            e.pon('GI', e.GI + 1)
        e.mientras(e.GI < e.GN, una)
        e.pon('U', e.lee(vigente + 1))
        self._a_65536('GFASE')
        e.si(e.GN % 2, lambda: (e.pon('GREM', e.GTOT),
                                e.pon('GTOT', e.GTOT * 2),
                                e.pon('GUSI', e.GUTO),
                                e.pon('GUTO', e.GUTO * 2)))

        def tenue():
            # cada remate alarga su guion; si se tocan no quedan huecos.  Sin
            # remates vale la proporción en usuario: en píxeles puede ser cero
            e.si(e.REMATE, lambda: e.pon(
                'GREM', e.GREM + e.GN // (2 - e.GN % 2) * e.ANCHO * 256),
                 lambda: e.si(e.GTOT * igual(e.GFORA + e.GFORB, 0), self._guiones_cortos,
                              lambda: e.pon('SPF', 0)))
            e.si(igual(e.REMATE, 0) * igual(e.SPF, 0), lambda: (
                e.pon('GREM', e.GUSI), e.pon('GTOT', e.GUTO)))
            self._min('GREM', e.GREM, e.GTOT)
            e.pon('GN', 0)
            e.si(e.GTOT, lambda: e.pon(
                'TA', (e.TA * e.GREM + e.GTOT // 2) // e.GTOT))
        e.si(e.GTOT < 1 << 14, tenue)
        # sin huecos es un trazo seguido
        e.si(igual(e.GREM, e.GTOT), lambda: e.pon('GN', 0))
        for a, b_, c in (('GM0', 'GM1', e.GFORA), ('GM2', 'GM3', e.GFORB)):
            for n, v in ((a, c // FORMA), (b_, c % FORMA)):
                e.pon('T', v)
                e.pon(n + 'S', e.T % 2)
                e.pon(n + 'M', e.T // 2)

    def _guiones_cortos(self):
        """Cada subcamino empieza el dibujo: si son tan cortos que no dan unas
        cuantas vueltas, lo pintado no va en la proporción de las longitudes.
        SPF = 1, y GREM de GTOT es lo que de verdad toca."""
        e = self.e
        pix = self.GUI + FILA_GUIONES + 2
        e.pon('SPX0', 0)            # lo que miden todos
        e.pon('SPY0', 0)            # lo pintado
        e.pon('SPX1', e.GFASE % e.GTOT)     # por dónde va este
        e.pon('SPY1', 0)            # cuántos hay
        e.pon('SMIN', 0)            # lo pintado antes de donde empiezan
        e.pon('IS', 0)

        def hasta(d):
            """d += lo pintado del dibujo desde su principio hasta SPX1"""
            e.pon(d, getattr(e, d) + e.SPX1 // e.GTOT * e.GREM)
            e.pon('U', e.SPX1 % e.GTOT)
            e.pon('GI', 0)

            def uno():
                self._min('V', e.lee(e.GI % e.GN + pix), e.U)
                e.si(1 - e.GI % 2, lambda: e.pon(d, getattr(e, d) + e.V))
                e.pon('U', e.U - e.V)
                e.pon('GI', e.GI + 1)
            e.mientras(e.U, uno)

        def una():
            self._carga(e.IS)
            e.pon('IS', e.IS + 1)
            e.si(e.FL % 2, lambda: (
                hasta('SPY0'), e.pon('SPY1', e.SPY1 + 1),
                e.pon('SPX1', e.GFASE % e.GTOT), hasta('SMIN')))

            def mide():
                for d, a, z in (('AX', e.X0, e.X1), ('AY', e.Y0, e.Y1)):
                    e.si(a < z, lambda: e.pon(d, z - a), lambda: e.pon(d, a - z))
                e.si(e.AX + e.AY, self._largo_guiones, lambda: e.pon('LEN', 0))
                e.pon('SPX0', e.SPX0 + e.LEN)
                e.pon('SPX1', e.SPX1 + e.LEN)
            e.si(e.FL < 4, mide)
            # largos: no hace falta mirar más
            e.si(e.SPY1 * e.GTOT * 16 + (1 << 24) < e.SPX0, lambda: e.pon('IS', e.NT + 1))
        hasta('SMIN')
        e.mientras(e.IS < e.NT, una)
        hasta('SPY0')
        e.pon('SPF', (e.IS < e.NT + 1) * (0 < e.SPX0) * (e.SPX0 < e.SPY1 * e.GTOT * 16)
              * (e.SMIN <= e.SPY0))
        e.si(e.SPF, lambda: (e.pon('GREM', e.SPY0 - e.SMIN), e.pon('GTOT', e.SPX0)))

    def _largo_guiones(self):
        """LEN = longitud del segmento en 1/65536 px, medida en usuario

        AX y AY son sus lados.  Si la matriz deforma, el vector se deshace con
        la inversa (|det| = 1): así cada guion sale con su largo según hacia
        dónde vaya.  GDIV reduce LEN y GPOS para que los productos quepan.
        """
        e = self.e
        e.pon('U', e.AX)
        e.pon('V', e.AY)

        def deshace():
            for d, a, b_ in (('U', 'GM3', 'GM2'), ('V', 'GM1', 'GM0')):
                e.pon('L', getattr(e, a + 'M') * e.AX)
                e.pon('C', getattr(e, b_ + 'M') * e.AY)
                # la y de la pantalla va hacia abajo
                e.si(igual((getattr(e, a + 'S') + (e.X1 < e.X0)) % 2,
                           (getattr(e, b_ + 'S') + (e.Y1 < e.Y0)) % 2),
                     lambda d=d: e.pon(d, e.L + e.C),
                     lambda d=d: e.si(e.L < e.C,
                                      lambda: e.pon(d, e.C - e.L),
                                      lambda: e.pon(d, e.L - e.C)))
                e.pon(d, getattr(e, d) // 4096)
                e.si(ex(1 << 30) < getattr(e, d), lambda d=d: e.pon(d, 1 << 30))
        e.si(e.GFORA + e.GFORB, deshace)
        e.pon('GDIV', 1)
        e.pon('LEN', (e.U + e.V) * 256)
        e.pon('V2', e.U * e.U + e.V * e.V)

        def cerca():
            e.pon('V2', e.V2 * 65536)
            self._newton()

        def lejos():
            e.pon('GDIV', 256)
            e.pon('LEN', e.LEN // 256)
            self._newton()
            e.pon('LEN', e.LEN * 256)
        e.si(e.LEN, lambda: e.si(e.LEN < 1 << 31, cerca, lejos))

    def _simplifica(self):
        """Junta los tramos demasiado cortos para dar una dirección fiable.

        Los puntos van en 1/256 px: con un trazo ancho, el error de dirección
        de un tramo minúsculo saca su borde fuera del trazo.  Lo que se aparta
        el camino es menos que ese tramo.  BASE y NT pasan a la segunda lista.
        """
        e = self.e
        e.pon('SMIN', e.HW // 32)
        e.si(ex(512) < e.SMIN, lambda: e.pon('SMIN', 512))
        SP = ('SPX0', 'SPY0', 'SPX1', 'SPY1', 'SPF')

        def largo():        # T = lo que mide el que está pendiente
            for c, d in (('X', 'U'), ('Y', 'V')):
                a, z = getattr(e, 'SP%s0' % c), getattr(e, 'SP%s1' % c)
                e.si(a < z, lambda d=d: e.pon(d, z - a),
                     lambda d=d: e.pon(d, a - z))
            e.pon('T', e.U + e.V)

        def suelta():
            def cabe():
                for k, n in enumerate(SP):
                    e.escribe(e.SNS * 5 + (self.SEG2 + k), getattr(e, n))
                e.pon('SNS', e.SNS + 1)
            e.si(e.SNS < self.max_seg, cabe)

        def acaba():
            """Fin de un subcamino: si sobra un trocito, alarga el anterior"""
            def alarga():
                for k, n in ((2, 'SPX1'), (3, 'SPY1')):
                    e.escribe(e.SNS * 5 + (self.SEG2 - 5 + k), getattr(e, n))
                e.pon('Q', e.SNS * 5 + (self.SEG2 - 1))
                e.escribe(e.Q, e.lee(e.Q) + e.SPF)

            def hay():
                largo()
                e.si((1 - e.SPF % 2) * (e.T < e.SMIN), alarga, suelta)
            e.si(e.SPF < 4, hay)

        def nuevo():
            for n, c in zip(SP, ('X0', 'Y0', 'X1', 'Y1', 'FL')):
                e.pon(n, getattr(e, c))

        def una():
            self._carga(e.IS)
            e.pon('IS', e.IS + 1)

            def sigue():
                largo()
                e.si(e.T < e.SMIN,
                     lambda: (e.pon('SPX1', e.X1), e.pon('SPY1', e.Y1),
                              e.pon('SPF', e.SPF + e.FL)),
                     lambda: (suelta(), nuevo()))
            e.si(e.FL < 4, lambda: e.si(
                e.FL % 2, lambda: (acaba(), nuevo()), sigue))

        def junta():
            e.pon('IS', 0)
            e.pon('SNS', 0)
            e.pon('SPF', 4)             # nada pendiente
            e.mientras(e.IS < e.NT, una)
            acaba()
            e.pon('BASE', self.SEG2)
            e.pon('NT', e.SNS)
        e.si(ex(1) < e.SMIN, junta)

    def _guiones(self):
        """Parte el camino en guiones y los deja tras la segunda lista."""
        e = self.e
        self._sitio_guiones()
        e.pon('GNS', 0)
        e.pon('IS', 0)
        e.pon('GI', 0)
        e.pon('GON', 1)
        e.pon('GREM', 0)
        e.pon('GCONT', 0)

        def largo():
            e.pon('GREM', e.lee(e.GI + (self.GUI + FILA_GUIONES + 2)))

        def siguiente():
            e.pon('GI', (e.GI + 1) % e.GN)
            e.pon('GON', 1 - e.GON)
            e.pon('GCONT', 0)
            largo()

        def empieza():
            e.pon('GI', 0)
            e.pon('GON', 1)
            e.pon('GCONT', 0)
            largo()
            e.pon('GPOS', e.GFASE % e.GTOT)

            def come():
                e.pon('GPOS', e.GPOS - e.GREM)
                siguiente()
            e.mientras((e.GREM <= e.GPOS) * (0 < e.GPOS), come)
            e.pon('GREM', e.GREM - e.GPOS)

        def segmento():
            self._carga(e.IS)
            e.pon('IS', e.IS + 1)

            def parte():
                e.si(e.FL % 2, empieza)
                self._normal()
                for d, n in (('PXX', 'X0'), ('PYY', 'Y0'),
                             ('NXA', 'X1'), ('NYA', 'Y1')):
                    e.pon(d, getattr(e, n))

                def lados():
                    for d, a, z in (('AX', e.X0, e.X1), ('AY', e.Y0, e.Y1)):
                        e.si(a < z, lambda: e.pon(d, z - a),
                             lambda: e.pon(d, a - z))

                def en_pagina():    # el largo se mide sobre la pantalla
                    self._a_pagina('X0', 'Y0', e.PXX, e.PYY)
                    self._a_pagina('X1', 'Y1', e.NXA, e.NYA)
                    lados()
                e.si(e.DEF, en_pagina)
                self._largo_guiones()

                def en_pluma():
                    for d, n in (('X0', 'PXX'), ('Y0', 'PYY'),
                                 ('X1', 'NXA'), ('Y1', 'NYA')):
                        e.pon(d, getattr(e, n))
                    lados()
                e.si(e.DEF, en_pluma)
                e.pon('GPOS', 0)

                def en(dx, dy, pos):
                    e.pon('GCAE', ex(pos) // e.GDIV)
                    e.pon('DEN', e.LEN // e.GDIV)
                    for d, a, b_, l in ((dx, 'PXX', 'NXA', 'AX'),
                                        (dy, 'PYY', 'NYA', 'AY')):
                        aa, bb = getattr(e, a), getattr(e, b_)
                        e.pon('T', (getattr(e, l) * e.GCAE + e.DEN // 2) // e.DEN)
                        e.si(aa < bb, lambda: e.pon(d, aa + e.T),
                             lambda: e.pon(d, aa - e.T))

                def trozo():
                    self._min('GST', e.GREM, e.LEN - e.GPOS)

                    def tinta():
                        en('X0', 'Y0', e.GPOS)
                        en('X1', 'Y1', e.GPOS + e.GST)
                        # un punto con remate cuadrado es el cuadrado entero:
                        # va como cerrado, que no lleva remates
                        e.pon('GCAE', igual(e.REMATE, 2) * igual(e.X0, e.X1)
                              * igual(e.Y0, e.Y1) * (1 - e.GCONT))
                        e.si(e.GCAE, cuadrado)
                        self._guarda('GNS', e.GBAS,
                                     1 - e.GCONT + e.GCAE * 2, e.GFIN)
                        e.pon('GCONT', 1)
                    e.si(e.GON, tinta)
                    e.pon('GPOS', e.GPOS + e.GST)
                    e.pon('GREM', e.GREM - e.GST)
                    e.si(igual(e.GREM, 0), siguiente)

                def cuadrado():
                    e.pon('X0', e.X0 + SN - e.NYB)
                    e.pon('X1', e.X1 + e.NYB - SN)
                    e.pon('Y0', e.Y0 + e.NXB - SN)
                    e.pon('Y1', e.Y1 + SN - e.NXB)
                e.mientras(e.GPOS < e.LEN, trozo)
            e.si(e.FL < 4, parte)
            self._suelta_guiones()
        e.mientras(e.IS < e.NT, segmento)
        e.pon('BASE', e.GBAS)
        e.pon('NT', e.GNS)

    def _objeto_unico(self):
        """Relleno y trazo de una vez son un solo objeto: donde se pisan solo
        cuenta el trazo (ISO 32000, 11.7.4.4).  Van en una capa no aislada en
        la que cada figura sustituye, del tamaño de lo que ocupan."""
        e = self.e
        CAJA = ('CLN', 'CX0', 'CY0', 'CX1', 'CY1')
        for n in CAJA:
            e.pon('J' + n, getattr(e, n))
        e.pon('IS', 0)
        for n in ('MNX', 'MNY'):
            e.pon(n, 2 * self.B)
        for n in ('MCX', 'MCY'):
            e.pon(n, 0)

        def mira():
            self._carga(e.IS)
            for c in 'XY':
                for k in '01':
                    v, a, z = (getattr(e, n) for n in (c + k, 'MN' + c, 'MC' + c))
                    e.si(v < a, lambda: e.pon('MN' + c, v))
                    e.si(z < v, lambda: e.pon('MC' + c, v))
            e.pon('IS', e.IS + 1)
        e.mientras(e.IS < e.NS, mira)
        # lo que sobresale: remate en esquina o punta del inglete
        self._max('T', e.INGLETE, 200)
        e.pon('T', e.T * e.ANCHO // 200 + 512)

        def deformada():    # el semieje mayor no pasa de la suma de los cuatro
            e.pon('U', 0)
            for c in (e.GFORA, e.GFORB):
                e.pon('U', e.U + c // FORMA // 2 + c % FORMA // 2)
            e.pon('T', e.T * (e.U + 1) // 4096 + 512)
        e.si(e.GFORA + e.GFORB, deformada)
        for c, w in (('X', e.W), ('Y', e.H)):
            a, z = getattr(e, 'MN' + c), getattr(e, 'MC' + c)
            e.si(a < e.T + self.B, lambda: e.pon('U', 0),
                 lambda: e.pon('U', (a - e.T - self.B) // 256))
            e.si(z + e.T < self.B, lambda: e.pon('V', 0),
                 lambda: e.pon('V', (z + e.T - self.B) // 256 + 1))
            for d, m, f in (('C%s0' % c, e.U, self._max),
                            ('C%s1' % c, e.V, self._min)):
                f(d, getattr(e, d), m)
        e.pon('CAPA_I', 0)
        e.pon('CAPA_K', 1)
        self.abre_capa()
        e.pon('JUNTO', e.VIS)

    def _cierra_unico(self):
        e = self.e
        e.pon('ALFA', 255)
        for n in ('MODO', 'MSK', 'JUNTO'):
            e.pon(n, 0)
        self.cierra_capa()
        e.pon('USO', e.USO - 1)
        for n in ('CLN', 'CX0', 'CY0', 'CX1', 'CY1'):
            e.pon(n, getattr(e, 'J' + n))

    # --- ejecución ---
    def ejecuta(self):
        """Rellena, traza y recorta (en ese orden) el camino guardado.

        Con CONSERVA el camino sigue vivo y RECORTA deja su cobertura en NIVEL
        con antialias aunque sea un rectángulo: es la figura de un relleno que
        pone el color píxel a píxel (sombreados).

        Con ACUMULA, si era un glifo, queda además a la espera de
        `recorta_texto`.
        """
        self._cenidas = True
        self._ejecuta()
        self._cenidas = False

    def _ejecuta(self):
        e = self.e
        self._cierre_implicito()
        # el recorte del lector puede ser mayor que el lienzo
        self._min('CX1', e.CX1, e.W)
        self._min('CY1', e.CY1, e.H)
        self._otro_recorte()
        e.pon('PASO', 1)
        e.pon('JUNTO', 0)
        e.pon('TCUB', 255)
        e.pon('TKE', e.TKA * e.APART)

        def color(a, b_, c, d):
            for n, v in zip(('CR', 'CG', 'CB', 'ALFA'), (a, b_, c, d)):
                e.pon(n, v)

        def sin_marca(rojo):
            """256 de rojo es la tinta /None"""
            e.si(ex(255) < rojo, lambda: (e.pon('ALFA', 0), e.pon('CR', 0), e.pon('TKA', 0)))

        def caja():
            """RECTO = el camino es un rectángulo alineado; MNX..MCY su caja"""
            e.pon('RECTO', igual(e.NS, 4) * (1 - e.ENTERO))
            e.pon('IS', 0)

            def mira():
                self._carga(e.IS)
                e.si(igual(e.IS, 0), lambda: (
                    e.pon('MNX', e.X0), e.pon('MCX', e.X0),
                    e.pon('MNY', e.Y0), e.pon('MCY', e.Y0)))
                for n, m, c in (('MNX', 'MCX', 'X1'), ('MNY', 'MCY', 'Y1')):
                    e.si(getattr(e, c) < getattr(e, n),
                         lambda n=n, c=c: e.pon(n, getattr(e, c)))
                    e.si(getattr(e, m) < getattr(e, c),
                         lambda m=m, c=c: e.pon(m, getattr(e, c)))
                # cuatro tramos seguidos, alternando vertical y horizontal
                e.pon('T', igual(e.X0, e.X1))
                e.pon('V', igual(e.Y0, e.Y1))
                e.si(igual(e.T, e.V), lambda: e.pon('RECTO', 0))
                e.pon('V', igual(e.IS, 0))
                e.si(1 - igual(e.FL % 2, e.V), lambda: e.pon('RECTO', 0))
                e.si(1 - e.V, lambda: e.si(
                    igual(e.T, e.U), lambda: e.pon('RECTO', 0)))
                e.pon('U', e.T)
                e.pon('IS', e.IS + 1)
            e.si(e.RECTO, lambda: e.mientras(e.IS < e.NS, mira))

        def recorte_recto():
            for n, c, t in (('MNX', 'CX0', 0), ('MNY', 'CY0', 0),
                            ('MCX', 'CX1', 1), ('MCY', 'CY1', 1)):
                nn, cc = getattr(e, n), getattr(e, c)
                e.si(nn < self.B, lambda n=n: e.pon(n, 0),
                     lambda n=n, nn=nn: e.pon(n, (nn - (self.B - 128)) // 256))
                if t:
                    e.si(nn < cc, lambda c=c, nn=nn: e.pon(c, nn))
                else:
                    e.si(cc < nn, lambda c=c, nn=nn: e.pon(c, nn))
            e.si(e.VIG, self._vuelca_fuera)

        def paso():
            e.pon('BASE', e.ORI)
            e.pon('NT', e.NS)
            e.pon('RECTO', 0)
            e.pon('TAPA', 0)
            e.pon('PVSI', 0)

            def trazo():
                # los guiones que no se distinguen también aclaran
                e.pon('TCUB', e.TA)
                self._prepara_guiones()
                # por debajo de FINO el dibujo no sigue adelgazando (faltaría
                # precisión): se aclara
                e.si((e.ANCHO < FINO) * (0 < e.ANCHO),
                     lambda: e.pon('TA', (e.TA * e.ANCHO + FINO // 2) // FINO))
                # con el relleno debajo, eso es cubrir menos y no más opacidad
                e.si(e.TCUB, lambda: e.pon('TCUB', e.TA * 255 // e.TCUB))
                color(e.TR, e.TG, e.TB, e.TA)
                sin_marca(e.TR)
                e.pon('REGLA', 0)
                self._contorno_del_trazo()
                self._trazo_nuevo()
                e.pon('DEF', 0)

            def aristas():
                e.pon('VHX1', 0)
                e.pon('VSOS', 0)
                e.si((MUCHAS <= e.NS) * (1 - e.REGLA) * (1 - e.ENTERO)
                     * (1 - e.VMU), self._si_se_anulan)
                self._a_medida()
                e.pon('IS', 0)

                def una():
                    self._carga(e.IS)
                    self.arista()
                    e.si(e.VMU, lambda: (self._carga(e.IS), self._cruza()))
                    e.pon('IS', e.IS + 1)
                e.mientras(e.IS < e.NS, una)
                e.si(e.VSOS, self._cuenta_si_se_pisa)
                e.si(e.VMU, lambda: self._acaba_vueltas(LLENO))
                e.si(e.VHX1, self._caja_de_antes)

            def fondo():
                """¿Un rectángulo opaco que tapa todo lo visible?"""
                # casi todos se descartan con ver una esquina
                e.pon('T', e.lee(e.BASE))

                def mira():
                    caja()
                    self._tapa_todo()
                    e.pon('TAPA', e.RECTO)
                    e.pon('RECTO', 0)
                e.si((e.T <= e.XL) + (e.XR <= e.T), mira)

            def relleno():
                e.si(igual(e.PASO, 1), lambda: (
                    color(e.RR, e.RG, e.RB, e.RA), sin_marca(e.RR),
                    e.pon('REGLA', e.PAR),
                    e.si(igual(e.NS, 4) * igual(e.ALFA, 255)
                         * igual(e.MODO + e.KNO + e.MSK + e.TKA, 0)
                         * (1 - e.ENTERO), fondo)),
                    lambda: (e.pon('REGLA', e.RECORTA - 1), caja(),
                             e.si(e.CONSERVA, lambda: e.pon('RECTO', 0))))
                e.si(igual(e.PASO, 1) * (0 < e.ALFA) * (0 < e.NS) * (1 - e.ENTERO)
                     * (1 - e.TAPA) * igual(e.MODO + e.KNO + e.MSK, 0),
                     self._polvo_camino)
                e.si(1 - e.PVSI, lambda: e.si(
                    e.TAPA, self._vigente,
                    lambda: e.si(e.RECTO, recorte_recto, aristas)))

            e.pon('T', igual(e.PASO, 1) * e.RELLENA
                  + igual(e.PASO, 2) * e.TRAZA
                  + igual(e.PASO, 3) * (0 < e.RECORTA))

            def activo():
                e.si(igual(e.PASO, 1) * e.TRAZA
                     * ((e.TA < 255) + e.MODO + e.MSK) * (1 - e.VERT) * (1 - e.TKE),
                     self._objeto_unico)
                # lo vertido es de la primera figura que se rellena o recorta
                e.si(e.VERT * (1 - igual(e.PASO, 2)), lambda: (
                    e.pon('VERT', 0), e.pon('ENTERO', 1)),
                     lambda: (e.pon('ENTERO', 0), e.si(e.VERT, self._tira_vertido), self._region()))
                e.si(igual(e.PASO, 2) * e.VTZ, lambda: (
                    self._cambia_acumulador(), e.pon('VTZ', 0)))
                e.si(igual(e.PASO, 2), trazo, relleno)
                e.si(igual(e.PASO, 3),
                     lambda: e.si(1 - e.RECTO, self.recorta),
                     lambda: e.si(1 - e.TAPA - e.PVSI, lambda: (
                         self.vuelca(), self.pinta())))
                self._rejilla_entera()
                e.si(igual(e.PASO, 2) * e.JUNTO, self._cierra_unico)
            e.si(e.T, activo)
            e.pon('PASO', e.PASO + 1)
        e.mientras(e.PASO < 4, paso)
        e.pon('PVLA', 0)
        e.pon('TKE', 0)
        e.si(e.TKN, self._tk_ajusta)

        e.si(e.VERT, self._tira_vertido)
        e.si(e.VTZ, lambda: (self._tira_trazo(), e.pon('VNOF', e.VFIR)))
        e.si(e.TRAZA, lambda: e.pon('VNOF', 0))

        def acaba():
            e.si(e.ACUMULA, lambda: e.pon('TACU', e.TACU + e.NS))
            e.pon('ACUMULA', 0)
            self.nuevo_camino()
            e.si(e.APART, self._repone)
        # el cierre implícito ya está puesto: que no se repita
        e.si(e.CONSERVA, lambda: (e.pon('CUX', e.SUX), e.pon('CUY', e.SUY)),
             acaba)
