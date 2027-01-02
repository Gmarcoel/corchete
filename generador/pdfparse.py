"""Analizador de PDF en Brainfuck puro, emitido con las macros de bfasm.

Lee un PDF previamente cargado en la cinta (cada byte guardado como su valor
más uno, con un cero al final) y localiza la página pedida:

  - busca `startxref` en los últimos 256 bytes (con recorrido completo de
    reserva si no está) y recorre la cadena de secciones xref (`/Prev` y
    `/XRefStm`), con tope de 16 secciones;
  - admite xref clásica por subsecciones (resolución perezosa de cada entrada),
    xref streams (`/Type /XRef`, `/W`, `/Index` con hasta 4 rangos, entrada
    tipo 0/1/2, `/Filter /FlateDecode`) y object streams (`/ObjStm`, `/N`,
    `/First`, FlateDecode), con los objetos comprimidos copiados a una zona
    auxiliar y caché del último ObjStm;
  - sigue `/Root -> /Pages -> /Kids -> /Page` hasta la página pedida,
    heredando `/MediaBox` por el camino; con `PAGINA == 0` (CONSULTA) solo
    lee el `/Count` del nodo raíz `/Pages` (o 1 si es `/Page`) sin recorrer el
    árbol ni extraer contenido, y escribe `BFPAG N`;
  - lee `/Contents` (referencia directa o array) y concatena los streams en
    una matriz indexada O(1) de la región lineal, descomprimiendo con
    `flate.py` (streaming, sin buffers intermedios) si llevan
    `/Filter /FlateDecode`.

El host puede mandar `LEN` (tamaño del PDF) como tercer campo de la cabecera
(`LADO PAGINA LEN\n`): con él se evita medir el PDF buscando el NUL final y
buscar `startxref` se limita a los últimos 256 bytes. Sin `LEN` (cabecera
antigua de dos campos) se mide el PDF antes de buscar.

Deja el resultado en celdas propias: `MB0..MB3`, `CLEN`, `OK`, `BLANCA`,
`VALIDO`, `NPAGES`, `CONSULTA`, `/Group` (`PG_S/PG_I/PG_K/PG_CS`) y las celdas
`I_*` de imagen, además de las del parseo v0.12 y Form XObjects.

Disposición final coherente (cinta de 32 M celdas = 256 MiB):

  - layout compacto estático: dirección física < `ARENA_FIS`;
  - región lineal física == lógica desde `LINEAL_LOG = 12 000`: caché de
    formularios (12 000..~16 420), captura de rectángulos (16 551..18 000),
    matriz de contenido indexada (`CONT_A = 262 000`, `CONT_BASE = 364 655`,
    `CONTENT_MAX = 102 400`) y tablas de `flate.py` (`FLATE_OFF = 365 679`,
    hasta ~506 679, con `FLATE_IDX/FLATE_TMP` en 431 316/431 317);
  - arena de paso 2: `física = ARENA_FIS + 2 * (lógica - ARENA_LOG)` con
    `ARENA_LOG = 20 000 000`. `STATE_BASE = 20 000 000` con
    `ESTADO_CELDAS = 1400` celdas contiguas (unas 1056 usadas tras OCG/robustez/rangos/filtros/anotaciones, física 7000..9392),
    `INFLATE_WORK = 20 000 768` (física 8536..11 020) y las 20 celdas
    `TXA_*` del texto v0.14 en la arena (física 11 096..11 136);
  - `PDF_BASE = 20 252 000` (física 511 000) con `PDF_MAX = 4 770 000`
    bytes (el mayor que cabe con holgura con todas las features: sólo queda
    margen para ~148 celdas lógicas más) más `AUX_MAX = 131 072` para
    objetos comprimidos copiados; a continuación, los arrays de cabecera
    ObjStm (`OBJ_HDR_MAX = 4096` cada uno), `IMG_BASE` (`IMG_MAX = 131 072`
    más paleta Indexed de 768), Forms (`FORM_CONTENT_BASE` + 8 × 102 400 =
    819 200 celdas) y el bloque de texto v0.14 (`TEXT_ARENA_BASE`: SBUF 512,
    FB 1 000 000 y PAL 192). La última celda lógica (`FB_LAST_LOG`, física
    16 776 920) queda por debajo de 16 777 216; los asserts de este módulo y
    de lector.py lo comprueban al construir.
  - al final de la cinta, la tabla de objetos (`OT_VAL` y `OT_TIPO`, `OT_MAX`
    objetos) y el flujo de objetos descomprimido (`OSBUF_BASE`).  Un xref stream
    pasa a la tabla según se descomprime, sin guardarse (`imagen_bf`).
"""

import bodega as _bodega
import memo as _memo
import enlinea_bf as _enlinea
import hojas
import infla
import inflate
import flate
import filtros
import filtros_stream
import indice
import tarjetas
import cache_persistente
from color_pdf import resumen_nombre


ARENA_LOG = 20_000_000
ARENA_FIS = 915_000
STATE_BASE = ARENA_LOG
ESTADO_CELDAS = 1400
INFLATE_WORK = STATE_BASE + ESTADO_CELDAS
PDF_BASE = ARENA_LOG + 500_000
PDF_MAX = 3_730_000
# Las coordenadas de las cajas de página se guardan en diezmilésimas de punto
# (las 4 decimales de las tiras de digitos.py); mientras se comparan llevan
# este sesgo para no arrastrar el signo.
UNIDAD_CAJA = 10_000
SESGO_CAJA = 10 ** 15
# v0.16: ventana de lectura por rangos en modo interactivo (BFRANG).
PDF_VENTANA = 262_144
# Lo que se pide para mirar un objeto suelto: la ventana entera cuesta medio
# milisegundo y para una página hacen falta decenas.
PDF_VENTANILLA = 16_384
PDF_ATRAS = 4096                # de ellos, los de antes: se salta mucho hacia atrás
PDF_PEAJE = 65_536              # lo que cuesta ir al fichero, en octetos leídos
PDF_ENTERO = 1 << 20            # hasta aquí se pide de una vez
AUX_MAX = 3 * 131_072 + 128
NOMBRES_MAX = 1 << 18            # lo que se recorre de un diccionario de recursos
# si se trae por ir más deprisa, que detrás quede sitio para las copias de los
# objetos comprimidos y para descomprimir funciones
PDF_HOLGADO = PDF_MAX - AUX_MAX - (1 << 19)
OBJ_HDR_MAX = 4096
OBJ_NUMS_BASE = PDF_BASE + PDF_MAX + AUX_MAX + 64
OBJ_OFFS_BASE = OBJ_NUMS_BASE + OBJ_HDR_MAX + 64
IMG_BASE = OBJ_OFFS_BASE + OBJ_HDR_MAX + 64
IMG_MAX = 131_072
IMG_PAL_MAX = 768
FORM_CONTENT_BASE = IMG_BASE + IMG_MAX + 64
FORM_MAX_DEPTH = 16
# Los contenidos de los Forms abiertos van seguidos, cada uno tras el de fuera,
# al final de la cinta: FORM_ORIGEN es donde empiezan, contado desde aquí, y
# FORM_TOTAL lo que cabe.  En este bloque queda solo el del /AP de una anotación.
FORM_CONTENT_MAX = 49_152
FORM_AP_MAX = FORM_MAX_DEPTH * FORM_CONTENT_MAX
SMASK_BUF_BASE = FORM_CONTENT_BASE + FORM_AP_MAX + 64
SMASK_BUF_MAX = 8192
TEXT_ARENA_BASE = SMASK_BUF_BASE + SMASK_BUF_MAX + 64
FB_LOG = TEXT_ARENA_BASE + 576
LADO_MAX = 1024                 # el benchmark y las ventanas piden algo más de 1000
FB_MAX_PX = LADO_MAX * LADO_MAX
SBUF_MAX = 1 << 16              # cadena que se enseña; las más largas se cortan
SBUF_LOG = FB_LOG + FB_MAX_PX - SBUF_MAX
# El lienzo es el del pintor (lector.FB_LOG): este hueco es de las secciones de
# la xref y de los búferes del analizador.
OT_NUEVO = 1_000_000            # se suma al tipo si manda sobre la xref clásica
XREF_ADELANTO = 128             # entradas que se apuntan por ventana leída
# Secciones de la xref clásica: primera entrada, primer objeto y cuenta.
SEC_MAX = 4096
SEC_EPOS = FB_LOG
SEC_START = SEC_EPOS + SEC_MAX
SEC_CNT = SEC_START + SEC_MAX
# Flujos de objetos que encuentra la reconstrucción.
RSTM_BASE = SEC_CNT + SEC_MAX
RSTM_MAX = 4096
# Los tramos de /Index de un xref stream: primeros objetos y cuentas.
XRIDX_BASE = RSTM_BASE + RSTM_MAX + 64
XRIDX_MAX = 32_768
# Contenido opcional: estado de los grupos y pila de las expresiones /VE.
OCG_TAB = XRIDX_BASE + 2 * XRIDX_MAX + 64
OCG_TAB_N = 24_000
OCG_VE_MAX = 500
OCG_VE_OP = OCG_TAB + OCG_TAB_N + 16
OCG_VE_ACC = OCG_VE_OP + OCG_VE_MAX + 1
OCG_VE_RET = OCG_VE_ACC + OCG_VE_MAX + 1
OCG_VE_NUM = OCG_VE_RET + OCG_VE_MAX + 1
# Las Type3 que se están pintando, una dentro de otra.
T3_PILA = OCG_VE_NUM + OCG_VE_MAX + 16
T3_PILA_ANCHO = 256
# CMaps y demás flujos cortos de las fuentes, ya descomprimidos.
FLUJO_LOG = T3_PILA + (FORM_MAX_DEPTH + 1) * T3_PILA_ANCHO + 16
FLUJO_MAX = 860_000
assert FLUJO_LOG + FLUJO_MAX < SBUF_LOG
PAL_LOG = FB_LOG + FB_MAX_PX + 64
PAL_MAX = 64
PAL_R_LOG = PAL_LOG
PAL_G_LOG = PAL_LOG + PAL_MAX
PAL_B_LOG = PAL_LOG + 2 * PAL_MAX
FB_LAST_LOG = PAL_B_LOG + PAL_MAX
# Streaming de imagenes grandes (v0.18): celdas de estado, acumuladores y
# salida RGB/mini-mascara en la arena de paso 2, por encima del bloque de
# texto.  La cinta se amplia a 32 M celdas (256 MiB) en bf2c.py/interprete.c;
# los pixeles de la imagen original NO se guardan: solo el resultado
# reescalado al tamano de pagina (como mucho 1 M de pixeles de salida).
STREAM_BASE = FB_LAST_LOG + 21
STREAM_SCALARS = 192
STREAM_AUX_MAX = 4096
STREAM_ACC_R = STREAM_BASE + STREAM_SCALARS
STREAM_ACC_G = STREAM_ACC_R + STREAM_AUX_MAX
STREAM_ACC_B = STREAM_ACC_R + 2 * STREAM_AUX_MAX
STREAM_ACC_C = STREAM_ACC_R + 3 * STREAM_AUX_MAX
STREAM_ROWBUF = STREAM_ACC_R + 4 * STREAM_AUX_MAX
STREAM_OUT_BASE = STREAM_ROWBUF + 3 * STREAM_AUX_MAX
STREAM_OUT_PX = 1000 * 1000
STREAM_LAST_LOG = STREAM_OUT_BASE + 3 * STREAM_OUT_PX - 1
STREAM_MAX_DIM = 2_000_000
# Arena de coeficientes del DCTDecode progresivo (SOF2): una celda lógica
# por coeficiente, justo tras el bloque de streaming de imágenes grandes y
# dentro de la misma arena de paso 2 (física = 7000 + 2*(lógica-20M)).
DCT_COEF_LOG = 32_000_000
DCT_COEF_CELDAS = 1_200_000
FORM_TOTAL = 4_000_000
FORM_FIN = 97_000_000
FORM_FIS = FORM_FIN - 64 - 2 * FORM_TOTAL
FORM_ORIGEN = (FORM_FIS - ARENA_FIS) // 2 - (FORM_CONTENT_BASE - ARENA_LOG)
# Al final de la cinta, la tabla de objetos.  OT_VAL[n]/OT_TIPO[n]:
# desplazamiento (tipo 1) o flujo de objetos (tipo 3 + índice) del objeto n;
# tipo 2 = libre y 0 = no está.  Detrás, el flujo de objetos descomprimido.
OT_MAX = 5_000_000
OT_VAL = ARENA_LOG + (FORM_FIN - ARENA_FIS) // 2 + 64
OT_TIPO = OT_VAL + OT_MAX
OSBUF_BASE = OT_TIPO + OT_MAX + 64
OSBUF_MAX = 1_048_576
# El trozo de contenido de la página, donde el pintor puede leerlo (camino_bf).
CONT_STREAM_MAX = 24_576
CONT_STREAM_LOG = OSBUF_BASE + OSBUF_MAX + 64
ABIERTOS_LOG = CONT_STREAM_LOG + CONT_STREAM_MAX + 64
# Detrás van los niveles de recorte y las capas del pintor, a página por plano:
# un grupo dentro de otro gasta hasta tres (recorte, capa y máscara).
RECORTE_PLANOS = 36
RECORTE_FIS = ARENA_FIS + 2 * (ABIERTOS_LOG + 256 - ARENA_LOG) + 80
TAPE_CELDAS = 316_000_000
assert ARENA_FIS + 2 * (ABIERTOS_LOG + 256 - ARENA_LOG) < TAPE_CELDAS
assert ARENA_FIS + 2 * (OSBUF_BASE + OSBUF_MAX + 64 - ARENA_LOG) < TAPE_CELDAS
assert (ARENA_FIS + 2 * (DCT_COEF_LOG + DCT_COEF_CELDAS - 1 - ARENA_LOG)
        < TAPE_CELDAS), 'la arena de coeficientes DCT no cabe en la cinta'
# Runtime de patrones de teselado (patron_bf.py).  El contenido de una celda
# se lee una vez, al elegir el patron, y usa la arena de los coeficientes DCT,
# que solo vale mientras se descodifica una imagen.  Lo demas va detras.
PAT_STREAM_BASE = DCT_COEF_LOG
PAT_STREAM_CAP = 786_432       # lo que cabe tambien ejecutada, como Form
assert PAT_STREAM_CAP < DCT_COEF_CELDAS
PAT_CAJAS_CAP = 8_192           # contenido que se pasa tambien a cajas
PAT_OPS_BASE = DCT_COEF_LOG + DCT_COEF_CELDAS + 64
PAT_OP_STRIDE = 12
PAT_MAX_OPS = 1_024
PAT_DESC_BASE = PAT_OPS_BASE + PAT_MAX_OPS * PAT_OP_STRIDE + 64
PAT_DESC_STRIDE = 56
PAT_MAX_PAT = 256
PAT_BM_BASE = PAT_DESC_BASE + PAT_MAX_PAT * PAT_DESC_STRIDE + 64
PAT_BM_W = 64
PAT_BM_H = 32
PAT_BM_CELLS = PAT_BM_W * PAT_BM_H
PAT_LAST_LOG = PAT_BM_BASE + PAT_BM_CELLS - 1
assert (ARENA_FIS + 2 * (PAT_LAST_LOG - ARENA_LOG) < TAPE_CELDAS), (
    'el runtime de patrones no cabe en la cinta')
assert (ARENA_FIS + 2 * (STREAM_LAST_LOG - ARENA_LOG) < TAPE_CELDAS), (
    'el streaming de imagenes no cabe en la cinta')

# Región lineal (dirección física == lógica) por debajo de la arena:
# caché/captura de formularios (12 000..18 000), matriz de contenido indexada
# (CONT_A = 262 000, CONT_BASE = 364 655) y tablas de flate.py
# (FLATE_OFF = 365 679 .. ~506 679), justo antes del PDF físico (511 000).
LINEAL_LOG = 12_000
# Cachés persistentes entre páginas (v0.17): la página ya parseada se guarda
# con su PAGEOFF, MediaBox, /Resources resuelto y /Group para no volver a
# recorrer el árbol de páginas ni la xref en scroll hacia atrás/adránta.
# Relocalizada en 92 000..92 160 (la zona 20 000..69 792 la ocupa la cadena
# de filtros FILT_SRC/FILT_DST/FILT_WORK de pdf_avanzado).
PAGE_CACHE_SLOTS = 8
# pagina, PAGEOFF, MB0..3, RES_PAGE, RES_OK, PG_S/I/K/CS, MROT, MUU,
# MB_S0..3, PWM, PHM
PAGE_CACHE_STRIDE = 20
CACHE_PERSIST_BASE = LINEAL_LOG + 80_000
PAGE_CACHE_BASE = CACHE_PERSIST_BASE
CACHE_PERSIST_FIN = PAGE_CACHE_BASE + PAGE_CACHE_SLOTS * PAGE_CACHE_STRIDE
CACHE_PERSIST_END = LINEAL_LOG + 100_000   # límite antes de OCG/CONT
assert CACHE_PERSIST_FIN <= CACHE_PERSIST_END
assert PAGE_CACHE_BASE + PAGE_CACHE_SLOTS * PAGE_CACHE_STRIDE <= LINEAL_LOG + 101_000
# Celdas del parser que no caben en el estado de arena (ESTADO_CELDAS):
# se colocan en un bloque lineal libre entre la cola de sesion
# (112 000..112 063) y el contenido (159 600..).  El layout fisico de
# lector.py debe declarar este bloque en `bloques_lineales`.
PARSER_EXTRA_BASE = LINEAL_LOG + 102_000
PARSER_EXTRA_MAX = 512
assert PARSER_EXTRA_BASE + PARSER_EXTRA_MAX < LINEAL_LOG + 129_900
CONTENT_MAX = 102_400
# Tope de bytes expandidos por stream de contenido (proteccion frente a
# bombas de descompresion).  No se guardan: pasan a trozos.
LIMITE_SALIDA_CONTENIDO = 8_000_000_000
CONT_A = LINEAL_LOG + 250_000
CONT_BASE = CONT_A + 256 + CONTENT_MAX - 1
CONT_TMP = CONT_A + 1
CONT_IDX = CONT_A + 2
CONT_AUX = CONT_A + 3
FLATE_OFF = CONT_BASE + 1024
FLATE_IDX = FLATE_OFF + 65_637
FLATE_TMP = FLATE_OFF + 65_638
# Contenido de página en streaming: la cinta solo guarda un trozo (chunk)
# de CONT_STREAM_MAX bytes, en CONT_STREAM_LOG; el decodificador reanudable
# (flate.py) y el lector de streams viven en el hueco libre del bloque de
# contenido.  El bloque lineal _CONT de lector.py cubre 159 500..365 000 y
# FLATE_STREAM_OFF ocupa 162 000..~302 710.
CONT_STREAM_A = CONT_BASE - CONT_STREAM_MAX - 255
FLATE_STREAM_OFF = LINEAL_LOG + 150_000
# Zonas de trabajo de los filtros en streaming (pull/predictor) dentro del
# bloque lineal de contenido ya reservado (sin mover el layout fisico):
#   * hueco 159 500..161 999 (antes de FLATE_STREAM_OFF): estados pequeños
#     (ASCIIHex/ASCII85/RunLength y predictor de contenido con fila<=1024);
#   * hueco 302 712..315 246 (entre el estado de flate.py y el corredor del
#     chunk): estado de LZW en streaming (diccionario y pila indexados).
ST_AHX_OFF = 159_520
ST_A85_OFF = 159_604
ST_RL_OFF = 159_700
ST_PRED_OFF = 159_800
ST_LZW_OFF = 302_720
_ST_PRED_MAX_ROW = filtros_stream.MAX_FILA_PRED
_ST_PRED_MAX_BPP = filtros_stream.MAX_BPP_PRED
assert ST_AHX_OFF + filtros_stream.tamano_flujo('asciihex') <= ST_A85_OFF
assert ST_A85_OFF + filtros_stream.tamano_flujo('ascii85') <= ST_RL_OFF
assert ST_RL_OFF + filtros_stream.tamano_flujo('runlength') <= ST_PRED_OFF
assert ST_PRED_OFF + filtros_stream.disposicion_predictor(
    work=0, max_row=_ST_PRED_MAX_ROW,
    max_bpp=_ST_PRED_MAX_BPP)['TAM_TRABAJO'] <= FLATE_STREAM_OFF
assert ST_LZW_OFF > FLATE_STREAM_OFF + 140_000
assert (ST_LZW_OFF + filtros_stream.tamano_flujo('lzw')
        <= CONT_STREAM_A - CONT_STREAM_MAX - 2)
assert CONT_A - CONTENT_MAX - 2 > LINEAL_LOG + 101_000
assert CONT_BASE - (CONTENT_MAX - 1) > CONT_A + 3
assert FLATE_OFF > CONT_BASE
assert FLATE_IDX > FLATE_OFF and FLATE_TMP == FLATE_IDX + 1
assert FLATE_OFF + 141_000 < ARENA_FIS + 2 * (PDF_BASE - ARENA_LOG)
assert FLATE_OFF + 141_000 < TAPE_CELDAS
assert FLATE_STREAM_OFF + 141_000 < CONT_STREAM_A - CONT_STREAM_MAX - 2
assert (ARENA_FIS + 2 * (FB_LAST_LOG - ARENA_LOG) < TAPE_CELDAS), (
    'la arena no cabe en la cinta de 32 M celdas')
assert (ARENA_FIS + 2 * (PDF_BASE + PDF_MAX + AUX_MAX - ARENA_LOG)
        < ARENA_FIS + 2 * (FB_LAST_LOG - ARENA_LOG))
REGIONES = None
# Presupuesto de la cadena de filtros en BF (camino de streams con /Filter):
# `CONTENT_MAX` (100 KiB) sigue siendo el cupo del contenido Flate en
# streaming y del contenido plano.  Los filtros no Flate / cadenas con
# predictor / Flate + predictor usan una zona plana contigua en la región
# lineal libre 20 000..111 999 (entre la captura de Form y la cola de
# sesión): src 20 000..28 191, dst 28 200..36 391 y work 36 400..~65 657
# para CAP_FILTRO = 8192.  Todo el pipeline se emite una sola vez por tipo
# de filtro; el resultado final queda en FILT_SRC con longitud en FILT_LA.
CAP_FILTRO = 8192
FILT_SRC = 20_000
FILT_DST = 28_200
FILT_WORK = 36_400
FILT_LA = 18_500          # celdas planas de control (región lineal libre)
FILT_LB = 18_501
FILT_CC = 18_502
FILT_CIDX = 18_503
FILT_CVAL = 18_504
FILT_UC = 18_505
FILT_UD = 18_506
FILT_UE = 18_507
FILT_UF = 18_508
FILT_UG = 18_509
FILT_UH = 18_510
FILT_UI = 18_511
FILT_UJ = 18_512
FILT_UK = 18_513
FILT_UL = 18_514
assert FILT_SRC > 18_514
assert FILT_SRC + CAP_FILTRO + 8 <= FILT_DST
assert FILT_DST + CAP_FILTRO + 8 <= FILT_WORK
assert FILT_WORK + CAP_FILTRO + 25_200 < 100_000
assert FILT_WORK + CAP_FILTRO + 25_200 <= PAGE_CACHE_BASE
assert FILT_UL < FILT_SRC


def _layout_flujo(filtro):
    off = {'asciihex': ST_AHX_OFF, 'ascii85': ST_A85_OFF,
           'runlength': ST_RL_OFF, 'lzw': ST_LZW_OFF}[filtro]
    return filtros_stream.disposicion_flujo(filtro, work=off)


def _layout_pred_stream():
    return filtros_stream.disposicion_predictor(
        work=ST_PRED_OFF, max_row=_ST_PRED_MAX_ROW,
        max_bpp=_ST_PRED_MAX_BPP)



class Parser:
    """Emite el analizador de PDF sobre un BF y guarda sus celdas."""

    def __init__(self, b, pagina_addr, len_addr=None, primera=None,
                 rango=None, tamano=None, cifrado_bf=None):
        self.b = b
        self.c = {}
        # Runtime BF opcional de cifrado (cifrado_bf.CifradoRuntimeBF).  Si
        # es None (por defecto) no se emite nada de cifrado en el Parser.
        self.cifrado_bf = cifrado_bf
        self.n = 0
        self.pagina = pagina_addr
        self.len_addr = len_addr
        # v0.16: sesión persistente y lectura por rangos.  `primera` es una
        # celda del lector (1 solo en la primera página: cargar PDF y xref);
        # `rango` (MODO_RANGO) y `tamano` (PDF_TAM) activan BFRANG.
        self.primera = primera
        self.rango = rango
        # Función (celda del largo, celda del resultado) que descifra el PDF de
        # la cinta; la pone el lector.
        self.infla = None       # infla.py; lo pone el lector
        self.infla2 = None      # el de `descomprime`
        self.hojas = None       # hojas.py, para los árboles muy hondos
        self.cifra = None
        self.memo = None            # memo.py; lo pone el lector
        self.previa = None          # infla.Previa; lo pone el lector
        self.bodega = None          # dónde empieza la copia aparte
        self.bodega_ocupada = None  # celda: 1 si tiene otra cosa
        self.destexto = None
        self.PDF, self.PDF_TOPE = PDF_BASE, PDF_MAX
        self.tintas = None      # DeviceCMYK a RGB
        # Lo que haya que hacer con PAGEOFF puesto (las anotaciones).
        self.al_empezar_pagina = None
        self.tamano = tamano
        self.definir_celdas()
        self.rango_host = rango
        if rango is not None:
            self.rango = self.c['RG_MODO']

    def nueva(self, nombre):
        """Reserva una celda con nombre para el analizador.

        Las primeras ESTADO_CELDAS viven en la arena de estado; si el
        parser completo (con el runtime de anotaciones/widgets) necesita
        mas, las siguientes van al bloque lineal PARSER_EXTRA_BASE.  Asi
        `self.n` sigue midiendo solo las celdas de arena y no se pisa
        INFLATE_WORK.
        """
        assert nombre not in self.c, nombre
        if self.n < ESTADO_CELDAS:
            addr = STATE_BASE + self.n
            self.n += 1
        else:
            if not hasattr(self, 'n_extra'):
                self.n_extra = 0
            addr = PARSER_EXTRA_BASE + self.n_extra
            assert self.n_extra < PARSER_EXTRA_MAX, (nombre, self.n_extra)
            self.n_extra += 1
        self.c[nombre] = addr
        return addr

    def _asegurar_celdas(self, *nombres):
        """Crea celdas RT_* opcionales si el llamador no las inyecto.

        En el lector completo `lector.py` inyecta estas celdas en el hueco
        estatico para no gastar celdas de la arena del parser; las pruebas
        que construyen un `Parser` aislado pueden llamar sin inyeccion.
        """
        for nombre in nombres:
            if nombre not in self.c:
                self.nueva(nombre)

    def definir_celdas(self):
        """Reserva todas las celdas de estado y trabajo del analizador."""
        nombres = [
            'ANCLA', 'DTMP', 'AR_ANC', 'AR_T0', 'AR_T1', 'AR_T2', 'T0', 'T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7',
            'C10', 'C32', 'C48', 'C58', 'C64', 'C96', 'C100', 'C123', 'C128', 'C255', 'CXMAX1', 'IFC',
            'POS', 'LEN', 'REM', 'C', 'FLAG', 'FLAG2', 'Z', 'Z2',
            'F1', 'F2', 'F3', 'F4', 'F5', 'F6', 'F7', 'F8',
            'AFTER', 'MS', 'XOFF', 'PREVX', 'CHAIN', 'CHAINC',
            'ROOT', 'ROOTS', 'PAGES', 'CUR', 'TARGET', 'OFF', 'OKOFF',
            'TYPE', 'PAGEOFF', 'PAGEFOUND', 'INHF', 'RUN',
            'OUT', 'FAIL',
            'MB0', 'MB1', 'MB2', 'MB3', 'MB_TMP0', 'MB_TMP1', 'MB_TMP2',
            'MB_TMP3', 'MB_POS', 'MB_FOUND', 'MB_OK', 'MB_C', 'MB_F1',
            'S_POS', 'S_STATE', 'S_STOP', 'S_FOUND', 'S_OUT', 'S_CONT',
            'S_C', 'S_F1', 'S_F2', 'S_F3', 'S_F4', 'S_OLD', 'S_OLD2', 'B_OLD',
            'SK_C', 'SK_F1', 'SK_F2', 'SK_F3', 'SK_F4',
            'W_C', 'W_F1', 'W_F2', 'W_F3', 'W_F4', 'W_F5', 'W_COND',
            'N_OUT', 'N_OK', 'N_D', 'N_FLAG', 'N_DIG', 'N_C', 'N_TMP',
            'N_F1', 'N_F2', 'N_F3', 'N_F4', 'N_F5', 'N_OLD', 'N_PHASE',
            'R_GEN', 'R_OK1', 'R_OK2', 'R_C', 'R_F1', 'R_F2',
            'P_C', 'P_F', 'P_Z',
            'X_START', 'X_COUNT', 'X_J', 'X_OFF', 'X_GEN', 'X_C',
            'X_OK1', 'X_OK2', 'X_F1', 'X_F2', 'X_F3', 'X_F4', 'X_F5',
            'X_TABLE', 'X_FOUND', 'X_CONT',
            'TR_POS', 'TR_ROOTPOS', 'TR_PREVPOS', 'TR_CONT', 'TR_RS',
            'TR_PS', 'TR_GT', 'TR_C', 'TR_F1', 'TR_F2', 'TR_F3', 'TR_F4',
            'TR_F5', 'TR_F6', 'TR_OLD1', 'TR_OLD2', 'TMPOS_R', 'TMPOS_P',
            'TN_POS', 'TN_FOUND', 'TN_C', 'TN_F1', 'TN_F2', 'TN_F3',
            'TN_OK', 'TN_TMP',
            'K_POS', 'K_FOUND', 'K_REF', 'K_OK', 'K_TYPE', 'K_CNT', 'K_VIS',
            'K_KIDS', 'K_KIDOFF', 'K_OK2', 'K_OK3', 'K_C', 'K_F1',
            'K_F2', 'K_F3', 'K_F4', 'K_F5', 'K_F6', 'K_F7', 'K_CN_POS',
            'K_CN_FOUND', 'CN_POS', 'CN_FOUND', 'CN_C', 'CN_F1',
            'CN_F2', 'CN_F3', 'CN_ARR', 'CN_HAVE', 'CN_READY', 'CN_NUM',
            'CN_OK', 'CN_DIRECT',
            'ST_OFF', 'ST_OK', 'ST_POS', 'ST_FOUND', 'ST_LEN', 'ST_DPOS',
            'ST_LPOS', 'ST_LFOUND', 'ST_LOK', 'ST_FPOS', 'ST_FFOUND',
            'ST_FLATE', 'ST_C', 'ST_F1', 'ST_F2', 'ST_F3', 'ST_F4',
            'ST_I', 'ST_REM', 'ST_SRC', 'ST_DST', 'ST_Z', 'FL_OUT',
            'ST_POS2', 'ST_FOUND2', 'ST_LOK2', 'ST_MAXOUT', 'ST_TRUNC', 'ST_MAXLEN',
            'OK', 'BLANCA', 'CLEN', 'VALIDO',
            'C0', 'C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C16', 'C20', 'C256',
            'NXS', 'NCLS', 'XREFSTM',
            'TR_XSS', 'TR_XSPOS', 'TR_OLD3',
            'SEC1', 'SEC2', 'SEC3', 'SEC4',
            'LK_EPOS', 'LK_START', 'LK_CNT', 'LK_POS', 'LK_IDX',
            'LK_T', 'LK_OK', 'LK_OFF', 'LK_D', 'LK_F', 'LK_FOUND',
            'LK_TOPE', 'LK_NUM', 'LK_LIM', 'LK_G', 'RG_NUEVA',
            'DEC_VALID', 'DEC_W0', 'DEC_W1', 'DEC_W2',
            'DEC_ROWSZ', 'DEC_ROW', 'DEC_SIZE', 'DEC_NI',
            'DEC_RANGE', 'DEC_BASE', 'DEC_ROWIDX', 'DEC_POS',
            'DEC_LEN', 'DEC_DPOS', 'DEC_FLATE', 'DEC_FOUND',
            'DEC_ST', 'DEC_SF', 'DEC_TP', 'DEC_F1', 'DEC_F2',
            'DEC_T', 'DEC_ROFF', 'DEC_BI', 'DEC_VAL', 'DEC_WID',
            'DEC_LENOUT', 'DEC_TMP', 'DEC_I', 'DEC_REM', 'DEC_SRC', 'DEC_ROWSZ2', 'DEC_BASE2', 'DEC_ROW2',
            'OS_F1', 'OS_F2',
            'XS_J', 'XS_ROW',
            'XS_POS', 'XS_C', 'XS_I2', 'XS_FOUND', 'XS_T',
            'XS_F1', 'XS_F2', 'XS_F3', 'XS_F4', 'XS_F5',
            'OS_NUM', 'OS_IDX', 'OS_OFF', 'OS_OK', 'OS_N', 'OS_FIRST',
            'OS_TPOS', 'OS_X', 'OS_Y', 'OS_K', 'OS_SPOS', 'OS_SEND',
            'OS_GOT', 'OS_LEN', 'OS_FLATE', 'OS_DPOS', 'OS_SRC',
            'OS_I', 'OS_REM', 'OS_C', 'OS_TMP', 'OS_HPOS', 'OS_HC',
            'OS_DIG', 'OS_ACC', 'OS_VAL', 'OS_AUX', 'OS_POS',
            'OS_LP', 'OS_FOUND', 'OS_OK2', 'OS_CNT', 'OS_PAIR',
            'CONSULTA', 'RG_LISTA', 'RG_FIJA', 'NPAGES', 'NP_OFF', 'NP_OK', 'NP_TYPE', 'NP_F1',
            'NP_F2', 'NP_POS', 'NP_FOUND', 'NP_OK2',
            'OS_CACHED', 'OS_CNUM', 'OS_CN', 'OS_CFIRST', 'OS_CLEN',
            'OS_CSTART', 'OS_CEND', 'OS_CBYTE', 'OS_LIMIT',
            'HDR_I', 'HDR_NUM', 'HDR_OFF', 'HDR_TMP',
            'DEC_OK', 'DEC_IDX', 'C4096', 'C102400',
            'OS_LENOUT', 'C_AUXMAX',
            'Y_T1', 'Y_T2', 'Y_T3', 'Y_T4', 'Y_T5',            # Celdas añadidas por las integraciones del lector principal
            # (imágenes I_*, nombres/hash, recursos heredados, Forms).
            'BBOX_M0', 'BBOX_M1', 'BBOX_M2', 'BBOX_M3', 'BBOX_S0', 'BBOX_S1', 'BBOX_S2', 'BBOX_S3',
            'C1000', 'C33', 'C47', 'C60', 'C62', 'C91', 'C93', 'DO_C',
            'DO_CH', 'DO_CNT', 'DO_N', 'DO_OK', 'DO_SCAN', 'DO_T0', 'FORM_C', 'FORM_CURRES',
            'FORM_D1', 'FORM_D2', 'FORM_DSTOFF', 'FORM_FLATE', 'FORM_LEN', 'FORM_OBJ', 'FORM_OFF', 'FORM_OK',
            'FORM_OK2', 'FORM_RESPOS', 'FORM_STREAM_LEN', 'FORM_STREAM_POS', 'FORM_TMP', 'FORM_TMP2', 'FORM_BBOX_OK', 'I_ACC', 'I_ACC2',
            'I_B', 'I_BPC', 'I_BYTES', 'I_C', 'I_C10', 'I_C11', 'I_C12', 'I_C2',
            'I_C3', 'I_C4', 'I_C5', 'I_C6', 'I_C7', 'I_C8', 'I_C9', 'I_CNT',
            'I_CS', 'I_CURSOR', 'I_DPOS', 'I_DPOS2', 'I_END', 'I_EQ', 'I_ERR', 'I_F1',
            'I_F2', 'I_F3', 'I_F4', 'I_F5', 'I_FILT', 'I_FOUND', 'I_FOUND2', 'I_FVALID',
            'I_H', 'I_H2', 'I_HI', 'I_HIVAL', 'I_INV0', 'I_INV1', 'I_INV2', 'I_INV3', 'I_DEN', *('I_D%s%d' % (x, i) for i in range(4) for x in 'AB'),
            'I_ISBOX', 'I_LEN', 'I_LFOUND', 'I_LOOP', 'I_LPOS', 'I_MASK', 'I_NAMING', 'I_NC',
            'I_NC2', 'I_NCOMP', 'I_NIB', 'I_NLEN', 'I_NP', 'I_NSH', 'I_OFF', 'I_OFFCUR',
            'I_OK', 'I_OUTLEN', 'I_PALOFF', 'I_PALPOS', 'I_PALTYPE', 'I_PALW', 'I_PDPOS', 'I_POS',
            'I_PRED', 'I_REF', 'I_REFOK', 'I_RH', 'I_RL', 'I_RM', 'I_ROW', 'I_RUN',
            'I_S0', 'I_S1', 'I_SH', 'I_START', 'I_SUB_POS', 'I_SW', 'I_SX', 'I_SY',
            'I_T0', 'I_T1', 'I_T10', 'I_T11', 'I_T12', 'I_T13', 'I_T14', 'I_T15',
            'I_T16', 'I_T17', 'I_T18', 'I_T19', 'I_T2', 'I_T20', 'I_T21', 'I_T22',
            'I_T23', 'I_T24', 'I_T25', 'I_T26', 'I_T27', 'I_T28', 'I_T29', 'I_T3',
            'I_T30', 'I_T31', 'I_T32', 'I_T33', 'I_T34', 'I_T35', 'I_T36', 'I_T37',
            'I_T38', 'I_T39', 'I_T4', 'I_T5', 'I_T6', 'I_T7', 'I_T8', 'I_T9',
            'I_TMP', 'I_TOT', 'I_TOT2', 'I_VAL', 'I_W', 'I_W2', 'I_XL', 'I_XPOS',
            'I_XR', 'I_YL', 'I_YR', 'MATM0', 'MATM1', 'MATM2', 'MATM3', 'MATM4',
            'MATM5', 'MATS0', 'MATS1', 'MATS2', 'MATS3', 'MATS4', 'MATS5', 'MAT_ACC',
            'MAT_ANY', 'MAT_CNT', 'MAT_DIG', 'MAT_FRAC', 'MAT_INT', 'MAT_M', 'MAT_OK', 'MAT_S',
            'MAT_TMP', 'MAT_TMP2', 'NAME_ACC', 'NAME_ACT', 'NAME_HASH', 'NAME_LEN', 'NAME_TMP', 'RES_DEPTH',
            'RES_DICT', 'RES_FOUND', 'RES_LOOP', 'RES_OFF', 'RES_OK', 'RES_OK2', 'RES_PAGE', 'RES_POS',
            'RES_REF', 'X_ACC', 'X_CNT', 'X_DELIM', 'X_DICT', 'X_FLAG', 'X_HAD', 'X_HASH',
            'X_LEN', 'X_MAX', 'X_OK', 'X_POS', 'X_SCAN', 'X_TMP',
        ]
        # imágenes pendientes (imagen_do.py)
        nombres += ['I_PASO', 'I_QUE', 'I_TIPO', 'I_IOBJ', 'I_MOBJ', 'I_FP',
                    'I_LENG', 'I_NPOS', 'C_AUXOS',
                    'I_VIA', 'I_KI', 'I_IDX', 'I_ICC', 'I_PREF', 'I_PVIA',
                    'I_SEP', 'I_BASE', 'I_NET', 'I_COD', 'I_OBJ', 'I_CTPOS',
                    'I_NIV', 'I_GLB', 'I_JOFF',
                    'I_JN', 'I_JCS', 'I_SMD', 'I_ALFA',
                    'I_GEN', 'I_PF', 'I_GPRI', 'I_CSPOS', 'I_DECPOS', 'I_SMK', 'I_MTPOS', 'I_OCS', 'I_ONC']
        nombres += ['PG_POS', 'PG_FOUND', 'PG_F1', 'PG_F2', 'PG_F3',
                    'PG_TMP', 'PG_CH', 'PG_OK', 'PG_S', 'PG_I', 'PG_K', 'PG_CS',
                    'PG_GPOS', 'PG_GFOUND',
                    'FORM_GRUPO_S', 'FORM_GRUPO_I', 'FORM_GRUPO_K',
                    'FORM_GRUPO_CS']
        # Tarjetas de robustez: constantes y temporales del parser.
        nombres += [
            'SATNUM', 'C64S', 'C8192', 'C1024', 'FORM_CAP', 'CONT_CAP',
            'CS_PAGE', 'CS_MODE', 'CS_DONE', 'CS_POS', 'CS_IREM',
            'CS_WPOS', 'CS_WREM', 'CS_REQ',
            'CS_ROFF', 'CS_GLEN', 'CS_GPOS', 'CS_CHUNK_N', 'CS_FL_INIT',
            'CS_FL_PAUSA', 'CS_IMAX', 'CS_OMAX', 'CS_OTOT',
            'CS_BYTE', 'CS_CAP', 'PG_LEIDO',
            # lo que está a medias: 0 la página o el formulario + 1; el
            # nivel al que pertenece el trozo; cuántos trozos van; y dónde
            # se quedó quien abrió otro
            'CS_BLO', 'CS_BLI', 'CS_BLF', 'CS_BLZ', 'MEMO_V', 'MEMO_K', 'MEMO_F', 'MEMO_G',
            'CS_FORMA', 'CS_DUENO', 'CS_TROZO', 'CS_META', 'CS_VPOS',
            'CS_VREM', 'CS_OTRO', 'ST_NOCABE',
            # cómo se empieza un trozo (infla.Contenido), lo que no se ha dado
            # y lo que hay que tirar; si vale infla.py; y lo que queda del
            # primero de dos Flate
            'CS_SALTA', 'CS_SALT0', 'CS_SALTO', 'CS_TIRA', 'CS_PUEDE',
            'CS_DOSN', 'CS_DOSP', 'CS_DOSF', 'FS_DOS', 'FT_LLENO',
            'CS_F1', 'CS_F2', 'CS_F3', 'CS_F4', 'CS_F5',
            'CS_T0', 'CS_T1', 'CS_T2', 'CS_T3', 'CS_TMP',
            'CN_CNT', 'N_POSOK', 'N_SAT', 'W_POSOK', 'S_POSOK',
            'P_LIM', 'X_POSOK', 'TR_POSOK', 'X_SECS', 'X_LIM',
            'LIM1', 'LIM2', 'ST_DPOSOK', 'SEP_SP', 'PDF_CAP', 'R_POSOK',
            # v0.16: ventana de lectura por rangos (BFRANG) y emisión decimal
            'RG_BASE', 'RG_LEN', 'RG_VALID', 'RG_REQ_LEN', 'RG_REL',
            'RG_I', 'RG_REM', 'RG_C', 'RG_ACC', 'RG_PLACE', 'RG_DIG',
            'RG_FLAG', 'RG_START', 'RG_TMP', 'RG_END',
            'RG_F1', 'RG_F2', 'RG_F3', 'RG_F4', 'RG_F5', 'RG_F6', 'RG_F7',
            'RG_F8', 'RG_L0', 'RG_L1', 'RG_L2', 'RG_L3',
            'RG2_BASE', 'RG2_LEN', 'RG2_VALID', 'RG2_END', 'RG_LAST',
            'RG3_BASE', 'RG3_LEN', 'RG3_VALID', 'RG3_END',
            'RG_TENGO',
            'RG_PEDIDO', 'RG_GASTO', 'RG_IDX', 'LK_VALE',
            'RG_ELEG', 'RG_SLOT', 'C_VENT', 'RG_CORTA', 'RG_POCO', 'C_POCO',
            'RG_AL_BASE', 'RG_AL_TAM', 'RG_AL_EB',
            'INF_OFF',
            'RG_P0', 'RG_P1', 'RG_P2', 'RG_P3', 'RG_P4',
            'RG_P5', 'RG_P6', 'RG_P7', 'RG_P8', 'RG_P9',
            # v0.17: caché persistente de páginas y streaming de rangos
            'PC_FLAG', 'PC_IDX', 'PC_FOUND', 'PC_VAL', 'PC_TMP', 'PC_NEXT',
            'PC_PAGE', 'RS_BASE', 'RS_SRC', 'RS_POS', 'RS_EOF', 'RS_TMP',
            'RS_F1', 'RS_F2', 'RS_F3', 'RS_F4', 'RS_F5', 'RS_F6',
            'RSO_REM', 'RSO_TMP',
        ]
        # Estado runtime de OCG (ver OCG.md §4.2): parseo de /OCProperties,
        # resolucion de /Properties /OCMD y tokenizador BMC/BDC/EMC.
        nombres += [
            ' FORM_OCULTO'.strip(), 'OCG_OP_EST', 'OCG_GATE_TMP', 'OCG_TABLA_N',
            'OCG_POS', 'OCG_FOUND', 'OCG_CAT_OFF', 'OCG_CAT_OK', 'OCG_OCPROPS',
            'OCG_CONFIG', 'OCG_OK', 'OCG_OK2', 'OCG_CFG_POS',
            'OCG_REF_NUM', 'OCG_REF_OK', 'OCG_I', 'OCG_IDX', 'OCG_OBJ',
            'OCG_VIS', 'OCG_FOUND_TAB', 'OCG_OFF', 'OCG_ADDR', 'OCG_VAL',
            'OCG_POL', 'OCG_RECURSOS', 'OCG_PROPS_OFF', 'OCG_PROP_OBJ',
            'OCG_PROP_OK', 'OCG_PREV_LEN', 'OCG_PREV_HASH', 'OCG_ANY_ON',
            'OCG_ANY_OFF', 'OCG_COUNT', 'OCG_REST', 'OCG_TMPPOS',
            'OCG_TMPA', 'OCG_TMPB', 'OCG_TMPC', 'OCG_TMPD', 'OCG_TMPE',
            'OCG_TMPF', 'OCG_TMPG', 'OCG_TMPH', 'OCG_PREV2',
            # Evaluacion runtime de OCMD (/OCGs, /P), de valores /OC
            # (referencia o dict inline) y de /OC en Forms/anotaciones.
            'OCG_EVAL_V', 'OCG_EVAL_FOUND', 'OCG_EVAL_ANY', 'OCG_EVAL_ALL',
            'OCG_EVAL_ANYOFF', 'OCG_EVAL_ALLOFF', 'OCG_EVAL_COUNT',
            'OCG_EVAL_OK', 'OCG_EVAL_POL', 'OCG_EVAL_TMP', 'OCG_EVAL_TMP2',
            'OCG_EVAL_CH', 'OCG_EVAL_POS', 'OCG_EVAL_ARR', 'OCG_EVAL_REF',
            'OCG_EVAL_OFF', 'OCG_EVAL_REST', 'OCG_EVAL_N', 'OCG_EVAL_LOOP',
            'OCG_EVAL_DONE', 'OCG_EVAL_VALPOS', 'OCG_EVAL_KIND',
            'OCG_EVAL_SAVE',
        ]
        # Celdas de contenido opcional (OCG): pila de marcado BMC/BDC/EMC.
        try:
            import ocg as _ocg_mod
            for _n in _ocg_mod.CELDAS_OCG:
                if _n not in nombres:
                    nombres.append(_n)
        except Exception:
            pass
        # Extraccion runtime de /Resources (ExtGState, ColorSpace, Shading,
        # Pattern) con operadores gs/cs/sh/scn.
        nombres += [
            'RT_RES', 'RT_POS', 'RT_FOUND', 'RT_OK', 'RT_OK2', 'RT_DICT',
            'RT_OBJ', 'RT_KIND', 'RT_VALPOS', 'RT_TMP', 'RT_CNT', 'RT_MAX',
            'RT_NHASH', 'RT_NLEN', 'RT_LEN', 'RT_HASH', 'RT_S', 'RT_M',
            'RT_C', 'RT_F1', 'RT_F2', 'RT_F3', 'RT_F4', 'RT_FLAG',
            'RT_VAL', 'RT_TIPO', 'RT_NCOMP', 'RT_HIVAL', 'RT_SIGN',
            'RT_C251', 'RT_C0', 'RT_C1', 'RT_C2', 'RT_C3',
            'RT_CA', 'RT_CA2', 'RT_BM', 'RT_SM', 'RT_R', 'RT_G', 'RT_B',
            'RT_VALIDO', 'RT_CS_T', 'RT_CS_N',
            # Extraccion runtime de /Pattern PatternType 1 (color constante
            # del contenido de la baldosa, sin filtros).
            'PAT_MAG', 'PAT_OK', 'PAT_OK2', 'PAT_TMP', 'PAT_F1',
            'PAT_F2', 'PAT_F3', 'PAT_F4',
        ]
        # Estado de la extraccion runtime de sombreados (sh) y patrones de
        # sombreado (PatternType 2): resolucion del diccionario, funcion
        # Type 2/4, mallas 4-7 (lector de bits MSB) y promedios.
        nombres += ['RT_SH%d' % i for i in range(64)]
        nombres += ['ML_OK', 'ML_S', 'ML_M', 'ML_IPOS', 'ML_OUT',
                    'ML_FLAG', 'ML_TMP', 'ML_TMP2', 'ML_POS', 'ML_REM']
        # PDF real en BF: geometría (CropBox/Rotate/UserUnit), cifrado,
        # recuperación secuencial y cadena de filtros (ASCII85/LZW/
        # ASCIIHex/RunLength/Flate con predictor y /DecodeParms).
        nuevos = [
            'GC0', 'GC1', 'GC2', 'GC3', 'GC_POS', 'GC_FOUND', 'GC_OK',
            'GC_T0', 'GC_T1', 'GC_T2', 'GC_T3', 'GC_T4', 'GC_T5', 'GC_T6', 'GC_T7', 'GC_NEG', 'GC_SIGN',
            'CG_MARCA', 'CG_FALTA', 'CG_VUELTA',
            'CA_MARCA', 'CA_FALTA', 'CA_VUELTA',
            'GEO_OFF', 'GEO_LOOP', 'GEO_FOUND', 'GEO_PARENT',
            'GEO_KEY', 'GEO_POS', 'GEO_OK', 'GEO_OK2',
            'GEO_T0', 'GEO_T1', 'GEO_T2', 'GEO_T3', 'GEO_T4', 'GEO_T5',
            'GEO_T6', 'GEO_T7', 'MB_S0', 'MB_S1', 'MB_S2', 'MB_S3',
            'GC_S0', 'GC_S1', 'GC_S2', 'GC_S3',
            'MROT_RAW', 'MROT', 'MUU', 'CIFRADO', 'ENC_KEY',
            'FB_POS', 'FB_OFF', 'FB_OK', 'FB_LAST', 'FB_SCAN',
            'FB_DIG', 'FB_PREV', 'FB_T0', 'FB_T1', 'FB_T2', 'FB_T3',
            'FB_NUM', 'FB_C', 'FB_ACC', 'FB_PLACE', 'FB_FLAG', 'FB_END',
            'FT_HAS', 'FT_SIN', 'FT_ERR', 'FT_ARR', 'FT_POS', 'FT_END',
            'FT_PTR', 'FT_CODE', 'FT_IDX', 'FT_CNT', 'FT_C', 'FT_C2',
            'FT_F1', 'FT_F2', 'FT_F3', 'FT_F4', 'FT_F5', 'FT_F6',
            'FT_OBJ', 'FT_OK2', 'FT_DPMODE', 'FT_DPPOS', 'FT_DPEND',
            'FT_DPTMP', 'FT_XPOS', 'FT_XEND', 'FT_START', 'FT_REF',
            'FT_DEPTH', 'FT_PRED', 'FT_COLORS', 'FT_COLUMNS', 'FT_BPC',
            'FT_EARLY', 'FT_T0', 'FT_T1', 'FT_T2', 'FT_T3', 'FT_T4',
            'FT_T5', 'FT_T6', 'FT_T7', 'FT_T8', 'FT_T9', 'FT_T10',
            'FT_T11', 'FT_T12', 'FT_T13', 'FT_T14', 'FT_T15',
            'FT_CPOS', 'FT_CLEN', 'FT_CLEFT', 'FT_CPU', 'FT_CPV',
            'FT_DPKEY', 'FT_DPVAL', 'FT_MODE', 'FT_LASTDP',
            'FT_F16', 'FT_F17', 'FT_F18', 'FT_F19', 'FT_F20', 'FT_F21',
            'FT_F22', 'FT_F23', 'FT_F24', 'FT_F25', 'FT_F26', 'FT_F27',
            'FT_F28', 'FT_F29', 'FT_F30', 'FT_F31',
            'FT_Z1', 'FT_Z2', 'FT_Z3', 'FT_Z4', 'FT_Z5', 'FT_Z6',
            'FT_Z7', 'FT_Z8', 'FT_Z9',
            'FT_ACT', 'FT_OK', 'FT_F7', 'FT_F8', 'FT_F9', 'FT_F10', 'C9', 'C15',
            'ENC_ST', 'ENC_POS', 'ENC_OLD', 'FB_B0', 'FB_B1', 'FB_B2', 'FB_B3',
            'FT_PSTART', 'FT_PEND', 'FT_FPOS', 'FT_K1', 'FT_K2', 'FT_K3',
            'FT_H1', 'FT_H2', 'FT_H3',
            'FT_F11', 'FT_F12', 'FT_F13', 'FT_F14', 'FT_F15',
            # CCITTFaxDecode runtime (lector.py): parámetros de /DecodeParms
            # leídos al vuelo y estado de la ruta dedicada de imagen.
            'I_CCK0', 'I_CCKP', 'I_CCKN', 'I_CCCOLS', 'I_CCROWS',
            'I_CCBIS1', 'I_CCEBA', 'I_CCEOL', 'I_CCLEN',
            'I_CCKVAL', 'I_CCNEG',
            # Streaming de imagenes grandes (v0.18).
            'I_STREAM',
        ]
        for _n in nuevos:
            if _n not in nombres:
                nombres.append(_n)
        # Celdas del sombreado Type 1 runtime (funcion Type 4 por pixel).
        try:
            import sombreado_runtime as _shr
            for _n in _shr.NOMBRES:
                if _n not in nombres:
                    nombres.append(_n)
        except Exception:
            pass
        # Streaming real de filtros no Flate/predictor (filtros_stream.py):
        # clasificacion de la cadena /Filter+/DecodeParms de cada stream de
        # /Contents y estado persistente entre trozos del chunk.
        nombres += [
            'CS_OK', 'CS_VIA', 'CS_SOK', 'CS_FM', 'CS_FK', 'CS_PREK', 'CS_PRED', 'CS_COLORS',
            'CS_COLUMNS', 'CS_EARLY', 'CS_N', 'CS_SFIN',
            'FS_OK', 'FS_FM', 'FS_FK', 'FS_PREK', 'FS_PRED', 'FS_EARLY',
            'FS_REM', 'FS_POS', 'FS_CH', 'FS_B', 'FS_BOK', 'FS_SIG', 'FS_F', 'FS_T',
            'FG_OK', 'FG_FM', 'FG_FK', 'FG_PREK', 'FG_PRED', 'FG_EARLY',
            'FG_COLORS', 'FG_COLUMNS', 'FG_N', 'FG_SFIN',
            'CS_PB', 'CS_POK', 'CS_WB', 'CS_WOK', 'CS_RI', 'CS_RIOK',
            'CS_PROD', 'CS_CNT',
            'CS_K1', 'CS_K2', 'CS_P1', 'CS_P2', 'CS_C1', 'CS_C2',
            'CS_N1', 'CS_N2', 'CS_E1', 'CS_E2',
            'CS_F6', 'CS_F7', 'CS_F8', 'CS_F9', 'CS_F10', 'CS_F11',
            'CS_F12', 'CS_F13', 'CS_F14', 'CS_F15', 'CS_F16', 'CS_F17',
        ]
        # Tamano real del PDF y objetos comprimidos (ver resolver_objstm);
        # cajas de pagina en diezmilesimas (ver leer_geometria).
        nombres += [
            'RECON', 'XMAL', 'RV_N', 'RV_X', 'RV_F', 'C_OTMAX', 'C_NUEVO', 'C_XCNT', 'C_OSMAX', 'C_RSMAX',
            'BO_N', 'BO_GO', 'BO_V', 'BO_T', 'BO_P', 'BO_X', 'BO_F', 'BO_G',
            'LK_I', 'DEC_PRED', 'DEC_COL', 'DEC_NUM', 'DEC_CNT',
            'PN_F', 'PN_J', 'PN_X', 'PN_A', 'PN_B', 'PN_C', 'PN_T', 'PN_P',
            'PN_Q', 'PN_R', 'PN_J2', 'PN_O', 'PN_G', 'PN_H',
            'XI_N', 'XI_G', 'C_XIMAX',
            'RC_P', 'RC_C', 'RC_ANT', 'RC_F', 'RC_G', 'RC_Q', 'RC_FASE',
            'RC_GO', 'RC_GO2', 'RC_N', 'RC_CAT', 'RC_ROOT', 'RC_NST', 'RC_OK',
            'RC_K', 'RC_T', 'GEO_BX', 'GEO_I', 'GEO_E', 'GEO_P1', 'GEO_F1',
            'LG_P', 'LG_D', 'LG_F', 'LG_G', 'LG_C',
            'IA_POS', 'IA_REM', 'IA_SA', 'IA_CA', 'IA_FIN', 'IA_IN', 'IA_WR',
            'IA_VA', 'IA_F1', 'IA_OTRA',
            'LENR', 'AUX_B0', 'AUX_REL', 'OSA_P', 'OSA_W', 'OSA_A', 'OSA_F',
            'OSA_G', 'C_SESGO', 'PWM', 'PHM', 'DC_FAS', 'DC_F', 'DC_HAY',
        ]
        # descifrado del documento (_quitar_cifrado); RG_MODO, si se lee por
        # rangos: la orden del host, salvo que ya esté el PDF entero en la cinta
        nombres += ['CI_A', 'CI_B', 'RG_MODO', 'DESCIF', 'EN_BODEGA', 'BO_POS',
                    'BG_N', 'BG_DE', 'BG_TODO', 'RG_ORG',
                    'RSO_LEN', 'RSO_OTRA']
        for nombre in nombres:
            self.nueva(nombre)

    def celda(self, nombre):
        return self.c[nombre]

    def poner(self, nombre, valor):
        inflate.poner(self.b, self.c[nombre], valor, self.c['T0'])

    def limpiar(self, *nombres):
        for nombre in nombres:
            self.b.clear(self.c[nombre])

    def copiar(self, src, dst):
        """dst = src."""
        b = self.b
        b.clear(self.c[dst])
        b.copy(self.c[src], self.c[dst], self.c['T4'])

    def sumar(self, src, dst):
        """dst += src."""
        b = self.b
        b.copy(self.c[src], self.c[dst], self.c['T4'])

    def restar(self, dst, src):
        """dst -= src. Conserva src. Intrinseco O(1) en bf2c; lento en BF puro."""
        b = self.b
        c = self.c
        indice.resta_rapida(b, c['AR_ANC'], c[dst], c[dst], c[src],
                            c['AR_T0'], c['AR_T1'], c['AR_T2'])

    def igual(self, nombre, valor, salida):
        b = self.b
        c = self.c
        if indice.igual_k(b, c[nombre], valor, c[salida], c['T0'], c['T5'], c['T1']):
            return
        b.clear(c['T0'])
        b.copy(c[nombre], c['T0'], c['T5'])
        b.sub(c['T0'], valor)
        b.is_zero(c['T0'], c[salida], c['T5'], c['T1'])
        b.clear(c['T0'])

    def es_cero(self, nombre, salida):
        b = self.b
        c = self.c
        b.clear(c['T6'])
        b.is_zero(c[nombre], c[salida], c['T6'], c['T7'])

    def no(self, a, salida):
        b = self.b
        c = self.c
        b.clear(c['T0'])
        b.not_(c[a], c[salida], c['T0'], c['T1'])

    def menor(self, a, bnombre, salida):
        b = self.b
        c = self.c
        indice.menor_rapida(b, c['AR_ANC'], c[a], c[bnombre], c[salida],
                            c['T0'], c['T1'], c['T2'], c['T3'])

    def y(self, a, bb, salida):
        """salida = a AND bb (booleanos 0/1); no pisa a ni bb."""
        b = self.b
        c = self.c
        ca, cbb, co = c[a], c[bb], c[salida]
        res = c['Y_T2'] if co in (ca, cbb) else co
        b.clear(res)
        b.clear(c['T4'])
        b.copy(ca, res, c['T4'])
        b.clear(c['Y_T1'])
        b.clear(c['T4'])
        b.not_(cbb, c['Y_T1'], c['T4'])
        def quita():
            b.clear(res)
        b.if_(c['Y_T1'], quita)
        if res != co:
            b.clear(co)
            b.clear(c['T4'])
            b.copy(res, co, c['T4'])

    def o(self, a, bb, salida):
        """salida = a OR bb (booleanos 0/1); no pisa a ni bb."""
        b = self.b
        c = self.c
        ca, cbb, co = c[a], c[bb], c[salida]
        res = c['Y_T2'] if co in (ca, cbb) else co
        b.clear(res)
        b.clear(c['T4'])
        b.copy(ca, res, c['T4'])
        b.clear(c['T4'])
        b.copy(cbb, res, c['T4'])
        b.clear(c['Y_T1'])
        def normaliza():
            b.set(res, 1)
        b.if_nonzero(res, normaliza, c['Y_T1'])
        b.clear(c['Y_T1'])
        if res != co:
            b.clear(co)
            b.clear(c['T4'])
            b.copy(res, co, c['T4'])

    def si(self, cond, cuerpo):
        """if cond != 0: cuerpo(). Conserva la celda cond."""
        self.copiar(cond, 'IFC')
        self.b.if_(self.c['IFC'], cuerpo)

    def si_cero(self, cond, cuerpo):
        """if cond == 0: cuerpo(). Conserva la celda cond."""
        self.es_cero(cond, 'IFC')
        self.b.if_(self.c['IFC'], cuerpo)

    def _si_addr(self, addr, cuerpo):
        """if celda estática `addr` != 0: cuerpo(). Conserva addr."""
        b = self.b
        c = self.c
        b.clear(c['IFC'])
        b.copy(addr, c['IFC'], c['T4'])
        b.if_(c['IFC'], cuerpo)

    def _si_cero_addr(self, addr, cuerpo):
        """if celda estática `addr` == 0: cuerpo(). Conserva addr."""
        b = self.b
        c = self.c
        b.clear(c['IFC'])
        b.not_(addr, c['IFC'], c['T4'])
        b.if_(c['IFC'], cuerpo)

    def dyn_leer(self, base, idx_nombre, out_nombre):
        """out = base[idx] en la arena dinámica de celdas pares."""
        if self.b.arena is None and not self.b.hueco:
            raise RuntimeError('pdfparse requiere arena o hueco')
        inflate.leer_dinamico(self.b, base, self.c[idx_nombre],
                              self.c[out_nombre], self.c['DTMP'])

    def dyn_escribir(self, base, idx_nombre, val_nombre):
        """base[idx] = val en la arena dinámica de celdas pares."""
        if self.b.arena is None and not self.b.hueco:
            raise RuntimeError('pdfparse requiere arena o hueco')
        inflate.escribir_dinamico(self.b, base, self.c[idx_nombre],
                                  self.c[val_nombre], self.c['DTMP'])

    def _out_uint(self, nombre):
        """Emite por stdout el entero de `nombre` en decimal, menos
        significativo primero (10 digitos con ceros; el host invierte)."""
        b = self.b
        c = self.c
        tmp = c['RG_TMP']
        q = c['RG_DIG']
        rem = c['RG_C']
        cnt = c['RG_REQ_LEN']
        diez = c['RG_FLAG']
        q10 = c['RG_F6']
        m10 = c['RG_F3']
        t0 = c['RG_L0']
        t1 = c['RG_L1']
        anchor = c['RG_F4']
        b.clear(tmp)
        b.copy(c[nombre], tmp, t0)
        b.clear(cnt)
        b.set(cnt, 10)
        b.clear(diez)
        b.set(diez, 10)
        def cuerpo():
            b.clear(q)
            indice.div_u(b, anchor, tmp, diez, q,
                         [c['RG_F5'], c['RG_F7'], c['RG_F1'], c['RG_F2'],
                          c['RG_L2'], c['RG_L3'], c['RG_START']])
            b.clear(q10)
            b.clear(m10)
            b.set(m10, 10)
            def por10():
                b.copy(q, q10, t0)
                b.sub(m10, 1)
            b.while_(m10, por10)
            b.clear(rem)
            b.copy(tmp, rem, t0)
            b.clear(t1)
            b.sub_cell(rem, q10, t0, t1)
            b.add(rem, 48)
            b.out_cell(rem)
            b.clear(tmp)
            b.copy(q, tmp, t0)
            b.sub(cnt, 1)
        b.while_(cnt, cuerpo)
        b.clear(diez)
        b.clear(q)
        b.clear(rem)
        b.clear(q10)
        b.clear(m10)
        b.clear(t0)
        b.clear(t1)
        b.clear(anchor)

    def _pedir_rango(self, idx_nombre, ranura=None, largo=None):
        """Pide al host la ventana que empieza en `idx_nombre` (BFRANG).

        El host contesta 10 dígitos ASCII con la longitud servida (0 = EOF o
        fuera del fichero) seguidos de los bytes; cada byte llega por stdin
        sumado 1 (--mas-uno) y se guarda en `PDF_BASE` igual que el PDF
        completo en la arena de paso 2.  Hay dos ventanas, RG_* y RG2_* (esta
        en PDF_BASE + PDF_VENTANA); `ranura` es la celda que vale 1 si toca
        la segunda (None: siempre la primera).  `largo`, celda con cuántos
        pedir; sin ella, una ventana.  Deja base, longitud, fin y
        VALID de esa ventana, RG_LAST (1/2) y RG_SLOT.  Si la primera ya es
        la que se pide, no se vuelve a traer.
        """
        b = self.b
        c = self.c
        if ranura is None and largo is None:
            self.igual_celdas(idx_nombre, 'RG_BASE', 'RG_TENGO')
            self.y('RG_TENGO', 'RG_VALID', 'RG_TENGO')
            self.si('RG_CORTA', lambda: self.poner('RG_TENGO', 0))

            def esta():
                b.set(c['RG_LAST'], 1)
                b.set(c['RG_SLOT'], 0)
            self.si('RG_TENGO', esta)
            self.si_cero('RG_TENGO',
                         lambda: self._traer_rango(idx_nombre, None, None))
        else:
            self._traer_rango(idx_nombre, ranura, largo)

    def _todo_a_la_vista(self):
        """Con la copia aparte, la primera ventana es ella entera"""
        if self.bodega is None:
            return

        def pon():
            self.poner('RG_BASE', 0)
            self.poner('RG_ORG', self.bodega - PDF_BASE)
            self.copiar('RG_ORG', 'RG_LEN')
            self.sumar('LENR', 'RG_LEN')
            self.copiar('LENR', 'RG_END')
            self.poner('RG_VALID', 1)
            self.poner('RG_CORTA', 0)
        self.es_cero('RG_ORG', 'BG_N')
        self.y('EN_BODEGA', 'BG_N', 'BG_TODO')
        self.si('BG_TODO', pon)

    def _traer_rango(self, idx_nombre, ranura, largo, contenido=False,
                     poco=None, todo=False):
        """`contenido`: a la tercera ventana, la del contenido de la página,
        que las otras dos no pisan al ir a buscar objetos.  `poco`: celda, si
        vale 1 basta con PDF_VENTANILLA.  `todo`: solo llena la copia aparte."""
        b = self.b
        c = self.c
        # La longitud se lee en RG_ACC y se reparte al final: la petición se emite
        # una sola vez por lectura.
        def pide():
            b.out_str('BFRANG ')
            self._out_uint('BG_DE')
            b.out_const(32)

            def ventana():
                if poco is not None:
                    self.si(poco, lambda: b.out_str(str(PDF_VENTANILLA)))
                    self.si_cero(poco, lambda: b.out_str(str(PDF_VENTANA)))
                else:
                    b.out_str(str(PDF_VENTANA))
            if largo is not None:
                # entero; el host da lo que haya
                b.out_str(str(PDF_MAX))
            elif self.bodega is None:
                ventana()
            else:
                self.si('BG_TODO', lambda: b.out_str(str(_bodega.MAX)))
                self.si_cero('BG_TODO', ventana)
            b.out_const(10)

        def digito_longitud():
            b.read_into(c['RG_C'])
            b.sub(c['RG_C'], 49)
            b.clear(c['RG_REM'])
            b.move(c['RG_ACC'], c['RG_REM'])

            def x10():
                b.add(c['RG_ACC'], 10)
                b.sub(c['RG_REM'], 1)
            b.while_(c['RG_REM'], x10)
            b.move(c['RG_C'], c['RG_ACC'])
            b.sub(c['RG_REQ_LEN'], 1)

        def lectura():
            b.read_into(c['RG_C'])
            self.dyn_escribir(PDF_BASE, 'RG_I', 'RG_C')
            b.add(c['RG_I'], 1)
            b.sub(c['RG_REM'], 1)

        def donde():
            b.set(c['RG_I'], 2 * PDF_VENTANA if contenido else 0)
            if ranura is not None:
                self.si(ranura, lambda: b.set(c['RG_I'], PDF_VENTANA))

        def del_fichero():
            b.clear(c['RG_ACC'])
            pide()
            b.set(c['RG_REQ_LEN'], 10)
            b.while_(c['RG_REQ_LEN'], digito_longitud)
            self.sumar('RG_ACC', 'RG_PEDIDO')
            if self.bodega is not None:
                self.sumar('RG_ACC', 'RG_GASTO')
                self.poner('RG_C', PDF_PEAJE)
                self.sumar('RG_C', 'RG_GASTO')
            b.clear(c['RG_REM'])
            b.copy(c['RG_ACC'], c['RG_REM'], c['RG_L0'])
            b.while_(c['RG_REM'], lectura)

        def de_bodega():
            # lo mismo que daría el fichero: lo que quede, hasta una ventana
            b.clear(c['RG_ACC'])
            self.copiar(idx_nombre, 'BG_DE')
            self.poner('BG_N', PDF_VENTANA if largo is None else PDF_MAX)
            if poco is not None:
                self.si(poco, lambda: self.poner('BG_N', PDF_VENTANILLA))
            self.menor(idx_nombre, 'LENR', 'RG_REQ_LEN')

            def queda():
                self.copiar('LENR', 'RG_ACC')
                self.restar('RG_ACC', idx_nombre)
                self.menor('BG_N', 'RG_ACC', 'RG_REM')
                self.si('RG_REM', lambda: self.copiar('BG_N', 'RG_ACC'))
                self.copiar('RG_ACC', 'RG_REM')
                _bodega.pasa(self, self.bodega, 'BG_DE', PDF_BASE, 'RG_I', 'RG_REM')
            self.si('RG_REQ_LEN', queda)
            self.poner('RG_REM', 0)

        def con_bodega():
            """Si ya se ha pedido tanto como ocupa el fichero, sale a cuenta
            traerlo entero a la copia aparte.  Desde ahí no se pide más."""
            self.poner('BG_TODO', 1 if todo else 0)
            if largo is None and not todo:
                self.menor('LENR', 'RG_GASTO', 'BG_N')
                self.poner('BG_TODO', _bodega.MAX)
                self.menor('LENR', 'BG_TODO', 'RG_REQ_LEN')
                self.y('BG_N', 'RG_REQ_LEN', 'BG_TODO')
                if self.bodega_ocupada is not None:
                    self._si_addr(self.bodega_ocupada,
                                  lambda: self.poner('BG_TODO', 0))
            self.copiar(idx_nombre, 'BG_DE')
            self.si('BG_TODO', lambda: (
                self.poner('BG_DE', 0),
                b.set(c['RG_I'], self.bodega - PDF_BASE)))
            del_fichero()
            self.copiar('BG_TODO', 'EN_BODEGA')

            def cambia():
                # lo que hubiera en las ventanas ya no hace falta
                for v in ('RG_VALID', 'RG2_VALID', 'RG3_VALID'):
                    self.poner(v, 0)
                self.poner('RG_ORG', 0)
                donde()
            self.si('BG_TODO', cambia)
        donde()
        if self.bodega is None:
            self.copiar(idx_nombre, 'BG_DE')
            del_fichero()
        else:
            self.si_cero('EN_BODEGA', con_bodega)
            if todo:
                return
            self.si('EN_BODEGA', de_bodega)

        def reparte(v, n=None):
            b.clear(c[v + '_BASE'])
            b.copy(c[idx_nombre], c[v + '_BASE'], c['RG_L0'])
            b.clear(c[v + '_LEN'])
            b.copy(c['RG_ACC'], c[v + '_LEN'], c['RG_L0'])
            # end = base + len (para comprobar solapes sin copiar cada vez)
            b.clear(c[v + '_END'])
            b.copy(c[v + '_BASE'], c[v + '_END'], c['RG_L0'])
            b.copy(c[v + '_LEN'], c[v + '_END'], c['RG_L0'])
            b.set(c[v + '_VALID'], 1)
            if v == 'RG':
                b.clear(c['RG_ORG'])
            if n is not None:
                b.set(c['RG_LAST'], n)
                b.set(c['RG_SLOT'], n - 1)

        if contenido:
            reparte('RG3')
        elif ranura is None:
            reparte('RG', 1)
            self.poner('RG_CORTA', 0)
        else:
            self.si(ranura, lambda: reparte('RG2', 2))
            self.si_cero(ranura, lambda: reparte('RG', 1))
        b.set(c['RG_NUEVA'], 1)
        if 'CS_WREM' in c:
            b.clear(c['CS_WREM'])

    def _quiza_entero(self):
        """Trae el fichero entero, si es pequeño o si ya se ha pedido buena
        parte.  Desde ahí se lee sin ventanas."""
        self.poner('RG_F1', PDF_ENTERO)
        self.copiar('RG_PEDIDO', 'RG_F2')
        for _ in range(2):
            self.sumar('RG_F2', 'RG_F1')
        self.poner('RG_F2', PDF_HOLGADO)
        self.menor('RG_F2', 'RG_F1', 'RG_F3')
        self.si('RG_F3', lambda: self.copiar('RG_F2', 'RG_F1'))
        self.menor('LENR', 'RG_F1', 'RG_F3')

        self.si('RG_F3', self.trae_entero)

    def trae_entero(self):
        self.poner('RG_IDX', 0)
        self._traer_rango('RG_IDX', None, 'LENR')
        self.b.clear(self.rango)

    def _asegurar_ventana(self, idx_nombre):
        """Si `idx` no está en la ventana cacheada, la carga y calcula RG_REL.

        Hay dos ventanas a la vista, en PDF_BASE y PDF_BASE + PDF_VENTANA; los
        trozos cortos van a la segunda.  RG_REL es el índice local que
        `leer_pdf` lee desde ella.
        """
        b = self.b
        c = self.c

        def en_ventana(valid, base, end, out):
            # out = valid && base <= idx < end   (booleanos 0/1)
            self.menor(idx_nombre, base, 'RG_F3')
            self.menor(idx_nombre, end, 'RG_F4')
            self.no('RG_F3', 'RG_F5')
            self.y('RG_F5', 'RG_F4', 'RG_F6')
            self.y('RG_F6', valid, out)

        en_ventana('RG_VALID', 'RG_BASE', 'RG_END', 'RG_F1')
        en_ventana('RG2_VALID', 'RG2_BASE', 'RG2_END', 'RG_F2')
        self.o('RG_F1', 'RG_F2', 'RG_F8')

        def en_uno():
            b.clear(c['RG_REL'])
            b.copy(c[idx_nombre], c['RG_REL'], c['RG_L0'])
            self.restar('RG_REL', 'RG_BASE')
            b.copy(c['RG_ORG'], c['RG_REL'], c['RG_L0'])
            b.set(c['RG_LAST'], 1)
            b.set(c['RG_SLOT'], 0)

        def en_dos():
            b.clear(c['RG_REL'])
            b.copy(c[idx_nombre], c['RG_REL'], c['RG_L0'])
            self.restar('RG_REL', 'RG2_BASE')
            b.set(c['RG_LAST'], 2)
            b.set(c['RG_SLOT'], 1)

        def fuera():
            # Mas alla del fichero solo estan las copias de los objetos
            # comprimidos (resolver_objstm): se leen de la cinta.
            self.menor(idx_nombre, 'LENR', 'RG_F3')

            def en_aux():
                b.clear(c['RG_REL'])
                b.copy(c[idx_nombre], c['RG_REL'], c['RG_L0'])
                self.restar('RG_REL', 'LENR')
                b.copy(c['AUX_B0'], c['RG_REL'], c['RG_L0'])
                b.set(c['RG_SLOT'], 0)

            self.si_cero('RG_F3', en_aux)
            if self.bodega is None:
                self.si('RG_F3', cargar)
            else:
                self.y('RG_F3', 'EN_BODEGA', 'RG_F4')
                self.si('RG_F4', lambda: (self.poner('RG_F3', 0),
                                          self._todo_a_la_vista(), en_uno()))
                self.si('RG_F3', cargar)

        def cargar():
            # LRU aproximado de dos ranuras: si la última usada fue la 1 se
            # sustituye la 2; si fue la 2 (o el estado inicial 0), la 1.
            self.igual('RG_LAST', 1, 'RG_ELEG')
            self.poner('RG_POCO', 0)

            def suelto():
                # si no sigue donde acabó la otra, es que va de paso: un trozo
                # corto, y siempre en la segunda, para no perder la grande
                self.igual_celdas(idx_nombre, 'RG_END', 'RG_F3')
                self.igual_celdas(idx_nombre, 'RG2_END', 'RG_F4')
                self.o('RG_F3', 'RG_F4', 'RG_F5')
                self.no('RG_F5', 'RG_POCO')
                self.si('RG_POCO', lambda: self.poner('RG_ELEG', 1))
            # RG_LISTA: una lista que se lee a ratos, entre objeto y objeto.
            # Tiene la primera, y si es larga (RG_FIJA) nadie se la quita
            self.si('RG_FIJA', lambda: self.poner('RG_ELEG', 1))
            self.no('RG_LISTA', 'RG_F3')
            self.si('RG_LISTA', lambda: self.poner('RG_ELEG', 0))
            self.si('CONSULTA', lambda: self.poner('RG_F3', 0))
            self.si('RG_F3', suelto)
            def cerca():
                self.copiar(idx_nombre, 'RG_AL_BASE')
                self.poner('RG_F3', PDF_ATRAS)
                self.menor('RG_AL_BASE', 'RG_F3', 'RG_F4')
                self.si('RG_F4', lambda: self.copiar('RG_AL_BASE', 'RG_F3'))
                self.restar('RG_AL_BASE', 'RG_F3')
            self.si('RG_POCO', cerca)
            self.si_cero('RG_POCO', lambda: self._base_ventana(idx_nombre))
            self._traer_rango('RG_AL_BASE', 'RG_ELEG', None, poco='RG_POCO')
            b.clear(c['RG_REL'])
            b.copy(c[idx_nombre], c['RG_REL'], c['RG_L0'])
            self.restar('RG_REL', 'RG_AL_BASE')
            self.si_cero('RG_ELEG', lambda: self.poner('RG_CORTA', 0))

        self.si('RG_F1', en_uno)
        self.si('RG_F2', en_dos)
        self.si_cero('RG_F8', fuera)

    # ------------------------------------------------------------------
    # Caché persistente de páginas (v0.17)
    # ------------------------------------------------------------------
    def _cache_leer(self, addr, out_nombre):
        """out_nombre = celda lineal `addr` (usa PC_TMP como temporal)."""
        b = self.b
        c = self.c
        b.clear(c['PC_TMP'])
        b.clear(c[out_nombre])
        b.copy(addr, c[out_nombre], c['PC_TMP'])

    def _cache_escribir(self, src_nombre, addr):
        """celda lineal `addr` = src_nombre (usa PC_TMP como temporal)."""
        b = self.b
        c = self.c
        b.clear(addr)
        b.clear(c['PC_TMP'])
        b.copy(c[src_nombre], addr, c['PC_TMP'])

    def _pagina_cache_buscar(self):
        """Busca self.pagina en la tabla lineal PAGE_CACHE_BASE.

        En acierto deja PC_FOUND=1, PC_IDX=slot y copia PAGEOFF, MB0..3,
        RES_PAGE, RES_OK, PG_S/I/K/CS a las celdas del parser, además de
        PAGEFOUND=1, OK=1, BLANCA=0, INHF=0.  La tabla no se limpia entre
        páginas: sobrevive en la cinta a toda la sesión.
        """
        b = self.b
        c = self.c
        self.poner('PC_FOUND', 0)
        self.poner('PC_IDX', 0)
        b.clear(c['PC_PAGE'])
        b.clear(c['PC_TMP'])
        b.copy(self.pagina, c['PC_PAGE'], c['PC_TMP'])
        campos = ((1, 'PAGEOFF'), (2, 'MB0'), (3, 'MB1'), (4, 'MB2'),
                  (5, 'MB3'), (6, 'RES_PAGE'), (7, 'RES_OK'),
                  (8, 'PG_S'), (9, 'PG_I'), (10, 'PG_K'), (11, 'PG_CS'),
                  (12, 'MROT'), (13, 'MUU'), (14, 'MB_S0'), (15, 'MB_S1'),
                  (16, 'MB_S2'), (17, 'MB_S3'), (18, 'PWM'), (19, 'PHM'))
        for slot in range(PAGE_CACHE_SLOTS):
            base = PAGE_CACHE_BASE + slot * PAGE_CACHE_STRIDE
            self._cache_leer(base, 'PC_VAL')
            self.igual_celdas('PC_VAL', 'PC_PAGE', 'PC_FLAG')
            def hit(slot=slot, base=base):
                self.poner('PC_FOUND', 1)
                self.poner('PC_IDX', slot)
                for off, nombre in campos:
                    self._cache_leer(base + off, nombre)
                self.poner('PAGEFOUND', 1)
                self.poner('LK_VALE', 1)
                self.poner('OK', 1)
                self.poner('BLANCA', 0)
                self.poner('INHF', 0)
            self.si('PC_FLAG', hit)

    def _pagina_cache_guardar(self):
        """Guarda la página recién parseada en el slot PC_NEXT (round-robin).

        Las páginas cuyo diccionario o /Resources viene de un ObjStm no se
        guardan: su copia en AUX solo vale para la página en curso.
        """
        self.menor('PAGEOFF', 'LENR', 'PC_FLAG')
        self.menor('RES_PAGE', 'LENR', 'PC_VAL')
        self.y('PC_FLAG', 'PC_VAL', 'PC_FLAG')
        self.si('PC_FLAG', self._pagina_cache_escribir)

    def _pagina_cache_escribir(self):
        b = self.b
        c = self.c
        b.clear(c['PC_PAGE'])
        b.clear(c['PC_TMP'])
        b.copy(self.pagina, c['PC_PAGE'], c['PC_TMP'])
        campos = ((1, 'PAGEOFF'), (2, 'MB0'), (3, 'MB1'), (4, 'MB2'),
                  (5, 'MB3'), (6, 'RES_PAGE'), (7, 'RES_OK'),
                  (8, 'PG_S'), (9, 'PG_I'), (10, 'PG_K'), (11, 'PG_CS'),
                  (12, 'MROT'), (13, 'MUU'), (14, 'MB_S0'), (15, 'MB_S1'),
                  (16, 'MB_S2'), (17, 'MB_S3'), (18, 'PWM'), (19, 'PHM'))
        for slot in range(PAGE_CACHE_SLOTS):
            self.igual('PC_NEXT', slot, 'PC_FLAG')
            def escribe(slot=slot):
                base = PAGE_CACHE_BASE + slot * PAGE_CACHE_STRIDE
                self._cache_escribir('PC_PAGE', base)
                for off, nombre in campos:
                    self._cache_escribir(nombre, base + off)
            self.si('PC_FLAG', escribe)
        self.igual('PC_NEXT', PAGE_CACHE_SLOTS - 1, 'PC_FLAG')
        def ultimo():
            self.poner('PC_NEXT', 0)
        def siguiente():
            b.add(c['PC_NEXT'], 1)
        self.si('PC_FLAG', ultimo)
        self._si_cero_addr(c['PC_FLAG'], siguiente)

    def _pagina_con_cache(self):
        """Cache de páginas o árbol; si el árbol falla, rehace la xref una vez."""
        b = self.b
        c = self.c
        self.poner('PC_FOUND', 0)
        self.si_cero('CONSULTA', self._pagina_cache_buscar)

        def busca():
            b.set(c['BO_GO'], 1)

            def vuelta():
                self._quitar_cifrado()
                self.si('RC_NST', self._apuntar_comprimidos)
                # Una xref clásica mal formada se rehace antes de usarla.
                self.poner('PAGEFOUND', 0)
                self.poner('LK_VALE', 0)
                self.si_cero('XMAL', self.recorrer_paginas)
                self.poner('XMAL', 0)
                b.clear(c['BO_GO'])
                self.o('PAGEFOUND', 'NPAGES', 'F1')
                self.o('F1', 'RECON', 'F2')

                def rehace():
                    self.recuperar_xref()
                    self.poner('BO_GO', 1)
                self.si_cero('F2', rehace)
            b.while_(c['BO_GO'], vuelta)
        self.si_cero('PC_FOUND', busca)

    # ------------------------------------------------------------------
    # Streaming de rangos (v0.17): ventanas sucesivas para streams >256 KiB
    # ------------------------------------------------------------------
    def _base_ventana(self, idx_nombre):
        """Emite en RG_AL_BASE el inicio de la ventana cacheada para `idx`.

        Los PDFs colocan la xref/raíz/trailer al final y el contenido/objetos
        al principio.  Anclar las ventanas al inicio (base 0 si idx < 256 KiB)
        y al último bloque (tam - 256 KiB) permite que las dos ranuras de
        caché conserven ambos extremos sin depender del offset exacto leído.
        En el interior se usa idx como base (como la ventana clásica).
        """
        b = self.b
        c = self.c
        b.clear(c['RG_AL_BASE'])
        b.copy(c[idx_nombre], c['RG_AL_BASE'], c['RG_L0'])
        self.menor(idx_nombre, 'C_VENT', 'RG_F3')       # F3 = idx < VENT
        def pon_cero():
            b.clear(c['RG_AL_BASE'])
        self.si('RG_F3', pon_cero)
        b.clear(c['RG_AL_TAM'])
        b.clear(c['RG_AL_EB'])
        b.clear(c['RG_F4'])
        if self.tamano is not None:
            b.copy(self.tamano, c['RG_AL_TAM'], c['RG_L0'])
            self.menor('C_VENT', 'RG_AL_TAM', 'RG_F4')  # F4 = tam > VENT
            def calcula_fin():
                self.copiar('RG_AL_TAM', 'RG_AL_EB')
                self.restar('RG_AL_EB', 'C_VENT')
            self.si('RG_F4', calcula_fin)
        self.menor(idx_nombre, 'RG_AL_EB', 'RG_F5')     # F5 = idx < fin
        self.no('RG_F5', 'RG_F6')                       # F6 = idx >= fin
        self.no('RG_F3', 'RG_F8')                       # F8 = !(idx<VENT)
        self.y('RG_F8', 'RG_F6', 'RG_F7')
        self.y('RG_F7', 'RG_F4', 'RG_F5')               # F5 = en ultimo bloque
        def pon_fin():
            b.clear(c['RG_AL_BASE'])
            b.copy(c['RG_AL_EB'], c['RG_AL_BASE'], c['RG_L0'])
        self.si('RG_F5', pon_fin)

    def _preparar_lectura_rango(self, src_nombre, largo=None):
        """Carga la primera ventana desde la celda `src_nombre` en RS_*.

        `largo`: lo que ocupa; si es poco, basta con PDF_VENTANILLA.
        """
        b = self.b
        c = self.c
        self._todo_a_la_vista()
        b.clear(c['RS_BASE'])
        b.clear(c['RS_TMP'])
        b.copy(c[src_nombre], c['RS_BASE'], c['RS_TMP'])
        # La ventana cargada, si lo contiene, o la alineada al bloque; RS_POS
        # queda en el desplazamiento del stream dentro de la ventana.
        self.menor(src_nombre, 'RG_BASE', 'RG_F3')
        self.no('RG_F3', 'RG_F5')
        self.menor(src_nombre, 'RG_END', 'RG_F4')
        self.y('RG_F5', 'RG_F4', 'RG_F6')
        self.y('RG_F6', 'RG_VALID', 'RG_TENGO')
        self.poner('RG_POCO', 0)
        self.si('RG_CORTA', lambda: self.poner('RG_TENGO', 0))
        self.si('RG_TENGO', lambda: self.copiar('RG_BASE', 'RG_AL_BASE'))

        def elige():
            if largo is not None:
                self.menor(largo, 'C_POCO', 'RG_POCO')
            self.si('RG_POCO', lambda: self.copiar(src_nombre, 'RG_AL_BASE'))
            self.si_cero('RG_POCO', lambda: self._base_ventana(src_nombre))
        self.si_cero('RG_TENGO', elige)
        b.clear(c['RS_SRC'])
        b.clear(c['RS_TMP'])
        b.copy(c['RG_AL_BASE'], c['RS_SRC'], c['RS_TMP'])
        b.clear(c['RS_POS'])
        b.clear(c['RS_TMP'])
        b.copy(c[src_nombre], c['RS_POS'], c['RS_TMP'])
        self.restar('RS_POS', 'RG_AL_BASE')
        b.clear(c['RS_EOF'])

        def corta():
            self._traer_rango('RS_SRC', None, None, poco='RG_POCO')
            self.poner('RG_CORTA', 1)
        self.si('RG_POCO', corta)
        self.si_cero('RG_POCO', lambda: self._pedir_rango('RS_SRC'))
        self.sumar('RG_ORG', 'RS_POS')
        b.clear(c['T0'])
        b.clear(c['T1'])
        b.clear(c['T2'])
        b.is_zero(c['RG_LEN'], c['T0'], c['T1'], c['T2'])
        b.clear(c['RS_EOF'])
        b.clear(c['RS_TMP'])
        b.copy(c['T0'], c['RS_EOF'], c['RS_TMP'])
        b.clear(c['T0'])

    def _emitir_byte_rango(self, bb, out, rewind_idx=None):
        """Lee el siguiente byte del stream por ventanas BFRANG en `out`.

        Mantiene un cursor secuencial RS_POS dentro de la ventana cargada en
        PDF_BASE (RG_LEN bytes) y pide otra ventana con BFRANG cuando se
        agota.  `rewind_idx`, si se da, es una celda con el índice relativo
        del consumidor (inflate): si vale 0 y ya se habían leído los dos
        bytes de cabecera, rebobina a RS_BASE (soporte de deflate crudo).
        Si se agota el fichero devuelve 0 sin volver a pedir rangos.
        """
        b = bb
        c = self.c
        base, src, pos, eof, tmp = (c['RS_BASE'], c['RS_SRC'], c['RS_POS'],
                                   c['RS_EOF'], c['RS_TMP'])
        F = [c['RS_F%d' % i] for i in range(1, 5)]
        T0, T1, T2, T3 = c['T0'], c['T1'], c['T2'], c['T3']

        def copiar(s, d):
            b.clear(d)
            b.clear(tmp)
            b.copy(s, d, tmp)

        def resetear():
            copiar(base, src)
            b.clear(pos)
            b.clear(eof)
            self._pedir_rango('RS_SRC')
            b.clear(T0)
            b.clear(T1)
            b.clear(T2)
            b.is_zero(c['RG_LEN'], T0, T1, T2)
            b.clear(eof)
            b.clear(tmp)
            b.copy(T0, eof, tmp)
            b.clear(T0)

        def leer_actual():
            b.clear(tmp)
            inflate.leer_dinamico(b, PDF_BASE, pos, out, tmp)
            b.sub(out, 1)
            b.add(pos, 1)

        b.clear(out)
        if rewind_idx is not None:
            b.clear(T0)
            b.clear(T1)
            b.is_zero(rewind_idx, F[0], T0, T1)
            def en_cero():
                b.clear(T0)
                b.clear(T1)
                b.is_nonzero(pos, F[1], T0, T1)
                def rebobina():
                    resetear()
                b.if_(F[1], rebobina)
            b.if_(F[0], en_cero)
        # disponible = (RS_POS < RG_LEN)
        b.lt(pos, c['RG_LEN'], F[0], T0, T1, T2, scratch=T3)
        b.not_(F[0], F[1], T0, T1)
        def con_dato():
            leer_actual()
        def sin_dato():
            b.clear(T0)
            b.clear(T1)
            b.is_zero(eof, F[2], T0, T1)
            def intenta():
                b.clear(tmp)
                b.copy(c['RG_LEN'], src, tmp)
                self._pedir_rango('RS_SRC')
                b.clear(pos)
                b.clear(T0)
                b.clear(T1)
                b.clear(T2)
                b.is_zero(c['RG_LEN'], T0, T1, T2)
                b.clear(eof)
                b.clear(tmp)
                b.copy(T0, eof, tmp)
                b.clear(T0)
                b.clear(T0)
                b.clear(T1)
                b.is_nonzero(c['RG_LEN'], F[3], T0, T1)
                def con_nuevo():
                    leer_actual()
                b.if_(F[3], con_nuevo)
            b.if_(F[2], intenta)
        b.if_(F[0], con_dato)
        b.if_(F[1], sin_dato)

    def _flujo_flate(self, dst_base, dst_off_nombre, out_nombre,
                     max_salida=None):
        """Descomprime el stream Flate actual (ST_DPOS/ST_LEN) -> dst.

        En modo clásico (PDF entero en cinta) usa `inflate.emitir_inflate`.
        En modo rangos usa `flate.emitir_flate` con lector BFRANG por
        ventanas: soporta streams comprimidos mayores que PDF_VENTANA
        (262 144 B) sin cargar el PDF completo.

        Con `max_salida` (bytes, relativo a dst_off) acota la salida: si el
        flujo produce más bytes deja ST_TRUNC=1 y corta el descompresor.  En
        modo clásico se propaga a `inflate.emitir_inflate(max_salida=...)`
        (ABORTA -> ST_TRUNC); en modo rangos se limita el consumidor.
        """
        b = self.b
        c = self.c
        if max_salida is not None:
            max_salida = int(max_salida)
        def no_rango():
            inflate.emitir_inflate(b, PDF_BASE, c['ST_LEN'],
                                   dst_base, c[out_nombre], INFLATE_WORK,
                                   src_off=c['ST_DPOS'],
                                   dst_off=c[dst_off_nombre],
                                   src_resta=True, max_salida=max_salida)
            if max_salida is not None:
                off_aborta = (INFLATE_WORK +
                              inflate.NOMBRES_ESTADO.index('ABORTA'))
                b.clear(c['ST_TRUNC'])
                b.clear(c['T4'])
                b.copy(off_aborta, c['ST_TRUNC'], c['T4'])
        if self.rango is None:
            no_rango()
            return
        def con_rango():
            self.copiar(dst_off_nombre, out_nombre)
            if max_salida is not None:
                # Tope efectivo: min(FORM_CAP, max_salida); FORM_CAP lo fija
                # quien abre el Form, según lo que quede libre.
                if max_salida >= FORM_CONTENT_MAX:
                    self.copiar('FORM_CAP', 'RSO_REM')
                else:
                    self.poner('RSO_REM', max_salida)
            else:
                self.copiar('FORM_CAP', 'RSO_REM')
            self._si_addr(self.rango, lambda: self._preparar_lectura_rango(
                'ST_DPOS', 'ST_LEN'))
            def consumir(bb, C):
                bb.clear(c['T0'])
                bb.clear(c['T1'])
                bb.is_nonzero(c['RSO_REM'], c['RS_F1'], c['T0'], c['T1'])
                if max_salida is not None:
                    bb.clear(c['RS_F2'])
                    bb.not_(c['RS_F1'], c['RS_F2'], c['T0'])
                def escribe():
                    inflate.escribir_dinamico(bb, dst_base, c[out_nombre],
                                              C['BYTE'], c['RSO_TMP'])
                    bb.add(c[out_nombre], 1)
                    bb.sub(c['RSO_REM'], 1)
                bb.if_(c['RS_F1'], escribe)
                if max_salida is None:
                    bb.clear(c['T0'])
                    bb.clear(c['T1'])
                    bb.is_zero(c['RSO_REM'], c['RS_F2'], c['T0'], c['T1'])
                    def para():
                        bb.clear(C['LEN'])
                        bb.clear(C['EMIT_CONT'])
                        bb.clear(C['ACTIVO'])
                    bb.if_(c['RS_F2'], para)
                else:
                    # Si ya no cabía (RSO_REM==0 antes de este byte) el flujo
                    # produce más de max_salida: marcar truncado y cortar.
                    def exceso():
                        self.poner('ST_TRUNC', 1)
                        bb.clear(C['LEN'])
                        bb.clear(C['EMIT_CONT'])
                        bb.clear(C['ACTIVO'])
                    bb.if_(c['RS_F2'], exceso)
            def leer_entrada(bb, C, out):
                self.si_cero('FS_PREK', lambda: self._emitir_byte_rango(
                    bb, out, None))

                def de_texto():
                    self._fs_siguiente('FS_PREK', (2, 3))
                    bb.clear(out)
                    self.si('FS_BOK', lambda: bb.copy(c['FS_B'], out, c['T4']))

                    def agota():
                        bb.set(C['FL_ESTADO'], 1)
                        bb.clear(C['ACTIVO'])
                        bb.clear(C['EMIT_CONT'])
                    self.si_cero('FS_BOK', agota)
                self.si('FS_PREK', de_texto)
            flate.emitir_flate(b, buffer=False, consumir=consumir,
                               base_fis=FLATE_OFF,
                               entrada_leer=leer_entrada)
        # lo que viene envuelto en otro filtro se lee igual en los dos casos
        self.copiar('FS_PREK', 'FS_CH')
        self._si_addr(self.rango, lambda: self.poner('FS_CH', 1))
        self.si('FS_CH', con_rango)
        self.si_cero('FS_CH', no_rango)

    def dyn_leer(self, base, idx_nombre, out_nombre):
        """out = base[idx] en la arena dinámica de celdas pares."""
        if self.b.arena is None and not self.b.hueco:
            raise RuntimeError('pdfparse requiere arena o hueco')
        inflate.leer_dinamico(self.b, base, self.c[idx_nombre],
                              self.c[out_nombre], self.c['DTMP'])

    def dyn_escribir(self, base, idx_nombre, val_nombre):
        """base[idx] = val en la arena dinámica de celdas pares."""
        if self.b.arena is None and not self.b.hueco:
            raise RuntimeError('pdfparse requiere arena o hueco')
        inflate.escribir_dinamico(self.b, base, self.c[idx_nombre],
                                  self.c[val_nombre], self.c['DTMP'])

    def contenido_leer(self, idx_nombre, out_nombre):
        """out = byte idx del contenido con acceso indexado O(1)."""
        indice.leer_idx(self.b, corredor=CONT_A, base=CONT_BASE,
                        idx=self.c[idx_nombre], out=self.c[out_nombre],
                        tmp=CONT_TMP)

    def contenido_escribir(self, idx_nombre, val_nombre):
        """byte idx del contenido = val con acceso indexado O(1)."""
        indice.escribir_idx(self.b, corredor=CONT_A, base=CONT_BASE,
                            idx=self.c[idx_nombre], val=self.c[val_nombre],
                            tmp=CONT_TMP)

    # ------------------------------------------------------------------
    # Contenido de pagina en streaming (chunk indexado + decodificador
    # reanudable).  El lector pide trozos con emitir_cs_reabastecer() cuando
    # gasta el anterior; nunca se materializa el stream completo en la cinta.
    # ------------------------------------------------------------------
    def contenido_stream_leer(self, idx_nombre, out_nombre):
        """out = byte idx del chunk de contenido."""
        self.dyn_leer(CONT_STREAM_LOG, idx_nombre, out_nombre)

    def contenido_stream_escribir(self, idx_nombre, val_nombre):
        """byte idx del chunk de contenido = val."""
        self.dyn_escribir(CONT_STREAM_LOG, idx_nombre, val_nombre)

    def _cs_leer_pdf_addr(self, out):
        """Siguiente byte de la fuente PDF actual (CS_POS/CS_IREM) en `out`.

        En modo clasico lee de la arena del PDF; en modo rangos mantiene una
        cursor propio (CS_WPOS/CS_WREM) sobre la ventana cargada que contiene
        CS_POS, y pide otra cuando se agota.  Traer una ventana anula CS_WREM: así
        cualquier operacion del parser que recargue la ventana compartida
        (Forms, imagenes, anotaciones) obliga a recargar la nuestra.
        """
        b = self.b
        c = self.c

        def sin_rango():
            inflate.leer_dinamico(b, PDF_BASE, c['CS_POS'], out, c['DTMP'])
            b.sub(out, 1)
            b.add(c['CS_POS'], 1)
            b.sub(c['CS_IREM'], 1)

        if self.rango is None:
            sin_rango()
            return

        def con_rango():
            self._cs_ventana(lambda: b.clear(out))

            def lee():
                inflate.leer_dinamico(b, PDF_BASE, c['CS_WPOS'], out,
                                      c['DTMP'])
                b.sub(out, 1)
                b.add(c['CS_WPOS'], 1)
                b.sub(c['CS_WREM'], 1)
                b.add(c['CS_POS'], 1)
                b.sub(c['CS_IREM'], 1)

            self.si_cero('CS_F2', lee)

        self._si_addr(self.rango, con_rango)
        self._si_cero_addr(self.rango, sin_rango)

    def _cs_ventana(self, al_acabar=lambda: None):
        """En modo rangos, que haya algo de ventana delante de CS_POS.

        Vale cualquiera de las tres que lo tenga; si ninguna, se trae a la
        tercera.  Si el PDF se acaba ahí deja CS_IREM y CS_WREM a cero y CS_F2
        a uno."""
        def recarga():
            self._todo_a_la_vista()
            self.copiar('CS_POS', 'CS_REQ')
            for i, v in enumerate(('RG', 'RG2', 'RG3')):
                self.si_cero('CS_WREM', lambda i=i, v=v: mira(i, v))
            self.si_cero('CS_WREM', trae)

        def mira(i, v):
            self.menor('CS_REQ', v + '_BASE', 'RG_F3')
            self.no('RG_F3', 'RG_F5')
            self.menor('CS_REQ', v + '_END', 'RG_F4')
            self.y('RG_F5', 'RG_F4', 'RG_F6')
            self.y('RG_F6', v + '_VALID', 'RG_F7')
            self.si('RG_F7', lambda: situa(i, v))

        def situa(i, v):
            self.copiar('CS_REQ', 'CS_WPOS')
            self.restar('CS_WPOS', v + '_BASE')
            for _ in range(i):
                self.sumar('C_VENT', 'CS_WPOS')
            if not i:
                self.sumar('RG_ORG', 'CS_WPOS')
            self.copiar(v + '_END', 'CS_WREM')
            self.restar('CS_WREM', 'CS_REQ')

        def trae():
            self.menor('CS_REQ', 'LENR', 'CS_F2')

            def pide():
                self.menor('CS_IREM', 'C_POCO', 'RG_POCO')
                self._traer_rango('CS_REQ', None, None, contenido=True,
                                  poco='RG_POCO')
                mira(2, 'RG3')
            self.si('CS_F2', pide)

        self.es_cero('CS_WREM', 'CS_F1')
        self.si('CS_F1', recarga)
        self.es_cero('CS_WREM', 'CS_F2')
        self.si('CS_F2', lambda: (al_acabar(), self.poner('CS_IREM', 0)))

    # --- descomprimir algo que no es el contenido ---
    def descomprime(self, pos, largo, donde, desde, hasta, vacia=None):
        """El flujo Flate que empieza en `pos` del fichero, de `largo` octetos
        como mucho, a la zona `donde`: de la celda `desde` a la celda `hasta`.

        Deja en IA_SA por dónde va.  Al llenarse para, salvo que haya `vacia`:
        vacia(celda) se lleva lo que hay y pone en la celda dónde seguir.
        """
        b, c = self.b, self.c
        for de, a in ((pos, 'POS'), (largo, 'REM'), (desde, 'SA'),
                      (hasta, 'CA')):
            self.copiar(de, 'IA_' + a)
        self._acota_entrada()
        self.infla2.corre('guarda', 'inicia')
        self.poner('IA_FIN', 0)

        def tanda():
            self.infla2.donde(donde)
            self._descomprime_tanda()
        if vacia is None:
            tanda()
        else:
            self.poner('IA_OTRA', 1)

            def otra():
                tanda()
                self.poner('IA_OTRA', 0)
                self.si_cero('IA_FIN', lambda: (
                    vacia(c['IA_SA']), self.poner('IA_OTRA', 1)))
            b.while_(c['IA_OTRA'], otra)
        self.infla2.corre('repone')

    def _acota_entrada(self):
        """IA_REM no pasa del fichero"""
        self.poner('IA_WR', 0)
        self.menor('IA_POS', 'LENR', 'IA_F1')
        self.si('IA_F1', lambda: (self.copiar('LENR', 'IA_WR'),
                                  self.restar('IA_WR', 'IA_POS')))
        self.menor('IA_WR', 'IA_REM', 'IA_F1')
        self.si('IA_F1', lambda: self.copiar('IA_WR', 'IA_REM'))

    def _descomprime_ventana(self):
        """IA_IN, IA_WR: lo que hay en la ventana desde IA_POS"""
        def cabe(desde, hasta):
            self.poner('IA_WR', 0)
            self.menor(desde, hasta, 'IA_F1')
            self.si('IA_F1', lambda: (self.copiar(hasta, 'IA_WR'),
                                      self.restar('IA_WR', desde)))
            self.copiar(desde, 'IA_IN')
            self.si_cero('IA_WR', lambda: self.poner('IA_REM', 0))

        def en_rango():
            self._preparar_lectura_rango('IA_POS', 'IA_REM')
            cabe('RS_POS', 'RG_LEN')
        if self.rango is None:
            cabe('IA_POS', 'LENR')
        else:
            self._si_addr(self.rango, en_rango)
            self._si_cero_addr(self.rango, lambda: cabe('IA_POS', 'LENR'))

    def _descomprime_tanda(self):
        """Hasta llenar la salida o acabar (IA_FIN)"""
        b, c, zl = self.b, self.c, self.infla2
        # entre dos tandas pueden haber pedido otra ventana
        self.poner('IA_WR', 0)
        self.poner('IA_VA', 1)

        def una():
            self.es_cero('IA_WR', 'IA_F1')
            self.si('IA_F1', lambda: self.si(
                'IA_REM', self._descomprime_ventana))
            for n, de in (('IN', 'IN'), ('WR', 'WR'), ('IR', 'REM'),
                          ('SA', 'SA'), ('CA', 'CA')):
                b.clear(zl.celda(n))
                b.copy(c['IA_' + de], zl.celda(n), c['T4'])
            b.set(zl.celda('OT'), 0)
            b.set(zl.celda('OM'), 1 << 40)
            zl.corre('corre_en')
            b.clear(c['IA_F1'])
            b.move(zl.celda('US'), c['IA_F1'])
            for n in ('IA_IN', 'IA_POS'):
                self.sumar('IA_F1', n)
            for n in ('IA_WR', 'IA_REM'):
                self.restar(n, 'IA_F1')
            b.clear(c['IA_SA'])
            b.copy(zl.celda('SA'), c['IA_SA'], c['T4'])
            b.clear(c['IA_F1'])
            b.copy(zl.celda('FA'), c['IA_F1'], c['T4'])
            self.igual('IA_F1', infla.FIN, 'IA_FIN')
            self.poner('IA_VA', 0)
            self.menor('IA_SA', 'IA_CA', 'IA_F1')
            self.si('IA_F1', lambda: self.si_cero(
                'IA_FIN', lambda: self.poner('IA_VA', 1)))
        b.while_(c['IA_VA'], una)

    def _cs_infla(self):
        """Flate sin prefiltro ni predictor, con infla.py: hasta llenar el
        trozo, gastar la ventana o acabar."""
        b, c, zl = self.b, self.c, self.infla

        def lleva(*cuales):
            for n, de in cuales:
                b.clear(zl.celda(n))
                b.copy(c[de], zl.celda(n), c['T4'])

        def trae(n, a):
            b.clear(c[a])
            b.copy(zl.celda(n), c[a], c['T4'])

        def gasta(suma, resta):
            b.clear(c['CS_F2'])
            b.move(zl.celda('US'), c['CS_F2'])
            for n in suma:
                self.sumar('CS_F2', n)
            for n in resta:
                self.restar(n, 'CS_F2')

        def empieza():
            zl.corre('inicia')
            self.poner('CS_FL_INIT', 1)
            self.poner('CS_DOSN', 0)
            self.poner('CS_DOSF', 0)
            if self.previa is not None:
                self.si('CS_PREK', lambda: self.previa.corre('empieza'))
        self.es_cero('CS_FL_INIT', 'CS_F1')
        self.si('CS_F1', empieza)

        def del_fichero():
            self.si('CS_IREM', self._cs_ventana)
            lleva(('IN', 'CS_WPOS'), ('WR', 'CS_WREM'), ('IR', 'CS_IREM'))

        def del_otro():
            self.o('CS_DOSN', 'CS_DOSF', 'CS_F1')
            self.si_cero('CS_F1', self._cs_previa)
            lleva(('IN', 'CS_DOSP'), ('WR', 'CS_DOSN'), ('IR', 'CS_DOSN'))
            b.add(zl.celda('IR'), 1)
            self.si('CS_DOSF', lambda: b.sub(zl.celda('IR'), 1))
        self.si_cero('CS_PREK', del_fichero)
        if self.previa is not None:
            self.si('CS_PREK', del_otro)
        # lo que haya ya en el trozo no es un blanco
        self.si('CS_CHUNK_N', lambda: self.poner('CS_SALTA', 0))
        self.copiar('CS_OMAX', 'CS_F2')
        self.restar('CS_F2', 'CS_OTOT')
        self.sumar('CS_SALTO', 'CS_F2')

        def tira():
            self.poner('CS_SALTA', infla.TIRA)
            self.copiar('CS_TIRA', 'CS_F3')
            self.restar('CS_F3', 'CS_CHUNK_N')
            self.menor('CS_F3', 'CS_F2', 'CS_F1')
            self.si('CS_F1', lambda: self.copiar('CS_F3', 'CS_F2'))
            self.menor('CS_SALTO', 'CS_F2', 'CS_F1')
            self.si_cero('CS_F1', lambda: self.poner('CS_SALTA', 0))
            self.poner('CS_BLO', 0)
            self.poner('CS_BLZ', 0)
        self.si('CS_TIRA', tira)
        lleva(('SA', 'CS_CHUNK_N'), ('CA', 'CS_CAP'), ('OT', 'CS_OTOT'),
              ('OM', 'CS_OMAX'), ('SK', 'CS_SALTA'), ('S0', 'CS_SALT0'),
              ('SN', 'CS_SALTO'), ('SB', 'CS_F2'))
        b.clear(zl.celda('SC'))
        self.si_cero('CS_SALTO', lambda: [
            b.clear(zl.celda(n)) for n in ('PN', 'PD', 'VP')] and None)
        zl.corre('corre')
        self.si_cero('CS_PREK', lambda: gasta(
            ('CS_WPOS', 'CS_POS'), ('CS_WREM', 'CS_IREM')))
        if self.previa is not None:
            self.si('CS_PREK', lambda: gasta(('CS_DOSP',), ('CS_DOSN',)))
        for n, a in (('SA', 'CS_CHUNK_N'), ('SN', 'CS_SALTO')):
            self.restar('CS_OTOT', a)
            trae(n, a)
            self.sumar(a, 'CS_OTOT')
        trae('SK', 'CS_SALTA')
        trae('SC', 'CS_F2')
        self.si('CS_F2', lambda: self.poner('CS_BLO', 0))

        def queda():
            # en el trozo, lo que falte por tirar y nada más
            self.copiar('CS_TIRA', 'CS_F2')
            self.restar('CS_F2', 'CS_SALTO')
            self.menor('CS_F2', 'CS_CAP', 'CS_F1')
            self.si('CS_F1', lambda: self.copiar('CS_F2', 'CS_CAP'))
        self.si('CS_TIRA', queda)
        b.clear(c['CS_F2'])
        b.copy(zl.celda('FA'), c['CS_F2'], c['T4'])
        self.igual('CS_F2', infla.FIN, 'CS_F1')
        self.si('CS_F1', lambda: self.poner('CS_MODE', 0))
        self.menor('CS_OTOT', 'CS_OMAX', 'CS_F1')
        self.si_cero('CS_F1', lambda: self.poner('CS_MODE', 0))

    def _cs_previa(self):
        """Otra tanda del primero de dos Flate"""
        b, c, zq = self.b, self.c, self.previa
        self.si('CS_IREM', self._cs_ventana)
        for n, de in (('IN', 'CS_WPOS'), ('WR', 'CS_WREM'), ('IR', 'CS_IREM')):
            b.clear(zq.celda(n))
            b.copy(c[de], zq.celda(n), c['T4'])
        zq.corre('sigue')
        for n, a in (('US', 'CS_F2'), ('N', 'CS_DOSN'), ('FA', 'CS_DOSF')):
            b.clear(c[a])
            b.copy(zq.celda(n), c[a], c['T4'])
        for n in ('CS_WPOS', 'CS_POS'):
            self.sumar('CS_F2', n)
        for n in ('CS_WREM', 'CS_IREM'):
            self.restar(n, 'CS_F2')
        self.poner('CS_DOSP', zq.salida)

    def _cs_puede(self):
        """CS_PUEDE = 1 si lo del fichero llega por ventanas, o una lo es entero"""
        self.poner('CS_PUEDE', 0)
        if self.infla is None or self.rango is None:
            return

        def entero():
            self.es_cero('RG_BASE', 'CS_F1')
            self.y('CS_F1', 'RG_VALID', 'CS_F1')
            self.menor('RG_END', 'LENR', 'CS_F2')
            self.si_cero('CS_F2', lambda: self.copiar('CS_F1', 'CS_PUEDE'))
        self._si_addr(self.rango, lambda: self.poner('CS_PUEDE', 1))
        self.si_cero('CS_PUEDE', entero)

    def emitir_contenidos_stream(self):
        """Prepara el plan de /Contents para consumirlo por trozos.

        Deja CN_POS/CN_ARR/CN_HAVE para emitir_cs_reabastecer(), P_CLEN=0 y
        CS_PAGE=1 (CS_DONE=1 si la pagina no tiene contenido).  Sustituye a
        emitir_contenidos() en el parser del lector: aqui no se copia ni
        descomprime ningun stream.
        """
        self._cs_a_cero()
        self._cs_plan_pagina()

    def emitir_forma_stream(self):
        """Lo mismo para el contenido del formulario CS_FORMA - 1, que es
        demasiado grande para tenerlo entero."""
        c = self.c
        self.copiar('CS_FORMA', 'CS_OTRO')
        self._cs_a_cero()
        self.copiar('CS_OTRO', 'CS_FORMA')
        self.poner('CS_BLZ', 1)
        self.poner('CN_ARR', 0)
        self.poner('CN_HAVE', 1)
        self.poner('CS_PAGE', 1)

    def _cs_a_cero(self):
        self.poner('CS_FORMA', 0)
        self.poner('CS_BLO', 0)
        self.poner('CS_BLZ', 0)
        self.poner('CLEN', 0)
        self.poner('CN_CNT', 0)
        self.poner('CS_PAGE', 0)
        self.poner('CS_MODE', 0)
        self.poner('CS_DONE', 0)
        self.poner('CS_POS', 0)
        self.poner('CS_IREM', 0)
        self.poner('CS_WPOS', 0)
        self.poner('CS_WREM', 0)
        self.poner('CS_GLEN', 0)
        self.poner('CS_GPOS', 0)
        self.poner('RG_FIJA', 0)
        self.poner('RG_LISTA', 0)
        self.poner('CS_CHUNK_N', 0)
        self.poner('CS_FL_INIT', 0)
        self.poner('CS_FL_PAUSA', 0)
        self.poner('CS_IMAX', 0)
        self.poner('CS_OMAX', 0)
        self.poner('CS_OTOT', 0)
        for _n in ('CS_OK', 'CS_FM', 'CS_FK', 'CS_PREK', 'CS_PRED',
                   'CS_COLORS', 'CS_COLUMNS', 'CS_EARLY', 'CS_N',
                   'CS_SFIN', 'CS_PB', 'CS_POK', 'CS_WB', 'CS_WOK',
                   'CS_RI', 'CS_RIOK', 'CS_PROD', 'CS_CNT'):
            self.poner(_n, 0)

    def _cs_plan_pagina(self):
        b = self.b
        c = self.c
        self.scan_key_dict('PAGEOFF', b'/Contents', 'CN_POS', 'CN_FOUND')

        def hay():
            self.saltar_ws('CN_POS')
            # Una referencia puede llevar al flujo o a un array de flujos.
            self.copiar('CN_POS', 'CN_F3')
            self.resolver_ref_en('CN_F3')
            self.leer_pdf('CN_F3', 'CN_C')
            self.igual('CN_C', 91, 'CN_F1')
            self.si('CN_F1', lambda: self.copiar('CN_F3', 'CN_POS'))
            self.leer_pdf('CN_POS', 'CN_C')
            self.igual('CN_C', 91, 'CN_F1')
            self.copiar('CN_F1', 'CN_ARR')

            def arreglo():
                b.add(c['CN_POS'], 1)

            self.si('CN_F1', arreglo)
            self.poner('CN_HAVE', 1)
            self.poner('CS_PAGE', 1)

        self.si('CN_FOUND', hay)

        def sin():
            self.poner('CS_PAGE', 1)
            self.poner('CS_DONE', 1)

        self.si_cero('CN_FOUND', sin)

    def _cs_entrada_pdf(self, bb, out, ok):
        """Callback pull: siguiente byte crudo del stream actual (CS_IREM).

        Escribe el byte en `out` y `ok=1`, o deja `ok=0` al agotar CS_IREM.
        `out`/`ok` son direcciones de celda (las del layout o pars.c).
        """
        c = self.c
        bb.clear(out)
        bb.clear(ok)
        bb.clear(c['CS_RI'])
        bb.clear(c['CS_RIOK'])
        bb.is_nonzero(c['CS_IREM'], ok, c['CS_RI'], c['CS_RIOK'])
        # No usar `ok` como condicion de if_: if_ la pone a 0 al terminar.
        bb.clear(c['CS_RI'])
        bb.copy(ok, c['CS_RI'], c['CS_RIOK'])

        def hay():
            self._cs_leer_pdf_addr(out)

        bb.if_(c['CS_RI'], hay)

    def _cs_clasificar_stream(self, off_nombre):
        """Clasifica /Filter+/DecodeParms del stream para el modo streaming.

        Deja CS_OK=1 y la configuracion canonica (CS_FM: 0 Flate exterior /
        1 pull; CS_FK filtro pull 2..5; CS_PREK 0/2/3 prefiltro del Flate;
        CS_PRED/CS_COLORS/CS_COLUMNS/CS_EARLY del ultimo filtro) si la
        cadena es una de las soportadas sin tope de 8192:
          - un filtro: Flate (con predictor opcional) o ASCIIHex/ASCII85/
            RunLength/LZW (con predictor opcional);
          - dos filtros: ASCIIHex/ASCII85 seguido de Flate (con predictor
            en el Flate).
        Cualquier otra cadena deja CS_OK=0 para el pipeline acotado.
        """
        b = self.b
        c = self.c
        self.poner('CS_OK', 0)
        self.poner('CS_FM', 0)
        self.poner('CS_FK', 0)
        self.poner('CS_PREK', 0)
        self.poner('CS_PRED', 1)
        self.poner('CS_COLORS', 1)
        self.poner('CS_COLUMNS', 1)
        self.poner('CS_EARLY', 1)
        self.poner('CS_N', 0)
        self.poner('CS_SFIN', 0)
        self.resolver_valor_clave(off_nombre, b'/Filter', 'FT_T5',
                                  'FT_HAS')
        self.copiar('FT_T5', 'FT_FPOS')

        def rechaza():
            self.poner('CS_SOK', 0)

        def con_filtro():
            self.poner('CS_SOK', 1)
            self.preparar_decode_parms(off_nombre)
            self.copiar('FT_FPOS', 'FT_POS')
            self.poner('FT_ARR', 0)
            self.poner('FT_ACT', 1)
            self.poner('FT_ERR', 0)
            self.poner('FT_IDX', 0)
            self.menor('FT_POS', 'LEN', 'FT_F1')

            def inicia():
                self.leer_pdf('FT_POS', 'FT_C')
                self.igual('FT_C', 91, 'FT_F2')

                def arr():
                    self.poner('FT_ARR', 1)
                    b.add(c['FT_POS'], 1)

                self.si('FT_F2', arr)

            self.si('FT_F1', inicia)

            def validar_limites_pred():
                # colores 1..32, columnas 1..1024, producto <=1024
                self.poner('CS_F11', 1)
                self.es_cero('FT_COLORS', 'CS_F12')
                self.si('CS_F12', lambda: (self.poner('CS_F11', 0),
                                           rechaza()))
                self.es_cero('FT_COLUMNS', 'CS_F12')
                self.si('CS_F12', lambda: (self.poner('CS_F11', 0),
                                           rechaza()))
                self.mayor_const('FT_COLORS', 32, 'CS_F12')
                self.si('CS_F12', lambda: (self.poner('CS_F11', 0),
                                           rechaza()))
                self.mayor_const('FT_COLUMNS', 1024, 'CS_F12')
                self.si('CS_F12', lambda: (self.poner('CS_F11', 0),
                                           rechaza()))

                def calcula():
                    self.poner('CS_PROD', 0)
                    self.copiar('FT_COLUMNS', 'CS_CNT')

                    def paso_prod():
                        self.sumar('FT_COLORS', 'CS_PROD')
                        b.sub(c['CS_CNT'], 1)

                    b.while_(c['CS_CNT'], paso_prod)
                    self.mayor_const('CS_PROD', 1024, 'CS_F12')
                    self.si('CS_F12', rechaza)

                self.si('CS_F11', calcula)

            def validar_etapa():
                # BPC 8, EarlyChange 0/1, predictor valido y limites
                self.igual('FT_BPC', 8, 'CS_F6')
                self.si_cero('CS_F6', rechaza)
                self.mayor_const('FT_EARLY', 1, 'CS_F6')
                self.si('CS_F6', rechaza)
                self.poner('CS_F9', 0)
                for v in (1, 2, 10, 11, 12, 13, 14, 15):
                    self.igual('FT_PRED', v, 'CS_F6')

                    def marca():
                        self.poner('CS_F9', 1)

                    self.si('CS_F6', marca)
                self.si_cero('CS_F9', rechaza)
                self.igual('FT_PRED', 1, 'CS_F6')
                self.si_cero('CS_F6', validar_limites_pred)

            def paso():
                self._siguiente_filtro()

                def con_nombre():
                    b.add(c['CS_N'], 1)
                    self.preparar_parms_etapa()
                    self.igual('CS_N', 1, 'CS_F6')

                    def slot1():
                        for ft, cs in (('FT_CODE', 'CS_K1'),
                                       ('FT_PRED', 'CS_P1'),
                                       ('FT_COLORS', 'CS_C1'),
                                       ('FT_COLUMNS', 'CS_N1'),
                                       ('FT_EARLY', 'CS_E1')):
                            self.copiar(ft, cs)

                    self.si('CS_F6', slot1)
                    self.igual('CS_N', 2, 'CS_F7')

                    def slot2():
                        for ft, cs in (('FT_CODE', 'CS_K2'),
                                       ('FT_PRED', 'CS_P2'),
                                       ('FT_COLORS', 'CS_C2'),
                                       ('FT_COLUMNS', 'CS_N2'),
                                       ('FT_EARLY', 'CS_E2')):
                            self.copiar(ft, cs)

                    self.si('CS_F7', slot2)
                    self.mayor_const('CS_N', 2, 'CS_F8')
                    self.si('CS_F8', rechaza)
                    validar_etapa()
                    # si el filtro no es array, fin tras un nombre
                    self.es_cero('FT_ARR', 'CS_F8')

                    def fin_scalar():
                        b.clear(c['FT_ACT'])

                    self.si('CS_F8', fin_scalar)

                self.si('FT_T13', con_nombre)

            b.while_(c['FT_ACT'], paso)
            self.igual('FT_ERR', 0, 'CS_F6')
            self.si_cero('CS_F6', rechaza)
            self.es_cero('CS_N', 'CS_F7')
            self.si('CS_F7', rechaza)

            def clasifica():
                # --- un filtro ---
                self.igual('CS_N', 1, 'CS_F6')

                def n1():
                    self.igual('CS_K1', 1, 'CS_F7')

                    def flate1():
                        self.copiar('CS_P1', 'CS_PRED')
                        self.copiar('CS_C1', 'CS_COLORS')
                        self.copiar('CS_N1', 'CS_COLUMNS')
                        self.copiar('CS_E1', 'CS_EARLY')
                        self.poner('CS_FM', 0)
                        self.poner('CS_PREK', 0)
                        self.poner('CS_OK', 1)

                    def pull1():
                        self.copiar('CS_K1', 'CS_FK')
                        self.copiar('CS_P1', 'CS_PRED')
                        self.copiar('CS_C1', 'CS_COLORS')
                        self.copiar('CS_N1', 'CS_COLUMNS')
                        self.copiar('CS_E1', 'CS_EARLY')
                        self.poner('CS_FM', 1)
                        self.poner('CS_PREK', 0)
                        self.poner('CS_OK', 1)

                    self.si('CS_F7', flate1)
                    self.si_cero('CS_F7', pull1)

                self.si('CS_F6', n1)
                # --- dos filtros: {Flate, ASCIIHex, ASCII85} -> Flate ---
                self._cs_puede()
                self.igual('CS_N', 2, 'CS_F6')

                def n2():
                    self.poner('CS_F11', 0)
                    self.poner('CS_PREK', 0)
                    for k in (2, 3):
                        self.igual('CS_K1', k, 'CS_F12')

                        def okk(k=k):
                            self.poner('CS_F11', 1)
                            self.poner('CS_PREK', k)

                        self.si('CS_F12', okk)
                    if self.previa is not None:
                        self.igual('CS_K1', 1, 'CS_F12')
                        self.igual('CS_P2', 1, 'CS_F13')
                        self.y('CS_F12', 'CS_F13', 'CS_F12')
                        self.y('CS_F12', 'CS_PUEDE', 'CS_F12')
                        self.si('CS_F12', lambda: (self.poner('CS_F11', 1),
                                                   self.poner('CS_PREK', 1)))
                    self.igual('CS_K2', 1, 'CS_F12')
                    self.y('CS_F11', 'CS_F12', 'CS_F13')
                    self.igual('CS_P1', 1, 'CS_F12')
                    self.y('CS_F13', 'CS_F12', 'CS_F14')

                    def cadena():
                        self.copiar('CS_P2', 'CS_PRED')
                        self.copiar('CS_C2', 'CS_COLORS')
                        self.copiar('CS_N2', 'CS_COLUMNS')
                        self.copiar('CS_E2', 'CS_EARLY')
                        self.poner('CS_FM', 0)
                        self.poner('CS_OK', 1)

                    self.si('CS_F14', cadena)

                self.si('CS_F6', n2)

            self.si('CS_SOK', clasifica)

        self.si('FT_HAS', con_filtro)

    def _cs_abrir_stream(self, num_nombre):
        """Localiza el stream `num_nombre` y prepara su fuente (CS_MODE).

        CS_MODE = 0 si no se puede abrir, 1 plano (lectura directa del PDF),
        2 Flate reanudable (flate.py en FLATE_STREAM_OFF) y 3 filtro generico
        ya volcado a FILT_SRC (cupo CAP_FILTRO).  Deja CS_POS/CS_IREM con el
        stream crudo y CS_IMAX = longitud para el tope de Flate.
        """
        b = self.b
        c = self.c

        def fijar_tope_salida():
            inflate.poner(b, c['CS_OMAX'], LIMITE_SALIDA_CONTENIDO, c['T4'])

        self.poner('CS_MODE', 0)

        def forma():
            self.copiar('CS_FORMA', 'ST_OFF')
            b.sub(c['ST_OFF'], 1)
            self.poner('ST_OK', 1)
        self.si('CS_FORMA', forma)
        self.si_cero('CS_FORMA', lambda: self.buscar_off(
            num_nombre, 'ST_OFF', 'ST_OK'))

        def hay_off():
            self.quita_texto('ST_OFF')
            self.scan_key('ST_OFF', b'stream', b'endobj', 'ST_POS',
                          'ST_FOUND')

            def hay_stream():
                self.copiar('ST_POS', 'ST_DPOS')
                self.leer_pdf('ST_DPOS', 'ST_C')
                self.igual('ST_C', 13, 'ST_F1')

                def cr():
                    b.add(c['ST_DPOS'], 1)
                    self.leer_pdf('ST_DPOS', 'ST_C')
                    self.igual('ST_C', 10, 'ST_F2')

                    def lf():
                        b.add(c['ST_DPOS'], 1)

                    self.si('ST_F2', lf)

                self.si('ST_F1', cr)
                self.no('ST_F1', 'ST_F3')

                def no_cr():
                    self.igual('ST_C', 10, 'ST_F4')

                    def lf():
                        b.add(c['ST_DPOS'], 1)

                    self.si('ST_F4', lf)

                self.si('ST_F3', no_cr)
                self.leer_longitud_clave('ST_OFF', 'ST_LEN', 'ST_LOK')

                def sin_len():
                    self.poner('ST_LEN', 0)

                self.si_cero('ST_LOK', sin_len)
                self.poner('LIM1', 0)
                self.menor('ST_DPOS', 'LENR', 'ST_DPOSOK')

                def preparar():
                    self.copiar('LENR', 'LIM1')
                    self.restar('LIM1', 'ST_DPOS')
                    self.menor('LIM1', 'ST_LEN', 'F1')

                    def cap1():
                        self.copiar('LIM1', 'ST_LEN')

                    self.si('F1', cap1)

                self.si('ST_DPOSOK', preparar)
                self.si_cero('ST_DPOSOK', lambda: b.clear(c['ST_LEN']))
                self._hook_cifrado_stream_bf('stream', num_nombre,
                                             'ST_DPOS', 'ST_LEN')
                self.copiar('ST_DPOS', 'CS_POS')
                self.copiar('ST_LEN', 'CS_IREM')
                self.copiar('ST_LEN', 'CS_IMAX')
                self.poner('CS_WREM', 0)
                self.es_flate_simple('ST_OFF', 'ST_FLATE')

                def flate_sel():
                    self.poner('CS_MODE', 2)
                    self.poner('CS_VIA', 0)
                    self.poner('CS_FL_INIT', 0)
                    self.poner('CS_FL_PAUSA', 0)
                    self.poner('CS_OTOT', 0)
                    self.poner('CS_PRED', 1)
                    self.poner('CS_COLORS', 1)
                    self.poner('CS_COLUMNS', 1)
                    self.poner('CS_PREK', 0)
                    self.poner('CS_FK', 0)
                    self.poner('CS_EARLY', 1)
                    self.poner('CS_FM', 0)
                    self.poner('CS_SFIN', 0)
                    # Tope generico de salida ante bombas de descompresion.
                    fijar_tope_salida()
                    layout = flate.disposicion(0, FLATE_STREAM_OFF)
                    for nombre in flate.NOMBRES_ESCALARES:
                        b.clear(layout[nombre])

                self.si('ST_FLATE', flate_sel)

                def no_flate():
                    self._cs_clasificar_stream('ST_OFF')

                    def streaming():
                        self.poner('CS_FL_INIT', 0)
                        self.poner('CS_FL_PAUSA', 0)
                        self.poner('CS_OTOT', 0)
                        self.poner('CS_SFIN', 0)
                        layout = flate.disposicion(0, FLATE_STREAM_OFF)
                        for nombre in flate.NOMBRES_ESCALARES:
                            b.clear(layout[nombre])
                        # Inicializa los estados pull (los escalares; las
                        # matrices de LZW no necesitan limpieza).
                        for _f in ('asciihex', 'ascii85', 'runlength'):
                            filtros_stream.iniciar_flujo(
                                b, _layout_flujo(_f), _f)
                        filtros_stream.iniciar_flujo(
                            b, _layout_flujo('lzw'), 'lzw',
                            early_change_cell=c['CS_EARLY'])
                        self.igual('CS_PRED', 1, 'CS_F6')

                        def init_pred():
                            filtros_stream.iniciar_predictor(
                                b, _layout_pred_stream(),
                                predictor_cell=c['CS_PRED'],
                                colors_cell=c['CS_COLORS'],
                                columns_cell=c['CS_COLUMNS'])

                        self.si_cero('CS_F6', init_pred)
                        self.igual('CS_FM', 0, 'CS_F6')

                        def setup_flate():
                            self.poner('CS_MODE', 2)
                            fijar_tope_salida()

                        def setup_pull():
                            self.poner('CS_MODE', 4)
                            fijar_tope_salida()

                        self.si('CS_F6', setup_flate)
                        self.si_cero('CS_F6', setup_pull)

                    self.si('CS_OK', streaming)

                    def generico():
                        self.emitir_pipeline('ST_OFF', 'ST_DPOS', 'ST_LEN')

                        def pipe_ok():
                            self.poner('CS_MODE', 3)
                            self.poner('CS_GPOS', 0)
                            self.copiar('FT_CLEN', 'CS_GLEN')

                        def pipe_sin():
                            self.poner('CS_MODE', 1)

                        self.si('FT_OK', pipe_ok)
                        self.si('FT_SIN', pipe_sin)

                    self.si_cero('CS_OK', generico)

                self.si_cero('ST_FLATE', no_flate)

            self.si('ST_FOUND', hay_stream)

        self.si('ST_OK', hay_off)

    # Un contenido que son megas de blancos, citado muchas veces en /Contents, se
    # lee una: las demás es un blanco.  CS_BLO = 1 + el número (o 1 si es un
    # formulario) del contenido que hasta ahora es todo blancos; de ahí en
    # adelante, desde CS_BLI.  Se apunta qué lugar ocupaba en /Contents, y solo
    # vale para los de detrás: así releer desde el principio da los mismos trozos.
    def _cs_mira_blancos(self):
        def mira():
            self.memo.blancos(self.c['CS_BLI'], self.c['CS_CHUNK_N'])
            self.menor('CS_BLI', 'CS_CHUNK_N', 'CS_BLF')
            self.si('CS_BLF', lambda: self.poner('CS_BLO', 0))
        if self.memo is not None:
            self.si('CS_BLO', mira)

    def _cs_acaba_blanco(self):
        self._cs_mira_blancos()

        def era():
            self.b.sub(self.c['CS_BLO'], 1)
            self.si('CS_BLO', lambda: self._memo_apunta(
                _memo.BLANCOS, 'CS_BLO', 'CN_CNT'))
            self.poner('CS_BLO', 0)
        self.si('CS_BLO', era)

    def _cs_en_blanco(self):
        """Abre el contenido CN_NUM de un array, salvo que se sepa que es blanco"""
        b, c = self.b, self.c
        self._memo_busca(_memo.BLANCOS, 'CN_NUM', 'MEMO_V')
        self.poner('MEMO_K', 0)
        self.si('MEMO_V', lambda: (
            b.sub(c['MEMO_V'], 1),
            self.menor('MEMO_V', 'CN_CNT', 'MEMO_K')))

        def uno():
            self.poner('MEMO_V', 32)
            self.contenido_stream_escribir('CS_CHUNK_N', 'MEMO_V')
            b.add(c['CS_CHUNK_N'], 1)

        def abre():
            self.copiar('CN_NUM', 'CS_BLO')
            b.add(c['CS_BLO'], 1)
            self.copiar('CS_CHUNK_N', 'CS_BLI')
            self._cs_abrir_stream('CN_NUM')
        self.copiar('MEMO_K', 'MEMO_V')
        self.si_cero('MEMO_V', abre)
        self.si('MEMO_K', uno)

    def _cs_acaba_trozo(self):
        """Un formulario que tras megas de blancos lleva poca cosa, y acaba en
        este trozo: se guarda lo que no son blancos"""
        self._cs_mira_blancos()

        def forma():
            self.copiar('CS_BLF', 'CS_F1')
            self.si('CS_DONE', lambda: self.si('CS_F1', self.memo.guarda))
            self.si('CS_BLF', lambda: self.poner('CS_BLZ', 0))
        if self.memo is not None:
            self.si('CS_BLZ', forma)
        self.poner('CS_BLI', 0)

    def _cs_intentar_siguiente(self):
        """Avanza un elemento de /Contents y abre su stream (o cierra)."""
        b = self.b
        c = self.c
        self.poner('CS_MODE', 0)
        self._cs_acaba_blanco()
        self.menor('CN_CNT', 'C_OTMAX', 'CS_F1')

        def cap():
            self.poner('CN_HAVE', 0)

        self.si_cero('CS_F1', cap)

        def con_haber():
            def forma():
                self.copiar('CS_FORMA', 'CN_NUM')
                b.sub(c['CN_NUM'], 1)
                self.poner('CN_OK', 1)

            def directo():
                self.si('CS_FORMA', forma)
                self.si_cero('CS_FORMA', lambda: self.parsear_ref(
                    'CN_POS', 'CN_NUM', 'CN_OK'))

                def ok():
                    self.poner('CN_HAVE', 0)
                    b.add(c['CN_CNT'], 1)
                    self.poner('CS_BLO', 1)
                    self.copiar('CS_CHUNK_N', 'CS_BLI')
                    self._cs_abrir_stream('CN_NUM')

                self.si('CN_OK', ok)

                def mal():
                    self.poner('CN_HAVE', 0)

                self.si_cero('CN_OK', mal)

            def arreglo():
                self.poner('RG_LISTA', 1)
                self.saltar_ws('CN_POS')
                self.leer_pdf('CN_POS', 'CN_C')
                self.igual('CN_C', 93, 'CN_F2')

                def cierra():
                    self.poner('CN_HAVE', 0)

                self.si('CN_F2', cierra)

                def elem():
                    self.parsear_ref('CN_POS', 'CN_NUM', 'CN_OK')
                    self.poner('RG_LISTA', 0)

                    def ok():
                        b.add(c['CN_CNT'], 1)
                        self.igual('CN_CNT', 64, 'CN_F1')
                        self.si('CN_F1', lambda: self.poner('RG_FIJA', 1))
                        self._cs_en_blanco()

                    self.si('CN_OK', ok)

                    def mal():
                        # null u otro elemento que no es referencia: seguir
                        # byte a byte hasta la siguiente
                        b.add(c['CN_POS'], 1)
                        self.menor('CN_POS', 'LEN', 'CN_HAVE')
                        self.igual('CN_C', 62, 'CN_F1')
                        self.si('CN_F1', lambda: self.poner('CN_HAVE', 0))

                    self.si_cero('CN_OK', mal)

                self.si_cero('CN_F2', elem)
                self.poner('RG_LISTA', 0)

            self.si('CN_ARR', arreglo)
            self.si_cero('CN_ARR', directo)
            self.si_cero('CN_HAVE', lambda: self.poner('RG_FIJA', 0))

        self.si('CN_HAVE', con_haber)

    def emitir_cs_reabastecer(self):
        """Rellena el chunk de contenido (CS_CHUNK_N bytes en CONT_BASE).

        Consume en secuencia los streams de /Contents concatenados (como PDF):
        planos desde el PDF, Flate con flate.py reanudable (pausa al llenar
        el chunk) y filtros genericos pequenos ya volcados por el pipeline.
        Deja POS=0, REM=CS_CHUNK_N y CLEN=CS_CHUNK_N; si ya no queda
        contenido deja CS_DONE=1 y CS_CHUNK_N=0.
        """
        b = self.b
        c = self.c

        def consumir(bb, Cfl):
            # Aplica el predictor (si CS_PRED!=1) al byte descomprimido y
            # escribe en el chunk los bytes validos.
            self.igual('CS_PRED', 1, 'CS_F1')

            def sin_pred():
                bb.clear(c['CS_WB'])
                bb.copy(Cfl['BYTE'], c['CS_WB'], c['T4'])
                bb.set(c['CS_WOK'], 1)

            def con_pred():
                filtros_stream.empujar_predictor(
                    bb, _layout_pred_stream(), Cfl['BYTE'],
                    c['CS_WB'], c['CS_WOK'])

            self.si('CS_F1', sin_pred)
            self.si_cero('CS_F1', con_pred)
            bb.add(c['CS_OTOT'], 1)

            def escribe():
                inflate.escribir_dinamico(bb, CONT_STREAM_LOG, c['CS_CHUNK_N'],
                                          c['CS_WB'], c['DTMP'])
                bb.add(c['CS_CHUNK_N'], 1)
                self.menor('CS_CHUNK_N', 'CS_CAP', 'CS_F1')
                bb.clear(c['CS_F3'])
                bb.clear(c['CS_F2'])
                bb.not_(c['CS_F1'], c['CS_F2'], c['CS_F3'], 0)

                def pausa():
                    bb.set(c['CS_FL_PAUSA'], 1)
                    bb.clear(Cfl['ACTIVO'])
                    bb.clear(Cfl['EMIT_CONT'])

                bb.if_(c['CS_F2'], pausa)

            self.si('CS_WOK', escribe)
            # Tope de salida: si CS_OTOT >= CS_OMAX se corta el stream.
            self.menor('CS_OTOT', 'CS_OMAX', 'CS_F1')
            bb.clear(c['CS_F3'])
            bb.clear(c['CS_F2'])
            bb.not_(c['CS_F1'], c['CS_F2'], c['CS_F3'], 0)

            def corta():
                bb.clear(Cfl['ACTIVO'])
                bb.clear(Cfl['EMIT_CONT'])

            bb.if_(c['CS_F2'], corta)

        def agota_flate(out, Cfl, bb):
            bb.clear(out)
            bb.set(Cfl['FL_ESTADO'], 1)
            bb.clear(Cfl['ACTIVO'])
            bb.clear(Cfl['EMIT_CONT'])

        def leer_entrada(bb, Cfl, out):
            self.igual('CS_PREK', 0, 'CS_F1')

            def directo():
                bb.clear(c['CS_F2'])
                bb.is_zero(c['CS_IREM'], c['CS_F1'], c['CS_F2'], 0)

                def agota():
                    agota_flate(out, Cfl, bb)

                bb.if_(c['CS_F1'], agota)
                bb.clear(c['CS_F2'])
                bb.is_nonzero(c['CS_IREM'], c['CS_F1'], c['CS_F2'], 0)

                def lee():
                    self._cs_leer_pdf_addr(out)

                bb.if_(c['CS_F1'], lee)

            def con_pre():
                self.igual('CS_PREK', 2, 'CS_T0')

                def ahx():
                    filtros_stream.siguiente_flujo(
                        bb, _layout_flujo('asciihex'), 'asciihex',
                        entrada=self._cs_entrada_pdf,
                        out=c['CS_T2'], ok=c['CS_T3'])

                def a85():
                    filtros_stream.siguiente_flujo(
                        bb, _layout_flujo('ascii85'), 'ascii85',
                        entrada=self._cs_entrada_pdf,
                        out=c['CS_T2'], ok=c['CS_T3'])

                self.si('CS_T0', ahx)
                self.igual('CS_PREK', 2, 'CS_T0')
                self.si_cero('CS_T0', a85)
                self.es_cero('CS_T3', 'CS_F2')

                def sin_byte():
                    agota_flate(out, Cfl, bb)

                self.si('CS_F2', sin_byte)

                def copia():
                    bb.clear(out)
                    bb.clear(c['T4'])
                    bb.copy(c['CS_T2'], out, c['T4'])

                self.si('CS_T3', copia)

            # directo pisa CS_F1; no re-testearlo para la rama else.
            self.si('CS_F1', directo)
            self.si('CS_PREK', con_pre)

        self.poner('CS_CHUNK_N', 0)
        self.poner('CS_SALTO', 0)
        self.copiar('CS_SALTA', 'CS_SALT0')
        self.poner('CS_BLI', 0)
        self.poner('CS_BLF', 0)
        b.set(c['CS_F5'], 1)

        def bucle():
            b.clear(c['CS_F5'])
            self.menor('CS_CHUNK_N', 'CS_CAP', 'CS_F1')
            self.es_cero('CS_DONE', 'CS_F2')
            self.y('CS_F1', 'CS_F2', 'CS_F3')

            def cuerpo():
                self.igual('CS_MODE', 0, 'CS_F1')
                self.si('CS_F1', self._cs_intentar_siguiente)
                self.igual('CS_MODE', 1, 'CS_F1')

                def modo1():
                    b.set(c['CS_F4'], 1)

                    def paso():
                        b.clear(c['CS_F4'])
                        self.es_cero('CS_IREM', 'CS_F1')

                        def fin():
                            self.poner('CS_MODE', 0)

                        self.si('CS_F1', fin)
                        self.no('CS_F1', 'CS_F2')
                        self.menor('CS_CHUNK_N', 'CS_CAP', 'CS_F3')
                        self.y('CS_F2', 'CS_F3', 'CS_F1')

                        def lee():
                            self._cs_leer_pdf_addr(c['CS_BYTE'])
                            self.contenido_stream_escribir('CS_CHUNK_N',
                                                           'CS_BYTE')
                            b.add(c['CS_CHUNK_N'], 1)
                            b.set(c['CS_F4'], 1)

                        self.si('CS_F1', lee)

                    b.while_(c['CS_F4'], paso)
                    self.es_cero('CS_IREM', 'CS_F1')

                    def fin2():
                        self.poner('CS_MODE', 0)

                    self.si('CS_F1', fin2)

                self.si('CS_F1', modo1)
                self.igual('CS_MODE', 2, 'CS_F1')

                def modo2():
                    self.es_cero('CS_FL_INIT', 'CS_F1')

                    def sin_init():
                        self.es_cero('CS_IMAX', 'CS_F2')

                        def vacio():
                            self.poner('CS_MODE', 0)

                        self.si('CS_F2', vacio)

                    self.si('CS_F1', sin_init)
                    self.igual('CS_MODE', 2, 'CS_F1')

                    def corre():
                        layout = flate.emitir_flate(
                            b, buffer=False, consumir=consumir,
                            base_fis=FLATE_STREAM_OFF,
                            entrada_leer=leer_entrada,
                            reanudable=True,
                            iniciado=c['CS_FL_INIT'],
                            pausa=c['CS_FL_PAUSA'],
                            max_entrada_celda=c['CS_IMAX'])
                        b.clear(c['CS_T0'])
                        b.is_zero(layout['ACTIVO'], c['CS_F1'],
                                  c['CS_T0'], 0)

                        def activo_cero():
                            self.es_cero('CS_FL_PAUSA', 'CS_F2')

                            def termina():
                                self.poner('CS_MODE', 0)

                            self.si('CS_F2', termina)

                        self.si('CS_F1', activo_cero)

                    def elige():
                        if self.infla is None or self.rango is None:
                            corre()
                            return
                        self.mayor_const('CS_PREK', 1, 'CS_F1')
                        self.no('CS_F1', 'CS_F3')
                        self.igual('CS_PRED', 1, 'CS_F2')
                        self.y('CS_F3', 'CS_F2', 'CS_F4')
                        # quien empieza un stream lo acaba, aunque a medias se
                        # haya traído el PDF entero
                        self.es_cero('CS_FL_INIT', 'CS_F1')
                        self.si('CS_F1', lambda: (
                            self._cs_puede(), self.copiar('CS_PUEDE', 'CS_VIA')))
                        self.y('CS_F4', 'CS_VIA', 'CS_F4')
                        self.si('CS_F4', self._cs_infla)
                        self.si_cero('CS_F4', corre)
                        self.poner('CS_F4', 0)

                    self.si('CS_F1', elige)

                self.si('CS_F1', modo2)
                self.igual('CS_MODE', 3, 'CS_F1')

                def modo3():
                    b.set(c['CS_F4'], 1)

                    def paso():
                        b.clear(c['CS_F4'])
                        self.menor('CS_GPOS', 'CS_GLEN', 'CS_F1')
                        self.menor('CS_CHUNK_N', 'CS_CAP', 'CS_F2')
                        self.y('CS_F1', 'CS_F2', 'CS_F3')

                        def copia():
                            self._flat_leer(FILT_SRC, 'CS_GPOS', 'CS_BYTE')
                            self.contenido_stream_escribir('CS_CHUNK_N',
                                                           'CS_BYTE')
                            b.add(c['CS_CHUNK_N'], 1)
                            b.add(c['CS_GPOS'], 1)
                            b.set(c['CS_F4'], 1)

                        self.si('CS_F3', copia)

                    b.while_(c['CS_F4'], paso)
                    self.menor('CS_GPOS', 'CS_GLEN', 'CS_F1')

                    def fin():
                        self.poner('CS_MODE', 0)

                    self.si_cero('CS_F1', fin)

                self.si('CS_F1', modo3)
                self.igual('CS_MODE', 4, 'CS_F1')

                def modo4():
                    b.set(c['CS_F4'], 1)

                    def paso():
                        b.clear(c['CS_F4'])
                        self.menor('CS_CHUNK_N', 'CS_CAP', 'CS_F1')
                        self.es_cero('CS_SFIN', 'CS_F2')
                        self.y('CS_F1', 'CS_F2', 'CS_F3')

                        def dentro():
                            for _k, _f in ((2, 'asciihex'), (3, 'ascii85'),
                                           (4, 'runlength'), (5, 'lzw')):
                                self.igual('CS_FK', _k, 'CS_F6')

                                def corre(_f=_f):
                                    filtros_stream.siguiente_flujo(
                                        b, _layout_flujo(_f), _f,
                                        entrada=self._cs_entrada_pdf,
                                        out=c['CS_PB'], ok=c['CS_POK'])

                                self.si('CS_F6', corre)
                            self.es_cero('CS_POK', 'CS_F7')

                            def eof():
                                self.poner('CS_SFIN', 1)
                                self.poner('CS_MODE', 0)

                            self.si('CS_F7', eof)

                            def hay_byte():
                                self.igual('CS_PRED', 1, 'CS_F8')

                                def sin_pred():
                                    b.clear(c['CS_WB'])
                                    b.copy(c['CS_PB'], c['CS_WB'],
                                           c['T4'])
                                    b.set(c['CS_WOK'], 1)

                                def con_pred():
                                    filtros_stream.empujar_predictor(
                                        b, _layout_pred_stream(),
                                        c['CS_PB'], c['CS_WB'],
                                        c['CS_WOK'])

                                self.si('CS_F8', sin_pred)
                                self.si_cero('CS_F8', con_pred)
                                self.menor('CS_OTOT', 'CS_OMAX', 'CS_F9')

                                def cabe():
                                    def escribe():
                                        self.contenido_stream_escribir(
                                            'CS_CHUNK_N', 'CS_WB')
                                        b.add(c['CS_CHUNK_N'], 1)
                                        b.add(c['CS_OTOT'], 1)

                                    self.si('CS_WOK', escribe)

                                def supera():
                                    self.poner('CS_SFIN', 1)
                                    self.poner('CS_MODE', 0)

                                self.si('CS_F9', cabe)
                                self.si_cero('CS_F9', supera)

                            self.si('CS_POK', hay_byte)

                        self.si('CS_F3', dentro)
                        # Continuar mientras el modo siga siendo 4, el chunk
                        # tenga hueco y el filtro no haya terminado.
                        self.igual('CS_MODE', 4, 'CS_F11')
                        self.menor('CS_CHUNK_N', 'CS_CAP', 'CS_F12')
                        self.es_cero('CS_SFIN', 'CS_F6')
                        self.y('CS_F11', 'CS_F12', 'CS_F9')
                        self.y('CS_F9', 'CS_F6', 'CS_F10')

                        def repite2():
                            b.set(c['CS_F4'], 1)

                        self.si('CS_F10', repite2)

                    b.while_(c['CS_F4'], paso)

                self.si('CS_F1', modo4)
                # Si no queda stream por abrir, marca fin de pagina.
                self.es_cero('CS_MODE', 'CS_F1')

                def sin_modo():
                    self.es_cero('CN_HAVE', 'CS_F2')

                    def sin_mas():
                        self.poner('CS_DONE', 1)

                    self.si('CS_F2', sin_mas)

                self.si('CS_F1', sin_modo)

            self.si('CS_F3', cuerpo)
            self.menor('CS_CHUNK_N', 'CS_CAP', 'CS_F1')
            self.es_cero('CS_DONE', 'CS_F2')
            self.y('CS_F1', 'CS_F2', 'CS_F3')

            def repite():
                b.set(c['CS_F5'], 1)

            self.si('CS_F3', repite)

        b.while_(c['CS_F5'], bucle)
        self._cs_acaba_trozo()
        self.poner('POS', 0)
        self.copiar('CS_CHUNK_N', 'REM')
        self.copiar('CS_CHUNK_N', 'CLEN')

    # ------------------------------------------------------------------
    # PDF real en BF: cadena de filtros (Flate/ASCIIHex/ASCII85/RunLength/
    # LZW con /DecodeParms y predictores) sobre buffers planos lineales.
    # ------------------------------------------------------------------
    def _plano(self, cuerpo):
        """Ejecuta `cuerpo()` con b.arena temporal None (contrato filtros.py)."""
        b = self.b
        arena = b.arena
        b.arena = None
        try:
            return cuerpo()
        finally:
            b.arena = arena

    def _de_flat(self, flat_addr, dst_nombre):
        b = self.b
        b.clear(self.c[dst_nombre])
        b.clear(self.c['T4'])
        b.copy(flat_addr, self.c[dst_nombre], self.c['T4'])

    def _a_flat(self, src_nombre, flat_addr):
        b = self.b
        b.clear(flat_addr)
        b.clear(self.c['T4'])
        b.copy(self.c[src_nombre], flat_addr, self.c['T4'])

    def _flat_leer(self, base, idx_nombre, out_nombre):
        Cmini = {'R': FILT_WORK, 'S6': FILT_WORK + 6}
        filtros._leer_buf(self.b, Cmini, base, self.c[idx_nombre],
                          self.c[out_nombre])

    def _flat_escribir(self, base, idx_nombre, val_nombre):
        Cmini = {'R': FILT_WORK, 'S6': FILT_WORK + 6}
        filtros._escribir_buf(self.b, Cmini, base, self.c[idx_nombre],
                              self.c[val_nombre])

    def _emitir_filtro_bf(self, nombre, **kw):
        b = self.b
        kwargs = dict(src=FILT_SRC, dst=FILT_DST, src_len=FILT_LA,
                      out_len=FILT_LB, work=FILT_WORK, cap=CAP_FILTRO)
        kwargs.update(kw)
        fn = getattr(filtros, 'emitir_' + nombre)
        self._plano(lambda: fn(b, **kwargs))

    def _volcar_salida_a_src(self):
        """Copia FILT_DST[0..FT_CLEFT) a FILT_SRC; FT_CLEN = CLEFT."""
        b = self.b
        c = self.c
        self._de_flat(FILT_LB, 'FT_CLEFT')
        self.poner('FT_CPOS', 0)
        b.set(c['FT_Z1'], 1)

        def bucle():
            b.clear(c['FT_Z1'])
            self.menor('FT_CPOS', 'FT_CLEFT', 'FT_Z2')
            def dentro():
                self._flat_leer(FILT_DST, 'FT_CPOS', 'FT_CPU')
                self._flat_escribir(FILT_SRC, 'FT_CPOS', 'FT_CPU')
                b.add(c['FT_CPOS'], 1)
                b.set(c['FT_Z1'], 1)
            self.si('FT_Z2', dentro)

        b.while_(c['FT_Z1'], bucle)
        self.copiar('FT_CLEFT', 'FT_CLEN')
        # La etapa siguiente (p. ej. predictor) lee FILT_LA como src_len.
        self._a_flat('FT_CLEFT', FILT_LA)

    def _saltar_cabecera_obj(self, off_nombre, out_nombre, ok_nombre):
        """out = pos tras `N G obj` (saltando espacios) o ok=0."""
        self._asegurar_celdas('SC_POS', 'SC_OK')
        self.subprograma(
            'saltar_cabecera', lambda: self._saltar_cabecera('SC_POS', 'SC_OK'),
            entra=((off_nombre, 'SC_POS'),),
            sale=(('SC_POS', out_nombre), ('SC_OK', ok_nombre)))

    def _saltar_cabecera(self, out_nombre, ok_nombre):
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.leer_entero(out_nombre, 'FT_T0', 'FT_H1')
        def ok1():
            self.leer_entero(out_nombre, 'FT_T1', 'FT_H2')
            def ok2():
                self.saltar_ws(out_nombre)
                self.consumir_palabra(out_nombre, b'obj', 'FT_H3')
                def ok3():
                    self.saltar_ws(out_nombre)
                    self.poner(ok_nombre, 1)
                self.si('FT_H3', ok3)
            self.si('FT_H2', ok2)
        self.si('FT_H1', ok1)

    def _byte_rel(self, pos_nombre, off, dest_nombre):
        """dest = PDF[pos_nombre + off] si está dentro; 0 si no."""
        b = self.b
        c = self.c
        self.poner(dest_nombre, 0)
        self.copiar(pos_nombre, 'FT_K1')
        if off:
            b.add(c['FT_K1'], off)
        self.menor('FT_K1', 'LEN', 'FT_K2')
        def lee():
            self.leer_pdf('FT_K1', dest_nombre)
        self.si('FT_K2', lee)

    def _avanzar_nombre_pdf(self, pos_nombre):
        """Avanza pos sobre un nombre PDF hasta (sin incluir) su delimitador."""
        b = self.b
        c = self.c
        b.add(c[pos_nombre], 1)
        b.set(c['FT_K1'], 1)
        def bucle():
            b.clear(c['FT_K1'])
            self.menor(pos_nombre, 'LEN', 'FT_K2')
            def dentro():
                self.leer_pdf(pos_nombre, 'FT_K3')
                self._es_delim('FT_K3', 'FT_F1')
                def no_delim():
                    b.add(c[pos_nombre], 1)
                    b.set(c['FT_K1'], 1)
                self.si_cero('FT_F1', no_delim)
            self.si('FT_K2', dentro)
        b.while_(c['FT_K1'], bucle)

    def resolver_objeto_off(self, num_nombre, off_nombre, ok_nombre):
        """Otro nombre de buscar_off (la tabla ya incluye lo reconstruido)."""
        self.buscar_off(num_nombre, off_nombre, ok_nombre)

    def resolver_valor_clave(self, off_nombre, clave, out_pos_nombre,
                             found_nombre, parada=b'stream'):
        """Busca `clave` desde el offset `off` y resuelve refs `N G R`
        (hasta 2 saltos) con una búsqueda secuencial compacta.  Se busca hasta
        `parada`: en un objeto que no es un stream, b'endobj'; con None, solo
        entre las claves del diccionario."""
        b = self.b
        c = self.c
        if parada is None:
            self.scan_key_dict(off_nombre, clave, 'FT_XPOS', found_nombre)
        else:
            self.scan_key(off_nombre, clave, parada, 'FT_XPOS',
                          found_nombre)
        self.poner('FT_T3', 0)
        def hay():
            self.saltar_ws('FT_XPOS')
            if out_pos_nombre != 'FT_XPOS':
                self.copiar('FT_XPOS', out_pos_nombre)
            self.poner('FT_T3', 1)
            b.set(c['FT_Z3'], 1)
        self.si(found_nombre, hay)
        self.poner('FT_Z4', 0)
        def bucle():
            b.clear(c['FT_Z3'])
            self.copiar(out_pos_nombre, 'FT_T4')
            self.parsear_ref('FT_T4', 'FT_REF', 'FT_OK2')
            def es_ref():
                self.resolver_objeto_off('FT_REF', 'FT_OBJ', 'FT_F1')
                def hay_obj():
                    self._saltar_cabecera_obj('FT_OBJ', 'FT_T5', 'FT_F2')
                    def ok_cab():
                        if out_pos_nombre != 'FT_T5':
                            self.copiar('FT_T5', out_pos_nombre)
                        b.add(c['FT_Z4'], 1)
                        self.menor('FT_Z4', 'C2', 'FT_F3')
                        def sigue():
                            b.set(c['FT_Z3'], 1)
                        self.si('FT_F3', sigue)
                    self.si('FT_F2', ok_cab)
                    def sin_cab():
                        b.clear(c['FT_T3'])
                    self.si_cero('FT_F2', sin_cab)
                self.si('FT_F1', hay_obj)
                def sin_obj():
                    b.clear(c['FT_T3'])
                self.si_cero('FT_F1', sin_obj)
            self.si('FT_OK2', es_ref)
        b.while_(c['FT_Z3'], bucle)
        def invalida():
            b.clear(c[found_nombre])
        self.si_cero('FT_T3', invalida)

    def leer_longitud_clave(self, off_nombre, out_len_nombre, ok_nombre):
        """/Length directo o indirecto; si no acaba en `endstream`, lo busca."""
        self._asegurar_celdas('LG_OFF', 'LG_LEN', 'LG_OK')
        self.subprograma(
            'leer_longitud',
            lambda: self._leer_longitud('LG_OFF', 'LG_LEN', 'LG_OK'),
            entra=((off_nombre, 'LG_OFF'),),
            sale=(('LG_LEN', out_len_nombre), ('LG_OK', ok_nombre)))

    def quita_texto(self, off_nombre):
        """Si el stream de ese objeto va en ASCII85 o en hexadecimal, lo deja sin
        ello (destexto.py).  Antes de mirar nada de su diccionario."""
        if self.destexto is None:
            return
        self._asegurar_celdas(*('XT_' + n for n in (
            'OFF', 'P', 'Q', 'K', 'E', 'D', 'DE', 'S', 'L', 'C', 'F', 'G', 'T',
            'ARR', 'SIG')))
        self.subprograma('quita_texto', lambda: self.destexto('XT_OFF'),
                         entra=((off_nombre, 'XT_OFF'),))

    def _leer_longitud(self, off_nombre, out_len_nombre, ok_nombre):
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.poner(out_len_nombre, 0)
        self.resolver_valor_clave(off_nombre, b'/Length', 'FT_T5',
                                  'FT_Z8')
        def hay():
            self.saltar_ws('FT_T5')
            self.leer_entero('FT_T5', out_len_nombre, ok_nombre)
        self.si('FT_Z8', hay)
        self.scan_key(off_nombre, b'stream', b'endobj', 'LG_D', 'LG_G')

        def comprueba():
            self.saltar_fin_linea('LG_D')
            self.copiar('LG_D', 'LG_P')
            self.sumar(out_len_nombre, 'LG_P')
            self.menor('LG_P', 'LENR', 'LG_F')
            self.poner('LG_G', 0)

            def mira():
                self.saltar_ws('LG_P')
                self.consumir_palabra('LG_P', b'endstream', 'LG_G')
            self.si('LG_F', mira)

            def busca():
                self.scan_key('LG_D', b'endstream', b'\0endobj\0', 'LG_P',
                              'LG_F')

                def encontrado():
                    # Sin la palabra ni el fin de línea que la precede.
                    b.sub(c['LG_P'], 10)
                    for ch in (10, 13):
                        self.leer_pdf('LG_P', 'LG_C')
                        self.igual('LG_C', ch, 'LG_F')
                        self.menor('LG_D', 'LG_P', 'LG_G')
                        self.y('LG_F', 'LG_G', 'LG_F')
                        self.si('LG_F', lambda: b.sub(c['LG_P'], 1))
                    b.add(c['LG_P'], 1)
                    self.menor('LG_P', 'LG_D', 'LG_F')
                    self.si('LG_F', lambda: self.copiar('LG_D', 'LG_P'))
                    self.copiar('LG_P', out_len_nombre)
                    self.restar(out_len_nombre, 'LG_D')
                    self.poner(ok_nombre, 1)
                self.si('LG_F', encontrado)
            self.si_cero('LG_G', busca)
        self.si('LG_G', comprueba)

    def leer_nombre_filtro(self, pos_nombre, code_nombre, ok_nombre):
        """Lee un nombre de filtro en pos (con '/' inicial) y lo codifica."""
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.poner(code_nombre, 0)
        self.saltar_ws(pos_nombre)
        self.menor(pos_nombre, 'LEN', 'FT_F1')
        def dentro():
            self.leer_pdf(pos_nombre, 'FT_C')
            self.igual('FT_C', 47, 'FT_F2')
            def barra():
                self.copiar(pos_nombre, 'FT_T0')
                b.add(c['FT_T0'], 1)
                self._byte_rel(pos_nombre, 1, 'FT_C')
                def prueba(ch, codigo):
                    self.igual('FT_C', ch, 'FT_F3')
                    def pon():
                        self.poner(code_nombre, codigo)
                        self.poner(ok_nombre, 1)
                    self.si('FT_F3', pon)
                # F -> FlateDecode/Fl; L -> LZW; R -> RunLength
                prueba(ord('F'), 1)
                prueba(ord('L'), 5)
                prueba(ord('R'), 4)
                # DCT, JBIG2, JPX y CCITT(Fax): solo los atienden las imágenes
                prueba(ord('D'), 8)
                self.igual('FT_C', ord('J'), 'FT_F4')

                def jbig2_o_jpx():
                    self._byte_rel(pos_nombre, 2, 'FT_C')
                    prueba(ord('B'), 9)
                    prueba(ord('P'), 10)
                self.si('FT_F4', jbig2_o_jpx)
                self.igual('FT_C', ord('C'), 'FT_F4')

                def fax():
                    self._byte_rel(pos_nombre, 2, 'FT_C')
                    prueba(ord('C'), 7)
                self.si('FT_F4', fax)
                def pone_codigo(codigo):
                    self.poner(code_nombre, codigo)
                    self.poner(ok_nombre, 1)
                self.igual('FT_C', ord('A'), 'FT_F4')
                def aes():
                    self._byte_rel(pos_nombre, 2, 'FT_C')
                    self.igual('FT_C', ord('S'), 'FT_F4')
                    self.igual('FT_C', ord('H'), 'FT_F3')
                    def ahx():
                        self.poner(code_nombre, 2)
                        self.poner(ok_nombre, 1)
                    self.si('FT_F3', ahx)
                    self.igual('FT_C', ord('8'), 'FT_F3')
                    def a85():
                        self.poner(code_nombre, 3)
                        self.poner(ok_nombre, 1)
                    self.si('FT_F3', a85)
                    def ascii_():
                        self._byte_rel(pos_nombre, 6, 'FT_C')
                        self.igual('FT_C', ord('H'), 'FT_F3')
                        def hex_():
                            self.poner(code_nombre, 2)
                            self.poner(ok_nombre, 1)
                        self.si('FT_F3', hex_)
                        self.igual('FT_C', ord('8'), 'FT_F3')
                        def ochenta():
                            self.poner(code_nombre, 3)
                            self.poner(ok_nombre, 1)
                        self.si('FT_F3', ochenta)
                    self.si('FT_F4', ascii_)
                self.si('FT_F4', aes)
                def avanza():
                    self._avanzar_nombre_pdf(pos_nombre)
                self.si(ok_nombre, avanza)
            self.si('FT_F2', barra)
        self.si('FT_F1', dentro)

    def _avanzar_nombre_valor(self, pos_nombre):
        """Desde el inicio de un nombre, avanza pos hasta su delimitador."""
        b = self.b
        c = self.c
        b.add(c[pos_nombre], 1)
        b.set(c['FT_K1'], 1)
        def bucle():
            b.clear(c['FT_K1'])
            self.menor(pos_nombre, 'LEN', 'FT_K2')
            def dentro():
                self.leer_pdf(pos_nombre, 'FT_K3')
                self._es_delim('FT_K3', 'FT_F1')
                def no_delim():
                    b.add(c[pos_nombre], 1)
                    b.set(c['FT_K1'], 1)
                self.si_cero('FT_F1', no_delim)
            self.si('FT_K2', dentro)
        b.while_(c['FT_K1'], bucle)

    def calcular_fin_dict(self, start_nombre, end_nombre, ok_nombre):
        """end = pos tras el `>>` que cierra el diccionario en start."""
        b = self.b
        c = self.c
        self.copiar(start_nombre, 'FT_T0')
        self.poner('FT_T1', 0)
        self.poner('FT_T2', 1)
        self.poner(ok_nombre, 0)
        def bucle():
            b.clear(c['FT_T2'])
            self.menor('FT_T0', 'LEN', 'FT_F1')
            def dentro():
                self.leer_pdf('FT_T0', 'FT_C')
                self.copiar('FT_T0', 'FT_T3')
                b.add(c['FT_T3'], 1)
                self.igual('FT_C', 60, 'FT_F2')
                def abre():
                    self.menor('FT_T3', 'LEN', 'FT_F3')
                    def lee2():
                        self.leer_pdf('FT_T3', 'FT_C2')
                        self.igual('FT_C2', 60, 'FT_F4')
                        def si():
                            b.add(c['FT_T0'], 2)
                            b.add(c['FT_T1'], 1)
                            b.set(c['FT_T2'], 1)
                        self.si('FT_F4', si)
                        def no():
                            b.add(c['FT_T0'], 1)
                            b.set(c['FT_T2'], 1)
                        self.si_cero('FT_F4', no)
                    self.si('FT_F3', lee2)
                self.si('FT_F2', abre)
                def no_abre():
                    self.igual('FT_C', 62, 'FT_F2')
                    def cierra():
                        self.menor('FT_T3', 'LEN', 'FT_F3')
                        def lee2():
                            self.leer_pdf('FT_T3', 'FT_C2')
                            self.igual('FT_C2', 62, 'FT_F4')
                            def si():
                                b.add(c['FT_T0'], 2)
                                self.mayor_const('FT_T1', 0, 'FT_F5')
                                def resta():
                                    b.sub(c['FT_T1'], 1)
                                self.si('FT_F5', resta)
                                self.es_cero('FT_T1', 'FT_Z1')
                                def fin():
                                    self.copiar('FT_T0', end_nombre)
                                    self.poner(ok_nombre, 1)
                                    b.clear(c['FT_T2'])
                                self.si('FT_Z1', fin)
                                def sigue():
                                    b.set(c['FT_T2'], 1)
                                self.si_cero('FT_Z1', sigue)
                            self.si('FT_F4', si)
                            def no():
                                b.add(c['FT_T0'], 1)
                                b.set(c['FT_T2'], 1)
                            self.si_cero('FT_F4', no)
                        self.si('FT_F3', lee2)
                    self.si('FT_F2', cierra)
                    def normal():
                        b.add(c['FT_T0'], 1)
                        b.set(c['FT_T2'], 1)
                    self.si_cero('FT_F2', normal)
                self.si_cero('FT_F2', no_abre)
            self.si('FT_F1', dentro)
            def fuera():
                b.clear(c['FT_T2'])
            self.si_cero('FT_F1', fuera)
        b.while_(c['FT_T2'], bucle)

    def leer_params_dict(self, start_nombre, end_nombre):
        """Lee Predictor/Colors/Columns/BitsPerComponent/EarlyChange entre
        start y end (defaults 1/1/1/8/1)."""
        b = self.b
        c = self.c
        self.poner('FT_PRED', 1)
        self.poner('FT_COLORS', 1)
        self.poner('FT_COLUMNS', 1)
        self.poner('FT_BPC', 8)
        self.poner('FT_EARLY', 1)
        self.copiar(start_nombre, 'FT_XPOS')
        b.set(c['FT_Z1'], 1)
        def bucle():
            b.clear(c['FT_Z1'])
            self.menor('FT_XPOS', end_nombre, 'FT_F1')
            def dentro():
                self.leer_pdf('FT_XPOS', 'FT_C')
                self.igual('FT_C', 47, 'FT_F2')
                def normal():
                    b.add(c['FT_XPOS'], 1)
                # antes que barra(), que gasta FT_F2: si no, se comía la barra
                # que sigue pegada a un número (/Predictor 15/Columns 50)
                self.si_cero('FT_F2', normal)
                def barra():
                    dest = 'FT_K1'
                    self.poner(dest, 0)
                    self._byte_rel('FT_XPOS', 1, 'FT_C')
                    # `_byte_rel` usa FT_K1: sin esto una clave desconocida
                    # (/K, /Rows...) no avanzaba nunca
                    self.poner(dest, 0)
                    def elige(ch, celda):
                        self.igual('FT_C', ch, 'FT_F3')
                        def pon():
                            self._a_flat(celda, FT_K2) if False else None
                            self.poner('FT_K1', 1)
                            # guardamos referencia a la celda destino en FT_K3
                            self.copiar('FT_XPOS', 'FT_K3')
                            self.poner('FT_T9', 1)
                        # cada rama fija FT_K3 como nombre de celda destino via
                        # una marca numérica
                    # B->BPC, P->Pred, E->Early, C->Columns/Colors
                    def si_segunda(ch, cuerpo):
                        # /BlackIs1 no es /BitsPerComponent ni /EndOfLine,
                        # /EarlyChange
                        self._byte_rel('FT_XPOS', 2, 'FT_C')
                        self.poner('FT_K1', 0)
                        self.igual('FT_C', ord(ch), 'FT_F5')
                        self.si('FT_F5', cuerpo)
                    self.igual('FT_C', ord('B'), 'FT_F3')
                    def es_b():
                        self.poner('FT_K3', 1)
                        self._avanzar_nombre_valor('FT_XPOS')
                        self.saltar_ws('FT_XPOS')
                        self.leer_entero('FT_XPOS', 'FT_BPC', 'FT_F4')
                        self.poner('FT_K1', 1)
                    self.si('FT_F3', lambda: si_segunda('i', es_b))
                    self.igual('FT_C', ord('P'), 'FT_F3')
                    def es_p():
                        self._avanzar_nombre_valor('FT_XPOS')
                        self.saltar_ws('FT_XPOS')
                        self.leer_entero('FT_XPOS', 'FT_PRED', 'FT_F4')
                        self.poner('FT_K1', 1)
                    self.si('FT_F3', es_p)
                    self.igual('FT_C', ord('E'), 'FT_F3')
                    def es_e():
                        self._avanzar_nombre_valor('FT_XPOS')
                        self.saltar_ws('FT_XPOS')
                        self.leer_entero('FT_XPOS', 'FT_EARLY', 'FT_F4')
                        self.poner('FT_K1', 1)
                    self.si('FT_F3', lambda: si_segunda('a', es_e))
                    self.igual('FT_C', ord('C'), 'FT_F3')
                    def es_c():
                        self._byte_rel('FT_XPOS', 4, 'FT_C')
                        self.igual('FT_C', ord('u'), 'FT_F4')
                        def cols():
                            self._avanzar_nombre_valor('FT_XPOS')
                            self.saltar_ws('FT_XPOS')
                            self.leer_entero('FT_XPOS', 'FT_COLUMNS', 'FT_F5')
                            self.poner('FT_K1', 1)
                        self.si('FT_F4', cols)
                        def colors():
                            self._avanzar_nombre_valor('FT_XPOS')
                            self.saltar_ws('FT_XPOS')
                            self.leer_entero('FT_XPOS', 'FT_COLORS', 'FT_F5')
                            self.poner('FT_K1', 1)
                        self.si_cero('FT_F4', colors)
                    self.si('FT_F3', es_c)
                    def no_match():
                        b.add(c['FT_XPOS'], 1)
                    # `_avanzar_nombre_valor` deja FT_K1 a cero: se pone después
                    self.si_cero('FT_K1', no_match)
                    b.add(c['FT_K1'], 1)  # consume marca
                self.si('FT_F2', barra)
                b.set(c['FT_Z1'], 1)
            self.si('FT_F1', dentro)
            def fuera():
                b.clear(c['FT_Z1'])
            self.si_cero('FT_F1', fuera)
        b.while_(c['FT_Z1'], bucle)

    def preparar_decode_parms(self, off_nombre):
        """Localiza /DecodeParms (dict, array o ref) y guarda su modo."""
        b = self.b
        c = self.c
        self.poner('FT_DPMODE', 0)
        self.poner('FT_DPPOS', 0)
        self.poner('FT_DPEND', 0)
        self.resolver_valor_clave(off_nombre, b'/DecodeParms', 'FT_T5',
                                  'FT_Z8')
        def hay():
            self.copiar('FT_T5', 'FT_DPPOS')
            self.saltar_ws('FT_DPPOS')
            self.menor('FT_DPPOS', 'LEN', 'FT_F2')
            def dentro():
                self.leer_pdf('FT_DPPOS', 'FT_C')
                self.igual('FT_C', 91, 'FT_F3')
                def arr():
                    self.poner('FT_DPMODE', 2)
                    b.add(c['FT_DPPOS'], 1)
                self.si('FT_F3', arr)
                self.igual('FT_C', 60, 'FT_F3')
                def dic():
                    self.copiar('FT_DPPOS', 'FT_T6')
                    b.add(c['FT_T6'], 1)
                    self.menor('FT_T6', 'LEN', 'FT_F4')
                    def d2():
                        self.leer_pdf('FT_T6', 'FT_C2')
                        self.igual('FT_C2', 60, 'FT_F5')
                        def es_dict():
                            self.poner('FT_DPMODE', 1)
                            self.calcular_fin_dict('FT_DPPOS', 'FT_DPEND',
                                                   'FT_F6')
                        self.si('FT_F5', es_dict)
                    self.si('FT_F4', d2)
                self.si('FT_F3', dic)
            self.si('FT_F2', dentro)
        self.si('FT_Z8', hay)

    def preparar_parms_etapa(self):
        """Prepara los /DecodeParms que tocan a la siguiente etapa."""
        b = self.b
        c = self.c
        self.poner('FT_PRED', 1)
        self.poner('FT_COLORS', 1)
        self.poner('FT_COLUMNS', 1)
        self.poner('FT_BPC', 8)
        self.poner('FT_EARLY', 1)
        self.poner('FT_PSTART', 0)
        self.poner('FT_PEND', 0)
        self.poner('FT_F16', 0)
        self.igual('FT_DPMODE', 1, 'FT_F1')
        def modo1():
            self.copiar('FT_DPPOS', 'FT_PSTART')
            self.copiar('FT_DPEND', 'FT_PEND')
            self.poner('FT_F16', 1)
        self.si('FT_F1', modo1)
        self.igual('FT_DPMODE', 2, 'FT_F2')
        def modo2():
            self.saltar_ws('FT_DPPOS')
            self.menor('FT_DPPOS', 'LEN', 'FT_F3')
            def hay():
                self.leer_pdf('FT_DPPOS', 'FT_C')
                self.igual('FT_C', 93, 'FT_F4')
                def cierra():
                    self.poner('FT_DPMODE', 0)
                self.si('FT_F4', cierra)
                self.igual('FT_C', 110, 'FT_F4')
                def nulo():
                    b.add(c['FT_DPPOS'], 4)
                self.si('FT_F4', nulo)
                self.igual('FT_C', 60, 'FT_F4')
                def dic():
                    self.calcular_fin_dict('FT_DPPOS', 'FT_PEND', 'FT_F5')
                    def okd():
                        self.copiar('FT_DPPOS', 'FT_PSTART')
                        self.poner('FT_F16', 1)
                        self.copiar('FT_PEND', 'FT_DPPOS')
                    self.si('FT_F5', okd)
                    def bad():
                        b.add(c['FT_DPPOS'], 1)
                    self.si_cero('FT_F5', bad)
                self.si('FT_F4', dic)
                self.menor('FT_C', 'C58', 'FT_F4')
                self.mayor_const('FT_C', 47, 'FT_F5')
                self.y('FT_F4', 'FT_F5', 'FT_F6')
                def ref():
                    self.copiar('FT_DPPOS', 'FT_T0')
                    self.parsear_ref('FT_T0', 'FT_REF', 'FT_F7')
                    def okr():
                        self.copiar('FT_T0', 'FT_DPPOS')
                        self.resolver_objeto_off('FT_REF', 'FT_OBJ', 'FT_F8')
                        def hay_obj():
                            # FT_PSTART: calcular_fin_dict usa FT_T0 a FT_T3
                            self._saltar_cabecera_obj('FT_OBJ', 'FT_PSTART',
                                                      'FT_F9')
                            def okh():
                                self.calcular_fin_dict('FT_PSTART', 'FT_PEND',
                                                       'FT_F10')
                                def okd():
                                    self.poner('FT_F16', 1)
                                self.si('FT_F10', okd)
                            self.si('FT_F9', okh)
                        self.si('FT_F8', hay_obj)
                    self.si('FT_F7', okr)
                self.si('FT_F6', ref)
                # si ninguno de los casos reconocidos, avanzar 1
                self.igual('FT_C', 93, 'FT_F11')
                self.igual('FT_C', 110, 'FT_F12')
                self.igual('FT_C', 60, 'FT_F13')
                self.o('FT_F11', 'FT_F12', 'FT_F14')
                self.o('FT_F14', 'FT_F13', 'FT_F15')
                def no_es_ref():
                    self.igual('FT_C', 93, 'FT_F11')
                    self.igual('FT_C', 110, 'FT_F12')
                    self.igual('FT_C', 60, 'FT_F13')
                    self.o('FT_F11', 'FT_F12', 'FT_F14')
                    self.o('FT_F14', 'FT_F13', 'FT_F15')
                    self.si_cero('FT_F15', lambda: b.add(c['FT_DPPOS'], 1))
                self.si_cero('FT_F6', no_es_ref)
            self.si('FT_F3', hay)
        self.si('FT_F2', modo2)
        def lee():
            self.leer_params_dict('FT_PSTART', 'FT_PEND')
        self.si('FT_F16', lee)

    def _copiar_pdf_a_flat(self, dpos_nombre, len_nombre):
        """Copia len bytes del PDF (dpos) a FILT_SRC."""
        b = self.b
        c = self.c
        self.copiar(len_nombre, 'FT_CLEN')
        self.copiar(dpos_nombre, 'FT_XPOS')
        self.poner('FT_CPOS', 0)
        b.set(c['FT_Z1'], 1)
        def bucle():
            b.clear(c['FT_Z1'])
            self.menor('FT_CPOS', 'FT_CLEN', 'FT_Z2')
            def dentro():
                self.leer_pdf('FT_XPOS', 'FT_CPU')
                self._flat_escribir(FILT_SRC, 'FT_CPOS', 'FT_CPU')
                b.add(c['FT_XPOS'], 1)
                b.add(c['FT_CPOS'], 1)
                b.set(c['FT_Z1'], 1)
            self.si('FT_Z2', dentro)
        b.while_(c['FT_Z1'], bucle)

    def _aplicar_etapa_filtro(self, code):
        """Decodifica una etapa (y su predictor si toca) y deja SRC/FT_CLEN."""
        b = self.b
        c = self.c
        self._a_flat('FT_CLEN', FILT_LA)
        if code == 1:
            # Flate plano (para cadenas y/o predictor): inflate con buffers
            # planos; work en FILT_WORK (tamaño 1260 + CAP_FILTRO).
            def llama():
                inflate.emitir_inflate(b, FILT_SRC, FILT_LA, FILT_DST,
                                       FILT_LB, FILT_WORK, max_entrada=CAP_FILTRO,
                                       max_salida=CAP_FILTRO)
            self._plano(llama)
        elif code == 2:
            self._emitir_filtro_bf('asciihex')
        elif code == 3:
            self._emitir_filtro_bf('ascii85')
        elif code == 4:
            self._emitir_filtro_bf('runlength')
        elif code == 5:
            self._a_flat('FT_EARLY', FILT_UC)
            self._emitir_filtro_bf('lzw', early_cell=FILT_UC)
        self._volcar_salida_a_src()
        self.menor('FT_CLEN', 'C8192', 'FT_F2')
        self.si_cero('FT_F2', lambda: self.poner('FT_LLENO', 1))
        # Predictor (Flate o LZW) si DecodeParms lo pide.
        if code in (1, 5):
            self._aplicar_predictor_si_toca()

    def _aplicar_predictor_si_toca(self):
        b = self.b
        c = self.c
        # PRED != 1/0?
        self.poner('FT_F1', 0)
        self.igual('FT_PRED', 1, 'FT_F2')
        self.igual('FT_PRED', 0, 'FT_F3')
        self.o('FT_F2', 'FT_F3', 'FT_F4')
        self.no('FT_F4', 'FT_F5')
        def aplica():
            # Validar bits=8, colors>0, columns>0, predictor 2 o 10..15
            self.igual('FT_BPC', 8, 'FT_F6')
            self.menor('C0', 'FT_COLORS', 'FT_F7')
            self.menor('C0', 'FT_COLUMNS', 'FT_F8')
            self.igual('FT_PRED', 2, 'FT_F9')
            self.mayor_const('FT_PRED', 9, 'FT_F10')
            self.o('FT_F9', 'FT_F10', 'FT_F11')
            self.mayor_const('FT_PRED', 15, 'FT_F12')
            self.no('FT_F12', 'FT_F13')
            self.y('FT_F11', 'FT_F13', 'FT_F14')
            self.y('FT_F6', 'FT_F7', 'FT_F15')
            self.y('FT_F15', 'FT_F8', 'FT_F16')
            self.y('FT_F16', 'FT_F14', 'FT_F17')
            def ejecuta():
                self._a_flat('FT_PRED', FILT_UC)
                self._a_flat('FT_COLORS', FILT_UD)
                self._a_flat('FT_COLUMNS', FILT_UE)
                self._emitir_filtro_bf(
                    'predictor', predictor=15, colors=1, columns=1, bits=8,
                    predictor_cell=FILT_UC, colors_cell=FILT_UD,
                    columns_cell=FILT_UE)
                self._volcar_salida_a_src()
            self.si('FT_F17', ejecuta)
            def invalido():
                self.poner('FT_ERR', 1)
            self.si_cero('FT_F17', invalido)
        self.si('FT_F5', aplica)

    def emitir_pipeline(self, off_nombre, dpos_nombre, len_nombre):
        """Decodifica un stream filtrado a FILT_SRC/FT_CLEN.

        Salidas: FT_SIN=1 si no hay /Filter; FT_OK=1 y bytes en FILT_SRC con
        longitud FT_CLEN si se decodificó; FT_ERR=1 (FT_OK=0) si el filtro
        no se soporta, la salida supera CAP_FILTRO o los datos son inválidos.
        """
        self._asegurar_celdas('PP_OFF', 'PP_POS', 'PP_LEN')
        self.subprograma(
            'pipeline', lambda: self._pipeline('PP_OFF', 'PP_POS', 'PP_LEN'),
            entra=((off_nombre, 'PP_OFF'), (dpos_nombre, 'PP_POS'),
                   (len_nombre, 'PP_LEN')))

    def _pipeline(self, off_nombre, dpos_nombre, len_nombre):
        b = self.b
        c = self.c
        self.poner('FT_ERR', 0)
        self.poner('FT_OK', 0)
        self.poner('FT_SIN', 0)
        self.poner('FT_CLEN', 0)
        self.poner('FT_LLENO', 0)
        self.resolver_valor_clave(off_nombre, b'/Filter', 'FT_T5',
                                  'FT_HAS')
        self.copiar('FT_T5', 'FT_FPOS')
        def sin():
            self.poner('FT_SIN', 1)
        self.si_cero('FT_HAS', sin)
        def con():
            self.menor('C8192', len_nombre, 'FT_T0')
            def cap_excedido():
                self.poner('FT_ERR', 1)
            self.si('FT_T0', cap_excedido)
            self.si_cero('FT_T0', lambda: self._pipeline_cuerpo(
                off_nombre, dpos_nombre, len_nombre))
        self.si('FT_HAS', con)

    def _pipeline_cuerpo(self, off_nombre, dpos_nombre, len_nombre):
        b = self.b
        c = self.c
        self._copiar_pdf_a_flat(dpos_nombre, len_nombre)
        self.preparar_decode_parms(off_nombre)
        self.saltar_ws('FT_FPOS')
        self.copiar('FT_FPOS', 'FT_POS')
        self.poner('FT_ARR', 0)
        self.poner('FT_ACT', 1)
        self.poner('FT_IDX', 0)
        self.menor('FT_POS', 'LEN', 'FT_F1')
        def inicia():
            self.leer_pdf('FT_POS', 'FT_C')
            self.igual('FT_C', 91, 'FT_F2')
            def arr():
                self.poner('FT_ARR', 1)
                b.add(c['FT_POS'], 1)
            self.si('FT_F2', arr)
        self.si('FT_F1', inicia)
        # bucle principal de filtros
        b.set(c['FT_Z1'], 1)
        def bucle():
            b.clear(c['FT_Z1'])
            def activo():
                self.si_cero('FT_ACT', lambda: None)
                self.poner('FT_F1', 0)
                self.es_cero('FT_ERR', 'FT_F3')
                self.y('FT_ACT', 'FT_F3', 'FT_Z2')
                def paso():
                    self._siguiente_filtro()
                    # Aplicar si llegó nombre válido (FT_T13=1)
                    def aplicar():
                        def each():
                            self.preparar_parms_etapa()
                            for codigo in (1, 2, 3, 4, 5):
                                self.igual('FT_CODE', codigo, 'FT_F10')
                                def rama(codigo=codigo):
                                    self._aplicar_etapa_filtro(codigo)
                                self.si('FT_F10', rama)
                            # filtro desconocido
                            self.poner('FT_F10', 0)
                            for codigo in (1, 2, 3, 4, 5):
                                self.igual('FT_CODE', codigo, 'FT_F11')
                                self.o('FT_F10', 'FT_F11', 'FT_F12')
                                self.copiar('FT_F12', 'FT_F10')
                            self.no('FT_F12', 'FT_F13')
                            self.si('FT_F13', lambda: self.poner('FT_ERR', 1))
                            # tope de etapas
                            b.add(c['FT_IDX'], 1)
                            self.menor('FT_IDX', 'C64S', 'FT_F14')
                            self.si_cero('FT_F14', lambda: self.poner('FT_ERR', 1))
                            # si no es array, fin tras un filtro
                            self.poner('FT_F10', 0)
                            self.es_cero('FT_ARR', 'FT_F11')
                            def fin_scalar():
                                b.clear(c['FT_ACT'])
                            self.si('FT_F11', fin_scalar)
                            # si hubo error, parar
                            self.es_cero('FT_ERR', 'FT_F11')
                            def para():
                                b.clear(c['FT_ACT'])
                            self.si_cero('FT_F11', para)
                        self.si('FT_T13', each)
                    self.si('FT_T13', aplicar)
                    # continuar si sigue activo y sin error
                    self.es_cero('FT_ERR', 'FT_F5')
                    self.y('FT_ACT', 'FT_F5', 'FT_Z2')
                    self.si('FT_Z2', lambda: b.set(c['FT_Z1'], 1))
                self.si('FT_Z2', paso)
            activo()
        b.while_(c['FT_Z1'], bucle)
        # Exito: PAR=0 y FT_OK=1 si no hubo error y no es array vacio
        self.es_cero('FT_ERR', 'FT_F1')
        def ok():
            self.poner('FT_OK', 1)
        self.si('FT_F1', ok)
        def mal():
            self.poner('FT_OK', 0)
        self.si_cero('FT_F1', mal)

    def _siguiente_filtro(self):
        """Lee el siguiente nombre de filtro o cierra el array; FT_T13=1 si
        hay código válido en FT_CODE."""
        b = self.b
        c = self.c
        self.poner('FT_T13', 0)
        self.saltar_ws('FT_POS')
        self.menor('FT_POS', 'LEN', 'FT_F1')
        def hay():
            self.leer_pdf('FT_POS', 'FT_C')
            # cierre de array
            self.igual('FT_C', 93, 'FT_F2')
            self.y('FT_ARR', 'FT_F2', 'FT_F3')
            def cierra():
                b.clear(c['FT_ACT'])
            self.si('FT_F3', cierra)
            # elemento si no es cierre
            self.no('FT_F3', 'FT_F4')
            def elemento():
                self.igual('FT_C', 47, 'FT_F5')
                def nombre():
                    self.leer_nombre_filtro('FT_POS', 'FT_CODE', 'FT_F6')
                    def okn():
                        self.poner('FT_T13', 1)
                    self.si('FT_F6', okn)
                    def error():
                        self.poner('FT_ERR', 1)
                        b.clear(c['FT_ACT'])
                    self.si_cero('FT_F6', error)
                self.si('FT_F5', nombre)
                def no_nombre():
                    self.menor('FT_C', 'C58', 'FT_F5')
                    self.mayor_const('FT_C', 47, 'FT_F6')
                    self.y('FT_F5', 'FT_F6', 'FT_F7')
                    def ref():
                        self.copiar('FT_POS', 'FT_T0')
                        self.parsear_ref('FT_T0', 'FT_REF', 'FT_F8')
                        def okr():
                            self.copiar('FT_T0', 'FT_POS')
                            self.resolver_objeto_off('FT_REF', 'FT_OBJ', 'FT_F9')
                            def hay_obj():
                                self._saltar_cabecera_obj(
                                    'FT_OBJ', 'FT_T1', 'FT_F10')
                                def okh():
                                    self.leer_nombre_filtro(
                                        'FT_T1', 'FT_CODE', 'FT_F11')
                                    def okn():
                                        self.poner('FT_T13', 1)
                                    self.si('FT_F11', okn)
                                    def err():
                                        self.poner('FT_ERR', 1)
                                        b.clear(c['FT_ACT'])
                                    self.si_cero('FT_F11', err)
                                self.si('FT_F10', okh)
                                def err2():
                                    self.poner('FT_ERR', 1)
                                    b.clear(c['FT_ACT'])
                                self.si_cero('FT_F10', err2)
                            self.si('FT_F9', hay_obj)
                            def err3():
                                self.poner('FT_ERR', 1)
                                b.clear(c['FT_ACT'])
                            self.si_cero('FT_F9', err3)
                        self.si('FT_F8', okr)
                        def err4():
                            self.poner('FT_ERR', 1)
                            b.clear(c['FT_ACT'])
                        self.si_cero('FT_F8', err4)
                    self.si('FT_F7', ref)
                    def otro():
                        self.poner('FT_ERR', 1)
                        b.clear(c['FT_ACT'])
                    self.si_cero('FT_F7', otro)
                self.si_cero('FT_F5', no_nombre)
            self.si('FT_F4', elemento)
        self.si('FT_F1', hay)
        def mal():
            self.poner('FT_ERR', 1)
            b.clear(c['FT_ACT'])
        self.si_cero('FT_F1', mal)

    def volcar_flat_a_contenido(self):
        """FILT_SRC[0..FT_CLEN) -> matriz de contenido desde CLEN."""
        b = self.b
        c = self.c
        self.poner('FT_CPOS', 0)
        b.set(c['FT_Z1'], 1)

        def bucle():
            b.clear(c['FT_Z1'])
            self.menor('FT_CPOS', 'FT_CLEN', 'FT_Z2')
            def dentro():
                self.menor('CLEN', 'CONT_CAP', 'FT_Z3')
                def escribe():
                    self._flat_leer(FILT_SRC, 'FT_CPOS', 'FT_CPU')
                    self.contenido_escribir('CLEN', 'FT_CPU')
                    b.add(c['CLEN'], 1)
                    b.add(c['FT_CPOS'], 1)
                    b.set(c['FT_Z1'], 1)
                self.si('FT_Z3', escribe)
            self.si('FT_Z2', dentro)

        b.while_(c['FT_Z1'], bucle)

    def volcar_flat_a_form(self, base=None):
        """FILT_SRC[0..FT_CLEN) -> base[FORM_DSTOFF + i]."""
        b = self.b
        c = self.c
        if base is None:
            base = FORM_CONTENT_BASE
        self.poner('FT_CPOS', 0)
        self.copiar('FORM_DSTOFF', 'FT_DPTMP')
        b.set(c['FT_Z1'], 1)

        def bucle():
            b.clear(c['FT_Z1'])
            self.menor('FT_CPOS', 'FT_CLEN', 'FT_Z2')
            def dentro():
                self._flat_leer(FILT_SRC, 'FT_CPOS', 'FT_CPU')
                self.dyn_escribir(base, 'FT_DPTMP', 'FT_CPU')
                b.add(c['FT_CPOS'], 1)
                b.add(c['FT_DPTMP'], 1)
                b.set(c['FT_Z1'], 1)
            self.si('FT_Z2', dentro)

        b.while_(c['FT_Z1'], bucle)
        self.copiar('FT_CLEN', 'FORM_LEN')
        self.poner('ST_OK', 1)

    def volcar_flat_a_buf(self, base_logico, out_len_nombre):
        """FILT_SRC[0..FT_CLEN) -> base_logico[0..), longitud en out_len."""
        b = self.b
        c = self.c
        self.poner('FT_CPOS', 0)
        self.poner('FT_DPTMP', 0)
        b.set(c['FT_Z1'], 1)

        def bucle():
            b.clear(c['FT_Z1'])
            self.menor('FT_CPOS', 'FT_CLEN', 'FT_Z2')
            def dentro():
                self._flat_leer(FILT_SRC, 'FT_CPOS', 'FT_CPU')
                self.dyn_escribir(base_logico, 'FT_DPTMP', 'FT_CPU')
                b.add(c['FT_CPOS'], 1)
                b.add(c['FT_DPTMP'], 1)
                b.set(c['FT_Z1'], 1)
            self.si('FT_Z2', dentro)

        b.while_(c['FT_Z1'], bucle)
        self.copiar('FT_CLEN', out_len_nombre)

    def es_flate_simple(self, off_nombre, out_flag):
        """out=1 si /Filter es un único nombre FlateDecode/Fl directo o un
        array de un solo elemento FlateDecode/Fl, y no aparece /DecodeParms.
        Acepta comentarios y espacios internos como el resto del lexer."""
        b = self.b
        c = self.c
        self.poner(out_flag, 0)
        self.scan_key(off_nombre, b'/Filter', b'stream', 'FT_T5', 'FT_Z8')
        def hay():
            self.saltar_ws('FT_T5')
            self.menor('FT_T5', 'LEN', 'FT_F2')
            def dentro():
                self.leer_pdf('FT_T5', 'FT_C')
                self.igual('FT_C', 91, 'FT_F1')     # '['
                b.clear(c['FT_F5'])
                b.copy(c['FT_F1'], c['FT_F5'], c['FT_T4'])
                def es_array():
                    b.add(c['FT_T5'], 1)
                    self.saltar_ws('FT_T5')
                    self.leer_pdf('FT_T5', 'FT_C')
                self.si('FT_F1', es_array)
                self.igual('FT_C', 47, 'FT_F3')
                def nombre():
                    # ok_nombre distinto de FT_F4 (scratch interno de
                    # leer_nombre_filtro: la comparacion con 'A' lo pisa).
                    self.leer_nombre_filtro('FT_T5', 'FT_CODE', 'FT_F9')
                    self.poner('FT_F6', 1)
                    def cierra():
                        self.saltar_ws('FT_T5')
                        self.menor('FT_T5', 'LEN', 'FT_F7')
                        def mira():
                            self.leer_pdf('FT_T5', 'FT_C')
                            self.igual('FT_C', 93, 'FT_F7')   # ']'
                            def si_cierra():
                                self.poner('FT_F6', 1)
                            def no_cierra():
                                self.poner('FT_F6', 0)
                            self.si('FT_F7', si_cierra)
                            self.si_cero('FT_F7', no_cierra)
                        self.si('FT_F7', mira)
                        def faltan():
                            self.poner('FT_F6', 0)
                        self.si_cero('FT_F7', faltan)
                    self.si('FT_F5', cierra)
                    def ok():
                        self.igual('FT_CODE', 1, 'FT_F7')
                        self.y('FT_F7', 'FT_F6', 'FT_F8')
                        def marca():
                            self.poner(out_flag, 1)
                        self.si('FT_F8', marca)
                    self.si('FT_F9', ok)
                self.si('FT_F3', nombre)
            self.si('FT_F2', dentro)
        self.si('FT_Z8', hay)
        self.scan_key(off_nombre, b'/DecodeParms', b'stream', 'FT_T5',
                      'FT_Z8')
        def con_dp():
            b.clear(c[out_flag])
        self.si('FT_Z8', con_dp)

    def conectar_cifrado_bf(self, runtime):
        """Conecta un CifradoRuntimeBF a este Parser (None lo desconecta).

        El hook descifra in-place los streams cifrados en la arena del PDF
        (contenido, Form XObject y ObjStm) antes de Flate/copia plana.  El
        runtime emite su propio código/tablas dentro del Parser; el llamador
        debe colocar su zona work y buffers en la región lineal libre y no
        usar BFRANG con PDFs cifrados.  Los xref streams no se tocan (el
        estándar no los cifra).  Las cadenas de diccionarios se descifran en
        el objeto que las contiene; para el texto visible basta el stream de
        contenido ya descifrado.
        """
        self.cifrado_bf = runtime
        return runtime

    def _hook_cifrado_stream_bf(self, tipo, num_nombre, dpos_nombre,
                                len_nombre, gen_nombre=None,
                                es_metadata=False):
        """Punto de conexión: si hay runtime conectado emite descifrado."""
        if self.cifrado_bf is None:
            return
        self.cifrado_bf.emitir_descifrar_stream_parser(
            self, tipo=tipo, num_nombre=num_nombre, dpos_nombre=dpos_nombre,
            len_nombre=len_nombre, gen_nombre=gen_nombre,
            es_metadata=es_metadata)

    def leer_pdf(self, idx_nombre, out_nombre):
        """out = byte del PDF en idx, ya decodificado (0..255; 256 si no hay)."""
        b = self.b
        c = self.c
        def ajustar():
            # cada byte se guarda más 1; donde no hay byte sale 256
            out, v, falta = c[out_nombre], c['DTMP'], c['IFC']
            b.clear(v)
            b.move(out, v)
            b.set(falta, 1)

            def hay():
                b.sub(v, 1)
                b.move(v, out)
                b.sub(falta, 1)
            b.while_(v, hay)
            b.if_(falta, lambda: b.add(out, 256))
        if self.rango is None:
            self.dyn_leer(PDF_BASE, idx_nombre, out_nombre)
            ajustar()
            return
        def con_rango():
            self._asegurar_ventana(idx_nombre)
            def en_slot0():
                self.dyn_leer(PDF_BASE, 'RG_REL', out_nombre)
            def en_slot1():
                self.dyn_leer(PDF_BASE + PDF_VENTANA, 'RG_REL', out_nombre)
            self.si_cero('RG_SLOT', en_slot0)
            self.si('RG_SLOT', en_slot1)
        def sin_rango():
            self.dyn_leer(PDF_BASE, idx_nombre, out_nombre)
        self._si_addr(self.rango, con_rango)
        self._si_cero_addr(self.rango, sin_rango)
        ajustar()

    def mul10_sumar(self, nombre, d_nombre):
        """nombre = nombre * 10 + d_nombre (desplazamientos y suma)."""
        b = self.b
        c = self.c
        tmp = c['N_TMP']
        t0 = c['T0']
        # tmp = nombre << 3 (x8)
        indice.desplazar_izq_pow2(
            b, anchor=c['AR_ANC'], shift=3, val=c[nombre], out=tmp,
            kcell=c['AR_T0'], t1=c['AR_T1'])
        # t0 = nombre << 1 (x2)
        indice.desplazar_izq_pow2(
            b, anchor=c['AR_ANC'], shift=1, val=c[nombre], out=t0,
            kcell=c['AR_T0'], t1=c['AR_T1'])
        b.move(t0, tmp)            # tmp = 10 * nombre; t0 = 0
        b.clear(c[nombre])
        b.move(tmp, c[nombre])     # nombre = 10 * nombre; tmp = 0
        self.sumar(d_nombre, nombre)

    def saltar_ws(self, pos_nombre):
        b = self.b
        c = self.c
        b.clear(c['W_F3'])
        b.set(c['W_F1'], 1)
        def paso():
            b.clear(c['W_F1'])
            self.menor(pos_nombre, 'LEN', 'W_POSOK')
            def dentro():
                self.leer_pdf(pos_nombre, 'W_C')
                # Guardar si veniamos en comentario: en_comentario y normal
                # modifican W_F3/W_F2 y antes se re-testeaba mal el flag.
                self.igual('W_F3', 1, 'W_F5')
                self.es_cero('W_F3', 'W_F2')
                def en_comentario():
                    b.add(c[pos_nombre], 1)
                    b.set(c['W_F1'], 1)
                    self.igual('W_C', 10, 'W_F4')
                    self.igual('W_C', 13, 'W_COND')
                    self.o('W_F4', 'W_COND', 'W_F2')
                    def fin():
                        b.clear(c['W_F3'])
                    self.si('W_F2', fin)
                def normal():
                    for valor in (32, 10, 13, 9, 12):
                        self.igual('W_C', valor, 'W_F4')
                        def avanza():
                            b.add(c[pos_nombre], 1)
                            b.set(c['W_F1'], 1)
                        self.si('W_F4', avanza)
                    self.igual('W_C', 37, 'W_F4')
                    def comentario():
                        b.set(c['W_F3'], 1)
                        b.add(c[pos_nombre], 1)
                        b.set(c['W_F1'], 1)
                    self.si('W_F4', comentario)
                self.si('W_F2', normal)
                self.si('W_F5', en_comentario)
            self.si('W_POSOK', dentro)
        b.while_(c['W_F1'], paso)

    def es_digito(self, c_nombre, salida):
        self.menor(c_nombre, 'C48', 'F1')
        self.no('F1', 'F2')
        self.menor(c_nombre, 'C58', 'F3')
        self.y('F2', 'F3', salida)

    def acumular_digito(self, out_nombre, pos_nombre):
        b = self.b
        c = self.c
        b.clear(c['N_D'])
        b.copy(c['N_C'], c['N_D'], c['T0'])
        b.sub(c['N_D'], 48)
        # Tope de dígitos: con 10 o más el número se satura a SATNUM para que
        # /Length, /Index u offsets enormes no desborden la celda uint64.
        self.menor('N_DIG', 'C10', 'N_SAT')
        def normal():
            self.mul10_sumar(out_nombre, 'N_D')
            b.add(c['N_DIG'], 1)
        def satura():
            b.clear(c[out_nombre])
            b.copy(c['SATNUM'], c[out_nombre], c['T0'])
            b.set(c['N_DIG'], 10)
        self.si('N_SAT', normal)
        self.si_cero('N_SAT', satura)
        b.add(c[pos_nombre], 1)
        b.set(c['N_FLAG'], 1)

    def leer_entero(self, pos_nombre, out_nombre, ok_nombre, decimales=False):
        b = self.b
        c = self.c
        self.poner(out_nombre, 0)
        self.poner('N_DIG', 0)
        self.poner('N_PHASE', 0)
        b.set(c['N_FLAG'], 1)
        def paso():
            b.clear(c['N_FLAG'])
            # No leer más allá del final del PDF (EOF seguro).
            self.menor(pos_nombre, 'LEN', 'N_POSOK')
            def dentro():
                self.leer_pdf(pos_nombre, 'N_C')
                self.copiar('N_PHASE', 'N_OLD')
                self.igual('N_OLD', 0, 'F1')
                def fase0():
                    for valor in (32, 10, 13, 9, 12, 43):
                        self.igual('N_C', valor, 'F2')
                        def avanza():
                            b.add(c[pos_nombre], 1)
                            b.set(c['N_FLAG'], 1)
                        self.si('F2', avanza)
                    self.igual('N_C', 37, 'F3')
                    def comentario():
                        b.set(c['N_PHASE'], 3)
                        b.add(c[pos_nombre], 1)
                        b.set(c['N_FLAG'], 1)
                    self.si('F3', comentario)
                    self.es_digito('N_C', 'F4')
                    def digito():
                        self.poner('N_PHASE', 1)
                        self.acumular_digito(out_nombre, pos_nombre)
                    self.si('F4', digito)
                self.si('F1', fase0)
                self.igual('N_OLD', 1, 'F1')
                def fase1():
                    self.es_digito('N_C', 'F4')
                    def digito():
                        self.acumular_digito(out_nombre, pos_nombre)
                    self.si('F4', digito)
                    if decimales:
                        self.igual('N_C', 46, 'F5')
                        def punto():
                            self.poner('N_PHASE', 2)
                            b.add(c[pos_nombre], 1)
                            b.set(c['N_FLAG'], 1)
                        self.si('F5', punto)
                self.si('F1', fase1)
                self.igual('N_OLD', 2, 'F1')
                def fase2():
                    self.es_digito('N_C', 'F4')
                    def digito():
                        b.add(c[pos_nombre], 1)
                        b.set(c['N_FLAG'], 1)
                    self.si('F4', digito)
                self.si('F1', fase2)
                self.igual('N_OLD', 3, 'F1')
                def fase3():
                    b.add(c[pos_nombre], 1)
                    b.set(c['N_FLAG'], 1)
                    self.igual('N_C', 10, 'F5')
                    self.igual('N_C', 13, 'F6')
                    self.o('F5', 'F6', 'F7')
                    def fin():
                        self.poner('N_PHASE', 0)
                    self.si('F7', fin)
                self.si('F1', fase3)
            self.si('N_POSOK', dentro)
        b.while_(c['N_FLAG'], paso)
        self.es_cero('N_DIG', ok_nombre)
        self.no(ok_nombre, 'F1')
        self.copiar('F1', ok_nombre)

    def leer_decimal4(self, pos_nombre, out_nombre, ok_nombre):
        """Número sin signo en diezmilésimas: `12.5`, `.5` o `12.`.

        Se queda con cuatro decimales y salta los demás; ok=1 si hubo algún
        dígito.
        """
        b = self.b
        c = self.c
        for nombre in (out_nombre, 'N_DIG', 'DC_FAS', 'DC_F', 'DC_HAY'):
            self.poner(nombre, 0)
        b.set(c['N_FLAG'], 1)

        def paso():
            b.clear(c['N_FLAG'])
            self.menor(pos_nombre, 'LEN', 'N_POSOK')

            def dentro():
                self.leer_pdf(pos_nombre, 'N_C')
                self.igual('N_C', 46, 'F5')
                self.es_cero('DC_FAS', 'F6')
                self.y('F5', 'F6', 'F7')

                def avanza():
                    b.add(c[pos_nombre], 1)
                    b.set(c['N_FLAG'], 1)

                def punto():
                    self.poner('DC_FAS', 1)
                    avanza()

                def digito():
                    self.poner('DC_HAY', 1)
                    self.copiar('N_C', 'N_D')
                    b.sub(c['N_D'], 48)
                    for fase, cuenta, tope in ((0, 'N_DIG', 'C10'),
                                               (1, 'DC_F', 'C4')):
                        self.igual('DC_FAS', fase, 'F5')
                        self.menor(cuenta, tope, 'F6')
                        self.y('F5', 'F6', 'F7')

                        def acumula(cuenta=cuenta):
                            self.mul10_sumar(out_nombre, 'N_D')
                            b.add(c[cuenta], 1)
                        self.si('F7', acumula)
                    avanza()

                self.es_digito('N_C', 'F4')
                self.si('F7', punto)
                self.si('F4', digito)
            self.si('N_POSOK', dentro)
        b.while_(c['N_FLAG'], paso)
        self.poner('N_D', 0)
        for _ in range(4):
            self.menor('DC_F', 'C4', 'F1')

            def cero():
                self.mul10_sumar(out_nombre, 'N_D')
                b.add(c['DC_F'], 1)
            self.si('F1', cero)
        self.copiar('DC_HAY', ok_nombre)

    def parsear_ref(self, pos_nombre, num_nombre, ok_nombre):
        """Lee `N G R` en `pos`, que avanza; ok=1 si lo era"""
        self._asegurar_celdas('PR_POS', 'PR_NUM', 'PR_OK')
        self.subprograma(
            'parsear_ref',
            lambda: self._parsear_ref('PR_POS', 'PR_NUM', 'PR_OK'),
            entra=((pos_nombre, 'PR_POS'),),
            sale=(('PR_POS', pos_nombre), ('PR_NUM', num_nombre),
                  ('PR_OK', ok_nombre)))

    def _parsear_ref(self, pos_nombre, num_nombre, ok_nombre):
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.leer_entero(pos_nombre, num_nombre, 'R_OK1')
        def primero_ok():
            self.leer_entero(pos_nombre, 'R_GEN', 'R_OK2')
            def segundo_ok():
                self.saltar_ws(pos_nombre)
                self.menor(pos_nombre, 'LEN', 'R_POSOK')
                def mira():
                    self.leer_pdf(pos_nombre, 'R_C')
                    self.igual('R_C', 82, 'R_F1')
                    def acepta():
                        b.add(c[pos_nombre], 1)
                        self.poner(ok_nombre, 1)
                    self.si('R_F1', acepta)
                self.si('R_POSOK', mira)
            self.si('R_OK2', segundo_ok)
        self.si('R_OK1', primero_ok)

    def _alguno(self, car, letras, *celdas):
        """SK_F3 = si `car` es una de las letras o alguna celda no vale 0.  Casi
        ningún octeto de un diccionario lo cumple, y con él no hay nada que hacer."""
        b, c = self.b, self.c
        b.clear(c['SK_F3'])
        for n in celdas:
            b.copy(c[n], c['SK_F3'], c['T4'])
        for x in sorted(letras):
            self.igual(car, x, 'SK_F4')
            self.si('SK_F4', lambda: b.add(c['SK_F3'], 1))

    def scan_key(self, start_nombre, clave, parada, out_nombre, found_nombre):
        b = self.b
        c = self.c
        for nombre in ('S_STATE', 'S_STOP', 'S_FOUND', 'S_OUT',
                       'S_CONT', 'S_C', 'S_POS'):
            b.clear(c[nombre])
        self.copiar(start_nombre, 'S_POS')
        b.set(c['S_CONT'], 1)
        b.clear(c[found_nombre])
        b.clear(c[out_nombre])
        def cuerpo():
            self.menor('S_POS', 'LEN', 'S_POSOK')
            def dentro():
                self.leer_pdf('S_POS', 'S_C')
                b.add(c['S_POS'], 1)
                self._alguno('S_C', {clave[0], parada[0]}, 'S_STATE', 'S_STOP')
                self.si('SK_F3', atento)

            def atento():
                self.copiar('S_STATE', 'S_OLD')
                for s in range(len(clave)):
                    self.igual('S_OLD', s, 'S_F1')
                    def rama(s=s):
                        self.igual('S_C', clave[s], 'S_F2')
                        self.no('S_F2', 'S_F3')
                        def acierta():
                            self.poner('S_STATE', s + 1)
                        self.si('S_F2', acierta)
                        def falla():
                            b.clear(c['S_STATE'])
                            self.igual('S_C', clave[0], 'S_F4')
                            def reinicia():
                                b.set(c['S_STATE'], 1)
                            self.si('S_F4', reinicia)
                        self.si('S_F3', falla)
                    self.si('S_F1', rama)
                self.igual('S_STATE', len(clave), 'S_F1')
                def encontrada():
                    # Comprobar que la clave termina en delimitador (o EOF)
                    # para no confundir /I con /Index, /S con /Subtype, etc.
                    self.poner('SK_F1', 0)
                    self.poner('SK_F2', 0)
                    self.menor('S_POS', 'LEN', 'SK_F3')
                    def con_car():
                        self.leer_pdf('S_POS', 'SK_C')
                        self.menor('SK_C', 'C33', 'SK_F4')
                        def marca():
                            self.poner('SK_F2', 1)
                        self.si('SK_F4', marca)
                        for delim in (47, 91, 93, 60, 62, 40, 41, 37):
                            self.igual('SK_C', delim, 'SK_F4')
                            def marca_d():
                                self.poner('SK_F2', 1)
                            self.si('SK_F4', marca_d)
                    self.si('SK_F3', con_car)
                    self.es_cero('SK_F3', 'SK_F4')
                    def en_eof():
                        self.poner('SK_F2', 1)
                    self.si('SK_F4', en_eof)
                    def acepta():
                        b.set(c['S_FOUND'], 1)
                        self.copiar('S_POS', 'S_OUT')
                        b.clear(c['S_CONT'])
                    self.si('SK_F2', acepta)
                    def rechaza():
                        b.clear(c['S_STATE'])
                    self.es_cero('SK_F2', 'SK_F4')
                    self.si('SK_F4', rechaza)
                self.si('S_F1', encontrada)
                self.copiar('S_STOP', 'S_OLD2')
                for s in range(len(parada)):
                    self.igual('S_OLD2', s, 'S_F1')
                    def rama2(s=s):
                        self.igual('S_C', parada[s], 'S_F2')
                        self.no('S_F2', 'S_F3')
                        def acierta():
                            self.poner('S_STOP', s + 1)
                        self.si('S_F2', acierta)
                        def falla():
                            b.clear(c['S_STOP'])
                            self.igual('S_C', parada[0], 'S_F4')
                            def reinicia():
                                b.set(c['S_STOP'], 1)
                            self.si('S_F4', reinicia)
                        self.si('S_F3', falla)
                    self.si('S_F1', rama2)
                self.igual('S_STOP', len(parada), 'S_F1')
                def parada_ok():
                    b.clear(c['S_CONT'])
                self.si('S_F1', parada_ok)
            self.si('S_POSOK', dentro)
            self.si_cero('S_POSOK', lambda: b.clear(c['S_CONT']))
        b.while_(c['S_CONT'], cuerpo)
        self.copiar('S_FOUND', found_nombre)
        self.copiar('S_OUT', out_nombre)

    def scan_key_dict(self, start_nombre, clave, out_nombre, found_nombre):
        """Como `scan_key`, pero solo entre las claves del propio diccionario.

        `start_nombre` apunta al `<<` (o a lo que lo precede).  Se saltan los
        diccionarios anidados y las cadenas, y se para en el `>>` que cierra:
        un /Domain de una /Function escrita dentro no es el del sombreado.
        """
        b = self.b
        c = self.c
        # S_STOP: profundidad; S_OLD: carácter anterior; S_OLD2: paréntesis
        for nombre in ('S_STATE', 'S_STOP', 'S_OUT', 'S_OLD', 'S_OLD2',
                       'S_C', 'S_POS'):
            b.clear(c[nombre])
        b.clear(c[found_nombre])
        self.copiar(start_nombre, 'S_POS')
        b.set(c['S_CONT'], 1)

        def fin():
            b.clear(c['S_CONT'])

        def letra():
            # ¿acaba aquí la clave?  Solo si sigue un delimitador
            def completa():
                self.menor('S_C', 'C33', 'SK_F2')
                for delim in b'/[]<>()%':
                    self.igual('S_C', delim, 'SK_F4')
                    self.si('SK_F4', lambda: self.poner('SK_F2', 1))
                def acepta():
                    b.set(c[found_nombre], 1)
                    self.copiar('S_POS', 'S_OUT')
                    fin()
                self.si('SK_F2', acepta)
                b.clear(c['S_STATE'])
            self.igual('S_STATE', len(clave), 'S_F1')
            self.si('S_F1', completa)
            # avanza si es el siguiente carácter; si no, 1 si es la barra
            b.clear(c['SK_F3'])
            for i, ch in enumerate(clave):
                self.igual('S_STATE', i, 'S_F1')
                self.si('S_F1', lambda ch=ch: self.igual('S_C', ch, 'SK_F3'))
            b.add(c['S_STATE'], 1)
            def corta():
                self.igual('S_C', clave[0], 'S_STATE')
            self.si_cero('SK_F3', corta)

        def pareja(ch, cuerpo):
            """cuerpo() si S_OLD y S_C son los dos `ch`"""
            self.igual('S_C', ch, 'S_F2')
            self.igual('S_OLD', ch, 'S_F3')
            self.y('S_F2', 'S_F3', 'S_F4')
            self.si('S_F4', lambda: (cuerpo(), b.clear(c['S_C'])))

        def abre():
            b.add(c['S_STOP'], 1)

        def cierra():
            self.menor('S_STOP', 'C2', 'S_F1')
            self.si('S_F1', fin)
            self.si_cero('S_F1', lambda: b.sub(c['S_STOP'], 1))

        def cuerpo():
            self.menor('S_POS', 'LEN', 'S_POSOK')
            def dentro():
                self.leer_pdf('S_POS', 'S_C')
                self.igual('S_OLD', 92, 'S_F1')
                self._alguno('S_C', b'()<>' + clave[:1], 'S_STATE', 'S_F1')
                self.si('SK_F3', atento)
                self.copiar('S_C', 'S_OLD')
                b.add(c['S_POS'], 1)

            def atento():
                # lo que sigue a una barra invertida no cuenta
                self.si('S_F1', lambda: b.clear(c['S_C']))
                self.igual('S_C', 40, 'S_F2')
                self.si('S_F2', lambda: b.add(c['S_OLD2'], 1))
                def fuera():
                    self.igual('S_STOP', 1, 'S_F1')
                    self.si('S_F1', letra)
                    pareja(60, abre)
                    pareja(62, cierra)
                self.si_cero('S_OLD2', fuera)
                self.igual('S_C', 41, 'S_F2')
                def cierra_cadena():
                    self.es_cero('S_OLD2', 'S_F3')
                    self.si_cero('S_F3', lambda: b.sub(c['S_OLD2'], 1))
                self.si('S_F2', cierra_cadena)
            self.si('S_POSOK', dentro)
            self.si_cero('S_POSOK', fin)
        b.while_(c['S_CONT'], cuerpo)
        self.copiar('S_OUT', out_nombre)

    def consumir_palabra(self, pos_nombre, palabra, ok_nombre):
        b = self.b
        c = self.c
        self.poner(ok_nombre, 1)
        for ch in palabra:
            self.menor(pos_nombre, 'LEN', 'P_LIM')
            def mira(ch=ch):
                self.leer_pdf(pos_nombre, 'P_C')
                self.igual('P_C', ch, 'P_F')
                self.si_cero('P_F', lambda: self.poner(ok_nombre, 0))
                def avanza():
                    b.add(c[pos_nombre], 1)
                self.si('P_F', avanza)
            self.si('P_LIM', mira)
            self.si_cero('P_LIM', lambda: self.poner(ok_nombre, 0))

    def emitir_inicio(self):
        b = self.b
        # Sesión persistente: la xref ya parseada (descriptores SEC_*, XST_*,
        # ROOT/ROOTS/VALIDO, NXS/NCLS), las cachés de xref stream/ObjStm y la
        # ventana de rangos sobreviven entre páginas. En la primera página la
        # cinta arranca a cero y los fija el propio parser.
        persistentes = {'ROOT', 'ROOTS', 'VALIDO', 'NXS', 'NCLS', 'RECON',
                        'CIFRADO', 'DESCIF', 'EN_BODEGA', 'PC_NEXT', 'LEN', 'LENR',
                        # Cabecera de la cache del ObjStm decodificado en
                        # OSBUF_BASE (OS_CACHED/OS_CNUM se limpian abajo).
                        'OS_CN', 'OS_CFIRST', 'OS_CLEN'}
        persistentes.update(n for n in self.c if n.startswith(
            ('RG_', 'RG2_', 'RG3_')))
        for nombre in self.c:
            if nombre in persistentes:
                continue
            b.clear(self.c[nombre])
        b.clear(0)
        b.clear(1)
        self.poner('C10', 10)
        self.poner('C9', 9)
        self.poner('C15', 15)
        self.poner('C32', 32)
        self.poner('C33', 33)
        self.poner('C47', 47)
        self.poner('C60', 60)
        self.poner('C62', 62)
        self.poner('C91', 91)
        self.poner('C93', 93)
        self.poner('C1000', 1000)
        self.poner('RT_C251', 251)
        self.poner('SATNUM', 9_999_999)
        self.poner('PDF_CAP', PDF_MAX)
        self.poner('C64S', tarjetas.LIMITE_STREAMS_CONTENIDO)
        self.poner('C8192', tarjetas.LIMITE_XREF_ENTRADAS)
        self.poner('C1024', tarjetas.LIMITE_ARBOL_KIDS)
        self.poner('FORM_CAP', FORM_AP_MAX)
        self.poner('CONT_CAP', CONTENT_MAX)
        self.poner('CS_CAP', CONT_STREAM_MAX)
        self.poner('CS_PAGE', 0)
        self.poner('CS_MODE', 0)
        self.poner('CS_DONE', 0)
        self.poner('CS_POS', 0)
        self.poner('CS_IREM', 0)
        self.poner('CS_WPOS', 0)
        self.poner('CS_WREM', 0)
        self.poner('CS_REQ', 0)
        self.poner('CS_ROFF', 0)
        self.poner('CS_GLEN', 0)
        self.poner('CS_GPOS', 0)
        self.poner('CS_CHUNK_N', 0)
        self.poner('CS_FL_INIT', 0)
        self.poner('CS_FL_PAUSA', 0)
        self.poner('CS_IMAX', 0)
        self.poner('CS_OMAX', 0)
        self.poner('CS_OTOT', 0)
        self.poner('CS_BYTE', 0)
        self.poner('SEP_SP', 32)
        self.poner('C48', 48)
        self.poner('C58', 58)
        self.poner('C64', 64)
        self.poner('C96', 96)
        self.poner('C100', 100)
        self.poner('C123', 123)
        self.poner('C128', 128)
        self.poner('C255', 255)
        self.poner('C0', 0)
        self.poner('C1', 1)
        for _i, _v in enumerate((1_000_000_000, 100_000_000, 10_000_000,
                                 1_000_000, 100_000, 10_000, 1_000, 100,
                                 10, 1)):
            self.poner('RG_P%d' % _i, _v)
        self.poner('C2', 2)
        self.poner('C3', 3)
        self.poner('C4', 4)
        self.poner('C5', 5)
        self.poner('C6', 6)
        self.poner('C7', 7)
        self.poner('C8', 8)
        self.poner('C16', 16)
        self.poner('C20', 20)
        self.poner('C256', 256)
        self.poner('C4096', OBJ_HDR_MAX)
        self.poner('C_OSMAX', OSBUF_MAX)
        self.poner('C_RSMAX', RSTM_MAX)
        self.poner('C_OTMAX', OT_MAX)
        self.poner('C_NUEVO', OT_NUEVO)
        self.poner('C_XCNT', 8_000_000)     # entradas por sección
        self.poner('C102400', CONTENT_MAX)
        self.poner('C_VENT', PDF_VENTANA)
        self.poner('C_POCO', PDF_VENTANILLA)
        self.poner('C_AUXMAX', AUX_MAX)
        self.poner('C_AUXOS', AUX_MAX - _enlinea.DIC)
        self.poner('CXMAX1', 1000000)
        self.poner('C_SESGO', SESGO_CAJA)
        self.poner('OK', 0)
        self.poner('BLANCA', 0)
        self.poner('CLEN', 0)
        # VALIDO es persistente entre páginas de una sesión: solo lo fija a 0
        # cargar_y_xref (primera página o modo clásico).
        self.poner('NPAGES', 0)
        self.poner('CONSULTA', 0)
        self.poner('OS_CACHED', 0)
        self.poner('OS_CNUM', 0)
        self._caja_por_defecto()

    def medir_pdf(self):
        b = self.b
        c = self.c
        b.clear(c['POS'])
        b.set(c['FLAG'], 1)
        def paso():
            b.clear(c['FLAG'])
            # Nunca medir más allá de PDF_MAX (protege la zona xref/arena
            # aunque se entre en el BF sin el truncado de host.c).
            self.menor('POS', 'PDF_CAP', 'N_POSOK')
            def dentro():
                # Leer el byte crudo (guardado como byte+1 y 0 = EOF): si se
                # usara leer_pdf se restaría 1 al terminador 0 y nunca se
                # detectaría el fin del PDF en cabeceras sin longitud.
                self.dyn_leer(PDF_BASE, 'POS', 'T0')
                self.es_cero('T0', 'Z')
                self.no('Z', 'Z2')
                def sigue():
                    b.add(c['POS'], 1)
                    b.set(c['FLAG'], 1)
                self.si('Z2', sigue)
            self.si('N_POSOK', dentro)
        b.while_(c['FLAG'], paso)
        self.copiar('POS', 'LEN')
        b.clear(c['POS'])

    def _escanear_startxref(self):
        b = self.b
        c = self.c
        patron = b'startxref'
        def paso():
            self.leer_pdf('POS', 'T0')
            self.copiar('T0', 'C')
            b.add(c['POS'], 1)
            b.sub(c['REM'], 1)
            self.copiar('MS', 'B_OLD')
            for s in range(len(patron)):
                self.igual('B_OLD', s, 'F1')
                def rama(s=s):
                    self.igual('C', patron[s], 'F2')
                    self.no('F2', 'F3')
                    def ok():
                        self.poner('MS', s + 1)
                    self.si('F2', ok)
                    def mal():
                        b.clear(c['MS'])
                        self.igual('C', patron[0], 'F4')
                        def reinicia():
                            b.set(c['MS'], 1)
                        self.si('F4', reinicia)
                    self.si('F3', mal)
                self.si('F1', rama)
            self.igual('MS', len(patron), 'F1')
            def completo():
                self.copiar('POS', 'AFTER')
                b.clear(c['MS'])
            self.si('F1', completo)
        b.while_(c['REM'], paso)

    def buscar_startxref(self):
        b = self.b
        c = self.c
        self.poner('MS', 0)
        self.poner('AFTER', 0)
        self.copiar('LEN', 'POS')
        self.menor('LEN', 'C256', 'F1')
        def pequeno():
            b.clear(c['POS'])
        self.si('F1', pequeno)
        self.no('F1', 'F2')
        def grande():
            self.sub_celda_nombres('POS', 'C256')
        self.si('F2', grande)
        self.copiar('LEN', 'REM')
        self.sub_celda_nombres('REM', 'POS')
        self._escanear_startxref()
        self.es_cero('AFTER', 'F1')
        def completo():
            self.poner('POS', 0)
            b.clear(c['REM'])
            self.copiar('LEN', 'REM')
            self.poner('MS', 0)
            self.poner('AFTER', 0)
            self._escanear_startxref()
        self.si('F1', completo)

    def ciclo_empieza(self, pre):
        for nombre, v in (('_MARCA', 0), ('_FALTA', 1), ('_VUELTA', 1)):
            self.poner(pre + nombre, v)

    def ciclo_paso(self, pre, nombre, salida):
        """salida = 1 si la cadena vuelve a un valor ya visto (Brent).

        Se guarda el valor de los pasos 1, 3, 7, 15...: una cadena sin ciclo
        nunca da 1 y una con ciclo acaba dándolo, sea cual sea su largo.
        """
        marca, falta, vuelta = (pre + x for x in
                                ('_MARCA', '_FALTA', '_VUELTA'))
        self.igual_celdas(nombre, marca, salida)
        self.b.sub(self.c[falta], 1)

        def guarda():
            self.copiar(nombre, marca)
            self.sumar(vuelta, falta)
            self.sumar(vuelta, falta)
            self.copiar(falta, vuelta)
        self.si_cero(falta, guarda)

    def igual_celdas(self, a, bb, salida):
        """salida = 1 si a == bb, si no 0."""
        b = self.b
        c = self.c
        if indice.igual(b, c[a], c[bb], c[salida], c['T0'], c['T6'], c['T7']):
            return
        self.copiar(a, 'T0')
        self.restar('T0', bb)
        self.es_cero('T0', salida)
        b.clear(c['T0'])

    def mayor_const(self, nombre, k, salida):
        """salida = 1 si nombre > k, si no 0."""
        if k == 0:
            b = self.b
            c = self.c
            b.clear(c['T1'])
            b.clear(c['T6'])
            b.is_nonzero(c[nombre], c[salida], c['T1'], c['T6'])
        else:
            self.menor('C%d' % k, nombre, salida)

    def suma_a_celda(self, src_name, dst_name):
        """dst += src (nombres)."""
        b = self.b
        c = self.c
        b.clear(c['T7'])
        b.copy(c[src_name], c[dst_name], c['T7'])

    def copia_abs(self, src, dst):
        """dst = src (direcciones)."""
        b = self.b
        b.clear(dst)
        b.copy(src, dst, self.c['T4'])

    def guardar_sec(self):
        """Guarda un descriptor de subsección xref clásica."""
        self.menor('NCLS', 'C4096', 'F1')

        def cabe():
            for base, nombre in ((SEC_EPOS, 'POS'), (SEC_START, 'X_START'),
                                 (SEC_CNT, 'X_COUNT')):
                self.dyn_escribir(base, 'NCLS', nombre)
            self.b.add(self.c['NCLS'], 1)
        self.si('F1', cabe)

    def parsear_una_seccion(self):
        """Parsea una sección xref clásica o un objeto xref stream."""
        b = self.b
        c = self.c
        self.copiar('XOFF', 'POS')
        self.poner('CHAIN', 0)
        self.poner('PREVX', 0)
        self.poner('XREFSTM', 0)
        self.poner('X_SECS', 0)
        self.saltar_ws('POS')
        self.leer_pdf('POS', 'X_C')
        self.igual('X_C', 120, 'X_F1')

        def clasica():
            self.consumir_palabra('POS', b'xref', 'X_OK1')
            b.set(c['X_CONT'], 1)

            def bucle():
                b.clear(c['X_CONT'])
                self.saltar_ws('POS')
                self.leer_pdf('POS', 'X_C')
                self.igual('X_C', 116, 'X_F1')

                def trailer():
                    self.consumir_palabra('POS', b'trailer', 'X_OK2')
                    self.parsear_trailer()

                self.si('X_F1', trailer)
                self.no('X_F1', 'X_F2')

                def seccion():
                    # Tope de secciones y entradas: una xref clásica con
                    # /Count enorme o malformada no cuelga.
                    self.menor('X_SECS', 'C4096', 'X_LIM')

                    def sec_ok():
                        b.add(c['X_SECS'], 1)
                        self.leer_entero('POS', 'X_START', 'X_OK1')
                        self.leer_entero('POS', 'X_COUNT', 'X_OK2')
                        self.menor('X_COUNT', 'C_XCNT', 'F1')
                        b.clear(c['X_F1'])
                        self.y('X_OK1', 'X_OK2', 'X_F1')
                        self.y('X_F1', 'F1', 'X_F1')
                        self.menor('POS', 'LEN', 'F2')
                        self.y('X_F1', 'F2', 'X_F1')

                        def guarda_desc():
                            self.saltar_ws('POS')
                            # La entrada `65535 f` es la del objeto 0: una
                            # tabla que la numera como 1 va corrida uno.
                            self.igual('X_START', 1, 'F2')
                            for d, v in ((11, 54), (15, 53), (17, 102)):
                                self.copiar('POS', 'X_J')
                                b.add(c['X_J'], d)
                                self.leer_pdf('X_J', 'X_C')
                                self.igual('X_C', v, 'F1')
                                self.y('F1', 'F2', 'F2')
                            self.si('F2', lambda: b.clear(c['X_START']))
                            self.guardar_sec()
                            for _ in range(20):
                                self.sumar('X_COUNT', 'POS')
                            # Si la última entrada no acaba en n o f, la
                            # tabla no mide lo que dice.
                            self.copiar('POS', 'X_J')
                            b.sub(c['X_J'], 3)
                            self.leer_pdf('X_J', 'X_C')
                            self.igual('X_C', 110, 'F1')
                            self.igual('X_C', 102, 'F2')
                            self.o('F1', 'F2', 'F1')
                            self.es_cero('X_COUNT', 'F2')
                            self.o('F1', 'F2', 'F1')
                            self.si_cero('F1', lambda: b.set(c['XMAL'], 1))
                            b.set(c['X_CONT'], 1)
                        self.si('X_F1', guarda_desc)
                        self.si_cero('X_F1', lambda: b.set(c['XMAL'], 1))
                    self.si('X_LIM', sec_ok)

                self.si('X_F2', seccion)

            def arranca():
                b.set(c['X_CONT'], 1)
            self.si('X_OK1', arranca)
            b.while_(c['X_CONT'], bucle)

        self.si('X_F1', clasica)
        self.no('X_F1', 'X_F2')

        def xref_stream():
            self.cargar_xref_stream('XOFF')
            self.copiar('XOFF', 'POS')
            self.parsear_trailer()

        self.si('X_F2', xref_stream)
        self.es_cero('XREFSTM', 'F1')
        self.no('F1', 'F2')

        def pendiente():
            self.cargar_xref_stream('XREFSTM')
        self.si('F2', pendiente)

    def parsear_trailer(self):
        b = self.b
        c = self.c
        for clave, pos in ((b'/Root', 'TR_ROOTPOS'), (b'/Prev', 'TR_PREVPOS'),
                           (b'/XRefStm', 'TR_XSPOS'),
                           (b'/Encrypt', 'ENC_POS')):
            self.scan_key_dict('POS', clave, pos, 'TR_F1')
            self.si_cero('TR_F1', lambda: b.clear(c[pos]))
        self.si('ENC_POS', lambda: self.poner('CIFRADO', 1))
        self.es_cero('TR_ROOTPOS', 'F1')
        self.no('F1', 'F2')
        def hayroot():
            self.copiar('TR_ROOTPOS', 'POS')
            # basta el número: se admite una referencia rota
            self.leer_entero('POS', 'TMPOS_R', 'R_OK1')
            self.es_cero('ROOTS', 'F3')
            self.y('R_OK1', 'F3', 'F4')
            def fija():
                self.copiar('TMPOS_R', 'ROOT')
                self.poner('ROOTS', 1)
            self.si('F4', fija)
        self.si('F2', hayroot)
        self.es_cero('TR_PREVPOS', 'F1')
        self.no('F1', 'F2')
        self.poner('CHAIN', 0)
        def hayprev():
            self.copiar('TR_PREVPOS', 'TMPOS_P')
            self.leer_entero('TMPOS_P', 'PREVX', 'R_OK2')
            def fija():
                self.poner('CHAIN', 1)
            self.si('R_OK2', fija)
        self.si('F2', hayprev)
        self.poner('XREFSTM', 0)
        self.es_cero('TR_XSPOS', 'F1')
        self.no('F1', 'F2')
        def hayxst():
            self.copiar('TR_XSPOS', 'TMPOS_P')
            self.leer_entero('TMPOS_P', 'XREFSTM', 'R_OK2')
        self.si('F2', hayxst)

    def buscar_clasica(self, num_nombre):
        """Busca un objeto en las subsecciones xref clásicas (lazy).

        La primera sección que lo contiene es la más nueva.  Si la entrada
        está en uso deja BO_T=1 y BO_V=desplazamiento; si no, no los toca.
        Con la página ya localizada lo encontrado pasa a la tabla de objetos,
        y si hubo que traer una ventana, también las entradas que siguen.
        LK_TOPE es el primer objeto posterior que ya cubre otra sección más
        nueva: desde ahí esta no manda.
        """
        b = self.b
        c = self.c
        self.poner('LK_I', 0)
        self.copiar('C_OTMAX', 'LK_TOPE')
        self.poner('RG_NUEVA', 0)
        self.menor('LK_I', 'NCLS', 'LK_F')

        def seccion():
            b.clear(c['LK_F'])
            self.dyn_leer(SEC_START, 'LK_I', 'LK_START')
            self.dyn_leer(SEC_CNT, 'LK_I', 'LK_CNT')
            self.menor(num_nombre, 'LK_START', 'F1')
            self.copiar('LK_START', 'LK_D')
            self.sumar('LK_CNT', 'LK_D')
            self.menor(num_nombre, 'LK_D', 'F3')
            self.no('F1', 'F2')
            self.y('F2', 'F3', 'LK_FOUND')

            def posterior():
                self.menor('LK_START', 'LK_TOPE', 'F2')
                self.si('F2', lambda: self.copiar('LK_START', 'LK_TOPE'))
            self.si('F1', posterior)

            def hay():
                self.copiar('LK_START', 'LK_LIM')
                self.sumar('LK_CNT', 'LK_LIM')
                self.dyn_leer(SEC_EPOS, 'LK_I', 'LK_POS')
                self.copiar(num_nombre, 'LK_D')
                self.sub_celda_nombres('LK_D', 'LK_START')
                for _ in range(20):
                    self.sumar('LK_D', 'LK_POS')
                self.copiar('LK_POS', 'LK_IDX')
                b.add(c['LK_IDX'], 17)
                self.leer_pdf('LK_IDX', 'LK_T')
                self.igual('LK_T', 110, 'LK_OK')

                def es_n():
                    self.leer_entero('LK_POS', 'LK_OFF', 'LK_OK')

                    def tiene():
                        self.copiar('LK_OFF', 'BO_V')
                        self.poner('BO_T', 1)
                        self.copiar(num_nombre, 'LK_NUM')
                        self.si('LK_VALE', self._apunta_clasica)
                    self.si('LK_OK', tiene)
                self.si('LK_OK', es_n)
                self.y('RG_NUEVA', 'LK_VALE', 'LK_G')
                self.si('LK_G', lambda: self._adelanta_clasica(num_nombre))
            self.si('LK_FOUND', hay)

            def sigue():
                b.add(c['LK_I'], 1)
                self.menor('LK_I', 'NCLS', 'LK_F')
            self.si_cero('LK_FOUND', sigue)
        b.while_(c['LK_F'], seccion)

    def _apunta_clasica(self):
        """Pasa a la tabla el objeto LK_NUM, en uso y en LK_OFF."""
        self.menor('LK_NUM', 'C_OTMAX', 'LK_OK')

        def cabe():
            self.dyn_leer(OT_TIPO, 'LK_NUM', 'LK_T')
            self.menor('LK_T', 'C_NUEVO', 'LK_OK')

            def escribe():
                self.copiar('C_NUEVO', 'LK_T')
                self.b.add(self.c['LK_T'], 1)
                self.dyn_escribir(OT_TIPO, 'LK_NUM', 'LK_T')
                self.dyn_escribir(OT_VAL, 'LK_NUM', 'LK_OFF')
            self.si('LK_OK', escribe)
        self.si('LK_OK', cabe)

    def _adelanta_clasica(self, num_nombre):
        """Apunta las entradas que siguen a la de `num`, cuyo octeto de
        tipo está en LK_IDX, mientras no haya que traer otra ventana."""
        b = self.b
        c = self.c
        self.poner('RG_NUEVA', 0)
        self.copiar(num_nombre, 'LK_NUM')
        self.menor('LK_TOPE', 'LK_LIM', 'LK_OK')
        self.si('LK_OK', lambda: self.copiar('LK_TOPE', 'LK_LIM'))
        self.copiar('LK_NUM', 'LK_D')
        b.add(c['LK_D'], XREF_ADELANTO)
        self.menor('LK_D', 'LK_LIM', 'LK_OK')
        self.si('LK_OK', lambda: self.copiar('LK_D', 'LK_LIM'))
        b.add(c['LK_NUM'], 1)
        self.menor('LK_NUM', 'LK_LIM', 'LK_G')

        def entrada():
            b.add(c['LK_IDX'], 20)
            self.leer_pdf('LK_IDX', 'LK_T')
            self.igual('LK_T', 110, 'LK_OK')

            def en_uso():
                self.copiar('LK_IDX', 'LK_POS')
                b.sub(c['LK_POS'], 17)
                self.leer_entero('LK_POS', 'LK_OFF', 'LK_OK')
                self.si('LK_OK', self._apunta_clasica)
            self.si('LK_OK', en_uso)
            b.add(c['LK_NUM'], 1)
            self.menor('LK_NUM', 'LK_LIM', 'LK_G')
            self.si('RG_NUEVA', lambda: b.clear(c['LK_G']))
        b.while_(c['LK_G'], entrada)

    def consultar_xref(self, num_nombre):
        """BO_T/BO_V = tipo y valor del objeto (0 = no está, 2 = libre)."""
        self.poner('BO_T', 0)
        self.poner('BO_V', 0)
        self.menor(num_nombre, 'C_OTMAX', 'BO_F')

        def tabla():
            self.dyn_leer(OT_TIPO, num_nombre, 'BO_T')
            self.dyn_leer(OT_VAL, num_nombre, 'BO_V')
        self.si('BO_F', tabla)
        self.menor('BO_T', 'C_NUEVO', 'BO_F')
        self.si_cero('BO_F', lambda: self.restar('BO_T', 'C_NUEVO'))
        self.no('RECON', 'BO_G')
        self.y('BO_F', 'BO_G', 'BO_F')
        self.si('BO_F', lambda: self.buscar_clasica(num_nombre))

    def sub_celda_nombres(self, dst, src):
        """dst -= src, conservando src."""
        b = self.b
        c = self.c
        indice.resta_rapida(b, c['AR_ANC'], c[dst], c[dst], c[src],
                            c['AR_T0'], c['AR_T1'], c['AR_T2'])

    def cargar_xref_stream(self, off_nombre):
        """Descomprime un xref stream y pasa sus entradas a la tabla.

        Las secciones se leen de la más nueva a la más vieja, así que solo
        se escribe el objeto que aún no está en la tabla.
        """
        b = self.b
        c = self.c
        for nombre in ('DEC_W0', 'DEC_W1', 'DEC_W2', 'DEC_SIZE', 'DEC_LEN',
                       'DEC_FLATE', 'DEC_LENOUT', 'DEC_PRED', 'DEC_COL',
                       'DEC_VALID', 'DEC_ROWSZ'):
            self.poner(nombre, 0)

        self.scan_key(off_nombre, b'/W', b'stream', 'XS_POS', 'XS_FOUND')

        def hay_w():
            self.saltar_ws('XS_POS')
            self.leer_pdf('XS_POS', 'XS_C')
            self.igual('XS_C', 91, 'XS_F2')
            self.si('XS_F2', lambda: b.add(c['XS_POS'], 1))
            for ancho in ('DEC_W0', 'DEC_W1', 'DEC_W2'):
                self.leer_entero('XS_POS', ancho, 'XS_F1')
                self.sumar(ancho, 'DEC_ROWSZ')
            # Un campo de más de 9 octetos es un /W roto.
            for ancho in ('DEC_W0', 'DEC_W1', 'DEC_W2'):
                self.menor('C9', ancho, 'XS_F1')
                self.si('XS_F1', lambda: self.poner('DEC_ROWSZ', 0))
        self.si('XS_FOUND', hay_w)

        for clave, dst in ((b'/Size', 'DEC_SIZE'), (b'/Length', 'DEC_LEN'),
                           (b'/Predictor', 'DEC_PRED'),
                           (b'/Columns', 'DEC_COL')):
            self.scan_key(off_nombre, clave, b'stream', 'XS_POS', 'XS_FOUND')
            self.si('XS_FOUND', lambda: self.leer_entero(
                'XS_POS', dst, 'XS_F1'))

        self.scan_key(off_nombre, b'/Filter', b'stream', 'XS_POS', 'XS_FOUND')

        def hay_filtro():
            self.saltar_ws('XS_POS')
            self.leer_pdf('XS_POS', 'XS_C')
            self.igual('XS_C', 91, 'XS_F1')

            def corchete():
                b.add(c['XS_POS'], 1)
                self.saltar_ws('XS_POS')
            self.si('XS_F1', corchete)
            self.consumir_palabra('XS_POS', b'/Fl', 'DEC_FLATE')
        self.si('XS_FOUND', hay_filtro)

        self.scan_key(off_nombre, b'stream', b'endobj', 'DEC_DPOS', 'XS_FOUND')
        # sin /W no es una xref: un startxref equivocado cae en cualquier objeto
        self.si_cero('DEC_ROWSZ', lambda: self.poner('XS_FOUND', 0))

        def hay_stream():
            self._empezar_xref(off_nombre)
            self.saltar_fin_linea('DEC_DPOS')

            # el Flate marca su propio final: /Length puede mentir o ser
            # indirecto
            self.si('DEC_FLATE', lambda: self.copiar('LENR', 'DEC_LEN'))
            self.si_cero('DEC_FLATE', lambda: self.sumar('DEC_DPOS',
                                                         'DEC_LEN'))
            self.si('XI_N', self.lee_xref)
        self.si('XS_FOUND', hay_stream)

    def saltar_fin_linea(self, pos_nombre):
        """Salta el CR LF, LF o CR que sigue a `stream`."""
        b = self.b
        c = self.c
        for ch in (13, 10):
            self.leer_pdf(pos_nombre, 'LG_C')
            self.igual('LG_C', ch, 'LG_F')
            self.si('LG_F', lambda: b.add(c[pos_nombre], 1))

    def _empezar_xref(self, off_nombre):
        """Apunta los tramos de /Index y deja todo para la primera entrada."""
        b = self.b
        c = self.c
        self.scan_key(off_nombre, b'/Index', b'stream', 'XS_POS', 'XS_FOUND')
        self.poner('XI_N', 0)
        self.poner('C_XIMAX', XRIDX_MAX)
        self.poner('NXS', 1)

        def con_index():
            self.saltar_ws('XS_POS')
            b.add(c['XS_POS'], 1)
            self.poner('XI_G', 1)

            def par():
                self.poner('XI_G', 0)
                self.leer_entero('XS_POS', 'DEC_NUM', 'XS_F1')
                self.leer_entero('XS_POS', 'DEC_CNT', 'XS_F2')
                self.y('XS_F1', 'XS_F2', 'XS_F3')
                self.menor('XI_N', 'C_XIMAX', 'XS_F1')
                self.y('XS_F1', 'XS_F3', 'XS_F3')
                self.si('XS_F3', lambda: (self._pon_tramo(),
                                          self.poner('XI_G', 1)))
            b.while_(c['XI_G'], par)

        def sin_index():
            self.copiar('DEC_SIZE', 'DEC_CNT')
            self._pon_tramo()
        self.si_cero('XS_FOUND', sin_index)
        self.si('XS_FOUND', con_index)
        self.es_cero('DEC_COL', 'XI_G')
        self.si('XI_G', lambda: self.copiar('DEC_ROWSZ', 'DEC_COL'))

    # lector.py: pasa a la tabla el flujo de DEC_DPOS a DEC_LEN
    lee_xref = None

    def _pon_tramo(self):
        for n in ('DEC_NUM', 'DEC_CNT'):
            self.dyn_escribir(XRIDX_BASE + (n == 'DEC_CNT') * XRIDX_MAX,
                              'XI_N', n)
        self.b.add(self.c['XI_N'], 1)

    def resolver_objstm(self, off_nombre, ok_nombre):
        """Resuelve un objeto comprimido en un ObjStm y lo copia a AUX.

        La primera vez que se pide un objeto de un ObjStm, este se descomprime
        una sola vez en OSBUF_BASE y su cabecera de pares (objnum, offset) se
        guarda en los arrays indexados OBJ_NUMS_BASE/OBJ_OFFS_BASE.  Las
        peticiones siguientes del mismo ObjStm (u otro objeto del mismo) son
        O(1) y no vuelven a inflar.  Solo se reemplaza la caché cuando se pide
        un ObjStm distinto.

        La zona AUX es una lista de copias [ObjStm, índice, largo, bytes...];
        cada copia lleva cabecera `0 0 obj` y `endobj` para que se lea como
        cualquier otro objeto, y se hace una sola vez por página.  Su
        posición es LENR + AUX_REL: ningún otro byte del PDF la tiene.
        """
        b = self.b
        c = self.c
        b.clear(c[off_nombre])
        b.clear(c[ok_nombre])
        self._buscar_en_aux(off_nombre, ok_nombre)
        self.si_cero(ok_nombre, lambda: self._copiar_a_aux(off_nombre,
                                                           ok_nombre))

    def _buscar_en_aux(self, off_nombre, ok_nombre):
        """¿Está ya copiado el objeto (OS_NUM, OS_IDX)?"""
        b = self.b
        c = self.c
        self.poner('OSA_W', 0)
        self.copiar('AUX_B0', 'OSA_P')
        self.menor('OSA_W', 'AUX_REL', 'OSA_G')

        def paso():
            self.dyn_leer(PDF_BASE, 'OSA_P', 'OSA_A')
            self.igual_celdas('OSA_A', 'OS_NUM', 'OSA_F')
            b.add(c['OSA_P'], 1)
            self.dyn_leer(PDF_BASE, 'OSA_P', 'OSA_A')
            self.igual_celdas('OSA_A', 'OS_IDX', 'F1')
            self.y('OSA_F', 'F1', 'OSA_G')
            b.add(c['OSA_P'], 1)
            self.dyn_leer(PDF_BASE, 'OSA_P', 'OSA_A')
            b.add(c['OSA_P'], 1)
            b.add(c['OSA_W'], 3)

            def esta():
                self.copiar('LENR', off_nombre)
                self.sumar('OSA_W', off_nombre)
                self.poner(ok_nombre, 1)
            self.si('OSA_G', esta)
            self.sumar('OSA_A', 'OSA_P')
            self.sumar('OSA_A', 'OSA_W')
            self.menor('OSA_W', 'AUX_REL', 'F1')
            self.es_cero(ok_nombre, 'F2')
            self.y('F1', 'F2', 'OSA_G')
        b.while_(c['OSA_G'], paso)

    def _copiar_a_aux(self, off_nombre, ok_nombre):
        b = self.b
        c = self.c
        # ¿Acierta la caché? (OS_CACHED != 0 y OS_CNUM == OS_NUM)
        self.igual_celdas('OS_CNUM', 'OS_NUM', 'F1')
        self.igual('OS_CACHED', 1, 'F2')
        self.y('F1', 'F2', 'F3')
        def cargar_si_falla():
            self._cargar_objstm()
        self.si_cero('F3', cargar_si_falla)
        # Solo si la carga (o la caché) es válida se copia el objeto.
        self.igual('OS_CACHED', 1, 'F1')
        def resuelve():
            # OS_IDX < OS_CN
            self.menor('OS_IDX', 'OS_CN', 'F2')
            def idx_ok():
                # Offset relativo del objeto y del siguiente (o fin del flujo).
                self.dyn_leer(OBJ_OFFS_BASE, 'OS_IDX', 'OS_TPOS')
                b.clear(c['OS_X'])
                b.copy(c['OS_IDX'], c['OS_X'], c['T4'])
                b.add(c['OS_X'], 1)
                self.menor('OS_X', 'OS_CN', 'F3')
                def hay_sig():
                    self.dyn_leer(OBJ_OFFS_BASE, 'OS_X', 'OS_SPOS')
                def sin_sig():
                    self.copiar('OS_CLEN', 'OS_SPOS')
                    self.sub_celda_nombres('OS_SPOS', 'OS_CFIRST')
                self.si('F3', hay_sig)
                self.no('F3', 'F4')
                self.si('F4', sin_sig)
                # Posiciones absolutas dentro de OSBUF_BASE.
                self.copiar('OS_CFIRST', 'OS_CSTART')
                self.sumar('OS_TPOS', 'OS_CSTART')
                self.copiar('OS_CFIRST', 'OS_CEND')
                self.sumar('OS_SPOS', 'OS_CEND')
                # Límites: CEND <= OS_CLEN, CEND >= CSTART y sitio en AUX.
                self.menor('OS_CLEN', 'OS_CEND', 'F5')       # 1 si CEND > CLEN
                self.menor('OS_CEND', 'OS_CSTART', 'F6')     # 1 si CEND < CSTART
                self.o('F5', 'F6', 'F7')                     # 1 si fuera de rango
                self.no('F7', 'F8')                          # 1 si en rango
                def en_rango():
                    self.copiar('OS_CEND', 'OS_REM')
                    self.sub_celda_nombres('OS_REM', 'OS_CSTART')
                    prefijo, final = b'0 0 obj ', b' endobj'
                    self.copiar('OS_REM', 'OSA_A')
                    b.add(c['OSA_A'], len(prefijo) + len(final))
                    self.copiar('AUX_REL', 'OS_LIMIT')
                    self.sumar('OSA_A', 'OS_LIMIT')
                    b.add(c['OS_LIMIT'], 3)
                    # el final es del diccionario de las imágenes en línea
                    self.menor('C_AUXOS', 'OS_LIMIT', 'F5')  # 1 si no cabe
                    self.no('F5', 'F6')

                    def copia():
                        self.copiar('AUX_B0', 'OSA_P')
                        self.sumar('AUX_REL', 'OSA_P')

                        def pon(nombre):
                            self.dyn_escribir(PDF_BASE, 'OSA_P', nombre)
                            b.add(c['OSA_P'], 1)

                        for nombre in ('OS_NUM', 'OS_IDX', 'OSA_A'):
                            pon(nombre)

                        def texto(cadena):
                            for ch in cadena:
                                self.poner('OS_C', ch + 1)
                                pon('OS_C')

                        texto(prefijo)
                        self.copiar('OS_CSTART', 'OS_SRC')

                        def byte():
                            self.dyn_leer(OSBUF_BASE, 'OS_SRC', 'OS_C')
                            b.add(c['OS_C'], 1)
                            pon('OS_C')
                            b.add(c['OS_SRC'], 1)
                            b.sub(c['OS_REM'], 1)
                        b.while_(c['OS_REM'], byte)
                        texto(final)
                        self.copiar('LENR', off_nombre)
                        self.sumar('AUX_REL', off_nombre)
                        b.add(c[off_nombre], 3)
                        self.copiar('OS_LIMIT', 'AUX_REL')
                        self.poner(ok_nombre, 1)
                    self.si('F6', copia)
                self.si('F8', en_rango)
            self.si('F2', idx_ok)
        self.si('F1', resuelve)

    def _cargar_objstm(self):
        """Decodifica OS_NUM a OSBUF_BASE y llena la cabecera de pares."""
        b = self.b
        c = self.c
        self.poner('OS_CACHED', 0)
        self.poner('OS_N', 0)
        self.poner('OS_FIRST', 0)
        self.poner('OS_LEN', 0)
        self.poner('OS_LENOUT', 0)
        self.poner('OS_FLATE', 0)
        self.poner('OS_OK2', 0)
        self.consultar_xref('OS_NUM')
        self.igual('BO_T', 1, 'OS_OK')
        self.copiar('BO_V', 'OS_OFF')
        self.verificar_objeto('OS_OFF', 'OS_NUM', 'OS_LP')
        self.y('OS_OK', 'OS_LP', 'F2')
        def cuerpo():
            self.scan_key('OS_OFF', b'/N', b'stream', 'OS_POS', 'OS_FOUND')
            self.es_cero('OS_FOUND', 'F1')
            def hay_n():
                self.saltar_ws('OS_POS')
                self.leer_entero('OS_POS', 'OS_N', 'OS_LP')
            self.no('F1', 'F2')
            self.si('F2', hay_n)
            self.scan_key('OS_OFF', b'/First', b'stream', 'OS_POS', 'OS_FOUND')
            self.es_cero('OS_FOUND', 'F1')
            def hay_first():
                self.saltar_ws('OS_POS')
                self.leer_entero('OS_POS', 'OS_FIRST', 'OS_LP')
            self.no('F1', 'F2')
            self.si('F2', hay_first)
            self.scan_key('OS_OFF', b'/Filter', b'stream', 'OS_POS', 'OS_FOUND')
            self.es_cero('OS_FOUND', 'F1')
            def hay_filtro():
                self.saltar_ws('OS_POS')
                self.leer_pdf('OS_POS', 'OS_C')
                self.igual('OS_C', 91, 'OS_LP')
                def corchete():
                    b.add(c['OS_POS'], 1)
                    self.saltar_ws('OS_POS')
                    self.leer_pdf('OS_POS', 'OS_C')
                self.si('OS_LP', corchete)
                self.igual('OS_C', 47, 'OS_LP')
                def barra():
                    b.add(c['OS_POS'], 1)
                    self.consumir_palabra('OS_POS', b'FlateDecode', 'OS_LP')
                    def fija():
                        self.poner('OS_FLATE', 1)
                    self.si('OS_LP', fija)
                self.si('OS_LP', barra)
            self.no('F1', 'F2')
            self.si('F2', hay_filtro)
            self.scan_key('OS_OFF', b'/Length', b'stream', 'OS_POS', 'OS_FOUND')
            self.es_cero('OS_FOUND', 'F1')
            def hay_len():
                self.saltar_ws('OS_POS')
                self.copiar('OS_POS', 'OS_DPOS')
                self.leer_entero('OS_POS', 'OS_LEN', 'OS_LP')
                # /Length indirecto o, sin cifrar, cualquiera: el propio
                # flujo Flate marca su final.
                self.parsear_ref('OS_DPOS', 'OS_REM', 'OS_LP')
                self.es_cero('CIFRADO', 'OS_F1')
                self.o('OS_LP', 'OS_F1', 'OS_LP')
                self.y('OS_LP', 'OS_FLATE', 'OS_LP')
                def indirecto():
                    self.copiar('LENR', 'OS_LEN')
                    self.restar('OS_LEN', 'OS_POS')
                self.si('OS_LP', indirecto)
            self.no('F1', 'F2')
            self.si('F2', hay_len)
            self.scan_key('OS_OFF', b'stream', b'endobj', 'OS_POS', 'OS_FOUND')
            self.es_cero('OS_FOUND', 'F1')
            self.no('F1', 'F2')
            def hay_stream():
                self.poner('OS_OK2', 1)
            self.si('F2', hay_stream)
            def datos():
                self.copiar('OS_POS', 'OS_DPOS')
                self.leer_pdf('OS_DPOS', 'OS_C')
                self.igual('OS_C', 13, 'OS_LP')
                def cr():
                    b.add(c['OS_DPOS'], 1)
                    self.leer_pdf('OS_DPOS', 'OS_C')
                    self.igual('OS_C', 10, 'OS_F1')
                    def lf():
                        b.add(c['OS_DPOS'], 1)
                    self.si('OS_F1', lf)
                self.si('OS_LP', cr)
                self.no('OS_LP', 'OS_F2')
                def no_cr():
                    self.igual('OS_C', 10, 'OS_F1')
                    def lf():
                        b.add(c['OS_DPOS'], 1)
                    self.si('OS_F1', lf)
                self.si('OS_F2', no_cr)
                self._hook_cifrado_stream_bf('objstm', 'OS_NUM',
                                             'OS_DPOS', 'OS_LEN')
                def comprimido():
                    # Inflate directo PDF -> OSBUF_BASE (sin FLATE_SRC/OUT).
                    def no_rango():
                        inflate.emitir_inflate(b, PDF_BASE, c['OS_LEN'],
                                               OSBUF_BASE, c['OS_LENOUT'],
                                               INFLATE_WORK,
                                               src_off=c['OS_DPOS'],
                                               src_resta=True,
                                               limite_salida=c['C_OSMAX'])
                    if self.infla2 is not None:
                        self.poner('OS_LENOUT', 0)
                        self.descomprime('OS_DPOS', 'OS_LEN', OSBUF_BASE,
                                         'OS_LENOUT', 'C_OSMAX')
                        self.copiar('IA_SA', 'OS_LENOUT')
                    elif self.rango is not None:
                        def con_rango():
                            self._preparar_lectura_rango('OS_DPOS')
                            inflate.emitir_inflate(
                                b, PDF_BASE, c['OS_LEN'],
                                OSBUF_BASE, c['OS_LENOUT'], INFLATE_WORK,
                                src_leer=lambda bb, C, idx, out:
                                    self._emitir_byte_rango(bb, out, idx),
                                limite_salida=c['C_OSMAX'])
                        self._si_addr(self.rango, con_rango)
                        self._si_cero_addr(self.rango, no_rango)
                    else:
                        no_rango()
                def plano():
                    self.copiar('OS_DPOS', 'OS_SRC')
                    b.clear(c['OS_I'])
                    self.copiar('OS_LEN', 'OS_REM')
                    # /Length puede mentir: ni pasa del fichero ni del hueco.
                    self.copiar('LENR', 'OS_X')
                    self.restar('OS_X', 'OS_DPOS')
                    for tope in ('OS_X', 'C_OSMAX'):
                        self.menor(tope, 'OS_REM', 'OS_LP')
                        self.si('OS_LP', lambda: self.copiar(tope, 'OS_REM'))
                    def copia():
                        self.leer_pdf('OS_SRC', 'OS_C')
                        self.dyn_escribir(OSBUF_BASE, 'OS_I', 'OS_C')
                        b.add(c['OS_SRC'], 1)
                        b.add(c['OS_I'], 1)
                        b.sub(c['OS_REM'], 1)
                    b.while_(c['OS_REM'], copia)
                    self.copiar('OS_I', 'OS_LENOUT')
                self.si('OS_FLATE', comprimido)
                self.es_cero('OS_FLATE', 'F1')
                self.si('F1', plano)
                self._validar_y_cabecera_objstm()
            self.si('OS_OK2', datos)
        self.si('F2', cuerpo)

    def _validar_y_cabecera_objstm(self):
        """Comprueba límites del ObjStm decodificado y guarda su cabecera."""
        b = self.b
        c = self.c
        # Límites del buffer y cabecera: 0 < N <= OBJ_HDR_MAX, FIRST <= LENOUT.
        self.menor('C_OSMAX', 'OS_LENOUT', 'F1')   # 1 si se pasa del buffer
        self.menor('C4096', 'OS_N', 'F2')          # 1 si N > 4096
        self.es_cero('OS_N', 'F3')                 # 1 si N == 0
        self.o('F1', 'F2', 'F4')
        self.o('F4', 'F3', 'F5')                   # 1 si inválido
        self.no('F5', 'F6')                        # 1 si válido
        def valida():
            self.menor('OS_LENOUT', 'OS_FIRST', 'F1')  # 1 si First > LENOUT
            self.no('F1', 'F2')
            def parsea():
                self.copiar('OS_LENOUT', 'OS_CLEN')
                self.copiar('OS_N', 'OS_CN')
                self.copiar('OS_FIRST', 'OS_CFIRST')
                self.poner('OS_HPOS', 0)
                b.clear(c['OS_K'])
                b.set(c['OS_CNT'], 1)
                def paso():
                    b.clear(c['OS_CNT'])
                    self.menor('OS_K', 'OS_N', 'F1')
                    def dentro():
                        self.leer_ws()
                        self.leer_num_objstm()
                        self.dyn_escribir(OBJ_NUMS_BASE, 'OS_K', 'OS_ACC')
                        self.leer_ws()
                        self.leer_num_objstm()
                        self.dyn_escribir(OBJ_OFFS_BASE, 'OS_K', 'OS_ACC')
                        b.add(c['OS_K'], 1)
                        self.menor('OS_K', 'OS_N', 'F4')
                        def sigue():
                            b.set(c['OS_CNT'], 1)
                        self.si('F4', sigue)
                    self.si('F1', dentro)
                b.while_(c['OS_CNT'], paso)
                self.copiar('OS_NUM', 'OS_CNUM')
                self.poner('OS_CACHED', 1)
            self.si('F2', parsea)
        self.si('F6', valida)

    def leer_ws(self):
        b = self.b
        c = self.c
        b.set(c['OS_Y'], 1)
        def ws_loop():
            b.clear(c['OS_Y'])
            self.dyn_leer(OSBUF_BASE, 'OS_HPOS', 'OS_HC')
            for val in (32, 10, 13, 9):
                self.igual('OS_HC', val, 'F1')
                def av():
                    b.add(c['OS_HPOS'], 1)
                    b.set(c['OS_Y'], 1)
                self.si('F1', av)
        b.while_(c['OS_Y'], ws_loop)

    def leer_num_objstm(self):
        b = self.b
        c = self.c
        self.poner('OS_ACC', 0)
        b.set(c['OS_DIG'], 1)
        def dig_loop():
            b.clear(c['OS_DIG'])
            self.dyn_leer(OSBUF_BASE, 'OS_HPOS', 'OS_HC')
            self.menor('OS_HC', 'C48', 'F1')
            self.no('F1', 'F2')
            self.menor('OS_HC', 'C58', 'F3')
            self.y('F2', 'F3', 'F4')
            def acum():
                self.copiar('OS_ACC', 'OS_TMP')
                b.clear(c['OS_ACC'])
                for _ in range(10):
                    self.suma_a_celda('OS_TMP', 'OS_ACC')
                b.clear(c['OS_TMP'])
                self.copiar('OS_HC', 'OS_VAL')
                b.sub(c['OS_VAL'], 48)
                self.sumar('OS_VAL', 'OS_ACC')
                b.add(c['OS_HPOS'], 1)
                b.set(c['OS_DIG'], 1)
            self.si('F4', acum)
        b.while_(c['OS_DIG'], dig_loop)

    def _es_digito_celda(self, cell, out):
        self.menor(cell, 'C58', 'FT_T0')
        self.mayor_const(cell, 47, 'FT_T1')
        self.y('FT_T0', 'FT_T1', out)

    def verificar_objeto(self, off_nombre, num_nombre, ok_nombre):
        """ok=1 si en `off` empieza de verdad `num G obj`."""
        self.poner(ok_nombre, 0)
        self.copiar(off_nombre, 'BO_P')
        self.leer_entero('BO_P', 'BO_X', 'BO_F')
        self.igual_celdas('BO_X', num_nombre, 'BO_G')
        self.y('BO_F', 'BO_G', 'BO_G')

        def es_num():
            self.leer_entero('BO_P', 'BO_X', 'BO_F')
            self.saltar_ws('BO_P')
            self.consumir_palabra('BO_P', b'obj', ok_nombre)
        self.si('BO_G', es_num)

    def recuperar_xref(self):
        """Rehace la tabla de objetos leyendo el fichero entero una vez.

        Cada `N G obj` va a la tabla (gana el último) y de paso se apuntan el
        último /Root, el objeto /Catalog, /Encrypt y los flujos de objetos,
        cuyos objetos añade después _apuntar_comprimidos si no estaban.
        """
        b = self.b
        c = self.c
        for nombre in ('RC_P', 'RC_ANT', 'RC_CAT', 'RC_ROOT', 'RC_NST',
                       'RC_N', 'OS_CACHED'):
            self.poner(nombre, 0)
        self.poner('RECON', 1)

        def objeto():
            # Hacia atrás: blancos, generación, blancos y número.
            self.copiar('RC_P', 'RC_Q')
            self.consumir_palabra('RC_Q', b'bj', 'RC_OK')

            def atras():
                self.copiar('RC_P', 'RC_Q')
                b.sub(c['RC_Q'], 2)
                self.poner('RC_FASE', 0)
                self.poner('RC_GO', 1)

                def paso():
                    b.clear(c['RC_GO'])
                    self.leer_pdf('RC_Q', 'RC_C')
                    self.menor('RC_C', 'C33', 'RC_F')
                    self.es_digito('RC_C', 'RC_G')

                    def blanco():
                        self.igual('RC_FASE', 1, 'RC_T')
                        self.si('RC_T', lambda: b.add(c['RC_FASE'], 1))
                        self.igual('RC_FASE', 3, 'RC_T')
                        self.no('RC_T', 'RC_GO')

                    def cifra():
                        for fase in (2, 0):
                            self.igual('RC_FASE', fase, 'RC_T')
                            self.si('RC_T', lambda: b.add(c['RC_FASE'], 1))
                        self.poner('RC_GO', 1)
                    self.si('RC_F', blanco)
                    self.si('RC_G', cifra)

                    def retrocede():
                        self.es_cero('RC_Q', 'RC_T')
                        self.si('RC_T', lambda: b.clear(c['RC_GO']))
                        self.si_cero('RC_T', lambda: b.sub(c['RC_Q'], 1))
                    self.si('RC_GO', retrocede)
                b.while_(c['RC_GO'], paso)
                self.igual('RC_FASE', 3, 'RC_OK')

                def apunta():
                    self.es_digito('RC_C', 'RC_T')
                    self.si_cero('RC_T', lambda: b.add(c['RC_Q'], 1))
                    self.copiar('RC_Q', 'RC_T')
                    self.leer_entero('RC_T', 'RC_N', 'RC_F')
                    self.menor('RC_N', 'C_OTMAX', 'RC_F')

                    def cabe():
                        self.poner('BO_T', 1)
                        self.dyn_escribir(OT_TIPO, 'RC_N', 'BO_T')
                        self.dyn_escribir(OT_VAL, 'RC_N', 'RC_Q')
                    self.si('RC_F', cabe)
                self.si('RC_OK', apunta)
            self.si('RC_OK', atras)

        def nombre(resto, cuerpo):
            """cuerpo() si la letra leída sigue a una barra y viene `resto`"""
            def mira():
                self.igual('RC_ANT', 47, 'RC_OK')

                def barra():
                    self.copiar('RC_P', 'RC_Q')
                    self.consumir_palabra('RC_Q', resto, 'RC_OK')
                    self.si('RC_OK', cuerpo)
                self.si('RC_OK', barra)
            return mira

        def flujo():
            self.menor('RC_NST', 'C_RSMAX', 'RC_F')

            def cabe():
                self.dyn_escribir(RSTM_BASE, 'RC_NST', 'RC_N')
                b.add(c['RC_NST'], 1)
            self.si('RC_F', cabe)

        def raiz():
            self.parsear_ref('RC_Q', 'RC_T', 'RC_F')
            self.si('RC_F', lambda: self.copiar('RC_T', 'RC_ROOT'))

        def byte():
            self.leer_pdf('RC_P', 'RC_C')
            b.add(c['RC_P'], 1)
            self.copiar('RC_C', 'RC_K')
            for ch, cuerpo in (
                    (b'o', objeto),
                    (b'O', nombre(b'bjStm', flujo)),
                    (b'R', nombre(b'oot', raiz)),
                    (b'C', nombre(b'atalog',
                                  lambda: self.copiar('RC_N', 'RC_CAT'))),
                    (b'E', nombre(b'ncrypt',
                                  lambda: self.poner('CIFRADO', 1)))):
                self.igual('RC_K', ch[0], 'RC_G')
                self.si('RC_G', cuerpo)
            self.copiar('RC_K', 'RC_ANT')
            self.menor('RC_P', 'LENR', 'RC_GO2')
        self.menor('RC_P', 'LENR', 'RC_GO2')
        b.while_(c['RC_GO2'], byte)
        self.copiar('RC_ROOT', 'ROOT')
        self.es_cero('ROOT', 'RC_F')
        self.si('RC_F', lambda: self.copiar('RC_CAT', 'ROOT'))
        self.poner('ROOTS', 1)
        self.poner('VALIDO', 1)

    def _apuntar_comprimidos(self):
        """Los objetos de los RC_NST flujos que ha encontrado recuperar_xref,
        del último flujo al primero.  Va aparte porque pueden ir cifrados."""
        b = self.b
        c = self.c
        self.es_cero('NXS', 'RC_F')
        self.si('RC_F', lambda: self.sumar('C_AUXMAX', 'LEN'))
        self.poner('NXS', 1)

        def flujos():
            b.sub(c['RC_NST'], 1)
            self.dyn_leer(RSTM_BASE, 'RC_NST', 'OS_NUM')
            self._cargar_objstm()
            self.poner('RC_K', 0)
            self.menor('RC_K', 'OS_CN', 'RC_G')
            self.y('RC_G', 'OS_CACHED', 'RC_G')

            def objeto_comprimido():
                self.dyn_leer(OBJ_NUMS_BASE, 'RC_K', 'RC_N')
                self.menor('RC_N', 'C_OTMAX', 'RC_F')

                def cabe():
                    self.dyn_leer(OT_TIPO, 'RC_N', 'BO_T')
                    self.es_cero('BO_T', 'RC_OK')

                    def nuevo():
                        self.copiar('RC_K', 'BO_T')
                        b.add(c['BO_T'], 3)
                        self.dyn_escribir(OT_TIPO, 'RC_N', 'BO_T')
                        self.dyn_escribir(OT_VAL, 'RC_N', 'OS_NUM')
                    self.si('RC_OK', nuevo)
                self.si('RC_F', cabe)
                b.add(c['RC_K'], 1)
                self.menor('RC_K', 'OS_CN', 'RC_G')
            b.while_(c['RC_G'], objeto_comprimido)
        b.while_(c['RC_NST'], flujos)

    def buscar_off(self, num_nombre, off_nombre, ok_nombre):
        """off = comienzo de `num G obj` (o de su copia en AUX); ok=1 si está."""
        self._asegurar_celdas('BO_OFF', 'BO_OK')
        self.subprograma('buscar_off',
                         lambda: self._buscar_off('BO_OFF', 'BO_OK'),
                         entra=((num_nombre, 'BO_N'),),
                         sale=(('BO_OFF', off_nombre), ('BO_OK', ok_nombre)))

    def subprograma(self, nombre, cuerpo, entra=(), sale=()):
        """Ejecuta cuerpo(), que con `llamadas.py` se escribe una sola vez: ha
        de ser el mismo en todas partes.  `entra` y `sale`: pares (de, a)."""
        for de, a in entra:
            self.copiar(de, a)
        if self.b.llamadas is None:
            cuerpo()
        else:
            self.b.llamadas.llama(nombre, cuerpo)
        for de, a in sale:
            self.copiar(de, a)

    def _buscar_off(self, off_nombre, ok_nombre):
        """Lo mismo con el número en BO_N"""
        self.poner(off_nombre, 0)
        self.poner(ok_nombre, 0)
        self.consultar_xref('BO_N')
        self.igual('BO_T', 1, 'F1')

        def directo():
            self.copiar('BO_V', off_nombre)
            self.verificar_objeto(off_nombre, 'BO_N', ok_nombre)
        self.menor('C2', 'BO_T', 'F2')

        def comprimido():
            self.copiar('BO_V', 'OS_NUM')
            self.copiar('BO_T', 'OS_IDX')
            self.b.sub(self.c['OS_IDX'], 3)
            self.resolver_objstm(off_nombre, ok_nombre)
        self.copiar('F2', 'BO_GO')
        self.si('F1', directo)
        self.si('BO_GO', comprimido)

    def tipo_por_offset(self, off_nombre, type_nombre):
        """2 si el nodo tiene /Kids o es /Type /Pages; si no, es una página."""
        self.poner(type_nombre, 1)
        self.scan_key_dict(off_nombre, b'/Kids', 'TN_POS', 'TN_FOUND')
        self.si('TN_FOUND', lambda: self.poner(type_nombre, 2))

        def sin_kids():
            self.scan_key_dict(off_nombre, b'/Type', 'TN_POS', 'TN_FOUND')

            def hay():
                self.saltar_ws('TN_POS')
                self.consumir_palabra('TN_POS', b'/Pages', 'TN_OK')
                self.si('TN_OK', lambda: self.poner(type_nombre, 2))
            self.si('TN_FOUND', hay)
        self.si_cero('TN_FOUND', sin_kids)

    def resolver_ref_en(self, pos_nombre):
        """Si en `pos` hay `N G R`, `pos` pasa a ser el valor de ese objeto."""
        self.copiar(pos_nombre, 'BO_P')
        self.parsear_ref('BO_P', 'RV_N', 'RV_F')

        def es_ref():
            self.buscar_off('RV_N', 'RV_X', 'RV_F')
            self._saltar_cabecera_obj('RV_X', pos_nombre, 'FT_F1')
        self.si('RV_F', es_ref)

    def valor_en_lista(self, pos_nombre, sig_nombre):
        """Elemento de una lista en `pos`: si es `N G R`, `pos` pasa a su valor
        y `sig` a lo que sigue a la R; si no, `sig` queda a 0."""
        self._asegurar_celdas('RL_P', 'RL_N', 'RL_F', sig_nombre)
        self.poner(sig_nombre, 0)
        self.copiar(pos_nombre, 'RL_P')
        self.parsear_ref('RL_P', 'RL_N', 'RL_F')

        def es_ref():
            self.copiar('RL_P', sig_nombre)
            self.resolver_ref_en(pos_nombre)
        self.si('RL_F', es_ref)

    def leer_lista_num(self, pos_nombre, n, cada):
        """cada(i) con los n primeros números de una lista, que pueden ser
        referencias: NR_S y NR_M como en leer_num_fijo, y MAT_V8.  Va en bucle
        porque cada búsqueda de un objeto ocupa mucho programa."""
        self._asegurar_celdas('NR_I', 'NR_N', 'NR_S', 'NR_M', 'NR_OK', 'NR_F')
        self.poner('NR_I', 0)
        self.poner('NR_N', n)
        self.poner('NR_OK', 1)

        def uno():
            self.saltar_ws(pos_nombre)
            self.valor_en_lista(pos_nombre, 'NR_SIG')
            self.leer_num_fijo(pos_nombre, 'NR_S', 'NR_M', 'NR_OK')
            self.si('NR_SIG', lambda: self.copiar('NR_SIG', pos_nombre))

            def reparte():
                for i in range(n):
                    self.igual('NR_I', i, 'NR_F')
                    self.si('NR_F', lambda i=i: cada(i))
                self.b.add(self.c['NR_I'], 1)
                self.menor('NR_I', 'NR_N', 'NR_OK')
            self.si('NR_OK', reparte)
        self.b.while_(self.c['NR_OK'], uno)

    def ref_en_lista(self, ini_nombre, pos_nombre, sig_nombre):
        """Como valor_en_lista, tras leer el entero que va de `ini` a `pos`:
        solo mira más si le sigue un 0."""
        self._asegurar_celdas('RL_P', 'RL_C', 'RL_G', sig_nombre)
        self.poner(sig_nombre, 0)
        self.copiar(pos_nombre, 'RL_P')
        self.saltar_ws('RL_P')
        self.leer_pdf('RL_P', 'RL_C')
        self.igual('RL_C', 48, 'RL_G')
        self.si('RL_G', lambda: self.valor_en_lista(ini_nombre, sig_nombre))

    def _buscar_heredado(self, off_nombre, clave, out_pos_nombre,
                         found_nombre):
        """Busca `clave` en el objeto y, si falta, en su cadena /Parent."""
        b = self.b
        c = self.c
        self.copiar(off_nombre, 'GEO_OFF')
        self.ciclo_empieza('CG')
        self.poner(found_nombre, 0)
        b.set(c['GEO_LOOP'], 1)

        def vuelta():
            b.clear(c['GEO_LOOP'])
            self.scan_key_dict('GEO_OFF', clave, 'GEO_POS', 'GEO_FOUND')
            self.poner('GEO_T0', 0)
            def encontrado():
                self.saltar_ws('GEO_POS')
                if out_pos_nombre != 'GEO_POS':
                    self.copiar('GEO_POS', out_pos_nombre)
                self.poner(found_nombre, 1)
                self.poner('GEO_T0', 1)
                b.clear(c['GEO_LOOP'])
            self.si('GEO_FOUND', encontrado)

            def no_encontrado():
                self.scan_key_dict('GEO_OFF', b'/Parent', 'GEO_POS',
                                   'GEO_FOUND')
                self.poner('GEO_T1', 0)
                def hay_padre():
                    self.saltar_ws('GEO_POS')
                    self.parsear_ref('GEO_POS', 'GEO_PARENT', 'GEO_OK')
                    def ok_ref():
                        self._salta_padres('GEO_PARENT', clave)
                        self.buscar_off('GEO_PARENT', 'GEO_OFF', 'GEO_OK2')
                        def ok_off():
                            self.ciclo_paso('CG', 'GEO_OFF', 'GEO_T2')
                            def sigue():
                                b.set(c['GEO_LOOP'], 1)
                            self.si_cero('GEO_T2', sigue)
                        self.si('GEO_OK2', ok_off)
                    self.si('GEO_OK', ok_ref)
                self.si('GEO_FOUND', hay_padre)
                def sin_padre():
                    b.clear(c['GEO_LOOP'])
                self.si_cero('GEO_FOUND', sin_padre)
            self.es_cero('GEO_T0', 'GEO_T3')
            self.si('GEO_T3', no_encontrado)
        b.while_(c['GEO_LOOP'], vuelta)

    def _caja_por_defecto(self):
        self.poner('PWM', 612 * UNIDAD_CAJA)
        self.poner('PHM', 792 * UNIDAD_CAJA)
        for i in range(4):
            self.poner('MB_S%d' % i, 0)
        self.poner('MB0', 0)
        self.poner('MB1', 0)
        self.copiar('PWM', 'MB2')
        self.copiar('PHM', 'MB3')

    def _sesgar_caja(self, prefijo):
        """prefijo0..3 = SESGO_CAJA +/- magnitud, con x0<=x1 e y0<=y1."""
        for i in range(4):
            nombre, signo = prefijo + str(i), prefijo + '_S' + str(i)
            self.copiar('C_SESGO', 'GEO_T3')
            self.si(signo, lambda: self.restar('GEO_T3', nombre))
            self.si_cero(signo, lambda: self.sumar(nombre, 'GEO_T3'))
            self.copiar('GEO_T3', nombre)
        for i in (0, 1):
            lo, hi = prefijo + str(i), prefijo + str(i + 2)
            self.menor(hi, lo, 'GEO_T0')

            def cambia():
                self.copiar(lo, 'GEO_T3')
                self.copiar(hi, lo)
                self.copiar('GEO_T3', hi)
            self.si('GEO_T0', cambia)

    def _quitar_sesgo(self, nombre, signo):
        self.menor(nombre, 'C_SESGO', signo)

        def negativo():
            self.copiar('C_SESGO', 'GEO_T3')
            self.restar('GEO_T3', nombre)
            self.copiar('GEO_T3', nombre)
        # El valor cambia en la primera rama: la bandera es `signo`.
        self.si_cero(signo, lambda: self.restar(nombre, 'C_SESGO'))
        self.si(signo, negativo)

    def _leer_cajas(self, off_nombre):
        """Lee /MediaBox y /CropBox heredadas (con signo) en MB* y GC*.

        La caja o cualquiera de sus números pueden ser una referencia.  Deja
        MB_FOUND y GC_FOUND.
        """
        b = self.b
        c = self.c
        self._buscar_heredado(off_nombre, b'/CropBox', 'GEO_P1', 'GEO_F1')
        self._buscar_heredado(off_nombre, b'/MediaBox', 'GEO_E', 'GEO_T7')
        self.copiar('GEO_E', 'GEO_POS')
        self.poner('MB_FOUND', 0)
        self.poner('GC_FOUND', 0)
        self.poner('GEO_BX', 2)

        def numero():
            self.saltar_ws('GEO_POS')
            self.copiar('GEO_POS', 'GEO_E')
            self.resolver_ref_en('GEO_E')
            # ¿Referencia?  La siguiente cifra va detrás de la R.
            self.igual_celdas('GEO_E', 'GEO_POS', 'GEO_T2')
            self.poner('GEO_T5', 0)
            self.leer_pdf('GEO_E', 'GEO_T1')
            self.igual('GEO_T1', 45, 'GEO_T5')
            self.igual('GEO_T1', 43, 'GEO_T6')
            self.o('GEO_T5', 'GEO_T6', 'GEO_T6')
            self.si('GEO_T6', lambda: b.add(c['GEO_E'], 1))
            self.leer_decimal4('GEO_E', 'GEO_T0', 'GEO_T6')
            self.si_cero('GEO_T6', lambda: self.poner('GEO_T7', 0))
            self.si('GEO_T2', lambda: self.copiar('GEO_E', 'GEO_POS'))
            self.si_cero('GEO_T2', lambda: self.parsear_ref(
                'GEO_POS', 'GEO_T1', 'GEO_T2'))
            for caja, pref in ((2, 'MB'), (1, 'GC')):
                self.igual('GEO_BX', caja, 'GEO_T2')

                def reparte(pref=pref):
                    for i in range(4):
                        self.igual('GEO_I', i, 'GEO_T6')

                        def guarda(i=i):
                            self.copiar('GEO_T0', '%s%d' % (pref, i))
                            self.copiar('GEO_T5', '%s_S%d' % (pref, i))
                        self.si('GEO_T6', guarda)
                self.si('GEO_T2', reparte)
            b.add(c['GEO_I'], 1)
            self.menor('GEO_I', 'C4', 'GEO_T4')

        def caja():
            def lee():
                self.resolver_ref_en('GEO_POS')
                self.leer_pdf('GEO_POS', 'GEO_T1')
                self.igual('GEO_T1', 91, 'GEO_T7')
                b.add(c['GEO_POS'], 1)
                self.poner('GEO_I', 0)
                self.copiar('GEO_T7', 'GEO_T4')
                b.while_(c['GEO_T4'], numero)
            self.si('GEO_T7', lee)
            self.igual('GEO_BX', 2, 'GEO_T2')
            self.si('GEO_T2', lambda: self.copiar('GEO_T7', 'MB_FOUND'))
            self.si_cero('GEO_T2', lambda: self.copiar('GEO_T7', 'GC_FOUND'))
            self.copiar('GEO_P1', 'GEO_POS')
            self.copiar('GEO_F1', 'GEO_T7')
            b.sub(c['GEO_BX'], 1)
        b.while_(c['GEO_BX'], caja)

    def _leer_entero_heredado(self, off_nombre, clave, out_abs_nombre,
                              out_neg_nombre, found_nombre):
        """Entero (con signo opcional) heredado; deja magnitud y signo."""
        b = self.b
        c = self.c
        self.poner(found_nombre, 0)
        self.poner(out_neg_nombre, 0)
        self._buscar_heredado(off_nombre, clave, 'GEO_POS', 'GEO_FOUND')
        def hay():
            self.saltar_ws('GEO_POS')
            self.resolver_ref_en('GEO_POS')
            self.menor('GEO_POS', 'LEN', 'GEO_T0')
            def dentro():
                self.leer_pdf('GEO_POS', 'GEO_T1')
                self.igual('GEO_T1', 45, 'GEO_T2')   # '-'
                def menos():
                    self.poner(out_neg_nombre, 1)
                    b.add(c['GEO_POS'], 1)
                self.si('GEO_T2', menos)
                self.igual('GEO_T1', 43, 'GEO_T2')   # '+'
                def mas():
                    b.add(c['GEO_POS'], 1)
                self.si('GEO_T2', mas)
                self.leer_entero('GEO_POS', out_abs_nombre, 'GEO_T3',
                                 decimales=False)
                def ok():
                    self.poner(found_nombre, 1)
                self.si('GEO_T3', ok)
            self.si('GEO_T0', dentro)
        self.si('GEO_FOUND', hay)

    def leer_geometria(self, off_nombre):
        """Lee /MediaBox, /CropBox, /Rotate y /UserUnit heredados.

        Deja en MB0..MB3 (magnitud) y MB_S0..3 (signo) la caja efectiva
        CropBox∩MediaBox (o MediaBox si falta/está vacía), con las esquinas
        ordenadas, y en PWM/PHM su ancho y alto; todo en diezmilésimas de
        punto (UNIDAD_CAJA).  MROT = rotación normalizada 0..3 (cuartos de
        vuelta horarios) y MUU = UserUnit (no altera el ajuste a píxel).
        """
        b = self.b
        c = self.c
        self._leer_cajas(off_nombre)
        self.si_cero('MB_FOUND', self._caja_por_defecto)
        self._sesgar_caja('MB')
        # CropBox
        def intersecta():
            self._sesgar_caja('GC')
            # max(MB0, GC0), max(MB1, GC1), min(MB2, GC2), min(MB3, GC3)
            self.menor('MB0', 'GC0', 'GEO_T0')
            self.copiar('MB0', 'GEO_T4')
            self.si('GEO_T0', lambda: self.copiar('GC0', 'GEO_T4'))
            self.menor('MB1', 'GC1', 'GEO_T0')
            self.copiar('MB1', 'GEO_T5')
            self.si('GEO_T0', lambda: self.copiar('GC1', 'GEO_T5'))
            # min x1/y1: choose MB if MB<GC else GC
            self.menor('MB2', 'GC2', 'GEO_T0')
            self.copiar('GC2', 'GEO_T6')
            self.si('GEO_T0', lambda: self.copiar('MB2', 'GEO_T6'))
            self.menor('MB3', 'GC3', 'GEO_T0')
            self.copiar('GC3', 'GEO_T7')
            self.si('GEO_T0', lambda: self.copiar('MB3', 'GEO_T7'))
            # valid: T4<T6 and T5<T7
            self.menor('GEO_T4', 'GEO_T6', 'GEO_T0')
            self.menor('GEO_T5', 'GEO_T7', 'GEO_T1')
            self.y('GEO_T0', 'GEO_T1', 'GEO_T2')
            def aplica():
                self.copiar('GEO_T4', 'MB0')
                self.copiar('GEO_T5', 'MB1')
                self.copiar('GEO_T6', 'MB2')
                self.copiar('GEO_T7', 'MB3')
            self.si('GEO_T2', aplica)
        self.si('GC_FOUND', intersecta)
        self.copiar('MB2', 'PWM')
        self.restar('PWM', 'MB0')
        self.copiar('MB3', 'PHM')
        self.restar('PHM', 'MB1')
        for i in range(4):
            self._quitar_sesgo('MB%d' % i, 'MB_S%d' % i)
        # Rotate
        self.poner('MROT', 0)
        self._leer_entero_heredado(off_nombre, b'/Rotate', 'MROT_RAW',
                                   'GC_T4', 'GEO_FOUND')
        def hay_rot():
            # limitar a <4096 y calcular cuartos de vuelta
            self.menor('MROT_RAW', 'C4096', 'GEO_T0')
            self.poner('GC_T0', 0)
            def copia_raw():
                self.copiar('MROT_RAW', 'GC_T0')
            self.si('GEO_T0', copia_raw)
            self.poner('GC_T1', 90)
            self.poner('GC_T2', 0)
            b.set(c['GC_T3'], 1)
            def paso():
                b.clear(c['GC_T3'])
                # GC_T4 guarda el signo de /Rotate: no se toca aquí
                self.menor('GC_T0', 'GC_T1', 'GC_T7')
                self.no('GC_T7', 'GC_T5')
                def resta():
                    self.restar('GC_T0', 'GC_T1')
                    b.add(c['GC_T2'], 1)
                    self.igual('GC_T2', 4, 'GC_T6')
                    def wrap(): b.clear(c['GC_T2'])
                    self.si('GC_T6', wrap)
                    b.set(c['GC_T3'], 1)
                self.si('GC_T5', resta)
            b.while_(c['GC_T3'], paso)
            # si signo negativo y q != 0: q = 4 - q
            self.igual('GC_T4', 1, 'FT_F1')
            self.es_cero('GC_T2', 'FT_F2')
            self.no('FT_F2', 'FT_F3')
            self.y('FT_F1', 'FT_F3', 'FT_F4')
            def neg():
                self.poner('GC_T5', 4)
                b.set(c['GC_T6'], 1)
                def paso2():
                    b.clear(c['GC_T6'])
                    self.menor('C0', 'GC_T2', 'GC_T7')
                    def dentro():
                        b.sub(c['GC_T5'], 1)
                        b.sub(c['GC_T2'], 1)
                        b.set(c['GC_T6'], 1)
                    self.si('GC_T7', dentro)
                b.while_(c['GC_T6'], paso2)
                self.copiar('GC_T5', 'GC_T2')
            self.si('FT_F4', neg)
            self.copiar('GC_T2', 'MROT')
        self.si('GEO_FOUND', hay_rot)
        # UserUnit (solo se valida/lee; el ajuste a LADO lo cancela)
        self.poner('MUU', 1)
        self._leer_entero_heredado(off_nombre, b'/UserUnit', 'MUU',
                                   'GC_T4', 'GEO_FOUND')
        self.es_cero('MUU', 'FT_F1')
        def mal_uu():
            self.poner('MUU', 1)
        self.si('FT_F1', mal_uu)

    def fallo_pagina(self):
        b = self.b
        c = self.c
        self.poner('BLANCA', 1)
        self.poner('OK', 0)
        self._caja_por_defecto()
        b.clear(c['RUN'])
        b.clear(c['OUT'])
        b.clear(c['K_KIDS'])

    def recorrer_paginas(self):
        b = self.b
        c = self.c
        self.poner('INHF', 0)
        self.poner('BLANCA', 0)
        self.poner('OK', 0)
        self.poner('PAGEFOUND', 0)
        self.poner('LK_VALE', 0)
        if self.hojas is not None:
            self._asegurar_celdas(
                'HO_NIV', 'HO_UL', 'HO_GO', 'HO_N', 'HO_A', 'HO_B', 'HO_X',
                'HO_F', *('HO_R%d' % k for k in range(len(hojas.HEREDA))))
            self.poner('HO_NIV', 0)
            self.poner('HO_UL', 0)
        def fracaso():
            self.fallo_pagina()
        self.buscar_off('ROOT', 'OFF', 'OKOFF')
        def raiz_ok():
            self.scan_key_dict('OFF', b'/Pages', 'TN_POS', 'TN_FOUND')
            def hay_pages():
                self.leer_entero('TN_POS', 'PAGES', 'R_OK1')    # ídem
                def pages_ok():
                    # Modo consulta (PAGINA == 0): solo /Count del nodo raíz
                    # /Pages (o 1 si el nodo raíz es /Page), sin recorrer el
                    # árbol ni extraer contenido. Funciona igual con xref
                    # clásica, xref stream y object streams (buscar_off).
                    def contar():
                        self.buscar_off('PAGES', 'NP_OFF', 'NP_OK')
                        def hay_off():
                            self.tipo_por_offset('NP_OFF', 'NP_TYPE')
                            self.igual('NP_TYPE', 2, 'NP_F1')
                            def es_pages():
                                self.scan_key_dict('NP_OFF', b'/Count',
                                                   'NP_POS', 'NP_FOUND')
                                def hay_cnt():
                                    self.leer_entero('NP_POS', 'NPAGES', 'NP_OK2')
                                self.si('NP_FOUND', hay_cnt)
                            self.si('NP_F1', es_pages)
                            self.igual('NP_TYPE', 1, 'NP_F2')
                            def es_page():
                                self.poner('NPAGES', 1)
                            self.si('NP_F2', es_page)
                        self.si('NP_OK', hay_off)
                    self.si('CONSULTA', contar)
                    def normal():
                        self.copiar('PAGES', 'CUR')
                        b.clear(c['TARGET'])
                        b.clear(c['T4'])
                        b.copy(self.pagina, c['TARGET'], c['T4'])
                        b.clear(c['T4'])
                        self.ciclo_empieza('CA')
                        b.set(c['OUT'], 1)
                        b.set(c['RUN'], 1)
                        def paso():
                            self.poner('RUN', 1)
                            if self.hojas is not None:
                                b.add(c['HO_NIV'], 1)
                                self.menor('HO_NIV', 'C9', 'F1')
                                self.si_cero('F1', self._baja_de_golpe)
                            self.ciclo_paso('CA', 'CUR', 'F1')
                            def agota():
                                self.fallo_pagina()
                            self.si('F1', agota)
                            self.si('RUN', lambda: (self.buscar_off('CUR', 'OFF', 'OKOFF')))
                            self.es_cero('OKOFF', 'F1')
                            def no_off():
                                self.fallo_pagina()
                            self.si('F1', no_off)
                            self.si('RUN', lambda: (self.leer_geometria('OFF'),
                                                    self.tipo_por_offset('OFF', 'TYPE')))
                            self.si('RUN', self.paso_pagina)
                        b.while_(c['OUT'], paso)
                        if self.hojas is not None:
                            self.menor('C8', 'HO_NIV', 'F1')
                            self.si('F1', lambda: self.hojas.corre('limpia'))
                    self.si_cero('CONSULTA', normal)
                self.si('R_OK1', pages_ok)
            self.si('TN_FOUND', hay_pages)
        self.si('OKOFF', raiz_ok)
        self.es_cero('OKOFF', 'F1')
        self.es_cero('RUN', 'F2')

    def _baja_de_golpe(self):
        """CUR y TARGET, todo lo abajo que se pueda llegar con hojas.py"""
        b, c, ho = self.b, self.c, self.hojas

        def lleva(de, a):
            b.clear(ho.celda(a))
            b.copy(c[de], ho.celda(a), c['T4'])

        def trae(de, a):
            b.clear(c[a])
            b.copy(ho.celda(de), c[a], c['T4'])

        def abre():
            trae('N', 'HO_N')
            self.consultar_xref('HO_N')
            self.menor('C2', 'BO_T', 'F1')

            def flujo():
                # Buscarlo lo deja descomprimido; con la lista de copias
                # vacía y sin sitio, no mira en ella ni la toca.
                self.copiar('AUX_REL', 'HO_A')
                self.copiar('C_AUXOS', 'HO_B')
                self.poner('AUX_REL', 0)
                self.poner('C_AUXOS', 0)
                self.buscar_off('HO_N', 'HO_X', 'HO_F')
                self.copiar('HO_A', 'AUX_REL')
                self.copiar('HO_B', 'C_AUXOS')

                def apunta():
                    for de, a in (('OS_NUM', 'NS'), ('OS_CN', 'CN'),
                                  ('OS_CFIRST', 'CF'), ('OS_CLEN', 'CL')):
                        lleva(de, a)
                    ho.corre('apunta')
                self.igual_celdas('OS_CNUM', 'OS_NUM', 'F1')
                self.y('F1', 'OS_CACHED', 'F2')
                self.si('F2', apunta)
            self.si('F1', flujo)
            lleva('HO_N', 'N')
            ho.corre('marca')

        def baja():
            lleva('CUR', 'CU')
            lleva('TARGET', 'TA')
            self.igual('HO_NIV', 9, 'F1')
            self.si('F1', lambda: ho.corre('prepara'))
            ho.corre('empieza')
            self.poner('HO_GO', 1)

            def tanda():
                ho.corre('baja')
                trae('PI', 'HO_GO')
                self.si('HO_GO', abre)
            b.while_(c['HO_GO'], tanda)
            for de, a in (('CU', 'CUR'), ('TA', 'TARGET'), ('UL', 'HO_N'),
                          ('CI', 'HO_GO')):
                trae(de, a)

            def avanzo():
                self.copiar('HO_N', 'HO_UL')
                for k in range(len(hojas.HEREDA)):
                    trae('R%d' % k, 'HO_R%d' % k)
            self.si('HO_N', avanzo)
            self.si('HO_GO', self.fallo_pagina)
            self.poner('HO_GO', 0)
        self.menor('CUR', 'C_OTMAX', 'F1')
        self.si('F1', baja)

    def _salta_padres(self, nombre, clave):
        """Si es el último nodo por el que bajó hojas.py, pasa a ser el que
        trae la clave, o uno de más arriba"""
        if self.hojas is None:
            return
        de = 'HO_R%d' % hojas.HEREDA.index(clave[1:])
        self._asegurar_celdas('HO_UL', de, 'HO_F')
        self.igual_celdas(nombre, 'HO_UL', 'HO_F')
        self.si('HO_F', lambda: self.copiar(de, nombre))

    def paso_pagina(self):
        b = self.b
        c = self.c
        def es_pagina():
            self.igual('TYPE', 1, 'F1')
            def rama():
                self.igual('TARGET', 1, 'F2')
                def ultima():
                    self.copiar('OFF', 'PAGEOFF')
                    self.poner('PAGEFOUND', 1)
                    self.poner('LK_VALE', 1)
                    b.clear(c['OUT'])
                self.si('F2', ultima)
                self.no('F2', 'F3')
                def falla():
                    self.fallo_pagina()
                self.si('F3', falla)
            self.si('F1', rama)
        def es_pages():
            self.igual('TYPE', 2, 'F1')
            def rama():
                self.saltar_ws('OFF')
                self.scan_key_dict('OFF', b'/Kids', 'K_POS', 'K_FOUND')
                def hay_kids():
                    self.saltar_ws('K_POS')
                    self.resolver_ref_en('K_POS')
                    self.leer_pdf('K_POS', 'K_C')
                    self.igual('K_C', 91, 'K_F1')
                    def corchete():
                        b.add(c['K_POS'], 1)
                        b.set(c['K_KIDS'], 1)
                        b.clear(c['K_CNT'])
                        b.clear(c['K_VIS'])
                        self._asegurar_celdas('K_SAB', 'K_PROB', 'K_TODAS', 'K_N',
                                              'K_Q', 'K_RR', 'K_GO')
                        self.poner('K_PROB', 0)
                        self.poner('K_TODAS', 0)
                        def bucle():
                            self.saltar_ws('K_POS')
                            self.leer_pdf('K_POS', 'K_C')
                            self.igual('K_C', 93, 'K_F2')
                            def fin():
                                self.fallo_pagina()
                            self.si('K_F2', fin)
                            self.no('K_F2', 'K_F3')
                            def no_fin():
                                self.parsear_ref('K_POS', 'K_REF', 'K_OK')
                                self.es_cero('K_OK', 'F1')
                                def mal1():
                                    self.fallo_pagina()
                                self.si('F1', mal1)
                                self.no('F1', 'F2')
                                def ref_ok():
                                    self._mira_hermana()

                                    def nueva():
                                        self.buscar_off('K_REF', 'K_KIDOFF', 'K_OK2')
                                        self.si('K_OK2', lambda: self.tipo_por_offset('K_KIDOFF', 'K_TYPE'))
                                    self.si_cero('K_SAB', nueva)
                                    self.si('K_OK2', self.procesar_kid)
                                self.si('F2', ref_ok)
                            self.si('K_F3', no_fin)
                        b.while_(c['K_KIDS'], bucle)
                    self.si('K_F1', corchete)
                    self.poner('K_KIDS', 0)
                    self.no('K_F1', 'F1')
                    def sin_corchete():
                        self.fallo_pagina()
                    self.si('F1', sin_corchete)
                self.si('K_FOUND', hay_kids)
                self.es_cero('K_FOUND', 'F1')
                def sin_kids():
                    self.fallo_pagina()
                self.si('F1', sin_kids)
            self.si('F1', rama)
        es_pagina()
        self.si('RUN', es_pages)

    def _apunta_hermana(self, valor):
        """Lo que vale K_REF: 1 es una página; si no, /Count + 2"""
        if self.hojas is not None:
            for de, a in (('K_REF', 'N'), (valor, 'X')):
                self.b.clear(self.hojas.celda(a))
                self.b.copy(self.c[de], self.hojas.celda(a), self.c['T4'])
            self.hojas.corre('aprende')

    def _mira_hermana(self):
        """Para pasar de largo no hace falta leer otra vez cada hijo.

        K_SAB = lo apuntado de K_REF, que pone también K_TYPE, K_CNT y K_OK2.
        Y si al nodo le salen tantos hijos como dice su /Count, son páginas.
        """
        b, c, ho = self.b, self.c, self.hojas
        self.poner('K_SAB', 0)
        if ho is None:
            return

        def sabe(nombre):
            b.clear(ho.celda('N'))
            b.copy(c[nombre], ho.celda('N'), c['T4'])
            ho.corre('sabe')
            b.clear(c['K_SAB'])
            b.copy(ho.celda('X'), c['K_SAB'], c['T4'])
        sabe('K_REF')

        def cuenta():
            self.poner('K_PROB', 1)
            sabe('CUR')
            self.copiar('K_VIS', 'K_N')
            b.add(c['K_N'], 3)          # con este, y el 2 de lo apuntado
            self.copiar('K_POS', 'K_Q')
            self.copiar('K_SAB', 'K_GO')

            def otro():
                self.parsear_ref('K_Q', 'K_RR', 'K_GO')
                self.si('K_GO', lambda: b.add(c['K_N'], 1))
                self.menor('K_SAB', 'K_N', 'F3')
                self.si('F3', lambda: self.poner('K_GO', 0))
            b.while_(c['K_GO'], otro)
            self.igual_celdas('K_N', 'K_SAB', 'K_TODAS')
            self.poner('K_SAB', 0)

        def no_se_sabe():
            self.igual('TARGET', 1, 'F2')

            def de_paso():
                self.si_cero('K_PROB', cuenta)

                def son():
                    self.poner('K_SAB', 1)
                    self._apunta_hermana('K_SAB')
                self.si('K_TODAS', son)
            self.si_cero('F2', de_paso)
        self.si_cero('K_SAB', no_se_sabe)

        def sabido():
            self.poner('K_OK2', 1)
            self.poner('K_TYPE', 1)
            self.igual('K_SAB', 1, 'F2')

            def nodo():
                self.poner('K_TYPE', 2)
                self.copiar('K_SAB', 'K_CNT')
                b.sub(c['K_CNT'], 2)
            self.si_cero('F2', nodo)
        self.si('K_SAB', sabido)

    def procesar_kid(self):
        b = self.b
        c = self.c

        def nueva_pagina():
            self.igual('K_TYPE', 1, 'F1')
            self.si('F1', lambda: self._apunta_hermana('K_TYPE'))
        self.si_cero('K_SAB', nueva_pagina)
        def de_pagina():
            self.igual('K_TYPE', 1, 'F1')
            def rama():
                self.igual('TARGET', 1, 'F2')
                def elige():
                    self.copiar('K_REF', 'CUR')
                    b.clear(c['K_KIDS'])
                self.si('F2', elige)
                self.no('F2', 'F3')
                def resta_uno():
                    self.restar('TARGET', 'POS') if False else None
                    b.sub(c['TARGET'], 1)
                self.si('F3', resta_uno)
            self.si('F1', rama)
        def de_paginas():
            self.igual('K_TYPE', 2, 'F1')
            def no_ciclo():
                # Un /Kids que se apunta a si mismo se salta: la
                # página puede ser otro hijo.
                self.igual_celdas('K_REF', 'CUR', 'K_F7')
                self.si_cero('K_F7', self.compara_cnt)

            def rama():
                self.scan_key_dict('K_KIDOFF', b'/Count', 'K_CN_POS', 'K_CN_FOUND')
                self.poner('K_CNT', 0)
                def hay_cnt():
                    self.leer_entero('K_CN_POS', 'K_CNT', 'K_OK3')
                    self.es_cero('K_OK3', 'F2')
                    def mal():
                        self.fallo_pagina()
                    self.si('F2', mal)

                    def vale():
                        self.copiar('K_CNT', 'K_N')
                        b.add(c['K_N'], 2)
                        self._apunta_hermana('K_N')
                        no_ciclo()
                    self.si('K_OK3', vale)
                self.si('K_CN_FOUND', hay_cnt)
                self.es_cero('K_CN_FOUND', 'F1')
                def sin_cnt():
                    # Sin /Count se baja: la página puede estar ahí.
                    self.copiar('TARGET', 'K_CNT')
                    self.compara_cnt()
                self.si('F1', sin_cnt)
            self.si('F1', lambda: self.si('K_SAB', no_ciclo))
            self.si_cero('K_SAB', lambda: self.si('F1', rama))
        def otro():
            self.igual('K_TYPE', 1, 'F1')
            self.igual('K_TYPE', 2, 'F2')
            self.o('F1', 'F2', 'F3')
            self.no('F3', 'F4')
            self.si('F4', self.fallo_pagina)
        de_pagina()
        self.si('RUN', de_paginas)
        self.si('RUN', otro)

        # K_CNT guarda el /Count del hijo /Pages actual; el numero de hijos
        # examinados en este /Kids va en K_VIS (antes se mezclaban y un
        # /Count >= 1024 disparaba el tope de hijos).
        b.add(c['K_VIS'], 1)
        self.menor('K_VIS', 'C1024', 'F1')
        self.no('F1', 'F2')
        def excede_kids():
            self.fallo_pagina()
        self.si('F2', excede_kids)

    def compara_cnt(self):
        b = self.b
        c = self.c
        self.menor('K_CNT', 'TARGET', 'F1')
        self.no('F1', 'F2')
        def desciende():
            self.copiar('K_REF', 'CUR')
            b.clear(c['K_KIDS'])
        self.si('F2', desciende)
        self.si('F1', lambda: self.restar('TARGET', 'K_CNT'))

    # ------------------------------------------------------------------
    # v0.14: nombres con hash, recursos heredados, /XObject y Form XObjects
    # ------------------------------------------------------------------
    def celdas_iguales(self, a_nombre, b_nombre, out_nombre):
        """out = 1 si las celdas a y b contienen el mismo valor."""
        c = self.c
        if indice.igual(self.b, c[a_nombre], c[b_nombre], c[out_nombre],
                        c['T6'], c['T7']):
            return
        self.poner('FORM_TMP', 0)
        self.copiar(a_nombre, 'FORM_TMP')
        self.restar('FORM_TMP', b_nombre)
        self.es_cero('FORM_TMP', out_nombre)

    def _es_delim(self, byte_nombre, out_nombre):
        """out = 1 si el byte es espacio o delimitador PDF."""
        b = self.b
        c = self.c
        b.clear(c['X_DELIM'])
        b.clear(c['X_FLAG'])
        self.menor(byte_nombre, 'C33', 'X_FLAG')
        b.copy(c['X_FLAG'], c['X_DELIM'], c['T4'])
        for v in (32, 40, 41, 47, 60, 62, 91, 93, 123, 125, 37):
            self.igual(byte_nombre, v, 'X_FLAG')
            b.clear(c['X_TMP'])
            b.copy(c['X_FLAG'], c['X_TMP'], c['T4'])
            b.copy(c['X_TMP'], c['X_DELIM'], c['T4'])
        if out_nombre != 'X_DELIM':
            b.clear(c[out_nombre])
            b.copy(c['X_DELIM'], c[out_nombre], c['T4'])
            b.clear(c['X_DELIM'])
        b.clear(c['X_FLAG'])
        b.clear(c['X_TMP'])

    def _hash_paso(self, hash_nombre, acc_nombre, tmp_nombre, ch_nombre):
        """hash = (hash * 257 + ch) mod 2^64: ver color_pdf.resumen_nombre."""
        b = self.b
        c = self.c
        b.clear(c[acc_nombre])
        for _ in range(16):
            b.copy(c[hash_nombre], c[acc_nombre], c[tmp_nombre])
        for _ in range(16):
            b.copy(c[acc_nombre], c[hash_nombre], c[tmp_nombre])
        b.copy(c[ch_nombre], c[hash_nombre], c[tmp_nombre])
        b.clear(c[acc_nombre])

    def _almohadilla(self, ch, resumen, largo):
        """Antes de sumar `ch` a un nombre: si acaba un #xx, lo que valía el
        resumen antes de la almohadilla y el octeto que dice (7.3.5)."""
        b, c = self.b, self.c
        self._asegurar_celdas('AL_EST', 'AL_ANT', 'AL_X', 'AL_V', 'AL_F',
                              'AL_G', 'AL_K')
        self.es_cero(largo, 'AL_F')
        self.si('AL_F', lambda: self.poner('AL_EST', 0))

        def cifra():
            self.poner('AL_G', 0)
            for desde, hasta, vale in ((48, 58, 0), (65, 71, 10), (97, 103, 10)):
                self.copiar(ch, 'AL_V')
                b.sub(c['AL_V'], desde)
                self.poner('AL_K', hasta - desde)
                self.menor('AL_V', 'AL_K', 'AL_F')
                self.si('AL_F', lambda vale=vale: (
                    self.copiar('AL_V', 'AL_K'), b.add(c['AL_K'], vale),
                    self.copiar('AL_K', 'AL_OK'), self.poner('AL_G', 1)))
            self.igual('AL_EST', 2, 'AL_F')

            def primera():
                self.poner('AL_X', 0)
                for _ in range(16):
                    self.sumar('AL_OK', 'AL_X')
                self.poner('AL_EST', 2)

            def segunda():
                self.copiar('AL_ANT', resumen)
                self.copiar('AL_X', ch)
                self.sumar('AL_OK', ch)
                b.sub(c[largo], 2)
                self.poner('AL_EST', 0)
            self.si_cero('AL_G', lambda: self.poner('AL_EST', 0))
            self.si('AL_G', lambda: (self.si('AL_F', segunda),
                                     self.si_cero('AL_F', primera)))
        self._asegurar_celdas('AL_OK', 'AL_E')
        self.copiar('AL_EST', 'AL_E')
        self.si('AL_E', cifra)
        self.igual(ch, 35, 'AL_F')
        self.es_cero('AL_E', 'AL_G')
        self.y('AL_F', 'AL_G', 'AL_K')
        self.si('AL_K', lambda: (self.copiar(resumen, 'AL_ANT'),
                                 self.poner('AL_EST', 1)))

    def paso_resumen(self, ch_nombre, hash_nombre):
        """Como _hash_paso, con las temporales de los recursos."""
        self.b.clear(self.c['RT_C0'])
        self._hash_paso(hash_nombre, 'RT_TMP', 'RT_C0', ch_nombre)

    def emitir_nombre_reset(self):
        """Empieza un nombre PDF (tras '/'): limpia su longitud y hash."""
        self.poner('NAME_ACT', 1)
        self.poner('NAME_LEN', 0)
        self.poner('NAME_HASH', 0)
        self.poner('NAME_ACC', 0)

    def emitir_nombre_byte(self, ch_nombre):
        """Procesa un byte del contenido dentro de un posible nombre /... .
        Al encontrar delimitador cierra el nombre y conserva NAME_LEN/HASH."""
        b = self.b
        c = self.c
        # flag = NAME_ACT; b.if_ consume la celda, asi que copiamos.
        b.clear(c['X_FLAG'])
        b.copy(c['NAME_ACT'], c['X_FLAG'], c['T4'])
        def activo():
            self._es_delim(ch_nombre, 'X_DELIM')
            b.clear(c['X_TMP'])
            b.copy(c['X_DELIM'], c['X_TMP'], c['T4'])
            def delimita():
                b.clear(c['NAME_ACT'])
            def no_delimita():
                # limitar a 255 caracteres
                self.menor('NAME_LEN', 'C256', 'X_OK')
                b.clear(c['X_TMP'])
                b.copy(c['X_OK'], c['X_TMP'], c['T4'])
                def anade():
                    self._almohadilla(ch_nombre, 'NAME_HASH', 'NAME_LEN')
                    self._hash_paso('NAME_HASH', 'NAME_ACC', 'NAME_TMP', ch_nombre)
                    b.add(c['NAME_LEN'], 1)
                b.if_(c['X_TMP'], anade)
            b.if_(c['X_TMP'], delimita)
            b.clear(c['X_TMP'])
            b.not_(c['X_DELIM'], c['X_OK'], c['T4'])
            b.copy(c['X_OK'], c['X_TMP'], c['T4'])
            b.if_(c['X_TMP'], no_delimita)
        b.if_(c['X_FLAG'], activo)

    def consumir_nombre_sin_slash(self, pos_nombre, out_len, out_hash, ok_nombre):
        """Lee un nombre desde pos (ya pasado el '/') hasta un delimitador."""
        b = self.b
        c = self.c
        self.poner(out_len, 0)
        self.poner(out_hash, 0)
        self.poner(ok_nombre, 0)
        b.set(c['X_SCAN'], 1)
        def cuerpo():
            b.clear(c['X_SCAN'])
            self.menor(pos_nombre, 'LEN', 'X_POSOK')
            def dentro():
                self.leer_pdf(pos_nombre, 'X_C')
                self._es_delim('X_C', 'X_DELIM')
                b.clear(c['X_FLAG'])
                b.copy(c['X_DELIM'], c['X_FLAG'], c['T4'])
                b.clear(c['X_TMP'])
                b.not_(c['X_DELIM'], c['X_OK'], c['T4'])
                b.copy(c['X_OK'], c['X_TMP'], c['T4'])
                def seguir():
                    # tope de 255 caracteres.  La condicion del if_ va en
                    # X_FLAG: X_TMP es el temporal de _hash_paso y no puede
                    # estar a 1 mientras se ejecuta el cuerpo.
                    self.menor(out_len, 'C256', 'X_OK')
                    b.clear(c['X_TMP'])
                    b.clear(c['X_FLAG'])
                    b.copy(c['X_OK'], c['X_FLAG'], c['T4'])
                    def paso():
                        b.clear(c['X_TMP'])
                        self._almohadilla('X_C', out_hash, out_len)
                        self._hash_paso(out_hash, 'X_ACC', 'X_TMP', 'X_C')
                        b.add(c[out_len], 1)
                        b.add(c[pos_nombre], 1)
                        b.set(c['X_SCAN'], 1)
                    b.if_(c['X_FLAG'], paso)
                b.if_(c['X_TMP'], seguir)
                b.clear(c['X_TMP'])
            self.si('X_POSOK', dentro)
        b.while_(c['X_SCAN'], cuerpo)
        # ok = (0 < out_len < 256)
        self.menor('CI0', out_len, 'F1') if False else None
        self.es_cero(out_len, 'F1')
        b.clear(c['X_TMP'])
        b.copy(c['F1'], c['X_TMP'], c['T4'])
        def hay():
            self.menor(out_len, 'C256', 'X_OK')
            if ok_nombre != 'X_OK':
                b.copy(c['X_OK'], c[ok_nombre], c['T4'])
        b.clear(c['X_TMP'])
        b.not_(c['F1'], c['X_OK'], c['T4'])
        b.copy(c['X_OK'], c['X_TMP'], c['T4'])
        b.if_(c['X_TMP'], hay)
        for n in ('X_ACC', 'X_TMP', 'X_FLAG', 'X_DELIM', 'X_OK', 'F1'):
            if n != ok_nombre:
                b.clear(c[n])

    def buscar_nombre_ref(self, start_nombre, out_obj_nombre, ok_nombre,
                          fin_nombre='LEN'):
        """Busca `/Nombre N 0 R` en el diccionario desde start_nombre.

        Compara longitud y resumen del nombre con NAME_LEN/NAME_HASH
        (capturados por lector.py al leer el operando de `Do`).  Recorre como
        mucho NOMBRES_MAX bytes, sin pasar de `fin_nombre`.

        Si el diccionario es largo y es el de la última vez, empieza por donde
        se quedó: los nombres suelen pedirse en el orden en que están.  Al
        llegar a su `>>` vuelve al principio.
        """
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.poner(out_obj_nombre, 0)
        self.copiar(start_nombre, 'X_POS')
        self.poner('X_MAX', NOMBRES_MAX)
        self.poner('X_CNT', 0)
        self._asegurar_celdas('BR_DIC', 'BR_SIG', 'BR_SALTA', 'BR_F')
        self.poner('BR_SALTA', 0)

        def el_mismo():
            # lo descomprimido (de LENR en adelante) cambia de una vez a otra
            self.menor(start_nombre, 'LENR', 'X_FLAG')

            def del_fichero():
                self.poner('X_TMP', 4096)
                self.sumar(start_nombre, 'X_TMP')
                self.menor('X_TMP', 'BR_SIG', 'BR_SALTA')
            self.si('X_FLAG', del_fichero)
        if fin_nombre == 'LEN':
            self.celdas_iguales('BR_DIC', start_nombre, 'BR_F')
            self.si('BR_F', el_mismo)
            self.si('BR_SALTA', lambda: self.copiar('BR_SIG', 'X_POS'))

        def desde_el_principio():
            self.poner('BR_SALTA', 0)
            self.copiar(start_nombre, 'X_POS')
            self.poner('X_CNT', 0)
        b.set(c['X_SCAN'], 1)
        def cuerpo():
            b.clear(c['X_SCAN'])
            self.menor('X_CNT', 'X_MAX', 'X_OK')
            self.menor('X_POS', fin_nombre, 'X_POSOK')
            self.y('X_OK', 'X_POSOK', 'X_LIM')
            self.copiar('X_LIM', 'X_OK')
            b.clear(c['X_TMP'])
            b.copy(c['X_OK'], c['X_TMP'], c['T4'])
            def dentro():
                self.leer_pdf('X_POS', 'X_C')
                b.add(c['X_POS'], 1)
                b.add(c['X_CNT'], 1)
                if fin_nombre == 'LEN':
                    self.igual('X_C', 62, 'BR_F')
                    self.y('BR_F', 'BR_SALTA', 'X_FLAG')
                    self.si('X_FLAG', desde_el_principio)
                self.igual('X_C', 47, 'X_FLAG')
                b.clear(c['X_TMP'])
                b.copy(c['X_FLAG'], c['X_TMP'], c['T4'])
                def barra():
                    # X_POS ya apunta al primer byte tras la '/' (se sumo
                    # 1 al leer el byte 47); consumir_nombre_sin_slash no
                    # espera la barra.
                    self.consumir_nombre_sin_slash('X_POS', 'X_LEN', 'X_HASH', 'X_OK')
                    def mira():
                        b.clear(c['X_OK'])
                        self.celdas_iguales('X_LEN', 'NAME_LEN', 'X_OK')
                        def coincide_len():
                            b.clear(c['X_TMP'])
                            self.celdas_iguales('X_HASH', 'NAME_HASH', 'X_TMP')
                            def coincide_hash():
                                self.saltar_ws('X_POS')
                                self.parsear_ref('X_POS', 'DO_N', 'DO_OK')
                                def ref_ok():
                                    self.buscar_off('DO_N', out_obj_nombre, 'X_FLAG')
                                    def hay():
                                        self.poner(ok_nombre, 1)
                                        if fin_nombre == 'LEN':
                                            self.copiar(start_nombre, 'BR_DIC')
                                            self.copiar('X_POS', 'BR_SIG')
                                        b.clear(c['X_SCAN'])
                                    b.if_(c['X_FLAG'], hay)
                                b.if_(c['DO_OK'], ref_ok)
                            b.if_(c['X_TMP'], coincide_hash)
                        b.if_(c['X_OK'], coincide_len)
                    b.if_(c['X_OK'], mira)
                    b.set(c['X_SCAN'], 1)
                b.if_(c['X_TMP'], barra)
                # si ya encontro, no sigue
                b.clear(c['X_TMP'])
                b.copy(c[ok_nombre], c['X_TMP'], c['T4'])
                b.clear(c['X_TMP'])
                # no-op: el flag X_SCAN se respeta
                b.set(c['X_SCAN'], 1)
                b.clear(c['X_TMP'])
                b.copy(c[ok_nombre], c['X_TMP'], c['T4'])
                def para():
                    b.clear(c['X_SCAN'])
                b.if_(c['X_TMP'], para)
            b.if_(c['X_TMP'], dentro)
        b.while_(c['X_SCAN'], cuerpo)
        for n in ('X_OK', 'X_TMP', 'X_FLAG', 'X_SCAN'):
            b.clear(c[n])

    def resolver_valor_dict(self, pos_nombre, out_off_nombre, ok_nombre):
        """Resuelve un valor PDF que es `N 0 R` o un diccionario `<<...>>`.

        Deja en out_off_nombre el offset de objeto (xref) o la posicion del
        `<<` inline, y ok=1.  No acepta arrays ni otros tipos.
        """
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.poner(out_off_nombre, 0)
        self.saltar_ws(pos_nombre)
        self.leer_pdf(pos_nombre, 'DO_C')
        # en su propia celda: if_ la borra, y ok_nombre puede ser X_OK
        self._asegurar_celdas('VD_REF')
        self.es_digito('DO_C', 'VD_REF')
        def es_ref():
            self.parsear_ref(pos_nombre, 'DO_N', 'DO_OK')
            def okref():
                self.buscar_off('DO_N', out_off_nombre, ok_nombre)
            b.if_(c['DO_OK'], okref)
        b.if_(c['VD_REF'], es_ref)
        self.igual('DO_C', 60, 'F1')
        def inline():
            self.copiar(pos_nombre, out_off_nombre)
            self.poner(ok_nombre, 1)
        b.if_(c['F1'], inline)

    def emitir_resolver_recursos_pagina(self):
        """Localiza /Resources en la pagina o en sus /Parent heredados."""
        b = self.b
        c = self.c
        self.poner('RES_PAGE', 0)
        self.poner('RES_OK', 0)
        self.copiar('PAGEOFF', 'RES_OFF')
        self.poner('RES_DEPTH', 4096)
        self.poner('RES_LOOP', 1)
        def vuelta():
            b.clear(c['RES_LOOP'])
            self.scan_key_dict('RES_OFF', b'/Resources', 'RES_POS', 'RES_FOUND')
            # guardar el hallazgo en dos banderas porque if_ consume la suya
            b.clear(c['X_FLAG'])
            b.copy(c['RES_FOUND'], c['X_FLAG'], c['T4'])
            b.clear(c['X_OK'])
            b.copy(c['RES_FOUND'], c['X_OK'], c['T4'])
            def encontrado():
                self.saltar_ws('RES_POS')
                self.resolver_valor_dict('RES_POS', 'RES_PAGE', 'RES_OK')
                b.clear(c['RES_LOOP'])
            b.if_(c['X_FLAG'], encontrado)
            b.clear(c['X_TMP'])
            b.not_(c['X_OK'], c['X_TMP'], c['T4'])
            def no_encontrado():
                self.scan_key_dict('RES_OFF', b'/Parent', 'RES_POS', 'RES_FOUND')
                def hay_padre():
                    self.saltar_ws('RES_POS')
                    self.parsear_ref('RES_POS', 'DO_N', 'DO_OK')
                    def ref_ok():
                        self._salta_padres('DO_N', b'/Resources')
                        self.buscar_off('DO_N', 'X_POS', 'X_OK')
                        def off_ok():
                            self.copiar('X_POS', 'RES_OFF')
                            b.sub(c['RES_DEPTH'], 1)
                            self.es_cero('RES_DEPTH', 'F1')
                            b.clear(c['X_TMP'])
                            b.copy(c['F1'], c['X_TMP'], c['T4'])
                            def para():
                                b.clear(c['RES_LOOP'])
                            def sigue():
                                b.set(c['RES_LOOP'], 1)
                            b.if_(c['X_TMP'], para)
                            b.clear(c['X_TMP'])
                            b.not_(c['F1'], c['X_OK'], c['T4'])
                            b.copy(c['X_OK'], c['X_TMP'], c['T4'])
                            b.if_(c['X_TMP'], sigue)
                        b.if_(c['X_OK'], off_ok)
                    b.if_(c['DO_OK'], ref_ok)
                b.if_(c['RES_FOUND'], hay_padre)
            b.if_(c['X_TMP'], no_encontrado)
        b.while_(c['RES_LOOP'], vuelta)
        for n in ('RES_DEPTH', 'RES_FOUND', 'DO_OK', 'X_OK', 'X_TMP', 'F1'):
            b.clear(c[n])

    # ------------------------------------------------------------------
    # Extraccion runtime de /Resources: ExtGState, ColorSpace, Shading y
    # Pattern.  RT_NHASH/RT_NLEN son el resumen (color_pdf.resumen_nombre) y
    # la longitud del nombre buscado.  El módulo 251 solo queda para las
    # tablas de codificación de las fuentes.
    # ------------------------------------------------------------------
    def _hash_mod251_paso(self, ch_cell, h_cell):
        """h = (5*h + ch) mod 251 en celdas BF (h y ch se conservan)."""
        b = self.b
        c = self.c
        b.clear(c['RT_TMP'])
        for _ in range(5):
            b.copy(c[h_cell], c['RT_TMP'], c['RT_C0'])
        b.clear(c[h_cell])
        b.copy(c['RT_TMP'], c[h_cell], c['RT_C0'])
        b.clear(c['RT_TMP'])
        b.copy(c[ch_cell], c[h_cell], c['RT_C0'])
        c251 = c['RT_C251']
        for _ in range(6):
            self.menor(h_cell, 'RT_C251', 'RT_F1')
            self.es_cero('RT_F1', 'RT_F2')
            def resta():
                b.sub(c[h_cell], 251)
            self.si('RT_F2', resta)
        for n in ('RT_F1', 'RT_F2', 'RT_TMP', 'RT_C0'):
            b.clear(c[n]) if n != h_cell else None

    def consumir_nombre_mod251(self, pos_nombre, out_len, out_hash, ok_nombre,
                               paso_hash=None):
        """Lee un nombre PDF (pos tras '/') acumulando longitud y hash mod 251,
        o el que vaya calculando `paso_hash(byte, hash)`."""
        paso_hash = paso_hash or self._hash_mod251_paso
        b = self.b
        c = self.c
        self.poner(out_len, 0)
        self.poner(out_hash, 0)
        self.poner(ok_nombre, 0)
        b.set(c['X_SCAN'], 1)
        def cuerpo():
            b.clear(c['X_SCAN'])
            self.leer_pdf(pos_nombre, 'RT_C')
            self._es_delim('RT_C', 'RT_F1')
            self.no('RT_F1', 'RT_F2')
            def sigue():
                self.menor(out_len, 'C256', 'RT_F3')
                def paso():
                    if paso_hash == self.paso_resumen:
                        self._almohadilla('RT_C', out_hash, out_len)
                    paso_hash('RT_C', out_hash)
                    b.add(c[out_len], 1)
                    b.add(c[pos_nombre], 1)
                    b.set(c['X_SCAN'], 1)
                self.si('RT_F3', paso)
            self.si('RT_F2', sigue)
        b.while_(c['X_SCAN'], cuerpo)
        self.es_cero(out_len, 'RT_F1')
        self.no('RT_F1', 'RT_F2')
        self.menor(out_len, 'C256', 'RT_F3')
        self.y('RT_F2', 'RT_F3', ok_nombre)
        for n in ('RT_C', 'RT_F1', 'RT_F2', 'RT_F3', 'X_SCAN'):
            b.clear(c[n])

    def coincide_nombre(self, nombre, out_nombre):
        """out = 1 si el nombre buscado es `nombre`"""
        b = self.b
        c = self.c
        self.poner('RT_TMP', resumen_nombre(nombre))
        self.celdas_iguales('RT_NHASH', 'RT_TMP', out_nombre)
        b.clear(c['RT_TMP'])

    def resolver_objeto_pdf(self, pos_nombre, out_pos, out_kind, ok_nombre):
        """Resuelve un valor PDF en pos: ref `N G R` -> offset de objeto
        (kind=0) o token inline `/ [ < (` (kind=1).  No modifica la intencion
        del llamador salvo avanzar `pos_nombre` sobre blancos."""
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.poner(out_kind, 0)
        self.poner(out_pos, 0)
        self.saltar_ws(pos_nombre)
        self.copiar(pos_nombre, 'RT_TMP')
        self.parsear_ref('RT_TMP', 'DO_N', 'DO_OK')
        def ref_ok():
            self.buscar_off('DO_N', out_pos, 'X_FLAG')
            def hay():
                self.poner(ok_nombre, 1)
                self.poner(out_kind, 0)
            b.if_(c['X_FLAG'], hay)
        # self.si conserva DO_OK (b.if_ lo consume y hacia entrar siempre
        # por la rama inline, pisando la referencia resuelta).
        self.si('DO_OK', ref_ok)
        self.es_cero('DO_OK', 'F1')
        def inline():
            self.copiar(pos_nombre, out_pos)
            self.poner(ok_nombre, 1)
            self.poner(out_kind, 1)
        b.if_(c['F1'], inline)
        b.clear(c['RT_TMP'])

    def buscar_nombre_en_dict(self, start_nombre, out_pos, out_kind, ok_nombre):
        """Busca el nombre de RT_NHASH/RT_NLEN en el diccionario desde
        start_nombre y devuelve la posicion del valor (out_pos).

        Solo entre sus claves: ni valores ni diccionarios anidados, cuya
        huella puede coincidir (/Gc73 y el /Type de un estado gráfico), y sin
        pasar del `>>` que lo cierra.
        """
        b = self.b
        c = self.c
        # BN_ANT: 1 tras un `<` suelto, 2 tras un `>`; BN_VALOR: tras una clave
        self._asegurar_celdas('BN_NIVEL', 'BN_ANT', 'BN_VALOR', 'BN_F')
        for n in ('BN_NIVEL', 'BN_ANT', 'BN_VALOR'):
            self.poner(n, 0)
        self.poner(ok_nombre, 0)
        self.poner(out_pos, 0)
        self.poner(out_kind, 0)
        self.copiar(start_nombre, 'RT_POS')
        self.poner('RT_CNT', 0)
        self.poner('RT_MAX', NOMBRES_MAX)
        b.set(c['RT_FLAG'], 1)
        def cuerpo():
            b.clear(c['RT_FLAG'])
            self.menor('RT_CNT', 'RT_MAX', 'RT_F1')
            def dentro():
                self.leer_pdf('RT_POS', 'RT_C')
                b.add(c['RT_POS'], 1)
                b.add(c['RT_CNT'], 1)

                def baja():
                    b.sub(c['BN_NIVEL'], 1)
                    self.es_cero('BN_NIVEL', 'RT_F1')
                    b.if_(c['RT_F1'], lambda: self.copiar('RT_MAX', 'RT_CNT'))
                for ch, marca in ((60, 1), (62, 2)):
                    self.igual('RT_C', ch, 'RT_F2')

                    def es(marca=marca):
                        self.igual('BN_ANT', marca, 'RT_F3')
                        self.no('RT_F3', 'RT_F4')

                        def par():
                            self.poner('BN_ANT', 0)
                            if marca == 1:
                                b.add(c['BN_NIVEL'], 1)
                                self.poner('BN_VALOR', 0)
                            else:
                                baja()
                        b.if_(c['RT_F4'],
                              lambda: self.poner('BN_ANT', 2 + marca))
                        b.if_(c['RT_F3'], par)
                    b.if_(c['RT_F2'], es)
                # 3 y 4 son 1 y 2 recién puestos; lo demás borra la marca
                self.copiar('BN_ANT', 'BN_F')
                self.poner('BN_ANT', 0)
                for v in (3, 4):
                    self.igual('BN_F', v, 'RT_F2')
                    b.if_(c['RT_F2'], lambda v=v: self.poner('BN_ANT', v - 2))
                self.igual('RT_C', 91, 'RT_F2')
                b.if_(c['RT_F2'], lambda: b.add(c['BN_NIVEL'], 1))
                self.igual('RT_C', 93, 'RT_F2')
                b.if_(c['RT_F2'], lambda: b.sub(c['BN_NIVEL'], 1))
                self.igual('RT_C', 47, 'RT_F2')
                # un valor que no es un nombre también acaba el turno del valor
                self.menor('RT_C', 'C33', 'RT_F3')
                b.clear(c['T4'])
                b.copy(c['RT_F2'], c['RT_F3'], c['T4'])
                self.es_cero('RT_F3', 'RT_F4')
                b.if_(c['RT_F4'], lambda: self.poner('BN_VALOR', 0))
                b.clear(c['RT_F3'])

                def barra():
                    # RT_POS ya quedo tras la barra; el resultado de consumir
                    # el nombre no debe compartir celda con ok_nombre (que
                    # significa "encontrado el nombre buscado").
                    self.consumir_nombre_mod251('RT_POS', 'RT_LEN', 'RT_HASH',
                                                'RT_OK2', self.paso_resumen)
                    # una clave es un nombre del primer nivel que no es valor
                    self.igual('BN_NIVEL', 1, 'RT_F3')
                    self.es_cero('BN_VALOR', 'RT_F4')
                    self.y('RT_F3', 'RT_F4', 'BN_F')
                    self.copiar('BN_F', 'BN_VALOR')
                    self.celdas_iguales('RT_LEN', 'RT_NLEN', 'RT_F4')
                    self.y('BN_F', 'RT_F4', 'RT_F3')
                    def len_ok():
                        b.clear(c['RT_F4'])
                        self.celdas_iguales('RT_HASH', 'RT_NHASH', 'RT_F4')
                        def hash_ok():
                            self.saltar_ws('RT_POS')
                            self.copiar('RT_POS', out_pos)
                            self.poner(ok_nombre, 1)
                            self.poner(out_kind, 1)
                            b.clear(c['RT_FLAG'])
                        b.if_(c['RT_F4'], hash_ok)
                    b.if_(c['RT_F3'], len_ok)
                    self.es_cero(ok_nombre, 'RT_F1')
                    def sigue():
                        b.set(c['RT_FLAG'], 1)
                    b.if_(c['RT_F1'], sigue)
                b.if_(c['RT_F2'], barra)
                self.es_cero(ok_nombre, 'RT_F1')
                def sigue2():
                    b.set(c['RT_FLAG'], 1)
                b.if_(c['RT_F1'], sigue2)
            b.if_(c['RT_F1'], dentro)
        b.while_(c['RT_FLAG'], cuerpo)
        for n in ('RT_CNT', 'RT_MAX', 'RT_FLAG', 'RT_C', 'RT_F1', 'RT_F2',
                  'RT_F3', 'RT_F4', 'RT_LEN', 'RT_HASH', 'RT_OK', 'RT_OK2'):
            # Conservar la celda de salida (ok_nombre): el llamador la usa
            # justo despues para decidir si encontro el nombre.
            if n != ok_nombre:
                b.clear(c[n])

    def emitir_localizar_recurso_runtime(self, tipo_bytes,
                                         res_cell='RT_RES', anidado=False):
        """Busca `/tipo << ... >>` en recursos activos y el nombre actual
        (RT_NHASH/RT_NLEN).  Salidas: RT_OK=1, RT_OBJ (offset de objeto si
        RT_KIND=0 o posicion del token inline si RT_KIND=1)."""
        b = self.b
        c = self.c
        for n in ('RT_OK', 'RT_OK2', 'RT_OBJ', 'RT_KIND', 'RT_DICT',
                  'RT_VALPOS', 'RT_POS', 'RT_FOUND'):
            b.clear(c[n])
        # solo las claves del propio diccionario: /Pattern o /Font también
        # aparecen como valor dentro de los demás recursos
        # (`anidado`: res_cell es el objeto que contiene el /Resources)
        if anidado:
            self.scan_key(res_cell, b'/' + tipo_bytes, b'endobj', 'RT_POS',
                          'RT_FOUND')
        else:
            self.scan_key_dict(res_cell, b'/' + tipo_bytes, 'RT_POS',
                               'RT_FOUND')
        def hay_clave():
            self.saltar_ws('RT_POS')
            self.resolver_valor_dict('RT_POS', 'RT_DICT', 'RT_OK')
            def dict_ok():
                self.buscar_nombre_en_dict('RT_DICT', 'RT_VALPOS',
                                           'RT_KIND', 'RT_OK')
                def hay_val():
                    self.resolver_objeto_pdf('RT_VALPOS', 'RT_OBJ',
                                             'RT_KIND', 'RT_OK2')
                    def val_ok():
                        self.poner('RT_OK', 1)
                    self.si('RT_OK2', val_ok)
                self.si('RT_OK', hay_val)
            self.si('RT_OK', dict_ok)
        self.si('RT_FOUND', hay_clave)
        for n in ('RT_FOUND', 'RT_DICT', 'RT_VALPOS'):
            b.clear(c[n])

    def emitir_pos_objeto_runtime(self, out_pos='RT_POS'):
        """Deja en out_pos la posicion del contenido de RT_OBJ (si RT_KIND=0
        salta la cabecera `N G obj`; si RT_KIND=1 ya es el token inline)."""
        b = self.b
        c = self.c
        b.clear(c[out_pos])
        b.clear(c['RT_F1'])
        self.es_cero('RT_KIND', 'RT_F1')
        def ref_obj():
            self.scan_key('RT_OBJ', b'obj', b'endobj', out_pos, 'RT_F2')
        self.si('RT_F1', ref_obj)
        self.es_cero('RT_KIND', 'RT_F1')
        self.no('RT_F1', 'RT_F2')
        def inline_obj():
            self.copiar('RT_OBJ', out_pos)
        self.si('RT_F2', inline_obj)
        self.saltar_ws(out_pos)

    def fijo_a_byte_runtime(self, sign_cell, mag_cell, out_cell):
        """Convierte un real Q8.8 (0..1) a byte 0..255: clamp(mag,255), 0 si negativo."""
        b = self.b
        c = self.c
        b.clear(c[out_cell])
        self.es_cero(sign_cell, 'RT_F1')
        def positivo():
            self.menor(mag_cell, 'C255', 'RT_F2')
            def menor():
                self.copiar(mag_cell, out_cell)
            self.si('RT_F2', menor)
            self.es_cero('RT_F2', 'RT_F3')
            def mayor():
                self.poner(out_cell, 255)
            self.si('RT_F3', mayor)
        self.si('RT_F1', positivo)
        for n in ('RT_F1', 'RT_F2', 'RT_F3'):
            b.clear(c[n])

    def emitir_leer_numero_byte_runtime(self, pos_nombre, out_cell):
        """Lee un numero PDF en pos y lo guarda como byte 0..255 en out_cell."""
        b = self.b
        c = self.c
        self.saltar_ws(pos_nombre)
        self.leer_num_fijo(pos_nombre, 'RT_S', 'RT_M', 'RT_OK')
        def ok():
            self.fijo_a_byte_runtime('RT_S', 'RT_M', out_cell)
        self.si('RT_OK', ok)
        b.clear(c['RT_OK'])

    # ------------------------------------------------------------------
    # Utilidades runtime para /ExtGState completo (v0.19)
    # ------------------------------------------------------------------
    def _rt_ext_leer_fijo(self, pos_nombre, s_out, m_out):
        """Lee un número PDF en pos como Q8.8 con signo en celdas dadas."""
        self.poner(s_out, 0)
        self.poner(m_out, 0)
        self.leer_num_fijo(pos_nombre, s_out, m_out, 'RT_OK')

    def _rt_ext_fijo_a_uint(self, mag_nombre, out_nombre, s_nombre=None):
        """Convierte mag Q8.8 (y signo opcional) a entero sin signo."""
        b = self.b
        c = self.c
        out = c[out_nombre]
        rem = c['RT_Q0']
        flag = c['RT_Q2']
        self.poner(out_nombre, 0)
        b.clear(rem)
        b.copy(c[mag_nombre], rem, c['T4'])
        self.poner('RT_Q1', 256)

        def recorre():
            b.set(flag, 1)
            def paso():
                b.clear(flag)
                self.menor('RT_Q0', 'RT_Q1', 'RT_F1')
                self.no('RT_F1', 'RT_F2')
                def resta():
                    b.sub(rem, 256)
                    b.add(out, 1)
                    b.set(flag, 1)
                self.si('RT_F2', resta)
            b.while_(flag, paso)

        if s_nombre is not None:
            self.es_cero(s_nombre, 'RT_F3')
            self.si('RT_F3', recorre)
        else:
            recorre()
        for n in ('RT_F1', 'RT_F2', 'RT_F3'):
            b.clear(c[n])
        b.clear(rem)

    def _rt_ext_leer_bool(self, pos_nombre, out_nombre):
        """out = 1 si la palabra en pos empieza por 't' (true), si no 0."""
        self.saltar_ws(pos_nombre)
        self.leer_pdf(pos_nombre, 'RT_C')
        self.igual('RT_C', ord('t'), out_nombre)

    def _rt_ext_leer_entero_en(self, pos_nombre, out_nombre):
        """Número PDF inline como entero (Q8.8 -> uint)."""
        self._rt_ext_leer_fijo(pos_nombre, 'RT_S', 'RT_M')
        self._rt_ext_fijo_a_uint('RT_M', out_nombre, 'RT_S')


    def fin_de_dict(self, pos_nombre, out_nombre):
        """out = posición tras el `>>` que cierra el diccionario de pos.

        `pos` puede ser el objeto o el propio `<<`.  Si no cierra, LEN.
        """
        b = self.b
        c = self.c
        self._asegurar_celdas('FD_NIVEL', 'FD_SIGUE', 'FD_ANT', 'FD_C')
        self.copiar(pos_nombre, out_nombre)
        self.poner('FD_NIVEL', 0)
        self.poner('FD_ANT', 0)
        self.poner('FD_SIGUE', 1)

        def paso():
            b.clear(c['FD_SIGUE'])
            self.menor(out_nombre, 'LEN', 'F1')

            def dentro():
                b.set(c['FD_SIGUE'], 1)
                self.leer_pdf(out_nombre, 'FD_C')
                b.add(c[out_nombre], 1)
                # FD_ANT: 1 tras un `<` suelto, 2 tras un `>` suelto
                for ch, marca in ((60, 1), (62, 2)):
                    self.igual('FD_C', ch, 'F1')

                    def es(marca=marca):
                        self.igual('FD_ANT', marca, 'F2')
                        self.no('F2', 'F3')

                        def par():
                            b.clear(c['FD_ANT'])
                            b.clear(c['FD_C'])
                            if marca == 1:
                                b.add(c['FD_NIVEL'], 1)
                            else:
                                b.sub(c['FD_NIVEL'], 1)
                                self.es_cero('FD_NIVEL', 'F3')
                                b.if_(c['F3'], lambda: b.clear(c['FD_SIGUE']))
                        b.if_(c['F3'], lambda: (b.clear(c['FD_ANT']),
                                                b.set(c['FD_ANT'], 2 + marca)))
                        b.if_(c['F2'], par)
                    b.if_(c['F1'], es)
                # 3 y 4 son 1 y 2 recién puestos; lo demás borra la marca
                self.copiar('FD_ANT', 'FD_C')
                b.clear(c['FD_ANT'])
                for v in (3, 4):
                    self.igual('FD_C', v, 'F1')
                    b.if_(c['F1'], lambda v=v: b.set(c['FD_ANT'], v - 2))
            b.if_(c['F1'], dentro)
        b.while_(c['FD_SIGUE'], paso)

    def scan_key_en(self, fin_nombre, *args):
        """scan_key sin pasar de la posición `fin_nombre`."""
        self._asegurar_celdas('FD_LEN')
        self.copiar('LEN', 'FD_LEN')
        self.copiar(fin_nombre, 'LEN')
        self.scan_key(*args)
        self.copiar('FD_LEN', 'LEN')

    def leer_modo_de_mezcla(self, bm_out):
        """bm_out = modo del nombre, o de la matriz de nombres, de RT_POS"""
        b, c = self.b, self.c
        self.poner(bm_out, 0)
        self.saltar_ws('RT_POS')
        self.leer_pdf('RT_POS', 'RT_C')
        self.igual('RT_C', 91, 'RT_F1')
        def abre():
            b.add(c['RT_POS'], 1)
        self.si('RT_F1', abre)
        self.poner('RT_CNT', 16)
        self.poner('RT_SM_W', 0)
        nombres_bm = ((b'Normal', 0), (b'Compatible', 0),
                      (b'Multiply', 1),
                      (b'Screen', 2), (b'Overlay', 3),
                      (b'Darken', 4), (b'Lighten', 5),
                      (b'ColorDodge', 6), (b'ColorBurn', 7),
                      (b'HardLight', 8), (b'SoftLight', 9),
                      (b'Difference', 10), (b'Exclusion', 11),
                      (b'Hue', 12), (b'Saturation', 13),
                      (b'Color', 14), (b'Luminosity', 15))
        def paso_bm():
            self.saltar_ws('RT_POS')
            self.menor('RT_POS', 'LEN', 'RT_F1')
            def dentro():
                self.leer_pdf('RT_POS', 'RT_C')
                self.igual('RT_C', 93, 'RT_F1')
                def cierra():
                    b.set(c['RT_SM_W'], 1)
                self.si('RT_F1', cierra)
                self.igual('RT_C', 47, 'RT_F2')
                def barra():
                    b.add(c['RT_POS'], 1)
                    self.copiar('RT_POS', 'RT_TMP')
                    for nombre, ident in nombres_bm:
                        self.poner('RT_F4', 0)
                        self.es_cero('RT_SM_W', 'RT_F4')
                        def intenta(nombre=nombre, ident=ident):
                            self.copiar('RT_TMP', 'RT_POS')
                            self.consumir_palabra('RT_POS', nombre,
                                                  'RT_F1')
                            def pon():
                                b.clear(c[bm_out])
                                b.add(c[bm_out], ident)
                                b.set(c['RT_SM_W'], 1)
                            self.si('RT_F1', pon)
                        self.si('RT_F4', intenta)
                    def no_match():
                        self.copiar('RT_TMP', 'RT_POS')
                    self.es_cero('RT_SM_W', 'RT_F3')
                    self.si('RT_F3', no_match)
                def antes():
                    self.poner('RT_SM_W', 0)
                # el flag RT_SM_W marca fin de array o acierto
                self.si('RT_F2', barra)
                def avanza_tok():
                    b.add(c['RT_POS'], 1)
                self.si_cero('RT_F2', avanza_tok)
                b.sub(c['RT_CNT'], 1)
                def hecho():
                    b.clear(c['RT_CNT'])
                    self.poner('RT_SM_W', 0)
                self.si('RT_SM_W', hecho)
            self.si('RT_F1', dentro)
        b.while_(c['RT_CNT'], paso_bm)

    def emitir_extraer_extgstate_runtime(self, ca_fill, ca_stroke, bm_out,
                                         smask_out, res_cell='RT_RES'):
        """Extrae /ExtGState del PDF activo para el nombre RT_NHASH/NLEN.

        Escribe ca (relleno), CA (trazo), BM (id BLEND_ID) y SMask (0/1) en
        las celdas indicadas. Las celdas RT_CA_SET/RT_CA2_SET/RT_BM_SET/
        RT_SM_SET indican que la clave estaba presente: una entrada de
        ExtGState solo cambia los parametros que especifica. RT_SM_NONE=1 si
        /SMask es /None. Si es un diccionario, ver emitir_extraer_smask_runtime.
        """
        self._asegurar_celdas(
            'RT_F5', 'RT_F6', 'RT_F7', 'RT_F8', 'RT_T4',
            'RT_SMVAL', 'RT_SMPOS', 'RT_SMT',
            'RT_MR', 'RT_MG', 'RT_MB',
            'RT_Q0', 'RT_Q1', 'RT_Q2', 'RT_Q3',
            'RT_CA_SET', 'RT_CA2_SET', 'RT_BM_SET', 'RT_SM_SET',
            'RT_SM_NONE', 'RT_SM_OFF', 'RT_SM_LEN', 'RT_SM_SRC',
            'RT_SM_OBJ', 'RT_SM_DPOS', 'RT_SM_ANY', 'RT_SM_CUR',
            'RT_SM_W', 'RT_SM_CAP',
            'RT_SM_T0', 'RT_SM_T1', 'RT_SM_T2', 'RT_SM_T3', 'RT_SM_T4',
            'RT_SM_T5', 'RT_SM_T6', 'RT_SM_T7', 'RT_SM_T8', 'RT_SM_T9',
            'RT_SM_T10', 'RT_SM_T11', 'RT_SM_T12', 'RT_SM_T13',
            'RT_SM_T14', 'RT_SM_T15', 'RT_SM_T16', 'RT_SM_T17',
            'RT_SM_T18', 'RT_SM_T19', 'RT_SM_GO', 'RT_SM_FLAG',
            'RT_SM_FLAG2', 'RT_SM_OUTER', 'RT_SM_DEC', 'RT_SM_DESC',
            'RT_GS_FIN')
        # El lector completo inyecta las celdas RT_* extendidas (prefijo
        # _EXTRA_PARSER_CELLS2); los Parser aislados de pruebas conservan la
        # extraccion clasica sin gastar celdas de estado.
        ext_completo = all(n in self.c for n in (
            'RT_LW_SET', 'RT_LC_V', 'RT_LJ_V', 'RT_ML_M', 'RT_RI_V',
            'RT_OP_V', 'RT_OPF_V', 'RT_OPM_V', 'RT_AIS_V', 'RT_TK_V',
            'RT_FL_M', 'RT_SA_V', 'RT_D_SET', 'RT_D_POS', 'RT_LW_8',
            'RT_FONT_OBJ', 'RT_FONT_SET', 'RT_FONT_SS', 'RT_FONT_SM'))
        b = self.b
        c = self.c
        self.poner('RT_SM_DESC', 0)
        self.poner(ca_fill, 255)
        self.poner(ca_stroke, 255)
        self.poner(bm_out, 0)
        self.poner(smask_out, 0)
        self.poner('RT_SMVAL', 255)
        self.poner('RT_SM_NONE', 0)
        nuevas_flags = [
            'RT_CA_SET', 'RT_CA2_SET', 'RT_BM_SET', 'RT_SM_SET']
        if ext_completo:
            nuevas_flags += [
                'RT_LW_SET', 'RT_LC_SET', 'RT_LJ_SET', 'RT_ML_SET',
                'RT_RI_SET', 'RT_OP_SET', 'RT_OPF_SET', 'RT_OPM_SET',
                'RT_AIS_SET', 'RT_TK_SET', 'RT_FL_SET', 'RT_SA_SET',
                'RT_D_SET', 'RT_FONT_SET']
        for flag in nuevas_flags:
            self.poner(flag, 0)
        self.poner('RT_VALIDO', 0)
        self.emitir_localizar_recurso_runtime(b'ExtGState', res_cell)

        def valor(clave):
            # el valor puede ser una referencia
            self.scan_key_en('RT_GS_FIN', 'RT_OBJ', clave, b'endobj',
                             'RT_POS', 'RT_FOUND')
            self.si('RT_FOUND', lambda: self.resolver_ref_en('RT_POS'))

        def encontrado():
            self.poner('RT_VALIDO', 1)
            self.fin_de_dict('RT_OBJ', 'RT_GS_FIN')
            for clave, destino, flag in ((b'/ca', ca_fill, 'RT_CA_SET'),
                                         (b'/CA', ca_stroke, 'RT_CA2_SET')):
                valor(clave)
                def hay(destino=destino, flag=flag):
                    self.poner(flag, 1)
                    self.emitir_leer_numero_byte_runtime('RT_POS', destino)
                self.si('RT_FOUND', hay)
            # --- ExtGState completo (v0.19) -----------------------------
            if ext_completo:
                # --- ExtGState completo (v0.19) -----------------------------
                def scan_fijo(clave, flag, s_out, m_out):
                    valor(clave)
                    def hay():
                        self.poner(flag, 1)
                        self._rt_ext_leer_fijo('RT_POS', s_out, m_out)
                    self.si('RT_FOUND', hay)
                def scan_bool(clave, flag, v_out):
                    valor(clave)
                    def hay():
                        self.poner(flag, 1)
                        self._rt_ext_leer_bool('RT_POS', v_out)
                    self.si('RT_FOUND', hay)
                def scan_uint(clave, flag, v_out):
                    valor(clave)
                    def hay():
                        self.poner(flag, 1)
                        self._rt_ext_leer_entero_en('RT_POS', v_out)
                    self.si('RT_FOUND', hay)
                scan_fijo(b'/LW', 'RT_LW_SET', 'RT_LW_S', 'RT_LW_M')
                self.si('RT_LW_SET', lambda: self.copiar('MAT_V8', 'RT_LW_8'))
                scan_uint(b'/LC', 'RT_LC_SET', 'RT_LC_V')
                scan_uint(b'/LJ', 'RT_LJ_SET', 'RT_LJ_V')
                scan_fijo(b'/ML', 'RT_ML_SET', 'RT_ML_S', 'RT_ML_M')
                scan_uint(b'/OPM', 'RT_OPM_SET', 'RT_OPM_V')
                scan_fijo(b'/FL', 'RT_FL_SET', 'RT_FL_S', 'RT_FL_M')
                scan_bool(b'/OP', 'RT_OP_SET', 'RT_OP_V')
                scan_bool(b'/op', 'RT_OPF_SET', 'RT_OPF_V')
                scan_bool(b'/AIS', 'RT_AIS_SET', 'RT_AIS_V')
                scan_bool(b'/TK', 'RT_TK_SET', 'RT_TK_V')
                scan_bool(b'/SA', 'RT_SA_SET', 'RT_SA_V')
                # /RI: nombre de intención de color
                valor(b'/RI')
                def hay_ri():
                    self.poner('RT_RI_SET', 1)
                    self.poner('RT_RI_V', 0)
                    self.saltar_ws('RT_POS')
                    self.leer_pdf('RT_POS', 'RT_C')
                    self.igual('RT_C', 47, 'RT_F1')
                    def barra():
                        b.add(c['RT_POS'], 1)
                        self.copiar('RT_POS', 'RT_TMP')
                        for palabra, cod in ((b'RelativeColorimetric', 1),
                                             (b'Saturation', 2),
                                             (b'Perceptual', 3),
                                             (b'AbsoluteColorimetric', 0)):
                            self.copiar('RT_TMP', 'RT_POS')
                            self.consumir_palabra('RT_POS', palabra, 'RT_OK')
                            def pon(cod=cod):
                                self.poner('RT_RI_V', cod)
                            self.si('RT_OK', pon)
                    self.si('RT_F1', barra)
                self.si('RT_FOUND', hay_ri)
                # /D: array de intervalos + fase
                valor(b'/D')
                def hay_d():
                    self.saltar_ws('RT_POS')
                    self.consumir_palabra('RT_POS', b'[', 'RT_D_SET')
                    self.copiar('RT_POS', 'RT_D_POS')
                self.si('RT_FOUND', hay_d)
                # /Font [ referencia tamaño ]
                valor(b'/Font')
                def hay_font():
                    self.poner('RT_FONT_SET', 0)
                    self.saltar_ws('RT_POS')
                    self.leer_pdf('RT_POS', 'RT_C')
                    self.igual('RT_C', 91, 'RT_F1')
                    def abre():
                        b.add(c['RT_POS'], 1)
                        self.saltar_ws('RT_POS')
                        self.parsear_ref('RT_POS', 'DO_N', 'DO_OK')

                        def es_ref():
                            self.buscar_off('DO_N', 'RT_FONT_OBJ',
                                            'RT_FONT_SET')
                            self._rt_ext_leer_fijo('RT_POS', 'RT_FONT_SS',
                                                   'RT_FONT_SM')
                            self.copiar('MAT_V8', 'RT_FONT_SM')
                        self.si('DO_OK', es_ref)
                    self.si('RT_F1', abre)
                self.si('RT_FOUND', hay_font)
            # /BM: nombre o array; se elige el primero soportado.
            valor(b'/BM')
            def hay_bm():
                self.poner('RT_BM_SET', 1)
                self.poner(bm_out, 0)
                self.leer_modo_de_mezcla(bm_out)
            self.si('RT_FOUND', hay_bm)
            # /SMask
            self.scan_key_en('RT_GS_FIN', 'RT_OBJ', b'/SMask', b'endobj', 'RT_POS', 'RT_FOUND')
            def hay_smask():
                self.poner('RT_SM_SET', 1)
                self.poner('RT_SM_NONE', 0)
                self.poner('RT_SMVAL', 255)
                self.poner(smask_out, 1)
                self.saltar_ws('RT_POS')
                self.leer_pdf('RT_POS', 'RT_C')
                self.igual('RT_C', 47, 'RT_F1')
                def es_nombre():
                    b.add(c['RT_POS'], 1)
                    self.copiar('RT_POS', 'RT_TMP')
                    self.consumir_palabra('RT_TMP', b'None', 'RT_OK')
                    def none_ok():
                        self.poner('RT_SM_NONE', 1)
                    def otro_nombre():
                        self.poner('RT_SM_NONE', 1)
                    self.si('RT_OK', none_ok)
                    self.es_cero('RT_OK', 'RT_F2')
                    self.si('RT_F2', otro_nombre)
                self.si('RT_F1', es_nombre)
                self.es_cero('RT_F1', 'RT_F2')
                def objeto_smask():
                    self.resolver_objeto_pdf('RT_POS', 'RT_OBJ', 'RT_KIND',
                                             'RT_OK2')
                    def ok():
                        self.emitir_pos_objeto_runtime('RT_SMPOS')
                        self.emitir_extraer_smask_runtime('RT_SMPOS')
                    self.si('RT_OK2', ok)
                self.si('RT_F2', objeto_smask)
                def anula():
                    b.clear(c[smask_out])
                self.si('RT_SM_NONE', anula)
            self.si('RT_FOUND', hay_smask)
        self.si('RT_OK', encontrado)
        self.poner('RT_OK', 0)

    def emitir_extraer_smask_runtime(self, pos_cell='RT_SMPOS'):
        """Lee un diccionario /SMask; quien pinta el grupo /G es el lector.

        RT_SM_DESC = 1 si hay un /G que ejecutar, con su objeto en RT_SM_OBJ;
        RT_SMT = 1 luminosidad, 2 alfa; RT_MR, RT_MG y RT_MB, el fondo /BC en
        RGB (negro si no consta); RT_SM_TR, dónde está el valor de /TR o 0.
        """
        b = self.b
        c = self.c
        self._asegurar_celdas(
            'RT_SMT', 'RT_MR', 'RT_MG', 'RT_MB', 'RT_Q0', 'RT_Q1', 'RT_Q2',
            'RT_Q3', 'RT_SM_OBJ', 'RT_SM_DESC', 'RT_SM_FIN', 'RT_SM_NC',
            'RT_SM_TR')
        for n in ('RT_SM_TR', 'RT_SM_DESC', 'RT_SM_OBJ', 'RT_MR', 'RT_MG', 'RT_MB'):
            self.poner(n, 0)
        self.poner('RT_SMT', 1)
        self.poner('RT_SM_NC', 0)
        self.fin_de_dict(pos_cell, 'RT_SM_FIN')

        def clave(nombre, cuerpo):
            self.scan_key_en('RT_SM_FIN', pos_cell, nombre, b'endobj',
                             'RT_POS', 'RT_FOUND')
            self.si('RT_FOUND', lambda: (self.saltar_ws('RT_POS'), cuerpo()))

        def tipo():
            self.leer_pdf('RT_POS', 'RT_C')
            self.igual('RT_C', 47, 'RT_F1')

            def barra():
                b.add(c['RT_POS'], 1)
                self.consumir_palabra('RT_POS', b'Alpha', 'RT_OK')
                self.si('RT_OK', lambda: self.poner('RT_SMT', 2))
            self.si('RT_F1', barra)
        clave(b'/S', tipo)

        def fondo():
            self.leer_pdf('RT_POS', 'RT_C')
            self.igual('RT_C', 91, 'RT_F1')

            def abre():
                b.add(c['RT_POS'], 1)
                self.poner('RT_SM_NC', 0)
                for i in range(4):
                    self.poner('RT_Q%d' % i, 0)
                for i in range(4):
                    self.leer_num_fijo('RT_POS', 'RT_S', 'RT_M', 'RT_OK')
                    self.saltar_ws('RT_POS')

                    def vale(i=i):
                        b.add(c['RT_SM_NC'], 1)
                        self.fijo_a_byte_runtime('RT_S', 'RT_M', 'RT_Q%d' % i)
                    self.si('RT_OK', vale)
                RGB = ('RT_MR', 'RT_MG', 'RT_MB')

                def gris():
                    for d in RGB:
                        self.copiar('RT_Q0', d)

                def rgb():
                    for i, d in enumerate(RGB):
                        self.copiar('RT_Q%d' % i, d)

                def cmyk():
                    self.tintas([c['RT_Q%d' % i] for i in range(4)],
                                [c[d] for d in RGB])
                for n, f in ((1, gris), (3, rgb), (4, cmyk)):
                    self.igual('RT_SM_NC', n, 'RT_F1')
                    self.si('RT_F1', f)
            self.si('RT_F1', abre)

        def fondo_o_ref():
            self.resolver_objeto_pdf('RT_POS', 'RT_OBJ', 'RT_KIND', 'RT_OK2')
            self.si('RT_OK2', lambda: (
                self.emitir_pos_objeto_runtime('RT_POS'), fondo()))

        def transferencia():
            self.leer_pdf('RT_POS', 'RT_C')
            self.igual('RT_C', 47, 'RT_F1')     # /Identity
            self.si_cero('RT_F1', lambda: self.copiar('RT_POS', 'RT_SM_TR'))
        clave(b'/TR', transferencia)

        def grupo():
            self.resolver_objeto_pdf('RT_POS', 'RT_SM_OBJ', 'RT_KIND',
                                     'RT_OK2')

            def ok():       # un stream siempre es indirecto
                self.es_cero('RT_KIND', 'RT_F1')
                self.si('RT_F1', lambda: self.poner('RT_SM_DESC', 1))
            self.si('RT_OK2', ok)
        clave(b'/G', grupo)
        # lo último: si es una referencia, puede echar de la memoria lo de arriba
        clave(b'/BC', fondo_o_ref)
        for n in ('RT_F1', 'RT_F2', 'RT_OK', 'RT_OK2', 'RT_FOUND', 'RT_POS',
                  'RT_S', 'RT_M'):
            b.clear(c[n])

    def emitir_extraer_colorspace_runtime(self, tipo_out, ncomp_out,
                                          valido_out, res_cell='RT_RES'):
        """Extrae /ColorSpace del PDF activo para el nombre RT_NHASH/RT_NLEN.

        Salida: tipo 0=Gray,1=RGB,2=CMYK,3=Indexed,4=Separation,5=DeviceN,
        6=Pattern (Lab/CalRGB salen como 1 por compatibilidad historica).
        `ncomp_out` = componentes esperados; `valido_out` = 1 si se resolvio.
        Ademas deja en RT_CS_DESC la posicion del descriptor PDF para que
        `funcion_lee` evalue en runtime la
        paleta Indexed, la tintTransform Type2/Type4 (Separation/DeviceN) y
        la conversion Lab -> sRGB.
        """
        self._asegurar_celdas('RT_CS_DESC')
        b = self.b
        c = self.c
        b.clear(c[tipo_out])
        b.clear(c[ncomp_out])
        b.clear(c[valido_out])
        b.clear(c['RT_CS_DESC'])
        # /Pattern directo (no suele estar en /ColorSpace recurso)
        self.coincide_nombre('Pattern', 'RT_F1')
        def es_pattern_directo():
            self.poner(tipo_out, 6)
            self.poner(ncomp_out, 3)
            self.poner(valido_out, 1)
        self.si('RT_F1', es_pattern_directo)
        self.es_cero(valido_out, 'RT_F1')
        def buscar_recurso():
            self.emitir_localizar_recurso_runtime(b'ColorSpace', res_cell)
            def ok():
                self.emitir_pos_objeto_runtime('RT_POS')
                self.copiar('RT_POS', 'RT_CS_DESC')
                self.leer_pdf('RT_POS', 'RT_C')
                self.igual('RT_C', 47, 'RT_F1')
                def es_nombre():
                    b.add(c['RT_POS'], 1)
                    self.copiar('RT_POS', 'RT_S')
                    for nombre, tipo, ncomp in ((b'DeviceGray', 0, 1),
                                                (b'G', 0, 1),
                                                (b'DeviceRGB', 1, 3),
                                                (b'RGB', 1, 3),
                                                (b'DeviceCMYK', 2, 4),
                                                (b'CMYK', 2, 4),
                                                (b'Pattern', 6, 3)):
                        self.copiar('RT_S', 'RT_POS')
                        self.consumir_palabra('RT_POS', nombre, 'RT_F1')
                        def pon(tipo=tipo, ncomp=ncomp):
                            self.poner(tipo_out, tipo)
                            self.poner(ncomp_out, ncomp)
                            self.poner(valido_out, 1)
                        self.si('RT_F1', pon)
                self.si('RT_F1', es_nombre)
                self.es_cero('RT_F1', 'RT_F2')
                def es_array():
                    self.igual('RT_C', 91, 'RT_F1')
                    def dentro():
                        b.add(c['RT_POS'], 1)
                        self.saltar_ws('RT_POS')
                        self.leer_pdf('RT_POS', 'RT_C')
                        self.igual('RT_C', 47, 'RT_F1')
                        def nombre_tipo():
                            b.add(c['RT_POS'], 1)
                            self.copiar('RT_POS', 'RT_S')
                            for nombre, tipo, ncomp in (
                                    (b'Indexed', 3, 1),
                                    (b'ICCBased', 10, 3),
                                    (b'Separation', 4, 1),
                                    (b'DeviceN', 5, 1),
                                    (b'CalGray', 0, 1),
                                    (b'CalRGB', 1, 3),
                                    (b'Lab', 1, 3),
                                    (b'Pattern', 6, 3),
                                    (b'I', 3, 1)):
                                self.copiar('RT_S', 'RT_POS')
                                self.consumir_palabra('RT_POS', nombre, 'RT_F1')
                                def pon(tipo=tipo, ncomp=ncomp):
                                    self.poner(tipo_out, tipo)
                                    self.poner(ncomp_out, ncomp)
                                    if tipo != 10:
                                        self.poner(valido_out, 1)
                                self.si('RT_F1', pon)
                            # ICCBased: resolver /N del stream referenciado
                            self.igual(tipo_out, 10, 'RT_F1')
                            def icc():
                                # RT_POS quedo en el ultimo alias probado:
                                # reposicionar tras /ICCBased antes del ref.
                                self.copiar('RT_S', 'RT_POS')
                                self.consumir_palabra('RT_POS', b'ICCBased',
                                                      'RT_F1')
                                self.saltar_ws('RT_POS')
                                self.resolver_objeto_pdf('RT_POS', 'RT_OBJ',
                                                         'RT_KIND', 'RT_OK')
                                self.poner(tipo_out, 1)
                                self.poner(ncomp_out, 3)
                                self.poner(valido_out, 1)
                                def hay():
                                    self.scan_key('RT_OBJ', b'/N', b'stream',
                                                  'RT_POS', 'RT_FOUND')
                                    def n_ok():
                                        self.saltar_ws('RT_POS')
                                        self.leer_entero('RT_POS', 'RT_HIVAL',
                                                         'RT_F1', decimales=False)
                                        def lee():
                                            self.poner(tipo_out, 1)
                                            self.poner(ncomp_out, 3)
                                            self.igual('RT_HIVAL', 1, 'RT_F2')
                                            def g():
                                                self.poner(tipo_out, 0)
                                                self.poner(ncomp_out, 1)
                                            self.si('RT_F2', g)
                                            self.igual('RT_HIVAL', 4, 'RT_F2')
                                            def cmyk():
                                                self.poner(tipo_out, 2)
                                                self.poner(ncomp_out, 4)
                                            self.si('RT_F2', cmyk)
                                        self.si('RT_F1', lee)
                                    self.si('RT_FOUND', n_ok)
                                self.si('RT_OK', hay)
                            self.si('RT_F1', icc)
                        self.si('RT_F1', nombre_tipo)
                    self.si('RT_F1', dentro)
                self.si('RT_F2', es_array)
            self.si('RT_OK', ok)
            # /DefaultGray /DefaultRGB /DefaultCMYK: si el nombre pedido es
            # un Device* sin entrada propia, buscar el Default* de /ColorSpace.
            self.es_cero('RT_OK', 'RT_F1')
            def fallback_default():
                self.copiar('RT_NHASH', 'RT_F5')
                self.copiar('RT_NLEN', 'RT_F6')
                for nombres, clave, tipo, ncomp in (
                        ((b'DeviceGray', b'G'), b'DefaultGray', 0, 1),
                        ((b'DeviceRGB', b'RGB'), b'DefaultRGB', 1, 3),
                        ((b'DeviceCMYK', b'CMYK'), b'DefaultCMYK', 2, 4)):
                    for nombre in nombres:
                        self.copiar('RT_F5', 'RT_NHASH')
                        self.copiar('RT_F6', 'RT_NLEN')
                        self.coincide_nombre(nombre, 'RT_F1')
                        def intenta(clave=clave, tipo=tipo, ncomp=ncomp):
                            self.poner('RT_NHASH', resumen_nombre(clave))
                            self.poner('RT_NLEN', len(clave))
                            self.emitir_localizar_recurso_runtime(
                                b'ColorSpace', res_cell)
                            def okd():
                                self.emitir_pos_objeto_runtime('RT_POS')
                                self.copiar('RT_POS', 'RT_CS_DESC')
                                self.poner(tipo_out, tipo)
                                self.poner(ncomp_out, ncomp)
                                self.poner(valido_out, 1)
                            self.si('RT_OK', okd)
                        self.si('RT_F1', intenta)
                self.copiar('RT_F5', 'RT_NHASH')
                self.copiar('RT_F6', 'RT_NLEN')
            self.si('RT_F1', fallback_default)
        self.si('RT_F1', buscar_recurso)
        for n in ('RT_F1', 'RT_F2', 'RT_F3', 'RT_F4', 'RT_POS', 'RT_S',
                  'RT_OBJ', 'RT_KIND', 'RT_OK', 'RT_HIVAL', 'RT_FOUND'):
            b.clear(c[n])

    # -- Extraccion runtime de sombreados (sh y PatternType 2) ------------
    # Celdas nuevas: RT_SH0..RT_SH63.  Mapa de uso principal:
    #   0 dict shading; 1 pos; 2 kind; 3/4 flags ok; 5 ShadingType;
    #   6 FunctionType; 7 ncomp; 8 objeto/pos funcion; 9 pos valor;
    #   10 len; 11 stream; 12 end; 13 contador; 14/15 flags;
    #   16..20 temporales/skip; 21 mult; 22..24 BitsPer*; 25 char;
    #   26 bitpos; 27 byteptr; 28 curbyte; 29 acc; 30..32 ultimos 3 nums;
    #   33..35 auxiliares; 36..38 C1 temporal; 39 pos patron;
    #   48..63 temporales dedicados de bitloop/componente/promedio.

    def _rt_sh_contenido_objeto(self, pos_obj, kind, out_pos):
        """out_pos = inicio del diccionario/valor de una referencia o inline."""
        b = self.b
        self.poner(out_pos, 0)
        # kind == 0: referencia (offset de `N G obj`) -> saltar la cabecera
        # hasta `obj`.  kind != 0: el token ya es inline y se copia tal cual.
        self.es_cero(kind, 'RT_SH49')
        def es_ref():
            self.scan_key(pos_obj, b'obj', b'endobj', out_pos, 'RT_SH50')
        self.si('RT_SH49', es_ref)
        self.no('RT_SH49', 'RT_SH50')
        def inline():
            self.copiar(pos_obj, out_pos)
        self.si('RT_SH50', inline)
        self.saltar_ws(out_pos)

    def _rt_sh_clave_entero(self, dict_pos, clave, dest, defecto):
        """dest = entero tras la clave del diccionario (o defecto)."""
        b = self.b
        self.poner(dest, defecto)
        self.scan_key_dict(dict_pos, clave, 'RT_SH1', 'RT_SH14')
        def hay():
            self.saltar_ws('RT_SH1')
            self.leer_entero('RT_SH1', dest, 'RT_SH3', decimales=False)
            self.si_cero('RT_SH3', lambda: self.poner(dest, defecto))
        self.si('RT_SH14', hay)

    def _rt_sh_leer_array_en(self, pos, destinos, defecto):
        """Lee un array [n ...] RGB en pos; conserva defectos si faltan."""
        b = self.b
        c = self.c
        self.saltar_ws(pos)
        self.leer_pdf(pos, 'RT_SH25')
        self.igual('RT_SH25', 91, 'RT_SH15')
        def es_arr():
            b.add(c[pos], 1)
            self.poner('RT_SH13', 0)
            for dest in destinos:
                self.saltar_ws(pos)
                self.leer_pdf(pos, 'RT_SH25')
                self.igual('RT_SH25', 93, 'RT_SH15')
                def lee(dest=dest):
                    self.emitir_leer_numero_byte_runtime(pos, dest)
                    b.add(c['RT_SH13'], 1)
                self.si_cero('RT_SH15', lee)
            # un solo componente (gris): replicar a G y B
            self.igual('RT_SH13', 1, 'RT_SH14')
            def replica():
                self.copiar(destinos[0], destinos[1])
                self.copiar(destinos[0], destinos[2])
            self.si('RT_SH14', replica)
        self.si('RT_SH15', es_arr)

    def _rt_sh_clave_array(self, dict_pos, clave, destinos, defecto):
        """Como _rt_sh_leer_array_en, buscando /clave en el diccionario."""
        for d in destinos:
            self.poner(d, defecto)
        self.scan_key(dict_pos, clave, b'stream', 'RT_SH1', 'RT_SH14')
        def hay():
            self._rt_sh_leer_array_en('RT_SH1', destinos, defecto)
        self.si('RT_SH14', hay)

    def _rt_sh_clave_ncomp(self, dict_pos, out_ncomp):
        """Componentes de /ColorSpace del sombreado (1 gris, 3 RGB)."""
        b = self.b
        c = self.c
        self.poner(out_ncomp, 3)
        self.scan_key_dict(dict_pos, b'/ColorSpace', 'RT_SH1', 'RT_SH14')
        def hay():
            self.saltar_ws('RT_SH1')
            self.leer_pdf('RT_SH1', 'RT_SH25')
            self.igual('RT_SH25', 47, 'RT_SH15')  # '/'
            def nombre():
                b.add(c['RT_SH1'], 1)
                self.copiar('RT_SH1', 'RT_SH16')
                for palabra, nc in ((b'DeviceGray', 1), (b'G', 1),
                                    (b'DeviceRGB', 3), (b'RGB', 3),
                                    (b'DeviceCMYK', 4), (b'CMYK', 4)):
                    self.copiar('RT_SH16', 'RT_SH1')
                    self.consumir_palabra('RT_SH1', palabra, 'RT_SH3')
                    def pon(nc=nc):
                        self.poner(out_ncomp, nc)
                    self.si('RT_SH3', pon)
            self.si('RT_SH15', nombre)
        self.si('RT_SH14', hay)

    def _rt_sh_promedio(self, a, bb, out):
        """out = (a + bb) // 2 para bytes 0..255 (sin desbordar)."""
        b = self.b
        c = self.c
        self.poner('RT_SH57', 0)
        self.copiar(a, 'RT_SH57')
        self.sumar(bb, 'RT_SH57')
        self.poner(out, 0)
        self.poner('RT_SH58', 1)
        def paso():
            b.clear(c['RT_SH58'])
            self.menor('RT_SH57', 'C2', 'RT_SH59')
            self.no('RT_SH59', 'RT_SH60')
            def haz():
                b.sub(c['RT_SH57'], 2)
                b.add(c[out], 1)
                b.set(c['RT_SH58'], 1)
            self.si('RT_SH60', haz)
        b.while_(c['RT_SH58'], paso)

    def _rt_sh_saltar_eol(self, pos):
        """Salta CRLF, LF o CR tras la palabra clave `stream`."""
        b = self.b
        c = self.c
        self.leer_pdf(pos, 'RT_SH25')
        self.igual('RT_SH25', 13, 'RT_SH61')
        self.copiar('RT_SH61', 'RT_SH62')
        def cr():
            b.add(c[pos], 1)
            self.leer_pdf(pos, 'RT_SH25')
            self.igual('RT_SH25', 10, 'RT_SH61')
            def lf():
                b.add(c[pos], 1)
            self.si('RT_SH61', lf)
        self.si('RT_SH61', cr)
        self.es_cero('RT_SH62', 'RT_SH63')
        def no_cr():
            self.leer_pdf(pos, 'RT_SH25')
            self.igual('RT_SH25', 10, 'RT_SH61')
            def lf():
                b.add(c[pos], 1)
            self.si('RT_SH61', lf)
        self.si('RT_SH63', no_cr)

    def _rt_sh_bitloop(self, stream, nbits, acc):
        """Lee/salta `nbits` bits MSB del stream; estado en SH26/27/28."""
        b = self.b
        c = self.c
        self.copiar(nbits, 'RT_SH13')
        def paso():
            # si bitpos == 0, cargar el siguiente byte en curbyte
            self.es_cero('RT_SH26', 'RT_SH49')
            def carga():
                self.copiar(stream, 'RT_SH53')
                self.sumar('RT_SH27', 'RT_SH53')
                self.leer_pdf('RT_SH53', 'RT_SH28')
                b.add(c['RT_SH27'], 1)
            self.si('RT_SH49', carga)
            # bit = (curbyte >= 128)
            self.menor('RT_SH28', 'C128', 'RT_SH50')
            self.no('RT_SH50', 'RT_SH51')
            self.si('RT_SH51', lambda: b.sub(c['RT_SH28'], 128))
            # curbyte <<= 1 (deja el siguiente bit en el MSB)
            b.clear(c['RT_SH48'])
            b.copy(c['RT_SH28'], c['RT_SH48'], c['T4'])
            b.copy(c['RT_SH48'], c['RT_SH28'], c['T4'])
            if acc is not None:
                b.clear(c['RT_SH48'])
                b.copy(c[acc], c['RT_SH48'], c['T4'])
                b.copy(c['RT_SH48'], c[acc], c['T4'])
                b.copy(c['RT_SH51'], c[acc], c['T4'])
            b.add(c['RT_SH26'], 1)
            self.igual('RT_SH26', 8, 'RT_SH52')
            self.si('RT_SH52', lambda: b.clear(c['RT_SH26']))
            b.sub(c['RT_SH13'], 1)
        b.while_(c['RT_SH13'], paso)

    def _rt_sh_componente(self, stream, bits_comp, dest):
        """Lee una componente de color comprimida a 8 bits en dest."""
        b = self.b
        c = self.c
        self.menor(bits_comp, 'C8', 'RT_SH54')
        self.no('RT_SH54', 'RT_SH55')
        def menor8():
            b.clear(c['RT_SH29'])
            self._rt_sh_bitloop(stream, bits_comp, 'RT_SH29')
            self.poner('RT_SH56', 8)
            self.restar('RT_SH56', bits_comp)
            def doblar():
                b.clear(c['RT_SH48'])
                b.copy(c['RT_SH29'], c['RT_SH48'], c['T4'])
                b.copy(c['RT_SH48'], c['RT_SH29'], c['T4'])
                b.sub(c['RT_SH56'], 1)
            b.while_(c['RT_SH56'], doblar)
            self.copiar('RT_SH29', dest)
        self.si('RT_SH54', menor8)
        def mayor8():
            b.clear(c['RT_SH29'])
            self._rt_sh_bitloop(stream, 'C8', 'RT_SH29')
            self.copiar('RT_SH29', dest)
            self.copiar(bits_comp, 'RT_SH56')
            self.restar('RT_SH56', 'C8')
            self._rt_sh_bitloop(stream, 'RT_SH56', None)
        self.si('RT_SH55', mayor8)

    def _rt_sh_tipo4_color(self, fn_pos, r_out, g_out, b_out, ok):
        """Heuristica de FunctionType 4 constante: ultimos 3 numeros del stream."""
        b = self.b
        c = self.c
        self.poner(ok, 0)
        self.quita_texto(fn_pos)
        self.scan_key(fn_pos, b'stream', b'endobj', 'RT_SH11', 'RT_SH14')
        def hay():
            self._rt_sh_saltar_eol('RT_SH11')
            self.copiar('LEN', 'RT_SH12')
            self.scan_key(fn_pos, b'/Length', b'stream', 'RT_SH1',
                          'RT_SH15')
            def con_len():
                self.leer_entero('RT_SH1', 'RT_SH10', 'RT_SH3',
                                 decimales=False)
                def oklen():
                    self.copiar('RT_SH11', 'RT_SH12')
                    self.sumar('RT_SH10', 'RT_SH12')
                self.si('RT_SH3', oklen)
            self.si('RT_SH15', con_len)
            for n in ('RT_SH30', 'RT_SH31', 'RT_SH32'):
                self.poner(n, 0)
            self.copiar('RT_SH11', 'RT_SH1')
            b.set(c['RT_SH15'], 1)
            def paso():
                b.clear(c['RT_SH15'])
                self.saltar_ws('RT_SH1')
                self.menor('RT_SH1', 'RT_SH12', 'RT_SH14')
                def dentro():
                    self.leer_pdf('RT_SH1', 'RT_SH25')
                    self.poner('RT_SH16', 0)
                    for val in (48, 49, 50, 51, 52, 53, 54, 55, 56, 57,
                                46, 45, 43):
                        b.eq_char(c['RT_SH25'], val, c['RT_SH62'],
                                  c['RT_SH63'], c['RT_SH61'])
                        def marca():
                            b.set(c['RT_SH16'], 1)
                        self.si('RT_SH62', marca)
                    def numerico():
                        self.leer_num_fijo('RT_SH1', 'RT_S', 'RT_M',
                                           'RT_SH3')
                        def okn():
                            self.copiar('RT_SH31', 'RT_SH30')
                            self.copiar('RT_SH32', 'RT_SH31')
                            self.fijo_a_byte_runtime('RT_S', 'RT_M',
                                                     'RT_SH32')
                        self.si('RT_SH3', okn)
                        self.si_cero('RT_SH3',
                                     lambda: b.add(c['RT_SH1'], 1))
                    self.si('RT_SH16', numerico)
                    self.si_cero('RT_SH16',
                                 lambda: b.add(c['RT_SH1'], 1))
                self.si('RT_SH14', dentro)
                self.menor('RT_SH1', 'RT_SH12', 'RT_SH14')
                def sigue():
                    b.set(c['RT_SH15'], 1)
                self.si('RT_SH14', sigue)
            b.while_(c['RT_SH15'], paso)
            # salida: gris = ultimo numero; RGB = ultimos tres en orden
            self.igual('RT_SH7', 1, 'RT_SH14')
            def gris():
                self.copiar('RT_SH32', r_out)
                self.copiar('RT_SH32', g_out)
                self.copiar('RT_SH32', b_out)
            self.si('RT_SH14', gris)
            self.no('RT_SH14', 'RT_SH15')
            def rgb():
                self.copiar('RT_SH30', r_out)
                self.copiar('RT_SH31', g_out)
                self.copiar('RT_SH32', b_out)
            self.si('RT_SH15', rgb)
            self.poner(ok, 1)
        self.si('RT_SH14', hay)

    def _rt_sh_leer_funcion(self, fn_pos, r_out, g_out, b_out, ok):
        """Resuelve FunctionType 2 (C0/C1) o Type 4 constante."""
        self.poner(ok, 0)
        self._rt_sh_clave_entero(fn_pos, b'/FunctionType', 'RT_SH6', 2)
        self.igual('RT_SH6', 2, 'RT_SH14')
        def tipo2():
            self._rt_sh_clave_array(fn_pos, b'/C0', (r_out, g_out, b_out), 0)
            self._rt_sh_clave_array(fn_pos, b'/C1',
                                    ('RT_SH36', 'RT_SH37', 'RT_SH38'), 255)
            self._rt_sh_promedio(r_out, 'RT_SH36', r_out)
            self._rt_sh_promedio(g_out, 'RT_SH37', g_out)
            self._rt_sh_promedio(b_out, 'RT_SH38', b_out)
            self.poner(ok, 1)
        self.si('RT_SH14', tipo2)
        self.igual('RT_SH6', 4, 'RT_SH14')
        def tipo4():
            self._rt_sh_tipo4_color(fn_pos, r_out, g_out, b_out, ok)
        self.si('RT_SH14', tipo4)

    def _rt_sh_desde_funcion(self, dict_pos, r_out, g_out, b_out, ok):
        self.scan_key(dict_pos, b'/Function', b'stream', 'RT_SH9',
                      'RT_SH14')
        def hay():
            self.resolver_objeto_pdf('RT_SH9', 'RT_SH8', 'RT_SH2', 'RT_SH3')
            def res():
                self._rt_sh_contenido_objeto('RT_SH8', 'RT_SH2', 'RT_SH40')
                self._rt_sh_leer_funcion('RT_SH40', r_out, g_out, b_out, ok)
            self.si('RT_SH3', res)
        self.si('RT_SH14', hay)

    def _rt_sh_desde_malla(self, dict_pos, r_out, g_out, b_out, ok):
        """Malla 4-7: lee el color del primer vertice (bits MSB, Decode 0..1)."""
        b = self.b
        c = self.c
        self._rt_sh_clave_entero(dict_pos, b'/BitsPerFlag', 'RT_SH22', 8)
        self._rt_sh_clave_entero(dict_pos, b'/BitsPerCoordinate', 'RT_SH23',
                                 8)
        self._rt_sh_clave_entero(dict_pos, b'/BitsPerComponent', 'RT_SH24',
                                 8)
        self.scan_key(dict_pos, b'stream', b'endobj', 'RT_SH11',
                      'RT_SH14')
        def hay():
            self._rt_sh_saltar_eol('RT_SH11')
            self.poner('RT_SH26', 0)
            self.poner('RT_SH27', 0)
            self.poner('RT_SH28', 0)
            # bits a saltar: flag (salvo tipo 5) + npts*2*bits_coord
            self.poner('RT_SH20', 0)
            self.igual('RT_SH5', 5, 'RT_SH14')
            self.no('RT_SH14', 'RT_SH15')
            def con_flag():
                self.sumar('RT_SH22', 'RT_SH20')
            self.si('RT_SH15', con_flag)
            self.poner('RT_SH21', 2)
            for t, mult in ((6, 24), (7, 32)):
                self.igual('RT_SH5', t, 'RT_SH14')
                def pon(mult=mult):
                    self.poner('RT_SH21', mult)
                self.si('RT_SH14', pon)
            self.copiar('RT_SH21', 'RT_SH13')
            def mult_loop():
                self.sumar('RT_SH23', 'RT_SH20')
                b.sub(c['RT_SH13'], 1)
            b.while_(c['RT_SH13'], mult_loop)
            self._rt_sh_bitloop('RT_SH11', 'RT_SH20', None)
            self._rt_sh_componente('RT_SH11', 'RT_SH24', r_out)
            self.igual('RT_SH7', 1, 'RT_SH14')
            def gris():
                self.copiar(r_out, g_out)
                self.copiar(r_out, b_out)
            self.si('RT_SH14', gris)
            self.no('RT_SH14', 'RT_SH15')
            def rgb():
                self._rt_sh_componente('RT_SH11', 'RT_SH24', g_out)
                self._rt_sh_componente('RT_SH11', 'RT_SH24', b_out)
            self.si('RT_SH15', rgb)
            self.poner(ok, 1)
        self.si('RT_SH14', hay)

    def _rt_sh_fondo(self, dict_pos, r_out, g_out, b_out, ok):
        """Fallback legacy: /Background o /C0 del diccionario de sombreado."""
        self.scan_key(dict_pos, b'/Background', b'stream', 'RT_SH9',
                      'RT_SH14')
        self.si_cero('RT_SH14',
                     lambda: self.scan_key(dict_pos, b'/C0', b'stream',
                                           'RT_SH9', 'RT_SH14'))
        def hay():
            self._rt_sh_leer_array_en('RT_SH9', (r_out, g_out, b_out), 0)
            self.poner(ok, 1)
        self.si('RT_SH14', hay)

    def _rt_sh_leer_shading(self, dict_pos, r_out, g_out, b_out, ok):
        """Lee el color solido RGB de un diccionario de sombreado PDF."""
        for z in (r_out, g_out, b_out, ok):
            self.poner(z, 0)
        self._rt_sh_clave_ncomp(dict_pos, 'RT_SH7')
        self._rt_sh_clave_entero(dict_pos, b'/ShadingType', 'RT_SH5', 2)
        # Un solo bloque de codigo por familia (1-3 funcion, 4-7 malla):
        # emitir el resolutor de /Function una vez ahorra ~45 MB de BF.
        self.poner('RT_SH14', 0)
        for t in (1, 2, 3):
            self.igual('RT_SH5', t, 'RT_SH15')
            self.o('RT_SH14', 'RT_SH15', 'RT_SH14')
        def desde_func():
            self._rt_sh_desde_funcion(dict_pos, r_out, g_out, b_out, ok)
        self.si('RT_SH14', desde_func)
        self.poner('RT_SH14', 0)
        for t in (4, 5, 6, 7):
            self.igual('RT_SH5', t, 'RT_SH15')
            self.o('RT_SH14', 'RT_SH15', 'RT_SH14')
        def desde_malla():
            self._rt_sh_desde_malla(dict_pos, r_out, g_out, b_out, ok)
        self.si('RT_SH14', desde_malla)
        self.es_cero(ok, 'RT_SH14')
        def fondo():
            self._rt_sh_fondo(dict_pos, r_out, g_out, b_out, ok)
        self.si('RT_SH14', fondo)

    def _malla_array_q16(self, dict_pos, clave, mr, destinos):
        """Parsea /Matrix o /Decode como Q16.16 en celdas num del módulo."""
        b = self.b
        c = self.c
        self.scan_key(dict_pos, clave, b'stream', 'RT_SH1', 'RT_SH14')
        def hay():
            self.saltar_ws('RT_SH1')
            self.leer_pdf('RT_SH1', 'RT_SH25')
            self.igual('RT_SH25', 91, 'RT_SH15')
            def arr():
                b.add(c['RT_SH1'], 1)
                for dst in destinos:
                    self.saltar_ws('RT_SH1')
                    self.leer_pdf('RT_SH1', 'RT_SH25')
                    self.igual('RT_SH25', 93, 'RT_SH14')
                    def lee(dst=dst):
                        self.leer_num_fijo('RT_SH1', 'ML_S', 'ML_M', 'ML_FLAG')
                        mr.cargar_num_sm(c['ML_S'], c['ML_M'], dst)
                    self.si_cero('RT_SH14', lee)
            self.si('RT_SH15', arr)
        self.si('RT_SH14', hay)

    def _malla_cb(self, mr, bb, out):
        """Callback compacto: lee el siguiente byte de la arena PDF_BASE."""
        bb.clear(out)
        FZ = mr.WC[120]; FN = mr.WC[121]; TZ = mr.WC[122]
        bb.clear(FZ); bb.set(FZ, 1)
        bb.clear(TZ); bb.clear(0)
        bb.copy(mr.SRC_REM, TZ, 0)
        bb.if_(TZ, lambda: bb.clear(FZ))
        mr.f._not01(FZ, FN)
        def sin_rem():
            bb.set(mr.SRC_EOF, 1)
        bb.if_(FZ, sin_rem)
        def lee():
            inflate.leer_dinamico(bb, PDF_BASE, mr.SRC_POS, out,
                                  mr.FB_TMP)
            bb.sub(out, 1)
            bb.add(mr.SRC_POS, 1)
            bb.sub(mr.SRC_REM, 1)
        bb.if_(FN, lee)

    def emitir_render_malla_recurso(self, res_cell, mr, wpx, hpx, slot,
                                     cargar_pg=None):
        """Localiza el /Shading actual y, si es malla 4-7, la rasteriza."""
        self.poner('ML_OK', 0)
        self.emitir_localizar_recurso_runtime(b'Shading', res_cell)
        def ok():
            self.copiar('RT_OBJ', 'RT_SH8')
            self.copiar('RT_KIND', 'RT_SH2')
            self._rt_sh_contenido_objeto('RT_SH8', 'RT_SH2', 'RT_SH0')
            self.emitir_malla_shading_runtime('RT_SH0', mr, wpx, hpx, slot,
                                               cargar_pg)
        self.si('RT_OK', ok)

    def emitir_malla_shading_runtime(self, dict_pos, mr, wpx, hpx, slot,
                                      cargar_pg=None):
        """Renderiza en BF una malla ShadingType 4-7 leída del PDF real.

        Deja ML_OK=1 si el framebuffer se preparó (pagina y ranura validas)
        y 0 si no aplica (otro tipo, PDF grande, stream filtrado demasiado
        grande, bits fuera de rango, etc.) para que el llamador use el
        camino plano de siempre.
        """
        b = self.b
        c = self.c
        self.poner('ML_OK', 0)
        self.poner('ML_FLAG', 1)
        # cota de longitud: la cola de PDF_BASE aloja los buffers de malla
        self.poner('ML_TMP', int(PDF_MAX) + 1)
        self.menor('LENR', 'ML_TMP', 'ML_TMP2')
        self.y('ML_FLAG', 'ML_TMP2', 'ML_FLAG')
        self._rt_sh_clave_ncomp(dict_pos, 'RT_SH7')
        self._rt_sh_clave_entero(dict_pos, b'/ShadingType', 'RT_SH5', 2)
        self._rt_sh_clave_entero(dict_pos, b'/BitsPerFlag', 'RT_SH22', 8)
        self._rt_sh_clave_entero(dict_pos, b'/BitsPerCoordinate', 'RT_SH23', 8)
        self._rt_sh_clave_entero(dict_pos, b'/BitsPerComponent', 'RT_SH24', 8)
        self._rt_sh_clave_entero(dict_pos, b'/VerticesPerRow', 'RT_SH26', 0)
        # tipo 4..7
        self.menor('RT_SH5', 'C4', 'ML_TMP2')
        self.no('ML_TMP2', 'ML_TMP')
        self.y('ML_FLAG', 'ML_TMP', 'ML_FLAG')
        self.mayor_const('RT_SH5', 7, 'ML_TMP')
        self.no('ML_TMP', 'ML_TMP2')
        self.y('ML_FLAG', 'ML_TMP2', 'ML_FLAG')
        # bits en rango
        for nombre, maxv in (('RT_SH22', 8), ('RT_SH23', 16), ('RT_SH24', 16)):
            self.menor(nombre, 'C1', 'ML_TMP')
            self.no('ML_TMP', 'ML_TMP2')
            self.y('ML_FLAG', 'ML_TMP2', 'ML_FLAG')
            self.mayor_const(nombre, maxv, 'ML_TMP')
            self.no('ML_TMP', 'ML_TMP2')
            self.y('ML_FLAG', 'ML_TMP2', 'ML_FLAG')
        # ncomp 1..4
        self.menor('RT_SH7', 'C1', 'ML_TMP')
        self.no('ML_TMP', 'ML_TMP2')
        self.y('ML_FLAG', 'ML_TMP2', 'ML_FLAG')
        self.mayor_const('RT_SH7', 4, 'ML_TMP')
        self.no('ML_TMP', 'ML_TMP2')
        self.y('ML_FLAG', 'ML_TMP2', 'ML_FLAG')
        # tipo 5: VPR >= 2
        self.igual('RT_SH5', 5, 'ML_TMP')
        def chk_vpr():
            self.menor('RT_SH26', 'C2', 'ML_TMP2')
            self.no('ML_TMP2', 'ML_TMP')
            self.y('ML_FLAG', 'ML_TMP', 'ML_FLAG')
        self.si('ML_TMP', chk_vpr)

        def copia_addr(dst, src):
            b.clear(dst); b.clear(c['T4'])
            b.copy(src, dst, c['T4'])
            b.clear(c['T4'])
        def copia_nombre(dst, nombre):
            copia_addr(dst, c[nombre])

        def valido():
            mr.init_global()
            copia_nombre(mr.TIPO, 'RT_SH5')
            copia_nombre(mr.NCOMP, 'RT_SH7')
            copia_nombre(mr.BITS_F, 'RT_SH22')
            copia_nombre(mr.BITS_C, 'RT_SH23')
            copia_nombre(mr.BITS_K, 'RT_SH24')
            copia_nombre(mr.VPR, 'RT_SH26')
            for i, val in enumerate((1.0, 0.0, 0.0, 1.0, 0.0, 0.0)):
                mr.f.set_real(mr.SH[i], val)
            for i in range(12):
                mr.f.set_real(mr.DEC[i], 1.0 if i % 2 else 0.0)
            self._malla_array_q16(dict_pos, b'/Matrix', mr, mr.SH)
            self._malla_array_q16(dict_pos, b'/Decode', mr, mr.DEC)
            if cargar_pg is not None:
                cargar_pg(mr)
            copia_addr(mr.PW_PX, wpx)
            copia_addr(mr.PH_PX, hpx)
            copia_addr(mr.SLOT, slot)
            mr.preparar_afines()
            mr.inicializar_geometria()
            # localizar stream y /Length
            self.quita_texto(dict_pos)
            self.scan_key(dict_pos, b'stream', b'endobj', 'ST_POS', 'ST_FOUND')
            def hay_stream():
                self.copiar('ST_POS', 'ST_DPOS')
                self.leer_pdf('ST_DPOS', 'ST_C')
                self.igual('ST_C', 13, 'ST_F1')
                def cr():
                    b.add(c['ST_DPOS'], 1)
                    self.leer_pdf('ST_DPOS', 'ST_C')
                    self.igual('ST_C', 10, 'ST_F2')
                    def lf(): b.add(c['ST_DPOS'], 1)
                    self.si('ST_F2', lf)
                self.si('ST_F1', cr)
                self.no('ST_F1', 'ST_F3')
                def no_cr():
                    self.igual('ST_C', 10, 'ST_F4')
                    def lf(): b.add(c['ST_DPOS'], 1)
                    self.si('ST_F4', lf)
                self.si('ST_F3', no_cr)
                self.poner('ST_LEN', 0)
                self.leer_longitud_clave(dict_pos, 'ST_LEN', 'ST_LOK')
                def sin_len(): self.poner('ST_LEN', 0)
                self.si_cero('ST_LOK', sin_len)
                # acotar a los bytes que quedan en el PDF
                self.menor('ST_DPOS', 'LENR', 'ML_FLAG')
                def con_dpos():
                    self.copiar('LENR', 'LIM1')
                    self.restar('LIM1', 'ST_DPOS')
                    self.menor('LIM1', 'ST_LEN', 'ML_TMP')
                    def cap(): self.copiar('LIM1', 'ST_LEN')
                    self.si('ML_TMP', cap)
                self.si('ML_FLAG', con_dpos)
                self.si_cero('ML_FLAG', lambda: self.poner('ST_LEN', 0))
                b.clear(mr.SRC_EOF); b.clear(mr.SRC_BITN); b.clear(mr.SRC_CUR)
                b.clear(mr.SRC_MODE); b.clear(mr.SRC_POS); b.clear(mr.SRC_REM)
                copia_nombre(mr.SRC_POS, 'ST_DPOS')
                copia_nombre(mr.SRC_REM, 'ST_LEN')
                self.poner('ML_REM', 1)
                # Los streams con /Filter caen al camino plano (sin filtros
                # en el lector de mallas runtime; documentado en malla runtime).
                self.scan_key(dict_pos, b'/Filter', b'stream', 'ML_POS',
                              'ML_FLAG')
                def con_filtro():
                    self.poner('ML_REM', 0)
                self.si('ML_FLAG', con_filtro)
                def render_malla():
                    mr.leer_byte_cb = lambda bb, out: self._malla_cb(mr, bb, out)
                    mr.preparar_fb()
                    copia_addr(c['ML_POS'], mr.FB_OK)
                    def con_fb():
                        copia_addr(c['ML_TMP'], mr.TIPO)
                        self.igual('ML_TMP', 4, 'ML_FLAG')
                        self.si('ML_FLAG', mr.emitir_tipo4)
                        self.igual('ML_TMP', 5, 'ML_FLAG')
                        self.si('ML_FLAG', mr.emitir_tipo5)
                        self.menor('ML_TMP', 'C6', 'ML_FLAG')
                        self.no('ML_FLAG', 'ML_TMP2')
                        self.si('ML_TMP2', mr.emitir_tipo6_7)
                        mr.emitir_pixeles()
                        copia_addr(c['ML_OK'], mr.FB_OK)
                        copia_addr(c['ML_TMP'], mr.OVERFLOW)
                        self.es_cero('ML_TMP', 'ML_FLAG')
                        self.y('ML_OK', 'ML_FLAG', 'ML_OK')
                    self.si('ML_POS', con_fb)
                self.si('ML_REM', render_malla)
            self.si('ST_FOUND', hay_stream)
        self.si('ML_FLAG', valido)

    def emitir_extraer_shading_runtime(self, r_out, g_out, b_out, valido_out,
                                       res_cell='RT_RES'):
        """Localiza /Shading y extrae un color solido RGB de su diccionario.

        Resuelve el valor (referencia o inline), sigue /Function (Type 2
        C0/C1 y Type 4 constante) e interpreta ShadingType 1/2/3 y mallas
        4-7 (primer vertice, bits MSB).  Deja valido_out=1 si pudo leer color.
        Para degradados no constantes pinta la media C0/C1 (aprox. plana); el
        emisor BF real de gradientes sigue siendo SombreadoPDF.emitir_bf.
        """
        b = self.b
        c = self.c
        for z in (r_out, g_out, b_out, valido_out):
            self.poner(z, 0)
        self.emitir_localizar_recurso_runtime(b'Shading', res_cell)
        def ok():
            self.copiar('RT_OBJ', 'RT_SH8')
            self.copiar('RT_KIND', 'RT_SH2')
            self._rt_sh_contenido_objeto('RT_SH8', 'RT_SH2', 'RT_SH0')
            self._rt_sh_leer_shading('RT_SH0', r_out, g_out, b_out,
                                      valido_out)
        self.si('RT_OK', ok)

    def emitir_extraer_pattern_runtime(self, r_out, g_out, b_out,
                                       valido_out, res_cell='RT_RES'):
        """Localiza /Pattern, resuelve PatternType 2 y lee el color de /Shading.

        Para patrones de sombreado calcula su /Shading (inline o referencia)
        y aplica la misma extraccion que `sh` (funcion constante o malla).  Los
        patrones de teselado dejan valido_out=0 (los pinta el camino de
        patrones existente).
        """
        b = self.b
        c = self.c
        for z in (r_out, g_out, b_out, valido_out):
            self.poner(z, 0)
        self.emitir_localizar_recurso_runtime(b'Pattern', res_cell)
        def ok():
            self.copiar('RT_OBJ', 'RT_SH8')
            self.copiar('RT_KIND', 'RT_SH2')
            self._rt_sh_contenido_objeto('RT_SH8', 'RT_SH2', 'RT_SH39')
            self.scan_key('RT_SH39', b'/Shading', b'endobj', 'RT_SH9',
                          'RT_SH14')
            def hay():
                self.resolver_objeto_pdf('RT_SH9', 'RT_SH8', 'RT_SH2',
                                         'RT_SH3')
                def res():
                    self._rt_sh_contenido_objeto('RT_SH8', 'RT_SH2',
                                                 'RT_SH0')
                    self._rt_sh_leer_shading('RT_SH0', r_out, g_out, b_out,
                                             valido_out)
                self.si('RT_SH3', res)
            self.si('RT_SH14', hay)
        self.si('RT_OK', ok)

    def _dbl(self, nombre):
        b = self.b
        c = self.c
        self.copiar(nombre, 'MAT_TMP2')
        b.clear(c[nombre])
        self.sumar('MAT_TMP2', nombre)
        self.sumar('MAT_TMP2', nombre)

    def leer_num_fijo(self, pos_nombre, out_s, out_m, ok_nombre):
        """Lee un numero PDF con decimales como coma fija 8.8 con signo.

        out_s = 0/1 (signo), out_m = magnitud en 1/256 (Q8.8), ok=1 si hay
        digitos.  Usa tres decimales y redondea al 1/256 inferior; el valor
        con ocho decimales queda en MAT_V8 (en 1/10^8, sin signo).
        Deja pos en el primer byte no consumido (espacio o delimitador).
        """
        b = self.b
        c = self.c
        self.saltar_ws(pos_nombre)
        self.poner('MAT_S', 0)
        self.poner('MAT_INT', 0)
        self.poner('MAT_FRAC', 0)
        self.poner('MAT_CNT', 0)
        self.poner('MAT_ANY', 0)
        self._asegurar_celdas('MAT_V8', 'MAT_D8')
        self.poner('MAT_V8', 0)
        self.poner('MAT_D8', 8)
        self.leer_pdf(pos_nombre, 'DO_C')
        self.igual('DO_C', 45, 'F1')
        def menos():
            self.poner('MAT_S', 1)
            b.add(c[pos_nombre], 1)
        b.if_(c['F1'], menos)
        self.igual('DO_C', 43, 'F1')
        def mas_():
            b.add(c[pos_nombre], 1)
        b.if_(c['F1'], mas_)
        # parte entera
        b.set(c['DO_SCAN'], 1)
        def entero():
            b.clear(c['DO_SCAN'])
            self.leer_pdf(pos_nombre, 'DO_C')
            self.es_digito('DO_C', 'X_OK')
            def digito():
                b.clear(c['MAT_DIG'])
                b.copy(c['DO_C'], c['MAT_DIG'], c['T4'])
                b.sub(c['MAT_DIG'], 48)
                self.mul10_sumar('MAT_INT', 'MAT_DIG')
                self.mul10_sumar('MAT_V8', 'MAT_DIG')
                self.poner('MAT_ANY', 1)
                b.add(c[pos_nombre], 1)
                b.set(c['DO_SCAN'], 1)
            b.if_(c['X_OK'], digito)
        b.while_(c['DO_SCAN'], entero)
        # parte fraccionaria opcional
        self.leer_pdf(pos_nombre, 'DO_C')
        self.igual('DO_C', 46, 'F1')
        def punto():
            b.add(c[pos_nombre], 1)
            self.poner('MAT_CNT', 0)
            b.set(c['DO_SCAN'], 1)
            def frac_loop():
                b.clear(c['DO_SCAN'])
                self.leer_pdf(pos_nombre, 'DO_C')
                self.es_digito('DO_C', 'X_OK')
                def dig():
                    b.clear(c['MAT_DIG'])
                    b.copy(c['DO_C'], c['MAT_DIG'], c['T4'])
                    b.sub(c['MAT_DIG'], 48)
                    self.poner('MAT_TMP', 3)
                    self.menor('MAT_CNT', 'MAT_TMP', 'F2')
                    def primeros():
                        self.mul10_sumar('MAT_FRAC', 'MAT_DIG')
                        b.add(c['MAT_CNT'], 1)
                    b.if_(c['F2'], primeros)
                    def cabe():
                        self.mul10_sumar('MAT_V8', 'MAT_DIG')
                        b.sub(c['MAT_D8'], 1)
                    self.si('MAT_D8', cabe)
                    # los que no caben también se consumen: si no, se leerían
                    # como el número siguiente
                    self.poner('MAT_ANY', 1)
                    b.add(c[pos_nombre], 1)
                    b.set(c['DO_SCAN'], 1)
                b.if_(c['X_OK'], dig)
            b.while_(c['DO_SCAN'], frac_loop)
            # rellenar a 3 digitos
            for _ in range(3):
                self.poner('MAT_TMP', 3)
                self.menor('MAT_CNT', 'MAT_TMP', 'F2')
                def pad():
                    self.poner('MAT_TMP', 0)
                    self.mul10_sumar('MAT_FRAC', 'MAT_TMP')
                    b.add(c['MAT_CNT'], 1)
                b.if_(c['F2'], pad)
        b.if_(c['F1'], punto)
        def rellena():
            self.poner('MAT_TMP', 0)
            self.mul10_sumar('MAT_V8', 'MAT_TMP')
            b.sub(c['MAT_D8'], 1)
        b.while_(c['MAT_D8'], rellena)
        # convert to fixed: int*256 + (frac*256)//1000
        self.copiar('MAT_INT', 'MAT_M')
        for _ in range(8):
            self._dbl('MAT_M')
        self.copiar('MAT_FRAC', 'MAT_TMP')
        for _ in range(8):
            self._dbl('MAT_TMP')
        # divide MAT_TMP entre 1000 por restas (<=255 vueltas)
        self.poner('MAT_ACC', 0)
        b.set(c['DO_SCAN'], 1)
        def div_loop():
            b.clear(c['DO_SCAN'])
            self.menor('MAT_TMP', 'C1000', 'F2')
            b.clear(c['X_TMP'])
            b.copy(c['F2'], c['X_TMP'], c['T4'])
            def resta():
                b.sub(c['MAT_TMP'], 1000)
                b.add(c['MAT_ACC'], 1)
                b.set(c['DO_SCAN'], 1)
            b.clear(c['X_TMP'])
            b.not_(c['F2'], c['X_OK'], c['T4'])
            b.copy(c['X_OK'], c['X_TMP'], c['T4'])
            b.if_(c['X_TMP'], lambda: (b.clear(c['X_TMP']), None))
            # si !(TMP<1000) restamos
            b.clear(c['X_TMP'])
            b.not_(c['F2'], c['X_OK'], c['T4'])
            b.copy(c['X_OK'], c['X_TMP'], c['T4'])
            b.if_(c['X_TMP'], lambda: (b.sub(c['MAT_TMP'], 1000),
                                       b.add(c['MAT_ACC'], 1),
                                       b.set(c['DO_SCAN'], 1)))
        b.while_(c['DO_SCAN'], div_loop)
        b.clear(c[out_m])
        self.sumar('MAT_M', out_m)
        self.sumar('MAT_ACC', out_m)
        b.clear(c[out_s])
        b.copy(c['MAT_S'], c[out_s], c['T4'])
        b.clear(c[ok_nombre])
        b.copy(c['MAT_ANY'], c[ok_nombre], c['T4'])
        for n in ('MAT_TMP', 'MAT_TMP2', 'MAT_DIG', 'MAT_ACC', 'MAT_ANY',
                  'MAT_INT', 'MAT_FRAC', 'MAT_CNT', 'MAT_M', 'MAT_S',
                  'X_TMP', 'X_OK', 'DO_SCAN'):
            b.clear(c[n])

    # ------------------------------------------------------------------
    # Contenido opcional (ISO 32000-1, 8.11).  La tabla OCG_TAB guarda
    # 2 * número de objeto + visible en la ranura `número mod OCG_TAB_N`, o en
    # la primera libre que la siga; 0 es ranura libre.
    # ------------------------------------------------------------------
    def _memo_busca(self, tipo, clave, sale):
        """sale = valor + 1 de esa clave, o 0 si no está: ver memo.py"""
        self.poner(sale, 0)
        if self.memo is not None:
            self.memo.busca(tipo, self.c[clave], self.c[sale])

    def _memo_apunta(self, tipo, clave, valor):
        if self.memo is not None:
            self.memo.apunta(tipo, self.c[clave], self.c[valor])

    def emitir_ocg_init(self):
        """Limpia el estado OCG de la página; la tabla se conserva."""
        import ocg as _ocg_mod
        _ocg_mod.IntegracionOCGBF(self.c).emitir_iniciar_bf(
            self.b, activo=0, base_on=1)
        for n in ('OCG_PREV_LEN', 'OCG_PREV_HASH', 'OCG_PREV2',
                  'FORM_OCULTO', 'OCG_ACTIVO'):
            self.poner(n, 0)
        self.poner('OCG_BASE_ON', 1)
        self.poner('OCG_VISIBLE', 1)

    def _ocg_ranura(self, num):
        """OCG_IDX = ranura de `num`; OCG_FOUND_TAB = está; OCG_VAL = visible."""
        b = self.b
        c = self.c
        self.poner('OCG_OFF', 0)
        self.sumar(num, 'OCG_OFF')
        self.sumar(num, 'OCG_OFF')
        self.copiar(num, 'OCG_IDX')
        self.poner('OCG_TMPH', OCG_TAB_N)
        self.poner('OCG_FOUND_TAB', 0)

        def modulo():
            self.menor('OCG_IDX', 'OCG_TMPH', 'OCG_OK2')
            self.no('OCG_OK2', 'OCG_OK')
        modulo()
        b.while_(c['OCG_OK'], lambda: (self.restar('OCG_IDX', 'OCG_TMPH'),
                                       modulo()))
        b.set(c['OCG_OK'], 1)

        def mira():
            b.clear(c['OCG_OK'])
            self.dyn_leer(OCG_TAB, 'OCG_IDX', 'OCG_VAL')

            def ocupada():
                self.poner('OCG_OK', 1)
                self.restar('OCG_VAL', 'OCG_OFF')
                for v in (0, 1):
                    self.igual('OCG_VAL', v, 'OCG_OK2')
                    self.si('OCG_OK2', lambda: (
                        self.poner('OCG_FOUND_TAB', 1),
                        self.poner('OCG_OK', 0)))

                def otra():
                    b.add(c['OCG_IDX'], 1)
                    self.celdas_iguales('OCG_IDX', 'OCG_TMPH', 'OCG_OK2')
                    self.si('OCG_OK2', lambda: self.poner('OCG_IDX', 0))
                self.si('OCG_OK', otra)
            self.si('OCG_VAL', ocupada)
        b.while_(c['OCG_OK'], mira)

    def _ocg_ver(self, num, vis):
        """vis = estado del grupo `num`; 1 si no está en la tabla."""
        self._ocg_ranura(num)
        self.poner(vis, 1)
        self.si('OCG_FOUND_TAB', lambda: self.copiar('OCG_VAL', vis))

    def _ocg_fijar(self, num, vis):
        """Apunta el estado `vis` (celda, 0 o 1) del grupo `num`."""
        def hay_num():
            self._ocg_ranura(num)

            def nueva():
                self.poner('OCG_TMPH', OCG_TAB_N - 1000)
                self.menor('OCG_TABLA_N', 'OCG_TMPH', 'OCG_FOUND_TAB')
                self.si('OCG_FOUND_TAB',
                        lambda: self.b.add(self.c['OCG_TABLA_N'], 1))
            self.si_cero('OCG_FOUND_TAB', nueva)

            def escribe():
                self.sumar(vis, 'OCG_OFF')
                self.dyn_escribir(OCG_TAB, 'OCG_IDX', 'OCG_OFF')
            self.si('OCG_FOUND_TAB', escribe)
        self.si(num, hay_num)

    def _ocg_objeto(self, num, pos, ok):
        """pos = valor del objeto `num`; ok = 0 si no existe."""
        self.buscar_off(num, 'RV_X', ok)
        self.si(ok, lambda: self._saltar_cabecera_obj('RV_X', pos, ok))

    def _ocg_lista(self, pos, num, accion, pref):
        """accion() por cada referencia de la lista que hay en `pos`.

        Vale un array, la referencia a un array o un solo grupo; lo que no sea
        una referencia (null, por ejemplo) se salta.
        """
        b = self.b
        c = self.c
        P, S, CH, F, Q = [pref + x for x in ('P', 'S', 'CH', 'F', 'Q')]
        self._asegurar_celdas(P, S, CH, F, Q)
        self.copiar(pos, P)
        self.poner(S, 0)
        self.copiar(P, Q)
        self.parsear_ref(Q, num, F)

        def indirecto():
            self._ocg_objeto(num, P, CH)

            def existe():
                self.leer_pdf(P, CH)
                self.igual(CH, 91, S)
                self.si_cero(S, accion)
            self.si(CH, existe)

        def directo():
            self.saltar_ws(P)
            self.leer_pdf(P, CH)
            self.igual(CH, 91, S)
        self.si_cero(F, directo)
        self.si(F, indirecto)
        self.si(S, lambda: b.add(c[P], 1))

        def elemento():
            self.saltar_ws(P)
            self.menor(P, 'LEN', S)

            def dentro():
                self.leer_pdf(P, CH)
                self.igual(CH, 93, F)
                self.si(F, lambda: self.poner(S, 0))

                def lee():
                    self.copiar(P, Q)
                    self.parsear_ref(Q, num, F)
                    self.si_cero(F, lambda: b.add(c[P], 1))
                    self.si(F, lambda: (self.copiar(Q, P), accion()))
                self.si(S, lee)
            self.si(S, dentro)
        b.while_(c[S], elemento)

    def _ocg_ve(self, pos, vis, ok):
        """Evalúa la expresión /VE de `pos`: [/And|/Or|/Not operandos…].

        Los operandos son grupos u otras expresiones, directas o indirectas.
        OCG_VE_* guarda por nivel el operador, lo acumulado y adónde volver.
        ok = 0 si la expresión no vale o pasa de OCG_VE_MAX niveles.
        """
        b = self.b
        c = self.c
        cel = ['OV_' + x for x in ('P', 'Q', 'D', 'OP', 'ACC', 'RET', 'V',
                                   'GO', 'HAY', 'AB', 'CH', 'F', 'G', 'NUM',
                                   'NM')]
        self._asegurar_celdas(*cel)
        P, Q, D, OP, ACC, RET, V, GO, HAY, AB, CH, F, G, NUM, NM = cel
        self.copiar(pos, P)
        self.poner(D, 0)
        self.poner(ok, 0)
        self.poner(GO, 1)

        def corta():
            self.poner(GO, 0)

        def cierra():
            self.dyn_leer(OCG_VE_OP, D, OP)
            self.dyn_leer(OCG_VE_ACC, D, V)
            self.dyn_leer(OCG_VE_RET, D, RET)
            self.dyn_leer(OCG_VE_NUM, D, NM)
            b.add(c[P], 1)

            def baja():
                # la misma expresión puede citarse muchas veces
                self.si(NM, lambda: self._memo_apunta(_memo.EXPRESION, NM, V))
                self.poner(HAY, 1)
                b.sub(c[D], 1)
                self.si(RET, lambda: self.copiar(RET, P))
            self.si_cero(D, corta)
            self.si_cero(OP, corta)
            self.si(GO, baja)

        def referencia():
            self.parsear_ref(P, NUM, F)

            def es_ref():
                self._ocg_ver(NUM, V)
                self.copiar('OCG_FOUND_TAB', HAY)

                def objeto():
                    self._ocg_objeto(NUM, Q, F)

                    def existe():
                        self.leer_pdf(Q, CH)
                        self.igual(CH, 60, HAY)
                        self.igual(CH, 91, AB)
                        self.si(AB, lambda: (self.copiar(P, RET),
                                             self.copiar(NUM, NM),
                                             self.copiar(Q, P)))
                    self.si(F, existe)

                def sabida():
                    self._memo_busca(_memo.EXPRESION, NUM, NM)
                    self.copiar(NM, HAY)
                    self.si(HAY, lambda: (b.sub(c[NM], 1), self.copiar(NM, V),
                                          self.poner(HAY, 1)))
                    self.poner(NM, 0)
                self.si_cero(HAY, sabida)
                self.si_cero(HAY, objeto)
            self.si_cero(F, lambda: b.add(c[P], 1))
            self.si(F, es_ref)

        def abre():
            b.add(c[D], 1)
            b.add(c[P], 1)
            self.saltar_ws(P)
            self.poner(OP, 0)
            self.poner(ACC, 1)
            for i, palabra in enumerate((b'/And', b'/Or', b'/Not'), 1):
                self.copiar(P, Q)
                self.consumir_palabra(Q, palabra, F)
                self.si(F, lambda i=i: (self.poner(OP, i),
                                        self.poner(ACC, int(i != 2)),
                                        self.copiar(Q, P)))
            self.dyn_escribir(OCG_VE_OP, D, OP)
            self.dyn_escribir(OCG_VE_ACC, D, ACC)
            self.dyn_escribir(OCG_VE_RET, D, RET)
            self.dyn_escribir(OCG_VE_NUM, D, NM)
            self.poner(G, OCG_VE_MAX)
            self.menor(D, G, GO)

        def valor():
            def fin():
                self.copiar(V, vis)
                self.poner(ok, 1)
                corta()

            def acumula():
                self.dyn_leer(OCG_VE_OP, D, OP)
                self.dyn_leer(OCG_VE_ACC, D, ACC)
                self.igual(OP, 1, F)
                self.si(F, lambda: self.y(ACC, V, ACC))
                self.igual(OP, 2, F)
                self.si(F, lambda: self.o(ACC, V, ACC))
                self.igual(OP, 3, F)
                self.si(F, lambda: self.no(V, ACC))
                self.dyn_escribir(OCG_VE_ACC, D, ACC)
            self.si(D, acumula)
            self.si_cero(D, fin)

        def paso():
            for n in (HAY, AB, RET, V, NM):
                self.poner(n, 0)
            self.saltar_ws(P)
            self.menor(P, 'LEN', GO)

            def dentro():
                self.leer_pdf(P, CH)
                self.igual(CH, 91, AB)
                self.igual(CH, 93, F)
                self.es_digito(CH, G)
                self.copiar(AB, OP)
                self.sumar(F, OP)
                self.sumar(G, OP)
                self.si_cero(OP, lambda: b.add(c[P], 1))
                self.copiar(F, OP)
                self.si(G, referencia)
                self.si(OP, cierra)
                self.si(AB, abre)
                self.copiar(D, F)
                self.sumar(HAY, F)
                self.si_cero(F, corta)
                self.si(HAY, valor)
            self.si(GO, dentro)
        b.while_(c[GO], paso)

    def _ocg_eval_dict(self, pos, vis):
        """Evalúa el diccionario de `pos`: un OCMD, o un grupo sin estado."""
        b = self.b
        c = self.c
        self._asegurar_celdas('OCG_EVAL_VE')
        self.poner(vis, 1)
        self.poner('OCG_EVAL_VE', 0)
        self.scan_key_dict(pos, b'/VE', 'OCG_EVAL_POS', 'OCG_EVAL_FOUND')
        self.si('OCG_EVAL_FOUND', lambda: self._ocg_ve(
            'OCG_EVAL_POS', vis, 'OCG_EVAL_VE'))

        def con_lista():
            for n in ('OCG_EVAL_POL', 'OCG_EVAL_ANY', 'OCG_EVAL_ANYOFF'):
                self.poner(n, 0)
            self.scan_key_dict(pos, b'/P', 'OCG_EVAL_POS', 'OCG_EVAL_FOUND')

            def politica():
                self.saltar_ws('OCG_EVAL_POS')
                for i, palabra in enumerate((b'/AllOn', b'/AnyOff',
                                             b'/AllOff'), 1):
                    self.copiar('OCG_EVAL_POS', 'OCG_EVAL_TMP2')
                    self.consumir_palabra('OCG_EVAL_TMP2', palabra,
                                          'OCG_EVAL_OK')
                    self.si('OCG_EVAL_OK',
                            lambda i=i: self.poner('OCG_EVAL_POL', i))
            self.si('OCG_EVAL_FOUND', politica)
            self.scan_key_dict(pos, b'/OCGs', 'OCG_EVAL_POS',
                               'OCG_EVAL_FOUND')

            def miembro():
                self._ocg_ver('OCG_EVAL_REF', 'OCG_EVAL_V')
                self.copiar('OCG_FOUND_TAB', 'OCG_EVAL_TMP')

                def fuera_de_tabla():
                    self._ocg_objeto('OCG_EVAL_REF', 'OCG_EVAL_TMP2',
                                     'OCG_EVAL_TMP')

                    def existe():
                        self.leer_pdf('OCG_EVAL_TMP2', 'OCG_EVAL_CH')
                        self.igual('OCG_EVAL_CH', 60, 'OCG_EVAL_TMP')
                    self.si('OCG_EVAL_TMP', existe)
                self.si_cero('OCG_EVAL_TMP', fuera_de_tabla)

                def cuenta():
                    self.si('OCG_EVAL_V',
                            lambda: self.poner('OCG_EVAL_ANY', 1))
                    self.si_cero('OCG_EVAL_V',
                                 lambda: self.poner('OCG_EVAL_ANYOFF', 1))
                self.si('OCG_EVAL_TMP', cuenta)
            self.si('OCG_EVAL_FOUND', lambda: self._ocg_lista(
                'OCG_EVAL_POS', 'OCG_EVAL_REF', miembro, 'OM_'))

            def decide():
                self.copiar('OCG_EVAL_ANY', vis)
                for i, celda, niega in ((1, 'OCG_EVAL_ANYOFF', True),
                                        (2, 'OCG_EVAL_ANYOFF', False),
                                        (3, 'OCG_EVAL_ANY', True)):
                    self.igual('OCG_EVAL_POL', i, 'OCG_EVAL_OK')
                    self.si('OCG_EVAL_OK', lambda celda=celda, niega=niega: (
                        self.es_cero if niega else self.copiar)(celda, vis))
            # sin ningún grupo válido, el OCMD no oculta nada
            self.o('OCG_EVAL_ANY', 'OCG_EVAL_ANYOFF', 'OCG_EVAL_TMP')
            self.si('OCG_EVAL_TMP', decide)
        self.si_cero('OCG_EVAL_VE', con_lista)

    def emitir_ocg_eval_valor_pdf(self, pos, vis):
        """vis = 1/0 según el valor /OC que hay en `pos`: un grupo o un OCMD."""
        self.poner(vis, 1)

        def con_capas():
            self.copiar(pos, 'OCG_EVAL_VALPOS')
            self.saltar_ws('OCG_EVAL_VALPOS')
            self.copiar('OCG_EVAL_VALPOS', 'OCG_EVAL_ARR')
            self.parsear_ref('OCG_EVAL_ARR', 'OCG_EVAL_REF', 'OCG_EVAL_KIND')

            def es_ref():
                self._ocg_ver('OCG_EVAL_REF', vis)
                self.no('OCG_FOUND_TAB', 'OCG_EVAL_KIND')
                self.si('OCG_EVAL_KIND', lambda: self._ocg_objeto(
                    'OCG_EVAL_REF', 'OCG_EVAL_VALPOS', 'OCG_EVAL_KIND'))

            def es_directo():
                self.poner('OCG_EVAL_KIND', 1)
            self.copiar('OCG_EVAL_KIND', 'OCG_EVAL_REST')
            self.si('OCG_EVAL_REST', es_ref)
            self.si_cero('OCG_EVAL_REST', es_directo)

            def mira():
                self.leer_pdf('OCG_EVAL_VALPOS', 'OCG_EVAL_CH')
                self.igual('OCG_EVAL_CH', 60, 'OCG_EVAL_KIND')
                self.si('OCG_EVAL_KIND', evalua)

            def evalua():
                # la condición no cambia: basta con mirarla una vez.  Un
                # diccionario directo se conoce por su sitio, si es del fichero
                self.poner('OCG_EVAL_MT', 0)
                self.copiar('OCG_EVAL_REF', 'OCG_EVAL_MK')

                def por_sitio():
                    self.copiar('OCG_EVAL_VALPOS', 'OCG_EVAL_MK')
                    self.menor('OCG_EVAL_MK', 'LENR', 'OCG_EVAL_MT')
                    self.b.add(self.c['OCG_EVAL_MT'], 1)
                self.si_cero('OCG_EVAL_REST', por_sitio)
                self.poner('MEMO_V', 0)
                for t, tipo in ((0, _memo.CAPA), (2, _memo.CAPA_DIRECTA)):
                    self.igual('OCG_EVAL_MT', t, 'OCG_EVAL_KIND')
                    self.si('OCG_EVAL_KIND', lambda tipo=tipo: self._memo_busca(
                        tipo, 'OCG_EVAL_MK', 'MEMO_V'))
                self.copiar('MEMO_V', 'OCG_EVAL_KIND')
                self.si_cero('OCG_EVAL_KIND', de_verdad)
                self.si('MEMO_V', lambda: (self.b.sub(self.c['MEMO_V'], 1),
                                           self.copiar('MEMO_V', vis)))
                self.poner('MEMO_V', 0)

            def de_verdad():
                self._ocg_eval_dict('OCG_EVAL_VALPOS', vis)
                for t, tipo in ((0, _memo.CAPA), (2, _memo.CAPA_DIRECTA)):
                    self.igual('OCG_EVAL_MT', t, 'OCG_EVAL_KIND')
                    self.si('OCG_EVAL_KIND', lambda tipo=tipo: self._memo_apunta(
                        tipo, 'OCG_EVAL_MK', vis))
            self._asegurar_celdas('OCG_EVAL_MT', 'OCG_EVAL_MK')
            self.si('OCG_EVAL_KIND', mira)
        self.si('OCG_ACTIVO', con_capas)

    def emitir_ocg_eval_nombre(self, res, vis):
        """vis = estado del nombre actual (RT_NHASH/RT_NLEN) en /Properties."""
        self.poner(vis, 1)

        def con_capas():
            self.scan_key_dict(res, b'/Properties', 'RT_POS', 'RT_FOUND')

            def hay():
                self.resolver_valor_dict('RT_POS', 'RT_DICT', 'RT_OK')
                self.si('RT_OK', lambda: self.buscar_nombre_en_dict(
                    'RT_DICT', 'RT_VALPOS', 'RT_KIND', 'RT_OK'))
                self.si('RT_OK', lambda: self.emitir_ocg_eval_valor_pdf(
                    'RT_VALPOS', vis))
            self.si('RT_FOUND', hay)
        self.si('OCG_ACTIVO', con_capas)
        for n in ('RT_POS', 'RT_FOUND', 'RT_DICT', 'RT_VALPOS', 'RT_KIND',
                  'RT_OK'):
            self.poner(n, 0)

    def _ocg_uso_view(self):
        """OCG_REF_NUM toma el /ViewState de su /Usage /View, si lo tiene."""
        self._ocg_objeto('OCG_REF_NUM', 'OCG_TMPA', 'OCG_FOUND')
        for clave in (b'/Usage', b'/View'):
            def entra(clave=clave):
                self.scan_key_dict('OCG_TMPA', clave, 'OCG_TMPB', 'OCG_FOUND')
                self.si('OCG_FOUND', lambda: self.resolver_valor_dict(
                    'OCG_TMPB', 'OCG_TMPA', 'OCG_FOUND'))
            self.si('OCG_FOUND', entra)
        self.si('OCG_FOUND', lambda: self.scan_key_dict(
            'OCG_TMPA', b'/ViewState', 'OCG_TMPB', 'OCG_FOUND'))

        def estado():
            self.saltar_ws('OCG_TMPB')
            for v, palabra in ((1, b'/ON'), (0, b'/OFF')):
                self.copiar('OCG_TMPB', 'OCG_TMPA')
                self.consumir_palabra('OCG_TMPA', palabra, 'OCG_TMPC')
                self.si('OCG_TMPC', lambda v=v: (
                    self.poner('OCG_TMPD', v),
                    self._ocg_fijar('OCG_REF_NUM', 'OCG_TMPD')))
        self.si('OCG_FOUND', estado)

    def _ocg_aplicar_as(self):
        """/AS: los usos con /Event /View y categoría /View, al abrir."""
        b = self.b
        c = self.c
        cel = ['OA_' + x for x in ('P', 'Q', 'F', 'CH', 'S', 'N', 'K')]
        self._asegurar_celdas(*cel)
        P, Q, F, CH, S, N, K = cel

        def uso():
            self.scan_key_dict(Q, b'/Event', K, F)

            def evento():
                self.saltar_ws(K)
                self.consumir_palabra(K, b'/View', F)
            self.si(F, evento)
            self.si(F, lambda: self.scan_key_dict(Q, b'/Category', K, F))

            def categoria():
                # hasta el `]`, o un solo nombre
                self.resolver_ref_en(K)
                self.saltar_ws(K)
                self.leer_pdf(K, CH)
                self.igual(CH, 91, N)
                self.si(N, lambda: b.add(c[K], 1))
                self.poner(F, 0)
                self.poner('OCG_TMPC', 1)

                def nombre():
                    self.saltar_ws(K)
                    self.copiar(K, 'OCG_TMPA')
                    self.consumir_palabra('OCG_TMPA', b'/View', 'OCG_TMPB')
                    self.si('OCG_TMPB', lambda: self.poner(F, 1))
                    self.leer_pdf(K, CH)
                    b.add(c[K], 1)
                    self.copiar(N, 'OCG_TMPC')
                    self.igual(CH, 93, 'OCG_TMPB')
                    self.si('OCG_TMPB', lambda: self.poner('OCG_TMPC', 0))
                    self.menor(K, 'LEN', 'OCG_TMPB')
                    self.si_cero('OCG_TMPB', lambda: self.poner('OCG_TMPC', 0))
                b.while_(c['OCG_TMPC'], nombre)
            self.si(F, categoria)
            self.si(F, lambda: self.scan_key_dict(Q, b'/OCGs', K, F))
            self.si(F, lambda: self._ocg_lista(
                K, 'OCG_REF_NUM', self._ocg_uso_view, 'OL_'))

        self.resolver_ref_en('OCG_POS')
        self.saltar_ws('OCG_POS')
        self.copiar('OCG_POS', P)
        self.leer_pdf(P, CH)
        self.igual(CH, 91, S)
        b.add(c[P], 1)

        def elemento():
            self.saltar_ws(P)
            self.menor(P, 'LEN', S)

            def dentro():
                self.leer_pdf(P, CH)
                self.igual(CH, 93, F)
                self.si(F, lambda: self.poner(S, 0))

                def lee():
                    self.igual(CH, 60, F)

                    def directo():
                        self.copiar(P, Q)
                        self.fin_de_dict(Q, P)
                        uso()

                    def referencia():
                        self.parsear_ref(P, N, CH)
                        self.si_cero(CH, lambda: b.add(c[P], 1))

                        def existe():
                            self._ocg_objeto(N, Q, CH)
                            self.si(CH, uso)
                        self.si(CH, existe)
                        self.poner(CH, 0)
                    self.copiar(F, K)
                    self.si_cero(K, referencia)
                    self.igual(CH, 60, F)
                    self.si(F, directo)
                self.si(S, lee)
            self.si(S, dentro)
        b.while_(c[S], elemento)

    def emitir_ocg_cargar(self):
        """Lee /OCProperties: /OCGs, y /BaseState, /ON, /OFF y /AS de /D."""
        self.emitir_ocg_init()
        self.buscar_off('ROOT', 'OCG_CAT_OFF', 'OCG_CAT_OK')
        self.si('OCG_CAT_OK', lambda: self.scan_key_dict(
            'OCG_CAT_OFF', b'/OCProperties', 'OCG_POS', 'OCG_CAT_OK'))
        self.si('OCG_CAT_OK', lambda: self.resolver_valor_dict(
            'OCG_POS', 'OCG_OCPROPS', 'OCG_ACTIVO'))

        def con_capas():
            self.scan_key_dict('OCG_OCPROPS', b'/D', 'OCG_POS', 'OCG_CAT_OK')
            self.si('OCG_CAT_OK', lambda: self.resolver_valor_dict(
                'OCG_POS', 'OCG_CONFIG', 'OCG_CAT_OK'))

            def busca(clave, cuerpo):
                self.si('OCG_CAT_OK', lambda: (
                    self.scan_key_dict('OCG_CONFIG', clave, 'OCG_POS',
                                       'OCG_FOUND'),
                    self.si('OCG_FOUND', cuerpo)))

            def base():
                self.saltar_ws('OCG_POS')
                self.consumir_palabra('OCG_POS', b'/OFF', 'OCG_TMPD')
                self.si('OCG_TMPD', lambda: self.poner('OCG_BASE_ON', 0))
            busca(b'/BaseState', base)

            def lista(celda):
                self._ocg_lista('OCG_POS', 'OCG_REF_NUM', lambda:
                                self._ocg_fijar('OCG_REF_NUM', celda), 'OL_')
            self.scan_key_dict('OCG_OCPROPS', b'/OCGs', 'OCG_POS',
                               'OCG_FOUND')
            self.si('OCG_FOUND', lambda: lista('OCG_BASE_ON'))
            # un grupo en las dos listas queda oculto
            for clave, v in ((b'/ON', 1), (b'/OFF', 0)):
                self.poner('OCG_POL', v)
                busca(clave, lambda: lista('OCG_POL'))
            busca(b'/AS', self._ocg_aplicar_as)
        self.si('OCG_ACTIVO', con_capas)

    # ------------------------------------------------------------------
    # Extraccion runtime de /Pattern PatternType 1: color constante de la
    # baldosa.  Lee el stream sin filtro del objeto /Pattern y detecta la
    # ultima/primera operacion rg/RG o g/G; para una baldosa de color liso
    # el resultado es exacto e independiente de Matrix/XStep/YStep.
    # ------------------------------------------------------------------
    def _pat_rango(self, flag='PAT_OK'):
        self.menor('OCG_PROP_OBJ', 'OCG_PROP_OK', flag)
        self.menor('OCG_PROP_OBJ', 'LEN', 'PAT_OK2')
        self.y(flag, 'PAT_OK2', flag)

    def _pat_buscar_color(self, r_out, g_out, b_out, valido_out):
        b = self.b
        c = self.c
        self.poner('OCG_OBJ', 0)
        self.poner('OCG_POL', 0)
        self.poner('OCG_RECURSOS', 0)
        b.set(c['OCG_PROPS_OFF'], 1)

        def paso():
            b.set(c['OCG_PROPS_OFF'], 0)
            self._pat_rango('PAT_OK')
            def en_rango():
                self.leer_pdf('OCG_PROP_OBJ', 'OCG_GATE_TMP')
                # blancos
                b.clear(c['PAT_TMP'])
                for v in (0, 9, 10, 12, 13, 32):
                    self.igual('OCG_GATE_TMP', v, 'PAT_OK')
                    def marca():
                        b.set(c['PAT_TMP'], 1)
                    self.si('PAT_OK', marca)
                def es_ws():
                    b.add(c['OCG_PROP_OBJ'], 1)
                    b.set(c['OCG_PROPS_OFF'], 1)
                self.si('PAT_TMP', es_ws)
                self.es_cero('PAT_TMP', 'PAT_OK2')
                def no_ws():
                    # comentario %
                    self.igual('OCG_GATE_TMP', 37, 'PAT_OK')
                    def comentario():
                        b.add(c['OCG_PROP_OBJ'], 1)
                        b.set(c['PAT_TMP'], 1)
                        def sk():
                            b.clear(c['PAT_TMP'])
                            self._pat_rango('PAT_OK')
                            def sk2():
                                self.leer_pdf('OCG_PROP_OBJ', 'OCG_GATE_TMP')
                                self.igual('OCG_GATE_TMP', 10, 'PAT_F1')
                                self.igual('OCG_GATE_TMP', 13, 'PAT_F2')
                                self.o('PAT_F1', 'PAT_F2', 'PAT_F3')
                                def no_nl():
                                    b.add(c['OCG_PROP_OBJ'], 1)
                                    b.set(c['PAT_TMP'], 1)
                                self.si_cero('PAT_F3', no_nl)
                            self.si('PAT_OK', sk2)
                        b.while_(c['PAT_TMP'], sk)
                        b.set(c['OCG_PROPS_OFF'], 1)
                    self.si('PAT_OK', comentario)
                    b.clear(c['PAT_F1'])
                    self.igual('OCG_GATE_TMP', 37, 'PAT_OK')
                    def m1():
                        b.set(c['PAT_F1'], 1)
                    self.si('PAT_OK', m1)
                    def tras_pct():
                        no_ws_resto()
                    self.si_cero('PAT_F1', tras_pct)
                self.si('PAT_OK2', no_ws)
            self.si('PAT_OK', en_rango)

        def no_ws_resto():
            b.clear(c['PAT_F3'])
            # cadena literal (...)
            self.igual('OCG_GATE_TMP', 40, 'PAT_OK')
            def cadena():
                b.set(c['PAT_F3'], 1)
                b.add(c['OCG_PROP_OBJ'], 1)
                b.set(c['OCG_OC_HASH'], 1)  # profundidad
                b.set(c['PAT_TMP'], 1)
                def sk():
                    b.clear(c['PAT_TMP'])
                    self._pat_rango('PAT_OK')
                    def activo():
                        self.leer_pdf('OCG_PROP_OBJ', 'OCG_GATE_TMP')
                        b.add(c['OCG_PROP_OBJ'], 1)
                        self.igual('OCG_GATE_TMP', 40, 'PAT_F1')
                        def abre():
                            b.add(c['OCG_OC_HASH'], 1)
                        self.si('PAT_F1', abre)
                        self.igual('OCG_GATE_TMP', 41, 'PAT_F1')
                        def cierra():
                            b.sub(c['OCG_OC_HASH'], 1)
                        self.si('PAT_F1', cierra)
                        self.igual('OCG_OC_HASH', 0, 'PAT_F1')
                        def no_fin():
                            b.set(c['PAT_TMP'], 1)
                        self.si_cero('PAT_F1', no_fin)
                    self.si('PAT_OK', activo)
                b.while_(c['PAT_TMP'], sk)
                b.set(c['OCG_PROPS_OFF'], 1)
            self.si('PAT_OK', cadena)
            # nombre /Nombre: saltar
            self.igual('OCG_GATE_TMP', 47, 'PAT_OK')
            def nombre():
                b.set(c['PAT_F3'], 1)
                b.add(c['OCG_PROP_OBJ'], 1)
                b.set(c['PAT_TMP'], 1)
                def sk():
                    b.clear(c['PAT_TMP'])
                    self._pat_rango('PAT_OK')
                    def sk2():
                        self.leer_pdf('OCG_PROP_OBJ', 'OCG_GATE_TMP')
                        b.clear(c['PAT_F1'])
                        for v in (0, 9, 10, 12, 13, 32, 37, 40, 41, 47, 60,
                                  62, 91, 93, 123, 125):
                            self.igual('OCG_GATE_TMP', v, 'PAT_OK')
                            def m():
                                b.set(c['PAT_F1'], 1)
                            self.si('PAT_OK', m)
                        def avanza():
                            b.add(c['OCG_PROP_OBJ'], 1)
                            b.set(c['PAT_TMP'], 1)
                        self.si_cero('PAT_F1', avanza)
                    self.si('PAT_OK', sk2)
                b.while_(c['PAT_TMP'], sk)
                b.set(c['OCG_PROPS_OFF'], 1)
            self.si('PAT_OK', nombre)
            # cadena hex <...>
            self.igual('OCG_GATE_TMP', 60, 'PAT_OK')
            def hexstr():
                b.set(c['PAT_F3'], 1)
                b.add(c['OCG_PROP_OBJ'], 1)
                b.set(c['PAT_TMP'], 1)
                def sk():
                    b.clear(c['PAT_TMP'])
                    self._pat_rango('PAT_OK')
                    def sk2():
                        self.leer_pdf('OCG_PROP_OBJ', 'OCG_GATE_TMP')
                        b.add(c['OCG_PROP_OBJ'], 1)
                        self.igual('OCG_GATE_TMP', 62, 'PAT_F1')
                        def no_fin():
                            b.set(c['PAT_TMP'], 1)
                        self.si_cero('PAT_F1', no_fin)
                    self.si('PAT_OK', sk2)
                b.while_(c['PAT_TMP'], sk)
                b.set(c['OCG_PROPS_OFF'], 1)
            self.si('PAT_OK', hexstr)
            def resto_tokens():
                # numero?
                self.menor('OCG_GATE_TMP', 'C48', 'PAT_F1')
                self.no('PAT_F1', 'PAT_F2')
                self.menor('OCG_GATE_TMP', 'C58', 'PAT_F1')
                self.y('PAT_F2', 'PAT_F1', 'PAT_F4')  # digito
                b.clear(c['PAT_F2'])
                for v in (43, 45, 46):
                    self.igual('OCG_GATE_TMP', v, 'PAT_F1')
                    def ms():
                        b.set(c['PAT_F2'], 1)
                    self.si('PAT_F1', ms)
                self.o('PAT_F4', 'PAT_F2', 'PAT_F1')  # num start
                def intenta_num():
                    b.set(c['PAT_F3'], 1)
                    self.leer_num_fijo('OCG_PROP_OBJ', 'OCG_ANY_OFF', 'PAT_MAG',
                                       'PAT_OK')
                    def ok_num():
                        self.fijo_a_byte_runtime('OCG_ANY_OFF', 'PAT_MAG',
                                                 'OCG_CFG_POS')
                        b.clear(c['PAT_TMP'])
                        b.clear(c['OCG_OBJ'])
                        b.copy(c['OCG_POL'], c['OCG_OBJ'], c['PAT_TMP'])
                        b.clear(c['OCG_POL'])
                        b.copy(c['OCG_RECURSOS'], c['OCG_POL'], c['PAT_TMP'])
                        b.clear(c['OCG_RECURSOS'])
                        b.copy(c['OCG_CFG_POS'], c['OCG_RECURSOS'], c['PAT_TMP'])
                        b.set(c['OCG_PROPS_OFF'], 1)
                    self.si('PAT_OK', ok_num)
                    def mal_num():
                        b.add(c['OCG_PROP_OBJ'], 1)
                        b.set(c['OCG_PROPS_OFF'], 1)
                    self.si_cero('PAT_OK', mal_num)
                self.si('PAT_F1', intenta_num)
                def mira_palabra():
                    b.clear(c['OCG_OC_HASH'])
                    b.clear(c['OCG_GATE_TMP'])
                    b.clear(c['OCG_CONFIG'])
                    b.set(c['PAT_TMP'], 1)
                    def lee_tok():
                        b.clear(c['PAT_TMP'])
                        self._pat_rango('PAT_OK')
                        def en_r():
                            self.leer_pdf('OCG_PROP_OBJ', 'OCG_CFG_POS')
                            b.clear(c['PAT_F1'])
                            for v in (0, 9, 10, 12, 13, 32, 37, 40, 41, 47,
                                      60, 62, 91, 93, 123, 125):
                                self.igual('OCG_CFG_POS', v, 'PAT_OK')
                                def m():
                                    b.set(c['PAT_F1'], 1)
                                self.si('PAT_OK', m)
                            def avanza_tok():
                                self.igual('OCG_OC_HASH', 0, 'PAT_OK')
                                def c1():
                                    self.copiar('OCG_CFG_POS', 'OCG_GATE_TMP')
                                self.si('PAT_OK', c1)
                                self.igual('OCG_OC_HASH', 1, 'PAT_OK')
                                def c2():
                                    self.copiar('OCG_CFG_POS', 'OCG_CONFIG')
                                self.si('PAT_OK', c2)
                                b.add(c['OCG_OC_HASH'], 1)
                                b.add(c['OCG_PROP_OBJ'], 1)
                                b.set(c['PAT_TMP'], 1)
                            self.si_cero('PAT_F1', avanza_tok)
                        self.si('PAT_OK', en_r)
                    b.while_(c['PAT_TMP'], lee_tok)
                    # delimitador suelto sin consumir: avanzar para no colgar
                    self.igual('OCG_OC_HASH', 0, 'PAT_OK')
                    def vacio():
                        b.add(c['OCG_PROP_OBJ'], 1)
                        b.set(c['OCG_PROPS_OFF'], 1)
                    self.si('PAT_OK', vacio)
                    # rg / RG
                    self.igual('OCG_OC_HASH', 2, 'PAT_OK')
                    self.igual('OCG_GATE_TMP', 114, 'PAT_F1')
                    self.igual('OCG_GATE_TMP', 82, 'PAT_F2')
                    self.o('PAT_F1', 'PAT_F2', 'PAT_F3')
                    self.igual('OCG_CONFIG', 103, 'PAT_F1')
                    self.igual('OCG_CONFIG', 71, 'PAT_F2')
                    self.o('PAT_F1', 'PAT_F2', 'PAT_F4')
                    self.y('PAT_F3', 'PAT_F4', 'PAT_F1')
                    self.y('PAT_OK', 'PAT_F1', 'PAT_OK2')
                    def es_rg():
                        self.copiar('OCG_OBJ', r_out)
                        self.copiar('OCG_POL', g_out)
                        self.copiar('OCG_RECURSOS', b_out)
                        self.poner(valido_out, 1)
                    self.si('PAT_OK2', es_rg)
                    # g / G
                    self.igual('OCG_OC_HASH', 1, 'PAT_OK')
                    self.igual('OCG_GATE_TMP', 103, 'PAT_F1')
                    self.igual('OCG_GATE_TMP', 71, 'PAT_F2')
                    self.o('PAT_F1', 'PAT_F2', 'PAT_F3')
                    self.y('PAT_OK', 'PAT_F3', 'PAT_OK2')
                    def es_g():
                        self.copiar('OCG_RECURSOS', r_out)
                        self.copiar('OCG_RECURSOS', g_out)
                        self.copiar('OCG_RECURSOS', b_out)
                        self.poner(valido_out, 1)
                    self.si('PAT_OK2', es_g)
                    # si no hemos encontrado color, seguir
                    self.es_cero(valido_out, 'PAT_OK')
                    def sigue():
                        b.set(c['OCG_PROPS_OFF'], 1)
                    self.si('PAT_OK', sigue)
                self.si_cero('PAT_F1', mira_palabra)
            self.si_cero('PAT_F3', resto_tokens)
        b.while_(c['OCG_PROPS_OFF'], paso)

    def emitir_extraer_patron_runtime(self, r_out, g_out, b_out, valido_out,
                                      res_cell='RT_RES'):
        """Extrae el color constante de un /Pattern PatternType 1.

        Precondiciones: RT_NHASH/RT_NLEN = nombre del patron (hash mod 251),
        RT_RES = posicion de /Resources activos.  Salida: RGB 0..255 en
        r_out/g_out/b_out y valido_out=1 si se encontro una operacion rg/RG
        o g/G en un stream /Pattern sin filtros.  Si el patron no existe o
        no es PatternType 1, valido_out=0.
        """
        b = self.b
        c = self.c
        for z in (r_out, g_out, b_out, valido_out):
            b.clear(c[z])
        self.emitir_localizar_recurso_runtime(b'Pattern', res_cell)
        def localizado():
            self.emitir_pos_objeto_runtime('OCG_OP_EST')
            b.set(c['OCG_PROPS_OFF'], 1)
            # /Filter presente -> no se decodifica aqui
            self.scan_key('OCG_OP_EST', b'/Filter', b'endobj', 'OCG_PROP_OBJ',
                          'PAT_OK')
            def con_filter():
                b.clear(c['OCG_PROPS_OFF'])
            self.si('PAT_OK', con_filter)
            def sin_filter():
                # PatternType == 1 si aparece
                self.scan_key('OCG_OP_EST', b'/PatternType', b'endobj',
                              'OCG_PROP_OBJ', 'PAT_OK')
                def hay_pt():
                    self.saltar_ws('OCG_PROP_OBJ')
                    self.leer_entero('OCG_PROP_OBJ', 'OCG_CFG_POS', 'PAT_OK2')
                    def val_ok():
                        self.igual('OCG_CFG_POS', 1, 'PAT_OK2')
                        def no_uno():
                            b.clear(c['OCG_PROPS_OFF'])
                        self.si_cero('PAT_OK2', no_uno)
                    self.si('PAT_OK2', val_ok)
                self.si('PAT_OK', hay_pt)
                def con_tipo():
                    self.scan_key('OCG_OP_EST', b'stream', b'endobj',
                                  'OCG_PROP_OBJ', 'PAT_OK')
                    def hay_stream():
                        self.leer_pdf('OCG_PROP_OBJ', 'OCG_GATE_TMP')
                        self.igual('OCG_GATE_TMP', 13, 'PAT_OK2')
                        def cr():
                            b.add(c['OCG_PROP_OBJ'], 1)
                            self.leer_pdf('OCG_PROP_OBJ', 'OCG_GATE_TMP')
                            self.igual('OCG_GATE_TMP', 10, 'PAT_OK2')
                            def lf():
                                b.add(c['OCG_PROP_OBJ'], 1)
                            self.si('PAT_OK2', lf)
                        self.si('PAT_OK2', cr)
                        def no_cr():
                            self.igual('OCG_GATE_TMP', 10, 'PAT_OK2')
                            def lf():
                                b.add(c['OCG_PROP_OBJ'], 1)
                            self.si('PAT_OK2', lf)
                        self.si_cero('PAT_OK2', no_cr)
                        self.leer_longitud_clave('OCG_OP_EST', 'OCG_OC_LEN',
                                                 'PAT_OK')
                        def con_len():
                            self.copiar('OCG_PROP_OBJ', 'OCG_PROP_OK')
                            self.sumar('OCG_OC_LEN', 'OCG_PROP_OK')
                        def sin_len():
                            self.copiar('OCG_PROP_OBJ', 'OCG_PROP_OK')
                            self.poner('OCG_OC_LEN', 8192)
                            self.sumar('OCG_OC_LEN', 'OCG_PROP_OK')
                        self.si('PAT_OK', con_len)
                        self.si_cero('PAT_OK', sin_len)
                        self._pat_buscar_color(r_out, g_out, b_out,
                                               valido_out)
                    self.si('PAT_OK', hay_stream)
                self.si('OCG_PROPS_OFF', con_tipo)
            self.si_cero('OCG_PROPS_OFF', lambda: None) if False else None
            # si habia /Filter se salta; si no, con_tipo comprueba GO
            self.si('OCG_PROPS_OFF', sin_filter)
        self.si('RT_OK', localizado)

    def preparar_form(self):
        """Resuelve el Form que pide el operando actual de `Do`.

        Con FORM_DIRECTO el objeto ya viene en RT_SM_OBJ (el grupo de una
        máscara suave) y no se busca por nombre.

        Entradas: FORM_CURRES (posicion de /Resources activa), NAME_LEN y
        NAME_HASH (nombre capturado tras `/`).  Salidas: FORM_OK, FORM_OBJ,
        FORM_OFF, FORM_RESPOS, MATS0..5/MATM0..5 (matriz /Matrix en Q8.8 con
        signo, identidad por defecto) y BBOX_S/M0..3.  No carga el stream:
        eso lo hace `cargar_form_stream` solo en un fallo de cache.
        """
        b = self.b
        c = self.c
        self._asegurar_celdas('FORM_DIRECTO', 'RT_SM_OBJ',
                              *('MATV%d' % i for i in range(6)),
                              *('BBOX_V%d' % i for i in range(4)))
        # el mismo nombre en los mismos recursos es el mismo formulario
        self.poner('MEMO_F', 0)
        if self.memo is not None:
            self.si_cero('FORM_DIRECTO',
                         lambda: self.memo.forma_busca(c['MEMO_F']))
        self.copiar('MEMO_F', 'MEMO_G')
        self.si_cero('MEMO_G', self._mirar_form)

    def _mirar_form(self):
        b = self.b
        c = self.c
        for n in ('FORM_OK', 'FORM_OK2', 'FORM_OBJ', 'FORM_OFF',
                  'FORM_RESPOS'):
            b.clear(c[n])
        self.poner('FORM_OCULTO', 0)
        self.poner('FORM_BBOX_OK', 0)
        for n in ('FORM_GRUPO_S', 'FORM_GRUPO_I', 'FORM_GRUPO_K',
                  'FORM_GRUPO_CS'):
            b.clear(c[n])
        # identidad por defecto para /Matrix
        for i in range(6):
            b.clear(c['MATS%d' % i])
            b.clear(c['MATM%d' % i])
        self.poner('MATM0', 256)
        self.poner('MATM3', 256)
        self._asegurar_celdas(*('MATV%d' % i for i in range(6)),
                              *('BBOX_V%d' % i for i in range(4)))
        for i in range(6):
            b.clear(c['MATV%d' % i])
        for i in (0, 3):        # 10^8 = 100 * 1000 * 1000
            self.poner('MAT_TMP', 100)
            for _ in range(6):
                self.poner('MAT_DIG', 0)
                self.mul10_sumar('MAT_TMP', 'MAT_DIG')
            self.copiar('MAT_TMP', 'MATV%d' % i)
        for i in range(4):
            b.clear(c['BBOX_S%d' % i])
            b.clear(c['BBOX_M%d' % i])
        self._asegurar_celdas('FORM_DIRECTO', 'RT_SM_OBJ')
        def directo():
            self.copiar('RT_SM_OBJ', 'FORM_OBJ')
            self.poner('FORM_OK2', 1)
        self.si('FORM_DIRECTO', directo)
        # /XObject en los recursos actuales
        def por_nombre():
            self.scan_key('FORM_CURRES', b'/XObject', b'endobj', 'RES_POS',
                          'RES_FOUND')
            def hay_xobject():
                self.saltar_ws('RES_POS')
                self.resolver_valor_dict('RES_POS', 'X_DICT', 'X_OK')
                def dict_ok():
                    # buscar_nombre_ref ya resuelve la referencia N G R y deja
                    # en FORM_OBJ el offset del objeto (no el numero de objeto).
                    self.buscar_nombre_ref('X_DICT', 'FORM_OBJ', 'FORM_OK2')
                self.si('X_OK', dict_ok)
            self.si('RES_FOUND', hay_xobject)
        self.si_cero('FORM_DIRECTO', por_nombre)
        self.copiar('FORM_OK2', 'X_TMP')
        def resolvio():
            # Bug historico: se llamaba otra vez a buscar_off(FORM_OBJ),
            # tratando el offset como numero de objeto.  FORM_OBJ ya es el
            # offset resuelto; se copia directamente a FORM_OFF.
            self.copiar('FORM_OBJ', 'FORM_OFF')
            # comprobar /Subtype /Form
            self.scan_key_dict('FORM_OFF', b'/Subtype', 'RES_POS',
                               'RES_FOUND')
            def hay_subtipo():
                self.saltar_ws('RES_POS')
                self.leer_pdf('RES_POS', 'DO_C')
                self.igual('DO_C', 47, 'F1')
                def barra():
                    b.add(c['RES_POS'], 1)
                    self.consumir_palabra('RES_POS', b'Form', 'DO_OK')
                    def es_form():
                        self.poner('FORM_OK', 1)
                    self.si('DO_OK', es_form)
                self.si('F1', barra)
            self.si('RES_FOUND', hay_subtipo)
            # la celda de un mosaico no lleva /Subtype
            self.si('FORM_DIRECTO', lambda: self.poner('FORM_OK', 1))
            # /Matrix [a b c d e f]; no vale la de un patrón de /Resources
            self.scan_key_dict('FORM_OFF', b'/Matrix', 'RES_POS',
                               'RES_FOUND')
            def hay_matriz():
                self.saltar_ws('RES_POS')
                self.resolver_ref_en('RES_POS')
                self.leer_pdf('RES_POS', 'DO_C')
                self.igual('DO_C', 91, 'F1')
                def corchete():
                    b.add(c['RES_POS'], 1)
                    self.leer_lista_num('RES_POS', 6, lambda i: (
                        self.copiar('NR_S', 'MATS%d' % i),
                        self.copiar('NR_M', 'MATM%d' % i),
                        self.copiar('MAT_V8', 'MATV%d' % i)))
                self.si('F1', corchete)
            self.si('RES_FOUND', hay_matriz)
            # /BBox [x0 y0 x1 y1]
            self.scan_key_dict('FORM_OFF', b'/BBox', 'RES_POS',
                               'RES_FOUND')
            def hay_bbox():
                self.saltar_ws('RES_POS')
                self.resolver_ref_en('RES_POS')
                self.leer_pdf('RES_POS', 'DO_C')
                self.igual('DO_C', 91, 'F1')
                def corchete():
                    b.add(c['RES_POS'], 1)
                    self.leer_lista_num('RES_POS', 4, lambda i: (
                        self.copiar('NR_S', 'BBOX_S%d' % i),
                        self.copiar('NR_M', 'BBOX_M%d' % i),
                        self.copiar('MAT_V8', 'BBOX_V%d' % i)))
                    self.poner('FORM_BBOX_OK', 1)
                self.si('F1', corchete)
            self.si('RES_FOUND', hay_bbox)
            # /Group del Form (transparencia, aislado, knockout, CS).
            self.emitir_extraer_grupo_de('FORM_OFF', 'FORM_GRUPO_S',
                                         'FORM_GRUPO_I', 'FORM_GRUPO_K',
                                         'FORM_GRUPO_CS', parada=b'stream')
            # /Resources del Form; si no trae, hereda los del padre.
            self.scan_key_dict('FORM_OFF', b'/Resources', 'RES_POS',
                               'RES_FOUND')
            def hay_res():
                self.saltar_ws('RES_POS')
                self.resolver_valor_dict('RES_POS', 'FORM_RESPOS', 'FORM_OK2')
            def sin_res():
                self.copiar('FORM_CURRES', 'FORM_RESPOS')
            self.si('RES_FOUND', hay_res)
            self.si_cero('RES_FOUND', sin_res)
            # /OC: si el Form pertenece a una capa oculta no se ejecuta.
            # Acepta OCG u OCMD (referencia o diccionario directo) mediante
            # el evaluador runtime emitir_ocg_eval_valor_pdf.
            self.scan_key_dict('FORM_OFF', b'/OC', 'RES_POS',
                               'RES_FOUND')
            def hay_oc():
                self.copiar('RES_POS', 'OCG_EVAL_POS')
                self.emitir_ocg_eval_valor_pdf('OCG_EVAL_POS', 'OCG_VIS')
                self.es_cero('OCG_VIS', 'OCG_OK')
                def oculto():
                    self.poner('FORM_OCULTO', 1)
                self.si('OCG_OK', oculto)
            self.si('RES_FOUND', hay_oc)
        self.si('X_TMP', resolvio)

        # lo que no está en el fichero tal cual (objetos de un /ObjStm) puede
        # cambiar de sitio: eso no se apunta
        def apunta():
            self.poner('MEMO_G', 1)
            for n in ('FORM_CURRES', 'FORM_OFF', 'FORM_RESPOS'):
                self.menor(n, 'LENR', 'MEMO_K')
                self.y('MEMO_G', 'MEMO_K', 'MEMO_G')
            self.si('MEMO_G', self.memo.forma_apunta)
        if self.memo is not None:
            self.si_cero('FORM_DIRECTO', apunta)
        self.poner('MEMO_G', 0)

    # --- Form con filtros que no son Flate a secas, sin búfer intermedio ---
    def _fs_layout(self, k):
        return filtros_stream.disposicion_flujo(
            {2: 'asciihex', 3: 'ascii85', 4: 'runlength', 5: 'lzw'}[k],
            work=FILT_WORK)

    def _fs_entrada(self, bb, out, ok):
        """Otro octeto del fichero, hasta FS_REM"""
        c = self.c
        bb.clear(out)
        bb.clear(ok)

        def entero():
            inflate.leer_dinamico(bb, PDF_BASE, c['FS_POS'], out, c['DTMP'])
            bb.sub(out, 1)
            bb.add(c['FS_POS'], 1)

        def hay():
            self._si_addr(self.rango, lambda: self._emitir_byte_rango(
                bb, out, None))
            self._si_cero_addr(self.rango, entero)
            bb.sub(c['FS_REM'], 1)
            bb.set(ok, 1)
        self.si('FS_REM', hay)

    def _fs_siguiente(self, cual, clases):
        """FS_B, FS_BOK: lo siguiente que da el filtro de la celda `cual`"""
        c = self.c
        self.poner('FS_BOK', 0)
        for k in clases:
            self.igual(cual, k, 'FS_T')
            self.si('FS_T', lambda k=k: filtros_stream.siguiente_flujo(
                self.b, self._fs_layout(k),
                {2: 'asciihex', 3: 'ascii85', 4: 'runlength', 5: 'lzw'}[k],
                entrada=self._fs_entrada, out=c['FS_B'], ok=c['FS_BOK']))

    def _fs_clasifica(self, off_nombre):
        """FS_OK si la cadena se puede leer a chorro y no lleva predictor.

        El contenido de la página puede estar a medias: se guarda lo suyo."""
        b = self.b
        guarda = ('OK', 'FM', 'FK', 'PREK', 'PRED', 'EARLY', 'COLORS',
                  'COLUMNS', 'N', 'SFIN')
        for n in guarda:
            self.copiar('CS_' + n, 'FG_' + n)
        self._cs_clasificar_stream(off_nombre)
        for n in ('OK', 'FM', 'FK', 'PREK', 'PRED', 'EARLY'):
            self.copiar('CS_' + n, 'FS_' + n)
        # dos Flate: aquí, solo si es cosa de poco
        self.igual('FS_PREK', 1, 'FS_DOS')
        self.y('FS_DOS', 'FS_OK', 'FS_DOS')
        self.si('FS_DOS', lambda: self.poner('FS_OK', 0))
        for n in guarda:
            self.copiar('FG_' + n, 'CS_' + n)
        self.igual('FS_PRED', 1, 'FS_F')
        self.si_cero('FS_F', lambda: self.poner('FS_OK', 0))

        def prepara():
            self.copiar('ST_LEN', 'FS_REM')
            self.copiar('ST_DPOS', 'FS_POS')
            for k in (2, 3, 4, 5):
                L = self._fs_layout(k)
                for i in range(4):
                    b.clear(L['A'] + i)
                filtros_stream.iniciar_flujo(
                    b, L, {2: 'asciihex', 3: 'ascii85', 4: 'runlength',
                           5: 'lzw'}[k],
                    early_change_cell=self.c['FS_EARLY'])
        self.si('FS_OK', prepara)

    def _fs_copia(self, base, max_len):
        """Un filtro que no es Flate: todo a la zona de los Form"""
        b, c = self.b, self.c
        self.copiar('FORM_CAP', 'RSO_REM')
        if max_len is not None and max_len < FORM_CONTENT_MAX:
            self.poner('RSO_REM', max_len)
        self.copiar('FORM_DSTOFF', 'FL_OUT')
        self._si_addr(self.rango,
                      lambda: self._preparar_lectura_rango('ST_DPOS'))
        self.poner('FS_SIG', 1)

        def otro():
            self._fs_siguiente('FS_FK', (2, 3, 4, 5))
            self.copiar('FS_BOK', 'FS_SIG')

            def cabe():
                self.dyn_escribir(base, 'FL_OUT', 'FS_B')
                b.add(c['FL_OUT'], 1)
                b.sub(c['RSO_REM'], 1)

            def sobra():
                self.poner('ST_TRUNC', 1)
                self.poner('FS_SIG', 0)
                self.poner('FS_BOK', 0)

            def hay():
                self.es_cero('RSO_REM', 'FS_F')
                self.si('FS_F', sobra)
                self.si('FS_BOK', cabe)
            self.si('FS_BOK', hay)
        b.while_(c['FS_SIG'], otro)
        self.copiar('FL_OUT', 'FORM_LEN')
        self.restar('FORM_LEN', 'FORM_DSTOFF')
        self.poner('ST_OK', 1)

        def corta():
            self.poner('ST_OK', 0)
            self.poner('FORM_LEN', 0)
        self.si('ST_TRUNC', corta)

    def cargar_form_stream(self, max_len=None, base=None):
        """Descomprime/copia el stream del Form actual a FORM_CONTENT_BASE.

        Usa FORM_OFF (objeto Form), FORM_DSTOFF (indice inicial absoluto en el
        buffer combinado de Forms) y deja FORM_LEN con la longitud producida.
        Con `max_len` acota la salida (lo usa el render de /AP): el inflate se
        corta con `max_salida` y el camino plano no copia si ST_LEN supera el
        tope; en ambos casos el exceso deja ST_TRUNC=1, ST_OK=0 y FORM_LEN=0.
        """
        b = self.b
        c = self.c
        if base is None:
            base = FORM_CONTENT_BASE
        self.poner('FORM_LEN', 0)
        self.quita_texto('FORM_OFF')
        self.scan_key('FORM_OFF', b'stream', b'endobj', 'ST_POS', 'ST_FOUND')
        self.poner('ST_OK', 0)
        self.poner('ST_TRUNC', 0)
        if max_len is not None:
            self.poner('ST_MAXLEN', int(max_len))
            self.poner('ST_TRUNC', 0)
            self.copiar('FORM_DSTOFF', 'ST_MAXOUT')
            self.sumar('ST_MAXLEN', 'ST_MAXOUT')
        def hay_stream():
            self.copiar('ST_POS', 'ST_DPOS')
            self.leer_pdf('ST_DPOS', 'ST_C')
            self.igual('ST_C', 13, 'ST_F1')
            def cr():
                b.add(c['ST_DPOS'], 1)
                self.leer_pdf('ST_DPOS', 'ST_C')
                self.igual('ST_C', 10, 'ST_F2')
                def lf():
                    b.add(c['ST_DPOS'], 1)
                self.si('ST_F2', lf)
            self.si('ST_F1', cr)
            self.no('ST_F1', 'ST_F3')
            def no_cr():
                self.igual('ST_C', 10, 'ST_F4')
                def lf():
                    b.add(c['ST_DPOS'], 1)
                self.si('ST_F4', lf)
            self.si('ST_F3', no_cr)
            self.leer_longitud_clave('FORM_OFF', 'ST_LEN', 'ST_LOK')
            def sin_len():
                self.poner('ST_LEN', 0)
            self.si_cero('ST_LOK', sin_len)
            # Límites por Form: LIM1 = bytes restantes del PDF desde DPOS;
            # LIM2 = cupo del slot de Form (FORM_CAP).
            self.poner('LIM1', 0)
            self.poner('LIM2', 0)
            self.poner('ST_NOCABE', 0)
            self.menor('ST_DPOS', 'LENR', 'ST_DPOSOK')
            def preparar_form():
                self.copiar('LENR', 'LIM1')
                self.restar('LIM1', 'ST_DPOS')
                self.copiar('FORM_CAP', 'LIM2')
                self.menor('LIM1', 'ST_LEN', 'F1')
                def cap1():
                    self.copiar('LIM1', 'ST_LEN')
                self.si('F1', cap1)
                self.menor('LIM2', 'ST_LEN', 'F1')
                def cap2():
                    self.copiar('LIM2', 'ST_LEN')
                    self.poner('ST_NOCABE', 1)
                self.si('F1', cap2)
            self.si('ST_DPOSOK', preparar_form)
            self.si_cero('ST_DPOSOK', lambda: b.clear(c['ST_LEN']))
            self._hook_cifrado_stream_bf('stream', 'FORM_OBJ',
                                         'ST_DPOS', 'ST_LEN')
            self.es_flate_simple('FORM_OFF', 'ST_FLATE')
            for n in ('OK', 'FM', 'FK', 'PREK', 'DOS'):
                self.poner('FS_' + n, 0)

            def otros():
                self._fs_clasifica('FORM_OFF')

                def vale():
                    self.si_cero('FS_FM', lambda: self.poner('ST_FLATE', 1))

                def nada():
                    for n in ('FM', 'FK', 'PREK'):
                        self.poner('FS_' + n, 0)
                self.si('FS_OK', vale)
                self.si_cero('FS_OK', nada)
            if self.rango is not None:
                self.si_cero('ST_FLATE', otros)
            def truncado():
                self.poner('ST_TRUNC', 1)
                self.poner('ST_OK', 0)
                self.poner('FORM_LEN', 0)
            def comprimido():
                tope = int(max_len) if max_len is not None else FORM_CONTENT_MAX

                def de_texto():
                    self._flujo_flate(base, 'FORM_DSTOFF', 'FL_OUT',
                                      max_salida=tope)

                def directo():
                    self.poner('ST_TRUNC', 0)
                    if tope >= FORM_CONTENT_MAX:
                        self.copiar('FORM_CAP', 'RSO_REM')
                    else:
                        self.poner('RSO_REM', tope)
                    self.sumar('FORM_DSTOFF', 'RSO_REM')
                    # /Length puede mentir: si así no acaba, hasta donde llegue
                    self.copiar('ST_LEN', 'RSO_LEN')
                    self.es_cero('ST_LEN', 'RS_F1')
                    self.si('RS_F1', lambda: self.copiar('LENR', 'RSO_LEN'))
                    self.poner('RSO_OTRA', 1)

                    def intenta():
                        self.poner('RSO_OTRA', 0)
                        self.descomprime('ST_DPOS', 'RSO_LEN', base,
                                         'FORM_DSTOFF', 'RSO_REM')
                        self.menor('IA_SA', 'RSO_REM', 'RS_F1')
                        self.menor('RSO_LEN', 'LENR', 'RS_F2')
                        self.y('RS_F1', 'RS_F2', 'RS_F1')
                        self.si_cero('IA_FIN', lambda: self.copiar(
                            'RS_F1', 'RSO_OTRA'))
                        self.copiar('LENR', 'RSO_LEN')
                    b.while_(c['RSO_OTRA'], intenta)
                    self.copiar('IA_SA', 'FL_OUT')
                    self.igual_celdas('IA_SA', 'RSO_REM', 'RS_F1')
                    self.es_cero('IA_FIN', 'RS_F2')
                    self.y('RS_F1', 'RS_F2', 'ST_TRUNC')
                if self.infla2 is None:
                    de_texto()
                else:
                    self.copiar('FS_PREK', 'RSO_TMP')
                    self.si_cero('RSO_TMP', directo)
                    self.si('RSO_TMP', de_texto)
                self.copiar('FL_OUT', 'FORM_LEN')
                self.restar('FORM_LEN', 'FORM_DSTOFF')
                self.poner('ST_OK', 1)
                def corta():
                    self.poner('ST_OK', 0)
                    self.poner('FORM_LEN', 0)
                self.si('ST_TRUNC', corta)
            self.si('ST_FLATE', comprimido)
            self.poner('FS_PREK', 0)
            if self.rango is not None:
                self.si('FS_FM', lambda: self._fs_copia(base, max_len))
            def plano():
                def copiar_plano():
                    self.copiar('ST_DPOS', 'ST_SRC')
                    self.copiar('FORM_DSTOFF', 'ST_DST')
                    self.copiar('ST_LEN', 'ST_REM')
                    def copia():
                        self.leer_pdf('ST_SRC', 'ST_C')
                        self.dyn_escribir(base, 'ST_DST', 'ST_C')
                        b.add(c['ST_SRC'], 1)
                        b.add(c['ST_DST'], 1)
                        b.sub(c['ST_REM'], 1)
                    b.while_(c['ST_REM'], copia)
                    self.copiar('ST_LEN', 'FORM_LEN')
                    if b:
                        def ok():
                            self.poner('ST_OK', 1)
                        self.si('ST_DPOSOK', ok)
                if max_len is not None:
                    self.menor('ST_MAXLEN', 'ST_LEN', 'ST_F2')
                    b.clear(c['ST_F1'])
                    b.copy(c['ST_F2'], c['ST_F1'], c['T4'])
                    # si max_len < ST_LEN -> ST_TRUNC=1 y no copiar
                    def demasiado():
                        self.poner('ST_TRUNC', 1)
                    b.if_(c['ST_F2'], demasiado)
                    def cabe():
                        copiar_plano()
                    b.if_zero(c['ST_F1'], cabe, c['T3'])
                else:
                    copiar_plano()
            def generico():
                self.emitir_pipeline('FORM_OFF', 'ST_DPOS', 'ST_LEN')
                def okp():
                    if max_len is not None:
                        # La salida del pipeline (acotada a CAP_FILTRO)
                        # tampoco puede superar max_len.
                        self.menor('ST_MAXLEN', 'FT_CLEN', 'ST_F2')
                        b.clear(c['ST_F1'])
                        b.copy(c['ST_F2'], c['ST_F1'], c['T4'])
                        def demasiado():
                            self.poner('ST_TRUNC', 1)
                            self.poner('FORM_LEN', 0)
                            self.poner('ST_OK', 0)
                        b.if_(c['ST_F2'], demasiado)
                        def cabe():
                            self.volcar_flat_a_form(base)
                        b.if_zero(c['ST_F1'], cabe, c['T3'])
                    else:
                        # Tambien sin max_len: la salida del pipeline no
                        # puede desbordar el slot de FORM_CONTENT_MAX bytes.
                        self.menor('FT_CLEN', 'FORM_CAP', 'FT_F2')
                        def cabe_normal():
                            self.volcar_flat_a_form(base)
                        def no_cabe_normal():
                            self.poner('ST_TRUNC', 1)
                            self.poner('ST_OK', 0)
                            self.poner('FORM_LEN', 0)
                        self.si('FT_F2', cabe_normal)
                        self.si_cero('FT_F2', no_cabe_normal)
                if max_len is None:
                    # si no cabe ahí, que se lea a trozos
                    self.o('FT_LLENO', 'FT_ERR', 'FT_F2')
                    self.y('FT_F2', 'FS_DOS', 'FT_F2')
                    self.si('FT_F2', lambda: (self.poner('FT_OK', 0),
                                              self.poner('ST_NOCABE', 1)))
                self.si('FT_OK', okp)
                self.si('FT_SIN', plano)
                def sin_ok():
                    self.poner('FORM_LEN', 0)
                self.si('FT_ERR', sin_ok)
            self.sumar('FS_FM', 'ST_FLATE')
            self.si_cero('ST_FLATE', generico)
            if max_len is not None:
                def trunc_ok():
                    self.poner('ST_OK', 0)
                    self.poner('FORM_LEN', 0)
                b.if_(c['ST_TRUNC'], trunc_ok)
        self.si('ST_FOUND', hay_stream)
        # ST_OK es la salida de exito que leen ejecutar_do (lector.py) y
        # anotaciones.py; no debe limpiarse aqui.
        for n in ('ST_FOUND', 'ST_F1', 'ST_F3', 'ST_FLATE', 'ST_Z',
                  'ST_LFN', 'ST_LFOUND', 'ST_F2', 'ST_F4'):
            if n in c:
                b.clear(c[n])

    def _parsear_grupo_en_pos(self, pos_nombre, s_out, i_out, k_out,
                              cs_out, parada):
        """Parsea el valor /Group situado en `pos_nombre` (tras la clave)."""
        b = self.b
        c = self.c
        self.saltar_ws(pos_nombre)
        self.resolver_valor_dict(pos_nombre, 'PG_TMP', 'PG_OK')

        def dict_ok():
            def campos(stop):
                # /S /Transparency
                self.scan_key('PG_TMP', b'/S', stop, 'PG_POS', 'PG_FOUND')
                def hay_s():
                    self.saltar_ws('PG_POS')
                    self.leer_pdf('PG_POS', 'PG_CH')
                    self.igual('PG_CH', 47, 'PG_F1')
                    def barra():
                        b.add(c['PG_POS'], 1)
                        self.consumir_palabra('PG_POS', b'Transparency', 'PG_OK')
                        def marca():
                            self.poner(s_out, 1)
                        self.si('PG_OK', marca)
                    self.si('PG_F1', barra)
                self.si('PG_FOUND', hay_s)
                # /I true
                self.scan_key('PG_TMP', b'/I', stop, 'PG_POS', 'PG_FOUND')
                def hay_i():
                    self.saltar_ws('PG_POS')
                    self.leer_pdf('PG_POS', 'PG_CH')
                    self.igual('PG_CH', 116, 'PG_F1')
                    def si_true():
                        self.consumir_palabra('PG_POS', b'true', 'PG_OK')
                        def marca():
                            self.poner(i_out, 1)
                        self.si('PG_OK', marca)
                    self.si('PG_F1', si_true)
                self.si('PG_FOUND', hay_i)
                # /K true
                self.scan_key('PG_TMP', b'/K', stop, 'PG_POS', 'PG_FOUND')
                def hay_k():
                    self.saltar_ws('PG_POS')
                    self.leer_pdf('PG_POS', 'PG_CH')
                    self.igual('PG_CH', 116, 'PG_F1')
                    def si_true():
                        self.consumir_palabra('PG_POS', b'true', 'PG_OK')
                        def marca():
                            self.poner(k_out, 1)
                        self.si('PG_OK', marca)
                    self.si('PG_F1', si_true)
                self.si('PG_FOUND', hay_k)
                # /CS /DeviceGray|/DeviceRGB|/DeviceCMYK (o /G,/RGB,/CMYK)
                self.scan_key('PG_TMP', b'/CS', stop, 'PG_POS', 'PG_FOUND')
                def hay_cs():
                    self.saltar_ws('PG_POS')
                    self.leer_pdf('PG_POS', 'PG_CH')
                    self.igual('PG_CH', 47, 'PG_F1')
                    def nombre_cs():
                        b.add(c['PG_POS'], 1)
                        self.copiar('PG_POS', 'PG_F2')
                        for palabra, valor in ((b'DeviceGray', 1),
                                               (b'DeviceRGB', 2),
                                               (b'DeviceCMYK', 3),
                                               (b'G', 1), (b'RGB', 2),
                                               (b'CMYK', 3)):
                            self.copiar('PG_F2', 'PG_POS')
                            self.consumir_palabra('PG_POS', palabra, 'PG_OK')
                            def marca(valor=valor):
                                self.poner(cs_out, valor)
                            self.si('PG_OK', marca)
                    self.si('PG_F1', nombre_cs)
                self.si('PG_FOUND', hay_cs)

            if parada == b'stream':
                # En un Form, si /Group es inline el diccionario termina
                # antes de `stream`; si es una referencia a otro objeto,
                # termina en el `endobj` de ese objeto.
                self.saltar_ws('PG_TMP')
                self.leer_pdf('PG_TMP', 'PG_CH')
                self.igual('PG_CH', 60, 'PG_F1')
                def es_inline():
                    campos(b'stream')
                def es_ref():
                    campos(b'endobj')
                self.si('PG_F1', es_inline)
                self.es_cero('PG_F1', 'PG_F2')
                self.si('PG_F2', es_ref)
            else:
                campos(parada)

        self.si('PG_OK', dict_ok)
        b.clear(c['PG_POS'])
        b.clear(c['PG_FOUND'])
        b.clear(c['PG_F1'])
        b.clear(c['PG_F2'])
        b.clear(c['PG_F3'])
        b.clear(c['PG_TMP'])
        b.clear(c['PG_OK'])

    def emitir_extraer_grupo_de(self, start_nombre, s_out, i_out, k_out,
                                cs_out, parada=None):
        """Lee el diccionario /Group de un objeto (pagina o Form XObject).

        `start_nombre` es la posicion inicial del objeto/posicion del dict.  La
        clave `/Group` puede ser un diccionario inline o una referencia a otro
        objeto.  Salidas: s=1 si `/S /Transparency`, i=1 si `/I true`, k=1 si
        `/K true`, cs 1=Gray, 2=RGB, 3=CMYK (0 si no consta).  Sirve tanto para
        el objeto de pagina como para Forms anidados.
        """
        b = self.b
        c = self.c
        for z in (s_out, i_out, k_out, cs_out):
            self.poner(z, 0)
        if parada is None:
            parada = b'endobj'
        self.scan_key_dict(start_nombre, b'/Group', 'PG_POS', 'PG_FOUND')

        def hay_group():
            self._parsear_grupo_en_pos('PG_POS', s_out, i_out, k_out, cs_out,
                                       parada)
        self.si('PG_FOUND', hay_group)
        b.clear(c['PG_POS'])
        b.clear(c['PG_FOUND'])

    def emitir_grupo_pagina(self):
        """Extrae /Group de la pagina (heredado por /Parent) a PG_S/I/K/CS."""
        b = self.b
        c = self.c
        for z in ('PG_S', 'PG_I', 'PG_K', 'PG_CS'):
            self.poner(z, 0)
        self._buscar_heredado('PAGEOFF', b'/Group', 'PG_GPOS', 'PG_GFOUND')
        def hay():
            self._parsear_grupo_en_pos('PG_GPOS', 'PG_S', 'PG_I', 'PG_K',
                                       'PG_CS', b'endobj')
        self.si('PG_GFOUND', hay)
        b.clear(c['PG_GPOS'])
        b.clear(c['PG_GFOUND'])

    def _quitar_cifrado(self):
        """Documento cifrado: lo descifra en la cinta, de una vez y para toda la
        sesión (cifra_rt.py).  Hace falta el PDF entero; si llegaba por rangos,
        se pide, y desde aquí es como si no los hubiera.  Nada cambia de sitio:
        la tabla de objetos sigue valiendo.

        CIFRADO se queda a 1 si no cabe o no se sabe quitar el cifrado.  DESCIF
        dice si ya se ha hecho (1) o no se ha podido (2): al reconstruir la xref
        se vuelve a encontrar /Encrypt.
        """
        if self.cifra is None:
            return
        b, c = self.b, self.c

        def por_rangos():
            self.poner('CI_A', PDF_MAX)
            self.menor('LENR', 'CI_A', 'CI_B')

            def entero():
                self.poner('CI_A', 0)
                self._pedir_rango('CI_A', largo='LENR')
                b.clear(self.rango)
                self.copiar('LENR', 'AUX_B0')
            self.copiar('CI_B', 'CI_A')
            self.si('CI_A', entero)
            self.si_cero('CI_B', a_bodega)

        def a_bodega():
            """No cabe: copia aparte"""
            self.poner('CI_A', _bodega.MAX)
            self.menor('LENR', 'CI_A', 'CI_B')

            def todas():
                self.poner('BO_POS', 0)
                self._traer_rango('BO_POS', None, None, todo=True)
            self.copiar('CI_B', 'CI_A')
            self.si('CI_A', todas)

        def intenta():
            self.poner('DESCIF', 2)
            self.poner('CI_B', 1)
            if self.rango is not None:
                self._si_addr(self.rango, por_rangos)

            def descifra():
                self.cifra(c['LENR'], c['CI_B'])

                def hecho():
                    self.poner('DESCIF', 1)
                    self.poner('OS_CACHED', 0)
                self.si('CI_B', hecho)
            self.si('CI_B', descifra)
        self.es_cero('DESCIF', 'CI_A')
        self.y('CIFRADO', 'CI_A', 'CI_B')
        self.copiar('CI_B', 'CI_A')
        self.si('CI_A', intenta)
        self.igual('DESCIF', 1, 'CI_A')
        self.si('CI_A', lambda: self.poner('CIFRADO', 0))

    def emitir_parser(self, solo_anotaciones=False):
        b = self.b
        c = self.c
        self.emitir_inicio()
        # CONSULTA = (PAGINA == 0): solo contar páginas.
        self.poner('CONSULTA', 1)
        b.clear(c['T6'])
        b.copy(self.pagina, c['T6'], c['T7'])
        self.b.if_(c['T6'], lambda: b.clear(c['CONSULTA']))
        b.clear(c['T7'])

        def cargar_y_xref():
            if self.rango is not None:
                b.clear(self.rango)
                b.copy(self.rango_host, self.rango, c['T3'])
                def con_rango():
                    pass
                def no_rango():
                    b.at(PDF_BASE)
                    b.emit(',[>>,]<<[<<]>>')
                    b.pos = b._fis(PDF_BASE)
                self._si_addr(self.rango, con_rango)
                self._si_cero_addr(self.rango, no_rango)
            else:
                b.at(PDF_BASE)
                b.emit(',[>>,]<<[<<]>>')
                b.pos = b._fis(PDF_BASE)
            if self.rango is not None:
                def len_rango():
                    b.clear(c['LEN'])
                    b.copy(self.tamano, c['LEN'], c['T3'])
                    self.copiar('LEN', 'LENR')
                    self._quiza_entero()
                self._si_addr(self.rango, len_rango)
                def len_sin_rango():
                    self.poner('LEN', 0)
                    if self.len_addr is not None:
                        b.clear(c['T3'])
                        b.copy(self.len_addr, c['LEN'], c['T3'])
                self._si_cero_addr(self.rango, len_sin_rango)
            else:
                self.poner('LEN', 0)
                if self.len_addr is not None:
                    b.clear(c['T3'])
                    b.copy(self.len_addr, c['LEN'], c['T3'])
            b.clear(c['T3'])
            self.es_cero('LEN', 'F1')
            def sin_len():
                self.medir_pdf()
            self.si('F1', sin_len)
            self.copiar('LEN', 'LENR')
            self.buscar_startxref()
            self.poner('VALIDO', 0)
            self.es_cero('AFTER', 'F1')
            self.no('F1', 'F2')
            def hay_after():
                self.copiar('AFTER', 'POS')
                self.leer_entero('POS', 'XOFF', 'N_OK')
                def xoff_ok():
                    self.poner('ROOTS', 0)
                    self.poner('ROOT', 0)
                    self.poner('CHAINC', 0)
                    b.set(c['FLAG'], 1)
                    def vuelta():
                        b.clear(c['FLAG'])
                        self.parsear_una_seccion()
                        # Corta bucles de /Prev: si PREVX == XOFF (o PREVX==0),
                        # no se sigue; tope de cadena 32.
                        self.celdas_iguales('XOFF', 'PREVX', 'LIM2')
                        self.no('LIM2', 'F6')
                        self.es_cero('PREVX', 'F1')
                        self.menor('CHAINC', 'C32', 'F2')
                        self.y('CHAIN', 'F2', 'F3')
                        self.no('F1', 'F4')
                        self.y('F3', 'F4', 'F5')
                        self.y('F5', 'F6', 'LIM1')
                        def siguiente():
                            self.copiar('PREVX', 'XOFF')
                            b.add(c['CHAINC'], 1)
                            b.set(c['FLAG'], 1)
                        self.si('LIM1', siguiente)
                        b.clear(c['CHAIN'])
                    b.while_(c['FLAG'], vuelta)
                    self.poner('VALIDO', 1)
                    self.es_cero('ROOTS', 'F1')
                    def sin_root():
                        self.poner('VALIDO', 0)
                    self.si('F1', sin_root)
                self.si('N_OK', xoff_ok)
            self.si('F2', hay_after)

        if self.primera is not None:
            b.if_(self.primera, cargar_y_xref)
        else:
            cargar_y_xref()
        if self.rango is not None:
            self._si_addr(self.rango, lambda: self.si_cero(
                'EN_BODEGA', self._quiza_entero))
        # Copias de objetos comprimidos (resolver_objstm): se direccionan a
        # continuacion del fichero.  Con el PDF entero en la cinta quedan ahi
        # mismo; en modo rangos, en PDF_BASE[PDF_MAX..), fuera de las ventanas.
        self.copiar('LENR', 'LEN')
        self.poner('AUX_REL', 0)
        self.copiar('LENR', 'AUX_B0')
        if self.rango is not None:
            self._si_addr(self.rango, lambda: self.poner('AUX_B0', PDF_MAX))
        # Todo el analizador comprueba `pos < LEN` antes de leer: si puede
        # haber objetos comprimidos, LEN incluye su zona (LENR es el tamano
        # del fichero).
        def con_aux():
            self.sumar('C_AUXMAX', 'LEN')
        self.si('NXS', con_aux)
        self._pagina_con_cache()
        self.es_cero('PAGEFOUND', 'F1')
        def con_pagina():
            self.poner('OK', 1)
            self.poner('BLANCA', 0)
            if not solo_anotaciones:
                def contenido():
                    # En un acierto de la caché persistente de páginas,
                    # PAGEOFF, MediaBox, /Resources y /Group ya están
                    # copiados de la tabla lineal: solo falta extraer y
                    # descomprimir /Contents.
                    self.emitir_contenidos_stream()
                    self.poner('PG_LEIDO', 0)
                    def miss_pagina():
                        self.emitir_grupo_pagina()
                        self.emitir_resolver_recursos_pagina()
                        self._si_cero_addr(c['CONSULTA'],
                                           self._pagina_cache_guardar)
                    self._si_cero_addr(c['PC_FOUND'], miss_pagina)
                self.si_cero('CIFRADO', contenido)
            if self.al_empezar_pagina is not None:
                self.al_empezar_pagina()
        self.si('OK', lambda: None)
        self.si('BLANCA', lambda: None)
        self.es_cero('BLANCA', 'F2')
        self.y('VALIDO', 'F2', 'F3')
        self.si('PAGEFOUND', con_pagina)
        # Estado OCG de la pagina (/OCProperties -> tabla lineal) antes de
        # interpretar el contenido; en PDFs sin capas deja OCG_ACTIVO=0.
        self.si('PAGEFOUND', self.emitir_ocg_cargar)


# ---------------------------------------------------------------------------
# Resolución de recursos para sombreados, patrones y Form XObjects (Python)
# ---------------------------------------------------------------------------
# `Parser` de arriba emite el analizador en Brainfuck (xref clásica, páginas y
# contenido).  Para integrar /Shading, /Pattern y /XObject sin inflar el BF
# del lector se usa la capa Python `pdf_extra.DocumentoPDF`, que entiende PDF
# real: xref clásica, xref stream, tablas híbridas (/XRefStm), actualizaciones
# incrementales (/Prev), linealizados, object streams (/ObjStm), /Length
# indirecto, cadenas de /Filter con /DecodeParms y predictores, /Encrypt
# (detectado, sin descifrar), y herencia de /MediaBox, /CropBox, /Rotate,
# /UserUnit y /Resources.  `ResolvedorRecursos` conserva la API histórica y
# añade `geometria_pagina`, `caja_pagina`, `contenido_pagina` y
# `tokens_pagina`; el cifrado estándar (/Encrypt /Standard R2..R6, ver
# cifrado.py) se descifra en `DocumentoPDF` con `contrasena`, dejando
# `cifrado`, `descifrado`, `permisos` y `resumen_cifrado()`.  Ver
# PDF_EXTRA.md y CIFRADO.md.

import pdf_extra as _px
import imagen_stream as _ims
from pdf_extra import (NombrePDF, ReferenciaPDF, StreamPDF, LexerPDF,
                       GeometriaPagina, DocumentoPDF, ErrorPDF,
                       ErrorPDFCifrado, tokenizar_contenido)

# Alias histórico usado por algunos helpers de lector.py
_LexerPDF = LexerPDF


class _ObjetosPDF:
    """Vista tipo dict de `doc.objetos` que carga del documento bajo demanda.

    Mantiene la compatibilidad de `res.objetos[num]` / `.get(num)` con la
    versión ansiosa anterior sin renunciar a la carga perezosa de pdf_extra.
    """

    def __init__(self, doc):
        self._doc = doc

    def _carga(self, num, defecto=KeyError):
        try:
            num = int(num)
        except (TypeError, ValueError):
            if defecto is KeyError:
                raise KeyError(num)
            return defecto
        obj = self._doc._obtener_objeto(num)
        if obj is None:
            if defecto is KeyError:
                raise KeyError(num)
            return defecto
        return obj

    def __getitem__(self, num):
        return self._carga(num)

    def get(self, num, defecto=None):
        return self._carga(num, defecto)

    def __contains__(self, num):
        try:
            return self._carga(num, None) is not None
        except Exception:
            return False

    def __iter__(self):
        nums = set(self._doc.xref) | set(self._doc.objetos)
        return iter(sorted(nums))

    def __len__(self):
        return len(set(self._doc.xref) | set(self._doc.objetos))

    def keys(self):
        return list(self)

    def values(self):
        return [self.get(n) for n in self]

    def items(self):
        return [(n, self.get(n)) for n in self]


class ResolvedorRecursos:
    """Lector de objetos PDF real y resolvedor de /Resources.

    Uso:
        r = ResolvedorRecursos(datos)          # bytes del PDF
        recursos = r.recursos_pagina(1)         # dict /Resources heredado
        somb = r.recurso(recursos, 'Shading', 'Sh0')
        pat = r.recurso(recursos, 'Pattern', 'P0')
        xobj = r.recurso(recursos, 'XObject', 'Fm0')
        bytes_stream = r.datos_stream(xobj)
        geom = r.geometria_pagina(1, lado=1000)
        contenido = r.contenido_pagina(1)

    `modo_cifrado`: 'auto' (por defecto) descifra /Encrypt /Standard si
    puede (con `contrasena`) y, si no, lo marca y devuelve contenidos vacíos
    de forma limpia; 'marcar' solo detecta; 'error' lanza ErrorPDFCifrado
    si el cifrado queda bloqueado; 'ignorar' desactiva la marca.
    `contrasena` es str o bytes (vacía por defecto); se prueba como usuario
    y, si falla, como propietario.
    """

    def __init__(self, datos, modo_cifrado='auto', contrasena=b'',
                 caches=None, cache_paginas=None, cache_flujos=None,
                 cache_recursos=None):
        if not isinstance(datos, (bytes, bytearray)):
            raise TypeError('datos debe ser bytes')
        self.datos = bytes(datos)
        self.modo_cifrado = modo_cifrado
        self.doc = DocumentoPDF(
            self.datos, modo_cifrado=modo_cifrado, contrasena=contrasena,
            caches=caches, cache_paginas=cache_paginas,
            cache_flujos=cache_flujos, cache_recursos=cache_recursos)
        self.caches = self.doc.caches
        self.cache_paginas = self.doc.cache_paginas
        self.cache_flujos = self.doc.cache_flujos
        self.cache_recursos = self.doc.cache_recursos
        # Compatibilidad de atributos con la versión anterior (vista perezosa)
        self.objetos = _ObjetosPDF(self.doc)
        self.trailer = self.doc.trailer
        self.cifrado = self.doc.cifrado
        self.descifrado = self.doc.descifrado
        self.encrypt = self.doc.encrypt
        self.errores = self.doc.errores

    # -- cifrado ------------------------------------------------------------
    def exigir_descifrado(self):
        return self.doc.exigir_descifrado()

    def resumen_cifrado(self):
        """Estado de cifrado: cifrado/descifrado/soportado/motivo/permisos."""
        return self.doc.resumen_cifrado()

    # -- arbitraje BF en runtime (cifrado_bf.CifradoRuntimeBF) --------------
    def plan_cifrado_bf(self, work=None):
        return self.doc.plan_cifrado_bf(work)

    def soporta_cifrado_bf(self):
        return self.doc.soporta_cifrado_bf()

    def emitir_inicializacion_cifrado_bf(self, b, work=None):
        return self.doc.emitir_inicializacion_cifrado_bf(b, work=work)

    def emitir_descifrado_bf(self, b, **kw):
        return self.doc.emitir_descifrado_bf(b, **kw)

    def emitir_descifrado_cadena_bf(self, b, **kw):
        return self.doc.emitir_descifrado_cadena_bf(b, **kw)

    def emitir_descifrado_stream_bf(self, b, **kw):
        return self.doc.emitir_descifrado_stream_bf(b, **kw)

    def emitir_descifrado_objstm_bf(self, b, **kw):
        return self.doc.emitir_descifrado_objstm_bf(b, **kw)

    def emitir_descifrado_xref_bf(self, b, **kw):
        return self.doc.emitir_descifrado_xref_bf(b, **kw)

    @property
    def motivo_cifrado(self):
        return self.doc.motivo_cifrado

    @property
    def permisos(self):
        return self.doc.permisos

    @property
    def tipo_contrasena(self):
        return self.doc.tipo_contrasena

    # -- parseo de objetos -------------------------------------------------
    def _parsear_todo(self):
        # La carga es perezosa por xref; se conserva el método por API.
        return None

    # -- resolución de referencias ----------------------------------------
    def resolver(self, obj, _vistos=None):
        return self.doc.resolver(obj, _vistos)

    def diccionario(self, obj):
        return self.doc.diccionario(obj)

    def datos_stream(self, obj):
        """Bytes ya descomprimidos (cadena de filtros con predictores)."""
        return self.doc.datos_stream(obj)

    # -- árbol de páginas y recursos --------------------------------------
    def paginas(self):
        """Lista de (dic_pagina, herencia) en orden del documento."""
        return self.doc.paginas()

    def num_paginas(self):
        return self.doc.num_paginas()

    def recursos_pagina(self, pagina=1):
        return self.doc.recursos_pagina(pagina)

    def recurso(self, recursos, tipo, nombre):
        return self.doc.recurso(recursos, tipo, nombre)

    @staticmethod
    def _normalizar_grupo_pdf(g, resolver=None):
        if g is None:
            return None
        if isinstance(g, dict) and 'dic' in g and isinstance(g.dic, dict):
            g = g.dic
        if resolver is not None:
            try:
                g = resolver.resolver(g)
            except Exception:
                pass
        if isinstance(g, dict) and 'dic' in g and isinstance(g.dic, dict):
            g = g.dic
        if not isinstance(g, dict):
            return None
        s = str(g.get('S', 'Transparency')).lstrip('/')
        if s != 'Transparency':
            return None
        cs = g.get('CS', 'DeviceRGB')
        if isinstance(cs, (list, tuple)) and cs:
            cs = cs[0]
        if isinstance(cs, bytes):
            cs = cs.decode('latin-1', 'ignore')
        cs = str(cs).lstrip('/')
        return {'S': 'Transparency', 'I': bool(g.get('I', False)),
                'K': bool(g.get('K', False)), 'CS': cs}

    def grupo_pagina(self, pagina=1):
        """Devuelve el /Group normalizado de la pagina (o None).

        Claves: S='Transparency', I (aislado), K (knockout), CS (nombre del
        espacio de mezcla: DeviceGray/DeviceRGB/DeviceCMYK u otro).  Acepta
        /Group como diccionario directo o referencia indirecta.
        """
        try:
            par = self.doc.pagina(int(pagina))
            if par is None:
                return None
            pg, her = par
            d = self.doc.diccionario(pg)
            g = d.get('Group') if isinstance(d, dict) else None
            if g is None and isinstance(d, dict):
                g = d.get('group')
            if g is None and isinstance(her, dict):
                # /Group heredado de un nodo /Pages (extensión tolerante).
                g = her.get('Group')
            return self._normalizar_grupo_pdf(g, self.doc)
        except Exception:
            return None

    def grupo_xobject(self, nombre, recursos=None, pagina=1):
        """Devuelve el /Group normalizado de un Form XObject (o None)."""
        try:
            if recursos is None:
                recursos = self.recursos_pagina(pagina)
            obj = self.recurso(recursos, 'XObject', nombre)
            if obj is None:
                return None
            d = self.doc.diccionario(obj)
            if not isinstance(d, dict):
                return None
            return self._normalizar_grupo_pdf(d.get('Group'), self.doc)
        except Exception:
            return None

    def sombreado(self, nombre, recursos=None, pagina=1):
        return self.doc.sombreado(nombre, recursos, pagina)

    def patron(self, nombre, recursos=None, pagina=1):
        return self.doc.patron(nombre, recursos, pagina)

    def xobject(self, nombre, recursos=None, pagina=1):
        return self.doc.xobject(nombre, recursos, pagina)

    def funcion(self, obj):
        return self.doc.funcion(obj)

    # -- geometría y contenido real ---------------------------------------
    def geometria_pagina(self, pagina=1, lado=1000):
        """GeometriaPagina con CropBox∩MediaBox, /Rotate y /UserUnit."""
        return self.doc.geometria_pagina(pagina, lado)

    def caja_pagina(self, pagina=1):
        return self.doc.caja_pagina(pagina)

    def contenido_pagina(self, pagina=1, separar=False):
        """Bytes concatenados de /Contents (array incluido), ya decodificados."""
        return self.doc.contenido_pagina(pagina, separar)

    def tokens_pagina(self, pagina=1):
        return self.doc.tokens_pagina(pagina)

    # -- imágenes: spec, streams crudos y emisión BF ----------------------
    def imagen_xobject(self, obj):
        """Prepara una imagen PDF (/Subtype /Image) para el emisor BF.

        Devuelve un dict con:
          - ``spec``: ``imagen_stream.SpecImagen`` (ColorSpace/Indexed/Decode,
            bpc 1/2/4/8/16, ``smask_spec`` y ``mask_spec`` resueltos);
          - ``datos``: bytes **codificados** del stream base (sin decodificar);
          - ``smask_datos`` / ``mascara_datos``: streams crudos del /SMask y
            del /Mask esténcil (o None);
          - ``entrada``: concatenación ``smask_datos + mascara_datos + datos``
            para alimentar por stdin al BF de ``emitir_programa_bf``;
          - ``long_entrada``, ``smask_long_entrada``, ``mascara_long_entrada``:
            longitudes codificadas; ``dic``: diccionario plano resuelto.
        No decodifica los streams (válido para imágenes gigantes: el BF los
        lee en streaming).
        """
        st = self.doc.resolver(obj)
        if _px.StreamPDF and isinstance(st, _px.StreamPDF):
            dic = st.dic
            datos = st.datos
        elif isinstance(st, dict):
            dic = st
            datos = bytes(st.get('_stream', st.get('_datos', b'')))
        else:
            raise ErrorPDF('objeto no es un stream de imagen')
        plano = _dic_imagen_resuelto(self.doc, st)
        spec = _ims.SpecImagen.desde_diccionario(plano)
        smask_datos = _stream_por_clave(self.doc, dic, 'SMask',
                                        'smask_spec', spec)
        mascara_datos = _stream_por_clave(self.doc, dic, 'Mask',
                                          'mask_spec', spec)
        entrada = ((smask_datos or b'') + (mascara_datos or b'') + datos)
        return {
            'spec': spec, 'datos': datos, 'dic': plano,
            'smask_datos': smask_datos, 'mascara_datos': mascara_datos,
            'entrada': entrada,
            'long_entrada': len(datos),
            'smask_long_entrada': (len(smask_datos)
                                   if smask_datos is not None else None),
            'mascara_long_entrada': (len(mascara_datos)
                                     if mascara_datos is not None else None),
        }

    def emitir_imagen_bf(self, obj, **kwargs):
        """Emite el BF de una imagen XObject con ``imagen_stream``.

        Devuelve ``(b, layout, layout_flate, info)``.  ``info`` es el dict de
        ``imagen_xobject``; ejecutar el programa con ``info['entrada']`` por
        stdin.  ``kwargs`` se pasan a ``emitir_programa_bf`` (``OW``, ``OH``,
        ``DX``, ``DY``, ``FW``, ``FH``, ``escala``, ``flip_x``, ``flip_y``,
        ``salida``, ``flate``, ``cap_filtro``, ``recorte``...).  Por defecto
        se usan los filtros del diccionario, con longitudes ya calculadas.
        """
        info = self.imagen_xobject(obj)
        spec = info['spec']
        filtros = kwargs.pop('filtros', None)
        if filtros is None:
            filtros = spec.filtros or []
        filtros = _filtros_dct_con_cabecera(filtros, info.get('datos'))
        kwargs.setdefault('long_entrada', info['long_entrada'])
        if info['smask_datos'] is not None:
            kwargs.setdefault('smask_long_entrada',
                              info['smask_long_entrada'])
        if info['mascara_datos'] is not None:
            kwargs.setdefault('mascara_long_entrada',
                              info['mascara_long_entrada'])
        b, L, lf = _ims.emitir_programa_bf(spec, filtros=filtros, **kwargs)
        return b, L, lf, info

    def __getattr__(self, nombre):
        # exponer errores/estructura extra del documento sin duplicar API
        return getattr(self.doc, nombre)


def cargar_resolvedor(datos, modo_cifrado='auto', contrasena=b'',
                      caches=None, cache_paginas=None, cache_flujos=None,
                      cache_recursos=None):
    """Atajo: devuelve un `ResolvedorRecursos` para los bytes de un PDF."""
    return ResolvedorRecursos(datos, modo_cifrado=modo_cifrado,
                              contrasena=contrasena, caches=caches,
                              cache_paginas=cache_paginas,
                              cache_flujos=cache_flujos,
                              cache_recursos=cache_recursos)



def tokens_contenido(datos, al_inline=None):
    """Tokeniza un content stream reconociendo inline ``BI/ID/EI``."""
    import lector as _lector
    return _lector._tokens_contenido(datos, al_inline=al_inline)


def imagenes_inline(datos):
    """Lista de ``lector.ImagenInline`` contenidas en un content stream."""
    import lector as _lector
    return _lector.imagenes_inline(datos)

class RecursosRuntime:
    """Pila de recursos PDF de pagina y Forms con extraccion bajo demanda.

    Uso:
        rt = RecursosRuntime(datos_o_resolvedor, pagina=1)
        rt.gs('GS1')          -> dict normalizado para color_pdf.ExtGState
        rt.cs('CS1')          -> descriptor normalizado para color_pdf
        rt.sh('Sh0')          -> diccionario/StreamPDF de sombreado
        rt.patron('P0')       -> diccionario/StreamPDF de patron
        with rt.entrar_form('Fm0'): ...   # recursos propios del Form o heredados
        cfg = rt.config_lector()          # listo para lector.construir_desde_pdf
    """

    def __init__(self, datos_o_resolver, pagina=1, contrasena=b'',
                 caches=None, cache_recursos=None):
        if isinstance(datos_o_resolver, ResolvedorRecursos):
            self.resolver = datos_o_resolver
        else:
            self.resolver = ResolvedorRecursos(datos_o_resolver,
                                               contrasena=contrasena,
                                               caches=caches,
                                               cache_recursos=cache_recursos)
        self.caches = getattr(self.resolver, 'caches', None)
        if cache_recursos is None:
            if self.caches and 'recursos' in self.caches:
                cache_recursos = self.caches['recursos']
            else:
                cache_recursos = getattr(self.resolver, 'cache_recursos', None)
        if cache_recursos is None:
            import cache_persistente as _cp
            cache_recursos = _cp.CacheRecursos()
        self.cache_recursos = cache_recursos
        if self.caches is not None:
            self.caches.setdefault('recursos', cache_recursos)
        self.pagina = int(pagina)
        self.pila = [self.resolver.recursos_pagina(self.pagina)]
        self._cache = {}

    def recursos(self):
        return self.pila[-1]

    def _id_recurso(self):
        try:
            rec = self.recursos()
        except Exception:
            rec = None
        doc = getattr(self.resolver, 'doc', None)
        doc_id = getattr(doc, '_doc_id', getattr(self.resolver, 'id', 0))
        return cache_persistente.hash_estable(doc_id, id(rec))

    def _clave_cache(self, tipo, nombre):
        return (self._id_recurso(), tipo, str(nombre))

    def gs(self, nombre):
        _idr = self._id_recurso()
        _hit = self.cache_recursos.buscar_recurso('ExtGState', _idr, nombre)
        if _hit is not None:
            return _hit
        out = self.resolver.extgstate(nombre, self.recursos())
        self.cache_recursos.guardar_recurso('ExtGState', _idr, nombre, out)
        return out

    def cs(self, nombre):
        _idr = self._id_recurso()
        def fab():
            return self.resolver.colorspace(nombre, self.recursos())
        return self.cache_recursos.obtener_recurso('ColorSpace', _idr,
                                                   nombre, fab)

    def espacio(self, nombre, evaluar_funcion=None):
        """Resuelve /ColorSpace /nombre a un `color_pdf.EspacioColor` real.

        Usa `cs()` (perfil ICC real o degradado, CalGray/CalRGB/Lab, tintas
        1D/N-D con FuncionPDF via el resolver del documento, Indexed con base
        compuesta, Pattern).  Si el descriptor no se puede construir devuelve
        un DeviceGray heuristico para degradar sin romper el llamante.
        """
        import color_pdf as cp
        try:
            return cp.espacio_desde_recurso(self.cs(nombre),
                                            resolver=self.resolver,
                                            evaluar_funcion=evaluar_funcion)
        except Exception:
            try:
                return cp.espacio_device(str(nombre).replace('/', ''))
            except Exception:
                return None

    def perfil_icc(self, nombre):
        """Devuelve el descriptor normalizado ICCBased (bytes acotados)."""
        return self.cs(nombre)

    def plan_color(self, nombre, niveles=None, **kw):
        """PlanColor BF conectable para `/ColorSpace /nombre`."""
        import color_pdf as cp
        return cp.preparar_plan_color(self.espacio(nombre), niveles=niveles,
                                      **kw)

    def sh(self, nombre):
        _idr = self._id_recurso()
        def fab():
            obj = self.resolver.recurso(self.recursos(), 'Shading', nombre)
            if obj is None:
                raise KeyError('sombreado /%s no encontrado' % nombre)
            return obj
        return self.cache_recursos.obtener_recurso('Shading', _idr, nombre,
                                                   fab)

    def patron(self, nombre):
        _idr = self._id_recurso()
        def fab():
            obj = self.resolver.recurso(self.recursos(), 'Pattern', nombre)
            if obj is None:
                raise KeyError('patron /%s no encontrado' % nombre)
            return obj
        return self.cache_recursos.obtener_recurso('Pattern', _idr, nombre,
                                                   fab)

    def xobject(self, nombre):
        _idr = self._id_recurso()
        def fab():
            obj = self.resolver.recurso(self.recursos(), 'XObject', nombre)
            if obj is None:
                raise KeyError('XObject /%s no encontrado' % nombre)
            return obj
        return self.cache_recursos.obtener_recurso('XObject', _idr, nombre,
                                                   fab)

    def entrar_form(self, nombre):
        rt = self

        class _Ctx:
            def __enter__(self_):
                obj = rt.xobject(nombre)
                d = rt.resolver.diccionario(obj)
                rt.pila.append(rt.resolver.recursos_form(d, rt.recursos()))
                return rt

            def __exit__(self_, *exc):
                if len(rt.pila) > 1:
                    rt.pila.pop()
                return False
        return _Ctx()

    def extraer_actuales(self):
        return self.resolver.extraer_recursos(self.recursos(), self.pagina)

    def grupo_pagina(self):
        if hasattr(self.resolver, 'grupo_pagina'):
            return self.resolver.grupo_pagina(self.pagina)
        return None

    def grupo_form(self, nombre):
        if hasattr(self.resolver, 'grupo_xobject'):
            return self.resolver.grupo_xobject(nombre, self.recursos(),
                                               self.pagina)
        return None

    def config_lector(self):
        """Dict de configuracion para `lector.construir`/`construir_desde_pdf`.

        Incluye `color_spaces` normalizados, `extgstates` en forma PDF,
        `shadings`/`patterns` como objetos ya resueltos y `recursos`.
        Las entradas no soportadas se omiten y quedan en `errores_recursos`.
        """
        ex = self.extraer_actuales()
        return {
            'color_spaces': ex['color_spaces'],
            'extgstates': ex['extgstates'],
            'shadings': ex['shadings'],
            'patterns': ex['patterns'],
            'xobjects': ex['xobjects'],
            'recursos': self.recursos(),
            'pagina': self.pagina,
            'errores_recursos': ex['errores'],
            'caches': self.caches,
        }


# ---------------------------------------------------------------------------
# Puentes de imagen BF (resolución de /SMask, /Mask y streams crudos)
# ---------------------------------------------------------------------------

def _filtros_dct_con_cabecera(filtros, datos):
    """Copia `filtros` y añade Componentes/Escala del SOF JPEG si se conoce.

    El emisor BF de DCTDecode es estático: necesita los factores de
    muestreo (Hi,Vi) de cada componente.  Cuando el stream JPEG codificado
    está disponible en Python, se leen de su cabecera para cubrir RGB/CMYK
    con submuestreo 4:2:2/4:2:0 además de 4:4:4.
    """
    try:
        import imagen_stream as _ims
        cadena = _ims._normalizar_cadena_filtros(filtros)
    except Exception:
        return filtros
    salida = []
    for nombre, params in cadena:
        if nombre == 'DCTDecode' and isinstance(datos, (bytes, bytearray)):
            params = dict(params or {})
            if 'Componentes' not in params and 'componentes' not in params:
                try:
                    import jpeg as _jpeg
                    cab = _jpeg.inspeccionar_jpeg(bytes(datos))
                    comps = [(int(h), int(v))
                             for _cid, h, v, _tq in cab.get('componentes', [])]
                    if comps:
                        params['Componentes'] = comps
                except Exception:
                    pass
        salida.append((nombre, params))
    return salida


def _dic_imagen_resuelto(doc, obj, prof=0):
    """Diccionario de imagen con referencias resueltas y streams como dicts.

    No decodifica streams: los /SMask y /Mask que son streams se convierten
    en su diccionario (para que ``SpecImagen.desde_diccionario`` vea sus
    claves Width/Height/BitsPerComponent/ColorSpace/Filter/DecodeParms); los
    bytes crudos se recogen aparte con ``_stream_por_clave``.
    """
    obj = doc.resolver(obj) if isinstance(obj, ReferenciaPDF) else obj
    if isinstance(obj, StreamPDF):
        dic = obj.dic
    elif isinstance(obj, dict):
        dic = obj
    else:
        return obj
    if prof > 24:
        return {}
    out = {}
    for k, v in dic.items():
        if isinstance(v, ReferenciaPDF):
            v = doc.resolver(v)
        if isinstance(v, StreamPDF):
            out[k] = _dic_imagen_resuelto(doc, v, prof + 1)
        elif isinstance(v, dict):
            out[k] = _dic_imagen_resuelto(doc, v, prof + 1)
        elif isinstance(v, list):
            arr = []
            for x in v:
                if isinstance(x, ReferenciaPDF):
                    x = doc.resolver(x)
                if isinstance(x, (StreamPDF, dict)):
                    arr.append(_dic_imagen_resuelto(doc, x, prof + 1))
                else:
                    arr.append(x)
            out[k] = arr
        else:
            out[k] = v
    return out


def _stream_por_clave(doc, dic, clave, campo_spec, spec):
    """Bytes crudos del stream referenciado por ``/SMask`` o ``/Mask``."""
    if not hasattr(spec, campo_spec) or getattr(spec, campo_spec, None) is None:
        return None
    val = dic.get(clave)
    if val is None:
        # claves abreviadas o con '/'
        for k, v in dic.items():
            kk = k[1:] if isinstance(k, str) and k.startswith('/') else k
            if kk == clave:
                val = v
                break
    if val is None:
        return None
    if isinstance(val, ReferenciaPDF):
        val = doc.resolver(val)
    if isinstance(val, StreamPDF):
        return val.datos
    if isinstance(val, dict):
        for k in ('_stream', '_datos'):
            if isinstance(val.get(k), (bytes, bytearray)):
                return bytes(val[k])
    return None


def emitir_inline_bf(tok, **kwargs):
    """BF de una imagen inline (delega en ``lector.emitir_inline_bf``)."""
    import lector as _lector
    return _lector.emitir_inline_bf(tok, **kwargs)
