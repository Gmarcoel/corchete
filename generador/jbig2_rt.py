"""JBIG2 (ITU-T T.88) en Brainfuck estándar, para las imágenes de un PDF.

Lee segmentos (primero los de /JBIG2Globals y detrás los del stream) y compone
una página de un bit por píxel: regiones genéricas (aritméticas y MMR), de
refinamiento, de semitonos y de texto, diccionarios de símbolos y de patrones,
tablas de Huffman de serie y propias, franjas y operadores de combinación.  Las
regiones intermedias quedan guardadas para el segmento que las refine.

En BF no hay subrutinas, así que el decodificador es una máquina de estados: cada
`@paso` es un bloque recto que deja en J2E el número del siguiente, y los que se
usan desde varios sitios (entero aritmético, código de Huffman, región genérica,
refinamiento, composición...) vuelven al que diga su celda de retorno.

Un mapa de bits son celdas de 32 píxeles, el primero en el bit alto, con las
filas alineadas a celda y el relleno a cero.  Todo es sin signo: lo que puede ser
negativo lleva el sesgo SG.

Sin hacer: colores y plantilla extendida de 12 píxeles (T.88 enmiendas 2 y 3).
"""
from puro import ex, igual
from ccitt import CODIGOS_1D_BLANCO, CODIGOS_1D_NEGRO

SG = 1 << 40
SG32 = SG // 32
P32 = 1 << 32
UNOS = P32 - 1
TAM_VEN = 1 << 15          # octetos que da `jb_sirve` cada vez
MAX_SEG = 8192
MAX_REF = 8192
MAX_IDS = 18                # bits del código aritmético de símbolo
MAX_SIN_DATOS = 1 << 16     # octetos inventados detrás del final
ORLA = 300                  # ceros a cada lado de una línea
# símbolo: posición + ancho * PSW + alto * PSH
PSW, PSH = 1 << 26, 1 << 44

# Tabla E.1: Qe, NMPS, NLPS, SWITCH
_QE = [
    (0x5601, 1, 1, 1), (0x3401, 2, 6, 0), (0x1801, 3, 9, 0), (0x0AC1, 4, 12, 0),
    (0x0521, 5, 29, 0), (0x0221, 38, 33, 0), (0x5601, 7, 6, 1), (0x5401, 8, 14, 0),
    (0x4801, 9, 14, 0), (0x3801, 10, 14, 0), (0x3001, 11, 17, 0), (0x2401, 12, 18, 0),
    (0x1C01, 13, 20, 0), (0x1601, 29, 21, 0), (0x5601, 15, 14, 1), (0x5401, 16, 14, 0),
    (0x5101, 17, 15, 0), (0x4801, 18, 16, 0), (0x3801, 19, 17, 0), (0x3401, 20, 18, 0),
    (0x3001, 21, 19, 0), (0x2801, 22, 19, 0), (0x2401, 23, 20, 0), (0x2201, 24, 21, 0),
    (0x1C01, 25, 22, 0), (0x1801, 26, 23, 0), (0x1601, 27, 24, 0), (0x1401, 28, 25, 0),
    (0x1201, 29, 26, 0), (0x1101, 30, 27, 0), (0x0AC1, 31, 28, 0), (0x09C1, 32, 29, 0),
    (0x08A1, 33, 30, 0), (0x0521, 34, 31, 0), (0x0441, 35, 32, 0), (0x02A1, 36, 33, 0),
    (0x0221, 37, 34, 0), (0x0141, 38, 35, 0), (0x0111, 39, 36, 0), (0x0085, 40, 37, 0),
    (0x0049, 41, 38, 0), (0x0025, 42, 39, 0), (0x0015, 43, 40, 0), (0x0009, 44, 41, 0),
    (0x0005, 45, 42, 0), (0x0001, 45, 43, 0), (0x5601, 46, 46, 0)]

# Tablas B.1 a B.15: (PREFLEN, RANGELEN, RANGELOW[, clase]); clase 1: el rango
# va hacia abajo; 2: OOB
B, F = 1, 2
_HUF = [
    [(1, 4, 0), (2, 8, 16), (3, 16, 272), (3, 32, 65808)],
    [(1, 0, 0), (2, 0, 1), (3, 0, 2), (4, 3, 3), (5, 6, 11), (6, 32, 75),
     (6, 0, 0, F)],
    [(8, 8, -256), (1, 0, 0), (2, 0, 1), (3, 0, 2), (4, 3, 3), (5, 6, 11),
     (8, 32, -257, B), (7, 32, 75), (6, 0, 0, F)],
    [(1, 0, 1), (2, 0, 2), (3, 0, 3), (4, 3, 4), (5, 6, 12), (5, 32, 76)],
    [(7, 8, -255), (1, 0, 1), (2, 0, 2), (3, 0, 3), (4, 3, 4), (5, 6, 12),
     (7, 32, -256, B), (6, 32, 76)],
    [(5, 10, -2048), (4, 9, -1024), (4, 8, -512), (4, 7, -256), (5, 6, -128),
     (5, 5, -64), (4, 5, -32), (2, 7, 0), (3, 7, 128), (3, 8, 256),
     (4, 9, 512), (4, 10, 1024), (6, 32, -2049, B), (6, 32, 2048)],
    [(4, 9, -1024), (3, 8, -512), (4, 7, -256), (5, 6, -128), (5, 5, -64),
     (4, 5, -32), (4, 5, 0), (5, 5, 32), (5, 6, 64), (4, 7, 128), (3, 8, 256),
     (3, 9, 512), (3, 10, 1024), (5, 32, -1025, B), (5, 32, 2048)],
    [(8, 3, -15), (9, 1, -7), (8, 1, -5), (9, 0, -3), (7, 0, -2), (4, 0, -1),
     (2, 1, 0), (5, 0, 2), (6, 0, 3), (3, 4, 4), (6, 1, 20), (4, 4, 22),
     (4, 5, 38), (5, 6, 70), (5, 7, 134), (6, 7, 262), (7, 8, 390),
     (6, 10, 646), (9, 32, -16, B), (9, 32, 1670), (2, 0, 0, F)],
    [(8, 4, -31), (9, 2, -15), (8, 2, -11), (9, 1, -7), (7, 1, -5), (4, 1, -3),
     (3, 1, -1), (3, 1, 1), (5, 1, 3), (6, 1, 5), (3, 5, 7), (6, 2, 39),
     (4, 5, 43), (4, 6, 75), (5, 7, 139), (5, 8, 267), (6, 8, 523),
     (7, 9, 779), (6, 11, 1291), (9, 32, -32, B), (9, 32, 3339), (2, 0, 0, F)],
    [(7, 4, -21), (8, 0, -5), (7, 0, -4), (5, 0, -3), (2, 2, -2), (5, 0, 2),
     (6, 0, 3), (7, 0, 4), (8, 0, 5), (2, 6, 6), (5, 5, 70), (6, 5, 102),
     (6, 6, 134), (6, 7, 198), (6, 8, 326), (6, 9, 582), (6, 10, 1094),
     (7, 11, 2118), (8, 32, -22, B), (8, 32, 4166), (2, 0, 0, F)],
    [(1, 0, 1), (2, 1, 2), (4, 0, 4), (4, 1, 5), (5, 1, 7), (5, 2, 9),
     (6, 2, 13), (7, 2, 17), (7, 3, 21), (7, 4, 29), (7, 5, 45), (7, 6, 77),
     (7, 32, 141)],
    [(1, 0, 1), (2, 0, 2), (3, 1, 3), (5, 0, 5), (5, 1, 6), (6, 1, 8),
     (7, 0, 10), (7, 1, 11), (7, 2, 13), (7, 3, 17), (7, 4, 25), (8, 5, 41),
     (8, 32, 73)],
    [(1, 0, 1), (3, 0, 2), (4, 0, 3), (5, 0, 4), (4, 1, 5), (3, 3, 7),
     (6, 1, 15), (6, 2, 17), (6, 3, 21), (6, 4, 29), (6, 5, 45), (7, 6, 77),
     (7, 32, 141)],
    [(3, 0, -2), (3, 0, -1), (1, 0, 0), (3, 0, 1), (3, 0, 2)],
    [(7, 4, -24), (6, 2, -8), (5, 1, -4), (4, 0, -2), (3, 0, -1), (1, 0, 0),
     (3, 0, 1), (4, 0, 2), (5, 1, 3), (6, 2, 5), (7, 4, 9), (7, 32, -25, B),
     (7, 32, 25)]]
assert all(sum(2.0 ** -r[0] for r in t) == 1 for t in _HUF)

# Tabla de Huffman en la arena: por longitud, primer código, cuántos y sitio;
# detrás, punteros al orden canónico y a las líneas (longitud, bits, base, clase)
H_PRI, H_CUA, H_SIT, H_SIG, H_ORD, H_LIN, H_IDS = 0, 34, 68, 102, 136, 137, 138
H_CAB = 139
H_SERIE = H_CAB + 5 * 24

# modos de MMR: 1..7 vertical (4 = V0), 8 paso, 9 horizontal
_MODOS = {'1': 4, '011': 5, '000011': 6, '0000011': 7, '010': 3, '000010': 2,
          '0000010': 1, '0001': 8, '001': 9}

# contextos de enteros
(DT, FS, DS, IT, RI, RDW, RDH, RDX, RDY, DH, DW, EX, AI) = range(13)

ENTRADAS = [
    'J2FI',         # octetos de datos cargados
    'J2IW', 'J2IH',     # ancho y alto que da el PDF
]
_ESC = """
 E VR VH VG VM VC VT VX VK VI VQ
 P NXT SN SF TY LN ST SMON
 MON TOP ERR
 MC MA MB MT MN MQ MS MD MFI CX B0 B1 FAL
 IA IB IP IS IK IV OOB INB
 HT HC HL HN HU BP BV BN
 NS NR PW PH PA PO
 RGW RGH RGX RGY RGO RGF
 GW GH GD GT GP GM GK GX GY GR0 GR1 GR2 GM0 GM1 GM2 GS1 GS2 GL1 GL2 GTP
 GN0 GN1 GAC GNB GLT GWA GF GCO GBA GFL GVX GVY GPA
 AX0 AX1 AX2 AX3 AY0 AY1 AY2 AY3 AF0 AF1 AF2 AF3
 LA LB LC RA RB RC
 RW RH RD RT RP FA FW FH FX FY RX RY R0 RP3 RA3 RB3 RC3 RLT RIG RAC RNB RFS RPX RPY
 QX0 QY0 QX1 QY1 QF RV
 OA OW OH DA DW DH OX OY OP OI OY1 OYF OC OSS ODS OPR OPL OCA OCM OWW OMM OS OM ODI OD OR OTT OQ
 ZH ZR ZW ZHH ZN ZLS ZNS ZCL ZSY ZT ZC ZD ZI ZST ZFS ZCS ZCT ZID ZRI ZA ZDP ZOP ZF ZTR
 ZFSH ZDSH ZDTH ZWH ZHT ZXH ZYH ZSH ZIDH
 YA YW YH ZMT ZRW ZRHV ZRX ZRZ ZRB
 SFL SAG SNE SNN SNI SEN SHC SSW STW SHF SD SBZ SBW SDH SDW SDB SDA SI SEI SEF SER SEP SEN2 SEZ SCA SCB SIC SRT
 KB KH KN KP KM KGW KGH KGX KGY KRX KRY KV KA KJ KI KMG KNG KBP KS KFL
 THM THS I J K N U V W Q T X Y
""".split()
CELDAS = ENTRADAS + ['J2' + n for n in _ESC]


