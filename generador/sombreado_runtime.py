"""Sombreados (operador `sh` y patrones de sombreado) en tiempo de ejecución.

Lee el diccionario /Shading, lleva la geometría a píxeles y da el color de cada
uno.  Las funciones y los espacios de color son de `funcion_lee`, que se
engancha en `_Gen.fun`; las mallas, de `malla_bf`.
"""

import math
import indice
import inflate

# Celdas propias del subsistema (se reservan en pdfparse.Parser.definir_celdas).
NOMBRES = (
    ['SH_OFF', 'SH_OK', 'SH_LEN', 'SH_SPOS',
     'SH_FLATE', 'SH_TYPE', 'SH_COMP', 'SH_FOUND', 'SH_POS',
     'SH_C', 'SH_OP', 'SH_OPID', 'SH_SP']
    + ['SH_MAT%d' % i for i in range(6)]
    + ['SH_DOM%d' % i for i in range(4)]
    + ['SH_BB%d' % i for i in range(4)] + ['SH_HASBB']
    + ['SH_INV%d' % i for i in range(6)]
    + ['SH_U', 'SH_V', 'SH_U0', 'SH_V0']
    + ['SH_UX0', 'SH_UX1', 'SH_VY0', 'SH_VY1']
    + ['SH_ACT', 'SH_R', 'SH_G', 'SH_B']
    + ['SH_Z%d' % i for i in range(9)]
    + ['SH_W%d' % i for i in range(16)]
    + ['SH_K63', 'SH_KQ1', 'SH_KQ0', 'SH_K255', 'SH_K48', 'SH_K58', 'SH_K6',
       'SH_AT0', 'SH_AT1', 'SH_AT2', 'SH_AT3']
    + ['SH_TB%d' % i for i in range(16)]
    + ['SH_V%d' % i for i in range(8)]
    + ['SH_D%d' % i for i in range(4)] + ['SH_L0', 'SH_L1']
    + ['SH_P%d' % i for i in range(6)] + ['SH_CF%d' % i for i in range(32)]
    + ['SH_S0', 'SH_S1', 'SH_S2', 'SH_S3', 'SH_S4', 'SH_S5', 'SH_S6', 'SH_S7']
    + ['SH_CX0', 'SH_CY0', 'SH_CX1', 'SH_CY1']
    + ['SH_X%d' % i for i in range(8)]
    + ['SH_Y%d' % i for i in range(4)]
    + ['SH_SEL0', 'SH_CTMP', 'SH_ESC', 'SH_ESCM', 'SH_GRANDE']
    # Sombreados generales Type 2/3, funciones 0/2/3, CMYK y patrones Type 2.
    + ['SH_EXT0', 'SH_EXT1', 'SH_NADA', 'SH_MODO']
    + ['SH_COORD%d' % i for i in range(6)]
    + ['SH_G%d' % i for i in range(16)]
    + ['SH_PATMAT%d' % i for i in range(6)]
    + ['SH_FX', 'SH_T', 'SH_UB', 'SH_VB', 'SH_DOMQ0', 'SH_DOMQ1',
       'SH_PATRON', 'SH_P6', 'SH_P7', 'SH_MFUN',
       'SH_FONDO', 'SH_FR', 'SH_FG', 'SH_FB']
    # /ExtGState del patrón: opacidad y modo, y si los trae; y cuánto se ha
    # agrandado el dominio de un tipo 1
    + ['SH_GCA', 'SH_GCAS', 'SH_GBM', 'SH_GBMS', 'SH_ESCT']
)

# Limite superior de la zona libre (relativo a PDF_BASE): donde empiezan las
# copias de los objetos comprimidos (AUX), que no se pueden pisar.
try:
    import pdfparse as _pp
    ZONA_MAX = _pp.PDF_MAX
except Exception:
    ZONA_MAX = 3_730_000

# Tope de lo que se descomprime en esa zona.
HEAP_GLOBAL = max(0, ZONA_MAX - (1 << 16) - 4096)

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


