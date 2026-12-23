"""Evaluacion runtime de /ColorSpace en el parser BF (Indexed, Separation,
DeviceN con tintTransform Type2/Type4 y Lab).

Se llama desde `lector.py` al ejecutar sc/scn cuando el espacio se resolvio
por `/Resources` en runtime (`CS_*_ID == RUNTIME_CS_ID`).  Usa celdas del
Parser (`CR_*`) y las utilidades de lectura del PDF (`leer_pdf`,
`leer_num_fijo`, `leer_entero`, `consumir_palabra`, `resolver_objeto_pdf`).
"""

import lab_bf


def _cp(b, c, dst, src):
    b.clear(c[dst])
    b.copy(c[src], c[dst], c['T4'])


def _raw_to(b, c, raw, name):
    b.clear(c[name])
    b.copy(raw, c[name], c['T4'])


def _to_raw(b, c, name, raw):
    b.clear(raw)
    b.copy(c[name], raw, c['T4'])


def _poner(pars, name, val):
    pars.poner(name, val)


def _notp(pars, a, out):
    b = pars.b
    c = pars.c
    tmp = 'CR_F12'
    for cand in ('CR_F12', 'CR_F11', 'CR_F10', 'CR_T9', 'CR_T8'):
        if cand not in (a, out):
            tmp = cand
            break
    b.clear(c[tmp])
    b.not_(c[a], c[out], c[tmp])


def _skip_ws(pars, pos='CR_POS'):
    pars.saltar_ws(pos)


def _leer_byte(pars, pos='CR_POS', out='CR_C'):
    pars.leer_pdf(pos, out)


def _nombre_actual(pars, lista):
    """Prueba nombres en CR_POS; si coincide fija CR_KIND y avanza CR_POS."""
    c = pars.c
    b = pars.b
    _poner(pars, 'CR_FOUND', 0)
    for word, kind in lista:
        def prueba(word=word, kind=kind):
            pars.copiar('CR_POS', 'CR_F1')
            pars.consumir_palabra('CR_F1', word, 'CR_OK')

            def ok():
                _poner(pars, 'CR_KIND', kind)
                pars.copiar('CR_F1', 'CR_POS')
                _poner(pars, 'CR_FOUND', 1)
            pars.si('CR_OK', ok)
        pars.si_cero('CR_FOUND', prueba)


def _skip_token(pars, pos='CR_POS'):
    """Avanza pos sobre un token (opcionalmente tras '/') hasta blanco."""
    c = pars.c
    b = pars.b
    _skip_ws(pars, pos)
    _leer_byte(pars, pos, 'CR_C')
    pars.igual('CR_C', 47, 'CR_F1')

    def barra():
        b.add(c[pos], 1)
    pars.si('CR_F1', barra)
    _poner(pars, 'CR_F2', 64)
    b.set(c['CR_F3'], 1)

    def paso():
        b.clear(c['CR_F3'])
        pars.menor(pos, 'LEN', 'CR_F4')
        pars.si_cero('CR_F4', lambda: b.clear(c['CR_F3']))
        pars.leer_pdf(pos, 'CR_C')
        pars.menor('CR_C', 'C33', 'CR_F4')
        _poner(pars, 'CR_F6', 0)
        for dv in (47, 91, 93, 60, 62, 40, 41, 37):
            pars.igual('CR_C', dv, 'CR_F5')
            pars.o('CR_F6', 'CR_F5', 'CR_F6')
        pars.o('CR_F4', 'CR_F6', 'CR_F4')

        def para():
            b.clear(c['CR_F3'])

        def avanza():
            b.add(c[pos], 1)
            b.set(c['CR_F3'], 1)
        pars.si('CR_F4', para)
        pars.si_cero('CR_F4', avanza)
        b.sub(c['CR_F2'], 1)
        pars.es_cero('CR_F2', 'CR_F4')
        pars.si('CR_F4', lambda: b.clear(c['CR_F3']))

    b.while_(c['CR_F3'], paso)


def _parse_alt(pars, alt_cell='CR_ALT'):
    """Descriptor alternativo simple: nombre Device*/G/RGB/CMYK o array."""
    c = pars.c
    b = pars.b
    _poner(pars, alt_cell, 1)
    _skip_ws(pars)
    _leer_byte(pars)
    pars.igual('CR_C', 47, 'CR_F1')
    _cp(b, c, 'CR_T9', 'CR_F1')

    def barra():
        b.add(c['CR_POS'], 1)
        _poner(pars, 'CR_FOUND', 0)
        for word, val in ((b'DeviceGray', 0), (b'DeviceRGB', 1),
                          (b'DeviceCMYK', 2), (b'G', 0), (b'RGB', 1),
                          (b'CMYK', 2)):
            def prueba(word=word, val=val):
                pars.copiar('CR_POS', 'CR_F1')
                pars.consumir_palabra('CR_F1', word, 'CR_OK')

                def ok():
                    _poner(pars, alt_cell, val)
                    pars.copiar('CR_F1', 'CR_POS')
                    _poner(pars, 'CR_FOUND', 1)
                pars.si('CR_OK', ok)
            pars.si_cero('CR_FOUND', prueba)

        def sin_nombre():
            _skip_token(pars)
        pars.si_cero('CR_FOUND', sin_nombre)
    pars.si('CR_F1', barra)

    def no_barra():
        # array compuesto: saltar hasta ']' equilibrado
        pars.igual('CR_C', 91, 'CR_F3')
        _cp(b, c, 'CR_T8', 'CR_F3')
        def corchete():
            b.add(c['CR_POS'], 1)
            _poner(pars, 'CR_F4', 1)
            _poner(pars, 'CR_F5', 64)

            def paso():
                pars.leer_pdf('CR_POS', 'CR_C')
                b.add(c['CR_POS'], 1)
                pars.igual('CR_C', 91, 'CR_F6')
                def abre():
                    b.add(c['CR_F4'], 1)
                pars.si('CR_F6', abre)
                pars.igual('CR_C', 93, 'CR_F6')
                def cierra():
                    b.sub(c['CR_F4'], 1)
                pars.si('CR_F6', cierra)
                pars.es_cero('CR_F4', 'CR_F6')
                pars.si('CR_F6', lambda: b.clear(c['CR_F5']))
                b.sub(c['CR_F5'], 1)
                pars.es_cero('CR_F5', 'CR_F6')
                pars.si('CR_F6', lambda: b.clear(c['CR_F4']))
            b.while_(c['CR_F5'], paso)
        pars.si('CR_F3', corchete)

        def otro():
            _skip_token(pars)
        _notp(pars, 'CR_T8', 'CR_F3')
        pars.si('CR_F3', otro)
    _cp(b, c, 'CR_F3', 'CR_T9')
    _notp(pars, 'CR_F3', 'CR_F4')
    pars.si('CR_F4', no_barra)


def _convertir_alt(pars, alt_cell, dst):
    """CR_OUT0.. a RGB en dst (alt 0=Gray,1=RGB,2=CMYK)."""
    c = pars.c
    b = pars.b
    # limpiar destino
    for d in dst:
        b.clear(d)

    def gray():
        _to_raw(b, c, 'CR_OUT0', dst[0])
        _to_raw(b, c, 'CR_OUT0', dst[1])
        _to_raw(b, c, 'CR_OUT0', dst[2])

    def rgb():
        _to_raw(b, c, 'CR_OUT0', dst[0])
        _to_raw(b, c, 'CR_OUT1', dst[1])
        _to_raw(b, c, 'CR_OUT2', dst[2])

    def cmyk():
        # R = 255 - min(255, C+K) etc
        for inc, out in ((('CR_OUT0', 'CR_OUT3'), dst[0]),
                         (('CR_OUT1', 'CR_OUT3'), dst[1]),
                         (('CR_OUT2', 'CR_OUT3'), dst[2])):
            _cp(b, c, 'CR_F1', inc[1])
            b.copy(c[inc[0]], c['CR_F1'], c['T4'])
            pars.menor('C255', 'CR_F1', 'CR_F2')
            def cap():
                _poner(pars, 'CR_F1', 255)
            pars.si('CR_F2', cap)
            b.set(out, 255)
            b.sub_cell(out, c['CR_F1'], c['T4'])
            _poner(pars, 'CR_F2', 0)

    pars.igual(alt_cell, 0, 'CR_F1')
    pars.si('CR_F1', gray)
    pars.igual(alt_cell, 1, 'CR_F1')
    pars.si('CR_F1', rgb)
    pars.igual(alt_cell, 2, 'CR_F1')
    pars.si('CR_F1', cmyk)


def _leer_hex_nibble(pars, out):
    """Lee un nibble hex (saltando blancos) en `out`; usa CR_T5..T8."""
    c = pars.c
    b = pars.b
    _poner(pars, out, 0)
    b.set(c['CR_T6'], 1)

    def salta():
        b.clear(c['CR_T6'])
        pars.menor('CR_POS', 'LEN', 'CR_T7')
        pars.si_cero('CR_T7', lambda: b.clear(c['CR_T6']))
        pars.leer_pdf('CR_POS', 'CR_C')
        b.add(c['CR_POS'], 1)
        pars.menor('CR_C', 'C33', 'CR_T7')
        def ws():
            b.set(c['CR_T6'], 1)
        pars.si('CR_T7', ws)
    b.while_(c['CR_T6'], salta)

    def rango(a, b_, off):
        _poner(pars, 'CR_T7', a)
        pars.menor('CR_T7', 'CR_C', 'CR_T5')
        _poner(pars, 'CR_T7', b_)
        pars.menor('CR_C', 'CR_T7', 'CR_T6')
        pars.y('CR_T5', 'CR_T6', 'CR_T5')
        def si():
            _cp(b, c, out, 'CR_C')
            b.sub(c[out], off)
        pars.si('CR_T5', si)

    rango(47, 58, 48)
    rango(64, 71, 55)
    rango(96, 103, 87)


def _leer_hex_byte(pars, dest):
    c = pars.c
    b = pars.b
    _leer_hex_nibble(pars, 'CR_T8')
    _poner(pars, 'CR_F12', 0)
    for _ in range(16):
        b.copy(c['CR_T8'], c['CR_F12'], c['T4'])
    _leer_hex_nibble(pars, 'CR_T8')
    _poner(pars, dest, 0)
    b.copy(c['CR_F12'], c[dest], c['T4'])
    b.copy(c['CR_T8'], c[dest], c['T4'])


