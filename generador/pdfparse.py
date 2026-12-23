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

  - layout compacto estático: dirección física < `ARENA_FIS = 7000`;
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
    objetos comprimidos copiados; a continuación `XRBUF_BASE` (`XRBUF_MAX =
    131 072`), `OSBUF_BASE` (`OSBUF_MAX = 131 072`), arrays de cabecera
    ObjStm (`OBJ_HDR_MAX = 4096` cada uno), `IMG_BASE` (`IMG_MAX = 131 072`
    más paleta Indexed de 768), Forms (`FORM_CONTENT_BASE` + 8 × 102 400 =
    819 200 celdas) y el bloque de texto v0.14 (`TEXT_ARENA_BASE`: SBUF 512,
    FB 1 000 000 y PAL 192). La última celda lógica (`FB_LAST_LOG`, física
    16 776 920) queda por debajo de 16 777 216; los asserts de este módulo y
    de lector.py lo comprueban al construir.
"""

import inflate
import flate
import filtros
import filtros_stream
import indice
import tarjetas
import cache_persistente
import anot_runtime


ARENA_LOG = 20_000_000
ARENA_FIS = 7000
STATE_BASE = ARENA_LOG
ESTADO_CELDAS = 1400
INFLATE_WORK = STATE_BASE + ESTADO_CELDAS
PDF_BASE = ARENA_LOG + 500_000
PDF_MAX = 3_730_000
# v0.16: ventana de lectura por rangos en modo interactivo (BFRANG).
PDF_VENTANA = 262_144
AUX_MAX = 131_072
XRBUF_BASE = PDF_BASE + PDF_MAX + AUX_MAX + 64
XRBUF_MAX = 131_072
OSBUF_BASE = XRBUF_BASE + XRBUF_MAX + 64
OSBUF_MAX = 131_072
OBJ_HDR_MAX = 4096
OBJ_NUMS_BASE = OSBUF_BASE + OSBUF_MAX + 64
OBJ_OFFS_BASE = OBJ_NUMS_BASE + OBJ_HDR_MAX + 64
IMG_BASE = OBJ_OFFS_BASE + OBJ_HDR_MAX + 64
IMG_MAX = 131_072
IMG_PAL_MAX = 768
FORM_CONTENT_BASE = IMG_BASE + IMG_MAX + 64
FORM_MAX_DEPTH = 16
# 16 niveles x 48 KiB conservan el mismo cupo total que 8 x 100 KiB
# (margen para Forms anidados) y liberan sitio para el buffer de
# descompresión de /SMask.
FORM_CONTENT_MAX = 49_152
SMASK_BUF_BASE = FORM_CONTENT_BASE + FORM_MAX_DEPTH * FORM_CONTENT_MAX + 64
SMASK_BUF_MAX = 8192
TEXT_ARENA_BASE = SMASK_BUF_BASE + SMASK_BUF_MAX + 64
SBUF_LOG = TEXT_ARENA_BASE
SBUF_MAX = 512
FB_LOG = SBUF_LOG + SBUF_MAX + 64
FB_MAX_PX = 1000 * 1000
PAL_LOG = FB_LOG + FB_MAX_PX + 64
PAL_MAX = 64
PAL_R_LOG = PAL_LOG
PAL_G_LOG = PAL_LOG + PAL_MAX
PAL_B_LOG = PAL_LOG + 2 * PAL_MAX
FB_LAST_LOG = PAL_B_LOG + PAL_MAX
# 4 celdas de arena libres tras FB_LAST_LOG para el acceso dinamico de
# anot_widgets_bf (a_idx, a_val, a_out, a_tmp).
ANOT_DIN_BASE = FB_LAST_LOG + 1
ANOT_DIN_CELDAS = 4
# Streaming de imagenes grandes (v0.18): celdas de estado, acumuladores y
# salida RGB/mini-mascara en la arena de paso 2, por encima del bloque de
# texto.  La cinta se amplia a 32 M celdas (256 MiB) en bf2c.py/interprete.c;
# los pixeles de la imagen original NO se guardan: solo el resultado
# reescalado al tamano de pagina (como mucho 1 M de pixeles de salida).
STREAM_BASE = ANOT_DIN_BASE + ANOT_DIN_CELDAS + 16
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
TAPE_CELDAS = 38_000_000
assert (ARENA_FIS + 2 * (DCT_COEF_LOG + DCT_COEF_CELDAS - 1 - ARENA_LOG)
        < TAPE_CELDAS), 'la arena de coeficientes DCT no cabe en la cinta'
# Bloques de trabajo del runtime de patrones de teselado (patron_bf.py):
# viven en la arena de paso 2 tras el bloque DCT, con cupos genericos y
# amplios (stream de baldosa 32 KiB, hasta 1024 patrones y 4096 operaciones
# por arbol), acotados solo por la capacidad de la cinta.
PAT_STREAM_BASE = DCT_COEF_LOG + DCT_COEF_CELDAS + 64
PAT_STREAM_CAP = 8_192
PAT_OPS_BASE = PAT_STREAM_BASE + PAT_STREAM_CAP + 64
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
assert (ARENA_FIS + 2 * (ANOT_DIN_BASE + ANOT_DIN_CELDAS - 1 - ARENA_LOG)
        < TAPE_CELDAS)

# Región lineal (dirección física == lógica) por debajo de la arena:
# caché/captura de formularios (12 000..18 000), matriz de contenido indexada
# (CONT_A = 262 000, CONT_BASE = 364 655) y tablas de flate.py
# (FLATE_OFF = 365 679 .. ~506 679), justo antes del PDF físico (511 000).
LINEAL_LOG = 12_000
# Cachés persistentes entre páginas (v0.17): la página ya parseada se guarda
# con su PAGEOFF, MediaBox, /Resources resuelto y /Group para no volver a
# recorrer el árbol de páginas ni la xref en scroll hacia atrás/adránta.
# Relocalizada en 92 000..92 096 (la zona 20 000..69 792 la ocupa la cadena
# de filtros FILT_SRC/FILT_DST/FILT_WORK de pdf_avanzado).
PAGE_CACHE_SLOTS = 8
PAGE_CACHE_STRIDE = 14   # pagina, PAGEOFF, MB0..3, RES_PAGE, RES_OK, PG_S/I/K/CS, MROT, MUU
CACHE_PERSIST_BASE = LINEAL_LOG + 80_000
PAGE_CACHE_BASE = CACHE_PERSIST_BASE
CACHE_PERSIST_FIN = PAGE_CACHE_BASE + PAGE_CACHE_SLOTS * PAGE_CACHE_STRIDE
CACHE_PERSIST_END = LINEAL_LOG + 100_000   # límite antes de OCG/CONT
assert CACHE_PERSIST_FIN <= CACHE_PERSIST_END
assert PAGE_CACHE_BASE + PAGE_CACHE_SLOTS * PAGE_CACHE_STRIDE <= LINEAL_LOG + 101_000
# Tabla OCG runtime en la región lineal libre (entre el layout compacto y la
# captura de contenido): OCG_MAX pares (num_objeto, visible) en un array
# reversible de indice.py (elemento i en base - i).  El corredor queda por
# debajo del array: rango ~142 000..142 070, muy lejos de formularios
# (12 000..18 000), de la matriz de contenido (159 600..364 655) y de flate.
OCG_MAX = 32
OCG_TABLA_CORR = LINEAL_LOG + 130_000
OCG_TABLA_BASE = OCG_TABLA_CORR + (2 * OCG_MAX - 1) + 3
OCG_TABLA_TMP = OCG_TABLA_CORR - (2 * OCG_MAX - 1) - 6
# Celdas del parser que no caben en el estado de arena (ESTADO_CELDAS):
# se colocan en un bloque lineal libre entre la cola de sesion
# (112 000..112 063) y la tabla OCG (141 900..).  El layout fisico de
# lector.py debe declarar este bloque en `bloques_lineales`.
PARSER_EXTRA_BASE = LINEAL_LOG + 102_000
PARSER_EXTRA_MAX = 512
assert PARSER_EXTRA_BASE + PARSER_EXTRA_MAX < OCG_TABLA_TMP
CONTENT_MAX = 102_400
# Tope de bytes expandidos por stream de contenido (proteccion frente a
# bombas de descompresion): 64 MiB, independiente del tamano comprimido.
LIMITE_SALIDA_CONTENIDO = 64 * 1024 * 1024
LIMITE_SALIDA_CONTENIDO_GRANDE = 1_000_000_000
CONT_A = LINEAL_LOG + 250_000
CONT_BASE = CONT_A + 256 + CONTENT_MAX - 1
CONT_TMP = CONT_A + 1
CONT_IDX = CONT_A + 2
CONT_AUX = CONT_A + 3
FLATE_OFF = CONT_BASE + 1024
FLATE_IDX = FLATE_OFF + 65_637
FLATE_TMP = FLATE_OFF + 65_638
# Contenido de página en streaming: la cinta solo guarda un trozo (chunk)
# de CONT_STREAM_MAX bytes en la matriz indexada (mismo base alto, corredor
# compacto justo debajo) y el decodificador reanudable (flate.py) y el lector
# de streams viven en el hueco libre del bloque de contenido.  El bloque
# lineal _CONT de lector.py cubre 159 500..365 000: FLATE_STREAM_OFF ocupa
# 162 000..~302 710, el corredor del chunk 315 046..339 824 y los datos
# 340 080..364 655, sin solaparse.
CONT_STREAM_MAX = 24_576
CONT_STREAM_A = CONT_BASE - CONT_STREAM_MAX - 255
CONT_STREAM_TMP = CONT_STREAM_A + 3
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
assert OCG_TABLA_TMP > LINEAL_LOG + 20_000
assert OCG_TABLA_BASE < CONT_A - CONTENT_MAX - 2
assert CONT_BASE - (CONTENT_MAX - 1) > CONT_A + 3
assert FLATE_OFF > CONT_BASE
assert FLATE_IDX > FLATE_OFF and FLATE_TMP == FLATE_IDX + 1
assert FLATE_OFF + 141_000 < ARENA_FIS + 2 * (PDF_BASE - ARENA_LOG)
assert FLATE_OFF + 141_000 < TAPE_CELDAS
assert FLATE_STREAM_OFF + 141_000 < CONT_STREAM_A - CONT_STREAM_MAX - 2
assert CONT_STREAM_TMP < CONT_STREAM_A + 4
assert CONT_BASE - (CONT_STREAM_MAX - 1) > CONT_STREAM_A + 3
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
        self.tamano = tamano
        self.definir_celdas()
        self.sec_epos = [self.nueva('SEC_EPOS%d' % i) for i in range(8)]
        self.sec_start = [self.nueva('SEC_START%d' % i) for i in range(8)]
        self.sec_cnt = [self.nueva('SEC_CNT%d' % i) for i in range(8)]
        self.xst_off = [self.nueva('XST_OFF%d' % i) for i in range(4)]
        # Parser runtime BF de /Annots y /AcroForm (anot_runtime.py): registra
        # las celdas AN_* en la region lineal libre y queda en self.an.
        self.an = anot_runtime.AnotRuntime(self)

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
            'STEPS', 'TYPE', 'PAGEOFF', 'PAGEFOUND', 'INHF', 'RUN',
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
            'NXS', 'NCLS', 'XREFSTM', 'AUX_CUR',
            'TR_XSS', 'TR_XSPOS', 'TR_OLD3',
            'SEC1', 'SEC2', 'SEC3', 'SEC4',
            'LK_EPOS', 'LK_START', 'LK_CNT', 'LK_POS', 'LK_IDX',
            'LK_T', 'LK_OK', 'LK_OFF', 'LK_D', 'LK_F', 'LK_FOUND',
            'DEC_VALID', 'DEC_OFF', 'DEC_W0', 'DEC_W1', 'DEC_W2',
            'DEC_ROWSZ', 'DEC_ROW', 'DEC_SIZE', 'DEC_NI',
            'DEC_IS0', 'DEC_IC0', 'DEC_IS1', 'DEC_IC1',
            'DEC_IS2', 'DEC_IC2', 'DEC_IS3', 'DEC_IC3',
            'DEC_RANGE', 'DEC_BASE', 'DEC_ROWIDX', 'DEC_POS',
            'DEC_LEN', 'DEC_DPOS', 'DEC_FLATE', 'DEC_FOUND',
            'DEC_ST', 'DEC_SF', 'DEC_TP', 'DEC_F1', 'DEC_F2',
            'DEC_T', 'DEC_ROFF', 'DEC_BI', 'DEC_VAL', 'DEC_WID',
            'DEC_LENOUT', 'DEC_TMP', 'DEC_I', 'DEC_REM', 'DEC_SRC', 'DEC_ROWSZ2', 'DEC_BASE2', 'DEC_ROW2',
            'OS_F1', 'OS_F2',
            'XS_I', 'XS_GO', 'XS_OFF', 'XS_J', 'XS_ROW',
            'XS_POS', 'XS_C', 'XS_I2', 'XS_FOUND', 'XS_T',
            'XS_F1', 'XS_F2', 'XS_F3', 'XS_F4', 'XS_F5',
            'OS_NUM', 'OS_IDX', 'OS_OFF', 'OS_OK', 'OS_N', 'OS_FIRST',
            'OS_TPOS', 'OS_X', 'OS_Y', 'OS_K', 'OS_SPOS', 'OS_SEND',
            'OS_GOT', 'OS_LEN', 'OS_FLATE', 'OS_DPOS', 'OS_SRC',
            'OS_I', 'OS_REM', 'OS_C', 'OS_TMP', 'OS_HPOS', 'OS_HC',
            'OS_DIG', 'OS_ACC', 'OS_VAL', 'OS_AUX', 'OS_POS',
            'OS_LP', 'OS_FOUND', 'OS_OK2', 'OS_CNT', 'OS_PAIR',
            'CONSULTA', 'NPAGES', 'NP_OFF', 'NP_OK', 'NP_TYPE', 'NP_F1',
            'NP_F2', 'NP_POS', 'NP_FOUND', 'NP_OK2',
            'OS_CACHED', 'OS_CNUM', 'OS_CN', 'OS_CFIRST', 'OS_CLEN',
            'OS_CSTART', 'OS_CEND', 'OS_CBYTE', 'OS_LIMIT',
            'HDR_I', 'HDR_NUM', 'HDR_OFF', 'HDR_TMP',
            'DEC_OK', 'DEC_IDX', 'C4096', 'C131072', 'C102400',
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
            'I_H', 'I_H2', 'I_HI', 'I_HIVAL', 'I_INV0', 'I_INV1', 'I_INV2', 'I_INV3',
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
        nombres += ['PG_POS', 'PG_FOUND', 'PG_F1', 'PG_F2', 'PG_F3',
                    'PG_TMP', 'PG_CH', 'PG_OK', 'PG_S', 'PG_I', 'PG_K', 'PG_CS',
                    'PG_GPOS', 'PG_GFOUND',
                    'FORM_GRUPO_S', 'FORM_GRUPO_I', 'FORM_GRUPO_K',
                    'FORM_GRUPO_CS']
        # Tarjetas de robustez: constantes y temporales del parser.
        nombres += [
            'SATNUM', 'C64S', 'C8192', 'C1024', 'FORM_CAP', 'CONT_CAP',
            'CS_PAGE', 'CS_MODE', 'CS_DONE', 'CS_POS', 'CS_IREM',
            'CS_WBASE', 'CS_WLEN', 'CS_WPOS', 'CS_WREM', 'CS_REQ',
            'CS_ROFF', 'CS_GLEN', 'CS_GPOS', 'CS_CHUNK_N', 'CS_FL_INIT',
            'CS_FL_PAUSA', 'CS_IMAX', 'CS_OMAX', 'CS_OTOT',
            'CS_BYTE', 'CS_CAP',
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
            'RG_ELEG', 'RG_SLOT', 'C_VENT',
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
            'GEO_OFF', 'GEO_DEPTH', 'GEO_LOOP', 'GEO_FOUND', 'GEO_PARENT',
            'GEO_KEY', 'GEO_POS', 'GEO_OK', 'GEO_OK2',
            'GEO_T0', 'GEO_T1', 'GEO_T2', 'GEO_T3', 'GEO_T4', 'GEO_T5',
            'GEO_T6', 'GEO_T7', 'MB_S0', 'MB_S1', 'MB_S2', 'MB_S3',
            'GC_S0', 'GC_S1', 'GC_S2', 'GC_S3',
            'MROT_RAW', 'MROT', 'MUU', 'CIFRADO', 'ENC_KEY',
            'FB_ON', 'FB_POS', 'FB_OFF', 'FB_OK', 'FB_LAST', 'FB_SCAN',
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
            'CS_OK', 'CS_SOK', 'CS_FM', 'CS_FK', 'CS_PREK', 'CS_PRED', 'CS_COLORS',
            'CS_COLUMNS', 'CS_EARLY', 'CS_N', 'CS_SFIN',
            'CS_PB', 'CS_POK', 'CS_WB', 'CS_WOK', 'CS_RI', 'CS_RIOK',
            'CS_PROD', 'CS_CNT',
            'CS_K1', 'CS_K2', 'CS_P1', 'CS_P2', 'CS_C1', 'CS_C2',
            'CS_N1', 'CS_N2', 'CS_E1', 'CS_E2',
            'CS_F6', 'CS_F7', 'CS_F8', 'CS_F9', 'CS_F10', 'CS_F11',
            'CS_F12', 'CS_F13', 'CS_F14', 'CS_F15', 'CS_F16', 'CS_F17',
        ]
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

    def _pedir_rango(self, idx_nombre, dst_off=0,
                     base_cell='RG_BASE', len_cell='RG_LEN',
                     valid_cell='RG_VALID', end_cell='RG_END'):
        """Pide al host la ventana que empieza en `idx_nombre` (BFRANG).

        El host contesta 10 dígitos ASCII con la longitud servida (0 = EOF o
        fuera del fichero) seguidos de los bytes; cada byte llega por stdin
        sumado 1 (--mas-uno) y se guarda en `PDF_BASE + dst_off` igual que el
        PDF completo en la arena de paso 2.  Deja base y longitud en
        `base_cell`/`len_cell`, marca `valid_cell = 1`, fija `end_cell` =
        base + longitud y actualiza RG_LAST (1/2) para la caché de dos
        ventanas.
        """
        b = self.b
        c = self.c
        b.clear(c[base_cell])
        b.copy(c[idx_nombre], c[base_cell], c['RG_L0'])
        b.set(c['RG_REQ_LEN'], PDF_VENTANA)
        b.out_str('BFRANG ')
        self._out_uint(base_cell)
        b.out_const(32)
        b.out_str(str(PDF_VENTANA))
        b.out_const(10)
        b.clear(c[len_cell])
        b.clear(c['RG_I'])
        b.clear(c['RG_REQ_LEN'])
        b.set(c['RG_REQ_LEN'], 10)
        def digito_longitud():
            b.read_into(c['RG_C'])
            b.sub(c['RG_C'], 1)
            b.sub(c['RG_C'], 48)
            b.clear(c['RG_ACC'])
            b.clear(c['RG_REM'])
            b.copy(c[len_cell], c['RG_REM'], c['RG_L0'])
            def x10():
                b.add(c['RG_ACC'], 10)
                b.sub(c['RG_REM'], 1)
            b.while_(c['RG_REM'], x10)
            b.clear(c[len_cell])
            b.copy(c['RG_ACC'], c[len_cell], c['RG_L0'])
            b.copy(c['RG_C'], c[len_cell], c['RG_L0'])
            b.sub(c['RG_REQ_LEN'], 1)
        b.while_(c['RG_REQ_LEN'], digito_longitud)
        b.clear(c['RG_I'])
        b.clear(c['RG_REM'])
        b.copy(c[len_cell], c['RG_REM'], c['RG_L0'])
        dst_base = PDF_BASE + dst_off
        def lectura():
            b.read_into(c['RG_C'])
            self.dyn_escribir(dst_base, 'RG_I', 'RG_C')
            b.add(c['RG_I'], 1)
            b.sub(c['RG_REM'], 1)
        b.while_(c['RG_REM'], lectura)
        b.set(c[valid_cell], 1)
        # end = base + len (para comprobar solapes sin copiar cada lectura)
        b.clear(c[end_cell])
        b.clear(c['RG_TMP'])
        b.copy(c[base_cell], c[end_cell], c['RG_TMP'])
        b.copy(c[len_cell], c[end_cell], c['RG_TMP'])
        b.set(c['RG_LAST'], 1 if base_cell == 'RG_BASE' else 2)
        b.set(c['RG_SLOT'], 0 if base_cell == 'RG_BASE' else 1)
        if 'CS_WREM' in c:
            b.clear(c['CS_WREM'])

    def _asegurar_ventana(self, idx_nombre):
        """Si `idx` no está en la ventana cacheada, la carga y calcula RG_REL.

        Caché de dos ventanas en PDF_BASE (desplazamientos 0 y PDF_VENTANA):
        los PDFs suelen alternar lecturas de la xref/trailer (final) con
        objetos y contenido (principio); con una sola ventana cada salto
        recargaba 256 KiB.  RG_REL es el índice local (incluido el
        desplazamiento de la ranura) que `leer_pdf` lee desde PDF_BASE.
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
            b.set(c['RG_LAST'], 1)
            b.set(c['RG_SLOT'], 0)

        def en_dos():
            b.clear(c['RG_REL'])
            b.copy(c[idx_nombre], c['RG_REL'], c['RG_L0'])
            self.restar('RG_REL', 'RG2_BASE')
            b.set(c['RG_LAST'], 2)
            b.set(c['RG_SLOT'], 1)

        def cargar():
            # LRU aproximado de dos ranuras: si la última usada fue la 1 se
            # sustituye la 2; si fue la 2 (o el estado inicial 0), la 1.
            self.igual('RG_LAST', 1, 'RG_ELEG')

            def a_uno():
                self._base_ventana(idx_nombre)
                self._pedir_rango('RG_AL_BASE', 0, 'RG_BASE', 'RG_LEN',
                                  'RG_VALID', 'RG_END')
                b.clear(c['RG_REL'])
                b.copy(c[idx_nombre], c['RG_REL'], c['RG_L0'])
                self.restar('RG_REL', 'RG_BASE')

            def a_dos():
                self._base_ventana(idx_nombre)
                self._pedir_rango('RG_AL_BASE', PDF_VENTANA, 'RG2_BASE',
                                  'RG2_LEN', 'RG2_VALID', 'RG2_END')
                b.clear(c['RG_REL'])
                b.copy(c[idx_nombre], c['RG_REL'], c['RG_L0'])
                self.restar('RG_REL', 'RG2_BASE')

            self.si('RG_ELEG', a_dos)
            self.si_cero('RG_ELEG', a_uno)

        self.si('RG_F1', en_uno)
        self.si('RG_F2', en_dos)
        self.si_cero('RG_F8', cargar)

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
                  (12, 'MROT'), (13, 'MUU'))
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
                self.poner('OK', 1)
                self.poner('BLANCA', 0)
                self.poner('INHF', 0)
            self.si('PC_FLAG', hit)

    def _pagina_cache_guardar(self):
        """Guarda la página recién parseada en el slot PC_NEXT (round-robin)."""
        b = self.b
        c = self.c
        b.clear(c['PC_PAGE'])
        b.clear(c['PC_TMP'])
        b.copy(self.pagina, c['PC_PAGE'], c['PC_TMP'])
        campos = ((1, 'PAGEOFF'), (2, 'MB0'), (3, 'MB1'), (4, 'MB2'),
                  (5, 'MB3'), (6, 'RES_PAGE'), (7, 'RES_OK'),
                  (8, 'PG_S'), (9, 'PG_I'), (10, 'PG_K'), (11, 'PG_CS'),
                  (12, 'MROT'), (13, 'MUU'))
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
        """En modo normal: cache hit evita árbol/xref; miss recorre y luego guarda."""
        def con_rango():
            self.si('CONSULTA', self.recorrer_paginas)
            def normal():
                self._pagina_cache_buscar()
                self._si_cero_addr(self.c['PC_FOUND'], self.recorrer_paginas)
            self.si_cero('CONSULTA', normal)
        con_rango()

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

    def _preparar_lectura_rango(self, src_nombre):
        """Carga la primera ventana desde la celda `src_nombre` en RS_*."""
        b = self.b
        c = self.c
        b.clear(c['RS_BASE'])
        b.clear(c['RS_TMP'])
        b.copy(c[src_nombre], c['RS_BASE'], c['RS_TMP'])
        # Primera ventana alineada al bloque cacheado; RS_POS queda en el
        # desplazamiento del stream dentro de la ventana.
        self._base_ventana(src_nombre)
        b.clear(c['RS_SRC'])
        b.clear(c['RS_TMP'])
        b.copy(c['RG_AL_BASE'], c['RS_SRC'], c['RS_TMP'])
        b.clear(c['RS_POS'])
        b.clear(c['RS_TMP'])
        b.copy(c[src_nombre], c['RS_POS'], c['RS_TMP'])
        self.restar('RS_POS', 'RG_AL_BASE')
        b.clear(c['RS_EOF'])
        self._pedir_rango('RS_SRC')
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
                # el parser en FORM_CONTENT_MAX.
                if max_salida >= FORM_CONTENT_MAX:
                    self.copiar('FORM_CAP', 'RSO_REM')
                else:
                    self.poner('RSO_REM', max_salida)
            else:
                self.copiar('FORM_CAP', 'RSO_REM')
            self._preparar_lectura_rango('ST_DPOS')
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
                self._emitir_byte_rango(bb, out, None)
            flate.emitir_flate(b, buffer=False, consumir=consumir,
                               base_fis=FLATE_OFF,
                               entrada_leer=leer_entrada)
        self._si_addr(self.rango, con_rango)
        self._si_cero_addr(self.rango, no_rango)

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
        """out = byte idx del chunk de contenido (corredor compacto)."""
        indice.leer_idx(self.b, corredor=CONT_STREAM_A, base=CONT_BASE,
                        idx=self.c[idx_nombre], out=self.c[out_nombre],
                        tmp=CONT_STREAM_TMP)

    def contenido_stream_escribir(self, idx_nombre, val_nombre):
        """byte idx del chunk de contenido = val."""
        indice.escribir_idx(self.b, corredor=CONT_STREAM_A, base=CONT_BASE,
                            idx=self.c[idx_nombre], val=self.c[val_nombre],
                            tmp=CONT_STREAM_TMP)

    def _cs_leer_pdf_addr(self, out):
        """Siguiente byte de la fuente PDF actual (CS_POS/CS_IREM) en `out`.

        En modo clasico lee de la arena del PDF; en modo rangos mantiene una
        ventana propia (CS_WBASE/CS_WLEN/CS_WPOS/CS_WREM) que se recarga con
        BFRANG cuando se agota.  _pedir_rango invalida CS_WREM, de modo que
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
            def recarga():
                self.copiar('CS_POS', 'CS_REQ')
                self._pedir_rango('CS_REQ')
                self.copiar('RG_BASE', 'CS_WBASE')
                self.copiar('RG_LEN', 'CS_WLEN')
                self.poner('CS_WPOS', 0)
                self.copiar('RG_LEN', 'CS_WREM')

            self.es_cero('CS_WREM', 'CS_F1')
            self.si('CS_F1', recarga)
            self.es_cero('CS_WREM', 'CS_F2')

            def eof():
                b.clear(out)
                self.poner('CS_IREM', 0)

            self.si('CS_F2', eof)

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

    def emitir_contenidos_stream(self):
        """Prepara el plan de /Contents para consumirlo por trozos.

        Deja CN_POS/CN_ARR/CN_HAVE para emitir_cs_reabastecer(), P_CLEN=0 y
        CS_PAGE=1 (CS_DONE=1 si la pagina no tiene contenido).  Sustituye a
        emitir_contenidos() en el parser del lector: aqui no se copia ni
        descomprime ningun stream.
        """
        b = self.b
        c = self.c
        self.poner('CLEN', 0)
        self.poner('CN_CNT', 0)
        self.poner('CS_PAGE', 0)
        self.poner('CS_MODE', 0)
        self.poner('CS_DONE', 0)
        self.poner('CS_POS', 0)
        self.poner('CS_IREM', 0)
        self.poner('CS_WBASE', 0)
        self.poner('CS_WLEN', 0)
        self.poner('CS_WPOS', 0)
        self.poner('CS_WREM', 0)
        self.poner('CS_GLEN', 0)
        self.poner('CS_GPOS', 0)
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
        self.scan_key('PAGEOFF', b'/Contents', b'endobj', 'CN_POS',
                      'CN_FOUND')

        def hay():
            self.saltar_ws('CN_POS')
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
                # --- dos filtros: {ASCIIHex, ASCII85} -> Flate ---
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
            # 64 MiB para streams pequenos; 1 GB si el comprimido pasa de
            # 10 MB, cupo ampliado para streams grandes.
            inflate.poner(b, c['CS_OMAX'], LIMITE_SALIDA_CONTENIDO, c['T4'])
            self.menor('RG_P2', 'ST_LEN', 'CS_F1')
            def grande():
                inflate.poner(b, c['CS_OMAX'],
                              LIMITE_SALIDA_CONTENIDO_GRANDE, c['T4'])
            self.si('CS_F1', grande)

        self.poner('CS_MODE', 0)
        self.buscar_off(num_nombre, 'ST_OFF', 'ST_OK')

        def hay_off():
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
                self.menor('ST_DPOS', 'LEN', 'ST_DPOSOK')

                def preparar():
                    self.copiar('LEN', 'LIM1')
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

    def _cs_intentar_siguiente(self):
        """Avanza un elemento de /Contents y abre su stream (o cierra)."""
        b = self.b
        c = self.c
        self.poner('CS_MODE', 0)
        self.menor('CN_CNT', 'C64S', 'CS_F1')

        def cap():
            self.poner('CN_HAVE', 0)

        self.si_cero('CS_F1', cap)

        def con_haber():
            def directo():
                self.parsear_ref('CN_POS', 'CN_NUM', 'CN_OK')

                def ok():
                    self.poner('CN_HAVE', 0)
                    b.add(c['CN_CNT'], 1)
                    self._cs_abrir_stream('CN_NUM')

                self.si('CN_OK', ok)

                def mal():
                    self.poner('CN_HAVE', 0)

                self.si_cero('CN_OK', mal)

            def arreglo():
                self.saltar_ws('CN_POS')
                self.leer_pdf('CN_POS', 'CN_C')
                self.igual('CN_C', 93, 'CN_F2')

                def cierra():
                    self.poner('CN_HAVE', 0)

                self.si('CN_F2', cierra)

                def elem():
                    self.parsear_ref('CN_POS', 'CN_NUM', 'CN_OK')

                    def ok():
                        b.add(c['CN_CNT'], 1)
                        self._cs_abrir_stream('CN_NUM')

                    self.si('CN_OK', ok)

                    def mal():
                        self.poner('CN_HAVE', 0)

                    self.si_cero('CN_OK', mal)

                self.si_cero('CN_F2', elem)

            self.si('CN_ARR', arreglo)
            self.si_cero('CN_ARR', directo)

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
                indice.escribir_idx(bb, corredor=CONT_STREAM_A,
                                    base=CONT_BASE,
                                    idx=c['CS_CHUNK_N'], val=c['CS_WB'],
                                    tmp=CONT_STREAM_TMP)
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
                self.no('CS_T3', 'CS_F3')

                def copia():
                    bb.clear(out)
                    bb.clear(c['T4'])
                    bb.copy(c['CS_T2'], out, c['T4'])

                self.si('CS_F3', copia)

            # directo pisa CS_F1; no re-testearlo para la rama else.
            self.si('CS_F1', directo)
            self.si('CS_PREK', con_pre)

        self.poner('CS_CHUNK_N', 0)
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

                    self.si('CS_F1', corre)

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
                                        indice.escribir_idx(
                                            b, corredor=CONT_STREAM_A,
                                            base=CONT_BASE,
                                            idx=c['CS_CHUNK_N'],
                                            val=c['CS_WB'],
                                            tmp=CONT_STREAM_TMP)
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
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.copiar(off_nombre, out_nombre)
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
        """Resuelve una referencia de objeto: xref primero, secuencial si falla.

        La búsqueda secuencial recorre el PDF entero y cada ventana de rangos
        se pide con BFRANG; usarla para cada /Length indirecto multiplica por
        varias veces el coste de leer el fichero.  buscar_off consulta la xref
        (clásica o streams) y, si la xref es inválida (FB_ON), ya hace el
        fallback secuencial; solo se repite ese fallback si la xref estaba
        activa pero la entrada no aparecía.
        """
        b = self.b
        self.buscar_off(num_nombre, off_nombre, ok_nombre)
        def fallback():
            self.si_cero('FB_ON', lambda: self.buscar_secuencial_objeto(
                num_nombre, off_nombre, ok_nombre))
        self.si_cero(ok_nombre, fallback)

    def resolver_valor_clave(self, off_nombre, clave, out_pos_nombre,
                             found_nombre):
        """Busca `clave` desde el offset `off` y resuelve refs `N G R`
        (hasta 2 saltos) con una búsqueda secuencial compacta."""
        b = self.b
        c = self.c
        self.scan_key(off_nombre, clave, b'stream', 'FT_XPOS',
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
        """/Length directo o referencia indirecta -> entero (saturado)."""
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.resolver_valor_clave(off_nombre, b'/Length', 'FT_T5',
                                  'FT_Z8')
        def hay():
            self.saltar_ws('FT_T5')
            self.leer_entero('FT_T5', out_len_nombre, ok_nombre)
        self.si('FT_Z8', hay)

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
                def barra():
                    dest = 'FT_K1'
                    self.poner(dest, 0)
                    self._byte_rel('FT_XPOS', 1, 'FT_C')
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
                    self.igual('FT_C', ord('B'), 'FT_F3')
                    def es_b():
                        self.poner('FT_K1', 1)
                        self.poner('FT_K3', 1)
                        self._avanzar_nombre_valor('FT_XPOS')
                        self.saltar_ws('FT_XPOS')
                        self.leer_entero('FT_XPOS', 'FT_BPC', 'FT_F4')
                    self.si('FT_F3', es_b)
                    self.igual('FT_C', ord('P'), 'FT_F3')
                    def es_p():
                        self.poner('FT_K1', 1)
                        self._avanzar_nombre_valor('FT_XPOS')
                        self.saltar_ws('FT_XPOS')
                        self.leer_entero('FT_XPOS', 'FT_PRED', 'FT_F4')
                    self.si('FT_F3', es_p)
                    self.igual('FT_C', ord('E'), 'FT_F3')
                    def es_e():
                        self.poner('FT_K1', 1)
                        self._avanzar_nombre_valor('FT_XPOS')
                        self.saltar_ws('FT_XPOS')
                        self.leer_entero('FT_XPOS', 'FT_EARLY', 'FT_F4')
                    self.si('FT_F3', es_e)
                    self.igual('FT_C', ord('C'), 'FT_F3')
                    def es_c():
                        self._byte_rel('FT_XPOS', 4, 'FT_C')
                        self.igual('FT_C', ord('u'), 'FT_F4')
                        def cols():
                            self.poner('FT_K1', 1)
                            self._avanzar_nombre_valor('FT_XPOS')
                            self.saltar_ws('FT_XPOS')
                            self.leer_entero('FT_XPOS', 'FT_COLUMNS', 'FT_F5')
                        self.si('FT_F4', cols)
                        def colors():
                            self.poner('FT_K1', 1)
                            self._avanzar_nombre_valor('FT_XPOS')
                            self.saltar_ws('FT_XPOS')
                            self.leer_entero('FT_XPOS', 'FT_COLORS', 'FT_F5')
                        self.si_cero('FT_F4', colors)
                    self.si('FT_F3', es_c)
                    def no_match():
                        b.add(c['FT_XPOS'], 1)
                    self.si_cero('FT_K1', no_match)
                    b.add(c['FT_K1'], 1)  # consume marca
                self.si('FT_F2', barra)
                def normal():
                    b.add(c['FT_XPOS'], 1)
                self.si_cero('FT_F2', normal)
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
                            self._saltar_cabecera_obj('FT_OBJ', 'FT_T1',
                                                      'FT_F9')
                            def okh():
                                self.calcular_fin_dict('FT_T1', 'FT_PEND',
                                                       'FT_F10')
                                def okd():
                                    self.copiar('FT_T1', 'FT_PSTART')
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
        b = self.b
        c = self.c
        self.poner('FT_ERR', 0)
        self.poner('FT_OK', 0)
        self.poner('FT_SIN', 0)
        self.poner('FT_CLEN', 0)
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
        """out = byte del PDF en idx, ya decodificado (0..255)."""
        b = self.b
        c = self.c
        if self.rango is None:
            self.dyn_leer(PDF_BASE, idx_nombre, out_nombre)
            b.sub(c[out_nombre], 1)
            return
        def con_rango():
            self._asegurar_ventana(idx_nombre)
            def en_slot0():
                self.dyn_leer(PDF_BASE, 'RG_REL', out_nombre)
            def en_slot1():
                self.dyn_leer(PDF_BASE + PDF_VENTANA, 'RG_REL', out_nombre)
            self.si_cero('RG_SLOT', en_slot0)
            self.si('RG_SLOT', en_slot1)
            b.sub(c[out_nombre], 1)
        def sin_rango():
            self.dyn_leer(PDF_BASE, idx_nombre, out_nombre)
            b.sub(c[out_nombre], 1)
        self._si_addr(self.rango, con_rango)
        self._si_cero_addr(self.rango, sin_rango)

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

    def parsear_ref(self, pos_nombre, num_nombre, ok_nombre):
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
        persistentes = {'ROOT', 'ROOTS', 'VALIDO', 'NXS', 'NCLS',
                        'DEC_VALID', 'DEC_OFF', 'OS_CACHED', 'OS_CNUM',
                        'PC_NEXT', 'LEN',
                        # Parametros de la xref stream decodificada en
                        # XRBUF_BASE: _fila_xref los necesita en paginas
                        # siguientes si DEC_VALID sigue a 1.
                        'DEC_W0', 'DEC_W1', 'DEC_W2', 'DEC_ROWSZ',
                        'DEC_NI', 'DEC_IS0', 'DEC_IS1', 'DEC_IS2',
                        'DEC_IS3', 'DEC_IC0', 'DEC_IC1', 'DEC_IC2',
                        'DEC_IC3', 'DEC_LENOUT',
                        # Cabecera de la cache del ObjStm decodificado en
                        # OSBUF_BASE (OS_CACHED/OS_CNUM ya se conservan).
                        'OS_CN', 'OS_CFIRST', 'OS_CLEN'}
        # OJO: self.sec_* / xst_off son direcciones (int), no nombres; el
        # bucle de limpieza consulta nombres de self.c. Anadir los nombres.
        for _i in range(len(self.sec_epos)):
            persistentes.add('SEC_EPOS%d' % _i)
            persistentes.add('SEC_START%d' % _i)
            persistentes.add('SEC_CNT%d' % _i)
        for _i in range(len(self.xst_off)):
            persistentes.add('XST_OFF%d' % _i)
        persistentes.update(n for n in self.c if n.startswith('RG_'))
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
        self.poner('FORM_CAP', FORM_CONTENT_MAX)
        self.poner('CONT_CAP', CONTENT_MAX)
        self.poner('CS_CAP', CONT_STREAM_MAX)
        self.poner('CS_PAGE', 0)
        self.poner('CS_MODE', 0)
        self.poner('CS_DONE', 0)
        self.poner('CS_POS', 0)
        self.poner('CS_IREM', 0)
        self.poner('CS_WBASE', 0)
        self.poner('CS_WLEN', 0)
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
        self.poner('C131072', min(XRBUF_MAX, OSBUF_MAX))
        self.poner('C102400', CONTENT_MAX)
        self.poner('C_VENT', PDF_VENTANA)
        self.poner('C_AUXMAX', PDF_MAX + AUX_MAX)
        self.poner('CXMAX1', 1000000)
        self.poner('AUX_CUR', PDF_MAX)
        self.poner('OK', 0)
        self.poner('BLANCA', 0)
        self.poner('CLEN', 0)
        # VALIDO es persistente entre páginas de una sesión: solo lo fija a 0
        # cargar_y_xref (primera página o modo clásico).
        self.poner('NPAGES', 0)
        self.poner('CONSULTA', 0)
        self.poner('OS_CACHED', 0)
        self.poner('OS_CNUM', 0)
        self.poner('DEC_VALID', 0)
        self.poner('MB0', 0)
        self.poner('MB1', 0)
        self.poner('MB2', 612)
        self.poner('MB3', 792)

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

    def igual_celdas(self, a, bb, salida):
        """salida = 1 si a == bb, si no 0."""
        b = self.b
        c = self.c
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

    def guardar_xst(self, off_addr):
        """Añade un descriptor de xref stream si cabe."""
        b = self.b
        c = self.c
        self.copiar('NXS', 'LK_D')
        for i in range(4):
            self.igual('LK_D', i, 'F1')
            def rama(i=i):
                self.copia_abs(off_addr, self.xst_off[i])
            self.si('F1', rama)
        self.menor('NXS', 'C4', 'F1')
        def inc():
            b.add(c['NXS'], 1)
        self.si('F1', inc)

    def guardar_sec(self):
        """Guarda un descriptor de subsección xref clásica."""
        b = self.b
        c = self.c
        self.copiar('NCLS', 'LK_D')
        for i in range(8):
            self.igual('LK_D', i, 'F1')
            def rama(i=i):
                self.copia_abs(c['POS'], self.sec_epos[i])
                self.copia_abs(c['X_START'], self.sec_start[i])
                self.copia_abs(c['X_COUNT'], self.sec_cnt[i])
            self.si('F1', rama)
        self.menor('NCLS', 'C8', 'F1')
        def inc():
            b.add(c['NCLS'], 1)
        self.si('F1', inc)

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
                    # Tope de secciones (32) y entradas (8192): una xref
                    # clásica con /Count enorme o malformada no cuelga.
                    self.menor('X_SECS', 'C32', 'X_LIM')

                    def sec_ok():
                        b.add(c['X_SECS'], 1)
                        self.leer_entero('POS', 'X_START', 'X_OK1')
                        self.leer_entero('POS', 'X_COUNT', 'X_OK2')
                        self.menor('X_COUNT', 'C8192', 'F1')
                        b.clear(c['X_F1'])
                        self.y('X_OK1', 'X_OK2', 'X_F1')
                        self.y('X_F1', 'F1', 'X_F1')
                        self.menor('POS', 'LEN', 'F2')
                        self.y('X_F1', 'F2', 'X_F1')

                        def guarda_desc():
                            self.saltar_ws('POS')
                            self.guardar_sec()
                            self.copiar('X_COUNT', 'X_J')
                            def salta():
                                self.menor('POS', 'LEN', 'F1')
                                self.menor('X_J', 'C8192', 'F2')
                                self.y('F1', 'F2', 'F1')
                                def paso_s():
                                    b.add(c['POS'], 20)
                                    b.sub(c['X_J'], 1)
                                self.si('F1', paso_s)
                                b.clear(c['X_F1'])
                                self.menor('X_J', 'C8192', 'X_F1')
                                self.si_cero('X_F1', lambda: b.clear(c['X_J']))
                            b.while_(c['X_J'], salta)
                            b.set(c['X_CONT'], 1)
                        self.si('X_F1', guarda_desc)
                    self.si('X_LIM', sec_ok)

                self.si('X_F2', seccion)

            def arranca():
                b.set(c['X_CONT'], 1)
            self.si('X_OK1', arranca)
            b.while_(c['X_CONT'], bucle)

        self.si('X_F1', clasica)
        self.no('X_F1', 'X_F2')

        def xref_stream():
            self.guardar_xst(c['XOFF'])
            self.copiar('XOFF', 'POS')
            self.parsear_trailer()

        self.si('X_F2', xref_stream)
        self.es_cero('XREFSTM', 'F1')
        self.no('F1', 'F2')

        def pendiente():
            self.guardar_xst(c['XREFSTM'])
        self.si('F2', pendiente)

    def parsear_trailer(self):
        b = self.b
        c = self.c
        for nombre in ('TR_RS', 'TR_PS', 'TR_XSS', 'TR_GT', 'TR_ROOTPOS',
                       'TR_PREVPOS', 'TR_XSPOS', 'ENC_ST', 'ENC_POS',
                       'ENC_OLD'):
            b.clear(c[nombre])
        self.copiar('POS', 'TR_POS')
        b.set(c['TR_CONT'], 1)
        claves = ((b'/Root', 'TR_RS', 'TR_ROOTPOS', 'TR_OLD1'),
                  (b'/Prev', 'TR_PS', 'TR_PREVPOS', 'TR_OLD2'),
                  (b'/XRefStm', 'TR_XSS', 'TR_XSPOS', 'TR_OLD3'),
                  (b'/Encrypt', 'ENC_ST', 'ENC_POS', 'ENC_OLD'))
        def cuerpo():
            self.menor('TR_POS', 'LEN', 'TR_POSOK')
            def dentro():
                self.leer_pdf('TR_POS', 'TR_C')
                b.add(c['TR_POS'], 1)
                _cuerpo_claves()
            self.si('TR_POSOK', dentro)
            self.si_cero('TR_POSOK', lambda: b.clear(c['TR_CONT']))

        def _cuerpo_claves():
            b = self.b
            c = self.c
            for clave, est, pos, old in claves:
                self.copiar(est, old)
                for s in range(len(clave)):
                    self.igual(old, s, 'TR_F1')
                    def rama(s=s, clave=clave, est=est):
                        self.igual('TR_C', clave[s], 'TR_F2')
                        self.no('TR_F2', 'TR_F3')
                        def ok():
                            self.poner(est, s + 1)
                        self.si('TR_F2', ok)
                        def mal():
                            b.clear(c[est])
                            self.igual('TR_C', clave[0], 'TR_F4')
                            def reinicia():
                                b.set(c[est], 1)
                            self.si('TR_F4', reinicia)
                        self.si('TR_F3', mal)
                    self.si('TR_F1', rama)
                self.igual(est, len(clave), 'TR_F1')
                def completa(est=est, pos=pos):
                    self.copiar('TR_POS', pos)
                    b.clear(c[est])
                    if est == 'ENC_ST':
                        self.poner('CIFRADO', 1)
                self.si('TR_F1', completa)
            self.igual('TR_C', 62, 'TR_F1')
            self.copiar('TR_F1', 'TR_F2')
            def sube():
                b.add(c['TR_GT'], 1)
            self.si('TR_F2', sube)
            self.no('TR_F2', 'TR_F3')
            def baja():
                b.clear(c['TR_GT'])
            self.si('TR_F3', baja)
            self.igual('TR_GT', 2, 'TR_F4')
            def cierra():
                b.clear(c['TR_CONT'])
                b.clear(c['TR_GT'])
            self.si('TR_F4', cierra)
        b.while_(c['TR_CONT'], cuerpo)
        self.es_cero('TR_ROOTPOS', 'F1')
        self.no('F1', 'F2')
        def hayroot():
            self.copiar('TR_ROOTPOS', 'POS')
            self.parsear_ref('POS', 'TMPOS_R', 'R_OK1')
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

    def buscar_clasica(self, num_nombre, off_nombre, ok_nombre):
        """Busca un objeto en las subsecciones xref clásicas (lazy)."""
        b = self.b
        c = self.c
        b.clear(c[off_nombre])
        b.clear(c[ok_nombre])
        b.clear(c['LK_FOUND'])
        for i in range(8):
            self.mayor_const('NCLS', i, 'F1')
            self.es_cero('LK_FOUND', 'F2')
            self.y('F1', 'F2', 'F3')

            def prueba(i=i):
                self.copia_abs(self.sec_start[i], c['LK_START'])
                self.copia_abs(self.sec_cnt[i], c['LK_CNT'])
                self.copia_abs(self.sec_epos[i], c['LK_EPOS'])
                self.menor(num_nombre, 'LK_START', 'F1')
                self.no('F1', 'F2')
                self.copiar('LK_START', 'LK_D')
                self.suma_a_celda('LK_CNT', 'LK_D')
                self.menor(num_nombre, 'LK_D', 'F3')
                self.y('F2', 'F3', 'F4')
                def marca():
                    b.set(c['LK_FOUND'], 1)
                self.si('F4', marca)
            self.si('F3', prueba)
        self.es_cero('LK_FOUND', 'F1')
        self.no('F1', 'F2')
        def hay():
            self.copiar('LK_EPOS', 'LK_POS')
            self.copiar(num_nombre, 'LK_D')
            self.sub_celda_nombres('LK_D', 'LK_START')
            for _ in range(20):
                self.suma_a_celda('LK_D', 'LK_POS')
            self.copiar('LK_POS', 'LK_IDX')
            b.add(c['LK_IDX'], 17)
            self.leer_pdf('LK_IDX', 'LK_T')
            self.igual('LK_T', 110, 'LK_OK')
            def es_n():
                self.copiar('LK_POS', 'LK_IDX')
                self.leer_entero('LK_IDX', 'LK_OFF', 'LK_OK')
                def tiene():
                    self.copiar('LK_OFF', off_nombre)
                    self.poner(ok_nombre, 1)
                self.si('LK_OK', tiene)
            self.si('LK_OK', es_n)
        self.si('F2', hay)

    def sub_celda_nombres(self, dst, src):
        """dst -= src, conservando src."""
        b = self.b
        c = self.c
        indice.resta_rapida(b, c['AR_ANC'], c[dst], c[dst], c[src],
                            c['AR_T0'], c['AR_T1'], c['AR_T2'])

    def _fila_xref(self, num_nombre):
        """Lee la fila de num en la tabla xref descomprimida de XRBUF_BASE."""
        b = self.b
        c = self.c
        b.clear(c['DEC_BASE'])
        b.clear(c['DEC_RANGE'])
        b.clear(c['DEC_ROWIDX'])
        b.clear(c['DEC_FOUND'])
        for i in range(4):
            self.mayor_const('DEC_NI', i, 'F1')

            def rango(i=i):
                is_n = 'DEC_IS%d' % i
                ic_n = 'DEC_IC%d' % i
                self.menor(num_nombre, is_n, 'F2')
                self.no('F2', 'F3')
                self.copiar(is_n, 'DEC_T')
                self.sumar(ic_n, 'DEC_T')
                self.menor(num_nombre, 'DEC_T', 'F4')
                self.y('F3', 'F4', 'F5')
                self.es_cero('DEC_RANGE', 'F2')
                self.y('F5', 'F2', 'F6')
                def elige():
                    self.copiar(num_nombre, 'DEC_ROWIDX')
                    self.sub_celda_nombres('DEC_ROWIDX', is_n)
                    self.sumar('DEC_BASE', 'DEC_ROWIDX')
                    b.set(c['DEC_RANGE'], 1)
                self.si('F6', elige)
                self.sumar(ic_n, 'DEC_BASE')
            self.si('F1', rango)
        self.es_cero('DEC_RANGE', 'F1')
        self.no('F1', 'F2')
        def hay():
            b.clear(c['DEC_ROFF'])
            self.copiar('DEC_ROWSZ', 'DEC_WID')
            def suma_filas():
                self.sumar('DEC_ROWIDX', 'DEC_ROFF')
                b.sub(c['DEC_WID'], 1)
            b.while_(c['DEC_WID'], suma_filas)
            # Fila dentro del buffer decodificado y ancho no nulo.
            self.es_cero('DEC_ROWSZ', 'F1')
            self.no('F1', 'F2')
            def con_rowsz():
                self.copiar('DEC_ROFF', 'DEC_WID')
                self.sumar('DEC_ROWSZ', 'DEC_WID')
                self.menor('DEC_LENOUT', 'DEC_WID', 'F3')
                self.no('F3', 'F4')
                def lee():
                    self.copiar('DEC_ROFF', 'DEC_POS')
                    self.leer_campo('DEC_W0', 'DEC_T')
                    self.es_cero('DEC_W0', 'F5')
                    def def_tipo():
                        self.poner('DEC_T', 1)
                    self.si('F5', def_tipo)
                    self.leer_campo('DEC_W1', 'DEC_F1')
                    self.leer_campo('DEC_W2', 'DEC_F2')
                    b.set(c['DEC_FOUND'], 1)
                self.si('F4', lee)
            self.si('F2', con_rowsz)
        self.si('F2', hay)

    def leer_campo(self, wid_nombre, out_nombre):
        """Lee un entero big-endian de wid bytes desde XRBUF_BASE[DEC_POS]."""
        b = self.b
        c = self.c
        self.poner(out_nombre, 0)
        self.copiar(wid_nombre, 'DEC_WID')
        def paso():
            self.dyn_leer(XRBUF_BASE, 'DEC_POS', 'DEC_VAL')
            b.add(c['DEC_POS'], 1)
            for _ in range(8):
                self.copiar(out_nombre, 'DEC_BI')
                b.clear(c[out_nombre])
                b.copy(c['DEC_BI'], c[out_nombre], c['DEC_TMP'])
                b.copy(c['DEC_BI'], c[out_nombre], c['DEC_TMP'])
                b.clear(c['DEC_BI'])
            self.sumar('DEC_VAL', out_nombre)
            b.sub(c['DEC_WID'], 1)
        b.while_(c['DEC_WID'], paso)

    def buscar_tipo1_decodificado(self, num_nombre, off_nombre, ok_nombre):
        b = self.b
        c = self.c
        b.clear(c[off_nombre])
        b.clear(c[ok_nombre])
        self._fila_xref(num_nombre)
        self.es_cero('DEC_FOUND', 'F1')
        def hay():
            self.igual('DEC_T', 1, 'F2')
            def es1():
                self.copiar('DEC_F1', off_nombre)
                self.poner(ok_nombre, 1)
            self.si('F2', es1)
        self.no('F1', 'F3')
        self.si('F3', hay)

    def lookup_decodificado(self, num_nombre, off_nombre, ok_nombre):
        b = self.b
        c = self.c
        self._fila_xref(num_nombre)
        self.es_cero('DEC_FOUND', 'F1')
        def hay():
            self.igual('DEC_T', 1, 'F2')
            def t1():
                self.copiar('DEC_F1', off_nombre)
                self.poner(ok_nombre, 1)
            self.si('F2', t1)
            self.igual('DEC_T', 2, 'F3')
            def t2():
                self.copiar('DEC_F1', 'OS_NUM')
                self.copiar('DEC_F2', 'OS_IDX')
                self.resolver_objstm(off_nombre, ok_nombre)
            self.si('F3', t2)
            # Entrada libre (tipo 0) en la xref stream más reciente: borra
            # cualquier entrada viva de una revisión anterior (XS_J marca
            # el tombstone para que buscar_off no siga con xrefs viejas).
            self.igual('DEC_T', 0, 'F5')
            def t0():
                self.poner('XS_J', 1)
            self.si('F5', t0)
        self.no('F1', 'F4')
        self.si('F4', hay)

    def decode_xref_stream(self, off_nombre):
        """Descomprime y parsea un xref stream a XRBUF_BASE."""
        b = self.b
        c = self.c
        b.clear(c['DEC_VALID'])
        self.copiar(off_nombre, 'DEC_OFF')
        self.poner('DEC_W0', 0)
        self.poner('DEC_W1', 0)
        self.poner('DEC_W2', 0)
        self.poner('DEC_SIZE', 0)
        self.poner('DEC_NI', 0)
        self.poner('DEC_LEN', 0)
        self.poner('DEC_FLATE', 0)
        self.poner('DEC_LENOUT', 0)
        b.clear(c['DEC_ROWSZ'])

        self.scan_key(off_nombre, b'/W', b'stream', 'XS_POS', 'XS_FOUND')
        self.es_cero('XS_FOUND', 'F1')
        def hay_w():
            self.saltar_ws('XS_POS')
            self.leer_pdf('XS_POS', 'XS_C')
            self.igual('XS_C', 91, 'F2')
            def corchete():
                b.add(c['XS_POS'], 1)
            self.si('F2', corchete)
            self.saltar_ws('XS_POS')
            self.leer_entero('XS_POS', 'DEC_W0', 'XS_F1')
            self.saltar_ws('XS_POS')
            self.leer_entero('XS_POS', 'DEC_W1', 'XS_F1')
            self.saltar_ws('XS_POS')
            self.leer_entero('XS_POS', 'DEC_W2', 'XS_F1')
        self.no('F1', 'F3')
        self.si('F3', hay_w)

        self.scan_key(off_nombre, b'/Size', b'stream', 'XS_POS', 'XS_FOUND')
        self.es_cero('XS_FOUND', 'F1')
        def hay_size():
            self.saltar_ws('XS_POS')
            self.leer_entero('XS_POS', 'DEC_SIZE', 'XS_F1')
        self.no('F1', 'F3')
        self.si('F3', hay_size)

        self.scan_key(off_nombre, b'/Index', b'stream', 'XS_POS', 'XS_FOUND')
        self.es_cero('XS_FOUND', 'F1')
        def hay_index():
            self.poner('DEC_TP', 1)
            self.saltar_ws('XS_POS')
            self.leer_pdf('XS_POS', 'XS_C')
            self.igual('XS_C', 91, 'XS_F1')
            def entra():
                b.add(c['XS_POS'], 1)
            self.si('XS_F1', entra)
            b.set(c['XS_C'], 1) if False else None
            b.set(c['XS_F3'], 1)

            def bucle():
                b.clear(c['XS_F3'])
                self.saltar_ws('XS_POS')
                self.leer_pdf('XS_POS', 'XS_C')
                self.igual('XS_C', 93, 'XS_F2')
                def fin():
                    pass
                self.si('XS_F2', fin)
                self.no('XS_F2', 'XS_F4')
                def par():
                    self.leer_entero('XS_POS', 'DEC_ST', 'XS_F1')
                    self.leer_entero('XS_POS', 'DEC_ROW', 'XS_F1')
                    self.copiar('DEC_NI', 'DEC_T')
                    for i in range(4):
                        self.igual('DEC_T', i, 'F1')
                        def guarda(i=i):
                            self.copiar('DEC_ST', 'DEC_IS%d' % i)
                            self.copiar('DEC_ROW', 'DEC_IC%d' % i)
                        self.si('F1', guarda)
                    self.menor('DEC_NI', 'C4', 'F5')
                    def inc_ni():
                        b.add(c['DEC_NI'], 1)
                    self.si('F5', inc_ni)
                    self.mayor_const('DEC_NI', 3, 'F5')
                    self.no('F5', 'F6')
                    def sigue():
                        b.set(c['XS_F3'], 1)
                    self.si('F6', sigue)
                self.si('XS_F4', par)
            b.while_(c['XS_F3'], bucle)
        self.no('F1', 'F3')
        self.si('F3', hay_index)

        self.es_cero('DEC_NI', 'F1')
        def pon_por_defecto():
            self.poner('DEC_NI', 1)
            self.poner('DEC_IS0', 0)
            self.poner('DEC_IC0', 0)
            self.sumar('DEC_SIZE', 'DEC_IC0')
        self.si('F1', pon_por_defecto)

        self.scan_key(off_nombre, b'/Length', b'stream', 'XS_POS', 'XS_FOUND')
        self.es_cero('XS_FOUND', 'F1')
        def hay_len():
            self.saltar_ws('XS_POS')
            self.leer_entero('XS_POS', 'DEC_LEN', 'XS_F1')
        self.no('F1', 'F3')
        self.si('F3', hay_len)

        self.scan_key(off_nombre, b'/Filter', b'stream', 'XS_POS', 'XS_FOUND')
        self.es_cero('XS_FOUND', 'F1')
        def hay_filtro():
            self.saltar_ws('XS_POS')
            self.leer_pdf('XS_POS', 'XS_C')
            self.igual('XS_C', 91, 'XS_F1')
            def corchete():
                b.add(c['XS_POS'], 1)
                self.saltar_ws('XS_POS')
                self.leer_pdf('XS_POS', 'XS_C')
            self.si('XS_F1', corchete)
            self.igual('XS_C', 47, 'XS_F2')
            def barra():
                b.add(c['XS_POS'], 1)
                self.consumir_palabra('XS_POS', b'FlateDecode', 'XS_F3')
                def fija():
                    self.poner('DEC_FLATE', 1)
                self.si('XS_F3', fija)
            self.si('XS_F2', barra)
        self.no('F1', 'F3')
        self.si('F3', hay_filtro)

        self.scan_key(off_nombre, b'stream', b'endobj', 'XS_POS', 'XS_FOUND')
        self.es_cero('XS_FOUND', 'F1')
        self.no('F1', 'F3')
        def hay_stream():
            self.copiar('XS_POS', 'DEC_DPOS')
            self.leer_pdf('DEC_DPOS', 'XS_C')
            self.igual('XS_C', 13, 'XS_F1')
            def cr():
                b.add(c['DEC_DPOS'], 1)
                self.leer_pdf('DEC_DPOS', 'XS_C')
                self.igual('XS_C', 10, 'XS_F2')
                def lf():
                    b.add(c['DEC_DPOS'], 1)
                self.si('XS_F2', lf)
            self.si('XS_F1', cr)
            self.no('XS_F1', 'XS_F3')
            def no_cr():
                self.igual('XS_C', 10, 'XS_F4')
                def lf():
                    b.add(c['DEC_DPOS'], 1)
                self.si('XS_F4', lf)
            self.si('XS_F3', no_cr)

            def comprimido():
                # Inflate directo PDF -> XRBUF_BASE: sin copia intermedia y
                # con src_resta (PDF guardado como byte+1).
                def no_rango():
                    inflate.emitir_inflate(b, PDF_BASE, c['DEC_LEN'],
                                           XRBUF_BASE, c['DEC_LENOUT'],
                                           INFLATE_WORK,
                                           src_off=c['DEC_DPOS'],
                                           src_resta=True)
                if self.rango is not None:
                    def con_rango():
                        self._preparar_lectura_rango('DEC_DPOS')
                        inflate.emitir_inflate(
                            b, PDF_BASE, c['DEC_LEN'],
                            XRBUF_BASE, c['DEC_LENOUT'], INFLATE_WORK,
                            src_leer=lambda bb, C, idx, out:
                                self._emitir_byte_rango(bb, out, idx))
                    self._si_addr(self.rango, con_rango)
                    self._si_cero_addr(self.rango, no_rango)
                else:
                    no_rango()

            def plano():
                self.copiar('DEC_DPOS', 'DEC_SRC')
                b.clear(c['DEC_I'])
                self.copiar('DEC_LEN', 'DEC_REM')
                def copia():
                    self.leer_pdf('DEC_SRC', 'DEC_VAL')
                    self.dyn_escribir(XRBUF_BASE, 'DEC_I', 'DEC_VAL')
                    b.add(c['DEC_SRC'], 1)
                    b.add(c['DEC_I'], 1)
                    b.sub(c['DEC_REM'], 1)
                b.while_(c['DEC_REM'], copia)
                self.copiar('DEC_I', 'DEC_LENOUT')

            self.si('DEC_FLATE', comprimido)
            self.es_cero('DEC_FLATE', 'F2')
            self.si('F2', plano)
            # Límite del buffer y ancho de fila: si no cabe o es 0, no vale.
            self.copiar('DEC_W0', 'DEC_ROWSZ')
            self.sumar('DEC_W1', 'DEC_ROWSZ')
            self.sumar('DEC_W2', 'DEC_ROWSZ')
            self.es_cero('DEC_ROWSZ', 'F1')
            self.no('F1', 'F2')
            def valida():
                self.menor('C131072', 'DEC_LENOUT', 'F3')
                self.no('F3', 'F4')
                def marca():
                    self.poner('DEC_VALID', 1)
                self.si('F4', marca)
            self.si('F2', valida)
        self.si('F3', hay_stream)

    def resolver_objstm(self, off_nombre, ok_nombre):
        """Resuelve un objeto comprimido en un ObjStm y lo copia a AUX.

        La primera vez que se pide un objeto de un ObjStm, este se descomprime
        una sola vez en OSBUF_BASE y su cabecera de pares (objnum, offset) se
        guarda en los arrays indexados OBJ_NUMS_BASE/OBJ_OFFS_BASE.  Las
        peticiones siguientes del mismo ObjStm (u otro objeto del mismo) son
        O(1) y no vuelven a inflar.  Solo se reemplaza la caché cuando se pide
        un ObjStm distinto.
        """
        b = self.b
        c = self.c
        b.clear(c[off_nombre])
        b.clear(c[ok_nombre])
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
                    self.copiar('AUX_CUR', 'OS_LIMIT')
                    self.sumar('OS_REM', 'OS_LIMIT')
                    b.add(c['OS_LIMIT'], 7)                  # " endobj"
                    self.menor('C_AUXMAX', 'OS_LIMIT', 'F5')  # 1 si no cabe
                    self.no('F5', 'F6')
                    def copia():
                        self.copiar('OS_CSTART', 'OS_SRC')
                        self.copiar('AUX_CUR', 'OS_AUX')
                        def byte():
                            self.dyn_leer(OSBUF_BASE, 'OS_SRC', 'OS_C')
                            b.add(c['OS_C'], 1)
                            self.dyn_escribir(PDF_BASE, 'AUX_CUR', 'OS_C')
                            b.add(c['OS_SRC'], 1)
                            b.add(c['AUX_CUR'], 1)
                            b.sub(c['OS_REM'], 1)
                        b.while_(c['OS_REM'], byte)
                        for ch in b' endobj':
                            self.poner('OS_C', ch + 1)
                            self.dyn_escribir(PDF_BASE, 'AUX_CUR', 'OS_C')
                            b.add(c['AUX_CUR'], 1)
                        self.copiar('OS_AUX', off_nombre)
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
        self.buscar_clasica('OS_NUM', 'OS_OFF', 'OS_OK')
        self.es_cero('OS_OK', 'F1')
        def no_clasica():
            self.buscar_tipo1_decodificado('OS_NUM', 'OS_OFF', 'OS_OK')
        self.no('F1', 'F2')
        self.si('F2', no_clasica)
        self.es_cero('OS_OK', 'F1')
        self.no('F1', 'F2')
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
            self.scan_key('OS_OFF', b'/Length', b'stream', 'OS_POS', 'OS_FOUND')
            self.es_cero('OS_FOUND', 'F1')
            def hay_len():
                self.saltar_ws('OS_POS')
                self.leer_entero('OS_POS', 'OS_LEN', 'OS_LP')
            self.no('F1', 'F2')
            self.si('F2', hay_len)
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
                                               src_resta=True)
                    if self.rango is not None:
                        def con_rango():
                            self._preparar_lectura_rango('OS_DPOS')
                            inflate.emitir_inflate(
                                b, PDF_BASE, c['OS_LEN'],
                                OSBUF_BASE, c['OS_LENOUT'], INFLATE_WORK,
                                src_leer=lambda bb, C, idx, out:
                                    self._emitir_byte_rango(bb, out, idx))
                        self._si_addr(self.rango, con_rango)
                        self._si_cero_addr(self.rango, no_rango)
                    else:
                        no_rango()
                def plano():
                    self.copiar('OS_DPOS', 'OS_SRC')
                    b.clear(c['OS_I'])
                    self.copiar('OS_LEN', 'OS_REM')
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
        self.menor('C131072', 'OS_LENOUT', 'F1')   # 1 si se pasa del buffer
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

    def buscar_secuencial_objeto(self, num_nombre, off_nombre, ok_nombre):
        """Busca la última aparición de `num G obj` en el PDF (xref dañada)."""
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.poner(off_nombre, 0)
        self.poner('FB_POS', 0)
        b.set(c['FB_ACC'], 1)

        def paso():
            b.clear(c['FB_ACC'])
            self.menor('FB_POS', 'LEN', 'FT_F20')
            def dentro():
                self.leer_pdf('FB_POS', 'FB_C')
                self._es_digito_celda('FB_C', 'FT_F21')
                def es_dig():
                    # byte anterior no dígito (o pos==0)
                    self.poner('FT_F22', 0)
                    self.es_cero('FB_POS', 'FT_F23')
                    def ini(): self.poner('FT_F22', 1)
                    self.si('FT_F23', ini)
                    def medio():
                        self.copiar('FB_POS', 'FT_T0')
                        b.sub(c['FT_T0'], 1)
                        self.leer_pdf('FT_T0', 'FB_PREV')
                        self._es_digito_celda('FB_PREV', 'FT_F24')
                        self.no('FT_F24', 'FT_F22')
                    self.si_cero('FT_F23', medio)
                    def intenta():
                        self.copiar('FB_POS', 'FB_T0')
                        self.leer_entero('FB_T0', 'FB_NUM', 'FT_F25')
                        def ok1():
                            self.celdas_iguales('FB_NUM', num_nombre, 'FT_F26')
                            def igual_num():
                                self.leer_entero('FB_T0', 'FB_DIG', 'FT_F27')
                                def ok2():
                                    self.saltar_ws('FB_T0')
                                    self.consumir_palabra('FB_T0', b'obj',
                                                          'FT_F28')
                                    def ok_obj():
                                        self.copiar('FB_POS', off_nombre)
                                        self.poner(ok_nombre, 1)
                                    self.si('FT_F28', ok_obj)
                                self.si('FT_F27', ok2)
                            self.si('FT_F26', igual_num)
                        self.si('FT_F25', ok1)
                    self.si('FT_F22', intenta)
                self.si('FT_F21', es_dig)
                b.add(c['FB_POS'], 1)
                b.set(c['FB_ACC'], 1)
            self.si('FT_F20', dentro)
            def fuera():
                b.clear(c['FB_ACC'])
            self.si_cero('FT_F20', fuera)
        b.while_(c['FB_ACC'], paso)

    def _scan_ultima(self, clave, out_pos_nombre, found_nombre,
                     contador_nombre):
        """Busca la última aparición de `clave` en todo el PDF."""
        b = self.b
        c = self.c
        self.poner(out_pos_nombre, 0)
        self.poner(found_nombre, 0)
        self.poner(contador_nombre, 0)
        self.poner('FB_POS', 0)
        b.set(c['FT_Z1'], 1)

        def bucle():
            b.clear(c['FT_Z1'])
            self.menor(contador_nombre, 'C16', 'FT_F1')
            def dentro():
                self.scan_key('FB_POS', clave, b'\xfe' * 8, 'FT_T5',
                              'FT_F2')
                def hay():
                    self.copiar('FT_T5', out_pos_nombre)
                    self.poner(found_nombre, 1)
                    b.add(c[contador_nombre], 1)
                    self.copiar('FT_T5', 'FB_POS')
                    b.set(c['FT_Z1'], 1)
                self.si('FT_F2', hay)
            self.si('FT_F1', dentro)
        b.while_(c['FT_Z1'], bucle)

    def recuperar_xref(self):
        """Reconstrucción secuencial mínima: último /Root, /Encrypt y FB_ON."""
        b = self.b
        c = self.c
        self.poner('FB_ON', 0)
        self._scan_ultima(b'/Root', 'FT_T6', 'FT_F3', 'FT_T7')
        self.si('FT_F3', lambda: self._parsear_root_recuperado())
        self._scan_ultima(b'/Encrypt', 'FT_T6', 'FT_F3', 'FT_T7')
        def cifra():
            self.poner('CIFRADO', 1)
        self.si('FT_F3', cifra)

    def _parsear_root_recuperado(self):
        b = self.b
        c = self.c
        self.copiar('FT_T6', 'FT_T5')
        self.saltar_ws('FT_T5')
        self.parsear_ref('FT_T5', 'FB_NUM', 'FT_F1')
        def ok():
            self.copiar('FB_NUM', 'ROOT')
            self.poner('ROOTS', 1)
            self.poner('FB_ON', 1)
            self.poner('VALIDO', 1)
        self.si('FT_F1', ok)

    def buscar_off(self, num_nombre, off_nombre, ok_nombre):
        b = self.b
        c = self.c
        self.poner(off_nombre, 0)
        self.poner(ok_nombre, 0)
        self.buscar_clasica(num_nombre, off_nombre, ok_nombre)
        b.clear(c['XS_I'])
        b.clear(c['XS_J'])
        b.set(c['XS_GO'], 1)
        def paso():
            b.clear(c['XS_GO'])
            self.es_cero(ok_nombre, 'F1')
            self.menor('XS_I', 'NXS', 'F2')
            self.y('F1', 'F2', 'F3')
            self.es_cero('XS_J', 'F5')
            self.y('F3', 'F5', 'F3')
            def dentro():
                b.clear(c['XS_OFF'])
                for i in range(4):
                    self.igual('XS_I', i, 'F1')
                    def sel(i=i):
                        self.copia_abs(self.xst_off[i], c['XS_OFF'])
                    self.si('F1', sel)
                self.es_cero('DEC_VALID', 'F1')
                self.igual_celdas('DEC_OFF', 'XS_OFF', 'F2')
                self.no('F2', 'F3')
                self.o('F1', 'F3', 'F4')
                def decod():
                    self.decode_xref_stream('XS_OFF')
                self.si('F4', decod)
                self.es_cero('DEC_VALID', 'F1')
                self.no('F1', 'F2')
                def busca():
                    self.lookup_decodificado(num_nombre, off_nombre, ok_nombre)
                self.si('F2', busca)
                b.add(c['XS_I'], 1)
            self.si('F3', dentro)
            self.es_cero(ok_nombre, 'F1')
            self.es_cero('XS_J', 'F5')
            self.y('F1', 'F5', 'F1')
            self.menor('XS_I', 'NXS', 'F2')
            self.y('F1', 'F2', 'F3')
            def sigue():
                b.set(c['XS_GO'], 1)
            self.si('F3', sigue)
        b.while_(c['XS_GO'], paso)
        self.es_cero(ok_nombre, 'F4')
        def fallback():
            self.si('FB_ON', lambda: self.buscar_secuencial_objeto(
                num_nombre, off_nombre, ok_nombre))
        self.si('F4', fallback)


    def tipo_por_offset(self, off_nombre, type_nombre):
        b = self.b
        c = self.c
        self.poner(type_nombre, 0)
        self.scan_key(off_nombre, b'/Type', b'endobj', 'TN_POS', 'TN_FOUND')
        def hay():
            self.poner('TN_OK', 1)
            self.saltar_ws('TN_POS')
            self.leer_pdf('TN_POS', 'TN_C')
            self.igual('TN_C', 47, 'TN_F1')
            def barra():
                b.add(c['TN_POS'], 1)
                for ch in b'Page':
                    self.leer_pdf('TN_POS', 'TN_C')
                    self.igual('TN_C', ch, 'TN_F1')
                    self.copiar('TN_F1', 'TN_F2')
                    def avanza():
                        b.add(c['TN_POS'], 1)
                    self.si('TN_F2', avanza)
                    self.no('TN_F2', 'TN_F3')
                    def falla():
                        b.clear(c['TN_OK'])
                    self.si('TN_F3', falla)
                self.leer_pdf('TN_POS', 'TN_C')
                self.igual('TN_C', 115, 'TN_F1')
                self.copiar('TN_F1', 'TN_F2')
                def paginas():
                    self.poner(type_nombre, 2)
                self.si('TN_F2', paginas)
                self.no('TN_F2', 'TN_F3')
                def pagina():
                    self.poner(type_nombre, 1)
                self.si('TN_F3', pagina)
                self.es_cero('TN_OK', 'F1')
                def invalida():
                    self.poner(type_nombre, 0)
                self.si('F1', invalida)
            self.si('TN_F1', barra)
        self.si('TN_FOUND', hay)

    def _buscar_heredado(self, off_nombre, clave, out_pos_nombre,
                         found_nombre):
        """Busca `clave` en el objeto y, si falta, en su cadena /Parent."""
        b = self.b
        c = self.c
        self.copiar(off_nombre, 'GEO_OFF')
        self.poner('GEO_DEPTH', tarjetas.LIMITE_ARBOL_PASOS)
        self.poner(found_nombre, 0)
        b.set(c['GEO_LOOP'], 1)

        def vuelta():
            b.clear(c['GEO_LOOP'])
            self.scan_key('GEO_OFF', clave, b'endobj', 'GEO_POS',
                          'GEO_FOUND')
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
                self.scan_key('GEO_OFF', b'/Parent', b'endobj', 'GEO_POS',
                              'GEO_FOUND')
                self.poner('GEO_T1', 0)
                def hay_padre():
                    self.saltar_ws('GEO_POS')
                    self.parsear_ref('GEO_POS', 'GEO_PARENT', 'GEO_OK')
                    def ok_ref():
                        self.buscar_off('GEO_PARENT', 'GEO_OFF', 'GEO_OK2')
                        def si_falla():
                            self.si_cero('FB_ON', lambda: self.buscar_secuencial_objeto(
                                'GEO_PARENT', 'GEO_OFF', 'GEO_OK2'))
                        self.si_cero('GEO_OK2', si_falla)
                        def ok_off():
                            b.sub(c['GEO_DEPTH'], 1)
                            self.es_cero('GEO_DEPTH', 'GEO_T2')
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

    def _leer_caja(self, off_nombre, clave, prefijo, found_nombre):
        """Lee [x0 y0 x1 y1] con signo en prefijo0..3 y prefijo_S0..3."""
        b = self.b
        c = self.c
        self.poner(found_nombre, 0)
        for i in range(4):
            sc = prefijo + '_S' + str(i)
            if sc in c:
                self.poner(sc, 0)
        self._buscar_heredado(off_nombre, clave, 'GEO_POS', 'GEO_FOUND')
        def hay():
            self.saltar_ws('GEO_POS')
            self.menor('GEO_POS', 'LEN', 'GEO_T0')
            def dentro():
                self.leer_pdf('GEO_POS', 'GEO_T1')
                self.igual('GEO_T1', 91, 'GEO_T2')
                def corchete():
                    b.add(c['GEO_POS'], 1)
                    self.poner('GEO_T3', 1)
                    for i in range(4):
                        cell = prefijo + str(i)
                        sign_cell = prefijo + '_S' + str(i)
                        self.saltar_ws('GEO_POS')
                        if sign_cell in c:
                            self.poner(sign_cell, 0)
                            self.menor('GEO_POS', 'LEN', 'GEO_T0')
                            def quita_signo(i=i, sign_cell=sign_cell):
                                self.leer_pdf('GEO_POS', 'GEO_T1')
                                self.igual('GEO_T1', 45, 'GEO_T2')  # '-'
                                def menos():
                                    self.poner(sign_cell, 1)
                                    b.add(c['GEO_POS'], 1)
                                self.si('GEO_T2', menos)
                                self.igual('GEO_T1', 43, 'GEO_T2')  # '+'
                                def mas():
                                    b.add(c['GEO_POS'], 1)
                                self.si('GEO_T2', mas)
                            self.si('GEO_T0', quita_signo)
                        self.saltar_ws('GEO_POS')
                        self.leer_entero('GEO_POS', cell, 'GEO_T4',
                                         decimales=True)
                        def fallo(cell=cell):
                            self.poner('GEO_T3', 0)
                        self.si_cero('GEO_T4', fallo)
                    def ok():
                        self.poner(found_nombre, 1)
                    self.si('GEO_T3', ok)
                self.si('GEO_T2', corchete)
            self.si('GEO_T0', dentro)
        self.si('GEO_FOUND', hay)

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

        Deja en MB0..MB3 la caja efectiva CropBox∩MediaBox (o MediaBox si
        falta/está vacía), MROT = rotación normalizada 0..3 (cuartos de
        vuelta horarios) y MUU = UserUnit (no altera el ajuste a píxel).
        """
        b = self.b
        c = self.c
        self.poner('MB0', 0)
        self.poner('MB1', 0)
        self.poner('MB2', 612)
        self.poner('MB3', 792)
        self._leer_caja(off_nombre, b'/MediaBox', 'MB', 'GEO_FOUND')
        def sin_media():
            self.poner('MB0', 0)
            self.poner('MB1', 0)
            self.poner('MB2', 612)
            self.poner('MB3', 792)
        self.si_cero('GEO_FOUND', sin_media)
        # CropBox
        self._leer_caja(off_nombre, b'/CropBox', 'GC0' if False else 'GC',
                        'GEO_FOUND')
        def intersecta():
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
        self.si('GEO_FOUND', intersecta)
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
                self.menor('GC_T0', 'GC_T1', 'GC_T4')
                self.no('GC_T4', 'GC_T5')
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

    def leer_mediabox(self, off_nombre):
        b = self.b
        c = self.c
        self.scan_key(off_nombre, b'/MediaBox', b'endobj', 'MB_POS', 'MB_FOUND')
        self.poner('MB_OK', 1)
        def hay():
            self.saltar_ws('MB_POS')
            self.leer_pdf('MB_POS', 'MB_C')
            self.igual('MB_C', 91, 'MB_F1')
            def corchete():
                b.add(c['MB_POS'], 1)
                for nombre in ('MB_TMP0', 'MB_TMP1', 'MB_TMP2', 'MB_TMP3'):
                    self.leer_entero('MB_POS', nombre, 'N_OK', decimales=True)
                    self.no('N_OK', 'F1')
                    def fallo():
                        b.clear(c['MB_OK'])
                    self.si('F1', fallo)
                def copia():
                    for i in range(4):
                        self.copiar('MB_TMP' + str(i), 'MB' + str(i))
                    self.poner('INHF', 1)
                self.si('MB_OK', copia)
            self.si('MB_F1', corchete)
        self.si('MB_FOUND', hay)

    def fallo_pagina(self):
        b = self.b
        c = self.c
        self.poner('BLANCA', 1)
        self.poner('OK', 0)
        self.poner('MB0', 0)
        self.poner('MB1', 0)
        self.poner('MB2', 612)
        self.poner('MB3', 792)
        b.clear(c['RUN'])
        b.clear(c['OUT'])
        b.clear(c['K_KIDS'])

    def emitir_contenidos(self):
        b = self.b
        c = self.c
        self.poner('CLEN', 0)
        self.poner('CN_CNT', 0)
        self.scan_key('PAGEOFF', b'/Contents', b'endobj', 'CN_POS', 'CN_FOUND')
        def hay():
            self.saltar_ws('CN_POS')
            self.leer_pdf('CN_POS', 'CN_C')
            self.igual('CN_C', 91, 'CN_F1')
            self.copiar('CN_F1', 'CN_ARR')
            def arreglo():
                b.add(c['CN_POS'], 1)
            self.si('CN_ARR', arreglo)
            self.no('CN_ARR', 'CN_DIRECT')
            self.poner('CN_HAVE', 1)
            def bucle():
                b.clear(c['CN_READY'])
                # tope de streams de contenido y de longitud total
                self.menor('CN_CNT', 'C64S', 'LIM1')
                self.si_cero('LIM1', lambda: b.clear(c['CN_HAVE']))
                self.menor('CLEN', 'CONT_CAP', 'LIM1')
                self.si_cero('LIM1', lambda: b.clear(c['CN_HAVE']))
                def es_arreglo():
                    self.saltar_ws('CN_POS')
                    self.leer_pdf('CN_POS', 'CN_C')
                    self.igual('CN_C', 93, 'CN_F2')
                    def cierra():
                        b.clear(c['CN_HAVE'])
                    self.si('CN_F2', cierra)
                    self.no('CN_F2', 'CN_F3')
                    def lee_ref():
                        self.parsear_ref('CN_POS', 'CN_NUM', 'CN_OK')
                        self.si('CN_OK', lambda: self.poner('CN_READY', 1))
                        self.es_cero('CN_OK', 'F4')
                        def error():
                            b.clear(c['CN_HAVE'])
                        self.si('F4', error)
                    self.si('CN_F3', lee_ref)
                self.si('CN_ARR', es_arreglo)
                def es_directo():
                    self.parsear_ref('CN_POS', 'CN_NUM', 'CN_OK')
                    self.si('CN_OK', lambda: self.poner('CN_READY', 1))
                self.si_cero('CN_ARR', es_directo)
                def procesa():
                    self.procesar_stream('CN_NUM')
                    b.add(c['CN_CNT'], 1)
                    # Sin separador: los streams de /Contents se concatenan
                    # como PDF real; un token puede cruzar la frontera.
                self.si('CN_READY', procesa)
                self.si('CN_ARR' if False else 'CN_DIRECT', lambda: b.clear(c['CN_HAVE']))
                self.si('CN_DIRECT', lambda: b.clear(c['CN_HAVE']))
            b.while_(c['CN_HAVE'], bucle)
        self.si('CN_FOUND', hay)

    def procesar_stream(self, num_nombre):
        b = self.b
        c = self.c
        # Conserva la caché de xref stream (DEC_VALID/DEC_OFF).
        self.buscar_off(num_nombre, 'ST_OFF', 'ST_OK')
        def hay_off():
            self.scan_key('ST_OFF', b'stream', b'endobj', 'ST_POS', 'ST_FOUND')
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
                # /Length directo o referencia indirecta
                self.leer_longitud_clave('ST_OFF', 'ST_LEN', 'ST_LOK')
                def sin_len():
                    self.poner('ST_LEN', 0)
                self.si_cero('ST_LOK', sin_len)
                # Límites: LIM1 = bytes que quedan en el PDF desde ST_DPOS;
                # LIM2 = hueco que queda en CONTENT_BASE hasta CONTENT_MAX.
                self.poner('LIM1', 0)
                self.poner('LIM2', 0)
                self.menor('ST_DPOS', 'LEN', 'ST_DPOSOK')
                def preparar():
                    self.copiar('LEN', 'LIM1')
                    self.restar('LIM1', 'ST_DPOS')
                    self.menor('CLEN', 'CONT_CAP', 'F1')
                    def cap_ok():
                        self.copiar('CONT_CAP', 'LIM2')
                        self.restar('LIM2', 'CLEN')
                    self.si('F1', cap_ok)
                    self.menor('LIM1', 'ST_LEN', 'F1')
                    def cap1():
                        self.copiar('LIM1', 'ST_LEN')
                    self.si('F1', cap1)
                    self.menor('LIM2', 'ST_LEN', 'F1')
                    def cap2():
                        self.copiar('LIM2', 'ST_LEN')
                    self.si('F1', cap2)
                self.si('ST_DPOSOK', preparar)
                self.si_cero('ST_DPOSOK', lambda: b.clear(c['ST_LEN']))
                self._hook_cifrado_stream_bf('stream', num_nombre,
                                             'ST_DPOS', 'ST_LEN')
                # Camino rápido: un único /Filter FlateDecode/Fl sin
                # /DecodeParms -> flate.py en streaming (hasta CONTENT_MAX).
                self.es_flate_simple('ST_OFF', 'ST_FLATE')
                def comprimido_fast():
                    b.clear(FLATE_IDX)
                    b.clear(FLATE_TMP)
                    if self.rango is not None:
                        def con_rango_fl():
                            self._preparar_lectura_rango('ST_DPOS')
                        def sin_rango_fl():
                            b.clear(FLATE_IDX)
                            b.clear(FLATE_TMP)
                            b.copy(c['ST_DPOS'], FLATE_IDX, FLATE_TMP)
                        self._si_addr(self.rango, con_rango_fl)
                        self._si_cero_addr(self.rango, sin_rango_fl)
                    else:
                        b.copy(c['ST_DPOS'], FLATE_IDX, FLATE_TMP)
                    b.clear(CONT_IDX)
                    b.clear(CONT_AUX)
                    b.copy(c['CLEN'], CONT_IDX, CONT_AUX)
                    b.clear(CONT_AUX)
                    def consumir(bb, C):
                        bb.clear(c['LIM1'])
                        bb.lt(CONT_IDX, c['CONT_CAP'], c['LIM1'],
                              c['T0'], c['T1'], c['T2'], scratch=c['T3'])
                        bb.clear(c['LIM2'])
                        bb.not_(c['LIM1'], c['LIM2'], c['T0'])
                        def escribe():
                            indice.escribir_idx(bb, corredor=CONT_A,
                                                base=CONT_BASE, idx=CONT_IDX,
                                                val=C['BYTE'], tmp=CONT_TMP)
                            bb.add(CONT_IDX, 1)
                        bb.if_(c['LIM1'], escribe)
                        def para():
                            bb.clear(C['LEN'])
                            bb.clear(C['EMIT_CONT'])
                            bb.clear(C['ACTIVO'])
                        bb.if_(c['LIM2'], para)
                    def lee_entrada(bb, C, out):
                        def con_rango_byte():
                            self._emitir_byte_rango(bb, out, None)
                        def sin_rango_byte():
                            inflate.leer_dinamico(bb, PDF_BASE, FLATE_IDX,
                                                  out, FLATE_TMP)
                            bb.sub(out, 1)
                            bb.add(FLATE_IDX, 1)
                        if self.rango is not None:
                            self._si_addr(self.rango, con_rango_byte)
                            self._si_cero_addr(self.rango, sin_rango_byte)
                        else:
                            sin_rango_byte()
                    flate.emitir_flate(b, buffer=False, consumir=consumir,
                                       base_fis=FLATE_OFF,
                                       entrada_leer=lee_entrada)
                    b.clear(c['CLEN'])
                    b.clear(CONT_AUX)
                    b.copy(CONT_IDX, c['CLEN'], CONT_AUX)
                    b.clear(CONT_AUX)
                self.si('ST_FLATE', comprimido_fast)

                def plano():
                    self.copiar('ST_DPOS', 'ST_SRC')
                    self.copiar('CLEN', 'ST_DST')
                    self.copiar('ST_LEN', 'ST_REM')
                    def copia():
                        self.leer_pdf('ST_SRC', 'ST_C')
                        self.contenido_escribir('ST_DST', 'ST_C')
                        b.add(c['ST_SRC'], 1)
                        b.add(c['ST_DST'], 1)
                        b.sub(c['ST_REM'], 1)
                    b.while_(c['ST_REM'], copia)
                    self.copiar('ST_DST', 'CLEN')

                def generico():
                    self.emitir_pipeline('ST_OFF', 'ST_DPOS', 'ST_LEN')
                    def okpipe():
                        self.volcar_flat_a_contenido()
                    self.si('FT_OK', okpipe)
                    self.si('FT_SIN', plano)
                self.si_cero('ST_FLATE', generico)
            self.si('ST_FOUND', hay_stream)
        self.si('ST_OK', hay_off)

    def recorrer_paginas(self):
        b = self.b
        c = self.c
        self.poner('INHF', 0)
        self.poner('BLANCA', 0)
        self.poner('OK', 0)
        self.poner('PAGEFOUND', 0)
        def fracaso():
            self.fallo_pagina()
        self.buscar_off('ROOT', 'OFF', 'OKOFF')
        def raiz_ok():
            self.scan_key('OFF', b'/Pages', b'endobj', 'TN_POS', 'TN_FOUND')
            def hay_pages():
                self.parsear_ref('TN_POS', 'PAGES', 'R_OK1')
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
                                self.scan_key('NP_OFF', b'/Count', b'endobj',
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
                        self.poner('STEPS', tarjetas.LIMITE_ARBOL_PASOS)
                        b.set(c['OUT'], 1)
                        b.set(c['RUN'], 1)
                        def paso():
                            self.poner('RUN', 1)
                            self.es_cero('STEPS', 'F1')
                            def agota():
                                self.fallo_pagina()
                            self.si('F1', agota)
                            self.no('F1', 'F2')
                            def decrementa():
                                b.sub(c['STEPS'], 1)
                            self.si('F2', decrementa)
                            self.si('RUN', lambda: (self.buscar_off('CUR', 'OFF', 'OKOFF')))
                            self.es_cero('OKOFF', 'F1')
                            def no_off():
                                self.fallo_pagina()
                            self.si('F1', no_off)
                            self.si('RUN', lambda: (self.leer_geometria('OFF'),
                                                    self.tipo_por_offset('OFF', 'TYPE')))
                            self.si('RUN', self.paso_pagina)
                        b.while_(c['OUT'], paso)
                    self.si_cero('CONSULTA', normal)
                self.si('R_OK1', pages_ok)
            self.si('TN_FOUND', hay_pages)
        self.si('OKOFF', raiz_ok)
        self.es_cero('OKOFF', 'F1')
        self.es_cero('RUN', 'F2')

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
                self.scan_key('OFF', b'/Kids', b'endobj', 'K_POS', 'K_FOUND')
                def hay_kids():
                    self.saltar_ws('K_POS')
                    self.leer_pdf('K_POS', 'K_C')
                    self.igual('K_C', 91, 'K_F1')
                    def corchete():
                        b.add(c['K_POS'], 1)
                        b.set(c['K_KIDS'], 1)
                        b.clear(c['K_CNT'])
                        b.clear(c['K_VIS'])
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
                                    self.buscar_off('K_REF', 'K_KIDOFF', 'K_OK2')
                                    self.es_cero('K_OK2', 'F2')
                                    def mal2():
                                        self.fallo_pagina()
                                    self.si('F2', mal2)
                                    self.si('K_OK2', lambda: self.tipo_por_offset('K_KIDOFF', 'K_TYPE'))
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

    def procesar_kid(self):
        b = self.b
        c = self.c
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
            def rama():
                self.scan_key('K_KIDOFF', b'/Count', b'endobj', 'K_CN_POS', 'K_CN_FOUND')
                self.poner('K_CNT', 0)
                def hay_cnt():
                    self.leer_entero('K_CN_POS', 'K_CNT', 'K_OK3')
                    self.es_cero('K_OK3', 'F2')
                    def mal():
                        self.fallo_pagina()
                    self.si('F2', mal)
                    def no_ciclo():
                        # Un /Kids que se apunta a si mismo no debe bajar.
                        self.igual_celdas('K_REF', 'CUR', 'K_F1')
                        def ciclo():
                            self.fallo_pagina()
                        self.si('K_F1', ciclo)
                        self.si_cero('K_F1', self.compara_cnt)
                    self.si('K_OK3', no_ciclo)
                self.si('K_CN_FOUND', hay_cnt)
                self.es_cero('K_CN_FOUND', 'F1')
                def sin_cnt():
                    self.fallo_pagina()
                self.si('F1', sin_cnt)
            self.si('F1', rama)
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
        """hash = (hash * 33 + ch) mod 2^64; ch es el byte crudo."""
        b = self.b
        c = self.c
        b.clear(c[acc_nombre])
        for _ in range(33):
            b.copy(c[hash_nombre], c[acc_nombre], c[tmp_nombre])
        b.copy(c[ch_nombre], c[acc_nombre], c[tmp_nombre])
        b.clear(c[hash_nombre])
        b.copy(c[acc_nombre], c[hash_nombre], c[tmp_nombre])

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
                # limitar a 31 caracteres; los nombres mayores no se cachean
                self.menor('NAME_LEN', 'C32', 'X_OK')
                b.clear(c['X_TMP'])
                b.copy(c['X_OK'], c['X_TMP'], c['T4'])
                def anade():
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
                    # tope de 31 caracteres.  La condicion del if_ va en
                    # X_FLAG: X_TMP es el temporal de _hash_paso y no puede
                    # estar a 1 mientras se ejecuta el cuerpo.
                    self.menor(out_len, 'C32', 'X_OK')
                    b.clear(c['X_TMP'])
                    b.clear(c['X_FLAG'])
                    b.copy(c['X_OK'], c['X_FLAG'], c['T4'])
                    def paso():
                        b.clear(c['X_TMP'])
                        self._hash_paso(out_hash, 'X_ACC', 'X_TMP', 'X_C')
                        b.add(c[out_len], 1)
                        b.add(c[pos_nombre], 1)
                        b.set(c['X_SCAN'], 1)
                    b.if_(c['X_FLAG'], paso)
                b.if_(c['X_TMP'], seguir)
                b.clear(c['X_TMP'])
            self.si('X_POSOK', dentro)
        b.while_(c['X_SCAN'], cuerpo)
        # ok = (0 < out_len < 32)
        self.menor('CI0', out_len, 'F1') if False else None
        self.es_cero(out_len, 'F1')
        b.clear(c['X_TMP'])
        b.copy(c['F1'], c['X_TMP'], c['T4'])
        def hay():
            self.menor(out_len, 'C32', 'X_OK')
            if ok_nombre != 'X_OK':
                b.copy(c['X_OK'], c[ok_nombre], c['T4'])
        b.clear(c['X_TMP'])
        b.not_(c['F1'], c['X_OK'], c['T4'])
        b.copy(c['X_OK'], c['X_TMP'], c['T4'])
        b.if_(c['X_TMP'], hay)
        for n in ('X_ACC', 'X_TMP', 'X_FLAG', 'X_DELIM', 'X_OK', 'F1'):
            if n != ok_nombre:
                b.clear(c[n])

    def buscar_nombre_ref(self, start_nombre, out_obj_nombre, ok_nombre):
        """Busca `/Nombre N 0 R` en el diccionario desde start_nombre.

        Compara longitud y hash de 64 bits del nombre con NAME_LEN/NAME_HASH
        (capturados por lector.py al leer el operando de `Do`).  Recorre como
        mucho 32768 bytes y no retrocede.
        """
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.poner(out_obj_nombre, 0)
        self.copiar(start_nombre, 'X_POS')
        self.poner('X_MAX', 32768)
        self.poner('X_CNT', 0)
        b.set(c['X_SCAN'], 1)
        def cuerpo():
            b.clear(c['X_SCAN'])
            self.menor('X_CNT', 'X_MAX', 'X_OK')
            self.menor('X_POS', 'LEN', 'X_POSOK')
            self.y('X_OK', 'X_POSOK', 'X_LIM')
            self.copiar('X_LIM', 'X_OK')
            b.clear(c['X_TMP'])
            b.copy(c['X_OK'], c['X_TMP'], c['T4'])
            def dentro():
                self.leer_pdf('X_POS', 'X_C')
                b.add(c['X_POS'], 1)
                b.add(c['X_CNT'], 1)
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
        self.es_digito('DO_C', 'X_OK')
        def es_ref():
            self.parsear_ref(pos_nombre, 'DO_N', 'DO_OK')
            def okref():
                self.buscar_off('DO_N', out_off_nombre, ok_nombre)
            b.if_(c['DO_OK'], okref)
        b.if_(c['X_OK'], es_ref)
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
        self.poner('RES_DEPTH', 32)
        self.poner('RES_LOOP', 1)
        def vuelta():
            b.clear(c['RES_LOOP'])
            self.scan_key('RES_OFF', b'/Resources', b'endobj', 'RES_POS', 'RES_FOUND')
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
                self.scan_key('RES_OFF', b'/Parent', b'endobj', 'RES_POS', 'RES_FOUND')
                def hay_padre():
                    self.saltar_ws('RES_POS')
                    self.parsear_ref('RES_POS', 'DO_N', 'DO_OK')
                    def ref_ok():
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
    # Pattern.  Usan el hash polinomico mod 251 del nombre capturado por
    # lector.py (RT_NHASH/RT_NLEN), igual que color_pdf.hash_nombre, para
    # comparar nombres sin bucles O(hash 64 bits).
    # ------------------------------------------------------------------
    @staticmethod
    def _hash251_nombre(nombre):
        datos = nombre if isinstance(nombre, bytes) else str(nombre).encode('latin-1')
        h = 0
        for ch in datos:
            h = (h * 5 + ch) % 251
        return h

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

    def consumir_nombre_mod251(self, pos_nombre, out_len, out_hash, ok_nombre):
        """Lee un nombre PDF (pos tras '/') acumulando longitud y hash mod 251."""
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
                self.menor(out_len, 'C32', 'RT_F3')
                def paso():
                    self._hash_mod251_paso('RT_C', out_hash)
                    b.add(c[out_len], 1)
                    b.add(c[pos_nombre], 1)
                    b.set(c['X_SCAN'], 1)
                self.si('RT_F3', paso)
            self.si('RT_F2', sigue)
        b.while_(c['X_SCAN'], cuerpo)
        self.es_cero(out_len, 'RT_F1')
        self.no('RT_F1', 'RT_F2')
        self.menor(out_len, 'C32', 'RT_F3')
        self.y('RT_F2', 'RT_F3', ok_nombre)
        for n in ('RT_C', 'RT_F1', 'RT_F2', 'RT_F3', 'X_SCAN'):
            b.clear(c[n])

    def coincide_nombre_mod251(self, nombre, out_nombre):
        """out = 1 si RT_NHASH == hash251(nombre) (nombres de operador)."""
        b = self.b
        c = self.c
        self.poner('RT_TMP', self._hash251_nombre(nombre))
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
        start_nombre y devuelve la posicion del valor (out_pos)."""
        b = self.b
        c = self.c
        self.poner(ok_nombre, 0)
        self.poner(out_pos, 0)
        self.poner(out_kind, 0)
        self.copiar(start_nombre, 'RT_POS')
        self.poner('RT_CNT', 0)
        self.poner('RT_MAX', 32768)
        b.set(c['RT_FLAG'], 1)
        def cuerpo():
            b.clear(c['RT_FLAG'])
            self.menor('RT_CNT', 'RT_MAX', 'RT_F1')
            def dentro():
                self.leer_pdf('RT_POS', 'RT_C')
                b.add(c['RT_POS'], 1)
                b.add(c['RT_CNT'], 1)
                self.igual('RT_C', 47, 'RT_F2')
                def barra():
                    # RT_POS ya quedo tras la barra; el resultado de consumir
                    # el nombre no debe compartir celda con ok_nombre (que
                    # significa "encontrado el nombre buscado").
                    self.consumir_nombre_mod251('RT_POS', 'RT_LEN', 'RT_HASH',
                                                'RT_OK2')
                    b.clear(c['RT_F3'])
                    self.celdas_iguales('RT_LEN', 'RT_NLEN', 'RT_F3')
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
                                         res_cell='RT_RES'):
        """Busca `/tipo << ... >>` en recursos activos y el nombre actual
        (RT_NHASH/RT_NLEN).  Salidas: RT_OK=1, RT_OBJ (offset de objeto si
        RT_KIND=0 o posicion del token inline si RT_KIND=1)."""
        b = self.b
        c = self.c
        for n in ('RT_OK', 'RT_OK2', 'RT_OBJ', 'RT_KIND', 'RT_DICT',
                  'RT_VALPOS', 'RT_POS', 'RT_FOUND'):
            b.clear(c[n])
        self.scan_key(res_cell, b'/' + tipo_bytes, b'endobj', 'RT_POS',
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

    def _rt_ext_leer_dash(self, pos_nombre):
        """Lee `/D [[...] phase]` inline -> RT_D_N, RT_D_Sk/Mk, RT_D_PS/PM."""
        b = self.b
        c = self.c
        self.poner('RT_D_N', 0)
        self.poner('RT_D_PS', 0)
        self.poner('RT_D_PM', 0)
        for k in range(5):
            self.poner('RT_D_S%d' % k, 0)
            self.poner('RT_D_M%d' % k, 0)
        self.saltar_ws(pos_nombre)
        self.leer_pdf(pos_nombre, 'RT_C')
        self.igual('RT_C', 91, 'RT_F1')
        def es_array():
            b.add(c[pos_nombre], 1)
            b.set(c['RT_Q2'], 1)
            self.poner('RT_Q3', 0)
            def paso():
                b.clear(c['RT_Q2'])
                self.saltar_ws(pos_nombre)
                self.leer_pdf(pos_nombre, 'RT_C')
                self.igual('RT_C', 93, 'RT_F1')
                self.copiar('RT_F1', 'RT_XF0')
                def cierra():
                    b.add(c[pos_nombre], 1)
                    self._rt_ext_leer_fijo(pos_nombre, 'RT_D_PS', 'RT_D_PM')
                self.si('RT_XF0', cierra)
                self.no('RT_XF0', 'RT_XF2')
                self.copiar('RT_XF2', 'RT_XF3')
                def elemento():
                    self._rt_ext_leer_fijo(pos_nombre, 'RT_S', 'RT_M')
                    self.copiar('RT_OK', 'RT_XF1')
                    def con_num():
                        self.poner('RT_CNT', 5)
                        self.menor('RT_D_N', 'RT_CNT', 'RT_F3')
                        def guarda():
                            for k in range(5):
                                self.igual('RT_D_N', k, 'RT_F4')
                                def copia(k=k):
                                    self.copiar('RT_S', 'RT_D_S%d' % k)
                                    self.copiar('RT_M', 'RT_D_M%d' % k)
                                self.si('RT_F4', copia)
                            b.add(c['RT_D_N'], 1)
                        self.si('RT_F3', guarda)
                        b.set(c['RT_Q2'], 1)
                    def sin_num():
                        b.add(c[pos_nombre], 1)
                        b.set(c['RT_Q2'], 1)
                    self.si('RT_XF1', con_num)
                    self.si_cero('RT_XF1', sin_num)
                self.si('RT_XF3', elemento)
                b.add(c['RT_Q3'], 1)
                self.poner('RT_MAX', 64)
                self.menor('RT_Q3', 'RT_MAX', 'RT_F1')
                def sigue():
                    b.set(c['RT_Q2'], 1)
                self.si('RT_Q2', sigue)
                self.no('RT_F1', 'RT_F2')
                def corta():
                    b.clear(c['RT_Q2'])
                self.si('RT_F2', corta)
            b.while_(c['RT_Q2'], paso)
        self.si('RT_F1', es_array)
        for n in ('RT_Q1', 'RT_Q2', 'RT_Q3', 'RT_CNT', 'RT_F1', 'RT_F2',
                  'RT_F3', 'RT_F4', 'RT_OK', 'RT_XF0', 'RT_XF1', 'RT_XF2',
                  'RT_XF3'):
            b.clear(c[n])

    def emitir_extraer_extgstate_runtime(self, ca_fill, ca_stroke, bm_out,
                                         smask_out, res_cell='RT_RES'):
        """Extrae /ExtGState del PDF activo para el nombre RT_NHASH/NLEN.

        Escribe ca (relleno), CA (trazo), BM (id BLEND_ID) y SMask (0/1) en
        las celdas indicadas. Las celdas RT_CA_SET/RT_CA2_SET/RT_BM_SET/
        RT_SM_SET indican que la clave estaba presente: una entrada de
        ExtGState solo cambia los parametros que especifica. RT_SM_NONE=1 si
        /SMask es /None (o su diccionario declara /S /None). Para Luminosity
        lee el grupo /G y deja su valor 0..255 en RT_SMVAL (soporta /G
        indirecto, stream FlateDecode y colores g/rg/RG/G).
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
            'RT_SM_FLAG2', 'RT_SM_OUTER', 'RT_SM_DEC', 'RT_SM_DESC')
        # El lector completo inyecta las celdas RT_* extendidas (prefijo
        # _EXTRA_PARSER_CELLS2); los Parser aislados de pruebas conservan la
        # extraccion clasica sin gastar celdas de estado.
        ext_completo = all(n in self.c for n in (
            'RT_LW_SET', 'RT_LC_V', 'RT_LJ_V', 'RT_ML_M', 'RT_RI_V',
            'RT_OP_V', 'RT_OPF_V', 'RT_OPM_V', 'RT_AIS_V', 'RT_TK_V',
            'RT_FL_M', 'RT_SA_V', 'RT_D_SET', 'RT_D_N', 'RT_D_S4',
            'RT_D_M4', 'RT_FONT_SET', 'RT_FONT_SS', 'RT_FONT_SM'))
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

        def encontrado():
            self.poner('RT_VALIDO', 1)
            for clave, destino, flag in ((b'/ca', ca_fill, 'RT_CA_SET'),
                                         (b'/CA', ca_stroke, 'RT_CA2_SET')):
                self.scan_key('RT_OBJ', clave, b'endobj', 'RT_POS', 'RT_FOUND')
                def hay(destino=destino, flag=flag):
                    self.poner(flag, 1)
                    self.emitir_leer_numero_byte_runtime('RT_POS', destino)
                self.si('RT_FOUND', hay)
            # --- ExtGState completo (v0.19) -----------------------------
            if ext_completo:
                # --- ExtGState completo (v0.19) -----------------------------
                def scan_fijo(clave, flag, s_out, m_out):
                    self.scan_key('RT_OBJ', clave, b'endobj', 'RT_POS', 'RT_FOUND')
                    def hay():
                        self.poner(flag, 1)
                        self._rt_ext_leer_fijo('RT_POS', s_out, m_out)
                    self.si('RT_FOUND', hay)
                def scan_bool(clave, flag, v_out):
                    self.scan_key('RT_OBJ', clave, b'endobj', 'RT_POS', 'RT_FOUND')
                    def hay():
                        self.poner(flag, 1)
                        self._rt_ext_leer_bool('RT_POS', v_out)
                    self.si('RT_FOUND', hay)
                def scan_uint(clave, flag, v_out):
                    self.scan_key('RT_OBJ', clave, b'endobj', 'RT_POS', 'RT_FOUND')
                    def hay():
                        self.poner(flag, 1)
                        self._rt_ext_leer_entero_en('RT_POS', v_out)
                    self.si('RT_FOUND', hay)
                scan_fijo(b'/LW', 'RT_LW_SET', 'RT_LW_S', 'RT_LW_M')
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
                self.scan_key('RT_OBJ', b'/RI', b'endobj', 'RT_POS', 'RT_FOUND')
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
                self.scan_key('RT_OBJ', b'/D', b'endobj', 'RT_POS', 'RT_FOUND')
                def hay_d():
                    self.poner('RT_D_SET', 1)
                    self._rt_ext_leer_dash('RT_POS')
                self.si('RT_FOUND', hay_d)
                # /Font [ nombre tamaño ]
                self.scan_key('RT_OBJ', b'/Font', b'endobj', 'RT_POS', 'RT_FOUND')
                def hay_font():
                    self.poner('RT_FONT_SET', 0)
                    self.saltar_ws('RT_POS')
                    self.leer_pdf('RT_POS', 'RT_C')
                    self.igual('RT_C', 91, 'RT_F1')
                    def abre():
                        b.add(c['RT_POS'], 1)
                        self.saltar_ws('RT_POS')
                        self.leer_pdf('RT_POS', 'RT_C')
                        self.igual('RT_C', 47, 'RT_F1')
                        def nombre():
                            b.add(c['RT_POS'], 1)
                            self.consumir_nombre_mod251(
                                'RT_POS', 'RT_FONT_LEN', 'RT_FONT_HASH', 'RT_OK')
                            def ok_nom():
                                self.saltar_ws('RT_POS')
                                self._rt_ext_leer_fijo('RT_POS', 'RT_FONT_SS',
                                                       'RT_FONT_SM')
                                self.poner('RT_FONT_SET', 1)
                            self.si('RT_OK', ok_nom)
                        self.si('RT_F1', nombre)
                    self.si('RT_F1', abre)
                self.si('RT_FOUND', hay_font)
            # /BM: nombre o array; se elige el primero soportado.
            self.scan_key('RT_OBJ', b'/BM', b'endobj', 'RT_POS', 'RT_FOUND')
            def hay_bm():
                self.poner('RT_BM_SET', 1)
                self.poner(bm_out, 0)
                self.saltar_ws('RT_POS')
                self.leer_pdf('RT_POS', 'RT_C')
                self.igual('RT_C', 91, 'RT_F1')
                def abre():
                    b.add(c['RT_POS'], 1)
                self.si('RT_F1', abre)
                self.poner('RT_CNT', 16)
                self.poner('RT_SM_W', 0)
                nombres_bm = ((b'Normal', 0), (b'Multiply', 1),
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
            self.si('RT_FOUND', hay_bm)
            # /SMask
            self.scan_key('RT_OBJ', b'/SMask', b'endobj', 'RT_POS', 'RT_FOUND')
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
                        self.emitir_extraer_smask_valor_runtime(
                            'RT_SMPOS', 'RT_SMVAL')
                    self.si('RT_OK2', ok)
                self.si('RT_F2', objeto_smask)
                def anula():
                    b.clear(c[smask_out])
                self.si('RT_SM_NONE', anula)
            self.si('RT_FOUND', hay_smask)
        self.si('RT_OK', encontrado)
        self.poner('RT_OK', 0)

    def emitir_extraer_smask_valor_runtime(self, pos_cell='RT_SMPOS',
                                           out_cell='RT_SMVAL'):
        """Valor 0..255 de un /SMask /S /Luminosity con grupo /G.

        Detecta /S /None (deja RT_SM_NONE=1) y /S /Alpha (255). Para
        /S /Luminosity localiza /G (inline o referencia), descomprime su
        stream si es /Filter /FlateDecode (hasta SMASK_BUF_MAX bytes) o lo
        copia tal cual, y recorre numeros y operadores g/G/rg/RG del
        contenido. Calcula (77R+151G+28B+128)//256. Si no aparece ningun
        operador de color (sombreados /Sh sh, imagenes, etc.) deja 255 para
        no anular el objeto; cualquier fallo tambien deja 255.
        """
        self._asegurar_celdas(
            'RT_F5', 'RT_F6', 'RT_F7', 'RT_F8', 'RT_T4',
            'RT_SMT', 'RT_MR', 'RT_MG', 'RT_MB',
            'RT_Q0', 'RT_Q1', 'RT_Q2', 'RT_Q3',
            'RT_SM_NONE', 'RT_SM_OFF', 'RT_SM_LEN', 'RT_SM_SRC',
            'RT_SM_OBJ', 'RT_SM_DPOS', 'RT_SM_ANY', 'RT_SM_CUR',
            'RT_SM_W', 'RT_SM_CAP',
            'RT_SM_T0', 'RT_SM_T1', 'RT_SM_T2', 'RT_SM_T3', 'RT_SM_T4',
            'RT_SM_T5', 'RT_SM_T6', 'RT_SM_T7', 'RT_SM_T8', 'RT_SM_T9',
            'RT_SM_T10', 'RT_SM_T11', 'RT_SM_T12', 'RT_SM_T13',
            'RT_SM_T14', 'RT_SM_T15', 'RT_SM_T16', 'RT_SM_T17',
            'RT_SM_T18', 'RT_SM_T19', 'RT_SM_GO', 'RT_SM_FLAG',
            'RT_SM_FLAG2', 'RT_SM_OUTER', 'RT_SM_DEC', 'RT_SM_DESC')
        b = self.b
        c = self.c
        self.poner('RT_SM_DESC', 0)
        from pdfparse import SMASK_BUF_BASE, SMASK_BUF_MAX
        T = ['RT_SM_T%d' % i for i in range(20)]
        for nm, val in (('C64', 64), ('C96', 96), ('C100', 100),
                        ('C123', 123)):
            self.poner(nm, val)
        self.poner(out_cell, 255)
        self.poner('RT_SMT', 0)
        self.scan_key(pos_cell, b'/S', b'endobj', 'RT_POS', 'RT_FOUND')
        def hay_s():
            self.saltar_ws('RT_POS')
            self.leer_pdf('RT_POS', 'RT_C')
            self.igual('RT_C', 47, 'RT_F1')
            def barra():
                b.add(c['RT_POS'], 1)
                self.copiar('RT_POS', 'RT_TMP')
                self.consumir_palabra('RT_TMP', b'Alpha', 'RT_OK')
                def alpha():
                    self.poner('RT_SMT', 1)
                self.si('RT_OK', alpha)
                self.copiar('RT_POS', 'RT_TMP')
                self.consumir_palabra('RT_TMP', b'None', 'RT_OK')
                def none_():
                    self.poner('RT_SM_NONE', 1)
                    b.clear(c[out_cell])
                self.si('RT_OK', none_)
            self.si('RT_F1', barra)
        self.si('RT_FOUND', hay_s)

        def luminosidad():
            self.scan_key(pos_cell, b'/G', b'endobj', 'RT_POS', 'RT_FOUND')
            def hay_g():
                self.saltar_ws('RT_POS')
                self.resolver_objeto_pdf('RT_POS', 'RT_OBJ', 'RT_KIND',
                                         'RT_OK2')
                def g_ok():
                    self.emitir_pos_objeto_runtime('RT_SM_OBJ')
                    self.scan_key('RT_SM_OBJ', b'stream', b'endobj',
                                  'RT_POS', 'RT_FOUND')
                    def hay_stream():
                        self.leer_pdf('RT_POS', 'RT_C')
                        self.igual('RT_C', 13, 'RT_F1')
                        def cr():
                            b.add(c['RT_POS'], 1)
                            self.leer_pdf('RT_POS', 'RT_C')
                            self.igual('RT_C', 10, 'RT_F2')
                            def lf():
                                b.add(c['RT_POS'], 1)
                            self.si('RT_F2', lf)
                        self.si('RT_F1', cr)
                        self.es_cero('RT_F1', 'RT_F2')
                        def no_cr():
                            self.igual('RT_C', 10, 'RT_F3')
                            def lf2():
                                b.add(c['RT_POS'], 1)
                            self.si('RT_F3', lf2)
                        self.si('RT_F2', no_cr)
                        self.copiar('RT_POS', 'RT_SM_DPOS')
                        self.poner('ST_LEN', 0)
                        self.poner('ST_LOK', 0)
                        self.leer_longitud_clave('RT_SM_OBJ', 'ST_LEN',
                                                 'ST_LOK')
                        def sin_len():
                            self.poner('ST_LEN', 512)
                        self.si_cero('ST_LOK', sin_len)
                        self.poner('RT_SM_CAP', SMASK_BUF_MAX)
                        self.menor('ST_LEN', 'RT_SM_CAP', 'RT_F1')
                        def cap():
                            self.poner('ST_LEN', SMASK_BUF_MAX)
                        self.si_cero('RT_F1', cap)
                        self.poner('RT_SM_OFF', 0)
                        self.poner('RT_SM_LEN', 0)
                        self.es_flate_simple('RT_SM_OBJ', 'ST_FLATE')
                        def flate_():
                            self.copiar('RT_SM_DPOS', 'ST_DPOS')
                            self._flujo_flate(SMASK_BUF_BASE, 'RT_SM_OFF',
                                              'RT_SM_LEN',
                                              max_salida=SMASK_BUF_MAX)
                        self.si('ST_FLATE', flate_)
                        def plano_():
                            self.copiar('RT_SM_DPOS', 'ST_SRC')
                            self.poner('RT_SM_OFF', 0)
                            def copia_bucle():
                                self.leer_pdf('ST_SRC', 'ST_C')
                                self.dyn_escribir(SMASK_BUF_BASE,
                                                  'RT_SM_OFF', 'ST_C')
                                b.add(c['ST_SRC'], 1)
                                b.add(c['RT_SM_OFF'], 1)
                                b.sub(c['ST_LEN'], 1)
                            b.while_(c['ST_LEN'], copia_bucle)
                            self.copiar('RT_SM_OFF', 'RT_SM_LEN')
                        self.si_cero('ST_FLATE', plano_)
                        for n in ('RT_MR', 'RT_MG', 'RT_MB',
                                  'RT_Q0', 'RT_Q1', 'RT_Q2', 'RT_Q3'):
                            self.poner(n, 0)
                        self.poner('RT_SM_ANY', 0)
                        self.poner('RT_SM_W', 0)

                        def lee_buf(pos, out):
                            self.dyn_leer(SMASK_BUF_BASE, pos, out)

                        def salta_ws(pos):
                            self.poner(T[14], 64)
                            self.poner(T[11], 1)
                            def ws_loop():
                                self.menor(pos, 'RT_SM_LEN', 'RT_SM_FLAG')
                                def mira():
                                    lee_buf(pos, T[0])
                                    self.poner(T[13], 0)
                                    for chv in (32, 10, 13, 9, 12):
                                        self.igual(T[0], chv, T[1])
                                        def marca():
                                            self.poner(T[13], 1)
                                        self.si(T[1], marca)
                                    def avanza():
                                        b.add(c[pos], 1)
                                    self.si(T[13], avanza)
                                    def para():
                                        self.poner(T[11], 0)
                                    self.es_cero(T[13], T[12])
                                    self.si(T[12], para)
                                self.si('RT_SM_FLAG', mira)
                                def sin():
                                    self.poner(T[11], 0)
                                self.es_cero('RT_SM_FLAG', T[12])
                                self.si(T[12], sin)
                                b.sub(c[T[14]], 1)
                                self.es_cero(T[14], T[12])
                                self.si(T[12], sin)
                            b.while_(c[T[11]], ws_loop)

                        def es_digito(ch, out):
                            self.menor(ch, 'C48', T[13])
                            def si_menor():
                                self.poner(out, 0)
                            self.si(T[13], si_menor)
                            self.es_cero(T[13], T[14])
                            def no_menor():
                                self.menor(ch, 'C58', T[13])
                                self.poner(out, 1)
                                def no():
                                    self.poner(out, 0)
                                self.si_cero(T[13], no)
                            self.si(T[14], no_menor)

                        def es_letra(ch, out):
                            self.menor(ch, 'C91', T[13])
                            self.menor('C64', ch, T[14])
                            self.y(T[13], T[14], T[15])
                            self.menor(ch, 'C123', T[13])
                            self.menor('C96', ch, T[14])
                            self.y(T[13], T[14], T[12])
                            self.o(T[15], T[12], out)

                        def es_alnum(ch, out):
                            es_digito(ch, T[16])
                            es_letra(ch, T[17])
                            self.o(T[16], T[17], out)

                        def peek(pos, off, out):
                            self.poner(T[13], 0)
                            self.copiar(pos, T[13])
                            for _ in range(off):
                                b.add(c[T[13]], 1)
                            self.menor(T[13], 'RT_SM_LEN', T[14])
                            self.poner(out, 0)
                            def lee():
                                lee_buf(T[13], out)
                            self.si(T[14], lee)

                        def salta_hasta_ws(pos):
                            self.poner(T[5], 64)
                            self.poner(T[6], 1)
                            def loop():
                                self.menor(pos, 'RT_SM_LEN', 'RT_SM_FLAG')
                                def mira():
                                    lee_buf(pos, T[0])
                                    self.poner(T[13], 0)
                                    for chv in (32, 10, 13, 9, 12,
                                                47, 91, 93, 60, 62, 40, 41):
                                        self.igual(T[0], chv, T[1])
                                        def marca():
                                            self.poner(T[13], 1)
                                        self.si(T[1], marca)
                                    def para():
                                        self.poner(T[6], 0)
                                    self.si(T[13], para)
                                    def avanza():
                                        b.add(c[pos], 1)
                                    self.es_cero(T[13], T[1])
                                    self.si(T[1], avanza)
                                self.si('RT_SM_FLAG', mira)
                                def sin():
                                    self.poner(T[6], 0)
                                self.es_cero('RT_SM_FLAG', T[1])
                                self.si(T[1], sin)
                                b.sub(c[T[5]], 1)
                                self.es_cero(T[5], T[1])
                                self.si(T[1], sin)
                            b.while_(c[T[6]], loop)

                        def skip_word(pos):
                            b.add(c[pos], 1)
                            self.poner(T[5], 16)
                            self.poner(T[6], 1)
                            def loop():
                                self.menor(pos, 'RT_SM_LEN', 'RT_SM_FLAG')
                                def mira():
                                    lee_buf(pos, T[0])
                                    es_alnum(T[0], T[18])
                                    def toma():
                                        b.add(c[pos], 1)
                                    self.si(T[18], toma)
                                    def para():
                                        self.poner(T[6], 0)
                                    self.es_cero(T[18], T[19])
                                    self.si(T[19], para)
                                self.si('RT_SM_FLAG', mira)
                                def sin():
                                    self.poner(T[6], 0)
                                self.es_cero('RT_SM_FLAG', T[19])
                                self.si(T[19], sin)
                                b.sub(c[T[5]], 1)
                                self.es_cero(T[5], T[19])
                                self.si(T[19], sin)
                            b.while_(c[T[6]], loop)

                        def parse_numero(pos, out_byte):
                            salta_ws(pos)
                            self.poner(T[6], 0)       # signo
                            self.poner(T[2], 0)       # parte entera
                            self.poner(T[3], 0)       # fraccion
                            self.poner(T[4], 0)       # digitos frac
                            self.poner(T[5], 0)       # punto visto
                            self.poner(T[7], 1)       # activo
                            self.poner('RT_SM_FLAG', 0)
                            self.menor(pos, 'RT_SM_LEN', 'RT_SM_FLAG')
                            def signo():
                                lee_buf(pos, T[0])
                                self.igual(T[0], 45, T[15])
                                def menos():
                                    self.poner(T[6], 1)
                                    b.add(c[pos], 1)
                                self.si(T[15], menos)
                                self.igual(T[0], 43, T[15])
                                def mas_():
                                    b.add(c[pos], 1)
                                self.si(T[15], mas_)
                            self.si('RT_SM_FLAG', signo)
                            for _ in range(8):
                                def un_paso():
                                    self.poner('RT_SM_FLAG', 0)
                                    self.menor(pos, 'RT_SM_LEN', 'RT_SM_FLAG')
                                    def con_byte():
                                        lee_buf(pos, T[0])
                                        es_digito(T[0], T[1])
                                        def digito():
                                            b.sub(c[T[0]], 48)
                                            def entero():
                                                self.poner(T[15], 0)
                                                for _ in range(10):
                                                    self.sumar(T[2], T[15])
                                                self.poner(T[2], 0)
                                                self.sumar(T[15], T[2])
                                                self.sumar(T[0], T[2])
                                                b.add(c[pos], 1)
                                                self.menor('C100', T[2], T[15])
                                                def capa():
                                                    self.poner(T[2], 100)
                                                self.si(T[15], capa)
                                            def fraccion():
                                                self.menor(T[4], 'C3', T[15])
                                                def acumula():
                                                    self.poner(T[13], 0)
                                                    for _ in range(10):
                                                        self.sumar(T[3], T[13])
                                                    self.poner(T[3], 0)
                                                    self.sumar(T[13], T[3])
                                                    self.sumar(T[0], T[3])
                                                    b.add(c[T[4]], 1)
                                                    b.add(c[pos], 1)
                                                self.si(T[15], acumula)
                                            self.es_cero(T[5], T[15])
                                            self.si(T[15], entero)
                                            self.es_cero(T[5], T[15])
                                            self.si_cero(T[15], fraccion)
                                        self.si(T[1], digito)
                                        def no_dig():
                                            self.igual(T[0], 46, 'RT_SM_FLAG')
                                            def punto():
                                                self.es_cero(T[5], T[15])
                                                def marca():
                                                    self.poner(T[5], 1)
                                                    b.add(c[pos], 1)
                                                self.si(T[15], marca)
                                                def ya_punto():
                                                    self.poner(T[7], 0)
                                                self.es_cero(T[5], 'RT_SM_FLAG2')
                                                self.si('RT_SM_FLAG2', ya_punto)
                                            self.si('RT_SM_FLAG', punto)
                                            def otro():
                                                self.poner(T[7], 0)
                                            self.es_cero('RT_SM_FLAG', T[15])
                                            self.si(T[15], otro)
                                        self.si_cero(T[1], no_dig)
                                    def sin_byte():
                                        self.poner(T[7], 0)
                                    self.si('RT_SM_FLAG', con_byte)
                                    self.es_cero('RT_SM_FLAG', T[15])
                                    self.si(T[15], sin_byte)
                                self.si(T[7], un_paso)
                            self.poner(out_byte, 0)
                            self.es_cero(T[6], T[15])
                            def positivo():
                                def con_entera():
                                    self.poner(out_byte, 255)
                                def solo_frac():
                                    self.poner(T[7], 0)
                                    for _ in range(256):
                                        self.sumar(T[3], T[7])
                                    self.poner(T[9], 1)
                                    for ndv in (1, 2, 3):
                                        self.igual(T[4], ndv, T[15])
                                        def den(ndv=ndv):
                                            self.poner(T[9], 10 ** ndv)
                                        self.si(T[15], den)
                                    self.poner(T[8], 0)
                                    self.poner('RT_SM_CUR', 1)
                                    def divide():
                                        self.menor(T[7], T[9], T[15])
                                        def para():
                                            b.clear(c['RT_SM_CUR'])
                                        self.si(T[15], para)
                                        def resta():
                                            self.restar(T[7], T[9])
                                            b.add(c[T[8]], 1)
                                        self.es_cero(T[15], T[10])
                                        self.si(T[10], resta)
                                        self.menor('C255', T[8], T[15])
                                        def tope():
                                            self.poner(T[8], 255)
                                            b.clear(c['RT_SM_CUR'])
                                        self.si(T[15], tope)
                                    b.while_(c['RT_SM_CUR'], divide)
                                    self.poner(out_byte, 0)
                                    self.sumar(T[8], out_byte)
                                self.si(T[2], con_entera)
                                self.es_cero(T[2], T[13])
                                self.si(T[13], solo_frac)
                            self.si(T[15], positivo)

                        # Bucle de tokens del contenido del grupo.
                        self.poner('RT_POS', 0)
                        self.poner('RT_SM_GO', 1)
                        def token_paso():
                            salta_ws('RT_POS')
                            self.poner('RT_SM_OUTER', 0)
                            self.menor('RT_POS', 'RT_SM_LEN', 'RT_SM_OUTER')
                            def dentro():
                                lee_buf('RT_POS', T[0])
                                es_digito(T[0], T[1])
                                self.igual(T[0], 43, T[2])
                                self.igual(T[0], 45, T[3])
                                self.igual(T[0], 46, T[4])
                                self.poner('RT_SM_DEC', 0)
                                self.o('RT_SM_DEC', T[1], 'RT_SM_DEC')
                                self.o('RT_SM_DEC', T[2], 'RT_SM_DEC')
                                self.o('RT_SM_DEC', T[3], 'RT_SM_DEC')
                                self.o('RT_SM_DEC', T[4], 'RT_SM_DEC')
                                def numerico():
                                    parse_numero('RT_POS', T[11])
                                    self.poner(T[13], 0)
                                    self.sumar('RT_Q1', T[13])
                                    self.poner('RT_Q2', 0)
                                    self.sumar(T[13], 'RT_Q2')
                                    self.poner(T[13], 0)
                                    self.sumar('RT_Q0', T[13])
                                    self.poner('RT_Q1', 0)
                                    self.sumar(T[13], 'RT_Q1')
                                    self.poner('RT_Q0', 0)
                                    self.sumar(T[11], 'RT_Q0')
                                    self.poner('RT_SM_W', 1)
                                def resto():
                                    self.igual(T[0], 47, 'RT_SM_FLAG')
                                    def nombre():
                                        b.add(c['RT_POS'], 1)
                                        salta_hasta_ws('RT_POS')
                                        self.poner('RT_SM_W', 0)
                                    self.si('RT_SM_FLAG', nombre)
                                    def no_nombre():
                                        self.igual(T[0], 40, 'RT_SM_FLAG')
                                        self.igual(T[0], 60, T[14])
                                        self.o('RT_SM_FLAG', T[14], 'RT_SM_FLAG')
                                        def cadena():
                                            b.add(c['RT_POS'], 1)
                                            self.poner(T[5], 128)
                                            self.poner(T[6], 1)
                                            def salta_cad():
                                                self.poner('RT_SM_FLAG2', 0)
                                                self.menor('RT_POS', 'RT_SM_LEN', 'RT_SM_FLAG2')
                                                def mira():
                                                    lee_buf('RT_POS', T[1])
                                                    b.add(c['RT_POS'], 1)
                                                    self.igual(T[1], 41, T[2])
                                                    self.igual(T[1], 62, T[3])
                                                    self.o(T[2], T[3], T[4])
                                                    def para():
                                                        self.poner(T[6], 0)
                                                    self.si(T[4], para)
                                                self.si('RT_SM_FLAG2', mira)
                                                def sin():
                                                    self.poner(T[6], 0)
                                                self.es_cero('RT_SM_FLAG2', T[13])
                                                self.si(T[13], sin)
                                                b.sub(c[T[5]], 1)
                                                self.es_cero(T[5], T[13])
                                                self.si(T[13], sin)
                                            b.while_(c[T[6]], salta_cad)
                                            self.poner('RT_SM_W', 0)
                                        self.si('RT_SM_FLAG', cadena)
                                        def no_cad():
                                            es_letra(T[0], 'RT_SM_FLAG')
                                            def palabra():
                                                self.poner('RT_SM_FLAG2', 0)
                                                self.igual(T[0], 103, T[1])
                                                self.igual(T[0], 71, T[2])
                                                self.o(T[1], T[2], 'RT_SM_FLAG')
                                                def gray():
                                                    peek('RT_POS', 1, T[10])
                                                    es_alnum(T[10], T[18])
                                                    def no_al():
                                                        self.poner('RT_MR', 0)
                                                        self.sumar('RT_Q0', 'RT_MR')
                                                        self.poner('RT_MG', 0)
                                                        self.sumar('RT_Q0', 'RT_MG')
                                                        self.poner('RT_MB', 0)
                                                        self.sumar('RT_Q0', 'RT_MB')
                                                        self.poner('RT_SM_ANY', 1)
                                                        b.add(c['RT_POS'], 1)
                                                        self.poner('RT_SM_W', 0)
                                                        self.poner('RT_SM_FLAG2', 1)
                                                    self.es_cero(T[18], T[19])
                                                    self.si(T[19], no_al)
                                                self.si('RT_SM_FLAG', gray)
                                                def no_gray():
                                                    self.igual(T[0], 114, 'RT_SM_FLAG')
                                                    def rgb():
                                                        peek('RT_POS', 1, T[10])
                                                        self.igual(T[10], 103, T[2])
                                                        self.igual(T[10], 71, T[3])
                                                        self.o(T[2], T[3], T[4])
                                                        def dos():
                                                            peek('RT_POS', 2, T[10])
                                                            es_alnum(T[10], T[18])
                                                            def no_al():
                                                                self.poner('RT_MR', 0)
                                                                self.sumar('RT_Q2', 'RT_MR')
                                                                self.poner('RT_MG', 0)
                                                                self.sumar('RT_Q1', 'RT_MG')
                                                                self.poner('RT_MB', 0)
                                                                self.sumar('RT_Q0', 'RT_MB')
                                                                self.poner('RT_SM_ANY', 1)
                                                                b.add(c['RT_POS'], 2)
                                                                self.poner('RT_SM_W', 0)
                                                                self.poner('RT_SM_FLAG2', 1)
                                                            self.es_cero(T[18], T[19])
                                                            self.si(T[19], no_al)
                                                        self.si(T[4], dos)
                                                    self.si('RT_SM_FLAG', rgb)
                                                self.es_cero('RT_SM_FLAG', T[13])
                                                self.si(T[13], no_gray)
                                                self.es_cero('RT_SM_FLAG2', T[13])
                                                def no_exito():
                                                    skip_word('RT_POS')
                                                    self.poner('RT_SM_W', 0)
                                                self.si(T[13], no_exito)
                                            self.si('RT_SM_FLAG', palabra)
                                            def no_letra():
                                                b.add(c['RT_POS'], 1)
                                                self.poner('RT_SM_W', 0)
                                            self.es_cero('RT_SM_FLAG', T[13])
                                            self.si(T[13], no_letra)
                                        self.si_cero('RT_SM_FLAG', no_cad)
                                    self.si_cero('RT_SM_FLAG', no_nombre)
                                self.si('RT_SM_DEC', numerico)
                                self.es_cero('RT_SM_DEC', T[13])
                                self.si(T[13], resto)
                            self.si('RT_SM_OUTER', dentro)
                            self.es_cero('RT_SM_OUTER', T[14])
                            def fuera():
                                b.clear(c['RT_SM_GO'])
                            self.si(T[14], fuera)

                        self.poner('RT_F5', 8192)
                        def paso_bucle():
                            self.poner('RT_SM_FLAG2', 0)
                            self.menor('RT_POS', 'RT_SM_LEN', 'RT_SM_FLAG2')
                            def dentro():
                                token_paso()
                            self.si('RT_SM_FLAG2', dentro)
                            b.sub(c['RT_F5'], 1)
                            self.es_cero('RT_F5', T[13])
                            def para():
                                b.clear(c['RT_SM_GO'])
                            self.si(T[13], para)
                        b.while_(c['RT_SM_GO'], paso_bucle)
                        def hay_color():
                            self.poner(T[7], 0)
                            for can, w in (('RT_MR', 77), ('RT_MG', 151),
                                           ('RT_MB', 28)):
                                for _ in range(w):
                                    self.sumar(can, T[7])
                            b.add(c[T[7]], 128)
                            self.poner(T[8], 0)
                            self.poner('RT_SM_CUR', 1)
                            def div():
                                self.menor(T[7], 'C256', T[15])
                                def para():
                                    b.clear(c['RT_SM_CUR'])
                                self.si(T[15], para)
                                def resta():
                                    b.sub(c[T[7]], 256)
                                    b.add(c[T[8]], 1)
                                self.es_cero(T[15], T[10])
                                self.si(T[10], resta)
                            b.while_(c['RT_SM_CUR'], div)
                            b.clear(c[out_cell])
                            self.sumar(T[8], out_cell)
                        self.si('RT_SM_ANY', hay_color)
                        # Tras consumir los colores (RT_Q/MR/MG/MB ya no se
                        # usan), buscar /Nombre sh y crear descriptor SMask.
                        # Solo si el /G no fue un relleno solido (sin
                        # operadores de color): /Nombre sh.
                        self.es_cero('RT_SM_ANY', 'IFC')
                        def solo_sombreado():
                            import smask_parser as _smsp
                            _smsp.emitir_extraer_smask_gradiente_runtime(
                                self, g_obj='RT_SM_OBJ', out_desc='RT_SM_DESC')
                        b.if_(c['IFC'], solo_sombreado)
                    self.si('RT_FOUND', hay_stream)
                self.si('RT_OK2', g_ok)
            self.si('RT_FOUND', hay_g)

        self.si_cero('RT_SMT', luminosidad)
        for n in ('RT_F1', 'RT_F2', 'RT_F3', 'RT_F4', 'RT_F5', 'RT_F6',
                  'RT_F7', 'RT_F8', 'RT_OK', 'RT_OK2', 'RT_FOUND',
                  'RT_POS', 'RT_TMP', 'RT_S', 'RT_M'):
            b.clear(c[n])

    def emitir_extraer_colorspace_runtime(self, tipo_out, ncomp_out,
                                          valido_out, res_cell='RT_RES'):
        """Extrae /ColorSpace del PDF activo para el nombre RT_NHASH/RT_NLEN.

        Salida: tipo 0=Gray,1=RGB,2=CMYK,3=Indexed,4=Separation,5=DeviceN,
        6=Pattern (Lab/CalRGB salen como 1 por compatibilidad historica).
        `ncomp_out` = componentes esperados; `valido_out` = 1 si se resolvio.
        Ademas deja en RT_CS_DESC la posicion del descriptor PDF para que
        `color_bf_runtime.aplicar_colorspace_runtime` evalue en runtime la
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
        self.coincide_nombre_mod251('Pattern', 'RT_F1')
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
                        self.coincide_nombre_mod251(nombre, 'RT_F1')
                        def intenta(clave=clave, tipo=tipo, ncomp=ncomp):
                            self.poner('RT_NHASH', self._hash251_nombre(clave))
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
        self.scan_key(dict_pos, clave, b'stream', 'RT_SH1', 'RT_SH14')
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
        self.scan_key(dict_pos, b'/ColorSpace', b'stream', 'RT_SH1',
                      'RT_SH14')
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
        self.menor('LEN', 'ML_TMP', 'ML_TMP2')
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
                self.menor('ST_DPOS', 'LEN', 'ML_FLAG')
                def con_dpos():
                    self.copiar('LEN', 'LIM1')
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
        digitos.  Acepta hasta tres decimales y redondea al 1/256 inferior.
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
                self.menor('MAT_CNT', 'C3', 'F2') if False else None
                # comparar MAT_CNT < 3 con una celda constante C32? usamos temp
                self.poner('MAT_TMP', 3)
                self.menor('MAT_CNT', 'MAT_TMP', 'F2')
                def dentro():
                    self.leer_pdf(pos_nombre, 'DO_C')
                    self.es_digito('DO_C', 'X_OK')
                    def dig():
                        b.clear(c['MAT_DIG'])
                        b.copy(c['DO_C'], c['MAT_DIG'], c['T4'])
                        b.sub(c['MAT_DIG'], 48)
                        self.mul10_sumar('MAT_FRAC', 'MAT_DIG')
                        b.add(c['MAT_CNT'], 1)
                        self.poner('MAT_ANY', 1)
                        b.add(c[pos_nombre], 1)
                        b.set(c['DO_SCAN'], 1)
                    b.if_(c['X_OK'], dig)
                b.if_(c['F2'], dentro)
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
    # OCG runtime (ISO 32000-1 8.11): /OCProperties, /Properties y pila
    # BMC/BDC/EMC.  La tabla de visibles vive en la region lineal OCG_*.
    # ------------------------------------------------------------------
    def _ocg_tab_leer(self, idx_nombre, out_nombre):
        indice.leer_idx(self.b, corredor=OCG_TABLA_CORR,
                        base=OCG_TABLA_BASE, idx=self.c[idx_nombre],
                        out=self.c[out_nombre], tmp=OCG_TABLA_TMP)

    def _ocg_tab_escribir(self, idx_nombre, val_nombre):
        indice.escribir_idx(self.b, corredor=OCG_TABLA_CORR,
                            base=OCG_TABLA_BASE, idx=self.c[idx_nombre],
                            val=self.c[val_nombre], tmp=OCG_TABLA_TMP)

    def _ocg_copiar(self, src_nombre, dst_nombre):
        """dst = src usando T4 como temporal a cero (no OCG_TMP*)."""
        b = self.b
        c = self.c
        b.clear(c['T4'])
        b.clear(c[dst_nombre])
        b.copy(c[src_nombre], c[dst_nombre], c['T4'])

    def emitir_ocg_init(self):
        """Limpia el estado OCG de la pagina y deja la tabla vacia."""
        import ocg as _ocg_mod
        b = self.b
        c = self.c
        _ocg_mod.IntegracionOCGBF(c).emitir_iniciar_bf(b, activo=0,
                                                       base_on=1)
        for n in ('OCG_OP_EST', 'OCG_GATE_TMP', 'OCG_TABLA_N', 'OCG_POS',
                  'OCG_FOUND', 'OCG_CAT_OFF', 'OCG_CAT_OK', 'OCG_OCPROPS',
                  'OCG_CONFIG', 'OCG_OK', 'OCG_OK2', 'OCG_CFG_POS',
                  'OCG_REF_NUM', 'OCG_REF_OK', 'OCG_I', 'OCG_IDX', 'OCG_OBJ',
                  'OCG_VIS', 'OCG_FOUND_TAB', 'OCG_OFF', 'OCG_ADDR',
                  'OCG_VAL', 'OCG_POL', 'OCG_RECURSOS', 'OCG_PROPS_OFF',
                  'OCG_PROP_OBJ', 'OCG_PROP_OK', 'OCG_PREV_LEN',
                  'OCG_PREV_HASH', 'OCG_ANY_ON', 'OCG_ANY_OFF', 'OCG_COUNT',
                  'OCG_REST', 'OCG_TMPPOS', 'OCG_TMPA', 'OCG_TMPB',
                  'OCG_TMPC', 'OCG_TMPD', 'OCG_TMPE', 'OCG_TMPF', 'OCG_TMPG',
                  'OCG_TMPH', 'OCG_PREV2', 'FORM_OCULTO'):
            if n in c:
                b.clear(c[n])
        self.poner('OCG_TABLA_N', 0)
        self.poner('OCG_ACTIVO', 0)
        self.poner('OCG_BASE_ON', 1)
        self.poner('OCG_VISIBLE', 1)
        self.poner('OCG_TABLA_N', 0)

    def emitir_ocg_vis_objeto(self, offset_nombre, vis_nombre):
        """vis_nombre = visibilidad (1/0) de un OCG por offset de objeto.

        Por defecto 1 (un objeto que no esta en /OCProperties se considera
        visible).  Busca el offset en la tabla lineal de OCGs.
        """
        b = self.b
        c = self.c
        self.poner(vis_nombre, 1)
        self.poner('OCG_FOUND_TAB', 0)
        self.poner('OCG_I', 0)
        b.set(c['OCG_COUNT'], 1)
        def vuelta():
            b.clear(c['OCG_COUNT'])
            self.menor('OCG_I', 'OCG_TABLA_N', 'OCG_OK')
            def dentro():
                # tabla de pares (offset, visible): indice = 2 * OCG_I
                self._ocg_copiar('OCG_I', 'OCG_IDX')
                b.clear(c['T4'])
                b.copy(c['OCG_I'], c['OCG_IDX'], c['T4'])
                self._ocg_tab_leer('OCG_IDX', 'OCG_VAL')
                self.celdas_iguales('OCG_VAL', offset_nombre, 'OCG_OK2')
                def match():
                    self.poner('OCG_FOUND_TAB', 1)
                    b.add(c['OCG_IDX'], 1)
                    self._ocg_tab_leer('OCG_IDX', vis_nombre)
                self.si('OCG_OK2', match)
                self.es_cero('OCG_FOUND_TAB', 'OCG_OK')
                def sigue():
                    b.add(c['OCG_I'], 1)
                    b.set(c['OCG_COUNT'], 1)
                self.si('OCG_OK', sigue)
            self.si('OCG_OK', dentro)
        b.while_(c['OCG_COUNT'], vuelta)

    def _ocg_eval_acumula(self):
        """Parsea una ref de OCG en OCG_EVAL_ARR y acumula su visibilidad.

        Deja OCG_EVAL_OK=1 si la referencia se parseo (y avanza
        OCG_EVAL_ARR); 0 si no.  Acumula en OCG_EVAL_ANY/ALL/ANYOFF/ALLOFF
        y OCG_EVAL_COUNT.
        """
        b = self.b
        c = self.c
        self.parsear_ref('OCG_EVAL_ARR', 'OCG_EVAL_REF', 'OCG_EVAL_OK')
        def ok_ref():
            self.buscar_off('OCG_EVAL_REF', 'OCG_EVAL_OFF', 'OCG_EVAL_TMP')
            def off_ok():
                self.emitir_ocg_vis_objeto('OCG_EVAL_OFF', 'OCG_EVAL_V')
            def off_no():
                self.poner('OCG_EVAL_V', 1)
            self.si('OCG_EVAL_TMP', off_ok)
            self.si_cero('OCG_EVAL_TMP', off_no)
            b.add(c['OCG_EVAL_COUNT'], 1)
            self.o('OCG_EVAL_ANY', 'OCG_EVAL_V', 'OCG_EVAL_ANY')
            self.y('OCG_EVAL_ALL', 'OCG_EVAL_V', 'OCG_EVAL_ALL')
            self.no('OCG_EVAL_V', 'OCG_EVAL_TMP')
            self.o('OCG_EVAL_ANYOFF', 'OCG_EVAL_TMP', 'OCG_EVAL_ANYOFF')
            self.y('OCG_EVAL_ALLOFF', 'OCG_EVAL_TMP', 'OCG_EVAL_ALLOFF')
        self.si('OCG_EVAL_OK', ok_ref)

    def emitir_ocg_eval_dict(self, dict_pos_nombre, vis_nombre):
        """Evalua un OCMD (diccionario u objeto) en ``dict_pos_nombre``.

        Busca ``/OCGs`` y ``/P`` (``AllOn``, ``AnyOn``, ``AnyOff``, ``AllOff``;
        por defecto ``AnyOn``).  Cada OCG referenciado se consulta en la tabla
        lineal por su offset; una referencia que no esta en ``/OCGs`` de
        ``/OCProperties`` se considera visible (tolerante).  Si no hay
        ``/OCGs`` deja ``vis_nombre = 1``.  ``/VE`` no se evalua en runtime
        (queda documentado; el camino Python si lo soporta).
        """
        b = self.b
        c = self.c
        self.poner(vis_nombre, 1)
        self.poner('OCG_EVAL_POL', 0)
        self.poner('OCG_EVAL_DONE', 0)
        # /P: nombre de politica (0 AnyOn, 1 AllOn, 2 AnyOff, 3 AllOff)
        self.scan_key(dict_pos_nombre, b'/P', b'endobj', 'OCG_EVAL_POS',
                      'OCG_EVAL_FOUND')
        def hay_p():
            self.saltar_ws('OCG_EVAL_POS')
            self.leer_pdf('OCG_EVAL_POS', 'OCG_EVAL_CH')
            self.igual('OCG_EVAL_CH', 47, 'OCG_EVAL_OK')
            def barra():
                b.add(c['OCG_EVAL_POS'], 1)
                for palabra, pol in ((b'AllOn', 1), (b'AnyOff', 2),
                                     (b'AllOff', 3)):
                    self.copiar('OCG_EVAL_POS', 'OCG_EVAL_TMP2')
                    self.consumir_palabra('OCG_EVAL_TMP2', palabra,
                                          'OCG_EVAL_OK')
                    def pon(pol=pol):
                        self.poner('OCG_EVAL_POL', pol)
                    self.si('OCG_EVAL_OK', pon)
            self.si('OCG_EVAL_OK', barra)
        self.si('OCG_EVAL_FOUND', hay_p)
        # /OCGs [...]
        self.poner('OCG_EVAL_COUNT', 0)
        self.poner('OCG_EVAL_ANY', 0)
        self.poner('OCG_EVAL_ALL', 1)
        self.poner('OCG_EVAL_ANYOFF', 0)
        self.poner('OCG_EVAL_ALLOFF', 1)
        self.scan_key(dict_pos_nombre, b'/OCGs', b'endobj', 'OCG_EVAL_POS',
                      'OCG_EVAL_FOUND')
        def hay_ocgs():
            self.copiar('OCG_EVAL_POS', 'OCG_EVAL_ARR')
            self.saltar_ws('OCG_EVAL_ARR')
            self.leer_pdf('OCG_EVAL_ARR', 'OCG_EVAL_CH')
            self.igual('OCG_EVAL_CH', 91, 'OCG_EVAL_REST')
            def es_array():
                b.add(c['OCG_EVAL_ARR'], 1)
                self.poner('OCG_EVAL_DONE', 1)
                self.poner('OCG_EVAL_LOOP', 1)
                def vuelta():
                    b.clear(c['OCG_EVAL_LOOP'])
                    self.saltar_ws('OCG_EVAL_ARR')
                    self.leer_pdf('OCG_EVAL_ARR', 'OCG_EVAL_CH')
                    self.igual('OCG_EVAL_CH', 93, 'OCG_EVAL_OK')
                    def cierra():
                        b.add(c['OCG_EVAL_ARR'], 1)
                    self.si('OCG_EVAL_OK', cierra)
                    self.es_cero('OCG_EVAL_OK', 'OCG_EVAL_TMP')
                    def elemento():
                        self.menor('OCG_EVAL_COUNT', 'C64', 'OCG_EVAL_OK')
                        def procesa():
                            self._ocg_eval_acumula()
                            # si era ref valida ya avanzo; si no, 1 byte
                            self.si_cero('OCG_EVAL_OK', lambda: b.add(
                                c['OCG_EVAL_ARR'], 1))
                            b.set(c['OCG_EVAL_LOOP'], 1)
                        self.si('OCG_EVAL_OK', procesa)
                    self.si('OCG_EVAL_TMP', elemento)
                b.while_(c['OCG_EVAL_LOOP'], vuelta)
            self.si('OCG_EVAL_REST', es_array)
            def unico():
                self._ocg_eval_acumula()
                self.si('OCG_EVAL_OK', lambda: self.poner(
                    'OCG_EVAL_DONE', 1))
            self.si_cero('OCG_EVAL_REST', unico)
        self.si('OCG_EVAL_FOUND', hay_ocgs)
        # seleccionar resultado segun /P solo si habia una lista valida
        def sel():
            def allon():
                self.copiar('OCG_EVAL_ALL', vis_nombre)
            def anyoff():
                self.copiar('OCG_EVAL_ANYOFF', vis_nombre)
            def alloff():
                self.copiar('OCG_EVAL_ALLOFF', vis_nombre)
            def anyon():
                self.copiar('OCG_EVAL_ANY', vis_nombre)
            self.igual('OCG_EVAL_POL', 1, 'OCG_EVAL_OK')
            self.si('OCG_EVAL_OK', allon)
            self.igual('OCG_EVAL_POL', 2, 'OCG_EVAL_OK')
            self.si('OCG_EVAL_OK', anyoff)
            self.igual('OCG_EVAL_POL', 3, 'OCG_EVAL_OK')
            self.si('OCG_EVAL_OK', alloff)
            self.igual('OCG_EVAL_POL', 0, 'OCG_EVAL_OK')
            self.si('OCG_EVAL_OK', anyon)
        self.si('OCG_EVAL_DONE', sel)

    def emitir_ocg_eval_objeto(self, offset_nombre, vis_nombre):
        """Evalua el objeto en ``offset_nombre`` como OCG o como OCMD.

        Primero busca el offset en la tabla lineal de OCGs (resultado exacto
        de ``/OCProperties``); si no esta, lo interpreta como OCMD y evalua su
        ``/OCGs`` + ``/P``.  Si tampoco es un OCMD con OCGs queda visible.
        """
        self.emitir_ocg_vis_objeto(offset_nombre, vis_nombre)
        def no_tabla():
            self.emitir_ocg_eval_dict(offset_nombre, vis_nombre)
        self.si_cero('OCG_FOUND_TAB', no_tabla)

    def emitir_ocg_eval_valor_pdf(self, pos_nombre, vis_nombre):
        """Evalua un valor /OC en la posicion ``pos_nombre`` del PDF.

        Acepta una referencia ``N 0 R`` a un OCG/OCMD o un diccionario
        directo ``<< ... >>`` (OCMD).  Deja ``vis_nombre = 1/0``; si el valor
        no es un diccionario/referencia reconocible queda visible (1).
        """
        b = self.b
        c = self.c
        self.poner(vis_nombre, 1)
        self.poner('OCG_EVAL_KIND', 0)
        self.poner('OCG_EVAL_OK', 0)
        self.poner('OCG_EVAL_VALPOS', 0)
        self.resolver_objeto_pdf(pos_nombre, 'OCG_EVAL_VALPOS',
                                 'OCG_EVAL_KIND', 'OCG_EVAL_OK')
        def hay():
            def es_ref():
                self.emitir_ocg_eval_objeto('OCG_EVAL_VALPOS', vis_nombre)
            def es_inline():
                self.saltar_ws('OCG_EVAL_VALPOS')
                self.leer_pdf('OCG_EVAL_VALPOS', 'OCG_EVAL_CH')
                self.igual('OCG_EVAL_CH', 60, 'OCG_EVAL_TMP')
                def dict_inline():
                    self.emitir_ocg_eval_dict('OCG_EVAL_VALPOS', vis_nombre)
                self.si('OCG_EVAL_TMP', dict_inline)
            self.si_cero('OCG_EVAL_KIND', es_ref)
            self.si('OCG_EVAL_KIND', es_inline)
        self.si('OCG_EVAL_OK', hay)

    def _ocg_set_por_offset(self, offset_nombre, valor):
        """Fija la visibilidad de la entrada OCG con ese offset."""
        b = self.b
        c = self.c
        self.poner('OCG_I', 0)
        b.set(c['OCG_ADDR'], 1)
        def vuelta():
            b.clear(c['OCG_ADDR'])
            self.menor('OCG_I', 'OCG_TABLA_N', 'OCG_OK')
            def dentro():
                self.poner('OCG_ANY_ON', 0)
                self._ocg_copiar('OCG_I', 'OCG_IDX')
                b.clear(c['T4'])
                b.copy(c['OCG_I'], c['OCG_IDX'], c['T4'])
                self._ocg_tab_leer('OCG_IDX', 'OCG_VAL')
                self.celdas_iguales('OCG_VAL', offset_nombre, 'OCG_OK2')
                def match():
                    self.poner('OCG_ANY_ON', 1)
                    b.add(c['OCG_IDX'], 1)
                    b.clear(c['OCG_VAL'])
                    if valor:
                        b.add(c['OCG_VAL'], int(valor) & 255)
                    self._ocg_tab_escribir('OCG_IDX', 'OCG_VAL')
                self.si('OCG_OK2', match)
                self.es_cero('OCG_ANY_ON', 'OCG_OK')
                def sigue():
                    b.add(c['OCG_I'], 1)
                    b.set(c['OCG_ADDR'], 1)
                self.si('OCG_OK', sigue)
            self.si('OCG_OK', dentro)
        b.while_(c['OCG_ADDR'], vuelta)

    def _ocg_set_por_offset_celda(self, offset_nombre, val_celda):
        """Como _ocg_set_por_offset pero con valor 0/1 en una celda."""
        b = self.b
        c = self.c
        self.poner('OCG_I', 0)
        b.set(c['OCG_ADDR'], 1)
        def vuelta():
            b.clear(c['OCG_ADDR'])
            self.menor('OCG_I', 'OCG_TABLA_N', 'OCG_OK')
            def dentro():
                self.poner('OCG_ANY_ON', 0)
                self._ocg_copiar('OCG_I', 'OCG_IDX')
                b.clear(c['T4'])
                b.copy(c['OCG_I'], c['OCG_IDX'], c['T4'])
                self._ocg_tab_leer('OCG_IDX', 'OCG_VAL')
                self.celdas_iguales('OCG_VAL', offset_nombre, 'OCG_OK2')
                def match():
                    self.poner('OCG_ANY_ON', 1)
                    b.add(c['OCG_IDX'], 1)
                    b.clear(c['OCG_VAL'])
                    b.copy(c[val_celda], c['OCG_VAL'], c['T4'])
                    self._ocg_tab_escribir('OCG_IDX', 'OCG_VAL')
                self.si('OCG_OK2', match)
                self.es_cero('OCG_ANY_ON', 'OCG_OK')
                def sigue():
                    b.add(c['OCG_I'], 1)
                    b.set(c['OCG_ADDR'], 1)
                self.si('OCG_OK', sigue)
            self.si('OCG_OK', dentro)
        b.while_(c['OCG_ADDR'], vuelta)

    def emitir_ocg_aplicar_uso_view(self):
        """Aplica /Usage /View /ViewState (ON/OFF) de cada OCG a la tabla.

        Se llama tras /BaseState, /OFF y /ON.  Recorre los OCGs de la tabla,
        busca ``/Usage`` en su objeto, resuelve ``/View`` y ``/ViewState`` y
        actualiza la visibilidad runtime.  Si falta alguno de los tres, deja
        el estado previo.  ``/Print``, ``/Export``, ``/Zoom`` y ``/Category``
        se exponen en el modelo Python (``ocg.py``), no en este runtime.
        """
        b = self.b
        c = self.c
        self.poner('OCG_I', 0)
        self.poner('OCG_EVAL_LOOP', 0)
        self.menor('OCG_I', 'OCG_TABLA_N', 'OCG_EVAL_OK')
        def hay():
            b.set(c['OCG_EVAL_LOOP'], 1)
        self.si('OCG_EVAL_OK', hay)
        def vuelta():
            b.clear(c['OCG_EVAL_LOOP'])
            self.menor('OCG_I', 'OCG_TABLA_N', 'OCG_EVAL_OK')
            def dentro():
                # offset del OCG i-esimo
                self._ocg_copiar('OCG_I', 'OCG_IDX')
                b.clear(c['T4'])
                b.copy(c['OCG_I'], c['OCG_IDX'], c['T4'])
                self._ocg_tab_leer('OCG_IDX', 'OCG_EVAL_OFF')
                self.poner('OCG_EVAL_V', 1)
                self.poner('OCG_EVAL_DONE', 0)
                self.scan_key('OCG_EVAL_OFF', b'/Usage', b'endobj',
                              'OCG_EVAL_POS', 'OCG_EVAL_FOUND')
                def hay_usage():
                    self.resolver_valor_dict('OCG_EVAL_POS',
                                             'OCG_EVAL_SAVE',
                                             'OCG_EVAL_OK')
                    def usage_ok():
                        self.scan_key('OCG_EVAL_SAVE', b'/View', b'endobj',
                                      'OCG_EVAL_POS', 'OCG_EVAL_FOUND')
                        def hay_view():
                            self.resolver_valor_dict('OCG_EVAL_POS',
                                                     'OCG_EVAL_SAVE',
                                                     'OCG_EVAL_OK')
                            def view_ok():
                                self.scan_key('OCG_EVAL_SAVE',
                                              b'/ViewState', b'endobj',
                                              'OCG_EVAL_POS',
                                              'OCG_EVAL_FOUND')
                                def hay_vs():
                                    self.saltar_ws('OCG_EVAL_POS')
                                    self.leer_pdf('OCG_EVAL_POS',
                                                  'OCG_EVAL_CH')
                                    self.igual('OCG_EVAL_CH', 47,
                                               'OCG_EVAL_OK')
                                    def barra():
                                        b.add(c['OCG_EVAL_POS'], 1)
                                        # ON
                                        self.copiar('OCG_EVAL_POS',
                                                    'OCG_EVAL_TMP2')
                                        self.consumir_palabra(
                                            'OCG_EVAL_TMP2', b'ON',
                                            'OCG_EVAL_OK')
                                        def on_():
                                            self.poner('OCG_EVAL_V', 1)
                                            self.poner('OCG_EVAL_DONE', 1)
                                        self.si('OCG_EVAL_OK', on_)
                                        # OFF
                                        self.copiar('OCG_EVAL_POS',
                                                    'OCG_EVAL_TMP2')
                                        self.consumir_palabra(
                                            'OCG_EVAL_TMP2', b'OFF',
                                            'OCG_EVAL_OK')
                                        def off_():
                                            self.poner('OCG_EVAL_V', 0)
                                            self.poner('OCG_EVAL_DONE', 1)
                                        self.si('OCG_EVAL_OK', off_)
                                    self.si('OCG_EVAL_OK', barra)
                                self.si('OCG_EVAL_FOUND', hay_vs)
                            self.si('OCG_EVAL_OK', view_ok)
                        self.si('OCG_EVAL_FOUND', hay_view)
                    self.si('OCG_EVAL_OK', usage_ok)
                self.si('OCG_EVAL_FOUND', hay_usage)
                def aplica():
                    self._ocg_set_por_offset_celda('OCG_EVAL_OFF',
                                                   'OCG_EVAL_V')
                self.si('OCG_EVAL_DONE', aplica)
                b.add(c['OCG_I'], 1)
                self.menor('OCG_I', 'OCG_TABLA_N', 'OCG_EVAL_OK')
                def sigue():
                    b.set(c['OCG_EVAL_LOOP'], 1)
                self.si('OCG_EVAL_OK', sigue)
            self.si('OCG_EVAL_OK', dentro)
        b.while_(c['OCG_EVAL_LOOP'], vuelta)

    def _ocg_parsear_array_agrega(self, pos_nombre):
        """Lee `/OCGs [ refs ]` y agrega (offset, BaseState) a la tabla."""
        b = self.b
        c = self.c
        self.saltar_ws(pos_nombre)
        self.leer_pdf(pos_nombre, 'OCG_TMPB')
        self.igual('OCG_TMPB', 91, 'OCG_TMPC')
        def es_array():
            b.add(c[pos_nombre], 1)
            b.set(c['OCG_COUNT'], 1)
            def vuelta():
                b.clear(c['OCG_COUNT'])
                self.saltar_ws(pos_nombre)
                self.leer_pdf(pos_nombre, 'OCG_TMPB')
                self.igual('OCG_TMPB', 93, 'OCG_TMPD')
                def cierra():
                    pass
                def procesa():
                    self.parsear_ref(pos_nombre, 'OCG_REF_NUM', 'OCG_REF_OK')
                    def okref():
                        self.buscar_off('OCG_REF_NUM', 'OCG_OFF', 'OCG_TMPE')
                        def okoff():
                            self.menor('OCG_TABLA_N', 'C32', 'OCG_TMPF')
                            def cabe():
                                self._ocg_copiar('OCG_TABLA_N', 'OCG_IDX')
                                b.clear(c['T4'])
                                b.copy(c['OCG_TABLA_N'], c['OCG_IDX'],
                                       c['T4'])
                                self.copiar('OCG_OFF', 'OCG_VAL')
                                self._ocg_tab_escribir('OCG_IDX', 'OCG_VAL')
                                b.add(c['OCG_IDX'], 1)
                                self.copiar('OCG_BASE_ON', 'OCG_VAL')
                                self._ocg_tab_escribir('OCG_IDX', 'OCG_VAL')
                                b.add(c['OCG_TABLA_N'], 1)
                            self.si('OCG_TMPF', cabe)
                            b.set(c['OCG_COUNT'], 1)
                        self.si('OCG_TMPE', okoff)
                    self.si('OCG_REF_OK', okref)
                self.si('OCG_TMPD', cierra)
                self.si_cero('OCG_TMPD', procesa)
            b.while_(c['OCG_COUNT'], vuelta)
        self.si('OCG_TMPC', es_array)

    def _ocg_parsear_lista_refs(self, pos_nombre, valor):
        """Recorre una lista de refs (`[...]` o una ref) y fija visibilidad."""
        b = self.b
        c = self.c
        self.saltar_ws(pos_nombre)
        self.leer_pdf(pos_nombre, 'OCG_TMPB')
        self.igual('OCG_TMPB', 91, 'OCG_TMPC')
        def es_array():
            b.add(c[pos_nombre], 1)
            b.set(c['OCG_COUNT'], 1)
            def vuelta():
                b.clear(c['OCG_COUNT'])
                self.saltar_ws(pos_nombre)
                self.leer_pdf(pos_nombre, 'OCG_TMPB')
                self.igual('OCG_TMPB', 93, 'OCG_TMPD')
                def cierra():
                    pass
                def procesa():
                    self.parsear_ref(pos_nombre, 'OCG_REF_NUM', 'OCG_REF_OK')
                    def okref():
                        self.buscar_off('OCG_REF_NUM', 'OCG_OFF', 'OCG_TMPE')
                        def okoff():
                            self._ocg_set_por_offset('OCG_OFF', valor)
                            b.set(c['OCG_COUNT'], 1)
                        self.si('OCG_TMPE', okoff)
                    self.si('OCG_REF_OK', okref)
                self.si('OCG_TMPD', cierra)
                self.si_cero('OCG_TMPD', procesa)
            b.while_(c['OCG_COUNT'], vuelta)
        self.si('OCG_TMPC', es_array)
        def no_array():
            self.parsear_ref(pos_nombre, 'OCG_REF_NUM', 'OCG_REF_OK')
            def okref():
                self.buscar_off('OCG_REF_NUM', 'OCG_OFF', 'OCG_TMPE')
                def okoff():
                    self._ocg_set_por_offset('OCG_OFF', valor)
                self.si('OCG_TMPE', okoff)
            self.si('OCG_REF_OK', okref)
        self.si_cero('OCG_TMPC', no_array)

    def _ocg_aplicar_lista(self, clave, valor):
        """Aplica `/OFF [refs]` o `/ON [refs]` del bloque /OCProperties."""
        b = self.b
        c = self.c
        self.copiar('OCG_OCPROPS', 'OCG_TMPPOS')
        b.set(c['OCG_REST'], 1)
        def vuelta():
            b.clear(c['OCG_REST'])
            self.scan_key('OCG_TMPPOS', clave, b'endobj', 'OCG_POS',
                          'OCG_FOUND')
            def hay():
                self.copiar('OCG_POS', 'OCG_TMPA')
                self.saltar_ws('OCG_TMPA')
                self.menor('OCG_TMPA', 'LEN', 'OCG_TMPB')
                def dentro():
                    self.leer_pdf('OCG_TMPA', 'OCG_TMPC')
                    self.igual('OCG_TMPC', 91, 'OCG_TMPD')
                    self.menor('OCG_TMPC', 'C48', 'OCG_TMPE')
                    self.no('OCG_TMPE', 'OCG_TMPF')
                    self.menor('OCG_TMPC', 'C58', 'OCG_TMPE')
                    self.y('OCG_TMPF', 'OCG_TMPE', 'OCG_TMPG')
                    self.o('OCG_TMPD', 'OCG_TMPG', 'OCG_TMPH')
                    def valida():
                        self._ocg_parsear_lista_refs('OCG_POS', valor)
                    self.si('OCG_TMPH', valida)
                    def rechaza():
                        self.copiar('OCG_POS', 'OCG_TMPPOS')
                        b.set(c['OCG_REST'], 1)
                    self.si_cero('OCG_TMPH', rechaza)
                self.si('OCG_TMPB', dentro)
            self.si('OCG_FOUND', hay)
        b.while_(c['OCG_REST'], vuelta)

    def emitir_ocg_cargar(self):
        """Parsea /OCProperties del catalogo (ROOT) a la tabla lineal.

        /OCGs [refs] inicia cada OCG al /BaseState (ON por defecto) y luego
        se aplican /OFF y /ON (gana /ON si una clave esta en ambos).
        """
        b = self.b
        c = self.c
        self.emitir_ocg_init()
        self.buscar_off('ROOT', 'OCG_CAT_OFF', 'OCG_CAT_OK')
        def con_cat():
            self.scan_key('OCG_CAT_OFF', b'/OCProperties', b'endobj',
                          'OCG_POS', 'OCG_FOUND')
            def hay_props():
                self.saltar_ws('OCG_POS')
                self.resolver_valor_dict('OCG_POS', 'OCG_OCPROPS', 'OCG_OK')
                def props_ok():
                    self.poner('OCG_ACTIVO', 1)
                    # /BaseState /OFF
                    self.scan_key('OCG_OCPROPS', b'/BaseState', b'endobj',
                                  'OCG_POS', 'OCG_FOUND')
                    def hay_bs():
                        self.saltar_ws('OCG_POS')
                        self.leer_pdf('OCG_POS', 'OCG_TMPB')
                        self.igual('OCG_TMPB', 47, 'OCG_TMPC')
                        def barra():
                            b.add(c['OCG_POS'], 1)
                            self.consumir_palabra('OCG_POS', b'OFF',
                                                  'OCG_TMPD')
                            def es_off():
                                self.poner('OCG_BASE_ON', 0)
                            self.si('OCG_TMPD', es_off)
                        self.si('OCG_TMPC', barra)
                    self.si('OCG_FOUND', hay_bs)
                    # /OCGs [refs]
                    self.scan_key('OCG_OCPROPS', b'/OCGs', b'endobj',
                                  'OCG_POS', 'OCG_FOUND')
                    def hay_ocgs():
                        self._ocg_parsear_array_agrega('OCG_POS')
                    self.si('OCG_FOUND', hay_ocgs)
                    self._ocg_aplicar_lista(b'/OFF', 0)
                    self._ocg_aplicar_lista(b'/ON', 1)
                    self.emitir_ocg_aplicar_uso_view()
                self.si('OCG_OK', props_ok)
            self.si('OCG_FOUND', hay_props)
        self.si('OCG_CAT_OK', con_cat)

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

        Entradas: FORM_CURRES (posicion de /Resources activa), NAME_LEN y
        NAME_HASH (nombre capturado tras `/`).  Salidas: FORM_OK, FORM_OBJ,
        FORM_OFF, FORM_RESPOS, MATS0..5/MATM0..5 (matriz /Matrix en Q8.8 con
        signo, identidad por defecto) y BBOX_S/M0..3.  No carga el stream:
        eso lo hace `cargar_form_stream` solo en un fallo de cache.
        """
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
        for i in range(4):
            b.clear(c['BBOX_S%d' % i])
            b.clear(c['BBOX_M%d' % i])
        # /XObject en los recursos actuales
        self.scan_key('FORM_CURRES', b'/XObject', b'endobj', 'RES_POS', 'RES_FOUND')
        def hay_xobject():
            self.saltar_ws('RES_POS')
            self.resolver_valor_dict('RES_POS', 'X_DICT', 'X_OK')
            def dict_ok():
                # buscar_nombre_ref ya resuelve la referencia N G R y deja
                # en FORM_OBJ el offset del objeto (no el numero de objeto).
                self.buscar_nombre_ref('X_DICT', 'FORM_OBJ', 'FORM_OK2')
            self.si('X_OK', dict_ok)
        self.si('RES_FOUND', hay_xobject)
        self.copiar('FORM_OK2', 'X_TMP')
        def resolvio():
            # Bug historico: se llamaba otra vez a buscar_off(FORM_OBJ),
            # tratando el offset como numero de objeto.  FORM_OBJ ya es el
            # offset resuelto; se copia directamente a FORM_OFF.
            self.copiar('FORM_OBJ', 'FORM_OFF')
            # comprobar /Subtype /Form
            self.scan_key('FORM_OFF', b'/Subtype', b'stream', 'RES_POS', 'RES_FOUND')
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
            # /Matrix [a b c d e f]
            self.scan_key('FORM_OFF', b'/Matrix', b'stream', 'RES_POS', 'RES_FOUND')
            def hay_matriz():
                self.saltar_ws('RES_POS')
                self.leer_pdf('RES_POS', 'DO_C')
                self.igual('DO_C', 91, 'F1')
                def corchete():
                    b.add(c['RES_POS'], 1)
                    for i in range(6):
                        self.leer_num_fijo('RES_POS', 'MATS%d' % i,
                                           'MATM%d' % i, 'MAT_OK')
                        self.saltar_ws('RES_POS')
                self.si('F1', corchete)
            self.si('RES_FOUND', hay_matriz)
            # /BBox [x0 y0 x1 y1]
            self.scan_key('FORM_OFF', b'/BBox', b'stream', 'RES_POS', 'RES_FOUND')
            def hay_bbox():
                self.saltar_ws('RES_POS')
                self.leer_pdf('RES_POS', 'DO_C')
                self.igual('DO_C', 91, 'F1')
                def corchete():
                    b.add(c['RES_POS'], 1)
                    for i in range(4):
                        self.leer_num_fijo('RES_POS', 'BBOX_S%d' % i,
                                           'BBOX_M%d' % i, 'MAT_OK')
                        self.saltar_ws('RES_POS')
                    self.poner('FORM_BBOX_OK', 1)
                self.si('F1', corchete)
            self.si('RES_FOUND', hay_bbox)
            # /Group del Form (transparencia, aislado, knockout, CS).
            self.emitir_extraer_grupo_de('FORM_OFF', 'FORM_GRUPO_S',
                                         'FORM_GRUPO_I', 'FORM_GRUPO_K',
                                         'FORM_GRUPO_CS', parada=b'stream')
            # /Resources del Form; si no trae, hereda los del padre.
            self.scan_key('FORM_OFF', b'/Resources', b'stream', 'RES_POS', 'RES_FOUND')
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
            self.scan_key('FORM_OFF', b'/OC', b'stream', 'RES_POS', 'RES_FOUND')
            def hay_oc():
                self.copiar('RES_POS', 'OCG_EVAL_POS')
                self.emitir_ocg_eval_valor_pdf('OCG_EVAL_POS', 'OCG_VIS')
                self.es_cero('OCG_VIS', 'OCG_OK')
                def oculto():
                    self.poner('FORM_OCULTO', 1)
                self.si('OCG_OK', oculto)
            self.si('RES_FOUND', hay_oc)
        self.si('X_TMP', resolvio)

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
            self.menor('ST_DPOS', 'LEN', 'ST_DPOSOK')
            def preparar_form():
                self.copiar('LEN', 'LIM1')
                self.restar('LIM1', 'ST_DPOS')
                self.copiar('FORM_CAP', 'LIM2')
                self.menor('LIM1', 'ST_LEN', 'F1')
                def cap1():
                    self.copiar('LIM1', 'ST_LEN')
                self.si('F1', cap1)
                self.menor('LIM2', 'ST_LEN', 'F1')
                def cap2():
                    self.copiar('LIM2', 'ST_LEN')
                self.si('F1', cap2)
            self.si('ST_DPOSOK', preparar_form)
            self.si_cero('ST_DPOSOK', lambda: b.clear(c['ST_LEN']))
            self._hook_cifrado_stream_bf('stream', 'FORM_OBJ',
                                         'ST_DPOS', 'ST_LEN')
            self.es_flate_simple('FORM_OFF', 'ST_FLATE')
            def truncado():
                self.poner('ST_TRUNC', 1)
                self.poner('ST_OK', 0)
                self.poner('FORM_LEN', 0)
            def comprimido():
                self._flujo_flate(
                    base, 'FORM_DSTOFF', 'FL_OUT',
                    max_salida=(int(max_len)
                                if max_len is not None else FORM_CONTENT_MAX))
                self.copiar('FL_OUT', 'FORM_LEN')
                self.restar('FORM_LEN', 'FORM_DSTOFF')
                self.poner('ST_OK', 1)
                def corta():
                    self.poner('ST_OK', 0)
                    self.poner('FORM_LEN', 0)
                self.si('ST_TRUNC', corta)
            self.si('ST_FLATE', comprimido)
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
                self.si('FT_OK', okp)
                self.si('FT_SIN', plano)
                def sin_ok():
                    self.poner('FORM_LEN', 0)
                self.si('FT_ERR', sin_ok)
            self.si_cero('ST_FLATE', generico)
            if max_len is not None:
                def trunc_ok():
                    self.poner('ST_OK', 0)
                    self.poner('FORM_LEN', 0)
                b.if_(c['ST_TRUNC'], trunc_ok)
        self.si('ST_FOUND', hay_stream)
        # ST_OK es la salida de exito que leen ejecutar_do (lector.py) y
        # anot_ap_bf; no debe limpiarse aqui.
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
        self.scan_key(start_nombre, b'/Group', parada, 'PG_POS',
                      'PG_FOUND')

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
            # AUX_CUR se queda en PDF_MAX: las copias de objetos comprimidos
            # van a PDF_BASE[PDF_MAX..PDF_MAX+AUX_MAX).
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
                        self.copiar('XOFF', 'LIM1')
                        self.restar('LIM1', 'PREVX')
                        self.es_cero('LIM1', 'LIM2')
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
        def recupera():
            self.poner('ROOT', 0)
            self.poner('ROOTS', 0)
            self.recuperar_xref()
        self.si_cero('VALIDO', recupera)
        self.si('VALIDO', self._pagina_con_cache)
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
                    def miss_pagina():
                        self.emitir_grupo_pagina()
                        self.emitir_resolver_recursos_pagina()
                        self._si_cero_addr(c['CONSULTA'],
                                           self._pagina_cache_guardar)
                    self._si_cero_addr(c['PC_FOUND'], miss_pagina)
                self.si_cero('CIFRADO', contenido)
            # Parser runtime BF de /Annots y /AcroForm (anot_runtime.py).
            self.an.emitir_anotaciones()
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
