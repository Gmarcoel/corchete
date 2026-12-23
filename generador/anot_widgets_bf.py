"""Apariencias de widgets y anotaciones sin /AP generadas 100 % en Brainfuck.

Modulo emisor para `lector.py` (Corchete): no genera ninguna apariencia en
Python.  Todo el comportamiento en tiempo de ejecucion es BF puro emitido con
`bfasm.BF`; Python solo construye el programa (como el resto del lector) y,
en las pruebas, los PDFs y los datos de entrada.

Que hace
--------
`emitir_widgets_bf(b, lay)` emite una rutina BF autonoma que:

  1. recorre `lay.n_anots` (o `lay.max_anots`) registros de anotacion en
     `lay.base_regs` con paso `lay.stride`;
  2. descarta los invisibles/ocultos/NoView (modo pantalla) o los que no
     llevan Print (modo impresion) leyendo `/F` del registro;
  3. recorta `/Rect` (en pixeles de dispositivo, ya transformado por el
     parser) a la pagina `Wpx x Hpx`;
  4. interpreta la cadena `/DA` EN BF (tamano de fuente y color `g/rg/k/sc`,
     con `Tf`);
  5. pinta en el framebuffer de texto del lector (`lay.fb_log`, una celda por
     pixel con indice de paleta + 1, 0 = sin pintar), reutilizando la paleta
     del lector (`lay.pal_r/g/b`, `lay.ncol`) y el blit de glifos 8x8
     `texto.PintorGlifoBF`:
       - Widget /FT /Btn: casilla y radio (fondo /MK /BG, borde /BC /BS,
         marca segun /MK /CA o circulo si radio, color de /DA), pushbutton
         (fondo/borde/rotulo /MK /CA o /T o /TU);
       - Widget /FT /Tx: fondo/borde, /V (/DV ya resuelto por el parser) con
         /DA (color y tamano, 0 = automatico), /Q (0 izq, 1 centro, 2 der),
         multilinea con \\n y ajuste de linea, contrasena con asteriscos,
         comb (MaxLen casillas);
       - Widget /FT /Ch: combo con opcion seleccionada y flecha, lista con
         opciones separadas por \\n y resaltado de la seleccionada;
       - Widget /FT /Sig: caja con borde; si el registro trae BUF_CONTENTS
         (resumen multilinea de firmas_bf) lo pinta dentro de /Rect; si no,
         rotulo /T o literal "Sig";
       - FreeText (/Contents + /DA multilinea), Text (icono con letra segun
         /Name), Link (solo borde si /BS o /Border lo piden), Square (relleno
         /IC + borde /C /BS), Circle (elipse rellena /IC y anillo /C /BS),
         Line (/L en RECT_X0..RECT_Y1, grosor /BS, color /C), Stamp (fondo
         por defecto, borde, texto /MK /CA o /Contents) y "otra" (borde
         minimo).
  6. Respeta un presupuesto de tinta: si `lay.presupuesto` es una celda, cada
     relleno consume pixeles (recorta filas si no caben) y los rellenos
     posteriores no pintan cuando se agota.  Sin celda, no hay tope.

Memoria (contrato con el parser runtime)
----------------------------------------
Cada anotacion ocupa un registro de `TAM_REGISTRO` = 512 celdas en la arena a
partir de `lay.base_regs`; el registro i empieza en `base_regs + i*stride`.
Todas las lecturas del registro se hacen con acceso dinamico a la arena
(`leer_celda`), de modo que el emisor no conoce ningun valor del PDF.

Campos escalares (offsets en el registro; ver constantes AW_*):
  SUBTIPO         0 Widget, 1 FreeText, 2 Text, 3 Link, 4 Square, 5 Circle,
                  6 Line, 7 Stamp, 8 Otra; 255 = registro libre (se salta)
  FT              0 ninguno, 1 Btn, 2 Tx, 3 Ch, 4 Sig
  BTN_RADIO       1 si /Ff bit 15 (radio) y no pushbutton
  BTN_PUSHBUTTON  1 si /Ff bit 16
  TX_MULTILINEA   1 si /Ff bit 12
  TX_PASSWORD     1 si /Ff bit 13
  TX_COMB         1 si /Ff bit 23
  CH_COMBO        1 si /Ff bit 17
  CH_MULTISEL     1 si /Ff bit 21 (informativo)
  F_FLAGS         /F de la anotacion (bits bajos: 1 Invisible, 2 Hidden,
                  4 Print, 8 NoZoom, 16 NoRotate, 32 NoView)
  RECT_X0..RECT_Y1  rectangulo en pixeles de dispositivo (enteros, x1>x0,
                  y1>y0, ya recortado/normalizado; para Line es /L en px:
                  (RECT_X0,RECT_Y0) -> (RECT_X1,RECT_Y1))
  MARCA_ON        1 si casilla/radio marcada (/V o /AS != Off)
  BG_HAY, BG_R/G/B       /MK /BG presente y sus componentes 0..255
  BC_HAY, BC_R/G/B       /MK /BC presente y componentes 0..255
  CA_HAY                 /MK /CA presente (texto o caracter de marca)
  BS_W                   ancho de borde en pixeles (0 = ninguno)
  BS_ESTILO              0 S, 1 D (discontinuo), 2 B, 3 I, 4 U (subrayado)
  C_HAY, C_R/G/B         /C presente y componentes 0..255
  IC_HAY, IC_R/G/B       /IC presente y componentes 0..255
  BORDE_HAY              1 si hay /BS o /Border (aunque BS_W sea 0)
  CH_HAY_SEL, CH_SEL     seleccion 0-based en lista /Opt (CH_HAY_SEL=0: ninguna)
  LEN_V, LEN_T, LEN_TU, LEN_CA, LEN_DA, LEN_CONTENTS, LEN_OPT
                         longitudes en bytes (el emisor las acota a la
                         capacidad de cada buffer)
  TX_MAXLEN              /MaxLen (0 = sin limite)
  ALIN                   /Q: 0 izquierda, 1 centro, 2 derecha

Buffers de bytes (offsets en el registro; bytes 0..255, sin terminador):
  BUF_V (48)  /V o /DV resuelto por el parser (texto de /Tx; para /Btn no se
              usa: MARCA_ON ya lleva el estado)
  BUF_T (32)  /T (nombre parcial; rotulo de pushbutton y de /Sig)
  BUF_TU (32) /TU (rotulo de pushbutton si no hay /CA ni /T)
  BUF_CA (24) /MK /CA (caracter de marca en casillas o rotulo en pushbutton)
  BUF_DA (40) cadena /DA, p. ej. b"/Helv 12 Tf 0 0 0.6 rg"
  BUF_CONTENTS (64) /Contents (FreeText, Stamp, etc.)
  BUF_OPT (128) opciones de /Ch separadas por \\n (texto visible)

Celdas de LayoutWidgets:
  base_regs, stride, max_anots, n_anots (celda opcional con el numero real;
  se acota a max_anots), fb_log, pal_r, pal_g, pal_b, pal_max, ncol (celda
  con el numero de entradas usadas de la paleta; la comparte con el texto del
  lector), wpx, hpx (celdas con el tamano de la pagina en px), work (base de
  N_WORK celdas estaticas de trabajo, ver N_WORK), a_idx, a_val, a_out,
  a_tmp (4 celdas de arena para acceso dinamico; cualquiera vale, pero
  `a_idx` necesita la celda fisica impar anterior libre, lo que cumple
  cualquier direccion de arena), presupuesto (celda opcional con pixeles de
  tinta restantes), esc_pt100 (celda opcional con px/pt*100; si es None se
  calcula con wpx y media_w), media_w (celda con el ancho del MediaBox; por
  defecto PW del lector), modo_impresion (bool, constante de compilacion).

Conexion con lector.py / pdfparse.py
------------------------------------
 1. `anot_runtime` (parser BF) rellena los registros en `base_regs`: el
    programa de lector.py puede pasar `config['widgets'] = {'base_regs': ...,
    'max_anots': ..., 'n_anots': celda, 'presupuesto': celda}` a `construir`.
    `layout_para_lector(cfg)` devuelve el LayoutWidgets con las celdas del
    lector (FB_LOG, PAL_*, TX_NCOL=4339, Wpx=184, Hpx=185, PW=182, work en
    9000).  Las 4 celdas de arena dinamica pueden ser las primeras libres
    tras FB_LAST_LOG (pdfparse.ANOT_DIN_BASE = FB_LAST_LOG + 1).
 2. `lector.py` llama a `anot_widgets_bf.emitir_widgets_bf(b, lay)` una vez,
    despues de interpretar el contenido de la pagina y antes de `renderizar`
    (asi las apariencias generadas tapan el contenido, como en PDF).  La
    llamada solo se emite si `config['widgets']` existe: sin el, el BF
    generado es identico al de siempre.
 3. Solo con `NeedAppearances true` o cuando la anotacion no tiene `/AP /N`
    valido el parser debe rellenar el registro; si hay `/AP`, el lector lo
    pinta por su ruta de Form XObject y marca el registro como libre (255).

Limites y aproximaciones (documentados)
---------------------------------------
 - Fuente de mapa de bits 8x8 (`fuentes.GLIFOS`) escalada a `cw = fs*5/8`,
   `ch = fs`, avance `fs*6/10`; no hay kerning ni fuentes incrustadas.
 - Colores de /DA: g/rg/k (y sc/scn con 1 o 3 valores); cs/CS se ignoran
   salvo por el numero de valores.  Numeros con hasta 3 decimales.
 - `/MK /R`, esquinas redondeadas, estilos B/I (se pintan como solidos),
   /LE en Line y /IC en Line no se implementan.  El discontinuo usa guion y
   hueco de 3 px.
 - Circle es una elipse rellena entera: el borde se aproxima pintando la
   elipse exterior con el color del borde y una interior con el relleno
   (IC, BG o blanco).
 - Lista /Ch: muestra todas las opciones que caben (sin desplazamiento por
   seleccion), resalta la fila seleccionada con un fondo azul claro
   (192,224,255) y texto con el color del /DA.
 - /Sig: caja, borde, fondo; resumen multilinea de firmas_bf en
   BUF_CONTENTS/AW_LEN_CONTENTS si existe (firmas.py/FIRMAS_BF.md); si no,
   rotulo /T o literal "Sig".
 - NoZoom/NoRotate se aceptan pero no cambian el dibujo (las coordenadas del
   rectangulo son ya las de dispositivo; no hay zoom/rotacion de anotacion).
 - La tinta se pinta opaca sobre el framebuffer de texto (sin alfa).
 - `rect` debe venir normalizado y no negativo (lo hace el parser al
   transformar y recortar /Rect).
 - Los glifos 8x8 escalan por bloques enteros (`cw x ch` por pixel fuente);
   si el texto no cabe en la caja interior se encoge el bloque a 1 (8 px)
   o no se pinta.  No hay antialiasing ni kerning.
 - La lista /Ch no desplaza opciones (pinta las que caben desde la primera)
   y el resaltado es azul claro fijo (192,224,255).

API adicional y pruebas
-----------------------
 - `emitir_widgets_bf(b, lay, modo_impresion=None, casos=None)`: `casos`
   permite recortar las etiquetas emitidas para pruebas ('widget_btn',
   'widget_tx', 'widget_ch', 'widget_sig', 'widget_otro', 'freetext',
   'text', 'link', 'square', 'circle', 'line', 'stamp', 'otra'); None emite
   todas.
 - `EmisorWidgets.emitir_volcar_fb(total)` y `.emitir_volcar_paleta(n)`:
   utilidades BF de prueba que vuelcan a stdout una celda por pixel del
   framebuffer y la paleta RGB.  `.emitir_volcar_rgb(ancho, alto)` vuelca
   RGB directo (mas lento en BF puro).
 - `crear_registro(campos)`: construye en Python la imagen de 512 celdas de
   un registro (solo pruebas / parser de referencia).
 - `pruebas/smoke_anot_widgets_bf.py`: PDF minimo con una casilla y un campo
   de texto sin /AP; extrae los campos con `anotaciones.py`, emite el BF con
   `casos=('widget_btn', 'widget_tx')`, lo baja con `bf2c.py --mas-uno` y lo
   compila con `cc -O0`, y comprueba fondo, borde, marca/check y glifos del
   /DA en sus coordenadas (200x160 px).
 - `pruebas/test_anot_widgets_bf.py`: pruebas BF pequenas de `_parsear_da`
   (rg/g/k/Tf/sc y decimales), `_mil_a_byte` y las seis marcas /MK /CA.
"""

from __future__ import annotations

from dataclasses import dataclass

from bfasm import BF, SCRATCH
import fuentes
import texto

from pdfparse import (FB_LOG, PAL_R_LOG, PAL_G_LOG, PAL_B_LOG, PAL_MAX,
                      FB_LAST_LOG)

# ---------------------------------------------------------------------------
# 1. Formato de registro runtime
# ---------------------------------------------------------------------------

TAM_REGISTRO = 512

(AW_SUBTIPO, AW_FT, AW_BTN_RADIO, AW_BTN_PUSHBUTTON, AW_TX_MULTILINEA,
 AW_TX_PASSWORD, AW_TX_COMB, AW_CH_COMBO, AW_CH_MULTISEL, AW_F_FLAGS,
 AW_RECT_X0, AW_RECT_Y0, AW_RECT_X1, AW_RECT_Y1, AW_MARCA_ON,
 AW_BG_HAY, AW_BG_R, AW_BG_G, AW_BG_B,
 AW_BC_HAY, AW_BC_R, AW_BC_G, AW_BC_B, AW_CA_HAY,
 AW_BS_W, AW_BS_ESTILO, AW_C_HAY, AW_C_R, AW_C_G, AW_C_B,
 AW_IC_HAY, AW_IC_R, AW_IC_G, AW_IC_B, AW_BORDE_HAY,
 AW_CH_HAY_SEL, AW_CH_SEL, AW_LEN_V, AW_LEN_T, AW_LEN_TU, AW_LEN_CA,
 AW_LEN_DA, AW_LEN_CONTENTS, AW_LEN_OPT, AW_TX_MAXLEN, AW_ALIN) = range(46)

# Campos nuevos en el hueco 46..63 (antes de AW_BUF_V=64)
AW_CA_ALFA = 47          # /CA 0..255 (255 = opaco)
AW_BM = 48               # /BM id 0..15 (color_pdf.BLEND_ID)
AW_ROT = 49              # /Rotate en grados (multiplo de 90)
AW_TX_FILESELECT = 50
AW_TX_DONTSPELL = 51
AW_CH_EDIT = 52
AW_CH_SORT = 53
AW_BTN_NOTOOGLE = 54
AW_PTS_N = 432           # numero de puntos en AW_PTS (0..16)
AW_PTS = 434             # 16 pares (x,y) en pixeles de dispositivo
AW_MAX_PTS = 16

AW_BUF_V = 64
AW_BUF_T = 112
AW_BUF_TU = 144
AW_BUF_CA = 176
AW_BUF_DA = 200
AW_BUF_CONTENTS = 240
AW_BUF_OPT = 304
AW_FIN_BUFFERS = AW_BUF_OPT + 128

CAMPOS = {
    'SUBTIPO': AW_SUBTIPO, 'FT': AW_FT, 'BTN_RADIO': AW_BTN_RADIO,
    'BTN_PUSHBUTTON': AW_BTN_PUSHBUTTON, 'TX_MULTILINEA': AW_TX_MULTILINEA,
    'TX_PASSWORD': AW_TX_PASSWORD, 'TX_COMB': AW_TX_COMB,
    'CH_COMBO': AW_CH_COMBO, 'CH_MULTISEL': AW_CH_MULTISEL,
    'F_FLAGS': AW_F_FLAGS, 'RECT_X0': AW_RECT_X0, 'RECT_Y0': AW_RECT_Y0,
    'RECT_X1': AW_RECT_X1, 'RECT_Y1': AW_RECT_Y1, 'MARCA_ON': AW_MARCA_ON,
    'BG_HAY': AW_BG_HAY, 'BG_R': AW_BG_R, 'BG_G': AW_BG_G, 'BG_B': AW_BG_B,
    'BC_HAY': AW_BC_HAY, 'BC_R': AW_BC_R, 'BC_G': AW_BC_G, 'BC_B': AW_BC_B,
    'CA_HAY': AW_CA_HAY, 'BS_W': AW_BS_W, 'BS_ESTILO': AW_BS_ESTILO,
    'C_HAY': AW_C_HAY, 'C_R': AW_C_R, 'C_G': AW_C_G, 'C_B': AW_C_B,
    'IC_HAY': AW_IC_HAY, 'IC_R': AW_IC_R, 'IC_G': AW_IC_G, 'IC_B': AW_IC_B,
    'BORDE_HAY': AW_BORDE_HAY, 'CH_HAY_SEL': AW_CH_HAY_SEL,
    'CH_SEL': AW_CH_SEL, 'LEN_V': AW_LEN_V, 'LEN_T': AW_LEN_T,
    'LEN_TU': AW_LEN_TU, 'LEN_CA': AW_LEN_CA, 'LEN_DA': AW_LEN_DA,
    'LEN_CONTENTS': AW_LEN_CONTENTS, 'LEN_OPT': AW_LEN_OPT,
    'TX_MAXLEN': AW_TX_MAXLEN, 'ALIN': AW_ALIN,
    'CA_ALFA': AW_CA_ALFA, 'BM': AW_BM, 'ROT': AW_ROT,
    'TX_FILESELECT': AW_TX_FILESELECT, 'TX_DONTSPELL': AW_TX_DONTSPELL,
    'CH_EDIT': AW_CH_EDIT, 'CH_SORT': AW_CH_SORT,
    'BTN_NOTOOGLE': AW_BTN_NOTOOGLE, 'PTS_N': AW_PTS_N,
}

BUFFERS = {
    'V': (AW_BUF_V, 48, AW_LEN_V),
    'T': (AW_BUF_T, 32, AW_LEN_T),
    'TU': (AW_BUF_TU, 32, AW_LEN_TU),
    'CA': (AW_BUF_CA, 24, AW_LEN_CA),
    'DA': (AW_BUF_DA, 40, AW_LEN_DA),
    'CONTENTS': (AW_BUF_CONTENTS, 64, AW_LEN_CONTENTS),
    'OPT': (AW_BUF_OPT, 128, AW_LEN_OPT),
}

CAPACIDAD = {AW_LEN_V: 48, AW_LEN_T: 32, AW_LEN_TU: 32, AW_LEN_CA: 24,
             AW_LEN_DA: 40, AW_LEN_CONTENTS: 64, AW_LEN_OPT: 128}

SUBTIPO_WIDGET = 0
SUBTIPO_FREETEXT = 1
SUBTIPO_TEXT = 2
SUBTIPO_LINK = 3
SUBTIPO_SQUARE = 4
SUBTIPO_CIRCLE = 5
SUBTIPO_LINE = 6
SUBTIPO_STAMP = 7
SUBTIPO_OTRA = 8
SUBTIPO_POLYGON = 9
SUBTIPO_POLYLINE = 10
SUBTIPO_HIGHLIGHT = 11
SUBTIPO_UNDERLINE = 12
SUBTIPO_SQUIGGLY = 13
SUBTIPO_STRIKEOUT = 14
SUBTIPO_INK = 15
SUBTIPO_CARET = 16
SUBTIPO_LIBRE = 255