class _Gen:
    """Emisor de operaciones sobre las celdas SH_* del Parser."""

    def __init__(self, pars):
        self.puntos_finos = None        # lee(eje, celda), en 1/10^4 de punto
        self.ctm_fina = (None, None)    # (tiras, lee(i, celda)): CTM con más decimales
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

    # -- productos y divisiones ----------------------------------------
    # `cuenta` la pone el lector: lleva dos celdas a un método de Geometria y
    # trae el resultado (y el resto, si lo hay).
    def umul(self, a, b_, res):
        """res = a * b modulo 2^64"""
        self.cuenta(self.A(a), self.A(b_), self.A(res), None, 'producto')

    def q40_mul(self, a, b_, res):
        """res = (a * b) / 2^40, con a,b,res en coma fija Q20.40 con signo."""
        self.cuenta(self.A(a), self.A(b_), self.A(res), None, 'producto_q', 40)

    def udivmod(self, a, bb, qout, rout):
        """qout = a // bb, rout = a % bb; bb==0 => q=0, r=a."""
        self.cuenta(self.A(a), self.A(bb), self.A(qout), self.A(rout),
                    'division')

    def q40_div(self, a, b_, res):
        """res = a * 2^40 / b en Q20.40 con signo (b==0 -> +-(2^40 - 1))."""
        self.cuenta(self.A(a), self.A(b_), self.A(res), None,
                    'cociente_q', F40, UNO40 - 1)

    def q32_mul(self, a, b_, res):
        """res = (a * b) / 2^32 en Q16.32 con signo (trunca la magnitud)."""
        self.cuenta(self.A(a), self.A(b_), self.A(res), None, 'producto_q', 32)

    def q16_mul(self, a, b_, res):
        """Alias historico de q32_mul (aritmetica Q16.32)."""
        self.q32_mul(a, b_, res)

    def q32_div(self, a, b_, res):
        """res = trunc(a * 2^32 / b) en Q16.32 con signo (b==0 -> 0)."""
        self.cuenta(self.A(a), self.A(b_), self.A(res), None,
                    'cociente_q', FBITS, 0)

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

    # -- acceso al buffer dinamico (base PDF_BASE, indice relativo) -----
    def _buf_leer(self, idx, out):
        import pdfparse as pp
        self.b.clear(self.A('SH_V7'))
        inflate.leer_dinamico(self.b, pp.PDF_BASE, self.A(idx),
                              self.A(out), self.A('SH_V7'))
        self.b.clear(self.A('SH_V7'))

    def _base_buf(self, malla):
        import pdfparse as pp
        if malla:
            from malla_runtime_bf import MALLA_ARENA_BASE
            return MALLA_ARENA_BASE + self.malla_datos
        return pp.PDF_BASE

    def _buf_escribir(self, idx, val, malla=False):
        self.cp(idx, 'SH_V6')
        self.cp(val, 'SH_V5')
        self.b.clear(self.A('SH_V7'))
        inflate.escribir_dinamico(self.b, self._base_buf(malla), self.A('SH_V6'),
                                  self.A('SH_V5'), self.A('SH_V7'))
        self.b.clear(self.A('SH_V7'))
        self.b.clear(self.A('SH_V6'))
        self.b.clear(self.A('SH_V5'))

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
        # (con SH_ESC, entre 64 o entre 16384: ver `coords`)
        self.clr('SH_S0')
        # de punta a punta puede haber el doble, y su cuadrado más el del otro
        # eje ha de caber en 2^23
        for tope, v in ((1024, 1), (1 << 16, 2)):
            self.setc('SH_S2', tope)
            self.lt_u('SH_W0', 'SH_S2', 'SH_S1')
            self._rama2('SH_S1', lambda: None,
                        lambda v=v: self.setc('SH_GRANDE', v))

        def segun(menos):
            self.setc('SH_S2', 1 << (23 + menos))
            self.lt_u('SH_W0', 'SH_S2', 'SH_S1')
            self._rama2('SH_S1', lambda: None, lambda: self.setc(
                'SH_W0', (1 << (23 + menos)) - 1))
            self.shl('SH_W0', 16, 'SH_S1')
            self.shl('SH_S1', 16 - menos, 'SH_S2')
            self.shl('SH_S2', 8, 'SH_S0')
            self.shl('SH_W1', 16 - menos, 'SH_S4')
        self._segun_escala('SH_ESC', segun)
        self.cp('SH_S0', 'SH_V3')
        # fraccion: (W1 << 40) / 10^W2 usando q40_div
        self.clr('SH_S3')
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
        pars.scan_key_dict(dict_pos, clave, 'SH_V0', 'SH_OPID')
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
                ('SH_KQ0', 0), ('SH_K63', 1 << 63), ('SH_KQ1', 1 << FBITS),
                ('SH_K255', 255), ('SH_K48', 48), ('SH_K58', 58),
                ('SH_K6', 6)):
            self.setc(n, v)
        for i in range(9):
            self.clr('SH_Z%d' % i)
        self.clr('SH_ESC')
        self.clr('SH_ESCM')

    def _segun_escala(self, celda, hace):
        """hace(bits) con lo que haya elegido `coords`"""
        def alguna():
            self._eqchar(celda, 1, 'SH_S3')
            self._rama2('SH_S3', lambda: hace(6), lambda: hace(14))
        self.cp(celda, 'SH_S3')
        self._rama2('SH_S3', alguna, lambda: hace(0))

    def _agranda(self, matriz):
        def por(bits):
            for i in range(4 if bits else 0):
                self.shl(matriz + str(i), bits, 'SH_S0')
                self.cp('SH_S0', matriz + str(i))
        self._segun_escala('SH_ESCM', por)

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

    def _clave_q40_array(self, dict_pos, clave, dests, defectos):
        pars = self.pars
        b = self.b
        for d, v in zip(dests, defectos):
            self.setc(d, v)
        pars.scan_key_dict(dict_pos, clave, 'SH_V0', 'SH_OPID')
        def hay():
            pars.saltar_ws('SH_V0')
            pars.resolver_ref_en('SH_V0')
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

    def _decodificar_stream_func(self, dict_pos, dst_cell, out_end,
                                 malla=False):
        """Decodifica el stream de una funcion en dst_cell (Flate o crudo).

        Con `malla` el destino es la zona de datos de la arena de mallas.
        """
        import pdfparse as pp
        pars = self.pars
        b = self.b
        pars.quita_texto(dict_pos)
        pars.scan_key_dict(dict_pos, b'/Filter', 'SH_V0', 'SH_OPID')
        self.clr('SH_FLATE')

        def filtro():
            pars.es_flate_simple(dict_pos, 'SH_FLATE')
            self.eq0('SH_FLATE', 'SH_D0')
            self._si('SH_D0', lambda: self.setc('SH_FLATE', 2))
        self._si('SH_OPID', filtro)
        self._eqchar('SH_FLATE', 2, 'SH_D0')
        self._rama2('SH_D0', lambda: self._decodificar_cadena(
            dict_pos, dst_cell, out_end, malla),
            lambda: self._decodificar_stream_paso(
                dict_pos, dst_cell, out_end, malla))

    def _decodificar_cadena(self, dict_pos, dst_cell, out_end, malla):
        """Otros filtros, varios o con predictor: por la cadena general."""
        import pdfparse as pp
        pars = self.pars
        b = self.b
        pars.scan_key(dict_pos, b'stream', b'endobj', 'SH_SPOS', 'SH_OPID')

        def hay():
            self._saltar_eol_pdf('SH_SPOS')
            pars.leer_longitud_clave(dict_pos, 'SH_LEN', 'SH_OK')
            pars.emitir_pipeline(dict_pos, 'SH_SPOS', 'SH_LEN')
            pars.si_cero('FT_OK', self._fallo)

            def copia():
                self.cp(dst_cell, 'SH_V1')
                pars.poner('FT_CPOS', 0)
                pars.menor('FT_CPOS', 'FT_CLEN', 'SH_TB1')

                def uno():
                    if malla:
                        self._malla_hace_sitio('SH_V1')
                    pars._flat_leer(pp.FILT_SRC, 'FT_CPOS', 'SH_C')
                    self._buf_escribir('SH_V1', 'SH_C', malla)
                    b.add(self.A('SH_V1'), 1)
                    b.add(self.A('FT_CPOS'), 1)
                    pars.menor('FT_CPOS', 'FT_CLEN', 'SH_TB1')
                b.while_(self.A('SH_TB1'), uno)
                self.cp('SH_V1', out_end)
            pars.si('FT_OK', copia)
        self._rama2('SH_OPID', hay, self._fallo)

    def _decodificar_stream_paso(self, dict_pos, dst_cell, out_end, malla):
        import pdfparse as pp
        pars = self.pars
        b = self.b
        tope = self.malla_max_datos if malla else HEAP_GLOBAL - 2048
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
                    if malla:
                        self.lt_u('LEN', 'SH_TB0', 'SH_TB2')
                        self._si('SH_TB2', lambda: self.cp('LEN', 'SH_TB0'))
                    self.setc('SH_TB1', 1)
                    def paso():
                        self.clr('SH_TB1')
                        self.eq0('SH_TB0', 'SH_TB2')
                        self.not_b('SH_TB2', 'SH_TB3')
                        def dentro():
                            if malla:
                                self._malla_hace_sitio('SH_V1')
                            elif self._vacia_func:
                                self.setc('SH_TB4', tope - 1)
                                self.lt_u('SH_V1', 'SH_TB4', 'SH_D1')
                                self.not_b('SH_D1', 'SH_D0')
                                self._si('SH_D0', lambda: self._vacia_func(
                                    self.A('SH_V1')))
                            pars.leer_pdf('SH_V0', 'SH_C')
                            self._buf_escribir('SH_V1', 'SH_C', malla)
                            b.add(self.A('SH_V0'), 1)
                            b.add(self.A('SH_V1'), 1)
                            b.sub(self.A('SH_TB0'), 1)
                            self.setc('SH_TB1', 1)
                        self._si('SH_TB3', dentro)
                    b.while_(self.A('SH_TB1'), paso)
                    self.cp('SH_V1', out_end)
                    self.setc('SH_TB4', tope + (1 if malla else 0))
                    self.lt_u(out_end, 'SH_TB4', 'SH_D0')
                    self._rama2('SH_D0', lambda: None, self._fallo)
                self._rama2('SH_OK', copia, self._fallo)
            def flate():
                # con un fichero que casi llena la zona no queda sitio detrás
                self.setc('SH_TB4', (tope if malla else HEAP_GLOBAL - 4096) - 1)
                self.lt_u(dst_cell, 'SH_TB4', 'SH_D0')
                self._rama2('SH_D0', lambda: self._flate_llama(
                    dst_cell, out_end, malla), self._fallo)
            self._rama2('SH_D0', plano, flate)
        self._rama2('SH_OPID', hay, self._fallo)

    def _flate_llama(self, dst_cell, out_end, malla=False):
        import pdfparse as pp
        pars = self.pars
        # lo que diga /Length no manda: hasta el final del flujo o del fichero
        self.setc('SH_TB4', self.malla_max_datos if malla
                  else HEAP_GLOBAL - 4096)
        pars.descomprime('SH_SPOS', 'LENR', 'malla' if malla else pp.PDF_BASE,
                         dst_cell, 'SH_TB4',
                         vacia=self._malla_vacia if malla
                         else self._vacia_func)
        self.cp('IA_SA', out_end)
        if malla:
            # de un flujo roto o cortado se pinta lo que haya salido
            return
        self.setc('SH_TB5', HEAP_GLOBAL - 2048)
        self.lt_u(out_end, 'SH_TB5', 'SH_D0')
        self._rama2('SH_D0', lambda: None, self._fallo)

    def _zona(self):
        """SH_OFF = zona de trabajo tras el PDF; por ventanas, tras las tres
        (LEN es el tamaño del fichero y puede no caber)."""
        import pdfparse as pp
        self.cp('LEN', 'SH_OFF')
        if self.pars.rango is not None:
            self.pars._si_addr(self.pars.rango, lambda: self.setc(
                'SH_OFF', 3 * pp.PDF_VENTANA))
        self.b.add(self.A('SH_OFF'), 32)

    _vacia_func = None

    # `funcion_lee.Lectura`, que engancha el lector: pon(nombre, celda),
    # saca(nombre, celda), corre(método) y atiende()
    fun = None

    def leer_stream(self, dict_pos, pone):
        """pone(celda) con cada byte del stream del diccionario `dict_pos`.
        SH_V3 = el siguiente; si no cabe todo se va llevando a trozos."""
        self.init_constantes()
        self.setc('SH_FOUND', 1)
        self._zona()
        self.cp('SH_OFF', 'SH_V3')

        def hasta(fin):
            def uno():
                self._buf_leer('SH_V3', 'SH_C')
                pone(self.A('SH_C'))
                self.b.add(self.A('SH_V3'), 1)
                self.lt_u('SH_V3', fin, 'SH_TB1')
            self.lt_u('SH_V3', fin, 'SH_TB1')
            self.b.while_(self.A('SH_TB1'), uno)

        def vacia(celda):
            """Lo de antes de `celda`, fuera; los 32768 últimos, al principio"""
            b = self.b
            self.clr('SH_V4')
            b.copy(celda, self.A('SH_V4'), self.A('SH_Z0'))
            hasta('SH_V4')
            self.setc('SH_TB2', 32768)
            self.sub_u('SH_V4', 'SH_V4', 'SH_TB2')
            self.cp('SH_OFF', 'SH_V3')

            def baja():
                self._buf_leer('SH_V4', 'SH_C')
                self._buf_escribir('SH_V3', 'SH_C')
                b.add(self.A('SH_V4'), 1)
                b.add(self.A('SH_V3'), 1)
                b.sub(self.A('SH_TB2'), 1)
            b.while_(self.A('SH_TB2'), baja)
            b.clear(celda)
            b.copy(self.A('SH_V3'), celda, self.A('SH_Z0'))
        self._vacia_func = vacia
        self._decodificar_stream_func(dict_pos, 'SH_OFF', 'SH_LEN')
        self._vacia_func = None
        self._si_vivo(lambda: hasta('SH_LEN'))

    def _leer_color(self):
        """El espacio y la función del sombreado.  SH_MFUN = lleva función,
        SH_COMP = componentes del espacio, SH_MODO = ver `clase_sombra`."""
        pars, f = self.pars, self.fun
        pars.scan_key_dict('SH_POS', b'/ColorSpace', 'SH_V0', 'SH_OPID')
        f.pon('FNPOS', self.A('SH_V0'))
        pars.scan_key_dict('SH_POS', b'/Function', 'SH_V0', 'SH_MFUN')
        f.pon('FNVAL', self.A('SH_V0'))
        f.corre('pide_sombra')
        f.atiende()
        # los números de /Domain: dos entradas en el tipo 1, una en los demás
        self._eqchar('SH_TYPE', 1, 'SH_D0')
        self.setc('SH_D1', 2)
        self._si('SH_D0', lambda: self.setc('SH_D1', 4))
        f.pon('FNVAL', self.A('SH_D1'))
        f.corre('clase_sombra')
        for n, d in (('FNOK', 'SH_D0'), ('FNNE', 'SH_COMP'),
                     ('FSMO', 'SH_MODO')):
            f.saca(n, self.A(d))
        self.eq0('SH_D0', 'SH_D1')
        self.band('SH_D1', 'SH_MFUN', 'SH_D0')
        self._si('SH_D0', self._fallo)

    def _color_calculado(self, metodo):
        """SH_R, SH_G, SH_B = lo que deje `metodo`; SH_FOUND = se pudo."""
        self.fun.corre(metodo)
        for c in 'RGB':
            self.fun.saca('FK' + c, self.A('SH_' + c))
        self.fun.saca('FNOK', self.A('SH_FOUND'))

    def _entrada(self, i, celda):
        self.fun.pon('FNVAL', self.A(celda))
        self.setc('SH_TB1', i)
        self.fun.pon('FNCLA', self.A('SH_TB1'))
        self.fun.corre('entrada')

    # -- preparacion general de sombreados Type 1/2/3 ----------------------
    def preparar_sh_runtime(self, d_ctm, wpx_addr, hpx_addr, pw_addr, ph_addr):
        """Prepara un sombreado (tipos 1 a 7) para evaluarlo por píxel."""
        pars = self.pars
        self.clr('SH_ACT')
        self.clr('SH_NADA')
        self.clr('SH_PATRON')
        self.clr('SH_FONDO')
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
                self._leer_color()
                self._si_vivo(lambda: self._cuerpo_sh_runtime(
                    d_ctm, wpx_addr, hpx_addr, pw_addr, ph_addr))
            self.setc('SH_P0', 0)
            for t in range(1, 8):
                self._eqchar('SH_TYPE', t, 'SH_D0')
                self._si('SH_D0', lambda: self.setc('SH_P0', 1))
            self._si('SH_P0', valido)
        self._si('RT_OK', localizado)

    def _leer_fondo(self):
        """/Background: SH_FONDO y su color (solo cuenta en un patrón)."""
        self.pars.scan_key_dict('SH_POS', b'/Background', 'SH_V0', 'SH_OPID')

        def hay():
            self.fun.pon('FNPOS', self.A('SH_V0'))
            self.fun.corre('pide_valores')
            self.fun.atiende()
            self._color_calculado('fondo')
            self.cp('SH_FOUND', 'SH_FONDO')
            for c in 'RGB':
                self.cp('SH_' + c, 'SH_F' + c)
        self._si('SH_OPID', hay)

    def tabular_funcion(self, pone):
        """Evalúa la función que hay en SH_V0 de 0 a 1 en 256 pasos.

        `pone(entrada, salida)` recibe las celdas de los dos bytes.  Si la
        función no vale, no llama a nadie.
        """
        self.init_constantes()
        self.fun.pon('FNPOS', self.A('SH_V0'))
        self.fun.corre('pide_funcion')
        self.fun.atiende()
        self.setc('SH_CX0', 256)

        def uno():
            self.b.sub(self.A('SH_CX0'), 1)
            # v / 255 en Q32.32
            self.cp('SH_CX0', 'SH_TB1')
            self.shl('SH_TB1', FBITS, 'SH_TB0')
            self.setc('SH_TB1', 255)
            self.udivmod('SH_TB0', 'SH_TB1', 'SH_FX', 'SH_TB2')
            self._entrada(0, 'SH_FX')
            self._color_calculado('transfiere')
            self._si_vivo(lambda: pone(self.A('SH_CX0'), self.A('SH_R')))
        self.b.while_(self.A('SH_CX0'), uno)

    def preparar_sh_patron_runtime(self, d_ctm, wpx_addr, hpx_addr,
                                   pw_addr, ph_addr):
        """Prepara un PatternType 2 (sombreado) en runtime; SH_ACT=1 si vale."""
        pars = self.pars
        self.clr('SH_ACT')
        self.clr('SH_NADA')
        self.clr('SH_PATRON')
        self.clr('SH_FONDO')
        self.clr('SH_GCAS')
        self.clr('SH_GBMS')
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
                                      (1 << 40, 0, 0, 1 << 40, 0, 0))
                self._estado_del_patron()
                pars.scan_key_dict('SH_POS', b'/Shading', 'SH_V0', 'SH_OPID')
                def hay_sh():
                    pars.resolver_objeto_pdf('SH_V0', 'SH_V1', 'SH_V2',
                                             'SH_OK')
                    def res():
                        pars._rt_sh_contenido_objeto('SH_V1', 'SH_V2',
                                                      'SH_POS')
                        pars._rt_sh_clave_entero('SH_POS', b'/ShadingType',
                                                 'SH_TYPE', 2)
                        self.setc('SH_PATRON', 1)
                        self._leer_color()
                        self._si_vivo(cuerpo)

                    def cuerpo():
                        self._leer_fondo()
                        self.setc('SH_FOUND', 1)
                        self._cuerpo_sh_runtime(d_ctm, wpx_addr, hpx_addr,
                                                pw_addr, ph_addr,
                                                es_patron=True)
                    self._rama2('SH_OK', res, self._fallo)
                self._rama2('SH_OPID', hay_sh, self._fallo)
            self._rama2('SH_D0', es_sombra, self._fallo)
        self._rama2('RT_OK', ok_pat, self._fallo)

    def _estado_del_patron(self):
        """/ca y /BM del /ExtGState del patrón SH_POS"""
        pars = self.pars
        pars.scan_key_dict('SH_POS', b'/ExtGState', 'SH_V0', 'SH_OPID')

        def hay():
            pars.resolver_objeto_pdf('SH_V0', 'SH_V1', 'SH_V2', 'SH_OK')

            def abierto():
                pars._rt_sh_contenido_objeto('SH_V1', 'SH_V2', 'SH_V4')
                pars.scan_key_dict('SH_V4', b'/ca', 'RT_POS', 'SH_GCAS')
                self._si('SH_GCAS', lambda: (
                    pars.resolver_ref_en('RT_POS'),
                    pars.emitir_leer_numero_byte_runtime('RT_POS', 'SH_GCA')))
                pars.scan_key_dict('SH_V4', b'/BM', 'RT_POS', 'SH_GBMS')
                self._si('SH_GBMS', lambda: (
                    pars.resolver_ref_en('RT_POS'),
                    pars.leer_modo_de_mezcla('SH_GBM')))
            self._si('SH_OK', abierto)
        self._si('SH_OPID', hay)

    def _cuerpo_sh_runtime(self, d_ctm, wpx_addr, hpx_addr, pw_addr, ph_addr,
                           es_patron=False):
        def malla():
            self._cuerpo_malla(d_ctm, wpx_addr, hpx_addr, pw_addr, ph_addr,
                               es_patron)
        def geometrico():
            self._cuerpo_sh_geometrico(d_ctm, wpx_addr, hpx_addr,
                                       pw_addr, ph_addr, es_patron)
        self.setc('SH_TB0', 4)
        self.lt_u('SH_TYPE', 'SH_TB0', 'SH_D3')
        self._rama2('SH_D3', geometrico, malla)

    # -- mallas (ShadingType 4 a 7) ----------------------------------------
    # `malla_bf.Malla`, que quien crea el generador engancha aquí:
    #   malla_pon(nombre, celda)  copia un dato de entrada
    #   malla_empieza()           prepara la tabla de píxeles
    #   malla_trozo()             rasteriza lo que hay de flujo: ver malla_bf
    #   malla_datos, malla_pixeles  posiciones en la arena de mallas
    malla_pon = malla_empieza = malla_trozo = None
    malla_datos = malla_pixeles = malla_max_datos = malla_max_fila = 0

    def _cuerpo_malla(self, d_ctm, wpx_addr, hpx_addr, pw_addr, ph_addr,
                      es_patron):
        pars = self.pars
        b = self.b
        Q1 = 1 << 40
        for i in range(6):
            if es_patron:
                self.cp('SH_PATMAT%d' % i, 'SH_MAT%d' % i)
            else:
                self.setc('SH_MAT%d' % i, Q1 if i in (0, 3) else 0)
        pars.scan_key_dict('SH_POS', b'/BBox', 'SH_V0', 'SH_OPID')
        def hay_bb():
            self.setc('SH_HASBB', 1)
            self._clave_q40_array('SH_POS', b'/BBox',
                                  ['SH_BB%d' % i for i in range(4)],
                                  (0, 0, 0, 0))
        self._si('SH_OPID', hay_bb)
        # /Decode: 4 de coordenadas (COORD) y 2 por componente (G)
        dec = ['SH_COORD%d' % i for i in range(4)] + [
            'SH_G%d' % i for i in range(8)]
        for i, d in enumerate(dec):
            self.setc(d, Q1 * (i % 2))
        self.clr('SH_P7')
        pars.scan_key_dict('SH_POS', b'/Decode', 'SH_V0', 'SH_OPID')
        def hay_decode():
            pars.saltar_ws('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')
            self._eqchar('SH_C', 91, 'SH_V4')
            def arr():
                b.add(self.A('SH_V0'), 1)
                for d in dec:
                    pars.saltar_ws('SH_V0')
                    pars.leer_pdf('SH_V0', 'SH_C')
                    self._eqchar('SH_C', 93, 'SH_D0')
                    self.not_b('SH_D0', 'SH_D1')
                    def uno(d=d):
                        self.leer_num_pdf_q40('SH_V0', d)
                        b.add(self.A('SH_P7'), 1)
                    self._si('SH_D1', uno)
            self._si('SH_V4', arr)
        self._rama2('SH_OPID', hay_decode, self._fallo)
        # sin un espacio conocido, tantos componentes como pares le sobran a
        # /Decode; con /Function, uno
        self.eq0('SH_COMP', 'SH_D1')
        for n, nc in ((6, 1), (10, 3), (12, 4)):
            self._eqchar('SH_P7', n, 'SH_D0')
            self.band('SH_D0', 'SH_D1', 'SH_D2')
            self._si('SH_D2', lambda nc=nc: self.setc('SH_COMP', nc))
        self._si('SH_MFUN', lambda: self.setc('SH_MODO', 1))
        self._eqchar('SH_MODO', 3, 'SH_D0')
        self.malla_pon('MLAN', self.A('SH_D0'))
        def por_vertices():
            # la malla lleva ya colores: su /Decode, a las funciones
            self.setc('SH_MODO', 0)
            pars.scan_key_dict('SH_POS', b'/Decode', 'SH_V0', 'SH_OPID')
            self.fun.pon('FNPOS', self.A('SH_V0'))
            self.fun.corre('pide_valores')
            self.fun.atiende()
            self.fun.corre('malla_decode')
        self._si('SH_D0', por_vertices)
        def sigue():
            self.cp('SH_G0', 'SH_DOM0')
            self.cp('SH_G1', 'SH_DOM1')
            self._calcular_transformacion(d_ctm, wpx_addr, hpx_addr,
                                          pw_addr, ph_addr)
            self.clr('SH_ACT')
            self._si_vivo(dibuja)
        def dibuja():
            self._malla_entradas(wpx_addr, hpx_addr)
            self.malla_empieza()
            self.setc('SH_TB6', 0)
            self._decodificar_stream_func('SH_POS', 'SH_TB6', 'SH_LEN',
                                          malla=True)
            self._si_vivo(rasteriza)
        def rasteriza():
            self.malla_pon('MLFIN', self.A('SH_LEN'))
            self.setc('SH_TB6', 1)
            self.malla_pon('MLACAB', self.A('SH_TB6'))
            self.malla_trozo()
            self.setc('SH_ACT', 1)
        self._si_vivo(sigue)

    def _malla_vacia(self, celda):
        """Pinta lo descomprimido; en `celda`, dónde seguir escribiendo"""
        self.malla_pon('MLFIN', celda)
        self.malla_trozo()
        self.b.clear(celda)
        self.setc('SH_TB7', 32768)
        self.b.copy(self.A('SH_TB7'), celda, self.A('SH_Z0'))

    def _malla_hace_sitio(self, pos):
        self.setc('SH_TB7', self.malla_max_datos)
        self.lt_u(pos, 'SH_TB7', 'SH_D1')
        self.not_b('SH_D1', 'SH_D0')
        self._si('SH_D0', lambda: self._malla_vacia(self.A(pos)))

    def _malla_entradas(self, wpx_addr, hpx_addr):
        """Pasa al rasterizador todo menos los datos del flujo."""
        pars = self.pars
        pon = self.malla_pon
        pon('W', wpx_addr)
        pon('H', hpx_addr)
        pon('MLTIPO', self.A('SH_TYPE'))
        for clave, n in ((b'/BitsPerFlag', 'MLBF'),
                         (b'/BitsPerCoordinate', 'MLBC'),
                         (b'/BitsPerComponent', 'MLBK'),
                         (b'/VerticesPerRow', 'MLVPR')):
            pars._rt_sh_clave_entero('SH_POS', clave, 'SH_P6', 8)
            # valores imposibles: no se pinta nada, ni siquiera en liso
            def imposible():
                self._fallo()
                self.setc('SH_NADA', 1)
            self.eq0('SH_P6', 'SH_D0')
            self._si('SH_D0', imposible)
            self.setc('SH_TB0', self.malla_max_fila if n == 'MLVPR' else 32)
            self.lt_u('SH_TB0', 'SH_P6', 'SH_D0')
            self._si('SH_D0', imposible)
            pon(n, self.A('SH_P6'))
        # píxel = P(Dx0, Dy0) + u*(Dx1-Dx0)*(a, b) + v*(Dy1-Dy0)*(c, d)
        F = ['SH_TB%d' % i for i in range(6)]
        self._inv_aff_mean(['SH_INV%d' % i for i in range(6)], F)
        self.sub_u('SH_TB6', 'SH_COORD1', 'SH_COORD0')
        self.sub_u('SH_TB7', 'SH_COORD3', 'SH_COORD2')
        def pasa(nombre, celda):
            self.abs_s(celda)
            pon(nombre + 'S', self.A('SH_W1'))
            self.shr('SH_W0', 16, 'SH_TB9', 'SH_TB10')
            self.shr('SH_TB9', 8, 'SH_TB11', 'SH_TB10')
            pon(nombre + 'M', self.A('SH_TB11'))
        for k, eje in enumerate('XY'):
            self.q40_mul(F[k], 'SH_COORD0', 'SH_TB8')
            self.q40_mul(F[2 + k], 'SH_COORD2', 'SH_TB9')
            self.add('SH_TB9', 'SH_TB8')
            self.add(F[4 + k], 'SH_TB8')
            pasa('MLA' + eje, 'SH_TB8')
            self.q40_mul(F[k], 'SH_TB6', 'SH_TB8')
            pasa('MLU' + eje, 'SH_TB8')
            self.q40_mul(F[2 + k], 'SH_TB7', 'SH_TB8')
            pasa('MLV' + eje, 'SH_TB8')
        # color: 0..65280 por componente, o t en 0..65535 si hay función
        for i in range(8):
            c = 'SH_G%d' % i
            self._smax(c, 'SH_KQ0', 'SH_TB8')
            self.setc('SH_TB10', 1 << 40)
            self._smin('SH_TB8', 'SH_TB10', 'SH_TB9')
            self.shr('SH_TB9', 16, 'SH_TB8', 'SH_TB10')
            self.setc('SH_TB9', 65280)
            self.umul('SH_TB8', 'SH_TB9', 'SH_TB11')
            self.shr('SH_TB11', 16, 'SH_TB9', 'SH_TB10')
            self.shr('SH_TB9', 8, 'SH_TB8', 'SH_TB10')
            pon('MLD%d' % i, self.A('SH_TB8'))
        self.cp('SH_COMP', 'SH_TB8')
        def con_funcion():
            self.setc('SH_TB8', 1)
            self.clr('SH_TB9')
            pon('MLD0', self.A('SH_TB9'))
            self.setc('SH_TB9', 65535)
            pon('MLD1', self.A('SH_TB9'))
        self._eqchar('SH_MODO', 1, 'SH_D0')
        self._si('SH_D0', con_funcion)
        pon('MLNC', self.A('SH_TB8'))
        pon('MLFN', self.A('SH_D0'))

        def bytes_sueltos():
            # la malla los lleva de 0 a 255 y aquí se guarda su /Decode
            for i in range(6):
                self.to_q16_q40('SH_G%d' % i, 'SH_TB8')
                self.fun.pon('FSD%d' % i, self.A('SH_TB8'))
                self.setc('SH_TB9', 65280 * (i % 2))
                pon('MLD%d' % i, self.A('SH_TB9'))
        self._eqchar('SH_MODO', 2, 'SH_D0')
        self._si('SH_D0', bytes_sueltos)

    def _pixel_malla(self, pos_cell):
        """Color del píxel `pos_cell` en la tabla que dejó `malla_trozo`."""
        from malla_runtime_bf import MALLA_ARENA_BASE
        b = self.b
        self.cp(pos_cell, 'SH_V6')
        self.clr('SH_TB0')
        self.clr('SH_V7')
        inflate.leer_dinamico(b, MALLA_ARENA_BASE + self.malla_pixeles,
                              self.A('SH_V6'), self.A('SH_TB0'),
                              self.A('SH_V7'))
        self.clr('SH_V7')
        self.clr('SH_V6')
        self.eq0('SH_TB0', 'SH_D0')
        def color():
            b.sub(self.A('SH_TB0'), 1)
            def directo():
                self.shr('SH_TB0', 8, 'SH_TB1', 'SH_R')
                self.shr('SH_TB1', 8, 'SH_B', 'SH_G')
            def funcion():
                self.shl('SH_TB0', 16, 'SH_FX')
                self.add('SH_TB0', 'SH_FX')
                self._pixel_t23_eval()
            def varios():
                self.fun.pon('FNVAL', self.A('SH_TB0'))
                self._color_calculado('color_malla')
            for m, f in enumerate((directo, funcion, varios)):
                self._eqchar('SH_MODO', m, 'SH_D1')
                self._si('SH_D1', f)
        self._rama2('SH_D0', self._fallo, color)

    def _cuerpo_sh_geometrico(self, d_ctm, wpx_addr, hpx_addr, pw_addr,
                              ph_addr, es_patron=False):
        pars = self.pars
        b = self.b
        Q1 = 1 << 40
        # Domain segun tipo: Type 1 x0 x1 y0 y1; Type 2/3 [d0 d1]
        self._eqchar('SH_TYPE', 1, 'SH_D0')
        def dom_t1():
            self._clave_q40_array('SH_POS', b'/Domain',
                                  ['SH_DOM0', 'SH_DOM1', 'SH_DOM2',
                                   'SH_DOM3'], (0, Q1, 0, Q1))
        def dom_t23():
            self._clave_q40_array('SH_POS', b'/Domain',
                                  ['SH_DOM0', 'SH_DOM1'], (0, Q1))
        self._rama2('SH_D0', dom_t1, dom_t23)
        self.clr('SH_ESCT')
        # Matrix del sombreado
        self._clave_q40_array('SH_POS', b'/Matrix',
                              ['SH_MAT0', 'SH_MAT1', 'SH_MAT2',
                               'SH_MAT3', 'SH_MAT4', 'SH_MAT5'],
                              (Q1, 0, 0, Q1, 0, 0))
        self._eqchar('SH_TYPE', 1, 'SH_D0')

        def dominio_menudo():
            # con una /Matrix enorme, los cuatro primeros se leen divididos y el
            # dominio se multiplica por lo mismo
            cuatro = ['SH_TB%d' % i for i in range(4)]
            self.clr('SH_GRANDE')
            self._clave_q40_array('SH_POS', b'/Matrix', cuatro,
                                  (Q1, 0, 0, Q1))

            def grande():
                self.cp('SH_GRANDE', 'SH_ESC')
                self.cp('SH_GRANDE', 'SH_ESCT')
                self._clave_q40_array('SH_POS', b'/Matrix', cuatro,
                                      (Q1, 0, 0, Q1))
                for i, c in enumerate(cuatro):
                    self.cp(c, 'SH_MAT%d' % i)
                self.clr('SH_ESC')

                def por(bits):
                    for i in range(4 if bits else 0):
                        self.shl('SH_DOM%d' % i, bits, 'SH_S0')
                        self.cp('SH_S0', 'SH_DOM%d' % i)
                self._segun_escala('SH_ESCT', por)
            self._si('SH_GRANDE', grande)
        self._si('SH_D0', dominio_menudo)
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
        def lee_coords():
            self._clave_q40_array('SH_POS', b'/Coords',
                                  ['SH_COORD0', 'SH_COORD1', 'SH_COORD2',
                                   'SH_COORD3', 'SH_COORD4', 'SH_COORD5'],
                                  (0, 0, 0, 0, 0, 0))

        def coords():
            self.clr('SH_GRANDE')
            lee_coords()

            def grandes():
                # el cuadrado de la longitud no cabe: las coordenadas se leen
                # divididas y la matriz se multiplica por lo mismo
                self.cp('SH_GRANDE', 'SH_ESC')
                self.cp('SH_GRANDE', 'SH_ESCM')
                lee_coords()
                if es_patron:
                    self._agranda('SH_MAT')
                    self.clr('SH_ESCM')
            self._si('SH_GRANDE', grandes)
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
        pars.scan_key_dict('SH_POS', b'/BBox', 'SH_V0', 'SH_OPID')
        def hay_bb():
            pars.saltar_ws('SH_V0')
            pars.resolver_ref_en('SH_V0')
            pars.leer_pdf('SH_V0', 'SH_C')
            self._eqchar('SH_C', 91, 'SH_V4')
            def arr():
                b.add(self.A('SH_V0'), 1)
                self.setc('SH_HASBB', 1)
                for d in ('SH_BB0', 'SH_BB1', 'SH_BB2', 'SH_BB3'):
                    self.leer_num_pdf_q40('SH_V0', d)
            self._si('SH_V4', arr)
        self._si('SH_OPID', hay_bb)
        self.clr('SH_ESC')
        # Function
        self._si_vivo(lambda: self._resolver_funcion(d_ctm, wpx_addr,
                                                     hpx_addr, pw_addr, ph_addr))

    def _clave_extend(self, dict_pos):
        pars = self.pars
        b = self.b
        self.clr('SH_EXT0')
        self.clr('SH_EXT1')
        pars.scan_key_dict(dict_pos, b'/Extend', 'SH_V0', 'SH_OPID')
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
        self._rama2('SH_MFUN', lambda: self._calcular_transformacion(
            d_ctm, wpx_addr, hpx_addr, pw_addr, ph_addr), self._fallo)

    # -- geometria axial/radial y transformacion ---------------------------
    def _por_q40(self, src, dst):
        """dst = el entero src en Q40"""
        self.cp(src, 'SH_TB15')
        self.shl('SH_TB15', 16, dst)
        self.shl(dst, 16, 'SH_TB15')
        self.shl('SH_TB15', 8, dst)

    def _puntos_q40(self, eje, enteros, dst):
        """El ancho (0) o el alto (1) de la página en puntos, a Q40.  En puntos
        enteros no vale: en una página pequeña muy ampliada, el trozo que toca
        mide 25,6 y el sombreado se iría corriendo."""
        if self.puntos_finos is None:
            return self._por_q40(enteros, dst)
        self.puntos_finos(eje, self.A('SH_TB15'))
        self.setc('SH_TB14', 10000)
        self.udivmod('SH_TB15', 'SH_TB14', 'SH_TB12', 'SH_TB10')
        self._por_q40('SH_TB10', 'SH_TB11')
        self.udivmod('SH_TB11', 'SH_TB14', 'SH_TB10', 'SH_TB15')
        self._por_q40('SH_TB12', dst)
        self.add('SH_TB10', dst)

    def _calcular_transformacion(self, d_ctm, wpx_addr, hpx_addr,
                                 pw_addr, ph_addr):
        b = self.b
        self.color_nuevo()
        for i in range(6):
            if d_ctm is self.ctm_fina[0]:
                self.ctm_fina[1](i, self.A('SH_TB%d' % i))
            else:
                self._strip_q40(d_ctm[i], 'SH_TB%d' % i)
        self._agranda('SH_TB')
        self._puntos_q40(0, pw_addr, 'SH_TB13')
        self._por_q40(wpx_addr, 'SH_TB14')
        self.q40_div('SH_TB13', 'SH_TB14', 'SH_TB6')  # sx
        self._puntos_q40(1, ph_addr, 'SH_TB13')
        self._por_q40(hpx_addr, 'SH_TB14')
        self.q40_div('SH_TB13', 'SH_TB14', 'SH_TB7')  # sy
        self._puntos_q40(1, ph_addr, 'SH_TB13')
        self.cp('SH_TB6', 'SH_TB8')
        self.clr('SH_TB9')
        self.clr('SH_TB10')
        self.neg('SH_TB7', 'SH_TB11')
        self.clr('SH_TB12')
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
            # principio y fin en el mismo punto: no se pinta en ningún sitio
            self.cp('SH_UX0', 'SH_UX1')
            self.setc('SH_HASBB', 1)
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

    # `Geometria.radial`, que engancha el lector: radial_prepara(centros, extend)
    # y radial(u, v, t, hay)
    radial_prepara = radial = None

    def _geom_radial(self):
        self.radial_prepara([self.A('SH_COORD%d' % i) for i in range(6)],
                            [self.A('SH_EXT0'), self.A('SH_EXT1')])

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
        """t en SH_FX, ya con /Extend; SH_FOUND = 0 donde no se pinta."""
        self.radial(self.A('SH_U'), self.A('SH_V'), self.A('SH_FX'),
                    self.A('SH_FOUND'))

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

    def emitir_evaluar_pixel(self, x_cell=None, y_cell=None, pos_cell=None):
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
            def no_tipo1():
                if pos_cell is None:
                    self._pixel_tipo23()
                    return
                self.setc('SH_TB0', 4)
                self.lt_u('SH_TYPE', 'SH_TB0', 'SH_D0')
                self._rama2('SH_D0', self._pixel_tipo23,
                            lambda: self._pixel_malla(pos_cell))
            self._rama2('SH_D0', lambda: self._pixel_tipo1(x_cell, y_cell),
                        no_tipo1)
        self._si('SH_P0', dentro)
        # donde no llega el sombreado de un patrón se ve su /Background
        self.eq0('SH_FOUND', 'SH_D0')
        self.band('SH_D0', 'SH_FONDO', 'SH_D1')
        self.band('SH_D1', 'SH_SEL0', 'SH_D0')

        def fondo():
            for c in 'RGB':
                self.cp('SH_F' + c, 'SH_' + c)
            self.setc('SH_FOUND', 1)
        self._si('SH_D0', fondo)

    def _pixel_tipo1(self, x_cell=None, y_cell=None):
        for i, c in enumerate(('SH_U', 'SH_V')):
            self.to_q16_q40(c, 'SH_TB0')

            def de_vuelta(bits):
                if bits:
                    self.setc('SH_TB1', 1 << (FBITS - bits))
                    self.q32_mul('SH_TB0', 'SH_TB1', 'SH_TB2')
                    self.cp('SH_TB2', 'SH_TB0')
            self._segun_escala('SH_ESCT', de_vuelta)
            self._entrada(i, 'SH_TB0')
        if x_cell is not None and y_cell is not None:
            # lo que queda de fila, por si se puede calcular de una vez
            self.cp(x_cell, 'SH_TB2')
            self.sub_u('SH_TB1', 'SH_CX1', 'SH_TB2')
            for n, c in (('FQQN', 'SH_TB1'), ('FQPX', x_cell),
                         ('FQPY', y_cell), ('FQU', 'SH_U'), ('FQVV', 'SH_V'),
                         ('FQDU', 'SH_INV0'), ('FQDV', 'SH_INV1')):
                self.fun.pon(n, self.A(c) if isinstance(c, str) else c)
            # las tiras no saben de dominios agrandados
            self.setc('SH_TB1', 0)
            self._si('SH_ESCT', lambda: self.fun.pon('FQQN', self.A('SH_TB1')))
        self._color_calculado('sombra')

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

    # tabla de colores de la geometría; la engancha el lector:
    #   color_nuevo(), color_busca(t, hay, r, g, b), color_guarda(r, g, b)
    color_nuevo = color_busca = color_guarda = None

    def _pixel_t23_eval(self):
        RGB = [self.A('SH_' + c) for c in 'RGB']
        self.color_busca(self.A('SH_FX'), self.A('SH_P6'), *RGB)
        self.eq0('SH_P6', 'SH_D0')

        def evalua():
            self._pixel_t23_funcion()
            self._si_vivo(lambda: self.color_guarda(*RGB))
        self._si('SH_D0', evalua)

    def _pixel_t23_funcion(self):
        # x_in = DOMQ0 + t*(DOMQ1-DOMQ0)
        self.cp('SH_DOMQ1', 'SH_TB0')
        self.sub_u('SH_TB0', 'SH_TB0', 'SH_DOMQ0')
        self.q16_mul('SH_FX', 'SH_TB0', 'SH_TB0')
        self.add('SH_DOMQ0', 'SH_TB0')
        self._entrada(0, 'SH_TB0')
        self._color_calculado('sombra')
