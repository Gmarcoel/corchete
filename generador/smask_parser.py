"""Parser BF del /G de un SMask de luminosidad con degradado.

Busca en el contenido ya decodificado de /G (SMASK_BUF_BASE, RT_SM_LEN) un
unico `/Nombre sh`; localiza el recurso /Shading del Form /G y su diccionario,
exige ShadingType 2 (axial) o 3 (radial), ColorSpace DeviceGray/DeviceRGB,
FunctionType 2 (C0/C1/N) y guarda un descriptor Q16.16 en la tabla de
`smask_runtime` (ID 0-based en SM_DESC_N, salida 1-based en out_desc).
Solo emite BF; no importa el lector.
"""

from pdfparse import SMASK_BUF_BASE
import smask_runtime as _sm


# Celdas de trabajo ya existentes en Parser que se reutilizan cuando el
# llamador no inyecta las SM_* (pruebas aisladas): asi no crece el estado de
# arena del parser y no se desplazan los mapeados de los arneses pequenos.
ALIAS = {
    'SM_POS': 'RT_SM_T0', 'SM_FOUND': 'RT_SM_T1', 'SM_VALID': 'RT_SM_T2',
    'SM_TYPE': 'RT_SM_T3', 'SM_NCOMP': 'RT_SM_T4', 'SM_NH': 'RT_SM_T5',
    'SM_NL': 'RT_SM_T6', 'SM_S': 'RT_SM_T7', 'SM_M': 'RT_SM_T8',
    'SM_V': 'RT_SM_T9', 'SM_OK': 'RT_SM_T10', 'SM_FPOS': 'RT_SM_T11',
    'SM_FKIND': 'RT_SM_T12', 'SM_FOK': 'RT_SM_T13', 'SM_C': 'RT_SM_T14',
    'SM_T0': 'RT_SM_T15', 'SM_T1': 'RT_SM_T16', 'SM_T2': 'RT_SM_T17',
    'SM_T3': 'RT_SM_T18', 'SM_T4': 'RT_SM_T19', 'SM_T5': 'RT_Q0',
    'SM_T6': 'RT_Q1', 'SM_T7': 'RT_Q2', 'SM_T8': 'RT_Q3',
    'SM_NUM': 'RT_MR', 'SM_MORE': 'RT_MG', 'SM_C16': 'RT_MB',
    'SM_HAVE': 'RT_F1', 'SM_COND': 'RT_F2', 'SM_COND2': 'RT_F3',
    'SM_COND3': 'RT_F4', 'SM_FOUND2': 'RT_F5', 'SM_POSOK': 'RT_F6',
    'SM_SLASH': 'RT_F7', 'SM_CONDC': 'RT_F8', 'SM_OUTERPOS': 'RT_TMP',
}


def _asegurar(pars, nombres):
    for n in nombres:
        if n in pars.c:
            continue
        alias = ALIAS.get(n)
        if alias is not None and alias in pars.c:
            pars.c[n] = pars.c[alias]
        else:
            pars.nueva(n)


CELLS = [
    'SM_POS', 'SM_FOUND', 'SM_VALID', 'SM_TYPE', 'SM_NCOMP', 'SM_NH',
    'SM_NL', 'SM_S', 'SM_M', 'SM_V', 'SM_OK', 'SM_FPOS', 'SM_FKIND',
    'SM_FOK', 'SM_C', 'SM_T0', 'SM_T1', 'SM_T2', 'SM_T3', 'SM_T4',
    'SM_T5', 'SM_T6', 'SM_T7', 'SM_T8', 'SM_DESC_N', 'SM_NUM',
    'SM_MORE', 'SM_C16', 'SM_HAVE', 'SM_COND', 'SM_COND2', 'SM_COND3',
    'SM_FOUND2', 'SM_POSOK', 'SM_SLASH', 'SM_CONDC', 'SM_OUTERPOS', 'C32', 'C33', 'C91', 'C93',
]


