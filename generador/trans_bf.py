"""Aritmetica rapida y composicion de transparencia para el camino BF.

Brainfuck puro de ocho ordenes sobre celdas runtime:
  - `emitir_mul8`: producto de dos bytes por bits (8 iteraciones) usando los
    intrincados O(1) de desplazamiento de `indice.py` en `bf2c`.
  - `emitir_div255`: division redondeada exacta por 255 con el sesgo
    `(x + 128 + ((x + 128) >> 8)) >> 8` (0 <= x <= 65025).
  - `emitir_mul255`: round(a*b/255) componiendo ambos.
  - `emitir_componer_slot`: fuente sobre fondo opaco (el lienzo del lector
    arranca en blanco) con alfa efectivo (ca * SMask) y modos separables
    Normal, Multiply, Screen, Overlay, Darken, Lighten, HardLight,
    Difference y Exclusion.  ColorDodge, ColorBurn, SoftLight y los modos no
    separables se degradan a Normal en este modulo.

Las celdas de trabajo se asignan con `celdas(base)`; ningun helper usa las
celdas 0/1 ni las del llamante salvo las indicadas como datos.
"""

import indice


NOMBRES = [
    # multiplicacion / division
    'aa', 'bb', 'bit', 'qq', 'aa2', 'prod',
    'anc', 'kc', 'fl', 'less', 'ge', 't1', 't2', 't3', 't4',
    'd_t', 'd_t2', 'd_q', 'd_rem',
    # control de ramas (no usado por los helpers aritmeticos)
    'sel', 'sel2', 'sel3', 'sel4',
    # temporales de composicion / mezcla
    'eff', 'inv', 'ch_bg', 'ch_B', 'ch_a', 'ch_b', 'ch_c', 'ch_d',
    'ch_t', 'ch_s', 'tmp1', 'tmp2', 'tmp3', 'tmp4',
    'eq_f', 'eq_t', 'eq_u',
]


def celdas(base):
    return {n: base + i for i, n in enumerate(NOMBRES)}


def num_celdas():
    return len(NOMBRES)


def _cp(b, dst, src, tmp):
    b.clear(dst)
    b.copy(src, dst, tmp)


def _if(b, W, cond, body):
    """if cond != 0: body().  Copia cond->sel antes; el cuerpo puede pisar cond."""
    _cp(b, W['sel'], cond, W['t1'])
    b.if_(W['sel'], body)


def _if_not(b, W, cond, body):
    b.not_(cond, W['sel'], W['t1'])
    b.if_(W['sel'], body)


def _if_else(b, W, cond, tb, eb, save='sel2'):
    """if cond != 0: tb() else: eb(); conserva en `save` el valor original."""
    _cp(b, W[save], cond, W['t1'])
    _if(b, W, cond, tb)
    b.not_(W[save], W['sel3'], W['t1'])
    b.if_(W['sel3'], eb)


def _inv255(b, W, x, out):
    """out = 255 - x (x en 0..255)."""
    b.set(out, 255)
    b.sub_cell(out, x, W['t1'])


def emitir_mul8(b, W, a, bv, out):
    """out = a * bv (ambos 0..255); conserva a y bv; out distinto de ambos."""
    t1 = W['t1']
    assert len({a, bv, out}) == 3
    b.clear(out)
    _cp(b, W['aa'], a, t1)
    _cp(b, W['bb'], bv, t1)

    def loop():
        indice.descomponer_pow2(b, anchor=W['anc'], shift=1, val=W['bb'],
                                q=W['qq'], rem=W['bit'], kcell=W['kc'],
                                flag=W['fl'], less=W['less'], ge=W['ge'],
                                t1=W['t1'], t2=W['t2'], t3=W['t3'],
                                t4=W['t4'])

        def addbit():
            b.copy(W['aa'], out, t1)
        b.if_(W['bit'], addbit)
        indice.desplazar_izq_pow2(b, anchor=W['anc'], shift=1, val=W['aa'],
                                  out=W['aa2'], kcell=W['kc'], t1=W['t1'])
        b.clear(W['aa'])
        b.move(W['aa2'], W['aa'])
        b.clear(W['bb'])
        b.move(W['qq'], W['bb'])

    b.while_(W['bb'], loop)
    b.clear(W['aa'])
    b.clear(W['bb'])


