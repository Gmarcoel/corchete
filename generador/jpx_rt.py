"""JPEG 2000 (ISO/IEC 15444-1) en Brainfuck estándar, para las imágenes de un PDF.

Lee las cajas JP2 o el flujo suelto, los paquetes de cada tesela en cualquiera
de las cinco progresiones y sus bloques (EBCOT con MQ o bits crudos), deshace la
ondícula 5/3 o 9/7 y la mezcla de componentes, y va dando la imagen por ventanas,
ocho bits por muestra.  Si se va a ver pequeña no decodifica las resoluciones
que sobran.

Un coeficiente se guarda desde el principio donde le toca entre los de su
resolución final, así que la ondícula trabaja en el sitio, con pasos de 2**k.
Todo es sin signo: los coeficientes llevan el sesgo BG y los campos de color SC.

Sin hacer: cabeceras de paquete aparte (PPM y PPT), más de 12 bits con mezcla de
componentes exacta, y HTJ2K (parte 15).
"""
from puro import ex, igual
from jbig2_rt import _QE

BG = 1 << 44                # sesgo de los coeficientes
TOPE = 1 << 32              # y su módulo mayor, para que la ondícula no lo agote
SC = 32768                  # y de los campos de 16 bits de un píxel
FR = 12                     # bits de fracción con la 9/7
TAM_VEN = 1 << 15
MAX_COMP = 40
MAX_PARTES = 1 << 14
MAX_BUF = 1 << 16           # octetos de un bloque
MAX_SEG = 128
MAX_POC = 64
TC, TQ = 40, 100            # registros de COD y QCD por componente
ROI = 39
TP = 32                     # registro de un distrito: capa, sitio y tres bandas
TB = 9                      # banda: ancho y alto en bloques, x0 y0 x1 y1, tablas
KG, KI = 80620, 53274       # K y 1/K de la 9/7, en 1/65536
ALZAS = ((0, 29066, -1), (1, 57862, -1), (0, 3472, 1), (1, 103949, 1))
# celda de un bloque: signo y módulo
SGN, MOD = 1 << 14, 1 << 16
# y una por cada cuatro muestras de una columna, con las de alrededor: 6 filas
# de 3, tres bits por fila, significativas; otras tantas, de ellas negativas; y
# de las cuatro, refinadas y ya vistas
NEG, REF, VIS = 1 << 18, 1 << 36, 1 << 40
P32 = 1 << 32

_ESC = """
 E ERR VR FI P F N Q T U I J K W H X Y
 MA MC MB MT MF MS MQ MN MD CX RV RN RW
 CS PLN PLC PLD ALF ALP
 NC SX0 SX1 SY0 SY1 STW STH STX STY NTX NT
 FAS M MIX MK FC FQ BC BQ BP CI CW SG
 NPT PRG LAY MCT PRM LAM MCM NPM NPB PBB
 RED MNL PAS IW IH IX0 IY0 IMG MON TOP HB HF A HP HL
 TS TX0 TX1 TY0 TY1 PT PFI RMX
 CO R NL NN KK XR YR CX0 CX1 CY0 CY1 RX0 RX1 RY0 RY1 PX PY GW GH D QA AX AY
 BN BI Z XO YO BX BY X0 X1 Y0 Y1 XC YC
 PI RS CS0 LE RE CE PG L C KP DEN MIN KEY QP
 HV HN HB1 NU CB CBN CBX CBY LB NP PA PM LIN
 TA TW TH TL LOW TV THR TI TOK
 OI OC OF NCS IND PRC FB PS IRR RM ESC GXL GXH GYL GYH ROIS MBP GQ EE GG
 NS SI SP SB SL ST BPL H3 H2 H1 TIP PAZ RAW CW2 YF KF V S CH CT TZ TM
 LV RV2 PC PL PR PE UU SS SW LO HI O OE K1 K2 G F0 F1 F2 F3 FS FT HM HX VM JX0 JX1 JY0 JY1
""".split()
ENTRADAS = ['JXCSP', 'JXALM']       # espacio de color del PDF; 1: solo la opacidad
CELDAS = ENTRADAS + ['JX' + n for n in _ESC]


class _V:
    """Acceso corto: v.X es la celda JXX"""
    def __init__(self, e):
        self.__dict__['e'] = e

    def __getattr__(self, n):
        return getattr(self.e, 'JX' + n)

    def __setattr__(self, n, x):
        self.e.pon('JX' + n, x)


def _ctx_cero(f, o):
    d, h, v = f & 7, f >> 3 & 3, f >> 5 & 3
    if o == 1:
        h, v = v, h
    if o == 3:
        s = h + v
        if d > 2:
            return 8
        if d == 2:
            return 7 if s else 6
        return (3 if s == 0 else 4 if s == 1 else 5) if d else min(s, 2)
    if h > 1:
        return 8
    if h == 1:
        return 7 if v else 6 if d else 5
    return v + 2 if v else min(d, 2)


def _ctx_signo(f):
    """f = H V Hn Vn, dos bits cada uno.  Contexto * 2 + cambio de signo"""
    h, v, hn, vn = f & 3, f >> 2 & 3, f >> 4 & 3, f >> 6 & 3
    a, b = (max(-1, min(1, x)) for x in (h - 2 * hn, v - 2 * vn))
    s = int(a < 0 or (a == 0 and b < 0))
    if s:
        a, b = -a, -b
    return (12 + b if a else 9 + b) * 2 + s


def _cruz(f):
    """De una ventana de 3 x 3: las de los lados, H, y arriba y abajo, V"""
    return (f >> 3 & 1) + (f >> 5 & 1), (f >> 1 & 1) + (f >> 7 & 1)


