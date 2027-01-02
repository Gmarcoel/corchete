"""Imágenes pendientes: del objeto PDF a las entradas de `imagen_bf.Imagen`.

`Do` y las imágenes en línea (enlinea_bf.py) solo apuntan IMPEND.  Al empezar la vuelta
siguiente `emitir` lee el diccionario (con sus referencias), apunta la cadena de
filtros, va entregando el stream por ventanas y pinta.  La máscara (/SMask o
/Mask) da una pasada más por el mismo código, antes que la imagen.

CCITT y los JPEG progresivos pequeños se decodifican enteros con los módulos de
siempre; las muestras del JPEG entran como fuente ya en memoria.  JBIG2 (jbig2_rt.py)
decodifica la página entera y la va dando por ventanas, como si fuera el fichero;
JPEG 2000 (jpx_rt.py) igual, y las medidas y el color pueden salir de sus cabeceras.
"""
import enlinea_bf as _enlinea
import inflate
from pdfparse import (AUX_MAX, IMG_BASE, IMG_MAX, PDF_BASE, FILT_SRC, STREAM_OUT_BASE,
                      STREAM_OUT_PX)

# Los almacenes y las muestras de CCITT solo duran una imagen: comparten la
# salida del antiguo decodificador en streaming.
CCITT_MAX = 1_200_000
CCITT_LOG = STREAM_OUT_BASE
ALMACEN_LOG = STREAM_OUT_BASE + CCITT_MAX
ALMACEN_CELDAS = 3 * STREAM_OUT_PX - CCITT_MAX

PALETA_CRUDA = 4400     # octetos de la cadena /Indexed, con sus escapes
DCT_CHICO = 1024        # las muestras del JPEG pequeño, detrás de esto

# Datos de una imagen en línea: el final de la zona de CCITT
LINEA_MAX = _enlinea.DATOS
LINEA_LOG = CCITT_LOG + CCITT_MAX - LINEA_MAX
LINEA_DIC = AUX_MAX - _enlinea.DIC      # su diccionario, desde el fin del fichero

# 1: XObject en I_IOBJ; 2: en línea, con sus datos; 3: en línea, solo medirla
CELDAS = ['IMPEND']

_DEC_UNO = 10 ** 8       # como imagen_bf.DEC_UNO: leer_num_fijo da 8 decimales
GRIS, RGB, CMYK, PALETA, MASCARA = 1, 2, 3, 4, 5
FICHERO, VIEJA, JBIG2, JPX = 1, 3, 4, 5
_NOMBRES = {GRIS: (b'DeviceGray', b'G'),
            RGB: (b'DeviceRGB', b'RGB'),
            CMYK: (b'DeviceCMYK', b'CMYK'),
            PALETA: (b'Indexed', b'I'),
            6: (b'ICCBased',),
            7: (b'Separation',),
            8: (b'DeviceN',),
            9: (b'Lab', b'CalRGB'),
            10: (b'CalGray',)}


