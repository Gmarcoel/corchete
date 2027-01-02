"""Operandos, CTM y puntos del contenido con ocho decimales.

Las tiras de digitos.py tienen cuatro decimales fijos.  Con una escala grande y
coordenadas pequeñas (`23738 0 0 23738 e f cm` y puntos de siete decimales) eso
son varios píxeles.  Aquí cada número es signo y magnitud en 1/10^8, en celdas,
y todo sale directamente en 1/256 de píxel para el pintor.

La matriz de aquí es la buena; las tiras D_CTM y la CTM 8.8 del texto se sacan
de ella (`tiras`).  Va en su propio bloque, pegado a las celdas del lector,
porque cruzar hasta el pintor cuesta un millón de pasos.
"""
from grupos import T
from puro import Emisor, ex, igual

UNO = 10 ** 8
TOPE = 10 ** 17         # mil millones: nada que se vea llega ahí
DIMINUTA = 2 * 10 ** 4   # dos píxeles por em: ver `glifo`
LEJOS = 1 << 28         # un millón de píxeles
FORMA = 1 << 22
IB = 840 << 20          # como en mosaico.py
NIVELES_Q = 32          # como GS2 en el lector
TONOS = 4096            # colores que se recuerdan de un degradado
ANILLO = 32             # operandos que puede llevar un color
PAQUETE = 1 << 31       # punto empaquetado: (y, signo) * PAQUETE + (x, signo)

OPS = ['OP%d%s' % (i, c) for i in range(6) for c in 'SM']
CTM = ['CT%d%s' % (i, c) for i in range(6) for c in 'SM']
# matrices del texto: Tm, Tlm y la Tm del glifo que se está pintando
TEXTO = ['M%s%d%s' % (m, i, c) for m in 'TLG' for i in range(6) for c in 'SM']
Q8 = UNO // 256
PUNTOS = [p + c + s for p in 'MNO' for c in 'XY' for s in 'SM']


SESGO = 1 << 60             # para comparar números con signo


# Mosaicos que se ejecutan unos dentro de otros, y lo que se guarda del de fuera
MOSAICOS = 3
APILADAS = ['MO' + n for n in (
    'ACT', 'TR', 'OBJ', 'I', 'J', 'I0', 'I1', 'J1', 'XS', 'YS', 'CLN', 'CX0', 'CY0',
    'CX1', 'CY1', 'DEP', 'PT')]
APILADAS = [n + '_' for n in APILADAS]


