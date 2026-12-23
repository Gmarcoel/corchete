"""Conversion CIE L*a*b* (D50) -> sRGB en coma fija Q12 para Brainfuck.

`emitir_lab_a_rgb` recibe L*, a*, b* con signo y magnitud (magnitudes Q8.8:
L*=60 -> 15360) y el blanco /WhitePoint en Q8.8 sin signo (p.ej. 0.96422 ->
247), y deja R,G,B 0..255 en tres celdas.  La conversion usa el blanco PCS
D50 estandar de PDF Lab (0.96422, 1.0, 0.82521): para L*=60,a=b=0 da el gris
neutro (145,145,145).
Los desplazamientos usan los intrincados O(1) de `indice.py` en bf2c; la
companding sRGB se aproxima con 1.157*sqrt(v) - 0.157*v (error < ~4/255).
"""

import indice

NOMBRES = [
    'anc', 'kc', 'fl', 'less', 'ge', 't1', 't2', 't3', 't4',
    'sh_q', 'sh_l', 'rem', 'z', 'n1', 'lt_t', 'lt_u', 'lt_w',
    'eq_t', 'eq_u', 'eq_f', 'sc_tmp', 'ifz', 'sflag', 'save',
    'zt', 'nt', 'save2', 'tmp', 'const', 'flag', 'prod',
    'cnt_mul', 'cnt_sqrt', 'm_a', 'm_b',
    'L12', 'a12s', 'a12m', 'b12s', 'b12m',
    'fy12', 'fx12m', 'fz12m',
    'X12', 'Y12', 'Z12',
    'acc_s', 'acc_m', 'term_s', 'term_m', 'os', 'om', 'as', 'am', 'bs', 'bm',
    'root', 'bit', 'cand', 'vlin', 'comb', 'byte', 'N_sq',
]


def celdas(base):
    return {n: base + i for i, n in enumerate(NOMBRES)}


def num_celdas():
    return len(NOMBRES)


def _cp(b, W, dst, src):
    b.clear(dst)
    b.copy(src, dst, W['z'])


def _lt(b, W, a, bv, out):
    b.lt(a, bv, out, W['lt_t'], W['lt_u'], W['lt_w'], scratch=W['z'])


def _not(b, W, a, out):
    b.clear(W['nt'])
    b.not_(a, out, W['nt'], W['z'])


def _eqc(b, W, c, k, out):
    b.clear(W['eq_t'])
    b.eq_char(c, k, out, W['eq_t'], W['eq_u'])


def _is_zero(b, W, cond, out):
    b.clear(W['zt'])
    b.is_zero(cond, out, W['zt'], W['z'])


def _is_nonzero(b, W, cond, out):
    b.clear(W['zt'])
    b.is_nonzero(cond, out, W['zt'], W['z'])


def _if_zero(b, W, cond, body):
    b.clear(W['zt'])
    b.if_zero(cond, body, W['zt'])


def _and(b, W, a, bv, out):
    b.clear(W['zt'])
    b.and_(a, bv, out, W['zt'])


def _sub_cell(b, W, dst, src):
    b.sub_cell(dst, src, W['sc_tmp'], scratch=W['z'])


def _shift_r(b, W, val, out, shift):
    indice.descomponer_pow2(b, anchor=W['anc'], shift=shift, val=val,
                            q=W['sh_q'], rem=W['rem'], kcell=W['kc'],
                            flag=W['fl'], less=W['less'], ge=W['ge'],
                            t1=W['t1'], t2=W['t2'], t3=W['t3'],
                            t4=W['t4'])
    _cp(b, W, out, W['sh_q'])


def _shift_l(b, W, val, out, shift):
    indice.desplazar_izq_pow2(b, anchor=W['anc'], shift=shift, val=val,
                              out=W['sh_l'], kcell=W['kc'], t1=W['t1'])
    _cp(b, W, out, W['sh_l'])


def _sub_sat(b, W, a, bv, out):
    _lt(b, W, a, bv, W['sflag'])
    _cp(b, W, W['tmp'], W['sflag'])
    b.clear(out)

    def resta():
        _cp(b, W, out, a)
        _sub_cell(b, W, out, bv)

    _if_zero(b, W, W['tmp'], resta)


