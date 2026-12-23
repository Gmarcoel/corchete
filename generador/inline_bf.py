"""Runtime BF de imágenes inline BI ... ID ... EI.

Sublexer de contenido encargado de interpretar el diccionario inline (claves
abreviadas y completas), separar los datos del stream entre ``ID`` y ``EI``,
decodificar Raw/ASCIIHex/RunLength/Flate (con /L) y añadir la imagen como
ranura normal mediante el callback ``guardar_slot_imagen``.

La geometría/espaciado/tamaños se cacheados en celdas del parser existentes;
no añade celdas nuevas al mapa estático del lector.
"""

import inflate
import filtros
from pdfparse import (IMG_BASE, IMG_MAX, FILT_SRC, FILT_DST, FILT_WORK,
                      FILT_LA, FILT_LB, CAP_FILTRO)


class ManejadorInline:
    def __init__(self):
        self.inline_step = None
        self.iniciar = None
        self.limpiar = None


def crear_manejador_inline(*, b, C, IT, E1, E2, SCRATCH, PREV, CMD, FWAIT,
                           SWAIT, GWAIT, TX_BWAIT, ic, pars,
                           guardar_slot_imagen, fx_lt, fx_div_floor, rmul,
                           img_base=IMG_BASE, img_max=IMG_MAX):
    # ------------------------------------------------------------------
    # Imágenes inline BI ... ID ... EI en el lexer de contenido BF
    # ------------------------------------------------------------------
    # Celdas de estado del sublexer inline (todas son celdas I_* ya
    # reservadas por pdfparse; no se amplía el mapa estático).
    INL_ST = ic('I_SUB_POS')       # 0 normal, 1 diccionario, 2 datos, 3 EI
    INL_SUB = ic('I_SW')           # subestado (token/comment/EI)
    INL_ESP = ic('I_SX')           # 0 espera clave, 1 espera valor
    INL_HASH = ic('I_SY')          # hash 8 bits del token actual (×25+ch)
    INL_NUM = ic('I_SH')           # valor entero del token actual
    INL_KEY = ic('I_S0')           # hash de la última clave leída
    INL_IDX = ic('I_S1')           # bytes de datos consumidos
    INL_RLE = ic('I_NC')           # bytes restantes en el run RLE
    INL_RMODE = ic('I_NC2')        # modo RLE: 0 longitud, 1/2 datos
    INL_FILT = ic('I_B')           # 0 raw, 1 Flate, 2 ASCIIHex, 4 RunLength
    INL_TARGET = ic('I_DPOS2')     # longitud codificada objetivo (si se conoce)
    INL_CR = ic('I_FOUND2')        # 1 si el delimitador de ID fue CR
    INL_VALID = ic('I_ERR')        # 1 si la imagen es pintable
    INL_MODE = ic('I_RUN')         # 0 longitud, 2 AHx (>), 4 RLE (128)
    INL_WAS = ic('I_NP')           # auxiliar de handle_content

    _INL_POOL = [ic(n) for n in (
        'I_C2', 'I_C3', 'I_C4', 'I_C5', 'I_C6', 'I_C7', 'I_C8', 'I_C9',
        'I_C10', 'I_C11', 'I_C12', 'I_H2', 'I_TOT2', 'I_W2', 'I_XL',
        'I_XR', 'I_YL', 'I_YR', 'I_BYTES', 'I_RM', 'I_LFOUND', 'I_LPOS',
        'I_PALW', 'I_ACC2', 'I_ISBOX')]
    _inl_depth = [0]

    def _inl_poner(cell, val):
        b.clear(cell)
        if val:
            b.set(cell, val)

    def _inl_copiar(dst, src):
        b.clear(dst)
        b.copy(src, dst, SCRATCH)

    def _inl_copy2(dst, a, bcell):
        """dst = a + bcell (sin borrar dst)."""
        b.copy(a, dst, SCRATCH)
        b.copy(bcell, dst, SCRATCH)

    def _inl_not(a, out):
        b.clear(out)
        b.clear(IT[5])
        b.not_(a, out, IT[5], SCRATCH)

    def _inl_eq_const(cell, val, out):
        b.eq_char(cell, val, out, E1, E2)

    def _inl_lt_const(cell, val, out):
        T3 = IT[3]
        _inl_poner(T3, val)
        fx_lt(cell, T3, out)

    def _inl_branch(cond, yes, no=None):
        d = _inl_depth[0]
        assert d * 2 + 1 < len(_INL_POOL), ('anidamiento inline', d)
        _inl_depth[0] = d + 1
        try:
            cy = _INL_POOL[2 * d]
            cn = _INL_POOL[2 * d + 1]
            b.clear(cy)
            b.copy(cond, cy, SCRATCH)
            if no is not None:
                _inl_not(cond, cn)
            b.if_(cy, yes)
            if no is not None:
                b.if_(cn, no)
        finally:
            _inl_depth[0] = d

    def _inl_es_delim(out):
        b.clear(out)
        for v in (0, 9, 10, 12, 13, 32, 37, 40, 41, 47, 60, 62, 91, 93,
                  123, 125):
            _inl_eq_const(C, v, IT[5])
            b.if_(IT[5], lambda out=out: b.set(out, 1))

    def _inl_hash_paso():
        b.clear(IT[0])
        for _ in range(25):
            b.copy(INL_HASH, IT[0], SCRATCH)
        b.copy(C, IT[0], SCRATCH)
        # hash = (hash*25 + byte) & 255: reduce modulo 256 por restas
        _inl_poner(IT[1], 256)
        b.set(IT[2], 1)

        def reduce():
            b.clear(IT[2])
            fx_lt(IT[0], IT[1], IT[3])
            _inl_not(IT[3], IT[4])

            def resta():
                b.sub(IT[0], 256)
                b.set(IT[2], 1)

            b.if_(IT[4], resta)

        b.while_(IT[2], reduce)
        _inl_copiar(INL_HASH, IT[0])

    def _inl_num_paso():
        b.clear(IT[0])
        for _ in range(10):
            b.copy(INL_NUM, IT[0], SCRATCH)
        b.clear(IT[1])
        b.copy(C, IT[1], SCRATCH)
        b.sub(IT[1], 48)
        b.copy(IT[1], IT[0], SCRATCH)
        _inl_copiar(INL_NUM, IT[0])

    def _inl_es_dig(out):
        _inl_lt_const(C, 48, IT[0])
        _inl_lt_const(C, 58, IT[1])
        _inl_not(IT[0], IT[2])
        b.clear(IT[0])
        b.and_(IT[1], IT[2], out, IT[0])

    def _inl_acumula():
        _inl_hash_paso()
        _inl_es_dig(IT[4])
        b.if_(IT[4], _inl_num_paso)

    def _inl_pinta_slot():
        guardar_slot_imagen()
        # avanza el cursor de la arena de imágenes (I_TOT bytes)
        b.copy(ic('I_TOT'), ic('I_CURSOR'), SCRATCH)

    def _inl_fin_datos():
        # Decodifica (si procede), pinta la ranura y pasa a esperar EI.
        def con_raw():
            def pinta_si_valida():
                _inl_pinta_slot()
            _inl_branch(INL_VALID, pinta_si_valida, None)

        def con_filtro():
            def valido_filtro():
                # FILT_LA = bytes codificados almacenados
                _inl_copiar(FILT_LA, INL_IDX)
                # limpia la longitud de salida
                _inl_poner(FILT_LB, 0)

                def dec_flate():
                    pars._plano(
                        lambda: inflate.emitir_inflate(
                            b, FILT_SRC, FILT_LA, FILT_DST, FILT_LB,
                            FILT_WORK, max_entrada=CAP_FILTRO,
                            max_salida=CAP_FILTRO))

                def dec_ahx():
                    pars._emitir_filtro_bf('asciihex')

                def dec_rle():
                    pars._emitir_filtro_bf('runlength')

                _inl_eq_const(INL_FILT, 1, IT[4])
                b.if_(IT[4], dec_flate)
                _inl_eq_const(INL_FILT, 2, IT[4])
                b.if_(IT[4], dec_ahx)
                _inl_eq_const(INL_FILT, 4, IT[4])
                b.if_(IT[4], dec_rle)
                # comprobar que la salida mide exactamente I_TOT bytes
                _inl_copiar(ic('I_CNT'), FILT_LB)
                pars.igual_celdas('I_CNT', 'I_TOT', 'I_EQ')

                def long_ok():
                    # copia FILT_DSIT[0..I_TOT) -> img_base[I_OFFCUR..]
                    _inl_poner(ic('I_CNT'), 0)
                    b.set(IT[5], 1)

                    def cuerpo_copia():
                        pars._flat_leer(FILT_DST, 'I_CNT', 'I_VAL')
                        _inl_poner(IT[0], 0)
                        b.copy(ic('I_OFFCUR'), IT[0], SCRATCH)
                        b.copy(ic('I_CNT'), IT[0], SCRATCH)
                        inflate.escribir_dinamico(
                            b, img_base, IT[0], ic('I_VAL'), ic('I_TMP'))
                        b.add(ic('I_CNT'), 1)
                        fx_lt(ic('I_CNT'), ic('I_TOT'), IT[5])

                    b.while_(IT[5], cuerpo_copia)
                    _inl_pinta_slot()

                b.if_(ic('I_EQ'), long_ok)

            _inl_branch(INL_VALID, valido_filtro, None)

        _inl_eq_const(INL_FILT, 0, IT[4])
        _inl_branch(IT[4], con_raw, con_filtro)
        _inl_poner(INL_ST, 3)
        _inl_poner(INL_SUB, 0)

    def _inl_prepara_datos():
        _inl_poner(INL_IDX, 0)
        _inl_poner(INL_RLE, 0)
        _inl_poner(INL_RMODE, 0)
        _inl_poner(INL_TARGET, 0)
        _inl_poner(INL_MODE, 0)
        _inl_poner(INL_VALID, 0)
        _inl_poner(INL_CR, 0)
        _inl_eq_const(C, 13, IT[4])
        b.if_(IT[4], lambda: _inl_poner(INL_CR, 1))
        _inl_copiar(ic('I_OFFCUR'), ic('I_CURSOR'))
        for n in ('I_HIVAL', 'I_PALPOS', 'I_PALTYPE', 'I_PALOFF',
                  'I_INV0', 'I_INV1', 'I_INV2', 'I_INV3'):
            _inl_poner(ic(n), 0)

        # Validación temprana de dimensiones ANTES de multiplicar (rmul
        # es O(valor)); dimensiones absurdas no deben colgar la página.
        _inl_poner(IT[9], 1)
        _inl_eq_const(ic('I_W'), 0, IT[4])
        b.if_(IT[4], lambda: _inl_poner(IT[9], 0))
        _inl_eq_const(ic('I_H'), 0, IT[4])
        b.if_(IT[4], lambda: _inl_poner(IT[9], 0))
        _inl_poner(IT[0], img_max)
        fx_lt(IT[0], ic('I_W'), IT[4])
        b.if_(IT[4], lambda: _inl_poner(IT[9], 0))
        fx_lt(IT[0], ic('I_H'), IT[4])
        b.if_(IT[4], lambda: _inl_poner(IT[9], 0))

        def dims_ok():
            def con_mask():
                _inl_poner(ic('I_CS'), 5)
                _inl_poner(ic('I_BPC'), 1)
                _inl_poner(ic('I_NCOMP'), 1)
                _inl_copiar(IT[0], ic('I_W'))
                b.add(IT[0], 7)
                _inl_poner(IT[1], 8)
                fx_div_floor(IT[0], IT[1], IT[2])
                _inl_copiar(ic('I_ROW'), IT[2])
                rmul(IT[2], ic('I_H'), ic('I_TOT'), IT[0])
                _inl_poner(INL_VALID, 1)

            def con_color():
                _inl_poner(IT[1], 1)
                _inl_eq_const(ic('I_CS'), 2, IT[4])
                b.if_(IT[4], lambda: _inl_poner(IT[1], 3))
                _inl_eq_const(ic('I_CS'), 3, IT[4])
                b.if_(IT[4], lambda: _inl_poner(IT[1], 4))
                _inl_copiar(ic('I_NCOMP'), IT[1])
                rmul(ic('I_W'), ic('I_H'), IT[2], IT[0])
                rmul(IT[2], IT[1], ic('I_TOT'), IT[0])
                # BPC == 8 y CS in {1,2,3}
                _inl_eq_const(ic('I_BPC'), 8, IT[2])
                _inl_poner(IT[3], 0)
                for v in (1, 2, 3):
                    _inl_eq_const(ic('I_CS'), v, IT[4])
                    b.if_(IT[4], lambda: _inl_poner(IT[3], 1))
                b.clear(IT[4])
                b.clear(IT[0])
                b.and_(IT[2], IT[3], IT[4], IT[0])
                b.if_(IT[4], lambda: _inl_poner(INL_VALID, 1))

            _inl_eq_const(ic('I_MASK'), 0, IT[4])
            _inl_branch(IT[4], con_color, con_mask)
            # cupo en img_base (total <= img_max - cursor)
            _inl_poner(IT[0], img_max)
            b.clear(IT[1])
            b.sub_cell(IT[0], ic('I_CURSOR'), IT[1])
            fx_lt(IT[0], ic('I_TOT'), IT[4])
            b.if_(IT[4], lambda: _inl_poner(INL_VALID, 0))
            # filtro
            _inl_eq_const(INL_FILT, 0, IT[4])

            def sin_filtro():
                _inl_copiar(INL_TARGET, ic('I_TOT'))
                _inl_poner(INL_MODE, 0)

            def con_filtro():
                _inl_copiar(INL_TARGET, ic('I_LEN'))
                _inl_poner(IT[2], 0)
                for v in (1, 2, 4):
                    _inl_eq_const(INL_FILT, v, IT[4])
                    b.if_(IT[4], lambda: _inl_poner(IT[2], 1))
                _inl_eq_const(IT[2], 0, IT[4])
                b.if_(IT[4], lambda: _inl_poner(INL_VALID, 0))
                _inl_poner(IT[0], CAP_FILTRO)
                fx_lt(IT[0], INL_TARGET, IT[4])
                b.if_(IT[4], lambda: _inl_poner(INL_VALID, 0))
                _inl_poner(IT[3], 0)
                _inl_eq_const(INL_TARGET, 0, IT[4])
                b.if_(IT[4], lambda: _inl_poner(IT[3], 1))
                _inl_eq_const(IT[3], 1, IT[4])

                def sin_len():
                    _inl_eq_const(INL_FILT, 2, IT[4])
                    b.if_(IT[4], lambda: _inl_poner(INL_MODE, 2))
                    _inl_eq_const(INL_FILT, 4, IT[4])
                    b.if_(IT[4], lambda: _inl_poner(INL_MODE, 4))
                    _inl_poner(IT[1], 0)
                    _inl_eq_const(INL_FILT, 2, IT[4])
                    b.if_(IT[4], lambda: _inl_poner(IT[1], 1))
                    _inl_eq_const(INL_FILT, 4, IT[4])
                    b.if_(IT[4], lambda: _inl_poner(IT[1], 1))
                    _inl_eq_const(IT[1], 0, IT[4])

                    def otro_filtro():
                        _inl_poner(INL_VALID, 0)
                        _inl_poner(INL_ST, 3)
                        _inl_poner(INL_SUB, 0)

                    b.if_(IT[4], otro_filtro)
                b.if_(IT[4], sin_len)

            _inl_branch(IT[4], sin_filtro, con_filtro)
            # inválida sin longitud que consumir -> escanear EI
            _inl_eq_const(INL_VALID, 0, IT[4])

            def invalida_scan():
                _inl_eq_const(INL_TARGET, 0, IT[4])

                def sin_target():
                    _inl_poner(INL_ST, 3)
                    _inl_poner(INL_SUB, 0)

                b.if_(IT[4], sin_target)

            b.if_(IT[4], invalida_scan)

        def dims_mal():
            _inl_poner(INL_VALID, 0)
            _inl_copiar(INL_TARGET, ic('I_LEN'))
            _inl_poner(INL_MODE, 0)
            _inl_eq_const(INL_TARGET, 0, IT[4])

            def sin_target():
                _inl_poner(INL_ST, 3)
                _inl_poner(INL_SUB, 0)

            b.if_(IT[4], sin_target)

        _inl_branch(IT[9], dims_ok, dims_mal)

    def _inl_termina_nombre():
        _inl_eq_const(INL_ESP, 0, IT[4])

        def esp0():
            _inl_copiar(INL_KEY, INL_HASH)
            _inl_poner(INL_ESP, 1)

        def esp1():
            def set_cs():
                for vals, code in (
                        ((71, 59), 1), ((99, 155), 2),
                        ((84, 204), 3), ((73, 113), 4)):
                    for v in vals:
                        _inl_eq_const(INL_HASH, v, IT[4])
                        b.if_(IT[4], lambda code=code: _inl_poner(
                            ic('I_CS'), code))

            def set_filtro():
                _inl_poner(IT[3], 0)
                for vals, code in (
                        ((66, 40), 1), ((49, 90), 2), ((78, 27), 4)):
                    for v in vals:
                        _inl_eq_const(INL_HASH, v, IT[4])
                        b.if_(IT[4], lambda code=code: (
                            _inl_poner(INL_FILT, code),
                            _inl_poner(IT[3], 1)))
                _inl_eq_const(IT[3], 0, IT[4])
                b.if_(IT[4], lambda: _inl_poner(INL_FILT, 9))

            for keys, fn in (((222, 139), set_cs),
                             ((70, 174), set_filtro)):
                for kv in keys:
                    _inl_eq_const(INL_KEY, kv, IT[4])
                    b.if_(IT[4], fn)
            _inl_poner(INL_ESP, 0)

        _inl_branch(IT[4], esp0, esp1)

    def _inl_termina_bare():
        _inl_eq_const(INL_ESP, 0, IT[4])

        def esp0():
            _inl_eq_const(INL_HASH, 101, IT[4])  # "ID"
            def es_id():
                _inl_poner(INL_ST, 2)
                _inl_poner(INL_SUB, 0)
                _inl_poner(INL_ESP, 0)
                _inl_prepara_datos()
            b.if_(IT[4], es_id)

        def esp1():
            for keys, dst in (
                    ((87, 8), 'I_W'), ((72, 145), 'I_H'),
                    ((53, 164), 'I_BPC'), ((76, 134), 'I_LEN')):
                for kv in keys:
                    _inl_eq_const(INL_KEY, kv, IT[4])
                    b.if_(IT[4], lambda dst=dst: _inl_copiar(
                        ic(dst), INL_NUM))
            for kv in (110, 15):  # IM / ImageMask
                _inl_eq_const(INL_KEY, kv, IT[4])
                def set_im():
                    _inl_poner(ic('I_MASK'), 0)
                    _inl_eq_const(INL_HASH, 56, IT[4])  # true
                    b.if_(IT[4], lambda: _inl_poner(ic('I_MASK'), 1))
                b.if_(IT[4], set_im)
            _inl_poner(INL_ESP, 0)

        _inl_branch(IT[4], esp0, esp1)

    def _inl_tras_delim():
        _inl_eq_const(INL_ST, 1, IT[4])

        def en_dict():
            _inl_eq_const(C, 47, IT[4])  # '/'

            def es_slash():
                _inl_poner(INL_SUB, 1)
                _inl_poner(INL_HASH, 0)
                _inl_poner(INL_NUM, 0)

            def no_slash():
                _inl_eq_const(C, 37, IT[4])  # '%'

                def es_pct():
                    _inl_poner(INL_SUB, 3)

                def otro():
                    _inl_es_delim(IT[4])
                    _inl_branch(IT[4], lambda: _inl_poner(INL_SUB, 0), None)

                _inl_branch(IT[4], es_pct, otro)

            _inl_branch(IT[4], es_slash, no_slash)

        b.if_(IT[4], en_dict)

    def _inl_en_token(subb):
        _inl_es_delim(IT[4])

        def si_delim():
            if subb == 1:
                _inl_termina_nombre()
            else:
                _inl_termina_bare()
            _inl_tras_delim()

        _inl_branch(IT[4], si_delim, _inl_acumula)

    def _inl_empieza_nombre():
        _inl_poner(INL_SUB, 1)
        _inl_poner(INL_HASH, 0)
        _inl_poner(INL_NUM, 0)

    def _inl_empieza_bare():
        _inl_poner(INL_SUB, 2)
        _inl_poner(INL_HASH, 0)
        _inl_poner(INL_NUM, 0)
        _inl_acumula()

    def _inl_dict_normal():
        def sub0():
            _inl_eq_const(C, 37, IT[4])  # '%'
            def es_pct():
                _inl_poner(INL_SUB, 3)

            def no_pct():
                _inl_eq_const(C, 47, IT[4])
                def es_slash():
                    _inl_empieza_nombre()

                def otro():
                    _inl_es_delim(IT[4])
                    def delim():
                        _inl_poner(INL_SUB, 0)
                    _inl_branch(IT[4], delim, _inl_empieza_bare)
                _inl_branch(IT[4], es_slash, otro)
            _inl_branch(IT[4], es_pct, no_pct)

        def no_sub0():
            _inl_eq_const(INL_SUB, 1, IT[4])

            def no_sub1():
                _inl_eq_const(INL_SUB, 2, IT[4])
                b.if_(IT[4], lambda: _inl_en_token(2))

            _inl_branch(IT[4], lambda: _inl_en_token(1), no_sub1)

        _inl_eq_const(INL_SUB, 0, IT[4])
        _inl_branch(IT[4], sub0, no_sub0)

    def _inl_paso_dict():
        def en_comentario():
            _inl_eq_const(C, 10, IT[4])
            b.if_(IT[4], lambda: _inl_poner(INL_SUB, 0))
            _inl_eq_const(C, 13, IT[4])
            b.if_(IT[4], lambda: _inl_poner(INL_SUB, 0))

        _inl_eq_const(INL_SUB, 3, IT[4])
        _inl_branch(IT[4], en_comentario, _inl_dict_normal)

    def _inl_update_rle():
        def modo0():
            _inl_lt_const(C, 128, IT[4])

            def menor():
                _inl_poner(IT[0], 0)
                b.copy(C, IT[0], SCRATCH)
                b.add(IT[0], 1)
                _inl_copiar(INL_RLE, IT[0])
                _inl_poner(INL_RMODE, 1)

            def mayor():
                _inl_poner(INL_RLE, 1)
                _inl_poner(INL_RMODE, 2)

            _inl_branch(IT[4], menor, mayor)

        def datos():
            b.sub(INL_RLE, 1)
            _inl_poner(IT[5], 0)
            b.clear(IT[5])
            b.is_zero(INL_RLE, IT[4], IT[5], SCRATCH)
            b.if_(IT[4], lambda: _inl_poner(INL_RMODE, 0))

        _inl_eq_const(INL_RMODE, 0, IT[4])
        _inl_branch(IT[4], modo0, datos)

    def _inl_procesa_dato():
        def guarda():
            _inl_eq_const(INL_FILT, 0, IT[4])

            def raw():
                _inl_poner(IT[0], 0)
                b.copy(ic('I_OFFCUR'), IT[0], SCRATCH)
                b.copy(INL_IDX, IT[0], SCRATCH)
                inflate.escribir_dinamico(
                    b, img_base, IT[0], C, ic('I_TMP'))

            def filt():
                _inl_poner(IT[0], CAP_FILTRO)
                fx_lt(INL_IDX, IT[0], IT[4])

                def dentro():
                    filtros._escribir_buf(
                        b, {'R': FILT_WORK, 'S6': FILT_WORK + 6},
                        FILT_SRC, INL_IDX, C)

                b.if_(IT[4], dentro)

            _inl_branch(IT[4], raw, filt)

        _inl_eq_const(INL_VALID, 0, IT[4])
        _inl_branch(IT[4], lambda: None, guarda)
        b.add(INL_IDX, 1)

        # fin por longitud
        def modo0():
            fx_lt(INL_IDX, INL_TARGET, IT[4])
            _inl_branch(IT[4], lambda: None, _inl_fin_datos)

        _inl_eq_const(INL_MODE, 0, IT[4])
        b.if_(IT[4], modo0)

        # fin por '>' ASCIIHex
        def modo2():
            _inl_eq_const(C, 62, IT[4])
            b.if_(IT[4], _inl_fin_datos)

        _inl_eq_const(INL_MODE, 2, IT[4])
        b.if_(IT[4], modo2)

        # fin por EOD 128 de RunLength o actualiza estado RLE
        def modo4():
            _inl_eq_const(C, 128, IT[4])
            _inl_branch(IT[4], _inl_fin_datos, _inl_update_rle)

        _inl_eq_const(INL_MODE, 4, IT[4])
        b.if_(IT[4], modo4)

    def _inl_procesa_dato_seguro():
        # si el delimitador de ID fue CR, saltar el LF de CRLF
        def cr_activo():
            _inl_eq_const(C, 10, IT[4])
            def es_lf():
                _inl_poner(INL_CR, 0)
            def no_lf():
                _inl_poner(INL_CR, 0)
                _inl_procesa_dato()
            _inl_branch(IT[4], es_lf, no_lf)

        _inl_eq_const(INL_CR, 0, IT[4])
        _inl_branch(IT[4], _inl_procesa_dato, cr_activo)

    def _inl_paso_datos():
        _inl_procesa_dato_seguro()

    def _inl_paso_ei():
        def sub0():
            _inl_eq_const(C, ord('E'), IT[4])
            b.if_(IT[4], lambda: _inl_poner(INL_SUB, 1))

        def sub1():
            _inl_eq_const(C, ord('I'), IT[4])

            def fin_ei():
                _inl_poner(INL_ST, 0)
                _inl_poner(INL_SUB, 0)
                _inl_poner(INL_ESP, 0)
                _inl_poner(INL_CR, 0)
                for cc in (CMD, FWAIT, SWAIT, GWAIT, TX_BWAIT):
                    b.clear(cc)
                b.set(PREV, 32)

            def no_i():
                _inl_poner(INL_SUB, 0)
                _inl_eq_const(C, ord('E'), IT[4])
                b.if_(IT[4], lambda: _inl_poner(INL_SUB, 1))

            _inl_branch(IT[4], fin_ei, no_i)

        _inl_eq_const(INL_SUB, 0, IT[4])
        _inl_branch(IT[4], sub0, sub1)

    def inline_step():
        def st1():
            _inl_paso_dict()

        def st2():
            _inl_paso_datos()

        def st3():
            _inl_paso_ei()

        def no_st1():
            _inl_eq_const(INL_ST, 2, IT[16])

            def no_st2():
                _inl_eq_const(INL_ST, 3, IT[16])
                b.if_(IT[16], st3)

            _inl_branch(IT[16], st2, no_st2)

        _inl_eq_const(INL_ST, 1, IT[16])
        _inl_branch(IT[16], st1, no_st1)

    def inl_iniciar():
        for cc in (CMD, FWAIT, SWAIT, GWAIT, TX_BWAIT):
            b.clear(cc)
        _inl_poner(INL_ST, 1)
        _inl_poner(INL_SUB, 0)
        _inl_poner(INL_ESP, 0)
        _inl_poner(INL_HASH, 0)
        _inl_poner(INL_NUM, 0)
        _inl_poner(INL_KEY, 0)
        _inl_poner(INL_IDX, 0)
        _inl_poner(INL_RLE, 0)
        _inl_poner(INL_RMODE, 0)
        _inl_poner(INL_FILT, 0)
        _inl_poner(INL_TARGET, 0)
        _inl_poner(INL_MODE, 0)
        _inl_poner(INL_CR, 0)
        _inl_poner(INL_VALID, 0)
        for n in ('I_W', 'I_H', 'I_MASK', 'I_CS', 'I_NCOMP', 'I_TOT',
                  'I_LEN', 'I_ROW', 'I_OFFCUR', 'I_HIVAL', 'I_PALPOS',
                  'I_PALTYPE', 'I_PALOFF', 'I_INV0', 'I_INV1', 'I_INV2',
                  'I_INV3', 'I_PALW'):
            _inl_poner(ic(n), 0)
        _inl_poner(ic('I_BPC'), 8)



    def limpiar():
        for c in (INL_ST, INL_SUB, INL_ESP, INL_HASH, INL_NUM, INL_KEY,
                  INL_IDX, INL_RLE, INL_RMODE, INL_FILT, INL_TARGET, INL_CR,
                  INL_VALID, INL_MODE, INL_WAS):
            b.clear(c)

    m = ManejadorInline()
    m.inline_step = inline_step
    m.iniciar = inl_iniciar
    m.limpiar = limpiar
    for k, v in (('INL_ST', INL_ST), ('INL_SUB', INL_SUB),
                 ('INL_ESP', INL_ESP), ('INL_HASH', INL_HASH),
                 ('INL_NUM', INL_NUM), ('INL_KEY', INL_KEY),
                 ('INL_IDX', INL_IDX), ('INL_RLE', INL_RLE),
                 ('INL_RMODE', INL_RMODE), ('INL_FILT', INL_FILT),
                 ('INL_TARGET', INL_TARGET), ('INL_CR', INL_CR),
                 ('INL_VALID', INL_VALID), ('INL_MODE', INL_MODE),
                 ('INL_WAS', INL_WAS)):
        setattr(m, k, v)
    return m