def emitir_extraer_smask_gradiente_runtime(pars, g_obj='RT_SM_OBJ',
                                           out_desc='RT_SM_DESC'):
    b = pars.b
    c = pars.c
    _asegurar(pars, CELLS + [out_desc])
    b.clear(c[out_desc])
    pars.poner('SM_FOUND', 0)
    pars.poner('SM_NH', 0)
    pars.poner('SM_NL', 0)
    pars.poner('SM_C16', _sm.DESC_MAX)

    def dyn(pos, out):
        pars.dyn_leer(SMASK_BUF_BASE, pos, out)

    def pon(nombre, val):
        pars.poner(nombre, val)

    def es_delim(ch, out):
        pon(out, 0)
        pars.menor(ch, 'C33', 'SM_T7')
        def marca():
            pon(out, 1)
        pars.si('SM_T7', marca)
        for dv in (47, 91, 93, 60, 62, 40, 41):
            pars.igual(ch, dv, 'SM_T8')
            def marca_d(out=out):
                pon(out, 1)
            pars.si('SM_T8', marca_d)

    # --- 1) buscar /Nombre sh en el buffer de /G --------------------------
    pon('RT_POS', 0)
    pon('SM_T3', 1)
    def scan_loop():
        b.clear(c['SM_T3'])
        pars.menor('RT_POS', 'RT_SM_LEN', 'SM_OUTERPOS')
        def dentro():
            dyn('RT_POS', 'SM_C')
            pars.igual('SM_C', 47, 'SM_SLASH')
            def barra():
                b.add(c['RT_POS'], 1)
                pon('SM_NH', 0)
                pon('SM_NL', 0)
                pon('SM_T2', 1)
                def nombre_loop():
                    b.clear(c['SM_T2'])
                    pars.menor('RT_POS', 'RT_SM_LEN', 'SM_POSOK')
                    def lee_nombre():
                        dyn('RT_POS', 'SM_C')
                        es_delim('SM_C', 'SM_T4')
                        def no_delim():
                            pars.menor('SM_NL', 'C32', 'SM_T5')
                            def acumula():
                                pars.paso_resumen('SM_C', 'SM_NH')
                                b.add(c['SM_NL'], 1)
                                b.add(c['RT_POS'], 1)
                                b.set(c['SM_T2'], 1)
                            pars.si('SM_T5', acumula)
                        pars.si_cero('SM_T4', no_delim)
                    pars.si('SM_POSOK', lee_nombre)
                b.while_(c['SM_T2'], nombre_loop)
                pon('SM_T2', 1)
                def ws_loop():
                    b.clear(c['SM_T2'])
                    pars.menor('RT_POS', 'RT_SM_LEN', 'SM_POSOK')
                    def mira_ws():
                        dyn('RT_POS', 'SM_C')
                        pars.menor('SM_C', 'C33', 'SM_T4')
                        def avanza():
                            b.add(c['RT_POS'], 1)
                            b.set(c['SM_T2'], 1)
                        pars.si('SM_T4', avanza)
                    pars.si('SM_POSOK', mira_ws)
                b.while_(c['SM_T2'], ws_loop)
                pon('SM_T4', 0)
                pars.menor('RT_POS', 'RT_SM_LEN', 'SM_POSOK')
                def c1():
                    dyn('RT_POS', 'SM_C')
                    pars.igual('SM_C', 115, 'SM_T4')
                pars.si('SM_POSOK', c1)
                b.clear(c['SM_T6'])
                b.copy(c['RT_POS'], c['SM_T6'], c['RT_TMP'])
                b.add(c['SM_T6'], 1)
                pon('SM_T5', 0)
                pars.menor('SM_T6', 'RT_SM_LEN', 'SM_POSOK')
                def c2():
                    dyn('SM_T6', 'SM_C')
                    pars.igual('SM_C', 104, 'SM_T5')
                pars.si('SM_POSOK', c2)
                b.add(c['SM_T6'], 1)
                pon('SM_T1', 0)
                pars.menor('SM_T6', 'RT_SM_LEN', 'SM_CONDC')
                def c3():
                    dyn('SM_T6', 'SM_C')
                    es_delim('SM_C', 'SM_T1')
                pars.si('SM_CONDC', c3)
                pars.y('SM_T4', 'SM_T5', 'SM_COND3')
                pars.y('SM_COND3', 'SM_T1', 'SM_FOUND2')
                b.clear(c['SM_FOUND'])
                b.copy(c['SM_FOUND2'], c['SM_FOUND'], c['RT_TMP'])
                pars.si('SM_FOUND', lambda: b.clear(c['SM_T3']))
                pars.si_cero('SM_FOUND', lambda: (b.add(c['RT_POS'], 1),
                                                  b.set(c['SM_T3'], 1)))
            pars.si('SM_SLASH', barra)
            pars.si_cero('SM_SLASH', lambda: (b.add(c['RT_POS'], 1),
                                              b.set(c['SM_T3'], 1)))
        pars.si('SM_OUTERPOS', dentro)
        pars.si_cero('SM_OUTERPOS', lambda: b.clear(c['SM_T3']))
    b.while_(c['SM_T3'], scan_loop)

    # --- 2) resolver /Shading /Nombre en el Form /G -----------------------
    def con_shading():
        pars.copiar('SM_NH', 'RT_NHASH')
        pars.copiar('SM_NL', 'RT_NLEN')
        pars.emitir_localizar_recurso_runtime(b'Shading', res_cell=g_obj,
                                              anidado=True)
        pars.si('RT_OK', lambda: pars.emitir_pos_objeto_runtime('SM_FPOS'))

    def parsear():
        pon('SM_VALID', 1)
        # cupo de descriptores
        pars.menor('SM_DESC_N', 'SM_C16', 'SM_HAVE')
        def invalida_unless(cell):
            pars.si_cero(cell, lambda: pon('SM_VALID', 0))

        # helper: leer numero Q8.8 -> Q16 y escribirlo en campo
        def lee_q16(campo=None, out='SM_V'):
            pars.leer_num_fijo('SM_POS', 'SM_S', 'SM_M', 'SM_OK')
            _sm.convertir_q8a16(b, c['SM_M'], c['SM_S'], c[out])
            invalida_unless('SM_OK')
            if campo is not None:
                _sm.escribir_desc(b, c['SM_DESC_N'], campo, c[out])

        def scan_key(clave, parada=b'endobj'):
            pars.scan_key('SM_FPOS', clave, parada, 'SM_POS', 'SM_FOUND')
            pars.saltar_ws('SM_POS')

        def lee_entero(dest):
            pars.leer_entero('SM_POS', dest, 'SM_OK', decimales=False)
            invalida_unless('SM_OK')

        # /ShadingType
        scan_key(b'/ShadingType')
        def st_ok():
            lee_entero('SM_TYPE')
            _sm.escribir_desc(b, c['SM_DESC_N'], _sm.DF_TIPO, c['SM_TYPE'])
            pars.igual('SM_TYPE', 2, 'SM_T0')
            pars.igual('SM_TYPE', 3, 'SM_T1')
            pars.o('SM_T0', 'SM_T1', 'SM_T2')
            invalida_unless('SM_T2')
        pars.si('SM_FOUND', st_ok)
        invalida_unless('SM_FOUND')

        # /ColorSpace
        scan_key(b'/ColorSpace')
        def cs_ok():
            pars.leer_pdf('SM_POS', 'SM_C')
            pars.igual('SM_C', 47, 'SM_T0')
            def barra():
                b.add(c['SM_POS'], 1)
                pars.copiar('SM_POS', 'SM_T5')
                pars.consumir_palabra('SM_T5', b'DeviceGray', 'SM_T1')
                def gris():
                    pon('SM_NCOMP', 1)
                pars.si('SM_T1', gris)
                pars.copiar('SM_POS', 'SM_T5')
                pars.consumir_palabra('SM_T5', b'G', 'SM_T1')
                pars.si('SM_T1', gris)
                pars.copiar('SM_POS', 'SM_T5')
                pars.consumir_palabra('SM_T5', b'DeviceRGB', 'SM_T1')
                def rgb():
                    pon('SM_NCOMP', 3)
                pars.si('SM_T1', rgb)
                pars.copiar('SM_POS', 'SM_T5')
                pars.consumir_palabra('SM_T5', b'RGB', 'SM_T1')
                pars.si('SM_T1', rgb)
            pars.si('SM_T0', barra)
            invalida_unless('SM_T0')
            # comprobar que se fijo 1 o 3
            pars.igual('SM_NCOMP', 1, 'SM_T0')
            pars.igual('SM_NCOMP', 3, 'SM_T1')
            pars.o('SM_T0', 'SM_T1', 'SM_T2')
            invalida_unless('SM_T2')
            _sm.escribir_desc(b, c['SM_DESC_N'], _sm.DF_NCOMP, c['SM_NCOMP'])
        pars.si('SM_FOUND', cs_ok)
        invalida_unless('SM_FOUND')

        # /Coords [4 numeros axial / 6 radial]
        scan_key(b'/Coords')
        def coords_ok():
            pars.leer_pdf('SM_POS', 'SM_C')
            pars.igual('SM_C', 91, 'SM_T0')
            def arr():
                b.add(c['SM_POS'], 1)
                pon('SM_MORE', 1)
                for i in range(6):
                    def uno(i=i):
                        pars.saltar_ws('SM_POS')
                        pars.leer_pdf('SM_POS', 'SM_C')
                        pars.igual('SM_C', 93, 'SM_T1')
                        def cierra():
                            b.add(c['SM_POS'], 1)
                            b.clear(c['SM_MORE'])
                        pars.si('SM_T1', cierra)
                        pars.si_cero('SM_T1', lambda i=i: lee_q16(
                            _sm.DF_COORD0 + i, 'SM_V'))
                    pars.si('SM_MORE', uno)
            pars.si('SM_T0', arr)
            invalida_unless('SM_T0')
            # comprobar que se leyeron todos los campos: 4 en axial, 6 radial
            # (los campos no leidos quedan 0; un radial con [x0 y0 r0 x1 y1 r1]
            # siempre tiene 6 y axial 4; se valida por el ] final)
            pars.igual('SM_TYPE', 2, 'SM_T0')
            pars.igual('SM_TYPE', 3, 'SM_T1')
            pars.o('SM_T0', 'SM_T1', 'SM_T2')
            invalida_unless('SM_T2')
        pars.si('SM_FOUND', coords_ok)
        invalida_unless('SM_FOUND')

        # /Function (ref o inline) y FunctionType 2
        scan_key(b'/Function')
        def fn_ok():
            pars.resolver_objeto_pdf('SM_POS', 'SM_FPOS', 'SM_FKIND', 'SM_FOK')
            invalida_unless('SM_FOK')
            pars.copiar('SM_FPOS', 'RT_OBJ')
            pars.copiar('SM_FKIND', 'RT_KIND')
            pars.emitir_pos_objeto_runtime('SM_FPOS')
            pars.scan_key('SM_FPOS', b'/FunctionType', b'endobj',
                          'SM_POS', 'SM_FOUND')
            def ft_ok():
                pars.saltar_ws('SM_POS')
                lee_entero('SM_NUM')
                pars.igual('SM_NUM', 2, 'SM_T0')
                invalida_unless('SM_T0')
            pars.si('SM_FOUND', ft_ok)
            invalida_unless('SM_FOUND')

            def lee_array(clave, base_campo):
                pars.scan_key('SM_FPOS', clave, b'endobj',
                              'SM_POS', 'SM_FOUND')
                def ok_arr():
                    pars.saltar_ws('SM_POS')
                    pars.leer_pdf('SM_POS', 'SM_C')
                    pars.igual('SM_C', 91, 'SM_T0')
                    def dentro():
                        b.add(c['SM_POS'], 1)
                        pon('SM_MORE', 1)
                        for k in range(3):
                            def un(k=k):
                                pars.saltar_ws('SM_POS')
                                pars.leer_pdf('SM_POS', 'SM_C')
                                pars.igual('SM_C', 93, 'SM_T1')
                                def cierra():
                                    b.add(c['SM_POS'], 1)
                                    b.clear(c['SM_MORE'])
                                pars.si('SM_T1', cierra)
                                pars.si_cero('SM_T1', lambda k=k: lee_q16(
                                    base_campo + k, 'SM_V'))
                            pars.si('SM_MORE', un)
                    pars.si('SM_T0', dentro)
                    invalida_unless('SM_T0')
                pars.si('SM_FOUND', ok_arr)
                invalida_unless('SM_FOUND')

            lee_array(b'/C0', _sm.DF_C0)
            lee_array(b'/C1', _sm.DF_C1)
            scan_key(b'/N')
            def n_ok():
                lee_q16(_sm.DF_N, 'SM_V')
            pars.si('SM_FOUND', n_ok)
            invalida_unless('SM_FOUND')
        pars.si('SM_FOUND', fn_ok)
        invalida_unless('SM_FOUND')

        # confirmar: valido y cupo
        def confirma():
            def ok():
                b.clear(c[out_desc])
                b.copy(c['SM_DESC_N'], c[out_desc], c['RT_TMP'])
                b.add(c[out_desc], 1)
                b.clear(c['SM_T0']); b.add(c['SM_T0'], 1)
                _sm.escribir_desc(b, c['SM_DESC_N'], _sm.DF_VALID, c['SM_T0'])
                b.add(c['SM_DESC_N'], 1)
            pars.si('SM_VALID', ok)
            pars.si_cero('SM_VALID', lambda: b.clear(c[out_desc]))
        pars.si('SM_HAVE', confirma)

    # Enlazar: si se encontro sh -> resolver; si RT_OK -> parsear.
    pars.si('SM_FOUND', con_shading)
    # con_shading puede modificar RT_OK; anidar con si de RT_OK tras el
    def tras_shading():
        pars.si('RT_OK', parsear)
        pars.si_cero('RT_OK', lambda: b.clear(c[out_desc]))
    pars.si('SM_FOUND', tras_shading)
