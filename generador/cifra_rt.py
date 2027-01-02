"""Cifrado estándar de PDF (ISO 32000-2, 7.6) en Brainfuck estándar.

Contraseña de usuario vacía, revisiones 2 a 6: RC4 de 40 a 128 bits y AES de 128
y de 256 en modo CBC.  Se hace una vez por documento y en un solo sitio (`ci_todo`), nada
más leer la xref y con el PDF entero en la cinta: se recorre el fichero, se saca
la clave de /Encrypt y se descifran en su lugar los streams y las cadenas.  Lo
que viene después lee un PDF sin cifrar.

Nada cambia de sitio.  El AES lleva delante 16 octetos de vector inicial: lo
descifrado se corre hasta el principio, lo que sobra se rellena con espacios y
/Length pasa a contar solo lo que vale.
Los diccionarios con cadenas se reescriben apretados, y acaban también en
espacios.  Una cadena que no cupiera (con RC4 puede necesitar más barras que
antes) se corta.

Un octeto se reparte en ocho carriles de tres bits (SPR): sumar hasta siete y
quedarse con la paridad de cada carril (RED) es hacer el XOR de todos.
"""
from cifrado import SBOX as _SBOX
from puro import ex, igual

PAD = bytes.fromhex('28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A')
MAX_MSG = 256
MAX_CAD = 8192          # octetos de una cadena
MAX_BIG = 7168 + 256    # lo que se cifra y resume en cada vuelta de la revisión 6


