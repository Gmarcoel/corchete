"""Composicion RGBA premultiplicada generica para la transparencia BF.

Emisores de bajo nivel sobre celdas runtime 0..255 que completan el modelo de
`color_alfa` con:
  - seleccion de los 16 modos de mezcla PDF/W3C en tiempo de ejecucion
    (`emitir_mezcla_B_triple`), reutilizando las formulas enteras de
    `color_alfa._sep_runtime_celda` y `color_alfa._nonsep_celdas`;
  - composicion source-over general con backdrop de alfa variable, factor de
    alfa de grupo/SMask y modo dinamico (`emitir_componer_premul`), con la
    formula PDF:
        Cs = C's / as                         (color recto de la fuente)
        Cb = C'b / ab                         (color recto del backdrop)
        C'o = (1 - as) C'b + (1 - ab) as Cs + as ab B(Cb, Cs)
        a'o = (1 - as) ab + as
    donde las mayusculas con prima son premultiplicadas y `as` ya incluye el
    factor de alfa del grupo o de la SMask;
  - atajos para fuente recta (`emitir_componer_recto`) y para componer un
    buffer de grupo premultiplicado sobre el backdrop (`emitir_componer_grupo_celdas`).

Solo Brainfuck estandar: usa `color_alfa`/`indice` y los emisores de
`_sep_runtime_celda`/`_nonsep_celdas`; no depende del lector ni de celdas
globales (todo el trabajo vive en `Marco.reserva`).
"""

import color_alfa as ca


MODOS = ca.BLENDS_TODOS


def _mul255(b, M, a, c, out):
    ca._mul255(b, M, a, c, out)


def emitir_mezcla_B_triple(b, M, modo, cb, cs, out):
    """B(Cb,Cs) para un triple RGB en celdas 0..255 y `modo` id 0..15.

    `modo` es una celda runtime (0 Normal .. 11 Exclusion, 12 Hue,
    13 Saturation, 14 Color, 15 Luminosity).  `cb`, `cs`, `out` son listas de
    tres celdas; `out` no debe coincidir con `cb` ni `cs` (se escribe al
    final de cada rama).
    """
    assert len(cb) == len(cs) == len(out) == 3
    with M.reserva(b, 3) as w:
        fl, t0, t1 = w
        for ident, nombre in enumerate(MODOS):
            b.eq_char(modo, ident, fl, t0, t1)

            def rama(nombre=nombre):
                if nombre in ca.BLENDS_SEPARABLES:
                    for k in range(3):
                        ca._sep_runtime_celda(b, M, nombre, cb[k], cs[k],
                                              out[k])
                else:
                    ca._nonsep_celdas(b, M, nombre, cb[0], cb[1], cb[2],
                                      cs[0], cs[1], cs[2],
                                      out[0], out[1], out[2])
            b.if_(fl, rama)