def _mul_u(b, W, a, bv, out):
    _lt(b, W, a, bv, W['sflag'])
    _cp(b, W, W['tmp'], W['sflag'])
    _cp(b, W, W['m_a'], a)
    _cp(b, W, W['m_b'], bv)

    def intercambia():
        _cp(b, W, W['m_a'], bv)
        _cp(b, W, W['m_b'], a)

    b.if_(W['tmp'], intercambia)
    b.clear(out)
    _cp(b, W, W['cnt_mul'], W['m_b'])

    def paso():
        b.copy(W['m_a'], out, W['z'])
        b.sub(W['cnt_mul'], 1)

    b.while_(W['cnt_mul'], paso)


def _mul_shift(b, W, a, bv, out, shift):
    _mul_u(b, W, a, bv, W['prod'])
    _shift_r(b, W, W['prod'], out, shift)


def _div_const(b, W, num, den, out):
    b.clear(out)
    _cp(b, W, W['rem'], num)
    b.set(W['const'], den)
    b.set(W['flag'], 1)

    def paso():
        b.clear(W['flag'])
        _lt(b, W, W['rem'], W['const'], W['less'])
        _not(b, W, W['less'], W['ge'])

        def resta():
            b.sub(W['rem'], den)
            b.add(out, 1)
            b.set(W['flag'], 1)

        b.if_(W['ge'], resta)

    b.while_(W['flag'], paso)


def _div_var(b, W, num, den, out):
    b.clear(out)
    _cp(b, W, W['rem'], num)
    b.set(W['flag'], 1)
    _is_zero(b, W, den, W['t1'])

    def cero():
        b.clear(W['flag'])

    b.if_(W['t1'], cero)

    def paso():
        b.clear(W['flag'])
        _lt(b, W, W['rem'], den, W['less'])
        _not(b, W, W['less'], W['ge'])

        def resta():
            _sub_cell(b, W, W['rem'], den)
            b.add(out, 1)
            b.set(W['flag'], 1)

        b.if_(W['ge'], resta)

    b.while_(W['flag'], paso)


def _add_s(b, W, s1, m1, s2, m2, os, om):
    b.clear(os)
    b.clear(om)
    _is_zero(b, W, m1, W['t1'])

    def c2():
        _cp(b, W, om, m2)
        _cp(b, W, os, s2)

    b.if_(W['t1'], c2)
    _is_zero(b, W, m2, W['t1'])

    def c1():
        _cp(b, W, om, m1)
        _cp(b, W, os, s1)

    b.if_(W['t1'], c1)
    _is_nonzero(b, W, m1, W['t1'])
    _is_nonzero(b, W, m2, W['t3'])
    _and(b, W, W['t1'], W['t3'], W['flag'])

    def ambos():
        b.clear(W['t1'])
        b.copy(s1, W['t1'], W['z'])
        b.copy(s2, W['t1'], W['z'])
        _eqc(b, W, W['t1'], 1, W['eq_f'])
        _cp(b, W, W['save'], W['eq_f'])

        def distintos():
            _lt(b, W, m1, m2, W['less'])
            _cp(b, W, W['save2'], W['less'])

            def m1_menor():
                b.clear(om)
                b.copy(m2, om, W['z'])
                _sub_cell(b, W, om, m1)
                _cp(b, W, os, s2)

            def m1_mayor():
                b.clear(om)
                b.copy(m1, om, W['z'])
                _sub_cell(b, W, om, m2)
                _cp(b, W, os, s1)

            b.if_(W['less'], m1_menor)
            _not(b, W, W['save2'], W['t4'])
            b.if_(W['t4'], m1_mayor)

        def iguales():
            b.clear(om)
            b.copy(m1, om, W['z'])
            b.copy(m2, om, W['z'])
            _cp(b, W, os, s1)

        b.if_(W['eq_f'], distintos)
        _not(b, W, W['save'], W['t4'])
        b.if_(W['t4'], iguales)

    b.if_(W['flag'], ambos)
    _is_zero(b, W, om, W['t1'])

    def zero():
        b.clear(os)

    b.if_(W['t1'], zero)


def _clamp_pos_s(b, W, s, m, maxv):
    _is_nonzero(b, W, s, W['t1'])

    def neg():
        b.clear(m)

    b.if_(W['t1'], neg)
    b.set(W['const'], maxv)
    _lt(b, W, W['const'], m, W['less'])

    def cap():
        b.clear(m)
        b.set(m, maxv)

    b.if_(W['less'], cap)


