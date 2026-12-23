"""Puente runtime BF entre anot_runtime (tablas ACT/TXT) y anot_widgets_bf.

No precomputa nada en Python sobre el PDF.  Emite Brainfuck puro que, para la
anotacion actual que dejo `anot_runtime.emitir_siguiente` en las tablas
lineales ACT/TXT, construye el registro de 512 celdas que consume
`anot_widgets_bf.emitir_widgets_bf` en la arena:

  - escalares: subtipo, /FT, bits de /Ff (extraidos de su tira decimal con 24
    divisiones por 2), /F, marca de casilla, colores (/MK /BG, /MK /BC, /C,
    /IC) pasados de 1/1000 a 0..255, ancho de borde de 1/100 pt a pixeles,
    alineacion /Q, /MaxLen y longitudes;
  - /Rect en pixeles de dispositivo recortado a la pagina (D_SCALEX /
    D_SCALEY, redondeo central y eje Y de pantalla), igual que el render /AP;
  - buffers de texto T/TU/Contents/V(/DV)/DA(/DA global de AcroForm)/MK CA/Opt
    copiados byte a byte desde TXT con el acceso indexado de anot_runtime.

Las conversiones decimales reutilizan las tiras estaticas y el area de
trabajo de AnotAPBF (D_WORK, 72 celdas), de modo que no se anaden celdas
estaticas nuevas al layout compacto; los escalares del puente viven en el
estado del parser con prefijo `ANOT_BR_` (en esta copia consolidada se
alojan en la region lineal libre 82 000..82 048, `ANOT_BR_BASE`, para que
el estado de arena del parser quepa en `ESTADO_CELDAS = 1196`).
"""

from __future__ import annotations

import anot_runtime as ar
import anot_widgets_bf as aw
import digitos
import texto

ANOT_BR_BASE = 82_000      # celdas lineales 82 000..82 095 (96)
ANOT_BR_CELDAS = 96
assert ANOT_BR_BASE > 69_792 and ANOT_BR_BASE + ANOT_BR_CELDAS < 92_000