def _evaluar_type2(pars, alt_cell, out_prefix='CR_OUT'):
    c = pars.c
    b = pars.b
    # defaults C0=0, C1=255
    for i in range(4):
        _poner(pars, 'CR_C0%d' % i, 0)
        _poner(pars, 'CR_C1%d' % i, 255)

    def parsea_array(clave, pref, defecto):
        pars.copiar('CR_FN', 'CR_T0')
        pars.scan_key('CR_T0', clave, b'endobj', 'CR_T1', 'CR_FOUND')
        def hay():
            _skip_ws(pars, 'CR_T1')
            pars.leer_pdf('CR_T1', 'CR_C')
            pars.igual('CR_C', 91, 'CR_F1')
            def corchete():
                b.add(c['CR_T1'], 1)
                _poner(pars, 'CR_F5', 0)  # 1 si ya se cerro
                for i in range(4):
                    def paso(i=i):
                        _skip_ws(pars, 'CR_T1')
                        pars.leer_pdf('CR_T1', 'CR_C')
                        pars.igual('CR_C', 93, 'CR_F6')
                        _cp(b, c, 'CR_F10', 'CR_F6')
                        def cierra():
                            _poner(pars, 'CR_F5', 1)
                        pars.si('CR_F6', cierra)
                        def lee():
                            pars.leer_num_fijo('CR_T1', 'CR_F7',
                                               'CR_F8', 'CR_OK')
                            def ok():
                                pars.fijo_a_byte_runtime('CR_F7', 'CR_F8',
                                                         'CR_F9')
                                _cp(b, c, '%s%d' % (pref, i), 'CR_F9')
                            pars.si('CR_OK', ok)
                            def no():
                                b.add(c['CR_T1'], 1)
                            pars.si_cero('CR_OK', no)
                        _cp(b, c, 'CR_F11', 'CR_F10')
                        _notp(pars, 'CR_F11', 'CR_F12')
                        pars.si('CR_F12', lee)
                    pars.si_cero('CR_F5', paso)
            pars.si('CR_F1', corchete)
        pars.si('CR_FOUND', hay)
    parsea_array(b'/C0', 'CR_C0', 0)
    parsea_array(b'/C1', 'CR_C1', 255)

    # interpolacion lineal con t = CR_IN0 (ignora N; C0==C1 exacto)
    for i in range(4):
        c0 = 'CR_C0%d' % i
        c1 = 'CR_C1%d' % i
        out = '%s%d' % (out_prefix, i)
        pars.celdas_iguales(c0, c1, 'CR_F1')
        _cp(b, c, 'CR_T9', 'CR_F1')

        def igual():
            _cp(b, c, out, c0)
        pars.si('CR_F1', igual)

        def distinto():
            pars.menor(c0, c1, 'CR_F2')  # 1 si c1 mayor
            _cp(b, c, 'CR_T8', 'CR_F2')
            def diff_pos():
                _cp(b, c, 'CR_F3', c1)
                pars.restar('CR_F3', c0)
            def diff_neg():
                _cp(b, c, 'CR_F3', c0)
                pars.restar('CR_F3', c1)
            pars.si('CR_F2', diff_pos)
            pars.si_cero('CR_F2', diff_neg)
            _poner(pars, 'CR_F4', 0)
            _cp(b, c, 'CR_F5', 'CR_IN0')
            def mul():
                b.copy(c['CR_F3'], c['CR_F4'], c['T4'])
                b.sub(c['CR_F5'], 1)
            b.while_(c['CR_F5'], mul)
            _poner(pars, 'CR_F6', 0)
            b.set(c['CR_F7'], 1)
            def div():
                b.clear(c['CR_F7'])
                pars.menor('CR_F4', 'C255', 'CR_F8')
                def resta():
                    b.sub(c['CR_F4'], 255)
                    b.add(c['CR_F6'], 1)
                    b.set(c['CR_F7'], 1)
                pars.si_cero('CR_F8', resta)
            b.while_(c['CR_F7'], div)
            _cp(b, c, out, c0)
            # c1>=c0? (T8==1)
            _cp(b, c, 'CR_F2', 'CR_T8')
            def suma():
                b.copy(c['CR_F6'], c[out], c['T4'])
            pars.si('CR_F2', suma)
            def resta_b():
                pars.menor(out, 'CR_F6', 'CR_F8')
                _cp(b, c, 'CR_T9', 'CR_F8')
                def sat():
                    b.clear(c[out])
                pars.si('CR_F8', sat)
                _notp(pars, 'CR_T9', 'CR_F8')
                def normal():
                    b.sub_cell(c[out], c['CR_F6'], c['T4'])
                pars.si('CR_F8', normal)
            _cp(b, c, 'CR_F2', 'CR_T8')
            _notp(pars, 'CR_F2', 'CR_F8')
            pars.si('CR_F8', resta_b)
        _notp(pars, 'CR_T9', 'CR_F1')
        pars.si('CR_F1', distinto)


def _push(pars, val_name, tmp='CR_F10'):
    """Apila val_name en CR_ST0 (top); no apila si CR_SP>=8."""
    c = pars.c
    b = pars.b
    pars.menor('CR_SP', 'C8', 'CR_F11')
    def mete():
        for i in range(7, 0, -1):
            _cp(b, c, 'CR_ST%d' % i, 'CR_ST%d' % (i - 1))
        if val_name != 'CR_ST0':
            _cp(b, c, 'CR_ST0', val_name)
        b.add(c['CR_SP'], 1)
    pars.si('CR_F11', mete)


def _pop(pars):
    c = pars.c
    b = pars.b
    for i in range(0, 7):
        _cp(b, c, 'CR_ST%d' % i, 'CR_ST%d' % (i + 1))
    b.clear(c['CR_ST7'])
    pars.es_cero('CR_SP', 'CR_F11')
    def dec():
        b.sub(c['CR_SP'], 1)
    pars.si_cero('CR_F11', dec)