def emitir_lab_a_rgb(b, W, Ls, Lm, a_s, a_m, b_s, b_m,
                     Xn, Yn, Zn, outR, outG, outB):
    """Emite la conversion Lab -> RGB; celdas de trabajo en W."""
    # L Q8.8 -> Q12 (x16), clamp 0..100 y signo
    _shift_l(b, W, Lm, W['L12'], 4)
    b.set(W['const'], 100 * 256)
    _lt(b, W, W['const'], Lm, W['less'])

    def capL():
        b.clear(W['L12'])
        b.set(W['L12'], 100 * 4096)

    b.if_(W['less'], capL)
    _is_nonzero(b, W, Ls, W['t1'])

    def negL():
        b.clear(W['L12'])

    b.if_(W['t1'], negL)
    _shift_l(b, W, a_m, W['a12m'], 4)
    _cp(b, W, W['a12s'], a_s)
    _shift_l(b, W, b_m, W['b12m'], 4)
    _cp(b, W, W['b12s'], b_s)

    # fy = (L12 + 65536) // 116
    b.clear(W['tmp'])
    b.copy(W['L12'], W['tmp'], W['z'])
    b.set(W['const'], 65536)
    b.copy(W['const'], W['tmp'], W['z'])
    _div_const(b, W, W['tmp'], 116, W['fy12'])

    # fx = fy + a/500 ; fz = fy - b/200
    _div_const(b, W, W['a12m'], 500, W['am'])
    _div_const(b, W, W['b12m'], 200, W['bm'])
    b.clear(W['t1'])
    b.copy(W['fy12'], W['t1'], W['z'])
    _is_zero(b, W, W['a12s'], W['t2'])
    _cp(b, W, W['save'], W['t2'])

    def fx_pos():
        b.clear(W['fx12m'])
        b.copy(W['t1'], W['fx12m'], W['z'])
        b.copy(W['am'], W['fx12m'], W['z'])

    def fx_neg():
        _sub_sat(b, W, W['t1'], W['am'], W['fx12m'])

    b.if_(W['t2'], fx_pos)
    _not(b, W, W['save'], W['t3'])
    b.if_(W['t3'], fx_neg)
    b.clear(W['t2'])
    b.copy(W['fy12'], W['t2'], W['z'])
    _is_zero(b, W, W['b12s'], W['t3'])
    _cp(b, W, W['save'], W['t3'])

    def fz_pos_b():
        _sub_sat(b, W, W['t2'], W['bm'], W['fz12m'])

    def fz_neg_b():
        b.clear(W['fz12m'])
        b.copy(W['t2'], W['fz12m'], W['z'])
        b.copy(W['bm'], W['fz12m'], W['z'])

    b.if_(W['t3'], fz_pos_b)
    _not(b, W, W['save'], W['t4'])
    b.if_(W['t4'], fz_neg_b)

    def f_inv(tcell, outcell):
        b.set(W['const'], 847)
        _lt(b, W, tcell, W['const'], W['less'])
        _cp(b, W, W['save'], W['less'])

        def lineal():
            b.set(W['const'], 565)
            _sub_sat(b, W, tcell, W['const'], W['t1'])
            b.set(W['const'], 526)
            _mul_u(b, W, W['t1'], W['const'], W['t2'])
            _shift_r(b, W, W['t2'], outcell, 12)

        def cubico():
            _mul_shift(b, W, tcell, tcell, W['t2'], 12)
            _mul_shift(b, W, W['t2'], tcell, outcell, 12)

        b.if_(W['less'], lineal)
        _not(b, W, W['save'], W['t4'])
        b.if_(W['t4'], cubico)

    f_inv(W['fx12m'], W['fx12m'])
    f_inv(W['fy12'], W['fy12'])
    f_inv(W['fz12m'], W['fz12m'])

    # X,Y,Z con el blanco PCS D50 fijo (Q8.8: 247, 256, 211)
    b.set(W['const'], 247)
    _shift_l(b, W, W['const'], W['t1'], 4)
    _mul_shift(b, W, W['t1'], W['fx12m'], W['X12'], 12)
    b.set(W['const'], 256)
    _shift_l(b, W, W['const'], W['t1'], 4)
    _mul_shift(b, W, W['t1'], W['fy12'], W['Y12'], 12)
    b.set(W['const'], 211)
    _shift_l(b, W, W['const'], W['t1'], 4)
    _mul_shift(b, W, W['t1'], W['fz12m'], W['Z12'], 12)
    emitir_xyz_a_rgb(b, W, W['X12'], W['Y12'], W['Z12'], outR, outG, outB)