FT_NINGUNO = 0
FT_BTN = 1
FT_TX = 2
FT_CH = 3
FT_SIG = 4

BEST_SOLIDO = 0
BEST_DISCONTINUO = 1
BEST_BEVEL = 2
BEST_INSET = 3
BEST_SUBRAYADO = 4

TXF_PASSWORD = 1
TXF_MULTILINEA = 2
TXF_COMB = 4


def crear_registro(campos=None):
    """Imagen de 512 celdas de un registro (pruebas / parser Python)."""
    arr = [0] * TAM_REGISTRO
    for k, v in (campos or {}).items():
        if k in CAMPOS:
            arr[CAMPOS[k]] = int(v) & 0xFFFFFFFFFFFFFFFF
        elif k == 'PTS':
            pts = list(v or [])[:AW_MAX_PTS]
            arr[AW_PTS_N] = len(pts)
            for i, (x, y) in enumerate(pts):
                arr[AW_PTS + 2 * i] = int(x)
                arr[AW_PTS + 2 * i + 1] = int(y)
        elif k in BUFFERS:
            off, cap, len_off = BUFFERS[k]
            data = v.encode('latin-1') if isinstance(v, str) else bytes(v)
            data = data[:cap]
            for i, ch in enumerate(data):
                arr[off + i] = ch
            if 'LEN_' + k not in (campos or {}):
                arr[len_off] = len(data)
        else:
            raise KeyError(k)
    return arr


# ---------------------------------------------------------------------------
# 2. Layout de celdas y trabajo
# ---------------------------------------------------------------------------

@dataclass
class LayoutWidgets:
    base_regs: int
    stride: int = TAM_REGISTRO
    max_anots: int = 8
    n_anots: int | None = None
    fb_log: int = FB_LOG
    pal_r: int = PAL_R_LOG
    pal_g: int = PAL_G_LOG
    pal_b: int = PAL_B_LOG
    pal_max: int = PAL_MAX
    ncol: int = 4339                 # TX_NCOL en lector.py
    wpx: int = 184
    hpx: int = 185
    work: int = 9000
    a_idx: int = FB_LAST_LOG + 1
    a_val: int = FB_LAST_LOG + 2
    a_out: int = FB_LAST_LOG + 3
    a_tmp: int = FB_LAST_LOG + 4
    presupuesto: int | None = None
    esc_pt100: int | None = None
    media_w: int | None = 182         # PW en lector.py
    modo_impresion: bool = False


AW_WORK_BASE = 9000


def layout_para_lector(cfg=None):
    """Layout por defecto con las celdas de lector.py (ver docstring)."""
    cfg = dict(cfg or {})
    return LayoutWidgets(
        base_regs=cfg['base_regs'],
        stride=cfg.get('stride', TAM_REGISTRO),
        max_anots=cfg.get('max_anots', 8),
        n_anots=cfg.get('n_anots'),
        fb_log=cfg.get('fb_log', FB_LOG),
        pal_r=cfg.get('pal_r', PAL_R_LOG),
        pal_g=cfg.get('pal_g', PAL_G_LOG),
        pal_b=cfg.get('pal_b', PAL_B_LOG),
        pal_max=cfg.get('pal_max', PAL_MAX),
        ncol=cfg.get('ncol', 4339),
        wpx=cfg.get('wpx', 184),
        hpx=cfg.get('hpx', 185),
        work=cfg.get('work', AW_WORK_BASE),
        a_idx=cfg.get('a_idx', FB_LAST_LOG + 1),
        a_val=cfg.get('a_val', FB_LAST_LOG + 2),
        a_out=cfg.get('a_out', FB_LAST_LOG + 3),
        a_tmp=cfg.get('a_tmp', FB_LAST_LOG + 4),
        presupuesto=cfg.get('presupuesto'),
        esc_pt100=cfg.get('esc_pt100'),
        media_w=cfg.get('media_w', 182),
        modo_impresion=bool(cfg.get('modo_impresion', False)),
    )


# ---------------------------------------------------------------------------
# 3. Mapas de bits 8x8 de marcas e iconos (constantes, como fuentes.GLIFOS)
# ---------------------------------------------------------------------------

def _mapa8(tramos=(), discos=()):
    filas = [0] * 8
    for y in range(8):
        for x in range(8):
            px, py = x + 0.5, y + 0.5
            dentro = False
            for (cx, cy, r) in discos:
                if (px - cx) ** 2 + (py - cy) ** 2 <= r * r:
                    dentro = True
            for (x0, y0, x1, y1, rad) in tramos:
                dx, dy = x1 - x0, y1 - y0
                l2 = dx * dx + dy * dy
                if l2 == 0:
                    t = 0.0
                else:
                    t = ((px - x0) * dx + (py - y0) * dy) / l2
                    t = max(0.0, min(1.0, t))
                ex, ey = px - (x0 + t * dx), py - (y0 + t * dy)
                if ex * ex + ey * ey <= rad * rad:
                    dentro = True
            if dentro:
                filas[y] |= 1 << x
    return tuple(filas)


MARCAS = {
    'check': _mapa8([(1.1, 4.6, 3.2, 6.9, 0.95),
                     (3.2, 6.9, 7.0, 1.3, 0.95)]),
    'circle': _mapa8([], [(4.0, 4.0, 3.2)]),
    'cross': _mapa8([(1.3, 1.5, 6.7, 6.5, 0.9),
                     (6.7, 1.5, 1.3, 6.5, 0.9)]),
    'square': _mapa8([(1.4, 1.4, 6.6, 1.4, 0.75),
                      (6.6, 1.4, 6.6, 6.6, 0.75),
                      (6.6, 6.6, 1.4, 6.6, 0.75),
                      (1.4, 6.6, 1.4, 1.4, 0.75)]),
    'diamond': _mapa8([(4.0, 0.8, 7.2, 4.0, 0.8),
                       (7.2, 4.0, 4.0, 7.2, 0.8),
                       (4.0, 7.2, 0.8, 4.0, 0.8),
                       (0.8, 4.0, 4.0, 0.8, 0.8)]),
    'star': _mapa8([(4.0, 4.0, 4.0, 0.6, 0.8),
                    (4.0, 4.0, 7.3, 2.8, 0.8),
                    (4.0, 4.0, 6.1, 7.1, 0.8),
                    (4.0, 4.0, 1.9, 7.1, 0.8),
                    (4.0, 4.0, 0.7, 2.8, 0.8),
                    (4.0, 0.6, 7.3, 2.8, 0.6),
                    (7.3, 2.8, 6.1, 7.1, 0.6),
                    (6.1, 7.1, 1.9, 7.1, 0.6),
                    (1.9, 7.1, 0.7, 2.8, 0.6),
                    (0.7, 2.8, 4.0, 0.6, 0.6)], [(4.0, 4.2, 1.8)]),
    'arrow': _mapa8([(1.5, 2.8, 4.0, 5.5, 0.8),
                     (4.0, 5.5, 6.5, 2.8, 0.8)]),
}
ESTILOS_MARCA = ('check', 'circle', 'cross', 'square', 'diamond', 'star')

# ---------------------------------------------------------------------------
# 4. Bloque de trabajo estatico (celdas con nombre)
# ---------------------------------------------------------------------------

_NOMBRES = (
    'Z', 'T0', 'T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'TP',
    'C0', 'C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C9', 'C10', 'C11',
    'C12', 'C13', 'C14', 'C15', 'C16', 'C17', 'C18', 'C19', 'C20', 'C21',
    'C22', 'C23', 'C24', 'C25', 'C26', 'C27',
    'LP1', 'LP2', 'LP3', 'LP4', 'CTRL', 'DV', 'FOUND', 'FLAG', 'RC1', 'RC2',
    'L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6', 'L7', 'L8', 'L9', 'L10', 'L11',
    'L12', 'L13', 'L14', 'L15', 'L16', 'L17', 'L18', 'L19', 'L20', 'L21',
    'L22', 'L23',
    'A0', 'A1', 'A2', 'A3', 'A4', 'A5', 'A6', 'A7', 'A8', 'A9', 'A10', 'A11',
    'A12', 'A13', 'A14', 'A15', 'A16', 'A17', 'A18', 'A19',
    'B0', 'B1', 'B2', 'B3', 'B4', 'B5', 'B6', 'B7', 'B8', 'B9', 'B10', 'B11',
    'B12', 'B13', 'B14', 'B15',
    'K0', 'K1', 'K2', 'K3', 'K4', 'K5', 'K6', 'K7', 'K8', 'K9', 'K10', 'K11',
    'K12', 'K13', 'K14', 'K15', 'K16', 'K17', 'K18', 'K19', 'K20', 'K21',
    'K22', 'K23', 'K24', 'K25', 'K26', 'K27',
    'REG', 'IANOT', 'NANOT', 'SUBT', 'FTW', 'ESC', 'S0', 'S1', 'S2', 'S3',
    'H0', 'H1',
    'BW', 'BEST', 'BIDX',
    'CX0', 'CY0', 'CX1', 'CY1',
    'RX0', 'RY0', 'RX1', 'RY1', 'RIDX',
    'WD', 'HT', 'POS', 'GAP', 'CNT', 'CNT2', 'ACC', 'LY', 'LX',
    'CR', 'CG', 'CB', 'CIDX', 'CR2', 'CG2', 'CB2', 'CIDX2',
    'MSTYLE', 'MW', 'MH', 'MS',
    'GX', 'GY', 'GCW', 'GCH', 'GCOL',
    'TX_INI', 'TX_LEN', 'TX_FS', 'TX_COL', 'TX_ALIN', 'TX_FLAGS',
    'TX_MAXLEN', 'TX_X0', 'TX_Y0', 'TX_X1', 'TX_Y1', 'TX_IX0', 'TX_IY0',
    'TX_IX1', 'TX_IY1', 'TX_CW', 'TX_CH', 'TX_ADV', 'TX_LH', 'TX_MAXC',
    'TX_N', 'TX_POS', 'TX_END', 'TX_K', 'TX_X', 'TX_Y', 'TX_BYTE',
    'TX_B', 'TX_C', 'TX_D', 'TX_E', 'TX_GH',
    'DA_EST', 'DA_NUM', 'DA_FRAC', 'DA_FDIG', 'DA_SIGN', 'DA_OP0', 'DA_OP1',
    'DA_OP2', 'DA_OP3', 'DA_L1', 'DA_L2', 'DA_L3', 'DA_LEN', 'DA_OLEN', 'DA_R', 'DA_G',
    'DA_B', 'DA_FS', 'DA_NTOK', 'DA_BYTE', 'DA_VAL', 'DA_IX',
    'EL_CX', 'EL_CY', 'EL_RX', 'EL_RY', 'EL_J', 'EL_ODD', 'EL_N', 'EL_ROOT',
    'EL_ROOT2', 'EL_HALF', 'EL_REM', 'EL_M', 'EL_DELTA', 'EL_TMP', 'EL_OLD',
    'EL_RELL',
    'LN_X', 'LN_Y', 'LN_DX', 'LN_DY', 'LN_SX', 'LN_SY', 'LN_MAJ', 'LN_MIN',
    'LN_ERR', 'LN_I', 'LN_W', 'LN_COL', 'LN_X1', 'LN_Y1',
)
_IDX_NOMBRE = {n: i for i, n in enumerate(_NOMBRES)}
_AW_ROWS = len(_NOMBRES)
_AW_PW = _AW_ROWS + 8
_AW_PCOND = _AW_PW + 48
_AW_PSEL1 = _AW_PCOND + 1
_AW_PSEL2 = _AW_PSEL1 + 1
N_WORK = _AW_PSEL2 + 1


# ---------------------------------------------------------------------------
# 5. Emisor BF
# ---------------------------------------------------------------------------