def _evaluar_type4(pars, alt_cell, out_prefix='CR_OUT'):
    c = pars.c
    b = pars.b
    for i in range(8):
        _poner(pars, 'CR_ST%d' % i, 0)
    _poner(pars, 'CR_SP', 0)
    # localizar stream
    pars.copiar('CR_FN', 'CR_T0')
    pars.scan_key('CR_T0', b'stream', b'endobj', 'CR_T1', 'CR_FOUND')
    def hay():
        # CR_T1 tras 'stream'; saltar CR/LF
        pars.leer_pdf('CR_T1', 'CR_C')
        pars.igual('CR_C', 13, 'CR_F1')
        _cp(b, c, 'CR_T8', 'CR_F1')
        def cr():
            b.add(c['CR_T1'], 1)
            pars.leer_pdf('CR_T1', 'CR_C')
            pars.igual('CR_C', 10, 'CR_F2')
            def lf():
                b.add(c['CR_T1'], 1)
            pars.si('CR_F2', lf)
        pars.si('CR_F1', cr)
        def no_cr():
            pars.igual('CR_C', 10, 'CR_F3')
            def lf():
                b.add(c['CR_T1'], 1)
            pars.si('CR_F3', lf)
        _notp(pars, 'CR_T8', 'CR_F1')
        pars.si('CR_F1', no_cr)
        _cp(b, c, 'CR_POS', 'CR_T1')
        # empujar CR_N entradas CR_IN0.. en orden
        for nval in (1, 2, 3, 4):
            pars.igual('CR_N', nval, 'CR_F1')
            def empuja(nval=nval):
                for k in range(nval):
                    _push(pars, 'CR_IN%d' % k)
            pars.si('CR_F1', empuja)

        _poner(pars, 'CR_CNT', 512)

        def probar(w, accion):
            def cuerpo():
                pars.copiar('CR_POS', 'CR_T2')
                pars.consumir_palabra('CR_T2', w, 'CR_OK')
                def ok():
                    pars.copiar('CR_T2', 'CR_POS')
                    _poner(pars, 'CR_FOUND', 1)
                    accion()
                pars.si('CR_OK', ok)
            pars.si_cero('CR_FOUND', cuerpo)

        def binaria(op):
            def accion():
                pars.menor('CR_SP', 'C2', 'CR_F1')  # sp<2
                def hace():
                    a = 'CR_ST1'
                    bcell = 'CR_ST0'
                    if op == 'add':
                        _poner(pars, 'CR_F2', 0)
                        b.copy(c[a], c['CR_F2'], c['T4'])
                        b.copy(c[bcell], c['CR_F2'], c['T4'])
                        pars.menor('C255', 'CR_F2', 'CR_F3')
                        def cap():
                            _poner(pars, 'CR_F2', 255)
                        pars.si('CR_F3', cap)
                        _cp(b, c, a, 'CR_F2')
                    elif op == 'sub':
                        pars.menor(a, bcell, 'CR_F3')
                        _cp(b, c, 'CR_F12', 'CR_F3')
                        def neg():
                            _poner(pars, a, 0)
                        pars.si('CR_F3', neg)
                        def pos():
                            b.sub_cell(c[a], c[bcell], c['T4'])
                        _cp(b, c, 'CR_F3', 'CR_F12')
                        pars.si_cero('CR_F3', pos)
                    elif op == 'mul':
                        _poner(pars, 'CR_F2', 0)
                        _cp(b, c, 'CR_F3', bcell)
                        def mul():
                            b.copy(c[a], c['CR_F2'], c['T4'])
                            b.sub(c['CR_F3'], 1)
                        b.while_(c['CR_F3'], mul)
                        _poner(pars, 'CR_F4', 0)
                        b.set(c['CR_F5'], 1)
                        def div():
                            b.clear(c['CR_F5'])
                            pars.menor('CR_F2', 'C255', 'CR_F6')
                            def resta():
                                b.sub(c['CR_F2'], 255)
                                b.add(c['CR_F4'], 1)
                                b.set(c['CR_F5'], 1)
                            pars.si_cero('CR_F6', resta)
                        b.while_(c['CR_F5'], div)
                        _cp(b, c, a, 'CR_F4')
                    elif op == 'div':
                        pars.es_cero(bcell, 'CR_F3')
                        _cp(b, c, 'CR_F12', 'CR_F3')
                        def cero():
                            _poner(pars, a, 0)
                        pars.si('CR_F3', cero)
                        def non():
                            # num = a * 255
                            _poner(pars, 'CR_F2', 0)
                            _cp(b, c, 'CR_F3', a)
                            def mul():
                                b.add(c['CR_F2'], 255)
                                b.sub(c['CR_F3'], 1)
                            b.while_(c['CR_F3'], mul)
                            _poner(pars, 'CR_F4', 0)
                            b.set(c['CR_F5'], 1)
                            def div():
                                b.clear(c['CR_F5'])
                                pars.menor('CR_F2', bcell, 'CR_F6')
                                def resta():
                                    b.sub_cell(c['CR_F2'], c[bcell], c['T4'])
                                    b.add(c['CR_F4'], 1)
                                    b.set(c['CR_F5'], 1)
                                pars.si_cero('CR_F6', resta)
                            b.while_(c['CR_F5'], div)
                            pars.menor('C255', 'CR_F4', 'CR_F6')
                            def cap():
                                _poner(pars, 'CR_F4', 255)
                            pars.si('CR_F6', cap)
                            _cp(b, c, a, 'CR_F4')
                        _cp(b, c, 'CR_F3', 'CR_F12')
                        pars.si_cero('CR_F3', non)
                    # shift down: ST0 <- ST1 (resultado), ST1<-ST2...
                    _cp(b, c, 'CR_ST0', 'CR_ST1')
                    for i in range(1, 7):
                        _cp(b, c, 'CR_ST%d' % i, 'CR_ST%d' % (i + 1))
                    b.clear(c['CR_ST7'])
                    b.sub(c['CR_SP'], 1)
                pars.si_cero('CR_F1', hace)
            return accion

        def paso():
            pars.menor('CR_POS', 'LEN', 'CR_F1')
            pars.si_cero('CR_F1', lambda: b.set(c['CR_CNT'], 1))
            pars.leer_pdf('CR_POS', 'CR_C')
            # numero?
            pars.igual('CR_C', 46, 'CR_F1')
            pars.igual('CR_C', 45, 'CR_F2')
            pars.igual('CR_C', 43, 'CR_F3')
            pars.menor('C47', 'CR_C', 'CR_F4')
            pars.menor('CR_C', 'C58', 'CR_F5')
            pars.y('CR_F4', 'CR_F5', 'CR_F4')
            pars.o('CR_F1', 'CR_F2', 'CR_F6')
            pars.o('CR_F6', 'CR_F3', 'CR_F6')
            pars.o('CR_F6', 'CR_F4', 'CR_F6')
            _cp(b, c, 'CR_F11', 'CR_F6')

            def num():
                pars.leer_num_fijo('CR_POS', 'CR_F7', 'CR_F8', 'CR_OK')
                def ok():
                    pars.fijo_a_byte_runtime('CR_F7', 'CR_F8', 'CR_F9')
                    _push(pars, 'CR_F9')
                pars.si('CR_OK', ok)
                pars.si_cero('CR_OK', lambda: b.add(c['CR_POS'], 1))
            pars.si('CR_F6', num)

            def no_num():
                # '{' no hace nada especial (letras avanzara 1)
                pars.igual('CR_C', 125, 'CR_F1')  # }
                def cierra():
                    b.add(c['CR_POS'], 1)
                    b.set(c['CR_CNT'], 1)
                pars.si('CR_F1', cierra)

                # palabras
                def letras():
                    _poner(pars, 'CR_FOUND', 0)
                    def pop():
                        pars.es_cero('CR_SP', 'CR_F1')
                        pars.si_cero('CR_F1', lambda: _pop(pars))
                    probar(b'pop', pop)
                    def exch():
                        pars.menor('CR_SP', 'C2', 'CR_F1')
                        def sw():
                            _cp(b, c, 'CR_F3', 'CR_ST0')
                            _cp(b, c, 'CR_ST0', 'CR_ST1')
                            _cp(b, c, 'CR_ST1', 'CR_F3')
                        pars.si_cero('CR_F1', sw)
                    probar(b'exch', exch)
                    def dup():
                        pars.es_cero('CR_SP', 'CR_F1')
                        def dp():
                            _push(pars, 'CR_ST0')
                        pars.si_cero('CR_F1', dp)
                    probar(b'dup', dup)
                    probar(b'add', binaria('add'))
                    probar(b'sub', binaria('sub'))
                    probar(b'mul', binaria('mul'))
                    probar(b'div', binaria('div'))
                    def neg():
                        pars.es_cero('CR_ST0', 'CR_F1')
                        def nz():
                            _poner(pars, 'CR_ST0', 0)
                        pars.si_cero('CR_F1', nz)
                    probar(b'neg', neg)
                    probar(b'abs', lambda: None)
                    def avanza():
                        b.add(c['CR_POS'], 1)
                    pars.si_cero('CR_FOUND', avanza)
                letras()
            _cp(b, c, 'CR_F6', 'CR_F11')
            _notp(pars, 'CR_F6', 'CR_F7')
            pars.si('CR_F7', no_num)
            b.sub(c['CR_CNT'], 1)
        b.while_(c['CR_CNT'], paso)
        # salidas segun alt
        pars.igual(alt_cell, 0, 'CR_F1')
        def g():
            _cp(b, c, out_prefix + '0', 'CR_ST0')
        pars.si('CR_F1', g)
        pars.igual(alt_cell, 1, 'CR_F1')
        def rg():
            _cp(b, c, out_prefix + '0', 'CR_ST2')
            _cp(b, c, out_prefix + '1', 'CR_ST1')
            _cp(b, c, out_prefix + '2', 'CR_ST0')
        pars.si('CR_F1', rg)
        pars.igual(alt_cell, 2, 'CR_F1')
        def ck():
            _cp(b, c, out_prefix + '0', 'CR_ST3')
            _cp(b, c, out_prefix + '1', 'CR_ST2')
            _cp(b, c, out_prefix + '2', 'CR_ST1')
            _cp(b, c, out_prefix + '3', 'CR_ST0')
        pars.si('CR_F1', ck)
    pars.si('CR_FOUND', hay)



LAB_W_BASE = 10_100
LAB_W_FIN = LAB_W_BASE + lab_bf.num_celdas()
assert LAB_W_FIN <= 10_200, (LAB_W_BASE, LAB_W_FIN)


def _lab_w(pars, usadas=None):
    """Celdas de trabajo dedicadas para lab_bf (no pisan RT_* del parser)."""
    b = pars.b
    W = {n: LAB_W_BASE + i for i, n in enumerate(lab_bf.NOMBRES)}
    for a in W.values():
        b.clear(a)
    return W


def _byte_a_q8(pars, src, out):
    """Byte 0..255 (componente ya escalado por el lexer) -> Q8.8 0..256."""
    c = pars.c
    b = pars.b
    _poner(pars, out, 0)
    _cp(b, c, out, src)
    pars.igual(out, 255, 'CR_F1')
    def max():
        _poner(pars, out, 256)
    pars.si('CR_F1', max)


def _comp_a_q8(pars, op_tuple, out):
    """Componente lexer (signo, entero, fraccion centesimas) -> Q8.8 0..256."""
    c = pars.c
    b = pars.b
    _poner(pars, out, 0)
    _raw_to(b, c, op_tuple[1], 'CR_F1')
    _poner(pars, 'CR_F2', 0)
    def mul_i():
        b.add(c['CR_F2'], 256)
        b.sub(c['CR_F1'], 1)
    b.while_(c['CR_F1'], mul_i)
    _cp(b, c, out, 'CR_F2')
    _raw_to(b, c, op_tuple[2], 'CR_F3')
    _poner(pars, 'CR_F4', 0)
    def mul_f():
        b.add(c['CR_F4'], 64)
        b.sub(c['CR_F3'], 1)
    b.while_(c['CR_F3'], mul_f)
    _poner(pars, 'CR_F5', 0)
    _poner(pars, 'CR_T0', 25)
    b.set(c['CR_F6'], 1)
    def div_f():
        b.clear(c['CR_F6'])
        pars.menor('CR_F4', 'CR_T0', 'CR_F7')
        def resta():
            b.sub(c['CR_F4'], 25)
            b.add(c['CR_F5'], 1)
            b.set(c['CR_F6'], 1)
        pars.si_cero('CR_F7', resta)
    b.while_(c['CR_F6'], div_f)
    b.copy(c['CR_F5'], c[out], c['T4'])
    _raw_to(b, c, op_tuple[0], 'CR_F8')
    def neg():
        _poner(pars, out, 0)
    pars.si('CR_F8', neg)
    pars.menor(out, 'C256', 'CR_F9')
    def cap():
        _poner(pars, out, 256)
    pars.si_cero('CR_F9', cap)


def _pow_q8(pars, W, x_cell, g_cell, out):
    """x^g en Q8.8 (x 0..256, g Q8.8): parte entera exacta, fraccion lineal."""
    c = pars.c
    b = pars.b
    lab_bf._shift_r(b, W, c[g_cell], c['CR_F1'], 8)   # gi
    _poner(pars, 'CR_F2', 0)
    _cp(b, c, 'CR_F2', g_cell)
    _poner(pars, 'CR_F3', 1)
    _cp(b, c, 'CR_F3', 'CR_F1')
    def quita_gi():
        b.sub(c['CR_F2'], 256)
        b.sub(c['CR_F3'], 1)
    b.while_(c['CR_F3'], quita_gi)              # CR_F2 = gf (0..255)
    _poner(pars, 'CR_F4', 256)                  # res = 1.0
    _cp(b, c, 'CR_F5', 'CR_F1')
    def paso_i():
        lab_bf._mul_shift(b, W, c['CR_F4'], c[x_cell], c['CR_F6'], 8)
        _poner(pars, 'CR_F4', 0)
        _cp(b, c, 'CR_F4', 'CR_F6')
        b.sub(c['CR_F5'], 1)
    b.while_(c['CR_F5'], paso_i)
    lab_bf._mul_shift(b, W, c['CR_F4'], c[x_cell], c['CR_F6'], 8)  # res2
    _poner(pars, 'CR_F7', 0)
    _cp(b, c, 'CR_F7', 'CR_F4')
    b.sub_cell(c['CR_F7'], c['CR_F6'], c['T4'])           # diff = res-res2
    lab_bf._mul_shift(b, W, c['CR_F7'], c['CR_F2'], c['CR_F8'], 8)  # corr
    _poner(pars, out, 0)
    _cp(b, c, out, 'CR_F4')
    def corrige():
        b.sub_cell(c[out], c['CR_F8'], c['T4'])
    # aunque gf=0, corr=0: restar siempre es seguro
    b.set(c['CR_F9'], 1)
    b.clear(c['CR_F9'])
    b.set(c['CR_F9'], 1)
    b.if_(c['CR_F9'], corrige)


