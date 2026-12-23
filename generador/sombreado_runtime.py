"""Ejecucion runtime BF de sombreados Type 1 con funcion Type 4 por pixel.

Aporta al lector (operador `sh`) la lectura del diccionario /Shading y de la
funcion Type 4 en tiempo de ejecucion (stream Flate o plano, /Length directo
o indirecto), la compilacion del texto PostScript a un bytecode de celdas en
la zona libre de la arena tras el PDF, y un interprete de pila con aritmetica
de coma fija Q16.32 (rango +-2^31, resolucion 2^-32) para evaluar el color de
cada pixel dentro del dominio, /BBox, /Matrix y clip actuales.

Operadores: aritmeticos (add sub mul div idiv mod neg abs sqrt), trigonometricos
(sin cos atan), exponenciacion/logaritmo (exp ln log), truncamiento/redondeo
(ceiling floor round truncate cvi cvr), comparaciones, logicos y bit a bit
(and or not xor bitshift), pila (dup exch pop copy index roll count clear),
control (if ifelse repeat for forall loop exit), procedimientos, booleanos y
arrays/strings basicos (array string length get put forall).

Solo Brainfuck estandar; los accesos dinamicos y las operaciones de
desplazamiento/comparacion/resta usan los intrinsicos con caida lenta ya
empleados por el lector (indice.py / inflate.py).
"""

import math
import indice
import inflate

# Celdas propias del subsistema (se reservan en pdfparse.Parser.definir_celdas).
NOMBRES = (
    ['SH_OFF', 'SH_TXT0', 'SH_TXTPOS', 'SH_TXTEND', 'SH_PROG0',
     'SH_PC', 'SH_PLEN', 'SH_ABORT', 'SH_OK', 'SH_LEN', 'SH_SPOS',
     'SH_FLATE', 'SH_TYPE', 'SH_COMP', 'SH_FTYPE', 'SH_FOUND', 'SH_POS',
     'SH_C', 'SH_OP', 'SH_OPID', 'SH_SP', 'SH_CSP']
    + ['SH_MAT%d' % i for i in range(6)]
    + ['SH_DOM%d' % i for i in range(4)]
    + ['SH_BB%d' % i for i in range(4)] + ['SH_HASBB']
    + ['SH_INV%d' % i for i in range(6)]
    + ['SH_U', 'SH_V', 'SH_U0', 'SH_V0']
    + ['SH_UX0', 'SH_UX1', 'SH_VY0', 'SH_VY1']
    + ['SH_ACT', 'SH_R', 'SH_G', 'SH_B']
    + ['SH_Z%d' % i for i in range(9)]
    + ['SH_W%d' % i for i in range(16)]
    + ['SH_K63', 'SH_KQ1', 'SH_KQ255', 'SH_KDEG', 'SH_KPI', 'SH_KHALF',
       'SH_KQ2', 'SH_KQ3', 'SH_KQ180', 'SH_KQ0', 'SH_KH16',
       'SH_K255', 'SH_K48', 'SH_K58', 'SH_K6', 'SH_AT0', 'SH_AT1', 'SH_AT2', 'SH_AT3']
    + ['SH_TB%d' % i for i in range(16)]
    + ['SH_V%d' % i for i in range(8)]
    + ['SH_KBIAS']
    + ['SH_D%d' % i for i in range(4)] + ['SH_L0', 'SH_L1']
    + ['SH_DISP%d' % i for i in range(5)] + ['SH_K16', 'SH_KOPL']
    + ['SH_P%d' % i for i in range(6)] + ['SH_CF%d' % i for i in range(32)]
    + ['SH_S0', 'SH_S1', 'SH_S2', 'SH_S3', 'SH_S4', 'SH_S5', 'SH_S6', 'SH_S7']
    + ['SH_PASOS', 'SH_HEAP', 'SH_CTE', 'SH_CONST']
    + ['SH_CX0', 'SH_CY0', 'SH_CX1', 'SH_CY1']
    + ['SH_M%d' % i for i in range(16)]
    + ['SH_X%d' % i for i in range(8)]
    + ['SH_Y%d' % i for i in range(4)]
    + ['SH_SEL0', 'SH_SEL1', 'SH_OUTER', 'SH_CTMP', 'SH_NLIT']
    + ['SH_KPILA', 'SH_KMARCOS', 'SH_KLLAVES', 'SH_K9',
       'SH_KQ45', 'SH_KQ90', 'SH_KQ270', 'SH_KQ360',
       'SH_KTAN22', 'SH_KRAD2DEG', 'SH_KINVLN2', 'SH_KLN2',
       'SH_KINVLN10']
    # Sombreados generales Type 2/3, funciones 0/2/3, CMYK y patrones Type 2.
    + ['SH_EXT0', 'SH_EXT1']
    + ['SH_COORD%d' % i for i in range(6)]
    + ['SH_G%d' % i for i in range(16)]
    + ['SH_PATMAT%d' % i for i in range(6)]
    + ['SH_REC', 'SH_RECMAIN', 'SH_ALLOC', 'SH_NOUT', 'SH_DEPTH',
       'SH_FX', 'SH_T', 'SH_UB', 'SH_VB', 'SH_DOMQ0', 'SH_DOMQ1',
       'SH_PATRON', 'SH_P6', 'SH_P7', 'SH_P8', 'SH_KQ4']
)