class _V:
    """Acceso corto: v.X es la celda J2X"""
    def __init__(self, e):
        self.__dict__['e'] = e

    def __getattr__(self, n):
        return getattr(self.e, 'J2' + n)

    def __setattr__(self, n, x):
        self.e.pon('J2' + n, x)


class Jbig2:
    """Se emite con el emisor `e`; los datos entran y salen por la ventana de
    `imagen_bf.Imagen`.

    `base` (`tam` celdas) son los datos, los contextos y las tablas, y solo hace
    falta mientras dura `jb_decodifica`.  En `mon` (`tam_mon`) se juntan antes
    los datos y quedan los mapas de bits y lo que usa `jb_sirve`.
    """

    def __init__(self, e, base, tam, mon, tam_mon):
        self.e = e
        c = base

        def zona(n):
            nonlocal c
            a = c
            c += n
            return a
        self.TQE = zona(94)
        self.TSG = zona(188)
        self.CGB = zona(1 << 16)
        self.CGR = zona(1 << 13)
        self.CIN = zona(13 * 512)
        self.CID = zona((1 << MAX_IDS) + 1)
        self.SEG = zona(MAX_SEG * 8)
        self.REF = zona(MAX_REF)
        self.HUF = zona(15 * H_SERIE)
        self.HRC = zona(H_CAB + 2 * 40)     # longitudes de los códigos de símbolo
        self.MOD = zona(1 << 8)
        self.BLA = zona(1 << 14)
        self.NEG = zona(1 << 14)
        self.INP = c
        self.POT = mon
        self.VEN = mon + 41
        self.MON, self.MONFIN = self.VEN + TAM_VEN, mon + tam_mon
        self.MAX_INP = min(base + tam - self.INP, self.MONFIN - self.MON) - 64
        assert self.MAX_INP > 1_500_000, 'poca arena'

    # --- entrada y salida ---
    def jb_empieza(self):
        self.e.pon('J2FI', 0)

    def jb_traga(self):
        """Añade a los datos la ventana (IMWPOS, IMWLEN), cuyos octetos llevan +1.
        IMPIDE si aún queda por leer"""
        e = self.e
        e.si(e.IMFFIN < e.IMFPOS + e.IMWLEN,
             lambda: e.pon('IMWLEN', e.IMFFIN - e.IMFPOS))
        e.pon('IMFPOS', e.IMFPOS + e.IMWLEN)
        e.pon('IMPIDE', (0 < e.IMWLEN) * (e.IMFPOS < e.IMFFIN))
        e.mientras(e.IMWLEN * (e.J2FI < self.MAX_INP), lambda: (
            e.escribe(e.J2FI + self.MON, e.lee(e.IMWPOS) - 1),
            e.pon('J2FI', e.J2FI + 1), e.pon('IMWPOS', e.IMWPOS + 1),
            e.pon('IMWLEN', e.IMWLEN - 1)))
        e.pon('IMWLEN', 0)

    def jb_encadena(self):
        """Lo mismo con lo que deja `Imagen` tras las etapas de antes"""
        e = self.e
        e.mientras((e.IMLP < e.IMLFIN) * (e.J2FI < self.MAX_INP), lambda: (
            e.escribe(e.J2FI + self.MON, e.lee(e.IMLP)),
            e.pon('J2FI', e.J2FI + 1), e.pon('IMLP', e.IMLP + 1)))

    def jb_sirve(self):
        """Octetos de la página desde el IMFPOS (0 el primero), con +1, en la
        ventana (IMWPOS, IMWLEN).  0 es negro, como en DeviceGray"""
        e = self.e
        v = _V(e)
        v.W = (v.IW + 7) // 8
        v.U = (v.PW + 31) // 32
        e.pon('IMWPOS', self.VEN)
        e.pon('IMWLEN', 0)
        v.Y = e.IMFPOS // v.W
        v.X = e.IMFPOS % v.W

        def octeto():
            v.T = 0
            e.si((v.Y < v.PH) * (v.X // 4 < v.U), lambda: setattr(
                v, 'T', e.lee(v.Y * v.U + v.X // 4 + v.PA)
                // e.lee(24 - v.X % 4 * 8 + self.POT) % 256))
            e.escribe(e.IMWLEN + self.VEN, 256 - v.T)
            e.pon('IMWLEN', e.IMWLEN + 1)
            v.X = v.X + 1
            e.si(igual(v.X, v.W), lambda: (setattr(v, 'X', 0),
                                           setattr(v, 'Y', v.Y + 1)))
        e.mientras((e.IMWLEN < TAM_VEN) * (e.IMFPOS + e.IMWLEN < e.IMFFIN),
                   octeto)

    # --- decodificación ---
    def jb_decodifica(self):
        """Todos los segmentos.  La página queda en J2PA, J2PW x J2PH"""
        e = self.e
        v = _V(e)
        v.IW = e.IMW
        v.IH = e.IMH
        self._tablas()
        v.P = 0
        e.mientras(v.P < v.FI + 64, lambda: (
            e.escribe(v.P + self.INP, e.lee(v.P + self.MON) * (v.P < v.FI)),
            e.pon('J2P', v.P + 1)))
        v.P = self.INP
        v.FI = v.FI + self.INP
        v.MON = self.MON
        v.TOP = self.MONFIN
        for n in ('ERR', 'NS', 'PW', 'PH', 'FAL', 'THM', 'THS'):
            setattr(v, n, 0)
        v.PA = self.MON
        pasos = self._pasos()
        num = self._num
        v.E = num('seg')

        def elige(lo, hi):
            if hi - lo == 1:
                pasos[lo][1]()
                return
            m = (lo + hi) // 2
            e.si(v.E < m + 1, lambda: elige(lo, m), lambda: elige(m, hi))
        e.mientras(v.E * (1 - v.ERR), lambda: elige(0, len(pasos)))
        # ahora la fuente de la imagen es la página, un octeto cada ocho píxeles
        for n in ('IMNET', 'IMDIR', 'IMFPOS'):
            e.pon(n, 0)
        e.pon('IMERR', igual(v.PW * v.PH, 0))
        e.pon('IMFFIN', (v.IW + 7) // 8 * v.IH)

    def _tablas(self):
        e = self.e

        def pon(a, x):
            e.escribe(a, x)
        for k in range(41):
            pon(self.POT + k, 1 << k)
        for i, (q, m, l, s) in enumerate(_QE):
            for b in (0, 1):
                pon(self.TQE + i * 2 + b, q)
                pon(self.TSG + i * 2 + b, m * 2 + b)
                pon(self.TSG + 94 + i * 2 + b, l * 2 + (b ^ s))

    def _tablas_huffman(self):
        """Las quince de serie y los códigos de MMR"""
        e = self.e
        e.pon('J2THM', 1)
        e.pon('J2I', 0)
        e.mientras(e.J2I < 256 + (1 << 15), lambda: (
            e.escribe(e.J2I + self.MOD, 0), e.pon('J2I', e.J2I + 1)))
        for k, x in _MODOS.items():
            e.escribe(self.MOD + int('1' + k, 2), x)
        for t, base in ((CODIGOS_1D_BLANCO, self.BLA), (CODIGOS_1D_NEGRO, self.NEG)):
            for k, x in t.items():
                e.escribe(base + int('1' + k, 2), x + 1)

    def _num(self, nombre):
        return self._indice[nombre]

    def _pasos(self):
        e = self.e
        v = _V(e)
        si, mientras, lee, escribe = e.si, e.mientras, e.lee, e.escribe
        pasos = []
        self._indice = {}
        num = self._num

        def paso(f):
            pasos.append((f.__name__, f))
            self._indice[f.__name__] = len(pasos)
            return f

        def ir(nombre):
            v.E = num(nombre)

        def pon(**k):
            for n, x in k.items():
                setattr(v, n, x)

        def P(**k):
            return lambda: pon(**k)

        def I(nombre):
            return lambda: ir(nombre)

        def error():
            v.ERR = 1

        def bucle(i, n, f):
            """for i in range(n)"""
            setattr(v, i, 0)
            mientras(getattr(v, i) < n, lambda: (
                f(), setattr(v, i, getattr(v, i) + 1)))

        def pot(x):
            return lee(x + self.POT)

        # --- memoria ---
        def rellena(donde, n, valor=0):
            v.Q = n
            v.T = donde
            mientras(v.Q, lambda: (escribe(v.T, valor), pon(T=v.T + 1, Q=v.Q - 1)))

        def reserva(dst, n):
            """dst = n celdas del montón; ERR si no caben"""
            v.U = n
            si(v.TOP < v.MON + v.U, lambda: (error(), pon(U=0)))
            setattr(v, dst, v.MON)
            v.MON = v.MON + v.U

        def mapa(dst, w, h, valor=0):
            """dst = mapa de bits w x h a cero (o a unos)"""
            v.V = w
            v.W = (v.V + 31) // 32
            si(ex((1 << 18) - 1) < v.V, error)
            reserva(dst, v.W * h)
            v.N = v.U
            if isinstance(valor, int) and valor == 0:
                rellena(getattr(v, dst), v.U)
                return
            rellena(getattr(v, dst), v.U, valor * UNOS)

            def borde():
                # el relleno de cada fila sigue a cero
                v.K = getattr(v, dst) + v.W - 1
                v.X = P32 - pot(32 - v.V % 32)
                mientras(v.K < getattr(v, dst) + v.N, lambda: (
                    escribe(v.K, v.X), pon(K=v.K + v.W)))
            si(valor * (0 < v.V % 32), borde)

        def simbolo(d):
            """OA, OW, OH (o los de `d`) del símbolo empaquetado en T"""
            pon(**{d[0]: v.T % PSW, d[1]: v.T // PSW % (PSH // PSW),
                   d[2]: v.T // PSH})

        # --- lectura de octetos y bits ---
        def u(dst, n):
            x = lee(v.P)
            for k in range(1, n):
                x = x * 256 + lee(v.P + k)
            setattr(v, dst, x)
            v.P = v.P + n

        def u32s(dst):
            """Entero de 32 bits con signo"""
            u(dst, 4)
            setattr(v, dst, getattr(v, dst) + SG)
            si(ex(SG + (P32 >> 1) - 1) < getattr(v, dst),
               lambda: setattr(v, dst, getattr(v, dst) - P32))

        def s8(dst):
            v.T = lee(v.P)
            setattr(v, dst, v.T + SG - (ex(127) < v.T) * 256)
            v.P = v.P + 1

        def bit(dst):
            setattr(v, dst, lee(v.BP // 8) // pot(7 - v.BP % 8) % 2)
            v.BP = v.BP + 1

        def bits(dst, n):
            """dst = n bits; ERR si se ha pasado del segmento"""
            v.BN = n
            v.BV = 0

            def uno():
                bit('T')
                pon(BV=v.BV * 2 + v.T, BN=v.BN - 1)
            mientras(v.BN, uno)
            setattr(v, dst, v.BV)
            pasado()

        def pasado():
            si(v.MFI * 8 + 64 < v.BP, error)

        def alinea():
            v.BP = (v.BP + 7) // 8 * 8

        # --- decodificador aritmético (anexo E) ---
        def bytein():
            pon(B0=255, B1=255)
            si(v.MB < v.MFI, lambda: setattr(v, 'B0', lee(v.MB)))
            si(v.MB + 1 < v.MFI, lambda: setattr(v, 'B1', lee(v.MB + 1)))

            def marca():
                pon(MC=v.MC + 0xFF00, MT=8, FAL=v.FAL + 1)
                si(ex(MAX_SIN_DATOS) < v.FAL, error)
            si(igual(v.B0, 255),
               lambda: si(ex(0x8F) < v.B1, marca, P(
                   MB=v.MB + 1, MC=v.MC + v.B1 * 512, MT=7)),
               P(MB=v.MB + 1, MC=v.MC + v.B1 * 256, MT=8))

        def mq_empieza(donde):
            pon(MB=donde, FAL=0)
            v.MC = 255 * 65536
            si(v.MB < v.MFI, lambda: setattr(v, 'MC', lee(v.MB) * 65536))
            bytein()
            pon(MC=v.MC * 128, MT=v.MT - 7, MA=0x8000)

        def mq(dst):
            """dst = bit con el contexto de la celda CX"""
            v.MS = lee(v.CX)
            v.MQ = lee(v.MS + self.TQE)
            v.MA = v.MA - v.MQ
            v.MD = v.MS % 2
            v.MN = 0

            def lps():
                si(v.MA < v.MQ, P(MN=1), P(MN=2, MD=1 - v.MD))
                v.MA = v.MQ

            def mps():
                v.MC = v.MC - v.MQ * 65536
                si(v.MA < 0x8000, lambda: si(
                    v.MA < v.MQ, P(MN=2, MD=1 - v.MD), P(MN=1)))
            si(v.MC // 65536 < v.MQ, lps, mps)

            def cambia():
                escribe(v.CX, lee(v.MN * 94 + v.MS + self.TSG - 94))

                def dobla():
                    si(igual(v.MT, 0), bytein)
                    pon(MA=v.MA * 2, MC=v.MC * 2, MT=v.MT - 1)
                mientras(v.MA < 0x8000, dobla)
            si(v.MN, cambia)
            setattr(v, dst, v.MD)

        def pide(tabla, ctx, vuelta):
            """IV y OOB, por Huffman o aritmético, y sigue en `vuelta`"""
            v.VR = num(vuelta)
            si(v.ZH, lambda: (pon(HT=getattr(v, tabla)), ir('huf')),
               lambda: (pon(IA=self.CIN + ctx * 512), ir('ent')))

        def pide_h(tabla, vuelta):
            v.VR = num(vuelta)
            v.HT = tabla
            ir('huf')

        def pide_id(vuelta):
            """IV = símbolo"""
            v.VR = num(vuelta)
            si(v.ZH, lambda: si(v.ZF, lambda: (
                bits('IV', v.ZCL), pon(E=v.VR)),
                lambda: (pon(HT=v.ZIDH), ir('huf'))), I('idar'))

        @paso
        def ent():
            """Entero aritmético (anexo A)"""
            pon(IP=1, IK=0, INB=1, IV=0, IS=0, OOB=0)

            # IK: 0 signo, 1..5 prefijo, 6 valor
            def uno():
                v.CX = v.IP + v.IA
                mq('IB')
                v.IP = v.IP * 2 + v.IB
                si(ex(511) < v.IP, lambda: (
                    setattr(v, 'IP', v.IP % 512),
                    si(v.IP < 256, P(IP=v.IP + 256))))
                v.INB = v.INB - 1

                def signo():
                    pon(IS=v.IB, IK=1, INB=1, Q=2, N=0)

                def prefijo():
                    # Q bits y base N de la clase que se está probando
                    def sigue():
                        v.IK = v.IK + 1
                        v.INB = 1
                        si(igual(v.IK, 2), P(Q=4, N=4))
                        si(igual(v.IK, 3), P(Q=6, N=20))
                        si(igual(v.IK, 4), P(Q=8, N=84))
                        si(igual(v.IK, 5), P(Q=12, N=340))
                        si(igual(v.IK, 6), P(Q=32, N=4436, INB=32))
                    si(v.IB, sigue, P(IK=6, INB=v.Q))
                si(igual(v.IK, 0), signo, lambda: si(
                    v.IK < 6, prefijo, P(IV=v.IV * 2 + v.IB)))
            mientras(v.INB, uno)
            v.IV = v.IV + v.N
            si(v.IS, lambda: (si(igual(v.IV, 0), P(OOB=1)), pon(IV=SG - v.IV)),
               P(IV=v.IV + SG))
            v.E = v.VR

        @paso
        def idar():
            v.IP = 1
            v.INB = v.ZCL

            def uno():
                v.CX = v.IP + self.CID
                mq('IB')
                pon(IP=v.IP * 2 + v.IB, INB=v.INB - 1)
            mientras(v.INB, uno)
            v.IV = v.IP - pot(v.ZCL)
            v.E = v.VR

        @paso
        def huf():
            """Código de Huffman con la tabla HT"""
            pon(HC=0, HL=0, HN=1, OOB=0)

            def uno():
                bit('T')
                pon(HC=v.HC * 2 + v.T, HL=v.HL + 1)
                v.HU = lee(v.HT + v.HL)

                def quiza():
                    v.HU = v.HC - v.HU
                    si(v.HU < lee(v.HT + v.HL + H_CUA), lambda: (
                        pon(HU=lee(lee(v.HT + H_ORD) + lee(v.HT + v.HL + H_SIT)
                                   + v.HU), HN=0)))
                si(v.HU <= v.HC, quiza)
                si(v.HN * (ex(32) < v.HL), lambda: (error(), pon(HN=0, HU=0)))
            mientras(v.HN, uno)

            def linea():
                v.HU = lee(v.HT + H_LIN) + v.HU * 4
                bits('IV', lee(v.HU + 1))
                v.T = lee(v.HU + 3)
                v.HU = lee(v.HU + 2)
                si(igual(v.T, B), P(IV=v.HU - v.IV), P(IV=v.HU + v.IV))
                si(igual(v.T, F), P(OOB=1))
            si(lee(v.HT + H_IDS), P(IV=v.HU), linea)
            pasado()
            v.E = v.VR

        def arma(tabla, n, paso_, lin):
            """Códigos canónicos (B.3) de las `n` longitudes de `lin`"""
            v.HT = tabla
            rellena(v.HT, H_ORD)
            v.K = 0
            mientras(v.K < n, lambda: (
                pon(T=lee(v.K * paso_ + lin) + v.HT + H_CUA),
                escribe(v.T, lee(v.T) + 1), pon(K=v.K + 1)))
            escribe(v.HT + H_CUA, 0)
            pon(K=1, X=0, Y=0)

            def largo():
                # X código, Y sitio
                v.X = (v.X + lee(v.HT + v.K + H_CUA - 1)) * 2
                v.Y = v.Y + lee(v.HT + v.K + H_CUA - 1)
                escribe(v.HT + v.K, v.X)
                escribe(v.HT + v.K + H_SIT, v.Y)
                escribe(v.HT + v.K + H_SIG, v.Y)
                v.K = v.K + 1
            mientras(v.K < 34, largo)
            v.K = 0

            def coloca():
                v.X = lee(v.K * paso_ + lin)

                def va():
                    v.X = v.X + v.HT + H_SIG
                    v.Y = lee(v.X)
                    escribe(v.X, v.Y + 1)
                    escribe(v.Y + lee(v.HT + H_ORD), v.K)
                si(v.X, va)
                v.K = v.K + 1
            mientras(v.K < n, coloca)

        # --- región genérica (6.2) ---
        def pixel(dst, a, w, h, x, y):
            """dst = píxel (x, y), con sesgo, del mapa `a` de w x h, o 0"""
            pon(GVX=x, GVY=y)
            setattr(v, dst, 0)

            def dentro():
                pon(GVX=v.GVX - SG, GVY=v.GVY - SG)
                setattr(v, dst, lee((w + 31) // 32 * v.GVY + v.GVX // 32 + a)
                        // pot(31 - v.GVX % 32) % 2)
            si((v.GVX >= SG) * (v.GVX < w + SG) * (v.GVY >= SG)
               * (v.GVY < h + SG), dentro)

        def lineas(w, cuantas):
            """Líneas de un píxel por celda, en la punta libre del montón"""
            v.U = w + 2 * ORLA
            si(v.TOP < v.MON + v.U * cuantas, error, lambda: (
                pon(T=v.TOP - v.U * cuantas),
                [setattr(v, n, v.U * k + v.T + ORLA) for k, n in enumerate(
                    ('LA', 'LB', 'LC', 'RA', 'RB', 'RC')[:cuantas])],
                rellena(v.LA - ORLA, v.U * 3)))
            si(v.ERR, P(GH=0, RH=0))

        def empaqueta(dst, b):
            """Mete el bit en GAC; una celda cada 32"""
            pon(GAC=v.GAC * 2 + b, GNB=v.GNB - 1)
            si(igual(v.GNB, 0), lambda: (
                escribe(getattr(v, dst), v.GAC),
                setattr(v, dst, getattr(v, dst) + 1), pon(GAC=0, GNB=32)))

        def fin_fila(dst):
            si(v.GNB < 32, lambda: (
                escribe(getattr(v, dst), v.GAC * pot(v.GNB)),
                setattr(v, dst, getattr(v, dst) + 1)))

        PLANT = [  # máscaras, sitio y adelanto de cada fila, y contexto de TPGD
            dict(GM0=16, GM1=128, GM2=32, GS1=16, GS2=2048, GL1=3, GL2=2, GTP=0x9B25),
            dict(GM0=8, GM1=64, GM2=16, GS1=8, GS2=512, GL1=3, GL2=2, GTP=0x0795),
            dict(GM0=4, GM1=32, GM2=8, GS1=4, GS2=128, GL1=2, GL2=1, GTP=0x00E5),
            dict(GM0=16, GM1=64, GM2=1, GS1=16, GS2=0, GL1=2, GL2=0, GTP=0x0195)]
        NOM = [(3, 1), (-3, 1), (2, 2), (-2, 2)]
        PESO = [(4, 10, 11, 15), (3,), (2,), (4,)]

        def nominales():
            """AX, AY nominales; AY es el valor absoluto"""
            for k, (x, y) in enumerate(NOM):
                pon(**{'AX%d' % k: SG + x, 'AY%d' % k: y})
            si(ex(1) < v.GT, P(AX0=SG + 2))

        def lee_at():
            """Píxeles adaptativos de una región genérica"""
            nominales()

            def par(k):
                s8('AX%d' % k)
                setattr(v, 'AY%d' % k, (256 - lee(v.P)) % 256)
                v.P = v.P + 1
            par(0)
            si(igual(v.GT, 0), lambda: [par(k) for k in (1, 2, 3)])

        def olvida(*zonas):
            for z, n in zonas:
                rellena(z, n)

        @paso
        def gen():
            """Región genérica GW x GH en GD, con el aritmético ya en marcha"""
            ir('mmr')
            si(1 - v.GM, I('gen1'))

        @paso
        def gen1():
            lineas(v.GW, 3)
            for t, d in enumerate(PLANT):
                si(igual(v.GT, t), lambda d=d: pon(**d))
            # AFk: el píxel adaptativo no está en su sitio
            for k, (x, y) in enumerate(NOM):
                q = SG + x
                if k == 0:
                    v.T = SG + 3 - (ex(1) < v.GT)
                    q = v.T
                setattr(v, 'AF%d' % k, 1 - igual(getattr(v, 'AX%d' % k), q)
                        * igual(getattr(v, 'AY%d' % k), y))
                if k:
                    si(v.GT, lambda k=k: setattr(v, 'AF%d' % k, 0))
            v.GFL = v.AF0 + v.AF1 + v.AF2 + v.AF3
            v.GPA = 16
            si(igual(v.GT, 1), P(GPA=8))
            si(igual(v.GT, 2), P(GPA=4))
            pon(GY=0, GLT=0, GWA=v.GD)
            mientras(v.GY < v.GH, fila)
            v.E = v.VG

        def fila():
            si(v.GP, lambda: (
                pon(CX=v.GTP + self.CGB), mq('T'),
                pon(GLT=(v.GLT + v.T) % 2)))

            def igual_que_la_otra():
                # LA = LB, y la fila empaquetada también
                bucle('GX', v.GW, lambda: escribe(v.GX + v.LA, lee(v.GX + v.LB)))
                v.T = (v.GW + 31) // 32
                bucle('GX', v.T, lambda: (
                    si(v.GY, lambda: escribe(v.GWA, lee(v.GWA - v.T)),
                       lambda: escribe(v.GWA, 0)), pon(GWA=v.GWA + 1)))
            # rota las líneas: la que se escribe es la más vieja
            pon(T=v.LC, LC=v.LB, LB=v.LA, LA=v.T)
            si(v.GLT, igual_que_la_otra, fila_suya)
            v.GY = v.GY + 1
            si(v.ERR, P(GY=v.GH))

        def fila_suya():
            pon(GX=0, GR0=0, GAC=0, GNB=32, GR1=lee(v.LB), GR2=lee(v.LC) * (0 < v.GL2))
            v.GR1 = v.GR1 * 2 + lee(v.LB + 1)
            si(igual(v.GL1, 3), P(GR1=v.GR1 * 2 + lee(v.LB + 2)))
            si(igual(v.GL2, 2), P(GR2=v.GR2 * 2 + lee(v.LC + 1)))

            def columna():
                v.GR1 = (v.GR1 * 2 + lee(v.LB + v.GX + v.GL1)) % v.GM1
                v.GR2 = (v.GR2 * 2 + lee(v.LC + v.GX + v.GL2)) % v.GM2
                v.CX = v.GR1 * v.GS1 + v.GR0 + v.GR2 * v.GS2 + self.CGB
                si(v.GFL, adaptativos)
                v.GCO = 0
                si(v.GK, lambda: setattr(
                    v, 'GCO', lee((v.GW + 31) // 32 * v.GY + v.GX // 32 + v.GK)
                    // pot(31 - v.GX % 32) % 2))
                si(v.GCO, P(GBA=0), lambda: mq('GBA'))
                escribe(v.LA + v.GX, v.GBA)
                v.GR0 = (v.GR0 * 2 + v.GBA) % v.GM0
                empaqueta('GWA', v.GBA)
                v.GX = v.GX + 1
            mientras(v.GX < v.GW, columna)
            fin_fila('GWA')

        def adaptativos():
            for k in range(4):
                ax, ay = getattr(v, 'AX%d' % k), getattr(v, 'AY%d' % k)

                def cambia(k=k, ax=ax, ay=ay):
                    peso = ex(1 << PESO[0][k]) if k else v.GPA
                    v.U = v.CX - self.CGB
                    v.CX = v.CX - v.U // peso % 2 * peso
                    si(ay < 3, lambda: (
                        pon(U=v.LA),
                        si(igual(ay, 1), P(U=v.LB)), si(igual(ay, 2), P(U=v.LC)),
                        pon(U=lee(v.U + v.GX + ax - SG))),
                        lambda: pixel('U', v.GD, v.GW, v.GH, v.GX + ax,
                                      v.GY + SG - ay))
                    v.CX = v.CX + v.U * peso
                si(getattr(v, 'AF%d' % k), cambia)

        # --- MMR (6.2.6, T.6) ---
        def codigo(dst, base, maximo):
            """dst = entrada de la tabla `base` para los bits que siguen, o 0"""
            pon(U=1, V=0, W=0)

            def uno():
                bit('T')
                pon(U=v.U * 2 + v.T, W=v.W + 1)
                v.V = lee(v.U + base)
            mientras((1 - (0 < v.V)) * (v.W < maximo), uno)
            setattr(v, dst, v.V)
            pasado()

        @paso
        def mmr():
            """GW x GH en GD desde el bit BP; acaba en frontera de octeto.  De cada
            fila se guarda dónde cambia de color, no los píxeles"""
            # LA cambios de esta fila (GL2 hechos), LB los de la anterior (GL1 por
            # dónde se va), cada lista en media punta libre del montón
            pon(RFS=(v.TOP - v.MON) // 2, GY=0, GWA=v.GD, GN1=1, LA=v.MON)
            v.LB = v.MON + v.RFS
            si(v.RFS < 8, error)

            def fin_lista(q):
                for k in range(3):
                    escribe(q + k, v.GW)
            si(v.ERR, P(GH=0), lambda: fin_lista(v.LB))

            def fila_mmr():
                # GX primer píxel sin decidir; GN0 desde dónde se busca b1
                pon(GX=0, GN0=0, GCO=0, GL1=0, GL2=0, GAC=0, GNB=32)
                mientras(v.GX < v.GW, modo)
                fin_fila('GWA')
                fin_lista(v.LA + v.GL2)
                pon(T=v.LB, LB=v.LA, LA=v.T)
                v.GY = v.GY + 1
                si(v.ERR, P(GY=v.GH))

            def pinta_hasta(x):
                v.GR1 = x
                si(v.GW < v.GR1, P(GR1=v.GW))
                v.GVX = 0
                si(v.GX < v.GR1, P(GVX=v.GR1 - v.GX, GX=v.GR1))

                def trozo():
                    v.GVY = v.GNB
                    si(v.GVX < v.GVY, P(GVY=v.GVX))
                    v.T = pot(v.GVY)
                    pon(GAC=(v.GAC + v.GCO) * v.T - v.GCO, GNB=v.GNB - v.GVY,
                        GVX=v.GVX - v.GVY)
                    si(igual(v.GNB, 0), lambda: (
                        escribe(v.GWA, v.GAC), pon(GWA=v.GWA + 1, GAC=0, GNB=32)))
                mientras(v.GVX, trozo)

            def cambia():
                """Otro color en GX; dos cambios en el mismo sitio se anulan"""
                v.GCO = 1 - v.GCO
                v.T = 0
                si(v.GL2, P(T=igual(lee(v.LA + v.GL2 - 1), v.GX)))
                si(v.T, P(GL2=v.GL2 - 1), lambda: (
                    escribe(v.LA + v.GL2, v.GX), pon(GL2=v.GL2 + 1),
                    si(v.RFS < v.GL2 + 6, lambda: (error(), pon(GL2=0)))))

            def busca_b1():
                """GR0 = b1 y GL1 su sitio: los cambios a negro son los pares"""
                v.T = 1
                mientras(v.T * (0 < v.GL1), lambda: si(
                    v.GN0 <= lee(v.LB + v.GL1 - 1), P(GL1=v.GL1 - 1), P(T=0)))
                si(1 - igual(v.GL1 % 2, v.GCO), P(GL1=v.GL1 + 1))
                v.GR0 = lee(v.LB + v.GL1)
                mientras((v.GR0 < v.GN0) * (v.GR0 < v.GW), lambda: (
                    pon(GL1=v.GL1 + 1),
                    si(lee(v.LB + v.GL1) < v.GW, P(GL1=v.GL1 + 1)),
                    pon(GR0=lee(v.LB + v.GL1))))

            def modo():
                v.GR2 = 0
                si(v.ERR, P(GN1=0))
                si(v.GN1, lambda: codigo('GR2', self.MOD, 7))
                # sin código: fin de los datos, y lo que queda es blanco
                si(igual(v.GR2, 0), lambda: (
                    pon(GN1=0, GCO=0), pinta_hasta(v.GW)), con_codigo)

            def con_codigo():
                si(v.GR2 < 9, lambda: (busca_b1(), si(
                    v.GR2 < 8, vertical, paso_)), dos_tramos)
                v.GN0 = v.GX + 1

            def vertical():
                v.GR0 = v.GR0 + v.GR2
                si(v.GR0 < 4, P(GR0=4))
                pinta_hasta(v.GR0 - 4)
                cambia()

            def paso_():
                pinta_hasta(lee(v.LB + v.GL1 + 1))

            def tramo():
                v.GTP = 0
                v.GF = 1

                def trozo():
                    si(v.GCO, lambda: codigo('GF', self.NEG, 13),
                       lambda: codigo('GF', self.BLA, 12))
                    si(igual(v.GF, 0), lambda: (error(), pon(GF=1)))
                    v.GTP = v.GTP + v.GF - 1
                    v.GF = ex(64) < v.GF
                mientras(v.GF, trozo)
                pinta_hasta(v.GX + v.GTP)
                cambia()

            def dos_tramos():
                bucle('J', 2, tramo)
            mientras(v.GY < v.GH, fila_mmr)

            def eofb():
                v.K = v.BP
                bits('T', 24)
                si(1 - igual(v.BV, 0x001001), P(BP=v.K))
            si(v.BP + 24 < v.MFI * 8 + 1, eofb)
            alinea()
            v.E = v.VG

        # --- refinamiento (6.3) ---
        def linea_ref(dst):
            """Fila RY de la referencia en `dst`, en columnas de la región"""
            pon(RFS=(v.FW + 31) // 32, RPX=0)
            v.RIG = (v.RY >= SG) * (v.RY < v.FH + SG)

            def una():
                # columna de la referencia: x - 1 - FX
                v.U = v.RPX + SG + SG - 1 - v.FX
                v.V = 0
                si(v.RIG * (v.U >= SG) * (v.U < v.FW + SG), lambda: (
                    pon(U=v.U - SG),
                    pon(V=lee((v.RY - SG) * v.RFS + v.U // 32 + v.FA)
                        // pot(31 - v.U % 32) % 2)))
                escribe(getattr(v, dst) + v.RPX - 1, v.V)
                v.RPX = v.RPX + 1
            mientras(v.RPX < v.RW + 2, una)

        @paso
        def ref():
            """RW x RH en RD a partir de FA (FW x FH) desplazado (FX, FY)"""
            lineas(v.RW, 6)
            v.QF = 1 - (igual(v.QX0, SG - 1) * igual(v.QY0, SG - 1)
                        * igual(v.QX1, SG - 1) * igual(v.QY1, SG - 1))
            si(v.RT, P(QF=0))
            pon(GWA=v.RD, RLT=0, GY=0)
            # filas y - FY - 1, y - FY, y - FY + 1
            for n, d in (('RA', 0), ('RB', 1)):
                v.RY = SG + SG + d - 1 - v.FY
                linea_ref(n)

            def fila_ref():
                v.RY = v.GY + SG + SG + 1 - v.FY
                linea_ref('RC')
                si(v.RP, lambda: (
                    pon(CX=self.CGR + 0x100 - v.RT * 0x80), mq('T'),
                    pon(RLT=(v.RLT + v.T) % 2)))
                pon(T=v.LB, LB=v.LA, LA=v.T)
                pon(GX=0, R0=0, GAC=0, GNB=32, RP3=lee(v.LB))
                for d, n in (('RA3', 'RA'), ('RB3', 'RB'), ('RC3', 'RC')):
                    q = getattr(v, n)
                    setattr(v, d, lee(q - 1) * 2 + lee(q))
                mientras(v.GX < v.RW, columna)
                fin_fila('GWA')
                pon(T=v.RA, RA=v.RB, RB=v.RC, RC=v.T, GY=v.GY + 1)
                si(v.ERR, P(GY=v.RH))

            def columna():
                v.RP3 = (v.RP3 * 2 + lee(v.LB + v.GX + 1)) % 8
                for d, n in (('RA3', 'RA'), ('RB3', 'RB'), ('RC3', 'RC')):
                    setattr(v, d, (getattr(v, d) * 2
                                   + lee(getattr(v, n) + v.GX + 1)) % 8)
                v.RIG = 0
                si(v.RLT, lambda: (
                    pon(T=(v.RA3 * 8 + v.RB3) * 8 + v.RC3),
                    pon(RIG=igual(v.T, 0) + igual(v.T, 511))))
                si(v.RIG, P(GBA=v.RB3 % 2), decodifica)
                escribe(v.LA + v.GX, v.GBA)
                v.R0 = v.GBA
                empaqueta('GWA', v.GBA)
                v.GX = v.GX + 1

            def decodifica():
                si(v.RT, P(CX=v.RP3 * 2 + v.R0 + v.RC3 % 4 * 16 + v.RB3 * 64
                           + v.RA3 // 2 % 2 * 512 + self.CGR),
                   P(CX=v.RP3 * 2 + v.R0 + v.RC3 * 16 + v.RB3 * 128
                     + v.RA3 * 1024 + self.CGR))
                si(v.QF, propios)
                mq('GBA')

            def propios():
                # uno en lo ya decodificado y otro en la referencia
                v.CX = v.CX - v.RP3 // 4 * 8 - v.RA3 // 4 * 4096
                si(igual(v.QY0, SG), P(U=lee(v.LA + v.GX + v.QX0 - SG)),
                   lambda: pixel('U', v.RD, v.RW, v.RH, v.GX + v.QX0,
                                 v.GY + v.QY0))
                v.CX = v.CX + v.U * 8
                pixel('U', v.FA, v.FW, v.FH, v.GX + v.QX1 + SG - v.FX,
                      v.GY + v.QY1 + SG - v.FY)
                v.CX = v.CX + v.U * 4096
            mientras(v.GY < v.RH, fila_ref)
            v.E = v.VT

        def lee_at_ref():
            pon(QX0=SG - 1, QY0=SG - 1, QX1=SG - 1, QY1=SG - 1)
            si(1 - v.RT, lambda: [s8(n) for n in ('QX0', 'QY0', 'QX1', 'QY1')])

        # --- composición ---
        @paso
        def comp():
            """OA (OW x OH) sobre DA (DW x DH) en (OX, OY) con el operador OP"""
            pon(OSS=(v.OW + 31) // 32, ODS=(v.DW + 31) // 32, U=v.OX % 32)
            pon(OPR=pot(v.U), OPL=pot(32 - v.U), V=v.OX // 32, OY1=0, OYF=0)
            # índice, por píxel de destino * 2 + origen, del resultado
            v.OTT = 14
            for k, t in ((1, 8), (2, 6), (3, 9), (4, 10)):
                si(igual(v.OP, k), P(OTT=t))
            v.Q = v.OW % 32
            si(v.Q, P(Q=pot(32 - v.Q)), P(Q=1))     # resto de la última celda
            v.W = v.DW % 32
            si(v.W, P(W=pot(32 - v.W)), P(W=1))
            si(v.V < SG32, P(I=SG32 - 1 - v.V), P(I=0))
            v.X = v.V + v.I
            si(v.OY < SG, P(OY1=SG - v.OY))
            si(v.OY < v.DH + SG, P(OYF=v.DH + SG - v.OY))
            si(v.OH < v.OYF, P(OYF=v.OH))
            si((v.OW < 1) + (v.DW < 1), P(OYF=0))

            def fila_c():
                pon(OI=v.I, OC=v.X, OCA=0, OCM=0)
                mientras((v.OI <= v.OSS) * (v.OC < v.ODS + SG32), celda)
                v.OY1 = v.OY1 + 1

            def celda():
                pon(OWW=0, OMM=0)
                si(v.OI < v.OSS, lambda: (
                    pon(OWW=lee(v.OY1 * v.OSS + v.OI + v.OA), OMM=UNOS),
                    si(igual(v.OI + 1, v.OSS), P(OMM=P32 - v.Q))))
                pon(OS=v.OWW // v.OPR + v.OCA, OM=v.OMM // v.OPR + v.OCM)
                pon(OCA=v.OWW % v.OPR * v.OPL, OCM=v.OMM % v.OPR * v.OPL)
                si(v.OC >= SG32, lambda: si(v.OM, aplica))
                pon(OI=v.OI + 1, OC=v.OC + 1)

            def aplica():
                si(igual(v.OC + 1, v.ODS + SG32), lambda: pon(
                    OS=v.OS - v.OS % v.W, OM=v.OM - v.OM % v.W))
                v.ODI = (v.OY + v.OY1 - SG) * v.ODS + v.OC - SG32 + v.DA
                v.OD = lee(v.ODI)
                # atajos: 0 nada, 1 el origen tal cual, 2 bit a bit
                v.T = 2
                si(igual(v.OP, 0) + igual(v.OP, 2),
                   lambda: (si(igual(v.OD, 0), P(T=1)), si(igual(v.OS, 0), P(T=0))))
                si(igual(v.OP, 4) * igual(v.OM, UNOS), P(T=1))
                si(igual(v.OP, 1) * igual(v.OS, v.OM), P(T=0))
                si(igual(v.T, 1), lambda: escribe(v.ODI, v.OS))
                si(igual(v.T, 2), a_bits)

            def a_bits():
                pon(OR=0, OQ=32)

                def uno():
                    v.T = v.OD // (P32 >> 1)
                    si(v.OM // (P32 >> 1), P(T=v.OTT // pot(
                        v.T * 2 + v.OS // (P32 >> 1)) % 2))
                    pon(OR=v.OR * 2 + v.T, OQ=v.OQ - 1)
                    for n in ('OD', 'OS', 'OM'):
                        setattr(v, n, getattr(v, n) % (P32 >> 1) * 2)
                mientras(v.OQ, uno)
                escribe(v.ODI, v.OR)
            mientras(v.OY1 < v.OYF, fila_c)
            v.E = v.VC

        # --- región de texto (6.4) ---
        def mesura(dst):
            """ERR si una coordenada se va tan lejos que el sesgo no la cubre"""
            si((getattr(v, dst) < SG - (1 << 36))
               + (ex(SG + (1 << 36)) < getattr(v, dst)), error)

        @paso
        def tex():
            pon(ZI=0, ZFS=SG)
            pide('ZDTH', DT, 'tex1')

        @paso
        def tex1():
            pon(ZST=v.ZT * SG + SG - v.IV * v.ZT)
            ir('texs')

        @paso
        def texs():
            v.E = v.VX
            si(v.ZI < v.ZN, lambda: pide('ZDTH', DT, 'texs1'))

        @paso
        def texs1():
            v.ZST = v.IV * v.ZT + v.ZST - v.ZT * SG
            mesura('ZST')
            pide('ZFSH', FS, 'texf')

        @paso
        def texf():
            v.ZFS = v.ZFS + v.IV - SG
            v.ZCS = v.ZFS
            ir('texi')
            mesura('ZFS')

        @paso
        def texd():
            def sigue():
                v.ZCS = v.ZCS + v.IV + v.ZD - SG - SG
                si(v.ZI < v.ZN, I('texi'), P(E=v.VX))
                mesura('ZCS')
            si(v.OOB, I('texs'), sigue)

        @paso
        def texi():
            v.ZMT = v.MON
            v.ZCT = 0
            # sin datos no hay más símbolos: que un número falso no dé vueltas
            si(ex(1 << 10) < v.FAL, error)
            si(igual(v.ZT, 1), I('texid'), lambda: si(
                v.ZH, lambda: (bits('ZCT', v.ZLS), ir('texid')),
                lambda: pide('ZFSH', IT, 'texit')))

        @paso
        def texit():
            v.ZCT = v.IV - SG
            ir('texid')

        @paso
        def texid():
            v.ZCT = v.ZCT + v.ZST
            pide_id('texr')

        @paso
        def texr():
            v.T = 0
            si(v.IV < v.ZNS, P(T=lee(v.IV + v.ZSY)), error)
            simbolo(('YA', 'YW', 'YH'))
            si(v.ZR, lambda: si(v.ZH, lambda: (bits('IV', 1), pon(IV=v.IV + SG),
                                               ir('texr1')),
                                lambda: pide('ZWH', RI, 'texr1')), I('texp'))

        @paso
        def texr1():
            si(igual(v.IV, SG), I('texp'), lambda: pide('ZWH', RDW, 'texw'))

        @paso
        def texw():
            v.ZRW = v.IV
            pide('ZHT', RDH, 'texh')

        @paso
        def texh():
            v.ZRHV = v.IV
            pide('ZXH', RDX, 'texx')

        @paso
        def texx():
            v.ZRX = v.IV
            pide('ZYH', RDY, 'texy')

        @paso
        def texy():
            v.FY = v.ZRHV // 2 + v.IV - SG // 2
            si(v.ZH, lambda: pide_h(v.ZSH, 'texz'), I('texg'))

        @paso
        def texz():
            huffman_aritmetico()
            ir('texg')

        def huffman_aritmetico():
            """Los IV octetos que siguen son un trozo aritmético"""
            v.ZRZ = v.IV - SG
            alinea()
            v.ZRB = v.BP // 8
            mq_empieza(v.ZRB)

        @paso
        def texg():
            si((v.YW + v.ZRW < SG) + (v.YH + v.ZRHV < SG), error, texg_si)

        def texg_si():
            pon(RW=v.YW + v.ZRW - SG, RH=v.YH + v.ZRHV - SG)
            pon(FA=v.YA, FW=v.YW, FH=v.YH, RP=0,
                FX=v.ZRW // 2 + v.ZRX - SG // 2)
            mapa('RD', v.RW, v.RH)
            v.VT = num('texq')
            ir('ref')

        @paso
        def texq():
            si(v.ZH, lambda: (pon(BP=(v.ZRB + v.ZRZ) * 8), pasado()))
            pon(YA=v.RD, YW=v.RW, YH=v.RH)
            ir('texp')

        # ZC: 0 abajo izquierda, 1 arriba izquierda, 2 abajo derecha, 3 arriba
        # derecha.  X, Y dicen si la esquina es la derecha y la de abajo
        @paso
        def texp():
            pon(X=v.ZC // 2, Y=1 - v.ZC % 2)
            si(v.ZTR, lambda: si(v.Y, P(ZCS=v.ZCS + v.YH - 1)),
               lambda: si(v.X, P(ZCS=v.ZCS + v.YW - 1)))
            si(v.ZTR, P(OX=v.ZCT, OY=v.ZCS), P(OX=v.ZCS, OY=v.ZCT))
            si(v.X, P(OX=v.OX + 1 - v.YW))
            si(v.Y, P(OY=v.OY + 1 - v.YH))
            pon(OA=v.YA, OW=v.YW, OH=v.YH, DA=v.ZA, DW=v.ZW, DH=v.ZHH, OP=v.ZOP)
            v.VC = num('texn')
            ir('comp')

        @paso
        def texn():
            pon(X=v.ZC // 2, Y=1 - v.ZC % 2)
            si(v.ZTR, lambda: si(1 - v.Y, P(ZCS=v.ZCS + v.YH - 1)),
               lambda: si(1 - v.X, P(ZCS=v.ZCS + v.YW - 1)))
            pon(ZI=v.ZI + 1, MON=v.ZMT)
            pide('ZDSH', DS, 'texd')

        # --- segmentos (7.2) ---
        @paso
        def sig():
            v.P = v.NXT
            ir('seg')

        @paso
        def seg():
            si(v.FI < v.P + 11, P(E=0), cabecera)

        def cabecera():
            u('SN', 4)
            u('SF', 1)
            v.TY = v.SF % 64
            v.NR = lee(v.P) // 32
            si(igual(v.NR, 7), lambda: (
                u('NR', 4), pon(NR=v.NR % (1 << 29)),
                si(ex(MAX_REF - 1) < v.NR, lambda: (error(), pon(NR=0))),
                pon(P=v.P + (v.NR + 8) // 8)), P(P=v.P + 1))
            v.N = 1 + (ex(256) < v.SN) + (ex(65536) < v.SN) * 2

            def refiere():
                v.U = 0
                bucle('J', v.N, lambda: (pon(U=v.U * 256 + lee(v.P), P=v.P + 1)))
                # J: su entrada en SEG, o 0
                pon(J=v.NS * 8, T=0)

                def busca():
                    v.J = v.J - 8
                    si(igual(lee(v.J + self.SEG), v.U),
                       P(T=v.J + self.SEG, J=0))
                mientras(v.J, busca)
                escribe(v.I + self.REF, v.T)
            bucle('I', v.NR, refiere)
            v.P = v.P + 1 + v.SF // 64 % 2 * 3
            u('LN', 4)
            v.ST = v.P
            v.RGF = 0
            si(igual(v.LN, UNOS), sin_largo)
            v.NXT = v.ST + v.LN
            v.MFI = v.NXT
            si(v.FI < v.MFI, P(MFI=v.FI))
            v.SMON = v.MON
            v.TOP = self.MONFIN
            ir('sig')
            for t, n in ((48, 'pag'), (0, 'dic'), (53, 'tab'), (16, 'pat')):
                si(igual(v.TY, t), I(n))
            for ts, n in (((4, 6, 7), 'rtex'), ((20, 22, 23), 'sem'),
                          ((36, 38, 39), 'rgen'), ((40, 42, 43), 'rref')):
                si(sum((igual(v.TY, t) for t in ts), ex(0)), I(n))

        def sin_largo():
            """Región genérica de largo desconocido (7.2.7): FF AC o 00 00 y,
            detrás, las filas que tiene de verdad"""
            v.K = lee(v.ST + 17) % 2            # MMR
            pon(U=255 - v.K * 255, V=172 - v.K * 172, K=v.ST + 18)
            mientras((v.K + 6 < v.FI) * (1 - igual(lee(v.K), v.U)
                                         * igual(lee(v.K + 1), v.V)),
                     P(K=v.K + 1))
            pon(LN=v.K + 6 - v.ST, P=v.K + 2)
            u('RGF', 4)
            pon(P=v.ST, RGF=v.RGF + 1)

        def guarda(tipo, a, b, c, d=0, f=0):
            """Apunta el resultado del segmento para quien lo refiera"""
            def cabe():
                v.K = v.NS * 8 + self.SEG
                for k, x in enumerate((v.SN, tipo, a, b, c, d, f)):
                    escribe(v.K + k, x)
                v.NS = v.NS + 1
            si(v.NS < MAX_SEG, cabe, error)

        def info_region():
            for n in ('RGW', 'RGH'):
                u(n, 4)
            u32s('RGX')
            u32s('RGY')
            u('RGO', 1)
            v.RGO = v.RGO % 8
            si(v.RGF, P(RGH=v.RGF - 1))

        @paso
        def region():
            """El mapa RD (RGW x RGH) a la página, o guardado si es intermedio"""
            ir('sig')
            si(igual(v.TY, 4) + igual(v.TY, 20) + igual(v.TY, 36)
               + igual(v.TY, 40), lambda: guarda(1, v.RD, v.RGW, v.RGH),
               a_pagina)

        def a_pagina():
            pon(OA=v.RD, OW=v.RGW, OH=v.RGH, OX=v.RGX, OY=v.RGY, OP=v.RGO,
                DA=v.PA, DW=v.PW, DH=v.PH, VC=num('suelta'))
            ir('comp')

        @paso
        def suelta():
            v.MON = v.SMON
            ir('sig')

        @paso
        def pag():
            def primera():
                u('PW', 4)
                u('PH', 4)
                # alto desconocido (franjas): el de la imagen del PDF
                si(igual(v.PH, UNOS), P(PH=v.IH))
                v.J = lee(v.P + 8) // 4 % 2
                mapa('PA', v.PW, v.PH, v.J)
                si(v.ERR, P(PH=0))
            si(igual(v.PW, 0), primera)
            ir('sig')

        def aritmetica_en_p():
            mq_empieza(v.P)

        TAM_GB = 1 << 16

        @paso
        def rgen():
            info_region()
            u('U', 1)
            pon(GM=v.U % 2, GT=v.U // 2 % 4, GP=v.U // 8 % 2)
            si(1 - v.GM, lee_at)
            olvida((self.CGB, TAM_GB))
            v.BP = v.P * 8
            aritmetica_en_p()
            pon(GW=v.RGW, GH=v.RGH, GK=0, VG=num('region'))
            mapa('RD', v.RGW, v.RGH)
            v.GD = v.RD
            ir('mmrt')

        @paso
        def mmrt():
            """Tablas de MMR antes de una genérica que las use"""
            si(v.GM * (1 - v.THM), self._tablas_huffman)
            ir('gen')

        @paso
        def rref():
            info_region()
            u('U', 1)
            pon(RT=v.U % 2, RP=v.U // 2 % 2)
            lee_at_ref()
            olvida((self.CGR, 1 << 13))
            aritmetica_en_p()
            pon(FX=SG, FY=SG, RW=v.RGW, RH=v.RGH, FA=0)

            def usa(k=0):
                v.T = lee(v.I + self.REF)
                si(v.T, lambda: si(igual(lee(v.T + 1), 1), P(
                    FA=lee(v.T + 2), FW=lee(v.T + 3), FH=lee(v.T + 4))))
            bucle('I', v.NR, usa)

            def de_pagina():
                # lo que ya hay en la página, en el sitio de la región
                pon(FA=v.PA, FW=v.PW, FH=v.PH, FX=SG + SG - v.RGX,
                    FY=SG + SG - v.RGY)
            si(igual(v.FA, 0), de_pagina)
            mapa('RD', v.RGW, v.RGH)
            v.VT = num('region')
            ir('ref')

        # --- diccionario de patrones y semitonos (6.6, 6.7) ---
        @paso
        def pat():
            u('U', 1)
            pon(GM=v.U % 2, GT=v.U // 2 % 4, GP=0, GK=0)
            u('KB', 1)
            u('KH', 1)
            u('KM', 4)
            v.KN = v.KM + 1
            v.BP = v.P * 8
            aritmetica_en_p()
            olvida((self.CGB, TAM_GB))
            nominales()
            pon(AX0=SG - v.KB, AY0=0)
            reserva('KP', v.KN)
            pon(GW=v.KN * v.KB, GH=v.KH, VG=num('pat1'))
            v.W = (v.GW + 31) // 32 * v.GH
            si(v.TOP < v.MON + v.W, error, P(TOP=v.TOP - v.W))
            v.GD = v.TOP
            v.KI = 0
            ir('mmrt')

        @paso
        def pat1():
            """Un patrón por vuelta, recortado de la tira"""
            def uno():
                mapa('DA', v.KB, v.KH)
                escribe(v.KI + v.KP, v.KB * PSW + v.DA + v.KH * PSH)
                pon(DW=v.KB, DH=v.KH, OA=v.GD, OW=v.GW, OH=v.GH, OY=SG, OP=4,
                    OX=SG - v.KI * v.KB, KI=v.KI + 1, VC=num('pat1'))
                ir('comp')
            si(v.KI < v.KN, uno, lambda: (guarda(2, v.KP, v.KN, 0), ir('sig')))

        @paso
        def sem():
            info_region()
            u('KFL', 1)
            u('KGW', 4)
            u('KGH', 4)
            u32s('KGX')
            u32s('KGY')
            u('KRX', 2)
            u('KRY', 2)
            pon(GM=v.KFL % 2, GT=v.KFL // 2 % 4, GP=0, GK=0, KN=0)
            v.T = lee(self.REF) * (0 < v.NR)
            si(v.T, lambda: si(igual(lee(v.T + 1), 2),
                               P(KP=lee(v.T + 2), KN=lee(v.T + 3))))
            si(igual(v.KN, 0), error, sem_si)

        def sem_si():
            mapa('RD', v.RGW, v.RGH, v.KFL // 128)
            v.T = lee(v.KP)
            simbolo(('YA', 'KB', 'KH'))
            v.KBP = 0
            mientras(pot(v.KBP) < v.KN, P(KBP=v.KBP + 1))
            si(ex(1 << 22) < v.KGW, P(KGW=1 << 23))
            si(ex(1 << 22) < v.KGH, P(KGH=1 << 23))
            reserva('KV', v.KGW * v.KGH)
            rellena(v.KV, v.U)
            nominales()
            olvida((self.CGB, TAM_GB))
            v.BP = v.P * 8
            aritmetica_en_p()
            pon(GW=v.KGW, GH=v.KGH, VG=num('sem1'), KJ=0)
            mapa('GD', v.KGW, v.KGH)
            v.E = num('salto')
            si(v.KFL // 8 % 2, I('salta'))

        def posicion():
            """OX, OY del punto (KNG, KMG) de la rejilla, en 1/256 con sesgo"""
            v.OX = (v.KMG * v.KRY + v.KNG * v.KRX + v.KGX + SG * 255) // 256
            v.OY = (v.KMG * v.KRX + v.KGY + SG * 255 - v.KNG * v.KRY) // 256

        @paso
        def salta():
            """HSKIP: puntos cuyo patrón cae fuera de la región"""
            mapa('KS', v.KGW, v.KGH)
            pon(GK=v.KS, GWA=v.KS, KMG=0)

            def fila_s():
                pon(KNG=0, GAC=0, GNB=32)

                def uno():
                    posicion()
                    v.T = ((v.OX + v.KB <= SG) + (v.OX >= v.RGW + SG)
                           + (v.OY + v.KH <= SG) + (v.OY >= v.RGH + SG))
                    empaqueta('GWA', 0 < v.T)
                    v.KNG = v.KNG + 1
                mientras(v.KNG < v.KGW, uno)
                fin_fila('GWA')
                v.KMG = v.KMG + 1
            mientras(v.KMG < v.KGH, fila_s)
            ir('salto')

        @paso
        def salto():
            si(v.KBP, I('mmrt'), I('sem2'))
            pon(KMG=0, KNG=0)

        @paso
        def sem1():
            """Un plano de bits más, en código Gray"""
            v.K = v.KV
            v.W = (v.KGW + 31) // 32

            def fila_p():
                bucle('X', v.KGW, lambda: (
                    pon(T=lee(v.K), U=lee(v.Y * v.W + v.X // 32 + v.GD)
                        // pot(31 - v.X % 32) % 2),
                    escribe(v.K, v.T * 2 + (v.T + v.U) % 2), pon(K=v.K + 1)))
            bucle('Y', v.KGH, fila_p)
            v.KJ = v.KJ + 1
            si(v.KJ < v.KBP, I('gen'), I('sem2'))
            pon(KMG=0, KNG=0)

        @paso
        def sem2():
            def uno():
                v.T = lee(v.KMG * v.KGW + v.KNG + v.KV)
                si(v.KN <= v.T, P(T=v.KN - 1))
                v.T = lee(v.T + v.KP)
                simbolo(('OA', 'OW', 'OH'))
                posicion()
                pon(DA=v.RD, DW=v.RGW, DH=v.RGH, OP=v.KFL // 16 % 8,
                    KNG=v.KNG + 1, VC=num('sem2'))
                si(igual(v.KNG, v.KGW), P(KNG=0, KMG=v.KMG + 1))
                ir('comp')
            si((v.KMG < v.KGH) * (0 < v.KGW), uno, I('region'))

        # --- tablas de Huffman propias (anexo B.2) ---
        def linea_tabla(largo, rango, base, clase):
            """Añade una línea en K"""
            si(ex(32) < largo, error)
            escribe(v.K, largo)
            escribe(v.K + 1, rango)
            escribe(v.K + 2, base)
            escribe(v.K + 3, clase)
            pon(K=v.K + 4, J=v.J + 1)

        @paso
        def tab():
            u('SFL', 1)
            u32s('X')
            u32s('Y')
            pon(BP=v.P * 8, U=v.SFL // 2 % 8 + 1, V=v.SFL // 16 % 8 + 1, J=0)
            v.HU = v.MON + H_CAB
            v.K = v.HU

            def una():
                bits('HC', v.U)
                bits('HL', v.V)
                si(ex(32) < v.HL, lambda: (error(), pon(HL=0)))
                linea_tabla(v.HC, v.HL, v.X, 0)
                v.X = v.X + pot(v.HL)
                si(v.TOP < v.K + 64, error)
                si(v.ERR, P(X=v.Y))
            v.HN = v.X
            mientras(v.X < v.Y, una)
            bits('HC', v.U)
            linea_tabla(v.HC, 32, v.HN - 1, B)
            bits('HC', v.U)
            linea_tabla(v.HC, 32, v.X, 0)
            si(v.SFL % 2, lambda: (
                bits('HC', v.U), linea_tabla(v.HC, 0, SG, F)))
            v.HT = v.MON
            escribe(v.HT + H_ORD, v.K)
            escribe(v.HT + H_LIN, v.HU)
            escribe(v.HT + H_IDS, 0)
            pon(MON=v.K + v.J, N=v.J)
            si(v.TOP < v.MON, error)
            guarda(3, v.HT, 0, 0)
            ir('tab1')

        @paso
        def tab1():
            arma(v.HT, v.N, 4, v.HU)
            ir('sig')

        @paso
        def serie():
            """Las quince tablas de serie, y a VH"""
            v.E = v.VH
            si(1 - v.THS, haz_serie)

        def haz_serie():
            pon(I=0, THS=1)
            for k, t in enumerate(_HUF):
                h = self.HUF + k * H_SERIE
                escribe(h + H_LIN, h + H_CAB)
                escribe(h + H_IDS, 0)
                escribe(h + H_ORD, h + H_CAB + 4 * 24)
                for j in range(24):
                    x = t[j] if j < len(t) else (0, 0, 0)
                    c = (*x, 0)[:4]
                    if j < len(t):
                        for q, y in enumerate((c[0], c[1], c[2] + SG, c[3])):
                            escribe(h + H_CAB + 4 * j + q, y)
                    else:
                        escribe(h + H_CAB + 4 * j, 0)

            def una():
                pon(X=v.I * H_SERIE + self.HUF)
                pon(HU=v.X + H_CAB)
                arma(v.X, 24, 4, v.HU)
                v.I = v.I + 1
            mientras(v.I < 15, una)

        def elige_tabla(dst, cual, tablas):
            """dst = tabla `cual`: una de serie (número de B.x) o la siguiente de
            las propias que refiere el segmento"""
            v.T = cual

            def propia():
                setattr(v, dst, 0)

                def mira():
                    v.T = lee(v.I + self.REF)
                    si(v.T, lambda: si(igual(lee(v.T + 1), 3), lambda: (
                        setattr(v, dst, lee(v.T + 2)))))
                    v.I = v.I + 1
                mientras((v.I < v.NR) * (1 - (0 < getattr(v, dst))), mira)
                si(1 - (0 < getattr(v, dst)), error)
            for k, b in enumerate(tablas):
                si(igual(v.T, k), lambda b=b: setattr(
                    v, dst, self.HUF + (b - 1) * H_SERIE))
            si(ex(len(tablas) - 1) < v.T, propia)

        def serie_n(b):
            return self.HUF + (b - 1) * H_SERIE

        def junta_simbolos():
            """SNI = símbolos de los diccionarios referidos.  SEP = su tabla si
            solo hay uno"""
            pon(SNI=0, SEP=0, SIC=0)

            def suma():
                v.T = lee(v.I + self.REF)
                si(v.T, lambda: si(igual(lee(v.T + 1), 0), lambda: (
                    pon(SNI=v.SNI + lee(v.T + 3), SIC=v.SIC + 1,
                        SRT=v.T, SEP=lee(v.T + 2)))))
            bucle('I', v.NR, suma)

        def copia_simbolos(dst):
            """A `dst` (que avanza) los de todos los diccionarios referidos"""
            def de_uno():
                v.T = lee(v.I + self.REF)
                si(v.T, lambda: si(igual(lee(v.T + 1), 0), lambda: (
                    pon(U=lee(v.T + 2), V=lee(v.T + 3)),
                    mientras(v.V, lambda: (
                        escribe(getattr(v, dst), lee(v.U)),
                        setattr(v, dst, getattr(v, dst) + 1),
                        pon(U=v.U + 1, V=v.V - 1))))))
            bucle('I', v.NR, de_uno)

        def bits_de_id(n):
            """ZCL = bits para numerar n símbolos"""
            v.ZCL = 0
            mientras((v.ZCL < 40) * (pot(v.ZCL) < n), P(ZCL=v.ZCL + 1))

        def olvida_enteros():
            """Contextos de enteros y del número de símbolo"""
            olvida((self.CIN, 13 * 512))
            si(ex(MAX_IDS) < v.ZCL, lambda: si(1 - v.ZH, error))
            si(v.ZCL <= MAX_IDS, lambda: olvida((self.CID, pot(v.ZCL))))

        # --- segmento de región de texto (7.4.3) ---
        @paso
        def rtex():
            info_region()
            u('SFL', 2)
            pon(ZH=v.SFL % 2, ZR=v.SFL // 2 % 2, ZLS=v.SFL // 4 % 4,
                ZC=v.SFL // 16 % 4, ZTR=v.SFL // 64 % 2, ZOP=v.SFL // 128 % 4,
                ZDP=v.SFL // 512 % 2, ZD=v.SFL // 1024 % 32 + SG,
                RT=v.SFL // 32768, ZF=0)
            v.ZT = pot(v.ZLS)
            si(ex(SG + 15) < v.ZD, P(ZD=v.ZD - 32))
            v.VH = num('rtex1')
            si(v.ZH, I('serie'), I('rtex1'))

        @paso
        def rtex1():
            def tablas():
                u('U', 2)
                v.SFL = v.U
                v.I = 0
                for dst, d, ts in (
                        ('ZFSH', 1, (6, 7)), ('ZDSH', 4, (8, 9, 10)),
                        ('ZDTH', 16, (11, 12, 13)), ('ZWH', 64, (14, 15)),
                        ('ZHT', 256, (14, 15)), ('ZXH', 1024, (14, 15)),
                        ('ZYH', 4096, (14, 15)), ('ZSH', 16384, (1,))):
                    elige_tabla(dst, v.SFL // d % (2 if len(ts) == 1 else 4), ts)
            si(v.ZH, tablas)
            lee_at_ref_si()
            u('ZN', 4)
            junta_simbolos()
            v.ZNS = v.SNI
            v.ZSY = v.SEP

            def varios():
                reserva('ZSY', v.SNI)
                v.K = v.ZSY
                si(v.U, lambda: copia_simbolos('K'))
            si(ex(1) < v.SIC, varios)
            bits_de_id(v.ZNS)
            ir('rtex3')
            si(v.ZH, I('rtex2'))

        def lee_at_ref_si():
            pon(QX0=SG - 1, QY0=SG - 1, QX1=SG - 1, QY1=SG - 1)
            si(v.ZR, lee_at_ref)

        @paso
        def rtex2():
            """Tabla de los códigos de símbolo (7.4.3.1.7)"""
            v.BP = v.P * 8
            v.K = 0
            mientras(v.K < 35, lambda: (
                bits('HC', 4), escribe(v.K + self.HRC + H_CAB, v.HC),
                pon(K=v.K + 1)))
            v.HU = self.HRC + H_CAB
            escribe(self.HRC + H_ORD, self.HRC + H_CAB + 40)
            escribe(self.HRC + H_IDS, 1)
            arma(ex(self.HRC), 35, 1, v.HU)
            reserva('ZIDH', v.ZNS * 2 + H_CAB)
            escribe(v.ZIDH + H_ORD, v.ZIDH + H_CAB + v.ZNS)
            escribe(v.ZIDH + H_IDS, 1)
            pon(J=0, V=0)
            pide_h(ex(self.HRC), 'rtexl')

        @paso
        def rtexl():
            """IV longitud o repetición; J símbolos hechos, V la última"""
            pon(U=1, W=v.IV)
            si(igual(v.IV, 32), lambda: (bits('U', 2), pon(U=v.U + 3, W=v.V)))
            si(igual(v.IV, 33), lambda: (bits('U', 3), pon(U=v.U + 3, W=0)))
            si(igual(v.IV, 34), lambda: (bits('U', 7), pon(U=v.U + 11, W=0)))
            v.V = v.W
            mientras(v.U * (v.J < v.ZNS), lambda: (
                escribe(v.J + v.ZIDH + H_CAB, v.W), pon(J=v.J + 1, U=v.U - 1)))
            si(v.J < v.ZNS, lambda: pide_h(ex(self.HRC), 'rtexl'), I('rtexm'))

        @paso
        def rtexm():
            v.HU = v.ZIDH + H_CAB
            arma(v.ZIDH, v.ZNS, 1, v.HU)
            alinea()
            ir('rtex4')

        @paso
        def rtex3():
            aritmetica_en_p()
            ir('rtex4')

        @paso
        def rtex4():
            olvida_enteros()
            olvida((self.CGR, 1 << 13))
            mapa('RD', v.RGW, v.RGH, v.ZDP)
            v.SD = v.RD
            pon(ZA=v.RD, ZW=v.RGW, ZHH=v.RGH, VX=num('rtex5'))
            ir('tex')

        @paso
        def rtex5():
            v.RD = v.SD
            ir('region')

        # --- diccionario de símbolos (6.5, 7.4.2) ---
        @paso
        def dic():
            u('SFL', 2)
            pon(ZH=v.SFL % 2, SAG=v.SFL // 2 % 2, GT=v.SFL // 1024 % 4,
                RT=v.SFL // 4096 % 2, ZF=1, VH=num('dic0'))
            si(v.ZH, I('serie'), I('dic0'))

        @paso
        def dic0():
            si(v.ZH, P(GT=0))
            si(1 - v.ZH, lee_at)
            v.ZR = v.SAG
            lee_at_ref_si()
            u('SNE', 4)
            u('SNN', 4)

            def tablas():
                v.I = 0
                for dst, d, ts, m in (
                        ('SDH', 4, (4, 5), 4), ('SDW', 16, (2, 3), 4),
                        ('SDB', 64, (1,), 2), ('SDA', 128, (1,), 2)):
                    elige_tabla(dst, v.SFL // d % m, ts)
                for dst, b in (('ZFSH', 6), ('ZDSH', 8), ('ZDTH', 11), ('ZWH', 15),
                               ('ZHT', 15), ('ZXH', 15), ('ZYH', 15), ('ZSH', 1)):
                    setattr(v, dst, serie_n(b))
            si(v.ZH, tablas)
            junta_simbolos()
            ir('dica0')

        @paso
        def dica0():
            v.SEN = v.SNI + v.SNN
            reserva('SEP', v.SEN)
            v.K = v.SEP
            si(v.U, lambda: copia_simbolos('K'))
            bits_de_id(v.SEN)
            si(v.ZH * igual(v.ZCL, 0), P(ZCL=1))
            olvida_enteros()
            # contextos que deja el último diccionario referido
            olvida((self.CGB, TAM_GB), (self.CGR, 1 << 13))

            def hereda():
                v.U = lee(v.SRT + 4)

                def copia():
                    for z, n in ((self.CGB, TAM_GB), (self.CGR, 1 << 13)):
                        bucle('K', n, lambda z=z: (
                            escribe(v.K + z, lee(v.U)), pon(U=v.U + 1)))
                si(v.U, copia)
            si(v.SFL // 256 % 2 * (0 < v.SIC), hereda)
            v.BP = v.P * 8
            aritmetica_en_p()
            pon(SHC=SG, SD=0, GP=0, GM=0, GK=0, RP=0)
            # el texto de un símbolo hecho de otros (6.5.8.2)
            pon(ZT=1, ZLS=0, ZSY=v.SEP, ZDP=0, ZOP=0, ZTR=0, ZC=1, ZD=SG)
            ir('dich')

        @paso
        def dich():
            si(v.SD < v.SNN, lambda: pide('SDH', DH, 'dic1'), I('dicx'))

        @paso
        def dic1():
            pon(SHC=v.SHC + v.IV - SG, SSW=SG, STW=0, SHF=v.SD)
            ir('dicw')
            si((v.SHC < SG) + (ex(SG + (1 << 18)) < v.SHC), error)

        @paso
        def dicw():
            pide('SDW', DW, 'dic2')

        @paso
        def dic2():
            v.X = v.ZH * (1 - v.SAG)

            def otro():
                v.SSW = v.SSW + v.IV - SG
                si((v.SSW < SG) + (ex(SG + (1 << 18)) < v.SSW)
                   + (v.SNN <= v.SD), error, con_ancho)
            si(v.OOB, lambda: si(v.X, I('dicc'), I('dich')), otro)

        def con_ancho():
            v.STW = v.STW + v.SSW - SG
            si(v.X, lambda: (apunta(0), pon(SD=v.SD + 1), ir('dicw')), lambda: si(
                v.SAG, lambda: pide('SDA', AI, 'dica'), generica))

        def apunta(a):
            escribe(v.SEP + v.SNI + v.SD, (v.SSW - SG) * PSW + a + (v.SHC - SG) * PSH)

        def generica():
            mapa('SCA', v.SSW - SG, v.SHC - SG)
            pon(GW=v.SSW - SG, GH=v.SHC - SG, GD=v.SCA, VG=num('dicb'))
            ir('gen')

        @paso
        def dicb():
            apunta(v.SCA)
            v.SD = v.SD + 1
            ir('dicw')

        @paso
        def dica():
            """Refinamiento de un símbolo, o texto con varios"""
            v.ZNS = v.SNI + v.SD
            v.ZN = v.IV - SG
            mapa('SCA', v.SSW - SG, v.SHC - SG)
            pon(ZA=v.SCA, ZW=v.SSW - SG, ZHH=v.SHC - SG, VX=num('dicb'))
            si(igual(v.IV, SG + 1), lambda: pide_id('dica1'), I('tex'))

        @paso
        def dica1():
            v.ZID = v.IV
            si(v.ZNS <= v.ZID, error)
            pide('ZXH', RDX, 'dica2')

        @paso
        def dica2():
            v.FX = v.IV
            pide('ZYH', RDY, 'dica3')

        @paso
        def dica3():
            v.FY = v.IV
            si(v.ZH, lambda: pide_h(v.ZSH, 'dica4'), I('dica5'))

        @paso
        def dica4():
            huffman_aritmetico()
            ir('dica5')

        @paso
        def dica5():
            v.T = lee(v.ZID + v.SEP)
            simbolo(('FA', 'FW', 'FH'))
            pon(RW=v.ZW, RH=v.ZHH, RD=v.SCA, VT=num('dica6'))
            ir('ref')

        @paso
        def dica6():
            si(v.ZH, lambda: (pon(BP=(v.ZRB + v.ZRZ) * 8), pasado()))
            ir('dicb')

        @paso
        def dicc():
            """Tira con todos los símbolos de una altura (6.5.9)"""
            pide_h(v.SDB, 'dicc1')

        @paso
        def dicc1():
            v.SBZ = v.IV - SG
            alinea()
            pon(SCB=v.BP // 8, SBW=(v.STW + 7) // 8, W=(v.STW + 31) // 32,
                GW=v.STW, GH=v.SHC - SG)
            si(v.TOP < v.MON + v.W * v.GH, error, tira)

        def tira():
            v.TOP = v.TOP - v.W * v.GH
            pon(GD=v.TOP, SI=v.SHF, STW=0, VG=num('dicc2'), GM=1)
            si(v.SBZ, I('mmrt'), lambda: (cruda(), ir('dicc2')))

        def cruda():
            v.SBZ = v.SBW * v.GH
            si(v.MFI + 8 < v.SCB + v.SBZ, error)
            v.K = v.GD
            v.U = v.SCB
            v.X = v.GW % 32
            si(v.X, P(X=pot(32 - v.X)), P(X=1))

            def fila_t():
                bucle('J', v.W, lambda: (
                    # celda de cuatro octetos; los que no hay son ceros
                    pon(V=0),
                    bucle('N', ex(4), lambda: (
                        pon(V=v.V * 256),
                        si(v.J * 4 + v.N < v.SBW, lambda: (
                            pon(V=v.V + lee(v.U), U=v.U + 1))))),
                    si(igual(v.J + 1, v.W), P(V=v.V - v.V % v.X)),
                    escribe(v.K, v.V), pon(K=v.K + 1)))
            si(1 - v.ERR, lambda: bucle('Y', v.GH, fila_t))

        @paso
        def dicc2():
            """Un símbolo de la tira por vuelta"""
            def uno():
                v.T = lee(v.SEP + v.SNI + v.SI)
                simbolo(('SCA', 'DW', 'DH'))
                mapa('DA', v.DW, v.DH)
                escribe(v.SEP + v.SNI + v.SI, v.DW * PSW + v.DA + v.DH * PSH)
                pon(OA=v.GD, OW=v.GW, OH=v.GH, OX=SG - v.STW, OY=SG, OP=4,
                    STW=v.STW + v.DW, SI=v.SI + 1, VC=num('dicc2'))
                ir('comp')

            def fin():
                pon(BP=(v.SCB + v.SBZ) * 8, TOP=self.MONFIN)
                pasado()
                ir('dich')
            si(v.SI < v.SD, uno, fin)

        @paso
        def dicx():
            """Qué símbolos salen del diccionario (6.5.10)"""
            pon(SEI=0, SEF=0, SEN2=0, SEZ=0, SER=v.MON)
            reserva('X', v.SNE)
            ir('dicx1')

        @paso
        def dicx1():
            si(v.SEI < v.SEN, lambda: (
                pon(VR=num('dicx2')),
                si(v.ZH, lambda: (pon(HT=serie_n(1)), ir('huf')),
                   lambda: (pon(IA=self.CIN + EX * 512), ir('ent')))), I('dicf'))

        @paso
        def dicx2():
            v.N = v.IV - SG
            ir('dicx1')
            si(v.N, P(SEZ=0), P(SEZ=v.SEZ + 1))
            si((v.SEN < v.SEI + v.N) + (ex(4) < v.SEZ)
               + v.SEF * (v.SNE < v.SEN2 + v.N), error, exporta)

        def exporta():
            si(v.SEF, lambda: mientras(v.N, lambda: (
                escribe(v.SER + v.SEN2, lee(v.SEP + v.SEI)),
                pon(SEI=v.SEI + 1, SEN2=v.SEN2 + 1, N=v.N - 1))),
               P(SEI=v.SEI + v.N))
            v.SEF = 1 - v.SEF

        @paso
        def dicf():
            v.U = 0

            def retiene():
                reserva('V', TAM_GB + (1 << 13))

                def copia():
                    v.U = v.V
                    for z, n in ((self.CGB, TAM_GB), (self.CGR, 1 << 13)):
                        bucle('K', n, lambda z=z: (
                            escribe(v.U, lee(v.K + z)), pon(U=v.U + 1)))
                    v.U = v.V
                si(v.U, copia)
            si(v.SFL // 512 % 2, retiene)
            v.V = v.U
            guarda(0, v.SER, v.SEN2, v.V)
            ir('sig')
        return pasos