class Geometria:
    def __init__(self):
        self.e = Emisor(
            ['DG', 'FR', 'NG',          # cifra, si es decimal, signo del número
             'DN', 'DD']                # cifras acumuladas y cuántos decimales
            + OPS + CTM                 # OP0 es el último operando, como D_OP
            + TEXTO
            + ['ANCHO8',                # grosor del trazo en 1/10^8
               'PXW', 'PXH',            # página en píxeles
               'PTW', 'PTH',            # y en 1/10^4 de punto
               'ANCHO',                 # trazo en 1/256 px
               'RAIZ',                  # raíz del |determinante|, en 1/10^8
               'BYTE',                  # un operando de color: ver `a_byte`
               'FORA', 'FORB',          # deformación de la matriz: ver `forma`
               'GLZ',
               'OPC',                   # orden para el pintor
               'CUXS', 'CUXM', 'CUYS', 'CUYM']  # último punto, sin transformar
            + PUNTOS                    # resultado en 1/256 px
            + ['PAQ' + p for p in 'MNO']    # lo mismo, un punto por celda
            + ['TIS'] + ['TI%d' % k for k in range(12)]     # tira decimal
            + ['QA', 'QB', 'QS']        # factores en coma fija y signo
            # sombreado radial: ver `radial_prepara`
            + ['RC%d' % i for i in range(6)] + ['REXT0', 'REXT1']
            + ['RH', 'RR', 'RD', 'RAS', 'RA', 'RE', 'RRAIZ', 'RCONC']
            + ['R%s%s' % (n, c) for n in ('UX', 'UY', 'DR', 'PX', 'PY', 'LX',
                                          'LY', 'X', 'B', 'Q', 'C', 'T')
               for c in 'SM'] + ['RG', 'RF', 'RHAY']
            # patrón del trazo, del relleno y sombreado que hay preparado: resumen
            # y largo del nombre y recursos donde buscarlo.  TPI: 0 sin mirar,
            # 1 sombreado, 2 no vale, desde 17 mosaico
            # TPD, FPD y SPD: el formulario en que se eligió, del que es su /Matrix
            + ['TPH', 'TPL', 'TPR', 'TPI', 'FPH', 'FPL', 'FPR', 'SPH', 'SPR',
               'SPA', 'SPT', 'SPQ', 'TPD', 'FPD', 'SPD']
            + ['QP%d' % i for i in range(9 * NIVELES_Q)]        # y su pila q/Q
            # mosaico que se ejecuta baldosa a baldosa: 1 pedido, 2 en marcha;
            # objeto, índices con el SESGO de mosaico.IB, pasos en 1/65536,
            # recorte de la figura y nivel de formulario al que vuelve
            + ['MOACT', 'MOTR', 'MOOBJ', 'MOI', 'MOJ', 'MOI0', 'MOI1', 'MOJ1', 'MOXS',
               'MOYS', 'MOCLN', 'MOCX0', 'MOCY0', 'MOCX1', 'MOCY1', 'MODEP',
               'MOAHORA', 'MOPT', 'MOHON']
            # y los que esperan a que acabe el de dentro
            + [n + str(i) for i in range(MOSAICOS) for n in APILADAS]
            + ['TGEN', 'TCI', 'TCR', 'TCG', 'TCB', 'OPN']   # ver `color_busca`
            # apariencia de una anotación: ver `coloca`
            + ['A%s%d%s' % (n, i, c) for n, k in (('B', 4), ('M', 6), ('R', 4))
               for i in range(k) for c in 'SM']
            + ['AX0', 'AX1', 'AY0', 'AY1', 'ANAHORA', 'ANC']
            + ['P', 'N', 'T', 'U', 'V', 'A1', 'B1', 'S', 'R', 'V2', 'SIGUE',
               'XS', 'XM', 'YS', 'YM']
            + ['NW%d%s' % (i, c) for i in range(7) for c in 'SM'])
        # la arena: colores del degradado y los últimos operandos
        self.celdas = self.e.arena + 2 * (TONOS + ANILLO) + 2

    def celda(self, n):
        return self.e.celda(n)

    def trozo(self, *pasos):
        e = self.e
        assert e.pos == 0 and not e.out
        for p in pasos:
            p()
        t = e.texto()
        e.out = []
        return t

    # --- números ---
    def numero(self):
        """Empieza un número"""
        self.e.pon('DN', 0)
        self.e.pon('DD', 0)

    def cifra(self):
        e = self.e

        def suma():
            e.pon('DN', e.DN * 10 + e.DG)
            e.pon('DD', e.DD + e.FR)
        # hasta 10^8 de parte entera y ocho decimales; lo demás no se ve
        e.si(e.FR, lambda: e.si(e.DD < 8, suma),
             lambda: e.si(e.DN < UNO // 10, suma))

    def empuja(self):
        """Mete el número en la pila de operandos."""
        e = self.e
        for i in range(5, 0, -1):
            for c in 'SM':
                e.pon('OP%d%s' % (i, c), getattr(e, 'OP%d%s' % (i - 1, c)))
        e.mientras(e.DD < 8, lambda: (e.pon('DN', e.DN * 10),
                                      e.pon('DD', e.DD + 1)))
        e.pon('OP0M', e.DN)
        e.pon('OP0S', e.NG * (0 < e.DN))
        e.pon('OPN', (e.OPN + 1) % ANILLO)
        e.escribe(e.OPN + TONOS, e.OP0M * 2 + e.OP0S)
        self.numero()

    def operando(self):
        """QA = el operando QA (0 es el último): magnitud * 2 + signo"""
        e = self.e
        e.pon('QA', e.lee((e.OPN + ANILLO - e.QA) % ANILLO + TONOS))

    # --- cuentas con signo ---
    def _cero(self):
        self.e.pon('P', 0)
        self.e.pon('N', 0)

    def _suma(self, s, m):
        e = self.e
        e.si(s, lambda: e.pon('N', e.N + m), lambda: e.pon('P', e.P + m))

    def _producto(self, a, b):
        """T = |a*b| en 1/10^8, sin pasar de TOPE; a y b son nombres"""
        e = self.e
        am, bm = getattr(e, a + 'M'), getattr(e, b + 'M')
        e.pon('A1', am // UNO)
        e.pon('B1', bm // UNO)

        def cabe():
            e.pon('U', bm % UNO)
            e.pon('T', (am % UNO) * e.U // UNO + (am % UNO) * e.B1 + e.A1 * bm)
        e.si(e.A1 * e.B1 < TOPE // UNO, cabe, lambda: e.pon('T', TOPE))

    def _mas(self, a, b):
        """(P, N) += a * b"""
        e = self.e
        self._producto(a, b)
        self._suma((getattr(e, a + 'S') + getattr(e, b + 'S')) % 2, e.T)

    def _deja(self, d):
        """d = P - N"""
        e = self.e
        e.pon(d + 'S', e.P < e.N)
        e.si(e.P < e.N, lambda: e.pon(d + 'M', e.N - e.P),
             lambda: e.pon(d + 'M', e.P - e.N))
        e.si(ex(TOPE) < getattr(e, d + 'M'), lambda: e.pon(d + 'M', TOPE))

    # --- coma fija de los sombreados: complemento a dos en 64 bits ---
    def _magnitudes(self):
        """QA y QB sin signo, y QS = 1 si el resultado es negativo"""
        e = self.e
        todo = (1 << 64) - 1
        e.pon('QS', 0)
        for n in ('QA', 'QB'):
            v = getattr(e, n)
            e.si(ex(todo >> 1) < v, lambda: (e.pon(n, todo - v + 1),
                                             e.pon('QS', 1 - e.QS)))

    def _pon_signo(self):
        e = self.e
        e.si(e.QS, lambda: e.pon('QA', ex((1 << 64) - 1) - e.QA + 1))

    def producto_q(self, bits):
        """QA = QA * QB / 2^bits, con signo; bits: 32 o 40.

        Trunca la magnitud y da la vuelta en 2^64.  Partiendo cada factor en
        dos mitades de 32 bits, los productos parciales caben en una celda.
        """
        e = self.e
        mitad = 1 << 32
        self._magnitudes()
        e.pon('A1', e.QA // mitad)
        e.pon('U', e.QA % mitad)
        e.pon('B1', e.QB // mitad)
        e.pon('V', e.QB % mitad)
        if bits == 32:
            e.pon('QA', e.A1 * e.B1 % mitad * mitad + e.A1 * e.V + e.U * e.B1
                  + e.U * e.V // mitad)
        else:
            alto = 1 << (64 - bits)
            e.pon('T', e.A1 * e.V)
            e.pon('N', e.U * e.B1)
            # las mitades bajas suman menos de 2^34
            e.pon('QA', (e.A1 * e.B1 + e.T // mitad + e.N // mitad) * alto
                  + (e.T % mitad + e.N % mitad + e.U * e.V // mitad)
                  // (1 << (bits - 32)))
        self._pon_signo()

    def producto(self):
        """QA = QA * QB mod 2^64"""
        self.e.pon('QA', self.e.QA * self.e.QB)

    def division(self):
        """QA, QB = QA / QB y su resto, sin signo; entre cero da 0 y QA"""
        e = self.e

        def divide():
            e.pon('U', e.QA % e.QB)
            e.pon('QA', e.QA // e.QB)
            e.pon('QB', e.U)
        e.si(e.QB, divide, lambda: (e.pon('QB', e.QA), e.pon('QA', 0)))

    def cociente_q(self, bits, entre_cero):
        """QA = QA * 2^bits / QB, con signo; trunca la magnitud.

        La división larga avanza todos los bits que caben sobre el divisor;
        con uno de más de 56 bits, de uno en uno.  `bits` es múltiplo de 8.
        """
        e = self.e
        self._magnitudes()

        def divide():
            e.pon('U', e.QA % e.QB)
            e.pon('QA', e.QA // e.QB)
            e.pon('N', bits)

            def avanza(k):
                e.pon('U', e.U * (1 << k))
                e.pon('QA', e.QA * (1 << k) + e.U // e.QB)
                e.pon('U', e.U % e.QB)
                e.pon('N', e.N - k)
            for k in (32, 16, 8):
                e.mientras((e.QB <= 1 << (64 - k)) * (k <= e.N),
                           lambda k=k: avanza(k))

            def bit():
                e.pon('U', e.U * 2)
                e.pon('T', e.QB <= e.U)
                e.pon('QA', e.QA * 2 + e.T)
                e.si(e.T, lambda: e.pon('U', e.U - e.QB))
                e.pon('N', e.N - 1)
            e.mientras(e.N, bit)
        e.si(e.QB, divide, lambda: e.pon('QA', entre_cero))
        self._pon_signo()


    def patron_listo(self, p):
        """BYTE = el sombreado preparado es el del patrón p ('T' o 'F')"""
        e = self.e
        e.pon('BYTE', igual(e.SPH, getattr(e, p + 'PH'))
              * igual(e.SPR, getattr(e, p + 'PR'))
              * igual(e.SPD, getattr(e, p + 'PD')))

    def patron_falta(self):
        """BYTE = hay que buscar el patrón del trazo o rehacer su sombreado"""
        e = self.e
        self.patron_listo('T')
        e.pon('BYTE', igual(e.TPI, 0) + igual(e.TPI, 1) * (1 - e.BYTE))

    # --- anotaciones ---
    def oculta(self):
        """V = si la /F que hay en V pide no enseñarla (Hidden o NoView)"""
        e = self.e
        e.pon('V', 0 < e.V // 2 % 2 + e.V // 32 % 2)

    def _lado(self, j):
        """XM, YM = principio (sesgado) y largo del lado j del /Rect"""
        e = self.e
        for v, k in (('XM', j), ('YM', j + 2)):
            self._cero()
            self._suma(getattr(e, 'AR%dS' % k), getattr(e, 'AR%dM' % k))
            e.pon(v, ex(SESGO) + e.P - e.N)
        e.si(e.YM < e.XM, lambda: (e.pon('T', e.XM), e.pon('XM', e.YM),
                                   e.pon('YM', e.T)))
        e.pon('YM', e.YM - e.XM)

    def borde_empieza(self):
        """Borde de un enlace por defecto: un punto de grosor y negro."""
        e = self.e
        e.pon('ANCHO8', UNO)
        e.pon('ANC', 1)
        e.pon('AB0M', 0)

    def borde(self):
        """OP3..OP0 = el rectángulo que hay que trazar, por dentro del /Rect, y
        AB0..AB2 su color en 0..255.  SIGUE = 0 si no hay nada que trazar."""
        e = self.e
        for j, d, largo in ((0, 'OP3', 'OP1'), (1, 'OP2', 'OP0')):
            self._lado(j)
            e.pon('V', e.ANCHO8)
            e.si(e.YM < e.V, lambda: e.pon('V', e.YM))
            e.pon('P', e.XM + e.V // 2)
            e.pon('N', SESGO)
            self._deja(d)
            e.pon(largo + 'S', 0)
            e.pon(largo + 'M', e.YM - e.V)
        e.pon('SIGUE', (0 < e.ANCHO8) * (0 < e.ANC))
        for i in range(4):
            e.pon('AB%dS' % i, 0)
            c = 'AB%dM' % i
            e.si(ex(UNO) < getattr(e, c), lambda: e.pon(c, UNO))

        def gris():
            for i in (1, 2):
                e.pon('AB%dM' % i, e.AB0M)

        def cmyk():
            for i in range(3):
                c = 'AB%dM' % i
                e.pon('T', getattr(e, c) + e.AB3M)
                e.si(ex(UNO) < e.T, lambda: e.pon('T', UNO))
                e.pon(c, ex(UNO) - e.T)
        e.si(e.ANC < 3, gris)
        e.si(3 < e.ANC, cmyk)
        for i in range(3):
            c = 'AB%dM' % i
            e.pon(c, (getattr(e, c) * 255 + UNO // 2) // UNO)

    def coloca(self):
        """[OP5 .. OP0] = matriz que lleva la caja a su /Rect (12.5.5).

        AB: /BBox, AM: /Matrix, AR: /Rect.  La caja transformada y el /Rect se
        guardan con un sesgo para compararlos sin signo.
        """
        e = self.e
        for k, (x, y) in enumerate(((0, 1), (2, 1), (2, 3), (0, 3))):
            for eje, a, c, t in (('X', 0, 2, 4), ('Y', 1, 3, 5)):
                lo, hi = 'A%s0' % eje, 'A%s1' % eje
                self._cero()
                self._mas('AM%d' % a, 'AB%d' % x)
                self._mas('AM%d' % c, 'AB%d' % y)
                self._suma(getattr(e, 'AM%dS' % t), getattr(e, 'AM%dM' % t))
                e.pon('V2', ex(SESGO) + e.P - e.N)
                if k == 0:
                    e.pon(lo, e.V2)
                    e.pon(hi, e.V2)
                else:
                    e.si(e.V2 < getattr(e, lo), lambda: e.pon(lo, e.V2))
                    e.si(getattr(e, hi) < e.V2, lambda: e.pon(hi, e.V2))
        for i in range(6):
            e.pon('OP%dS' % i, 0)
            e.pon('OP%dM' % i, 0)
        for eje, i, esc, des in (('X', 0, 'OP5', 'OP1'), ('Y', 1, 'OP2', 'OP0')):
            self._lado(i)
            e.pon('XS', e.XM)                       # y dónde empieza
            lo = getattr(e, 'A%s0' % eje)
            e.pon('V', getattr(e, 'A%s1' % eje) - lo)

            def divide():
                e.pon('T', e.YM // e.V)
                e.pon('U', e.YM % e.V * 10000)
                e.pon('YM', e.T * UNO + e.U // e.V * 10000
                      + e.U % e.V * 10000 // e.V)
            # una caja sin ancho no estira; una escala disparatada no pinta
            e.si(e.V, lambda: e.si(
                (e.V < 10 ** 15) * (e.YM // e.V < 10 ** 6), divide,
                lambda: e.pon('YM', 0)), lambda: e.pon('YM', UNO))
            e.pon('YS', 0)
            e.pon(esc + 'M', e.YM)
            # des = principio del /Rect - escala * principio de la caja
            e.pon('V2', e.XS)
            e.pon('XS', 1 - (lo < SESGO))
            e.si(e.XS, lambda: e.pon('XM', lo - SESGO),
                 lambda: e.pon('XM', ex(SESGO) - lo))
            self._cero()
            self._mas('X', 'Y')
            e.pon('P', e.P + e.V2)
            e.pon('N', e.N + SESGO)
            self._deja(des)

    # --- mosaico baldosa a baldosa ---
    def baldosa(self):
        """[OP5 .. OP0] = desplazamiento de la baldosa MOI, MOJ"""
        e = self.e
        for i in range(6):
            e.pon('OP%dS' % i, 0)
            e.pon('OP%dM' % i, UNO if i in (2, 5) else 0)
        for op, i, p in (('OP1', e.MOI, e.MOXS), ('OP0', e.MOJ, e.MOYS)):
            e.pon(op + 'S', i < IB)
            e.si(i < IB, lambda: e.pon('T', IB - i), lambda: e.pon('T', i - IB))
            e.pon('T', e.T * p)
            e.pon(op + 'M', e.T // 65536 * UNO + e.T % 65536 * UNO // 65536)

    def textura_lados(self):
        """OP3..OP0 = x y ancho alto de una caja -> QA y QB, sus lados en 1/256
        de los T de una textura (grupos.py); 0 si no se puede"""
        e = self.e
        e.pon('XM', e.OP1M)
        e.si(e.XM < e.OP0M, lambda: e.pon('XM', e.OP0M))
        e.pon('QS', (1 - e.OP1S) * (1 - e.OP0S) * (0 < e.OP1M) * (0 < e.OP0M)
              * (ex(UNO // 100) < e.XM) * (e.XM < UNO * 10 ** 6))
        for q, lado in (('QA', e.OP1M), ('QB', e.OP0M)):
            e.pon(q, 0)
            e.si(e.QS, lambda: e.pon(q, lado * (T * 256) // e.XM))

    def textura(self):
        """CTM = la que lleva esa caja a T píxeles, a un píxel de la esquina de
        abajo a la izquierda"""
        e = self.e
        e.pon('XM', e.OP1M)
        e.si(e.XM < e.OP0M, lambda: e.pon('XM', e.OP0M))
        for k, o, px, pt in ((0, 'OP3', e.PXW, e.PTW), (1, 'OP2', e.PXH, e.PTH)):
            esc = 'CT%d' % (3 * k)
            for n in (esc, 'CT%d' % (2 - k)):
                e.pon(n + 'S', 0)
                e.pon(n + 'M', 0)
            e.pon(esc + 'M', pt * (T * 10 ** 6) // px * 1000 // (e.XM // 1000))
            self._cero()
            self._producto(o, esc)
            self._suma(1 - getattr(e, o + 'S'), e.T)
            self._suma(0, pt * 10 ** 4 // px)
            self._deja('CT%d' % (4 + k))

    def mosaico_cabe(self):
        """BYTE = se puede empezar otro"""
        e = self.e
        # y que no haya uno pedido y sin empezar
        e.pon('BYTE', (e.MOHON < MOSAICOS) * (1 - igual(e.MOACT, 1)))

    def mosaico_apila(self):
        """Se empieza uno dentro del que hay"""
        e = self.e
        for i in reversed(range(MOSAICOS)):
            for n in APILADAS:
                e.pon(n + str(i),
                      getattr(e, n + str(i - 1) if i else n[:-1]))
        e.pon('MOHON', e.MOHON + 1)

    def mosaico_saca(self):
        """Acaba uno: vuelve el de fuera, si lo hay"""
        e = self.e
        e.pon('MOACT', 0)

        def vuelve():
            e.pon('MOHON', e.MOHON - 1)
            for i in range(MOSAICOS):
                for n in APILADAS:
                    e.pon(n + str(i - 1) if i else n[:-1],
                          getattr(e, n + str(i)))
        e.si(e.MOHON, vuelve)

    def baldosa_sigue(self):
        """BYTE = queda otra baldosa, ya en MOI, MOJ"""
        e = self.e
        e.pon('MOI', e.MOI + 1)
        e.si(e.MOI1 < e.MOI, lambda: (e.pon('MOI', e.MOI0),
                                      e.pon('MOJ', e.MOJ + 1)))
        e.pon('BYTE', e.MOJ <= e.MOJ1)

    def baldosas_fuera(self):
        """Que la siguiente ya no exista"""
        self.e.pon('MOI', self.e.MOI1)
        self.e.pon('MOJ', self.e.MOJ1)

    def mismo_nivel(self):
        self.e.pon('BYTE', igual(self.e.BYTE, self.e.MODEP))

    def grosor_uno(self):
        self.e.pon('ANCHO8', UNO)

    # --- colores de un degradado ---
    def color_nuevo(self):
        """Otro degradado: lo apuntado hasta ahora deja de valer"""
        self.e.pon('TGEN', self.e.TGEN + 1)

    def color_busca(self):
        """QA = t de 0 a 2^32 -> QB = ya se sabe su color (TCR, TCG, TCB); si
        no, QA = la t en la que hay que evaluarlo para apuntarlo."""
        e = self.e
        e.pon('TCI', (e.QA * (TONOS - 1) + (1 << 31)) // (1 << 32))
        e.pon('T', e.lee(e.TCI))
        e.pon('QB', igual(e.T // (1 << 24), e.TGEN))
        e.si(e.QB, lambda: (e.pon('TCR', e.T % 256),
                            e.pon('TCG', e.T // 256 % 256),
                            e.pon('TCB', e.T // 65536 % 256)),
             lambda: e.pon('QA', e.TCI * (1 << 32) // (TONOS - 1)))

    def color_guarda(self):
        e = self.e
        e.escribe(e.TCI, e.TGEN * (1 << 24) + e.TCB * 65536 + e.TCG * 256
                  + e.TCR)

    # --- sombreado radial ---
    # Todo se mide en RH, un divisor que deja |dx|, |dy|, r0 y r1 por debajo de
    # 2^22, y en ejes girados según la línea de centros.  Así el discriminante
    # es (dr*lx + d*r0)^2 - A*ly^2, con A = d^2 - dr^2, y se saca como suma por
    # diferencia, sin restar dos números grandes.
    RUNI = 1 << 30          # uno de los cosenos y tope de la distancia
    RT = 1 << 18            # uno de t

    def _resta64(self, d, a, b):
        """d = a - b, con a y b en complemento a dos"""
        e = self.e
        medio = 1 << 63
        a, b = getattr(e, a), getattr(e, b)
        e.pon('U', a + medio)
        e.pon('V', b + medio)
        e.pon(d + 'S', e.U < e.V)
        e.si(e.U < e.V, lambda: e.pon(d + 'M', e.V - e.U),
             lambda: e.pon(d + 'M', e.U - e.V))

    def _par_sm(self, d, *sumandos):
        """d = suma de (signo, magnitud)"""
        e = self.e
        self._cero()
        for s, m in sumandos:
            self._suma(s, m)
        e.pon(d + 'S', e.P < e.N)
        e.si(e.P < e.N, lambda: e.pon(d + 'M', e.N - e.P),
             lambda: e.pon(d + 'M', e.P - e.N))

    def _raiz(self, d, n, desde):
        """d = raíz entera de la celda n, por Newton desde un valor > 0"""
        e = self.e
        v = getattr(e, n)

        def saca():
            # `desde` puede llevar la raíz anterior: d no se toca antes
            e.pon('U', desde)
            e.pon('U', (e.U + v // e.U) // 2)
            e.pon('V', (e.U + v // e.U) // 2)
            e.mientras(e.V < e.U, lambda: (
                e.pon('U', e.V), e.pon('V', (e.U + v // e.U) // 2)))
            e.pon(d, e.U)
        e.si(v, saca, lambda: e.pon(d, 0))

    def radial_prepara(self):
        """RC0..RC5 = x0 y0 r0 x1 y1 r1 en 1/2^40; REXT0 y REXT1, /Extend."""
        e = self.e
        self._resta64('RLX', 'RC3', 'RC0')
        self._resta64('RLY', 'RC4', 'RC1')
        self._resta64('RDR', 'RC5', 'RC2')
        e.pon('RG', e.RLXM)
        e.si(e.RG < e.RLYM, lambda: e.pon('RG', e.RLYM))
        e.pon('T', e.RG // self.RUNI + 1)
        for c in 'XY':
            e.pon('RP%sM' % c, getattr(e, 'RL%sM' % c) // e.T)
        e.pon('S', e.RPXM * e.RPXM + e.RPYM * e.RPYM)
        self._raiz('RD', 'S', 1 << 32)
        # cosenos de la línea de centros; si no la hay vale cualquiera
        e.pon('RUXS', e.RLXS)
        e.pon('RUYS', e.RLYS)
        e.si(e.RD, lambda: (e.pon('RUXM', e.RPXM * self.RUNI // e.RD),
                            e.pon('RUYM', e.RPYM * self.RUNI // e.RD)),
             lambda: (e.pon('RUXM', self.RUNI), e.pon('RUYM', 0)))
        for n in ('RC2', 'RC5'):
            e.si(e.RG < getattr(e, n), lambda: e.pon('RG', getattr(e, n)))
        e.pon('RH', e.RG // (1 << 22) + 1)
        e.pon('RD', e.RD * e.T // e.RH)
        e.pon('RR', e.RC2 // e.RH)
        e.pon('RDRM', e.RDRM // e.RH)
        self._par_sm('RT', (ex(0), e.RD * e.RD), (ex(1), e.RDRM * e.RDRM))
        e.pon('RAS', e.RTS)
        e.pon('RA', e.RTM)
        e.pon('S', e.RA * (1 << 18))
        self._raiz('RE', 'S', 1 << 32)
        e.pon('RRAIZ', 1)
        # concéntricos: basta la distancia al centro
        e.pon('RCONC', (e.RLXM + e.RLYM < 1) * (0 < e.RDRM))

    def _radial_raiz(self, num, den, signo):
        """Prueba t = num / den: vale si el radio no es negativo y /Extend"""
        e = self.e
        e.pon('RTS', signo)
        e.pon('T', num // den)
        e.si(e.T < 1 << 20,
             lambda: e.pon('RTM', e.T * self.RT + num % den * self.RT // den),
             lambda: e.pon('RTM', self.RT << 20))
        # r0 + t dr
        self._cero()
        self._suma(ex(0), e.RR * self.RT)
        self._suma((e.RTS + e.RDRS) % 2, e.RTM * e.RDRM)

        e.si(e.N <= e.P, self._radial_t)

    def _radial_t(self):
        """RHAY = t (RTS, RTM), corrido 2^60, si es mayor y /Extend lo deja"""
        e = self.e
        # en complemento a dos corrido, para comparar las dos raíces
        e.pon('U', 1 << 60)
        e.si(e.RTS, lambda: e.pon('U', e.U - e.RTM),
             lambda: e.pon('U', e.U + e.RTM))
        e.pon('V', 1)
        e.si(e.U < 1 << 60, lambda: e.pon('V', e.REXT0))
        e.si(ex((1 << 60) + self.RT) < e.U, lambda: e.pon('V', e.REXT1))
        e.si(e.V * (e.RHAY < e.U), lambda: e.pon('RHAY', e.U))

    def radial(self):
        """QA, QB = punto en 1/2^40 -> QB = se pinta, QA = t de 0 a 2^32.

        De los círculos que pasan por el punto manda el de t mayor.
        """
        e = self.e
        self._resta64('RPX', 'QA', 'RC0')
        self._resta64('RPY', 'QB', 'RC1')
        e.pon('RG', e.RPXM)
        e.si(e.RG < e.RPYM, lambda: e.pon('RG', e.RPYM))
        # más allá de 256 veces el tamaño del sombreado solo importa la dirección
        e.pon('T', e.RH)
        e.si(e.RH < e.RG // self.RUNI + 1,
             lambda: e.pon('T', e.RG // self.RUNI + 1))
        for c in 'XY':
            e.pon('RP%sM' % c, getattr(e, 'RP%sM' % c) // e.T)
        e.pon('RHAY', 0)

        def concentricos():
            e.pon('S', e.RPXM * e.RPXM + e.RPYM * e.RPYM)
            self._raiz('RRAIZ', 'S', e.RRAIZ + 1)
            e.si(e.RRAIZ < e.RR, lambda: e.pon('RTM', e.RR - e.RRAIZ),
                 lambda: e.pon('RTM', e.RRAIZ - e.RR))
            e.pon('RTS', ((e.RRAIZ < e.RR) + e.RDRS) % 2)
            e.pon('RTM', e.RTM * self.RT // e.RDRM)
            self._radial_t()

        def general():
            self._par_sm('RLX', ((e.RPXS + e.RUXS) % 2, e.RPXM * e.RUXM),
                         ((e.RPYS + e.RUYS) % 2, e.RPYM * e.RUYM))
            self._par_sm('RLY', ((e.RPYS + e.RUXS) % 2, e.RPYM * e.RUXM),
                         ((e.RPXS + e.RUYS + 1) % 2, e.RPXM * e.RUYM))
            e.pon('RLXM', e.RLXM // self.RUNI)
            e.pon('RLYM', e.RLYM // self.RUNI)
            self._par_sm('RX', ((e.RLXS + e.RDRS) % 2, e.RLXM * e.RDRM),
                         (ex(0), e.RD * e.RR))
            self._par_sm('RB', (e.RLXS, e.RLXM * e.RD), (e.RDRS, e.RR * e.RDRM))
            # mitades del discriminante, hasta 2^31
            e.pon('RF', e.RE * (e.RLYM // 512) + e.RE * (e.RLYM % 512) // 512)
            e.pon('RG', e.RXM)
            e.si(e.RG < e.RF, lambda: e.pon('RG', e.RF))
            e.pon('RG', e.RG // (1 << 31) + 1)
            e.pon('A1', e.RXM // e.RG)
            e.pon('B1', e.RF // e.RG)
            e.pon('RF', 1)
            e.si(e.RAS, lambda: e.pon('S', e.A1 * e.A1 + e.B1 * e.B1),
                 lambda: e.si(e.A1 < e.B1, lambda: e.pon('RF', 0),
                              lambda: e.pon('S', (e.A1 - e.B1) * (e.A1 + e.B1))))

            def corta():
                # raíces q / A y C / q, con q = B + signo(B) * raíz
                self._raiz('RRAIZ', 'S', e.RRAIZ + 1)
                e.pon('RQM', e.RBM + e.RRAIZ * e.RG)
                self._par_sm('RC', (ex(0), e.RLXM * e.RLXM + e.RLYM * e.RLYM),
                             (ex(1), e.RR * e.RR))
                e.si(e.RA, lambda: self._radial_raiz(e.RQM, e.RA,
                                                     (e.RBS + e.RAS) % 2))
                e.pon('RG', e.RQM // (1 << 44) + 1)
                e.pon('RQM', e.RQM // e.RG)
                e.pon('RCM', e.RCM // e.RG)
                e.si(e.RQM, lambda: self._radial_raiz(e.RCM, e.RQM,
                                                      (e.RCS + e.RBS) % 2))
            e.si(e.RF, corta)
        e.si(e.RCONC, concentricos, general)
        e.pon('QB', 0)

        def pinta():
            e.pon('QB', 1)
            e.pon('QA', 0)
            e.si(ex(1 << 60) < e.RHAY,
                 lambda: e.pon('QA', e.RHAY - (1 << 60)))
            e.si(ex(self.RT) < e.QA, lambda: e.pon('QA', self.RT))
            e.pon('QA', e.QA * (1 << 14))
        e.si(e.RHAY, pinta)
    # --- matriz ---
    def compone(self):
        """NW0..NW5 = [OP5 .. OP0] x CTM"""
        e = self.e
        for i, (f, c) in enumerate(((0, 0), (0, 1), (1, 0), (1, 1),
                                    (2, 0), (2, 1))):
            self._cero()
            self._mas('OP%d' % (5 - 2 * f), 'CT%d' % c)
            self._mas('OP%d' % (4 - 2 * f), 'CT%d' % (2 + c))
            if f == 2:
                self._suma(getattr(e, 'CT%dS' % (4 + c)),
                           getattr(e, 'CT%dM' % (4 + c)))
            self._deja('NW%d' % i)

    def concatena(self):
        """CTM = [OP5 .. OP0] x CTM"""
        e = self.e
        self.compone()
        for i in range(6):
            for c in 'SM':
                e.pon('CT%d%s' % (i, c), getattr(e, 'NW%d%s' % (i, c)))

    # --- texto ---
    def _matriz(self, d, o):
        """matriz d = matriz o; cada una, función de (i, 'S' o 'M')"""
        for i in range(6):
            for c in 'SM':
                self.e.pon(d(i, c), getattr(self.e, o(i, c)))

    def texto_bt(self):
        """BT: Tm y Tlm, la identidad"""
        for m in 'TL':
            for i in range(6):
                self.e.pon('M%s%dS' % (m, i), 0)
                self.e.pon('M%s%dM' % (m, i), UNO * (i in (0, 3)))

    def texto_tm(self):
        for m in 'TL':
            self._matriz(lambda i, c: 'M%s%d%s' % (m, i, c),
                         lambda i, c: 'OP%d%s' % (5 - i, c))

    def _traslada(self, m, x, y):
        """matriz m = T(x, y) * m"""
        for k in (0, 1):
            self._cero()
            self._mas(x, 'M%s%d' % (m, k))
            self._mas(y, 'M%s%d' % (m, 2 + k))
            d = 'M%s%d' % (m, 4 + k)
            self._suma(getattr(self.e, d + 'S'), getattr(self.e, d + 'M'))
            self._deja(d)

    def texto_td(self):
        """Td con OP1 y OP0"""
        self._traslada('L', 'OP1', 'OP0')
        self._matriz(lambda i, c: 'MT%d%s' % (i, c),
                     lambda i, c: 'ML%d%s' % (i, c))

    def texto_salta(self):
        """T*: el interlineado viene en OP0"""
        e = self.e
        self.interlinea()
        e.pon('OP0S', e.S)
        e.pon('OP1S', 0)
        e.pon('OP1M', 0)
        self.texto_td()

    def interlinea(self):
        """S = signo de -OP0"""
        self.e.pon('S', (1 - self.e.OP0S) * (0 < self.e.OP0M))

    def centesimo(self):
        """OP0 / 100"""
        self.e.pon('OP0M', (self.e.OP0M + 50) // 100)

    def _avanza_x(self):
        """Tm avanza X, que aún no lleva la escala horizontal (NW1)"""
        e = self.e
        self._cero()
        self._mas('X', 'NW1')
        self._deja('X')
        e.pon('YS', 0)
        e.pon('YM', 0)
        self._traslada('T', 'X', 'Y')

    def texto_avanza(self):
        """Tm tras un código: em en U (1/65536) o, si es 0, en V (1/256), con
        signo XS; NW0..NW3 = cuerpo, escala, Tc y Tw (0 si no es espacio)"""
        e = self.e
        e.si(e.U, lambda: e.pon('XM', e.U * UNO // 65536),
             lambda: e.pon('XM', e.V * Q8))
        self._cero()
        self._mas('X', 'NW0')
        for n in ('NW2', 'NW3'):
            self._suma(getattr(e, n + 'S'), getattr(e, n + 'M'))
        self._deja('X')
        self._avanza_x()

    def texto_ajusta(self):
        """Número de un TJ, en OP0: milésimas de em hacia atrás"""
        e = self.e
        self._cero()
        self._mas('OP0', 'NW0')
        self._deja('X')
        e.pon('XM', (e.XM + 500) // 1000)
        e.pon('XS', (1 - e.XS) * (0 < e.XM))
        self._avanza_x()

    def texto_baja(self):
        """Escritura vertical: Tm se mueve w1y (YS, YM, en milésimas de em)
        por el cuerpo (NW0), más Tc (NW2) y Tw (NW3)"""
        e = self.e
        e.pon('YM', e.YM * (UNO // 1000))
        self._cero()
        self._mas('Y', 'NW0')
        self._suma(e.NW2S, e.NW2M)
        self._suma(e.NW3S, e.NW3M)
        self._deja('Y')
        e.pon('XS', 0)
        e.pon('XM', 0)
        self._traslada('T', 'X', 'Y')

    def ajusta_vertical(self):
        """Número de un TJ en vertical: OP0 milésimas de em hacia abajo"""
        e = self.e
        self._cero()
        self._mas('OP0', 'NW0')
        self._deja('Y')
        e.pon('YM', (e.YM + 500) // 1000)
        e.pon('YS', (1 - e.YS) * (0 < e.YM))
        e.pon('XS', 0)
        e.pon('XM', 0)
        self._traslada('T', 'X', 'Y')

    def glifo_vertical(self):
        """El origen del glifo, menos el vector de posición (X, Y, en
        milésimas de em) por el cuerpo (NW0) y Tz (NW1)"""
        e = self.e
        for v in 'XY':
            e.pon(v + 'M', getattr(e, v + 'M') * (UNO // 1000))
            for f in ('NW0', 'NW1')[:1 + (v == 'X')]:
                self._cero()
                self._mas(v, f)
                self._deja(v)
            e.pon(v + 'S', (1 - getattr(e, v + 'S')) * (0 < getattr(e, v + 'M')))
        self._traslada('G', 'X', 'Y')

    def apunta_glifo(self):
        self._matriz(lambda i, c: 'MG%d%s' % (i, c),
                     lambda i, c: 'MT%d%s' % (i, c))

    def glifo_q8(self):
        """NW0..NW5 = Tm del glifo en 1/256, y OP2..OP0 también"""
        e = self.e
        for d, o in [('NW%d' % i, 'MG%d' % i) for i in range(6)] + [
                ('OP%d' % i, 'OP%d' % i) for i in range(3)]:
            e.pon(d + 'S', getattr(e, o + 'S'))
            e.pon(d + 'M', (getattr(e, o + 'M') + Q8 // 2) // Q8)

    def pone_glifo(self):
        """OP5..OP0 = Tm del glifo"""
        self._matriz(lambda i, c: 'OP%d%s' % (5 - i, c),
                     lambda i, c: 'MG%d%s' % (i, c))

    def cuerpo(self):
        """OP5..OP0 = [OP2*OP1 0 0 OP1 0 OP0]: escala, cuerpo y elevación"""
        e = self.e
        self._cero()
        self._mas('OP2', 'OP1')
        self._deja('OP5')
        for c in 'SM':
            e.pon('OP2' + c, getattr(e, 'OP1' + c))
            for i in (4, 3, 1):
                e.pon('OP%d%s' % (i, c), 0)

    def glifo(self):
        """NW0..NW5 = [OP5 0 0 OP2 0 OP0] x NW en 1/256 px, con Y hacia abajo.

        Lo de la izquierda lo deja `cuerpo`, y NW es la matriz del texto ya
        compuesta con la CTM.
        """
        e = self.e
        for k in (0, 1):
            self._cero()
            self._mas('OP0', 'NW%d' % (2 + k))
            self._suma(getattr(e, 'NW%dS' % (4 + k)), getattr(e, 'NW%dM' % (4 + k)))
            self._deja('NW%d' % (4 + k))
            for d, i in (('OP5', k), ('OP2', 2 + k)):
                self._cero()
                self._mas(d, 'NW%d' % i)
                self._deja('NW%d' % i)
        # una letra diminuta, 256 veces más fina: GLZ (ver letras.py)
        e.pon('GLZ', 1)
        for i in range(4):
            e.si(ex(DIMINUTA) * (e.PTH if i % 2 else e.PTW) < getattr(e, 'NW%dM' % i)
                 * (e.PXH if i % 2 else e.PXW), lambda: e.pon('GLZ', 0))
        for i in range(6):
            m, sg = 'NW%dM' % i, 'NW%dS' % i
            px, pt = ((e.PXH, e.PTH) if i % 2 else (e.PXW, e.PTW))
            e.si(ex(UNO * 100000) < getattr(e, m),
                 lambda: e.pon(m, UNO * 100000))
            fino = e.GLZ * 255 + 1 if i < 4 else 1
            e.pon('T', (getattr(e, m) * px * 256 * fino + pt * 5000) // (pt * 10000))
            e.si(ex(LEJOS) < e.T, lambda: e.pon('T', LEJOS))
            if i == 5:
                self._cero()
                e.pon('P', px * 256)
                self._suma(1 - getattr(e, sg), e.T)
                self._deja('NW5')
            else:
                e.pon(m, e.T)
                e.pon(sg, (1 - getattr(e, sg) if i % 2 else getattr(e, sg))
                      * (0 < e.T))

    def de_tiras(self):
        """OP0..OP5 venían en 1/10^4"""
        e = self.e
        for i in range(6):
            e.pon('OP%dM' % i, getattr(e, 'OP%dM' % i) * 10000)

    def pone_ctm(self):
        """CTM = [OP5 .. OP0]"""
        e = self.e
        for i in range(6):
            for c in 'SM':
                e.pon('CT%d%s' % (i, c), getattr(e, 'OP%d%s' % (5 - i, c)))

    def avance_tipo3(self):
        """U, V = XM (ancho del glifo) * YM (a de /FontMatrix) en 1/65536 y
        en 1/256; los dos vienen en 1/10^8"""
        e = self.e
        self._producto('X', 'Y')
        e.si(ex(UNO * 10 ** 6) < e.T, lambda: e.pon('T', UNO * 10 ** 6))
        e.pon('U', (e.T * 65536 + UNO // 2) // UNO)
        e.pon('V', e.U // 256)

    def tiras(self):
        """NW0..NW5 = CTM redondeada a 1/10^4, y NW6 el grosor"""
        e = self.e
        e.pon('NW6S', 0)
        e.pon('NW6M', (e.ANCHO8 + 5000) // 10000)
        for i in range(6):
            m = 'NW%dM' % i
            e.pon(m, (getattr(e, 'CT%dM' % i) + 5000) // 10000)
            e.pon('NW%dS' % i, getattr(e, 'CT%dS' % i) * (0 < getattr(e, m)))

    def tira(self, i):
        """TIS, TI0..TI11 = las cifras de NW<i>, como en digitos.py"""
        e = self.e
        e.pon('TIS', getattr(e, 'NW%dS' % i))
        e.pon('V', getattr(e, 'NW%dM' % i))
        e.si(ex(10 ** 12 - 1) < e.V, lambda: e.pon('V', 10 ** 12 - 1))
        for k in range(12):
            e.pon('TI%d' % k, e.V % 10)
            e.pon('V', e.V // 10)

    # --- grosor ---
    def inicia(self):
        self.numero()
        self.e.pon('ANCHO8', UNO)
        self.texto_bt()

    def grosor(self):
        self.e.pon('ANCHO8', self.e.OP0M)

    def a_byte(self, i):
        """BYTE = el operando i (0 es el último), de 0 a 1, en 0..255"""
        e = self.e
        e.pon('BYTE', 0)
        m = getattr(e, 'OP%dM' % i)
        e.si(1 - getattr(e, 'OP%dS' % i),
             lambda: e.si(m < UNO,
                          lambda: e.pon('BYTE', (m * 255 + UNO // 2) // UNO),
                          lambda: e.pon('BYTE', 255)))

    def pagina_en_puntos(self):
        """PTW y PTH venían en puntos enteros"""
        self.e.pon('PTW', self.e.PTW * 10000)
        self.e.pon('PTH', self.e.PTH * 10000)

    # --- puntos ---
    def _a_pixel(self, d):
        """d = punto de usuario (X, Y) en 1/256 px, con Y hacia abajo"""
        e = self.e
        for c, k, px, pt in (('X', 0, e.PXW, e.PTW), ('Y', 1, e.PXH, e.PTH)):
            self._cero()
            self._mas('X', 'CT%d' % k)
            self._mas('Y', 'CT%d' % (2 + k))
            self._suma(getattr(e, 'CT%dS' % (4 + k)), getattr(e, 'CT%dM' % (4 + k)))
            self._deja('NW0')
            # más de 10^5 puntos ya es fuera de cualquier página
            e.si(ex(UNO * 100000) < e.NW0M, lambda: e.pon('NW0M', UNO * 100000))
            e.pon('T', (e.NW0M * px * 256 + pt * 5000) // (pt * 10000))
            e.si(ex(LEJOS) < e.T, lambda: e.pon('T', LEJOS))
            if c == 'X':
                e.pon(d + 'XS', e.NW0S * (0 < e.T))
                e.pon(d + 'XM', e.T)
            else:
                self._cero()
                e.pon('P', px * 256)
                self._suma(1 - e.NW0S, e.T)
                self._deja(d + 'Y')

    def _punto(self, d):
        """Lo mismo, y además empaquetado"""
        e = self.e
        self._a_pixel(d)
        e.pon('PAQ' + d, (getattr(e, d + 'YM') * 2 + getattr(e, d + 'YS'))
              * PAQUETE + getattr(e, d + 'XM') * 2 + getattr(e, d + 'XS'))

    def _pon(self, d, *sumandos):
        """d = suma de operandos; cada uno, nombre"""
        e = self.e
        self._cero()
        for s in sumandos:
            self._suma(getattr(e, s + 'S'), getattr(e, s + 'M'))
        self._deja(d)

    def _par(self, d, x, y):
        self._pon('X', *x)
        self._pon('Y', *y)
        self._punto(d)

    def _actual(self):
        for c, o in (('X', 'OP1'), ('Y', 'OP0')):
            for k in 'SM':
                self.e.pon('CU' + c + k, getattr(self.e, o + k))

    def uno(self):
        """m, l: M = (OP1, OP0)"""
        self._par('M', ['OP1'], ['OP0'])
        self._actual()

    def horizontal(self):
        """M = (OP0, y actual)"""
        self._par('M', ['OP0'], ['CUY'])
        for k in 'SM':
            self.e.pon('CUX' + k, getattr(self.e, 'OP0' + k))

    def vertical(self):
        """M = (x actual, OP0)"""
        self._par('M', ['CUX'], ['OP0'])
        for k in 'SM':
            self.e.pon('CUY' + k, getattr(self.e, 'OP0' + k))

    def dos(self):
        """v, y: el otro control va en M y en N, y el final en O"""
        e = self.e
        self._par('M', ['OP3'], ['OP2'])
        self._par('O', ['OP1'], ['OP0'])
        e.pon('PAQN', e.PAQM)
        # y: el segundo control es el final
        e.si(igual(e.OPC, 4), lambda: e.pon('PAQN', e.PAQO))
        self._actual()

    def tres(self):
        """c: M, N y O"""
        self._par('M', ['OP5'], ['OP4'])
        self._par('N', ['OP3'], ['OP2'])
        self._par('O', ['OP1'], ['OP0'])
        self._actual()

    def rectangulo(self):
        """re: tres esquinas seguidas"""
        for c, o in (('X', 'OP3'), ('Y', 'OP2')):
            for k in 'SM':
                self.e.pon('CU' + c + k, getattr(self.e, o + k))
        self._par('M', ['OP3'], ['OP2'])
        self._par('N', ['OP3', 'OP1'], ['OP2'])
        self._par('O', ['OP3', 'OP1'], ['OP2', 'OP0'])

    def ctm_q40(self, i):
        """QA = el número i de la CTM con 40 bits de fracción, en complemento a dos"""
        e = self.e
        m = getattr(e, 'CT%dM' % i)
        e.pon('QA', m // UNO % (1 << 23) * (1 << 40)
              + m % UNO * (1 << 36) // UNO * 16)
        e.si(getattr(e, 'CT%dS' % i),
             lambda: e.pon('QA', ex((1 << 64) - 1) - e.QA + 1))

    def cuadro(self):
        """Do: M, N y O = (0, 0), (1, 0) y (0, 1), las esquinas de una imagen"""
        e = self.e
        for d, x, y in (('M', 0, 0), ('N', 1, 0), ('O', 0, 1)):
            for c, v in (('X', x), ('Y', y)):
                e.pon(c + 'S', 0)
                e.pon(c + 'M', v * UNO)
            self._punto(d)

    def caja(self):
        """OP3..OP0 = x0 y0 x1 y1 -> x y ancho alto"""
        e = self.e
        for a, b in (('OP1', 'OP3'), ('OP0', 'OP2')):
            self._cero()
            self._suma(getattr(e, a + 'S'), getattr(e, a + 'M'))
            self._suma(1 - getattr(e, b + 'S'), getattr(e, b + 'M'))
            self._deja(a)

    def ancho(self):
        """ANCHO = grosor * raíz del |determinante|, en 1/256 px"""
        e = self.e
        # raíz en 1/10^8.  Si la matriz es pequeña el producto sale exacto en
        # 1/10^16; si no, el determinante va en 1/10^8 y la raíz en 1/10^4
        e.pon('V', 1)
        for i in range(4):
            e.si(ex(2 * 10 ** 9) < getattr(e, 'CT%dM' % i), lambda: e.pon('V', 0))
        self._cero()

        def exacto():
            for a, b, s in (('CT0', 'CT3', 0), ('CT1', 'CT2', 1)):
                self._suma((getattr(e, a + 'S') + getattr(e, b + 'S') + s) % 2,
                           getattr(e, a + 'M') * getattr(e, b + 'M'))

        def grande():
            self._mas('CT0', 'CT3')
            self._producto('CT1', 'CT2')
            self._suma(1 - (e.CT1S + e.CT2S) % 2, e.T)
        e.si(e.V, exacto, grande)
        e.si(e.P < e.N, lambda: e.pon('V2', e.N - e.P),
             lambda: e.pon('V2', e.P - e.N))
        e.pon('R', e.V2)
        e.pon('SIGUE', 0 < e.V2)

        def paso():
            e.pon('T', (e.R + e.V2 // e.R) // 2)
            e.pon('SIGUE', e.T < e.R)
            e.si(e.SIGUE, lambda: e.pon('R', e.T))
        e.mientras(e.SIGUE, paso)
        e.si(1 - e.V, lambda: e.pon('R', e.R * 10000))
        e.pon('RAIZ', e.R)
        e.pon('XM', e.R)
        e.pon('YM', e.ANCHO8)
        self._producto('X', 'Y')
        # 1000 px de grosor ya lo tapan todo
        e.si(ex(UNO * 100000) < e.T, lambda: e.pon('T', UNO * 100000))
        e.pon('ANCHO', (e.T * e.PXW * 256 + e.PTW * 5000) // (e.PTW * 10000))
        # finísimo no es lo mismo que cero
        e.si((0 < e.T) * igual(e.ANCHO, 0), lambda: e.pon('ANCHO', 1))

    def forma(self):
        """FORA, FORB = a b y c d entre RAIZ, en 1/4096, si la matriz deforma.

        Con giro, reflejo y escala uniforme quedan a cero: las longitudes en
        pantalla son las de usuario por RAIZ.  Cada celda lleva dos valores
        (|v| * 2 + signo), el primero multiplicado por FORMA.
        """
        e = self.e
        e.pon('FORA', 0)
        e.pon('FORB', 0)

        def mide():
            for i in range(4):
                d, m = 'NW%dM' % i, getattr(e, 'CT%dM' % i)
                e.si(ex(1 << 24) < e.RAIZ,
                     lambda: e.pon(d, m // (e.RAIZ // 4096)),
                     lambda: e.pon(d, m * 4096 // e.RAIZ))
                e.si(ex(FORMA // 2 - 1) < getattr(e, d),
                     lambda: e.pon(d, FORMA // 2 - 1))
            # 1 si se apartan: |a| de |d|, |b| de |c|, o las columnas no son
            # perpendiculares (a*d y b*c con el mismo signo)
            e.pon('V', 0)
            for a, b in ((0, 3), (1, 2)):
                x, y = getattr(e, 'NW%dM' % a), getattr(e, 'NW%dM' % b)
                e.si((x + 8 < y) + (y + 8 < x), lambda: e.pon('V', 1))
            e.si((8 < e.NW0M) * (8 < e.NW1M)
                 * igual((e.CT0S + e.CT3S) % 2, (e.CT1S + e.CT2S) % 2),
                 lambda: e.pon('V', 1))

            def pone():
                for d, i, j in (('FORA', 0, 1), ('FORB', 2, 3)):
                    e.pon(d, (getattr(e, 'NW%dM' % i) * 2
                              + getattr(e, 'CT%dS' % i)) * FORMA
                          + getattr(e, 'NW%dM' % j) * 2
                          + getattr(e, 'CT%dS' % j))
            e.si(e.V, pone)
        e.si(e.RAIZ, mide)