def _aplicar_calgray(pars, comp_bytes, dst):
    c = pars.c
    b = pars.b
    _poner(pars, 'CR_C00', 256)
    pars.scan_key('CR_POS', b'/Gamma', b'endobj', 'CR_T1', 'CR_FOUND')
    def hay_gamma():
        _skip_ws(pars, 'CR_T1')
        pars.leer_num_fijo('CR_T1', 'CR_F1', 'CR_F2', 'CR_OK')
        def ok():
            _poner(pars, 'CR_C00', 0)
            _cp(b, c, 'CR_C00', 'CR_F2')
            _poner(pars, 'CR_F2', 0)
            # ignorar signo negativo
        pars.si('CR_OK', ok)
    pars.si('CR_FOUND', hay_gamma)
    # x byte -> Q8
    _poner(pars, 'CR_C01', 0)
    b.copy(comp_bytes[0], c['CR_C01'], c['T4'])
    pars.igual('CR_C01', 255, 'CR_F1')
    def maxx():
        _poner(pars, 'CR_C01', 256)
    pars.si('CR_F1', maxx)
    usadas = set(c[k] for k in (
        'CR_DESC', 'CR_POS', 'CR_FN', 'CR_ALT', 'CR_N', 'CR_FTYPE',
        'CR_FOUND', 'CR_OK', 'CR_C00', 'CR_C01') if k in c) | set(dst)
    W = _lab_w(pars, usadas)
    _pow_q8(pars, W, 'CR_C01', 'CR_C00', 'CR_C02')
    _poner(pars, 'CR_C03', 0)
    # pasar Q8 -> Q12 (<<4)
    b.clear(W['X12'])
    lab_bf._shift_l(b, W, c['CR_C02'], W['X12'], 4)
    lab_bf.emitir_lineal_a_rgb(b, W, W['X12'], dst[0], dst[1], dst[2])


def _aplicar_calrgb(pars, comp_bytes, dst):
    c = pars.c
    b = pars.b
    for k in ('CR_C00', 'CR_C01', 'CR_C02'):
        _poner(pars, k, 256)
    pars.scan_key('CR_POS', b'/Gamma', b'endobj', 'CR_T1', 'CR_FOUND')
    def hay_gamma():
        _skip_ws(pars, 'CR_T1')
        pars.leer_pdf('CR_T1', 'CR_C')
        pars.igual('CR_C', 91, 'CR_F1')
        def arr():
            b.add(c['CR_T1'], 1)
            for k in ('CR_C00', 'CR_C01', 'CR_C02'):
                _skip_ws(pars, 'CR_T1')
                pars.leer_num_fijo('CR_T1', 'CR_F1', 'CR_F2', 'CR_OK')
                def ok(k=k):
                    _poner(pars, k, 0)
                    _cp(b, c, k, 'CR_F2')
                pars.si('CR_OK', ok)
        pars.si('CR_F1', arr)
    pars.si('CR_FOUND', hay_gamma)
    # componentes byte -> Q8: r=comp[2], g=comp[1], b=comp[0]
    for dstc, srcc in (('CR_C10', comp_bytes[2]),
                       ('CR_C11', comp_bytes[1]),
                       ('CR_C12', comp_bytes[0])):
        _poner(pars, dstc, 0)
        b.copy(srcc, c[dstc], c['T4'])
        pars.igual(dstc, 255, 'CR_F1')
        def maxc(dstc=dstc):
            _poner(pars, dstc, 256)
        pars.si('CR_F1', maxc)
    usadas = set(c[k] for k in (
        'CR_DESC', 'CR_POS', 'CR_FN', 'CR_ALT', 'CR_N', 'CR_FTYPE',
        'CR_FOUND', 'CR_OK', 'CR_C00', 'CR_C01', 'CR_C02',
        'CR_C10', 'CR_C11', 'CR_C12') if k in c) | set(dst)
    W = _lab_w(pars, usadas)
    for xk, gk, dk in (('CR_C10', 'CR_C00', dst[0]),
                       ('CR_C11', 'CR_C01', dst[1]),
                       ('CR_C12', 'CR_C02', dst[2])):
        _pow_q8(pars, W, xk, gk, 'CR_C13')
        b.clear(W['X12'])
        lab_bf._shift_l(b, W, c['CR_C13'], W['X12'], 4)
        lab_bf.emitir_canal_lineal_a_rgb(b, W, W['X12'], dk)


def _aplicar_iccbased(pars, comp_bytes, dst):
    c = pars.c
    b = pars.b
    _resolver_funcion_pos(pars)
    _poner(pars, 'CR_N', 3)
    def hay_obj():
        pars.scan_key('CR_FN', b'/N', b'stream', 'CR_T1', 'CR_FOUND')
        def hay_n():
            _skip_ws(pars, 'CR_T1')
            pars.leer_entero('CR_T1', 'CR_N', 'CR_F2', decimales=False)
        pars.si('CR_FOUND', hay_n)
    pars.si('CR_OK', hay_obj)
    # /Alternate simple (nombre Device*/G/RGB/CMYK) si existe; si no, por /N
    _poner(pars, 'CR_ALT', 9)
    pars.scan_key('CR_FN', b'/Alternate', b'stream', 'CR_T1', 'CR_FOUND')
    def hay_alt():
        _cp(b, c, 'CR_POS', 'CR_T1')
        _parse_alt(pars, 'CR_ALT')
        # _parse_alt deja 1 por defecto si el valor no es nombre simple;
        # distinguir: si no se consumio un nombre Device*, se restaura 9.
    pars.si('CR_FOUND', hay_alt)
    # _parse_alt siempre ajusta CR_ALT a un 0/1/2; usar N como respaldo si
    # el alternativo no encaja con los componentes (p.ej. N=4 y alt=RGB).
    pars.igual('CR_N', 1, 'CR_F1')
    def n1():
        _poner(pars, 'CR_ALT', 0)
    pars.si('CR_F1', n1)
    # Aplicar fallback por N si ALT no definido o incoherente
    pars.igual('CR_N', 4, 'CR_F1')
    def n4():
        _poner(pars, 'CR_ALT', 2)
    pars.si('CR_F1', n4)
    pars.igual('CR_N', 3, 'CR_F1')
    def n3():
        _poner(pars, 'CR_ALT', 1)
    pars.si('CR_F1', n3)
    # Entradas segun N
    pars.igual('CR_ALT', 0, 'CR_F2')
    def alt_gray():
        _raw_to(b, c, comp_bytes[0], 'CR_OUT0')
    pars.si('CR_F2', alt_gray)
    pars.igual('CR_ALT', 1, 'CR_F2')
    def alt_rgb():
        _raw_to(b, c, comp_bytes[2], 'CR_OUT0')
        _raw_to(b, c, comp_bytes[1], 'CR_OUT1')
        _raw_to(b, c, comp_bytes[0], 'CR_OUT2') if False else None
        # Para RGB de 3 componentes en DeviceN el orden es [2],[1],[0]
        _raw_to(b, c, comp_bytes[0], 'CR_OUT2')
    pars.si('CR_F2', alt_rgb)
    pars.igual('CR_ALT', 2, 'CR_F2')
    def alt_cmyk():
        _raw_to(b, c, comp_bytes[3], 'CR_OUT0')
        _raw_to(b, c, comp_bytes[2], 'CR_OUT1')
        _raw_to(b, c, comp_bytes[1], 'CR_OUT2')
        _raw_to(b, c, comp_bytes[0], 'CR_OUT3')
    pars.si('CR_F2', alt_cmyk)
    _convertir_alt(pars, 'CR_ALT', dst)


def _leer_q8_pdf(pars, pos, out):
    c = pars.c
    b = pars.b
    _poner(pars, out, 0)
    _skip_ws(pars, pos)
    pars.leer_num_fijo(pos, 'CR_F1', 'CR_F2', 'CR_OK')
    def ok():
        _poner(pars, out, 0)
        _cp(b, c, out, 'CR_F2')
    pars.si('CR_OK', ok)


def _saltar_ws_arr(pars, pos):
    _skip_ws(pars, pos)


def _leer_array_q8(pars, pos, destinos, maxn, parar_en_corchete=True):
    """Lee hasta maxn numeros de un array PDF en pos; devuelve cuenta en CR_FOUND.

    Deja pos avanzada tras ']'. Los numeros se guardan en Q8.8 (0 si fallo).
    """
    c = pars.c
    b = pars.b
    for d in destinos:
        _poner(pars, d, 0)
    _poner(pars, 'CR_FOUND', 0)
    _skip_ws(pars, pos)
    pars.leer_pdf(pos, 'CR_C')
    pars.igual('CR_C', 91, 'CR_F1')
    def corchete():
        b.add(c[pos], 1)
        _poner(pars, 'CR_CNT', len(destinos))
        b.set(c['CR_N'], 1)
        _poner(pars, 'CR_FOUND', 0)
        for d in destinos:
            def paso(d=d):
                _skip_ws(pars, pos)
                pars.leer_pdf(pos, 'CR_C')
                pars.igual('CR_C', 93, 'CR_F1')
                def cierra():
                    b.clear(c['CR_N'])
                pars.si('CR_F1', cierra)
                def lee():
                    pars.leer_num_fijo(pos, 'CR_F1', 'CR_F2', 'CR_OK')
                    def ok():
                        _poner(pars, d, 0)
                        _cp(b, c, d, 'CR_F2')
                        b.add(c['CR_FOUND'], 1)
                    pars.si('CR_OK', ok)
                    pars.si_cero('CR_OK', lambda: b.add(c[pos], 1))
                pars.si_cero('CR_F1', lee)
            b.clear(c['CR_F11'])
            b.copy(c['CR_N'], c['CR_F11'], c['T4'])
            b.if_(c['CR_F11'], paso)
    pars.si('CR_F1', corchete)