# Cabecera reservada al inicio de la zona de trabajo (celdas tras PDF_BASE):
#   0..15    pila de llaves abiertas (indices de bytecode)
#   16..79   pila de datos: 32 ranuras x (tag, valor)
#   80..335  pila de marcos de llamada: 32 x 8 campos
#   336..383 temporales
MAX_PILA = 32
MAX_MARCOS = 32
FRAME_CELDAS = 8
MAX_LLAVES = 16
PILA_LLAVES = 0
PILA_DATOS = 16
PILA_MARCOS = PILA_DATOS + 2 * MAX_PILA       # 80
CABECERA = PILA_MARCOS + FRAME_CELDAS * MAX_MARCOS + 16  # 368 -> 384
CABECERA = ((CABECERA + 15) // 16) * 16
PILA_PROF = MAX_LLAVES
# Zona de trabajo tras SH_OFF (relativa a PDF_BASE), tras la cabecera de la VM:
#   384..1151   registros de funcion (8 x 96 celdas)
#   1152..1159  pila de registros Type 3 durante la evaluacion
#   1160..1175  cola de trabajo del parser (posiciones, registros)
#   1176..1177  contadores de la cola
#   1184..1215  temporales del parser de funciones
#   1216..1219  buffer de salida de componentes (Q16.32)
REC_BASE = 384
MAXFUNC = 8
STRIDE = 96
FSTACK = 1152
WL_POS = 1160
WL_REC = 1168
WL_N = 1176
WL_I = 1177
WTMP = 1184
OUTBUF = 1216
CABECERA = 1280
# Campos del registro de funcion (Q16.32 o enteros).
R_TYPE = 0
R_NOUT = 1
R_D0 = 2
R_D1 = 3
R_RANGE = 4
R_C0 = 12
R_C1 = 16
R_N = 20
R_SIZE = 21
R_BPS = 22
R_ENC0 = 23
R_ENC1 = 24
R_DECODE = 25
R_DATA = 33
R_K = 35
R_BOUNDS = 36
R_ENCODE = 44
R_SUBS = 60
R_PROG = 68
R_PLEN = 69
R_HEAP = 70

# Tags de valores de la pila de datos (PostScript calculadora).
TAG_NUM = 0
TAG_PROC = 1
TAG_BOOL = 2
TAG_ARRAY = 3
TAG_STR = 4

# Limite de instrucciones ejecutadas por evaluacion (protege de bucles
# infinitos en PDFs hostiles; el presupuesto se reinicia en cada pixel).
MAX_PASOS = 20000
# Tamano maximo de un array o string creado en runtime (en elementos).
MAX_HEAP = 1 << 16

# Limite superior de la zona libre (relativo a PDF_BASE): inicio de XRBUF.
# Se deriva de los constantes del parser (PDF_MAX + AUX_MAX + 64) para no
# quedar acoplado a un tamano concreto si cambia el layout de la arena.
try:
    import pdfparse as _pp
    ZONA_MAX = _pp.XRBUF_BASE - _pp.PDF_BASE
except Exception:
    ZONA_MAX = 4_770_000 + 131_072 + 64

# Base del heap de arrays/strings de las funciones Type 4: zona reservada
# en la parte alta de la zona libre para que no choque con registros,
# bytecode ni tablas de muestras, que crecen desde abajo.
HEAP_GLOBAL = max(0, ZONA_MAX - MAX_HEAP - 4096)

# Aritmetica de funciones: Q16.32 en celdas de 64 bits con signo
# (rango +-2^31, resolucion 2^-32 ~ 2,3e-10).  Q20.40 para coordenadas.
FBITS = 32
UNO32 = 1 << FBITS
# Q16.16 y Q20.40 (compatibilidad de nombres historicos)

def _zona_max():
    return ZONA_MAX

F16 = 16
UNO16 = 1 << 16
F40 = 40
UNO40 = 1 << 40
MAXQ40 = (1 << 63) - 1

# Opcodes del bytecode: valores con el bit 63 puesto (los literales Q16.32
# caben en 64 bits con signo y nunca tienen ese bit).
OP_BASE = 1 << 63
_FIN = 0
_OPCODES = [
    'FIN', 'PROC_LIT', 'PROC_END', 'LIT',
    # Operadores mas frecuentes primero: el despacho del VM es lineal y
    # cada comparacion que falla cuesta instrucciones BF por pixel.
    'POP', 'DUP', 'EXCH', 'ADD', 'SUB', 'MUL', 'DIV', 'IDIV', 'MOD',
    'NEG', 'ABS', 'EQ', 'NE', 'GT', 'GE', 'LT', 'LE',
    'AND', 'OR', 'NOT', 'XOR', 'TRUE', 'FALSE',
    'IF', 'IFELSE', 'REPEAT', 'FOR', 'FORALL', 'LOOP', 'EXIT', 'CLEAR',
    'COPY', 'INDEX', 'ROLL', 'COUNT',
    'CEILING', 'FLOOR', 'ROUND', 'TRUNCATE', 'CVI', 'CVR',
    'SQRT', 'SIN', 'COS', 'ATAN', 'EXP', 'LN', 'LOG', 'BITSHIFT',
    'ARRAY', 'STRING', 'LENGTH', 'GET', 'PUT',
]
OP = {name: OP_BASE + i for i, name in enumerate(_OPCODES)}
OP_ID = {name: i for i, name in enumerate(_OPCODES)}


class _Gen:
    """Emisor de operaciones sobre las celdas SH_* del Parser."""

    def __init__(self, pars):
        self.pars = pars
        self.b = pars.b
        self.c = pars.c

    # -- utilidades de celdas -------------------------------------------
    def A(self, n):
        return self.c[n]

    def clr(self, n):
        self.b.clear(self.A(n))

    def _z(self, *excl):
        for n in ('SH_Z0', 'SH_Z1', 'SH_Z2', 'SH_Z3', 'SH_Z4', 'SH_Z5',
                  'SH_Z6', 'SH_Z7', 'SH_Z8'):
            a = self.c[n]
            if a not in excl:
                return a
        raise RuntimeError('sin temporal Z libre')

    def cp(self, src, dst):
        """dst = src (src puede ser nombre o entero)."""
        b = self.b
        sd = self.A(src) if isinstance(src, str) else src
        dd = self.A(dst) if isinstance(dst, str) else dst
        if sd == dd:
            return
        b.clear(dd)
        b.copy(sd, dd, self._z(sd, dd))

    def add(self, src, dst):
        b = self.b
        sd = self.A(src) if isinstance(src, str) else src
        dd = self.A(dst) if isinstance(dst, str) else dst
        if sd == dd:
            z = self._z(sd)
            z8 = self._z(sd, z)
            b.copy(sd, z, z8)
            b.clear(dd)
            b.copy(z, dd, z8)
            b.copy(z, dd, z8)
            b.clear(z)
            return
        b.copy(sd, dd, self._z(sd, dd))

    def setc(self, dst, val):
        """dst = constante 64 bits usando una celda de trabajo de la arena.

        Se evita el temporal negativo de bfasm.BF.set para no generar saltos
        de puntero entre la arena y las celdas mapeadas (que inflarian el BF).
        """
        b = self.b
        dd = self.A(dst) if isinstance(dst, str) else dst
        val &= (1 << 64) - 1
        b.at(dd)
        b.emit('[-]')
        if val <= 20:
            if val:
                b.emit('+' * val)
            return
        temp = self.c['SH_CTMP']
        b.at(temp)
        b.emit('[-]')
        digitos = str(val)
        b.at(dd)
        b.emit('+' * int(digitos[0]))
        for ch in digitos[1:]:
            d = int(ch)
            b.at(dd)
            b.emit('[')
            b.emit('-')
            b.at(temp)
            b.emit('+' * 10)
            b.at(dd)
            b.emit(']')
            b.at(temp)
            b.emit('[')
            b.emit('-')
            b.at(dd)
            b.emit('+')
            b.at(temp)
            b.emit(']')
            if d:
                b.at(dd)
                b.emit('+' * d)
        b.at(temp)
        b.emit('[-]')

    def mov(self, src, dst):
        b = self.b
        sd = self.A(src) if isinstance(src, str) else src
        dd = self.A(dst) if isinstance(dst, str) else dst
        if sd == dd:
            return
        b.clear(dd)
        b.move(sd, dd)

    def if_(self, cond, body):
        b = self.b
        cd = self.A(cond) if isinstance(cond, str) else cond
        b.if_(cd, body)

    def band(self, a, bb, out):
        t = 'SH_L0'
        self.clr(t)
        self.b.and_(self.A(a), self.A(bb), self.A(t), self.A('SH_Z0'))
        self.cp(t, out)
        self.clr(t)

    def bor(self, a, bb, out):
        t = 'SH_L1'
        self.clr(t)
        self.b.or_(self.A(a), self.A(bb), self.A(t), self.A('SH_Z0'))
        self.cp(t, out)
        self.clr(t)

    # -- comparacion / resta / desplazamientos (intrinsicos) ------------
    def lt_u(self, a, bb, out):
        b = self.b
        c = self.c
        self.clr(out)
        b.clear(c['SH_Z0'])
        indice.menor_rapida(b, c['SH_Z0'], self.A(a), self.A(bb),
                            self.A(out), c['SH_Z1'], c['SH_Z2'],
                            c['SH_Z3'], c['SH_Z4'])

    def sub_u(self, dst, a, bb):
        b = self.b
        c = self.c
        da = self.A(dst)
        aa = self.A(a)
        ba = self.A(bb)
        if da == aa or da == ba:
            tmpn = None
            for cand in ('SH_AT0', 'SH_AT1', 'SH_AT2', 'SH_AT3'):
                if c[cand] not in (da, aa, ba):
                    tmpn = cand
                    break
            assert tmpn is not None
            b.clear(c[tmpn])
            b.clear(c['SH_Z0'])
            indice.resta_rapida(b, c['SH_Z0'], c[tmpn], aa, ba,
                                c['SH_Z1'], c['SH_Z2'], c['SH_Z3'])
            self.cp(tmpn, dst)
            self.clr(tmpn)
            return
        self.clr(dst)
        b.clear(c['SH_Z0'])
        indice.resta_rapida(b, c['SH_Z0'], da, aa, ba,
                            c['SH_Z1'], c['SH_Z2'], c['SH_Z3'])

    def shr(self, val, shift, q, rem):
        b = self.b
        c = self.c
        if 1 <= shift <= 16:
            b.clear(c['SH_Z0'])
            indice.descomponer_pow2(
                b, anchor=c['SH_Z0'], shift=shift, val=self.A(val),
                q=self.A(q), rem=self.A(rem), kcell=c['SH_Z1'],
                flag=c['SH_Z2'], less=c['SH_Z3'], ge=c['SH_Z4'],
                t1=c['SH_Z5'], t2=c['SH_Z6'], t3=c['SH_Z7'], t4=c['SH_Z8'])
            return
        if shift == 0:
            self.cp(val, q)
            self.clr(rem)
            return
        # Desplazamientos > 16 en trozos de 16 (intrinseco de bf2c).
        self.cp(val, 'SH_X0')
        self.clr('SH_X2')
        offset = 0
        restante = shift
        while restante > 0:
            ch = min(16, restante)
            self.clr('SH_X3')
            self.clr('SH_X4')
            b.clear(c['SH_Z0'])
            indice.descomponer_pow2(
                b, anchor=c['SH_Z0'], shift=ch, val=c['SH_X0'],
                q=c['SH_X3'], rem=c['SH_X4'], kcell=c['SH_Z1'],
                flag=c['SH_Z2'], less=c['SH_Z3'], ge=c['SH_Z4'],
                t1=c['SH_Z5'], t2=c['SH_Z6'], t3=c['SH_Z7'], t4=c['SH_Z8'])
            if offset:
                self.shl('SH_X4', offset, 'SH_X5')
                self.add('SH_X5', 'SH_X2')
            else:
                self.add('SH_X4', 'SH_X2')
            self.cp('SH_X3', 'SH_X0')
            offset += ch
            restante -= ch
        self.cp('SH_X0', q)
        self.cp('SH_X2', rem)

    def _shl_peq(self, val, shift, out):
        b = self.b
        c = self.c
        self.clr(out)
        b.clear(c['SH_Z0'])

        def lento():
            b.copy(self.A(val), self.A(out), c['SH_Z1'])
            b.clear(c['SH_Z1'])
            for _ in range(shift):
                b.clear(c['SH_Z2'])
                b.copy(self.A(out), c['SH_Z2'], c['SH_Z1'])
                b.copy(c['SH_Z2'], self.A(out), c['SH_Z1'])
                b.clear(c['SH_Z2'])
            b.clear(c['SH_Z1'])

        indice._emitir_arit(b, c['SH_Z0'], 40 + shift,
                            (self.A(val), self.A(out), self.A(out)), lento)

    def shl(self, val, shift, out):
        if shift == 0:
            self.cp(val, out)
            return
        if 1 <= shift <= 16:
            self._shl_peq(val, shift, out)
            return
        self.cp(val, 'SH_Y0')
        restante = shift
        while restante > 0:
            ch = min(16, restante)
            self._shl_peq('SH_Y0', ch, 'SH_Y1')
            self.cp('SH_Y1', 'SH_Y0')
            restante -= ch
        self.cp('SH_Y0', out)

    def eq0(self, val, out):
        self.b.is_zero(self.A(val), self.A(out), self.c['SH_Z0'],
                       self.c['SH_Z1'])

    def eq(self, a, bb, out):
        tmp = 'SH_W15'
        self.sub_u(tmp, a, bb)
        self.eq0(tmp, out)
        self.clr(tmp)

    # -- suma/resta/doble por copias lineales (bf2c O(1)) ---------------
    def dbl(self, name):
        w = 'SH_W15'
        self.cp(name, w)
        self.clr(name)
        self.add(w, name)
        self.add(w, name)
        self.clr(w)

    def neg(self, src, dst):
        self.sub_u(dst, 'SH_KQ0', src)

    def apply_sign_mag(self, mag, signcell, out):
        """out = signcell ? -mag : mag (signcell 1 = negativo); consume signcell."""
        self.not_b(signcell, 'SH_AT1')
        self.clr(out)
        self.if_('SH_AT1', lambda: self.cp(mag, out))
        def ya_neg():
            self.neg(mag, 'SH_AT0')
            self.cp('SH_AT0', out)
        self.if_(signcell, ya_neg)

    # -- booleanos ------------------------------------------------------
    def not_b(self, a, out):
        b = self.b
        an = a if isinstance(a, str) else None
        on = out if isinstance(out, str) else None
        tmp = 'SH_W15'
        if an == tmp or on == tmp:
            tmp = 'SH_Z8'
        b.clear(self.A(tmp))
        b.copy(self.A(a), self.A(tmp), self.c['SH_Z0'])
        b.clear(self.A(out))
        b.is_zero(self.A(tmp), self.A(out), self.c['SH_Z0'],
                  self.c['SH_Z1'])
        b.clear(self.A(tmp))

    def is_neg(self, a, out):
        """out = 1 si el entero de 64 bits a es negativo (bit 63)."""
        self.lt_u(a, 'SH_K63', out)
        self.not_b(out, out)

    def abs_s(self, a):
        """Deja |a| (magnitud 64 bits) en SH_W0; el signo 0/1 en W1."""
        self.cp(a, 'SH_W0')
        self.is_neg('SH_W0', 'SH_W1')
        self.clr('SH_W15')
        self.cp('SH_W1', 'SH_W15')
        self.if_('SH_W15', lambda: self.neg('SH_W0', 'SH_W0'))
        self.clr('SH_W15')

    def apply_sign(self, mag, sign, out):
        """out = sign ? -mag : mag (complemento a 2 de 64 bits)."""
        self.not_b(sign, 'SH_W15')
        self.if_(sign, lambda: self.neg(mag, out))
        self.if_('SH_W15', lambda: self.cp(mag, out))

    # -- multiplicacion sin signo modulo 2^64 (resultado en res) --------
    def umul(self, a, b_, res):
        b = self.b
        self.cp(a, 'SH_W0')
        self.cp(b_, 'SH_W1')
        self.clr(res)
        # while W1 != 0
        def paso():
            self.shr('SH_W1', 1, 'SH_W2', 'SH_W3')
            # si bit W3: res += W0
            self.if_('SH_W3', lambda: self.add('SH_W0', res))
            # W0 *= 2
            self.cp('SH_W0', 'SH_W4')
            self.clr('SH_W0')
            self.add('SH_W4', 'SH_W0')
            self.add('SH_W4', 'SH_W0')
            self.clr('SH_W4')
            # W1 = W2
            self.cp('SH_W2', 'SH_W1')
        b.while_(self.A('SH_W1'), paso)

    # -- multiplicacion Q20.40 con producto intermedio de 128 bits ------
    def q40_mul(self, a, b_, res):
        """res = (a * b) / 2^40, con a,b,res en coma fija Q20.40 con signo."""
        self.abs_s(a)
        self.cp('SH_W1', 'SH_W6')
        self.cp('SH_W0', 'SH_W10')
        self.abs_s(b_)
        self.cp('SH_W1', 'SH_W7')
        self.cp('SH_W0', 'SH_W5')
        self.cp('SH_W10', 'SH_W0')
        self.clr('SH_W2')
        self.clr('SH_W3')
        self.clr('SH_W4')
        def paso():
            self.shr('SH_W5', 1, 'SH_W8', 'SH_W9')
            def suma128():
                # reslo += alo
                self.add('SH_W0', 'SH_W3')
                # carry = (reslo < alo) aprox: antes reslo_old = reslo-alo? usar
                # comprobacion reslo_old = reslo - alo? Tras sumar, carry si
                # reslo < alo (unsigned).
                self.lt_u('SH_W3', 'SH_W0', 'SH_W10')
                self.cp('SH_W10', 'SH_W11')
                # reshi += ahi + carry
                self.add('SH_W2', 'SH_W4')
                self.add('SH_W11', 'SH_W4')
            self.if_('SH_W9', suma128)
            # doblar 128: carry = bit63(alo)
            self.is_neg('SH_W0', 'SH_W12')
            self.cp('SH_W0', 'SH_W13')
            self.clr('SH_W0')
            self.add('SH_W13', 'SH_W0')
            self.add('SH_W13', 'SH_W0')
            self.clr('SH_W13')
            # ahi = ahi*2 + carry
            self.cp('SH_W2', 'SH_W13')
            self.clr('SH_W2')
            self.add('SH_W13', 'SH_W2')
            self.add('SH_W13', 'SH_W2')
            self.add('SH_W12', 'SH_W2')
            self.clr('SH_W12')
            self.clr('SH_W13')
            self.cp('SH_W8', 'SH_W5')
        self.b.while_(self.A('SH_W5'), paso)
        # resultado Q40 = (reslo >> 40) + (reshi << 24)
        self.shr('SH_W3', 16, 'SH_W10', 'SH_W13')
        self.shr('SH_W10', 16, 'SH_W11', 'SH_W13')
        self.shr('SH_W11', 8, 'SH_W12', 'SH_W13')
        self.shl('SH_W4', 16, 'SH_W10')
        self.shl('SH_W10', 8, 'SH_W11')
        self.clr(res)
        self.add('SH_W12', res)
        self.add('SH_W11', res)
        # signo
        self.eq('SH_W6', 'SH_W7', 'SH_W13')
        self.not_b('SH_W13', 'SH_W14')
        # res ya contiene la magnitud; aplicar signo con temporal
        self.cp(res, 'SH_AT0')
        self.apply_sign_mag('SH_AT0', 'SH_W14', res)

    # -- division sin signo 64/64 -> cociente y resto --------------------
    def udivmod(self, a, bb, qout, rout):
        """qout = a // bb, rout = a % bb; bb==0 => q=0, r=a."""
        b = self.b
        self.cp(a, 'SH_W0')
        self.cp(bb, 'SH_W1')
        self.clr(qout)
        self.clr(rout)
        # si bb == 0: r = a y salir
        self.eq0('SH_W1', 'SH_W12')
        def divisor_cero():
            self.cp('SH_W0', rout)
        self.if_('SH_W12', divisor_cero)
        self.eq0('SH_W1', 'SH_W14')
        self.not_b('SH_W14', 'SH_W14')
        def resto():
            # si a < bb: r = a
            self.lt_u('SH_W0', 'SH_W1', 'SH_W12')
            self.not_b('SH_W12', 'SH_W13')
            self.if_('SH_W12', lambda: self.cp('SH_W0', rout))
            def grandes():
                # d=bb, bit=1, rem=a
                self.cp('SH_W1', 'SH_W2')     # d
                self.setc('SH_W3', 1)          # bit
                self.cp('SH_W0', 'SH_W4')      # rem
                # bucle de duplicacion: mientras d <= rem - d
                self.setc('SH_W13', 1)
                def dobla_paso():
                    self.clr('SH_W13')
                    self.sub_u('SH_W5', 'SH_W4', 'SH_W2')  # t=rem-d
                    self.lt_u('SH_W5', 'SH_W2', 'SH_W12')  # t < d ?
                    self.not_b('SH_W12', 'SH_W6')
                    def haz():
                        # d *= 2 ; bit *= 2
                        self.cp('SH_W2', 'SH_W5')
                        self.clr('SH_W2')
                        self.add('SH_W5', 'SH_W2')
                        self.add('SH_W5', 'SH_W2')
                        self.cp('SH_W3', 'SH_W5')
                        self.clr('SH_W3')
                        self.add('SH_W5', 'SH_W3')
                        self.add('SH_W5', 'SH_W3')
                        self.setc('SH_W13', 1)
                    self.if_('SH_W6', haz)
                b.while_(self.A('SH_W13'), dobla_paso)
                # bucle de resta: mientras bit != 0
                def resta_paso():
                    self.lt_u('SH_W4', 'SH_W2', 'SH_W12')
                    self.eq0('SH_W12', 'SH_W5')  # W5 = rem >= d
                    def resta():
                        self.sub_u('SH_W6', 'SH_W4', 'SH_W2')
                        self.cp('SH_W6', 'SH_W4')
                        self.add('SH_W3', qout)
                    self.if_('SH_W5', resta)
                    self.shr('SH_W3', 1, 'SH_W6', 'SH_W7')
                    self.cp('SH_W6', 'SH_W3')
                    self.shr('SH_W2', 1, 'SH_W6', 'SH_W7')
                    self.cp('SH_W6', 'SH_W2')
                b.while_(self.A('SH_W3'), resta_paso)
                self.cp('SH_W4', rout)
            self.if_('SH_W13', grandes)
        self.if_('SH_W14', resto)

    # -- division Q20.40 con signo --------------------------------------
    def q40_div(self, a, b_, res):
        self.abs_s(a)
        self.cp('SH_W1', 'SH_W8')
        self.cp('SH_W0', 'SH_W10')
        self.abs_s(b_)
        self.cp('SH_W1', 'SH_W9')
        self.cp('SH_W0', 'SH_W3')
        self.cp('SH_W0', 'SH_S2')
        self.cp('SH_W10', 'SH_W2')
        self.udivmod('SH_W2', 'SH_W3', 'SH_S0', 'SH_S1')
        self.cp('SH_S0', 'SH_W4')
        self.cp('SH_S1', 'SH_W5')
        # 40 bits fraccionarios: mientras contador > 0
        self.setc('SH_W6', 40)
        def paso():
            # r *= 2
            self.cp('SH_W5', 'SH_W10')
            self.clr('SH_W5')
            self.add('SH_W10', 'SH_W5')
            self.add('SH_W10', 'SH_W5')
            self.clr('SH_W10')
            # si r >= divisor: r -= div; q = q*2+1; si no q=q*2
            self.lt_u('SH_W5', 'SH_S2', 'SH_W11')
            # doblar q
            self.cp('SH_W4', 'SH_W10')
            self.clr('SH_W4')
            self.add('SH_W10', 'SH_W4')
            self.add('SH_W10', 'SH_W4')
            self.clr('SH_W10')
            self.not_b('SH_W11', 'SH_W12')
            def resta():
                self.sub_u('SH_W10', 'SH_W5', 'SH_S2')
                self.cp('SH_W10', 'SH_W5')
                self.b.add(self.A('SH_W4'), 1)  # +1
            self.if_('SH_W12', resta)
            self.b.sub(self.A('SH_W6'), 1)
        b = self.b
        b.while_(self.A('SH_W6'), paso)
        self.cp('SH_W4', 'SH_AT0')
        self.eq('SH_W8', 'SH_W9', 'SH_W12')
        self.not_b('SH_W12', 'SH_W13')
        self.apply_sign_mag('SH_AT0', 'SH_W13', res)


    # -- Q16.32 con signo ------------------------------------------------
    def _q32_const(self, dst, val):
        """Carga una constante real en Q16.32 en la celda dst."""
        raw = int(round(val * UNO32)) & ((1 << 64) - 1)
        self.setc(dst, raw)

    def q32_mul(self, a, b_, res):
        """res = (a * b) / 2^32 en Q16.32 con signo (producto 128 bits)."""
        # Mismo algoritmo de 128 bits que q40_mul, extrayendo >>32.
        self.abs_s(a)
        self.cp('SH_W1', 'SH_W6')
        self.cp('SH_W0', 'SH_W10')
        self.abs_s(b_)
        self.cp('SH_W1', 'SH_W7')
        self.cp('SH_W0', 'SH_W5')
        self.cp('SH_W10', 'SH_W0')
        self.clr('SH_W2')
        self.clr('SH_W3')
        self.clr('SH_W4')
        def paso():
            self.shr('SH_W5', 1, 'SH_W8', 'SH_W9')
            def suma128():
                self.add('SH_W0', 'SH_W3')
                self.lt_u('SH_W3', 'SH_W0', 'SH_W10')
                self.cp('SH_W10', 'SH_W11')
                self.add('SH_W2', 'SH_W4')
                self.add('SH_W11', 'SH_W4')
            self.if_('SH_W9', suma128)
            self.is_neg('SH_W0', 'SH_W12')
            self.cp('SH_W0', 'SH_W13')
            self.clr('SH_W0')
            self.add('SH_W13', 'SH_W0')
            self.add('SH_W13', 'SH_W0')
            self.clr('SH_W13')
            self.cp('SH_W2', 'SH_W13')
            self.clr('SH_W2')
            self.add('SH_W13', 'SH_W2')
            self.add('SH_W13', 'SH_W2')
            self.add('SH_W12', 'SH_W2')
            self.clr('SH_W12')
            self.clr('SH_W13')
            self.cp('SH_W8', 'SH_W5')
        self.b.while_(self.A('SH_W5'), paso)
        # resultado Q32 = (reslo >> 32) + (reshi << 32)
        self.shr('SH_W3', 16, 'SH_W10', 'SH_W13')
        self.shr('SH_W10', 16, 'SH_W11', 'SH_W13')   # W11 = lo >> 32
        self.shl('SH_W4', 16, 'SH_W10')
        self.shl('SH_W10', 16, 'SH_W12')             # W12 = hi << 32
        self.clr(res)
        self.add('SH_W11', res)
        self.add('SH_W12', res)
        self.eq('SH_W6', 'SH_W7', 'SH_W13')
        self.not_b('SH_W13', 'SH_W14')
        self.cp(res, 'SH_AT0')
        self.apply_sign_mag('SH_AT0', 'SH_W14', res)

    def q16_mul(self, a, b_, res):
        """Alias historico de q32_mul (aritmetica Q16.32)."""
        self.q32_mul(a, b_, res)

    def q32_div(self, a, b_, res):
        """res = trunc(a * 2^32 / b) en Q16.32 con signo (b==0 -> 0)."""
        self.abs_s(a)
        self.cp('SH_W1', 'SH_S0')
        self.cp('SH_W0', 'SH_W10')
        self.abs_s(b_)
        self.cp('SH_W1', 'SH_S1')
        self.cp('SH_W0', 'SH_S3')
        self.clr(res)
        self.eq0('SH_W10', 'SH_D0')      # a == 0
        self.eq0('SH_S3', 'SH_D1')       # b == 0
        self.bor('SH_D0', 'SH_D1', 'SH_D2')
        self.not_b('SH_D2', 'SH_D3')
        def calcula():
            self.cp('SH_W10', 'SH_W2')
            self.udivmod('SH_W2', 'SH_S3', 'SH_S4', 'SH_S5')
            self.cp('SH_S4', 'SH_W4')
            self.cp('SH_S5', 'SH_W5')
            self.setc('SH_W6', FBITS)
            def paso():
                self.cp('SH_W5', 'SH_W10')
                self.clr('SH_W5')
                self.add('SH_W10', 'SH_W5')
                self.add('SH_W10', 'SH_W5')
                self.clr('SH_W10')
                self.lt_u('SH_W5', 'SH_S3', 'SH_W11')
                self.cp('SH_W4', 'SH_W10')
                self.clr('SH_W4')
                self.add('SH_W10', 'SH_W4')
                self.add('SH_W10', 'SH_W4')
                self.clr('SH_W10')
                self.not_b('SH_W11', 'SH_W12')
                def resta():
                    self.sub_u('SH_W10', 'SH_W5', 'SH_S3')
                    self.cp('SH_W10', 'SH_W5')
                    self.b.add(self.A('SH_W4'), 1)
                self.if_('SH_W12', resta)
                self.b.sub(self.A('SH_W6'), 1)
            self.b.while_(self.A('SH_W6'), paso)
            self.cp('SH_W4', 'SH_AT0')
            self.eq('SH_S0', 'SH_S1', 'SH_W12')
            self.not_b('SH_W12', 'SH_W13')
            self.apply_sign_mag('SH_AT0', 'SH_W13', res)
        self.if_('SH_D3', calcula)

    def q16_div(self, a, b_, res):
        """Alias historico de q32_div (aritmetica Q16.32)."""
        self.q32_div(a, b_, res)

    def slt(self, a, b_, out):
        """out = (a < b) con signo (enteros de 64 bits en complemento a 2)."""
        self.cp(a, 'SH_S5')
        self.add('SH_K63', 'SH_S5')
        self.cp(b_, 'SH_S6')
        self.add('SH_K63', 'SH_S6')
        self.lt_u('SH_S5', 'SH_S6', out)

    def to_q16_q40(self, val, out):
        """Q20.40 con signo -> Q16.32 con signo (truncando hacia cero)."""
        self.abs_s(val)
        self.cp('SH_W1', 'SH_S0')
        self.shr('SH_W0', F40 - FBITS, 'SH_S3', 'SH_S2')
        self.not_b('SH_S0', 'SH_S4')
        self.if_('SH_S4', lambda: self.cp('SH_S3', 'SH_S2'))
        self.if_('SH_S0', lambda: self.neg('SH_S3', 'SH_S2'))
        self.cp('SH_S2', out)

    def q16_byte(self, val, out, tmp='SH_W14'):
        """Q16.32 (0..1) -> byte 0..255 con redondeo y saturacion."""
        self.clr('SH_S7')
        self.slt(val, 'SH_KQ0', 'SH_S0')
        self.not_b('SH_S0', 'SH_S1')
        self.if_('SH_S1', lambda: self.cp(val, 'SH_S7'))
        self.slt('SH_KQ1', 'SH_S7', 'SH_S0')
        self.if_('SH_S0', lambda: self.cp('SH_KQ1', 'SH_S7'))
        # floor(x * 256) = raw >> (32 - 8)
        self.shr('SH_S7', FBITS - 8, out, 'SH_S2')
        self.clr('SH_S2')
        self.lt_u('SH_K255', out, 'SH_S4')
        self.if_('SH_S4', lambda: self.setc(out, 255))

    def is_true(self, val, out):
        self.clr(out)
        self.b.is_nonzero(self.A(val), self.A(out), self.c['SH_Z0'],
                          self.c['SH_Z1'])

    # -- funciones matematicas Q16.32 -----------------------------------
    def trunc_q16(self, val, out):
        self.abs_s(val)
        self.cp('SH_W1', 'SH_S0')
        self.shr('SH_W0', FBITS, 'SH_S1', 'SH_S2')
        self.shl('SH_S1', FBITS, 'SH_S2')
        self.apply_sign_mag('SH_S2', 'SH_S0', out)

    def floor_q16(self, val, out):
        self.abs_s(val)
        self.cp('SH_W1', 'SH_TB0')               # signo
        self.shr('SH_W0', FBITS, 'SH_W2', 'SH_W3')  # q, resto
        self.eq0('SH_TB0', 'SH_S0')              # 1 si signo==0
        self.not_b('SH_S0', 'SH_S1')             # 1 si negativo
        self.eq0('SH_W3', 'SH_S2')               # 1 si resto==0
        self.not_b('SH_S2', 'SH_S3')             # 1 si resto!=0
        self.b.clear(self.A('SH_Z0'))
        self.band('SH_S1', 'SH_S3', 'SH_S4')
        self.if_('SH_S4', lambda: self.b.add(self.A('SH_W2'), 1))
        self.shl('SH_W2', FBITS, 'SH_S0')
        self.clr('SH_S4')
        self.cp('SH_TB0', 'SH_S4')
        self.apply_sign_mag('SH_S0', 'SH_S4', out)

    def ceil_q16(self, val, out):
        self.neg(val, 'SH_TB0')
        self.floor_q16('SH_TB0', 'SH_TB1')
        self.neg('SH_TB1', out)

    def round_q16(self, val, out):
        self.cp(val, 'SH_TB0')
        self.add('SH_KHALF', 'SH_TB0')
        self.floor_q16('SH_TB0', out)

    def q16_abs(self, val, out):
        self.abs_s(val)
        self.cp('SH_W0', out)

    def q16_sqrt(self, val, out):
        self.slt(val, 'SH_KQ0', 'SH_S0')       # val < 0
        self.eq0(val, 'SH_S1')
        self.clr(out)
        self.not_b('SH_S1', 'SH_S2')           # val != 0
        self.not_b('SH_S0', 'SH_S3')           # val >=0
        self.b.clear(self.A('SH_Z0'))
        self.band('SH_S2', 'SH_S3', 'SH_S4')
        def calcula():
            self.cp(val, 'SH_TB0')
            self.slt(val, 'SH_KQ1', 'SH_S0')
            self.if_('SH_S0', lambda: self.cp('SH_KQ1', 'SH_TB0'))
            self.setc('SH_TB1', 32)
            def paso():
                self.q16_div(val, 'SH_TB0', 'SH_TB2')
                self.add('SH_TB0', 'SH_TB2')
                self.shr('SH_TB2', 1, 'SH_S0', 'SH_S1')
                self.cp('SH_S0', 'SH_TB0')
                self.b.sub(self.A('SH_TB1'), 1)
            self.b.while_(self.A('SH_TB1'), paso)
            self.cp('SH_TB0', out)
        self.if_('SH_S4', calcula)

    # -- seno/coseno en grados -----------------------------------------
    def _sin_rad(self, rad, out):
        """Taylor de sin(rad Q16.32) con |rad|<=pi/2."""
        self.cp(rad, 'SH_TB0')       # total
        self.cp(rad, 'SH_TB1')       # term
        self.q16_mul(rad, rad, 'SH_TB2')  # x2
        for n, k in ((3, 6), (5, 20), (7, 42), (9, 72), (11, 110),
                     (13, 156), (15, 210)):
            self.q16_mul('SH_TB1', 'SH_TB2', 'SH_TB3')
            self.setc('SH_TB4', k << FBITS)
            self.q16_div('SH_TB3', 'SH_TB4', 'SH_TB1')
            if (n // 2) % 2 == 1:
                self.sub_u('SH_TB3', 'SH_TB0', 'SH_TB1')
                self.cp('SH_TB3', 'SH_TB0')
            else:
                self.add('SH_TB1', 'SH_TB0')
        self.cp('SH_TB0', out)

    def sin_q16(self, val, out):
        self.abs_s(val)
        self.cp('SH_W1', 'SH_TB7')   # signo original
        self.udivmod('SH_W0', 'SH_KDEG', 'SH_TB4', 'SH_TB5')
        self.slt('SH_KQ180', 'SH_TB5', 'SH_S3')  # 180 < r
        def pasa():
            self.sub_u('SH_TB5', 'SH_TB5', 'SH_KDEG')
        self.if_('SH_S3', pasa)
        self.setc('SH_TB6', 90 << FBITS)
        self.slt('SH_TB6', 'SH_TB5', 'SH_S3')
        def alto():
            self.cp('SH_KQ180', 'SH_TB0')
            self.sub_u('SH_TB0', 'SH_TB0', 'SH_TB5')
            self.cp('SH_TB0', 'SH_TB5')
        self.if_('SH_S3', alto)
        self.setc('SH_TB6', 90 << FBITS)
        self.neg('SH_TB6', 'SH_TB6')
        self.slt('SH_TB5', 'SH_TB6', 'SH_S3')
        def bajo():
            self.setc('SH_TB0', 180 << FBITS)
            self.neg('SH_TB0', 'SH_TB0')
            self.sub_u('SH_TB0', 'SH_TB0', 'SH_TB5')
            self.cp('SH_TB0', 'SH_TB5')
        self.if_('SH_S3', bajo)
        self.q16_mul('SH_TB5', 'SH_KPI', 'SH_TB5')
        self._sin_rad('SH_TB5', 'SH_TB6')
        self.cp('SH_TB7', 'SH_TB4')
        self.apply_sign_mag('SH_TB6', 'SH_TB4', out)

    def cos_q16(self, val, out):
        self.cp(val, 'SH_S7')
        self.setc('SH_S6', 90 << FBITS)
        self.add('SH_S6', 'SH_S7')
        self.sin_q16('SH_S7', out)

    # -- atan/exp/ln/log en Q16.32 --------------------------------------
    def atan_q32(self, num, den, out):
        """atan(num/den) en grados [0,360), como PostScript (atan2)."""
        self.slt(num, 'SH_KQ0', 'SH_M0')    # num < 0
        self.slt(den, 'SH_KQ0', 'SH_M1')    # den < 0
        self.eq0(num, 'SH_M2')              # num == 0
        self.eq0(den, 'SH_M3')              # den == 0
        self.abs_s(num)
        self.cp('SH_W0', 'SH_M4')           # |num|
        self.abs_s(den)
        self.cp('SH_W0', 'SH_M5')           # |den|
        self.clr(out)
        def general():
            # t = min/max en M6; base M7; signo M8 (0=+1, 1=-1)
            self.slt('SH_M5', 'SH_M4', 'SH_M12')  # |den| < |num|
            def num_mayor():
                self.q32_div('SH_M5', 'SH_M4', 'SH_M6')
                self.cp('SH_KQ90', 'SH_M7')
                self.setc('SH_M8', 1)
            def den_mayor():
                self.q32_div('SH_M4', 'SH_M5', 'SH_M6')
                self.clr('SH_M7')
                self.clr('SH_M8')
            self._rama2('SH_M12', num_mayor, den_mayor)
            self.slt('SH_KTAN22', 'SH_M6', 'SH_M12')  # t > tan(22.5)
            def reduce():
                self.cp('SH_KQ1', 'SH_M13')
                self.sub_u('SH_M13', 'SH_M13', 'SH_M6')   # 1-t
                self.cp('SH_KQ1', 'SH_M14')
                self.add('SH_M6', 'SH_M14')               # 1+t
                self.q32_div('SH_M13', 'SH_M14', 'SH_M9')
                def signo_neg():
                    self.sub_u('SH_M7', 'SH_M7', 'SH_KQ45')
                    self.not_b('SH_M8', 'SH_M8')
                def signo_pos():
                    self.add('SH_KQ45', 'SH_M7')
                    self.not_b('SH_M8', 'SH_M8')
                self._rama2('SH_M8', signo_neg, signo_pos)
            def sin_reduce():
                self.cp('SH_M6', 'SH_M9')
            self._rama2('SH_M12', reduce, sin_reduce)
            # serie de atan(u) en radianes -> M14; grados -> M15
            self.q32_mul('SH_M9', 'SH_M9', 'SH_M11')      # u2
            self._q32_const('SH_M10', 1.0 / 21.0)
            for n in range(9, -1, -1):
                self.q32_mul('SH_M10', 'SH_M11', 'SH_M12')
                self._q32_const('SH_M13', ((-1) ** n) / (2 * n + 1))
                self.cp('SH_M13', 'SH_M10')
                self.add('SH_M12', 'SH_M10')
            self.q32_mul('SH_M9', 'SH_M10', 'SH_M14')
            self.q32_mul('SH_M14', 'SH_KRAD2DEG', 'SH_M15')
            def signo_neg2():
                self.cp('SH_M7', 'SH_M14')
                self.sub_u('SH_M14', 'SH_M14', 'SH_M15')
            def signo_pos2():
                self.cp('SH_M7', 'SH_M14')
                self.add('SH_M15', 'SH_M14')
            self._rama2('SH_M8', signo_neg2, signo_pos2)
            # cuadrantes con M14 = angulo absoluto en [0,90]
            def num_no_neg():
                def den_neg():
                    self.cp('SH_KQ180', out)
                    self.sub_u(out, out, 'SH_M14')
                def den_pos():
                    self.cp('SH_M14', out)
                self._rama2('SH_M1', den_neg, den_pos)
            def num_neg():
                def den_neg():
                    self.cp('SH_KQ180', out)
                    self.add('SH_M14', out)
                def den_pos():
                    self.cp('SH_KQ360', out)
                    self.sub_u(out, out, 'SH_M14')
                self._rama2('SH_M1', den_neg, den_pos)
            self._rama2('SH_M0', num_neg, num_no_neg)
        def num_cero():
            def den_neg():
                self.cp('SH_KQ180', out)
            self._rama2('SH_M1', den_neg, lambda: None)
        def num_no_cero():
            def den_cero():
                def n_neg():
                    self.cp('SH_KQ270', out)
                def n_pos():
                    self.cp('SH_KQ90', out)
                self._rama2('SH_M0', n_neg, n_pos)
            self._rama2('SH_M3', den_cero, general)
        self._rama2('SH_M2', num_cero, num_no_cero)

    def exp_q32(self, x, out):
        """exp(x) en Q16.32; satura x a [-20,20] (rango representable)."""
        self.cp(x, 'SH_M0')
        self._q32_const('SH_M1', 20.0)
        self.slt('SH_M1', 'SH_M0', 'SH_M2')
        self._rama2('SH_M2', lambda: self.cp('SH_M1', 'SH_M0'), lambda: None)
        self._q32_const('SH_M1', -20.0)
        self.slt('SH_M0', 'SH_M1', 'SH_M2')
        self._rama2('SH_M2', lambda: self.cp('SH_M1', 'SH_M0'), lambda: None)
        self.q32_mul('SH_M0', 'SH_KINVLN2', 'SH_M1')
        self.round_q16('SH_M1', 'SH_M2')
        self._q32_to_int('SH_M2', 'SH_M3')      # k entero
        self.shl('SH_M3', FBITS, 'SH_M4')
        self.q32_mul('SH_M4', 'SH_KLN2', 'SH_M5')
        self.sub_u('SH_M6', 'SH_M0', 'SH_M5')   # r
        self._q32_const('SH_M7', 1.0 / math.factorial(12))
        for n in range(11, -1, -1):
            self.q32_mul('SH_M7', 'SH_M6', 'SH_M8')
            self._q32_const('SH_M9', 1.0 / math.factorial(n))
            self.cp('SH_M9', 'SH_M7')
            self.add('SH_M8', 'SH_M7')
        self.slt('SH_KQ0', 'SH_M3', 'SH_M10')   # k > 0
        def positivo():
            self.cp('SH_M3', 'SH_M10')
            def paso():
                self.cp('SH_M7', 'SH_M11')
                self.clr('SH_M7')
                self.add('SH_M11', 'SH_M7')
                self.add('SH_M11', 'SH_M7')
                self.clr('SH_M11')
                self.b.sub(self.A('SH_M10'), 1)
            self.b.while_(self.A('SH_M10'), paso)
        def no_pos():
            self.slt('SH_M3', 'SH_KQ0', 'SH_M10')  # k < 0
            def negativo():
                self.neg('SH_M3', 'SH_M10')
                def paso():
                    self.shr('SH_M7', 1, 'SH_M11', 'SH_M12')
                    self.cp('SH_M11', 'SH_M7')
                    self.clr('SH_M11')
                    self.b.sub(self.A('SH_M10'), 1)
                self.b.while_(self.A('SH_M10'), paso)
            self._rama2('SH_M10', negativo, lambda: None)
        self._rama2('SH_M10', positivo, no_pos)
        self.cp('SH_M7', out)

    def ln_q32(self, x, out):
        """ln(x) en Q16.32; x<=0 devuelve 0."""
        self.clr(out)
        self.slt('SH_KQ0', x, 'SH_M0')
        def calcula():
            self.cp(x, 'SH_M1')          # m
            self.clr('SH_M2')            # k entero
            self.setc('SH_M4', 1)
            def izq():
                self.clr('SH_M4')
                self.slt('SH_M1', 'SH_KQ1', 'SH_M3')
                def dentro():
                    self.cp('SH_M1', 'SH_M5')
                    self.clr('SH_M1')
                    self.add('SH_M5', 'SH_M1')
                    self.add('SH_M5', 'SH_M1')
                    self.clr('SH_M5')
                    self.b.sub(self.A('SH_M2'), 1)
                    self.setc('SH_M4', 1)
                self._rama2('SH_M3', dentro, lambda: None)
            self.b.while_(self.A('SH_M4'), izq)
            self.setc('SH_M4', 1)
            def der():
                self.clr('SH_M4')
                self.slt('SH_M1', 'SH_KQ2', 'SH_M3')
                self.not_b('SH_M3', 'SH_M3')
                def dentro():
                    self.shr('SH_M1', 1, 'SH_M5', 'SH_M6')
                    self.cp('SH_M5', 'SH_M1')
                    self.clr('SH_M5')
                    self.b.add(self.A('SH_M2'), 1)
                    self.setc('SH_M4', 1)
                self._rama2('SH_M3', dentro, lambda: None)
            self.b.while_(self.A('SH_M4'), der)
            self.cp('SH_M1', 'SH_M7')
            self.sub_u('SH_M7', 'SH_M7', 'SH_KQ1')
            self.cp('SH_M1', 'SH_M8')
            self.add('SH_KQ1', 'SH_M8')
            self.q32_div('SH_M7', 'SH_M8', 'SH_M9')      # u
            self.q32_mul('SH_M9', 'SH_M9', 'SH_M10')     # u2
            self._q32_const('SH_M11', 2.0 / 21.0)
            for n in range(9, -1, -1):
                self.q32_mul('SH_M11', 'SH_M10', 'SH_M12')
                self._q32_const('SH_M13', 2.0 / (2 * n + 1))
                self.cp('SH_M13', 'SH_M11')
                self.add('SH_M12', 'SH_M11')
            self.q32_mul('SH_M9', 'SH_M11', 'SH_M14')    # ln(m)
            self.shl('SH_M2', FBITS, 'SH_M13')
            self.q32_mul('SH_M13', 'SH_KLN2', 'SH_M15')
            self.cp('SH_M15', out)
            self.add('SH_M14', out)
        self._rama2('SH_M0', calcula, lambda: None)

    def log_q32(self, x, out):
        """log10(x) en Q16.32; x<=0 devuelve 0."""
        self.ln_q32(x, 'SH_M0')
        self.q32_mul('SH_M0', 'SH_KINVLN10', out)

    # -- enteros, bitshift y bitwise -------------------------------------
    def _q32_to_int(self, val, out):
        """Convierte un Q16.32 a entero de 64 bits en complemento a 2."""
        self.trunc_q16(val, 'SH_M12')
        self.abs_s('SH_M12')
        self.cp('SH_W1', 'SH_M13')
        self.shr('SH_W0', FBITS, 'SH_M14', 'SH_M15')
        def neg():
            self.neg('SH_M14', out)
        def pos():
            self.cp('SH_M14', out)
        self._rama2('SH_M13', neg, pos)

    def _int_to_q32(self, val, out):
        self.shl(val, FBITS, out)

    def _bit_op(self, a_int, b_int, out, modo):
        """and/or/xor bit a bit sobre enteros de 64 bits (M0..M10)."""
        self.cp(a_int, 'SH_M0')
        self.cp(b_int, 'SH_M1')
        self.clr(out)
        self.setc('SH_M4', 1)          # mascara
        self.setc('SH_M6', 64)         # iteraciones
        def paso():
            self.shr('SH_M0', 1, 'SH_M2', 'SH_M3')
            self.cp('SH_M2', 'SH_M0')
            self.shr('SH_M1', 1, 'SH_M7', 'SH_M8')
            self.cp('SH_M7', 'SH_M1')
            if modo == 'and':
                self.band('SH_M3', 'SH_M8', 'SH_M5')
            elif modo == 'or':
                self.bor('SH_M3', 'SH_M8', 'SH_M5')
            else:
                self.bor('SH_M3', 'SH_M8', 'SH_M9')
                self.band('SH_M3', 'SH_M8', 'SH_M10')
                self.not_b('SH_M10', 'SH_M10')
                self.band('SH_M9', 'SH_M10', 'SH_M5')
            def suma():
                self.add('SH_M4', out)
            self.if_('SH_M5', suma)
            self.cp('SH_M4', 'SH_M9')
            self.clr('SH_M4')
            self.add('SH_M9', 'SH_M4')
            self.add('SH_M9', 'SH_M4')
            self.clr('SH_M9')
            self.b.sub(self.A('SH_M6'), 1)
        self.b.while_(self.A('SH_M6'), paso)

    def bitshift_q32(self, a, b_, out):
        """bitshift de PostScript sobre enteros (desplazamiento aritmetico)."""
        self._q32_to_int(a, 'SH_M0')
        self._q32_to_int(b_, 'SH_M1')
        # limitar desplazamiento a [-64,64]
        self.setc('SH_M2', 64)
        self.slt('SH_M2', 'SH_M1', 'SH_M4')
        self._rama2('SH_M4', lambda: self.setc('SH_M1', 64), lambda: None)
        self.setc('SH_M2', (-64) & ((1 << 64) - 1))
        self.slt('SH_M1', 'SH_M2', 'SH_M4')
        self._rama2('SH_M4', lambda: self.setc('SH_M1', (-64) & ((1 << 64) - 1)), lambda: None)
        self.slt('SH_M1', 'SH_KQ0', 'SH_M4')
        def derecha():
            self.neg('SH_M1', 'SH_M1')
            self.cp('SH_M0', 'SH_M5')
            def paso():
                self.is_neg('SH_M5', 'SH_M6')
                self.shr('SH_M5', 1, 'SH_M7', 'SH_M8')
                def pon_signo():
                    self.add('SH_K63', 'SH_M7')
                self._rama2('SH_M6', pon_signo, lambda: None)
                self.cp('SH_M7', 'SH_M5')
                self.b.sub(self.A('SH_M1'), 1)
            self.b.while_(self.A('SH_M1'), paso)
            self.shl('SH_M5', FBITS, out)
        def izquierda():
            self.cp('SH_M0', 'SH_M5')
            def paso():
                self.cp('SH_M5', 'SH_M6')
                self.clr('SH_M5')
                self.add('SH_M6', 'SH_M5')
                self.add('SH_M6', 'SH_M5')
                self.clr('SH_M6')
                self.b.sub(self.A('SH_M1'), 1)
            self.b.while_(self.A('SH_M1'), paso)
            self.shl('SH_M5', FBITS, out)
        self._rama2('SH_M4', derecha, izquierda)

    # -- acceso al buffer dinamico (base PDF_BASE, indice relativo) -----
    def _buf_leer(self, idx, out):
        import pdfparse as pp
        self.b.clear(self.A('SH_V7'))
        inflate.leer_dinamico(self.b, pp.PDF_BASE, self.A(idx),
                              self.A(out), self.A('SH_V7'))
        self.b.clear(self.A('SH_V7'))

    def _buf_escribir(self, idx, val):
        import pdfparse as pp
        self.cp(idx, 'SH_V6')
        self.cp(val, 'SH_V5')
        self.b.clear(self.A('SH_V7'))
        inflate.escribir_dinamico(self.b, pp.PDF_BASE, self.A('SH_V6'),
                                  self.A('SH_V5'), self.A('SH_V7'))
        self.b.clear(self.A('SH_V7'))
        self.b.clear(self.A('SH_V6'))
        self.b.clear(self.A('SH_V5'))

    def _idx_suma(self, dst, a, off=0):
        """dst = a + off (off constante pequena)."""
        self.cp(a, dst)
        if off:
            self.b.add(self.A(dst), off)

    # -- lectura de numeros PDF a Q20.40 --------------------------------
    def leer_num_pdf_q40(self, pos, out):
        """Lee un numero real del PDF en pos (offset) -> Q20.40 con signo."""
        import pdfparse as pp
        b = self.b
        c = self.c
        pars = self.pars
        pars.saltar_ws(pos)
        # signo
        self.clr('SH_V2')
        pars.leer_pdf(pos, 'SH_C')
        self._eqchar('SH_C', 45, 'SH_W4')
        def menos():
            self.setc('SH_V2', 1)
            b.add(self.A(pos), 1)
        self.if_('SH_W4', menos)
        pars.leer_pdf(pos, 'SH_C')
        self._eqchar('SH_C', 43, 'SH_W4')
        def mas():
            b.add(self.A(pos), 1)
        self.if_('SH_W4', mas)
        # parte entera
        self.clr('SH_W0')
        self.setc('SH_W5', 1)
        def ent_loop():
            self.clr('SH_W5')
            pars.leer_pdf(pos, 'SH_C')
            self._digito('SH_C', 'SH_W4')
            def paso():
                # W0 = W0*10 + digito
                self.cp('SH_W0', 'SH_W6')
                self.clr('SH_W0')
                for _ in range(10):
                    self.add('SH_W6', 'SH_W0')
                self.clr('SH_W6')
                self.cp('SH_C', 'SH_W6')
                self.b.sub(self.A('SH_W6'), 48)
                self.add('SH_W6', 'SH_W0')
                self.clr('SH_W6')
                b.add(self.A(pos), 1)
                self.setc('SH_W5', 1)
            self.if_('SH_W4', paso)
        b.while_(self.A('SH_W5'), ent_loop)
        # fraccion
        self.clr('SH_W1')   # numerador frac
        self.clr('SH_W2')   # cuenta
        pars.leer_pdf(pos, 'SH_C')
        self._eqchar('SH_C', 46, 'SH_W4')  # '.'
        def frac_si():
            b.add(self.A(pos), 1)
            self.setc('SH_W5', 1)
            def frac_loop():
                self.clr('SH_W5')
                pars.leer_pdf(pos, 'SH_C')
                self._digito('SH_C', 'SH_W4')
                def paso():
                    self.lt_u('SH_W2', 'SH_KQ6', 'SH_W4') if False else None
                    # limite 6 digitos
                    self.lt_u('SH_W2', 'SH_K6', 'SH_W7')
                    def anade():
                        self.cp('SH_W1', 'SH_W6')
                        self.clr('SH_W1')
                        for _ in range(10):
                            self.add('SH_W6', 'SH_W1')
                        self.clr('SH_W6')
                        self.cp('SH_C', 'SH_W6')
                        self.b.sub(self.A('SH_W6'), 48)
                        self.add('SH_W6', 'SH_W1')
                        self.clr('SH_W6')
                        b.add(self.A('SH_W2'), 1)
                    self.if_('SH_W7', anade)
                    b.add(self.A(pos), 1)
                    self.setc('SH_W5', 1)
                self.if_('SH_W4', paso)
            b.while_(self.A('SH_W5'), frac_loop)
        self.if_('SH_W4', frac_si)
        # entero << 40 -> S0 y se guarda en V3 (q40_div clobbera S0..S9)
        self.clr('SH_S0')
        self.shl('SH_W0', 16, 'SH_S1')
        self.shl('SH_S1', 16, 'SH_S2')
        self.shl('SH_S2', 8, 'SH_S0')
        self.cp('SH_S0', 'SH_V3')
        # fraccion: (W1 << 40) / 10^W2 usando q40_div
        self.clr('SH_S3')
        self.shl('SH_W1', 16, 'SH_S4')
        self.shl('SH_S4', 16, 'SH_S5')
        self.shl('SH_S5', 8, 'SH_S3')      # fnum Q40
        # denominador = 10^W2 * 2^40
        self.setc('SH_S4', 1)
        self.cp('SH_W2', 'SH_S5')
        def p10():
            self.cp('SH_S4', 'SH_S6')
            self.clr('SH_S4')
            for _ in range(10):
                self.add('SH_S6', 'SH_S4')
            self.clr('SH_S6')
            self.b.sub(self.A('SH_S5'), 1)
        b.while_(self.A('SH_S5'), p10)
        self.clr('SH_S5')
        self.shl('SH_S4', 16, 'SH_S6')
        self.shl('SH_S6', 16, 'SH_S7')
        self.shl('SH_S7', 8, 'SH_S5')
        # si W2==0, frac=0
        self.eq0('SH_W2', 'SH_S6')
        self.clr('SH_S7')
        def hay_frac():
            self.q40_div('SH_S3', 'SH_S5', 'SH_S7')
        self.not_b('SH_S6', 'SH_S1')
        self.if_('SH_S1', hay_frac)
        # total = entero(V3) + fraccion(S7)
        self.add('SH_S7', 'SH_V3')
        # aplicar signo V2
        self.cp('SH_V3', 'SH_S7')
        self.cp('SH_V2', 'SH_S5')
        self.apply_sign_mag('SH_S7', 'SH_S5', out)

    def _eqchar(self, cell, val, out):
        b = self.b
        b.clear(self.A(out))
        b.eq_char(self.A(cell), val, self.A(out),
                  self.A('SH_Z0'), self.A('SH_Z1'))

    def _digito(self, cell, out):
        # out = 1 si 48 <= cell <= 57
        self.lt_u(cell, 'SH_K48', 'SH_AT0')
        self.not_b('SH_AT0', 'SH_AT1')   # >= 48
        self.lt_u(cell, 'SH_K58', 'SH_AT0')  # < 58
        self.b.clear(self.A(out))
        self.band('SH_AT1', 'SH_AT0', out)

    def _clave_q40_array(self, dict_pos, clave, dests, defectos, defs=None):
        """Busca /clave [n0 n1 ...] en dict_pos y lee cada numero a Q40."""
        pars = self.pars
        b = self.b
        for d, v in zip(dests, defectos):
            self.setc(d, v)
        pars.scan_key(dict_pos, clave, b'stream', 'SH_V0', 'SH_OPID')
        def hay():
            pars.saltar_ws('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')  # '['
            self._eqchar('SH_C', 91, 'SH_V4')
            def arr():
                b.add(self.A('SH_V0'), 1)
                for d in dests:
                    self.leer_num_pdf_q40('SH_V0', d)
            self.if_('SH_V4', arr)
        self.if_('SH_OPID', hay)


    def init_constantes(self):
        for n, v in (
                ('SH_KQ0', 0), ('SH_K63', 1 << 63),
                ('SH_KQ1', 1 << FBITS), ('SH_KQ2', 2 << FBITS),
                ('SH_KQ3', 3 << FBITS), ('SH_KQ4', 4 << FBITS),
                ('SH_KQ255', 255 << FBITS),
                ('SH_KH16', 1 << (FBITS - 1)),
                ('SH_K255', 255), ('SH_K48', 48), ('SH_K58', 58),
                ('SH_K6', 6), ('SH_K9', 9),
                ('SH_KDEG', 360 << FBITS), ('SH_KPI', 74961320),
                ('SH_KHALF', 1 << (FBITS - 1)),
                ('SH_KQ180', 180 << FBITS), ('SH_KQ45', 45 << FBITS),
                ('SH_KQ90', 90 << FBITS), ('SH_KQ270', 270 << FBITS),
                ('SH_KQ360', 360 << FBITS),
                ('SH_KTAN22', 1779033704), ('SH_KRAD2DEG', 246083499208),
                ('SH_KINVLN2', 6196328019), ('SH_KLN2', 2977044472),
                ('SH_KINVLN10', 1865280597),
                ('SH_KBIAS', 1 << 62), ('SH_K16', 16), ('SH_KOPL', 1000),
                ('SH_KPILA', MAX_PILA), ('SH_KMARCOS', MAX_MARCOS),
                ('SH_KLLAVES', MAX_LLAVES)):
            self.setc(n, v)
        for i in range(9):
            self.clr('SH_Z%d' % i)
        self.clr('SH_PASOS')
        self.clr('SH_HEAP')
        self.clr('SH_CTE')
        self.clr('SH_CONST')
        for i in range(16):
            self.clr('SH_M%d' % i)

    def _hash_palabra(self, texto):
        h = 0
        for ch in texto.encode():
            h = (h * 33 + ch) & ((1 << 64) - 1)
        return h

    def _palabras(self):
        return {
            'add': 'ADD', 'sub': 'SUB', 'mul': 'MUL', 'div': 'DIV',
            'idiv': 'IDIV', 'mod': 'MOD', 'neg': 'NEG', 'abs': 'ABS',
            'sqrt': 'SQRT', 'sin': 'SIN', 'cos': 'COS',
            'atan': 'ATAN', 'exp': 'EXP', 'ln': 'LN', 'log': 'LOG',
            'ceiling': 'CEILING', 'floor': 'FLOOR', 'round': 'ROUND',
            'truncate': 'TRUNCATE', 'cvi': 'CVI', 'cvr': 'CVR',
            'eq': 'EQ', 'ne': 'NE', 'gt': 'GT', 'ge': 'GE', 'lt': 'LT',
            'le': 'LE', 'and': 'AND', 'or': 'OR', 'not': 'NOT',
            'xor': 'XOR', 'true': 'TRUE', 'false': 'FALSE',
            'bitshift': 'BITSHIFT',
            'if': 'IF', 'ifelse': 'IFELSE', 'repeat': 'REPEAT',
            'for': 'FOR', 'forall': 'FORALL', 'loop': 'LOOP',
            'exit': 'EXIT', 'clear': 'CLEAR',
            'dup': 'DUP', 'exch': 'EXCH', 'pop': 'POP', 'copy': 'COPY',
            'index': 'INDEX', 'roll': 'ROLL', 'count': 'COUNT',
            'array': 'ARRAY', 'string': 'STRING', 'length': 'LENGTH',
            'get': 'GET', 'put': 'PUT',
        }

    def _opcode_cell(self, nombre):
        return OP_ID[nombre] + 1

    def _emitir_prog(self, pc_cell, val_cell):
        # indice = PROG0 + pc
        self.cp('SH_PROG0', 'SH_V0')
        self.add(pc_cell, 'SH_V0')
        self._buf_escribir('SH_V0', val_cell)
        self.clr('SH_V0')

    def _emitir_op(self, nombre):
        """Emite una celda de opcode en prog[PC] y avanza PC."""
        self.setc('SH_V1', self._opcode_cell(nombre))
        self._emitir_prog('SH_PC', 'SH_V1')
        self.b.add(self.A('SH_PC'), 1)
        self.clr('SH_V1')

    def _emitir_lit_raw(self, raw_cell):
        self.cp(raw_cell, 'SH_V1')
        self.add('SH_KBIAS', 'SH_V1')
        self._emitir_prog('SH_PC', 'SH_V1')
        self.b.add(self.A('SH_PC'), 1)
        self.clr('SH_V1')

    def _avanzar_txt(self):
        self.b.add(self.A('SH_TXTPOS'), 1)

    def _compilar_numero(self):
        """Parsea un numero decimal en TXTPOS y emite su literal Q16.16."""
        b = self.b
        self.clr('SH_TB3')  # negativo
        self._buf_leer('SH_TXTPOS', 'SH_C')
        self._eqchar('SH_C', 45, 'SH_TB4')
        def menos():
            self.setc('SH_TB3', 1)
            self._avanzar_txt()
        self.if_('SH_TB4', menos)
        self._buf_leer('SH_TXTPOS', 'SH_C')
        self._eqchar('SH_C', 43, 'SH_TB4')
        def mas():
            self._avanzar_txt()
        self.if_('SH_TB4', mas)
        self.clr('SH_TB0')   # parte entera
        self.clr('SH_AT2')   # digitos enteros acumulados (tope 9)
        self.setc('SH_S6', 1)
        def ent():
            self.clr('SH_S6')
            self._buf_leer('SH_TXTPOS', 'SH_C')
            self._digito('SH_C', 'SH_TB4')
            def paso():
                self.lt_u('SH_AT2', 'SH_K9', 'SH_TB5')
                def acumula():
                    self.cp('SH_TB0', 'SH_S0')
                    self.clr('SH_TB0')
                    for _ in range(10):
                        self.add('SH_S0', 'SH_TB0')
                    self.clr('SH_S0')
                    self.cp('SH_C', 'SH_S0')
                    self.b.sub(self.A('SH_S0'), 48)
                    self.add('SH_S0', 'SH_TB0')
                    self.clr('SH_S0')
                    self.b.add(self.A('SH_AT2'), 1)
                self.if_('SH_TB5', acumula)
                self._avanzar_txt()
                self.setc('SH_S6', 1)
            self.if_('SH_TB4', paso)
        b.while_(self.A('SH_S6'), ent)
        self.clr('SH_TB1')  # frac
        self.clr('SH_TB2')  # cuenta
        self._buf_leer('SH_TXTPOS', 'SH_C')
        self._eqchar('SH_C', 46, 'SH_TB4')
        def frac_si():
            self._avanzar_txt()
            self.setc('SH_S6', 1)
            def frac():
                self.clr('SH_S6')
                self._buf_leer('SH_TXTPOS', 'SH_C')
                self._digito('SH_C', 'SH_TB4')
                def paso():
                    self.lt_u('SH_TB2', 'SH_K9', 'SH_TB5')
                    def anade():
                        self.cp('SH_TB1', 'SH_S0')
                        self.clr('SH_TB1')
                        for _ in range(10):
                            self.add('SH_S0', 'SH_TB1')
                        self.clr('SH_S0')
                        self.cp('SH_C', 'SH_S0')
                        self.b.sub(self.A('SH_S0'), 48)
                        self.add('SH_S0', 'SH_TB1')
                        self.clr('SH_S0')
                        b.add(self.A('SH_TB2'), 1)
                    self.if_('SH_TB5', anade)
                    self._avanzar_txt()
                    self.setc('SH_S6', 1)
                self.if_('SH_TB4', paso)
            b.while_(self.A('SH_S6'), frac)
        self.if_('SH_TB4', frac_si)
        # entero << 32
        self.clr('SH_S0')
        self.shl('SH_TB0', FBITS, 'SH_S0')
        # fraccion = (frac << 32) / 10^count
        self.setc('SH_TB5', 1)  # 1 si count>0
        self.clr('SH_S1')
        self.eq0('SH_TB2', 'SH_TB4')
        self.clr('SH_TB6')
        def frac_q():
            self.cp('SH_TB1', 'SH_S2')
            self.clr('SH_S3')
            self.shl('SH_S2', FBITS, 'SH_S3')
            # denom = 10^count
            self.setc('SH_S4', 1)
            self.cp('SH_TB2', 'SH_S5')
            def p10():
                self.cp('SH_S4', 'SH_S2')
                self.clr('SH_S4')
                for _ in range(10):
                    self.add('SH_S2', 'SH_S4')
                self.clr('SH_S2')
                b.sub(self.A('SH_S5'), 1)
            b.while_(self.A('SH_S5'), p10)
            self.udivmod('SH_S3', 'SH_S4', 'SH_TB6', 'SH_TB7')
        self.not_b('SH_TB4', 'SH_TB5')
        self.if_('SH_TB5', frac_q)
        self.add('SH_TB6', 'SH_S0')
        # signo
        self.clr('SH_V2')
        self.cp('SH_S0', 'SH_V2')
        self.setc('SH_S7', 1)
        self.cp('SH_TB3', 'SH_S4')
        self.not_b('SH_S4', 'SH_S5')
        self.if_('SH_S5', lambda: self.cp('SH_S0', 'SH_V2'))
        def negativo():
            self.neg('SH_S0', 'SH_V2')
        self.if_('SH_S4', negativo)
        self._emitir_lit_raw('SH_V2')
        self.b.add(self.A('SH_NLIT'), 1)

    def _compilar_palabra(self):
        self.clr('SH_TB0')  # hash
        self.clr('SH_TB1')  # longitud
        self.setc('SH_S6', 1)
        def loop():
            self.clr('SH_S6')
            self._buf_leer('SH_TXTPOS', 'SH_C')
            # si C <= 32 o { } % -> fin palabra
            self.setc('SH_TB2', 33)
            self.lt_u('SH_C', 'SH_TB2', 'SH_TB5')
            self._eqchar('SH_C', 123, 'SH_TB6')
            self._eqchar('SH_C', 125, 'SH_TB7')
            self._eqchar('SH_C', 37, 'SH_S0')
            self.bor('SH_TB5', 'SH_TB6', 'SH_S1')
            self.bor('SH_S1', 'SH_TB7', 'SH_S1')
            self.bor('SH_S1', 'SH_S0', 'SH_S1')
            def dentro():
                # hash = hash*33 + C
                self.cp('SH_TB0', 'SH_S2')
                self.clr('SH_TB0')
                for _ in range(33):
                    self.add('SH_S2', 'SH_TB0')
                self.clr('SH_S2')
                self.add('SH_C', 'SH_TB0')
                self.b.add(self.A('SH_TB1'), 1)
                self._avanzar_txt()
                self.setc('SH_S6', 1)
            self.b.clear(self.A('SH_S0'))
            self.b.not_(self.A('SH_S1'), self.A('SH_S0'), self.A('SH_Z0'),
                        self.A('SH_Z1'))
            self.if_('SH_S0', dentro)
        self.b.while_(self.A('SH_S6'), loop)
        # despacho por hash
        self.clr('SH_S7')
        for palabra, opname in self._palabras().items():
            h = self._hash_palabra(palabra)
            self.clr('SH_S5')
            def prueba(opname=opname, h=h):
                self.setc('SH_S4', h)
                self.eq('SH_TB0', 'SH_S4', 'SH_S0')
                def ok():
                    self._emitir_op(opname)
                    self.setc('SH_S7', 1)
                    if opname == 'POP':
                        self.eq0('SH_NLIT', 'SH_D0')
                        self.not_b('SH_D0', 'SH_D1')
                        def dec():
                            self.b.sub(self.A('SH_NLIT'), 1)
                        self.if_('SH_D1', dec)
                    else:
                        self.clr('SH_CONST')
                self.if_('SH_S0', ok)
            self.not_b('SH_S7', 'SH_S5')
            self.if_('SH_S5', prueba)
        self.not_b('SH_S7', 'SH_S5')
        def desconocida():
            self.setc('SH_ABORT', 1)
        self.if_('SH_S5', desconocida)

    def compilar_funcion(self):
        """Compila el texto en TXT0..TXTEND a bytecode en PROG0."""
        b = self.b
        self.clr('SH_ABORT')
        self.clr('SH_CTE')
        self.clr('SH_OUTER')
        self.clr('SH_NLIT')
        self.setc('SH_CONST', 1)
        self.cp('SH_TXT0', 'SH_TXTPOS')
        self.clr('SH_PC')
        self.clr('SH_CSP')
        self.clr('SH_V3')      # cerrado (tras '}' exterior)
        self.setc('SH_S7', 1)

        def rama(cond_cell, fn):
            self.cp(cond_cell, 'SH_D0')
            self.not_b('SH_V4', 'SH_D1')
            self.band('SH_D0', 'SH_D1', 'SH_D0')
            def go():
                fn()
                self.setc('SH_V4', 1)
            self.if_('SH_D0', go)

        def bucle():
            self.clr('SH_S7')
            self.lt_u('SH_TXTPOS', 'SH_TXTEND', 'SH_S0')
            self.eq0('SH_ABORT', 'SH_S1')
            self.eq0('SH_V3', 'SH_S2')
            self.band('SH_S0', 'SH_S1', 'SH_S3')
            self.band('SH_S3', 'SH_S2', 'SH_S4')
            def cuerpo():
                self.clr('SH_V4')
                self._buf_leer('SH_TXTPOS', 'SH_C')
                # 1) '}'
                self._eqchar('SH_C', 125, 'SH_S0')
                def cierra():
                    self._avanzar_txt()
                    self.eq0('SH_CSP', 'SH_S0')
                    self.not_b('SH_S0', 'SH_S1')
                    def exterior():
                        self.setc('SH_V3', 1)
                    self.if_('SH_S0', exterior)
                    def anidado():
                        b.sub(self.A('SH_CSP'), 1)
                        self.cp('SH_OFF', 'SH_V0')
                        self.add('SH_CSP', 'SH_V0')
                        self._buf_leer('SH_V0', 'SH_D2')
                        self._emitir_op('PROC_END')
                        self.cp('SH_PROG0', 'SH_V0')
                        self.add('SH_D2', 'SH_V0')
                        self.cp('SH_PC', 'SH_V1')
                        self._buf_escribir('SH_V0', 'SH_V1')
                    self.if_('SH_S1', anidado)
                rama('SH_S0', cierra)
                # 2) '{'
                self._eqchar('SH_C', 123, 'SH_S0')
                def abre():
                    self._avanzar_txt()
                    self.eq0('SH_PC', 'SH_S1')
                    self.eq0('SH_CSP', 'SH_S2')
                    self.band('SH_S1', 'SH_S2', 'SH_S3')
                    self.eq0('SH_OUTER', 'SH_S4')
                    self.band('SH_S3', 'SH_S4', 'SH_S3')
                    self.not_b('SH_S3', 'SH_S4')
                    def exterior():
                        self.setc('SH_OUTER', 1)
                    self.if_('SH_S3', exterior)
                    def anidado():
                        self.clr('SH_CONST')
                        self.lt_u('SH_CSP', 'SH_KLLAVES', 'SH_S5')
                        self.not_b('SH_S5', 'SH_S4')
                        def cabe():
                            self._emitir_op('PROC_LIT')
                            self.cp('SH_PC', 'SH_D2')   # dir del operando
                            self.clr('SH_V1')
                            self._emitir_prog('SH_PC', 'SH_V1')
                            b.add(self.A('SH_PC'), 1)
                            self.cp('SH_OFF', 'SH_V0')
                            self.add('SH_CSP', 'SH_V0')
                            self._buf_escribir('SH_V0', 'SH_D2')
                            b.add(self.A('SH_CSP'), 1)
                        self.if_('SH_S5', cabe)
                        def desborda():
                            self.setc('SH_ABORT', 1)
                        self.if_('SH_S4', desborda)
                    self.if_('SH_S4', anidado)
                rama('SH_S0', abre)
                # 3) espacio <=32
                self.setc('SH_TB2', 33)
                self.lt_u('SH_C', 'SH_TB2', 'SH_S0')
                def espacio():
                    self._avanzar_txt()
                rama('SH_S0', espacio)
                # 4) comentario %
                self._eqchar('SH_C', 37, 'SH_S0')
                def comentario():
                    self._avanzar_txt()
                    self.setc('SH_S6', 1)
                    def cloop():
                        self.clr('SH_S6')
                        self.lt_u('SH_TXTPOS', 'SH_TXTEND', 'SH_S1')
                        def dentro():
                            self._buf_leer('SH_TXTPOS', 'SH_C')
                            self._eqchar('SH_C', 10, 'SH_S2')
                            self._eqchar('SH_C', 13, 'SH_S3')
                            self.bor('SH_S2', 'SH_S3', 'SH_S4')
                            def sigue():
                                self._avanzar_txt()
                                self.setc('SH_S6', 1)
                            self.not_b('SH_S4', 'SH_S5')
                            self.if_('SH_S5', sigue)
                            def para():
                                self._avanzar_txt()
                                self.setc('SH_V4', 1)
                            self.if_('SH_S4', para)
                        self.if_('SH_S1', dentro)
                    b.while_(self.A('SH_S6'), cloop)
                rama('SH_S0', comentario)
                # 5) numero
                self.setc('SH_TB2', 48)
                self.lt_u('SH_C', 'SH_TB2', 'SH_S0')
                self.setc('SH_TB2', 57)
                self.lt_u('SH_TB2', 'SH_C', 'SH_S1')
                self.not_b('SH_S0', 'SH_S2')
                self.not_b('SH_S1', 'SH_S3')
                self.band('SH_S2', 'SH_S3', 'SH_S4')
                self._eqchar('SH_C', 46, 'SH_S5')
                self._eqchar('SH_C', 43, 'SH_S6')
                self._eqchar('SH_C', 45, 'SH_S7')
                self.bor('SH_S4', 'SH_S5', 'SH_S0')
                self.bor('SH_S0', 'SH_S6', 'SH_S0')
                self.bor('SH_S0', 'SH_S7', 'SH_S0')
                def numero():
                    self._compilar_numero()
                rama('SH_S0', numero)
                # 6) palabra (siempre que no se haya hecho nada)
                self.not_b('SH_V4', 'SH_S0')
                def palabra():
                    self._compilar_palabra()
                rama('SH_S0', palabra)
                self.setc('SH_S7', 1)
            self.if_('SH_S4', cuerpo)
        b.while_(self.A('SH_S7'), bucle)
        # FIN
        self.eq0('SH_ABORT', 'SH_S0')
        def fin_ok():
            self.setc('SH_V1', self._opcode_cell('FIN'))
            self._emitir_prog('SH_PC', 'SH_V1')
            b.add(self.A('SH_PC'), 1)
            self.cp('SH_PC', 'SH_PLEN')
            self.cp('SH_PROG0', 'SH_HEAP')
            self.add('SH_PLEN', 'SH_HEAP')
            b.add(self.A('SH_HEAP'), 16)
            self.clr('SH_V1')
        self.if_('SH_S0', fin_ok)


    # -- pila de datos y marcos de llamada del interprete ---------------
    def _st_idx(self, slot, field, out):
        self.cp('SH_OFF', out)
        self.b.add(self.A(out), PILA_DATOS + field)
        self.add(slot, out)
        self.add(slot, out)

    def _call_idx(self, frame, field, out):
        self.shl(frame, 3, 'SH_AT3')
        self.cp('SH_OFF', out)
        self.b.add(self.A(out), PILA_MARCOS + field)
        self.add('SH_AT3', out)

    def _frame_leer(self, frame, field, out):
        self._call_idx(frame, field, 'SH_V4')
        self._buf_leer('SH_V4', out)

    def _frame_escribir(self, frame, field, val):
        self._call_idx(frame, field, 'SH_V4')
        self._buf_escribir('SH_V4', val)

    def _push(self, tag_cell, val_cell):
        self.lt_u('SH_SP', 'SH_KPILA', 'SH_P1')
        self.not_b('SH_P1', 'SH_P0')
        def haz():
            self._st_idx('SH_SP', 0, 'SH_V4')
            self._buf_escribir('SH_V4', tag_cell)
            self._st_idx('SH_SP', 1, 'SH_V4')
            self._buf_escribir('SH_V4', val_cell)
            self.b.add(self.A('SH_SP'), 1)
        self.if_('SH_P1', haz)
        self.if_('SH_P0', lambda: self.setc('SH_ABORT', 1))

    def _push_num(self, val_cell):
        self.clr('SH_P3')
        self._push('SH_P3', val_cell)

    def _push_proc(self, val_cell):
        self.setc('SH_P3', TAG_PROC)
        self._push('SH_P3', val_cell)

    def _push_bool(self, val_cell):
        self.setc('SH_P3', TAG_BOOL)
        self._push('SH_P3', val_cell)

    def _push_val(self, tag_cell, val_cell):
        self._push(tag_cell, val_cell)

    def _aplicar_rango(self, a, b_, out, modo):
        if modo == 'lt':
            self.slt(a, b_, out)
        elif modo == 'gt':
            self.slt(b_, a, out)
        elif modo == 'le':
            self.slt(b_, a, out)
            self.not_b(out, out)
        elif modo == 'ge':
            self.slt(a, b_, out)
            self.not_b(out, out)
        elif modo == 'eq':
            self.eq(a, b_, out)
        elif modo == 'ne':
            self.eq(a, b_, out)
            self.not_b(out, out)

    def _pop_full(self, tag_out, v_cell):
        """Desapila (tag, valor); si underflow deja tag=0, val=0 y aborta."""
        self.eq0('SH_SP', 'SH_P0')
        self.not_b('SH_P0', 'SH_P1')
        def haz():
            self.b.sub(self.A('SH_SP'), 1)
            self._st_idx('SH_SP', 0, 'SH_V4')
            self._buf_leer('SH_V4', tag_out)
            self._st_idx('SH_SP', 1, 'SH_V4')
            self._buf_leer('SH_V4', v_cell)
        self.if_('SH_P1', haz)
        def vacio():
            self.setc('SH_ABORT', 1)
            self.clr(v_cell)
            self.clr(tag_out)
        self.if_('SH_P0', vacio)

    def _pop_num(self, v_cell):
        self._pop_full('SH_P3', v_cell)
        # acepta numeros (tag 0) y booleanos (tag 2, valor Q32 0/1)
        self.setc('SH_P0', TAG_BOOL)
        self.eq('SH_P3', 'SH_P0', 'SH_P1')
        self.eq0('SH_P3', 'SH_P0')
        self.bor('SH_P0', 'SH_P1', 'SH_P0')
        self.not_b('SH_P0', 'SH_P1')
        self._if_abort('SH_P1')

    def _if_abort(self, cond):
        def haz():
            self.setc('SH_ABORT', 1)
        self.if_(cond, haz)

    def _pop_proc(self, v_cell):
        self._pop_full('SH_P3', v_cell)
        self.setc('SH_D3', TAG_PROC)
        self.eq('SH_P3', 'SH_D3', 'SH_P0')
        self.not_b('SH_P0', 'SH_P1')
        self._if_abort('SH_P1')

    def _pop_to(self, v_cell):
        self._pop_full('SH_P3', v_cell)

    def _marcar(self, op_val, fn):
        self._eqchar('SH_V0', op_val, 'SH_DISP1')
        self.not_b('SH_DISP0', 'SH_DISP2')
        self.band('SH_DISP1', 'SH_DISP2', 'SH_DISP1')
        def go():
            fn()
            self.setc('SH_DISP0', 1)
        self.if_('SH_DISP1', go)

    def _call_push(self, type_val, ret_cell, body_cell, rem_cell,
                   aux1=None, aux2=None, aux3=None):
        self.lt_u('SH_CSP', 'SH_KMARCOS', 'SH_P1')
        self.not_b('SH_P1', 'SH_P0')
        def haz():
            self.cp('SH_OFF', 'SH_V4')
            self.b.add(self.A('SH_V4'), PILA_MARCOS)
            self.shl('SH_CSP', 3, 'SH_AT3')
            self.add('SH_AT3', 'SH_V4')
            vals = (type_val, ret_cell, body_cell, rem_cell,
                    aux1, aux2, aux3)
            for f, vc in enumerate(vals):
                if vc is None:
                    self.clr('SH_AT2')
                    self._buf_escribir('SH_V4', 'SH_AT2')
                else:
                    self._buf_escribir('SH_V4', vc)
                if f < 7:
                    self.b.add(self.A('SH_V4'), 1)
            self.b.add(self.A('SH_CSP'), 1)
        self.if_('SH_P1', haz)
        self.if_('SH_P0', lambda: self.setc('SH_ABORT', 1))

    def q16_mod(self, a, b_, out):
        """resto con signo del dividendo (mod PostScript); b==0 -> 0."""
        self.clr(out)
        self.eq0(b_, 'SH_D0')
        self.not_b('SH_D0', 'SH_D1')
        def haz():
            self.abs_s(a)
            self.cp('SH_W1', 'SH_TB0')
            self.cp('SH_W0', 'SH_TB1')
            self.abs_s(b_)
            self.cp('SH_W0', 'SH_TB2')
            self.udivmod('SH_TB1', 'SH_TB2', 'SH_TB4', 'SH_TB5')
            self.apply_sign_mag('SH_TB5', 'SH_TB0', out)
        self.if_('SH_D1', haz)


    def _leer_slot(self, slot_cell, tag_out, val_out):
        self._st_idx(slot_cell, 0, 'SH_V4')
        self._buf_leer('SH_V4', tag_out)
        self._st_idx(slot_cell, 1, 'SH_V4')
        self._buf_leer('SH_V4', val_out)

    def _escribir_slot(self, slot_cell, tag_cell, val_cell):
        self._st_idx(slot_cell, 0, 'SH_V4')
        self._buf_escribir('SH_V4', tag_cell)
        self._st_idx(slot_cell, 1, 'SH_V4')
        self._buf_escribir('SH_V4', val_cell)

    def _leer_slot(self, slot_cell, tag_out, val_out):
        self._st_idx(slot_cell, 0, 'SH_V4')
        self._buf_leer('SH_V4', tag_out)
        self._st_idx(slot_cell, 1, 'SH_V4')
        self._buf_leer('SH_V4', val_out)

    def _escribir_slot(self, slot_cell, tag_cell, val_cell):
        self._st_idx(slot_cell, 0, 'SH_V4')
        self._buf_escribir('SH_V4', tag_cell)
        self._st_idx(slot_cell, 1, 'SH_V4')
        self._buf_escribir('SH_V4', val_cell)

    def _vm_roll_real(self):
        # pila: ... n j
        self._pop_num('SH_V1')
        self._pop_num('SH_V0')
        self.slt('SH_V0', 'SH_KQ0', 'SH_D0')
        self._if_abort('SH_D0')
        self.shr('SH_V0', FBITS, 'SH_TB0', 'SH_TB1')
        self.eq0('SH_TB0', 'SH_D0')
        self.not_b('SH_D0', 'SH_D1')
        def haz():
            self.lt_u('SH_SP', 'SH_TB0', 'SH_D0')
            self._if_abort('SH_D0')
            self.slt('SH_V1', 'SH_KQ0', 'SH_D1')
            self.cp('SH_D1', 'SH_TB2')
            self.if_('SH_D1', lambda: self.neg('SH_V1', 'SH_V1'))
            self.shr('SH_V1', FBITS, 'SH_TB1', 'SH_TB12')
            self.udivmod('SH_TB1', 'SH_TB0', 'SH_TB11', 'SH_TB12')
            self.cp('SH_TB12', 'SH_TB3')
            self.cp('SH_SP', 'SH_TB5')
            self.sub_u('SH_TB5', 'SH_TB5', 'SH_TB0')
            def un_paso():
                self.eq0('SH_TB2', 'SH_D0')
                def pos():
                    self.cp('SH_TB5', 'SH_TB4')
                    self.add('SH_TB0', 'SH_TB4')
                    self.b.sub(self.A('SH_TB4'), 1)
                    self._leer_slot('SH_TB4', 'SH_TB8', 'SH_TB9')
                    self.cp('SH_TB0', 'SH_TB4')
                    self.b.sub(self.A('SH_TB4'), 1)
                    def cuerpo_k():
                        self.cp('SH_TB5', 'SH_TB10')
                        self.add('SH_TB4', 'SH_TB10')
                        self.cp('SH_TB10', 'SH_TB14')
                        self.b.sub(self.A('SH_TB14'), 1)
                        self._leer_slot('SH_TB14', 'SH_TB6', 'SH_TB7')
                        self._escribir_slot('SH_TB10', 'SH_TB6', 'SH_TB7')
                        self.b.sub(self.A('SH_TB4'), 1)
                    self.b.while_(self.A('SH_TB4'), cuerpo_k)
                    self._escribir_slot('SH_TB5', 'SH_TB8', 'SH_TB9')
                def neg():
                    self._leer_slot('SH_TB5', 'SH_TB8', 'SH_TB9')
                    self.cp('SH_TB0', 'SH_TB10')
                    self.b.sub(self.A('SH_TB10'), 1)
                    self.clr('SH_TB4')
                    self.setc('SH_TB13', 1)
                    def loop_k():
                        self.clr('SH_TB13')
                        self.lt_u('SH_TB4', 'SH_TB10', 'SH_D0')
                        def dentro():
                            self.cp('SH_TB5', 'SH_TB11')
                            self.add('SH_TB4', 'SH_TB11')
                            self.cp('SH_TB11', 'SH_TB14')
                            self.b.add(self.A('SH_TB14'), 1)
                            self._leer_slot('SH_TB14', 'SH_TB6', 'SH_TB7')
                            self._escribir_slot('SH_TB11', 'SH_TB6', 'SH_TB7')
                            self.b.add(self.A('SH_TB4'), 1)
                            self.setc('SH_TB13', 1)
                        self.if_('SH_D0', dentro)
                    self.b.while_(self.A('SH_TB13'), loop_k)
                    self.cp('SH_TB5', 'SH_TB11')
                    self.add('SH_TB0', 'SH_TB11')
                    self.b.sub(self.A('SH_TB11'), 1)
                    self._escribir_slot('SH_TB11', 'SH_TB8', 'SH_TB9')
                self.not_b('SH_D0', 'SH_D1')
                self.if_('SH_D0', pos)
                self.if_('SH_D1', neg)
                self.b.sub(self.A('SH_TB3'), 1)
            self.b.while_(self.A('SH_TB3'), un_paso)
        self.if_('SH_D1', haz)

    def _vm_copy(self):
        self._pop_num('SH_V0')
        self.slt('SH_V0', 'SH_KQ0', 'SH_D0')
        self._if_abort('SH_D0')
        self.shr('SH_V0', FBITS, 'SH_TB0', 'SH_TB1')
        self.eq0('SH_TB0', 'SH_D0')
        self.not_b('SH_D0', 'SH_D1')
        def haz():
            self.lt_u('SH_SP', 'SH_TB0', 'SH_D0')
            self._if_abort('SH_D0')
            self.cp('SH_SP', 'SH_TB1')
            self.sub_u('SH_TB1', 'SH_TB1', 'SH_TB0')
            self.clr('SH_TB2')
            self.setc('SH_TB3', 1)
            def paso():
                self.clr('SH_TB3')
                self.lt_u('SH_TB2', 'SH_TB0', 'SH_D0')
                def dentro():
                    self.cp('SH_TB1', 'SH_TB4')
                    self.add('SH_TB2', 'SH_TB4')
                    self._leer_slot('SH_TB4', 'SH_D2', 'SH_V0')
                    self._push('SH_D2', 'SH_V0')
                    self.b.add(self.A('SH_TB2'), 1)
                    self.setc('SH_TB3', 1)
                self.if_('SH_D0', dentro)
            self.b.while_(self.A('SH_TB3'), paso)
        self.if_('SH_D1', haz)

    def _vm_index(self):
        self._pop_num('SH_V0')
        self.slt('SH_V0', 'SH_KQ0', 'SH_D0')
        self._if_abort('SH_D0')
        self.shr('SH_V0', FBITS, 'SH_TB0', 'SH_TB1')
        self.lt_u('SH_TB0', 'SH_SP', 'SH_D0')
        self.not_b('SH_D0', 'SH_D1')
        self._if_abort('SH_D1')
        def haz():
            self.cp('SH_SP', 'SH_TB1')
            self.b.sub(self.A('SH_TB1'), 1)
            self.sub_u('SH_TB1', 'SH_TB1', 'SH_TB0')
            self._leer_slot('SH_TB1', 'SH_D2', 'SH_V0')
            self._push('SH_D2', 'SH_V0')
        self.if_('SH_D0', haz)

    def _vm_dup(self):
        self.eq0('SH_SP', 'SH_D0')
        self.not_b('SH_D0', 'SH_D1')
        def haz():
            self.cp('SH_SP', 'SH_V2')
            self.b.sub(self.A('SH_V2'), 1)
            self._leer_slot('SH_V2', 'SH_D2', 'SH_V1')
            self._push('SH_D2', 'SH_V1')
        self.if_('SH_D1', haz)
        self._if_abort('SH_D0')

    def _vm_exch(self):
        self.setc('SH_TB0', 2)
        self.lt_u('SH_SP', 'SH_TB0', 'SH_D0')
        self.not_b('SH_D0', 'SH_D1')
        self._if_abort('SH_D0')
        def haz():
            self.cp('SH_SP', 'SH_V2')
            self.b.sub(self.A('SH_V2'), 1)
            self.cp('SH_V2', 'SH_V3')
            self.b.sub(self.A('SH_V3'), 1)
            self._leer_slot('SH_V2', 'SH_TB8', 'SH_V0')
            self._leer_slot('SH_V3', 'SH_TB9', 'SH_V1')
            self._escribir_slot('SH_V2', 'SH_TB9', 'SH_V1')
            self._escribir_slot('SH_V3', 'SH_TB8', 'SH_V0')
        self.if_('SH_D1', haz)

    def _push_elemento(self, cont_tag, cont_addr, idx_plain):
        """Lee el elemento idx de un array/string y lo apila."""
        self.cp(cont_addr, 'SH_TB9')
        self.b.add(self.A('SH_TB9'), 1)
        self.setc('SH_TB13', TAG_ARRAY)
        self.eq(cont_tag, 'SH_TB13', 'SH_D0')
        def es_array():
            self.cp(idx_plain, 'SH_TB10')
            self.add(idx_plain, 'SH_TB10')
            self.add('SH_TB10', 'SH_TB9')
            self._buf_leer('SH_TB9', 'SH_TB11')
            self.b.add(self.A('SH_TB9'), 1)
            self._buf_leer('SH_TB9', 'SH_TB12')
            self._push_val('SH_TB11', 'SH_TB12')
        def es_str():
            self.add(idx_plain, 'SH_TB9')
            self._buf_leer('SH_TB9', 'SH_TB11')
            self.shl('SH_TB11', FBITS, 'SH_TB12')
            self._push_num('SH_TB12')
        self._rama2('SH_D0', es_array, es_str)

    def _vm_proc_end(self):
        self.eq0('SH_CSP', 'SH_D0')
        def sin_marcos():
            self.cp('SH_PLEN', 'SH_PC')
        def con_marcos():
            self.cp('SH_CSP', 'SH_TB0')
            self.b.sub(self.A('SH_TB0'), 1)
            for f in range(7):
                self._frame_leer('SH_TB0', f, 'SH_TB%d' % (f + 1))
            # TB1 tipo, TB2 ret, TB3 body, TB4 rem, TB5..7 aux
            def fin_frame():
                self.b.sub(self.A('SH_CSP'), 1)
                self.cp('SH_TB2', 'SH_PC')
            def tipo0():
                fin_frame()
            def tipo1():
                self.eq0('SH_TB4', 'SH_D0')
                def termina():
                    fin_frame()
                def sigue():
                    self.b.sub(self.A('SH_TB4'), 1)
                    self._frame_escribir('SH_TB0', 3, 'SH_TB4')
                    self.cp('SH_TB3', 'SH_PC')
                self._rama2('SH_D0', termina, sigue)
            def tipo2():
                self.cp('SH_TB5', 'SH_TB8')
                self.add('SH_TB6', 'SH_TB8')     # nuevo = actual + inc
                self._frame_escribir('SH_TB0', 4, 'SH_TB8')
                self.slt('SH_TB6', 'SH_KQ0', 'SH_D0')  # inc < 0
                def inc_neg():
                    self.slt('SH_TB8', 'SH_TB7', 'SH_D1')  # nuevo < limite
                    def para():
                        fin_frame()
                    def sigue():
                        self._push_num('SH_TB8')
                        self.cp('SH_TB3', 'SH_PC')
                    self._rama2('SH_D1', para, sigue)
                def inc_no_neg():
                    self.slt('SH_TB7', 'SH_TB8', 'SH_D1')  # limite < nuevo
                    def para():
                        fin_frame()
                    def sigue():
                        self._push_num('SH_TB8')
                        self.cp('SH_TB3', 'SH_PC')
                    self._rama2('SH_D1', para, sigue)
                self._rama2('SH_D0', inc_neg, inc_no_neg)
            def tipo3():
                self.cp('SH_TB4', 'SH_TB8')
                self.b.add(self.A('SH_TB8'), 1)  # idx siguiente
                self.slt('SH_TB8', 'SH_TB7', 'SH_D0')  # idx < longitud
                def sigue():
                    self._frame_escribir('SH_TB0', 3, 'SH_TB8')
                    self._push_elemento('SH_TB5', 'SH_TB6', 'SH_TB8')
                    self.cp('SH_TB3', 'SH_PC')
                def termina():
                    fin_frame()
                self._rama2('SH_D0', sigue, termina)
            def tipo4():
                self.cp('SH_TB3', 'SH_PC')
            def check(t, cell, fn):
                self.setc('SH_TB13', t)
                self.eq('SH_TB1', 'SH_TB13', cell)
                self.if_(cell, fn)
            check(0, 'SH_M0', tipo0)
            check(1, 'SH_M1', tipo1)
            check(2, 'SH_M2', tipo2)
            check(3, 'SH_M3', tipo3)
            check(4, 'SH_M4', tipo4)
        self._rama2('SH_D0', sin_marcos, con_marcos)

    def _vm_if(self, es_ifelse=False):
        if not es_ifelse:
            self._pop_proc('SH_V0')
            self._pop_num('SH_V1')
            self.eq0('SH_V1', 'SH_D0')
            self.not_b('SH_D0', 'SH_D1')
            def llama():
                self.clr('SH_V2')
                self.clr('SH_V3')
                self._call_push('SH_V2', 'SH_PC', 'SH_V0', 'SH_V3')
                self.cp('SH_V0', 'SH_PC')
            self.if_('SH_D1', llama)
        else:
            self._pop_proc('SH_V0')
            self._pop_proc('SH_V2')
            self._pop_num('SH_V1')
            self.eq0('SH_V1', 'SH_D0')
            self.not_b('SH_D0', 'SH_D1')
            self.clr('SH_V3')
            self.if_('SH_D1', lambda: self.cp('SH_V2', 'SH_V3'))
            self.if_('SH_D0', lambda: self.cp('SH_V0', 'SH_V3'))
            self.clr('SH_V2')
            self.clr('SH_V0')
            self._call_push('SH_V0', 'SH_PC', 'SH_V3', 'SH_V2')
            self.cp('SH_V3', 'SH_PC')

    def _vm_repeat(self):
        self._pop_proc('SH_V0')
        self._pop_num('SH_V1')
        self.slt('SH_V1', 'SH_KQ0', 'SH_D0')
        self.not_b('SH_D0', 'SH_D1')
        def haz():
            self.shr('SH_V1', FBITS, 'SH_V2', 'SH_V3')
            self.eq0('SH_V2', 'SH_D0')
            self.not_b('SH_D0', 'SH_P4')
            def tipos():
                self.cp('SH_V2', 'SH_V3')
                self.b.sub(self.A('SH_V3'), 1)
                self.setc('SH_V2', 1)
                self.clr('SH_AT2')
                self._call_push('SH_V2', 'SH_PC', 'SH_V0', 'SH_V3',
                                'SH_AT2', 'SH_AT2', 'SH_AT2')
                self.cp('SH_V0', 'SH_PC')
            self.if_('SH_P4', tipos)
        self.if_('SH_D1', haz)

    def _vm_for(self):
        # pila: ... init inc limit proc
        self._pop_proc('SH_V0')
        self._pop_num('SH_V3')   # limit
        self._pop_num('SH_V2')   # inc
        self._pop_num('SH_V1')   # init
        def lanzar():
            self.setc('SH_D0', 2)
            self.clr('SH_D1')
            self._call_push('SH_D0', 'SH_PC', 'SH_V0', 'SH_D1',
                            'SH_V1', 'SH_V2', 'SH_V3')
            self._push_num('SH_V1')
            self.cp('SH_V0', 'SH_PC')
        self.slt('SH_V2', 'SH_KQ0', 'SH_D0')  # inc < 0
        def inc_neg():
            self.slt('SH_V1', 'SH_V3', 'SH_D1')  # init < limit -> nada
            self._rama2('SH_D1', lambda: None, lanzar)
        def inc_no_neg():
            self.slt('SH_V3', 'SH_V1', 'SH_D1')  # limit < init -> nada
            self._rama2('SH_D1', lambda: None, lanzar)
        self._rama2('SH_D0', inc_neg, inc_no_neg)

    def _vm_forall(self):
        # pila: ... array/string proc
        self._pop_proc('SH_V0')
        self._pop_full('SH_V1', 'SH_V2')  # tag, puntero
        self.setc('SH_TB13', TAG_ARRAY)
        self.eq('SH_V1', 'SH_TB13', 'SH_D0')
        self.setc('SH_TB13', TAG_STR)
        self.eq('SH_V1', 'SH_TB13', 'SH_D1')
        self.bor('SH_D0', 'SH_D1', 'SH_D2')
        self.not_b('SH_D2', 'SH_D3')
        def invalido():
            self.setc('SH_ABORT', 1)
        def valido():
            self._buf_leer('SH_V2', 'SH_TB8')  # longitud (entero plano)
            self.eq0('SH_TB8', 'SH_D0')
            def vacio():
                pass
            def no_vacio():
                self.setc('SH_D1', 3)
                self.setc('SH_D2', 0)
                self.clr('SH_D3')
                self._call_push('SH_D1', 'SH_PC', 'SH_V0', 'SH_D3',
                                'SH_V1', 'SH_V2', 'SH_TB8')
                self._push_elemento('SH_V1', 'SH_V2', 'SH_D3')
                self.cp('SH_V0', 'SH_PC')
            self._rama2('SH_D0', vacio, no_vacio)
        self._rama2('SH_D3', invalido, valido)

    def _vm_loop(self):
        self._pop_proc('SH_V0')
        self.setc('SH_D0', 4)
        self.clr('SH_D1')
        self._call_push('SH_D0', 'SH_PC', 'SH_V0', 'SH_D1')
        self.cp('SH_V0', 'SH_PC')

    def _vm_exit(self):
        self.eq0('SH_CSP', 'SH_D0')
        def sin_marcos():
            self.setc('SH_ABORT', 1)
        def con_marcos():
            self.cp('SH_CSP', 'SH_TB0')
            self.b.sub(self.A('SH_TB0'), 1)
            self.setc('SH_TB1', 1)   # 1 = no encontrado
            self.setc('SH_TB2', 1)   # 1 = seguir buscando
            def loop():
                self.clr('SH_TB2')
                self.slt('SH_TB0', 'SH_KQ0', 'SH_D0')  # indice < 0
                self.not_b('SH_D0', 'SH_D0')
                def dentro():
                    self._frame_leer('SH_TB0', 0, 'SH_TB3')
                    self.setc('SH_TB4', 1)
                    self.slt('SH_TB3', 'SH_TB4', 'SH_D1')  # tipo < 1
                    self.not_b('SH_D1', 'SH_D1')
                    self.setc('SH_TB4', 5)
                    self.slt('SH_TB3', 'SH_TB4', 'SH_D2')  # tipo < 5
                    self.band('SH_D1', 'SH_D2', 'SH_D3')
                    def es_loop():
                        self.cp('SH_TB0', 'SH_CSP')
                        self._frame_leer('SH_TB0', 1, 'SH_TB5')
                        self.cp('SH_TB5', 'SH_PC')
                        self.clr('SH_TB1')
                    def no_es():
                        self.b.sub(self.A('SH_TB0'), 1)
                        self.setc('SH_TB2', 1)
                    self._rama2('SH_D3', es_loop, no_es)
                self._rama2('SH_D0', dentro, lambda: None)
            self.b.while_(self.A('SH_TB2'), loop)
            self.eq0('SH_TB1', 'SH_D0')
            def no_encontrado():
                self.setc('SH_ABORT', 1)
            self._rama2('SH_D0', lambda: None, no_encontrado)
        self._rama2('SH_D0', sin_marcos, con_marcos)

    def _vm_array_string(self, es_string=False):
        self._pop_num('SH_V0')
        self._q32_to_int('SH_V0', 'SH_TB8')     # n entero plano
        self.slt('SH_TB8', 'SH_KQ0', 'SH_D0')   # n < 0
        self.setc('SH_TB9', MAX_HEAP)
        self.slt('SH_TB9', 'SH_TB8', 'SH_D1')   # n > MAX_HEAP
        self.bor('SH_D0', 'SH_D1', 'SH_D2')
        def invalido():
            self.setc('SH_ABORT', 1)
        def valido():
            self.cp('SH_TB8', 'SH_TB9')
            if not es_string:
                self.add('SH_TB8', 'SH_TB9')    # 2*n
            self.b.add(self.A('SH_TB9'), 1)      # celdas = 1 + n*(1|2)
            self.cp('SH_HEAP', 'SH_TB10')
            self.add('SH_TB9', 'SH_TB10')        # fin
            self.setc('SH_TB11', ZONA_MAX - 64)
            self.slt('SH_TB10', 'SH_TB11', 'SH_D3')
            def cabe():
                self.cp('SH_HEAP', 'SH_TB12')
                self._buf_escribir('SH_TB12', 'SH_TB8')  # longitud
                self.cp('SH_TB9', 'SH_TB13')
                self.b.sub(self.A('SH_TB13'), 1)
                self.cp('SH_TB12', 'SH_TB14')
                self.b.add(self.A('SH_TB14'), 1)
                self.clr('SH_AT2')
                def limpia():
                    self._buf_escribir('SH_TB14', 'SH_AT2')
                    self.b.add(self.A('SH_TB14'), 1)
                    self.b.sub(self.A('SH_TB13'), 1)
                self.b.while_(self.A('SH_TB13'), limpia)
                self.cp('SH_TB9', 'SH_TB15')
                self.add('SH_TB15', 'SH_HEAP')
                self.setc('SH_P3', TAG_STR if es_string else TAG_ARRAY)
                self._push_val('SH_P3', 'SH_TB12')
            def no_cabe():
                self.setc('SH_ABORT', 1)
            self._rama2('SH_D3', cabe, no_cabe)
        self._rama2('SH_D2', invalido, valido)

    def _vm_length(self):
        self._pop_full('SH_V0', 'SH_V1')
        self.setc('SH_TB13', TAG_ARRAY)
        self.eq('SH_V0', 'SH_TB13', 'SH_D0')
        self.setc('SH_TB13', TAG_STR)
        self.eq('SH_V0', 'SH_TB13', 'SH_D1')
        self.bor('SH_D0', 'SH_D1', 'SH_D2')
        def invalido():
            self.setc('SH_ABORT', 1)
        def valido():
            self._buf_leer('SH_V1', 'SH_TB8')
            self.shl('SH_TB8', FBITS, 'SH_TB9')
            self._push_num('SH_TB9')
        self._rama2('SH_D2', valido, invalido)

    def _get_elemento(self, cont_tag, cont_addr, idx_plain):
        self.cp(cont_addr, 'SH_TB9')
        self.b.add(self.A('SH_TB9'), 1)
        self.setc('SH_TB13', TAG_ARRAY)
        self.eq(cont_tag, 'SH_TB13', 'SH_D0')
        def es_array():
            self.cp(idx_plain, 'SH_TB10')
            self.add(idx_plain, 'SH_TB10')
            self.add('SH_TB10', 'SH_TB9')
            self._buf_leer('SH_TB9', 'SH_TB11')
            self.b.add(self.A('SH_TB9'), 1)
            self._buf_leer('SH_TB9', 'SH_TB12')
            self._push_val('SH_TB11', 'SH_TB12')
        def es_str():
            self.add(idx_plain, 'SH_TB9')
            self._buf_leer('SH_TB9', 'SH_TB11')
            self.shl('SH_TB11', FBITS, 'SH_TB12')
            self._push_num('SH_TB12')
        self._rama2('SH_D0', es_array, es_str)

    def _vm_get(self):
        self._pop_num('SH_V1')
        self._pop_full('SH_V0', 'SH_V2')
        self.setc('SH_TB13', TAG_ARRAY)
        self.eq('SH_V0', 'SH_TB13', 'SH_D0')
        self.setc('SH_TB13', TAG_STR)
        self.eq('SH_V0', 'SH_TB13', 'SH_D1')
        self.bor('SH_D0', 'SH_D1', 'SH_D2')
        self.not_b('SH_D2', 'SH_D3')
        def invalido():
            self.setc('SH_ABORT', 1)
        def valido():
            self._q32_to_int('SH_V1', 'SH_TB8')
            self._buf_leer('SH_V2', 'SH_TB9')  # longitud
            self.slt('SH_TB8', 'SH_KQ0', 'SH_D0')  # idx < 0
            self.slt('SH_TB8', 'SH_TB9', 'SH_D1')  # idx < longitud
            self.not_b('SH_D1', 'SH_D1')
            self.bor('SH_D0', 'SH_D1', 'SH_D2')
            def dentro():
                self._get_elemento('SH_V0', 'SH_V2', 'SH_TB8')
            self._rama2('SH_D2', invalido, dentro)
        self._rama2('SH_D3', invalido, valido)

    def _vm_put(self):
        self._pop_full('SH_TB8', 'SH_TB9')   # valor: tag, val
        self._pop_num('SH_V1')               # indice
        self._pop_full('SH_V0', 'SH_V2')     # contenedor: tag, addr
        self.setc('SH_TB13', TAG_ARRAY)
        self.eq('SH_V0', 'SH_TB13', 'SH_D0')
        self.setc('SH_TB13', TAG_STR)
        self.eq('SH_V0', 'SH_TB13', 'SH_D1')
        self.bor('SH_D0', 'SH_D1', 'SH_D2')
        self.not_b('SH_D2', 'SH_D3')
        def invalido():
            self.setc('SH_ABORT', 1)
        def valido():
            self._q32_to_int('SH_V1', 'SH_TB10')
            self._buf_leer('SH_V2', 'SH_TB11')
            self.slt('SH_TB10', 'SH_KQ0', 'SH_D0')
            self.slt('SH_TB10', 'SH_TB11', 'SH_D1')  # idx < longitud
            self.not_b('SH_D1', 'SH_D1')
            self.bor('SH_D0', 'SH_D1', 'SH_D2')
            def dentro():
                self.setc('SH_TB13', TAG_ARRAY)
                self.eq('SH_V0', 'SH_TB13', 'SH_D0')
                def es_array():
                    self.cp('SH_V2', 'SH_TB12')
                    self.b.add(self.A('SH_TB12'), 1)
                    self.cp('SH_TB10', 'SH_TB14')
                    self.add('SH_TB10', 'SH_TB14')
                    self.add('SH_TB14', 'SH_TB12')
                    self._buf_escribir('SH_TB12', 'SH_TB8')
                    self.b.add(self.A('SH_TB12'), 1)
                    self._buf_escribir('SH_TB12', 'SH_TB9')
                def es_str():
                    # valor numerico (tag 0 o 2) entero 0..255
                    def no_num():
                        self.setc('SH_ABORT', 1)
                    def num_ok():
                        self._q32_to_int('SH_TB9', 'SH_TB12')
                        self.slt('SH_TB12', 'SH_KQ0', 'SH_D1')
                        self.setc('SH_TB13', 255)
                        self.slt('SH_TB13', 'SH_TB12', 'SH_D2')
                        self.bor('SH_D1', 'SH_D2', 'SH_D3')
                        def fuera():
                            self.setc('SH_ABORT', 1)
                        def escribe():
                            self.cp('SH_V2', 'SH_TB14')
                            self.b.add(self.A('SH_TB14'), 1)
                            self.add('SH_TB10', 'SH_TB14')
                            self._buf_escribir('SH_TB14', 'SH_TB12')
                        self._rama2('SH_D3', fuera, escribe)
                    self.setc('SH_TB13', TAG_BOOL)
                    self.eq('SH_TB8', 'SH_TB13', 'SH_D1')
                    self.eq0('SH_TB8', 'SH_D2')
                    self.bor('SH_D2', 'SH_D1', 'SH_D3')
                    self._rama2('SH_D3', num_ok, no_num)
                self._rama2('SH_D0', es_array, es_str)
            self._rama2('SH_D2', invalido, dentro)
        self._rama2('SH_D3', invalido, valido)

    def _vm_logic(self, modo):
        # binarias: and, or, xor; con booleanos -> booleanos; si no, bits
        self._pop_full('SH_TB0', 'SH_TB1')   # b
        self._pop_full('SH_TB2', 'SH_TB3')   # a
        self.setc('SH_TB4', TAG_BOOL)
        self.eq('SH_TB0', 'SH_TB4', 'SH_D0')
        self.eq('SH_TB2', 'SH_TB4', 'SH_D1')
        self.band('SH_D0', 'SH_D1', 'SH_D2')
        def booleanos():
            self.is_true('SH_TB3', 'SH_TB5')
            self.is_true('SH_TB1', 'SH_TB6')
            if modo == 'and':
                self.band('SH_TB5', 'SH_TB6', 'SH_TB7')
            elif modo == 'or':
                self.bor('SH_TB5', 'SH_TB6', 'SH_TB7')
            else:
                self.bor('SH_TB5', 'SH_TB6', 'SH_TB8')
                self.band('SH_TB5', 'SH_TB6', 'SH_TB9')
                self.not_b('SH_TB9', 'SH_TB9')
                self.band('SH_TB8', 'SH_TB9', 'SH_TB7')
            self.shl('SH_TB7', FBITS, 'SH_TB8')
            self._push_bool('SH_TB8')
        def numeros():
            self._q32_to_int('SH_TB2', 'SH_TB5')
            self._q32_to_int('SH_TB3', 'SH_TB6')
            self._bit_op('SH_TB5', 'SH_TB6', 'SH_TB7', modo)
            self._int_to_q32('SH_TB7', 'SH_TB8')
            self._push_num('SH_TB8')
        self._rama2('SH_D2', booleanos, numeros)

    def _vm_not(self):
        self._pop_full('SH_TB0', 'SH_TB1')
        self.setc('SH_TB4', TAG_BOOL)
        self.eq('SH_TB0', 'SH_TB4', 'SH_D0')
        def booleano():
            self.is_true('SH_TB1', 'SH_TB5')
            self.not_b('SH_TB5', 'SH_TB6')
            self.shl('SH_TB6', FBITS, 'SH_TB7')
            self._push_bool('SH_TB7')
        def numero():
            self._q32_to_int('SH_TB1', 'SH_TB5')
            self.neg('SH_TB5', 'SH_TB6')
            self.b.sub(self.A('SH_TB6'), 1)
            self._int_to_q32('SH_TB6', 'SH_TB7')
            self._push_num('SH_TB7')
        self._rama2('SH_D0', booleano, numero)

    def _despachar_opcode(self):
        """Despacha SH_V0 (opcode >=1) sobre la pila/estado del VM."""
        def binaria(opname, fn):
            def h():
                self._pop_num('SH_V1')
                self._pop_num('SH_V0')
                fn()
                self._push_num('SH_V2')
            self._marcar(self._opcode_cell(opname), h)
        def unaria(opname, fn):
            def h():
                self._pop_num('SH_V0')
                fn()
                self._push_num('SH_V1')
            self._marcar(self._opcode_cell(opname), h)
        def simple(opname, fn):
            def h():
                fn()
            self._marcar(self._opcode_cell(opname), h)

        simple('FIN', lambda: self.cp('SH_PLEN', 'SH_PC'))
        def h_proc_lit():
            self.cp('SH_PROG0', 'SH_V4')
            self.add('SH_PC', 'SH_V4')
            self._buf_leer('SH_V4', 'SH_V0')
            self.b.add(self.A('SH_PC'), 1)
            self.cp('SH_PC', 'SH_V1')
            self._push_proc('SH_V1')
            self.cp('SH_V0', 'SH_PC')
        simple('PROC_LIT', h_proc_lit)
        simple('PROC_END', self._vm_proc_end)
        # pila
        def h_pop():
            self._pop_to('SH_V0')
        simple('POP', h_pop)
        simple('DUP', self._vm_dup)
        simple('EXCH', self._vm_exch)
        simple('CLEAR', lambda: self.clr('SH_SP'))
        simple('COPY', self._vm_copy)
        simple('INDEX', self._vm_index)
        simple('ROLL', self._vm_roll_real)
        def h_count():
            self.shl('SH_SP', FBITS, 'SH_V1')
            self._push_num('SH_V1')
        simple('COUNT', h_count)
        # aritmetica
        binaria('ADD', lambda: (self.cp('SH_V0', 'SH_V2'), self.add('SH_V1', 'SH_V2')))
        binaria('SUB', lambda: self.sub_u('SH_V2', 'SH_V0', 'SH_V1'))
        binaria('MUL', lambda: self.q32_mul('SH_V0', 'SH_V1', 'SH_V2'))
        binaria('DIV', lambda: self.q32_div('SH_V0', 'SH_V1', 'SH_V2'))
        binaria('IDIV', lambda: (self.q32_div('SH_V0', 'SH_V1', 'SH_V2'),
                                 self.trunc_q16('SH_V2', 'SH_V2')))
        binaria('MOD', lambda: self.q16_mod('SH_V0', 'SH_V1', 'SH_V2'))
        unaria('NEG', lambda: self.neg('SH_V0', 'SH_V1'))
        unaria('ABS', lambda: self.q16_abs('SH_V0', 'SH_V1'))
        unaria('SQRT', lambda: self.q16_sqrt('SH_V0', 'SH_V1'))
        unaria('SIN', lambda: self.sin_q16('SH_V0', 'SH_V1'))
        unaria('COS', lambda: self.cos_q16('SH_V0', 'SH_V1'))
        def h_atan():
            self._pop_num('SH_V1')
            self._pop_num('SH_V0')
            self.atan_q32('SH_V0', 'SH_V1', 'SH_V2')
            self._push_num('SH_V2')
        self._marcar(self._opcode_cell('ATAN'), h_atan)
        unaria('EXP', lambda: self.exp_q32('SH_V0', 'SH_V1'))
        unaria('LN', lambda: self.ln_q32('SH_V0', 'SH_V1'))
        unaria('LOG', lambda: self.log_q32('SH_V0', 'SH_V1'))
        unaria('CEILING', lambda: self.ceil_q16('SH_V0', 'SH_V1'))
        unaria('FLOOR', lambda: self.floor_q16('SH_V0', 'SH_V1'))
        unaria('ROUND', lambda: self.round_q16('SH_V0', 'SH_V1'))
        unaria('TRUNCATE', lambda: self.trunc_q16('SH_V0', 'SH_V1'))
        unaria('CVI', lambda: self.trunc_q16('SH_V0', 'SH_V1'))
        unaria('CVR', lambda: self.cp('SH_V0', 'SH_V1'))
        def h_bitshift():
            self._pop_num('SH_V1')
            self._pop_num('SH_V0')
            self.bitshift_q32('SH_V0', 'SH_V1', 'SH_V2')
            self._push_num('SH_V2')
        self._marcar(self._opcode_cell('BITSHIFT'), h_bitshift)
        # comparaciones (devuelven booleanos con valor Q32 0/1)
        for opn, modo in (('EQ', 'eq'), ('NE', 'ne'), ('GT', 'gt'),
                          ('GE', 'ge'), ('LT', 'lt'), ('LE', 'le')):
            def h_cmp(modo=modo):
                self._pop_num('SH_V1')
                self._pop_num('SH_V0')
                self._aplicar_rango('SH_V0', 'SH_V1', 'SH_V2', modo)
                self.shl('SH_V2', FBITS, 'SH_V3')
                self._push_bool('SH_V3')
            self._marcar(self._opcode_cell(opn), h_cmp)
        # logicos / bitwise
        self._marcar(self._opcode_cell('AND'), lambda: self._vm_logic('and'))
        self._marcar(self._opcode_cell('OR'), lambda: self._vm_logic('or'))
        self._marcar(self._opcode_cell('XOR'), lambda: self._vm_logic('xor'))
        self._marcar(self._opcode_cell('NOT'), self._vm_not)
        def h_true():
            self.cp('SH_KQ1', 'SH_V0')
            self._push_bool('SH_V0')
        def h_false():
            self.clr('SH_V0')
            self._push_bool('SH_V0')
        self._marcar(self._opcode_cell('TRUE'), h_true)
        self._marcar(self._opcode_cell('FALSE'), h_false)
        # control
        self._marcar(self._opcode_cell('IF'), lambda: self._vm_if(False))
        self._marcar(self._opcode_cell('IFELSE'), lambda: self._vm_if(True))
        self._marcar(self._opcode_cell('REPEAT'), self._vm_repeat)
        self._marcar(self._opcode_cell('FOR'), self._vm_for)
        self._marcar(self._opcode_cell('FORALL'), self._vm_forall)
        self._marcar(self._opcode_cell('LOOP'), self._vm_loop)
        self._marcar(self._opcode_cell('EXIT'), self._vm_exit)
        # arrays / strings
        self._marcar(self._opcode_cell('ARRAY'), lambda: self._vm_array_string(False))
        self._marcar(self._opcode_cell('STRING'), lambda: self._vm_array_string(True))
        self._marcar(self._opcode_cell('LENGTH'), self._vm_length)
        self._marcar(self._opcode_cell('GET'), self._vm_get)
        self._marcar(self._opcode_cell('PUT'), self._vm_put)

    def emitir_evaluar(self, nargs=2):
        """Ejecuta el bytecode con V0 (y V1 si nargs=2) en Q16.32.

        Deja las componentes Q16.32 del resultado en OUTBUF y pone
        SH_FOUND=1 si termina sin abortar y hay componentes suficientes
        (SH_NOUT). La conversion a RGB la hace el llamador.
        """
        b = self.b
        self.clr('SH_SP')
        self.clr('SH_CSP')
        self.clr('SH_PC')
        self.clr('SH_ABORT')
        self.clr('SH_FOUND')
        self.setc('SH_PASOS', MAX_PASOS)
        self.setc('SH_D3', TAG_PROC)
        self._push_num('SH_V0')
        if nargs >= 2:
            self._push_num('SH_V1')
        self.setc('SH_DISP3', 1)
        def bucle():
            self.clr('SH_DISP3')
            self.lt_u('SH_PC', 'SH_PLEN', 'SH_P0')
            self.eq0('SH_ABORT', 'SH_P1')
            self.band('SH_P0', 'SH_P1', 'SH_P2')
            self.cp('SH_P2', 'SH_DISP4')
            def cuerpo():
                self.eq0('SH_PASOS', 'SH_D0')
                self.not_b('SH_D0', 'SH_D1')
                def sin_pasos():
                    self.setc('SH_ABORT', 1)
                def con_pasos():
                    self.b.sub(self.A('SH_PASOS'), 1)
                    self.setc('SH_DISP3', 1)
                    self.clr('SH_DISP0')
                    self.cp('SH_PROG0', 'SH_V4')
                    self.add('SH_PC', 'SH_V4')
                    self._buf_leer('SH_V4', 'SH_V0')
                    self.lt_u('SH_V0', 'SH_KOPL', 'SH_SEL0')
                    def es_op():
                        b.add(self.A('SH_PC'), 1)
                        self._despachar_opcode()
                    def es_lit():
                        self.sub_u('SH_V1', 'SH_V0', 'SH_KBIAS')
                        b.add(self.A('SH_PC'), 1)
                        self._push_num('SH_V1')
                    self.not_b('SH_SEL0', 'SH_SEL1')
                    self.if_('SH_SEL0', es_op)
                    self.if_('SH_SEL1', es_lit)
                self.if_('SH_D0', sin_pasos)
                self.if_('SH_D1', con_pasos)
            self.if_('SH_DISP4', cuerpo)
        b.while_(self.A('SH_DISP3'), bucle)
        # salida: si no aborto y SP >= nout, leer las nout celdas superiores
        self.eq0('SH_ABORT', 'SH_P0')
        self.lt_u('SH_SP', 'SH_NOUT', 'SH_P1')
        self.not_b('SH_P1', 'SH_P2')
        self.band('SH_P0', 'SH_P2', 'SH_P3')
        self.cp('SH_P3', 'SH_P4')
        def salida():
            self.cp('SH_SP', 'SH_TB0')
            self.sub_u('SH_TB0', 'SH_TB0', 'SH_NOUT')
            for i in range(4):
                self.setc('SH_P7', i)
                self.lt_u('SH_P7', 'SH_NOUT', 'SH_P6')
                def comp(i=i):
                    self.cp('SH_TB0', 'SH_TB1')
                    if i:
                        self.b.add(self.A('SH_TB1'), i)
                    self._st_idx('SH_TB1', 1, 'SH_V4')
                    self._buf_leer('SH_V4', 'SH_TB2')
                    self.setc('SH_P7', i)
                    self._out_escribir('SH_P7', 'SH_TB2')
                self.if_('SH_P6', comp)
            self.setc('SH_FOUND', 1)
        self.if_('SH_P4', salida)

    # -- transformacion de coordenadas y preparacion del sombreado -------
    def _strip_q40(self, strip_addr, out):
        """Convierte una tira decimal (12 digitos, 4 frac) a Q20.40."""
        b = self.b
        self.clr('SH_TB10')
        for i in range(11, -1, -1):
            self.cp('SH_TB10', 'SH_TB11')
            self.clr('SH_TB10')
            for _ in range(10):
                self.add('SH_TB11', 'SH_TB10')
            self.clr('SH_TB11')
            b.copy(strip_addr + 1 + i, self.c['SH_TB10'], self.c['SH_Z0'])
        self.setc('SH_TB11', 109951163)
        self.umul('SH_TB10', 'SH_TB11', 'SH_TB12')
        self.cp(strip_addr, 'SH_TB13')
        self.apply_sign_mag('SH_TB12', 'SH_TB13', out)

    def _q40_half(self, a, out):
        self.abs_s(a)
        self.cp('SH_W1', 'SH_TB14')
        self.shr('SH_W0', 1, 'SH_TB15', 'SH_TB13')
        self.cp('SH_TB14', 'SH_TB12')
        self.apply_sign_mag('SH_TB15', 'SH_TB12', out)

    def _q40_neg(self, a, out):
        self.neg(a, out)

    def _q40_add2(self, a, bb, out):
        self.cp(a, out)
        self.add(bb, out)

    def _q40_sub2(self, a, bb, out):
        self.sub_u(out, a, bb)

    def _smax(self, a, bb, out):
        # out = max(a,b)
        self.slt(a, bb, 'SH_D0')      # a < b
        self.not_b('SH_D0', 'SH_D1')
        self.clr(out)
        self.if_('SH_D0', lambda: self.cp(bb, out))
        self.if_('SH_D1', lambda: self.cp(a, out))

    def _smin(self, a, bb, out):
        self.slt(a, bb, 'SH_D0')
        self.not_b('SH_D0', 'SH_D1')
        self.clr(out)
        self.if_('SH_D0', lambda: self.cp(a, out))
        self.if_('SH_D1', lambda: self.cp(bb, out))

    def _inv_aff_mean(self, m6, out6):
        """Inversa de la afin [A B C D E F] (Q40) -> out6."""
        A, B, C, D, E, F = m6
        self.q40_mul(A, D, 'SH_TB14')
        self.q40_mul(B, C, 'SH_TB15')
        self.sub_u('SH_TB14', 'SH_TB14', 'SH_TB15')
        self.eq0('SH_TB14', 'SH_D0')
        self.if_('SH_D0', lambda: self.setc('SH_FOUND', 0))
        self.q40_div(D, 'SH_TB14', out6[0])
        self.neg(B, 'SH_TB15')
        self.q40_div('SH_TB15', 'SH_TB14', out6[1])
        self.neg(C, 'SH_TB15')
        self.q40_div('SH_TB15', 'SH_TB14', out6[2])
        self.q40_div(A, 'SH_TB14', out6[3])
        self.q40_mul(out6[0], E, 'SH_TB15')
        self.q40_mul(out6[2], F, 'SH_TB14')
        self.add('SH_TB14', 'SH_TB15')
        self.neg('SH_TB15', out6[4])
        self.q40_mul(out6[1], E, 'SH_TB15')
        self.q40_mul(out6[3], F, 'SH_TB14')
        self.add('SH_TB14', 'SH_TB15')
        self.neg('SH_TB15', out6[5])

    def _aff_comp(self, out6, t2, t1):
        """out6 = t2 o t1 (afines Q40); usa TB12/TB13 de trabajo."""
        A2, B2, C2, D2, E2, F2 = t2
        A1, B1, C1, D1, E1, F1 = t1
        def prod(x, y):
            self.q40_mul(x, y, 'SH_TB14')
            return 'SH_TB14'
        # A = A2*A1 + C2*B1
        self.q40_mul(A2, A1, out6[0])
        prod(C2, B1); self.add('SH_TB14', out6[0])
        # B = B2*A1 + D2*B1
        self.q40_mul(B2, A1, out6[1])
        prod(D2, B1); self.add('SH_TB14', out6[1])
        # C = A2*C1 + C2*D1
        self.q40_mul(A2, C1, out6[2])
        prod(C2, D1); self.add('SH_TB14', out6[2])
        # D = B2*C1 + D2*D1
        self.q40_mul(B2, C1, out6[3])
        prod(D2, D1); self.add('SH_TB14', out6[3])
        # E = A2*E1 + C2*F1 + E2
        self.q40_mul(A2, E1, out6[4])
        prod(C2, F1); self.add('SH_TB14', out6[4])
        self.add(E2, out6[4])
        # F = B2*E1 + D2*F1 + F2
        self.q40_mul(B2, E1, out6[5])
        prod(D2, F1); self.add('SH_TB14', out6[5])
        self.add(F2, out6[5])

    def _clave_q40_array(self, dict_pos, clave, dests, defectos, parada=b'stream'):
        pars = self.pars
        b = self.b
        for d, v in zip(dests, defectos):
            self.setc(d, v)
        pars.scan_key(dict_pos, clave, parada, 'SH_V0', 'SH_OPID')
        def hay():
            pars.saltar_ws('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')
            self._eqchar('SH_C', 91, 'SH_V4')
            def arr():
                b.add(self.A('SH_V0'), 1)
                for d in dests:
                    self.leer_num_pdf_q40('SH_V0', d)
            self.if_('SH_V4', arr)
        self.if_('SH_OPID', hay)

    def _saltar_eol_pdf(self, pos):
        pars = self.pars
        b = self.b
        pars.leer_pdf(pos, 'SH_C')
        self._eqchar('SH_C', 13, 'SH_D0')
        def cr():
            b.add(self.A(pos), 1)
            pars.leer_pdf(pos, 'SH_C')
            self._eqchar('SH_C', 10, 'SH_D1')
            self.if_('SH_D1', lambda: b.add(self.A(pos), 1))
        self._eqchar('SH_C', 10, 'SH_D1')
        self.if_('SH_D0', cr)
        def lf():
            b.add(self.A(pos), 1)
        self.if_('SH_D1', lf)

    def _si_vivo(self, fn):
        self.b.is_nonzero(self.A('SH_FOUND'), self.A('SH_P0'),
                          self.c['SH_Z0'], self.c['SH_Z1'])
        self.if_('SH_P0', fn)

    def _fallo(self):
        self.setc('SH_FOUND', 0)

    def _rama2(self, cond_cell, si, no):
        """si cond!=0 ejecuta si(); si cond==0 ejecuta no(); no consume cond."""
        d = getattr(self, '_cf_depth', 0)
        assert d < 16, d
        self._cf_depth = d + 1
        ct = 'SH_CF%d' % (2 * d)
        cf = 'SH_CF%d' % (2 * d + 1)
        try:
            self.not_b(cond_cell, cf)
            self.cp(cond_cell, ct)
            self.if_(ct, si)
            self.if_(cf, no)
        finally:
            self._cf_depth = d

    def _si(self, cond, body):
        """if no destructivo: preserva la celda condicion."""
        self.cp(cond, 'SH_W15')
        self.if_('SH_W15', body)

    # -- utilidades de registros, buffers y cola de funciones --------------
    def _rec_dir(self, rec, off, out_dir='SH_AT3'):
        self.cp(rec, out_dir)
        if isinstance(off, int):
            if off:
                self.b.add(self.A(out_dir), off)
        else:
            self.add(off, out_dir)

    def _rec_leer(self, rec, off, out):
        d = 'SH_AT3' if out != 'SH_AT3' else 'SH_AT2'
        self._rec_dir(rec, off, d)
        self._buf_leer(d, out)

    def _rec_escribir(self, rec, off, val):
        self._rec_dir(rec, off, 'SH_AT3')
        self._buf_escribir('SH_AT3', val)

    def _out_leer(self, idx, out):
        self.cp('SH_OFF', 'SH_AT3')
        self.b.add(self.A('SH_AT3'), OUTBUF)
        if isinstance(idx, int):
            if idx:
                self.b.add(self.A('SH_AT3'), idx)
        else:
            self.add(idx, 'SH_AT3')
        self._buf_leer('SH_AT3', out)

    def _out_escribir(self, idx, val):
        self.cp('SH_OFF', 'SH_AT3')
        self.b.add(self.A('SH_AT3'), OUTBUF)
        if isinstance(idx, int):
            if idx:
                self.b.add(self.A('SH_AT3'), idx)
        else:
            self.add(idx, 'SH_AT3')
        self._buf_escribir('SH_AT3', val)

    def _wleer(self, off, out):
        self.cp('SH_OFF', 'SH_AT3')
        self.b.add(self.A('SH_AT3'), off)
        self._buf_leer('SH_AT3', out)

    def _wescribir(self, off, val):
        self.cp('SH_OFF', 'SH_AT3')
        self.b.add(self.A('SH_AT3'), off)
        self._buf_escribir('SH_AT3', val)

    def _warr_leer(self, base_off, idx, out):
        self.cp('SH_OFF', 'SH_AT3')
        self.b.add(self.A('SH_AT3'), base_off)
        if isinstance(idx, int):
            if idx:
                self.b.add(self.A('SH_AT3'), idx)
        else:
            self.add(idx, 'SH_AT3')
        self._buf_leer('SH_AT3', out)

    def _warr_escribir(self, base_off, idx, val):
        self.cp('SH_OFF', 'SH_AT3')
        self.b.add(self.A('SH_AT3'), base_off)
        if isinstance(idx, int):
            if idx:
                self.b.add(self.A('SH_AT3'), idx)
        else:
            self.add(idx, 'SH_AT3')
        self._buf_escribir('SH_AT3', val)

    def _leer_q16(self, pos, out):
        self.leer_num_pdf_q40(pos, 'SH_TB0')
        self.to_q16_q40('SH_TB0', out)

    def _leer_array_q16(self, dict_pos, clave, max_count, count_out):
        """Lee /clave [num ...] hasta max_count a WTMP[0..] en Q16.16."""
        pars = self.pars
        b = self.b
        self.setc(count_out, 0)
        pars.scan_key(dict_pos, clave, b'endobj', 'SH_V0', 'SH_OPID')
        def hay():
            pars.saltar_ws('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')
            self._eqchar('SH_C', 91, 'SH_D0')
            def arr():
                b.add(self.A('SH_V0'), 1)
                self.setc('SH_D1', 1)
                def loop():
                    self.clr('SH_D1')
                    self.setc('SH_D2', max_count)
                    self.lt_u(count_out, 'SH_D2', 'SH_D3')
                    def dentro():
                        pars.saltar_ws('SH_V0')
                        pars.leer_pdf('SH_V0', 'SH_C')
                        self._eqchar('SH_C', 93, 'SH_D2')
                        def lee():
                            self._leer_q16('SH_V0', 'SH_TB0')
                            self._wtmp_escribir(count_out, 'SH_TB0')
                            b.add(self.A(count_out), 1)
                            self.setc('SH_D1', 1)
                        self.not_b('SH_D2', 'SH_D3')
                        self._si('SH_D3', lee)
                    self._si('SH_D3', dentro)
                b.while_(self.A('SH_D1'), loop)
            self._si('SH_D0', arr)
        self._si('SH_OPID', hay)

    def _clave_q16_escalar(self, dict_pos, clave, out, default_val):
        pars = self.pars
        b = self.b
        self.setc(out, default_val)
        pars.scan_key(dict_pos, clave, b'endobj', 'SH_V0', 'SH_OPID')
        def hay():
            pars.saltar_ws('SH_V0')
            self._leer_q16('SH_V0', out)
        self._si('SH_OPID', hay)

    def _clave_entero_escalar(self, dict_pos, clave, out, default_val):
        pars = self.pars
        b = self.b
        self.setc(out, default_val)
        pars.scan_key(dict_pos, clave, b'endobj', 'SH_V0', 'SH_OPID')
        def hay():
            pars.saltar_ws('SH_V0')
            pars.leer_entero('SH_V0', out, 'SH_OK', decimales=False)
        self._si('SH_OPID', hay)

    def _clave_entero_array_primero(self, dict_pos, clave, out, default_val):
        pars = self.pars
        b = self.b
        self.setc(out, default_val)
        pars.scan_key(dict_pos, clave, b'endobj', 'SH_V0', 'SH_OPID')
        def hay():
            pars.saltar_ws('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')
            self._eqchar('SH_C', 91, 'SH_D0')
            def arr():
                b.add(self.A('SH_V0'), 1)
                pars.saltar_ws('SH_V0')
                pars.leer_entero('SH_V0', out, 'SH_OK', decimales=False)
            self._si('SH_D0', arr)
        self._si('SH_OPID', hay)

    def _es_delimitador_pdf(self, cell, out):
        """out = 1 si cell es blanco/delimitador PDF."""
        self.setc('SH_W0', 33)
        self.lt_u(cell, 'SH_W0', out)
        for v in (47, 91, 93, 60, 62, 40, 41, 37):
            self._eqchar(cell, v, 'SH_TB15')
            self.bor(out, 'SH_TB15', out)

    def _saltar_token_pdf(self, pos):
        """Avanza pos sobre un token no delimitador (sin tocar blancos previos)."""
        pars = self.pars
        b = self.b
        self.setc('SH_TB13', 1)
        def loop():
            self.clr('SH_TB13')
            pars.menor(pos, 'LEN', 'SH_TB12')
            def dentro():
                pars.leer_pdf(pos, 'SH_C')
                self._es_delimitador_pdf('SH_C', 'SH_TB14')
                def sigue():
                    b.add(self.A(pos), 1)
                    self.setc('SH_TB13', 1)
                self.not_b('SH_TB14', 'SH_TB15')
                self._si('SH_TB15', sigue)
            self._si('SH_TB12', dentro)
        b.while_(self.A('SH_TB13'), loop)

    def _saltar_objeto_pdf(self, pos):
        """Avanza pos sobre una referencia, diccionario, array o token PDF."""
        pars = self.pars
        b = self.b
        pars.saltar_ws(pos)
        pars.leer_pdf(pos, 'SH_C')
        self.setc('SH_TB12', 0)  # hecho

        def si_no(cond, fn):
            self.eq0('SH_TB12', 'SH_TB14')
            self.band(cond, 'SH_TB14', 'SH_TB15')
            self._si('SH_TB15', fn)

        # diccionario << ... >>
        self._eqchar('SH_C', 60, 'SH_TB0')
        def dict_scan():
            self.cp(pos, 'SH_TB6')
            b.add(self.A('SH_TB6'), 1)
            pars.leer_pdf('SH_TB6', 'SH_OPID')
            self._eqchar('SH_OPID', 60, 'SH_TB1')
            def scan():
                b.add(self.A(pos), 2)
                self.setc('SH_TB2', 1)
                self.setc('SH_TB3', 1)
                def paso():
                    self.clr('SH_TB3')
                    pars.menor(pos, 'LEN', 'SH_TB4')
                    def dentro():
                        pars.leer_pdf(pos, 'SH_C')
                        self._eqchar('SH_C', 60, 'SH_TB5')
                        def es_lt():
                            self.cp(pos, 'SH_TB6')
                            b.add(self.A('SH_TB6'), 1)
                            pars.leer_pdf('SH_TB6', 'SH_OPID')
                            self._eqchar('SH_OPID', 60, 'SH_TB7')
                            def dos():
                                b.add(self.A('SH_TB2'), 1)
                                b.add(self.A(pos), 2)
                                self.setc('SH_TB3', 1)
                            self._si('SH_TB7', dos)
                            def uno():
                                b.add(self.A(pos), 1)
                                self.setc('SH_TB3', 1)
                            self.not_b('SH_TB7', 'SH_TB8')
                            self._si('SH_TB8', uno)
                        self._si('SH_TB5', es_lt)
                        self.not_b('SH_TB5', 'SH_TB8')
                        def no_lt():
                            self._eqchar('SH_C', 62, 'SH_TB5')
                            def es_gt():
                                self.cp(pos, 'SH_TB6')
                                b.add(self.A('SH_TB6'), 1)
                                pars.leer_pdf('SH_TB6', 'SH_OPID')
                                self._eqchar('SH_OPID', 62, 'SH_TB7')
                                def dos():
                                    b.sub(self.A('SH_TB2'), 1)
                                    b.add(self.A(pos), 2)
                                    self.setc('SH_TB3', 1)
                                self._si('SH_TB7', dos)
                                def uno():
                                    b.add(self.A(pos), 1)
                                    self.setc('SH_TB3', 1)
                                self.not_b('SH_TB7', 'SH_TB9')
                                self._si('SH_TB9', uno)
                            self._si('SH_TB5', es_gt)
                            def otro():
                                b.add(self.A(pos), 1)
                                self.setc('SH_TB3', 1)
                            self.not_b('SH_TB5', 'SH_TB9')
                            self._si('SH_TB9', otro)
                        self._si('SH_TB8', no_lt)
                    self._si('SH_TB4', dentro)
                    self.eq0('SH_TB2', 'SH_TB4')
                    def fin():
                        self.clr('SH_TB3')
                    self._si('SH_TB4', fin)
                b.while_(self.A('SH_TB3'), paso)
                self.setc('SH_TB12', 1)
            self._si('SH_TB1', scan)
        si_no('SH_TB0', dict_scan)

        # array [...]
        self._eqchar('SH_C', 91, 'SH_TB0')
        def arr_scan():
            b.add(self.A(pos), 1)
            self.setc('SH_TB2', 1)
            self.setc('SH_TB3', 1)
            def paso():
                self.clr('SH_TB3')
                pars.menor(pos, 'LEN', 'SH_TB4')
                def dentro():
                    pars.leer_pdf(pos, 'SH_C')
                    self._eqchar('SH_C', 91, 'SH_TB5')
                    def abre():
                        b.add(self.A('SH_TB2'), 1)
                        b.add(self.A(pos), 1)
                        self.setc('SH_TB3', 1)
                    self._si('SH_TB5', abre)
                    self.not_b('SH_TB5', 'SH_TB8')
                    def no_abre():
                        self._eqchar('SH_C', 93, 'SH_TB5')
                        def cierra():
                            b.sub(self.A('SH_TB2'), 1)
                            b.add(self.A(pos), 1)
                            self.setc('SH_TB3', 1)
                        self._si('SH_TB5', cierra)
                        def otro():
                            b.add(self.A(pos), 1)
                            self.setc('SH_TB3', 1)
                        self.not_b('SH_TB5', 'SH_TB9')
                        self._si('SH_TB9', otro)
                    self._si('SH_TB8', no_abre)
                self._si('SH_TB4', dentro)
                self.eq0('SH_TB2', 'SH_TB4')
                def fin():
                    self.clr('SH_TB3')
                self._si('SH_TB4', fin)
            b.while_(self.A('SH_TB3'), paso)
            self.setc('SH_TB12', 1)
        si_no('SH_TB0', arr_scan)

        # cadena (...)
        self._eqchar('SH_C', 40, 'SH_TB0')
        def str_scan():
            b.add(self.A(pos), 1)
            self.setc('SH_TB3', 1)
            def paso():
                self.clr('SH_TB3')
                pars.menor(pos, 'LEN', 'SH_TB4')
                def dentro():
                    pars.leer_pdf(pos, 'SH_C')
                    self._eqchar('SH_C', 41, 'SH_TB5')
                    def fin():
                        b.add(self.A(pos), 1)
                        self.clr('SH_TB3')
                    self._si('SH_TB5', fin)
                    def sigue():
                        b.add(self.A(pos), 1)
                        self.setc('SH_TB3', 1)
                    self.not_b('SH_TB5', 'SH_TB9')
                    self._si('SH_TB9', sigue)
                self._si('SH_TB4', dentro)
            b.while_(self.A('SH_TB3'), paso)
            self.setc('SH_TB12', 1)
        si_no('SH_TB0', str_scan)

        # nombre /...
        self._eqchar('SH_C', 47, 'SH_TB0')
        def nombre_scan():
            b.add(self.A(pos), 1)
            self._saltar_token_pdf(pos)
            self.setc('SH_TB12', 1)
        si_no('SH_TB0', nombre_scan)

        # numero/ref o palabra
        self._eqchar('SH_TB12', 0, 'SH_TB0')
        def token_scan():
            self.cp('SH_C', 'SH_P6')
            self._saltar_token_pdf(pos)
            # si empieza por digito o signo, saltar dos tokens mas
            self.setc('SH_TB14', 48)
            self.lt_u('SH_P6', 'SH_TB14', 'SH_TB15')   # <48
            self.not_b('SH_TB15', 'SH_TB12')            # >=48
            self.setc('SH_TB14', 58)
            self.lt_u('SH_P6', 'SH_TB14', 'SH_TB15')   # <58
            self.band('SH_TB12', 'SH_TB15', 'SH_TB2')
            self._eqchar('SH_P6', 43, 'SH_TB3')
            self._eqchar('SH_P6', 45, 'SH_TB4')
            self.bor('SH_TB2', 'SH_TB3', 'SH_TB2')
            self.bor('SH_TB2', 'SH_TB4', 'SH_TB2')
            def extra():
                pars.saltar_ws(pos)
                self._saltar_token_pdf(pos)
                pars.saltar_ws(pos)
                self._saltar_token_pdf(pos)
            self._si('SH_TB2', extra)
        self._si('SH_TB0', token_scan)

    def _decodificar_stream_func(self, dict_pos, dst_cell, out_end):
        """Decodifica el stream de una funcion en dst_cell (Flate o crudo)."""
        import pdfparse as pp
        pars = self.pars
        b = self.b
        self.clr('SH_FLATE')
        pars.scan_key(dict_pos, b'/Filter', b'stream', 'SH_V0', 'SH_OPID')
        def filtro():
            pars.saltar_ws('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')
            self._eqchar('SH_C', 91, 'SH_D0')
            def abre():
                b.add(self.A('SH_V0'), 1)
            self._si('SH_D0', abre)
            pars.saltar_ws('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')
            self._eqchar('SH_C', 47, 'SH_D0')
            def barra():
                b.add(self.A('SH_V0'), 1)
            self._si('SH_D0', barra)
            self.cp('SH_V0', 'SH_TB14')
            pars.consumir_palabra('SH_V0', b'FlateDecode', 'SH_OK')
            def flate_ok():
                self.setc('SH_FLATE', 1)
            self._si('SH_OK', flate_ok)
            self.eq0('SH_FLATE', 'SH_D0')
            def prueba_fl():
                self.cp('SH_TB14', 'SH_V0')
                pars.consumir_palabra('SH_V0', b'Fl', 'SH_OK')
                self._si('SH_OK', flate_ok)
                self.eq0('SH_FLATE', 'SH_D0')
                def no():
                    self.setc('SH_FLATE', 2)
                self._si('SH_D0', no)
            self._si('SH_D0', prueba_fl)
        self._si('SH_OPID', filtro)
        self.eq('SH_FLATE', 'SH_KQ2', 'SH_D0')
        def malo():
            self._fallo()
        self._si('SH_D0', malo)
        self._si_vivo(lambda: self._decodificar_stream_paso(
            dict_pos, dst_cell, out_end))

    def _decodificar_stream_paso(self, dict_pos, dst_cell, out_end):
        import pdfparse as pp
        pars = self.pars
        b = self.b
        pars.scan_key(dict_pos, b'stream', b'endobj', 'SH_SPOS', 'SH_OPID')
        def hay():
            self._saltar_eol_pdf('SH_SPOS')
            self.eq0('SH_FLATE', 'SH_D0')
            def plano():
                pars.leer_longitud_clave(dict_pos, 'SH_LEN', 'SH_OK')
                def copia():
                    self.cp('SH_SPOS', 'SH_V0')
                    self.cp(dst_cell, 'SH_V1')
                    self.cp('SH_LEN', 'SH_TB0')
                    self.setc('SH_TB1', 1)
                    def paso():
                        self.clr('SH_TB1')
                        self.eq0('SH_TB0', 'SH_TB2')
                        self.not_b('SH_TB2', 'SH_TB3')
                        def dentro():
                            pars.leer_pdf('SH_V0', 'SH_C')
                            self._buf_escribir('SH_V1', 'SH_C')
                            b.add(self.A('SH_V0'), 1)
                            b.add(self.A('SH_V1'), 1)
                            b.sub(self.A('SH_TB0'), 1)
                            self.setc('SH_TB1', 1)
                        self._si('SH_TB3', dentro)
                    b.while_(self.A('SH_TB1'), paso)
                    self.cp('SH_V1', out_end)
                    self.setc('SH_TB4', HEAP_GLOBAL - 2048)
                    self.lt_u(out_end, 'SH_TB4', 'SH_D0')
                    self._rama2('SH_D0', lambda: None, self._fallo)
                self._rama2('SH_OK', copia, self._fallo)
            def flate():
                self.setc('SH_TB4', HEAP_GLOBAL - 4096)
                self.sub_u('SH_TB4', 'SH_TB4', dst_cell)
                self.setc('SH_TB5', 1)
                self.lt_u('SH_TB5', 'SH_TB4', 'SH_D0')
                self._rama2('SH_D0', lambda: self._flate_llama(
                    dst_cell, out_end), self._fallo)
            self._rama2('SH_D0', plano, flate)
        self._rama2('SH_OPID', hay, self._fallo)

    def _flate_llama(self, dst_cell, out_end):
        import pdfparse as pp
        import inflate as _inf
        b = self.b
        inflate.emitir_inflate(
            b, pp.PDF_BASE, self.c['SH_LEN'], pp.PDF_BASE,
            self.c[out_end], pp.INFLATE_WORK,
            src_off=self.c['SH_SPOS'], dst_off=self.c[dst_cell],
            src_resta=True, limite_salida=self.c['SH_TB4'])
        ab = pp.INFLATE_WORK + _inf.NOMBRES_ESTADO.index('ABORTA')
        b.is_zero(ab, self.c['SH_D0'], self.c['SH_Z0'], self.c['SH_Z1'])
        self._rama2('SH_D0', lambda: None, self._fallo)
        self.setc('SH_TB5', HEAP_GLOBAL - 2048)
        self.lt_u(out_end, 'SH_TB5', 'SH_D0')
        self._rama2('SH_D0', lambda: None, self._fallo)

    # -- parser de arboles de funciones 0/2/3/4 ---------------------------
    def _inicializar_registro(self):
        rec = 'SH_REC'
        b = self.b
        self._rec_escribir(rec, R_TYPE, 'SH_FTYPE')
        self._rec_escribir(rec, R_NOUT, 'SH_COMP')
        self.setc('SH_TB0', 0)
        self.setc('SH_TB1', 1 << FBITS)
        self._rec_escribir(rec, R_D0, 'SH_TB0')
        self._rec_escribir(rec, R_D1, 'SH_TB1')
        for c in range(4):
            self._rec_escribir(rec, R_RANGE + 2 * c, 'SH_TB0')
            self._rec_escribir(rec, R_RANGE + 2 * c + 1, 'SH_TB1')
            self._rec_escribir(rec, R_C0 + c, 'SH_TB0')
            self._rec_escribir(rec, R_C1 + c, 'SH_TB1')
            self._rec_escribir(rec, R_DECODE + 2 * c, 'SH_TB0')
            self._rec_escribir(rec, R_DECODE + 2 * c + 1, 'SH_TB1')
        self._rec_escribir(rec, R_N, 'SH_TB1')
        self.setc('SH_TB2', 0)
        for off in (R_SIZE, R_BPS, R_ENC0, R_ENC1, R_DATA, R_K,
                    R_PROG, R_PLEN):
            self._rec_escribir(rec, off, 'SH_TB2')
        for i in range(8):
            self._rec_escribir(rec, R_BOUNDS + i, 'SH_TB0')
            self._rec_escribir(rec, R_ENCODE + 2 * i, 'SH_TB0')
            self._rec_escribir(rec, R_ENCODE + 2 * i + 1, 'SH_TB1')
            self._rec_escribir(rec, R_SUBS + i, 'SH_TB0')

    def _parsear_domain_range(self, dict_pos):
        """Lee /Domain y /Range del diccionario de funcion al registro."""
        b = self.b
        rec = 'SH_REC'
        self._leer_array_q16(dict_pos, b'/Domain', 4, 'SH_P7')
        def dom1():
            self._wtmp_leer(0, 'SH_TB0')
            self._rec_escribir(rec, R_D0, 'SH_TB0')
        def dom2():
            self._wtmp_leer(1, 'SH_TB0')
            self._rec_escribir(rec, R_D1, 'SH_TB0')
        self.setc('SH_TB2', 1)
        self.lt_u('SH_TB2', 'SH_P7', 'SH_TB3')
        self._si('SH_TB3', dom1)
        self.setc('SH_TB2', 2)
        self.lt_u('SH_TB2', 'SH_P7', 'SH_TB3')
        self._si('SH_TB3', dom2)
        # Range
        self._leer_array_q16(dict_pos, b'/Range', 8, 'SH_P7')
        self._rec_leer(rec, R_NOUT, 'SH_TB4')
        # nout = max(nout, count//2) limitado a 4
        self.setc('SH_TB2', 2)
        self.udivmod('SH_P7', 'SH_TB2', 'SH_TB5', 'SH_TB6')  # TB5=count//2
        self.setc('SH_TB2', 4)
        self.lt_u('SH_TB2', 'SH_TB5', 'SH_TB3')  # 4 < n -> clamp
        def cap4():
            self.setc('SH_TB5', 4)
        self._si('SH_TB3', cap4)
        self.slt('SH_TB4', 'SH_TB5', 'SH_TB3')
        def mas():
            self.cp('SH_TB5', 'SH_TB4')
        self._si('SH_TB3', mas)
        self._rec_escribir(rec, R_NOUT, 'SH_TB4')
        # escribir componentes de Range: i < count//2 usa WTMP, resto 0/1
        self.setc('SH_TB2', 2)
        self.udivmod('SH_P7', 'SH_TB2', 'SH_TB5', 'SH_TB6')  # TB5=ncomp
        self.setc('SH_P6', 0)   # i
        self.setc('SH_P8', 1)   # flag
        def loop_r():
            self.clr('SH_P8')
            self.setc('SH_TB2', 4)
            self.lt_u('SH_P6', 'SH_TB2', 'SH_TB3')
            def dentro():
                # offset = 2*i
                self.cp('SH_P6', 'SH_TB7')
                self.add('SH_P6', 'SH_TB7')  # 2*i
                self.lt_u('SH_P6', 'SH_TB5', 'SH_TB3')
                def hay():
                    # WTMP[2*i], WTMP[2*i+1]
                    self.cp('SH_TB7', 'SH_TB8')
                    self._wtmp_leer('SH_TB8', 'SH_TB9')
                    # escribir en R_RANGE + 2*i
                    self.cp('SH_TB7', 'SH_TB10')
                    self.b.add(self.A('SH_TB10'), R_RANGE)
                    self._rec_escribir(rec, 'SH_TB10', 'SH_TB9')
                    self.b.add(self.A('SH_TB8'), 1)
                    self._wtmp_leer('SH_TB8', 'SH_TB9')
                    self.cp('SH_TB7', 'SH_TB10')
                    self.b.add(self.A('SH_TB10'), R_RANGE + 1)
                    self._rec_escribir(rec, 'SH_TB10', 'SH_TB9')
                self._si('SH_TB3', hay)
                b.add(self.A('SH_P6'), 1)
                self.setc('SH_P8', 1)
            self._si('SH_TB3', dentro)
        b.while_(self.A('SH_P8'), loop_r)
        self.setc('SH_P6', 0)

    def _wtmp_leer(self, idx, out):
        self._warr_leer(WTMP, idx, out)

    def _wtmp_escribir(self, idx, val):
        self._warr_escribir(WTMP, idx, val)

    def _copiar_array_a_registro(self, tmp_base, count_cell, rec, field,
                                 ncomp_cell, defaults):
        """Copia count valores de WTMP a rec+field+i (hasta 4)."""
        self.setc('SH_P6', 0)
        self.setc('SH_P8', 1)
        def loop():
            self.clr('SH_P8')
            self.setc('SH_TB2', 4)
            self.lt_u('SH_P6', 'SH_TB2', 'SH_TB3')
            def dentro():
                self.lt_u('SH_P6', count_cell, 'SH_TB3')
                def hay():
                    self.cp('SH_P6', 'SH_TB4')
                    self._wtmp_leer('SH_TB4', 'SH_TB5')
                    self.cp('SH_P6', 'SH_TB6')
                    self.b.add(self.A('SH_TB6'), field)
                    self._rec_escribir(rec, 'SH_TB6', 'SH_TB5')
                self._si('SH_TB3', hay)
                def defecto():
                    self.setc('SH_TB5', defaults)
                    self.cp('SH_P6', 'SH_TB6')
                    self.b.add(self.A('SH_TB6'), field)
                    self._rec_escribir(rec, 'SH_TB6', 'SH_TB5')
                self.not_b('SH_TB3', 'SH_TB4')
                self._si('SH_TB4', defecto)
                b.add(self.A('SH_P6'), 1)
                self.setc('SH_P8', 1)
            self._si('SH_TB3', dentro)
        b = self.b
        b.while_(self.A('SH_P8'), loop)

    def _actualizar_nout_max(self, rec, count_cell):
        self._rec_leer(rec, R_NOUT, 'SH_TB0')
        self.slt('SH_TB0', count_cell, 'SH_TB2')
        def mas():
            self.cp(count_cell, 'SH_TB0')
            self.setc('SH_TB1', 4)
            self.lt_u('SH_TB1', 'SH_TB0', 'SH_TB3')
            def c4():
                self.setc('SH_TB0', 4)
            self._si('SH_TB3', c4)
            self._rec_escribir(rec, R_NOUT, 'SH_TB0')
        self._si('SH_TB2', mas)

    def _parsear_funcion_en(self, dict_pos):
        """Parsea el diccionario de funcion en dict_pos al registro SH_REC."""
        pars = self.pars
        b = self.b
        rec = 'SH_REC'
        self.setc('SH_FTYPE', 2)
        pars._rt_sh_clave_entero(dict_pos, b'/FunctionType', 'SH_FTYPE', 2)
        self._inicializar_registro()
        self._parsear_domain_range(dict_pos)
        # ShadingType 1 (2 entradas) solo admite FunctionType 4
        self._eqchar('SH_TYPE', 1, 'SH_D0')
        def check_t1():
            self._eqchar('SH_FTYPE', 4, 'SH_D0')
            self._rama2('SH_D0', lambda: None, self._fallo)
        self._si('SH_D0', check_t1)
        # dispatch
        self._si_vivo(lambda: self._parsear_dispatch(dict_pos))

    def _parsear_dispatch(self, dict_pos):
        self._eqchar('SH_FTYPE', 4, 'SH_D0')
        self._rama2('SH_D0', lambda: self._parsear_tipo4(dict_pos),
                    lambda: self._parsear_tipos_023(dict_pos))

    def _subir_alloc_cabecera(self):
        # SH_TXT0 no puede quedar dentro de la cabecera fija (registros/cola).
        self.cp('SH_OFF', 'SH_TB0')
        self.b.add(self.A('SH_TB0'), CABECERA)
        self.lt_u('SH_ALLOC', 'SH_TB0', 'SH_D0')
        self._si('SH_D0', lambda: self.cp('SH_TB0', 'SH_ALLOC'))

    def _parsear_tipo4(self, dict_pos):
        pars = self.pars
        b = self.b
        rec = 'SH_REC'
        self._subir_alloc_cabecera()
        self.cp('SH_ALLOC', 'SH_TXT0')
        self._decodificar_stream_func(dict_pos, 'SH_TXT0', 'SH_TXTEND')
        self._si_vivo(lambda: self._compilar_tipo4_rec())

    def _compilar_tipo4_rec(self):
        b = self.b
        rec = 'SH_REC'
        self.cp('SH_TXTEND', 'SH_PROG0')
        b.add(self.A('SH_PROG0'), 16)
        self.compilar_funcion()
        self.eq0('SH_ABORT', 'SH_D0')
        def ok():
            self.cp('SH_PROG0', 'SH_TB0')
            self._rec_escribir(rec, R_PROG, 'SH_TB0')
            self._rec_escribir(rec, R_PLEN, 'SH_PLEN')
            self.setc('SH_TB0', HEAP_GLOBAL)
            self._rec_escribir(rec, R_HEAP, 'SH_TB0')
            self.cp('SH_PROG0', 'SH_TB1')
            self.add('SH_PLEN', 'SH_TB1')
            self.setc('SH_TB2', HEAP_GLOBAL - 2048)
            self.lt_u('SH_TB1', 'SH_TB2', 'SH_D1')
            def cabe():
                self.cp('SH_TB1', 'SH_ALLOC')
            self._rama2('SH_D1', cabe, self._fallo)
        self._rama2('SH_D0', ok, self._fallo)

    def _parsear_tipos_023(self, dict_pos):
        b = self.b
        rec = 'SH_REC'
        self._eqchar('SH_FTYPE', 2, 'SH_D0')
        self._rama2('SH_D0', lambda: self._parsear_tipo2(dict_pos),
                    lambda: self._rama2_023b(dict_pos))

    def _rama2_023b(self, dict_pos):
        self._eqchar('SH_FTYPE', 0, 'SH_D0')
        self._rama2('SH_D0', lambda: self._parsear_tipo0(dict_pos),
                    lambda: self._rama2_023c(dict_pos))

    def _rama2_023c(self, dict_pos):
        self._eqchar('SH_FTYPE', 3, 'SH_D0')
        self._rama2('SH_D0', lambda: self._parsear_tipo3(dict_pos),
                    self._fallo)

    def _parsear_tipo2(self, dict_pos):
        b = self.b
        rec = 'SH_REC'
        # C0
        self._leer_array_q16(dict_pos, b'/C0', 4, 'SH_P7')
        self._copiar_array_a_registro(WTMP, 'SH_P7', rec, R_C0,
                                      'SH_COMP', 0)
        self._actualizar_nout_max(rec, 'SH_P7')
        # C1
        self._leer_array_q16(dict_pos, b'/C1', 4, 'SH_P7')
        self._copiar_array_a_registro(WTMP, 'SH_P7', rec, R_C1,
                                      'SH_COMP', 1 << FBITS)
        self._actualizar_nout_max(rec, 'SH_P7')
        # N
        self._clave_q16_escalar(dict_pos, b'/N', 'SH_TB0', 1 << FBITS)
        self._rec_escribir(rec, R_N, 'SH_TB0')

    def _parsear_tipo0(self, dict_pos):
        pars = self.pars
        b = self.b
        rec = 'SH_REC'
        # Size (primer entero)
        self._clave_entero_array_primero(dict_pos, b'/Size', 'SH_TB0', 1)
        self._rec_escribir(rec, R_SIZE, 'SH_TB0')
        # BitsPerSample
        self._clave_entero_escalar(dict_pos, b'/BitsPerSample', 'SH_TB1', 8)
        self._rec_escribir(rec, R_BPS, 'SH_TB1')
        # Encode [e0 e1] por defecto [0 size-1]
        self._leer_array_q16(dict_pos, b'/Encode', 2, 'SH_P7')
        self._rec_leer(rec, R_SIZE, 'SH_TB2')
        self.setc('SH_TB3', 1)
        self.b.sub(self.A('SH_TB2'), 1)
        self.shl('SH_TB2', FBITS, 'SH_TB3')  # (size-1)<<FBITS
        self.setc('SH_TB4', 0)
        self.setc('SH_TB5', 0)
        self.lt_u('SH_TB5', 'SH_P7', 'SH_TB6')  # 0 < count
        def e0():
            self._wtmp_leer(0, 'SH_TB4')
        self._si('SH_TB6', e0)
        self.setc('SH_TB5', 2)
        self.lt_u('SH_TB5', 'SH_P7', 'SH_TB6')
        def e1():
            self._wtmp_leer(1, 'SH_TB3')
        self._si('SH_TB6', e1)
        self._rec_escribir(rec, R_ENC0, 'SH_TB4')
        self._rec_escribir(rec, R_ENC1, 'SH_TB3')
        # Decode [2*nout] por defecto = Range
        self._leer_array_q16(dict_pos, b'/Decode', 8, 'SH_P7')
        self.setc('SH_P6', 0)
        self.setc('SH_P8', 1)
        def loop_d():
            self.clr('SH_P8')
            self.setc('SH_TB2', 4)
            self.lt_u('SH_P6', 'SH_TB2', 'SH_TB3')
            def dentro():
                self.cp('SH_P6', 'SH_TB4')
                self.add('SH_P6', 'SH_TB4')  # 2*i
                self.lt_u('SH_TB4', 'SH_P7', 'SH_TB3')
                def hay():
                    self._wtmp_leer('SH_TB4', 'SH_TB5')
                    self.cp('SH_TB4', 'SH_TB6')
                    self.b.add(self.A('SH_TB6'), R_DECODE)
                    self._rec_escribir(rec, 'SH_TB6', 'SH_TB5')
                    self.b.add(self.A('SH_TB4'), 1)
                    self._wtmp_leer('SH_TB4', 'SH_TB5')
                    self.cp('SH_TB4', 'SH_TB6')
                    self.b.add(self.A('SH_TB6'), R_DECODE)
                    self._rec_escribir(rec, 'SH_TB6', 'SH_TB5')
                self._si('SH_TB3', hay)
                def defecto():
                    self.cp('SH_TB4', 'SH_TB6')
                    self.b.add(self.A('SH_TB6'), R_RANGE)
                    self._rec_leer(rec, 'SH_TB6', 'SH_TB5')
                    self.cp('SH_TB4', 'SH_TB7')
                    self.b.add(self.A('SH_TB7'), R_DECODE)
                    self._rec_escribir(rec, 'SH_TB7', 'SH_TB5')
                    self.b.add(self.A('SH_TB4'), 1)
                    self.b.add(self.A('SH_TB6'), 1)
                    self._rec_leer(rec, 'SH_TB6', 'SH_TB5')
                    self.b.add(self.A('SH_TB4'), 1)
                    self.b.add(self.A('SH_TB7'), 1)
                    self._rec_escribir(rec, 'SH_TB7', 'SH_TB5')
                self.not_b('SH_TB3', 'SH_TB5')
                self._si('SH_TB5', defecto)
                b.add(self.A('SH_P6'), 1)
                self.setc('SH_P8', 1)
            self._si('SH_TB3', dentro)
        b.while_(self.A('SH_P8'), loop_d)
        # decodificar stream en SH_ALLOC
        self._subir_alloc_cabecera()
        self.cp('SH_ALLOC', 'SH_TXT0')
        self._decodificar_stream_func(dict_pos, 'SH_TXT0', 'SH_TXTEND')
        self._si_vivo(lambda: self._convertir_muestras_tipo0())

    def _convertir_muestras_tipo0(self):
        """Convierte las muestras empaquetadas a tabla Q16 en SH_TXTEND."""
        b = self.b
        rec = 'SH_REC'
        # validar size, bps, nout
        self._rec_leer(rec, R_SIZE, 'SH_TB0')   # size
        self._rec_leer(rec, R_BPS, 'SH_TB1')    # bps
        self._rec_leer(rec, R_NOUT, 'SH_TB2')   # nout
        self.setc('SH_TB3', 0)
        self.lt_u('SH_TB3', 'SH_TB0', 'SH_D0')
        self.lt_u('SH_TB3', 'SH_TB1', 'SH_D1')
        self.lt_u('SH_TB3', 'SH_TB2', 'SH_D2')
        self.band('SH_D0', 'SH_D1', 'SH_D0')
        self.band('SH_D0', 'SH_D2', 'SH_D0')
        self._rama2('SH_D0', lambda: self._conv0_cuerpo(), self._fallo)

    def _conv0_cuerpo(self):
        b = self.b
        rec = 'SH_REC'
        # TB0=size, TB1=bps, TB2=nout; total = size*nout -> TB3
        self.umul('SH_TB0', 'SH_TB2', 'SH_TB3')
        # table_start = SH_TXTEND -> TB4; data_ptr = SH_TXT0 -> TB5
        self.cp('SH_TXTEND', 'SH_TB4')
        self.cp('SH_TXT0', 'SH_TB5')
        # comprobar table_end < HEAP_GLOBAL-4096
        self.cp('SH_TB4', 'SH_TB6')
        self.add('SH_TB3', 'SH_TB6')
        self.setc('SH_TB7', HEAP_GLOBAL - 4096)
        self.lt_u('SH_TB6', 'SH_TB7', 'SH_D0')
        self._rama2('SH_D0', lambda: None, self._fallo)
        # si fallo, salir
        self._si_vivo(lambda: self._conv0_loop())

    def _conv0_loop(self):
        b = self.b
        rec = 'SH_REC'
        # TB8 = bitpos = 0, TB9 = si = 0, TB10 = comp c = 0
        self.setc('SH_TB8', 0)
        self.setc('SH_TB9', 0)
        self.setc('SH_TB10', 0)
        self.setc('SH_TB11', 1)  # loop flag
        def loop():
            self.clr('SH_TB11')
            self.lt_u('SH_TB9', 'SH_TB3', 'SH_D0')
            def dentro():
                # raw -> TB12 = 0
                self.setc('SH_TB12', 0)
                # k -> TB13 = 0
                self.setc('SH_TB13', 0)
                self.setc('SH_TB14', 1)  # bits loop flag
                def bit_loop():
                    self.clr('SH_TB14')
                    self.lt_u('SH_TB13', 'SH_TB1', 'SH_D0')
                    def bit_dentro():
                        # byte_pos = bitpos >> 3 -> TB15, bit_off -> TB? usar SH_D1
                        self.shr('SH_TB8', 3, 'SH_TB15', 'SH_D1')
                        # dir byte = data_ptr(TB5)+byte_pos -> SH_D2
                        self.cp('SH_TB5', 'SH_D2')
                        self.add('SH_TB15', 'SH_D2')
                        self._buf_leer('SH_D2', 'SH_D3')  # byte
                        # shift variable = 7 - bit_off -> SH_P6
                        self.setc('SH_P6', 7)
                        self.sub_u('SH_P6', 'SH_P6', 'SH_D1')
                        # tmp = byte -> SH_P7; bucle shift veces
                        self.cp('SH_D3', 'SH_P7')
                        self.setc('SH_P8', 1)
                        def sh_loop():
                            self.clr('SH_P8')
                            self.setc('SH_D1', 0)
                            self.lt_u('SH_D1', 'SH_P6', 'SH_D0')
                            def sh_paso():
                                self.shr('SH_P7', 1, 'SH_AT0', 'SH_D1')
                                self.cp('SH_AT0', 'SH_P7')
                                b.sub(self.A('SH_P6'), 1)
                                self.setc('SH_P8', 1)
                            self._si('SH_D0', sh_paso)
                        b.while_(self.A('SH_P8'), sh_loop)
                        # bit = tmp & 1 via shr 1 -> resto
                        self.shr('SH_P7', 1, 'SH_P8', 'SH_D1')
                        # raw = raw*2 + bit
                        self.add('SH_TB12', 'SH_TB12')
                        self.add('SH_D1', 'SH_TB12')
                        # bitpos++, k++
                        b.add(self.A('SH_TB8'), 1)
                        b.add(self.A('SH_TB13'), 1)
                        self.setc('SH_TB14', 1)
                    self._si('SH_D0', bit_dentro)
                b.while_(self.A('SH_TB14'), bit_loop)
                # maxval = (1<<bps)-1 -> SH_P6
                self.setc('SH_P6', 1)
                self.setc('SH_P7', 0)
                self.setc('SH_P8', 1)
                def mv_loop():
                    self.clr('SH_P8')
                    self.lt_u('SH_P7', 'SH_TB1', 'SH_D0')
                    def mv_paso():
                        self.add('SH_P6', 'SH_P6')
                        b.add(self.A('SH_P7'), 1)
                        self.setc('SH_P8', 1)
                    self._si('SH_D0', mv_paso)
                b.while_(self.A('SH_P8'), mv_loop)
                b.sub(self.A('SH_P6'), 1)
                # norm = (raw<<32)/maxval -> SH_P7
                self.shl('SH_TB12', FBITS, 'SH_TB15')
                self.udivmod('SH_TB15', 'SH_P6', 'SH_P7', 'SH_D1')
                # offset decode = R_DECODE + 2*c -> SH_P8
                self.cp('SH_TB10', 'SH_P8')
                self.add('SH_TB10', 'SH_P8')
                self.b.add(self.A('SH_P8'), R_DECODE)
                self._rec_leer(rec, 'SH_P8', 'SH_TB13')  # dec lo
                self.cp('SH_P8', 'SH_TB14')
                self.b.add(self.A('SH_TB14'), 1)
                self._rec_leer(rec, 'SH_TB14', 'SH_TB15')  # dec hi
                # val = lo + norm*(hi-lo)
                self.cp('SH_TB15', 'SH_D1')
                self.sub_u('SH_D1', 'SH_D1', 'SH_TB13')
                self.q16_mul('SH_P7', 'SH_D1', 'SH_D2')
                self.cp('SH_TB13', 'SH_D3')
                self.add('SH_D2', 'SH_D3')  # val en D3
                # clamp a Range: offset range = R_RANGE + 2*c
                self.cp('SH_TB10', 'SH_P8')
                self.add('SH_TB10', 'SH_P8')
                self.b.add(self.A('SH_P8'), R_RANGE)
                self._rec_leer(rec, 'SH_P8', 'SH_TB13')  # rlo
                self.cp('SH_P8', 'SH_TB14')
                self.b.add(self.A('SH_TB14'), 1)
                self._rec_leer(rec, 'SH_TB14', 'SH_TB15')  # rhi
                self.slt('SH_D3', 'SH_TB13', 'SH_D0')
                def bajo():
                    self.cp('SH_TB13', 'SH_D3')
                self._si('SH_D0', bajo)
                self.slt('SH_TB15', 'SH_D3', 'SH_D0')
                def alto():
                    self.cp('SH_TB15', 'SH_D3')
                self._si('SH_D0', alto)
                # table[si] = val
                self.cp('SH_TB4', 'SH_D1')
                self.add('SH_TB9', 'SH_D1')
                self._buf_escribir('SH_D1', 'SH_D3')
                # si++, c = (c+1) mod nout
                b.add(self.A('SH_TB9'), 1)
                b.add(self.A('SH_TB10'), 1)
                self.lt_u('SH_TB10', 'SH_TB2', 'SH_D0')
                self.not_b('SH_D0', 'SH_D1')
                def reset_c():
                    self.setc('SH_TB10', 0)
                self._si('SH_D1', reset_c)
                self.setc('SH_TB11', 1)
            self._si('SH_D0', dentro)
        b.while_(self.A('SH_TB11'), loop)
        # actualizar SH_ALLOC = table_start + total; R_DATA = table_start
        self.cp('SH_TB4', 'SH_TB6')
        self.add('SH_TB3', 'SH_TB6')
        self.cp('SH_TB6', 'SH_ALLOC')
        self._rec_escribir(rec, R_DATA, 'SH_TB4')

    def _parsear_tipo3(self, dict_pos):
        pars = self.pars
        b = self.b
        rec = 'SH_REC'
        # defaults Encode pairs [0,1] ya puestos en _inicializar_registro
        pars.scan_key(dict_pos, b'/Functions', b'endobj', 'SH_V0', 'SH_OPID')
        def hay():
            pars.saltar_ws('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')
            self._eqchar('SH_C', 91, 'SH_D0')
            def arr():
                b.add(self.A('SH_V0'), 1)
                self.setc('SH_P7', 0)   # k
                self.setc('SH_P8', 1)   # loop flag
                def loop():
                    self.clr('SH_P8')
                    pars.saltar_ws('SH_V0')
                    pars.leer_pdf('SH_V0', 'SH_C')
                    self._eqchar('SH_C', 93, 'SH_D0')
                    def no_fin():
                        # limites
                        self.setc('SH_TB0', MAXFUNC)
                        self.lt_u('SH_P7', 'SH_TB0', 'SH_D1')
                        def cabe_k():
                            self._wleer(WL_N, 'SH_TB1')
                            self.setc('SH_TB0', MAXFUNC)
                            self.lt_u('SH_TB1', 'SH_TB0', 'SH_D1')
                            # comprobar SH_ALLOC < SH_OFF+CABECERA
                            self.cp('SH_OFF', 'SH_TB2')
                            self.b.add(self.A('SH_TB2'), CABECERA)
                            self.lt_u('SH_ALLOC', 'SH_TB2', 'SH_D1')
                            def espacio():
                                # subrec = SH_ALLOC -> TB3
                                self.cp('SH_ALLOC', 'SH_TB3')
                                # guardar en R_SUBS + k
                                self.cp('SH_P7', 'SH_TB4')
                                self.b.add(self.A('SH_TB4'), R_SUBS)
                                self._rec_escribir(rec, 'SH_TB4', 'SH_TB3')
                                # avanzar alloc
                                self.b.add(self.A('SH_ALLOC'), STRIDE)
                                # cola: WL_POS[WL_N]=SH_V0, WL_REC[WL_N]=subrec
                                self._wleer(WL_N, 'SH_TB5')
                                self._warr_escribir(WL_POS, 'SH_TB5', 'SH_V0')
                                self._warr_escribir(WL_REC, 'SH_TB5', 'SH_TB3')
                                self.b.add(self.A('SH_TB5'), 1)
                                self._wescribir(WL_N, 'SH_TB5')
                                b.add(self.A('SH_P7'), 1)
                                self._saltar_objeto_pdf('SH_V0')
                                self.setc('SH_P8', 1)
                            self._rama2('SH_D1', espacio, self._fallo)
                        self._rama2('SH_D1', cabe_k, self._fallo)
                    self._rama2('SH_D0', lambda: None, no_fin)
                b.while_(self.A('SH_P8'), loop)
                self._rec_escribir(rec, R_K, 'SH_P7')
            self._si('SH_D0', arr)
        self._rama2('SH_OPID', hay, self._fallo)
        # Bounds
        self._leer_array_q16(dict_pos, b'/Bounds', 8, 'SH_P7')
        self.setc('SH_P6', 0)
        self.setc('SH_P8', 1)
        def loop_b():
            self.clr('SH_P8')
            self.setc('SH_TB2', 8)
            self.lt_u('SH_P6', 'SH_TB2', 'SH_TB3')
            def dentro():
                self.lt_u('SH_P6', 'SH_P7', 'SH_TB3')
                def hay_b():
                    self.cp('SH_P6', 'SH_TB4')
                    self._wtmp_leer('SH_TB4', 'SH_TB5')
                    self.cp('SH_P6', 'SH_TB6')
                    self.b.add(self.A('SH_TB6'), R_BOUNDS)
                    self._rec_escribir(rec, 'SH_TB6', 'SH_TB5')
                self._si('SH_TB3', hay_b)
                b.add(self.A('SH_P6'), 1)
                self.setc('SH_P8', 1)
            self._si('SH_TB3', dentro)
        b.while_(self.A('SH_P8'), loop_b)
        # Encode
        self._leer_array_q16(dict_pos, b'/Encode', 16, 'SH_P7')
        self.setc('SH_P6', 0)
        self.setc('SH_P8', 1)
        def loop_e():
            self.clr('SH_P8')
            self.setc('SH_TB2', 16)
            self.lt_u('SH_P6', 'SH_TB2', 'SH_TB3')
            def dentro():
                self.lt_u('SH_P6', 'SH_P7', 'SH_TB3')
                def hay_e():
                    self.cp('SH_P6', 'SH_TB4')
                    self._wtmp_leer('SH_TB4', 'SH_TB5')
                    self.cp('SH_P6', 'SH_TB6')
                    self.b.add(self.A('SH_TB6'), R_ENCODE)
                    self._rec_escribir(rec, 'SH_TB6', 'SH_TB5')
                self._si('SH_TB3', hay_e)
                b.add(self.A('SH_P6'), 1)
                self.setc('SH_P8', 1)
            self._si('SH_TB3', dentro)
        b.while_(self.A('SH_P8'), loop_e)

    def _preparar_arbol_funciones(self, raw_pos_cell):
        """Crea los registros de la funcion y sus subfunciones (cola)."""
        b = self.b
        # SH_OFF = LEN + 32 (zona de trabajo tras el PDF)
        self.cp('LEN', 'SH_OFF')
        b.add(self.A('SH_OFF'), 32)
        # SH_ALLOC = SH_OFF + REC_BASE
        self.cp('SH_OFF', 'SH_ALLOC')
        b.add(self.A('SH_ALLOC'), REC_BASE)
        # main record
        self.cp('SH_ALLOC', 'SH_RECMAIN')
        # cola: indice 0
        self.setc('SH_TB0', 0)
        self._warr_escribir(WL_POS, 'SH_TB0', raw_pos_cell)
        self._warr_escribir(WL_REC, 'SH_TB0', 'SH_RECMAIN')
        self.setc('SH_TB1', 1)
        self._wescribir(WL_N, 'SH_TB1')
        self.setc('SH_TB2', 0)
        self._wescribir(WL_I, 'SH_TB2')
        # avanzar alloc para el principal
        self.b.add(self.A('SH_ALLOC'), STRIDE)
        self.setc('SH_P6', 1)
        def loop():
            # flag = (WL_I < WL_N) and SH_FOUND
            self._wleer(WL_I, 'SH_TB0')
            self._wleer(WL_N, 'SH_TB1')
            self.lt_u('SH_TB0', 'SH_TB1', 'SH_D0')
            self.is_true('SH_FOUND', 'SH_D1')
            self.band('SH_D0', 'SH_D1', 'SH_D2')
            def dentro():
                self._wleer(WL_I, 'SH_TB0')
                self._warr_leer(WL_POS, 'SH_TB0', 'SH_V0')
                self._warr_leer(WL_REC, 'SH_TB0', 'SH_REC')
                self.b.add(self.A('SH_TB0'), 1)
                self._wescribir(WL_I, 'SH_TB0')
                self.pars.resolver_objeto_pdf('SH_V0', 'SH_V1', 'SH_V2',
                                               'SH_OK')
                def ok():
                    self.pars._rt_sh_contenido_objeto('SH_V1', 'SH_V2',
                                                       'SH_OP')
                    self._parsear_funcion_en('SH_OP')
                self._rama2('SH_OK', ok, self._fallo)
                # recomputar flag para while
                self._wleer(WL_I, 'SH_TB0')
                self._wleer(WL_N, 'SH_TB1')
                self.lt_u('SH_TB0', 'SH_TB1', 'SH_D0')
                self.is_true('SH_FOUND', 'SH_D1')
                self.band('SH_D0', 'SH_D1', 'SH_P6')
            self._rama2('SH_D2', dentro, lambda: self.clr('SH_P6'))
        b.while_(self.A('SH_P6'), loop)

    # -- preparacion general de sombreados Type 1/2/3 ----------------------
    def preparar_sh_runtime(self, d_ctm, wpx_addr, hpx_addr, pw_addr, ph_addr):
        """Prepara sombreado Type 1/2/3 (funciones 0/2/3/4) en runtime."""
        pars = self.pars
        self.clr('SH_ACT')
        self.clr('SH_PATRON')
        self.setc('SH_FOUND', 1)
        self.clr('SH_HASBB')
        self.clr('SH_FLATE')
        self.clr('SH_EXT0')
        self.clr('SH_EXT1')
        self.init_constantes()
        pars.emitir_localizar_recurso_runtime(b'Shading', res_cell='RT_RES')
        def localizado():
            pars._rt_sh_contenido_objeto('RT_OBJ', 'RT_KIND', 'SH_POS')
            pars._rt_sh_clave_entero('SH_POS', b'/ShadingType', 'SH_TYPE', 2)
            def valido():
                pars._rt_sh_clave_ncomp('SH_POS', 'SH_COMP')
                self.setc('SH_P0', 0)
                for t in (1, 3, 4):
                    self._eqchar('SH_COMP', t, 'SH_D0')
                    self._si('SH_D0', lambda: self.setc('SH_P0', 1))
                def sigue():
                    self._cuerpo_sh_runtime(d_ctm, wpx_addr, hpx_addr,
                                            pw_addr, ph_addr)
                self._si('SH_P0', sigue)
            # solo tipos 1,2,3
            self.setc('SH_P0', 0)
            for t in (1, 2, 3):
                self._eqchar('SH_TYPE', t, 'SH_D0')
                self._si('SH_D0', lambda: self.setc('SH_P0', 1))
            self._si('SH_P0', valido)
        self._si('RT_OK', localizado)

    def preparar_sh_patron_runtime(self, d_ctm, wpx_addr, hpx_addr,
                                   pw_addr, ph_addr):
        """Prepara un PatternType 2 (sombreado) en runtime; SH_ACT=1 si vale."""
        pars = self.pars
        self.clr('SH_ACT')
        self.clr('SH_PATRON')
        self.setc('SH_FOUND', 1)
        self.clr('SH_HASBB')
        self.clr('SH_FLATE')
        self.clr('SH_EXT0')
        self.clr('SH_EXT1')
        self.init_constantes()
        pars.emitir_localizar_recurso_runtime(b'Pattern', res_cell='RT_RES')
        def ok_pat():
            pars._rt_sh_contenido_objeto('RT_OBJ', 'RT_KIND', 'SH_POS')
            pars._rt_sh_clave_entero('SH_POS', b'/PatternType', 'SH_P1', 1)
            self._eqchar('SH_P1', 2, 'SH_D0')
            def es_sombra():
                # Pattern /Matrix (default identidad) -> SH_PATMAT0..5
                self._clave_q40_array('SH_POS', b'/Matrix',
                                      ['SH_PATMAT0', 'SH_PATMAT1',
                                       'SH_PATMAT2', 'SH_PATMAT3',
                                       'SH_PATMAT4', 'SH_PATMAT5'],
                                      (1 << 40, 0, 0, 1 << 40, 0, 0),
                                      parada=b'endobj')
                pars.scan_key('SH_POS', b'/Shading', b'endobj', 'SH_V0',
                              'SH_OPID')
                def hay_sh():
                    pars.resolver_objeto_pdf('SH_V0', 'SH_V1', 'SH_V2',
                                             'SH_OK')
                    def res():
                        pars._rt_sh_contenido_objeto('SH_V1', 'SH_V2',
                                                      'SH_POS')
                        pars._rt_sh_clave_ncomp('SH_POS', 'SH_COMP')
                        pars._rt_sh_clave_entero('SH_POS', b'/ShadingType',
                                                 'SH_TYPE', 2)
                        self.setc('SH_PATRON', 1)
                        self._cuerpo_sh_runtime(d_ctm, wpx_addr, hpx_addr,
                                                pw_addr, ph_addr,
                                                es_patron=True)
                    self._rama2('SH_OK', res, self._fallo)
                self._rama2('SH_OPID', hay_sh, self._fallo)
            self._rama2('SH_D0', es_sombra, self._fallo)
        self._rama2('RT_OK', ok_pat, self._fallo)

    def _cuerpo_sh_runtime(self, d_ctm, wpx_addr, hpx_addr, pw_addr, ph_addr,
                           es_patron=False):
        pars = self.pars
        b = self.b
        Q1 = 1 << 40
        # Domain segun tipo: Type 1 x0 x1 y0 y1; Type 2/3 [d0 d1]
        self._eqchar('SH_TYPE', 1, 'SH_D0')
        def dom_t1():
            self._clave_q40_array('SH_POS', b'/Domain',
                                  ['SH_DOM0', 'SH_DOM1', 'SH_DOM2',
                                   'SH_DOM3'], (0, Q1, 0, Q1),
                                  parada=b'endobj')
        def dom_t23():
            self._clave_q40_array('SH_POS', b'/Domain',
                                  ['SH_DOM0', 'SH_DOM1'], (0, Q1),
                                  parada=b'endobj')
        self._rama2('SH_D0', dom_t1, dom_t23)
        # Matrix del sombreado
        self._clave_q40_array('SH_POS', b'/Matrix',
                              ['SH_MAT0', 'SH_MAT1', 'SH_MAT2',
                               'SH_MAT3', 'SH_MAT4', 'SH_MAT5'],
                              (Q1, 0, 0, Q1, 0, 0), parada=b'endobj')
        if es_patron:
            # SH_MAT = SH_PATMAT o SH_MAT
            self._aff_comp(['SH_TB0', 'SH_TB1', 'SH_TB2',
                            'SH_TB3', 'SH_TB4', 'SH_TB5'],
                           ['SH_PATMAT0', 'SH_PATMAT1', 'SH_PATMAT2',
                            'SH_PATMAT3', 'SH_PATMAT4', 'SH_PATMAT5'],
                           ['SH_MAT0', 'SH_MAT1', 'SH_MAT2',
                            'SH_MAT3', 'SH_MAT4', 'SH_MAT5'])
            for i in range(6):
                self.cp('SH_TB%d' % i, 'SH_MAT%d' % i)
        # Coords Type 2/3
        self._eqchar('SH_TYPE', 1, 'SH_D0')
        def coords():
            self._clave_q40_array('SH_POS', b'/Coords',
                                  ['SH_COORD0', 'SH_COORD1', 'SH_COORD2',
                                   'SH_COORD3', 'SH_COORD4', 'SH_COORD5'],
                                  (0, 0, 0, 0, 0, 0), parada=b'endobj')
        def sin_coords():
            for i in range(6):
                self.clr('SH_COORD%d' % i)
        self._rama2('SH_D0', sin_coords, coords)
        # Extend [b0 b1] (solo Type 2/3)
        self._eqchar('SH_TYPE', 1, 'SH_D0')
        def extend_no():
            self._clave_extend('SH_POS')
        def extend_si():
            self.clr('SH_EXT0')
            self.clr('SH_EXT1')
        self._rama2('SH_D0', extend_si, extend_no)
        # BBox opcional
        pars.scan_key('SH_POS', b'/BBox', b'endobj', 'SH_V0', 'SH_OPID')
        def hay_bb():
            self.setc('SH_HASBB', 1)
            pars.saltar_ws('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')
            self._eqchar('SH_C', 91, 'SH_V4')
            def arr():
                b.add(self.A('SH_V0'), 1)
                for d in ('SH_BB0', 'SH_BB1', 'SH_BB2', 'SH_BB3'):
                    self.leer_num_pdf_q40('SH_V0', d)
            self._si('SH_V4', arr)
        self._si('SH_OPID', hay_bb)
        # Function
        self._si_vivo(lambda: self._resolver_funcion(d_ctm, wpx_addr,
                                                     hpx_addr, pw_addr, ph_addr))

    def _clave_extend(self, dict_pos):
        pars = self.pars
        b = self.b
        self.clr('SH_EXT0')
        self.clr('SH_EXT1')
        pars.scan_key(dict_pos, b'/Extend', b'endobj', 'SH_V0', 'SH_OPID')
        def hay():
            pars.saltar_ws('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')
            self._eqchar('SH_C', 91, 'SH_D0')
            def arr():
                b.add(self.A('SH_V0'), 1)
                for ext in ('SH_EXT0', 'SH_EXT1'):
                    pars.saltar_ws('SH_V0')
                    pars.leer_pdf('SH_V0', 'SH_C')
                    self._eqchar('SH_C', 116, 'SH_D1')  # 't'
                    def si_t():
                        pars.consumir_palabra('SH_V0', b'true', 'SH_OK')
                        self.setc(ext, 1)
                    self._si('SH_D1', si_t)
                    self.not_b('SH_D1', 'SH_D2')
                    def no_t():
                        pars.consumir_palabra('SH_V0', b'false', 'SH_OK')
                        self.clr(ext)
                        # si no era false, saltar token
                    self._si('SH_D2', no_t)
            self._si('SH_D0', arr)
        self._si('SH_OPID', hay)

    def _resolver_funcion(self, d_ctm, wpx_addr, hpx_addr, pw_addr, ph_addr):
        pars = self.pars
        pars.scan_key('SH_POS', b'/Function', b'endobj', 'SH_V0', 'SH_OPID')
        def hay():
            self._preparar_arbol_funciones('SH_V0')
            self._si_vivo(lambda: self._calcular_transformacion(
                d_ctm, wpx_addr, hpx_addr, pw_addr, ph_addr))
        self._rama2('SH_OPID', hay, self._fallo)

    # -- geometria axial/radial y transformacion ---------------------------
    def _calcular_transformacion(self, d_ctm, wpx_addr, hpx_addr,
                                 pw_addr, ph_addr):
        b = self.b
        for i in range(6):
            self._strip_q40(d_ctm[i], 'SH_TB%d' % i)
        for src, dst in ((pw_addr, 'SH_TB13'), (wpx_addr, 'SH_TB14')):
            self.cp(src, 'SH_TB10')
            self.shl('SH_TB10', 16, 'SH_TB11')
            self.shl('SH_TB11', 16, 'SH_TB12')
            self.shl('SH_TB12', 8, dst)
        self.q40_div('SH_TB13', 'SH_TB14', 'SH_TB6')  # sx
        for src, dst in ((ph_addr, 'SH_TB13'), (hpx_addr, 'SH_TB14')):
            self.cp(src, 'SH_TB10')
            self.shl('SH_TB10', 16, 'SH_TB11')
            self.shl('SH_TB11', 16, 'SH_TB12')
            self.shl('SH_TB12', 8, dst)
        self.q40_div('SH_TB13', 'SH_TB14', 'SH_TB7')  # sy
        self.cp('SH_TB6', 'SH_TB8')
        self.clr('SH_TB9')
        self.clr('SH_TB10')
        self.neg('SH_TB7', 'SH_TB11')
        self.clr('SH_TB12')
        self.cp(ph_addr, 'SH_TB14')
        self.shl('SH_TB14', 16, 'SH_TB15')
        self.shl('SH_TB15', 16, 'SH_TB14')
        self.shl('SH_TB14', 8, 'SH_TB13')
        self._inv_aff_mean(['SH_TB0', 'SH_TB1', 'SH_TB2',
                            'SH_TB3', 'SH_TB4', 'SH_TB5'],
                           ['SH_INV0', 'SH_INV1', 'SH_INV2',
                            'SH_INV3', 'SH_INV4', 'SH_INV5'])
        self._aff_comp(['SH_TB0', 'SH_TB1', 'SH_TB2',
                        'SH_TB3', 'SH_TB4', 'SH_TB5'],
                       ['SH_INV0', 'SH_INV1', 'SH_INV2',
                        'SH_INV3', 'SH_INV4', 'SH_INV5'],
                       ['SH_TB8', 'SH_TB9', 'SH_TB10',
                        'SH_TB11', 'SH_TB12', 'SH_TB13'])
        self._inv_aff_mean(['SH_MAT0', 'SH_MAT1', 'SH_MAT2',
                            'SH_MAT3', 'SH_MAT4', 'SH_MAT5'],
                           ['SH_TB8', 'SH_TB9', 'SH_TB10',
                            'SH_TB11', 'SH_TB12', 'SH_TB13'])
        self._aff_comp(['SH_INV0', 'SH_INV1', 'SH_INV2',
                        'SH_INV3', 'SH_INV4', 'SH_INV5'],
                       ['SH_TB8', 'SH_TB9', 'SH_TB10',
                        'SH_TB11', 'SH_TB12', 'SH_TB13'],
                       ['SH_TB0', 'SH_TB1', 'SH_TB2',
                        'SH_TB3', 'SH_TB4', 'SH_TB5'])
        self.cp('SH_INV4', 'SH_UB')
        self._q40_half('SH_INV0', 'SH_TB0')
        self.add('SH_TB0', 'SH_UB')
        self._q40_half('SH_INV2', 'SH_TB0')
        self.add('SH_TB0', 'SH_UB')
        self.cp('SH_INV5', 'SH_VB')
        self._q40_half('SH_INV1', 'SH_TB0')
        self.add('SH_TB0', 'SH_VB')
        self._q40_half('SH_INV3', 'SH_TB0')
        self.add('SH_TB0', 'SH_VB')
        # bounds efectivos
        self._eqchar('SH_TYPE', 1, 'SH_D0')
        def bounds_t1():
            self.cp('SH_DOM0', 'SH_UX0')
            self.cp('SH_DOM1', 'SH_UX1')
            self.cp('SH_DOM2', 'SH_VY0')
            self.cp('SH_DOM3', 'SH_VY1')
        def bounds_t23():
            self.setc('SH_UX0', (-(1 << 61)) & ((1 << 64) - 1))
            self.setc('SH_UX1', 1 << 61)
            self.cp('SH_UX0', 'SH_VY0')
            self.cp('SH_UX1', 'SH_VY1')
        self._rama2('SH_D0', bounds_t1, bounds_t23)
        self.eq0('SH_HASBB', 'SH_D0')
        def con_bb():
            self._smax('SH_UX0', 'SH_BB0', 'SH_TB0')
            self.cp('SH_TB0', 'SH_UX0')
            self._smin('SH_UX1', 'SH_BB2', 'SH_TB0')
            self.cp('SH_TB0', 'SH_UX1')
            self._smax('SH_VY0', 'SH_BB1', 'SH_TB0')
            self.cp('SH_TB0', 'SH_VY0')
            self._smin('SH_VY1', 'SH_BB3', 'SH_TB0')
            self.cp('SH_TB0', 'SH_VY1')
        self._rama2('SH_D0', lambda: None, con_bb)
        # Domain del sombreado a Q16
        self.to_q16_q40('SH_DOM0', 'SH_DOMQ0')
        self.to_q16_q40('SH_DOM1', 'SH_DOMQ1')
        # geometria segun tipo
        self._eqchar('SH_TYPE', 2, 'SH_D0')
        self._rama2('SH_D0', lambda: self._geom_axial(),
                    lambda: self._rama2_geom_radial())
        # activar si FOUND
        self.b.is_nonzero(self.A('SH_FOUND'), self.A('SH_P0'),
                          self.c['SH_Z0'], self.c['SH_Z1'])
        def activa():
            self.setc('SH_ACT', 1)
        self._si('SH_P0', activa)

    def _rama2_geom_radial(self):
        self._eqchar('SH_TYPE', 3, 'SH_D0')
        self._rama2('SH_D0', lambda: self._geom_radial(),
                    lambda: None)

    def _geom_axial(self):
        b = self.b
        # dx = COORD2-COORD0 -> TB0, dy = COORD3-COORD1 -> TB1
        self.sub_u('SH_TB0', 'SH_COORD2', 'SH_COORD0')
        self.sub_u('SH_TB1', 'SH_COORD3', 'SH_COORD1')
        # den = dx^2+dy^2 -> TB2
        self.q40_mul('SH_TB0', 'SH_TB0', 'SH_TB2')
        self.q40_mul('SH_TB1', 'SH_TB1', 'SH_TB3')
        self.add('SH_TB3', 'SH_TB2')
        self.eq0('SH_TB2', 'SH_D0')
        def degenerado():
            self.clr('SH_G0')
            self.clr('SH_G1')
            self.clr('SH_G2')
        def normal():
            # A = dx/den -> TB3 ; B = dy/den -> TB4
            self.q40_div('SH_TB0', 'SH_TB2', 'SH_TB3')
            self.q40_div('SH_TB1', 'SH_TB2', 'SH_TB4')
            # C = -(x0*dx + y0*dy)/den -> TB5
            self.q40_mul('SH_COORD0', 'SH_TB0', 'SH_TB5')
            self.q40_mul('SH_COORD1', 'SH_TB1', 'SH_TB6')
            self.add('SH_TB6', 'SH_TB5')
            self.q40_div('SH_TB5', 'SH_TB2', 'SH_TB5')
            self.neg('SH_TB5', 'SH_TB5')
            # t0 = A*U0 + B*V0 + C -> G0
            self.q40_mul('SH_TB3', 'SH_UB', 'SH_G0')
            self.q40_mul('SH_TB4', 'SH_VB', 'SH_TB6')
            self.add('SH_TB6', 'SH_G0')
            self.add('SH_TB5', 'SH_G0')
            # dtx = A*INV0 + B*INV1 -> G1
            self.q40_mul('SH_TB3', 'SH_INV0', 'SH_G1')
            self.q40_mul('SH_TB4', 'SH_INV1', 'SH_TB6')
            self.add('SH_TB6', 'SH_G1')
            # dty = A*INV2 + B*INV3 -> G2
            self.q40_mul('SH_TB3', 'SH_INV2', 'SH_G2')
            self.q40_mul('SH_TB4', 'SH_INV3', 'SH_TB6')
            self.add('SH_TB6', 'SH_G2')
        self._rama2('SH_D0', degenerado, normal)

    def _geom_radial(self):
        b = self.b
        for i in range(6):
            self.to_q16_q40('SH_COORD%d' % i, 'SH_G%d' % i)
        # G6=dx=G3-G0, G7=dy=G4-G1, G8=dr=G5-G2
        self.sub_u('SH_G6', 'SH_G3', 'SH_G0')
        self.sub_u('SH_G7', 'SH_G4', 'SH_G1')
        self.sub_u('SH_G8', 'SH_G5', 'SH_G2')
        # G9 = A = dx^2+dy^2-dr^2
        self.q16_mul('SH_G6', 'SH_G6', 'SH_G9')
        self.q16_mul('SH_G7', 'SH_G7', 'SH_TB0')
        self.add('SH_TB0', 'SH_G9')
        self.q16_mul('SH_G8', 'SH_G8', 'SH_TB0')
        self.sub_u('SH_G9', 'SH_G9', 'SH_TB0')
        # G10 = B0 = -2*r0*dr
        self.q16_mul('SH_G2', 'SH_G8', 'SH_G10')
        self.q16_mul('SH_KQ2', 'SH_G10', 'SH_G10')
        self.neg('SH_G10', 'SH_G10')
        # G11 = Bx = -2*dx
        self.q16_mul('SH_KQ2', 'SH_G6', 'SH_G11')
        self.neg('SH_G11', 'SH_G11')
        # G12 = By = -2*dy
        self.q16_mul('SH_KQ2', 'SH_G7', 'SH_G12')
        self.neg('SH_G12', 'SH_G12')
        # G13 = r0^2
        self.q16_mul('SH_G2', 'SH_G2', 'SH_G13')
        # G14 = 2A si A != 0 (division exacta por pixel en _rad_cuadratica)
        self.eq0('SH_G9', 'SH_D0')
        def a_cero():
            self.clr('SH_G14')
        def a_ok():
            self.q16_mul('SH_KQ2', 'SH_G9', 'SH_G14')
        self._rama2('SH_D0', a_cero, a_ok)
        # G15 = signo + si (r1>r0) == (A>0)
        self.slt('SH_G2', 'SH_G5', 'SH_TB0')   # r0<r1
        self.slt('SH_KQ0', 'SH_G9', 'SH_TB1')  # A>0
        self.eq('SH_TB0', 'SH_TB1', 'SH_G15')

    # -- evaluacion de funciones 0/2/3/4 -----------------------------------
    def q16_pow(self, x, n, out):
        """x**n en Q16.16 (x>0).  Entero por cuadrados; real via ln/exp."""
        b = self.b
        # TB0=x, TB1=n, TB2=out, TB3=exp/base/res, ...
        self.cp(x, 'SH_TB0')
        self.cp(n, 'SH_TB1')
        self.clr(out)
        self.eq0(n, 'SH_D0')
        def n_cero():
            self.setc(out, 1 << FBITS)
        self._si('SH_D0', n_cero)
        self.not_b('SH_D0', 'SH_D1')
        def n_no_cero():
            # x <= 0 -> 0
            self.slt('SH_KQ0', 'SH_TB0', 'SH_D0')  # 0 < x
            def x_pos():
                # entero? n & 0xFFFF == 0
                self.shr('SH_TB1', FBITS, 'SH_TB2', 'SH_TB3')
                self.eq0('SH_TB3', 'SH_D0')
                self._rama2('SH_D0', lambda: self._pow_entero(out),
                            lambda: self._pow_real(out))
            self._si('SH_D0', x_pos)
        self._si('SH_D1', n_no_cero)

    def _pow_entero(self, out):
        b = self.b
        # guardar signo de n en TB9 antes de abs
        self.slt('SH_TB1', 'SH_KQ0', 'SH_TB9')
        self.q16_abs('SH_TB1', 'SH_TB1')
        self.shr('SH_TB1', FBITS, 'SH_TB2', 'SH_TB3')
        self.cp('SH_TB0', 'SH_TB4')
        self.setc('SH_TB5', 1 << FBITS)
        self.setc('SH_TB6', 1)
        def loop():
            self.clr('SH_TB6')
            self.eq0('SH_TB2', 'SH_TB7')
            self.not_b('SH_TB7', 'SH_TB8')
            def dentro():
                self.shr('SH_TB2', 1, 'SH_TB7', 'SH_TB8')
                def bit1():
                    self.q16_mul('SH_TB5', 'SH_TB4', 'SH_TB5')
                self._si('SH_TB8', bit1)
                self.cp('SH_TB7', 'SH_TB2')
                self.q16_mul('SH_TB4', 'SH_TB4', 'SH_TB4')
                self.eq0('SH_TB2', 'SH_TB7')
                self.not_b('SH_TB7', 'SH_TB8')
                self._si('SH_TB8', lambda: self.setc('SH_TB6', 1))
            self._si('SH_TB8', dentro)
        b.while_(self.A('SH_TB6'), loop)
        self.is_true('SH_TB9', 'SH_D0')
        def negativo():
            self.q16_div('SH_KQ1', 'SH_TB5', 'SH_TB5')
        self._si('SH_D0', negativo)
        self.cp('SH_TB5', out)

    def _pow_real(self, out):
        # ln(x) -> TB2 ; y = n*ln -> TB3 ; exp(y) -> out
        self.ln_q32('SH_TB0', 'SH_TB2')
        self.q16_mul('SH_TB1', 'SH_TB2', 'SH_TB3')
        self.exp_q32('SH_TB3', out)

    def _evaluar_tipo2(self):
        b = self.b
        rec = 'SH_REC'
        # input SH_FX clamp a Domain
        self._rec_leer(rec, R_D0, 'SH_TB0')
        self._rec_leer(rec, R_D1, 'SH_TB1')
        self.slt('SH_FX', 'SH_TB0', 'SH_D0')
        def bajo():
            self.cp('SH_TB0', 'SH_FX')
        self._si('SH_D0', bajo)
        self.slt('SH_TB1', 'SH_FX', 'SH_D0')
        def alto():
            self.cp('SH_TB1', 'SH_FX')
        self._si('SH_D0', alto)
        # p = x^N -> SH_P7 (pow usa TB0..TB7, P0..P6)
        self._rec_leer(rec, R_N, 'SH_TB8')
        self.q16_pow('SH_FX', 'SH_TB8', 'SH_P7')
        # loop componentes
        self._rec_leer(rec, R_NOUT, 'SH_TB9')  # nout
        self.setc('SH_P6', 0)  # c
        self.setc('SH_P8', 1)
        def loop():
            self.clr('SH_P8')
            self.lt_u('SH_P6', 'SH_TB9', 'SH_D0')
            def dentro():
                # C0, C1
                self.cp('SH_P6', 'SH_TB10')
                self.b.add(self.A('SH_TB10'), R_C0)
                self._rec_leer(rec, 'SH_TB10', 'SH_TB11')
                self.cp('SH_P6', 'SH_TB12')
                self.b.add(self.A('SH_TB12'), R_C1)
                self._rec_leer(rec, 'SH_TB12', 'SH_TB13')
                # val = C0 + p*(C1-C0)
                self.cp('SH_TB13', 'SH_TB14')
                self.sub_u('SH_TB14', 'SH_TB14', 'SH_TB11')
                self.q16_mul('SH_P7', 'SH_TB14', 'SH_TB15')
                self.cp('SH_TB11', 'SH_TB14')
                self.add('SH_TB15', 'SH_TB14')
                self._out_escribir('SH_P6', 'SH_TB14')
                b.add(self.A('SH_P6'), 1)
                self.setc('SH_P8', 1)
            self._si('SH_D0', dentro)
        b.while_(self.A('SH_P8'), loop)
        self.setc('SH_FOUND', 1)

    def _evaluar_tipo0(self):
        b = self.b
        rec = 'SH_REC'
        # clamp x a Domain
        self._rec_leer(rec, R_D0, 'SH_TB0')
        self._rec_leer(rec, R_D1, 'SH_TB1')
        self.slt('SH_FX', 'SH_TB0', 'SH_D0')
        def bajo():
            self.cp('SH_TB0', 'SH_FX')
        self._si('SH_D0', bajo)
        self.slt('SH_TB1', 'SH_FX', 'SH_D0')
        def alto():
            self.cp('SH_TB1', 'SH_FX')
        self._si('SH_D0', alto)
        # e = enc0 + (x-d0)*(enc1-enc0)/(d1-d0)
        self._rec_leer(rec, R_ENC0, 'SH_TB2')
        self._rec_leer(rec, R_ENC1, 'SH_TB3')
        self.cp('SH_TB3', 'SH_TB4')
        self.sub_u('SH_TB4', 'SH_TB4', 'SH_TB2')  # enc1-enc0
        self.cp('SH_FX', 'SH_TB5')
        self.sub_u('SH_TB5', 'SH_TB5', 'SH_TB0')  # x-d0
        self.q16_mul('SH_TB5', 'SH_TB4', 'SH_TB5')
        self.cp('SH_TB1', 'SH_TB6')
        self.sub_u('SH_TB6', 'SH_TB6', 'SH_TB0')  # d1-d0
        self.eq0('SH_TB6', 'SH_D0')
        def den0():
            self.cp('SH_TB2', 'SH_TB5')
        def den_ok():
            self.q16_div('SH_TB5', 'SH_TB6', 'SH_TB5')
            self.add('SH_TB2', 'SH_TB5')
        self._rama2('SH_D0', den0, den_ok)
        # clamp e a [0, (size-1)<<FBITS]
        self.slt('SH_TB5', 'SH_KQ0', 'SH_D0')
        def e0():
            self.clr('SH_TB5')
        self._si('SH_D0', e0)
        self._rec_leer(rec, R_SIZE, 'SH_TB7')
        self.b.sub(self.A('SH_TB7'), 1)
        self.cp('SH_TB7', 'SH_TB12')
        self.shl('SH_TB12', FBITS, 'SH_TB7')
        self.slt('SH_TB7', 'SH_TB5', 'SH_D0')
        def emax():
            self.cp('SH_TB7', 'SH_TB5')
        self._si('SH_D0', emax)
        # i0 = e>>FBITS -> TB8, frac -> TB9
        self.shr('SH_TB5', FBITS, 'SH_TB8', 'SH_TB9')
        # i1 = min(i0+1, size-1) -> TB10
        self.cp('SH_TB8', 'SH_TB10')
        self.b.add(self.A('SH_TB10'), 1)
        self.slt('SH_TB7', 'SH_TB10', 'SH_D0')
        def cap():
            self._rec_leer(rec, R_SIZE, 'SH_TB10')
            self.b.sub(self.A('SH_TB10'), 1)
        self._si('SH_D0', cap)
        # table base = R_DATA -> TB11
        self._rec_leer(rec, R_DATA, 'SH_TB11')
        # idx0 = i0*nout -> TB12 ; idx1 -> TB13
        self._rec_leer(rec, R_NOUT, 'SH_TB14')
        self.umul('SH_TB8', 'SH_TB14', 'SH_TB12')
        self.umul('SH_TB10', 'SH_TB14', 'SH_TB13')
        # loop componentes
        self.setc('SH_P6', 0)
        self.setc('SH_P8', 1)
        def loop():
            self.clr('SH_P8')
            self.lt_u('SH_P6', 'SH_TB14', 'SH_D0')
            def dentro():
                # s0 = table[idx0+c] -> TB0 ; s1 -> TB1
                self.cp('SH_TB11', 'SH_TB2')
                self.add('SH_TB12', 'SH_TB2')
                self.add('SH_P6', 'SH_TB2')
                self._buf_leer('SH_TB2', 'SH_TB0')
                self.cp('SH_TB11', 'SH_TB2')
                self.add('SH_TB13', 'SH_TB2')
                self.add('SH_P6', 'SH_TB2')
                self._buf_leer('SH_TB2', 'SH_TB1')
                # out = s0 + frac*(s1-s0)
                self.cp('SH_TB1', 'SH_TB2')
                self.sub_u('SH_TB2', 'SH_TB2', 'SH_TB0')
                self.q16_mul('SH_TB9', 'SH_TB2', 'SH_TB3')
                self.cp('SH_TB0', 'SH_TB2')
                self.add('SH_TB3', 'SH_TB2')
                self._out_escribir('SH_P6', 'SH_TB2')
                b.add(self.A('SH_P6'), 1)
                self.setc('SH_P8', 1)
            self._si('SH_D0', dentro)
        b.while_(self.A('SH_P8'), loop)
        self.setc('SH_FOUND', 1)

    def _clamp_rango(self, rec):
        """Recorta OUTBUF[0..nout-1] al /Range del registro rec."""
        b = self.b
        self.cp(rec, 'SH_P5')
        rec = 'SH_P5'
        self._rec_leer(rec, R_NOUT, 'SH_TB0')
        self.setc('SH_P6', 0)
        self.setc('SH_P8', 1)
        def loop():
            self.clr('SH_P8')
            self.lt_u('SH_P6', 'SH_TB0', 'SH_D0')
            def dentro():
                self._out_leer('SH_P6', 'SH_TB1')
                # offset range = R_RANGE + 2*c -> TB2
                self.cp('SH_P6', 'SH_TB2')
                self.add('SH_P6', 'SH_TB2')
                self.b.add(self.A('SH_TB2'), R_RANGE)
                self._rec_leer(rec, 'SH_TB2', 'SH_TB3')  # lo
                self.cp('SH_TB2', 'SH_TB4')
                self.b.add(self.A('SH_TB4'), 1)
                self._rec_leer(rec, 'SH_TB4', 'SH_TB5')  # hi
                self.slt('SH_TB1', 'SH_TB3', 'SH_D1')
                def bajo():
                    self.cp('SH_TB3', 'SH_TB1')
                self._si('SH_D1', bajo)
                self.slt('SH_TB5', 'SH_TB1', 'SH_D1')
                def alto():
                    self.cp('SH_TB5', 'SH_TB1')
                self._si('SH_D1', alto)
                self._out_escribir('SH_P6', 'SH_TB1')
                b.add(self.A('SH_P6'), 1)
                self.setc('SH_P8', 1)
            self._si('SH_D0', dentro)
        b.while_(self.A('SH_P8'), loop)

    def _evaluar_tipo4(self, nargs):
        b = self.b
        rec = 'SH_REC'
        self._rec_leer(rec, R_PROG, 'SH_PROG0')
        self._rec_leer(rec, R_PLEN, 'SH_PLEN')
        self._rec_leer(rec, R_HEAP, 'SH_HEAP')
        self._rec_leer(rec, R_NOUT, 'SH_NOUT')
        if nargs == 1:
            self.cp('SH_FX', 'SH_V0')
        self.emitir_evaluar(nargs)

    def _evaluar_funcion_general(self):
        """Evalua la funcion de SH_RECMAIN en SH_FX; salida en OUTBUF."""
        b = self.b
        self.clr('SH_DEPTH')
        self.cp('SH_RECMAIN', 'SH_REC')
        self.setc('SH_FOUND', 0)
        self.setc('SH_P8', 1)  # loop flag
        def loop():
            self.clr('SH_P8')
            # leer tipo
            self._rec_leer('SH_REC', R_TYPE, 'SH_TB0')
            # dispatch
            self._eqchar('SH_TB0', 0, 'SH_D0')
            self._rama2('SH_D0', lambda: self._ev_base_tipo(0),
                        lambda: self._ev_disp1())
        b.while_(self.A('SH_P8'), loop)
        # si exito, recortar Range de todos los registros de la pila
        self._si_vivo(lambda: self._clamp_pila())

    def _ev_disp1(self):
        self._rec_leer('SH_REC', R_TYPE, 'SH_TB0')
        self._eqchar('SH_TB0', 2, 'SH_D0')
        self._rama2('SH_D0', lambda: self._ev_base_tipo(2),
                    lambda: self._ev_disp2())

    def _ev_disp2(self):
        self._rec_leer('SH_REC', R_TYPE, 'SH_TB0')
        self._eqchar('SH_TB0', 4, 'SH_D0')
        self._rama2('SH_D0', lambda: self._ev_base_tipo(4),
                    lambda: self._ev_disp3())

    def _ev_disp3(self):
        self._rec_leer('SH_REC', R_TYPE, 'SH_TB0')
        self._eqchar('SH_TB0', 3, 'SH_D0')
        self._rama2('SH_D0', lambda: self._ev_tipo3(),
                    self._fallo)

    def _ev_base_tipo(self, tipo):
        b = self.b
        # guardar nout actual en SH_NOUT
        self._rec_leer('SH_REC', R_NOUT, 'SH_NOUT')
        if tipo == 0:
            self._evaluar_tipo0()
        elif tipo == 2:
            self._evaluar_tipo2()
        else:
            self._evaluar_tipo4(1)
        self._si_vivo(lambda: self._clamp_actual())
        self.setc('SH_P8', 0)

    def _clamp_actual(self):
        rec = 'SH_REC'
        self._clamp_rango(rec)

    def _clamp_pila(self):
        b = self.b
        self.setc('SH_P6', 1)
        def loop():
            self.clr('SH_P6')
            self.eq0('SH_DEPTH', 'SH_D0')
            self.not_b('SH_D0', 'SH_D1')
            def dentro():
                b.sub(self.A('SH_DEPTH'), 1)
                self._warr_leer(FSTACK, 'SH_DEPTH', 'SH_TB0')
                self._clamp_rango('SH_TB0')
                self.eq0('SH_DEPTH', 'SH_D0')
                self.not_b('SH_D0', 'SH_D1')
                self._si('SH_D1', lambda: self.setc('SH_P6', 1))
            self._si('SH_D1', dentro)
        b.while_(self.A('SH_P6'), loop)
        self.setc('SH_FOUND', 1)

    def _ev_tipo3(self):
        b = self.b
        self.cp('SH_REC', 'SH_P0')
        rec = 'SH_P0'
        # clamp x a Domain
        self._rec_leer(rec, R_D0, 'SH_TB0')
        self._rec_leer(rec, R_D1, 'SH_TB1')
        self.slt('SH_FX', 'SH_TB0', 'SH_D0')
        def bajo():
            self.cp('SH_TB0', 'SH_FX')
        self._si('SH_D0', bajo)
        self.slt('SH_TB1', 'SH_FX', 'SH_D0')
        def alto():
            self.cp('SH_TB1', 'SH_FX')
        self._si('SH_D0', alto)
        # k = R_K -> TB2
        self._rec_leer(rec, R_K, 'SH_TB2')
        # si k<=0 fallo
        self.setc('SH_TB3', 1)
        self.lt_u('SH_TB3', 'SH_TB2', 'SH_D0')
        self._rama2('SH_D0', lambda: None, self._fallo)
        # elegir sub i: i=0; mientras i < k-1 y x >= Bounds[i]: i++
        self.setc('SH_P6', 0)  # i
        self.cp('SH_TB2', 'SH_TB3')
        self.b.sub(self.A('SH_TB3'), 1)  # k-1
        self.setc('SH_P7', 1)
        def sel_loop():
            self.clr('SH_P7')
            self.lt_u('SH_P6', 'SH_TB3', 'SH_D0')
            def dentro():
                # bound = R_BOUNDS[i] -> TB4
                self.cp('SH_P6', 'SH_TB4')
                self.b.add(self.A('SH_TB4'), R_BOUNDS)
                self._rec_leer(rec, 'SH_TB4', 'SH_TB5')
                # si x < bound -> parar; si x >= bound -> i++
                self.slt('SH_FX', 'SH_TB5', 'SH_D0')
                self.not_b('SH_D0', 'SH_D1')
                def inc():
                    b.add(self.A('SH_P6'), 1)
                    self.setc('SH_P7', 1)
                self._si('SH_D1', inc)
            self._si('SH_D0', dentro)
        b.while_(self.A('SH_P7'), sel_loop)
        # guardar rec en pila
        self.cp('SH_DEPTH', 'SH_TB4')
        self._warr_escribir(FSTACK, 'SH_TB4', 'SH_REC')
        b.add(self.A('SH_DEPTH'), 1)
        # subrec = R_SUBS[i] -> SH_REC
        self.cp('SH_P6', 'SH_TB4')
        self.b.add(self.A('SH_TB4'), R_SUBS)
        self._rec_leer(rec, 'SH_TB4', 'SH_REC')
        # rango de subfuncion: lo = (i==0?D0:Bounds[i-1]) ; hi=(i==k-1?D1:Bounds[i])
        # guardar x original en TB5? ya se pierde si usamos TB; usar TB6
        self.cp('SH_FX', 'SH_TB6')
        self.eq0('SH_P6', 'SH_D0')
        def i0():
            self._rec_leer(rec, R_D0, 'SH_TB7')  # blo
        self._si('SH_D0', i0)
        self.not_b('SH_D0', 'SH_D1')
        def i_no0():
            self.cp('SH_P6', 'SH_TB8')
            self.b.sub(self.A('SH_TB8'), 1)
            self.b.add(self.A('SH_TB8'), R_BOUNDS)
            self._rec_leer(rec, 'SH_TB8', 'SH_TB7')
        self._si('SH_D1', i_no0)
        # bhi: si i == k-1 -> D1 else Bounds[i]
        self.cp('SH_TB2', 'SH_TB8')
        self.b.sub(self.A('SH_TB8'), 1)
        self.eq('SH_P6', 'SH_TB8', 'SH_D0')
        def ultimo():
            self._rec_leer(rec, R_D1, 'SH_TB9')
        self._si('SH_D0', ultimo)
        self.not_b('SH_D0', 'SH_D1')
        def no_ult():
            self.cp('SH_P6', 'SH_TB8')
            self.b.add(self.A('SH_TB8'), R_BOUNDS)
            self._rec_leer(rec, 'SH_TB8', 'SH_TB9')
        self._si('SH_D1', no_ult)
        # encode pair: R_ENCODE + 2*i -> TB10, TB11
        self.cp('SH_P6', 'SH_TB10')
        self.add('SH_P6', 'SH_TB10')
        self.b.add(self.A('SH_TB10'), R_ENCODE)
        self._rec_leer(rec, 'SH_TB10', 'SH_TB11')  # enc0
        self.cp('SH_TB10', 'SH_TB12')
        self.b.add(self.A('SH_TB12'), 1)
        self._rec_leer(rec, 'SH_TB12', 'SH_TB13')  # enc1
        # x' = enc0 + (x-blo)*(enc1-enc0)/(bhi-blo)
        self.cp('SH_TB13', 'SH_TB14')
        self.sub_u('SH_TB14', 'SH_TB14', 'SH_TB11')  # enc1-enc0
        self.cp('SH_TB6', 'SH_TB15')
        self.sub_u('SH_TB15', 'SH_TB15', 'SH_TB7')  # x-blo
        self.q16_mul('SH_TB15', 'SH_TB14', 'SH_TB15')
        self.cp('SH_TB9', 'SH_TB0')
        self.sub_u('SH_TB0', 'SH_TB0', 'SH_TB7')  # bhi-blo
        self.eq0('SH_TB0', 'SH_D0')
        def den0():
            self.cp('SH_TB11', 'SH_FX')
        def den_ok():
            self.q16_div('SH_TB15', 'SH_TB0', 'SH_TB15')
            self.cp('SH_TB11', 'SH_FX')
            self.add('SH_TB15', 'SH_FX')
        self._rama2('SH_D0', den0, den_ok)
        self.setc('SH_P8', 1)

    def _convertir_rgb(self):
        b = self.b
        # SH_NOUT: 1 gris, 3 RGB, 4 CMYK
        self._eqchar('SH_NOUT', 1, 'SH_D0')
        def gris():
            self._out_leer(0, 'SH_TB0')
            self.q16_byte('SH_TB0', 'SH_R')
            self.cp('SH_R', 'SH_G')
            self.cp('SH_R', 'SH_B')
            self.setc('SH_FOUND', 1)
        def no_gris():
            self._eqchar('SH_NOUT', 3, 'SH_D0')
            def rgb():
                self._out_leer(0, 'SH_TB0')
                self._out_leer(1, 'SH_TB1')
                self._out_leer(2, 'SH_TB2')
                self.q16_byte('SH_TB0', 'SH_R')
                self.q16_byte('SH_TB1', 'SH_G')
                self.q16_byte('SH_TB2', 'SH_B')
                self.setc('SH_FOUND', 1)
            def no_rgb():
                self._eqchar('SH_NOUT', 4, 'SH_D0')
                def cmyk():
                    self._out_leer(0, 'SH_TB0')
                    self._out_leer(1, 'SH_TB1')
                    self._out_leer(2, 'SH_TB2')
                    self._out_leer(3, 'SH_TB3')
                    self.q16_byte('SH_TB0', 'SH_TB4')
                    self.q16_byte('SH_TB1', 'SH_TB5')
                    self.q16_byte('SH_TB2', 'SH_TB6')
                    self.q16_byte('SH_TB3', 'SH_TB7')
                    # R = 255 - min(255, C+K)
                    for inc, kk, out in (('SH_TB4', 'SH_TB7', 'SH_R'),
                                         ('SH_TB5', 'SH_TB7', 'SH_G'),
                                         ('SH_TB6', 'SH_TB7', 'SH_B')):
                        self.cp(inc, 'SH_W4')
                        self.add(kk, 'SH_W4')
                        self.setc('SH_W5', 255)
                        self.lt_u('SH_W5', 'SH_W4', 'SH_D0')
                        def cap():
                            self.cp('SH_W5', 'SH_W4')
                        self._si('SH_D0', cap)
                        self.setc('SH_W6', 255)
                        self.sub_u(out, 'SH_W6', 'SH_W4')
                    self.setc('SH_FOUND', 1)
                self._rama2('SH_D0', cmyk, self._fallo)
            self._rama2('SH_D0', rgb, no_rgb)
        self._rama2('SH_D0', gris, no_gris)

    # -- ganchos por fila/pixel --------------------------------------------
    def emitir_uv_fila(self, y_cell):
        """Al inicio de una fila Y: U=U0+C*Y, V=V0+D*Y; T axial."""
        b = self.b
        self.cp(y_cell, 'SH_TB0')
        self.shl('SH_TB0', 16, 'SH_TB1')
        self.shl('SH_TB1', 16, 'SH_TB2')
        self.shl('SH_TB2', 8, 'SH_TB0')     # Y * 2^40
        self.q40_mul('SH_INV2', 'SH_TB0', 'SH_TB1')
        self.cp('SH_UB', 'SH_U')
        self.add('SH_TB1', 'SH_U')
        self.q40_mul('SH_INV3', 'SH_TB0', 'SH_TB1')
        self.cp('SH_VB', 'SH_V')
        self.add('SH_TB1', 'SH_V')
        # T axial = G0 + G2*Y
        self._eqchar('SH_TYPE', 2, 'SH_D0')
        def axial():
            self.q40_mul('SH_G2', 'SH_TB0', 'SH_TB1')
            self.cp('SH_G0', 'SH_T')
            self.add('SH_TB1', 'SH_T')
        self._si('SH_D0', axial)

    def emitir_uv_pixel(self):
        """Avanza al siguiente pixel de la fila: U+=A, V+=B, T+=dtx."""
        self.add('SH_INV0', 'SH_U')
        self.add('SH_INV1', 'SH_V')
        self._eqchar('SH_TYPE', 2, 'SH_D0')
        self._si('SH_D0', lambda: self.add('SH_G1', 'SH_T'))

    def _calcular_t_radial(self):
        """Resuelve t radial en SH_FX (Q16); SH_FOUND=0 si no hay raiz."""
        b = self.b
        # x=to_q16(U) -> V0 ; y=to_q16(V) -> V1
        self.to_q16_q40('SH_U', 'SH_V0')
        self.to_q16_q40('SH_V', 'SH_V1')
        # qx = x - x0(G0) -> TB0 ; qy = y - y0(G1) -> TB1
        self.sub_u('SH_TB0', 'SH_V0', 'SH_G0')
        self.sub_u('SH_TB1', 'SH_V1', 'SH_G1')
        # B = B0(G10) + Bx(G11)*qx + By(G12)*qy -> TB2
        self.q16_mul('SH_G11', 'SH_TB0', 'SH_TB2')
        self.q16_mul('SH_G12', 'SH_TB1', 'SH_TB3')
        self.add('SH_TB3', 'SH_TB2')
        self.add('SH_G10', 'SH_TB2')
        # C = qx^2 + qy^2 - r0^2(G13) -> TB3
        self.q16_mul('SH_TB0', 'SH_TB0', 'SH_TB3')
        self.q16_mul('SH_TB1', 'SH_TB1', 'SH_TB4')
        self.add('SH_TB4', 'SH_TB3')
        self.sub_u('SH_TB3', 'SH_TB3', 'SH_G13')
        # A = G9
        self.eq0('SH_G9', 'SH_D0')
        def lineal():
            # B==0 -> fallo ; t = -C/B
            self.eq0('SH_TB2', 'SH_D1')
            self._rama2('SH_D1', self._fallo, lambda: self._rad_lineal())
        def cuadratica():
            # D = B^2 - 4*A*C -> TB4
            self.q16_mul('SH_TB2', 'SH_TB2', 'SH_TB4')
            self.q16_mul('SH_G9', 'SH_TB3', 'SH_TB5')
            self.q16_mul('SH_KQ4', 'SH_TB5', 'SH_TB5')
            self.sub_u('SH_TB4', 'SH_TB4', 'SH_TB5')
            self.slt('SH_TB4', 'SH_KQ0', 'SH_D1')  # D < 0
            self._rama2('SH_D1', self._fallo,
                        lambda: self._rad_cuadratica())
        self._rama2('SH_D0', lineal, cuadratica)

    def _rad_lineal(self):
        # t = -C / B
        self.neg('SH_TB3', 'SH_TB4')
        self.q16_div('SH_TB4', 'SH_TB2', 'SH_FX')

    def _rad_cuadratica(self):
        # guardar B (TB2) en P7: q16_sqrt clobbera TB0..TB2
        self.cp('SH_TB2', 'SH_P7')
        # sqrtD = sqrt(TB4) -> TB5
        self.q16_sqrt('SH_TB4', 'SH_TB5')
        # num = -B +- sqrtD
        self.neg('SH_P7', 'SH_TB6')
        self.eq0('SH_G15', 'SH_D0')
        def resta():
            self.sub_u('SH_TB6', 'SH_TB6', 'SH_TB5')
        self._si('SH_D0', resta)
        self.not_b('SH_D0', 'SH_D1')
        def suma():
            self.add('SH_TB5', 'SH_TB6')
        self._si('SH_D1', suma)
        # t = num / (2A) (G14)
        self.q16_div('SH_TB6', 'SH_G14', 'SH_FX')

    def _aplicar_extend(self):
        """Aplica /Extend a SH_FX (t); fallo si fuera y no extendido."""
        self.slt('SH_FX', 'SH_KQ0', 'SH_D0')  # t < 0
        def neg_t():
            self.eq0('SH_EXT0', 'SH_D1')
            self._rama2('SH_D1', self._fallo,
                        lambda: self.clr('SH_FX'))
        self._si('SH_D0', neg_t)
        self.slt('SH_KQ1', 'SH_FX', 'SH_D0')  # 1 < t
        def pos_t():
            self.eq0('SH_EXT1', 'SH_D1')
            self._rama2('SH_D1', self._fallo,
                        lambda: self.setc('SH_FX', 1 << FBITS))
        self._si('SH_D0', pos_t)

    def capturar_clip(self, x0_cell, y0_cell, x1_cell, y1_cell):
        """Guarda el rectangulo de clip actual para descartar pixeles fuera."""
        self.cp(x0_cell, 'SH_CX0')
        self.cp(y0_cell, 'SH_CY0')
        self.cp(x1_cell, 'SH_CX1')
        self.cp(y1_cell, 'SH_CY1')

    def emitir_evaluar_pixel(self, x_cell=None, y_cell=None):
        """Evalua el sombreado en (SH_U,SH_V) si cae en clip/dominio."""
        self.clr('SH_FOUND')
        if x_cell is not None and y_cell is not None:
            self.slt(x_cell, 'SH_CX0', 'SH_D0')
            self.not_b('SH_D0', 'SH_D1')
            self.slt(x_cell, 'SH_CX1', 'SH_D2')
            self.band('SH_D1', 'SH_D2', 'SH_P4')
            self.slt(y_cell, 'SH_CY0', 'SH_D0')
            self.not_b('SH_D0', 'SH_D1')
            self.slt(y_cell, 'SH_CY1', 'SH_D2')
            self.band('SH_D1', 'SH_D2', 'SH_P5')
            self.band('SH_P4', 'SH_P5', 'SH_SEL0')
        else:
            self.setc('SH_SEL0', 1)
        # bounds U/V
        self.slt('SH_U', 'SH_UX0', 'SH_D0')
        self.not_b('SH_D0', 'SH_D1')
        self.slt('SH_U', 'SH_UX1', 'SH_D2')
        self.band('SH_D1', 'SH_D2', 'SH_P4')
        self.slt('SH_V', 'SH_VY0', 'SH_D0')
        self.not_b('SH_D0', 'SH_D1')
        self.slt('SH_V', 'SH_VY1', 'SH_D2')
        self.band('SH_D1', 'SH_D2', 'SH_P5')
        self.band('SH_P4', 'SH_P5', 'SH_P0')
        self.band('SH_P0', 'SH_SEL0', 'SH_P0')
        def dentro():
            # bandera de exito para los pasos encadenados de Type 2/3
            self.setc('SH_FOUND', 1)
            self._eqchar('SH_TYPE', 1, 'SH_D0')
            self._rama2('SH_D0', lambda: self._pixel_tipo1(),
                        lambda: self._pixel_tipo23())
        self._si('SH_P0', dentro)

    def _pixel_tipo1(self):
        # Funcion constante (solo literales/pop): cachea el RGB del primer
        # pixel y evita el VM en los siguientes.
        def cache():
            self.setc('SH_FOUND', 1)
        def calcula():
            self.to_q16_q40('SH_U', 'SH_V0')
            self.to_q16_q40('SH_V', 'SH_V1')
            self.cp('SH_RECMAIN', 'SH_REC')
            self._rec_leer('SH_REC', R_NOUT, 'SH_NOUT')
            self._rec_leer('SH_REC', R_PROG, 'SH_PROG0')
            self._rec_leer('SH_REC', R_PLEN, 'SH_PLEN')
            self._rec_leer('SH_REC', R_HEAP, 'SH_HEAP')
            self.emitir_evaluar(2)
            self._si_vivo(lambda: self._clamp_actual())
            self._si_vivo(lambda: self._convertir_rgb())
            # marcar cache solo si el programa es constante y hay literales
            self.is_true('SH_CONST', 'SH_D0')
            self.eq0('SH_ABORT', 'SH_D1')
            self.band('SH_D0', 'SH_D1', 'SH_D2')
            self.is_true('SH_FOUND', 'SH_D3')
            self.band('SH_D2', 'SH_D3', 'SH_D0')
            self.slt('SH_NLIT', 'SH_NOUT', 'SH_D1')
            self.not_b('SH_D1', 'SH_D1')
            self.band('SH_D0', 'SH_D1', 'SH_D0')
            def marca():
                self.setc('SH_CTE', 1)
            self._si('SH_D0', marca)
        self.eq0('SH_CTE', 'SH_D0')
        self._rama2('SH_D0', calcula, cache)

    def _pixel_tipo23(self):
        b = self.b
        # calcular t geometrico Q16.32 en SH_FX
        self._eqchar('SH_TYPE', 2, 'SH_D0')
        self._rama2('SH_D0', lambda: self.to_q16_q40('SH_T', 'SH_FX'),
                    lambda: self._calcular_t_radial())
        self._si_vivo(lambda: self._pixel_t23_ext())
        self._si_vivo(lambda: self._pixel_t23_eval())

    def _pixel_t23_ext(self):
        self._aplicar_extend()

    def _pixel_t23_eval(self):
        # x_in = DOMQ0 + t*(DOMQ1-DOMQ0)
        self.cp('SH_DOMQ1', 'SH_TB0')
        self.sub_u('SH_TB0', 'SH_TB0', 'SH_DOMQ0')
        self.q16_mul('SH_FX', 'SH_TB0', 'SH_TB0')
        self.add('SH_DOMQ0', 'SH_TB0')
        self.cp('SH_TB0', 'SH_FX')
        self._evaluar_funcion_general()
        self._si_vivo(lambda: self._convertir_rgb())