def emitir_div255(b, W, x, out):
    """out = round(x/255) = (x + 128 + ((x + 128) >> 8)) >> 8 (0..65025)."""
    t1 = W['t1']
    _cp(b, W['d_t'], x, t1)
    b.add(W['d_t'], 128)
    indice.descomponer_pow2(b, anchor=W['anc'], shift=8, val=W['d_t'],
                            q=W['d_q'], rem=W['d_rem'], kcell=W['kc'],
                            flag=W['fl'], less=W['less'], ge=W['ge'],
                            t1=W['t1'], t2=W['t2'], t3=W['t3'],
                            t4=W['t4'])
    _cp(b, W['d_t2'], W['d_t'], t1)
    b.copy(W['d_q'], W['d_t2'], t1)
    indice.descomponer_pow2(b, anchor=W['anc'], shift=8, val=W['d_t2'],
                            q=out, rem=W['d_rem'], kcell=W['kc'],
                            flag=W['fl'], less=W['less'], ge=W['ge'],
                            t1=W['t1'], t2=W['t2'], t3=W['t3'],
                            t4=W['t4'])


def emitir_mul255(b, W, a, bv, out):
    """out = round(a*bv/255); conserva a y bv; usa W['prod']."""
    assert out not in (a, bv)
    emitir_mul8(b, W, a, bv, W['prod'])
    emitir_div255(b, W, W['prod'], out)


def _clamp255(b, W, cell):
    """cell = min(cell, 255).  Usa tmp4/eq_t/eq_u/tmp1/t1 y sel4."""
    b.set(W['tmp4'], 255)
    b.lt(W['tmp4'], cell, W['eq_f'], W['eq_t'], W['eq_u'], W['tmp1'],
         scratch=W['t1'])
    _cp(b, W['sel4'], W['eq_f'], W['t1'])

    def satura():
        b.set(cell, 255)
    b.if_(W['sel4'], satura)


def _minmax(b, W, bg, src, out, es_max):
    b.lt(bg, src, W['eq_f'], W['eq_t'], W['eq_u'], W['tmp1'],
         scratch=W['t1'])
    _cp(b, W['sel2'], W['eq_f'], W['t1'])

    def si_menor():
        _cp(b, out, src if es_max else bg, W['t1'])

    def si_no():
        _cp(b, out, bg if es_max else src, W['t1'])

    _cp(b, W['sel4'], W['sel2'], W['t1'])
    b.if_(W['sel4'], si_menor)
    b.not_(W['sel2'], W['sel4'], W['t1'])
    b.if_(W['sel4'], si_no)


def _bz_overlay(b, W, bg, src, out):
    """B para Overlay (umbral en el fondo)."""
    b.set(W['ch_d'], 128)
    b.lt(bg, W['ch_d'], W['eq_f'], W['eq_t'], W['eq_u'],
         W['tmp1'], scratch=W['t1'])
    _cp(b, W['sel2'], W['eq_f'], W['t1'])
    _cp(b, W['sel4'], W['sel2'], W['t1'])

    def oscuro():
        emitir_mul255(b, W, bg, src, W['ch_B'])
        b.clear(out)
        b.copy(W['ch_B'], out, W['t1'])
        b.copy(W['ch_B'], out, W['t1'])
        _clamp255(b, W, out)

    def claro():
        _inv255(b, W, bg, W['ch_a'])
        _inv255(b, W, src, W['ch_b'])
        emitir_mul255(b, W, W['ch_a'], W['ch_b'], W['ch_B'])
        b.clear(W['ch_c'])
        b.copy(W['ch_B'], W['ch_c'], W['t1'])
        b.copy(W['ch_B'], W['ch_c'], W['t1'])
        b.set(W['tmp4'], 255)
        b.lt(W['ch_c'], W['tmp4'], W['eq_f'], W['eq_t'], W['eq_u'],
             W['tmp1'], scratch=W['t1'])  # eq_f = ch_c < 255
        _cp(b, W['sel4'], W['eq_f'], W['t1'])
        b.set(out, 255)

        def resta():
            b.sub_cell(out, W['ch_c'], W['t1'])

        def sat0():
            b.clear(out)

        b.if_(W['sel4'], resta)  # sel4 = ch_c<255
        b.not_(W['eq_f'], W['sel4'], W['t1'])
        b.if_(W['sel4'], sat0)

    b.if_(W['sel4'], oscuro)
    b.not_(W['sel2'], W['sel4'], W['t1'])
    b.if_(W['sel4'], claro)