def _seleccionar_funcion3(pars):
    """Localiza /Functions[indice=CR_N] en el diccionario Type3 (CR_FN).

    Deja en CR_FN la posicion del diccionario/objeto de la subfuncion y
    CR_OK=1 si la encontro.  Admite referencias indirectas `N G R` y
    diccionarios inline `<< ... >>`; maximo 8 subfunciones.
    """
    c = pars.c
    b = pars.b
    _poner(pars, 'CR_OK', 0)
    pars.scan_key('CR_FN', b'/Functions', b'endobj', 'CR_T1', 'CR_FOUND')
    def hay():
        _skip_ws(pars, 'CR_T1')
        pars.leer_pdf('CR_T1', 'CR_C')
        pars.igual('CR_C', 91, 'CR_F1')
        def arr():
            b.add(c['CR_T1'], 1)
            _poner(pars, 'CR_LM', 0)       # indice actual
            _poner(pars, 'CR_F10', 8)      # maximo intentos
            b.set(c['CR_F10'], 8)
            def paso():
                b.clear(c['CR_F10'])
                _poner(pars, 'CR_F1', 1)
                # si ya encontrado (CR_OK==1) detener
                pars.igual('CR_OK', 1, 'CR_F1')
                def buscar():
                    _skip_ws(pars, 'CR_T1')
                    pars.leer_pdf('CR_T1', 'CR_C')
                    pars.igual('CR_C', 93, 'CR_F1')
                    def fin():
                        b.clear(c['CR_F10'])
                    pars.si('CR_F1', fin)
                    def elem():
                        # token start en CR_T1 (skip_ws dejo pos en el token)
                        pars.resolver_objeto_pdf('CR_T1', 'CR_F2', 'CR_F3',
                                                 'CR_F4')
                        def ok():
                            # posicion objeto en CR_T5
                            _cp(b, c, 'CR_T5', 'CR_F2')
                            pars.igual('CR_F3', 0, 'CR_F1')
                            def ref():
                                pars.scan_key('CR_F2', b'obj', b'endobj',
                                              'CR_T7', 'CR_FOUND')
                                def found():
                                    _cp(b, c, 'CR_T5', 'CR_T7')
                                pars.si('CR_FOUND', found)
                            pars.si('CR_F1', ref)
                            pars.celdas_iguales('CR_LM', 'CR_N', 'CR_F1')
                            def es_el():
                                _cp(b, c, 'CR_FN', 'CR_T5')
                                _poner(pars, 'CR_OK', 1)
                            pars.si('CR_F1', es_el)
                            # avanzar CR_T1 al siguiente elemento si no elegido
                            pars.igual('CR_F3', 0, 'CR_F1')
                            def av_ref():
                                _skip_token(pars, 'CR_T1')
                                _skip_token(pars, 'CR_T1')
                                _skip_token(pars, 'CR_T1')
                            pars.si('CR_F1', av_ref)
                            pars.igual('CR_F3', 1, 'CR_F1')
                            def av_inline():
                                _skip_ws(pars, 'CR_T1')
                                pars.leer_pdf('CR_T1', 'CR_C')
                                pars.igual('CR_C', 60, 'CR_F1')
                                def dict_():
                                    pars.scan_key('CR_T1', b'>>', b'endobj',
                                                  'CR_T7', 'CR_FOUND')
                                    def f():
                                        _cp(b, c, 'CR_T1', 'CR_T7')
                                    pars.si('CR_FOUND', f)
                                pars.si('CR_F1', dict_)
                                pars.igual('CR_C', 91, 'CR_F1')
                                def array_():
                                    pars.scan_key('CR_T1', b']', b'endobj',
                                                  'CR_T7', 'CR_FOUND')
                                    def f():
                                        _cp(b, c, 'CR_T1', 'CR_T7')
                                    pars.si('CR_FOUND', f)
                                pars.si('CR_F1', array_)
                                pars.igual('CR_C', 60, 'CR_F1')
                                pars.igual('CR_C', 91, 'CR_F2')
                                pars.o('CR_F1', 'CR_F2', 'CR_F1')
                                def simple():
                                    _skip_token(pars, 'CR_T1')
                                pars.si_cero('CR_F1', simple)
                            pars.si('CR_F1', av_inline)
                            b.add(c['CR_LM'], 1)
                            b.set(c['CR_F10'], 1)
                        pars.si('CR_F4', ok)
                        b.clear(c['CR_F4'])
                    pars.si_cero('CR_F1', elem)
                pars.si_cero('CR_F1', buscar)
            b.while_(c['CR_F10'], paso)
        pars.si('CR_F1', arr)
    pars.si('CR_FOUND', hay)


def _evaluar_type3(pars, alt_cell, out_prefix='CR_OUT'):
    """FunctionType 3 (stitching) en runtime: Bounds/Encode/Functions."""
    c = pars.c
    b = pars.b
    for i in range(4):
        _poner(pars, out_prefix + str(i), 0)
    # leer Bounds en CR_T2..CR_T4 (hasta 3) y Encode en CR_C00..3/CR_C10..3
    _cp(b, c, 'CR_AS', 'CR_FN')
    _poner(pars, 'CR_FN', 0)
    # Bounds
    pars.scan_key('CR_AS', b'/Bounds', b'endobj', 'CR_T1', 'CR_FOUND')
    _poner(pars, 'CR_N', 0)
    def hay_bounds():
        _leer_array_q8(pars, 'CR_T1', ['CR_T2', 'CR_T3', 'CR_T4'],
                       3, True)
        _poner(pars, 'CR_N', 0)
        _cp(b, c, 'CR_N', 'CR_FOUND')
    pars.si('CR_FOUND', hay_bounds)
    # guardar numero de bounds en CR_SP (no usado por subtipos)
    _cp(b, c, 'CR_SP', 'CR_N')
    # Encode (4 pares max)
    pars.scan_key('CR_AS', b'/Encode', b'endobj', 'CR_T1', 'CR_FOUND')
    _poner(pars, 'CR_CNT', 0)
    def hay_enc():
        _leer_array_q8(pars, 'CR_T1',
                       ['CR_C00', 'CR_C10', 'CR_C01', 'CR_C11',
                        'CR_C02', 'CR_C12', 'CR_C03', 'CR_C13'],
                       8, True)
        _poner(pars, 'CR_CNT', 0)
    pars.si('CR_FOUND', hay_enc)
    # Numero de subfunciones = pares de Encode / 2; si no hay Encode, usar bounds+1
    # Aqui CNT no se conto en _leer_array_q8 con 8 destinos: contamos parejas
    # presentes (no vacias) aproximando por Bounds+1.
    # x = CR_IN0 byte -> Q8
    _poner(pars, 'CR_F6', 0)
    _cp(b, c, 'CR_F6', 'CR_IN0')
    pars.igual('CR_F6', 255, 'CR_F1')
    def maxx():
        _poner(pars, 'CR_F6', 256)
    pars.si('CR_F1', maxx)
    # sel = numero de bounds <= xq
    _poner(pars, 'CR_F7', 0)  # sel
    for bcell in ('CR_T2', 'CR_T3', 'CR_T4'):
        # si hay al menos este bound (indice < CR_SP)
        idx_actual = int(bcell[-1]) - 2  # T2->0,T3->1,T4->2
        pars.menor(str(idx_actual), 'CR_SP', 'CR_F1') if False else None
        _poner(pars, 'CR_F1', idx_actual)
        pars.menor('CR_F1', 'CR_SP', 'CR_F2')
        def mira(bcell=bcell):
            _cp(b, c, 'CR_F3', 'CR_F6')  # xq
            pars.menor(bcell, 'CR_F3', 'CR_F4')  # bound < xq
            _poner(pars, 'CR_F2', 0)
            pars.igual('CR_F2', 0, 'CR_F5')
            # si bound <= xq => bound < xq+1
            _cp(b, c, 'CR_F2', bcell)
            b.add(c['CR_F2'], 1)
            pars.menor('CR_F2', 'CR_F3', 'CR_F4')  # bound+1 < xq? no
            # usar xq >= bound: bound <= xq <=> NOT (xq < bound)
            pars.menor('CR_F3', bcell, 'CR_F4')
            pars.no('CR_F4', 'CR_F5')
            def inc():
                b.add(c['CR_F7'], 1)
            pars.si('CR_F5', inc)
        pars.si('CR_F2', mira)
    # indice sel en CR_F7; guardar en CR_N
    _cp(b, c, 'CR_N', 'CR_F7')
    # lo / hi bounds segun sel y numero de bounds CR_SP
    _poner(pars, 'CR_F3', 0)   # lo
    _poner(pars, 'CR_F4', 256) # hi
    _poner(pars, 'CR_F1', 0)
    pars.menor('CR_F1', 'CR_SP', 'CR_F2')  # hay bounds[0]
    def hay_b0():
        _cp(b, c, 'CR_F4', 'CR_T2')
        pars.igual('CR_F7', 0, 'CR_F1')
        def no_s0():
            _cp(b, c, 'CR_F3', 'CR_T2')
            _poner(pars, 'CR_F1', 1)
            pars.menor('CR_F1', 'CR_SP', 'CR_F2')  # hay bounds[1]
            def hay_b1():
                _cp(b, c, 'CR_F4', 'CR_T3')
                pars.igual('CR_F7', 1, 'CR_F1')
                def no_s1():
                    _cp(b, c, 'CR_F3', 'CR_T3')
                    _poner(pars, 'CR_F1', 2)
                    pars.menor('CR_F1', 'CR_SP', 'CR_F2')  # hay bounds[2]
                    def hay_b2():
                        _cp(b, c, 'CR_F4', 'CR_T4')
                        pars.igual('CR_F7', 2, 'CR_F1')
                        def no_s2():
                            _cp(b, c, 'CR_F3', 'CR_T4')
                            _poner(pars, 'CR_F4', 256)
                        pars.si_cero('CR_F1', no_s2)
                    pars.si('CR_F2', hay_b2)
                    pars.es_cero('CR_F2', 'CR_F1')
                    def sin_b2():
                        _poner(pars, 'CR_F4', 256)
                    pars.si('CR_F1', sin_b2)
                pars.si_cero('CR_F1', no_s1)
            pars.si('CR_F2', hay_b1)
            pars.es_cero('CR_F2', 'CR_F1')
            def sin_b1():
                _poner(pars, 'CR_F4', 256)
            pars.si('CR_F1', sin_b1)
        pars.si_cero('CR_F1', no_s0)
    pars.si('CR_F2', hay_b0)
    # Encode pair segun sel
    _poner(pars, 'CR_BS', 0)   # e0
    _poner(pars, 'CR_BM', 256) # e1
    # copiar pares: usar comparaciones de sel
    pares = (('CR_C00', 'CR_C10'), ('CR_C01', 'CR_C11'),
             ('CR_C02', 'CR_C12'), ('CR_C03', 'CR_C13'))
    for idx, (e0, e1) in enumerate(pares):
        pars.igual('CR_F7', idx, 'CR_F1')
        def pon(e0=e0, e1=e1):
            _cp(b, c, 'CR_BS', e0)
            _cp(b, c, 'CR_BM', e1)
        pars.si('CR_F1', pon)
    # x' = e0 + (xq-lo)*(e1-e0)/(hi-lo) en Q8; clamp
    _cp(b, c, 'CR_F9', 'CR_F6')
    _poner(pars, 'CR_F10', 1)
    pars.menor('CR_F9', 'CR_F3', 'CR_F1') # x<lo
    def menos_lo():
        _poner(pars, 'CR_F9', 0)
    pars.si_cero('CR_F1', lambda: None)
    # xq = max(xq, lo)
    _cp(b, c, 'CR_F10', 'CR_F3')
    pars.menor('CR_F6', 'CR_F3', 'CR_F1')
    def clamp_lo():
        _cp(b, c, 'CR_F9', 'CR_F3')
    pars.si('CR_F1', clamp_lo)
    # diff = e1-e0
    _poner(pars, 'CR_F1', 0)
    _cp(b, c, 'CR_F1', 'CR_BM')
    b.sub_cell(c['CR_F1'], c['CR_BS'], c['T4'])
    # dx = x'-lo
    _poner(pars, 'CR_F2', 0)
    _cp(b, c, 'CR_F2', 'CR_F9')
    b.sub_cell(c['CR_F2'], c['CR_F3'], c['T4'])
    # num = dx * diff (Q8*Q8 >>8)
    _poner(pars, 'CR_F11', 0)  # producto entero sin >>8 (dx*diff)
    _poner(pars, 'CR_F12', 1)
    _cp(b, c, 'CR_F12', 'CR_F1')
    def mul_dx():
        b.copy(c['CR_F2'], c['CR_F11'], c['T4'])
        b.sub(c['CR_F12'], 1)
    b.while_(c['CR_F12'], mul_dx)
    # denominador = hi-lo ; producto en Q8*Q8; dividir: value = dx*diff/(hi-lo) >>8
    _poner(pars, 'CR_F12', 0)
    _cp(b, c, 'CR_F12', 'CR_F4')
    b.sub_cell(c['CR_F12'], c['CR_F3'], c['T4'])
    _poner(pars, 'CR_F1', 0)
    _poner(pars, 'CR_F2', 1)
    _poner(pars, 'CR_C', 0)
    # division entera: F11 / F12 -> F1, con F2 flag; si F12=0 -> 0
    pars.es_cero('CR_F12', 'CR_F1')
    def div_num():
        _poner(pars, 'CR_F2', 1)
        _poner(pars, 'CR_T0', 0)
        b.set(c['CR_C'], 1)
        def paso():
            b.clear(c['CR_C'])
            pars.menor('CR_F11', 'CR_F12', 'CR_F5')
            def resta():
                b.sub_cell(c['CR_F11'], c['CR_F12'], c['T4'])
                b.add(c['CR_T0'], 1)
                b.set(c['CR_C'], 1)
            pars.si_cero('CR_F5', resta)
        b.while_(c['CR_C'], paso)
        _poner(pars, 'CR_F1', 0)
        _cp(b, c, 'CR_F1', 'CR_T0')
    pars.si_cero('CR_F1', div_num)
    # F1 = dx*diff/(hi-lo) en Q8*?  (dx,diff Q8 -> product Q16 / Q8 = Q8)
    # x' = e0 + F1
    _poner(pars, 'CR_F9', 0)
    _cp(b, c, 'CR_F9', 'CR_BS')
    def suma_e():
        b.copy(c['CR_F1'], c['CR_F9'], c['T4'])
    # siempre sumar F1
    b.copy(c['CR_F1'], c['CR_F9'], c['T4'])
    # pasar Q8 a byte 0..255 (Q8*255/256 approx: si ==256 ->255)
    pars.igual('CR_F9', 256, 'CR_F1')
    def cap256():
        _poner(pars, 'CR_F9', 255)
    pars.si('CR_F1', cap256)
    pars.menor('C255', 'CR_F9', 'CR_F1')
    def cap255():
        _poner(pars, 'CR_F9', 255)
    pars.si('CR_F1', cap255)
    _cp(b, c, 'CR_IN0', 'CR_F9')
    # localizar funcion sel -> CR_FN (despues de codificar; puede usar CR_F*)
    _cp(b, c, 'CR_FN', 'CR_AS')
    _seleccionar_funcion3(pars)
    _evaluar_subfuncion_simple(pars, alt_cell, out_prefix)



