"""Genera lector.bf: un lector de PDF mínimo escrito en Brainfuck.

Versión 0.14 consolidada (texto con framebuffer + imágenes, formularios,
sombreados, dígitos, color/transparencia/clips + parser v0.12 con xref
streams/ObjStm/BFPAG y FlateDecode streaming con flate.py/indice.py):
  - Modelo de color/transparencia/clips de int_color integrado sin perder
    imágenes, Form XObjects, sombreados, dígitos ni texto: `construir(b,
    config)` admite `color_spaces`, `extgstates` y `lienzo`; pila GS2 de 32
    niveles; operadores cs/CS/sc/scn/SC/SCN/gs y W/W*; lexer con hash de
    nombres; ranuras con clip/alfa/blend/SMask (SLOT_STRIDE=48, offsets
    40..46). Ver COLOR_TRANSPARENCIA.md.
  - Reconoce recursos `/XObject /Subtype /Image`, `/Nombre Do` e imágenes en
    línea.  imagen_do.py lee el diccionario en tiempo de ejecución (con
    referencias, /SMask y /Mask) e imagen_bf.py decodifica cadenas de Flate,
    LZW, RunLength, ASCII85, ASCIIHex y DCT sin guardar la imagen entera: la
    reduce al vuelo a lo que se ve y la compone con la matriz inversa, con
    cualquier giro o sesgo.  CCITT y los JPEG progresivos pequeños pasan por
    ccitt.py y dct_runtime.py; JBIG2 y JPX, los de jbig2_rt.py y jpx_rt.py.
  - Texto v0.14: los glifos se dibujan al vuelo en un framebuffer de texto de
    la arena (1 celda por píxel con índice de paleta + 1; 0 = sin texto)
    mediante el blit 8x8 escalado de texto.PintorGlifoBF, sin límite de glifos
    por página ni ranuras recorridas por píxel. Al volcar la página,
    emitir_color lee una celda del framebuffer por píxel (acceso dinámico
    O(1) de la arena) y saca el RGB de una paleta de 64 colores; si no hay
    texto pinta las formas.
  - Estado de texto completo: Tm y Tlm 2x3 en coma fija (a,b,c,d,e,f), Tf
    (tamaño + nombre de recurso: resuelve la fuente PDF real en runtime), Td/TD,
    Tm, T*, TL, Tc, Tw, Tz, Ts, Tr, Tj, TJ (kerning numérico), ' y " ; q/Q guardan y restauran
    CTM, colores, grosor y todo el estado de texto; cm dentro de BT afecta al
    texto. Cadenas literales (escapes, octales, paréntesis anidados) y
    hexadecimales; las cadenas fuera de arrays TJ se almacenan en un buffer de
    arena (512 bytes) y se muestran al llegar Tj/'/"/TJ; dentro de un array TJ
    se muestran al vuelo y los números aplican kerning. Colores rg/g/k/sc.
  - Matrices de texto con CTM completa: la transformación local->pantalla se
    recalcula por glifo; con ejes alineados el blit es exacto y con giros o
    cizalla se usa la caja envolvente del paralelogramo (el modelo Python de
    texto.py hace el blit afín completo). Métricas AFM de Helvetica para el
    avance (tabla 32..126, Q8.8); anchos PDF/embebidos quedan como interfaz en
    texto.Fuente.
  - Conserva las limitaciones de la base 0.11 en lo que no cubren las
    integraciones posteriores.

Base 0.11:
  - Lee la cabecera "LADO PAGINA\\n" que le manda el host: LADO es el lado
    mayor en píxeles y PAGINA la página pedida (1-indexada). Con PAGINA = 0
    entra en modo consulta: lee el PDF, su xref y el /Count del nodo raíz
    /Pages y escribe "BFPAG NÚMERO\\n" por stdout, sin dibujar ni escribir
    PPM (lo usa el host para medir la apertura y contar las páginas). Con
    pdfparse.py localiza la página por xref clásica, /Root, /Pages y /Kids,
    hereda /MediaBox y concatena /Contents (referencia o array), con
    FlateDecode.
  - En modo secuencial, sin xref aprovechable, busca `/MediaBox [x0 y0 x1 y1]`
    antes del contenido. Si no aparece, usa 612x792 (carta).
  - Calcula los píxeles de salida con el lado mayor igual a LADO y la misma
    proporción que la página.
  - Matriz de transformación actual (CTM) en coma fija 8.8 con signo y
    magnitud: `a b c d e f cm` la concatena por la izquierda. `q` y `Q`
    guardan y restauran CTM, colores y grosor en una pila de 512 niveles.
  - Toda la geometría pasa por la CTM antes de rasterizarse. El rectángulo
    `re` conserva el atajo de caja envolvente de la versión 0.9; los caminos
    generales transforman sus vértices con la CTM y los redondean a píxel.
  - Tokeniza números (enteros con signo y decimales) y los operadores:
        r g b rg   -> color actual; 0..1 en PDF (parte entera 0 o 1 y hasta
                      dos cifras decimales), convertido a 0..255
        x y w h re -> rectángulo pendiente, transformado por la CTM
        x y m      -> inicio de subcamino; x y l -> lineto
        x h / y v  -> lineto horizontal / vertical (si no hay operando, h
                      y v cierran el subcamino actual)
        f          -> relleno distinto de cero; f* -> par-impar
        S          -> trazo; B y b -> relleno y trazo; n -> descarta el camino
    Se detiene al ver "endstream".
  - Recorta cada rectángulo a la página, lo escala al tamaño de salida y
    cambia el eje Y de PDF (abajo arriba) al de pantalla. Normaliza anchos
    y altos negativos y recorta orígenes negativos a la página.
  - Gris (`g`/`G`) y CMYK (`k`/`K`), de relleno y de trazo.
  - Pinta hasta K = 16 formas en orden; la última que cubre un píxel gana.
  - Los caminos generales se rasterizan en coma fija por filas, con cruces
    incrementales de aristas, muestreo en el centro del píxel y Y de
    pantalla hacia abajo. Los caminos pequeños usan un lote de MAXSEG = 16
    segmentos y MAXP = 3 formas de camino diferidas por página; al superarlos
    el camino pasa a modo streaming sobre el acumulador denso de cobertura.py
    en la cola de la arena (regla distinto de cero o par-impar). El trazo
    S/B/b de caminos pequeños usa como mucho los 4 primeros segmentos; el de
    un camino grande no se acumula. Los vértices se recortan a la página al
    transformarse. Las curvas Bezier se aplanan al constructor de caminos
    (ver «Curvas y clip por camino» al final de esta cabecera).

La base 0.11 no tenía xref streams ni objetos comprimidos, otros filtros
distintos de Flate, transparencias, texto, imágenes, curvas ni sombreados;
varias de esas piezas se fueron integrando después (ver las secciones
siguientes y readme.md). La página pedida se localiza con xref clásica
y /Root -> /Pages -> /Kids; si no hay xref aprovechable se usa el recorrido
secuencial antiguo (MediaBox y primer stream).

Límites de la cinta (16 M de celdas = 128 MiB): PDF de hasta PDF_MAX =
3 730 000 bytes (~3,56 MiB; incluye 1 000 000 celdas para la máscara de clip
anterior para el acumulador de caminos de 1000x1000), contenido sin comprimir o descomprimido de
hasta 102 400 bytes (100 KiB), imágenes 131 072 celdas, Forms 8 × 102 400 y
texto v0.14 con SBUF 512, FB 1 000 000 y PAL 192 celdas lógicas. Los streams
FlateDecode se descomprimen con `flate.py` e `indice.py` (streaming y acceso
indexado O(1)): el flujo comprimido se lee secuencialmente del PDF en su
posición y cada byte de salida se escribe directamente en la matriz de
contenido de la región lineal, sin buffers intermedios. El contenido y las
tablas de `flate.py` viven en la región lineal (LINEAL_LOG = 12 000, con
CONT_A = 262 000, CONT_BASE = 364 655 y FLATE_OFF = 365 679; ver
pdfparse.py), por debajo de las direcciones lógicas de la arena
(ARENA_LOG = 20 000 000, física ARENA_FIS + 2 * (lógica - ARENA_LOG)).

Las celdas estáticas usan un layout compacto calculado por `bfasm.resolver_layout`
a partir de una pasada previa `BF(solo=True)`; con todas las integraciones
(color, texto, imágenes, formularios, sombreados, dígitos) caben por debajo de
ARENA_FIS = 915000. Las celdas del analizador, el estado de inflate y los
buffers indexados viven en una arena física con paso 2 (celdas pares para
datos, impares libres como pasillo) separada del layout compacto:
`física = ARENA_FIS + 2 * (lógica - ARENA_LOG) = 915000 + 2 * (lógica - 20 000 000)`
(el estado del analizador cabe en 639 de las 768 celdas de STATE_BASE..
INFLATE_WORK; INFLATE_WORK = 20 000 768; TXA_* en 20 002 048..20 002 067; y la
región lineal de contenido/flate/formularios ocupa 12 000..~506 679).
Reparto estático: temporales de tmp() en el hueco 1048..1799 (antes de
GSTATE_BASE=1800), color 6300..7243, ranuras de forma 7300..8195 (stride 56,
con SPAL=48), estado de caminos grandes en 9200..9288, I_* en 8300..<8433, cabecera LENPDF/HCAMPO/HA/HB/HB2
en 8500..8504, texto estático TXS=4300..4355, P_WORK=4400..4462, TQG
4470..4949 (32×15); formularios 2600..2799; D_SAVE en 5500..5513 y tiras
temporales decimales en 5520..6299, 720..759 y 2568..2599. La arena coloca
PDF_BASE = 20 500 000 (PDF_MAX 3 730 000 + AUX 131 072), arrays de cabecera ObjStm (4096+4096), IMG (131 072), Forms
(8 × 102 400), el bloque de texto v0.14 (TEXT_ARENA_BASE) y el streaming de
imágenes grandes (STREAM_BASE..STREAM_LAST_LOG, física hasta ~22,8 M). Tras
FB_LAST_LOG se aloja el acumulador de caminos (1000·1001 celdas), minx y
maxx. La cinta de bf2c.py/interprete.c es de 32 M de celdas (256 MiB,
TAPE = 1<<25).
La entrada se lee con `--mas-uno` de `bf2c.py` (byte + 1 y EOF = 0) para
distinguir el byte NUL del final; `bf2c.py` lee con `fread` de 64 KiB.
Salvedad del intérprete normal (`lector_bf`): las secuencias canónicas de
`indice.py` son BF puro válido y se ejecutan correctamente, pero caminan el
corredor O(índice) por acceso (y `flate.py`/el contenido indexado tienen
índices de ~10^5); con FlateDecode el intérprete genérico es impracticable
(aunque sigue siendo correcto en teoría). La versión rápida (`bf2c.py`) las
baja a accesos C O(1).

Geometría decimal por dígitos (integración de digitos.py):
  - Las coordenadas del parser se acumulan directamente en tiras decimales de
    12 dígitos y 4 fraccionarios (digitos.py): D_OP[0..5] son los últimos seis
    operandos, D_PARSE el número en curso y D_CTM[0..5] la CTM (A..F).
  - `re`, `m/l/h/v`, `cm`, la transformación de puntos y rectángulos, la
    comparación/min/max de la caja, el recorte y redondeo a píxel
    (digitos.a_pixel con muestreo central) y el grosor de trazo usan
    multiplicación/suma/resta/comparación decimal por dígitos (C*D acotado,
    sin bucles proporcionales al valor). La CTM se guarda y restaura en q/Q
    serializando signo/magnitud (D_SAVE) y las tiras viven en 400..719;
    las tiras temporales en los huecos 5520..6299, 720..759 y 2568..2599;
    D_SAVE vive en 5500..5513 y 2600..2799 queda para formularios.
  - El texto v0.14 consume la CTM clásica 8.8, que se sincroniza desde la CTM
    decimal en cada `cm` y al restaurar `Q` (`d_sincronizar_ctm_legado`); los
    colores y el parser clásico no cambian. La restauración de Q
    (de_magnitud convierte celdas a dígitos), map_axis, calcular_tamano y las
    divisiones viejas de colores quedan como pendientes de aritmética O(valor)
    acotada.

Curvas y clip por camino:
  - `c`, `v` e `y` se despachan como CMD 11, 12 y 13 (v con 4 operandos es
    curva; con menos se conserva la extensión heredada v vertical/cierre).
    `CRV_NARGS` cuenta los operandos de la línea en `push_num`. Los cuatro
    puntos de control (P0 = punto actual, P1/P2/P3 de D_OP[5..0]) se
    transforman con `dtransform` a pantalla decimal, se recortan a página y
    se redondean a píxel con `digitos.a_pixel`; después `curvas_bf.aplanar`
    (celdas enteras, De Casteljau por mitades) emite 1, 2, 4 u 8 vértices
    según la desviación del punto medio (`3*(|P1+P2-P0-P3|)` contra 96, 384
    y 1536). Cada vértice se añade como segmento igual que `l` (con cupo
    MAXSEG=16; lo que no cabe se pierde y el punto actual pasa a P3). El
    aplanado no usa la multiplicación decimal; el coste por curva es O(píxel).
  - Clip general por camino: cada `W`/`W*` con un camino general (con
    segmentos, de cualquier número de aristas) acumula todas sus aristas en el
    acumulador denso `Lcam` (reutilizando `cam_*`; los caminos pequeños se
    cargan desde SEG_* y los grandes ya están acumulados) y lo barre con
    `cobertura.clip_ruta_a_mascara_rt` a una máscara de cobertura W*H celdas
    en la arena de paso 2 (`CLIP_MASK_LOG`, tras el acumulador de caminos).
    Cada clip interseca la máscara con `min(anterior, nueva)` y limpia solo
    su caja anterior; no hay tope de versiones (CP_MAX) ni de aristas
    (MAXE/MAXSEG): los `W n` encadenados se procesan en streaming. El estado
    de clip se reinicia al principio y al final de cada página. `re W` sigue
    usando el scissor rectangular `CLIP_X0..Y1`.
    Antes de cambiar la máscara se vuelcan las ranuras diferidas pendientes
    con el clip anterior (`volcar_slots_canvas`, ahora con el índice de píxel
    correcto y la máscara aplicada); al pintar, `barrer_a_canvas_rt` (caminos
    densos) y `pixel_en_clip_slot`/`volcar_slots_canvas` (ranuras) exigen la
    cobertura de la máscara. `q/Q` guarda/restaura el scissor y desactiva la
    máscara si el estado guardado no tenía clip de camino; si un `q` con clip
    de camino activo cambia la máscara dentro, Q no restaura su contenido
    (limitación conocida: no hay pila de copias de la máscara). La caché de
    Forms se invalida con clip de camino activo y el clip no se traslada al
    lienzo Python (`color_pdf.LienzoColorAlfa`), que sigue con su clip
    rectangular; las imágenes/transparencias diferidas que se vuelquen al
    cambiar de clip usan la limitación previa de `volcar_slots_canvas` (solo
    opacas). Para cadenas largas de clips circulares que solo encogen el
    encadenado es genérico y sin truncar; el coste sigue siendo el del
    barrido completo de cada figura en el motor BF.
"""

from bfasm import BF
import inflate
import imagenes
import filtros
import ccitt
import dct_runtime
import flate
import indice
import formularios as fo
import indice as idx_mod
import math as _math
from contextlib import contextmanager
import re as _re
import zlib as _zlib
import sombreado as _sombreado
import tipo4_runtime as _tipo4
import sombreado_runtime as _som_rt
import formularios as _formularios
import color_alfa as _color_alfa
from types import SimpleNamespace
import mosaico as _mosaico
import pintor as _pintor
import cobertura as _cobertura
import color_pdf as cp
import trans_bf
import transparencia_bf as _tr_bf
import smask_runtime as _sm_rt
import smask_parser as _smp
import malla_runtime_bf as _malla_rt
import malla_bf as _malla_bf
import digitos
import geometria as _geometria
import funcion_lee as _funcion_lee
import puro as _puro
import llamadas as _llamadas
import salto as _salto
import curvas_bf
import patron_bf as _patron_bf
import tarjetas
import tintas as _tintas
import ocg as _ocg
import cache_persistente as _cp_cache
import cmaps as _cmaps
import fotos as _fotos
import dibujos as _dibujos
import texto_runtime as _texto_rt
import anotaciones as _anotaciones
import fuentes_runtime as _fuentes_rt
import texto_runtime
import bodega as _bodega
import memo as _memo
import interprete as _interprete
import cifra_rt as _cifra_rt
import destexto as _destexto
import imagen_bf as _imagen_bf
import imagen_do as _imgdo
import enlinea_bf as _enlinea
import camino_bf as _camino_bf
import hojas as _hojas
import infla as _infla
import jbig2_rt as _jbig2_rt
import jpx_rt as _jpx_rt
import fuentes_contornos_runtime as _fucont
import fuentes_bf as _fbf_mod
import pdfparse as _pp
from pdfparse import (Parser as PdfParser, PDF_BASE, ARENA_LOG,
                      TAPE_CELDAS, ARENA_FIS, FORM_CONTENT_BASE, FORM_CONTENT_MAX,
                      FORM_AP_MAX, FORM_FIS, FORM_ORIGEN, FORM_TOTAL,
                      SMASK_BUF_BASE, SMASK_BUF_MAX,
                      FORM_MAX_DEPTH, LINEAL_LOG, IMG_BASE, IMG_MAX,
                      STREAM_BASE, STREAM_SCALARS,
                      DCT_COEF_LOG, DCT_COEF_CELDAS,
                      INFLATE_WORK, SBUF_LOG, SBUF_MAX,
                      FB_LOG, FB_MAX_PX, LADO_MAX, PAL_LOG, PAL_MAX, PAL_R_LOG,
                      PAL_G_LOG, PAL_B_LOG, FB_LAST_LOG,
                      PAGE_CACHE_BASE, PAGE_CACHE_SLOTS, PAGE_CACHE_STRIDE,
                      UNIDAD_CAJA,
                      CACHE_PERSIST_BASE, CACHE_PERSIST_FIN,
                      CACHE_PERSIST_END, PDF_VENTANA,
                      FILT_SRC, FILT_DST, FILT_WORK, FILT_LA, FILT_LB,
                      CAP_FILTRO, FLATE_OFF)
import texto
from fuentes import GLIFOS
import formularios as fo
import indice as idx_mod

import math as _math
from contextlib import contextmanager
import re as _re
import zlib as _zlib
import sombreado as _sombreado
import tipo4_runtime as _tipo4
import formularios as _formularios
import color_alfa as _color_alfa
import digitos

SCRATCH = 0
SCRATCH2 = 1
T = 2
C = 3
READING = 4
LEYENDO = 5
EN_CONTENIDO = 6
PREV = 7
IN_NUM = 8
NUM = 9
N0, N1, N2, N3 = 10, 11, 12, 13
CR, CG, CB = 14, 15, 16
RX, RY, RW, RH = 17, 18, 19, 20
CIEN = 21
DIEZ = 22
D = 23
ISDIG = 24
NOTDIG = 25
NFORMAS = 26
NT = 27
PROC = 28
NEG = 29
FRAC = 59

F1, F2, F3 = 30, 31, 32
TB1, TB2, TB3, TB4, TB5 = 33, 34, 35, 36, 37
Q1, Q2, Q3, Q4, Q5, Q6, Q7 = 40, 41, 42, 43, 44, 45, 46
E1, E2, E3, E4 = 47, 48, 49, 50
AN1 = 51
F = 52
LC1, LC2, LC3, LC4 = 53, 54, 55, 56
RNEG = 38
MUL = 57
MULC = 58

CL_AV = 60
CL_X1 = 61
CL_Y1 = 62
CL_SY0 = 63
CL_SY1 = 64
CL_A, CL_B, CL_C, CL_D = 65, 66, 67, 68
PLT0, PLT1, PLT2, PLT3, PLT4 = 69, 70, 71, 72, 73

END = 74
DF_T1, DF_T2, DF_S = 75, 76, 77

FVAL = 78
FCNT = 79
FN0, FN1, FN2, FN3 = 80, 81, 82, 83
SN0, SN1, SN2, SN3 = 84, 85, 86, 87
G1, G2, G3, G4, G5, G6, G7, G8 = 88, 89, 90, 91, 92, 93, 94, 95

C20 = 99
DIV_R, DIV_LOOP, DIV_LESS, DIV_GE = 100, 101, 102, 103
DIV_T0, DIV_T1, DIV_T2, DIV_TMP = 104, 105, 106, 107
CV_LT0, CV_LT1, CV_LT2, CV_LT3 = 108, 109, 110, 111
CV_Q2, CV_Q20 = 112, 113
CV_F1, CV_F2, CV_F3, CV_F4 = 114, 115, 116, 117
CV_IT, CV_SIGN = 118, 119

C26, C2, C5 = 96, 97, 98
Y = 120
I = 122
ROWCNT = 124
BITS = 128
R_BITS_TMP = 145
R_BITS_SCR = 149
WR, WG, WB = 146, 147, 148
RLT0, RLT1, RLT2, RLT3, RLT4, RLT5 = 150, 151, 152, 153, 154, 155

HVAL, HWHICH, HD = 160, 161, 162
LADO, PAGINA = 163, 164
HF1, HF2, HF3, HF4, HF5 = 165, 166, 167, 168, 169
# Dos cabeceras:
#   "0 LADO 0 TAMANO_PDF\n"   el PDF se va pidiendo: ver host.c
#   "LADO PAGINA LEN\n"       el PDF viene detrás y sale la imagen, sin host  La cola vive en la región
# lineal libre (112 000..112 064), entre el layout de formularios/OCG y la
# matriz de contenido.
ACTIVO = 156
PRIMERA_SES = 157
NPAG_SES = 158
HTOK = 159
QIDX = 186
REM_SES = 187
MODO_SES = 188
SESION_Q_BASE = LINEAL_LOG + 100_000
MAX_SES = 64
assert SESION_Q_BASE + MAX_SES < 140_000, 'la cola de sesión invade OCG/contenido'

# Región de trabajo (paso 2) del JPEG pequeño (dct_runtime.py): direcciones
# lógicas libres entre las tablas de flate (~506 000) y la arena.
DCT_WORK_LOG = 600_000
DCT_WORK_CELDAS = 23_040
assert DCT_WORK_CELDAS >= dct_runtime.tamano_trabajo_runtime(work=0)
# Hueco estatico libre 8830..8839 (por encima de _EXTRA_PARSER 8746..8825
# y por debajo del trabajo de widgets 9000); antes 5200..5209 chocaban con
# los temporales PTMP (4085..5283) y se pisaban al parsear.
MODO_RANGO = 8830
PDF_TAM = 8831
CMD_CH = 8832
CMD_VAL = 8833
CMD_FLAG = 8834
CMD_DIG = 8835
CMD_T = 8836
CMD_LOOP = 8837
CMD_NL = 8838
CMD_FLAG2 = 8839
# Franja de filas pedida, FJ_K de FJ_T (0 = la página entera)
FJ_K, FJ_T, FJ_A, FJ_HAY, FJ_SP = range(8950, 8955)
# Si FJ_T es 0 y FJ_K no, se pide una baldosa: ver `baldosa`.  Píxeles y puntos
# de la página entera (BAW = 0: no hay baldosas)
BALDOSA = 1024
BAW, BAH, BAPW, BAPH = range(8955, 8959)
# Al repetir la página en fino (fino.py): cuál es y la baldosa que toca
FN_PAG, FN_K = 8940, 8941
FINO_LEE = 1 << 27      # con más contenido que esto no se repite

MEDSTATE = 170
IN_MEDIA = 171
MEDIA_FOUND = 172
MX0, MY0, MX1, MY1 = 173, 174, 175, 176
MF1, MF2, MF3, MF4, MF5 = 177, 178, 179, 180, 181
PW, PH = 182, 183
Wpx, Hpx = 184, 185

PROD, REM, QUO, HALF = 190, 191, 192, 193
FLAG, LESS, GE = 194, 195, 196
MT0, MT1, MT2, MT3 = 197, 198, 199, 200
GX0, GX1, GY0, GY1 = 201, 202, 203, 204
LW = 230
TR, TG, TB = 231, 232, 233
XCOL = 234
SV_RX, SV_RY, SV_RW, SV_RH = 235, 236, 237, 238
CC, MM, YY, KK = 240, 241, 242, 243
T1, T2 = 244, 245

OUTTMP, OUTSTART, OUTDIG, OUTBUF = 210, 211, 212, 213
OUTFLAG, OUTLESS, OUTGE = 214, 215, 216
OLT0, OLT1, OLT2, OLT3 = 217, 218, 219, 220
CONSULTA, RENDERIZAR = 221, 222

C48, C58, C1M = 256, 257, 258
# Geometría decimal por dígitos (digitos.py): escala 10^-4 con 12 dígitos.
# Rango ±99 999 999,9999. La zona 400..719 (antes ED_*) alberga el estado
# persistente y la zona de trabajo de 72 celdas; 5520..6299, 720..759 y
# 2568..2599 son tiras temporales contiguas por tira (13 celdas); D_SAVE vive
# en 5500..5513 y 2600..2799 queda para formularios (sin colisión con F_*).
D_D = 12
D_F = 4
D_SPAN = D_D + 1
D_CTM_BASE = 400
D_CTM = [D_CTM_BASE + i * D_SPAN for i in range(6)]
D_OP_BASE = D_CTM_BASE + 6 * D_SPAN
D_OP = [D_OP_BASE + i * D_SPAN for i in range(6)]
D_WIDTH = D_OP_BASE + 6 * D_SPAN
D_PARSE = D_WIDTH + D_SPAN
D_SCALEX = D_PARSE + D_SPAN
D_SCALEY = D_SCALEX + D_SPAN
D_WPX = D_SCALEY + D_SPAN
D_HPX = D_WPX + D_SPAN
D_WORK = D_HPX + D_SPAN          # 72 celdas: 400..705
D_AUX_BASE = D_WORK + 72         # 706..719: banderas y temporales de una celda
# Reubicado en 5500..5513 (antes 2600, donde chocaba con F_DEPTH/F_* de
# formularios); las tiras temporales decimales viven en 5520..6299.
D_SAVE_BASE = 5500               # 14 celdas: signo/magnitud serializados de q/Q

C50 = 259
P1M, P100K, P10K, P1K, P100, P10, P1 = 260, 261, 262, 263, 264, 265, 266
C255 = 267
C256, C127 = 268, 269
N4, N5, FN4, FN5, SN4, SN5 = 270, 271, 272, 273, 274, 275
C100 = 276
SCALEX, SCALEY = 277, 278
XMAXF, YMAXF = 279, 280
PX0, PY0, PX1, PY1 = 281, 282, 283, 284
GSDEPTH = 285
CTM_A_S, CTM_A_M = 286, 287
CTM_B_S, CTM_B_M = 288, 289
CTM_C_S, CTM_C_M = 290, 291
CTM_D_S, CTM_D_M = 292, 293
CTM_E_S, CTM_E_M = 294, 295
CTM_F_S, CTM_F_M = 296, 297
C32 = 298
C16 = 299
MAX_NUM = 9_999_999

CURX_S, CURX_M, CURY_S, CURY_M = 300, 301, 302, 303
SUBX_S, SUBX_M, SUBY_S, SUBY_M = 304, 305, 306, 307
PATH_OPEN, PATH_HAS, RECT_PENDING, NSEG, NEDGES = 308, 309, 310, 311, 312
RCX_S = [320 + i for i in range(4)]
RCX_M = [324 + i for i in range(4)]
RCY_S = [328 + i for i in range(4)]
RCY_M = [332 + i for i in range(4)]
C_QBIAS, C_WBIAS, C128, C4, C3, C7 = 350, 351, 352, 353, 354, 355
YFLIP_M, MAXT = 356, 357
CI = [358 + i for i in range(33)]
C2047 = 392
ED_D = 720
QBIAS = 2048
WBIAS = 64
MAXSEG = 16
MAXE = 16
MAXP = 3
ED_START = 400
ED_REMAIN = 432
ED_Q = 464
ED_R = 496
ED_DQP = 528
ED_DQN = 560
ED_DR = 592
ED_CNT = 624
ED_SLOT = 656
ED_DIR = 688

SEG_X0S = 760
SEG_X0M = 792
SEG_Y0S = 824
SEG_Y0M = 856
SEG_X1S = 888
SEG_X1M = 920
SEG_Y1S = 952
SEG_Y1M = 984
SEG_IMP = 1016

# --- Curvas Bezier (aplanado en el constructor de caminos) ---------------
# Celdas estaticas en el hueco libre 9000..11999 (por encima de lo usado por
# el lector base, 8917, y por debajo de LINEAL_LOG=12000).
CRV_BASE = 9000
CRV_NARGS = CRV_BASE + 0        # operandos de la linea de contenido actual
CRV_GT1, CRV_GT2, CRV_GT3 = CRV_BASE + 1, CRV_BASE + 2, CRV_BASE + 3
CRV_MN, CRV_MY = CRV_BASE + 4, CRV_BASE + 5
CRV_NULO, CRV_COPIA = CRV_BASE + 6, CRV_BASE + 7
CRV_CABE = CRV_BASE + 8         # bandera de cupo en el callback de segmento
CRV_K96, CRV_K384, CRV_K1536 = CRV_BASE + 9, CRV_BASE + 10, CRV_BASE + 11
CWAIT = CRV_BASE + 12
assert CWAIT < CRV_BASE + 16
# Celdas estaticas para temporales virtuales de curvas/transparencia/color.
# Reservadas en el hueco libre 9900..10199 (antes de GSX_BASE=10200) para
# que el layout las trate como datos unicos y no como scratch compartido.
_TGR_VARS_BASE = 9_900
_CRV_VT_BASE = 9_990
_CRV_VT_MAX = 105
assert _CRV_VT_BASE + _CRV_VT_MAX <= 10_100
# --- Clip general por mascara (W*H coberturas en la arena, paso 2) --------
# Las celdas de trabajo de la mascara (lectura/escritura dinamica y estado
# por pixel) viven en el hueco libre 9016..9020, entre CRV y CP.
CLIP_BASE = CRV_BASE + 16
CLIP_PIX_OK = CLIP_BASE + 0     # 1 si el pixel actual pasa la mascara
CLIP_MASKVAL = CLIP_BASE + 1    # cobertura leida de la mascara
CLIP_TMP1 = CLIP_BASE + 2
CLIP_TMP2 = CLIP_BASE + 3
CLIP_GS2F = CLIP_BASE + 4       # bandera de restauracion en Q
CLIP_GENCNT = CLIP_BASE + 5     # generacion de la mascara (cambios de clip)
CLIP_CMPA = CLIP_BASE + 6
CLIP_CMPB = CLIP_BASE + 7
CLIP_CMPF = CLIP_BASE + 8
assert CLIP_BASE + 12 <= 9100
# --- Clip real por camino (interseccion de versiones por cobertura) -------
# Cada W/W* con un camino no rectangular guarda una version con sus aristas
# (hasta MAXE) y su regla; las ranuras creadas a continuacion exigen todas
# las versiones hasta CP_NIVEL. Tope CP_MAX para no explotar la cinta.
CP_BASE = 9100
CP_MAX = 3
CP_NIVEL = CP_BASE + 0          # versiones de clip-path activas (0..CP_MAX)
CP_ACTIVO = CP_BASE + 1         # 1 si hay alguna version (salta el bucle CP)
CP_F1, CP_F2 = CP_BASE + 2, CP_BASE + 3   # banderas de paso
CLIP_NIVEL_BASE = CP_BASE + 4   # nivel que protege el último q
CP_GUARDADO = CP_BASE + 4       # 1 si este W/W* guardo version de path
CP_RULE = [CP_BASE + 8 + v for v in range(CP_MAX)]
CP_PAR = [CP_BASE + 12 + v for v in range(CP_MAX)]
CP_WIND = [CP_BASE + 16 + v for v in range(CP_MAX)]
CP_COV = [CP_BASE + 20 + v for v in range(CP_MAX)]
CP_PROW = [CP_BASE + 24 + v for v in range(CP_MAX)]
CP_PATH_BASE = CP_BASE + 32
# CP_PATH_BASE + CP_MAX*MAXE*EF_N = 9100 + 32 + 480 = 9612 < 12000

GSTATE_BASE = 1800
GSTATE_STRIDE = 24
GSTATE_MAX = 32
FIX = 256

K = 16
# Ranuras de forma: se amplía SLOT_STRIDE de 40 a 48 para que los metadatos
# de imagen (offsets 22..38) y el clip/alfa/blend/SMask del modelo de color
# (offsets 40..46) convivan sin pisarse. SLOT_BASE se traslada al hueco
# estático libre 7300..8067 (por debajo de ARENA_LOG=9596), para no invadir
# GSTATE_BASE ni las celdas de color/dígitos/formularios.
SLOT_BASE = 7300
SLOT_STRIDE = 56
SX0, SW, SY0, SY1, SR, SG, SB = 0, 1, 2, 3, 4, 5, 6
WLEFT, WREM, WAY, ST0, ST1, ST2, SF1, SF2, SF3 = 7, 8, 9, 10, 11, 12, 13, 14, 15
SLWX, SLWY, SKIND = 16, 17, 18
P_COVER, P_WIND = 19, 20
SPREF = 21
S_ES_IMG = 49  # 1 si la ranura es imagen (SKIND=3), 0 en el resto
# Clip/alfa/blend/SMask de la ranura.
SK_CLIPX0, SK_CLIPY0, SK_CLIPX1, SK_CLIPY1 = 40, 41, 42, 43
SK_ALFA, SK_BLEND, SK_SMASK, SK_SMASK_VAL = 44, 45, 46, 47
# Nivel de clip por camino de la ranura (0 = solo rectangulo; v = exige
# las v primeras versiones de clip-path, ver CP_* mas abajo).
SK_CLIP_NIVEL = 39
SPAL = 48  # valor 65..128 de paleta para volcar la ranura al lienzo
SK_GRUPO = 50      # nodo de grupo de transparencia activo (0 = pagina)
SK_GRUPO_PROF = 51 # profundidad de ese nodo (0 = pagina)

def slot(k, off):
    return SLOT_BASE + k * SLOT_STRIDE + off

# ---------------------------------------------------------------------------
# Texto v0.14: framebuffer de texto en la arena (1 celda por píxel con el
# índice de paleta + 1; 0 = sin texto), paleta de 64 colores y estado de
# texto con matriz completa. Se eliminan las 24 ranuras de glifo por píxel.
# ---------------------------------------------------------------------------
TXT_BASE = 5080
TX_IN_TEXT = TXT_BASE + 0
TX_IN_ARRAY = TXT_BASE + 1
TX_STR_MODE = TXT_BASE + 2
TX_STR_DEPTH = TXT_BASE + 3
TX_STR_ESC = TXT_BASE + 4
TX_OCT_CNT = TXT_BASE + 5
TX_OCT_VAL = TXT_BASE + 6
TX_HEX_HI = TXT_BASE + 7
TX_HEX_VAL = TXT_BASE + 8
TX_EMITIR = TXT_BASE + 9
TX_STR_BYTE = TXT_BASE + 10
TX_BWAIT = TXT_BASE + 67
# Constantes auxiliares que usan los parsers de cadenas existentes.
TX_CT8 = TXT_BASE + 55
TX_CT24 = TXT_BASE + 56
TX_CT127 = TXT_BASE + 57
TX_CT33 = TXT_BASE + 58
TX_CT32 = TXT_BASE + 59
TX_ZERO_S = TXT_BASE + 60
TX_ZERO_M = TXT_BASE + 61
TX_C56 = TXT_BASE + 62
TX_C65 = TXT_BASE + 63
TX_C71 = TXT_BASE + 64
TX_C97 = TXT_BASE + 65
TX_C103 = TXT_BASE + 66

# Estado de texto nuevo (celdas estáticas, se compactan en el layout).
# Celdas estáticas libres (antiguo GL_BASE 4300..5067, ya no se usan las 24
# ranuras de glifo v0.13). Quedan lejos de color (6300..7243), formas
# (2600..2799), ranuras (7300..8067), I_* (8300..<8433) y tiras de dígitos
# (5520..6299, 720..759, 2568..2599).
TXS = 4300
TMA_S, TMA_M = TXS + 0, TXS + 1
TMB_S, TMB_M = TXS + 2, TXS + 3
TMC_S, TMC_M = TXS + 4, TXS + 5
TMD_S, TMD_M = TXS + 6, TXS + 7
TME_S, TME_M = TXS + 8, TXS + 9
TMF_S, TMF_M = TXS + 10, TXS + 11
# cuerpo, Tz, Tc, Tw, TL y Ts, en 1/10^8 como toda la geometría
TX_FS_S, TX_FS_M = TXS + 24, TXS + 25
TX_TH_S, TX_TH_M = TXS + 26, TXS + 27
TX_TC_S, TX_TC_M = TXS + 28, TXS + 29
TX_TW_S, TX_TW_M = TXS + 30, TXS + 31
TX_TL_S, TX_TL_M = TXS + 32, TXS + 33
TX_TS_S, TX_TS_M = TXS + 34, TXS + 35
TX_TR = TXS + 36
TX_TFONT = TXS + 37
TX_CIND = TXS + 38
TX_NCOL = TXS + 39
TX_W0_S, TX_W0_M = TXS + 40, TXS + 41
TX_SLEN = TXS + 42
TX_TMPA = TXS + 43
TX_TMPB = TXS + 44
TX_TMPC = TXS + 45
TX_TMPD = TXS + 46
TX_CPAL = TXS + 47
TX_Z0 = TXS + 48
TX_Z1 = TXS + 49
TX_CBUF = TXS + 50

# ---------------------------------------------------------------------------
# Estado runtime de texto avanzado y glifos Type3 (hueco estatico libre
# 5300..5375, entre PTMP_END y D_SAVE=5500).
# ---------------------------------------------------------------------------
T3CFG_BASE = 5300
TX_SHOW_IDX = T3CFG_BASE + 0
TX_SHOW_PEND = T3CFG_BASE + 1
TX_SHOW_PAUSA = T3CFG_BASE + 2
TX_SHOW_DEPTH = T3CFG_BASE + 3
TX_SHOW_ACT = T3CFG_BASE + 4
T3_FORM_ACTIVO = T3CFG_BASE + 5
T3_T0, T3_T1, T3_T2, T3_T3, T3_T4, T3_T5, T3_T6, T3_T7 = [
    T3CFG_BASE + 7 + i for i in range(8)]
T3_SAVE_BASE = T3CFG_BASE + 20
T3_SAVE_TM = T3_SAVE_BASE + 0      # 12 celdas: 6 pares de TM
T3_SAVE_TLM = T3_SAVE_BASE + 12    # 12 celdas: 6 pares de TLM
T3_SAVE_TX = T3_SAVE_BASE + 24     # 5 celdas
T3_SAVE_FR = T3_SAVE_BASE + 29     # 15 celdas
T3_SAVE_FM = T3_SAVE_BASE + 44     # 12 celdas
T3_SAVE_END = T3_SAVE_FM + 12
assert T3_SAVE_END <= 5500, T3_SAVE_END
T3_COND0, T3_COND1 = T3CFG_BASE + 15, T3CFG_BASE + 16
T3_GEN_PEND, T3_GLYPH_CODE, T3_HECHO = (T3CFG_BASE + 17, T3CFG_BASE + 18,
                                        T3CFG_BASE + 19)
T3_STRIP_BASE = 5380
T3_SAVE_LEX = T3_STRIP_BASE         # 6 celdas: la cadena a medias
# profundidad de quien muestra la cadena, por dónde iba y dónde empiezan en
# SBUF las que escriba el CharProc
T3_PADRE, T3_SAVE_IDX, T3_SAVE_PEND, T3_SBUF = [
    T3_SAVE_LEX + 6 + i for i in range(4)]
assert T3_SBUF < 5458, T3_SBUF
T3_C65536 = 5470
T3_OUT_PEND = T3_C65536 + 1
T3_COND2, T3_COND3, T3_COND4, T3_COND5 = [T3_OUT_PEND + 1 + i for i in range(4)]
assert T3_COND5 < 5500, T3_COND5

# Celdas de trabajo del pintor de glifos (48 + 8 filas + 3 auxiliares).
P_WORK = 4400
P_ROWS = [4450 + i for i in range(8)]
P_COND = 4460
P_SEL1 = 4461
P_SEL2 = 4462

# Celdas de estado en la arena (paso 2; hueco impar libre como pasillo del
# acceso dinámico O(1) de bf2c). Viven en la arena lógica, tras el trabajo
# de inflate (INFLATE_WORK + 1242 celdas) y antes de la región lineal
# (física 11 096..11 135 < LINEAL_LOG = 12 000); así conservan su hueco
# impar contiguo para leer/escribir el framebuffer de texto con
# inflate.leer_dinamico/escribir_dinamico.
TXA_BASE = INFLATE_WORK + 1280
assert TXA_BASE >= ARENA_LOG and TXA_BASE + 20 < PDF_BASE
# TXA vive en la region paso 2 del layout; el limite fisico real lo
# comprueba preparar_layout_estandar.

# ---------------------------------------------------------------------------
# Caminos generales grandes (v0.18): acumulador denso de área firmada.
# Las celdas escalares del motor (cobertura.Lienzo) y las banderas del
# camino grande viven en un bloque de arena de paso 2 declarado en
# preparar_layout_estandar; el acumulador y los minx/maxx por fila ocupan
# la cola libre de la arena tras reducir PDF_MAX a 3 730 000 bytes.  El
# lienzo de salida reutiliza FB_LOG (índice de paleta + 64 para vectorial),
# así que no hace falta un segundo framebuffer de un millón de celdas.
# ---------------------------------------------------------------------------
CAM_STATE_LOG = 20_100_000
CAM_STATE_CELDAS = 256
CAM_COB_CELDAS = len(_cobertura.NOMBRES)
CAM_BASE = 9800
CAM_BIG = CAM_BASE + 0          # camino actual en modo acumulador
CAM_ACC_OK = CAM_BASE + 1       # constantes y acumulador listos en la página
CAM_ACC_DIRTY = CAM_BASE + 2    # hay aristas acumuladas sin barrer
CAM_FB_USED = CAM_BASE + 3      # FB_LOG tiene píxeles de esta página
CAM_MODO_VOLCAR = CAM_BASE + 4  # emitir_color vuelca ranuras a FB_LOG
CAM_VEC_VAL = CAM_BASE + 5      # valor vectorial de paleta (65..128)
CAM_C65 = CAM_BASE + 23         # constante 65 (separar texto 1..64 / vector)
CAM_QX0, CAM_QY0, CAM_QX1, CAM_QY1 = (CAM_BASE + 6, CAM_BASE + 7,
                                      CAM_BASE + 8, CAM_BASE + 9)
CAM_T0, CAM_T1, CAM_T2, CAM_T3 = (CAM_BASE + 10, CAM_BASE + 11,
                                  CAM_BASE + 12, CAM_BASE + 13)
CAM_T4, CAM_T5, CAM_T6, CAM_T7 = (CAM_BASE + 14, CAM_BASE + 15,
                                  CAM_BASE + 16, CAM_BASE + 17)
CAM_FLAG = CAM_BASE + 18
CAM_BX0, CAM_BY0, CAM_BX1, CAM_BY1 = (CAM_BASE + 19, CAM_BASE + 20,
                                      CAM_BASE + 21, CAM_BASE + 22)
CAM_SLOT_VAL = [CAM_BASE + 32 + i for i in range(K)]
CAM_RC, CAM_RI = CAM_BASE + 48, CAM_BASE + 49
CAM_W = [CAM_BASE + 50 + i for i in range(32)]
CAM_NRE = CAM_BASE + 82          # rectángulos `re` del camino actual
SAL_R, SAL_G, SAL_B = CAM_BASE + 83, CAM_BASE + 84, CAM_BASE + 85
VOLCADO_FIN = CAM_BASE + 86      # la página acabó con ranuras pendientes
CAM_BASE_FIN = CAM_BASE + 90
assert CAM_COB_CELDAS <= CAM_STATE_CELDAS
assert CAM_BASE_FIN <= 12000
assert CAM_STATE_LOG < PDF_BASE
assert CAM_STATE_LOG + CAM_STATE_CELDAS < PDF_BASE
# Bloques logicos de arena paso 2 propios, por encima de las regiones
# compactas (<= ~31 M) para que _fis no los confunda con FUENTES_FLAT,
# patron, AUX2, TEXTO, MALLA_LINEAL ni PAT_STREAM.  Su posicion fisica se
# fija sin solapes en preparar_layout_estandar.
CAM_ACC_LOG = 40_000_000
CAM_ACC_CELDAS = LADO_MAX * (LADO_MAX + 1)
CAM_MINX_LOG = CAM_ACC_LOG + CAM_ACC_CELDAS
CAM_MAXX_LOG = CAM_MINX_LOG + LADO_MAX
CAM_ACC_FIN = CAM_MAXX_LOG + LADO_MAX
assert 2 * (CAM_ACC_FIN - CAM_ACC_LOG) + 64 < TAPE_CELDAS, (
    'el acumulador de caminos no cabe en la cinta', CAM_ACC_FIN)
assert CAM_ACC_LOG > FB_LAST_LOG + 8
assert CAM_ACC_LOG > CAM_STATE_LOG + CAM_STATE_CELDAS
assert CAM_ACC_LOG > CAM_STATE_LOG + CAM_STATE_CELDAS
# Region lineal plana para el parser runtime de contornos (fuentes_bf).
# Logica por encima de ARENA_LOG para que resolver_layout no la compacte;
# fisica en la cola libre de la cinta tras CAM_ACC_FIN (paso 1).
_FU_L = _fucont.disposicion()
FUENTES_FLAT_LOG = 30_000_000
FUENTES_FLAT_SIZE = _FU_L['FIN'] - FUENTES_FLAT_LOG
FUENTES_FLAT_FIS = 0  # lo coloca preparar_layout_estandar como bloque compacto
assert 0 < FUENTES_FLAT_SIZE <= (1 << 24), (
    FUENTES_FLAT_FIS, FUENTES_FLAT_SIZE)
Lcam = _cobertura.Lienzo(
    LADO_MAX, LADO_MAX, base=CAM_STATE_LOG, origen_x=0, origen_y=0,
    max_aristas=1, con_cov=False, con_fb=False,
    direcciones={'acc': CAM_ACC_LOG, 'minx': CAM_MINX_LOG,
                 'maxx': CAM_MAXX_LOG, 'aristas': CAM_STATE_LOG},
    pasillo=CAM_STATE_LOG, estado_base=CAM_STATE_LOG)
Lcam.acceso_arena = True
# Mascara general de recorte: W*H celdas de cobertura (0..16) en la arena de
# paso 2, tras el acumulador de caminos.  Lcam ya trae el estado y las
# funciones de lectura/escritura de cobertura.py; aqui se conecta el buffer.
CLIP_MASK_LOG = CAM_ACC_FIN + 16
# ---------------------------------------------------------------------------
# Pintor único (pintor.py): escalares justo debajo del PDF y tablas en la cola
# libre de la cinta.  El carril T es el mismo que el de la arena del PDF, así
# que el acceso indexado cruza el búfer sin tocarlo.  El lienzo RGB que dejan
# las tablas es también el FB_LOG en el que escriben texto y widgets.
# ---------------------------------------------------------------------------
PINTOR_LOG = 60_000_000
_PIN_PDF_FIS = ARENA_FIS + 2 * (PDF_BASE - ARENA_LOG)
MALLA_ARENA_FIS = 22_608_000
DCT_COEF_FIS = ARENA_FIS + 2 * (_pp.STREAM_LAST_LOG - ARENA_LOG) + 128
_PIN_TABLAS_FIS = (MALLA_ARENA_FIS + 16
                   + 2 * (_malla_rt.MALLA_ARENA_HI - _malla_rt.MALLA_ARENA_BASE))
GX_PILA_MAX = 32
assert GX_PILA_MAX <= _pintor.MAX_Q
# celdas del lector que viajan con el pintor
_PIN_OTRAS = (_malla_bf.CELDAS + _imagen_bf.CELDAS + _imgdo.CELDAS
              + _enlinea.CELDAS
              + _jbig2_rt.CELDAS + _cifra_rt.CELDAS
              + _jpx_rt.CELDAS + _camino_bf.CELDAS + _infla.CELDAS
              + ccitt.CELDAS + _hojas.CELDAS + _fotos.CELDAS
              + _dibujos.CELDAS + _destexto.CELDAS + _memo.CELDAS
              + _interprete.CELDAS + _cmaps.CELDAS)
_PIN_OTRAS += ['RSAV', 'RSAF']
_PIN_OTRAS += ['GRELLENO'] * (len(_PIN_OTRAS) % 2)
_PIN_ARENA = _mosaico.Pintor(FB_MAX_PX, LADO_MAX, otras=_PIN_OTRAS).e.arena
PINTOR_FIS = ((_PIN_PDF_FIS - _PIN_ARENA - 1 - 64 - _puro.FASE)
              // _salto.S * _salto.S + _puro.FASE)
assert (PINTOR_FIS + _PIN_ARENA + 1 - _PIN_PDF_FIS) % 2 == 0
_PIN_RECORTE = (_pp.RECORTE_FIS - PINTOR_FIS - _PIN_ARENA) // 2 + 1
PIN = _mosaico.Pintor(
    FB_MAX_PX, LADO_MAX, celdas_recorte=_pp.RECORTE_PLANOS * FB_MAX_PX,
    otras=_PIN_OTRAS,
    origen=(_PIN_TABLAS_FIS - PINTOR_FIS - _PIN_ARENA) // 2 + 1,
    recorte=_PIN_RECORTE)
FB_LOG = 61_000_000
LIENZO_FIS = PINTOR_FIS + _PIN_ARENA + 1 + 2 * PIN.LZ
assert PINTOR_FIS + _PIN_ARENA + 2 * PIN.FIN + 64 < TAPE_CELDAS, (
    'las tablas del pintor no caben en la cinta', PIN.FIN)
# Las mallas de sombreado se rasterizan con el mismo emisor: sus tablas están en
# la arena de mallas, que cae en los carriles por los que ya pasa el pintor.
MALLA = _malla_bf.Malla(
    PIN.e, (MALLA_ARENA_FIS - PINTOR_FIS - _PIN_ARENA - 1) // 2)
assert (MALLA_ARENA_FIS - PINTOR_FIS - _PIN_ARENA - 1) % 2 == 0
assert (MALLA.FIN - MALLA.DATOS
        <= _malla_rt.MALLA_ARENA_HI - _malla_rt.MALLA_ARENA_BASE)
PIN_REGIONES = [(PINTOR_LOG, PINTOR_FIS, 1, PINTOR_LOG + _PIN_ARENA),
                (FB_LOG, LIENZO_FIS, 2, FB_LOG + FB_MAX_PX)]
# Programas de las fuentes incrustadas, detrás de todo lo demás.
FF_FIS = 253_300_000
PIN_REGIONES.append((_fuentes_rt.FF_BUF_LOG, FF_FIS, 2,
                     _fuentes_rt.FF_FIN + 1))
# Y las tablas de los CMap predefinidos.
CMAPS_LOG = 240_000_000
CMAPS_FIS = FF_FIS + 2 * (_fuentes_rt.FF_FIN + 1 - _fuentes_rt.FF_BUF_LOG) + 64
assert _fuentes_rt.FF_FIN < CMAPS_LOG


# Operandos, CTM y puntos con ocho decimales (geometria.py).
GEO_LOG = 30_700_000
GEO = _geometria.Geometria()


def geo(nombre):
    """Celda lógica de una variable de la geometría."""
    return GEO_LOG + GEO.celda(nombre)


# Funciones y espacios de color (funcion_lee.py).
# Con sus tiras de píxeles ocupan mucho: al final de la cinta.
FUN_LOG = 80_000_000
FUN = _funcion_lee.Lectura(_puro.Emisor(_funcion_lee.NOMBRES), 1)
FUN_FIS = ((_pp.RECORTE_FIS + 2 * (PIN.celdas_recorte + 64))
           // _salto.S * _salto.S + _puro.FASE)
assert FUN_FIS + FUN.celdas + 64 < TAPE_CELDAS, (
    'las funciones no caben en la cinta', FUN_FIS, FUN.celdas)
PIN_REGIONES.append((FUN_LOG, FUN_FIS, 1, FUN_LOG + FUN.celdas))


# Lo que hay que sumar a una posición de su arena para que la entienda el pintor.
FUN_EN_PINTOR = (FUN_FIS + FUN.e.arena - PINTOR_FIS - _PIN_ARENA) // 2
assert (FUN_FIS + FUN.e.arena - PINTOR_FIS - _PIN_ARENA) % 2 == 0


def fun(nombre):
    """Celda lógica de una variable de las funciones."""
    return FUN_LOG + FUN.e.celda(nombre)


def _pin_indice(log=None, fis=None):
    """Posición, para el pintor, de una celda de la arena de paso 2."""
    if fis is None:
        assert not DCT_COEF_LOG <= log < DCT_COEF_LOG + DCT_COEF_CELDAS
        fis = ARENA_FIS + 2 * (log - ARENA_LOG)
    d = fis - PINTOR_FIS - _PIN_ARENA - 1
    assert d >= 0 and d % 2 == 0
    return d // 2


# Inflate del contenido de la página: sus tablas, tras el pintor.
INFLA_FIS = (PINTOR_FIS + _PIN_ARENA + 2 * PIN.FIN + 65) // 2 * 2
INFLA = _infla.Contenido(PIN.e, _pin_indice(fis=INFLA_FIS), _pin_indice(PDF_BASE),
                         _pin_indice(_pp.CONT_STREAM_LOG))
# Y otro para todo lo demás, que se descomprime de una vez y donde se le diga.
INFLA2 = _infla.Infla(PIN.e, INFLA.FIN, _pin_indice(PDF_BASE), 0)

# JBIG2: los datos y las tablas, en la arena de las imágenes (acaba antes de que
# empiecen ellas); los mapas de bits, entre las fuentes y los Forms.
SALTA = _enlinea.Salta(PIN.e, INFLA2.FIN, 0, 0)
JBIG2_FIS = INFLA_FIS + 4 * _infla.Infla.TAM + 2 * _enlinea.Salta.TAM + 64
JBIG2_CELDAS = (FORM_FIS - 64 - JBIG2_FIS) // 2
JBIG2 = _jbig2_rt.Jbig2(
    PIN.e, MALLA.DATOS, MALLA.PIX - MALLA.DATOS,
    _pin_indice(fis=JBIG2_FIS), JBIG2_CELDAS)
# JPEG 2000, en los mismos sitios: nunca hay más de una a medias.
JPX = _jpx_rt.Jpx(
    PIN.e, MALLA.DATOS, MALLA.PIX - MALLA.DATOS,
    _pin_indice(fis=JBIG2_FIS), JBIG2_CELDAS)
# Los faxes, también.
# Detrás de los datos, sus tablas; y detrás, lo que sale.
_FAX_BASE = JBIG2.MON + JBIG2.MAX_INP + 64
FAX = ccitt.Fax(PIN.e, _FAX_BASE, _pin_indice(PDF_BASE),
                _FAX_BASE + ccitt.Fax.TAM, JBIG2.VEN)
FAX_MAX = _pin_indice(fis=JBIG2_FIS) + JBIG2_CELDAS - FAX.salida - 64
assert FAX_MAX > 8_000_000, 'poca arena'
assert ccitt.VENTANA <= _jbig2_rt.TAM_VEN


# Las fuentes ya leídas, al final del todo.
def _ff_indice(log):
    return _pin_indice(fis=FF_FIS + 2 * (log - _fuentes_rt.FF_BUF_LOG))


TABLAS_FIS = (FUN_FIS + FUN.celdas + 65) // 2 * 2
TABLAS_FIN = _texto_rt.ARENA_TXTC_FIN
PIN_REGIONES.append((_texto_rt.TABLAS_LOG, TABLAS_FIS, 2, TABLAS_FIN))
FOTOS_FIS = TABLAS_FIS + 2 * (TABLAS_FIN - _texto_rt.TABLAS_LOG) + 64


def _ft_indice(log):
    return _pin_indice(fis=TABLAS_FIS + 2 * (log - _texto_rt.TABLAS_LOG))


FOTOS = _fotos.Fotos(
    PIN.e, _pin_indice(fis=FOTOS_FIS),
    [(_ft_indice(x), 256) for x in (
        _fuentes_rt.FR_WTAB_LOG, _fuentes_rt.FR_ENC_KEY_LOG,
        _fuentes_rt.FR_ENC_UC_LOG, _fuentes_rt.FR_CODE_GID, _fuentes_rt.FR_TOUNI)]
    + [(_ff_indice(x), 256) for x in (_fuentes_rt.FF_CLAVE_LOG,
                                      _fuentes_rt.FF_GNUM_LOG)],
    [(_ft_indice(x), k, n) for x, k, n in (
        (_texto_rt.CS_DIF, 2, _texto_rt.MAX_DIF),
        (_texto_rt.CS_RANGOS, 10, _texto_rt.MAX_RANGOS),
        (_texto_rt.CS_CIDR, 5, _texto_rt.MAX_CIDR),
        (_texto_rt.CS_CIDC, 4, _texto_rt.MAX_CIDC),
        (_texto_rt.CS_NOTDEF, 5, _texto_rt.MAX_NOTDEF),
        (_texto_rt.CS_W2, 8, _texto_rt.MAX_W2),
        (_texto_rt.CS_UNI, 4, _texto_rt.MAX_UNI))])
ANCHOS_FIS = _pin_indice(fis=FOTOS_FIS)
ANCHOS_FIS = FOTOS_FIS + 2 * (FOTOS.FIN - ANCHOS_FIS) + 64
PIN_REGIONES.append((_fuentes_rt.FF_ANCHO_LOG, ANCHOS_FIS, 2,
                     _fuentes_rt.FF_ANCHO_FIN))
# Y los dibujos de las letras Type3.
DIBUJOS_FIS = ANCHOS_FIS + 2 * (_fuentes_rt.FF_ANCHO_FIN
                                - _fuentes_rt.FF_ANCHO_LOG) + 64
DIBUJOS = _dibujos.Dibujos(PIN.e, _pin_indice(fis=DIBUJOS_FIS),
                           _pin_indice(_pp.FORM_CONTENT_BASE))
assert (DIBUJOS_FIS + 2 * (DIBUJOS.FIN - _pin_indice(fis=DIBUJOS_FIS)) + 64
        < TAPE_CELDAS), 'no caben en la cinta'


# Imágenes.  El trabajo comparte la arena de mallas, salvo su tabla de píxeles
# (un patrón de malla sigue vivo mientras se pintan otras cosas); los almacenes,
# la del antiguo decodificador en streaming.  Los coeficientes de un JPEG en
# varios barridos, en la de los mapas de bits de JBIG2.
IMAGEN = _imagen_bf.Imagen(
    PIN, MALLA.DATOS, MALLA.PIX - MALLA.DATOS,
    MALLA.FIN, MALLA.DATOS + _malla_rt.MALLA_ARENA_HI
    - _malla_rt.MALLA_ARENA_BASE - MALLA.FIN,
    _pin_indice(_imgdo.ALMACEN_LOG), _imgdo.ALMACEN_CELDAS,
    _pin_indice(fis=JBIG2_FIS), JBIG2_CELDAS,
    xref=dict(tramos=(_pin_indice(_pp.XRIDX_BASE), _pp.XRIDX_MAX),
              valor=_pin_indice(_pp.OT_VAL), tipo=_pin_indice(_pp.OT_TIPO),
              max=_pp.OT_MAX),
    vuelta=FUN_EN_PINTOR + FUN.B + _funcion_lee.fb.GA,
    entradas=FUN_EN_PINTOR + FUN.B + _funcion_lee.fb.VE)
MALLA.entradas = IMAGEN.entradas
RAPIDO = _camino_bf.Rapido(PIN)
ABIERTOS = _camino_bf.Abiertos(PIN, _pin_indice(_pp.ABIERTOS_LOG),
                               _pp.FORM_MAX_DEPTH + 1)


# Descifrado: tablas en lo que queda de cinta tras las fuentes.  Solo se usan
# al abrir el documento y se devuelven a cero, así que el sitio se comparte.
CIFRA_FIS = JBIG2_FIS
assert CIFRA_FIS + 2 * _cifra_rt.Cifra.TAM + 64 < TAPE_CELDAS
CIFRA = _cifra_rt.Cifra(PIN.e, _pin_indice(fis=CIFRA_FIS))
COLA_FIS = DIBUJOS_FIS + 2 * (DIBUJOS.FIN - _pin_indice(fis=DIBUJOS_FIS)) + 64
assert COLA_FIS + 2 * _destexto.COLA + 64 < TAPE_CELDAS, 'no caben en la cinta'
DESTEXTO = _destexto.Destexto(PIN.e, _pin_indice(PDF_BASE),
                              _pin_indice(fis=COLA_FIS))
# Y lo último, los cifrados que no caben donde los demás.
MEMO_FIS = COLA_FIS + 2 * _destexto.COLA + 64
MEMO = _memo.Memo(PIN.e, _pin_indice(fis=MEMO_FIS),
                  _pin_indice(_pp.CONT_STREAM_LOG), _pintor.FILA_GUIONES)
# El primero, si el contenido lleva dos Flate.
PREVIA_FIS = MEMO_FIS + 2 * (MEMO.FIN - MEMO.tabla) + 64
PREVIA = _infla.Previa(PIN.e, _pin_indice(fis=PREVIA_FIS), _pin_indice(PDF_BASE))
BODEGA_FIS = PREVIA_FIS + 2 * (PREVIA.FIN - _pin_indice(fis=PREVIA_FIS)) + 64
# Detrás, la máquina de los programas TrueType.
LETRISTA_FIS = BODEGA_FIS + 2 * _bodega.MAX + 64
LETRISTA = _interprete.Interprete(PIN.e, _pin_indice(fis=LETRISTA_FIS),
                                  _ff_indice(_fuentes_rt.FF_BUF_LOG))
# Lo que queda hasta las fuentes, para los planos que se apartan (`aparta_plano`).
APARTE_FIS = LETRISTA_FIS + 2 * (LETRISTA.FIN - LETRISTA.F) + 64
PIN.APA, PIN.APAFIN = _pin_indice(fis=APARTE_FIS), _pin_indice(fis=FF_FIS - 64)
assert PIN.APAFIN - PIN.APA > 500_000, 'no caben en la cinta'
CMAPS = _cmaps.Cmaps(PIN.e, _pin_indice(fis=CMAPS_FIS))
PIN_REGIONES.append((CMAPS_LOG, CMAPS_FIS, 2,
                     CMAPS_LOG + CMAPS.FIN - CMAPS.base + 1))
assert CMAPS_FIS + 2 * (CMAPS.FIN - CMAPS.base) + 64 < TAPE_CELDAS, (
    'no caben en la cinta')
CIFRA_EN = _pin_indice(PDF_BASE), _pin_indice(fis=BODEGA_FIS)
BODEGA_LOG = ARENA_LOG + (BODEGA_FIS - ARENA_FIS) // 2
assert _pin_indice(BODEGA_LOG) == CIFRA_EN[1]
assert not any(l < BODEGA_LOG + _bodega.MAX and BODEGA_LOG < fin
               for l, _, _, fin in PIN_REGIONES), 'la bodega pisa otra región'
ENLINEA = _enlinea.EnLinea(PIN.e, _pin_indice(_imgdo.LINEA_LOG), CIFRA_EN[1],
                           SALTA)
# Y el índice de los árboles de páginas muy hondos, igual.
HOJAS = _hojas.Hojas(
    PIN.e, _pin_indice(fis=JBIG2_FIS), JBIG2_CELDAS, _pp.OT_MAX,
    _pin_indice(_pp.OT_TIPO), _pin_indice(_pp.OT_VAL), _pp.OT_NUEVO,
    _pin_indice(_pp.OSBUF_BASE), _pin_indice(_pp.OBJ_NUMS_BASE),
    _pin_indice(_pp.OBJ_OFFS_BASE), PIN.HER)


def pin(nombre):
    """Celda lógica de una variable del pintor."""
    return PINTOR_LOG + PIN.e.celda(nombre)


def enganchar_malla(b, sh_gen):
    """Da a `sombreado_runtime` el rasterizador de mallas."""
    texto = {}

    def pon(nombre, celda):
        b.clear(pin(nombre))
        b.copy(celda, pin(nombre), SCRATCH)

    def corre(paso):
        if paso not in texto:
            texto[paso] = PIN.trozo(getattr(MALLA, paso))
        b.at(PINTOR_LOG)
        b.emit(texto[paso])

    def trozo():
        pars, f = sh_gen.pars, sh_gen.fun
        pars._asegurar_celdas('ML_SIGUE', 'ML_VAL')
        sigue, val = pars.c['ML_SIGUE'], pars.c['ML_VAL']
        b.clear(sigue)
        b.set(sigue, 1)

        def vuelta():
            corre('trozo')
            b.clear(sigue)
            b.copy(pin('MLPIDE'), sigue, SCRATCH)
            pars.si('ML_SIGUE', color)

        def color():
            f.corre('malla_vertice')
            for c in 'RGB':
                f.saca('FK' + c, val)
                pon('MLK' + c, val)
        b.while_(sigue, vuelta)

    sh_gen.malla_pon = pon
    sh_gen.malla_empieza = lambda: corre('empieza')
    # grande y en varios sitios: que se escriba una vez
    sh_gen.malla_trozo = lambda: sh_gen.pars.subprograma(
        'malla_trozo', trozo)
    sh_gen.malla_datos = 0
    sh_gen.malla_pixeles = MALLA.PIX - MALLA.DATOS
    sh_gen.malla_max_datos = _malla_bf.MAX_DATOS
    sh_gen.malla_max_fila = _malla_bf.MAX_FILA // 5


CLIP_MASK_CELDAS = FB_MAX_PX
assert 2 * CLIP_MASK_CELDAS + 64 < TAPE_CELDAS, (
    'la mascara de clip no cabe en la cinta', CLIP_MASK_LOG)
CLIP_VARS_BASE = CAM_STATE_LOG + CAM_COB_CELDAS
CLIP_VARS_CELDAS = 6
assert (CLIP_VARS_BASE + CLIP_VARS_CELDAS
        <= CAM_STATE_LOG + CAM_STATE_CELDAS), (CLIP_VARS_BASE, CAM_COB_CELDAS)
CLIP_VI, CLIP_VO, CLIP_VT, CLIP_VWI, CLIP_VWV, CLIP_VWT = [
    CLIP_VARS_BASE + i for i in range(CLIP_VARS_CELDAS)]
Lcam.con_clip_gen = True
Lcam.clip_base = CLIP_MASK_LOG
Lcam.clip_vars = [CLIP_VI, CLIP_VO, CLIP_VT,
                  CLIP_VWI, CLIP_VWV, CLIP_VWT]
Lcam.clip_rango = True
CLIP_ESTADO_NOMBRES = ('CLIP_HAY', 'CLIP_GEN', 'CLIP_MODO',
                       'CLIP_OLDX0', 'CLIP_OLDY0',
                       'CLIP_OLDX1', 'CLIP_OLDY1')


def reiniciar_clip(b):
    """Reinicia el estado de recorte general (cada pagina, sin perder la
    mascara de la arena: el primer clip vuelve a ponerla a cero)."""
    for nombre in CLIP_ESTADO_NOMBRES:
        b.clear(Lcam.c(nombre))
    for c in (CLIP_VARS_BASE, CLIP_VARS_BASE + 1, CLIP_VARS_BASE + 2,
              CLIP_VARS_BASE + 3, CLIP_VARS_BASE + 4, CLIP_VARS_BASE + 5,
              CLIP_PIX_OK, CLIP_MASKVAL, CLIP_TMP1, CLIP_TMP2, CLIP_GS2F,
              CLIP_GENCNT, CLIP_CMPA, CLIP_CMPB, CLIP_CMPF,
              CP_NIVEL, CLIP_NIVEL_BASE):
        b.clear(c)


TXA_IDX = TXA_BASE + 0
TXA_VAL = TXA_BASE + 1
TXA_TMP = TXA_BASE + 2
TXA_OUT = TXA_BASE + 3
TXA_TMP2 = TXA_BASE + 4
TXA_FBPOS = TXA_BASE + 5
TXA_FBVAL = TXA_BASE + 6
TXA_PIDX = TXA_BASE + 7
TXA_PR = TXA_BASE + 8
TXA_PG = TXA_BASE + 9
TXA_PB = TXA_BASE + 10
TXA_SIDX = TXA_BASE + 11
TXA_SVAL = TXA_BASE + 12
TXA_TMP3 = TXA_BASE + 13
TXA_PK = TXA_BASE + 14
TXA_PVR = TXA_BASE + 15
TXA_PVG = TXA_BASE + 16
TXA_PVB = TXA_BASE + 17
TXA_TMP4 = TXA_BASE + 18
# Pila de estado de texto (15 celdas por nivel, 32 niveles) en el layout
# estático compacto (4470..4949, hueco libre del antiguo GL_BASE): así q/Q no
# generan saltos de millones de celdas en el .bf. Incluye Th (Tz, TX_TH_*)
# además de los parámetros clásicos para que q/Q restaure todo el estado de
# texto.
TQG_BASE = 4470
TQG_STRIDE = 15
TQG_CELDAS = [TX_FS_S, TX_FS_M, TX_TH_S, TX_TH_M, TX_TC_S, TX_TC_M,
              TX_TW_S, TX_TW_M, TX_TL_S, TX_TL_M, TX_TS_S, TX_TS_M,
              TX_TR, TX_TFONT, TX_CIND]


# ---------------------------------------------------------------------------
# Estado gráfico extendido: color, transparencia, recortes (modelo color_pdf)
# Las celdas nuevas se renumeran en el hueco estático libre 6300..7243, por
# debajo de ARENA_LOG=9596 y lejos del texto v0.14 (TXS 4300..4355, P_WORK
# 4400..4462, TQG 4470..4949, TXT 5080..5147), los temporales de dígitos
# (5520..6299, 720..759, 2568..2599), D_SAVE (5500..5513), I_* reubicadas
# (8300..<8433), formas (2600..2799) y ranuras (SLOT_BASE=7300..8067). Las
# bases originales de int_color (5160..6263) pisaban las I_* y los temporales
# decimales.
# ---------------------------------------------------------------------------
_COLOR_BASE = 6300
CS_FILL_ID, CS_STROKE_ID, CS_FILL_TIPO, CS_STROKE_TIPO = (
    _COLOR_BASE + 0, _COLOR_BASE + 1, _COLOR_BASE + 2, _COLOR_BASE + 3)
CA_FILL, CA_STROKE, BLEND_ID, SMASK_ID = (
    _COLOR_BASE + 4, _COLOR_BASE + 5, _COLOR_BASE + 6, _COLOR_BASE + 7)
CLIP_X0, CLIP_Y0, CLIP_X1, CLIP_Y1 = (
    _COLOR_BASE + 8, _COLOR_BASE + 9, _COLOR_BASE + 10, _COLOR_BASE + 11)
CLIP_MODO, CLIP_PEND, CLIP_PEND_EO = (
    _COLOR_BASE + 12, _COLOR_BASE + 13, _COLOR_BASE + 14)
PEND_VALID, PEND_R, PEND_G, PEND_B = (
    _COLOR_BASE + 15, _COLOR_BASE + 16, _COLOR_BASE + 17, _COLOR_BASE + 18)
NAME_MODE, NAME_HASH, NAME_LEN, NAME_VALID = (
    _COLOR_BASE + 19, _COLOR_BASE + 20, _COLOR_BASE + 21, _COLOR_BASE + 22)
PAGE_GRUPO_S, PAGE_GRUPO_I, PAGE_GRUPO_K, PAGE_GRUPO_CS = (
    _COLOR_BASE + 23, _COLOR_BASE + 24, _COLOR_BASE + 25, _COLOR_BASE + 26)
SWAIT = _COLOR_BASE + 27
GWAIT = _COLOR_BASE + 28   # 'g' diferido para distinguir g de gs
PATRON_ID = _COLOR_BASE + 29  # codigo 1..N del patron activo (0 = solido)
# espacios del dispositivo y dónde está el que los sustituye (/DefaultGray...)
_DEVICE = (('DeviceGray', 'DEF_GRIS'), ('DeviceRGB', 'DEF_RGB'),
           ('DeviceCMYK', 'DEF_CMYK'))
DEFECTO = [n for _, n in _DEVICE] + ['DEF_' + n for n in (
    'RES', 'AHORA', 'VISTO', 'BUSCA', 'HAY', 'I', 'SI', 'NO', 'K', 'D',
    'TRAZO', 'INI', 'NUM', 'C0', 'C1', 'C2')]
RUNTIME_CS_ID = 200           # CS_FILL_ID/CS_STROKE_ID reservado a cs runtime

# Pila de estado extendido (ademas de GSTATE_BASE/STRIDE): 32 niveles x 24.
# Solo se usan las 13 celdas de color/clip (0..12); el estado de texto v0.14
# completo se apila aparte en TQG. Los huecos 13..23 quedan reservados.
GS2_BASE = _COLOR_BASE + 40          # 6340..7107
GS2_STRIDE = 24
GS2_MAX = 32
(G2_CS_FILL_ID, G2_CS_STROKE_ID, G2_CS_FILL_TIPO, G2_CS_STROKE_TIPO,
 G2_CA_FILL, G2_CA_STROKE, G2_BLEND_ID, G2_SMASK_ID,
 G2_CLIP_X0, G2_CLIP_Y0, G2_CLIP_X1, G2_CLIP_Y1, G2_CLIP_MODO,
 G2_TX_FS_S, G2_TX_FS_M, G2_TX_TC_S, G2_TX_TC_M, G2_TX_TW_S, G2_TX_TW_M,
 G2_TX_TZ_S, G2_TX_TZ_M, G2_TX_TL_S, G2_TX_TL_M, G2_SPARE) = range(24)

# Tabla de ExtGState de recursos (/GS1 gs): 8 entradas x 8 celdas.
EXT_BASE = _COLOR_BASE + 880         # 7180..7243
EXT_STRIDE = 8
EXT_MAX = 8
(EXT_HASH, EXT_CA_FILL, EXT_CA_STROKE, EXT_BM, EXT_SMASK,
 EXT_AIS, EXT_OP, EXT_SPARE) = range(8)

# Celdas auxiliares fijas del modelo (evitan consumir mas temporales de tmp()).
_HN = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j', 'k', 'l', 'm', 'n',
       'o', 'p', 'q', 'r', 's', 't', 'u', 'v', 'w', 'x', 'y', 'z',
       'f0', 'f1', 'f2', 'f3', 'f4', 'f5', 'f6', 'f7',
       'l1', 'l2', 'l3', 'l4', 'sc', 'c251', 'orig_r', 'orig_g', 'orig_b',
       'aux0', 'aux1', 'aux2', 'aux3', 'bx0', 'by0', 'bx1', 'by1',
       't0', 't1', 't2', 't3', 't4']
HC = {n: _COLOR_BASE + 820 + i for i, n in enumerate(_HN)}  # 7120..7175
# ---------------------------------------------------------------------------
# Runtime de color (descriptor resuelto en /Resources) y transparencia:
# celdas estaticas libres 8600..<9000 (antes del estado del parser).
# ---------------------------------------------------------------------------
_RT_STATIC = 8600
CS_FILL_DESC = _RT_STATIC + 0
CS_STROKE_DESC = _RT_STATIC + 1
CAPA_USO = _RT_STATIC + 2       # planos del pintor ocupados por capas y máscaras
HAY_TRANSP = _RT_STATIC + 3
CMPB = [_RT_STATIC + 4 + i for i in range(4)]
TRANS_W = trans_bf.celdas(8610)
TRANS_PIX_R, TRANS_PIX_G, TRANS_PIX_B = 8660, 8661, 8662
TRANS_MASK = 8663
TRANS_SH_Q = 8664
TRANS_SH_BIT = 8665
TRANS_SH_SLOT = 8666
TRANS_SH_IDX = 8667
TRANS_SH_TMP = 8668
TRANS_SH_ANC = 8669
TRANS_SH_KC = 8670
TRANS_SH_FL = 8671
TRANS_SH_LESS = 8672
TRANS_SH_GE = 8673
TRANS_SH_T1, TRANS_SH_T2, TRANS_SH_T3, TRANS_SH_T4 = 8674, 8675, 8676, 8677
TRANS_SH_CNT = 8678
T_K, T_KC, T_V, T_VC, T_BASE, T_CUR = 8680, 8681, 8682, 8683, 8684, 8685
T_BG = [8686, 8687, 8688]
T_CUR_SRC = [8689, 8690, 8691]
T_CUR_ALFA, T_CUR_BLEND, T_CUR_SMF, T_CUR_SMV = 8692, 8693, 8694, 8695
T_EQ_F, T_EQ_T, T_EQ_U, T_FLAG, T_TMP = 8696, 8697, 8698, 8699, 8700
COV_MASK = 8705
COV_T1, COV_T2 = 8706, 8707
SFLAG = [8710 + i for i in range(K)]
POW2 = [8730 + i for i in range(K)]
HAY_LUM = 8709
TRANS_L_IDX, TRANS_L_TMP = 8701, 8702
# Marco minimo para reutilizar las formulas enteras de color_alfa en el
# compositor por pixel (Luminosity no separable): constantes y 256 celdas
# de trabajo en el hueco estatico libre 11000..11999.
_MINI_BASE = 11000
_MINI_CONST = {'K_255': _MINI_BASE, 'K_256': _MINI_BASE + 1,
               'K_510': _MINI_BASE + 2, 'K_1': _MINI_BASE + 3,
               'K_2': _MINI_BASE + 4, 'K_4': _MINI_BASE + 5,
               'K_127': _MINI_BASE + 6}
_MINI_WORK = _MINI_BASE + 8
_MINI_CAP = 256


class _MarcoMinimo:
    def __init__(self, base=_MINI_WORK, cap=_MINI_CAP):
        self.W0 = base
        self.cap = cap
        self._sp = 0

    def c(self, nombre):
        return _MINI_CONST[nombre]

    @contextmanager
    def reserva(self, b, n):
        inicio = self._sp
        assert inicio + n <= self.cap, 'desborde de trabajo en MarcoMinimo'
        celdas = [self.W0 + inicio + i for i in range(n)]
        self._sp = inicio + n
        for celda in celdas:
            b.clear(celda)
        try:
            yield celdas
        finally:
            for celda in celdas:
                b.clear(celda)
            self._sp = inicio


_MARCO_MIN = _MarcoMinimo()
# Tabla de composicion por ranura en la region lineal (bloque nuevo en
# preparar_layout_estandar): indice = (slot*3 + canal)*256 + fondo.
TRANS_TABLA_N = K * 3 * 256
# Bloque lineal propio entre OCG (hasta 142 100) y CONT (desde 159 500):
# corredor 142 150, datos 142 158..154 445 y celdas de trabajo del
# corredor 142 148..142 152 (todas dentro de _TRANS_LO.._TRANS_HI).
TRANS_TABLA_CORR = 142_150
TRANS_TABLA_GAP = 8
TRANS_TABLA_BASE = TRANS_TABLA_CORR + TRANS_TABLA_GAP + TRANS_TABLA_N - 1
_TRANS_LO, _TRANS_HI = 142_110, 159_200
assert TRANS_TABLA_BASE - TRANS_TABLA_N + 1 > TRANS_TABLA_CORR + 2
assert TRANS_TABLA_CORR - 2 >= _TRANS_LO
assert TRANS_TABLA_BASE < _TRANS_HI
assert _TRANS_LO > 142_100
assert _TRANS_HI < 159_500
# ---------------------------------------------------------------------------
# Transparencia general (v0.19): tablas lineales de ranuras, grupos y pila
# RGBA por pixel.  Viven en el hueco lineal 154446..159199 (ya dentro del
# bloque _TRANS_LO.._TRANS_HI), sin gastar cinta en buffers W*H*niveles.
# ---------------------------------------------------------------------------
# Registro por ranura (K=16, 16 celdas): [SR,SG,SB,ALFA,MODO,SMASK,SMVAL,
# GRUPO,PROF, ...].  El elemento logico i esta en base-i (idioma indice).
TRANS_REC_STRIDE = 16
TRANS_REC_N = K * TRANS_REC_STRIDE
TRANS_REC_BASE = 158_900
TRANS_REC_CORR = TRANS_REC_BASE - TRANS_REC_N + 1 - 8
# Tabla de nodos de grupo de transparencia (48 nodos x 16 celdas):
# [PADRE,PROF,ISOLADO,KNOCKOUT,ALFA,MODO,SMASK,SMVAL,SMASKDESC,CS,...]
GRP_MAX = 48
GRP_STRIDE = 16
GRP_TABLA_N = GRP_MAX * GRP_STRIDE
GRP_TABLA_BASE = 158_500
GRP_TABLA_CORR = GRP_TABLA_BASE - GRP_TABLA_N + 1 - 8
# Pila de grupos activos por pixel (17 niveles x 8 celdas):
# [R',G',B',A' del padre guardado, id de nodo en el nivel, ...]
PIX_STACK_MAX = FORM_MAX_DEPTH + 1
PIX_STACK_STRIDE = 8
PIX_STACK_N = PIX_STACK_MAX * PIX_STACK_STRIDE
PIX_STACK_BASE = 157_500
PIX_STACK_CORR = PIX_STACK_BASE - PIX_STACK_N + 1 - 8
assert PIX_STACK_CORR - 4 > TRANS_TABLA_BASE
assert PIX_STACK_BASE + 2 < GRP_TABLA_CORR
assert GRP_TABLA_BASE + 2 < TRANS_REC_CORR
assert TRANS_REC_BASE + 2 < _TRANS_HI
assert TRANS_REC_CORR - 4 > PIX_STACK_BASE
# Campos del registro de ranura y del nodo de grupo (offsets logicos).
REC_SR, REC_SG, REC_SB, REC_ALFA, REC_MODO = 0, 1, 2, 3, 4
REC_SMASK, REC_SMVAL, REC_GRUPO, REC_PROF = 5, 6, 7, 8
# Capas del pintor (grupos de transparencia y máscaras suaves), una por nivel de
# formulario: qué hacer al cerrarlo (0 nada, 1 componer el grupo, 2 convertirlo
# en máscara) y, para las máscaras, tipo y color de fondo.
CAPA_TIPO_BASE = 3300
CAPA_DATOS_BASE = GRP_TABLA_BASE - GRP_TABLA_N + 8
CAPA_BASE = 3350        # planos que había al entrar en este q
CAPA_PEND = 3351        # capa pedida: se abre al empezar la vuelta siguiente
HONDOS_MAX = 4096       # formularios que pueden pasar del tope en una página
DO_PEND = 3352          # 1 `Do` aplazado a la vuelta siguiente, 2 el /G de un gs
CAPA_NPL = 3353         # planos que caben
PLANOS_HOLGURA = 6      # con menos libres, una máscara aparta la de fuera
SOMBRA, SOMBRA_TRAZA, SOMBRA_REC = 3354, 3355, 3356     # ver pintar_pendiente
# Celdas del runtime de color/transparencia que no viven en la arena del
# parser (se inyectan en pars.c sobre el hueco estatico 8746..<9000).
_EXTRA_PARSER_BASE = 8746
_EXTRA_PARSER_CELLS = (
    ['RT_CS_DESC', 'RT_F5', 'RT_F6', 'RT_F7', 'RT_F8', 'RT_T4',
       'RT_SMVAL', 'RT_SMPOS', 'RT_SMT', 'RT_MR', 'RT_MG', 'RT_MB',
       'RT_Q0', 'RT_Q1', 'RT_Q2', 'RT_Q3']
)
assert _EXTRA_PARSER_BASE + len(_EXTRA_PARSER_CELLS) < 9000, (
    _EXTRA_PARSER_BASE + len(_EXTRA_PARSER_CELLS))

# Celdas extra del runtime de transparencia/SMask en el hueco estatico
# libre 10100.. (por debajo de LINEAL_LOG y sin solape con otros modulos).
_EXTRA_PARSER2_BASE = 9650
_EXTRA_PARSER_CELLS2 = [
    'RT_CA_SET', 'RT_CA2_SET', 'RT_BM_SET', 'RT_SM_SET', 'RT_SM_NONE',
    'RT_SM_OFF', 'RT_SM_LEN', 'RT_SM_SRC', 'RT_SM_OBJ', 'RT_SM_DPOS',
    'RT_SM_ANY', 'RT_SM_CUR', 'RT_SM_W', 'RT_SM_CAP',
    'RT_SM_T0', 'RT_SM_T1', 'RT_SM_T2', 'RT_SM_T3', 'RT_SM_T4',
    'RT_SM_T5', 'RT_SM_T6', 'RT_SM_T7', 'RT_SM_T8', 'RT_SM_T9',
    'RT_SM_T10', 'RT_SM_T11', 'RT_SM_T12', 'RT_SM_T13', 'RT_SM_T14',
    'RT_SM_T15', 'RT_SM_T16', 'RT_SM_T17', 'RT_SM_T18', 'RT_SM_T19',
    'RT_SM_GO', 'RT_SM_FLAG', 'RT_SM_FLAG2', 'RT_SM_OUTER', 'RT_SM_DEC',
    # ExtGState completo (v0.19): LW, LC, LJ, ML, RI, OP/op/OPM, AIS, TK,
    # FL, SA, D (patrón y fase), Font.
    'RT_LW_SET', 'RT_LW_S', 'RT_LW_M', 'RT_LW_8',
    'RT_LC_SET', 'RT_LC_V',
    'RT_LJ_SET', 'RT_LJ_V',
    'RT_ML_SET', 'RT_ML_S', 'RT_ML_M',
    'RT_RI_SET', 'RT_RI_V',
    'RT_OP_SET', 'RT_OP_V',
    'RT_OPF_SET', 'RT_OPF_V',
    'RT_OPM_SET', 'RT_OPM_V',
    'RT_AIS_SET', 'RT_AIS_V',
    'RT_TK_SET', 'RT_TK_V',
    'RT_FL_SET', 'RT_FL_S', 'RT_FL_M',
    'RT_SA_SET', 'RT_SA_V',
    'RT_D_SET', 'RT_D_POS',
    'RT_FONT_SET', 'RT_FONT_OBJ', 'RT_FONT_SS',
    'RT_FONT_SM', 'RT_XF0', 'RT_XF1', 'RT_XF2', 'RT_XF3',
    'RT_SM_DESC', 'SM_POS', 'SM_FOUND', 'SM_VALID', 'SM_TYPE', 'SM_NCOMP',
    'SM_NH', 'SM_NL', 'SM_S', 'SM_M', 'SM_V', 'SM_OK', 'SM_FPOS',
    'SM_FKIND', 'SM_FOK', 'SM_C', 'SM_T0', 'SM_T1', 'SM_T2', 'SM_T3',
    'SM_T4', 'SM_T5', 'SM_T6', 'SM_T7', 'SM_T8', 'SM_DESC_N', 'SM_NUM',
    'SM_MORE', 'SM_C16', 'SM_HAVE', 'SM_COND', 'SM_COND2', 'SM_COND3',
    'SM_FOUND2', 'SM_POSOK', 'SM_SLASH', 'SM_CONDC', 'SM_OUTERPOS',
]
assert _EXTRA_PARSER2_BASE + len(_EXTRA_PARSER_CELLS2) <= 10200, (
    _EXTRA_PARSER2_BASE + len(_EXTRA_PARSER_CELLS2))
assert _EXTRA_PARSER2_BASE + len(_EXTRA_PARSER_CELLS2) < LINEAL_LOG




# ---------------------------------------------------------------------------
# v0.14: estado estático de Form XObjects y caché (2600..2799, libre entre
# GSTATE, la tira decimal 2568..2599 y los temporales de tmp() en 1048..1799).
# ---------------------------------------------------------------------------
# Cabecera opcional de tres campos "LADO PAGINA LEN\n" (la antigua de dos
# campos sigue valiendo; LEN = bytes del PDF; sin LEN, pdfparse mide el PDF).
# Celdas estáticas propias en el hueco libre 8500..8504, por debajo de
# LINEAL_LOG = 12 000 y separadas de I_* (8300..<8433) y de color/ranuras.
LENPDF = 8500
HCAMPO, HA, HB, HB2 = 8501, 8502, 8503, 8504
TX_CMT = 8505          # lexer de contenido BF: dentro de comentario %...
# 8506 libre tras TX_CMT (antes ocupaba 8505; separado al fusionar con
# el lexer de comentarios %... para no compartir celda).
TX_CLIP_ACTIVO = 8506   # clip de texto activo durante el render de /AP

# ---------------------------------------------------------------------------
# Fuentes PDF embebidas (fuentes_runtime.py): estado estatico de la fuente
# seleccionada en Tf y su bbox normalizado Q8.8 en mil-esimas de em. Celdas
# en el hueco libre 8600..8614 (por debajo de ARENA_LOG; I_* acaba en 8433).
# ---------------------------------------------------------------------------
# Reubicadas en 8840..8854 (color/transparencia ocupan 8600..8745,
# _EXTRA_PARSER 8746..8825 y MODO_RANGO/CMD_* 8830..8839; el trabajo de
# fuentes va en 8856..8920). Antes 8600 chocaba con CS_FILL_DESC/TRANS_W.
FR_BASE = 8840
(FR_ACTIVA, FR_TIPO, FR_CODE2, FR_HI_PEND, FR_HI_BYTE, FR_NO_DRAW,
 FR_DW, FR_X0_S, FR_X0_M, FR_Y0_S, FR_Y0_M, FR_X1_S, FR_X1_M, FR_Y1_S,
 FR_Y1_M) = [FR_BASE + i for i in range(15)]
assert FR_BASE + 15 < ARENA_LOG
assert FR_BASE > MODO_RANGO + 9

F_DEPTH = 2600
F_CUR_RES = 2601
F_CUR_OFF = 2602
F_CUR_OBJ = 2603
F_CAP_ACT = 2604
F_CAP_OK = 2605
F_CAP_LEN = 2606
F_HIT = 2607
F_NEWDEPTH = 2608
F_CAP_MAXCELL = 2609
F_TMP = [2610 + i for i in range(16)]
F_KEY = [2626 + i for i in range(6)]
F_SLOT_BASE = 2640
F_SLOT_STRIDE = 16
F_SLOT_MAX = FORM_MAX_DEPTH
FS_POS, FS_REM, FS_RES, FS_OFF, FS_OBJ = 0, 1, 2, 3, 4
FS_CAP_ACT, FS_CAP_OK, FS_CAP_LEN = 5, 6, 7
FS_PISO = 14
FS_TROZO = 15
FS_GRUPO_S, FS_GRUPO_I, FS_GRUPO_K, FS_GRUPO_CS = 10, 11, 12, 13
F_KEY_STACK = 2900
F_AUX = [3056 + i for i in range(16)]
# Estado OCG (pila/oculto/nivel) guardado por nivel de Form: 16 niveles x
# 3 celdas en 3000..3047 (antes de STG_BASE=3400).
F_OCG_BASE = 3000
F_OCG_STRIDE = 3
F_OCG_STATE = [F_OCG_BASE + i for i in range(FORM_MAX_DEPTH * F_OCG_STRIDE)]
# Grupo de transparencia activo por nivel de Form (1..FORM_MAX_DEPTH):
# [S, I, K, CS] en 3080..3143.
F_GRUPO_BASE = 3230
F_GRUPO_STRIDE = 4
F_GRUPO_STATE = [F_GRUPO_BASE + i for i in range((FORM_MAX_DEPTH + 1) * F_GRUPO_STRIDE)]
assert F_GRUPO_STATE[-1] < 3400, "F_GRUPO_STATE pisa STG_BASE"
# ---------------------------------------------------------------------------
# Estado de remates (J), guiones (d) y ruta rapida de puntos: hueco estatico
# libre 2824..3199 (entre F_OCG_STATE y STG_BASE=3400).  Los guiones se
# acumulan en tiras decimales d=16, f=12 (resolucion 1e-12) para conservar
# periodos subpixel; la cobertura media se reduce a un alfa 0..255.
# ---------------------------------------------------------------------------
AUX2 = 30_200_000
LCAP = AUX2
DA_EN = AUX2 + 3            # dentro de un array: ver `dash_termina_num`
DA_TMP0, DA_TMP1, DA_TMP2, DA_TMP3 = (AUX2 + 7, AUX2 + 8, AUX2 + 9,
                                      AUX2 + 10)
FB_OK, C1001 = AUX2 + 17, AUX2 + 18
SCWAIT = AUX2 + 19
# ---------------------------------------------------------------------------
# Modelo gráfico extendido (v0.19, ISO 32000 8.4): parámetros de línea,
# render intent, overprint/flags, guiones visibles con fase y pila para q/Q.
# Vive en el hueco estático libre 10200..10999 (entre las RT_* de 10100 y el
# marco mínimo de color 11000), por debajo de LINEAL_LOG=12000.
# ---------------------------------------------------------------------------
GSX_BASE = 10200
GX_CONST_MUL = 11266     # 11266..11278: 625/16 = 39.0625 (Q8.8 mag/256 -> D)
GX_CONST_001 = 10247     # 10247..10259: 0.01 (centésimas -> D)
assert _EXTRA_PARSER2_BASE + len(_EXTRA_PARSER_CELLS2) <= GSX_BASE
assert GX_CONST_001 + D_SPAN <= GSX_BASE + 60
assert GX_CONST_MUL + D_SPAN <= 11300
assert 10184 >= GSX_BASE - 16
(GX_LJ, GX_ML, GX_FLAT, GX_RI, GX_OP, GX_OPF, GX_OPM, GX_AIS,
 GX_TK, GX_FL, GX_SA) = [GSX_BASE + i for i in range(11)]
# Temporales escalares del emisor (no usar tmp()/ptmp() para no engordar el
# layout compacto con decenas de celdas nuevas).
GX_TMP = [GSX_BASE + 26 + i for i in range(20)]      # 10226..10245
# Tiras decimales D (d=D_D=12,f=D_F=4): patrón de guiones en usuario, fase,
# y temporales de conversión a píxeles.
GX_T0 = GSX_BASE + 153                               # 10353..10365
GX_T1 = GSX_BASE + 166                               # 10366..10378
GX_T2 = GSX_BASE + 179                               # 10379..10391
assert GX_T2 + D_SPAN <= 10392
GX_STACK_BASE = 10392
GX_STACK_STRIDE = 11
GX_STACK_MAX = GX_PILA_MAX
GX_STACK_SRC = ([GX_LJ, GX_ML, GX_FLAT, GX_RI, GX_OP, GX_OPF, GX_OPM,
                 GX_AIS, GX_TK, GX_FL, GX_SA])
assert len(GX_STACK_SRC) == GX_STACK_STRIDE
assert GX_STACK_BASE + GX_STACK_STRIDE * GX_STACK_MAX <= 11000
assert GSX_BASE > 10199
# Celdas de trabajo del trazo denso general (geometría, vértices y cursor de
# guiones).  Viven en el hueco estático libre 11300..<12000, por encima del
# marco mínimo de color (11000..11264) y por debajo de LINEAL_LOG=12000.
GXS_BASE = 11300
GXS_MAX = 680
# Bloques fijos para banderas de gs y selección de color de texto (sin
# consumir temporales tmp(), cuyo cupo antes de GSTATE_BASE está lleno).
GX_GSF_BASE = GXS_BASE + 380       # 11680..11699 (20 celdas)
GX_TX_BASE = GXS_BASE + 410        # 11710..11725 (16 celdas)
assert GX_GSF_BASE + 20 <= GX_TX_BASE
assert GX_TX_BASE + 16 <= GXS_BASE + 500
assert GXS_BASE + GXS_MAX < LINEAL_LOG
# Caché BF de listas de rectángulos en la región lineal (>= LINEAL_LOG).
FORM_CACHE_SLOTS = 4
FORM_CACHE_CAP = 512
# Buffer de captura en región lineal, guardado al revés (elemento i en
# FORM_CAP_BASE - i) para que emitir_guardar_lista lo lea con indice.py.
# La caché ocupa LINEAL_LOG..~LINEAL_LOG+4420 y la captura ~LINEAL_LOG+4551..
# LINEAL_LOG+6000; el corredor del contenido empieza en LINEAL_LOG+250 000.
FORM_CAP_CORR = LINEAL_LOG + 5_000
FORM_CAP_BASE = LINEAL_LOG + 6_000
FORM_CAP_MAX = 64

EF_BEFORE, EF_REMAIN, EF_STARTED, EF_Q, EF_R, EF_D = 0, 1, 2, 3, 4, 5
EF_RSTEP, EF_QSTEP, EF_DIR, EF_REM = 6, 7, 8, 9
EF_N = 10
STG_BASE = 3400
PATH_BASE = STG_BASE + MAXE * EF_N
STATE_BASE = PATH_BASE + MAXP * MAXE * EF_N
P_RULE = [STATE_BASE + i for i in range(MAXP)]
P_ANY = SLOT_BASE + P_COVER  # prestamo de ranura 0, offset 19 (sin uso)
P_PAR = [STATE_BASE + MAXP + i for i in range(MAXP)]
P_WIND = [STATE_BASE + 2 * MAXP + i for i in range(MAXP)]
P_COV = [STATE_BASE + 3 * MAXP + i for i in range(MAXP)]
P_PROW = [STATE_BASE + 4 * MAXP + i for i in range(MAXP)]
SC = STATE_BASE + 5 * MAXP
NPATH, HADNUM, CMD, FWAIT = SC, SC + 1, SC + 2, SC + 3
PATHACT, PATHNEWTYPE = SC + 4, SC + 5
CUR_IMG_X, CUR_IMG_Y, SUB_IMG_X, SUB_IMG_Y = SC + 6, SC + 7, SC + 8, SC + 9
NEW_IMG_X, NEW_IMG_Y = SC + 10, SC + 11
PEND_X0, PEND_Y0, PEND_X1, PEND_Y1 = SC + 12, SC + 13, SC + 14, SC + 15
ADD_PEND, PEND_IMP = SC + 16, SC + 17
NEWX_S, NEWX_M, NEWY_S, NEWY_M = SC + 18, SC + 19, SC + 20, SC + 21
FX0_S, FX0_M, FX1_S, FX1_M = SC + 22, SC + 23, SC + 24, SC + 25
PAINTMODE, STROKE_I = SC + 26, SC + 27
CMD_N = STATE_BASE + 5 * MAXP + 28
PT = CMD_N
PT2 = CMD_N + 1
# PTMP vive en un hueco mapeable propio (70000..71199) para no pisar
# TXS/P_WORK/TQG/TXT (4085..5283 los solapaba).  El rango viejo se sigue
# limpiando al iniciar la pagina.
LTMP_BASE = 70_000
PTMP_BASE = LTMP_BASE
PTMP_END = LTMP_BASE + 1200
_PTMP_LEGACY_END = CMD_N + 1200
assert PTMP_END <= 71_200


def stg(e, f):
    return STG_BASE + e * EF_N + f


def efld(p, e, f):
    return PATH_BASE + (p * MAXE + e) * EF_N + f


def cpfld(v, e, f):
    """Campo f de la arista e de la version v de clip-path."""
    return CP_PATH_BASE + (v * MAXE + e) * EF_N + f


def print_rgb(b, r, g, bl):
    b.out_cell(r)
    b.out_cell(g)
    b.out_cell(bl)


def lt_parser(b, a, bval, out):
    b.lt(a, bval, out, PLT0, PLT1, PLT2, scratch=PLT3)


def lt_local(b, a, bval, out):
    b.lt(a, bval, out, RLT0, RLT1, RLT2, scratch=RLT3)


def _lut_tinte_desde_pdf(tint, alt='DeviceRGB', nent=1, resolver=None):
    """Muestrea un tintTransform PDF (FunctionType 0/2/3/4) en 256 pasos RGB.

    Aproximacion 1D documentada: para DeviceN de varias tintas se evalua la
    funcion con el mismo valor en las `nent` entradas y se usa el resultado
    alternativo (DeviceGray/DeviceRGB/DeviceCMYK).  Si la funcion no se puede
    evaluar (p. ej. Type 4 enorme), degrada a una rampa gris 255*(1-t).
    """
    alt = str(alt).lstrip('/') if not isinstance(alt, (list, tuple)) else 'DeviceRGB'
    if alt not in ('DeviceGray', 'DeviceRGB', 'DeviceCMYK'):
        alt = 'DeviceRGB'
    if isinstance(tint, (list, tuple)) and len(tint) >= 256:
        try:
            return [tuple(int(c) & 255 for c in col[:3]) for col in tint]
        except Exception:
            pass
    if callable(tint):
        lut = []
        for i in range(256):
            t = i / 255.0
            try:
                v = tint(t)
                if isinstance(v, (int, float)):
                    v = [v]
                lut.append(_color_bytes_de_salida(v, alt))
            except Exception:
                g = int(round(255.0 * (1.0 - t)))
                lut.append((g, g, g))
        return lut
    try:
        fn = FuncionPDF(tint, resolver)
        lut = []
        for i in range(256):
            t = i / 255.0
            vals = fn.evaluar([t] * max(1, int(nent)))
            lut.append(_color_bytes_de_salida(vals, alt))
        return lut
    except Exception:
        return [(int(round(255.0 * (1.0 - i / 255.0)),) * 3)
                for i in range(256)]


def _preparar_color_spaces(descs, resolver=None):
    """Normaliza `config['color_spaces']` (descriptores PDF -> espacios reales).

    Acepta las formas historicas (`['Separation', tinta, 'DeviceRGB', lut]`
    y `['Separation', tinta, alt, tint]`, `['DeviceN', nombres, alt, tint]`,
    `['ICCBased','/N',n]`, `['CalGray', params]`, `['CalRGB', params]`,
    `['Lab', params]`, `['Pattern']`) y las enriquecidas por
    `ResolvedorRecursos` (ICCBased con bytes ICC + /Alternate, Cal* con
    parametros resueltos, Indexed con base compuesta, DeviceN multidim).
    Las tintas 1D conservan la forma `[cab, tintas, alt, lut256]` que usan
    los emisores/lectores existentes; el resto se convierte a
    `color_pdf.EspacioColor` listo para `RegistroEspacios` y los planes BF.
    """
    import color_pdf as cp
    out = {}
    for nombre, desc in (descs or {}).items():
        try:
            if isinstance(desc, cp.EspacioColor):
                out[nombre] = desc
                continue
            if isinstance(desc, (list, tuple)) and desc:
                cab = str(desc[0]).lstrip('/')
                if cab in ('Separation', 'DeviceN'):
                    tintas = desc[1]
                    if cab == 'Separation':
                        nent = 1
                    else:
                        if isinstance(tintas, (list, tuple)):
                            nent = max(1, len(tintas))
                        elif isinstance(tintas, str) and tintas:
                            nent = 1
                        else:
                            nent = 1
                    alt_raw = desc[2] if len(desc) > 2 else 'DeviceRGB'
                    if isinstance(alt_raw, (list, tuple)) and alt_raw:
                        alt_nombre = str(alt_raw[0]).lstrip('/')
                    elif isinstance(alt_raw, str):
                        alt_nombre = alt_raw.lstrip('/')
                    else:
                        alt_nombre = 'DeviceRGB'
                    if alt_nombre not in ('DeviceGray', 'DeviceRGB',
                                          'DeviceCMYK'):
                        alt_nombre = 'DeviceRGB'
                    if nent <= 1 or (cab == 'DeviceN' and isinstance(
                            tintas, (list, tuple)) and tintas and all(
                            str(n).lstrip('/') in ('All', 'None')
                            for n in tintas)):
                        toldes = desc[3] if len(desc) > 3 else None
                        if isinstance(toldes, (list, tuple)) and \
                                len(toldes) >= 256:
                            lut = [tuple(int(c) & 255 for c in col[:3])
                                   for col in toldes[:256]]
                        elif callable(toldes):
                            lut = [tuple(c[:3]) for c in ca.lut_tinta(toldes)]
                        elif isinstance(toldes, cp.LUTMultidimensional):
                            lut = [toldes.resolver_bytes([i])
                                   for i in range(256)]
                        else:
                            try:
                                esp_t = cp.espacio_desde_recurso(desc,
                                                                 resolver=resolver)
                                if getattr(esp_t, 'lut', None) is not None:
                                    lut = esp_t.lut
                                else:
                                    lut = _lut_tinte_desde_pdf(
                                        toldes, alt_nombre, 1, resolver)
                            except Exception:
                                lut = _lut_tinte_desde_pdf(
                                    toldes, alt_nombre, 1, resolver)
                        out[nombre] = [cab, tintas, alt_raw, lut]
                    else:
                        esp = cp.espacio_desde_recurso(desc, resolver=resolver)
                        out[nombre] = esp
                elif cab == 'ICCBased':
                    # Conserva la forma historica si no hay perfil real ni
                    # alternativa interesante para no romper inspecciones
                    # de config; RegistroEspacios convierte ambas.
                    if len(desc) >= 4 or isinstance(desc[1], (bytes,
                                                              bytearray, dict)):
                        out[nombre] = cp.espacio_desde_recurso(
                            desc, resolver=resolver)
                    else:
                        n = 3
                        try:
                            n = int(desc[2])
                        except (TypeError, ValueError):
                            n = 3
                        out[nombre] = ['ICCBased', '/N', n]
                elif cab in ('CalGray', 'CalRGB', 'Lab'):
                    params = desc[1] if len(desc) > 1 and isinstance(
                        desc[1], dict) else {}
                    out[nombre] = [cab, params]
                elif cab in ('Pattern', 'P'):
                    if len(desc) > 1:
                        out[nombre] = ['Pattern', desc[1]]
                    else:
                        out[nombre] = ['Pattern']
                else:
                    out[nombre] = desc
            else:
                out[nombre] = desc
        except Exception:
            # Degradacion limpia: intenta conservar el descriptor tal cual
            # (RegistroEspacios/espacio_desde_lista volvera a intentarlo).
            try:
                out[nombre] = desc
            except Exception:
                continue
    return out


def crear_caches_persistentes(formas=None, glifos=None, recursos=None,
                              paginas=None, flujos=None, claves=None,
                              capacidad_glifos=256, capacidad_recursos=256,
                              capacidad_paginas=64, max_bytes_flujos=8 << 20,
                              max_bytes_glifos=None):
    """Crea el juego de cachés persistentes entre páginas de una sesión.

    Devuelve un dict con ``formas`` (``CacheFormasPython``), ``glifos``
    (``texto.CacheGlifos`` LRU por fuente/gid/ppem/subx/suby), ``recursos``
    (``CacheRecursos``), ``paginas`` (``CachePaginas``), ``flujos``
    (``CacheFlujos``) y ``claves`` (``CacheClaves``).  ``construir`` lo crea
    una sola vez antes del bucle de páginas y lo deja en ``b.caches``; los
    objetos son los mismos en todas las páginas (scroll/zoom reutilizan
    glifos, recursos de la cenefa, página parseada y streams ya inflados).
    """
    d = {
        'formas': (formas if formas is not None else fo.CacheFormasPython(
            n_slots=FORM_CACHE_SLOTS, cap=FORM_CACHE_CAP, politica='lru')),
        'glifos': (glifos if glifos is not None else texto.CacheGlifos(
            ranuras=capacidad_glifos, max_bytes=max_bytes_glifos,
            persistente=True)),
        'recursos': (recursos if recursos is not None else
                     _cp_cache.CacheRecursos(capacidad=capacidad_recursos)),
        'paginas': (paginas if paginas is not None else
                    _cp_cache.CachePaginas(capacidad=capacidad_paginas)),
        'flujos': (flujos if flujos is not None else
                   _cp_cache.CacheFlujos(max_bytes=max_bytes_flujos)),
        'claves': (claves if claves is not None else _cp_cache.CacheClaves()),
    }
    return d


def estadisticas_caches(caches):
    """Resumen serializable de los contadores de las cachés persistentes."""
    if not isinstance(caches, dict):
        return {}
    out = {}
    for nombre in ('formas', 'glifos', 'recursos', 'paginas', 'flujos'):
        obj = caches.get(nombre)
        if obj is None:
            continue
        if hasattr(obj, 'estadisticas'):
            out[nombre] = obj.estadisticas()
        else:
            out[nombre] = {'aciertos': getattr(obj, 'aciertos', 0),
                           'fallos': getattr(obj, 'fallos', 0)}
    return out


def _emitir_parseo_ccitt(b, pars, ic, T, PLT0, PLT1):
    """Lee /DecodeParms de CCITTFaxDecode en runtime.

    Deja en celdas del parser: I_CCK0/I_CCKP/I_CCKN (categoría de /K,
    por defecto K=0 = G3 1-D), I_CCCOLS e I_CCROWS (0 = no explícito:
    el llamador usa Width/Height), I_CCBIS1, I_CCEBA e I_CCEOL (0/1), e
    I_CCKVAL/I_CCNEG como temporales.  Acepta el diccionario
    /DecodeParms << ... >> (o el primer diccionario de un array); con
    /DecodeParms ausente quedan los valores por defecto del ISO 32000.
    """
    pars.poner('I_CCK0', 1)
    for n in ('I_CCKP', 'I_CCKN', 'I_CCCOLS', 'I_CCROWS',
              'I_CCBIS1', 'I_CCEBA', 'I_CCEOL', 'I_CCKVAL',
              'I_CCNEG'):
        pars.poner(n, 0)
    pars.scan_key('I_OFF', b'/DecodeParms', b'stream', 'I_PDPOS',
                  'I_FOUND')

    def lee_signo():
        pars.poner('I_CCNEG', 0)
        pars.saltar_ws('I_POS')
        pars.menor('I_POS', 'LEN', 'I_F1')

        def mira():
            pars.leer_pdf('I_POS', 'I_C')
            b.eq_char(ic('I_C'), 45, T[20], PLT0, PLT1)

            def negativo():
                b.add(ic('I_POS'), 1)
                pars.poner('I_CCNEG', 1)

            b.if_(T[20], negativo)
            b.eq_char(ic('I_C'), 43, T[20], PLT0, PLT1)

            def positivo():
                b.add(ic('I_POS'), 1)

            b.if_(T[20], positivo)

        b.if_(ic('I_F1'), mira)

    def lee_bool(destino):
        pars.saltar_ws('I_POS')
        pars.menor('I_POS', 'LEN', 'I_F1')

        def mira():
            pars.leer_pdf('I_POS', 'I_C')
            b.eq_char(ic('I_C'), 116, T[20], PLT0, PLT1)  # 't'

            def verdadero():
                pars.poner(destino, 1)
                b.add(ic('I_POS'), 1)

            b.if_(T[20], verdadero)
            b.eq_char(ic('I_C'), 49, T[20], PLT0, PLT1)   # '1'
            b.if_(T[20], verdadero)
            b.eq_char(ic('I_C'), 102, T[20], PLT0, PLT1)  # 'f'

            def falso():
                b.add(ic('I_POS'), 1)

            b.if_(T[20], falso)
            b.eq_char(ic('I_C'), 48, T[20], PLT0, PLT1)   # '0'
            b.if_(T[20], falso)

        b.if_(ic('I_F1'), mira)

    def con_dp():
        # /K (con signo): -1 G4, 0 G3 1-D, >0 G3 2-D.
        pars.scan_key('I_PDPOS', b'/K', b'>>', 'I_POS', 'I_F1')

        def lee_k():
            lee_signo()
            pars.leer_entero('I_POS', 'I_CCKVAL', 'I_F2',
                             decimales=False)

            def con_valor():
                pars.poner('I_CCK0', 0)
                pars.poner('I_CCKP', 0)
                pars.poner('I_CCKN', 0)
                pars.igual('I_CCKVAL', 0, 'I_F3')

                def cero_k():
                    pars.poner('I_CCK0', 1)

                def no_cero_k():
                    def pos_k():
                        pars.poner('I_CCKP', 1)

                    def neg_k():
                        pars.poner('I_CCKN', 1)

                    pars.es_cero('I_CCNEG', 'I_F3')
                    pars.si('I_F3', pos_k)
                    pars.si('I_CCNEG', neg_k)

                pars.si('I_F3', cero_k)
                pars.si_cero('I_F3', no_cero_k)

            pars.si('I_F2', con_valor)

        pars.si('I_F1', lee_k)
        # /Columns (magnitud; 0 = usar Width)
        pars.scan_key('I_PDPOS', b'/Columns', b'>>', 'I_POS', 'I_F1')

        def lee_cols():
            lee_signo()
            pars.leer_entero('I_POS', 'I_CCCOLS', 'I_F2',
                             decimales=False)
            def niega():
                pars.poner('I_CCCOLS', 0)
            pars.si('I_CCNEG', niega)

        pars.si('I_F1', lee_cols)
        # /Rows (magnitud; 0 = usar Height)
        pars.scan_key('I_PDPOS', b'/Rows', b'>>', 'I_POS', 'I_F1')

        def lee_rows():
            lee_signo()
            pars.leer_entero('I_POS', 'I_CCROWS', 'I_F2',
                             decimales=False)
            def niega():
                pars.poner('I_CCROWS', 0)
            pars.si('I_CCNEG', niega)

        pars.si('I_F1', lee_rows)
        for clave, destino in ((b'/BlackIs1', 'I_CCBIS1'),
                               (b'/EncodedByteAlign', 'I_CCEBA'),
                               (b'/EndOfLine', 'I_CCEOL')):
            pars.scan_key('I_PDPOS', clave, b'>>', 'I_POS', 'I_F1')
            def lee_flag(destino=destino):
                lee_bool(destino)
            pars.si('I_F1', lee_flag)

    pars.si('I_FOUND', con_dp)


def _fuente_en_linea(b, pars, ic, del_fichero):
    """I_CCKVAL e I_CCLEN: lo que diga `del_fichero`, o los datos en línea"""
    def suyos():
        b.clear(ic('I_CCKVAL'))
        b.set(ic('I_CCKVAL'), _imgdo.LINEA_LOG - PDF_BASE)
        # de una vez solo se ve lo que cabe ahí
        pars.poner('I_CCLEN', _imgdo.LINEA_MAX)
        pars.menor('I_LEN', 'I_CCLEN', 'I_F1')
        pars.si('I_F1', lambda: pars.copiar('I_LEN', 'I_CCLEN'))
    pars.igual('I_TIPO', 1, 'I_RM')
    pars.igual('I_TIPO', 2, 'I_RUN')
    pars.si('I_RM', del_fichero)
    pars.si('I_RUN', suyos)


def _emitir_filtro_ccitt_imagen(b, pars, ic, T, PLT0, PLT1, fx_lt, riszero,
                               risnonzero):
    """Ruta de imagen /CCITTFaxDecode: decodifica entera a FAX.salida.

    Usa I_W, I_H, I_DPOS e I_LEN y lee /DecodeParms.  Deja 1 bpc empaquetado,
    I_OUTLEN octetos, e I_ERR=1 si ha salido algo.  Requiere Columns=Width (o
    ausente).
    """
    b.clear(ic('I_ERR'))

    def cuerpo():
        _emitir_parseo_ccitt(b, pars, ic, T, PLT0, PLT1)
        pars.igual('I_CCCOLS', 0, 'I_F1')
        pars.si('I_F1', lambda: pars.copiar(
            'I_W', 'I_CCCOLS'))
        pars.copiar('I_H', 'I_CCROWS')
        pars.igual_celdas('I_CCCOLS', 'I_W', 'I_F1')
        b.clear(T[21])
        b.copy(ic('I_F1'), T[21], SCRATCH)
        b.set(T[22], ccitt.MAX_COLUMNAS)
        fx_lt(T[22], ic('I_CCCOLS'), T[23])
        riszero(T[23], T[24], T[17])
        b.and_(T[21], T[24], T[25], T[17])
        # los del fichero los ha dejado `imagen_do` donde los de JBIG2
        def del_fichero():
            b.clear(ic('I_CCKVAL'))
            b.set(ic('I_CCKVAL'), JBIG2.MON - FAX.pdf)
            b.clear(ic('I_CCLEN'))
            b.copy(pin('J2FI'), ic('I_CCLEN'), SCRATCH)
        _fuente_en_linea(b, pars, ic, del_fichero)

        def llama():
            for n, src in (('IN', 'I_CCKVAL'), ('LE', 'I_CCLEN'),
                           ('CO', 'I_CCCOLS'), ('FI', 'I_CCROWS'),
                           ('K0', 'I_CCK0'), ('KP', 'I_CCKP'),
                           ('NG', 'I_CCBIS1'), ('AL', 'I_CCEBA'),
                           ('EL', 'I_CCEOL'), ('SA', 'I_OFFCUR')):
                b.clear(pin('FX' + n))
                b.copy(ic(src), pin('FX' + n), SCRATCH)
            b.clear(pin('FXMA'))
            pars.igual('I_TIPO', 2, 'I_F1')
            b.copy(ic('I_F1'), pin('FXMA'), SCRATCH)
            b.at(PINTOR_LOG)
            b.emit(PIN.trozo(FAX.corre))
            b.clear(ic('I_OUTLEN'))
            b.copy(pin('FXOT'), ic('I_OUTLEN'), SCRATCH)
            # un stream cortado o con errores deja las filas que haya
            b.is_nonzero(ic('I_OUTLEN'), ic('I_ERR'), T[17], SCRATCH)

        b.if_(T[25], llama)

    cuerpo()


def _emitir_parseo_dct_parms(b, pars, ic):
    """Lee /ColorTransform (0/1) de /DecodeParms de DCTDecode en runtime.

    Reutiliza las celdas I_CCK0/I_CCKP (exclusivas de la ruta de filtro
    de imagen): I_CCK0=1 si aparece un entero y I_CCKP su valor; por
    defecto I_CCK0=0 (el decodificador decide según componentes y APP14).
    """
    pars.poner('I_CCK0', 0)
    pars.poner('I_CCKP', 0)
    pars.scan_key('I_OFF', b'/DecodeParms', b'stream', 'I_PDPOS', 'I_FOUND')

    def con_dp():
        pars.scan_key('I_PDPOS', b'/ColorTransform', b'>>', 'I_POS',
                      'I_F1')

        def hay():
            pars.saltar_ws('I_POS')
            pars.menor('I_POS', 'LEN', 'I_F2')

            def mira():
                pars.leer_pdf('I_POS', 'I_C')
                b.eq_char(ic('I_C'), 45, pars.c['I_T4'],
                          pars.c['I_T5'], pars.c['I_T6'])
                b.if_(pars.c['I_T4'], lambda: b.add(ic('I_POS'), 1))
                b.eq_char(ic('I_C'), 43, pars.c['I_T4'],
                          pars.c['I_T5'], pars.c['I_T6'])
                b.if_(pars.c['I_T4'], lambda: b.add(ic('I_POS'), 1))
            b.if_(ic('I_F2'), mira)
            pars.leer_entero('I_POS', 'I_CCKP', 'I_F2', decimales=False)

            def marca():
                pars.poner('I_CCK0', 1)
            b.if_(ic('I_F2'), marca)
        b.if_(ic('I_F1'), hay)
    b.if_(ic('I_FOUND'), con_dp)


def _emitir_filtro_dct_imagen(b, pars, ic, T, PLT0, PLT1, fx_lt, riszero,
                              risnonzero):
    """Emite la ruta runtime de imagen /DCTDecode en el lector.

    Valida que no sea ImageMask, lee /ColorTransform de /DecodeParms y
    llama a `dct_runtime.emitir_dct_runtime` con la geometría del
    diccionario PDF (I_W/I_H/I_NCOMP/I_TOT) y el stream acotado al PDF.
    Éxito = ERR==0 y I_OUTLEN==I_TOT; entonces marca I_ERR=1 para que el
    llamador guarde la ranura de imagen.  Si falla (truncado, progresivo,
    sin DHT...) deja I_ERR=0 y la imagen se omite limpiamente.
    """
    b.clear(ic('I_ERR'))
    riszero(ic('I_MASK'), T[20], T[17])

    def cuerpo():
        _emitir_parseo_dct_parms(b, pars, ic)
        # Longitud de entrada acotada al PDF:
        # I_CCLEN = max(0, min(DPOS+LEN, LEN) - DPOS).
        pars.copiar('I_DPOS', 'I_END')
        b.copy(ic('I_LEN'), ic('I_END'), SCRATCH)
        pars.menor('LENR', 'I_END', 'LIM1')

        def clamp_end_c():
            pars.copiar('LENR', 'I_END')
        pars.si('LIM1', clamp_end_c)
        fx_lt(ic('I_DPOS'), ic('I_END'), T[16])
        riszero(T[16], T[18], T[17])
        pars.copiar('I_END', 'I_CCLEN')

        def resta_c():
            b.sub_cell(ic('I_CCLEN'), ic('I_DPOS'), T[17])

        def cero_c():
            pars.poner('I_CCLEN', 0)
        b.if_(T[16], resta_c)
        b.if_(T[18], cero_c)

        def prepara_fuente():
            def en_rango():
                pars._preparar_lectura_rango('I_DPOS')
                pars.copiar('RS_POS', 'I_CCKVAL')
                pars.copiar('RG_LEN', 'LIM1')
                pars.restar('LIM1', 'RS_POS')
                pars.menor('LIM1', 'I_CCLEN', 'I_F1')

                def clamp_r():
                    pars.copiar('LIM1', 'I_CCLEN')
                pars.si('I_F1', clamp_r)

            def clasico():
                pars.copiar('I_DPOS', 'I_CCKVAL')
            if pars.rango is None:
                clasico()
            else:
                pars._si_addr(pars.rango, en_rango)
                pars._si_cero_addr(pars.rango, clasico)
        _fuente_en_linea(b, pars, ic, prepara_fuente)

        def llama():
            Cd = dct_runtime.emitir_dct_runtime(
                b, work=DCT_WORK_LOG, src_base=PDF_BASE,
                src_off=ic('I_CCKVAL'), src_len=ic('I_CCLEN'),
                dst_base=IMG_BASE, dst_off=ic('I_OFFCUR'),
                out_len=ic('I_OUTLEN'), total=ic('I_TOT'),
                w=ic('I_W'), h=ic('I_H'), ncomp=ic('I_NCOMP'),
                ct_known=ic('I_CCK0'), ct_val=ic('I_CCKP'),
                src_menos_uno=True,
                coef_base=DCT_COEF_LOG, coef_cap=DCT_COEF_CELDAS,
                progresivo=True)
            b.clear(T[26])
            b.copy(Cd['ERR'], T[26], SCRATCH)
            riszero(T[26], T[27], T[17])
            pars.igual_celdas('I_OUTLEN', 'I_TOT', 'I_F3')
            b.and_(T[27], ic('I_F3'), T[28], T[17])

            def ok():
                pars.poner('I_ERR', 1)
            b.if_(T[28], ok)
        b.if_(T[20], llama)
    b.if_(T[20], cuerpo)



def construir(b=None, config=None):
    if b is None:
        b = BF(arena=(ARENA_LOG, ARENA_FIS), lineal=LINEAL_LOG)
    if getattr(b, 'lineal', None) is None:
        b.lineal = LINEAL_LOG
    if getattr(b, 'solo', False) and not b.regiones:
        try:
            b.regiones = regiones_logicas()
            b.mapeables = mapeables_logicos()
        except NameError:
            pass
    cfg = config or {}
    lienzo = cfg.get('lienzo')
    resolver_pdf = cfg.get('resolver')
    color_spaces_cfg = _preparar_color_spaces(cfg.get('color_spaces'),
                                              resolver_pdf)
    reg_cs = cp.RegistroEspacios(color_spaces_cfg)

    def _cs_estatico_ok(esp):
        # Los espacios que necesitan transformacion de gestion de color
        # (ICC/Cal*/Lab, DeviceN multidimensional) se resuelven en runtime
        # desde el descriptor PDF con funcion_lee; los emisores fijos
        # solo cubren Device*/Indexed/Separation 1D/Pattern con exactitud.
        if isinstance(esp, (cp.CalGray, cp.CalRGB, cp.Lab, cp.ICCBased,
                            cp.EspacioHeuristico)):
            return False
        if getattr(esp, 'lut_md', None) is not None:
            return False
        if isinstance(esp, cp.DeviceN) and getattr(esp, 'lut', None) is None:
            return False
        return True

    entradas_cs = sorted(
        (t for t in reg_cs.entradas() if _cs_estatico_ok(t[2])),
        key=lambda t: t[0])
    id_gray = reg_cs.por_hash[cp.resumen_nombre('DeviceGray')]
    id_rgb = reg_cs.por_hash[cp.resumen_nombre('DeviceRGB')]
    id_cmyk = reg_cs.por_hash[cp.resumen_nombre('DeviceCMYK')]
    ext_entradas = []
    for nombre, desc in (cfg.get('extgstates') or {}).items():
        if isinstance(desc, cp.ExtGState):
            gs = desc
        else:
            gs = cp.extgstate_desde_pdf(desc)
        ext_entradas.append((cp.hash_nombre(nombre), gs))
    ext_entradas = ext_entradas[:EXT_MAX]
    # Sombreados y patrones opcionales para los operadores sh y scn.  Se
    # pueden pasar descriptores ya construidos o diccionarios/StreamPDF del
    # PDF (construir_desde_pdf los extrae con RecursosRuntime).
    shadings_entradas = []
    for nombre, desc in (cfg.get('shadings') or {}).items():
        try:
            sh = desc if isinstance(desc, SombreadoPDF) else SombreadoPDF(
                desc, resolver_pdf)
            shadings_entradas.append((cp.hash_nombre(nombre), str(nombre), sh))
        except Exception:
            continue
    shadings_entradas = shadings_entradas[:8]
    patrones_entradas = []
    for nombre, desc in (cfg.get('patterns') or {}).items():
        try:
            pat = desc if isinstance(desc, PatronPDF) else PatronPDF(
                desc, resolver_pdf)
            patrones_entradas.append((cp.hash_nombre(nombre), str(nombre), pat))
        except Exception:
            continue
    patrones_entradas = patrones_entradas[:8]
    pintor_sh = cfg.get('pintor_sh')
    pintor_patron = cfg.get('pintor_patron')
    recursos_runtime = not bool(cfg.get('sin_recursos_runtime'))
    cache_forms = fo.CacheFormas(n_slots=FORM_CACHE_SLOTS,
                                 cap=FORM_CACHE_CAP, politica='lru',
                                 base=LINEAL_LOG, limite=1 << 24)
    # Hooks de cachés persistentes entre páginas (v0.17): se crean una sola
    # vez, fuera del bucle [ ACTIVO ], y sobreviven a todas las páginas de la
    # sesión (incluida la sesión interactiva BFSES/PAGINA/BFRANG).  La caché
    # BF de Forms ya se inicializa fuera del bucle; aquí se añaden las cachés
    # Python compartidas (glifos rasterizados, recursos/patrones/colores/
    # ExtGState, páginas parseadas, streams descomprimidos y claves).
    caches_cfg = cfg.get('caches')
    if isinstance(caches_cfg, dict):
        caches = caches_cfg
        if cfg.get('cache_glifos') is not None:
            caches['glifos'] = cfg['cache_glifos']
        if cfg.get('cache_recursos') is not None:
            caches['recursos'] = cfg['cache_recursos']
        if cfg.get('cache_paginas') is not None:
            caches['paginas'] = cfg['cache_paginas']
        if cfg.get('cache_flujos') is not None:
            caches['flujos'] = cfg['cache_flujos']
    else:
        caches = crear_caches_persistentes(
            formas=cfg.get('cache_formas'), glifos=cfg.get('cache_glifos'),
            recursos=cfg.get('cache_recursos'),
            paginas=cfg.get('cache_paginas'),
            flujos=cfg.get('cache_flujos'))
    caches['formas_bf'] = cache_forms
    try:
        b.caches = caches
        b.caches_persistentes = caches
    except Exception:
        pass
    cache_glifos = caches.get('glifos')  # referencia viva entre páginas

    b.set(C48, 48)
    b.set(C58, 58)

    b.set(LADO, 1000)
    b.set(PAGINA, 1)
    b.set(HVAL, 0)
    b.set(HTOK, 0)
    b.set(READING, 1)
    b.clear(LENPDF)
    b.clear(MODO_SES)
    b.clear(MODO_RANGO)
    b.clear(NPAG_SES)
    b.clear(QIDX)
    b.clear(REM_SES)
    b.clear(ACTIVO)
    b.clear(PRIMERA_SES)
    b.clear(PDF_TAM)
    for _c in (CMD_CH, CMD_VAL, CMD_FLAG, CMD_DIG, CMD_T, CMD_LOOP,
               CMD_NL, CMD_FLAG2, FJ_K, FJ_T, FJ_A, FJ_HAY, FJ_SP):
        b.clear(_c)
    for _i in range(MAX_SES):
        b.clear(SESION_Q_BASE + _i)

    def escribir_token():
        # SESION_Q[HTOK] = HVAL (índice pequeño, comparaciones desplegadas).
        for _i in range(MAX_SES):
            b.clear(TB1)
            b.clear(TB2)
            b.eq_char(HTOK, _i, HF3, TB1, TB2)

            def guarda(_i=_i):
                b.clear(SESION_Q_BASE + _i)
                b.copy(HVAL, SESION_Q_BASE + _i, SCRATCH)

            b.if_(HF3, guarda)
        b.clear(HVAL)
        b.add(HTOK, 1)

    def digito_cabecera():
        b.clear(D)
        b.copy(C, D, SCRATCH)
        b.sub(D, 48)
        b.clear(MUL)
        b.copy(HVAL, MUL, SCRATCH)
        b.clear(HVAL)
        b.repeat(MULC, 10, lambda: b.copy(MUL, HVAL, SCRATCH))
        b.clear(MUL)
        b.copy(D, HVAL, SCRATCH)

    def leer_cabecera():
        b.read_into(C)
        b.is_zero(C, HF1, TB1, TB2)
        b.if_(HF1, lambda: b.clear(READING))
        b.is_nonzero(C, HF2, TB1, TB2)

        def byte_real():
            b.sub(C, 1)
            b.eq_char(C, 10, HF1, TB1, TB2)
            b.eq_char(C, 32, HF2, TB3, TB4)
            b.lt(C, C48, HF3, PLT0, PLT1, PLT2, scratch=PLT3)
            b.not_(HF3, HF4, PLT4)
            b.lt(C, C58, HF5, PLT0, PLT1, PLT2, scratch=PLT3)
            b.and_(HF4, HF5, HD, PLT4)

            def fin_linea():
                escribir_token()
                b.clear(READING)

            b.if_(HF1, fin_linea)
            b.if_(HF2, escribir_token)
            b.if_(HD, digito_cabecera)

        b.if_(HF2, byte_real)

    b.while_(READING, leer_cabecera)

    # Interpreta la cola de tokens: Q0=LADO, Q1=PAGINA, Q2=LEN (clásica) o
    # Q0=0, Q1=LADO, Q2=0, Q3=TAMAÑO del PDF (se va pidiendo).
    b.clear(LADO)
    b.copy(SESION_Q_BASE, LADO, SCRATCH)
    b.clear(PAGINA)
    b.copy(SESION_Q_BASE + 1, PAGINA, SCRATCH)
    b.clear(LENPDF)
    b.copy(SESION_Q_BASE + 2, LENPDF, SCRATCH)
    b.clear(TB1)
    b.copy(SESION_Q_BASE, TB1, SCRATCH)
    b.clear(TB2)
    b.is_zero(TB1, HF3, TB2, SCRATCH)

    def activar_sesion():
        b.set(MODO_SES, 1)
        b.clear(LENPDF)
        b.clear(LADO)
        b.copy(SESION_Q_BASE + 1, LADO, SCRATCH)
        b.clear(NPAG_SES)
        b.copy(SESION_Q_BASE + 2, NPAG_SES, SCRATCH)
        b.clear(PAGINA)
        b.copy(SESION_Q_BASE + 3, PAGINA, SCRATCH)
        b.clear(QIDX)
        b.set(QIDX, 3)
        b.clear(REM_SES)
        b.copy(NPAG_SES, REM_SES, SCRATCH)
        b.clear(HF3)
        b.is_nonzero(REM_SES, HF3, PLT0, SCRATCH)
        b.if_(HF3, lambda: b.sub(REM_SES, 1))
        # NPAG == 0 => modo rangos interactivo (v0.16); Q3 es TAMAÑO.
        b.clear(MODO_RANGO)
        b.clear(HF1)
        b.is_zero(NPAG_SES, HF1, TB1, TB2)

        def es_rango():
            b.set(MODO_RANGO, 1)
            b.clear(PDF_TAM)
            b.copy(SESION_Q_BASE + 3, PDF_TAM, SCRATCH)
            b.clear(PAGINA)
            b.set(PAGINA, 1)
            b.clear(QIDX)
            b.set(QIDX, 3)
            b.clear(REM_SES)
            b.clear(LENPDF)
        b.if_(HF1, es_rango)

    b.if_(HF3, activar_sesion)

    # Saludo de sesión: el host lo usa para distinguir un lector nuevo de uno
    # antiguo que no entiende la cabecera con cola de páginas.
    b.clear(HF4)
    b.copy(MODO_SES, HF4, SCRATCH)
    b.if_(HF4, lambda: b.out_str('BFSES\n'))

    def leer_comando():
        """Lee una orden del host en modo rangos: "PAGINA n\n" o "FIN\n".
        Con "PAGINA n k t\n" solo hace falta la franja de filas k de t: ver
        `Pintor.franja`.

        Deja ACTIVO=1 y PAGINA=n tras PAGINA, o ACTIVO=0 tras FIN/EOF.
        Los bytes llegan con --mas-uno (ascii+1), como el resto de la entrada.
        """
        b.clear(ACTIVO)
        b.read_into(CMD_T)
        b.clear(CMD_DIG)
        b.copy(CMD_T, CMD_DIG, SCRATCH)
        b.clear(TB1)
        b.clear(CMD_FLAG)
        b.is_zero(CMD_DIG, CMD_FLAG, TB1, SCRATCH)      # FLAG=1 si EOF
        b.clear(CMD_FLAG2)
        b.not_(CMD_FLAG, CMD_FLAG2, TB1)                # FLAG2=1 si hay byte

        def con_primero():
            b.sub(CMD_DIG, 1)                            # ascii
            b.clear(TB1)
            b.clear(TB2)
            b.eq_char(CMD_DIG, 80, CMD_NL, TB1, TB2)     # 'P'

            def es_pagina():
                # salta "AGINA " (6 bytes, sin decodificar)
                for _ in range(6):
                    b.read_into(TB1)
                b.clear(PAGINA)
                b.set(CMD_LOOP, 1)
                for n in (FJ_A, FJ_K, FJ_T, FJ_HAY, FJ_SP):
                    b.clear(n)

                def paso():
                    b.read_into(CMD_T)
                    b.clear(CMD_DIG)
                    b.copy(CMD_T, CMD_DIG, SCRATCH)
                    b.clear(CMD_FLAG)
                    b.is_zero(CMD_DIG, CMD_FLAG, TB1, SCRATCH)

                    def eof_cmd():
                        b.clear(CMD_LOOP)
                    b.if_(CMD_FLAG, eof_cmd)
                    b.clear(CMD_FLAG)
                    b.copy(CMD_DIG, CMD_FLAG, SCRATCH)
                    b.clear(CMD_FLAG2)
                    b.is_nonzero(CMD_FLAG, CMD_FLAG2, TB1, SCRATCH)

                    def procesa_digito():
                        b.sub(CMD_DIG, 1)                # ascii
                        b.clear(TB1)
                        b.clear(TB2)
                        b.eq_char(CMD_DIG, 10, CMD_NL, TB1, TB2)
                        # Capturar "no es fin de linea" ANTES de consumir
                        # CMD_NL con if_ (si no, el \n se sumaba como digito
                        # y PAGINA quedaba en -38).
                        b.clear(CMD_FLAG)
                        b.not_(CMD_NL, CMD_FLAG, TB1)

                        def fin_linea():
                            b.clear(CMD_LOOP)
                        b.if_(CMD_NL, fin_linea)
                        b.clear(TB1)
                        b.clear(TB2)
                        b.clear(FJ_SP)
                        b.eq_char(CMD_DIG, 32, FJ_SP, TB1, TB2)

                        def otro_numero():
                            b.clear(CMD_FLAG)
                            b.clear(FJ_A)
                            b.move(FJ_K, FJ_A)
                            b.move(PAGINA, FJ_K)
                            b.set(FJ_HAY, 1)
                        b.if_(FJ_SP, otro_numero)

                        def acumula():
                            b.sub(CMD_DIG, 48)
                            b.clear(CMD_VAL)
                            for _k in range(10):
                                b.copy(PAGINA, CMD_VAL, SCRATCH)
                            b.clear(PAGINA)
                            b.copy(CMD_VAL, PAGINA, SCRATCH)
                            b.copy(CMD_DIG, PAGINA, SCRATCH)
                        b.if_(CMD_FLAG, acumula)
                    b.if_(CMD_FLAG2, procesa_digito)
                b.while_(CMD_LOOP, paso)
                b.clear(CMD_LOOP)
                b.set(ACTIVO, 1)
                b.if_(FJ_HAY, lambda: (b.move(PAGINA, FJ_T),
                                       b.move(FJ_A, PAGINA)))
            b.if_(CMD_NL, es_pagina)
        b.if_(CMD_FLAG2, con_primero)

    # La caché de Forms se inicializa una sola vez, fuera del bucle de páginas:
    # sus slots sobreviven entre páginas. El estado de página se reinicia en
    # cada vuelta.
    cache_forms.iniciar(b, limpiar_corredor=False)
    b.set(ACTIVO, 1)
    b.set(PRIMERA_SES, 1)
    b.clear(HF4)
    b.copy(MODO_RANGO, HF4, SCRATCH)
    b.if_(HF4, leer_comando)
    paginas = b.abre(ACTIVO)
    b.clear(FN_PAG)
    b.copy(PAGINA, FN_PAG, SCRATCH)

    b.set(CIEN, 100)
    _patron_bf.inicializar(b)
    b.set(DIEZ, 10)
    b.set(C26, 26)
    b.set(C2, 2)
    b.set(C5, 5)
    b.set(C20, 20)
    b.set(C48, 48)
    b.set(C58, 58)
    b.set(C1M, 1_000_000)
    b.set(C50, 50)
    b.set(P1M, 1_000_000)
    b.set(P100K, 100_000)
    b.set(P10K, 10_000)
    b.set(P1K, 1_000)
    b.set(P100, 100)
    b.set(P10, 10)
    b.set(P1, 1)
    b.set(C255, 255)
    b.set(C256, FIX)
    b.set(C127, 127)
    b.set(C100, 100)
    b.set(C32, GSTATE_MAX)
    b.set(C16, K)
    b.set(C7, 7)
    b.set(C4, 4)
    b.set(C3, 3)
    b.set(C128, 128)
    b.set(C2047, 2047)
    for i in range(33):
        b.set(CI[i], i)
    b.set(C_QBIAS, QBIAS)
    b.set(C_WBIAS, WBIAS)
    b.set(NFORMAS, 0)
    b.clear(pin('IMPEND'))
    for c in (EN_CONTENIDO, PREV, IN_NUM, NUM, N0, N1, N2, N3,
              N4, N5, FN0, FN1, FN2, FN3, FN4, FN5,
              SN0, SN1, SN2, SN3, SN4, SN5,
              CR, CG, CB, RX, RY, RW, RH, END, RNEG,
              NEG, FRAC, FVAL, FCNT,
              CURX_S, CURX_M, CURY_S, CURY_M,
              SUBX_S, SUBX_M, SUBY_S, SUBY_M,
              PATH_OPEN, PATH_HAS, RECT_PENDING, NSEG, NEDGES,
              YFLIP_M, MAXT, CRV_NARGS, CRV_GT1, CRV_GT2, CRV_GT3,
              CRV_MN, CRV_MY, CRV_NULO, CRV_COPIA, CRV_CABE,
              CP_NIVEL, CP_ACTIVO, CP_F1, CP_F2, CP_GUARDADO,
              CLIP_PIX_OK, CLIP_MASKVAL, CLIP_TMP1, CLIP_TMP2, CLIP_GS2F,
              CLIP_GENCNT, CLIP_CMPA, CLIP_CMPB, CLIP_CMPF):
        b.clear(c)
    for c in CP_RULE + CP_PAR + CP_WIND + CP_COV + CP_PROW:
        b.clear(c)
    reiniciar_clip(b)
    b.set(CRV_K96, 6)
    b.set(CRV_K384, 24)
    b.set(CRV_K1536, 96)
    b.clear(CWAIT)
    for arr in (RCX_S, RCX_M, RCY_S, RCY_M):
        for c in arr:
            b.clear(c)
    for base in (ED_START, ED_REMAIN, ED_Q, ED_R, ED_DQP, ED_DQN,
                 ED_DR, ED_CNT, ED_SLOT, ED_DIR,
                 SEG_X0S, SEG_X0M, SEG_Y0S, SEG_Y0M,
                 SEG_X1S, SEG_X1M, SEG_Y1S, SEG_Y1M, SEG_IMP):
        for i in range(32):
            b.clear(base + i)
    for c in range(STG_BASE, _PTMP_LEGACY_END):
        b.clear(c)
    for c in range(PTMP_BASE, PTMP_END):
        b.clear(c)
    for c in range(_TGR_VARS_BASE, _CRV_VT_BASE + _CRV_VT_MAX):
        b.clear(c)
    # Texto v0.14: estado de texto (matrices identidad, Th=1, fuente 0) y
    # paleta inicial con el negro en la entrada 0 (CIND=1, NCOL=1).
    for c in range(TXS, TXS + 56):
        b.clear(c)
    b.set(TX_CPAL, PAL_MAX)
    b.set(TX_CBUF, SBUF_MAX)
    b.set(TX_TH_M, _geometria.UNO)
    b.set(TX_CIND, 1 << 24)
    b.set(TX_NCOL, 1)
    for c in range(TXA_BASE, TXA_BASE + 20):
        b.clear(c)
    for c in P_ROWS + [P_COND, P_SEL1, P_SEL2]:
        b.clear(c)
    b.set(CAM_C65, 65)
    b.set(TX_CT8, 8)
    b.set(TX_CT127, 127)
    b.set(TX_CT33, 33)
    b.set(TX_CT32, 32)
    b.set(TX_C56, 56)
    b.set(TX_C65, 65)
    b.set(TX_C71, 71)
    b.set(TX_C97, 97)
    b.set(TX_C103, 103)
    b.set(CTM_A_M, FIX)
    b.set(CTM_D_M, FIX)
    for c in (CTM_A_S, CTM_B_S, CTM_B_M, CTM_C_S, CTM_C_M,
              CTM_D_S, CTM_E_S, CTM_E_M, CTM_F_S, CTM_F_M,
              GSDEPTH, PX0, PY0, PX1, PY1, SCALEX, SCALEY,
              XMAXF, YMAXF):
        b.clear(c)
    b.set(WR, 255)
    b.set(WG, 255)
    b.set(WB, 255)
    b.set(LW, 1)
    # CTM decimal identidad y grosor inicial 1 (el resto de 400..719 ya está a 0).
    digitos.poner(b, D_CTM[0], 1, d=D_D, f=D_F)
    digitos.poner(b, D_CTM[3], 1, d=D_D, f=D_F)
    digitos.poner(b, D_WIDTH, 1, d=D_D, f=D_F)
    b.set(TR, 0)
    b.set(TG, 0)
    b.set(TB, 0)
    b.clear(LCAP)
    for cc in (DA_EN, DA_TMP0, DA_TMP1, DA_TMP2, DA_TMP3, FB_OK, SCWAIT):
        b.clear(cc)
    # Estado gráfico extendido: defaults ISO 32000 8.4.
    b.set(GX_ML, 1000)          # miter limit 10.0 en centésimas
    digitos.poner(b, GX_CONST_MUL, '39.0625', d=D_D, f=D_F)
    digitos.poner(b, GX_CONST_001, '0.01', d=D_D, f=D_F)
    for cc in (GX_LJ, GX_FLAT, GX_RI, GX_OP, GX_OPF, GX_OPM, GX_AIS,
               GX_TK, GX_FL, GX_SA):
        b.clear(cc)
    for cc in GX_TMP:
        b.clear(cc)
    for ss in (GX_T0, GX_T1, GX_T2):
        for _off in range(D_SPAN):
            b.clear(ss + _off)
    # Pila de estado extendido (se sobrescribe en cada q; limpiar por claridad).
    for d in range(GX_STACK_MAX):
        base = GX_STACK_BASE + d * GX_STACK_STRIDE
        for off in range(GX_STACK_STRIDE):
            b.clear(base + off)
    b.set(C1001, LADO_MAX + 1)
    # --- inicializacion del modelo de color/transparencia/clips ---
    b.set(HC['c251'], cp.HASH_MOD)
    # sin cs, el espacio es DeviceGray: hay quien escribe `0 sc` a secas
    b.clear(CS_FILL_ID); b.add(CS_FILL_ID, id_gray)
    b.clear(CS_STROKE_ID); b.add(CS_STROKE_ID, id_gray)
    b.clear(CS_FILL_TIPO)
    b.clear(CS_STROKE_TIPO)
    b.set(CA_FILL, 255)
    b.set(CA_STROKE, 255)
    b.set(_MINI_CONST['K_255'], 255)
    b.set(_MINI_CONST['K_256'], 256)
    b.set(_MINI_CONST['K_510'], 510)
    b.set(_MINI_CONST['K_1'], 1)
    b.set(_MINI_CONST['K_2'], 2)
    b.set(_MINI_CONST['K_4'], 4)
    b.set(_MINI_CONST['K_127'], 127)
    _sm_rt.inicializar_constantes(b)
    b.clear(HAY_LUM)
    b.set(BLEND_ID, 0)
    b.clear(SMASK_ID)
    b.clear(CLIP_X0); b.clear(CLIP_Y0)
    b.set(CLIP_X1, 999999); b.set(CLIP_Y1, 999999)
    b.clear(CS_FILL_DESC); b.clear(CS_STROKE_DESC)
    b.clear(CAPA_USO)
    b.clear(CAPA_BASE)
    b.clear(CAPA_PEND)
    b.clear(DO_PEND)
    b.clear(HAY_TRANSP)
    b.clear(COV_MASK)
    for _d in range(FORM_MAX_DEPTH + 2):
        b.clear(CAPA_TIPO_BASE + _d)
    for _k in range(K):
        b.set(slot(_k, SK_ALFA), 255)
        b.clear(slot(_k, SK_BLEND))
        b.clear(slot(_k, SK_SMASK))
        b.set(slot(_k, SK_SMASK_VAL), 255)
        b.clear(SFLAG[_k])
        b.set(POW2[_k], 1 << _k)
    for c in (CLIP_MODO, CLIP_PEND, CLIP_PEND_EO, PEND_VALID, PEND_R,
              PEND_G, PEND_B, NAME_MODE, NAME_HASH, NAME_LEN, NAME_VALID,
              PAGE_GRUPO_S, PAGE_GRUPO_I, PAGE_GRUPO_K, PAGE_GRUPO_CS,
              SWAIT, GWAIT, PATRON_ID, TX_CMT, TX_CLIP_ACTIVO,
              FR_ACTIVA, FR_TIPO, FR_CODE2, FR_HI_PEND, FR_HI_BYTE,
              FR_NO_DRAW, FR_DW, FR_X0_S, FR_X0_M, FR_Y0_S, FR_Y0_M,
              FR_X1_S, FR_X1_M, FR_Y1_S, FR_Y1_M,
              TX_SHOW_IDX, TX_SHOW_PEND, TX_SHOW_PAUSA, TX_SHOW_DEPTH,
              TX_SHOW_ACT, T3_FORM_ACTIVO, T3_GEN_PEND, T3_SBUF,
              T3_GLYPH_CODE, T3_HECHO):
        b.clear(c)
    for i, (h_gs, gs) in enumerate(ext_entradas):
        base = EXT_BASE + i * EXT_STRIDE
        b.set(base + EXT_HASH, h_gs)
        b.set(base + EXT_CA_FILL, gs.ca)
        b.set(base + EXT_CA_STROKE, gs.CA)
        b.set(base + EXT_BM, gs.bm_efectivo())
        b.set(base + EXT_SMASK, 1 if gs.smask is not None else 0)
        b.clear(base + EXT_AIS)
        b.clear(base + EXT_OP)
        b.clear(base + EXT_SPARE)

    for _c3 in range(T3_SAVE_BASE, T3_SAVE_END):
        b.clear(_c3)
    for _c3 in range(T3CFG_BASE + 7, T3CFG_BASE + 20):
        b.clear(_c3)
    b.set(T3_C65536, 65536)
    for _c3 in range(T3_OUT_PEND, T3_COND5 + 1):
        b.clear(_c3)
    b.clear(T3_GLYPH_CODE)
    b.set(MX0, 0)
    b.set(MY0, 0)
    b.set(MX1, 612)
    b.set(MY1, 792)
    b.set(PW, 612)
    b.set(PH, 792)
    b.set(MEDIA_FOUND, 0)
    b.set(MEDSTATE, 0)
    b.set(IN_MEDIA, 0)

    pintor = texto.PintorGlifoBF(FB_LOG)
    cifrado_bf_rt = cfg.get('cifrado_bf_runtime')
    pars = PdfParser(b, PAGINA, LENPDF, primera=PRIMERA_SES,
                     rango=MODO_RANGO, tamano=PDF_TAM,
                     cifrado_bf=cifrado_bf_rt)
    anotaciones = _anotaciones.Anotaciones(pars)
    pars.al_empezar_pagina = anotaciones.empieza

    def descifra_pdf(largo, sale):
        b.clear(pin('CFL'))
        b.copy(largo, pin('CFL'), SCRATCH)
        b.clear(pin('CFBAS'))
        b.set(pin('CFBAS'), CIFRA_EN[0])
        pars.si('EN_BODEGA', lambda: (b.clear(pin('CFBAS')),
                                      b.set(pin('CFBAS'), CIFRA_EN[1])))
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(CIFRA.ci_todo))
        b.clear(sale)
        b.copy(pin('CFON'), sale, SCRATCH)
    pars.cifra = descifra_pdf
    pars.bodega = BODEGA_LOG
    pars.bodega_ocupada = pin('ILGRA')
    pars._asegurar_celdas(*DEFECTO)

    def al_pintor(paso):
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(paso))

    def lleva(n, celda):
        b.clear(pin(n))
        b.copy(celda, pin(n), SCRATCH)

    def memo_busca(tipo, clave, sale):
        lleva('MMCL', clave)
        al_pintor(lambda: (PIN.e.pon('MMT', tipo), MEMO.busca()))
        b.clear(sale)
        b.copy(pin('MMV'), sale, SCRATCH)

    def memo_apunta(tipo, clave, valor):
        lleva('MMCL', clave)
        lleva('MMV', valor)
        al_pintor(lambda: (PIN.e.pon('MMT', tipo), MEMO.apunta()))

    def memo_blancos(desde, hasta):
        lleva('MMA', desde)
        lleva('MMZ', hasta)
        al_pintor(MEMO.blancos)
        b.clear(desde)
        b.copy(pin('MMA'), desde, SCRATCH)

    def forma_busca():
        """GTHAY = el contenido del formulario de FORM_OFF está entre los
        dibujos, y ya en FORM_DSTOFF"""
        for n, c in (('GTCL', 'FORM_OFF'), ('GTCA', 'FORM_CAP'),
                     ('GTDS', 'FORM_DSTOFF')):
            lleva(n, pars.c[c])
        al_pintor(lambda: (PIN.e.pon('GTCL', PIN.e.GTCL + (DE_FORMA + 1)),
                           DIBUJOS.busca()))

    def forma_guarda():
        for n, c in (('GTCL', 'CS_FORMA'), ('MMA', 'CS_BLI'),
                     ('MMZ', 'CS_CHUNK_N')):
            lleva(n, pars.c[c])
        lejos = (_pin_indice(_pp.CONT_STREAM_LOG)
                 - _pin_indice(_pp.FORM_CONTENT_BASE)) % (1 << 64)

        def guarda():
            e = PIN.e
            e.pon('GTCL', e.GTCL + DE_FORMA)
            e.pon('GTCA', 0)
            DIBUJOS.busca()
            e.pon('GTLE', e.MMZ - e.MMA)
            e.pon('GTDS', e.MMA + lejos)
            DIBUJOS.guarda()
        al_pintor(guarda)
    def ficha_busca(sale):
        for k, n in enumerate(_memo.FORMA_CLAVE):
            lleva('MF%d' % k, pars.c[n])
        al_pintor(MEMO.forma_busca)
        b.clear(sale)
        b.copy(pin('MMV'), sale, SCRATCH)

        def esta():
            for k, n in enumerate(_memo.FORMA_DATOS, len(_memo.FORMA_CLAVE)):
                b.clear(pars.c[n])
                b.copy(pin('MF%d' % k), pars.c[n], SCRATCH)
        pars._si_addr(pin('MMV'), esta)

    def ficha_apunta():
        for k, n in enumerate(_memo.FORMA_CLAVE + tuple(_memo.FORMA_DATOS)):
            lleva('MF%d' % k, pars.c[n])
        al_pintor(MEMO.forma_apunta)

    def estado_busca(sale):
        for k, n in enumerate(_memo.ESTADO_CLAVE):
            lleva('MF%d' % k, pars.c[n])
        al_pintor(MEMO.estado_busca)
        b.clear(sale)
        b.copy(pin('MMV'), sale, SCRATCH)

        def esta():
            for k, n in enumerate(_memo.ESTADO_DATOS, len(_memo.ESTADO_CLAVE)):
                b.clear(pars.c[n])
                b.copy(pin('MF%d' % k), pars.c[n], SCRATCH)
        pars._si_addr(pin('MMV'), esta)

    def estado_apunta():
        for k, n in enumerate(_memo.ESTADO_CLAVE + tuple(_memo.ESTADO_DATOS)):
            lleva('MF%d' % k, pars.c[n])
        al_pintor(MEMO.estado_apunta)

    def estado_guiones(repone):
        """Los vigentes, al estado recién apuntado, o al revés"""
        suyos, vivos = PIN.e.MMG + _memo.ESTADO_N, PIN.GUI + 2 * _pintor.FILA_GUIONES
        al_pintor(lambda: PIN._copia_guiones(*((suyos, vivos) if repone
                                               else (vivos, suyos))))
    DE_FORMA = 1 << 50          # las claves de las letras no llegan
    pars.memo = SimpleNamespace(busca=memo_busca, apunta=memo_apunta,
                                blancos=memo_blancos, guarda=forma_guarda,
                                forma_busca=ficha_busca,
                                forma_apunta=ficha_apunta,
                                estado_busca=estado_busca,
                                estado_apunta=estado_apunta,
                                estado_guiones=estado_guiones)

    def corre_destexto(entra, sale):
        for a, de in entra.items():
            b.clear(pin(a))
            b.copy(pars.c[de], pin(a), SCRATCH)
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(DESTEXTO.tx_quita))
        b.clear(pars.c[sale])
        b.copy(pin('TXOK'), pars.c[sale], SCRATCH)
    pars.destexto = lambda off: _destexto.quita_texto(pars, off, corre_destexto)

    def corre_infla(metodo):
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(getattr(INFLA, metodo)))
    pars.infla = SimpleNamespace(celda=lambda n: pin('ZL' + n),
                                 corre=corre_infla)

    def corre_previa(metodo):
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(getattr(PREVIA, metodo)))
    pars.previa = SimpleNamespace(celda=lambda n: pin('ZQ' + n),
                                  corre=corre_previa,
                                  salida=PREVIA.salida - _pin_indice(PDF_BASE))

    def corre_hojas(*metodos):
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(*(getattr(HOJAS, m) for m in metodos)))
    pars.hojas = SimpleNamespace(celda=lambda n: pin('HJ' + n),
                                 corre=corre_hojas)

    def corre_infla2(*metodos):
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(*(getattr(INFLA2, m) for m in metodos)))

    def donde_infla2(donde):
        indice = {'malla': MALLA.DATOS,
                  'letras': _pin_indice(fis=FF_FIS),
                  # la de los coeficientes se recoloca
                  _pp.PAT_STREAM_BASE: _pin_indice(fis=DCT_COEF_FIS)}.get(donde)
        if indice is None:
            indice = _pin_indice(donde)
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(lambda: PIN.e.pon('ZLBA', indice)))
    pars.infla2 = SimpleNamespace(celda=lambda n: pin('ZL' + n),
                                  corre=corre_infla2, donde=donde_infla2)

    def lee_xref():
        """El xref stream, por el mismo camino que las imágenes"""
        def corre(*pasos):
            b.at(PINTOR_LOG)
            b.emit(PIN.trozo(*(getattr(IMAGEN, p) for p in pasos)))

        def pon(nombre, valor):
            if isinstance(valor, str):
                b.clear(pin(nombre))
                b.copy(pars.c[valor], pin(nombre), SCRATCH)
            else:
                b.set(pin(nombre), valor)
        corre('empieza')
        for n, v in (('IMCODN', 'DEC_FLATE'), ('IMPREDN', 'DEC_PRED'),
                     ('IMCOLN', 'DEC_COL'), ('IMCLSN', 1), ('IMBPN', 8),
                     ('IMEARN', 1), ('IMPASO', 0), ('IMFPOS', 'DEC_DPOS'),
                     ('IMFFIN', 'DEC_LEN'), ('IXW0', 'DEC_W0'),
                     ('IXW1', 'DEC_W1'), ('IXW2', 'DEC_W2'),
                     ('IXL', 'DEC_ROWSZ'), ('IXNT', 'XI_N'), ('IXSU', 0)):
            pon(n, v)
        # si aún no hay xref clásica, esta es más nueva que ella
        pars.si_cero('NCLS', lambda: pon('IXSU', 'C_NUEVO'))
        corre('apunta_etapa', 'empieza_xref', 'prepara')
        pars.poner('XI_G', 1)

        def ventana():
            b.clear(pars.c['DEC_POS'])
            b.copy(pin('IMFPOS'), pars.c['DEC_POS'], SCRATCH)

            def cabe(desde, hasta):
                pars.poner('DEC_LENOUT', 0)
                pars.menor(desde, hasta, 'XS_F1')
                pars.si('XS_F1', lambda: (pars.copiar(hasta, 'DEC_LENOUT'),
                                          pars.restar('DEC_LENOUT', desde)))
                pon('IMWPOS', desde)
                b.at(PINTOR_LOG)
                b.emit(PIN.trozo(lambda: PIN.e.pon(
                    'IMWPOS', PIN.e.IMWPOS + _pin_indice(PDF_BASE))))
                pon('IMWLEN', 'DEC_LENOUT')

            def en_rango():
                pars._preparar_lectura_rango('DEC_POS')
                cabe('RS_POS', 'RG_LEN')
            pars._si_addr(pars.rango, en_rango)
            pars._si_cero_addr(pars.rango, lambda: cabe('DEC_POS', 'LENR'))
            corre('rellena')

        def sigue():
            corre('corre')
            b.clear(pars.c['XI_G'])
            b.copy(pin('IMPIDE'), pars.c['XI_G'], SCRATCH)
            pars.si('XI_G', ventana)
        b.while_(pars.c['XI_G'], sigue)
    pars.lee_xref = lee_xref
    sh_gen = _som_rt._Gen(pars)
    _patron_bf.registrar(pars)
    enganchar_malla(b, sh_gen)
    # Fuentes PDF runtime: anade sus celdas de parser y trabaja contra las
    # estaticas FR_* (seleccion en Tf, anchos / tabla en arena libre, bbox).
    fr_st = {
        'FR_ACTIVA': FR_ACTIVA, 'FR_TIPO': FR_TIPO,
        'FR_CODE2': FR_CODE2, 'FR_HI_PEND': FR_HI_PEND,
        'FR_HI_BYTE': FR_HI_BYTE, 'FR_NO_DRAW': FR_NO_DRAW,
        'FR_DW': FR_DW,
        'FR_X0_S': FR_X0_S, 'FR_X0_M': FR_X0_M,
        'FR_Y0_S': FR_Y0_S, 'FR_Y0_M': FR_Y0_M,
        'FR_X1_S': FR_X1_S, 'FR_X1_M': FR_X1_M,
        'FR_Y1_S': FR_Y1_S, 'FR_Y1_M': FR_Y1_M,
        'F_CUR_RES': F_CUR_RES, 'NAME_HASH': NAME_HASH,
        'NAME_LEN': NAME_LEN, 'TX_STR_BYTE': TX_STR_BYTE,
    }
    FR_WORK_BASE = FR_BASE + 16

    def _cb_flat_font(fr):
        _fucont.emitir_cargar(b, pars, fr, _FU_L)

    fuentes_rt = _fuentes_rt.FuentesRuntime(pars, fr_st,
                                            base_celdas=FR_WORK_BASE,
                                            contornos_cb=_cb_flat_font)
    pars._asegurar_celdas('FR_PIDE', 'FR_Q', 'T3_YA')
    texto_rt = fuentes_rt.trt
    assert FR_WORK_BASE + len(_fuentes_rt._CELDAS) < ARENA_LOG
    assert (FR_WORK_BASE + len(_fuentes_rt._CELDAS)
            + len(_fuentes_rt._ST_EXTRA) <= 9000)
    assert _fuentes_rt.FR_TAB_LOG >= TXA_BASE + 32
    assert _fuentes_rt.FR_TAB_END < CAM_STATE_LOG
    assert _fuentes_rt.FR_TAB_END < PDF_BASE
    FR_STD = fuentes_rt.st['FR_STD']
    FR_ASCII = fuentes_rt.st['FR_ASCII']
    for _n in _fuentes_rt._ST_EXTRA:
        b.clear(fuentes_rt.st[_n])
    for _n in ('FR_I', 'FR_VAL', 'FR_TMP', 'FR_ITER'):
        b.clear(pars.c[_n])
    # Tablas de las fuentes estándar (una vez por programa; escritura
    # dinámica canónica, O(1) en bf2c y lenta en BF puro).
    fuentes_rt.emitir_inicializacion_tablas()
    for _i, _nombre in enumerate(_EXTRA_PARSER_CELLS):
        if _nombre not in pars.c:
            pars.c[_nombre] = _EXTRA_PARSER_BASE + _i
    for _i, _nombre in enumerate(_EXTRA_PARSER_CELLS2):
        if _nombre not in pars.c:
            pars.c[_nombre] = _EXTRA_PARSER2_BASE + _i
    if cifrado_bf_rt is not None:
        # Inicializa /O,/U,/P,/ID en la cinta lineal y, si el llamador da
        # un emisor de autenticación, lo emite antes del parseo de páginas.
        cifrado_bf_rt.emitir_inicializacion_bf(b)
        aut = cfg.get('cifrado_bf_autenticar')
        if callable(aut):
            aut(b, cifrado_bf_rt)
    # Las celdas I_* del subsistema de imágenes se reubican en el layout
    # estático compacto, en el hueco 8300..<8433 (por debajo de ARENA_LOG y
    # separado de color 6300..7243, ranuras 7300..8067 y de las tiras
    # temporales decimales 5520..6299): así los accesos por píxel no cruzan
    # saltos de ~5000 celdas hacia la arena y el .bf no se hincha.
    _i = 0
    for _k in list(pars.c):
        if _k.startswith('I_'):
            pars.c[_k] = 8300 + _i
            _i += 1
    assert 8300 + _i <= LINEAL_LOG, (8300 + _i)
    pars.emitir_parser()
    # Tablas de codificacion/CMap en arena y constantes del runtime de texto
    # (despues de emitir_parser porque emitir_inicio limpia las celdas de pars.c).
    texto_rt.inicializar()
    # Copia la descripcion /Group de la pagina extraida por pdfparse.
    for nombre_pg, dst_pg in (('PG_S', PAGE_GRUPO_S), ('PG_I', PAGE_GRUPO_I),
                              ('PG_K', PAGE_GRUPO_K), ('PG_CS', PAGE_GRUPO_CS)):
        if nombre_pg in pars.c:
            b.clear(dst_pg)
            b.copy(pars.c[nombre_pg], dst_pg, SCRATCH)
    P_OK = pars.c['OK']
    P_BLANCA = pars.c['BLANCA']
    P_CLEN = pars.c['CLEN']
    P_CONSULTA = pars.c['CONSULTA']
    P_NPAGES = pars.c['NPAGES']
    P_ROT = pars.c['MROT']
    PWM, PHM = pars.c['PWM'], pars.c['PHM']
    b.clear(CONSULTA)
    b.copy(P_CONSULTA, CONSULTA, SCRATCH)
    b.clear(HF2)
    b.is_zero(CONSULTA, RENDERIZAR, HF2)
    b.clear(HVAL)
    b.copy(P_OK, HVAL, SCRATCH)
    b.copy(P_BLANCA, HVAL, SCRATCH)
    b.is_nonzero(HVAL, HF1, PLT0, PLT1)
    def mul_loop(a, veces, out):
        """out = a * veces, con `veces` pequeño (LADO como mucho)."""
        b.clear(out)
        b.clear(FLAG)
        b.copy(veces, FLAG, SCRATCH)
        b.while_(FLAG, lambda: (b.sub(FLAG, 1), b.copy(a, out, SCRATCH)))
        b.clear(FLAG)

    def div_round(num, den, out):
        """out = (num + den/2) // den, por restas. Destruye num."""
        b.clear(HALF)
        b.clear(REM)
        b.copy(den, REM, SCRATCH)
        b.set(FLAG, 1)

        def mitad():
            b.clear(FLAG)
            b.lt(REM, C2, LESS, MT0, MT1, MT2, scratch=MT3)
            b.is_zero(LESS, GE, MT0, SCRATCH)
            b.if_(GE, lambda: (b.sub(REM, 2), b.add(HALF, 1), b.set(FLAG, 1)))

        b.while_(FLAG, mitad)
        b.copy(HALF, num, SCRATCH)
        b.clear(QUO)
        b.clear(REM)
        b.copy(num, REM, SCRATCH)
        b.set(FLAG, 1)

        def division():
            b.clear(FLAG)
            b.lt(REM, den, LESS, MT0, MT1, MT2, scratch=MT3)
            b.is_zero(LESS, GE, MT0, SCRATCH)
            b.if_(GE, lambda: (b.sub_cell(REM, den, MT0), b.add(QUO, 1),
                               b.set(FLAG, 1)))

        b.while_(FLAG, division)
        if out != QUO:
            b.clear(out)
            b.copy(QUO, out, SCRATCH)
        for c in (REM, HALF, FLAG, LESS, GE, MT0, MT1, MT2, MT3):
            b.clear(c)
        if out != QUO:
            b.clear(QUO)

    def aplicar_mediabox():
        # BFPTS, sombreados y widgets usan el tamaño en puntos enteros; el
        # lienzo y las escalas salen de PWM/PHM (calcular_tamano).
        for medida, out in ((PWM, PW), (PHM, PH)):
            b.set(MX0, UNIDAD_CAJA)
            b.clear(PROD)
            b.copy(medida, PROD, SCRATCH)
            div_round(PROD, MX0, out)
            b.clear(PROD)
            b.clear(MX0)
    b.if_(HF1, aplicar_mediabox)
    # Página de tamaño cero (MediaBox/CropBox degenerado): evita la división
    # por cero en calcular_tamano; se rasteriza como lienzo cuadrado vacío
    # (la CTM usa la caja real, así que no se pinta contenido fuera de ella).
    b.is_zero(PW, PLT0, HF2)
    b.if_(PLT0, lambda: b.set(PW, 1))
    b.is_zero(PH, PLT0, HF2)
    b.if_(PLT0, lambda: b.set(PH, 1))
    for medida in (PWM, PHM):
        b.is_zero(medida, PLT0, HF2)
        b.if_(PLT0, lambda: b.set(medida, UNIDAD_CAJA))

    def div_floor(num, den, out):
        """out = num // den, por restas. Destruye num."""
        b.clear(QUO)
        b.clear(REM)
        b.copy(num, REM, SCRATCH)
        b.set(FLAG, 1)

        def division():
            b.clear(FLAG)
            b.lt(REM, den, LESS, MT0, MT1, MT2, scratch=MT3)
            b.is_zero(LESS, GE, MT0, SCRATCH)
            b.if_(GE, lambda: (b.sub_cell(REM, den, MT0), b.add(QUO, 1),
                               b.set(FLAG, 1)))

        b.while_(FLAG, division)
        if out != QUO:
            b.clear(out)
            b.copy(QUO, out, SCRATCH)
        for c in (REM, FLAG, LESS, GE, MT0, MT1, MT2, MT3):
            b.clear(c)
        if out != QUO:
            b.clear(QUO)

    TEMPS = {}
    # Temporales estáticos de tmp(): se renumeran al hueco libre 1048..1799
    # (tras las tiras de segmentos 760..1047 y antes de GSTATE_BASE=1800) para
    # que el texto v0.14 (653 temporales, 1048..1700) no invada STG_BASE=3400
    # como hacía la base con 2800+len (653 -> 2800..3452).
    TMP_BASE = 1048
    TMP_LIMITE = GSTATE_BASE
    def tmp(nombre):
        if nombre not in TEMPS:
            TEMPS[nombre] = TMP_BASE + len(TEMPS)
        return TEMPS[nombre]

    PTEMPS = {}
    def ptmp(nombre):
        if nombre not in PTEMPS:
            PTEMPS[nombre] = PTMP_BASE + len(PTEMPS)
        return PTEMPS[nombre]

    # Temporales del compositor de transparencia: bloque estatico libre
    # 9900..9989 (entre CAM_BASE_FIN=9888 y las celdas de curvas/color;
    # antes 11350..11437 pisaba el pool GXS de em_stroke_denso).
    _TGR_VARS = [_TGR_VARS_BASE]
    def ntmp(nombre):
        v = _TGR_VARS[0]
        assert v < _TGR_VARS_BASE + 90, ('temporales de transparencia desbordan', v)
        _TGR_VARS[0] = v + 1
        return v

    def limpiar(*celdas):
        for c in celdas:
            b.clear(c)

    # --- Aritmética decimal por dígitos para la geometría (digitos.py) -----
    _DTMP = {}
    _DTMP_POS = [0, 0, 0, 0]
    _DTMP_SEGS = ((5520, 6300), (720, 760), (2568, 2600))

    def dtmp(nombre):
        if nombre not in _DTMP:
            for si, (lo, hi) in enumerate(_DTMP_SEGS):
                p = lo + _DTMP_POS[si] * D_SPAN
                if p + D_SPAN <= hi:
                    _DTMP_POS[si] += 1
                    _DTMP[nombre] = p
                    break
            else:
                raise RuntimeError('sin tiras temporales para ' + nombre)
        return _DTMP[nombre]

    A_SIG = D_AUX_BASE + 0
    A_MEN = D_AUX_BASE + 1
    A_MAY = D_AUX_BASE + 2
    A_F0 = D_AUX_BASE + 3
    A_F1 = D_AUX_BASE + 4
    A_F2 = D_AUX_BASE + 5
    A_T0 = D_AUX_BASE + 6
    A_T1 = D_AUX_BASE + 7
    A_T2 = D_AUX_BASE + 8
    A_T3 = D_AUX_BASE + 9

    def dcero(dest):
        for i in range(D_SPAN):
            b.clear(dest + i)

    def dcopia(dst, src):
        digitos.copiar(b, src, dst, D_WORK, d=D_D)

    def dsuma(dst, a, c):
        digitos.sumar(b, a, c, dst, D_WORK, d=D_D)

    def dresta(dst, a, c):
        digitos.restar(b, a, c, dst, D_WORK, d=D_D)

    def dmul(dst, a, c):
        digitos.multiplicar(b, a, c, dst, D_WORK, d=D_D, f=D_F)

    def dabs(src, dst):
        dcopia(dst, src)
        b.clear(dst)

    def dclamp_nonneg(src, max_s, dst):
        """dst = min(max(src,0), max_s) para tiras decimales (dst != src)."""
        dcopia(dst, src)
        b.clear(A_T0)
        b.copy(src, A_F0, SCRATCH)          # signo 1 si src < 0
        def si_neg():
            dcero(dst)
        b.if_(A_F0, si_neg)
        b.clear(A_T0)
        b.clear(A_F1)
        b.not_(src, A_F1, A_T0)            # 1 si src >= 0
        def si_pos():
            digitos.comparar_magnitud(b, src, max_s, A_MEN, A_MAY,
                                      D_WORK, d=D_D)
            def si_mayor():
                dcopia(dst, max_s)
            b.if_(A_MAY, si_mayor)
            b.clear(A_MEN)
        b.if_(A_F1, si_pos)

    def da_pixel(src, out_cell):
        """Redondeo muestreado en el centro de píxel a celda entera sin signo."""
        digitos.a_pixel(b, src, A_SIG, out_cell, D_WORK, d=D_D, f=D_F)
        b.clear(A_SIG)

    def d_actualiza_min(val, cur):
        digitos.comparar(b, val, cur, A_MEN, A_MAY, D_WORK, d=D_D)
        def copia():
            dcopia(cur, val)
        b.if_(A_MEN, copia)
        b.clear(A_MAY)

    def d_actualiza_max(val, cur):
        digitos.comparar(b, val, cur, A_MEN, A_MAY, D_WORK, d=D_D)
        def copia():
            dcopia(cur, val)
        b.if_(A_MAY, copia)
        b.clear(A_MEN)

    def dtransform(xs, ys, ox, oy):
        """Punto de usuario (tiras) a píxel de pantalla (tira, Y hacia abajo)."""
        s0 = dtmp('scr_0')
        s1 = dtmp('scr_1')
        s2 = dtmp('scr_2')
        s3 = dtmp('scr_3')
        s4 = dtmp('scr_4')
        dmul(s0, D_CTM[0], xs)
        dmul(s1, D_CTM[2], ys)
        dsuma(s2, s0, s1)
        dsuma(s3, s2, D_CTM[4])
        dmul(ox, s3, D_SCALEX)
        dmul(s0, D_CTM[1], xs)
        dmul(s1, D_CTM[3], ys)
        dsuma(s2, s0, s1)
        dsuma(s3, s2, D_CTM[5])
        dmul(s4, s3, D_SCALEY)
        dresta(oy, D_HPX, s4)

    def dapply_ctm(xs, ys, ox, oy):
        """Punto de usuario a punto de dispositivo por la CTM (sin escalar)."""
        s0 = dtmp('scr_0')
        s1 = dtmp('scr_1')
        s2 = dtmp('scr_2')
        dmul(s0, D_CTM[0], xs)
        dmul(s1, D_CTM[2], ys)
        dsuma(s2, s0, s1)
        dsuma(ox, s2, D_CTM[4])
        dmul(s0, D_CTM[1], xs)
        dmul(s1, D_CTM[3], ys)
        dsuma(s2, s0, s1)
        dsuma(oy, s2, D_CTM[5])

    def d_ancho_px(eje_y, out_cell):
        """Ancho de trazo en píxeles enteros (equivalente al cálculo 8.8)."""
        wabs = dtmp('wpx_w')
        sx = dtmp('wpx_s')
        prod = dtmp('wpx_p')
        prod2 = dtmp('wpx_p2')
        geo_corre('tiras')
        geo_corre('tira', 6)
        for k, n in enumerate(['TIS'] + ['TI%d' % j for j in range(D_D)]):
            b.clear(D_WIDTH + k)
            b.move(geo(n), D_WIDTH + k)
        dcopia(wabs, D_WIDTH)
        b.clear(wabs)
        if eje_y:
            base_i, alt_i = 3, 1      # |D|, o |B| si D es cero
            escala = D_SCALEY
        else:
            base_i, alt_i = 0, 2      # |A|, o |C| si A es cero
            escala = D_SCALEX
        digitos.es_cero(b, D_CTM[base_i], A_F0, D_WORK, d=D_D)
        b.clear(A_T0)
        b.clear(A_F1)
        b.not_(A_F0, A_F1, A_T0)
        def si_cero():
            dabs(D_CTM[alt_i], sx)
        def si_nz():
            dabs(D_CTM[base_i], sx)
        b.if_(A_F0, si_cero)
        b.if_(A_F1, si_nz)
        dmul(prod, wabs, sx)
        dmul(prod2, prod, escala)
        digitos.a_entero(b, prod2, A_SIG, out_cell, D_WORK, d=D_D,
                         f=D_F, modo='trunc')
        b.clear(A_SIG)

    def dpreparar_escalas():
        """Tiras decimales de Wpx y Hpx."""
        digitos.de_entero(b, Wpx, D_WPX, D_WORK, d=D_D, f=D_F)
        digitos.de_entero(b, Hpx, D_HPX, D_WORK, d=D_D, f=D_F)

    def d_a_fijo(strip, out_s, out_m):
        """Tira decimal -> coma fija 8.8 clásica (solo para el texto v0.13)."""
        t = dtmp('fix_t')
        digitos.multiplicar_entero(b, strip, 256, t, D_WORK, d=D_D)
        digitos.a_entero(b, t, out_s, out_m, D_WORK, d=D_D,
                         f=D_F, modo='trunc')

    _geo_texto = {}

    def geo_corre(metodo, *args):
        """Ejecuta un método de la geometría; el puntero vuelve donde estaba."""
        if (metodo, args) not in _geo_texto:
            _geo_texto[metodo, args] = GEO.trozo(
                lambda: getattr(GEO, metodo)(*args))
        b.at(GEO_LOG)
        b.emit(_geo_texto[metodo, args])

    D_SAVE = [D_SAVE_BASE + i for i in range(14)]

    def geo_pon(nombre, celda):
        b.clear(geo(nombre))
        b.copy(celda, geo(nombre), SCRATCH)

    def geo_saca(nombre, celda):
        b.clear(celda)
        b.copy(geo(nombre), celda, SCRATCH)

    def geo_cuenta(x, y, res, resto, metodo, *args):
        """res = lo que deje en QA un método de la geometría con x e y."""
        geo_pon('QA', x)
        geo_pon('QB', y)
        geo_corre(metodo, *args)
        geo_saca('QA', res)
        if resto is not None:
            geo_saca('QB', resto)

    sh_gen.cuenta = geo_cuenta

    def geo_ctm_q40(i, res):
        geo_corre('ctm_q40', i)
        b.clear(res)
        b.move(geo('QA'), res)      # copiar cruzaría cuatro veces la cinta

    sh_gen.ctm_fina = (D_CTM, geo_ctm_q40)
    sh_gen.puntos_finos = lambda eje, celda: geo_saca(('PTW', 'PTH')[eje], celda)

    # --- funciones y espacios de color ---
    _fun_texto = {}

    def fun_corre(metodo):
        if metodo not in _fun_texto:
            _fun_texto[metodo] = FUN.trozo(getattr(FUN, metodo))
        b.at(FUN_LOG)
        b.emit(_fun_texto[metodo])

    def fun_pon(nombre, celda):
        b.clear(fun(nombre))
        b.copy(celda, fun(nombre), SCRATCH)

    def fun_saca(nombre, celda):
        b.clear(celda)
        b.copy(fun(nombre), celda, SCRATCH)

    pars._asegurar_celdas('FU_PIDE', 'FU_NUM', 'FU_POS', 'FU_FIN', 'FU_C',
                          'FU_OK', 'FU_K', 'FU_N', 'FU_G')

    def fun_atiende():
        """Da a `funcion_lee` lo que pida del fichero hasta que acabe."""
        pars.subprograma('atiende', _fun_atiende)

    def _fun_atiende():
        c = pars.c

        def byte():
            pars.menor('FU_POS', 'LEN', 'FU_OK')
            pars.poner('FU_C', 256)
            pars.si('FU_OK', lambda: pars.leer_pdf('FU_POS', 'FU_C'))
            fun_pon('FNBY', c['FU_C'])

        def objeto():
            fun_saca('FLNUM', c['FU_NUM'])
            pars.poner('FU_FIN', 0)
            pars.buscar_off('FU_NUM', 'FU_POS', 'FU_OK')
            pars.si('FU_OK', lambda: pars._saltar_cabecera_obj(
                'FU_POS', 'FU_FIN', 'FU_OK'))
            pars.si_cero('FU_OK', lambda: pars.poner('FU_FIN', 0))
            fun_pon('FLPOS', c['FU_FIN'])

        def stream():
            sh_gen.leer_stream('FU_POS', lambda celda: (
                fun_pon('FNBY', celda), fun_corre('octeto_leido')))

        def paso():
            fun_saca('FLPOS', c['FU_POS'])
            for k, f in ((1, byte), (2, objeto), (3, stream)):
                pars.igual('FU_PIDE', k, 'FU_G')
                b.if_(c['FU_G'], f)
            fun_corre('avanza')
            fun_saca('FLPI', c['FU_PIDE'])
        fun_saca('FLPI', c['FU_PIDE'])
        b.while_(c['FU_PIDE'], paso)

    def fun_color(desc, dst, operando):
        """dst = color del espacio escrito en `desc` (negro si no se puede);
        operando(k) lleva a `funcion_lee` el k-ésimo por el final, y sin él es
        el color inicial."""
        c = pars.c
        for d in dst:
            b.clear(d)

        def hay():
            fun_pon('FNPOS', desc)
            fun_corre('pide_color')
            fun_atiende()
            fun_corre('inicial')
            if operando is not None:
                fun_saca('FNNE', c['FU_N'])
                pars.poner('FU_C', _geometria.ANILLO)
                pars.poner('FU_K', 0)

                def otro():
                    pars.menor('FU_K', 'FU_N', 'FU_G')
                    pars.menor('FU_K', 'FU_C', 'FU_OK')
                    pars.y('FU_G', 'FU_OK', 'FU_G')

                def uno():
                    fun_pon('FNCLA', c['FU_K'])
                    operando(c['FU_K'])
                    b.add(c['FU_K'], 1)
                    otro()
                otro()
                b.while_(c['FU_G'], uno)
            fun_corre('color')

            def vale():
                for n, d in zip(('FKR', 'FKG', 'FKB'), dst):
                    fun_saca(n, d)
            fun_saca('FNOK', c['FU_OK'])
            pars.si('FU_OK', vale)
            fun_saca('FNSM', c['FU_OK'])
            pars.si('FU_OK', lambda: (b.clear(dst[0]), b.set(dst[0], 256)))
        b.is_nonzero(desc, c['FU_G'], c['FU_K'], SCRATCH)
        b.if_(c['FU_G'], hay)

    def fun_operando(k):
        geo_pon('QA', k)
        geo_corre('operando')
        fun_pon('FNVAL', geo('QA'))
        fun_corre('operando')

    sh_gen.fun = SimpleNamespace(pon=fun_pon, saca=fun_saca, corre=fun_corre,
                                 atiende=fun_atiende, sitio=FUN_EN_PINTOR)

    def geo_radial_prepara(centros, extend):
        for i, c in enumerate(centros):
            geo_pon('RC%d' % i, c)
        for i, c in enumerate(extend):
            geo_pon('REXT%d' % i, c)
        geo_corre('radial_prepara')

    def geo_radial(u, v, t, hay):
        geo_pon('QA', u)
        geo_pon('QB', v)
        geo_corre('radial')
        geo_saca('QA', t)
        geo_saca('QB', hay)

    def geo_color_busca(t, hay, *rgb):
        geo_pon('QA', t)
        geo_corre('color_busca')
        geo_saca('QA', t)
        geo_saca('QB', hay)
        for n, c in zip(('TCR', 'TCG', 'TCB'), rgb):
            geo_saca(n, c)

    def geo_color_guarda(*rgb):
        for n, c in zip(('TCR', 'TCG', 'TCB'), rgb):
            geo_pon(n, c)
        geo_corre('color_guarda')

    sh_gen.color_nuevo = lambda: geo_corre('color_nuevo')
    sh_gen.color_busca = geo_color_busca
    sh_gen.color_guarda = geo_color_guarda
    sh_gen.radial_prepara = geo_radial_prepara
    sh_gen.radial = geo_radial

    def geo_pagina():
        """Tamaño de la página, en píxeles y en diezmilésimas de punto."""
        geo_pon('PXW', Wpx)
        geo_pon('PXH', Hpx)
        if 'PWM' in pars.c:
            geo_pon('PTW', pars.c['PWM'])
            geo_pon('PTH', pars.c['PHM'])
        else:
            geo_pon('PTW', PW)
            geo_pon('PTH', PH)
            geo_corre('pagina_en_puntos')

    def geo_a_tiras(grosor=False):
        """CTM precisa -> tiras D_CTM (y D_WIDTH) y CTM 8.8 del texto."""
        geo_corre('tiras')
        for i, t in enumerate(D_CTM + [D_WIDTH] * bool(grosor)):
            geo_corre('tira', i)
            for k, n in enumerate(['TIS'] + ['TI%d' % j for j in range(D_D)]):
                b.clear(t + k)
                b.move(geo(n), t + k)
        d_sincronizar_ctm_legado()

    def geo_operandos_de(tiras):
        """Operandos precisos <- seis tiras (a..f) puestas a mano."""
        for i, t in enumerate(tiras):
            digitos.a_entero(b, t, D_SAVE[2 * i], D_SAVE[2 * i + 1],
                             D_WORK, d=D_D, f=0, modo='trunc')
            geo_pon('OP%dS' % (5 - i), D_SAVE[2 * i])
            geo_pon('OP%dM' % (5 - i), D_SAVE[2 * i + 1])
        geo_corre('de_tiras')

    def geo_fija_ctm():
        """CTM precisa <- tiras D_CTM."""
        geo_operandos_de(D_CTM)
        geo_corre('pone_ctm')

    def d_sincronizar_ctm_legado():
        d_a_fijo(D_CTM[0], CTM_A_S, CTM_A_M)
        d_a_fijo(D_CTM[1], CTM_B_S, CTM_B_M)
        d_a_fijo(D_CTM[2], CTM_C_S, CTM_C_M)
        d_a_fijo(D_CTM[3], CTM_D_S, CTM_D_M)
        d_a_fijo(D_CTM[4], CTM_E_S, CTM_E_M)
        d_a_fijo(D_CTM[5], CTM_F_S, CTM_F_M)

    def fx_lt(a, bval, out):
        """out = (a < b) sin signo."""
        b.lt(a, bval, out, tmp('fxlt_t'), tmp('fxlt_u'),
             tmp('fxlt_tmp'), scratch=tmp('fxlt_scr'))

    def fx_div_floor(num, den, out):
        """out = num // den; conserva num y den."""
        q, ancla = tmp('fxd_q'), tmp('fxd_rem')
        w = [tmp('fxd_w%d' % i) for i in range(7)]
        limpiar(q, ancla, *w)
        indice.div_u(b, b._ancla_arit({num, den, q, *w}, ancla), num, den, q, w)
        b.clear(out)
        b.copy(q, out, SCRATCH)
        limpiar(q, ancla, *w)

    def fx_mul_unsigned(a, bval, out):
        """out = a * b / FIX sin signo; conserva a y b."""
        less = tmp('fxm_less')
        big = tmp('fxm_big')
        small = tmp('fxm_small')
        rem = tmp('fxm_rem')
        ent = tmp('fxm_int')
        flag = tmp('fxm_flag')
        less2 = tmp('fxm_less2')
        ge = tmp('fxm_ge')
        t0 = tmp('fxm_t0')
        prod = tmp('fxm_prod')
        q = tmp('fxm_q')
        b.clear(out)
        fx_lt(a, bval, less)
        b.clear(big)
        b.copy(a, big, SCRATCH)
        b.clear(small)
        b.copy(bval, small, SCRATCH)

        def intercambia():
            b.clear(big)
            b.copy(bval, big, SCRATCH)
            b.clear(small)
            b.copy(a, small, SCRATCH)

        b.if_(less, intercambia)
        limpiar(ent, rem)
        b.copy(big, rem, SCRATCH)
        b.set(flag, 1)

        def parte():
            b.clear(flag)
            fx_lt(rem, C256, less2)
            b.is_zero(less2, ge, t0, SCRATCH)
            def resta():
                b.sub_cell(rem, C256, t0)
                b.add(ent, 1)
                b.set(flag, 1)
            b.if_(ge, resta)

        b.while_(flag, parte)
        mul_loop(small, ent, out)
        limpiar(prod)
        mul_loop(small, rem, prod)
        fx_div_floor(prod, C256, q)
        b.copy(q, out, SCRATCH)
        limpiar(less, big, small, rem, ent, flag, less2, ge, t0, prod, q)

    def sm_add(s1, m1, s2, m2, outs, outm):
        """Suma dos valores con signo y magnitud; conserva entradas."""
        ts1, tm1 = tmp('sa_ts1'), tmp('sa_tm1')
        ts2, tm2 = tmp('sa_ts2'), tmp('sa_tm2')
        rs, rm = tmp('sa_rs'), tmp('sa_rm')
        f1z, f2z = tmp('sa_f1z'), tmp('sa_f2z')
        n1, n2, both = tmp('sa_n1'), tmp('sa_n2'), tmp('sa_both')
        tx, fdiff, fsame = tmp('sa_tx'), tmp('sa_fdiff'), tmp('sa_fsame')
        fless, fge = tmp('sa_fless'), tmp('sa_fge')
        fzero = tmp('sa_fzero')
        t0, t1 = tmp('sa_t0'), tmp('sa_t1')
        b.clear(ts1)
        b.copy(s1, ts1, SCRATCH)
        b.clear(tm1)
        b.copy(m1, tm1, SCRATCH)
        b.clear(ts2)
        b.copy(s2, ts2, SCRATCH)
        b.clear(tm2)
        b.copy(m2, tm2, SCRATCH)
        limpiar(rs, rm)
        b.is_zero(tm1, f1z, t0, SCRATCH)

        def m1cero():
            b.copy(tm2, rm, SCRATCH)
            b.copy(ts2, rs, SCRATCH)

        b.if_(f1z, m1cero)
        b.is_zero(tm2, f2z, t0, SCRATCH)

        def m2cero():
            limpiar(rm, rs)
            b.copy(tm1, rm, SCRATCH)
            b.copy(ts1, rs, SCRATCH)

        b.if_(f2z, m2cero)
        b.is_nonzero(tm1, n1, t0, SCRATCH)
        b.is_nonzero(tm2, n2, t0, SCRATCH)
        b.and_(n1, n2, both, t0)

        def ambos():
            limpiar(tx, t0, t1)
            b.copy(ts1, tx, SCRATCH)
            b.copy(ts2, tx, SCRATCH)
            b.eq_char(tx, 1, fdiff, t0, t1)
            b.not_(fdiff, fsame, t0, SCRATCH)

            def distintos():
                fx_lt(tm1, tm2, fless)
                b.not_(fless, fge, t0, SCRATCH)

                def menor():
                    limpiar(rm)
                    b.copy(tm2, rm, SCRATCH)
                    b.sub_cell(rm, tm1, t0)
                    limpiar(rs)
                    b.copy(ts2, rs, SCRATCH)

                def mayor():
                    limpiar(rm)
                    b.copy(tm1, rm, SCRATCH)
                    b.sub_cell(rm, tm2, t0)
                    limpiar(rs)
                    b.copy(ts1, rs, SCRATCH)

                b.if_(fless, menor)
                b.if_(fge, mayor)

            def iguales():
                limpiar(rm, rs)
                b.copy(tm1, rm, SCRATCH)
                b.copy(tm2, rm, SCRATCH)
                b.copy(ts1, rs, SCRATCH)

            b.if_(fdiff, distintos)
            b.if_(fsame, iguales)

        b.if_(both, ambos)
        b.is_zero(rm, fzero, t0, SCRATCH)
        b.if_(fzero, lambda: b.clear(rs))
        b.clear(outs)
        b.copy(rs, outs, SCRATCH)
        b.clear(outm)
        b.copy(rm, outm, SCRATCH)
        limpiar(ts1, tm1, ts2, tm2, rs, rm, f1z, f2z, n1, n2, both,
                tx, fdiff, fsame, fless, fge, fzero, t0, t1)

    def sm_mul(s1, m1, s2, m2, outs, outm):
        """Multiplica dos valores con signo y magnitud en coma fija."""
        n1, n2, both = tmp('sm_n1'), tmp('sm_n2'), tmp('sm_both')
        tx, fdiff = tmp('sm_tx'), tmp('sm_fdiff')
        t0, t1 = tmp('sm_t0'), tmp('sm_t1')
        b.clear(outs)
        b.clear(outm)
        b.is_nonzero(m1, n1, t0, SCRATCH)
        b.is_nonzero(m2, n2, t0, SCRATCH)
        b.and_(n1, n2, both, t0)

        def cuerpo():
            fx_mul_unsigned(m1, m2, outm)
            limpiar(tx, t0, t1)
            b.copy(s1, tx, SCRATCH)
            b.copy(s2, tx, SCRATCH)
            b.eq_char(tx, 1, fdiff, t0, t1)
            b.if_(fdiff, lambda: b.set(outs, 1))

        b.if_(both, cuerpo)
        limpiar(n1, n2, both, tx, fdiff, t0, t1)

    def sm_lt(s1, m1, s2, m2, out):
        """out = 1 si el valor con signo (s1,m1) es menor que (s2,m2)."""
        ts1, tm1 = tmp('sl_ts1'), tmp('sl_tm1')
        ts2, tm2 = tmp('sl_ts2'), tmp('sl_tm2')
        tx, fdiff, fsame = tmp('sl_tx'), tmp('sl_fdiff'), tmp('sl_fsame')
        fneg, fpos = tmp('sl_fneg'), tmp('sl_fpos')
        t0, t1 = tmp('sl_t0'), tmp('sl_t1')
        b.clear(ts1)
        b.copy(s1, ts1, SCRATCH)
        b.clear(tm1)
        b.copy(m1, tm1, SCRATCH)
        b.clear(ts2)
        b.copy(s2, ts2, SCRATCH)
        b.clear(tm2)
        b.copy(m2, tm2, SCRATCH)
        b.clear(out)
        limpiar(tx, t0, t1)
        b.copy(ts1, tx, SCRATCH)
        b.copy(ts2, tx, SCRATCH)
        b.eq_char(tx, 1, fdiff, t0, t1)
        b.not_(fdiff, fsame, t0, SCRATCH)

        def distinto():
            b.copy(ts1, out, SCRATCH)

        def igual():
            b.is_nonzero(ts1, fneg, t0, SCRATCH)
            b.is_zero(ts1, fpos, t0, SCRATCH)

            def negativo():
                fx_lt(tm2, tm1, out)

            def positivo():
                fx_lt(tm1, tm2, out)

            b.if_(fneg, negativo)
            b.if_(fpos, positivo)

        b.if_(fdiff, distinto)
        b.if_(fsame, igual)
        limpiar(ts1, tm1, ts2, tm2, tx, fdiff, fsame, fneg, fpos, t0, t1)

    def sm_scale_unsigned(s, m, escala, outs, outm):
        """Multiplica un valor con signo por una escala fija sin signo."""
        nz, fz = tmp('ss_nz'), tmp('ss_fz')
        t0 = tmp('ss_t0')
        b.clear(outs)
        b.clear(outm)
        b.is_nonzero(m, nz, t0, SCRATCH)

        def cuerpo():
            fx_mul_unsigned(m, escala, outm)
            b.copy(s, outs, SCRATCH)
            b.is_zero(outm, fz, t0, SCRATCH)
            b.if_(fz, lambda: b.clear(outs))

        b.if_(nz, cuerpo)
        limpiar(nz, fz, t0)

    def convert_parsed_fixed(ent, frac, sgn, outs, outm):
        """Convierte un número del analizador (centésimas) a coma fija FIX."""
        t, q, nz, t0 = tmp('cp_t'), tmp('cp_q'), tmp('cp_nz'), tmp('cp_t0')
        b.clear(outm)
        mul_loop(ent, C256, outm)
        limpiar(t)
        mul_loop(C256, frac, t)
        fx_div_floor(t, C100, q)
        b.copy(q, outm, SCRATCH)
        b.clear(outs)
        b.is_nonzero(outm, nz, t0, SCRATCH)
        b.if_(nz, lambda: b.copy(sgn, outs, SCRATCH))
        limpiar(t, q, nz, t0)

    def sm_clamp_nonneg(s, m, maxmag, outs, outm):
        """Recorta un valor con signo a [0, maxmag]."""
        fneg, fpos, fgt, fle = tmp('cl_fneg'), tmp('cl_fpos'), tmp('cl_fgt'), tmp('cl_fle')
        t0 = tmp('cl_t0')
        b.clear(outs)
        b.clear(outm)
        b.is_nonzero(s, fneg, t0, SCRATCH)
        b.is_zero(s, fpos, t0, SCRATCH)

        def positivo():
            fx_lt(maxmag, m, fgt)
            b.not_(fgt, fle, t0, SCRATCH)

            def encima():
                b.clear(outm)
                b.copy(maxmag, outm, SCRATCH)

            def dentro():
                b.clear(outm)
                b.copy(m, outm, SCRATCH)

            b.if_(fgt, encima)
            b.if_(fle, dentro)

        b.if_(fpos, positivo)
        limpiar(fneg, fpos, fgt, fle, t0)

    def fixed_to_int_ceil(m, out):
        """Convierte una cota fija no negativa a píxel con muestreo central."""
        t = tmp('fi_t')
        limpiar(t)
        b.copy(m, t, SCRATCH)
        b.add(t, 127)
        fx_div_floor(t, C256, out)
        limpiar(t)

    def sm_neg(s, m, outs, outm):
        """outs,outm = -(s,m). Conserva la entrada."""
        nz, fz, t0 = tmp('sn_nz'), tmp('sn_fz'), tmp('sn_t0')
        b.clear(outs)
        b.clear(outm)
        b.copy(m, outm, SCRATCH)
        b.is_nonzero(m, nz, t0, SCRATCH)

        def cuerpo():
            b.not_(s, fz, t0, SCRATCH)
            b.clear(outs)
            b.copy(fz, outs, SCRATCH)

        b.if_(nz, cuerpo)
        limpiar(nz, fz, t0)

    def sm_sub(s1, m1, s2, m2, outs, outm):
        """outs,outm = (s1,m1) - (s2,m2). Conserva entradas."""
        ns, nm = tmp('sb_ns'), tmp('sb_nm')
        sm_neg(s2, m2, ns, nm)
        sm_add(s1, m1, ns, nm, outs, outm)
        limpiar(ns, nm)

    def row_of_fixed(s, m, out):
        """Menor fila Y >= 0 con centro Y*256+128 >= valor fijo con signo."""
        pos, t0 = tmp('rf_pos'), tmp('rf_t0')
        b.clear(out)
        b.is_zero(s, pos, t0, SCRATCH)

        def no_neg():
            fixed_to_int_ceil(m, out)

        b.if_(pos, no_neg)
        limpiar(pos, t0)

    def transform_user_to_screen(xs, xm, ys, ym, oxs, oxm, oys, oym):
        """Punto de usuario (coma fija) a píxel de pantalla (fijo, Y hacia abajo)."""
        p1s, p1m = tmp('tr_p1s'), tmp('tr_p1m')
        p2s, p2m = tmp('tr_p2s'), tmp('tr_p2m')
        qs, qm = tmp('tr_qs'), tmp('tr_qm')
        dxs, dxm = tmp('tr_dxs'), tmp('tr_dxm')
        dys, dym = tmp('tr_dys'), tmp('tr_dym')
        sm_mul(CTM_A_S, CTM_A_M, xs, xm, p1s, p1m)
        sm_mul(CTM_C_S, CTM_C_M, ys, ym, p2s, p2m)
        sm_add(p1s, p1m, p2s, p2m, qs, qm)
        sm_add(qs, qm, CTM_E_S, CTM_E_M, dxs, dxm)
        sm_mul(CTM_B_S, CTM_B_M, xs, xm, p1s, p1m)
        sm_mul(CTM_D_S, CTM_D_M, ys, ym, p2s, p2m)
        sm_add(p1s, p1m, p2s, p2m, qs, qm)
        sm_add(qs, qm, CTM_F_S, CTM_F_M, dys, dym)
        sm_scale_unsigned(dxs, dxm, SCALEX, oxs, oxm)
        scy_s, scy_m = tmp('tr_scys'), tmp('tr_scym')
        sm_scale_unsigned(dys, dym, SCALEY, scy_s, scy_m)
        ns, nm = tmp('tr_ns'), tmp('tr_nm')
        sm_neg(scy_s, scy_m, ns, nm)
        ceros = tmp('tr_ceros')
        limpiar(ceros)
        sm_add(ceros, YFLIP_M, ns, nm, oys, oym)
        limpiar(p1s, p1m, p2s, p2m, qs, qm, dxs, dxm, dys, dym,
                scy_s, scy_m, ns, nm, ceros)

    def set_copy(dst, src):
        b.clear(dst)
        b.copy(src, dst, SCRATCH)

    def add_segment(x0s, x0m, y0s, y0m, x1s, x1m, y1s, y1m, imp):
        """Añade un segmento a la lista del camino actual (si cabe)."""
        cabe = tmp('sg_cabe')
        t0, t1 = tmp('sg_t0'), tmp('sg_t1')
        b.lt(NSEG, C32, cabe, t0, t1, tmp('sg_t2'), scratch=tmp('sg_sc'))
        b.clear(tmp('sg_run'))

        def cuerpo():
            for i in range(MAXSEG):
                flag = tmp('sg_f%d' % i)
                b.eq_char(NSEG, i, flag, tmp('sg_e0'), tmp('sg_e1'))

                def copia(i=i):
                    set_copy(SEG_X0S + i, x0s)
                    set_copy(SEG_X0M + i, x0m)
                    set_copy(SEG_Y0S + i, y0s)
                    set_copy(SEG_Y0M + i, y0m)
                    set_copy(SEG_X1S + i, x1s)
                    set_copy(SEG_X1M + i, x1m)
                    set_copy(SEG_Y1S + i, y1s)
                    set_copy(SEG_Y1M + i, y1m)
                    if imp:
                        b.set(SEG_IMP + i, 1)
                    else:
                        b.clear(SEG_IMP + i)

                b.if_(flag, copia)
            b.add(NSEG, 1)
            b.set(PATH_HAS, 1)

        b.if_(cabe, cuerpo)
        limpiar(cabe, t0, t1, tmp('sg_t2'), tmp('sg_sc'), tmp('sg_run'))

    def flush_pending_rect():
        """Convierte el rectángulo pendiente en cuatro segmentos del camino."""
        act = tmp('fr_act')
        t0 = tmp('fr_t0')
        b.is_nonzero(RECT_PENDING, act, t0, SCRATCH)

        def cuerpo():
            for i in range(4):
                j = (i + 1) % 4
                add_segment(RCX_S[i], RCX_M[i], RCY_S[i], RCY_M[i],
                            RCX_S[j], RCX_M[j], RCY_S[j], RCY_M[j], 0)
            b.clear(RECT_PENDING)

        b.if_(act, cuerpo)
        limpiar(act, t0)

    def p_copy(src, dst):
        b.copy(src, dst, PT)

    def p_set(dst, src):
        b.clear(dst)
        p_copy(src, dst)

    def p_sub(dst, src):
        t = ptmp('psub_t')
        b.clear(t)
        p_copy(src, t)
        b.while_(t, lambda: (b.sub(dst, 1), b.sub(t, 1)))

    def p_lt(a, bv, out):
        b.lt(a, bv, out, ptmp('plt_t'), ptmp('plt_u'),
             ptmp('plt_m'), scratch=PT)

    def p_not(a, out):
        b.not_(a, out, PT, PT2)

    def p_or(a, bv, out):
        t = ptmp('por_t')
        b.clear(t)
        b.or_(a, bv, out, t)
        b.clear(t)

    def p_and(a, bv, out):
        t = ptmp('pand_t')
        b.clear(t)
        b.and_(a, bv, out, t)
        b.clear(t)

    def p_mul_small(a, veces, out):
        cnt = ptmp('pmul_c')
        b.clear(out)
        b.clear(cnt)
        p_copy(veces, cnt)
        b.while_(cnt, lambda: (b.sub(cnt, 1), p_copy(a, out)))

    def p_divmod_pos(num, den, q, r):
        flag = ptmp('pdiv_f')
        less = ptmp('pdiv_l')
        ge = ptmp('pdiv_g')
        b.clear(q)
        p_set(r, num)
        b.set(flag, 1)

        def paso():
            b.clear(flag)
            p_lt(r, den, less)
            p_not(less, ge)

            def resta():
                p_sub(r, den)
                b.add(q, 1)
                b.set(flag, 1)

            b.if_(ge, resta)

        b.while_(flag, paso)
        b.clear(flag)
        b.clear(less)
        b.clear(ge)

    def p_clear_stage():
        for c in range(STG_BASE, STG_BASE + MAXE * EF_N):
            b.clear(c)

    def setup_edge(e, x0c, y0c, x1c, y1c):
        for f in range(EF_N):
            b.clear(stg(e, f))
        b.set(stg(e, EF_D), 1)
        b.set(stg(e, EF_DIR), 1)
        lt01 = ptmp('se_lt01')
        lt10 = ptmp('se_lt10')
        nonh = ptmp('se_nonh')
        p_lt(y0c, y1c, lt01)
        p_lt(y1c, y0c, lt10)
        p_or(lt01, lt10, nonh)
        xa = ptmp('se_xa')
        ya = ptmp('se_ya')
        xb = ptmp('se_xb')
        yb = ptmp('se_yb')
        ydirpos = ptmp('se_ydirpos')
        dy = ptmp('se_dy')
        dxm = ptmp('se_dxm')
        ltx = ptmp('se_ltx')
        gex = ptmp('se_gex')
        m0 = ptmp('se_m0')
        dx2 = ptmp('se_dx2')
        qa = ptmp('se_qa')
        ra = ptmp('se_ra')
        eqz = ptmp('se_eqz')
        ranz = ptmp('se_ranz')
        qmag = ptmp('se_qmag')
        qneg = ptmp('se_qneg')
        rstep = ptmp('se_rstep')
        qmod = ptmp('se_qmod')
        negq = ptmp('se_negq')
        ndir = ptmp('se_ndir')
        dcell = stg(e, EF_D)

        def cuerpo():
            def caso01():
                p_set(xa, x0c)
                p_set(ya, y0c)
                p_set(xb, x1c)
                p_set(yb, y1c)
                b.set(ydirpos, 1)

            def caso10():
                p_set(xa, x1c)
                p_set(ya, y1c)
                p_set(xb, x0c)
                p_set(yb, y0c)
                b.clear(ydirpos)

            b.if_(lt01, caso01)
            b.if_(lt10, caso10)
            p_set(dy, yb)
            p_sub(dy, ya)
            b.clear(dcell)
            p_copy(dy, dcell)
            p_copy(dy, dcell)
            p_lt(xb, xa, ltx)
            p_not(ltx, gex)

            def dxneg_mag():
                p_set(dxm, xa)
                p_sub(dxm, xb)

            def dxpos_mag():
                p_set(dxm, xb)
                p_sub(dxm, xa)

            b.if_(ltx, dxneg_mag)
            b.if_(gex, dxpos_mag)
            p_mul_small(dcell, xa, m0)
            p_lt(xb, xa, ltx)
            p_not(ltx, gex)

            def adddx():
                p_copy(dxm, m0)

            def subdx():
                p_sub(m0, dxm)

            b.if_(gex, adddx)
            b.if_(ltx, subdx)
            p_copy(dy, m0)
            b.sub(m0, 1)
            p_divmod_pos(m0, dcell, stg(e, EF_Q), stg(e, EF_R))
            p_set(dx2, dxm)
            p_copy(dxm, dx2)
            p_divmod_pos(dx2, dcell, qa, ra)
            b.clear(qmag)
            b.clear(qneg)
            b.clear(rstep)
            p_copy(qa, qmag)
            b.eq_char(ra, 0, eqz, PT, PT2)
            p_not(eqz, ranz)
            p_lt(xb, xa, ltx)
            p_not(ltx, gex)

            def posd():
                p_set(rstep, ra)

            def negd():
                def rzero():
                    b.set(qneg, 1)
                    b.clear(rstep)

                def rnz():
                    b.set(qneg, 1)
                    p_copy(dcell, rstep)
                    p_sub(rstep, ra)
                    b.add(qmag, 1)

                b.if_(eqz, rzero)
                b.if_(ranz, rnz)

            b.if_(gex, posd)
            b.if_(ltx, negd)
            b.clear(qmod)
            p_copy(qmag, qmod)

            def hazneg():
                b.clear(negq)
                p_sub(negq, qmag)
                p_set(qmod, negq)

            b.if_(qneg, hazneg)
            p_set(stg(e, EF_QSTEP), qmod)
            p_set(stg(e, EF_RSTEP), rstep)
            p_set(stg(e, EF_BEFORE), ya)
            p_set(stg(e, EF_REMAIN), dy)
            p_not(ydirpos, ndir)

            def dirneg():
                b.clear(stg(e, EF_DIR))
                b.sub(stg(e, EF_DIR), 1)

            b.if_(ndir, dirneg)

        b.if_(nonh, cuerpo)

    def p_if(cell, body):
        t = ptmp('p_if_t')
        b.clear(t)
        b.copy(cell, t, PT)
        b.if_(t, body)

    def seg_x0(i):
        return SEG_X0M + i

    def seg_y0(i):
        return SEG_Y0M + i

    def seg_x1(i):
        return SEG_X1M + i

    def seg_y1(i):
        return SEG_Y1M + i

    def commit_geometry(rule_cell, rcell, gcell, bcell, trazo=False):
        f1 = ptmp('cg_f1')
        f2 = ptmp('cg_f2')
        fok = ptmp('cg_fok')
        aeff = None
        if trazo:
            aeff = ptmp('cg_ae')
            alfa_trazo_efectiva(aeff)
        p_lt(NPATH, CI[MAXP], f1)
        p_lt(NFORMAS, C16, f2)
        p_and(f1, f2, fok)

        pal = tmp('cg_pal')

        def body():
            txn_color_a_paleta(rcell, gcell, bcell, pal)
            if trazo:
                b.clear(_patron_bf.C['CUR_INV_OK'])
            else:
                _patron_bf.calcular_inv_fill(
                    b, _patron_bf.DEF_CTM, SCALEX, SCALEY, Hpx, PATRON_ID)
            for p in range(MAXP):
                ep = ptmp('cg_eq')
                b.eq_char(NPATH, p, ep, PT, PT2)

                def copiar_p(p=p):
                    for e in range(MAXE):
                        for f in range(EF_N):
                            p_set(efld(p, e, f), stg(e, f))
                    p_set(P_RULE[p], rule_cell)
                    b.clear(P_PAR[p])
                    b.clear(P_WIND[p])
                    b.clear(P_COV[p])
                    b.clear(P_PROW[p])
                    for k in range(K):
                        fk = ptmp('cg_k')
                        b.eq_char(NFORMAS, k, fk, PT, PT2)

                        def slot_k(k=k):
                            b.clear(slot(k, SX0))
                            b.clear(slot(k, SW))
                            b.clear(slot(k, SY0))
                            b.clear(slot(k, SY1))
                            b.clear(slot(k, SR))
                            b.copy(rcell, slot(k, SR), SCRATCH)
                            b.clear(slot(k, SG))
                            b.copy(gcell, slot(k, SG), SCRATCH)
                            b.clear(slot(k, SB))
                            b.copy(bcell, slot(k, SB), SCRATCH)
                            b.clear(slot(k, WLEFT))
                            b.clear(slot(k, WREM))
                            b.clear(slot(k, WAY))
                            b.clear(slot(k, SLWX))
                            b.clear(slot(k, SLWY))
                            b.clear(slot(k, SPAL))
                            b.copy(pal, slot(k, SPAL), SCRATCH)
                            b.set(slot(k, SKIND), 2)
                            if not trazo:
                                f_psh = tmp('cg_psh')
                                b.clear(f_psh)
                                b.copy(pars.c['SH_PATRON'], f_psh, SCRATCH)
                                def es_psh():
                                    b.set(slot(k, SKIND), 5)
                                b.if_(f_psh, es_psh)
                            b.set(slot(k, SPREF), p + 1)
                            b.clear(slot(k, S_ES_IMG))
                            for dst_c, src_c in (
                                    (SK_CLIPX0, CLIP_X0), (SK_CLIPY0, CLIP_Y0),
                                    (SK_CLIPX1, CLIP_X1), (SK_CLIPY1, CLIP_Y1),
                                    (SK_CLIP_NIVEL, CP_NIVEL),
                                    (SK_ALFA, aeff if trazo else CA_FILL),
                                    (SK_BLEND, BLEND_ID),
                                    (SK_SMASK, SMASK_ID)):
                                b.clear(slot(k, dst_c))
                                b.copy(src_c, slot(k, dst_c), SCRATCH)
                            _patron_bf.guardar_slot_fill(b, k, PATRON_ID)

                        b.if_(fk, slot_k)
                    b.add(NFORMAS, 1)

                b.if_(ep, copiar_p)
            b.add(NPATH, 1)

        b.if_(fok, body)

    def em_fill_geometry(rule_cell, rcell, gcell, bcell):
        p_clear_stage()
        for e in range(MAXE):
            fe = ptmp('fg_e')
            p_lt(CI[e], NSEG, fe)
            b.if_(fe, lambda e=e: setup_edge(
                e, seg_x0(e), seg_y0(e), seg_x1(e), seg_y1(e)))
        commit_geometry(rule_cell, rcell, gcell, bcell)

    def p_clamp_sub(a, sub, out):
        f = ptmp('cls_f')
        p_set(out, a)
        p_sub(out, sub)
        p_lt(a, sub, f)
        b.if_(f, lambda: b.clear(out))

    def p_clamp_add(a, sub, maxc, out):
        f = ptmp('cla_f')
        p_set(out, a)
        p_copy(sub, out)
        p_lt(maxc, out, f)
        b.if_(f, lambda: p_set(out, maxc))

    def compute_halfwidth():
        """Semiancho en píxeles: ancho decimal * |CTM| * escala / 2."""
        tt = ptmp('hw_t')
        half = ptmp('hw_half')
        q = ptmp('hw_q')
        rem = ptmp('hw_rem')
        fz = ptmp('hw_fz')
        b.clear(tt)
        d_ancho_px(False, tt)
        b.eq_char(tt, 0, fz, PT, PT2)
        b.if_(fz, lambda: b.set(tt, 1))
        p_set(half, tt)
        b.add(half, 1)
        p_divmod_pos(half, C2, q, rem)
        b.eq_char(q, 0, fz, PT, PT2)
        b.if_(fz, lambda: b.set(q, 1))
        for c in (tt, half, rem):
            b.clear(c)
        return q

    # ------------------------------------------------------------------
    # Caminos generales grandes: acumulación de aristas en streaming sobre
    # el acumulador denso de cobertura (sin guardar el camino en cinta).
    # ------------------------------------------------------------------
    def cam_copia(dst, src):
        b.clear(dst)
        b.clear(SCRATCH)
        b.copy(src, dst, SCRATCH)

    def cam_limpiar_estado():
        b.clear(NSEG)
        b.clear(PATH_OPEN)
        b.clear(PATH_HAS)
        b.clear(RECT_PENDING)
        b.clear(CAM_BIG)
        b.clear(CAM_NRE)

    def cam_preparar_para_camino():
        """Deja listos constantes/acumulador de esta página y extensión a cero."""
        falta = CAM_T0
        b.is_zero(CAM_ACC_OK, falta, CAM_T1, SCRATCH)

        def primera_vez():
            _cobertura.iniciar_constantes_rt(b, Lcam, (0, 0, 0), Wpx, Hpx)
            _cobertura.limpiar_acumulador_rt(b, Lcam)
            b.set(CAM_ACC_OK, 1)
            b.clear(CAM_ACC_DIRTY)

        b.if_(falta, primera_vez)
        fdir = CAM_T0
        b.clear(fdir); b.copy(CAM_ACC_DIRTY, fdir, SCRATCH)

        def sucio():
            _cobertura.limpiar_acumulador_rt(b, Lcam)
            b.clear(CAM_ACC_DIRTY)

        b.if_(fdir, sucio)
        _cobertura.reiniciar_extension_rt(b, Lcam)

    def cam_agregar_arista_px(x0, y0, x1, y1):
        _cobertura.cargar_arista_rt(b, Lcam, x0, y0, x1, y1)
        b.set(CAM_ACC_DIRTY, 1)

    def cam_anadir_segmento():
        """Guarda el segmento para una ranura; si no cabe, marca CAM_BIG.

        Solo lo usan los rellenos con mezcla, máscara, patrón o grupo; el
        pintor tiene su propia copia, exacta y sin tope.
        """
        fcap = CAM_T2
        p_lt(NSEG, CI[MAXSEG], fcap)
        fdes = CAM_T3
        p_not(fcap, fdes)

        def cabe():
            for i in range(MAXSEG):
                fi = CAM_T4
                b.eq_char(NSEG, i, fi, PT, PT2)

                def copia_i(i=i):
                    cam_copia(SEG_X0M + i, PEND_X0)
                    cam_copia(SEG_Y0M + i, PEND_Y0)
                    cam_copia(SEG_X1M + i, PEND_X1)
                    cam_copia(SEG_Y1M + i, PEND_Y1)
                    cam_copia(SEG_IMP + i, PEND_IMP)

                b.if_(fi, copia_i)
            b.add(NSEG, 1)

        b.if_(fcap, cabe)
        b.if_(fdes, lambda: b.set(CAM_BIG, 1))

    def cam_reproducir_segs(todas=False):
        """Reenvía las aristas guardadas en SEG_* (todas: 16; si no, NSEG).

        El bucle es runtime: el código de arista de cobertura se emite una
        sola vez por sitio, no dieciséis.
        """
        b.clear(CAM_RI)
        if todas:
            b.set(CAM_RC, MAXSEG)
        else:
            b.clear(CAM_RC); b.copy(NSEG, CAM_RC, SCRATCH)

        def una():
            for i in range(MAXSEG):
                b.clear(CAM_T4); b.clear(CAM_T5)
                fi = CAM_T2
                b.eq_char(CAM_RI, i, fi, CAM_T4, CAM_T5)

                def carga(i=i):
                    cam_copia(CAM_QX0, SEG_X0M + i)
                    cam_copia(CAM_QY0, SEG_Y0M + i)
                    cam_copia(CAM_QX1, SEG_X1M + i)
                    cam_copia(CAM_QY1, SEG_Y1M + i)

                b.if_(fi, carga)
            cam_agregar_arista_px(CAM_QX0, CAM_QY0, CAM_QX1, CAM_QY1)
            b.add(CAM_RI, 1)
            b.sub(CAM_RC, 1)

        b.while_(CAM_RC, una)

    def cam_pintar_denso(rule_cell, rcell, gcell, bcell):
        """Vuelca las ranuras pendientes y barre el acumulador al lienzo."""
        volcar_slots_canvas()
        txn_color_a_paleta(rcell, gcell, bcell, CAM_VEC_VAL)
        _cobertura.barrer_a_canvas_rt(
            b, Lcam, rule_cell, FB_LOG, CAM_VEC_VAL,
            CLIP_X0, CLIP_Y0, CLIP_X1, CLIP_Y1)
        b.set(CAM_FB_USED, 1)
        b.clear(CAM_ACC_DIRTY)
        cam_limpiar_estado()

    def cam_pintar_spill(rule_cell, rcell, gcell, bcell):
        """Camino pequeño cuando ya no quedan ranuras de camino libres."""
        cam_preparar_para_camino()
        cam_reproducir_segs()
        cam_pintar_denso(rule_cell, rcell, gcell, bcell)

    def map_axis(val, span, page_len, out):
        """Coordenada PDF (>=0) a píxel, recortada a [0, span]."""
        b.lt(val, page_len, LESS, MT0, MT1, MT2, scratch=MT3)
        b.not_(LESS, GE, MT0)

        def normal():
            b.clear(PROD)
            mul_loop(val, span, PROD)
            div_floor(PROD, page_len, out)

        def recorta():
            b.clear(out)
            b.copy(span, out, SCRATCH)

        b.if_(LESS, normal)
        b.if_(GE, recorta)

    def cociente(a, veces, divisor, out):
        """out = redondeo(a * veces / divisor)"""
        prod, den = tmp('ct_prod'), tmp('fxm_big')
        mul_loop(veces, a, prod)
        b.clear(den)
        b.copy(prod, den, SCRATCH)
        b.copy(den, prod, SCRATCH)
        b.copy(divisor, prod, SCRATCH)
        b.clear(den)
        b.copy(divisor, den, SCRATCH)
        b.copy(divisor, den, SCRATCH)
        fx_div_floor(prod, den, out)

    BAX, BAY = tmp('ba_x'), tmp('ba_y')     # dónde va el trozo pedido

    def pin_pon(nombre, celda):
        b.clear(pin(nombre))
        b.copy(celda, pin(nombre), SCRATCH)

    def pin_saca(nombre, celda):
        b.clear(celda)
        b.copy(pin(nombre), celda, SCRATCH)

    def medidas_en_pixeles():
        """El lado mayor mide LADO píxeles y el otro, max(1, redondeo) de la
        proporción exacta.  PWM x PHM van en diezmilésimas de punto."""
        den, coc = tmp('fxm_big'), tmp('fxm_rem')
        b.lt(PWM, PHM, LESS, MT0, MT1, MT2, scratch=MT3)
        b.not_(LESS, GE, MT0)

        def otro_lado(mayor, menor, px_mayor, px_menor):
            b.clear(px_mayor)
            b.copy(LADO, px_mayor, SCRATCH)
            cociente(LADO, menor, mayor, px_menor)
            b.is_zero(px_menor, coc, den, SCRATCH)
            b.if_(coc, lambda: b.set(px_menor, 1))
            # en fino, justo FNZ veces más: ver fino.py
            b.clear(coc)
            pin_saca('FINO', coc)

            def veces():
                for x in (px_mayor, px_menor):
                    pin_saca('FNZ', den)
                    b.clear(MT0)
                    b.move(x, MT0)
                    mul_loop(MT0, den, x)
                    b.clear(den)
            b.if_(coc, veces)

        b.if_(GE, lambda: otro_lado(PWM, PHM, Wpx, Hpx))
        b.if_(LESS, lambda: otro_lado(PHM, PWM, Hpx, Wpx))
        # la escala es una sola, la del lado mayor: el otro mide en puntos lo que
        # quepa en sus píxeles, contando desde arriba
        medio = tmp('ba_aux')

        def ajusta(px, medida, px_mayor, mayor, suma):
            b.clear(medio)
            cociente(px, mayor, px_mayor, medio)
            if suma:
                digitos.de_magnitud(b, medida, dtmp('ba_tira'), D_WORK, d=D_D)
                dresta(dtmp('ba_res'), D_CTM[5], dtmp('ba_tira'))
                digitos.de_magnitud(b, medio, dtmp('ba_tira'), D_WORK, d=D_D)
                dsuma(D_CTM[5], dtmp('ba_res'), dtmp('ba_tira'))
            b.clear(medida)
            b.move(medio, medida)
        b.lt(PWM, PHM, LESS, MT0, MT1, MT2, scratch=MT3)
        b.not_(LESS, GE, MT0)
        b.if_(GE, lambda: ajusta(Hpx, PHM, Wpx, PWM, True))
        b.if_(LESS, lambda: ajusta(Wpx, PWM, Hpx, PHM, False))
        for d in (BAW, BAH, BAX, BAY):
            b.clear(d)

    def baldosa():
        """De una página más grande que el lienzo, el trozo de BALDOSA px que
        toca: columna + 8 * fila = FJ_K - 1.  Lo que sigue lo ve como una
        página entera, más pequeña y corrida."""
        for d, o in ((BAW, Wpx), (BAH, Hpx), (BAPW, PW), (BAPH, PH)):
            b.clear(d)
            b.copy(o, d, SCRATCH)
        col, fila, ocho = tmp('ba_col'), tmp('ba_fila'), tmp('ba_ocho')
        desde, fuera, hay = tmp('ba_desde'), tmp('ba_fuera'), tmp('ba_hay')
        uno, aux = tmp('ba_uno'), tmp('ba_aux')
        limpiar(col)
        b.copy(FJ_K, col, SCRATCH)
        b.sub(col, 1)
        b.set(ocho, 8)
        fx_div_floor(col, ocho, fila)
        limpiar(col)
        b.copy(FJ_K, col, SCRATCH)
        b.sub(col, 1)
        for _ in range(8):
            b.sub_cell(col, fila, PT)
        for n, px, todo, medida, puntos, i in (
                (col, Wpx, BAW, PWM, PW, 4), (fila, Hpx, BAH, PHM, PH, 5)):
            b.set(uno, BALDOSA)
            limpiar(desde)
            mul_loop(uno, n, desde)
            b.copy(desde, BAX if i == 4 else BAY, SCRATCH)
            fx_lt(desde, todo, hay)
            b.is_zero(hay, fuera, PT, SCRATCH)
            b.if_(fuera, lambda: b.clear(desde))
            # lo que queda, y no más de una baldosa
            b.clear(px)
            b.copy(todo, px, SCRATCH)
            b.sub_cell(px, desde, PT)
            fx_lt(uno, px, hay)
            b.if_(hay, lambda: (b.clear(px), b.set(px, BALDOSA)))
            if i == 5:          # la y va hacia arriba: cuenta lo de debajo
                b.clear(aux)
                b.copy(todo, aux, SCRATCH)
                b.sub_cell(aux, desde, PT)
                b.sub_cell(aux, px, PT)
                b.clear(desde)
                b.move(aux, desde)
            limpiar(aux)
            cociente(desde, medida, todo, aux)
            digitos.de_magnitud(b, aux, dtmp('ba_tira'), D_WORK, d=D_D)
            dresta(dtmp('ba_res'), D_CTM[i], dtmp('ba_tira'))
            dcopia(D_CTM[i], dtmp('ba_res'))
            limpiar(aux)
            cociente(px, medida, todo, aux)
            b.is_zero(aux, hay, PT, SCRATCH)
            b.if_(hay, lambda: b.set(aux, 1))
            b.clear(medida)
            b.copy(aux, medida, SCRATCH)
            b.set(uno, UNIDAD_CAJA)
            b.clear(desde)
            b.set(desde, 1)
            limpiar(aux)
            cociente(desde, medida, uno, aux)
            b.is_zero(aux, hay, PT, SCRATCH)
            b.if_(hay, lambda: b.set(aux, 1))
            b.clear(puntos)
            b.move(aux, puntos)
        limpiar(col, fila, ocho, desde, uno)
        d_sincronizar_ctm_legado()

    def calcular_tamano():
        """Escalas a partir de Wpx x Hpx y PWM x PHM."""
        prod, den = tmp('ct_prod'), tmp('fxm_big')
        uno, coc = tmp('fxm_small'), tmp('fxm_rem')
        for px, medida, tope, escala, tira in (
                (Wpx, PWM, XMAXF, SCALEX, D_SCALEX),
                (Hpx, PHM, YMAXF, SCALEY, D_SCALEY)):
            mul_loop(C256, px, tope)
            b.set(uno, UNIDAD_CAJA)
            mul_loop(uno, tope, prod)
            fx_div_floor(prod, medida, escala)
            # la geometría usa la escala con los cuatro decimales de D_F
            b.set(uno, UNIDAD_CAJA * UNIDAD_CAJA)
            cociente(px, uno, medida, coc)
            digitos.de_magnitud(b, coc, tira, D_WORK, d=D_D)
        limpiar(den, uno, coc)
        limpiar(prod)
        limpiar(YFLIP_M)
        mul_loop(Hpx, C256, YFLIP_M)
        b.clear(MAXT)
        b.copy(C_QBIAS, MAXT, SCRATCH)
        b.copy(Wpx, MAXT, SCRATCH)
        dpreparar_escalas()
        geo_pagina()
        # Ruta rapida de puntos solo cabe en el lienzo reservado.
        b.clear(HALF)
        b.lt(Wpx, C1001, FLAG, PROD, QUO, REM, scratch=MT0)
        b.clear(HALF)
        b.lt(Hpx, C1001, LESS, PROD, QUO, REM, scratch=MT0)
        b.clear(MT1)
        b.and_(FLAG, LESS, FB_OK, MT1)
        for cc in (FLAG, LESS, PROD, QUO, REM, HALF):
            b.clear(cc)

    # Geometría real: CropBox∩MediaBox ya está en MB0..MB3; /Rotate (P_ROT
    # en cuartos de vuelta horarios) intercambia PW/PH y fija la CTM inicial
    # tanto decimal (D_CTM) como clásica 8.8 (d_sincronizar_ctm_legado).
    def fija_trans_ctm(idx_ctm, mb_nombre, negativo, sign_nombre=None):
        # MB* en diezmilésimas: la tira tiene justo cuatro decimales
        digitos.de_magnitud(b, pars.c[mb_nombre], D_CTM[idx_ctm], D_WORK,
                            d=D_D)
        if sign_nombre is not None and sign_nombre in pars.c:
            sign = pars.c[sign_nombre]
            if negativo:
                b.clear(PLT0)
                b.clear(PLT1)
                b.not_(sign, D_CTM[idx_ctm], PLT0, PLT1)
            else:
                b.clear(D_CTM[idx_ctm])
                b.copy(sign, D_CTM[idx_ctm], SCRATCH)
            digitos.normalizar_signo(b, D_CTM[idx_ctm], D_WORK, d=D_D)
        elif negativo:
            b.set(D_CTM[idx_ctm], 1)
            digitos.normalizar_signo(b, D_CTM[idx_ctm], D_WORK, d=D_D)

    def preparar_ctm_pagina():
        for r in (0, 1, 2, 3):
            b.eq_char(P_ROT, r, G1, G2, G3)
            def rama(r=r):
                if r in (1, 3):
                    for x, y in ((PW, PH), (PWM, PHM)):
                        b.clear(MT0)
                        b.copy(x, MT0, SCRATCH)
                        b.clear(x)
                        b.copy(y, x, SCRATCH)
                        b.clear(y)
                        b.copy(MT0, y, SCRATCH)
                if r == 0:
                    for i, v in ((0, 1), (1, 0), (2, 0), (3, 1)):
                        digitos.poner(b, D_CTM[i], v, d=D_D, f=D_F)
                    fija_trans_ctm(4, 'MB0', True, 'MB_S0')
                    fija_trans_ctm(5, 'MB1', True, 'MB_S1')
                elif r == 1:
                    for i, v in ((0, 0), (1, -1), (2, 1), (3, 0)):
                        digitos.poner(b, D_CTM[i], v, d=D_D, f=D_F)
                    fija_trans_ctm(4, 'MB1', True, 'MB_S1')
                    fija_trans_ctm(5, 'MB2', False, 'MB_S2')
                elif r == 2:
                    for i, v in ((0, -1), (1, 0), (2, 0), (3, -1)):
                        digitos.poner(b, D_CTM[i], v, d=D_D, f=D_F)
                    fija_trans_ctm(4, 'MB2', False, 'MB_S2')
                    fija_trans_ctm(5, 'MB3', False, 'MB_S3')
                else:
                    for i, v in ((0, 0), (1, 1), (2, -1), (3, 0)):
                        digitos.poner(b, D_CTM[i], v, d=D_D, f=D_F)
                    fija_trans_ctm(4, 'MB3', False, 'MB_S3')
                    fija_trans_ctm(5, 'MB0', True, 'MB_S0')
                d_sincronizar_ctm_legado()
            b.if_(G1, rama)
        b.clear(G1)

    # "PAGINA n k 10z": solo la baldosa k de la página en fino (ver fino.py)
    suelta, cien = tmp('fn_suelta'), tmp('fn_cien')
    b.clear(cien)
    b.set(cien, 100)
    b.clear(suelta)
    fx_lt(cien, FJ_T, suelta)
    b.clear(cien)

    def pide_fina():
        b.sub(FJ_T, 100)
        pin_pon('FNZ', FJ_T)
        b.clear(FJ_T)
        b.set(cien, 1)
        pin_pon('FINO', cien)
        b.clear(cien)
        b.set(suelta, 1)
    b.if_(suelta, lambda: b.set(cien, 1))
    b.if_(cien, pide_fina)
    preparar_ctm_pagina()
    medidas_en_pixeles()
    b.clear(G2)
    b.copy(FJ_K, G2, SCRATCH)
    b.is_zero(FJ_T, G1, G3, SCRATCH)
    b.if_(G1, lambda: b.if_(G2, baldosa))
    b.clear(G2)

    def fina_suelta():
        for n, x in (('FNC', BAX), ('FNF', BAY), ('FNP', BAW), ('FNH', BAH),
                     ('W', Wpx), ('H', Hpx)):
            pin_pon(n, x)
        pin_corre('fino_suelta')
    geo_corre('inicia')
    geo_fija_ctm()
    _patron_bf.iniciar_ctm_defecto(b, D_CTM)
    calcular_tamano()

    def imprime_digito():
        b.clear(OUTBUF)
        b.copy(OUTDIG, OUTBUF, SCRATCH)
        b.add(OUTBUF, 48)
        b.out_cell(OUTBUF)

    def print_uint(addr):
        b.clear(OUTTMP)
        b.copy(addr, OUTTMP, SCRATCH)
        b.clear(OUTSTART)
        for place in (P1M, P100K, P10K, P1K, P100, P10, P1):
            b.clear(OUTDIG)
            b.set(OUTFLAG, 1)

            def paso():
                b.clear(OUTFLAG)
                b.lt(OUTTMP, place, OUTLESS, OLT0, OLT1, OLT2, scratch=OLT3)
                b.is_zero(OUTLESS, OUTGE, OLT0, SCRATCH)
                b.if_(OUTGE, lambda: (b.sub_cell(OUTTMP, place, OLT0),
                                      b.add(OUTDIG, 1), b.set(OUTFLAG, 1)))

            b.while_(OUTFLAG, paso)
            b.is_nonzero(OUTSTART, OUTFLAG, OLT0, SCRATCH)
            b.if_(OUTFLAG, imprime_digito)
            b.is_zero(OUTSTART, OUTLESS, OLT0, SCRATCH)
            b.is_nonzero(OUTDIG, OUTFLAG, OLT0, SCRATCH)
            b.and_(OUTLESS, OUTFLAG, OUTGE, OLT0)
            b.if_(OUTGE, lambda: (imprime_digito(), b.set(OUTSTART, 1)))
        b.is_zero(OUTSTART, OUTFLAG, OLT0, SCRATCH)
        b.if_(OUTFLAG, lambda: b.out_const(48))
        for c in (OUTTMP, OUTSTART, OUTDIG, OUTBUF, OUTFLAG, OUTLESS,
                  OUTGE, OLT0, OLT1, OLT2, OLT3):
            b.clear(c)

    def recorte_entero():
        """Toda la página, o la franja pedida"""
        for n, p in ((CLIP_Y0, 'FRY0'), (CLIP_Y1, 'FRY1')):
            b.clear(n)
            pin_saca(p, n)

    def lienzo_nuevo():
        b.if_(suelta, fina_suelta)
        for n, c in (('W', Wpx), ('H', Hpx), ('FRK', FJ_K), ('FRT', FJ_T)):
            pin_pon(n, c)
        pin_corre('inicia_pagina')
        pin_saca('NPL', CAPA_NPL)
        recorte_entero()

    def emitir_cabeceras():
        b.is_nonzero(MODO_RANGO, G3, G2, SCRATCH)
        b.is_zero(MODO_RANGO, G4, G2, SCRATCH)
        b.if_(G3, cabecera_trozo)
        b.if_(G4, cabecera_entera)

    def cabecera_trozo():
        """BFPTS y ocho números: puntos y píxeles de la página, y del trozo que
        sigue, dónde va y cuánto mide.  Detrás, sus píxeles."""
        b.out_str('BFPTS')

        def pon(*celdas):
            for x in celdas:
                b.out_const(32)
                print_uint(x)
        b.is_zero(BAW, G1, G2, SCRATCH)
        b.if_(G1, lambda: pon(PW, PH, Wpx, Hpx))
        b.is_nonzero(BAW, G1, G2, SCRATCH)
        b.if_(G1, lambda: pon(BAPW, BAPH, BAW, BAH))
        # la franja: filas CLIP_Y0..CLIP_Y1 (sin franja, CLIP_Y1 es enorme)
        alto = tmp('ct_alto')
        b.clear(alto)
        b.is_zero(FJ_T, G1, G2, SCRATCH)
        b.if_(G1, lambda: b.copy(Hpx, alto, SCRATCH))

        def franja():
            b.clear(alto)
            pin_saca('FRY1', alto)
            b.clear(BAY)
            pin_saca('FRY0', BAY)
            b.sub_cell(alto, BAY, PT)
        b.is_nonzero(FJ_T, G1, G2, SCRATCH)
        b.if_(G1, franja)
        pon(BAX, BAY, Wpx, alto)
        b.out_const(10)
        b.clear(alto)

    def cabecera_entera():
        b.out_str('P6\n')
        print_uint(Wpx)
        b.out_const(32)
        print_uint(Hpx)
        b.out_str('\n255\n')

    def buscar():
        b.eq_char(PREV, ord('m'), F1, TB1, TB2)
        b.eq_char(C, 10, F2, TB3, TB4)
        b.and_(F1, F2, F3, TB5)
        b.if_(F3, lambda: b.set(EN_CONTENIDO, 1))
        b.clear(PREV)
        b.copy(C, PREV, SCRATCH)

    def push_num():
        # Numero de operandos de la linea actual: HADNUM==0 marca el primero
        # (cada operador consume y limpia HADNUM), asi que NARGS se reinicia
        # ahi y cuenta los operandos acumulados.
        b.clear(CRV_MN)
        b.is_zero(HADNUM, CRV_MN, CRV_COPIA, SCRATCH)
        b.if_(CRV_MN, lambda: b.clear(CRV_NARGS))
        b.add(CRV_NARGS, 1)
        b.eq_char(FCNT, 1, G1, PLT0, PLT1)
        def normaliza():
            multiplicar_por_10(FVAL)
        b.if_(G1, normaliza)

        b.clear(N5)
        b.move(N4, N5)
        b.move(N3, N4)
        b.move(N2, N3)
        b.move(N1, N2)
        b.move(N0, N1)
        b.move(NUM, N0)
        b.clear(FN5)
        b.move(FN4, FN5)
        b.move(FN3, FN4)
        b.move(FN2, FN3)
        b.move(FN1, FN2)
        b.move(FN0, FN1)
        b.move(FVAL, FN0)
        b.clear(SN5)
        b.move(SN4, SN5)
        b.move(SN3, SN4)
        b.move(SN2, SN3)
        b.move(SN1, SN2)
        b.move(SN0, SN1)
        b.clear(SN0)
        b.copy(NEG, SN0, SCRATCH)

        # Operando decimal (escala 10^-4) para el camino caliente de geometría.
        digitos.aplicar_signo(b, D_PARSE, NEG, D_WORK, d=D_D)
        for i in range(5, 0, -1):
            dcopia(D_OP[i], D_OP[i - 1])
        dcopia(D_OP[0], D_PARSE)
        dcero(D_PARSE)
        geo_pon('NG', NEG)
        geo_corre('empuja')

        dash_termina_num()
        b.clear(IN_NUM)
        b.clear(NEG)
        b.clear(FRAC)
        b.clear(FCNT)
        b.clear(FVAL)
        b.set(HADNUM, 1)

    def multiplicar_por_10(cell):
        b.clear(MUL)
        b.copy(cell, MUL, SCRATCH)
        b.clear(cell)
        b.repeat(MULC, 10, lambda: b.copy(MUL, cell, SCRATCH))
        b.clear(MUL)

    def multiplicar_entero_y_sumar():
        multiplicar_por_10(NUM)
        b.copy(D, NUM, SCRATCH)

    def saturar_num():
        b.set(NUM, MAX_NUM)

    def handle_digit_int():
        digitos.acumular_digito_entero(b, D_PARSE, D, D_WORK,
                                       d=D_D, f=D_F)
        lt_parser(b, NUM, C1M, G1)
        b.is_zero(G1, G2, PLT0, SCRATCH)
        def num_pequeno():
            multiplicar_entero_y_sumar()
        b.if_(G1, num_pequeno)
        b.if_(G2, saturar_num)
        b.clear(G2)

    def handle_digit_frac():
        lt_parser(b, FCNT, C2, G1)
        def acumula():
            f0 = tmp('hd_f0')
            f1 = tmp('hd_f1')
            b.clear(f0)
            b.clear(f1)
            b.eq_char(FCNT, 0, f0, PLT0, PLT1)
            b.eq_char(FCNT, 1, f1, PLT0, PLT1)
            b.if_(f0, lambda: digitos.acumular_digito_fraccion(
                b, D_PARSE, D, 1, D_WORK, d=D_D, f=D_F))
            b.if_(f1, lambda: digitos.acumular_digito_fraccion(
                b, D_PARSE, D, 2, D_WORK, d=D_D, f=D_F))
            multiplicar_por_10(FVAL)
            b.copy(D, FVAL, SCRATCH)
            b.add(FCNT, 1)
        b.if_(G1, acumula)
        b.clear(G1)

    def handle_digit():
        geo_pon('DG', D)
        geo_pon('FR', FRAC)
        geo_corre('cifra')
        for k in (3, 4):        # las dos primeras las pone handle_digit_frac
            b.eq_char(geo('DD'), k, G7, PLT0, PLT1)
            b.if_(G7, lambda k=k: digitos.acumular_digito_fraccion(
                b, D_PARSE, D, k, D_WORK, d=D_D, f=D_F))
        b.set(IN_NUM, 1)
        b.is_zero(FRAC, G7, PLT0, SCRATCH)
        b.is_nonzero(FRAC, G8, PLT0, SCRATCH)
        b.if_(G7, handle_digit_int)
        b.if_(G8, handle_digit_frac)


    def lt_color(a, bval, out):
        b.lt(a, bval, out, CV_LT0, CV_LT1, CV_LT2, scratch=CV_LT3)

    def div_small(src, divisor, divisor_cell, out):
        b.clear(out)
        b.clear(DIV_R)
        b.copy(src, DIV_R, SCRATCH)
        b.set(DIV_LOOP, 1)

        def paso_division():
            b.clear(DIV_LOOP)
            lt_color(DIV_R, divisor_cell, DIV_LESS)
            b.is_zero(DIV_LESS, DIV_GE, DIV_T0, SCRATCH)
            def resta():
                b.sub(DIV_R, divisor)
                b.add(out, 1)
                b.set(DIV_LOOP, 1)
            b.if_(DIV_GE, resta)

        b.while_(DIV_LOOP, paso_division)
        b.clear(DIV_R)
        b.clear(DIV_LOOP)
        b.clear(DIV_LESS)
        b.clear(DIV_GE)
        b.clear(DIV_T0)
        b.clear(DIV_T1)
        b.clear(DIV_T2)
        b.clear(DIV_TMP)

    def operando_a_byte(idx, dest):
        """Operando de color (0 es el último), de 0..1 a 0..255"""
        geo_corre('a_byte', idx)
        geo_saca('BYTE', dest)

    def _defectos():
        """DEF_GRIS, DEF_RGB y DEF_CMYK: dónde está escrito el espacio que los
        recursos vigentes ponen en lugar del del dispositivo, o 0 (§8.6.5.6)"""
        c = pars.c
        b.clear(c['DEF_RES'])
        b.copy(F_CUR_RES, c['DEF_RES'], SCRATCH)
        for _, n in _DEVICE:
            b.clear(c[n])
        pars.scan_key_dict('DEF_RES', b'/ColorSpace', 'RT_POS', 'DEF_HAY')

        def uno():
            for i, (_, n) in enumerate(_DEVICE):
                clave = b'Default' + n[4:].replace('GRIS', 'Gray').encode()
                pars.igual('DEF_I', i + 1, 'DEF_SI')
                pars.si('DEF_SI', lambda clave=clave: (
                    pars.poner('RT_NHASH', cp.resumen_nombre(clave)),
                    pars.poner('RT_NLEN', len(clave))))
            pars.copiar('DEF_RES', 'RT_RES')
            pars.emitir_localizar_recurso_runtime(b'ColorSpace', 'RT_RES')

            def esta():
                pars.emitir_pos_objeto_runtime('RT_POS')
                pars.leer_pdf('RT_POS', 'RT_C')
                # un nombre sería el mismo espacio, u otro sin definir
                pars.igual('RT_C', 91, 'DEF_HAY')

                def lista():
                    for i, (_, n) in enumerate(_DEVICE):
                        pars.igual('DEF_I', i + 1, 'DEF_SI')
                        pars.si('DEF_SI', lambda n=n: pars.copiar(
                            'RT_POS', n))
                pars.si('DEF_HAY', lista)
            pars.si('RT_OK', esta)
            b.sub(c['DEF_I'], 1)

        def hay():
            pars.poner('DEF_I', len(_DEVICE))
            b.while_(c['DEF_I'], uno)
        pars.si('DEF_HAY', hay)
        for n, (_, d) in zip(('FPA', 'FPB', 'FPC'), _DEVICE):
            fun_pon(n, c[d])
        fun_corre('pone_defectos')

    def defectos():
        c = pars.c
        b.clear(c['DEF_AHORA'])
        b.copy(F_CUR_RES, c['DEF_AHORA'], SCRATCH)
        pars.celdas_iguales('DEF_AHORA', 'DEF_RES', 'DEF_VISTO')
        pars.no('DEF_VISTO', 'DEF_BUSCA')
        pars.si('DEF_BUSCA', lambda: pars.subprograma('defectos', _defectos))

    pars.defectos = defectos

    def _por_defecto():
        """El color DEF_K (1 gris, 2 RGB, 3 CMYK) para el relleno, o para el trazo
        con DEF_TRAZO, por DEF_D, que lo sustituye; con DEF_INI, el inicial."""
        c = pars.c

        color = [c['DEF_C%d' % k] for k in range(3)]
        pars.no('DEF_INI', 'DEF_NUM')
        pars.si('DEF_NUM', lambda: fun_color(c['DEF_D'], color,
                                             fun_operando))
        pars.si('DEF_INI', lambda: fun_color(c['DEF_D'], color, None))
        pars.no('DEF_TRAZO', 'DEF_NUM')

        def pone(ident, tipo, desc, dst):
            b.clear(ident)
            b.add(ident, RUNTIME_CS_ID)
            b.clear(tipo)
            b.copy(c['DEF_K'], tipo, SCRATCH)
            b.sub(tipo, 1)
            b.clear(desc)
            b.copy(c['DEF_D'], desc, SCRATCH)
            for de, a in zip(color, dst):
                b.clear(a)
                b.copy(de, a, SCRATCH)

        def relleno():
            pone(CS_FILL_ID, CS_FILL_TIPO, CS_FILL_DESC, (CR, CG, CB))
            b.clear(PATRON_ID)
            b.clear(c['SH_PATRON'])
            txn_paleta()

        def trazo():
            pone(CS_STROKE_ID, CS_STROKE_TIPO, CS_STROKE_DESC, (TR, TG, TB))
            b.clear(geo('TPH'))
        pars.si('DEF_NUM', relleno)
        pars.si('DEF_TRAZO', trazo)
        b.clear(HADNUM)
        pars.poner('DEF_SI', 1)

    def por_defecto(k, trazo, inicial=False):
        defectos()
        pars.poner('DEF_SI', 0)
        pars.copiar(_DEVICE[k - 1][1], 'DEF_D')

        def hay():
            pars.poner('DEF_K', k)
            pars.poner('DEF_TRAZO', int(trazo))
            pars.poner('DEF_INI', int(inicial))
            pars.subprograma('por_defecto', _por_defecto)
        pars.si('DEF_D', hay)

    def con_defecto(k, trazo, normal):
        por_defecto(k, trazo)
        pars.no('DEF_SI', 'DEF_NO')
        pars.si('DEF_NO', normal)

    def apply_color():
        con_defecto(2, False, _apply_color)

    def apply_stroke_color():
        con_defecto(2, True, _apply_stroke_color)

    def apply_gray(trazo=False):
        con_defecto(1, trazo, lambda: _apply_gray(trazo))

    def apply_cmyk(trazo=False):
        con_defecto(3, trazo, lambda: _apply_cmyk(trazo))

    def _apply_color():
        operando_a_byte(2, CR)
        operando_a_byte(1, CG)
        operando_a_byte(0, CB)
        b.clear(CS_FILL_ID); b.add(CS_FILL_ID, id_rgb)
        b.clear(CS_FILL_TIPO); b.add(CS_FILL_TIPO, 1)
        b.clear(PATRON_ID)
        b.clear(pars.c['SH_PATRON'])
        txn_paleta()
        b.clear(HADNUM)

    def _apply_stroke_color():
        operando_a_byte(2, TR)
        operando_a_byte(1, TG)
        operando_a_byte(0, TB)
        b.clear(CS_STROKE_ID); b.add(CS_STROKE_ID, id_rgb)
        b.clear(CS_STROKE_TIPO); b.add(CS_STROKE_TIPO, 1)
        b.clear(geo('TPH'))
        b.clear(HADNUM)

    def _apply_gray(trazo=False):
        dest = TR if trazo else CR
        operando_a_byte(0, dest)
        if trazo:
            b.clear(TG)
            b.copy(TR, TG, SCRATCH)
            b.clear(TB)
            b.copy(TR, TB, SCRATCH)
        else:
            b.clear(CG)
            b.copy(CR, CG, SCRATCH)
            b.clear(CB)
            b.copy(CR, CB, SCRATCH)
        if trazo:
            b.clear(geo('TPH'))
            b.clear(CS_STROKE_ID); b.add(CS_STROKE_ID, id_gray)
            b.clear(CS_STROKE_TIPO)
        else:
            b.clear(CS_FILL_ID); b.add(CS_FILL_ID, id_gray)
            b.clear(CS_FILL_TIPO)
            b.clear(PATRON_ID)
            b.clear(pars.c['SH_PATRON'])
            txn_paleta()
        b.clear(HADNUM)

    def tintas_a_rgb(cuatro, dst):
        """DeviceCMYK a RGB, de celdas a celdas"""
        for n, x in zip(('FKR', 'FKG', 'FKB', 'FKW'), cuatro):
            fun_pon(n, x)
        fun_corre('_cmyk_a_rgb')
        for n, x in zip(('FKR', 'FKG', 'FKB'), dst):
            fun_saca(n, x)

    pars.tintas = tintas_a_rgb

    def _apply_cmyk(trazo=False):
        operando_a_byte(3, CC)
        operando_a_byte(2, MM)
        operando_a_byte(1, YY)
        operando_a_byte(0, KK)
        if trazo:
            tintas_a_rgb((CC, MM, YY, KK), (TR, TG, TB))
            b.clear(geo('TPH'))
            b.clear(CS_STROKE_ID); b.add(CS_STROKE_ID, id_cmyk)
            b.clear(CS_STROKE_TIPO); b.add(CS_STROKE_TIPO, 2)
        else:
            tintas_a_rgb((CC, MM, YY, KK), (CR, CG, CB))
            b.clear(CS_FILL_ID); b.add(CS_FILL_ID, id_cmyk)
            b.clear(CS_FILL_TIPO); b.add(CS_FILL_TIPO, 2)
            b.clear(PATRON_ID)
            b.clear(pars.c['SH_PATRON'])
            txn_paleta()
        b.clear(HADNUM)

    def apply_width():
        b.clear(LW)
        b.is_zero(SN0, G1, PLT0, SCRATCH)
        b.if_(G1, lambda: b.copy(N0, LW, SCRATCH))
        geo_corre('grosor')
        b.clear(HADNUM)

    def apply_rect():
        """Transforma el rectángulo pendiente por la CTM y guarda su caja en píxeles.

        Geometría decimal por dígitos: x, y, w, h son las tiras D_OP[3..0],
        la CTM y las escalas son tiras decimales. Se transforman las cuatro
        esquinas, se calcula la caja mínima/máxima, se multiplica por la
        escala de pantalla, se recorta a la página y se redondea al píxel
        con muestreo central (digitos.a_pixel).
        """
        x, y, w, h = D_OP[3], D_OP[2], D_OP[1], D_OP[0]
        x2 = dtmp('ar_x2')
        y2 = dtmp('ar_y2')
        tx = dtmp('ar_tx')
        ty = dtmp('ar_ty')
        minx = dtmp('ar_minx')
        maxx = dtmp('ar_maxx')
        miny = dtmp('ar_miny')
        maxy = dtmp('ar_maxy')
        dsuma(x2, x, w)
        dsuma(y2, y, h)
        esquinas = ((x, y), (x2, y), (x2, y2), (x, y2))
        for i, (xs, ys) in enumerate(esquinas):
            dapply_ctm(xs, ys, tx, ty)
            if i == 0:
                dcopia(minx, tx)
                dcopia(maxx, tx)
                dcopia(miny, ty)
                dcopia(maxy, ty)
            else:
                d_actualiza_min(tx, minx)
                d_actualiza_max(tx, maxx)
                d_actualiza_min(ty, miny)
                d_actualiza_max(ty, maxy)

        def a_pixel_axis(src, escala, max_s, out_cell):
            dmul(tx, src, escala)
            dclamp_nonneg(tx, max_s, ty)
            da_pixel(ty, out_cell)

        gx0 = ptmp('ar_gx0')
        gx1 = ptmp('ar_gx1')
        gy0 = ptmp('ar_gy0')
        gy1 = ptmp('ar_gy1')
        a_pixel_axis(minx, D_SCALEX, D_WPX, gx0)
        a_pixel_axis(maxx, D_SCALEX, D_WPX, gx1)
        a_pixel_axis(miny, D_SCALEY, D_HPX, gy0)
        a_pixel_axis(maxy, D_SCALEY, D_HPX, gy1)
        b.clear(PX0)
        b.copy(gx0, PX0, SCRATCH)
        b.clear(PX1)
        b.copy(gx1, PX1, SCRATCH)
        b.clear(PY0)
        b.copy(gy0, PY0, SCRATCH)
        b.clear(PY1)
        b.copy(gy1, PY1, SCRATCH)
        b.clear(HADNUM)

    def append_shape(trazo=False):
        f1, f2, f3 = tmp('as_f1'), tmp('as_f2'), tmp('as_f3')
        f4, f5, t0 = tmp('as_f4'), tmp('as_f5'), tmp('as_t0')
        aeff = None
        if trazo:
            aeff = tmp('as_ae')
            alfa_trazo_efectiva(aeff)
        fx_lt(PX0, PX1, f1)
        fx_lt(PY0, PY1, f2)
        b.and_(f1, f2, f3, t0)
        fx_lt(NFORMAS, C16, f4)
        b.and_(f3, f4, f5, t0)
        sx0 = tmp('as_sx0')
        sy0 = tmp('as_sy0')
        sy1 = tmp('as_sy1')
        sw = tmp('as_sw')
        sh = tmp('as_sh')
        cla = tmp('as_cla')
        clb = tmp('as_clb')

        def si_valido():
            b.clear(sx0)
            b.copy(PX0, sx0, SCRATCH)
            b.clear(sw)
            b.copy(PX1, sw, SCRATCH)
            b.sub_cell(sw, sx0, t0)
            b.clear(sy0)
            b.copy(Hpx, sy0, SCRATCH)
            b.sub_cell(sy0, PY1, t0)
            b.clear(sy1)
            b.copy(Hpx, sy1, SCRATCH)
            b.sub_cell(sy1, PY0, t0)
            b.clear(sh)
            b.copy(sy1, sh, SCRATCH)
            b.sub_cell(sh, sy0, t0)
            if trazo:
                fz = tmp('as_fz')
                b.clear(cla)
                d_ancho_px(False, cla)
                b.is_zero(cla, fz, t0, SCRATCH)
                b.if_(fz, lambda: b.set(cla, 1))
                b.clear(clb)
                d_ancho_px(True, clb)
                b.is_zero(clb, fz, t0, SCRATCH)
                b.if_(fz, lambda: b.set(clb, 1))
                b.clear(fz)

            pal = tmp('as_pal')
            if trazo:
                b.clear(_patron_bf.C['CUR_INV_OK'])
            else:
                _patron_bf.calcular_inv_fill(
                    b, _patron_bf.DEF_CTM, SCALEX, SCALEY, Hpx, PATRON_ID)

            def guardar():
                if trazo:
                    txn_color_a_paleta(TR, TG, TB, pal)
                else:
                    txn_color_a_paleta(CR, CG, CB, pal)
                for k in range(K):
                    b.eq_char(NFORMAS, k, F1, PLT0, PLT1)

                    def copiar(k=k):
                        b.clear(slot(k, SPAL))
                        b.copy(pal, slot(k, SPAL), SCRATCH)
                        b.clear(slot(k, SX0))
                        b.copy(sx0, slot(k, SX0), SCRATCH)
                        b.clear(slot(k, SW))
                        b.copy(sw, slot(k, SW), SCRATCH)
                        b.clear(slot(k, SY0))
                        b.copy(sy0, slot(k, SY0), SCRATCH)
                        b.clear(slot(k, SY1))
                        b.copy(sy1, slot(k, SY1), SCRATCH)
                        if trazo:
                            b.clear(slot(k, SR))
                            b.copy(TR, slot(k, SR), SCRATCH)
                            b.clear(slot(k, SG))
                            b.copy(TG, slot(k, SG), SCRATCH)
                            b.clear(slot(k, SB))
                            b.copy(TB, slot(k, SB), SCRATCH)
                            b.clear(slot(k, SLWX))
                            b.copy(cla, slot(k, SLWX), SCRATCH)
                            b.clear(slot(k, SLWY))
                            b.copy(clb, slot(k, SLWY), SCRATCH)
                            b.set(slot(k, SKIND), 1)
                        else:
                            b.clear(slot(k, SR))
                            b.copy(CR, slot(k, SR), SCRATCH)
                            b.clear(slot(k, SG))
                            b.copy(CG, slot(k, SG), SCRATCH)
                            b.clear(slot(k, SB))
                            b.copy(CB, slot(k, SB), SCRATCH)
                            b.clear(slot(k, SLWX))
                            b.clear(slot(k, SLWY))
                            b.clear(slot(k, SKIND))
                            f_psh = tmp('as_psh')
                            b.clear(f_psh)
                            b.copy(pars.c['SH_PATRON'], f_psh, SCRATCH)
                            def es_psh():
                                b.set(slot(k, SKIND), 5)
                            b.if_(f_psh, es_psh)
                        b.clear(slot(k, SPREF))
                        b.clear(slot(k, S_ES_IMG))
                        for dst_c, src_c in (
                                (SK_CLIPX0, CLIP_X0), (SK_CLIPY0, CLIP_Y0),
                                (SK_CLIPX1, CLIP_X1), (SK_CLIPY1, CLIP_Y1),
                                (SK_CLIP_NIVEL, CP_NIVEL),
                                (SK_ALFA, aeff if trazo else CA_FILL),
                                (SK_BLEND, BLEND_ID), (SK_SMASK, SMASK_ID)):
                            b.clear(slot(k, dst_c))
                            b.copy(src_c, slot(k, dst_c), SCRATCH)
                        b.clear(slot(k, WLEFT))
                        b.clear(slot(k, WREM))
                        b.clear(slot(k, WAY))
                        _patron_bf.guardar_slot_fill(b, k, PATRON_ID)

                    b.if_(F1, copiar)
                b.add(NFORMAS, 1)

            b.if_(f3, guardar)

        b.if_(f5, si_valido)

    def apply_cm():
        """CTM = [a b c d e f] x CTM, con los operandos ya en la geometría.

        Las tiras D_CTM y la CTM 8.8 (texto, imágenes, ranuras) se sacan de
        la precisa.
        """
        geo_corre('concatena')
        geo_a_tiras()
        b.clear(HADNUM)

    def d_serializar_estado():
        """CTM precisa y grosor -> 14 celdas signo/magnitud (q)."""
        for i in range(6):
            geo_saca('CT%dS' % i, D_SAVE[2 * i])
            geo_saca('CT%dM' % i, D_SAVE[2 * i + 1])
        b.clear(D_SAVE[12])
        geo_saca('ANCHO8', D_SAVE[13])

    def d_restaurar_estado():
        """Las 14 celdas de la pila -> CTM precisa, grosor y tiras (Q)."""
        for i in range(6):
            geo_pon('CT%dS' % i, D_SAVE[2 * i])
            geo_pon('CT%dM' % i, D_SAVE[2 * i + 1])
        geo_pon('ANCHO8', D_SAVE[13])
        geo_a_tiras(grosor=True)

    def guardar_estado_en(d):
        base = GSTATE_BASE + d * GSTATE_STRIDE
        for off in range(12):
            b.clear(base + off)
            b.copy(D_SAVE[off], base + off, SCRATCH)
        colores = [CR, CG, CB, TR, TG, TB, LW]
        for j, src in enumerate(colores):
            off = 12 + j
            b.clear(base + off)
            b.copy(src, base + off, SCRATCH)
        b.clear(base + 19)
        b.copy(D_SAVE[12], base + 19, SCRATCH)
        b.clear(base + 20)
        b.copy(D_SAVE[13], base + 20, SCRATCH)
        b.clear(base + 21)
        b.copy(LCAP, base + 21, SCRATCH)
        guardar_gs2_en(d)
        # Pila propia del modelo gráfico extendido (los guiones, en el pintor).
        gbase = GX_STACK_BASE + d * GX_STACK_STRIDE
        for off, src in enumerate(GX_STACK_SRC):
            b.clear(gbase + off)
            b.copy(src, gbase + off, SCRATCH)
        # El estado de texto (parámetros del GPU PDF) también se apila.
        tbase = TQG_BASE + d * TQG_STRIDE
        for off, src in enumerate(TQG_CELDAS):
            b.clear(tbase + off)
            b.copy(src, tbase + off, SCRATCH)

    def cargar_estado_de(d):
        base = GSTATE_BASE + d * GSTATE_STRIDE
        for off in range(12):
            b.clear(D_SAVE[off])
            b.copy(base + off, D_SAVE[off], SCRATCH)
        colores = [CR, CG, CB, TR, TG, TB, LW]
        for j, dst in enumerate(colores):
            off = 12 + j
            b.clear(dst)
            b.copy(base + off, dst, SCRATCH)
        b.clear(D_SAVE[12])
        b.copy(base + 19, D_SAVE[12], SCRATCH)
        b.clear(D_SAVE[13])
        b.copy(base + 20, D_SAVE[13], SCRATCH)
        b.clear(LCAP)
        b.copy(base + 21, LCAP, SCRATCH)
        cargar_gs2_de(d)
        gbase = GX_STACK_BASE + d * GX_STACK_STRIDE
        for off, dst in enumerate(GX_STACK_SRC):
            b.clear(dst)
            b.copy(gbase + off, dst, SCRATCH)
        tbase = TQG_BASE + d * TQG_STRIDE
        for off, dst in enumerate(TQG_CELDAS):
            b.clear(dst)
            b.copy(tbase + off, dst, SCRATCH)

    _pin_texto = {}

    def pin_corre(metodo):
        """Ejecuta un método del pintor; el puntero vuelve donde estaba."""
        if metodo not in _pin_texto:
            _pin_texto[metodo] = PIN.trozo(getattr(PIN, metodo))
        b.at(PINTOR_LOG)
        b.emit(_pin_texto[metodo])

    _fotos_texto = {}

    def fotos_corre(metodo):
        if metodo not in _fotos_texto:
            _fotos_texto[metodo] = PIN.trozo(getattr(FOTOS, metodo))
        b.at(PINTOR_LOG)
        b.emit(_fotos_texto[metodo])

    fuentes_rt.fo = SimpleNamespace(pon=pin_pon, saca=pin_saca, corre=fotos_corre)

    def cmaps_corre(metodo):
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(metodo))
    texto_rt.cm = SimpleNamespace(pon=pin_pon, saca=pin_saca, celda=pin,
                                  corre=cmaps_corre, cmaps=CMAPS, base=CMAPS_LOG)

    _patron_bf.PINTOR = SimpleNamespace(
        pin=pin, pon=pin_pon, saca=pin_saca, corre=pin_corre,
        color=fun_color, fun=fun, dato=fun_pon, orden=fun_corre)

    def pin_orden(puntos='MNO'):
        """Lleva OPC y los puntos de la geometría al pintor y ejecuta la orden."""
        pin_pon('OP', geo('OPC'))
        for p in puntos:
            pin_pon('PAQ' + p, geo('PAQ' + p))
        pin_corre('orden_paquete')

    def apply_re():
        """re: camino exacto para el pintor y, si hace falta, para una ranura."""
        geo_corre('rectangulo')
        b.set(geo('OPC'), 5)
        pin_orden()
        para_ranura(re_de_ranura)
        b.clear(HADNUM)

    def para_ranura(f):
        """La geometría en píxeles enteros solo la usa un relleno con patrón
        que el pintor no sepa repetir (ver `ejecuta_pintado`)."""
        p_if(PATRON_ID, f)

    def re_de_ranura():
        apply_rect()
        x, y = D_OP[3], D_OP[2]
        x2, y2 = dtmp('ar_x2'), dtmp('ar_y2')
        tx, ty = dtmp('ar_tx'), dtmp('ar_ty')
        # los cuatro lados, por si el camino acaba en una ranura con más figuras
        esq = []
        for i, (xs, ys) in enumerate(((x, y), (x2, y), (x2, y2), (x, y2))):
            ex, ey = ptmp('ar_ex%d' % i), ptmp('ar_ey%d' % i)
            dtransform(xs, ys, tx, ty)
            for t, lim, o in ((tx, D_WPX, ex), (ty, D_HPX, ey)):
                dclamp_nonneg(t, lim, dtmp('ar_ec'))
                da_pixel(dtmp('ar_ec'), o)
            esq.append((ex, ey))
        for i in range(4):
            for o, d in zip((PEND_X0, PEND_Y0, PEND_X1, PEND_Y1),
                            esq[i] + esq[(i + 1) % 4]):
                p_set(o, d)
            b.clear(PEND_IMP)
            cam_anadir_segmento()
        b.add(CAM_NRE, 1)

    pars._asegurar_celdas('Q_PISO')

    def guardar_estado_inicial():
        """Un q propio debajo de los del contenido, que no lo pueden sacar."""
        push_state()
        b.clear(pars.c['Q_PISO'])
        b.set(pars.c['Q_PISO'], 1)

    def cerrar_estado():
        """Fin de un contenido: suelta los q sin cerrar y repone el de fuera."""
        b.clear(GSDEPTH)
        b.copy(pars.c['Q_PISO'], GSDEPTH, SCRATCH)
        b.clear(pars.c['Q_PISO'])
        pop_state()

    def anota_guion(celda):
        pin_pon('GVAL', celda)
        pin_corre('guion_mete')
    anotaciones.g = SimpleNamespace(
        pon=geo_pon, corre=geo_corre, celda=geo, guion=anota_guion,
        sin_guiones=lambda: pin_corre('guion_vacia'),
        estado_inicial=lambda: estado_inicial())

    def estado_inicial():
        """Vuelve al estado gráfico con que empezó la página."""
        cerrar_estado()
        guardar_estado_inicial()

    # El último hueco de la pila sirve para todos los niveles que no caben: se
    # llevan a la tabla del pintor al guardarlos y se traen al reponerlos.
    ULTIMO_Q = GSTATE_MAX - 1

    def hondura_cabe(f):
        tope = ptmp('gs_tope')
        b.set(tope, _pintor.MAX_Q)
        fx_lt(GSDEPTH, tope, f)

    def hueco_q():
        """(hueco de la pila, 1 si es el compartido) del nivel GSDEPTH"""
        hueco, comp, tope = (ptmp('gs_hueco'), ptmp('gs_comp'),
                             ptmp('gs_ultimo'))
        b.set(tope, ULTIMO_Q - 1)
        b.clear(comp)
        fx_lt(tope, GSDEPTH, comp)
        b.clear(hueco)
        b.copy(GSDEPTH, hueco, SCRATCH)
        b.if_(comp, lambda: b.set(hueco, ULTIMO_Q))
        b.clear(comp)
        fx_lt(tope, GSDEPTH, comp)
        return hueco, comp

    def celdas_compartidas():
        d = ULTIMO_Q
        cs = [base + d * paso + i for base, paso, n in (
            (GSTATE_BASE, GSTATE_STRIDE, 22), (GS2_BASE, GS2_STRIDE, 23),
            (GX_STACK_BASE, GX_STACK_STRIDE, GX_STACK_STRIDE),
            (TQG_BASE, TQG_STRIDE, TQG_STRIDE)) for i in range(n)]
        cs += [geo('QP%d' % (9 * d + i)) for i in range(9)]
        assert len(cs) <= _pintor.IGUALES
        return cs

    def lleva_compartido():
        for k, c in enumerate(celdas_compartidas()):
            pin_pon('GVAL', c)
            b.at(PINTOR_LOG)
            b.emit(PIN.trozo(lambda: PIN.pila_guarda(k)))

    def trae_compartido():
        for k, c in enumerate(celdas_compartidas()):
            b.at(PINTOR_LOG)
            b.emit(PIN.trozo(lambda: PIN.pila_lee(k)))
            pin_saca('GVAL', c)

    def push_state():
        f = tmp('gs_pf')
        t0, t1 = tmp('gs_pt0'), tmp('gs_pt1')
        hondura_cabe(f)

        def cuerpo():
            d_serializar_estado()
            pars.copiar('FR_PIDE', 'FR_Q')
            pars.si_cero('FR_Q', lambda: pars.copiar('FR_PUESTA', 'FR_Q'))
            hueco, comp = hueco_q()
            for d in range(GSTATE_MAX):
                fd = tmp('gs_pd%d' % d)
                b.eq_char(hueco, d, fd, t0, t1)
                b.if_(fd, lambda d=d: guardar_estado_en(d))
            pin_pon('GNIV', GSDEPTH)
            b.if_(comp, lleva_compartido)
            pin_corre('guion_guarda')
            # lo que recorte dentro de este q no pisa la máscara de fuera
            # (en el grupo de una máscara se empieza sin recorte y con niveles
            # de fuera ocupados: el suelo nunca baja)
            sube = ptmp('ps_sube')
            fx_lt(CLIP_NIVEL_BASE, CP_NIVEL, sube)
            b.if_(sube, lambda: (
                b.clear(CLIP_NIVEL_BASE),
                b.copy(CP_NIVEL, CLIP_NIVEL_BASE, SCRATCH)))
            b.clear(CAPA_BASE)
            b.copy(CAPA_USO, CAPA_BASE, SCRATCH)

        b.if_(f, cuerpo)
        # un q que ya no cabe también cuenta: su Q no toca los de fuera
        b.add(GSDEPTH, 1)
        b.clear(HADNUM)

    # Un `q` justo detrás de otro no guarda nada nuevo: se cuenta y ya está.
    Q_SEGUIDO, Q_OTRO = ptmp('gs_seguido'), ptmp('gs_otro')

    def op_q():
        nuevo, va = ptmp('gs_nuevo'), ptmp('gs_va')
        b.clear(va)

        def cuenta():
            pin_pon('GNIV', GSDEPTH)
            pin_corre('iguales_suma')
            pin_saca('GVAL', va)
            b.clear(HADNUM)
        p_if(Q_SEGUIDO, cuenta)
        b.is_zero(va, nuevo, PT, SCRATCH)
        b.if_(nuevo, push_state)
        b.set(Q_OTRO, 1)

    def op_Q():
        quedan, suyo = ptmp('gs_quedan'), ptmp('gs_suyo')
        b.clear(quedan)

        def mira():
            pin_pon('GNIV', GSDEPTH)
            pin_corre('iguales_lee')
            pin_saca('GVAL', quedan)
        b.clear(suyo)
        fx_lt(pars.c['Q_PISO'], GSDEPTH, suyo)
        b.if_(suyo, mira)
        pop_state()

        def otra_vez():
            push_state()
            pin_pon('GNIV', GSDEPTH)
            pin_pon('GVAL', quedan)
            pin_corre('iguales_pone')
        p_if(quedan, otra_vez)

    def pop_state():
        """Q: no baja del nivel en que empezó el contenido en curso."""
        f, hay = tmp('gs_qf'), ptmp('gs_qhay')
        t0, t1 = tmp('gs_qt0'), tmp('gs_qt1')

        def cuerpo():
            if lienzo is not None and hasattr(lienzo, 'volcar_diferido'):
                lienzo.volcar_diferido(b)
            fd = tmp('gs_qd0')
            hueco, comp = hueco_q()
            pin_pon('GNIV', GSDEPTH)
            b.if_(comp, trae_compartido)
            for d in range(GSTATE_MAX):
                b.eq_char(hueco, d, fd, t0, t1)
                b.if_(fd, lambda d=d: cargar_estado_de(d))
            pin_corre('guion_repone')
            pin_corre('repone_planos')
            d_restaurar_estado()
            pars.copiar('FR_Q', 'FR_PIDE')

        def baja():
            b.sub(GSDEPTH, 1)
            hondura_cabe(f)
            b.if_(f, cuerpo)

        fx_lt(pars.c['Q_PISO'], GSDEPTH, hay)
        b.if_(hay, baja)
        b.clear(HADNUM)

    # ------------------------------------------------------------------
    # Modelo de color / transparencia / clips (integracion con color_pdf)
    # ------------------------------------------------------------------
    def hclear(*nombres):
        for nombre in nombres:
            b.clear(HC[nombre])

    def hcopy(dst, src):
        b.clear(dst)
        b.copy(src, dst, HC['sc'])

    def hlt(a, bval, out):
        hclear('l1', 'l2', 'l3', 'l4')
        b.lt(a, bval, out, HC['l1'], HC['l2'], HC['l3'], scratch=HC['l4'])

    def hsub(dst, src):
        hclear('sc')
        b.sub_cell(dst, src, HC['sc'])

    def h_and(a, bv, out):
        hclear('sc')
        b.and_(a, bv, out, HC['sc'])

    def h_or(a, bv, out):
        hclear('sc')
        b.or_(a, bv, out, HC['sc'])

    def h_not(a, out):
        hclear('aux0', 'sc')
        b.not_(a, out, HC['aux0'], HC['sc'])

    def h_eq(a, bcell, out):
        hlt(a, bcell, HC['f0'])
        hlt(bcell, a, HC['f1'])
        h_or(HC['f0'], HC['f1'], HC['f2'])
        h_not(HC['f2'], out)

    def h_char_in(cell, valores, out):
        b.clear(out)
        for v in valores:
            fl = HC['f0']
            b.eq_char(cell, v, fl, HC['t0'], HC['t1'])
            b.if_(fl, lambda: b.set(out, 1))

    def actualizar_clip_pixel_ok(idx_cell):
        """CLIP_PIX_OK = 1 si no hay mascara general o mask[idx] >= 8."""
        b.clear(CLIP_PIX_OK)
        fgen = HC['f0']
        b.is_nonzero(Lcam.c('CLIP_GEN'), fgen, HC['t0'], SCRATCH)

        def con_mascara():
            _cobertura._clip_leer(b, Lcam, idx_cell, CLIP_MASKVAL)
            hlt(CLIP_MASKVAL, Lcam.c('K_8'), HC['f1'])
            h_not(HC['f1'], HC['f2'])
            hcopy(CLIP_PIX_OK, HC['f2'])

        fno = HC['f3']
        h_not(fgen, fno)

        def sin_mascara():
            b.set(CLIP_PIX_OK, 1)

        b.if_(fgen, con_mascara)
        b.if_(fno, sin_mascara)

    def pixel_en_clip_slot(k, out):
        """out = (clip de la ranura k contiene XCOL,Y); conserva el estado.

        Exige el rectangulo del clip (SK_CLIPX0..Y1) y la mascara general de
        recorte del pixel actual (CLIP_PIX_OK, precalculada una vez por
        pixel por `actualizar_clip_pixel_ok`).  Ya no hay tope de versiones
        ni de aristas: el clip general se interseca en la mascara.
        """
        hclear('a', 'b', 'c', 'd', 'e', 'f', 'g')
        # XCOL >= CLIP_X0  <=>  no (XCOL < CLIP_X0)
        hlt(XCOL, slot(k, SK_CLIPX0), HC['t0'])
        h_not(HC['t0'], HC['a'])
        hlt(XCOL, slot(k, SK_CLIPX1), HC['b'])
        hlt(Y, slot(k, SK_CLIPY0), HC['t0'])
        h_not(HC['t0'], HC['c'])
        hlt(Y, slot(k, SK_CLIPY1), HC['d'])
        hclear('e', 'f')
        h_and(HC['a'], HC['b'], HC['e'])
        h_and(HC['c'], HC['d'], HC['f'])
        h_and(HC['e'], HC['f'], out)
        hclear('t0', 'aux0')
        b.is_nonzero(slot(k, SK_CLIP_NIVEL), HC['t0'], HC['aux0'], SCRATCH)

        def mascara():
            pin_pon('NVL', slot(k, SK_CLIP_NIVEL))
            pin_pon('PI', TXA_FBPOS)
            pin_corre('se_ve')
            pin_saca('VIS', CLIP_PIX_OK)
            hclear('aux0')
            h_and(out, CLIP_PIX_OK, HC['aux0'])
            hcopy(out, HC['aux0'])
        b.if_(HC['t0'], mascara)

    def pintar_si_clip(k, cond, body):
        """Ejecuta body si cond!=0 y el pixel cae en el clip de la ranura k."""
        # Primero la condicion (cobertura): si es 0 no hace falta evaluar el
        # clip de la ranura, que es lo caro (cuatro comparaciones y hlt).
        hclear('f2')
        hclear('aux1')
        b.is_nonzero(cond, HC['f2'], HC['aux1'], SCRATCH)
        def con_cond():
            pixel_en_clip_slot(k, HC['a'])
            hclear('b')
            h_and(HC['f2'], HC['a'], HC['b'])
            b.if_(HC['b'], body)
        b.if_(HC['f2'], con_cond)

    def aplicar_clip_pendiente():
        """Aplica W/W* pendiente al rectangulo/bbox del camino actual."""
        htrue = HC['f0']
        b.is_nonzero(CLIP_PEND, htrue, HC['t0'], SCRATCH)

        def cuerpo():
            # caja en celdas HC['bx0'], HC['by0'], HC['bx1'], HC['by1']
            fgen = HC['f1']
            b.is_nonzero(PATH_HAS, fgen, HC['t0'], SCRATCH)

            def bbox_rect():
                hcopy(HC['bx0'], PX0)
                hcopy(HC['bx1'], PX1)
                # Y se guarda en pantalla (arriba=0): Hpx - PY1 .. Hpx - PY0
                hcopy(HC['by0'], Hpx)
                hsub(HC['by0'], PY1)
                hcopy(HC['by1'], Hpx)
                hsub(HC['by1'], PY0)

            def bbox_general():
                fbig = HC['f6']
                b.is_nonzero(CAM_BIG, fbig, HC['t0'], SCRATCH)

                def caja_grande():
                    _cobertura.extension_a_celdas(
                        b, Lcam, HC['bx0'], HC['by0'],
                        HC['bx1'], HC['by1'])

                b.if_(fbig, caja_grande)
                fnb = HC['f7']
                b.is_zero(CAM_BIG, fnb, HC['t0'], SCRATCH)

                def caja_pequena():
                    # Cualquier camino general (con segmentos o sin ellos) se
                    # acumula en el acumulador denso: asi el clip no esta
                    # limitado a MAXE/MAXSEG aristas ni a CP_MAX versiones.
                    cam_preparar_para_camino()
                    cam_reproducir_segs()
                    _cobertura.extension_a_celdas(
                        b, Lcam, HC['bx0'], HC['by0'],
                        HC['bx1'], HC['by1'])

                b.if_(fnb, caja_pequena)
            b.if_(fgen, bbox_general)

            def bbox_rect_env():
                bbox_rect()
            # si no es general, rect (PATH_HAS se consumio en b.if_)
            fg2 = HC['f5']
            b.is_zero(PATH_HAS, fg2, HC['t0'], SCRATCH)
            b.if_(fg2, bbox_rect_env)

            # --- clip general por mascara de cobertura -------------------
            # Los caminos generales (con o sin segmentos) se intersecan en la
            # mascara W*H de la arena; no hay tope de versiones ni de aristas.
            # Antes de cambiar el clip se vuelcan las formas diferidas para
            # que conserven el clip con el que se pintaron.
            def clip_general():
                fN = HC['aux1']
                b.is_nonzero(NFORMAS, fN, HC['t0'], SCRATCH)

                def vuelca():
                    volcar_slots_canvas()

                b.if_(fN, vuelca)
                _cobertura.clip_ruta_a_mascara_rt(
                    b, Lcam, CLIP_PEND_EO,
                    HC['bx0'], HC['by0'], HC['bx1'], HC['by1'])
                b.add(CLIP_GENCNT, 1)
                b.clear(CAM_ACC_DIRTY)
                b.clear(F_CAP_OK)

            fgen2 = HC['f1']
            b.is_nonzero(PATH_HAS, fgen2, HC['t0'], SCRATCH)
            b.if_(fgen2, clip_general)

            def intersecta_rect():
                # intersectar con CLIP_X0..Y1 (el clip actual es [X0,X1)x[Y0,Y1))
                hlt(CLIP_X0, HC['bx0'], HC['f6'])
                b.if_(HC['f6'], lambda: hcopy(CLIP_X0, HC['bx0']))
                hlt(HC['bx1'], CLIP_X1, HC['f6'])
                b.if_(HC['f6'], lambda: hcopy(CLIP_X1, HC['bx1']))
                hlt(CLIP_Y0, HC['by0'], HC['f6'])
                b.if_(HC['f6'], lambda: hcopy(CLIP_Y0, HC['by0']))
                hlt(HC['by1'], CLIP_Y1, HC['f6'])
                b.if_(HC['f6'], lambda: hcopy(CLIP_Y1, HC['by1']))
                # vaciar si X0>=X1 o Y0>=Y1
                hlt(CLIP_X0, CLIP_X1, HC['f6'])
                h_not(HC['f6'], HC['f7'])

                def vacia_x():
                    b.clear(CLIP_X0); b.clear(CLIP_X1)

                b.if_(HC['f7'], vacia_x)
                hlt(CLIP_Y0, CLIP_Y1, HC['f6'])
                h_not(HC['f6'], HC['f7'])

                def vacia_y():
                    b.clear(CLIP_Y0); b.clear(CLIP_Y1)

                b.if_(HC['f7'], vacia_y)

            # El scissor rectangular solo se encoge para clip por `re`; el
            # clip general ya queda en la mascara (no se pierde la caja).
            frect = HC['f5']
            b.is_zero(PATH_HAS, frect, HC['t0'], SCRATCH)
            b.if_(frect, intersecta_rect)
            b.clear(CLIP_MODO)
            b.clear(CLIP_PEND)
            b.clear(CLIP_PEND_EO)
            b.clear(HADNUM)
            if lienzo is not None and hasattr(lienzo, 'aplicar_clip_rect_celdas'):
                lienzo.aplicar_clip_rect_celdas(b, CLIP_X0, CLIP_Y0,
                                                CLIP_X1, CLIP_Y1)

        b.if_(htrue, cuerpo)

    NOP = [N0, N1, N2, N3]
    FNOP = [FN0, FN1, FN2, FN3]
    SNOP = [SN0, SN1, SN2, SN3]

    def comp_escala(idx, dest):
        operando_a_byte(idx, dest)

    def emitir_lookup_tabla(idx_cell, tabla, dstR, dstG, dstB):
        """Busqueda unrollada en tabla Python de 256 RGB (0..255)."""
        for i in range(256):
            col = tabla[i]
            fl = HC['f0']
            b.eq_char(idx_cell, i, fl, HC['t0'], HC['t1'])
            r, g, bl = int(col[0]) & 255, int(col[1]) & 255, int(col[2]) & 255
            def pon(r=r, g=g, bl=bl):
                b.set(dstR, r)
                b.set(dstG, g)
                b.set(dstB, bl)
            b.if_(fl, pon)

    def preparar_runtime_busqueda():
        """Copia el nombre actual (su resumen) y los recursos activos a las celdas
        RT_* del parser para la extraccion runtime de /Resources."""
        c = pars.c
        b.clear(c['RT_RES'])
        b.copy(F_CUR_RES, c['RT_RES'], SCRATCH)
        b.clear(c['RT_NHASH'])
        b.copy(c['NAME_HASH'], c['RT_NHASH'], SCRATCH)
        b.clear(c['RT_NLEN'])
        b.copy(c['NAME_LEN'], c['RT_NLEN'], SCRATCH)

    def fijar_cs(trazo):
        cs_id = CS_STROKE_ID if trazo else CS_FILL_ID
        cs_tipo = CS_STROKE_TIPO if trazo else CS_FILL_TIPO
        if trazo:
            b.clear(geo('TPH'))
        else:
            b.clear(PATRON_ID)
            b.clear(pars.c['SH_PATRON'])
        def fijos(cuales):
            for ident, h, esp in cuales:
                fl = HC['orig_r']
                b.clear(fl)
                pars.poner('RT_TMP', h)
                pars.celdas_iguales('NAME_HASH', 'RT_TMP', 'RT_F1')
                b.copy(pars.c['RT_F1'], fl, SCRATCH)
                def elige(ident=ident, esp=esp):
                    if trazo:
                        b.clear(CS_STROKE_ID)
                        b.add(CS_STROKE_ID, ident)
                        b.clear(CS_STROKE_TIPO)
                        b.add(CS_STROKE_TIPO, esp.tipo_id)
                    else:
                        b.clear(CS_FILL_ID)
                        b.add(CS_FILL_ID, ident)
                        b.clear(CS_FILL_TIPO)
                        b.add(CS_FILL_TIPO, esp.tipo_id)
                    dest = (TR, TG, TB) if trazo else (CR, CG, CB)
                    rgb = esp.color_inicial()
                    for c, v in zip(dest, rgb):
                        b.clear(c)
                        b.set(c, int(v) & 255)
                    b.clear(NAME_VALID)
                    b.clear(HADNUM)
                b.if_(fl, elige)
        # /G, /RGB y /CMYK solo son abreviaturas si los recursos no los definen
        cortos = {cp.resumen_nombre(n) for n in ('G', 'RGB', 'CMYK')}
        pars.poner('DEF_SI', 0)
        for i, (nombre, _) in enumerate(_DEVICE):
            pars.poner('RT_TMP', cp.resumen_nombre(nombre))
            pars.celdas_iguales('NAME_HASH', 'RT_TMP', 'RT_F1')
            pars.si('RT_F1', lambda i=i: por_defecto(i + 1, trazo, True))
        pars.no('DEF_SI', 'DEF_NO')
        pars.si('DEF_SI', lambda: b.clear(NAME_VALID))
        pars.si('DEF_NO', lambda: fijos(
            [t for t in entradas_cs if t[1] not in cortos]))
        # Extraccion runtime de /Resources /ColorSpace (pagina/herencia/Form)
        if recursos_runtime:
            def cs_runtime():
                defectos()
                preparar_runtime_busqueda()
                c = pars.c
                pars.emitir_extraer_colorspace_runtime(
                    'RT_CS_T', 'RT_CS_N', 'RT_VALIDO')
                def valido():
                    b.clear(cs_id)
                    b.add(cs_id, RUNTIME_CS_ID)
                    b.clear(cs_tipo)
                    b.copy(c['RT_CS_T'], cs_tipo, SCRATCH)
                    desc_cell = CS_STROKE_DESC if trazo else CS_FILL_DESC
                    b.clear(desc_cell)
                    b.copy(c['RT_CS_DESC'], desc_cell, SCRATCH)
                    fun_color(desc_cell, (TR, TG, TB) if trazo
                              else (CR, CG, CB), None)
                    if not trazo:
                        b.clear(PATRON_ID)
                    b.clear(NAME_VALID)
                    b.clear(HADNUM)
                b.if_(c['RT_VALIDO'], valido)
            b.if_(NAME_VALID, cs_runtime)
        b.if_(NAME_VALID, lambda: fijos(
            [t for t in entradas_cs if t[1] in cortos]))
        b.clear(NAME_VALID)
        if not trazo:
            txn_paleta()

    def marcar_cov(k):
        """Marca la cobertura de la ranura k en COV_MASK (solo si HAY_TRANSP)."""
        b.clear(COV_T1); b.clear(COV_T2)
        b.copy(HAY_TRANSP, COV_T2, COV_T1)

        def dentro():
            b.clear(COV_T2)
            b.not_(SFLAG[k], COV_T2, COV_T1)

            def marca():
                b.set(SFLAG[k], 1)
                b.copy(POW2[k], COV_MASK, COV_T1)
            b.if_(COV_T2, marca)
        b.if_(COV_T2, dentro)

    def _aplicar_tipo_runtime(dst, trazo):
        """Resuelve sc/scn para CS_*_ID == RUNTIME_CS_ID con el descriptor."""
        desc = CS_STROKE_DESC if trazo else CS_FILL_DESC
        defectos()
        fun_color(desc, dst, fun_operando)
        b.clear(HADNUM)

    def aplicar_sc(trazo):
        cs_id = CS_STROKE_ID if trazo else CS_FILL_ID
        cs_tipo = CS_STROKE_TIPO if trazo else CS_FILL_TIPO
        dst = (TR, TG, TB) if trazo else (CR, CG, CB)
        # Operandos numericos: color nuevo, y fuera el patron que hubiera.  Si
        # ademas viene un nombre, ese color es el del patron sin color propio
        # (PaintType 2) que se busca despues.
        fnz = tmp('sc_numeros')
        b.clear(fnz)
        b.is_nonzero(HADNUM, fnz, HC['t0'], SCRATCH)
        def limpia_patron_num():
            if not trazo:
                b.clear(PATRON_ID)
                b.clear(pars.c['SH_PATRON'])
        if trazo:
            b.clear(geo('TPH'))
        f_color = tmp('sc_color')
        f_ajeno = tmp('sc_ajeno')
        b.clear(f_color)
        b.clear(f_ajeno)
        b.copy(fnz, f_color, SCRATCH)
        if not trazo:
            b.copy(fnz, f_ajeno, SCRATCH)
            f_anon = HC['orig_r']
            b.clear(f_anon)
            b.is_zero(NAME_VALID, f_anon, HC['t0'], SCRATCH)
            b.if_(f_anon, lambda: b.clear(f_ajeno))
        b.if_(fnz, limpia_patron_num)

        def colores():
            for ident, h, esp in entradas_cs:
                fl = HC['orig_r']
                b.clear(fl)
                b.eq_char(cs_id, ident, fl, HC['t0'], HC['t1'])

                def resuelve(esp=esp):
                    tipo = esp.tipo_id
                    if tipo == 0:
                        comp_escala(0, HC['aux0'])
                        hcopy(dst[0], HC['aux0'])
                        hcopy(dst[1], HC['aux0'])
                        hcopy(dst[2], HC['aux0'])
                    elif tipo == 1:
                        comp_escala(2, dst[0])
                        comp_escala(1, dst[1])
                        comp_escala(0, dst[2])
                    elif tipo == 2:
                        comp_escala(3, HC['aux0'])
                        comp_escala(2, HC['aux1'])
                        comp_escala(1, HC['aux2'])
                        comp_escala(0, HC['aux3'])
                        tintas_a_rgb([HC['aux%d' % k] for k in range(4)], dst)
                    elif tipo == 3:
                        hclear('aux0')
                        signo = HC['f1']
                        b.is_nonzero(SNOP[0], signo, HC['aux1'], SCRATCH)
                        hlt(NOP[0], C256, HC['f2'])
                        h_not(HC['f2'], HC['f3'])
                        b.if_(HC['f2'], lambda: hcopy(HC['aux0'], NOP[0]))
                        b.if_(HC['f3'], lambda: b.set(HC['aux0'], 255))
                        b.if_(signo, lambda: b.clear(HC['aux0']))
                        emitir_lookup_tabla(HC['aux0'], esp.paleta,
                                            dst[0], dst[1], dst[2])
                    elif tipo == 4:
                        comp_escala(0, HC['aux0'])
                        emitir_lookup_tabla(HC['aux0'], esp.lut,
                                            dst[0], dst[1], dst[2])
                    elif tipo == 5:
                        ncomp = max(1, min(4, esp.ncomp))
                        comp_escala(ncomp - 1, HC['aux0'])
                        emitir_lookup_tabla(HC['aux0'], esp.lut,
                                            dst[0], dst[1], dst[2])
                    else:
                        b.clear(dst[0]); b.clear(dst[1]); b.clear(dst[2])
                    b.clear(HADNUM)
                b.if_(fl, resuelve)
            # Resolucion runtime si cs/CS fue un recurso /ColorSpace sin
            # entrada estatica (CS_*_ID == RUNTIME_CS_ID).
            fl_rt = HC['orig_r']
            b.clear(fl_rt)
            b.eq_char(cs_id, RUNTIME_CS_ID, fl_rt, HC['t0'], HC['t1'])
            def rt():
                _aplicar_tipo_runtime(dst, trazo)
            b.if_(fl_rt, rt)
        b.if_(f_color, colores)

        def si_ajeno(cuerpo):
            f = tmp('sc_ajeno_t')
            b.clear(f)
            b.copy(f_ajeno, f, SCRATCH)
            b.if_(f, cuerpo)
        si_ajeno(lambda: b.clear(HADNUM))

        if not trazo and patrones_entradas:
            def prueba_patrones():
                for code, (h, nombre, pat) in enumerate(patrones_entradas, 1):
                    fl = HC['orig_r']
                    b.clear(fl)
                    b.eq_char(NAME_HASH, h, fl, HC['t0'], HC['t1'])
                    def elige(code=code, pat=pat, nombre=nombre):
                        b.clear(PATRON_ID)
                        b.clear(pars.c['SH_PATRON'])
                        b.add(PATRON_ID, code)
                        col = pat.color_medio() if hasattr(pat, 'color_medio') else (0, 0, 0)
                        for c_cell, v in zip(dst, col):
                            b.clear(c_cell)
                            b.set(c_cell, int(v) & 255)
                        if pintor_patron is not None:
                            ctx = {
                                'nombre': nombre, 'patron': pat,
                                'CLIP_X0': CLIP_X0, 'CLIP_Y0': CLIP_Y0,
                                'CLIP_X1': CLIP_X1, 'CLIP_Y1': CLIP_Y1,
                                'HPX': Hpx, 'resolver': resolver_pdf,
                            }
                            pintor_patron(b, pat, nombre, ctx)
                        b.clear(NAME_VALID)
                        b.clear(HADNUM)
                    b.if_(fl, elige)
            f_num0 = HC['f0']
            b.clear(f_num0)
            b.is_zero(HADNUM, f_num0, HC['t0'], SCRATCH)
            f_nom = HC['f1']
            b.clear(f_nom)
            b.is_nonzero(NAME_VALID, f_nom, HC['t1'], SCRATCH)
            f_ok = HC['f2']
            h_and(f_num0, f_nom, f_ok)
            b.if_(f_ok, prueba_patrones)

        # Extraccion runtime de /Resources /Pattern: primero PatternType 2
        # (sombreado) y, si no aplica, PatternType 1 (baldosa de color
        # constante).  Deja el color en el relleno actual.
        if not trazo and recursos_runtime:
            f_num0 = HC['f0']
            b.clear(f_num0)
            b.is_zero(HADNUM, f_num0, HC['t0'], SCRATCH)
            f_nom = HC['f1']
            b.clear(f_nom)
            b.is_nonzero(NAME_VALID, f_nom, HC['t1'], SCRATCH)
            f_ok = HC['f2']
            h_and(f_num0, f_nom, f_ok)

            def prueba_patrones_rt():
                defectos()
                preparar_runtime_busqueda()
                c = pars.c
                # 1) PatternType 2: sombreado por pixel con el motor general.
                # /Matrix del patrón parte del espacio inicial del contenido,
                # no de la CTM que haya dejado `cm`.
                sh_gen.preparar_sh_patron_runtime(_patron_bf.DEF_CTM,
                                                  Wpx, Hpx, PW, PH)
                f_sh = HC['f6']
                b.clear(f_sh)
                b.copy(c['SH_ACT'], f_sh, SCRATCH)
                f_nosh = HC['f7']
                b.clear(f_nosh)
                _not_r(f_sh, f_nosh)

                def es_sombra():
                    b.clear(PATRON_ID)
                    b.set(c['SH_PATRON'], 1)
                    apunta_patron('F')
                    for d, s in (('SPH', 'FPH'), ('SPR', 'FPR'),
                                 ('SPD', 'FPD')):
                        geo_pon(d, geo(s))
                    sh_gen.capturar_clip(CLIP_X0, CLIP_Y0, CLIP_X1, CLIP_Y1)
                    b.clear(NAME_VALID)
                    b.clear(HADNUM)

                b.if_(f_sh, es_sombra)

                def no_sombra():
                    b.clear(c['SH_PATRON'])
                    preparar_runtime_busqueda()
                    pars.emitir_extraer_pattern_runtime(
                        'RT_R', 'RT_G', 'RT_B', 'RT_VALIDO')
                    f_no = HC['f3']
                    b.clear(f_no)
                    b.is_zero(c['RT_VALIDO'], f_no, HC['t0'], SCRATCH)

                    def prueba_teselado():
                        preparar_runtime_busqueda()
                        _patron_bf.seleccionar_patron(b, pars, PATRON_ID)
                        geo_pon('FPD', _patron_bf.C['DEF_DEPTH'])
                        def ok_nuevo():
                            f_suyo = tmp('sc_suyo')
                            b.clear(f_suyo)
                            b.set(f_suyo, 1)
                            si_ajeno(lambda: b.clear(f_suyo))

                            def blanco():
                                for dst_c in dst:
                                    b.clear(dst_c)
                                    b.set(dst_c, 255)
                            b.if_(f_suyo, blanco)
                            b.clear(NAME_VALID)
                            b.clear(HADNUM)
                        f_okp = HC['f5']
                        b.is_nonzero(_patron_bf.C['PAT_OK'], f_okp,
                                     HC['t0'], SCRATCH)
                        b.if_(f_okp, ok_nuevo)
                        def fallback():
                            preparar_runtime_busqueda()
                            pars.emitir_extraer_patron_runtime(
                                'RT_R', 'RT_G', 'RT_B', 'RT_VALIDO')
                        fz = HC['f4']
                        b.clear(fz)
                        b.is_zero(_patron_bf.C['PAT_OK'], fz, HC['t0'], SCRATCH)
                        b.if_(fz, fallback)

                    b.if_(f_no, prueba_teselado)
                    # sin mosaico que pintar queda el color que trae
                    si_ajeno(lambda: b.clear(c['RT_VALIDO']))

                    def valido():
                        for dst_c, src_c in zip(dst, ('RT_R', 'RT_G', 'RT_B')):
                            b.clear(dst_c)
                            b.copy(c[src_c], dst_c, SCRATCH)
                        b.clear(PATRON_ID)
                        b.add(PATRON_ID, 1)
                        b.clear(NAME_VALID)
                        b.clear(HADNUM)

                    b.if_(c['RT_VALIDO'], valido)

                b.if_(f_nosh, no_sombra)

            b.if_(f_ok, prueba_patrones_rt)

        if trazo and recursos_runtime:
            def patron_trazo():
                # se busca al pintar; hasta entonces la CTM inicial puede ser otra
                apunta_patron('T')
                b.clear(geo('TPI'))
                b.clear(geo('SPH'))
                b.clear(NAME_VALID)
                b.clear(HADNUM)
            p_if(NAME_VALID, patron_trazo)

        if not trazo:
            txn_paleta()

    def apunta_patron(p):
        for d, s in (('PH', pars.c['NAME_HASH']), ('PL', pars.c['NAME_LEN']), ('PR', F_CUR_RES)):
            geo_pon(p + d, s)
        geo_pon(p + 'PD', _patron_bf.C['DEF_DEPTH'])

    # La /Matrix de un patrón parte del espacio inicial de donde se eligió: un
    # formulario que lo hereda no lo mueve (§8.7.3.1).
    OTRA_BASE = ptmp('pb_otra')
    b.clear(OTRA_BASE)

    def base_del_patron(p):
        """Presta a DEF_CTM la del patrón del relleno (F) o del trazo (T)"""
        pb = _patron_bf
        suya, dentro, k_es = ptmp('pb_suya'), ptmp('pb_dentro'), ptmp('pb_k')
        b.clear(suya)
        geo_saca(p + 'PD', suya)
        fx_lt(suya, pb.C['DEF_DEPTH'], dentro)

        def presta(k):
            pb._def_copia_tiras(b, pb.DEF_PROPIA, pb.DEF_CTM)
            pb._def_copia_tiras(b, pb.DEF_CTM, pb.DEF_STACK[k])
            b.set(OTRA_BASE, 1)

        def busca():
            for k in range(pb.MAX_DEF_STACK):
                b.eq_char(suya, k, k_es, PT, PT2)
                b.if_(k_es, lambda k=k: presta(k))
        b.if_(dentro, busca)

    def base_propia():
        b.if_(OTRA_BASE, lambda: _patron_bf._def_copia_tiras(
            b, _patron_bf.DEF_CTM, _patron_bf.DEF_PROPIA))

    def pedir_mascara():
        """Reserva un plano para la máscara y aplaza la ejecución de su /G.

        Dentro del mismo q se reutiliza el plano de la máscara anterior.  Si quedan
        pocos se usa el de la de fuera, que se aparta hasta su Q.
        """
        propio = ptmp('pm_propio')
        nuevo = ptmp('pm_nuevo')
        cabe = ptmp('pm_cabe')
        suma = ptmp('pm_suma')
        fx_lt(CAPA_BASE, CAPA_USO, propio)
        b.is_zero(propio, nuevo, ptmp('pm_t'), SCRATCH)
        b.clear(propio)
        b.clear(suma)
        b.copy(CAPA_USO, suma, SCRATCH)
        b.copy(nuevo, suma, SCRATCH)
        b.copy(CLIP_NIVEL_BASE, suma, SCRATCH)
        b.add(suma, 1)
        # los recortes y los grupos de dentro de la máscara también gastan
        b.add(suma, PLANOS_HOLGURA)
        fx_lt(suma, CAPA_NPL, cabe)
        b.sub(suma, PLANOS_HOLGURA)
        t, hay, pocos, aparta, va = [ptmp('pm_' + n) for n in (
            't', 'hay', 'pocos', 'aparta', 'va')]
        b.is_zero(cabe, pocos, t, SCRATCH)
        b.is_nonzero(CAPA_USO, hay, t, SCRATCH)
        b.clear(t)
        b.clear(cabe)
        b.and_(pocos, hay, cabe, t)
        b.clear(t)
        b.clear(aparta)
        b.and_(cabe, nuevo, aparta, t)

        def el_de_fuera():
            caja_de_recorte()
            pin_pon('USO', CAPA_USO)
            pin_corre('aparta_plano')
            pin_saca('VIS', va)
            b.if_(va, lambda: (b.clear(nuevo), b.sub(suma, 1),
                               b.sub(CAPA_BASE, 1)))
        b.if_(aparta, el_de_fuera)
        for x in (cabe, hay, pocos):
            b.clear(x)
        fx_lt(suma, CAPA_NPL, cabe)

        def pide():
            b.copy(nuevo, CAPA_USO, SCRATCH)
            b.clear(DO_PEND)
            b.set(DO_PEND, 2)
        b.if_(cabe, pide)
        b.clear(nuevo)
        b.clear(suma)

    def aplicar_gs():
        # Un gs dentro de un Form invalida la captura plana de rectangulos
        # del padre: la cache no guarda alfa/mezcla/SMask por rectangulo.
        invalidar_captura()
        rt_valido = tmp('ags_rtok')
        b.clear(rt_valido)
        # Extraccion runtime de /Resources /ExtGState (pagina/herencia/Form):
        # solo sobrescribe las claves presentes en el diccionario.
        if recursos_runtime:
            def gs_runtime():
                preparar_runtime_busqueda()
                c = pars.c
                # el mismo nombre en los mismos recursos es el mismo estado
                sabido, nuevo = tmp('ags_sabido'), tmp('ags_nuevo')
                apuntado = tmp('ags_apuntado')
                pars.memo.estado_busca(sabido)
                b.is_zero(sabido, nuevo, SCRATCH2, SCRATCH)
                b.clear(apuntado)

                def leelo():
                    pars.emitir_extraer_extgstate_runtime(
                        'RT_CA', 'RT_CA2', 'RT_BM', 'RT_SM')
                    # lo que no está en el fichero tal cual puede cambiar de sitio
                    b.set(apuntado, 1)
                    for n, si_ in (('RT_RES', None), ('RT_SM_OBJ', 'RT_SM_DESC'),
                                   ('RT_SM_TR', 'RT_SM_DESC'),
                                   ('RT_FONT_OBJ', 'RT_FONT_SET')):
                        def mira(n=n):
                            pars.menor(n, 'LENR', 'MEMO_K')
                            pars.si_cero('MEMO_K', lambda: b.clear(apuntado))
                        mira() if si_ is None else pars.si(si_, mira)
                    p_if(apuntado, pars.memo.estado_apunta)
                b.if_(nuevo, leelo)
                def hay():
                    b.set(rt_valido, 1)
                    for dst, src, flag in (
                            (CA_FILL, 'RT_CA', 'RT_CA_SET'),
                            (CA_STROKE, 'RT_CA2', 'RT_CA2_SET'),
                            (BLEND_ID, 'RT_BM', 'RT_BM_SET')):
                        f = tmp('ags_f_' + flag)
                        b.clear(f)
                        b.copy(c[flag], f, SCRATCH)
                        def aplica(dst=dst, src=src, f=f):
                            b.clear(dst)
                            b.copy(c[src], dst, SCRATCH)
                        b.if_(f, aplica)
                    f_bm, f_bl, f_b0 = (tmp('ags_f_' + x)
                                        for x in ('bm', 'bl', 'b0'))
                    b.is_nonzero(BLEND_ID, f_bm, f_bl, SCRATCH)

                    def se_mezcla():
                        # en un bloque de baldosas no se vería el fondo
                        b.eq_char(pin('ZBM'), 2, f_bl, MT0, MT1)

                        def apunta():
                            b.is_zero(pin('ZBR'), f_b0, MT0, SCRATCH)
                            b.if_(f_b0, lambda: b.set(pin('ZBR'), 1))
                        b.if_(f_bl, apunta)
                    b.if_(f_bm, se_mezcla)
                    f_sm = tmp('ags_f_sm')
                    b.clear(f_sm)
                    b.copy(c['RT_SM_SET'], f_sm, SCRATCH)
                    def aplica_sm():
                        f_none = tmp('ags_f_none')
                        # sin máscara hasta que se pinte la nueva
                        b.clear(SMASK_ID)
                        b.clear(f_none)
                        b.copy(c['RT_SM_DESC'], f_none, SCRATCH)
                        b.if_(f_none, pedir_mascara)
                    b.if_(f_sm, aplica_sm)

                    _gsf_next = [0]
                    def si_flag(flag, cuerpo):
                        ff = GX_GSF_BASE + _gsf_next[0]
                        _gsf_next[0] += 1
                        b.clear(ff)
                        b.copy(c[flag], ff, SCRATCH)
                        b.if_(ff, cuerpo)

                    def aplica_lw():
                        gx_q88_a_strip(c['RT_LW_M'], D_WIDTH)
                        digitos.a_entero(b, D_WIDTH, GX_TMP[0], LW, D_WORK,
                                         d=D_D, f=D_F, modo='medio')
                        geo_pon('ANCHO8', c['RT_LW_8'])

                    def aplica_ml():
                        gx_q88_centi(c['RT_ML_M'], GX_ML)
                        fmini = GX_TMP[1]
                        fx_lt(GX_ML, C100, fmini)
                        def min_():
                            b.clear(GX_ML)
                            b.set(GX_ML, 100)
                        b.if_(fmini, min_)

                    def aplica_lc():
                        b.clear(LCAP)
                        b.copy(c['RT_LC_V'], LCAP, SCRATCH)
                        fcap = GX_TMP[1]
                        fx_lt(C2, LCAP, fcap)
                        def cap():
                            b.clear(LCAP)
                            b.set(LCAP, 2)
                        b.if_(fcap, cap)

                    def aplica_lj():
                        b.clear(GX_LJ)
                        b.copy(c['RT_LJ_V'], GX_LJ, SCRATCH)
                        fcap = GX_TMP[1]
                        fx_lt(C2, GX_LJ, fcap)
                        def cap():
                            b.clear(GX_LJ)
                            b.set(GX_LJ, 2)
                        b.if_(fcap, cap)

                    def aplica_flat_rt():
                        gx_q88_a_strip(c['RT_FL_M'], GX_T0)
                        digitos.a_entero(b, GX_T0, GX_TMP[1], GX_FLAT,
                                         D_WORK, d=D_D, f=D_F, modo='medio')
                        fcap = GX_TMP[2]
                        fx_lt(C100, GX_FLAT, fcap)
                        def cap():
                            b.clear(GX_FLAT)
                            b.set(GX_FLAT, 100)
                        b.if_(fcap, cap)

                    def aplica_dash_rt():
                        """/D [[...] fase]: RT_POS queda tras el primer `[`."""
                        b.clear(c['RT_POS'])
                        b.copy(c['RT_D_POS'], c['RT_POS'], SCRATCH)
                        pars.saltar_ws('RT_POS')
                        pars.consumir_palabra('RT_POS', b'[', 'RT_OK')
                        pin_corre('guion_vacia')
                        b.clear(c['RT_Q0'])
                        b.set(c['RT_Q0'], 1)

                        def numero():
                            b.clear(c['RT_Q0'])
                            pars.leer_num_fijo('RT_POS', 'RT_S', 'RT_M',
                                               'RT_OK')

                            def hay():
                                pin_pon('GVAL', c['MAT_V8'])
                                pin_corre('guion_mete')
                                b.set(c['RT_Q0'], 1)
                            pars.si('RT_OK', hay)
                        b.while_(c['RT_Q0'], numero)
                        pars.consumir_palabra('RT_POS', b']', 'RT_OK')
                        pars.leer_num_fijo('RT_POS', 'RT_S', 'RT_M', 'RT_OK')
                        pin_pon('GVAL', c['MAT_V8'])
                        pin_pon('GSIG', c['RT_S'])
                        pin_corre('guion_fija')

                    def aplica_font_gs():
                        b.clear(TX_FS_S)
                        b.copy(c['RT_FONT_SS'], TX_FS_S, SCRATCH)
                        b.clear(TX_FS_M)
                        b.copy(c['RT_FONT_SM'], TX_FS_M, SCRATCH)
                        pars.copiar('RT_FONT_OBJ', 'FR_PIDE')

                    si_flag('RT_LW_SET', aplica_lw)
                    si_flag('RT_LC_SET', aplica_lc)
                    si_flag('RT_LJ_SET', aplica_lj)
                    si_flag('RT_ML_SET', aplica_ml)
                    def ri_copia():
                        b.clear(GX_RI)
                        b.copy(c['RT_RI_V'], GX_RI, SCRATCH)
                    si_flag('RT_RI_SET', ri_copia)
                    def op_copia():
                        b.clear(GX_OP)
                        b.copy(c['RT_OP_V'], GX_OP, SCRATCH)
                    si_flag('RT_OP_SET', op_copia)
                    def opf_copia():
                        b.clear(GX_OPF)
                        b.copy(c['RT_OPF_V'], GX_OPF, SCRATCH)
                    si_flag('RT_OPF_SET', opf_copia)
                    def opm_copia():
                        b.clear(GX_OPM)
                        b.copy(c['RT_OPM_V'], GX_OPM, SCRATCH)
                    si_flag('RT_OPM_SET', opm_copia)
                    def ais_copia():
                        b.clear(GX_AIS)
                        b.copy(c['RT_AIS_V'], GX_AIS, SCRATCH)
                    si_flag('RT_AIS_SET', ais_copia)
                    def tk_copia():
                        # 1 es /TK false
                        b.is_zero(c['RT_TK_V'], GX_TK, PT, SCRATCH)
                    si_flag('RT_TK_SET', tk_copia)
                    si_flag('RT_FL_SET', aplica_flat_rt)
                    def sa_copia():
                        b.clear(GX_SA)
                        b.copy(c['RT_SA_V'], GX_SA, SCRATCH)
                    si_flag('RT_SA_SET', sa_copia)

                    def guiones():
                        p_if(sabido, lambda: pars.memo.estado_guiones(True))
                        b.is_zero(sabido, nuevo, SCRATCH2, SCRATCH)
                        b.if_(nuevo, lambda: (
                            aplica_dash_rt(),
                            p_if(apuntado,
                                 lambda: pars.memo.estado_guiones(False))))
                    si_flag('RT_D_SET', guiones)
                    si_flag('RT_FONT_SET', aplica_font_gs)
                    b.clear(HADNUM)
                b.if_(c['RT_VALIDO'], hay)
            b.if_(NAME_VALID, gs_runtime)
        # Tabla estatica: respaldo cuando el runtime no localizo el recurso
        # (configuraciones con ExtGState preconstruidos o PDF sin recursos).
        f_sin_rt = tmp('ags_nort')
        b.clear(f_sin_rt)
        b.not_(rt_valido, f_sin_rt, SCRATCH)
        def estatico():
            for i, (h, gs) in enumerate(ext_entradas):
                base = EXT_BASE + i * EXT_STRIDE
                fl = HC['orig_r']
                b.clear(fl)
                h_eq(NAME_HASH, base + EXT_HASH, fl)
                def aplica(base=base):
                    for off, dst in ((EXT_CA_FILL, CA_FILL),
                                     (EXT_CA_STROKE, CA_STROKE),
                                     (EXT_BM, BLEND_ID)):
                        hcopy(dst, base + off)
                    b.clear(NAME_VALID)
                    b.clear(HADNUM)
                b.if_(fl, aplica)
        b.if_(f_sin_rt, estatico)
        b.clear(NAME_VALID)
        b.clear(HADNUM)
        p_if(pin('TKP'), lambda: b.if_(texto_suyo(), texto_aprende))

    def rellenar_clip_celdas(cr_cell, cg_cell, cb_cell, kind=0):
        """Pinta el scissor actual (CLIP_X0..CLIP_Y1) con RGB de celdas.

        Punto de pintado solido del operador `sh` cuando no hay framebuffer:
        crea una ranura rectangular en el clip actual.  Coordenadas de la
        ranura en espacio PDF (abajo-arriba); el clip esta en pantalla.
        kind=4 crea una ranura de sombreado Type 1 evaluada por pixel.
        """
        x0 = tmp('sh_x0'); x1 = tmp('sh_x1')
        y0 = tmp('sh_y0'); y1 = tmp('sh_y1')
        t = tmp('sh_t')
        clx0 = tmp('sh_clx0'); cly0 = tmp('sh_cly0')
        clx1 = tmp('sh_clx1'); cly1 = tmp('sh_cly1')
        fcl = tmp('sh_fcl')
        b.clear(clx0); b.copy(CLIP_X0, clx0, SCRATCH)
        b.clear(clx1); b.copy(CLIP_X1, clx1, SCRATCH)
        b.clear(cly0); b.copy(CLIP_Y0, cly0, SCRATCH)
        b.clear(cly1); b.copy(CLIP_Y1, cly1, SCRATCH)
        # sin W n el clip por defecto es 999999; acotarlo a la pagina
        for _c, _lim in ((clx0, Wpx), (clx1, Wpx),
                         (cly0, Hpx), (cly1, Hpx)):
            b.clear(fcl)
            fx_lt(_lim, _c, fcl)
            def cap(_c=_c, _lim=_lim):
                b.clear(_c); b.copy(_lim, _c, SCRATCH)
            b.if_(fcl, cap)
        b.clear(x0); b.copy(clx0, x0, SCRATCH)
        b.clear(x1); b.copy(clx1, x1, SCRATCH)
        b.clear(y0); b.copy(Hpx, y0, SCRATCH)
        b.sub_cell(y0, cly1, t)
        b.clear(y1); b.copy(Hpx, y1, SCRATCH)
        b.sub_cell(y1, cly0, t)
        if cr_cell is None:
            for _cc in (tmp('sh_r'), tmp('sh_g'), tmp('sh_b')):
                b.clear(_cc)
            append_slot_direct(x0, y0, x1, y1, tmp('sh_r'), tmp('sh_g'),
                               tmp('sh_b'), kind=kind)
        else:
            append_slot_direct(x0, y0, x1, y1, cr_cell, cg_cell, cb_cell,
                               kind=kind)

    def rellenar_clip_rgb(r, g, bv):
        for celda, v in ((tmp('sh_r'), r), (tmp('sh_g'), g),
                         (tmp('sh_b'), bv)):
            b.clear(celda)
            b.set(celda, int(v) & 255)
        rellenar_clip_celdas(None, None, None)

    OCG_C = pars.c

    def ocg_solo_visible(cuerpo):
        """cuerpo() salvo en una capa oculta: solo para lo que pinta."""
        t = tmp('ocg_svt')
        b.clear(t)
        b.if_zero(OCG_C['OCG_OCULTO'], cuerpo, t)

    def pinta_sh():
        """Operador `sh`: sombreado nombrado sobre el clip actual.

        Si es ShadingType 1 + FunctionType 4 se evalúa por píxel en runtime
        con `sombreado_runtime`; si no, se extrae un color plano/constante del
        diccionario /Shading (pagina, herencia o Form en curso) y, si el
        runtime no lo localiza, se usa la tabla estática de `shadings_entradas`.
        """
        rt_ok = tmp('sh_rt_ok')
        b.clear(rt_ok)

        def pintar_sh_runtime():
            c = pars.c
            for dst, src in ((tmp('sh_r'), 'RT_R'), (tmp('sh_g'), 'RT_G'),
                             (tmp('sh_b'), 'RT_B')):
                b.clear(dst)
                b.copy(c[src], dst, SCRATCH)
            rellenar_clip_celdas(tmp('sh_r'), tmp('sh_g'), tmp('sh_b'))

        if recursos_runtime:
            def sh_runtime():
                defectos()
                preparar_runtime_busqueda()
                c = pars.c
                geo_pon('SPT', c['SH_PATRON'])
                sh_gen.preparar_sh_runtime(D_CTM, Wpx, Hpx, PW, PH)
                geo_saca('SPT', c['SH_PATRON'])
                b.clear(geo('SPH'))
                def activo():
                    b.set(rt_ok, 1)
                    rellenar_clip_celdas(None, None, None, kind=5)
                    sh_gen.capturar_clip(CLIP_X0, CLIP_Y0, CLIP_X1, CLIP_Y1)
                    b.clear(NAME_VALID)
                    b.clear(HADNUM)
                def plan_sh():
                    b.clear(c['RT_F1'])
                    b.copy(c['SH_ACT'], c['RT_F1'], SCRATCH)
                    b.if_(c['RT_F1'], activo)
                plan_sh()
                def no_activo():
                    b.clear(c['RT_F2'])
                    b.clear(c['RT_F3'])
                    b.is_zero(c['SH_ACT'], c['RT_F2'], c['RT_F3'], SCRATCH)
                    def clasico():
                        b.clear(c['SH_FOUND'])
                        pars.emitir_extraer_shading_runtime(
                            'RT_R', 'RT_G', 'RT_B', 'RT_VALIDO')
                        def valido():
                            b.set(rt_ok, 1)
                            pintar_sh_runtime()
                            b.clear(NAME_VALID)
                            b.clear(HADNUM)
                        b.if_(c['RT_VALIDO'], valido)
                    b.if_(c['RT_F2'], clasico)
                b.clear(c['RT_F1'])
                b.clear(c['RT_F3'])
                b.copy(c['SH_ACT'], c['RT_F1'], SCRATCH)
                b.copy(c['SH_NADA'], c['RT_F1'], SCRATCH)
                b.not_(c['RT_F1'], c['RT_F2'], c['RT_F3'], SCRATCH)
                b.if_(c['RT_F2'], no_activo)
            f_nom = tmp('sh_hay_nom')
            b.clear(f_nom)
            b.copy(NAME_VALID, f_nom, SCRATCH)
            b.if_(f_nom, sh_runtime)
        b.clear(NAME_VALID)
        b.clear(HADNUM)

    def guardar_gs2_en(d):
        base = GS2_BASE + d * GS2_STRIDE
        # Solo el estado de color/transparencia/clip; el estado de texto se
        # apila completo en TQG (TQG_CELDAS) desde guardar_estado_en.
        celdas = [CS_FILL_ID, CS_STROKE_ID, CS_FILL_TIPO, CS_STROKE_TIPO,
                  CA_FILL, CA_STROKE, BLEND_ID, SMASK_ID,
                  CLIP_X0, CLIP_Y0, CLIP_X1, CLIP_Y1, CLIP_MODO,
                  PATRON_ID, CAPA_USO, CS_FILL_DESC, CS_STROKE_DESC,
                  CP_NIVEL, pars.c['SH_PATRON'], fuentes_rt.c['FR_Q']]
        for off, src in enumerate(celdas):
            b.clear(base + off)
            b.copy(src, base + off, SCRATCH)
        for off in range(len(celdas), GS2_STRIDE):
            b.clear(base + off)
        b.copy(pin('APN'), base + 20, SCRATCH)
        b.copy(CAPA_BASE, base + 21, SCRATCH)
        for i, n in enumerate(PATRONES_Q):
            geo_pon('QP%d' % (9 * d + i), geo(n))
        b.copy(CLIP_NIVEL_BASE, base + 22, SCRATCH)

    PATRONES_Q = ('TPH', 'TPL', 'TPR', 'TPI', 'FPH', 'FPL', 'FPR', 'TPD',
                  'FPD')

    def cargar_gs2_de(d):
        base = GS2_BASE + d * GS2_STRIDE
        for i, n in enumerate(PATRONES_Q):
            geo_pon(n, geo('QP%d' % (9 * d + i)))
        celdas = [CS_FILL_ID, CS_STROKE_ID, CS_FILL_TIPO, CS_STROKE_TIPO,
                  CA_FILL, CA_STROKE, BLEND_ID, SMASK_ID,
                  CLIP_X0, CLIP_Y0, CLIP_X1, CLIP_Y1, CLIP_MODO,
                  PATRON_ID, CAPA_USO, CS_FILL_DESC, CS_STROKE_DESC,
                  CP_NIVEL, pars.c['SH_PATRON'], fuentes_rt.c['FR_Q']]
        for off, dst in enumerate(celdas):
            b.clear(dst)
            b.copy(base + off, dst, SCRATCH)
        b.clear(pin('APQ'))
        b.copy(base + 20, pin('APQ'), SCRATCH)
        b.clear(CAPA_BASE)
        b.copy(base + 21, CAPA_BASE, SCRATCH)
        b.clear(CLIP_NIVEL_BASE)
        b.copy(base + 22, CLIP_NIVEL_BASE, SCRATCH)

    # ------------------------------------------------------------------
    # v0.14: Form XObjects, nombre /... y caché de listas de rectángulos.
    # ------------------------------------------------------------------
    P_POS = pars.c['POS']
    P_REM = pars.c['REM']
    P_RES_PAGE = pars.c['RES_PAGE']
    P_FORM_OK = pars.c['FORM_OK']
    P_FORM_LEN = pars.c['FORM_LEN']
    P_FORM_RES = pars.c['FORM_RESPOS']
    P_FORM_OBJ = pars.c['FORM_OBJ']
    P_ST_OK = pars.c['ST_OK']
    pars._asegurar_celdas('FORM_DIRECTO')

    def _lt_r(a, bcell, out):
        b.lt(a, bcell, out, tmp('rtlt_t'), tmp('rtlt_u'),
             tmp('rtlt_tmp'), scratch=tmp('rtlt_scr'))

    def _bool_r(cell, out, tag='b'):
        t = tmp('rtbool_t_' + tag)
        b.clear(t)
        b.clear(out)
        b.copy(cell, t, SCRATCH)
        b.if_(t, lambda: b.clear(out) or b.set(out, 1))

    def _and_r(a, bb, out):
        t = tmp('rtand_t')
        b.and_(a, bb, out, t)

    def _not_r(a, out):
        t = tmp('rtnot_t')
        b.not_(a, out, t)

    def _copy_r(dst, src):
        b.clear(dst)
        b.copy(src, dst, SCRATCH)

    def _guardar_slot(d):
        base = F_SLOT_BASE + d * F_SLOT_STRIDE
        campos = [P_POS, P_REM, F_CUR_RES, F_CUR_OFF, F_CUR_OBJ,
                  F_CAP_ACT, F_CAP_OK, F_CAP_LEN]
        for off, src in enumerate(campos):
            b.clear(base + off)
            b.copy(src, base + off, SCRATCH)
        # Estado del lexer al entrar/salir de un Form: ultimo byte y su
        # anterior (para que Do no falsee operadores entre streams).
        b.clear(base + 8)
        b.copy(PREV, base + 8, SCRATCH)
        b.clear(base + 9)
        b.copy(pars.c['OCG_PREV2'], base + 9, SCRATCH)
        # el contenido que empieza no puede deshacer los q de fuera
        b.clear(base + FS_PISO)
        b.move(pars.c['Q_PISO'], base + FS_PISO)
        # y lo leído del suyo, si va a trozos; el de dentro irá entero
        b.clear(base + FS_TROZO)
        b.move(pars.c['CS_TROZO'], base + FS_TROZO)
        b.copy(GSDEPTH, pars.c['Q_PISO'], SCRATCH)
        # Pila de marcado OCG del padre (el Form se interpreta aislado).
        ocg_base = F_OCG_BASE + d * F_OCG_STRIDE
        for off, nombre in enumerate(('OCG_PILA', 'OCG_OCULTO',
                                      'OCG_NIVEL')):
            b.clear(ocg_base + off)
            b.copy(pars.c[nombre], ocg_base + off, SCRATCH)

    def _reponer_piso(d):
        b.clear(pars.c['Q_PISO'])
        b.copy(F_SLOT_BASE + d * F_SLOT_STRIDE + FS_PISO, pars.c['Q_PISO'],
               SCRATCH)

    def _reponer_trozo(d):
        b.clear(pars.c['CS_TROZO'])
        b.move(F_SLOT_BASE + d * F_SLOT_STRIDE + FS_TROZO,
               pars.c['CS_TROZO'])

    def _restaurar_slot(d):
        base = F_SLOT_BASE + d * F_SLOT_STRIDE
        campos = [P_POS, P_REM, F_CUR_RES, F_CUR_OFF, F_CUR_OBJ,
                  F_CAP_ACT, F_CAP_OK, F_CAP_LEN]
        for off, dst in enumerate(campos):
            b.clear(dst)
            b.copy(base + off, dst, SCRATCH)
        b.clear(PREV)
        b.copy(base + 8, PREV, SCRATCH)
        b.clear(pars.c['OCG_PREV2'])
        b.copy(base + 9, pars.c['OCG_PREV2'], SCRATCH)
        _reponer_trozo(d)
        _reponer_piso(d)
        ocg_base = F_OCG_BASE + d * F_OCG_STRIDE
        for off, nombre in enumerate(('OCG_PILA', 'OCG_OCULTO',
                                      'OCG_NIVEL')):
            b.clear(pars.c[nombre])
            b.copy(ocg_base + off, pars.c[nombre], SCRATCH)

    def _limpiar_lexer_form():
        """Reinicia operandos/nombres del lexer al entrar o salir de un
        Form (cada content stream empieza limpio y no contamina al padre)."""
        for cell in (IN_NUM, NEG, FRAC, FCNT, FVAL, HADNUM, NAME_VALID,
                     NAME_MODE, NAME_HASH, NAME_LEN, TX_STR_MODE, SCWAIT,
                     TX_STR_DEPTH, TX_STR_ESC, TX_BWAIT, SWAIT, GWAIT,
                     pars.c['OCG_PREV_LEN'], pars.c['OCG_PREV_HASH']):
            b.clear(cell)
        for nombre in ('OCG_PILA', 'OCG_OCULTO', 'OCG_NIVEL',
                       'OCG_TAG_OC', 'OCG_VISIBLE'):
            if nombre in pars.c:
                b.clear(pars.c[nombre])
        geo_corre('numero')
        dcero(D_PARSE)

    def _con_depth(accion):
        for d in range(F_SLOT_MAX):
            b.clear(F_TMP[0])
            b.clear(F_TMP[1])
            b.eq_char(F_DEPTH, d, F_TMP[2], F_TMP[0], F_TMP[1])
            b.if_(F_TMP[2], lambda d=d: accion(d))

    def _con_depth_actual(accion):
        for d in range(1, FORM_MAX_DEPTH + 1):
            b.clear(F_TMP[0])
            b.clear(F_TMP[1])
            b.eq_char(F_DEPTH, d, F_TMP[2], F_TMP[0], F_TMP[1])
            b.if_(F_TMP[2], lambda d=d: accion(d))

    def _guardar_grupo_form(d):
        base = F_GRUPO_BASE + (d + 1) * F_GRUPO_STRIDE
        for off, nombre in enumerate(('FORM_GRUPO_S', 'FORM_GRUPO_I',
                                      'FORM_GRUPO_K', 'FORM_GRUPO_CS')):
            b.clear(base + off)
            b.copy(pars.c[nombre], base + off, SCRATCH)

    def _guardar_clave_stack(d):
        base = F_KEY_STACK + d * 6
        for j in range(6):
            b.clear(base + j)
            b.copy(F_KEY[j], base + j, SCRATCH)

    def _cargar_clave_actual_a_fkey():
        # F_DEPTH es 1..8; la clave de ese nivel está en el slot F_DEPTH-1.
        def acc(d):
            base = F_KEY_STACK + (d - 1) * 6
            for j in range(6):
                b.clear(F_KEY[j])
                b.copy(base + j, F_KEY[j], SCRATCH)
        _con_depth_actual(acc)

    def _cache_clave_desde(cells):
        for j in range(6):
            dst = cache_forms.c('CLAVE_%d' % j)
            b.clear(dst)
            b.copy(cells[j], dst, SCRATCH)

    # ------------------------------------------------------------------
    # Grupos de transparencia y máscaras: capas del pintor
    # ------------------------------------------------------------------
    def _capa_dato(d, j):
        return CAPA_DATOS_BASE + 4 * d + j

    pars._asegurar_celdas('RT_SM_TR', 'RT_SM_NC', *('RT_TR%d' % d for d in
                                        range(FORM_MAX_DEPTH + 1)))

    # Más hondo que FORM_MAX_DEPTH, lo guardado del último nivel se aparta en la
    # tabla del pintor y ese nivel se vuelve a usar; al cerrarlo, vuelve.
    F_HONDO, F_HONDOS = ptmp('fh_hondo'), ptmp('fh_hondos')

    def apartado():
        d, n = FORM_MAX_DEPTH - 1, FORM_MAX_DEPTH
        return [base + d * paso + i for base, paso in (
                    (F_SLOT_BASE, F_SLOT_STRIDE), (F_KEY_STACK, 6),
                    (F_OCG_BASE, F_OCG_STRIDE))
                for i in range(paso)] + [
            F_GRUPO_BASE + n * F_GRUPO_STRIDE + i
            for i in range(F_GRUPO_STRIDE)] + [
            CAPA_TIPO_BASE + n, *(_capa_dato(n, j) for j in range(4)),
            pars.c['RT_TR%d' % n]]

    def en_apartado():
        pin_pon('GNIV', F_HONDO)
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(lambda: PIN.e.pon('GNIV', PIN.e.GNIV + _pintor.MAX_Q)))

    def en_el_tope():
        f = ptmp('fh_tope')
        b.eq_char(F_DEPTH, FORM_MAX_DEPTH, f, PT, PT2)
        return f

    def desliza():
        en_apartado()
        for k, c in enumerate(apartado()):
            pin_pon('GVAL', c)
            b.at(PINTOR_LOG)
            b.emit(PIN.trozo(lambda: PIN.pila_guarda(k)))
        for c in (CAPA_TIPO_BASE + FORM_MAX_DEPTH,):
            b.clear(c)
        b.add(F_HONDO, 1)
        b.add(F_HONDOS, 1)
        b.sub(F_DEPTH, 1)

    def desliza_atras():
        b.sub(F_HONDO, 1)
        en_apartado()
        for k, c in enumerate(apartado()):
            b.at(PINTOR_LOG)
            b.emit(PIN.trozo(lambda: PIN.pila_lee(k)))
            pin_saca('GVAL', c)
        b.add(F_DEPTH, 1)
        # lo que se lea a trozos, de quién era ya no se sabe
        pars.poner('CS_DUENO', 0)

    def pedir_capa(es_mascara):
        """Decide si el formulario recién abierto va en una capa propia."""
        # Opaco, modo Normal, sin máscara, ni aislado ni knockout: pintar
        # dentro o fuera del grupo es lo mismo, así que no se abre.
        importa = ptmp('cap_importa')
        t = ptmp('cap_t')
        b.clear(importa)
        b.set(importa, 255)
        b.sub_cell(importa, CA_FILL, t)
        for c in (BLEND_ID, SMASK_ID, pars.c['FORM_GRUPO_I'],
                  pars.c['FORM_GRUPO_K']):
            b.copy(c, importa, SCRATCH)
        f_abre, f_grupo = ptmp('cap_abre'), ptmp('cap_grupo')
        b.is_nonzero(importa, f_abre, t, SCRATCH)
        b.is_nonzero(pars.c['FORM_GRUPO_S'], f_grupo, t, SCRATCH)
        b.clear(CAPA_PEND)
        b.clear(t)
        b.and_(f_grupo, f_abre, CAPA_PEND, t)
        # sin capa, el contenido empieza igual con las dos opacidades a 1
        # (/ca ya lo es; /CA no cuenta al componer el grupo)
        b.is_zero(CAPA_PEND, f_abre, t, SCRATCH)
        b.clear(t)
        b.clear(importa)
        b.and_(f_grupo, f_abre, importa, t)
        b.if_(importa, lambda: (b.clear(CA_STROKE), b.set(CA_STROKE, 255)))
        for c in (f_abre, f_grupo):
            b.clear(c)
        p_if(es_mascara, lambda: (b.clear(CAPA_PEND), b.set(CAPA_PEND, 2)))

        def negro_de_papel():
            # sin /BC el fondo es el negro del espacio del grupo
            negro = ptmp('cap_negro')
            b.eq_char(pars.c['FORM_GRUPO_CS'], 3, negro, PT, PT2)
            b.if_(pars.c['RT_SM_NC'], lambda: b.clear(negro))
            b.if_(negro, lambda: [
                (b.clear(pars.c[n]), b.set(pars.c[n], 255 - _tintas.NEGRO))
                for n in ('RT_MR', 'RT_MG', 'RT_MB')])
        p_if(es_mascara, negro_de_papel)

        def apunta(d):
            b.clear(CAPA_TIPO_BASE + d)
            b.copy(CAPA_PEND, CAPA_TIPO_BASE + d, SCRATCH)
            for j, n in enumerate(('RT_SMT', 'RT_MR', 'RT_MG', 'RT_MB')):
                b.clear(_capa_dato(d, j))
                b.copy(pars.c[n], _capa_dato(d, j), SCRATCH)
            _copy_r(pars.c['RT_TR%d' % d], pars.c['RT_SM_TR'])
        _con_depth_actual(apunta)

    def abrir_capa():
        """Abre la capa pedida; la caja y el nivel libre los acaba de poner
        pintar_pendiente() con el /BBox."""
        es_masc = ptmp('cap_masc')
        b.eq_char(CAPA_PEND, 2, es_masc, PT, PT2)
        b.clear(CAPA_PEND)
        pin_pon('CAPA_K', pars.c['FORM_GRUPO_K'])
        pin_pon('CAPA_I', pars.c['FORM_GRUPO_I'])
        b.if_(es_masc, lambda: (b.clear(pin('CAPA_I')),
                                b.set(pin('CAPA_I'), 1),
                                b.set(es_masc_2, 1)))
        b.clear(pin('CAPA_S'))
        b.is_zero(es_masc_2, pin('CAPA_S'), PT, SCRATCH)
        pin_corre('abre_capa')
        va, no_va = ptmp('cap_va'), ptmp('cap_nova')
        pin_saca('VIS', va)
        b.is_zero(va, no_va, PT, SCRATCH)

        def abierta():
            b.add(CAPA_USO, 1)
            p_if(pin('SINP'), lambda: b.sub(CAPA_USO, 1))
            b.clear(CAPA_BASE)
            b.copy(CAPA_USO, CAPA_BASE, SCRATCH)
            for c in (CA_FILL, CA_STROKE):
                b.clear(c)
                b.set(c, 255)
            b.clear(BLEND_ID)
            b.clear(SMASK_ID)

        def sin_sitio():
            # el grupo se queda en mezclar figura a figura; la máscara no se
            # puede ejecutar sin capa y se deja sin efecto
            _con_depth_actual(lambda d: b.clear(CAPA_TIPO_BASE + d))
            p_if(es_masc_2, lambda: b.clear(P_REM))
        b.if_(va, abierta)
        b.if_(no_va, sin_sitio)
        b.clear(es_masc_2)

    es_masc_2 = ptmp('cap_masc2')

    def caja_de_recorte():
        for n, c in (('CLN', CP_NIVEL), ('CX0', CLIP_X0), ('CY0', CLIP_Y0),
                     ('CX1', CLIP_X1), ('CY1', CLIP_Y1)):
            pin_pon(n, c)

    def huella(de_quien):
        """GRS: quién dibuja y todo el estado gráfico que hereda"""
        pin_corre('grupo_empieza')
        for x in (de_quien
                  + [CR, CG, CB, TR, TG, TB, LW,
                     geo('ANCHO8'), LCAP, CS_FILL_ID, CS_STROKE_ID,
                     CS_FILL_TIPO, CS_STROKE_TIPO, CS_FILL_DESC,
                     CS_STROKE_DESC, fuentes_rt.c['FR_Q']]
                  + list(GX_STACK_SRC) + list(TQG_CELDAS)):
            pin_pon('GVAL', x)
            pin_corre('grupo_mezcla')
        pin_corre('grupo_guiones')

    # Lo mismo otra vez en el mismo sitio (ver repite.py).  Las fichas de los
    # `sh`, detrás de las de los formularios.
    FICHAS_SH = 32
    SH_REP = ptmp('sh_rep')
    b.clear(SH_REP)

    def no_se_mira(no, mas):
        """Con un patrón o una máscara de por medio no se mira"""
        b.clear(no)
        for x in [SMASK_ID, PATRON_ID, pars.c['SH_PATRON'], geo('TPH'),
                  geo('FPH'), geo('MOACT'), CLIP_PEND, NFORMAS] + mas:
            b.copy(x, no, SCRATCH)

    def mira_si_repite(ya, de_quien):
        """ya = 1 si dibujarlo no cambiaría nada; OVN y OVIG ya están"""
        def compara():
            huella(de_quien + [geo(n) for n in _geometria.CTM]
                   + [CLIP_X0, CLIP_Y0, CLIP_X1, CLIP_Y1, CP_NIVEL, CA_FILL,
                      CA_STROKE, BLEND_ID])
            caja_de_recorte()
            pin_pon('USO', CAPA_USO)
            pin_pon('NIVEL', CLIP_NIVEL_BASE)
            pin_corre('repite_mira')
            b.copy(pin('OVV'), ya, SCRATCH)
        p_if(pin('OVIG'), compara)

    def forma_repetida(ya):
        """Detrás de mirar_grupo, que deja las esquinas del /BBox"""
        no, t = ptmp('fr_no'), ptmp('fr_t')
        b.is_zero(pars.c['FORM_BBOX_OK'], t, PT, SCRATCH)
        no_se_mira(no, [t, pars.c['FORM_DIRECTO']])
        b.eq_char(pin('GRV'), 2, t, PT, PT2)
        p_if(pars.c['FORM_BBOX_OK'], lambda: b.copy(t, no, SCRATCH))
        pin_pon('OVN', F_DEPTH)
        b.clear(pin('OVOB'))
        b.is_zero(no, t, PT, SCRATCH)
        b.if_(t, lambda: b.copy(P_FORM_OBJ, pin('OVOB'), SCRATCH))
        b.clear(pin('OVFORM'))
        b.set(pin('OVFORM'), 1)
        b.clear(no)
        pin_corre('repite_ojea')
        mira_si_repite(ya, [P_FORM_OBJ, P_FORM_RES])

    def forma_acabada():
        pin_pon('OVN', F_DEPTH)
        pin_corre('repite_acaba')

    def ejecutar_sh():
        no, t, ya = ptmp('sr_no'), ptmp('sr_t'), ptmp('sr_ya')
        no_se_mira(no, [])
        b.copy(F_DEPTH, SH_REP, SCRATCH)
        b.add(SH_REP, FICHAS_SH)
        pin_pon('OVN', SH_REP)
        for n, x in (('PAQM', geo('CT4M')), ('PAQN', geo('CT5M')),
                     ('PAQO', F_CUR_RES)):
            pin_pon(n, x)
        b.clear(pin('OVOB'))
        b.is_zero(no, t, PT, SCRATCH)
        b.if_(t, lambda: p_if(NAME_VALID, lambda: (
            b.copy(NAME_HASH, pin('OVOB'), SCRATCH), b.add(pin('OVOB'), 1))))
        b.clear(pin('OVFORM'))
        b.clear(no)
        pin_corre('repite_ojea')
        b.clear(ya)
        mira_si_repite(ya, [NAME_HASH, NAME_LEN, F_CUR_RES])
        b.is_zero(ya, t, PT, SCRATCH)
        b.if_(ya, lambda: (b.clear(NAME_VALID), b.clear(HADNUM),
                           b.clear(SH_REP)))
        b.if_(t, pinta_sh)

    def sh_acabado():
        """Lo que dejó apuntado ya está en el lienzo"""
        pin_pon('OVN', SH_REP)
        pin_corre('repite_acaba')
        b.clear(SH_REP)

    def mirar_grupo(ya):
        """`ya` = el formulario no hace falta abrirlo: cae fuera del recorte o
        es un grupo pequeño que ya se dibujó igual (ver grupos.py)."""
        c = pars.c
        for i in range(4):
            geo_pon('OP%dS' % (3 - i), c['BBOX_S%d' % i])
            geo_pon('OP%dM' % (3 - i), c['BBOX_V%d' % i])
        geo_corre('caja')
        geo_corre('rectangulo')
        for p in 'MNO':
            pin_pon('PAQ' + p, geo('PAQ' + p))
        geo_corre('textura_lados')
        pin_pon('GRTW', geo('QA'))
        pin_pon('GRTH', geo('QB'))
        # un patrón heredado está fijo en la página y no se mueve con el grupo
        no, t = ptmp('mg_no'), ptmp('mg_t')
        b.clear(no)
        for x in (PATRON_ID, c['SH_PATRON'], geo('TPH'), geo('MOACT')):
            b.copy(x, no, SCRATCH)
        for x in (c['FORM_GRUPO_S'], c['FORM_GRUPO_I'], geo('QA'), geo('QB')):
            b.is_zero(x, t, PT, SCRATCH)
            b.copy(t, no, SCRATCH)
        b.clear(t)
        b.clear(pin('GRP'))
        b.is_zero(no, pin('GRP'), PT, SCRATCH)
        b.clear(no)

        p_if(pin('GRP'), lambda: huella([P_FORM_OBJ, P_FORM_RES]))
        como_se_compone()
        pin_corre('grupo_busca')
        b.clear(ya)
        b.eq_char(pin('GRV'), 1, ya, PT, PT2)
        entero = ptmp('mg_entero')
        b.eq_char(pin('GRV'), 2, entero, PT, PT2)

        def sin_recorte():
            # se guarda entero: el recorte de fuera, al componerlo
            geo_corre('textura')
            geo_a_tiras()
            for x in (CP_NIVEL, CLIP_X0, CLIP_Y0):
                b.clear(x)
            for d, s in ((CLIP_X1, Wpx), (CLIP_Y1, Hpx)):
                _copy_r(d, s)
        b.if_(entero, sin_recorte)

    def como_se_compone():
        for n, c in (('ALFA', CA_FILL), ('MODO', BLEND_ID), ('MSK', SMASK_ID)):
            pin_pon(n, c)
        caja_de_recorte()

    def cerrar_capa(tipo):
        """Tras el Q del formulario: compone el grupo o deja lista la máscara."""
        f1, f2 = ptmp('cap_f1'), ptmp('cap_f2')
        b.eq_char(tipo, 1, f1, PT, PT2)
        b.eq_char(tipo, 2, f2, PT, PT2)
        b.clear(tipo)

        def grupo():
            como_se_compone()
            pin_corre('cierra_capa')

        def mascara():
            pin_pon('MSK', CAPA_USO)

            def datos(d):
                for j, n in enumerate(('TIPO', 'PR', 'PG', 'PB')):
                    pin_pon(n, _capa_dato(d, j))
                _copy_r(pars.c['SH_V0'], pars.c['RT_TR%d' % d])
            _con_depth_actual(datos)
            b.clear(geo('SPH'))
            p_if(pars.c['SH_V0'], lambda: sh_gen.tabular_funcion(
                lambda i, v: (pin_pon('GNIV', i), pin_pon('GVAL', v),
                              pin_corre('transfiere'))))
            caja_de_recorte()
            pin_corre('cierra_mascara')
            b.clear(SMASK_ID)
            b.copy(CAPA_USO, SMASK_ID, SCRATCH)
        b.if_(f1, grupo)
        b.if_(f2, mascara)

    def iniciar_estado_formas():
        fun_corre('arranca')
        b.set(F_CAP_MAXCELL, FORM_CAP_MAX)
        b.clear(pars.c['SH_ACT'])
        b.clear(pars.c['SH_FOUND'])
        b.clear(pars.c['FORM_DIRECTO'])
        b.clear(pars.c['SH_PATRON'])
        for n in ('TPH', 'FPH', 'SPH', 'MOACT', 'MOAHORA', 'MOHON'):
            b.clear(geo(n))
        b.clear(F_DEPTH)
        b.clear(F_HONDO)
        b.clear(F_HONDOS)
        for n, v in (('CS_DUENO', 1), ('CS_TROZO', 1), ('CS_META', 0)):
            pars.poner(n, v)
        b.clear(F_CUR_OFF)
        b.clear(F_CUR_OBJ)
        b.clear(F_CAP_ACT)
        b.clear(F_CAP_OK)
        b.clear(F_CAP_LEN)
        b.clear(F_HIT)
        b.clear(F_NEWDEPTH)
        b.clear(F_CUR_RES)
        b.copy(P_RES_PAGE, F_CUR_RES, SCRATCH)
        b.clear(fuentes_rt.c['FR_PUESTA'])
        b.clear(fuentes_rt.c['FR_PIDE'])
        fotos_corre('pagina')
        for cell in F_KEY + F_TMP + F_AUX:
            b.clear(cell)
        for d in range(F_SLOT_MAX):
            base = F_SLOT_BASE + d * F_SLOT_STRIDE
            for off in (*range(10), FS_PISO, FS_TROZO):
                b.clear(base + off)
        b.clear(pars.c['Q_PISO'])
        for j in range(FORM_MAX_DEPTH * 6):
            b.clear(F_KEY_STACK + j)
        for c in F_GRUPO_STATE:
            b.clear(c)
        b.clear(pin('ILEST'))
        b.clear(pin('ILGRA'))
        for n in DEFECTO:
            b.clear(pars.c[n])
        for cell in F_OCG_STATE:
            b.clear(cell)

    def aplicar_matriz_form():
        """CTM = /Matrix x CTM, con ocho decimales."""
        for i in range(6):
            geo_pon('OP%dS' % (5 - i), pars.c['MATS%d' % i])
            geo_pon('OP%dM' % (5 - i), pars.c['MATV%d' % i])
        apply_cm()

    def invalidar_captura():
        b.clear(F_CAP_OK)

    def capturar_rect():
        """Añade (PX0,PY0,PX1,PY1,CR,CG,CB) a la lista de captura si cabe."""
        c_act = F_AUX[0]
        b.clear(c_act)
        b.copy(F_CAP_ACT, c_act, SCRATCH)
        def activa():
            # Con clip por camino activo la lista de rectangulos no lo
            # representa: se invalida la captura (la Form no se cachea).
            c_cp = F_AUX[3]
            b.clear(c_cp)
            b.copy(Lcam.c('CLIP_HAY'), c_cp, SCRATCH)

            def con_clip():
                b.clear(F_CAP_OK)

            b.if_(c_cp, con_clip)
            c_ok = F_AUX[1]
            b.clear(c_ok)
            b.copy(F_CAP_OK, c_ok, SCRATCH)
            def valida():
                idx = F_AUX[2]
                b.clear(idx)
                for _ in range(7):
                    b.copy(F_CAP_LEN, idx, SCRATCH)
                tmpw = F_AUX[4]
                for src in (PX0, PY0, PX1, PY1, CR, CG, CB):
                    b.clear(tmpw)
                    idx_mod.escribir_idx(b, corredor=FORM_CAP_CORR,
                                         base=FORM_CAP_BASE, idx=idx,
                                         val=src, tmp=tmpw)
                    b.add(idx, 1)
                b.add(F_CAP_LEN, 1)
                _lt_r(F_CAP_LEN, F_CAP_MAXCELL, F_AUX[5])
                _not_r(F_AUX[5], F_AUX[6])
                def lleno():
                    b.clear(F_CAP_OK)
                b.if_(F_AUX[6], lleno)
            b.if_(c_ok, valida)
        b.if_(c_act, activa)

    def append_slot_direct(x0, y0, x1, y1, r, g, bl, kind=0):
        """Añade un rectángulo ya en píxeles a la siguiente ranura libre."""
        sx0 = tmp('sd_sx0'); sw = tmp('sd_sw'); sy0 = tmp('sd_sy0')
        sy1 = tmp('sd_sy1'); sh = tmp('sd_sh')
        f_val = F_AUX[0]; f_x = F_AUX[1]; f_y = F_AUX[2]
        f_n = F_AUX[3]
        _lt_r(x0, x1, f_x)
        _lt_r(y0, y1, f_y)
        _and_r(f_x, f_y, f_val)
        _lt_r(NFORMAS, C16, f_n)
        f_out = F_AUX[9]
        _and_r(f_val, f_n, f_out)
        pal = tmp('sd_pal')

        def válido():
            txn_color_a_paleta(r, g, bl, pal)
            b.clear(sx0); b.copy(x0, sx0, SCRATCH)
            b.clear(sw); b.copy(x1, sw, SCRATCH)
            b.sub_cell(sw, sx0, tmp('sd_st'))
            b.clear(sy0); b.copy(Hpx, sy0, SCRATCH)
            b.sub_cell(sy0, y1, tmp('sd_st2'))
            b.clear(sy1); b.copy(Hpx, sy1, SCRATCH)
            b.sub_cell(sy1, y0, tmp('sd_st3'))
            b.clear(sh); b.copy(sy1, sh, SCRATCH)
            b.sub_cell(sh, sy0, tmp('sd_st4'))
            for k in range(K):
                b.clear(F_TMP[0]); b.clear(F_TMP[1])
                b.eq_char(NFORMAS, k, F_TMP[2], F_TMP[0], F_TMP[1])
                def copia(k=k):
                    for off, src in ((SX0, sx0), (SW, sw), (SY0, sy0),
                                     (SY1, sy1), (SR, r), (SG, g),
                                     (SB, bl)):
                        b.clear(slot(k, off))
                        b.copy(src, slot(k, off), SCRATCH)
                    for off in (WLEFT, WREM, WAY, SLWX, SLWY):
                        b.clear(slot(k, off))
                    b.clear(slot(k, SPAL))
                    b.copy(pal, slot(k, SPAL), SCRATCH)
                    b.clear(slot(k, SKIND))
                    b.clear(slot(k, SPREF))
                    b.clear(slot(k, S_ES_IMG))
                    if kind:
                        b.set(slot(k, SKIND), int(kind))
                    for dst_c, src_c in (
                            (SK_CLIPX0, CLIP_X0), (SK_CLIPY0, CLIP_Y0),
                            (SK_CLIPX1, CLIP_X1), (SK_CLIPY1, CLIP_Y1),
                            (SK_CLIP_NIVEL, CP_NIVEL),
                            (SK_ALFA, CA_FILL), (SK_BLEND, BLEND_ID),
                            (SK_SMASK, SMASK_ID)):
                        b.clear(slot(k, dst_c))
                        b.copy(src_c, slot(k, dst_c), SCRATCH)
                b.if_(F_TMP[2], copia)
            b.add(NFORMAS, 1)
        b.if_(f_out, válido)

    def hueco_form():
        """FORM_DSTOFF = fin del contenido en curso, FORM_CAP = lo que queda."""
        c = pars.c
        pars.poner('FORM_DSTOFF', 0)
        dentro = ptmp('hf_dentro')
        b.is_nonzero(F_DEPTH, dentro, PT, SCRATCH)
        def tras_el_de_fuera():
            b.copy(F_CUR_OFF, c['FORM_DSTOFF'], SCRATCH)
            # el que se lee a trozos no ocupa sitio; su CS_TROZO puede estar
            # ya en la ranura
            pars.copiar('CS_TROZO', 'ST_F2')
            _con_depth(lambda d: b.copy(
                F_SLOT_BASE + d * F_SLOT_STRIDE + FS_TROZO, c['ST_F2'],
                SCRATCH))
            pars.si_cero('ST_F2', lambda: [
                b.copy(o, c['FORM_DSTOFF'], SCRATCH) for o in (P_POS, P_REM)])
        b.if_(dentro, tras_el_de_fuera)
        pars.poner('FORM_CAP', FORM_ORIGEN)
        pars.menor('FORM_DSTOFF', 'FORM_CAP', 'ST_F2')
        pars.si('ST_F2', lambda: pars.poner('FORM_DSTOFF', FORM_ORIGEN))
        pars.poner('FORM_CAP', FORM_ORIGEN + FORM_TOTAL)
        pars.restar('FORM_CAP', 'FORM_DSTOFF')

    def aplicar_clip_bbox_form():
        """Apunta el recorte al /BBox: lo hace pintar_pendiente().

        Se recorta por el paralelogramo exacto, no por su caja.  Sin /BBox se
        apunta igual, sin camino: abrir_capa cuenta con que el pintor tiene ya
        la caja de recorte de este formulario.
        """
        for n in ('RELLENA', 'TRAZA', 'RECORTA'):
            b.clear(pin(n))
        b.set(pin('PEND'), 1)
        f_ok = tmp('fbb_ok')
        b.clear(f_ok)
        b.copy(pars.c['FORM_BBOX_OK'], f_ok, SCRATCH)

        def cuerpo():
            for i in range(4):
                geo_pon('OP%dS' % (3 - i), pars.c['BBOX_S%d' % i])
                geo_pon('OP%dM' % (3 - i), pars.c['BBOX_V%d' % i])
            geo_corre('caja')
            geo_corre('rectangulo')
            b.set(geo('OPC'), 5)
            pin_orden()
            b.set(pin('RECORTA'), 1)
        b.if_(f_ok, cuerpo)

    def estado_de_mascara():
        """Estado con el que se pinta el /G de una máscara: la CTM vigente,
        la caja de recorte y nada de la transparencia de fuera.

        Fuera de la caja la máscara no se usa: `gs` va dentro de un q y el
        recorte solo puede encoger mientras dure."""
        for n in (CP_NIVEL, BLEND_ID, SMASK_ID):
            b.clear(n)
        for n in (CA_FILL, CA_STROKE):
            b.clear(n)
            b.set(n, 255)

    def colocar_apariencia():
        """Matriz que lleva la apariencia a su /Rect."""
        for n, sg, mg, k in (('AB', 'BBOX_S', 'BBOX_V', 4),
                             ('AM', 'MATS', 'MATV', 6),
                             ('AR', 'ANOT_RS', 'ANOT_RV', 4)):
            for i in range(k):
                geo_pon('%s%dS' % (n, i), pars.c['%s%d' % (sg, i)])
                geo_pon('%s%dM' % (n, i), pars.c['%s%d' % (mg, i)])
        geo_corre('coloca')
        apply_cm()

    def abiertos(metodo):
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(getattr(ABIERTOS, metodo)))

    def carga_o_reusa():
        """El contenido del formulario en FORM_DSTOFF, si no está ya ahí"""
        c = pars.c
        esta, falta = ptmp('cf_esta'), ptmp('cf_falta')
        for n, x in (('FYN', F_DEPTH), ('FYO', c['FORM_OFF']),
                     ('FYD', c['FORM_DSTOFF'])):
            pin_pon(n, x)
        abiertos('busca')
        b.is_zero(pin('FYL'), falta, PT, SCRATCH)
        b.is_nonzero(pin('FYL'), esta, PT, SCRATCH)

        def reusa():
            pin_saca('FYL', c['FORM_LEN'])
            b.sub(c['FORM_LEN'], 1)
            pars.poner('ST_OK', 1)

        def carga():
            abiertos('olvida')
            forma_busca()
            ya, no_ya = ptmp('cf_ya'), ptmp('cf_noya')
            pin_saca('GTHAY', ya)
            b.is_zero(ya, no_ya, PT, SCRATCH)
            b.if_(ya, lambda: (pin_saca('GTLE', c['FORM_LEN']),
                               pars.poner('ST_OK', 1)))
            b.if_(no_ya, pars.cargar_form_stream)
            pars.si('ST_NOCABE', lambda: pars.poner('ST_OK', 0))

            def apunta():
                pin_pon('FYL', c['FORM_LEN'])
                abiertos('apunta')
            p_if(c['ST_OK'], apunta)
        b.if_(esta, reusa)
        b.if_(falta, carga)

    def ejecutar_do():
        """Ejecuta `/Nombre Do`: Form XObject on-demand + caché.

        Si el Form es una lista de rectángulos ya vista con el mismo objeto y
        la misma CTM efectiva, un acierto de ``CacheFormas`` reproduce sus
        formas sin volver a cargar/descomprimir su stream.  Un fallo lo carga
        con ``pdfparse.cargar_form_stream``, ejecuta su contenido en su propio
        espacio (CTM = Matrix × CTM) y, al cerrarlo, guarda la lista capturada.
        """
        c_max = F_AUX[0]
        b.clear(c_max)
        b.set(c_max, FORM_MAX_DEPTH)
        _lt_r(F_DEPTH, c_max, F_AUX[1])

        def aun_cabe():
            """Un `Do` corriente puede ir más hondo, con una cuenta por página:
            un formulario que se llama a sí mismo no acabaría."""
            tope, uno = ptmp('fh_max'), ptmp('fh_uno')
            uno_, dos, tres = (ptmp('fh_f%d' % i) for i in range(3))
            b.eq_char(DO_PEND, 1, uno, PT, PT2)
            b.set(tope, _pintor.MAX_HONDO)
            _lt_r(F_HONDO, tope, uno_)
            b.set(tope, HONDOS_MAX)
            _lt_r(F_HONDOS, tope, dos)
            b.clear(PT)
            b.and_(uno_, dos, tres, PT)
            b.clear(PT)
            b.and_(tres, uno, F_AUX[1], PT)
        lleno = ptmp('fh_lleno')
        b.is_zero(F_AUX[1], lleno, PT, SCRATCH)
        b.if_(lleno, aun_cabe)

        def _ocg_salvo_mascara(cuerpo):
            fdir = tmp('do_form_dir')
            b.is_zero(pars.c['FORM_DIRECTO'], fdir, tmp('do_form_dirt'),
                      SCRATCH)
            b.if_(fdir, cuerpo)

        def con_hueco():
            b.clear(pars.c['FORM_CURRES'])
            b.copy(F_CUR_RES, pars.c['FORM_CURRES'], SCRATCH)
            es_masc = ptmp('do_masc')
            b.eq_char(DO_PEND, 2, es_masc, PT, PT2)
            b.clear(pars.c['FORM_DIRECTO'])
            b.copy(es_masc, pars.c['FORM_DIRECTO'], SCRATCH)
            b.clear(es_masc)
            # la baldosa de un mosaico tampoco se busca por nombre
            b.eq_char(DO_PEND, 3, es_masc, PT, PT2)
            b.clear(geo('MOAHORA'))

            def es_baldosa():
                b.set(geo('MOAHORA'), 1)
                b.set(pars.c['FORM_DIRECTO'], 1)
                geo_saca('MOOBJ', pars.c['RT_SM_OBJ'])
            b.if_(es_masc, es_baldosa)
            # ni la apariencia de una anotación
            b.eq_char(DO_PEND, 4, es_masc, PT, PT2)
            b.clear(geo('ANAHORA'))

            def es_apariencia():
                b.set(geo('ANAHORA'), 1)
                b.set(pars.c['FORM_DIRECTO'], 1)
                b.copy(pars.c['AN_FORM'], pars.c['RT_SM_OBJ'], SCRATCH)
            b.if_(es_masc, lambda: (b.clear(pars.c['RT_SM_OBJ']),
                                    es_apariencia()))
            pars.preparar_form()
            c_ok = F_AUX[2]
            b.clear(c_ok)
            b.copy(P_FORM_OK, c_ok, SCRATCH)
            c_no = tmp('do_no_form')
            c_nt = tmp('do_no_form_t')
            b.is_zero(c_ok, c_no, c_nt, SCRATCH)
            # Form oculto por /OC (OCG): no se ejecuta ni se cachea, y no
            # debe caer al camino de imagen.
            f_hid = tmp('do_form_hid')
            f_hid_t = tmp('do_form_hid_t')
            b.clear(f_hid)
            b.clear(f_hid_t)
            b.is_nonzero(pars.c['FORM_OCULTO'], f_hid, f_hid_t, SCRATCH)

            def form_oculto():
                b.clear(c_ok)
                b.clear(c_no)

            b.if_(f_hid, form_oculto)
            # ni nada de lo que haya en una capa oculta, salvo el /G de una
            # máscara: `gs` cambia el estado también ahí
            p_if(pars.c['OCG_OCULTO'], lambda: _ocg_salvo_mascara(form_oculto))
            def form_ok():
                push_state()
                de_mascara = ptmp('do_de_masc')
                b.is_zero(geo('MOAHORA'), de_mascara, PT, SCRATCH)
                b.if_(de_mascara, lambda: p_if(pars.c['FORM_DIRECTO'],
                                               estado_de_mascara))
                p_if(geo('ANAHORA'), colocar_apariencia)
                aplicar_matriz_form()
                p_if(geo('MOAHORA'), lambda: (geo_corre('baldosa'),
                                              apply_cm()))
                # la caché de listas de rectángulos no se usa: perdería el
                # antialias
                b.clear(F_AUX[3])
                normal = ptmp('do_normal')
                b.is_zero(pars.c['FORM_DIRECTO'], normal, PT, SCRATCH)
                b.if_(normal, lambda: p_if(pars.c['FORM_BBOX_OK'],
                                           lambda: mirar_grupo(F_AUX[3])))
                hace_falta = ptmp('do_falta')
                b.is_zero(F_AUX[3], hace_falta, PT, SCRATCH)
                b.if_(hace_falta, lambda: forma_repetida(F_AUX[3]))

                def acierto():
                    invalidar_captura()
                    pop_state()
                def fallo():
                    # Un Form hijo invalida la captura del padre.
                    b.clear(F_CAP_OK)
                    b.clear(F_CAP_ACT)
                    b.if_(en_el_tope(), desliza)
                    _con_depth(_guardar_clave_stack)
                    _con_depth(_guardar_slot)
                    new_off = F_AUX[5]
                    b.clear(new_off)
                    hueco_form()
                    b.clear(new_off)
                    b.copy(pars.c['FORM_DSTOFF'], new_off, SCRATCH)
                    pars.poner('ST_TRUNC', 0)
                    pars.poner('ST_NOCABE', 0)
                    carga_o_reusa()
                    pars.poner('FORM_CAP', FORM_AP_MAX)
                    a_trozos = ptmp('do_a_trozos')
                    b.clear(a_trozos)
                    pars.sumar('ST_TRUNC', 'ST_NOCABE')
                    pars.si('ST_NOCABE', lambda: (
                        b.set(a_trozos, 1), pars.poner('ST_OK', 1),
                        pars.poner('FORM_LEN', 0)))
                    c_st = F_AUX[6]
                    b.clear(c_st)
                    b.copy(P_ST_OK, c_st, SCRATCH)
                    def cargado():
                        _con_depth(_guardar_grupo_form)
                        b.add(F_DEPTH, 1)
                        for n in ('MOAHORA', 'ANAHORA'):
                            p_if(geo(n), lambda: b.clear(
                                pars.c['FORM_DIRECTO']))
                        pedir_capa(pars.c['FORM_DIRECTO'])
                        aplicar_clip_bbox_form()
                        b.clear(F_CUR_RES)
                        b.copy(P_FORM_RES, F_CUR_RES, SCRATCH)
                        b.clear(F_CUR_OBJ)
                        b.copy(P_FORM_OBJ, F_CUR_OBJ, SCRATCH)
                        b.clear(F_CUR_OFF)
                        b.copy(new_off, F_CUR_OFF, SCRATCH)
                        b.clear(P_POS)
                        b.clear(P_REM)
                        b.copy(P_FORM_LEN, P_REM, SCRATCH)
                        # empezar el stream del Form con lexer y pila OCG
                        # limpios (el estado del padre esta en el slot)
                        b.clear(PREV)
                        b.set(PREV, 32)
                        b.clear(pars.c['OCG_PREV2'])
                        b.set(pars.c['OCG_PREV2'], 32)
                        _limpiar_lexer_form()
                        # sin caché de rectángulos: perdería el antialias
                        b.clear(F_CAP_ACT)
                        b.clear(F_CAP_OK)
                        b.clear(F_CAP_LEN)
                        _patron_bf.empujar_ctm_defecto(b, D_CTM)

                        def empieza_a_trozos():
                            pars.copiar('FORM_OFF', 'CS_FORMA')
                            b.add(pars.c['CS_FORMA'], 1)
                            pars.emitir_forma_stream()
                            pars.poner('CS_TROZO', 1)
                            pars.poner('CS_META', 0)
                            pin_pon_c('CS_DUENO', F_DEPTH)
                        b.if_(a_trozos, empieza_a_trozos)
                    def no_cargado():
                        cerrar_estado()
                        _con_depth(_reponer_piso)
                        _con_depth(_reponer_trozo)
                        p_if(F_HONDO, desliza_atras)
                    b.clear(F_AUX[7])
                    b.copy(c_st, F_AUX[7], SCRATCH)
                    b.if_(c_st, cargado)
                    _not_r(F_AUX[7], F_AUX[8])
                    b.if_(F_AUX[8], no_cargado)
                b.clear(F_AUX[4])
                b.copy(F_AUX[3], F_AUX[4], SCRATCH)
                b.if_(F_AUX[3], acierto)
                _not_r(F_AUX[4], F_AUX[8])
                b.if_(F_AUX[8], fallo)
            b.if_(c_ok, form_ok)
            # el /G de una máscara nunca es una imagen
            p_if(pars.c['FORM_DIRECTO'], lambda: b.clear(c_no))
            b.if_(c_no, ejecutar_do_imagen)
        hondo = ptmp('do_hondo')
        b.is_zero(F_AUX[1], hondo, PT, SCRATCH)
        # lo que se deja sin dibujar por hondo no vale para otras veces
        b.if_(hondo, lambda: b.set(pin('GRNO'), 1))
        b.if_(F_AUX[1], con_hueco)
        b.clear(pars.c['FORM_DIRECTO'])

    def pin_pon_c(nombre, profundidad):
        """CS_DUENO = nivel + 1"""
        b.clear(pars.c[nombre])
        b.copy(profundidad, pars.c[nombre], SCRATCH)
        b.add(pars.c[nombre], 1)

    def vuelve_a_su_trozo():
        """Lo de fuera se lee a trozos y puede que dentro se haya leído así
        otra cosa: entonces se empieza de nuevo y se salta hasta donde iba."""
        c = pars.c
        pin_pon_c('CS_OTRO', F_DEPTH)
        pars.copiar('CS_OTRO', 'ST_F2')
        pars.restar('ST_F2', 'CS_DUENO')

        def de_nuevo():
            pars.copiar('CS_OTRO', 'CS_DUENO')
            pars.copiar('CS_TROZO', 'CS_META')
            pars.poner('CS_TROZO', 1)
            for de, a in ((P_POS, 'CS_VPOS'), (P_REM, 'CS_VREM')):
                b.clear(c[a])
                b.copy(de, c[a], SCRATCH)
            pars.poner('CS_FORMA', 0)
            fuera, dentro = ptmp('vt_fuera'), ptmp('vt_dentro')
            b.is_zero(F_DEPTH, fuera, PT, SCRATCH)
            b.is_nonzero(F_DEPTH, dentro, PT, SCRATCH)
            b.if_(fuera, pars.emitir_contenidos_stream)

            def forma():
                b.copy(F_CUR_OBJ, c['CS_FORMA'], SCRATCH)
                b.add(c['CS_FORMA'], 1)
                pars.emitir_forma_stream()
            b.if_(dentro, forma)
        pars.si('ST_F2', de_nuevo)

    def cerrar_form():
        """Fin del contenido de un Form: guarda caché si procede y restaura."""
        # 1) Si la captura es válida y no vacía, guardar en CacheFormas.
        c_ok = F_AUX[0]
        b.clear(c_ok)
        b.copy(F_CAP_OK, c_ok, SCRATCH)
        def guardar():
            c_len = F_AUX[1]
            b.clear(c_len)
            b.copy(F_CAP_LEN, c_len, SCRATCH)
            c_nz = F_AUX[2]
            _bool_r(c_len, c_nz, 'close')
            def hay():
                _cargar_clave_actual_a_fkey()
                _cache_clave_desde(F_KEY)
                cache_forms.emitir_asignar(b)
                num_c = cache_forms.g(125)
                stride_c = cache_forms.g(126)
                b.clear(num_c); b.copy(F_CAP_LEN, num_c, SCRATCH)
                b.clear(stride_c); b.set(stride_c, 7)
                cache_forms.emitir_guardar_lista(b,
                                                 cache_forms.c('SLOT'),
                                                 num_c, stride_c,
                                                 FORM_CAP_BASE)
            b.if_(c_nz, hay)
        b.if_(c_ok, guardar)
        # 2) Restaurar estado gráfico, profundidad y cursores del padre.
        texto_suelta()
        cerrar_estado()
        # un W sin operador de pintura detrás no recorta lo de fuera
        b.clear(CLIP_PEND)
        b.clear(CLIP_PEND_EO)
        _patron_bf.pop_ctm_defecto(b)
        tipo = ptmp('cap_tipo')
        b.clear(tipo)

        def lee_tipo(d):
            b.copy(CAPA_TIPO_BASE + d, tipo, SCRATCH)
            b.clear(CAPA_TIPO_BASE + d)
        _con_depth_actual(lee_tipo)
        cerrar_capa(tipo)
        b.sub(F_DEPTH, 1)
        forma_acabada()
        def _restaurar_y_limpiar_clip(d):
            _limpiar_lexer_form()
            _restaurar_slot(d)
            if d == 0:
                b.clear(TX_CLIP_ACTIVO)
        _con_depth(_restaurar_y_limpiar_clip)
        p_if(F_HONDO, desliza_atras)
        pars.si('CS_TROZO', vuelve_a_su_trozo)
        t3_restaurar_si_toca()
        si_vuelve_de_baldosa(sigue_mosaico)

    def handle_minus():
        geo_corre('numero')
        b.set(NEG, 1)
        b.clear(FRAC)
        b.clear(FCNT)
        b.clear(FVAL)
        b.clear(IN_NUM)
        b.clear(NUM)

    def handle_dot():
        b.is_zero(FRAC, G1, PLT0, SCRATCH)
        def abre():
            b.set(FRAC, 1)
            b.clear(FCNT)
            b.clear(FVAL)
            b.is_zero(IN_NUM, G2, PLT0, SCRATCH)
            b.set(IN_NUM, 1)
            def inicia_num():
                b.clear(NUM)
            b.if_(G2, inicia_num)
        b.if_(G1, abre)

    def ejecuta_cmd():
        contador = [0]

        def nueva(prefix):
            contador[0] += 1
            return ptmp('ec_%s_%d' % (prefix, contador[0]))

        # --- Aplanado de curvas Bezier (curvas_bf.py) --------------------
        _CRV_CONSTS = {'crv_k96': CRV_K96, 'crv_k384': CRV_K384,
                       'crv_k1536': CRV_K1536}
        _CRV_FLAGS = {'crv_gt1': CRV_GT1, 'crv_gt2': CRV_GT2,
                      'crv_gt3': CRV_GT3}

        class _AritCurvas:
            pass

        _CRV_VT = {}

        def _crv_tmp(nombre):
            # Celdas positivas propias: son variables vivas durante todo el
            # aplanado; los temporales negativos del layout se comparten como
            # scratch y no sirven para valores persistentes.
            if nombre not in _CRV_VT:
                idx = len(_CRV_VT)
                assert idx < _CRV_VT_MAX, ('temporales de curvas desbordan', nombre)
                _CRV_VT[nombre] = _CRV_VT_BASE + idx
            return _CRV_VT[nombre]

        def _crv_adaptador(segmento):
            A = _AritCurvas()
            A.tmp = _crv_tmp
            A.const = lambda nombre, valor: _CRV_CONSTS[nombre]
            A.flag = lambda nombre: _CRV_FLAGS[nombre]
            A.scratch = lambda: SCRATCH
            A.segmento = segmento
            return A

        def volcar_pendiente():
            """Vuelca el segmento pendiente (PEND_*) al camino actual.

            Delega en el modo streaming (lote pequeño o acumulador denso) y
            limpia la marca ADD_PEND para no repetirlo en el bucle principal.
            """
            cam_anadir_segmento()
            b.clear(ADD_PEND)

        def p_any_cell(cell, vals):
            acc = None
            for v in vals:
                f = nueva('a')
                b.eq_char(cell, v, f, PT, PT2)
                if acc is None:
                    acc = f
                else:
                    nxt = nueva('o')
                    p_or(acc, f, nxt)
                    acc = nxt
            return acc

        def p_eq(cell, v):
            f = nueva('e')
            b.eq_char(cell, v, f, PT, PT2)
            return f

        def p_isnz_new(cell):
            f = nueva('nz')
            p_isnz(cell, f)
            return f

        def pair_set(ds, dm, ss, sm):
            p_set(ds, ss)
            p_set(dm, sm)

        ipath = p_any_cell(CMD, [1, 2, 3, 4, 5, 11, 12, 13])
        ipaint = p_any_cell(CMD, [6, 7, 8, 9, 10, 14, 15])
        b.clear(ADD_PEND)

        def bloques_camino():
            b.clear(PATHACT)
            b.clear(PATHNEWTYPE)
            NEWX_D = dtmp('pa_newx')
            NEWY_D = dtmp('pa_newy')
            CURX_D = dtmp('pa_curx')
            CURY_D = dtmp('pa_cury')
            SUBX_D = dtmp('pa_subx')
            SUBY_D = dtmp('pa_suby')
            TX_D = dtmp('pa_tx')
            TY_D = dtmp('pa_ty')
            CLX_D = dtmp('pa_clx')
            CLY_D = dtmp('pa_cly')
            XOP = D_OP[1]
            YOP = D_OP[0]

            def cmd_m():
                para_ranura(lambda: (dcopia(NEWX_D, XOP), dcopia(NEWY_D, YOP)))
                b.set(PATHNEWTYPE, 1)
                b.set(PATHACT, 1)

            def cmd_l():
                para_ranura(lambda: (dcopia(NEWX_D, XOP), dcopia(NEWY_D, YOP)))
                b.set(PATHNEWTYPE, 2)
                b.set(PATHACT, 1)

            def cmd_close():
                b.set(PATHACT, 2)

            fm = p_eq(CMD, 1)
            fl = p_eq(CMD, 2)
            fh = p_eq(CMD, 3)
            fc = p_eq(CMD, 5)
            b.if_(p_any_cell(CMD, [1, 2]), lambda: geo_corre('uno'))
            b.if_(fm, cmd_m)
            b.if_(fl, cmd_l)
            # `h` no lleva operandos: si sobra alguno, no cuenta
            b.if_(fh, cmd_close)
            b.if_(fc, cmd_close)

            fnew = p_eq(PATHACT, 1)

            def transforma_nuevo():
                dtransform(NEWX_D, NEWY_D, TX_D, TY_D)
                dclamp_nonneg(TX_D, D_WPX, CLX_D)
                da_pixel(CLX_D, NEW_IMG_X)
                dclamp_nonneg(TY_D, D_HPX, CLY_D)
                da_pixel(CLY_D, NEW_IMG_Y)

            para_ranura(lambda: p_if(fnew, transforma_nuevo))

            def mueve():
                fop = p_isnz_new(PATH_OPEN)

                def cierra_anterior():
                    p_set(PEND_X0, CUR_IMG_X)
                    p_set(PEND_Y0, CUR_IMG_Y)
                    p_set(PEND_X1, SUB_IMG_X)
                    p_set(PEND_Y1, SUB_IMG_Y)
                    b.set(PEND_IMP, 1)
                    b.set(ADD_PEND, 1)

                p_if(fop, cierra_anterior)
                dcopia(SUBX_D, NEWX_D)
                dcopia(SUBY_D, NEWY_D)
                dcopia(CURX_D, NEWX_D)
                dcopia(CURY_D, NEWY_D)
                p_set(SUB_IMG_X, NEW_IMG_X)
                p_set(SUB_IMG_Y, NEW_IMG_Y)
                p_set(CUR_IMG_X, NEW_IMG_X)
                p_set(CUR_IMG_Y, NEW_IMG_Y)
                b.set(PATH_OPEN, 1)
                b.set(PATH_HAS, 1)

            def linea():
                fop = p_isnz_new(PATH_OPEN)
                fno = nueva('no')
                p_not(fop, fno)

                def abre_sub():
                    dcopia(SUBX_D, CURX_D)
                    dcopia(SUBY_D, CURY_D)
                    p_set(SUB_IMG_X, CUR_IMG_X)
                    p_set(SUB_IMG_Y, CUR_IMG_Y)
                    b.set(PATH_OPEN, 1)

                p_if(fno, abre_sub)
                p_set(PEND_X0, CUR_IMG_X)
                p_set(PEND_Y0, CUR_IMG_Y)
                p_set(PEND_X1, NEW_IMG_X)
                p_set(PEND_Y1, NEW_IMG_Y)
                b.clear(PEND_IMP)
                b.set(ADD_PEND, 1)
                dcopia(CURX_D, NEWX_D)
                dcopia(CURY_D, NEWY_D)
                p_set(CUR_IMG_X, NEW_IMG_X)
                p_set(CUR_IMG_Y, NEW_IMG_Y)
                b.set(PATH_HAS, 1)

            ftype1 = p_eq(PATHNEWTYPE, 1)
            ftype2 = p_eq(PATHNEWTYPE, 2)
            b.clear(geo('OPC'))
            b.copy(PATHNEWTYPE, geo('OPC'), SCRATCH)
            para_ranura(lambda: (b.if_(ftype1, mueve), b.if_(ftype2, linea)))
            b.clear(ftype1)
            b.clear(ftype2)

            fcerr = p_eq(PATHACT, 2)

            def cerrar_sub():
                fop = p_isnz_new(PATH_OPEN)

                def hace_cierre():
                    p_set(PEND_X0, CUR_IMG_X)
                    p_set(PEND_Y0, CUR_IMG_Y)
                    p_set(PEND_X1, SUB_IMG_X)
                    p_set(PEND_Y1, SUB_IMG_Y)
                    b.clear(PEND_IMP)
                    b.set(ADD_PEND, 1)
                    dcopia(CURX_D, SUBX_D)
                    dcopia(CURY_D, SUBY_D)
                    p_set(CUR_IMG_X, SUB_IMG_X)
                    p_set(CUR_IMG_Y, SUB_IMG_Y)
                    b.set(PATH_HAS, 1)

                p_if(fop, hace_cierre)
                b.clear(PATH_OPEN)

            b.if_(p_eq(PATHACT, 2), lambda: b.set(geo('OPC'), 3))
            para_ranura(lambda: b.if_(fcerr, cerrar_sub))
            b.clear(fcerr)

            def cmd_curva(tipo):
                """c (0), v (1) e y (2) de PDF"""
                b.set(geo('OPC'), 6 if tipo == 1 else 4)
                geo_corre('dos' if tipo else 'tres')
                para_ranura(lambda: curva_de_ranura(tipo))

            def curva_de_ranura(tipo):
                """Aplana y anade segmentos.

                P0 es el punto actual (CURX_D/CURY_D en usuario); los puntos
                de control y el final salen de D_OP. Se transforman los cuatro
                a pantalla y `curvas_bf.aplanar` emite 1, 2, 4 u 8 vertices;
                cada uno se recorta a pagina, se redondea a pixel y se anade
                como segmento como haria `l`, con cupo MAXSEG.
                """
                fop = p_isnz_new(PATH_OPEN)
                fno = nueva('cno')
                p_not(fop, fno)

                def abre_sub():
                    dcopia(SUBX_D, CURX_D)
                    dcopia(SUBY_D, CURY_D)
                    p_set(SUB_IMG_X, CUR_IMG_X)
                    p_set(SUB_IMG_Y, CUR_IMG_Y)
                    b.set(PATH_OPEN, 1)

                p_if(fno, abre_sub)
                # Celdas enteras de los cuatro puntos de control en pantalla.
                pts = [(ptmp('crv_x0'), ptmp('crv_y0')),
                       (ptmp('crv_x1'), ptmp('crv_y1')),
                       (ptmp('crv_x2'), ptmp('crv_y2')),
                       (ptmp('crv_x3'), ptmp('crv_y3'))]
                tx = dtmp('crv_tx')
                ty = dtmp('crv_ty')
                fcap = ptmp('crv_fcap')

                def a_pixel(xs, ys, ox, oy):
                    dtransform(xs, ys, tx, ty)
                    for ts, lim, o in ((tx, Wpx, ox), (ty, Hpx, oy)):
                        digitos.a_pixel(b, ts, A_SIG, o, D_WORK, d=D_D,
                                        f=D_F)

                        def negativa():
                            b.clear(o)

                        b.if_(A_SIG, negativa)
                        b.lt(lim, o, fcap, ptmp('crv_c1'), ptmp('crv_c2'),
                             ptmp('crv_c3'), scratch=ptmp('crv_c4'))

                        def capar():
                            b.clear(o)
                            b.copy(lim, o, SCRATCH)

                        b.if_(fcap, capar)

                a_pixel(CURX_D, CURY_D, pts[0][0], pts[0][1])
                if tipo == 0:      # c: x1 y1 x2 y2 x3 y3
                    a_pixel(D_OP[5], D_OP[4], pts[1][0], pts[1][1])
                    a_pixel(D_OP[3], D_OP[2], pts[2][0], pts[2][1])
                    a_pixel(D_OP[1], D_OP[0], pts[3][0], pts[3][1])
                elif tipo == 1:    # v: x2 y2 x3 y3 (primer control = P0)
                    pts[1] = pts[0]
                    a_pixel(D_OP[3], D_OP[2], pts[2][0], pts[2][1])
                    a_pixel(D_OP[1], D_OP[0], pts[3][0], pts[3][1])
                else:              # y: x1 y1 x3 y3 (segundo control = P3)
                    a_pixel(D_OP[3], D_OP[2], pts[1][0], pts[1][1])
                    a_pixel(D_OP[1], D_OP[0], pts[3][0], pts[3][1])
                    pts[2] = pts[3]

                def segmento(xc, yc):
                    p_set(NEW_IMG_X, xc)
                    p_set(NEW_IMG_Y, yc)
                    linea()
                    volcar_pendiente()

                A = _crv_adaptador(segmento)
                curvas_bf.aplanar(b, A, tuple(pts))
                # Punto actual = P3, aunque la curva no haya cabido en SEG_*.
                dcopia(CURX_D, D_OP[1])
                dcopia(CURY_D, D_OP[0])
                p_set(CUR_IMG_X, pts[3][0])
                p_set(CUR_IMG_Y, pts[3][1])
                b.set(PATH_HAS, 1)
                b.set(PATH_OPEN, 1)

            fcur_c = p_eq(CMD, 11)
            fcur_v = p_eq(CMD, 12)
            fcur_y = p_eq(CMD, 13)
            b.if_(fcur_c, lambda: cmd_curva(0))
            b.if_(fcur_v, lambda: cmd_curva(1))
            b.if_(fcur_y, lambda: cmd_curva(2))
            pin_orden()
            b.clear(HADNUM)

        def bloques_pintar():
            b.clear(PAINTMODE)

            def set_mode(v):
                return lambda: b.set(PAINTMODE, v)

            # PDF: f=nonzero (6->2), f*=even-odd (7->1), S (8->3),
            # B=relleno nonzero + trazo (9->4), n (10->5); s (14->3) y
            # b (15->4) cierran antes el subcamino.
            for v, mode in ((6, 2), (7, 1), (8, 3), (9, 4), (10, 5),
                            (14, 3), (15, 4)):
                f = p_eq(CMD, v)
                b.if_(f, set_mode(mode))
            fop = p_isnz_new(PATH_OPEN)

            def cierra_pendiente():
                p_set(PEND_X0, CUR_IMG_X)
                p_set(PEND_Y0, CUR_IMG_Y)
                p_set(PEND_X1, SUB_IMG_X)
                p_set(PEND_Y1, SUB_IMG_Y)
                b.set(PEND_IMP, 1)
                # con s y b el cierre es explícito y también se traza
                b.if_(p_any_cell(CMD, [14, 15]), lambda: b.clear(PEND_IMP))
                b.set(ADD_PEND, 1)

            p_if(fop, cierra_pendiente)

            def cierra_y_pinta():
                b.clear(pin('OP'))
                b.set(pin('OP'), 3)
                pin_corre('orden')
            b.if_(p_any_cell(CMD, [14, 15]), cierra_y_pinta)
            b.clear(HADNUM)

        p_if(ipath, bloques_camino)
        p_if(ipaint, bloques_pintar)

        def guarda_pendiente():
            cam_anadir_segmento()

        b.if_(ADD_PEND, guarda_pendiente)

        def ejecuta_pintado():
            """Rellena, traza y recorta, en ese orden, con el pintor único.

            Todo queda apuntado, con su mezcla y su máscara, y se pinta al
            empezar la vuelta siguiente.  Solo un mosaico que el pintor no
            sepa repetir pasa por una ranura.
            """
            invalidar_captura()
            ff = [p_eq(PAINTMODE, v) for v in (1, 2, 3, 4)]
            fpar = nueva('par')
            p_set(fpar, ff[0])
            ffn = nueva('ffn')
            p_or(ff[0], ff[1], ffn)
            ffill = nueva('ff')
            p_or(ffn, ff[3], ffill)
            fstr = nueva('fs')
            p_or(ff[2], ff[3], fstr)
            # en una capa oculta el camino solo sirve para recortar
            p_if(pars.c['OCG_OCULTO'], lambda: (b.clear(ffill), b.clear(fstr)))

            def ranura():
                suma = nueva('cx')
                b.clear(suma)
                b.copy(PATRON_ID, suma, SCRATCH)

                def compleja():
                    hay = nueva('sitio')
                    p_lt(NFORMAS, C16, hay)

                    def con_sitio():
                        # un `re` solo va como caja; lo demás, por sus lados
                        solo = p_eq(CAM_NRE, 1)
                        uno = nueva('uno')
                        b.clear(uno)
                        b.copy(solo, uno, SCRATCH)
                        b.if_(p_isnz_new(PATH_HAS), lambda: b.clear(uno))
                        varios = nueva('varios')
                        p_not(uno, varios)

                        def general():
                            # si no cabe en la ranura, color plano
                            ok = nueva('ok')
                            b.is_zero(CAM_BIG, ok, PT, SCRATCH)
                            fnp = nueva('np')
                            p_lt(NPATH, CI[MAXP], fnp)
                            va = nueva('va')
                            p_and(ok, fnp, va)

                            def pon():
                                em_fill_geometry(fpar, CR, CG, CB)
                                b.clear(ffill)
                            p_if(va, pon)

                        def solo_re():
                            append_shape(False)
                            b.clear(ffill)
                        p_if(varios, general)
                        p_if(uno, solo_re)
                    b.if_(hay, con_sitio)
                # un mosaico lo pinta el pintor directamente en el lienzo
                # o ejecuta su celda: ver `con_mosaico`
                p_if(es_mosaico(PATRON_ID), lambda: b.clear(suma))
                b.if_(suma, compleja)

            p_if(ffill, ranura)
            pin_pon('RELLENA', ffill)
            pin_pon('PAR', fpar)
            pin_pon('TRAZA', fstr)
            b.clear(pin('RECORTA'))

            def con_recorte():
                b.set(pin('RECORTA'), 1)
                b.copy(CLIP_PEND_EO, pin('RECORTA'), SCRATCH)
            p_if(CLIP_PEND, con_recorte)
            b.set(pin('PEND'), 1)       # lo hace pintar_pendiente()
            b.clear(PINTA_CAMINO)
            b.set(PINTA_CAMINO, 1)
            b.clear(CLIP_MODO)
            b.clear(CLIP_PEND)
            b.clear(CLIP_PEND_EO)
            b.clear(HADNUM)
            cam_limpiar_estado()
            b.clear(PAINTMODE)

        p_if(ipaint, ejecuta_pintado)
        b.clear(CMD)

    PINTA_CAMINO = tmp('pinta_camino')   # lo apuntado es de un operador

    def no_repite():
        for n in ('RPP', 'RPQ', 'RPE'):
            b.clear(pin(n))

    CAJA_VIVA = (('CLN', CP_NIVEL), ('CX0', CLIP_X0), ('CY0', CLIP_Y0),
                 ('CX1', CLIP_X1), ('CY1', CLIP_Y1))

    def datos_del_trazo():
        """Cómo es el trazo, para el pintor"""
        for n, c in (('REMATE', LCAP), ('UNION', GX_LJ), ('INGLETE', GX_ML)):
            pin_pon(n, c)
        geo_corre('ancho')
        pin_pon('ANCHO', geo('ANCHO'))
        geo_corre('forma')
        for n, c in (('GRAIZ', 'RAIZ'), ('GPXW', 'PXW'), ('GPTW', 'PTW'),
                     ('GFORA', 'FORA'), ('GFORB', 'FORB')):
            pin_pon(n, geo(c))

    def pintar_pendiente():
        """Pinta lo apuntado en RELLENA, PAR, TRAZA y RECORTA del pintor.

        Es el único sitio con `ejecuta`: lo comparten los caminos y los glifos
        con contorno.  Color, ancho, guiones y recorte son los del estado
        gráfico, que nadie toca entre que se apunta y se llega aquí.
        """
        b.clear(pin('PEND'))
        for n, c in (('MODO', BLEND_ID), ('MSK', SMASK_ID),
                     ('USO', CAPA_USO), ('NIVEL', CLIP_NIVEL_BASE)):
            pin_pon(n, c)
        b.add(pin('NIVEL'), 1)

        def con_sombra():
            """Relleno con sombreado: ahora solo su cobertura, en un nivel de
            recorte libre; el color lo pone la ranura que ocupa la caja, y el
            trazo y el recorte quedan para la vuelta siguiente."""
            sube, suma, no_cabe, cabe = [ptmp('ps_%d' % i) for i in range(4)]
            b.clear(suma)
            b.copy(CP_NIVEL, suma, SCRATCH)
            b.add(suma, 1)
            fx_lt(pin('NIVEL'), suma, sube)
            b.if_(sube, lambda: pin_pon('NIVEL', suma))
            b.clear(suma)
            b.copy(pin('NIVEL'), suma, SCRATCH)
            b.copy(CAPA_USO, suma, SCRATCH)
            fx_lt(CAPA_NPL, suma, no_cabe)
            b.is_zero(no_cabe, cabe, PT, SCRATCH)
            b.clear(no_cabe)

            def aparta():
                b.set(SOMBRA, 1)
                for n, c in (('TRAZA', SOMBRA_TRAZA), ('RECORTA', SOMBRA_REC)):
                    pin_saca(n, c)
                    b.clear(pin(n))
                b.clear(pin('RELLENA'))
                b.set(pin('RECORTA'), 1)
                b.copy(pin('PAR'), pin('RECORTA'), SCRATCH)
                b.clear(pin('CONSERVA'))
                b.set(pin('CONSERVA'), 1)
            b.if_(cabe, aparta)

        def vale(celda, v, nombre):
            f = ptmp(nombre)
            b.clear(f)
            b.eq_char(celda, v, f, PT, PT2)
            return f

        def prepara_patron():
            """Deja listo el sombreado del relleno, si otro lo ocupó, o busca
            el patrón del trazo.  SPT: 1 el relleno, 2 el trazo."""
            c = pars.c
            b.clear(geo('SPT'))

            def relleno():
                geo_corre('patron_listo', 'F')
                b.is_zero(geo('BYTE'), geo('SPT'), PT, SCRATCH)
            p_if(pin('RELLENA'), lambda: p_if(c['SH_PATRON'], relleno))
            solo = ptmp('ps_solo')
            b.is_zero(pin('RELLENA'), solo, PT, SCRATCH)

            def trazo():
                geo_corre('patron_falta')
                p_if(geo('BYTE'), lambda: (b.clear(geo('SPT')),
                                           b.set(geo('SPT'), 2)))
            b.if_(solo, lambda: p_if(pin('TRAZA'),
                                     lambda: p_if(geo('TPH'), trazo)))

            def busca():
                defectos()
                es_t = vale(geo('SPT'), 2, 'ps_es_t')
                es_f = vale(geo('SPT'), 1, 'ps_es_f')
                for f, p in ((es_t, 'T'), (es_f, 'F')):
                    p_if(f, lambda p=p: [geo_saca(p + n, c[d]) for n, d in (
                        ('PH', 'RT_NHASH'), ('PL', 'RT_NLEN'),
                        ('PR', 'RT_RES'))])
                    p_if(f, lambda p=p: [geo_pon('S' + n, geo(p + n))
                                         for n in ('PH', 'PR', 'PD')])
                geo_pon('SPQ', c['SH_PATRON'])
                sh_gen.preparar_sh_patron_runtime(_patron_bf.DEF_CTM,
                                                  Wpx, Hpx, PW, PH)
                geo_saca('SPQ', c['SH_PATRON'])

                def del_trazo():
                    b.clear(geo('TPI'))
                    b.set(geo('TPI'), 2)
                    otro = ptmp('ps_otro')
                    b.is_zero(c['SH_ACT'], otro, PT, SCRATCH)
                    p_if(c['SH_ACT'], lambda: (b.clear(geo('TPI')),
                                               b.set(geo('TPI'), 1)))

                    def mosaico():
                        b.clear(geo('SPH'))
                        for n, d in (('TPH', 'RT_NHASH'), ('TPL', 'RT_NLEN'),
                                     ('TPR', 'RT_RES')):
                            geo_saca(n, c[d])
                        _patron_bf.seleccionar_patron(b, pars, geo('TPI'))
                    b.if_(otro, mosaico)
                p_if(es_t, del_trazo)
            p_if(geo('SPT'), busca)
        con_patron = ptmp('ps_con_pat')
        b.clear(con_patron)
        for c in (PATRON_ID, pars.c['SH_PATRON']):
            b.copy(c, con_patron, SCRATCH)
        p_if(pin('RELLENA'), lambda: p_if(con_patron,
                                          lambda: base_del_patron('F')))
        b.is_zero(pin('RELLENA'), con_patron, PT, SCRATCH)
        p_if(con_patron, lambda: p_if(pin('TRAZA'), lambda: p_if(
            geo('TPH'), lambda: base_del_patron('T'))))
        prepara_patron()
        b.clear(SOMBRA)
        geo_pon('SPA', CA_FILL)
        p_if(pin('RELLENA'), lambda: p_if(pars.c['SH_PATRON'], con_sombra))
        # relleno y trazo con patrón: primero el relleno y a la vuelta el trazo
        b.clear(geo('SPT'))
        liso = ptmp('ps_liso')
        b.is_zero(SOMBRA, liso, PT, SCRATCH)

        def separa():
            b.set(geo('SPT'), 1)
            for n, c in (('TRAZA', SOMBRA_TRAZA), ('RECORTA', SOMBRA_REC)):
                pin_saca(n, c)
                b.clear(pin(n))
            b.clear(pin('CONSERVA'))
            b.set(pin('CONSERVA'), 1)
        b.if_(liso, lambda: p_if(pin('RELLENA'), lambda: p_if(
            pin('TRAZA'), lambda: p_if(geo('TPH'), separa))))
        for n, c in (('RR', CR), ('RG', CG), ('RB', CB), ('RA', CA_FILL)):
            pin_pon(n, c)

        def con_trazo():
            for n, c in (('TR', TR), ('TG', TG), ('TB', TB)):
                pin_pon(n, c)
            datos_del_trazo()
            pin_pon('TA', CA_STROKE)
        p_if(pin('TRAZA'), con_trazo)
        CAJA = CAJA_VIVA
        for n, c in CAJA:
            pin_pon(n, c)

        def ejecuta_celda(trazo=False):
            """El pintor no sabe repetir esta celda: se ejecuta como un
            formulario por baldosa, con la figura de recorte.  Si no se puede,
            se pinta lo que haya en la lista."""
            # dentro de otra celda ejecutada, si es grande (`rejilla`) y no hay
            # demasiadas; y si hay hueco para guardar el estado
            libre = ptmp('ps_libre')
            cabe = ptmp('ps_cabe')
            falta = ptmp('ps_falta')
            b.clear(falta)
            b.set(falta, 1)
            b.clear(libre)
            pin_pon('LHON', geo('MOACT'))
            geo_corre('mosaico_cabe')
            geo_saca('BYTE', libre)
            b.clear(cabe)
            hondura_cabe(cabe)

            def apunta():
                desc = ptmp('ps_desc')
                b.clear(desc)
                b.copy(pin('CELN'), desc, SCRATCH)
                for c, off in ((pin('CSX'), _patron_bf.D_STEP + 1),
                               (pin('CSY'), _patron_bf.D_STEP + 3)):
                    _patron_bf.desc_leer(b, desc, off, c, _patron_bf.W_BM)
                pin_corre('rejilla')

                def empieza():
                    p_if(geo('MOACT'), lambda: geo_corre('mosaico_apila'))
                    for c, off in ((geo('MOOBJ'), _patron_bf.D_OBJ),
                                   (geo('MOPT'), _patron_bf.D_PAINT)):
                        _patron_bf.desc_leer(b, desc, off, c, _patron_bf.W_BM)
                    for n, m in (('MOI', 'LI0'), ('MOI0', 'LI0'),
                                 ('MOI1', 'LI1'), ('MOJ', 'LJ0'),
                                 ('MOJ1', 'LJ1'), ('MOXS', 'CSX'),
                                 ('MOYS', 'CSY')):
                        geo_pon(n, pin(m))
                    for n, c in CAJA:
                        geo_pon('MO' + n, pin(n))
                        pin_pon(n, c)
                    b.clear(pin('LHEC'))
                    b.clear(geo('MOTR'))
                    if trazo:
                        b.set(geo('MOTR'), 1)
                    b.set(geo('MOACT'), 1)
                    b.clear(falta)
                p_if(pin('LCO'), empieza)
            b.if_(libre, lambda: b.if_(cabe, apunta))
            b.if_(falta, lambda: pin_corre('pinta_celda'))

        def con_mosaico():
            def pinta():
                _patron_bf.es_directo(b, PATRON_ID)
                _patron_bf.matriz_directo(b, D_SCALEX, D_SCALEY)
                de_imagen = ptmp('ps_de_im')
                de_camino = ptmp('ps_de_ca')
                b.clear(de_imagen)
                b.copy(pin('IMZ'), de_imagen, SCRATCH)
                b.is_zero(de_imagen, de_camino, PT, SCRATCH)
                b.if_(de_imagen, lambda: pin_corre('figura_imagen'))
                b.if_(de_camino, lambda: pin_corre('figura_celda'))
                b.clear(pin('RELLENA'))
                otra = ptmp('ps_otra')
                b.is_zero(pin('CELDIR'), otra, PT, SCRATCH)
                p_if(pin('CELDIR'), lambda: pin_corre('pinta_celda'))
                b.if_(otra, ejecuta_celda)
            p_if(es_mosaico(PATRON_ID), pinta)
        p_if(pin('RELLENA'), con_mosaico)

        def trazo_con_patron():
            def mascara():
                pin_corre('mascara_trazo')

            def sombreado():
                mascara()
                b.clear(pin('LHEC'))
                pin_saca('RECORTA', SOMBRA_REC)
                b.clear(SOMBRA_TRAZA)
                for n in ('TRAZA', 'RECORTA', 'CONSERVA'):
                    b.clear(pin(n))
                b.set(pin('CONSERVA'), 1)
                geo_pon('SPA', CA_STROKE)
                b.set(SOMBRA, 1)

            def mosaico():
                mascara()
                for n, c in (('RR', TR), ('RG', TG), ('RB', TB),
                             ('RA', CA_STROKE)):
                    pin_pon(n, c)
                _patron_bf.es_directo(b, geo('TPI'))
                _patron_bf.matriz_directo(b, D_SCALEX, D_SCALEY)
                otra = ptmp('ps_otra')
                b.is_zero(pin('CELDIR'), otra, PT, SCRATCH)
                p_if(pin('CELDIR'), lambda: pin_corre('pinta_celda'))
                b.if_(otra, lambda: ejecuta_celda(trazo=True))
                b.clear(pin('TRAZA'))
            p_if(es_mosaico(geo('TPI')), mosaico)
            f_sh = vale(geo('TPI'), 1, 'ps_es_t')
            p_if(f_sh, sombreado)
        p_if(pin('TRAZA'), lambda: p_if(geo('TPH'), trazo_con_patron))

        def sombra_en_imagen():
            pin_corre('figura_imagen')
            b.clear(pin('LHEC'))
            b.clear(pin('RECORTA'))
        p_if(pin('IMZ'), lambda: p_if(SOMBRA, sombra_en_imagen))
        b.clear(pin('IMZ'))
        # si es lo de siempre, camino_bf.py podrá repetirlo por su cuenta
        otro, igual_ = ptmp('ps_raro'), ptmp('ps_comun')
        b.clear(otro)
        for c in (PATRON_ID, pars.c['SH_PATRON'], geo('TPH'), SOMBRA,
                  pin('RECORTA'), pin('PAR'), geo('SPT'),
                  pars.c['OCG_OCULTO']):
            b.copy(c, otro, SCRATCH)
        b.is_zero(otro, igual_, PT, SCRATCH)
        b.if_(otro, no_repite)

        def repetible():
            b.at(PINTOR_LOG)
            b.emit(PIN.trozo(RAPIDO.apunta))
            p_if(pin('RELLENA'), lambda: (
                b.clear(pin('RPE')),
                b.eq_char(CS_FILL_ID, id_rgb, pin('RPE'), PT, PT2),
                # con /DefaultRGB, `rg` no es un color sin más
                defectos(),
                b.is_nonzero(pars.c['DEF_RGB'], otro, PT, SCRATCH),
                p_if(otro, lambda: b.clear(pin('RPE')))))
        p_if(PINTA_CAMINO, lambda: p_if(igual_, repetible))
        b.clear(PINTA_CAMINO)
        pin_corre('ejecuta')

        def recortado():
            for n, c in CAJA:
                pin_saca(n, c)
            if lienzo is not None and hasattr(lienzo, 'aplicar_clip_rect_celdas'):
                lienzo.aplicar_clip_rect_celdas(b, CLIP_X0, CLIP_Y0,
                                                CLIP_X1, CLIP_Y1)

        def sombra():
            pin_saca('CLN', slot(0, SK_CLIP_NIVEL))
            for n, c, off, sh in (('CX0', SX0, SK_CLIPX0, 'SH_CX0'),
                                  ('CY0', SY0, SK_CLIPY0, 'SH_CY0'),
                                  ('CX1', SW, SK_CLIPX1, 'SH_CX1'),
                                  ('CY1', SY1, SK_CLIPY1, 'SH_CY1')):
                for d in (slot(0, c), slot(0, off), pars.c[sh]):
                    pin_saca(n, d)
            hay = ptmp('ps_hay')
            fx_lt(slot(0, SX0), slot(0, SW), hay)
            for off in (WLEFT, WREM, WAY, SLWX, SLWY, SPREF, S_ES_IMG, SKIND):
                b.clear(slot(0, off))
            b.set(slot(0, SKIND), 5)
            for off, c in ((SK_ALFA, geo('SPA')), (SK_BLEND, BLEND_ID),
                           (SK_SMASK, SMASK_ID)):
                b.clear(slot(0, off))
                b.copy(c, slot(0, off), SCRATCH)
            # el /ExtGState del patrón manda mientras se pinta
            for off, sh in ((SK_ALFA, 'SH_GCA'), (SK_BLEND, 'SH_GBM')):
                p_if(pars.c[sh + 'S'], lambda off=off, sh=sh: (
                    b.clear(slot(0, off)),
                    b.copy(pars.c[sh], slot(0, off), SCRATCH)))
            b.if_(hay, lambda: (b.sub_cell(slot(0, SW), slot(0, SX0), PT),
                                b.clear(NFORMAS), b.set(NFORMAS, 1)))
            pin_pon('TRAZA', SOMBRA_TRAZA)
            pin_pon('RECORTA', SOMBRA_REC)
            b.clear(pin('CONSERVA'))
            b.set(pin('PEND'), 1)
        normal = ptmp('ps_normal')
        b.is_zero(SOMBRA, normal, PT, SCRATCH)
        b.if_(normal, lambda: p_if(pin('RECORTA'), recortado))
        b.if_(SOMBRA, sombra)

        def falta_el_trazo():
            b.clear(pin('RELLENA'))
            pin_pon('TRAZA', SOMBRA_TRAZA)
            pin_pon('RECORTA', SOMBRA_REC)
            b.clear(pin('CONSERVA'))
            b.set(pin('PEND'), 1)
        p_if(geo('SPT'), falta_el_trazo)
        base_propia()
        quieto = ptmp('ps_quieto')
        b.is_zero(pin('PEND'), quieto, PT, SCRATCH)
        b.if_(quieto, lambda: p_if(vale(geo('MOACT'), 1, 'ps_es_t'),
                                   empieza_mosaico))

    def es_mosaico(celda):
        """Bandera: el patrón es un PatternType 1 con su ficha (id >= 17)"""
        f = ptmp('ps_es_mos')
        b.clear(f)
        fx_lt(C16, celda, f)
        return f

    # Si lo que rellena el mosaico es una letra, la cadena de fuera se aparta: la
    # baldosa puede llevar su propio texto.  Un nivel; MTF, su profundidad.
    MTA, MTF = ptmp('mt_a'), ptmp('mt_f')
    MT_MATRICES = ['M%s%d%s' % (m, i, c) for m in 'TL' for i in range(6)
                   for c in 'SM']
    MT_DE = [TX_IN_TEXT, TX_IN_ARRAY, TX_SLEN, TX_STR_MODE, TX_STR_BYTE,
             TX_STR_DEPTH, TX_STR_ESC, TX_OCT_CNT, TX_OCT_VAL, TX_HEX_HI,
             TX_HEX_VAL, TX_SHOW_IDX, TX_SHOW_PEND, TX_SHOW_DEPTH, T3_SBUF]
    MT_ES = [ptmp('mt_%d' % i) for i in range(len(MT_MATRICES) + len(MT_DE))]
    b.clear(MTA)

    def mt_aparta():
        libre = ptmp('mt_libre')
        b.is_zero(MTA, libre, PT, SCRATCH)

        def guarda():
            b.set(MTA, 1)
            _copy_r(MTF, F_DEPTH)
            for n, d in zip(MT_MATRICES, MT_ES):
                geo_saca(n, d)
            for o, d in zip(MT_DE, MT_ES[len(MT_MATRICES):]):
                _copy_r(d, o)
            b.copy(TX_SLEN, T3_SBUF, SCRATCH)
            for c in (TX_IN_TEXT, TX_IN_ARRAY, TX_SLEN, TX_STR_MODE,
                      TX_SHOW_IDX, TX_SHOW_PEND):
                b.clear(c)
        b.if_(libre, lambda: p_if(TX_IN_TEXT, guarda))
        for c in (TX_TR, TX_TC_S, TX_TC_M, TX_TW_S, TX_TW_M, TX_TS_S, TX_TS_M,
                  TX_TL_S, TX_TL_M, TX_TH_S, TX_TH_M):
            b.clear(c)
        b.set(TX_TH_M, _geometria.UNO)

    def mt_vuelve():
        mismo = ptmp('mt_mismo')
        f = ptmp('mt_dif')
        _copy_r(f, F_DEPTH)
        b.sub_cell(f, MTF, PT)
        b.is_zero(f, mismo, PT, SCRATCH)

        def repone():
            b.clear(MTA)
            for n, o in zip(MT_MATRICES, MT_ES):
                geo_pon(n, o)
            for d, o in zip(MT_DE, MT_ES[len(MT_MATRICES):]):
                _copy_r(d, o)
        b.if_(mismo, lambda: p_if(MTA, repone))

    def empieza_mosaico():
        """Estado con el que se ejecutan las baldosas: el inicial, recortado por
        la figura y en el espacio inicial del contenido donde está el patrón.
        La opacidad y la mezcla del relleno las hereda cada trazo."""
        push_state()
        mt_aparta()
        for n, c in (('CLN', CP_NIVEL), ('CX0', CLIP_X0), ('CY0', CLIP_Y0),
                     ('CX1', CLIP_X1), ('CY1', CLIP_Y1)):
            geo_saca('MO' + n, c)
        geo_pon('MODEP', F_DEPTH)

        def con_bloque():
            # solo unas pocas, en una capa que luego se copia
            pin_pon('USO', CAPA_USO)
            pin_pon('NIVEL', CLIP_NIVEL_BASE)
            pin_corre('bloque_abre')
            for n, c in (('CLN', CP_NIVEL), ('CX0', CLIP_X0), ('CY0', CLIP_Y0),
                         ('CX1', CLIP_X1), ('CY1', CLIP_Y1)):
                pin_saca(n, c)
            b.add(CAPA_USO, 1)
            b.clear(CAPA_BASE)
            b.copy(CAPA_USO, CAPA_BASE, SCRATCH)
        pedido = ptmp('ps_bloque')
        b.eq_char(pin('ZBM'), 1, pedido, PT, PT2)
        b.if_(pedido, con_bloque)

        def del_trazo():
            for d, o in ((CR, TR), (CG, TG), (CB, TB), (CA_FILL, CA_STROKE)):
                b.clear(d)
                b.copy(o, d, SCRATCH)
        p_if(geo('MOTR'), del_trazo)
        # la celda sin color propio usa el que traía `scn`
        con_color = ptmp('ps_con_color')
        b.eq_char(geo('MOPT'), 1, con_color, PT, PT2)
        b.if_(con_color, lambda: [b.clear(c) for c in (CR, CG, CB)])
        for d, s in zip((TR, TG, TB), (CR, CG, CB)):
            b.clear(d)
            b.copy(s, d, SCRATCH)
        for ident, tipo in ((CS_FILL_ID, CS_FILL_TIPO),
                            (CS_STROKE_ID, CS_STROKE_TIPO)):
            b.clear(ident)
            b.add(ident, id_gray)
            b.clear(tipo)
        for c in (PATRON_ID, pars.c['SH_PATRON'], geo('TPH'), LCAP, GX_LJ,
                  GX_ML, CA_STROKE):
            b.clear(c)
        b.copy(CA_FILL, CA_STROKE, SCRATCH)
        b.set(GX_ML, 1000)
        pin_corre('guion_vacia')
        b.clear(LW)
        b.set(LW, 1)
        digitos.poner(b, D_WIDTH, 1, d=D_D, f=D_F)
        del_relleno = ptmp('ps_del_rel')
        b.is_zero(geo('MOTR'), del_relleno, PT, SCRATCH)
        b.if_(del_relleno, lambda: base_del_patron('F'))
        p_if(geo('MOTR'), lambda: base_del_patron('T'))
        geo_operandos_de(_patron_bf.DEF_CTM)
        base_propia()

        def bajado():
            # la del patrón que lo contenía: ver `bajada`
            for i in range(6):
                for s in 'SM':
                    geo_pon('OP%d%s' % (5 - i, s), pin('BJB%d%s' % (i, s)))
        p_if(pin('BJN'), bajado)
        geo_corre('pone_ctm')
        geo_corre('grosor_uno')
        geo_a_tiras()
        txn_paleta()
        b.clear(geo('MOACT'))
        b.set(geo('MOACT'), 2)
        b.clear(DO_PEND)
        b.set(DO_PEND, 3)

    def sigue_mosaico():
        """Tras una baldosa, la siguiente o el fin."""
        geo_corre('baldosa_sigue')
        fin = ptmp('sm_fin')
        b.is_zero(geo('BYTE'), fin, PT, SCRATCH)
        b.clear(DO_PEND)
        p_if(geo('BYTE'), lambda: b.set(DO_PEND, 3))

        def acaba():
            f, abierto, otra_vez, vale = (ptmp('sm_' + x) for x in (
                'bloque', 'abierto', 'otra_vez', 'vale'))
            b.is_zero(geo('MOHON'), f, PT, SCRATCH)
            b.eq_char(pin('ZBM'), 2, abierto, PT, PT2)
            b.clear(otra_vez)

            def del_bloque():
                b.eq_char(pin('ZBR'), 1, otra_vez, PT, PT2)
                b.is_zero(otra_vez, vale, PT, SCRATCH)
                b.if_(vale, lambda: pin_corre('bloque_copia'))
                p_if(otra_vez, lambda: pin_corre('bloque_deshace'))
            b.if_(f, lambda: p_if(abierto, del_bloque))
            b.clear(abierto)
            b.is_zero(otra_vez, f, PT, SCRATCH)
            b.if_(f, lambda: geo_corre('mosaico_saca'))
            pop_state()
            mt_vuelve()
            txn_paleta()

            def todas():
                for n, m in (('MOI', 0), ('MOI0', 0), ('MOI1', 1), ('MOJ', 2),
                             ('MOJ1', 3)):
                    geo_pon(n, pin('ZBQ%d' % m))
                empieza_mosaico()
            b.if_(otra_vez, todas)
        b.if_(fin, acaba)

    def si_vuelve_de_baldosa(cuerpo):
        """Si hay mosaico en marcha y F_DEPTH es el de quien lo pidió"""
        def mira():
            geo_pon('BYTE', F_DEPTH)
            geo_corre('mismo_nivel')
            p_if(geo('BYTE'), cuerpo)
        en_marcha = ptmp('sm_marcha')
        b.eq_char(geo('MOACT'), 2, en_marcha, PT, PT2)
        b.if_(en_marcha, mira)

    TX_IFP = [tmp('tx_ifp_%d' % i) for i in range(24)]
    TX_IFN = [tmp('tx_ifn_%d' % i) for i in range(24)]
    TX_IFT = [tmp('tx_ift_%d' % i) for i in range(24)]
    _tx_depth = [0]

    def tx_if(cond, body):
        d = _tx_depth[0]
        assert d < len(TX_IFP)
        c = TX_IFP[d]
        _tx_depth[0] = d + 1
        try:
            b.clear(c)
            b.copy(cond, c, SCRATCH)
            b.if_(c, body)
        finally:
            _tx_depth[0] = d
        b.clear(cond)

    def tx_if_else(cond, yes, no):
        d = _tx_depth[0]
        assert d < len(TX_IFP)
        c = TX_IFP[d]
        cn = TX_IFN[d]
        t = TX_IFT[d]
        _tx_depth[0] = d + 1
        try:
            b.clear(c)
            b.copy(cond, c, SCRATCH)
            b.clear(cn)
            b.clear(t)
            b.not_(cond, cn, t)
            b.if_(c, yes)
            b.if_(cn, no)
        finally:
            _tx_depth[0] = d
        b.clear(cond)

    NS = [N0, N1, N2, N3, N4, N5]
    FNS = [FN0, FN1, FN2, FN3, FN4, FN5]
    SNS = [SN0, SN1, SN2, SN3, SN4, SN5]

    def tx_copy_sm(ds, dm, ss, sm):
        b.clear(ds)
        b.copy(ss, ds, SCRATCH)
        b.clear(dm)
        b.copy(sm, dm, SCRATCH)

    def tx_const_sm(s, m, val):
        b.clear(s)
        b.clear(m)
        if val < 0:
            b.set(s, 1)
            b.set(m, -val)
        elif val > 0:
            b.set(m, val)

    def tx_conv(i, os, om):
        convert_parsed_fixed(NS[i], FNS[i], SNS[i], os, om)

    def tx_mul_sm(s1, m1, s2, m2, os, om):
        sm_mul(s1, m1, s2, m2, os, om)

    def tx_add_sm(s1, m1, s2, m2, os, om):
        sm_add(s1, m1, s2, m2, os, om)

    def tx_sub_sm(s1, m1, s2, m2, os, om):
        sm_sub(s1, m1, s2, m2, os, om)

    def tx_round(mag, out):
        t = tmp('tx_rd_t')
        b.clear(t)
        b.copy(mag, t, SCRATCH)
        b.add(t, 128)
        fx_div_floor(t, C256, out)
        b.clear(t)

    def tx_shr1(src, outbit):
        A = tmp('tx_sh_a')
        B = tmp('tx_sh_b')
        half = tmp('tx_sh_h')
        t = tmp('tx_sh_t')
        t2 = tmp('tx_sh_t2')
        f = tmp('tx_sh_f')
        b.clear(A)
        b.set(B, 1)
        b.clear(half)
        b.clear(t)
        b.clear(t2)
        b.clear(f)

        def paso():
            b.sub(src, 1)
            b.clear(t)
            b.move(A, t)
            b.move(B, A)
            b.move(t, B)
            b.clear(t2)
            b.clear(f)
            b.copy(B, t2, f)
            tx_if(t2, lambda: b.add(half, 1))

        b.while_(src, paso)
        b.clear(src)
        b.copy(half, src, SCRATCH)
        b.clear(outbit)
        b.copy(A, outbit, SCRATCH)
        b.clear(A)
        b.clear(B)
        b.clear(half)
        b.clear(t)
        b.clear(t2)
        b.clear(f)

    def tx_rango(cell, lo, hi, out):
        t1 = tmp('tx_rg_t1')
        u1 = tmp('tx_rg_u1')
        m1 = tmp('tx_rg_m1')
        s1 = tmp('tx_rg_s1')
        f1 = tmp('tx_rg_f1')
        f2 = tmp('tx_rg_f2')
        t2 = tmp('tx_rg_t2')
        t3 = tmp('tx_rg_t3')
        b.lt(cell, lo, f1, t1, u1, m1, scratch=s1)
        b.not_(f1, f2, t2)
        b.lt(cell, hi, f1, t1, u1, m1, scratch=s1)
        b.and_(f2, f1, out, t3)

    def tx_calcular_vectores():
        fstzs = tmp('tx_cv_fs')
        fstzm = tmp('tx_cv_fm')
        vxs = tmp('tx_cv_vxs')
        vxm = tmp('tx_cv_vxm')
        vys = tmp('tx_cv_vys')
        vym = tmp('tx_cv_vym')
        q = tmp('tx_cv_q')
        tx_mul_sm(TX_FS_S, TX_FS_M, TX_TZ_S, TX_TZ_M, fstzs, fstzm)
        tx_mul_sm(TX_PA_S, TX_PA_M, fstzs, fstzm, vxs, vxm)
        fx_div_floor(vxm, DIEZ, q)
        tx_copy_sm(TX_VX_S, TX_VX_M, vxs, q)
        tx_mul_sm(TX_PD_S, TX_PD_M, TX_FS_S, TX_FS_M, vys, vym)
        fx_div_floor(vym, DIEZ, q)
        tx_copy_sm(TX_VY_S, TX_VY_M, vys, q)
        for c in (fstzs, fstzm, vxs, vxm, vys, vym, q):
            b.clear(c)

    def tx_mul_small_sm(s, m, const_cell, os, om):
        tm = tmp('tx_ms_tm')
        mul_loop(m, const_cell, tm)
        b.clear(os)
        b.copy(s, os, SCRATCH)
        b.clear(om)
        b.copy(tm, om, SCRATCH)
        b.clear(tm)

    def tx_colocar_glifo():
        t0 = tmp('tx_cg_t0')
        t1 = tmp('tx_cg_t1')
        fl = tmp('tx_cg_fl')
        fb = tmp('tx_cg_fb')
        fc = tmp('tx_cg_fc')
        fz = tmp('tx_cg_fz')
        xvis = tmp('tx_cg_xvis')
        yvis = tmp('tx_cg_yvis')
        vis = tmp('tx_cg_vis')
        xs = tmp('tx_cg_xs')
        xw = tmp('tx_cg_xw')
        cw = tmp('tx_cg_cw')
        cy = tmp('tx_cg_cy')
        fullw = tmp('tx_cg_fullw')
        fullh = tmp('tx_cg_fullh')
        ys = tmp('tx_cg_ys')
        ye = tmp('tx_cg_ye')
        toprem = tmp('tx_cg_toprem')
        rowskip = tmp('tx_cg_rowskip')
        skipcols = tmp('tx_cg_skipcols')
        firstrem = tmp('tx_cg_firstrem')
        left = tmp('tx_cg_left')
        end = tmp('tx_cg_end')
        n = tmp('tx_cg_n')
        q = tmp('tx_cg_q')
        prod = tmp('tx_cg_prod')
        rem = tmp('tx_cg_rem')
        base = tmp('tx_cg_base')
        top = tmp('tx_cg_top')
        topabs = tmp('tx_cg_topabs')
        rows = [tmp('tx_cg_r%d' % i) for i in range(8)]
        dummy = tmp('tx_cg_dummy')
        cnt = tmp('tx_cg_cnt')
        fa = tmp('tx_cg_fa')
        for c in (t0, t1, fl, fb, fc, fz, xvis, yvis, vis, xs, xw, cw, cy,
                  fullw, fullh, ys, ye, toprem, rowskip, skipcols, firstrem,
                  left, end, n, q, prod, rem, base, top, topabs, cnt):
            b.clear(c)
        b.clear(dummy)
        tx_round(TX_VX_M, cw)
        b.clear(fz)
        b.is_zero(cw, fz, t0, SCRATCH)
        tx_if(fz, lambda: b.set(cw, 1))
        tx_round(TX_VY_M, cy)
        b.clear(fz)
        b.is_zero(cy, fz, t0, SCRATCH)
        tx_if(fz, lambda: b.set(cy, 1))
        b.clear(fullw)
        mul_loop(cw, TX_CT8, fullw)
        b.clear(fullh)
        mul_loop(cy, TX_CT8, fullh)

        def x_pos():
            tx_round(TX_PE_M, left)
            fx_lt(left, Wpx, fl)

            def ok():
                b.clear(xs)
                b.copy(left, xs, SCRATCH)
                b.clear(end)
                b.copy(left, end, SCRATCH)
                b.copy(fullw, end, SCRATCH)
                fx_lt(Wpx, end, fc)
                tx_if(fc, lambda: (b.clear(end), b.copy(Wpx, end, SCRATCH)))
                b.clear(xw)
                b.copy(end, xw, SCRATCH)
                b.sub_cell(xw, xs, t0)
                b.clear(skipcols)
                b.clear(firstrem)
                b.copy(cw, firstrem, SCRATCH)
                b.set(xvis, 1)

            b.clear(fb)
            b.copy(fl, fb, SCRATCH)
            tx_if(fb, ok)

        def x_neg():
            tx_round(TX_PE_M, left)
            fx_lt(left, fullw, fl)

            def ok():
                b.clear(n)
                b.copy(left, n, SCRATCH)
                fx_div_floor(n, cw, q)
                b.clear(skipcols)
                b.copy(q, skipcols, SCRATCH)
                b.clear(prod)
                mul_loop(cw, q, prod)
                b.clear(rem)
                b.copy(left, rem, SCRATCH)
                b.sub_cell(rem, prod, t0)
                b.clear(firstrem)
                b.copy(cw, firstrem, SCRATCH)
                b.sub_cell(firstrem, rem, t0)
                b.clear(end)
                b.copy(fullw, end, SCRATCH)
                b.sub_cell(end, left, t0)
                fx_lt(Wpx, end, fc)
                tx_if(fc, lambda: (b.clear(end), b.copy(Wpx, end, SCRATCH)))
                b.clear(xs)
                b.clear(xw)
                b.copy(end, xw, SCRATCH)
                b.set(xvis, 1)

            b.clear(fb)
            b.copy(fl, fb, SCRATCH)
            tx_if(fb, ok)

        b.is_zero(TX_PE_S, fa, t0, SCRATCH)
        tx_if_else(fa, x_pos, x_neg)

        def y_pos():
            tx_round(TX_PF_M, base)
            fx_lt(base, fullh, fl)

            def top_neg():
                b.clear(topabs)
                b.copy(fullh, topabs, SCRATCH)
                b.sub_cell(topabs, base, t0)
                fx_lt(topabs, fullh, fc)

                def ok():
                    b.clear(n)
                    b.copy(topabs, n, SCRATCH)
                    fx_div_floor(n, cy, q)
                    b.clear(rowskip)
                    b.copy(q, rowskip, SCRATCH)
                    b.clear(prod)
                    mul_loop(cy, q, prod)
                    b.clear(rem)
                    b.copy(topabs, rem, SCRATCH)
                    b.sub_cell(rem, prod, t0)
                    b.clear(toprem)
                    b.copy(cy, toprem, SCRATCH)
                    b.sub_cell(toprem, rem, t0)
                    b.clear(ys)
                    b.clear(ye)
                    b.copy(base, ye, SCRATCH)
                    fx_lt(Hpx, ye, fa)
                    tx_if(fa, lambda: (b.clear(ye), b.copy(Hpx, ye, SCRATCH)))
                    b.set(yvis, 1)

                b.clear(fb)
                b.copy(fc, fb, SCRATCH)
                tx_if(fb, ok)

            def top_pos():
                b.clear(top)
                b.copy(base, top, SCRATCH)
                b.sub_cell(top, fullh, t0)
                fx_lt(top, Hpx, fc)

                def ok():
                    b.clear(ys)
                    b.copy(top, ys, SCRATCH)
                    b.clear(ye)
                    b.copy(base, ye, SCRATCH)
                    fx_lt(Hpx, ye, fa)
                    tx_if(fa, lambda: (b.clear(ye), b.copy(Hpx, ye, SCRATCH)))
                    b.clear(toprem)
                    b.copy(cy, toprem, SCRATCH)
                    b.clear(rowskip)
                    b.set(yvis, 1)

                b.clear(fb)
                b.copy(fc, fb, SCRATCH)
                tx_if(fb, ok)

            tx_if_else(fl, top_neg, top_pos)

        b.is_zero(TX_PF_S, fa, t0, SCRATCH)
        tx_if(fa, y_pos)
        b.clear(fa)
        b.clear(fb)
        b.clear(fl)
        b.clear(fc)
        b.clear(fz)
        b.and_(xvis, yvis, vis, t0)

        def dibuja():
            for i in range(8):
                b.clear(rows[i])

            for a in range(33, 127):
                b.eq_char(TX_STR_BYTE, a, fa, t0, t1)

                def rama(a=a):
                    filas = GLIFOS[a]
                    for i in range(8):
                        if filas[i]:
                            b.add(rows[i], filas[i])

                tx_if(fa, rama)
            b.clear(cnt)
            b.copy(skipcols, cnt, SCRATCH)

            def shift_loop():
                for i in range(8):
                    tx_shr1(rows[i], dummy)
                b.sub(cnt, 1)

            b.while_(cnt, shift_loop)
            for g in range(NG):
                b.eq_char(TX_NGLIFOS, g, fa, t0, t1)

                def guardar(g=g):
                    def copia(off, src):
                        d = gslot(g, off)
                        b.clear(d)
                        b.copy(src, d, SCRATCH)

                    def pone(off, val):
                        d = gslot(g, off)
                        b.clear(d)
                        if val:
                            b.set(d, val)

                    copia(GX0, xs)
                    copia(GXW, xw)
                    copia(GCW, cw)
                    copia(GY0, ys)
                    copia(GY1, ye)
                    copia(GCH, cy)
                    copia(GTOPR, toprem)
                    copia(GROWSKIP, rowskip)
                    pone(GYREM, 0)
                    copia(GRI, rowskip)
                    pone(GROWBYTE, 0)
                    pone(GHBYTE, 0)
                    pone(GCURBIT, 0)
                    pone(GCREM, 0)
                    copia(GFIRSTREM, firstrem)
                    pone(GWLEFT, 0)
                    pone(GWREM, 0)
                    pone(GWAY, 0)
                    copia(GSR, CR)
                    copia(GSG, CG)
                    copia(GSB, CB)
                    for i in range(8):
                        copia(GR0 + i, rows[i])

                tx_if(fa, guardar)
            b.add(TX_NGLIFOS, 1)
            b.set(TX_G_HAY, 1)

        tx_if(vis, dibuja)
        for c in (t0, t1, fl, fb, fc, fz, xvis, yvis, vis, xs, xw, cw, cy,
                  fullw, fullh, ys, ye, toprem, rowskip, skipcols, firstrem,
                  left, end, n, q, prod, rem, base, top, topabs, dummy, cnt,
                  fa):
            b.clear(c)
        for i in range(8):
            b.clear(rows[i])

    def tx_avanzar():
        bs = tmp('tx_av_bs')
        bm = tmp('tx_av_bm')
        us = tmp('tx_av_us')
        um = tmp('tx_av_um')
        es = tmp('tx_av_es')
        em = tmp('tx_av_em')
        tws = tmp('tx_av_tws')
        twm = tmp('tx_av_twm')
        ns = tmp('tx_av_ns')
        nm = tmp('tx_av_nm')
        sts = tmp('tx_av_sts')
        stm = tmp('tx_av_stm')
        pes = tmp('tx_av_pes')
        pem = tmp('tx_av_pem')
        fsp = tmp('tx_av_fsp')
        fa = tmp('tx_av_fa')
        tx_mul_small_sm(TX_VX_S, TX_VX_M, TX_CT8, bs, bm)
        tx_mul_sm(TX_PA_S, TX_PA_M, TX_TZ_S, TX_TZ_M, us, um)
        tx_mul_sm(TX_TC_S, TX_TC_M, us, um, es, em)
        b.eq_char(TX_STR_BYTE, 32, fsp, fa, SCRATCH)

        def con_espacio():
            tx_mul_sm(TX_TW_S, TX_TW_M, us, um, tws, twm)
            tx_add_sm(es, em, tws, twm, ns, nm)
            tx_copy_sm(es, em, ns, nm)

        tx_if(fsp, con_espacio)
        tx_add_sm(bs, bm, es, em, sts, stm)
        tx_add_sm(TX_PE_S, TX_PE_M, sts, stm, pes, pem)
        tx_copy_sm(TX_PE_S, TX_PE_M, pes, pem)
        for c in (bs, bm, us, um, es, em, tws, twm, ns, nm, sts, stm,
                  pes, pem, fsp, fa):
            b.clear(c)

    def tx_emitir_byte():
        invalidar_captura()
        f1 = tmp('tx_eb_f1')
        f2 = tmp('tx_eb_f2')
        f3 = tmp('tx_eb_f3')
        f4 = tmp('tx_eb_f4')
        t0 = tmp('tx_eb_t0')
        b.is_nonzero(TX_IN_TEXT, f1, t0, SCRATCH)

        def cuerpo():
            fx_lt(TX_STR_BYTE, TX_CT32, f2)
            b.not_(f2, f3, t0)
            fx_lt(TX_STR_BYTE, TX_CT127, f4)
            b.and_(f3, f4, f2, t0)

            def rango():
                tx_calcular_vectores()
                fx_lt(TX_STR_BYTE, TX_CT33, f3)
                b.not_(f3, f4, t0)

                def visible():
                    fx_lt(TX_NGLIFOS, TX_CT24, f3)

                    def coloca():
                        ocg_solo_visible(tx_colocar_glifo)

                    tx_if(f3, coloca)

                tx_if(f4, visible)
                tx_avanzar()

            tx_if(f2, rango)

        tx_if(f1, cuerpo)
        for c in (f1, f2, f3, f4, t0):
            b.clear(c)

    def tx_aplicar_kerning():
        tx_calcular_vectores()
        ku = tmp('tx_ke_ku')
        prod = tmp('tx_ke_prod')
        sts = tmp('tx_ke_sts')
        stm = tmp('tx_ke_stm')
        ngs = tmp('tx_ke_ngs')
        pes = tmp('tx_ke_pes')
        pem = tmp('tx_ke_pem')
        ta = tmp('tx_ke_ta')
        tb = tmp('tx_ke_tb')
        fx_div_floor(TX_VX_M, C100, ku)
        b.clear(prod)
        mul_loop(ku, N0, prod)
        b.clear(sts)
        b.clear(stm)
        b.copy(prod, stm, SCRATCH)
        b.not_(SN0, ngs, ta)
        b.copy(ngs, sts, SCRATCH)
        tx_add_sm(TX_PE_S, TX_PE_M, sts, stm, pes, pem)
        tx_copy_sm(TX_PE_S, TX_PE_M, pes, pem)
        for c in (ku, prod, sts, stm, ngs, pes, pem, ta, tb):
            b.clear(c)

    def tx_op_bt():
        s = tmp('tx_bt_s')
        m = tmp('tx_bt_m')
        ns = tmp('tx_bt_ns')
        nm = tmp('tx_bt_nm')
        ts = tmp('tx_bt_ts')
        tm = tmp('tx_bt_tm')
        d_sincronizar_ctm_legado()
        b.clear(TX_ZERO_S)
        b.clear(TX_ZERO_M)
        sm_scale_unsigned(CTM_A_S, CTM_A_M, SCALEX, TX_SMA_S, TX_SMA_M)
        sm_scale_unsigned(CTM_D_S, CTM_D_M, SCALEY, s, m)
        sm_neg(s, m, TX_SMD_S, TX_SMD_M)
        sm_scale_unsigned(CTM_E_S, CTM_E_M, SCALEX, TX_SME_S, TX_SME_M)
        sm_scale_unsigned(CTM_F_S, CTM_F_M, SCALEY, s, m)
        sm_neg(s, m, ns, nm)
        sm_add(TX_ZERO_S, TX_ZERO_M, ns, nm, ts, tm)
        sm_add(TX_ZERO_S, YFLIP_M, ts, tm, TX_SMF_S, TX_SMF_M)
        tx_copy_sm(TX_PA_S, TX_PA_M, TX_SMA_S, TX_SMA_M)
        tx_copy_sm(TX_PD_S, TX_PD_M, TX_SMD_S, TX_SMD_M)
        tx_copy_sm(TX_PE_S, TX_PE_M, TX_SME_S, TX_SME_M)
        tx_copy_sm(TX_PF_S, TX_PF_M, TX_SMF_S, TX_SMF_M)
        tx_copy_sm(TX_LE_S, TX_LE_M, TX_PE_S, TX_PE_M)
        tx_copy_sm(TX_LF_S, TX_LF_M, TX_PF_S, TX_PF_M)
        b.set(TX_IN_TEXT, 1)
        for c in (s, m, ns, nm, ts, tm):
            b.clear(c)

    def tx_op_et():
        b.clear(TX_IN_TEXT)

    def tx_op_tf():
        tx_conv(0, TX_FS_S, TX_FS_M)

    def tx_op_tz():
        vs = tmp('tx_tz_vs')
        vm = tmp('tx_tz_vm')
        q = tmp('tx_tz_q')
        tx_conv(0, vs, vm)
        fx_div_floor(vm, C100, q)
        b.clear(TX_TZ_S)
        b.clear(TX_TZ_M)
        b.copy(vs, TX_TZ_S, SCRATCH)
        b.copy(q, TX_TZ_M, SCRATCH)
        for c in (vs, vm, q):
            b.clear(c)

    def tx_op_tc():
        tx_conv(0, TX_TC_S, TX_TC_M)

    def tx_op_tw():
        tx_conv(0, TX_TW_S, TX_TW_M)

    def tx_op_tl():
        tx_conv(0, TX_TL_S, TX_TL_M)

    def tx_op_td(con_leading=False):
        txs = tmp('tx_td_txs')
        txm = tmp('tx_td_txm')
        tys = tmp('tx_td_tys')
        tym = tmp('tx_td_tym')
        ds = tmp('tx_td_ds')
        dm = tmp('tx_td_dm')
        ns = tmp('tx_td_ns')
        nm = tmp('tx_td_nm')
        fa = tmp('tx_td_fa')
        t0 = tmp('tx_td_t0')
        tx_conv(1, txs, txm)
        tx_conv(0, tys, tym)
        if con_leading:
            b.clear(TX_TL_S)
            b.clear(TX_TL_M)
            b.copy(tym, TX_TL_M, SCRATCH)
            b.not_(tys, fa, t0)
            b.is_nonzero(tym, tmp('tx_td_nz'), t0, SCRATCH)
            nz = tmp('tx_td_nz')
            tx_if(nz, lambda: (b.clear(TX_TL_S), b.copy(fa, TX_TL_S, SCRATCH)))
            b.clear(fa)
            b.clear(nz)
        tx_mul_sm(txs, txm, TX_PA_S, TX_PA_M, ds, dm)
        tx_add_sm(TX_LE_S, TX_LE_M, ds, dm, ns, nm)
        tx_copy_sm(TX_LE_S, TX_LE_M, ns, nm)
        tx_mul_sm(tys, tym, TX_PD_S, TX_PD_M, ds, dm)
        tx_add_sm(TX_LF_S, TX_LF_M, ds, dm, ns, nm)
        tx_copy_sm(TX_LF_S, TX_LF_M, ns, nm)
        tx_copy_sm(TX_PE_S, TX_PE_M, TX_LE_S, TX_LE_M)
        tx_copy_sm(TX_PF_S, TX_PF_M, TX_LF_S, TX_LF_M)
        for c in (txs, txm, tys, tym, ds, dm, ns, nm, fa, t0):
            b.clear(c)

    def tx_op_tstar():
        tys = tmp('tx_ts_tys')
        tym = tmp('tx_ts_tym')
        ds = tmp('tx_ts_ds')
        dm = tmp('tx_ts_dm')
        ns = tmp('tx_ts_ns')
        nm = tmp('tx_ts_nm')
        tx_copy_sm(tys, tym, TX_TL_S, TX_TL_M)
        tx_mul_sm(tys, tym, TX_PD_S, TX_PD_M, ds, dm)
        tx_sub_sm(TX_LF_S, TX_LF_M, ds, dm, ns, nm)
        tx_copy_sm(TX_LF_S, TX_LF_M, ns, nm)
        tx_copy_sm(TX_PE_S, TX_PE_M, TX_LE_S, TX_LE_M)
        tx_copy_sm(TX_PF_S, TX_PF_M, TX_LF_S, TX_LF_M)
        for c in (tys, tym, ds, dm, ns, nm):
            b.clear(c)

    def tx_op_tm():
        vals = []
        for i in range(6):
            ss = tmp('tx_tm_s%d' % i)
            sm = tmp('tx_tm_m%d' % i)
            tx_conv(5 - i, ss, sm)
            vals.append((ss, sm))
        a, d, e, f = vals[0], vals[3], vals[4], vals[5]
        pas = tmp('tx_tm_pas')
        pam = tmp('tx_tm_pam')
        pds = tmp('tx_tm_pds')
        pdm = tmp('tx_tm_pdm')
        pes = tmp('tx_tm_pes')
        pem = tmp('tx_tm_pem')
        pfs = tmp('tx_tm_pfs')
        pfm = tmp('tx_tm_pfm')
        tx_mul_sm(a[0], a[1], TX_SMA_S, TX_SMA_M, pas, pam)
        tx_mul_sm(d[0], d[1], TX_SMD_S, TX_SMD_M, pds, pdm)
        tx_mul_sm(e[0], e[1], TX_SMA_S, TX_SMA_M, pes, pem)
        tx_add_sm(pes, pem, TX_SME_S, TX_SME_M, pes, pem)
        tx_mul_sm(f[0], f[1], TX_SMD_S, TX_SMD_M, pfs, pfm)
        tx_add_sm(pfs, pfm, TX_SMF_S, TX_SMF_M, pfs, pfm)
        tx_copy_sm(TX_PA_S, TX_PA_M, pas, pam)
        tx_copy_sm(TX_PD_S, TX_PD_M, pds, pdm)
        tx_copy_sm(TX_PE_S, TX_PE_M, pes, pem)
        tx_copy_sm(TX_PF_S, TX_PF_M, pfs, pfm)
        tx_copy_sm(TX_LE_S, TX_LE_M, TX_PE_S, TX_PE_M)
        tx_copy_sm(TX_LF_S, TX_LF_M, TX_PF_S, TX_PF_M)
        for ss, sm in vals:
            b.clear(ss)
            b.clear(sm)
        for c in (pas, pam, pds, pdm, pes, pem, pfs, pfm):
            b.clear(c)

    def tx_iniciar_cadena():
        b.clear(TX_SLEN)
        f = tmp('tx_ic_f')
        b.is_nonzero(IN_NUM, f, tmp('tx_ic_t'), SCRATCH)
        tx_if(f, push_num)
        b.clear(NEG)
        b.clear(FRAC)
        b.clear(FCNT)
        b.clear(FVAL)
        b.set(TX_STR_MODE, 1)
        b.set(TX_STR_DEPTH, 1)
        b.clear(TX_STR_ESC)
        b.clear(TX_OCT_CNT)
        b.clear(TX_OCT_VAL)
        b.clear(f)
        b.clear(tmp('tx_ic_t'))

    def tx_iniciar_hex():
        b.clear(TX_SLEN)
        f = tmp('tx_ih_f')
        b.is_nonzero(IN_NUM, f, tmp('tx_ih_t'), SCRATCH)
        tx_if(f, push_num)
        b.clear(NEG)
        b.clear(FRAC)
        b.clear(FCNT)
        b.clear(FVAL)
        b.set(TX_STR_MODE, 2)
        b.clear(TX_HEX_HI)
        b.clear(TX_HEX_VAL)
        b.clear(f)
        b.clear(tmp('tx_ih_t'))

    def tx_emitir_cadena():
        b.set(TX_EMITIR, 1)
        b.clear(TX_STR_BYTE)
        b.copy(C, TX_STR_BYTE, SCRATCH)

    def tx_procesar_string():
        t0 = tmp('tx_ps_t0')
        t1 = tmp('tx_ps_t1')
        m1 = tmp('tx_ps_m1')
        m2 = tmp('tx_ps_m2')
        b.eq_char(TX_STR_MODE, 1, m1, t0, t1)
        b.eq_char(TX_STR_MODE, 2, m2, t0, t1)
        tx_if_else(m1, tx_procesar_literal,
                    lambda: tx_if(m2, tx_procesar_hex))
        for c in (t0, t1, m1, m2):
            b.clear(c)

    def tx_procesar_literal():
        t0 = tmp('tx_pl_t0')
        t1 = tmp('tx_pl_t1')
        fa = tmp('tx_pl_fa')
        m0 = tmp('tx_pl_m0')
        m1 = tmp('tx_pl_m1')
        m2 = tmp('tx_pl_m2')
        b.eq_char(TX_STR_ESC, 0, m0, t0, t1)
        b.eq_char(TX_STR_ESC, 1, m1, t0, t1)
        b.eq_char(TX_STR_ESC, 2, m2, t0, t1)

        def lit_normal():
            fa = tmp('tx_pl_fa')
            b.eq_char(C, 92, fa, t0, t1)

            def barra():
                b.set(TX_STR_ESC, 1)

            def no_barra():
                fa2 = tmp('tx_pl_fa')
                b.eq_char(C, 40, fa2, t0, t1)

                def abre():
                    # los paréntesis emparejados son parte de la cadena
                    b.add(TX_STR_DEPTH, 1)
                    tx_emitir_cadena()

                def no_abre():
                    fa3 = tmp('tx_pl_fa')
                    b.eq_char(C, 41, fa3, t0, t1)

                    def cierra():
                        b.eq_char(TX_STR_DEPTH, 1, fa, t0, t1)

                        def fin():
                            b.clear(TX_STR_MODE)
                            b.clear(TX_STR_DEPTH)

                        def baja():
                            b.sub(TX_STR_DEPTH, 1)
                            tx_emitir_cadena()

                        tx_if_else(fa, fin, baja)

                    def normal():
                        tx_emitir_cadena()

                    tx_if_else(fa3, cierra, normal)

                tx_if_else(fa2, abre, no_abre)

            tx_if_else(fa, barra, no_barra)

        def lit_barra():
            b.eq_char(C, 92, fa, t0, t1)
            foct = tmp('tx_pl_foct')
            tx_rango(C, C48, TX_C56, foct)

            def octal():
                b.clear(TX_OCT_VAL)
                b.copy(C, TX_OCT_VAL, SCRATCH)
                b.sub(TX_OCT_VAL, 48)
                b.set(TX_OCT_CNT, 1)
                b.set(TX_STR_ESC, 2)

            def escapes():
                pares = ((110, 10), (114, 13), (116, 9), (98, 8), (102, 12),
                         (40, 40), (41, 41), (92, 92))
                for k, (ch, val) in enumerate(pares):
                    f = tmp('tx_pl_e%d' % k)
                    b.eq_char(C, ch, f, t0, t1)

                    def emite_val(val=val):
                        b.clear(TX_STR_BYTE)
                        b.set(TX_STR_BYTE, val)
                        b.set(TX_EMITIR, 1)
                        b.clear(TX_STR_ESC)

                    tx_if(f, emite_val)
                b.lt(C, C32, fa, tmp('tx_pl_ct'), tmp('tx_pl_cu'),
                     tmp('tx_pl_cm'), scratch=tmp('tx_pl_cs'))

                def ctrl():
                    b.clear(TX_STR_ESC)

                tx_if(fa, ctrl)
                b.eq_char(TX_STR_ESC, 1, fa, t0, t1)

                def resto():
                    b.clear(TX_STR_ESC)
                    tx_emitir_cadena()

                tx_if(fa, resto)

            tx_if_else(foct, octal, escapes)

        def lit_octal():
            foct = tmp('tx_pl_foct2')
            tx_rango(C, C48, TX_C56, foct)

            def mas():
                t = tmp('tx_pl_mt')
                b.clear(t)
                mul_loop(TX_OCT_VAL, TX_CT8, t)
                b.copy(C, t, SCRATCH)
                b.sub(t, 48)
                b.clear(TX_OCT_VAL)
                b.copy(t, TX_OCT_VAL, SCRATCH)
                b.clear(t)
                b.add(TX_OCT_CNT, 1)
                b.eq_char(TX_OCT_CNT, 3, fa, t0, t1)

                def completo():
                    b.clear(TX_STR_BYTE)
                    b.copy(TX_OCT_VAL, TX_STR_BYTE, SCRATCH)
                    b.set(TX_EMITIR, 1)
                    b.clear(TX_OCT_CNT)
                    b.clear(TX_STR_ESC)

                tx_if(fa, completo)

            def cerrar():
                # octal corto: sale su byte y C se lee otra vez, ya sin barra
                b.clear(TX_STR_BYTE)
                b.copy(TX_OCT_VAL, TX_STR_BYTE, SCRATCH)
                b.set(TX_EMITIR, 1)
                b.clear(TX_OCT_CNT)
                b.clear(TX_STR_ESC)
                b.set(tmp('tx_repite'), 1)

            tx_if_else(foct, mas, cerrar)

        tx_if_else(m0, lit_normal, lambda: tx_if_else(m1, lit_barra, lit_octal))
        for c in (t0, t1, fa, m0, m1, m2):
            b.clear(c)

    def tx_procesar_hex():
        t0 = tmp('tx_ph_t0')
        t1 = tmp('tx_ph_t1')
        fa = tmp('tx_ph_fa')
        t = tmp('tx_ph_t')
        isgt = tmp('tx_ph_isgt')
        b.clear(t)
        b.eq_char(C, 62, isgt, t0, t1)

        def cierra():
            b.is_nonzero(TX_HEX_HI, fa, t0, SCRATCH)

            def impar():
                t2 = tmp('tx_ph_imp')
                b.clear(t2)
                mul_loop(TX_HEX_VAL, C16, t2)
                b.clear(TX_STR_BYTE)
                b.copy(t2, TX_STR_BYTE, SCRATCH)
                b.set(TX_EMITIR, 1)
                b.clear(t2)

            tx_if(fa, impar)
            b.clear(TX_HEX_HI)
            b.clear(TX_STR_MODE)

        def nibble():
            b.clear(t)
            b.set(t, 255)
            tx_rango(C, C48, C58, fa)

            def es_dig():
                b.clear(t)
                b.copy(C, t, SCRATCH)
                b.sub(t, 48)

            def otras():
                tx_rango(C, TX_C65, TX_C71, fa)

                def mayus():
                    b.clear(t)
                    b.copy(C, t, SCRATCH)
                    b.sub(t, 55)

                def min():
                    tx_rango(C, TX_C97, TX_C103, fa)

                    def setmin():
                        b.clear(t)
                        b.copy(C, t, SCRATCH)
                        b.sub(t, 87)

                    tx_if(fa, setmin)

                tx_if_else(fa, mayus, min)

            tx_if_else(fa, es_dig, otras)
            b.eq_char(t, 255, fa, t0, t1)
            fno = tmp('tx_ph_fno')
            b.not_(fa, fno, t0)

            def usar():
                fhi = tmp('tx_ph_fhi')
                b.is_nonzero(TX_HEX_HI, fhi, t0, SCRATCH)

                def completa():
                    t2 = tmp('tx_ph_t2')
                    b.clear(t2)
                    mul_loop(TX_HEX_VAL, C16, t2)
                    b.copy(t, t2, SCRATCH)
                    b.clear(TX_STR_BYTE)
                    b.copy(t2, TX_STR_BYTE, SCRATCH)
                    b.set(TX_EMITIR, 1)
                    b.clear(TX_HEX_HI)
                    b.clear(t2)

                def guarda():
                    b.clear(TX_HEX_VAL)
                    b.copy(t, TX_HEX_VAL, SCRATCH)
                    b.set(TX_HEX_HI, 1)

                tx_if_else(fhi, completa, guarda)

            tx_if(fno, usar)

        tx_if_else(isgt, cierra, nibble)
        for c in (t0, t1, fa, t, isgt):
            b.clear(c)

    # ------------------------------------------------------------------
    # Imágenes PDF (/XObject /Subtype /Image y /Nombre Do)
    # ------------------------------------------------------------------
    # `Do` y el EI de las imágenes en línea solo apuntan IMPEND.  Al empezar la
    # vuelta siguiente, imagen_pendiente() lee el diccionario (imagen_do.py),
    # decodifica reduciendo al vuelo y compone sobre el lienzo con la matriz
    # inversa (imagen_bf.py), con su mezcla, su máscara y su grupo.
    #
    # Sin hacer: /Matte, /Interpolate, DeviceN de varias tintas y
    # los perfiles ICC, que valen por su número de componentes.
    def ic(nombre):
        return pars.c[nombre]

    IMG_T = [ic('I_T%d' % i) for i in range(40)]
    IT = IMG_T

    def riszero(src, dst, tmp):
        b.clear(tmp)
        b.is_zero(src, dst, tmp, SCRATCH)

    def risnonzero(src, dst, tmp):
        b.clear(tmp)
        b.is_nonzero(src, dst, tmp, SCRATCH)

    def rmul(a, bcell, out, tmp):
        """out = a * bcell (enteros sin signo); conserva a y bcell."""
        b.clear(out)
        b.clear(tmp)
        b.copy(bcell, tmp, SCRATCH)

        def paso():
            b.sub(tmp, 1)
            b.copy(a, out, SCRATCH)

        b.while_(tmp, paso)

    def req(a, bcell, out, t, t2):
        """out = (a == bcell) como 0/1; conserva a y bcell."""
        b.clear(t)
        b.copy(a, t, SCRATCH)
        b.sub_cell(t, bcell, t2)
        b.clear(t2)
        b.is_zero(t, out, t2, SCRATCH)

    def imagen_corre(metodo):
        """Ejecuta un método de `IMAGEN`, `JBIG2` o `JPX`; el puntero vuelve donde estaba."""
        if metodo not in _pin_texto:
            _pin_texto[metodo] = PIN.trozo(getattr(
                JBIG2 if metodo.startswith('jb_') else
                JPX if metodo.startswith('jx_') else
                FAX if metodo.startswith('fx_') else
                ENLINEA if metodo.startswith('il_') else IMAGEN, metodo))
        b.at(PINTOR_LOG)
        b.emit(_pin_texto[metodo])

    def imagen_pendiente():
        """Decodifica y pinta la imagen apuntada en IMPEND."""
        geo_corre('cuadro')
        for n in [p + c + s for p in 'MNO' for c in 'XY' for s in 'SM']:
            pin_pon(n, geo(n))
        for n, src in (('RR', CR), ('RG', CG), ('RB', CB), ('RA', CA_FILL),
                       ('ALFA', CA_FILL), ('MODO', BLEND_ID),
                       ('MSK', SMASK_ID), ('CLN', CP_NIVEL),
                       ('CX0', CLIP_X0), ('CY0', CLIP_Y0),
                       ('CX1', CLIP_X1), ('CY1', CLIP_Y1)):
            pin_pon(n, src)
        b.clear(pin('IMHAY'))
        # una máscara con un patrón: aquí solo la figura
        b.clear(pin('IMZ'))
        for f in (pars.c['SH_PATRON'], es_mosaico(PATRON_ID)):
            p_if(f, lambda: (b.clear(pin('IMZ')), b.set(pin('IMZ'), 1)))
        for n, src in (('USO', CAPA_USO), ('NIVEL', CLIP_NIVEL_BASE)):
            pin_pon(n, src)
        b.add(pin('NIVEL'), 1)
        _imgdo.emitir(
            b, pars, pin=pin, pon=pin_pon, corre=imagen_corre, idx=_pin_indice,
            recursos=F_CUR_RES, fun=sh_gen.fun,
            fax_sitio=(FAX.salida, ccitt.JUNTOS * FAX_MAX), ccitt=lambda: _emitir_filtro_ccitt_imagen(
                b, pars, ic, IMG_T, PLT0, PLT1, fx_lt, riszero, risnonzero),
            dct=lambda: _emitir_filtro_dct_imagen(
                b, pars, ic, IMG_T, PLT0, PLT1, fx_lt, riszero, risnonzero))

        def rellena():
            for n in ('RELLENA', 'PAR', 'TRAZA', 'RECORTA', 'PEND'):
                b.clear(pin(n))
            b.set(pin('RELLENA'), 1)
            b.set(pin('PEND'), 1)
        p_if(pin('IMZ'), rellena)

    def ejecutar_do_imagen():
        """Apunta la imagen que preparar_form() acaba de encontrar.

        La busca en los recursos vigentes (los del formulario abierto o los de
        la página, heredados incluidos); FORM_OK2 dice si existe el objeto.
        """
        def apunta():
            pars.copiar('FORM_OFF', 'I_IOBJ')
            b.clear(pin('IMPEND'))
            b.set(pin('IMPEND'), 1)
        p_if(pars.c['FORM_OK2'], apunta)


    # ------------------------------------------------------------------
    # Imágenes inline BI ... ID ... EI en el lexer de contenido BF
    # (enlinea_bf.py; aquí solo se le da cada octeto)
    INL_ST = pin('ILEST')
    INL_WAS = ic('I_NP')

    def inl_operador():
        for cc in (CMD, FWAIT, SWAIT, GWAIT, TX_BWAIT):
            b.clear(cc)

    def inl_iniciar():
        inl_operador()
        b.clear(IT[0])
        b.copy(pars.c['AUX_B0'], IT[0], SCRATCH)
        b.clear(IT[1])
        b.set(IT[1], _pin_indice(PDF_BASE) + _imgdo.LINEA_DIC)
        b.move(IT[1], IT[0])
        pin_pon('ILAUX', IT[0])
        b.clear(pin('ILORG'))
        pars.si('EN_BODEGA', lambda: b.copy(pars.c['LENR'], pin('ILORG'),
                                            SCRATCH))
        imagen_corre('il_empieza')

    def inline_step():
        pin_pon('ILC', C)
        pin_pon('ILB', pars.c['POS'])
        pin_pon('ILR', C_REM)
        si, hay = ptmp('inl_si'), ptmp('inl_hay')
        b.is_nonzero(pars.c['CS_TROZO'], si, PT, SCRATCH)
        b.is_zero(pars.c['CS_TROZO'], hay, PT, SCRATCH)
        b.if_(si, lambda: PIN_suma_k('ILB', _pin_indice(_pp.CONT_STREAM_LOG)))
        b.if_(hay, lambda: (
            b.copy(F_CUR_OFF, pin('ILB'), SCRATCH),
            PIN_suma_k('ILB', _pin_indice(FORM_CONTENT_BASE))))
        imagen_corre('il_paso')
        b.copy(pin('ILL'), pars.c['POS'], SCRATCH)
        b.sub_cell(C_REM, pin('ILL'), PT)

        def mide():
            b.clear(pin('IMPEND'))
            b.set(pin('IMPEND'), 3)

        def pinta():
            b.clear(pin('IMPEND'))
            b.set(pin('IMPEND'), 2)
        for v, f in ((1, mide), (2, lambda: ocg_solo_visible(pinta))):
            b.eq_char(pin('ILPIDE'), v, IT[0], E1, E2)
            b.if_(IT[0], f)

        def fin():
            inl_operador()
            b.clear(PREV)
            b.set(PREV, 32)
        pin_saca('ILFIN', IT[0])
        b.if_(IT[0], fin)

    def rt_iniciar_nombre():
        b.set(ic('I_NAMING'), 1)
        b.clear(ic('I_NLEN'))
        b.clear(ic('I_NSH'))
        # neutraliza la barra para el tokenizador de operadores
        b.set(C, 32)

    def procesar_nombre_contenido():
        """Acumula /Nombre en el tokenizador de contenido (hash + longitud)."""
        T = IMG_T
        risnonzero(ic('I_NAMING'), T[20], T[17])

        def activo():
            b.set(T[21], 0)  # es separador / blanco
            for wv in (32, 10, 13, 9, 12):
                b.eq_char(C, wv, T[22], PLT0, PLT1)

                def marca():
                    b.set(T[21], 1)

                b.if_(T[22], marca)
            riszero(T[21], T[23], T[17])
            b.if_(T[21], lambda: b.clear(ic('I_NAMING')))

            def acumula():
                b.set(T[24], 12)
                fx_lt(ic('I_NLEN'), T[24], T[25])

                def suma():
                    b.clear(T[26])
                    b.copy(ic('I_NLEN'), T[26], SCRATCH)
                    b.add(T[26], 1)
                    rmul(C, T[26], T[27], T[17])
                    b.copy(T[27], ic('I_NSH'), SCRATCH)
                    b.add(ic('I_NLEN'), 1)

                b.if_(T[25], suma)
                b.set(C, 32)

            b.if_(T[23], acumula)

        b.if_(T[20], activo)


    # ===================== Texto v0.14 (framebuffer) =====================
    def txn_par(tag):
        """Par (signo, magnitud) en celdas estáticas temporales."""
        return tmp('txn_' + tag + '_s'), tmp('txn_' + tag + '_m')

    def txn_mul_par(A, B, tag):
        s, m = txn_par(tag)
        sm_mul(A[0], A[1], B[0], B[1], s, m)
        return s, m

    def txn_add_par(A, B, tag):
        s, m = txn_par(tag)
        sm_add(A[0], A[1], B[0], B[1], s, m)
        return s, m

    def txn_copy_par(dst, src):
        b.clear(dst[0])
        b.copy(src[0], dst[0], SCRATCH)
        b.clear(dst[1])
        b.copy(src[1], dst[1], SCRATCH)

    def txn_mat_mul(A, B, tag):
        """Producto de dos matrices afines de pares signo/magnitud."""
        def mul(Ai, Bi, sub):
            return txn_mul_par(A[Ai], B[Bi], '%s_%s' % (tag, sub))

        def sum2(p, q, sub):
            return txn_add_par(p, q, '%s_s2_%s' % (tag, sub))

        def sum3(p, q, r, sub):
            t1 = sum2(p, q, sub + 'a')
            return txn_add_par(t1, r, '%s_s3_%s' % (tag, sub))

        a = sum2(mul(0, 0, 'a0'), mul(1, 2, 'a1'), 'a')
        bb = sum2(mul(0, 1, 'b0'), mul(1, 3, 'b1'), 'b')
        c = sum2(mul(2, 0, 'c0'), mul(3, 2, 'c1'), 'c')
        d = sum2(mul(2, 1, 'd0'), mul(3, 3, 'd1'), 'd')
        e = sum3(mul(4, 0, 'e0'), mul(5, 2, 'e1'), B[4], 'e')
        f = sum3(mul(4, 1, 'f0'), mul(5, 3, 'f1'), B[5], 'f')
        return [a, bb, c, d, e, f]

    def txn_fixed_a_int_redondeado(mag, sign, out):
        """out = signo * round(mag/256) (ambos en celdas; destruye temps)."""
        t = tmp('txn_fr_t')
        q = tmp('txn_fr_q')
        b.clear(t)
        b.copy(mag, t, SCRATCH)
        b.add(t, 128)
        fx_div_floor(t, C256, q)
        b.clear(out)
        b.copy(q, out, SCRATCH)

    def txn_biased(sign, mag, out):
        """out = SESGO + signo * round(mag/256) (modulo 2^64)."""
        q = tmp('txn_bz_q')
        t = tmp('txn_bz_t')
        f = tmp('txn_bz_f')
        b.clear(t)
        b.copy(mag, t, SCRATCH)
        b.add(t, 128)
        fx_div_floor(t, C256, q)
        b.set(out, 0)
        b.add(out, 512)
        b.is_nonzero(sign, f, tmp('txn_bz_t0'), SCRATCH)

        def resta():
            b.sub_cell(out, q, t)
        b.if_(f, resta)
        b.not_(sign, f, t)
        b.if_(f, lambda: b.copy(q, out, SCRATCH))
        for c in (q, t, f):
            b.clear(c)

    def txn_div_mag_peq(mag, den, out):
        """out = mag // den (sin signo)."""
        t = tmp('txn_dm_t')
        b.clear(t)
        b.copy(mag, t, SCRATCH)
        fx_div_floor(t, den, out)
        b.clear(t)

    def txn_cargar_glifo():
        """Carga filas 8x8 y ancho (Q8.8) del codigo TX_STR_BYTE.

        Mapea el codigo con el CMap/encoding runtime (texto_runtime.py): en
        fuentes embebidas pinta la caja 8x8 y toma el avance de /Widths//W/
        MissingWidth//DW (y metricas verticales); si no hay fuente embebida
        usa el glifo bitmap mapeado a ASCII y /Widths si existe, o Helvetica
        AFM 8x8 como respaldo.
        """
        b.clear(_FU_L['AV_FINO'])
        texto_rt.mapear_codigo(TX_STR_BYTE)
        f_act = tmp('tnc_act')
        f_act_t = tmp('tnc_act_t')
        b.is_nonzero(FR_ACTIVA, f_act, f_act_t, SCRATCH)

        def rama_embebida():
            for i in range(8):
                b.set(P_ROWS[i], 0xFF)
            fuentes_rt.emitir_ancho_actual(TX_W0_S, TX_W0_M, TX_STR_BYTE)
            b.eq_char(FR_TIPO, _fuentes_rt.TIPO_TYPE3, T3_COND0, T3_T0, T3_T1)
            b.if_(T3_COND0, ancho_tipo3)

        def ancho_tipo3():
            """Avance = ancho del glifo por la a de /FontMatrix."""
            geo_pon('XM', fuentes_rt.c['FR_W'])
            geo_pon('YM', fuentes_rt.c['FR_FM_AM'])
            geo_corre('avance_tipo3')
            geo_saca('U', _FU_L['AV_FINO'])
            geo_saca('V', TX_W0_M)
            b.clear(TX_W0_S)
            b.copy(fuentes_rt.c['FR_FM_AS'], TX_W0_S, SCRATCH)

        b.if_(f_act, rama_embebida)
        # f_act queda a cero: se reutiliza como bandera FR_ACTIVA==0.
        b.is_zero(FR_ACTIVA, f_act, f_act_t, SCRATCH)
        f_std = tmp('tnc_std')
        b.is_nonzero(FR_STD, f_std, f_act_t, SCRATCH)

        def rama_estandar():
            b.clear(FR_NO_DRAW)
            for i in range(8):
                b.clear(P_ROWS[i])
            fuentes_rt.emitir_glifo_estandar(TX_W0_S, TX_W0_M, TX_STR_BYTE)

        b.if_(f_std, rama_estandar)
        # f_std queda a cero: se reutiliza para FR_STD==0.
        b.is_zero(FR_STD, f_std, f_act_t, SCRATCH)
        f_norm = tmp('tnc_norm')
        b.and_(f_act, f_std, f_norm, f_act_t)

        def rama_helvetica():
            b.clear(FR_NO_DRAW)
            for i in range(8):
                b.clear(P_ROWS[i])
            b.clear(TX_W0_S)
            b.set(TX_W0_M, 142)  # 556/1000 em ~ 0.555 -> 142/256
            b.clear(FR_ASCII)
            b.copy(TX_STR_BYTE, FR_ASCII, SCRATCH)

        b.if_(f_norm, rama_helvetica)
        # Carga común de las 8 filas 8x8 (solo fuentes no embebidas).
        b.is_zero(FR_ACTIVA, f_norm, f_act_t, SCRATCH)

        def cargar_filas():
            cond = tmp('tnc_cond')
            t1 = tmp('tnc_t1')
            t2 = tmp('tnc_t2')
            bmp = texto_rt._a('BMP')
            for a in range(32, 127):
                b.eq_char(FR_ASCII, a, cond, t1, t2)

                def carga(a=a):
                    filas = GLIFOS[a]
                    for i in range(8):
                        if filas[i]:
                            b.add(P_ROWS[i], filas[i])

                b.if_(cond, carga)
            # Si la fuente simple trae /Widths (METRICA=1), mandan sus
            # metricas (con FirstChar/LastChar/MissingWidth) sobre la AFM.
            f_met = tmp('tnc_met')
            f_met_t = tmp('tnc_met_t')
            b.is_nonzero(texto_rt._a('METRICA'), f_met, f_met_t, SCRATCH)

            def rama_metrica():
                fuentes_rt.emitir_ancho_actual(TX_W0_S, TX_W0_M, TX_STR_BYTE)

            b.if_(f_met, rama_metrica)

        b.if_(f_norm, cargar_filas)

    def txn_color_a_paleta(rcell, gcell, bcell, outcell):
        """outcell = color tal como va al lienzo: R + 256 G + 65536 B + 2^24.

        El 2^24 lo distingue de 0, que para los widgets es "sin color"; el
        pintor lo descarta al leer.
        """
        ac = tmp('tnp_ac')
        b.clear(ac)
        b.set(ac, 256)
        b.copy(bcell, ac, SCRATCH)
        for celda, dst in ((gcell, tmp('tnp_ac2')), (rcell, outcell)):
            b.clear(dst)
            b.copy(celda, dst, SCRATCH)

            def por256(ac=ac, dst=dst):
                b.sub(ac, 1)
                b.add(dst, 256)
            b.while_(ac, por256)
            ac = dst

    # ------------------------------------------------------------------
    # Remates (J), guiones (d) y alpha de trazo.  Los numeros del array de
    # guiones se capturan durante el parseo en tiras decimales d=16,f=12.
    # ------------------------------------------------------------------
    def dash_iniciar_array():
        b.clear(DA_EN)
        b.set(DA_EN, 1)
        pin_corre('guion_vacia')

    def dash_cerrar_array():
        b.clear(DA_EN)

    def dash_termina_num():
        """El número recién leído, si está dentro de un array."""
        def mete():
            pin_pon('GVAL', geo('OP0M'))
            pin_corre('guion_mete')
        p_if(DA_EN, mete)

    def apply_linecap():
        b.clear(LCAP)
        for val in (1, 2):
            b.clear(DA_TMP1)
            b.eq_char(N0, val, DA_TMP0, DA_TMP1, DA_TMP2)
            def pon(v=val):
                b.set(LCAP, v)
            b.if_(DA_TMP0, pon)
        b.clear(HADNUM)

    def aplicar_dash():
        """El patrón queda en unidades de usuario: pasa a píxeles al trazar."""
        pin_pon('GVAL', geo('OP0M'))
        pin_pon('GSIG', geo('OP0S'))
        pin_corre('guion_fija')
        b.clear(HADNUM)

    # ------------------------------------------------------------------
    # Modelo gráfico extendido: operadores j/M/i/ri, ExtGState y guiones
    # visibles (longitud y fase en píxeles de dispositivo).
    # ------------------------------------------------------------------
    def gx_mul_c(src, k, out):
        """out = src * k (k constante pequeña) por suma repetida."""
        cnt = GX_TMP[18]
        b.clear(out)
        b.set(cnt, int(k))
        def paso():
            b.copy(src, out, SCRATCH)
            b.sub(cnt, 1)
        b.while_(cnt, paso)
        b.clear(cnt)

    def gx_q88_centi(mag, out):
        """Q8.8 -> centésimas enteras: round? trunc(mag*25/64)."""
        t = GX_TMP[17]
        c64 = GX_TMP[16]
        gx_mul_c(mag, 25, t)
        b.clear(c64)
        b.set(c64, 64)
        div_small(t, 64, c64, out)
        b.clear(c64)

    def gx_q88_a_strip(mag, strip):
        """Tira D = mag/256 (magnitud Q8.8 -> unidades de usuario D)."""
        digitos.de_magnitud(b, mag, GX_T0, D_WORK, d=D_D)
        digitos.multiplicar(b, GX_T0, GX_CONST_MUL, strip, D_WORK,
                            d=D_D, f=D_F)

    def aplicar_linejoin():
        b.clear(GX_LJ)
        for val in (1, 2):
            b.clear(GX_TMP[0])
            b.eq_char(N0, val, GX_TMP[1], GX_TMP[2], GX_TMP[3])
            def pon(v=val):
                b.set(GX_LJ, v)
            b.if_(GX_TMP[1], pon)
        b.clear(HADNUM)

    def aplicar_miterlimit():
        # ML en centésimas (1.00 .. 1000.00), mínimo 1.0
        gx_mul_c(N0, 100, GX_ML)
        b.copy(FN0, GX_ML, SCRATCH)
        fmini = GX_TMP[0]
        fx_lt(GX_ML, C100, fmini)
        def pon_min():
            b.clear(GX_ML)
            b.set(GX_ML, 100)
        b.if_(fmini, pon_min)
        b.clear(HADNUM)

    def aplicar_flatness():
        b.clear(GX_FLAT)
        b.copy(N0, GX_FLAT, SCRATCH)
        fcap = GX_TMP[0]
        fx_lt(C100, GX_FLAT, fcap)
        def cap():
            b.clear(GX_FLAT)
            b.set(GX_FLAT, 100)
        b.if_(fcap, cap)
        b.clear(HADNUM)

    def aplicar_intent():
        # /AbsoluteColorimetric, /RelativeColorimetric, /Saturation, /Perceptual
        b.clear(GX_RI)
        h = NAME_HASH
        l = NAME_LEN
        def prueba(palabra, cod):
            fh = GX_TMP[0]
            fl = GX_TMP[1]
            b.clear(fh); b.clear(fl)
            b.eq_char(h, cp.hash_nombre(palabra), fh, GX_TMP[2], GX_TMP[3])
            b.eq_char(l, len(palabra), fl, GX_TMP[2], GX_TMP[3])
            fc = GX_TMP[4]
            b.and_(fh, fl, fc, GX_TMP[5])
            def pon():
                b.set(GX_RI, cod)
            b.if_(fc, pon)
        prueba(b'AbsoluteColorimetric', 0)
        prueba(b'RelativeColorimetric', 1)
        prueba(b'Saturation', 2)
        prueba(b'Perceptual', 3)
        b.clear(NAME_VALID)
        b.clear(HADNUM)

    def alfa_trazo_efectiva(out):
        b.clear(out)
        b.copy(CA_STROKE, out, SCRATCH)

    def _pto_abso(a, bcell, out, f1, f2):
        b.clear(out)
        b.clear(f1)
        b.clear(f2)
        p_lt(a, bcell, f1)
        p_lt(bcell, a, f2)
        def a_menor():
            p_set(out, bcell)
            p_sub(out, a)
        def b_menor():
            p_set(out, a)
            p_sub(out, bcell)
        b.if_(f1, a_menor)
        b.if_(f2, b_menor)

    def _pto_mul(a, bcell, out):
        cnt = ptmp('pto_mc')
        b.clear(out)
        b.clear(cnt)
        p_copy(a, cnt)
        def paso():
            b.sub(cnt, 1)
            p_copy(bcell, out)
        b.while_(cnt, paso)

    def _pto_en_clip(xcell, ycell, out):
        f1 = ptmp('pto_cf1'); f2 = ptmp('pto_cf2')
        fa = ptmp('pto_ca'); fb = ptmp('pto_cb')
        fc = ptmp('pto_cc'); fd = ptmp('pto_cd')
        fe = ptmp('pto_ce'); ff = ptmp('pto_cf')
        b.clear(PT); b.clear(PT2)
        p_lt(xcell, CLIP_X0, f1)
        p_not(f1, fa)
        p_lt(xcell, CLIP_X1, fb)
        p_lt(ycell, CLIP_Y0, f2)
        p_not(f2, fc)
        p_lt(ycell, CLIP_Y1, fd)
        p_and(fa, fb, fe)
        p_and(fc, fd, ff)
        p_and(fe, ff, out)

    def _pto_mezcla_canal(src_cell, dst_cell, inva):
        # dst = src + ((255-src)*inva)/255  (redondeo por truncamiento)
        diff = ptmp('pto_md')
        prod = ptmp('pto_mp')
        cnt = ptmp('pto_mc2')
        q = ptmp('pto_mq')
        rem = ptmp('pto_mr')
        fl = ptmp('pto_mf')
        ge = ptmp('pto_mg')
        t1 = ptmp('pto_mt1')
        t2 = ptmp('pto_mt2')
        b.clear(diff)
        b.set(diff, 255)
        b.clear(t1)
        b.sub_cell(diff, src_cell, t1)
        b.clear(prod)
        b.clear(cnt)
        b.copy(inva, cnt, SCRATCH)
        def paso():
            b.sub(cnt, 1)
            b.copy(diff, prod, SCRATCH)
        b.while_(cnt, paso)
        b.clear(q)
        b.clear(rem)
        b.copy(prod, rem, SCRATCH)
        b.set(fl, 1)
        def divide():
            b.clear(fl)
            b.clear(t1)
            b.clear(t2)
            b.clear(ge)
            b.lt(rem, C255, ge, t1, t2, ptmp('pto_mt3'))
            b.clear(t1)
            b.clear(t2)
            b.clear(ge)
            b.not_(ge, fl, t1, t2)
            def resta():
                b.sub(rem, 255)
                b.add(q, 1)
                b.set(fl, 1)
            b.if_(fl, resta)
        b.while_(fl, divide)
        b.clear(dst_cell)
        b.copy(src_cell, dst_cell, SCRATCH)
        b.copy(q, dst_cell, SCRATCH)

    def txn_paleta():
        """Asegura que el color de relleno actual está en la paleta."""
        txn_color_a_paleta(CR, CG, CB, TX_CIND)

    def txn_cuerpo():
        """Tz, cuerpo y elevación a OP2..OP0 de la geometría."""
        for k, (sc, mc) in enumerate(((TX_TS_S, TX_TS_M), (TX_FS_S, TX_FS_M),
                                      (TX_TH_S, TX_TH_M))):
            geo_pon('OP%dS' % k, sc)
            geo_pon('OP%dM' % k, mc)

    def txn_apunta_glifo():
        """Origen del glifo: Tm y, en vertical, menos el vector v."""
        geo_corre('apunta_glifo')
        fv = tmp('ag_fvert')
        b.is_nonzero(texto_rt._a('VERTICAL'), fv, tmp('ag_t'), SCRATCH)

        def vertical():
            txn_escalas()
            for d in 'XY':
                geo_pon(d + 'S', texto_rt._a('V%s_TS' % d))
                geo_pon(d + 'M', texto_rt._a('V%s_TM' % d))
            geo_corre('glifo_vertical')
        b.if_(fv, vertical)

    def txn_escalas():
        """Cuerpo y Tz a NW0 y NW1, para avanzar."""
        geo_pon('NW0S', TX_FS_S)
        geo_pon('NW0M', TX_FS_M)
        geo_pon('NW1S', TX_TH_S)
        geo_pon('NW1M', TX_TH_M)

    # Tm en 1/256, solo para el glifo de caja (fuentes sin contornos)
    TM_PAIRS = [(TMA_S, TMA_M), (TMB_S, TMB_M), (TMC_S, TMC_M),
                (TMD_S, TMD_M), (TME_S, TME_M), (TMF_S, TMF_M)]
    # ------------------------------------------------------------------
    # Type3 runtime: matriz de glifo en la CTM precisa y ejecucion asincrona
    # del CharProc como pseudo-Form.
    # ------------------------------------------------------------------
    _T3_FM_NAMES = (('FR_FM_AS', 'FR_FM_AM'), ('FR_FM_BS', 'FR_FM_BM'),
                    ('FR_FM_CS', 'FR_FM_CM'), ('FR_FM_DS', 'FR_FM_DM'),
                    ('FR_FM_ES', 'FR_FM_EM'), ('FR_FM_FS', 'FR_FM_FM'))
    _T3_FR_SAVE = [FR_ACTIVA, FR_TIPO, FR_CODE2, FR_HI_PEND, FR_HI_BYTE,
                   FR_NO_DRAW, FR_DW, FR_X0_S, FR_X0_M, FR_Y0_S, FR_Y0_M,
                   FR_X1_S, FR_X1_M, FR_Y1_S, FR_Y1_M]
    _T3_TX_SAVE = [TX_IN_TEXT, TX_IN_ARRAY, TX_SLEN, TX_STR_MODE,
                   TX_STR_BYTE]
    # En un TJ cada código se pinta según se lee la cadena: el CharProc llega
    # con el paréntesis abierto, y dentro puede haber otras cadenas.
    _T3_LEX_SAVE = [TX_STR_DEPTH, TX_STR_ESC, TX_OCT_CNT, TX_OCT_VAL,
                    TX_HEX_HI, TX_HEX_VAL]
    _T3_MATRICES = ['M%s%d%s' % (m, i, c) for m in 'TL' for i in range(6)
                    for c in 'SM']
    _t3_pn = [0]

    def t3_pair(tag):
        _t3_pn[0] += 1
        n = 't3p_%s_%d' % (tag, _t3_pn[0])
        return (ptmp(n + '_s'), ptmp(n + '_m'))

    def t3_mm(A, B, tag):
        out = [t3_pair(tag + str(i)) for i in range(6)]
        def ent(i, a, b, c, d, extra=None):
            t1 = t3_pair(tag + 'p')
            t2 = t3_pair(tag + 'q')
            sm_mul(A[a][0], A[a][1], B[b][0], B[b][1], t1[0], t1[1])
            sm_mul(A[c][0], A[c][1], B[d][0], B[d][1], t2[0], t2[1])
            if extra is None:
                sm_add(t1[0], t1[1], t2[0], t2[1], out[i][0], out[i][1])
            else:
                t3 = t3_pair(tag + 'r')
                sm_add(t1[0], t1[1], t2[0], t2[1], t3[0], t3[1])
                sm_add(t3[0], t3[1], extra[0], extra[1],
                       out[i][0], out[i][1])
        ent(0, 0, 0, 1, 2)
        ent(1, 0, 1, 1, 3)
        ent(2, 2, 0, 3, 2)
        ent(3, 2, 1, 3, 3)
        ent(4, 4, 0, 5, 2, B[4])
        ent(5, 4, 1, 5, 3, B[5])
        return out

    def t3_concatena():
        """CTM = FontMatrix x [Tfs*Th 0 0 Tfs 0 Trise] x Tm x CTM."""
        geo_corre('pone_glifo')
        geo_corre('concatena')
        txn_cuerpo()
        geo_corre('cuerpo')
        geo_corre('concatena')
        for i, (sn, mn) in enumerate(_T3_FM_NAMES):
            geo_pon('OP%dS' % (5 - i), fuentes_rt.c[sn])
            geo_pon('OP%dM' % (5 - i), fuentes_rt.c[mn])
        apply_cm()

    def t3_guardar_estado():
        pars.copiar('FR_PUESTA', 'FR_PUESTA_T3')
        for k, n in enumerate(_T3_MATRICES):
            geo_saca(n, T3_SAVE_TM + k)
        for i, cell in enumerate(_T3_TX_SAVE):
            b.clear(T3_SAVE_TX + i); b.copy(cell, T3_SAVE_TX + i, SCRATCH)
        for i, cell in enumerate(_T3_LEX_SAVE):
            b.clear(T3_SAVE_LEX + i); b.copy(cell, T3_SAVE_LEX + i, SCRATCH)
        for i, cell in enumerate(_T3_FR_SAVE):
            b.clear(T3_SAVE_FR + i); b.copy(cell, T3_SAVE_FR + i, SCRATCH)
        for i, (sn, mn) in enumerate(_T3_FM_NAMES):
            for j, nom in enumerate((sn, mn)):
                dst = T3_SAVE_FM + 2 * i + j
                b.clear(dst); b.copy(fuentes_rt.c[nom], dst, SCRATCH)

    def t3_restaurar_estado():
        # si el CharProc puso otra fuente, lo de abajo la restaura a medias
        b.clear(fuentes_rt.c['FR_PIDE'])
        pars.celdas_iguales('FR_PUESTA', 'FR_PUESTA_T3', 'FR_F1')
        pars.si_cero('FR_F1', lambda: (
            b.clear(fuentes_rt.c['FR_PUESTA']),
            pars.copiar('FR_PUESTA_T3', 'FR_PIDE')))
        b.clear(fuentes_rt.c['FR_F1'])
        for k, n in enumerate(_T3_MATRICES):
            geo_pon(n, T3_SAVE_TM + k)
        for i, cell in enumerate(_T3_TX_SAVE):
            b.clear(cell); b.copy(T3_SAVE_TX + i, cell, SCRATCH)
        for i, cell in enumerate(_T3_LEX_SAVE):
            b.clear(cell); b.copy(T3_SAVE_LEX + i, cell, SCRATCH)
        for i, cell in enumerate(_T3_FR_SAVE):
            b.clear(cell); b.copy(T3_SAVE_FR + i, cell, SCRATCH)
        for i, (sn, mn) in enumerate(_T3_FM_NAMES):
            for j, nom in enumerate((sn, mn)):
                src = T3_SAVE_FM + 2 * i + j
                b.clear(fuentes_rt.c[nom]); b.copy(src, fuentes_rt.c[nom], SCRATCH)
        for src, cell in ((T3_PADRE, TX_SHOW_DEPTH),
                          (T3_SAVE_IDX, TX_SHOW_IDX),
                          (T3_SAVE_PEND, TX_SHOW_PEND)):
            b.clear(cell); b.copy(src, cell, SCRATCH)
        b.clear(T3_SBUF)

    # Una Type3 dentro de otra: lo guardado de la de fuera, en una pila.
    T3_NIVEL = ptmp('t3_nivel')
    b.clear(T3_NIVEL)
    _t3_bloque = (list(range(T3_SAVE_BASE, T3_SAVE_END))
                  + list(range(T3_SAVE_LEX, T3_SBUF + 1))
                  + [pars.c['FR_PUESTA_T3']])
    assert len(_t3_bloque) <= _pp.T3_PILA_ANCHO
    pars._asegurar_celdas('T3P_I', 'T3P_V')

    def t3_recorre(paso):
        pars.poner('T3P_I', 0)
        for _ in range(_pp.T3_PILA_ANCHO):
            b.copy(T3_NIVEL, pars.c['T3P_I'], SCRATCH)
        for celda in _t3_bloque:
            paso(celda)
            b.add(pars.c['T3P_I'], 1)

    def t3_aparta():
        def mete(celda):
            b.clear(pars.c['T3P_V'])
            b.copy(celda, pars.c['T3P_V'], SCRATCH)
            pars.dyn_escribir(_pp.T3_PILA, 'T3P_I', 'T3P_V')
        t3_recorre(mete)
        b.add(T3_NIVEL, 1)

    def t3_vuelve():
        b.sub(T3_NIVEL, 1)

        def saca(celda):
            pars.dyn_leer(_pp.T3_PILA, 'T3P_I', 'T3P_V')
            b.clear(celda)
            b.copy(pars.c['T3P_V'], celda, SCRATCH)
        t3_recorre(saca)
        b.set(T3_FORM_ACTIVO, 1)

    def t3_restaurar_si_toca():
        b.clear(T3_COND0)
        b.is_nonzero(T3_FORM_ACTIVO, T3_COND0, T3_COND1, SCRATCH)
        def rest():
            # solo al volver a la profundidad padre del CharProc Type3
            b.clear(T3_T0)
            if not indice.igual(b, F_DEPTH, T3_PADRE, T3_T1, T3_T2):
                b.copy(F_DEPTH, T3_T0, SCRATCH)
                b.sub_cell(T3_T0, T3_PADRE, T3_T1)
                b.is_zero(T3_T0, T3_T1, T3_T2, SCRATCH)
            def hace():
                t3_restaurar_estado()
                b.clear(T3_FORM_ACTIVO)
                p_if(T3_NIVEL, t3_vuelve)
            b.if_(T3_T1, hace)
        b.if_(T3_COND0, rest)

    def txn_cuerpo_type3():
        """Ejecuta el CharProc del codigo actual via pseudo-Form."""
        texto_letra()
        # dentro puede haber otro texto: el de fuera se aparta
        for src, cell in ((F_DEPTH, T3_PADRE), (TX_SHOW_IDX, T3_SAVE_IDX),
                          (TX_SHOW_PEND, T3_SAVE_PEND)):
            b.clear(cell); b.copy(src, cell, SCRATCH)
        b.copy(TX_SLEN, T3_SBUF, SCRATCH)
        for cell in (TX_SHOW_PEND, TX_SLEN, TX_IN_ARRAY):
            b.clear(cell)
        def dibujo(metodo):
            b.at(PINTOR_LOG)
            b.emit(PIN.trozo(getattr(DIBUJOS, metodo)))
        hueco_form()
        pin_pon('GTCL', T3_GLYPH_CODE)
        pin_pon('GTOB', fuentes_rt.c['FR_OBJ'])
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(lambda: PIN.e.pon(
            'GTCL', PIN.e.GTOB * 256 + PIN.e.GTCL)))
        pin_pon('GTCA', pars.c['FORM_CAP'])
        pin_pon('GTDS', pars.c['FORM_DSTOFF'])
        dibujo('busca')
        pin_saca('GTHAY', pars.c['T3_YA'])

        def busca():
            fuentes_rt.preparar_charproc(T3_GLYPH_CODE)
            pars.copiar('FR_T3_CP_OFF', 'FORM_OFF')
            pars.poner('ST_OK', 0)

            def carga():
                b.clear(pars.c['FORM_OBJ'])
                b.copy(fuentes_rt.c['FR_T3_CP_OFF'], pars.c['FORM_OBJ'], SCRATCH)
                pars.cargar_form_stream(max_len=FORM_CONTENT_MAX)
            pars.si('FR_T3_CP_OK', carga)
            pin_pon('GTOB', fuentes_rt.c['FR_T3_CP_OFF'])
            pin_pon('GTLE', pars.c['FORM_LEN'])
            pars.si('ST_OK', lambda: dibujo('guarda'))

        def esta():
            pars.poner('FR_T3_CP_OK', 1)
            pars.poner('ST_OK', 1)
            pin_saca('GTOB', pars.c['FR_T3_CP_OFF'])
            pin_saca('GTLE', pars.c['FORM_LEN'])
        pars.si_cero('T3_YA', busca)
        pars.si('T3_YA', esta)
        b.clear(T3_COND0)
        b.copy(fuentes_rt.c['FR_T3_CP_OK'], T3_COND0, SCRATCH)

        def hay_cp():
            b.clear(pars.c['FORM_OBJ'])
            b.copy(fuentes_rt.c['FR_T3_CP_OFF'], pars.c['FORM_OBJ'], SCRATCH)
            b.clear(pars.c['FORM_OFF'])
            b.copy(fuentes_rt.c['FR_T3_CP_OFF'], pars.c['FORM_OFF'], SCRATCH)
            pin_pon('FYN', F_DEPTH)
            abiertos('olvida')
            pars.poner('FORM_CAP', FORM_AP_MAX)
            b.clear(T3_COND1)
            b.copy(pars.c['ST_OK'], T3_COND1, SCRATCH)

            def cargado():
                push_state()
                _con_depth(_guardar_slot)
                _con_depth(_guardar_grupo_form)
                b.add(F_DEPTH, 1)
                b.clear(T3_T0)
                b.copy(fuentes_rt.c['FR_T3_RES'], T3_T0, SCRATCH)
                f_res = T3_T1
                b.clear(f_res)
                b.is_nonzero(T3_T0, f_res, T3_T2, SCRATCH)
                def pon_res():
                    b.clear(F_CUR_RES)
                    b.copy(fuentes_rt.c['FR_T3_RES'], F_CUR_RES, SCRATCH)
                b.if_(f_res, pon_res)
                b.clear(F_CUR_OBJ)
                b.copy(fuentes_rt.c['FR_T3_CP_OFF'], F_CUR_OBJ, SCRATCH)
                b.clear(F_CUR_OFF)
                b.copy(pars.c['FORM_DSTOFF'], F_CUR_OFF, SCRATCH)
                b.clear(P_POS); b.clear(P_REM)
                b.copy(pars.c['FORM_LEN'], P_REM, SCRATCH)
                b.clear(F_CAP_ACT); b.clear(F_CAP_OK); b.clear(F_CAP_LEN)
                b.clear(PREV); b.set(PREV, 32)
                b.clear(pars.c['OCG_PREV2']); b.set(pars.c['OCG_PREV2'], 32)
                _limpiar_lexer_form()
                t3_concatena()

            b.if_(T3_COND1, cargado)

        b.if_(T3_COND0, hay_cp)

    def _oc_pc(name):
        return ptmp('oc_' + name)

    def oc_matriz_glifo():
        """Matriz de dispositivo (Q8.8 pixeles) del glifo outline actual."""
        geo_corre('pone_glifo')
        geo_corre('compone')
        txn_cuerpo()
        geo_corre('cuerpo')
        geo_corre('glifo')
        out = [t3_pair('oc%d' % i) for i in range(6)]
        for i, (sc, mc) in enumerate(out):
            geo_saca('NW%dS' % i, sc)
            geo_saca('NW%dM' % i, mc)
        return out

    def txn_dibujar_contorno_pendiente():
        """Da el glifo TrueType/CFF actual al pintor, con sus curvas.

        Los puntos van en unidades de fuente: el pintor los transforma con un
        solo redondeo.  Se pinta en la vuelta siguiente (pintar_pendiente), que
        además repone el camino que hubiera a medias.  Tr 0, 4 rellena; 1, 5
        traza; 2, 6 las dos cosas.  De 4 a 7 el glifo queda además apuntado
        para recortar con todos al llegar a ET.
        """
        L = _FU_L
        fbf = _fbf_mod
        e = fbf._Ops(b, L)
        gid = _oc_pc('gid')
        _fucont.emitir_gid_actual(b, pars, fuentes_rt, L, T3_GLYPH_CODE, gid)

        def ancho_reserva():
            _fucont.emitir_ancho_reserva(b, L, gid, L['W0'])
            pin_pon('RSAF', L['W0'])
            pin_pon('RSAV', L['AV_FINO'])

        def estrecha():
            """Fuente de reserva: cada letra, al ancho que da el PDF (las
            distancias de /Widths son de otra fuente), sin pasar de 3/2"""
            pe = PIN.e

            def cambia():
                pe.si(pe.RSAF * 3 // 2 < pe.RSAV,
                      lambda: pe.pon('RSAV', pe.RSAF * 3 // 2))
                for n in ('T0M', 'T1M'):
                    pe.pon(n, getattr(pe, n) * pe.RSAV // pe.RSAF)
            pe.si((0 < pe.RSAF) * (0 < pe.RSAV), cambia)
        e.if_nonzero(L['FU_RES'], ancho_reserva)
        for i, (ms, mm) in enumerate(oc_matriz_glifo()):
            pin_pon('T%dS' % i, ms)
            pin_pon('T%dM' % i, mm)
        pin_pon('LETZ', geo('GLZ'))
        e.if_nonzero(L['FU_RES'], lambda: (
            b.at(PINTOR_LOG), b.emit(PIN.trozo(estrecha))))

        def pon_upm():
            pin_pon('UPM', L['UPM'])
            b.is_zero(L['UPM'], T3_COND1, T3_T0, SCRATCH)
            b.if_(T3_COND1, lambda: b.set(pin('UPM'), 1000))
        pon_upm()
        for d, v in (('LETE', L['FF_EPOCA']), ('LETG', gid),
                     ('LETF', L['FB_BASE']), ('LETO', L['FF_FUENTE'])):
            pin_pon(d, v)
        b.eq_char(TX_TR, 0, T3_COND1, T3_T0, T3_T1)
        pin_pon('LETS', T3_COND1)
        texto_letra()
        pin_corre('letra_busca')
        hecha = _oc_pc('hecha')
        pin_saca('LETHAY', hecha)

        def puntos():
            idx = _oc_pc('idx'); n = _oc_pc('n'); cond = _oc_pc('cond')
            cc = _oc_pc('cc'); fin = _oc_pc('fin'); prim = _oc_pc('prim')
            val = _oc_pc('val'); ult = _oc_pc('ult')
            b.clear(idx); b.clear(cc)
            b.clear(n); b.copy(L['N_PUNTOS'], n, SCRATCH)
            b.clear(prim); b.set(prim, 2)
            fbf.leer_arr(e, 'FIN_CONT', cc, fin)
            fx_lt(idx, n, cond)

            def punto():
                for arr, nombre in (('XM', 'MXM'), ('XN', 'MXS'),
                                    ('YM', 'MYM'), ('YN', 'MYS')):
                    fbf.leer_arr(e, arr, idx, val)
                    pin_pon(nombre, val)
                # clase: 0 en la curva, 1 control de TrueType, 2 de CFF
                fbf.leer_arr(e, 'TT_FLAGS', idx, val)
                fbf.bit_de(e, val, 0, ult)
                b.clear(pin('CCL')); b.set(pin('CCL'), 1)
                e.if_nonzero(L['ES_CFF'], lambda: b.add(pin('CCL'), 1))
                e.if_nonzero(ult, lambda: b.clear(pin('CCL')))
                pin_pon('CPRI', prim)
                b.clear(prim)
                b.add(idx, 1)
                # último del contorno, o de todos si el contorno quedó abierto
                fx_lt(fin, idx, ult)
                fx_lt(idx, n, cond)
                e.if_zero(cond, lambda: b.set(ult, 1))
                b.clear(pin('CFIN'))
                e.if_nonzero(ult, lambda: b.set(pin('CFIN'), 1))

                def siguiente():
                    b.set(prim, 1)
                    b.add(cc, 1)
                    fbf.leer_arr(e, 'FIN_CONT', cc, fin)
                    # sin más contornos no se dibujan los puntos que sobren
                    fx_lt(cc, L['N_CONT'], val)
                    e.if_zero(val, lambda: b.clear(cond))
                e.if_nonzero(ult, siguiente)
                pin_corre('contorno')
            b.while_(cond, punto)
            pin_corre('letra_guarda')

        def coloca():
            """Pasa el programa de un compuesto, y se queda con sus puntos"""
            idx, i, n, val, cond = (_oc_pc('tt_' + x) for x in (
                'idx', 'i', 'n', 'val', 'cond'))

            def corre(metodo):
                b.at(PINTOR_LOG)
                b.emit(PIN.trozo(getattr(LETRISTA, metodo)))
            for d, v in (('BAS', 'FB_BASE'), ('LEN', 'FB_LEN'), ('UPM', 'UPM'),
                         ('OBJ', 'FF_FUENTE'), ('MAX', 'T_MAXP'),
                         ('HMT', 'T_HMTX'), ('NHM', 'NUM_HM'),
                         ('POS', 'CP_POS')):
                pin_pon('TI' + d, L[v])
            pin_pon('TIGID', gid)
            corre('mira_fuente')
            pin_saca('TIOK', cond)

            def puntos_de(paso):
                fbf._pon(e, L['CP_C0'], idx)
                b.clear(i)
                fx_lt(idx, L['N_PUNTOS'], n)

                def uno():
                    pin_pon('TII', i)
                    paso()
                    b.add(idx, 1)
                    b.add(i, 1)
                    fx_lt(idx, L['N_PUNTOS'], n)
                b.while_(n, uno)
                pin_pon('TIN', i)
            campos = (('XM', 'TIXM'), ('XN', 'TIXN'), ('YM', 'TIYM'),
                      ('YN', 'TIYN'))

            def entra():
                for arr, d in campos:
                    fbf.leer_arr(e, arr, idx, val)
                    pin_pon(d, val)
                fbf.leer_arr(e, 'TT_FLAGS', idx, val)
                fbf.bit_de(e, val, 0, cond)
                pin_pon('TION', cond)
                corre('entra_punto')

            def sale():
                corre('sale_punto')
                for arr, d in campos + (('TT_FLAGS', 'TION'),):
                    pin_saca(d, val)
                    fbf.escribir_arr(e, arr, idx, val)

            def contornos():
                b.clear(i)
                fx_lt(i, L['N_CONT'], n)

                def uno():
                    fbf.leer_arr(e, 'FIN_CONT', i, val)
                    fx_lt(val, L['CP_C0'], cond)

                    def suyo():
                        e.sub_celda(val, L['CP_C0'])
                        pin_pon('TIFIN', val)
                        corre('entra_contorno')
                    e.if_zero(cond, suyo)
                    b.add(i, 1)
                    fx_lt(i, L['N_CONT'], n)
                b.while_(n, uno)

            def va():
                puntos_de(entra)
                contornos()
                corre('coloca')
                pin_saca('TIOK', cond)
                e.if_nonzero(cond, lambda: puntos_de(sale))
            e.if_nonzero(cond, va)
            for x in (idx, i, n, val, cond):
                b.clear(x)

        def lee():
            fbf.emitir_glyph_bf(b, L, gid_cell=gid, rasterizar=False,
                                con_ancho=False, coloca=coloca)
            pon_upm()       # el de una CFF se sabe al leer su primera letra
            b.clear(T3_COND0)
            b.is_nonzero(L['N_CONT'], T3_COND0, T3_T0, SCRATCH)
            e.if_nonzero(T3_COND0, puntos)
        e.if_zero(hecha, lee)
        e.if_nonzero(hecha, lambda: (b.clear(T3_COND0), b.set(T3_COND0, 1)))
        pin_saca('LETNO', hecha)
        e.if_nonzero(hecha, lambda: b.clear(T3_COND0))
        b.clear(hecha)

        def dibuja():
            for nombre in ('RELLENA', 'PAR', 'TRAZA', 'RECORTA'):
                b.clear(pin(nombre))
            for modo in (0, 2, 4, 6):
                b.eq_char(TX_TR, modo, T3_COND1, T3_T0, T3_T1)
                b.if_(T3_COND1, lambda: b.set(pin('RELLENA'), 1))
            for modo in (1, 2, 5, 6):
                b.eq_char(TX_TR, modo, T3_COND1, T3_T0, T3_T1)
                b.if_(T3_COND1, lambda: b.set(pin('TRAZA'), 1))
            p_if(pars.c['OCG_OCULTO'], lambda: (b.clear(pin('RELLENA')),
                                                b.clear(pin('TRAZA'))))
            b.clear(pin('ACUMULA'))
            for modo in (4, 5, 6, 7):
                b.eq_char(TX_TR, modo, T3_COND1, T3_T0, T3_T1)
                b.if_(T3_COND1, lambda: b.set(pin('ACUMULA'), 1))
            b.set(pin('PEND'), 1)
            b.clear(CAM_FB_USED)
            b.set(CAM_FB_USED, 1)
        b.if_(T3_COND0, dibuja)

    def txn_dibujar():
        """Rasteriza el glifo actual (TX_STR_BYTE, TX_W0) al framebuffer.

        Calcula M = Tloc * Tm * C (C = CTM * escala/volteo de pantalla),
        obtiene la caja envolvente de las 8x8 celdas y llama al pintor BF.
        Con ejes alineados es exacta; con giro/cizalla usa la caja.
        """
        fskip = tmp('tnj_skip')
        fskip7 = GX_TX_BASE + 0
        fdraw = tmp('tnj_draw')
        fnz = tmp('tnj_nz')
        t0 = tmp('tnj_t0')
        t1 = tmp('tnj_t1')
        # Tr 3 (invisible) no aporta píxeles; 7 (solo recorte), nada si la
        # fuente no tiene contornos.
        fskipo = GX_TX_BASE + 1
        b.eq_char(TX_TR, 3, fskip, t0, t1)
        b.eq_char(TX_TR, 7, fskip7, t0, t1)
        # de los modos, a Type3 solo le vale el 3 (§9.3.6)
        b.eq_char(FR_TIPO, _fuentes_rt.TIPO_TYPE3, fdraw, t0, t1)
        b.if_(fdraw, lambda: b.clear(fskip7))
        b.clear(fdraw)
        b.copy(_FU_L['FU_LISTA'], fdraw, SCRATCH)
        b.if_(fdraw, lambda: b.clear(fskip7))
        b.clear(t0)
        b.or_(fskip, fskip7, fskipo, t0)
        b.clear(fskip)
        b.copy(fskipo, fskip, SCRATCH)
        b.clear(t0)
        b.not_(fskip, fdraw, t0)
        b.is_nonzero(TX_FS_M, fnz, t0, SCRATCH)
        fdraw2 = tmp('tnj_draw2')
        b.and_(fdraw, fnz, fdraw2, t0)
        # En fuente embebida con glifo vacio/blanco, FR_NO_DRAW corta el blit.
        fnd = tmp('tnj_nodraw')
        b.is_nonzero(FR_NO_DRAW, fnd, t0, SCRATCH)
        # con contornos decide el glifo: un 0 o un 32 pueden ser letras
        b.clear(t0)
        b.copy(_FU_L['FU_LISTA'], t0, SCRATCH)
        b.if_(t0, lambda: b.clear(fnd))

        def corta_no_draw():
            b.clear(fdraw2)

        b.if_(fnd, corta_no_draw)

        def oculto():
            # solo sigue el glifo con contorno que además recorta (Tr 4 a 7)
            fct = tmp('tnj_ct')
            b.clear(fct)
            for modo in (4, 5, 6, 7):
                b.eq_char(TX_TR, modo, t1, t0, tmp('tnj_t2'))
                b.if_(t1, lambda: b.set(fct, 1))
            for celda in (_FU_L['FU_LISTA'], FR_ACTIVA):
                b.is_zero(celda, t1, t0, SCRATCH)
                b.if_(t1, lambda: b.clear(fct))
            b.eq_char(FR_TIPO, _fuentes_rt.TIPO_TYPE3, t1, t0, tmp('tnj_t2'))
            b.if_(t1, lambda: b.clear(fct))
            b.is_zero(fct, t1, t0, SCRATCH)
            b.if_(t1, corta_no_draw)
            b.clear(fct)
        p_if(OCG_C['OCG_OCULTO'], oculto)

        def cuerpo():
            # aquí todo va en 8.8
            txn_apunta_glifo()
            txn_cuerpo()
            geo_corre('glifo_q8')
            ts8, fs8, th8 = [txn_par('dj_q%d' % k) for k in range(3)]
            for k, par in enumerate((ts8, fs8, th8)):
                geo_saca('OP%dS' % k, par[0])
                geo_saca('OP%dM' % k, par[1])
            for i, par in enumerate(TM_PAIRS):
                geo_saca('NW%dS' % i, par[0])
                geo_saca('NW%dM' % i, par[1])
            # C = CTM * S, S = [SCALEX, 0, 0, -SCALEY, 0, YFLIP]
            ca_s, ca_m = txn_par('dj_ca')
            sm_scale_unsigned(CTM_A_S, CTM_A_M, SCALEX, ca_s, ca_m)
            cb0_s, cb0_m = txn_par('dj_cb0')
            sm_scale_unsigned(CTM_B_S, CTM_B_M, SCALEY, cb0_s, cb0_m)
            cb_s, cb_m = txn_par('dj_cb')
            sm_neg(cb0_s, cb0_m, cb_s, cb_m)
            cc_s, cc_m = txn_par('dj_cc')
            sm_scale_unsigned(CTM_C_S, CTM_C_M, SCALEX, cc_s, cc_m)
            cd0_s, cd0_m = txn_par('dj_cd0')
            sm_scale_unsigned(CTM_D_S, CTM_D_M, SCALEY, cd0_s, cd0_m)
            cd_s, cd_m = txn_par('dj_cd')
            sm_neg(cd0_s, cd0_m, cd_s, cd_m)
            ce_s, ce_m = txn_par('dj_ce')
            sm_scale_unsigned(CTM_E_S, CTM_E_M, SCALEX, ce_s, ce_m)
            cf0_s, cf0_m = txn_par('dj_cf0')
            sm_scale_unsigned(CTM_F_S, CTM_F_M, SCALEY, cf0_s, cf0_m)
            cf1_s, cf1_m = txn_par('dj_cf1')
            sm_neg(cf0_s, cf0_m, cf1_s, cf1_m)
            cf_s, cf_m = txn_add_par((cf1_s, cf1_m), (TX_Z0, YFLIP_M),
                                     'dj_cf')
            Cmat = [(ca_s, ca_m), (cb_s, cb_m), (cc_s, cc_m),
                    (cd_s, cd_m), (ce_s, ce_m), (cf_s, cf_m)]

            # Tloc = [FS*TH/10, 0, 0, FS/10, 0, TS]
            sx = txn_mul_par((fs8[0], fs8[1]), (th8[0], th8[1]),
                             'dj_sx0')
            sxm = txn_par('dj_sxm')
            b.clear(sxm[0])
            b.copy(sx[0], sxm[0], SCRATCH)
            txn_div_mag_peq(sx[1], DIEZ, sxm[1])
            sy = txn_par('dj_sy')
            b.clear(sy[0])
            b.copy(fs8[0], sy[0], SCRATCH)
            txn_div_mag_peq(fs8[1], DIEZ, sy[1])
            # Translacion de Tloc (por defecto 0, TS); la fuente embebida la
            # sustituye por el origen del bbox normalizado (mil-esimas).
            lex = txn_par('dj_lex')
            ley = txn_par('dj_ley')
            b.clear(lex[0]); b.clear(lex[1])
            b.clear(ley[0]); b.clear(ley[1])
            b.copy(ts8[0], ley[0], SCRATCH)
            b.copy(ts8[1], ley[1], SCRATCH)
            # --- override de caja para fuentes PDF embebidas ---
            fbox = tmp('tnj_fbox')
            fbox_t = tmp('tnj_fbox_t')
            b.is_nonzero(FR_ACTIVA, fbox, fbox_t, SCRATCH)

            def caja_embebida():
                # ancho/alto del bbox en fraccion de em Q8.8 (mil-esimas/1000)
                ws, wm = txn_par('bx_ws')
                hs, hm = txn_par('bx_hs')
                sm_sub(FR_X1_S, FR_X1_M, FR_X0_S, FR_X0_M, ws, wm)
                sm_sub(FR_Y1_S, FR_Y1_M, FR_Y0_S, FR_Y0_M, hs, hm)
                wem_m = tmp('bx_wem')
                hem_m = tmp('bx_hem')
                txn_div_mag_peq(wm, P1K, wem_m)
                txn_div_mag_peq(hm, P1K, hem_m)
                # tamano en espacio de texto: em * FS (* TH en x)
                wtx = txn_mul_par((ws, wem_m), (sx[0], sx[1]), 'bx_wtx')
                htx = txn_mul_par((hs, hem_m), (fs8[0], fs8[1]), 'bx_htx')
                wlin_m = tmp('bx_wlin')
                hlin_m = tmp('bx_hlin')
                txn_div_mag_peq(wtx[1], TX_CT8, wlin_m)
                txn_div_mag_peq(htx[1], TX_CT8, hlin_m)
                # formulas de Tloc: lineal por celda 8x8
                tx_copy_sm(sxm[0], sxm[1], wtx[0], wlin_m)
                tx_copy_sm(sy[0], sy[1], htx[0], hlin_m)
                # traslacion e = x0_em * FS*TH ; f = y0_em * FS + TS
                x0em_m = tmp('bx_x0em')
                y0em_m = tmp('bx_y0em')
                txn_div_mag_peq(FR_X0_M, P1K, x0em_m)
                txn_div_mag_peq(FR_Y0_M, P1K, y0em_m)
                ex = txn_mul_par((FR_X0_S, x0em_m), (sx[0], sx[1]),
                                 'bx_ex')
                fy = txn_mul_par((FR_Y0_S, y0em_m),
                                 (fs8[0], fs8[1]), 'bx_fy')
                ts_ex = txn_add_par(fy, (ts8[0], ts8[1]), 'bx_fs')
                tx_copy_sm(lex[0], lex[1], ex[0], ex[1])
                tx_copy_sm(ley[0], ley[1], ts_ex[0], ts_ex[1])

            b.if_(fbox, caja_embebida)
            Tloc = [sxm, (TX_Z0, TX_Z1), (TX_Z0, TX_Z1), sy, lex, ley]
            T = txn_mat_mul(Tloc, TM_PAIRS, 'tnj_t')
            M = txn_mat_mul(T, Cmat, 'tnj_m')

            # min x = e + min(0,8a)+min(0,8c); min y = f+min(0,8b)+min(0,8d)
            def mul8(pair, tag):
                s, m = txn_par(tag)
                # copy suma: sin limpiar, el signo menos se perdía en cuanto
                # había un segundo glifo, y la letra caía una línea
                b.clear(s)
                b.copy(pair[0], s, SCRATCH)
                b.clear(m)
                mul_loop(pair[1], TX_CT8, m)
                return s, m

            def minima(base_pair, term_a, term_b, tag):
                out = base_pair
                for ii, term in enumerate((term_a, term_b)):
                    # si el signo de term es 1, sumar term (negativo)
                    cond = tmp('tnj_sg_%s_%d' % (tag, ii))
                    b.clear(cond)
                    b.copy(term[0], cond, SCRATCH)
                    nxt = txn_add_par(out, term, '%s_add%d' % (tag, ii))
                    b.if_(cond, lambda nxt=nxt: txn_copy_par(out, nxt))
                return out

            a8 = mul8(M[0], 'tnj_a8')
            b8 = mul8(M[1], 'tnj_b8')
            c8 = mul8(M[2], 'tnj_c8')
            d8 = mul8(M[3], 'tnj_d8')
            xmin = minima((M[4][0], M[4][1]), a8, c8, 'xj')
            ymin = minima((M[5][0], M[5][1]), b8, d8, 'yj')

            # cw_full = |a|+|c| en celdas fijas; ch_full = |b|+|d|
            cwm = tmp('tnj_cwm')
            b.clear(cwm)
            b.copy(M[0][1], cwm, SCRATCH)
            b.copy(M[2][1], cwm, SCRATCH)
            chm = tmp('tnj_chm')
            b.clear(chm)
            b.copy(M[1][1], chm, SCRATCH)
            b.copy(M[3][1], chm, SCRATCH)

            cw = tmp('tnj_cw')
            ch = tmp('tnj_ch')
            txn_fixed_a_int_redondeado(cwm, TX_Z0, cw)
            txn_fixed_a_int_redondeado(chm, TX_Z0, ch)
            fz = tmp('tnj_fz')
            b.is_zero(cw, fz, t0, SCRATCH)

            def cw1():
                b.set(cw, 1)
            b.if_(fz, cw1)
            b.is_zero(ch, fz, t0, SCRATCH)

            def ch1():
                b.set(ch, 1)
            b.if_(fz, ch1)

            ox = tmp('tnj_ox')
            oy = tmp('tnj_oy')
            txn_biased(xmin[0], xmin[1], ox)
            txn_biased(ymin[0], ymin[1], oy)
            b.set(CAM_FB_USED, 1)
            # Modos de render de texto (Tr): 0/2/3/4/6/7 usan relleno;
            # 1/5 (solo trazo) usan el color de trazo actual en la paleta.
            # 2/4/6 se aproximan como relleno (sin contorno vectorial).
            ccol = GX_TX_BASE + 2
            fst = GX_TX_BASE + 3
            fst1 = GX_TX_BASE + 4
            fst2 = GX_TX_BASE + 5
            fnof = GX_TX_BASE + 6
            b.clear(ccol); b.clear(fst)
            b.eq_char(TX_TR, 1, fst1, t0, t1)
            b.eq_char(TX_TR, 5, fst2, t0, t1)
            b.clear(t0)
            b.or_(fst1, fst2, fst, t0)
            def elige_trazo():
                txn_color_a_paleta(TR, TG, TB, ccol)
            def elige_relleno():
                b.clear(ccol)
                b.copy(TX_CIND, ccol, SCRATCH)
            b.clear(t0)
            b.not_(fst, fnof, t0)
            b.if_(fst, elige_trazo)
            b.if_(fnof, elige_relleno)
            pin_corre('vuelca')
            pintor.emitir_con_pagina(
                b, P_WORK, P_ROWS, ox, oy, cw, ch, ccol,
                TXA_IDX, TXA_VAL, TXA_TMP, Wpx, Hpx,
                P_COND, P_SEL1, P_SEL2)

        b.eq_char(FR_TIPO, _fuentes_rt.TIPO_TYPE3, T3_COND0, T3_T0, T3_T1)
        b.not_(T3_COND0, T3_COND1, T3_T2)

        def cuerpo_elige():
            def guarda_tm_codigo():
                txn_apunta_glifo()
                b.clear(T3_GLYPH_CODE)
                b.copy(TX_STR_BYTE, T3_GLYPH_CODE, SCRATCH)
            def rama_t3():
                guarda_tm_codigo()
                b.set(T3_GEN_PEND, 1)
                b.set(TX_SHOW_PAUSA, 1)
            b.if_(T3_COND0, rama_t3)
            def no_t3():
                # incrustada o de reserva, con contornos
                b.clear(T3_COND3)
                b.copy(_FU_L['FU_LISTA'], T3_COND3, SCRATCH)
                b.not_(T3_COND3, T3_COND4, T3_T0)
                def rama_out():
                    guarda_tm_codigo()
                    # en las Type0 el glifo sale del CID, no del código
                    b.clear(T3_COND0)
                    b.copy(FR_CODE2, T3_COND0, SCRATCH)
                    b.if_(T3_COND0, lambda: (
                        b.clear(T3_GLYPH_CODE),
                        b.copy(texto_rt._a('CID'), T3_GLYPH_CODE, SCRATCH)))
                    b.clear(TX_SHOW_DEPTH)
                    b.copy(F_DEPTH, TX_SHOW_DEPTH, SCRATCH)
                    b.set(T3_OUT_PEND, 1)
                    b.set(TX_SHOW_PAUSA, 1)
                b.if_(T3_COND3, rama_out)
                b.if_(T3_COND4, cuerpo)
            b.if_(T3_COND1, no_t3)

        b.if_(fdraw2, cuerpo_elige)

    def txn_avanzar_codigo():
        """Avanza Tm: horizontal (w0*FS+TC+TW*esp)*TH o vertical
        (0, w1y*FS+TC+TW*esp) con WMode 1."""
        fv = tmp('av_fvert')
        t0 = tmp('av_t0')
        b.is_nonzero(texto_rt._a('VERTICAL'), fv, t0, SCRATCH)
        fh = tmp('av_fhoriz')
        b.not_(fv, fh, t0)

        def avance_comun():
            txn_escalas()
            geo_pon('NW2S', TX_TC_S)
            geo_pon('NW2M', TX_TC_M)
            b.clear(geo('NW3S'))
            b.clear(geo('NW3M'))
            # Tw solo con el espacio de un byte
            fesp = tmp('av_fesp')
            b.is_nonzero(texto_rt._a('IS_SPACE'), fesp, tmp('av_t1'), SCRATCH)
            b.if_(fesp, lambda: (geo_pon('NW3S', TX_TW_S),
                                 geo_pon('NW3M', TX_TW_M)))

        def horizontal():
            avance_comun()
            # el ancho fino, o el de 1/256 de em si no se sabe
            geo_pon('U', _FU_L['AV_FINO'])
            geo_pon('V', TX_W0_M)
            geo_pon('XS', TX_W0_S)
            geo_corre('texto_avanza')

        def vertical():
            avance_comun()
            geo_pon('YS', texto_rt._a('W1Y_TS'))
            geo_pon('YM', texto_rt._a('W1Y_TM'))
            geo_corre('texto_baja')

        b.if_(fh, horizontal)
        b.if_(fv, vertical)

    def txn_mostrar_codigo():
        """Consume un byte de cadena y, si completa codigo, lo muestra.

        El CMap/encoding runtime (texto_runtime.alimentar_byte) segmenta
        codigos de 1/2/4 bytes o de longitud variable segun los codespace
        ranges y escribe el codigo completo en TX_STR_BYTE; los bytes que
        aun no completan un codigo no dibujan ni avanzan.
        """
        f_show = tmp('tmc_show')
        b.set(f_show, 1)
        texto_rt.alimentar_byte(TX_STR_BYTE, f_show)

        def mostrar():
            txn_cargar_glifo()
            txn_dibujar()
            txn_avanzar_codigo()
            # Si Type3 dejo un pseudo-Form pendiente, guardar el estado del
            # texto exterior (ya avanzado) para restaurarlo al cerrar el Form.
            b.clear(T3_COND0)
            b.is_nonzero(T3_GEN_PEND, T3_COND0, T3_COND1, SCRATCH)
            def guarda():
                p_if(T3_FORM_ACTIVO, t3_aparta)
                b.clear(T3_FORM_ACTIVO)
                b.set(T3_FORM_ACTIVO, 1)
                t3_guardar_estado()
            b.if_(T3_COND0, guarda)

        b.if_(f_show, mostrar)

    def txn_emitir_byte():
        """Cada byte producido por el parser de cadenas: si está en texto y
        fuera de array TJ, se guarda en SBUF; dentro de array TJ se muestra
        ya (el kerning de los números del array se aplica al leerlos)."""
        fin = tmp('te_fin')
        t0 = tmp('te_t0')
        b.is_nonzero(TX_IN_TEXT, fin, t0, SCRATCH)

        def en_texto():
            farr = tmp('te_farr')
            fnoarr = tmp('te_fnoarr')
            b.is_nonzero(TX_IN_ARRAY, farr, t0, SCRATCH)
            b.not_(farr, fnoarr, t0)

            def en_array():
                txn_mostrar_codigo()
            b.if_(farr, en_array)

            def buffer():
                hay = tmp('te_hay')
                b.clear(TXA_SIDX)
                b.copy(TX_SLEN, TXA_SIDX, SCRATCH)
                b.copy(T3_SBUF, TXA_SIDX, SCRATCH)
                fx_lt(TXA_SIDX, TX_CBUF, hay)

                def guarda():
                    b.clear(TXA_SVAL)
                    b.copy(TX_STR_BYTE, TXA_SVAL, SCRATCH)
                    texto.escribir_celda(b, SBUF_LOG, TXA_SIDX, TXA_SVAL,
                                         TXA_TMP)
                    b.add(TX_SLEN, 1)
                b.if_(hay, guarda)
            b.if_(fnoarr, buffer)

        b.if_(fin, en_texto)

    def txn_iniciar_string():
        b.clear(TX_SHOW_IDX)
        b.clear(TX_SHOW_PEND)
        b.clear(TX_SHOW_PAUSA)
        b.clear(TX_SHOW_ACT)
        texto_rt.reiniciar_codigo()

    def txn_flush_string():
        """Muestra la cadena pendiente en SBUF; se pausa si un glifo Type3
        empuja un pseudo-Form (TX_SHOW_PAUSA) para que el bucle principal
        ejecute su CharProc y luego reanude por TX_SHOW_IDX."""
        texto_rt.reiniciar_codigo()
        b.clear(TX_SHOW_ACT)
        fx_lt(TX_SHOW_IDX, TX_SLEN, T3_T6)
        def arranca():
            b.set(TX_SHOW_ACT, 1)
        b.if_(T3_T6, arranca)

        def paso():
            b.clear(TXA_SIDX)
            b.copy(TX_SHOW_IDX, TXA_SIDX, SCRATCH)
            b.copy(T3_SBUF, TXA_SIDX, SCRATCH)
            texto.leer_celda(b, SBUF_LOG, TXA_SIDX, TXA_SVAL, TXA_TMP)
            b.clear(TX_STR_BYTE)
            b.copy(TXA_SVAL, TX_STR_BYTE, SCRATCH)
            b.add(TX_SHOW_IDX, 1)
            txn_mostrar_codigo()
            # pausa por Type3
            b.clear(T3_T6)
            b.is_nonzero(TX_SHOW_PAUSA, T3_T6, T3_T7, SCRATCH)
            def pausa():
                b.clear(TX_SHOW_PAUSA)
                b.clear(T3_T7)
                fx_lt(TX_SHOW_IDX, TX_SLEN, T3_T7)
                def mas():
                    b.set(TX_SHOW_PEND, 1)
                b.if_(T3_T7, mas)
                b.clear(TX_SHOW_ACT)
            b.if_(T3_T6, pausa)
            # si sigue activo, recalcular si quedan codigos
            b.clear(T3_T6)
            b.is_nonzero(TX_SHOW_ACT, T3_T6, T3_T7, SCRATCH)
            def reeval():
                b.clear(T3_T5)
                fx_lt(TX_SHOW_IDX, TX_SLEN, T3_T5)
                b.clear(TX_SHOW_ACT)
                b.clear(T3_T6)
                b.copy(T3_T5, T3_T6, SCRATCH)
                b.if_(T3_T6, lambda: b.set(TX_SHOW_ACT, 1))
            b.if_(T3_T6, reeval)
        b.while_(TX_SHOW_ACT, paso)
        # si no queda nada pendiente, vaciar la cadena
        b.clear(T3_T6)
        b.is_nonzero(TX_SHOW_PEND, T3_T6, T3_T7, SCRATCH)
        def pendiente():
            pass
        b.clear(T3_T6)
        b.is_nonzero(TX_SHOW_PEND, T3_T6, T3_T7, SCRATCH)
        # cond negada:
        b.clear(T3_T7)
        b.not_(T3_T6, T3_T7, T3_T4)
        def limpia():
            b.clear(TX_SLEN)
            b.clear(TX_SHOW_IDX)
            b.clear(TX_SHOW_PAUSA)
        b.if_(T3_T7, limpia)

    def txn_flush_inicio():
        txn_iniciar_string()
        txn_flush_string()

    def txn_aplicar_kerning():
        """TJ: número (milésimas de em) -> tx = -adj/1000*FS*TH."""
        txn_escalas()
        fv = tmp('aj_fvert')
        fh = tmp('aj_fhoriz')
        b.is_nonzero(texto_rt._a('VERTICAL'), fv, tmp('aj_t'), SCRATCH)
        b.not_(fv, fh, tmp('aj_t'))
        b.if_(fv, lambda: geo_corre('ajusta_vertical'))
        b.if_(fh, lambda: geo_corre('texto_ajusta'))

    # Con /TK, que es lo normal, las letras de un BT..ET no se mezclan entre sí:
    # ver relevo.py.  TKF = a qué profundidad empezó el objeto; los textos de
    # dentro de una Type3 son parte de él.
    TKF = ptmp('tk_f')

    def texto_suyo():
        """Una celda a 1 si se está donde empezó el objeto"""
        f, si = ptmp('tk_mismo'), ptmp('tk_si')
        b.clear(f)
        b.copy(F_DEPTH, f, SCRATCH)
        b.sub_cell(f, TKF, PT)
        b.is_zero(f, si, PT, SCRATCH)
        return si

    def translucido():
        """Una celda que no es cero si algo de lo que se pinte ahora lo sería"""
        t = ptmp('tk_t')
        b.clear(t)
        b.set(t, 510)
        for c in (CA_FILL, CA_STROKE):
            b.sub_cell(t, c, PT)
        for c in (BLEND_ID, SMASK_ID):
            b.copy(c, t, SCRATCH)
        return t

    def texto_aprende():
        """Ha habido un `gs`: si era el que no se conocía, ya se sabe"""
        b.sub(pin('TKP'), 1)
        si, no = ptmp('tk_era'), ptmp('tk_opaco')
        b.is_zero(pin('TKP'), si, PT, SCRATCH)
        t = translucido()
        b.is_zero(t, no, PT, SCRATCH)
        p_if(t, lambda: b.clear(pin('TKP')))
        b.if_(no, lambda: b.if_(si, lambda: pin_corre('tk_aprende')))

    def PIN_mezcla_k(n):
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(lambda: PIN.e.pon(n, getattr(PIN.e, n) * (1 << 32))))

    def texto_empieza():
        dentro, fuera = ptmp('tk_dentro'), ptmp('tk_fuera')
        b.clear(dentro)
        p_if(pin('TKN'), lambda: fx_lt(TKF, F_DEPTH, dentro))
        b.is_zero(dentro, fuera, PT, SCRATCH)

        def otro():
            pin_corre('tk_acaba')
            no = ptmp('tk_no')
            t = translucido()
            b.is_zero(t, no, PT, SCRATCH)

            def mira():
                pin_pon('TKI', P_POS)
                pin_pon('TKJ', C_REM)
                trozo, form = ptmp('tk_trozo'), ptmp('tk_form')
                pin_pon('TKK', F_CUR_RES)
                PIN_mezcla_k('TKK')
                b.copy(F_CUR_OBJ, pin('TKK'), SCRATCH)
                b.is_nonzero(pars.c['CS_TROZO'], trozo, PT, SCRATCH)
                b.is_zero(pars.c['CS_TROZO'], form, PT, SCRATCH)
                b.if_(trozo, lambda: PIN_suma_k('TKI', _pin_indice(
                    _pp.CONT_STREAM_LOG)))
                b.if_(form, lambda: (
                    b.copy(F_CUR_OFF, pin('TKI'), SCRATCH),
                    PIN_suma_k('TKI', _pin_indice(FORM_CONTENT_BASE))))
                pin_corre('tk_mira')
                b.copy(pin('TKW'), t, SCRATCH)
            b.if_(no, mira)
            _copy_r(TKF, F_DEPTH)
            p_if(t, lambda: pin_corre('tk_empieza'))
        b.if_(fuera, lambda: b.if_(vale_tk(), otro))

    def vale_tk():
        si = ptmp('tk_vale')
        b.is_zero(GX_TK, si, PT, SCRATCH)
        return si

    def texto_suelta():
        p_if(pin('TKN'), lambda: b.if_(texto_suyo(), lambda: pin_corre('tk_acaba')))

    def texto_letra():
        """Empieza otra letra"""
        p_if(pin('TKN'), lambda: b.if_(texto_suyo(), lambda: pin_corre('tk_letra')))

    def txn_op_bt():
        geo_corre('texto_bt')
        texto_empieza()
        b.set(TX_IN_TEXT, 1)

    def txn_op_et():
        texto_suelta()

        def recorta():
            pin_corre('recorta_texto')
            for nombre in ('RELLENA', 'PAR', 'TRAZA'):
                b.clear(pin(nombre))
            b.set(pin('RECORTA'), 1)
            b.set(pin('PEND'), 1)
        p_if(pin('TACU'), recorta)
        b.clear(TX_IN_TEXT)
        b.clear(TX_IN_ARRAY)
        b.clear(TX_SLEN)
        texto_rt.reiniciar_codigo()
        b.clear(FR_HI_PEND)

    def txn_operando(i, sc, mc):
        """El operando i (0 es el último) en 1/10^8."""
        geo_saca('OP%dS' % i, sc)
        geo_saca('OP%dM' % i, mc)

    def txn_op_tf():
        txn_operando(0, TX_FS_S, TX_FS_M)
        b.clear(TX_TFONT)
        # Resuelve la fuente real /Resources /Font /<nombre> en runtime.
        fuentes_rt.seleccionar()
        b.clear(fuentes_rt.c['FR_PIDE'])
        b.clear(FR_HI_PEND)

    def txn_fuente_pedida():
        """La de un Q, un gs o la vuelta de un CharProc, al mostrar texto."""
        def hay_texto():
            fuentes_rt.seleccionar('FR_PIDE')
            b.clear(fuentes_rt.c['FR_PIDE'])

        def mira():
            f = ptmp('fp_f')
            b.clear(f)
            b.copy(TX_SLEN, f, PT)
            b.copy(TX_STR_MODE, f, PT)
            b.if_(f, hay_texto)
        p_if(fuentes_rt.c['FR_PIDE'], mira)

    def txn_op_tz():
        geo_corre('centesimo')
        txn_operando(0, TX_TH_S, TX_TH_M)

    def txn_op_tc():
        txn_operando(0, TX_TC_S, TX_TC_M)

    def txn_op_tw():
        txn_operando(0, TX_TW_S, TX_TW_M)

    def txn_op_tl():
        txn_operando(0, TX_TL_S, TX_TL_M)

    def txn_op_ts():
        txn_operando(0, TX_TS_S, TX_TS_M)

    def txn_op_tr():
        s, m = txn_par('tr_v')
        tx_conv(0, s, m)
        fx_div_floor(m, C256, TX_TR)

    def txn_op_td(con_leading=False):
        if con_leading:
            geo_corre('interlinea')
            geo_saca('S', TX_TL_S)
            geo_saca('OP0M', TX_TL_M)
        geo_corre('texto_td')

    def txn_op_tstar():
        geo_pon('OP0S', TX_TL_S)
        geo_pon('OP0M', TX_TL_M)
        geo_corre('texto_salta')

    def txn_op_tm():
        geo_corre('texto_tm')

    def txn_op_tj():
        txn_flush_inicio()
        b.clear(FR_HI_PEND)

    def txn_op_tick():
        txn_op_tstar()
        txn_flush_inicio()
        b.clear(FR_HI_PEND)

    def txn_op_dquote():
        # " aw ac string : N1=aw (Tw), N0=ac (Tc), T* y Tj
        txn_operando(1, TX_TW_S, TX_TW_M)
        txn_operando(0, TX_TC_S, TX_TC_M)
        txn_op_tstar()
        txn_flush_inicio()
        b.clear(FR_HI_PEND)

    def txn_op_sc():
        apply_color()


    def _handle_separator_normal():
        # BI: inicia una imagen inline (se pinta al llegar a EI).
        b.eq_char(C, ord('I'), IT[16], E1, E2)
        b.eq_char(PREV, ord('B'), IT[18], E1, E2)
        b.clear(IT[17])
        b.clear(IT[19])
        b.and_(IT[16], IT[18], IT[19], IT[17])

        def inicia_bi():
            inl_iniciar()

        b.if_(IT[19], inicia_bi)
        f_bw = tmp('tx_hs_bw')
        f_bw_t = tmp('tx_hs_bwt')
        b.is_nonzero(TX_BWAIT, f_bw, tmp('tx_hs_bwt0'), SCRATCH)

        def flush_b():
            b.clear(TX_BWAIT)
            b.eq_char(C, ord('T'), f_bw_t, E1, E2)
            b.not_(f_bw_t, tmp('tx_hs_bwt1'), AN1)

            def es_bt():
                b.clear(CMD)
                b.clear(PREV)
                txn_op_bt()

            b.if_(f_bw_t, es_bt)

        b.if_(f_bw, flush_b)

        # S diferido (colisiona con SC/SCN): se pinta al siguiente byte si no
        # es el comienzo de SC/SCN.
        # SWAIT = 2: `s` diferido (colisiona con sc, scn y sh).
        def flush_s_minuscula():
            b.clear(SWAIT)
            hclear('f1', 'f2', 'f3', 'f4', 't0', 't1', 'aux0', 'sc')
            b.eq_char(C, ord('c'), HC['f1'], HC['t0'], HC['t1'])
            b.eq_char(C, ord('h'), HC['f2'], HC['t0'], HC['t1'])
            b.or_(HC['f1'], HC['f2'], HC['f3'], HC['t0'])
            b.not_(HC['f3'], HC['f4'], HC['t0'])
            b.if_(HC['f4'], lambda: b.set(CMD, 14))

        def flush_s():
            b.clear(SWAIT)
            hclear('f1', 'f2', 't0', 't1', 'aux0', 'sc')
            b.eq_char(C, ord('C'), HC['f1'], HC['t0'], HC['t1'])
            h_not(HC['f1'], HC['f2'])
            b.if_(HC['f2'], lambda: b.set(CMD, 8))
        hclear('f0', 't0', 't1')
        b.eq_char(SWAIT, 2, HC['f0'], HC['t0'], HC['t1'])
        b.if_(HC['f0'], flush_s_minuscula)
        hclear('f0', 't0')
        b.is_nonzero(SWAIT, HC['f0'], HC['t0'], SCRATCH)
        b.if_(HC['f0'], flush_s)

        # SC diferido: en "SCN" el prefijo SC no debe aplicarse dos veces.
        def flush_sc():
            b.clear(SCWAIT)
            hclear('f1', 'f2', 't0', 't1', 'aux0', 'sc')
            b.eq_char(C, ord('N'), HC['f1'], HC['t0'], HC['t1'])
            h_not(HC['f1'], HC['f2'])
            b.if_(HC['f2'], lambda: aplicar_sc(True))
        hclear('f0', 't0')
        b.is_nonzero(SCWAIT, HC['f0'], HC['t0'], SCRATCH)
        b.if_(HC['f0'], flush_sc)

        # 'c' diferido: la c de cs o cm no es la curva cubica `c`.
        def flush_cwait():
            b.clear(CWAIT)
            hclear('f1', 'f2', 'f3', 'f4', 't0', 't1', 'aux0', 'sc')
            b.eq_char(C, ord('s'), HC['f1'], HC['t0'], HC['t1'])
            b.eq_char(C, ord('m'), HC['f2'], HC['t0'], HC['t1'])
            b.or_(HC['f1'], HC['f2'], HC['f3'], HC['t0'])
            b.not_(HC['f3'], HC['f4'], HC['t0'])
            # Deja CMD=11 para que el despacho normal de este mismo byte
            # ejecute la curva (no se duplica ejecuta_cmd). El byte actual
            # no cambia CMD (tras un operador PDF solo hay espacio/delimitador).
            def curva():
                b.set(CMD, 11)
            b.if_(HC['f4'], curva)
        b.clear(HC['f0']); b.clear(HC['t0'])
        b.is_nonzero(CWAIT, HC['f0'], HC['t0'], SCRATCH)
        b.if_(HC['f0'], flush_cwait)

        # 'g' diferido: si el siguiente byte es 's' es el operador gs (no
        # debe aplicarse gris); si no, es el operador g de gris.
        def flush_g():
            b.clear(GWAIT)
            hclear('f1', 'f2', 't0', 't1', 'aux0', 'sc')
            b.eq_char(C, ord('s'), HC['f1'], HC['t0'], HC['t1'])
            h_not(HC['f1'], HC['f2'])
            b.if_(HC['f2'], lambda: apply_gray(False))
        hclear('f0', 't0')
        b.is_nonzero(GWAIT, HC['f0'], HC['t0'], SCRATCH)
        b.if_(HC['f0'], flush_g)

        b.is_nonzero(IN_NUM, G1, PLT0, SCRATCH)
        f_kern1 = tmp('tx_hs_k1')
        f_kern2 = tmp('tx_hs_k2')
        b.and_(G1, TX_IN_ARRAY, f_kern1, tmp('tx_hs_kt1'))
        b.and_(f_kern1, TX_IN_TEXT, f_kern2, tmp('tx_hs_kt2'))
        b.if_(G1, push_num)
        b.if_(f_kern2, txn_aplicar_kerning)
        b.clear(f_kern1)
        b.clear(f_kern2)
        b.clear(NEG)
        b.clear(FRAC)
        b.clear(FCNT)
        b.clear(FVAL)

        # un blanco no es ninguna orden: solo cierra lo que hubiera a medias
        f_letra = tmp('tx_hs_letra')
        b.clear(tmp('tx_hs_32'))
        b.set(tmp('tx_hs_32'), 32)
        b.lt(tmp('tx_hs_32'), C, f_letra, tmp('tx_hs_l0'), tmp('tx_hs_l1'),
             tmp('tx_hs_l2'), scratch=tmp('tx_hs_l3'))
        b.if_(f_letra, _letra_de_orden)
        f_cmd_b = tmp('tx_hs_cb')
        f_cmd_run = tmp('tx_hs_cr')
        b.eq_char(C, ord('B'), f_cmd_b, E1, E2)
        b.not_(f_cmd_b, f_cmd_run, AN1)
        b.if_(f_cmd_run, ejecuta_cmd)

    def _letra_de_orden():
        def op_par(cchar, pchar, accion):
            hclear('a', 'b', 'c', 'sc')
            b.eq_char(C, ord(cchar), HC['a'], HC['t0'], HC['t1'])
            b.eq_char(PREV, ord(pchar), HC['b'], HC['t0'], HC['t1'])
            h_and(HC['a'], HC['b'], HC['c'])
            b.if_(HC['c'], accion)

        b.eq_char(C, ord('g'), Q2, E1, E2)
        b.eq_char(PREV, ord('r'), Q3, E3, E4)
        b.and_(Q2, Q3, Q4, AN1)
        b.if_(Q4, apply_color)
        b.eq_char(C, ord('G'), Q2, E1, E2)
        b.eq_char(PREV, ord('R'), Q3, E3, E4)
        b.and_(Q2, Q3, Q4, AN1)
        b.if_(Q4, apply_stroke_color)

        b.eq_char(C, ord('g'), Q2, E1, E2)
        b.eq_char(PREV, ord('r'), Q3, E3, E4)
        b.not_(Q3, Q4, AN1)
        b.and_(Q2, Q4, Q5, AN1)
        b.if_(Q5, lambda: b.set(GWAIT, 1))
        b.eq_char(C, ord('G'), Q2, E1, E2)
        b.eq_char(PREV, ord('R'), Q3, E3, E4)
        b.not_(Q3, Q4, AN1)
        b.and_(Q2, Q4, Q5, AN1)
        b.if_(Q5, lambda: apply_gray(True))

        b.eq_char(C, ord('k'), Q1, E1, E2)
        b.if_(Q1, lambda: apply_cmyk(False))
        b.eq_char(C, ord('K'), Q1, E1, E2)
        b.if_(Q1, lambda: apply_cmyk(True))

        b.eq_char(C, ord('w'), Q1, E1, E2)
        b.eq_char(PREV, ord('T'), Q2, E3, E4)
        b.not_(Q2, Q3, AN1)
        b.and_(Q1, Q3, Q4, AN1)
        b.if_(Q4, apply_width)
        b.and_(Q1, Q2, Q5, AN1)
        b.if_(Q5, txn_op_tw)

        b.eq_char(C, ord('e'), Q5, E1, E2)
        b.eq_char(PREV, ord('r'), Q6, E3, E4)
        b.and_(Q5, Q6, Q7, AN1)
        b.if_(Q7, apply_re)

        b.clear(Q_OTRO)
        b.eq_char(C, ord('q'), Q1, E1, E2)
        b.if_(Q1, op_q)
        b.clear(Q_SEGUIDO)
        b.move(Q_OTRO, Q_SEGUIDO)
        b.eq_char(C, ord('Q'), Q1, E1, E2)
        b.if_(Q1, op_Q)
        b.eq_char(C, ord('m'), Q5, E1, E2)
        b.eq_char(PREV, ord('c'), Q6, E3, E4)
        b.and_(Q5, Q6, Q7, AN1)
        b.if_(Q7, apply_cm)

        b.eq_char(C, ord('m'), Q1, E1, E2)
        b.eq_char(PREV, ord('c'), Q2, E3, E4)
        b.not_(Q2, Q3, AN1)
        b.eq_char(PREV, ord('T'), Q6, E3, E4)
        b.not_(Q6, Q7, AN1)
        b.and_(Q3, Q7, Q5, AN1)
        b.and_(Q1, Q5, Q4, AN1)
        b.if_(Q4, lambda: b.set(CMD, 1))
        b.and_(Q1, Q6, Q5, AN1)
        b.if_(Q5, txn_op_tm)
        b.eq_char(C, ord('l'), Q1, E1, E2)
        b.if_(Q1, lambda: b.set(CMD, 2))
        # 'h' cierra subcamino salvo que sea el final de 'sh'
        b.eq_char(C, ord('h'), Q1, E1, E2)
        b.eq_char(PREV, ord('s'), Q2, E3, E4)
        b.not_(Q2, Q3, AN1)
        b.and_(Q1, Q3, Q4, AN1)
        b.if_(Q4, lambda: b.set(CMD, 3))
        # 'c' es la curva cubica `c` salvo que cierre `sc` o `Tc`.
        b.eq_char(C, ord('c'), Q1, E1, E2)
        b.eq_char(PREV, ord('s'), Q2, E3, E4)
        b.eq_char(PREV, ord('T'), Q6, E3, E4)
        b.or_(Q2, Q6, Q3, AN1)
        b.not_(Q3, Q4, AN1)
        b.and_(Q1, Q4, Q5, AN1)
        b.if_(Q5, lambda: b.set(CWAIT, 1))
        # 'y' es la curva con el segundo punto de control en el final.
        b.eq_char(C, ord('y'), Q1, E1, E2)
        b.if_(Q1, lambda: b.set(CMD, 13))
        b.eq_char(C, ord('v'), Q1, E1, E2)

        def v_op():
            # sin sus cuatro operandos no se sabe qué curva es
            hlt(CRV_NARGS, C4, HC['f0'])
            b.not_(HC['f0'], HC['f1'], HC['l1'], HC['l2'])
            b.if_(HC['f1'], lambda: b.set(CMD, 12))
            b.if_(HC['f0'], lambda: b.clear(HADNUM))

        b.if_(Q1, v_op)
        b.eq_char(C, ord('n'), Q1, E1, E2)
        b.eq_char(PREV, ord('c'), Q2, E3, E4)
        b.not_(Q2, Q3, AN1)
        b.and_(Q1, Q3, Q4, AN1)
        b.if_(Q4, lambda: b.set(CMD, 10))
        b.eq_char(C, ord('f'), Q1, E1, E2)
        b.eq_char(PREV, ord('T'), Q2, E3, E4)
        b.not_(Q2, Q3, AN1)
        b.and_(Q1, Q3, Q4, AN1)
        b.if_(Q4, lambda: b.set(FWAIT, 1))
        b.and_(Q1, Q2, Q5, AN1)
        b.if_(Q5, txn_op_tf)
        # F es el sinónimo antiguo de f
        b.eq_char(C, ord('F'), Q1, E1, E2)
        b.if_(Q1, lambda: b.set(FWAIT, 1))
        b.eq_char(C, ord('S'), Q1, E1, E2)
        b.eq_char(PREV, ord('C'), Q2, E3, E4)
        b.not_(Q2, Q3, AN1)
        b.and_(Q1, Q3, Q4, AN1)
        b.if_(Q4, lambda: b.set(SWAIT, 1))
        # `s` cierra y traza; no lo es la s final de cs, gs o Ts.
        b.eq_char(C, ord('s'), Q1, E1, E2)
        b.eq_char(PREV, ord('c'), Q2, E3, E4)
        b.eq_char(PREV, ord('g'), Q6, E3, E4)
        b.or_(Q2, Q6, Q3, AN1)
        b.eq_char(PREV, ord('T'), Q6, E3, E4)
        b.or_(Q3, Q6, Q2, AN1)
        b.not_(Q2, Q3, AN1)
        b.and_(Q1, Q3, Q4, AN1)
        b.if_(Q4, lambda: b.set(SWAIT, 2))
        b.eq_char(C, ord('B'), Q1, E1, E2)
        b.if_(Q1, lambda: b.set(CMD, 9))
        b.eq_char(C, ord('b'), Q2, E3, E4)
        b.if_(Q2, lambda: b.set(CMD, 15))
        b.eq_char(C, ord('B'), Q1, E1, E2)
        b.if_(Q1, lambda: b.set(TX_BWAIT, 1))

        b.eq_char(C, ord('T'), Q1, E1, E2)
        b.eq_char(PREV, ord('E'), Q2, E3, E4)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, txn_op_et)

        b.eq_char(C, ord('d'), Q1, E1, E2)
        b.eq_char(PREV, ord('T'), Q2, E3, E4)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, lambda: txn_op_td(False))
        # d de guiones: C=='d' y PREV!='T' (Q2 conserva PREV=='T')
        b.not_(Q2, Q4, AN1)
        b.and_(Q1, Q4, Q5, AN1)
        b.if_(Q5, aplicar_dash)
        b.eq_char(C, ord('D'), Q1, E1, E2)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, lambda: txn_op_td(True))

        b.eq_char(C, ord('j'), Q1, E1, E2)
        # Tj (PREV=='T') frente al operador de unión de trazo j (PREV!='T').
        b.eq_char(PREV, ord('T'), Q2, E3, E4)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, lambda: (b.clear(HADNUM), txn_op_tj()))
        b.not_(Q2, Q4, AN1)
        b.and_(Q1, Q4, Q5, AN1)
        b.if_(Q5, aplicar_linejoin)
        b.eq_char(C, ord('J'), Q1, E1, E2)
        b.eq_char(PREV, ord('T'), Q2, E3, E4)
        b.not_(Q2, Q3, AN1)
        b.and_(Q1, Q3, Q4, AN1)
        b.if_(Q4, apply_linecap)
        # Límite de inglete M y tolerancia de aplanado i / intención ri.
        # La M de BMC y EMC no lo es: pondría el número que hubiera en la pila.
        b.eq_char(C, ord('M'), Q1, E1, E2)
        b.eq_char(PREV, ord('B'), Q2, E3, E4)
        b.eq_char(PREV, ord('E'), Q6, E3, E4)
        b.or_(Q2, Q6, Q3, AN1)
        b.not_(Q3, Q4, AN1)
        b.and_(Q1, Q4, Q5, AN1)
        b.if_(Q5, aplicar_miterlimit)
        b.eq_char(C, ord('i'), Q1, E1, E2)
        b.eq_char(PREV, ord('r'), Q2, E3, E4)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, aplicar_intent)
        b.not_(Q2, Q4, AN1)
        b.and_(Q1, Q4, Q5, AN1)
        b.if_(Q5, aplicar_flatness)
        # ' y " : T* / fijar Tw,Tc y mostrar la cadena pendiente.
        b.eq_char(C, ord("'"), Q1, E1, E2)
        b.if_(Q1, lambda: (b.clear(HADNUM), txn_op_tick()))
        b.eq_char(C, ord('"'), Q1, E1, E2)
        b.if_(Q1, lambda: (b.clear(HADNUM), txn_op_dquote()))
        # Tc Tz TL T* Tr Ts: Q2 = el carácter anterior es T
        b.eq_char(PREV, ord('T'), Q2, E3, E4)
        b.eq_char(C, ord('c'), Q1, E1, E2)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, txn_op_tc)
        b.eq_char(C, ord('z'), Q1, E1, E2)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, txn_op_tz)
        b.eq_char(C, ord('L'), Q1, E1, E2)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, txn_op_tl)
        b.eq_char(C, ord('*'), Q1, E1, E2)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, txn_op_tstar)
        # Tr, Ts
        b.eq_char(C, ord('r'), Q1, E1, E2)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, txn_op_tr)
        b.eq_char(C, ord('s'), Q1, E1, E2)
        b.and_(Q1, Q2, Q3, AN1)
        b.if_(Q3, txn_op_ts)

        # --- operadores de color, transparencia y clips (v0.14) ---
        op_par('s', 'c', lambda: fijar_cs(False))
        op_par('S', 'C', lambda: fijar_cs(True))
        op_par('c', 's', lambda: aplicar_sc(False))
        op_par('n', 'c', lambda: aplicar_sc(False))
        op_par('C', 'S', lambda: (b.set(SCWAIT, 1)))
        op_par('N', 'C', lambda: aplicar_sc(True))
        op_par('s', 'g', aplicar_gs)
        op_par('h', 's', lambda: (
            ocg_solo_visible(ejecutar_sh),
            p_if(OCG_C['OCG_OCULTO'],
                 lambda: (b.clear(NAME_VALID), b.clear(HADNUM)))))
        op_par('*', 'W', lambda: (b.set(CLIP_PEND, 1),
                                  b.set(CLIP_PEND_EO, 1)))
        b.eq_char(C, ord('W'), Q1, E1, E2)
        b.if_(Q1, lambda: (b.set(CLIP_PEND, 1), b.clear(CLIP_PEND_EO)))

        b.eq_char(C, ord('['), Q1, E1, E2)
        def abre_array():
            b.clear(TX_SLEN)
            b.set(TX_IN_ARRAY, 1)
            texto_rt.reiniciar_codigo()
            dash_iniciar_array()
        b.if_(Q1, abre_array)
        b.eq_char(C, ord(']'), Q1, E1, E2)
        def cierra_array():
            b.clear(TX_IN_ARRAY)
            texto_rt.reiniciar_codigo()
            b.clear(FR_HI_PEND)
            dash_cerrar_array()
        b.if_(Q1, cierra_array)
        f_do_o = tmp('tx_hs_doo')
        f_do_d = tmp('tx_hs_dod')
        f_do_ok = tmp('tx_hs_dok')
        b.eq_char(C, ord('o'), f_do_o, E1, E2)
        b.eq_char(PREV, ord('D'), f_do_d, E3, E4)
        b.and_(f_do_o, f_do_d, f_do_ok, AN1)
        b.if_(f_do_ok, lambda: (b.clear(DO_PEND), b.set(DO_PEND, 1)))

    # ------------------------------------------------------------------
    # OCG/runtime: detecta BMC/BDC/EMC en el tokenizador de contenido,
    # y evalua /Properties del recurso activo.  En una capa oculta se ejecuta
    # todo menos lo que pinta (OCG_OCULTO).
    # ------------------------------------------------------------------
    _ocg_int = _ocg.IntegracionOCGBF(pars.c)
    OCG_PREV2 = OCG_C['OCG_PREV2']

    def _ocg_limpiar_operandos():
        for cc in (IN_NUM, NEG, FRAC, FCNT, FVAL, HADNUM, NAME_VALID):
            b.clear(cc)

    def _ocg_eqc(cell, ch, out, ta, tb):
        b.clear(out)
        b.clear(ta)
        b.eq_char(cell, ord(ch), out, ta, tb)

    def _ocg_eqv(cell, val, out, ta, tb):
        # `val` puede ser un resumen de 64 bits: eq_char restaría de uno en uno
        tc = tmp('ocg_eqv_tc')
        b.clear(out)
        b.clear(ta)
        b.clear(tb)
        b.clear(tc)
        b.set(tc, int(val))
        if indice.igual(b, cell, tc, out, ta, tb):
            b.clear(tc)
            return
        b.copy(cell, ta, SCRATCH)
        b.sub_cell(ta, tc, tb)
        b.is_zero(ta, out, tb, SCRATCH)
        b.clear(ta)
        b.clear(tc)

    def _ocg_dos(a, bb, out, ta):
        b.clear(ta)
        b.and_(a, bb, out, ta)

    def _ocg_accion_bmc():
        _ocg_int.emitir_bmc_bf(b)
        _ocg_limpiar_operandos()

    def _ocg_accion_emc():
        _ocg_int.emitir_emc_bf(b)
        _ocg_limpiar_operandos()

    def _ocg_accion_bdc():
        ta = tmp('ocg_bdc_ta')
        tb = tmp('ocg_bdc_tb')
        f_len = tmp('ocg_bdc_len')
        f_hash = tmp('ocg_bdc_hash')
        f_tag = tmp('ocg_bdc_tag')
        # etiqueta /OC: el nombre previo (rotado al empezar /Prop) es "OC"
        _ocg_eqv(OCG_C['OCG_PREV_LEN'], 2, f_len, ta, tb)
        _ocg_eqv(OCG_C['OCG_PREV_HASH'], cp.resumen_nombre(b'OC'),
                  f_hash, ta, tb)
        _ocg_dos(f_len, f_hash, f_tag, ta)
        b.clear(OCG_C['OCG_TAG_OC'])
        b.copy(f_tag, OCG_C['OCG_TAG_OC'], SCRATCH)
        b.clear(OCG_C['OCG_VISIBLE'])
        b.set(OCG_C['OCG_VISIBLE'], 1)

        def evaluar_prop():
            preparar_runtime_busqueda()
            pars.emitir_ocg_eval_nombre('RT_RES', 'OCG_VISIBLE')

        b.if_(f_tag, evaluar_prop)
        _ocg_int.emitir_bdc_bf(b, OCG_C['OCG_VISIBLE'],
                               es_oc=OCG_C['OCG_TAG_OC'])
        _ocg_limpiar_operandos()

    OCG_ESOP = tmp('ocg_esop')

    def ocg_detectar():
        ta = tmp('ocg_dt_a')
        tb = tmp('ocg_dt_b')
        a1 = tmp('ocg_dt_a1')
        a2 = tmp('ocg_dt_a2')
        a3 = tmp('ocg_dt_a3')
        m1 = tmp('ocg_dt_m1')
        f_bdc = tmp('ocg_dt_bdc')
        f_bmc = tmp('ocg_dt_bmc')
        f_emc = tmp('ocg_dt_emc')
        # BDC: B D C ; BMC: B M C ; EMC: E M C
        _ocg_eqc(C, 'C', a1, ta, tb)
        _ocg_eqc(PREV, 'D', a2, ta, tb)
        _ocg_dos(a1, a2, m1, ta)
        _ocg_eqc(OCG_PREV2, 'B', a3, ta, tb)
        _ocg_dos(m1, a3, f_bdc, ta)
        _ocg_eqc(C, 'C', a1, ta, tb)
        _ocg_eqc(PREV, 'M', a2, ta, tb)
        _ocg_dos(a1, a2, m1, ta)
        _ocg_eqc(OCG_PREV2, 'B', a3, ta, tb)
        _ocg_dos(m1, a3, f_bmc, ta)
        _ocg_eqc(C, 'C', a1, ta, tb)
        _ocg_eqc(PREV, 'M', a2, ta, tb)
        _ocg_dos(a1, a2, m1, ta)
        _ocg_eqc(OCG_PREV2, 'E', a3, ta, tb)
        _ocg_dos(m1, a3, f_emc, ta)
        # flag combinado para saltar el despacho normal de este byte
        b.clear(ta)
        b.or_(f_bdc, f_bmc, a1, ta)
        b.clear(ta)
        b.or_(a1, f_emc, OCG_ESOP, ta)
        b.if_(f_bdc, _ocg_accion_bdc)
        b.if_(f_bmc, _ocg_accion_bmc)
        b.if_(f_emc, _ocg_accion_emc)

    def handle_separator():
        procesar_nombre_contenido()
        ocg_detectar()
        f_noop = tmp('ocg_hs_noop')
        th = tmp('ocg_hs_th')
        b.clear(f_noop)
        b.clear(th)
        b.not_(OCG_ESOP, f_noop, th)
        b.if_(f_noop, _handle_separator_normal)

    def handle_nondigit():
        b.eq_char(C, ord('/'), Q1, E1, E2)
        def nueva_barra():
            pars.emitir_nombre_reset()
        b.if_(Q1, nueva_barra)
        b.eq_char(C, ord('.'), G1, PLT0, PLT1)
        b.eq_char(C, ord('-'), G2, PLT0, PLT1)
        b.eq_char(C, ord('('), G3, PLT0, PLT1)
        b.eq_char(C, ord('<'), G4, PLT0, PLT1)
        b.or_(G1, G2, G5, PLT4)
        b.or_(G5, G3, G6, PLT4)
        b.or_(G6, G4, G5, PLT4)
        b.not_(G5, G7, PLT0)
        # número de un TJ pegado a la cadena que le sigue: «(A)-250(B)»
        f_peg = tmp('hn_peg')
        f_pt = [tmp('hn_peg%d' % i) for i in range(4)]
        b.or_(G3, G4, f_pt[0], f_pt[3])
        b.is_nonzero(IN_NUM, f_pt[1], f_pt[3], SCRATCH)
        b.and_(f_pt[0], f_pt[1], f_pt[2], f_pt[3])
        b.and_(TX_IN_ARRAY, TX_IN_TEXT, f_pt[0], f_pt[3])
        b.and_(f_pt[0], f_pt[2], f_peg, f_pt[3])
        b.if_(G1, handle_dot)
        b.if_(G2, handle_minus)
        b.if_(G3, tx_iniciar_cadena)
        b.if_(G4, tx_iniciar_hex)
        b.if_(f_peg, txn_aplicar_kerning)
        f_sl = tmp('hn_sl')
        f_no_sl = tmp('hn_nosl')
        f_sl_t = tmp('hn_slt')
        f_sep = tmp('hn_sep')
        b.eq_char(C, ord('/'), f_sl, E1, E2)
        b.clear(f_sl_t)
        b.not_(f_sl, f_no_sl, f_sl_t)
        b.if_(f_sl, rt_iniciar_nombre)
        b.clear(f_sl_t)
        b.and_(G7, f_no_sl, f_sep, f_sl_t)
        b.if_(f_sep, handle_separator)
        b.clear(G5)
        b.clear(G6)
        b.clear(G7)

    PATRON = b'endstream'

    def step_dfa():
        b.clear(DF_S)
        b.copy(END, DF_S, SCRATCH)
        for s in range(len(PATRON)):
            b.eq_char(DF_S, s, F1, E1, E2)

            def rama(s=s):
                b.eq_char(C, PATRON[s], F2, E3, E4)
                b.is_zero(F2, DF_T2, E3, E4)
                b.if_(F2, lambda: b.set(END, s + 1))

                def retrocede():
                    b.eq_char(C, ord('e'), F3, E1, E2)
                    b.clear(END)
                    b.if_(F3, lambda: b.set(END, 1))

                b.if_(DF_T2, retrocede)

            b.if_(F1, rama)

    def _handle_content_base():
        # Type3 CharProc: los digitos '0'/'1' de los operadores d0/d1 no son
        # operandos numericos; se neutralizan como espacio.
        b.eq_char(PREV, ord('d'), T3_COND0, T3_T0, T3_T1)
        b.clear(T3_COND1)
        b.is_nonzero(T3_FORM_ACTIVO, T3_COND1, T3_T0, SCRATCH)
        b.eq_char(C, 48, PLT0, T3_T0, T3_T1)
        b.eq_char(C, 49, PLT1, T3_T0, T3_T1)
        b.or_(PLT0, PLT1, PLT2, T3_T0)
        b.and_(T3_COND0, T3_COND1, PLT3, T3_T0)
        b.and_(PLT3, PLT2, PLT4, T3_T0)
        def _t3_ignora_d():
            b.set(C, 32)
        b.if_(PLT4, _t3_ignora_d)
        b.lt(C, C48, G7, PLT0, PLT1, PLT2, scratch=PLT3)
        b.not_(G7, G8, PLT4)
        b.lt(C, C58, G7, PLT0, PLT1, PLT2, scratch=PLT3)
        b.and_(G8, G7, ISDIG, PLT4)
        b.clear(D)
        b.not_(ISDIG, NOTDIG, LC4)
        ffw = ptmp('hc_fw')
        p_isnz(FWAIT, ffw)

        def procesa_fwait():
            fst = ptmp('hc_fst')
            fnst = ptmp('hc_fnst')
            b.eq_char(C, ord('*'), fst, PT, PT2)
            p_not(fst, fnst)

            def era_estrella():
                b.set(CMD, 7)
                b.clear(FWAIT)

            def era_normal():
                b.set(CMD, 6)
                b.clear(FWAIT)

            b.if_(fst, era_estrella)
            b.if_(fnst, era_normal)

        DELIMS_NOMBRE = (0, 9, 10, 12, 13, 32, 47, 91, 93, 40, 41, 60, 62,
                         37)

        def rama_normal():
            # v0.14: actualizar el nombre PDF /... si hay captura activa.
            b.clear(pars.c['FORM_C'])
            b.copy(C, pars.c['FORM_C'], SCRATCH)
            pars.emitir_nombre_byte('FORM_C')
            # --- modo nombre /Nombre: hash polinomico mod 251 (color_pdf)
            #     para cs/CS/gs/scn; la supresion de operadores dentro del
            #     nombre ya la hace I_NAMING en el tokenizador actual. ---
            for n in ('a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 't0', 't1',
                      't2', 't3', 'i', 'f0', 'sc'):
                b.clear(HC[n])
            b.is_nonzero(NAME_MODE, HC['a'], HC['t0'], SCRATCH)
            h_char_in(C, DELIMS_NOMBRE, HC['b'])
            b.eq_char(C, ord('/'), HC['c'], HC['t0'], HC['t1'])
            h_not(HC['b'], HC['d'])
            h_and(HC['a'], HC['d'], HC['e'])

            def acumula_nombre():
                hclear('t1', 't2', 't3', 'i', 'f0', 'sc')
                hcopy(HC['aux0'], C)
                cp.emitir_hash_paso(b, HC['aux0'], NAME_HASH, HC['t1'],
                                    HC['t2'], HC['t3'], HC['i'], HC['c251'],
                                    HC['f0'])
                b.add(NAME_LEN, 1)

            b.if_(HC['e'], acumula_nombre)
            h_and(HC['a'], HC['b'], HC['e'])

            def termina_nombre():
                b.clear(NAME_MODE)
                # el del analizador ya tiene resueltos los #xx
                for d, o in ((NAME_HASH, 'NAME_HASH'), (NAME_LEN, 'NAME_LEN')):
                    b.clear(d)
                    b.copy(pars.c[o], d, SCRATCH)
                b.clear(HC['g'])
                b.is_nonzero(NAME_LEN, HC['g'], HC['t0'], SCRATCH)
                def marca():
                    b.set(NAME_VALID, 1)
                b.if_(HC['g'], marca)

            b.if_(HC['e'], termina_nombre)
            h_not(HC['a'], HC['d'])
            h_and(HC['d'], HC['c'], HC['e'])

            def empieza_nombre():
                # OCG: rotar el nombre anterior a OCG_PREV_* para reconocer
                # la etiqueta /OC de un BDC (/OC /Propiedad BDC).
                b.clear(pars.c['OCG_PREV_LEN'])
                b.copy(pars.c['NAME_LEN'], pars.c['OCG_PREV_LEN'], SCRATCH)
                b.clear(pars.c['OCG_PREV_HASH'])
                b.copy(pars.c['NAME_HASH'], pars.c['OCG_PREV_HASH'], SCRATCH)
                b.set(NAME_MODE, 1)
                b.clear(NAME_HASH)
                b.clear(NAME_LEN)
                b.clear(NAME_VALID)

            b.if_(HC['e'], empieza_nombre)
            p_if(ffw, procesa_fwait)
            fn_nom = tmp('hc_nom')
            fn_nom_t = tmp('hc_nom_t')
            fn_no = tmp('hc_non')
            fn_no_t = tmp('hc_non_t')
            b.clear(fn_nom_t)
            b.clear(fn_no_t)
            b.is_nonzero(ic('I_NAMING'), fn_nom, fn_nom_t, SCRATCH)
            b.is_zero(ic('I_NAMING'), fn_no, fn_no_t, SCRATCH)
            b.if_(fn_nom, procesar_nombre_contenido)

            def normal_tokens():
                def es_digito():
                    b.copy(C, D, SCRATCH)
                    b.sub(D, 48)
                    handle_digit()

                b.if_(ISDIG, es_digito)
                b.if_(NOTDIG, handle_nondigit)

            b.if_(fn_no, normal_tokens)

        f_normal = tmp('tx_hc_norm')
        f_string = tmp('tx_hc_str')
        f_emite = tmp('tx_hc_emit')
        b.is_zero(TX_STR_MODE, f_normal, tmp('tx_hc_t'), SCRATCH)
        b.is_nonzero(TX_STR_MODE, f_string, tmp('tx_hc_t2'), SCRATCH)
        b.if_(f_normal, rama_normal)
        b.if_(f_string, tx_procesar_string)
        b.is_nonzero(TX_EMITIR, f_emite, tmp('tx_hc_t3'), SCRATCH)

        def emite():
            txn_emitir_byte()
            b.clear(TX_EMITIR)
            b.clear(f_emite)

            def otra_vez():
                tx_procesar_literal()
                b.is_nonzero(TX_EMITIR, f_emite, tmp('tx_hc_t3'), SCRATCH)
            b.if_(tmp('tx_repite'), otra_vez)
        b.while_(f_emite, emite)
        step_dfa()
        b.clear(OCG_PREV2)
        b.copy(PREV, OCG_PREV2, SCRATCH)
        b.clear(PREV)
        b.copy(C, PREV, SCRATCH)

    PAT_MEDIA = b'/MediaBox'

    def _handle_content_normal():
        """Lexer BF de contenido con comentarios `%` hasta CR/LF."""
        b_ = b
        f_en = ptmp('hc_cmt_en')
        p_isnz(TX_CMT, f_en)

        def consume():
            c1 = ptmp('hc_cmt_1')
            c2 = ptmp('hc_cmt_2')
            c3 = ptmp('hc_cmt_3')
            b_.eq_char(C, 10, c1, PT, PT2)
            b_.eq_char(C, 13, c2, PT, PT2)
            p_or(c1, c2, c3)
            def termina():
                b_.clear(TX_CMT)
                b_.set(C, 32)
            b_.if_(c3, termina)
            b_.set(PREV, 32)
            b_.clear(OCG_PREV2)
            b_.set(OCG_PREV2, 32)

        b_.if_(f_en, consume)
        f_no_cmt = ptmp('hc_cmt_no')
        b_.is_zero(TX_CMT, f_no_cmt, ptmp('hc_cmt_t0'), SCRATCH)

        def quizas_pct():
            f_str = ptmp('hc_cmt_str')
            b_.is_zero(TX_STR_MODE, f_str, ptmp('hc_cmt_t1'), SCRATCH)
            def mira():
                f_pct = ptmp('hc_cmt_pct')
                b_.eq_char(C, ord('%'), f_pct, PT, PT2)
                def marca():
                    b_.set(TX_CMT, 1)
                    b_.set(PREV, 32)
                    b_.clear(OCG_PREV2)
                    b_.set(OCG_PREV2, 32)
                b_.if_(f_pct, marca)
            b_.if_(f_str, mira)

        b_.if_(f_no_cmt, quizas_pct)
        f_ok = ptmp('hc_cmt_ok')
        b_.is_zero(TX_CMT, f_ok, ptmp('hc_cmt_t2'), SCRATCH)
        def normal():
            _handle_content_base()
        b_.if_(f_ok, normal)

    def handle_content():
        """Despacha al sublexer inline BI/ID/EI mientras esté activo."""
        # INL_WAS = (INL_ST != 0) al entrar con este byte.
        b.clear(IT[18])
        b.is_nonzero(INL_ST, IT[16], IT[18], SCRATCH)
        b.clear(INL_WAS)
        b.copy(IT[16], INL_WAS, SCRATCH)
        # si estaba activo: solo inline_step() (aunque termine en este byte)
        b.clear(IT[16])
        b.copy(INL_WAS, IT[16], SCRATCH)
        b.if_(IT[16], inline_step)
        # si no estaba activo: lexer normal
        b.clear(IT[18])
        b.not_(INL_WAS, IT[17], IT[18], SCRATCH)
        b.if_(IT[17], _handle_content_normal)

    def finalize_media():
        b.clear(MX0)
        b.copy(N3, MX0, SCRATCH)
        b.clear(MY0)
        b.copy(N2, MY0, SCRATCH)
        b.clear(MX1)
        b.copy(N1, MX1, SCRATCH)
        b.clear(MY1)
        b.copy(N0, MY1, SCRATCH)
        b.clear(PW)
        b.copy(MX1, PW, SCRATCH)
        b.sub_cell(PW, MX0, PLT0)
        b.clear(PH)
        b.copy(MY1, PH, SCRATCH)
        b.sub_cell(PH, MY0, PLT0)
        b.is_nonzero(PW, G1, PLT0, SCRATCH)
        b.is_nonzero(PH, G2, PLT0, SCRATCH)
        b.and_(G1, G2, G3, PLT4)

        def medidas():
            b.set(MT0, UNIDAD_CAJA)
            mul_loop(MT0, PW, PWM)
            mul_loop(MT0, PH, PHM)
            b.clear(MT0)
            medidas_en_pixeles()
            calcular_tamano()
            # el lienzo ya estaba preparado con la medida por defecto; todavía
            # no hay nada pintado, así que se empieza otro con la buena
            otra = tmp('lienzo_otra_medida')
            b.clear(otra)
            b.copy(RENDERIZAR, otra, SCRATCH)
            b.if_(otra, lienzo_nuevo)
        b.if_(G3, medidas)
        b.set(MEDIA_FOUND, 1)
        b.clear(IN_MEDIA)
        b.set(MEDSTATE, 0)
        for c in (IN_NUM, NUM, NEG, FRAC, FCNT, FVAL,
                  N0, N1, N2, N3, FN0, FN1, FN2, FN3, SN0, SN1, SN2, SN3):
            b.clear(c)

    def step_media():
        b.clear(MF1)
        b.copy(MEDSTATE, MF1, SCRATCH)
        for s in range(len(PAT_MEDIA)):
            b.eq_char(MF1, s, MF2, MT0, MT1)

            def rama(s=s):
                b.eq_char(C, PAT_MEDIA[s], MF3, MT0, MT1)
                b.is_zero(MF3, MF4, MT0, SCRATCH)
                b.if_(MF3, lambda: b.set(MEDSTATE, s + 1))

                def retrocede():
                    b.eq_char(C, ord('/'), MF5, MT0, MT1)
                    b.clear(MEDSTATE)
                    b.if_(MF5, lambda: b.set(MEDSTATE, 1))

                b.if_(MF4, retrocede)

            b.if_(MF2, rama)
        b.eq_char(MEDSTATE, len(PAT_MEDIA), MF2, MT0, MT1)

        def completo():
            b.set(IN_MEDIA, 1)
            b.clear(MEDSTATE)
            b.clear(IN_NUM)
            b.clear(NUM)
            b.clear(NEG)
            b.clear(FRAC)
            b.clear(FCNT)
            b.clear(FVAL)
            for c in (N0, N1, N2, N3, FN0, FN1, FN2, FN3, SN0, SN1, SN2, SN3):
                b.clear(c)

        b.if_(MF2, completo)
        b.clear(MF1)

    def media_token():
        b.lt(C, C48, G7, PLT0, PLT1, PLT2, scratch=PLT3)
        b.not_(G7, G8, PLT4)
        b.lt(C, C58, G7, PLT0, PLT1, PLT2, scratch=PLT3)
        b.and_(G8, G7, ISDIG, PLT4)
        b.clear(D)
        b.not_(ISDIG, NOTDIG, LC4)

        def es_digito():
            b.copy(C, D, SCRATCH)
            b.sub(D, 48)
            handle_digit()

        def no_digito():
            b.eq_char(C, ord('.'), G1, PLT0, PLT1)
            b.eq_char(C, ord('-'), G2, PLT0, PLT1)
            b.is_zero(G1, G3, PLT0, SCRATCH)
            b.is_zero(G2, G4, PLT0, SCRATCH)
            b.and_(G3, G4, G5, PLT4)
            b.if_(G1, handle_dot)
            b.if_(G2, handle_minus)

            def separador():
                b.is_nonzero(IN_NUM, G1, PLT0, SCRATCH)
                b.if_(G1, push_num)
                b.clear(NEG)
                b.clear(FRAC)
                b.clear(FCNT)
                b.clear(FVAL)
                b.eq_char(C, ord(']'), G1, PLT0, PLT1)
                b.if_(G1, finalize_media)

            b.if_(G5, separador)
            b.clear(G3)
            b.clear(G4)

        b.if_(ISDIG, es_digito)
        b.if_(NOTDIG, no_digito)

    def p_isnz(cell, out):
        p_lt(CI[0], cell, out)

    def preparar_aristas_camino(ef, par, wind, prow):
        """Prepara una fila para un camino (aristas `ef(e, campo)`)."""
        b.clear(par)
        b.clear(wind)
        b.clear(prow)
        for e in range(MAXE):
            before = ef(e, EF_BEFORE)
            remain = ef(e, EF_REMAIN)
            started = ef(e, EF_STARTED)
            q = ef(e, EF_Q)
            r = ef(e, EF_R)
            dc = ef(e, EF_D)
            rstep = ef(e, EF_RSTEP)
            qstep = ef(e, EF_QSTEP)
            rem = ef(e, EF_REM)
            b.clear(rem)
            fb = ptmp('rc_fb')
            fbn = ptmp('rc_fbn')
            p_isnz(before, fb)
            p_not(fb, fbn)

            def cuando_before(before=before):
                b.sub(before, 1)

            def cuando_no_before(remain=remain, started=started, q=q,
                                 r=r, dc=dc, rstep=rstep, qstep=qstep,
                                 rem=rem, prow=prow):
                fr = ptmp('rc_fr')
                frn = ptmp('rc_frn')
                p_isnz(remain, fr)
                p_not(fr, frn)

                def activa():
                    b.set(prow, 1)
                    b.set(P_ANY, 1)
                    fs = ptmp('rc_fs')
                    fsn = ptmp('rc_fsn')
                    p_isnz(started, fs)
                    p_not(fs, fsn)

                    def ya_empezado():
                        p_copy(qstep, q)
                        p_copy(rstep, r)
                        fl = ptmp('rc_fl')
                        fg = ptmp('rc_fg')
                        p_lt(r, dc, fl)
                        p_not(fl, fg)

                        def normaliza():
                            p_sub(r, dc)
                            b.add(q, 1)

                        b.if_(fg, normaliza)

                    def primera():
                        b.set(started, 1)

                    b.if_(fs, ya_empezado)
                    b.if_(fsn, primera)
                    p_set(rem, q)
                    b.add(rem, 1)
                    b.sub(remain, 1)

                def inactiva():
                    b.clear(rem)

                b.if_(fr, activa)
                b.if_(frn, inactiva)

            b.if_(fb, cuando_before)
            b.if_(fbn, cuando_no_before)

    def preparar_caminos():
        b.clear(P_ANY)
        for p in range(MAXP):
            b.clear(P_COV[p])
            preparar_aristas_camino(
                lambda e, f, p=p: efld(p, e, f),
                P_PAR[p], P_WIND[p], P_PROW[p])
        # Clip por camino: solo se prepara si hay alguna version activa.
        b.is_nonzero(CP_ACTIVO, CP_F1, CP_F2, SCRATCH)

        def prep_clip():
            for v in range(CP_MAX):
                b.clear(CP_COV[v])
                preparar_aristas_camino(
                    lambda e, f, v=v: cpfld(v, e, f),
                    CP_PAR[v], CP_WIND[v], CP_PROW[v])

        b.if_(CP_F1, prep_clip)

    def procesar_aristas_camino(ef, par, wind, cov, prow, rule):
        """Cobertura de un camino en el pixel actual (par-impar/nonzero)."""
        b.clear(cov)

        def cuerpo():
            for e in range(MAXE):
                rem = ef(e, EF_REM)
                fr = ptmp('pc_fr')
                p_isnz(rem, fr)

                def paso_e(rem=rem, e=e):
                    b.sub(rem, 1)
                    fz = ptmp('pc_fz')
                    b.eq_char(rem, 0, fz, PT, PT2)

                    def aplica(e=e):
                        b.add(par, 1)
                        f2 = ptmp('pc_f2')
                        b.eq_char(par, 2, f2, PT, PT2)
                        b.if_(f2, lambda: b.clear(par))
                        p_copy(ef(e, EF_DIR), wind)

                    b.if_(fz, aplica)

                b.if_(fr, paso_e)
            fseo = ptmp('pc_seo')
            fsnz = ptmp('pc_snz')
            b.eq_char(rule, 1, fseo, PT, PT2)
            p_not(fseo, fsnz)

            def eo_act():
                fp = ptmp('pc_fp')
                p_isnz(par, fp)
                b.if_(fp, lambda: b.set(cov, 1))

            def nz_act():
                fw = ptmp('pc_fw')
                p_isnz(wind, fw)
                b.if_(fw, lambda: b.set(cov, 1))

            b.if_(fseo, eo_act)
            b.if_(fsnz, nz_act)

        p_if(prow, cuerpo)

    def procesar_caminos():
        for p in range(MAXP):
            procesar_aristas_camino(
                lambda e, f, p=p: efld(p, e, f),
                P_PAR[p], P_WIND[p], P_COV[p], P_PROW[p], P_RULE[p])
        # Clip por camino: si hay versiones, cobertura por version en el pixel.
        b.is_nonzero(CP_ACTIVO, CP_F1, CP_F2, SCRATCH)

        def proc_clip():
            for v in range(CP_MAX):
                procesar_aristas_camino(
                    lambda e, f, v=v: cpfld(v, e, f),
                    CP_PAR[v], CP_WIND[v], CP_COV[v], CP_PROW[v],
                    CP_RULE[v])

        b.if_(CP_F1, proc_clip)

    def preparar_glifos_fila():
        t0 = tmp('tx_pg_t0')
        hay = tmp('tx_pg_hay')
        b.clear(TX_FILA_GLIFO)
        b.is_nonzero(TX_G_HAY, hay, t0, SCRATCH)

        def cuerpo():
            for g in range(NG):
                way = gslot(g, GWAY)
                lt_local(b, Y, gslot(g, GY0), F1)
                b.not_(F1, F2, RLT4)
                lt_local(b, Y, gslot(g, GY1), F1)
                b.and_(F2, F1, way, RLT4)
                fway = tmp('tx_pg_fway')
                b.is_nonzero(way, fway, t0, SCRATCH)

                def vertical(g=g):
                    b.set(TX_FILA_GLIFO, 1)

                    def carga(g=g):
                        for idx in range(8):
                            b.eq_char(gslot(g, GRI), idx, F1, PLT0, PLT1)

                            def cop(idx=idx, g=g):
                                b.clear(gslot(g, GROWBYTE))
                                b.copy(gslot(g, GR0 + idx),
                                       gslot(g, GROWBYTE), SCRATCH)

                            b.if_(F1, cop)

                    fzero = tmp('tx_pg_fzero')
                    fno = tmp('tx_pg_fno')
                    b.is_zero(gslot(g, GYREM), fzero, t0, SCRATCH)
                    b.not_(fzero, fno, t0)

                    def primera(g=g):
                        carga(g)
                        b.clear(gslot(g, GYREM))
                        b.copy(gslot(g, GTOPR), gslot(g, GYREM), SCRATCH)

                    def siguiente(g=g):
                        b.sub(gslot(g, GYREM), 1)
                        fz2 = tmp('tx_pg_fz2')
                        b.is_zero(gslot(g, GYREM), fz2, t0, SCRATCH)

                        def avanza(g=g):
                            b.clear(gslot(g, GYREM))
                            b.copy(gslot(g, GCH), gslot(g, GYREM), SCRATCH)
                            b.add(gslot(g, GRI), 1)
                            carga(g)

                        b.if_(fz2, avanza)

                    b.if_(fzero, primera)
                    b.if_(fno, siguiente)

                b.if_(fway, vertical)

        b.if_(hay, cuerpo)

    def reiniciar_glifos_subfila():
        t0 = tmp('tx_rg_t0')
        hay = tmp('tx_rg_hay')
        b.is_nonzero(TX_FILA_GLIFO, hay, t0, SCRATCH)

        def cuerpo():
            for g in range(NG):
                fw = tmp('tx_rg_fw')
                b.is_nonzero(gslot(g, GWAY), fw, t0, SCRATCH)

                def reset(g=g):
                    h = gslot(g, GHBYTE)
                    b.clear(h)
                    b.copy(gslot(g, GROWBYTE), h, SCRATCH)
                    tx_shr1(h, gslot(g, GCURBIT))
                    b.clear(gslot(g, GCREM))
                    b.copy(gslot(g, GFIRSTREM), gslot(g, GCREM), SCRATCH)
                    b.clear(gslot(g, GWLEFT))
                    b.copy(gslot(g, GX0), gslot(g, GWLEFT), SCRATCH)
                    b.clear(gslot(g, GWREM))
                    b.copy(gslot(g, GXW), gslot(g, GWREM), SCRATCH)

                b.if_(fw, reset)

        b.if_(hay, cuerpo)

    def actualizar_glifos_pixel():
        t0 = tmp('tx_ag_t0')
        b.clear(TX_GHAS)
        f_fila = tmp('tx_ag_ffila')
        b.is_nonzero(TX_FILA_GLIFO, f_fila, t0, SCRATCH)

        def cuerpo():
            for g in range(NG):
                f_way = tmp('tx_ag_fway')
                b.is_nonzero(gslot(g, GWAY), f_way, t0, SCRATCH)

                def way_body(g=g):
                    f_wl = tmp('tx_ag_fwl')
                    f_zero = tmp('tx_ag_fzero')
                    b.is_nonzero(gslot(g, GWLEFT), f_wl, t0, SCRATCH)
                    b.is_zero(gslot(g, GWLEFT), f_zero, t0, SCRATCH)

                    def dec_wl(g=g):
                        b.sub(gslot(g, GWLEFT), 1)

                    def wl_cero(g=g):
                        f_wrem = tmp('tx_ag_fwrem')
                        b.is_nonzero(gslot(g, GWREM), f_wrem, t0, SCRATCH)

                        def dentro(g=g):
                            b.sub(gslot(g, GWREM), 1)
                            f_bit = tmp('tx_ag_fbit')
                            b.is_nonzero(gslot(g, GCURBIT), f_bit, t0, SCRATCH)

                            def pinta(g=g):
                                b.set(TX_GHAS, 1)
                                b.clear(TX_GR)
                                b.copy(gslot(g, GSR), TX_GR, SCRATCH)
                                b.clear(TX_GG)
                                b.copy(gslot(g, GSG), TX_GG, SCRATCH)
                                b.clear(TX_GB)
                                b.copy(gslot(g, GSB), TX_GB, SCRATCH)

                            b.if_(f_bit, pinta)
                            f_crem = tmp('tx_ag_fcrem')
                            b.is_nonzero(gslot(g, GCREM), f_crem, t0, SCRATCH)

                            def dec_crem(g=g):
                                b.sub(gslot(g, GCREM), 1)
                                f_ce0 = tmp('tx_ag_fce0')
                                b.is_zero(gslot(g, GCREM), f_ce0, t0, SCRATCH)

                                def nueva_col(g=g):
                                    h = gslot(g, GHBYTE)
                                    tx_shr1(h, gslot(g, GCURBIT))
                                    b.clear(gslot(g, GCREM))
                                    b.copy(gslot(g, GCW), gslot(g, GCREM), SCRATCH)

                                b.if_(f_ce0, nueva_col)

                            b.if_(f_crem, dec_crem)

                        b.if_(f_wrem, dentro)

                    b.if_(f_wl, dec_wl)
                    b.if_(f_zero, wl_cero)

                b.if_(f_way, way_body)

        b.if_(f_fila, cuerpo)

    def preparar_fila():
        for k in range(K):
            lt_local(b, Y, slot(k, SY0), F1)
            b.not_(F1, F2, RLT4)
            lt_local(b, Y, slot(k, SY1), F1)
            b.and_(F2, F1, slot(k, WAY), RLT4)

    def reiniciar_subfila():
        for k in range(K):
            b.clear(slot(k, WLEFT))
            b.clear(slot(k, WREM))
            b.copy(slot(k, SX0), slot(k, WLEFT), slot(k, ST0))
            b.copy(slot(k, SW), slot(k, WREM), slot(k, ST0))

    def actualizar_ranura(k, con_imagen=True):
        way = slot(k, WAY)
        wl = slot(k, WLEFT)
        wr = slot(k, WREM)
        t0, t1 = slot(k, ST0), slot(k, ST1)
        f2, f3 = slot(k, SF2), slot(k, SF3)
        fpath = ptmp('ap_fp')
        b.is_nonzero(slot(k, SPREF), fpath, t0, t1)
        fsh = ptmp('ap_fsh')
        fnosh = ptmp('ap_fnosh')
        b.eq_char(slot(k, SKIND), 5, fsh, PT, PT2)
        b.not_(fsh, fnosh, PT, PT2)

        def shading_ranura():
            hclear('a', 'b', 'c', 'd', 'e', 'f')
            pixel_en_clip_slot(k, HC['a'])
            # Para sh y PatternType 2 rectangular, la ranura ocupa
            # [SX0,SX0+SW) x [SY0,SY1); los caminos con SPREF usan SX0=SW=0
            # y los pinta camino_activo con el color del sombreado.
            xe = ptmp('sh_xe')
            b.clear(xe)
            b.copy(slot(k, SX0), xe, SCRATCH)
            b.copy(slot(k, SW), xe, SCRATCH)
            hlt(XCOL, slot(k, SX0), HC['b'])
            h_not(HC['b'], HC['d'])
            hlt(XCOL, xe, HC['c'])
            hlt(Y, slot(k, SY0), HC['b'])
            h_not(HC['b'], HC['e'])
            hlt(Y, slot(k, SY1), HC['f'])
            x1 = ptmp('sh_a1')
            x2 = ptmp('sh_a2')
            h_and(HC['a'], HC['d'], x1)
            h_and(x1, HC['c'], x2)
            h_and(x2, HC['e'], x1)
            h_and(x1, HC['f'], HC['h'])
            def dentro_clip():
                def pinta():
                    for off, srcn in ((SR, 'SH_R'), (SG, 'SH_G'),
                                      (SB, 'SH_B')):
                        b.clear(slot(k, off))
                        b.copy(pars.c[srcn], slot(k, off), SCRATCH)
                    for j in range(k + 1):
                        b.clear(BITS + j)
                    b.set(BITS + k + 1, 1)
                    marcar_cov(k)
                b.if_(pars.c['SH_FOUND'], pinta)
            b.if_(HC['h'], dentro_clip)

        # La ranura de sombreado por pixel (SKIND=5) no usa WAY/WLEFT/WREM:
        # se evalua siempre que este activa.
        b.if_(fsh, shading_ranura)

        def camino_activo():
            pref = slot(k, SPREF)
            fc = ptmp('ap_fc')
            b.is_nonzero(P_ANY, fc, ptmp('ap_fct'), SCRATCH)

            def cuerpo():
                cov = ptmp('ap_cov')
                b.clear(cov)
                for p in range(MAXP):
                    ep = ptmp('ap_ep')
                    b.eq_char(pref, p + 1, ep, PT, PT2)
                    b.if_(ep, lambda p=p: p_copy(P_COV[p], cov))

                def pinta_camino():
                    f_shc = ptmp('pc_sh')
                    b.eq_char(slot(k, SKIND), 5, f_shc, PT, PT2)
                    def normal_camino():
                        for j in range(k + 1):
                            b.clear(BITS + j)
                        b.set(BITS + k + 1, 1)
                        marcar_cov(k)
                    def con_sombra():
                        f_fnd = ptmp('pc_fnd')
                        b.clear(f_fnd)
                        b.copy(pars.c['SH_FOUND'], f_fnd, SCRATCH)
                        def pinta_sombra():
                            for off, srcn in ((SR, 'SH_R'), (SG, 'SH_G'),
                                              (SB, 'SH_B')):
                                b.clear(slot(k, off))
                                b.copy(pars.c[srcn], slot(k, off), SCRATCH)
                            for j in range(k + 1):
                                b.clear(BITS + j)
                            b.set(BITS + k + 1, 1)
                            marcar_cov(k)
                        b.if_(f_fnd, pinta_sombra)
                    f_nshc = ptmp('pc_nsh')
                    _not_r(f_shc, f_nshc)
                    b.if_(f_shc, con_sombra)
                    b.if_(f_nshc, normal_camino)

                pintar_si_clip(k, cov, pinta_camino)

            b.if_(fc, cuerpo)

        b.if_(fpath, camino_activo)

        def cuerpo_way():
            b.is_nonzero(wl, f2, t0, t1)
            b.is_zero(wl, f3, t0, t1)
            b.if_(f2, lambda: b.sub(wl, 1))

            def si_left_cero():
                b.is_nonzero(wr, f2, t0, t1)

                def activa():
                    b.sub(wr, 1)
                    f_img = slot(k, SF2)
                    f_no = slot(k, SF3)
                    b.is_nonzero(slot(k, S_ES_IMG), f_img, t0, t1)
                    b.clear(PLT0)
                    b.not_(f_img, f_no, PLT0)

                    def resto_ranura():
                        b.is_zero(slot(k, SKIND), f2, t0, t1)

                        def en_borde():
                            b.set(PLT4, 0)
                            b.clear(slot(k, ST2))
                            b.copy(slot(k, SX0), slot(k, ST2), SCRATCH)
                            b.copy(slot(k, SLWX), slot(k, ST2), SCRATCH)
                            lt_local(b, XCOL, slot(k, ST2), f3)
                            b.if_(f3, lambda: b.set(PLT4, 1))
                            b.clear(slot(k, ST2))
                            b.copy(slot(k, SX0), slot(k, ST2), SCRATCH)
                            b.copy(slot(k, SW), slot(k, ST2), SCRATCH)
                            b.sub_cell(slot(k, ST2), slot(k, SLWX), PLT0)
                            lt_local(b, XCOL, slot(k, ST2), f3)
                            b.not_(f3, RLT4, MT0)
                            b.if_(RLT4, lambda: b.set(PLT4, 1))
                            b.clear(slot(k, ST2))
                            b.copy(slot(k, SY0), slot(k, ST2), SCRATCH)
                            b.copy(slot(k, SLWY), slot(k, ST2), SCRATCH)
                            lt_local(b, Y, slot(k, ST2), f3)
                            b.if_(f3, lambda: b.set(PLT4, 1))
                            b.clear(slot(k, ST2))
                            b.copy(slot(k, SY1), slot(k, ST2), SCRATCH)
                            b.sub_cell(slot(k, ST2), slot(k, SLWY), PLT0)
                            lt_local(b, Y, slot(k, ST2), f3)
                            b.not_(f3, RLT4, MT0)
                            b.if_(RLT4, lambda: b.set(PLT4, 1))

                        def pinta_bit():
                            def pon_bit():
                                for j in range(k + 1):
                                    b.clear(BITS + j)
                                b.set(BITS + k + 1, 1)
                                marcar_cov(k)
                            b.clear(HC['h'])
                            pixel_en_clip_slot(k, HC['h'])
                            b.if_(HC['h'], pon_bit)

                        b.if_(f2, pinta_bit)
                        b.is_nonzero(slot(k, SKIND), f2, t0, t1)
                        def no_cero_sk():
                            en_borde()
                            b.if_(PLT4, pinta_bit)
                        b.if_(f2, no_cero_sk)

                    b.if_(f_no, resto_ranura)

                b.if_(f2, activa)

            b.if_(f3, si_left_cero)

        b.is_nonzero(way, slot(k, SF1), t0, t1)
        def cuerpo_way_si_no_sh():
            b.if_(slot(k, SF1), cuerpo_way)
        b.if_(fnosh, cuerpo_way_si_no_sh)

    EC_ALFA, EC_MODO = ptmp('ec_alfa'), ptmp('ec_modo')

    def emitir_color():
        # Compone en el lienzo el color de la ranura que cubre este píxel.
        t = CAM_T0
        SAL = (SAL_R, SAL_G, SAL_B)

        def sale(r, g, bl):
            for dst, src in zip(SAL, (r, g, bl)):
                b.clear(dst)
                b.copy(src, dst, SCRATCH)

        def vectores_old():
            def sin_ranura():
                pass

            def cadena(k):
                if k >= K:
                    return
                bit = BITS + k + 1

                def pinta(k=k):
                    sale(slot(k, SR), slot(k, SR) + 1, slot(k, SR) + 2)

                b.if_nonzero_at(bit, pinta, R_BITS_TMP, R_BITS_SCR)
                fz = ptmp('vo_fz%d' % k)
                b.is_zero(bit, fz, ptmp('vo_t%d' % k), SCRATCH)
                b.if_(fz, lambda k=k: cadena(k + 1))

            def sin_patron():
                tmp = ptmp('vo_tmp')
                f_con = ptmp('vo_con')
                b.clear(tmp)
                b.not_(BITS, f_con, tmp)
                b.if_nonzero_at(BITS, sin_ranura, tmp, SCRATCH)
                b.if_(f_con, lambda: cadena(0))

            f_pat = tmp('tx_ec_pat')
            b.clear(f_pat)
            b.is_nonzero(_patron_bf.C['BM_DESC'], f_pat, R_BITS_TMP, R_BITS_SCR)

            def con_patron():
                for k in range(K):
                    bit = BITS + k + 1

                    def pinta(k=k):
                        _patron_bf.emitir_color_slot(b, k, sale)

                    b.if_nonzero_at(bit, pinta, R_BITS_TMP, R_BITS_SCR)

            def con_patron_o_blanco():
                tmp = ptmp('vo_ptmp')
                f_con = ptmp('vo_pcon')
                b.clear(tmp)
                b.not_(BITS, f_con, tmp)
                b.if_nonzero_at(BITS, sin_ranura, tmp, SCRATCH)
                b.if_(f_con, con_patron)

            b.if_(f_pat, con_patron_o_blanco)
            b.clear(f_pat)
            b.not_(_patron_bf.C['BM_DESC'], f_pat, R_BITS_SCR)
            b.if_(f_pat, sin_patron)

        cubre = ptmp('ec_cubre')
        b.is_zero(BITS, cubre, ptmp('ec_t'), SCRATCH)

        def pinta():
            vectores_old()
            for k in range(K):
                b.if_nonzero_at(BITS + k + 1, lambda k=k: (
                    b.clear(EC_ALFA), b.clear(EC_MODO),
                    b.copy(slot(k, SK_ALFA), EC_ALFA, SCRATCH),
                    b.copy(slot(k, SK_BLEND), EC_MODO, SCRATCH)),
                    R_BITS_TMP, R_BITS_SCR)
            for n, c in zip(('PI', 'PR', 'PG', 'PB', 'ALFA', 'MODO'),
                            (TXA_FBPOS, *SAL, EC_ALFA, EC_MODO)):
                pin_pon(n, c)
            pin_corre('suelto')
        b.if_(cubre, pinta)
        b.add(TXA_FBPOS, 1)

    def paso_pixel():
        for j in range(K + 1):
            b.clear(BITS + j)
        b.set(BITS, 1)
        f_cam = ptmp('pp_fcam')
        b.is_nonzero(P_ANY, f_cam, ptmp('pp_tcam'), SCRATCH)
        b.if_(f_cam, procesar_caminos)
        sh_ge = ptmp('sh_geval')
        def evalua_sh():
            sh_gen.emitir_evaluar_pixel(XCOL, Y, TXA_FBPOS)
        b.if_nonzero(pars.c['SH_ACT'], evalua_sh, sh_ge)
        for k in range(K):
            actualizar_ranura(k)
        emitir_color()
        _patron_bf.fase_avanzar_pixel(b)

    def fila_actual():
        reiniciar_subfila()
        sh_gfila = ptmp('sh_gfila')
        def uv_fila():
            sh_gen.emitir_uv_fila(Y)
        b.if_nonzero(pars.c['SH_ACT'], uv_fila, sh_gfila)
        _patron_bf.fase_inicio_fila(b, Y)
        b.clear(I)
        b.copy(Wpx, I, SCRATCH)
        b.clear(XCOL)
        sh_gpix = ptmp('sh_gpix')
        def paso_con_hook():
            paso_pixel()
            def avanza_uv():
                sh_gen.emitir_uv_pixel()
            b.if_nonzero(pars.c['SH_ACT'], avanza_uv, sh_gpix)
            b.sub(I, 1)
            b.add(XCOL, 1)
        b.while_(I, paso_con_hook)

    def bucle_filas():
        preparar_caminos()
        preparar_fila()
        toca = ptmp('bf_toca')
        b.clear(toca)
        b.copy(P_ANY, toca, SCRATCH)
        for k in range(K):
            b.copy(slot(k, WAY), toca, SCRATCH)
        f_si, f_no = ptmp('bf_si'), ptmp('bf_no')
        b.is_nonzero(toca, f_si, ptmp('bf_t'), SCRATCH)
        b.clear(ptmp('bf_t'))
        b.not_(f_si, f_no, ptmp('bf_t'))

        def salta():
            b.copy(Wpx, TXA_FBPOS, SCRATCH)
        b.if_(f_si, fila_actual)
        b.if_(f_no, salta)
        b.add(Y, 1)

    C_PARS = pars.c['XOFF']
    C_REM = pars.c['REM']
    C_RAW = pars.c['MS']
    C_MODO = pars.c['CHAIN']
    C_HAVE = pars.c['FAIL']
    C_SPACE = pars.c['PAGEFOUND']
    b.clear(HVAL)
    b.copy(P_OK, HVAL, SCRATCH)
    b.copy(P_BLANCA, HVAL, SCRATCH)
    b.is_nonzero(HVAL, HF1, PLT0, PLT1)
    # v0.15: la caché BF de Forms se inicializa una vez antes del bucle de
    # páginas; aquí solo se reinicia el estado de Forms de la página actual.
    iniciar_estado_formas()
    def fin_pagina_anotaciones():
        """Acabado el contenido, pide lo que haya que pintar de la anotación
        siguiente; si no quedan, se acabó la página."""
        nada, sigue = ptmp('an_nada'), ptmp('an_sigue')

        def vuelta():
            # una capa que el contenido dejó sin cerrar acaba con él
            for nombre in ('OCG_PILA', 'OCG_OCULTO', 'OCG_NIVEL'):
                b.clear(pars.c[nombre])
            anotaciones.siguiente()

            def apariencia():
                estado_inicial()
                b.clear(DO_PEND)
                b.set(DO_PEND, 4)
                b.clear(nada)

            def borde():
                for i, n in enumerate((TR, TG, TB)):
                    geo_saca('AB%dM' % i, n)
                b.clear(pin('GVAL'))
                b.clear(pin('GSIG'))
                pin_corre('guion_fija')
                geo_corre('rectangulo')
                b.set(geo('OPC'), 5)
                pin_orden()
                for n in ('RELLENA', 'PAR', 'RECORTA'):
                    b.clear(pin(n))
                b.set(pin('TRAZA'), 1)
                b.set(pin('PEND'), 1)
                b.clear(nada)
            p_if(pars.c['AN_FORM_OK'], apariencia)
            p_if(pars.c['AN_BORDE'], borde)
            mira_si_sigue()

        def mira_si_sigue():
            b.clear(sigue)
            p_if(nada, lambda: b.copy(pars.c['AN_QUEDA'], sigue, SCRATCH))
        b.set(nada, 1)
        mira_si_sigue()
        b.while_(sigue, vuelta)
        b.if_(nada, lambda: b.clear(LEYENDO))

    b.clear(C_MODO)
    def modo_parseado():
        b.set(C_MODO, 1)
        b.set(EN_CONTENIDO, 1)
        b.clear(pars.c['POS'])
        b.clear(pin('RPF'))
        no_repite()
        b.clear(PINTA_CAMINO)
        b.clear(pin('FYN'))
        abiertos('olvida')
        # Estado grafico inicial de cada pagina (remates, guiones, puntos).
        b.clear(LCAP)
        b.clear(DA_EN)
        reiniciar_clip(b)
        # Parámetros gráficos extendidos por página.
        b.clear(GX_LJ)
        b.set(GX_ML, 1000)
        b.clear(GX_FLAT)
        b.clear(GX_RI)
        b.clear(GX_OP)
        b.clear(GX_OPF)
        b.clear(GX_OPM)
        b.clear(GX_AIS)
        b.clear(GX_TK)
        b.clear(GX_FL)
        b.clear(GX_SA)
    b.if_(HF1, modo_parseado)
    guardar_estado_inicial()
    b.clear(C_PARS)
    b.clear(C_REM)
    b.copy(P_CLEN, C_REM, SCRATCH)
    b.clear(C_SPACE)
    b.set(LEYENDO, 1)

    CR_VUELTA = tmp('cr_vuelta')    # en esta vuelta no se lee ningún octeto
    HVAL_BARRA = tmp('hval_barra')

    def camino_de_corrido():
        """Entre dos operadores, las órdenes de camino que sigan, de una vez

        Ver camino_bf.py.  Quita de POS y REM lo que haya ejecutado; lo que no
        entienda lo lee el bucle, octeto a octeto, sin volver a probar hasta
        pasado ese punto (RPF).
        """
        suma, si, hay = ptmp('cr_suma'), ptmp('cr_si'), ptmp('cr_hay')

        def prueba():
            # con un patrón de relleno hace falta además la ranura; lo demás es
            # estar entre dos operadores, sin nada empezado ni aplazado
            b.clear(suma)
            for x in (PATRON_ID, IN_NUM, NEG, FRAC, CMD, TX_STR_MODE,
                      TX_CMT, INL_ST, NAME_MODE, ic('I_NAMING'), CWAIT, SWAIT,
                      GWAIT, SCWAIT, FWAIT, TX_BWAIT, TX_SHOW_PEND,
                      TX_EMITIR, C_SPACE):
                b.copy(x, suma, SCRATCH)
            # un array solo si es de texto
            b.is_zero(TX_IN_TEXT, hay, PT, SCRATCH)
            b.if_(hay, lambda: (b.copy(TX_IN_ARRAY, suma, SCRATCH),
                                b.copy(DA_EN, suma, SCRATCH)))
            b.is_zero(suma, si, PT, SCRATCH)
            b.if_(si, corre)

        def corre():
            for n in _geometria.CTM + _geometria.OPS + ['PXW', 'PTW', 'PXH', 'PTH']:
                pin_pon(_camino_bf.P + n, geo(n))
            pin_pon('RPB', P_POS)
            pin_pon('RPN', C_REM)
            b.is_nonzero(TX_IN_ARRAY, pin('RPA'), PT, SCRATCH)
            b.is_nonzero(TX_IN_TEXT, pin('RPX'), PT, SCRATCH)
            pin_pon('RPJ', T3_SBUF)
            PIN_suma_k('RPJ', _pin_indice(SBUF_LOG))
            pin_pon('RPM', TX_CBUF)
            b.sub_cell(pin('RPM'), T3_SBUF, PT)
            b.is_nonzero(pars.c['CS_TROZO'], si, PT, SCRATCH)
            b.is_zero(pars.c['CS_TROZO'], hay, PT, SCRATCH)
            b.if_(si, lambda: PIN_suma_k('RPB', _pin_indice(
                _pp.CONT_STREAM_LOG)))
            b.if_(hay, lambda: (
                b.copy(F_CUR_OFF, pin('RPB'), SCRATCH),
                PIN_suma_k('RPB', _pin_indice(FORM_CONTENT_BASE))))
            b.at(PINTOR_LOG)
            b.emit(PIN.trozo(RAPIDO.corre))
            p_if(pin('RPL'), avanza)
            p_if(pin('VPIDE'), con_que_se_traza)

        def con_que_se_traza():
            datos_del_trazo()
            for n, c in (*CAJA_VIVA, ('USO', CAPA_USO),
                         ('NIVEL', CLIP_NIVEL_BASE)):
                pin_pon(n, c)
            b.clear(pin('VPIDE'))
            b.set(pin('VLISTO'), 1)

        def avanza():
            p_if(pin('RPY'), lambda: (invalidar_captura(),
                                      cam_limpiar_estado()))

            def otro_color():
                for d, n in ((CR, 'RR'), (CG, 'RG'), (CB, 'RB')):
                    pin_saca(_camino_bf.G + n, d)
                txn_paleta()
            p_if(pin('RPW'), otro_color)
            b.copy(pin('RPL'), P_POS, SCRATCH)
            b.sub_cell(C_REM, pin('RPL'), PT)
            pin_saca('RPB1', PREV)
            pin_saca('RPB2', OCG_PREV2)
            for n in ['CUXS', 'CUXM', 'CUYS', 'CUYM'] + _geometria.OPS:
                b.clear(geo(n))
                b.copy(pin(_camino_bf.P + n), geo(n), SCRATCH)
            p_if(pin('RPG'), lambda: (b.clear(HADNUM), b.clear(Q_SEGUIDO)))
            p_if(pin('RPR'), apila)
            p_if(pin('RPS'), cadena)

        def apila():
            b.is_zero(HADNUM, si, PT, SCRATCH)
            b.if_(si, lambda: b.clear(CRV_NARGS))
            b.copy(pin('RPR'), CRV_NARGS, SCRATCH)

            def uno():
                b.at(PINTOR_LOG)
                b.emit(PIN.trozo(RAPIDO.saca))
                geo_pon('NG', pin('RPE0'))
                geo_pon('DN', pin('RPE1'))
                b.clear(geo('DD'))
                b.set(geo('DD'), 8)
                geo_corre('empuja')
            b.while_(pin('RPR'), uno)
            pin_saca('RPE0', SN0)
            pin_saca('RPE2', N0)
            pin_saca('RPH', FN0)
            b.clear(HADNUM)
            b.set(HADNUM, 1)
            p_if(TX_IN_ARRAY, lambda: (dash_termina_num(),
                                       txn_aplicar_kerning(),
                                       b.set(CR_VUELTA, 1)))

        def cadena():
            b.sub(pin('RPS'), 1)
            pin_saca('RPS', TX_SLEN)
            b.is_nonzero(fuentes_rt.c['FR_PIDE'], si, PT, SCRATCH)
            b.if_(si, lambda: b.set(CR_VUELTA, 1))

            def ya():
                # la muestra el principio de la vuelta que viene
                b.set(CR_VUELTA, 1)
                b.clear(TX_SHOW_IDX)
                b.clear(TX_SHOW_PAUSA)
                b.clear(TX_SHOW_PEND)
                b.is_nonzero(TX_SLEN, TX_SHOW_PEND, PT, SCRATCH)
                b.clear(TX_SHOW_DEPTH)
                b.copy(F_DEPTH, TX_SHOW_DEPTH, SCRATCH)
            p_if(TX_IN_ARRAY, ya)

        toca, blanco = ptmp('cr_toca'), ptmp('cr_blanco')
        b.clear(CR_VUELTA)
        b.is_zero(pin('RPF'), toca, PT, SCRATCH)
        b.clear(blanco)

        def entre():
            for k in (32, 10, 13, 9, ord(')'), ord('>'), ord(']')):
                b.eq_char(PREV, k, si, PT, PT2)
                b.if_(si, lambda: b.set(blanco, 1))
            # detrás de una letra solo se sigue si lo próximo es un blanco
            b.is_zero(blanco, pin('RPU'), PT, SCRATCH)
            prueba()
        b.if_(toca, entre)
        p_if(pin('RPF'), lambda: b.sub(pin('RPF'), 1))

    def PIN_suma_k(n, k):
        b.at(PINTOR_LOG)
        b.emit(PIN.trozo(lambda: PIN.e.pon(n, getattr(PIN.e, n) + k)))

    def cuerpo_unico_resto():
        b.clear(C_HAVE)
        b.clear(HVAL)
        b.copy(C_MODO, HVAL, SCRATCH)
        b.is_nonzero(HVAL, HF1, PLT0, PLT1)
        P_CS_PAGE = pars.c['CS_PAGE']
        P_CS_DONE = pars.c['CS_DONE']
        CS_RF = [tmp('cs_rf%d' % i) for i in range(5)]

        def cs_cond_refill():
            """Deja CS_RF[0]=1 si toca reabastecer el chunk de pagina."""
            f0, f1, f2, f3, ft = CS_RF
            for cc in (f0, f1, f2, f3, ft):
                b.clear(cc)
            b.is_nonzero(pars.c['CS_TROZO'], f0, ft, SCRATCH)
            b.clear(ft)
            b.is_nonzero(P_CS_PAGE, f1, ft, SCRATCH)     # streaming activo
            b.clear(ft)
            b.and_(f0, f1, f2, ft)
            # C_REM == 0 (chunk agotado)
            b.clear(f1); b.clear(ft)
            b.is_zero(C_REM, f1, ft, SCRATCH)
            b.clear(f0); b.clear(ft)
            b.and_(f2, f1, f3, ft)
            # CS_DONE == 0
            b.clear(f1); b.clear(ft)
            b.is_zero(P_CS_DONE, f1, ft, SCRATCH)
            b.clear(f0); b.clear(ft)
            b.and_(f3, f1, f0, ft)
            return f0

        def parte_parseada():
            # Contenido de pagina en streaming: rellena un chunk cuando se
            # agota el anterior (nunca antes para Forms, que usan su buffer).
            b.clear(CR_VUELTA)
            toca = ptmp('cs_toca')

            def hace_falta():
                b.clear(toca)
                b.copy(cs_cond_refill(), toca, SCRATCH)
                pars.si('CS_META', lambda: (b.clear(toca), b.set(toca, 1)))

            def como_empieza():
                """CS_SALTA: entre dos símbolos o en un comentario, los blancos
                y comentarios que vengan se pueden saltar"""
                b.clear(toca)
                for x in (TX_STR_MODE, INL_ST, ic('I_NAMING')):
                    b.copy(x, toca, SCRATCH)
                b.is_zero(toca, HF2, PLT0, PLT1)
                b.if_(HF2, lambda: (
                    pars.poner('CS_SALTA', _infla.ENTRE),
                    p_if(TX_CMT, lambda: pars.poner('CS_SALTA',
                                                    _infla.COMENTARIO))))

            def otro_trozo():
                # CS_TROZO - 1 = dónde empieza el trozo en todo el contenido
                pars.sumar('CS_CHUNK_N', 'CS_TROZO')
                pars.poner('CS_SALTA', 0)
                pars.poner('CS_TIRA', 0)
                pars.si_cero('CS_META', como_empieza)

                def rehace():
                    pars.copiar('CS_META', 'CS_TIRA')
                    pars.restar('CS_TIRA', 'CS_TROZO')
                    pars.menor('CS_TIRA', 'CS_CAP', 'CS_F1')
                    pars.y('CS_F1', 'CS_TIRA', 'CS_F1')
                    pars.si('CS_F1', lambda: pars.copiar('CS_TIRA', 'CS_CAP'))
                pars.si('CS_META', rehace)
                pars.emitir_cs_reabastecer()
                pars.poner('CS_CAP', _pp.CONT_STREAM_MAX)
                pars.sumar('CS_SALTO', 'CS_TROZO')
                # saltar cuesta muchas veces menos que leer
                pars.sumar('CS_CHUNK_N', 'PG_LEIDO')
                pin_pon('MMA', pars.c['CS_SALTO'])
                b.at(PINTOR_LOG)
                b.emit(PIN.trozo(lambda: PIN.e.pon('MMA', PIN.e.MMA // 64)))
                b.copy(pin('MMA'), pars.c['PG_LEIDO'], SCRATCH)

                def ya():
                    pars.poner('CS_META', 0)
                    for a, de in ((pars.c['POS'], 'CS_VPOS'),
                                  (C_REM, 'CS_VREM')):
                        b.clear(a)
                        b.copy(pars.c[de], a, SCRATCH)

                def no_llega():
                    pars.poner('CS_META', 0)
                    b.clear(C_REM)
                pars.si('CS_META', lambda: pars.si_cero('CS_TIRA', ya))
                pars.si('CS_TIRA', lambda: pars.si('CS_DONE', no_llega))
                hace_falta()
            hace_falta()
            b.while_(toca, otro_trozo)
            b.clear(HVAL)
            b.copy(C_REM, HVAL, SCRATCH)
            b.is_nonzero(HVAL, HF2, PLT0, PLT1)
            def queda():
                camino_de_corrido()
                b.is_zero(CR_VUELTA, HF2, PLT0, PLT1)
                b.if_(HF2, un_octeto)

            def un_octeto():
                b.clear(HVAL)
                b.copy(pars.c['CS_TROZO'], HVAL, SCRATCH)
                b.is_nonzero(HVAL, HF2, PLT0, PLT1)
                def pagina():
                    pars.contenido_stream_leer('POS', 'W_C')
                    b.clear(C)
                    b.copy(pars.c['W_C'], C, SCRATCH)
                    b.add(pars.c['POS'], 1)
                    b.sub(C_REM, 1)
                    b.set(C_HAVE, 1)
                def forma():
                    idx = pars.c['FORM_TMP2']
                    b.clear(idx)
                    b.copy(F_CUR_OFF, idx, SCRATCH)
                    b.copy(pars.c['POS'], idx, SCRATCH)
                    pars.dyn_leer(FORM_CONTENT_BASE, 'FORM_TMP2', 'W_C')
                    b.clear(C)
                    b.copy(pars.c['W_C'], C, SCRATCH)
                    b.add(pars.c['POS'], 1)
                    b.sub(C_REM, 1)
                    b.set(C_HAVE, 1)
                b.if_(HF2, pagina)
                b.clear(HVAL)
                b.copy(pars.c['CS_TROZO'], HVAL, SCRATCH)
                b.is_zero(HVAL, HF4, PLT2, PLT3)
                b.if_(HF4, forma)
                b.eq_char(C, ord('/'), HF2, PLT0, PLT1)
                b.if_(HF2, nombre_pegado)

            def nombre_pegado():
                """`S/N CS`, `f/P scn`, `1/P scn`: lo de antes de la barra acaba
                ahí.  Se da un blanco y la barra se lee en la vuelta siguiente."""
                b.clear(HVAL)
                for x in (TX_STR_MODE, TX_CMT, INL_ST, NAME_MODE,
                          ic('I_NAMING')):
                    b.copy(x, HVAL, SCRATCH)
                for k in (0, 9, 10, 12, 13, 32, ord('/')):
                    b.eq_char(PREV, k, HVAL_BARRA, PLT0, PLT1)
                    b.copy(HVAL_BARRA, HVAL, SCRATCH)
                b.is_zero(HVAL, HVAL_BARRA, PLT0, PLT1)

                def blanco():
                    b.sub(pars.c['POS'], 1)
                    b.add(C_REM, 1)
                    b.clear(C)
                    b.set(C, 32)
                b.if_(HVAL_BARRA, blanco)
            b.if_(HF2, queda)
            b.clear(HVAL)
            b.copy(C_HAVE, HVAL, SCRATCH)
            b.copy(CR_VUELTA, HVAL, SCRATCH)
            b.is_zero(HVAL, HF3, PLT2, PLT3)
            def agotado():
                no_repite()
                # 1) Fin de pagina solo si la profundidad es 0 (mismo
                #    tratamiento de espacios y endstream que v0.13).
                b.clear(HVAL)
                b.copy(F_DEPTH, HVAL, SCRATCH)
                b.is_zero(HVAL, HF4, PLT0, PLT1)
                # antes de nada, qué toca: fin_pagina_anotaciones puede abrir
                # el formulario de un /AP, que no hay que cerrar en esta vuelta
                hay_form = ptmp('ag_form')
                b.is_nonzero(HVAL, hay_form, PLT2, PLT3)
                def fin_pagina():
                    fin = ptmp('ag_fin')
                    b.is_nonzero(C_SPACE, fin, PLT2, PLT3)
                    b.clear(HVAL)
                    b.copy(C_SPACE, HVAL, SCRATCH)
                    b.is_zero(HVAL, HF5, PLT0, PLT1)
                    def espacio():
                        b.set(C, 32)
                        b.set(C_HAVE, 1)
                        b.set(C_SPACE, 1)
                    b.if_(HF5, espacio)
                    b.if_(fin, lambda: (b.clear(C_SPACE),
                                        fin_pagina_anotaciones()))
                b.if_(HF4, fin_pagina)
                # 2) Si hay un Form abierto, inyectar un espacio final
                #    (para volcar f/g/s/B pendientes con el color/estado del
                #    Form) y solo entonces cerrarlo y volver al padre.
                def form_agotado():
                    # las dos banderas antes de cerrar: cerrar_form limpia
                    # C_SPACE y al padre le tocaría un espacio que no es suyo
                    b.clear(HF4)
                    b.copy(C_SPACE, HF4, SCRATCH)
                    b.is_zero(C_SPACE, HF5, PLT2, PLT3)
                    def ya_espacio():
                        b.clear(C_SPACE)
                        cerrar_form()
                    b.if_(HF4, ya_espacio)
                    def inyecta():
                        b.set(C, 32)
                        b.set(C_HAVE, 1)
                        b.set(C_SPACE, 1)
                    b.if_(HF5, inyecta)
                b.if_(hay_form, form_agotado)
            b.if_(HF3, agotado)
        b.if_(HF1, parte_parseada)
        b.clear(HVAL)
        b.copy(C_MODO, HVAL, SCRATCH)
        b.is_zero(HVAL, HF1, PLT0, PLT1)
        def parte_legado():
            pars.dyn_leer(PDF_BASE, 'XOFF', 'MS')
            b.clear(HVAL)
            b.copy(C_RAW, HVAL, SCRATCH)
            b.is_zero(HVAL, HF2, PLT0, PLT1)
            b.if_(HF2, lambda: b.clear(LEYENDO))
            b.is_nonzero(HVAL, HF3, PLT2, PLT3)
            def byte_legado():
                b.add(C_PARS, 1)
                b.sub(C_RAW, 1)
                b.clear(C)
                b.copy(C_RAW, C, SCRATCH)
                b.set(C_HAVE, 1)
            b.if_(HF3, byte_legado)
        b.if_(HF1, parte_legado)
        b.clear(HVAL)
        b.copy(C_HAVE, HVAL, SCRATCH)
        b.is_nonzero(HVAL, HF1, PLT0, PLT1)
        def olvida_pintado():
            """Todo lo que no sea otro `f` o `S` puede cambiar el estado"""
            vale_, si = ptmp('op_vale'), ptmp('op_si')
            b.set(vale_, 1)
            for k in (32, 10, 13, 9, ord('f'), ord('S')):
                b.eq_char(C, k, si, PT, PT2)
                b.if_(si, lambda: b.clear(vale_))
            b.if_(vale_, no_repite)

        def procesa_byte():
            algo = ptmp('op_algo')
            b.clear(algo)
            for n in ('RPP', 'RPQ'):
                b.copy(pin(n), algo, SCRATCH)
            b.if_(algo, olvida_pintado)
            b.clear(HVAL)
            b.copy(C_MODO, HVAL, SCRATCH)
            b.is_zero(HVAL, HF2, PLT0, PLT1)
            def prelegado():
                b.is_zero(EN_CONTENIDO, HF3, PLT0, PLT1)
                def busca():
                    buscar()
                    b.is_zero(EN_CONTENIDO, HF4, PLT0, PLT1)
                    def media():
                        b.is_zero(IN_MEDIA, HF5, PLT0, PLT1)
                        b.if_(HF5, step_media)
                        b.is_nonzero(IN_MEDIA, HF5, PLT2, PLT3)
                        b.if_(HF5, media_token)
                    b.if_(HF4, media)
                b.if_(HF3, busca)
            b.if_(HF2, prelegado)
            b.is_nonzero(EN_CONTENIDO, HF3, PLT0, PLT1)
            b.if_(HF3, handle_content)
            b.clear(HVAL)
            b.copy(C_MODO, HVAL, SCRATCH)
            b.is_zero(HVAL, HF4, PLT0, PLT1)
            def fin_legado():
                b.eq_char(END, len(PATRON), HF5, TB1, TB2)
                b.if_(HF5, lambda: b.clear(LEYENDO))
            b.if_(HF4, fin_legado)
        b.if_(HF1, procesa_byte)

    def cuerpo_unico():
        # 0) Ranuras pendientes: se componen antes de leer nada más.
        f_vol = ptmp('vr_0')
        vt = ptmp('vr_t')
        b.clear(vt)
        b.is_nonzero(NFORMAS, f_vol, vt, SCRATCH)
        b.if_(f_vol, componer_ranuras)
        # 0b) Lo que dejó apuntado el último operador de pintura o glifo.
        p_if(pin('PEND'), pintar_pendiente)
        p_if(pin('IMPEND'), imagen_pendiente)
        p_if(SH_REP, sh_acabado)
        b.clear(T3_HECHO)
        # con algo aún apuntado (el trazo tras un sombreado) no se lee nada
        p_if(pin('PEND'), lambda: b.set(T3_HECHO, 1))
        # 0c) La capa del formulario recién abierto y el `Do` (o el grupo de
        #     una máscara) que pidió el último operador.
        p_if(CAPA_PEND, abrir_capa)

        def con_do():
            no_repite()
            ejecutar_do()
            # una baldosa que no se pudo abrir: se deja el mosaico
            si_vuelve_de_baldosa(lambda: (
                geo_corre('baldosas_fuera'), sigue_mosaico()))
            b.clear(DO_PEND)
            # el espacio que se inyectó al padre no vale para el hijo: sin
            # borrarlo se cerraría sin ejecutar su último operador
            b.clear(C_SPACE)
            b.set(T3_HECHO, 1)
        p_if(DO_PEND, con_do)
        # 1) CharProc Type3 diferido (una sola emision del codigo pesado).
        b.if_(VOLCADO_FIN, lambda: (b.set(T3_HECHO, 1), b.clear(LEYENDO)))
        b.clear(T3_COND0)
        b.is_nonzero(T3_GEN_PEND, T3_COND0, T3_COND1, SCRATCH)
        def pend():
            b.set(T3_HECHO, 1)
            b.clear(T3_GEN_PEND)
            b.clear(C_SPACE)
            txn_cuerpo_type3()
            t3_restaurar_si_toca()
        b.if_(T3_COND0, pend)
        # 1b) Contorno TrueType/CFF diferido.
        b.clear(T3_COND0)
        b.is_zero(T3_HECHO, T3_COND0, T3_COND1, SCRATCH)
        def mira_out():
            b.clear(T3_COND0)
            b.is_nonzero(T3_OUT_PEND, T3_COND0, T3_COND1, SCRATCH)
            def pend_out():
                b.set(T3_HECHO, 1)
                b.clear(T3_OUT_PEND)
                txn_dibujar_contorno_pendiente()
            b.if_(T3_COND0, pend_out)
        b.if_(T3_COND0, mira_out)
        txn_fuente_pedida()
        # 2) Reanudar la cadena Tj pausada si ya cerro el pseudo-Form.
        b.clear(T3_COND0)
        b.is_zero(T3_HECHO, T3_COND0, T3_COND1, SCRATCH)
        def mira_resume():
            b.clear(T3_COND0)
            b.is_nonzero(TX_SHOW_PEND, T3_COND0, T3_COND1, SCRATCH)
            b.clear(T3_T0)
            b.copy(F_DEPTH, T3_T0, SCRATCH)
            if not indice.igual(b, F_DEPTH, TX_SHOW_DEPTH, T3_COND1,
                                 T3_T0, T3_T1, T3_T2):
                b.sub_cell(T3_T0, TX_SHOW_DEPTH, T3_T1)
                b.is_zero(T3_T0, T3_COND1, T3_T2, SCRATCH)
            b.clear(T3_T3)
            b.and_(T3_COND0, T3_COND1, T3_T3, T3_T4)
            b.clear(T3_COND0); b.copy(T3_T3, T3_COND0, SCRATCH)
            def reanudar():
                b.set(T3_HECHO, 1)
                b.clear(TX_SHOW_PEND)
                txn_flush_string()
            b.if_(T3_COND0, reanudar)
        b.if_(T3_COND0, mira_resume)
        # 3) Leer y procesar el siguiente byte si no hubo nada pendiente.
        b.clear(T3_COND0)
        b.is_zero(T3_HECHO, T3_COND0, T3_COND1, SCRATCH)
        def resto():
            cuerpo_unico_resto()
        b.if_(T3_COND0, resto)
        # Si la página acaba con ranuras sin componer, una vuelta más.
        f_fin = ptmp('vr_fin')
        b.clear(vt)
        b.is_zero(LEYENDO, f_fin, vt, SCRATCH)

        def otra_vuelta():
            quedan = ptmp('vr_quedan')
            suma = ptmp('vr_suma')
            b.clear(suma)
            b.copy(NFORMAS, suma, SCRATCH)
            b.copy(pin('PEND'), suma, SCRATCH)
            b.copy(DO_PEND, suma, SCRATCH)
            b.copy(pin('IMPEND'), suma, SCRATCH)
            b.is_nonzero(suma, quedan, vt, SCRATCH)
            b.if_(quedan, lambda: (b.set(VOLCADO_FIN, 1), b.set(LEYENDO, 1)))
        b.if_(f_fin, otra_vuelta)

    # En modo consulta no se interpreta contenido ni se dibuja nada.
    b.clear(HF1)
    b.clear(HF2)
    b.not_(RENDERIZAR, HF1, HF2)
    b.if_(HF1, lambda: b.clear(LEYENDO))
    if lienzo is not None and hasattr(lienzo, 'iniciar_pagina'):
        lienzo.iniciar_pagina(b, {
            'W': Wpx, 'H': Hpx, 'grupo_pagina': (
                PAGE_GRUPO_S, PAGE_GRUPO_I, PAGE_GRUPO_K, PAGE_GRUPO_CS),
            'fb': getattr(getattr(lienzo, 'M', None), 'fb', None),
        })

    def es_rampa(sale):
        """1 si lo pendiente es un degradado axial o radial: ver rampa.py"""
        c = pars.c
        tipo, clase = ptmp('er_tipo'), ptmp('er_clase')
        b.clear(tipo)
        b.clear(clase)
        for t in (2, 3):
            b.eq_char(c['SH_TYPE'], t, clase, PT, PT2)
            b.if_(clase, lambda: b.set(tipo, 1))
        b.clear(sale)
        b.eq_char(slot(0, SKIND), 5, clase, PT, PT2)
        p_if(clase, lambda: p_if(tipo, lambda: p_if(
            c['SH_ACT'], lambda: b.set(sale, 1))))

    def componer_rampa():
        c = pars.c
        for d, o in (('RMPX0', 'SH_CX0'), ('RMPY0', 'SH_CY0'),
                     ('RMPX1', 'SH_CX1'), ('RMPY1', 'SH_CY1'),
                     ('RMPTO', 'SH_G0'), ('RMPTX', 'SH_G1'), ('RMPTY', 'SH_G2'),
                     ('RMPUO', 'SH_UB'), ('RMPUX', 'SH_INV0'), ('RMPUY', 'SH_INV2'),
                     ('RMPVO', 'SH_VB'), ('RMPVX', 'SH_INV1'), ('RMPVY', 'SH_INV3'),
                     ('RMPEX0', 'SH_EXT0'), ('RMPEX1', 'SH_EXT1'),
                     ('RMPBB', 'SH_HASBB'), ('RMPBX0', 'SH_UX0'),
                     ('RMPBX1', 'SH_UX1'), ('RMPBY0', 'SH_VY0'),
                     ('RMPBY1', 'SH_VY1'), ('RMPFON', 'SH_FONDO'),
                     ('RMPFR', 'SH_FR'), ('RMPFG', 'SH_FG'), ('RMPFB', 'SH_FB'),
                     *(('RQRC%d' % i, 'SH_COORD%d' % i) for i in range(6))):
            pin_pon(d, c[o])
        b.clear(pin('RMPRAD'))
        b.eq_char(c['SH_TYPE'], 3, pin('RMPRAD'), PT, PT2)
        pin_pon('ALFA', slot(0, SK_ALFA))
        pin_pon('MODO', slot(0, SK_BLEND))
        pin_corre('rampa_empieza')
        b.set(pin('RMPFAL'), 1)
        falta = ptmp('cr_falta')
        b.clear(falta)
        b.set(falta, 1)
        primera = ptmp('cr_primera')
        b.clear(primera)
        b.set(primera, 1)

        def vuelta():
            otra = ptmp('cr_otra')
            b.is_zero(primera, otra, PT, SCRATCH)

            def color():
                pin_saca('RMPT', c['SH_FX'])
                b.clear(c['SH_FOUND'])
                b.set(c['SH_FOUND'], 1)
                sh_gen._pixel_t23_funcion()
                for d, o in (('RMPR', 'SH_R'), ('RMPG', 'SH_G'), ('RMPB', 'SH_B'),
                             ('RMPVAL', 'SH_FOUND')):
                    pin_pon(d, c[o])
                pin_corre('rampa_apunta')
            b.if_(otra, color)
            b.clear(primera)
            b.clear(pin('RMPFAL'))
            pin_corre('rampa')
            pin_saca('RMPFAL', falta)
        b.while_(falta, vuelta)

    def componer_ranuras():
        """Compone las ranuras pendientes sobre el lienzo y las vacía."""
        _patron_bf.preparar_render(b, Wpx, Hpx)
        # las ranuras de una vuelta son del mismo operador
        pin_pon('MSK', slot(0, SK_SMASK))
        pin_pon('CLN', slot(0, SK_CLIP_NIVEL))
        b.clear(TXA_FBPOS)
        b.clear(Y)
        b.clear(ROWCNT)
        rampa, resto = ptmp('cr_rampa'), ptmp('cr_resto')
        es_rampa(rampa)
        b.is_zero(rampa, resto, PT, SCRATCH)
        b.if_(rampa, componer_rampa)
        b.if_(resto, lambda: b.copy(Hpx, ROWCNT, SCRATCH))
        b.while_(ROWCNT, lambda: (bucle_filas(), b.sub(ROWCNT, 1)))
        for c in (TXA_FBPOS, Y, XCOL, NFORMAS, NPATH):
            b.clear(c)
        for k in range(K):
            for off in (SY0, SY1, WAY, SKIND, SPREF, WLEFT, WREM):
                b.clear(slot(k, off))

    def cabecera_fino():
        b.out_str('BFPTS')

        def pon(x):
            b.out_const(32)
            print_uint(x)
        n = tmp('cf_n')
        for x in (BAPW, BAPH):
            pon(x)
        for f in ('FNP', 'FNH', 'FNX', 'FNA', 'FNW'):
            pin_saca(f, n)
            pon(n)
        pin_corre('fino_alto')
        b.clear(n)
        pin_saca('FNN', n)
        pon(n)
        b.clear(n)
        b.out_const(10)

    def saca_pagina():
        emitir_cabeceras()
        pin_corre('saca_lienzo')

    def renderizar():
        fino, otra = tmp('rd_fino'), tmp('rd_otra')
        b.clear(fino)
        pin_saca('FINO', fino)
        b.is_zero(fino, otra, PT, SCRATCH)

        def baldosa_fina():
            pin_corre('fino_suma')
            b.clear(FN_K)
            pin_saca('FNK', FN_K)

            def acaba():
                cabecera_fino()
                pin_corre('fino_saca')
            b.is_zero(FN_K, G1, PT, SCRATCH)
            b.if_(G1, acaba)

        def primera():
            # hay sitio si no era ya una baldosa y se sabe volver a la página
            b.clear(FN_K)
            b.is_zero(BAW, G1, PT, SCRATCH)
            b.is_nonzero(MODO_RANGO, G2, PT, SCRATCH)
            b.and_(G1, G2, G3, PT)
            # y si no hay que releer medio disco por cada baldosa
            b.clear(G1)
            b.set(G1, FINO_LEE)
            b.clear(G2)
            b.lt(pars.c['PG_LEIDO'], G1, G2, MT0, MT1, MT2, scratch=MT3)
            b.is_zero(G2, G1, PT, SCRATCH)
            b.if_(G1, lambda: b.clear(G3))

            def mira():
                pin_corre('fino_mira')
                b.clear(G4)
                pin_saca('FINO', G4)

                def otra_vez():
                    pin_saca('FNK', FN_K)
                    b.is_zero(FJ_T, G1, PT, SCRATCH)
                    b.if_(G1, avisa)

                def avisa():
                    # por si alguien más quiere ir haciendo baldosas
                    b.out_str('BFFINO ')
                    pin_saca('FNZ', G2)
                    print_uint(G2)
                    b.clear(G2)
                    b.out_const(10)
                    b.read_into(G2)
                    b.clear(G2)
                b.if_(G4, otra_vez)
            b.if_(G3, mira)
            b.is_zero(FN_K, G1, PT, SCRATCH)
            b.if_(G1, saca_pagina)
        b.if_(fino, baldosa_fina)
        b.if_(otra, primera)

        def limpiar_pagina():
            # Reinicia el estado de caminos para la siguiente página.
            b.clear(CAM_ACC_OK)
            b.clear(CAM_ACC_DIRTY)
            b.clear(CAM_BIG)
            b.clear(CAM_MODO_VOLCAR)
            b.clear(NSEG)
            b.clear(PATH_OPEN)
            b.clear(PATH_HAS)
            b.clear(RECT_PENDING)
            b.clear(CWAIT)
            b.clear(NFORMAS)
            b.clear(NPATH)
            for k in range(K):
                b.clear(slot(k, SY0))
                b.clear(slot(k, SY1))
                b.clear(slot(k, WAY))
                b.clear(slot(k, SKIND))
                b.clear(slot(k, SPREF))
            b.clear(Y)
            reiniciar_clip(b)

        limpiar_pagina()

    b.clear(VOLCADO_FIN)

    b.clear(HF1)
    b.copy(RENDERIZAR, HF1, SCRATCH)
    b.if_(HF1, lambda: (lienzo_nuevo(), cam_limpiar_estado()))
    b.while_(LEYENDO, cuerpo_unico)
    texto_suelta()
    b.if_(RENDERIZAR, renderizar)

    def emitir_consulta():
        b.out_str('BFPAG ')
        print_uint(P_NPAGES)
        b.out_const(10)

    b.if_(CONSULTA, emitir_consulta)

    # En modo rangos, emitir un \n extra tras cada respuesta (BFPAG o PPM)
    # para vaciar el buffer de linea de stdout antes de esperar la siguiente
    # orden; el host ignora lineas vacias al leer la respuesta siguiente.
    f_flush_rango = tmp('flush_rango_modo')
    b.clear(f_flush_rango)
    b.copy(MODO_RANGO, f_flush_rango, SCRATCH)

    def vuelca_rango():
        b.out_const(10)

    b.if_(f_flush_rango, vuelca_rango)

    # Con la cabecera corta es una sola página y se acaba.
    # En modo rangos se espera la siguiente orden interactiva por
    # stdin: "PAGINA n\n" mantiene el bucle y reutiliza la caché de Forms;
    # "FIN\n" o EOF lo cierra.
    b.clear(PRIMERA_SES)
    b.clear(ACTIVO)
    b.clear(HF1)
    b.copy(MODO_RANGO, HF1, SCRATCH)

    def siguiente():
        # la página se está repitiendo en fino: va otra baldosa
        def sigue():
            for d, o in ((PAGINA, FN_PAG), (FJ_K, FN_K)):
                b.clear(d)
                b.copy(o, d, SCRATCH)
            b.clear(FJ_T)
            b.set(ACTIVO, 1)
        b.is_nonzero(FN_K, HF2, TB1, SCRATCH)
        b.is_zero(FN_K, HF3, TB1, SCRATCH)
        b.if_(HF2, sigue)
        b.if_(HF3, leer_comando)
    b.if_(HF1, siguiente)
    b.cierra(ACTIVO, paginas)

    # Comprobación de presupuesto de las zonas estáticas autoasignadas: los
    # temporales de tmp() no deben invadir GSTATE_BASE y los de ptmp() deben
    # caber en la franja reservada antes de PTMP_END.
    assert all(TMP_BASE <= v < TMP_LIMITE for v in TEMPS.values()), (
        'temporales tmp() invaden GSTATE_BASE', len(TEMPS),
        max(TEMPS.values(), default=0))
    assert all(PTMP_BASE <= v < PTMP_END for v in PTEMPS.values()), (
        'temporales ptmp() desbordan PTMP_END', len(PTEMPS),
        max(PTEMPS.values(), default=0))

    return b.texto()


# ===========================================================================
# Integración de sombreados, funciones PostScript, patrones y Form XObjects
# ===========================================================================
# Esta sección conecta el lector con los módulos ya existentes:
#   - sombreado.py      LUT 1D, FunctionType 0/2, pintores axial/radial en BF
#                       (con framebuffer o callback `al_pixel(b, M)`).
#   - tipo4_runtime.py  intérprete BF de FunctionType 4 y bytecode de tamaño
#                       fijo con presupuesto de pasos.
#   - formularios.py    PatronTeselado (matriz afín, recursión, color medio y
#                       culling), BaldosaBF + CacheFormas (mosaico axis-aligned
#                       con caché de baldosa y corte subpíxel) y caché de Form.
#   - color_alfa.py     lienzo RGBA premultiplicado 4 celdas/píxel y Mezcla.
#
# `lector.py` (v0.13) sigue sin framebuffer RGB en cinta: el bucle de píxeles
# emite el PPM directo con un bit por forma.  Por eso el pintor de esta capa
# escribe en un `sombreado.Marco` (con `con_fb=True`) o llama a un callback
# `al_pixel(b, M)` listo para conectarse al plano de spans/píxeles del lector
# cuando exista.  El camino por defecto de `construir()` no se toca: todo lo
# nuevo se activa desde `IntegracionSombreados`, `SombreadoPDF`,
# `PatronPDF` y `FormularioPDF`.
#
# Resolución de objetos: `pdfparse.ResolvedorRecursos` (Python) lee los
# diccionarios /Shading, /Pattern, /XObject y /Function, los stream Flate o
# sin filtro, y resuelve /Resources heredados de la página.  Los descriptores
# de esta sección aceptan también diccionarios ya resueltos (útil en pruebas
# y para incrustar el emisor en cualquier otra capa del lector).
# ---------------------------------------------------------------------------


class RecursoNoSoportado(ValueError):
    """Recurso PDF válido pero fuera del subconjunto implementado."""


class PresupuestoPS4Agotado(Exception):
    """El intérprete Type 4 superó el presupuesto de pasos (aborto limpio)."""


PRESUPUESTO_PS4 = int(_sombreado.InterpretePS4('{ }').presupuesto)
PRESUPUESTO_PS4_MAX = 2_000_000
# Límites genéricos de recursos para el intérprete Python de FunctionType 4
# (texto y número de tokens). No dependen del PDF ni de su contenido.
MAX_CARACTERES_FUNC4 = 16_000_000
MAX_TOKENS_FUNC4 = 1_000_000


def _redondear_byte(v):
    v = float(v)
    if v < 0.0:
        v = 0.0
    elif v > 1.0:
        v = 1.0
    return int(_math.floor(v * 255.0 + 0.5))


def _nombre_cs(cs):
    """Nombre normalizado del espacio de color de un sombreado."""
    if isinstance(cs, (list, tuple)) and cs:
        cs = cs[0]
    s = str(cs) if cs is not None else 'DeviceRGB'
    alias = {'G': 'DeviceGray', 'RGB': 'DeviceRGB', 'CMYK': 'DeviceCMYK'}
    return alias.get(s, s)


def _componentes_cs(cs):
    n = _nombre_cs(cs)
    if n == 'DeviceGray':
        return 1
    if n == 'DeviceCMYK':
        return 4
    if n == 'DeviceRGB':
        return 3
    raise RecursoNoSoportado('espacio de color no soportado: %r' % (cs,))


def color_a_bytes(valores, cs='DeviceRGB'):
    """Convierte componentes normalizados 0..1 de un ColorSpace a RGB bytes."""
    n = _nombre_cs(cs)
    vals = list(valores)
    if n == 'DeviceGray':
        g = _redondear_byte(vals[0]) if vals else 0
        return (g, g, g)
    if n == 'DeviceRGB':
        vals = (vals + [0.0, 0.0, 0.0])[:3]
        return tuple(_redondear_byte(v) for v in vals)
    if n == 'DeviceCMYK':
        vals = (vals + [0.0, 0.0, 0.0, 0.0])[:4]
        c, m, y, k = [min(1.0, max(0.0, float(v))) for v in vals]
        return tuple(_redondear_byte((1.0 - v) * (1.0 - k)) for v in (c, m, y))
    raise RecursoNoSoportado('espacio de color no soportado: %r' % (n,))


def _color_norm_a_bytes(cs, vals):
    return color_a_bytes(vals, cs)


def _matriz_identidad():
    return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _componer(A, B):
    return _formularios.componer(A, B)


def _aplicar(M, x, y):
    return _formularios.aplicar(M, x, y)


def _invertir(M):
    return _formularios.invertir(M)


def _vector_por_matriz_lineal(M, dx, dy):
    """Aplica sólo la parte lineal de M (sin traslación)."""
    a, b, c, d, _, _ = M
    return (a * dx + c * dy, b * dx + d * dy)


def _resolver_ref(res, obj):
    """Resuelve ReferenciaPDF encadenadas si `res` es un resolvedor.

    Acota el número de saltos y detecta ciclos por número de objeto (no por
    id() de la referencia), para que un círculo de referencias nunca cuelga.
    """
    if res is None:
        return obj
    vistos = set()
    saltos = 0
    while hasattr(obj, 'num') and hasattr(obj, 'gen') and not isinstance(obj, dict):
        clave = (getattr(obj, 'num', None), getattr(obj, 'gen', None))
        if clave in vistos or saltos >= tarjetas.MAX_RECURSION_REF:
            return None
        vistos.add(clave)
        saltos += 1
        fn = getattr(res, 'resolver', None)
        if fn is None:
            break
        obj = fn(obj)
    return obj


def _dict_de(res, obj):
    """Devuelve (diccionario, objeto_original) de un dict/StreamPDF/referencia."""
    obj = _resolver_ref(res, obj)
    if hasattr(obj, 'dic') and isinstance(getattr(obj, 'dic'), dict):
        return obj.dic, obj
    if isinstance(obj, dict):
        return obj, obj
    return {}, obj


def _datos_stream(res, obj):
    """Bytes descomprimidos de un stream (usa pdfparse o filtros de reserva).

    Con un resolvedor pdfparse/pdf_extra se delega en su `datos_stream`, que
    entiende /Length indirecto, /Filter array, /DecodeParms y predictores.
    Sin resolvedor se aplica la misma cadena con filtros.decodificar_cadena
    (Flate, ASCIIHex, ASCII85, RunLength, LZW y predictor TIFF/PNG).
    """
    obj = _resolver_ref(res, obj)
    if isinstance(obj, (bytes, bytearray)):
        return bytes(obj)
    if res is not None and hasattr(res, 'datos_stream'):
        try:
            return res.datos_stream(obj)
        except Exception:
            pass
    if hasattr(obj, 'datos'):
        datos = bytes(obj.datos)
    elif isinstance(obj, dict):
        datos = b''
        for k in ('_datos', '_stream', 'datos'):
            if k in obj and isinstance(obj[k], (bytes, bytearray)):
                datos = bytes(obj[k])
                break
    else:
        return b''
    dic = obj.dic if hasattr(obj, 'dic') and isinstance(obj.dic, dict) else (
        obj if isinstance(obj, dict) else {})
    filtros_lista = dic.get('Filter')
    if filtros_lista is None:
        return datos
    if isinstance(filtros_lista, str):
        filtros_lista = [filtros_lista]
    elif not isinstance(filtros_lista, list):
        filtros_lista = [filtros_lista]

    def _ref(v):
        return _resolver_ref(res, v) if res is not None else v

    filtros_lista = [_ref(f) for f in filtros_lista]
    parms = _ref(dic.get('DecodeParms'))
    if isinstance(parms, list):
        parms = [_ref(p) for p in parms]
    try:
        return filtros.decodificar_cadena(datos, filtros_lista, parms)
    except Exception:
        return b''


def _metadata_bytes(res, dic):
    """Bytes del stream /Metadata de un Form/patrón (o None si no hay).

    /Metadata es opcional y no afecta al dibujo (ISO 32000-1 14.3.2): se
    resuelve la referencia y se devuelven los bytes decodificados a través
    de `_datos_stream` (con /Filter y /DecodeParms del propio stream).
    """
    if not isinstance(dic, dict) or dic.get('Metadata') is None:
        return None
    obj = _resolver_ref(res, dic.get('Metadata'))
    if obj is None:
        return None
    try:
        return _datos_stream(res, obj)
    except Exception:
        return b''


def _normalizar_grupo_local(g, resolver=None):
    """Normaliza el /Group de un Form como {S,I,K,CS} (o None)."""
    g = _resolver_ref(resolver, g) if resolver is not None else g
    if hasattr(g, 'dic') and isinstance(getattr(g, 'dic'), dict):
        g = g.dic
    if not isinstance(g, dict):
        return None
    s = str(g.get('S', 'Transparency')).lstrip('/')
    if s != 'Transparency':
        return None
    cs = g.get('CS', 'DeviceRGB')
    cs = _resolver_ref(resolver, cs) if resolver is not None else cs
    if isinstance(cs, (list, tuple)) and cs:
        cs = cs[0]
    if isinstance(cs, bytes):
        cs = cs.decode('latin-1', 'ignore')
    cs = str(cs).lstrip('/')
    return {'S': 'Transparency', 'I': bool(g.get('I', False)),
            'K': bool(g.get('K', False)), 'CS': cs}


def _color_vals_rgb(vals, cs_nombre, resolver=None, recursos=None,
                    defecto=(0, 0, 0)):
    """Componentes numéricos de un operador de color a RGB 0..255.

    Respeta espacios Device y, si hay resolvedor, cualquier /ColorSpace del
    recurso activo (Indexed, Separation, DeviceN, ICCBased, Lab, cal...)
    usando `color_pdf.espacio_desde_recurso`.  Si no se puede resolver cae a
    la heurística por número de componentes (1 gris, 3 RGB, 4 CMYK).
    """
    vals = [float(v) for v in vals]
    nombre = str(cs_nombre or 'DeviceRGB').lstrip('/')
    alias = {'G': 'DeviceGray', 'RGB': 'DeviceRGB', 'CMYK': 'DeviceCMYK'}
    nombre = alias.get(nombre, nombre)
    if nombre in ('DeviceGray', 'DeviceRGB', 'DeviceCMYK'):
        try:
            return color_a_bytes(vals, nombre)
        except Exception:
            return tuple(int(c) & 255 for c in defecto[:3])
    if resolver is not None and recursos is not None:
        try:
            obj = None
            if hasattr(resolver, 'colorspace'):
                obj = resolver.colorspace(nombre, recursos)
            elif hasattr(resolver, 'recurso'):
                obj = resolver.recurso(recursos, 'ColorSpace', nombre)
            if obj is not None:
                esp = cp.espacio_desde_recurso(obj, resolver=resolver)
                rgb = esp.resolver(vals)
                return tuple(int(round(float(c))) & 255 for c in rgb[:3])
        except Exception:
            pass
    try:
        if len(vals) == 1:
            return color_a_bytes(vals, 'DeviceGray')
        if len(vals) == 3:
            return color_a_bytes(vals, 'DeviceRGB')
        if len(vals) == 4:
            return color_a_bytes(vals, 'DeviceCMYK')
    except Exception:
        pass
    return tuple(int(c) & 255 for c in defecto[:3])


def _base_cs_patron(cs_nombre, resolver=None, recursos=None):
    """Espacio base de un /ColorSpace /Pattern (array [/Pattern base])."""
    nombre = str(cs_nombre or '').lstrip('/')
    if not nombre:
        return 'DeviceRGB'
    if resolver is not None and recursos is not None:
        try:
            obj = None
            if hasattr(resolver, 'colorspace'):
                obj = resolver.colorspace(nombre, recursos)
            elif hasattr(resolver, 'recurso'):
                obj = resolver.recurso(recursos, 'ColorSpace', nombre)
            if isinstance(obj, (list, tuple)) and obj:
                if str(obj[0]).lstrip('/') == 'Pattern':
                    if len(obj) >= 2:
                        base = obj[1]
                        if isinstance(base, (list, tuple)) and base:
                            return base
                        return str(base).lstrip('/')
                    return 'DeviceRGB'
                return obj
        except Exception:
            pass
    return 'DeviceRGB'


def geometria_pagina(resolver, pagina=1, lado=1000):
    """Geometría efectiva de una página: CropBox∩MediaBox, /Rotate, /UserUnit.

    `resolver` puede ser `pdfparse.ResolvedorRecursos`/`DocumentoPDF` o un
    objeto con `geometria_pagina`/`paginas`.  Devuelve `GeometriaPagina` con
    `.matriz` (a,b,c,d,e,f) que transforma coordenadas PDF (y arriba) a
    píxeles (py hacia abajo), `.ancho_px`/`.alto_px` y `.rotacion`.
    """
    if resolver is not None and hasattr(resolver, 'geometria_pagina'):
        try:
            g = resolver.geometria_pagina(pagina, lado)
            if g is not None:
                return g
        except TypeError:
            try:
                g = resolver.geometria_pagina(pagina)
                if g is not None:
                    return g
            except Exception:
                pass
        except Exception:
            pass
    from pdf_extra import GeometriaPagina
    # Reserva: derivar solo de MediaBox heredada del resolvedor antiguo
    media = (0.0, 0.0, 612.0, 792.0)
    rot = 0
    uu = 1.0
    if resolver is not None and hasattr(resolver, 'paginas'):
        try:
            pags = resolver.paginas()
            if 1 <= pagina <= len(pags):
                _nodo, her = pags[pagina - 1]
                def _val(clave, defecto):
                    v = her.get(clave, defecto)
                    if hasattr(resolver, 'resolver'):
                        v = resolver.resolver(v)
                    return v
                mb = _val('MediaBox', None)
                if isinstance(mb, (list, tuple)) and len(mb) == 4:
                    nums = []
                    for v in mb:
                        if hasattr(resolver, 'resolver'):
                            v = resolver.resolver(v)
                        if isinstance(v, (int, float)) and not isinstance(v, bool):
                            nums.append(float(v))
                    if len(nums) == 4:
                        x0, y0, x1, y1 = nums
                        if x0 > x1:
                            x0, x1 = x1, x0
                        if y0 > y1:
                            y0, y1 = y1, y0
                        if x1 > x0 and y1 > y0:
                            media = (x0, y0, x1, y1)
                r = _val('Rotate', 0)
                if isinstance(r, (int, float)) and not isinstance(r, bool):
                    rot = int(round(float(r) / 90.0)) * 90 % 360
                u = _val('UserUnit', 1)
                if isinstance(u, (int, float)) and not isinstance(u, bool) and u > 0:
                    uu = float(u)
        except Exception:
            pass
    return GeometriaPagina(media, media, rot, uu, lado)


def matriz_pagina_a_pixeles(resolver_o_geom, pagina=1, lado=1000):
    """Matriz (a,b,c,d,e,f) de una página: px=a*x+c*y+e, py=b*x+d*y+f."""
    if hasattr(resolver_o_geom, 'matriz'):
        return resolver_o_geom.matriz
    return geometria_pagina(resolver_o_geom, pagina, lado).matriz


def contenido_pagina(resolver, pagina=1, separar=False):
    """Bytes decodificados y concatenados de /Contents para `pagina` (1..N).

    Usa la cadena completa de filtros de pdf_extra (Flate, ASCIIHex, ASCII85,
    RunLength, LZW y predictores) y devuelve b'' ante cifrado o error.
    """
    if resolver is not None and hasattr(resolver, 'contenido_pagina'):
        try:
            return resolver.contenido_pagina(pagina, separar=separar)
        except TypeError:
            return resolver.contenido_pagina(pagina)
        except Exception:
            return b''
    return b''


def _color_bytes_de_salida(vals, cs):
    comps = _componentes_cs(cs)
    vals = list(vals)
    if len(vals) < comps:
        vals = vals + [0.0] * (comps - len(vals))
    return color_a_bytes(vals[:comps], cs)


def _interpolar_lut(lut, u):
    """Interpola una LUT RGB de 256 paradas en u in [0,1]."""
    if u <= 0.0:
        return lut[0]
    if u >= 1.0:
        return lut[-1]
    p = u * 255.0
    i = int(_math.floor(p))
    if i >= 255:
        return lut[255]
    frac = p - i
    a = lut[i]
    b = lut[i + 1]
    return tuple(int(_math.floor(a[k] + (b[k] - a[k]) * frac + 0.5))
                 for k in range(3))


def _presupuesto_para(tamano, base=None):
    if base is not None:
        return int(base)
    return max(PRESUPUESTO_PS4, min(PRESUPUESTO_PS4_MAX, 20000 * max(1, tamano)))


def _compilar_ps4(texto):
    """Tokeniza/estructura el texto PostScript de FunctionType 4.

    Devuelve una lista anidada: literales int/float y cadenas de operador o
    procedimientos `('proc', lista)`.  Lanza PresupuestoPS4Agotado si el
    texto excede los límites genéricos MAX_CARACTERES_FUNC4 o
    MAX_TOKENS_FUNC4 (recursos, no contenido).  La validación de tamaño del
    intérprete BF se hace aparte con `tipo4_runtime`.
    """
    if isinstance(texto, (bytes, bytearray)):
        texto = bytes(texto).decode('latin-1')
    if len(texto) > MAX_CARACTERES_FUNC4:
        raise PresupuestoPS4Agotado('texto Type4 demasiado grande (%d bytes)'
                                    % len(texto))
    limpio = _re.sub(r'%[^\r\n]*', ' ', texto)
    piezas = []
    for _m in _re.finditer(r'[{}]|[^\s{}]+', limpio):
        if len(piezas) >= MAX_TOKENS_FUNC4:
            raise PresupuestoPS4Agotado('Type4 con más de %d tokens'
                                        % MAX_TOKENS_FUNC4)
        piezas.append(_m.group(0))
    pila = [[]]
    for tok in piezas:
        if tok == '{':
            if len(pila) >= tarjetas.MAX_PS4_PROF:
                raise PresupuestoPS4Agotado('Type4 con anidamiento excesivo')
            pila.append([])
        elif tok == '}':
            if len(pila) < 2:
                raise ValueError('FunctionType 4: llave de cierre sin abrir')
            proc = pila.pop()
            pila[-1].append(('proc', proc))
        else:
            if tok == 'true':
                pila[-1].append(('lit', True))
            elif tok == 'false':
                pila[-1].append(('lit', False))
            elif _re.match(r'^[+-]?\d+$', tok):
                pila[-1].append(('lit', int(tok)))
            elif _re.match(r'^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$', tok):
                pila[-1].append(('lit', float(tok)))
            else:
                pila[-1].append(('op', tok))
    if len(pila) != 1:
        raise ValueError('FunctionType 4: procedimiento sin cerrar')
    return pila[0]


def _tipo_ps(v):
    if isinstance(v, bool):
        return 'bool'
    if isinstance(v, int):
        return 'int'
    if isinstance(v, float):
        return 'real'
    return 'otro'


def _igual_ps(a, b):
    if _tipo_ps(a) != _tipo_ps(b):
        return False
    return a == b


def _trunc_ps(v):
    return int(v / 1)


def _round_ps(v):
    return int(_math.floor(v + 0.5)) if v >= 0 else int(_math.ceil(v - 0.5))


def ejecutar_ps4(texto, entradas=(), presupuesto=None, n_salidas=1,
                 max_tokens=None):
    """Intérprete de FunctionType 4 en Python con pila, tipos y presupuesto.

    Semilla de referencia para el intérprete BF de `tipo4_runtime.py` (que
    tiene tamaño fijo y bytecode en cinta) y evaluador de los sombreados de
    este módulo.  Devuelve `(ok, salida, pasos, motivo)`: si se agota el
    presupuesto o hay error de pila/operador, `ok` es False y `salida` es
    `[0.0]*n_salidas` (aborto limpio, nunca se cuelga).  Cubre los ~42
    operadores de ISO 32000-1 §7.10.5, incluidos sin/cos/atan en grados,
    exp/ln/log/sqrt, floor/ceiling/round/truncate, cvi/cvr, copy/index/roll,
    if/ifelse y repeat (extensión admitida con presupuesto).
    """
    if presupuesto is None:
        presupuesto = PRESUPUESTO_PS4
    pasos = [0]
    max_bits = tarjetas.MAX_PS4_BITS

    def revisa_pila():
        # Los enteros de PostScript pueden crecer sin límite con bucles de
        # `mul`/`bitshift`; un hostil intentaría agotar la memoria.  Se
        # acota el tamaño de cada entero y se rechazan reales no finitos.
        for _v in pila:
            if isinstance(_v, (bool, tuple, list, bytearray, bytes)):
                continue
            if isinstance(_v, int):
                if _v.bit_length() > max_bits:
                    raise ValueError('entero Type4 excesivo (%d bits)'
                                     % _v.bit_length())
            elif isinstance(_v, float):
                if not _math.isfinite(_v) or abs(_v) > 1e300:
                    raise ValueError('real Type4 fuera de rango')

    def paso():
        pasos[0] += 1
        if pasos[0] > presupuesto:
            raise PresupuestoPS4Agotado('presupuesto %d pasos' % presupuesto)
        revisa_pila()

    try:
        programa = _compilar_ps4(texto)
    except PresupuestoPS4Agotado as exc:
        return False, [0.0] * n_salidas, 0, str(exc)
    except Exception as exc:
        return False, [0.0] * n_salidas, 0, str(exc)

    if len(programa) == 1 and isinstance(programa[0], tuple) and \
            programa[0][0] == 'proc':
        # Un FunctionType 4 suele venir envuelto en un único `{ ... }`.
        programa = programa[0][1]
    pila = list(entradas)
    max_pila = tarjetas.MAX_PS4_PILA
    prof = [0]

    class _SalirPS4(Exception):
        pass
    if len(pila) > max_pila:
        return False, [0.0] * n_salidas, 0, 'pila inicial demasiado grande'

    def pop():
        if not pila:
            raise ValueError('pila vacía (underflow)')
        return pila.pop()

    def pop_num():
        v = pop()
        if isinstance(v, bool):
            return 1.0 if v else 0.0
        if not isinstance(v, (int, float)):
            raise ValueError('se esperaba número')
        return v

    def pop_int():
        v = pop()
        if isinstance(v, bool):
            return 1 if v else 0
        if not isinstance(v, (int, float)):
            raise ValueError('se esperaba entero')
        return _trunc_ps(v)

    def ejecuta(codigo):
        prof[0] += 1
        if prof[0] > tarjetas.MAX_PS4_PROF:
            prof[0] -= 1
            raise PresupuestoPS4Agotado('anidamiento Type4 excesivo')
        try:
            ejecuta_cuerpo(codigo)
        finally:
            prof[0] -= 1

    def ejecuta_cuerpo(codigo):
        for tipo, val in codigo:
            paso()
            if len(pila) > max_pila:
                raise ValueError('pila Type4 excede el tope (%d)' % max_pila)
            if tipo == 'lit':
                pila.append(val)
            elif tipo == 'proc':
                pila.append(('__proc__', val))
            else:
                op = val
                if op == 'add':
                    b = pop_num(); a = pop_num(); pila.append(a + b)
                elif op == 'sub':
                    b = pop_num(); a = pop_num(); pila.append(a - b)
                elif op == 'mul':
                    b = pop_num(); a = pop_num(); pila.append(a * b)
                elif op == 'div':
                    b = pop_num(); a = pop_num()
                    pila.append(0.0 if b == 0 else float(a) / b)
                elif op == 'idiv':
                    b = pop_num(); a = pop_num()
                    pila.append(0 if b == 0 else int(a / b))
                elif op == 'mod':
                    b = pop_num(); a = pop_num()
                    if b == 0:
                        pila.append(0)
                    else:
                        q = int(a / b)
                        pila.append(a - q * b)
                elif op == 'neg':
                    pila.append(-pop_num())
                elif op == 'abs':
                    pila.append(abs(pop_num()))
                elif op == 'sqrt':
                    v = pop_num()
                    pila.append(_math.sqrt(v) if v >= 0 else 0.0)
                elif op == 'sin':
                    pila.append(_math.sin(_math.radians(pop_num())))
                elif op == 'cos':
                    pila.append(_math.cos(_math.radians(pop_num())))
                elif op == 'atan':
                    den = pop_num(); num = pop_num()
                    if num == 0 and den == 0:
                        pila.append(0.0)
                    else:
                        pila.append(_math.degrees(_math.atan2(num, den)) % 360.0)
                elif op == 'exp':
                    v = pop_num()
                    try:
                        pila.append(_math.exp(v))
                    except OverflowError:
                        pila.append(0.0)
                elif op == 'ln':
                    v = pop_num()
                    pila.append(_math.log(v) if v > 0 else 0.0)
                elif op == 'log':
                    v = pop_num()
                    pila.append(_math.log10(v) if v > 0 else 0.0)
                elif op == 'ceiling':
                    pila.append(int(_math.ceil(pop_num())))
                elif op == 'floor':
                    pila.append(int(_math.floor(pop_num())))
                elif op == 'round':
                    pila.append(_round_ps(pop_num()))
                elif op == 'truncate':
                    pila.append(_trunc_ps(pop_num()))
                elif op == 'cvi':
                    pila.append(_trunc_ps(pop_num()))
                elif op == 'cvr':
                    pila.append(float(pop_num()))
                elif op == 'eq':
                    b = pop(); a = pop(); pila.append(_igual_ps(a, b))
                elif op == 'ne':
                    b = pop(); a = pop(); pila.append(not _igual_ps(a, b))
                elif op == 'gt':
                    b = pop_num(); a = pop_num(); pila.append(a > b)
                elif op == 'ge':
                    b = pop_num(); a = pop_num(); pila.append(a >= b)
                elif op == 'lt':
                    b = pop_num(); a = pop_num(); pila.append(a < b)
                elif op == 'le':
                    b = pop_num(); a = pop_num(); pila.append(a <= b)
                elif op == 'and':
                    b = pop_num(); a = pop_num()
                    if isinstance(a, int) or isinstance(b, int):
                        pila.append(int(a) & int(b))
                    else:
                        pila.append(int(a) & int(b))
                elif op == 'or':
                    b = pop_num(); a = pop_num(); pila.append(int(a) | int(b))
                elif op == 'xor':
                    b = pop_num(); a = pop_num(); pila.append(int(a) ^ int(b))
                elif op == 'not':
                    v = pop()
                    if isinstance(v, bool):
                        pila.append(not v)
                    else:
                        pila.append(~int(v))
                elif op == 'true':
                    pila.append(True)
                elif op == 'false':
                    pila.append(False)
                elif op == 'bitshift':
                    b = pop_int(); a = pop_int()
                    if abs(b) > 4096:
                        raise ValueError('bitshift fuera de rango')
                    pila.append(a << b if b >= 0 else a >> (-b))
                elif op == 'dup':
                    if not pila:
                        raise ValueError('dup con pila vacía')
                    pila.append(pila[-1])
                elif op == 'exch':
                    if len(pila) < 2:
                        raise ValueError('exch underflow')
                    pila[-1], pila[-2] = pila[-2], pila[-1]
                elif op == 'pop':
                    pop()
                elif op == 'clear':
                    pila.clear()
                elif op == 'count':
                    pila.append(len(pila))
                elif op == 'copy':
                    n = pop_int()
                    if n < 0 or n > len(pila):
                        raise ValueError('copy fuera de rango')
                    if n:
                        if len(pila) + n > max_pila:
                            raise ValueError('pila Type4 excede el tope (%d)' % max_pila)
                        pila.extend(pila[-n:])
                elif op == 'index':
                    n = pop_int()
                    if n < 0 or n >= len(pila):
                        raise ValueError('index fuera de rango')
                    pila.append(pila[-1 - n])
                elif op == 'roll':
                    j = pop_int(); n = pop_int()
                    if n < 0 or n > len(pila):
                        raise ValueError('roll fuera de rango')
                    if n:
                        j %= n
                        seg = pila[-n:]
                        pila[-n:] = seg[-j:] + seg[:-j] if j else seg
                elif op in ('if', 'ifelse'):
                    if op == 'if':
                        proc = pop()
                        cond = pop()
                        if cond and isinstance(proc, tuple) and proc[0] == '__proc__':
                            ejecuta(proc[1])
                    else:
                        proc2 = pop(); proc1 = pop(); cond = pop()
                        rama = proc1 if cond else proc2
                        if isinstance(rama, tuple) and rama[0] == '__proc__':
                            ejecuta(rama[1])
                elif op == 'repeat':
                    proc = pop(); veces = pop_int()
                    if veces > 0 and isinstance(proc, tuple) and proc[0] == '__proc__':
                        try:
                            for _ in range(veces):
                                paso()
                                ejecuta(proc[1])
                        except _SalirPS4:
                            pass
                elif op == 'for':
                    proc = pop()
                    limite = pop_num()
                    inc = pop_num()
                    cur = pop_num()
                    if not (isinstance(proc, tuple) and proc[0] == '__proc__'):
                        raise ValueError('for sin procedimiento')
                    try:
                        while ((inc >= 0 and cur <= limite) or
                               (inc < 0 and cur >= limite)):
                            if len(pila) >= max_pila:
                                raise ValueError('pila Type4 excede el tope (%d)'
                                                 % max_pila)
                            pila.append(cur)
                            paso()
                            ejecuta(proc[1])
                            cur = cur + inc
                            if not isinstance(cur, (int, float)):
                                raise ValueError('for con paso no numérico')
                            if isinstance(cur, float) and not _math.isfinite(cur):
                                raise ValueError('for con paso no finito')
                    except _SalirPS4:
                        pass
                elif op == 'forall':
                    proc = pop()
                    cont = pop()
                    if not (isinstance(proc, tuple) and proc[0] == '__proc__'):
                        raise ValueError('forall sin procedimiento')
                    if not isinstance(cont, (list, bytearray)):
                        raise ValueError('forall sobre objeto no iterable')
                    try:
                        for elem in cont:
                            if len(pila) >= max_pila:
                                raise ValueError('pila Type4 excede el tope (%d)'
                                                 % max_pila)
                            pila.append(elem)
                            paso()
                            ejecuta(proc[1])
                    except _SalirPS4:
                        pass
                elif op == 'loop':
                    proc = pop()
                    if not (isinstance(proc, tuple) and proc[0] == '__proc__'):
                        raise ValueError('loop sin procedimiento')
                    try:
                        while True:
                            paso()
                            ejecuta(proc[1])
                    except _SalirPS4:
                        pass
                elif op == 'exit':
                    raise _SalirPS4()
                elif op == 'array':
                    n = pop_int()
                    if n < 0 or n > 65536:
                        raise ValueError('array con tamaño fuera de rango')
                    if len(pila) >= max_pila:
                        raise ValueError('pila Type4 excede el tope (%d)'
                                         % max_pila)
                    pila.append([0] * n)
                elif op == 'string':
                    n = pop_int()
                    if n < 0 or n > 65536:
                        raise ValueError('string con tamaño fuera de rango')
                    if len(pila) >= max_pila:
                        raise ValueError('pila Type4 excede el tope (%d)'
                                         % max_pila)
                    pila.append(bytearray(n))
                elif op == 'length':
                    cont = pop()
                    if not isinstance(cont, (list, bytearray, bytes, tuple)):
                        raise ValueError('length sobre objeto no soportado')
                    pila.append(len(cont))
                elif op == 'get':
                    idx = pop_int()
                    cont = pop()
                    if not isinstance(cont, (list, bytearray, bytes)):
                        raise ValueError('get sobre objeto no soportado')
                    if idx < 0 or idx >= len(cont):
                        raise ValueError('get fuera de rango')
                    pila.append(cont[idx])
                elif op == 'put':
                    valor = pop()
                    idx = pop_int()
                    cont = pop()
                    if not isinstance(cont, (list, bytearray)):
                        raise ValueError('put sobre objeto no soportado')
                    if idx < 0 or idx >= len(cont):
                        raise ValueError('put fuera de rango')
                    if isinstance(cont, bytearray):
                        if isinstance(valor, bool) or not isinstance(
                                valor, (int, float)):
                            raise ValueError('put de string no entero')
                        iv = _trunc_ps(valor)
                        if iv < 0 or iv > 255:
                            raise ValueError('put de string fuera de 0..255')
                        cont[idx] = iv
                    else:
                        cont[idx] = valor
                else:
                    raise ValueError('operador Type4 no soportado: %r' % (op,))
        return pila

    try:
        ejecuta(programa)
        revisa_pila()
    except PresupuestoPS4Agotado as exc:
        return False, [0.0] * n_salidas, pasos[0], str(exc)
    except Exception as exc:
        return False, [0.0] * n_salidas, pasos[0], str(exc)
    if n_salidas <= 0:
        return True, [], pasos[0], ''
    if len(pila) < n_salidas:
        return False, [0.0] * n_salidas, pasos[0], 'faltan salidas en la pila'
    sal = pila[-n_salidas:]
    res = []
    for v in sal:
        if isinstance(v, bool):
            res.append(1.0 if v else 0.0)
        elif isinstance(v, (int, float)):
            res.append(float(v))
        else:
            res.append(0.0)
    return True, res, pasos[0], ''


def compatible_tipo4_bf(texto):
    """Valida si el texto cabe en el intérprete BF de `tipo4_runtime.py`.

    Devuelve `(ok, motivo, celdas)`.  `tipo4_runtime.codificar_programa`
    aplica límites genéricos de recursos (MAXPC celdas de bytecode,
    MAX_TEXTO/MAX_TOKENS/MAX_ANIDAMIENTO); el intérprete BF tiene handlers
    activos para los 45 opcodes de OPS (incluidos div/idiv/mod, sqrt,
    sin/cos/atan, exp/ln/log, floor/ceiling/round, truncate/cvi/cvr,
    copy/index/roll, comparaciones, lógicos, if/ifelse/repeat, true/false y
    pila).  Se devuelve False solo si el texto supera esos límites, el
    bytecode no cabe o la sintaxis es inválida, sin ejecutar nada.  El
    presupuesto de pasos se comprueba aparte con `presupuesto_func4_bf`.
    """
    if isinstance(texto, (bytes, bytearray)):
        texto = bytes(texto).decode('latin-1')
    if len(texto) > _tipo4.MAX_TEXTO:
        return False, 'texto demasiado grande para bytecode BF', 0
    try:
        celdas = _tipo4.codificar_programa(texto)
    except _tipo4.ProgramaDemasiadoGrande as exc:
        return False, 'ProgramaDemasiadoGrande: %s' % exc, _tipo4.MAXPC
    except Exception as exc:
        return False, str(exc), 0
    return True, '', len(celdas)


def presupuesto_func4_bf(texto, max_pasos=_tipo4.PRESUPUESTO):
    """Estima si una FunctionType 4 cabe en el intérprete BF con presupuesto.

    Devuelve un dict con `compatible` (bool), `celdas`, `motivo` y
    `presupuesto` (pasos del intérprete BF).  El lector puede comprobar esto
    antes de compilar/emitir y omitir la función si supera los límites
    genéricos de recursos (tamaño, tokens, bytecode o anidamiento), dejando
    la página sin colgarse.
    """
    ok, motivo, celdas = compatible_tipo4_bf(texto)
    return {'compatible': ok, 'celdas': celdas, 'motivo': motivo,
            'presupuesto': int(max_pasos)}


class FuncionPDF:
    """Función de sombreado PDF: FunctionType 0, 2, 3 o 4.

    `dic` puede ser un diccionario ya resuelto o un StreamPDF/referencia;
    `resolver` es opcional (p. ej. `pdfparse.ResolvedorRecursos`) para leer
    los streams y subfunciones por referencia indirecta.  `evaluar()` es la
    referencia Python con la misma semántica que el intérprete de runtime;
    `compatible_bf`/`presupuesto_bf` delegan en `tipo4_runtime.py`.
    """

    def __init__(self, dic, resolver=None, presupuesto=None, _prof=0, _vistos=None):
        self.resolver = resolver
        self._prof = _prof
        self._vistos = set(_vistos or ())
        if _prof > 16:
            raise RecursoNoSoportado('FuncionPDF anidada demasiado profunda')
        self.bruto = _resolver_ref(resolver, dic)
        d, self.obj = _dict_de(resolver, dic)
        if id(d) in self._vistos:
            raise RecursoNoSoportado('FuncionPDF circular')
        self._vistos.add(id(d))
        self.dic = d
        self.presupuesto_base = presupuesto
        try:
            self.tipo = int(_resolver_ref(resolver, d.get('FunctionType', 2)))
        except (TypeError, ValueError):
            raise RecursoNoSoportado('FunctionType inválido: %r'
                                     % (d.get('FunctionType'),))
        self.range = self._pares(d.get('Range'))
        self.domain = self._lista(d.get('Domain', [0.0, 1.0]))
        self.omitida = False
        self.motivo_omision = ''
        self._samples_info = None
        if self.tipo == 0:
            self._cargar_tipo0()
        elif self.tipo == 2:
            self.c0 = self._lista(d.get('C0', [0.0]))
            self.c1 = self._lista(d.get('C1', [1.0]))
            self.n = float(_resolver_ref(resolver, d.get('N', 1)))
        elif self.tipo == 3:
            self.bounds = self._lista(d.get('Bounds', []))
            fns = _resolver_ref(resolver, d.get('Functions', [])) or []
            if not isinstance(fns, (list, tuple)):
                fns = [fns]
            if len(fns) > 256:
                raise RecursoNoSoportado('FuncionPDF tipo 3 con demasiadas subfunciones')
            self.subfunciones = [FuncionPDF(f, resolver, presupuesto,
                                             _prof=self._prof + 1,
                                             _vistos=self._vistos)
                                 for f in fns]
            self.encode = self._lista(d.get('Encode'))
            if not self.encode:
                self.encode = []
                for sf in self.subfunciones:
                    self.encode.extend([sf.domain[0] if len(sf.domain) > 1 else 0.0,
                                        sf.domain[1] if len(sf.domain) > 1 else 1.0])
        elif self.tipo == 4:
            self.texto = _datos_stream(resolver, dic)
            if not self.texto:
                # también admite {'_datos': bytes} o {'_texto': str}
                self.texto = (d.get('_datos') or d.get('_stream') or
                              d.get('_texto') or '')
            if isinstance(self.texto, (bytes, bytearray)):
                self.texto = bytes(self.texto).decode('latin-1')
            self.presupuesto_bf = presupuesto_func4_bf(self.texto)
        else:
            raise RecursoNoSoportado('FunctionType %r no soportado' % self.tipo)

    def _resolver(self, obj):
        return _resolver_ref(self.resolver, obj)

    def _lista(self, obj):
        obj = self._resolver(obj)
        if obj is None:
            return []
        if isinstance(obj, (list, tuple)):
            sal = []
            for v in obj:
                v = self._resolver(v)
                sal.append(float(v))
            return sal
        return [float(obj)]

    def _pares(self, obj):
        lst = self._lista(obj)
        return [(lst[i], lst[i + 1]) for i in range(0, len(lst) - 1, 2)]

    def _cargar_tipo0(self):
        d = self.dic
        self.size = [int(self._resolver(v)) for v in
                     (self._resolver(d.get('Size', [1])) or [1])]
        self.bits = int(self._resolver(d.get('BitsPerSample', 8)))
        if self.bits not in (1, 2, 4, 8, 12, 16, 24, 32):
            raise RecursoNoSoportado('BitsPerSample %r no soportado' % self.bits)
        self.dims = len(self.size)
        if self.dims not in (1, 2):
            raise RecursoNoSoportado('FunctionType 0 con %d dimensiones'
                                     % self.dims)
        if not self.range:
            raise RecursoNoSoportado('FunctionType 0 sin /Range')
        self.n_comp = len(self.range)
        enc = self._lista(d.get('Encode'))
        if not enc:
            enc = []
            for s in self.size:
                enc.extend([0.0, float(s - 1)])
        self.encode = enc
        dec = self._lista(d.get('Decode'))
        if not dec:
            dec = []
            for lo, hi in self.range:
                dec.extend([lo, hi])
        self.decode = dec
        datos = _datos_stream(self.resolver, self.obj if self.obj is not None
                              else self.bruto)
        if not datos and isinstance(d, dict):
            datos = _datos_stream(self.resolver, d)
        self.stream_datos = datos
        total = 1
        for s in self.size:
            if s <= 0 or s > 4096:
                raise RecursoNoSoportado('FunctionType 0 con /Size fuera de rango')
            total *= s
            if total > tarjetas.MAX_FUNC0_MUESTRAS:
                raise RecursoNoSoportado('FunctionType 0 demasiado grande')
        total *= self.n_comp
        if total > tarjetas.MAX_FUNC0_MUESTRAS:
            raise RecursoNoSoportado('FunctionType 0 demasiado grande')
        valor_max = (1 << self.bits) - 1 if self.bits < 32 else 0xFFFFFFFF
        muestras = []
        bitpos = 0
        for _ in range(total):
            v = 0
            for _b in range(self.bits):
                byte_i = bitpos >> 3
                bit_i = 7 - (bitpos & 7)
                byte_v = datos[byte_i] if byte_i < len(datos) else 0
                v = (v << 1) | ((byte_v >> bit_i) & 1)
                bitpos += 1
            muestras.append(v / float(valor_max) if valor_max else 0.0)
        self.muestras = muestras
        self.muestras_norm = []
        for i in range(total // max(1, self.n_comp)):
            fila = muestras[i * self.n_comp:(i + 1) * self.n_comp]
            self.muestras_norm.append(tuple(fila))

    def compatible_bf(self):
        if self.tipo == 4:
            return self.presupuesto_bf['compatible']
        return self.tipo in (0, 2, 3)

    def evaluar(self, entradas, presupuesto=None):
        """Evalúa la función; devuelve una lista de componentes reales.

        Para Type 0/2/3 el coste es acotado.  Type 4 llama al intérprete con
        presupuesto (o usa `presupuesto_bf` si es el camino BF) y aborta
        limpiamente devolviendo ceros si se agota o hay error.
        """
        if not isinstance(entradas, (list, tuple)):
            entradas = [entradas]
        entradas = [float(v) for v in entradas]
        if self.tipo == 4:
            n_sal = len(self.range) if self.range else max(1, len(entradas))
            pres = presupuesto
            if pres is None:
                pres = self.presupuesto_base
            if pres is None:
                pres = (self.presupuesto_bf['presupuesto']
                        if self.presupuesto_bf.get('compatible')
                        else PRESUPUESTO_PS4_MAX)
            # Si el evaluador BF abortaría por operador no implementado, se
            # mantiene el resultado de referencia Python salvo que el
            # llamador pida estrictamente el camino BF con `solo_bf=True`.
            ok, sal, _, _ = ejecutar_ps4(self.texto, entradas, pres, n_sal)
            if not ok:
                self.omitida = True
                return [0.0] * n_sal
            return sal
        if self.tipo == 2:
            x = entradas[0] if entradas else 0.0
            d0, d1 = (self.domain + [0.0, 1.0])[:2]
            xc = min(d1, max(d0, x))
            potencia = 1.0 if self.n == 0 else (xc ** self.n if self.n != int(self.n)
                                                else xc ** int(self.n))
            n_comp = max(len(self.c0), len(self.c1))
            c0 = (self.c0 + [0.0] * n_comp)[:n_comp]
            c1 = (self.c1 + [1.0] * n_comp)[:n_comp]
            sal = [a + potencia * (b - a) for a, b in zip(c0, c1)]
            return self._limitar_range(sal)
        if self.tipo == 0:
            return self._evaluar_tipo0(entradas)
        if self.tipo == 3:
            x = entradas[0] if entradas else 0.0
            d0, d1 = (self.domain + [0.0, 1.0])[:2]
            xc = min(d1, max(d0, x))
            idx = 0
            k = len(self.subfunciones)
            while idx < len(self.bounds) and xc >= self.bounds[idx]:
                idx += 1
            idx = min(idx, k - 1)
            prev = self.bounds[idx - 1] if idx > 0 else d0
            nxt = self.bounds[idx] if idx < len(self.bounds) else d1
            if k == 0:
                return [0.0] * max(1, len(self.range))
            e0 = self.encode[2 * idx] if 2 * idx < len(self.encode) else 0.0
            e1 = self.encode[2 * idx + 1] if 2 * idx + 1 < len(self.encode) else 1.0
            if nxt == prev:
                sub_in = e0
            else:
                sub_in = e0 + (xc - prev) * (e1 - e0) / (nxt - prev)
            sal = self.subfunciones[idx].evaluar([sub_in])
            if len(sal) < len(self.range):
                sal = sal + [0.0] * (len(self.range) - len(sal))
            return self._limitar_range(sal[:len(self.range)] if self.range else sal)
        raise RecursoNoSoportado('FunctionType %r' % self.tipo)

    def _limitar_range(self, sal):
        if not self.range:
            return sal
        out = []
        for i, (lo, hi) in enumerate(self.range):
            v = sal[i] if i < len(sal) else 0.0
            out.append(min(hi, max(lo, v)))
        return out

    def _evaluar_tipo0(self, entradas):
        # Normaliza y codifica cada dimensión al rango de índices de muestra.
        dims = self.dims
        xs = []
        for i in range(dims):
            v = entradas[i] if i < len(entradas) else 0.0
            d0 = self.domain[2 * i] if 2 * i < len(self.domain) else 0.0
            d1 = self.domain[2 * i + 1] if 2 * i + 1 < len(self.domain) else 1.0
            vc = min(d1, max(d0, v))
            e0 = self.encode[2 * i] if 2 * i < len(self.encode) else 0.0
            e1 = self.encode[2 * i + 1] if 2 * i + 1 < len(self.encode) else self.size[i] - 1
            if d1 == d0:
                e = e0
            else:
                e = e0 + (vc - d0) * (e1 - e0) / (d1 - d0)
            emax = self.size[i] - 1
            e = min(float(emax), max(0.0, e))
            i0 = int(_math.floor(e))
            i1 = min(emax, i0 + 1)
            xs.append((i0, i1, e - i0))
        sal = [0.0] * self.n_comp
        # hasta 2 dimensiones: 4 esquinas, interpolación multilineal
        if dims == 1:
            i0, i1, f = xs[0]
            for c in range(self.n_comp):
                s = (self._muestra(i0, c) * (1 - f) + self._muestra(i1, c) * f)
                sal[c] = self._decodifica(s, c)
        else:
            (x0, x1, fx), (y0, y1, fy) = xs
            for c in range(self.n_comp):
                s00 = self._muestra(x0, c, y0)
                s10 = self._muestra(x1, c, y0)
                s01 = self._muestra(x0, c, y1)
                s11 = self._muestra(x1, c, y1)
                sx0 = s00 * (1 - fx) + s10 * fx
                sx1 = s01 * (1 - fx) + s11 * fx
                s = sx0 * (1 - fy) + sx1 * fy
                sal[c] = self._decodifica(s, c)
        return self._limitar_range(sal)

    def _muestra(self, ix, comp, iy=None):
        if self.dims == 1:
            idx = ix * self.n_comp + comp
        else:
            idx = ((iy * self.size[0] + ix) * self.n_comp) + comp
        return self.muestras[idx] if 0 <= idx < len(self.muestras) else 0.0

    def _decodifica(self, s, comp):
        lo = self.decode[2 * comp] if 2 * comp < len(self.decode) else 0.0
        hi = self.decode[2 * comp + 1] if 2 * comp + 1 < len(self.decode) else 1.0
        return lo + s * (hi - lo)

    def evaluar_rgb(self, entradas, cs='DeviceRGB', presupuesto=None):
        vals = self.evaluar(entradas, presupuesto)
        return _color_bytes_de_salida(vals, cs)

    def lut_rgb(self, cs='DeviceRGB', paradas=256, dominio=None, presupuesto=None):
        """LUT 1D RGB de `paradas` muestras sobre `dominio` (por defecto Domain)."""
        n = len(self.range) if self.range else 1
        if dominio is None:
            dominio = (self.domain[0], self.domain[1]) if len(self.domain) >= 2 else (0.0, 1.0)
        lut = []
        d0, d1 = dominio
        for i in range(paradas):
            u = i / float(max(1, paradas - 1))
            x = d0 + (d1 - d0) * u
            vals = self.evaluar([x], presupuesto)
            lut.append(_color_bytes_de_salida(vals, cs))
        return lut


def _cargar_lut_en_bf(b, M, lut):
    """Escribe las 256 paradas RGB en M.lut y fija M.lut_const."""
    constante = all(tuple(c) == tuple(lut[0]) for c in lut)
    for i in range(256):
        r, g, bl = lut[i]
        b.set(M.lut + 3 * i, int(r) & 0xFF)
        b.set(M.lut + 3 * i + 1, int(g) & 0xFF)
        b.set(M.lut + 3 * i + 2, int(bl) & 0xFF)
    b.clear(M.lut_const)
    if constante:
        b.set(M.lut_const, 1)
    return constante


def emitir_func4_runtime_bf(b, texto, entradas=(), presupuesto=None,
                            disposicion=None):
    """Emite el intérprete BF de FunctionType 4 con presupuesto de pasos.

    Usa `tipo4_runtime.construir`: el texto PostScript se codifica a bytecode
    de cinta (tamaño fijo del intérprete, no se especializa en Python) y se
    ejecuta en runtime con pila de 16 y presupuesto `presupuesto` (por
    defecto `tipo4_runtime.PRESUPUESTO`).  Lanza `RecursoNoSoportado` si el
    programa supera los límites genéricos de `tipo4_runtime` (MAXPC celdas,
    tamaño/tokens) o si `texto` no es válido; el llamador puede comprobar
    antes `presupuesto_func4_bf(texto)` y omitir el sombreado si no cabe.
    Devuelve la `Disposicion` para leer `ABORTO`, `SP` y `RES`.
    """
    if isinstance(texto, (bytes, bytearray)):
        texto = bytes(texto).decode('latin-1')
    if presupuesto is None:
        presupuesto = _tipo4.PRESUPUESTO
    info = presupuesto_func4_bf(texto, presupuesto)
    if not info['compatible']:
        raise RecursoNoSoportado('FunctionType 4 no cabe en BF: %s'
                                 % (info['motivo'] or 'demasiado grande'))
    disp = disposicion if disposicion is not None else _tipo4.Disposicion()
    _tipo4.construir(b, disp, texto, entradas, int(presupuesto))
    return disp


class SombreadoPDF:
    """Sombreado PDF (ShadingType 1, 2 o 3) con evaluación y emisión BF.

    - Tipos 2 (axial) y 3 (radial): `lut` 1D de 256 paradas RGB construida
      con la función (Type 0/2/3/4), fast-path de color constante y pintores
      `sombreado.emitir_axial`/`emitir_radial` (DDA y cuadrática en coma fija)
      sobre framebuffer o callback `al_pixel(b, M)`.
    - Tipo 1 (function-based): `evaluar()` evalúa por píxel dentro de
      Domain/BBox con la función 0/2/3/4 (Type 4 con presupuesto); `emitir_bf`
      cubre el caso constante con el camino sólido de `sombreado.py`.  El
      emisor BF por píxel de funciones 0/2/4 no constantes queda pendiente de
      conectarse al callback de evaluación de span/píxel (ver límites).
    - Extend, Domain, Background, Matrix y ColorSpace DeviceGray/RGB/CMYK en
      la evaluación Python; el emisor BF soporta Extend homogéneo
      `[true,true]` o `[false,false]` (el mixto y Background quedan para la
      capa de composición de `color_alfa.py`).
    """

    def __init__(self, dic, resolver=None, presupuesto=None):
        self.resolver = resolver
        self.dic, self.obj = _dict_de(resolver, dic)
        d = self.dic
        self.entrada = dic
        try:
            self.tipo = int(_resolver_ref(resolver, d.get('ShadingType', 2)))
        except (TypeError, ValueError):
            raise RecursoNoSoportado('ShadingType inválido')
        if self.tipo not in (1, 2, 3):
            raise RecursoNoSoportado(
                'ShadingType %r no soportado (las mallas, en malla_bf.py)'
                % self.tipo)
        self.color_space = _resolver_ref(resolver, d.get('ColorSpace', 'DeviceGray'))
        self.cs_nombre = _nombre_cs(self.color_space)
        self.n_comp = _componentes_cs(self.color_space)
        self.presupuesto = presupuesto
        self.omitida = False
        self.motivo_omitida = ''
        dom = self._lista(d.get('Domain'))
        if self.tipo == 1 and len(dom) >= 4:
            self.domain = dom[:4]
        elif len(dom) >= 2:
            self.domain = dom[:2]
        else:
            self.domain = [0.0, 1.0, 0.0, 1.0] if self.tipo == 1 else [0.0, 1.0]
        ext = self._lista(d.get('Extend'))
        self.extend = [bool(ext[0]) if len(ext) > 0 else False,
                       bool(ext[1]) if len(ext) > 1 else False]
        mat = self._lista(d.get('Matrix'))
        self.matriz = tuple(mat[:6]) if len(mat) >= 6 else _matriz_identidad()
        bbox = self._lista(d.get('BBox'))
        self.bbox = bbox[:4] if len(bbox) >= 4 else None
        fondo = self._lista(d.get('Background'))
        self.background = (tuple(fondo[:self.n_comp])
                           if len(fondo) >= self.n_comp else None)
        coords = self._lista(d.get('Coords'))
        self.coords = coords
        if self.tipo == 2 and len(coords) < 4:
            raise RecursoNoSoportado('sombreado axial sin /Coords [x0 y0 x1 y1]')
        if self.tipo == 3 and len(coords) < 6:
            raise RecursoNoSoportado('sombreado radial sin /Coords de 6 valores')
        fn = d.get('Function')
        if fn is None:
            self.funcion = None
            if self.tipo in (1, 2, 3):
                raise RecursoNoSoportado('sombreado sin /Function')
        else:
            self.funcion = FuncionPDF(fn, resolver, presupuesto)
        self.lut = None
        self.constante = False
        self.color_const = None
        if self.tipo in (2, 3):
            self._construir_lut()
        else:
            self._detectar_constante_tipo1()

    def _resolver(self, obj):
        return _resolver_ref(self.resolver, obj)

    def _lista(self, obj):
        obj = self._resolver(obj)
        if obj is None:
            return []
        if isinstance(obj, (list, tuple)):
            sal = []
            for v in obj:
                v = self._resolver(v)
                try:
                    sal.append(float(v))
                except (TypeError, ValueError):
                    sal.append(0.0)
            return sal
        try:
            return [float(obj)]
        except (TypeError, ValueError):
            return []

    def _fondo_bytes(self):
        if self.background is None:
            return None
        return _color_bytes_de_salida(self.background, self.color_space)

    def _construir_lut(self):
        """LUT de 256 paradas; si la función Type 4 agota presupuesto, omite."""
        d0, d1 = (self.domain + [0.0, 1.0])[:2]
        lut = []
        for i in range(256):
            u = i / 255.0
            t = d0 + (d1 - d0) * u
            try:
                vals = self.funcion.evaluar([t], self.presupuesto)
            except RecursoNoSoportado as exc:
                self.omitida = True
                self.motivo_omitida = str(exc)
                return
            if self.funcion.omitida:
                self.omitida = True
                self.motivo_omitida = 'función Type 4 abortada por presupuesto'
                return
            try:
                col = _color_bytes_de_salida(vals, self.color_space)
            except RecursoNoSoportado:
                raise
            lut.append(col)
        self.lut = lut
        self.constante = all(c == lut[0] for c in lut)
        self.color_const = lut[0]

    def _detectar_constante_tipo1(self):
        """Detecta funciones Type 2/0 trivialmente constantes para el emisor BF."""
        f = self.funcion
        if f is None:
            return
        if f.tipo == 2:
            c0 = (f.c0 + [0.0] * 3)[:max(len(f.c0), len(f.c1))]
            c1 = (f.c1 + [0.0] * 3)[:max(len(f.c0), len(f.c1))]
            if all(abs(a - b) < 1e-12 for a, b in zip(c0, c1)):
                self.constante = True
                self.color_const = _color_bytes_de_salida(c0, self.color_space)
        elif f.tipo == 0 and f.dims == 1:
            # Si todas las muestras decodificadas coinciden (tras Range) el
            # sombreado es sólido y se puede pintar con el fast-path BF.
            vals = []
            for m in f.muestras_norm:
                try:
                    vals.append(_color_bytes_de_salida(
                        f._limitar_range([f._decodifica(m[c], c)
                                          for c in range(f.n_comp)]),
                        self.color_space))
                except Exception:
                    vals = []
                    break
            if vals and all(v == vals[0] for v in vals):
                self.constante = True
                self.color_const = vals[0]

    def color_fondo(self):
        return self._fondo_bytes()

    def color_aprox(self, M_usuario=None):
        """Color RGB de respaldo para el camino sin framebuffer (`sh`).

        - constante -> `color_const`;
        - Type 2/3 con LUT -> media de las 256 paradas;
        - Type 1 -> color en el centro del Domain/BBox o Background;
        - si el sombreado fue omitido por presupuesto -> Background o negro.
        """
        if self.constante and self.color_const is not None:
            return tuple(int(c) & 255 for c in self.color_const[:3])
        if self.lut is not None:
            n = len(self.lut)
            if n:
                return tuple(int(round(sum(c[k] for c in self.lut) / float(n)))
                             for k in range(3))
        fondo = self._fondo_bytes()
        if fondo is not None:
            return tuple(fondo[:3])
        if self.tipo == 1:
            d = self.domain
            cx = (d[0] + d[1]) / 2.0 if len(d) >= 2 else 0.5
            cy = (d[2] + d[3]) / 2.0 if len(d) >= 4 else 0.5
            try:
                c = self.evaluar(cx, cy, M=self.matriz_en_pagina(M_usuario))
                if c is not None:
                    return tuple(int(v) & 255 for v in c[:3])
            except Exception:
                pass
        return (0, 0, 0)

    def matriz_en_pagina(self, M_usuario=None):
        """Matriz efectiva sombreado -> dispositivo (aplica /Matrix)."""
        if M_usuario is None:
            return self.matriz
        return _componer(M_usuario, self.matriz)

    def _parametro_radial(self, x, y):
        x0, y0, r0, x1, y1, r1 = self.coords[:6]
        qx = x - x0
        qy = y - y0
        dx = x1 - x0
        dy = y1 - y0
        dr = r1 - r0
        a = dx * dx + dy * dy - dr * dr
        b = -2.0 * (qx * dx + qy * dy + r0 * dr)
        c = qx * qx + qy * qy - r0 * r0
        if abs(a) < 1e-12:
            if abs(b) < 1e-12:
                return None
            return -c / b
        disc = b * b - 4.0 * a * c
        if disc < 0.0:
            return None
        s = _math.sqrt(disc)
        t1 = (-b + s) / (2.0 * a)
        t2 = (-b - s) / (2.0 * a)
        return max(t1, t2) if r1 > r0 else min(t1, t2)

    def _aplicar_extend_domain(self, t, extend):
        d0, d1 = (self.domain + [0.0, 1.0])[:2]
        if extend is None:
            ex = self.extend
        elif isinstance(extend, (list, tuple)):
            ex = [bool(extend[0]), bool(extend[1])]
        else:
            ex = [bool(extend), bool(extend)]
        if t is None:
            return None, ex
        lo, hi = (d0, d1) if d0 <= d1 else (d1, d0)
        if t < lo:
            if ex[0]:
                return lo, ex
            return None, ex
        if t > hi:
            if ex[1]:
                return hi, ex
            return None, ex
        return t, ex

    def evaluar(self, x, y, M=None, extend=None, presupuesto=None):
        """Color RGB en el punto de espacio de sombreado (x,y).

        `M` es la matriz afín opcional que lleva ese espacio de sombreado a
        dispositivo (normalmente `matriz_en_pagina(CTM)`); si se omite, (x,y)
        ya está en dispositivo y sólo se usa la geometría del sombreado.
        Devuelve una tupla (r,g,b) 0..255, o None si el píxel no se pinta
        (fuera de Extend/Domain sin Background).  Type 4 con presupuesto
        agotado devuelve el Background o None y marca `omitida`.
        """
        if self.omitida:
            return self._fondo_bytes()
        if M is not None:
            try:
                inv = _invertir(M)
            except ZeroDivisionError:
                return self._fondo_bytes()
            x, y = _aplicar(inv, x, y)
        fondo = self._fondo_bytes()
        if self.tipo == 1:
            x0, x1, y0, y1 = (self.domain + [0.0, 1.0, 0.0, 1.0])[:4]
            lo_x, hi_x = min(x0, x1), max(x0, x1)
            lo_y, hi_y = min(y0, y1), max(y0, y1)
            if x < lo_x or x > hi_x or y < lo_y or y > hi_y:
                return None if fondo is None else fondo
            if self.bbox is not None:
                bx0, by0, bx1, by1 = self.bbox
                if x < min(bx0, bx1) or x > max(bx0, bx1) or \
                        y < min(by0, by1) or y > max(by0, by1):
                    return None
            if self.funcion is None:
                return fondo
            vals = self.funcion.evaluar([x, y], presupuesto)
            if self.funcion.omitida:
                self.omitida = True
                self.motivo_omitida = 'función Type 4 abortada por presupuesto'
                return fondo
            return _color_bytes_de_salida(vals, self.color_space)
        if self.tipo == 2:
            x0, y0, x1, y1 = self.coords[:4]
            dx = x1 - x0
            dy = y1 - y0
            den = dx * dx + dy * dy
            t = 0.0 if den == 0.0 else ((x - x0) * dx + (y - y0) * dy) / den
        else:
            t = self._parametro_radial(x, y)
        t_ok, ex = self._aplicar_extend_domain(t, extend)
        if t_ok is None:
            return None if fondo is None else fondo
        d0, d1 = (self.domain + [0.0, 1.0])[:2]
        if self.lut is not None:
            u = 0.0 if d1 == d0 else (t_ok - d0) / (d1 - d0)
            return _interpolar_lut(self.lut, u)
        vals = self.funcion.evaluar([t_ok], presupuesto)
        if self.funcion.omitida:
            self.omitida = True
            self.motivo_omitida = 'función Type 4 abortada por presupuesto'
            return fondo
        return _color_bytes_de_salida(vals, self.color_space)

    def evaluar_en_pagina(self, x, y, M_usuario=None, extend=None,
                          presupuesto=None):
        """Color en un punto de página; aplica /Matrix del sombreado."""
        M = self.matriz_en_pagina(M_usuario)
        return self.evaluar(x, y, M, extend, presupuesto)

    def _preparar_lut_bf(self, b, M):
        """Vuelca la LUT en M.lut: constructor BF (tipo 2/0) o precalculada."""
        f = self.funcion
        if f is not None and f.tipo == 2 and self.cs_nombre in (
                'DeviceGray', 'DeviceRGB'):
            rango = f.range or [(0.0, 1.0), (0.0, 1.0), (0.0, 1.0)]
            if len(rango) == 1:
                rango = rango * 3
            if len(rango) == 3 and all(lo >= 0.0 and hi <= 1.0
                                       for lo, hi in rango):
                c0, c1 = list(f.c0), list(f.c1)
                if len(c0) == 1:
                    c0 = c0 * 3
                if len(c1) == 1:
                    c1 = c1 * 3
                n = f.n
                if len(c0) == 3 and len(c1) == 3 and \
                        abs(n - round(n)) < 1e-9 and 0 <= round(n) <= 64:
                    dom = (f.domain + [0.0, 1.0])[:2]
                    _sombreado.preparar_tipo2(
                        b, M, tuple(c0), tuple(c1), int(round(n)),
                        dominio=(dom[0], dom[1]), rango=tuple(rango))
                    _sombreado.emitir_construir_lut_tipo2(b, M)
                    return
        if f is not None and f.tipo == 0 and f.dims == 1 and \
                self.cs_nombre in ('DeviceGray', 'DeviceRGB') and \
                getattr(f, 'muestras_norm', None):
            dec = list(f.decode)
            rng = list(f.range)
            # f.decode está aplanado [lo0,hi0,lo1,hi1...]
            if len(dec) == 2:
                dec = dec * 3
            if len(rng) == 1:
                rng = rng * 3
            if len(rng) == 3:
                dec_pares = [(dec[2 * c], dec[2 * c + 1]) for c in range(3)]
                rng_pares = [(max(0.0, min(1.0, lo)), max(0.0, min(1.0, hi)))
                             for lo, hi in rng]
                dom = (f.domain + [0.0, 1.0])[:2]
                enc = (f.encode + [0.0, float(f.size[0] - 1)])[:2]
                _sombreado.preparar_tipo0(
                    b, M, f.muestras_norm[:M.max_muestras], dominio=(dom[0], dom[1]),
                    encode=(enc[0], enc[1]), decode=dec_pares, rango=rng_pares,
                    dominio_sombra=(dom[0], dom[1]))
                _sombreado.emitir_construir_lut_tipo0(b, M)
                return
        if self.lut is None:
            raise RecursoNoSoportado(
                'LUT no disponible para BF (función Type 4 demasiado grande '
                'u omitida por presupuesto)')
        _cargar_lut_en_bf(b, M, self.lut)

    def emitir_funcion4_runtime_bf(self, b, entradas=(0.0, 0.0),
                                   disposicion=None, presupuesto=None):
        """Emite el intérprete BF de FunctionType 4 (`tipo4_runtime.py`) para
        evaluar esta funcion en runtime con las `entradas` dadas.

        Es el punto de conexion de Type 4 con `sh`: un sombreado Type 1 con
        FunctionType 4 puede evaluar un punto/span con este emisor (o usar la
        LUT precalculada de `emitir_bf`, que ya soporta Type 0/2/3/4 y cuya
        validez se comprueba con `presupuesto_func4_bf`).  Rechaza programas
        que no caben en MAXPC con `RecursoNoSoportado` y respeta el
        presupuesto de pasos; devuelve la `Disposicion` (ABORTO, SP, RES).
        """
        if self.funcion is None or self.funcion.tipo != 4:
            raise RecursoNoSoportado('emitir_funcion4_runtime_bf: la funcion '
                                     'del sombreado no es FunctionType 4')
        return emitir_func4_runtime_bf(b, self.funcion.texto, entradas,
                                       presupuesto, disposicion)

    def emitir_bf(self, b, M, region=None, M_dev=None, extend=None,
                  al_pixel=None, iniciar=False):
        """Emite el pintor BF sobre un `sombreado.Marco` M.

        `region=(x0,y0,ancho,alto)` en píxeles de dispositivo; por defecto
        todo M.  `M_dev` es la matriz sombreado -> píxel de dispositivo (si
        se omite, identidad).  Si `al_pixel` es None se escribe `M.fb`
        (3 celdas/píxel); si se pasa un callback de generación `al_pixel(b,M)`
        se llama por píxel con M.color_r/g/b, listo para conectar al
        framebuffer/spans del lector.  `iniciar=True` llama a
        `sombreado.iniciar(b,M)` (sólo para marcos pequeños: limpia LUT/fb).
        """
        ancho_marco, alto_marco = int(M.ancho), int(M.alto)
        if region is None:
            region = (0, 0, ancho_marco, alto_marco)
        x0, y0, ancho, alto = [int(v) for v in region]
        if not (0 <= x0 < x0 + ancho <= ancho_marco and
                0 <= y0 < y0 + alto <= alto_marco):
            raise ValueError('región fuera del Marco: %r' % (region,))
        if M.fb is None and al_pixel is None:
            raise ValueError('se necesita framebuffer o callback al_pixel')
        if extend is None:
            ex = list(self.extend)
        elif isinstance(extend, (list, tuple)):
            ex = [bool(extend[0]), bool(extend[1])]
        else:
            ex = [bool(extend), bool(extend)]
        if ex[0] != ex[1]:
            raise RecursoNoSoportado(
                'Extend mixto %r no soportado por sombreado.emitir_*; use '
                'evaluar()/evaluar_en_pagina() o divida en dos regiones' % (ex,))
        if iniciar:
            _sombreado.iniciar(b, M)
        if M_dev is None:
            M_dev = _matriz_identidad()
        if self.tipo == 1:
            if not self.constante:
                raise RecursoNoSoportado(
                    'sombreado tipo 1 no constante: el emisor BF por píxel '
                    'requiere función 0/2/4 conectada al callback de spans; '
                    'evaluar()/evaluar_en_pagina() dan la referencia exacta')
            lut = None
            f = self.funcion
            if f is not None and f.tipo == 2 and self.cs_nombre in (
                    'DeviceGray', 'DeviceRGB'):
                # reutiliza el constructor nativo con exponente 0 y C0==C1
                rango = f.range or [(0.0, 1.0), (0.0, 1.0), (0.0, 1.0)]
                if len(rango) == 1:
                    rango = rango * 3
                c0 = list(f.c0)
                if len(c0) == 1:
                    c0 = c0 * 3
                if len(c0) == 3 and len(rango) == 3:
                    dom = (f.domain + [0.0, 1.0])[:2]
                    _sombreado.preparar_tipo2(
                        b, M, tuple(c0), tuple(c0), 0,
                        dominio=(dom[0], dom[1]), rango=tuple(rango))
                    _sombreado.emitir_construir_lut_tipo2(b, M)
                    lut = 'construida'
            if lut is None:
                if self.color_const is None:
                    raise RecursoNoSoportado('sombreado tipo 1 constante sin color')
                lut = [self.color_const] * 256
                _cargar_lut_en_bf(b, M, lut)
            _sombreado.preparar_axial(b, M, 0.0, 0.0, 0.0)
            _sombreado.emitir_axial(b, M, x0, y0, ancho, alto, True, al_pixel)
            return
        if self.tipo not in (2, 3):
            raise RecursoNoSoportado('ShadingType %r' % self.tipo)
        if self.omitida:
            raise RecursoNoSoportado('sombreado omitido: %s' %
                                     (self.motivo_omitida or 'presupuesto'))
        if self.background is not None and not (ex[0] and ex[1]):
            raise RecursoNoSoportado('Background de sombreado con Extend '
                                     'parcial: conectar capa color_alfa')
        self._preparar_lut_bf(b, M)
        try:
            inv = _invertir(M_dev)
        except ZeroDivisionError:
            raise RecursoNoSoportado('matriz de sombreado singular')
        # punto de dispositivo -> espacio de sombreado (sin traslación luego)
        ox_s, oy_s = _aplicar(inv, x0 + 0.5, y0 + 0.5)
        dx_s, dy_s = _vector_por_matriz_lineal(inv, 1.0, 0.0)
        ey_s, fy_s = _vector_por_matriz_lineal(inv, 0.0, 1.0)
        ext_bool = bool(ex[0] and ex[1])
        if self.tipo == 2:
            px0, py0, px1, py1 = self.coords[:4]
            dx = px1 - px0
            dy = py1 - py0
            den = dx * dx + dy * dy
            if den == 0.0:
                t_ini = dt_x = dt_y = 0.0
            else:
                t_ini = ((ox_s - px0) * dx + (oy_s - py0) * dy) / den
                dt_x = (dx_s * dx + dy_s * dy) / den
                dt_y = (ey_s * dx + fy_s * dy) / den
            _sombreado.preparar_axial(b, M, t_ini, dt_x, dt_y)
            _sombreado.emitir_axial(b, M, x0, y0, ancho, alto,
                                    ext_bool, al_pixel)
        else:
            x0s, y0s, r0, x1s, y1s, r1 = self.coords[:6]
            try:
                _sombreado.preparar_radial(
                    b, M, (x0s, y0s), r0, (x1s, y1s), r1,
                    origen=(ox_s, oy_s),
                    paso_col=(dx_s, dy_s),
                    paso_fila=(ey_s, fy_s))
            except AssertionError as exc:
                raise RecursoNoSoportado('sombreado radial degenerado/Sin '
                                         'precisión fija: %s' % exc)
            _sombreado.emitir_radial(b, M, x0, y0, ancho, alto,
                                     ext_bool, al_pixel)


MAX_PROF_PATRON = 64
MAX_PROF_BALDOSA = 3


class ImagenInline:
    """Imagen inline ya separada del content stream por ``_tokens_contenido``.

    ``spec`` es el ``imagen_stream.SpecImagen`` (claves/abreviaturas BI ya
    interpretadas), ``datos`` los bytes codificados del stream (sin los
    delimitadores) y ``fin`` el índice siguiente a ``EI`` en el contenido.
    """
    __slots__ = ('spec', 'datos', 'fin')

    def __init__(self, spec, datos, fin=0):
        self.spec = spec
        self.datos = bytes(datos)
        self.fin = int(fin)

    @property
    def ancho(self):
        return self.spec.W

    @property
    def alto(self):
        return self.spec.H

    def __repr__(self):
        return 'ImagenInline(%dx%d, %s, %d bytes)' % (
            self.spec.W, self.spec.H, self.spec.espacio, len(self.datos))


def _tokens_contenido(datos, al_inline=None):
    """Tokenizador de content stream (delega en pdf_extra.tokenizar_contenido).

    Reconoce imágenes inline ``BI ... ID datos EI`` y devuelve un
    ``ImagenInline`` en su lugar; ``al_inline`` recibe cada una.

    Tolera comentarios `%` pegados a tokens o en huecos raros, espacios PDF
    (incluido NUL), nombres con `#xx`, cadenas literales con paréntesis
    anidados/escapes y hexadecimales.  Pensado para tokenizar la
    concatenación de varios streams de /Contents: un token partido entre dos
    streams se reconstruye al ser una sola secuencia de bytes.
    """
    try:
        from pdf_extra import tokenizar_contenido
        toks = tokenizar_contenido(datos, al_inline=al_inline)
        lim = tarjetas.MAX_TOKENS_CONTENIDO
        return toks[:lim]
    except Exception:
        pass
    if isinstance(datos, (str,)):
        datos = datos.encode('latin-1')
    i = 0
    n = len(datos)
    salida = []
    max_tokens = tarjetas.MAX_TOKENS_CONTENIDO
    while i < n:
        if len(salida) >= max_tokens:
            break
        c = datos[i]
        if c in b' \t\r\n\x0c\x00':
            i += 1
            continue
        if c == 0x25:  # % comentario
            while i < n and datos[i] not in (10, 13):
                i += 1
            continue
        if c == 0x2F:  # nombre
            j = i + 1
            while j < n and j - i < tarjetas.LIMITE_NOMBRE_PDF and \
                    datos[j] not in b' \t\r\n\x0c\x00[]()<>/%':
                j += 1
            salida.append('/' + datos[i + 1:j].decode('latin-1'))
            if j - i >= tarjetas.LIMITE_NOMBRE_PDF:
                while j < n and datos[j] not in b' \t\r\n\x0c\x00[]()<>/%':
                    j += 1
            i = j
            continue
        if c == 0x28:  # cadena literal: se salta como un token
            j = i + 1
            nivel = 1
            while j < n and nivel:
                if datos[j] == 0x5C:
                    j += 2
                    continue
                if datos[j] == 0x28:
                    nivel += 1
                elif datos[j] == 0x29:
                    nivel -= 1
                j += 1
            salida.append('()')
            i = j
            continue
        if c == 0x3C:  # hex string o << >>
            if i + 1 < n and datos[i + 1] == 0x3C:
                salida.append('<<')
                i += 2
            else:
                j = i + 1
                while j < n and datos[j] != 0x3E:
                    j += 1
                salida.append('<>')
                i = j + 1
            continue
        if c == 0x3E and i + 1 < n and datos[i + 1] == 0x3E:
            salida.append('>>')
            i += 2
            continue
        if c in b'[]':
            salida.append(chr(c))
            i += 1
            continue
        j = i
        while j < n and datos[j] not in b' \t\r\n\x0c\x00[]()<>/%':
            j += 1
        if j == i:
            j += 1
        tok = datos[i:j].decode('latin-1')
        if tok == 'BI':
            try:
                import imagen_stream as _ims
                spec, stream, fin = _ims.parsear_inline(datos, i)
                obj = ImagenInline(spec, stream, fin)
                if al_inline is not None:
                    al_inline(obj)
                salida.append(obj)
                i = fin
                continue
            except Exception:
                pass
        salida.append(tok)
        i = j
    return salida


def imagenes_inline(datos, al_inline=None):
    """Devuelve la lista de ``ImagenInline`` de un content stream."""
    return [t for t in _tokens_contenido(datos, al_inline=al_inline)
            if isinstance(t, ImagenInline)]


def emitir_inline_bf(tok, **kwargs):
    """Compila una ``ImagenInline`` a BF con ``imagen_stream`` (filtrada).

    Acepta los mismos argumentos que ``imagen_stream.emitir_programa_bf``
    (``salida``, ``escala``, ``flate``, ``cap_filtro``, ...).  Si no se pasa
    ``filtros`` se usan los del diccionario BI (``tok.spec.filtros``); para
    cadenas sin Flate inicial o con filtros se fija ``long_entrada`` a
    ``len(tok.datos)`` (los bytes ya separados entre ``ID`` y ``EI``).
    Devuelve ``(b, layout, layout_flate, datos_stdin)``: hay que ejecutar el
    BF alimentando ``datos_stdin`` por la entrada estándar.  Las imágenes
    inline no pueden llevar ``/SMask`` externo; sí ``/Mask`` color-key,
    ``/Decode``, 1/2/4/8/16 bpc y filtros (Flate flujo, ASCIIHex/85,
    RunLength, LZW, DCT (gris/RGB/CMYK), CCITT y predictores).
    """
    if not isinstance(tok, ImagenInline):
        raise TypeError('emitir_inline_bf espera lector.ImagenInline')
    import imagen_stream as _ims
    filtros = kwargs.pop('filtros', None)
    if filtros is None:
        filtros = tok.spec.filtros or []
    if filtros:
        kwargs.setdefault('long_entrada', len(tok.datos))
        kwargs.setdefault('cap_filtro', max(4096, len(tok.datos)))
        # DCT en inline: leer Componentes del SOF del JPEG ya separado.
        try:
            from pdfparse import _filtros_dct_con_cabecera
            filtros = _filtros_dct_con_cabecera(filtros, tok.datos)
        except Exception:
            pass
        if (len(filtros) == 1 and _ims._normalizar_cadena_filtros(filtros)[0][0]
                == 'FlateDecode'):
            kwargs.setdefault('flate', True)
    b, L, lf = _ims.emitir_programa_bf(tok.spec, filtros=filtros, **kwargs)
    return b, L, lf, tok.datos


def procesar_inline_bf(tok, **kwargs):
    """Como ``emitir_inline_bf`` pero devuelve sólo ``(programa, datos)``."""
    b, _L, _lf, datos = emitir_inline_bf(tok, **kwargs)
    return b, datos


def _recorrer_rects(datos, color_inicial=(0, 0, 0), resolver=None,
                    recursos=None, al_rect=None, prof=0, max_prof=4,
                    ocg=None, al_imagen=None, colores_ignorados=False,
                    clip_bbox=None, ctm_inicial=None, prof_form=0,
                    max_prof_form=8, _form_vistos=None, trazo_inicial=None):
    """Recorre un content stream y emite operaciones de relleno y trazo.

    Subconjunto de la integración Python (Form XObjects y patrones): relleno
    y trazo de rectángulos (`re ... f/f*/F/B/B*/b/b*` y `S/s`), colores
    `rg/RG/g/G/k/K/sc/SC/scn/SCN`, espacios `cs/CS`, `q/Q`, `cm`, `w`,
    `Do` de Form XObjects anidados (con /Matrix, /BBox y /Resources propio
    o heredado), `W/W*` (recorta el clip al rect), `gs` (ignorado) y OCG.

    `al_rect(x0,y0,x1,y1,tipo,valor)` recibe:
      - `('color', (r,g,b))` para rellenos sólidos;
      - `('patron', nombre)` para rellenos con patrón coloreado;
      - `('patron_color', (nombre,(r,g,b)))` para patrón sin colorear con
        componentes numéricos en `scn/SCN` (`[/Pattern base] cs 1 0 0 /P scn`);
      - el mismo protocolo para trazos (bandas del marco de cada rect).
    Los trazos se aproximan por cuatro bandas rectangulares de semigrosor
    `w/2` (el contorno de un rectángulo en el subconjunto `re`); el ancho se
    escala por la media de las escalas de la CTM.  Los caminos no
    rectangulares se omiten (documentado en límites).
    """
    if al_rect is None:
        return
    if ocg is not None:
        datos = ocg.filtrar(datos, recursos=recursos)
    if ctm_inicial is None:
        ctm_inicial = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if _form_vistos is None:
        _form_vistos = set()
    recursos_raiz = recursos
    max_pila_q = tarjetas.GSTATE_MAX
    max_camino = tarjetas.MAX_CAMINO_RECTS

    def _es_num(t):
        try:
            float(t)
            return True
        except (TypeError, ValueError):
            return False

    def _interseccion(r, clip):
        if clip is None:
            return r
        x0 = max(r[0], clip[0]); y0 = max(r[1], clip[1])
        x1 = min(r[2], clip[2]); y1 = min(r[3], clip[3])
        if x1 <= x0 or y1 <= y0:
            return None
        return (x0, y0, x1, y1)

    def _caja_transformada(M, bbox):
        x0, y0, x1, y1 = bbox
        pts = [_aplicar(M, x0, y0), _aplicar(M, x1, y0),
               _aplicar(M, x0, y1), _aplicar(M, x1, y1)]
        xs = [q[0] for q in pts]; ys = [q[1] for q in pts]
        return (min(xs), min(ys), max(xs), max(ys))

    def recorrer(datos_loc, ctm, recursos_loc, clip_loc, prof_form_loc,
                 est_ini):
        (fill_color, stroke_color, fill_pattern, stroke_pattern,
         fill_cs, stroke_cs, ancho, fill_pcolor, stroke_pcolor) = est_ini
        if ocg is not None:
            datos_loc = ocg.filtrar(datos_loc, recursos=recursos_loc)
        toks = _tokens_contenido(datos_loc)
        pila_ops = []
        pila_estado = []
        camino = []

        def nums_ultimos(k):
            vals = []
            for t in reversed(pila_ops):
                if len(vals) >= k or not _es_num(t):
                    break
                vals.append(float(t))
            vals.reverse()
            return vals if len(vals) == k else None

        def nombre_ultimo():
            for t in reversed(pila_ops):
                if isinstance(t, str) and t.startswith('/'):
                    return t[1:]
            return None

        def nums_y_nombre():
            nom = None
            nums = []
            for t in reversed(pila_ops):
                if isinstance(t, str) and t.startswith('/') and nom is None:
                    nom = t[1:]
                    continue
                if _es_num(t):
                    nums.append(float(t))
                else:
                    break
            nums.reverse()
            return nums, nom

        def emitir_rect(x0, y0, x1, y1, tipo, valor):
            r = _interseccion((x0, y0, x1, y1), clip_loc)
            if r is not None:
                al_rect(r[0], r[1], r[2], r[3], tipo, valor)

        def emitir_patron_rect(r, nombre, pcol):
            if recursos_loc is recursos_raiz:
                if pcol is None:
                    emitir_rect(*r, 'patron', nombre)
                else:
                    emitir_rect(*r, 'patron_color', (nombre, pcol))
            else:
                emitir_rect(*r, 'patron_res', (nombre, recursos_loc, pcol))

        def pintar_relleno(rects):
            for r in rects:
                if fill_pattern is not None:
                    emitir_patron_rect(r, fill_pattern, fill_pcolor)
                else:
                    emitir_rect(*r, 'color', fill_color)

        def pintar_trazo(rects, escala_w):
            usar_patron = (stroke_pattern is not None and
                           not colores_ignorados)

            def banda(x0, y0, x1, y1):
                if usar_patron:
                    emitir_patron_rect((x0, y0, x1, y1), stroke_pattern,
                                       stroke_pcolor)
                else:
                    emitir_rect(x0, y0, x1, y1, 'color', stroke_color)

            half = max(0.0, float(ancho) * escala_w * 0.5)
            for (x0, y0, x1, y1) in rects:
                if half <= 0.0:
                    continue
                ox0, oy0 = x0 - half, y0 - half
                ox1, oy1 = x1 + half, y1 + half
                if 2.0 * half >= min(x1 - x0, y1 - y0):
                    banda(ox0, oy0, ox1, oy1)
                    continue
                # bandas: inferior, superior, izquierda, derecha (sin solape
                # en las esquinas para no duplicar tinta con alfa)
                banda(ox0, oy0, ox1, y0 + half)
                banda(ox0, y1 - half, ox1, oy1)
                banda(ox0, y0 + half, x0 + half, y1 - half)
                banda(x1 - half, y0 + half, ox1, y1 - half)

        for tok in toks:
            if isinstance(tok, ImagenInline):
                if al_imagen is not None:
                    al_imagen(tok)
                pila_ops.clear()
                continue
            if _es_num(tok) or tok in ('[', ']', '<<', '>>', '()', '<>'):
                if len(pila_ops) < tarjetas.MAX_PILA_OPS:
                    pila_ops.append(tok)
                continue
            if isinstance(tok, str) and tok.startswith('/'):
                if len(pila_ops) < tarjetas.MAX_PILA_OPS:
                    pila_ops.append(tok)
                continue
            op = tok
            try:
                _sx = _math.hypot(ctm[0], ctm[1])
                _sy = _math.hypot(ctm[2], ctm[3])
                esc_w = (_sx + _sy) * 0.5
            except Exception:
                esc_w = 1.0
            if op == 'q':
                if len(pila_estado) < max_pila_q:
                    pila_estado.append((fill_color, stroke_color,
                                        fill_pattern, stroke_pattern,
                                        fill_cs, stroke_cs, ancho,
                                        fill_pcolor, stroke_pcolor, ctm))
            elif op == 'Q':
                if pila_estado:
                    (fill_color, stroke_color, fill_pattern, stroke_pattern,
                     fill_cs, stroke_cs, ancho, fill_pcolor, stroke_pcolor,
                     ctm) = pila_estado.pop()
            elif op == 'cm':
                v = nums_ultimos(6)
                if v is not None:
                    ctm = _componer(ctm, tuple(v))
                pila_ops.clear()
            elif op == 'rg':
                v = nums_ultimos(3)
                if v is not None:
                    fill_cs = 'DeviceRGB'; fill_pattern = None
                    fill_pcolor = None
                    if not colores_ignorados:
                        fill_color = color_a_bytes(v, 'DeviceRGB')
                pila_ops.clear()
            elif op == 'RG':
                v = nums_ultimos(3)
                if v is not None:
                    stroke_cs = 'DeviceRGB'; stroke_pattern = None
                    stroke_pcolor = None
                    if not colores_ignorados:
                        stroke_color = color_a_bytes(v, 'DeviceRGB')
                pila_ops.clear()
            elif op == 'g':
                v = nums_ultimos(1)
                if v is not None:
                    fill_cs = 'DeviceGray'; fill_pattern = None
                    fill_pcolor = None
                    if not colores_ignorados:
                        fill_color = color_a_bytes(v, 'DeviceGray')
                pila_ops.clear()
            elif op == 'G':
                v = nums_ultimos(1)
                if v is not None:
                    stroke_cs = 'DeviceGray'; stroke_pattern = None
                    stroke_pcolor = None
                    if not colores_ignorados:
                        stroke_color = color_a_bytes(v, 'DeviceGray')
                pila_ops.clear()
            elif op == 'k':
                v = nums_ultimos(4)
                if v is not None:
                    fill_cs = 'DeviceCMYK'; fill_pattern = None
                    fill_pcolor = None
                    if not colores_ignorados:
                        fill_color = color_a_bytes(v, 'DeviceCMYK')
                pila_ops.clear()
            elif op == 'K':
                v = nums_ultimos(4)
                if v is not None:
                    stroke_cs = 'DeviceCMYK'; stroke_pattern = None
                    stroke_pcolor = None
                    if not colores_ignorados:
                        stroke_color = color_a_bytes(v, 'DeviceCMYK')
                pila_ops.clear()
            elif op in ('cs', 'CS'):
                nom = nombre_ultimo()
                if nom is not None:
                    if op == 'cs':
                        fill_cs = nom; fill_pattern = None; fill_pcolor = None
                    else:
                        stroke_cs = nom; stroke_pattern = None
                        stroke_pcolor = None
                pila_ops.clear()
            elif op in ('sc', 'scn', 'SC', 'SCN'):
                nums, nom = nums_y_nombre()
                es_trazo = op in ('SC', 'SCN')
                if nom is not None:
                    # Patrón (posiblemente sin colorear con componentes).
                    pcol = None
                    if nums and not colores_ignorados:
                        base = _base_cs_patron(
                            stroke_cs if es_trazo else fill_cs,
                            resolver, recursos_loc)
                        pcol = _color_vals_rgb(nums, base, resolver,
                                               recursos_loc,
                                               stroke_color if es_trazo
                                               else fill_color)
                    if es_trazo:
                        stroke_pattern = nom; stroke_pcolor = pcol
                    else:
                        fill_pattern = nom; fill_pcolor = pcol
                else:
                    cs = stroke_cs if es_trazo else fill_cs
                    base_cs = _base_cs_patron(cs, resolver, recursos_loc)
                    rgb = _color_vals_rgb(
                        nums, base_cs, resolver, recursos_loc,
                        stroke_color if es_trazo else fill_color)
                    if es_trazo:
                        stroke_pattern = None; stroke_pcolor = None
                        if not colores_ignorados:
                            stroke_color = rgb
                    else:
                        fill_pattern = None; fill_pcolor = None
                        if not colores_ignorados:
                            fill_color = rgb
                pila_ops.clear()
            elif op == 'w':
                v = nums_ultimos(1)
                if v is not None:
                    ancho = max(0.0, float(v[0]))
                pila_ops.clear()
            elif op == 're':
                v = nums_ultimos(4)
                if v is not None:
                    x, y, w, h = v
                    x0, x1 = sorted((x, x + w))
                    y0, y1 = sorted((y, y + h))
                    if ctm != (1.0, 0.0, 0.0, 1.0, 0.0, 0.0):
                        pts = [_aplicar(ctm, x0, y0), _aplicar(ctm, x1, y0),
                               _aplicar(ctm, x0, y1), _aplicar(ctm, x1, y1)]
                        xs = [q[0] for q in pts]; ys = [q[1] for q in pts]
                        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
                    if len(camino) < max_camino:
                        camino.append((x0, y0, x1, y1))
                pila_ops.clear()
            elif op in ('f', 'f*', 'F'):
                pintar_relleno(camino); camino.clear(); pila_ops.clear()
            elif op in ('S', 's'):
                pintar_trazo(camino, esc_w); camino.clear(); pila_ops.clear()
            elif op in ('B', 'B*', 'b', 'b*'):
                pintar_relleno(camino)
                pintar_trazo(camino, esc_w)
                camino.clear(); pila_ops.clear()
            elif op == 'n':
                camino.clear(); pila_ops.clear()
            elif op in ('W', 'W*'):
                # Clip rectangular: recorta el clip de los rectángulos del
                # camino actual (si es un único rect, intersección exacta).
                if len(camino) == 1:
                    cb = camino[0]
                    clip_loc = cb if clip_loc is None else _interseccion(
                        clip_loc, cb)
                    if clip_loc == (0, 0, 0, 0):
                        clip_loc = (1e-9, 1e-9, 0, 0)
                pila_ops.clear()
            elif op == 'Do':
                nom = nombre_ultimo()
                pila_ops.clear()
                if (nom is None or resolver is None or
                        recursos_loc is None or
                        prof_form_loc >= max_prof_form):
                    continue
                try:
                    if hasattr(resolver, 'recurso'):
                        obj = resolver.recurso(recursos_loc, 'XObject', nom)
                    else:
                        sub = recursos_loc.get('XObject')
                        if resolver is not None and hasattr(resolver,
                                                           'diccionario'):
                            sub = resolver.diccionario(sub)
                        obj = sub.get(nom) if isinstance(sub, dict) else None
                except Exception:
                    obj = None
                if obj is None:
                    continue
                d, obj_res = _dict_de(resolver, obj)
                if not isinstance(d, dict):
                    continue
                if str(d.get('Subtype', 'Form')).lstrip('/') != 'Form':
                    continue
                clave_v = id(d)
                if clave_v in _form_vistos:
                    continue
                mat = d.get('Matrix')
                mat = _resolver_ref(resolver, mat)
                try:
                    fm = (tuple(float(_resolver_ref(resolver, v))
                                for v in mat[:6])
                          if isinstance(mat, (list, tuple)) and len(mat) >= 6
                          else (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
                except Exception:
                    fm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                child_ctm = _componer(ctm, fm)
                child_clip = clip_loc
                bbox = d.get('BBox')
                bbox = _resolver_ref(resolver, bbox)
                if isinstance(bbox, (list, tuple)) and len(bbox) >= 4:
                    try:
                        bb = tuple(float(_resolver_ref(resolver, v))
                                   for v in bbox[:4])
                        if bb[2] < bb[0]: bb = (bb[2], bb[1], bb[0], bb[3])
                        if bb[3] < bb[1]: bb = (bb[0], bb[3], bb[2], bb[1])
                        box = _caja_transformada(child_ctm, bb)
                        child_clip = box if child_clip is None else _interseccion(child_clip, box)
                    except Exception:
                        pass
                res_raw = d.get('Resources')
                res_child = _resolver_ref(resolver, res_raw)
                if not isinstance(res_child, dict):
                    res_child = recursos_loc
                try:
                    flujo = _datos_stream(resolver, obj_res if obj_res is not None
                                          else d)
                except Exception:
                    flujo = b''
                estado_hijo = (fill_color, stroke_color, fill_pattern,
                               stroke_pattern, fill_cs, stroke_cs, ancho,
                               fill_pcolor, stroke_pcolor)
                _form_vistos.add(clave_v)
                try:
                    recorrer(flujo, child_ctm, res_child, child_clip,
                             prof_form_loc + 1, estado_hijo)
                finally:
                    _form_vistos.discard(clave_v)
            else:
                pila_ops.clear()

    if trazo_inicial is None:
        trazo_inicial = (0, 0, 0)
    estado = (tuple(int(c) & 0xFF for c in color_inicial[:3]),
              tuple(int(c) & 0xFF for c in trazo_inicial[:3]),
              None, None, 'DeviceRGB', 'DeviceRGB', 1.0, None, None)
    recorrer(datos, tuple(ctm_inicial), recursos, clip_bbox, prof_form, estado)


class PatronPDF:
    """Patrón PDF: PatternType 1 (teselado) y PatternType 2 (sombreado).

    - Tipo 1: construye un `formularios.PatronTeselado` (matriz afín
      arbitraria, anidamiento, `color_medio` por áreas y caché, culling de
      `descender_culling`, renderizado con `evaluar_punto`/`renderizar`) a
      partir de las operaciones `re ... f` y `/Patron scn` del stream.  La
      emisión BF usa `formularios.BaldosaBF` + `CacheFormas`: conversión
      axis-aligned de la baldosa al tamaño proyectado, caché por
      `(id, tw, th, ox, oy)`, corte subpíxel de hijos con `hija.medio()` y
      volcado en un marco `color_alfa` (4 celdas/píxel).  Para patrones
      rotados/cizallados o zoom extremo se usa la referencia Python
      `PatronTeselado` (culling y exponentes en formularios.py).
    - Tipo 2: delega en `SombreadoPDF` con la matriz efectiva
      `M_pagina o Pattern.Matrix o Shading.Matrix` (Pattern.Matrix pasa de
      espacio de patrón a espacio de usuario de página; el /Matrix interno
      del sombreado se aplica dentro).
    - `PaintType 2` (patrón sin colorear) inyecta `color_actual` como color
      inicial de la celda.
    """

    _contador_id = [3000]

    @classmethod
    def _siguiente_id(cls):
        v = cls._contador_id[0]
        cls._contador_id[0] = v + 1 if v < 65000 else 3000
        return v

    def __init__(self, dic, resolver=None, recursos=None, _prof=0,
                 _vistos=None, color_actual=(0, 0, 0), _id=None,
                 presupuesto=None, ocg=None, _cache=None):
        self.resolver = resolver
        self.dic, self.obj = _dict_de(resolver, dic)
        d = self.dic
        self.entrada = dic
        self.ocg = ocg
        self._prof = _prof
        self._vistos = set(_vistos or ())
        self._cache_patrones = _cache if isinstance(_cache, dict) else {}
        self._clones_color = {}
        self.id = int(_id) if _id is not None else self._siguiente_id()
        self.metadata = _metadata_bytes(resolver, d)
        self.cs_patron = d.get('ColorSpace')
        self.referencia = d.get('Ref')
        try:
            self.tipo = int(_resolver_ref(resolver, d.get('PatternType', 1)))
        except (TypeError, ValueError):
            raise RecursoNoSoportado('PatternType inválido')
        if self.tipo not in (1, 2):
            raise RecursoNoSoportado('PatternType %r no soportado' % self.tipo)
        mat = self._lista(d.get('Matrix'))
        self.matriz = tuple(mat[:6]) if len(mat) >= 6 else _matriz_identidad()
        self.color_actual = tuple(int(c) & 0xFF for c in color_actual[:3])
        self.recursos_raw = d.get('Resources')
        rec_res = _resolver_ref(resolver, self.recursos_raw)
        if not isinstance(rec_res, dict) and recursos is not None:
            rec_alt = _resolver_ref(resolver, recursos)
            if isinstance(rec_alt, dict):
                rec_res = rec_alt
        self.recursos = rec_res if isinstance(rec_res, dict) else {}
        self.sombreado = None
        self.teselado = None
        if self.tipo == 2:
            sh = d.get('Shading')
            if sh is None:
                raise RecursoNoSoportado('patrón de sombreado sin /Shading')
            self.sombreado = SombreadoPDF(sh, resolver, presupuesto)
            return
        bbox = self._lista(d.get('BBox'))
        if len(bbox) < 4:
            bbox = [0.0, 0.0, 1.0, 1.0]
        x0, y0, x1, y1 = (float(v) for v in bbox[:4])
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        bbox = (x0, y0, x1, y1)
        xstep = d.get('XStep')
        ystep = d.get('YStep')
        try:
            xstep = float(_resolver_ref(resolver, xstep)) if xstep is not None \
                else (bbox[2] - bbox[0] or 1.0)
            ystep = float(_resolver_ref(resolver, ystep)) if ystep is not None \
                else (bbox[3] - bbox[1] or 1.0)
        except (TypeError, ValueError):
            raise RecursoNoSoportado('XStep/YStep inválidos')
        if xstep == 0.0 or ystep == 0.0:
            raise RecursoNoSoportado('XStep/YStep no pueden ser cero')
        self.bbox, self.xstep, self.ystep = bbox, xstep, ystep
        try:
            self.paint_type = int(_resolver_ref(resolver, d.get('PaintType', 1)))
        except (TypeError, ValueError):
            raise RecursoNoSoportado('PaintType inválido')
        if self.paint_type not in (1, 2):
            raise RecursoNoSoportado('PaintType %r no soportado'
                                     % self.paint_type)
        try:
            self.tiling_type = int(_resolver_ref(resolver,
                                                 d.get('TilingType', 1)))
        except (TypeError, ValueError):
            raise RecursoNoSoportado('TilingType inválido')
        if self.tiling_type not in (1, 2, 3):
            raise RecursoNoSoportado('TilingType %r no soportado'
                                     % self.tiling_type)
        self.fondo = (255, 255, 255)
        datos = _datos_stream(resolver, self.obj)
        if not datos:
            datos = _datos_stream(resolver, dic)
        self.contenido = datos
        color_ini = self.color_actual if self.paint_type == 2 else (0, 0, 0)
        self.teselado = _formularios.PatronTeselado(
            self.id, bbox, xstep, ystep, matriz=self.matriz,
            paint_type=self.paint_type, fondo=self.fondo,
            tiling_type=self.tiling_type, recursos=self.recursos)
        self._construir_ops(datos, color_ini)

    def _resolver(self, obj):
        return _resolver_ref(self.resolver, obj)

    def _lista(self, obj):
        obj = self._resolver(obj)
        if obj is None:
            return []
        if isinstance(obj, (list, tuple)):
            out = []
            for v in obj:
                v = self._resolver(v)
                try:
                    out.append(float(v))
                except (TypeError, ValueError):
                    out.append(0.0)
            return out
        try:
            return [float(obj)]
        except (TypeError, ValueError):
            return []

    def _recurso_patron(self, nombre, rec=None):
        if rec is None:
            rec = self.recursos
        if self.resolver is not None and hasattr(self.resolver, 'recurso'):
            try:
                obj = self.resolver.recurso(rec, 'Pattern', nombre)
            except Exception:
                obj = None
            if obj is not None:
                return obj
        if isinstance(rec, dict):
            sub = self._resolver(rec.get('Pattern'))
            if hasattr(sub, 'dic'):
                sub = sub.dic
            if isinstance(sub, dict):
                obj = sub.get(nombre)
                if obj is None:
                    for k, v in sub.items():
                        if str(k) == str(nombre):
                            obj = v
                            break
                return self._resolver(obj)
        return None

    @staticmethod
    def _identidad_obj(obj, d):
        num = getattr(obj, 'num', None)
        if num is not None:
            return ('ref', num, getattr(obj, 'gen', 0))
        num = getattr(d, 'num', None)
        if num is not None:
            return ('ref', num, getattr(d, 'gen', 0))
        return ('id', id(d))

    def _construir_ops(self, datos, color_ini):
        if self._prof >= MAX_PROF_PATRON or id(self.dic) in self._vistos:
            return
        vistos = set(self._vistos)
        vistos.add(id(self.dic))

        def al_rect(x0, y0, x1, y1, tipo, valor):
            if tipo == 'color':
                self.teselado.rect(x0, y0, x1, y1, valor)
                return
            color_hijo = self.color_actual
            recs = self.recursos
            if tipo == 'patron_res':
                nombre, rec_busc, pcol = valor
                if isinstance(rec_busc, dict):
                    recs = rec_busc
                if pcol is not None:
                    color_hijo = tuple(int(c) & 0xFF for c in pcol[:3])
            elif tipo == 'patron_color':
                nombre, color_hijo = valor
                color_hijo = tuple(int(c) & 0xFF for c in color_hijo[:3])
            elif tipo == 'patron':
                nombre = valor
            else:
                return
            obj = self._recurso_patron(nombre, recs)
            if obj is None:
                return
            d, obj_res = _dict_de(self.resolver, obj)
            if id(d) in vistos:
                return
            # Memoización compartida por raíz: un DAG de patrones comparte
            # nodos entre ramas (evita expandir 2^n caminos).  La clave
            # incluye el color base porque los patrones sin colorear
            # dependen de él.
            ident = self._identidad_obj(obj_res if obj_res is not None
                                        else obj, d)
            es_sin_color = color_hijo != self.color_actual
            try:
                obj_dic = _dict_de(self.resolver, obj)[0]
                pt_hijo = int(_resolver_ref(self.resolver,
                                            obj_dic.get('PaintType', 1)))
            except Exception:
                pt_hijo = 1
            clave_hijo = (ident,
                          color_hijo if (pt_hijo == 2 or es_sin_color)
                          else None)
            if clave_hijo in self._cache_patrones:
                hijo = self._cache_patrones[clave_hijo]
            else:
                try:
                    hijo = PatronPDF(obj, self.resolver,
                                     recursos=recs,
                                     _prof=self._prof + 1, _vistos=vistos,
                                     color_actual=color_hijo,
                                     presupuesto=None, ocg=self.ocg,
                                     _cache=self._cache_patrones)
                except RecursoNoSoportado:
                    self._cache_patrones[clave_hijo] = None
                    return
                self._cache_patrones[clave_hijo] = hijo
            if hijo is None:
                return
            if hijo.tipo == 1:
                self.teselado.hijo(x0, y0, x1, y1, hijo.teselado)
            else:
                # Patrón de sombreado dentro de una celda de mosaico: se
                # aproxima por el color muestreado en el centro del relleno.
                col = hijo.evaluar_pixel((x0 + x1) / 2.0, (y0 + y1) / 2.0,
                                         M_pagina=None, color_actual=color_hijo)
                if col is not None:
                    self.teselado.rect(x0, y0, x1, y1, col)

        _recorrer_rects(datos, color_inicial=color_ini,
                        trazo_inicial=color_ini, resolver=self.resolver,
                        recursos=self.recursos, al_rect=al_rect,
                        prof=self._prof, max_prof=4, ocg=self.ocg,
                        colores_ignorados=(self.paint_type == 2))

    def con_color(self, color):
        """Instancia (cacheada) del patrón sin colorear con otro color base.

        PDF PaintType 2 recibe el color en el `scn` que selecciona el patrón;
        esta fachada permite evaluar/renderizar la misma celda con ese color
        sin reconstruir el árbol de patrones ya cacheado.
        """
        color = tuple(int(c) & 0xFF for c in tuple(color)[:3])
        if self.paint_type != 2 or color == self.color_actual:
            return self
        if color in self._clones_color:
            return self._clones_color[color]
        clon = PatronPDF(self.entrada, self.resolver, recursos=self.recursos,
                         _prof=self._prof, color_actual=color,
                         presupuesto=None, ocg=self.ocg,
                         _cache=self._cache_patrones)
        self._clones_color[color] = clon
        return clon

    def areas_por_color(self, cache=None):
        if self.tipo == 1:
            return self.teselado.areas_por_color(cache)
        return {self.color_medio(cache): 1.0}

    def error_medio_aproximado(self, cache=None):
        if self.tipo == 1:
            return self.teselado.error_medio_aproximado(cache)
        return 0.0

    def color_medio(self, cache=None, M_pagina=None, color_actual=None):
        """Color medio RGB de la celda (tipo 1) o muestreado (tipo 2)."""
        if color_actual is not None and self.paint_type == 2 and \
                self.tipo == 1:
            return self.con_color(color_actual).color_medio(cache, M_pagina)
        if self.tipo == 1:
            return self.teselado.color_medio(cache)
        cache = {} if cache is None else cache
        clave = ('sombreado_medio', self.id)
        if clave in cache:
            return cache[clave]
        if M_pagina is None:
            M_pagina = _matriz_identidad()
        bbox = self.sombreado.bbox or [0.0, 0.0, 1.0, 1.0]
        ac = [0.0, 0.0, 0.0]
        n = 0
        for iy in range(8):
            for ix in range(8):
                # puntos en espacio de patrón -> página (Pattern.Matrix)
                xp = bbox[0] + (bbox[2] - bbox[0]) * (ix + 0.5) / 8.0
                yp = bbox[1] + (bbox[3] - bbox[1]) * (iy + 0.5) / 8.0
                xd, yd = _aplicar(_componer(M_pagina, self.matriz), xp, yp)
                col = self.evaluar_pixel(xd, yd, M_pagina)
                if col is not None:
                    for k in range(3):
                        ac[k] += col[k]
                    n += 1
        res = tuple(int(round(v / n)) for v in ac) if n else (255, 255, 255)
        cache[clave] = res
        return res

    def evaluar_pixel(self, x_dev, y_dev, M_pagina=None, umbral=0.5,
                      max_nivel=64, cache_medias=None, presupuesto=None,
                      stats=None, color_actual=None):
        """Color RGB en (x_dev,y_dev) de dispositivo.

        `M_pagina` mapea espacio de usuario de la página a píxeles de
        dispositivo (identidad por defecto; en `renderizar` es la CTM de
        página).  Para tipo 1 usa `PatronTeselado.evaluar_punto` con corte
        subpíxel `umbral` y color medio; para tipo 2 evalúa el sombreado con
        la matriz efectiva.  `color_actual` sustituye el color base en un
        patrón PaintType 2.  `stats` acumula niveles/medios si se pasa.
        """
        if color_actual is not None and self.paint_type == 2 and \
                self.tipo == 1:
            return self.con_color(color_actual).evaluar_pixel(
                x_dev, y_dev, M_pagina=M_pagina, umbral=umbral,
                max_nivel=max_nivel, cache_medias=cache_medias,
                presupuesto=presupuesto, stats=stats)
        if M_pagina is None:
            M_pagina = _matriz_identidad()
        if self.tipo == 2:
            M_sh = _componer(M_pagina, _componer(self.matriz,
                                                  self.sombreado.matriz))
            return self.sombreado.evaluar(x_dev, y_dev, M_sh,
                                          extend=None, presupuesto=presupuesto)
        M_dev = _componer(M_pagina, self.matriz)
        if cache_medias is None:
            cache_medias = {}
        return self.teselado.evaluar_punto(
            x_dev, y_dev, M_dev, umbral=umbral, max_nivel=max_nivel,
            cache_medias=cache_medias, stats=stats)

    def renderizar(self, W, H, M_pagina=None, umbral=0.5, muestras=1,
                   max_nivel=64, fondo=(255, 255, 255),
                   cache_baldosas=None, usar_baldosas=True,
                   usar_culling=True, color_actual=None):
        """Rasteriza W x H; devuelve `(lista_rgb, stats)` como PatronTeselado."""
        if color_actual is not None and self.paint_type == 2 and \
                self.tipo == 1:
            return self.con_color(color_actual).renderizar(
                W, H, M_pagina=M_pagina, umbral=umbral, muestras=muestras,
                max_nivel=max_nivel, fondo=fondo,
                cache_baldosas=cache_baldosas, usar_baldosas=usar_baldosas,
                usar_culling=usar_culling)
        if self.tipo == 1:
            return self.teselado.renderizar(
                W, H, M_pagina=M_pagina, umbral=umbral, muestras=muestras,
                max_nivel=max_nivel, fondo=fondo,
                cache_baldosas=cache_baldosas, usar_baldosas=usar_baldosas,
                usar_culling=usar_culling)
        if M_pagina is None:
            M_pagina = _matriz_identidad()
        ss = max(1, int(muestras))
        total = ss * ss
        out = []
        stats = {'niveles': 0, 'medios': 0}
        cache = {}
        for y in range(H):
            for x in range(W):
                ac = [0, 0, 0]
                for sy in range(ss):
                    for sx in range(ss):
                        px = x + (sx + 0.5) / ss
                        py = y + (sy + 0.5) / ss
                        c = self.evaluar_pixel(px, py, M_pagina, umbral,
                                               max_nivel, cache)
                        if c is None:
                            c = fondo
                        for k in range(3):
                            ac[k] += c[k]
                out.append(tuple(int(round(v / total)) for v in ac))
        return out, stats

    def renderizar_regiones(self, W, H, M_pagina=None, umbral=0.5,
                            max_nivel=64, fondo=(255, 255, 255),
                            cache_baldosas=None, color_actual=None):
        """Rasterizado por regiones (culling/sólidos/corte subpíxel)."""
        if color_actual is not None and self.paint_type == 2 and \
                self.tipo == 1:
            return self.con_color(color_actual).renderizar_regiones(
                W, H, M_pagina=M_pagina, umbral=umbral,
                max_nivel=max_nivel, fondo=fondo)
        if self.tipo == 1:
            return self.teselado.renderizar_regiones(
                W, H, M_pagina=M_pagina, umbral=umbral,
                max_nivel=max_nivel, fondo=fondo)
        return self.renderizar(W, H, M_pagina=M_pagina, umbral=umbral,
                               max_nivel=max_nivel, fondo=fondo)

    def descender_culling(self, M_dev, x0, y0, x1, y1, umbral=0.5,
                          max_nivel=64):
        """Descenso por regiones (tipo 1); delega en PatronTeselado.

        `M_dev` es la matriz completa patrón→dispositivo (incluye
        `self.matriz`).  Para pasar sólo la CTM de página use
        `descender_culling_pagina`.
        """
        if self.tipo == 1:
            return self.teselado.descender_culling(
                M_dev, x0, y0, x1, y1, umbral=umbral, max_nivel=max_nivel)
        return (self, M_dev, 0, False)

    def descender_culling_pagina(self, M_pagina, x0, y0, x1, y1,
                                 umbral=0.5, max_nivel=64):
        """Como `descender_culling` pero recibe la CTM de página."""
        M_pg = M_pagina if M_pagina is not None else _matriz_identidad()
        return self.descender_culling(_componer(M_pg, self.matriz),
                                      x0, y0, x1, y1, umbral=umbral,
                                      max_nivel=max_nivel)

    def _convertir_baldosa(self, t, M_padre, e_prev_x, e_prev_y, raiz,
                           M_pagina, prof, umbral):
        if prof > MAX_PROF_PATRON:
            raise RecursoNoSoportado('anidamiento de patrones > %d'
                                     % MAX_PROF_PATRON)
        if raiz:
            full = _componer(M_pagina if M_pagina is not None
                             else _matriz_identidad(), t.matriz)
        else:
            full = _componer(M_padre, t.matriz)
        a, b, c, d, e, f = full
        if abs(b) > 1e-6 or abs(c) > 1e-6 or a <= 0 or d <= 0:
            raise RecursoNoSoportado(
                'la baldosa BF exige transformación axis-aligned con escala '
                'positiva (matriz %r); use PatronTeselado/PatronPDF para '
                'matrices rotadas/cizalladas' % (full,))
        tw = max(1, int(round(t.xstep * a)))
        th = max(1, int(round(t.ystep * d)))
        if tw > 4096 or th > 4096:
            raise RecursoNoSoportado(
                'baldosa proyectada %dx%d demasiado grande para caché BF '
                '(%dx%d); use descenso por regiones/PatronTeselado'
                % (tw, th, tw, th))
        ox = int(round(e_prev_x - e)) % tw
        oy = int(round(e_prev_y - f)) % th
        baldosa = _formularios.BaldosaBF(
            t.id & 0xFFFF, tw, th, fondo=t.fondo, ox=ox, oy=oy)
        for op in t.ops:
            if op[0] == 'rect':
                rx0 = int(round(op[1] * a))
                ry0 = int(round(op[2] * d))
                rx1 = int(round(op[3] * a))
                ry1 = int(round(op[4] * d))
                baldosa.rect(rx0, ry0, rx1, ry1, op[5])
            else:
                hijo_t = op[5]
                hijo = self._convertir_baldosa(
                    hijo_t, full, e, f, False, M_pagina, prof + 1, umbral)
                rx0 = int(round(op[1] * a))
                ry0 = int(round(op[2] * d))
                rx1 = int(round(op[3] * a))
                ry1 = int(round(op[4] * d))
                baldosa.hijo(rx0, ry0, rx1, ry1, hijo)
        return baldosa

    def a_baldosa_bf(self, umbral=1, max_prof=MAX_PROF_BALDOSA,
                     M_pagina=None):
        """Convierte el patrón de teselado a `formularios.BaldosaBF`."""
        if self.tipo != 1:
            raise RecursoNoSoportado('a_baldosa_bf solo aplica a PatternType 1')
        return self._convertir_baldosa(
            self.teselado, None, 0.0, 0.0, True, M_pagina, 0, umbral)

    def emitir_bf(self, b, C, M_color, region=None, M_pagina=None,
                  umbral=1, max_prof=MAX_PROF_BALDOSA):
        """Pinta el patrón en un marco `color_alfa.Marco` M_color.

        - Tipo 1: `C` es un `formularios.CacheFormas` ya iniciado; se usa
          `emitir_pintar_baldosa` con caché de baldosa.  Si la celda
          proyectada es menor que `umbral`, se corta al color medio con
          `emitir_pintar_rect` (sin construir baldosa).
        - Tipo 2: `region=(x0,y0,ancho,alto)` y delega en
          `SombreadoPDF.emitir_bf` con `M_dev = M_pagina o Pattern.Matrix o
          Shading.Matrix` sobre el marco de sombreado (requiere que `M_color`
          sea un `sombreado.Marco` o usar `IntegracionSombreados.sh`).
        """
        if region is None:
            region = (0, 0, M_color.W, M_color.H)
        x0, y0, w, h = [int(v) for v in region]
        if self.tipo == 2:
            raise RecursoNoSoportado(
                'PatronPDF.emitir_bf de tipo 2 necesita el marco de sombreado '
                'de SombreadoPDF; use IntegracionSombreados.pintar_patron o '
                'SombreadoPDF.emitir_bf con M_dev efectivo')
        M_pg = M_pagina if M_pagina is not None else _matriz_identidad()
        full = _componer(M_pg, self.matriz)
        tw = max(1, int(round(self.xstep * abs(full[0]))))
        th = max(1, int(round(self.ystep * abs(full[3]))))
        if max(tw, th) < umbral:
            col = self.color_medio(M_pagina=M_pagina)
            _color_alfa.emitir_pintar_rect(
                b, M_color, x0, y0, x0 + w, y0 + h, col)
            return
        baldosa = self.a_baldosa_bf(umbral=umbral, max_prof=max_prof,
                                    M_pagina=M_pagina)
        _formularios.emitir_pintar_baldosa(
            b, C, M_color, baldosa, x0, y0, x0 + w, y0 + h,
            umbral=umbral, max_prof=min(max_prof, MAX_PROF_BALDOSA))


class FormularioPDF:
    """Form XObject (`/Subtype /Form`) con lista de rectángulos y caché BF.

    `rects` es la lista de rellenos sólidos `re ... f` (coordenadas de
    espacio del Form, color RGB) que `formularios.emitir_transformar_lista`,
    `emitir_guardar_lista` y `emitir_dibujar_lista` cachean por
    `(objeto, matriz, tamaño proyectado)` cuantizado (`clave_bytes`).  La
    evaluación Python `rects_transformados` sirve de referencia y para
    Formularios con rellenos de patrón se delega en `PatronPDF` (no en el
    prototipo BF de listas).
    """

    def __init__(self, dic, resolver=None, id_objeto=None, ocg=None,
                 recursos_padre=None):
        self.resolver = resolver
        self.dic, self.obj = _dict_de(resolver, dic)
        d = self.dic
        self.ocg = ocg
        self.recursos_padre = recursos_padre
        self.id_objeto = int(id_objeto) if id_objeto is not None else (
            int(d.get('_id', 1)) if str(d.get('_id', '')).isdigit() else id(d) & 0xFFFF)
        bbox = self._lista(d.get('BBox'))
        self.bbox_ok = len(bbox) >= 4
        self.bbox = tuple(bbox[:4]) if self.bbox_ok else (0.0, 0.0, 1.0, 1.0)
        if self.bbox_ok and (self.bbox[2] < self.bbox[0] or
                             self.bbox[3] < self.bbox[1]):
            x0, y0, x1, y1 = self.bbox
            self.bbox = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        mat = self._lista(d.get('Matrix'))
        self.matriz = tuple(mat[:6]) if len(mat) >= 6 else _matriz_identidad()
        self.recursos_raw = d.get('Resources')
        rec = _resolver_ref(resolver, self.recursos_raw)
        self.recursos_heredados = False
        if not isinstance(rec, dict) and recursos_padre is not None:
            rec = _resolver_ref(resolver, recursos_padre)
            self.recursos_heredados = isinstance(rec, dict)
        self.recursos = rec if isinstance(rec, dict) else {}
        self.grupo = _normalizar_grupo_local(d.get('Group'), resolver)
        self.aislado = bool(self.grupo and self.grupo.get('I'))
        self.knockout = bool(self.grupo and self.grupo.get('K'))
        self.cs_mezcla = (self.grupo or {}).get('CS', 'DeviceRGB')
        self.metadata = _metadata_bytes(resolver, d)
        ref = d.get('Ref')
        ref = _resolver_ref(resolver, ref) if ref is not None else None
        if hasattr(ref, 'dic') and isinstance(getattr(ref, 'dic'), dict):
            ref = ref.dic
        self.referencia = ref if isinstance(ref, dict) else None
        self.oculto = False
        if ocg is not None:
            try:
                self.oculto = not ocg.formulario_visible(d)
            except Exception:
                self.oculto = False
        datos = _datos_stream(resolver, self.obj)
        if not datos:
            datos = _datos_stream(resolver, dic)
        self.contenido = datos
        self.rects = []
        if not self.oculto:
            self._construir_rects()

    def _resolver(self, obj):
        return _resolver_ref(self.resolver, obj)

    def _lista(self, obj):
        obj = self._resolver(obj)
        if obj is None:
            return []
        if isinstance(obj, (list, tuple)):
            return [float(self._resolver(v)) if not isinstance(self._resolver(v), str)
                    else 0.0 for v in obj]
        try:
            return [float(obj)]
        except (TypeError, ValueError):
            return []

    def _construir_rects(self):
        def al_rect(x0, y0, x1, y1, tipo, valor):
            if tipo == 'color':
                self.rects.append((x0, y0, x1, y1, tuple(valor)))
        _recorrer_rects(self.contenido, color_inicial=(0, 0, 0),
                        resolver=self.resolver, recursos=self.recursos,
                        al_rect=al_rect, ocg=self.ocg,
                        clip_bbox=self.bbox if self.bbox_ok else None)

    def grupo_transparencia(self):
        """Devuelve el /Group como `color_pdf.GrupoTransparencia` (o None).

        Interfaz lista para `color_pdf.LienzoColorAlfa.abrir_grupo(grupo)` en
        el integrador de transparencias: el modelo Python expone /S /I /K
        /CS; el camino de ranuras BF guarda esos datos por nivel de Form
        (FORM_GRUPO_S/I/K/CS) pero compone forma a forma, no con un buffer de
        grupo completo (ver COLOR_TRANSPARENCIA.md).
        """
        if self.grupo is None:
            return None
        try:
            return cp.GrupoTransparencia.desde_pdf(self.grupo)
        except Exception:
            return None

    def rects_transformados(self, M_usuario=None, M_dev=None):
        """Rectángulos transformados por `Form.Matrix` y la matriz efectiva.

        Devuelve tuplas `(x0,y0,x1,y1,(r,g,b))` con la caja envolvente en
        dispositivo (válido para traslación/escala/rotación de rectángulos).
        """
        if M_dev is not None:
            M = M_dev
        else:
            M = _componer(M_usuario if M_usuario is not None else _matriz_identidad(),
                          self.matriz)
        sal = []
        for (x0, y0, x1, y1, col) in self.rects:
            puntos = [_aplicar(M, x0, y0), _aplicar(M, x1, y0),
                      _aplicar(M, x0, y1), _aplicar(M, x1, y1)]
            xs = [p[0] for p in puntos]
            ys = [p[1] for p in puntos]
            sal.append((min(xs), min(ys), max(xs), max(ys), col))
        return sal

    def color_medio(self):
        """Color medio por área de los rectángulos (fondo blanco fuera)."""
        x0, y0, x1, y1 = self.bbox
        w = max(1e-9, abs(x1 - x0))
        h = max(1e-9, abs(y1 - y0))
        total = [0.0, 0.0, 0.0]
        area_fill = 0.0
        for (rx0, ry0, rx1, ry1, col) in self.rects:
            area = max(0.0, min(x1, max(x0, rx1)) - max(x0, min(x1, rx0))) * \
                   max(0.0, min(y1, max(y0, ry1)) - max(y0, min(y1, ry0)))
            area_fill += area
            for k in range(3):
                total[k] += col[k] * area
        area_celda = w * h
        area_blanco = max(0.0, area_celda - area_fill)
        return tuple(int(round((total[k] + 255.0 * area_blanco) / area_celda))
                     for k in range(3))

    def emitir_do_bf(self, b, C, M_color, M_dev, x0, y0, ancho, alto,
                     src_base, dst_base, num_celda, extra=0,
                     max_prof=2):
        """Emite `/Do` cacheado con `formularios.CacheFormas`.

        Precondiciones del llamador:
          - `C` es un CacheFormas iniciado; `M_color` es un color_alfa.Marco
            iniciado.
          - `src_base` es la celda 0 del array reversible con la lista de
            rectángulos (7 celdas por forma: x0,y0,x1,y1,r,g,b) del Form en
            espacio local, y `num_celda` contiene su número de formas.
          - `dst_base` es la celda 0 de otro array reversible libre del mismo
            tamaño (el transformado se guarda en la caché y se reutiliza).
          - `M_dev` es la matriz afín local->dispositivo (a,d,e,f; el
            prototipo transforma axis-aligned, sin b/c).
        En acierto de caché se dibuja el slot sin transformar ni recalcular.
        """
        clave = _formularios.clave_bytes(
            self.id_objeto, M_dev, ancho, alto, 0, extra)
        C.cargar_clave(b, clave)
        C.emitir_buscar(b)

        def fallo():
            C.emitir_asignar(b)
            _formularios.emitir_transformar_lista(
                b, C, src_base, dst_base, num_celda,
                M_dev[0], M_dev[3], M_dev[4], M_dev[5])
            C.emitir_guardar_lista(b, C.c('SLOT'), num_celda, 7, dst_base)
            _formularios.emitir_dibujar_lista(b, C, M_color, C.c('SLOT'))

        def acierto():
            _formularios.emitir_dibujar_lista(b, C, M_color, C.c('SLOT'))

        with C.reserva(b, 1) as z:
            b.if_zero(C.c('HIT'), fallo, z[0])
            b.if_nonzero(C.c('HIT'), acierto, z[0])


class IntegracionSombreados:
    """Fachada de operadores (`sh`, `/Pattern cs /P scn`, `/Do`) del lector.

    Uso típico con `pdfparse.ResolvedorRecursos`:

        from pdfparse import ResolvedorRecursos
        res = ResolvedorRecursos(open('f.pdf','rb').read())
        integ = IntegracionSombreados(res, pagina=1)

        # Referencia Python (exacta, con presupuesto en Type 4):
        desc = integ.sombreado('Sh0')
        rgb = desc.evaluar_en_pagina(x, y, M_usuario=CTM)

        # Emisión BF sobre un sombreado.Marco (con_fb=True o callback):
        integ.sh(b, marco_sombreado, 'Sh0', region=(x0,y0,w,h),
                 M_dev=matriz_shading_a_px, al_pixel=callback, iniciar=True)

        # Patrón de mosaico con caché (color_alfa.Marco + CacheFormas):
        pat = integ.patron('P0')
        integ.pintar_patron(b, cache, lienzo_color, 'P0',
                            region=(x0,y0,w,h), umbral=1, max_prof=2)

        # Form XObject /Do cacheado (requiere listas reversibles del lector):
        integ.do(b, cache, lienzo_color, 'Fm0', M_dev, x0,y0,w,h,
                 src_base, dst_base, num_celda)

    Cuando el lector incorpore su framebuffer/span de píxeles, el callback
    `al_pixel(b, M)` de `sh` recibe M.color_r/g/b por píxel y el pintor de
    sombreado queda conectado sin cambiar los descriptores ni los emisores.
    """

    def __init__(self, resolver=None, pagina=1, recursos=None, ocg=None,
                 caches=None, cache_recursos=None):
        self.resolver = resolver
        self.pagina = int(pagina)
        self._recursos_directos = recursos
        self.patron_actual = None
        self.color_solido = (0, 0, 0)
        if ocg is None and resolver is not None:
            try:
                ocg = _ocg.EstadoOCG.desde_resolvedor(resolver)
            except Exception:
                ocg = None
        self.ocg = ocg
        # Cachés persistentes entre páginas (compartidas si se pasa `caches`
        # o `cache_recursos`; si no, propias de esta instancia).
        self.caches = caches if isinstance(caches, dict) else {}
        if cache_recursos is None:
            cache_recursos = self.caches.get('recursos')
        if cache_recursos is None:
            cache_recursos = getattr(getattr(resolver, 'doc', None),
                                     'cache_recursos', None)
        if cache_recursos is None:
            cache_recursos = getattr(resolver, 'cache_recursos', None)
        if cache_recursos is None:
            cache_recursos = _cp_cache.CacheRecursos()
        self.cache_recursos = cache_recursos
        self.caches.setdefault('recursos', cache_recursos)
        self._cache_patrones = self.caches.setdefault(
            'integ_patrones', {})
        self._cache_medios = self.caches.setdefault(
            'integ_medios', {})
        self._cache_sombreados = self.caches.setdefault(
            'integ_sombreados', {})
        self._cache_descriptores = self.caches.setdefault(
            'integ_descriptores', {})

    def recursos(self):
        if self._recursos_directos is not None:
            rec = self._recursos_directos
            if self.resolver is not None and hasattr(self.resolver, 'diccionario'):
                return self.resolver.diccionario(rec)
            return rec
        if self.resolver is not None and hasattr(self.resolver, 'recursos_pagina'):
            return self.resolver.recursos_pagina(self.pagina)
        return {}

    def obtener(self, tipo, nombre, recursos=None):
        rec = self.recursos() if recursos is None else recursos
        try:
            _idr = id(rec)
        except Exception:
            _idr = self.pagina
        _hit = self.cache_recursos.buscar_recurso('Integ:' + str(tipo),
                                                  _idr, nombre)
        if _hit is not None:
            return _hit
        if self.resolver is not None and hasattr(self.resolver, 'recurso'):
            _out = self.resolver.recurso(rec, tipo, nombre)
            self.cache_recursos.guardar_recurso('Integ:' + str(tipo),
                                                _idr, nombre, _out)
            return _out
        if self.resolver is not None and hasattr(self.resolver, 'diccionario'):
            rec = self.resolver.diccionario(rec)
        sub = rec.get(tipo) if isinstance(rec, dict) else None
        if self.resolver is not None and hasattr(self.resolver, 'diccionario'):
            sub = self.resolver.diccionario(sub)
        if isinstance(sub, dict):
            obj = sub.get(nombre)
            if obj is None:
                for k, v in sub.items():
                    if str(k) == str(nombre):
                        obj = v
                        break
            return self.resolver.resolver(obj) if (self.resolver is not None and
                                                   hasattr(self.resolver, 'resolver')) else obj
        return None

    def sombreado(self, nombre, recursos=None, presupuesto=None):
        clave = ('sh', str(nombre), None if recursos is None else id(recursos))
        if clave in self._cache_sombreados:
            return self._cache_sombreados[clave]
        obj = self.obtener('Shading', nombre, recursos)
        if obj is None:
            raise KeyError('sombreado /%s no encontrado en /Shading' % nombre)
        desc = SombreadoPDF(obj, self.resolver, presupuesto)
        self._cache_sombreados[clave] = desc
        return desc

    def patron(self, nombre, recursos=None, color_actual=(0, 0, 0),
               presupuesto=None):
        clave = (str(nombre), tuple(int(c) & 255 for c in color_actual[:3]),
                 None if recursos is None else id(recursos))
        if clave in self._cache_patrones:
            return self._cache_patrones[clave]
        obj = self.obtener('Pattern', nombre, recursos)
        if obj is None:
            raise KeyError('patrón /%s no encontrado en /Pattern' % nombre)
        rec_act = recursos
        if rec_act is None:
            try:
                rec_act = self.recursos()
            except Exception:
                rec_act = None
        pat = PatronPDF(obj, self.resolver, recursos=rec_act,
                        color_actual=color_actual, presupuesto=presupuesto,
                        ocg=self.ocg)
        self._cache_patrones[clave] = pat
        return pat

    def formulario(self, nombre, recursos=None, id_objeto=None):
        obj = self.obtener('XObject', nombre, recursos)
        if obj is None:
            raise KeyError('XObject /%s no encontrado' % nombre)
        d, _ = _dict_de(self.resolver, obj)
        if str(d.get('Subtype', 'Form')) != 'Form':
            raise RecursoNoSoportado('XObject /%s no es /Subtype /Form' % nombre)
        padre = recursos if recursos is not None else self.recursos()
        return FormularioPDF(obj, self.resolver, id_objeto=id_objeto,
                              ocg=self.ocg, recursos_padre=padre)

    def sh(self, b, marco, nombre, region=None, M_dev=None, recursos=None,
           al_pixel=None, extend=None, iniciar=False):
        """Operador `sh`: pinta el sombreado nombrado sobre `marco`."""
        desc = self.sombreado(nombre, recursos)
        desc.emitir_bf(b, marco, region=region, M_dev=M_dev,
                       extend=extend, al_pixel=al_pixel, iniciar=iniciar)
        return desc

    def cs_pattern(self, nombre, recursos=None, color_actual=(0, 0, 0)):
        """`/Pattern cs /nombre scn`: fija el patrón de relleno actual."""
        pat = self.patron(nombre, recursos, color_actual=color_actual)
        self.patron_actual = pat
        return pat

    def scn_solido(self, color=(0, 0, 0)):
        """Vuelve a color sólido (bytes RGB) tras un patrón."""
        self.patron_actual = None
        self.color_solido = tuple(int(c) & 0xFF for c in color[:3])
        return self.color_solido

    @staticmethod
    def _marco_color(lienzo):
        """Desenvuelve LienzoColorAlfa -> color_alfa.Marco si procede."""
        if hasattr(lienzo, 'M') and hasattr(lienzo.M, 'fb'):
            return lienzo.M
        return lienzo

    @staticmethod
    def callback_sombreado(lienzo_color, alfa=255, alfa_cell=None):
        """Callback `al_pixel(b, M_sh)` que escribe en el framebuffer RGBA.

        Conecta sombreado.emitir_axial/emitir_radial (con M.color_x/color_y/
        M.color_r/g/b por pixel) con color_alfa.Marco/color_pdf.LienzoColorAlfa
        mediante `color_alfa.emitir_pintar_pixel`.  Devuelve None si el lienzo
        no tiene framebuffer 4 celdas/pixel.
        """
        marco = IntegracionSombreados._marco_color(lienzo_color)
        if marco is None or getattr(marco, 'fb', None) is None:
            return None
        if hasattr(lienzo_color, 'al_pixel_sombreado'):
            return lienzo_color.al_pixel_sombreado(alfa=alfa,
                                                   alfa_cell=alfa_cell)

        def cb(bf, M_sh):
            _color_alfa.emitir_pintar_pixel(
                bf, marco, M_sh.color_x, M_sh.color_y,
                M_sh.color_r, M_sh.color_g, M_sh.color_b,
                alfa=alfa, alfa_cell=alfa_cell,
                pix4_cell=getattr(M_sh, 'color_pix', None))
        return cb

    def pintar_sh_en_lienzo(self, b, marco_sh, lienzo_color, nombre,
                            region=None, M_dev=None, extend=None, alfa=255,
                            alfa_cell=None, recursos=None, iniciar=False):
        """`sh` real: emite el sombreado sobre un sombreado.Marco y pinta cada
        pixel en el framebuffer RGBA de `lienzo_color` (color_alfa.Marco o
        color_pdf.LienzoColorAlfa).  Punto de llamada de `sh` cuando existe
        framebuffer (sustituye al color medio de `ejecutar_sh`)."""
        cb = self.callback_sombreado(lienzo_color, alfa=alfa,
                                     alfa_cell=alfa_cell)
        if cb is None:
            raise RecursoNoSoportado('lienzo_color sin framebuffer RGBA')
        desc = self.sombreado(nombre, recursos)
        desc.emitir_bf(b, marco_sh, region=region, M_dev=M_dev,
                       extend=extend, al_pixel=cb, iniciar=iniciar)
        return desc

    def pintar_patron(self, b, cache, lienzo_color, nombre=None, region=None,
                      M_pagina=None, recursos=None, umbral=1,
                      max_prof=MAX_PROF_BALDOSA, color_actual=(0, 0, 0),
                      marco_sombreado=None, alfa=255):
        """Pinta el patrón actual (o `nombre`) en un marco color_alfa."""
        if nombre is not None:
            pat = self.cs_pattern(nombre, recursos, color_actual=color_actual)
        else:
            pat = self.patron_actual
        if pat is None:
            raise ValueError('no hay patrón actual; llame antes a cs_pattern')
        marco = self._marco_color(lienzo_color)
        if pat.tipo == 2:
            if marco_sombreado is None and not hasattr(marco, 'k16'):
                raise RecursoNoSoportado(
                    'patrón de sombreado: pase marco_sombreado (o un '
                    'sombreado.Marco) para emitir el gradiente; el color medio '
                    'está en pat.color_medio()')
            M_pg = M_pagina if M_pagina is not None else _matriz_identidad()
            M_dev = _componer(M_pg, _componer(pat.matriz,
                                              pat.sombreado.matriz))
            if marco_sombreado is None:
                return pat.sombreado.emitir_bf(b, marco, region=region,
                                               M_dev=M_dev)
            cb = self.callback_sombreado(marco, alfa=alfa)
            return pat.sombreado.emitir_bf(b, marco_sombreado, region=region,
                                           M_dev=M_dev, al_pixel=cb)
        if cache is None:
            raise ValueError('patrón de teselado: pase CacheFormas en cache')
        pat.emitir_bf(b, cache, marco, region=region,
                      M_pagina=M_pagina, umbral=umbral, max_prof=max_prof)
        return pat

    def color_medio_patron(self, nombre, recursos=None, color_actual=(0, 0, 0),
                           M_pagina=None):
        """Color medio cacheado de un patrón (para fallback de `scn`)."""
        pat = self.patron(nombre, recursos, color_actual=color_actual)
        return pat.color_medio(cache=self._cache_medios, M_pagina=M_pagina)

    def config_lector(self, lienzo=None, pintor_sh=None, pintor_patron=None,
                      **extra):
        """Config de `lector.construir` a partir de los recursos del PDF.

        Extrae ExtGState/ColorSpace/Shading/Pattern de la pagina (con
        herencia) y devuelve el dict listo para `construir`/`construir_desde_pdf`.
        """
        cfg = {}
        if self.resolver is not None and hasattr(self.resolver,
                                                 'extraer_recursos'):
            rec = self.recursos()
            ex = self.resolver.extraer_recursos(rec, self.pagina)
            cfg['color_spaces'] = ex.get('color_spaces', {})
            cfg['extgstates'] = ex.get('extgstates', {})
            cfg['shadings'] = ex.get('shadings', {})
            cfg['patterns'] = ex.get('patterns', {})
            cfg['xobjects'] = ex.get('xobjects', {})
            cfg['errores_recursos'] = ex.get('errores', [])
        cfg['resolver'] = self.resolver
        cfg['recursos'] = self.recursos()
        cfg['pagina'] = self.pagina
        if lienzo is not None:
            cfg['lienzo'] = lienzo
        if pintor_sh is not None:
            cfg['pintor_sh'] = pintor_sh
        if pintor_patron is not None:
            cfg['pintor_patron'] = pintor_patron
        cfg.update(extra)
        return cfg

    def do(self, b, cache, lienzo_color, nombre, M_dev, x0, y0, ancho, alto,
           src_base, dst_base, num_celda, recursos=None, extra=0,
           id_objeto=None):
        """Operador `Do`: dibuja el Form XObject con caché de lista."""
        form = self.formulario(nombre, recursos, id_objeto=id_objeto)
        if getattr(form, 'oculto', False):
            return form
        form.emitir_do_bf(b, cache, lienzo_color, M_dev, x0, y0, ancho, alto,
                          src_base, dst_base, num_celda, extra=extra)
        return form

    def filtrar_contenido(self, datos, recursos=None):
        """Filtra un content stream con el estado OCG de la página."""
        if self.ocg is None:
            return bytes(datos) if not isinstance(datos, str) else datos.encode('latin-1')
        return self.ocg.filtrar(datos, recursos=recursos)

    def evaluar_sombreado(self, nombre, x, y, M_usuario=None, extend=None,
                          recursos=None, presupuesto=None):
        """Color RGB de un `sh` en el punto de página/usuario (x,y)."""
        desc = self.sombreado(nombre, recursos, presupuesto)
        return desc.evaluar_en_pagina(x, y, M_usuario=M_usuario,
                                      extend=extend, presupuesto=presupuesto)

    @staticmethod
    def preparar_motor_sombreado(ancho, alto, base=100, con_fb=True,
                                 con_tabla=True, max_muestras=256):
        """Crea un `sombreado.Marco` con la geometría de página indicada."""
        return _sombreado.Marco(ancho=ancho, alto=alto, base=base,
                                con_fb=con_fb, con_tabla=con_tabla,
                                max_muestras=max_muestras)

    @staticmethod
    def preparar_cache_formas(base=100, n_slots=4, cap=256,
                              politica='lru'):
        """Crea un `formularios.CacheFormas` para baldosas/Formularios."""
        return _formularios.CacheFormas(n_slots=n_slots, cap=cap,
                                        politica=politica, base=base)

    @staticmethod
    def preparar_lienzo_color(ancho, alto, base=100, con_clip=False,
                              con_grupo=False):
        """Crea un `color_alfa.Marco` (RGBA premultiplicado) para patrones."""
        return _color_alfa.Marco(ancho, alto, base=base,
                                 con_grupo=con_grupo, con_clip=con_clip)


def config_desde_pdf(datos, pagina=1, config=None, contrasena=b''):
    """Extrae recursos de un PDF (bytes) y devuelve el dict de `construir`.

    Punto de entrada Python equivalente al `RecursosRuntime` de pdfparse:
    recorre pagina/herencia y normaliza ExtGState, ColorSpace (incluidas LUT
    de tinta), Shading, Pattern y XObject.  Las entradas no soportadas se
    omiten y quedan en `cfg['errores_recursos']`.

    Cifrado estándar (/Encrypt /Standard R2..R6, ver cifrado.py): se pasa
    `contrasena` (o `config['contrasena']`/`config['password']`) y
    `config['modo_cifrado']` ('auto' por defecto; 'marcar', 'error',
    'ignorar').  El estado queda en `cfg['cifrado']`
    (`resumen_cifrado()`); si el cifrado no se soporta o la contraseña no
    vale, el fallback es limpio (contenido vacío, sin excepción en 'auto').
    """
    from pdfparse import ResolvedorRecursos, RecursosRuntime
    cfg = dict(config or {})
    caches = cfg.get('caches')
    if not isinstance(caches, dict):
        caches = crear_caches_persistentes(
            glifos=cfg.get('cache_glifos'), recursos=cfg.get('cache_recursos'),
            paginas=cfg.get('cache_paginas'), flujos=cfg.get('cache_flujos'))
    cfg['caches'] = caches
    if contrasena in (None, b'', ''):
        contrasena = cfg.pop('contrasena', cfg.pop('password', b''))
    else:
        cfg.pop('contrasena', None)
        cfg.pop('password', None)
    modo = cfg.pop('modo_cifrado', 'auto')
    res = ResolvedorRecursos(datos, modo_cifrado=modo, contrasena=contrasena,
                             caches=caches)
    rt = RecursosRuntime(res, pagina, caches=caches,
                         cache_recursos=cfg.get('cache_recursos'))
    ex = rt.config_lector()
    cfg['cifrado'] = res.resumen_cifrado()
    # Conexión BF en runtime: si el cifrado tiene emisores BF (R2..R4 RC4 o
    # AES-128), cfg['cifrado_bf'] resume el plan; el runtime se crea con
    # res.plan_cifrado_bf(work) y se puede pasar en cfg['cifrado_bf_runtime']
    # a construir() para conectar el hook del Parser (streams/ObjStm/Form).
    try:
        if res.cifrado and res.soporta_cifrado_bf():
            cfg['cifrado_bf'] = {
                'soporta': True,
                'plan': res.plan_cifrado_bf().plan_bf(),
            }
        elif res.cifrado:
            cfg['cifrado_bf'] = {
                'soporta': False,
                'motivo': 'sin emisores BF para esta revisión/método '
                          '(R5/R6 con SHA-2 o cifrado no soportado); '
                          'ruta Python',
            }
    except Exception as exc:
        cfg['cifrado_bf'] = {'soporta': False, 'motivo': str(exc)}
    cfg.setdefault('resolver', res)
    cfg['color_spaces'] = dict(ex.get('color_spaces') or {})
    cfg['color_spaces'].update(cfg.get('color_spaces') or {})
    # /DefaultGray /DefaultRGB /DefaultCMYK: sustituyen a los Device* del
    # contenido (y a sus alias G/RGB/CMYK) cuando estan en /Resources.
    for _dev, _def, _alias in (
            ('DeviceGray', 'DefaultGray', ('G',)),
            ('DeviceRGB', 'DefaultRGB', ('RGB',)),
            ('DeviceCMYK', 'DefaultCMYK', ('CMYK',))):
        if _def in cfg['color_spaces']:
            _val = cfg['color_spaces'][_def]
            cfg['color_spaces'][_dev] = _val
            for _a in _alias:
                cfg['color_spaces'][_a] = _val
    cfg['extgstates'] = dict(ex.get('extgstates') or {})
    cfg['extgstates'].update(cfg.get('extgstates') or {})
    shadings = dict(ex.get('shadings') or {})
    shadings.update(cfg.get('shadings') or {})
    cfg['shadings'] = shadings
    patterns = dict(ex.get('patterns') or {})
    patterns.update(cfg.get('patterns') or {})
    cfg['patterns'] = patterns
    cfg.setdefault('recursos', ex.get('recursos'))
    cfg.setdefault('pagina', pagina)
    cfg.setdefault('errores_recursos', ex.get('errores_recursos', []))
    return cfg


def construir_desde_pdf(datos, b=None, pagina=1, config=None,
                        contrasena=b''):
    """`construir` a partir de bytes de PDF con extraccion de /Resources.

    Uso tipico con framebuffer y sombreados reales:
        lienzo = cp.LienzoColorAlfa(W, H, ...)
        cfg = config_desde_pdf(datos, pagina, {'lienzo': lienzo})
        construir_desde_pdf(datos, b, pagina, cfg)
    Acepta `contrasena` (o `config['contrasena']`/`config['password']`) para
    PDFs cifrados con el handler estándar; ver `config_desde_pdf` y
    CIFRADO.md.  El operador `sh` usa `cfg['shadings']` (SombreadoPDF) y, si
    el llamador pasa `pintor_sh=(b, desc, nombre, ctx)->bool`, emite ahi el
    pintor real; sin hook cae a `desc.color_aprox()` (color medio/constante).
    `scn` con nombre de patron fija `PATRON_ID` y el color medio del patron;
    el pintor real por tile esta en `IntegracionSombreados.pintar_patron`.
    """
    cfg = config_desde_pdf(datos, pagina, config, contrasena=contrasena)
    return construir(b, cfg)


def regiones_logicas():
    """Rangos logicos de las regiones con direccionamiento lineal propio."""
    import flate as _flate
    import pdfparse as _pp
    _FORM_LO, _FORM_HI = LINEAL_LOG, 18_001
    _FILTC_LO, _FILTC_HI = 18_500, 18_515
    _FILT_LO, _FILT_HI = 18_500, 69_793
    _PCACHE_LO = PAGE_CACHE_BASE
    _PCACHE_HI = PAGE_CACHE_BASE + PAGE_CACHE_SLOTS * PAGE_CACHE_STRIDE + 1
    _SES_LO, _SES_HI = SESION_Q_BASE, SESION_Q_BASE + MAX_SES
    _OCG_LO, _OCG_HI = 141_900, 142_100
    _PEXT_LO = _pp.PARSER_EXTRA_BASE
    _PEXT_HI = _PEXT_LO + _pp.PARSER_EXTRA_MAX
    _CONT_LO, _CONT_HI = 159_500, 365_000
    _FLATE_LO = _pp.FLATE_OFF
    _FLATE_HI = _pp.FLATE_OFF + _flate.disposicion(0, 0)['TABLA_TOTAL'] + 16
    _WORK_LO = INFLATE_WORK + len(inflate.NOMBRES_ESTADO)
    _WORK_HI = INFLATE_WORK + 1260
    bloques_lineales = [
        (_FORM_LO, _FORM_HI),
        (_PCACHE_LO, _PCACHE_HI), (_SES_LO, _SES_HI),
        (_OCG_LO, _OCG_HI),
        (_TRANS_LO, _TRANS_HI), (_FILT_LO, _FILT_HI),
        (_FLATE_LO, _FLATE_HI), (_CONT_LO, _CONT_HI),
        (_patron_bf.BASE, _patron_bf._next),
        (AUX2, AUX2 + 512),
        (texto_runtime.TEXTO_BASE, texto_runtime.TEXTO_END),
        (_malla_rt.MALLA_LINEAL_LO, _malla_rt.MALLA_LINEAL_HI),
        (FUENTES_FLAT_LOG, FUENTES_FLAT_LOG + FUENTES_FLAT_SIZE),
    ]
    bloques_step2 = [
        (CAM_STATE_LOG, CAM_STATE_LOG + CAM_STATE_CELDAS),
        (_WORK_LO, _WORK_HI),
        (TXA_BASE, TXA_BASE + 20),
        (_fuentes_rt.FR_TAB_LOG, _fuentes_rt.FR_TAB_END),
        (DCT_WORK_LOG, DCT_WORK_LOG + DCT_WORK_CELDAS),
        (_pp.PAT_OPS_BASE, _pp.PAT_LAST_LOG + 1),
    ]
    reg = [(lo, 0, 2, hi) for lo, hi in bloques_lineales]
    reg += [(lo, 0, 2, hi) for lo, hi in bloques_step2]
    reg.append((_pp.DCT_COEF_LOG, 0, 2,
                _pp.DCT_COEF_LOG + _pp.DCT_COEF_CELDAS))
    reg += [(lo, 0, pa, hi) for lo, _fi, pa, hi in PIN_REGIONES]
    reg.append((_malla_rt.MALLA_ARENA_BASE, 0, 2, _malla_rt.MALLA_ARENA_HI))
    return reg


def mapeables_logicos():
    """Rangos logicos que, aun estando en la zona lineal, se mapean compactos."""
    import pdfparse as _pp
    _FILTC_LO, _FILTC_HI = 18_500, 18_515
    _PEXT_LO = _pp.PARSER_EXTRA_BASE
    _PEXT_HI = _PEXT_LO + _pp.PARSER_EXTRA_MAX
    return [
        (ARENA_LOG, INFLATE_WORK + len(inflate.NOMBRES_ESTADO)),
        (STREAM_BASE, STREAM_BASE + STREAM_SCALARS),
        (_PEXT_LO, _PEXT_HI),
        (PTMP_BASE, PTMP_END),
        (_llamadas.BASE, _llamadas.BASE + _llamadas.CELDAS),
    ]


def preparar_layout_estandar(b1, k_scratch=64):
    """Calcula layout fisico estandar (BF de 8 ordenes) para el lector.

    `b1` es la pasada solo=True ya construida. Devuelve
    (mapa, regiones, arena, lineal, lineal_fis).  Por debajo del PDF/arena
    (PDF_FIS) se colocan, de arriba abajo y sin solapes: celdas mapeadas
    (estaticas + estado del parser + temporales), regiones paso 2 (trabajo
    de inflate, TXA, anotaciones) y bloques lineales (Forms, filtros,
    anotaciones, cache, sesion, OCG, contenido y tablas flate). Cada region
    reserva ademas huecos fisicos contiguos en sus dos extremos para los
    temporales que trabajan con sus celdas.
    """
    from bfasm import resolver_layout, _desempaquetar_trans
    import flate as _flate
    import pdfparse as _pp
    arena = (ARENA_LOG, ARENA_FIS)
    _FORM_LO, _FORM_HI = LINEAL_LOG, 18_001
    _FILTC_LO, _FILTC_HI = 18_500, 18_515
    _FILT_LO, _FILT_HI = 18_500, 69_793
    _PCACHE_LO = PAGE_CACHE_BASE
    _PCACHE_HI = PAGE_CACHE_BASE + PAGE_CACHE_SLOTS * PAGE_CACHE_STRIDE + 1
    _SES_LO, _SES_HI = SESION_Q_BASE, SESION_Q_BASE + MAX_SES
    _OCG_LO, _OCG_HI = 141_900, 142_100
    _PEXT_LO = _pp.PARSER_EXTRA_BASE
    _PEXT_HI = _PEXT_LO + _pp.PARSER_EXTRA_MAX
    _CONT_LO, _CONT_HI = 159_500, 365_000
    _FLATE_LO = _pp.FLATE_OFF
    _FLATE_HI = _pp.FLATE_OFF + _flate.disposicion(0, 0)['TABLA_TOTAL'] + 16
    _PDF_FIS = ARENA_FIS + 2 * (_pp.PDF_BASE - ARENA_LOG)
    _WORK_LO = INFLATE_WORK + len(inflate.NOMBRES_ESTADO)
    _WORK_HI = INFLATE_WORK + 1260
    mapeables = mapeables_logicos()
    bloques_lineales = [
        (_FORM_LO, _FORM_HI),
        (_PCACHE_LO, _PCACHE_HI), (_SES_LO, _SES_HI),
        (_OCG_LO, _OCG_HI),
        (_TRANS_LO, _TRANS_HI), (_FILT_LO, _FILT_HI),
        (_FLATE_LO, _FLATE_HI), (_CONT_LO, _CONT_HI),
        (_patron_bf.BASE, _patron_bf._next),
        (AUX2, AUX2 + 512),
        (texto_runtime.TEXTO_BASE, texto_runtime.TEXTO_END),
        (_malla_rt.MALLA_LINEAL_LO, _malla_rt.MALLA_LINEAL_HI),
        (FUENTES_FLAT_LOG, FUENTES_FLAT_LOG + FUENTES_FLAT_SIZE),
        (GEO_LOG, GEO_LOG + GEO.celdas),
    ]
    # Bloques grandes y calientes primero, junto a las celdas mapeadas.
    _HOT_LINEALES = [
        (GEO_LOG, GEO_LOG + GEO.celdas),
        (_PCACHE_LO, _PCACHE_HI), (_SES_LO, _SES_HI),
        (_OCG_LO, _OCG_HI),
        (_patron_bf.BASE, _patron_bf._next),
        (AUX2, AUX2 + 512),
        (texto_runtime.TEXTO_BASE, texto_runtime.TEXTO_END),
        (_malla_rt.MALLA_LINEAL_LO, _malla_rt.MALLA_LINEAL_HI),
    ]
    _COLD_LINEALES = [
        (FUENTES_FLAT_LOG, FUENTES_FLAT_LOG + FUENTES_FLAT_SIZE),
        (_FORM_LO, _FORM_HI), (_TRANS_LO, _TRANS_HI),
        (_FILT_LO, _FILT_HI), (_CONT_LO, _CONT_HI),
        (_FLATE_LO, _FLATE_HI),
    ]
    bloques_step2 = [
        (CAM_STATE_LOG, CAM_STATE_LOG + CAM_STATE_CELDAS),
        (_WORK_LO, _WORK_HI),
        (TXA_BASE, TXA_BASE + 20),
        (_fuentes_rt.FR_TAB_LOG, _fuentes_rt.FR_TAB_END),
        (DCT_WORK_LOG, DCT_WORK_LOG + DCT_WORK_CELDAS),
        (_pp.PAT_OPS_BASE, _pp.PAT_LAST_LOG + 1),
    ]
    # Los bloques de `puro.py` se reparten solos; lo demás va en celdas pares.
    def _paso(lo):
        return 1 if lo == GEO_LOG else 2
    _reg_prov = [(lo, 0, _paso(lo), hi) for lo, hi in bloques_lineales]
    _reg_prov += [(lo, 0, 2, hi) for lo, hi in bloques_step2]
    _reg_prov.append((_pp.DCT_COEF_LOG, 0, 2,
                      _pp.DCT_COEF_LOG + _pp.DCT_COEF_CELDAS))
    _reg_prov += [(lo, 0, pa, hi) for lo, _fi, pa, hi in PIN_REGIONES]
    _reg_prov.append((_malla_rt.MALLA_ARENA_BASE, 0, 2, _malla_rt.MALLA_ARENA_HI))
    b1.regiones = list(_reg_prov)
    mapa = resolver_layout(b1, k_scratch=k_scratch, mapeables=mapeables)
    mapa = {k: _salto.esquiva(v) for k, v in mapa.items()}
    _mapped_span = max(mapa.values()) + 1
    _mapped_base = 0
    # Huecos fisicos libres para celdas positivas nuevas sin recalcular el
    # layout global.  Se colocan entre el bloque mapeado y las regiones.
    _RESERVA_POS = 8192
    # las primeras son el marco de la aritmética (arit_puro.py)
    b1.marco_arit = (_mapped_span // _salto.S + 1) * _salto.S + _puro.FASE
    cursor = _mapped_span + _RESERVA_POS
    regiones = []
    reg_scratch = []
    K_EXT = 2  # huecos de scratch a cada extremo de la region
    # Entre los huecos y la region quedan celdas a cero para el carril T de los
    # accesos indexados (arit_puro.py).  Huecos y datos van en celdas pares.
    K_CARRIL = 4
    def _coloca(lo, hi, paso):
        nonlocal cursor
        size = paso * (hi - lo)
        sbs = (cursor + 1) // 2 * 2
        fi = sbs + 2 * K_EXT + K_CARRIL
        if paso == 1:
            fi += (_puro.FASE - fi) % _salto.S
        regiones.append((lo, fi, paso, hi))
        sbe = (fi + size + 1) // 2 * 2 + K_CARRIL
        reg_scratch.append((lo, hi, sbs, K_EXT, sbe, K_EXT))
        cursor = sbe + 2 * K_EXT + 2
    # Mapeadas abajo del todo; regiones calientes encima, luego paso 2 y frias.
    for lo, hi in _HOT_LINEALES:
        _coloca(lo, hi, _paso(lo))
    for lo, hi in bloques_step2:
        _coloca(lo, hi, 2)
    for lo, hi in _COLD_LINEALES:
        _coloca(lo, hi, _paso(lo))
    assert _PDF_FIS == _PIN_PDF_FIS
    assert cursor <= PINTOR_FIS, (
        'bloques fisicos no caben bajo el pintor', cursor, PINTOR_FIS)
    for (u, v, _w) in _desempaquetar_trans(b1.trans):
        for x in (u, v):
            if (x >= LINEAL_LOG and x < ARENA_LOG and x != 102400
                    and not any(lo <= x < hi for lo, hi in mapeables)):
                assert (any(lo <= x < hi for lo, hi in bloques_lineales) or
                        any(lo <= x < hi for lo, hi in bloques_step2) or
                        (_malla_rt.MALLA_LINEAL_LO <= x < _malla_rt.MALLA_LINEAL_HI)), (
                    'celda lineal fuera de bloques', x)
    # Ningun rango fisico puede solaparse con otro ni con el bloque mapeado.
    ocupa = [False] * (cursor + 2)
    for lo, fi, pa, hi in regiones:
        span = pa * (hi - lo)
        assert fi >= _mapped_span, ('region pisa celdas mapeadas', lo, fi)
        for k in range(fi, fi + span):
            assert not ocupa[k], ('solape fisico', k)
            ocupa[k] = True
    for _lo, _hi, sbs, ks, sbe, ke in reg_scratch:
        assert sbs >= _mapped_span, ('scratch pisa celdas mapeadas', _lo, sbs)
        for k in range(sbs, sbs + 2 * ks):
            assert not ocupa[k], ('solape scratch fisico', k)
            ocupa[k] = True
        for k in range(sbe, sbe + 2 * ke):
            assert not ocupa[k], ('solape scratch fisico', k)
            ocupa[k] = True
    # mapa ya en posiciones fisicas 0..span-1
    assert min(mapa.values()) >= 0
    assert max(mapa.values()) < _mapped_span
    # Regiones de arena paso 2 con direccion fisica fija y sin solapes:
    #  - DCT_COEF va tras STREAM (que termina en _pp.STREAM_LAST_LOG);
    #  - MALLA_ARENA ocupa la cola alta (geometria + framebuffer);
    #  - las tablas del pintor van a continuacion, por encima de 33.26 M.
    _DCT_ARENA_FIS = DCT_COEF_FIS
    _DCT_ARENA_SPAN = 2 * _pp.DCT_COEF_CELDAS
    _MALLA_ARENA_FIS = MALLA_ARENA_FIS
    _MALLA_ARENA_SPAN = 2 * (_malla_rt.MALLA_ARENA_HI - _malla_rt.MALLA_ARENA_BASE)
    assert _DCT_ARENA_FIS > ARENA_FIS + 2 * (_pp.STREAM_LAST_LOG - 1 - ARENA_LOG)
    assert _DCT_ARENA_FIS + _DCT_ARENA_SPAN + 12 <= _MALLA_ARENA_FIS
    assert _MALLA_ARENA_FIS + _MALLA_ARENA_SPAN + 6 <= _PIN_TABLAS_FIS
    # Sin huecos de scratch: los extremos de estas regiones son del pintor.
    regiones += PIN_REGIONES
    for _lo, _fi, _hi, _span in (
            (_pp.DCT_COEF_LOG, _DCT_ARENA_FIS,
             _pp.DCT_COEF_LOG + _pp.DCT_COEF_CELDAS, _DCT_ARENA_SPAN),
            (_malla_rt.MALLA_ARENA_BASE, _MALLA_ARENA_FIS,
             _malla_rt.MALLA_ARENA_HI, _MALLA_ARENA_SPAN)):
        assert _fi % 2 == 0 and _fi - K_CARRIL - 2 * K_EXT >= _mapped_span
        assert _fi + _span + K_CARRIL + 2 * K_EXT <= TAPE_CELDAS
        regiones.append((_lo, _fi, 2, _hi))
        reg_scratch.append((_lo, _hi, _fi - K_CARRIL - 2 * K_EXT, K_EXT,
                            _fi + _span + K_CARRIL, K_EXT))
    # Reasigna los temporales que trabajan con celdas de una region a los
    # huecos de scratch de esa misma region (extremo mas cercano).
    from bisect import bisect_right
    reg_scratch.sort(key=lambda x: x[0])
    _los = [r[0] for r in reg_scratch]
    def _reg_de(x):
        i = bisect_right(_los, x) - 1
        if i >= 0:
            lo, hi = reg_scratch[i][0], reg_scratch[i][1]
            if lo <= x < hi:
                return i
        return -1
    cont_ini = [0] * len(reg_scratch)
    cont_fin = [0] * len(reg_scratch)
    for u, v, w in _desempaquetar_trans(b1.trans):
        if u < 0 and v >= 0:
            t, x = u, v
        elif v < 0 and u >= 0:
            t, x = v, u
        else:
            continue
        ri = _reg_de(x)
        if ri < 0:
            continue
        if mapa.get(t, -1) >= _mapped_span:
            continue
        lo, hi, sbs, ks, sbe, ke = reg_scratch[ri]
        if 2 * x < lo + hi:
            mapa[t] = sbs + 2 * (cont_ini[ri] % ks)
            cont_ini[ri] += 1
        else:
            mapa[t] = sbe + 2 * (cont_fin[ri] % ke)
            cont_fin[ri] += 1
    return mapa, regiones, arena, LINEAL_LOG, None


if __name__ == '__main__':
    arena = (ARENA_LOG, ARENA_FIS)
    def pasada(b, **opciones):
        apunta = _llamadas.Apunta(**opciones)
        apunta.b.marco_arit = b.marco_arit
        apunta.programa(construir)
        _llamadas.Llamadas(b, apunta).programa(construir)

    opciones = dict(solo=True, arena=arena, lineal=LINEAL_LOG)
    b1 = BF(**opciones)
    pasada(b1, **opciones)
    mapa, regiones, arena, lineal, lineal_fis = preparar_layout_estandar(b1)
    # Compactar los temporales negativos a -1..-K como hace layout_dev.py:
    # el emisor reutiliza esos huecos de scratch y el BF sale determinista.
    rt = {}
    slots = set()
    for _k, _v in mapa.items():
        if _k >= 0:
            rt[_k] = _v
        else:
            slots.add(_v)
    for _i, _v in enumerate(sorted(slots), 1):
        rt[-_i] = _v
    # El grafo de la pasada solo=True ya no hace falta: liberarlo antes de
    # emitir el BF final reduce mucho el pico de memoria de la generacion.
    import gc
    _marco = b1.marco_arit
    del b1
    gc.collect()
    opciones = dict(mapa=rt, arena=arena, lineal=lineal, regiones=regiones,
                    lineal_fis=lineal_fis)
    b2 = BF(**opciones)
    b2.marco_arit = _marco
    import sys as _sys
    b2._stream = _sys.stdout
    pasada(b2, **opciones)
    b2.texto()