def _bz_hardlight(b, W, bg, src, out):
    """B para HardLight (umbral en la fuente)."""
    b.set(W['ch_d'], 128)
    b.lt(src, W['ch_d'], W['eq_f'], W['eq_t'], W['eq_u'],
         W['tmp1'], scratch=W['t1'])
    _cp(b, W['sel2'], W['eq_f'], W['t1'])
    _cp(b, W['sel4'], W['sel2'], W['t1'])

    def oscuro():
        emitir_mul255(b, W, bg, src, W['ch_B'])
        b.clear(out)
        b.copy(W['ch_B'], out, W['t1'])
        b.copy(W['ch_B'], out, W['t1'])
        _clamp255(b, W, out)

    def claro():
        _inv255(b, W, bg, W['ch_a'])
        _inv255(b, W, src, W['ch_b'])
        emitir_mul255(b, W, W['ch_a'], W['ch_b'], W['ch_B'])
        b.clear(W['ch_c'])
        b.copy(W['ch_B'], W['ch_c'], W['t1'])
        b.copy(W['ch_B'], W['ch_c'], W['t1'])
        b.set(W['tmp4'], 255)
        b.lt(W['ch_c'], W['tmp4'], W['eq_f'], W['eq_t'], W['eq_u'],
             W['tmp1'], scratch=W['t1'])
        _cp(b, W['sel4'], W['eq_f'], W['t1'])
        b.set(out, 255)

        def resta():
            b.sub_cell(out, W['ch_c'], W['t1'])

        def sat0():
            b.clear(out)

        b.if_(W['sel4'], resta)
        b.not_(W['eq_f'], W['sel4'], W['t1'])
        b.if_(W['sel4'], sat0)

    b.if_(W['sel4'], oscuro)
    b.not_(W['sel2'], W['sel4'], W['t1'])
    b.if_(W['sel4'], claro)


def _mezcla_B(b, W, modo_cell, bg, src, out):
    """out = B(Cb, Cs) para los modos separables implementados."""
    t1 = W['t1']
    _cp(b, out, src, t1)  # Normal / no implementado

    def rama_mul():
        emitir_mul255(b, W, bg, src, W['ch_B'])
        _cp(b, out, W['ch_B'], t1)

    def rama_screen():
        _inv255(b, W, bg, W['ch_a'])
        _inv255(b, W, src, W['ch_b'])
        emitir_mul255(b, W, W['ch_a'], W['ch_b'], W['ch_B'])
        _inv255(b, W, W['ch_B'], out)

    def rama_darken():
        _minmax(b, W, bg, src, out, False)

    def rama_lighten():
        _minmax(b, W, bg, src, out, True)

    def rama_difference():
        b.lt(bg, src, W['eq_f'], W['eq_t'], W['eq_u'], W['tmp1'],
             scratch=t1)
        _cp(b, W['sel2'], W['eq_f'], t1)
        _cp(b, W['sel4'], W['sel2'], t1)

        def si_bg_menor():
            _cp(b, out, src, t1)
            b.sub_cell(out, bg, t1)

        def si_bg_mayor():
            _cp(b, out, bg, t1)
            b.sub_cell(out, src, t1)

        b.if_(W['sel4'], si_bg_menor)
        b.not_(W['sel2'], W['sel4'], t1)
        b.if_(W['sel4'], si_bg_mayor)

    def rama_exclusion():
        emitir_mul255(b, W, bg, src, W['ch_B'])
        b.clear(out)
        b.copy(bg, out, t1)
        b.copy(src, out, t1)
        b.clear(W['ch_c'])
        b.copy(W['ch_B'], W['ch_c'], t1)
        b.copy(W['ch_B'], W['ch_c'], t1)
        b.lt(out, W['ch_c'], W['eq_f'], W['eq_t'], W['eq_u'], W['tmp1'],
             scratch=t1)
        _cp(b, W['sel2'], W['eq_f'], t1)
        _cp(b, W['sel4'], W['sel2'], t1)

        def no_neg():
            b.sub_cell(out, W['ch_c'], t1)

        def cero():
            b.clear(out)

        b.if_(W['sel4'], cero)
        b.not_(W['sel2'], W['sel4'], t1)
        b.if_(W['sel4'], no_neg)

    ramas = [
        (1, rama_mul), (2, rama_screen), (3, lambda: _bz_overlay(b, W, bg, src, out)),
        (4, rama_darken), (5, rama_lighten),
        (8, lambda: _bz_hardlight(b, W, bg, src, out)),
        (10, rama_difference), (11, rama_exclusion),
    ]
    for ident, fn in ramas:
        b.eq_char(modo_cell, ident, W['eq_f'], W['eq_t'], W['eq_u'])
        _cp(b, W['sel4'], W['eq_f'], t1)
        b.if_(W['sel4'], fn)