def _evaluar_subfuncion_simple(pars, alt_cell, out_prefix='CR_OUT'):
    """Dispatch para subfunciones de un Type3 (evita recursion de Type3)."""
    c = pars.c
    b = pars.b
    for i in range(4):
        _poner(pars, out_prefix + str(i), 0)
    _cp(b, c, 'CR_AS', 'CR_FTYPE')
    pars.copiar('CR_FN', 'CR_T0')
    pars.scan_key('CR_T0', b'/FunctionType', b'endobj', 'CR_T1', 'CR_FOUND')
    _poner(pars, 'CR_FTYPE', 0)
    def hay():
        _skip_ws(pars, 'CR_T1')
        pars.leer_entero('CR_T1', 'CR_FTYPE', 'CR_OK', decimales=False)
    pars.si('CR_FOUND', hay)
    pars.igual('CR_FTYPE', 0, 'CR_F1')
    pars.si('CR_F1', lambda: _evaluar_type0(pars, alt_cell, out_prefix))
    pars.igual('CR_FTYPE', 2, 'CR_F1')
    pars.si('CR_F1', lambda: _evaluar_type2(pars, alt_cell, out_prefix))
    pars.igual('CR_FTYPE', 4, 'CR_F1')
    pars.si('CR_F1', lambda: _evaluar_type4(pars, alt_cell, out_prefix))
    _cp(b, c, 'CR_FTYPE', 'CR_AS')


def _evaluar_type0(pars, alt_cell, out_prefix='CR_OUT'):
    """FunctionType 0 (muestreo 1D, BitsPerSample 8/16, datos crudos).

    Soporta interpolacion lineal entre muestras consecutivas; para DeviceN
    de varias entradas usa solo la primera componente (limitacion documentada).
    """
    c = pars.c
    b = pars.b
    for i in range(4):
        _poner(pars, out_prefix + str(i), 0)
    pars.scan_key('CR_FN', b'stream', b'endobj', 'CR_T1', 'CR_FOUND')
    _poner(pars, 'CR_OK', 0)
    def hay_stream():
        # Size[0]
        _poner(pars, 'CR_N', 2)
        pars.scan_key('CR_FN', b'/Size', b'stream', 'CR_T2', 'CR_OK')
        def hay_size():
            _skip_ws(pars, 'CR_T2')
            pars.leer_pdf('CR_T2', 'CR_C')
            pars.igual('CR_C', 91, 'CR_F1')
            def arr():
                b.add(c['CR_T2'], 1)
                _skip_ws(pars, 'CR_T2')
                pars.leer_entero('CR_T2', 'CR_N', 'CR_F2', decimales=False)
                pars.menor('CR_N', 'C2', 'CR_F3')
                def cap2():
                    _poner(pars, 'CR_N', 2)
                pars.si('CR_F3', cap2)
                _poner(pars, 'CR_T0', 4096)
                pars.menor('CR_T0', 'CR_N', 'CR_F3')
                def capmax():
                    _poner(pars, 'CR_N', 4096)
                pars.si('CR_F3', capmax)
            pars.si('CR_F1', arr)
        pars.si('CR_OK', hay_size)
        # BitsPerSample
        _poner(pars, 'CR_CNT', 8)
        pars.scan_key('CR_FN', b'/BitsPerSample', b'stream', 'CR_T2',
                      'CR_OK')
        def hay_bits():
            _skip_ws(pars, 'CR_T2')
            pars.leer_entero('CR_T2', 'CR_CNT', 'CR_F2', decimales=False)
        pars.si('CR_OK', hay_bits)
        # datos tras 'stream' + CR/LF (re-escanear: CR_T1 se movio con Bits)
        pars.scan_key('CR_FN', b'stream', b'endobj', 'CR_T1', 'CR_FOUND')
        pars.leer_pdf('CR_T1', 'CR_C')
        pars.igual('CR_C', 13, 'CR_F1')
        def cr():
            b.add(c['CR_T1'], 1)
            pars.leer_pdf('CR_T1', 'CR_C')
            pars.igual('CR_C', 10, 'CR_F2')
            def lf():
                b.add(c['CR_T1'], 1)
            pars.si('CR_F2', lf)
        pars.si('CR_F1', cr)
        pars.igual('CR_C', 10, 'CR_F3')
        def lf2():
            b.add(c['CR_T1'], 1)
        pars.si('CR_F3', lf2)
        # nout segun alt: 1 Gray, 4 CMYK, 3 RGB
        _poner(pars, 'CR_LS', 3)
        pars.igual('CR_ALT', 0, 'CR_F1')
        def og():
            _poner(pars, 'CR_LS', 1)
        pars.si('CR_F1', og)
        pars.igual('CR_ALT', 2, 'CR_F1')
        def oc():
            _poner(pars, 'CR_LS', 4)
        pars.si('CR_F1', oc)
        # x = CR_IN0 byte (0..255)
        # p = x*(Size-1)
        _poner(pars, 'CR_F2', 0)
        _poner(pars, 'CR_F3', 1)
        _cp(b, c, 'CR_F3', 'CR_N')
        b.sub(c['CR_F3'], 1)
        def mul_p():
            b.copy(c['CR_IN0'], c['CR_F2'], c['T4'])
            b.sub(c['CR_F3'], 1)
        b.while_(c['CR_F3'], mul_p)
        # idx = p // 255 -> F4, rem -> F5
        _poner(pars, 'CR_F4', 0)
        _cp(b, c, 'CR_F5', 'CR_F2')
        b.set(c['CR_F6'], 1)
        def div_idx():
            b.clear(c['CR_F6'])
            pars.menor('CR_F5', 'C255', 'CR_F7')
            def resta():
                b.sub(c['CR_F5'], 255)
                b.add(c['CR_F4'], 1)
                b.set(c['CR_F6'], 1)
            pars.si_cero('CR_F7', resta)
        b.while_(c['CR_F6'], div_idx)
        # limitar idx a Size-2 (rem=255 para conservar muestra final)
        _cp(b, c, 'CR_F7', 'CR_N')
        b.sub(c['CR_F7'], 1)
        pars.menor('CR_F7', 'CR_F4', 'CR_F8')
        def capidx():
            _cp(b, c, 'CR_F4', 'CR_F7')
            _poner(pars, 'CR_F5', 255)
        pars.si('CR_F8', capidx)
        # stride = nout * bytes (1 o 2)
        _poner(pars, 'CR_F6', 1)  # bytes por muestra
        pars.igual('CR_CNT', 16, 'CR_F7')
        def b2():
            _poner(pars, 'CR_F6', 2)
        pars.si('CR_F7', b2)
        # stride = F6 * nout en F7
        _poner(pars, 'CR_F7', 0)
        _poner(pars, 'CR_F8', 1)
        _cp(b, c, 'CR_F8', 'CR_LS')
        def mul_stride():
            b.copy(c['CR_F6'], c['CR_F7'], c['T4'])
            b.sub(c['CR_F8'], 1)
        b.while_(c['CR_F8'], mul_stride)
        # para cada canal ci
        for ci in range(4):
            _poner(pars, 'CR_F9', ci)
            pars.menor('CR_F9', 'CR_LS', 'CR_F1')
            def canal(ci=ci):
                # offset base = idx*stride + ci*bytes
                _poner(pars, 'CR_F10', 0)
                _poner(pars, 'CR_F11', 1)
                _cp(b, c, 'CR_F11', 'CR_F4')
                def mul_off():
                    b.copy(c['CR_F7'], c['CR_F10'], c['T4'])
                    b.sub(c['CR_F11'], 1)
                b.while_(c['CR_F11'], mul_off)
                for _ in range(ci):
                    b.copy(c['CR_F6'], c['CR_F10'], c['T4'])
                def lee_muestra(extra_stride, dest_cell):
                    _cp(b, c, 'CR_POS', 'CR_T1')
                    def avanza():
                        b.add(c['CR_POS'], 1)
                    # sumar offset F10 veces? usar b.copy no repite: usar celda F12 contador? 
                    # offset se suma con bucle
                    _poner(pars, 'CR_F12', 0)
                    _cp(b, c, 'CR_F12', 'CR_F10')
                    def av():
                        b.add(c['CR_POS'], 1)
                        b.sub(c['CR_F12'], 1)
                    b.while_(c['CR_F12'], av)
                    if extra_stride:
                        _cp(b, c, 'CR_F12', 'CR_F7')
                        def av2():
                            b.add(c['CR_POS'], 1)
                            b.sub(c['CR_F12'], 1)
                        b.while_(c['CR_F12'], av2)
                    _poner(pars, dest_cell, 0)
                    # leer byte (o 2)
                    pars.leer_pdf('CR_POS', 'CR_C')
                    _cp(b, c, dest_cell, 'CR_C')
                    pars.igual('CR_CNT', 16, 'CR_F12')
                    def dos():
                        _poner(pars, 'CR_T0', 0)
                        _cp(b, c, 'CR_T0', 'CR_C')  # high
                        b.add(c['CR_POS'], 1)
                        pars.leer_pdf('CR_POS', 'CR_C')
                        # (high<<8 + low)>>8 = high (aproximacion; ignorar low)
                        _cp(b, c, dest_cell, 'CR_T0')
                    pars.si('CR_F12', dos)
                # s0 -> CR_F8? usar CR_T2, s1 CR_T3
                lee_muestra(0, 'CR_T2')
                lee_muestra(1, 'CR_T3')
                # interpolar con rem CR_F5 (0..255)
                pars.menor('CR_T2', 'CR_T3', 'CR_F12')
                _cp(b, c, 'CR_T4', 'CR_T2')
                _cp(b, c, 'CR_T5', 'CR_T3')
                def s1_may():
                    # diff=T3-T2 -> F12? usar CR_T6
                    _poner(pars, 'CR_T6', 0)
                    _cp(b, c, 'CR_T6', 'CR_T3')
                    b.sub_cell(c['CR_T6'], c['CR_T2'], c['T4'])
                    # prod = diff*rem
                    _poner(pars, 'CR_T7', 0)
                    _poner(pars, 'CR_T8', 1)
                    _cp(b, c, 'CR_T8', 'CR_F5')
                    def mp():
                        b.copy(c['CR_T6'], c['CR_T7'], c['T4'])
                        b.sub(c['CR_T8'], 1)
                    b.while_(c['CR_T8'], mp)
                    # /255 -> T9
                    _poner(pars, 'CR_T9', 0)
                    b.set(c['CR_F9'], 1)
                    def dv():
                        b.clear(c['CR_F9'])
                        pars.menor('CR_T7', 'C255', 'CR_F11')
                        def rr():
                            b.sub(c['CR_T7'], 255)
                            b.add(c['CR_T9'], 1)
                            b.set(c['CR_F9'], 1)
                        pars.si_cero('CR_F11', rr)
                    b.while_(c['CR_F9'], dv)
                    _poner(pars, out_prefix + str(ci), 0)
                    _cp(b, c, out_prefix + str(ci), 'CR_T2')
                    b.copy(c['CR_T9'], c[out_prefix + str(ci)], c['T4'])
                pars.si('CR_F12', s1_may)
                pars.menor('CR_T3', 'CR_T2', 'CR_F12')
                def s0_may():
                    _poner(pars, 'CR_T6', 0)
                    _cp(b, c, 'CR_T6', 'CR_T2')
                    b.sub_cell(c['CR_T6'], c['CR_T3'], c['T4'])
                    _poner(pars, 'CR_T7', 0)
                    _poner(pars, 'CR_T8', 1)
                    _cp(b, c, 'CR_T8', 'CR_F5')
                    def mp():
                        b.copy(c['CR_T6'], c['CR_T7'], c['T4'])
                        b.sub(c['CR_T8'], 1)
                    b.while_(c['CR_T8'], mp)
                    _poner(pars, 'CR_T9', 0)
                    b.set(c['CR_F9'], 1)
                    def dv():
                        b.clear(c['CR_F9'])
                        pars.menor('CR_T7', 'C255', 'CR_F11')
                        def rr():
                            b.sub(c['CR_T7'], 255)
                            b.add(c['CR_T9'], 1)
                            b.set(c['CR_F9'], 1)
                        pars.si_cero('CR_F11', rr)
                    b.while_(c['CR_F9'], dv)
                    _poner(pars, out_prefix + str(ci), 0)
                    _cp(b, c, out_prefix + str(ci), 'CR_T2')
                    def rst():
                        b.sub(c[out_prefix + str(ci)], 1)
                        b.sub(c['CR_T9'], 1)
                    b.while_(c['CR_T9'], rst)
                pars.si('CR_F12', s0_may)
                pars.celdas_iguales('CR_T2', 'CR_T3', 'CR_F12')
                def igual():
                    _poner(pars, out_prefix + str(ci), 0)
                    _cp(b, c, out_prefix + str(ci), 'CR_T2')
                pars.si('CR_F12', igual)
            pars.si('CR_F1', canal)
    pars.si('CR_FOUND', hay_stream)