def _raiz(n, k):
    """Parte entera de la raíz k-ésima de n"""
    a, b = 0, 1 << (n.bit_length() // k + 1)
    while b - a > 1:
        m = (a + b) // 2
        a, b = (m, b) if m ** k <= n else (a, m)
    return a


_PRIMOS = [n for n in range(2, 410) if all(n % d for d in range(2, n))]
_SHA_K = [_raiz(q << 192, 3) % (1 << 64) for q in _PRIMOS[:80]]
_SHA_H = [_raiz(q << 128, 2) % (1 << 64) for q in _PRIMOS[:16]]
# giros de Σ0, Σ1, σ0 y σ1 (el último de estos dos, sin dar la vuelta)
_SHA_G = [2, 13, 22, 6, 11, 25, 7, 18, 3, 17, 19, 10,
          28, 34, 39, 14, 18, 41, 1, 8, 7, 19, 61, 6]
_MD5_S = [(7, 12, 17, 22), (5, 9, 14, 20), (4, 11, 16, 23), (6, 10, 15, 21)]
P24, P32 = 1 << 24, 1 << 32

ENTRADAS = [
    'CFL',                      # largo del PDF
    'CFBAS',                    # posición de su primer octeto
    'CFON',                     # 1 al acabar si se ha descifrado
    'CFR', 'CFLEN', 'CFP', 'CFPN', 'CFEM',  # /R, /Length, |/P|, negativo, metadatos
    'CFDU', 'CFJ5',             # se prueba como dueño
    'CFALG', 'CFALS',           # streams y cadenas: 0 nada, 1 RC4, 2 AES
    'CFNUM', 'CFGEN',           # objeto
    'CFC', 'CFE',               # cadena: octeto que entra; 9 si ya está entera
    'CFN',                      # cuántos octetos lleva
]
CELDAS = ENTRADAS + ['CF' + n for n in """
    KL NH KN KG KA RI RJ RP ML MA MB MC MD MF MG MW MI MJ MK MT MV MO MS
    DP O K T U V W I J Q A BL FI X0 PAR HX NIB OCT
    Z0 Z1 Z2 Z3 Z4 Z9 ZB ZD ZE
    X NA NB NR NC NE EP IP MOD GO D0 D1 HP HS HL SL XR CR META ENC ST S0 S1 CLV
    VN VD VS VI VV MET STM STR QR QW QP QE LP LI
    FS FC MX
    NK NV CI SW SM SN SB SD SP SJ SI SX SY SU X1 X2 X3 T1 T2
    H0 H1 H2 H3 H4 H5 H6 H7 RD RL
""".split()]


class Cifra:
    """Métodos que se emiten con `e`.  `base`: TAM celdas a cero, que vuelven a
    quedar a cero; `pdf`: posición del primer octeto (+1) del PDF."""

    TAM = 30_000

    def __init__(self, e, base):
        self.e = e
        c = base

        def zona(n):
            nonlocal c
            a = c
            c += n
            return a
        self.POT = zona(64)
        self.SBOX = zona(256)
        self.SPR = zona(256)
        self.RED = zona(4096)
        self.MUL = [zona(256) for _ in range(4)]    # (14,9) (11,14) (13,11) (9,13)
        self.INV = zona(256)            # S-box inversa, en carriles
        self.S = zona(256)
        self.RKM = zona(120)            # clave por medias columnas, en carriles
        self.CLA = zona(32)             # clave del documento
        self.KOB = zona(32)             # la del objeto
        self.W = zona(60 * 4)
        self.O = zona(64)
        self.ID = zona(64)
        self.MSG = zona(MAX_MSG)
        self.H = zona(16)
        self.KT = zona(64)
        self.PRE, self.ACT = zona(16), zona(16)
        self.EST, self.NUE = zona(32), zona(16)
        self.CAD = zona(MAX_CAD + 32)
        self.U, self.UE, self.PERM = zona(64), zona(64), zona(64)
        self.OE = zona(64)
        self.MAY = zona(4096)           # mayoría de cada carril
        self.CIF = [zona(256) for _ in range(4)]    # (2,1) (3,2) (1,3) (1,1)
        self.SHK, self.SHH, self.SHG = zona(80), zona(24), zona(24)
        self.SHW = zona(80)
        self.EH = zona(8)
        self.KH = zona(64 + 48)
        self.BIG = zona(MAX_BIG)
        assert c <= base + self.TAM, c - base

    def _bucle(self, i, n, f):
        e = self.e
        e.pon(i, 0)
        e.mientras(getattr(e, i) < n, lambda: (f(), e.pon(i, getattr(e, i) + 1)))

    # --- tablas ---
    def ci_tablas(self):
        import math
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        for k in range(64):
            escribe(self.POT + k, 1 << k)
        for k, x in enumerate(_SBOX):
            escribe(self.SBOX + k, x)
        for k in range(64):
            escribe(self.KT + k, int(abs(math.sin(k + 1)) * P32))
        # SPR y RED
        self._bucle('CFI', 256, lambda: escribe(e.CFI + self.SPR, sum(
            (e.CFI // (1 << k) % 2 * (1 << 3 * k) for k in range(8)), ex(0))))
        self._bucle('CFI', 4096, lambda: escribe(e.CFI + self.RED, sum(
            (e.CFI // (1 << 3 * k) % 2 * (1 << k) for k in range(4)), ex(0))))

        # CFT = 1x, CFU = 2x, CFV = 4x, CFW = 8x, en carriles y sin acarreo
        def dobla(d, s):
            pon(d, self._red(s))
            pon(d, lee(getattr(e, d) * 2 % 256 + self.SPR)
                + (ex(127) < getattr(e, d)) * lee(ex(27) + self.SPR))

        def una():
            pon('CFA', lee(e.CFI + self.SBOX))      # INV[CFA] = CFI
            escribe(e.CFA + self.INV, lee(e.CFI + self.SPR))
            pon('CFT', lee(e.CFI + self.SPR))
            dobla('CFU', e.CFT)
            dobla('CFV', e.CFU)
            dobla('CFW', e.CFV)
            m = {9: e.CFW + e.CFT, 11: e.CFW + e.CFU + e.CFT,
                 13: e.CFW + e.CFV + e.CFT, 14: e.CFW + e.CFV + e.CFU}
            for n, x in m.items():
                pon('CFZ%X' % n, self._limpio(x))
            for t, (a, b) in zip(self.MUL, ((14, 9), (11, 14), (13, 11), (9, 13))):
                escribe(e.CFA + t, getattr(e, 'CFZ%X' % a)
                        + getattr(e, 'CFZ%X' % b) * P24)
        self._bucle('CFI', 256, una)

    def _red(self, x):
        """Octeto que hay en los carriles de x"""
        lee = self.e.lee
        return lee(x % 4096 + self.RED) + lee(x // 4096 % 4096 + self.RED) * 16

    def _limpio(self, x):
        """Los mismos carriles con solo la paridad"""
        return self.e.lee(self._red(x) + self.SPR)

    # --- MD5 ---
    def _md5(self):
        """H[0..15] = MD5 de MSG[0..CFML)"""
        self._inicial()
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        escribe(e.CFML + self.MSG, 128)
        pon('CFMI', e.CFML + 1)
        pon('CFMB', (e.CFML + 72) // 64 * 64)       # largo con relleno
        e.mientras(e.CFMI < e.CFMB, lambda: (
            escribe(e.CFMI + self.MSG, 0), pon('CFMI', e.CFMI + 1)))
        escribe(e.CFMB + self.MSG - 8, e.CFML * 8 % 256)
        escribe(e.CFMB + self.MSG - 7, e.CFML * 8 // 256)
        self._bucle('CFMI', 4, lambda: escribe(
            e.CFMI + self.H, lee(e.CFMI + self.H + 4)))
        pon('CFMA', self.MSG)

        def paso():
            A, B, C, D = 'CFZ0', 'CFZ1', 'CFZ2', 'CFZ3'
            pon('CFMO', e.CFMJ // 16)
            # MF = función de (B, C, D), bit a bit
            pon('CFMF', 0)
            pon('CFMK', 32)

            def bit():
                pon('CFMK', e.CFMK - 1)
                pon('CFU', lee(e.CFMK + self.POT))
                for d, s in (('CFT', B), ('CFV', C), ('CFW', D)):
                    pon(d, getattr(e, s) // e.CFU % 2)
                e.si(igual(e.CFMO, 0), lambda: pon(
                    'CFMT', e.CFT * e.CFV + (1 - e.CFT) * e.CFW))
                e.si(igual(e.CFMO, 1), lambda: pon(
                    'CFMT', e.CFW * e.CFT + (1 - e.CFW) * e.CFV))
                e.si(igual(e.CFMO, 2), lambda: pon(
                    'CFMT', (e.CFT + e.CFV + e.CFW) % 2))
                e.si(igual(e.CFMO, 3), lambda: pon('CFMT', (
                    e.CFV + 1 - (1 - e.CFT) * e.CFW) % 2))
                pon('CFMF', e.CFMF * 2 + e.CFMT)
            e.mientras(e.CFMK, bit)
            for r, (m, s) in enumerate(((1, 0), (5, 1), (3, 5), (7, 0))):
                e.si(igual(e.CFMO, r), lambda m=m, s=s, r=r: (
                    pon('CFMG', (e.CFMJ * m + s) % 16 * 4),
                    [e.si(igual(e.CFMJ % 4, k), lambda k=k: pon(
                        'CFMS', _MD5_S[r][k])) for k in range(4)]))
            pon('CFMG', e.CFMG + e.CFMA)
            pon('CFMF', (e.CFMF + getattr(e, A) + lee(e.CFMJ + self.KT)
                         + sum((lee(e.CFMG + k) * (1 << 8 * k) for k in range(4)),
                               ex(0))) % P32)
            # rota y suma
            pon('CFU', lee(e.CFMS + self.POT))
            pon('CFV', lee(32 - e.CFMS + self.POT))
            pon('CFMF', (e.CFMF % e.CFV * e.CFU + e.CFMF // e.CFV
                         + getattr(e, B)) % P32)
            pon(A, getattr(e, D))
            pon(D, getattr(e, C))
            pon(C, getattr(e, B))
            pon(B, e.CFMF)

        def bloque():
            for k in range(4):
                pon('CFZ%d' % k, lee(ex(self.H + k)))
            self._bucle('CFMJ', 64, paso)
            for k in range(4):
                escribe(ex(self.H + k), (lee(ex(self.H + k))
                                         + getattr(e, 'CFZ%d' % k)) % P32)
            pon('CFMA', e.CFMA + 64)
        e.mientras(e.CFMA < e.CFMB + self.MSG, bloque)
        # palabras a octetos, de la última a la primera
        for k in (3, 2, 1, 0):
            pon('CFT', lee(ex(self.H + k)))
            for j in (3, 2, 1, 0):
                escribe(ex(self.H + 4 * k + j), e.CFT // (1 << 8 * j) % 256)

    # --- claves ---
    def ci_clave(self):
        """Algoritmo 2: clave del documento con contraseña vacía.  O tiene 32
        octetos e ID los CFKN de la primera cadena de /ID"""
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        self.ci_tablas()
        e.si(e.CFPN, lambda: pon('CFP', P32 - e.CFP % P32))
        for k, x in enumerate(PAD):
            escribe(self.MSG + k, x)
        self._bucle('CFI', 32, lambda: escribe(
            e.CFI + self.MSG + 32, lee(e.CFI + self.O)))
        for k in range(4):
            escribe(self.MSG + 64 + k, e.CFP // (1 << 8 * k) % 256)
        e.si(ex(64) < e.CFKN, lambda: pon('CFKN', 64))
        self._bucle('CFI', e.CFKN, lambda: escribe(
            e.CFI + self.MSG + 68, lee(e.CFI + self.ID)))
        pon('CFML', e.CFKN + 68)
        e.si((ex(3) < e.CFR) * (1 - e.CFEM), lambda: (
            [escribe(e.CFML + self.MSG + k, 255) for k in range(4)],
            pon('CFML', e.CFML + 4)))
        # octetos de la clave
        pon('CFKL', 5)
        e.si(ex(2) < e.CFR, lambda: pon('CFKL', e.CFLEN // 8))
        e.si(ex(3) < e.CFR, lambda: pon('CFKL', 16))
        e.si((e.CFKL < 5) + (ex(16) < e.CFKL), lambda: pon('CFKL', 16))
        pon('CFK', 1)
        e.si(ex(2) < e.CFR, lambda: pon('CFK', 51))

        def vuelta():
            self._md5()
            self._bucle('CFI', e.CFKL, lambda: escribe(
                e.CFI + self.MSG, lee(e.CFI + self.H)))
            pon('CFML', e.CFKL)
            pon('CFK', e.CFK - 1)
        e.mientras(e.CFK, vuelta)
        self._bucle('CFI', 16, lambda: escribe(
            e.CFI + self.CLA, lee(e.CFI + self.H)))
        pon('CFKA', 0)
        self._comprueba()

    def _comprueba(self):
        """Algoritmos 4 y 5: CFON se queda a 1 si /U sale de la clave; si no, el
        documento pide contraseña"""
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        for k, x in enumerate(PAD):
            escribe(self.MSG + k, x)
            escribe(self.CAD + k, x)
        pon('CFK', 32)
        pon('CFW', 1)

        def resumen():
            self._bucle('CFI', e.CFKN, lambda: escribe(
                e.CFI + self.MSG + 32, lee(e.CFI + self.ID)))
            pon('CFML', e.CFKN + 32)
            self._md5()
            self._bucle('CFI', 16, lambda: escribe(
                e.CFI + self.CAD, lee(e.CFI + self.H)))
            pon('CFK', 16)
            pon('CFW', 20)
        e.si(ex(2) < e.CFR, resumen)
        pon('CFKG', e.CFKL)
        for n in ('CFO', 'CFA', 'CFZ9'):
            pon(n, 0)
        pon('CFX0', self.CAD)

        def pasada():
            self._bucle('CFI', e.CFKL, lambda: escribe(
                e.CFI + self.KOB, self._red(lee(lee(e.CFI + self.CLA) + self.SPR)
                                            + lee(e.CFZ9 + self.SPR))))
            self._rc4_empieza()
            self._rc4()
            pon('CFZ9', e.CFZ9 + 1)
        e.mientras(e.CFZ9 < e.CFW, pasada)
        self._bucle('CFI', e.CFK, lambda: pon('CFON', e.CFON * igual(
            lee(e.CFI + self.CAD), lee(e.CFI + self.U))))

    def _inicial(self):
        for k, x in enumerate((0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476)):
            self.e.escribe(self.H + 4 + k, x)

    def _objeto(self, aes):
        """Algoritmo 1: KOB y CFKG octetos para CFNUM, CFGEN.  Desde la revisión
        5 vale la del documento"""
        e = self.e
        e.si(e.CFR < 5, lambda: self._objeto_md5(aes), lambda: (
            self._bucle('CFI', 32, lambda: e.escribe(
                e.CFI + self.KOB, e.lee(e.CFI + self.CLA))),
            e.pon('CFKG', 32)))

    def _objeto_md5(self, aes):
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        self._bucle('CFI', e.CFKL, lambda: escribe(
            e.CFI + self.MSG, lee(e.CFI + self.CLA)))
        for k, x in enumerate((e.CFNUM % 256, e.CFNUM // 256 % 256,
                               e.CFNUM // 65536 % 256, e.CFGEN % 256,
                               e.CFGEN // 256 % 256)):
            escribe(e.CFKL + self.MSG + k, x)
        pon('CFML', e.CFKL + 5)
        e.si(aes, lambda: (
            [escribe(e.CFML + self.MSG + k, x) for k, x in enumerate(b'sAlT')],
            pon('CFML', e.CFML + 4)))
        self._md5()
        pon('CFKG', e.CFKL + 5)
        e.si(ex(16) < e.CFKG, lambda: pon('CFKG', 16))
        self._bucle('CFI', 16, lambda: escribe(
            e.CFI + self.KOB, lee(e.CFI + self.H)))

    # --- RC4 ---
    def _rc4_empieza(self):
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        self._bucle('CFI', 256, lambda: escribe(e.CFI + self.S, e.CFI))
        pon('CFJ', 0)

        def mezcla():
            pon('CFT', lee(e.CFI + self.S))
            pon('CFJ', (e.CFJ + e.CFT + lee(e.CFI % e.CFKG + self.KOB)) % 256)
            escribe(e.CFI + self.S, lee(e.CFJ + self.S))
            escribe(e.CFJ + self.S, e.CFT)
        self._bucle('CFI', 256, mezcla)
        for n in ('CFRI', 'CFRJ', 'CFRP'):
            pon(n, 0)

    def _rc4(self):
        """CFK octetos desde CFP (sesgo CFA), el primero el CFO del stream"""
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        e.si(e.CFO < e.CFRP, self._rc4_empieza)

        def octeto():
            pon('CFRI', (e.CFRI + 1) % 256)
            pon('CFT', lee(e.CFRI + self.S))
            pon('CFRJ', (e.CFRJ + e.CFT) % 256)
            pon('CFU', lee(e.CFRJ + self.S))
            escribe(e.CFRI + self.S, e.CFU)
            escribe(e.CFRJ + self.S, e.CFT)

            def da():
                pon('CFV', lee(lee((e.CFT + e.CFU) % 256 + self.S) + self.SPR)
                    + lee(lee(e.CFQ) - e.CFA + self.SPR))
                escribe(e.CFQ, self._red(e.CFV) + e.CFA)
                pon('CFQ', e.CFQ + 1)
            # antes de CFO solo se avanza
            e.si(e.CFO <= e.CFRP, da)
            pon('CFRP', e.CFRP + 1)
        pon('CFQ', e.CFX0)
        e.mientras(e.CFRP < e.CFO + e.CFK, octeto)

    # --- AES ---
    def _aes_clave(self):
        """Claves de ronda por medias columnas, con CFKG octetos de KOB: las del
        descifrado equivalente o, si CFCI, las de cifrar"""
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        pon('CFNK', 4 + 4 * igual(e.CFKG, 32))
        pon('CFNV', e.CFNK + 6)
        self._bucle('CFI', 32, lambda: escribe(
            e.CFI + self.W, lee(e.CFI + self.KOB)))
        pon('CFJ', 1)                   # rcon

        def palabra():
            pon('CFQ', e.CFI * 4 + self.W)
            for k in range(4):
                pon('CFZ%d' % k, lee(e.CFQ - 4 + k))

            def cambia():
                for k in range(4):
                    pon('CFZ%d' % k, lee(getattr(e, 'CFZ%d' % k) + self.SBOX))

            def gira():
                pon('CFZ4', e.CFZ0)
                for k in range(4):
                    pon('CFZ%d' % k, getattr(e, 'CFZ%d' % (k + 1)))
                cambia()
                pon('CFZ0', self._red(lee(e.CFZ0 + self.SPR)
                                      + lee(e.CFJ + self.SPR)))
                pon('CFJ', e.CFJ * 2)
                e.si(ex(255) < e.CFJ, lambda: pon('CFJ', 27))
            e.si(igual(e.CFI % e.CFNK, 0), gira)
            e.si(igual(e.CFI % e.CFNK, 4), cambia)
            for k in range(4):
                escribe(e.CFQ + k, self._red(
                    lee(getattr(e, 'CFZ%d' % k) + self.SPR)
                    + lee(lee(e.CFQ - e.CFNK * 4 + k) + self.SPR)))
        pon('CFI', e.CFNK)
        e.mientras(e.CFI < e.CFNV * 4 + 4, lambda: (palabra(), pon('CFI', e.CFI + 1)))
        P1, P2, P3, P4 = self.MUL
        # las del medio, por InvMixColumns: las tablas ya llevan la S-box inversa

        def media():
            pon('CFQ', e.CFI * 4 + self.W)
            for k in range(4):
                pon('CFZ%d' % k, lee(e.CFQ + k))

            def mezclada():
                for k in range(4):
                    pon('CFZ%d' % k, lee(getattr(e, 'CFZ%d' % k) + self.SBOX))
                for j, ts in enumerate(((P1, P2, P3, P4), (P3, P4, P1, P2))):
                    pon('CFT', sum((lee(getattr(e, 'CFZ%d' % k) + t)
                                    for k, t in enumerate(ts)), ex(0)))
                    escribe(e.CFI * 2 + self.RKM + j, self._limpio(e.CFT % P24)
                            + self._limpio(e.CFT // P24) * P24)

            def tal_cual():
                for j in (0, 1):
                    escribe(e.CFI * 2 + self.RKM + j,
                            lee(getattr(e, 'CFZ%d' % (2 * j)) + self.SPR)
                            + lee(getattr(e, 'CFZ%d' % (2 * j + 1)) + self.SPR) * P24)
            e.si((ex(3) < e.CFI) * (e.CFI < e.CFNV * 4) * (1 - e.CFCI),
                 mezclada, tal_cual)
        self._bucle('CFI', e.CFNV * 4 + 4, media)

    def _aes(self):
        """Bloques enteros de los CFK octetos que hay desde CFX0 (sesgo CFA)."""
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        P1, P2, P3, P4 = self.MUL
        pon('CFDP', e.CFX0)
        pon('CFBL', 0)          # octetos ya dados
        # EST lleva el estado dos veces, para que InvShiftRows sea sumar
        giro = [-3 * r % 16 for r in range(4)]

        def medio(base):
            """Lo que toca al octeto CFI de la clave de ronda en `base`"""
            pon('CFU', lee(e.CFI // 2 + base))
            e.si(e.CFI % 2, lambda: pon('CFU', e.CFU // P24),
                 lambda: pon('CFU', e.CFU % P24))

        def estado(x):
            pon('CFT', x)
            escribe(e.CFI + self.EST, e.CFT)
            escribe(e.CFI + self.EST + 16, e.CFT)

        def carga(donde, x):
            self._bucle('CFI', 16, lambda: escribe(e.CFI + donde, x()))
        carga(self.PRE, lambda: lee(e.CFI + e.CFDP) - e.CFA * (e.CFI < e.CFK))

        def ronda():
            def columna():
                for j, ts in enumerate(((P1, P2, P3, P4), (P3, P4, P1, P2))):
                    pon('CFT', sum(
                        (lee(lee(e.CFI * 4 + self.EST + g) + t)
                         for g, t in zip(giro, ts)),
                        lee((e.CFJ * 4 + e.CFI) * 2 + self.RKM + j)))
                    escribe(e.CFI * 4 + self.NUE + 2 * j, e.CFT % P24)
                    escribe(e.CFI * 4 + self.NUE + 2 * j + 1, e.CFT // P24)
            self._bucle('CFI', 4, columna)
            self._bucle('CFI', 16, lambda: estado(
                self._red(lee(e.CFI + self.NUE))))
            pon('CFJ', e.CFJ - 1)

        def bloque():
            carga(self.ACT, lambda: lee(e.CFI + e.CFDP + 16) - e.CFA)
            self._bucle('CFI', 16, lambda: (medio(e.CFNV * 8 + self.RKM), estado(
                self._red(lee(lee(e.CFI + self.ACT) + self.SPR) + e.CFU))))
            pon('CFJ', e.CFNV - 1)
            e.mientras(e.CFJ, ronda)

            def sale():
                medio(self.RKM)
                pon('CFT', e.CFI % 4)
                pon('CFT', lee(e.CFI + 16 - e.CFT * 4 + self.EST))
                escribe(e.CFI + e.CFDP, e.CFA + self._red(
                    lee(e.CFT + self.INV) + e.CFU
                    + lee(lee(e.CFI + self.PRE) + self.SPR)))
                escribe(e.CFI + self.PRE, lee(e.CFI + self.ACT))
            self._bucle('CFI', 16, sale)
            pon('CFDP', e.CFDP + 16)
            pon('CFBL', e.CFBL + 16)
        e.mientras(e.CFBL + 32 <= e.CFK, bloque)

    def _aes_cifra(self):
        """Cifra en su sitio, con AES-128 en CBC, CFSN octetos de BIG: clave
        KH[0..16) y vector KH[16..32)"""
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        self._bucle('CFI', 16, lambda: escribe(
            e.CFI + self.KOB, lee(e.CFI + self.KH)))
        pon('CFKG', 16)
        pon('CFCI', 1)
        self._aes_clave()
        pon('CFCI', 0)
        self._bucle('CFI', 16, lambda: escribe(
            e.CFI + self.PRE, lee(e.CFI + self.KH + 16)))
        E1, E2, E3, E4 = self.CIF

        def medio(base):
            pon('CFU', lee(e.CFI // 2 + base))
            e.si(e.CFI % 2, lambda: pon('CFU', e.CFU // P24),
                 lambda: pon('CFU', e.CFU % P24))

        def estado(x):
            pon('CFT', x)
            escribe(e.CFI + self.EST, e.CFT)
            escribe(e.CFI + self.EST + 16, e.CFT)

        def ronda():
            def columna():
                for j, ts in enumerate(((E1, E2, E3, E4), (E3, E4, E1, E2))):
                    pon('CFT', sum(
                        (lee(lee(e.CFI * 4 + self.EST + 5 * r) + t)
                         for r, t in enumerate(ts)),
                        lee((e.CFJ * 4 + e.CFI) * 2 + self.RKM + j)))
                    escribe(e.CFI * 4 + self.NUE + 2 * j, e.CFT % P24)
                    escribe(e.CFI * 4 + self.NUE + 2 * j + 1, e.CFT // P24)
            self._bucle('CFI', 4, columna)
            self._bucle('CFI', 16, lambda: estado(
                self._red(lee(e.CFI + self.NUE))))
            pon('CFJ', e.CFJ + 1)

        def bloque():
            self._bucle('CFI', 16, lambda: (medio(ex(self.RKM)), estado(self._red(
                lee(lee(e.CFI + e.CFDP) + self.SPR)
                + lee(lee(e.CFI + self.PRE) + self.SPR) + e.CFU))))
            pon('CFJ', 1)
            e.mientras(e.CFJ < 10, ronda)

            def sale():
                medio(self.RKM + 80)
                pon('CFT', lee(e.CFI % 4 * 4 + e.CFI + self.EST))
                pon('CFT', self._red(
                    lee(lee(e.CFT + self.SBOX) + self.SPR) + e.CFU))
                escribe(e.CFI + e.CFDP, e.CFT)
                escribe(e.CFI + self.PRE, e.CFT)
            self._bucle('CFI', 16, sale)
            pon('CFDP', e.CFDP + 16)
        pon('CFDP', self.BIG)
        e.mientras(e.CFDP < e.CFSN + self.BIG, bloque)

    # --- SHA-2 ---
    def _sha_tablas(self):
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        self._bucle('CFI', 4096, lambda: escribe(e.CFI + self.MAY, sum(
            (e.CFI // (2 << 3 * k) % 2 * (1 << k) for k in range(4)), ex(0))))
        for z, xs in ((self.SHK, _SHA_K), (self.SHG, _SHA_G), (
                self.SHH, [h >> 32 for h in _SHA_H[:8]] + _SHA_H[8:] + _SHA_H[:8])):
            for k, x in enumerate(xs):
                escribe(z + k, x)

        def una():
            pon('CFT', lee(lee(e.CFI + self.SBOX) + self.SPR))
            pon('CFU', self._red(e.CFT))
            pon('CFU', lee(e.CFU * 2 % 256 + self.SPR)
                + (ex(127) < e.CFU) * lee(ex(27) + self.SPR))
            pon('CFU', self._limpio(e.CFU))
            pon('CFV', self._limpio(e.CFU + e.CFT))
            m = {1: e.CFT, 2: e.CFU, 3: e.CFV}
            for z, (a, b) in zip(self.CIF, ((2, 1), (3, 2), (1, 3), (1, 1))):
                escribe(e.CFI + z, m[a] + m[b] * P24)
        self._bucle('CFI', 256, una)

    def _recorta(self, n):
        """Deja la palabra en 32 bits si es SHA-256"""
        e = self.e
        e.si(e.CFSM, lambda: None, lambda: e.pon(n, getattr(e, n) % P32))

    def _octetos(self, d, f):
        """d = palabra cuyos octetos da f(), de bajo a alto; f gasta lo suyo"""
        e = self.e
        e.pon(d, 0)
        e.pon('CFSP', 1)
        self._bucle('CFSI', e.CFSW // 8, lambda: (
            f(d), e.pon('CFSP', e.CFSP * 256)))

    def _sigma(self, d, x, cual):
        """d = función `cual` de _SHA_G sobre la celda x"""
        e = self.e
        lee, pon = e.lee, e.pon
        X = ('CFX1', 'CFX2', 'CFX3')
        for k, n in enumerate(X):
            pon('CFT', lee((ex(0) < e.CFSM) * 12 + self.SHG + 3 * cual + k))
            pon(n, getattr(e, x) // lee(e.CFT + self.POT))
            if k < 2 or cual < 2:
                pon(n, getattr(e, n) + getattr(e, x) * lee(e.CFSW - e.CFT + self.POT))
                self._recorta(n)

        def octeto(d):
            pon('CFT', sum((lee(getattr(e, n) % 256 + self.SPR) for n in X), ex(0)))
            pon(d, getattr(e, d) + self._red(e.CFT) * e.CFSP)
            for n in X:
                pon(n, getattr(e, n) // 256)
        self._octetos(d, octeto)

    def _may(self, x):
        lee = self.e.lee
        return lee(x % 4096 + self.MAY) + lee(x // 4096 + self.MAY) * 16

    def _sha(self):
        """KH = resumen de BIG[0..CFSN); CFSM: 0, SHA-256; 1, SHA-384; 2, SHA-512.
        CFSD, sus octetos"""
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        H = ['CFH%d' % k for k in range(8)]
        pon('CFSW', 32 + 32 * (ex(0) < e.CFSM))
        pon('CFSD', 32 + 16 * e.CFSM)
        self._bucle('CFSJ', 8, lambda: escribe(
            e.CFSJ + self.EH, lee(e.CFSM * 8 + e.CFSJ + self.SHH)))
        # relleno: con BIG lleno el largo cabe en dos octetos
        pon('CFSB', (e.CFSN + e.CFSW // 4) // (e.CFSW * 2) * (e.CFSW * 2)
            + e.CFSW * 2)
        pon('CFSX', e.CFSN + 1)
        escribe(e.CFSN + self.BIG, 128)
        e.mientras(e.CFSX < e.CFSB, lambda: (
            escribe(e.CFSX + self.BIG, 0), pon('CFSX', e.CFSX + 1)))
        escribe(e.CFSB + self.BIG - 1, e.CFSN * 8 % 256)
        escribe(e.CFSB + self.BIG - 2, e.CFSN * 8 // 256)
        pon('CFSX', self.BIG)

        def palabra():
            def leida():
                pon('CFT1', 0)
                self._bucle('CFSI', e.CFSW // 8, lambda: (
                    pon('CFT1', e.CFT1 * 256 + lee(ex(0) + e.CFSX)),
                    pon('CFSX', e.CFSX + 1)))

            def hecha():
                pon('CFSU', lee(e.CFSJ + self.SHW - 15))
                self._sigma('CFT1', 'CFSU', 2)
                pon('CFSU', lee(e.CFSJ + self.SHW - 2))
                self._sigma('CFT2', 'CFSU', 3)
                pon('CFT1', e.CFT1 + e.CFT2 + lee(e.CFSJ + self.SHW - 7)
                    + lee(e.CFSJ + self.SHW - 16))
                self._recorta('CFT1')
            e.si(e.CFSJ < 16, leida, hecha)
            escribe(e.CFSJ + self.SHW, e.CFT1)

        def vuelta():
            pon('CFSU', lee(e.CFSJ + self.SHK))
            e.si(e.CFSM, lambda: None, lambda: pon('CFSU', e.CFSU // P32))
            pon('CFT1', e.CFH7 + e.CFSU + lee(e.CFSJ + self.SHW))
            self._sigma('CFSU', 'CFH4', 1)
            pon('CFT1', e.CFT1 + e.CFSU)
            # Ch = (e y f) + (no e y g), y Maj
            for n, x in (('CFX1', 'CFH4'), ('CFX2', 'CFH5'), ('CFX3', 'CFH6')):
                pon(n, getattr(e, x))

            def ch(d):
                pon('CFT', lee(e.CFX1 % 256 + self.SPR) + lee(e.CFX2 % 256 + self.SPR))
                pon('CFU', lee(255 - e.CFX1 % 256 + self.SPR)
                    + lee(e.CFX3 % 256 + self.SPR))
                pon(d, getattr(e, d) + (self._may(e.CFT) + self._may(e.CFU)) * e.CFSP)
                for n in ('CFX1', 'CFX2', 'CFX3'):
                    pon(n, getattr(e, n) // 256)
            self._octetos('CFSU', ch)
            pon('CFT1', e.CFT1 + e.CFSU)
            self._sigma('CFT2', 'CFH0', 0)
            for n, x in (('CFX1', 'CFH0'), ('CFX2', 'CFH1'), ('CFX3', 'CFH2')):
                pon(n, getattr(e, x))

            def maj(d):
                pon('CFT', sum((lee(getattr(e, n) % 256 + self.SPR)
                                for n in ('CFX1', 'CFX2', 'CFX3')), ex(0)))
                pon(d, getattr(e, d) + self._may(e.CFT) * e.CFSP)
                for n in ('CFX1', 'CFX2', 'CFX3'):
                    pon(n, getattr(e, n) // 256)
            self._octetos('CFSU', maj)
            pon('CFT2', e.CFT2 + e.CFSU + e.CFT1)
            for k in range(7, 0, -1):
                pon(H[k], getattr(e, H[k - 1]))
            pon('CFH4', e.CFH4 + e.CFT1)
            pon('CFH0', e.CFT2)
            self._recorta('CFH4')
            self._recorta('CFH0')

        def bloque():
            n = 64 + 16 * (ex(0) < e.CFSM)
            self._bucle('CFSJ', n, palabra)
            for k, h in enumerate(H):
                pon(h, lee(ex(self.EH + k)))
            self._bucle('CFSJ', n, vuelta)
            for k, h in enumerate(H):
                pon(h, getattr(e, h) + lee(ex(self.EH + k)))
                self._recorta(h)
                escribe(ex(self.EH + k), getattr(e, h))
        e.mientras(e.CFSX < e.CFSB + self.BIG, bloque)

        def sale():
            pon('CFT', lee(e.CFSJ + self.EH))
            pon('CFSI', e.CFSW // 8)
            e.mientras(e.CFSI, lambda: (
                pon('CFSI', e.CFSI - 1),
                escribe(e.CFSJ * (e.CFSW // 8) + e.CFSI + self.KH, e.CFT % 256),
                pon('CFT', e.CFT // 256)))
        self._bucle('CFSJ', 8, sale)

    def ci_clave_5(self):
        """Algoritmo 2.A: con la contraseña vacía, primero como usuario y luego
        como dueño"""
        e = self.e
        e.pon('CFDU', 0)
        e.pon('CFJ5', 2)
        e.mientras(e.CFJ5, lambda: (
            e.pon('CFJ5', e.CFJ5 - 1), self._clave_5(),
            e.si(e.CFON, lambda: e.pon('CFJ5', 0), lambda: e.pon('CFDU', 1))))

    def _clave_5(self):
        """La clave del documento está en /UE, cifrada con el resumen de la sal
        que cierra /U; o en /OE, con la de /O y los 48 octetos de /U.  CFON, si
        /Perms cuadra"""
        e = self.e
        lee, escribe, pon = e.lee, e.escribe, e.pon
        self.ci_tablas()
        self._sha_tablas()
        # algoritmo 2.B: una vuelta de SHA-256 y, en la revisión 6, las demás
        self._bucle('CFI', 8, lambda: escribe(
            e.CFI + self.BIG, lee(
                e.CFI + self.O + 40 + (1 - e.CFDU) * (self.U - self.O))))
        self._bucle('CFI', 48, lambda: escribe(
            e.CFI + self.BIG + 8, lee(e.CFI + self.U)))
        pon('CFSN', 8 + 48 * e.CFDU)
        pon('CFSM', 0)
        pon('CFRD', 0)
        pon('CFGO', 1)

        def resumen():
            self._sha()
            pon('CFRD', e.CFRD + 1)
            # CFRL es el último octeto cifrado de la vuelta CFRD - 1
            pon('CFGO', ex(5) < e.CFR)
            e.si(ex(64) < e.CFRD, lambda: e.si(
                e.CFRL + 33 < e.CFRD + 1, lambda: pon('CFGO', 0)))

            def mas():
                self._bucle('CFSY', 48, lambda: escribe(
                    e.CFSY + e.CFSD + self.KH, lee(e.CFSY + self.U)))
                pon('CFSD', e.CFSD + 48 * e.CFDU)
                pon('CFSN', e.CFSD * 64)
                self._bucle('CFSY', e.CFSN, lambda: escribe(
                    e.CFSY + self.BIG, lee(e.CFSY % e.CFSD + self.KH)))
                self._aes_cifra()
                pon('CFSM', 0)
                self._bucle('CFSY', 16, lambda: pon(
                    'CFSM', e.CFSM + lee(e.CFSY + self.BIG)))
                pon('CFSM', e.CFSM % 3)
                pon('CFRL', lee(e.CFSN + self.BIG - 1))
            e.si(e.CFGO, mas)
        e.mientras(e.CFGO, resumen)

        # /UE y /Perms, con vector a cero
        pon('CFCI', 0)
        pon('CFKG', 32)
        self._bucle('CFI', 32, lambda: escribe(
            e.CFI + self.KOB, lee(e.CFI + self.KH)))
        pon('CFRD', 0)

        def dos():
            self._aes_clave()
            self._bucle('CFI', 48, lambda: escribe(e.CFI + self.CAD, 0))
            self._bucle('CFI', 32, lambda: escribe(
                e.CFI + self.CAD + 16,
                lee(e.CFRD * (self.PERM - self.UE) + (1 - e.CFRD) * e.CFDU
                    * (self.OE - self.UE) + e.CFI + self.UE)))
            pon('CFX0', self.CAD)
            pon('CFA', 0)
            pon('CFK', 48 - 16 * e.CFRD)
            self._aes()
            e.si(e.CFRD, lambda: None, lambda: self._bucle(
                'CFI', 32, lambda: (
                    escribe(e.CFI + self.CLA, lee(e.CFI + self.CAD)),
                    escribe(e.CFI + self.KOB, lee(e.CFI + self.CAD)))))
            pon('CFRD', e.CFRD + 1)
        e.mientras(e.CFRD < 2, dos)
        r = ex(1)
        for k, ch in enumerate(b'adb'):
            r = r * igual(lee(ex(self.CAD + 9 + k)), ch)
        pon('CFON', r)

    def _quita(self, alg):
        """Descifra en su sitio CFK octetos desde CFX0, el primero el CFO del
        stream; CFFI, si con ellos acaba.  CFK pasa a ser los que valen."""
        e = self.e
        pon = e.pon

        def aes():
            self._aes()

            def cola():
                # fuera el relleno, y los octetos del vector que sobran
                e.si(e.CFBL, lambda: (
                    pon('CFT', e.lee(e.CFDP - 1) - e.CFA),
                    e.si((ex(0) < e.CFT) * (e.CFT < 17), lambda: (
                        pon('CFDP', e.CFDP - e.CFT),
                        pon('CFBL', e.CFBL - e.CFT)))))
                pon('CFT', e.CFBL)
                e.mientras(e.CFT < e.CFK, lambda: (
                    e.escribe(e.CFDP, e.CFA + 32), pon('CFDP', e.CFDP + 1),
                    pon('CFT', e.CFT + 1)))
            e.si(e.CFFI, cola)
            pon('CFK', e.CFBL)
        e.si(igual(alg, 1), self._rc4)
        e.si(igual(alg, 2), aes)

    # --- cadenas ---
    def ci_empieza(self):
        """Antes de meter una cadena, octeto a octeto, en CFC"""
        for n in ('CFE', 'CFN', 'CFPAR', 'CFOCT', 'CFHX', 'CFNIB'):
            self.e.pon(n, 0)

    def ci_mete(self):
        """Un octeto de la cadena tal como está en el PDF.  CFE: 0 aún no ha
        empezado, 1 literal, 2 tras la barra, 3 en octal, 4 hexadecimal, 9 fin"""
        e = self.e
        pon = e.pon

        def da(x):
            e.si(e.CFN < MAX_CAD, lambda: (
                e.escribe(e.CFN + self.CAD, x), pon('CFN', e.CFN + 1)))

        def literal():
            pon('CFT', 1)
            e.si(igual(e.CFC, 40), lambda: pon('CFPAR', e.CFPAR + 1))
            e.si(igual(e.CFC, 92), lambda: (pon('CFT', 0), pon('CFE', 2)))
            e.si(igual(e.CFC, 41), lambda: e.si(
                e.CFPAR, lambda: pon('CFPAR', e.CFPAR - 1),
                lambda: (pon('CFT', 0), pon('CFE', 9))))
            # fin de línea: uno solo, y nada si iba tras una barra
            e.si(igual(e.CFC, 10) * e.CFNIB, lambda: pon('CFT', 0))
            pon('CFNIB', igual(e.CFC, 13))
            e.si(e.CFNIB, lambda: pon('CFC', 10))
            e.si(e.CFT, lambda: da(e.CFC))

        def barra():
            pon('CFE', 1)
            pon('CFT', 1)
            for a, v in zip(b'nrtbf', b'\n\r\t\b\f'):
                e.si(igual(e.CFC, a), lambda v=v: (pon('CFU', v), pon('CFT', 2)))
            e.si(igual(e.CFC, 13) + igual(e.CFC, 10), lambda: pon('CFT', 0))
            pon('CFNIB', igual(e.CFC, 13))
            e.si((ex(47) < e.CFC) * (e.CFC < 56), lambda: (
                pon('CFT', 0), pon('CFE', 3), pon('CFHX', e.CFC - 48),
                pon('CFOCT', 1)))
            e.si(igual(e.CFT, 1), lambda: da(e.CFC))
            e.si(igual(e.CFT, 2), lambda: da(e.CFU))

        def octal():
            pon('CFT', (ex(47) < e.CFC) * (e.CFC < 56))

            def cifra():
                pon('CFHX', e.CFHX * 8 + e.CFC - 48)
                pon('CFOCT', e.CFOCT + 1)

            def sale():
                da(e.CFHX % 256)
                pon('CFE', 1)
            e.si(e.CFT, cifra)
            e.si((1 - e.CFT) + igual(e.CFOCT, 3), sale)
            e.si(1 - e.CFT, literal)

        def hexa():
            pon('CFT', 99)
            e.si((ex(47) < e.CFC) * (e.CFC < 58), lambda: pon('CFT', e.CFC - 48))
            pon('CFU', e.CFC % 32)
            e.si((ex(64) < e.CFC) * (0 < e.CFU) * (e.CFU < 7),
                 lambda: pon('CFT', e.CFU + 9))

            def cifra():
                pon('CFHX', e.CFHX * 16 + e.CFT)
                pon('CFNIB', 1 - e.CFNIB)
                e.si(1 - e.CFNIB, lambda: (da(e.CFHX), pon('CFHX', 0)))
            e.si(e.CFT < 16, cifra)
            e.si(igual(e.CFC, 62), lambda: (
                e.si(e.CFNIB, lambda: da(e.CFHX * 16)), pon('CFE', 9)))

        def nada():
            e.si(igual(e.CFC, 40), lambda: pon('CFE', 1))
            e.si(igual(e.CFC, 60), lambda: pon('CFE', 4))
        pon('CFW', e.CFE)
        for k, f in enumerate((nada, literal, barra, octal, hexa)):
            e.si(igual(e.CFW, k), f)

    def ci_cadena(self):
        """Descifra la cadena metida, del objeto CFNUM CFGEN; CFN, su largo"""
        e = self.e
        pon = e.pon

        def hay():
            self._objeto(igual(e.CFALS, 2))
            e.si(igual(e.CFALS, 1), self._rc4_empieza)
            e.si(igual(e.CFALS, 2), self._aes_clave)
            pon('CFKA', 0)      # la del stream abierto ya no está
            for n in ('CFO', 'CFA'):
                pon(n, 0)
            pon('CFX0', self.CAD)
            pon('CFK', e.CFN)
            pon('CFFI', 1)
            self._quita(e.CFALS)
            pon('CFN', e.CFK)
        e.si(e.CFN * e.CFALS, hay)

    def _guarda(self, donde):
        """La cadena metida es /O o la primera de /ID"""
        e = self.e
        self._bucle('CFI', 64, lambda: e.escribe(
            e.CFI + donde, e.lee(e.CFI + self.CAD) * (e.CFI < e.CFN)))

    # --- el fichero ---
    def _c(self, pos):
        """Octeto del PDF en `pos`, más 1 (así está en la cinta)"""
        return self.e.lee(pos + self.e.CFBAS)

    def _es(self, pos, texto):
        r = igual(self._c(pos), texto[0] + 1)
        for k in range(1, len(texto)):
            r = r * igual(self._c(pos + k), texto[k] + 1)
        return r

    def _blancos(self, n):
        """Adelanta la celda n hasta lo primero que no sea un blanco"""
        e = self.e
        x = getattr(e, n)
        e.mientras((self._c(x) < 34) * (x < e.CFL), lambda: e.pon(n, x + 1))

    def _cadena(self, n):
        """Mete en CAD la cadena que empieza en la celda n, y la pasa"""
        e = self.e
        x = getattr(e, n)
        self.ci_empieza()
        e.pon('CFQE', 1)

        def octeto():
            e.pon('CFC', self._c(x) - 1)
            e.pon(n, x + 1)
            self.ci_mete()
            e.pon('CFQE', (1 - igual(e.CFE, 9)) * (x < e.CFL))
        e.mientras(e.CFQE, octeto)

    def ci_todo(self):
        """Descifra el PDF de CFL octetos que hay en la cinta, si sabe"""
        e = self.e
        pon = e.pon
        for n in ('CFON', 'CFEP', 'CFNE', 'CFIP', 'CFMOD', 'CFR', 'CFP',
                  'CFPN', 'CFVV', 'CFMET', 'CFSTM', 'CFSTR', 'CFKN', 'CFFS',
                  'CFFC'):
            pon(n, 0)
        pon('CFLEN', 40)
        pon('CFEM', 1)
        self._busca()

        def pasada():
            self._recorre()

            def listo():
                def filtros():
                    for uso, donde, alg in ((e.CFSTM, 'CFFS', 'CFALG'),
                                            (e.CFSTR, 'CFFC', 'CFALS')):
                        pon('CFMX', 0)
                        e.si(uso, lambda donde=donde: self._filtro(donde))
                        # /AESV3 es el mismo AES con otra clave
                        pon(alg, e.CFMX - igual(e.CFMX, 3))
                e.si(e.CFVV < 4, lambda: (pon('CFALG', 1), pon('CFALS', 1)),
                     filtros)
                pon('CFON', (ex(0) < e.CFVV) * (e.CFVV < 5)
                    * (ex(1) < e.CFR) * (e.CFR < 5) * (e.CFMET < 3)
                    + igual(e.CFVV, 5) * igual(e.CFMET, 3)
                    * (ex(4) < e.CFR) * (e.CFR < 7))

                def clave():
                    e.si(e.CFIP, lambda: (self._cadena('CFIP'),
                                          self._guarda(self.ID),
                                          pon('CFKN', e.CFN)))
                    pon('CFCI', 0)
                    e.si(e.CFR < 5, self.ci_clave, self.ci_clave_5)
                e.si(e.CFON, clave)
                # con los streams en claro la página se lee sin contraseña; las
                # cadenas, si van cifradas, se quedan como están
                e.si((1 - e.CFON) * (1 - e.CFSTM) * (ex(3) < e.CFVV), lambda: (
                    pon('CFON', 1), pon('CFALG', 0), pon('CFALS', 0)))
                e.si(e.CFON, lambda: None, lambda: pon('CFMOD', 2))
            e.si(e.CFMOD, lambda: None, listo)
            pon('CFMOD', e.CFMOD + 1)
        e.mientras(e.CFMOD < 2, pasada)
        # el sitio se devuelve a cero
        pon('CFI', self.TAM)
        e.mientras(e.CFI, lambda: (pon('CFI', e.CFI - 1),
                                   e.escribe(e.CFI + self.POT, 0)))

    def _filtro(self, donde):
        """CFMX = método del filtro de cifrado cuyo nombre está en `donde`; si
        no aparece su diccionario, el del único /CFM que haya"""
        e = self.e
        pon = e.pon

        def fin(x):
            return (x < 34) + sum((igual(x, ord(ch) + 1) for ch in '()<>[]/%'),
                                  ex(0))

        def busca_cfm():
            pon('CFGO', 1)
            e.mientras(e.CFGO, lambda: (
                pon('CFI', e.CFI + 1),
                e.si(self._es(e.CFI, b'/CFM'), lambda: (
                    pon('CFGO', 0), pon('CFI', e.CFI + 4),
                    self._blancos('CFI'), pon('CFMX', e.CFMET),
                    self._metodo(), pon('CFT', e.CFMET),
                    pon('CFMET', e.CFMX), pon('CFMX', e.CFT))),
                e.si(self._es(e.CFI, b'>>') + (e.CFL <= e.CFI),
                     lambda: pon('CFGO', 0))))

        def compara():
            pon('CFI', e.CFX + 1)
            pon('CFJ', getattr(e, donde) + 1)
            e.mientras((1 - (0 < fin(self._c(e.CFJ))))
                       * igual(self._c(e.CFI), self._c(e.CFJ)), lambda: (
                           pon('CFI', e.CFI + 1), pon('CFJ', e.CFJ + 1)))

            def mismo():
                self._blancos('CFI')
                e.si(self._es(e.CFI, b'<<'), busca_cfm)
            e.si(fin(self._c(e.CFI)) * fin(self._c(e.CFJ)), mismo)
        pon('CFX', 0)
        e.mientras(e.CFX < e.CFL, lambda: (
            e.si(igual(self._c(e.CFX), 48), compara),
            pon('CFX', e.CFX + 1)))
        e.si(e.CFMX, lambda: None, lambda: pon('CFMX', e.CFMET))

    def _busca(self):
        """Dónde están el valor de /Encrypt y la primera cadena de /ID"""
        e = self.e
        pon = e.pon

        def encrypt():
            pon('CFI', e.CFX + 8)
            self._blancos('CFI')
            pon('CFEP', 0)
            pon('CFNE', 0)
            e.si(igual(self._c(e.CFI), 61), lambda: pon('CFEP', e.CFI))
            e.mientras((ex(48) < self._c(e.CFI)) * (self._c(e.CFI) < 59),
                       lambda: (pon('CFNE', e.CFNE * 10 + self._c(e.CFI) - 49),
                                pon('CFI', e.CFI + 1)))

        def ident():
            pon('CFI', e.CFX + 3)
            self._blancos('CFI')

            def lista():
                pon('CFI', e.CFI + 1)
                self._blancos('CFI')
                e.si(igual(self._c(e.CFI), 41) + igual(self._c(e.CFI), 61),
                     lambda: pon('CFIP', e.CFI))
            e.si(igual(self._c(e.CFI), 92), lista)
        pon('CFX', 0)
        e.mientras(e.CFX < e.CFL, lambda: (
            e.si(igual(self._c(e.CFX), 48), lambda: (
                e.si(self._es(e.CFX + 1, b'Encrypt'), encrypt),
                e.si(self._es(e.CFX + 1, b'ID'), ident))),
            pon('CFX', e.CFX + 1)))

    def _recorre(self):
        """De objeto en objeto.  CFMOD 0: solo se lee /Encrypt; 1: descifra"""
        e = self.e
        pon = e.pon
        for n in ('CFX', 'CFNC', 'CFNR'):
            pon(n, 0)

        def cifra():
            e.si(e.CFNR, lambda: None, lambda: (
                pon('CFNA', e.CFNB), pon('CFNB', 0), pon('CFNR', 1),
                pon('CFNC', e.CFNC + 1)))
            pon('CFNB', (e.CFNB * 10 + e.CFT - 49) % P32)

        def otro():
            pon('CFNR', 0)
            pon('CFENC', 0)
            e.si(e.CFMOD, lambda: None, lambda: e.si(
                e.CFEP, lambda: pon('CFENC', igual(e.CFX, e.CFEP))))
            pon('CFGO', e.CFENC)

            def obj():
                e.si(self._es(e.CFX + 1, b'bj'), lambda: (
                    pon('CFGO', 1), pon('CFX', e.CFX + 3),
                    pon('CFNUM', e.CFNA), pon('CFGEN', e.CFNB),
                    e.si(e.CFMOD, lambda: None, lambda: pon(
                        'CFENC', igual(e.CFNUM, e.CFNE)))))
            e.si(igual(e.CFT, 112) * (ex(1) < e.CFNC), obj)
            e.si(ex(33) < e.CFT, lambda: pon('CFNC', 0))
            e.si(e.CFGO, self._un_objeto, lambda: pon('CFX', e.CFX + 1))

        def paso():
            pon('CFT', self._c(e.CFX))
            e.si((ex(48) < e.CFT) * (e.CFT < 59), lambda: (
                cifra(), pon('CFX', e.CFX + 1)), otro)
        e.mientras(e.CFX < e.CFL, paso)

    def _valor(self):
        """El número que sigue a la clave: CFVN, CFVS si es negativo, CFVD si
        lo hay, CFVI si es una referencia.  CFI, donde empieza el valor"""
        e = self.e
        pon = e.pon
        self._blancos('CFI')
        pon('CFJ', e.CFI)
        for n in ('CFVN', 'CFVD', 'CFVI'):
            pon(n, 0)
        pon('CFVS', igual(self._c(e.CFJ), 46))
        pon('CFJ', e.CFJ + e.CFVS)

        def es_cifra():
            return (ex(48) < self._c(e.CFJ)) * (self._c(e.CFJ) < 59)
        e.mientras(es_cifra(), lambda: (
            pon('CFVN', (e.CFVN * 10 + self._c(e.CFJ) - 49) % P32),
            pon('CFVD', 1), pon('CFJ', e.CFJ + 1)))
        self._blancos('CFJ')
        pon('CFVI', es_cifra())

    def _metodo(self):
        """CFMET, del nombre que hay en CFI: 1 /V2, 2 /AESV2, 3 /AESV3"""
        e = self.e
        e.pon('CFT', self._c(e.CFI + 1))
        e.si(igual(e.CFT, 87) + igual(e.CFT, 66), lambda: e.pon(
            'CFMET', 1 + igual(e.CFT, 66)
            * (1 + igual(self._c(e.CFI + 5), 52))))

    def _nombre(self):
        """En CFX hay una barra: mira si es una clave de las que importan"""
        e = self.e
        pon = e.pon
        for n, pal in (('CFXR', b'XRef'), ('CFCR', b'Crypt')):
            e.si(self._es(e.CFX + 1, pal), lambda n=n: pon(n, 1))

        def metadatos():
            # lo es si es su /Type; con un número detrás, solo dice cuáles son
            # los suyos
            pon('CFI', e.CFX + 9)
            self._blancos('CFI')
            pon('CFT', self._c(e.CFI))
            e.si((e.CFT < 48) + (ex(57) < e.CFT), lambda: pon('CFMETA', 1))
        e.si(self._es(e.CFX + 1, b'Metadata'), metadatos)
        pon('CFCLV', 0)

        def clave(k, pal):
            # y detrás, algo que no sea parte de un nombre
            pon('CFT', self._c(e.CFX + 1 + len(pal)))
            e.si((e.CFT < 34) + igual(e.CFT, 41) + igual(e.CFT, 46)
                 + igual(e.CFT, 48) + igual(e.CFT, 61), lambda: (
                     pon('CFCLV', k), pon('CFI', e.CFX + 1 + len(pal))))
        claves = ((1, b'R'), (2, b'P'), (4, b'V'), (5, b'EncryptMetadata'),
                  (6, b'CFM'), (7, b'StmF'), (8, b'StrF'), (9, b'O'), (10, b'U'),
                  (11, b'UE'), (12, b'Perms'), (13, b'OE'))
        e.si(self._es(e.CFX + 1, b'Length'), lambda: clave(3, b'Length'))
        e.si(e.CFENC, lambda: [
            e.si(self._es(e.CFX + 1, p), lambda k=k, p=p: clave(k, p))
            for k, p in claves])
        # si /CF es una referencia, /CFM está en otro objeto: vale el del fichero
        e.si((1 - e.CFENC) * (1 - e.CFMOD) * (e.CFMET < 1), lambda: e.si(
            self._es(e.CFX + 1, b'CFM'), lambda: (
                pon('CFI', e.CFX + 4), self._blancos('CFI'),
                self._metodo())))
        # dentro de /CF solo interesa /CFM
        e.si((1 - igual(e.CFHP, 1)) * (1 - igual(e.CFCLV, 6)),
             lambda: pon('CFCLV', 0))

        def del_cifrado():
            pon('CFT', self._c(e.CFI + 1))
            for k, f in (
                    (1, lambda: pon('CFR', e.CFVN)),
                    (2, lambda: (pon('CFP', e.CFVN), pon('CFPN', e.CFVS))),
                    (3, lambda: pon('CFLEN', e.CFVN)),
                    (4, lambda: pon('CFVV', e.CFVN)),
                    (5, lambda: pon('CFEM', 1 - igual(self._c(e.CFI), 103))),
                    # /V2, RC4; /AESV2, AES; /AESV3, de 256 bits
                    (6, self._metodo),
                    (7, lambda: (pon('CFSTM', 1 - igual(e.CFT, 74)),
                                 pon('CFFS', e.CFI))),
                    (8, lambda: (pon('CFSTR', 1 - igual(e.CFT, 74)),
                                 pon('CFFC', e.CFI))),
                    (9, lambda: (self._cadena('CFI'), self._guarda(self.O))),
                    (10, lambda: (self._cadena('CFI'), self._guarda(self.U))),
                    (11, lambda: (self._cadena('CFI'), self._guarda(self.UE))),
                    (12, lambda: (self._cadena('CFI'), self._guarda(self.PERM))),
                    (13, lambda: (self._cadena('CFI'), self._guarda(self.OE)))):
                e.si(igual(e.CFCLV, k), f)

        def hay():
            self._valor()
            e.si(e.CFENC, del_cifrado, lambda: (
                pon('CFSL', e.CFVN), pon('CFLP', e.CFI), pon('CFLI', e.CFVI),
                pon('CFHL', e.CFVD * (1 - e.CFVI) * (1 - e.CFVS))))
        e.si(e.CFCLV, hay)
        pon('CFX', e.CFX + 1)

    def _un_objeto(self):
        """El objeto CFNUM CFGEN; CFX, detrás de `obj`"""
        e = self.e
        pon = e.pon
        pon('CFD0', e.CFX)
        for n in ('CFXR', 'CFCR', 'CFMETA', 'CFSL', 'CFHL', 'CFHS', 'CFHP',
                  'CFST', 'CFLP'):
            pon(n, 0)

        def mas(n):
            return lambda: pon('CFX', e.CFX + n)

        def literal():
            pon('CFHS', 1)
            pon('CFI', 1)
            pon('CFX', e.CFX + 1)

            def octeto():
                pon('CFT', self._c(e.CFX))
                e.si(igual(e.CFT, 93), mas(1))
                e.si(igual(e.CFT, 41), lambda: pon('CFI', e.CFI + 1))
                e.si(igual(e.CFT, 42), lambda: pon('CFI', e.CFI - 1))
                pon('CFX', e.CFX + 1)
            e.mientras(e.CFI * (e.CFX < e.CFL), octeto)

        def abre():
            def hexa():
                pon('CFHS', 1)
                e.mientras((1 - igual(self._c(e.CFX), 63)) * (e.CFX < e.CFL),
                           mas(1))
                pon('CFX', e.CFX + 1)
            e.si(igual(self._c(e.CFX + 1), 61), lambda: (
                pon('CFHP', e.CFHP + 1), pon('CFX', e.CFX + 2)), hexa)

        def cierra():
            e.si(igual(self._c(e.CFX + 1), 63), lambda: (
                e.si(e.CFHP, lambda: pon('CFHP', e.CFHP - 1)),
                # el diccionario de cifrado puede ir suelto en el trailer
                e.si(e.CFENC * (e.CFHP < 1), lambda: pon('CFGO', 0)),
                pon('CFX', e.CFX + 1)))
            pon('CFX', e.CFX + 1)

        def ese():
            e.si(self._es(e.CFX + 1, b'tream'), lambda: (
                pon('CFGO', 0), pon('CFST', 1)), mas(1))

        def e_():
            e.si(self._es(e.CFX + 1, b'ndobj'), lambda: pon('CFGO', 0), mas(1))

        def comentario():
            e.mientras((1 - igual(self._c(e.CFX), 11))
                       * (1 - igual(self._c(e.CFX), 14)) * (e.CFX < e.CFL),
                       mas(1))

        def paso():
            pon('CFW', self._c(e.CFX))
            pon('CFV', 1)
            for ch, f in ((b'/', self._nombre), (b'(', literal), (b'<', abre),
                          (b'>', cierra), (b's', ese), (b'e', e_),
                          (b'%', comentario)):
                e.si(igual(e.CFW, ch[0] + 1), lambda f=f: (
                    f(), pon('CFV', 0), pon('CFW', 0)))
            e.si(e.CFV, mas(1))
            e.si(e.CFX < e.CFL, lambda: None, lambda: pon('CFGO', 0))
        e.mientras(e.CFGO, paso)
        pon('CFD1', e.CFX)

        def fin_stream():
            pon('CFS0', e.CFX + 6)
            e.si(igual(self._c(e.CFS0), 14), lambda: pon('CFS0', e.CFS0 + 1))
            e.si(igual(self._c(e.CFS0), 11), lambda: pon('CFS0', e.CFS0 + 1))
            # vale /Length si detrás está `endstream`; si no, el primero que haya
            pon('CFS1', e.CFS0 + e.CFSL)
            pon('CFHL', e.CFHL * (e.CFS1 < e.CFL))

            def mira():
                pon('CFI', e.CFS1)
                self._blancos('CFI')
                pon('CFHL', self._es(e.CFI, b'endstream'))
            e.si(e.CFHL, mira)

            def busca():
                pon('CFS1', e.CFS0)
                pon('CFGO', 1)
                e.mientras(e.CFGO, lambda: (
                    e.si(igual(self._c(e.CFS1), 102), lambda: e.si(
                        self._es(e.CFS1 + 1, b'ndstream'),
                        lambda: pon('CFGO', 0))),
                    e.si(e.CFS1 < e.CFL, lambda: None, lambda: pon('CFGO', 0)),
                    pon('CFS1', e.CFS1 + e.CFGO)))
                for ch in (11, 14):
                    # en AES, lo que ya son bloques enteros no lleva fin de línea
                    e.si((e.CFS0 < e.CFS1) * igual(self._c(e.CFS1 - 1), ch)
                         * (1 - igual(e.CFALG, 2)
                            * igual((e.CFS1 - e.CFS0) % 16, 0)),
                         lambda: pon('CFS1', e.CFS1 - 1))
            e.si(e.CFHL, lambda: None, busca)
            pon('CFX', e.CFS1)
        e.si(e.CFST, fin_stream)
        # ni la tabla xref ni el propio /Encrypt van cifrados
        e.si(e.CFMOD * (1 - e.CFXR) * (1 - igual(e.CFNUM, e.CFNE)), lambda: (
            # el stream antes: al reescribir, /Length puede cambiar de sitio
            e.si(e.CFST * e.CFALG * (1 - e.CFCR)
                 * (1 - e.CFMETA * (1 - e.CFEM)), self._stream),
            e.si(e.CFHS * e.CFALS, self._reescribe)))
        pon('CFNC', 0)
        pon('CFNR', 0)

    def _stream(self):
        e = self.e
        pon = e.pon
        pon('CFK', e.CFS1 - e.CFS0)
        self._objeto(igual(e.CFALG, 2))
        e.si(igual(e.CFALG, 1), self._rc4_empieza)
        e.si(igual(e.CFALG, 2), lambda: (self._aes_clave(), pon(
            'CFK', e.CFK // 16 * 16)))
        pon('CFO', 0)
        pon('CFA', 1)
        pon('CFFI', 1)
        pon('CFX0', e.CFS0 + self.e.CFBAS)
        self._quita(e.CFALG)
        e.si(igual(e.CFALG, 2) * (0 < e.CFLP), self._largo)

    def _largo(self):
        """/Length = CFK, con ceros delante, donde estaba el número o la
        referencia.  Si no cabe se queda como estaba"""
        e = self.e
        pon = e.pon
        pon('CFI', e.CFLP)
        e.si(e.CFLI, lambda: (
            e.mientras((1 - igual(self._c(e.CFI), 83)) * (e.CFI < e.CFLP + 20),
                       lambda: pon('CFI', e.CFI + 1)),
            pon('CFLI', igual(self._c(e.CFI), 83)),
            pon('CFI', (e.CFI + 1) * e.CFLI)),
             lambda: e.mientras(
                 (ex(48) < self._c(e.CFI)) * (self._c(e.CFI) < 59),
                 lambda: pon('CFI', e.CFI + 1)))
        pon('CFJ', e.CFI)
        pon('CFT', 1)
        e.mientras((e.CFLP < e.CFJ) * (e.CFT <= e.CFK),
                   lambda: (pon('CFJ', e.CFJ - 1), pon('CFT', e.CFT * 10)))
        e.si(e.CFK < e.CFT, lambda: e.mientras(e.CFLP < e.CFI, lambda: (
            pon('CFI', e.CFI - 1),
            e.escribe(e.CFI + self.e.CFBAS, e.CFK % 10 + 49),
            pon('CFK', e.CFK // 10))))

    def _reescribe(self):
        """El texto de [CFD0, CFD1), con las cadenas descifradas.  Se escribe en
        CFQW, que nunca pasa de CFQR; CFQP es lo último que se ha puesto.

        Dos vueltas (CFHL): la primera quita los blancos que sobran y arrima el
        texto al final, para que las cadenas tengan delante todo el hueco."""
        e = self.e
        pon = e.pon

        def da(x):
            pon('CFQP', x)
            e.escribe(e.CFQW + self.e.CFBAS, e.CFQP)
            pon('CFQW', e.CFQW + 1)

        def cadena():
            pon('CFJ', e.CFQR)
            self._cadena('CFQR')
            e.si(e.CFHL, descifrada, lambda: e.mientras(
                e.CFJ < e.CFQR, lambda: (da(self._c(e.CFJ)),
                                         pon('CFJ', e.CFJ + 1))))

        def descifrada():
            self.ci_cadena()
            da(41)
            pon('CFZ9', 0)

            def octeto():
                pon('CFT', e.lee(e.CFZ9 + self.CAD))
                pon('CFU', igual(e.CFT, 40) + igual(e.CFT, 41)
                    + igual(e.CFT, 92) + igual(e.CFT, 13))
                e.si(igual(e.CFT, 13), lambda: pon('CFT', 114))
                e.si(e.CFQW + e.CFU + 1 < e.CFQR, lambda: (
                    e.si(e.CFU, lambda: da(93)), da(e.CFT + 1)))
                pon('CFZ9', e.CFZ9 + 1)
            e.mientras(e.CFZ9 < e.CFN, octeto)
            da(42)

        def tal_cual():
            da(self._c(e.CFQR))
            pon('CFQR', e.CFQR + 1)

        def blanco():
            e.si((e.CFQP < 34) + igual(e.CFQP, 41) + igual(e.CFQP, 42)
                 + igual(e.CFQP, 92) + igual(e.CFQP, 94),
                 lambda: None, lambda: da(33))
            pon('CFQR', e.CFQR + 1)

        def paso():
            pon('CFW', self._c(e.CFQR))
            pon('CFV', 0)
            e.si(e.CFW < 34, lambda: pon('CFV', 1))
            e.si(igual(e.CFW, 41), lambda: pon('CFV', 2))
            e.si(igual(e.CFW, 61), lambda: pon(
                'CFV', 2 + igual(self._c(e.CFQR + 1), 61)))
            e.si(igual(e.CFW, 38), lambda: pon('CFV', 4))
            pon('CFSL', e.CFV)      # las cadenas gastan CFV
            for k, f in ((0, tal_cual), (1, blanco), (2, cadena),
                         (3, lambda: (tal_cual(), tal_cual())),
                         (4, lambda: e.mientras(
                             (1 - igual(self._c(e.CFQR), 11))
                             * (1 - igual(self._c(e.CFQR), 14))
                             * (e.CFQR < e.CFD1),
                             lambda: pon('CFQR', e.CFQR + 1)))):
                e.si(igual(e.CFSL, k), f)
        pon('CFQR', e.CFD0)
        pon('CFHL', 0)

        def vuelta():
            pon('CFQW', e.CFD0)
            pon('CFQP', 0)
            e.mientras(e.CFQR < e.CFD1, paso)

            def arrima():
                pon('CFQR', e.CFD1)
                e.mientras(e.CFD0 < e.CFQW, lambda: (
                    pon('CFQR', e.CFQR - 1), pon('CFQW', e.CFQW - 1),
                    pon('CFT', self._c(e.CFQW)),
                    e.escribe(e.CFQR + self.e.CFBAS, e.CFT)))
            e.si(e.CFHL, lambda: None, arrima)
            pon('CFHL', e.CFHL + 1)
        e.mientras(e.CFHL < 2, vuelta)
        e.mientras(e.CFQW < e.CFD1, lambda: da(33))