def emitir_componer_slot(b, W, bg, src, alfa, blend, smask_flag, smask_val):
    """Compone `src` sobre el fondo opaco `bg` (3 celdas) in situ."""
    t1 = W['t1']
    _cp(b, W['eff'], alfa, t1)

    def con_smask():
        emitir_mul255(b, W, alfa, smask_val, W['eff'])
    _if(b, W, smask_flag, con_smask)

    def cuerpo_eff():
        _cp(b, W['inv'], W['eff'], t1)
        b.set(W['tmp4'], 255)
        b.sub_cell(W['tmp4'], W['inv'], t1)
        _cp(b, W['inv'], W['tmp4'], t1)

        def es_normal():
            b.set(W['tmp4'], 255)
            b.lt(W['eff'], W['tmp4'], W['eq_f'], W['eq_t'], W['eq_u'],
                 W['tmp1'], scratch=t1)
            _cp(b, W['sel2'], W['eq_f'], t1)
            _cp(b, W['sel3'], W['sel2'], t1)

            def parcial():
                for k in range(3):
                    emitir_mul255(b, W, src[k], W['eff'], W['ch_a'])
                    emitir_mul255(b, W, bg[k], W['inv'], W['ch_b'])
                    b.clear(W['ch_c'])
                    b.copy(W['ch_a'], W['ch_c'], t1)
                    b.copy(W['ch_b'], W['ch_c'], t1)
                    _clamp255(b, W, W['ch_c'])
                    _cp(b, bg[k], W['ch_c'], t1)

            def opaco():
                for k in range(3):
                    _cp(b, bg[k], src[k], t1)

            b.if_(W['sel2'], parcial)
            b.not_(W['sel3'], W['sel4'], t1)
            b.if_(W['sel4'], opaco)

        def es_multiply():
            b.set(W['tmp4'], 255)
            b.lt(W['eff'], W['tmp4'], W['eq_f'], W['eq_t'], W['eq_u'],
                 W['tmp1'], scratch=t1)
            _cp(b, W['sel2'], W['eq_f'], t1)
            _cp(b, W['sel3'], W['sel2'], t1)

            def parcial():
                for k in range(3):
                    _cp(b, W['ch_bg'], bg[k], t1)
                    emitir_mul255(b, W, W['ch_bg'], src[k], W['ch_B'])
                    emitir_mul255(b, W, W['eff'], W['ch_B'], W['ch_a'])
                    emitir_mul255(b, W, W['ch_bg'], W['inv'], W['ch_b'])
                    b.clear(W['ch_c'])
                    b.copy(W['ch_a'], W['ch_c'], t1)
                    b.copy(W['ch_b'], W['ch_c'], t1)
                    _clamp255(b, W, W['ch_c'])
                    _cp(b, bg[k], W['ch_c'], t1)

            def opaco():
                for k in range(3):
                    emitir_mul255(b, W, bg[k], src[k], W['ch_t'])
                    _cp(b, bg[k], W['ch_t'], t1)

            b.if_(W['sel2'], parcial)
            b.not_(W['sel3'], W['sel4'], t1)
            b.if_(W['sel4'], opaco)

        def generico():
            for k in range(3):
                _cp(b, W['ch_bg'], bg[k], t1)
                _mezcla_B(b, W, blend, W['ch_bg'], src[k], W['ch_t'])
                emitir_mul255(b, W, W['eff'], W['ch_t'], W['ch_a'])
                emitir_mul255(b, W, W['ch_bg'], W['inv'], W['ch_b'])
                b.clear(W['ch_c'])
                b.copy(W['ch_a'], W['ch_c'], t1)
                b.copy(W['ch_b'], W['ch_c'], t1)
                _clamp255(b, W, W['ch_c'])
                _cp(b, bg[k], W['ch_c'], t1)

        # despacho por blend id (cada cuerpo puede pisar sel*: recomprobar)
        b.set(W['tmp4'], 0)
        b.lt(W['tmp4'], blend, W['eq_f'], W['eq_t'], W['eq_u'], W['tmp1'],
             scratch=t1)  # eq_f = blend != 0
        b.not_(W['eq_f'], W['sel4'], t1)

        def si_normal():
            es_normal()
        b.if_(W['sel4'], si_normal)

        b.eq_char(blend, 1, W['eq_f'], W['eq_t'], W['eq_u'])
        _cp(b, W['sel4'], W['eq_f'], t1)

        def si_mul():
            es_multiply()
        b.if_(W['sel4'], si_mul)

        b.set(W['tmp4'], 1)
        b.lt(W['tmp4'], blend, W['eq_f'], W['eq_t'], W['eq_u'], W['tmp1'],
             scratch=t1)  # eq_f = (blend > 1)
        _cp(b, W['sel4'], W['eq_f'], t1)

        def resto():
            generico()
        b.if_(W['sel4'], resto)

    # if eff != 0: cuerpo_eff
    _if(b, W, W['eff'], cuerpo_eff)