def _evaluar_funcion(pars, alt_cell, out_prefix='CR_OUT'):
    c = pars.c
    b = pars.b
    for i in range(4):
        _poner(pars, out_prefix + str(i), 0)
    pars.copiar('CR_FN', 'CR_T0')
    pars.scan_key('CR_T0', b'/FunctionType', b'endobj', 'CR_T1', 'CR_FOUND')
    _poner(pars, 'CR_FTYPE', 0)
    def hay():
        _skip_ws(pars, 'CR_T1')
        pars.leer_entero('CR_T1', 'CR_FTYPE', 'CR_OK', decimales=False)
    pars.si('CR_FOUND', hay)
    pars.igual('CR_FTYPE', 0, 'CR_F1')
    pars.si('CR_F1', lambda: _evaluar_type0(pars, alt_cell, out_prefix))
    pars.igual('CR_FTYPE', 2, 'CR_F1')
    pars.si('CR_F1', lambda: _evaluar_type2(pars, alt_cell, out_prefix))
    pars.igual('CR_FTYPE', 3, 'CR_F1')
    pars.si('CR_F1', lambda: _evaluar_type3(pars, alt_cell, out_prefix))
    pars.igual('CR_FTYPE', 4, 'CR_F1')
    pars.si('CR_F1', lambda: _evaluar_type4(pars, alt_cell, out_prefix))


def _resolver_funcion_pos(pars):
    """Resuelve el token tintTransform en CR_POS -> posicion en CR_FN."""
    c = pars.c
    b = pars.b
    _poner(pars, 'CR_FN', 0)
    _poner(pars, 'CR_OK', 0)
    pars.resolver_objeto_pdf('CR_POS', 'CR_FN', 'CR_F1', 'CR_OK')
    def ok():
        pars.igual('CR_F1', 0, 'CR_F2')
        def ref():
            pars.scan_key('CR_FN', b'obj', b'endobj', 'CR_F2', 'CR_FOUND')
            def found():
                pars.copiar('CR_F2', 'CR_FN')
            pars.si('CR_FOUND', found)
        pars.si('CR_F2', ref)
    pars.si('CR_OK', ok)


def _cargar_entradas(pars, ncell, comp_bytes):
    c = pars.c
    b = pars.b
    for i in range(4):
        _poner(pars, 'CR_IN%d' % i, 0)
    for nval in (1, 2, 3, 4):
        pars.igual(ncell, nval, 'CR_F1')
        def rama(nval=nval):
            for i in range(nval):
                raw = comp_bytes[nval - 1 - i]
                _raw_to(b, c, raw, 'CR_IN%d' % i)
        pars.si('CR_F1', rama)


def _aplicar_lab(pars, raw_ops, dst):
    c = pars.c
    b = pars.b
    # operandos N0..N3; Lab usa 3: L=N2, a=N1, b=N0
    def q8(op_tuple, s_cell, m_cell):
        s_addr, i_addr, f_addr = op_tuple
        _raw_to(b, c, s_addr, s_cell)
        _poner(pars, m_cell, 0)
        _raw_to(b, c, i_addr, 'CR_F1')
        b.set(c['CR_F2'], 1)
        def mul_i():
            b.add(c[m_cell], 256)
            b.sub(c['CR_F1'], 1)
        b.while_(c['CR_F1'], mul_i)
        # fraccion * 64 / 25 (FVAL en centesimas)
        _raw_to(b, c, f_addr, 'CR_F3')
        _poner(pars, 'CR_F4', 0)
        def mul_f():
            b.add(c['CR_F4'], 64)
            b.sub(c['CR_F3'], 1)
        b.while_(c['CR_F3'], mul_f)
        _poner(pars, 'CR_F5', 0)
        _poner(pars, 'CR_T0', 25)
        b.set(c['CR_F6'], 1)
        def div_f():
            b.clear(c['CR_F6'])
            pars.menor('CR_F4', 'CR_T0', 'CR_F7')
            def resta():
                b.sub(c['CR_F4'], 25)
                b.add(c['CR_F5'], 1)
                b.set(c['CR_F6'], 1)
            pars.si_cero('CR_F7', resta)
        b.while_(c['CR_F6'], div_f)
        b.copy(c['CR_F5'], c[m_cell], c['T4'])

    q8(raw_ops[2], 'CR_LS', 'CR_LM')
    q8(raw_ops[1], 'CR_AS', 'CR_AM')
    q8(raw_ops[0], 'CR_BS', 'CR_BM')
    # celdas de trabajo dedicadas (no dependen del orden de pars.c)
    usadas = set(c[k] for k in ('CR_LS', 'CR_LM', 'CR_AS', 'CR_AM',
                                'CR_BS', 'CR_BM'))
    W = _lab_w(pars, usadas)
    lab_bf.emitir_lab_a_rgb(b, W, c['CR_LS'], c['CR_LM'],
                            c['CR_AS'], c['CR_AM'],
                            c['CR_BS'], c['CR_BM'],
                            c['CR_T0'], c['CR_T0'], c['CR_T0'],
                            dst[0], dst[1], dst[2])