def _lineal_rgb(b, W, terminos, out):
    b.clear(W['acc_s'])
    b.clear(W['acc_m'])
    for signo, coef, xcell in terminos:
        b.set(W['t1'], coef)
        _mul_shift(b, W, xcell, W['t1'], W['term_m'], 12)
        if signo:
            b.set(W['term_s'], 1)
        else:
            b.clear(W['term_s'])
        _add_s(b, W, W['acc_s'], W['acc_m'], W['term_s'],
               W['term_m'], W['os'], W['om'])
        _cp(b, W, W['acc_s'], W['os'])
        _cp(b, W, W['acc_m'], W['om'])
    _clamp_pos_s(b, W, W['acc_s'], W['acc_m'], 4096)
    _cp(b, W, out, W['acc_m'])


def _compandir(b, W, vcell, outcell):
    _shift_l(b, W, vcell, W['prod'], 12)
    _cp(b, W, W['N_sq'], W['prod'])
    b.clear(W['root'])
    b.set(W['bit'], 2048)
    b.set(W['cnt_sqrt'], 12)

    def paso_sqrt():
        b.clear(W['cand'])
        b.copy(W['root'], W['cand'], W['z'])
        b.copy(W['bit'], W['cand'], W['z'])
        _mul_u(b, W, W['cand'], W['cand'], W['prod'])
        _lt(b, W, W['N_sq'], W['prod'], W['less'])

        def cabe():
            _cp(b, W, W['root'], W['cand'])

        _if_zero(b, W, W['less'], cabe)
        _shift_r(b, W, W['bit'], W['t1'], 1)
        _cp(b, W, W['bit'], W['t1'])
        b.sub(W['cnt_sqrt'], 1)

    b.while_(W['cnt_sqrt'], paso_sqrt)
    b.set(W['const'], 4739)
    _mul_u(b, W, W['root'], W['const'], W['t1'])
    b.set(W['const'], 643)
    _mul_u(b, W, vcell, W['const'], W['t2'])
    _sub_sat(b, W, W['t1'], W['t2'], W['tmp'])
    _shift_r(b, W, W['tmp'], W['comb'], 12)
    b.set(W['const'], 255)
    _mul_u(b, W, W['comb'], W['const'], W['prod'])
    b.add(W['prod'], 1024)
    b.add(W['prod'], 1024)
    _shift_r(b, W, W['prod'], W['byte'], 12)
    _lt(b, W, W['const'], W['byte'], W['less'])

    def cap():
        b.clear(W['byte'])
        b.set(W['byte'], 255)

    b.if_(W['less'], cap)
    _cp(b, W, outcell, W['byte'])


def emitir_xyz_a_rgb(b, W, X12, Y12, Z12, outR, outG, outB):
    """Convierte XYZ D50 en Q12 a sRGB 0..255 (usa celdas de trabajo W)."""
    _lineal_rgb(b, W, [(0, 12836, X12), (1, 6623, Y12),
                       (1, 2010, Z12)], W['vlin'])
    _compandir(b, W, W['vlin'], outR)
    _lineal_rgb(b, W, [(1, 4009, X12), (0, 7848, Y12),
                       (0, 137, Z12)], W['vlin'])
    _compandir(b, W, W['vlin'], outG)
    _lineal_rgb(b, W, [(0, 295, X12), (1, 938, Y12),
                       (0, 5755, Z12)], W['vlin'])
    _compandir(b, W, W['vlin'], outB)


def emitir_lineal_a_rgb(b, W, v12, outR, outG, outB):
    """Convierte un componente lineal 0..1 en Q12 a sRGB gris 0..255."""
    _cp(b, W, W['vlin'], v12)
    _compandir(b, W, W['vlin'], outR)
    _cp(b, W, W['vlin'], v12)
    _compandir(b, W, W['vlin'], outG)
    _cp(b, W, W['vlin'], v12)
    _compandir(b, W, W['vlin'], outB)


def emitir_canal_lineal_a_rgb(b, W, v12, out):
    """Convierte un canal lineal 0..1 en Q12 a un byte sRGB 0..255."""
    _cp(b, W, W['vlin'], v12)
    _compandir(b, W, W['vlin'], out)