def emitir(b, pars, *, pin, pon, corre, idx, ccitt, dct, recursos, fun,
           fax_sitio):
    """Decodifica lo apuntado en IMPEND y lo pinta.

    `pin(n)` es la celda de una variable del pintor, `pon(n, celda)` la copia
    y `corre(metodo)` ejecuta un método de `Imagen`.  `idx(log)` pasa una celda
    lógica de la arena a posición del pintor.  `ccitt()` y `dct()` son los
    decodificadores de imagen entera y `recursos` la celda con los activos.
    `fun` lleva a `funcion_lee`, que da los colores que no son de los básicos.
    """
    c = pars.c
    si, si_cero, poner, igual = pars.si, pars.si_cero, pars.poner, pars.igual
    copiar = pars.copiar
    PIDX = {n: idx(v) for n, v in (('pdf', PDF_BASE), ('img', IMG_BASE),
                                   ('ccitt', CCITT_LOG), ('linea', LINEA_LOG))}
    bodega = pars.bodega - LINEA_MAX

    def pc(nombre, celda):
        pon(nombre, c[celda])

    def pk(nombre, valor):
        b.clear(pin(nombre))
        b.set(pin(nombre), valor)

    def mas(nombre, valor):
        b.clear(c['I_S1'])
        b.set(c['I_S1'], valor)
        b.move(c['I_S1'], pin(nombre))

    def mas_k(celda, valor):
        b.clear(c['I_S1'])
        b.set(c['I_S1'], valor)
        b.move(c['I_S1'], c[celda])

    def saca(nombre, celda):
        b.clear(c[celda])
        b.copy(pin(nombre), c[celda], c['I_TMP'])

    def suma(celda, otra):
        b.copy(c[otra], c[celda], c['I_TMP'])

    def mientras(celda, cuerpo):
        """while celda: celda = 0; cuerpo()"""
        b.while_(c[celda], lambda: (b.clear(c[celda]), cuerpo()))

    def caso(celda, valor, cuerpo, bandera='I_EQ'):
        igual(celda, valor, bandera)
        si(bandera, cuerpo)

    def caracter(pos):
        """I_C = primer carácter no blanco desde `pos`, que avanza hasta él"""
        pars.saltar_ws(pos)
        pars.leer_pdf(pos, 'I_C')

    def datos_stream(objeto):
        """I_DPOS = primer octeto del stream de `objeto`"""
        pars.scan_key(objeto, b'stream', b'endobj', 'I_DPOS', 'I_FOUND')
        pars.leer_pdf('I_DPOS', 'I_C')
        caso('I_C', 13, lambda: (b.add(c['I_DPOS'], 1),
                                 pars.leer_pdf('I_DPOS', 'I_C')))
        caso('I_C', 10, lambda: b.add(c['I_DPOS'], 1))

    # --- diccionario ---
    def entero(dest):
        return lambda: pars.leer_entero('I_POS', dest, 'I_F1')

    def booleano():
        pars.leer_pdf('I_POS', 'I_C')
        igual('I_C', ord('t'), 'I_MASK')

    def decode():
        """I_INV0: el primer par va al revés, que es lo que mira una máscara;
        los pares, tal cual, para el resto"""
        caracter('I_POS')
        b.add(c['I_POS'], 1)
        for i in range(4):
            for n in ('I_ACC', 'I_VAL'):
                pars.leer_num_fijo('I_POS', 'I_F1', 'I_F2', 'I_F3')
                copiar('MAT_V8', n)
                suma(n, 'MAT_V8')
                suma(n, 'I_F1')

            def par():
                copiar('I_ACC', 'I_DA%d' % i)
                copiar('I_VAL', 'I_DB%d' % i)
                poner('I_DEN', 1)
                if i == 0:
                    pars.menor('I_VAL', 'I_ACC', 'I_INV0')
            si('I_F3', par)

    def filtros():
        """Apunta cada etapa.  I_VIA = VIEJA si es CCITT, JBIG2 o JPX."""
        for n in ('FT_ERR', 'FT_ARR', 'I_NET', 'I_COD'):
            poner(n, 0)
        poner('FT_ACT', 1)
        copiar('I_POS', 'FT_POS')
        caracter('FT_POS')
        caso('I_C', 91, lambda: (poner('FT_ARR', 1), b.add(c['FT_POS'], 1)))
        pars.preparar_decode_parms('I_OFF')
        poner('I_LOOP', 1)

        def etapa():
            pars.preparar_parms_etapa()
            copiar('FT_CODE', 'I_COD')
            for n, f in (('IMCODN', 'FT_CODE'), ('IMPREDN', 'FT_PRED'),
                         ('IMCOLN', 'FT_COLUMNS'), ('IMCLSN', 'FT_COLORS'),
                         ('IMBPN', 'FT_BPC'), ('IMEARN', 'FT_EARLY')):
                pc(n, f)
            corre('apunta_etapa')
            b.add(c['I_NET'], 1)

            def color():
                pars.scan_key('FT_PSTART', b'/ColorTransform', b'>>', 'I_CTPOS',
                              'I_F1')
                si('I_F1', lambda: (
                    pars.leer_entero('I_CTPOS', 'I_VAL', 'I_F2'),
                    si('I_F2', lambda: (pc('IMCT', 'I_VAL'),
                                        b.add(pin('IMCT'), 1)))))
            igual('FT_CODE', 8, 'I_F1')
            pars.es_cero('FT_PSTART', 'I_F2')
            pars.no('I_F2', 'I_F3')
            pars.y('I_F1', 'I_F3', 'I_F4')
            si('I_F4', color)

            def globales():
                poner('I_GLB', 0)
                pars.scan_key('FT_PSTART', b'/JBIG2Globals', b'>>', 'I_CTPOS',
                              'I_F1')
                si('I_F1', lambda: pars.parsear_ref('I_CTPOS', 'I_GLB',
                                                    'I_REFOK'))
            igual('FT_CODE', 9, 'I_F1')
            pars.es_cero('FT_PSTART', 'I_F2')
            pars.no('I_F2', 'I_F3')
            pars.y('I_F1', 'I_F3', 'I_F4')
            si('I_F4', globales)

        def vuelta():
            pars._siguiente_filtro()
            si('FT_T13', etapa)
            si_cero('FT_ARR', lambda: poner('FT_ACT', 0))
            si('FT_ERR', lambda: (poner('FT_ACT', 0), poner('I_FVALID', 0)))
            copiar('FT_ACT', 'I_LOOP')
        mientras('I_LOOP', vuelta)

        caso('I_COD', 7, lambda: poner('I_VIA', VIEJA))
        caso('I_COD', 9, lambda: poner('I_VIA', JBIG2))
        caso('I_COD', 10, lambda: poner('I_VIA', JPX))

    def por_color():
        """/Mask [min max ...]: colores que no se pintan"""
        caracter('I_POS')

        def rangos():
            b.add(c['I_POS'], 1)
            for i in range(8):
                entero('I_VAL')()
                si('I_F1', lambda i=i: (pc('IMK%d' % i, 'I_VAL'),
                                        b.add(pin('IMNK'), 1)))
        # con /SMask no cuenta
        caso('I_C', 91, lambda: si_cero('I_SMK', rangos))

    def nombre(pos):
        """I_ACC = suma de los caracteres del nombre que empieza en `pos`, con 64
        más por cada uno"""
        poner('I_ACC', 0)
        b.add(c[pos], 1)
        poner('I_NIB', 1)

        def letra():
            pars.leer_pdf(pos, 'I_C')
            pars._es_delim('I_C', 'I_F1')
            si_cero('I_F1', lambda: (suma('I_ACC', 'I_C'),
                                     b.add(c['I_ACC'], 64), b.add(c[pos], 1),
                                     poner('I_NIB', 1)))
        mientras('I_NIB', letra)

    def espacio():
        """/ColorSpace: I_CS y, si es /Indexed, la paleta en bruto.

        Una sola vuelta sirve para el espacio, su base, el perfil ICC y la
        tabla; I_NIV corta las referencias circulares.  Antes de seguir una
        referencia se ha leído ya todo lo que la rodea, que podía estar en un
        flujo de objetos que ella desaloje.
        """
        for n in ('I_CS', 'I_IDX', 'I_ICC', 'I_PREF', 'I_NIV'):
            poner(n, 0)
        poner('I_LOOP', 1)

        def referencia():
            pars.parsear_ref('I_POS', 'I_REF', 'I_REFOK')
            poner('I_OK', 0)
            si('I_REFOK', lambda: pars.resolver_objeto_off(
                'I_REF', 'I_OBJ', 'I_OK'))

            def perfil():
                pars.scan_key_dict('I_OBJ', b'/N', 'I_POS', 'I_F1')

                def hay():
                    entero('I_VAL')()
                    for n, cs in ((1, GRIS), (3, RGB), (4, CMYK)):
                        caso('I_VAL', n, lambda cs=cs: poner('I_CS', cs))
                si('I_F1', hay)

            def valor():
                pars._saltar_cabecera_obj('I_OBJ', 'I_POS', 'I_LOOP')

            def hay():
                si('I_ICC', perfil)
                si_cero('I_ICC', valor)
            si('I_OK', hay)

        def identifica():
            copiar('I_POS', 'I_NPOS')
            nombre('I_POS')
            poner('I_VAL', 0)
            for cs, nombres in _NOMBRES.items():
                for n in nombres:
                    caso('I_ACC', sum(n) + 64 * len(n), lambda cs=cs: poner('I_VAL', cs))
            for cs in (GRIS, RGB, CMYK):
                caso('I_VAL', cs, lambda cs=cs: poner('I_CS', cs))

        def por_defecto():
            # /DefaultGray, /DefaultRGB o /DefaultCMYK de los recursos
            pars.defectos()
            poner('I_F3', 0)
            for cs, n in ((GRIS, 'DEF_GRIS'), (RGB, 'DEF_RGB'),
                          (CMYK, 'DEF_CMYK')):
                caso('I_VAL', cs, lambda n=n: copiar(n, 'I_F3'))
            pars.no('I_IDX', 'I_F1')
            pars.y('I_F1', 'I_F3', 'I_F4')
            pars.y('I_IDX', 'I_F3', 'I_F1')
            # el de una paleta, por los colores generales
            si('I_F1', lambda: poner('I_GEN', 1))
            si('I_F4', lambda: (copiar('I_F3', 'I_POS'), copiar('I_F3', 'I_CSPOS'),
                                poner('I_LOOP', 1)))

        def con_barra():
            identifica()
            # en una máscara, no
            pars.no('I_PASO', 'I_F2')
            si('I_F2', por_defecto)

            def tintas():
                # una tinta: 0 es papel
                poner('I_CS', GRIS)
                poner('I_SEP', 1)
            caso('I_VAL', 7, tintas)
            caso('I_VAL', 9, lambda: poner('I_CS', RGB))
            caso('I_VAL', 10, lambda: poner('I_CS', GRIS))
            for k in (7, 8, 9, 10):
                caso('I_VAL', k, lambda: poner('I_GEN', 1))
            caso('I_VAL', 6, lambda: (poner('I_ICC', 1), poner('I_LOOP', 1)))
            caso('I_VAL', PALETA, indexada)
            # en una imagen en línea puede ser un nombre de los recursos
            igual('I_VAL', 0, 'I_F1')
            igual('I_TIPO', 1, 'I_F2')
            pars.no('I_F2', 'I_F3')
            pars.y('I_F1', 'I_F3', 'I_EQ')
            si('I_EQ', de_recursos)

        def de_recursos():
            b.add(c['I_NPOS'], 1)
            pars.consumir_nombre_mod251('I_NPOS', 'RT_NLEN', 'RT_NHASH', 'I_F1',
                                        pars.paso_resumen)
            b.clear(c['RT_RES'])
            b.copy(recursos, c['RT_RES'], c['I_TMP'])
            pars.emitir_localizar_recurso_runtime(b'ColorSpace', 'RT_RES')

            def hay():
                pars.emitir_pos_objeto_runtime('I_POS')
                copiar('I_POS', 'I_CSPOS')
                poner('I_LOOP', 1)
            si('RT_OK', hay)

        def indexada():
            poner('I_IDX', 1)
            pars.saltar_ws('I_POS')
            copiar('I_POS', 'I_BASE')
            # deja I_POS detrás de la base: nombre, lista o referencia
            caracter('I_POS')
            copiar('I_C', 'I_B')
            caso('I_B', 47, lambda: nombre('I_POS'))

            def lista():
                poner('I_RUN', 0)
                poner('I_NIB', 1)

                def paso():
                    pars.leer_pdf('I_POS', 'I_C')
                    b.add(c['I_POS'], 1)
                    caso('I_C', 91, lambda: b.add(c['I_RUN'], 1))
                    caso('I_C', 93, lambda: b.sub(c['I_RUN'], 1))
                    copiar('I_RUN', 'I_NIB')
                    pars.menor('I_POS', 'LEN', 'I_F1')
                    si_cero('I_F1', lambda: poner('I_NIB', 0))
                mientras('I_NIB', paso)
            caso('I_B', 91, lista)
            pars.es_digito('I_B', 'I_F2')
            si('I_F2', lambda: pars.parsear_ref('I_POS', 'I_REF', 'I_REFOK'))
            pars.leer_entero('I_POS', 'I_HIVAL', 'I_F1')
            pars.menor('I_HIVAL', 'C256', 'I_F1')
            si_cero('I_F1', lambda: poner('I_HIVAL', 255))
            caracter('I_POS')
            pars.es_digito('I_C', 'I_F2')
            si('I_F2', lambda: copiar('I_POS', 'I_PREF'))
            si('I_F2', lambda: pars.parsear_ref('I_PREF', 'I_REF', 'I_REFOK'))
            si('I_F2', lambda: (copiar('I_REF', 'I_PREF')))
            si_cero('I_F2', cadena)
            copiar('I_BASE', 'I_POS')
            poner('I_LOOP', 1)

        def vuelta():
            b.add(c['I_NIV'], 1)
            pars.menor('I_NIV', 'C16', 'I_F1')
            si('I_F1', valor_espacio)

        def valor_espacio():
            caracter('I_POS')
            copiar('I_C', 'I_B')
            pars.es_digito('I_B', 'I_F2')
            si('I_F2', referencia)
            caso('I_B', 91, lambda: (b.add(c['I_POS'], 1), poner('I_LOOP', 1)))
            caso('I_B', 47, con_barra)
        mientras('I_LOOP', vuelta)

        def tabla():
            def suelta():
                pars.resolver_objeto_off('I_PREF', 'I_OBJ', 'I_OK')

                def hay():
                    pars._saltar_cabecera_obj('I_OBJ', 'I_POS', 'I_F1')
                    copiar('I_POS', 'I_START')
                    b.add(c['I_START'], 1)
                    caracter('I_POS')
                    igual('I_C', 60, 'I_F1')
                    pars.leer_pdf('I_START', 'I_C')
                    igual('I_C', 60, 'I_F2')
                    pars.y('I_F1', 'I_F2', 'I_F3')
                    si_cero('I_F3', cadena)     # antes: `flujo` gasta I_F3
                    si('I_F3', flujo)
                si('I_OK', hay)
            si('I_PREF', suelta)
            pc('IMPCN', 'I_CS')
            pc('IMPCR', 'I_PVIA')
            pc('IMHIV', 'I_HIVAL')
            pk('IMPAL', PIDX['img'])
            corre('paleta')
            si('I_CS', lambda: poner('I_CS', PALETA))
        si('I_IDX', tabla)

    def a_img(leer, hasta):
        """IMG_BASE[0..PALETA_CRUDA) = octetos de `leer(I_CNT)`, y ceros"""
        poner('I_CNT', 0)
        poner('I_NIB', 1)
        poner('I_VAL', PALETA_CRUDA)

        def paso():
            poner('I_C', 0)
            hasta('I_F1')
            si('I_F1', leer)
            inflate.escribir_dinamico(b, IMG_BASE, c['I_CNT'], c['I_C'],
                                      c['I_TMP'])
            b.add(c['I_CNT'], 1)
            pars.menor('I_CNT', 'I_VAL', 'I_NIB')
        mientras('I_NIB', paso)

    def cadena():
        """Copia la cadena de I_POS tal cual; la descifra `Imagen.paleta`"""
        poner('I_PVIA', 0)

        def leer():
            pars.leer_pdf('I_POS', 'I_C')
            b.add(c['I_POS'], 1)
        a_img(leer, lambda f: pars.menor('I_POS', 'LEN', f))

    def flujo():
        """La tabla es un stream: pasa por los filtros de pdfparse"""
        poner('I_PVIA', 1)
        pars.quita_texto('I_OBJ')
        datos_stream('I_OBJ')
        pars.leer_longitud_clave('I_OBJ', 'I_LPOS', 'I_F1')
        pars.emitir_pipeline('I_OBJ', 'I_DPOS', 'I_LPOS')

        def descifrada():
            a_img(lambda: pars._flat_leer(FILT_SRC, 'I_CNT', 'I_C'),
                  lambda f: pars.menor('I_CNT', 'FT_CLEN', f))

        def cruda():
            copiar('I_DPOS', 'I_POS')

            def leer():
                pars.leer_pdf('I_POS', 'I_C')
                b.add(c['I_POS'], 1)
            a_img(leer, lambda f: pars.menor('I_CNT', 'I_LPOS', f))
        copiar('FT_OK', 'I_F2')
        copiar('FT_SIN', 'I_F3')
        si('I_F2', descifrada)
        si('I_F3', cruda)

    CLAVES = [(b'/Width', entero('I_W')), (b'/Height', entero('I_H')),
              (b'/BitsPerComponent', entero('I_BPC')),
              (b'/ImageMask', booleano), (b'/Decode', decode),
              (b'/Length', entero('I_LEN')), (b'/Mask', por_color),
              (b'/Filter', filtros), (b'/ColorSpace', espacio),
              (b'/SMaskInData', entero('I_SMD'))]

    def resuelve():
        """Si el valor es `N G R`, I_POS pasa al objeto (dos saltos)"""
        copiar('I_FOUND', 'I_NIB')
        poner('I_NIV', 0)

        def salto():
            b.add(c['I_NIV'], 1)
            pars.menor('I_NIV', 'C8', 'I_F1')
            si_cero('I_F1', lambda: poner('I_FOUND', 0))
            si('I_F1', da_salto)

        def da_salto():
            copiar('I_POS', 'I_START')
            pars.parsear_ref('I_START', 'I_REF', 'I_REFOK')

            def sigue():
                pars.resolver_objeto_off('I_REF', 'I_OBJ', 'I_FOUND')
                si('I_FOUND', lambda: pars._saltar_cabecera_obj(
                    'I_OBJ', 'I_POS', 'I_NIB'))
            si('I_REFOK', sigue)
        mientras('I_NIB', salto)
        si('I_FOUND', lambda: pars.saltar_ws('I_POS'))

    def diccionario():
        for n in ('I_W', 'I_H', 'I_BPC', 'I_MASK', 'I_CS', 'I_HIVAL', 'I_LEN',
                  'I_SEP', 'I_INV0', 'I_DEN', 'I_NET',
                  'I_COD', 'I_KI', 'I_PVIA', 'I_GLB', 'I_SMD', 'I_GEN',
                  'I_DECPOS', 'I_ICC', 'I_PF'):
            poner(n, 0)
        for i in range(4):
            poner('I_DA%d' % i, 0)
            poner('I_DB%d' % i, 2 * _DEC_UNO)
        poner('I_FVALID', 1)
        poner('I_VIA', FICHERO)
        corre('empieza')
        pars.quita_texto('I_OFF')
        poner('I_RM', 1)

        def busca(k):
            pars.scan_key_dict('I_OFF', k, 'I_POS', 'I_FOUND')
            sitio = {b'/ColorSpace': 'I_CSPOS', b'/Decode': 'I_DECPOS'}.get(k)
            if sitio:
                si('I_FOUND', lambda: copiar('I_POS', sitio))

        def clave():
            poner('I_FOUND', 0)
            for i, (k, _f) in enumerate(CLAVES):
                caso('I_KI', i, lambda k=k: busca(k))
            # la máscara no lleva otra máscara
            resuelve()
            for i, (_k, f) in enumerate(CLAVES):
                pars.igual('I_KI', i, 'I_F1')
                pars.y('I_F1', 'I_FOUND', 'I_EQ')
                si('I_EQ', f)
            b.add(c['I_KI'], 1)
            poner('I_VAL', len(CLAVES))
            pars.menor('I_KI', 'I_VAL', 'I_RM')

        mientras('I_RM', clave)
        remata()

    def remata():
        """Comprueba el diccionario y deduce lo que falta"""
        def mascara():
            poner('I_CS', MASCARA)
            poner('I_BPC', 1)
        si('I_MASK', mascara)
        caso('I_VIA', JBIG2, lambda: poner('I_BPC', 1))
        caso('I_BPC', 0, lambda: poner('I_BPC', 8))
        copiar('I_CS', 'I_JCS')

        def de_jpx():
            # lo que falte lo dicen sus cabeceras
            for n in ('I_W', 'I_H', 'I_CS'):
                si_cero(n, lambda n=n: poner(n, 1))
        caso('I_VIA', JPX, de_jpx)

        def sin_decode():
            # 7.4.9: en JPEG 2000 solo cuenta si es una máscara
            for n in ('I_DEN', 'I_DECPOS', 'I_INV0'):
                poner(n, 0)
        igual('I_VIA', JPX, 'I_F1')
        pars.o('I_MASK', 'I_PASO', 'I_F2')
        pars.no('I_F2', 'I_F3')
        pars.y('I_F1', 'I_F3', 'I_F4')
        si('I_F4', sin_decode)
        # un JPEG sin /ColorSpace: lo que diga su cabecera
        igual('I_CS', 0, 'I_F1')
        igual('I_COD', 8, 'I_F2')
        pars.y('I_F1', 'I_F2', 'I_F3')
        si('I_F3', lambda: poner('I_CS', RGB))
        poner('I_NCOMP', 1)
        caso('I_CS', RGB, lambda: poner('I_NCOMP', 3))
        caso('I_CS', CMYK, lambda: poner('I_NCOMP', 4))

        copiar('I_ICC', 'I_F1')
        si('I_F1', con_perfil)
        color_general()

        for n in ('I_W', 'I_H', 'I_CS'):
            si_cero(n, lambda: poner('I_FVALID', 0))

        def opacidad():
            # la que va dentro de los datos solo puede ser de JPEG 2000
            igual('I_VIA', JPX, 'I_F1')
            pars.no('I_F1', 'I_F2')
            pars.es_cero('I_SMD', 'I_F1')
            pars.o('I_F1', 'I_F2', 'I_F3')
            si('I_F3', lambda: poner('I_FVALID', 0))
        pars.y('I_ALFA', 'I_PASO', 'I_F1')
        si('I_F1', opacidad)
        igual('I_TIPO', 1, 'I_RM')
        pars.y('I_RM', 'I_FVALID', 'I_KI')
        si('I_KI', limites)
        si_cero('I_RM', en_linea)

    def con_perfil():
        """I_PF = las tablas de su perfil ICC, si no es sRGB; un /Indexed va por
        los colores generales"""
        pars.defectos()
        fun.pon('FNPOS', c['I_CSPOS'])
        fun.corre('pide_color')
        fun.atiende()
        fun.corre('imagen_perfil')
        fun.saca('FNVAL', c['I_PF'])
        fun.saca('FNOK', c['I_F2'])
        si('I_F2', lambda: (poner('I_GEN', 1), poner('I_PF', 0)))

    def color_general():
        """Separation, DeviceN, Lab, Cal* y los /Indexed sobre ellos: los colores los
        calcula `funcion_lee`.  I_OCS, I_ONC: lo que se hará si no puede."""
        si('I_MASK', lambda: poner('I_GEN', 0))
        copiar('I_CS', 'I_OCS')
        copiar('I_NCOMP', 'I_ONC')

        def hay():
            pars.defectos()
            fun.pon('FNPOS', c['I_CSPOS'])
            fun.corre('pide_color')
            fun.atiende()
            poner('I_VAL', 255)
            for n in (1, 2, 4):
                caso('I_BPC', n, lambda n=n: poner('I_VAL', (1 << n) - 1))
            fun.pon('FNVAL', c['I_VAL'])
            fun.corre('imagen_espacio')
            fun.saca('FNNE', c['I_VAL'])

            def decodifica():
                fun.pon('FNPOS', c['I_DECPOS'])
                fun.corre('pide_valores')
                fun.atiende()
                fun.corre('imagen_decode')

            def vale():
                poner('I_GEN', 1)
                copiar('I_VAL', 'I_NCOMP')
                poner('I_CS', RGB)
                caso('I_VAL', 1, lambda: poner('I_CS', PALETA))
                si('I_DECPOS', decodifica)

            def de_jpx():
                # con paleta la aplica jpx_rt
                caso('I_JCS', PALETA, lambda: poner('I_VAL', 0))
            caso('I_VIA', JPX, de_jpx)
            poner('I_GEN', 0)
            si('I_VAL', vale)
        copiar('I_GEN', 'I_F1')
        si('I_F1', hay)

    def da_color():
        """El color que pide `Imagen`; si el espacio no sirve, sin él"""
        fun.pon('FGK', pin('IMGK'))
        fun.corre('imagen_color')
        pin_de('IMGC', 'FGC')
        fun.saca('FNOK', c['I_F2'])

        def primero():
            si_cero('I_F2', lambda: pk('IMERR', 1))
        si('I_GPRI', primero)
        poner('I_GPRI', 0)

    def pin_de(nombre, de):
        fun.saca(de, c['I_VAL'])
        pc(nombre, 'I_VAL')

    def en_linea():
        """Antes de los datos, cuánto miden; después, dónde están"""
        for n in (JBIG2, JPX):
            caso('I_VIA', n, lambda: poner('I_FVALID', 0))
        igual('I_TIPO', 3, 'I_RM')

        def mide():
            for n, f in (('IMW', 'I_W'), ('IMH', 'I_H'), ('IMNC', 'I_NCOMP'),
                         ('IMBPC', 'I_BPC'), ('ILNET', 'I_NET'), ('ILCF', 'I_COD'),
                         ('ILLEN', 'I_LEN'), ('ILVAL', 'I_FVALID')):
                pc(n, f)
            corre('il_mide')
            poner('I_FVALID', 0)

        def datos():
            poner('I_DPOS', 0)
            saca('ILQ', 'I_LEN')
            copiar('I_LEN', 'I_END')
        copiar('I_RM', 'I_KI')
        si('I_KI', mide)
        si_cero('I_RM', datos)

    def limites():
        """I_DPOS y I_END: hasta /Length si detrás viene `endstream`"""
        datos_stream('I_OFF')
        si_cero('I_FOUND', lambda: poner('I_FVALID', 0))
        copiar('I_DPOS', 'I_END')
        suma('I_END', 'I_LEN')
        poner('I_F2', 0)
        pars.menor('I_END', 'LENR', 'I_F1')

        def mira():
            copiar('I_END', 'I_POS')
            pars.saltar_ws('I_POS')
            pars.consumir_palabra('I_POS', b'endstream', 'I_F2')
        si('I_F1', mira)
        si_cero('I_F2', lambda: copiar('LENR', 'I_END'))
        copiar('I_END', 'I_LEN')
        pars.restar('I_LEN', 'I_DPOS')

    # --- fuentes ---
    def ventana():
        """IMWPOS, IMWLEN: lo que haya del fichero desde IMFPOS"""
        saca('IMFPOS', 'I_FP')

        def en_rango():
            pars._preparar_lectura_rango('I_FP')
            copiar('RG_LEN', 'I_VAL')
            pars.menor('RS_POS', 'RG_LEN', 'I_F1')
            si('I_F1', lambda: pars.restar('I_VAL', 'RS_POS'))
            si_cero('I_F1', lambda: poner('I_VAL', 0))
            pc('IMWPOS', 'RS_POS')

        def entero_en_cinta():
            poner('I_VAL', 0)
            pars.menor('I_FP', 'LENR', 'I_F1')
            si('I_F1', lambda: (copiar('LENR', 'I_VAL'),
                                pars.restar('I_VAL', 'I_FP')))
            pc('IMWPOS', 'I_FP')

        def de_linea():
            # lo que no cabe en su sitio está en la bodega
            copiar('I_LEN', 'I_VAL')
            poner('I_F2', LINEA_MAX)
            pars.menor('I_FP', 'I_F2', 'I_F3')
            pars.menor('I_F2', 'I_LEN', 'I_F1')
            pars.y('I_F1', 'I_F3', 'I_F1')
            si('I_F1', lambda: poner('I_VAL', LINEA_MAX))
            pars.menor('I_FP', 'I_VAL', 'I_F1')
            si('I_F1', lambda: pars.restar('I_VAL', 'I_FP'))
            si_cero('I_F1', lambda: poner('I_VAL', 0))
            pc('IMWPOS', 'I_FP')
            copiar('I_F3', 'I_F1')
            si('I_F1', lambda: mas('IMWPOS', PIDX['linea']))
            si_cero('I_F3', lambda: (mas('IMWPOS', idx(bodega)), b.copy(
                pin('ILORG'), pin('IMWPOS'), c['I_TMP'])))

        def de_fichero():
            if pars.rango is None:
                entero_en_cinta()
            else:
                pars._si_addr(pars.rango, en_rango)
                pars._si_cero_addr(pars.rango, entero_en_cinta)
            mas('IMWPOS', PIDX['pdf'])
        igual('I_TIPO', 1, 'I_F2')
        copiar('I_F2', 'I_F3')
        si('I_F2', de_fichero)
        si_cero('I_F3', de_linea)
        pc('IMWLEN', 'I_VAL')

    def producto(dst, a, veces):
        poner(dst, 0)
        copiar(veces, 'I_RUN')
        b.while_(c['I_RUN'], lambda: (b.sub(c['I_RUN'], 1), suma(dst, a)))

    def cabe(limite):
        """I_TOT = I_ROW * I_H, o I_F1 = 0 si pasa de `limite`"""
        poner('I_VAL', limite + 1)
        pars.menor('I_H', 'I_VAL', 'I_F1')

        def mide():
            producto('I_TOT', 'I_ROW', 'I_H')
            poner('I_VAL', limite + 1)
            pars.menor('I_TOT', 'I_VAL', 'I_F1')
        si('I_F1', mide)

    def en_memoria(base, cuantas):
        pk('IMDIR', 1)
        pc('IMLP', 'I_OFFCUR')
        mas('IMLP', base)
        pon('IMLFIN', pin('IMLP'))
        b.copy(c[cuantas], pin('IMLFIN'), c['I_TMP'])

    def entera():
        """Muestras de la imagen entera, ya en la arena"""
        poner('I_ERR', 0)

        def acepta(base):
            en_memoria(base, 'I_OUTLEN')

        def producto_fila():
            """I_ROW = (I_W + 7) // 8"""
            poner('I_ROW', 0)
            copiar('I_W', 'I_RUN')
            b.add(c['I_RUN'], 7)
            poner('I_F4', 8)
            pars.menor('I_RUN', 'I_F4', 'I_F1')
            pars.no('I_F1', 'I_NIB')

            def ocho():
                b.sub(c['I_RUN'], 8)
                b.add(c['I_ROW'], 1)
                pars.menor('I_RUN', 'I_F4', 'I_F1')
                pars.no('I_F1', 'I_NIB')
            mientras('I_NIB', ocho)

        def fax():
            poner('I_OFFCUR', 0)
            producto_fila()
            cabe(fax_sitio[1])

            def del_fichero():
                # como los de JBIG2, y en el mismo sitio
                corre('jb_empieza')
                igual('I_NET', 1, 'I_KI')
                si_cero('I_KI', filtrado)
                si('I_KI', directo)

            def decodifica():
                igual('I_TIPO', 1, 'I_F2')
                si('I_F2', del_fichero)
                ccitt()
            # una en línea, solo sin más filtros
            igual('I_TIPO', 1, 'I_F2')
            igual('I_NET', 1, 'I_F3')
            pars.o('I_F2', 'I_F3', 'I_F4')
            pars.y('I_F1', 'I_F4', 'I_F2')
            si('I_F2', decodifica)
            # lo va dando `fx_sirve`, como si fuera el fichero
            pk('IMFPOS', 0)
            pc('IMFFIN', 'I_OUTLEN')

        def jpeg():
            poner('I_OFFCUR', DCT_CHICO)
            producto('I_ROW', 'I_W', 'I_NCOMP')
            cabe(IMG_MAX - DCT_CHICO)
            si('I_F1', dct)
            acepta(PIDX['img'])
        igual('I_COD', 7, 'I_KI')
        si_cero('I_KI', jpeg)
        si('I_KI', fax)
        pk('IMNET', 0)
        pk('IMERR', 0)
        si_cero('I_ERR', lambda: pk('IMERR', 1))

    def bombea(pide, colores=False):
        """Hace avanzar a `Imagen`, con `pide` para cada ventana"""
        poner('I_LOOP', 1)

        def sigue():
            corre('corre')
            if colores:
                saca('IMPIDE', 'I_LPOS')
                caso('I_LPOS', 2, lambda: (da_color(), poner('I_LOOP', 1)))
                igual('I_LPOS', 1, 'I_F1')
            else:
                saca('IMPIDE', 'I_F1')
            si('I_F1', lambda: (pide(), corre('rellena'), poner('I_LOOP', 1)))
        mientras('I_LOOP', sigue)

    def directo():
        """Los datos enteros, donde los de JBIG2"""
        poner('I_LOOP', 1)
        mientras('I_LOOP', lambda: (ventana(), corre('jb_traga'),
                                    saca('IMPIDE', 'I_LOOP')))

    def filtrado():
        corre('prepara')
        bombea(ventana)
        corre('jb_encadena')

    def jbig2():
        """Los segmentos de /JBIG2Globals y los del stream, y la página entera"""
        def objeto():
            """Mete en la entrada de JBIG2 el stream de I_OFF"""
            for n in ('I_LEN', 'I_NET', 'I_COD', 'I_KI'):
                poner(n, 0)
            corre('sin_etapas')
            pars.quita_texto('I_OFF')
            poner('I_RM', 1)

            def clave():
                poner('I_FOUND', 0)
                for i, k in enumerate((b'/Length', b'/Filter')):
                    caso('I_KI', i, lambda k=k: pars.scan_key_dict(
                        'I_OFF', k, 'I_POS', 'I_FOUND'))
                resuelve()
                for i, f in enumerate((entero('I_LEN'), filtros)):
                    igual('I_KI', i, 'I_F1')
                    pars.y('I_F1', 'I_FOUND', 'I_EQ')
                    si('I_EQ', f)
                b.add(c['I_KI'], 1)
                igual('I_KI', 1, 'I_RM')
            mientras('I_RM', clave)
            limites()
            pc('IMFPOS', 'I_DPOS')
            pc('IMFFIN', 'I_END')

            # el de la imagen acaba en JBIG2; a los globales se les añade
            def etapa():
                pk('IMCODN', 9)
                corre('apunta_etapa')
                b.add(c['I_NET'], 1)
            igual('I_COD', 9, 'I_F4')
            si_cero('I_F4', etapa)
            igual('I_NET', 1, 'I_KI')
            si_cero('I_KI', filtrado)
            si('I_KI', directo)

        # primera vuelta los globales, segunda la imagen
        def vuelta():
            copiar('I_GLB', 'I_FOUND')
            si('I_GLB', lambda: pars.resolver_objeto_off(
                'I_GLB', 'I_OFF', 'I_FOUND'))
            igual('I_JN', 1, 'I_F1')
            si('I_F1', lambda: (copiar('I_JOFF', 'I_OFF'),
                                poner('I_FOUND', 1)))
            si('I_FOUND', objeto)
            b.sub(c['I_JN'], 1)
        corre('jb_empieza')
        copiar('I_OFF', 'I_JOFF')
        poner('I_JN', 2)
        b.while_(c['I_JN'], vuelta)
        corre('jb_decodifica')

    def jpx():
        """El flujo entero, y la imagen con las medidas que convengan"""
        pc('JXCSP', 'I_JCS')
        pars.y('I_ALFA', 'I_PASO', 'I_F1')
        pc('JXALM', 'I_F1')
        corre('jx_empieza')

        def directo():
            poner('I_LOOP', 1)
            mientras('I_LOOP', lambda: (ventana(), corre('jx_traga'),
                                        saca('IMPIDE', 'I_LOOP')))

        def filtrado():
            corre('prepara')
            bombea(ventana)
            corre('jx_encadena')
        igual('I_NET', 1, 'I_KI')
        si_cero('I_KI', filtrado)
        si('I_KI', directo)
        corre('jx_decodifica')

        def general():
            # solo si trae las componentes que pide el espacio
            saca('IMNC', 'I_F1')
            pars.igual_celdas('I_F1', 'I_NCOMP', 'I_F2')
            si('I_F2', lambda: pc('IMCS', 'I_CS'))
            si_cero('I_F2', lambda: (poner('I_GEN', 0), pk('IMGEN', 0)))
        si('I_GEN', general)

    def fuente():
        """La ventana siguiente: del fichero o de lo decodificado entero"""
        igual('I_VIA', JBIG2, 'I_F4')
        igual('I_VIA', JPX, 'I_KI')
        igual('I_VIA', VIEJA, 'I_F2')
        igual('I_COD', 7, 'I_F3')
        pars.y('I_F2', 'I_F3', 'I_RM')
        pars.o('I_F4', 'I_KI', 'I_F1')
        pars.o('I_F1', 'I_RM', 'I_F2')
        si_cero('I_F2', ventana)
        si('I_RM', lambda: corre('fx_sirve'))
        si('I_F4', lambda: corre('jb_sirve'))
        si('I_KI', lambda: corre('jx_sirve'))

    # --- una pasada ---
    def pasada():
        b.sub(c['I_QUE'], 1)
        copiar('I_QUE', 'I_PASO')
        copiar('I_IOBJ', 'I_OFF')
        si('I_PASO', lambda: copiar('I_MOBJ', 'I_OFF'))
        igual('I_TIPO', 1, 'I_F1')

        def suyo():
            copiar('LENR', 'I_OFF')
            mas_k('I_OFF', LINEA_DIC)
        si_cero('I_F1', suyo)
        diccionario()
        mientras('I_FVALID', intento)

    def intento():
        for n, f in (('IMW', 'I_W'), ('IMH', 'I_H'), ('IMCS', 'I_CS'),
                     ('IMBPC', 'I_BPC'), ('IMNC', 'I_NCOMP'),
                     ('IMV0', 'I_INV0'), ('IMDEN', 'I_DEN'),
                     ('IMDSE', 'I_SEP'), ('IMGEN', 'I_GEN'), ('IMPF', 'I_PF'),
                     *(('IMD%s%d' % (x, i), 'I_D%s%d' % (x, i))
                       for i in range(4) for x in 'AB'),
                     ('IMPASO', 'I_PASO'), ('IMFPOS', 'I_DPOS'),
                     ('IMFFIN', 'I_END')):
            pc(n, f)
        si('I_GEN', lambda: b.clear(pin('IMDEN')))
        si('I_PF', lambda: mas('IMPF', fun.sitio))
        poner('I_GPRI', 1)
        caso('I_VIA', VIEJA, entera)
        caso('I_VIA', JBIG2, jbig2)
        caso('I_VIA', JPX, jpx)
        corre('prepara')
        bombea(fuente, True)
        # el JPEG que no ha querido `Imagen` se intenta entero
        saca('IMERR', 'I_F1')
        igual('I_VIA', FICHERO, 'I_F2')
        pars.y('I_F1', 'I_F2', 'I_F3')
        igual('I_COD', 8, 'I_F1')
        pars.y('I_F1', 'I_F3', 'I_F4')
        igual('I_NET', 1, 'I_F1')
        pars.y('I_F1', 'I_F4', 'I_FVALID')
        si('I_FVALID', lambda: poner('I_VIA', VIEJA))

        def sin_general():
            poner('I_GEN', 0)
            copiar('I_OCS', 'I_CS')
            copiar('I_ONC', 'I_NCOMP')
            copiar('I_CS', 'I_FVALID')
            poner('I_VIA', FICHERO)
            caso('I_COD', 10, lambda: poner('I_VIA', JPX))
        saca('IMERR', 'I_F1')
        pars.y('I_F1', 'I_GEN', 'I_F2')
        si('I_F2', sin_general)

    # --- orden de todo ---
    saca('IMPEND', 'I_TIPO')
    b.clear(pin('IMPEND'))
    # el diccionario de una en línea está detrás del fichero
    copiar('LEN', 'I_LENG')
    igual('I_TIPO', 1, 'I_F1')

    def hasta_el_final():
        copiar('LENR', 'LEN')
        mas_k('LEN', AUX_MAX)
    si_cero('I_F1', hasta_el_final)
    corre('esquinas')
    poner('I_QUE', 1)
    poner('I_ALFA', 0)
    poner('I_SMK', 0)
    poner('I_MTPOS', 0)
    b.clear(pin('IMMAT'))

    def es_imagen():
        poner('I_QUE', 0)
        pars.scan_key_dict('I_IOBJ', b'/Subtype', 'I_POS', 'I_FOUND')

        def subtipo():
            pars.saltar_ws('I_POS')
            pars.consumir_palabra('I_POS', b'/Image', 'I_QUE')
        si('I_FOUND', subtipo)
        si('I_QUE', busca_mascara)

    def busca_mascara():
        poner('I_OK', 0)

        def ref(k):
            pars.parsear_ref('I_POS', 'I_REF', 'I_REFOK')
            si('I_REFOK', lambda: copiar('I_REF', 'I_START'))
            si('I_REFOK', lambda: poner('I_OK', 1))
            if k == b'/SMask':
                si('I_REFOK', lambda: poner('I_SMK', 1))
        for k in (b'/SMask', b'/Mask'):
            def mira(k=k):
                pars.scan_key_dict('I_IOBJ', k, 'I_POS', 'I_FOUND')
                si('I_FOUND', lambda: ref(k))
            si_cero('I_OK', mira)

        def halla():
            pars.resolver_objeto_off('I_START', 'I_MOBJ', 'I_FOUND')
            si('I_FOUND', lambda: b.add(c['I_QUE'], 1))

            def matte():
                pars.scan_key_dict('I_MOBJ', b'/Matte', 'I_POS', 'I_FOUND')
                si('I_FOUND', lambda: copiar('I_POS', 'I_MTPOS'))
            copiar('I_SMK', 'I_F1')
            si('I_F1', matte)
        si('I_OK', halla)

        def dentro():
            """/SMaskInData: la opacidad va en la propia imagen"""
            pars.scan_key_dict('I_IOBJ', b'/SMaskInData', 'I_POS', 'I_FOUND')
            si('I_FOUND', lambda: pars.leer_entero('I_POS', 'I_ALFA', 'I_F1'))

            def hay():
                poner('I_ALFA', 1)
                copiar('I_IOBJ', 'I_MOBJ')
                b.add(c['I_QUE'], 1)
            copiar('I_ALFA', 'I_F2')
            si('I_F2', hay)
        si_cero('I_OK', dentro)
    caso('I_TIPO', 1, es_imagen)
    b.while_(c['I_QUE'], pasada)

    def color_matte():
        for pos, que in (('I_CSPOS', 'pide_color'), ('I_MTPOS', 'pide_valores')):
            fun.pon('FNPOS', c[pos])
            fun.corre(que)
            fun.atiende()
        fun.corre('color')
        for n, de in (('IMMR', 'FKR'), ('IMMG', 'FKG'), ('IMMAZ', 'FKB')):
            pin_de(n, de)
        fun.saca('FNOK', c['I_F1'])
        si('I_F1', lambda: pk('IMMAT', 1))
    poner('I_VAL', 0)
    pars.menor('I_VAL', 'I_CSPOS', 'I_F1')
    pars.menor('I_VAL', 'I_MTPOS', 'I_F2')
    pars.y('I_F1', 'I_F2', 'I_F3')
    si('I_F3', color_matte)
    # 11.6.5.3: la /SMask de la imagen sustituye a la del estado gráfico
    pars.o('I_SMK', 'I_ALFA', 'I_F1')
    si('I_F1', lambda: b.clear(pin('MSK')))
    saca('IMHAY', 'I_F1')
    si('I_F1', lambda: corre('pinta'))
    si_cero('I_F1', lambda: b.clear(pin('IMZ')))
    copiar('I_LENG', 'LEN')
    poner('I_CURSOR', 0)