def aplicar_colorspace_runtime(pars, desc_addr, comp_bytes, raw_ops, dst):
    """Resuelve el espacio en desc_addr y escribe RGB en dst=(r,g,b)."""
    c = pars.c
    b = pars.b
    for d in dst:
        b.clear(d)
    _raw_to(b, c, desc_addr, 'CR_DESC')
    _cp(b, c, 'CR_POS', 'CR_DESC')
    _poner(pars, 'CR_KIND', 9)
    _skip_ws(pars)
    _leer_byte(pars)
    pars.igual('CR_C', 47, 'CR_F1')

    directas = ((b'DeviceGray', 0), (b'DeviceRGB', 1), (b'DeviceCMYK', 2),
                (b'G', 0), (b'RGB', 1), (b'CMYK', 2), (b'Pattern', 7))
    arrays = ((b'Indexed', 3), (b'Separation', 4), (b'DeviceN', 5),
              (b'Lab', 6), (b'CalGray', 8), (b'CalRGB', 9),
              (b'ICCBased', 10), (b'I', 3), (b'Pattern', 7))

    def barra():
        b.add(c['CR_POS'], 1)
        _nombre_actual(pars, directas)
    pars.si('CR_F1', barra)
    pars.igual('CR_C', 91, 'CR_F1')

    def corchete():
        b.add(c['CR_POS'], 1)
        _skip_ws(pars)
        _leer_byte(pars)
        pars.igual('CR_C', 47, 'CR_F2')
        def slash():
            b.add(c['CR_POS'], 1)
            _nombre_actual(pars, arrays)
        pars.si('CR_F2', slash)
    pars.si('CR_F1', corchete)

    # ramas por CR_KIND
    def rama(k, fn):
        pars.igual('CR_KIND', k, 'CR_F1')
        pars.si('CR_F1', fn)

    # directos
    def d_gray():
        _raw_to(b, c, comp_bytes[0], 'CR_OUT0')
        _poner(pars, 'CR_ALT', 0)
        _convertir_alt(pars, 'CR_ALT', dst)

    def d_rgb():
        _raw_to(b, c, comp_bytes[2], 'CR_OUT0')
        _raw_to(b, c, comp_bytes[1], 'CR_OUT1')
        _raw_to(b, c, comp_bytes[0], 'CR_OUT2')
        _poner(pars, 'CR_ALT', 1)
        _convertir_alt(pars, 'CR_ALT', dst)

    def d_cmyk():
        _raw_to(b, c, comp_bytes[3], 'CR_OUT0')
        _raw_to(b, c, comp_bytes[2], 'CR_OUT1')
        _raw_to(b, c, comp_bytes[1], 'CR_OUT2')
        _raw_to(b, c, comp_bytes[0], 'CR_OUT3')
        _poner(pars, 'CR_ALT', 2)
        _convertir_alt(pars, 'CR_ALT', dst)
    rama(0, d_gray)
    rama(1, d_rgb)
    rama(2, d_cmyk)

    # Indexed
    def indexed():
        _parse_alt(pars, 'CR_ALT')
        _skip_ws(pars)
        pars.leer_entero('CR_POS', 'CR_N', 'CR_OK', decimales=False)
        def no_n():
            _poner(pars, 'CR_N', 0)
        pars.si_cero('CR_OK', no_n)
        pars.menor('C255', 'CR_N', 'CR_F1')
        def cap_n():
            _poner(pars, 'CR_N', 255)
        pars.si('CR_F1', cap_n)
        _skip_ws(pars)
        _leer_byte(pars)
        pars.igual('CR_C', 60, 'CR_F1')  # '<'
        def hex():
            b.add(c['CR_POS'], 1)
            _raw_to(b, c, comp_bytes[0], 'CR_F1')  # idx
            pars.menor('CR_N', 'CR_F1', 'CR_F2')
            def cap():
                pars.copiar('CR_N', 'CR_F1')
            pars.si('CR_F2', cap)
            # numero de componentes base segun alt
            _poner(pars, 'CR_F3', 3)  # ncomp
            pars.igual('CR_ALT', 0, 'CR_F2')
            pars.si('CR_F2', lambda: _poner(pars, 'CR_F3', 1))
            pars.igual('CR_ALT', 2, 'CR_F2')
            pars.si('CR_F2', lambda: _poner(pars, 'CR_F3', 4))
            # saltar idx entradas de ncomp bytes
            _cp(b, c, 'CR_F4', 'CR_F1')  # contador idx
            def salta():
                pars.igual('CR_F3', 1, 'CR_F7')
                pars.si('CR_F7', lambda: _leer_hex_byte(pars, 'CR_T0'))
                pars.igual('CR_F3', 3, 'CR_F7')
                def tres():
                    for _ in range(3):
                        _leer_hex_byte(pars, 'CR_T0')
                pars.si('CR_F7', tres)
                pars.igual('CR_F3', 4, 'CR_F7')
                def cuatro():
                    for _ in range(4):
                        _leer_hex_byte(pars, 'CR_T0')
                pars.si('CR_F7', cuatro)
                b.sub(c['CR_F4'], 1)
            b.while_(c['CR_F4'], salta)
            # leer ncomp bytes en CR_T1..
            pars.igual('CR_F3', 1, 'CR_F7')
            def uno():
                _leer_hex_byte(pars, 'CR_T1')
            pars.si('CR_F7', uno)
            pars.igual('CR_F3', 3, 'CR_F7')
            def tr():
                _leer_hex_byte(pars, 'CR_T1')
                _leer_hex_byte(pars, 'CR_T2')
                _leer_hex_byte(pars, 'CR_T3')
            pars.si('CR_F7', tr)
            pars.igual('CR_F3', 4, 'CR_F7')
            def cu():
                _leer_hex_byte(pars, 'CR_T1')
                _leer_hex_byte(pars, 'CR_T2')
                _leer_hex_byte(pars, 'CR_T3')
                _leer_hex_byte(pars, 'CR_T4')
            pars.si('CR_F7', cu)
            # pasar a CR_OUT segun alt
            pars.igual('CR_ALT', 0, 'CR_F7')
            def og():
                _cp(b, c, 'CR_OUT0', 'CR_T1')
            pars.si('CR_F7', og)
            pars.igual('CR_ALT', 1, 'CR_F7')
            def orgb():
                _cp(b, c, 'CR_OUT0', 'CR_T1')
                _cp(b, c, 'CR_OUT1', 'CR_T2')
                _cp(b, c, 'CR_OUT2', 'CR_T3')
            pars.si('CR_F7', orgb)
            pars.igual('CR_ALT', 2, 'CR_F7')
            def ocmyk():
                for i in range(4):
                    _cp(b, c, 'CR_OUT%d' % i, 'CR_T%d' % (i + 1))
            pars.si('CR_F7', ocmyk)
            _convertir_alt(pars, 'CR_ALT', dst)
        pars.si('CR_F1', hex)
    rama(3, indexed)

    # Separation / DeviceN
    def tintas(ncomp_fijo=None):
        if ncomp_fijo is not None:
            _poner(pars, 'CR_N', ncomp_fijo)
        else:
            _poner(pars, 'CR_N', 0)
        _skip_ws(pars)
        if ncomp_fijo is None:
            # array de nombres
            _leer_byte(pars)
            pars.igual('CR_C', 91, 'CR_F1')
            def corchete():
                b.add(c['CR_POS'], 1)
                _poner(pars, 'CR_F2', 1)
                _poner(pars, 'CR_F3', 64)
                def paso():
                    pars.leer_pdf('CR_POS', 'CR_C')
                    b.add(c['CR_POS'], 1)
                    pars.igual('CR_C', 47, 'CR_F4')
                    def nombre():
                        b.add(c['CR_N'], 1)
                        _poner(pars, 'CR_F5', 64)
                        b.set(c['CR_F6'], 1)
                        def letras():
                            b.clear(c['CR_F6'])
                            pars.menor('CR_POS', 'LEN', 'CR_F7')
                            pars.si_cero('CR_F7', lambda: b.clear(c['CR_F6']))
                            pars.leer_pdf('CR_POS', 'CR_C')
                            # cualquier blanco o ] para
                            pars.menor('CR_C', 'C33', 'CR_F7')
                            pars.igual('CR_C', 93, 'CR_F8')
                            pars.o('CR_F7', 'CR_F8', 'CR_F7')
                            def para():
                                b.clear(c['CR_F6'])
                                # el ']' final tambien se consume
                                pars.igual('CR_C', 93, 'CR_F8')
                                def cierra():
                                    b.add(c['CR_POS'], 1)
                                pars.si('CR_F8', cierra)
                            def avanza():
                                b.add(c['CR_POS'], 1)
                                b.set(c['CR_F6'], 1)
                            pars.si('CR_F7', para)
                            pars.si_cero('CR_F7', avanza)
                        b.while_(c['CR_F6'], letras)
                    pars.si('CR_F4', nombre)
                    pars.igual('CR_C', 93, 'CR_F4')
                    pars.si('CR_F4', lambda: b.clear(c['CR_F2']))
                    b.sub(c['CR_F3'], 1)
                    pars.es_cero('CR_F3', 'CR_F4')
                    pars.si('CR_F4', lambda: b.clear(c['CR_F2']))
                b.while_(c['CR_F2'], paso)
                pars.es_cero('CR_N', 'CR_F1')
                pars.si('CR_F1', lambda: _poner(pars, 'CR_N', 1))
                pars.menor('C4', 'CR_N', 'CR_F1')
                def cap4():
                    _poner(pars, 'CR_N', 4)
                pars.si('CR_F1', cap4)
            pars.si('CR_F1', corchete)
        else:
            # Separation: nombre de tinta
            _skip_token(pars)
        _parse_alt(pars, 'CR_ALT')
        _cargar_entradas(pars, 'CR_N', comp_bytes)
        _skip_ws(pars)
        _resolver_funcion_pos(pars)
        def fn_ok():
            _evaluar_funcion(pars, 'CR_ALT')
            _convertir_alt(pars, 'CR_ALT', dst)
        pars.si('CR_OK', fn_ok)

    def sep():
        tintas(1)

    def devn():
        tintas(None)
    rama(4, sep)
    rama(5, devn)

    def lab():
        _aplicar_lab(pars, raw_ops, dst)
    rama(6, lab)

    def calgray():
        _aplicar_calgray(pars, comp_bytes, dst)
    rama(8, calgray)

    def calrgb():
        _aplicar_calrgb(pars, comp_bytes, dst)
    rama(9, calrgb)

    def iccbased():
        _aplicar_iccbased(pars, comp_bytes, dst)
    rama(10, iccbased)
