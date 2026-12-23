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
  - Reconoce recursos `/XObject /Subtype /Image` y `/Nombre Do`, lee el
    diccionario de imagen en tiempo de ejecución (/Width /Height /ColorSpace
    /BitsPerComponent /Decode /Filter /DecodeParms /ImageMask /Length),
    decodifica sin filtro, FlateDecode, ASCIIHexDecode, RunLengthDecode y
    DCTDecode (JPEG baseline y progresivo SOF2 runtime, dct_runtime.py)
    directamente del PDF a la arena de imágenes (IMG_BASE) y pinta la imagen
    como una ranura más (SKIND=3) en el modelo de formas: DeviceGray/RGB/
    CMYK, Indexed RGB (lookup directo), ImageMask 1 bpc y remuestreo nearest
    o box por media de muestras cubiertas, con volteos según el signo de la
    CTM. Las imágenes que caben en IMG_MAX = 131 072 bytes de muestras usan
    ese camino; las mayores (p. ej. imágenes de decenas de miles de píxeles
    por lado) pasan por
    imagen_rt_stream.py: decodificación streaming por filas, sin cargar la
    imagen original, con reescalado caja/nearest al rectángulo destino
    (O(1) muestras por píxel de salida y buffer de salida acotado a la
    página, hasta 1 M de píxeles). Mantiene ASCII85/LZW/predictores para
    imágenes pequeñas por el pipeline genérico; JPEG baseline tiene ruta
    runtime DCTDecode (dct_runtime.py, baseline y progresivo SOF2);
    JPX/JBIG2, SMask/Mask, bilineal e inline BI/ID/EI conservan sus límites
    (ver README).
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
    guardan y restauran CTM, colores y grosor en una pila de 32 niveles.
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
siguientes y README.md). La página pedida se localiza con xref clásica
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
(ARENA_LOG = 20 000 000, física 7000 + 2 * (lógica - ARENA_LOG)).

Las celdas estáticas usan un layout compacto calculado por `bfasm.resolver_layout`
a partir de una pasada previa `BF(solo=True)`; con todas las integraciones
(color, texto, imágenes, formularios, sombreados, dígitos) caben por debajo de
ARENA_FIS = 7000. Las celdas del analizador, el estado de inflate y los
buffers indexados viven en una arena física con paso 2 (celdas pares para
datos, impares libres como pasillo) separada del layout compacto:
`física = ARENA_FIS + 2 * (lógica - ARENA_LOG) = 7000 + 2 * (lógica - 20 000 000)`
(el estado del analizador cabe en 639 de las 768 celdas de STATE_BASE..
INFLATE_WORK, física 7000..8276; INFLATE_WORK = 20 000 768, física
8536..11 020; TXA_* en 20 002 048..20 002 067, física 11 096..11 136; y la
región lineal de contenido/flate/formularios ocupa 12 000..~506 679).
Reparto estático: temporales de tmp() en el hueco 1048..1799 (antes de
GSTATE_BASE=1800), color 6300..7243, ranuras de forma 7300..8195 (stride 56,
con SPAL=48), estado de caminos grandes en 9200..9288, I_* en 8300..<8433, cabecera LENPDF/HCAMPO/HA/HB/HB2
en 8500..8504, texto estático TXS=4300..4355, P_WORK=4400..4462, TQG
4470..4949 (32×15); formularios 2600..2799; D_SAVE en 5500..5513 y tiras
temporales decimales en 5520..6299, 720..759 y 2568..2599. La arena coloca
PDF_BASE = 20 500 000 (PDF_MAX 3 730 000 + AUX 131 072), XRBUF (131 072),
OSBUF (131 072), arrays de cabecera ObjStm (4096+4096), IMG (131 072), Forms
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
import cobertura as _cobertura
import color_pdf as cp
import trans_bf
import transparencia_bf as _tr_bf
import smask_runtime as _sm_rt
import smask_parser as _smp
import color_bf_runtime
import mallas as _mallas
import malla_runtime_bf as _malla_rt
import digitos
import curvas_bf
import patron_bf as _patron_bf
import tarjetas
import ocg as _ocg
import cache_persistente as _cp_cache
import anot_runtime as _anot_rt
import anot_ap_bf
import anot_widgets_bf
import anot_bridge_bf
import firmas_bf
import fuentes_runtime as _fuentes_rt
import texto_runtime
import imagen_rt_stream as _irts
import fuentes_contornos_runtime as _fucont
import fuentes_bf as _fbf_mod
from pdfparse import (Parser as PdfParser, PDF_BASE, ARENA_LOG,
                      TAPE_CELDAS, ARENA_FIS, FORM_CONTENT_BASE, FORM_CONTENT_MAX,
                      SMASK_BUF_BASE, SMASK_BUF_MAX,
                      FORM_MAX_DEPTH, LINEAL_LOG, IMG_BASE, IMG_MAX,
                      STREAM_BASE, STREAM_SCALARS,
                      DCT_COEF_LOG, DCT_COEF_CELDAS,
                      IMG_PAL_MAX, INFLATE_WORK, SBUF_LOG, SBUF_MAX,
                      FB_LOG, FB_MAX_PX, PAL_LOG, PAL_MAX, PAL_R_LOG,
                      PAL_G_LOG, PAL_B_LOG, FB_LAST_LOG,
                      PAGE_CACHE_BASE, PAGE_CACHE_SLOTS, PAGE_CACHE_STRIDE,
                      CACHE_PERSIST_BASE, CACHE_PERSIST_FIN,
                      CACHE_PERSIST_END, PDF_VENTANA, ANOT_DIN_BASE,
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
# Sesión BF persistente (v0.15/v0.16): cabecera con cola de páginas
#   "0 LADO NPAG P1 P2 ... PN\n"  (lote; el 0 inicial es centinela)
#   "0 LADO 0 TAMANO_PDF\n"       (rango interactivo v3: NPAG = 0)
# o la cabecera clásica fija "LADO PAGINA LEN\n".  La cola vive en la región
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

# Región de trabajo (paso 2) del decodificador CCITT runtime (ccitt.py):
# direcciones lógicas libres entre las tablas de flate (~506 000) y la arena.
# preparar_layout_estandar la empaqueta como bloque de paso 2, de modo que
# los accesos dinámicos de inflate.leer_dinamico/escribir_dinamico usan el
# intrínseco O(1) de bf2c y el intérprete BF recorre los huecos impares.
CCITT_WORK_LOG = 600_000
CCITT_WORK_CELDAS = 23_040
assert CCITT_WORK_CELDAS >= ccitt.tamano_trabajo_runtime(
    cap=ccitt.CAP_RUNTIME, max_columns=ccitt.MAX_COLUMNAS_RUNTIME)
# El decodificador DCTDecode runtime (dct_runtime.py) reutiliza la misma
# región de paso 2: ambos filtros se excluyen por imagen y cada uno
# reinicializa su zona de trabajo.
DCT_WORK_LOG = CCITT_WORK_LOG
assert CCITT_WORK_CELDAS >= dct_runtime.tamano_trabajo_runtime(work=0)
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
MESH_PIX = 247  # índice lineal 4*(Y*Wpx+XCOL) para ranuras SKIND=4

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
_LAB_W_BASE = 10_100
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
# Metadatos de una imagen pintada como ranura (SKIND = 3). Se guardan en
# los offsets 22..38 de la ranura, sin compartir con las celdas de color.
SIMG_FMT, SIMG_W, SIMG_H, SIMG_OFF = 22, 23, 24, 25
SIMG_NCOMP, SIMG_ISBOX, SIMG_FLIPX, SIMG_FLIPY = 26, 27, 28, 29
SIMG_HIVAL, SIMG_PAL = 30, 31
SIMG_R, SIMG_G, SIMG_B = 32, 33, 34
SIMG_INV0, SIMG_INV1, SIMG_INV2, SIMG_INV3 = 35, 36, 37, 38
# Clip/alfa/blend/SMask de la ranura (independientes de los metadatos de
# imagen, que no usan los offsets 40..46).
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
TLMA_S, TLMA_M = TXS + 12, TXS + 13
TLMB_S, TLMB_M = TXS + 14, TXS + 15
TLMC_S, TLMC_M = TXS + 16, TXS + 17
TLMD_S, TLMD_M = TXS + 18, TXS + 19
TLME_S, TLME_M = TXS + 20, TXS + 21
TLMF_S, TLMF_M = TXS + 22, TXS + 23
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
T3_C10000 = T3CFG_BASE + 6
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
T3_FM_STRIP = [T3_STRIP_BASE + i * D_SPAN for i in range(6)]
assert T3_FM_STRIP[-1] + D_SPAN <= 5500, T3_FM_STRIP
T3_GLYPH_TM = 5458
assert T3_GLYPH_TM + 12 <= 5500, T3_GLYPH_TM
T3_C65536 = T3_GLYPH_TM + 12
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
# Registro unico de anot_widgets_bf (512 celdas de arena, paso 2) en el
# hueco libre entre TXA_* y PDF_BASE.
ANOT_REG_BASE = TXA_BASE + 32
ANOT_WORK_BASE = ANOT_REG_BASE + 512
ANOT_WORK_MAX = 340
assert ANOT_WORK_BASE + ANOT_WORK_MAX < PDF_BASE
assert (ARENA_FIS + 2 * (ANOT_WORK_BASE + ANOT_WORK_MAX - ARENA_LOG)
        < ARENA_FIS + 2 * (PDF_BASE - ARENA_LOG))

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
CAM_BASE_FIN = CAM_BASE + 32 + K + 40
assert CAM_COB_CELDAS <= CAM_STATE_CELDAS
assert CAM_BASE_FIN <= 12000
assert CAM_STATE_LOG < PDF_BASE
assert CAM_STATE_LOG + CAM_STATE_CELDAS < PDF_BASE
# Bloques logicos de arena paso 2 propios, por encima de las regiones
# compactas (<= ~31 M) para que _fis no los confunda con FUENTES_FLAT,
# patron, AUX2, TEXTO, MALLA_LINEAL ni PAT_STREAM.  Su posicion fisica se
# fija sin solapes en preparar_layout_estandar.
CAM_ACC_LOG = 40_000_000
CAM_ACC_CELDAS = 1000 * 1001
CAM_MINX_LOG = CAM_ACC_LOG + CAM_ACC_CELDAS
CAM_MAXX_LOG = CAM_MINX_LOG + 1000
CAM_ACC_FIN = CAM_MAXX_LOG + 1000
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
# Tablas de codificacion runtime (hash+Unicode, 2x256 celdas logicas) en
# region de paso 2 propia al final de la cola fisica libre.
_FU_ENC_LOG = _fuentes_rt.FR_ENC_KEY_LOG
_FU_ENC_SIZE = 512
_FU_ENC_FIS = 0  # bloque compacto colocado por el layout
assert _FU_ENC_LOG == _fuentes_rt.FR_ENC_UC_LOG - 256
assert 2 * _FU_ENC_SIZE <= (1 << 24), _FU_ENC_FIS
Lcam = _cobertura.Lienzo(
    1000, 1000, base=CAM_STATE_LOG, origen_x=0, origen_y=0,
    max_aristas=1, con_cov=False, con_fb=False,
    direcciones={'acc': CAM_ACC_LOG, 'minx': CAM_MINX_LOG,
                 'maxx': CAM_MAXX_LOG, 'aristas': CAM_STATE_LOG},
    pasillo=CAM_STATE_LOG, estado_base=CAM_STATE_LOG)
Lcam.acceso_arena = True
# Mascara general de recorte: W*H celdas de cobertura (0..16) en la arena de
# paso 2, tras el acumulador de caminos.  Lcam ya trae el estado y las
# funciones de lectura/escritura de cobertura.py; aqui se conecta el buffer.
CLIP_MASK_LOG = CAM_ACC_FIN + 16
CLIP_MASK_CELDAS = 1000 * 1000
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
              CLIP_GENCNT, CLIP_CMPA, CLIP_CMPB, CLIP_CMPF):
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
# celdas estaticas libres 8600..<9000 (antes del bloque de anot_widgets).
# ---------------------------------------------------------------------------
_RT_STATIC = 8600
CS_FILL_DESC = _RT_STATIC + 0
CS_STROKE_DESC = _RT_STATIC + 1
SMASK_VAL = _RT_STATIC + 2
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
GN_PADRE, GN_PROF, GN_ISOLADO, GN_KNOCKOUT = 0, 1, 2, 3
GN_ALFA, GN_MODO, GN_SMASK, GN_SMVAL, GN_SMASKDESC, GN_CS = 4, 5, 6, 7, 8, 9
# Celdas estaticas nuevas (hueco libre 3300..3399 para Forms y 11300..11999
# para el compositor por pixel; el layout compacto comprueba < ARENA_FIS).
F_GRP_CUR_BASE = 3300
F_GRP_PROF_BASE = 3320
GRP_CUR = 3350
GRP_PROF = 3351
GRP_NEXT = 3352
GRP_OVERFLOW = 3353
HAY_GRUPO = 3354
TGR_BASE = 9025
(TGR_CUR_R, TGR_CUR_G, TGR_CUR_B, TGR_CUR_A,
 TGR_DR, TGR_DG, TGR_DB, TGR_DA,
 TGR_RR, TGR_RG, TGR_RB, TGR_RALFA,
 TGR_RMODO, TGR_RSMF, TGR_RSMV, TGR_RGID, TGR_RPROF,
 TGR_DEPTH, TGR_TARGET, TGR_TDEPTH, TGR_ANC, TGR_PARENT,
 TGR_CHILD, TGR_STEPS, TGR_IDX, TGR_VAL, TGR_PTR, TGR_MASK,
 TGR_CNT, TGR_BIT, TGR_Q, TGR_KC, TGR_FL, TGR_LESS, TGR_GE,
 TGR_T1, TGR_T2, TGR_T3, TGR_T4, TGR_T5, TGR_T6,
 TGR_IDX_TMP, TGR_CALC_TMP, TGR_SMVAL, TGR_OPTMP) = [
    TGR_BASE + i for i in range(45)]
assert TGR_BASE + 45 < 12000
# Celdas del runtime de color/transparencia que no viven en la arena del
# parser (se inyectan en pars.c sobre el hueco estatico 8746..<9000).
_EXTRA_PARSER_BASE = 8746
_EXTRA_PARSER_CELLS = (
    ['CR_DESC', 'CR_POS', 'CR_C', 'CR_KIND', 'CR_ALT', 'CR_N', 'CR_FN',
     'CR_FTYPE', 'CR_SP', 'CR_OK', 'CR_FOUND', 'CR_CNT',
     'CR_LS', 'CR_LM', 'CR_AS', 'CR_AM', 'CR_BS', 'CR_BM']
    + ['CR_F%d' % i for i in range(1, 13)]
    + ['CR_ST%d' % i for i in range(8)]
    + ['CR_OUT%d' % i for i in range(4)]
    + ['CR_C0%d' % i for i in range(4)]
    + ['CR_C1%d' % i for i in range(4)]
    + ['CR_T%d' % i for i in range(10)]
    + ['CR_IN%d' % i for i in range(4)]
    + ['RT_CS_DESC', 'RT_F5', 'RT_F6', 'RT_F7', 'RT_F8', 'RT_T4',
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
    'RT_LW_SET', 'RT_LW_S', 'RT_LW_M',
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
    'RT_D_SET', 'RT_D_N', 'RT_D_PS', 'RT_D_PM',
    'RT_D_S0', 'RT_D_M0', 'RT_D_S1', 'RT_D_M1', 'RT_D_S2', 'RT_D_M2',
    'RT_D_S3', 'RT_D_M3', 'RT_D_S4', 'RT_D_M4',
    'RT_FONT_SET', 'RT_FONT_HASH', 'RT_FONT_LEN', 'RT_FONT_SS',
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
LCAP, DASH_ALFA, DASH_SUB = AUX2, AUX2 + 1, AUX2 + 2
DA_EN, DA_OPEN, DA_PAR, DA_FRACD = AUX2 + 3, AUX2 + 4, AUX2 + 5, AUX2 + 6
DA_TMP0, DA_TMP1, DA_TMP2, DA_TMP3 = (AUX2 + 7, AUX2 + 8, AUX2 + 9,
                                      AUX2 + 10)
PTO_VALID, PTO_IDX = AUX2 + 11, AUX2 + 12
PTO_SVR, PTO_SVG, PTO_SVB, PTO_SVTX = (AUX2 + 13, AUX2 + 14, AUX2 + 15,
                                      AUX2 + 16)
FB_OK, C1001 = AUX2 + 17, AUX2 + 18
SCWAIT = AUX2 + 19
DA_D, DA_F, DA_SPAN = 16, 12, 17
DA_RAW = AUX2 + 64
DA_ON = DA_RAW + DA_SPAN
DA_TOTAL = DA_ON + DA_SPAN
DA_T1 = DA_TOTAL + DA_SPAN
DA_T2 = DA_T1 + DA_SPAN
DA_T3 = DA_T2 + DA_SPAN
DA_T4 = DA_T3 + DA_SPAN
DA_WORK = DA_T4 + DA_SPAN       # 96 celdas (multiplicar: 48 + 2*d)
DA_F4 = DA_WORK + 96            # 5 tiras f=4,d=12 (13 celdas cada una)
DA_F4_SPAN = D_SPAN
DA_STRIPS = [DA_RAW, DA_ON, DA_TOTAL, DA_T1, DA_T2, DA_T3, DA_T4]
assert DA_F4 + 5 * DA_F4_SPAN < AUX2 + 512, 'celdas de guiones fuera de su region'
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
 GX_TK, GX_FL, GX_SA, GX_DASH_N, GX_DASH_REAL, GX_DASH_PHASE_PX,
 GX_DASH_TOTAL_PX, GX_DASH_ON_PX) = [GSX_BASE + i for i in range(16)]
GX_DASH_PXD = [GSX_BASE + 16 + i for i in range(5)]   # 10216..10220
(GX_DASH_IDX, GX_DASH_REM, GX_DASH_ONSTATE, GX_DASH_FIRST,
 GX_DASH_PHASE_REM) = [GSX_BASE + 21 + i for i in range(5)]
# Temporales escalares del emisor (no usar tmp()/ptmp() para no engordar el
# layout compacto con decenas de celdas nuevas).
GX_TMP = [GSX_BASE + 26 + i for i in range(20)]      # 10226..10245
# Tiras decimales D (d=D_D=12,f=D_F=4): patrón de guiones en usuario, fase,
# y temporales de conversión a píxeles.
GX_UP = [GSX_BASE + 60 + i * D_SPAN for i in range(5)]  # 10260..10324
GX_UPHASE = GSX_BASE + 125                           # 10325..10337
GX_SMAX = GSX_BASE + 140                             # 10340..10352
GX_T0 = GSX_BASE + 153                               # 10353..10365
GX_T1 = GSX_BASE + 166                               # 10366..10378
GX_T2 = GSX_BASE + 179                               # 10379..10391
assert GX_T2 + D_SPAN <= 10392
GX_STACK_BASE = 10392
GX_STACK_STRIDE = 19
GX_STACK_MAX = 32
GX_STACK_SRC = ([GX_LJ, GX_ML, GX_FLAT, GX_RI, GX_OP, GX_OPF, GX_OPM,
                 GX_AIS, GX_TK, GX_FL, GX_SA, GX_DASH_PHASE_PX,
                 GX_DASH_TOTAL_PX, GX_DASH_ON_PX] + GX_DASH_PXD)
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


def _emitir_filtro_ccitt_imagen(b, pars, ic, T, PLT0, PLT1, fx_lt, riszero,
                               risnonzero):
    """Emite la ruta runtime de imagen /CCITTFaxDecode en el lector.

    Usa las celdas de imagen ya validadas (I_W/I_H/I_MASK/I_TOT/
    I_OFFCUR/I_DPOS/I_LEN...) y el parser de /DecodeParms
    (`_emitir_parseo_ccitt`), decodifica con `ccitt.emitir_ccitt_runtime`
    directo de PDF_BASE a IMG_BASE+OFFCUR y solo marca I_ERR=1 (imagen
    lista para `guardar_slot_imagen`) si ERR==0 y la salida ocupa
    exactamente I_TOT.  Requiere ImageMask y Columns=Width, Rows=Height
    (o ausentes: sus valores por defecto).
    """
    # Ruta dedicada CCITTFaxDecode: decodifica directo
    # del PDF (arena PDF_BASE) a IMG_BASE+OFFCUR con un
    # decodificador BF cuyos /K /Columns /Rows /BlackIs1
    # (etc.) y banderas se leen aquí en runtime.  Solo
    # ImageMask (1 bpc empaquetado) y Columns=Width,
    # Rows=Height (o ausentes, sus valores por defecto).
    b.clear(ic('I_ERR'))
    risnonzero(ic('I_MASK'), T[20], T[17])

    def cuerpo():
        _emitir_parseo_ccitt(b, pars, ic, T, PLT0, PLT1)
        pars.igual('I_CCCOLS', 0, 'I_F1')
        pars.si('I_F1', lambda: pars.copiar(
            'I_W', 'I_CCCOLS'))
        pars.igual('I_CCROWS', 0, 'I_F1')
        pars.si('I_F1', lambda: pars.copiar(
            'I_H', 'I_CCROWS'))
        pars.igual_celdas('I_CCCOLS', 'I_W', 'I_F1')
        pars.igual_celdas('I_CCROWS', 'I_H', 'I_F2')
        b.and_(ic('I_F1'), ic('I_F2'), T[21], T[17])
        b.set(T[22], ccitt.MAX_COLUMNAS_RUNTIME)
        fx_lt(T[22], ic('I_CCCOLS'), T[23])
        riszero(T[23], T[24], T[17])
        b.and_(T[21], T[24], T[25], T[17])
        # Longitud de entrada acotada al PDF:
        # I_CCLEN = max(0, min(DPOS+LEN, LEN) - DPOS).
        pars.copiar('I_DPOS', 'I_END')
        b.copy(ic('I_LEN'), ic('I_END'), SCRATCH)
        pars.menor('LEN', 'I_END', 'LIM1')

        def clamp_end_c():
            pars.copiar('LEN', 'I_END')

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
                def demasiado():
                    b.clear(T[25])
                b.if_(ic('I_F1'), demasiado)
            def clasico():
                pars.copiar('I_DPOS', 'I_CCKVAL')
            if pars.rango is None:
                clasico()
            else:
                pars._si_addr(pars.rango, en_rango)
                pars._si_cero_addr(pars.rango, clasico)
        prepara_fuente()

        def llama():
            Ccc = ccitt.emitir_ccitt_runtime(
                b, work=CCITT_WORK_LOG,
                cap=ccitt.CAP_RUNTIME,
                max_columns=ccitt.MAX_COLUMNAS_RUNTIME,
                src_base=PDF_BASE, src_off=ic('I_CCKVAL'),
                src_len=ic('I_CCLEN'),
                dst_base=IMG_BASE,
                dst_off=ic('I_OFFCUR'),
                out_len=ic('I_OUTLEN'),
                cols=ic('I_CCCOLS'),
                rows=ic('I_CCROWS'),
                kneg=ic('I_CCKN'), kzero=ic('I_CCK0'),
                kpos=ic('I_CCKP'),
                black_is1=ic('I_CCBIS1'),
                encoded_byte_align=ic('I_CCEBA'),
                end_of_line=ic('I_CCEOL'),
                src_menos_uno=True)
            # Éxito = ERR==0 y OUTLEN==TOT (la imagen
            # completa ocupa exactamente su cupo).
            b.clear(T[26])
            b.copy(Ccc['ERR'], T[26], SCRATCH)
            riszero(T[26], T[27], T[17])
            pars.igual_celdas('I_OUTLEN', 'I_TOT',
                              'I_F3')
            b.and_(T[27], ic('I_F3'), T[28], T[17])

            def ok():
                pars.poner('I_ERR', 1)

            b.if_(T[28], ok)

        b.if_(T[25], llama)

    b.if_(T[20], cuerpo)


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
        pars.menor('LEN', 'I_END', 'LIM1')

        def clamp_end_c():
            pars.copiar('LEN', 'I_END')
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
        prepara_fuente()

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
        # desde el descriptor PDF con color_bf_runtime; los emisores fijos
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
    id_gray = reg_cs.por_hash[cp.hash_nombre('DeviceGray')]
    id_rgb = reg_cs.por_hash[cp.hash_nombre('DeviceRGB')]
    id_cmyk = reg_cs.por_hash[cp.hash_nombre('DeviceCMYK')]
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
               CMD_NL, CMD_FLAG2):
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
    # Q0=0 centinela, Q1=LADO, Q2=NPAG, Q3.. páginas (sesión en lote; si
    # NPAG=0, Q3=TAMAÑO del PDF y modo rangos interactivo).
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
    b.at(ACTIVO)
    b.emit('[')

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
    b.clear(_irts.S_USO)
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
    b.set(CRV_K96, 96)
    b.set(CRV_K384, 384)
    b.set(CRV_K1536, 1536)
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
    for c in range(_LAB_W_BASE, _LAB_W_BASE + 64):
        b.clear(c)
    # Texto v0.14: estado de texto (matrices identidad, Th=1, fuente 0) y
    # paleta inicial con el negro en la entrada 0 (CIND=1, NCOL=1).
    for c in range(TXS, TXS + 56):
        b.clear(c)
    b.set(TX_CPAL, PAL_MAX)
    b.set(TX_CBUF, SBUF_MAX)
    b.set(TMA_M, FIX)
    b.set(TMD_M, FIX)
    b.set(TLMA_M, FIX)
    b.set(TLMD_M, FIX)
    b.set(TX_TH_M, FIX)
    b.set(TX_CIND, 1)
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
    b.set(DASH_ALFA, 255)
    b.clear(DASH_SUB)
    for cc in (DA_EN, DA_OPEN, DA_PAR, DA_FRACD, DA_TMP0, DA_TMP1,
               DA_TMP2, DA_TMP3, PTO_VALID, PTO_IDX, PTO_SVR, PTO_SVG,
               PTO_SVB, PTO_SVTX, FB_OK, SCWAIT):
        b.clear(cc)
    # Estado gráfico extendido: defaults ISO 32000 8.4.
    b.set(GX_ML, 1000)          # miter limit 10.0 en centésimas
    digitos.poner(b, GX_CONST_MUL, '39.0625', d=D_D, f=D_F)
    digitos.poner(b, GX_CONST_001, '0.01', d=D_D, f=D_F)
    for cc in (GX_LJ, GX_FLAT, GX_RI, GX_OP, GX_OPF, GX_OPM, GX_AIS,
               GX_TK, GX_FL, GX_SA, GX_DASH_N, GX_DASH_REAL,
               GX_DASH_PHASE_PX, GX_DASH_TOTAL_PX, GX_DASH_ON_PX,
               GX_DASH_IDX, GX_DASH_REM, GX_DASH_ONSTATE, GX_DASH_FIRST,
               GX_DASH_PHASE_REM):
        b.clear(cc)
    for cc in GX_DASH_PXD + GX_TMP:
        b.clear(cc)
    for ss in GX_UP + [GX_UPHASE, GX_SMAX, GX_T0, GX_T1, GX_T2]:
        for _off in range(D_SPAN):
            b.clear(ss + _off)
    # Pila de estado extendido (se sobrescribe en cada q; limpiar por claridad).
    for d in range(GX_STACK_MAX):
        base = GX_STACK_BASE + d * GX_STACK_STRIDE
        for off in range(GX_STACK_STRIDE):
            b.clear(base + off)
    b.set(C1001, 1001)
    for strip in DA_STRIPS:
        for off in range(DA_SPAN):
            b.clear(strip + off)
    for off in range(96):
        b.clear(DA_WORK + off)
    for off in range(5 * DA_F4_SPAN):
        b.clear(DA_F4 + off)
    # --- inicializacion del modelo de color/transparencia/clips ---
    b.set(HC['c251'], cp.HASH_MOD)
    b.clear(CS_FILL_ID); b.add(CS_FILL_ID, id_rgb)
    b.clear(CS_STROKE_ID); b.add(CS_STROKE_ID, id_rgb)
    b.clear(CS_FILL_TIPO); b.add(CS_FILL_TIPO, 1)
    b.clear(CS_STROKE_TIPO); b.add(CS_STROKE_TIPO, 1)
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
    b.set(SMASK_VAL, 255)
    b.clear(HAY_TRANSP)
    b.clear(COV_MASK)
    b.clear(HAY_GRUPO)
    b.clear(GRP_CUR)
    b.clear(GRP_PROF)
    b.set(GRP_NEXT, 1)
    b.clear(GRP_OVERFLOW)
    for _d in range(FORM_MAX_DEPTH + 2):
        b.clear(F_GRP_CUR_BASE + _d)
        b.clear(F_GRP_PROF_BASE + _d)
    # nodo 0 = grupo raiz de pagina (padre 0, profundidad 0, aislado=1)
    for _f, _v in ((GN_PADRE, 0), (GN_PROF, 0), (GN_ISOLADO, 1),
                   (GN_KNOCKOUT, 0), (GN_ALFA, 255), (GN_MODO, 0)):
        _cell = GRP_TABLA_BASE - _f
        b.clear(_cell)
        if _v:
            b.add(_cell, _v)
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
              TX_SHOW_ACT, T3_FORM_ACTIVO, T3_C10000, T3_GEN_PEND,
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
    b.set(T3_C10000, 10000)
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
    sh_gen = _som_rt._Gen(pars)
    _patron_bf.registrar(pars)
    malla_rt = _malla_rt.MallaRuntimeBF(b)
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
        b.clear(T3_COND2); b.clear(T3_COND3); b.clear(T3_COND4)
        b.clear(T3_COND5); b.clear(T3_T0); b.clear(T3_T1)
        b.eq_char(fr.c['FR_KIND'], 2, T3_COND2, T3_T0, T3_T1)
        b.clear(T3_COND3); b.clear(T3_COND4)
        b.eq_char(fr.c['FR_KIND'], 3, T3_COND3, T3_COND4, T3_COND5)
        b.or_(T3_COND2, T3_COND3, T3_COND4, T3_COND5)
        def carga():
            _fucont.emitir_cargar(b, pars, fr, _FU_L)
        b.if_(T3_COND4, carga)

    fuentes_rt = _fuentes_rt.FuentesRuntime(pars, fr_st,
                                            base_celdas=FR_WORK_BASE,
                                            contornos_cb=_cb_flat_font)
    texto_rt = fuentes_rt.trt
    assert FR_WORK_BASE + len(_fuentes_rt._CELDAS) < ARENA_LOG
    assert (FR_WORK_BASE + len(_fuentes_rt._CELDAS)
            + len(_fuentes_rt._ST_EXTRA) <= 9000)
    assert _fuentes_rt.FR_WTAB_LOG >= ANOT_WORK_BASE + ANOT_WORK_MAX
    assert _fuentes_rt.FR_WTAB_LOG + 256 <= _fuentes_rt.FR_BUF_LOG
    assert _fuentes_rt.FR_BUF_LOG + _fuentes_rt.FR_BUF_CAP < PDF_BASE
    assert _fuentes_rt.FR_TAB_LOG >= ANOT_WORK_BASE + ANOT_WORK_MAX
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
    assert _fuentes_rt.FR_WTAB_LOG + 256 <= 20_030_000
    assert 20_030_000 + 21_744 < PDF_BASE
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
    b.clear(CONSULTA)
    b.copy(P_CONSULTA, CONSULTA, SCRATCH)
    b.clear(HF2)
    b.is_zero(CONSULTA, RENDERIZAR, HF2)
    b.clear(HVAL)
    b.copy(P_OK, HVAL, SCRATCH)
    b.copy(P_BLANCA, HVAL, SCRATCH)
    b.is_nonzero(HVAL, HF1, PLT0, PLT1)
    def aplicar_mediabox():
        for dest, src in ((MX0, 'MB0'), (MY0, 'MB1'), (MX1, 'MB2'), (MY1, 'MB3')):
            b.clear(dest)
            b.copy(pars.c[src], dest, SCRATCH)
        def _lado(hi, lo_nombre, sign_nombre, out):
            b.clear(out)
            b.copy(hi, out, SCRATCH)
            if sign_nombre not in pars.c:
                b.sub_cell(out, pars.c[lo_nombre], PLT0)
                return
            sign = pars.c[sign_nombre]
            b.clear(PLT0)
            b.copy(sign, PLT0, SCRATCH)
            b.clear(PLT1)
            b.set(PLT1, 1)
            b.clear(PLT2)
            b.sub_cell(PLT1, PLT0, PLT2)
            b.clear(PLT2)
            b.clear(PLT3)
            def con_neg():
                b.copy(pars.c[lo_nombre], out, SCRATCH)
            def con_pos():
                b.clear(PLT2)
                b.sub_cell(out, pars.c[lo_nombre], PLT2)
            b.if_(PLT0, con_neg)
            b.if_(PLT1, con_pos)
        _lado(MX1, 'MB0', 'MB_S0', PW)
        _lado(MY1, 'MB1', 'MB_S1', PH)
    b.if_(HF1, aplicar_mediabox)
    # Página de tamaño cero (MediaBox/CropBox degenerado): evita la división
    # por cero en calcular_tamano; se rasteriza como lienzo cuadrado vacío
    # (la CTM usa la caja real, así que no se pinta contenido fuera de ella).
    b.is_zero(PW, PLT0, HF2)
    b.if_(PLT0, lambda: b.set(PW, 1))
    b.is_zero(PH, PLT0, HF2)
    b.if_(PLT0, lambda: b.set(PH, 1))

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
        """Tiras decimales de Wpx, Hpx y de las escalas fijas 8.8 de pantalla."""
        t = dtmp('esc_t')
        digitos.de_entero(b, Wpx, D_WPX, D_WORK, d=D_D, f=D_F)
        digitos.de_entero(b, Hpx, D_HPX, D_WORK, d=D_D, f=D_F)
        digitos.de_entero(b, SCALEX, t, D_WORK, d=D_D, f=D_F)
        digitos.dividir_entero(b, t, 256, D_SCALEX, D_WORK, d=D_D)
        digitos.de_entero(b, SCALEY, t, D_WORK, d=D_D, f=D_F)
        digitos.dividir_entero(b, t, 256, D_SCALEY, D_WORK, d=D_D)

    def d_a_fijo(strip, out_s, out_m):
        """Tira decimal -> coma fija 8.8 clásica (solo para el texto v0.13)."""
        t = dtmp('fix_t')
        digitos.multiplicar_entero(b, strip, 256, t, D_WORK, d=D_D)
        digitos.a_entero(b, t, out_s, out_m, D_WORK, d=D_D,
                         f=D_F, modo='trunc')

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
        """out = num // den por restas; conserva num y den."""
        rem = tmp('fxd_rem')
        q = tmp('fxd_q')
        flag = tmp('fxd_flag')
        less = tmp('fxd_less')
        ge = tmp('fxd_ge')
        t0 = tmp('fxd_t0')
        b.clear(rem)
        b.copy(num, rem, SCRATCH)
        b.clear(q)
        b.set(flag, 1)

        def paso():
            b.clear(flag)
            fx_lt(rem, den, less)
            b.is_zero(less, ge, t0, SCRATCH)
            def resta():
                b.sub_cell(rem, den, t0)
                b.add(q, 1)
                b.set(flag, 1)
            b.if_(ge, resta)

        b.while_(flag, paso)
        b.clear(out)
        b.copy(q, out, SCRATCH)
        limpiar(rem, q, flag, less, ge, t0)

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
            b.add(pal, 64)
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
                                    (SK_SMASK, SMASK_ID), (SK_SMASK_VAL, SMASK_VAL),
                                     (SK_GRUPO, GRP_CUR),
                                     (SK_GRUPO_PROF, GRP_PROF)):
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

    def em_stroke_denso(w2, rcell, gcell, bcell):
        """Trazo general en el acumulador denso (v0.19).

        Emite polígonos positivos (rectángulos orientados, uniones y tapas)
        directamente al acumulador de cobertura.  Cubre segmentos en
        cualquier ángulo, curvas aplanadas, uniones miter/bevel/round y
        tapas round/square/butt.  Los guiones visibles con fase se trocean
        en segmentos horizontales o verticales; un segmento diagonal con
        guiones visibles se pinta sólido (se documenta como límite).
        """
        gx = {}
        nxt = [GXS_BASE]
        def g(nombre):
            if nombre not in gx:
                gx[nombre] = nxt[0]
                nxt[0] += 1
            return gx[nombre]
        VX = [GXS_BASE + 500 + i for i in range(8)]
        VY = [GXS_BASE + 508 + i for i in range(8)]
        zero = g('zero'); uno = g('uno')
        b.clear(zero); b.set(uno, 1)
        n_v = g('n_v')
        # --- geometría de segmento ---
        si = g('si'); cntseg = g('cntseg')
        x0, y0, x1, y1 = g('x0'), g('y0'), g('x1'), g('y1')
        dxs, dxm, dys, dym = g('dxs'), g('dxm'), g('dys'), g('dym')
        maxm, minm, ln, q, r, t = (g('maxm'), g('minm'), g('ln'), g('q'),
                                   g('r'), g('t'))
        kxm, kym, kxs, kys = g('kxm'), g('kym'), g('kxs'), g('kys')
        kxsn, kysn = g('kxsn'), g('kysn')
        r0x, r0y, r1x, r1y = g('r0x'), g('r0y'), g('r1x'), g('r1y')
        expx, expy = g('expx'), g('expy')
        # --- cursor de guiones ---
        didx, drem, don = g('didx'), g('drem'), g('don')
        phase, piece, cur, newc, left, dirs = (g('phase'), g('piece'),
                                               g('cur'), g('newc'), g('left'),
                                               g('dirs'))
        # --- banderas y temporales ---
        f = {k: g('f_' + k) for k in (
            'dxneg', 'dyneg', 'lt', 'ge', 'eq', 'act', 'zero', 'dash_ok',
            'axis_h', 'axis_v', 'dash', 'reset', 'more', 'emit', 'cont',
            'cap2', 'cap1', 'conn', 'prevv', 'jneed', 'aux', 'loop',
            'tmp', 'tmp2', 'ph', 'sign')}
        prevx, prevy = g('prevx'), g('prevy')
        # temporales para flush de polígono
        fi, fnxt, fax, fay, fbx, fby = (g('fi'), g('fnxt'), g('fax'),
                                        g('fay'), g('fbx'), g('fby'))
        # temporales para caras auxiliares (uniones/tapas redondas)
        r_half = g('r_half')
        def p_off(base, sign, mag, maxv, out):
            """out = clamp(base + (sign ? -mag : +mag), 0, maxv)."""
            fneg = g('off_neg')
            p_not(sign, fneg)
            def suma():
                p_clamp_add(base, mag, maxv, out)
            def resta():
                p_clamp_sub(base, mag, out)
            p_if(fneg, suma)
            p_if(sign, resta)

        def p_sel_idx(idx_cell, out):
            for k in range(5):
                b.eq_char(idx_cell, k, f['tmp'], PT, PT2)
                def copia(k=k):
                    b.clear(out)
                    b.copy(GX_DASH_PXD[k], out, SCRATCH)
                b.if_(f['tmp'], copia)

        def p_flip(cell):
            b.clear(f['tmp'])
            b.not_(cell, f['tmp'], PT, PT2)
            b.clear(cell)
            b.copy(f['tmp'], cell, SCRATCH)

        def p_avanza_indice():
            # didx = (didx+1) mod GX_DASH_N ; don = 1-don ; drem = PXD[didx]
            b.add(didx, 1)
            p_lt(didx, GX_DASH_N, f['lt'])
            p_not(f['lt'], f['ge'])
            def wrap():
                b.clear(didx)
            p_if(f['ge'], wrap)
            p_not(don, f['tmp'])
            b.clear(don)
            b.copy(f['tmp'], don, SCRATCH)
            p_sel_idx(didx, drem)

        def p_reset_guiones():
            b.clear(didx); b.clear(don)
            b.set(don, 1)
            p_sel_idx(didx, drem)
            p_set(phase, GX_DASH_PHASE_PX)
            b.set(f['ph'], 1)
            def paso_ph():
                b.clear(f['ph'])
                p_lt(zero, phase, f['tmp'])
                def dentro():
                    p_lt(phase, drem, f['lt'])
                    def cabe():
                        p_sub(drem, phase)
                        b.clear(phase)
                    def consume():
                        p_sub(phase, drem)
                        p_avanza_indice()
                    p_if(f['lt'], cabe)
                    p_not(f['lt'], f['ge'])
                    p_if(f['ge'], consume)
                    b.set(f['ph'], 1)
                p_if(f['tmp'], dentro)
            b.while_(f['ph'], paso_ph)

        def p_flush_poligono(ncell):
            """Vuelca un polígono de VX/VY[0..n-1] como aristas al acumulador."""
            b.clear(fi)
            b.set(f['loop'], 1)
            def una():
                b.clear(f['loop'])
                p_lt(fi, ncell, f['cont'])
                def cuerpo():
                    p_set(fnxt, fi)
                    b.add(fnxt, 1)
                    p_lt(fnxt, ncell, f['lt'])
                    p_not(f['lt'], f['ge'])
                    def fin_vuelta():
                        b.clear(fnxt)
                    p_if(f['ge'], fin_vuelta)
                    for k in range(8):
                        b.eq_char(fi, k, f['tmp'], PT, PT2)
                        def pa(k=k):
                            b.clear(fax); b.copy(VX[k], fax, SCRATCH)
                            b.clear(fay); b.copy(VY[k], fay, SCRATCH)
                        b.if_(f['tmp'], pa)
                    for k in range(8):
                        b.eq_char(fnxt, k, f['tmp'], PT, PT2)
                        def pb(k=k):
                            b.clear(fbx); b.copy(VX[k], fbx, SCRATCH)
                            b.clear(fby); b.copy(VY[k], fby, SCRATCH)
                        b.if_(f['tmp'], pb)
                    # las aristas del acumulador denso van en píxeles enteros
                    cam_agregar_arista_px(fax, fay, fbx, fby)
                    b.add(fi, 1)
                    b.set(f['loop'], 1)
                p_if(f['cont'], cuerpo)
            b.while_(f['loop'], una)

        def p_rect_desde_R():
            """Vértices del rectángulo orientado R0/R1 ± (KXM,KYM)."""
            # v0 = R0 + K ; v1 = R0 - K ; v2 = R1 - K ; v3 = R1 + K
            p_off(r0x, kxs, kxm, Wpx, VX[0])
            p_off(r0y, kys, kym, Hpx, VY[0])
            p_off(r0x, kxsn, kxm, Wpx, VX[1])
            p_off(r0y, kysn, kym, Hpx, VY[1])
            p_off(r1x, kxsn, kxm, Wpx, VX[2])
            p_off(r1y, kysn, kym, Hpx, VY[2])
            p_off(r1x, kxs, kxm, Wpx, VX[3])
            p_off(r1y, kys, kym, Hpx, VY[3])
            b.set(n_v, 4)
            p_flush_poligono(n_v)

        # ---- formas auxiliares (uniones y tapas redondas) --------------
        r_half = g('r_half')
        rtmp = g('rtmp2')
        p_divmod_pos(w2, C2, r_half, rtmp)

        def put_v(k, cx, cy, nx, mx, ny, my):
            if nx:
                p_clamp_sub(cx, mx, VX[k])
            else:
                p_clamp_add(cx, mx, Wpx, VX[k])
            if ny:
                p_clamp_sub(cy, my, VY[k])
            else:
                p_clamp_add(cy, my, Hpx, VY[k])

        def shape_square(cx, cy):
            b.set(n_v, 4)
            put_v(0, cx, cy, True, w2, True, w2)
            put_v(1, cx, cy, False, w2, True, w2)
            put_v(2, cx, cy, False, w2, False, w2)
            put_v(3, cx, cy, True, w2, False, w2)

        def shape_diamond(cx, cy):
            b.set(n_v, 4)
            put_v(0, cx, cy, False, zero, True, w2)
            put_v(1, cx, cy, False, w2, False, zero)
            put_v(2, cx, cy, False, zero, False, w2)
            put_v(3, cx, cy, True, w2, False, zero)

        def shape_octagon(cx, cy):
            b.set(n_v, 8)
            # r,0 ; h,h ; 0,r ; -h,h ; -r,0 ; -h,-h ; 0,-r ; h,-h
            put_v(0, cx, cy, False, w2, False, zero)
            put_v(1, cx, cy, False, r_half, False, r_half)
            put_v(2, cx, cy, False, zero, False, w2)
            put_v(3, cx, cy, True, r_half, False, r_half)
            put_v(4, cx, cy, True, w2, False, zero)
            put_v(5, cx, cy, True, r_half, True, r_half)
            put_v(6, cx, cy, False, zero, True, w2)
            put_v(7, cx, cy, False, r_half, True, r_half)

        c142 = g('c142')
        b.set(c142, 142)

        def fill_join(cx, cy):
            fj1 = g('fj1'); fj2 = g('fj2'); fj0 = g('fj0')
            b.eq_char(GX_LJ, 1, fj1, PT, PT2)
            b.eq_char(GX_LJ, 2, fj2, PT, PT2)
            b.eq_char(GX_LJ, 0, fj0, PT, PT2)
            def round_fn():
                shape_octagon(cx, cy)
            def bevel_fn():
                shape_diamond(cx, cy)
            def miter_fn():
                # si ML < 1.42 el inglete de 90° se recorta a bisel
                fml = g('f_ml')
                p_lt(GX_ML, c142, fml)
                def bisel():
                    shape_diamond(cx, cy)
                def cuadrado():
                    shape_square(cx, cy)
                p_if(fml, bisel)
                p_not(fml, g('f_nml'))
                p_if(g('f_nml'), cuadrado)
            b.if_(fj1, round_fn)
            b.if_(fj2, bevel_fn)
            b.if_(fj0, miter_fn)

        def p_square_cap():
            """Extiende R0/R1 sobre la dirección del segmento (tapa cuadrada)."""
            # extension = w2 * (dx,dy)/ln ; magnitud (kym,kxm) con signos
            # (dxs,dys).  Inicio resta, fin suma.
            dxn = g('sc_dxn'); dyn = g('sc_dyn')
            p_not(dxs, dxn); p_not(dys, dyn)
            p_off(x0, dxn, kym, Wpx, expx)
            p_off(y0, dyn, kxm, Hpx, expy)
            b.clear(r0x); b.copy(expx, r0x, SCRATCH)
            b.clear(r0y); b.copy(expy, r0y, SCRATCH)
            p_off(x1, dxs, kym, Wpx, expx)
            p_off(y1, dys, kxm, Hpx, expy)
            b.clear(r1x); b.copy(expx, r1x, SCRATCH)
            b.clear(r1y); b.copy(expy, r1y, SCRATCH)

        # Preparar acumulador denso y banderas generales.
        cam_preparar_para_camino()
        # cap2 = (LCAP == 2), cap1 = (LCAP == 1)
        b.clear(f['cap2']); b.eq_char(LCAP, 2, f['cap2'], PT, PT2)
        b.clear(f['cap1']); b.eq_char(LCAP, 1, f['cap1'], PT, PT2)
        b.clear(f['prevv'])
        b.clear(prevx); b.clear(prevy)

        # ================= bucle exterior de segmentos (hasta 4) =========
        b.clear(si)
        b.set(cntseg, 16)
        def segmento():
            # selecciona coordenadas de SEG_*[si]
            for k in range(16):
                b.eq_char(si, k, f['tmp'], PT, PT2)
                def sel(k=k):
                    b.clear(x0); b.copy(SEG_X0M + k, x0, SCRATCH)
                    b.clear(y0); b.copy(SEG_Y0M + k, y0, SCRATCH)
                    b.clear(x1); b.copy(SEG_X1M + k, x1, SCRATCH)
                    b.clear(y1); b.copy(SEG_Y1M + k, y1, SCRATCH)
                b.if_(f['tmp'], sel)
            # activo: si < NSEG
            p_lt(si, NSEG, f['act'])
            def activo():
                # --- signos y magnitudes dx/dy ---
                b.clear(dxs); b.clear(dxm); b.clear(dys); b.clear(dym)
                p_lt(x1, x0, f['dxneg'])
                def dxpos():
                    p_set(dxm, x1); p_sub(dxm, x0)
                def dxneg():
                    b.set(dxs, 1)
                    p_set(dxm, x0); p_sub(dxm, x1)
                p_not(f['dxneg'], f['tmp'])
                p_if(f['tmp'], dxpos)
                p_if(f['dxneg'], dxneg)
                p_lt(y1, y0, f['dyneg'])
                def dypos():
                    p_set(dym, y1); p_sub(dym, y0)
                def dyneg():
                    b.set(dys, 1)
                    p_set(dym, y0); p_sub(dym, y1)
                p_not(f['dyneg'], f['tmp'])
                p_if(f['tmp'], dypos)
                p_if(f['dyneg'], dyneg)
                # distinto de cero?
                p_lt(dxm, dym, f['lt'])
                b.clear(maxm); b.clear(minm)
                def y_mayor():
                    b.clear(maxm); b.copy(dym, maxm, SCRATCH)
                    b.clear(minm); b.copy(dxm, minm, SCRATCH)
                def x_mayor():
                    b.clear(maxm); b.copy(dxm, maxm, SCRATCH)
                    b.clear(minm); b.copy(dym, minm, SCRATCH)
                p_if(f['lt'], y_mayor)
                p_not(f['lt'], f['ge'])
                p_if(f['ge'], x_mayor)
                # si maxm==0 -> segmento nulo, nada (conserva prev? nuevo subcamino)
                p_lt(zero, maxm, f['tmp'])
                is_nulo = g('es_nulo')
                p_not(f['tmp'], is_nulo)
                def no_nulo():
                    # ln = max + min/2 (aprox. euclídea)
                    p_divmod_pos(minm, C2, q, r)
                    p_set(ln, maxm)
                    p_copy(q, ln)
                    # k = perp(u)*w2
                    p_mul_small(dym, w2, t)
                    p_divmod_pos(t, ln, kxm, r)
                    p_mul_small(dxm, w2, t)
                    p_divmod_pos(t, ln, kym, r)
                    p_not(dys, kxs)
                    p_set(kys, dxs)
                    p_not(kxs, kxsn)
                    p_not(kys, kysn)
                    # --- decidir modo guiones ---
                    p_lt(zero, dym, f['axis_h'])  # tmp=0
                    p_flip(f['axis_h'])  # dym==0
                    p_lt(zero, dxm, f['axis_v'])
                    p_flip(f['axis_v'])  # dxm==0
                    p_lt(zero, GX_DASH_REAL, f['dash'])
                    p_or(f['axis_h'], f['axis_v'], f['tmp'])
                    p_and(f['dash'], f['tmp'], f['dash_ok'])
                    # conexión con el segmento anterior
                    # conn = prevv && x0==prevx && y0==prevy
                    xlt1 = g('xlt1'); xlt2 = g('xlt2'); xeq = g('xeq')
                    ylt1 = g('ylt1'); ylt2 = g('ylt2'); yeq = g('yeq')
                    craw = g('craw'); prevnz = g('prevnz'); tmp2 = g('ctmp2')
                    p_lt(x0, prevx, xlt1); p_lt(prevx, x0, xlt2)
                    p_or(xlt1, xlt2, xeq); p_flip(xeq)
                    p_lt(y0, prevy, ylt1); p_lt(prevy, y0, ylt2)
                    p_or(ylt1, ylt2, yeq); p_flip(yeq)
                    p_and(xeq, yeq, craw)
                    p_lt(zero, f['prevv'], prevnz)
                    p_and(craw, prevnz, f['conn'])
                    # reset si dash y no conectado (nuevo subcamino)
                    p_and(f['dash'], f['conn'], tmp2)
                    p_flip(tmp2)
                    p_and(f['dash'], tmp2, f['reset'])
                    def haz_reset():
                        p_reset_guiones()
                    p_if(f['reset'], haz_reset)
                    # --- rama guiones (solo si dash_ok) ---
                    def rama_dash():
                        # axis horizontal?
                        axis_h_flag = f['axis_h']
                        # CUR = x0 o y0; LEFT = dxm o dym; DIRS = dxs o dys
                        b.clear(cur); b.clear(left); b.clear(dirs)
                        def set_h():
                            b.copy(x0, cur, SCRATCH)
                            b.copy(dxm, left, SCRATCH)
                            b.copy(dxs, dirs, SCRATCH)
                        def set_v():
                            b.copy(y0, cur, SCRATCH)
                            b.copy(dym, left, SCRATCH)
                            b.copy(dys, dirs, SCRATCH)
                        p_if(axis_h_flag, set_h)
                        p_not(axis_h_flag, f['tmp'])
                        p_if(f['tmp'], set_v)
                        # while left > 0
                        b.set(f['more'], 1)
                        def paso_dash():
                            b.clear(f['more'])
                            p_lt(zero, left, f['tmp'])
                            def dentro():
                                # piece = min(drem, left)
                                p_lt(drem, left, f['lt'])
                                def p_rem():
                                    b.clear(piece); b.copy(drem, piece, SCRATCH)
                                def p_left():
                                    b.clear(piece); b.copy(left, piece, SCRATCH)
                                p_if(f['lt'], p_rem)
                                p_not(f['lt'], f['ge'])
                                p_if(f['ge'], p_left)
                                # newc = cur +/- piece segun dirs
                                p_set(newc, cur)
                                def dirpos():
                                    p_copy(piece, newc)
                                def dirneg():
                                    p_sub(newc, piece)
                                p_not(dirs, f['tmp'])
                                p_if(f['tmp'], dirpos)
                                p_if(dirs, dirneg)
                                # emitir si don!=0
                                p_lt(zero, don, f['emit'])
                                def pinta_pieza():
                                    # R0/R1 segun eje
                                    def h_piece():
                                        b.clear(r0x); b.copy(cur, r0x, SCRATCH)
                                        b.clear(r1x); b.copy(newc, r1x, SCRATCH)
                                        b.clear(r0y); b.copy(y0, r0y, SCRATCH)
                                        b.clear(r1y); b.copy(y0, r1y, SCRATCH)
                                    def v_piece():
                                        b.clear(r0y); b.copy(cur, r0y, SCRATCH)
                                        b.clear(r1y); b.copy(newc, r1y, SCRATCH)
                                        b.clear(r0x); b.copy(x0, r0x, SCRATCH)
                                        b.clear(r1x); b.copy(x0, r1x, SCRATCH)
                                    p_if(axis_h_flag, h_piece)
                                    p_not(axis_h_flag, f['tmp'])
                                    p_if(f['tmp'], v_piece)
                                    p_rect_desde_R()
                                p_if(f['emit'], pinta_pieza)
                                # avanzar cursor
                                b.clear(cur); b.copy(newc, cur, SCRATCH)
                                p_sub(left, piece)
                                p_sub(drem, piece)
                                # si drem==0: avanzar patrón
                                p_lt(drem, uno, f['tmp'])  # drem<1 -> 0
                                def avanza():
                                    p_avanza_indice()
                                p_if(f['tmp'], avanza)
                                b.set(f['more'], 1)
                            p_if(f['tmp'], dentro)
                        b.while_(f['more'], paso_dash)

                    # --- rama sólida ---
                    def rama_solida():
                        # R0/R1 = extremos; si cap2 extender
                        b.clear(r0x); b.copy(x0, r0x, SCRATCH)
                        b.clear(r0y); b.copy(y0, r0y, SCRATCH)
                        b.clear(r1x); b.copy(x1, r1x, SCRATCH)
                        b.clear(r1y); b.copy(y1, r1y, SCRATCH)
                        def cap_cuad():
                            p_square_cap()
                        p_if(f['cap2'], cap_cuad)
                        p_rect_desde_R()
                        # tapa redonda en extremos si cap1 y es el único tramo
                        # abierto del camino pequeno (NSEG==1)
                        # (octógono auxiliar se añade en la rutina auxiliar)

                    p_if(f['dash_ok'], rama_dash)
                    p_not(f['dash_ok'], f['tmp'])
                    p_if(f['tmp'], rama_solida)
                    # --- uniones y tapas redondas (polígonos auxiliares) ---
                    aux = g('aux'); cntaux = g('cntaux')
                    b.clear(aux)
                    b.set(cntaux, 4)
                    def aux_iter():
                        b.clear(n_v)
                        fa = g('aux_fa')
                        b.eq_char(aux, 0, fa, PT, PT2)
                        def rama_join():
                            p_if(f['conn'], lambda: fill_join(x0, y0))
                        b.if_(fa, rama_join)
                        fb = g('aux_fb')
                        b.eq_char(aux, 1, fb, PT, PT2)
                        def rama_join_fin():
                            fimp = g('aux_fimp')
                            b.clear(fimp)
                            # SEG_IMP[si] marca la arista de cierre del subcamino
                            for kk in range(16):
                                b.eq_char(si, kk, f['tmp'], PT, PT2)
                                def cap_imp(kk=kk):
                                    b.clear(fimp)
                                    b.copy(SEG_IMP + kk, fimp, SCRATCH)
                                b.if_(f['tmp'], cap_imp)
                            p_if(fimp, lambda: fill_join(x1, y1))
                        b.if_(fb, rama_join_fin)
                        fc0 = g('aux_fc0')
                        b.eq_char(aux, 2, fc0, PT, PT2)
                        def rama_cap_ini():
                            fsi0 = g('aux_fsi0')
                            b.eq_char(si, 0, fsi0, PT, PT2)
                            fc = g('aux_fc'); ft = g('aux_ft')
                            b.clear(ft)
                            b.and_(f['cap1'], fsi0, fc, ft)
                            p_if(fc, lambda: shape_octagon(x0, y0))
                        b.if_(fc0, rama_cap_ini)
                        fd = g('aux_fd')
                        b.eq_char(aux, 3, fd, PT, PT2)
                        def rama_cap_fin():
                            si1 = g('aux_si1'); flt = g('aux_lt')
                            fge = g('aux_ge')
                            p_set(si1, si)
                            b.add(si1, 1)
                            p_lt(si1, NSEG, flt)
                            p_not(flt, fge)
                            fc2 = g('aux_fc2'); ft2 = g('aux_ft2')
                            b.clear(ft2)
                            b.and_(f['cap1'], fge, fc2, ft2)
                            p_if(fc2, lambda: shape_octagon(x1, y1))
                        b.if_(fd, rama_cap_fin)
                        fnz = g('aux_nz')
                        p_lt(zero, n_v, fnz)
                        p_if(fnz, lambda: p_flush_poligono(n_v))
                        b.add(aux, 1)
                        b.sub(cntaux, 1)
                    b.while_(cntaux, aux_iter)
                    # guardar extremo final como previo
                    b.clear(prevx); b.copy(x1, prevx, SCRATCH)
                    b.clear(prevy); b.copy(y1, prevy, SCRATCH)
                    b.set(f['prevv'], 1)
                p_if(f['tmp'], no_nulo)

                def si_nulo():
                    fcap1 = g('n_cap1')
                    fcap2 = g('n_cap2')
                    b.eq_char(LCAP, 1, fcap1, PT, PT2)
                    def cap_redondo():
                        shape_octagon(x0, y0)
                        p_flush_poligono(n_v)
                    p_if(fcap1, cap_redondo)
                    b.eq_char(LCAP, 2, fcap2, PT, PT2)
                    def cap_cuadrado():
                        shape_square(x0, y0)
                        p_flush_poligono(n_v)
                    p_if(fcap2, cap_cuadrado)
                p_if(is_nulo, si_nulo)
            p_if(f['act'], activo)
            b.add(si, 1)
            b.sub(cntseg, 1)
        b.while_(cntseg, segmento)
        # Pintar el acumulador denso con el color de trazo actual.
        rule0 = g('rule0')
        b.clear(rule0)
        cam_pintar_denso(rule0, rcell, gcell, bcell)
        assert nxt[0] < GX_GSF_BASE, (nxt[0], GX_GSF_BASE)

    def em_stroke_geometry(rcell, gcell, bcell):
        p_clear_stage()
        w2 = compute_halfwidth()
        # --- selector v0.19: diagonales, curvas o guiones visibles ---
        # La ruta de ranuras (alfa/blend/SMask por ranura) conserva los casos
        # axis-aligned sin guiones; el resto va al acumulador denso general.
        f_dense = GX_TMP[10]
        f_nd = GX_TMP[11]
        b.clear(f_dense)
        b.copy(GX_DASH_REAL, f_dense, SCRATCH)
        # Un único segmento nulo con remate (round/square) lo pinta la ruta
        # rápida de puntos/dodecágono de haz_ranuras; el acumulador denso
        # ignora los segmentos nulos, así que no debe forzarlo.
        f_anynz = ptmp('st_anynz')
        b.clear(f_anynz)
        _nz_in = ptmp('st_nzin'); _nz_a = ptmp('st_nza'); _nz_b = ptmp('st_nzb')
        _nz_c = ptmp('st_nzc'); _nz_d = ptmp('st_nzd'); _nz_e = ptmp('st_nze')
        _nz_f = ptmp('st_nzf')
        for _si in range(16):
            p_lt(CI[_si], NSEG, _nz_in)
            p_lt(seg_x0(_si), seg_x1(_si), _nz_a)
            p_lt(seg_x1(_si), seg_x0(_si), _nz_b)
            p_or(_nz_a, _nz_b, _nz_c)
            p_lt(seg_y0(_si), seg_y1(_si), _nz_a)
            p_lt(seg_y1(_si), seg_y0(_si), _nz_b)
            p_or(_nz_a, _nz_b, _nz_d)
            p_or(_nz_c, _nz_d, _nz_e)
            p_and(_nz_in, _nz_e, _nz_f)
            def marca_nz(nz=_nz_f):
                b.set(f_anynz, 1)
            b.if_(_nz_f, marca_nz)
        # También van al denso: varios segmentos (uniones reales), remates
        # round/square y uniones round/bevel no triviales, salvo si todos
        # los segmentos son nulos (0/1/2 segmentos; lo pinta haz_ranuras).
        _fu = GX_TMP[17]
        b.clear(GX_TMP[18])
        p_lt(GX_TMP[18], LCAP, GX_TMP[19])
        p_and(GX_TMP[19], f_anynz, f_force := GX_TMP[16])
        p_or(f_dense, f_force, _fu)
        b.clear(f_dense); b.copy(_fu, f_dense, SCRATCH)
        p_lt(GX_TMP[18], GX_LJ, GX_TMP[19])
        p_and(GX_TMP[19], f_anynz, f_force)
        p_or(f_dense, f_force, _fu)
        b.clear(f_dense); b.copy(_fu, f_dense, SCRATCH)
        p_lt(CI[1], NSEG, GX_TMP[19])
        p_and(GX_TMP[19], f_anynz, f_force)
        p_or(f_dense, f_force, _fu)
        b.clear(f_dense); b.copy(_fu, f_dense, SCRATCH)
        for _si in range(16):
            fa, fb, fc, fd, fe, fu = [GX_TMP[12 + j] for j in range(6)]
            p_lt(CI[_si], NSEG, fa)
            p_lt(seg_x0(_si), seg_x1(_si), fb)
            p_lt(seg_x1(_si), seg_x0(_si), fc)
            p_or(fb, fc, fd)
            p_lt(seg_y0(_si), seg_y1(_si), fb)
            p_lt(seg_y1(_si), seg_y0(_si), fc)
            p_or(fb, fc, fe)
            p_and(fd, fe, fb)
            p_and(fa, fb, fc)
            p_or(f_dense, fc, fu)
            b.clear(f_dense)
            b.copy(fu, f_dense, SCRATCH)
        f_npcap = ptmp('st_npcap')
        f_npnocap = ptmp('st_npnocap')
        f_ndenso = ptmp('st_ndenso')
        p_lt(NPATH, CI[MAXP], f_npcap)
        p_not(f_npcap, f_npnocap)
        p_or(f_dense, f_npnocap, f_ndenso)
        b.clear(f_dense)
        b.copy(f_ndenso, f_dense, SCRATCH)
        p_not(f_dense, f_nd)

        def haz_ranuras():
            rule0 = ptmp('st_rule0')
            b.clear(rule0)
            # --- caso especial: un unico segmento nulo con remate redondo ---
            f_s1 = ptmp('st_s1')
            f_lcap = ptmp('st_lcap')
            f_xa = ptmp('st_xa')
            f_xb = ptmp('st_xb')
            f_xn = ptmp('st_xn')
            f_ya = ptmp('st_ya')
            f_yb = ptmp('st_yb')
            f_yn = ptmp('st_yn')
            f_tot = ptmp('st_tot')
            f_cero = ptmp('st_zero')
            f_dod = ptmp('st_dod')
            f_tmp = ptmp('st_tmp')
            b.eq_char(NSEG, 1, f_s1, PT, PT2)
            b.eq_char(LCAP, 1, f_lcap, PT, PT2)
            x0c = seg_x0(0)
            y0c = seg_y0(0)
            x1c = seg_x1(0)
            y1c = seg_y1(0)
            p_lt(x0c, x1c, f_xa)
            p_lt(x1c, x0c, f_xb)
            p_or(f_xa, f_xb, f_xn)
            p_lt(y0c, y1c, f_ya)
            p_lt(y1c, y0c, f_yb)
            p_or(f_ya, f_yb, f_yn)
            p_or(f_xn, f_yn, f_tot)
            p_not(f_tot, f_cero)
            p_and(f_s1, f_cero, f_tmp)
            p_and(f_tmp, f_lcap, f_dod)
            f_nofb = ptmp('st_nofb')
            p_not(FB_OK, f_nofb)
            p_and(f_dod, f_nofb, f_tmp)
            p_set(f_dod, f_tmp)

            def haz_dodeca():
                rr = w2
                ta = ptmp('st_da')
                tb = ptmp('st_db')
                tq = ptmp('st_dq')
                tr = ptmp('st_dr')
                p_mul_small(rr, 13, ta)
                p_divmod_pos(ta, C3, tq, tr)
                p_divmod_pos(tq, C5, ta, tr)      # a = 13/15 * r
                p_divmod_pos(rr, C2, tb, tr)      # b = r/2
                cx = seg_x0(0)
                cy = seg_y0(0)
                xpr = ptmp('st_xpr'); xmr = ptmp('st_xmr')
                xpa = ptmp('st_xpa'); xma = ptmp('st_xma')
                xpb = ptmp('st_xpb'); xmb = ptmp('st_xmb')
                ypr = ptmp('st_ypr'); ymr = ptmp('st_ymr')
                ypa = ptmp('st_ypa'); yma = ptmp('st_yma')
                ypb = ptmp('st_ypb'); ymb = ptmp('st_ymb')
                p_clamp_add(cx, rr, Wpx, xpr)
                p_clamp_sub(cx, rr, xmr)
                p_clamp_add(cx, ta, Wpx, xpa)
                p_clamp_sub(cx, ta, xma)
                p_clamp_add(cx, tb, Wpx, xpb)
                p_clamp_sub(cx, tb, xmb)
                p_clamp_add(cy, rr, Hpx, ypr)
                p_clamp_sub(cy, rr, ymr)
                p_clamp_add(cy, ta, Hpx, ypa)
                p_clamp_sub(cy, ta, yma)
                p_clamp_add(cy, tb, Hpx, ypb)
                p_clamp_sub(cy, tb, ymb)
                verts = [
                    (xpr, cy), (xpa, ypb), (xpb, ypa), (cx, ypr),
                    (xmb, ypa), (xma, ypb), (xmr, cy), (xma, ymb),
                    (xmb, yma), (cx, ymr), (xpb, yma), (xpa, ymb)]
                for k in range(12):
                    ax0, ay0 = verts[k]
                    ax1, ay1 = verts[(k + 1) % 12]
                    setup_edge(k, ax0, ay0, ax1, ay1)
                commit_geometry(rule0, rcell, gcell, bcell, trazo=True)

            def haz_normal():
                lx0 = ptmp('st_lx0')
                ly0 = ptmp('st_ly0')
                lx1 = ptmp('st_lx1')
                ly1 = ptmp('st_ly1')
                ax = ptmp('st_ax')
                ay = ptmp('st_ay')
                fl = ptmp('st_fl')
                fge = ptmp('st_fge')
                fz = ptmp('st_fz')
                fnz = ptmp('st_fnz')
                px = [ptmp('st_px%d' % i) for i in range(4)]
                py = [ptmp('st_py%d' % i) for i in range(4)]
                for i in range(4):
                    fe = ptmp('st_act')
                    f1 = ptmp('st_f1')
                    f2 = ptmp('st_f2')
                    p_lt(CI[i], NSEG, f1)
                    b.eq_char(SEG_IMP + i, 0, f2, PT, PT2)
                    p_and(f1, f2, fe)

                    def quad(i=i):
                        x0c = seg_x0(i)
                        y0c = seg_y0(i)
                        x1c = seg_x1(i)
                        y1c = seg_y1(i)
                        # clasifica segmento horizontal/vertical/no nulo
                        p_lt(x1c, x0c, fl)
                        p_not(fl, fge)
                        def axneg():
                            p_set(ax, x0c)
                            p_sub(ax, x1c)
                        def axpos():
                            p_set(ax, x1c)
                            p_sub(ax, x0c)
                        b.if_(fl, axneg)
                        b.if_(fge, axpos)
                        p_lt(y1c, y0c, fl)
                        p_not(fl, fge)
                        def ayneg():
                            p_set(ay, y0c)
                            p_sub(ay, y1c)
                        def aypos():
                            p_set(ay, y1c)
                            p_sub(ay, y0c)
                        b.if_(fl, ayneg)
                        b.if_(fge, aypos)
                        of_h = ptmp('st_ofh')
                        of_v = ptmp('st_ofv')
                        p_lt(ay, ax, of_h)
                        p_not(of_h, of_v)
                        # x!= y !=
                        e_lt = ptmp('st_elt')
                        e_lt2 = ptmp('st_elt2')
                        p_lt(x0c, x1c, e_lt)
                        p_lt(x1c, x0c, e_lt2)
                        xneq = ptmp('st_xneq')
                        p_or(e_lt, e_lt2, xneq)
                        fanyy1 = ptmp('st_anyy1')
                        fanyy2 = ptmp('st_anyy2')
                        p_lt(y0c, y1c, fanyy1)
                        p_lt(y1c, y0c, fanyy2)
                        yneq = ptmp('st_yneq')
                        p_or(fanyy1, fanyy2, yneq)
                        ftot = ptmp('st_tot')
                        p_or(xneq, yneq, ftot)
                        fcero = ptmp('st_zero')
                        p_not(ftot, fcero)

                        def horiz():
                            p_lt(x1c, x0c, fl)
                            def invierte():
                                p_set(lx0, x1c); p_set(ly0, y1c)
                                p_set(lx1, x0c); p_set(ly1, y0c)
                            def normal():
                                p_set(lx0, x0c); p_set(ly0, y0c)
                                p_set(lx1, x1c); p_set(ly1, y1c)
                            p_not(fl, fge)
                            b.if_(fl, invierte)
                            b.if_(fge, normal)
                            p_clamp_sub(ly0, w2, py[0])
                            p_clamp_sub(ly1, w2, py[1])
                            p_clamp_add(ly1, w2, Hpx, py[2])
                            p_clamp_add(ly0, w2, Hpx, py[3])
                            p_set(px[0], lx0); p_set(px[1], lx1)
                            p_set(px[2], lx1); p_set(px[3], lx0)

                        def vert():
                            p_lt(y1c, y0c, fl)
                            def invierte():
                                p_set(lx0, x1c); p_set(ly0, y1c)
                                p_set(lx1, x0c); p_set(ly1, y0c)
                            def normal():
                                p_set(lx0, x0c); p_set(ly0, y0c)
                                p_set(lx1, x1c); p_set(ly1, y1c)
                            p_not(fl, fge)
                            b.if_(fl, invierte)
                            b.if_(fge, normal)
                            p_clamp_sub(lx0, w2, px[0])
                            p_clamp_add(lx0, w2, Wpx, px[1])
                            p_clamp_add(lx1, w2, Wpx, px[2])
                            p_clamp_sub(lx1, w2, px[3])
                            p_set(py[0], ly0); p_set(py[1], ly0)
                            p_set(py[2], ly1); p_set(py[3], ly1)

                        b.if_(of_h, horiz)
                        b.if_(of_v, vert)

                        def hacer_aristas():
                            for k in range(4):
                                j = (k + 1) % 4
                                setup_edge(4 * i + k, px[k], py[k],
                                           px[j], py[j])

                        def no_cero():
                            b.if_(ftot, hacer_aristas)

                        def cero_cap():
                            fcap = ptmp('st_cap')
                            p_lt(CI[0], LCAP, fcap)  # 0 < LCAP
                            def square():
                                sx0 = ptmp('st_sx0'); sx1 = ptmp('st_sx1')
                                sy0 = ptmp('st_sy0'); sy1 = ptmp('st_sy1')
                                p_clamp_sub(x0c, w2, sx0)
                                p_clamp_add(x0c, w2, Wpx, sx1)
                                p_clamp_sub(y0c, w2, sy0)
                                p_clamp_add(y0c, w2, Hpx, sy1)
                                setup_edge(4 * i + 0, sx0, sy0, sx1, sy0)
                                setup_edge(4 * i + 1, sx1, sy0, sx1, sy1)
                                setup_edge(4 * i + 2, sx1, sy1, sx0, sy1)
                                setup_edge(4 * i + 3, sx0, sy1, sx0, sy0)
                            def con_cap():
                                if i == 0:
                                    # Ruta rapida de puntos solo una vez (la
                                    # mayoria de trazos nulos son un unico m..l S).
                                    ffb = ptmp('st_ffb')
                                    p_lt(CI[0], FB_OK, ffb)
                                    def pto():
                                        punto_pinta(0, w2)
                                    b.if_(ffb, pto)
                                    fnofb2 = ptmp('st_nofb2')
                                    p_not(FB_OK, fnofb2)
                                    b.if_(fnofb2, square)
                                else:
                                    square()
                            b.if_(fcap, con_cap)

                        b.if_(ftot, no_cero)
                        b.if_(fcero, cero_cap)

                    b.if_(fe, quad)
                commit_geometry(rule0, rcell, gcell, bcell, trazo=True)

            f_norm = ptmp('st_norm')
            p_not(f_dod, f_norm)
            b.if_(f_dod, haz_dodeca)
            b.if_(f_norm, haz_normal)

        def usar_denso():
            em_stroke_denso(w2, rcell, gcell, bcell)
        b.if_(f_dense, usar_denso)
        b.if_(f_nd, haz_ranuras)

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
        fbig = CAM_T0
        b.clear(fbig); b.copy(CAM_BIG, fbig, SCRATCH)
        fnog = CAM_T1
        p_not(fbig, fnog)

        def en_grande():
            cam_agregar_arista_px(PEND_X0, PEND_Y0, PEND_X1, PEND_Y1)
            b.set(PATH_HAS, 1)

        def no_grande():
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
                b.set(PATH_HAS, 1)

            def desborda():
                b.set(CAM_BIG, 1)
                cam_preparar_para_camino()
                cam_reproducir_segs(todas=True)
                cam_agregar_arista_px(PEND_X0, PEND_Y0, PEND_X1, PEND_Y1)
                b.set(PATH_HAS, 1)

            b.if_(fcap, cabe)
            b.if_(fdes, desborda)

        b.if_(fbig, en_grande)
        b.if_(fnog, no_grande)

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
        b.add(CAM_VEC_VAL, 64)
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

    def calcular_tamano():
        b.lt(PW, PH, LESS, MT0, MT1, MT2, scratch=MT3)
        b.not_(LESS, GE, MT0)

        def horizontal():
            b.clear(Wpx)
            b.copy(LADO, Wpx, SCRATCH)
            mul_loop(PH, LADO, PROD)
            div_round(PROD, PW, QUO)
            b.clear(Hpx)
            b.copy(QUO, Hpx, SCRATCH)

        def vertical():
            b.clear(Hpx)
            b.copy(LADO, Hpx, SCRATCH)
            mul_loop(PW, LADO, PROD)
            div_round(PROD, PH, QUO)
            b.clear(Wpx)
            b.copy(QUO, Wpx, SCRATCH)

        b.if_(GE, horizontal)
        b.if_(LESS, vertical)
        prod = tmp('ct_prod')
        limpiar(prod)
        mul_loop(Wpx, C256, prod)
        b.clear(XMAXF)
        b.copy(prod, XMAXF, SCRATCH)
        fx_div_floor(prod, PW, SCALEX)
        limpiar(prod)
        mul_loop(Hpx, C256, prod)
        b.clear(YMAXF)
        b.copy(prod, YMAXF, SCRATCH)
        fx_div_floor(prod, PH, SCALEY)
        limpiar(prod)
        limpiar(YFLIP_M)
        mul_loop(Hpx, C256, YFLIP_M)
        b.clear(MAXT)
        b.copy(C_QBIAS, MAXT, SCRATCH)
        b.copy(Wpx, MAXT, SCRATCH)
        dpreparar_escalas()
        # Ruta rapida de puntos solo cabe en el framebuffer de 1000x1000.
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
        digitos.de_entero(b, pars.c[mb_nombre], D_CTM[idx_ctm], D_WORK,
                           d=D_D, f=D_F)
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
                    b.clear(MT0)
                    b.copy(PW, MT0, SCRATCH)
                    b.clear(PW)
                    b.copy(PH, PW, SCRATCH)
                    b.clear(PH)
                    b.copy(MT0, PH, SCRATCH)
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

    preparar_ctm_pagina()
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

    def emitir_cabeceras():
        b.out_str('BFPTS ')
        print_uint(PW)
        b.out_const(32)
        print_uint(PH)
        b.out_const(32)
        print_uint(Wpx)
        b.out_const(32)
        print_uint(Hpx)
        b.out_const(10)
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
        b.set(IN_NUM, 1)
        dash_captura_digito()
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

    def escalar_color(cell, fcell, scell):
        b.clear(CV_IT)
        b.copy(cell, CV_IT, SCRATCH)
        b.clear(cell)
        b.is_zero(scell, CV_F1, DIV_T0, SCRATCH)

        def no_negativo():
            def entero_positivo():
                b.set(cell, 255)

            def solo_fraccion():
                div_small(fcell, 2, C2, CV_Q2)
                div_small(fcell, 20, C20, CV_Q20)
                b.copy(fcell, cell, SCRATCH)
                b.copy(fcell, cell, SCRATCH)
                b.copy(CV_Q2, cell, SCRATCH)
                b.copy(CV_Q20, cell, SCRATCH)
                b.is_nonzero(fcell, CV_F4, DIV_T0, SCRATCH)
                def suma_uno():
                    b.add(cell, 1)
                b.if_(CV_F4, suma_uno)

            b.is_nonzero(CV_IT, CV_F2, DIV_T0, SCRATCH)
            b.is_zero(CV_IT, CV_F3, DIV_T0, SCRATCH)
            b.if_(CV_F2, entero_positivo)
            b.if_(CV_F3, solo_fraccion)

        b.if_(CV_F1, no_negativo)
        b.clear(CV_IT)
        b.clear(CV_Q2)
        b.clear(CV_Q20)
        b.clear(CV_F1)
        b.clear(CV_F2)
        b.clear(CV_F3)
        b.clear(CV_F4)
        b.clear(CV_SIGN)

    def apply_color():
        b.clear(CR)
        b.copy(N2, CR, SCRATCH)
        b.clear(CG)
        b.copy(N1, CG, SCRATCH)
        b.clear(CB)
        b.copy(N0, CB, SCRATCH)
        escalar_color(CR, FN2, SN2)
        escalar_color(CG, FN1, SN1)
        escalar_color(CB, FN0, SN0)
        b.clear(CS_FILL_ID); b.add(CS_FILL_ID, id_rgb)
        b.clear(CS_FILL_TIPO); b.add(CS_FILL_TIPO, 1)
        b.clear(PATRON_ID)
        b.clear(pars.c['SH_PATRON'])
        txn_paleta()
        b.clear(HADNUM)

    def apply_stroke_color():
        b.clear(TR)
        b.copy(N2, TR, SCRATCH)
        b.clear(TG)
        b.copy(N1, TG, SCRATCH)
        b.clear(TB)
        b.copy(N0, TB, SCRATCH)
        escalar_color(TR, FN2, SN2)
        escalar_color(TG, FN1, SN1)
        escalar_color(TB, FN0, SN0)
        b.clear(CS_STROKE_ID); b.add(CS_STROKE_ID, id_rgb)
        b.clear(CS_STROKE_TIPO); b.add(CS_STROKE_TIPO, 1)
        b.clear(PATRON_ID)
        b.clear(pars.c['SH_PATRON'])
        b.clear(PTO_VALID)
        b.clear(HADNUM)

    def apply_gray(trazo=False):
        dest = TR if trazo else CR
        b.clear(dest)
        b.copy(N0, dest, SCRATCH)
        escalar_color(dest, FN0, SN0)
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
            b.clear(CS_STROKE_ID); b.add(CS_STROKE_ID, id_gray)
            b.clear(CS_STROKE_TIPO)
            b.clear(PATRON_ID)
            b.clear(pars.c['SH_PATRON'])
            b.clear(PTO_VALID)
        else:
            b.clear(CS_FILL_ID); b.add(CS_FILL_ID, id_gray)
            b.clear(CS_FILL_TIPO)
            b.clear(PATRON_ID)
            b.clear(pars.c['SH_PATRON'])
            txn_paleta()
        b.clear(HADNUM)

    def aplicar_canal(canal, kcomp, dest):
        """DeviceCMYK -> RGB de la especificacion: dest = 255 - min(255, c+k)."""
        b.clear(HC['aux0'])
        b.copy(canal, HC['aux0'], HC['sc'])
        b.copy(kcomp, HC['aux0'], HC['sc'])
        hlt(HC['aux0'], C255, HC['f0'])
        b.is_zero(HC['f0'], HC['f1'], HC['aux1'], HC['sc'])
        b.set(dest, 255)
        def resta():
            hsub(dest, HC['aux0'])
        b.if_(HC['f0'], resta)
        def cero():
            b.clear(dest)
        b.if_(HC['f1'], cero)
        hclear('aux0', 'aux1', 'f0', 'f1')

    def apply_cmyk(trazo=False):
        b.clear(CC)
        b.copy(N3, CC, SCRATCH)
        escalar_color(CC, FN3, SN3)
        b.clear(MM)
        b.copy(N2, MM, SCRATCH)
        escalar_color(MM, FN2, SN2)
        b.clear(YY)
        b.copy(N1, YY, SCRATCH)
        escalar_color(YY, FN1, SN1)
        b.clear(KK)
        b.copy(N0, KK, SCRATCH)
        escalar_color(KK, FN0, SN0)
        if trazo:
            aplicar_canal(CC, KK, TR)
            aplicar_canal(MM, KK, TG)
            aplicar_canal(YY, KK, TB)
            b.clear(CS_STROKE_ID); b.add(CS_STROKE_ID, id_cmyk)
            b.clear(CS_STROKE_TIPO); b.add(CS_STROKE_TIPO, 2)
            b.clear(PATRON_ID)
            b.clear(pars.c['SH_PATRON'])
            b.clear(PTO_VALID)
        else:
            aplicar_canal(CC, KK, CR)
            aplicar_canal(MM, KK, CG)
            aplicar_canal(YY, KK, CB)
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
        dcopia(D_WIDTH, D_OP[0])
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
                b.add(pal, 64)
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
                                (SK_BLEND, BLEND_ID), (SK_SMASK, SMASK_ID), (SK_SMASK_VAL, SMASK_VAL),
                                     (SK_GRUPO, GRP_CUR),
                                     (SK_GRUPO_PROF, GRP_PROF)):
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
        """Concatena la matriz a b c d e f por la izquierda a la CTM decimal.

        Los operandos están en las tiras D_OP[5..0] (a..f) y la CTM en
        D_CTM[0..5] (A..F). Cada producto y suma es aritmética decimal por
        dígitos; las seis entradas nuevas se acumulan en tiras temporales y
        se copian a D_CTM al final.
        """
        op = [D_OP[5], D_OP[4], D_OP[3], D_OP[2], D_OP[1], D_OP[0]]
        old = D_CTM
        new = [dtmp('cm_%d' % i) for i in range(6)]
        s0 = dtmp('scr_0')
        s1 = dtmp('scr_1')
        s2 = dtmp('scr_2')

        def calcula(i, m1, c1, m2, c2, extra):
            dmul(s0, op[m1], old[c1])
            dmul(s1, op[m2], old[c2])
            dsuma(s2, s0, s1)
            if extra is None:
                dcopia(new[i], s2)
            else:
                dsuma(new[i], s2, old[extra])

        calcula(0, 0, 0, 1, 2, None)
        calcula(1, 0, 1, 1, 3, None)
        calcula(2, 2, 0, 3, 2, None)
        calcula(3, 2, 1, 3, 3, None)
        calcula(4, 4, 0, 5, 2, 4)
        calcula(5, 4, 1, 5, 3, 5)
        for i in range(6):
            dcopia(old[i], new[i])
        # El texto v0.14 (y las matrices de Forms/imagen) usan la CTM clásica
        # 8.8: mantenerla sincronizada con la CTM decimal tras cada cm.
        d_sincronizar_ctm_legado()
        b.clear(HADNUM)

    D_SAVE = [D_SAVE_BASE + i for i in range(14)]

    def d_serializar_estado():
        """CTM decimal (6 tiras) y grosor -> 14 celdas signo/magnitud (q)."""
        for i in range(6):
            digitos.a_entero(b, D_CTM[i], D_SAVE[2 * i], D_SAVE[2 * i + 1],
                             D_WORK, d=D_D, f=0, modo='trunc')
        digitos.a_entero(b, D_WIDTH, D_SAVE[12], D_SAVE[13],
                         D_WORK, d=D_D, f=0, modo='trunc')

    def d_restaurar_estado():
        """Las 14 celdas signo/magnitud de la pila -> tiras decimales (Q)."""
        for i in range(6):
            digitos.de_magnitud(b, D_SAVE[2 * i + 1], D_CTM[i],
                                D_WORK, d=D_D)
            b.copy(D_SAVE[2 * i], D_CTM[i], SCRATCH)
        digitos.de_magnitud(b, D_SAVE[13], D_WIDTH, D_WORK, d=D_D)
        b.copy(D_SAVE[12], D_WIDTH, SCRATCH)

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
        b.clear(base + 22)
        b.copy(DASH_ALFA, base + 22, SCRATCH)
        b.clear(base + 23)
        b.copy(DASH_SUB, base + 23, SCRATCH)
        guardar_gs2_en(d)
        # Pila propia del modelo gráfico extendido (19 escalares/nivel).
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
        b.clear(DASH_ALFA)
        b.copy(base + 22, DASH_ALFA, SCRATCH)
        b.clear(DASH_SUB)
        b.copy(base + 23, DASH_SUB, SCRATCH)
        cargar_gs2_de(d)
        gbase = GX_STACK_BASE + d * GX_STACK_STRIDE
        for off, dst in enumerate(GX_STACK_SRC):
            b.clear(dst)
            b.copy(gbase + off, dst, SCRATCH)
        tbase = TQG_BASE + d * TQG_STRIDE
        for off, dst in enumerate(TQG_CELDAS):
            b.clear(dst)
            b.copy(tbase + off, dst, SCRATCH)

    def push_state():
        f = tmp('gs_pf')
        t0, t1 = tmp('gs_pt0'), tmp('gs_pt1')
        fx_lt(GSDEPTH, C32, f)

        def cuerpo():
            d_serializar_estado()
            for d in range(GSTATE_MAX):
                fd = tmp('gs_pd%d' % d)
                b.eq_char(GSDEPTH, d, fd, t0, t1)
                b.if_(fd, lambda d=d: guardar_estado_en(d))
            b.add(GSDEPTH, 1)

        b.if_(f, cuerpo)
        b.clear(HADNUM)

    def pop_state():
        f = tmp('gs_qf')
        t0, t1 = tmp('gs_qt0'), tmp('gs_qt1')
        b.is_nonzero(GSDEPTH, f, t0, SCRATCH)

        def cuerpo():
            if lienzo is not None and hasattr(lienzo, 'volcar_diferido'):
                lienzo.volcar_diferido(b)
            b.sub(GSDEPTH, 1)
            # Leer la generacion de clip guardada en el nivel actual.
            b.clear(CLIP_CMPA)
            fd = tmp('gs_qd0')
            for d in range(GSTATE_MAX):
                b.eq_char(GSDEPTH, d, fd, t0, t1)

                def lee_gen(d=d):
                    b.clear(CLIP_CMPA)
                    b.copy(GS2_BASE + d * GS2_STRIDE + 22, CLIP_CMPA,
                           SCRATCH)

                b.if_(fd, lee_gen)
            h_eq(CLIP_CMPA, CLIP_GENCNT, CLIP_CMPF)
            h_not(CLIP_CMPF, CLIP_CMPB)

            def vuelca_si_cambio():
                fN = tmp('gs_qfn')
                b.clear(fN)
                b.clear(t0)
                b.is_nonzero(NFORMAS, fN, t0, SCRATCH)
                b.if_(fN, volcar_slots_canvas)

            b.if_(CLIP_CMPB, vuelca_si_cambio)
            for d in range(GSTATE_MAX):
                b.eq_char(GSDEPTH, d, fd, t0, t1)
                b.if_(fd, lambda d=d: cargar_estado_de(d))
            # Si el estado guardado no tenia clip de camino activo, Q lo
            # desactiva (el patron habitual q W n ... Q restaura el clip).
            b.is_zero(CLIP_GS2F, CLIP_TMP1, CLIP_TMP2, SCRATCH)

            def sin_clip_guardado():
                f_clip = tmp('gs_qclip')
                f_any = tmp('gs_qany')
                b.clear(f_clip)
                b.is_nonzero(Lcam.c('CLIP_HAY'), f_clip, t0, SCRATCH)
                b.clear(t0)
                b.is_nonzero(CLIP_CMPB, t0, t1, SCRATCH)
                h_or(f_clip, t0, f_any)
                def limpia():
                    for nombre in CLIP_ESTADO_NOMBRES:
                        b.clear(Lcam.c(nombre))
                    b.clear(CLIP_PIX_OK)
                    b.add(CLIP_GENCNT, 1)
                b.if_(f_any, limpia)

            b.if_(CLIP_TMP1, sin_clip_guardado)
            d_restaurar_estado()
            d_sincronizar_ctm_legado()
            b.clear(PTO_VALID)

        b.if_(f, cuerpo)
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
        hclear('aux0')
        h_and(out, CLIP_PIX_OK, HC['aux0'])
        hcopy(out, HC['aux0'])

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
        b.clear(dest)
        b.copy(NOP[idx], dest, SCRATCH)
        escalar_color(dest, FNOP[idx], SNOP[idx])

    def emitir_cmyk_celdas(c, mcell, ycell, kcell, r, g, bl):
        for inc, out in ((c, r), (mcell, g), (ycell, bl)):
            hclear('orig_g', 'f0', 'f1', 'orig_b', 'sc')
            b.copy(inc, HC['orig_g'], HC['sc'])
            b.copy(kcell, HC['orig_g'], HC['sc'])
            hlt(HC['orig_g'], C255, HC['f0'])
            b.is_zero(HC['f0'], HC['f1'], HC['orig_b'], HC['sc'])
            b.set(out, 255)
            def resta():
                hsub(out, HC['orig_g'])
            b.if_(HC['f0'], resta)
            def a_cero():
                b.clear(out)
            b.if_(HC['f1'], a_cero)
        hclear('orig_g', 'orig_b', 'f0', 'f1')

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
        """Copia nombre actual (hash mod 251) y recursos activos a las celdas
        RT_* del parser para la extraccion runtime de /Resources."""
        c = pars.c
        b.clear(c['RT_RES'])
        b.copy(F_CUR_RES, c['RT_RES'], SCRATCH)
        b.clear(c['RT_NHASH'])
        b.copy(NAME_HASH, c['RT_NHASH'], SCRATCH)
        b.clear(c['RT_NLEN'])
        b.copy(NAME_LEN, c['RT_NLEN'], SCRATCH)

    def fijar_cs(trazo):
        cs_id = CS_STROKE_ID if trazo else CS_FILL_ID
        cs_tipo = CS_STROKE_TIPO if trazo else CS_FILL_TIPO
        b.clear(PATRON_ID)
        b.clear(pars.c['SH_PATRON'])
        for ident, h, esp in entradas_cs:
            fl = HC['orig_r']
            b.clear(fl)
            b.eq_char(NAME_HASH, h, fl, HC['t0'], HC['t1'])
            def elige(ident=ident, esp=esp):
                if trazo:
                    b.clear(PTO_VALID)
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
        # Extraccion runtime de /Resources /ColorSpace (pagina/herencia/Form)
        if recursos_runtime:
            def cs_runtime():
                preparar_runtime_busqueda()
                c = pars.c
                pars.emitir_extraer_colorspace_runtime(
                    'RT_CS_T', 'RT_CS_N', 'RT_VALIDO')
                def valido():
                    if trazo:
                        b.clear(PTO_VALID)
                    b.clear(cs_id)
                    b.add(cs_id, RUNTIME_CS_ID)
                    b.clear(cs_tipo)
                    b.copy(c['RT_CS_T'], cs_tipo, SCRATCH)
                    desc_cell = CS_STROKE_DESC if trazo else CS_FILL_DESC
                    b.clear(desc_cell)
                    b.copy(c['RT_CS_DESC'], desc_cell, SCRATCH)
                    dest = (TR, TG, TB) if trazo else (CR, CG, CB)
                    for d in dest:
                        b.clear(d)
                    b.clear(PATRON_ID)
                    b.clear(NAME_VALID)
                    b.clear(HADNUM)
                b.if_(c['RT_VALIDO'], valido)
            b.if_(NAME_VALID, cs_runtime)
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

    def _aplicar_tipo_runtime(tipo_cell, dst, trazo):
        """Resuelve sc/scn para CS_*_ID == RUNTIME_CS_ID con el descriptor."""
        desc = CS_STROKE_DESC if trazo else CS_FILL_DESC
        for i in range(4):
            comp_escala(i, CMPB[i])
        raw_ops = [(SNOP[i], NOP[i], FNOP[i]) for i in range(4)]
        color_bf_runtime.aplicar_colorspace_runtime(
            pars, desc, CMPB, raw_ops, dst)
        b.clear(HADNUM)

    def aplicar_sc(trazo):
        cs_id = CS_STROKE_ID if trazo else CS_FILL_ID
        cs_tipo = CS_STROKE_TIPO if trazo else CS_FILL_TIPO
        dst = (TR, TG, TB) if trazo else (CR, CG, CB)
        if trazo:
            b.clear(PTO_VALID)
        # Un scn con operandos numericos no es patron: limpia PATRON_ID.
        fnz = HC['orig_r']
        b.clear(fnz)
        b.is_nonzero(HADNUM, fnz, HC['t0'], SCRATCH)
        def limpia_patron_num():
            b.clear(PATRON_ID)
            b.clear(pars.c['SH_PATRON'])
        b.if_(fnz, limpia_patron_num)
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
                preparar_runtime_busqueda()
                c = pars.c
                # 1) PatternType 2: sombreado por pixel con el motor general.
                sh_gen.preparar_sh_patron_runtime(D_CTM, Wpx, Hpx, PW, PH)
                f_sh = HC['f6']
                b.clear(f_sh)
                b.copy(c['SH_ACT'], f_sh, SCRATCH)
                f_nosh = HC['f7']
                b.clear(f_nosh)
                _not_r(f_sh, f_nosh)

                def es_sombra():
                    b.clear(PATRON_ID)
                    b.set(c['SH_PATRON'], 1)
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
                        def ok_nuevo():
                            for dst_c in dst:
                                b.clear(dst_c)
                                b.set(dst_c, 255)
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
                        emitir_cmyk_celdas(HC['aux0'], HC['aux1'], HC['aux2'],
                                           HC['aux3'], dst[0], dst[1], dst[2])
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
                _aplicar_tipo_runtime(cs_tipo, dst, trazo)
            b.if_(fl_rt, rt)

        f_sin_patron = HC['f0']
        b.clear(f_sin_patron)
        b.is_zero(PATRON_ID, f_sin_patron, HC['t0'], SCRATCH)
        b.if_(f_sin_patron, colores)
        if not trazo:
            txn_paleta()

    def aplicar_gs():
        b.clear(PTO_VALID)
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
                pars.emitir_extraer_extgstate_runtime(
                    'RT_CA', 'RT_CA2', 'RT_BM', 'RT_SM')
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
                    f_sm = tmp('ags_f_sm')
                    b.clear(f_sm)
                    b.copy(c['RT_SM_SET'], f_sm, SCRATCH)
                    def aplica_sm():
                        f_none = tmp('ags_f_none')
                        f_none2 = tmp('ags_f_none2')
                        f_not = tmp('ags_f_not')
                        b.clear(f_none)
                        b.clear(f_none2)
                        b.copy(c['RT_SM_NONE'], f_none, SCRATCH)
                        b.copy(c['RT_SM_NONE'], f_none2, SCRATCH)
                        def retira():
                            b.clear(SMASK_ID)
                            b.set(SMASK_VAL, 255)
                        b.if_(f_none, retira)
                        def pone():
                            b.set(SMASK_ID, 1)
                            b.clear(SMASK_VAL)
                            b.copy(c['RT_SMVAL'], SMASK_VAL, SCRATCH)
                        b.not_(f_none2, f_not, SCRATCH)
                        b.if_(f_not, pone)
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
                        b.clear(GX_DASH_N)
                        b.copy(c['RT_D_N'], GX_DASH_N, SCRATCH)
                        for k in range(5):
                            fs = GX_TMP[2]
                            fp = GX_TMP[3]
                            b.clear(fs)
                            b.copy(c['RT_D_S%d' % k], fs, SCRATCH)
                            b.clear(fp)
                            b.clear(GX_TMP[4])
                            b.not_(fs, fp, GX_TMP[4])
                            def cero_k(k=k):
                                dcero(GX_UP[k])
                            def pos_k(k=k):
                                gx_q88_a_strip(c['RT_D_M%d' % k], GX_UP[k])
                            b.if_(fs, cero_k)
                            b.if_(fp, pos_k)
                        fs = GX_TMP[2]
                        fp = GX_TMP[3]
                        b.clear(fs)
                        b.copy(c['RT_D_PS'], fs, SCRATCH)
                        b.clear(fp)
                        b.clear(GX_TMP[4])
                        b.not_(fs, fp, GX_TMP[4])
                        def cero_ph():
                            dcero(GX_UPHASE)
                        def pos_ph():
                            gx_q88_a_strip(c['RT_D_PM'], GX_UPHASE)
                        b.if_(fs, cero_ph)
                        b.if_(fp, pos_ph)
                        gx_dash_px()
                        b.clear(DASH_SUB)
                        b.clear(DASH_ALFA)
                        b.set(DASH_ALFA, 255)

                    def aplica_font_gs():
                        b.clear(TX_FS_S)
                        b.copy(c['RT_FONT_SS'], TX_FS_S, SCRATCH)
                        b.clear(TX_FS_M)
                        b.copy(c['RT_FONT_SM'], TX_FS_M, SCRATCH)
                        b.clear(NAME_HASH)
                        b.copy(c['RT_FONT_HASH'], NAME_HASH, SCRATCH)
                        b.clear(NAME_LEN)
                        b.copy(c['RT_FONT_LEN'], NAME_LEN, SCRATCH)
                        b.set(NAME_VALID, 1)
                        fuentes_rt.seleccionar()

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
                        b.clear(GX_TK)
                        b.copy(c['RT_TK_V'], GX_TK, SCRATCH)
                    si_flag('RT_TK_SET', tk_copia)
                    si_flag('RT_FL_SET', aplica_flat_rt)
                    def sa_copia():
                        b.clear(GX_SA)
                        b.copy(c['RT_SA_V'], GX_SA, SCRATCH)
                    si_flag('RT_SA_SET', sa_copia)
                    si_flag('RT_D_SET', aplica_dash_rt)
                    si_flag('RT_FONT_SET', aplica_font_gs)
                    # SMask con degradado: descriptor 1-based en RT_SM_DESC
                    # -> SMASK_ID = desc+1 (>=2) y transformacion a dispositivo.
                    f_desc = ntmp('ags_f_desc')
                    b.is_nonzero(c['RT_SM_DESC'], f_desc,
                                 ntmp('ags_f_desct'), SCRATCH)
                    def con_desc():
                        b.clear(SMASK_ID)
                        b.copy(c['RT_SM_DESC'], SMASK_ID, SCRATCH)
                        b.add(SMASK_ID, 1)
                        b.set(SMASK_VAL, 255)
                        _sm_rt.emitir_transformar_descriptor_gs(
                            b, c['RT_SM_DESC'], D_CTM)
                    b.if_(f_desc, con_desc)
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
                                     (EXT_BM, BLEND_ID),
                                     (EXT_SMASK, SMASK_ID)):
                        hcopy(dst, base + off)
                    b.clear(SMASK_VAL)
                    b.set(SMASK_VAL, 255)
                    b.clear(NAME_VALID)
                    b.clear(HADNUM)
                b.if_(fl, aplica)
        b.if_(f_sin_rt, estatico)
        b.clear(NAME_VALID)
        b.clear(HADNUM)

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

    def malla_cargar_pg(mr):
        """Calcula CTM*S (Q8.8 signo/magnitud) y la vuelca en mr.PG Q16.16."""
        W = mr.WC
        z_s, z_m = W[130], W[131]
        b.clear(z_s); b.clear(z_m)
        a_s, a_m = W[132], W[133]
        b_s, b_m = W[134], W[135]
        c_s, c_m = W[136], W[137]
        d_s, d_m = W[138], W[139]
        e_s, e_m = W[140], W[141]
        f_s, f_m = W[142], W[143]
        tb_s, tb_m = W[144], W[145]
        td_s, td_m = W[146], W[147]
        tf_s, tf_m = W[148], W[149]
        tn_s, tn_m = W[150], W[151]
        for c in (a_s, a_m, b_s, b_m, c_s, c_m, d_s, d_m, e_s, e_m,
                  f_s, f_m, tb_s, tb_m, td_s, td_m, tf_s, tf_m, tn_s, tn_m):
            b.clear(c)
        sm_scale_unsigned(CTM_A_S, CTM_A_M, SCALEX, a_s, a_m)
        sm_scale_unsigned(CTM_C_S, CTM_C_M, SCALEX, c_s, c_m)
        sm_scale_unsigned(CTM_E_S, CTM_E_M, SCALEX, e_s, e_m)
        sm_scale_unsigned(CTM_B_S, CTM_B_M, SCALEY, tb_s, tb_m)
        sm_neg(tb_s, tb_m, b_s, b_m)
        sm_scale_unsigned(CTM_D_S, CTM_D_M, SCALEY, td_s, td_m)
        sm_neg(td_s, td_m, d_s, d_m)
        sm_scale_unsigned(CTM_F_S, CTM_F_M, SCALEY, tf_s, tf_m)
        sm_neg(tf_s, tf_m, tn_s, tn_m)
        # f = Hpx (Q8.8) - scaledF
        sm_add(z_s, YFLIP_M, tn_s, tn_m, f_s, f_m)
        for i, (ps, pm) in enumerate(((a_s, a_m), (b_s, b_m), (c_s, c_m),
                                      (d_s, d_m), (e_s, e_m), (f_s, f_m))):
            mr.cargar_num_sm(ps, pm, mr.PG[i])

    def ejecutar_sh():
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
                preparar_runtime_busqueda()
                c = pars.c
                sh_gen.preparar_sh_runtime(D_CTM, Wpx, Hpx, PW, PH)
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
                            pars.emitir_malla_shading_runtime(
                                'RT_SH0', malla_rt, Wpx, Hpx, NFORMAS,
                                malla_cargar_pg)
                            pars.es_cero('ML_OK', 'ML_TMP2')
                            def malla_ok():
                                append_slot_malla(malla_rt.FB_BASE)
                            b.if_(c['ML_OK'], malla_ok)
                            def plano():
                                pintar_sh_runtime()
                            b.if_(c['ML_TMP2'], plano)
                            b.clear(NAME_VALID)
                            b.clear(HADNUM)
                        b.if_(c['RT_VALIDO'], valido)
                    b.if_(c['RT_F2'], clasico)
                b.clear(c['RT_F1'])
                b.clear(c['RT_F3'])
                b.copy(c['SH_ACT'], c['RT_F1'], SCRATCH)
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
                  PATRON_ID, SMASK_VAL, CS_FILL_DESC, CS_STROKE_DESC,
                  CP_NIVEL, GX_DASH_N, GX_DASH_REAL, pars.c['SH_PATRON']]
        for off, src in enumerate(celdas):
            b.clear(base + off)
            b.copy(src, base + off, SCRATCH)
        for off in range(len(celdas), GS2_STRIDE):
            b.clear(base + off)
        # Estado de la mascara general de recorte (para Q sin clip previo)
        # y generacion, para saber si hubo cambios de clip dentro de q.
        b.copy(CLIP_GENCNT, base + 22, SCRATCH)
        b.copy(Lcam.c('CLIP_HAY'), base + 23, SCRATCH)

    def cargar_gs2_de(d):
        base = GS2_BASE + d * GS2_STRIDE
        celdas = [CS_FILL_ID, CS_STROKE_ID, CS_FILL_TIPO, CS_STROKE_TIPO,
                  CA_FILL, CA_STROKE, BLEND_ID, SMASK_ID,
                  CLIP_X0, CLIP_Y0, CLIP_X1, CLIP_Y1, CLIP_MODO,
                  PATRON_ID, SMASK_VAL, CS_FILL_DESC, CS_STROKE_DESC,
                  CP_NIVEL, GX_DASH_N, GX_DASH_REAL, pars.c['SH_PATRON']]
        for off, dst in enumerate(celdas):
            b.clear(dst)
            b.copy(base + off, dst, SCRATCH)
        b.clear(CLIP_GS2F)
        b.copy(base + 23, CLIP_GS2F, SCRATCH)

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
        # Pila de marcado OCG del padre (el Form se interpreta aislado).
        ocg_base = F_OCG_BASE + d * F_OCG_STRIDE
        for off, nombre in enumerate(('OCG_PILA', 'OCG_OCULTO',
                                      'OCG_NIVEL')):
            b.clear(ocg_base + off)
            b.copy(pars.c[nombre], ocg_base + off, SCRATCH)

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
    # Transparencia general: tablas lineales de ranuras/grupos y pila RGBA
    # ------------------------------------------------------------------
    def _cell_rec(k, campo):
        return TRANS_REC_BASE - (k * TRANS_REC_STRIDE + campo)

    def _poner_idx(cell, mult, campo, out):
        """out = cell * mult + campo (mult potencia de 2: desplazamiento)."""
        assert cell != out, (cell, out)
        mult = int(mult)
        assert mult > 0 and (mult & (mult - 1)) == 0, mult
        shift = mult.bit_length() - 1
        if shift == 0:
            b.clear(out)
            b.copy(cell, out, TGR_CALC_TMP)
        else:
            assert shift <= 16, mult
            idx_mod.desplazar_izq_pow2(
                b, anchor=TGR_OPTMP, shift=shift, val=cell, out=out,
                kcell=TGR_KC, t1=TGR_T1)
        if campo:
            b.add(out, campo)

    def _tabla_leer(base, corr, idx_cell, out):
        idx_mod.leer_idx(b, corredor=corr, base=base, idx=idx_cell,
                         out=out, tmp=TGR_IDX_TMP)

    def _tabla_escribir(base, corr, idx_cell, val_cell):
        idx_mod.escribir_idx(b, corredor=corr, base=base, idx=idx_cell,
                             val=val_cell, tmp=TGR_IDX_TMP)

    def _grupo_escribir(id_cell, campo, val_cell):
        _poner_idx(id_cell, 16, campo, TGR_IDX)
        _tabla_escribir(GRP_TABLA_BASE, GRP_TABLA_CORR, TGR_IDX, val_cell)

    def _grupo_leer(id_cell, campo, out):
        _poner_idx(id_cell, 16, campo, TGR_IDX)
        _tabla_leer(GRP_TABLA_BASE, GRP_TABLA_CORR, TGR_IDX, out)

    def _stack_leer(depth_cell, campo, out):
        _poner_idx(depth_cell, 8, campo, TGR_IDX)
        _tabla_leer(PIX_STACK_BASE, PIX_STACK_CORR, TGR_IDX, out)

    def _stack_escribir(depth_cell, campo, val_cell):
        _poner_idx(depth_cell, 8, campo, TGR_IDX)
        _tabla_escribir(PIX_STACK_BASE, PIX_STACK_CORR, TGR_IDX, val_cell)

    def _guardar_grupo_actual(d):
        b.clear(F_GRP_CUR_BASE + d)
        b.copy(GRP_CUR, F_GRP_CUR_BASE + d, TGR_CALC_TMP)
        b.clear(F_GRP_PROF_BASE + d)
        b.copy(GRP_PROF, F_GRP_PROF_BASE + d, TGR_CALC_TMP)

    def _guardar_grupo_padre(d):
        # El nivel del Form recien abierto es F_DEPTH = d+1.
        b.clear(F_GRP_CUR_BASE + d + 1)
        b.copy(GRP_CUR, F_GRP_CUR_BASE + d + 1, TGR_CALC_TMP)
        b.clear(F_GRP_PROF_BASE + d + 1)
        b.copy(GRP_PROF, F_GRP_PROF_BASE + d + 1, TGR_CALC_TMP)

    def _restaurar_grupo_padre(d):
        b.clear(GRP_CUR)
        b.copy(F_GRP_CUR_BASE + d + 1, GRP_CUR, TGR_CALC_TMP)
        b.clear(GRP_PROF)
        b.copy(F_GRP_PROF_BASE + d + 1, GRP_PROF, TGR_CALC_TMP)

    def _restaurar_grupo_en_padre():
        # Tras sub(F_DEPTH): F_DEPTH = profundidad del padre d; lo guardado
        # para el Form cerrado esta en d+1.
        for d in range(FORM_MAX_DEPTH):
            b.clear(TGR_T1); b.clear(TGR_T2)
            b.eq_char(F_DEPTH, d, TGR_FL, TGR_T1, TGR_T2)
            b.if_(TGR_FL, lambda d=d: _restaurar_grupo_padre(d))

    def _abrir_grupo_form():
        """Crea el nodo de grupo del Form si /Group /S /Transparency.

        Guarda el grupo padre en F_GRP_*[F_DEPTH], crea un nodo con el
        estado de transparencia actual (ca, BM, SMask) y /Group I/K/CS y
        deja el contenido del Form dentro de el (con ca/BM/SMask reiniciados
        a los valores por defecto del grupo).  Si se agota la tabla de 48
        nodos, marca GRP_OVERFLOW y conserva el grupo padre.
        """
        # guardar el estado actual en el nivel F_DEPTH (1..16)
        for d in range(FORM_MAX_DEPTH):
            b.clear(TGR_T1); b.clear(TGR_T2)
            b.eq_char(F_DEPTH, d + 1, TGR_FL, TGR_T1, TGR_T2)
            b.if_(TGR_FL, lambda d=d: _guardar_grupo_padre(d))
        f_grp = ntmp('grp_es_s')
        b.is_nonzero(pars.c['FORM_GRUPO_S'], f_grp, ntmp('grp_es_t'), SCRATCH)
        def con_grupo():
            # id nuevo = GRP_NEXT si < GRP_MAX; si no, overflow
            f_cap = ntmp('grp_cap')
            b.clear(TGR_T1); b.set(TGR_T1, GRP_MAX)
            b.clear(TGR_T2)
            b.lt(GRP_NEXT, TGR_T1, f_cap, TGR_T2, TGR_T3, TGR_T4,
                 scratch=TGR_T5)
            def cabe():
                new_id = ntmp('grp_new')
                b.clear(new_id); b.copy(GRP_NEXT, new_id, TGR_CALC_TMP)
                # campos del nodo
                _grupo_escribir(new_id, GN_PADRE, GRP_CUR)
                prof = ntmp('grp_prof')
                b.clear(prof); b.copy(GRP_PROF, prof, TGR_CALC_TMP)
                b.add(prof, 1)
                _grupo_escribir(new_id, GN_PROF, prof)
                _grupo_escribir(new_id, GN_ISOLADO,
                                pars.c['FORM_GRUPO_I'])
                _grupo_escribir(new_id, GN_KNOCKOUT,
                                pars.c['FORM_GRUPO_K'])
                _grupo_escribir(new_id, GN_ALFA, CA_FILL)
                _grupo_escribir(new_id, GN_MODO, BLEND_ID)
                _grupo_escribir(new_id, GN_SMASK, SMASK_ID)
                _grupo_escribir(new_id, GN_SMVAL, SMASK_VAL)
                _grupo_escribir(new_id, GN_CS, pars.c['FORM_GRUPO_CS'])
                b.clear(TGR_T1); b.clear(TGR_T2)
                _grupo_escribir(new_id, GN_SMASKDESC, TGR_T1)
                # actualizar estado de grupo actual
                b.clear(GRP_CUR); b.copy(new_id, GRP_CUR, TGR_CALC_TMP)
                b.clear(GRP_PROF); b.copy(prof, GRP_PROF, TGR_CALC_TMP)
                b.add(GRP_NEXT, 1)
                b.set(HAY_GRUPO, 1)
                # reiniciar parametros de transparencia dentro del grupo
                b.set(CA_FILL, 255); b.set(CA_STROKE, 255)
                b.clear(BLEND_ID); b.clear(SMASK_ID)
                b.set(SMASK_VAL, 255)
            def lleno():
                b.set(GRP_OVERFLOW, 1)
                b.set(HAY_GRUPO, 1)
            b.if_zero(f_cap, lleno, ntmp('grp_cap0'))
            b.if_nonzero(f_cap, cabe, ntmp('grp_cap1'))
        b.if_(f_grp, con_grupo)

    def iniciar_estado_formas():
        b.set(F_CAP_MAXCELL, FORM_CAP_MAX)
        b.clear(pars.c['SH_ACT'])
        b.clear(pars.c['SH_FOUND'])
        for _n in (('RT_SM_DESC', 'SM_DESC_N')
                   + tuple(n for n in _smp.CELLS if n.startswith('SM_'))):
            if _n in pars.c:
                b.clear(pars.c[_n])
        b.clear(HAY_GRUPO)
        b.clear(GRP_CUR)
        b.clear(GRP_PROF)
        b.set(GRP_NEXT, 1)
        b.clear(GRP_OVERFLOW)
        for _d in range(FORM_MAX_DEPTH + 2):
            b.clear(F_GRP_CUR_BASE + _d)
            b.clear(F_GRP_PROF_BASE + _d)
        for _f, _v in ((GN_PADRE, 0), (GN_PROF, 0), (GN_ISOLADO, 1),
                       (GN_KNOCKOUT, 0), (GN_ALFA, 255), (GN_MODO, 0)):
            _cell = GRP_TABLA_BASE - _f
            b.clear(_cell)
            if _v:
                b.add(_cell, _v)
                b.clear(pars.c['SH_PATRON'])
        b.clear(F_DEPTH)
        b.clear(F_CUR_OFF)
        b.clear(F_CUR_OBJ)
        b.clear(F_CAP_ACT)
        b.clear(F_CAP_OK)
        b.clear(F_CAP_LEN)
        b.clear(F_HIT)
        b.clear(F_NEWDEPTH)
        b.clear(F_CUR_RES)
        b.copy(P_RES_PAGE, F_CUR_RES, SCRATCH)
        for cell in F_KEY + F_TMP + F_AUX:
            b.clear(cell)
        for d in range(F_SLOT_MAX):
            base = F_SLOT_BASE + d * F_SLOT_STRIDE
            for off in range(10):
                b.clear(base + off)
        for j in range(FORM_MAX_DEPTH * 6):
            b.clear(F_KEY_STACK + j)
        for c in F_GRUPO_STATE:
            b.clear(c)
        _manejador_inline.limpiar()
        for cell in F_OCG_STATE:
            b.clear(cell)

    def aplicar_matriz_form():
        """Concatena /Matrix del Form por la izquierda a la CTM decimal.

        /Matrix (Q8.8 en MATS/MATM) se pasa a tiras decimales, se compone
        con D_CTM (misma fórmula que `cm`) y se sincroniza la CTM clásica
        8.8 que usan texto e imágenes.  Antes solo se tocaba la 8.8 y los
        caminos (que leen D_CTM) ignoraban la matriz del Form.
        """
        op = []
        mag = dtmp('fm_mag')
        for i in range(6):
            val = dtmp('fm_val%d' % i)
            digitos.de_entero(b, pars.c['MATM%d' % i], mag, D_WORK,
                              d=D_D, f=D_F)
            digitos.dividir_entero(b, mag, 256, val, D_WORK, d=D_D)
            b.copy(pars.c['MATS%d' % i], val, SCRATCH)
            digitos.normalizar_signo(b, val, D_WORK, d=D_D)
            op.append(val)
        old = D_CTM
        new = [dtmp('fm_dec%d' % i) for i in range(6)]
        s0 = dtmp('scr_0')
        s1 = dtmp('scr_1')
        s2 = dtmp('scr_2')

        def calc(i, m1, c1, m2, c2, extra):
            dmul(s0, op[m1], old[c1])
            dmul(s1, op[m2], old[c2])
            dsuma(s2, s0, s1)
            if extra is None:
                dcopia(new[i], s2)
            else:
                dsuma(new[i], s2, old[extra])

        calc(0, 0, 0, 1, 2, None)
        calc(1, 0, 1, 1, 3, None)
        calc(2, 2, 0, 3, 2, None)
        calc(3, 2, 1, 3, 3, None)
        calc(4, 4, 0, 5, 2, 4)
        calc(5, 4, 1, 5, 3, 5)
        for i in range(6):
            dcopia(old[i], new[i])
        d_sincronizar_ctm_legado()

    def calcular_clave_form():
        """Clave de 6 bytes: id de objeto + hash de la CTM efectiva.

        Bytes: [obj&255, (obj>>8)&255, h1, h2, byte(E), byte(F)] con
        h1/h2 combinaciones lineales mod 256 de los bytes firmados de A..F.
        Es una clave de 48 bits: colisiones improbables pero posibles; para
        produccion usar TablaClaves en un preparse (documentado).
        """
        r_t = tmp('kf_t'); r_u = tmp('kf_u'); r_tmp = tmp('kf_tmp')
        r_scr = tmp('kf_scr'); r_less = tmp('kf_less'); r_ge = tmp('kf_ge')
        r_flag = tmp('kf_flag'); r_nt = tmp('kf_nt'); r_d = tmp('kf_d')

        def reduce256(cell, out):
            b.clear(out)
            b.copy(cell, out, SCRATCH)
            b.set(r_flag, 1)
            def paso():
                b.clear(r_flag)
                b.lt(out, C256, r_less, r_t, r_u, r_tmp, scratch=r_scr)
                b.not_(r_less, r_ge, r_nt)
                def resta():
                    b.sub(out, 256)
                    b.set(r_flag, 1)
                b.if_(r_ge, resta)
            b.while_(r_flag, paso)

        def div256(src, out):
            b.clear(out)
            b.clear(r_d)
            b.copy(src, r_d, SCRATCH)
            b.set(r_flag, 1)
            def paso():
                b.clear(r_flag)
                b.lt(r_d, C256, r_less, r_t, r_u, r_tmp, scratch=r_scr)
                b.not_(r_less, r_ge, r_nt)
                def resta():
                    b.sub(r_d, 256)
                    b.add(out, 1)
                    b.set(r_flag, 1)
                b.if_(r_ge, resta)
            b.while_(r_flag, paso)

        def byte_firmado(s_cell, m_cell, out):
            reduce256(m_cell, out)
            b.clear(r_tmp)
            b.copy(s_cell, r_tmp, SCRATCH)
            def con_signo():
                b.add(out, 128)
                b.clear(r_tmp)
                b.lt(out, C256, r_less, r_t, r_u, r_tmp, scratch=r_scr)
                b.not_(r_less, r_ge, r_nt)
                def resta():
                    b.sub(out, 256)
                b.if_(r_ge, resta)
                b.clear(r_tmp)
            b.if_(r_tmp, con_signo)

        bytes_c = []
        for s_cell, m_cell in ((CTM_A_S, CTM_A_M), (CTM_B_S, CTM_B_M),
                               (CTM_C_S, CTM_C_M), (CTM_D_S, CTM_D_M),
                               (CTM_E_S, CTM_E_M), (CTM_F_S, CTM_F_M)):
            out = tmp('kf_b%d' % len(bytes_c))
            byte_firmado(s_cell, m_cell, out)
            bytes_c.append(out)

        # El estado externo que las ranuras capturadas conservan (clip,
        # alfa, mezcla, SMask y versiones de clip por camino) entra tambien
        # en la clave: reutilizar el Form bajo otro clip/alfa daria ranuras
        # obsoletas.  Son celdas no negativas -> un byte mod 256 cada una.
        for extra_cell in (CLIP_X0, CLIP_Y0, CLIP_X1, CLIP_Y1,
                           CA_FILL, CA_STROKE, BLEND_ID, SMASK_ID,
                           SMASK_VAL, CP_NIVEL):
            out = tmp('kf_e%d' % len(bytes_c))
            reduce256(extra_cell, out)
            bytes_c.append(out)
        w_h1 = (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59)
        w_h2 = (61, 67, 71, 73, 79, 83, 89, 97, 101, 103, 107, 109, 113,
                127, 131, 137)
        w_h1 = w_h1[:len(bytes_c)]
        w_h2 = w_h2[:len(bytes_c)]

        def mezcla(weights, out):
            acc = tmp('kf_acc%d' % weights[0])
            b.clear(acc)
            for byte_cell, w in zip(bytes_c, weights):
                for _ in range(w):
                    b.copy(byte_cell, acc, SCRATCH)
            reduce256(acc, out)

        h1 = tmp('kf_h1'); h2 = tmp('kf_h2')
        mezcla(w_h1, h1)
        mezcla(w_h2, h2)
        reduce256(P_FORM_OBJ, F_KEY[0])
        div256(P_FORM_OBJ, tmp('kf_objhi'))
        reduce256(tmp('kf_objhi'), F_KEY[1])
        _copy_r(F_KEY[2], h1)
        _copy_r(F_KEY[3], h2)
        _copy_r(F_KEY[4], bytes_c[4])
        _copy_r(F_KEY[5], bytes_c[5])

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
            b.add(pal, 64)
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
                            (SK_SMASK, SMASK_ID), (SK_SMASK_VAL, SMASK_VAL),
                                     (SK_GRUPO, GRP_CUR),
                                     (SK_GRUPO_PROF, GRP_PROF)):
                        b.clear(slot(k, dst_c))
                        b.copy(src_c, slot(k, dst_c), SCRATCH)
                b.if_(F_TMP[2], copia)
            b.add(NFORMAS, 1)
        b.if_(f_out, válido)

    def append_slot_malla(fb_base_cell):
        """Añade una ranura SKIND=4 (framebuffer de malla) con el clip actual."""
        f_n = F_AUX[3]
        _lt_r(NFORMAS, C16, f_n)
        def válido():
            for k in range(K):
                b.clear(F_TMP[0]); b.clear(F_TMP[1])
                b.eq_char(NFORMAS, k, F_TMP[2], F_TMP[0], F_TMP[1])
                def copia(k=k):
                    b.clear(slot(k, SX0))
                    b.clear(slot(k, SW)); b.copy(Wpx, slot(k, SW), SCRATCH)
                    b.clear(slot(k, SY0))
                    b.clear(slot(k, SY1)); b.copy(Hpx, slot(k, SY1), SCRATCH)
                    for off in (WLEFT, WREM, WAY, SLWX, SLWY, SR, SG, SB):
                        b.clear(slot(k, off))
                    b.clear(slot(k, SKIND)); b.set(slot(k, SKIND), 4)
                    for dst_c, src_c in (
                            (SK_CLIPX0, CLIP_X0), (SK_CLIPY0, CLIP_Y0),
                            (SK_CLIPX1, CLIP_X1), (SK_CLIPY1, CLIP_Y1),
                            (SK_ALFA, CA_FILL), (SK_BLEND, BLEND_ID),
                            (SK_SMASK, SMASK_ID), (SK_SMASK_VAL, SMASK_VAL)):
                        b.clear(slot(k, dst_c))
                        b.copy(src_c, slot(k, dst_c), SCRATCH)
                    b.clear(slot(k, SIMG_OFF))
                    b.copy(fb_base_cell, slot(k, SIMG_OFF), SCRATCH)
                b.if_(F_TMP[2], copia)
            b.add(NFORMAS, 1)
        b.if_(f_n, válido)

    def reproducir_cache_en_slots():
        def al_rect(x0, y0, x1, y1, r, g, bl):
            append_slot_direct(x0, y0, x1, y1, r, g, bl)
        fo.emitir_reproducir_lista(b, cache_forms, cache_forms.c('SLOT'), al_rect)

    def aplicar_clip_bbox_form():
        """Recorta el clip actual al /BBox del Form transformado por la CTM.

        El BBox se lee en espacio del Form (BBOX_S/M en Q8.8) y se transforma
        con dtransform (CTM ya con /Matrix y escala de página) usando sus
        cuatro esquinas; se recorta a la página y se intersecta con
        CLIP_X0..CLIP_Y1.  Para CTM rotada/cizallada el recorte es la caja
        envolvente (el scissor del lector es rectangular).
        """
        f_ok = tmp('fbb_ok')
        b.clear(f_ok)
        b.copy(pars.c['FORM_BBOX_OK'], f_ok, SCRATCH)

        def cuerpo():
            bb = [dtmp('fbb_v%d' % i) for i in range(4)]
            mag = dtmp('fbb_m')
            for i in range(4):
                digitos.de_entero(b, pars.c['BBOX_M%d' % i], mag, D_WORK,
                                  d=D_D, f=D_F)
                digitos.dividir_entero(b, mag, 256, bb[i], D_WORK, d=D_D)
                b.copy(pars.c['BBOX_S%d' % i], bb[i], SCRATCH)
                digitos.normalizar_signo(b, bb[i], D_WORK, d=D_D)
            minx = dtmp('fbb_minx'); maxx = dtmp('fbb_maxx')
            miny = dtmp('fbb_miny'); maxy = dtmp('fbb_maxy')
            tx = dtmp('fbb_tx'); ty = dtmp('fbb_ty')
            corners = ((0, 1), (2, 1), (2, 3), (0, 3))
            for ci, (ix, iy) in enumerate(corners):
                dtransform(bb[ix], bb[iy], tx, ty)
                if ci == 0:
                    dcopia(minx, tx); dcopia(maxx, tx)
                    dcopia(miny, ty); dcopia(maxy, ty)
                else:
                    d_actualiza_min(tx, minx)
                    d_actualiza_max(tx, maxx)
                    d_actualiza_min(ty, miny)
                    d_actualiza_max(ty, maxy)
            cx = dtmp('fbb_c')
            x0c = tmp('fbb_x0'); x1c = tmp('fbb_x1')
            y0c = tmp('fbb_y0'); y1c = tmp('fbb_y1')
            sg = tmp('fbb_sg')
            for src, max_s, modo, dst in ((minx, D_WPX, 'suelo', x0c),
                                          (maxx, D_WPX, 'techo', x1c),
                                          (miny, D_HPX, 'suelo', y0c),
                                          (maxy, D_HPX, 'techo', y1c)):
                dclamp_nonneg(src, max_s, cx)
                digitos.a_entero(b, cx, sg, dst, D_WORK, d=D_D, f=D_F,
                                 modo=modo)
                b.clear(sg)
            fl = tmp('fbb_fl')

            def maximiza(dst, val, etiqueta):
                f = tmp('fbb_f_' + etiqueta)
                _lt_r(dst, val, f)
                def copia():
                    b.clear(dst); b.copy(val, dst, SCRATCH)
                b.if_(f, copia)

            maximiza(CLIP_X0, x0c, 'x0')
            maximiza(CLIP_Y0, y0c, 'y0')
            f = tmp('fbb_fx1')
            _lt_r(x1c, CLIP_X1, f)
            def copia_x1():
                b.clear(CLIP_X1); b.copy(x1c, CLIP_X1, SCRATCH)
            b.if_(f, copia_x1)
            f = tmp('fbb_fy1')
            _lt_r(y1c, CLIP_Y1, f)
            def copia_y1():
                b.clear(CLIP_Y1); b.copy(y1c, CLIP_Y1, SCRATCH)
            b.if_(f, copia_y1)
            # Vaciar si X0 >= X1 o Y0 >= Y1.
            lx = tmp('fbb_lx')
            _lt_r(CLIP_X0, CLIP_X1, lx)
            gx = tmp('fbb_gx')
            _not_r(lx, gx)
            def vacia_x():
                b.clear(CLIP_X0); b.clear(CLIP_X1)
            b.if_(gx, vacia_x)
            ly = tmp('fbb_ly')
            _lt_r(CLIP_Y0, CLIP_Y1, ly)
            gy = tmp('fbb_gy')
            _not_r(ly, gy)
            def vacia_y():
                b.clear(CLIP_Y0); b.clear(CLIP_Y1)
            b.if_(gy, vacia_y)

        b.if_(f_ok, cuerpo)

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
        def con_hueco():
            b.clear(pars.c['FORM_CURRES'])
            b.copy(F_CUR_RES, pars.c['FORM_CURRES'], SCRATCH)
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
            def form_ok():
                push_state()
                aplicar_matriz_form()
                aplicar_clip_bbox_form()
                calcular_clave_form()
                _cache_clave_desde(F_KEY)
                cache_forms.emitir_buscar(b)
                b.clear(F_HIT)
                b.copy(cache_forms.c('HIT'), F_HIT, SCRATCH)
                b.clear(F_AUX[3])
                b.copy(F_HIT, F_AUX[3], SCRATCH)
                b.clear(F_AUX[4])
                b.copy(F_HIT, F_AUX[4], SCRATCH)
                def acierto():
                    invalidar_captura()
                    reproducir_cache_en_slots()
                    pop_state()
                def fallo():
                    # Un Form hijo invalida la captura del padre.
                    b.clear(F_CAP_OK)
                    b.clear(F_CAP_ACT)
                    _con_depth(_guardar_clave_stack)
                    _con_depth(_guardar_slot)
                    new_off = F_AUX[5]
                    b.clear(new_off)
                    def fija_dst(d):
                        pars.poner('FORM_DSTOFF', d * FORM_CONTENT_MAX)
                        b.clear(new_off)
                        b.set(new_off, d * FORM_CONTENT_MAX)
                    _con_depth(fija_dst)
                    pars.cargar_form_stream()
                    c_st = F_AUX[6]
                    b.clear(c_st)
                    b.copy(P_ST_OK, c_st, SCRATCH)
                    def cargado():
                        _con_depth(_guardar_grupo_form)
                        b.add(F_DEPTH, 1)
                        _abrir_grupo_form()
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
                        b.set(F_CAP_ACT, 1)
                        b.set(F_CAP_OK, 1)
                        b.clear(F_CAP_LEN)
                        _patron_bf.empujar_ctm_defecto(b, D_CTM)
                    def no_cargado():
                        pop_state()
                    b.clear(F_AUX[7])
                    b.copy(c_st, F_AUX[7], SCRATCH)
                    b.if_(c_st, cargado)
                    _not_r(F_AUX[7], F_AUX[8])
                    b.if_(F_AUX[8], no_cargado)
                # Los Forms con /Group no se sirven de la cache plana de
                # rectangulos: necesitan su nodo de grupo y su contenido.
                f_grp_cache = ntmp('do_grp_nc')
                b.is_nonzero(pars.c['FORM_GRUPO_S'], f_grp_cache,
                             ntmp('do_grp_nct'), SCRATCH)
                def sin_cache():
                    b.clear(F_AUX[3])
                    b.clear(F_AUX[4])
                b.if_(f_grp_cache, sin_cache)
                b.clear(F_AUX[4])
                b.copy(F_AUX[3], F_AUX[4], SCRATCH)
                b.if_(F_AUX[3], acierto)
                _not_r(F_AUX[4], F_AUX[8])
                b.if_(F_AUX[8], fallo)
            b.if_(c_ok, form_ok)
            b.if_(c_no, ejecutar_do_imagen)
        b.if_(F_AUX[1], con_hueco)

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
        pop_state()
        _patron_bf.pop_ctm_defecto(b)
        b.sub(F_DEPTH, 1)
        _restaurar_grupo_en_padre()
        def _restaurar_y_limpiar_clip(d):
            _limpiar_lexer_form()
            _restaurar_slot(d)
            if d == 0:
                b.clear(TX_CLIP_ACTIVO)
        _con_depth(_restaurar_y_limpiar_clip)
        t3_restaurar_si_toca()

    def handle_minus():
        dash_minus_reset()
        b.set(NEG, 1)
        b.clear(FRAC)
        b.clear(FCNT)
        b.clear(FVAL)
        b.clear(IN_NUM)
        b.clear(NUM)

    def handle_dot():
        dash_punto_decimal()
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
        ipaint = p_any_cell(CMD, [6, 7, 8, 9, 10])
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
                dcopia(NEWX_D, XOP)
                dcopia(NEWY_D, YOP)
                b.set(PATHNEWTYPE, 1)
                b.set(PATHACT, 1)

            def cmd_l():
                dcopia(NEWX_D, XOP)
                dcopia(NEWY_D, YOP)
                b.set(PATHNEWTYPE, 2)
                b.set(PATHACT, 1)

            def cmd_h():
                fh = p_isnz_new(HADNUM)
                fhz = nueva('hz')
                p_not(fh, fhz)

                def linea_h():
                    dcopia(NEWX_D, YOP)
                    dcopia(NEWY_D, CURY_D)
                    b.set(PATHNEWTYPE, 2)
                    b.set(PATHACT, 1)

                def cierra_h():
                    b.set(PATHACT, 2)

                b.if_(fh, linea_h)
                b.if_(fhz, cierra_h)

            def cmd_v():
                fv = p_isnz_new(HADNUM)
                fvz = nueva('vz')
                p_not(fv, fvz)

                def linea_v():
                    dcopia(NEWX_D, CURX_D)
                    dcopia(NEWY_D, YOP)
                    b.set(PATHNEWTYPE, 2)
                    b.set(PATHACT, 1)

                def cierra_v():
                    b.set(PATHACT, 2)

                b.if_(fv, linea_v)
                b.if_(fvz, cierra_v)

            def cmd_close():
                b.set(PATHACT, 2)

            fm = p_eq(CMD, 1)
            fl = p_eq(CMD, 2)
            fh = p_eq(CMD, 3)
            fv = p_eq(CMD, 4)
            fc = p_eq(CMD, 5)
            b.if_(fm, cmd_m)
            b.if_(fl, cmd_l)
            b.if_(fh, cmd_h)
            b.if_(fv, cmd_v)
            b.if_(fc, cmd_close)

            fnew = p_eq(PATHACT, 1)

            def transforma_nuevo():
                dtransform(NEWX_D, NEWY_D, TX_D, TY_D)
                dclamp_nonneg(TX_D, D_WPX, CLX_D)
                da_pixel(CLX_D, NEW_IMG_X)
                dclamp_nonneg(TY_D, D_HPX, CLY_D)
                da_pixel(CLY_D, NEW_IMG_Y)

            p_if(fnew, transforma_nuevo)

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
            b.if_(ftype1, mueve)
            b.if_(ftype2, linea)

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

            b.if_(fcerr, cerrar_sub)

            def cmd_curva(tipo):
                """c (0), v (1) e y (2) de PDF: aplana y anade segmentos.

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
            b.clear(HADNUM)

        def bloques_pintar():
            b.clear(PAINTMODE)

            def set_mode(v):
                return lambda: b.set(PAINTMODE, v)

            # PDF: f=nonzero (6->2), f*=even-odd (7->1), S (8->3),
            # B/b=relleno nonzero + trazo (9->4), n (10->5).
            for v, mode in ((6, 2), (7, 1), (8, 3), (9, 4), (10, 5)):
                f = p_eq(CMD, v)
                b.if_(f, set_mode(mode))
            fop = p_isnz_new(PATH_OPEN)

            def cierra_pendiente():
                p_set(PEND_X0, CUR_IMG_X)
                p_set(PEND_Y0, CUR_IMG_Y)
                p_set(PEND_X1, SUB_IMG_X)
                p_set(PEND_Y1, SUB_IMG_Y)
                b.set(PEND_IMP, 1)
                b.set(ADD_PEND, 1)

            p_if(fop, cierra_pendiente)
            b.clear(HADNUM)

        p_if(ipath, bloques_camino)
        p_if(ipaint, bloques_pintar)

        def guarda_pendiente():
            cam_anadir_segmento()

        b.if_(ADD_PEND, guarda_pendiente)

        def ejecuta_pintado():
            aplicar_clip_pendiente()
            ff = [p_eq(PAINTMODE, v) for v in (1, 2, 3, 4)]
            ffill = nueva('ff')
            p_or(ff[0], ff[1], ffill)
            ftmp = nueva('ft')
            p_or(ffill, ff[3], ftmp)
            p_set(ffill, ftmp)
            fstr = nueva('fs')
            p_or(ff[2], ff[3], fstr)
            fgp = p_isnz_new(PATH_HAS)
            fleg = nueva('leg')
            p_not(fgp, fleg)
            f_nostr = nueva('fn')
            p_not(fstr, f_nostr)
            f_fillns = nueva('fns')
            p_and(ffill, f_nostr, f_fillns)

            def rama_general():
                invalidar_captura()
                frule = nueva('rule')
                b.clear(frule)
                feo = nueva('feo')
                f1 = p_eq(PAINTMODE, 1)
                p_set(feo, f1)
                b.if_(feo, lambda: b.set(frule, 1))

                fbig = nueva('big')
                b.clear(fbig)
                b.copy(CAM_BIG, fbig, SCRATCH)
                fsmall = nueva('small')
                p_not(fbig, fsmall)

                fdenso = nueva('denso')
                b.clear(fdenso)

                def rama_big():
                    def si_fill():
                        b.set(fdenso, 1)

                    p_if(ffill, si_fill)
                    fnofill = nueva('nofill')
                    p_not(ffill, fnofill)
                    p_if(fnofill, cam_limpiar_estado)
                    # El trazo de caminos enormes no se acumula (solo el
                    # relleno); si B/b lleva relleno ya quedará pintado.

                def rama_pequena():
                    def haz_fill():
                        fnpath = nueva('fcap')
                        p_lt(NPATH, CI[MAXP], fnpath)
                        fspill = nueva('fsp')
                        p_not(fnpath, fspill)

                        def cabe_fill():
                            em_fill_geometry(frule, CR, CG, CB)

                        def spill_fill():
                            cam_preparar_para_camino()
                            cam_reproducir_segs()
                            b.set(fdenso, 1)

                        p_if(fnpath, cabe_fill)
                        p_if(fspill, spill_fill)

                    p_if(ffill, haz_fill)

                    def haz_stroke():
                        fhay = nueva('shay')
                        p_lt(CI[0], NSEG, fhay)

                        def maneja_trazo():
                            f1s = nueva('ss1')
                            f1x = nueva('sx1')
                            f1x2 = nueva('sx2')
                            fxd = nueva('sxd')
                            fxe = nueva('sxe')
                            f1y = nueva('sy1')
                            f1y2 = nueva('sy2')
                            fyd = nueva('syd')
                            fye = nueva('sye')
                            fpt = nueva('spt')
                            fcp = nueva('scp')
                            fptc = nueva('sptc')
                            ffast = nueva('sfast')
                            fno = nueva('sfn')
                            b.eq_char(NSEG, 1, f1s, PT, PT2)
                            p_lt(seg_x0(0), seg_x1(0), f1x)
                            p_lt(seg_x1(0), seg_x0(0), f1x2)
                            p_or(f1x, f1x2, fxd)
                            p_not(fxd, fxe)
                            p_lt(seg_y0(0), seg_y1(0), f1y)
                            p_lt(seg_y1(0), seg_y0(0), f1y2)
                            p_or(f1y, f1y2, fyd)
                            p_not(fyd, fye)
                            p_and(f1s, fxe, fpt)
                            fpty = nueva('spty')
                            p_and(fpt, fye, fpty)
                            p_lt(CI[0], LCAP, fcp)
                            p_and(fpty, fcp, fptc)
                            p_and(fptc, FB_OK, ffast)
                            p_not(ffast, fno)

                            def punto_rapido():
                                w2p = compute_halfwidth()
                                punto_pinta(0, w2p)

                            def trazo_legacy():
                                em_stroke_geometry(TR, TG, TB)

                            p_if(ffast, punto_rapido)
                            p_if(fno, trazo_legacy)

                        p_if(fhay, maneja_trazo)

                    p_if(fstr, haz_stroke)
                    b.clear(NSEG)
                    b.clear(PATH_OPEN)
                    b.clear(PATH_HAS)
                    b.clear(RECT_PENDING)

                b.if_(fbig, rama_big)
                b.if_(fsmall, rama_pequena)
                p_if(fdenso, lambda: cam_pintar_denso(frule, CR, CG, CB))

            def rama_legacy():
                p_if(ffill, lambda: append_shape(False))
                p_if(f_fillns, capturar_rect)
                def con_trazo():
                    invalidar_captura()
                    append_shape(True)
                p_if(fstr, con_trazo)
                b.clear(RECT_PENDING)

            b.if_(fgp, rama_general)
            b.if_(fleg, rama_legacy)
            b.clear(PAINTMODE)

        p_if(ipaint, ejecuta_pintado)
        b.clear(CMD)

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
                        tx_colocar_glifo()

                    tx_if(f3, coloca)

                tx_if(f4, visible)
                tx_avanzar()

            tx_if(f2, rango)

        ocg_solo_visible(lambda: tx_if(f1, cuerpo))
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
        tx_if(f, lambda: ocg_solo_visible(push_num))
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
        tx_if(f, lambda: ocg_solo_visible(push_num))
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
                    b.add(TX_STR_DEPTH, 1)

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
                b.clear(TX_STR_BYTE)
                b.copy(TX_OCT_VAL, TX_STR_BYTE, SCRATCH)
                b.set(TX_EMITIR, 1)
                b.clear(TX_OCT_CNT)
                b.clear(TX_STR_ESC)
                f_rp = tmp('tx_pl_crp')
                f_lp = tmp('tx_pl_clp')
                f_bs = tmp('tx_pl_cbs')
                b.eq_char(C, 41, f_rp, t0, t1)
                b.eq_char(C, 40, f_lp, t0, t1)
                b.eq_char(C, 92, f_bs, t0, t1)

                def cierra_par():
                    b.eq_char(TX_STR_DEPTH, 1, fa, t0, t1)

                    def fin():
                        b.clear(TX_STR_MODE)
                        b.clear(TX_STR_DEPTH)

                    def baja():
                        b.sub(TX_STR_DEPTH, 1)

                    tx_if_else(fa, fin, baja)

                def abre_par():
                    b.add(TX_STR_DEPTH, 1)

                def barra():
                    b.set(TX_STR_ESC, 1)

                def caracter():
                    b.clear(TX_STR_BYTE)
                    b.copy(C, TX_STR_BYTE, SCRATCH)
                    b.set(TX_EMITIR, 1)

                tx_if_else(f_rp, cierra_par,
                           lambda: tx_if_else(f_lp, abre_par,
                                              lambda: tx_if_else(f_bs, barra,
                                                                 caracter)))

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
    # El diccionario de la imagen, sus filtros y su colocación se leen en
    # tiempo de ejecución sobre la arena de pdfparse.  Las muestras ya
    # desempaquetadas (8 bpc, o 1 bpc empaquetado para ImageMask) se guardan
    # como un byte por celda lógica en IMG_BASE..IMG_BASE+IMG_MAX-1 y se
    # referencian desde una ranura normal del modelo de formas (SKIND=3).
    # Cada ranura almacena formato, W, H, offset de muestras, banda de
    # decodificación, volteos, etc. en los offsets libres 22..38 de su
    # SLOT_STRIDE.  El pintado por píxel es nearest o box (media separable
    # de las muestras cubiertas) por ranura y usa los mismos bytes que
    # imagenes.py produce en su prototipo de cinta plana.
    #
    # Límites deliberados (documentados en README y al final del módulo):
    #   * El cupo de muestras pequeñas es IMG_MAX = 131 072 bytes lógicos,
    #     compartido por todas las imágenes de la página (cursor I_CURSOR).
    #     Si la imagen no cabe (Width*Height*componentes o bytes de máscara
    #     superan el hueco), se marca I_STREAM=1 y la decodifica
    #     imagen_rt_stream.py en streaming: filter -> muestras sueltas ->
    #     acumuladores O(DW) y salida RGB/mini-máscara de DW*DH (<=1 M px)
    #     en STREAM_OUT_BASE; nunca se materializa la imagen fuente. Admite
    #     filtros nativos (raw, Flate, ASCIIHex, RunLength y CCITT para
    #     ImageMask), bpc 1/2/4/8 en color y 1 en máscara, Decode inverso e
    #     Indexed. Si la imagen cabe, se conserva la ruta de siempre y Flate
    #     se decodifica directo del PDF a IMG_BASE (sin buffer intermedio).
    #   * ColorSpace: DeviceGray/G, DeviceRGB/RGB, DeviceCMYK/CMYK, Indexed
    #     (base DeviceRGB, lookup directo hexadecimal o literal) e ImageMask.
    #   * Filtros: sin filtro, FlateDecode (nombre o primer elemento de un
    #     array; inflate.py escribe directo en la arena), ASCIIHexDecode,
    #     RunLengthDecode y CCITTFaxDecode (ruta dedicada runtime para
    #     ImageMask, ver _emitir_filtro_ccitt_imagen: lee /K /Columns /Rows
    #     /BlackIs1 /EncodedByteAlign /EndOfLine de /DecodeParms y usa
    #     ccitt.emitir_ccitt_runtime) y DCTDecode (ruta dedicada runtime,
    #     ver _emitir_filtro_dct_imagen: lee /ColorTransform de /DecodeParms,
    #     descubre geometría/tablas en la cabecera JPEG y usa
    #     dct_runtime.emitir_dct_runtime; soporta JPEG baseline y progresivo
    #     SOF2 (DC/AC first/refine, EOBRUN, ZRL, DRI, gris/RGB-YCC/CMYK-YCCK,
    #     submuestreo divisible 4:4:4/4:2:2/4:2:0/4:4:0/4:1:1...), con
    #     geometría/tablas leídas del stream; aritmético/lossless/12 bits se
    #     rechazan limpiamente).  ASCII85, LZW y predictores PNG/TIFF van por
    #     el pipeline genérico; JPX/JBIG2 se reconocen pero se omiten
    #     limpiamente.
    #   * BitsPerComponent: 8 (color) y 1 (ImageMask) en la ruta de arena;
    #     la ruta streaming admite 1/2/4/8 en color y 1 en máscara; 16 bpc
    #     queda fuera del prototipo.
    #   * SMask, Mask por color-key, Matte e Interpolate bilinear no se
    #     aplican.  Rotaciones/cizallas no alineadas con los ejes usan la
    #     caja envolvente transformada (misma política que las ranuras `re`).
    #   * Inline BI/ID/EI: el sublexer de content (inline_bf.py) interpreta
    #     el diccionario inline, separa ID..EI y pinta la imagen por la misma
    #     ranura SKIND=3 (raw, ASCIIHex, RunLength, Flate con /Length).
    def ic(nombre):
        return pars.c[nombre]

    IMG_T = [ic('I_T%d' % i) for i in range(40)]
    IT = IMG_T

    def rc(dst, src):
        b.clear(dst)
        b.copy(src, dst, SCRATCH)

    def rnot01(src, dst, tmp):
        b.clear(tmp)
        b.not_(src, dst, tmp)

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

    def leer_img(idx, out):
        inflate.leer_dinamico(b, IMG_BASE, idx, out, ic('I_TMP'))

    def aplicar_inv(v, inv, flag, outv, tmp):
        """Si inv != 0 invierte la muestra v (255 - v) en su sitio."""
        risnonzero(inv, flag, tmp)

        def invierte():
            b.clear(outv)
            b.copy(C255, outv, SCRATCH)
            b.sub_cell(outv, v, tmp)
            b.clear(v)
            b.copy(outv, v, SCRATCH)

        b.if_(flag, invierte)

    def leer_comp(base, off, out):
        """Lee la muestra [base + off] de IMG_BASE en out."""
        t = IMG_T[29]
        b.clear(t)
        b.copy(base, t, SCRATCH)
        if off:
            b.add(t, off)
        leer_img(t, out)

    def emitir_pixel_imagen(k):
        """Calcula el color/opacidad del píxel actual para la ranura k."""
        T = IMG_T
        # ix = XCOL - SX0, iy = Y - SY0 (coordenadas dentro del rectángulo)
        b.clear(T[0])
        b.copy(XCOL, T[0], SCRATCH)
        b.sub_cell(T[0], slot(k, SX0), T[17])
        risnonzero(slot(k, SIMG_FLIPX), T[35], T[17])

        def flip_ix():
            A, Bc = T[17], T[18]
            b.clear(A)
            b.copy(slot(k, SW), A, SCRATCH)
            b.sub(A, 1)
            b.sub_cell(A, T[0], Bc)
            b.clear(T[0])
            b.copy(A, T[0], SCRATCH)

        b.if_(T[35], flip_ix)
        # SH = SY1 - SY0
        b.clear(T[19])
        b.copy(slot(k, SY1), T[19], SCRATCH)
        b.sub_cell(T[19], slot(k, SY0), T[17])
        b.clear(T[1])
        b.copy(Y, T[1], SCRATCH)
        b.sub_cell(T[1], slot(k, SY0), T[17])
        risnonzero(slot(k, SIMG_FLIPY), T[35], T[17])

        def flip_iy():
            A, Bc = T[17], T[18]
            b.clear(A)
            b.copy(T[19], A, SCRATCH)
            b.sub(A, 1)
            b.sub_cell(A, T[1], Bc)
            b.clear(T[1])
            b.copy(A, T[1], SCRATCH)

        b.if_(T[35], flip_iy)

        b.eq_char(slot(k, SIMG_FMT), 5, T[35], PLT0, PLT1)
        riszero(T[35], T[36], T[17])

        def rama_mask():
            # Extrae el bit (sx, sy) empaquetado MSB-first y pinta con el
            # color de relleno guardado en la ranura si bit == Decode.
            # sx = ((2*ix+1)*W) // (2*SW)
            b.clear(T[13])
            b.copy(T[0], T[13], SCRATCH)
            b.copy(T[0], T[13], SCRATCH)
            b.add(T[13], 1)
            rmul(T[13], slot(k, SIMG_W), T[14], T[17])
            b.clear(T[15])
            b.copy(slot(k, SW), T[15], SCRATCH)
            b.copy(slot(k, SW), T[15], SCRATCH)
            fx_div_floor(T[14], T[15], T[2])
            fx_lt(T[2], slot(k, SIMG_W), T[16])
            riszero(T[16], T[18], T[17])

            def clamp_sx():
                b.clear(T[2])
                b.copy(slot(k, SIMG_W), T[2], SCRATCH)
                b.sub(T[2], 1)

            b.if_(T[18], clamp_sx)
            # sy = ((2*iy+1)*H) // (2*SH)
            b.clear(T[13])
            b.copy(T[1], T[13], SCRATCH)
            b.copy(T[1], T[13], SCRATCH)
            b.add(T[13], 1)
            rmul(T[13], slot(k, SIMG_H), T[14], T[17])
            b.clear(T[15])
            b.copy(T[19], T[15], SCRATCH)
            b.copy(T[19], T[15], SCRATCH)
            fx_div_floor(T[14], T[15], T[3])
            fx_lt(T[3], slot(k, SIMG_H), T[16])
            riszero(T[16], T[18], T[17])

            def clamp_sy():
                b.clear(T[3])
                b.copy(slot(k, SIMG_H), T[3], SCRATCH)
                b.sub(T[3], 1)

            b.if_(T[18], clamp_sy)
            # rowbytes = (W + 7) // 8
            b.clear(T[20])
            b.copy(slot(k, SIMG_W), T[20], SCRATCH)
            b.add(T[20], 7)
            b.set(T[21], 8)
            fx_div_floor(T[20], T[21], T[22])
            # bytecol = sx // 8; bitpos = sx - bytecol*8
            fx_div_floor(T[2], T[21], T[24])
            rmul(T[24], T[21], T[23], T[17])
            b.clear(T[25])
            b.copy(T[2], T[25], SCRATCH)
            b.sub_cell(T[25], T[23], T[17])
            # idx = OFF + sy*rowbytes + bytecol
            rmul(T[3], T[22], T[27], T[17])
            b.clear(T[28])
            b.copy(T[27], T[28], SCRATCH)
            b.copy(T[24], T[28], SCRATCH)
            b.copy(slot(k, SIMG_OFF), T[28], SCRATCH)
            leer_img(T[28], T[29])
            # Divide bitpos veces por 2 (MSB-first: bit = (byte >> (7-pos))&1;
            # aquí pos se cuenta desde LSB, así que se resta a 7).
            b.clear(T[26])
            b.set(T[26], 7)
            b.sub_cell(T[26], T[25], T[17])
            b.set(T[21], 2)

            def div_loop():
                fx_div_floor(T[29], T[21], T[30])
                rc(T[29], T[30])
                b.sub(T[26], 1)

            b.while_(T[26], div_loop)
            fx_div_floor(T[29], T[21], T[30])
            rmul(T[30], T[21], T[31], T[17])
            b.clear(T[32])
            b.copy(T[29], T[32], SCRATCH)
            b.sub_cell(T[32], T[31], T[17])
            # cond = (bit == INV0): por defecto 0 pinta; [1 0] invierte.
            req(T[32], slot(k, SIMG_INV0), T[33], T[17], T[18])

            def pinta_mask():
                b.clear(slot(k, SR))
                b.copy(slot(k, SIMG_R), slot(k, SR), SCRATCH)
                b.clear(slot(k, SG))
                b.copy(slot(k, SIMG_G), slot(k, SG), SCRATCH)
                b.clear(slot(k, SB))
                b.copy(slot(k, SIMG_B), slot(k, SB), SCRATCH)
                for j in range(k + 1):
                    b.clear(BITS + j)
                b.set(BITS + k + 1, 1)
                marcar_cov(k)

            b.if_(T[33], pinta_mask)

        def rama_color():
            risnonzero(slot(k, SIMG_ISBOX), T[35], T[17])

            def caja_axis(coord, Wc, OWc, out_l, out_r):
                rmul(coord, Wc, T[27], T[17])
                fx_div_floor(T[27], OWc, out_l)
                b.clear(T[13])
                b.copy(coord, T[13], SCRATCH)
                b.add(T[13], 1)
                rmul(T[13], Wc, T[27], T[17])
                fx_div_floor(T[27], OWc, out_r)
                fx_lt(out_l, out_r, T[16])
                riszero(T[16], T[18], T[17])

                def pon_min():
                    b.clear(out_r)
                    b.copy(out_l, out_r, SCRATCH)
                    b.add(out_r, 1)

                b.if_(T[18], pon_min)

            def nearest_axis(coord, Wc, OWc, out_l, out_r):
                b.clear(T[13])
                b.copy(coord, T[13], SCRATCH)
                b.copy(coord, T[13], SCRATCH)
                b.add(T[13], 1)
                rmul(T[13], Wc, T[27], T[17])
                b.clear(T[14])
                b.copy(OWc, T[14], SCRATCH)
                b.copy(OWc, T[14], SCRATCH)
                fx_div_floor(T[27], T[14], out_l)
                fx_lt(out_l, Wc, T[16])
                riszero(T[16], T[18], T[17])

                def clamp():
                    b.clear(out_l)
                    b.copy(Wc, out_l, SCRATCH)
                    b.sub(out_l, 1)

                b.if_(T[18], clamp)
                b.clear(out_r)
                b.copy(out_l, out_r, SCRATCH)
                b.add(out_r, 1)

            def caja():
                caja_axis(T[0], slot(k, SIMG_W), slot(k, SW), T[2], T[3])
                caja_axis(T[1], slot(k, SIMG_H), T[19], T[4], T[5])

            def nearest():
                nearest_axis(T[0], slot(k, SIMG_W), slot(k, SW), T[2], T[3])
                nearest_axis(T[1], slot(k, SIMG_H), T[19], T[4], T[5])

            riszero(T[35], T[36], T[17])
            b.if_(T[35], caja)
            b.if_(T[36], nearest)
            for c in (T[8], T[9], T[10], T[11]):
                b.clear(c)
            b.clear(T[6])
            b.copy(T[4], T[6], SCRATCH)
            b.clear(T[25])
            b.copy(T[5], T[25], SCRATCH)
            b.sub_cell(T[25], T[4], T[17])

            def cuerpo_fila():
                b.clear(T[7])
                b.copy(T[2], T[7], SCRATCH)
                b.clear(T[26])
                b.copy(T[3], T[26], SCRATCH)
                b.sub_cell(T[26], T[2], T[17])

                def cuerpo_muestra():
                    # base = OFF + ((sy*W) + sx) * NCOMP
                    rmul(T[6], slot(k, SIMG_W), T[27], T[17])
                    b.copy(T[7], T[27], SCRATCH)
                    rmul(T[27], slot(k, SIMG_NCOMP), T[28], T[17])
                    b.copy(slot(k, SIMG_OFF), T[28], SCRATCH)
                    fmt_cell = slot(k, SIMG_FMT)
                    # Gris
                    b.eq_char(fmt_cell, 1, T[34], PLT0, PLT1)

                    def gris():
                        leer_comp(T[28], 0, T[12])
                        aplicar_inv(T[12], slot(k, SIMG_INV0),
                                    T[15], T[16], T[17])
                        b.copy(T[12], T[8], SCRATCH)
                        b.copy(T[12], T[9], SCRATCH)
                        b.copy(T[12], T[10], SCRATCH)
                        b.add(T[11], 1)

                    b.if_(T[34], gris)
                    # RGB
                    b.eq_char(fmt_cell, 2, T[34], PLT0, PLT1)

                    def rgb():
                        leer_comp(T[28], 0, T[12])
                        leer_comp(T[28], 1, T[13])
                        leer_comp(T[28], 2, T[14])
                        aplicar_inv(T[12], slot(k, SIMG_INV0),
                                    T[15], T[16], T[17])
                        aplicar_inv(T[13], slot(k, SIMG_INV1),
                                    T[15], T[16], T[17])
                        aplicar_inv(T[14], slot(k, SIMG_INV2),
                                    T[15], T[16], T[17])
                        b.copy(T[12], T[8], SCRATCH)
                        b.copy(T[13], T[9], SCRATCH)
                        b.copy(T[14], T[10], SCRATCH)
                        b.add(T[11], 1)

                    b.if_(T[34], rgb)
                    # CMYK
                    b.eq_char(fmt_cell, 3, T[34], PLT0, PLT1)

                    def cmyk():
                        leer_comp(T[28], 0, T[12])
                        leer_comp(T[28], 1, T[13])
                        leer_comp(T[28], 2, T[14])
                        leer_comp(T[28], 3, T[15])
                        aplicar_inv(T[12], slot(k, SIMG_INV0),
                                    T[16], T[17], T[18])
                        aplicar_inv(T[13], slot(k, SIMG_INV1),
                                    T[16], T[17], T[18])
                        aplicar_inv(T[14], slot(k, SIMG_INV2),
                                    T[16], T[17], T[18])
                        aplicar_inv(T[15], slot(k, SIMG_INV3),
                                    T[16], T[17], T[18])
                        # r = ((255-c)*(255-k)+127)//255 por canal
                        b.clear(T[29])
                        b.copy(C255, T[29], SCRATCH)
                        b.sub_cell(T[29], T[12], T[18])
                        b.clear(T[30])
                        b.copy(C255, T[30], SCRATCH)
                        b.sub_cell(T[30], T[15], T[18])
                        rmul(T[29], T[30], T[22], T[18])
                        b.add(T[22], 127)
                        fx_div_floor(T[22], C255, T[19])
                        b.clear(T[29])
                        b.copy(C255, T[29], SCRATCH)
                        b.sub_cell(T[29], T[13], T[18])
                        rmul(T[29], T[30], T[22], T[18])
                        b.add(T[22], 127)
                        fx_div_floor(T[22], C255, T[20])
                        b.clear(T[29])
                        b.copy(C255, T[29], SCRATCH)
                        b.sub_cell(T[29], T[14], T[18])
                        rmul(T[29], T[30], T[22], T[18])
                        b.add(T[22], 127)
                        fx_div_floor(T[22], C255, T[21])
                        b.copy(T[19], T[8], SCRATCH)
                        b.copy(T[20], T[9], SCRATCH)
                        b.copy(T[21], T[10], SCRATCH)
                        b.add(T[11], 1)

                    b.if_(T[34], cmyk)
                    # Indexed RGB
                    b.eq_char(fmt_cell, 4, T[34], PLT0, PLT1)

                    def indexed():
                        leer_comp(T[28], 0, T[12])
                        aplicar_inv(T[12], slot(k, SIMG_INV0),
                                    T[13], T[17], T[18])
                        fx_lt(slot(k, SIMG_HIVAL), T[12], T[14])
                        b.if_(T[14], lambda: rc(T[12],
                                                 slot(k, SIMG_HIVAL)))
                        b.set(T[15], 3)
                        rmul(T[12], T[15], T[14], T[18])
                        b.clear(T[15])
                        b.copy(slot(k, SIMG_PAL), T[15], SCRATCH)
                        b.copy(T[14], T[15], SCRATCH)
                        leer_comp(T[15], 0, T[16])
                        leer_comp(T[15], 1, T[17])
                        leer_comp(T[15], 2, T[18])
                        b.copy(T[16], T[8], SCRATCH)
                        b.copy(T[17], T[9], SCRATCH)
                        b.copy(T[18], T[10], SCRATCH)
                        b.add(T[11], 1)

                    b.if_(T[34], indexed)

                    b.add(T[7], 1)
                    b.sub(T[26], 1)

                b.while_(T[26], cuerpo_muestra)
                b.add(T[6], 1)
                b.sub(T[25], 1)

            b.while_(T[25], cuerpo_fila)
            # Media box separable: cada salida es suma // cuentas (los pesos
            # fraccionarios de imagenes.py se aproximan por media de muestras
            # cubiertas; el número de muestras por píxel de salida es constante
            # salvo en bordes no divisibles, donde se promedia lo cubierto).
            fx_div_floor(T[8], T[11], slot(k, SR))
            fx_div_floor(T[9], T[11], slot(k, SG))
            fx_div_floor(T[10], T[11], slot(k, SB))
            for j in range(k + 1):
                b.clear(BITS + j)
            b.set(BITS + k + 1, 1)
            marcar_cov(k)

        b.if_(T[35], rama_mask)
        b.if_(T[36], rama_color)

    def rt_leer_clave_entero(clave, dest, defecto):
        """Lee una clave entera del diccionario de imagen en I_OFF."""
        pars.poner(dest, defecto)
        pars.scan_key('I_OFF', clave, b'stream', 'I_POS', 'I_FOUND')

        def hay():
            pars.saltar_ws('I_POS')
            pars.leer_entero('I_POS', dest, 'I_F1', decimales=False)

        b.if_(ic('I_FOUND'), hay)

    def rt_probar_colorspace_nombre(code):
        """Prueba nombres de ColorSpace con I_START apuntando tras la barra."""
        for palabra, cod in ((b'DeviceGray', 1), (b'G', 1),
                             (b'DeviceRGB', 2), (b'RGB', 2),
                             (b'DeviceCMYK', 3), (b'CMYK', 3)):
            if cod != code:
                continue
            # cada alias se prueba solo si I_F3 (encontrado) es 0
        # (la emisión real se hace en rt_match_palabra para no duplicar)

    def rt_match_palabra(palabras, code_dest, valor, found_cell):
        """Prueba alias en orden; el primero que casa fija valor y found."""
        T = IMG_T
        for palabra in palabras:
            fnf = T[39]
            riszero(found_cell, fnf, T[38])

            def prueba(palabra=palabra):
                pars.copiar('I_START', 'I_POS')
                pars.consumir_palabra('I_POS', palabra, 'I_F1')

                def acierta():
                    pars.poner(code_dest, valor)
                    b.set(found_cell, 1)

                b.if_(ic('I_F1'), acierta)

            b.if_(fnf, prueba)

    def rt_parsear_colorspace():
        T = IMG_T
        pars.poner('I_CS', 0)
        pars.poner('I_PALPOS', 0)
        pars.poner('I_PALTYPE', 0)
        pars.poner('I_HIVAL', 0)
        pars.scan_key('I_OFF', b'/ColorSpace', b'stream', 'I_POS', 'I_FOUND')

        def hay():
            pars.saltar_ws('I_POS')
            pars.leer_pdf('I_POS', 'I_C')
            b.eq_char(ic('I_C'), 47, T[20], PLT0, PLT1)
            riszero(T[20], T[21], T[17])

            def rama_nombre():
                b.add(ic('I_POS'), 1)
                pars.copiar('I_POS', 'I_START')
                pars.poner('I_F1', 0)
                # OJO: consumir_palabra usa I_F1 como salida; usamos I_F2
                # como bandera de encontrado.
                pars.poner('I_F2', 0)
                for palabras, valor in (((b'DeviceGray', b'G'), 1),
                                         ((b'DeviceRGB', b'RGB'), 2),
                                         ((b'DeviceCMYK', b'CMYK'), 3)):
                    for palabra in palabras:
                        fnf = T[39]
                        riszero(ic('I_F2'), fnf, T[38])

                        def prueba(palabra=palabra, valor=valor):
                            pars.copiar('I_START', 'I_POS')
                            pars.consumir_palabra('I_POS', palabra,
                                                  'I_F1')

                            def acierta():
                                pars.poner('I_CS', valor)
                                pars.poner('I_F2', 1)

                            b.if_(ic('I_F1'), acierta)

                        b.if_(fnf, prueba)

            def rama_arreglo():
                b.add(ic('I_POS'), 1)
                pars.saltar_ws('I_POS')
                pars.leer_pdf('I_POS', 'I_C')
                b.eq_char(ic('I_C'), 47, T[22], PLT0, PLT1)

                def barra_indexed():
                    b.add(ic('I_POS'), 1)
                    pars.copiar('I_POS', 'I_START')
                    pars.poner('I_F2', 0)
                    for palabra in (b'Indexed', b'I'):
                        fnf = T[39]
                        riszero(ic('I_F2'), fnf, T[38])

                        def prueba(palabra=palabra):
                            pars.copiar('I_START', 'I_POS')
                            pars.consumir_palabra('I_POS', palabra,
                                                  'I_F1')

                            def acierta():
                                pars.poner('I_CS', 4)
                                pars.poner('I_F2', 1)

                            b.if_(ic('I_F1'), acierta)

                        b.if_(fnf, prueba)
                    # base DeviceRGB (o RGB): único espacio base soportado
                    pars.saltar_ws('I_POS')
                    pars.leer_pdf('I_POS', 'I_C')
                    b.eq_char(ic('I_C'), 47, T[22], PLT0, PLT1)
                    pars.copiar('I_POS', 'I_START')

                    def base_rgb():
                        b.add(ic('I_POS'), 1)
                        pars.copiar('I_POS', 'I_START')
                        pars.poner('I_F3', 0)
                        for palabra in (b'DeviceRGB', b'RGB'):
                            fnf = T[39]
                            riszero(ic('I_F3'), fnf, T[38])

                            def prueba(palabra=palabra):
                                pars.copiar('I_START', 'I_POS')
                                pars.consumir_palabra('I_POS', palabra,
                                                      'I_F1')

                                def acierta():
                                    pars.poner('I_F3', 1)

                                b.if_(ic('I_F1'), acierta)

                            b.if_(fnf, prueba)
                        # si la base no es RGB -> CS=0
                        riszero(ic('I_F3'), T[3], T[2])
                        b.if_(T[3], lambda: pars.poner('I_CS', 0))

                    b.if_(T[22], base_rgb)
                    # hival
                    pars.saltar_ws('I_POS')
                    pars.leer_entero('I_POS', 'I_HIVAL', 'I_F1',
                                     decimales=False)
                    # lookup directo: <hex...> o (literal...)
                    pars.saltar_ws('I_POS')
                    pars.leer_pdf('I_POS', 'I_C')
                    b.eq_char(ic('I_C'), 60, T[22], PLT0, PLT1)

                    def lookup_hex():
                        pars.poner('I_PALTYPE', 1)
                        pars.copiar('I_POS', 'I_PALPOS')

                    b.if_(T[22], lookup_hex)
                    b.eq_char(ic('I_C'), 40, T[22], PLT0, PLT1)

                    def lookup_lit():
                        pars.poner('I_PALTYPE', 2)
                        pars.copiar('I_POS', 'I_PALPOS')

                    b.if_(T[22], lookup_lit)
                    # si no hay lookup directo, invalida Indexed
                    b.eq_char(ic('I_PALTYPE'), 0, T[22], PLT0, PLT1)
                    b.if_(T[22], lambda: pars.poner('I_CS', 0))

                b.if_(T[22], barra_indexed)

            b.if_(T[20], rama_nombre)
            b.if_(T[21], rama_arreglo)

        b.if_(ic('I_FOUND'), hay)

    def rt_parsear_decode():
        T = IMG_T
        for i in range(4):
            pars.poner('I_INV%d' % i, 0)
        pars.scan_key('I_OFF', b'/Decode', b'stream', 'I_POS', 'I_FOUND')

        def hay():
            pars.saltar_ws('I_POS')
            pars.leer_pdf('I_POS', 'I_C')
            b.eq_char(ic('I_C'), 91, T[20], PLT0, PLT1)

            def corchete():
                b.add(ic('I_POS'), 1)
                pars.poner('I_F3', 0)  # parar cuando se vea ']'
                for i in range(4):
                    fcont = T[22]
                    riszero(ic('I_F3'), fcont, T[21])

                    def par(i=i):
                        pars.saltar_ws('I_POS')
                        pars.leer_pdf('I_POS', 'I_C')
                        b.eq_char(ic('I_C'), 93, T[23], PLT0, PLT1)

                        def cierra():
                            pars.poner('I_F3', 1)

                        b.if_(T[23], cierra)
                        fno = T[24]
                        riszero(ic('I_F3'), fno, T[21])

                        def lee_pair():
                            pars.leer_entero('I_POS', 'I_ACC', 'I_F1',
                                             decimales=False)
                            pars.saltar_ws('I_POS')
                            pars.leer_entero('I_POS', 'I_VAL', 'I_F1',
                                             decimales=False)
                            b.eq_char(ic('I_ACC'), 1, T[25], PLT0, PLT1)
                            b.eq_char(ic('I_VAL'), 0, T[26], PLT0, PLT1)
                            b.and_(T[25], T[26], T[27], T[17])
                            b.if_(T[27], lambda: pars.poner(
                                'I_INV%d' % i, 1))

                        b.if_(fno, lee_pair)
                        # si el token no era ']' pero leer_entero falló,
                        # paramos para no dar vueltas
                        # (los /Decode válidos traen números).

                    b.if_(fcont, par)

            b.if_(T[20], corchete)

        b.if_(ic('I_FOUND'), hay)

    def rt_parsear_ccitt_parms():
        """Lee /DecodeParms de CCITTFaxDecode en runtime (ver
        _emitir_parseo_ccitt)."""
        _emitir_parseo_ccitt(b, pars, ic, IMG_T, PLT0, PLT1)

    def rt_parsear_filtro():
        T = IMG_T
        pars.poner('I_FILT', 0)
        pars.poner('I_F5', 0)  # 1 = cadena/predictor/varios -> pipeline
        pars.scan_key('I_OFF', b'/Filter', b'stream', 'I_POS', 'I_FOUND')

        def hay():
            pars.poner('I_FILT', 6)
            pars.saltar_ws('I_POS')
            pars.leer_pdf('I_POS', 'I_C')
            b.eq_char(ic('I_C'), 91, T[20], PLT0, PLT1)

            def array():
                b.add(ic('I_POS'), 1)
                pars.poner('I_F5', 2)
                pars.saltar_ws('I_POS')
                pars.leer_pdf('I_POS', 'I_C')

            b.if_(T[20], array)
            b.eq_char(ic('I_C'), 47, T[20], PLT0, PLT1)

            def barra():
                b.add(ic('I_POS'), 1)
                pars.copiar('I_POS', 'I_START')
                pars.poner('I_F2', 0)
                for palabras, valor in (
                        ((b'FlateDecode', b'Fl'), 1),
                        ((b'ASCIIHexDecode', b'AHx'), 2),
                        ((b'ASCII85Decode', b'A85'), 3),
                        ((b'RunLengthDecode', b'RL'), 4),
                        ((b'LZWDecode', b'LZW'), 5),
                        ((b'CCITTFaxDecode', b'CCF'), 7),
                        ((b'DCTDecode', b'DCT'), 8)):
                    for palabra in palabras:
                        fnf = T[39]
                        riszero(ic('I_F2'), fnf, T[38])

                        def prueba(palabra=palabra, valor=valor):
                            pars.copiar('I_START', 'I_POS')
                            pars.consumir_palabra('I_POS', palabra,
                                                  'I_F1')

                            def acierta():
                                pars.poner('I_FILT', valor)
                                pars.poner('I_F2', 1)

                            b.if_(ic('I_F1'), acierta)

                        b.if_(fnf, prueba)

            b.if_(T[20], barra)
            # Filtro desconocido (JPX/etc): pipeline genérico (o se
            # omite limpiamente si el pipeline tampoco puede con él).
            b.eq_char(ic('I_FILT'), 6, T[20], PLT0, PLT1)
            b.if_(T[20], lambda: pars.poner('I_F5', 1))
            # ASCII85/LZW (escalares o no) no tienen ruta nativa de imagen:
            # se enrutan al pipeline generico (cap 8192 B) en vez de omitir.
            b.eq_char(ic('I_FILT'), 3, T[20], PLT0, PLT1)
            b.if_(T[20], lambda: pars.poner('I_F5', 1))
            b.eq_char(ic('I_FILT'), 5, T[20], PLT0, PLT1)
            b.if_(T[20], lambda: pars.poner('I_F5', 1))
            # Array con un unico filtro nativo: degradar I_F5 a 0 para no
            # tratarlo como pipeline generico (rechazaria imagenes grandes).
            b.eq_char(ic('I_F5'), 2, T[22], PLT0, PLT1)

            def revisa_array():
                pars.saltar_ws('I_POS')
                pars.leer_pdf('I_POS', 'I_C')
                b.eq_char(ic('I_C'), 93, T[20], PLT0, PLT1)

                def unico():
                    pars.poner('I_F5', 0)

                b.if_(T[20], unico)
                b.eq_char(ic('I_F5'), 2, T[21], PLT0, PLT1)

                def varios():
                    pars.poner('I_F5', 1)

                b.if_(T[21], varios)

            b.if_(T[22], revisa_array)

        b.if_(ic('I_FOUND'), hay)
        # DecodeParms / Predictor: si hay DecodeParms se usa el pipeline
        # genérico (predictores TIFF/PNG, cadenas y arrays).
        pars.poner('I_PRED', 1)
        pars.scan_key('I_OFF', b'/DecodeParms', b'stream', 'I_PDPOS',
                      'I_FOUND')

        def hay_dp():
            # CCITTFaxDecode lleva sus propios parámetros (/K /Columns /Rows
            # /BlackIs1...) y tiene ruta dedicada en rt_procesar_imagen: no
            # debe caer en el pipeline genérico (cap 8192) por tener
            # /DecodeParms.  El resto de filtros sí van al pipeline cuando
            # hay /DecodeParms (predictores, etc.).
            b.eq_char(ic('I_FILT'), 7, T[20], PLT0, PLT1)
            b.eq_char(ic('I_FILT'), 8, T[22], PLT0, PLT1)
            b.or_(T[20], T[22], T[23], T[17])
            riszero(T[23], T[21], T[17])   # T21=1 si NO es CCITT ni DCT

            def marca_f5():
                pars.poner('I_F5', 1)

            b.if_(T[21], marca_f5)
            pars.scan_key('I_PDPOS', b'/Predictor', b'>>', 'I_POS',
                          'I_F1')

            def hay_pred():
                pars.saltar_ws('I_POS')
                pars.leer_entero('I_POS', 'I_PRED', 'I_F1',
                                 decimales=False)

            b.if_(ic('I_F1'), hay_pred)

        b.if_(ic('I_FOUND'), hay_dp)

    def rt_leer_datos_stream():
        """Deja I_DPOS en el primer byte del stream de la imagen en I_OFF."""
        pars.poner('I_OK', 0)
        pars.scan_key('I_OFF', b'stream', b'endobj', 'I_POS', 'I_FOUND')

        def hay():
            pars.copiar('I_POS', 'I_DPOS')
            pars.leer_pdf('I_DPOS', 'I_C')
            b.eq_char(ic('I_C'), 13, IMG_T[20], PLT0, PLT1)

            def cr():
                b.add(ic('I_DPOS'), 1)
                pars.leer_pdf('I_DPOS', 'I_C')
                b.eq_char(ic('I_C'), 10, IMG_T[21], PLT0, PLT1)
                b.if_(IMG_T[21], lambda: b.add(ic('I_DPOS'), 1))

            b.if_(IMG_T[20], cr)
            b.eq_char(ic('I_C'), 10, IMG_T[22], PLT0, PLT1)

            def lf():
                b.add(ic('I_DPOS'), 1)

            # ojo: si era CRLF ya se consumió el LF en cr(); sólo LF solo
            def lf_solo():
                b.add(ic('I_DPOS'), 1)

            b.if_(IMG_T[22], lf)
            pars.poner('I_OK', 1)

        b.if_(ic('I_FOUND'), hay)

    def rt_decodificar_asciihex(off_cell, total_cell):
        """ASCIIHexDecode -> IMG[off..off+total)."""
        T = IMG_T
        # estado local en celdas de estado del parser
        pars.copiar('I_DPOS', 'I_POS')
        # fin = DPOS + LEN
        pars.copiar('I_DPOS', 'I_END')
        b.copy(ic('I_LEN'), ic('I_END'), SCRATCH)
        pars.menor('LEN', 'I_END', 'LIM1')
        def clamp_end_a():
            pars.copiar('LEN', 'I_END')
        pars.si('LIM1', clamp_end_a)
        pars.poner('I_CNT', 0)
        pars.poner('I_HI', 0)
        pars.poner('I_NIB', 0)
        b.set(ic('I_LOOP'), 1)

        def paso():
            # if CNT >= total -> stop
            fx_lt(ic('I_CNT'), total_cell, T[16])
            riszero(T[16], T[18], T[17])
            b.if_(T[18], lambda: b.clear(ic('I_LOOP')))
            # if POS >= END -> stop
            fx_lt(ic('I_POS'), ic('I_END'), T[16])
            riszero(T[16], T[18], T[17])
            b.if_(T[18], lambda: b.clear(ic('I_LOOP')))
            # lee byte (sin avanzar aún)
            pars.leer_pdf('I_POS', 'I_C')
            b.add(ic('I_POS'), 1)
            # hex val: '0'..'9' / 'A'..'F' / 'a'..'f' -> I_ACC; si no, fin
            b.clear(ic('I_ACC'))
            # '0'<=c<=9: c-48
            fx_lt(ic('I_C'), T[36], T[16])
            b.set(T[36], 48)
            fx_lt(T[36], ic('I_C'), T[16])
            rnot01(T[16], T[18], T[17])
            # (comprobación simple 48..57, 65..70, 97..102)
            f_dig = T[33]
            risnonzero(ic('I_C'), f_dig, T[17])  # provisional
            # Conversión con umbrales:
            # si c==62 ('>') parar
            b.eq_char(ic('I_C'), 62, T[20], PLT0, PLT1)

            def fin():
                b.clear(ic('I_LOOP'))

            b.if_(T[20], fin)
            b.set(T[34], 0)
            # rango digitos
            b.set(T[36], 47)
            fx_lt(T[36], ic('I_C'), T[16])   # 47 < c
            b.set(T[37], 58)
            fx_lt(ic('I_C'), T[37], T[20])   # c < 58
            b.and_(T[16], T[20], T[21], T[17])
            b.set(T[37], 48)

            def dig():
                b.clear(ic('I_ACC'))
                b.copy(ic('I_C'), ic('I_ACC'), SCRATCH)
                b.sub_cell(ic('I_ACC'), T[37], T[17])
                b.set(T[34], 1)

            b.if_(T[21], dig)
            # A-F
            b.set(T[36], 64)
            fx_lt(T[36], ic('I_C'), T[16])
            b.set(T[37], 71)
            fx_lt(ic('I_C'), T[37], T[20])
            b.and_(T[16], T[20], T[21], T[17])

            def may():
                b.clear(ic('I_ACC'))
                b.copy(ic('I_C'), ic('I_ACC'), SCRATCH)
                b.sub_cell(ic('I_ACC'), T[36], T[17])
                # -55 = -(64+...)? estamos restando 64; restar 55: c-55
                # = (c-64) -? c-64 = (c-55)-9 -> restamos 9 más no;
                # corregimos sumando 9 no sirve con sign; restar 55 directo
                b.clear(ic('I_ACC'))
                b.copy(ic('I_C'), ic('I_ACC'), SCRATCH)
                b.set(T[37], 55)
                b.sub_cell(ic('I_ACC'), T[37], T[17])
                b.set(T[34], 1)

            b.if_(T[21], may)
            # a-f
            b.set(T[36], 96)
            fx_lt(T[36], ic('I_C'), T[16])
            b.set(T[37], 103)
            fx_lt(ic('I_C'), T[37], T[20])
            b.and_(T[16], T[20], T[21], T[17])

            def min():
                b.clear(ic('I_ACC'))
                b.copy(ic('I_C'), ic('I_ACC'), SCRATCH)
                b.set(T[37], 87)
                b.sub_cell(ic('I_ACC'), T[37], T[17])
                b.set(T[34], 1)

            b.if_(T[21], min)
            # whitespace: ignorar; si no hex ni blanco -> parar
            b.eq_char(ic('I_C'), 32, T[20], PLT0, PLT1)
            f_ws = T[22]
            riszero(T[20], T[23], T[17])
            # T23 = 1 si no espacio; comprobamos otros blancos simples
            b.eq_char(ic('I_C'), 10, T[20], PLT0, PLT1)
            b.or_(T[23], T[20], T[24], T[17])
            rc(T[23], T[24])
            b.eq_char(ic('I_C'), 13, T[20], PLT0, PLT1)
            b.or_(T[23], T[20], T[24], T[17])
            rc(T[23], T[24])
            riszero(T[23], T[24], T[17])  # T24 = 1 si blanco
            # si T34==0 y T24==0 -> parar
            riszero(T[34], T[25], T[17])
            rnot01(T[24], T[26], T[17])
            b.and_(T[25], T[26], T[27], T[17])
            b.if_(T[27], lambda: b.clear(ic('I_LOOP')))
            # si es hex (T34==1): alternar nibble
            def hex_ok():
                # si HI==0 guardar NIB y HI=1; si no escribir byte
                b.eq_char(ic('I_HI'), 0, T[20], PLT0, PLT1)

                def primero():
                    pars.copiar('I_ACC', 'I_NIB')
                    pars.poner('I_HI', 1)

                b.if_(T[20], primero)
                fno = T[22]
                risnonzero(ic('I_HI'), fno, T[17])

                def segundo():
                    # byte = NIB*16 + ACC
                    b.set(T[36], 16)
                    rmul(ic('I_NIB'), T[36], T[28], T[17])
                    b.copy(ic('I_ACC'), T[28], SCRATCH)
                    # idx = off + CNT
                    b.clear(T[30])
                    b.copy(off_cell, T[30], SCRATCH)
                    b.copy(ic('I_CNT'), T[30], SCRATCH)
                    inflate.escribir_dinamico(b, IMG_BASE, T[30], T[28],
                                              ic('I_TMP'))
                    b.add(ic('I_CNT'), 1)
                    pars.poner('I_HI', 0)

                b.if_(fno, segundo)

            b.if_(T[34], hex_ok)

        b.while_(ic('I_LOOP'), paso)
        # nibble impar pendiente: se completa con 0
        b.eq_char(ic('I_HI'), 1, T[20], PLT0, PLT1)
        fx_lt(ic('I_CNT'), total_cell, T[16])
        b.and_(T[20], T[16], T[21], T[17])

        def impar():
            b.set(T[36], 16)
            rmul(ic('I_NIB'), T[36], T[28], T[17])
            b.clear(T[30])
            b.copy(off_cell, T[30], SCRATCH)
            b.copy(ic('I_CNT'), T[30], SCRATCH)
            inflate.escribir_dinamico(b, IMG_BASE, T[30], T[28],
                                      ic('I_TMP'))
            b.add(ic('I_CNT'), 1)

        b.if_(T[21], impar)

    def rt_decodificar_runlength(off_cell, total_cell):
        T = IMG_T
        pars.copiar('I_DPOS', 'I_POS')
        pars.copiar('I_DPOS', 'I_END')
        b.copy(ic('I_LEN'), ic('I_END'), SCRATCH)
        pars.menor('LEN', 'I_END', 'LIM1')
        def clamp_end_r():
            pars.copiar('LEN', 'I_END')
        pars.si('LIM1', clamp_end_r)
        pars.poner('I_CNT', 0)
        b.set(ic('I_LOOP'), 1)

        def paso():
            fx_lt(ic('I_CNT'), total_cell, T[16])
            riszero(T[16], T[18], T[17])
            b.if_(T[18], lambda: b.clear(ic('I_LOOP')))
            fx_lt(ic('I_POS'), ic('I_END'), T[16])
            riszero(T[16], T[18], T[17])
            b.if_(T[18], lambda: b.clear(ic('I_LOOP')))
            pars.leer_pdf('I_POS', 'I_C')
            b.add(ic('I_POS'), 1)
            # c == 128 -> EOD
            b.eq_char(ic('I_C'), 128, T[20], PLT0, PLT1)
            b.if_(T[20], lambda: b.clear(ic('I_LOOP')))
            # c <= 127 -> literales c+1
            fx_lt(ic('I_C'), T[36], T[16])
            b.set(T[36], 128)
            fx_lt(ic('I_C'), T[36], T[16])

            def literales():
                pars.copiar('I_C', 'I_RUN')
                b.add(ic('I_RUN'), 1)
                loop_lit()

            b.if_(T[16], literales)
            fno = T[22]
            riszero(T[16], fno, T[17]) if False else None
            # no hay else directo: calculamos c>=129 con comparación
            # (fx_lt 128 < c)
            b.set(T[36], 128)
            fx_lt(T[36], ic('I_C'), T[16])

            def repetidos():
                # Fin de stream antes del byte a repetir: no leer fuera.
                fx_lt(ic('I_POS'), ic('I_END'), T[16])
                risnonzero(T[16], T[19], T[17])

                def haz():
                    pars.leer_pdf('I_POS', 'I_VAL')
                    b.add(ic('I_POS'), 1)
                    b.set(T[36], 257)
                    b.clear(ic('I_RUN'))
                    b.copy(T[36], ic('I_RUN'), SCRATCH)
                    b.sub_cell(ic('I_RUN'), ic('I_C'), T[17])
                    # escribir I_VAL I_RUN veces, sin pasar de I_TOT
                    def rep():
                        fx_lt(ic('I_CNT'), total_cell, T[16])
                        risnonzero(T[16], T[19], T[17])

                        def escribe():
                            b.clear(T[30])
                            b.copy(off_cell, T[30], SCRATCH)
                            b.copy(ic('I_CNT'), T[30], SCRATCH)
                            inflate.escribir_dinamico(b, IMG_BASE, T[30],
                                                      ic('I_VAL'), ic('I_TMP'))
                            b.add(ic('I_CNT'), 1)
                            b.sub(ic('I_RUN'), 1)

                        b.if_(T[19], escribe)
                        riszero(T[16], T[18], T[17])
                        b.if_(T[18], lambda: b.clear(ic('I_RUN')))

                    b.while_(ic('I_RUN'), rep)

                b.if_(T[19], haz)

            b.if_(T[16], repetidos)

        def loop_lit():
            # emite I_RUN literales leyendo del PDF
            def rep():
                fx_lt(ic('I_CNT'), total_cell, T[16])
                riszero(T[16], T[18], T[17])
                b.if_(T[18], lambda: b.clear(ic('I_RUN')))
                fx_lt(ic('I_POS'), ic('I_END'), T[16])
                riszero(T[16], T[18], T[17])
                b.if_(T[18], lambda: b.clear(ic('I_RUN')))
                pars.leer_pdf('I_POS', 'I_VAL')
                b.add(ic('I_POS'), 1)
                b.clear(T[30])
                b.copy(off_cell, T[30], SCRATCH)
                b.copy(ic('I_CNT'), T[30], SCRATCH)
                inflate.escribir_dinamico(b, IMG_BASE, T[30], ic('I_VAL'),
                                          ic('I_TMP'))
                b.add(ic('I_CNT'), 1)
                b.sub(ic('I_RUN'), 1)

            b.while_(ic('I_RUN'), rep)

        b.while_(ic('I_LOOP'), paso)

    def rt_hexval(c_in, out_val, ok_cell, flag):
        """out_val = valor 0..15 de c_in si es hex; ok_cell = 1 si lo es."""
        b.clear(out_val)
        b.clear(ok_cell)
        for ch in '0123456789ABCDEFabcdef':
            val = int(ch, 16)
            b.eq_char(c_in, ord(ch), flag, PLT0, PLT1)

            def fija(val=val):
                b.clear(out_val)
                b.add(out_val, val)
                b.set(ok_cell, 1)

            b.if_(flag, fija)

    def rt_saltar_blancos_pdf():
        """Avanza I_POS sobre blancos PDF; deja el primer no-blanco en I_C."""
        T = IMG_T
        b.set(ic('I_LOOP'), 1)

        def una():
            fx_lt(ic('I_POS'), pars.c['LEN'], T[24])

            def dentro():
                pars.leer_pdf('I_POS', 'I_C')
                b.set(ic('I_LOOP'), 0)
                for wv in (32, 10, 13, 9, 12):
                    b.eq_char(ic('I_C'), wv, T[20], PLT0, PLT1)

                    def blanco():
                        b.add(ic('I_POS'), 1)
                        b.set(ic('I_LOOP'), 1)

                    b.if_(T[20], blanco)

            def fuera():
                b.clear(ic('I_C'))
                b.clear(ic('I_LOOP'))

            risnonzero(T[24], T[25], T[17])
            b.if_(T[25], dentro)
            riszero(T[24], T[18], T[17])
            b.if_(T[18], fuera)
        b.while_(ic('I_LOOP'), una)

    def rt_parsear_paleta():
        """Expande la cadena lookup Indexed a RGB en IMG[cursor..]."""
        T = IMG_T
        b.copy(ic('I_HIVAL'), T[34], SCRATCH)
        b.add(T[34], 1)
        b.set(T[35], 3)
        rmul(T[34], T[35], T[33], T[17])
        b.set(T[36], IMG_PAL_MAX)
        fx_lt(T[36], T[33], T[16])
        b.if_(T[16], lambda: rc(T[33], T[36]))
        b.clear(ic('I_RUN'))
        b.copy(T[33], ic('I_RUN'), SCRATCH)
        pars.poner('I_CNT', 0)
        pars.copiar('I_PALPOS', 'I_POS')
        b.add(ic('I_POS'), 1)
        b.eq_char(ic('I_PALTYPE'), 1, T[20], PLT0, PLT1)

        def hexa():
            def paso():
                fx_lt(ic('I_POS'), pars.c['LEN'], T[24])
                risnonzero(T[24], T[25], T[17])

                def escribe_par():
                    rt_saltar_blancos_pdf()
                    rt_hexval(ic('I_C'), ic('I_NIB'), T[21], T[20])
                    b.add(ic('I_POS'), 1)
                    fx_lt(ic('I_POS'), pars.c['LEN'], T[24])
                    risnonzero(T[24], T[25], T[17])

                    def escribe_byte():
                        rt_saltar_blancos_pdf()
                        rt_hexval(ic('I_C'), ic('I_VAL'), T[21], T[20])
                        b.add(ic('I_POS'), 1)
                        b.set(T[36], 16)
                        rmul(ic('I_NIB'), T[36], T[28], T[17])
                        b.copy(ic('I_VAL'), T[28], SCRATCH)
                        b.clear(T[30])
                        b.copy(ic('I_CURSOR'), T[30], SCRATCH)
                        b.copy(ic('I_CNT'), T[30], SCRATCH)
                        inflate.escribir_dinamico(b, IMG_BASE, T[30], T[28],
                                                  ic('I_TMP'))
                        b.add(ic('I_CNT'), 1)
                        b.sub(ic('I_RUN'), 1)

                    b.if_(T[25], escribe_byte)
                    riszero(T[24], T[18], T[17])
                    b.if_(T[18], lambda: b.clear(ic('I_RUN')))

                b.if_(T[25], escribe_par)
                riszero(T[24], T[18], T[17])
                b.if_(T[18], lambda: b.clear(ic('I_RUN')))

            b.while_(ic('I_RUN'), paso)

        def literal():
            def paso():
                fx_lt(ic('I_POS'), pars.c['LEN'], T[24])
                risnonzero(T[24], T[25], T[17])

                def lee_uno():
                    pars.leer_pdf('I_POS', 'I_C')
                    b.add(ic('I_POS'), 1)
                    b.clear(T[30])
                    b.copy(ic('I_CURSOR'), T[30], SCRATCH)
                    b.copy(ic('I_CNT'), T[30], SCRATCH)
                    inflate.escribir_dinamico(b, IMG_BASE, T[30], ic('I_C'),
                                              ic('I_TMP'))
                    b.add(ic('I_CNT'), 1)
                    b.sub(ic('I_RUN'), 1)

                b.if_(T[25], lee_uno)
                riszero(T[24], T[18], T[17])
                b.if_(T[18], lambda: b.clear(ic('I_RUN')))

            b.while_(ic('I_RUN'), paso)

        b.if_(T[20], hexa)
        b.eq_char(ic('I_PALTYPE'), 2, T[20], PLT0, PLT1)
        b.if_(T[20], literal)

    def calcular_caja_unidad():
        """Transforma el rectángulo unidad por la CTM a PX0..PY1."""
        # prepare_rect lee la geometria de las tiras decimales D_OP[3..0]
        # (x, y, w, h); el rectangulo unidad de la imagen es 0 0 1 1.
        for c in (N0, N1, N2, N3, FN0, FN1, FN2, FN3,
                  SN0, SN1, SN2, SN3):
            b.clear(c)
        b.set(N0, 1)
        b.set(N1, 1)
        for _i in range(4):
            dcero(D_OP[_i])
        digitos.poner(b, D_OP[1], 1, d=D_D, f=D_F)
        digitos.poner(b, D_OP[0], 1, d=D_D, f=D_F)
        apply_rect()

    def guardar_slot_imagen(caja_lista=False):
        """Añade la imagen ya decodificada como ranura SKIND=3."""
        T = IMG_T
        # rectángulo unidad transformado por la CTM -> PX0..PY1
        if not caja_lista:
            calcular_caja_unidad()
        fx_lt(PX0, PX1, T[20])
        fx_lt(PY0, PY1, T[21])
        b.and_(T[20], T[21], T[22], T[17])
        fx_lt(NFORMAS, C16, T[23])
        b.and_(T[22], T[23], T[24], T[17])

        def guarda():
            # T[20..23] = sx0, sw, sy0, sy1
            b.clear(T[20])
            b.copy(PX0, T[20], SCRATCH)
            b.clear(T[21])
            b.copy(PX1, T[21], SCRATCH)
            b.sub_cell(T[21], T[20], T[17])
            b.clear(T[22])
            b.copy(Hpx, T[22], SCRATCH)
            b.sub_cell(T[22], PY1, T[17])
            b.clear(T[23])
            b.copy(Hpx, T[23], SCRATCH)
            b.sub_cell(T[23], PY0, T[17])
            # isbox = not mask and (SW < W or SH < H)
            b.clear(T[25])
            b.eq_char(ic('I_CS'), 5, T[26], PLT0, PLT1)
            riszero(T[26], T[27], T[17])  # color si no máscara

            def calcula_box():
                fx_lt(T[21], ic('I_W'), T[28])
                b.clear(T[29])
                b.copy(T[23], T[29], SCRATCH)
                b.sub_cell(T[29], T[22], T[17])
                fx_lt(T[29], ic('I_H'), T[30])
                b.or_(T[28], T[30], T[25], T[17])

            b.if_(T[27], calcula_box)
            for k in range(K):
                fk = T[31]
                b.eq_char(NFORMAS, k, fk, PLT0, PLT1)

                def copiar(k=k):
                    def pon(off, src):
                        b.clear(slot(k, off))
                        b.copy(src, slot(k, off), SCRATCH)
                    pon(SX0, T[20])
                    pon(SW, T[21])
                    pon(SY0, T[22])
                    pon(SY1, T[23])
                    pon(SIMG_FMT, ic('I_CS'))
                    pon(SIMG_W, ic('I_W'))
                    pon(SIMG_H, ic('I_H'))
                    pon(SIMG_OFF, ic('I_OFFCUR'))
                    pon(SIMG_NCOMP, ic('I_NCOMP'))
                    pon(SIMG_ISBOX, T[25])
                    pon(SIMG_FLIPX, CTM_A_S)
                    pon(SIMG_FLIPY, CTM_D_S)
                    pon(SIMG_HIVAL, ic('I_HIVAL'))
                    pon(SIMG_PAL, ic('I_CURSOR'))
                    pon(SIMG_R, CR)
                    pon(SIMG_G, CG)
                    pon(SIMG_B, CB)
                    pon(SIMG_INV0, ic('I_INV0'))
                    pon(SIMG_INV1, ic('I_INV1'))
                    pon(SIMG_INV2, ic('I_INV2'))
                    pon(SIMG_INV3, ic('I_INV3'))
                    b.clear(slot(k, SR))
                    b.copy(CR, slot(k, SR), SCRATCH)
                    b.clear(slot(k, SG))
                    b.copy(CG, slot(k, SG), SCRATCH)
                    b.clear(slot(k, SB))
                    b.copy(CB, slot(k, SB), SCRATCH)
                    b.clear(slot(k, WLEFT))
                    b.clear(slot(k, WREM))
                    b.clear(slot(k, WAY))
                    b.set(slot(k, SKIND), 3)
                    b.clear(slot(k, SPREF))
                    b.set(slot(k, S_ES_IMG), 1)
                    for dst_c, src_c in (
                            (SK_CLIPX0, CLIP_X0), (SK_CLIPY0, CLIP_Y0),
                            (SK_CLIPX1, CLIP_X1), (SK_CLIPY1, CLIP_Y1),
                            (SK_CLIP_NIVEL, CP_NIVEL),
                            (SK_ALFA, CA_FILL), (SK_BLEND, BLEND_ID),
                            (SK_SMASK, SMASK_ID), (SK_SMASK_VAL, SMASK_VAL),
                                     (SK_GRUPO, GRP_CUR),
                                     (SK_GRUPO_PROF, GRP_PROF)):
                        b.clear(slot(k, dst_c))
                        b.copy(src_c, slot(k, dst_c), SCRATCH)

                b.if_(fk, copiar)
            b.add(NFORMAS, 1)

        b.if_(T[24], guarda)

    def rt_procesar_imagen():
        """Decodifica el objeto de imagen en I_OFF y lo añade como ranura."""
        T = IMG_T
        pars.poner('I_W', 0)
        pars.poner('I_H', 0)
        pars.poner('I_BPC', 8)
        pars.poner('I_MASK', 0)
        pars.poner('I_CS', 0)
        pars.poner('I_NCOMP', 1)
        pars.poner('I_PALPOS', 0)
        pars.poner('I_PALTYPE', 0)
        pars.poner('I_PALOFF', 0)
        pars.poner('I_HIVAL', 0)
        pars.poner('I_PRED', 1)
        pars.poner('I_LEN', 0)
        pars.poner('I_STREAM', 0)
        pars.poner('I_FVALID', 0)
        pars.scan_key('I_OFF', b'/Subtype', b'stream', 'I_POS', 'I_FOUND')

        def hay_sub():
            pars.saltar_ws('I_POS')
            pars.leer_pdf('I_POS', 'I_C')
            b.eq_char(ic('I_C'), 47, T[20], PLT0, PLT1)

            def barra():
                b.add(ic('I_POS'), 1)
                pars.consumir_palabra('I_POS', b'Image', 'I_F1')

                def ok():
                    pars.poner('I_FVALID', 1)

                b.if_(ic('I_F1'), ok)

            b.if_(T[20], barra)

        b.if_(ic('I_FOUND'), hay_sub)
        risnonzero(ic('I_FVALID'), T[35], T[17])

        def con_valid():
            b.set(ic('I_LOOP'), 1)
            cuerpo = []
            # lectura de claves
            rt_leer_clave_entero(b'/Width', 'I_W', 0)
            rt_leer_clave_entero(b'/Height', 'I_H', 0)
            rt_leer_clave_entero(b'/BitsPerComponent', 'I_BPC', 8)
            rt_leer_clave_entero(b'/Length', 'I_LEN', 0)
            pars.scan_key('I_OFF', b'/ImageMask', b'stream', 'I_POS',
                          'I_FOUND')

            def hay_mask():
                pars.saltar_ws('I_POS')
                pars.leer_pdf('I_POS', 'I_C')
                b.eq_char(ic('I_C'), 116, T[20], PLT0, PLT1)
                b.if_(T[20], lambda: pars.poner('I_MASK', 1))

            b.if_(ic('I_FOUND'), hay_mask)
            rt_parsear_filtro()
            rt_parsear_decode()
            # colorspace sólo si no es ImageMask
            risnonzero(ic('I_MASK'), T[20], T[17])
            riszero(T[20], T[21], T[17])
            b.if_(T[21], rt_parsear_colorspace)
            # validaciones (sin salida temprana: I_LOOP se apaga)
            b.eq_char(ic('I_W'), 0, T[20], PLT0, PLT1)
            b.if_(T[20], lambda: b.clear(ic('I_LOOP')))
            b.eq_char(ic('I_H'), 0, T[20], PLT0, PLT1)
            b.if_(T[20], lambda: b.clear(ic('I_LOOP')))
            b.set(T[21], 0)
            for fv in (0, 1, 2, 4, 7, 8):
                b.eq_char(ic('I_FILT'), fv, T[20], PLT0, PLT1)
                b.or_(T[21], T[20], T[22], T[17])
                rc(T[21], T[22])
            b.eq_char(ic('I_PRED'), 1, T[20], PLT0, PLT1)
            b.and_(T[21], T[20], T[22], T[17])
            # La ruta genérica (I_F5!=0: DecodeParms, cadenas, filtros
            # no nativos como JPX) también pasa la validación; si el
            # pipeline no puede, se omite la imagen sin romper la página.
            risnonzero(ic('I_F5'), T[20], T[17])
            b.or_(T[20], T[22], T[23], T[17])
            riszero(T[23], T[24], T[17])
            b.if_(T[24], lambda: b.clear(ic('I_LOOP')))
            # NCOMP
            b.set(T[24], 1)
            b.eq_char(ic('I_CS'), 2, T[20], PLT0, PLT1)
            b.if_(T[20], lambda: b.set(T[24], 3))
            b.eq_char(ic('I_CS'), 3, T[20], PLT0, PLT1)
            b.if_(T[20], lambda: b.set(T[24], 4))
            risnonzero(ic('I_MASK'), T[20], T[17])

            def como_mask():
                pars.poner('I_CS', 5)
                b.set(T[24], 1)

            b.if_(T[20], como_mask)
            b.eq_char(ic('I_CS'), 0, T[20], PLT0, PLT1)
            b.if_(T[20], lambda: b.clear(ic('I_LOOP')))
            b.clear(ic('I_NCOMP'))
            b.copy(T[24], ic('I_NCOMP'), SCRATCH)
            # Cupo para imagenes pequenas: total < disponible.  Si no cabe
            # (o alguna dimension supera el cupo sin multiplicar), se marca
            # I_STREAM=1 y se decodifica en streaming con reescalado.
            b.clear(T[24])
            b.set(T[25], IMG_MAX)
            b.copy(T[25], T[24], SCRATCH)
            b.sub_cell(T[24], ic('I_CURSOR'), T[17])
            # T30 = 1 si la imagen no cabe en IMG_BASE (va a streaming).
            b.clear(T[30])
            b.eq_char(ic('I_CS'), 4, T[20], PLT0, PLT1)

            def cupo_indexed():
                b.set(T[25], IMG_PAL_MAX)
                fx_lt(T[24], T[25], T[20])
                def sin_paleta():
                    b.clear(ic('I_LOOP'))
                    b.set(T[30], 1)
                b.if_(T[20], sin_paleta)
                b.sub(T[24], IMG_PAL_MAX)

            b.if_(T[20], cupo_indexed)
            risnonzero(ic('I_MASK'), T[20], T[17])
            riszero(T[20], T[21], T[17])

            def total_mask():
                b.clear(T[22])
                b.copy(ic('I_W'), T[22], SCRATCH)
                b.add(T[22], 7)
                b.set(T[23], 8)
                fx_div_floor(T[22], T[23], T[25])
                b.clear(ic('I_ROW'))
                b.copy(T[25], ic('I_ROW'), SCRATCH)
                rmul(T[25], ic('I_H'), T[26], T[17])
                b.clear(ic('I_TOT'))
                b.copy(T[26], ic('I_TOT'), SCRATCH)

            def total_color():
                rmul(ic('I_W'), ic('I_H'), T[22], T[17])
                rmul(T[22], ic('I_NCOMP'), T[23], T[17])
                b.clear(ic('I_TOT'))
                b.copy(T[23], ic('I_TOT'), SCRATCH)

            def decide_grande():
                # dimension > disponible -> no hace falta multiplicar
                fx_lt(T[24], ic('I_W'), T[20])
                b.if_(T[20], lambda: b.set(T[30], 1))
                fx_lt(T[24], ic('I_H'), T[20])
                b.if_(T[20], lambda: b.set(T[30], 1))
                def mide():
                    risnonzero(ic('I_MASK'), T[20], T[17])
                    riszero(T[20], T[21], T[17])
                    b.if_(T[20], total_mask)
                    b.if_(T[21], total_color)
                    fx_lt(ic('I_TOT'), T[24], T[25])
                    riszero(T[25], T[26], T[17])
                    b.if_(T[26], lambda: b.set(T[30], 1))
                riszero(T[30], T[20], T[17])
                b.if_(T[20], mide)

            decide_grande()
            # Streaming: solo filtros nativos y sin cadena rara; CCITT de
            # imagen normal (no mascara) sigue sin ruta streaming.
            risnonzero(T[30], T[20], T[17])
            risnonzero(ic('I_F5'), T[21], T[17])
            b.and_(T[20], T[21], T[22], T[17])
            b.if_(T[22], lambda: b.clear(ic('I_LOOP')))
            b.eq_char(ic('I_FILT'), 7, T[21], PLT0, PLT1)
            riszero(ic('I_MASK'), T[22], T[17])
            b.and_(T[21], T[22], T[23], T[17])
            b.and_(T[20], T[23], T[24], T[17])
            b.if_(T[24], lambda: b.clear(ic('I_LOOP')))
            # BPC: pequenas exigen 8 (o 1 en mascara); grandes 1/2/4/8
            # (mascara: 1).
            def bpc_grande():
                risnonzero(ic('I_MASK'), T[20], T[17])
                def mask_ok():
                    b.eq_char(ic('I_BPC'), 1, T[21], PLT0, PLT1)
                    riszero(T[21], T[22], T[17])
                    b.if_(T[22], lambda: b.clear(ic('I_LOOP')))
                b.if_(T[20], mask_ok)
                riszero(ic('I_MASK'), T[20], T[17])
                def color_ok():
                    b.set(T[21], 0)
                    for bv in (1, 2, 4, 8):
                        b.eq_char(ic('I_BPC'), bv, T[22], PLT0, PLT1)
                        b.or_(T[21], T[22], T[23], T[17])
                        rc(T[21], T[23])
                    riszero(T[21], T[22], T[17])
                    b.if_(T[22], lambda: b.clear(ic('I_LOOP')))
                b.if_(T[20], color_ok)
            def bpc_pequena():
                risnonzero(ic('I_MASK'), T[20], T[17])
                riszero(T[20], T[21], T[17])
                b.eq_char(ic('I_BPC'), 8, T[22], PLT0, PLT1)
                def valida():
                    riszero(T[22], T[23], T[17])
                    b.if_(T[23], lambda: b.clear(ic('I_LOOP')))
                b.if_(T[21], valida)
            risnonzero(T[30], T[20], T[17])
            b.if_(T[20], bpc_grande)
            riszero(T[30], T[20], T[17])
            b.if_(T[20], bpc_pequena)
            risnonzero(T[30], T[20], T[17])
            b.if_(T[20], lambda: pars.poner('I_STREAM', 1))
            # gate final
            risnonzero(ic('I_LOOP'), T[39], T[17])

            def restante():
                b.clear(ic('I_OFFCUR'))
                b.copy(ic('I_CURSOR'), ic('I_OFFCUR'), SCRATCH)
                b.eq_char(ic('I_CS'), 4, T[20], PLT0, PLT1)

                def off_indexed():
                    b.add(ic('I_OFFCUR'), IMG_PAL_MAX)
                    rt_parsear_paleta()

                b.if_(T[20], off_indexed)
                pars.scan_key('I_OFF', b'stream', b'endobj', 'I_POS',
                              'I_FOUND')

                def hay_stream():
                    pars.copiar('I_POS', 'I_DPOS')
                    pars.leer_pdf('I_DPOS', 'I_C')
                    b.eq_char(ic('I_C'), 13, T[20], PLT0, PLT1)

                    def cr():
                        b.add(ic('I_DPOS'), 1)
                        pars.leer_pdf('I_DPOS', 'I_C')
                        b.eq_char(ic('I_C'), 10, T[21], PLT0, PLT1)
                        b.if_(T[21], lambda: b.add(ic('I_DPOS'), 1))

                    b.if_(T[20], cr)
                    b.eq_char(ic('I_C'), 10, T[22], PLT0, PLT1)
                    b.if_(T[22], lambda: b.add(ic('I_DPOS'), 1))
                    pars.poner('I_ERR', 0)
                    # Imagen grande: decodificacion streaming + reescalado
                    # directo al rectangulo destino de la pagina.
                    def rama_stream():
                        calcular_caja_unidad()
                        _stream = _irts.EmisorStream(
                            b, pars, ic, IMG_T, PLT0, PLT1, fx_lt,
                            riszero, risnonzero,
                            lambda: guardar_slot_imagen(caja_lista=True),
                            lambda: _emitir_parseo_ccitt(
                                b, pars, ic, IMG_T, PLT0, PLT1))
                        _stream.emitir(PX0, PX1, PY0, PY1)
                    risnonzero(ic('I_STREAM'), T[20], T[17])
                    b.if_(T[20], rama_stream)
                    # El resto del decodificador solo corre para imagenes
                    # que caben en IMG_MAX (I_STREAM == 0).
                    riszero(ic('I_STREAM'), T[34], T[17])

                    def resto_imagen_normal():
                        def ruta_generica():
                            # Decodifica con el pipeline de pdfparse (cadena de
                            # filtros + /DecodeParms con predictores TIFF/PNG,
                            # ASCII85/LZW/Flate/RunLength/ASCIIHex) sobre los
                            # buffers FILT_* (cap 8192 B) y copia las muestras a
                            # IMG_BASE.  Si no cabe o el filtro no es de esta
                            # ruta (p. ej. DCT) la imagen se omite.
                            # Longitud de entrada acotada al final del PDF.
                            pars.copiar('I_DPOS', 'I_END')
                            b.copy(ic('I_LEN'), ic('I_END'), SCRATCH)
                            pars.menor('LEN', 'I_END', 'LIM1')

                            def clamp_end_g():
                                pars.copiar('LEN', 'I_END')

                            pars.si('LIM1', clamp_end_g)
                            fx_lt(ic('I_DPOS'), ic('I_END'), T[16])
                            pars.copiar('I_END', 'I_LEN')

                            def resta_g():
                                b.sub_cell(ic('I_LEN'), ic('I_DPOS'), T[17])

                            def cero_g():
                                pars.poner('I_LEN', 0)

                            riszero(T[16], T[18], T[17])
                            b.if_(T[16], resta_g)
                            b.if_(T[18], cero_g)
                            pars.emitir_pipeline('I_OFF', 'I_DPOS', 'I_LEN')

                            def pipe_ok():
                                pars.igual_celdas('FT_CLEN', 'I_TOT', 'I_EQ')

                                def copia_ok():
                                    pars.poner('I_CNT', 0)
                                    b.clear(ic('I_RUN'))
                                    b.copy(ic('I_TOT'), ic('I_RUN'), SCRATCH)

                                    def paso():
                                        fx_lt(ic('I_CNT'), ic('I_TOT'), T[16])
                                        risnonzero(T[16], T[19], T[17])

                                        def escribe():
                                            pars._flat_leer(
                                                FILT_SRC, 'I_CNT', 'I_VAL')
                                            b.clear(T[30])
                                            b.copy(ic('I_OFFCUR'), T[30],
                                                   SCRATCH)
                                            b.copy(ic('I_CNT'), T[30], SCRATCH)
                                            inflate.escribir_dinamico(
                                                b, IMG_BASE, T[30],
                                                ic('I_VAL'), ic('I_TMP'))
                                            b.add(ic('I_CNT'), 1)

                                        b.if_(T[19], escribe)
                                        riszero(T[16], T[18], T[17])
                                        b.if_(T[18],
                                              lambda: b.clear(ic('I_RUN')))

                                    b.while_(ic('I_RUN'), paso)
                                    pars.poner('I_ERR', 1)

                                b.if_(ic('I_EQ'), copia_ok)

                            b.if_(pars.c['FT_OK'], pipe_ok)

                        risnonzero(ic('I_F5'), T[34], T[17])
                        b.if_(T[34], ruta_generica)
                        # La ruta generica no debe caer en los filtros nativos
                        # (I_EQ=0); conserva I_ERR=1 que dejo copia_ok.
                        b.clear(ic('I_EQ'))
                        riszero(ic('I_F5'), T[34], T[17])

                        def prepara_nativo():
                            b.clear(ic('I_EQ'))
                            b.copy(T[34], ic('I_EQ'), SCRATCH)
                            b.clear(ic('I_ERR'))
                            b.copy(T[34], ic('I_ERR'), SCRATCH)

                        b.if_(T[34], prepara_nativo)
                        b.eq_char(ic('I_FILT'), 1, T[20], PLT0, PLT1)
                        b.and_(T[20], ic('I_EQ'), T[21], T[17])

                        def filtro_flate():
                            # Límites: entrada = bytes restantes del PDF; salida
                            # = muestras que caben (I_TOT <= IMG_MAX).
                            pars.poner('LIM1', 0)
                            fx_lt(ic('I_DPOS'), pars.c['LEN'], pars.c['LIM1'])
                            def hay_resto():
                                pars.copiar('LEN', 'LIM1')
                                pars.restar('LIM1', 'I_DPOS')
                            pars.si('LIM1', hay_resto)
                            def prepara_fuente():
                                def en_rango():
                                    # La ventana BFRANG deja el stream en
                                    # PDF_BASE[RS_POS..RG_LEN).  Se decodifica
                                    # desde RS_POS y se acota la entrada a lo
                                    # realmente cargado en la ventana.
                                    pars._preparar_lectura_rango('I_DPOS')
                                    pars.copiar('RS_POS', 'I_CCKVAL')
                                    pars.copiar('RG_LEN', 'LIM2')
                                    pars.restar('LIM2', 'RS_POS')
                                    pars.menor('LIM2', 'LIM1', 'I_F1')
                                    def clamp():
                                        pars.copiar('LIM2', 'LIM1')
                                    pars.si('I_F1', clamp)
                                def clasico():
                                    pars.copiar('I_DPOS', 'I_CCKVAL')
                                if pars.rango is None:
                                    clasico()
                                else:
                                    pars._si_addr(pars.rango, en_rango)
                                    pars._si_cero_addr(pars.rango, clasico)
                            prepara_fuente()
                            inflate.emitir_inflate(
                                b, PDF_BASE, ic('I_LEN'), IMG_BASE,
                                ic('I_OUTLEN'), INFLATE_WORK,
                                src_off=ic('I_CCKVAL'),
                                dst_off=ic('I_OFFCUR'),
                                src_resta=True,
                                limite_entrada=pars.c['LIM1'],
                                limite_salida=ic('I_TOT'))

                        b.if_(T[21], filtro_flate)
                        b.eq_char(ic('I_FILT'), 2, T[20], PLT0, PLT1)
                        b.and_(T[20], ic('I_EQ'), T[21], T[17])

                        def filtro_asciihex():
                            rt_decodificar_asciihex(ic('I_OFFCUR'), ic('I_TOT'))

                        b.if_(T[21], filtro_asciihex)
                        b.eq_char(ic('I_FILT'), 4, T[20], PLT0, PLT1)
                        b.and_(T[20], ic('I_EQ'), T[21], T[17])

                        def filtro_runlength():
                            rt_decodificar_runlength(ic('I_OFFCUR'),
                                                     ic('I_TOT'))

                        b.if_(T[21], filtro_runlength)
                        b.eq_char(ic('I_FILT'), 0, T[20], PLT0, PLT1)
                        b.and_(T[20], ic('I_EQ'), T[21], T[17])

                        def copia_directa():
                            # Fin de stream = min(DPOS + /Length, LEN): nunca leer
                            # bytes del PDF fuera del cupo aunque /Length mienta.
                            pars.copiar('I_DPOS', 'I_END')
                            b.copy(ic('I_LEN'), ic('I_END'), SCRATCH)
                            pars.menor('LEN', 'I_END', 'LIM1')

                            def clamp_end_d():
                                pars.copiar('LEN', 'I_END')
                            pars.si('LIM1', clamp_end_d)
                            pars.copiar('I_DPOS', 'I_POS')
                            b.clear(ic('I_RUN'))
                            b.copy(ic('I_TOT'), ic('I_RUN'), SCRATCH)

                            def paso():
                                fx_lt(ic('I_POS'), ic('I_END'), T[16])
                                risnonzero(T[16], T[19], T[17])

                                def escribe():
                                    pars.leer_pdf('I_POS', 'I_VAL')
                                    b.add(ic('I_POS'), 1)
                                    b.clear(T[30])
                                    b.copy(ic('I_OFFCUR'), T[30], SCRATCH)
                                    b.clear(T[31])
                                    b.copy(ic('I_TOT'), T[31], SCRATCH)
                                    b.sub_cell(T[31], ic('I_RUN'), T[17])
                                    b.copy(T[31], T[30], SCRATCH)
                                    inflate.escribir_dinamico(
                                        b, IMG_BASE, T[30], ic('I_VAL'), ic('I_TMP'))
                                    b.sub(ic('I_RUN'), 1)

                                b.if_(T[19], escribe)
                                riszero(T[16], T[18], T[17])
                                b.if_(T[18], lambda: b.clear(ic('I_RUN')))

                            b.while_(ic('I_RUN'), paso)

                        b.if_(T[21], copia_directa)

                        def filtro_ccitt():
                            _emitir_filtro_ccitt_imagen(
                                b, pars, ic, IMG_T, PLT0, PLT1, fx_lt,
                                riszero, risnonzero)

                        b.eq_char(ic('I_FILT'), 7, T[20], PLT0, PLT1)
                        b.and_(T[20], ic('I_EQ'), T[21], T[17])
                        b.if_(T[21], filtro_ccitt)

                        def filtro_dct():
                            _emitir_filtro_dct_imagen(
                                b, pars, ic, IMG_T, PLT0, PLT1, fx_lt,
                                riszero, risnonzero)

                        b.eq_char(ic('I_FILT'), 8, T[20], PLT0, PLT1)
                        b.and_(T[20], ic('I_EQ'), T[21], T[17])
                        b.if_(T[21], filtro_dct)
                        risnonzero(ic('I_ERR'), T[20], T[17])

                        def guarda_final():
                            guardar_slot_imagen()
                            b.eq_char(ic('I_CS'), 4, T[20], PLT0, PLT1)
                            b.if_(T[20], lambda: b.add(ic('I_CURSOR'),
                                                       IMG_PAL_MAX))
                            b.copy(ic('I_TOT'), ic('I_CURSOR'), SCRATCH)

                        b.if_(T[20], guarda_final)
                    b.if_(T[34], resto_imagen_normal)

                b.if_(ic('I_FOUND'), hay_stream)

            b.if_(T[39], restante)

        b.if_(T[35], con_valid)

    def ejecutar_do_imagen():
        T = IMG_T
        pars.scan_key('PAGEOFF', b'/XObject', b'endobj', 'I_XPOS', 'I_FOUND')

        def hay_xobj():
            pars.saltar_ws('I_XPOS')
            pars.leer_pdf('I_XPOS', 'I_C')
            b.eq_char(ic('I_C'), 60, T[20], PLT0, PLT1)

            def abre():
                b.add(ic('I_XPOS'), 1)
                pars.leer_pdf('I_XPOS', 'I_C')
                b.eq_char(ic('I_C'), 60, T[21], PLT0, PLT1)
                b.if_(T[21], lambda: b.add(ic('I_XPOS'), 1))
                b.set(ic('I_LOOP'), 1)

                def casado():
                    pars.saltar_ws('I_XPOS')
                    pars.parsear_ref('I_XPOS', 'I_REF', 'I_REFOK')

                    def ref_ok():
                        pars.buscar_off('I_REF', 'I_OFF', 'I_OK')

                        def off_ok():
                            rt_procesar_imagen()

                        b.if_(ic('I_OK'), off_ok)

                    b.if_(ic('I_REFOK'), ref_ok)
                    b.clear(ic('I_LOOP'))

                def no_casa():
                    pars.saltar_ws('I_XPOS')
                    pars.parsear_ref('I_XPOS', 'I_REF', 'I_F1')

                def lee_entrada():
                    b.add(ic('I_XPOS'), 1)
                    pars.poner('I_RH', 0)
                    pars.poner('I_RL', 0)
                    b.set(ic('I_F4'), 1)

                    def letra():
                        pars.leer_pdf('I_XPOS', 'I_C')
                        b.set(ic('I_F3'), 0)
                        for dv in (32, 10, 13, 9, 12, 62, 60, 47, 91, 93,
                                   40, 41, 37, 123, 125):
                            b.eq_char(ic('I_C'), dv, T[24], PLT0, PLT1)
                            b.if_(T[24],
                                  lambda: b.set(ic('I_F3'), 1))
                        fno = T[25]
                        riszero(ic('I_F3'), fno, T[17])

                        def no_delim():
                            b.set(T[26], 12)
                            fx_lt(ic('I_RL'), T[26], T[27])

                            def suma():
                                b.clear(T[28])
                                b.copy(ic('I_RL'), T[28], SCRATCH)
                                b.add(T[28], 1)
                                rmul(ic('I_C'), T[28], T[29], T[17])
                                b.copy(T[29], ic('I_RH'), SCRATCH)
                                b.add(ic('I_RL'), 1)

                            b.if_(T[27], suma)
                            b.add(ic('I_XPOS'), 1)

                        b.if_(fno, no_delim)
                        risnonzero(ic('I_F3'), T[30], T[17])

                        def para_delim():
                            b.clear(ic('I_F4'))

                        b.if_(T[30], para_delim)
                        b.set(T[26], 12)
                        fx_lt(ic('I_RL'), T[26], T[27])
                        riszero(T[27], T[30], T[17])

                        def para_largo():
                            b.clear(ic('I_F4'))

                        b.if_(T[30], para_largo)

                    b.while_(ic('I_F4'), letra)
                    req(ic('I_RH'), ic('I_NSH'), T[26], T[27], T[28])
                    req(ic('I_RL'), ic('I_NLEN'), T[29], T[27], T[28])
                    b.and_(T[26], T[29], T[30], T[17])
                    riszero(T[30], T[31], T[17])
                    b.if_(T[30], casado)
                    b.if_(T[31], no_casa)

                def vuelta():
                    pars.saltar_ws('I_XPOS')
                    pars.leer_pdf('I_XPOS', 'I_C')
                    b.eq_char(ic('I_C'), 62, T[20], PLT0, PLT1)

                    def fin():
                        b.clear(ic('I_LOOP'))

                    b.if_(T[20], fin)
                    b.eq_char(ic('I_C'), 47, T[21], PLT0, PLT1)
                    riszero(T[21], T[22], T[17])
                    b.if_(T[22], fin)
                    risnonzero(ic('I_LOOP'), T[23], T[17])
                    b.if_(T[23], lee_entrada)

                b.while_(ic('I_LOOP'), vuelta)

            b.if_(T[20], abre)

        b.if_(ic('I_FOUND'), hay_xobj)


    # ------------------------------------------------------------------
    # Imágenes inline BI ... ID ... EI en el lexer de contenido BF
    # (sublexer en inline_bf.py; celdas I_* existentes del parser)
    # ------------------------------------------------------------------
    import inline_bf as _inline_bf
    _manejador_inline = _inline_bf.crear_manejador_inline(
        b=b, C=C, IT=IMG_T, E1=E1, E2=E2, SCRATCH=SCRATCH, PREV=PREV,
        CMD=CMD, FWAIT=FWAIT, SWAIT=SWAIT, GWAIT=GWAIT,
        TX_BWAIT=TX_BWAIT, ic=ic, pars=pars,
        guardar_slot_imagen=guardar_slot_imagen,
        fx_lt=fx_lt, fx_div_floor=fx_div_floor, rmul=rmul,
        img_base=IMG_BASE, img_max=IMG_MAX)
    inline_step = _manejador_inline.inline_step
    inl_iniciar = _manejador_inline.iniciar
    INL_ST = _manejador_inline.INL_ST
    INL_WAS = _manejador_inline.INL_WAS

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
        texto_rt.mapear_codigo(TX_STR_BYTE)
        f_act = tmp('tnc_act')
        f_act_t = tmp('tnc_act_t')
        b.is_nonzero(FR_ACTIVA, f_act, f_act_t, SCRATCH)

        def rama_embebida():
            for i in range(8):
                b.set(P_ROWS[i], 0xFF)
            fuentes_rt.emitir_ancho_actual(TX_W0_S, TX_W0_M, TX_STR_BYTE)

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
        """Asegura (rcell,gcell,bcell) en la paleta; outcell = índice+1."""
        k = tmp('tnp_k')
        rem = tmp('tnp_rem')
        found = tmp('tnp_found')
        cond = tmp('tnp_cond')
        t1 = tmp('tnp_t1')
        t2 = tmp('tnp_t2')
        nf = tmp('tnp_nf')
        eqr = tmp('tnp_eqr')
        eqg = tmp('tnp_eqg')
        eqb = tmp('tnp_eqb')
        both = tmp('tnp_both')
        tq = tmp('tnp_tq')

        def leer_pal(base, kk, out_arena):
            b.clear(TXA_PK)
            b.copy(kk, TXA_PK, SCRATCH)
            texto.leer_celda(b, base, TXA_PK, out_arena, TXA_TMP)

        def var_eq(a, bv, out):
            t = tmp('tnp_ve_t')
            aux = tmp('tnp_ve_a')
            ff = tmp('tnp_ve_f')
            b.clear(t)
            b.copy(a, t, SCRATCH)
            b.sub_cell(t, bv, aux)
            b.is_zero(t, out, ff, SCRATCH)

        b.clear(k)
        b.clear(found)
        b.clear(rem)
        b.copy(TX_NCOL, rem, SCRATCH)

        def cuerpo_busqueda():
            leer_pal(PAL_R_LOG, k, TXA_PVR)
            var_eq(TXA_PVR, rcell, eqr)
            b.not_(found, nf, tq)
            b.and_(eqr, nf, both, tq)

            def prueba_g():
                leer_pal(PAL_G_LOG, k, TXA_PVG)
                var_eq(TXA_PVG, gcell, eqg)

                def prueba_b():
                    leer_pal(PAL_B_LOG, k, TXA_PVB)
                    var_eq(TXA_PVB, bcell, eqb)

                    def acierta():
                        b.set(found, 1)
                        b.clear(outcell)
                        b.copy(k, outcell, SCRATCH)
                        b.add(outcell, 1)

                    b.if_(eqb, acierta)
                b.if_(eqg, prueba_b)
            b.if_(both, prueba_g)
            b.add(k, 1)
            b.sub(rem, 1)

        b.while_(rem, cuerpo_busqueda)

        def insertar_real():
            hay = tmp('tnp_hay2')
            inv = tmp('tnp_inv2')
            slot = tmp('tnp_slot2')
            fx_lt(TX_NCOL, TX_CPAL, hay)
            b.not_(hay, inv, tq)
            b.clear(slot)

            def cabe():
                b.copy(k, slot, SCRATCH)
                b.add(TX_NCOL, 1)
                b.clear(outcell)
                b.copy(k, outcell, SCRATCH)
                b.add(outcell, 1)

            def llena():
                b.set(slot, PAL_MAX - 1)
                b.set(outcell, PAL_MAX)

            b.if_(hay, cabe)
            b.if_(inv, llena)

            def escribe(base, val_cell):
                b.clear(TXA_IDX)
                b.copy(slot, TXA_IDX, SCRATCH)
                b.clear(TXA_VAL)
                b.copy(val_cell, TXA_VAL, SCRATCH)
                texto.escribir_celda(b, base, TXA_IDX, TXA_VAL, TXA_TMP)

            escribe(PAL_R_LOG, rcell)
            escribe(PAL_G_LOG, gcell)
            escribe(PAL_B_LOG, bcell)

        invf = tmp('tnp_invf')
        b.not_(found, invf, tq)
        b.if_(invf, insertar_real)

    # ------------------------------------------------------------------
    # Remates (J), guiones (d) y alpha de trazo.  Los numeros del array de
    # guiones se capturan durante el parseo en tiras decimales d=16,f=12.
    # ------------------------------------------------------------------
    def _dash_zero(flagcell, cell):
        b.clear(DA_TMP1)
        b.clear(flagcell)
        b.is_zero(cell, flagcell, DA_TMP1, SCRATCH)

    def _dash_nz(flagcell, cell):
        b.clear(DA_TMP1)
        b.clear(flagcell)
        b.is_nonzero(cell, flagcell, DA_TMP1, SCRATCH)

    def _dash_limpiar_raw():
        for off in range(DA_SPAN):
            b.clear(DA_RAW + off)

    def dash_iniciar_array():
        b.set(DA_EN, 1)
        b.clear(DA_OPEN)
        b.clear(DA_PAR)
        b.clear(DA_FRACD)
        b.clear(GX_DASH_N)
        b.clear(GX_DASH_REAL)
        for strip in (DA_RAW, DA_ON, DA_TOTAL, DA_T1, DA_T2, DA_T3, DA_T4):
            for off in range(DA_SPAN):
                b.clear(strip + off)
        for off in range(96):
            b.clear(DA_WORK + off)

    def dash_cerrar_array():
        b.clear(DA_EN)
        b.clear(DA_OPEN)
        b.clear(DA_FRACD)

    def dash_punto_decimal():
        _dash_nz(DA_TMP0, DA_EN)
        def activo():
            _dash_zero(DA_TMP2, DA_OPEN)
            def abre():
                _dash_limpiar_raw()
                b.clear(DA_FRACD)
                b.set(DA_OPEN, 1)
            b.if_(DA_TMP2, abre)
        b.if_(DA_TMP0, activo)

    def dash_minus_reset():
        _dash_nz(DA_TMP0, DA_EN)
        def activo():
            b.clear(DA_OPEN)
            b.clear(DA_FRACD)
            _dash_limpiar_raw()
        b.if_(DA_TMP0, activo)

    def dash_captura_digito():
        _dash_nz(DA_TMP0, DA_EN)
        def activo():
            _dash_zero(DA_TMP2, DA_OPEN)
            def abre():
                _dash_limpiar_raw()
                b.clear(DA_FRACD)
                b.set(DA_OPEN, 1)
            b.if_(DA_TMP2, abre)
            _dash_zero(DA_TMP2, FRAC)
            def entero():
                digitos.acumular_digito_entero(b, DA_RAW, D, DA_WORK,
                                               d=DA_D, f=0)
            b.if_(DA_TMP2, entero)
            _dash_nz(DA_TMP2, FRAC)
            def fraccion():
                for k in range(12):
                    b.clear(DA_TMP3)
                    b.clear(DA_TMP1)
                    b.eq_char(DA_FRACD, k, DA_TMP0, DA_TMP1, DA_TMP2)
                    def anade(k=k):
                        b.add(DA_FRACD, 1)
                        digitos.acumular_digito_entero(b, DA_RAW, D,
                                                       DA_WORK,
                                                       d=DA_D, f=0)
                    b.if_(DA_TMP0, anade)
            b.if_(DA_TMP2, fraccion)
        b.if_(DA_TMP0, activo)

    def dash_termina_num():
        _dash_nz(DA_TMP0, DA_EN)
        def activo():
            _dash_nz(DA_TMP2, DA_OPEN)
            def termina():
                for n in range(13):
                    b.clear(DA_TMP0)
                    b.clear(DA_TMP1)
                    b.clear(DA_TMP3)
                    b.eq_char(DA_FRACD, n, DA_TMP0, DA_TMP1, DA_TMP3)
                    def desplaza(n=n):
                        digitos.desplazar_decimal(b, DA_RAW, 12 - n,
                                                  DA_T1, DA_WORK, d=DA_D)
                    b.if_(DA_TMP0, desplaza)
                digitos.sumar(b, DA_TOTAL, DA_T1, DA_T2, DA_WORK, d=DA_D)
                digitos.copiar(b, DA_T2, DA_TOTAL, DA_WORK, d=DA_D)
                _dash_zero(DA_TMP2, DA_PAR)
                def par():
                    digitos.sumar(b, DA_ON, DA_T1, DA_T3, DA_WORK, d=DA_D)
                    digitos.copiar(b, DA_T3, DA_ON, DA_WORK, d=DA_D)
                b.if_(DA_TMP2, par)
                _dash_zero(DA_TMP2, DA_PAR)
                b.clear(DA_PAR)
                b.clear(SCRATCH)
                b.copy(DA_TMP2, DA_PAR, SCRATCH)
                b.clear(DA_TMP2)
                b.clear(DA_OPEN)
                b.clear(DA_FRACD)
                gx_capturar_intervalo_dash()
            b.if_(DA_TMP2, termina)
        b.if_(DA_TMP0, activo)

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
        b.clear(PTO_VALID)
        # Fase del patrón (último operando numérico): 0..n con hasta 2 decimales.
        gx_centi_a_strip(N0, FN0, GX_UPHASE)
        tmpf = ptmp('dash_tf')
        tmen = ptmp('dash_men')
        tmay = ptmp('dash_may')
        tcnt = ptmp('dash_cnt')
        tloop = ptmp('dash_loop')
        tprod = ptmp('dash_prod')
        b.clear(tmpf)
        _dash_zero(DA_TMP0, DA_TOTAL)
        def total_cero():
            b.clear(DASH_SUB)
            b.set(DASH_ALFA, 255)
        b.if_(DA_TMP0, total_cero)
        _dash_nz(DA_TMP0, DA_TOTAL)
        def calcula():
            # alfa = floor(255 * on / total): division binaria por tiras.
            # RHS = 255 * on (ocho duplicaciones y resta de on)
            digitos.copiar(b, DA_ON, DA_T1, DA_WORK, d=DA_D)
            for _k in range(8):
                digitos.sumar(b, DA_T1, DA_T1, DA_T2, DA_WORK, d=DA_D)
                digitos.copiar(b, DA_T2, DA_T1, DA_WORK, d=DA_D)
            digitos.restar(b, DA_T1, DA_ON, DA_T2, DA_WORK, d=DA_D)
            digitos.copiar(b, DA_T2, DA_T1, DA_WORK, d=DA_D)
            # multiplos de total por duplicaciones: 128,64,...,1
            digitos.copiar(b, DA_TOTAL, DA_T2, DA_WORK, d=DA_D)
            for _k in range(7):
                digitos.sumar(b, DA_T2, DA_T2, DA_T3, DA_WORK, d=DA_D)
                digitos.copiar(b, DA_T3, DA_T2, DA_WORK, d=DA_D)
            for off in range(DA_SPAN):
                b.clear(DA_T3 + off)
            b.clear(tcnt)
            for bit in range(7, -1, -1):
                digitos.sumar(b, DA_T3, DA_T2, DA_T4, DA_WORK, d=DA_D)
                b.clear(tmen)
                b.clear(tmay)
                digitos.comparar(b, DA_T4, DA_T1, tmen, tmay, DA_WORK,
                                 d=DA_D)

                def acepta(bit=bit):
                    digitos.copiar(b, DA_T4, DA_T3, DA_WORK, d=DA_D)
                    b.add(tcnt, 1 << bit)

                b.clear(tmpf)
                b.if_zero(tmay, acepta, tmpf)
                if bit > 0:
                    digitos.dividir_entero(b, DA_T2, 2, DA_T4, DA_WORK,
                                           d=DA_D)
                    digitos.copiar(b, DA_T4, DA_T2, DA_WORK, d=DA_D)
            b.clear(DASH_ALFA)
            b.copy(tcnt, DASH_ALFA, SCRATCH)
            # --- deteccion de periodo subpixel ---
            f4 = [DA_F4 + i * DA_F4_SPAN for i in range(5)]
            for i in range(4):
                dabs(D_CTM[i], f4[i])
            def max2(a_strip, c_strip, dst_strip):
                digitos.copiar(b, a_strip, dst_strip, DA_WORK, d=D_D)
                b.clear(tmen)
                b.clear(tmay)
                digitos.comparar(b, a_strip, c_strip, tmen, tmay,
                                 DA_WORK, d=D_D)
                def elige_c():
                    digitos.copiar(b, c_strip, dst_strip, DA_WORK, d=D_D)
                b.if_(tmen, elige_c)
            max2(f4[0], f4[1], f4[4])
            max2(f4[2], f4[3], f4[0])
            max2(f4[4], f4[0], f4[1])
            max2(D_SCALEX, D_SCALEY, f4[0])
            tsign = ptmp('dash_sgn')
            tmagc = ptmp('dash_mc')
            tmags = ptmp('dash_ms')
            digitos.desplazar_decimal(b, f4[1], D_F, DA_T1, DA_WORK,
                                      d=D_D)
            digitos.a_entero(b, DA_T1, tsign, tmagc, DA_WORK,
                             d=D_D, f=D_F, modo='trunc')
            digitos.desplazar_decimal(b, f4[0], D_F, DA_T3, DA_WORK,
                                      d=D_D)
            digitos.a_entero(b, DA_T3, tsign, tmags, DA_WORK,
                             d=D_D, f=D_F, modo='trunc')
            digitos.de_entero(b, tmagc, DA_T1, DA_WORK,
                              d=DA_D, f=DA_F)
            digitos.desplazar_decimal(b, DA_T1, -4, DA_T2, DA_WORK,
                                      d=DA_D)
            digitos.de_entero(b, tmags, DA_T3, DA_WORK,
                              d=DA_D, f=DA_F)
            digitos.desplazar_decimal(b, DA_T3, -4, DA_T1, DA_WORK,
                                      d=DA_D)
            digitos.multiplicar(b, DA_T2, DA_T1, DA_T3, DA_WORK,
                                d=DA_D, f=DA_F)
            digitos.multiplicar(b, DA_T3, DA_TOTAL, DA_T1, DA_WORK,
                                d=DA_D, f=DA_F)
            digitos.poner(b, DA_T2, 1, d=DA_D, f=DA_F)
            b.clear(tmen)
            b.clear(tmay)
            digitos.comparar(b, DA_T1, DA_T2, tmen, tmay, DA_WORK,
                             d=DA_D)
            b.clear(DA_TMP1)
            b.clear(tmpf)
            b.not_(tmay, tmpf, DA_TMP1, SCRATCH)
            b.clear(DASH_SUB)
            b.copy(tmpf, DASH_SUB, SCRATCH)
        b.if_(DA_TMP0, calcula)
        gx_dash_px()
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

    def gx_abs_strip(src, dst):
        """dst = |src| para una tira decimal D (limpia el signo)."""
        digitos.copiar(b, src, dst, D_WORK, d=D_D)
        b.clear(dst)

    def gx_centi_a_strip(ent, frac, strip):
        """Tira D = ent + frac/100 (frac 0..99 como lo guarda el lexer)."""
        digitos.de_entero(b, ent, GX_T0, D_WORK, d=D_D)
        digitos.de_entero(b, frac, GX_T1, D_WORK, d=D_D)
        digitos.multiplicar(b, GX_T1, GX_CONST_001, GX_T2, D_WORK,
                            d=D_D, f=D_F)
        digitos.sumar(b, GX_T0, GX_T2, strip, D_WORK, d=D_D)

    def gx_q88_a_strip(mag, strip):
        """Tira D = mag/256 (magnitud Q8.8 -> unidades de usuario D)."""
        digitos.de_magnitud(b, mag, GX_T0, D_WORK, d=D_D)
        digitos.multiplicar(b, GX_T0, GX_CONST_MUL, strip, D_WORK,
                            d=D_D, f=D_F)

    def gx_capturar_intervalo_dash():
        """Captura el número recién leído del array `d` en GX_UP[0..4]."""
        for k in range(5):
            fk = GX_TMP[10]
            b.clear(fk)
            b.eq_char(GX_DASH_N, k, fk, GX_TMP[11], GX_TMP[12])

            def guarda(k=k):
                gx_centi_a_strip(N0, FN0, GX_UP[k])
                b.add(GX_DASH_N, 1)
            b.if_(fk, guarda)

    def gx_dash_px():
        """Convierte el patrón usuario y la fase a píxeles de dispositivo.

        GX_DASH_PXD[k]: longitudes en px (redondeo al más cercano, mínimo 0);
        GX_DASH_PHASE_PX, GX_DASH_TOTAL_PX, GX_DASH_ON_PX y GX_DASH_REAL=1
        cuando el periodo es visible (>=1 px, con huecos y tinta).
        """
        b.clear(GX_DASH_REAL)
        b.clear(GX_DASH_TOTAL_PX)
        b.clear(GX_DASH_ON_PX)
        b.clear(GX_DASH_PHASE_PX)
        for cc in GX_DASH_PXD:
            b.clear(cc)
        # ISO 32000 8.4.3.6: un patrón de longitud impar se repite; para el
        # caso frecuente [a] (uno sólo) lo duplicamos para tener huecos.
        f_un = GX_TMP[4]
        b.clear(f_un)
        b.eq_char(GX_DASH_N, 1, f_un, GX_TMP[5], GX_TMP[6])
        def dup1():
            digitos.copiar(b, GX_UP[0], GX_UP[1], D_WORK, d=D_D)
            b.clear(GX_DASH_N)
            b.set(GX_DASH_N, 2)
        b.if_(f_un, dup1)
        # factor de escala máximo |A|,|B|,|C|,|D| (tira D)
        gx_abs_strip(D_CTM[0], GX_SMAX)
        for src in (D_CTM[1], D_CTM[2], D_CTM[3]):
            gx_abs_strip(src, GX_T0)
            m = GX_TMP[1]
            M = GX_TMP[2]
            digitos.comparar_magnitud(b, GX_T0, GX_SMAX, m, M, D_WORK, d=D_D)
            def mejora():
                digitos.copiar(b, GX_T0, GX_SMAX, D_WORK, d=D_D)
            b.if_(M, mejora)

        def conv_px(strip, out_cell):
            t = GX_TMP[5]
            digitos.multiplicar(b, strip, GX_SMAX, GX_T1, D_WORK,
                                d=D_D, f=D_F)
            digitos.multiplicar(b, GX_T1, D_SCALEX, GX_T2, D_WORK,
                                d=D_D, f=D_F)
            digitos.a_entero(b, GX_T2, GX_TMP[6], t, D_WORK, d=D_D,
                             f=D_F, modo='medio')
            b.clear(out_cell)
            b.copy(t, out_cell, SCRATCH)

        # fase en píxeles
        conv_px(GX_UPHASE, GX_DASH_PHASE_PX)
        # cada intervalo
        ck = GX_TMP[15]
        for k in range(5):
            b.clear(ck)
            if k:
                b.set(ck, k)
            act = GX_TMP[16]
            fx_lt(ck, GX_DASH_N, act)
            def procesa(k=k):
                conv_px(GX_UP[k], GX_DASH_PXD[k])
                b.copy(GX_DASH_PXD[k], GX_DASH_TOTAL_PX, SCRATCH)
                if k % 2 == 0:
                    b.copy(GX_DASH_PXD[k], GX_DASH_ON_PX, SCRATCH)
            b.if_(act, procesa)
        # real si N>0, total>=1, on>0 y on<total
        cero = GX_TMP[7]
        b.clear(cero)
        f_on = GX_TMP[8]
        f_tot = GX_TMP[9]
        f_lt = GX_TMP[10]
        f_nz = GX_TMP[11]
        fx_lt(cero, GX_DASH_ON_PX, f_on)
        fx_lt(cero, GX_DASH_TOTAL_PX, f_tot)
        fx_lt(GX_DASH_ON_PX, GX_DASH_TOTAL_PX, f_lt)
        b.lt(cero, GX_DASH_N, f_nz, GX_TMP[12], GX_TMP[13], GX_TMP[14],
             scratch=GX_TMP[15])
        b.clear(GX_TMP[15])
        b.and_(f_on, f_tot, GX_TMP[16], GX_TMP[15])
        b.clear(GX_TMP[15])
        b.and_(GX_TMP[16], f_lt, GX_TMP[17], GX_TMP[15])
        b.clear(GX_TMP[15])
        b.and_(GX_TMP[17], f_nz, GX_DASH_REAL, GX_TMP[15])
        def real_set():
            b.clear(DASH_SUB)
            # En modo visible cada intervalo positivo mide al menos 1 px
            # (los ceros exactos se dejan a 0 para no colgar el cursor).
            u = GX_TMP[3]
            b.clear(u)
            b.set(u, 1)
            for k in range(5):
                ck2 = GX_TMP[15]
                b.clear(ck2)
                if k:
                    b.set(ck2, k)
                act2 = GX_TMP[16]
                fx_lt(ck2, GX_DASH_N, act2)
                def min_k(k=k):
                    fcero = GX_TMP[4]
                    fx_lt(GX_DASH_PXD[k], u, fcero)
                    def minimo():
                        b.clear(GX_DASH_PXD[k])
                        b.set(GX_DASH_PXD[k], 1)
                    b.if_(fcero, minimo)
                b.if_(act2, min_k)
        b.if_(GX_DASH_REAL, real_set)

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
        """Alfa efectivo del trazo: CA_STROKE * cobertura de guion (si aplica)."""
        b.clear(out)
        b.copy(CA_STROKE, out, SCRATCH)
        tf = ptmp('ae_f')
        tt = ptmp('ae_t')
        b.clear(tf)
        b.clear(tt)
        b.is_nonzero(DASH_SUB, tf, tt, SCRATCH)

        def aplica():
            f255 = ptmp('ae_f255')
            b.clear(tt)
            b.eq_char(CA_STROKE, 255, f255, tt, SCRATCH)

            def directo():
                b.clear(out)
                b.copy(DASH_ALFA, out, SCRATCH)

            b.clear(tf)
            b.not_(f255, tf, tt, SCRATCH)
            b.if_(f255, directo)

            def producto():
                prod = ptmp('ae_prod')
                cnt = ptmp('ae_cnt')
                b.clear(prod)
                b.clear(cnt)
                b.copy(CA_STROKE, cnt, SCRATCH)

                def suma_uno():
                    b.sub(cnt, 1)
                    b.copy(DASH_ALFA, prod, SCRATCH)

                b.while_(cnt, suma_uno)
                q = ptmp('ae_q')
                rem = ptmp('ae_rem')
                fl = ptmp('ae_fl')
                ge = ptmp('ae_ge')
                t1 = ptmp('ae_t1')
                t2 = ptmp('ae_t2')
                t3 = ptmp('ae_t3')
                b.clear(q)
                b.clear(rem)
                b.copy(prod, rem, SCRATCH)
                # bucle: mientras rem >= 255
                b.clear(fl)
                b.set(fl, 1)
                def paso():
                    b.clear(fl)
                    b.clear(t1)
                    b.clear(t2)
                    b.clear(t3)
                    b.lt(rem, C255, ge, t1, t2, t3)
                    b.clear(t1)
                    b.clear(t2)
                    # fl = !ge
                    b.not_(ge, fl, t1, t2)
                    def resta():
                        b.sub(rem, 255)
                        b.add(q, 1)
                        b.set(fl, 1)
                    b.if_(fl, resta)
                b.while_(fl, paso)
                b.clear(out)
                b.copy(q, out, SCRATCH)

            b.if_(tf, producto)
        b.if_(tf, aplica)

    # ------------------------------------------------------------------
    # Ruta rapida generica de puntos (trazos de longitud cero): escribe el
    # pixel (o el disco/cuadrado) directamente en el framebuffer de paleta
    # de texto (FB_LOG), sin gastar ranuras de forma.  Sirve para millones de
    # trazos nulos pequenos y para puntos sueltos.
    # ------------------------------------------------------------------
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

    def _pto_paleta():
        b.clear(PTO_SVR); b.copy(CR, PTO_SVR, SCRATCH)
        b.clear(PTO_SVG); b.copy(CG, PTO_SVG, SCRATCH)
        b.clear(PTO_SVB); b.copy(CB, PTO_SVB, SCRATCH)
        b.clear(PTO_SVTX); b.copy(TX_CIND, PTO_SVTX, SCRATCH)
        aeff = ptmp('pto_ae')
        alfa_trazo_efectiva(aeff)
        b.clear(CR); b.copy(TR, CR, SCRATCH)
        b.clear(CG); b.copy(TG, CG, SCRATCH)
        b.clear(CB); b.copy(TB, CB, SCRATCH)
        fm = ptmp('pto_fm'); t1 = ptmp('pto_t1'); t2 = ptmp('pto_t2')
        b.clear(t1); b.clear(t2)
        b.eq_char(aeff, 255, fm, t1, t2)
        def mezcla():
            inva = ptmp('pto_inva')
            b.clear(inva)
            b.set(inva, 255)
            b.sub_cell(inva, aeff, t1)
            _pto_mezcla_canal(TR, CR, inva)
            _pto_mezcla_canal(TG, CG, inva)
            _pto_mezcla_canal(TB, CB, inva)
        b.clear(t1)
        b.not_(fm, t1, t2, SCRATCH)
        b.if_(t1, mezcla)
        txn_paleta()
        b.clear(PTO_IDX); b.copy(TX_CIND, PTO_IDX, SCRATCH)
        b.add(PTO_IDX, 64)
        b.set(CAM_FB_USED, 1)
        b.clear(CR); b.copy(PTO_SVR, CR, SCRATCH)
        b.clear(CG); b.copy(PTO_SVG, CG, SCRATCH)
        b.clear(CB); b.copy(PTO_SVB, CB, SCRATCH)
        b.clear(TX_CIND); b.copy(PTO_SVTX, TX_CIND, SCRATCH)
        b.set(PTO_VALID, 1)

    def punto_pinta(i, rr):
        """Pinta el trazo nulo del segmento i con el color/alfa actuales."""
        fv = ptmp('pto_fv')
        b.clear(DA_TMP1)
        b.clear(fv)
        b.is_zero(PTO_VALID, fv, DA_TMP1, SCRATCH)
        b.if_(fv, _pto_paleta)
        cx = seg_x0(i)
        cy = seg_y0(i)
        wp = ptmp('pto_wp')
        d_ancho_px(False, wp)
        fz = ptmp('pto_z')
        b.clear(DA_TMP1)
        b.clear(fz)
        b.is_zero(wp, fz, DA_TMP1, SCRATCH)

        def un_pixel():
            fa = ptmp('pto_1a'); fb = ptmp('pto_1b')
            fclip = ptmp('pto_1c'); fin = ptmp('pto_1d')
            p_lt(cx, Wpx, fa)
            p_lt(cy, Hpx, fb)
            p_and(fa, fb, fin)
            _pto_en_clip(cx, cy, fclip)
            p_and(fin, fclip, fa)
            def escribe():
                idx = ptmp('pto_idx')
                cnt = ptmp('pto_cnt')
                tt = ptmp('pto_it')
                b.clear(idx)
                b.clear(cnt)
                b.copy(cy, cnt, SCRATCH)
                b.clear(tt)
                digitos.suma_repetida(b, cnt, idx, Wpx, tt)
                b.copy(cx, idx, SCRATCH)
                b.clear(TXA_SIDX); b.copy(idx, TXA_SIDX, SCRATCH)
                b.clear(TXA_SVAL); b.copy(PTO_IDX, TXA_SVAL, SCRATCH)
                texto.escribir_celda(b, FB_LOG, TXA_SIDX, TXA_SVAL, TXA_TMP)
            b.if_(fa, escribe)

        def con_radio():
            wm1 = ptmp('pto_wm1'); hm1 = ptmp('pto_hm1')
            b.clear(wm1); b.copy(Wpx, wm1, SCRATCH); b.sub(wm1, 1)
            b.clear(hm1); b.copy(Hpx, hm1, SCRATCH); b.sub(hm1, 1)
            x0 = ptmp('pto_x0'); x1 = ptmp('pto_x1')
            y0 = ptmp('pto_y0'); y1 = ptmp('pto_y1')
            p_clamp_sub(cx, rr, x0)
            p_clamp_add(cx, rr, wm1, x1)
            p_clamp_sub(cy, rr, y0)
            p_clamp_add(cy, rr, hm1, y1)
            fbad = ptmp('pto_bad')
            p_lt(x1, x0, fbad)
            def malo(): pass
            # si x1<x0 o y1<y0 no pinta
            b.clear(DA_TMP1)
            b.clear(fbad)
            b.lt(x1, x0, fbad, DA_TMP0, DA_TMP2, DA_TMP3, scratch=DA_TMP1)
            fbad2 = ptmp('pto_bad2')
            b.clear(DA_TMP1)
            b.clear(fbad2)
            b.lt(y1, y0, fbad2, DA_TMP0, DA_TMP2, DA_TMP3,
                 scratch=DA_TMP1)
            okx = ptmp('pto_okx'); oky = ptmp('pto_oky')
            p_not(fbad, okx)
            p_not(fbad2, oky)
            fok = ptmp('pto_ok')
            p_and(okx, oky, fok)

            def dibuja():
                xcur = ptmp('pto_xc'); ycur = ptmp('pto_yc')
                px0 = ptmp('pto_px0'); py0 = ptmp('pto_py0')
                p_set(xcur, x0); p_set(ycur, y0)
                cycnt = ptmp('pto_ycnt')
                p_set(cycnt, y1); p_sub(cycnt, y0); b.add(cycnt, 1)
                cxbase = ptmp('pto_xcnt')
                p_set(cxbase, x1); p_sub(cxbase, x0); b.add(cxbase, 1)
                fcap_sq = ptmp('pto_sq')
                b.clear(DA_TMP1)
                b.clear(fcap_sq)
                b.eq_char(LCAP, 2, fcap_sq, DA_TMP1, DA_TMP3)
                rr2 = ptmp('pto_rr2')
                if True:
                    _pto_mul(rr, rr, rr2)

                def fila():
                    rowbase = ptmp('pto_rb')
                    cnt = ptmp('pto_rc2')
                    tt = ptmp('pto_rt2')
                    b.clear(rowbase); b.clear(cnt); b.clear(tt)
                    b.copy(ycur, cnt, SCRATCH)
                    digitos.suma_repetida(b, cnt, rowbase, Wpx, tt)
                    xcnt = ptmp('pto_xl')
                    b.clear(xcnt); b.copy(cxbase, xcnt, SCRATCH)
                    p_set(xcur, x0)

                    def col():
                        b.sub(xcnt, 1)
                        fclip = ptmp('pto_fclip')
                        _pto_en_clip(xcur, ycur, fclip)
                        def dentro():
                            # forma: cuadrado o disco
                            fshape = ptmp('pto_fsh')
                            if True:
                                b.clear(DA_TMP1)
                                b.clear(fshape)
                                b.copy(fcap_sq, fshape, SCRATCH)
                                def disco():
                                    dx = ptmp('pto_dx'); dy = ptmp('pto_dy')
                                    dx2 = ptmp('pto_dx2'); dy2 = ptmp('pto_dy2')
                                    sm = ptmp('pto_sm'); out = ptmp('pto_out')
                                    f1 = ptmp('pto_df1'); f2 = ptmp('pto_df2')
                                    _pto_abso(xcur, cx, dx, f1, f2)
                                    _pto_abso(ycur, cy, dy, f1, f2)
                                    _pto_mul(dx, dx, dx2)
                                    _pto_mul(dy, dy, dy2)
                                    b.clear(sm); p_copy(dx2, sm); p_copy(dy2, sm)
                                    p_lt(rr2, sm, out)
                                    p_not(out, fshape)
                                b.clear(DA_TMP1)
                                b.not_(fcap_sq, DA_TMP0, DA_TMP1, SCRATCH)
                                b.if_(DA_TMP0, disco)
                            def pinta():
                                idx = ptmp('pto_pidx')
                                tt = ptmp('pto_pt')
                                b.clear(idx); b.clear(tt)
                                p_copy(xcur, idx)
                                p_copy(rowbase, idx)
                                b.clear(TXA_SIDX); b.copy(idx, TXA_SIDX, SCRATCH)
                                b.clear(TXA_SVAL); b.copy(PTO_IDX, TXA_SVAL, SCRATCH)
                                texto.escribir_celda(b, FB_LOG, TXA_SIDX,
                                                     TXA_SVAL, TXA_TMP)
                            b.if_(fshape, pinta)
                        b.if_(fclip, dentro)
                        b.add(xcur, 1)

                    b.while_(xcnt, col)
                    b.add(ycur, 1)
                    b.sub(cycnt, 1)

                b.while_(cycnt, fila)

            b.if_(fok, dibuja)

        fnz = ptmp('pto_fnz')
        p_not(fz, fnz)
        b.if_(fz, un_pixel)
        b.if_(fnz, con_radio)
    def txn_paleta():
        """Asegura que el color de relleno actual está en la paleta."""
        txn_color_a_paleta(CR, CG, CB, TX_CIND)

    def txn_trasladar_tm_tx(txs, txm):
        """Tm = T(0,0,tx,0) * Tm (avance horizontal)."""
        p1 = txn_mul_par((txs, txm), (TMA_S, TMA_M), 'av_e1')
        ne = txn_add_par(p1, (TME_S, TME_M), 'av_e2')
        p2 = txn_mul_par((txs, txm), (TMB_S, TMB_M), 'av_f1')
        nf = txn_add_par(p2, (TMF_S, TMF_M), 'av_f2')
        txn_copy_par((TME_S, TME_M), ne)
        txn_copy_par((TMF_S, TMF_M), nf)

    def txn_trasladar_tlm(txs, txm, tys, tym):
        """Tlm = T(tx,ty) * Tlm; conserva la parte lineal."""
        p1 = txn_mul_par((txs, txm), (TLMA_S, TLMA_M), 'tl_e1')
        p2 = txn_mul_par((tys, tym), (TLMC_S, TLMC_M), 'tl_e2')
        s3 = txn_add_par(p1, p2, 'tl_e3')
        ne = txn_add_par(s3, (TLME_S, TLME_M), 'tl_e4')
        q1 = txn_mul_par((txs, txm), (TLMB_S, TLMB_M), 'tl_f1')
        q2 = txn_mul_par((tys, tym), (TLMD_S, TLMD_M), 'tl_f2')
        s4 = txn_add_par(q1, q2, 'tl_f3')
        nf = txn_add_par(s4, (TLMF_S, TLMF_M), 'tl_f4')
        txn_copy_par((TLME_S, TLME_M), ne)
        txn_copy_par((TLMF_S, TLMF_M), nf)

    TM_PAIRS = [(TMA_S, TMA_M), (TMB_S, TMB_M), (TMC_S, TMC_M),
                (TMD_S, TMD_M), (TME_S, TME_M), (TMF_S, TMF_M)]
    TLM_PAIRS = [(TLMA_S, TLMA_M), (TLMB_S, TLMB_M), (TLMC_S, TLMC_M),
                 (TLMD_S, TLMD_M), (TLME_S, TLME_M), (TLMF_S, TLMF_M)]

    def txn_copiar_tlm_a_tm():
        for dst, src in zip(TM_PAIRS, TLM_PAIRS):
            txn_copy_par(dst, src)

    # ------------------------------------------------------------------
    # Type3 runtime: matriz de glifo (FontMatrix * Tfs/Tz/Tm) en tiras
    # decimales y ejecucion asincrona del CharProc como pseudo-Form.
    # ------------------------------------------------------------------
    _T3_FM_NAMES = (('FR_FM_AS', 'FR_FM_AM'), ('FR_FM_BS', 'FR_FM_BM'),
                    ('FR_FM_CS', 'FR_FM_CM'), ('FR_FM_DS', 'FR_FM_DM'),
                    ('FR_FM_ES', 'FR_FM_EM'), ('FR_FM_FS', 'FR_FM_FM'))
    _T3_FR_SAVE = [FR_ACTIVA, FR_TIPO, FR_CODE2, FR_HI_PEND, FR_HI_BYTE,
                   FR_NO_DRAW, FR_DW, FR_X0_S, FR_X0_M, FR_Y0_S, FR_Y0_M,
                   FR_X1_S, FR_X1_M, FR_Y1_S, FR_Y1_M]
    _T3_TX_SAVE = [TX_IN_TEXT, TX_IN_ARRAY, TX_SLEN, TX_STR_MODE,
                   TX_STR_BYTE]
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

    def t3_par_a_tira(sc, mc, strip):
        """Par signo/magnitud Q8.8 -> tira decimal f=4 (valor m/256)."""
        q = dtmp('t3pq')
        fx_mul_unsigned(mc, T3_C10000, q)
        digitos.de_magnitud(b, q, strip, D_WORK, d=D_D)
        digitos.aplicar_signo(b, strip, sc, D_WORK, d=D_D)

    def t3_computar_matriz():
        """Deja en D_OP (a..f) la matriz de glifo Type3 de este codigo."""
        zero = t3_pair('z')
        b.clear(zero[0]); b.clear(zero[1])
        FM = []
        for sn, mn in _T3_FM_NAMES:
            p = t3_pair('fm')
            b.clear(p[1])
            b.copy(fuentes_rt.c[mn], p[1], SCRATCH)
            for _ in range(8):
                b.clear(T3_T0)
                b.copy(p[1], T3_T0, SCRATCH)
                b.copy(T3_T0, p[1], SCRATCH)
            b.clear(p[0])
            b.copy(fuentes_rt.c[sn], p[0], SCRATCH)
            FM.append(p)
        fsx = t3_pair('sx')
        sm_mul(TX_FS_S, TX_FS_M, TX_TH_S, TX_TH_M, fsx[0], fsx[1])
        fsy = t3_pair('sy')
        b.clear(fsy[0]); b.clear(fsy[1])
        b.copy(TX_FS_S, fsy[0], SCRATCH); b.copy(TX_FS_M, fsy[1], SCRATCH)
        ts = t3_pair('ts')
        b.clear(ts[0]); b.clear(ts[1])
        b.copy(TX_TS_S, ts[0], SCRATCH); b.copy(TX_TS_M, ts[1], SCRATCH)
        floc = [fsx, zero, zero, fsy, zero, ts]
        M1 = t3_mm(FM, floc, 'm1')
        TMs = [(T3_GLYPH_TM + 2 * i, T3_GLYPH_TM + 2 * i + 1)
               for i in range(6)]
        M2 = t3_mm(M1, TMs, 'm2')
        for i in range(6):
            src = dtmp('t3ps')
            t3_par_a_tira(M2[i][0], M2[i][1], src)
            # FM se guardo como FontMatrix*1000 en Q8.8: dividir por 1000
            digitos.desplazar_decimal(b, src, -3, D_OP[5 - i], D_WORK,
                                      d=D_D)

    def t3_guardar_estado():
        k = 0
        for sc, mc in list(TM_PAIRS) + list(TLM_PAIRS):
            b.clear(T3_SAVE_TM + k); b.copy(sc, T3_SAVE_TM + k, SCRATCH); k += 1
            b.clear(T3_SAVE_TM + k); b.copy(mc, T3_SAVE_TM + k, SCRATCH); k += 1
        for i, cell in enumerate(_T3_TX_SAVE):
            b.clear(T3_SAVE_TX + i); b.copy(cell, T3_SAVE_TX + i, SCRATCH)
        for i, cell in enumerate(_T3_FR_SAVE):
            b.clear(T3_SAVE_FR + i); b.copy(cell, T3_SAVE_FR + i, SCRATCH)
        for i, (sn, mn) in enumerate(_T3_FM_NAMES):
            for j, nom in enumerate((sn, mn)):
                dst = T3_SAVE_FM + 2 * i + j
                b.clear(dst); b.copy(fuentes_rt.c[nom], dst, SCRATCH)

    def t3_restaurar_estado():
        k = 0
        for sc, mc in list(TM_PAIRS) + list(TLM_PAIRS):
            b.clear(sc); b.copy(T3_SAVE_TM + k, sc, SCRATCH); k += 1
            b.clear(mc); b.copy(T3_SAVE_TM + k, mc, SCRATCH); k += 1
        for i, cell in enumerate(_T3_TX_SAVE):
            b.clear(cell); b.copy(T3_SAVE_TX + i, cell, SCRATCH)
        for i, cell in enumerate(_T3_FR_SAVE):
            b.clear(cell); b.copy(T3_SAVE_FR + i, cell, SCRATCH)
        for i, (sn, mn) in enumerate(_T3_FM_NAMES):
            for j, nom in enumerate((sn, mn)):
                src = T3_SAVE_FM + 2 * i + j
                b.clear(fuentes_rt.c[nom]); b.copy(src, fuentes_rt.c[nom], SCRATCH)

    def t3_restaurar_si_toca():
        b.clear(T3_COND0)
        b.is_nonzero(T3_FORM_ACTIVO, T3_COND0, T3_COND1, SCRATCH)
        def rest():
            # solo al volver a la profundidad padre del CharProc Type3
            b.clear(T3_T0)
            b.copy(F_DEPTH, T3_T0, SCRATCH)
            b.sub_cell(T3_T0, TX_SHOW_DEPTH, T3_T1)
            b.is_zero(T3_T0, T3_T1, T3_T2, SCRATCH)
            def hace():
                t3_restaurar_estado()
                b.clear(T3_FORM_ACTIVO)
            b.if_(T3_T1, hace)
        b.if_(T3_COND0, rest)

    def t3_cargar_charproc():
        """Copia el stream plano del CharProc actual a FORM_CONTENT_BASE.

        Deja FR_T3_CP_NUM con la longitud copiada (0 si falta, hay /Filter o
        no cabe).  Limite documentado: CharProcs sin filtros; los Flate se
        omiten (se puede ampliar con pars.cargar_form_stream).
        """
        c = fuentes_rt.c
        b.clear(c['FR_T3_CP_NUM'])
        pars.scan_key('FR_T3_CP_OFF', b'/Filter', b'stream',
                      'FR_T3_POS', 'FR_T3_FOUND')
        b.clear(c['FR_T3_KIND'])
        def hay_filtro():
            b.set(c['FR_T3_KIND'], 1)
        pars.si('FR_T3_FOUND', hay_filtro)
        def sin_filtro():
            pars.scan_key('FR_T3_CP_OFF', b'/Length', b'stream',
                          'FR_T3_POS', 'FR_T3_FOUND')
            def lee_len():
                pars.saltar_ws('FR_T3_POS')
                pars.leer_entero('FR_T3_POS', 'FR_T3_CP_NUM', 'FR_T3_TMP')
                # cap a FORM_CONTENT_MAX
                pars.poner('FR_T3_REF', FORM_CONTENT_MAX)
                pars.menor('FR_T3_REF', 'FR_T3_CP_NUM', 'FR_T3_TMP')
                def capa():
                    pars.poner('FR_T3_CP_NUM', 0)
                pars.si('FR_T3_TMP', capa)
            pars.si('FR_T3_FOUND', lee_len)
            b.clear(T3_COND0)
            b.is_nonzero(c['FR_T3_CP_NUM'], T3_COND0, T3_COND1, SCRATCH)
            def copia():
                pars.scan_key('FR_T3_CP_OFF', b'stream', b'endobj',
                              'FR_T3_POS', 'FR_T3_FOUND')
                def hay_stream():
                    # saltar CRLF/LF
                    pars.leer_pdf('FR_T3_POS', 'FR_C')
                    pars.igual('FR_C', 13, 'FR_F1')
                    def cr():
                        b.add(c['FR_T3_POS'], 1)
                        pars.leer_pdf('FR_T3_POS', 'FR_C')
                        pars.igual('FR_C', 10, 'FR_F2')
                        def lf():
                            b.add(c['FR_T3_POS'], 1)
                        pars.si('FR_F2', lf)
                    pars.si('FR_F1', cr)
                    pars.es_cero('FR_F1', 'FR_F2')
                    def solo_lf():
                        pars.leer_pdf('FR_T3_POS', 'FR_C')
                        pars.igual('FR_C', 10, 'FR_F3')
                        def lf2():
                            b.add(c['FR_T3_POS'], 1)
                        pars.si('FR_F3', lf2)
                    pars.si('FR_F2', solo_lf)
                    b.clear(c['FR_T3_OBJ'])
                    b.copy(pars.c['FORM_DSTOFF'], c['FR_T3_OBJ'], SCRATCH)
                    b.clear(c['FR_T3_REF'])
                    b.copy(c['FR_T3_CP_NUM'], c['FR_T3_REF'], SCRATCH)
                    def paso():
                        pars.leer_pdf('FR_T3_POS', 'FR_C')
                        pars.dyn_escribir(FORM_CONTENT_BASE, 'FR_T3_OBJ',
                                          'FR_C')
                        b.add(c['FR_T3_POS'], 1)
                        b.add(c['FR_T3_OBJ'], 1)
                        b.sub(c['FR_T3_REF'], 1)
                    b.while_(c['FR_T3_REF'], paso)
                pars.si('FR_T3_FOUND', hay_stream)
            b.if_(T3_COND0, copia)
        b.clear(T3_COND0)
        b.is_zero(c['FR_T3_KIND'], T3_COND0, T3_COND1, SCRATCH)
        b.if_(T3_COND0, sin_filtro)

    def txn_cuerpo_type3():
        """Ejecuta el CharProc del codigo actual via pseudo-Form."""
        fuentes_rt.preparar_charproc(T3_GLYPH_CODE)
        b.clear(T3_COND0)
        b.copy(fuentes_rt.c['FR_T3_CP_OK'], T3_COND0, SCRATCH)

        def hay_cp():
            def fija_dst(d):
                pars.poner('FORM_DSTOFF', d * FORM_CONTENT_MAX)
            _con_depth(fija_dst)
            b.clear(pars.c['FORM_OBJ'])
            b.copy(fuentes_rt.c['FR_T3_CP_OFF'], pars.c['FORM_OBJ'], SCRATCH)
            b.clear(pars.c['FORM_OFF'])
            b.copy(fuentes_rt.c['FR_T3_CP_OFF'], pars.c['FORM_OFF'], SCRATCH)
            pars.cargar_form_stream(max_len=FORM_CONTENT_MAX)
            b.clear(T3_COND1)
            b.copy(pars.c['ST_OK'], T3_COND1, SCRATCH)

            def cargado():
                t3_computar_matriz()
                b.clear(TX_SHOW_DEPTH)
                b.copy(F_DEPTH, TX_SHOW_DEPTH, SCRATCH)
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
                apply_cm()

            b.if_(T3_COND1, cargado)

        b.if_(T3_COND0, hay_cp)

    def _oc_pc(name):
        return ptmp('oc_' + name)

    def oc_matriz_glifo():
        """Matriz de dispositivo (Q8.8 pixeles) del glifo outline actual."""
        ca = t3_pair('ca')
        sm_scale_unsigned(CTM_A_S, CTM_A_M, SCALEX, ca[0], ca[1])
        cb0 = t3_pair('cb0')
        sm_scale_unsigned(CTM_B_S, CTM_B_M, SCALEY, cb0[0], cb0[1])
        cb = t3_pair('cb')
        sm_neg(cb0[0], cb0[1], cb[0], cb[1])
        cc = t3_pair('cc')
        sm_scale_unsigned(CTM_C_S, CTM_C_M, SCALEX, cc[0], cc[1])
        cd0 = t3_pair('cd0')
        sm_scale_unsigned(CTM_D_S, CTM_D_M, SCALEY, cd0[0], cd0[1])
        cd = t3_pair('cd')
        sm_neg(cd0[0], cd0[1], cd[0], cd[1])
        ce = t3_pair('ce')
        sm_scale_unsigned(CTM_E_S, CTM_E_M, SCALEX, ce[0], ce[1])
        cf0 = t3_pair('cf0')
        sm_scale_unsigned(CTM_F_S, CTM_F_M, SCALEY, cf0[0], cf0[1])
        cf1 = t3_pair('cf1')
        sm_neg(cf0[0], cf0[1], cf1[0], cf1[1])
        cf = t3_pair('cf')
        b.clear(cf[0]); b.clear(cf[1])
        sm_add(cf1[0], cf1[1], TX_Z0, YFLIP_M, cf[0], cf[1])
        Cmat = [ca, cb, cc, cd, ce, cf]
        zero = t3_pair('oz')
        b.clear(zero[0]); b.clear(zero[1])
        fsx = t3_pair('fx')
        sm_mul(TX_FS_S, TX_FS_M, TX_TH_S, TX_TH_M, fsx[0], fsx[1])
        fsy = t3_pair('fy')
        b.clear(fsy[0]); b.clear(fsy[1])
        b.copy(TX_FS_S, fsy[0], SCRATCH); b.copy(TX_FS_M, fsy[1], SCRATCH)
        ts = t3_pair('tz')
        b.clear(ts[0]); b.clear(ts[1])
        b.copy(TX_TS_S, ts[0], SCRATCH); b.copy(TX_TS_M, ts[1], SCRATCH)
        floc = [fsx, zero, zero, fsy, zero, ts]
        TMs = [(T3_GLYPH_TM + 2 * i, T3_GLYPH_TM + 2 * i + 1)
               for i in range(6)]
        M1 = t3_mm(floc, TMs, 'oc1')
        return t3_mm(M1, Cmat, 'oc2')

    def txn_dibujar_contorno_pendiente():
        """Dibuja el glifo TrueType/CFF actual (contorno real y pixel exacto)."""
        L = _FU_L
        fbf = _fbf_mod
        e = fbf._Ops(b, L)
        gid = _oc_pc('gid')
        _fucont.emitir_gid_actual(b, pars, fuentes_rt, L, T3_GLYPH_CODE, gid)
        fbf.emitir_glyph_bf(b, L, gid_cell=gid, rasterizar=False,
                            con_ancho=False)
        b.clear(T3_COND0)
        b.is_nonzero(L['N_PUNTOS'], T3_COND0, T3_T0, SCRATCH)
        def dibuja():
            M = oc_matriz_glifo()
            # escala UPM: 65536 / UPM (Q8.8 por unidad de fuente)
            upm = _oc_pc('upm'); b.clear(upm); b.copy(L['UPM'], upm, SCRATCH)
            b.is_zero(upm, T3_COND1, T3_T0, SCRATCH)
            def upm1000():
                b.clear(upm); b.set(upm, 1000)
            b.if_(T3_COND1, upm1000)
            sc = _oc_pc('sc'); fx_div_floor(T3_C65536, upm, sc)
            # transformar todos los puntos a pixeles Q8.8 y caja
            idx = _oc_pc('idx'); n = _oc_pc('n'); cond = _oc_pc('cond')
            b.clear(idx); b.clear(n); b.copy(L['N_PUNTOS'], n, SCRATCH)
            fx_lt(idx, n, cond)
            mnx = t3_pair('mnx'); mxx = t3_pair('mxx')
            mny = t3_pair('mny'); mxy = t3_pair('mxy')
            def paso_p():
                xm = _oc_pc('xm'); xn = _oc_pc('xn')
                ym = _oc_pc('ym'); yn = _oc_pc('yn')
                fbf.leer_arr(e, 'XM', idx, xm)
                fbf.leer_arr(e, 'XN', idx, xn)
                fbf.leer_arr(e, 'YM', idx, ym)
                fbf.leer_arr(e, 'YN', idx, yn)
                xem = _oc_pc('xem'); yem = _oc_pc('yem')
                fx_mul_unsigned(xm, sc, xem)
                fx_mul_unsigned(ym, sc, yem)
                p1 = t3_pair('p1'); p2 = t3_pair('p2')
                p3 = t3_pair('p3')
                xo = t3_pair('xo'); yo = t3_pair('yo')
                sm_mul(M[0][0], M[0][1], xn, xem, p1[0], p1[1])
                sm_mul(M[2][0], M[2][1], yn, yem, p2[0], p2[1])
                sm_add(p1[0], p1[1], p2[0], p2[1], p3[0], p3[1])
                sm_add(p3[0], p3[1], M[4][0], M[4][1], xo[0], xo[1])
                sm_mul(M[1][0], M[1][1], xn, xem, p1[0], p1[1])
                sm_mul(M[3][0], M[3][1], yn, yem, p2[0], p2[1])
                sm_add(p1[0], p1[1], p2[0], p2[1], p3[0], p3[1])
                sm_add(p3[0], p3[1], M[5][0], M[5][1], yo[0], yo[1])
                fbf.escribir_arr(e, 'XN', idx, xo[0])
                fbf.escribir_arr(e, 'XM', idx, xo[1])
                fbf.escribir_arr(e, 'YN', idx, yo[0])
                fbf.escribir_arr(e, 'YM', idx, yo[1])
                fz = _oc_pc('fz')
                b.is_zero(idx, fz, T3_T0, SCRATCH)
                fno = _oc_pc('fno')
                b.not_(fz, fno, T3_T0)
                def primera():
                    b.clear(mnx[0]); b.copy(xo[0], mnx[0], SCRATCH)
                    b.clear(mnx[1]); b.copy(xo[1], mnx[1], SCRATCH)
                    b.clear(mxx[0]); b.copy(xo[0], mxx[0], SCRATCH)
                    b.clear(mxx[1]); b.copy(xo[1], mxx[1], SCRATCH)
                    b.clear(mny[0]); b.copy(yo[0], mny[0], SCRATCH)
                    b.clear(mny[1]); b.copy(yo[1], mny[1], SCRATCH)
                    b.clear(mxy[0]); b.copy(yo[0], mxy[0], SCRATCH)
                    b.clear(mxy[1]); b.copy(yo[1], mxy[1], SCRATCH)
                b.if_(fz, primera)
                def siguientes():
                    c1 = _oc_pc('c1'); c2 = _oc_pc('c2')
                    fbf.slt(e, xo[1], xo[0], mnx[1], mnx[0], c1)
                    def pon1():
                        b.clear(mnx[0]); b.copy(xo[0], mnx[0], SCRATCH)
                        b.clear(mnx[1]); b.copy(xo[1], mnx[1], SCRATCH)
                    b.if_(c1, pon1)
                    fbf.slt(e, mxx[1], mxx[0], xo[1], xo[0], c1)
                    def pon2():
                        b.clear(mxx[0]); b.copy(xo[0], mxx[0], SCRATCH)
                        b.clear(mxx[1]); b.copy(xo[1], mxx[1], SCRATCH)
                    b.if_(c1, pon2)
                    fbf.slt(e, yo[1], yo[0], mny[1], mny[0], c1)
                    def pon3():
                        b.clear(mny[0]); b.copy(yo[0], mny[0], SCRATCH)
                        b.clear(mny[1]); b.copy(yo[1], mny[1], SCRATCH)
                    b.if_(c1, pon3)
                    fbf.slt(e, mxy[1], mxy[0], yo[1], yo[0], c1)
                    def pon4():
                        b.clear(mxy[0]); b.copy(yo[0], mxy[0], SCRATCH)
                        b.clear(mxy[1]); b.copy(yo[1], mxy[1], SCRATCH)
                    b.if_(c1, pon4)
                b.if_(fno, siguientes)
                b.add(idx, 1)
                fx_lt(idx, n, cond)
            b.while_(cond, paso_p)
            # caja de pixeles [x0,x1]x[y0,y1]
            x0 = _oc_pc('x0'); x1 = _oc_pc('x1')
            y0 = _oc_pc('y0'); y1 = _oc_pc('y1')
            tmpc = _oc_pc('tmpc'); condc = _oc_pc('condc')
            def min_px(pair, out):
                b.clear(out)
                b.clear(condc)
                b.is_nonzero(pair[0], condc, T3_T0, SCRATCH)
                def posi():
                    fx_div_floor(pair[1], C256, out)
                b.clear(T3_COND1); b.not_(condc, T3_COND1, T3_T0)
                b.if_(T3_COND1, posi)
            def max_neg(pair, outflag):
                # outflag=1 si el maximo es negativo
                b.clear(T3_COND1); b.copy(pair[0], T3_COND1, SCRATCH)
                b.clear(T3_T0); b.is_nonzero(T3_COND1, outflag, T3_T0, SCRATCH)
            def max_px(pair, out):
                b.clear(out); b.clear(tmpc); b.copy(pair[1], tmpc, SCRATCH)
                b.add(tmpc, 255)
                fx_div_floor(tmpc, C256, out)
            min_px(mnx, x0); min_px(mny, y0)
            max_px(mxx, x1); max_px(mxy, y1)
            negx = _oc_pc('negx'); negy = _oc_pc('negy')
            max_neg(mxx, negx); max_neg(mxy, negy)
            b.clear(T3_COND1); b.or_(negx, negy, T3_COND1, T3_T0)
            def no_neg():
                # clamp max a Wpx-1 / Hpx-1
                fx_lt(x1, Wpx, tmpc)
                def clampa():
                    b.clear(x1); b.copy(Wpx, x1, SCRATCH); b.sub(x1, 1)
                b.clear(T3_COND0); b.copy(tmpc, T3_COND0, SCRATCH)
                b.clear(tmpc); b.not_(T3_COND0, tmpc, T3_T0)
                b.if_(tmpc, clampa)
                fx_lt(y1, Hpx, tmpc)
                def clampb():
                    b.clear(y1); b.copy(Hpx, y1, SCRATCH); b.sub(y1, 1)
                b.clear(T3_COND0); b.copy(tmpc, T3_COND0, SCRATCH)
                b.clear(tmpc); b.not_(T3_COND0, tmpc, T3_T0)
                b.if_(tmpc, clampb)
                # x0,y0 >=0 y x0<=x1, y0<=y1
                fx_lt(x1, x0, tmpc)
                def inval():
                    b.clear(T3_COND2); b.set(T3_COND2, 1)
                b.clear(T3_COND2)
                b.if_(tmpc, inval)
                fx_lt(y1, y0, tmpc)
                b.if_(tmpc, inval)
                b.clear(tmpc)
                b.is_zero(T3_COND2, tmpc, T3_T0, SCRATCH)
                def raster():
                    b.set(CAM_FB_USED, 1)
                    yy = _oc_pc('yy'); xx = _oc_pc('xx')
                    y1e = _oc_pc('y1e'); x1e = _oc_pc('x1e')
                    b.clear(y1e); b.copy(y1, y1e, SCRATCH); b.add(y1e, 1)
                    b.clear(x1e); b.copy(x1, x1e, SCRATCH); b.add(x1e, 1)
                    b.clear(yy); b.copy(y0, yy, SCRATCH)
                    fx_lt(yy, y1e, condc)
                    def fila():
                        b.clear(xx); b.copy(x0, xx, SCRATCH)
                        fx_lt(xx, x1e, T3_COND0)
                        def columna():
                            sy = _oc_pc('sy'); sx = _oc_pc('sx')
                            b.clear(sy); b.copy(yy, sy, SCRATCH)
                            e.mul256(sy); b.add(sy, 128)
                            b.clear(sx); b.copy(xx, sx, SCRATCH)
                            e.mul256(sx); b.add(sx, 128)
                            wm = _oc_pc('wm'); ws = _oc_pc('ws')
                            b.clear(wm); b.clear(ws)
                            cc = _oc_pc('cc'); cc_n = _oc_pc('ccn')
                            b.clear(cc); b.clear(cc_n)
                            b.copy(L['N_CONT'], cc_n, SCRATCH)
                            fx_lt(cc, cc_n, condc)
                            def contorno():
                                ini = _oc_pc('ini'); fin = _oc_pc('fin')
                                fbf.leer_arr(e, 'INI_CONT', cc, ini)
                                fbf.leer_arr(e, 'FIN_CONT', cc, fin)
                                ii = _oc_pc('ii'); cnt = _oc_pc('cnt')
                                b.clear(ii); b.copy(ini, ii, SCRATCH)
                                b.clear(cnt); b.copy(fin, cnt, SCRATCH)
                                b.sub_cell(cnt, ini, T3_T0); b.add(cnt, 1)
                                def punto():
                                    jj = _oc_pc('jj')
                                    b.clear(jj); b.copy(ii, jj, SCRATCH)
                                    fx_lt(ii, fin, condc)
                                    def jmas():
                                        b.add(jj, 1)
                                    b.if_(condc, jmas)
                                    def jini():
                                        b.clear(jj); b.copy(ini, jj, SCRATCH)
                                    # si ii==fin -> ini
                                    f_eq = _oc_pc('feq')
                                    b.clear(f_eq); b.copy(fin, f_eq, SCRATCH)
                                    b.sub_cell(f_eq, ii, T3_T0)
                                    b.clear(T3_COND0); b.is_zero(f_eq, T3_COND0, T3_T0, SCRATCH)
                                    b.if_(T3_COND0, jini)
                                    x0m = _oc_pc('x0m'); x0s = _oc_pc('x0s')
                                    y0m = _oc_pc('y0m'); y0s = _oc_pc('y0s')
                                    x1m = _oc_pc('x1m'); x1s = _oc_pc('x1s')
                                    y1m = _oc_pc('y1m'); y1s = _oc_pc('y1s')
                                    fbf.leer_arr(e, 'XM', ii, x0m)
                                    fbf.leer_arr(e, 'XN', ii, x0s)
                                    fbf.leer_arr(e, 'YM', ii, y0m)
                                    fbf.leer_arr(e, 'YN', ii, y0s)
                                    fbf.leer_arr(e, 'XM', jj, x1m)
                                    fbf.leer_arr(e, 'XN', jj, x1s)
                                    fbf.leer_arr(e, 'YM', jj, y1m)
                                    fbf.leer_arr(e, 'YN', jj, y1s)
                                    # y0 <= sy < y1  |  y1 <= sy < y0
                                    zero_c = _oc_pc('zc'); b.clear(zero_c)
                                    one_c = _oc_pc('one'); b.clear(one_c); b.set(one_c, 1)
                                    tm = _oc_pc('tm'); ts_ = _oc_pc('ts_')
                                    def cross_pos(out):
                                        # (x1-x0)*(sy-y0) - (sx-x0)*(y1-y0)
                                        dxm = _oc_pc('dxm'); dxs = _oc_pc('dxs')
                                        dym = _oc_pc('dym'); dys = _oc_pc('dys')
                                        d1m = _oc_pc('d1m'); d1s = _oc_pc('d1s')
                                        d2m = _oc_pc('d2m'); d2s = _oc_pc('d2s')
                                        q1m = _oc_pc('q1m'); q1s = _oc_pc('q1s')
                                        q2m = _oc_pc('q2m'); q2s = _oc_pc('q2s')
                                        fbf.ssub(e, x1m, x1s, x0m, x0s, dxm, dxs)
                                        fbf.ssub(e, sy, zero_c, y0m, y0s, dym, dys)
                                        fbf.ssub(e, y1m, y1s, y0m, y0s, d1m, d1s)
                                        fbf.ssub(e, sx, zero_c, x0m, x0s, d2m, d2s)
                                        fbf.smul(e, dxm, dxs, dym, dys, q1m, q1s)
                                        fbf.smul(e, d2m, d2s, d1m, d1s, q2m, q2s)
                                        fbf.ssub(e, q1m, q1s, q2m, q2s, tm, ts_)
                                        fbf.slt(e, zero_c, zero_c, tm, ts_, out)
                                    # up: !(sy<y0) and sy<y1
                                    u1 = _oc_pc('u1'); u2 = _oc_pc('u2'); uu = _oc_pc('uu')
                                    fbf.slt(e, sy, zero_c, y0m, y0s, u1)
                                    b.not_(u1, T3_T1, T3_T0)
                                    fbf.slt(e, sy, zero_c, y1m, y1s, u2)
                                    b.clear(uu); b.and_(T3_T1, u2, uu, T3_T0)
                                    def subir():
                                        cp = _oc_pc('cp')
                                        cross_pos(cp)
                                        def inc():
                                            fbf.sadd(e, wm, ws, one_c, zero_c,
                                                     wm, ws) if False else None
                                            om = _oc_pc('om'); os_ = _oc_pc('os')
                                            fbf.sadd(e, wm, ws, one_c, zero_c, om, os_)
                                            b.clear(wm); b.copy(om, wm, SCRATCH)
                                            b.clear(ws); b.copy(os_, ws, SCRATCH)
                                        b.if_(cp, inc)
                                    b.if_(uu, subir)
                                    # down: !(sy<y1) and sy<y0
                                    d1 = _oc_pc('d1'); d2 = _oc_pc('d2'); dd = _oc_pc('dd')
                                    fbf.slt(e, sy, zero_c, y1m, y1s, d1)
                                    b.not_(d1, T3_T1, T3_T0)
                                    fbf.slt(e, sy, zero_c, y0m, y0s, d2)
                                    b.clear(dd); b.and_(T3_T1, d2, dd, T3_T0)
                                    def bajar():
                                        cp = _oc_pc('cp2'); neg = _oc_pc('neg')
                                        cross_pos(cp)
                                        # cross < 0: slt(t, zero)
                                        fbf.slt(e, tm, ts_, zero_c, zero_c, cp)
                                        def dec():
                                            om = _oc_pc('om2'); os_ = _oc_pc('os2')
                                            fbf.ssub(e, wm, ws, one_c, zero_c, om, os_)
                                            b.clear(wm); b.copy(om, wm, SCRATCH)
                                            b.clear(ws); b.copy(os_, ws, SCRATCH)
                                        b.if_(cp, dec)
                                    b.if_(dd, bajar)
                                    b.add(ii, 1)
                                    b.sub(cnt, 1)
                                b.while_(cnt, punto)
                                b.add(cc, 1)
                                fx_lt(cc, cc_n, condc)
                            b.while_(condc, contorno)
                            # pintar si wm != 0
                            b.clear(T3_COND0)
                            b.is_nonzero(wm, T3_COND0, T3_T0, SCRATCH)
                            def pinta():
                                idxp = _oc_pc('idxp')
                                b.clear(idxp); mul_loop(yy, Wpx, idxp)
                                b.copy(xx, idxp, SCRATCH)
                                b.clear(TXA_SIDX); b.copy(idxp, TXA_SIDX, SCRATCH)
                                b.clear(TXA_SVAL); b.copy(TX_CIND, TXA_SVAL, SCRATCH)
                                texto.escribir_celda(b, FB_LOG, TXA_SIDX,
                                                     TXA_SVAL, TXA_TMP)
                            b.if_(T3_COND0, pinta)
                            b.add(xx, 1)
                            fx_lt(xx, x1e, T3_COND0)
                        b.while_(T3_COND0, columna)
                        b.add(yy, 1)
                        fx_lt(yy, y1e, condc)
                    b.while_(condc, fila)
                b.if_(tmpc, raster)
            def skip_neg():
                pass
            b.clear(T3_COND0); b.copy(T3_COND1, T3_COND0, SCRATCH)
            b.clear(T3_COND1); b.not_(T3_COND0, T3_COND1, T3_T0)
            b.if_(T3_COND1, no_neg)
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
        # Tr 3 (invisible) y 7 (solo clip, clip de glifo no implementado):
        # no aportan píxeles.
        fskipo = GX_TX_BASE + 1
        b.eq_char(TX_TR, 3, fskip, t0, t1)
        b.eq_char(TX_TR, 7, fskip7, t0, t1)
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

        def corta_no_draw():
            b.clear(fdraw2)

        b.if_(fnd, corta_no_draw)

        def cuerpo():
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
            sx = txn_mul_par((TX_FS_S, TX_FS_M), (TX_TH_S, TX_TH_M),
                             'dj_sx0')
            sxm = txn_par('dj_sxm')
            b.copy(sx[0], sxm[0], SCRATCH)
            txn_div_mag_peq(sx[1], DIEZ, sxm[1])
            sy = txn_par('dj_sy')
            b.copy(TX_FS_S, sy[0], SCRATCH)
            txn_div_mag_peq(TX_FS_M, DIEZ, sy[1])
            # Translacion de Tloc (por defecto 0, TS); la fuente embebida la
            # sustituye por el origen del bbox normalizado (mil-esimas).
            lex = txn_par('dj_lex')
            ley = txn_par('dj_ley')
            b.clear(lex[0]); b.clear(lex[1])
            b.clear(ley[0]); b.clear(ley[1])
            b.copy(TX_TS_S, ley[0], SCRATCH)
            b.copy(TX_TS_M, ley[1], SCRATCH)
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
                htx = txn_mul_par((hs, hem_m), (TX_FS_S, TX_FS_M), 'bx_htx')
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
                                 (TX_FS_S, TX_FS_M), 'bx_fy')
                ts_ex = txn_add_par(fy, (TX_TS_S, TX_TS_M), 'bx_fs')
                tx_copy_sm(lex[0], lex[1], ex[0], ex[1])
                tx_copy_sm(ley[0], ley[1], ts_ex[0], ts_ex[1])

            b.if_(fbox, caja_embebida)
            # Escritura vertical (WMode 1): desplaza el origen del glifo
            # por el vector v=(vx,vy) de /W2//DW2 en espacio de texto.
            fvert = tmp('tnj_vert')
            b.is_nonzero(texto_rt._a('VERTICAL'), fvert, t0, SCRATCH)

            def desplaza_v():
                xoff = txn_mul_par((texto_rt._a('VX_S'),
                                    texto_rt._a('VX_M')),
                                   (sx[0], sx[1]), 'dj_vx')
                yoff = txn_mul_par((texto_rt._a('VY_S'),
                                    texto_rt._a('VY_M')),
                                   (TX_FS_S, TX_FS_M), 'dj_vy')
                nlex = txn_add_par((lex[0], lex[1]), xoff, 'dj_lexv')
                nley = txn_add_par((ley[0], ley[1]), yoff, 'dj_leyv')
                tx_copy_sm(lex[0], lex[1], nlex[0], nlex[1])
                tx_copy_sm(ley[0], ley[1], nley[0], nley[1])

            b.if_(fvert, desplaza_v)
            Tloc = [sxm, (TX_Z0, TX_Z1), (TX_Z0, TX_Z1), sy, lex, ley]
            T = txn_mat_mul(Tloc, TM_PAIRS, 'tnj_t')
            M = txn_mat_mul(T, Cmat, 'tnj_m')

            # min x = e + min(0,8a)+min(0,8c); min y = f+min(0,8b)+min(0,8d)
            def mul8(pair, tag):
                s, m = txn_par(tag)
                b.copy(pair[0], s, SCRATCH)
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
            pintor.emitir_con_pagina(
                b, P_WORK, P_ROWS, ox, oy, cw, ch, ccol,
                TXA_IDX, TXA_VAL, TXA_TMP, Wpx, Hpx,
                P_COND, P_SEL1, P_SEL2)

        b.eq_char(FR_TIPO, _fuentes_rt.TIPO_TYPE3, T3_COND0, T3_T0, T3_T1)
        b.not_(T3_COND0, T3_COND1, T3_T2)

        def cuerpo_elige():
            def guarda_tm_codigo():
                for i, (sc, mc) in enumerate(TM_PAIRS):
                    b.clear(T3_GLYPH_TM + 2 * i)
                    b.copy(sc, T3_GLYPH_TM + 2 * i, SCRATCH)
                    b.clear(T3_GLYPH_TM + 2 * i + 1)
                    b.copy(mc, T3_GLYPH_TM + 2 * i + 1, SCRATCH)
                b.clear(T3_GLYPH_CODE)
                b.copy(TX_STR_BYTE, T3_GLYPH_CODE, SCRATCH)
            def rama_t3():
                guarda_tm_codigo()
                b.set(T3_GEN_PEND, 1)
                b.set(TX_SHOW_PAUSA, 1)
            b.if_(T3_COND0, rama_t3)
            def no_t3():
                b.clear(T3_COND2)
                b.is_nonzero(FR_ACTIVA, T3_COND2, T3_T0, SCRATCH)
                b.eq_char(fuentes_rt.c['FR_KIND'], 2, T3_COND3, T3_T0, T3_T1)
                b.eq_char(fuentes_rt.c['FR_KIND'], 3, T3_COND4, T3_T0, T3_T1)
                b.clear(T3_COND0)
                b.is_nonzero(_FU_L['T_CMAP'], T3_COND0, T3_T0, SCRATCH)
                b.and_(T3_COND4, T3_COND0, T3_T1, T3_T0)
                b.clear(T3_COND4)
                b.move(T3_T1, T3_COND4)
                b.or_(T3_COND3, T3_COND4, T3_COND5, T3_T0)
                b.and_(T3_COND2, T3_COND5, T3_COND3, T3_T0)
                b.not_(T3_COND3, T3_COND4, T3_T0)
                def rama_out():
                    guarda_tm_codigo()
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
        (0, -w1y*FS) con WMode 1 (sin TH ni TC/TW)."""
        fv = tmp('av_fvert')
        t0 = tmp('av_t0')
        b.is_nonzero(texto_rt._a('VERTICAL'), fv, t0, SCRATCH)
        fh = tmp('av_fhoriz')
        b.not_(fv, fh, t0)

        def horizontal():
            prod = txn_mul_par((TX_W0_S, TX_W0_M),
                               (TX_FS_S, TX_FS_M), 'av_prod')
            fesp = tmp('av_fesp')
            t1 = tmp('av_t1')
            b.is_nonzero(texto_rt._a('IS_SPACE'), fesp, t1, SCRATCH)
            fno = tmp('av_fno')
            b.not_(fesp, fno, t1)
            sum1 = txn_add_par(prod, (TX_TC_S, TX_TC_M), 'av_tc')
            # sum + TW si es espacio de un byte
            twsum = txn_add_par(sum1, (TX_TW_S, TX_TW_M), 'av_tw')
            sel = txn_par('av_sel')

            def con_esp():
                txn_copy_par(sel, twsum)
            def sin_esp():
                txn_copy_par(sel, sum1)
            b.if_(fesp, con_esp)
            b.if_(fno, sin_esp)
            tx = txn_mul_par(sel, (TX_TH_S, TX_TH_M), 'av_tx')
            txn_trasladar_tm_tx(tx[0], tx[1])

        def vertical():
            prod = txn_mul_par((texto_rt._a('W1Y_S'),
                                texto_rt._a('W1Y_M')),
                               (TX_FS_S, TX_FS_M), 'av_vprod')
            ty = txn_par('av_vty')
            sm_neg(prod[0], prod[1], ty[0], ty[1])
            p1 = txn_mul_par(ty, (TMC_S, TMC_M), 'av_ve1')
            ne = txn_add_par(p1, (TME_S, TME_M), 'av_ve2')
            p2 = txn_mul_par(ty, (TMD_S, TMD_M), 'av_vf1')
            nf = txn_add_par(p2, (TMF_S, TMF_M), 'av_vf2')
            txn_copy_par((TME_S, TME_M), ne)
            txn_copy_par((TMF_S, TMF_M), nf)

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
                fx_lt(TX_SLEN, TX_CBUF, hay)

                def guarda():
                    b.clear(TXA_SIDX)
                    b.copy(TX_SLEN, TXA_SIDX, SCRATCH)
                    b.clear(TXA_SVAL)
                    b.copy(TX_STR_BYTE, TXA_SVAL, SCRATCH)
                    texto.escribir_celda(b, SBUF_LOG, TXA_SIDX, TXA_SVAL,
                                         TXA_TMP)
                    b.add(TX_SLEN, 1)
                b.if_(hay, guarda)
            b.if_(fnoarr, buffer)

        b.if_(fin, lambda: ocg_solo_visible(en_texto))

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
        """TJ: número en N0 (milésimas de em) -> tx = -adj/1000*FS*TH."""
        if True:
            # magnitude fija del ajuste: N0*256/1000
            t = tmp('tk_t')
            mag = tmp('tk_mag')
            b.clear(t)
            mul_loop(N0, C256, t)
            fx_div_floor(t, P1K, mag)
            b.clear(t)
            p1 = txn_mul_par((SN0, mag), (TX_FS_S, TX_FS_M), 'tk_p1')
            p2 = txn_mul_par(p1, (TX_TH_S, TX_TH_M), 'tk_p2')
            txs = tmp('tk_txs')
            txm = tmp('tk_txm')
            sm_neg(p2[0], p2[1], txs, txm)
            txn_trasladar_tm_tx(txs, txm)

    def txn_op_bt():
        for i in range(6):
            b.clear(TM_PAIRS[i][0])
            b.clear(TM_PAIRS[i][1])
            b.clear(TLM_PAIRS[i][0])
            b.clear(TLM_PAIRS[i][1])
        b.set(TMA_M, FIX)
        b.set(TMD_M, FIX)
        b.set(TLMA_M, FIX)
        b.set(TLMD_M, FIX)
        b.set(TX_IN_TEXT, 1)

    def txn_op_et():
        b.clear(TX_IN_TEXT)
        b.clear(TX_IN_ARRAY)
        b.clear(TX_SLEN)
        texto_rt.reiniciar_codigo()
        b.clear(FR_HI_PEND)

    def txn_op_tf():
        tx_conv(0, TX_FS_S, TX_FS_M)
        b.clear(TX_TFONT)
        # Resuelve la fuente real /Resources /Font /<nombre> en runtime.
        fuentes_rt.seleccionar()
        b.clear(FR_HI_PEND)

    def txn_op_tz():
        vs, vm = txn_par('tz_v')
        tx_conv(0, vs, vm)
        q = tmp('tz_q')
        fx_div_floor(vm, C100, q)
        b.clear(TX_TH_S)
        b.copy(vs, TX_TH_S, SCRATCH)
        b.clear(TX_TH_M)
        b.copy(q, TX_TH_M, SCRATCH)

    def txn_op_tc():
        tx_conv(0, TX_TC_S, TX_TC_M)

    def txn_op_tw():
        tx_conv(0, TX_TW_S, TX_TW_M)

    def txn_op_tl():
        tx_conv(0, TX_TL_S, TX_TL_M)

    def txn_op_ts():
        tx_conv(0, TX_TS_S, TX_TS_M)

    def txn_op_tr():
        s, m = txn_par('tr_v')
        tx_conv(0, s, m)
        fx_div_floor(m, C256, TX_TR)

    def txn_op_td(con_leading=False):
        txs, txm = txn_par('td_tx')
        tys, tym = txn_par('td_ty')
        tx_conv(1, txs, txm)
        tx_conv(0, tys, tym)
        if con_leading:
            nls, nlm = txn_par('td_nl')
            sm_neg(tys, tym, nls, nlm)
            txn_copy_par((TX_TL_S, TX_TL_M), (nls, nlm))
        txn_trasladar_tlm(txs, txm, tys, tym)
        txn_copiar_tlm_a_tm()

    def txn_op_tstar():
        zs, zm = txn_par('ts_z')
        b.clear(zs)
        b.clear(zm)
        tys, tym = txn_par('ts_ty')
        sm_neg(TX_TL_S, TX_TL_M, tys, tym)
        txn_trasladar_tlm(zs, zm, tys, tym)
        txn_copiar_tlm_a_tm()

    def txn_op_tm():
        vals = []
        for i in range(6):
            ss, sm = txn_par('tm_%d' % i)
            tx_conv(5 - i, ss, sm)
            vals.append((ss, sm))
        for i in range(6):
            txn_copy_par(TM_PAIRS[i], vals[i])
            txn_copy_par(TLM_PAIRS[i], vals[i])

    def txn_op_tj():
        txn_flush_inicio()
        b.clear(FR_HI_PEND)

    def txn_op_tick():
        txn_op_tstar()
        txn_flush_inicio()
        b.clear(FR_HI_PEND)

    def txn_op_dquote():
        # " aw ac string : N1=aw (Tw), N0=ac (Tc), T* y Tj
        tx_conv(1, TX_TW_S, TX_TW_M)
        tx_conv(0, TX_TC_S, TX_TC_M)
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
        def flush_s():
            b.clear(SWAIT)
            hclear('f1', 'f2', 't0', 't1', 'aux0', 'sc')
            b.eq_char(C, ord('C'), HC['f1'], HC['t0'], HC['t1'])
            h_not(HC['f1'], HC['f2'])
            b.if_(HC['f2'], lambda: b.set(CMD, 8))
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

        def op_par(cchar, pchar, accion):
            hclear('a', 'b', 'c', 'sc')
            b.eq_char(C, ord(cchar), HC['a'], HC['t0'], HC['t1'])
            b.eq_char(PREV, ord(pchar), HC['b'], HC['t0'], HC['t1'])
            h_and(HC['a'], HC['b'], HC['c'])
            b.if_(HC['c'], accion)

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
        b.if_(Q7, apply_rect)

        b.eq_char(C, ord('q'), Q1, E1, E2)
        b.if_(Q1, push_state)
        b.eq_char(C, ord('Q'), Q1, E1, E2)
        b.if_(Q1, pop_state)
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
            # Con 4 operandos es la curva Bezier `v`; con menos se conserva
            # la extension heredada (v con y = lineto vertical, v sola cierra).
            hlt(CRV_NARGS, C4, HC['f0'])
            b.not_(HC['f0'], HC['f1'], HC['l1'], HC['l2'])
            b.if_(HC['f1'], lambda: b.set(CMD, 12))
            b.if_(HC['f0'], lambda: b.set(CMD, 4))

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
        b.eq_char(C, ord('S'), Q1, E1, E2)
        b.eq_char(PREV, ord('C'), Q2, E3, E4)
        b.not_(Q2, Q3, AN1)
        b.and_(Q1, Q3, Q4, AN1)
        b.if_(Q4, lambda: b.set(SWAIT, 1))
        b.eq_char(C, ord('B'), Q1, E1, E2)
        b.eq_char(C, ord('b'), Q2, E3, E4)
        b.or_(Q1, Q2, Q3, AN1)
        b.if_(Q3, lambda: b.set(CMD, 9))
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
        b.eq_char(C, ord('M'), Q1, E1, E2)
        b.if_(Q1, aplicar_miterlimit)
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
        op_par('h', 's', ejecutar_sh)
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
        b.if_(f_do_ok, ejecutar_do)
        f_cmd_b = tmp('tx_hs_cb')
        f_cmd_run = tmp('tx_hs_cr')
        b.eq_char(C, ord('B'), f_cmd_b, E1, E2)
        b.not_(f_cmd_b, f_cmd_run, AN1)
        b.if_(f_cmd_run, ejecuta_cmd)

    # ------------------------------------------------------------------
    # OCG/runtime: detecta BMC/BDC/EMC en el tokenizador de contenido,
    # evalua /Properties del recurso activo y salta el contenido oculto.
    # ------------------------------------------------------------------
    OCG_C = pars.c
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
        b.clear(out)
        b.clear(ta)
        b.eq_char(cell, int(val), out, ta, tb)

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
        _ocg_eqv(OCG_C['OCG_PREV_HASH'], cp.hash_nombre(b'OC'),
                  f_hash, ta, tb)
        _ocg_dos(f_len, f_hash, f_tag, ta)
        b.clear(OCG_C['OCG_TAG_OC'])
        b.copy(f_tag, OCG_C['OCG_TAG_OC'], SCRATCH)
        b.clear(OCG_C['OCG_VISIBLE'])
        b.set(OCG_C['OCG_VISIBLE'], 1)

        def evaluar_prop():
            preparar_runtime_busqueda()
            pars.emitir_localizar_recurso_runtime(b'Properties', 'RT_RES')

            def prop_ok():
                fk = tmp('ocg_bdc_fk')
                b.clear(fk)
                b.is_zero(OCG_C['RT_KIND'], fk, ta, SCRATCH)

                def es_ref_obj():
                    # OCG u OCMD referenciado en /Properties (evalua /OCGs
                    # y /P si no es un OCG de /OCProperties).
                    pars.emitir_ocg_eval_objeto('RT_OBJ', 'OCG_VISIBLE')
                b.if_(fk, es_ref_obj)

                def es_dict_inline():
                    # Valor directo en /Properties (dict OCMD o dict de
                    # propiedad): e.g. /Prop << /OCGs [...] /P /AllOn >>.
                    pars.emitir_ocg_eval_dict('RT_OBJ', 'OCG_VISIBLE')
                b.clear(fk)
                b.is_nonzero(OCG_C['RT_KIND'], fk, ta, SCRATCH)
                b.if_(fk, es_dict_inline)

            b.if_(OCG_C['RT_OK'], prop_ok)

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

    def ocg_solo_visible(cuerpo):
        t = tmp('ocg_svt')
        b.clear(t)
        b.if_zero(OCG_C['OCG_OCULTO'], cuerpo, t)

    def handle_separator():
        procesar_nombre_contenido()
        ocg_detectar()
        f_vis = tmp('ocg_hs_vis')
        f_noop = tmp('ocg_hs_noop')
        f_run = tmp('ocg_hs_run')
        th = tmp('ocg_hs_th')
        b.clear(f_vis)
        b.clear(th)
        b.is_zero(OCG_C['OCG_OCULTO'], f_vis, th, SCRATCH)
        b.clear(f_noop)
        b.clear(th)
        b.not_(OCG_ESOP, f_noop, th)
        b.clear(f_run)
        b.clear(th)
        b.and_(f_vis, f_noop, f_run, th)
        b.if_(f_run, _handle_separator_normal)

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
        b.if_(G1, lambda: ocg_solo_visible(handle_dot))
        b.if_(G2, lambda: ocg_solo_visible(handle_minus))
        b.if_(G3, tx_iniciar_cadena)
        b.if_(G4, tx_iniciar_hex)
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
                b.copy(NAME_LEN, pars.c['OCG_PREV_LEN'], SCRATCH)
                b.clear(pars.c['OCG_PREV_HASH'])
                b.copy(NAME_HASH, pars.c['OCG_PREV_HASH'], SCRATCH)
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

                b.if_(ISDIG, lambda: ocg_solo_visible(es_digito))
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
        b.if_(f_emite, txn_emitir_byte)
        b.clear(TX_EMITIR)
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
        b.if_(G3, calcular_tamano)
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
        fmalla = ptmp('ap_fmalla')
        fjoin = ptmp('ap_fjoin')
        b.eq_char(slot(k, SKIND), 5, fsh, PT, PT2)
        b.eq_char(slot(k, SKIND), 4, fmalla, PT, PT2)
        b.or_(fsh, fmalla, fjoin, PT)
        b.not_(fjoin, fnosh, PT, PT2)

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
        # se evalua siempre que este activa. La de malla (SKIND=4) lee su alfa
        # en MALLA_ARENA.
        b.if_(fsh, shading_ranura)

        def malla_ranura():
            b.clear(HC['h'])
            pixel_en_clip_slot(k, HC['h'])
            def dentro():
                idx = tmp('ml_ap_idx')
                val = tmp('ml_ap_val')
                tmc = tmp('ml_ap_tmp')
                fl = tmp('ml_ap_fl')
                b.clear(idx); b.clear(tmc)
                b.copy(MESH_PIX, idx, tmc)
                b.clear(tmc)
                b.copy(slot(k, SIMG_OFF), idx, tmc)
                b.clear(tmc)
                b.add(idx, 3)
                b.clear(val)
                inflate.leer_dinamico(b, _malla_rt.MALLA_ARENA_BASE, idx,
                                      val, tmc)
                b.clear(tmc)
                b.is_nonzero(val, fl, tmc, SCRATCH)
                def pinta():
                    for j in range(k + 1):
                        b.clear(BITS + j)
                    b.set(BITS + k + 1, 1)
                    marcar_cov(k)
                b.if_(fl, pinta)
            b.if_(HC['h'], dentro)
        b.if_(fmalla, malla_ranura)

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

                    if con_imagen:
                        def pinta_imagen():
                            b.clear(HC['h'])
                            pixel_en_clip_slot(k, HC['h'])
                            b.if_(HC['h'], lambda: emitir_pixel_imagen(k))

                        b.if_(f_img, pinta_imagen)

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
                            f4 = ptmp('ap_f4')
                            fno = ptmp('ap_fno')
                            b.clear(f4)
                            b.eq_char(slot(k, SKIND), 4, f4, PT, PT2)
                            b.clear(PLT0)
                            b.not_(f4, fno, PLT0)

                            def pinta_malla():
                                idx = tmp('ml_ap_idx')
                                val = tmp('ml_ap_val')
                                tmc = tmp('ml_ap_tmp')
                                fl = tmp('ml_ap_fl')
                                b.clear(idx); b.clear(tmc)
                                b.copy(MESH_PIX, idx, tmc)
                                b.clear(tmc)
                                b.copy(slot(k, SIMG_OFF), idx, tmc)
                                b.clear(tmc)
                                b.add(idx, 3)
                                b.clear(val)
                                inflate.leer_dinamico(b, _malla_rt.MALLA_ARENA_BASE,
                                                      idx, val, tmc)
                                b.clear(tmc)
                                b.is_nonzero(val, fl, tmc, SCRATCH)
                                b.if_(fl, pinta_bit)
                            b.if_(f4, pinta_malla)

                            def normal_cero():
                                en_borde()
                                b.if_(PLT4, pinta_bit)
                            b.if_(fno, normal_cero)
                        b.if_(f2, no_cero_sk)

                    b.if_(f_no, resto_ranura)

                b.if_(f2, activa)

            b.if_(f3, si_left_cero)

        b.is_nonzero(way, slot(k, SF1), t0, t1)
        def cuerpo_way_si_no_sh():
            b.if_(slot(k, SF1), cuerpo_way)
        b.if_(fnosh, cuerpo_way_si_no_sh)

    def emitir_color():
        # Capa de salida por píxel. FB_LOG guarda el índice de paleta + 1
        # para texto (1..64) y + 65 para vectorial (65..128); 0 = vacío.
        texto.leer_celda(b, FB_LOG, TXA_FBPOS, TXA_FBVAL, TXA_TMP)
        t = CAM_T0
        ftext = CAM_T1
        fzero = CAM_T2
        fvec = CAM_T3
        flt65 = CAM_T4
        fla = CAM_T5
        flb = CAM_T6
        flc = CAM_T7
        b.clear(fla); b.clear(flb); b.clear(flc)
        b.lt(TXA_FBVAL, CAM_C65, flt65, fla, flb, flc, scratch=SCRATCH)
        b.clear(t)
        b.not_(flt65, fvec, t, SCRATCH)
        b.clear(t)
        b.is_zero(TXA_FBVAL, fzero, t, SCRATCH)
        b.clear(flb)
        b.not_(fzero, fla, flb, SCRATCH)
        b.clear(flb)
        b.and_(flt65, fla, ftext, flb)

        def pinta_texto():
            b.clear(TXA_PIDX)
            b.copy(TXA_FBVAL, TXA_PIDX, SCRATCH)
            b.sub(TXA_PIDX, 1)
            texto.leer_celda(b, PAL_R_LOG, TXA_PIDX, TXA_PR, TXA_TMP2)
            texto.leer_celda(b, PAL_G_LOG, TXA_PIDX, TXA_PG, TXA_TMP2)
            texto.leer_celda(b, PAL_B_LOG, TXA_PIDX, TXA_PB, TXA_TMP2)
            b.out_cell(TXA_PR)
            b.out_cell(TXA_PG)
            b.out_cell(TXA_PB)

        def pinta_vector_paleta():
            b.clear(TXA_PIDX)
            b.copy(TXA_FBVAL, TXA_PIDX, SCRATCH)
            b.sub(TXA_PIDX, 65)
            texto.leer_celda(b, PAL_R_LOG, TXA_PIDX, TXA_PR, TXA_TMP2)
            texto.leer_celda(b, PAL_G_LOG, TXA_PIDX, TXA_PG, TXA_TMP2)
            texto.leer_celda(b, PAL_B_LOG, TXA_PIDX, TXA_PB, TXA_TMP2)
            b.out_cell(TXA_PR)
            b.out_cell(TXA_PG)
            b.out_cell(TXA_PB)

        def vectores_old():
            def sin_ranura():
                def si_vector():
                    pinta_vector_paleta()

                def si_blanco():
                    print_rgb(b, WR, WG, WB)

                fnv = CAM_T4
                b.clear(t)
                b.not_(fvec, fnv, t, SCRATCH)
                b.if_(fnv, si_blanco)
                b.if_(fvec, si_vector)

            def cadena(k):
                if k >= K:
                    return
                bit = BITS + k + 1

                def pinta(k=k):
                    f4 = tmp('ml_ec_f4')
                    fno = tmp('ml_ec_fno')
                    b.clear(f4)
                    b.eq_char(slot(k, SKIND), 4, f4, PT, PT2)
                    b.clear(PLT0)
                    b.not_(f4, fno, PLT0)

                    def malla():
                        idx = tmp('ml_ec_idx')
                        val = tmp('ml_ec_val')
                        tmc = tmp('ml_ec_tmp')
                        b.clear(idx); b.clear(tmc)
                        b.copy(MESH_PIX, idx, tmc)
                        b.clear(tmc)
                        b.copy(slot(k, SIMG_OFF), idx, tmc)
                        b.clear(tmc)
                        for ch in range(3):
                            if ch:
                                b.add(idx, 1)
                            b.clear(val)
                            inflate.leer_dinamico(b, _malla_rt.MALLA_ARENA_BASE,
                                                  idx, val, tmc)
                            b.out_cell(val)
                    b.if_(f4, malla)

                    def normal():
                        b.out_cell(slot(k, SR))
                        b.out_cell(slot(k, SR) + 1)
                        b.out_cell(slot(k, SR) + 2)
                    b.if_(fno, normal)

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
                        _patron_bf.emitir_color_slot(b, k)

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

        def componer_lum_slot(k):
            """Compone la ranura k con BM /Luminosity sobre el pixel actual.

            Usa las formulas enteras de color_alfa (Lum/SetLum) con un marco
            minimo propio, y mezcla con el alfa efectivo (ca * SMask).
            """
            dst = (TRANS_PIX_R, TRANS_PIX_G, TRANS_PIX_B)
            with _MARCO_MIN.reserva(b, 16) as w:
                eff, f, tmpw = w[0], w[1], w[2]
                b.clear(eff)
                b.copy(slot(k, SK_ALFA), eff, SCRATCH)
                b.clear(f)
                b.copy(slot(k, SK_SMASK), f, SCRATCH)
                def con_smask():
                    trans_bf.emitir_mul255(
                        b, TRANS_W, eff, slot(k, SK_SMASK_VAL), tmpw)
                    b.clear(eff)
                    b.copy(tmpw, eff, SCRATCH)
                b.if_(f, con_smask)
                f2 = w[4]
                b.clear(f2)
                b.copy(eff, f2, SCRATCH)
                def cuerpo():
                    lum, Br, Bg, Bb = w[5], w[6], w[7], w[8]
                    _color_alfa._lum255_celdas(
                        b, _MARCO_MIN, slot(k, SR), slot(k, SG),
                        slot(k, SB), lum)
                    _color_alfa._set_lum_celdas(
                        b, _MARCO_MIN, dst[0], dst[1], dst[2], lum,
                        Br, Bg, Bb)
                    inv = w[9]
                    b.clear(inv)
                    b.set(inv, 255)
                    b.sub_cell(inv, eff, w[10])
                    for ch, Bv in zip(dst, (Br, Bg, Bb)):
                        ta, tb = w[11], w[12]
                        trans_bf.emitir_mul255(b, TRANS_W, eff, Bv, ta)
                        trans_bf.emitir_mul255(b, TRANS_W, inv, ch, tb)
                        b.clear(ch)
                        b.copy(ta, ch, SCRATCH)
                        b.copy(tb, ch, SCRATCH)
                        b.clear(w[13])
                        b.lt(_MARCO_MIN.c('K_255'), ch, w[13],
                             w[14], w[15], ta, scratch=tb)
                        def resta():
                            b.sub_cell(ch, _MARCO_MIN.c('K_255'), w[10])
                        b.if_(w[13], resta)
                b.if_(f2, cuerpo)

        def tabla_slot(k):
            for ch, pix in enumerate((TRANS_PIX_R, TRANS_PIX_G, TRANS_PIX_B)):
                b.clear(TRANS_L_IDX)
                b.copy(pix, TRANS_L_IDX, SCRATCH)
                if ch:
                    b.add(TRANS_L_IDX, 256 * ch)
                val = 768 * k
                while val > 0:
                    paso = min(2000, val)
                    b.add(TRANS_L_IDX, paso)
                    val -= paso
                b.clear(TRANS_L_TMP)
                idx_mod.leer_idx(
                    b, corredor=TRANS_TABLA_CORR,
                    base=TRANS_TABLA_BASE, idx=TRANS_L_IDX,
                    out=pix, tmp=TRANS_L_TMP)

        def vectores_lum():
            b.set(TRANS_PIX_R, 255)
            b.set(TRANS_PIX_G, 255)
            b.set(TRANS_PIX_B, 255)
            for k in range(K):
                b.clear(T_EQ_F)
                b.copy(SFLAG[k], T_EQ_F, SCRATCH)
                def slot_k(k=k):
                    b.clear(T_EQ_T)
                    b.eq_char(slot(k, SK_BLEND), 15, T_EQ_F, T_EQ_T, T_EQ_U)
                    b.clear(T_EQ_T)
                    b.not_(T_EQ_F, T_EQ_T, T_EQ_U)
                    b.if_(T_EQ_F, lambda k=k: componer_lum_slot(k))
                    b.if_(T_EQ_T, lambda k=k: tabla_slot(k))
                b.if_(T_EQ_F, slot_k)
            b.out_cell(TRANS_PIX_R)
            b.out_cell(TRANS_PIX_G)
            b.out_cell(TRANS_PIX_B)

        def vectores_trans():
            b.set(TRANS_PIX_R, 255)
            b.set(TRANS_PIX_G, 255)
            b.set(TRANS_PIX_B, 255)
            b.clear(TRANS_MASK)
            b.copy(COV_MASK, TRANS_MASK, TRANS_SH_TMP)
            b.clear(TRANS_SH_SLOT)
            b.set(TRANS_SH_CNT, K)

            def paso_slot():
                idx_mod.descomponer_pow2(
                    b, anchor=TRANS_SH_ANC, shift=1, val=TRANS_MASK,
                    q=TRANS_SH_Q, rem=TRANS_SH_BIT, kcell=TRANS_SH_KC,
                    flag=TRANS_SH_FL, less=TRANS_SH_LESS, ge=TRANS_SH_GE,
                    t1=TRANS_SH_T1, t2=TRANS_SH_T2, t3=TRANS_SH_T3,
                    t4=TRANS_SH_T4)
                b.clear(TRANS_MASK)
                b.move(TRANS_SH_Q, TRANS_MASK)

                def compone():
                    for ch, pix in enumerate((TRANS_PIX_R, TRANS_PIX_G,
                                              TRANS_PIX_B)):
                        b.clear(TRANS_SH_IDX)
                        b.copy(TRANS_SH_SLOT, TRANS_SH_IDX, TRANS_SH_TMP)
                        if ch:
                            b.add(TRANS_SH_IDX, 256 * ch)
                        b.copy(pix, TRANS_SH_IDX, TRANS_SH_TMP)
                        idx_mod.leer_idx(
                            b, corredor=TRANS_TABLA_CORR,
                            base=TRANS_TABLA_BASE, idx=TRANS_SH_IDX,
                            out=pix, tmp=TRANS_SH_TMP)
                b.if_(TRANS_SH_BIT, compone)
                b.add(TRANS_SH_SLOT, 768)
                b.sub(TRANS_SH_CNT, 1)
            b.while_(TRANS_SH_CNT, paso_slot)
            b.out_cell(TRANS_PIX_R)
            b.out_cell(TRANS_PIX_G)
            b.out_cell(TRANS_PIX_B)

        def vectores():
            tmp_v = ptmp('ec_vt')
            f_sin_tr = ptmp('ec_vz')
            b.clear(tmp_v)
            b.not_(HAY_TRANSP, f_sin_tr, tmp_v)

            def con_trans():
                emitir_vectores_grupo()

            b.if_nonzero_at(HAY_TRANSP, con_trans, tmp_v, SCRATCH)
            b.if_(f_sin_tr, vectores_old)

        fnotext = CAM_T4
        b.clear(t)
        b.not_(ftext, fnotext, t, SCRATCH)
        b.if_(ftext, pinta_texto)
        b.if_(fnotext, vectores)
        b.add(TXA_FBPOS, 1)

    def volcar_slots_canvas():
        """Vuelca por orden las ranuras diferidas a FB_LOG y las vacía.

        Versión compacta previa a un barrido denso: no reemite el bucle de
        píxeles final (imágenes/texto/transparencia) y solo pinta ranuras
        opacas de rectángulo (0/1) y camino (2).  Las de imagen (3) y las
        mezclas se omiten en este volcado.
        """
        def es_lt(a, bv, out):
            b.clear(CAM_T0); b.clear(CAM_T1); b.clear(CAM_T2)
            b.clear(CAM_T3)
            b.lt(a, bv, out, CAM_T0, CAM_T1, CAM_T2, scratch=CAM_T3)

        def es_not(a, out):
            b.clear(CAM_T2); b.clear(CAM_T3)
            b.not_(a, out, CAM_T2, scratch=CAM_T3)

        def es_and(a, bv, out):
            b.clear(CAM_T3)
            b.and_(a, bv, out, CAM_T3)

        def es_or(a, bv, out):
            b.clear(CAM_T3)
            b.or_(a, bv, out, CAM_T3)

        W = CAM_W
        W0, W1, W2, W3, W4, W5, W6, W7 = W[0:8]
        W8, W9, W10, W11, W12, W13, W14 = W[8:15]
        W20, W21, W22, W23 = W[20], W[21], W[22], W[23]

        def cuerpo():
            tfb = CAM_T4
            ftx = CAM_T5
            fz = CAM_T6
            flt = CAM_T7

            def gana(k):
                b.clear(CAM_T3)
                b.clear(TXA_VAL)
                b.copy(slot(k, SPAL), TXA_VAL, CAM_T3)
                b.set(CAM_FLAG, 1)

            def clip_ok(k):
                es_lt(XCOL, slot(k, SK_CLIPX0), W0)
                es_not(W0, W1)
                es_lt(XCOL, slot(k, SK_CLIPX1), W0)
                es_and(W1, W0, W2)
                es_lt(Y, slot(k, SK_CLIPY0), W0)
                es_not(W0, W1)
                es_and(W2, W1, W3)
                es_lt(Y, slot(k, SK_CLIPY1), W0)
                es_and(W3, W0, W20)

            def caja_ok(k):
                es_lt(XCOL, slot(k, SX0), W0)
                es_not(W0, W1)
                b.clear(W2)
                b.copy(slot(k, SX0), W2, SCRATCH)
                b.copy(slot(k, SW), W2, SCRATCH)
                es_lt(XCOL, W2, W0)
                es_and(W1, W0, W3)
                es_lt(Y, slot(k, SY0), W0)
                es_not(W0, W1)
                es_and(W3, W1, W4)
                es_lt(Y, slot(k, SY1), W0)
                es_and(W4, W0, W10)

            def borde_ok(k):
                caja_ok(k)
                # borde: x < SX0+SLWX, x >= SX0+SW-SLWX,
                #        y < SY0+SLWY, y >= SY1-SLWY
                b.clear(W2)
                b.copy(slot(k, SX0), W2, SCRATCH)
                b.copy(slot(k, SLWX), W2, SCRATCH)
                es_lt(XCOL, W2, W6)
                b.clear(W7)
                b.copy(slot(k, SX0), W7, SCRATCH)
                b.copy(slot(k, SW), W7, SCRATCH)
                b.clear(W8)
                b.copy(slot(k, SLWX), W8, SCRATCH)
                b.sub_cell(W7, W8, CAM_T3, CAM_T4)
                es_lt(XCOL, W7, W8)
                es_not(W8, W9)
                es_or(W6, W9, W11)
                b.clear(W2)
                b.copy(slot(k, SY0), W2, SCRATCH)
                b.copy(slot(k, SLWY), W2, SCRATCH)
                es_lt(Y, W2, W12)
                es_or(W11, W12, W13)
                b.clear(W7)
                b.copy(slot(k, SY1), W7, SCRATCH)
                b.clear(W8)
                b.copy(slot(k, SLWY), W8, SCRATCH)
                b.sub_cell(W7, W8, CAM_T3, CAM_T4)
                es_lt(Y, W7, W8)
                es_not(W8, W9)
                es_or(W13, W9, W14)
                es_and(W10, W14, W10 if False else W22)
                b.clear(W10)
                b.copy(W22, W10, SCRATCH)

            b.clear(Y)
            b.clear(ROWCNT)
            b.clear(TXA_FBPOS)
            b.copy(Hpx, ROWCNT, SCRATCH)

            def fila_flush():
                preparar_caminos()
                b.clear(I)
                b.copy(Wpx, I, SCRATCH)
                b.clear(XCOL)

                def pixel_flush():
                    actualizar_clip_pixel_ok(TXA_FBPOS)
                    procesar_caminos()
                    b.clear(CAM_FLAG)
                    for k in range(K):
                        def cuerpo_k(k=k):
                            clip_ok(k)
                            b.eq_char(slot(k, SKIND), 2, W21, PT, PT2)

                            def camino_k(k=k):
                                b.clear(W10)
                                for p in range(MAXP):
                                    b.clear(W6)
                                    b.eq_char(slot(k, SPREF), p, W6, PT, PT2)

                                    def copia_p(p=p):
                                        b.clear(W10)
                                        b.copy(P_COV[p], W10, SCRATCH)

                                    b.if_(W6, copia_p)
                                b.clear(CAM_T4)
                                b.clear(CAM_T0)
                                b.is_nonzero(W10, CAM_T4, CAM_T0, SCRATCH)
                                es_and(W20, CAM_T4, W11)

                                def haz():
                                    gana(k)
                                b.if_(W11, haz)

                            b.if_(W21, camino_k)
                            b.eq_char(slot(k, SKIND), 0, W21, PT, PT2)

                            def rect_k(k=k):
                                caja_ok(k)
                                es_and(W20, W10, W11)

                                def haz():
                                    gana(k)
                                b.if_(W11, haz)

                            b.if_(W21, rect_k)
                            b.eq_char(slot(k, SKIND), 1, W21, PT, PT2)

                            def borde_k(k=k):
                                borde_ok(k)
                                es_and(W20, W10, W11)

                                def haz():
                                    gana(k)
                                b.if_(W11, haz)

                            b.if_(W21, borde_k)

                        b.clear(CAM_T0); b.clear(CAM_T1)
                        b.clear(CAM_T2); b.clear(CAM_T3)
                        b.lt(CI[k], NFORMAS, W23, CAM_T0, CAM_T1,
                             CAM_T2, scratch=CAM_T3)
                        b.if_(W23, cuerpo_k)

                    # Escribe el ganador si la celda no es texto (1..64).
                    texto.leer_celda(b, FB_LOG, TXA_FBPOS, tfb, TXA_TMP)
                    es_lt(tfb, CAM_C65, W0)
                    b.clear(CAM_T2); b.clear(CAM_T3)
                    b.is_zero(tfb, W1, CAM_T2, SCRATCH)
                    es_not(W1, W2)
                    es_and(W0, W2, W3)
                    es_not(W3, W4)
                    es_and(CAM_FLAG, W4, W5)
                    es_and(W5, CLIP_PIX_OK, W6)

                    def escribe():
                        b.set(CAM_FB_USED, 1)
                        texto.escribir_celda(b, FB_LOG, TXA_FBPOS, TXA_VAL,
                                             TXA_TMP)

                    b.if_(W6, escribe)
                    b.sub(I, 1)
                    b.add(XCOL, 1)
                    b.add(TXA_FBPOS, 1)

                b.while_(I, pixel_flush)
                b.add(Y, 1)
                b.sub(ROWCNT, 1)

            b.while_(ROWCNT, fila_flush)
            b.clear(TXA_FBPOS)
            b.clear(Y)
            b.clear(XCOL)
            b.clear(NPATH)
            b.clear(NFORMAS)
            for k in range(K):
                b.clear(slot(k, SY0))
                b.clear(slot(k, SY1))
                b.clear(slot(k, WAY))
                b.clear(slot(k, SKIND))
                b.clear(slot(k, SPREF))
                b.clear(slot(k, WLEFT))
                b.clear(slot(k, WREM))

        b.if_(NFORMAS, cuerpo)

    def paso_pixel():
        actualizar_clip_pixel_ok(TXA_FBPOS)
        for j in range(K + 1):
            b.clear(BITS + j)
        b.set(BITS, 1)
        # COV_MASK/SFLAG solo se usan para componer transparencia; en paginas
        # opacas se evitan 17 limpiezas por píxel.
        f_tr = ptmp('pp_ftr')
        b.is_nonzero(HAY_TRANSP, f_tr, ptmp('pp_ttr'), SCRATCH)

        def limpia_trans():
            b.clear(COV_MASK)
            for kk in range(K):
                b.clear(SFLAG[kk])

        b.if_(f_tr, limpia_trans)
        f_cam = ptmp('pp_fcam')
        b.is_nonzero(P_ANY, f_cam, ptmp('pp_tcam'), SCRATCH)
        b.if_(f_cam, procesar_caminos)
        sh_ge = ptmp('sh_geval')
        def evalua_sh():
            sh_gen.emitir_evaluar_pixel(XCOL, Y)
        b.if_nonzero(pars.c['SH_ACT'], evalua_sh, sh_ge)
        for k in range(K):
            actualizar_ranura(k)
        emitir_color()
        _patron_bf.fase_avanzar_pixel(b)
        b.add(MESH_PIX, 4)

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
        fila_actual()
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
    # --- anotaciones runtime BF: iterador de anot_runtime, /AP de anot_ap_bf
    # y apariencias generadas de widgets/anotaciones sin /AP con
    # anot_bridge_bf + anot_widgets_bf.  Nada se precomputa en Python.
    modo_anot = ('impresion' if str(cfg.get('modo_anotaciones', 'pantalla'))
                 == 'impresion' else 'pantalla')
    modo_anot_imp = 1 if modo_anot == 'impresion' else 0
    anot_ap = anot_ap_bf.AnotAPBF(
        b, pars,
        cfg={
            'd_work': D_WORK, 'd_op': D_OP,
            'd_scalex': D_SCALEX, 'd_scaley': D_SCALEY,
            'wpx': Wpx, 'hpx': Hpx,
            'clip': (CLIP_X0, CLIP_Y0, CLIP_X1, CLIP_Y1),
            'tx_clip_flag': TX_CLIP_ACTIVO,
            'form_content_max': FORM_CONTENT_MAX,
        },
        modo=modo_anot,
        ap_orden=cfg.get('ap_orden'),
        presupuesto=int(cfg.get('presupuesto_anotaciones', 512)))
    lay_w = anot_widgets_bf.layout_para_lector({
        'base_regs': ANOT_REG_BASE,
        'stride': anot_widgets_bf.TAM_REGISTRO,
        'max_anots': 1,
        'fb_log': FB_LOG,
        'pal_r': PAL_R_LOG, 'pal_g': PAL_G_LOG, 'pal_b': PAL_B_LOG,
        'pal_max': PAL_MAX,
        'ncol': TX_NCOL,
        'wpx': Wpx, 'hpx': Hpx,
        'work': ANOT_WORK_BASE,
        'a_idx': ANOT_DIN_BASE, 'a_val': ANOT_DIN_BASE + 1,
        'a_out': ANOT_DIN_BASE + 2, 'a_tmp': ANOT_DIN_BASE + 3,
        'presupuesto': None,
        'esc_pt100': None,
        'media_w': PW,
        'modo_impresion': bool(modo_anot_imp),
    })
    geom_br = {'d_work': D_WORK, 'd_scalex': D_SCALEX,
               'd_scaley': D_SCALEY, 'wpx': Wpx, 'hpx': Hpx}
    puente_w = anot_bridge_bf.PuenteWidgetsBF(
        b, pars, pars.an, anot_ap, lay_w, geom_br)
    firmas_anot = firmas_bf.FirmasBF(pars.an)
    LOOP_GO = pars.nueva('ANOT_LOOP_GO')
    LOOP_HAY = pars.nueva('ANOT_LOOP_HAY')
    LOOP_VIS = pars.nueva('ANOT_LOOP_VIS')
    LOOP_OC = pars.nueva('ANOT_LOOP_OC')
    LOOP_MODO = pars.nueva('ANOT_MODO_IMP')
    LOOP_IFC = pars.nueva('ANOT_LOOP_IFC')
    LOOP_A = pars.nueva('ANOT_LOOP_A')
    LOOP_B = pars.nueva('ANOT_LOOP_B')
    LOOP_C = pars.nueva('ANOT_LOOP_C')
    LOOP_C2 = pars.nueva('ANOT_LOOP_C2')
    LOOP_D = pars.nueva('ANOT_LOOP_D')

    def lf_if(cell, body):
        b.clear(LOOP_IFC)
        b.clear(LOOP_C)
        b.copy(cell, LOOP_IFC, LOOP_C)
        b.if_(LOOP_IFC, body)

    def anot_preparar():
        push_state()
        # CTM del lector a identidad para que /Rect (espacio usuario por
        # defecto) no herede un cm desequilibrado del contenido de pagina.
        for _i in range(6):
            digitos.poner(b, D_CTM[_i], 1 if _i in (0, 3) else 0,
                          d=D_D, f=D_F)
        d_sincronizar_ctm_legado()
        apply_cm()       # concatena D_OP (matriz total del AP) por la izquierda
        _patron_bf.empujar_ctm_defecto(b, D_CTM)
        for dst_clip, src_clip in (
                (CLIP_X0, anot_ap.A('CX0')), (CLIP_Y0, anot_ap.A('CY0')),
                (CLIP_X1, anot_ap.A('CX1')), (CLIP_Y1, anot_ap.A('CY1'))):
            b.clear(dst_clip)
            b.copy(src_clip, dst_clip, SCRATCH)
        b.set(TX_CLIP_ACTIVO, 1)
        # /CA (opacidad) y /BM (modo de mezcla) de la anotacion sobre su /AP.
        # A_CA viene en 1/1000 (1000 = opaco); se convierte a 0..255.
        pars.an.leer_campo(_anot_rt.A_CA, 'BVAL')
        digitos.de_entero(b, pars.c['AN_BVAL'], anot_ap.tmpx, D_WORK,
                          d=12, f=4)
        digitos.multiplicar_entero(b, anot_ap.tmpx, 255, anot_ap.tmpy,
                                   D_WORK, d=12)
        digitos.desplazar_decimal(b, anot_ap.tmpy, -3, anot_ap.tmpx,
                                  D_WORK, d=12)
        b.clear(LOOP_A)
        b.clear(LOOP_B)
        digitos.a_entero(b, anot_ap.tmpx, LOOP_A, LOOP_B, D_WORK,
                         d=12, f=4, modo='medio')
        b.clear(CA_FILL)
        b.copy(LOOP_B, CA_FILL, SCRATCH)
        b.clear(CA_STROKE)
        b.copy(LOOP_B, CA_STROKE, SCRATCH)
        pars.an.leer_campo(_anot_rt.A_BM, 'BVAL')
        b.clear(BLEND_ID)
        b.copy(pars.c['AN_BVAL'], BLEND_ID, SCRATCH)
        # guardar el estado padre en el slot 0 (F_DEPTH debe ser 0 aqui)
        _con_depth(_guardar_clave_stack)
        _con_depth(_guardar_slot)
        # activar el Form del AP como contenido en curso
        b.set(F_DEPTH, 1)
        b.clear(F_CUR_RES)
        b.copy(anot_ap.A('FORM_RES'), F_CUR_RES, SCRATCH)
        b.clear(F_CUR_OBJ)
        b.copy(anot_ap.A('STREAM_OFF'), F_CUR_OBJ, SCRATCH)
        b.clear(F_CUR_OFF)
        b.clear(P_POS)
        b.clear(P_REM)
        b.copy(anot_ap.A('FORM_LEN_AP'), P_REM, SCRATCH)
        b.clear(F_CAP_ACT)
        b.clear(F_CAP_OK)
        b.clear(F_CAP_LEN)

    def fin_pagina_anotaciones():
        for _c in (LOOP_GO, LOOP_HAY, LOOP_VIS, LOOP_OC, LOOP_IFC, LOOP_A,
                   LOOP_B, LOOP_C, LOOP_C2, LOOP_D):
            b.clear(_c)
        b.clear(LOOP_MODO)
        if modo_anot_imp:
            b.set(LOOP_MODO, 1)
        b.set(LOOP_GO, 1)

        def vuelta():
            b.clear(LOOP_GO)
            pars.an.emitir_siguiente('ANOT_LOOP_HAY')

            def con_hay():
                pars.an.emitir_es_visible('ANOT_MODO_IMP', 'ANOT_LOOP_VIS')
                # OCG/OCMD: una anotacion con /OC oculto no se pinta.
                pars.an.emitir_es_visible_oc('ANOT_LOOP_OC')
                b.clear(LOOP_D)
                b.clear(LOOP_C)
                b.and_(LOOP_VIS, LOOP_OC, LOOP_D, LOOP_C)
                b.clear(LOOP_VIS)
                b.clear(LOOP_C)
                b.copy(LOOP_D, LOOP_VIS, LOOP_C)
                b.clear(LOOP_D)

                def con_vis():
                    # firmas /FT /Sig: metadatos y resumen de apariencia en
                    # runtime BF (solo si /AP /N no esta o no vale)
                    firmas_anot.emitir_firmas_actual()
                    # descartar Popup (igual que el render /AP)
                    pars.an.leer_campo(_anot_rt.A_SUBTIPO, 'BVAL')
                    b.clear(LOOP_A)
                    b.clear(LOOP_C)
                    b.copy(pars.c['AN_BVAL'], LOOP_A, LOOP_C)
                    b.clear(LOOP_B)
                    b.clear(LOOP_C)
                    b.clear(LOOP_C2)
                    b.eq_char(LOOP_A, _anot_rt.SUB_POPUP, LOOP_B,
                              LOOP_C, LOOP_C2)
                    b.clear(LOOP_C)
                    b.clear(LOOP_C2)
                    b.not_(LOOP_B, LOOP_A, LOOP_C, LOOP_C2)

                    def es_popup():
                        b.set(LOOP_GO, 1)

                    def procesa():
                        # /NeedAppearances true: los widgets regeneran su
                        # apariencia (no se usa el /AP existente).
                        b.clear(LOOP_D)
                        b.clear(LOOP_C)
                        b.clear(LOOP_C2)
                        b.eq_char(LOOP_A, _anot_rt.SUB_WIDGET, LOOP_D,
                                  LOOP_C, LOOP_C2)
                        b.clear(LOOP_B)
                        b.clear(LOOP_C)
                        b.clear(LOOP_C2)
                        b.is_zero(pars.c['AN_NEEDAPP'], LOOP_B,
                                  LOOP_C, LOOP_C2)
                        # LOOP_C = not widget
                        b.clear(LOOP_A)
                        b.clear(LOOP_C)
                        b.clear(LOOP_C2)
                        b.not_(LOOP_D, LOOP_C, LOOP_C2, LOOP_A)
                        b.clear(LOOP_C2)
                        b.or_(LOOP_B, LOOP_C, LOOP_D, LOOP_C2)
                        # LOOP_D = usar /AP (needapp==0 or no widget)

                        def con_ap():
                            # fijar ANOT_OFF/ANOT_OBJ de anot_ap_bf con la ACT
                            pars.an.leer_campo(_anot_rt.A_OFFSET, 'BVAL')
                            b.clear(LOOP_C)
                            b.copy(pars.c['AN_BVAL'], anot_ap.A('OFF'),
                                   LOOP_C)
                            pars.an.leer_campo(_anot_rt.A_OBJNUM, 'BVAL')
                            b.clear(LOOP_C)
                            b.copy(pars.c['AN_BVAL'], anot_ap.A('OBJ'),
                                   LOOP_C)
                            anot_ap.emitir_procesar_actual(anot_preparar)

                        def sin_ap():
                            b.clear(anot_ap.A('LISTO'))

                        b.clear(LOOP_B)
                        b.clear(LOOP_C)
                        b.copy(LOOP_D, LOOP_C, LOOP_B)
                        b.if_(LOOP_C, con_ap)
                        b.clear(LOOP_B)
                        b.clear(LOOP_C)
                        b.clear(LOOP_C2)
                        b.not_(LOOP_D, LOOP_C, LOOP_B, LOOP_C2)
                        b.if_(LOOP_C, sin_ap)
                        # si no hay /AP valido (LISTO=0): generar widget y
                        # seguir con la siguiente anotacion
                        b.clear(LOOP_A)
                        b.clear(LOOP_C)
                        b.clear(LOOP_C2)
                        b.is_zero(anot_ap.A('LISTO'), LOOP_A,
                                  LOOP_C, LOOP_C2)

                        def genera_widget():
                            puente_w.emitir_cargar_registro()
                            # si es una firma, copiar el resumen multilinea
                            # al registro (BUF_CONTENTS/LEN_CONTENTS) antes
                            # de pintar; /AP /N ya se probo arriba.
                            fs_cond = firmas_bf.addr('EXTRA')
                            fs_tmp = pars.an.c['Z0']
                            b.clear(fs_cond)
                            b.clear(fs_tmp)
                            b.copy(firmas_bf.addr('ES_SIG'), fs_cond, fs_tmp)
                            def volcar_firma():
                                firmas_anot.emitir_volcar_registro(b, lay_w)
                            b.if_(fs_cond, volcar_firma)
                            anot_widgets_bf.emitir_widgets_bf(b, lay_w)
                            b.set(LOOP_GO, 1)
                        b.if_(LOOP_A, genera_widget)

                    b.if_(LOOP_B, es_popup)
                    b.if_(LOOP_A, procesa)

                lf_if(LOOP_VIS, con_vis)
                # si no es visible: pasar a la siguiente
                b.clear(LOOP_A)
                b.clear(LOOP_C)
                b.clear(LOOP_C2)
                b.not_(LOOP_VIS, LOOP_A, LOOP_C, LOOP_C2)

                def salta():
                    b.set(LOOP_GO, 1)
                b.if_(LOOP_A, salta)

            b.clear(LOOP_B)
            b.clear(LOOP_C)
            b.copy(LOOP_HAY, LOOP_B, LOOP_C)
            b.if_(LOOP_B, con_hay)
            # Si la anotacion actual no era valida (HAY=0) pero quedan mas
            # (FIN=0), seguir con la siguiente.
            b.clear(LOOP_A)
            b.clear(LOOP_C)
            b.clear(LOOP_C2)
            b.is_zero(LOOP_HAY, LOOP_A, LOOP_C, LOOP_C2)
            b.clear(LOOP_B)
            b.clear(LOOP_C)
            b.clear(LOOP_C2)
            b.is_nonzero(pars.c['AN_FIN'], LOOP_B, LOOP_C, LOOP_C2)
            b.clear(LOOP_C)
            b.clear(LOOP_C2)
            b.clear(LOOP_D)
            b.not_(LOOP_B, LOOP_C, LOOP_C2, LOOP_D)
            b.clear(LOOP_D)
            b.and_(LOOP_A, LOOP_C, LOOP_B, LOOP_D)
            def siguiente_invalida():
                b.set(LOOP_GO, 1)
            b.if_(LOOP_B, siguiente_invalida)

        b.while_(LOOP_GO, vuelta)
        # Fin de anotaciones: si no quedo un Form /AP activo (F_DEPTH==0),
        # terminar la pagina.
        b.clear(LOOP_A)
        b.clear(LOOP_C)
        b.copy(F_DEPTH, LOOP_A, LOOP_C)
        b.clear(LOOP_C)
        b.clear(LOOP_C2)
        b.is_zero(LOOP_A, LOOP_B, LOOP_C, LOOP_C2)
        b.if_(LOOP_B, lambda: b.clear(LEYENDO))

    b.clear(C_MODO)
    def modo_parseado():
        b.set(C_MODO, 1)
        b.set(EN_CONTENIDO, 1)
        b.clear(pars.c['POS'])
        # Estado grafico inicial de cada pagina (remates, guiones, puntos).
        b.clear(LCAP)
        b.set(DASH_ALFA, 255)
        b.clear(DASH_SUB)
        b.clear(DA_EN)
        b.clear(DA_OPEN)
        b.clear(DA_PAR)
        b.clear(DA_FRACD)
        b.clear(PTO_VALID)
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
        b.clear(GX_DASH_N)
        b.clear(GX_DASH_REAL)
        b.clear(GX_DASH_PHASE_PX)
        for cc in GX_DASH_PXD:
            b.clear(cc)
    b.if_(HF1, modo_parseado)
    b.clear(C_PARS)
    b.clear(C_REM)
    b.copy(P_CLEN, C_REM, SCRATCH)
    b.clear(C_SPACE)
    b.set(LEYENDO, 1)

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
            b.is_zero(F_DEPTH, f0, ft, SCRATCH)          # profundidad 0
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
            fref = cs_cond_refill()
            b.if_(fref, lambda: pars.emitir_cs_reabastecer())
            b.clear(HVAL)
            b.copy(C_REM, HVAL, SCRATCH)
            b.is_nonzero(HVAL, HF2, PLT0, PLT1)
            def queda():
                b.clear(HVAL)
                b.copy(F_DEPTH, HVAL, SCRATCH)
                b.is_zero(HVAL, HF2, PLT0, PLT1)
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
                b.copy(F_DEPTH, HVAL, SCRATCH)
                b.is_nonzero(HVAL, HF4, PLT2, PLT3)
                b.if_(HF4, forma)
            b.if_(HF2, queda)
            b.clear(HVAL)
            b.copy(C_HAVE, HVAL, SCRATCH)
            b.is_zero(HVAL, HF3, PLT2, PLT3)
            def agotado():
                # 1) Fin de pagina solo si la profundidad es 0 (mismo
                #    tratamiento de espacios y endstream que v0.13).
                b.clear(HVAL)
                b.copy(F_DEPTH, HVAL, SCRATCH)
                b.is_zero(HVAL, HF4, PLT0, PLT1)
                def fin_pagina():
                    b.clear(HVAL)
                    b.copy(C_SPACE, HVAL, SCRATCH)
                    b.is_zero(HVAL, HF5, PLT0, PLT1)
                    def espacio():
                        b.set(C, 32)
                        b.set(C_HAVE, 1)
                        b.set(C_SPACE, 1)
                    b.if_(HF5, espacio)
                    b.is_nonzero(C_SPACE, HF5, PLT2, PLT3)
                    b.if_(HF5, fin_pagina_anotaciones)
                b.if_(HF4, fin_pagina)
                # 2) Si hay un Form abierto, inyectar un espacio final
                #    (para volcar f/g/s/B pendientes con el color/estado del
                #    Form) y solo entonces cerrarlo y volver al padre.
                b.clear(HVAL)
                b.copy(F_DEPTH, HVAL, SCRATCH)
                b.is_nonzero(HVAL, HF4, PLT2, PLT3)
                def form_agotado():
                    b.clear(HF4)
                    b.copy(C_SPACE, HF4, SCRATCH)
                    def ya_espacio():
                        b.clear(C_SPACE)
                        cerrar_form()
                    b.if_(HF4, ya_espacio)
                    b.is_zero(C_SPACE, HF4, PLT2, PLT3)
                    def inyecta():
                        b.set(C, 32)
                        b.set(C_HAVE, 1)
                        b.set(C_SPACE, 1)
                    b.if_(HF4, inyecta)
                b.if_(HF4, form_agotado)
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
        def procesa_byte():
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
        # 1) CharProc Type3 diferido (una sola emision del codigo pesado).
        b.clear(T3_HECHO)
        b.clear(T3_COND0)
        b.is_nonzero(T3_GEN_PEND, T3_COND0, T3_COND1, SCRATCH)
        def pend():
            b.set(T3_HECHO, 1)
            b.clear(T3_GEN_PEND)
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
        # 2) Reanudar la cadena Tj pausada si ya cerro el pseudo-Form.
        b.clear(T3_COND0)
        b.is_zero(T3_HECHO, T3_COND0, T3_COND1, SCRATCH)
        def mira_resume():
            b.clear(T3_COND0)
            b.is_nonzero(TX_SHOW_PEND, T3_COND0, T3_COND1, SCRATCH)
            b.clear(T3_T0)
            b.copy(F_DEPTH, T3_T0, SCRATCH)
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
    b.while_(LEYENDO, cuerpo_unico)

    def escanear_transparencia():
        """HAY_TRANSP=1 si alguna ranura tiene alfa, blend o SMask."""
        b.clear(HAY_TRANSP)
        b.clear(HAY_LUM)

        def marca():
            b.set(HAY_TRANSP, 1)
        for k in range(K):
            b.clear(T_EQ_T)
            b.eq_char(slot(k, SK_BLEND), 15, T_EQ_F, T_EQ_T, T_EQ_U)
            def marca_lum():
                b.set(HAY_LUM, 1)
            b.if_(T_EQ_T, marca_lum)
            b.clear(T_EQ_T)
            b.eq_char(slot(k, SK_ALFA), 255, T_EQ_F, T_EQ_T, T_EQ_U)
            b.not_(T_EQ_F, T_EQ_T, T_EQ_U)
            b.if_(T_EQ_T, marca)
            b.clear(T_EQ_T)
            b.eq_char(slot(k, SK_BLEND), 0, T_EQ_F, T_EQ_T, T_EQ_U)
            b.not_(T_EQ_F, T_EQ_T, T_EQ_U)
            b.if_(T_EQ_T, marca)
            b.clear(T_EQ_T)
            b.eq_char(slot(k, SK_SMASK), 0, T_EQ_F, T_EQ_T, T_EQ_U)
            b.not_(T_EQ_F, T_EQ_T, T_EQ_U)
            b.if_(T_EQ_T, marca)
            b.is_nonzero(slot(k, SK_GRUPO), T_EQ_F, T_EQ_U, SCRATCH)
            def marca_grupo():
                b.set(HAY_TRANSP, 1)
                b.set(HAY_GRUPO, 1)
            b.if_(T_EQ_F, marca_grupo)

    def generar_tablas_transparencia():
        """Precalcula tablas de composicion por ranura en la region lineal."""
        b.clear(T_BASE)
        b.clear(T_K)
        b.set(T_KC, K)

        def copia_meta(kk):
            for dst, src in (
                    (T_CUR_SRC[0], slot(kk, SR)),
                    (T_CUR_SRC[1], slot(kk, SG)),
                    (T_CUR_SRC[2], slot(kk, SB)),
                    (T_CUR_ALFA, slot(kk, SK_ALFA)),
                    (T_CUR_BLEND, slot(kk, SK_BLEND)),
                    (T_CUR_SMF, slot(kk, SK_SMASK)),
                    (T_CUR_SMV, slot(kk, SK_SMASK_VAL))):
                b.clear(dst)
                b.copy(src, dst, T_TMP)

        def kloop():
            for kk in range(K):
                b.clear(T_EQ_T)
                b.eq_char(T_K, kk, T_EQ_F, T_EQ_T, T_EQ_U)
                b.if_(T_EQ_F, lambda kk=kk: copia_meta(kk))
            b.clear(T_V)
            b.set(T_VC, 256)

            def vloop():
                for bg in T_BG:
                    b.clear(bg)
                    b.copy(T_V, bg, T_TMP)
                trans_bf.emitir_componer_slot(
                    b, TRANS_W, T_BG, T_CUR_SRC, T_CUR_ALFA,
                    T_CUR_BLEND, T_CUR_SMF, T_CUR_SMV)
                for ch in range(3):
                    b.clear(T_CUR)
                    b.copy(T_BASE, T_CUR, T_TMP)
                    b.copy(T_V, T_CUR, T_TMP)
                    if ch:
                        b.add(T_CUR, 256 * ch)
                    idx_mod.escribir_idx(
                        b, corredor=TRANS_TABLA_CORR,
                        base=TRANS_TABLA_BASE, idx=T_CUR,
                        val=T_BG[ch], tmp=T_TMP)
                b.add(T_V, 1)
                b.sub(T_VC, 1)
            b.while_(T_VC, vloop)
            b.add(T_BASE, 768)
            b.add(T_K, 1)
            b.sub(T_KC, 1)
        b.while_(T_KC, kloop)

    # ------------------------------------------------------------------
    # Compositor por pixel de grupos de transparencia (pila RGBA real)
    # ------------------------------------------------------------------
    def _igual_celdas(a, c, out):
        t = [ntmp('tgr_eq%d' % i) for i in range(6)]
        b.lt(a, c, t[0], t[1], t[2], t[3], scratch=t[4])
        b.clear(t[1]); b.clear(t[2]); b.clear(t[3]); b.clear(t[4])
        b.lt(c, a, t[1], t[2], t[3], t[4], scratch=t[5])
        b.or_(t[0], t[1], t[2], t[3])
        b.clear(t[3])
        b.not_(t[2], out, t[3])

    def _tgr_lt(a, c, out):
        t = [ntmp('tgr_lt%d' % i) for i in range(4)]
        b.lt(a, c, out, t[0], t[1], t[2], scratch=t[3])

    def _rec_leer(campo, out):
        b.clear(TGR_IDX)
        b.copy(TGR_PTR, TGR_IDX, TGR_CALC_TMP)
        if campo:
            b.add(TGR_IDX, campo)
        _tabla_leer(TRANS_REC_BASE, TRANS_REC_CORR, TGR_IDX, out)

    def _copiar_cur_a(dst):
        for src, d in zip((TGR_CUR_R, TGR_CUR_G, TGR_CUR_B, TGR_CUR_A),
                          dst):
            b.clear(d)
            b.copy(src, d, TGR_CALC_TMP)

    def _copiar_a_cur(src):
        for s, d in zip(src, (TGR_CUR_R, TGR_CUR_G, TGR_CUR_B,
                              TGR_CUR_A)):
            b.clear(d)
            b.copy(s, d, TGR_CALC_TMP)

    def _ancestro(target, tdepth, depth, out):
        """out = ancestro de `target` a profundidad `depth` (depth<=tdepth)."""
        b.clear(out)
        b.copy(target, out, TGR_CALC_TMP)
        b.clear(TGR_STEPS)
        b.copy(tdepth, TGR_STEPS, TGR_CALC_TMP)
        b.sub_cell(TGR_STEPS, depth, TGR_CALC_TMP)
        def paso():
            _grupo_leer(out, GN_PADRE, TGR_PARENT)
            b.clear(out)
            b.copy(TGR_PARENT, out, TGR_CALC_TMP)
            b.sub(TGR_STEPS, 1)
        b.while_(TGR_STEPS, paso)

    def emitir_pop_grupo():
        """Cierra el grupo en la cima de la pila del pixel y lo compone
        sobre el buffer RGBA premultiplicado del padre guardado."""
        node = ntmp('tgr_pop_node')
        isos = ntmp('tgr_pop_iso')
        alfa = ntmp('tgr_pop_alfa')
        modo = ntmp('tgr_pop_modo')
        smk = ntmp('tgr_pop_smk')
        smv = ntmp('tgr_pop_smv')
        factor = ntmp('tgr_pop_f')
        pdep = ntmp('tgr_pop_pd')
        fsm = ntmp('tgr_pop_fsm')
        # nodo en la cima: pila[depth].node (campo 4)
        _stack_leer(TGR_DEPTH, 4, node)
        # padre en depth-1
        b.clear(pdep); b.copy(TGR_DEPTH, pdep, TGR_CALC_TMP)
        b.sub(pdep, 1)
        for campo, dst in ((0, TGR_DR), (1, TGR_DG), (2, TGR_DB),
                           (3, TGR_DA)):
            _stack_leer(pdep, campo, dst)
        _grupo_leer(node, GN_ALFA, alfa)
        _grupo_leer(node, GN_MODO, modo)
        _grupo_leer(node, GN_SMASK, smk)
        _grupo_leer(node, GN_SMVAL, smv)
        b.clear(factor); b.copy(alfa, factor, TGR_CALC_TMP)
        f_zero = ntmp('tgr_pop_k0')
        f_const = ntmp('tgr_pop_k1')
        f_nz = ntmp('tgr_pop_knz')
        f_nc = ntmp('tgr_pop_knc')
        f_grad = ntmp('tgr_pop_kg')
        b.is_zero(smk, f_zero, TGR_CALC_TMP, SCRATCH)
        b.eq_char(smk, 1, f_const, TGR_CALC_TMP, SCRATCH)
        b.not_(f_zero, f_nz, TGR_CALC_TMP, SCRATCH)
        b.not_(f_const, f_nc, TGR_CALC_TMP, SCRATCH)
        b.and_(f_nz, f_nc, f_grad, TGR_CALC_TMP)
        def con_const():
            _color_alfa._mul255(b, _MARCO_MIN, factor, smv, factor)
        def con_grad():
            desc1 = ntmp('tgr_pop_d1')
            mval = ntmp('tgr_pop_mv')
            b.clear(desc1); b.copy(smk, desc1, TGR_CALC_TMP)
            b.sub(desc1, 1)
            _sm_rt.emitir_evaluar_mascara(b, desc1, XCOL, Y, mval)
            _color_alfa._mul255(b, _MARCO_MIN, factor, mval, factor)
        b.if_(f_const, con_const)
        b.if_(f_grad, con_grad)
        _tr_bf.emitir_componer_premul(
            b, _MARCO_MIN, [TGR_DR, TGR_DG, TGR_DB, TGR_DA],
            [TGR_CUR_R, TGR_CUR_G, TGR_CUR_B], TGR_CUR_A,
            factor, modo)
        _copiar_a_cur([TGR_DR, TGR_DG, TGR_DB, TGR_DA])
        b.sub(TGR_DEPTH, 1)

    def _sincronizar_grupo_objetivo():
        """Lleva la pila de grupos del pixel hasta el grupo del slot
        (TGR_TARGET, profundidad TGR_TDEPTH): cierra grupos hasta el ancestro
        comun y abre los hijos aislados/no aislados que falten."""
        # 1) bajar hasta profundidad <= objetivo
        b.set(TGR_T1, 1)
        def bajar_nivel():
            b.clear(TGR_T1)
            _tgr_lt(TGR_TDEPTH, TGR_DEPTH, TGR_FL)
            def haz():
                emitir_pop_grupo()
                b.set(TGR_T1, 1)
            b.if_(TGR_FL, haz)
        b.while_(TGR_T1, bajar_nivel)
        # 2) cerrar hasta que la cima sea el ancestro del objetivo
        def buscar_lca():
            b.clear(TGR_T1)
            _tgr_lt(TGR_T1, TGR_DEPTH, TGR_FL)
            def con_niveles():
                _ancestro(TGR_TARGET, TGR_TDEPTH, TGR_DEPTH, TGR_ANC)
                _stack_leer(TGR_DEPTH, 4, TGR_CHILD)
                _igual_celdas(TGR_CHILD, TGR_ANC, TGR_T6)
                b.clear(TGR_FL)
                b.not_(TGR_T6, TGR_FL, TGR_T2)
                def diferentes():
                    emitir_pop_grupo()
                    b.set(TGR_T1, 1)
                b.if_(TGR_FL, diferentes)
            b.if_(TGR_FL, con_niveles)
        b.set(TGR_T1, 1)
        b.while_(TGR_T1, buscar_lca)
        # 3) abrir hasta la profundidad objetivo
        b.set(TGR_T1, 1)
        def subir_nivel():
            b.clear(TGR_T1)
            b.clear(TGR_FL)
            _tgr_lt(TGR_DEPTH, TGR_TDEPTH, TGR_FL)
            def abre():
                # nuevo nodo hijo del objetivo a next_depth = depth+1
                nd = ntmp('tgr_push_nd')
                b.clear(nd); b.copy(TGR_DEPTH, nd, TGR_CALC_TMP)
                b.add(nd, 1)
                child = ntmp('tgr_push_child')
                b.clear(child); b.copy(TGR_TARGET, child, TGR_CALC_TMP)
                steps = ntmp('tgr_push_st')
                b.clear(steps); b.copy(TGR_TDEPTH, steps, TGR_CALC_TMP)
                b.sub_cell(steps, nd, TGR_CALC_TMP)
                def sube():
                    _grupo_leer(child, GN_PADRE, TGR_PARENT)
                    b.clear(child); b.copy(TGR_PARENT, child, TGR_CALC_TMP)
                    b.sub(steps, 1)
                b.while_(steps, sube)
                # guardar buffer del padre en stack[depth] (campos 0..3)
                for campo, src in ((0, TGR_CUR_R), (1, TGR_CUR_G),
                                   (2, TGR_CUR_B), (3, TGR_CUR_A)):
                    _stack_escribir(TGR_DEPTH, campo, src)
                # nodo en stack[next_depth] campo 4
                _stack_escribir(nd, 4, child)
                # inicializar buffer: aislado -> transparente; no aislado
                # conserva el backdrop del padre (copia actual)
                iso = ntmp('tgr_push_iso')
                _grupo_leer(child, GN_ISOLADO, iso)
                def aislado():
                    for c in (TGR_CUR_R, TGR_CUR_G, TGR_CUR_B, TGR_CUR_A):
                        b.clear(c)
                b.if_(iso, aislado)
                b.clear(TGR_DEPTH); b.copy(nd, TGR_DEPTH, TGR_CALC_TMP)
                b.set(TGR_T1, 1)
            b.if_(TGR_FL, abre)
        b.while_(TGR_T1, subir_nivel)

    def _procesar_slot_grupo():
        # leer registro de la ranura activa
        for campo, dst in ((REC_SR, TGR_RR), (REC_SG, TGR_RG),
                           (REC_SB, TGR_RB), (REC_ALFA, TGR_RALFA),
                           (REC_MODO, TGR_RMODO), (REC_SMASK, TGR_RSMF),
                           (REC_SMVAL, TGR_RSMV), (REC_GRUPO, TGR_RGID),
                           (REC_PROF, TGR_RPROF)):
            _rec_leer(campo, dst)
        b.clear(TGR_TARGET); b.copy(TGR_RGID, TGR_TARGET, TGR_CALC_TMP)
        b.clear(TGR_TDEPTH); b.copy(TGR_RPROF, TGR_TDEPTH, TGR_CALC_TMP)
        _sincronizar_grupo_objetivo()
        # alfa efectiva = alfa_ranura * (smask!=0 ? smask_val : 1)
        eff = ntmp('tgr_slot_eff')
        b.clear(eff); b.copy(TGR_RALFA, eff, TGR_CALC_TMP)
        f_sm = ntmp('tgr_slot_fsm')
        f_sc = ntmp('tgr_slot_fk1')
        f_snz = ntmp('tgr_slot_fknz')
        f_snc = ntmp('tgr_slot_fknc')
        f_sg = ntmp('tgr_slot_fkg')
        b.is_zero(TGR_RSMF, f_sm, TGR_CALC_TMP, SCRATCH)
        b.eq_char(TGR_RSMF, 1, f_sc, TGR_CALC_TMP, SCRATCH)
        b.not_(f_sm, f_snz, TGR_CALC_TMP, SCRATCH)
        b.not_(f_sc, f_snc, TGR_CALC_TMP, SCRATCH)
        b.and_(f_snz, f_snc, f_sg, TGR_CALC_TMP)
        def con_const_s():
            _color_alfa._mul255(b, _MARCO_MIN, eff, TGR_RSMV, eff)
        def con_grad_s():
            desc1 = ntmp('tgr_slot_d1')
            mval = ntmp('tgr_slot_mv')
            b.clear(desc1); b.copy(TGR_RSMF, desc1, TGR_CALC_TMP)
            b.sub(desc1, 1)
            _sm_rt.emitir_evaluar_mascara(b, desc1, XCOL, Y, mval)
            _color_alfa._mul255(b, _MARCO_MIN, eff, mval, eff)
        b.if_(f_sc, con_const_s)
        b.if_(f_sg, con_grad_s)
        _tr_bf.emitir_componer_recto(
            b, _MARCO_MIN,
            [TGR_CUR_R, TGR_CUR_G, TGR_CUR_B, TGR_CUR_A],
            [TGR_RR, TGR_RG, TGR_RB], eff,
            _MARCO_MIN.c('K_255'), TGR_RMODO)

    def emitir_vectores_grupo():
        """Compone todos los slots activos del pixel con grupos RGBA reales.

        Cada grupo activo tiene su acumulador RGBA premultiplicado en
        registros (4 celdas); al cerrar un grupo se compone sobre el
        backdrop del padre con su ca, BM y SMask.  Un grupo aislado arranca
        transparente; uno no aislado copia el backdrop actual.  El grupo
        raiz arranca blanco opaco (fondo de pagina).
        """
        b.set(TGR_CUR_R, 255); b.set(TGR_CUR_G, 255)
        b.set(TGR_CUR_B, 255); b.set(TGR_CUR_A, 255)
        b.clear(TGR_DEPTH)
        b.clear(TGR_T1)
        _stack_escribir(TGR_DEPTH, 4, TGR_T1)  # nodo raiz 0 en nivel 0
        # copiar metadatos de las ranuras activas a la tabla lineal
        for k in range(K):
            b.is_nonzero(SFLAG[k], TGR_FL, TGR_T1, SCRATCH)
            def sync_k(k=k):
                for src, campo in ((slot(k, SR), REC_SR),
                                   (slot(k, SG), REC_SG),
                                   (slot(k, SB), REC_SB),
                                   (slot(k, SK_ALFA), REC_ALFA),
                                   (slot(k, SK_BLEND), REC_MODO),
                                   (slot(k, SK_SMASK), REC_SMASK),
                                   (slot(k, SK_SMASK_VAL), REC_SMVAL),
                                   (slot(k, SK_GRUPO), REC_GRUPO),
                                   (slot(k, SK_GRUPO_PROF), REC_PROF)):
                    dst = _cell_rec(k, campo)
                    b.clear(dst)
                    b.copy(src, dst, TGR_CALC_TMP)
            b.if_(TGR_FL, sync_k)
        # recorrer bits activos de COV_MASK en orden de ranura
        b.clear(TGR_MASK)
        b.copy(COV_MASK, TGR_MASK, SCRATCH)
        b.clear(TGR_PTR)
        b.set(TGR_CNT, K)
        def paso():
            idx_mod.descomponer_pow2(
                b, anchor=TGR_OPTMP, shift=1, val=TGR_MASK,
                q=TGR_Q, rem=TGR_BIT, kcell=TGR_KC, flag=TGR_FL,
                less=TGR_LESS, ge=TGR_GE, t1=TGR_T1, t2=TGR_T2,
                t3=TGR_T3, t4=TGR_T4)
            b.clear(TGR_MASK)
            b.move(TGR_Q, TGR_MASK)
            def activo():
                _procesar_slot_grupo()
            b.if_(TGR_BIT, activo)
            b.add(TGR_PTR, TRANS_REC_STRIDE)
            b.sub(TGR_CNT, 1)
        b.while_(TGR_CNT, paso)
        # cerrar los grupos que sigan abiertos
        b.while_(TGR_DEPTH, emitir_pop_grupo)
        b.out_cell(TGR_CUR_R)
        b.out_cell(TGR_CUR_G)
        b.out_cell(TGR_CUR_B)

    def renderizar():
        emitir_cabeceras()
        escanear_transparencia()
        _patron_bf.preparar_render(b, Wpx, Hpx)
        b.clear(COV_T1); b.clear(COV_T2)
        b.copy(HAY_TRANSP, COV_T2, COV_T1)

        def gen():
            generar_tablas_transparencia()
        b.if_(COV_T2, gen)
        b.clear(TXA_FBPOS)
        b.clear(TXA_FBVAL)
        b.clear(MESH_PIX)
        b.clear(Y)
        b.clear(ROWCNT)
        b.copy(Hpx, ROWCNT, SCRATCH)
        b.while_(ROWCNT, lambda: (bucle_filas(), b.sub(ROWCNT, 1)))

        def limpiar_pagina():
            # Vacía el lienzo (solo si se usó texto o vectorial) y reinicia
            # el estado de caminos grandes para la siguiente página.
            fused = CAM_T0
            tcl = CAM_T1
            b.clear(tcl)
            b.is_nonzero(CAM_FB_USED, fused, tcl, SCRATCH)

            def limpia_fb():
                b.clear(TXA_VAL)
                b.clear(TXA_FBPOS)
                b.clear(I)
                b.copy(Hpx, I, SCRATCH)

                def fila_fb():
                    b.clear(ROWCNT)
                    b.copy(Wpx, ROWCNT, SCRATCH)

                    def pixel_fb():
                        texto.escribir_celda(b, FB_LOG, TXA_FBPOS, TXA_VAL,
                                             TXA_TMP)
                        b.add(TXA_FBPOS, 1)
                        b.sub(ROWCNT, 1)

                    b.while_(ROWCNT, pixel_fb)
                    b.sub(I, 1)

                b.while_(I, fila_fb)
                b.clear(TXA_FBPOS)
                b.clear(CAM_FB_USED)

            b.if_(fused, limpia_fb)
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

    # Avance de la cola de páginas de la sesión (si la hay). En la cabecera
    # antigua REM_SES = 0 y simplemente se cierra el bucle con ACTIVO = 0.
    # En modo rangos (v0.16) se espera la siguiente orden interactiva por
    # stdin: "PAGINA n\n" mantiene el bucle y reutiliza la caché de Forms;
    # "FIN\n" o EOF lo cierra.
    b.clear(PRIMERA_SES)
    b.clear(ACTIVO)
    b.clear(HF1)
    b.copy(MODO_RANGO, HF1, SCRATCH)
    b.if_(HF1, leer_comando)
    b.clear(HF2)
    b.copy(MODO_RANGO, HF2, SCRATCH)
    b.not_(HF2, HF3, PLT0)

    def avance_lote():
        b.clear(ACTIVO)
        b.clear(HF1)
        b.is_nonzero(REM_SES, HF1, PLT0, SCRATCH)

        def siguiente_pagina():
            b.sub(REM_SES, 1)
            b.add(QIDX, 1)
            for _i in range(MAX_SES):
                b.clear(TB1)
                b.eq_char(QIDX, _i, HF2, TB1, SCRATCH)
                if _i < MAX_SES:
                    def carga(_i=_i):
                        b.clear(PAGINA)
                        b.copy(SESION_Q_BASE + _i, PAGINA, SCRATCH)
                    b.if_(HF2, carga)
            b.set(ACTIVO, 1)

        b.if_(HF1, siguiente_pagina)

    b.if_(HF3, avance_lote)
    b.at(ACTIVO)
    b.emit(']')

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


def emitir_malla_runtime_bf(*args, **kwargs):
    """Fachada módulo-nivel de `mallas.emitir_malla_runtime_bf` (tipos 4-7)."""
    return _mallas.emitir_malla_runtime_bf(*args, **kwargs)


def disposicion_malla(*args, **kwargs):
    """Fachada módulo-nivel de `mallas.disposicion_malla`."""
    return _mallas.disposicion_malla(*args, **kwargs)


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
        if self.tipo not in (1, 2, 3, 4, 5, 6, 7):
            raise RecursoNoSoportado(
                'ShadingType %r no soportado (se admiten 1..7: axial, '
                'radial, function-based y mallas 4-7)' % self.tipo)
        self.es_malla = self.tipo in (4, 5, 6, 7)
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
        self.presupuesto_triangulos = None
        self.presupuesto_parches = None
        self._malla_cache = None
        self._fn_malla = None
        if self.es_malla:
            self._init_malla(d)
        elif self.tipo in (2, 3):
            self._construir_lut()
        else:
            self._detectar_constante_tipo1()

    def _init_malla(self, d):
        """Campos de un sombreado de malla 4-7 (`/Decode`, bits, stream)."""
        def entero(clave, defecto):
            try:
                return int(_resolver_ref(self.resolver, d.get(clave, defecto)))
            except (TypeError, ValueError):
                raise RecursoNoSoportado('%s inválido en malla' % clave)
        self.bits_flag = entero('BitsPerFlag', 8)
        self.bits_coord = entero('BitsPerCoordinate', 8)
        self.bits_comp = entero('BitsPerComponent', 8)
        vpr = _resolver_ref(self.resolver, d.get('VerticesPerRow'))
        if vpr is not None:
            try:
                vpr = int(vpr)
            except (TypeError, ValueError):
                raise RecursoNoSoportado('VerticesPerRow inválido en malla')
        self.vertices_por_fila = vpr
        dec = self._lista(d.get('Decode'))
        self.decode = dec if dec else None
        try:
            self.espacio_malla = _mallas.normalizar_espacio(self.cs_nombre)
        except ValueError as exc:
            raise RecursoNoSoportado(str(exc))
        try:
            self.stream_datos = _datos_stream(
                self.resolver, self.obj if self.obj is not None else d)
        except Exception:
            self.stream_datos = b''
        if self.stream_datos is None:
            self.stream_datos = b''
        if self.tipo == 5 and (self.vertices_por_fila is None or
                               self.vertices_por_fila < 2):
            raise RecursoNoSoportado(
                'malla tipo 5 sin /VerticesPerRow >= 2')

    def _funcion_malla(self):
        if self.funcion is None:
            return None
        if self._fn_malla is None:
            f = self.funcion
            pres = self.presupuesto
            def fn(t):
                vals = f.evaluar([float(t)], pres)
                if isinstance(vals, (int, float)):
                    vals = (vals,)
                return tuple(float(v) for v in vals)
            self._fn_malla = fn
        return self._fn_malla

    def malla_python(self, ctm=(1, 0, 0, 1, 0, 0), subdivision=None):
        """Decodifica la malla en Python (referencia/modelo) y la cachea."""
        if not self.es_malla:
            raise ValueError('malla_python() sólo para ShadingType 4-7')
        clave = (tuple(float(v) for v in ctm),
                 None if subdivision is None else tuple(sorted(subdivision.items())))
        if self._malla_cache is not None and self._malla_cache[0] == clave:
            return self._malla_cache[1]
        malla = _mallas.decodificar_malla(
            self.stream_datos, self.tipo, ctm=ctm,
            espacio=self.espacio_malla, decode=self.decode,
            bits_flag=self.bits_flag, bits_coord=self.bits_coord,
            bits_comp=self.bits_comp, vertices_por_fila=self.vertices_por_fila,
            funcion=self._funcion_malla(), subdivision=subdivision,
            max_triangulos=(self.presupuesto_triangulos or _mallas.MAX_TRIANGULOS),
            max_parches=(self.presupuesto_parches or _mallas.MAX_PARCHES))
        self._malla_cache = (clave, malla)
        return malla

    def emitir_malla_runtime_bf(self, b, M, region=None, M_dev=None,
                                al_pixel=None, iniciar=False,
                                max_triangulos=None, max_parches=None,
                                **kwargs):
        """Emite la malla como BF runtime sobre `M` (Marco o color_alfa)."""
        if not self.es_malla:
            raise ValueError('emitir_malla_runtime_bf() sólo para mallas 4-7')
        if M_dev is None:
            M_dev = _matriz_identidad()
        return _mallas.emitir_malla_runtime_bf(
            b, M, self.stream_datos, self.tipo, ctm=M_dev,
            espacio=self.espacio_malla, decode=self.decode,
            bits_flag=self.bits_flag, bits_coord=self.bits_coord,
            bits_comp=self.bits_comp, vertices_por_fila=self.vertices_por_fila,
            funcion=self._funcion_malla(), region=region, al_pixel=al_pixel,
            iniciar=iniciar,
            max_triangulos=(max_triangulos if max_triangulos is not None
                            else self.presupuesto_triangulos),
            max_parches=(max_parches if max_parches is not None
                         else self.presupuesto_parches),
            **kwargs)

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
        if self.es_malla:
            malla = self.malla_python()
            rgb = _mallas.color_en_punto(malla, x, y)
            if rgb is None:
                return fondo
            return rgb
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
        ancho_marco, alto_marco = _mallas._dimensiones_marco(M)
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
        if self.es_malla:
            try:
                self.emitir_malla_runtime_bf(
                    b, M, region=(x0, y0, ancho, alto), M_dev=M_dev,
                    al_pixel=al_pixel, iniciar=iniciar)
            except _mallas.LimiteMalla as exc:
                raise RecursoNoSoportado('malla: %s' % exc)
            return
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
    _AN_LO, _AN_HI = 78_003, 80_828
    _FIRMA_LO, _FIRMA_HI = 80_828, 82_000
    _ANBR_LO = anot_bridge_bf.ANOT_BR_BASE
    _ANBR_HI = _ANBR_LO + anot_bridge_bf.ANOT_BR_CELDAS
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
        (_FORM_LO, _FORM_HI), (_AN_LO, _AN_HI), (_FIRMA_LO, _FIRMA_HI),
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
        (ANOT_DIN_BASE, ANOT_DIN_BASE + 4),
        (ANOT_REG_BASE, ANOT_REG_BASE + 512),
        (_fuentes_rt.FR_WTAB_LOG, _fuentes_rt.FR_BUF_LOG),
        (_fuentes_rt.FR_ENC_KEY_LOG, _fuentes_rt.FR_ENC_KEY_LOG + 512),
        (_fuentes_rt.FR_BUF_LOG, _fuentes_rt.FR_BUF_LOG + _fuentes_rt.FR_BUF_CAP),
        (_fuentes_rt.FR_TAB_LOG, _fuentes_rt.FR_TAB_END),
        (texto_runtime.ARENA_TXTC, texto_runtime.ARENA_TXTC_FIN),
        (CCITT_WORK_LOG, CCITT_WORK_LOG + CCITT_WORK_CELDAS),
        (_pp.PAT_STREAM_BASE, _pp.PAT_LAST_LOG + 1),
    ]
    reg = [(lo, 0, 1, hi) for lo, hi in bloques_lineales]
    reg += [(lo, 0, 2, hi) for lo, hi in bloques_step2]
    reg.append((_pp.DCT_COEF_LOG, 0, 2,
                _pp.DCT_COEF_LOG + _pp.DCT_COEF_CELDAS))
    reg.append((CAM_ACC_LOG, 0, 2, CAM_ACC_FIN))
    reg.append((CLIP_MASK_LOG, 0, 2, CLIP_MASK_LOG + CLIP_MASK_CELDAS))
    reg.append((_malla_rt.MALLA_ARENA_BASE, 0, 2, _malla_rt.MALLA_ARENA_HI))
    return reg


def mapeables_logicos():
    """Rangos logicos que, aun estando en la zona lineal, se mapean compactos."""
    import pdfparse as _pp
    _FILTC_LO, _FILTC_HI = 18_500, 18_515
    _ANBR_LO = anot_bridge_bf.ANOT_BR_BASE
    _ANBR_HI = _ANBR_LO + anot_bridge_bf.ANOT_BR_CELDAS
    _PEXT_LO = _pp.PARSER_EXTRA_BASE
    _PEXT_HI = _PEXT_LO + _pp.PARSER_EXTRA_MAX
    return [
        (ARENA_LOG, INFLATE_WORK + len(inflate.NOMBRES_ESTADO)),
        (STREAM_BASE, STREAM_BASE + STREAM_SCALARS),
        (_PEXT_LO, _PEXT_HI),
        (_ANBR_LO, _ANBR_HI),
        (ANOT_WORK_BASE, ANOT_WORK_BASE + ANOT_WORK_MAX),
        (PTMP_BASE, PTMP_END),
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
    _AN_LO, _AN_HI = 78_003, 80_828
    _FIRMA_LO, _FIRMA_HI = 80_828, 82_000
    _ANBR_LO = anot_bridge_bf.ANOT_BR_BASE
    _ANBR_HI = _ANBR_LO + anot_bridge_bf.ANOT_BR_CELDAS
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
        (_FORM_LO, _FORM_HI), (_AN_LO, _AN_HI), (_FIRMA_LO, _FIRMA_HI),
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
    # Bloques grandes y calientes primero, junto a las celdas mapeadas.
    _HOT_LINEALES = [
        (_AN_LO, _AN_HI), (_FIRMA_LO, _FIRMA_HI),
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
        (ANOT_DIN_BASE, ANOT_DIN_BASE + 4),
        (ANOT_REG_BASE, ANOT_REG_BASE + 512),
        (_fuentes_rt.FR_WTAB_LOG, _fuentes_rt.FR_BUF_LOG),
        (_fuentes_rt.FR_ENC_KEY_LOG, _fuentes_rt.FR_ENC_KEY_LOG + 512),
        (_fuentes_rt.FR_BUF_LOG, _fuentes_rt.FR_BUF_LOG + _fuentes_rt.FR_BUF_CAP),
        (_fuentes_rt.FR_TAB_LOG, _fuentes_rt.FR_TAB_END),
        (texto_runtime.ARENA_TXTC, texto_runtime.ARENA_TXTC_FIN),
        (CCITT_WORK_LOG, CCITT_WORK_LOG + CCITT_WORK_CELDAS),
        (_pp.PAT_STREAM_BASE, _pp.PAT_LAST_LOG + 1),
    ]
    _reg_prov = [(lo, 0, 1, hi) for lo, hi in bloques_lineales]
    _reg_prov += [(lo, 0, 2, hi) for lo, hi in bloques_step2]
    _reg_prov.append((_pp.DCT_COEF_LOG, 0, 2,
                      _pp.DCT_COEF_LOG + _pp.DCT_COEF_CELDAS))
    _reg_prov.append((CAM_ACC_LOG, 0, 2, CAM_ACC_FIN))
    _reg_prov.append((CLIP_MASK_LOG, 0, 2,
                      CLIP_MASK_LOG + CLIP_MASK_CELDAS))
    _reg_prov.append((_malla_rt.MALLA_ARENA_BASE, 0, 2, _malla_rt.MALLA_ARENA_HI))
    b1.regiones = list(_reg_prov)
    mapa = resolver_layout(b1, k_scratch=k_scratch, mapeables=mapeables)
    _mapped_span = max(mapa.values()) + 1
    _mapped_base = 0
    # Huecos fisicos libres para celdas positivas nuevas sin recalcular el
    # layout global.  Se colocan entre el bloque mapeado y las regiones.
    _RESERVA_POS = 8192
    cursor = _mapped_span + _RESERVA_POS
    regiones = []
    reg_scratch = []
    K_EXT = 2  # huecos de scratch a cada extremo de la region
    def _coloca(lo, hi, paso):
        nonlocal cursor
        size = paso * (hi - lo)
        # antes de la region: huecos de scratch; paridad par para paso 2
        while True:
            sbs = cursor
            fi = cursor + K_EXT
            if paso == 1 or (fi % 2 == 0):
                break
            cursor += 1
        regiones.append((lo, fi, paso, hi))
        sbe = fi + size
        reg_scratch.append((lo, hi, sbs, K_EXT, sbe, K_EXT))
        cursor = sbe + K_EXT + 2
    # Mapeadas abajo del todo; regiones calientes encima, luego paso 2 y frias.
    for lo, hi in _HOT_LINEALES:
        _coloca(lo, hi, 1)
    for lo, hi in bloques_step2:
        _coloca(lo, hi, 2)
    for lo, hi in _COLD_LINEALES:
        _coloca(lo, hi, 1)
    assert cursor <= _PDF_FIS, ('bloques fisicos no caben bajo el PDF', cursor, _PDF_FIS)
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
        for k in range(sbs, sbs + ks):
            assert not ocupa[k], ('solape scratch fisico', k)
            ocupa[k] = True
        for k in range(sbe, sbe + ke):
            assert not ocupa[k], ('solape scratch fisico', k)
            ocupa[k] = True
    # mapa ya en posiciones fisicas 0..span-1
    assert min(mapa.values()) >= 0
    assert max(mapa.values()) < _mapped_span
    # Regiones de arena paso 2 con direccion fisica fija y sin solapes:
    #  - DCT_COEF va tras STREAM (que termina en _pp.STREAM_LAST_LOG);
    #  - MALLA_ARENA ocupa la cola alta (geometria + framebuffer);
    #  - CAM_ACC y CLIP_MASK van a continuacion, ya por encima de 33.26 M.
    _DCT_ARENA_FIS = ARENA_FIS + 2 * (_pp.STREAM_LAST_LOG - ARENA_LOG) + 128
    _DCT_ARENA_SPAN = 2 * _pp.DCT_COEF_CELDAS
    _MALLA_ARENA_FIS = 21_700_000
    _MALLA_ARENA_SPAN = 2 * (_malla_rt.MALLA_ARENA_HI - _malla_rt.MALLA_ARENA_BASE)
    _CAM_ARENA_FIS = _MALLA_ARENA_FIS + _MALLA_ARENA_SPAN + 16
    _CAM_ARENA_SPAN = 2 * (CAM_ACC_FIN - CAM_ACC_LOG)
    _CLIP_ARENA_FIS = _CAM_ARENA_FIS + _CAM_ARENA_SPAN + 16
    _CLIP_ARENA_SPAN = 2 * CLIP_MASK_CELDAS
    assert _DCT_ARENA_FIS > ARENA_FIS + 2 * (_pp.STREAM_LAST_LOG - 1 - ARENA_LOG)
    assert _DCT_ARENA_FIS + _DCT_ARENA_SPAN + 2 <= _MALLA_ARENA_FIS
    assert _MALLA_ARENA_FIS + _MALLA_ARENA_SPAN <= _CAM_ARENA_FIS
    assert _CAM_ARENA_FIS + _CAM_ARENA_SPAN + 2 <= _CLIP_ARENA_FIS
    assert _CLIP_ARENA_FIS + _CLIP_ARENA_SPAN + 2 <= TAPE_CELDAS
    for _lo, _fi, _hi, _span in (
            (_pp.DCT_COEF_LOG, _DCT_ARENA_FIS,
             _pp.DCT_COEF_LOG + _pp.DCT_COEF_CELDAS, _DCT_ARENA_SPAN),
            (_malla_rt.MALLA_ARENA_BASE, _MALLA_ARENA_FIS,
             _malla_rt.MALLA_ARENA_HI, _MALLA_ARENA_SPAN),
            (CAM_ACC_LOG, _CAM_ARENA_FIS, CAM_ACC_FIN, _CAM_ARENA_SPAN),
            (CLIP_MASK_LOG, _CLIP_ARENA_FIS,
             CLIP_MASK_LOG + CLIP_MASK_CELDAS, _CLIP_ARENA_SPAN)):
        assert _fi % 2 == 0 and _fi - K_EXT >= _mapped_span
        assert _fi + _span + K_EXT <= TAPE_CELDAS
        regiones.append((_lo, _fi, 2, _hi))
        reg_scratch.append((_lo, _hi, _fi - K_EXT, K_EXT,
                            _fi + _span, K_EXT))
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
            mapa[t] = sbs + (cont_ini[ri] % ks)
            cont_ini[ri] += 1
        else:
            mapa[t] = sbe + (cont_fin[ri] % ke)
            cont_fin[ri] += 1
    return mapa, regiones, arena, LINEAL_LOG, None


if __name__ == '__main__':
    arena = (ARENA_LOG, ARENA_FIS)
    b1 = BF(solo=True, arena=arena, lineal=LINEAL_LOG)
    construir(b1)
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
    del b1
    gc.collect()
    b2 = BF(mapa=rt, arena=arena, lineal=lineal, regiones=regiones,
            lineal_fis=lineal_fis)
    import sys as _sys
    b2._stream = _sys.stdout
    construir(b2)