def _estado(k):
    """Estado k del MQ: valor probable, los dos siguientes, lo que se corre A
    si sale el improbable y, en lo alto, su intervalo"""
    q, m, l, s = _QE[k // 2]
    b = k % 2
    return (b + (m * 2 + b << 1) + (l * 2 + (b ^ s) << 8)
            + (16 - q.bit_length() << 15) + (q << 36))


class Jpx:
    """Se emite con el emisor `e`; los datos entran y salen por la ventana de
    `imagen_bf.Imagen`.

    `base` (`tam` celdas) solo hace falta mientras dura `jx_decodifica`; en
    `mon` (`tam_mon`) se juntan antes los datos y queda la imagen.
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
        self.CTX = zona(20)
        self.TZC = zona(3 * 512)        # contexto + 1, 0 si ya es significativa
        self.TRF = zona(512)            # contexto al refinar, 0 si no lo es
        self.TSA = zona(512)
        self.TSC = zona(256)
        self.BLO = zona(4100)
        self.FLG = zona(3400)
        self.BUF = zona(MAX_BUF + 16)
        self.SEG = zona(MAX_SEG * 3)
        self.ARB = zona(3 * 40)
        self.CMP = zona(MAX_COMP * 8)   # bits signo XR YR y su caja en la tesela
        self.COM = zona(MAX_COMP * TC)
        self.COT = zona(MAX_COMP * TC)
        self.QUM = zona(MAX_COMP * TQ)
        self.QUT = zona(MAX_COMP * TQ)
        self.PRO = zona(MAX_COMP * 2)   # componente con COC / QCC propio
        self.POM = zona(MAX_POC * 6)
        self.POT_ = zona(MAX_POC * 6)
        self.PAR = zona(MAX_PARTES * 3)
        self.RES = zona(MAX_COMP * 34 * 3)
        self.SEL = zona(8)
        self.INP = c
        self.POT = mon
        self.VEN = mon + 64
        self.PAL = self.VEN + TAM_VEN
        self.MON, self.MONFIN = self.PAL + 768, mon + tam_mon
        self.BASFIN = base + tam
        self.MAX_INP = min(self.BASFIN - self.INP, self.MONFIN - self.MON) - 64
        assert self.MAX_INP > 1_500_000, 'poca arena'

    # --- entrada y salida ---
    def jx_empieza(self):
        e = self.e
        e.pon('JXFI', 0)
        self._paleta(lambda: e.IMPAL, lambda: self.PAL)

    def _paleta(self, de, a):
        """La de /Indexed está en `base`: se guarda mientras se decodifica"""
        e = self.e

        def copia():
            e.pon('JXI', 0)
            e.mientras(e.JXI < 768, lambda: (
                e.escribe(e.JXI + a(), e.lee(e.JXI + de())),
                e.pon('JXI', e.JXI + 1)))
        e.si(igual(e.JXCSP, 4), copia)

    def jx_traga(self):
        """Añade a los datos la ventana (IMWPOS, IMWLEN), cuyos octetos llevan +1.
        IMPIDE si aún queda por leer"""
        e = self.e
        e.si(e.IMFFIN < e.IMFPOS + e.IMWLEN,
             lambda: e.pon('IMWLEN', e.IMFFIN - e.IMFPOS))
        e.pon('IMFPOS', e.IMFPOS + e.IMWLEN)
        e.pon('IMPIDE', (0 < e.IMWLEN) * (e.IMFPOS < e.IMFFIN))
        e.mientras(e.IMWLEN * (e.JXFI < self.MAX_INP), lambda: (
            e.escribe(e.JXFI + self.MON, e.lee(e.IMWPOS) - 1),
            e.pon('JXFI', e.JXFI + 1), e.pon('IMWPOS', e.IMWPOS + 1),
            e.pon('IMWLEN', e.IMWLEN - 1)))
        e.pon('IMWLEN', 0)

    def jx_encadena(self):
        """Lo mismo con lo que deja `Imagen` tras las etapas de antes"""
        e = self.e
        e.mientras((e.IMLP < e.IMLFIN) * (e.JXFI < self.MAX_INP), lambda: (
            e.escribe(e.JXFI + self.MON, e.lee(e.IMLP)),
            e.pon('JXFI', e.JXFI + 1), e.pon('IMLP', e.IMLP + 1)))

    def jx_sirve(self):
        """Muestras desde el octeto IMFPOS (0 el primero), con +1, en la
        ventana (IMWPOS, IMWLEN)"""
        e = self.e
        v = _V(e)
        e.pon('IMWPOS', self.VEN)
        e.pon('IMWLEN', 0)
        v.I = e.IMFPOS // v.NCS + self.IM0
        v.J = 0

        def pixel():
            v.T = e.lee(v.I)
            v.J = v.NCS

            def una():
                e.escribe(e.IMWLEN + self.VEN, v.T % 65536 + 1)
                e.pon('IMWLEN', e.IMWLEN + 1)
                v.J = v.J - 1
                e.si(v.J, lambda: setattr(v, 'T', v.T // 65536))
            e.mientras(v.J, una)
            v.I = v.I + 1
        # las ventanas llevan píxeles enteros
        e.mientras((e.IMWLEN < TAM_VEN - 8) * (e.IMFPOS + e.IMWLEN < e.IMFFIN),
                   pixel)

    @property
    def IM0(self):
        return self.MON

    # --- decodificación ---
    def jx_decodifica(self):
        """La imagen queda en MON, un píxel por celda.  Cambia IMW, IMH, IMCS,
        IMNC e IMBPC por los de lo decodificado"""
        e = self.e
        v = _V(e)
        self._tablas()
        v.P = 0
        e.mientras(v.P < v.FI + 32, lambda: (
            e.escribe(v.P + self.INP, e.lee(v.P + self.MON) * (v.P < v.FI)),
            e.pon('JXP', v.P + 1)))
        v.P = self.INP
        v.FI = v.FI + self.INP
        v.ERR = 0
        pasos = self._pasos()
        v.E = self._indice['cajas']

        # en fila y no en árbol: los bloques ya anidan casi todos los temporales
        def vuelta():
            for k, (_n, f) in enumerate(pasos):
                e.si(igual(v.ERR * 99 + v.E, k + 1), f)
        e.mientras(v.E * (1 - v.ERR), vuelta)
        self._paleta(lambda: self.PAL, lambda: e.IMPAL)
        for n in ('IMNET', 'IMDIR', 'IMFPOS'):
            e.pon(n, 0)
        e.pon('IMERR', v.ERR)
        e.pon('IMFFIN', e.IMW * e.IMH * v.NCS)

    def _tablas(self):
        e = self.e
        v = _V(e)

        def pon(a, x):
            e.escribe(a, x)
        for k in range(62):
            pon(self.POT + k, 1 << k)
        for k in range(94):
            pon(self.TQE + k, _estado(k))
        for f in range(512):
            h, w = _cruz(f)
            d = (f & 1) + (f >> 2 & 1) + (f >> 6 & 1) + (f >> 8 & 1)
            yo = f >> 4 & 1
            for k, o in enumerate((0, 1, 3)):
                pon(self.TZC + k * 512 + f,
                    0 if yo else _ctx_cero(d + h * 8 + w * 32, o) + 1)
            pon(self.TRF + f, 14 + (f != 16) if yo else 0)
            pon(self.TSA + f, h + w * 4)
        for f in range(256):
            pon(self.TSC + f, _ctx_signo(f))

    def _pasos(self):
        e = self.e
        v = _V(e)
        si, mientras, lee, escribe = e.si, e.mientras, e.lee, e.escribe
        pasos = []
        self._indice = {}

        def paso(f):
            pasos.append((f.__name__, f))
            self._indice[f.__name__] = len(pasos)
            return f

        def ir(nombre):
            v.E = self._indice[nombre]

        def pon(**k):
            for n, x in k.items():
                setattr(v, n, x)

        def P(**k):
            return lambda: pon(**k)

        def I(nombre):
            return lambda: ir(nombre)

        def error():
            v.ERR = 1

        def pot(x):
            return lee(x + self.POT)

        def techo(a, b):
            return (a + b - 1) // b

        def maximo(dst, a, b):
            setattr(v, dst, a)
            si(getattr(v, dst) < b, lambda: setattr(v, dst, b))

        def minimo(dst, a, b):
            setattr(v, dst, a)
            si(ex(b) < getattr(v, dst), lambda: setattr(v, dst, b))

        def rellena(donde, n, valor=0):
            v.Q = n
            v.T = donde
            mientras(v.Q, lambda: (escribe(v.T, valor), pon(T=v.T + 1, Q=v.Q - 1)))

        def cada(i, n, f):
            """for i in range(n)"""
            setattr(v, i, 0)
            mientras(getattr(v, i) < n, lambda: (
                f(), setattr(v, i, getattr(v, i) + 1)))

        def u(dst, n):
            x = lee(v.P)
            for k in range(1, n):
                x = x * 256 + lee(v.P + k)
            setattr(v, dst, x)
            v.P = v.P + n

        def mira(dst, n):
            x = lee(v.P)
            for k in range(1, n):
                x = x * 256 + lee(v.P + k)
            setattr(v, dst, x)

        # --- cajas ---
        @paso
        def cajas():
            pon(CS=0, PLN=0, PLC=0, ALF=0, ALP=0, K=1)
            mira('T', 2)
            si(igual(v.T, 0xFF4F), P(K=0, FAS=1), P(FAS=0))

            def caja():
                u('N', 4)
                u('T', 4)
                v.U = 8
                si(igual(v.N, 1), lambda: (u('N', 8), pon(U=16)))
                v.F = v.P + v.N - v.U
                si(igual(v.N, 0) + (v.FI < v.F), P(F=v.FI))
                si(v.F < v.P, P(F=v.FI))

                def es(nombre, f):
                    si(igual(v.T, int.from_bytes(nombre, 'big')), f)

                def color():
                    si(igual(lee(v.P), 1) * igual(v.CS, 0), lambda: (
                        pon(P=v.P + 3), u('CS', 4)))

                def paleta():
                    u('PLN', 2)
                    u('PLC', 1)
                    v.PLD = v.P + v.PLC

                def canales():
                    v.P = v.P + 2

                    def uno():
                        u('X', 2)
                        u('Y', 2)
                        v.P = v.P + 2
                        si(igual(v.Y, 1) + igual(v.Y, 2), P(ALF=v.X + 1))
                    mientras(v.P + 5 < v.F, uno)
                es(b'colr', color)
                es(b'pclr', paleta)
                es(b'cdef', canales)
                es(b'jp2c', P(K=0, FAS=1))
                es(b'jp2h', P(F=v.P))
                si(v.K, P(P=v.F))
            mientras(v.K * (v.P + 8 <= v.FI), caja)

            def busca():
                v.P = self.INP
                v.K = 1

                def otro():
                    mira('T', 4)
                    si(igual(v.T, 0xFF4FFF51), P(K=0, FAS=1), P(P=v.P + 1))
                mientras(v.K * (v.P < v.FI), otro)
            si(v.FAS, lambda: None, busca)
            si(v.FAS, lambda: None, error)
            pon(P=v.P + 2, FAS=0, NC=0, NPT=0, NPM=0, NPB=0, MNL=33, LAY=0,
                BC=self.COM, BQ=self.QUM, PBB=self.POM, PAS=0)
            rellena(self.PRO, MAX_COMP * 2)
            rellena(self.COM, MAX_COMP * (2 * TC + 2 * TQ))
            ir('marca')

        # --- segmentos de cabecera ---
        def comp():
            """CI = número de componente, de uno o dos octetos"""
            v.CW = 1 + (ex(256) < v.NC)
            si(igual(v.CW, 1), lambda: u('CI', 1), lambda: u('CI', 2))
            si(ex(MAX_COMP - 1) < v.CI, P(CI=MAX_COMP - 1))

        def cod_comp():
            """Los parámetros de P (SG: con tamaños de distrito) a CI"""
            v.T = v.CI * TC + v.BC
            for k in range(5):
                v.U = lee(v.P + k)
                if k in (1, 2):
                    v.U = v.U % 16 + 2
                if k == 3:
                    si(ex(63) < v.U, error)
                if k == 0:
                    si(ex(32) < v.U, error)
                    si(v.U < v.MNL, P(MNL=v.U))
                escribe(v.T + k, v.U)

            def uno():
                v.U = 255
                si(v.SG % 2, lambda: setattr(v, 'U', lee(v.P + 5 + v.J)))
                escribe(v.T + 5 + v.J, v.U)
            cada('J', 33, uno)

        def cuant_comp():
            """La cuantificación de P..F a CI"""
            v.T = v.CI * TQ + v.BQ
            v.U = lee(v.P)
            escribe(v.T, v.U % 32)
            escribe(v.T + 1, v.U // 32)
            v.Y = 1 + (0 < v.U % 32)
            v.X = v.P + 1
            pon(J=0)

            def uno():
                v.U = lee(v.X)
                si(igual(v.Y, 1), P(U=v.U // 8 * 2048),
                   lambda: setattr(v, 'U', v.U * 256 + lee(v.X + 1)))
                escribe(v.T + 2 + v.J, v.U)
                pon(J=v.J + 1, X=v.X + v.Y)
            mientras((v.X + v.Y <= v.F) * (v.J < 97), uno)

        def para_todos(k, f):
            def uno():
                si(lee(v.CI * 2 + (self.PRO + k)), lambda: None, f)
            cada('CI', v.NC, uno)

        def siz():
            v.P = v.P + 2
            for n in ('SX1', 'SY1', 'SX0', 'SY0', 'STW', 'STH', 'STX', 'STY'):
                u(n, 4)
            u('NC', 2)
            si((ex(MAX_COMP) < v.NC) + igual(v.NC, 0) + igual(v.STW, 0)
               + igual(v.STH, 0) + (v.SX1 <= v.SX0) + (v.SY1 <= v.SY0)
               + (v.SX0 < v.STX) + (v.SY0 < v.STY)
               + (v.STX + v.STW <= v.SX0) + (v.STY + v.STH <= v.SY0), error)

            def uno():
                u('U', 1)
                v.T = v.CI * 8 + self.CMP
                escribe(v.T, v.U % 128 + 1)
                si(ex(37) < v.U % 128, error)
                escribe(v.T + 1, v.U // 128)
                for k in (2, 3):
                    u('U', 1)
                    si(igual(v.U, 0), P(U=1, ERR=1))
                    escribe(v.T + k, v.U)
            si(1 - v.ERR, lambda: (
                cada('CI', v.NC, uno),
                pon(NTX=techo(v.SX1 - v.STX, v.STW)),
                pon(NT=techo(v.SY1 - v.STY, v.STH) * v.NTX),
                si(ex(65535) < v.NT, error)))

        def cod():
            u('SG', 1)
            u('PRG', 1)
            u('LAY', 2)
            u('MCT', 1)
            para_todos(0, cod_comp)

        def coc():
            comp()
            u('SG', 1)
            cod_comp()
            escribe(v.CI * 2 + self.PRO, 1)

        def qcd():
            para_todos(1, cuant_comp)

        def qcc():
            comp()
            cuant_comp()
            escribe(v.CI * 2 + (self.PRO + 1), 1)

        def rgn():
            comp()
            escribe(v.CI * TC + v.BC + ROI, lee(v.P + 1))

        def poc():
            """El primero de una tesela sustituye a los de la cabecera"""
            si(v.FAS * igual(v.PBB, self.POM), P(PBB=self.POT_, NPB=0))
            v.CW = 1 + (ex(256) < v.NC)

            def uno():
                v.T = v.NPB * 6 + v.PBB

                def campo(k, n):
                    u('U', n)
                    escribe(v.T + k, v.U)

                def compo(k):
                    si(igual(v.CW, 1), lambda: campo(k, 1), lambda: campo(k, 2))
                campo(0, 1)
                compo(1)
                campo(2, 2)
                campo(3, 1)
                compo(4)
                si(igual(v.U, 0), lambda: escribe(v.T + 4, 256))
                campo(5, 1)
                v.NPB = v.NPB + 1
            mientras((v.P + 5 + v.CW * 2 <= v.F) * (v.NPB < MAX_POC), uno)

        @paso
        def marca():
            """Un marcador de la cabecera principal (FAS 0) o de tesela (1)"""
            mira('MK', 2)
            v.P = v.P + 2

            def segmento():
                mira('N', 2)
                v.F = v.P + v.N
                v.P = v.P + 2
                for k, f in ((0x51, siz), (0x52, cod), (0x53, coc), (0x5C, qcd),
                             (0x5D, qcc), (0x5E, rgn), (0x5F, poc),
                             (0x60, error), (0x61, error)):
                    si(igual(v.MK, 0xFF00 + k), f)
                si(v.F < v.P, P(F=v.P))
                v.P = v.F

            def parte():
                """SOT: se apunta y se salta"""
                v.M = v.P - 2
                v.P = v.P + 2
                u('T', 2)
                u('N', 4)
                v.F = v.M + v.N
                si(igual(v.N, 0) + (v.FI < v.F), P(F=v.FI))
                si(v.F < v.P + 2, P(F=v.P + 2))

                def cabe():
                    v.U = v.NPT * 3 + self.PAR
                    escribe(v.U, v.T)
                    escribe(v.U + 1, v.P + 2)
                    escribe(v.U + 2, v.F)
                    v.NPT = v.NPT + 1
                si(v.NPT < MAX_PARTES, cabe)
                v.P = v.F

            def fin():
                si(v.FAS, lambda: pon(E=v.VR), I('imagen'))

            def cual():
                si(igual(v.MK, 0xFF90), lambda: si(v.FAS, fin, parte), segmento)
            si((v.MK < 0xFF00) + (v.FI <= v.P) + igual(v.MK, 0xFF93)
               + igual(v.MK, 0xFFD9), fin, cual)

        # --- la imagen entera ---
        def elige_color():
            """NCS componentes de salida y de cuál sale cada uno (SEL)"""
            cs, na = v.CSP, v.X
            si(ex(4) < v.ALF, P(ALF=0))
            si(v.NC < v.ALF, P(ALF=0))
            v.X = v.NC - (0 < v.ALF)            # sin la opacidad
            pon(NCS=1, IND=0)

            def deduce():
                si(ex(2) < na, P(NCS=3))
                si((ex(3) < na) * igual(v.ALF, 0) + igual(v.CS, 12), P(NCS=4))
                si(igual(v.CS, 16) + igual(v.CS, 18), P(NCS=3))
                si(igual(v.CS, 17), P(NCS=1))
                si(v.PLN, P(NCS=v.PLC))
                si(igual(v.NCS, 3), P(CSP=2), lambda: si(
                    igual(v.NCS, 4), P(CSP=3), P(CSP=1)))
            si(igual(cs, 0), deduce)
            si(igual(cs, 2), P(NCS=3))
            si(igual(cs, 3), P(NCS=4))
            # la paleta de la imagen, salvo que el PDF dé otra
            v.PLN = v.PLN * (cs < 4) * igual(v.PLC, v.NCS) * igual(na, 1)
            v.IND = ex(3) < cs
            si(v.PLN, lambda: None, lambda: si(
                na < v.NCS, P(NCS=1, CSP=1)))
            for k in range(4):
                escribe(self.SEL + k, k + (0 < v.ALF) * (v.ALF < k + 2))

            def opacidad():
                si(igual(v.ALF, 0), lambda: si(
                    v.NCS < v.NC, P(ALF=v.NCS + 1), P(ALF=1, ERR=1)))
                pon(NCS=1, CSP=1, PLN=0, IND=0)
                escribe(self.SEL, v.ALF - 1)
            si(v.ALM, opacidad)
            v.OF = v.NCS                        # componentes que decodificar
            si(v.PLN, P(OF=1))

        @paso
        def imagen():
            si(igual(v.NC, 0) + igual(v.NPT, 0) + igual(v.LAY, 0), error)
            pon(PRM=v.PRG, LAM=v.LAY, MCM=v.MCT, NPM=v.NPB, RED=0)
            elige_color()

            def medidas():
                v.PAS = pot(v.RED)
                for d, a, b in (('IX0', 'SX0', 'SX1'), ('IY0', 'SY0', 'SY1')):
                    setattr(v, d, techo(getattr(v, a), v.PAS))
                    setattr(v, 'IW' if d == 'IX0' else 'IH',
                            techo(getattr(v, b), v.PAS) - getattr(v, d))
                # lo mayor que puede medir una componente de una tesela
                minimo('X', v.STW // v.PAS + 1, v.IW + 1)
                minimo('Y', v.STH // v.PAS + 1, v.IH + 1)
                v.U = v.IW * v.IH
                v.T = v.X * v.Y

            # la mitad, mientras siga midiendo lo que ocupa en pantalla
            def prueba():
                v.K = 0
                medidas()

                def sobra():
                    v.K = 1 - ((v.IW < e.IMPXU * 2) + (v.IH < e.IMPXV * 2)
                               + igual(v.IW, 1) + igual(v.IH, 1) > 0)
                    # tiene que caber: imagen en MON, componente en lo que quede
                    v.HL = self.MONFIN - self.MON - 4096
                    v.HF = self.BASFIN - v.FI - 4096
                    si(v.HL < v.U + v.T, lambda: si(
                        (v.HL < v.U) + (v.HF < v.T), P(K=1)))
                si(v.RED < v.MNL, sobra)
                v.RED = v.RED + v.K
            v.K = 1
            si(1 - v.ERR, lambda: mientras(v.K, prueba))
            si(self.MONFIN - self.MON - 4096 < v.U, error)
            v.IMG = self.MON
            v.HL = self.MON + v.U

            def reparte():
                # A donde quepa; las tablas de la tesela, en el hueco mayor
                si(self.MONFIN - v.HL < v.T + 64, lambda: (
                    pon(A=v.FI + 64),
                    si(self.BASFIN < v.A + v.T + 64, error)), P(A=v.HL))
                v.HB = v.HL
                v.HF = self.MONFIN
                si(igual(v.A, v.HL), P(HB=v.HL + v.T))
                v.X = v.FI + 64
                si(igual(v.A, v.X), P(X=v.X + v.T))
                si(v.X < self.BASFIN, lambda: si(
                    v.HF - v.HB < self.BASFIN - v.X,
                    P(HB=v.X, HF=self.BASFIN)))
                rellena(v.IMG, v.U)
            si(v.ERR, lambda: None, reparte)
            e.pon('IMW', v.IW)
            e.pon('IMH', v.IH)
            e.pon('IMCS', v.CSP)
            e.pon('IMNC', v.NCS)
            e.pon('IMBPC', 8)
            v.TS = 0
            ir('tesela')

        # --- una tesela ---
        def busca_parte():
            """PT = siguiente trozo de la tesela TS desde PT, o NPT"""
            v.K = 1

            def mira_parte():
                si(v.PT < v.NPT, lambda: si(
                    igual(lee(v.PT * 3 + self.PAR), v.TS), P(K=0),
                    P(PT=v.PT + 1)), P(K=0))
            mientras(v.K, mira_parte)

        @paso
        def tesela():
            v.PT = 0

            def hay():
                busca_parte()
                si(v.PT < v.NPT, empieza, P(TS=v.TS + 1))

            def empieza():
                # COM y QUM van seguidas de sus copias COT y QUT
                cada('I', v.NC * TC, lambda: escribe(
                    v.I + self.COT, lee(v.I + self.COM)))
                cada('I', v.NC * TQ, lambda: escribe(
                    v.I + self.QUT, lee(v.I + self.QUM)))
                rellena(self.PRO, MAX_COMP * 2)
                pon(BC=self.COT, BQ=self.QUT, PRG=v.PRM, LAY=v.LAM, MCT=v.MCM,
                    NPB=v.NPM, PBB=self.POM, HP=v.HB, RMX=0,
                    VR=self._indice['estructura'])
                v.X = v.TS % v.NTX
                v.Y = v.TS // v.NTX
                maximo('TX0', v.X * v.STW + v.STX, v.SX0)
                maximo('TY0', v.Y * v.STH + v.STY, v.SY0)
                minimo('TX1', (v.X + 1) * v.STW + v.STX, v.SX1)
                minimo('TY1', (v.Y + 1) * v.STH + v.STY, v.SY1)
                ir('abre')
            si(v.TS < v.NT, hay, P(E=0))

        @paso
        def abre():
            """Cabecera del trozo PT, y vuelve a VR con los datos en P..PFI"""
            v.P = lee(v.PT * 3 + (self.PAR + 1))
            v.PFI = lee(v.PT * 3 + (self.PAR + 2))
            v.PT = v.PT + 1
            v.FAS = 1
            ir('marca')

        def reserva(dst, n):
            """dst = n celdas a cero"""
            v.U = n
            si(v.HF < v.HP + v.U + 16, lambda: (error(), pon(U=0)))
            setattr(v, dst, v.HP)
            v.HP = v.HP + v.U
            rellena(getattr(v, dst), v.U)

        def arbol(k):
            """Hueco para un árbol de X0 x Y0 hojas, y su sitio en QA + BI + k"""
            pon(X=v.GW, Y=v.GH, N=v.GW * v.GH, K=1)

            def nivel():
                si(v.X * v.Y < 2, P(K=0), lambda: (
                    pon(X=(v.X + 1) // 2, Y=(v.Y + 1) // 2),
                    pon(N=v.N + v.X * v.Y)))
            mientras(v.K, nivel)
            reserva('W', v.N)
            escribe(v.QA + v.BI + k, v.W)

        def lee_cod(**k):
            """Campos de COD de la componente CO"""
            for n, i in k.items():
                setattr(v, n, lee(v.CO * TC + (self.COT + i)))

        def distritos_res():
            """PX, PY de la resolución R"""
            v.PX = lee(v.CO * TC + v.R + (self.COT + 5))
            v.PY = v.PX // 16
            v.PX = v.PX % 16

        def caja_comp():
            for k, n in enumerate(('CX0', 'CX1', 'CY0', 'CY1')):
                setattr(v, n, lee(v.CO * 8 + (self.CMP + 4 + k)))

        @paso
        def estructura():
            """Distritos, bandas, bloques y árboles de cada componente"""
            # ¿se puede parar al pasar de la última resolución útil?
            v.M = igual(v.NPB, 0) * (igual(v.PRG, 1) + igual(v.PRG, 2)
                                     + igual(v.PRG, 0) * igual(v.LAY, 1))

            def componente():
                v.T = v.CO * 8 + self.CMP
                v.XR = lee(v.T + 2)
                v.YR = lee(v.T + 3)
                pon(CX0=techo(v.TX0, v.XR), CX1=techo(v.TX1, v.XR),
                    CY0=techo(v.TY0, v.YR), CY1=techo(v.TY1, v.YR))
                for k, n in enumerate(('CX0', 'CX1', 'CY0', 'CY1')):
                    escribe(v.T + 4 + k, getattr(v, n))
                lee_cod(NL=0, NN=1, KK=2)       # NN, KK: exponentes de bloque
                si(v.NL < v.RED, error)
                v.X = v.NL + 1
                si(v.RMX < v.X - v.RED, P(RMX=v.X - v.RED))
                si(v.M, P(X=v.X - v.RED))
                v.LIN = v.X
                v.R = 0
                mientras(v.R < v.LIN, lambda: (resolucion(), pon(R=v.R + 1)))
                # las demás, vacías
                mientras(v.R < 34, lambda: (
                    escribe((v.CO * 34 + v.R) * 3 + self.RES, 0),
                    pon(R=v.R + 1)))

            def resolucion():
                v.D = pot(v.NL - v.R)
                pon(RX0=techo(v.CX0, v.D), RX1=techo(v.CX1, v.D),
                    RY0=techo(v.CY0, v.D), RY1=techo(v.CY1, v.D))
                distritos_res()
                pon(BX=pot(v.PX), BY=pot(v.PY), AX=0, AY=0, X=0, Y=0)
                si(v.RX0 < v.RX1, lambda: (
                    pon(AX=v.RX0 // v.BX), pon(X=techo(v.RX1, v.BX) - v.AX)))
                si(v.RY0 < v.RY1, lambda: (
                    pon(AY=v.RY0 // v.BY), pon(Y=techo(v.RY1, v.BY) - v.AY)))
                pon(PA=v.X, PM=v.X * v.Y)
                reserva('QA', v.PM * TP)
                v.T = (v.CO * 34 + v.R) * 3 + self.RES
                escribe(v.T, v.PM)
                escribe(v.T + 1, v.QA)
                si((0 < v.R) * (igual(v.PX, 0) + igual(v.PY, 0)),
                   P(ERR=1, PX=1, PY=1))
                pon(BX=v.BX * v.D * v.XR, BY=v.BY * v.D * v.YR,
                    PX=v.PX - (0 < v.R), PY=v.PY - (0 < v.R))
                minimo('XC', v.NN, v.PX)
                minimo('YC', v.KK, v.PY)
                v.J = 0

                def distrito():
                    # PX, PY: exponentes ya en la banda; AX, AY el primero
                    pon(X0=v.J % v.PA + v.AX, Y0=v.J // v.PA + v.AY)
                    maximo('X', v.X0 * v.BX, v.TX0)
                    maximo('Y', v.Y0 * v.BY, v.TY0)
                    escribe(v.QA + 1, v.Y * P32 + v.X)
                    v.BN = 0 < v.R
                    pon(BI=2, X1=v.X0, Y1=v.Y0)

                    def otra():
                        banda()
                        pon(BN=v.BN + 1, BI=v.BI + TB)
                        si(igual(v.BN, 1) + igual(v.BN, 4), P(BI=99))
                    si(v.ERR, lambda: None, lambda: mientras(v.BI < 99, otra))
                    pon(J=v.J + 1, QA=v.QA + TP)
                mientras((v.J < v.PM) * (1 - v.ERR), distrito)

            def banda():
                v.Z = v.D * (1 + (0 < v.R))
                v.XO = v.Z // 2 * (v.BN % 2)
                v.YO = v.Z // 2 * (v.BN // 2)
                v.T = pot(v.PX)
                v.U = pot(v.PY)
                maximo('X0', (v.CX0 + v.Z - 1 - v.XO) // v.Z, v.X1 * v.T)
                minimo('RX1', (v.CX1 + v.Z - 1 - v.XO) // v.Z, (v.X1 + 1) * v.T)
                maximo('Y0', (v.CY0 + v.Z - 1 - v.YO) // v.Z, v.Y1 * v.U)
                minimo('RY1', (v.CY1 + v.Z - 1 - v.YO) // v.Z, (v.Y1 + 1) * v.U)

                def llena():
                    v.T = pot(v.XC)
                    v.U = pot(v.YC)
                    pon(GW=techo(v.RX1, v.T) - v.X0 // v.T,
                        GH=techo(v.RY1, v.U) - v.Y0 // v.U)
                    v.T = v.QA + v.BI
                    for k, n in enumerate(('GW', 'GH', 'X0', 'Y0', 'RX1', 'RY1')):
                        escribe(v.T + k, getattr(v, n))
                    reserva('W', v.GW * v.GH * 5)
                    escribe(v.QA + v.BI + 6, v.W)
                    arbol(7)
                    arbol(8)
                si((v.X0 < v.RX1) * (v.Y0 < v.RY1), llena)
            v.CO = 0
            mientras((v.CO < v.NC) * (1 - v.ERR), lambda: (
                componente(), pon(CO=v.CO + 1)))
            pon(PI=0)
            ir('progresion')

        # --- orden de los paquetes ---
        def res(k):
            return (v.C * 34 + v.R) * 3 + (self.RES + k)

        @paso
        def progresion():
            """Siguiente tramo de progresión (los de POC, o uno solo)"""
            def hay():
                pon(RS=0, CS0=0, LE=v.LAY, RE=33, CE=v.NC, PG=v.PRG)

                def de_poc():
                    v.T = v.PI * 6 + v.PBB
                    for k, n in enumerate(('RS', 'CS0', 'LE', 'RE', 'CE', 'PG')):
                        setattr(v, n, lee(v.T + k))
                    si(v.LAY < v.LE, P(LE=v.LAY))
                    si(v.NC < v.CE, P(CE=v.NC))
                    si(ex(33) < v.RE, P(RE=33))
                si(v.NPB, de_poc)
                si(ex(4) < v.PG, P(PG=0))
                si(v.M * (v.RMX < v.RE), P(RE=v.RMX))
                pon(PI=v.PI + 1, L=0, R=v.RS, C=v.CS0, KP=0)
                cada('I', v.NC * 34, lambda: escribe(v.I * 3 + (self.RES + 2), 0))
                si((v.RS < v.RE) * (v.CS0 < v.CE) * v.LE, I('siguiente'))
            si(v.PI < v.NPB + igual(v.NPB, 0), hay, lambda: (
                pon(OI=0), ir('componentes')))

        @paso
        def siguiente():
            """QP = distrito del paquete que toca, de C, R y capa L"""
            v.K = 1

            def capas():
                def distrito():
                    v.QP = v.KP * TP + lee(res(1))
                    v.KP = v.KP + 1
                    si(igual(lee(v.QP), v.L), P(K=0))

                def avanza():
                    pon(KP=0, C=v.C + 1)
                    si(v.C < v.CE, lambda: None, vuelta)

                def vuelta():
                    v.C = v.CS0

                    def por_res():
                        v.R = v.R + 1
                        si(v.R < v.RE, lambda: None, lambda: (
                            pon(R=v.RS, L=v.L + 1), si(v.LE <= v.L, P(K=2))))

                    def por_capa():
                        v.L = v.L + 1
                        si(v.L < v.LE, lambda: None, lambda: (
                            pon(L=0, R=v.R + 1), si(v.RE <= v.R, P(K=2))))
                    si(v.PG, por_capa, por_res)
                mientras(igual(v.K, 1), lambda: si(
                    v.KP < lee(res(0)), distrito, avanza))

            def por_sitio():
                """El primero, por su sitio en la rejilla, de los que quedan"""
                # KP: vuelta exterior, resolución o componente
                v.X = v.KP + v.RS
                v.Y = v.KP + v.CS0
                pon(I=v.CS0, W=v.CE, MIN=1 << 62)
                si(igual(v.PG, 4), P(I=v.Y, W=v.Y + 1))

                def comp_():
                    v.C = v.I
                    pon(R=v.RS, N=v.RE)
                    si(igual(v.PG, 2), P(R=v.X, N=v.X + 1))

                    def res_():
                        pon(J=lee(res(2)), U=lee(res(0)), DEN=1)

                        def acabado():
                            v.T = v.J * TP + lee(res(1))
                            si(v.LE <= lee(v.T), P(J=v.J + 1), P(DEN=0))
                        mientras(v.DEN * (v.J < v.U), acabado)
                        escribe(res(2), v.J)

                        def candidato():
                            v.KEY = lee(v.T + 1)
                            si(v.KEY < v.MIN, P(MIN=v.KEY, QP=v.T, AX=v.C, AY=v.R))
                        si(v.J < v.U, candidato)
                        v.R = v.R + 1
                    mientras(v.R < v.N, res_)
                    v.I = v.I + 1
                mientras(v.I < v.W, comp_)

                def nadie():
                    v.KP = v.KP + 1
                    si(igual(v.PG, 3) + igual(v.PG, 2) * (v.RE <= v.KP + v.RS)
                       + igual(v.PG, 4) * (v.CE <= v.KP + v.CS0), P(K=2))
                si(v.MIN < (1 << 62), P(C=v.AX, R=v.AY, L=lee(v.QP), K=0), nadie)
            si(v.PG < 2, capas, lambda: mientras(igual(v.K, 1), por_sitio))
            si(v.K, I('progresion'), I('paquete'))

        # --- un paquete ---
        def bit(dst):
            """Un bit de la cabecera, con el relleno de detrás de 0xFF"""
            def octeto():
                v.HN = 8 - igual(v.HV, 255)
                v.HV = lee(v.P)
                v.P = v.P + 1
                si(v.PFI < v.P, P(TOK=0, HV=0))
            si(igual(v.HN, 0), octeto)
            v.HN = v.HN - 1
            setattr(v, dst, v.HV // pot(v.HN) % 2)

        def bits(dst, n):
            v.N = n
            setattr(v, dst, 0)

            def uno():
                bit('T')
                setattr(v, dst, getattr(v, dst) * 2 + v.T)
                v.N = v.N - 1
            mientras(v.N, uno)

        def baja(k):
            """Hoja CBX, CBY del árbol: TV = valor * 2 + sabido, hasta THR"""
            pon(TA=lee(v.QP + v.BI + k), X=v.CBX, Y=v.CBY, TW=v.GW, TH=v.GH,
                TL=0, K=1)

            def sube():
                escribe(v.TL + self.ARB, v.TA + v.Y * v.TW + v.X)
                v.TL = v.TL + 1
                si(v.TW * v.TH < 2, P(K=0), lambda: (
                    pon(TA=v.TA + v.TW * v.TH, X=v.X // 2, Y=v.Y // 2),
                    pon(TW=(v.TW + 1) // 2, TH=(v.TH + 1) // 2)))
            mientras(v.K, sube)
            v.LOW = 0

            def nodo():
                v.TL = v.TL - 1
                v.TI = lee(v.TL + self.ARB)
                v.TV = lee(v.TI)
                si(v.TV < v.LOW, P(TV=v.LOW))
                v.K = (1 - v.TV % 2) * (v.TV // 2 < v.THR)

                def mas():
                    bit('T')
                    si(v.T, P(TV=v.TV + 1, K=0), lambda: (
                        pon(TV=v.TV + 2), pon(K=v.TOK * (v.TV // 2 < v.THR))))
                mientras(v.K, mas)
                escribe(v.TI, v.TV)
                v.LOW = v.TV // 2 * 2
            mientras(v.TL, nodo)

        def queda(dst, i):
            """dst = pasadas que faltan en el segmento de la pasada i"""
            setattr(v, dst, 1000)

            def desvio():
                si(i < 10, lambda: setattr(v, dst, 10 - i), lambda: (
                    setattr(v, dst, 2 - (i - 10) % 3),
                    si(igual(getattr(v, dst), 0), lambda: setattr(v, dst, 1))))
            si(v.ST % 2, desvio)
            si(v.ST // 4 % 2, lambda: setattr(v, dst, 1))

        @paso
        def paquete():
            def cambia():
                busca_parte()
                si(v.PT < v.NPT, lambda: (
                    pon(VR=self._indice['paquete']), ir('abre')),
                    lambda: (pon(OI=0), ir('componentes')))
            si(v.P < v.PFI, cuerpo, cambia)

        def cuerpo():
            escribe(v.QP, v.L + 1)
            mira('T', 2)
            si(igual(v.T, 0xFF91), P(P=v.P + 6))
            pon(HN=0, HV=0, TOK=1, NU=v.HP, BI=99)
            v.CO = v.C
            v.ST = lee(v.CO * TC + (self.COT + 3))
            bit('T')
            si(v.T, P(BI=2))

            def banda():
                pon(GW=lee(v.QP + v.BI), GH=lee(v.QP + v.BI + 1),
                    CB=lee(v.QP + v.BI + 6), CBY=0)

                def fila():
                    v.CBX = 0
                    mientras((v.CBX < v.GW) * v.TOK, lambda: (
                        bloque(), pon(CBX=v.CBX + 1, CB=v.CB + 5)))
                    v.CBY = v.CBY + 1
                mientras((v.CBY < v.GH) * v.TOK, fila)
                v.BI = v.BI + TB
                si(ex(2 + 2 * TB) < v.BI, P(BI=99))

            def bloque():
                pon(NP=lee(v.CB), CBN=0)

                def nuevo():
                    v.THR = v.L + 1
                    baja(7)

                    def entra():
                        v.THR = 80
                        baja(8)
                        escribe(v.CB + 1, v.TV // 2 + 1)
                        escribe(v.CB + 2, 3)
                        v.CBN = 1
                    si(v.TV % 2, entra)
                si(lee(v.CB + 1), lambda: bit('CBN'), nuevo)
                si(v.CBN * v.TOK, aporta)

            def aporta():
                """Cuántas pasadas (CBN) y el largo de cada segmento"""
                bit('T')

                def dos():
                    v.CBN = 2
                    bit('T')
                    si(v.T, tres)

                def tres():
                    bits('X', 2)
                    v.CBN = v.X + 3
                    si(igual(v.X, 3), seis)

                def seis():
                    bits('X', 5)
                    v.CBN = v.X + 6
                    si(igual(v.X, 31), lambda: (
                        bits('X', 7), pon(CBN=v.X + 37)))
                si(v.T, dos)
                pon(LB=lee(v.CB + 2), T=1)
                mientras(v.T * v.TOK, lambda: (bit('T'), pon(LB=v.LB + v.T)))
                escribe(v.CB + 2, v.LB)

                def segmento():
                    queda('PM', v.NP)
                    si(v.CBN < v.PM, P(PM=v.CBN))
                    pon(K=v.LB, X=v.PM)
                    mientras(ex(1) < v.X, lambda: pon(X=v.X // 2, K=v.K + 1))
                    si(ex(40) < v.K, P(K=40, TOK=0))
                    bits('LIN', v.K)
                    # nudo: dónde, largo, pasadas y el siguiente
                    si(v.HF < v.HP + 16, P(TOK=0), nudo)
                    pon(NP=v.NP + v.PM, CBN=v.CBN - v.PM)

                def nudo():
                    si(lee(v.CB + 3), lambda: escribe(lee(v.CB + 4) + 3, v.HP),
                       lambda: escribe(v.CB + 3, v.HP))
                    escribe(v.CB + 4, v.HP)
                    escribe(v.HP + 1, v.LIN)
                    escribe(v.HP + 2, v.PM)
                    escribe(v.HP + 3, 0)
                    v.HP = v.HP + 4
                mientras(v.CBN * v.TOK, segmento)
                escribe(v.CB, v.NP)
            mientras((v.BI < 99) * v.TOK, banda)
            si(igual(v.HV, 255), P(P=v.P + 1))
            mira('T', 2)
            si(igual(v.T, 0xFF92), P(P=v.P + 2))

            def coloca():
                escribe(v.NU, v.P)
                v.T = lee(v.NU + 1)
                v.P = v.P + v.T
                si(v.PFI < v.P, lambda: (
                    escribe(v.NU + 1, v.T + v.PFI - v.P), pon(P=v.PFI)))
                v.NU = v.NU + 4
            si(v.PFI < v.P, P(P=v.PFI))
            mientras(v.NU < v.HP, coloca)
            # una cabecera rota deja inservible lo que sigue
            si(v.TOK, I('siguiente'), lambda: (pon(OI=0), ir('componentes')))

        # --- coeficientes de una componente ---
        def bytein():
            pon(X=255, Y=255)
            si(v.MB < v.MF, lambda: setattr(v, 'X', lee(v.MB)))
            si(v.MB + 1 < v.MF, lambda: setattr(v, 'Y', lee(v.MB + 1)))
            si(igual(v.X, 255), lambda: si(
                ex(0x8F) < v.Y, P(MC=v.MC + 0xFF00, MT=8),
                P(MB=v.MB + 1, MC=v.MC + v.Y * 512, MT=7)),
               P(MB=v.MB + 1, MC=v.MC + v.Y * 256, MT=8))

        def mq(dst):
            """dst = bit con el contexto CX (o crudo, si RAW)"""
            v.CX = v.CX + self.CTX
            v.MS = lee(v.CX)
            v.MQ = v.MS // (1 << 20)
            v.MA = v.MA - v.MQ
            v.MD = v.MS % 2

            def dobla():
                si(igual(v.MT, 0), bytein)
                pon(MA=v.MA * 2, MC=v.MC * 2, MT=v.MT - 1)

            def improbable():
                pon(MN=v.MS // 256 % 128, MD=1 - v.MD)

            def lps():
                si(v.MA < v.MQ, P(MN=v.MS // 2 % 128), improbable)
                escribe(v.CX, lee(v.MN + self.TQE))
                v.MA = v.MQ
                v.MN = v.MS // 32768 % 16

                def de_golpe():
                    v.MT = v.MT - v.MN
                    v.MN = pot(v.MN)
                    pon(MA=v.MA * v.MN, MC=v.MC * v.MN)
                si(v.MT < v.MN,
                   lambda: mientras(v.MA < 0x80000000, dobla), de_golpe)

            def mps():
                v.MC = v.MC - v.MQ

                def cambia():
                    si(v.MA < v.MQ, improbable, P(MN=v.MS // 2 % 128))
                    escribe(v.CX, lee(v.MN + self.TQE))
                    mientras(v.MA < 0x80000000, dobla)
                si(v.MA < 0x80000000, cambia)
            si(v.MC < v.MQ, lps, mps)
            if dst != 'MD':
                setattr(v, dst, v.MD)

        def crudo(dst):
            def octeto():
                v.RN = 8 - igual(v.RV, 255)
                v.RV = 255
                si(v.MB < v.MF, lambda: setattr(v, 'RV', lee(v.MB)))
                v.MB = v.MB + 1
            si(igual(v.RN, 0), octeto)
            v.RN = v.RN - 1
            setattr(v, dst, v.RV // pot(v.RN) % 2)

        def deci(dst, con_crudo):
            if con_crudo:
                si(v.RAW, lambda: crudo(dst), lambda: mq(dst))
            else:
                mq(dst)

        def suma(donde, x):
            v.T = donde
            escribe(v.T, lee(v.T) + x)

        def nace(i, con_crudo=False):
            """Signo de la fila i de la columna, que pasa a significativa.  Con
            i None es la K de una columna a cero"""
            def con_contexto():
                v.X = lee(lee(v.V // (NEG << 3 * i) % 512 + self.TSA) * 16
                          + lee(v.V // (1 << 3 * i) % 512 + self.TSA) + self.TSC)
                v.S = v.X % 2
                v.CX = v.X // 2
                mq('MD')
                v.S = v.S + v.MD
                si(igual(v.S, 2), P(S=0))
            if i is None:
                v.CX = 9
                mq('S')
                escribe(v.K * v.W + v.PE, v.H3 + v.S * SGN)
            else:
                if con_crudo:
                    si(v.RAW, lambda: crudo('S'), con_contexto)
                else:
                    con_contexto()
                escribe(v.W * i + v.PE if i else v.PE, v.H3 + v.S * SGN)
            v.S = v.S * NEG + 1

            def arriba():
                # con contexto vertical causal la franja no afecta a la de arriba
                si(v.CT, lambda: None, lambda: (
                    suma(v.PC - v.CW2, v.S * (1 << 16)),
                    suma(v.PC - v.CW2 - 1, v.S * (1 << 17)),
                    suma(v.PC - v.CW2 + 1, v.S * (1 << 15))))

            def abajo():
                suma(v.PC + v.CW2, v.S * 2)
                suma(v.PC + v.CW2 - 1, v.S * 4)
                suma(v.PC + v.CW2 + 1, v.S)
            if i is None:
                si(igual(v.K, 0), arriba)
                si(igual(v.K, 3), abajo)
                v.S = v.S * pot(v.K * 3)
            elif i == 0:
                arriba()
            elif i == 3:
                abajo()
            m = 1 << 3 * (i or 0)
            v.V = v.V + v.S * (16 * m)
            suma(v.PC - 1, v.S * (32 * m))
            suma(v.PC + 1, v.S * (8 * m))

        def reinicia():
            for k in range(19):
                escribe(self.CTX + k, _estado({0: 8, 17: 6, 18: 92}.get(k, 0)))

        def por_franjas(columna):
            """Cada columna de cuatro: V su celda, en PC, y PE su primer módulo"""
            pon(YF=v.H, PC=v.CW2 + self.FLG + 1, PE=self.BLO)

            def franja():
                v.KF = v.YF
                si(ex(4) < v.KF, P(KF=4))
                v.YF = v.YF - v.KF
                v.LIN = v.PC + v.W
                mientras(v.PC < v.LIN, lambda: (
                    pon(V=lee(v.PC)), columna(),
                    pon(PC=v.PC + 1, PE=v.PE + 1)))
                pon(PC=v.PC + 2, PE=v.W * 3 + v.PE)
            mientras(v.YF, franja)

        def filas(muestra, i=0):
            muestra(i)
            if i < 3:
                si(ex(i + 1) < v.KF, lambda: filas(muestra, i + 1))

        def ventana(i):
            return v.V // (1 << 3 * i) % 512 if i else v.V % 512

        def significancia():
            def muestra(i):
                v.CX = lee(ventana(i) + v.TZ)

                def toca():
                    v.CX = v.CX - 1
                    deci('MD', True)
                    si(v.MD, lambda: nace(i, True))
                    v.V = v.V + (VIS << i)
                si(ex(1) < v.CX, toca)
            por_franjas(lambda: si(v.V % NEG, lambda: (
                filas(muestra), escribe(v.PC, v.V))))

        def refina():
            v.H2 = v.H1 * 2

            def muestra(i):
                v.CX = lee(ventana(i) + self.TRF)

                def toca():
                    si(v.V // (REF << i) % 2, P(CX=16), P(V=v.V + (REF << i)))
                    deci('MD', True)
                    v.T = v.W * i + v.PE if i else v.PE
                    escribe(v.T, lee(v.T) + v.MD * v.H2 - v.H1)
                si(v.CX, lambda: si(
                    v.V // (VIS << i) % 2, lambda: None, toca))
            por_franjas(lambda: si(v.V % NEG, lambda: (
                filas(muestra), escribe(v.PC, v.V))))

        def limpieza():
            def muestra(i):
                v.CX = lee(ventana(i) + v.TZ)

                def toca():
                    v.CX = v.CX - 1
                    mq('MD')
                    si(v.MD, lambda: nace(i))
                si(v.CX, lambda: si(
                    v.V // (VIS << i) % 2, lambda: None, toca))

            def resto():
                filas(muestra)
                escribe(v.PC, v.V % VIS)

            def juntos():
                """Cuatro ceros sin vecinas van juntos"""
                v.CX = 17
                mq('MD')

                def alguna():
                    v.CX = 18
                    mq('K')
                    v.CX = 18
                    mq('MD')
                    v.K = v.K * 2 + v.MD
                    nace(None)
                    # las de antes, como si ya estuvieran vistas
                    v.V = v.V + (pot(v.K) - 1) * VIS
                v.K = 4
                si(v.MD, alguna)

            def columna():
                v.K = 0
                si(igual(v.KF, 4) * igual(v.V, 0), juntos)
                si(v.K < 4, resto)
            por_franjas(columna)
            pon(I=v.ST // 32 % 2 * 4)
            mientras(v.I, lambda: (pon(CX=18), mq('MD'), pon(I=v.I - 1)))

        def junta():
            """BUF y SEG del bloque CB: segmentos seguidos de sus trozos"""
            pon(NS=0, SB=self.BUF, NP=0, NU=lee(v.CB + 3), KEY=1)

            def trozo():
                def otro_seg():
                    v.SI = v.NS * 3 + self.SEG
                    escribe(v.SI, v.SB)
                    escribe(v.SI + 2, 0)
                    v.NS = v.NS + 1
                si(v.KEY, otro_seg)
                pon(X=lee(v.NU), N=lee(v.NU + 1), PM=lee(v.NU + 2))
                si(self.BUF + MAX_BUF < v.SB + v.N, P(N=0))
                mientras(v.N, lambda: (
                    escribe(v.SB, lee(v.X)),
                    pon(SB=v.SB + 1, X=v.X + 1, N=v.N - 1)))
                escribe(v.SI + 1, v.SB)
                escribe(v.SI + 2, lee(v.SI + 2) + v.PM)
                v.NP = v.NP + v.PM
                queda('X', v.NP - 1)
                v.KEY = igual(v.X, 1)
                v.NU = lee(v.NU + 3)
            mientras(v.NU * (v.NS < MAX_SEG), trozo)

        def ebcot():
            """El bloque W x H, desde el plano BPL (+1), en BLO"""
            v.CW2 = v.W + 2
            rellena(self.BLO, v.W * v.H)
            rellena(self.FLG, ((v.H + 3) // 4 + 2) * v.CW2)
            reinicia()
            pon(TIP=2, PAZ=0, SI=self.SEG, CT=v.ST // 8 % 2)

            def segmento():
                pon(MB=lee(v.SI), MF=lee(v.SI + 1), SP=lee(v.SI + 2))
                v.RAW = v.ST % 2 * (ex(9) < v.PAZ) * (v.TIP < 2)

                def arranca():
                    v.MC = 255
                    si(v.MB < v.MF, lambda: setattr(v, 'MC', lee(v.MB)))
                    v.MC = v.MC * 65536
                    bytein()
                    pon(MC=v.MC * 128, MT=v.MT - 7, MA=0x80000000)
                si(v.RAW, P(RN=0, RV=0), arranca)

                def pasada():
                    v.H1 = pot(v.BPL + 15)
                    v.H3 = v.H1 * 3
                    si(igual(v.TIP, 0), significancia, lambda: si(
                        igual(v.TIP, 1), refina, limpieza))
                    si(v.ST // 2 % 2, reinicia)
                    pon(SP=v.SP - 1, PAZ=v.PAZ + 1, TIP=v.TIP + 1)
                    si(igual(v.TIP, 3), P(TIP=0, BPL=v.BPL - 1))
                mientras(v.SP * (0 < v.BPL), pasada)
                pon(NS=v.NS - 1, SI=v.SI + 3)
            mientras(v.NS * (0 < v.BPL), segmento)

        def vuelca():
            """De BLO a su sitio en A: PC el primero, paso SS, filas SW"""
            v.I = self.BLO
            v.J = v.H

            def fila():
                pon(X=v.W, PE=v.PC)

                def una():
                    v.V = lee(v.I)

                    def hay():
                        v.T = v.V // MOD
                        si(v.ROIS, lambda: si(
                            pot(v.ROIS + 1) <= v.T, P(T=v.T // pot(v.ROIS))))
                        si(v.IRR, P(T=v.T * v.GQ // (1 << 24)), P(T=v.T // 2))
                        si(ex(TOPE) < v.T, P(T=TOPE))
                        si(v.V // SGN % 2, lambda: escribe(v.PE, BG - v.T),
                           lambda: escribe(v.PE, v.T + BG))
                    si(ex(MOD - 1) < v.V, hay)
                    pon(X=v.X - 1, PE=v.PE + v.SS, I=v.I + 1)
                mientras(v.X, una)
                pon(J=v.J - 1, PC=v.PC + v.SW)
            mientras(v.J, fila)

        def ganancias():
            """GXL... por eje: los filtros no se aplican donde solo mide 1"""
            v.T = pot(v.NL - v.R)
            for a, b, l, h in (('CX0', 'CX1', 'GXL', 'GXH'),
                               ('CY0', 'CY1', 'GYL', 'GYH')):
                pon(**{l: KG, h: KI})
                si(igual(techo(getattr(v, b), v.T)
                         - techo(getattr(v, a), v.T), 1),
                   P(**{l: 65536, h: 32768}))

        def paso_banda():
            """MBP planos de la banda BN y GQ, su paso en 1/2**24"""
            v.U = v.CO * TQ + self.QUT
            v.X = 0
            si(v.R, P(X=v.R * 3 + v.BN - 3))

            def derivado():
                v.T = lee(v.U + 2)
                v.X = v.T // 2048 + 1
                si(v.R, lambda: si(v.X < v.R, P(X=1), P(X=v.X + 1 - v.R)))
                v.T = v.T % 2048
                v.X = v.X - 1

            def propio():
                v.T = lee(v.U + v.X + 2)
                v.X = v.T // 2048
                v.T = v.T % 2048
            si(igual(lee(v.U), 1), derivado, propio)
            v.MBP = lee(v.U + 1) + v.X + v.ROIS
            v.GG = v.ESC
            si(v.R, lambda: (
                si(v.BN % 2, P(GG=v.GG * v.GXH // 65536),
                   P(GG=v.GG * v.GXL // 65536)),
                si(v.BN // 2, P(GG=v.GG * v.GYH // 65536),
                   P(GG=v.GG * v.GYL // 65536))))
            v.EE = v.PRC + 8 + (0 < v.BN) + igual(v.BN, 3)
            v.T = (v.T + 2048) * v.GG
            si(v.X <= v.EE, P(GQ=v.T * pot(v.EE - v.X)),
               P(GQ=v.T // pot(v.X - v.EE)))

        def bandas():
            """Todos los bloques de la componente CO hasta la resolución RM"""
            v.ESC = 65536
            v.R = v.RM + 1

            def resolucion():
                v.R = v.R - 1
                v.C = v.CO
                pon(VM=lee(res(0)), QP=lee(res(1)))
                v.D = pot(v.RM - v.R)
                distritos_res()
                pon(PX=v.PX - (0 < v.R), PY=v.PY - (0 < v.R))
                minimo('XC', v.NN, v.PX)
                minimo('YC', v.KK, v.PY)
                pon(XC=pot(v.XC), YC=pot(v.YC))
                ganancias()
                v.BN = 0 < v.R
                v.BI = 2

                def banda():
                    orienta()
                    paso_banda()
                    pon(DEN=v.VM, QA=v.QP)
                    mientras(v.DEN, lambda: (
                        distrito(), pon(DEN=v.DEN - 1, QA=v.QA + TP)))
                    pon(BN=v.BN + 1, BI=v.BI + TB)
                    si(igual(v.BN, 1) + igual(v.BN, 4), P(BI=99))
                mientras(v.BI < 99, banda)
                si(v.R, P(ESC=v.ESC * v.GXL // 65536 * v.GYL // 65536))

            def orienta():
                v.TZ = (igual(v.BN, 1) + igual(v.BN, 3) * 2) * 512 + self.TZC

            def distrito():
                v.T = v.QA + v.BI
                for k, n in enumerate(('GW', 'GH', 'X0', 'Y0', 'X1', 'Y1', 'CB')):
                    setattr(v, n, lee(v.T + k))
                pon(AY=v.Y0 // v.YC * v.YC, CBY=0)

                def fila():
                    pon(AX=v.X0 // v.XC * v.XC, CBX=0)
                    mientras(v.CBX < v.GW, lambda: (
                        si(lee(v.CB), bloque),
                        pon(CBX=v.CBX + 1, CB=v.CB + 5, AX=v.AX + v.XC)))
                    pon(CBY=v.CBY + 1, AY=v.AY + v.YC)
                mientras(v.CBY < v.GH, fila)

            def bloque():
                maximo('RX0', v.AX, v.X0)
                maximo('RY0', v.AY, v.Y0)
                minimo('RX1', v.AX + v.XC, v.X1)
                minimo('RY1', v.AY + v.YC, v.Y1)
                pon(W=v.RX1 - v.RX0, H=v.RY1 - v.RY0)
                # planos: MBP - 1 menos los que vienen a cero
                v.BPL = 0
                v.T = lee(v.CB + 1)
                si(v.T < v.MBP, P(BPL=v.MBP - v.T))
                si(ex(46) < v.BPL, P(BPL=0))

                def hace():
                    junta()
                    ebcot()

                    def sitio(d, u0, eje, org):
                        x = getattr(v, u0)
                        si(v.R, lambda: setattr(v, d, x * 2 + eje),
                           lambda: setattr(v, d, x))
                        setattr(v, d, getattr(v, d) * v.D - org)
                    sitio('X', 'RX0', v.BN % 2, v.F0)
                    sitio('Y', 'RY0', v.BN // 2, v.F1)
                    v.PC = v.Y * v.F2 + v.X + v.A
                    v.SS = v.D * (1 + (0 < v.R))
                    v.SW = v.SS * v.F2
                    vuelca()
                si(v.BPL, hace)
            mientras(v.R, resolucion)

        # --- ondícula inversa, en el sitio ---
        def alza(k, sumado, signo):
            """La celda PC con la suma de sus vecinas"""
            t = sumado
            if k:
                x = t * v.K1 // 65536
                y = lee(v.PC)
                escribe(v.PC, y + v.K2 - x if signo < 0 else y + x - v.K2)
            elif signo < 0:
                escribe(v.PC, lee(v.PC) + BG // 2 - (t + 2) // 4)
            else:
                escribe(v.PC, lee(v.PC) + t // 2 - BG)

        def constantes(k):
            if k:
                pon(K1=k, K2=k * 2 * BG >> 16)

        def horizontal(par, k, signo):
            """Una fila: PL su principio, de LO a HI con paso SS"""
            constantes(k)
            v.X = v.LO + (v.LO + par) % 2
            v.PC = (v.X - v.LO) * v.SS + v.PL
            v.PE = (v.HI - 1 - v.LO) * v.SS + v.PL
            si(igual(v.X, v.LO), P(LV=lee(v.PC + v.SS)), lambda: (
                pon(LV=lee(v.PC - v.SS))))
            v.S = v.SS * 2

            def una():
                v.RV2 = lee(v.PC + v.SS)
                alza(k, v.LV + v.RV2, signo)
                pon(LV=v.RV2, PC=v.PC + v.S)
            mientras(v.PC < v.PE, una)
            si(igual(v.PC, v.PE), lambda: alza(k, v.LV * 2, signo))

        def vertical(alzas):
            """Todas las filas, PL la primera y a SW: la alza i va i filas por
            detrás de la primera, así basta una pasada con unas pocas a mano"""
            v.UU = v.LO // 2 * 2

            def alza_fila(i, k, signo):
                constantes(k)
                v.X = v.UU - i
                v.PC = (v.X - v.LO) * v.SW + v.PL
                si(v.X + 1 < v.HI, P(PR=v.PC + v.SW), P(PR=v.PC - v.SW))
                si(v.LO < v.X, P(LV=v.PC - v.SW), P(LV=v.PC + v.SW))
                v.N = v.PC + v.O

                def una():
                    alza(k, lee(v.LV) + lee(v.PR), signo)
                    pon(PC=v.PC + v.SS, LV=v.LV + v.SS, PR=v.PR + v.SS)
                mientras(v.PC < v.N, una)

            def pareja():
                for i, (_, k, signo) in enumerate(alzas):
                    si((v.LO + i <= v.UU) * (v.UU < v.HI + i),
                       lambda i=i, k=k, s=signo: alza_fila(i, k, s))
                v.UU = v.UU + 2
            mientras(v.UU < v.HI + (len(alzas) - 1), pareja)

        def solo_una(n):
            """Una muestra sola en su eje: si es impar vale la mitad"""
            def media():
                pon(PC=v.PL, N=n)
                mientras(v.N, lambda: (
                    escribe(v.PC, (lee(v.PC) + BG) // 2),
                    pon(PC=v.PC + v.OE, N=v.N - 1)))
            si(v.LO % 2 * (1 - v.IRR), media)

        def ondicula():
            v.R = 0

            def nivel():
                v.R = v.R + 1
                v.SS = pot(v.RM - v.R)
                v.SW = v.SS * v.F2
                pon(X0=techo(v.F0, v.SS), X1=techo(v.F0 + v.F2, v.SS),
                    Y0=techo(v.F1, v.SS), Y1=techo(v.F1 + v.F3, v.SS))
                v.HV = (v.Y0 * v.SS - v.F1) * v.F2 + v.X0 * v.SS - v.F0 + v.A

                def filas():
                    pon(LO=v.X0, HI=v.X1, J=v.Y0, PL=v.HV)

                    def fila():
                        def pasa():
                            si(v.IRR, lambda: [horizontal(*a) for a in ALZAS],
                               lambda: (horizontal(0, 0, -1), horizontal(1, 0, 1)))
                        si(igual(v.LO + 1, v.HI), lambda: (
                            pon(OE=0), solo_una(1)), pasa)
                        pon(J=v.J + 1, PL=v.PL + v.SW)
                    mientras(v.J < v.Y1, fila)

                def columnas():
                    pon(LO=v.Y0, HI=v.Y1, O=(v.X1 - v.X0) * v.SS, PL=v.HV)

                    def pasa():
                        si(v.IRR, lambda: vertical(ALZAS),
                           lambda: vertical(((0, 0, -1), (1, 0, 1))))
                    si(igual(v.LO + 1, v.HI), lambda: (
                        pon(OE=v.SS), solo_una(v.X1 - v.X0)), pasa)
                si((v.X0 < v.X1) * (v.Y0 < v.Y1), lambda: (filas(), columnas()))
            mientras(v.R < v.RM, nivel)

        # --- de componentes a píxeles ---
        def region():
            pon(JX0=techo(v.TX0, v.PAS), JX1=techo(v.TX1, v.PAS),
                JY0=techo(v.TY0, v.PAS), JY1=techo(v.TY1, v.PAS))

        def por_pixel(cuerpo, al_empezar=lambda: None):
            """Cada píxel de la tesela: X, Y su sitio, I su celda"""
            v.Y = v.JY0

            def fila():
                v.X = v.JX0
                v.I = (v.Y - v.IY0) * v.IW + v.X - v.IX0 + v.IMG
                al_empezar()
                mientras(v.X < v.JX1, lambda: (
                    cuerpo(), pon(X=v.X + 1, I=v.I + 1)))
                v.Y = v.Y + 1
            mientras(v.Y < v.JY1, fila)

        @paso
        def componentes():
            """OI: campo del píxel que toca rellenar"""
            si(igual(v.OI, 0), region)

            def una():
                v.CO = lee(v.OI + self.SEL)
                si(v.MIX, P(CO=v.OI))
                v.T = v.CO * 8 + self.CMP
                pon(PRC=lee(v.T), XR=lee(v.T + 2), YR=lee(v.T + 3))
                caja_comp()
                lee_cod(NL=0, NN=1, KK=2, ST=3, IRR=4, ROIS=ROI)
                v.IRR = igual(v.IRR, 0)
                v.RM = v.NL - v.RED
                # caja en la rejilla de RM: origen F0, F1, ancho F2, alto F3
                pon(F0=techo(v.CX0, v.PAS), F1=techo(v.CY0, v.PAS))
                pon(F2=techo(v.CX1, v.PAS) - v.F0, F3=techo(v.CY1, v.PAS) - v.F1)
                si(v.F2 * v.F3, lambda: (
                    rellena(v.A, v.F2 * v.F3, v.HX),
                    bandas(), ondicula(), a_campo()), vacia)
                v.OI = v.OI + 1

            def vacia():
                v.G = pot(v.OI * 16) * SC
                por_pixel(lambda: escribe(v.I, lee(v.I) + v.G))

            def a_campo():
                # con pocos bits quedan cuatro de fracción; con muchos, doce
                v.PS = 0
                si(ex(12) < v.PRC, P(PS=v.PRC - 12))
                v.FS = pot(v.PS + v.IRR * FR)
                v.FT = v.FS // pot(v.FB)
                si(igual(v.FT, 0), P(FT=1))
                v.FS = pot(v.FB) * v.FT // v.FS
                si(igual(v.FS, 0), P(FS=1))
                v.HM = SC * v.FT + v.FT // 2
                v.MIN = v.HX * v.FS
                v.G = pot(v.OI * 16)

                def pide_fila():
                    v.J = v.Y // v.YR
                    si(v.J < v.F1, P(J=v.F1))
                    si(v.F1 + v.F3 <= v.J, P(J=v.F1 + v.F3 - 1))
                    v.PC = (v.J - v.F1) * v.F2 + v.A

                def pixel():
                    def submuestra():
                        v.J = v.X // v.XR
                        si(v.J < v.F0, P(J=v.F0))
                        si(v.F0 + v.F2 <= v.J, P(J=v.F0 + v.F2 - 1))
                        v.T = lee(v.J - v.F0 + v.PC)
                    si(v.VM, P(T=lee(v.X - v.F0 + v.PC)), submuestra)
                    v.T = v.T * v.FS + v.HM
                    # el sesgo BG se quita al final: por debajo, a cero
                    si(v.T < v.MIN, P(T=0), P(T=(v.T - v.MIN) // v.FT))
                    si(ex(65535) < v.T, P(T=65535))
                    escribe(v.I, lee(v.I) + v.T * v.G)
                v.VM = igual(v.XR, 1)
                por_pixel(pixel, pide_fila)
            si(igual(v.OI, 0), prepara)
            si(v.OI < v.OC, una, I('pixeles'))

        def prepara():
            v.HX = BG
            v.MIX = v.MCT * (ex(2) < v.NC)
            # la mezcla solo hace falta si se pide alguna de las tres primeras
            v.OC = v.OF
            si(v.ALM * (ex(2) < lee(self.SEL)), P(MIX=0))
            si(v.MIX * (v.OC < 3), P(OC=3))
            v.T = lee(self.CMP)
            v.FB = igual(lee(self.COT + 4), 0) * (v.T < 10) * 4

        @paso
        def pixeles():
            """Deshace la mezcla y el nivel, y deja ocho bits por muestra"""
            def nivel(k):
                """Campo k, en F0.. (con sesgo SC y FB bits), a ocho bits"""
                f = 'F%d' % k
                # LV: mitad del rango; PR: máximo
                x = lambda: getattr(v, f)
                setattr(v, f, (x() + v.HM) // v.FS)
                v.CO = lee(self.SEL + k)
                v.PRC = lee(v.CO * 8 + self.CMP)
                si(ex(12) < v.PRC, P(PRC=12))
                v.PR = pot(v.PRC)
                v.LV = v.FT - v.PR // 2
                si(x() < v.LV, lambda: setattr(v, f, 0),
                   lambda: setattr(v, f, x() - v.LV))
                si(v.PR <= x(), lambda: setattr(v, f, v.PR - 1))
                si(v.IND, lambda: None, lambda: (
                    si(v.PR < 256, lambda: setattr(
                        v, f, x() * 255 // (v.PR - 1))),
                    si(ex(256) < v.PR, lambda: setattr(
                        v, f, x() // (v.PR // 256)))))

            def pixel():
                v.V = lee(v.I)
                for k in range(4):
                    setattr(v, 'F%d' % k, v.V % 65536)
                    if k < 3:
                        v.V = v.V // 65536
                si(v.MIX, mezcla)
                nivel(0)
                si(ex(1) < v.OF, lambda: nivel(1))
                si(ex(2) < v.OF, lambda: nivel(2))
                si(ex(3) < v.OF, lambda: nivel(3))
                si(v.PLN, paleta)
                si(igual(v.CS, 18) * igual(v.CSP, 2) * igual(v.PLN, 0), ycc)
                escribe(v.I, ((v.F3 * 65536 + v.F2) * 65536 + v.F1) * 65536
                        + v.F0)

            def acota(d, x):
                setattr(v, d, x)
                si(getattr(v, d) < BG, lambda: setattr(v, d, 0),
                   lambda: setattr(v, d, (getattr(v, d) - BG) // 65536))
                si(ex(65535) < getattr(v, d), lambda: setattr(v, d, 65535))

            def color(medio):
                """De luma y croma, con el croma centrado en `medio`"""
                pon(S=v.F0 * 65536 + 32768 + BG, U=v.F1, T=v.F2)
                acota('F0', v.S + v.T * 91881 - 91881 * medio)
                acota('F1', v.S + 69356 * medio - v.U * 22554 - v.T * 46802)
                acota('F2', v.S + v.U * 116130 - 116130 * medio)

            def mezcla():
                def exacta():
                    # S: el verde con sesgo 3 * SC
                    v.S = v.F0 + SC * 5 // 2 - (v.F1 + v.F2) // 4
                    pon(T=v.F2 + v.S, U=v.F1 + v.S)
                    for d, s, k in (('F0', 'T', 3), ('F2', 'U', 3),
                                    ('F1', 'S', 2)):
                        si(getattr(v, s) < k * SC, P(**{d: 0}),
                           P(**{d: getattr(v, s) - k * SC}))
                si(v.IRR, lambda: color(SC), exacta)
                si(v.ALM, lambda: [
                    si(igual(lee(self.SEL), k), P(F0=getattr(v, 'F%d' % k)))
                    for k in (1, 2)])

            def ycc():
                color(128)
                for k in range(3):
                    si(ex(255) < getattr(v, 'F%d' % k), P(**{'F%d' % k: 255}))

            def paleta():
                si(v.PLN <= v.F0, P(F0=v.PLN - 1))
                v.T = v.F0 * v.PLC + v.PLD
                for k in range(4):
                    si(ex(k) < v.PLC, P(**{'F%d' % k: lee(v.T + k)}))
            # FS: unidad de los campos; HM: medio; FT: el sesgo en unidades
            v.IRR = igual(lee(self.COT + 4), 0)
            v.FS = pot(v.FB)
            pon(HM=v.FS // 2, FT=ex(SC) // v.FS)
            por_pixel(pixel)
            v.TS = v.TS + 1
            ir('tesela')
        return pasos