class EmisorWidgets:
    """Emite BF puro para las apariencias generadas en runtime."""

    def __init__(self, b, lay, casos=None):
        self.b = b
        self.lay = lay
        self.casos = None if casos is None else set(casos)
        wb = lay.work
        for n, i in _IDX_NOMBRE.items():
            setattr(self, n, wb + i)
        self.ROWS = wb + _AW_ROWS
        self._filas_cells = [self.ROWS + i for i in range(8)]
        self.PW = wb + _AW_PW
        self.P_COND = wb + _AW_PCOND
        self.P_SEL1 = wb + _AW_PSEL1
        self.P_SEL2 = wb + _AW_PSEL2
        self._pool = [getattr(self, 'C%d' % i) for i in range(28)]
        self._lp_pool = [getattr(self, 'L%d' % i) for i in range(24)]
        self.pintor = texto.PintorGlifoBF(lay.fb_log)
        self.esc_cell = lay.esc_pt100 if lay.esc_pt100 is not None else self.ESC
        self._buf_actual = AW_BUF_V

    # -- basicos -----------------------------------------------------------
    def _set(self, dst, src):
        if dst == src:
            return
        self.b.clear(dst)
        self.b.copy(src, dst, self.TP)

    def _add(self, dst, src):
        self.b.copy(src, dst, self.TP)

    def _sub(self, dst, src):
        self.b.sub_cell(dst, src, self.T3)

    def _not(self, a, out):
        # temporales propios (B13/B14) para admitir out == T0/T1
        self.b.clear(self.B14)
        self.b.copy(a, self.B14, self.TP)
        self.b.not_(self.B14, out, self.B13, scratch=self.TP)

    def _and(self, a, bb, out):
        # salida en B15 para admitir out == a o out == bb
        self.b.and_(a, bb, self.B15, self.T0)
        self._set(out, self.B15)

    def _or(self, a, bb, out):
        self.b.or_(a, bb, self.B15, self.T0)
        self._set(out, self.B15)

    def _lt(self, a, bb, out):
        for t in (self.T4, self.T5, self.T6):
            self.b.clear(t)
        self.b.lt(a, bb, out, self.T4, self.T5, self.T6, scratch=self.TP)

    def _eqc(self, src, k, out):
        self.b.eq_char(src, k, out, self.B12, self.B11)

    def _eqv(self, a, bb, out):
        self._lt(a, bb, self.T2)
        self._lt(bb, a, self.T3)
        self._or(self.T2, self.T3, self.T6)
        self._not(self.T6, out)

    def _le(self, a, bb, out):
        self._lt(bb, a, self.T2)
        self._not(self.T2, out)

    def _si(self, cond, fn):
        """if cond != 0: fn(); conserva cond (copia a una celda del pool)."""
        cc = self._pool.pop()
        self.b.clear(cc)
        self.b.copy(cond, cc, self.TP)
        self.b.if_(cc, fn)
        self._pool.append(cc)

    def _si_nz(self, cond, fn):
        self._si(cond, fn)

    def _si_z(self, cond, fn):
        self._not(cond, self.T2)
        self._si(self.T2, fn)

    def _min_into(self, dst, src):
        self._lt(src, dst, self.T2)
        self._si(self.T2, lambda: self._set(dst, src))

    def _max_into(self, dst, src):
        self._lt(dst, src, self.T2)
        self._si(self.T2, lambda: self._set(dst, src))

    def _mul_c(self, dst, src, k):
        b = self.b
        self._set(self.DV, src)
        b.clear(dst)
        for _ in range(k):
            b.copy(self.DV, dst, self.TP)

    def _div_c(self, dst, src, k):
        b = self.b
        self._set(self.DV, src)
        b.clear(dst)
        b.set(self.T7, k)

        def cuerpo():
            b.add(self.DV, -k)
            b.add(dst, 1)

        self._mientras_ge(self.LP1, self.LP2, self.DV, self.T7, cuerpo)

    def _div_var(self, dst, src, den):
        # dst = src // den (den > 0); preserva src y den
        b = self.b
        self._set(self.DV, src)
        b.clear(dst)

        def cuerpo():
            self._sub(self.DV, den)
            b.add(dst, 1)

        self._mientras_ge(self.LP1, self.LP2, self.DV, den, cuerpo)

    def _mientras_ge(self, ctrl, cond, src, kcell, body):
        # ctrl/cond se ignoran: se toman celdas frescas de _lp_pool para que
        # los bucles anidados (p. ej. _mil_a_byte dentro de _parsear_da) no
        # se pisen entre si.  El inversor usa B10 aparte (kcell suele ser T7).
        b = self.b
        c = self._lp_pool.pop()
        d = self._lp_pool.pop()
        b.set(c, 1)

        def vuelta():
            self._lt(src, kcell, d)             # d = src < k
            self._si(d, lambda: b.clear(c))
            self._not(d, self.B10)              # B10 = src >= k
            self._si(self.B10, body)
            b.clear(d)

        b.while_(c, vuelta)
        self._lp_pool.append(d)
        self._lp_pool.append(c)

    def _mientras_lt(self, ctrl, cond, src, kcell, body):
        b = self.b
        c = self._lp_pool.pop()
        d = self._lp_pool.pop()
        b.set(c, 1)

        def vuelta():
            self._lt(src, kcell, d)
            self._si(d, body)
            self._not(d, self.B10)
            self._si(self.B10, lambda: b.clear(c))
            b.clear(d)

        b.while_(c, vuelta)
        self._lp_pool.append(d)
        self._lp_pool.append(c)

    def _bit(self, src, k, out):
        b = self.b
        self._set(self.T0, src)
        for _ in range(k):
            b.clear(self.T1)
            b.set(self.T7, 2)

            def cuerpo():
                b.add(self.T0, -2)
                b.add(self.T1, 1)

            self._mientras_ge(self.LP1, self.LP2, self.T0, self.T7, cuerpo)
            self._set(self.T0, self.T1)
        b.clear(self.T1)
        b.set(self.T7, 2)

        def cuerpo2():
            b.add(self.T0, -2)
            b.add(self.T1, 1)

        self._mientras_ge(self.LP1, self.LP2, self.T0, self.T7, cuerpo2)
        b.clear(out)
        b.copy(self.T0, out, self.TP)

    def _max1(self, cell):
        self._si_z(cell, lambda: self.b.add(cell, 1))

    # -- acceso dinamico a la arena ---------------------------------------
    def _leer_arena(self, base, idx_cell, dst):
        b = self.b
        b.clear(self.lay.a_idx)
        b.copy(idx_cell, self.lay.a_idx, self.TP)
        texto.leer_celda(b, base, self.lay.a_idx, self.lay.a_out,
                         self.lay.a_tmp)
        b.clear(dst)
        b.copy(self.lay.a_out, dst, self.TP)

    def _escribir_arena(self, base, idx_cell, val_cell):
        b = self.b
        b.clear(self.lay.a_idx)
        b.copy(idx_cell, self.lay.a_idx, self.TP)
        b.clear(self.lay.a_val)
        b.copy(val_cell, self.lay.a_val, self.TP)
        texto.escribir_celda(b, base, self.lay.a_idx, self.lay.a_val,
                             self.lay.a_tmp)

    def _rd_off(self, dst, off_const, extra_cell=None):
        b = self.b
        b.clear(self.lay.a_idx)
        b.copy(self.REG, self.lay.a_idx, self.TP)
        if extra_cell is not None:
            b.copy(extra_cell, self.lay.a_idx, self.TP)
        if off_const:
            b.add(self.lay.a_idx, off_const)
        texto.leer_celda(b, self.lay.base_regs, self.lay.a_idx,
                         self.lay.a_out, self.lay.a_tmp)
        b.clear(dst)
        b.copy(self.lay.a_out, dst, self.TP)

    def _rd(self, dst, campo, extra_cell=None):
        self._rd_off(dst, campo, extra_cell)

    def _rd_byte_buf(self, dst, buf_rel, ini_cell=None, k_cell=None):
        b = self.b
        b.clear(self.lay.a_idx)
        b.copy(self.REG, self.lay.a_idx, self.TP)
        if ini_cell is not None:
            b.copy(ini_cell, self.lay.a_idx, self.TP)
        if k_cell is not None:
            b.copy(k_cell, self.lay.a_idx, self.TP)
        if buf_rel:
            b.add(self.lay.a_idx, buf_rel)
        texto.leer_celda(b, self.lay.base_regs, self.lay.a_idx,
                         self.lay.a_out, self.lay.a_tmp)
        b.clear(dst)
        b.copy(self.lay.a_out, dst, self.TP)

    def _rd_len(self, dst, len_off):
        self._rd(dst, len_off)
        cap = CAPACIDAD[len_off]
        self.b.set(self.T7, cap)
        self._lt(self.T7, dst, self.T2)
        self._si(self.T2, lambda: self._set(dst, self.T7))

    # -- paleta -------------------------------------------------------------
    def _asegurar_color(self, r, g, bb, out_idx):
        """out_idx = indice de paleta + 1 de (r,g,bb); lo anade si falta."""
        b = self.b
        lay = self.lay
        b.clear(self.FOUND)
        b.clear(self.CNT)
        self._set(self.CNT2, lay.ncol)

        def vuelta():
            def busca():
                self._leer_arena(lay.pal_r, self.CNT, self.T0)
                self._eqv(self.T0, r, self.T1)

                def si_r():
                    self._leer_arena(lay.pal_g, self.CNT, self.T2)
                    self._eqv(self.T2, g, self.T0)

                    def si_g():
                        self._leer_arena(lay.pal_b, self.CNT, self.T3)
                        self._eqv(self.T3, bb, self.T0)

                        def si_b():
                            b.set(self.FOUND, 1)
                            b.clear(out_idx)
                            b.copy(self.CNT, out_idx, self.TP)
                            b.add(out_idx, 1)

                        self._si(self.T0, si_b)

                    self._si(self.T0, si_g)

                self._si(self.T1, si_r)

            self._not(self.FOUND, self.T1)
            self._si(self.T1, busca)
            b.add(self.CNT, 1)
            b.sub(self.CNT2, 1)

        b.while_(self.CNT2, vuelta)

        def insertar():
            b.set(self.T7, lay.pal_max)
            self._lt(lay.ncol, self.T7, self.T2)

            def hay():
                self._set(self.T3, lay.ncol)
                b.add(lay.ncol, 1)

            def no_hay():
                b.set(self.T3, lay.pal_max - 1)

            self._si(self.T2, hay)
            self._not(self.T2, self.T7)
            self._si(self.T7, no_hay)
            self._escribir_arena(lay.pal_r, self.T3, r)
            self._escribir_arena(lay.pal_g, self.T3, g)
            self._escribir_arena(lay.pal_b, self.T3, bb)
            b.clear(out_idx)
            b.copy(self.T3, out_idx, self.TP)
            b.add(out_idx, 1)

        self._not(self.FOUND, self.T1)
        self._si(self.T1, insertar)

    def _color_de(self, has_off, r_off, g_off, b_off, idx_dst):
        """idx_dst = indice+1 del color (has,r,g,b) del registro; 0 si no."""
        b = self.b
        self._rd(self.H0, has_off)

        def si():
            self._rd(self.CR, r_off)
            self._rd(self.CG, g_off)
            self._rd(self.CB, b_off)
            self._asegurar_color(self.CR, self.CG, self.CB, idx_dst)

        self._si(self.H0, si)
        self._si_z(self.H0, lambda: b.clear(idx_dst))

    def _color_const(self, idx_dst, r, g, bb):
        b = self.b
        b.clear(self.CR)
        b.add(self.CR, r)
        b.clear(self.CG)
        b.add(self.CG, g)
        b.clear(self.CB)
        b.add(self.CB, bb)
        self._asegurar_color(self.CR, self.CG, self.CB, idx_dst)

    # -- rectangulos en el framebuffer -------------------------------------
    def _prep_relleno(self, x0, y0, x1, y1, idx=None):
        self._set(self.RX0, x0)
        self._set(self.RY0, y0)
        self._set(self.RX1, x1)
        self._set(self.RY1, y1)
        if idx is not None:
            self._set(self.RIDX, idx)

    def _emitir_relleno(self):
        """Pinta RX0..RY1 con RIDX (indice+1), recortado al clip CX0..CY1."""
        self._lt(self.RX0, self.CX0, self.T2)
        self._si(self.T2, lambda: self._set(self.RX0, self.CX0))
        self._lt(self.CX1, self.RX1, self.T2)
        self._si(self.T2, lambda: self._set(self.RX1, self.CX1))
        self._lt(self.RY0, self.CY0, self.T2)
        self._si(self.T2, lambda: self._set(self.RY0, self.CY0))
        self._lt(self.CY1, self.RY1, self.T2)
        self._si(self.T2, lambda: self._set(self.RY1, self.CY1))
        self._lt(self.RX0, self.RX1, self.T2)
        self._lt(self.RY0, self.RY1, self.T3)
        self._and(self.T2, self.T3, self.T5)
        self._si(self.T5, self._cuerpo_relleno)

    def _cuerpo_relleno(self):
        b = self.b
        lay = self.lay
        self._set(self.WD, self.RX1)
        self._sub(self.WD, self.RX0)
        self._set(self.HT, self.RY1)
        self._sub(self.HT, self.RY0)

        def pintar():
            b.clear(self.POS)
            self._set(self.T0, self.RY0)

            def fila0():
                self._add(self.POS, lay.wpx)
                b.sub(self.T0, 1)

            b.while_(self.T0, fila0)
            self._add(self.POS, self.RX0)
            self._set(self.GAP, lay.wpx)
            self._sub(self.GAP, self.WD)
            self._set(self.LY, self.HT)

            def fila():
                self._set(self.LX, self.WD)

                def px():
                    b.clear(lay.a_idx)
                    b.copy(self.POS, lay.a_idx, self.TP)
                    b.clear(lay.a_val)
                    b.copy(self.RIDX, lay.a_val, self.TP)
                    texto.escribir_celda(b, lay.fb_log, lay.a_idx,
                                         lay.a_val, lay.a_tmp)
                    b.add(self.POS, 1)
                    b.sub(self.LX, 1)

                b.while_(self.LX, px)
                self._add(self.POS, self.GAP)
                b.sub(self.LY, 1)

            b.while_(self.LY, fila)

        if lay.presupuesto is None:
            pintar()
            return

        def con_presupuesto():
            # cupo = presupuesto // WD ; HT = min(HT, cupo)
            self._set(self.T0, lay.presupuesto)
            b.clear(self.CNT2)

            def cupo():
                self._sub(self.T0, self.WD)
                b.add(self.CNT2, 1)

            self._mientras_ge(self.RC1, self.RC2, self.T0, self.WD, cupo)
            self._lt(self.CNT2, self.HT, self.T2)
            self._si(self.T2, lambda: self._set(self.HT, self.CNT2))
            b.clear(self.ACC)
            self._set(self.RC1, self.HT)

            def fila_b():
                self._add(self.ACC, self.WD)
                b.sub(self.RC1, 1)

            b.while_(self.RC1, fila_b)
            self._sub(lay.presupuesto, self.ACC)
            pintar()

        self._si_nz(lay.presupuesto, con_presupuesto)

    # -- bordes -------------------------------------------------------------
    def _calcular_borde(self, defw, usar_mk_bc, def_rgb):
        """Lee /BS //Border y el color del borde a BW, BEST, BIDX."""
        b = self.b
        b.clear(self.BW)
        b.clear(self.BEST)
        self._rd(self.T2, AW_BORDE_HAY)

        def con_borde():
            self._rd(self.BW, AW_BS_W)
            self._rd(self.BEST, AW_BS_ESTILO)

        def sin_borde():
            b.clear(self.BW)
            if defw:
                b.add(self.BW, defw)

        self._si(self.T2, con_borde)
        self._si_z(self.T2, sin_borde)
        b.clear(self.BIDX)
        if usar_mk_bc:
            self._color_de(AW_BC_HAY, AW_BC_R, AW_BC_G, AW_BC_B, self.BIDX)

            def color_c_mk():
                self._color_de(AW_C_HAY, AW_C_R, AW_C_G, AW_C_B, self.BIDX)

            self._si_z(self.BIDX, color_c_mk)
        else:
            self._color_de(AW_C_HAY, AW_C_R, AW_C_G, AW_C_B, self.BIDX)

        def por_defecto():
            if def_rgb is None:
                self._color_const(self.BIDX, 0, 0, 0)
            else:
                self._color_const(self.BIDX, *def_rgb)

        self._si_z(self.BIDX, por_defecto)

    def _banda(self, x0, y0, x1, y1):
        self._prep_relleno(x0, y0, x1, y1, self.BIDX)
        self._emitir_relleno()

    def _pintar_marco(self, x0c, y0c, x1c, y1c):
        """Marco de grosor BW, estilo BEST y color BIDX dentro de la caja."""
        b = self.b
        self._set(self.T0, x1c)
        self._sub(self.T0, x0c)
        self._div_c(self.T1, self.T0, 2)
        self._set(self.T0, y1c)
        self._sub(self.T0, y0c)
        self._div_c(self.T2, self.T0, 2)
        self._min_into(self.T1, self.T2)
        self._lt(self.T1, self.BW, self.T5)
        self._si(self.T5, lambda: self._set(self.BW, self.T1))

        def cuerpo():
            def subrayado():
                self._set(self.A10, y0c)
                self._add(self.A10, self.BW)
                self._banda(x0c, y0c, x1c, self.A10)

            def discontinuo():
                self._set(self.A10, y0c)
                self._add(self.A10, self.BW)     # y0+BW
                self._set(self.A11, y1c)
                self._sub(self.A11, self.BW)     # y1-BW
                self._set(self.A12, x0c)
                self._add(self.A12, self.BW)     # x0+BW
                self._set(self.A13, x1c)
                self._sub(self.A13, self.BW)     # x1-BW
                self._set(self.A14, x0c)

                def h_loop():
                    x = self.A14
                    self._set(self.A15, x)
                    b.add(self.A15, 3)
                    self._min_into(self.A15, x1c)
                    self._banda(x, y0c, self.A15, self.A10)
                    self._banda(x, self.A11, self.A15, y1c)
                    b.add(x, 6)

                self._mientras_lt(self.LP1, self.LP2, self.A14, x1c, h_loop)
                self._set(self.A14, self.A10)

                def v_loop():
                    y = self.A14
                    self._set(self.A15, y)
                    b.add(self.A15, 3)
                    self._min_into(self.A15, self.A11)
                    self._banda(x0c, y, self.A12, self.A15)
                    self._banda(self.A13, y, x1c, self.A15)
                    b.add(y, 6)

                self._mientras_lt(self.LP1, self.LP2, self.A14, self.A11,
                                  v_loop)

            def solido():
                self._set(self.A10, y0c)
                self._add(self.A10, self.BW)
                self._banda(x0c, y0c, x1c, self.A10)
                self._set(self.A10, y1c)
                self._sub(self.A10, self.BW)
                self._banda(x0c, self.A10, x1c, y1c)
                self._set(self.A11, y0c)
                self._add(self.A11, self.BW)
                self._set(self.A12, y1c)
                self._sub(self.A12, self.BW)
                self._set(self.A13, x0c)
                self._add(self.A13, self.BW)
                self._banda(x0c, self.A11, self.A13, self.A12)
                self._set(self.A14, x1c)
                self._sub(self.A14, self.BW)
                self._banda(self.A14, self.A11, x1c, self.A12)

            self._eqc(self.BEST, BEST_SUBRAYADO, self.T2)
            self._si(self.T2, subrayado)
            self._eqc(self.BEST, BEST_DISCONTINUO, self.T2)
            self._si(self.T2, discontinuo)
            self._eqc(self.BEST, BEST_SUBRAYADO, self.T2)
            self._eqc(self.BEST, BEST_DISCONTINUO, self.T3)
            self._or(self.T2, self.T3, self.T4)
            self._not(self.T4, self.T6)
            self._si(self.T6, solido)

        self._si_nz(self.BW, cuerpo)

    def _pintar_borde_caja(self, x0c, y0c, x1c, y1c):
        self._pintar_marco(x0c, y0c, x1c, y1c)

    # -- glifos y marcas ----------------------------------------------------
    def _cargar_glifo(self, byte_cell):
        b = self.b
        for i in range(8):
            b.clear(self.ROWS + i)
        for a in range(32, 127):
            filas = fuentes.GLIFOS.get(a, fuentes.VACIO)
            if not any(filas):
                continue
            self._eqc(byte_cell, a, self.T2)

            def carga(filas=filas):
                for i in range(8):
                    if filas[i]:
                        b.add(self.ROWS + i, filas[i])

            self._si(self.T2, carga)

    def _pintar_glifo_en(self, x_cell, y_cell, cw_cell, ch_cell, col_cell):
        b = self.b
        self._set(self.GX, x_cell)
        b.add(self.GX, 512)
        self._set(self.GY, y_cell)
        b.add(self.GY, 512)
        self._set(self.GCW, cw_cell)
        self._set(self.GCH, ch_cell)
        self._set(self.GCOL, col_cell)
        for c in (self.P_COND, self.P_SEL1, self.P_SEL2):
            b.clear(c)
        self.pintor.emitir_con_pagina(
            b, self.PW, self._filas_cells, self.GX, self.GY, self.GCW,
            self.GCH, self.GCOL, self.lay.a_idx, self.lay.a_val,
            self.lay.a_tmp, self.lay.wpx, self.lay.hpx, self.P_COND,
            self.P_SEL1, self.P_SEL2)

    def _cargar_filas(self, filas):
        b = self.b
        for i in range(8):
            b.clear(self.ROWS + i)
            if filas[i]:
                b.add(self.ROWS + i, filas[i])

    def _pintar_marca(self, estilo_cell, x0c, y0c, x1c, y1c, col_cell):
        """Marca 8x8 (0..5) centrada en la caja; bloque = 70% del menor lado."""
        b = self.b
        for i in range(8):
            b.clear(self.ROWS + i)
        self._set(self.K0, x0c)
        self._set(self.K1, y0c)
        self._set(self.K2, x1c)
        self._set(self.K3, y1c)
        self._set(self.K4, self.K2)
        self._sub(self.K4, self.K0)       # w
        self._set(self.K5, self.K3)
        self._sub(self.K5, self.K1)       # h
        self._set(self.K6, self.K4)
        self._min_into(self.K6, self.K5)
        self._mul_c(self.T0, self.K6, 7)
        self._div_c(self.K7, self.T0, 10)  # lado deseado en px
        self._div_c(self.K7, self.K7, 8)   # bloque por pixel fuente
        self._max1(self.K7)                # al menos bloque 1 (8x8)
        # K10 = 8*bloque (lado real)
        self._mul_c(self.K10, self.K7, 8)
        # si la caja mide menos de 8 px no se pinta marca
        self.b.set(self.T7, 8)
        self._lt(self.K6, self.T7, self.T2)

        def cuerpo():
            # x = K0 + (w - 8*bloque)//2 ; y = K1 + (h - 8*bloque)//2
            self._set(self.K8, self.K4)
            self._sub(self.K8, self.K10)
            self._div_c(self.K8, self.K8, 2)
            self._add(self.K8, self.K0)
            self._set(self.K9, self.K5)
            self._sub(self.K9, self.K10)
            self._div_c(self.K9, self.K9, 2)
            self._add(self.K9, self.K1)

            def pinta(estilo):
                self._cargar_filas(MARCAS[estilo])
                self._pintar_glifo_en(self.K8, self.K9, self.K7, self.K7,
                                      col_cell)

            for idx, nombre in enumerate(ESTILOS_MARCA + ('arrow',)):
                self._eqc(estilo_cell, idx, self.T2)
                self._si(self.T2, lambda nombre=nombre: pinta(nombre))

        self._not(self.T2, self.T7)
        self._si(self.T7, cuerpo)

    # -- motor de texto -----------------------------------------------------
    def _emitir_texto(self, buf_rel):
        """Params en TX_*; cadena en registro[buf_rel + TX_INI + k]."""
        b = self.b
        self._buf_actual = buf_rel
        self._set(self.TX_IX0, self.TX_X0)
        self._set(self.TX_IX1, self.TX_X1)
        self._set(self.TX_IY0, self.TX_Y0)
        self._set(self.TX_IY1, self.TX_Y1)
        self._set(self.A0, self.TX_X1)
        self._sub(self.A0, self.TX_X0)
        self._set(self.A1, self.TX_Y1)
        self._sub(self.A1, self.TX_Y0)
        self._lt(self.Z, self.A0, self.A2)
        self._lt(self.Z, self.A1, self.A3)
        self._and(self.A2, self.A3, self.A4)

        def valido():
            # relleno 2 px si la caja es >= 14x14; 1 px si >= 8x8; 0 si no
            b.set(self.T7, 14)
            self._lt(self.A0, self.T7, self.T2)
            self._lt(self.A1, self.T7, self.T3)
            self._or(self.T2, self.T3, self.A5)      # no grande (14)

            def grande():
                b.add(self.TX_IX0, 2)
                b.sub(self.TX_IX1, 2)
                b.add(self.TX_IY0, 2)
                b.sub(self.TX_IY1, 2)

            self._si_z(self.A5, grande)
            self._si_nz(self.A5, lambda: self._tx_pad_pequeno())

            def interior():
                self._set(self.TX_END, self.TX_LEN)
                self._eqc(self.TX_MAXLEN, 0, self.T2)
                self._not(self.T2, self.T3)
                self._si(self.T3, lambda: self._min_into(
                    self.TX_END, self.TX_MAXLEN))
                self._bit(self.TX_FLAGS, 1, self.TX_B)
                self._bit(self.TX_FLAGS, 2, self.TX_C)
                self._bit(self.TX_FLAGS, 4, self.TX_D)
                # bloques por pixel fuente del glifo 8x8:
                #   CW = max(1, (fs*5+32)//64)  CH = max(1, (fs+3)//8)
                self._mul_c(self.T0, self.TX_FS, 5)
                b.add(self.T0, 32)
                self._div_c(self.TX_CW, self.T0, 64)
                self._max1(self.TX_CW)
                self._set(self.T0, self.TX_FS)
                b.add(self.T0, 3)
                self._div_c(self.TX_CH, self.T0, 8)
                self._max1(self.TX_CH)
                # adaptar bloques a la caja interior si no caben
                self._set(self.T0, self.TX_IX1)
                self._sub(self.T0, self.TX_IX0)
                self._set(self.T1, self.TX_IY1)
                self._sub(self.T1, self.TX_IY0)
                self._mul_c(self.T2, self.TX_CH, 8)
                self._lt(self.T1, self.T2, self.A10)   # 8ch > ih
                if True:
                    def chico_h():
                        self._div_c(self.TX_CH, self.T1, 8)
                        self._max1(self.TX_CH)
                    self._si(self.A10, chico_h)
                self._mul_c(self.T2, self.TX_CW, 8)
                self._lt(self.T0, self.T2, self.A10)   # 8cw > iw
                if True:
                    def chico_w():
                        self._div_c(self.TX_CW, self.T0, 8)
                        self._max1(self.TX_CW)
                    self._si(self.A10, chico_w)
                self._mul_c(self.TX_GH, self.TX_CH, 8)
                # avance = 8*CW + max(1, fs//8)
                self._mul_c(self.T0, self.TX_CW, 8)
                self._div_c(self.T1, self.TX_FS, 8)
                self._max1(self.T1)
                self._set(self.TX_ADV, self.T0)
                self._add(self.TX_ADV, self.T1)
                # interlinea = 8*CH + max(1, (8*CH)//4)
                self._set(self.TX_LH, self.TX_GH)
                self._div_c(self.T0, self.TX_GH, 4)
                self._max1(self.T0)
                self._add(self.TX_LH, self.T0)

                def trabajar():
                    self._si_nz(self.TX_D, self._elegir_comb)
                    self._si_z(self.TX_D, self._elegir_multi)

                self._si_nz(self.TX_END, trabajar)

            self._lt(self.TX_IX0, self.TX_IX1, self.A2)
            self._lt(self.TX_IY0, self.TX_IY1, self.A3)
            self._and(self.A2, self.A3, self.A6)
            self._si(self.A6, interior)

        self._si(self.A4, valido)

    def _tx_pad_pequeno(self):
        b = self.b
        b.set(self.T7, 8)
        self._lt(self.A0, self.T7, self.T2)
        self._lt(self.A1, self.T7, self.T3)
        self._or(self.T2, self.T3, self.A5)          # < 8 -> sin relleno

        def uno():
            b.add(self.TX_IX0, 1)
            b.sub(self.TX_IX1, 1)
            b.add(self.TX_IY0, 1)
            b.sub(self.TX_IY1, 1)

        self._si_z(self.A5, uno)

    def _elegir_comb(self):
        self._si_nz(self.TX_MAXLEN, self._tx_comb)
        self._si_z(self.TX_MAXLEN, self._elegir_multi)

    def _elegir_multi(self):
        self._si_nz(self.TX_C, self._tx_multi)
        self._si_z(self.TX_C, self._tx_single)

    def _tx_mask_password(self):
        b = self.b

        def mask():
            self._eqc(self.TX_BYTE, 10, self.A5)
            self._eqc(self.TX_BYTE, 13, self.A6)
            self._or(self.A5, self.A6, self.A7)

            def pon():
                b.clear(self.TX_BYTE)
                b.add(self.TX_BYTE, 42)

            self._si_z(self.A7, pon)

        self._si_nz(self.TX_B, mask)

    def _tx_linea_x(self):
        b = self.b
        self._set(self.A0, self.TX_IX1)
        self._sub(self.A0, self.TX_IX0)
        self._set(self.TX_X, self.TX_IX0)
        self._eqc(self.TX_ALIN, 1, self.A2)

        def centro():
            self._lt(self.TX_N, self.A0, self.A3)

            def hace():
                self._set(self.T1, self.A0)
                self._sub(self.T1, self.TX_N)
                self._div_c(self.T1, self.T1, 2)
                self._add(self.TX_X, self.T1)

            self._si(self.A3, hace)

        self._si(self.A2, centro)
        self._eqc(self.TX_ALIN, 2, self.A2)

        def derecha():
            self._lt(self.TX_N, self.A0, self.A3)

            def hace():
                self._set(self.T1, self.TX_IX1)
                self._sub(self.T1, self.TX_N)
                self._set(self.TX_X, self.T1)

            self._si(self.A3, hace)

        self._si(self.A2, derecha)

    def _tx_centra_y(self):
        self._set(self.TX_Y, self.TX_IY0)
        self._set(self.A0, self.TX_IY1)
        self._sub(self.A0, self.TX_IY0)
        self._lt(self.TX_GH, self.A0, self.A2)

        def hace():
            self._set(self.T1, self.A0)
            self._sub(self.T1, self.TX_GH)
            self._div_c(self.T1, self.T1, 2)
            self._add(self.TX_Y, self.T1)

        self._si(self.A2, hace)

    def _tx_pinta_byte_si_cabe(self, buf_rel, pos_ini_cell, pos_k_cell):
        self._rd_byte_buf(self.TX_BYTE, buf_rel, pos_ini_cell, pos_k_cell)
        self._tx_mask_password()
        self._mul_c(self.A0, self.TX_CW, 8)
        self._add(self.A0, self.TX_X)
        self._le(self.A0, self.TX_IX1, self.A2)
        self._set(self.A3, self.TX_Y)
        self._add(self.A3, self.TX_GH)
        self._le(self.A3, self.TX_IY1, self.A4)
        self._and(self.A2, self.A4, self.A5)

        def pintar():
            self._eqc(self.TX_BYTE, 10, self.A6)
            self._eqc(self.TX_BYTE, 13, self.A7)
            self._or(self.A6, self.A7, self.A8)

            def dibuja():
                self._cargar_glifo(self.TX_BYTE)
                self._pintar_glifo_en(self.TX_X, self.TX_Y, self.TX_CW,
                                      self.TX_CH, self.TX_COL)

            self._si_z(self.A8, dibuja)

        self._si(self.A5, pintar)

    def _tx_single(self):
        b = self.b
        b.clear(self.TX_N)
        self._set(self.TX_K, self.TX_END)

        def acum():
            self._add(self.TX_N, self.TX_ADV)
            b.sub(self.TX_K, 1)

        b.while_(self.TX_K, acum)
        self._tx_linea_x()
        self._tx_centra_y()
        b.clear(self.TX_K)
        buf = self._buf_actual

        def cuerpo():
            self._tx_pinta_byte_si_cabe(buf, self.TX_INI, self.TX_K)
            self._add(self.TX_X, self.TX_ADV)
            b.add(self.TX_K, 1)

        self._mientras_lt(self.LP1, self.LP2, self.TX_K, self.TX_END, cuerpo)

    def _tx_comb(self):
        b = self.b
        buf = self._buf_actual
        self._set(self.A0, self.TX_IX1)
        self._sub(self.A0, self.TX_IX0)
        self._div_var(self.TX_N, self.A0, self.TX_MAXLEN)
        self._max1(self.TX_N)
        self._set(self.TX_X, self.TX_IX0)
        # pad = max(0, (cellw - 8*CW)//2)
        self._mul_c(self.T0, self.TX_CW, 8)
        self._lt(self.T0, self.TX_N, self.A2)

        def pad():
            self._set(self.T1, self.TX_N)
            self._sub(self.T1, self.T0)
            self._div_c(self.T1, self.T1, 2)
            self._add(self.TX_X, self.T1)

        self._si(self.A2, pad)
        self._tx_centra_y()
        b.clear(self.TX_K)

        def cuerpo():
            self._tx_pinta_byte_si_cabe(buf, self.TX_INI, self.TX_K)
            self._add(self.TX_X, self.TX_N)
            b.add(self.TX_K, 1)

        self._mientras_lt(self.LP1, self.LP2, self.TX_K, self.TX_END, cuerpo)

    def _tx_multi(self):
        b = self.b
        buf = self._buf_actual
        self._set(self.A0, self.TX_IX1)
        self._sub(self.A0, self.TX_IX0)
        self._div_var(self.TX_MAXC, self.A0, self.TX_ADV)
        self._max1(self.TX_MAXC)
        self._set(self.TX_POS, self.TX_INI)
        self._set(self.TX_Y, self.TX_IY0)
        b.set(self.LP3, 1)

        def vuelta():
            self._lt(self.Z, self.TX_END, self.A2)
            self._set(self.A3, self.TX_Y)
            self._add(self.A3, self.TX_GH)
            self._le(self.A3, self.TX_IY1, self.A4)
            self._and(self.A2, self.A4, self.A5)

            def linea():
                b.clear(self.TX_N)
                b.clear(self.TX_D)
                b.set(self.LP4, 1)

                def medir():
                    self._lt(self.TX_N, self.TX_MAXC, self.A6)
                    self._lt(self.TX_N, self.TX_END, self.A7)
                    self._and(self.A6, self.A7, self.A8)

                    def sigue():
                        self._rd_byte_buf(self.TX_BYTE, buf, self.TX_POS,
                                          self.TX_N)
                        self._eqc(self.TX_BYTE, 10, self.A9)
                        self._eqc(self.TX_BYTE, 13, self.A10)
                        self._or(self.A9, self.A10, self.A11)

                        def salto():
                            b.clear(self.LP4)

                        def normal():
                            b.add(self.TX_N, 1)
                            b.add(self.TX_D, 1)

                        self._si(self.A11, salto)
                        self._si_z(self.A11, normal)

                    self._si(self.A8, sigue)
                    self._not(self.A8, self.T7)
                    self._si(self.T7, lambda: b.clear(self.LP4))

                b.while_(self.LP4, medir)
                # ancho total = N*ADV -> A12 -> TX_N para _tx_linea_x
                b.clear(self.A12)
                self._set(self.T0, self.TX_N)

                def acum():
                    self._add(self.A12, self.TX_ADV)
                    b.sub(self.T0, 1)

                b.while_(self.T0, acum)
                self._set(self.TX_N, self.A12)
                self._tx_linea_x()
                b.clear(self.TX_K)

                def dibuja_k():
                    self._tx_pinta_byte_si_cabe(buf, self.TX_POS, self.TX_K)
                    self._add(self.TX_X, self.TX_ADV)
                    b.add(self.TX_K, 1)

                self._mientras_lt(self.LP1, self.LP2, self.TX_K, self.TX_D,
                                  dibuja_k)
                self._add(self.TX_POS, self.TX_D)
                self._sub(self.TX_END, self.TX_D)
                self._consumir_salto(buf)
                self._add(self.TX_Y, self.TX_LH)

            self._si(self.A5, linea)
            self._not(self.A5, self.T7)
            self._si(self.T7, lambda: b.clear(self.LP3))

        b.while_(self.LP3, vuelta)

    def _consumir_salto(self, buf_rel):
        b = self.b

        def hay():
            self._rd_byte_buf(self.TX_BYTE, buf_rel, self.TX_POS, None)
            self._eqc(self.TX_BYTE, 13, self.A6)

            def cr():
                b.add(self.TX_POS, 1)
                b.sub(self.TX_END, 1)

                def lf():
                    self._rd_byte_buf(self.TX_BYTE, buf_rel, self.TX_POS,
                                      None)
                    self._eqc(self.TX_BYTE, 10, self.A7)

                    def quita():
                        b.add(self.TX_POS, 1)
                        b.sub(self.TX_END, 1)

                    self._si(self.A7, quita)

                self._si_nz(self.TX_END, lf)

            self._si(self.A6, cr)
            self._eqc(self.TX_BYTE, 10, self.A8)

            def lf_solo():
                b.add(self.TX_POS, 1)
                b.sub(self.TX_END, 1)

            self._si(self.A8, lf_solo)

        self._si_nz(self.TX_END, hay)

    # -- /DA ----------------------------------------------------------------
    def _doble(self, dst, src):
        b = self.b
        b.clear(dst)
        b.copy(src, dst, self.TP)
        b.copy(src, dst, self.TP)

    def _mil_a_byte(self, src, out):
        """out = (clamp(src,0,1000)*51 + 100) // 200 = round(v*255/1000)."""
        b = self.b
        self._set(self.T0, src)
        b.set(self.T7, 1000)
        self._lt(self.T7, self.T0, self.T2)
        self._si(self.T2, lambda: self._set(self.T0, self.T7))
        # T1 = 2v ; T2 = 32v ; T3 = 51v
        self._doble(self.T1, self.T0)
        self._doble(self.T2, self.T1)      # 4v
        self._doble(self.A0, self.T2)      # 8v
        self._doble(self.A1, self.A0)      # 16v
        self._doble(self.A2, self.A1)      # 32v
        # rehacer con celdas correctas: 2v en T1, 16v en A1, 32v en A2
        b.clear(self.T3)
        b.copy(self.A2, self.T3, self.TP)  # 32v
        b.copy(self.A1, self.T3, self.TP)  # 16v
        b.copy(self.T1, self.T3, self.TP)  # 2v
        b.copy(self.T0, self.T3, self.TP)  # v
        b.add(self.T3, 100)
        b.clear(out)
        b.set(self.T7, 200)

        def cuerpo():
            b.add(self.T3, -200)
            b.add(out, 1)

        self._mientras_ge(self.LP1, self.LP2, self.T3, self.T7, cuerpo)

    def _milesima(self, dst):
        b = self.b
        self._set(self.T1, dst)
        for _ in range(10):
            self._doble(self.T2, self.T1)
            self._set(self.T1, self.T2)
        self._set(self.T0, dst)
        for _ in range(24):
            self._sub(self.T1, self.T0)
        self._set(dst, self.T1)

    def _da_push(self, val_cell):
        self._set(self.DA_OP3, self.DA_OP2)
        self._set(self.DA_OP2, self.DA_OP1)
        self._set(self.DA_OP1, self.DA_OP0)
        self._set(self.DA_OP0, val_cell)
        self.b.set(self.T7, 4)
        self._lt(self.DA_NTOK, self.T7, self.T2)
        self._si(self.T2, lambda: self.b.add(self.DA_NTOK, 1))

    def _da_fin_num(self):
        b = self.b
        self._set(self.DA_VAL, self.DA_NUM)
        self._milesima(self.DA_VAL)
        self._add(self.DA_VAL, self.DA_FRAC)
        self._si_nz(self.DA_SIGN, lambda: b.clear(self.DA_VAL))
        self._da_push(self.DA_VAL)
        b.clear(self.DA_NUM)
        b.clear(self.DA_FRAC)
        b.clear(self.DA_FDIG)
        b.clear(self.DA_SIGN)

    def _da_cierra_num(self):
        self._eqc(self.DA_EST, 1, self.A0)
        self._eqc(self.DA_EST, 4, self.A1)
        self._or(self.A0, self.A1, self.A2)
        self._si(self.A2, self._da_fin_num)

    def _da_cierra_op(self):
        self._eqc(self.DA_EST, 3, self.A0)
        self._si(self.A0, self._da_fin_op)

    def _da_fin_op(self):
        self._si_nz(self.DA_OLEN, self._da_despacha)

    def _da_despacha(self):
        b = self.b
        L1, L2, L3 = self.DA_L1, self.DA_L2, self.DA_L3
        for ch in (103, 71):
            self._eqc(L1, ch, self.A0)
            self._eqc(self.DA_OLEN, 1, self.A1)
            self._and(self.A0, self.A1, self.A2)
            self._si(self.A2, self._da_gris)
        for ch in (107, 75):
            self._eqc(L1, ch, self.A0)
            self._eqc(self.DA_OLEN, 1, self.A1)
            self._and(self.A0, self.A1, self.A2)
            self._si(self.A2, self._da_cmyk)
        for a, bb in ((114, 103), (82, 71)):
            self._eqc(L1, a, self.A0)
            self._eqc(L2, bb, self.A1)
            self._eqc(self.DA_OLEN, 2, self.A3)
            self._and(self.A0, self.A1, self.A4)
            self._and(self.A4, self.A3, self.A5)
            self._si(self.A5, self._da_rgb)
        self._eqc(L1, 84, self.A0)
        self._eqc(L2, 102, self.A1)
        self._eqc(self.DA_OLEN, 2, self.A3)
        self._and(self.A0, self.A1, self.A4)
        self._and(self.A4, self.A3, self.A5)
        self._si(self.A5, self._da_tf)
        # sc/scn/SC/SCN (2 o 3 letras empezando por s/S)
        for ch in (115, 83):
            self._eqc(L1, ch, self.A0)
            self._eqc(self.DA_OLEN, 2, self.A1)
            self._and(self.A0, self.A1, self.A2)
            self._si(self.A2, self._da_sc)
            self._eqc(L1, ch, self.A0)
            self._eqc(self.DA_OLEN, 3, self.A1)
            self._eqc(L3, 110, self.A3)
            self._eqc(L3, 78, self.A4)
            self._or(self.A3, self.A4, self.A3)
            self._and(self.A0, self.A1, self.A2)
            self._and(self.A2, self.A3, self.A4)
            self._si(self.A4, self._da_sc)
        b.clear(L1)
        b.clear(L2)
        b.clear(L3)
        b.clear(self.DA_OLEN)

    def _da_gris(self):
        self._mil_a_byte(self.DA_OP0, self.DA_R)
        self._set(self.DA_G, self.DA_R)
        self._set(self.DA_B, self.DA_R)

    def _da_cmyk(self):
        for canal, comp in ((self.DA_R, self.DA_OP3),
                            (self.DA_G, self.DA_OP2),
                            (self.DA_B, self.DA_OP1)):
            self._set(self.T0, comp)
            self._add(self.T0, self.DA_OP0)
            self.b.set(self.T7, 1000)
            self._lt(self.T7, self.T0, self.T2)
            self._si(self.T2, lambda: self._set(self.T0, self.T7))
            self.b.clear(self.DA_VAL)
            self.b.set(self.DA_VAL, 1000)
            self._sub(self.DA_VAL, self.T0)
            self._mil_a_byte(self.DA_VAL, canal)

    def _da_rgb(self):
        self._mil_a_byte(self.DA_OP2, self.DA_R)
        self._mil_a_byte(self.DA_OP1, self.DA_G)
        self._mil_a_byte(self.DA_OP0, self.DA_B)

    def _da_tf(self):
        self._set(self.T0, self.DA_OP0)
        self.b.add(self.T0, 5)
        self.b.clear(self.DA_FS)
        self.b.set(self.T7, 10)

        def cuerpo():
            self.b.add(self.T0, -10)
            self.b.add(self.DA_FS, 1)

        self._mientras_ge(self.LP1, self.LP2, self.T0, self.T7, cuerpo)

    def _da_sc(self):
        self.b.set(self.T7, 3)
        self._lt(self.DA_NTOK, self.T7, self.T2)
        self._si(self.T2, self._da_gris)
        self._not(self.T2, self.T7)
        self._si(self.T7, self._da_rgb)

    def _parsear_da(self):
        b = self.b
        for c in (self.DA_R, self.DA_G, self.DA_B):
            b.clear(c)
        b.set(self.DA_FS, 1200)
        for c in (self.DA_NTOK, self.DA_OP0, self.DA_OP1, self.DA_OP2,
                  self.DA_OP3, self.DA_L1, self.DA_L2, self.DA_L3,
                  self.DA_LEN, self.DA_OLEN, self.DA_NUM, self.DA_FRAC,
                  self.DA_FDIG, self.DA_SIGN, self.DA_EST, self.DA_IX):
            b.clear(c)
        self._rd_len(self.DA_LEN, AW_LEN_DA)

        def cuerpo():
            self._rd_byte_buf(self.DA_BYTE, AW_BUF_DA, self.DA_IX, None)
            self._da_byte()
            b.add(self.DA_IX, 1)

        self._mientras_lt(self.LP1, self.LP2, self.DA_IX, self.DA_LEN, cuerpo)
        self._da_cierra_num()
        self._da_cierra_op()
        b.clear(self.DA_EST)

    def _da_es_digito(self, out):
        b = self.b
        b.set(self.T7, 48)
        self._lt(self.DA_BYTE, self.T7, self.T2)
        b.set(self.T7, 57)
        self._lt(self.T7, self.DA_BYTE, self.T3)
        self._or(self.T2, self.T3, self.T4)
        self._not(self.T4, out)

    def _da_letra(self):
        b = self.b
        self._eqc(self.DA_EST, 1, self.A0)
        self._eqc(self.DA_EST, 4, self.A1)
        self._or(self.A0, self.A1, self.A2)
        self._si(self.A2, self._da_fin_num)
        self._eqc(self.DA_EST, 3, self.A2)
        self._si(self.A2, self._da_letra_acum)
        self._not(self.A2, self.A3)
        self._si(self.A3, self._da_op_inicio)

    def _da_op_inicio(self):
        b = self.b
        b.clear(self.DA_L1)
        b.clear(self.DA_L2)
        b.clear(self.DA_L3)
        b.clear(self.DA_OLEN)
        b.set(self.DA_EST, 3)
        self._da_letra_acum()

    def _da_letra_acum(self):
        b = self.b
        self._eqc(self.DA_OLEN, 0, self.A0)
        self._si(self.A0, lambda: self._set(self.DA_L1, self.DA_BYTE))
        self._eqc(self.DA_OLEN, 1, self.A0)
        self._si(self.A0, lambda: self._set(self.DA_L2, self.DA_BYTE))
        self._eqc(self.DA_OLEN, 2, self.A0)
        self._si(self.A0, lambda: self._set(self.DA_L3, self.DA_BYTE))
        b.set(self.T7, 3)
        self._lt(self.DA_OLEN, self.T7, self.A0)
        self._si(self.A0, lambda: b.add(self.DA_OLEN, 1))

    def _da_byte(self):
        b = self.b
        by = self.DA_BYTE
        self._da_es_digito(self.A0)
        self._si(self.A0, self._da_digito)
        # letra A-Z / a-z
        b.clear(self.A1)
        b.set(self.T7, 65)
        self._lt(by, self.T7, self.T2)
        self._not(self.T2, self.T2)
        b.set(self.T7, 90)
        self._lt(self.T7, by, self.T3)
        self._not(self.T3, self.T3)
        self._and(self.T2, self.T3, self.T4)
        self._add(self.A1, self.T4)
        b.set(self.T7, 97)
        self._lt(by, self.T7, self.T2)
        self._not(self.T2, self.T2)
        b.set(self.T7, 122)
        self._lt(self.T7, by, self.T3)
        self._not(self.T3, self.T3)
        self._and(self.T2, self.T3, self.T4)
        self._add(self.A1, self.T4)
        self._si(self.A1, self._da_letra)
        self._eqc(by, 47, self.A2)
        self._si(self.A2, self._da_slash)
        self._eqc(by, 46, self.A2)
        self._si(self.A2, self._da_punto)
        self._eqc(by, 45, self.A2)
        self._si(self.A2, self._da_menos)
        self._eqc(by, 43, self.A2)
        self._si(self.A2, self._da_mas)
        # espacio en blanco
        b.clear(self.A5)
        for ch in (32, 10, 13, 9, 12, 0):
            self._eqc(by, ch, self.A6)
            b.copy(self.A6, self.A5, self.TP)
            self._or(self.A5, self.A6, self.A7)
            self._set(self.A5, self.A7)
        self._si(self.A5, self._da_delim)

    def _da_delim(self):
        b = self.b
        self._da_cierra_num()
        self._da_cierra_op()
        b.clear(self.DA_EST)

    def _da_digito(self):
        b = self.b
        # si EST==4 -> digito fraccionario ; si no, parte entera (EST=1)
        self._eqc(self.DA_EST, 4, self.T4)
        self._si_nz(self.T4, self._da_dig_frac)
        self._si_z(self.T4, lambda: b.set(self.DA_EST, 1))
        self._si_z(self.T4, self._da_dig_ent)

    def _da_dig_ent(self):
        b = self.b
        self._mul_c(self.T1, self.DA_NUM, 10)
        self._set(self.DA_NUM, self.T1)
        self._set(self.T1, self.DA_BYTE)
        b.add(self.T1, -48)
        self._add(self.DA_NUM, self.T1)

    def _da_dig_frac(self):
        b = self.b
        self._set(self.T1, self.DA_BYTE)
        b.add(self.T1, -48)
        self._eqc(self.DA_FDIG, 0, self.A0)

        def cientos():
            self._mul_c(self.T2, self.T1, 100)
            self._add(self.DA_FRAC, self.T2)
            b.add(self.DA_FDIG, 1)

        self._si(self.A0, cientos)
        self._not(self.A0, self.A1)

        def resto():
            self._eqc(self.DA_FDIG, 1, self.A0)

            def decenas():
                self._mul_c(self.T2, self.T1, 10)
                self._add(self.DA_FRAC, self.T2)
                b.add(self.DA_FDIG, 1)

            self._si(self.A0, decenas)
            self._not(self.A0, self.A1)

            def ultimo():
                self._eqc(self.DA_FDIG, 2, self.A0)

                def unidades():
                    self._add(self.DA_FRAC, self.T1)
                    b.add(self.DA_FDIG, 1)

                self._si(self.A0, unidades)

            self._si(self.A1, ultimo)

        self._si(self.A1, resto)

    def _da_punto(self):
        b = self.b
        # el punto continua el numero (parte fraccionaria); solo cierra un
        # operador si lo hubiera.  Si ya venia de la parte entera (EST=1) se
        # conserva DA_NUM.  Si empieza un numero nuevo se limpia.
        self._da_cierra_op()
        self._eqc(self.DA_EST, 1, self.A0)
        self._not(self.A0, self.A1)

        def nuevo():
            b.clear(self.DA_NUM)
            b.clear(self.DA_SIGN)

        self._si(self.A1, nuevo)
        b.clear(self.DA_FRAC)
        b.clear(self.DA_FDIG)
        b.set(self.DA_EST, 4)

    def _da_menos(self):
        b = self.b
        self._da_cierra_num()
        self._da_cierra_op()
        b.clear(self.DA_NUM)
        b.clear(self.DA_FRAC)
        b.clear(self.DA_FDIG)
        b.set(self.DA_SIGN, 1)
        b.set(self.DA_EST, 1)

    def _da_mas(self):
        b = self.b
        self._da_cierra_num()
        self._da_cierra_op()
        b.clear(self.DA_NUM)
        b.clear(self.DA_FRAC)
        b.clear(self.DA_FDIG)
        b.clear(self.DA_SIGN)
        b.set(self.DA_EST, 1)

    def _da_slash(self):
        b = self.b
        self._da_cierra_num()
        self._da_cierra_op()
        b.set(self.DA_EST, 2)

    # -- tamano de fuente desde /DA ----------------------------------------
    def _fs_desde_da(self, alto_cell, out_fs):
        b = self.b
        self._set(self.A8, alto_cell)
        self._div_c(self.T0, self.DA_FS, 100)
        self._mul_c(self.T1, self.T0, 100)
        self._set(self.T2, self.DA_FS)
        self._sub(self.T2, self.T1)
        # px = (ent*esc)//100 + ((frac*esc)//100)//100
        b.clear(self.A1)
        self._set(self.LP1, self.T0)

        def acum():
            self._add(self.A1, self.esc_cell)
            b.sub(self.LP1, 1)

        b.while_(self.LP1, acum)
        self._div_c(self.A1, self.A1, 100)
        b.clear(self.A3)
        self._set(self.LP1, self.T2)

        def acum2():
            self._add(self.A3, self.esc_cell)
            b.sub(self.LP1, 1)

        b.while_(self.LP1, acum2)
        self._div_c(self.A3, self.A3, 100)
        self._div_c(self.A3, self.A3, 100)
        b.clear(out_fs)
        self._add(out_fs, self.A1)
        self._add(out_fs, self.A3)
        self._si_z(out_fs, lambda: self._fs_auto(self.A8, out_fs))
        b.set(self.T7, 256)
        self._lt(self.T7, out_fs, self.T2)
        self._si(self.T2, lambda: self._set(out_fs, self.T7))

    def _fs_auto(self, alto_cell, out_fs):
        b = self.b
        self._mul_c(self.T0, alto_cell, 3)
        self._div_c(self.T0, self.T0, 4)
        b.set(self.T7, 2)
        self._lt(self.T7, self.T0, self.T2)      # T0 > 2
        self._si(self.T2, lambda: self._sub(self.T0, self.T7))
        self._not(self.T2, self.T3)
        self._si(self.T3, lambda: b.clear(self.T0))
        b.set(self.T7, 6)
        self._max_into(self.T0, self.T7)
        self._set(out_fs, self.T0)

    # -- cadenas literales cortas (iconos / "Sig") -------------------------
    def _literal_centrado(self, cadena, x0c, y0c, x1c, y1c, fs_cell,
                          col_cell):
        self.b.set(self.A9, 1)
        self._literal_en_caja(cadena, x0c, y0c, x1c, y1c, fs_cell, col_cell,
                              self.A9)

    def _literal_en_caja(self, cadena, x0c, y0c, x1c, y1c, fs_cell, col_cell,
                         alin_cell):
        b = self.b
        datos = (cadena.encode('latin-1') if isinstance(cadena, str)
                 else bytes(cadena))
        self._mul_c(self.T0, fs_cell, 5)
        b.add(self.T0, 32)
        self._div_c(self.TX_CW, self.T0, 64)
        self._max1(self.TX_CW)
        self._set(self.T0, fs_cell)
        b.add(self.T0, 3)
        self._div_c(self.TX_CH, self.T0, 8)
        self._max1(self.TX_CH)
        self._mul_c(self.TX_GH, self.TX_CH, 8)
        self._mul_c(self.T0, self.TX_CW, 8)
        self._div_c(self.T1, fs_cell, 8)
        self._max1(self.T1)
        self._set(self.TX_ADV, self.T0)
        self._add(self.TX_ADV, self.T1)
        b.clear(self.TX_N)
        for _ in datos:
            self._add(self.TX_N, self.TX_ADV)
        self._set(self.TX_IX0, x0c)
        self._set(self.TX_IX1, x1c)
        self._set(self.TX_IY0, y0c)
        self._set(self.TX_IY1, y1c)
        self._set(self.TX_ALIN, alin_cell)
        self._tx_linea_x()
        self._tx_centra_y()

        def cuerpo():
            for ch in datos:
                self._mul_c(self.A0, self.TX_CW, 8)
                self._add(self.A0, self.TX_X)
                self._le(self.A0, self.TX_IX1, self.A2)
                self._set(self.A3, self.TX_Y)
                self._add(self.A3, self.TX_GH)
                self._le(self.A3, self.TX_IY1, self.A4)
                self._and(self.A2, self.A4, self.A5)

                def pinta(ch=ch):
                    self._cargar_filas(fuentes.GLIFOS.get(ch, fuentes.VACIO))
                    self._pintar_glifo_en(self.TX_X, self.TX_Y, self.TX_CW,
                                          self.TX_CH, col_cell)

                self._si(self.A5, pinta)
                self._add(self.TX_X, self.TX_ADV)

        self._si_nz(self.TX_GH, cuerpo)

    # -- cajas y bordes -----------------------------------------------------
    def _fondo_caja(self, def_rgb=None):
        if def_rgb is None:
            self._color_de(AW_BG_HAY, AW_BG_R, AW_BG_G, AW_BG_B, self.CIDX)
        else:
            self._rd(self.H0, AW_BG_HAY)

            def si():
                self._color_de(AW_BG_HAY, AW_BG_R, AW_BG_G, AW_BG_B,
                               self.CIDX)

            def no():
                self._color_const(self.CIDX, *def_rgb)

            self._si(self.H0, si)
            self._si_z(self.H0, no)

        def pinta():
            self._prep_relleno(self.CX0, self.CY0, self.CX1, self.CY1,
                               self.CIDX)
            self._emitir_relleno()

        self._si_nz(self.CIDX, pinta)

    def _caja_y_borde(self, defw, usar_mk_bc, bc_def_rgb, def_bg_rgb=None):
        self._fondo_caja(def_bg_rgb)
        self._calcular_borde(defw, usar_mk_bc, bc_def_rgb)
        self._pintar_borde_caja(self.CX0, self.CY0, self.CX1, self.CY1)

    def _color_da(self, idx_dst):
        self._asegurar_color(self.DA_R, self.DA_G, self.DA_B, idx_dst)

    def _ancho_borde_para_texto(self):
        b = self.b
        self._set(self.A0, self.BW)
        b.add(self.A0, 1)
        self._max1(self.A0)
        self._set(self.A1, self.CX1)
        self._sub(self.A1, self.CX0)
        self._set(self.A2, self.CY1)
        self._sub(self.A2, self.CY0)
        self._min_into(self.A1, self.A2)
        self._div_c(self.A1, self.A1, 4)
        self._lt(self.A1, self.A0, self.T2)
        self._si(self.T2, lambda: self._set(self.A0, self.A1))

    def _caja_interior(self, pad_cell):
        self._set(self.A3, self.CX0)
        self._add(self.A3, pad_cell)
        self._set(self.A4, self.CY0)
        self._add(self.A4, pad_cell)
        self._set(self.A5, self.CX1)
        self._sub(self.A5, pad_cell)
        self._set(self.A6, self.CY1)
        self._sub(self.A6, pad_cell)
        self._lt(self.A3, self.A5, self.T2)
        self._lt(self.A4, self.A6, self.T3)
        self._and(self.T2, self.T3, self.T5)

        def si_no():
            self._set(self.A3, self.CX0)
            self._set(self.A4, self.CY0)
            self._set(self.A5, self.CX1)
            self._set(self.A6, self.CY1)

        self._si_z(self.T5, si_no)

    # -- texto desde el registro -------------------------------------------
    def _texto_reg(self, buf_rel, len_off, x0c, y0c, x1c, y1c, alin=None,
                   flags_cell=None, maxlen_cell=None, fs_cell=None,
                   col_cell=None):
        b = self.b
        self._set(self.TX_X0, x0c)
        self._set(self.TX_Y0, y0c)
        self._set(self.TX_X1, x1c)
        self._set(self.TX_Y1, y1c)
        self._rd_len(self.TX_LEN, len_off)
        b.clear(self.TX_INI)
        if fs_cell is None:
            self._set(self.T0, self.TX_Y1)
            self._sub(self.T0, self.TX_Y0)
            self._fs_desde_da(self.T0, self.TX_FS)
        else:
            self._set(self.TX_FS, fs_cell)
        if col_cell is None:
            self._set(self.TX_COL, self.CIDX)
        else:
            self._set(self.TX_COL, col_cell)
        if alin is None:
            self._rd(self.TX_ALIN, AW_ALIN)
        else:
            self._set(self.TX_ALIN, alin)
        if flags_cell is None:
            b.clear(self.TX_FLAGS)
        else:
            self._set(self.TX_FLAGS, flags_cell)
        if maxlen_cell is None:
            b.clear(self.TX_MAXLEN)
        else:
            self._set(self.TX_MAXLEN, maxlen_cell)
        self._buf_actual = buf_rel
        self._emitir_texto(buf_rel)

    def _texto_slice(self, ini_cell, len_cell, x0c, y0c, x1c, y1c):
        b = self.b
        self._set(self.TX_INI, ini_cell)
        self._set(self.TX_LEN, len_cell)
        self._set(self.TX_X0, x0c)
        self._set(self.TX_Y0, y0c)
        self._set(self.TX_X1, x1c)
        self._set(self.TX_Y1, y1c)
        self._set(self.T0, self.TX_Y1)
        self._sub(self.T0, self.TX_Y0)
        self._fs_desde_da(self.T0, self.TX_FS)
        self._set(self.TX_COL, self.CIDX)
        self._rd(self.TX_ALIN, AW_ALIN)
        b.clear(self.TX_FLAGS)
        b.clear(self.TX_MAXLEN)
        self._buf_actual = AW_BUF_OPT
        self._emitir_texto(AW_BUF_OPT)

    # -- casos: anotacion ---------------------------------------------------
    def _anotacion(self, modo_impresion):
        b = self.b
        self._rd(self.SUBT, AW_SUBTIPO)
        self._eqc(self.SUBT, SUBTIPO_LIBRE, self.T2)

        def no_libre():
            b.clear(self.S0)
            self._rd(self.S1, AW_F_FLAGS)
            for bit in (0, 1):
                self._bit(self.S1, bit, self.S2)
                self._or(self.S0, self.S2, self.S3)
                self._set(self.S0, self.S3)
            if modo_impresion:
                self._bit(self.S1, 2, self.S2)
                self._not(self.S2, self.S3)
                self._or(self.S0, self.S3, self.S2)
                self._set(self.S0, self.S2)
            else:
                self._bit(self.S1, 5, self.S2)
                self._or(self.S0, self.S2, self.S3)
                self._set(self.S0, self.S3)
            self._not(self.S0, self.S2)

            def visible():
                self._cargar_clip()

                def valido():
                    self._parsear_da()
                    self._despachar_subtipo(modo_impresion)

                self._si(self.A19, valido)

            self._si(self.S2, visible)

        self._si_z(self.T2, no_libre)

    def _cargar_clip(self):
        self._rd(self.CX0, AW_RECT_X0)
        self._rd(self.CY0, AW_RECT_Y0)
        self._rd(self.CX1, AW_RECT_X1)
        self._rd(self.CY1, AW_RECT_Y1)
        self._lt(self.lay.wpx, self.CX1, self.T2)
        self._si(self.T2, lambda: self._set(self.CX1, self.lay.wpx))
        self._lt(self.lay.hpx, self.CY1, self.T2)
        self._si(self.T2, lambda: self._set(self.CY1, self.lay.hpx))
        self._lt(self.Z, self.CX0, self.T2)
        self._not(self.T2, self.T2)
        self._si(self.T2, lambda: self._set(self.CX0, self.Z))
        self._lt(self.Z, self.CY0, self.T2)
        self._not(self.T2, self.T2)
        self._si(self.T2, lambda: self._set(self.CY0, self.Z))
        self._lt(self.CX0, self.CX1, self.T2)
        self._lt(self.CY0, self.CY1, self.T3)
        self._and(self.T2, self.T3, self.A19)

    def _activo(self, tag):
        return self.casos is None or tag in self.casos

    def _despachar_subtipo(self, modo_impresion):
        widget_tags = ('widget_btn', 'widget_tx', 'widget_ch', 'widget_sig',
                       'widget_otro')
        for k, tag, fn in ((SUBTIPO_WIDGET, None, self._caso_widget),
                           (SUBTIPO_FREETEXT, 'freetext', self._caso_freetext),
                           (SUBTIPO_TEXT, 'text', self._caso_text),
                           (SUBTIPO_LINK, 'link', self._caso_link),
                           (SUBTIPO_SQUARE, 'square', self._caso_square),
                           (SUBTIPO_CIRCLE, 'circle', self._caso_circle),
                           (SUBTIPO_LINE, 'line', self._caso_line),
                           (SUBTIPO_STAMP, 'stamp', self._caso_stamp),
                           (SUBTIPO_POLYGON, 'polygon', self._caso_polygon),
                           (SUBTIPO_POLYLINE, 'polyline', self._caso_polyline),
                           (SUBTIPO_HIGHLIGHT, 'highlight', self._caso_highlight),
                           (SUBTIPO_UNDERLINE, 'underline', self._caso_underline),
                           (SUBTIPO_SQUIGGLY, 'squiggly', self._caso_squiggly),
                           (SUBTIPO_STRIKEOUT, 'strikeout', self._caso_strikeout),
                           (SUBTIPO_INK, 'ink', self._caso_ink),
                           (SUBTIPO_CARET, 'caret', self._caso_caret),
                           (SUBTIPO_OTRA, 'otra', self._caso_otra)):
            if tag is None:
                if not any(t in self.casos for t in widget_tags) \
                        if self.casos is not None else False:
                    continue
            elif not self._activo(tag):
                continue
            self._eqc(self.SUBT, k, self.T2)
            self._si(self.T2, fn)

    # --- Widget ------------------------------------------------------------
    def _caso_widget(self):
        self._rd(self.FTW, AW_FT)
        if self._activo('widget_btn'):
            self._eqc(self.FTW, FT_BTN, self.T2)
            self._si(self.T2, self._widget_btn)
        if self._activo('widget_tx'):
            self._eqc(self.FTW, FT_TX, self.T2)
            self._si(self.T2, self._widget_tx)
        if self._activo('widget_ch'):
            self._eqc(self.FTW, FT_CH, self.T2)
            self._si(self.T2, self._widget_ch)
        if self._activo('widget_sig'):
            self._eqc(self.FTW, FT_SIG, self.T2)
            self._si(self.T2, self._widget_sig)

        if self._activo('widget_otro'):
            def generico():
                self._caja_y_borde(1, True, (0, 0, 0))

            self._si_z(self.FTW, generico)

    def _widget_btn(self):
        b = self.b
        self._rd(self.H0, AW_BTN_PUSHBUTTON)
        self._si_nz(self.H0, self._widget_push)

        def no_push():
            self._caja_y_borde(1, True, (0, 0, 0))
            self._estilo_ca()
            self._color_da(self.CIDX)
            self._rd(self.T2, AW_MARCA_ON)

            def marca():
                self._set(self.A10, self.CX0)
                self._add(self.A10, self.BW)
                self._set(self.A11, self.CY0)
                self._add(self.A11, self.BW)
                self._set(self.A12, self.CX1)
                self._sub(self.A12, self.BW)
                self._set(self.A13, self.CY1)
                self._sub(self.A13, self.BW)
                self._pintar_marca(self.MSTYLE, self.A10, self.A11,
                                   self.A12, self.A13, self.CIDX)

            self._si(self.T2, marca)

        self._si_z(self.H0, no_push)

    def _estilo_ca(self):
        b = self.b
        b.clear(self.MSTYLE)
        self._rd(self.T3, AW_BTN_RADIO)
        self._si_nz(self.T3, lambda: b.set(self.MSTYLE, 1))
        self._rd(self.T2, AW_LEN_CA)

        def con_ca():
            self._rd_byte_buf(self.T0, AW_BUF_CA, None, None)
            for ch, est in ((52, 0), (56, 2), (108, 1), (76, 1), (110, 3),
                            (78, 3), (117, 4), (85, 4), (104, 5), (72, 5)):
                self._eqc(self.T0, ch, self.T2)
                self._si(self.T2, lambda est=est: b.set(self.MSTYLE, est))

        self._si_nz(self.T2, con_ca)

    def _widget_push(self):
        self._caja_y_borde(1, True, (0, 0, 0))
        self._color_da(self.CIDX)
        self._ancho_borde_para_texto()
        self._caja_interior(self.A0)
        self._set(self.K0, self.A3)
        self._set(self.K1, self.A4)
        self._set(self.K2, self.A5)
        self._set(self.K3, self.A6)
        self._rd(self.H0, AW_LEN_CA)

        def con_ca():
            self._texto_reg(AW_BUF_CA, AW_LEN_CA, self.K0, self.K1,
                            self.K2, self.K3)

        self._si_nz(self.H0, con_ca)

        def sin_ca():
            self._rd(self.H0, AW_LEN_T)

            def con_t():
                self._texto_reg(AW_BUF_T, AW_LEN_T, self.K0, self.K1,
                                self.K2, self.K3)

            self._si_nz(self.H0, con_t)

            def sin_t():
                self._texto_reg(AW_BUF_TU, AW_LEN_TU, self.K0, self.K1,
                                self.K2, self.K3)

            self._si_z(self.H0, sin_t)

        self._si_z(self.H0, sin_ca)

    def _widget_tx(self):
        b = self.b
        self._caja_y_borde(1, True, (0, 0, 0))
        self._color_da(self.CIDX)
        self._ancho_borde_para_texto()
        self._caja_interior(self.A0)
        self._set(self.K0, self.A3)
        self._set(self.K1, self.A4)
        self._set(self.K2, self.A5)
        self._set(self.K3, self.A6)
        b.clear(self.TX_FLAGS)
        self._rd(self.T2, AW_TX_PASSWORD)
        self._si_nz(self.T2, lambda: b.add(self.TX_FLAGS, TXF_PASSWORD))
        self._rd(self.T2, AW_TX_MULTILINEA)
        self._si_nz(self.T2, lambda: b.add(self.TX_FLAGS, TXF_MULTILINEA))
        self._rd(self.T2, AW_TX_COMB)
        self._si_nz(self.T2, lambda: b.add(self.TX_FLAGS, TXF_COMB))
        self._rd(self.TX_MAXLEN, AW_TX_MAXLEN)
        self._texto_reg(AW_BUF_V, AW_LEN_V, self.K0, self.K1, self.K2,
                        self.K3, flags_cell=self.TX_FLAGS,
                        maxlen_cell=self.TX_MAXLEN)

    def _widget_ch(self):
        b = self.b
        self._caja_y_borde(1, True, (0, 0, 0))
        self._color_da(self.CIDX)
        self._rd(self.H0, AW_CH_COMBO)
        self._si_nz(self.H0, self._widget_combo)
        self._si_z(self.H0, self._widget_lista)

    def _color_flecha(self, idx_dst):
        b = self.b
        self._eqc(self.DA_R, 0, self.A0)
        self._eqc(self.DA_G, 0, self.A1)
        self._eqc(self.DA_B, 0, self.A2)
        self._and(self.A0, self.A1, self.A3)
        self._and(self.A3, self.A2, self.A4)

        def oscuro():
            self._color_const(idx_dst, 96, 96, 96)

        def color():
            self._color_da(idx_dst)

        self._si(self.A4, oscuro)
        self._not(self.A4, self.A5)
        self._si(self.A5, color)

    def _widget_combo(self):
        b = self.b
        # K0=w, K1=h, K2=aw ; caja de texto K17..K20 ; flecha K13..K16
        self._set(self.K0, self.CX1)
        self._sub(self.K0, self.CX0)
        self._set(self.K1, self.CY1)
        self._sub(self.K1, self.CY0)
        self._set(self.K2, self.K0)
        self._min_into(self.K2, self.K1)
        self._div_c(self.K2, self.K2, 2)
        b.set(self.T7, 4)
        self._max_into(self.K2, self.T7)
        self._div_c(self.K3, self.K0, 3)
        self._min_into(self.K2, self.K3)
        self._max1(self.K2)
        self._ancho_borde_para_texto()
        self._caja_interior(self.A0)
        self._set(self.K17, self.A3)
        self._set(self.K18, self.A4)
        self._set(self.K19, self.A5)
        self._set(self.K20, self.A6)
        # recortar x1 del texto a CX1 - aw si queda > x0
        self._set(self.K21, self.CX1)
        self._sub(self.K21, self.K2)
        self._lt(self.K17, self.K21, self.T2)
        self._si(self.T2, lambda: self._min_into(self.K19, self.K21))
        # flecha
        self._color_flecha(self.CIDX2)
        self._set(self.K13, self.CX1)
        self._sub(self.K13, self.K2)
        self._set(self.K14, self.CY0)
        self._set(self.K15, self.CX1)
        self._set(self.K16, self.CY1)
        b.set(self.MSTYLE, 6)
        self._pintar_marca(self.MSTYLE, self.K13, self.K14, self.K15,
                           self.K16, self.CIDX2)
        # texto de la opcion seleccionada
        self._rd(self.H0, AW_CH_HAY_SEL)

        def con_sel():
            self._rd_len(self.A18, AW_LEN_OPT)

            def hay_opt():
                self._rd(self.K5, AW_CH_SEL)
                self._opt_linea(self.K5, self.K6, self.K7)

                def pintar():
                    self._texto_slice(self.K6, self.K7, self.K17, self.K18,
                                      self.K19, self.K20)

                self._si_nz(self.K7, pintar)

            self._si_nz(self.A18, hay_opt)

        self._si_nz(self.H0, con_sel)

    def _opt_linea(self, idx_cell, out_ini, out_len):
        """Linea idx (0-based) de BUF_OPT/LEN_OPT(A18) -> out_ini, out_len."""
        b = self.b
        b.clear(out_ini)
        b.clear(out_len)
        b.clear(self.K22)      # pos
        b.clear(self.K23)      # linea
        b.set(self.LP3, 1)

        def busca():
            self._lt(self.K22, self.A18, self.T2)
            self._lt(self.K23, idx_cell, self.T3)
            self._and(self.T2, self.T3, self.T4)

            def paso():
                self._rd_byte_buf(self.K24, AW_BUF_OPT, self.K22, None)
                self._eqc(self.K24, 10, self.T5)
                b.add(self.K22, 1)
                self._si(self.T5, lambda: b.add(self.K23, 1))

            self._si(self.T4, paso)
            self._not(self.T4, self.T7)
            self._si(self.T7, lambda: b.clear(self.LP3))

        b.while_(self.LP3, busca)
        self._set(out_ini, self.K22)
        self._set(self.K25, self.K22)
        b.set(self.LP4, 1)

        def mide():
            self._lt(self.K25, self.A18, self.T2)

            def paso():
                self._rd_byte_buf(self.K24, AW_BUF_OPT, self.K25, None)
                self._eqc(self.K24, 10, self.T5)
                self._si(self.T5, lambda: b.clear(self.LP4))
                self._not(self.T5, self.T6)
                self._si(self.T6, lambda: b.add(self.K25, 1))

            self._si(self.T2, paso)
            self._not(self.T2, self.T7)
            self._si(self.T7, lambda: b.clear(self.LP4))

        b.while_(self.LP4, mide)
        self._set(out_len, self.K25)
        self._sub(out_len, self.K22)

    def _widget_lista(self):
        b = self.b
        self._rd_len(self.A18, AW_LEN_OPT)
        self._ancho_borde_para_texto()
        self._caja_interior(self.A0)
        self._set(self.K0, self.A4)       # y actual
        self._set(self.K1, self.A18)      # len total
        self._set(self.K6, self.A3)       # x0
        self._set(self.K7, self.A5)       # x1
        self._set(self.K8, self.A6)       # y1
        # fs segun DA (o automatico con el alto interior)
        self._set(self.T0, self.K8)
        self._sub(self.T0, self.K0)
        self._fs_desde_da(self.T0, self.TX_FS)
        self._set(self.TX_LH, self.TX_FS)
        self._div_c(self.T0, self.TX_FS, 4)
        self._max1(self.T0)
        self._add(self.TX_LH, self.T0)
        b.clear(self.K2)                  # indice
        b.clear(self.K3)                  # ini
        self._rd(self.K4, AW_CH_HAY_SEL)
        self._rd(self.K5, AW_CH_SEL)
        b.set(self.LP3, 1)

        def fila():
            self._set(self.T0, self.K0)
            self._add(self.T0, self.TX_FS)
            self._le(self.T0, self.K8, self.T2)
            self._lt(self.K3, self.K1, self.T3)
            self._and(self.T2, self.T3, self.H0)

            def dentro():
                self._eqv(self.K2, self.K5, self.T5)
                self._and(self.T5, self.K4, self.T6)

                def resalta():
                    self._color_const(self.CIDX2, 192, 224, 255)
                    self._set(self.RX0, self.K6)
                    self._set(self.RY0, self.K0)
                    self._set(self.RX1, self.K7)
                    self._set(self.RY1, self.K0)
                    self._add(self.RY1, self.TX_LH)
                    self._set(self.RIDX, self.CIDX2)
                    self._emitir_relleno()

                self._si(self.T6, resalta)
                self._texto_lista_fila(self.K3, self.K1, self.K6, self.K0,
                                       self.K7, self.K8)
                self._add(self.K0, self.TX_LH)

            self._si(self.H0, dentro)
            self._not(self.H0, self.T7)
            self._si(self.T7, lambda: b.clear(self.LP3))

        b.while_(self.LP3, fila)

    def _texto_lista_fila(self, ini_cell, len_total_cell, x0c, y_cell, x1c,
                          y1c):
        b = self.b
        self._set(self.K10, ini_cell)
        b.set(self.LP4, 1)

        def mide():
            self._lt(self.K10, len_total_cell, self.T2)

            def paso():
                self._rd_byte_buf(self.K11, AW_BUF_OPT, self.K10, None)
                self._eqc(self.K11, 10, self.T5)
                self._si(self.T5, lambda: b.clear(self.LP4))
                self._not(self.T5, self.T6)
                self._si(self.T6, lambda: b.add(self.K10, 1))

            self._si(self.T2, paso)
            self._not(self.T2, self.T7)
            self._si(self.T7, lambda: b.clear(self.LP4))

        b.while_(self.LP4, mide)
        self._set(self.K11, self.K10)
        self._sub(self.K11, ini_cell)        # longitud de la linea
        self._set(self.K12, y_cell)
        self._add(self.K12, self.TX_LH)
        self._min_into(self.K12, y1c)        # y1 de la fila
        self._set(self.TX_INI, ini_cell)
        self._set(self.TX_LEN, self.K11)
        self._set(self.TX_COL, self.CIDX)
        self._rd(self.TX_ALIN, AW_ALIN)
        b.clear(self.TX_FLAGS)
        b.clear(self.TX_MAXLEN)
        self._set(self.TX_X0, x0c)
        self._set(self.TX_Y0, y_cell)
        self._set(self.TX_X1, x1c)
        self._set(self.TX_Y1, self.K12)
        self._buf_actual = AW_BUF_OPT
        self._emitir_texto(AW_BUF_OPT)
        # avanzar ini = K10 + 1 si K10 < len_total ; indice++
        self._set(ini_cell, self.K10)
        self._lt(self.K10, len_total_cell, self.T2)
        self._si(self.T2, lambda: b.add(ini_cell, 1))
        b.add(self.K2, 1)

    def _widget_sig(self):
        b = self.b
        self._caja_y_borde(1, True, (0, 0, 0))
        self._color_da(self.CIDX)
        self._ancho_borde_para_texto()
        self._caja_interior(self.A0)
        self._set(self.K0, self.A3)
        self._set(self.K1, self.A4)
        self._set(self.K2, self.A5)
        self._set(self.K3, self.A6)
        # Resumen multilinea de firma (firmas_bf.emitir_volcar_registro):
        # nombre, fecha, motivo, lugar, contacto y estado estructural.
        self._rd(self.H0, AW_LEN_CONTENTS)

        def con_resumen():
            self._set(self.T0, self.K3)
            self._sub(self.T0, self.K1)
            self._fs_desde_da(self.T0, self.TX_FS)
            b.clear(self.TX_FLAGS)
            b.add(self.TX_FLAGS, TXF_MULTILINEA)
            b.clear(self.TX_MAXLEN)
            self._texto_reg(AW_BUF_CONTENTS, AW_LEN_CONTENTS, self.K0,
                            self.K1, self.K2, self.K3,
                            flags_cell=self.TX_FLAGS,
                            maxlen_cell=self.TX_MAXLEN)

        self._si_nz(self.H0, con_resumen)

        def sin_resumen():
            self._rd(self.H0, AW_LEN_T)

            def con_t():
                self._texto_reg(AW_BUF_T, AW_LEN_T, self.K0, self.K1,
                                self.K2, self.K3)

            self._si_nz(self.H0, con_t)

            def literal():
                self._set(self.T0, self.K3)
                self._sub(self.T0, self.K1)
                self._fs_desde_da(self.T0, self.TX_FS)
                self._literal_centrado(b'Sig', self.K0, self.K1, self.K2,
                                       self.K3, self.TX_FS, self.CIDX)

            self._si_z(self.H0, literal)

        self._si_z(self.H0, sin_resumen)

    # --- anotaciones sin AP ------------------------------------------------
    def _caso_freetext(self):
        self._fondo_caja(None)
        self._calcular_borde(0, True, (0, 0, 0))
        self._pintar_borde_caja(self.CX0, self.CY0, self.CX1, self.CY1)
        self._color_da(self.CIDX)
        self._ancho_borde_para_texto()
        self._caja_interior(self.A0)
        self.b.clear(self.TX_FLAGS)
        self.b.add(self.TX_FLAGS, TXF_MULTILINEA)
        self.b.clear(self.TX_MAXLEN)
        self._texto_reg(AW_BUF_CONTENTS, AW_LEN_CONTENTS, self.A3, self.A4,
                        self.A5, self.A6, flags_cell=self.TX_FLAGS,
                        maxlen_cell=self.TX_MAXLEN)

    def _caso_text(self):
        self._caja_y_borde(1, True, (120, 100, 0), (255, 244, 160))
        self._color_da(self.CIDX)
        self._ancho_borde_para_texto()
        self._caja_interior(self.A0)
        self.b.set(self.TX_BYTE, 84)      # 'T' por defecto
        self._rd(self.T2, AW_LEN_T)

        def con_t():
            self._rd_byte_buf(self.TX_BYTE, AW_BUF_T, None, None)
            for letra in (67, 78, 63, 75, 80, 83):   # C N ? K P S
                self._eqc(self.TX_BYTE, letra, self.T3)
                self._si(self.T3, lambda letra=letra: self._set(
                    self.TX_BYTE, self._constante(letra)))

        self._si_nz(self.T2, con_t)
        self._set(self.TX_COL, self.CIDX)
        self._icono_en_caja(self.A3, self.A4, self.A5, self.A6)

    def _constante(self, k):
        # celda temporal con el valor k (se copia al momento)
        self.b.clear(self.T6)
        self.b.add(self.T6, k)
        return self.T6

    def _icono_en_caja(self, x0c, y0c, x1c, y1c):
        # copiar la caja a K17..K20 antes de que _fs_desde_da use A0..A3
        self._set(self.K17, x0c)
        self._set(self.K18, y0c)
        self._set(self.K19, x1c)
        self._set(self.K20, y1c)
        self._set(self.T0, self.K20)
        self._sub(self.T0, self.K18)
        self._fs_desde_da(self.T0, self.TX_FS)
        self._mul_c(self.T0, self.TX_FS, 5)
        self.b.add(self.T0, 32)
        self._div_c(self.TX_CW, self.T0, 64)
        self._max1(self.TX_CW)
        self._set(self.T0, self.TX_FS)
        self.b.add(self.T0, 3)
        self._div_c(self.TX_CH, self.T0, 8)
        self._max1(self.TX_CH)
        self._mul_c(self.TX_GH, self.TX_CH, 8)
        # ancho del glifo = 8*CW (guardado en K21)
        self._mul_c(self.K21, self.TX_CW, 8)
        # si no cabe (8*CW > w o GH > h), bloque 1 (8x8)
        self._set(self.K22, self.K19)
        self._sub(self.K22, self.K17)
        self._set(self.K23, self.K20)
        self._sub(self.K23, self.K18)
        self._le(self.K21, self.K22, self.T2)
        self._le(self.TX_GH, self.K23, self.T3)
        self._and(self.T2, self.T3, self.T4)
        self._not(self.T4, self.T5)
        self._si(self.T5, self._bloque_uno_icono)
        # x = K17 + max(0,(w-8cw)//2); y = K18 + max(0,(h-8ch)//2)
        self._set(self.TX_X, self.K17)
        self._set(self.T0, self.K19)
        self._sub(self.T0, self.K17)
        self._sub(self.T0, self.K21)
        self._lt(self.K21, self.T0, self.T2)

        def sx():
            self._div_c(self.T0, self.T0, 2)
            self._add(self.TX_X, self.T0)

        self._si(self.T2, sx)
        self._set(self.TX_Y, self.K18)
        self._set(self.T0, self.K20)
        self._sub(self.T0, self.K18)
        self._sub(self.T0, self.TX_GH)
        self._lt(self.TX_GH, self.T0, self.T2)

        def sy():
            self._div_c(self.T0, self.T0, 2)
            self._add(self.TX_Y, self.T0)

        self._si(self.T2, sy)
        self._cargar_glifo(self.TX_BYTE)
        self._pintar_glifo_en(self.TX_X, self.TX_Y, self.TX_CW, self.TX_CH,
                              self.TX_COL)

    def _bloque_uno_icono(self):
        self.b.set(self.TX_CW, 1)
        self.b.set(self.TX_CH, 1)
        self.b.set(self.TX_GH, 8)
        self._mul_c(self.K21, self.TX_CW, 8)

    def _caso_link(self):
        self._calcular_borde(0, True, (0, 0, 0))
        if True:
            self._pintar_borde_caja(self.CX0, self.CY0, self.CX1, self.CY1)

    def _caso_square(self):
        self._color_de(AW_IC_HAY, AW_IC_R, AW_IC_G, AW_IC_B, self.CIDX)

        def rell():
            self._prep_relleno(self.CX0, self.CY0, self.CX1, self.CY1,
                               self.CIDX)
            self._emitir_relleno()

        self._si_nz(self.CIDX, rell)
        self._calcular_borde(1, False, (0, 0, 0))
        self._pintar_borde_caja(self.CX0, self.CY0, self.CX1, self.CY1)

    def _caso_circle(self):
        self._color_de(AW_IC_HAY, AW_IC_R, AW_IC_G, AW_IC_B, self.CIDX2)

        def sin_ic():
            self._color_de(AW_BG_HAY, AW_BG_R, AW_BG_G, AW_BG_B,
                           self.CIDX2)

            def blanco():
                self._color_const(self.CIDX2, 255, 255, 255)

            self._si_z(self.CIDX2, blanco)

        self._si_z(self.CIDX2, sin_ic)
        self._calcular_borde(1, False, (0, 0, 0))
        self._set(self.EL_CX, self.CX0)
        self._add(self.EL_CX, self.CX1)
        self._div_c(self.EL_CX, self.EL_CX, 2)
        self._set(self.EL_CY, self.CY0)
        self._add(self.EL_CY, self.CY1)
        self._div_c(self.EL_CY, self.EL_CY, 2)
        self._set(self.EL_RX, self.CX1)
        self._sub(self.EL_RX, self.CX0)
        self._div_c(self.EL_RX, self.EL_RX, 2)
        self._set(self.EL_RY, self.CY1)
        self._sub(self.EL_RY, self.CY0)
        self._div_c(self.EL_RY, self.EL_RY, 2)
        self._max1(self.EL_RX)
        self._max1(self.EL_RY)
        # BW <= min(rx, ry)
        self._set(self.T0, self.EL_RX)
        self._min_into(self.T0, self.EL_RY)
        self._lt(self.T0, self.BW, self.T2)
        self._si(self.T2, lambda: self._set(self.BW, self.T0))
        # borde si BW>0
        self._lt(self.Z, self.BW, self.H0)

        def con_borde():
            self._set(self.EL_RELL, self.BIDX)
            self._elipse_rellena()
            self._sub(self.EL_RX, self.BW)
            self._sub(self.EL_RY, self.BW)
            self._set(self.EL_RELL, self.CIDX2)
            self._elipse_rellena()

        self._si(self.H0, con_borde)

        def solo_rell():
            self._set(self.EL_RELL, self.CIDX2)
            self._elipse_rellena()

        self._si_z(self.H0, solo_rell)

    def _elipse_rellena(self):
        self._lt(self.Z, self.EL_RX, self.A0)
        self._lt(self.Z, self.EL_RY, self.A1)
        self._and(self.A0, self.A1, self.A2)
        self._si_nz(self.EL_RELL, lambda: self._si(self.A2,
                                                   self._elipse_cuerpo))

    def _mul_var(self, dst, a, bb):
        b = self.b
        b.clear(dst)
        self._set(self.LP1, a)

        def cuerpo():
            self._add(dst, bb)
            b.sub(self.LP1, 1)

        b.while_(self.LP1, cuerpo)

    def _elipse_cuerpo(self):
        b = self.b
        for c in (self.EL_RX, self.EL_RY):
            pass
        self._doble(self.EL_M, self.EL_RY)
        self._set(self.EL_ROOT, self.EL_M)
        b.sub(self.EL_ROOT, 1)
        self._mul_var(self.EL_ROOT2, self.EL_ROOT, self.EL_ROOT)
        self._mul_var(self.EL_N, self.EL_M, self.EL_M)
        b.sub(self.EL_N, 1)
        b.set(self.EL_ODD, 1)
        self._mul_var(self.EL_TMP, self.EL_RX, self.EL_ROOT)
        self._div_var(self.EL_HALF, self.EL_TMP, self.EL_M)
        self._mul_var(self.T0, self.EL_HALF, self.EL_M)
        self._set(self.EL_REM, self.EL_TMP)
        self._sub(self.EL_REM, self.T0)
        self._set(self.EL_J, self.EL_RY)
        b.set(self.LP3, 1)

        def vuelta():
            def pinta():
                self._lt(self.Z, self.EL_HALF, self.T2)

                def span():
                    self._set(self.B0, self.EL_CX)
                    self._sub(self.B0, self.EL_HALF)
                    self._set(self.B1, self.EL_CX)
                    self._add(self.B1, self.EL_HALF)
                    # j ascendente = RY - J ; filas CY-1-j y CY+j
                    self._set(self.B2, self.EL_CY)
                    b.sub(self.B2, 1)
                    self._sub(self.B2, self.EL_RY)
                    self._add(self.B2, self.EL_J)
                    self._set(self.B3, self.B2)
                    b.add(self.B3, 1)
                    self._prep_relleno(self.B0, self.B2, self.B1, self.B3,
                                       self.EL_RELL)
                    self._emitir_relleno()
                    self._set(self.B2, self.EL_CY)
                    self._add(self.B2, self.EL_RY)
                    self._sub(self.B2, self.EL_J)
                    self._set(self.B3, self.B2)
                    b.add(self.B3, 1)
                    self._prep_relleno(self.B0, self.B2, self.B1, self.B3,
                                       self.EL_RELL)
                    self._emitir_relleno()

                self._si(self.T2, span)

            self._si(self.LP3, pinta)
            b.sub(self.EL_J, 1)
            self._si_z(self.EL_J, lambda: b.clear(self.LP3))
            self._si_nz(self.EL_J, self._elipse_actualiza)

        b.while_(self.LP3, vuelta)

    def _elipse_actualiza(self):
        b = self.b
        self._mul_c(self.EL_DELTA, self.EL_ODD, 4)
        b.add(self.EL_DELTA, 4)
        b.add(self.EL_ODD, 2)
        self._lt(self.EL_N, self.EL_DELTA, self.T2)
        self._si(self.T2, lambda: b.clear(self.EL_N))
        self._not(self.T2, self.T7)
        self._si(self.T7, lambda: self._sub(self.EL_N, self.EL_DELTA))
        self._set(self.EL_OLD, self.EL_ROOT)
        b.set(self.LP1, 1)

        def ajusta():
            self._lt(self.EL_N, self.EL_ROOT2, self.T2)

            def baja():
                self._doble(self.T0, self.EL_ROOT)
                b.sub(self.T0, 1)
                self._sub(self.EL_ROOT2, self.T0)
                b.sub(self.EL_ROOT, 1)

            self._si(self.T2, baja)
            self._not(self.T2, self.T7)
            self._si(self.T7, lambda: b.clear(self.LP1))

        b.while_(self.LP1, ajusta)
        self._set(self.A0, self.EL_OLD)
        self._sub(self.A0, self.EL_ROOT)
        b.set(self.LP2, 1)

        def cada():
            def paso():
                self._un_decremento()
                b.sub(self.A0, 1)

            self._si_nz(self.A0, paso)
            self._si_z(self.A0, lambda: b.clear(self.LP2))

        b.while_(self.LP2, cada)

    def _un_decremento(self):
        b = self.b
        b.set(self.LP4, 1)

        def ajusta():
            self._lt(self.EL_REM, self.EL_RX, self.T2)

            def suma():
                self._add(self.EL_REM, self.EL_M)
                b.sub(self.EL_HALF, 1)

            self._si(self.T2, suma)
            self._not(self.T2, self.T7)
            self._si(self.T7, lambda: b.clear(self.LP4))

        b.while_(self.LP4, ajusta)
        self._sub(self.EL_REM, self.EL_RX)

    def _caso_line(self):
        self._calcular_borde(1, False, (0, 0, 0))
        self._set(self.LN_W, self.BW)
        self._max1(self.LN_W)
        self._set(self.LN_COL, self.BIDX)
        self._rd(self.K24, AW_PTS_N)
        self._set_const_cell(self.K25, 2)
        self._le(self.K25, self.K24, self.K16)  # K16 = (2 <= npts)

        def con_pts():
            self._rd(self.LN_X, AW_PTS)
            self._rd(self.LN_Y, AW_PTS + 1)
            self._rd(self.LN_X1, AW_PTS + 2)
            self._rd(self.LN_Y1, AW_PTS + 3)
            self._si_nz(self.BIDX, self._linea_bresenham)

        def sin_pts():
            self._rd(self.LN_X, AW_RECT_X0)
            self._rd(self.LN_Y, AW_RECT_Y0)
            self._rd(self.LN_X1, AW_RECT_X1)
            self._rd(self.LN_Y1, AW_RECT_Y1)
            self._si_nz(self.BIDX, self._linea_bresenham)

        self._si_nz(self.K16, con_pts)
        self._si_z(self.K16, sin_pts)

    def _set_const_cell(self, dst, k):
        self.b.clear(dst)
        if k:
            if k <= 2000:
                self.b.add(dst, k)
            else:
                self.b.set(dst, k)

    def _leer_punto(self, px, py, pi_cell):
        """Lee AW_PTS[pi] en px,py (K26/K27 son temporales)."""
        b = self.b
        self._set(self.K26, pi_cell)
        b.clear(self.K27)
        b.copy(self.K26, self.K27, self.TP)
        b.copy(self.K26, self.K27, self.TP)
        self._rd_off(px, AW_PTS, self.K27)
        self._rd_off(py, AW_PTS + 1, self.K27)

    def _pinta_segmento(self, x0c, y0c, x1c, y1c, w_cell, col_cell):
        self._set(self.LN_X, x0c)
        self._set(self.LN_Y, y0c)
        self._set(self.LN_X1, x1c)
        self._set(self.LN_Y1, y1c)
        self._set(self.LN_W, w_cell)
        self._max1(self.LN_W)
        self._set(self.LN_COL, col_cell)
        self._si_nz(col_cell, self._linea_bresenham)

    def _color_anot_c(self, idx_dst, defecto=(0, 0, 0)):
        self._color_de(AW_C_HAY, AW_C_R, AW_C_G, AW_C_B, idx_dst)
        def por_def():
            self._color_const(idx_dst, *defecto)
        self._si_z(idx_dst, por_def)

    def _pinta_polilinea(self, cerrado, w_cell, col_cell):
        b = self.b
        self._rd(self.K24, AW_PTS_N)       # npts
        self._set_const_cell(self.K16, 0)  # i
        self._set_const_cell(self.K25, 2)
        self._le(self.K25, self.K24, self.K25)  # K25 = (2 <= npts)
        def hacer():
            b.set(self.LP1, 1)
            def vuelta():
                self._lt(self.K16, self.K24, self.T2)
                def cuerpo():
                    self._leer_punto(self.K4, self.K5, self.K16)
                    self._eqv(self.K16, self.Z, self.T2)
                    def primero():
                        self._set(self.K2, self.K4)
                        self._set(self.K3, self.K5)
                        self._set(self.K0, self.K4)
                        self._set(self.K1, self.K5)
                    def siguiente():
                        self._pinta_segmento(self.K0, self.K1, self.K4,
                                             self.K5, w_cell, col_cell)
                        self._set(self.K0, self.K4)
                        self._set(self.K1, self.K5)
                    self._si(self.T2, primero)
                    self._not(self.T2, self.T7)
                    self._si(self.T7, siguiente)
                    b.add(self.K16, 1)
                self._si(self.T2, cuerpo)
                self._lt(self.K16, self.K24, self.T3)
                self._not(self.T3, self.T7)
                self._si(self.T7, lambda: b.clear(self.LP1))
            b.while_(self.LP1, vuelta)
            if cerrado:
                self._pinta_segmento(self.K0, self.K1, self.K2, self.K3,
                                     w_cell, col_cell)
        self._si_nz(self.K25, hacer)

    def _bbox_puntos(self, x0c, y0c, x1c, y1c):
        """Recorre AW_PTS[0..n-1] y deja min/max en x0c,y0c,x1c,y1c."""
        b = self.b
        self._rd(self.K24, AW_PTS_N)
        self._set_const_cell(self.K16, 0)
        self._leer_punto(x0c, y0c, self.K16)
        self._set(x1c, x0c)
        self._set(y1c, y0c)
        self._set_const_cell(self.K16, 1)
        b.set(self.LP1, 1)
        def vuelta():
            self._lt(self.K16, self.K24, self.T2)
            def dentro():
                self._leer_punto(self.K25, self.K26, self.K16)
                # K25=x, K26=y; K27 libre (lo usa _leer_punto)
                self._lt(self.K25, x0c, self.T3)
                self._si(self.T3, lambda: self._set(x0c, self.K25))
                self._lt(x1c, self.K25, self.T3)
                self._si(self.T3, lambda: self._set(x1c, self.K25))
                self._lt(self.K26, y0c, self.T3)
                self._si(self.T3, lambda: self._set(y0c, self.K26))
                self._lt(y1c, self.K26, self.T3)
                self._si(self.T3, lambda: self._set(y1c, self.K26))
                b.add(self.K16, 1)
            self._si(self.T2, dentro)
            self._lt(self.K16, self.K24, self.T3)
            self._not(self.T3, self.T7)
            self._si(self.T7, lambda: b.clear(self.LP1))
        b.while_(self.LP1, vuelta)

    def _set_idx_c(self, idx_cell, val_cell):
        for i in range(16):
            self._eqc(idx_cell, i, self.T5)
            self._si(self.T5, lambda i=i: self._set(self.K0 + i, val_cell))

    def _leer_c_idx(self, dst, idx_cell):
        self.b.clear(dst)
        for i in range(16):
            self._eqc(idx_cell, i, self.T5)
            self._si(self.T5, lambda i=i: self._set(dst, self.K0 + i))

    def _rellenar_poligono(self, col_idx):
        """Relleno par-impar por filas de AW_PTS[0..n-1] en col_idx.

        K0..K15 cruces, K16 ncross, K17 fila y, K18 arista, K19..K22 bbox,
        K23/K25 temps, K24 npts; aristas en A2..A13,A17..A19.
        """
        b = self.b
        self._rd(self.K24, AW_PTS_N)
        self._set_const_cell(self.K25, 3)
        self._le(self.K25, self.K24, self.K25)
        def hacer():
            self._bbox_puntos(self.K19, self.K21, self.K20, self.K22)
            self._set(self.K17, self.K21)
            b.set(self.LP1, 1)
            def fila():
                self._lt(self.K17, self.K22, self.T2)
                def dentro_fila():
                    self._set_const_cell(self.K16, 0)
                    self._set_const_cell(self.K18, 0)
                    b.set(self.LP2, 1)
                    def arista():
                        self._lt(self.K18, self.K24, self.T3)
                        def dentro_arista():
                            self._leer_punto(self.A2, self.A3, self.K18)
                            self._set(self.K23, self.K18)
                            b.add(self.K23, 1)
                            self._lt(self.K23, self.K24, self.T2)
                            def wrap():
                                self._set_const_cell(self.K23, 0)
                            self._not(self.T2, self.T5)
                            self._si(self.T5, wrap)
                            self._leer_punto(self.A4, self.A5, self.K23)
                            # cruza si (y0 <= y < y1) o (y1 <= y < y0)
                            # (los intermedios van en K25..K27: _lt pisa T4..T6)
                            self._le(self.A3, self.K17, self.K25)
                            self._lt(self.K17, self.A5, self.K26)
                            self._and(self.K25, self.K26, self.K25)
                            self._le(self.A5, self.K17, self.K26)
                            self._lt(self.K17, self.A3, self.K27)
                            self._and(self.K26, self.K27, self.K26)
                            self._or(self.K25, self.K26, self.K25)
                            def cruza():
                                self._le(self.A3, self.A5, self.T5)
                                def ya_orden():
                                    self._set(self.A6, self.A2)
                                    self._set(self.A7, self.A3)
                                    self._set(self.A8, self.A4)
                                    self._set(self.A9, self.A5)
                                def al_reves():
                                    self._set(self.A6, self.A4)
                                    self._set(self.A7, self.A5)
                                    self._set(self.A8, self.A2)
                                    self._set(self.A9, self.A3)
                                self._si(self.T5, ya_orden)
                                self._not(self.T5, self.T6)
                                self._si(self.T6, al_reves)
                                # A18 = y - ya (>=0) ; A19 = |xb - xa| >= 0
                                self._set(self.A18, self.K17)
                                self._sub(self.A18, self.A7)
                                self._set_const_cell(self.A10, 0)
                                self._le(self.A6, self.A8, self.T2)
                                def x_pos():
                                    self._set(self.A19, self.A8)
                                    self._sub(self.A19, self.A6)
                                def x_neg():
                                    self._set_const_cell(self.A10, 1)
                                    self._set(self.A19, self.A6)
                                    self._sub(self.A19, self.A8)
                                self._si(self.T2, x_pos)
                                self._si_z(self.T2, x_neg)
                                # A11 = A18 * A19
                                b.clear(self.A11)
                                self._set(self.A12, self.A18)
                                b.set(self.LP3, 1)
                                def mul():
                                    self._lt(self.Z, self.A12, self.T2)
                                    def suma():
                                        self._add(self.A11, self.A19)
                                        b.sub(self.A12, 1)
                                    self._si(self.T2, suma)
                                    self._lt(self.Z, self.A12, self.T3)
                                    self._not(self.T3, self.T7)
                                    self._si(self.T7, lambda: b.clear(self.LP3))
                                b.while_(self.LP3, mul)
                                self._set(self.A13, self.A9)
                                self._sub(self.A13, self.A7)
                                self._max1(self.A13)
                                self._div_var(self.A17, self.A11, self.A13)
                                self._set(self.A18, self.A6)
                                def mas():
                                    self._add(self.A18, self.A17)
                                def menos():
                                    self._sub(self.A18, self.A17)
                                self._si_z(self.A10, mas)
                                self._si_nz(self.A10, menos)
                                self._set_const_cell(self.K25, 16)
                                self._lt(self.K16, self.K25, self.T2)
                                def guarda():
                                    self._set_idx_c(self.K16, self.A18)
                                    b.add(self.K16, 1)
                                self._si(self.T2, guarda)
                            self._si_nz(self.K25, cruza)
                            b.add(self.K18, 1)
                        self._si(self.T3, dentro_arista)
                        self._lt(self.K18, self.K24, self.T3)
                        self._not(self.T3, self.T7)
                        self._si(self.T7, lambda: b.clear(self.LP2))
                    b.while_(self.LP2, arista)
                    # ordenar K0..K[ncross-1] (burbuja)
                    b.set(self.LP3, 1)
                    def bucle_ord():
                        self._set_const_cell(self.A19, 0)  # swaps
                        self._set_const_cell(self.K18, 0)
                        b.set(self.LP4, 1)
                        def pasada():
                            self._set(self.K25, self.K18)
                            b.add(self.K25, 1)
                            self._lt(self.K25, self.K16, self.T3)
                            def compara():
                                self._leer_c_idx(self.A17, self.K18)
                                self._leer_c_idx(self.A18, self.K25)
                                self._lt(self.A18, self.A17, self.T2)
                                def swap():
                                    self._set_idx_c(self.K18, self.A18)
                                    self._set_idx_c(self.K25, self.A17)
                                    self._set_const_cell(self.A19, 1)
                                self._si(self.T2, swap)
                                b.add(self.K18, 1)
                            self._si(self.T3, compara)
                            self._lt(self.K25, self.K16, self.T3)
                            self._not(self.T3, self.T7)
                            self._si(self.T7, lambda: b.clear(self.LP4))
                        b.while_(self.LP4, pasada)
                        self._eqv(self.A19, self.Z, self.T3)
                        self._si(self.T3, lambda: b.clear(self.LP3))
                    b.while_(self.LP3, bucle_ord)
                    # pintar tramos pares
                    self._set_const_cell(self.K18, 0)
                    b.set(self.LP4, 1)
                    def tramos():
                        self._set(self.K25, self.K18)
                        b.add(self.K25, 1)
                        self._lt(self.K25, self.K16, self.T3)
                        def pinta():
                            self._leer_c_idx(self.A17, self.K18)
                            self._leer_c_idx(self.A18, self.K25)
                            self._set(self.RY0, self.K17)
                            self._set(self.RY1, self.K17)
                            b.add(self.RY1, 1)
                            self._prep_relleno(self.A17, self.RY0, self.A18,
                                               self.RY1, col_idx)
                            self._emitir_relleno()
                            self._set(self.K18, self.K25)
                            b.add(self.K18, 1)
                        self._si(self.T3, pinta)
                        self._set(self.K25, self.K18)
                        b.add(self.K25, 1)
                        self._lt(self.K25, self.K16, self.T3)
                        self._not(self.T3, self.T7)
                        self._si(self.T7, lambda: b.clear(self.LP4))
                    b.while_(self.LP4, tramos)
                    b.add(self.K17, 1)
                self._si(self.T2, dentro_fila)
                self._lt(self.K17, self.K22, self.T3)
                self._not(self.T3, self.T7)
                self._si(self.T7, lambda: b.clear(self.LP1))
            b.while_(self.LP1, fila)
        self._si_nz(self.K25, hacer)

    def _caso_polygon(self):
        self._color_de(AW_IC_HAY, AW_IC_R, AW_IC_G, AW_IC_B, self.CIDX2)
        def rell():
            self._rellenar_poligono(self.CIDX2)
        self._si_nz(self.CIDX2, rell)
        self._calcular_borde(1, False, (0, 0, 0))
        self._pinta_polilinea(True, self.BW, self.BIDX)

    def _caso_polyline(self):
        self._calcular_borde(1, False, (0, 0, 0))
        self._pinta_polilinea(False, self.BW, self.BIDX)

    def _caso_ink(self):
        self._calcular_borde(1, False, (0, 0, 0))
        self._pinta_polilinea(False, self.BW, self.BIDX)

    def _caso_caret(self):
        self._calcular_borde(1, False, (0, 0, 0))
        self._set(self.LN_W, self.BW)
        self._max1(self.LN_W)
        self._set(self.LN_COL, self.BIDX)
        self._pinta_segmento(self.CX0, self.CY0, self.CX1, self.CY1,
                             self.LN_W, self.LN_COL)

    def _quads_iter(self, fn):
        """Recorre AW_PTS en grupos de 4 y llama fn(q_idx_cell)."""
        b = self.b
        self._rd(self.K24, AW_PTS_N)
        self._set_const_cell(self.K18, 0)
        b.set(self.LP1, 1)
        def vuelta():
            self._set(self.K25, self.K18)
            b.add(self.K25, 3)
            self._lt(self.K25, self.K24, self.T2)
            def dentro():
                fn(self.K18)
                b.add(self.K18, 4)
            self._si(self.T2, dentro)
            self._set(self.K25, self.K18)
            b.add(self.K25, 3)
            self._lt(self.K25, self.K24, self.T3)
            self._not(self.T3, self.T7)
            self._si(self.T7, lambda: b.clear(self.LP1))
        b.while_(self.LP1, vuelta)

    def _cuad_bbox(self, q_idx, x0c, y0c, x1c, y1c):
        self._leer_punto(x0c, y0c, q_idx)
        self._set(x1c, x0c)
        self._set(y1c, y0c)
        for k in range(1, 4):
            self._set(self.A19, q_idx)
            self.b.add(self.A19, k)
            self._leer_punto(self.K4, self.K5, self.A19)
            self._lt(self.K4, x0c, self.T3)
            self._si(self.T3, lambda: self._set(x0c, self.K4))
            self._lt(x1c, self.K4, self.T3)
            self._si(self.T3, lambda: self._set(x1c, self.K4))
            self._lt(self.K5, y0c, self.T3)
            self._si(self.T3, lambda: self._set(y0c, self.K5))
            self._lt(y1c, self.K5, self.T3)
            self._si(self.T3, lambda: self._set(y1c, self.K5))

    def _caso_highlight(self):
        self._color_anot_c(self.CIDX, (255, 255, 0))
        def cada(q):
            self._cuad_bbox(q, self.K19, self.K20, self.K21, self.K22)
            self._prep_relleno(self.K19, self.K20, self.K21, self.K22,
                               self.CIDX)
            self._emitir_relleno()
        self._quads_iter(cada)

    def _caso_underline(self):
        self._calcular_borde(1, False, (0, 0, 0))
        def cada(q):
            self._cuad_bbox(q, self.K19, self.K20, self.K21, self.K22)
            self._pinta_segmento(self.K19, self.K22, self.K21, self.K22,
                                 self.BW, self.BIDX)
        self._quads_iter(cada)

    def _caso_strikeout(self):
        self._calcular_borde(1, False, (0, 0, 0))
        def cada(q):
            self._cuad_bbox(q, self.K19, self.K20, self.K21, self.K22)
            self._set(self.K23, self.K20)
            self._add(self.K23, self.K22)
            self._div_c(self.K23, self.K23, 2)
            self._pinta_segmento(self.K19, self.K23, self.K21, self.K23,
                                 self.BW, self.BIDX)
        self._quads_iter(cada)

    def _caso_squiggly(self):
        self._calcular_borde(1, False, (0, 0, 0))
        def cada(q):
            self._cuad_bbox(q, self.K19, self.K20, self.K21, self.K22)
            self._set(self.K23, self.K19)
            self._set_const_cell(self.K7, 0)
            self.b.set(self.LP2, 1)
            def paso():
                self._set(self.K8, self.K23)
                self.b.add(self.K8, 2)
                self._min_into(self.K8, self.K21)
                self._set(self.K9, self.K22)
                self._eqv(self.K7, self.Z, self.T3)
                def baja():
                    self._sub(self.K9, 2)
                self._si(self.T3, baja)
                self._pinta_segmento(self.K23, self.K9, self.K8, self.K9,
                                     self.BW, self.BIDX)
                self._set(self.K23, self.K8)
                self._eqv(self.K7, self.Z, self.T3)
                def alt():
                    self._set_const_cell(self.K7, 1)
                self._si(self.T3, alt)
                self._not(self.T3, self.T4)
                def alt0():
                    self._set_const_cell(self.K7, 0)
                self._si(self.T4, alt0)
                self._lt(self.K23, self.K21, self.T2)
                self._not(self.T2, self.T5)
                self._si(self.T5, lambda: self.b.clear(self.LP2))
            self.b.while_(self.LP2, paso)
        self._quads_iter(cada)

    def _linea_bresenham(self):
        b = self.b
        b.clear(self.LN_SX)
        b.clear(self.LN_SY)
        self._lt(self.LN_X, self.LN_X1, self.T2)
        self._si(self.T2, lambda: (self._set(self.T0, self.LN_X1),
                                   self._sub(self.T0, self.LN_X),
                                   self._set(self.LN_DX, self.T0)))

        def x_neg():
            self._set(self.T0, self.LN_X)
            self._sub(self.T0, self.LN_X1)
            self._set(self.LN_DX, self.T0)
            b.set(self.LN_SX, 1)

        self._si_z(self.T2, x_neg)
        self._lt(self.LN_Y, self.LN_Y1, self.T2)
        self._si(self.T2, lambda: (self._set(self.T0, self.LN_Y1),
                                   self._sub(self.T0, self.LN_Y),
                                   self._set(self.LN_DY, self.T0)))

        def y_neg():
            self._set(self.T0, self.LN_Y)
            self._sub(self.T0, self.LN_Y1)
            self._set(self.LN_DY, self.T0)
            b.set(self.LN_SY, 1)

        self._si_z(self.T2, y_neg)
        self._set(self.LN_MAJ, self.LN_DX)
        self._max_into(self.LN_MAJ, self.LN_DY)
        self._set(self.LN_MIN, self.LN_DX)
        self._min_into(self.LN_MIN, self.LN_DY)
        b.clear(self.LN_ERR)
        b.clear(self.LN_I)
        b.set(self.LP3, 1)
        b.while_(self.LP3, self._linea_paso)

    def _avanza_x(self):
        self._si_nz(self.LN_SX, lambda: self.b.sub(self.LN_X, 1))
        self._si_z(self.LN_SX, lambda: self.b.add(self.LN_X, 1))

    def _avanza_y(self):
        self._si_nz(self.LN_SY, lambda: self.b.sub(self.LN_Y, 1))
        self._si_z(self.LN_SY, lambda: self.b.add(self.LN_Y, 1))

    def _linea_paso(self):
        b = self.b
        self._set(self.T0, self.LN_W)
        self._div_c(self.T0, self.T0, 2)
        self._set(self.B0, self.LN_X)
        self._sub(self.B0, self.T0)
        self._set(self.B1, self.LN_Y)
        self._sub(self.B1, self.T0)
        self._set(self.B2, self.B0)
        self._add(self.B2, self.LN_W)
        self._set(self.B3, self.B1)
        self._add(self.B3, self.LN_W)
        self._prep_relleno(self.B0, self.B1, self.B2, self.B3, self.LN_COL)
        self._emitir_relleno()
        self._lt(self.LN_DY, self.LN_DX, self.A14)   # dx > dy
        self._lt(self.LN_DX, self.LN_DY, self.A15)   # dy > dx
        self._not(self.A15, self.A16)                # dx >= dy
        self._add(self.LN_ERR, self.LN_MIN)
        self._lt(self.LN_ERR, self.LN_MAJ, self.T2)

        def toca():
            self._sub(self.LN_ERR, self.LN_MAJ)

            def menor_y():
                self._avanza_y()

            def menor_x():
                self._avanza_x()

            self._si(self.A16, menor_y)
            self._not(self.A16, self.T7)
            self._si(self.T7, menor_x)

        self._not(self.T2, self.T7)
        self._si(self.T7, toca)
        self._si(self.A16, self._avanza_x)
        self._not(self.A16, self.T7)
        self._si(self.T7, self._avanza_y)
        b.add(self.LN_I, 1)
        self._lt(self.LN_MAJ, self.LN_I, self.T2)
        self._si(self.T2, lambda: b.clear(self.LP3))

    def _caso_stamp(self):
        self._caja_y_borde(1, True, (0, 0, 0), (220, 220, 220))
        self._color_da(self.CIDX)
        self._ancho_borde_para_texto()
        self._caja_interior(self.A0)
        self._set(self.K0, self.A3)
        self._set(self.K1, self.A4)
        self._set(self.K2, self.A5)
        self._set(self.K3, self.A6)
        self._rd(self.H0, AW_LEN_CA)

        def con_ca():
            self._texto_reg(AW_BUF_CA, AW_LEN_CA, self.K0, self.K1,
                            self.K2, self.K3)

        self._si_nz(self.H0, con_ca)

        def sin_ca():
            self._rd(self.H0, AW_LEN_CONTENTS)

            def con_cont():
                self._texto_reg(AW_BUF_CONTENTS, AW_LEN_CONTENTS, self.K0,
                                self.K1, self.K2, self.K3)

            self._si_nz(self.H0, con_cont)

            def sin_nada():
                self._set(self.T0, self.K3)
                self._sub(self.T0, self.K1)
                self._fs_desde_da(self.T0, self.TX_FS)
                self._literal_centrado(b'Sello', self.K0, self.K1, self.K2,
                                       self.K3, self.TX_FS, self.CIDX)

            self._si_z(self.H0, sin_nada)

        self._si_z(self.H0, sin_ca)

    def _caso_otra(self):
        self._calcular_borde(1, False, (0, 0, 0))
        self._pintar_borde_caja(self.CX0, self.CY0, self.CX1, self.CY1)

    # -- emision completa ---------------------------------------------------
    def emitir(self, modo_impresion=None):
        b = self.b
        lay = self.lay
        for i in range(N_WORK):
            b.clear(lay.work + i)
        if lay.esc_pt100 is None:
            if lay.media_w is not None:
                b.clear(self.T0)
                self._set(self.LP1, lay.wpx)

                def acum():
                    b.add(self.T0, 100)
                    b.sub(self.LP1, 1)

                b.while_(self.LP1, acum)
                self._div_c(self.T1, lay.media_w, 2)
                self._add(self.T0, self.T1)
                self._div_var(self.ESC, self.T0, lay.media_w)
            else:
                b.set(self.ESC, 100)
        if lay.n_anots is not None:
            self._set(self.NANOT, lay.n_anots)
            b.set(self.T7, lay.max_anots)
            self._lt(self.T7, self.NANOT, self.T2)
            self._si(self.T2, lambda: self._set(self.NANOT, self.T7))
        else:
            b.set(self.NANOT, lay.max_anots)
        b.clear(self.IANOT)
        b.clear(self.REG)
        b.set(self.CTRL, 1)
        modo = bool(lay.modo_impresion if modo_impresion is None
                    else modo_impresion)

        def vuelta():
            self._lt(self.IANOT, self.NANOT, self.FLAG)

            def paso():
                self._anotacion(modo)
                b.add(self.IANOT, 1)
                b.add(self.REG, lay.stride)

            self._si(self.FLAG, paso)
            self._not(self.FLAG, self.T7)
            self._si(self.T7, lambda: b.clear(self.CTRL))

        b.while_(self.CTRL, vuelta)

    # -- utilidades de prueba: volcar framebuffer y paleta -----------------
    def emitir_volcar_fb(self, total=None):
        """Emite BF que vuelca a stdout una celda por pixel del framebuffer
        (0 = sin pintar; v = indice de paleta v-1)."""
        b = self.b
        lay = self.lay
        if total is None:
            total = 1000 * 1000
        b.clear(self.B0)
        b.set(self.B1, total)
        b.set(self.LP1, 1)

        def pixel():
            b.clear(lay.a_idx)
            b.copy(self.B0, lay.a_idx, self.TP)
            texto.leer_celda(b, lay.fb_log, lay.a_idx, lay.a_val,
                             lay.a_tmp)
            b.out_cell(lay.a_val)
            b.add(self.B0, 1)
            self._lt(self.B0, self.B1, self.T2)
            self._si_z(self.T2, lambda: b.clear(self.LP1))

        b.while_(self.LP1, pixel)

    def emitir_volcar_paleta(self, n_slots):
        """Emite BF que vuelca a stdout n_slots * 3 bytes RGB de la paleta."""
        b = self.b
        lay = self.lay
        b.clear(self.B0)
        b.set(self.B1, n_slots)
        b.set(self.LP1, 1)

        def slot():
            for base in (lay.pal_r, lay.pal_g, lay.pal_b):
                b.clear(lay.a_idx)
                b.copy(self.B0, lay.a_idx, self.TP)
                texto.leer_celda(b, base, lay.a_idx, lay.a_out,
                                 lay.a_tmp)
                b.out_cell(lay.a_out)
            b.add(self.B0, 1)
            self._lt(self.B0, self.B1, self.T2)
            self._si_z(self.T2, lambda: b.clear(self.LP1))

        b.while_(self.LP1, slot)

    # -- utilidad de pruebas: volcar el framebuffer como RGB -----------------
    def emitir_volcar_rgb(self, ancho, alto):
        b = self.b
        lay = self.lay
        total = int(ancho) * int(alto)
        b.clear(self.B0)
        b.set(self.B1, total)
        b.set(self.LP1, 1)

        def pixel():
            b.clear(lay.a_idx)
            b.copy(self.B0, lay.a_idx, self.TP)
            texto.leer_celda(b, lay.fb_log, lay.a_idx, lay.a_val,
                             lay.a_tmp)
            self._set(self.T2, lay.a_val)

            def vacio():
                b.set(self.T0, 255)
                b.out_cell(self.T0)
                b.out_cell(self.T0)
                b.out_cell(self.T0)

            def tinta():
                b.clear(self.B2)
                b.copy(lay.a_val, self.B2, self.TP)
                b.sub(self.B2, 1)
                for base in (lay.pal_r, lay.pal_g, lay.pal_b):
                    b.clear(lay.a_idx)
                    b.copy(self.B2, lay.a_idx, self.TP)
                    texto.leer_celda(b, base, lay.a_idx, lay.a_out,
                                     lay.a_tmp)
                    b.out_cell(lay.a_out)

            self._si_z(self.T2, vacio)
            self._not(self.T2, self.T7)
            self._si(self.T7, tinta)
            b.add(self.B0, 1)
            self._lt(self.B0, self.B1, self.T2)
            self._si_z(self.T2, lambda: b.clear(self.LP1))

        b.while_(self.LP1, pixel)


def emitir_widgets_bf(b, lay, modo_impresion=None, casos=None):
    """Emite en `b` la rutina BF que pinta las apariencias de widgets y
    anotaciones sin /AP a partir de los registros de `lay`.  Devuelve el
    emisor (util para encadenar emitir_volcar_rgb o emitir_volcar_rgb_bf).

    `casos`: None (todo) o una coleccion de etiquetas para recortar el BF
    emitido en pruebas: 'widget_btn', 'widget_tx', 'widget_ch', 'widget_sig',
    'widget_otro', 'freetext', 'text', 'link', 'square', 'circle', 'line',
    'stamp', 'otra'.
    """
    em = EmisorWidgets(b, lay, casos=casos)
    em.emitir(modo_impresion=modo_impresion)
    return em


def emitir_volcar_rgb_bf(b, lay, ancho, alto):
    """Utilidad de prueba: emite BF que vuelca ancho*alto*3 bytes RGB del
    framebuffer de texto (fondo blanco en huecos) a stdout."""
    em = EmisorWidgets(b, lay)
    em.emitir_volcar_rgb(ancho, alto)
    return em