def _mezclar_premul(b, M, dest, src_pre, sa, factor, modo, w):
    """Nucleo: compone fuente premultiplicada `src_pre`(3), alfa `sa` y
    `factor` sobre `dest`(4) in situ.  `w` son >= 48 celdas de trabajo."""
    (sr, sg, sb, f, nsa) = w[0:5]
    (nsr, nsg, nsb) = w[5:8]
    (dr, dg, db, da) = w[8:12]
    (invs, invb, coef) = w[12:15]
    tmp = w[15]
    # escalar la fuente por el factor (alfa de grupo, SMask, ...)
    f_src = w[16]
    _mul255(b, M, sa, factor, nsa)
    def hay_fuente():
        for src, dst in ((src_pre[0], nsr), (src_pre[1], nsg),
                         (src_pre[2], nsb)):
            _mul255(b, M, src, factor, dst)
        # leer backdrop y preparar constantes
        for i, dcell in enumerate((dr, dg, db, da)):
            b.clear(dcell)
            b.copy(dest[i], dcell, tmp)
        _poner = ca._poner
        _poner(b, invs, 0)
        b.add(invs, 255)
        b.sub_cell(invs, nsa, tmp)
        _poner(b, invb, 0)
        b.add(invb, 255)
        b.sub_cell(invb, da, tmp)
        _mul255(b, M, nsa, da, coef)
        # colores rectos Cb y Cs (0 si el alfa correspondiente es cero)
        cb = [w[17], w[18], w[19]]
        cs = [w[20], w[21], w[22]]
        prod = w[23]; fl = w[24]; t0 = w[25]; t1 = w[26]
        # Cb = dest_pre * 255 / da  (0 si da==0)
        b.clear(fl)
        b.lt(da, M.c('K_1'), fl, t0, t1, tmp)
        nofl = w[27]
        ca._no1(b, M, fl, nofl, tmp)
        def cb_cero():
            for c in cb:
                b.clear(c)
        def cb_pos():
            for k, dcell in enumerate((dr, dg, db)):
                ca._mul_llano(b, M, dcell, M.c('K_255'), prod)
                ca._div_redondeado_var(b, M, prod, da, cb[k])
        b.if_(fl, cb_cero)
        b.if_(nofl, cb_pos)
        # Cs = src_pre * 255 / sa (0 si sa==0)
        b.clear(fl)
        b.lt(sa, M.c('K_1'), fl, t0, t1, tmp)
        b.clear(nofl)
        ca._no1(b, M, fl, nofl, tmp)
        def cs_cero():
            for c in cs:
                b.clear(c)
        def cs_pos():
            for k, scell in enumerate(src_pre):
                ca._mul_llano(b, M, scell, M.c('K_255'), prod)
                ca._div_redondeado_var(b, M, prod, sa, cs[k])
        b.if_(fl, cs_cero)
        b.if_(nofl, cs_pos)
        B = [w[28], w[29], w[30]]
        emitir_mezcla_B_triple(b, M, modo, cb, cs, B)
        out = w[31]; t2 = w[32]; t3 = w[33]
        for k, (srcp, dcell, Bk) in enumerate(((nsr, dr, B[0]),
                                                (nsg, dg, B[1]),
                                                (nsb, db, B[2]))):
            _mul255(b, M, dcell, invs, out)
            _mul255(b, M, srcp, invb, t2)
            _mul255(b, M, coef, Bk, t3)
            b.clear(dest[k])
            b.copy(out, dest[k], tmp)
            b.copy(t2, dest[k], tmp)
            b.copy(t3, dest[k], tmp)
            # saturar a 255
            b.clear(fl)
            b.lt(dest[k], M.c('K_256'), fl, t0, t1, tmp)
            nofl2 = w[34]
            ca._no1(b, M, fl, nofl2, tmp)
            if True:
                def sat(k=k, nofl2=nofl2):
                    ca._poner(b, dest[k], 255)
                b.if_(nofl2, sat)
        # alfa de salida: da*(1-nsa) + nsa
        _mul255(b, M, da, invs, out)
        b.clear(dest[3])
        b.copy(out, dest[3], tmp)
        b.copy(nsa, dest[3], tmp)
    b.if_(nsa, hay_fuente)


def emitir_componer_premul(b, M, dest, src_pre, sa, factor, modo):
    """Compone fuente premultiplicada (3 celdas) sobre `dest` RGBA (4 celdas).

    `dest` se actualiza in situ con alfa variable; `sa` es el alfa de la
    fuente (0..255) y `factor` multiplica la fuente (alfa de grupo o SMask:
    255 = sin escala).  `modo` es id 0..15 runtime.
    """
    with M.reserva(b, 48) as w:
        _mezclar_premul(b, M, dest, src_pre, sa, factor, modo, w)


def emitir_componer_recto(b, M, dest, src, alfa, factor, modo):
    """Como emitir_componer_premul pero con color recto `src` (3 celdas) y
    alfa `alfa` (celda).  Premultiplica la fuente con mul255 antes de componer.
    """
    with M.reserva(b, 54) as w:
        # primeras celdas para premultiplicar; el nucleo usa w[0..34]
        prem = [w[48], w[49], w[50]]
        for k in range(3):
            _mul255(b, M, src[k], alfa, prem[k])
        _mezclar_premul(b, M, dest, prem, alfa, factor, modo, w)