class PuenteWidgetsBF:
    """Emisor BF de ACT/TXT -> registro unico de anot_widgets_bf."""

    def __init__(self, b, pars, an, ap, lay, geom):
        self.b = b
        self.pars = pars
        self.an = an
        self.ap = ap
        self.lay = lay
        self.geom = dict(geom)
        self.base = int(lay.base_regs)
        self.work = int(self.geom.get('d_work', ap.work))
        # Tiras decimales de AnotAPBF (estaticas, sin celdas nuevas).
        self.s0 = ap.tmpx
        self.s1 = ap.tmpy
        self.s2 = ap.aux[0]
        self.s3 = ap.aux[1]
        self.c = {}
        nombres = (
            'idx', 'val', 'dtmp', 'ctmp', 't0', 't1', 't2', 't3',
            'ltt', 'ltu', 'lttmp', 'ltscr', 'flag', 'ifc',
            'nott', 'notscr', 'sg', 'n', 'c0', 'c1', 'c2', 'c3',
            'r', 'g', 'bl', 'ff', 'ff12', 'ff13', 'ff14', 'ff15', 'ff16',
            'ff17', 'ff18', 'ff19', 'ff20', 'ff21', 'ff22', 'ff23', 'ff24',
            'c1000', 'c2k', 'c64',
            'cont', 'tmpc', 'len', 'coff', 'andt', 'ort', 'boolt',
            'izt', 'izs', 'x0', 'x1', 'y0', 'y1',
            'npts', 'pi', 'px', 'py', 'ca', 'bm', 'rot', 'pxi',
        )
        # Region lineal libre 82 000..82 048 (entre la cadena de filtros
        # 20 000..69 792 y la cache de paginas 92 000..92 096): fuera del
        # estado de arena del parser, que queda por debajo de 1196 celdas.
        for i, nombre in enumerate(nombres):
            self.c[nombre] = ANOT_BR_BASE + i
        self.AN = an.c

    # -- primitivas -----------------------------------------------------
    def _cp(self, src, dst):
        b = self.b
        c = self.c
        b.clear(dst)
        b.clear(c['ctmp'])
        b.copy(src, dst, c['ctmp'])

    def _set_const(self, dst, valor):
        b = self.b
        b.clear(dst)
        if valor:
            if valor <= 2000:
                b.add(dst, valor)
            else:
                b.set(dst, valor)

    def _poner_idx(self, offset):
        b = self.b
        c = self.c
        b.clear(c['idx'])
        if offset:
            b.add(c['idx'], offset)
        texto.escribir_celda(b, self.base, c['idx'], c['val'], c['dtmp'])

    def _poner(self, offset, src):
        self._cp(src, self.c['val'])
        self._poner_idx(offset)

    def _poner_const(self, offset, valor):
        self._set_const(self.c['val'], valor)
        self._poner_idx(offset)

    def _if(self, cell, body):
        b = self.b
        c = self.c
        b.clear(c['ifc'])
        b.clear(c['ctmp'])
        b.copy(cell, c['ifc'], c['ctmp'])
        b.if_(c['ifc'], body)

    def _if_zero(self, cell, body):
        self._not(cell, self.c['flag'])
        self._if(self.c['flag'], body)

    def _not(self, a, out):
        b = self.b
        c = self.c
        b.clear(c['nott'])
        b.clear(c['notscr'])
        b.not_(a, out, c['nott'], c['notscr'])

    def _lt(self, a, bb, out):
        b = self.b
        c = self.c
        for n in ('ltt', 'ltu', 'lttmp', 'ltscr'):
            b.clear(c[n])
        b.lt(a, bb, out, c['ltt'], c['ltu'], c['lttmp'], scratch=c['ltscr'])

    def _and(self, a, bb, out):
        b = self.b
        c = self.c
        b.clear(c['boolt'])
        b.and_(a, bb, c['andt'], c['boolt'])
        self._cp(c['andt'], out)

    def _or(self, a, bb, out):
        b = self.b
        c = self.c
        b.clear(c['boolt'])
        b.or_(a, bb, c['ort'], c['boolt'])
        self._cp(c['ort'], out)

    def _is_zero(self, cond, out):
        b = self.b
        c = self.c
        b.clear(c['izt'])
        b.clear(c['izs'])
        b.is_zero(cond, out, c['izt'], c['izs'])

    def _is_nonzero(self, cond, out):
        b = self.b
        c = self.c
        b.clear(c['izt'])
        b.clear(c['izs'])
        b.is_nonzero(cond, out, c['izt'], c['izs'])

    def _eq_imm(self, a, k, out):
        b = self.b
        c = self.c
        b.clear(c['t0'])
        b.clear(c['t1'])
        b.clear(out)
        b.eq_char(a, k, out, c['t0'], c['t1'])

    def _leer(self, campo, dest):
        self.an.leer_campo(campo, 'BVAL')
        self._cp(self.AN['BVAL'], dest)

    def _min_const(self, src, cap, out):
        c = self.c
        self._cp(src, out)
        self._set_const(c['t2'], cap)
        self._lt(c['t2'], out, c['flag'])
        self._if(c['flag'], lambda: self._cp(c['t2'], out))

    # -- conversion de escalas -----------------------------------------
    def _clamp1000(self, src, dst):
        c = self.c
        self._set_const(c['c1000'], 1000)
        self._cp(src, dst)
        self._lt(c['c1000'], dst, c['flag'])
        self._if(c['flag'], lambda: self._cp(c['c1000'], dst))

    def _comp_a_byte(self, src, out):
        """Componente 0..1000 -> byte 0..255 redondeado al medio."""
        b = self.b
        c = self.c
        self._clamp1000(src, c['t0'])
        digitos.de_entero(b, c['t0'], self.s0, self.work, d=12, f=4)
        digitos.multiplicar_entero(b, self.s0, 255, self.s1,
                                   self.work, d=12)
        digitos.desplazar_decimal(b, self.s1, -3, self.s2,
                                  self.work, d=12)
        digitos.a_entero(b, self.s2, c['sg'], out, self.work,
                         d=12, f=4, modo='medio')
        b.clear(c['sg'])

    def _cmyk_a_byte(self, ci, kk, out):
        b = self.b
        c = self.c
        # (1 - c) * (1 - k) * 255 con c,k en 1/1000
        self._clamp1000(ci, c['t0'])
        self._set_const(c['t1'], 1000)
        b.clear(c['tmpc'])
        b.sub_cell(c['t1'], c['t0'], c['tmpc'])
        self._clamp1000(kk, c['t0'])
        self._set_const(c['t2'], 1000)
        b.clear(c['tmpc'])
        b.sub_cell(c['t2'], c['t0'], c['tmpc'])
        digitos.de_entero(b, c['t1'], self.s0, self.work, d=12, f=4)
        digitos.de_entero(b, c['t2'], self.s1, self.work, d=12, f=4)
        digitos.multiplicar(b, self.s0, self.s1, self.s2, self.work,
                            d=12, f=4)
        digitos.desplazar_decimal(b, self.s2, -3, self.s0,
                                  self.work, d=12)
        digitos.multiplicar_entero(b, self.s0, 255, self.s1,
                                   self.work, d=12)
        digitos.desplazar_decimal(b, self.s1, -3, self.s2,
                                  self.work, d=12)
        digitos.a_entero(b, self.s2, c['sg'], out, self.work,
                         d=12, f=4, modo='medio')
        b.clear(c['sg'])

    def _coord_px(self, mag, signo, escala, maxcell, out):
        """Magnitud 1/100 pt + signo -> pixel central recortado a maxcell."""
        b = self.b
        c = self.c
        digitos.de_entero(b, mag, self.s0, self.work, d=12, f=4)
        digitos.desplazar_decimal(b, self.s0, -2, self.s1,
                                  self.work, d=12)
        digitos.multiplicar(b, self.s1, escala, self.s2, self.work,
                            d=12, f=4)
        digitos.a_pixel(b, self.s2, c['sg'], out, self.work, d=12, f=4)
        # negativo (signo del campo o del producto) -> 0, como en /AP
        self._is_zero(signo, c['t0'])
        self._is_zero(c['sg'], c['t1'])
        self._and(c['t0'], c['t1'], c['flag'])
        self._if_zero(c['flag'], lambda: b.clear(out))
        b.clear(c['sg'])
        self._lt(maxcell, out, c['flag'])
        self._if(c['flag'], lambda: self._cp(maxcell, out))

    # -- bits de /Ff ----------------------------------------------------
    def _bits_ff(self):
        """Extrae los bits 0-based 12..24 de /Ff a c['ff12'..'ff24']."""
        b = self.b
        c = self.c
        digitos.de_entero(b, c['ff'], self.s0, self.work, d=12, f=4)
        actual, siguiente = self.s0, self.s1
        quiere = {i: ('ff%d' % i) for i in range(12, 25)}
        for i in range(25):
            b.clear(c['sg'])
            digitos.dividir_entero(b, actual, 2, siguiente, self.work,
                                   resto=self.s2, d=12)
            if i in quiere:
                digitos.a_entero(b, self.s2, c['sg'], c[quiere[i]],
                                 self.work, d=12, f=4, modo='trunc')
                b.clear(c['sg'])
            actual, siguiente = siguiente, actual

    # -- colores --------------------------------------------------------
    def _color(self, campo_n, campos, hay_off, r_off, g_off, b_off):
        b = self.b
        c = self.c
        for i, campo in enumerate(campos):
            self._leer(campo, c['c%d' % i])
        self._leer(campo_n, c['n'])
        # Por defecto: ausente (0) -> hay=0 y RGB=0
        self._poner_const(hay_off, 0)
        self._poner_const(r_off, 0)
        self._poner_const(g_off, 0)
        self._poner_const(b_off, 0)
        # n == 1: gris
        self._eq_imm(c['n'], 1, c['flag'])

        def gris():
            self._poner_const(hay_off, 1)
            self._comp_a_byte(c['c0'], c['r'])
            self._poner(r_off, c['r'])
            self._poner(g_off, c['r'])
            self._poner(b_off, c['r'])
        self._if(c['flag'], gris)
        # n == 3: RGB
        self._eq_imm(c['n'], 3, c['flag'])

        def rgb():
            self._poner_const(hay_off, 1)
            for i, off in enumerate((r_off, g_off, b_off)):
                self._comp_a_byte(c['c%d' % i], c['r'])
                self._poner(off, c['r'])
        self._if(c['flag'], rgb)
        # n == 4: CMYK
        self._eq_imm(c['n'], 4, c['flag'])

        def cmyk():
            self._poner_const(hay_off, 1)
            for i, off in enumerate((r_off, g_off, b_off)):
                self._cmyk_a_byte(c['c%d' % i], c['c3'], c['r'])
                self._poner(off, c['r'])
        self._if(c['flag'], cmyk)

    # -- copia de buffers ----------------------------------------------
    def _copiar_buf(self, txt_off, dst_off, len_cell):
        b = self.b
        c = self.c
        AN = self.AN
        b.clear(AN['TMP8'])
        self._cp(len_cell, c['cont'])
        b.clear(c['idx'])
        if dst_off:
            b.add(c['idx'], dst_off)

        def paso():
            self.an.leer_texto_byte(txt_off, 'TMP8', 'TMP9')
            b.clear(c['val'])
            b.clear(c['ctmp'])
            b.copy(AN['TMP9'], c['val'], c['ctmp'])
            texto.escribir_celda(b, self.base, c['idx'], c['val'], c['dtmp'])
            b.add(AN['TMP8'], 1)
            b.add(c['idx'], 1)
            b.sub(c['cont'], 1)

        b.while_(c['cont'], paso)

    def _preparar_len(self, campo_len, cap, out):
        self._leer(campo_len, out)
        self._set_const(self.c['t2'], cap)
        self._lt(self.c['t2'], out, self.c['flag'])
        self._if(self.c['flag'], lambda: self._cp(self.c['t2'], out))

    def _lerlen_alt(self, campo_a, campo_b, cap, out, off_cell):
        """len = A (si >0, off=0) o B (si A==0, off=1), acotada a cap."""
        c = self.c
        self._set_const(off_cell, 0)
        self._leer(campo_a, c['t0'])
        self._leer(campo_b, c['t1'])
        self._cp(c['t0'], out)
        self._if_zero(c['t0'], lambda: self._cp(c['t1'], out))
        self._if_zero(c['t0'], lambda: self._set_const(off_cell, 1))
        self._set_const(c['t2'], cap)
        self._lt(c['t2'], out, c['flag'])
        self._if(c['flag'], lambda: self._cp(c['t2'], out))

    def _lerlen_da(self, out, off_cell):
        c = self.c
        self._set_const(off_cell, 0)
        self._leer(ar.A_DA_LEN, c['t0'])
        self._cp(self.pars.c['AN_AF_DA_LEN'], c['t1'])
        self._cp(c['t0'], out)

        def usa_global():
            self._cp(c['t1'], out)
            self._set_const(off_cell, 1)
        self._if_zero(c['t0'], usa_global)
        self._set_const(c['t2'], 40)
        self._lt(c['t2'], out, c['flag'])
        self._if(c['flag'], lambda: self._cp(c['t2'], out))

    def _copiar_buf_sel(self, off_a, off_b, dst_off, off_cell, len_cell):
        c = self.c
        self._eq_imm(off_cell, 0, c['flag'])

        def rama_a():
            self._copiar_buf(off_a, dst_off, len_cell)

        def rama_b():
            self._copiar_buf(off_b, dst_off, len_cell)

        self._if(c['flag'], rama_a)
        self._not(c['flag'], c['t0'])
        self._if(c['t0'], rama_b)

    # -- emision principal ---------------------------------------------
    def emitir_cargar_registro(self):
        """Emite BF: limpia el registro y lo rellena desde ACT/TXT actual."""
        b = self.b
        c = self.c
        # limpiar las 512 celdas del registro
        self._set_const(c['idx'], 0)
        self._set_const(c['val'], 0)
        self._set_const(c['cont'], aw.TAM_REGISTRO)

        def limpia():
            texto.escribir_celda(b, self.base, c['idx'], c['val'], c['dtmp'])
            b.add(c['idx'], 1)
            b.sub(c['cont'], 1)

        b.while_(c['cont'], limpia)
        # /F -> F_FLAGS
        self._leer(ar.A_F, c['t0'])
        self._poner(aw.AW_F_FLAGS, c['t0'])
        # subtipo: mapa a codigos de anot_widgets_bf (por defecto OTRA=8)
        self._leer(ar.A_SUBTIPO, c['t0'])
        self._set_const(c['t1'], aw.SUBTIPO_OTRA)
        for cod_ar, cod_aw in (
                (ar.SUB_WIDGET, aw.SUBTIPO_WIDGET),
                (ar.SUB_FREETEXT, aw.SUBTIPO_FREETEXT),
                (ar.SUB_TEXT, aw.SUBTIPO_TEXT),
                (ar.SUB_LINK, aw.SUBTIPO_LINK),
                (ar.SUB_LINE, aw.SUBTIPO_LINE),
                (ar.SUB_SQUARE, aw.SUBTIPO_SQUARE),
                (ar.SUB_CIRCLE, aw.SUBTIPO_CIRCLE),
                (ar.SUB_STAMP, aw.SUBTIPO_STAMP),
                (ar.SUB_POLYGON, aw.SUBTIPO_POLYGON),
                (ar.SUB_POLYLINE, aw.SUBTIPO_POLYLINE),
                (ar.SUB_HIGHLIGHT, aw.SUBTIPO_HIGHLIGHT),
                (ar.SUB_UNDERLINE, aw.SUBTIPO_UNDERLINE),
                (ar.SUB_SQUIGGLY, aw.SUBTIPO_SQUIGGLY),
                (ar.SUB_STRIKEOUT, aw.SUBTIPO_STRIKEOUT),
                (ar.SUB_INK, aw.SUBTIPO_INK),
                (ar.SUB_CARET, aw.SUBTIPO_CARET)):
            self._eq_imm(c['t0'], cod_ar, c['flag'])
            self._if(c['flag'],
                     lambda ca=cod_aw: self._set_const(c['t1'], ca))
        self._poner(aw.AW_SUBTIPO, c['t1'])
        # /FT: parser 1 Tx,2 Btn,3 Ch,4 Sig -> widget 1 Btn,2 Tx,3 Ch,4 Sig
        self._leer(ar.A_FT, c['t0'])
        self._cp(c['t0'], c['t1'])
        self._eq_imm(c['t0'], ar.FT_TX, c['flag'])
        self._if(c['flag'], lambda: self._set_const(c['t1'], aw.FT_TX))
        self._eq_imm(c['t0'], ar.FT_BTN, c['flag'])
        self._if(c['flag'], lambda: self._set_const(c['t1'], aw.FT_BTN))
        self._set_const(c['t2'], 4)
        self._lt(c['t2'], c['t1'], c['flag'])
        self._if(c['flag'], lambda: self._set_const(c['t1'], aw.FT_NINGUNO))
        self._poner(aw.AW_FT, c['t1'])
        # /Ff y sus bits
        self._leer(ar.A_FF, c['ff'])
        self._bits_ff()
        self._poner(aw.AW_TX_MULTILINEA, c['ff12'])
        self._poner(aw.AW_TX_PASSWORD, c['ff13'])
        self._poner(aw.AW_BTN_NOTOOGLE, c['ff14'])
        self._poner(aw.AW_BTN_PUSHBUTTON, c['ff16'])
        self._not(c['ff16'], c['t0'])
        self._and(c['ff15'], c['t0'], c['flag'])
        self._poner(aw.AW_BTN_RADIO, c['flag'])
        self._poner(aw.AW_CH_COMBO, c['ff17'])
        self._poner(aw.AW_CH_EDIT, c['ff18'])
        self._poner(aw.AW_CH_SORT, c['ff19'])
        self._poner(aw.AW_TX_FILESELECT, c['ff20'])
        self._poner(aw.AW_CH_MULTISEL, c['ff21'])
        self._poner(aw.AW_TX_DONTSPELL, c['ff22'])
        self._poner(aw.AW_TX_COMB, c['ff24'])
        # MARCA_ON: /AS presente y != Off, o /V tipo 1/2 no Off y no vacio
        self._leer(ar.A_AS_HAS, c['t0'])
        self._leer(ar.A_AS_IS_OFF, c['t1'])
        self._leer(ar.A_AS_LEN, c['t2'])
        self._not(c['t1'], c['t3'])
        self._and(c['t0'], c['t3'], c['t0'])
        self._is_nonzero(c['t2'], c['t3'])
        self._and(c['t0'], c['t3'], c['r'])
        self._leer(ar.A_V_TIPO, c['t0'])
        self._leer(ar.A_V_IS_OFF, c['t1'])
        self._leer(ar.A_V_LEN, c['t2'])
        self._not(c['t1'], c['t3'])
        self._and(c['t3'], c['t1'], c['t1'])
        self._eq_imm(c['t0'], 1, c['t3'])
        self._eq_imm(c['t0'], 2, c['n'])
        self._or(c['t3'], c['n'], c['t3'])
        self._and(c['t1'], c['t3'], c['t1'])
        self._is_nonzero(c['t2'], c['t3'])
        self._and(c['t1'], c['t3'], c['t1'])
        self._or(c['r'], c['t1'], c['r'])
        self._poner(aw.AW_MARCA_ON, c['r'])
        # /Rect -> pixeles (A_X0.. normalizados)
        geo = self.geom
        self._leer(ar.A_X0_M, c['t0'])
        self._leer(ar.A_X0_N, c['t1'])
        self._coord_px(c['t0'], c['t1'], geo['d_scalex'], geo['wpx'],
                       c['x0'])
        self._leer(ar.A_X1_M, c['t0'])
        self._leer(ar.A_X1_N, c['t1'])
        self._coord_px(c['t0'], c['t1'], geo['d_scalex'], geo['wpx'],
                       c['x1'])
        self._leer(ar.A_Y0_M, c['t0'])
        self._leer(ar.A_Y0_N, c['t1'])
        self._coord_px(c['t0'], c['t1'], geo['d_scaley'], geo['hpx'],
                       c['y0'])
        self._leer(ar.A_Y1_M, c['t0'])
        self._leer(ar.A_Y1_N, c['t1'])
        self._coord_px(c['t0'], c['t1'], geo['d_scaley'], geo['hpx'],
                       c['y1'])
        self._poner(aw.AW_RECT_X0, c['x0'])
        self._poner(aw.AW_RECT_X1, c['x1'])
        self._cp(geo['hpx'], c['t0'])
        b.clear(c['tmpc'])
        b.sub_cell(c['t0'], c['y1'], c['tmpc'])
        self._poner(aw.AW_RECT_Y0, c['t0'])
        self._cp(geo['hpx'], c['t0'])
        b.clear(c['tmpc'])
        b.sub_cell(c['t0'], c['y0'], c['tmpc'])
        self._poner(aw.AW_RECT_Y1, c['t0'])
        # colores /MK BG, BC, /C, /IC
        self._color(ar.A_MK_BG_N,
                     [ar.A_MK_BG0, ar.A_MK_BG1, ar.A_MK_BG2, ar.A_MK_BG3],
                     aw.AW_BG_HAY, aw.AW_BG_R, aw.AW_BG_G, aw.AW_BG_B)
        self._color(ar.A_MK_BC_N,
                     [ar.A_MK_BC0, ar.A_MK_BC1, ar.A_MK_BC2, ar.A_MK_BC3],
                     aw.AW_BC_HAY, aw.AW_BC_R, aw.AW_BC_G, aw.AW_BC_B)
        self._color(ar.A_C_N,
                     [ar.A_C0, ar.A_C1, ar.A_C2, ar.A_C3],
                     aw.AW_C_HAY, aw.AW_C_R, aw.AW_C_G, aw.AW_C_B)
        self._color(ar.A_IC_N,
                     [ar.A_IC0, ar.A_IC1, ar.A_IC2, ar.A_IC3],
                     aw.AW_IC_HAY, aw.AW_IC_R, aw.AW_IC_G, aw.AW_IC_B)
        self._leer(ar.A_MK_CA_HAS, c['t0'])
        self._poner(aw.AW_CA_HAY, c['t0'])
        # /BS /Border -> BORDE_HAY, BS_W (px), BS_ESTILO (0..4)
        self._leer(ar.A_BS_HAS, c['t0'])
        self._leer(ar.A_BORDER_HAS, c['t1'])
        self._or(c['t0'], c['t1'], c['flag'])
        self._poner(aw.AW_BORDE_HAY, c['flag'])
        self._leer(ar.A_BS_W, c['t0'])
        digitos.de_entero(b, c['t0'], self.s0, self.work, d=12, f=4)
        digitos.desplazar_decimal(b, self.s0, -2, self.s1,
                                  self.work, d=12)
        digitos.multiplicar(b, self.s1, geo['d_scalex'], self.s2,
                            self.work, d=12, f=4)
        digitos.a_pixel(b, self.s2, c['sg'], c['t1'], self.work,
                        d=12, f=4)
        b.clear(c['sg'])
        self._set_const(c['c64'], 64)
        self._lt(c['c64'], c['t1'], c['flag'])
        self._if(c['flag'], lambda: self._cp(c['c64'], c['t1']))
        self._poner(aw.AW_BS_W, c['t1'])
        self._leer(ar.A_BS_S, c['t0'])
        self._set_const(c['t2'], 0)
        for k in range(1, 6):
            self._eq_imm(c['t0'], k, c['flag'])
            self._if(c['flag'],
                     lambda kk=k: self._set_const(c['t2'], kk - 1))
        self._poner(aw.AW_BS_ESTILO, c['t2'])
        # /Q y /MaxLen
        self._leer(ar.A_Q, c['t0'])
        self._poner(aw.AW_ALIN, c['t0'])
        self._leer(ar.A_MAXLEN, c['t0'])
        self._poner(aw.AW_TX_MAXLEN, c['t0'])
        # CH_HAY_SEL / CH_SEL: si hay /Opt con texto, seleccion 0
        self._leer(ar.A_OPT_COUNT, c['t0'])
        self._leer(ar.A_OPT_LEN, c['t1'])
        self._and(c['t0'], c['t1'], c['flag'])
        self._is_nonzero(c['flag'], c['t3'])
        self._poner(aw.AW_CH_HAY_SEL, c['t3'])
        self._poner_const(aw.AW_CH_SEL, 0)
        # /CA (0..1000) -> AW_CA_ALFA (0..255); ausente = 1000 -> 255
        self._leer(ar.A_CA, c['t1'])
        self._comp_a_byte(c['t1'], c['ca'])
        self._poner(aw.AW_CA_ALFA, c['ca'])
        # /BM y /Rotate
        self._leer(ar.A_BM, c['bm'])
        self._poner(aw.AW_BM, c['bm'])
        self._leer(ar.A_ROTATE, c['rot'])
        self._poner(aw.AW_ROT, c['rot'])
        # geometria: /Vertices /QuadPoints /InkList (A_PT_BASE) -> AW_PTS
        self._leer(ar.A_PTS_N, c['npts'])
        digitos.de_entero(b, c['npts'], self.s0, self.work, d=12, f=4)
        digitos.dividir_entero(b, self.s0, 2, self.s1, self.work,
                               resto=self.s2, d=12)
        digitos.a_entero(b, self.s1, c['sg'], c['npts'], self.work,
                         d=12, f=4, modo='trunc')
        b.clear(c['sg'])
        self._set_const(c['c64'], aw.AW_MAX_PTS)
        self._lt(c['c64'], c['npts'], c['flag'])
        self._if(c['flag'], lambda: self._cp(c['c64'], c['npts']))
        self._poner(aw.AW_PTS_N, c['npts'])
        for i in range(aw.AW_MAX_PTS):
            base = ar.A_PT_BASE + 4 * i
            self._set_const(c['c64'], i)
            self._lt(c['c64'], c['npts'], c['flag'])

            def un_punto(i=i, base=base):
                self._leer(base + 0, c['t0'])
                self._leer(base + 1, c['t1'])
                self._coord_px(c['t0'], c['t1'], geo['d_scalex'],
                               geo['wpx'], c['px'])
                self._leer(base + 2, c['t0'])
                self._leer(base + 3, c['t1'])
                self._coord_px(c['t0'], c['t1'], geo['d_scaley'],
                               geo['hpx'], c['py'])
                self._cp(geo['hpx'], c['t0'])
                b.clear(c['tmpc'])
                b.sub_cell(c['t0'], c['py'], c['tmpc'])
                self._poner(aw.AW_PTS + 2 * i, c['px'])
                self._poner(aw.AW_PTS + 2 * i + 1, c['t0'])

            self._if(c['flag'], un_punto)
        # /L (A_L_BASE) para Line: 2 puntos -> AW_PTS y AW_PTS_N=2
        self._leer(ar.A_L_N, c['t0'])
        self._eq_imm(c['t0'], 4, c['flag'])
        def con_l():
            for i in range(2):
                base = ar.A_L_BASE + 4 * i
                self._leer(base + 0, c['t0'])
                self._leer(base + 1, c['t1'])
                self._coord_px(c['t0'], c['t1'], geo['d_scalex'],
                               geo['wpx'], c['px'])
                self._leer(base + 2, c['t0'])
                self._leer(base + 3, c['t1'])
                self._coord_px(c['t0'], c['t1'], geo['d_scaley'],
                               geo['hpx'], c['py'])
                self._cp(geo['hpx'], c['t0'])
                b.clear(c['tmpc'])
                b.sub_cell(c['t0'], c['py'], c['tmpc'])
                self._poner(aw.AW_PTS + 2 * i, c['px'])
                self._poner(aw.AW_PTS + 2 * i + 1, c['t0'])
            self._poner_const(aw.AW_PTS_N, 2)
        self._if(c['flag'], con_l)
        # buffers de texto
        self._preparar_len(ar.A_T_LEN, 32, c['len'])
        self._poner(aw.AW_LEN_T, c['len'])
        self._copiar_buf(ar.T_T, aw.AW_BUF_T, c['len'])
        self._preparar_len(ar.A_TU_LEN, 32, c['len'])
        self._poner(aw.AW_LEN_TU, c['len'])
        self._copiar_buf(ar.T_TU, aw.AW_BUF_TU, c['len'])
        self._preparar_len(ar.A_MK_CA_LEN, 2, c['len'])
        self._poner(aw.AW_LEN_CA, c['len'])
        self._copiar_buf(ar.T_MKCA, aw.AW_BUF_CA, c['len'])
        # V o DV
        self._lerlen_alt(ar.A_V_LEN, ar.A_DV_LEN, 48, c['len'],
                          c['coff'])
        self._poner(aw.AW_LEN_V, c['len'])
        self._copiar_buf_sel(ar.T_V, ar.T_DV, aw.AW_BUF_V, c['coff'],
                             c['len'])
        # DA propia o DA global de AcroForm
        self._lerlen_da(c['len'], c['coff'])
        self._poner(aw.AW_LEN_DA, c['len'])
        self._copiar_buf_sel(ar.T_DA, ar.T_AF_DA, aw.AW_BUF_DA, c['coff'],
                             c['len'])
        # Contents
        self._preparar_len(ar.A_CONTENTS_LEN, 48, c['len'])
        self._poner(aw.AW_LEN_CONTENTS, c['len'])
        self._copiar_buf(ar.T_CONTENTS, aw.AW_BUF_CONTENTS, c['len'])
        # Opt (primera opcion; el parser guarda hasta 16 bytes)
        self._preparar_len(ar.A_OPT_LEN, 16, c['len'])
        self._poner(aw.AW_LEN_OPT, c['len'])
        self._copiar_buf(ar.T_OPT, aw.AW_BUF_OPT, c['len'])


def emitir_cargar_widget_bf(b, pars, an, ap, lay, geom):
    """Crea el puente y emite BF que rellena el registro actual."""
    puente = PuenteWidgetsBF(b, pars, an, ap, lay, geom)
    puente.emitir_cargar_registro()
    return puente
