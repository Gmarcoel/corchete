"""Parser runtime de anotaciones PDF y AcroForm en Brainfuck puro.

Todo el analisis se hace en tiempo de ejecucion sobre los bytes del PDF que ya
estan en la cinta (`PDF_BASE`, byte + 1) usando la xref/objetos del parser de
`pdfparse.Parser` (xref clasica, xref streams y ObjStm, via `buscar_off`).
No se resuelve `/Annots`, `/AcroForm` ni ningun diccionario en Python.

Disposicion de celdas (fisica == logica en la region lineal del lector;
reubicada en la consolidacion total a 78 003..80 827, entre la cadena de
filtros 20 000..69 792 y la cache de paginas 92 000..92 096):

  REF  corredor 79 400, 64 refs x 8 campos (objnum, offset, valida, directo),
       elementos 79 416..79 927; marcas 78 487..79 002.
  TXT  corredor 80 330, 320 bytes de texto de la anotacion actual
       (T 0, TU 32, Contents 64, V 112, DA 160, AS 200, DV 224, Opt 248,
        Name 264, MK/CA 272, DA global de AcroForm 280), elementos
       80 346..80 665; marcas 80 007..80 330.
  ACT  corredor 78 600, 256 campos de la anotacion actual (stride 1),
       elementos 78 616..78 871; marcas 78 343..78 602.
  AF   corredor 80 780, 32 celdas: cola /Fields-/Kids y pila de /Parent,
       elementos 80 796..80 827; marcas 80 667..80 702.

Celdas escalares: el modulo registra celdas con nombre `AN_*` en
`pars.c` apuntando a la region lineal AN_BASE..AN_FIN (paso 2); no consume
celdas de estado del parser.  El puente `ANOT_BR_*` vive en 82 000..82 048.

API publica (sobre una instancia `AnotRuntime`):
  - `emitir_anotaciones()`: emite BF que inicializa, lee `/AcroForm` del
    catalogo (`/NeedAppearances`, `/DA`, `/DR`, `/Q`, `/FT`, `/Ff`) y recorre
    `/Fields`/`/Kids` con presupuesto, localiza `/Annots` de la pagina
    (`PAGEOFF`, directo o indirecto, refs o dict directo) y llena la tabla de
    refs (tope 64; `TRUNC` marca exceso).
  - `emitir_siguiente(out_hay)`: emite BF que avanza el iterador sobre la
    tabla de refs y, si queda una, parsea su diccionario a las celdas ACT y
    al buffer TXT (resolviendo herencia /Parent y valores de AcroForm).  Deja
    `out_hay` (celda del parser o `AN_*`) a 0/1 y `ACTIVA` a 1 si la anotacion
    es valida.  Se puede llamar en bucle desde el pintor:
        while (hay) { pintar_actual(); siguiente(hay); }
  - `emitir_reiniciar()`: vuelve a IDX=0/FIN.
  - `emitir_es_visible(modo_impresion_cell, out)`: 1 si no es Hidden,
    Invisible ni (NoView en pantalla / falta Print en impresion).
  - `emitir_es_visible_oc(out)`: 1 si la anotacion no tiene /OC o su
    OCG/OCMD esta visible (evaluado en runtime).
  - `leer_campo(campo_const, out_cell)`: emite acceso O(1) (indice.py) al
    campo ACT actual.
  - `leer_texto_byte(offset_const, pos_cell, out_cell)`: lee un byte del
    buffer TXT actual.
  - `emitir_depurar(campos)`: utilidad de pruebas: imprime con `.` el byte
    bajo de cada campo ACT indicado (usa la celda AN_SCRATCH_OUT).

Campos de ACT (constantes A_*), textos (T_*) y limites: ver abajo.
"""

import indice
import inflate

PDF_BASE = 20_500_000  # = pdfparse.PDF_BASE (evita import circular)

# ---------------------------------------------------------------------------
# Disposicion lineal (reubicada a 78 000..80 827 al fusionar: la cadena de
# filtros de pdfparse ocupa 20 000..69 792 y la cache persistente de paginas
# 92 000..92 096; queda libre 72 000..92 000 y 96 200..141 900).
# ---------------------------------------------------------------------------
MAX_ANOT = 64
# Celdas escalares AN_* en la region lineal, con paso 2 (huecos impares libres
# para el corredor dinamico de inflate en el interprete generico).
AN_CELDAS = 170
AN_BASE = 78_003
AN_FIN = AN_BASE + 2 * (AN_CELDAS - 1)

ACT_STRIDE = 1
ACT_MAX_IDX = 255
ACT_CORR = 78_600
ACT_BASE = ACT_CORR + ACT_MAX_IDX + 16
ACT_TMP = ACT_CORR + 1
assert ACT_CORR - ACT_MAX_IDX - 2 > AN_FIN

REF_STRIDE = 8
REF_MAX_IDX = MAX_ANOT * REF_STRIDE - 1
REF_CORR = 79_400
REF_BASE = REF_CORR + REF_MAX_IDX + 16
REF_TMP = REF_CORR + 1
assert REF_CORR - REF_MAX_IDX - 2 > ACT_BASE

TXT_MAX_IDX = 383
TXT_CORR = 80_330
TXT_BASE = TXT_CORR + TXT_MAX_IDX + 16
TXT_TMP = TXT_CORR + 1
assert TXT_CORR - TXT_MAX_IDX - 2 > REF_BASE

AF_MAX_IDX = 31
AF_CORR = 80_780
AF_BASE = AF_CORR + AF_MAX_IDX + 16
AF_TMP = AF_CORR + 1
assert AF_CORR - AF_MAX_IDX - 2 > TXT_BASE
assert AF_BASE - AF_MAX_IDX > AF_CORR + 2
assert AF_BASE < 159_596
# No solapa la cadena de filtros (20 000..69 792) ni la cache de paginas
# (92 000..92 096) de pdfparse.
assert AN_BASE > 69_792 and AF_BASE < 92_000

# Campos de la tabla ACT (0..255)
A_VALIDA = 0
A_SUBTIPO = 1
A_OBJNUM = 2
A_OFFSET = 3
A_F = 4
A_HIDDEN = 5
A_INVISIBLE = 6
A_PRINT = 7
A_NOVIEW = 8
A_NOZOOM = 9
A_NOROTATE = 10
A_READONLY = 11
A_LOCKED = 12
A_FF = 13
A_FT = 14
A_Q = 15
A_MAXLEN = 16
A_AS_HASH = 17
A_AS_LEN = 18
A_AS_IS_OFF = 19
A_V_TIPO = 20
A_V_HASH = 21
A_V_LEN = 22
A_V_IS_OFF = 23
A_DV_LEN = 24
A_DV_HASH = 25
A_DA_LEN = 26
A_DA_HASH = 27
A_DA_FUENTE = 28
A_OPT_COUNT = 29
A_OPT_HASH = 30
A_OPT_LEN = 31
A_T_LEN = 32
A_T_HASH = 33
A_TU_LEN = 34
A_TU_HASH = 35
A_CONTENTS_LEN = 36
A_CONTENTS_HASH = 37
A_NAME_LEN = 38
A_NAME_HASH = 39
A_ROTATE = 40
A_C_N = 41
A_C0 = 42
A_C1 = 43
A_C2 = 44
A_C3 = 45
A_IC_N = 46
A_IC0 = 47
A_IC1 = 48
A_IC2 = 49
A_IC3 = 50
A_CA = 51
A_BS_W = 52
A_BS_S = 53
A_BS_D0 = 54
A_BS_DN = 55
A_BORDER_W = 56
A_BORDER_D0 = 57
A_BORDER_DN = 58
A_MK_R = 59
A_MK_CA_LEN = 60
A_MK_BG_N = 61
A_MK_BG0 = 62
A_MK_BG1 = 63
A_MK_BG2 = 64
A_MK_BG3 = 65
A_MK_BC_N = 66
A_MK_BC0 = 67
A_MK_BC1 = 68
A_MK_BC2 = 69
A_MK_BC3 = 70
A_AP_N_OBJ = 71
A_AP_N_OFF = 72
A_AP_N_STATE = 73
A_AP_N_ES_DICT = 74
A_AP_N_CHOSEN = 75
A_AP_R_OBJ = 76
A_AP_R_OFF = 77
A_AP_D_OBJ = 78
A_AP_D_OFF = 79
A_AP_N_HAS = 80
A_AP_R_HAS = 81
A_AP_D_HAS = 82
A_AP_N_RAW_OFF = 83
A_AP_N_STATE_LEN = 84
A_PARENT_OBJ = 85
A_PARENT_OFF = 86
A_FT_HERED = 87
A_FF_HERED = 88
A_X0_M = 89
A_X0_N = 90
A_Y0_M = 91
A_Y0_N = 92
A_X1_M = 93
A_X1_N = 94
A_Y1_M = 95
A_Y1_N = 96
A_HAS_RECT = 97
A_ESTADO_HASH = 98
A_ESTADO_LEN = 99
A_ESTADO_IS_OFF = 100
A_ESTADO_FUENTE = 101
A_MK_R_NEG = 102
A_AS_HAS = 103
A_MK_CA_HAS = 104
A_DIRECTO = 105
A_BS_HAS = 106
A_BORDER_HAS = 107
A_L_BASE = 108          # /L: 4 coords x (mag, sign) = 108..115
A_PTS_N = 116           # numero de coordenadas guardadas en A_PT_BASE
A_PT_BASE = 117         # 16 puntos x 2 coords x (mag, sign) = 117..180
A_BM = 181              # /BM normalizado a id de color_pdf.BLEND_ID (0..15)
A_OC_VIS = 182          # visibilidad /OC (1 visible, 0 oculta)
A_L_N = 183             # coords validas en /L (0 o 4)
A_OC_TMP0 = 184
A_OC_TMP1 = 185
A_OC_TMP2 = 186
A_OC_TMP3 = 187

# Offsets del buffer TXT (320 bytes; los 280..319 son /DA global de AcroForm)
T_T = 0
T_TU = 32
T_CONTENTS = 64
T_V = 112
T_DA = 160
T_AS = 200
T_DV = 224
T_OPT = 248
T_NAME = 264
T_MKCA = 272
T_AF_DA = 280
T_SCRATCH = 320

CAP_T = 32
CAP_TU = 32
CAP_CONTENTS = 48
CAP_V = 48
CAP_DA = 40
CAP_AS = 24
CAP_DV = 24
CAP_OPT = 16
CAP_NAME = 8
CAP_MKCA = 2
CAP_AF_DA = 40
CAP_SCRATCH = 32

# Codigos de subtipo (A_SUBTIPO)
SUB_DESCONOCIDO = 0
SUB_WIDGET = 1
SUB_FREETEXT = 2
SUB_TEXT = 3
SUB_LINK = 4
SUB_LINE = 5
SUB_SQUARE = 6
SUB_CIRCLE = 7
SUB_STAMP = 8
SUB_POPUP = 9
SUB_HIGHLIGHT = 10
SUB_UNDERLINE = 11
SUB_SQUIGGLY = 12
SUB_STRIKEOUT = 13
SUB_INK = 14
SUB_POLYGON = 15
SUB_POLYLINE = 16
SUB_CARET = 17
SUB_FILEATTACHMENT = 18
SUB_REDACT = 19
SUB_OTRO = 255

# Codigos de /FT (A_FT)
FT_NINGUNO = 0
FT_TX = 1
FT_BTN = 2
FT_CH = 3
FT_SIG = 4

# Codigos de /BS /S (A_BS_S)
BS_S = 1
BS_D = 2
BS_B = 3
BS_I = 4
BS_U = 5

# Escalas
ESC_RECT = 100       # coords /Rect en 1/100 pt
ESC_COLOR = 1000     # colores /C /IC /MK /BG /BC y /CA en 1/1000
ESC_LINEA = 100      # /BS /W, /Border en 1/100 pt

# Flags /F
FLAG_INVISIBLE = 1
FLAG_HIDDEN = 2
FLAG_PRINT = 4
FLAG_NOZOOM = 8
FLAG_NOROTATE = 16
FLAG_NOVIEW = 32
FLAG_READONLY = 64
FLAG_LOCKED = 128


def _h8(texto):
    """Hash de 8 bits que replica el BF: h = (h*33 + minuscula(c)) mod 256."""
    if isinstance(texto, str):
        texto = texto.encode('latin-1')
    h = 0
    for ch in texto:
        if 65 <= ch <= 90:
            ch += 32
        h = (h * 33 + ch) & 0xFF
    return h


SUBTIPOS = {
    'Widget': SUB_WIDGET, 'FreeText': SUB_FREETEXT, 'Text': SUB_TEXT,
    'Link': SUB_LINK, 'Line': SUB_LINE, 'Square': SUB_SQUARE,
    'Circle': SUB_CIRCLE, 'Stamp': SUB_STAMP, 'Popup': SUB_POPUP,
    'Highlight': SUB_HIGHLIGHT, 'Underline': SUB_UNDERLINE,
    'Squiggly': SUB_SQUIGGLY, 'StrikeOut': SUB_STRIKEOUT, 'Ink': SUB_INK,
    'Polygon': SUB_POLYGON, 'PolyLine': SUB_POLYLINE, 'Caret': SUB_CARET,
    'FileAttachment': SUB_FILEATTACHMENT, 'Redact': SUB_REDACT,
}
SUBTIPO_TABLA = [(_h8(k), len(k), v) for k, v in SUBTIPOS.items()]

FT_TABLA = [(_h8('Tx'), 2, FT_TX), (_h8('Btn'), 3, FT_BTN),
            (_h8('Ch'), 2, FT_CH), (_h8('Sig'), 3, FT_SIG)]

BS_TABLA = [(_h8('S'), 1, BS_S), (_h8('D'), 1, BS_D),
            (_h8('B'), 1, BS_B), (_h8('I'), 1, BS_I),
            (_h8('U'), 1, BS_U)]

BM_TABLA = [(_h8(n), len(n), i) for i, n in enumerate((
    'Normal', 'Multiply', 'Screen', 'Overlay', 'Darken', 'Lighten',
    'ColorDodge', 'ColorBurn', 'HardLight', 'SoftLight', 'Difference',
    'Exclusion', 'Hue', 'Saturation', 'Color', 'Luminosity'))]

H_OFF = _h8('Off')
LEN_OFF = 3

# Lista de celdas escalares reservadas en el estado de pdfparse.Parser.
NOMBRES_CELDAS = [
    # control e iterador
    'INIT', 'NUM', 'IDX', 'FIN', 'CUR', 'ACTIVA', 'TRUNC',
    # AcroForm global
    'HAS_ACRO', 'AF_OFF', 'AF_OBJ', 'NEEDAPP', 'AF_Q', 'AF_DA_HASH',
    'AF_DA_LEN', 'AF_DR_OFF', 'AF_DR_HAS', 'AF_FT', 'AF_FF', 'AF_FIELDS',
    'AF_QH', 'AF_QT', 'AF_PROC',
    # contexto y trabajo general
    'POS', 'OFF', 'OBJ', 'DIRECTO', 'FOUND', 'KIND', 'VALPOS', 'FLAG',
    'FLAG2', 'LOOP', 'CNT', 'LIMIT', 'DSTART', 'DEND',
    'NUMV', 'NEG', 'OK1', 'OK2', 'SAVE0', 'SAVE1', 'SAVE2',
    'TMP0', 'TMP1', 'TMP2', 'TMP3', 'TMP4', 'TMP5', 'TMP6', 'TMP7',
    'TMP8', 'TMP9', 'T0', 'T1', 'T2', 'T3', 'T4', 'T5',
    'IDX0', 'IDX1', 'BIDX', 'BVAL', 'BCNT',
    # escaner de claves / cierre de diccionario
    'SC_POS', 'SC_REM', 'SC_DEPTH', 'SC_ARR', 'SC_C', 'SC_C2', 'SC_T1',
    'SC_T2', 'SC_T3', 'SC_F',
    # cadenas
    'STR_CNT', 'STR_BYTE', 'STR_DEPTH', 'STR_ESC', 'STR_OK',
    # numeros
    'NU_MAG', 'NU_NEG', 'NU_OK', 'NU_C', 'NU_D', 'NU_FRAC',
    # arrays / colores / border
    'AR_N', 'AR_C', 'AR_MAG', 'AR_NEG', 'AR_OK', 'AR_IDX', 'AR_DEPTH',
    # herencia /parent
    'PAR_COUNT', 'PAR_CUR', 'PAR_OBJ', 'PAR_OFF', 'PAR_TMP',
    # ap / estados
    'AP_DES_H', 'AP_DES_L', 'AP_FIRST_OBJ', 'AP_FIRST_OFF', 'AP_FIRST_H',
    'AP_FIRST_L', 'AP_FOUND', 'AP_TMP', 'AP_START', 'AP_END',
    'AP_OFF_OBJ', 'AP_OFF_OFF', 'AP_OFF_HAS',
    # constantes propias
    'C65', 'C91', 'C56', 'C97', 'C103',
    'K48', 'K58', 'K33', 'K4', 'K256', 'Z0', 'Z1', 'Z2', 'Z3', 'Z4', 'Z5',
    'PDFTMP', 'NU_T', 'NU_CNT', 'K10', 'CNT_SEC',
    'SEC_S0', 'SEC_S1', 'SEC_S2', 'SEC_S3', 'SEC_S4', 'SEC_S5', 'SEC_S6', 'SEC_S7',
    'SEC_C0', 'SEC_C1', 'SEC_C2', 'SEC_C3', 'SEC_C4', 'SEC_C5', 'SEC_C6', 'SEC_C7',
    'SEC_E0', 'SEC_E1', 'SEC_E2', 'SEC_E3', 'SEC_E4', 'SEC_E5', 'SEC_E6', 'SEC_E7',
    'HAY', 'R_POS', 'OUTER_S', 'OUTER_E',
]


class AnotRuntime:
    """Emisor BF del parser runtime de anotaciones sobre pdfparse.Parser."""

    def __init__(self, pars):
        self.p = pars
        self.b = pars.b
        self.c = {}
        assert len(NOMBRES_CELDAS) <= AN_CELDAS, len(NOMBRES_CELDAS)
        for i, nombre in enumerate(NOMBRES_CELDAS):
            addr = AN_BASE + 2 * i
            self.c[nombre] = addr
            # registrar tambien en el parser para emitir_inicio y el pintor
            pars.c['AN_' + nombre] = addr
        # constantes
        self.b.set(self.c['C65'], 65)
        self.b.set(self.c['C91'], 91)
        self.b.set(self.c['C56'], 56)
        self.b.set(self.c['C97'], 97)
        self.b.set(self.c['C103'], 103)
        self.b.set(self.c['K48'], 48)
        self.b.set(self.c['K58'], 58)
        self.b.set(self.c['K33'], 33)
        self.b.set(self.c['K4'], 4)
        self.b.set(self.c['K256'], 256)
        self.b.set(self.c['K10'], 10)
        self.permitir_fallback = True

    # ------------------------------------------------------------------
    # Azucar sobre pdfparse.Parser / bfasm.BF (celdas AN_*)
    # ------------------------------------------------------------------
    def _n(self, nombre):
        return 'AN_' + nombre

    def _a(self, nombre):
        return self.c[nombre]

    def _cs(self, nombre):
        return self.c[nombre]

    def _put(self, nombre, valor):
        b = self.b
        a = self.c[nombre]
        b.clear(a)
        if valor:
            if valor <= 2000:
                b.add(a, valor)
            else:
                b.set(a, valor)

    def _clear(self, nombre):
        self.b.clear(self.c[nombre])

    def _copy(self, src, dst):
        b = self.b
        c = self.c
        b.clear(c[dst])
        b.copy(c[src], c[dst], c['Z0'])

    def _sum(self, src, dst):
        self.b.copy(self.c[src], self.c[dst], self.c['Z0'])

    def _eq_val(self, nombre, valor, out):
        b = self.b
        c = self.c
        b.clear(c['Z1'])
        b.copy(c[nombre], c['Z1'], c['Z0'])
        b.sub(c['Z1'], valor)
        b.set(c[out], 1)
        b.if_(c['Z1'], lambda: b.clear(c[out]))

    def _eq(self, a, bnombre, out):
        b = self.b
        c = self.c
        b.clear(c['Z1'])
        b.clear(c['Z2'])
        b.copy(c[a], c['Z1'], c['Z0'])
        b.copy(c[bnombre], c['Z2'], c['Z0'])
        def paso():
            b.sub(c['Z1'], 1)
            b.sub(c['Z2'], 1)
        b.while_(c['Z2'], paso)
        b.clear(c['Z1'])
        b.copy(c[a], c['Z1'], c['Z0'])
        b.clear(c['Z2'])
        b.copy(c[bnombre], c['Z2'], c['Z0'])
        def paso2():
            b.sub(c['Z1'], 1)
            b.sub(c['Z2'], 1)
        b.while_(c['Z2'], paso2)
        b.set(c[out], 1)
        b.if_(c['Z1'], lambda: b.clear(c[out]))

    def _zero(self, nombre, out):
        self._eq_val(nombre, 0, out)

    def _not(self, a, out):
        self._zero(a, out)

    def _lt(self, a, b, out):
        cc = self.c
        self.b.lt(cc[a], cc[b], cc[out], cc['Z1'], cc['Z2'], cc['Z3'],
                  scratch=cc['Z4'])

    def _lt_p(self, a, pname, out):
        cc = self.c
        self.b.lt(cc[a], self.p.c[pname], cc[out], cc['Z1'], cc['Z2'],
                  cc['Z3'], scratch=cc['Z4'])

    def _and(self, a, b, out):
        bb = self.b
        cc = self.c
        bb.clear(cc['Z1'])
        bb.copy(cc[a], cc['Z1'], cc['Z0'])
        bb.clear(cc['Z2'])
        bb.copy(cc[b], cc['Z2'], cc['Z0'])
        bb.clear(cc[out])
        def si_a():
            def si_b():
                bb.set(cc[out], 1)
            bb.if_(cc['Z2'], si_b)
        bb.if_(cc['Z1'], si_a)

    def _or(self, a, b, out):
        bb = self.b
        cc = self.c
        bb.clear(cc['Z1'])
        bb.copy(cc[a], cc['Z1'], cc['Z0'])
        bb.clear(cc['Z2'])
        bb.copy(cc[b], cc['Z2'], cc['Z0'])
        bb.clear(cc[out])
        def pone():
            bb.set(cc[out], 1)
        bb.if_(cc['Z1'], pone)
        bb.if_(cc['Z2'], pone)

    def _if(self, cond, cuerpo):
        b = self.b
        c = self.c
        b.clear(c['Z5'])
        b.copy(c[cond], c['Z5'], c['Z0'])
        b.if_(c['Z5'], cuerpo)

    def _if_zero(self, cond, cuerpo):
        b = self.b
        c = self.c
        b.clear(c['Z1'])
        b.copy(c[cond], c['Z1'], c['Z0'])
        b.clear(c['Z5'])
        b.set(c['Z5'], 1)
        b.if_(c['Z1'], lambda: b.clear(c['Z5']))
        b.if_(c['Z5'], cuerpo)

    def _while(self, cond, cuerpo):
        self.b.while_(self.c[cond], cuerpo)

    def _inc(self, nombre, k=1):
        self.b.add(self.c[nombre], k)

    def _dec(self, nombre, k=1):
        self.b.sub(self.c[nombre], k)

    def _leer(self, pos, out):
        b = self.b
        inflate.leer_dinamico(b, PDF_BASE, self.c[pos], self.c[out],
                              self.c['PDFTMP'])
        b.sub(self.c[out], 1)

    def _ws(self, pos):
        b = self.b
        c = self.c
        b.set(c['FLAG'], 1)
        def paso():
            b.clear(c['FLAG'])
            self._leer(pos, 'SC_T1')
            for ch in (32, 10, 13, 9, 12):
                self._eq_val('SC_T1', ch, 'SC_T2')
                def av():
                    self._inc(pos, 1)
                    b.set(c['FLAG'], 1)
                self._if('SC_T2', av)
            self._eq_val('SC_T1', 37, 'SC_T2')
            def comentario():
                self._inc(pos, 1)
                b.set(c['SC_T3'], 1)
                def dentro():
                    b.clear(c['SC_T3'])
                    self._leer(pos, 'SC_T1')
                    self._inc(pos, 1)
                    self._eq_val('SC_T1', 10, 'SC_T2')
                    self._eq_val('SC_T1', 13, 'SC_T2b') if False else None
                    self._eq_val('SC_T1', 13, 'SC_F')
                    self._or('SC_T2', 'SC_F', 'SC_T2')
                    def sigue():
                        b.set(c['SC_T3'], 1)
                    self._if_zero('SC_T2', sigue)
                b.while_(c['SC_T3'], dentro)
                b.set(c['FLAG'], 1)
            self._if('SC_T2', comentario)
        b.while_(c['FLAG'], paso)

    def _parsear_ref(self, pos, num, ok):
        self._clear(ok)
        self._clear(num)
        self._ws(pos)
        self._leer_numero(1, 0, 'TMP6', 'TMP7', 'TMP8')
        def uno():
            self._copy('TMP6', num)
            self._ws(pos)
            self._leer_numero(1, 0, 'TMP6', 'TMP7', 'TMP8')
            def dos():
                self._ws(pos)
                self._leer(pos, 'TMP0')
                self._eq_val('TMP0', 82, 'TMP1')
                def r():
                    self._inc(pos, 1)
                    self._put(ok, 1)
                self._if('TMP1', r)
            self._if('TMP8', dos)
        self._if('TMP8', uno)

    def _cargar_secciones(self):
        """Copia una vez los descriptores de xref clasica del parser a celdas AN."""
        b = self.b
        p = self.p
        c = self.c
        for i in range(8):
            for prefijo, lista in (('SEC_S', p.sec_start),
                                   ('SEC_C', p.sec_cnt),
                                   ('SEC_E', p.sec_epos)):
                dst = c['%s%d' % (prefijo, i)]
                b.clear(dst)
                b.copy(lista[i], dst, c['Z0'])

    def _resolver(self, num, off, ok):
        b = self.b
        c = self.c
        p = self.p
        self._put(off, 0)
        self._put(ok, 0)
        self._put('CNT', 0)
        b.set(c['FLAG'], 1)
        def vuelta():
            b.clear(c['FLAG'])
            self._eq_val('CNT', 8, 'TMP0')
            def cuerpo():
                # seleccionar seccion CNT en TMP1=start, TMP2=cnt, TMP4=epos
                for i in range(8):
                    def rama(i=i):
                        self._eq_val('CNT', i, 'TMP0')
                        def sel():
                            self._copy('SEC_S%d' % i, 'TMP1')
                            self._copy('SEC_C%d' % i, 'TMP2')
                            self._copy('SEC_E%d' % i, 'TMP4')
                        self._if('TMP0', sel)
                    rama()
                self._zero('TMP2', 'TMP0')
                def con_cnt():
                    self._lt(num, 'TMP1', 'TMP0')  # num < start
                    def ge_start():
                        self._copy('TMP1', 'TMP3')
                        self._sum('TMP2', 'TMP3')  # end
                        self._lt(num, 'TMP3', 'TMP5')
                        def en_rango():
                            # diff = num - start en TMP3
                            self._copy(num, 'TMP3')
                            self._copy('TMP1', 'Z1')
                            def resta():
                                self._dec('TMP3', 1)
                                self._dec('Z1', 1)
                            self._while('Z1', resta)
                            # TMP5 = 20 * diff
                            self._clear('TMP5')
                            for _k in range(20):
                                self._sum('TMP3', 'TMP5')
                            # entry = epos + 20*diff
                            self._sum('TMP5', 'TMP4')
                            # byte +17 == 'n'
                            self._copy('TMP4', 'Z2')
                            self._inc('Z2', 17)
                            self._leer('Z2', 'Z3')
                            self._eq_val('Z3', 110, 'TMP0')
                            def es_n():
                                self._copy('POS', 'R_POS')
                                self._copy('TMP4', 'POS')
                                self._leer_numero(1, 0, 'TMP6', 'TMP7', 'TMP8')
                                self._copy('R_POS', 'POS')
                                def ok_num():
                                    self._copy('TMP6', off)
                                    self._put(ok, 1)
                                self._if('TMP8', ok_num)
                            self._if('TMP0', es_n)
                        self._if('TMP5', en_rango)
                    self._if_zero('TMP0', ge_start)
                self._if_zero('TMP0', con_cnt)
                self._inc('CNT', 1)
                self._zero(ok, 'TMP0')
                self._eq_val('CNT', 8, 'TMP1')
                self._not('TMP1', 'TMP2')
                self._and('TMP0', 'TMP2', 'TMP0')
                def sigue():
                    b.set(c['FLAG'], 1)
                self._if('TMP0', sigue)
            self._if_zero('TMP0', cuerpo)
        b.while_(c['FLAG'], vuelta)
        if self.permitir_fallback:
            self._zero(ok, 'TMP0')
            def fallback():
                p.buscar_off(self._n(num), self._n(off), self._n(ok))
            self._if('TMP0', fallback)

    def _mul_const(self, src, dst, k):
        """dst = src * k (k constante pequeno)."""
        self._clear(dst)
        for _ in range(k):
            self._sum(src, dst)

    def _add_const(self, nombre, k):
        if k:
            self.b.add(self.c[nombre], k)

    def _local_set(self, nombre, valor):
        self.b.clear(self.c[nombre])
        if valor:
            self.b.add(self.c[nombre], valor)

    # ------------------------------------------------------------------
    # Acceso indexado a las tablas lineales
    # ------------------------------------------------------------------
    def _act_set(self, campo, val_name):
        self.b.clear(self.c['BIDX'])
        if campo:
            self.b.add(self.c['BIDX'], campo)
        indice.escribir_idx(self.b, corredor=ACT_CORR, base=ACT_BASE,
                            idx=self.c['BIDX'], val=self.c[val_name],
                            tmp=ACT_TMP)

    def _act_get(self, campo, out_name):
        self.b.clear(self.c['BIDX'])
        if campo:
            self.b.add(self.c['BIDX'], campo)
        indice.leer_idx(self.b, corredor=ACT_CORR, base=ACT_BASE,
                        idx=self.c['BIDX'], out=self.c[out_name], tmp=ACT_TMP)

    def _act_const(self, campo, valor):
        """ACT[campo] = valor constante."""
        self._local_set('BVAL', valor)
        self._act_set(campo, 'BVAL')

    def _act_add(self, campo, delta):
        self._act_get(campo, 'TMP9')
        self.b.add(self.c['TMP9'], delta)
        self._act_set(campo, 'TMP9')

    def _act_copy_to(self, campo, dst_name):
        self._act_get(campo, dst_name)

    def _ref_set_raw(self, entry_name, campo, val_name):
        # BIDX = entry * 8 + campo
        self._mul_const(entry_name, 'IDX0', 8)
        if campo:
            self.b.add(self.c['IDX0'], campo)
        indice.escribir_idx(self.b, corredor=REF_CORR, base=REF_BASE,
                            idx=self.c['IDX0'], val=self.c[val_name],
                            tmp=REF_TMP)

    def _ref_get_raw(self, entry_name, campo, out_name):
        self._mul_const(entry_name, 'IDX0', 8)
        if campo:
            self.b.add(self.c['IDX0'], campo)
        indice.leer_idx(self.b, corredor=REF_CORR, base=REF_BASE,
                        idx=self.c['IDX0'], out=self.c[out_name], tmp=REF_TMP)

    def _txt_put(self, offset_const, idx_name, byte_name):
        self._copy(idx_name, 'BIDX')
        if offset_const:
            self.b.add(self.c['BIDX'], offset_const)
        indice.escribir_idx(self.b, corredor=TXT_CORR, base=TXT_BASE,
                            idx=self.c['BIDX'], val=self.c[byte_name],
                            tmp=TXT_TMP)

    def _txt_set_const(self, offset_const, byte_name):
        self.b.clear(self.c['BIDX'])
        if offset_const:
            self.b.add(self.c['BIDX'], offset_const)
        indice.escribir_idx(self.b, corredor=TXT_CORR, base=TXT_BASE,
                            idx=self.c['BIDX'], val=self.c[byte_name],
                            tmp=TXT_TMP)

    def _af_set(self, slot_name, val_name):
        self.b.clear(self.c['BIDX'])
        self.b.copy(self.c[slot_name], self.c['BIDX'], self.c['Z0'])
        indice.escribir_idx(self.b, corredor=AF_CORR, base=AF_BASE,
                            idx=self.c['BIDX'], val=self.c[val_name],
                            tmp=AF_TMP)

    def _af_get(self, slot_name, out_name):
        self.b.clear(self.c['BIDX'])
        self.b.copy(self.c[slot_name], self.c['BIDX'], self.c['Z0'])
        indice.leer_idx(self.b, corredor=AF_CORR, base=AF_BASE,
                        idx=self.c['BIDX'], out=self.c[out_name], tmp=AF_TMP)

    # API publica de lectura para el pintor
    def leer_campo(self, campo, out_name):
        self._act_get(campo, out_name)

    def leer_texto_byte(self, offset_const, pos_name, out_name):
        self._copy(pos_name, 'BIDX')
        if offset_const:
            self.b.add(self.c['BIDX'], offset_const)
        indice.leer_idx(self.b, corredor=TXT_CORR, base=TXT_BASE,
                        idx=self.c['BIDX'], out=self.c[out_name], tmp=TXT_TMP)

    # ------------------------------------------------------------------
    # Utilidades de bajo nivel
    # ------------------------------------------------------------------
    def _es_digito(self, byte_name, out_name):
        # (byte - 48) < 10 con envolvimiento: si byte<48 queda enorme y falla
        self._clear('Z1')
        self.b.copy(self.c[byte_name], self.c['Z1'], self.c['Z0'])
        self.b.sub(self.c['Z1'], 48)
        cc = self.c
        self.b.lt(cc['Z1'], cc['K10'], cc[out_name], cc['Z2'], cc['Z3'],
                  cc['Z4'], scratch=cc['Z5'])

    def _es_delim_o_ws(self, byte_name, out_name):
        self._lt(byte_name, 'K33', 'TMP3')
        self._clear(out_name)
        def marca():
            self._put(out_name, 1)
        self._if('TMP3', marca)
        for d in (37, 40, 41, 47, 60, 62, 91, 93, 123, 125):
            self._eq_val(byte_name, d, 'TMP1')
            self._if('TMP1', marca)

    def _hex_val(self, byte_name, out_name, ok_name):
        self._put(out_name, 0)
        self._put(ok_name, 0)
        # '0'..'9'
        self._lt(byte_name, 'K48', 'TMP0')
        self._not('TMP0', 'TMP1')
        self._lt(byte_name, 'K58', 'TMP2')
        self._and('TMP1', 'TMP2', 'TMP3')
        def dec():
            self._copy(byte_name, out_name)
            self._dec(out_name, 48)
            self._put(ok_name, 1)
        self._if('TMP3', dec)
        # A-F
        self._lt(byte_name, 'C65', 'TMP0')
        self._not('TMP0', 'TMP1')
        self._lt(byte_name, 'C91', 'TMP2')
        self._and('TMP1', 'TMP2', 'TMP3')
        def hexa():
            self._copy(byte_name, out_name)
            self._dec(out_name, 55)
            self._put(ok_name, 1)
        self._if('TMP3', hexa)
        # a-f
        self._lt(byte_name, 'C97', 'TMP0')
        self._not('TMP0', 'TMP1')
        self._lt(byte_name, 'C103', 'TMP2')
        self._and('TMP1', 'TMP2', 'TMP3')
        def hexb():
            self._copy(byte_name, out_name)
            self._dec(out_name, 87)
            self._put(ok_name, 1)
        self._if('TMP3', hexb)

    def _hash_byte(self, hash_name, byte_name):
        self._copy(byte_name, 'TMP0')
        self._lt('TMP0', 'C65', 'TMP1')
        self._not('TMP1', 'TMP2')
        self._lt('TMP0', 'C91', 'TMP3')
        self._and('TMP2', 'TMP3', 'TMP4')
        def a_minuscula():
            self._inc('TMP0', 32)
        self._if('TMP4', a_minuscula)
        self._clear('TMP1')
        for _ in range(33):
            self._sum(hash_name, 'TMP1')
        self._sum('TMP0', 'TMP1')
        self.b.set(self.c['TMP2'], 1)
        def reduce():
            self._clear('TMP2')
            self._lt('TMP1', 'K256', 'TMP3')
            self._not('TMP3', 'TMP4')
            def resta():
                self._dec('TMP1', 256)
                self.b.set(self.c['TMP2'], 1)
            self._if('TMP4', resta)
        self.b.while_(self.c['TMP2'], reduce)
        self._copy('TMP1', hash_name)

    # ------------------------------------------------------------------
    # Escaner de claves de nivel superior de diccionario
    # ------------------------------------------------------------------
    def _saltar_cadena_sc(self):
        """POS/SC_POS tras '('; avanza hasta ')' equilibrando anidamiento."""
        self._put('SC_DEPTH', 1)
        while_flag = self.b.set
        self.b.set(self.c['SC_T1'], 1)
        def paso():
            self._clear('SC_T1')
            self._leer('SC_POS', 'SC_C')
            self._inc('SC_POS', 1)
            self._eq_val('SC_C', 92, 'SC_F')  # backslash: salta siguiente
            def esc():
                self._inc('SC_POS', 1)
                self.b.set(self.c['SC_T1'], 1)
            self._if('SC_F', esc)
            self._eq_val('SC_C', 40, 'SC_F')
            def abre():
                self.b.add(self.c['SC_DEPTH'], 1)
                self.b.set(self.c['SC_T1'], 1)
            self._if('SC_F', abre)
            self._eq_val('SC_C', 41, 'SC_F')
            def cierra():
                self.b.sub(self.c['SC_DEPTH'], 1)
                self.b.set(self.c['SC_T1'], 1)
            self._if('SC_F', cierra)
            # si no era backslash ni parentesis, sigue
            self._eq_val('SC_C', 92, 'SC_F')
            self._eq_val('SC_DEPTH', 0, 'SC_T2')
            def fin():
                self._clear('SC_T1')
            self._if('SC_T2', fin)
            def sigue_si_c():
                self._eq_val('SC_DEPTH', 0, 'SC_T2')
                self._not('SC_T2', 'SC_F')
                self._if('SC_F', lambda: self.b.set(self.c['SC_T1'], 1))
            self.b.clear(self.c['SC_T1'])
            self._eq_val('SC_DEPTH', 0, 'SC_T2')
            self._not('SC_T2', 'SC_F')
            self._if('SC_F', lambda: self.b.set(self.c['SC_T1'], 1))
        self.b.while_(self.c['SC_T1'], paso)

    def _saltar_cadena_sc_simple(self):
        """SC_POS tras '('; salta la cadena usando STR_DEPTH (no SC_DEPTH)."""
        b = self.b
        c = self.c
        b.clear(c['STR_DEPTH'])
        b.set(c['STR_DEPTH'], 1)
        b.set(c['SC_T1'], 1)
        def paso():
            b.clear(c['SC_T1'])
            self._leer('SC_POS', 'SC_C')
            self._inc('SC_POS', 1)
            self._eq_val('SC_C', 92, 'SC_F')
            def esc():
                self._inc('SC_POS', 1)
            self._if('SC_F', esc)
            self._eq_val('SC_C', 40, 'SC_F')
            def abre():
                self._inc('STR_DEPTH', 1)
            self._if('SC_F', abre)
            self._eq_val('SC_C', 41, 'SC_F')
            def cierra():
                self._dec('STR_DEPTH', 1)
            self._if('SC_F', cierra)
            self._zero('STR_DEPTH', 'SC_T2')
            def sigue():
                b.set(c['SC_T1'], 1)
            self._if('SC_T2', sigue)
        b.while_(c['SC_T1'], paso)

    def _saltar_hex_sc(self):
        self.b.set(self.c['SC_T1'], 1)
        def paso():
            self._clear('SC_T1')
            self._leer('SC_POS', 'SC_C')
            self._inc('SC_POS', 1)
            self._eq_val('SC_C', 62, 'SC_F')
            def fin():
                pass
            self._if_zero('SC_F', lambda: self.b.set(self.c['SC_T1'], 1))
        self.b.while_(self.c['SC_T1'], paso)

    def _saltar_comentario_sc(self):
        self.b.set(self.c['SC_T1'], 1)
        def paso():
            self._clear('SC_T1')
            self._leer('SC_POS', 'SC_C')
            self._inc('SC_POS', 1)
            self._eq_val('SC_C', 10, 'SC_F')
            self._eq_val('SC_C', 13, 'SC_F2_tmp') if False else None
            self._eq_val('SC_C', 13, 'TMP9')
            self._or('SC_F', 'TMP9', 'SC_T2')
            self._if_zero('SC_T2', lambda: self.b.set(self.c['SC_T1'], 1))
        self.b.while_(self.c['SC_T1'], paso)

    def _buscar_clave(self, clave, dstart_name, dend_name, pos_out, found_out, depth_inicial=0):
        """Busca /clave a profundidad de diccionario 1 (fuera de arrays)."""
        b = self.b
        self._clear(found_out)
        self._clear(pos_out)
        self._copy(dstart_name, 'SC_POS')
        self._copy(dend_name, 'SC_REM')
        self._put('SC_DEPTH', depth_inicial)
        self._put('SC_ARR', 0)
        b.set(self.c['SC_F'], 1)
        def cuerpo():
            self._clear('SC_F')
            # pos < rem
            self._lt('SC_POS', 'SC_REM', 'SC_T1')
            def dentro():
                self._leer('SC_POS', 'SC_C')
                self._inc('SC_POS', 1)
                # lookahead a pos actual
                self._leer('SC_POS', 'SC_C2')
                # comentario
                self._eq_val('SC_C', 37, 'SC_T2')
                self._if('SC_T2', self._saltar_comentario_sc)
                # cadena literal
                self._eq_val('SC_C', 40, 'SC_T2')
                self._if('SC_T2', self._saltar_cadena_sc_simple)
                # '<'
                self._eq_val('SC_C', 60, 'SC_T2')
                def menor():
                    self._eq_val('SC_C2', 60, 'SC_T3')
                    def dict():
                        self._inc('SC_DEPTH', 1)
                        self._inc('SC_POS', 1)  # consume segundo '<'
                    self._if('SC_T3', dict)
                    self._no_menor_detalle()
                def _no_menor_detalle():
                    pass
                def menor_b():
                    self._eq_val('SC_C2', 60, 'SC_T3')
                    def dict():
                        self._inc('SC_DEPTH', 1)
                        self._inc('SC_POS', 1)
                    self._if('SC_T3', dict)
                    self._eq_val('SC_C2', 60, 'SC_T3')
                    def no_dict():
                        self._saltar_hex_sc()
                    self._if_zero('SC_T3', no_dict)
                self._if('SC_T2', menor_b)
                # '>'
                self._eq_val('SC_C', 62, 'SC_T2')
                def mayor():
                    self._eq_val('SC_C2', 62, 'SC_T3')
                    def cierra():
                        self.b.sub(self.c['SC_DEPTH'], 1)
                        self._inc('SC_POS', 1)
                    self._if('SC_T3', cierra)
                self._if('SC_T2', mayor)
                # '[' y ']'
                self._eq_val('SC_C', 91, 'SC_T2')
                def abre_arr():
                    self._inc('SC_ARR', 1)
                self._if('SC_T2', abre_arr)
                self._eq_val('SC_C', 93, 'SC_T2')
                def cierra_arr():
                    self._eq_val('SC_ARR', 0, 'SC_T3')
                    def hay():
                        self._dec('SC_ARR', 1)
                    self._if_zero('SC_T3', hay)
                self._if('SC_T2', cierra_arr)
                # '/'
                self._eq_val('SC_C', 47, 'SC_T2')
                def barra():
                    self._eq_val('SC_DEPTH', 1, 'SC_T3')
                    self._eq_val('SC_ARR', 0, 'TMP0')
                    self._and('SC_T3', 'TMP0', 'SC_T3')
                    def en_clave():
                        # SC_T1 = pos tras '/'
                        if getattr(self, 'debug_key', False):
                            self.b.out_const(ord('K'))
                            self.b.out_cell(self.c['SC_DEPTH'])
                            self.b.out_cell(self.c['SC_ARR'])
                            self.b.out_cell(self.c['SC_C'])
                        self._copy('SC_POS', 'SC_T1')
                        self._put('SC_T2', 1)  # match
                        clave_fl = clave[1:] if clave.startswith(b'/') else clave
                        for k in clave_fl:
                            def mira(k=k):
                                self._leer('SC_T1', 'SC_T3')
                                self._eq_val('SC_T3', k, 'TMP1')
                                def coincide_k():
                                    self._inc('SC_T1', 1)
                                def no_coincide_k():
                                    self._clear('SC_T2')
                                self._if('TMP1', coincide_k)
                                self._if_zero('TMP1', no_coincide_k)
                            def solo_si_match(k=k):
                                self._eq_val('SC_T2', 1, 'TMP1')
                                def cuerpo():
                                    self._leer('SC_T1', 'SC_T3')
                                    self._eq_val('SC_T3', k, 'TMP1')
                                    if getattr(self, 'debug_key', False):
                                        self.b.out_const(ord('b'))
                                        self.b.out_cell(self.c['SC_T1'])
                                        self.b.out_cell(self.c['SC_T3'])
                                        self.b.out_cell(self.c['TMP1'])
                                    def ok_byte():
                                        self._inc('SC_T1', 1)
                                    def mal_byte():
                                        self._clear('SC_T2')
                                    self._if('TMP1', ok_byte)
                                    self._if_zero('TMP1', mal_byte)
                                self._if('TMP1', cuerpo)
                            solo_si_match()
                        # delimitador tras la clave
                        self._eq_val('SC_T2', 1, 'TMP1')
                        def delim():
                            if getattr(self, 'debug_key', False):
                                self.b.out_const(ord('D'))
                                self.b.out_cell(self.c['SC_T2'])
                                self.b.out_cell(self.c['SC_T1'])
                            self._leer('SC_T1', 'SC_T3')
                            self._es_delim_o_ws('SC_T3', 'TMP2')
                            if getattr(self, 'debug_key', False):
                                self.b.out_const(ord('d'))
                                self.b.out_cell(self.c['SC_T3'])
                                self.b.out_cell(self.c['TMP2'])
                            def es_ok():
                                self._copy('SC_T1', pos_out)
                                self._put(found_out, 1)
                                self._clear('SC_F')
                            self._if('TMP2', es_ok)
                        self._if('TMP1', delim)
                    self._if('SC_T3', en_clave)
                self._if('SC_T2', barra)
                # seguir si no encontrado
                self._zero(found_out, 'SC_T3')
                def sigue():
                    self.b.set(self.c['SC_F'], 1)
                self._if('SC_T3', sigue)
            self._if('SC_T1', dentro)
        b.while_(self.c['SC_F'], cuerpo)

    def _fin_dict(self, dstart_name, dend_out, ok_out):
        """dend = posicion tras el '>>' que cierra el dict que empieza en dstart."""
        b = self.b
        self._copy(dstart_name, 'SC_POS')
        self._inc('SC_POS', 2)  # tras '<<'
        self._put('SC_DEPTH', 1)
        self._put('SC_REM', 8192)
        self._clear(ok_out)
        self._clear(dend_out)
        b.set(self.c['SC_F'], 1)
        def cuerpo():
            self._clear('SC_F')
            self._lt_p('SC_POS', 'LEN', 'SC_T1')
            def dentro():
                self._leer('SC_POS', 'SC_C')
                self._inc('SC_POS', 1)
                self._dec('SC_REM', 1)
                self._leer('SC_POS', 'SC_C2')
                self._eq_val('SC_C', 37, 'SC_T2')
                self._if('SC_T2', self._saltar_comentario_sc)
                self._eq_val('SC_C', 40, 'SC_T2')
                self._if('SC_T2', self._saltar_cadena_sc_simple)
                self._eq_val('SC_C', 60, 'SC_T2')
                def menor():
                    self._eq_val('SC_C2', 60, 'SC_T3')
                    def dict_in():
                        self._inc('SC_DEPTH', 1)
                        self._inc('SC_POS', 1)
                    self._if('SC_T3', dict_in)
                    self._eq_val('SC_C2', 60, 'SC_T3')
                    self._if_zero('SC_T3', self._saltar_hex_sc)
                self._if('SC_T2', menor)
                self._eq_val('SC_C', 62, 'SC_T2')
                def mayor():
                    self._eq_val('SC_C2', 62, 'SC_T3')
                    def cierra():
                        self._dec('SC_DEPTH', 1)
                        self._inc('SC_POS', 1)
                        self._eq_val('SC_DEPTH', 0, 'TMP1')
                        def fin():
                            self._copy('SC_POS', dend_out)
                            self._put(ok_out, 1)
                            self._clear('SC_F')
                        self._if('TMP1', fin)
                    self._if('SC_T3', cierra)
                self._if('SC_T2', mayor)
                self._zero(ok_out, 'SC_T3')
                self._eq_val('SC_REM', 0, 'TMP1')
                self._or('SC_T3', 'TMP1', 'SC_T3')
                def sigue():
                    b.set(self.c['SC_F'], 1)
                self._if('SC_T3', sigue)
            self._if('SC_T1', dentro)
        b.while_(self.c['SC_F'], cuerpo)

    def _localizar_dict(self, off_name, dstart, dend, ok):
        """Localiza el primer '<<...>>' a partir de off (objeto o dict directo)."""
        b = self.b
        self._put('FLAG', 0)
        self._put('LOOP', 128)
        self._copy(off_name, 'POS')
        self._clear(dstart)
        self._clear(dend)
        self._clear(ok)
        b.set(self.c['FLAG2'], 1)
        def cuerpo():
            self._clear('FLAG2')
            self._eq_val('LOOP', 0, 'TMP0')
            def no_loop():
                pass
            self._if('TMP0', lambda: None)
            self._eq_val('LOOP', 0, 'TMP0')
            def busca():
                self._lt_p('POS', 'LEN', 'TMP1')
                def dentro():
                    self._leer('POS', 'TMP0')
                    self._eq_val('TMP0', 60, 'TMP1')
                    def es_menor():
                        self._copy('POS', 'Z2')
                        self._inc('Z2', 1)
                        self._leer('Z2', 'TMP2')
                        self._eq_val('TMP2', 60, 'TMP3')
                        def doble():
                            self._copy('POS', dstart)
                            self._put('FLAG', 1)
                        self._if('TMP3', doble)
                        # si no doble, avanza 1; si doble, paramos
                        self._eq_val('TMP3', 0, 'TMP2')
                        def avanza():
                            self._inc('POS', 1)
                        self._if('TMP2', avanza)
                    self._if('TMP1', es_menor)
                    self._eq_val('TMP0', 60, 'TMP1')
                    def no_menor():
                        self._inc('POS', 1)
                    self._if_zero('TMP1', no_menor)
                    self._dec('LOOP', 1)
                    # seguir si no encontrado y queda presupuesto
                    self._eq_val('FLAG', 0, 'TMP3')
                    self._eq_val('LOOP', 0, 'TMP4')
                    self._not('TMP4', 'TMP4')
                    self._and('TMP3', 'TMP4', 'TMP3')
                    def sigue():
                        b.set(self.c['FLAG2'], 1)
                    self._if('TMP3', sigue)
                self._if('TMP1', dentro)
            self._if_zero('TMP0', busca)
        b.while_(self.c['FLAG2'], cuerpo)
        self._eq_val('FLAG', 1, 'TMP0')
        def hay():
            self._fin_dict(dstart, dend, ok)
        self._if('TMP0', hay)

    # ------------------------------------------------------------------
    # Nombres, cadenas y numeros
    # ------------------------------------------------------------------
    def _store_byte_txt(self, dst_const, cap, len_cell, hash_cell, byte_cell):
        self._eq_val('STR_CNT', cap, 'FLAG2')
        def no_lleno():
            self._txt_put(dst_const, 'STR_CNT', byte_cell)
            self._inc('STR_CNT', 1)
            self._hash_byte(hash_cell, byte_cell)
        self._if_zero('FLAG2', no_lleno)

    def _leer_nombre(self, dst_const, cap, len_out, hash_out):
        """Lee /Nombre en POS (avanza POS), lo guarda en TXT y calcula hash8."""
        b = self.b
        self._ws('POS')
        self._read_pos_t0()
        self._eq_val('T0', 47, 'FLAG')
        self._clear(len_out)
        self._clear(hash_out)
        self._clear('STR_CNT')
        def con_barra():
            self._inc('POS', 1)
            self.b.set(self.c['FLAG2'], 1)
            def cuerpo():
                self._clear('FLAG2')
                self._read_pos_byte('STR_BYTE')
                self._es_delim_o_ws('STR_BYTE', 'TMP0')
                def no_fin():
                    # escape #xx
                    self._eq_val('STR_BYTE', 35, 'TMP1')
                    def escape():
                        self._inc('POS', 1)
                        self._read_pos_byte('SAVE0')
                        self._inc('POS', 1)
                        self._read_pos_byte('SAVE1')
                        self._inc('POS', 1)
                        self._hex_val('SAVE0', 'TMP8', 'FLAG')
                        self._hex_val('SAVE1', 'TMP9', 'OK1')
                        self._and('FLAG', 'OK1', 'TMP7')
                        def combina():
                            self._clear('STR_BYTE')
                            for _ in range(16):
                                self._sum('TMP8', 'STR_BYTE')
                            self._sum('TMP9', 'STR_BYTE')
                        self._if('TMP7', combina)
                    def normal():
                        self._inc('POS', 1)
                    self._if('TMP1', escape)
                    self._if_zero('TMP1', normal)
                    self._store_byte_txt(dst_const, cap, len_out, hash_out,
                                         'STR_BYTE')
                    self.b.set(self.c['FLAG2'], 1)
                self._if_zero('TMP0', no_fin)
            b.while_(self.c['FLAG2'], cuerpo)
            self._copy('STR_CNT', len_out)
        self._if('FLAG', con_barra)

    def _read_pos_t0(self):
        self._leer('POS', 'T0')

    def _read_pos_byte(self, out):
        self._leer('POS', out)

    def _leer_cadena_literal(self, dst_const, cap, len_out, hash_out):
        """POS apunta justo tras '('."""
        b = self.b
        self._put('STR_DEPTH', 1)
        self._clear('STR_CNT')
        self._clear(hash_out)
        self._clear(len_out)
        b.set(self.c['FLAG'], 1)
        def cuerpo():
            self._clear('FLAG')
            self._lt_p('POS', 'LEN', 'TMP0')
            def dentro():
                self._leer('POS', 'STR_BYTE')
                self._inc('POS', 1)
                self._eq_val('STR_BYTE', 92, 'FLAG2')  # '\'
                def barra():
                    self._leer('POS', 'STR_BYTE')
                    self._inc('POS', 1)
                    # escapes simples
                    self._eq_val('STR_BYTE', 110, 'TMP1')  # n
                    def n():
                        self._put('STR_BYTE', 10)
                    self._if('TMP1', n)
                    self._eq_val('STR_BYTE', 114, 'TMP1')
                    def r():
                        self._put('STR_BYTE', 13)
                    self._if('TMP1', r)
                    self._eq_val('STR_BYTE', 116, 'TMP1')
                    def t():
                        self._put('STR_BYTE', 9)
                    self._if('TMP1', t)
                    self._eq_val('STR_BYTE', 98, 'TMP1')
                    def bb():
                        self._put('STR_BYTE', 8)
                    self._if('TMP1', bb)
                    self._eq_val('STR_BYTE', 102, 'TMP1')
                    def ff():
                        self._put('STR_BYTE', 12)
                    self._if('TMP1', ff)
                    # octal 0..7
                    self._lt('STR_BYTE', 'K48', 'TMP1')
                    self._not('TMP1', 'TMP2')
                    self._lt('STR_BYTE', 'C56', 'TMP3')
                    self._and('TMP2', 'TMP3', 'FLAG2')
                    def octal():
                        self._copy('STR_BYTE', 'TMP2')
                        self._dec('TMP2', 48)
                        self._put('TMP3', 2)
                        def mas():
                            self._clear('FLAG')
                            self._eq_val('TMP3', 0, 'TMP1')
                            def para():
                                pass
                            self._if('TMP1', lambda: None)
                            self._lt_p('POS', 'LEN', 'TMP4')
                            def lee():
                                self._leer('POS', 'STR_BYTE')
                                self._lt('STR_BYTE', 'K48', 'TMP4')
                                self._not('TMP4', 'OK1')
                                self._lt('STR_BYTE', 'C56', 'TMP4')
                                self._and('OK1', 'TMP4', 'OK1')
                                def dig():
                                    self._inc('POS', 1)
                                    self._mul8('TMP2')
                                    self._copy('STR_BYTE', 'STR_ESC')
                                    self._dec('STR_ESC', 48)
                                    self._sum('STR_ESC', 'TMP2')
                                    self._dec('TMP3', 1)
                                    self.b.set(self.c['FLAG'], 1)
                                self._if('OK1', dig)
                            # repetir hasta 2 o no digito: usamos FLAG2
                            self._put('TMP1', 1)
                            self._lt('TMP3', 'C0' if False else 'TMP1', 'TMP5') if False else None
                            def otra():
                                self._clear('TMP1')
                                self._eq_val('TMP3', 0, 'OK2')
                                def fin():
                                    pass
                                self._if('OK2', lambda: None)
                                self._eq_val('TMP3', 0, 'OK2')
                                self._not('OK2', 'OK1')
                                def hace():
                                    self._lt_p('POS', 'LEN', 'TMP4')
                                    def lee2():
                                        self._leer('POS', 'STR_BYTE')
                                        self._lt('STR_BYTE', 'K48', 'TMP4')
                                        self._not('TMP4', 'OK1')
                                        self._lt('STR_BYTE', 'C56', 'TMP4')
                                        self._and('OK1', 'TMP4', 'OK1')
                                        def dig2():
                                            self._inc('POS', 1)
                                            self._mul8('TMP2')
                                            self._copy('STR_BYTE', 'STR_ESC')
                                            self._dec('STR_ESC', 48)
                                            self._sum('STR_ESC', 'TMP2')
                                            self._dec('TMP3', 1)
                                            self.b.set(self.c['TMP1'], 1)
                                        self._if('OK1', dig2)
                                    self._if('TMP4', lee2)
                                self._if('OK1', hace)
                            self.b.while_(self.c['TMP1'], otra)
                        self._copy('TMP2', 'STR_BYTE')
                    self._if('FLAG2', octal)
                    # line continuation o caracter escapado normal: si CR/LF no guardar
                    self._eq_val('STR_BYTE', 10, 'TMP1')
                    self._eq_val('STR_BYTE', 13, 'TMP2')
                    self._or('TMP1', 'TMP2', 'TMP1')
                    def salta_continuacion():
                        # no guardar; si era CR y siguiente LF, saltar LF
                        self._dec('FLAG', 1)  # reutiliza FLAG=1? lo limpiaremos abajo
                    self._if('TMP1', salta_continuacion)
                    # guardar salvo continuation
                    self._eq_val('STR_BYTE', 10, 'TMP1')
                    self._eq_val('STR_BYTE', 13, 'TMP2')
                    self._or('TMP1', 'TMP2', 'TMP1')
                    def guarda_esc():
                        self._store_byte_txt(dst_const, cap, len_out, hash_out,
                                             'STR_BYTE')
                    self._if_zero('TMP1', guarda_esc)
                    b.set(self.c['FLAG'], 1)
                self._if('FLAG2', barra)
                # si no backslash
                self._eq_val('STR_BYTE', 92, 'TMP0')
                def normal():
                    self._eq_val('STR_BYTE', 40, 'TMP1')
                    def abre():
                        self._inc('STR_DEPTH', 1)
                    self._if('TMP1', abre)
                    self._eq_val('STR_BYTE', 41, 'TMP1')
                    def cierra():
                        self._dec('STR_DEPTH', 1)
                    self._if('TMP1', cierra)
                    self._eq_val('STR_DEPTH', 0, 'TMP1')
                    def guarda():
                        self._store_byte_txt(dst_const, cap, len_out, hash_out,
                                             'STR_BYTE')
                    self._if_zero('TMP1', guarda)
                self._if_zero('TMP0', normal)
                # seguir si depth > 0
                self._eq_val('STR_DEPTH', 0, 'TMP1')
                self._if_zero('TMP1', lambda: b.set(self.c['FLAG'], 1))
            self._if('TMP0', dentro)
        b.while_(self.c['FLAG'], cuerpo)
        self._copy('STR_CNT', len_out)

    def _mul8(self, nombre):
        self._mul_const(nombre, 'TMP7', 8)
        self._copy('TMP7', nombre)

    def _leer_cadena_hex(self, dst_const, cap, len_out, hash_out):
        """POS apunta justo tras '<' de una cadena hexadecimal."""
        b = self.b
        self._clear('STR_CNT')
        self._clear(hash_out)
        self._clear(len_out)
        self._put('STR_ESC', 0)
        self._put('STR_OK', 0)  # hay nibble pendiente
        b.set(self.c['FLAG'], 1)
        def cuerpo():
            self._clear('FLAG')
            self._lt_p('POS', 'LEN', 'TMP0')
            def dentro():
                self._leer('POS', 'STR_BYTE')
                self._inc('POS', 1)
                self._eq_val('STR_BYTE', 62, 'TMP1')
                def fin():
                    pass
                self._if('TMP1', lambda: None)
                self._if_zero('TMP1', lambda: b.set(self.c['FLAG'], 1))
                # si '>' no procesar; si no, intentar hex
                self._eq_val('STR_BYTE', 62, 'TMP1')
                self._not('TMP1', 'TMP2')
                def procesa():
                    self._hex_val('STR_BYTE', 'NU_MAG', 'NU_OK')
                    def nibble():
                        # si pendiente: combinar
                        self._eq_val('STR_OK', 1, 'TMP3')
                        def combina():
                            self._mul16('STR_ESC')
                            self._sum('NU_MAG', 'STR_ESC')
                            self._copy('STR_ESC', 'TMP4')
                            self._store_byte_txt(dst_const, cap, len_out,
                                                 hash_out, 'STR_ESC')
                            self._put('STR_OK', 0)
                        self._if('TMP3', combina)
                        self._eq_val('STR_OK', 0, 'TMP3')
                        def pendiente():
                            self._copy('NU_MAG', 'STR_ESC')
                            self._put('STR_OK', 1)
                        self._if('TMP3', pendiente)
                    self._if('NU_OK', nibble)
                self._if('TMP2', procesa)
            self._if('TMP0', dentro)
        b.while_(self.c['FLAG'], cuerpo)
        # nibble impar pendiente: se completa con 0 (STR_ESC*16)
        self._eq_val('STR_OK', 1, 'TMP1')
        def resto():
            self._mul16('STR_ESC')
            self._store_byte_txt(dst_const, cap, len_out, hash_out, 'STR_ESC')
            self._put('STR_OK', 0)
        self._if('TMP1', resto)
        self._copy('STR_CNT', len_out)

    def _mul16(self, nombre):
        self._mul_const(nombre, 'TMP7', 16)
        self._copy('TMP7', nombre)

    def _leer_texto_valor(self, dst_const, cap, len_out, hash_out):
        """Lee cadena literal, hex o nombre (segun el siguiente byte) en POS."""
        self._ws('POS')
        self._read_pos_t0()
        self._eq_val('T0', 40, 'FLAG')
        def lit():
            self._inc('POS', 1)
            self._leer_cadena_literal(dst_const, cap, len_out, hash_out)
        self._if('FLAG', lit)
        self._eq_val('T0', 60, 'FLAG')
        def hexa():
            self._inc('POS', 1)
            self._leer_cadena_hex(dst_const, cap, len_out, hash_out)
        self._if('FLAG', hexa)
        self._eq_val('T0', 47, 'FLAG')
        def nom():
            self._leer_nombre(dst_const, cap, len_out, hash_out)
        self._if('FLAG', nom)
        # si no era ninguno, valores 0
        self._eq_val('T0', 40, 'FLAG')
        self._eq_val('T0', 60, 'FLAG2')
        self._or('FLAG', 'FLAG2', 'FLAG')
        self._eq_val('T0', 47, 'FLAG2')
        self._or('FLAG', 'FLAG2', 'FLAG')
        self._if_zero('FLAG', lambda: (self._clear(len_out),
                                       self._clear(hash_out)))

    def _mul10_cell(self, nombre):
        b = self.b
        c = self.c
        b.clear(c['NU_T'])
        b.set(c['NU_CNT'], 10)
        def paso():
            b.sub(c['NU_CNT'], 1)
            b.copy(c[nombre], c['NU_T'], c['Z0'])
        b.while_(c['NU_CNT'], paso)
        b.clear(c[nombre])
        b.copy(c['NU_T'], c[nombre], c['Z0'])

    def _leer_numero(self, unidades, frac_digs, mag, neg, ok_name):
        """Numero PDF con signo y decimales -> magnitud fija (unidades/pt)."""
        b = self.b
        self._ws('POS')
        self._clear(mag)
        self._clear(neg)
        self._clear(ok_name)
        self._read_pos_byte('NU_C')
        self._eq_val('NU_C', 45, 'FLAG')
        def menos():
            self._put(neg, 1)
            self._inc('POS', 1)
            self._read_pos_byte('NU_C')
        self._if('FLAG', menos)
        self._eq_val('NU_C', 43, 'FLAG')
        def mas():
            self._inc('POS', 1)
            self._read_pos_byte('NU_C')
        self._if('FLAG', mas)
        # parte entera
        b.set(self.c['FLAG'], 1)
        def entero():
            self._clear('FLAG')
            self._es_digito('NU_C', 'FLAG2')
            def digito():
                self._mul10_cell(mag)
                self._copy('NU_C', 'NU_D')
                self._dec('NU_D', 48)
                self._sum('NU_D', mag)
                self._put(ok_name, 1)
                self._inc('POS', 1)
                self._read_pos_byte('NU_C')
                b.set(self.c['FLAG'], 1)
            self._if('FLAG2', digito)
        b.while_(self.c['FLAG'], entero)
        # escala de la parte entera
        for _ in range(2 if unidades == 100 else (3 if unidades == 1000 else 0)):
            self._mul10_cell(mag)
        # fraccion
        if unidades > 1 and frac_digs > 0:
            self._eq_val('NU_C', 46, 'FLAG')
            def punto():
                self._inc('POS', 1)
                self._put('FLAG2', 1)  # seguimos leyendo fraccion
                pesos = []
                w = unidades // 10
                for _ in range(frac_digs):
                    pesos.append(w)
                    w //= 10
                for w in pesos:
                    def paso(w=w):
                        self._eq_val('FLAG2', 0, 'TMP0')
                        def para():
                            pass
                        self._if('TMP0', lambda: None)
                        self._eq_val('FLAG2', 1, 'TMP0')
                        def lee(w=w):
                            self._read_pos_byte('NU_C')
                            self._es_digito('NU_C', 'FLAG')
                            def es_d():
                                self._inc('POS', 1)
                                self._copy('NU_C', 'NU_D')
                                self._dec('NU_D', 48)
                                def suma():
                                    self._dec('NU_D', 1)
                                    self.b.add(self.c[mag], w)
                                    self._put(ok_name, 1)
                                b.while_(self.c['NU_D'], suma)
                            self._if('FLAG', es_d)
                            self._eq_val('FLAG', 0, 'TMP1')
                            def corte():
                                self._put('FLAG2', 0)
                            self._if('TMP1', corte)
                        self._if('TMP0', lee)
                    self._if('FLAG2', paso)
                # consumir digitos sobrantes
                self._put('FLAG', 1)
                def sobran():
                    self._clear('FLAG')
                    self._read_pos_byte('NU_C')
                    self._es_digito('NU_C', 'FLAG2')
                    def av():
                        self._inc('POS', 1)
                        b.set(self.c['FLAG'], 1)
                    self._if('FLAG2', av)
                b.while_(self.c['FLAG'], sobran)
            self._if('FLAG', punto)
        # normalizar cero negativo
        self._zero(mag, 'FLAG')
        def cero():
            self._clear(neg)
        self._if('FLAG', cero)

    def _skip_token_simple(self):
        """Salta un token PDF simple en POS (numero, nombre, cadena, keyword)."""
        b = self.b
        self._ws('POS')
        self._read_pos_byte('T0')
        self._eq_val('T0', 40, 'FLAG')
        def lit():
            self._inc('POS', 1)
            self._saltar_cadena_pos()
        self._if('FLAG', lit)
        self._eq_val('T0', 60, 'FLAG')
        def hexa():
            self._inc('POS', 1)
            self._saltar_hex_pos()
        self._if('FLAG', hexa)
        self._eq_val('T0', 91, 'FLAG')
        def arr():
            self._inc('POS', 1)
            self._put('TMP8', 1)  # profundidad
            b.set(self.c['TMP9'], 1)
            def paso():
                self._clear('TMP9')
                self._lt_p('POS', 'LEN', 'TMP6')
                def dentro():
                    self._read_pos_byte('T0')
                    self._inc('POS', 1)
                    self._eq_val('T0', 91, 'TMP5')
                    def abre():
                        self._inc('TMP8', 1)
                    self._if('TMP5', abre)
                    self._eq_val('T0', 93, 'TMP5')
                    def cierra():
                        self._dec('TMP8', 1)
                    self._if('TMP5', cierra)
                    self._zero('TMP8', 'TMP4')
                    def sigue():
                        b.set(self.c['TMP9'], 1)
                    self._if_zero('TMP4', sigue)
                self._if('TMP6', dentro)
            b.while_(self.c['TMP9'], paso)
        self._if('FLAG', arr)
        self._eq_val('T0', 91, 'FLAG')
        self._eq_val('T0', 40, 'FLAG2')
        self._or('FLAG', 'FLAG2', 'FLAG')
        self._eq_val('T0', 60, 'FLAG2')
        self._or('FLAG', 'FLAG2', 'FLAG')
        def simple():
            self._eq_val('T0', 47, 'FLAG')
            def nom():
                self._inc('POS', 1)
                def paso():
                    self._clear('TMP8')
                    self._read_pos_byte('T0')
                    self._es_delim_o_ws('T0', 'TMP9')
                    self._if_zero('TMP9', lambda: (self._inc('POS', 1),
                                                   self.b.set(self.c['TMP8'], 1)))
                self.b.while_(self.c['TMP8'], paso)
            self._if('FLAG', nom)
            self._eq_val('T0', 47, 'FLAG')
            def otro():
                self._inc('POS', 1)
                def paso2():
                    self._clear('TMP8')
                    self._read_pos_byte('T0')
                    self._es_delim_o_ws('T0', 'TMP9')
                    self._if_zero('TMP9', lambda: (self._inc('POS', 1),
                                                   self.b.set(self.c['TMP8'], 1)))
                self.b.while_(self.c['TMP8'], paso2)
            self._if_zero('FLAG', otro)
        self._if_zero('FLAG', simple)

    def _saltar_cadena_pos(self):
        """POS tras '('; avanza hasta cerrar la cadena literal."""
        b = self.b
        self._put('STR_DEPTH', 1)
        self.b.set(self.c['FLAG'], 1)
        def paso():
            self._clear('FLAG')
            self._read_pos_byte('T0')
            self._inc('POS', 1)
            self._eq_val('T0', 92, 'FLAG2')
            def esc():
                self._inc('POS', 1)
                self.b.set(self.c['FLAG'], 1)
            self._if('FLAG2', esc)
            self._eq_val('T0', 92, 'TMP0')
            def normal():
                self._eq_val('T0', 40, 'FLAG2')
                self._if('FLAG2', lambda: self._inc('STR_DEPTH', 1))
                self._eq_val('T0', 41, 'FLAG2')
                self._if('FLAG2', lambda: self._dec('STR_DEPTH', 1))
                self._eq_val('STR_DEPTH', 0, 'FLAG2')
                self._if_zero('FLAG2', lambda: self.b.set(self.c['FLAG'], 1))
            self._if_zero('TMP0', normal)
            self._inc('STR_DEPTH', 0) if False else None
            self._eq_val('STR_DEPTH', 0, 'FLAG2')
            def fin():
                pass
            self._if('FLAG2', lambda: None)
            self._eq_val('STR_DEPTH', 0, 'FLAG2')
            self._if_zero('FLAG2', lambda: None)
        # condicion: seguir mientras depth != 0
        self.b.set(self.c['FLAG'], 1)
        def cuerpo2():
            self._clear('FLAG')
            self._eq_val('STR_DEPTH', 0, 'FLAG2')
            self._if_zero('FLAG2', lambda: None)
            self._eq_val('STR_DEPTH', 0, 'FLAG2')
            def no_fin():
                self._read_pos_byte('T0')
                self._inc('POS', 1)
                self._eq_val('T0', 92, 'FLAG2')
                def esc():
                    self._inc('POS', 1)
                self._if('FLAG2', esc)
                self._eq_val('T0', 92, 'TMP0')
                def normal():
                    self._eq_val('T0', 40, 'FLAG2')
                    self._if('FLAG2', lambda: self._inc('STR_DEPTH', 1))
                    self._eq_val('T0', 41, 'FLAG2')
                    self._if('FLAG2', lambda: self._dec('STR_DEPTH', 1))
                self._if_zero('TMP0', normal)
                self.b.set(self.c['FLAG'], 1)
            self._if_zero('FLAG2', no_fin)
        b.while_(self.c['FLAG'], cuerpo2)

    def _saltar_hex_pos(self):
        self.b.set(self.c['FLAG'], 1)
        def paso():
            self._clear('FLAG')
            self._read_pos_byte('T0')
            self._inc('POS', 1)
            self._eq_val('T0', 62, 'FLAG2')
            self._if_zero('FLAG2', lambda: self.b.set(self.c['FLAG'], 1))
        self.b.while_(self.c['FLAG'], paso)

    def _parsear_color(self, campo_n, campos):
        b = self.b
        self._ws('POS')
        self._leer('POS', 'T0')
        self._clear('AR_N')
        self._eq_val('T0', 91, 'FLAG')
        def array():
            self._inc('POS', 1)
            b.set(self.c['FLAG2'], 1)
            def paso():
                self._clear('FLAG2')
                self._ws('POS')
                self._leer('POS', 'T0')
                self._eq_val('T0', 93, 'TMP9')
                def fin():
                    self._inc('POS', 1)
                self._if('TMP9', fin)
                self._eq_val('T0', 93, 'TMP8')
                def dentro():
                    self._lt('AR_N', 'K4', 'TMP7')
                    def hay_sitio():
                        self._leer_numero(ESC_COLOR, 3, 'SAVE0',
                                          'SAVE1', 'SAVE2')
                        for i, campo in enumerate(campos):
                            def rama(i=i, campo=campo):
                                self._eq_val('AR_N', i, 'TMP6')
                                def pon():
                                    self._act_set(campo, 'SAVE0')
                                self._if('TMP6', pon)
                            rama()
                        self._inc('AR_N', 1)
                    def sobra():
                        self._skip_token_simple()
                    self._if('TMP7', hay_sitio)
                    self._if_zero('TMP7', sobra)
                    b.set(self.c['FLAG2'], 1)
                self._if_zero('TMP9', dentro)
            b.while_(self.c['FLAG2'], paso)
        self._if('FLAG', array)
        def unico():
            self._es_digito('T0', 'TMP7')
            self._eq_val('T0', 45, 'TMP8')
            self._or('TMP7', 'TMP8', 'TMP7')
            self._eq_val('T0', 43, 'TMP8')
            self._or('TMP7', 'TMP8', 'TMP7')
            def es_num():
                self._leer_numero(ESC_COLOR, 3, 'SAVE0', 'SAVE1', 'SAVE2')
                self._act_set(campos[0], 'SAVE0')
                self._put('AR_N', 1)
            self._if('TMP7', es_num)
        self._eq_val('T0', 91, 'FLAG')
        self._if_zero('FLAG', unico)
        self._act_set(campo_n, 'AR_N')

    def _parsear_rect(self):
        b = self.b
        self._ws('POS')
        self._leer('POS', 'T0')
        self._clear('AR_OK')
        self._eq_val('T0', 91, 'FLAG')
        def array():
            self._inc('POS', 1)
            pares = ((A_X0_M, A_X0_N), (A_Y0_M, A_Y0_N),
                     (A_X1_M, A_X1_N), (A_Y1_M, A_Y1_N))
            self._put('OK1', 1)
            self._put('AR_C', 0)
            b.set(self.c['FLAG2'], 1)
            def paso():
                self._clear('FLAG2')
                self._lt('AR_C', 'K4', 'TMP9')
                def cuerpo():
                    self._leer_numero(ESC_RECT, 2, 'SAVE0', 'SAVE1', 'SAVE2')
                    for i, (fm, fn) in enumerate(pares):
                        def rama(i=i, fm=fm, fn=fn):
                            self._eq_val('AR_C', i, 'TMP8')
                            def pon():
                                self._act_set(fm, 'SAVE0')
                                self._act_set(fn, 'SAVE1')
                            self._if('TMP8', pon)
                        rama()
                    self._eq_val('SAVE2', 0, 'TMP8')
                    def mal():
                        self._put('OK1', 0)
                    self._if('TMP8', mal)
                    self._inc('AR_C', 1)
                    b.set(self.c['FLAG2'], 1)
                self._if('TMP9', cuerpo)
            b.while_(self.c['FLAG2'], paso)
            self._ws('POS')
            self._leer('POS', 'T0')
            self._eq_val('T0', 93, 'FLAG')
            def cierra():
                self._inc('POS', 1)
            self._if('FLAG', cierra)
            self._normalizar_par(A_X0_M, A_X0_N, A_X1_M, A_X1_N)
            self._normalizar_par(A_Y0_M, A_Y0_N, A_Y1_M, A_Y1_N)
            self._copy('OK1', 'AR_OK')
        self._if('FLAG', array)
        self._act_set(A_HAS_RECT, 'AR_OK')

    def _normalizar_par(self, fm0, fn0, fm1, fn1):
        self._act_get(fm0, 'TMP6')
        self._act_get(fn0, 'TMP7')
        self._act_get(fm1, 'TMP8')
        self._act_get(fn1, 'TMP9')
        self._menor_signo('TMP8', 'TMP9', 'TMP6', 'TMP7', 'FLAG')
        def swap():
            self._copy('TMP6', 'SAVE0')
            self._copy('TMP7', 'SAVE1')
            self._act_set(fm0, 'TMP8')
            self._act_set(fn0, 'TMP9')
            self._act_set(fm1, 'SAVE0')
            self._act_set(fn1, 'SAVE1')
        self._if('FLAG', swap)

    def _menor_signo(self, ma, na, mb, nb, out):
        """out = 1 si (ma,na) < (mb,nb) en signo-magnitud (1=negativo)."""
        # TMP0 = (na == nb)
        self._act_get(0, 'TMP4') if False else None
        self._eq(na, nb, 'TMP0')
        self._clear(out)
        def distintos():
            self._copy(na, out)
        def iguales():
            self._lt(ma, mb, 'TMP1')   # a < b por magnitud
            self._lt(mb, ma, 'TMP2')   # b < a por magnitud
            self._eq_val(na, 0, 'TMP3')
            def positivos():
                self._copy('TMP1', out)
                self._put('TMP0', 1)
            def negativos():
                self._copy('TMP2', out)
                self._put('TMP0', 1)
            self._if('TMP3', positivos)
            self._eq_val(na, 1, 'TMP3')
            self._if('TMP3', negativos)
        self._if_zero('TMP0', distintos)
        self._eq(na, nb, 'TMP4')
        self._if('TMP4', iguales)

    def _bit_de(self, src, k, out):
        """out = bit k del valor src (0..1); usa F pequeno (<=4096)."""
        b = self.b
        self._copy(src, 'TMP0')  # contador de iteraciones
        self._clear('TMP1')      # out
        self._clear('TMP2')      # subcontador
        periodo = 1 << k
        b.set(self.c['TMP3'], 1)
        def paso():
            self._clear('TMP3')
            self._zero('TMP0', 'TMP4')
            def cuerpo():
                self._dec('TMP0', 1)
                self._inc('TMP2', 1)
                self._eq_val('TMP2', periodo, 'TMP5')
                def toggle():
                    self._clear('TMP2')
                    # out = 1 - out
                    self._zero('TMP1', 'TMP6')
                    def era_cero():
                        self._put('TMP1', 1)
                    def era_uno():
                        self._put('TMP1', 0)
                    self._if('TMP6', era_cero)
                    self._if_zero('TMP6', era_uno)
                self._if('TMP5', toggle)
                b.set(self.c['TMP3'], 1)
            self._if_zero('TMP4', cuerpo)
        b.while_(self.c['TMP3'], paso)
        self._copy('TMP1', out)

    def _derivar_flags(self):
        self._act_get(A_F, 'TMP8')
        for bit, campo in ((0, A_INVISIBLE), (1, A_HIDDEN), (2, A_PRINT),
                           (3, A_NOZOOM), (4, A_NOROTATE), (5, A_NOVIEW),
                           (6, A_READONLY), (7, A_LOCKED)):
            self._bit_de('TMP8', bit, 'TMP9')
            self._act_set(campo, 'TMP9')

    def _resolver_dict_valor(self):
        """Valor que es `N G R` (resuelto) o dict inline `<<`; deja OFF, FLAG, KIND."""
        self._ws('POS')
        self._read_pos_byte('T0')
        self._clear('FLAG')
        self._clear('KIND')
        self._clear('OFF')
        self._es_digito('T0', 'FLAG')
        def ref():
            self._parsear_ref('POS', 'OBJ', 'OK1')
            def ok():
                self._resolver('OBJ', 'OFF', 'OK2')
                def hay():
                    self._put('FLAG', 1)
                self._if('OK2', hay)
            self._if('OK1', ok)
        self._if('FLAG', ref)
        self._eq_val('T0', 60, 'FLAG2')
        def menor():
            self._inc('POS', 1)
            self._read_pos_byte('T0')
            self._eq_val('T0', 60, 'TMP0')
            def dict_inline():
                self._dec('POS', 1)
                self._copy('POS', 'OFF')
                self._put('FLAG', 1)
                self._put('KIND', 1)
            self._if('TMP0', dict_inline)
        self._if('FLAG2', menor)

    def _mapear_codigo(self, tabla, len_cell, hash_cell, out_name):
        self._clear(out_name)
        for h, l, cod in tabla:
            self._eq_val(hash_cell, h, 'TMP0')
            self._eq_val(len_cell, l, 'TMP1')
            self._and('TMP0', 'TMP1', 'TMP2')
            def pone(cod=cod):
                self._put(out_name, cod)
            self._if('TMP2', pone)

    def _parsear_bs(self):
        self._copy('DSTART', 'OUTER_S')
        self._copy('DEND', 'OUTER_E')
        self._resolver_dict_valor()
        def hay():
            self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
            def dentro():
                # /W
                self._buscar_clave(b'/W', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
                def w():
                    self._copy('VALPOS', 'POS')
                    self._leer_numero(ESC_LINEA, 2, 'SAVE0', 'SAVE1', 'SAVE2')
                    def ok():
                        self._act_set(A_BS_W, 'SAVE0')
                    self._if_zero('SAVE1', ok)
                    def negativo():
                        self._act_const(A_BS_W, 0)
                    self._if('SAVE1', negativo)
                self._if('FOUND', w)
                # /S
                self._buscar_clave(b'/S', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
                def s():
                    self._copy('VALPOS', 'POS')
                    self._leer_nombre(T_SCRATCH, CAP_SCRATCH, 'SAVE0', 'SAVE1')
                    self._mapear_codigo(BS_TABLA, 'SAVE0', 'SAVE1', 'SAVE2')
                    self._act_set(A_BS_S, 'SAVE2')
                self._if('FOUND', s)
                # /D array de guiones
                self._buscar_clave(b'/D', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
                def dash():
                    self._copy('VALPOS', 'POS')
                    self._ws('POS')
                    self._leer('POS', 'T0')
                    self._eq_val('T0', 91, 'FLAG2')
                    def es_arr():
                        self._copy('VALPOS', 'POS')
                        self._parsear_array_dashes(A_BS_D0, A_BS_DN)
                    def reintenta():
                        # /S /D /D [...] : el primer /D era el valor de /S
                        self._copy('VALPOS', 'R_POS')
                        self._buscar_clave(b'/D', 'R_POS', 'DEND', 'VALPOS', 'FOUND', depth_inicial=1)
                        self._copy('VALPOS', 'POS')
                        self._parsear_array_dashes(A_BS_D0, A_BS_DN)
                    self._if('FLAG2', es_arr)
                    self._if_zero('FLAG2', reintenta)
                self._if('FOUND', dash)
            self._if('OK1', dentro)
        self._if('FLAG', hay)
        self._copy('OUTER_S', 'DSTART')
        self._copy('OUTER_E', 'DEND')

    def _parsear_array_dashes(self, campo0, campo_n):
        self._ws('POS')
        self._read_pos_byte('T0')
        self._eq_val('T0', 91, 'FLAG')
        def arr():
            self._inc('POS', 1)
            self._put('AR_N', 0)
            self.b.set(self.c['FLAG2'], 1)
            def paso():
                self._clear('FLAG2')
                self._ws('POS')
                self._read_pos_byte('T0')
                self._eq_val('T0', 93, 'TMP9')
                def fin():
                    self._inc('POS', 1)
                self._if('TMP9', fin)
                self._eq_val('T0', 93, 'TMP8')
                def dentro():
                    self._es_digito('T0', 'TMP7')
                    self._eq_val('T0', 45, 'TMP6')
                    self._or('TMP7', 'TMP6', 'TMP7')
                    self._eq_val('T0', 43, 'TMP6')
                    self._or('TMP7', 'TMP6', 'TMP7')
                    def num():
                        self._leer_numero(ESC_LINEA, 2, 'SAVE0', 'SAVE1', 'SAVE2')
                        self._eq_val('AR_N', 0, 'TMP5')
                        def primero():
                            self._act_set(campo0, 'SAVE0')
                        self._if('TMP5', primero)
                        self._inc('AR_N', 1)
                    self._if('TMP7', num)
                    self._if_zero('TMP7', self._skip_token_simple)
                    self.b.set(self.c['FLAG2'], 1)
                self._if_zero('TMP9', dentro)
            self.b.while_(self.c['FLAG2'], paso)
        self._if('FLAG', arr)
        self._act_set(campo_n, 'AR_N')

    def _parsear_border(self):
        self._ws('POS')
        self._read_pos_byte('T0')
        self._eq_val('T0', 91, 'FLAG')
        def arr():
            self._inc('POS', 1)
            self._put('AR_C', 0)   # items vistos
            self._put('AR_N', 0)   # guiones
            self.b.set(self.c['FLAG2'], 1)
            def paso():
                self._clear('FLAG2')
                self._ws('POS')
                self._read_pos_byte('T0')
                self._eq_val('T0', 93, 'TMP9')
                def fin():
                    self._inc('POS', 1)
                self._if('TMP9', fin)
                self._eq_val('T0', 93, 'TMP8')
                def dentro():
                    self._eq_val('T0', 91, 'TMP7')
                    def subarr():
                        self._parsear_array_dashes(A_BORDER_D0, A_BORDER_DN)
                        self._act_get(A_BORDER_DN, 'AR_N')
                    self._if('TMP7', subarr)
                    self._eq_val('T0', 91, 'TMP6')
                    def token():
                        self._es_digito('T0', 'TMP5')
                        def num():
                            self._leer_numero(ESC_LINEA, 2, 'SAVE0', 'SAVE1', 'SAVE2')
                            self._eq_val('AR_C', 2, 'TMP4')
                            def ancho():
                                self._act_set(A_BORDER_W, 'SAVE0')
                            self._if('TMP4', ancho)
                            self._eq_val('AR_C', 2, 'TMP4')
                            self._not('TMP4', 'TMP4')
                            def no_ancho():
                                self._eq_val('AR_C', 3, 'TMP4')
                                def dash():
                                    self._act_set(A_BORDER_D0, 'SAVE0')
                                    self._inc('AR_N', 1)
                                self._if('TMP4', dash)
                            self._if('TMP4', no_ancho)
                            self._inc('AR_C', 1)
                        self._if('TMP5', num)
                        self._if_zero('TMP5', self._skip_token_simple)
                    self._if_zero('TMP6', token)
                    self.b.set(self.c['FLAG2'], 1)
                self._if_zero('TMP9', dentro)
            self.b.while_(self.c['FLAG2'], paso)
            self._act_set(A_BORDER_DN, 'AR_N')
        self._if('FLAG', arr)

    def _parsear_mk(self):
        self._copy('DSTART', 'OUTER_S')
        self._copy('DEND', 'OUTER_E')
        self._resolver_dict_valor()
        def hay():
            self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
            def dentro():
                self._buscar_clave(b'/BG', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
                def bg():
                    self._copy('VALPOS', 'POS')
                    self._parsear_color(A_MK_BG_N,
                                        [A_MK_BG0, A_MK_BG1, A_MK_BG2, A_MK_BG3])
                self._if('FOUND', bg)
                self._buscar_clave(b'/BC', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
                def bc():
                    self._copy('VALPOS', 'POS')
                    self._parsear_color(A_MK_BC_N,
                                        [A_MK_BC0, A_MK_BC1, A_MK_BC2, A_MK_BC3])
                self._if('FOUND', bc)
                self._buscar_clave(b'/CA', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
                def ca():
                    self._copy('VALPOS', 'POS')
                    self._leer_texto_valor(T_MKCA, CAP_MKCA, 'SAVE0', 'SAVE1')
                    self._act_set(A_MK_CA_LEN, 'SAVE0')
                    self._act_const(A_MK_CA_HAS, 1)
                self._if('FOUND', ca)
                self._buscar_clave(b'/R', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
                def rot():
                    self._copy('VALPOS', 'POS')
                    self._leer_numero(1, 0, 'SAVE0', 'SAVE1', 'SAVE2')
                    self._act_set(A_MK_R, 'SAVE0')
                    self._act_set(A_MK_R_NEG, 'SAVE1')
                self._if('FOUND', rot)
            self._if('OK1', dentro)
        self._if('FLAG', hay)
        self._copy('OUTER_S', 'DSTART')
        self._copy('OUTER_E', 'DEND')

    def _parsear_estados(self, dstart, dend, obj_off_hint):
        """Recorre el dict de estados de /AP /N y elige segun /AS, /V u Off."""
        b = self.b
        self._put('AP_FOUND', 0)
        self._put('AP_OFF_HAS', 0)
        self._put('A??', 0) if False else None
        self._act_const(A_AP_N_CHOSEN, 0)
        self._act_const(A_AP_N_ES_DICT, 1)
        # candidato deseado
        self._act_get(A_AS_HAS, 'TMP6')
        def con_as():
            self._act_get(A_AS_HASH, 'AP_DES_H')
            self._act_get(A_AS_LEN, 'AP_DES_L')
            self._act_const(A_ESTADO_FUENTE, 1)
        def sin_as():
            self._act_get(A_V_TIPO, 'TMP7')
            def v_nombre():
                self._act_get(A_V_HASH, 'AP_DES_H')
                self._act_get(A_V_LEN, 'AP_DES_L')
                self._act_const(A_ESTADO_FUENTE, 2)
            self._eq_val('TMP7', 1, 'TMP8')
            self._if('TMP8', v_nombre)
            self._eq_val('TMP7', 2, 'TMP8')
            self._if('TMP8', v_nombre)
            def sin_v():
                self._put('AP_DES_H', H_OFF)
                self._put('AP_DES_L', LEN_OFF)
                self._act_const(A_ESTADO_FUENTE, 3)
            self._eq_val('TMP7', 0, 'TMP8')
            self._if('TMP8', sin_v)
            self._eq_val('TMP7', 3, 'TMP8')
            self._if('TMP8', sin_v)
            # si V es nombre/cadena vacia, tambien Off
            self._act_get(A_V_LEN, 'TMP8')
            self._zero('TMP8', 'TMP9')
            self._act_get(A_V_TIPO, 'TMP7')
            self._eq_val('TMP7', 0, 'TMP8')
            def nada():
                # ya cubierto si tipo 0; para len 0 y tipo 1/2 usar Off
                self._put('AP_DES_H', H_OFF)
                self._put('AP_DES_L', LEN_OFF)
                self._act_const(A_ESTADO_FUENTE, 3)
            self._if('TMP8', lambda: None)
            self._eq_val('TMP7', 1, 'TMP8')
            def vacio_n():
                self._zero('TMP8', 'TMP9')
                def es0():
                    self._put('AP_DES_H', H_OFF)
                    self._put('AP_DES_L', LEN_OFF)
                    self._act_const(A_ESTADO_FUENTE, 3)
                self._if('TMP9', es0)
            self._if('TMP8', vacio_n)
        self._if('TMP6', con_as)
        self._act_get(A_AS_HAS, 'TMP6')
        self._if_zero('TMP6', sin_as)
        self._act_set(A_ESTADO_HASH, 'AP_DES_H')
        self._act_set(A_ESTADO_LEN, 'AP_DES_L')
        # recorrer dict
        self._copy(dstart, 'SC_POS')
        self._inc('SC_POS', 2)
        b.set(self.c['SC_F'], 1)
        def cuerpo():
            self._clear('SC_F')
            self._lt('SC_POS', dend, 'SC_T1')
            def dentro():
                self._leer('SC_POS', 'SC_C')
                self._inc('SC_POS', 1)
                self._eq_val('SC_C', 47, 'SC_T2')
                def clave():
                    # SC_POS apunta tras '/' -> POS en la '/' para _leer_nombre
                    self._copy('SC_POS', 'POS')
                    self._dec('POS', 1)
                    self._leer_nombre(T_SCRATCH, CAP_SCRATCH, 'SAVE0', 'SAVE1')
                    self._copy('POS', 'SC_POS')
                    # SAVE0 len, SAVE1 hash de la clave
                    self._ws('POS')
                    self._read_pos_byte('T0')
                    self._es_digito('T0', 'FLAG')
                    def ref():
                        self._parsear_ref('POS', 'OBJ', 'OK1')
                        def okref():
                            self._resolver('OBJ', 'OFF', 'OK2')
                            def form_ok():
                                # primer estado
                                self._eq_val('AP_FOUND', 0, 'TMP5')
                                def primero():
                                    self._copy('OBJ', 'AP_FIRST_OBJ')
                                    self._copy('OFF', 'AP_FIRST_OFF')
                                    self._copy('SAVE1', 'AP_FIRST_H')
                                    self._copy('SAVE0', 'AP_FIRST_L')
                                    self._put('AP_FOUND', 1)
                                self._if('TMP5', primero)
                                # ¿coincide con deseado?
                                self._eq('SAVE1', 'AP_DES_H', 'TMP6')
                                self._eq('SAVE0', 'AP_DES_L', 'TMP7')
                                self._and('TMP6', 'TMP7', 'TMP8')
                                self._act_get(A_AP_N_CHOSEN, 'TMP9')
                                self._zero('TMP9', 'TMP5')
                                self._and('TMP8', 'TMP5', 'TMP8')
                                def elige():
                                    self._copy('OBJ', 'A_AP_N_TOBJ') if False else None
                                    self._act_set(A_AP_N_OBJ, 'OBJ')
                                    self._act_set(A_AP_N_OFF, 'OFF')
                                    self._act_set(A_AP_N_STATE, 'SAVE1')
                                    self._act_set(A_AP_N_STATE_LEN, 'SAVE0')
                                    self._act_const(A_AP_N_CHOSEN, 1)
                                self._if('TMP8', elige)
                                # guardar Off
                                self._eq_val('SAVE1', H_OFF, 'TMP6')
                                self._eq_val('SAVE0', LEN_OFF, 'TMP7')
                                self._and('TMP6', 'TMP7', 'TMP8')
                                self._eq_val('AP_OFF_HAS', 0, 'TMP5')
                                self._and('TMP8', 'TMP5', 'TMP8')
                                def guarda_off():
                                    self._copy('OBJ', 'AP_OFF_OBJ')
                                    self._copy('OFF', 'AP_OFF_OFF')
                                    self._put('AP_OFF_HAS', 1)
                                self._if('TMP8', guarda_off)
                                b.set(self.c['SC_F'], 1)
                            self._if('OK2', form_ok)
                        self._if('OK1', okref)
                    self._if('FLAG', ref)
                    self._eq_val('FLAG', 0, 'TMP4')
                    def no_ref():
                        self._skip_token_simple()
                        b.set(self.c['SC_F'], 1)
                    self._if('TMP4', no_ref)
                self._if('SC_T2', clave)
                self._eq_val('SC_C', 47, 'SC_T2')
                self._not('SC_T2', 'TMP4')
                def sigue():
                    b.set(self.c['SC_F'], 1)
                self._if('TMP4', sigue)
            self._if('SC_T1', dentro)
        b.while_(self.c['SC_F'], cuerpo)
        # si no elegido: Off, si no primero
        self._act_get(A_AP_N_CHOSEN, 'TMP6')
        def no_elegido():
            self._eq_val('AP_OFF_HAS', 1, 'TMP7')
            def usa_off():
                self._act_set(A_AP_N_OBJ, 'AP_OFF_OBJ')
                self._act_set(A_AP_N_OFF, 'AP_OFF_OFF')
                self._act_set(A_AP_N_STATE, 'AP_DES_H') if False else None
                self._put('TMP6', H_OFF)
                self._act_set(A_AP_N_STATE, 'TMP6')
                self._put('TMP6', LEN_OFF)
                self._act_set(A_AP_N_STATE_LEN, 'TMP6')
                self._act_const(A_AP_N_CHOSEN, 1)
            self._if('TMP7', usa_off)
            self._act_get(A_AP_N_CHOSEN, 'TMP8')
            self._eq_val('AP_FOUND', 1, 'TMP9')
            self._zero('TMP8', 'TMP5')
            self._and('TMP9', 'TMP5', 'TMP9')
            def usa_primero():
                self._act_set(A_AP_N_OBJ, 'AP_FIRST_OBJ')
                self._act_set(A_AP_N_OFF, 'AP_FIRST_OFF')
                self._act_set(A_AP_N_STATE, 'AP_FIRST_H')
                self._act_set(A_AP_N_STATE_LEN, 'AP_FIRST_L')
                self._act_const(A_AP_N_CHOSEN, 1)
            self._if('TMP9', usa_primero)
        self._if_zero('TMP6', no_elegido)
        self._copy('AP_DES_H', 'TMP6')
        self._act_set(A_ESTADO_HASH, 'AP_DES_H')
        self._act_set(A_ESTADO_LEN, 'AP_DES_L')
        self._put('AP_FOUND', 0)
        self._put('AP_OFF_HAS', 0)

    def _parsear_bm(self):
        """Lee /BM (nombre o array de nombres) y lo mapea a id 0..15."""
        b = self.b
        self._ws('POS')
        self._read_pos_byte('T0')
        self._act_const(A_BM, 0)
        self._eq_val('T0', 47, 'FLAG')
        def nombre():
            self._leer_nombre(T_SCRATCH, CAP_SCRATCH, 'SAVE0', 'SAVE1')
            self._mapear_codigo(BM_TABLA, 'SAVE0', 'SAVE1', 'SAVE2')
            self._act_set(A_BM, 'SAVE2')
        self._if('FLAG', nombre)
        self._eq_val('T0', 91, 'FLAG')
        def array():
            self._inc('POS', 1)
            b.set(self.c['FLAG2'], 1)
            def paso():
                self._clear('FLAG2')
                self._ws('POS')
                self._read_pos_byte('T0')
                self._eq_val('T0', 93, 'TMP9')
                def fin():
                    self._inc('POS', 1)
                self._if('TMP9', fin)
                self._eq_val('T0', 93, 'TMP8')
                def dentro():
                    self._eq_val('T0', 47, 'TMP7')
                    def nom():
                        self._leer_nombre(T_SCRATCH, CAP_SCRATCH,
                                          'SAVE0', 'SAVE1')
                        self._mapear_codigo(BM_TABLA, 'SAVE0', 'SAVE1', 'SAVE2')
                        self._eq_val('SAVE2', 0, 'TMP6')
                        def pon():
                            self._act_set(A_BM, 'SAVE2')
                        self._if_zero('TMP6', pon)
                    self._if('TMP7', nom)
                    self._eq_val('T0', 47, 'TMP7')
                    def otro():
                        self._skip_token_simple()
                    self._if_zero('TMP7', otro)
                    b.set(self.c['FLAG2'], 1)
                self._if_zero('TMP9', dentro)
            b.while_(self.c['FLAG2'], paso)
        self._if('FLAG', array)

    def _oc_vis_an(self, out_name):
        """Lee la visibilidad OCG del offset en AN_OFF -> celda AN out_name."""
        b = self.b
        b.clear(self.p.c['OFF'])
        b.copy(self.c['OFF'], self.p.c['OFF'], self.c['Z0'])
        self.p.emitir_ocg_vis_objeto('OFF', 'OCG_VIS')
        self._clear(out_name)
        b.copy(self.p.c['OCG_VIS'], self.c[out_name], self.c['Z0'])

    def _oc_eval_refs_array(self, policy_cell):
        """POS en '[' de refs OCG; evalua visibilidad segun politica en ACT.

        policy: 1 AnyOn, 2 AllOn, 3 AnyOff, 4 AllOff.  Deja resultado en
        A_OC_TMP1.
        """
        b = self.b
        self._inc('POS', 1)
        # inicial: AnyOn -> 0 ; resto -> 1
        self._act_get(policy_cell, 'TMP0')
        self._eq_val('TMP0', 1, 'TMP1')
        def ini0():
            self._act_const(A_OC_TMP1, 0)
        def ini1():
            self._act_const(A_OC_TMP1, 1)
        self._if('TMP1', ini0)
        self._if_zero('TMP1', ini1)
        b.set(self.c['FLAG2'], 1)
        def paso():
            self._clear('FLAG2')
            self._ws('POS')
            self._read_pos_byte('T0')
            self._eq_val('T0', 93, 'TMP9')
            def fin():
                self._inc('POS', 1)
            self._if('TMP9', fin)
            self._eq_val('T0', 93, 'TMP8')
            def dentro():
                self._es_digito('T0', 'TMP7')
                def esref():
                    self._parsear_ref('POS', 'OBJ', 'OK1')
                    def okr():
                        self._resolver('OBJ', 'OFF', 'OK2')
                        def vis():
                            self._oc_vis_an('TMP7')
                            # aplicar politica (policy en ACT A_OC_TMP0)
                            self._act_get(policy_cell, 'TMP6')
                            for cod in (1, 2, 3, 4):
                                self._eq_val('TMP6', cod, 'TMP5')
                                def comb(cod=cod):
                                    self._act_get(A_OC_TMP1, 'TMP4')
                                    if cod == 1:
                                        self._or('TMP4', 'TMP7', 'TMP4')
                                    elif cod == 2:
                                        self._and('TMP4', 'TMP7', 'TMP4')
                                    elif cod == 3:
                                        self._not('TMP7', 'TMP3')
                                        self._or('TMP4', 'TMP3', 'TMP4')
                                    else:
                                        self._not('TMP7', 'TMP3')
                                        self._and('TMP4', 'TMP3', 'TMP4')
                                    self._act_set(A_OC_TMP1, 'TMP4')
                                self._if('TMP5', comb)
                        self._if('OK2', vis)
                    self._if('OK1', okr)
                    self._eq_val('OK1', 0, 'TMP6')
                    def mal():
                        self._inc('POS', 1)
                    self._if('TMP6', mal)
                self._if('TMP7', esref)
                self._eq_val('T0', 93, 'TMP7')
                self._eq_val('T0', 93, 'TMP6')
                self._not('TMP6', 'TMP6')
                self._and('TMP7', 'TMP6', 'TMP7')
                self._es_digito('T0', 'TMP6')
                self._or('TMP7', 'TMP6', 'TMP7')
                def otro():
                    self._skip_token_simple()
                self._if_zero('TMP7', otro)
                b.set(self.c['FLAG2'], 1)
            self._if_zero('TMP9', dentro)
        b.while_(self.c['FLAG2'], paso)

    def _parsear_oc(self):
        """Evalua /OC de la anotacion (OCG o OCMD) con la tabla OCG runtime."""
        b = self.b
        self._act_const(A_OC_VIS, 1)
        self._ws('POS')
        self._read_pos_byte('T0')
        self._es_digito('T0', 'FLAG')
        def ref():
            self._parsear_ref('POS', 'OBJ', 'OK1')
            def ok():
                self._resolver('OBJ', 'OFF', 'OK2')
                def res():
                    self._localizar_dict('OFF', 'DSTART', 'DEND', 'FLAG2')
                    def dict_ok():
                        self._buscar_clave(b'/OCGs', 'DSTART', 'DEND',
                                           'VALPOS', 'FOUND')
                        def hay_ocgs():
                            # guardar VALPOS (array /OCGs) en A_OC_TMP3
                            self._act_set(A_OC_TMP3, 'VALPOS')
                            # politica en A_OC_TMP0 (AnyOn=1 por defecto)
                            self._act_const(A_OC_TMP0, 1)
                            self._buscar_clave(b'/P', 'DSTART', 'DEND',
                                               'VALPOS', 'FOUND')
                            def pol():
                                self._copy('VALPOS', 'POS')
                                self._leer_nombre(T_SCRATCH, CAP_SCRATCH,
                                                  'SAVE0', 'SAVE1')
                                for h, l, cod in (
                                        (_h8('AnyOn'), 5, 1),
                                        (_h8('AllOn'), 5, 2),
                                        (_h8('AnyOff'), 6, 3),
                                        (_h8('AllOff'), 6, 4)):
                                    self._eq_val('SAVE1', h, 'TMP2')
                                    self._eq_val('SAVE0', l, 'TMP3')
                                    self._and('TMP2', 'TMP3', 'TMP4')
                                    def setp(cod=cod):
                                        self._act_const(A_OC_TMP0, cod)
                                    self._if('TMP4', setp)
                            self._if('FOUND', pol)
                            self._act_get(A_OC_TMP3, 'POS')
                            self._ws('POS')
                            self._read_pos_byte('T0')
                            self._eq_val('T0', 91, 'TMP0')
                            def arr():
                                self._oc_eval_refs_array(A_OC_TMP0)
                                self._act_get(A_OC_TMP1, 'TMP5')
                                self._act_set(A_OC_VIS, 'TMP5')
                            self._if('TMP0', arr)
                        def hay_ocgs_guardado():
                            self._act_get(A_OC_TMP2, 'TMP5')
                            self._if('TMP5', hay_ocgs)
                        self._act_set(A_OC_TMP2, 'FOUND')
                        self._if('FOUND', hay_ocgs_guardado)
                        def no_ocmd():
                            self._oc_vis_an('TMP6')
                            self._act_set(A_OC_VIS, 'TMP6')
                        self._act_get(A_OC_TMP2, 'TMP5')
                        self._eq_val('TMP5', 0, 'TMP5')
                        self._if('TMP5', no_ocmd)
                    self._if('FLAG2', dict_ok)
                self._if('OK2', res)
            self._if('OK1', ok)
        self._if('FLAG', ref)
        self._eq_val('FLAG', 0, 'TMP6')
        def dict_inline():
            self._eq_val('T0', 60, 'TMP7')
            def si_dict():
                self._copy('POS', 'OFF')
                self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
                def ok():
                    self._buscar_clave(b'/OCGs', 'DSTART', 'DEND',
                                       'VALPOS', 'FOUND')
                    def hay():
                        self._act_const(A_OC_TMP0, 1)
                        self._copy('VALPOS', 'POS')
                        self._ws('POS')
                        self._read_pos_byte('T0')
                        self._eq_val('T0', 91, 'TMP0')
                        def arr():
                            self._oc_eval_refs_array(A_OC_TMP0)
                            self._act_get(A_OC_TMP1, 'TMP5')
                            self._act_set(A_OC_VIS, 'TMP5')
                        self._if('TMP0', arr)
                    self._if('FOUND', hay)
                self._if('OK1', ok)
            self._if('TMP7', si_dict)
        self._if_zero('FLAG', dict_inline)

    def _parsear_array_coords_body(self, dst_base, max_coords):
        """POS tras '['; guarda hasta max_coords numeros en ACT[dst_base..]."""
        b = self.b
        self._put('AR_N', 0)
        self._put('AR_C', max_coords)
        b.set(self.c['FLAG2'], 1)
        def paso():
            self._clear('FLAG2')
            self._ws('POS')
            self._read_pos_byte('T0')
            self._eq_val('T0', 93, 'TMP9')
            def fin():
                self._inc('POS', 1)
            self._if('TMP9', fin)
            self._eq_val('T0', 93, 'TMP8')
            def dentro():
                self._lt('AR_N', 'AR_C', 'TMP7')
                def hay_sitio():
                    self._es_digito('T0', 'TMP6')
                    self._eq_val('T0', 45, 'TMP5')
                    self._or('TMP6', 'TMP5', 'TMP6')
                    self._eq_val('T0', 43, 'TMP5')
                    self._or('TMP6', 'TMP5', 'TMP6')
                    def num():
                        self._leer_numero(ESC_RECT, 2, 'SAVE0', 'SAVE1', 'SAVE2')
                        self._copy('AR_N', 'TMP4')
                        self._mul_const('TMP4', 'TMP3', 2)
                        self._copy('TMP3', 'TMP2')
                        self._add_const('TMP2', dst_base)
                        self._act_set_idx('TMP2', 'SAVE0')
                        self._add_const('TMP2', 1)
                        self._act_set_idx('TMP2', 'SAVE1')
                        self._inc('AR_N', 1)
                    self._if('TMP6', num)
                    self._if_zero('TMP6', self._skip_token_simple)
                def sobra():
                    self._skip_token_simple()
                self._if('TMP7', hay_sitio)
                self._if_zero('TMP7', sobra)
                b.set(self.c['FLAG2'], 1)
            self._if_zero('TMP9', dentro)
        b.while_(self.c['FLAG2'], paso)

    def _act_set_idx(self, idx_name, val_name):
        indice.escribir_idx(self.b, corredor=ACT_CORR, base=ACT_BASE,
                            idx=self.c[idx_name], val=self.c[val_name],
                            tmp=ACT_TMP)

    def _parsear_array_coords(self, dst_base, max_coords, count_campo=None):
        self._ws('POS')
        self._read_pos_byte('T0')
        self._eq_val('T0', 91, 'FLAG')
        def arr():
            self._inc('POS', 1)
            self._parsear_array_coords_body(dst_base, max_coords)
        self._if('FLAG', arr)
        if count_campo is not None:
            self._act_set(count_campo, 'AR_N')

    def _parsear_inklist(self):
        """Lee /InkList y guarda el primer trazo (hasta 16 puntos)."""
        b = self.b
        self._ws('POS')
        self._read_pos_byte('T0')
        self._eq_val('T0', 91, 'FLAG')
        def arr():
            self._inc('POS', 1)
            self._ws('POS')
            self._read_pos_byte('T0')
            self._eq_val('T0', 91, 'TMP0')
            def trazo():
                self._inc('POS', 1)
                self._parsear_array_coords_body(A_PT_BASE, 32)
                self._act_set(A_PTS_N, 'AR_N')
                b.set(self.c['FLAG2'], 1)
                def paso():
                    self._clear('FLAG2')
                    self._ws('POS')
                    self._read_pos_byte('T0')
                    self._eq_val('T0', 93, 'TMP9')
                    def fin():
                        self._inc('POS', 1)
                    self._if('TMP9', fin)
                    self._eq_val('T0', 93, 'TMP8')
                    def otro():
                        self._skip_token_simple()
                        b.set(self.c['FLAG2'], 1)
                    self._if_zero('TMP8', otro)
                b.while_(self.c['FLAG2'], paso)
            self._if('TMP0', trazo)
            def vacio():
                self._skip_token_simple()
            self._if_zero('TMP0', vacio)
        self._if('FLAG', arr)

    def _parsear_ap(self):
        self._copy('DSTART', 'OUTER_S')
        self._copy('DEND', 'OUTER_E')
        self._resolver_dict_valor()
        def hay():
            self._copy('OFF', 'AP_START')
            self._localizar_dict('OFF', 'AP_START', 'AP_END', 'OK1')
            def dentro():
                self._buscar_clave(b'/N', 'AP_START', 'AP_END', 'VALPOS', 'FOUND')
                def n():
                    self._act_const(A_AP_N_HAS, 1)
                    self._copy('VALPOS', 'TMP8')
                    self._act_set(A_AP_N_RAW_OFF, 'TMP8')
                    self._copy('VALPOS', 'POS')
                    self._ws('POS')
                    self._read_pos_byte('T0')
                    self._es_digito('T0', 'FLAG')
                    def ref():
                        self._parsear_ref('POS', 'OBJ', 'OK1')
                        def okref():
                            self._resolver('OBJ', 'OFF', 'OK2')
                            def resuelto():
                                # ¿Form unico? buscar /Subtype, /BBox o /Length
                                self._localizar_dict('OFF', 'DSTART', 'DEND', 'FLAG')
                                def dict_ok():
                                    self._put('KIND', 0)
                                    for clave in (b'/Subtype', b'/BBox', b'/Length'):
                                        self._buscar_clave(clave, 'DSTART', 'DEND',
                                                           'VALPOS', 'FOUND')
                                        def marca():
                                            self._put('KIND', 1)
                                        self._if('FOUND', marca)
                                    self._eq_val('KIND', 1, 'TMP6')
                                    def form_unico():
                                        self._act_set(A_AP_N_OBJ, 'OBJ')
                                        self._act_set(A_AP_N_OFF, 'OFF')
                                        self._act_const(A_AP_N_ES_DICT, 0)
                                        self._act_const(A_AP_N_CHOSEN, 1)
                                        self._act_const(A_AP_N_STATE, 0)
                                    def estados():
                                        self._parsear_estados('DSTART', 'DEND', 'OFF')
                                    self._if('TMP6', form_unico)
                                    self._if_zero('TMP6', estados)
                                self._if('FLAG', dict_ok)
                            self._if('OK2', resuelto)
                        self._if('OK1', okref)
                    self._if('FLAG', ref)
                    self._eq_val('FLAG', 0, 'TMP6')
                    def inline():
                        self._eq_val('T0', 60, 'TMP7')
                        def dict_inline():
                            self._dec('POS', 1)
                            self._copy('POS', 'OFF')
                            self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
                            def est():
                                self._parsear_estados('DSTART', 'DEND', 'OFF')
                            self._if('OK1', est)
                        self._if('TMP7', dict_inline)
                    self._if('TMP6', inline)
                self._if('FOUND', n)
                # /R y /D
                for clave, fhas, fobj, foff in ((b'/R', A_AP_R_HAS, A_AP_R_OBJ, A_AP_R_OFF),
                                                (b'/D', A_AP_D_HAS, A_AP_D_OBJ, A_AP_D_OFF)):
                    self._buscar_clave(clave, 'AP_START', 'AP_END', 'VALPOS', 'FOUND')
                    def sub(clave=clave, fhas=fhas, fobj=fobj, foff=foff):
                        self._act_const(fhas, 1)
                        self._copy('VALPOS', 'POS')
                        self._resolver_dict_valor()
                        def con_off():
                            self._act_set(fobj, 'OBJ')
                            self._act_set(foff, 'OFF')
                        self._if_zero('KIND', con_off)
                        def inline():
                            self._copy('VALPOS', 'TMP7')
                            self._act_const(fobj, 0)
                            self._act_set(foff, 'TMP7')
                        self._if('KIND', inline)
                    self._if('FOUND', sub)
            self._if('OK1', dentro)
        self._if('FLAG', hay)
        self._copy('OUTER_S', 'DSTART')
        self._copy('OUTER_E', 'DEND')

    # ------------------------------------------------------------------
    # Valores de campo: /V, /DV, /AS, /DA, /Opt, enteros, etc.
    # ------------------------------------------------------------------
    def _parsear_int_campo(self, campo):
        self._leer_numero(1, 0, 'SAVE0', 'SAVE1', 'SAVE2')
        def ok():
            self._act_set(campo, 'SAVE0')
        self._if('SAVE2', ok)

    def _parsear_texto_campo(self, slot_const, cap, flen, fhash):
        self._leer_texto_valor(slot_const, cap, 'SAVE0', 'SAVE1')
        self._act_set(flen, 'SAVE0')
        self._act_set(fhash, 'SAVE1')

    def _parsear_valor_v(self, slot_const, cap, ftipo, fhash, flen, fisoff):
        self._ws('POS')
        self._read_pos_byte('T0')
        self._clear('SAVE0')
        self._clear('SAVE1')
        self._put('SAVE2', 0)  # tipo
        self._eq_val('T0', 47, 'FLAG')
        def nom():
            self._leer_nombre(slot_const, cap, 'SAVE0', 'SAVE1')
            self._put('SAVE2', 1)
        self._if('FLAG', nom)
        self._eq_val('T0', 40, 'FLAG')
        def lit():
            self._inc('POS', 1)
            self._leer_cadena_literal(slot_const, cap, 'SAVE0', 'SAVE1')
            self._put('SAVE2', 2)
        self._if('FLAG', lit)
        self._eq_val('T0', 60, 'FLAG')
        def hexa():
            self._inc('POS', 1)
            self._leer_cadena_hex(slot_const, cap, 'SAVE0', 'SAVE1')
            self._put('SAVE2', 2)
        self._if('FLAG', hexa)
        self._eq_val('T0', 91, 'FLAG')
        def arr():
            self._inc('POS', 1)
            self._ws('POS')
            self._read_pos_byte('T0')
            self._eq_val('T0', 93, 'FLAG2')
            def hay():
                self._leer_texto_valor(slot_const, cap, 'SAVE0', 'SAVE1')
            self._if_zero('FLAG2', hay)
            # saltar hasta ']'
            self._put('FLAG2', 1)
            def salta():
                self._clear('FLAG2')
                self._ws('POS')
                self._read_pos_byte('T0')
                self._eq_val('T0', 93, 'TMP1')
                def fin():
                    self._inc('POS', 1)
                self._if('TMP1', fin)
                self._eq_val('T0', 93, 'TMP2')
                def otro():
                    self._skip_token_simple()
                    self._put('FLAG2', 1)
                self._if_zero('TMP2', otro)
            self.b.while_(self.c['FLAG2'], salta)
            self._put('SAVE2', 3)
        self._if('FLAG', arr)
        self._act_set(ftipo, 'SAVE2')
        self._act_set(fhash, 'SAVE1')
        self._act_set(flen, 'SAVE0')
        # is_off
        self._eq_val('SAVE1', H_OFF, 'TMP6')
        self._eq_val('SAVE0', LEN_OFF, 'TMP7')
        self._and('TMP6', 'TMP7', 'TMP8')
        def scierto():
            self._act_const(fisoff, 1)
        self._if('TMP8', scierto)
        self._eq_val('SAVE2', 0, 'TMP9')
        def sno():
            self._act_const(fisoff, 0)
        self._if('TMP9', sno)

    def _parsear_opt(self):
        self._ws('POS')
        self._read_pos_byte('T0')
        self._act_const(A_OPT_COUNT, 0)
        self._act_const(A_OPT_HASH, 0)
        self._act_const(A_OPT_LEN, 0)
        self._eq_val('T0', 91, 'FLAG')
        def arr():
            self._inc('POS', 1)
            self.b.set(self.c['FLAG2'], 1)
            def paso():
                self._clear('FLAG2')
                self._ws('POS')
                self._read_pos_byte('T0')
                self._eq_val('T0', 93, 'TMP9')
                def fin():
                    self._inc('POS', 1)
                self._if('TMP9', fin)
                self._eq_val('T0', 93, 'TMP8')
                def dentro():
                    self._act_get(A_OPT_COUNT, 'TMP6')
                    self._eq_val('TMP6', 0, 'TMP7')
                    def primero():
                        self._eq_val('T0', 91, 'TMP5')
                        def par():
                            self._inc('POS', 1)
                            self._ws('POS')
                            self._leer_texto_valor(T_OPT, CAP_OPT,
                                                   'SAVE0', 'SAVE1')
                            self._act_set(A_OPT_LEN, 'SAVE0')
                            self._act_set(A_OPT_HASH, 'SAVE1')
                            # saltar resto del par hasta ']'
                            self._put('TMP4', 1)
                            def sp():
                                self._clear('TMP4')
                                self._ws('POS')
                                self._read_pos_byte('T0')
                                self._eq_val('T0', 93, 'TMP3')
                                def fin():
                                    self._inc('POS', 1)
                                self._if('TMP3', fin)
                                self._eq_val('T0', 93, 'TMP2')
                                def otro():
                                    self._skip_token_simple()
                                    self._put('TMP4', 1)
                                self._if_zero('TMP2', otro)
                            self.b.while_(self.c['TMP4'], sp)
                        def cadena():
                            self._leer_texto_valor(T_OPT, CAP_OPT,
                                                   'SAVE0', 'SAVE1')
                            self._act_set(A_OPT_LEN, 'SAVE0')
                            self._act_set(A_OPT_HASH, 'SAVE1')
                        self._if('TMP5', par)
                        self._if_zero('TMP5', cadena)
                    self._if('TMP7', primero)
                    self._act_get(A_OPT_COUNT, 'TMP6')
                    self._eq_val('TMP6', 0, 'TMP7')
                    def resto():
                        self._skip_token_simple()
                    self._if_zero('TMP7', resto)
                    self._act_add(A_OPT_COUNT, 1)
                    self.b.set(self.c['FLAG2'], 1)
                self._if_zero('TMP9', dentro)
            self.b.while_(self.c['FLAG2'], paso)
        self._if('FLAG', arr)

    def _parserar_herencia(self):
        """Claves heredables de un nodo de campo (DSTART/DEND)."""
        # FT
        self._buscar_clave(b'/FT', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ft():
            self._copy('VALPOS', 'POS')
            self._leer_nombre(T_SCRATCH, CAP_SCRATCH, 'SAVE0', 'SAVE1')
            self._mapear_codigo(FT_TABLA, 'SAVE0', 'SAVE1', 'SAVE2')
            self._act_set(A_FT, 'SAVE2')
            self._act_const(A_FT_HERED, 1)
        self._if('FOUND', ft)
        # Ff
        self._buscar_clave(b'/Ff', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ff():
            self._copy('VALPOS', 'POS')
            self._parsear_int_campo(A_FF)
            self._act_const(A_FF_HERED, 1)
        self._if('FOUND', ff)
        # V
        self._buscar_clave(b'/V', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def v():
            self._copy('VALPOS', 'POS')
            self._parsear_valor_v(T_V, CAP_V, A_V_TIPO, A_V_HASH, A_V_LEN,
                                  A_V_IS_OFF)
        self._if('FOUND', v)
        # DV
        self._buscar_clave(b'/DV', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def dv():
            self._copy('VALPOS', 'POS')
            self._parsear_texto_campo(T_DV, CAP_DV, A_DV_LEN, A_DV_HASH)
        self._if('FOUND', dv)
        # DA
        self._buscar_clave(b'/DA', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def da():
            self._copy('VALPOS', 'POS')
            self._parsear_texto_campo(T_DA, CAP_DA, A_DA_LEN, A_DA_HASH)
            self._act_const(A_DA_FUENTE, 1)
        self._if('FOUND', da)
        # Q
        self._buscar_clave(b'/Q', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def q():
            self._copy('VALPOS', 'POS')
            self._parsear_int_campo(A_Q)
        self._if('FOUND', q)
        # MaxLen
        self._buscar_clave(b'/MaxLen', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ml():
            self._copy('VALPOS', 'POS')
            self._parsear_int_campo(A_MAXLEN)
        self._if('FOUND', ml)
        # Opt
        self._buscar_clave(b'/Opt', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def opt():
            self._copy('VALPOS', 'POS')
            self._parsear_opt()
        self._if('FOUND', opt)
        # T
        self._buscar_clave(b'/T', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def t():
            self._copy('VALPOS', 'POS')
            self._parsear_texto_campo(T_T, CAP_T, A_T_LEN, A_T_HASH)
        self._if('FOUND', t)

    def _parserar_propias(self):
        """Todas las claves de la anotacion actual (DSTART/DEND)."""
        # Subtype
        self._buscar_clave(b'/Subtype', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def st():
            self._copy('VALPOS', 'POS')
            self._leer_nombre(T_SCRATCH, CAP_SCRATCH, 'SAVE0', 'SAVE1')
            self._mapear_codigo(SUBTIPO_TABLA, 'SAVE0', 'SAVE1', 'SAVE2')
            self._act_set(A_SUBTIPO, 'SAVE2')
        self._if('FOUND', st)
        # F
        self._buscar_clave(b'/F', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ff():
            self._copy('VALPOS', 'POS')
            self._parsear_int_campo(A_F)
        self._if('FOUND', ff)
        # Rect
        self._buscar_clave(b'/Rect', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def rect():
            self._copy('VALPOS', 'POS')
            self._parsear_rect()
        self._if('FOUND', rect)
        # T, TU, Contents, Name
        for clave, slot, cap, flen, fhash in (
                (b'/T', T_T, CAP_T, A_T_LEN, A_T_HASH),
                (b'/TU', T_TU, CAP_TU, A_TU_LEN, A_TU_HASH),
                (b'/Contents', T_CONTENTS, CAP_CONTENTS, A_CONTENTS_LEN, A_CONTENTS_HASH),
                (b'/Name', T_NAME, CAP_NAME, A_NAME_LEN, A_NAME_HASH)):
            self._buscar_clave(clave, 'DSTART', 'DEND', 'VALPOS', 'FOUND')
            def txt(clave=clave, slot=slot, cap=cap, flen=flen, fhash=fhash):
                self._copy('VALPOS', 'POS')
                self._parsear_texto_campo(slot, cap, flen, fhash)
            self._if('FOUND', txt)
        # Rotate
        self._buscar_clave(b'/Rotate', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def rot():
            self._copy('VALPOS', 'POS')
            self._parsear_int_campo(A_ROTATE)
        self._if('FOUND', rot)
        # C, IC, CA
        self._buscar_clave(b'/C', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def c():
            self._copy('VALPOS', 'POS')
            self._parsear_color(A_C_N, [A_C0, A_C1, A_C2, A_C3])
        self._if('FOUND', c)
        self._buscar_clave(b'/IC', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ic():
            self._copy('VALPOS', 'POS')
            self._parsear_color(A_IC_N, [A_IC0, A_IC1, A_IC2, A_IC3])
        self._if('FOUND', ic)
        self._buscar_clave(b'/CA', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ca():
            self._copy('VALPOS', 'POS')
            self._leer_numero(ESC_COLOR, 3, 'SAVE0', 'SAVE1', 'SAVE2')
            self._act_set(A_CA, 'SAVE0')
        self._if('FOUND', ca)
        # DA
        self._buscar_clave(b'/DA', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def da():
            self._copy('VALPOS', 'POS')
            self._parsear_texto_campo(T_DA, CAP_DA, A_DA_LEN, A_DA_HASH)
            self._act_const(A_DA_FUENTE, 1)
        self._if('FOUND', da)
        # BS, Border, MK
        self._buscar_clave(b'/BS', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def bs():
            self._act_const(A_BS_HAS, 1)
            self._copy('VALPOS', 'POS')
            self._parsear_bs()
        self._if('FOUND', bs)
        self._buscar_clave(b'/Border', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def border():
            self._act_const(A_BORDER_HAS, 1)
            self._copy('VALPOS', 'POS')
            self._parsear_border()
        self._if('FOUND', border)
        self._buscar_clave(b'/MK', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def mk():
            self._copy('VALPOS', 'POS')
            self._parsear_mk()
        self._if('FOUND', mk)
        # FT/Ff/Q/MaxLen/Opt heredables propios
        self._buscar_clave(b'/FT', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ft():
            self._copy('VALPOS', 'POS')
            self._leer_nombre(T_SCRATCH, CAP_SCRATCH, 'SAVE0', 'SAVE1')
            self._mapear_codigo(FT_TABLA, 'SAVE0', 'SAVE1', 'SAVE2')
            self._act_set(A_FT, 'SAVE2')
            self._act_const(A_FT_HERED, 0)
        self._if('FOUND', ft)
        self._buscar_clave(b'/Ff', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ff():
            self._copy('VALPOS', 'POS')
            self._parsear_int_campo(A_FF)
            self._act_const(A_FF_HERED, 0)
        self._if('FOUND', ff)
        self._buscar_clave(b'/Q', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def q():
            self._copy('VALPOS', 'POS')
            self._parsear_int_campo(A_Q)
        self._if('FOUND', q)
        self._buscar_clave(b'/MaxLen', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ml():
            self._copy('VALPOS', 'POS')
            self._parsear_int_campo(A_MAXLEN)
        self._if('FOUND', ml)
        self._buscar_clave(b'/Opt', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def opt():
            self._copy('VALPOS', 'POS')
            self._parsear_opt()
        self._if('FOUND', opt)
        # AS
        self._buscar_clave(b'/AS', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def as_():
            self._copy('VALPOS', 'POS')
            self._leer_nombre(T_AS, CAP_AS, 'SAVE0', 'SAVE1')
            self._act_set(A_AS_LEN, 'SAVE0')
            self._act_set(A_AS_HASH, 'SAVE1')
            self._act_const(A_AS_HAS, 1)
            self._eq_val('SAVE1', H_OFF, 'TMP6')
            self._eq_val('SAVE0', LEN_OFF, 'TMP7')
            self._and('TMP6', 'TMP7', 'TMP8')
            def scierto():
                self._act_const(A_AS_IS_OFF, 1)
            self._if('TMP8', scierto)
        self._if('FOUND', as_)
        # V y DV
        self._buscar_clave(b'/V', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def v():
            self._copy('VALPOS', 'POS')
            self._parsear_valor_v(T_V, CAP_V, A_V_TIPO, A_V_HASH, A_V_LEN,
                                  A_V_IS_OFF)
        self._if('FOUND', v)
        self._buscar_clave(b'/DV', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def dv():
            self._copy('VALPOS', 'POS')
            self._parsear_texto_campo(T_DV, CAP_DV, A_DV_LEN, A_DV_HASH)
        self._if('FOUND', dv)
        # /BM, /OC, /L, /Vertices, /QuadPoints, /InkList
        self._buscar_clave(b'/BM', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def bm():
            self._copy('VALPOS', 'POS')
            self._parsear_bm()
        self._if('FOUND', bm)
        self._buscar_clave(b'/OC', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def oc():
            self._copy('VALPOS', 'POS')
            self._parsear_oc()
        self._if('FOUND', oc)
        self._buscar_clave(b'/L', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def l_():
            self._copy('VALPOS', 'POS')
            self._parsear_array_coords(A_L_BASE, 4, A_L_N)
        self._if('FOUND', l_)
        for clave, campo_n in ((b'/Vertices', A_PTS_N),
                               (b'/QuadPoints', A_PTS_N)):
            self._buscar_clave(clave, 'DSTART', 'DEND', 'VALPOS', 'FOUND')
            def pts(campo_n=campo_n):
                self._copy('VALPOS', 'POS')
                self._parsear_array_coords(A_PT_BASE, 32, campo_n)
            self._if('FOUND', pts)
        self._buscar_clave(b'/InkList', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ink():
            self._copy('VALPOS', 'POS')
            self._parsear_inklist()
        self._if('FOUND', ink)
        # AP al final (necesita AS/V)
        self._buscar_clave(b'/AP', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def ap():
            self._copy('VALPOS', 'POS')
            self._parsear_ap()
        self._if('FOUND', ap)

    # ------------------------------------------------------------------
    # Adquisicion: /AcroForm (/Fields,/Kids,/NeedAppearances,/DA,/DR,/Q...)
    # ------------------------------------------------------------------
    def _empujar_cola_af(self, off_name):
        self._eq_val('AF_QT', 32, 'TMP6')
        def hay():
            self._copy('AF_QT', 'TMP5')
            self._af_set('TMP5', off_name)
            self._inc('AF_QT', 1)
        self._if_zero('TMP6', hay)

    def _emitir_acroform(self):
        self._put('HAS_ACRO', 0)
        self._put('NEEDAPP', 0)
        self._put('AF_Q', 0)
        self._put('AF_FT', 0)
        self._put('AF_FF', 0)
        self._put('AF_DA_LEN', 0)
        self._put('AF_DA_HASH', 0)
        self._put('AF_DR_OFF', 0)
        self._put('AF_DR_HAS', 0)
        self._put('AF_FIELDS', 0)
        self._put('AF_QH', 0)
        self._put('AF_QT', 0)
        self._put('AF_PROC', 0)
        self.b.clear(self.c['OBJ'])
        self.b.copy(self.p.c['ROOT'], self.c['OBJ'], self.c['Z0'])
        self._resolver('OBJ', 'OFF', 'OK1')
        def con_root():
            self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
            def dict_ok():
                self._buscar_clave(b'/AcroForm', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
                def hay_af():
                    self._copy('VALPOS', 'POS')
                    self._resolver_dict_valor()
                    def con_off():
                        self._put('HAS_ACRO', 1)
                        self._copy('OFF', 'AF_OFF')
                        self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
                        def dentro():
                            # NeedAppearances
                            self._buscar_clave(b'/NeedAppearances', 'DSTART', 'DEND',
                                               'VALPOS', 'FOUND')
                            def na():
                                self._copy('VALPOS', 'POS')
                                self._ws('POS')
                                self._read_pos_byte('T0')
                                self._eq_val('T0', 116, 'TMP0')  # 't'
                                self._put('NEEDAPP', 1)
                                self._if_zero('TMP0', lambda: self._put('NEEDAPP', 0))
                            self._if('FOUND', na)
                            # DA
                            self._buscar_clave(b'/DA', 'DSTART', 'DEND',
                                               'VALPOS', 'FOUND')
                            def da():
                                self._copy('VALPOS', 'POS')
                                self._leer_texto_valor(T_AF_DA, CAP_AF_DA,
                                                       'SAVE0', 'SAVE1')
                                self._copy('SAVE0', 'AF_DA_LEN')
                                self._copy('SAVE1', 'AF_DA_HASH')
                            self._if('FOUND', da)
                            # DR
                            self._buscar_clave(b'/DR', 'DSTART', 'DEND',
                                               'VALPOS', 'FOUND')
                            def dr():
                                self._copy('VALPOS', 'POS')
                                self._resolver_dict_valor()
                                self._copy('FLAG', 'AF_DR_HAS')
                                self._copy('OFF', 'AF_DR_OFF')
                            self._if('FOUND', dr)
                            # Q
                            self._buscar_clave(b'/Q', 'DSTART', 'DEND',
                                               'VALPOS', 'FOUND')
                            def q():
                                self._copy('VALPOS', 'POS')
                                self._leer_numero(1, 0, 'SAVE0', 'SAVE1', 'SAVE2')
                                self._copy('SAVE0', 'AF_Q')
                            self._if('FOUND', q)
                            # FT
                            self._buscar_clave(b'/FT', 'DSTART', 'DEND',
                                               'VALPOS', 'FOUND')
                            def ft():
                                self._copy('VALPOS', 'POS')
                                self._leer_nombre(T_SCRATCH, CAP_SCRATCH,
                                                  'SAVE0', 'SAVE1')
                                self._mapear_codigo(FT_TABLA, 'SAVE0', 'SAVE1', 'SAVE2')
                                self._copy('SAVE2', 'AF_FT')
                            self._if('FOUND', ft)
                            # Ff
                            self._buscar_clave(b'/Ff', 'DSTART', 'DEND',
                                               'VALPOS', 'FOUND')
                            def ff():
                                self._copy('VALPOS', 'POS')
                                self._leer_numero(1, 0, 'SAVE0', 'SAVE1', 'SAVE2')
                                self._copy('SAVE0', 'AF_FF')
                            self._if('FOUND', ff)
                            # Fields (se hace al final porque usa DSTART/DEND)
                            self._buscar_clave(b'/Fields', 'DSTART', 'DEND',
                                               'VALPOS', 'FOUND')
                            def fields():
                                self._copy('VALPOS', 'POS')
                                self._ws('POS')
                                self._read_pos_byte('T0')
                                self._eq_val('T0', 91, 'FLAG')
                                def arr():
                                    self._inc('POS', 1)
                                    self.b.set(self.c['FLAG2'], 1)
                                    def paso():
                                        self._clear('FLAG2')
                                        self._ws('POS')
                                        self._read_pos_byte('T0')
                                        self._eq_val('T0', 93, 'TMP9')
                                        def fin():
                                            self._inc('POS', 1)
                                        self._if('TMP9', fin)
                                        self._eq_val('T0', 93, 'TMP8')
                                        def dentro():
                                            self._es_digito('T0', 'TMP7')
                                            def esref():
                                                self._parsear_ref('POS', 'OBJ', 'OK1')
                                                def ok():
                                                    self._resolver('OBJ', 'OFF', 'OK2')
                                                    def hay():
                                                        self._empujar_cola_af('OFF')
                                                    self._if('OK2', hay)
                                                self._if('OK1', ok)
                                                self._eq_val('OK1', 0, 'TMP6')
                                                def mal():
                                                    self._inc('POS', 1)
                                                self._if('TMP6', mal)
                                            self._if('TMP7', esref)
                                            self._eq_val('T0', 60, 'TMP7')
                                            def inline_dict():
                                                self._copy('POS', 'OFF')
                                                self._empujar_cola_af('OFF')
                                                self._localizar_dict('OFF', 'DSTART',
                                                                     'DEND', 'OK1')
                                                def ok():
                                                    self._copy('DEND', 'POS')
                                                self._if('OK1', ok)
                                                def mal():
                                                    self._skip_token_simple()
                                                self._if_zero('OK1', mal)
                                            self._if('TMP7', inline_dict)
                                            self._eq_val('T0', 60, 'TMP7')
                                            self._eq_val('T0', 91, 'TMP6')
                                            self._or('TMP7', 'TMP6', 'TMP7')
                                            self._es_digito('T0', 'TMP6')
                                            self._or('TMP7', 'TMP6', 'TMP7')
                                            def otro():
                                                self._skip_token_simple()
                                            self._if_zero('TMP7', otro)
                                            self.b.set(self.c['FLAG2'], 1)
                                        self._if_zero('TMP9', dentro)
                                    self.b.while_(self.c['FLAG2'], paso)
                                self._if('FLAG', arr)
                            if not getattr(self, 'debug_sin_fields', False):
                                self._if('FOUND', fields)
                            # procesar cola (Fields y Kids, presupuesto 64 campos)
                            self.b.set(self.c['FLAG2'], 1)
                            def cola_paso():
                                self._clear('FLAG2')
                                self._lt('AF_QH', 'AF_QT', 'TMP0')
                                self._eq_val('AF_PROC', 64, 'TMP1')
                                self._not('TMP1', 'TMP2')
                                self._and('TMP0', 'TMP2', 'TMP3')
                                def procesa():
                                    self._af_get('AF_QH', 'OFF')
                                    self._inc('AF_QH', 1)
                                    self._inc('AF_PROC', 1)
                                    self._inc('AF_FIELDS', 1)
                                    self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
                                    def d_ok():
                                        self._buscar_clave(b'/Kids', 'DSTART', 'DEND',
                                                           'VALPOS', 'FOUND')
                                        def kids():
                                            self._copy('VALPOS', 'POS')
                                            self._ws('POS')
                                            self._read_pos_byte('T0')
                                            self._eq_val('T0', 91, 'FLAG')
                                            def arr():
                                                self._inc('POS', 1)
                                                self.b.set(self.c['FLAG'], 1)
                                                def paso2():
                                                    self._clear('FLAG')
                                                    self._ws('POS')
                                                    self._read_pos_byte('T0')
                                                    self._eq_val('T0', 93, 'TMP9')
                                                    def fin():
                                                        self._inc('POS', 1)
                                                    self._if('TMP9', fin)
                                                    self._eq_val('T0', 93, 'TMP8')
                                                    def dentro2():
                                                        self._es_digito('T0', 'TMP7')
                                                        def esref():
                                                            self._parsear_ref('POS', 'OBJ', 'OK1')
                                                            def ok():
                                                                self._resolver('OBJ', 'OFF', 'OK2')
                                                                def hay():
                                                                    self._empujar_cola_af('OFF')
                                                                self._if('OK2', hay)
                                                            self._if('OK1', ok)
                                                            self._eq_val('OK1', 0, 'TMP6')
                                                            def mal():
                                                                self._inc('POS', 1)
                                                            self._if('TMP6', mal)
                                                        self._if('TMP7', esref)
                                                        self._eq_val('T0', 60, 'TMP7')
                                                        self._eq_val('T0', 91, 'TMP6')
                                                        self._or('TMP7', 'TMP6', 'TMP7')
                                                        self._es_digito('T0', 'TMP6')
                                                        self._or('TMP7', 'TMP6', 'TMP7')
                                                        def otro():
                                                            self._skip_token_simple()
                                                        self._if_zero('TMP7', otro)
                                                        self.b.set(self.c['FLAG'], 1)
                                                    self._if_zero('TMP9', dentro2)
                                                self.b.while_(self.c['FLAG'], paso2)
                                            self._if('FLAG', arr)
                                        self._if('FOUND', kids)
                                    self._if('OK1', d_ok)
                                    self.b.set(self.c['FLAG2'], 1)
                                self._if('TMP3', procesa)
                            if not getattr(self, 'debug_sin_cola', False):
                                self.b.while_(self.c['FLAG2'], cola_paso)
                        self._if('OK1', dentro)
                    self._if('FLAG', con_off)
                self._if('FOUND', hay_af)
            self._if('OK1', dict_ok)
        self._if('OK1', con_root)

    # ------------------------------------------------------------------
    # Adquisicion: /Annots de la pagina
    # ------------------------------------------------------------------
    def _localizar_corchete(self):
        """Avanza POS hasta el primer '[' (presupuesto 64 bytes)."""
        self._put('CNT', 0)
        self.b.set(self.c['FLAG'], 1)
        def paso():
            self._clear('FLAG')
            self._eq_val('CNT', 64, 'TMP0')
            self._if('TMP0', lambda: None)
            self._eq_val('CNT', 64, 'TMP0')
            def sigue():
                self._read_pos_byte('T0')
                self._eq_val('T0', 91, 'TMP1')
                def found():
                    pass
                self._if('TMP1', lambda: None)
                self._inc('POS', 1)
                self._eq_val('T0', 91, 'TMP1')
                def no_avanza():
                    pass
                self._if_zero('TMP1', lambda: (self._inc('CNT', 1),
                                               self.b.set(self.c['FLAG'], 1)))
                # si era '[' ya hemos avanzado POS por encima; corregir
                self._eq_val('T0', 91, 'TMP1')
                def atras():
                    self._dec('POS', 1)
                self._if('TMP1', atras)
            self._if_zero('TMP0', sigue)
        self.b.while_(self.c['FLAG'], paso)

    def _emitir_annots(self):
        self._put('NUM', 0)
        self._put('TRUNC', 0)
        self.b.clear(self.c['OFF'])
        self.b.copy(self.p.c['PAGEOFF'], self.c['OFF'], self.c['Z0'])
        self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
        def con_pagina():
            self._buscar_clave(b'/Annots', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
            def hay():
                self._copy('VALPOS', 'POS')
                self._ws('POS')
                self._read_pos_byte('T0')
                self._eq_val('T0', 91, 'FLAG')  # array directo
                def directo():
                    pass
                self._if('FLAG', directo)
                self._es_digito('T0', 'FLAG')
                def ref():
                    self._parsear_ref('POS', 'OBJ', 'OK1')
                    def ok():
                        self._resolver('OBJ', 'OFF', 'OK2')
                        def res():
                            self._copy('OFF', 'POS')
                            self._localizar_corchete()
                        self._if('OK2', res)
                    self._if('OK1', ok)
                self._if('FLAG', ref)
                # POS debe estar en '[' (directo o tras resolver ref)
                self._read_pos_byte('T0')
                self._eq_val('T0', 91, 'FLAG')
                self._not('FLAG', 'FLAG')
                # si no es '[', intentar localizar corchete (p.ej. objeto)
                self._eq_val('T0', 91, 'TMP0')
                def ya():
                    pass
                self._if_zero('TMP0', self._localizar_corchete)
                self._ws('POS')
                self._read_pos_byte('T0')
                self._eq_val('T0', 91, 'FLAG')
                def arr():
                    self._inc('POS', 1)
                    self.b.set(self.c['FLAG2'], 1)
                    def paso():
                        self._clear('FLAG2')
                        self._ws('POS')
                        self._read_pos_byte('T0')
                        self._eq_val('T0', 93, 'TMP9')
                        def fin():
                            self._inc('POS', 1)
                        self._if('TMP9', fin)
                        self._eq_val('T0', 93, 'TMP8')
                        def dentro():
                            self._eq_val('NUM', MAX_ANOT, 'TMP0')
                            def lleno():
                                self._put('TRUNC', 1)
                            self._if('TMP0', lleno)
                            self._eq_val('NUM', MAX_ANOT, 'TMP0')
                            def hay_sitio():
                                self._es_digito('T0', 'TMP7')
                                def esref():
                                    self._parsear_ref('POS', 'OBJ', 'OK1')
                                    def ok():
                                        self._resolver('OBJ', 'OFF', 'OK2')
                                        self._ref_set_raw('NUM', 0, 'OBJ')
                                        self._ref_set_raw('NUM', 1, 'OFF')
                                        self._ref_set_raw('NUM', 2, 'OK2')
                                        self._local_set('BVAL', 0)
                                        self._ref_set_raw('NUM', 3, 'BVAL')
                                        self._inc('NUM', 1)
                                    self._if('OK1', ok)
                                    self._eq_val('OK1', 0, 'TMP6')
                                    def mal():
                                        self._inc('POS', 1)
                                    self._if('TMP6', mal)
                                self._if('TMP7', esref)
                                self._eq_val('T0', 60, 'TMP7')
                                def dict_directo():
                                    self._local_set('BVAL', 0)
                                    self._ref_set_raw('NUM', 0, 'BVAL')
                                    self._copy('POS', 'OFF')
                                    self._ref_set_raw('NUM', 1, 'OFF')
                                    self._local_set('BVAL', 1)
                                    self._ref_set_raw('NUM', 2, 'BVAL')
                                    self._local_set('BVAL', 0)
                                    self._ref_set_raw('NUM', 3, 'BVAL')
                                    self._inc('NUM', 1)
                                    self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
                                    def avanza():
                                        self._copy('DEND', 'POS')
                                    self._if('OK1', avanza)
                                    def salta():
                                        self._skip_token_simple()
                                    self._if_zero('OK1', salta)
                                self._if('TMP7', dict_directo)
                                self._eq_val('T0', 60, 'TMP7')
                                self._es_digito('T0', 'TMP6')
                                self._or('TMP7', 'TMP6', 'TMP7')
                                def otro():
                                    self._skip_token_simple()
                                self._if_zero('TMP7', otro)
                                self.b.set(self.c['FLAG2'], 1)
                            self._if_zero('TMP0', hay_sitio)
                            self._eq_val('NUM', MAX_ANOT, 'TMP0')
                            def trunc_sigue():
                                pass
                            self._if('TMP0', lambda: None)
                        self._if_zero('TMP9', dentro)
                    self.b.while_(self.c['FLAG2'], paso)
                self._if('FLAG', arr)
            self._if('FOUND', hay)
        self._if('OK1', con_pagina)

    # ------------------------------------------------------------------
    # Carga de la anotacion actual (ACT + TXT)
    # ------------------------------------------------------------------
    def _cargar_actual(self):
        b = self.b
        # limpiar ACT[0..127]
        self._clear('BIDX')
        self._clear('BVAL')
        self._put('CNT', 192)
        def limpia():
            indice.escribir_idx(b, corredor=ACT_CORR, base=ACT_BASE,
                                idx=self.c['BIDX'], val=self.c['BVAL'],
                                tmp=ACT_TMP)
            self._inc('BIDX', 1)
            self._dec('CNT', 1)
        b.while_(self.c['CNT'], limpia)
        # leer ref actual
        self._copy('CUR', 'TMP0')  # indice de entrada
        self._ref_get_raw('CUR', 0, 'OBJ')
        self._ref_get_raw('CUR', 1, 'OFF')
        self._ref_get_raw('CUR', 2, 'SAVE0')  # valida
        self._ref_get_raw('CUR', 3, 'DIRECTO')
        self._act_set(A_OBJNUM, 'OBJ')
        self._act_set(A_OFFSET, 'OFF')
        self._act_set(A_DIRECTO, 'DIRECTO')
        self._act_const(A_VALIDA, 0)
        def valida():
            self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
            def dict_ok():
                # defaults de AcroForm
                self._copy('AF_FT', 'TMP6')
                self._act_set(A_FT, 'TMP6')
                self._copy('AF_FF', 'TMP6')
                self._act_set(A_FF, 'TMP6')
                self._copy('AF_Q', 'TMP6')
                self._act_set(A_Q, 'TMP6')
                self._copy('AF_DA_LEN', 'TMP6')
                self._act_set(A_DA_LEN, 'TMP6')
                self._copy('AF_DA_HASH', 'TMP6')
                self._act_set(A_DA_HASH, 'TMP6')
                self._act_const(A_DA_FUENTE, 2)
                self._act_const(A_OPT_COUNT, 0)
                self._act_const(A_MAXLEN, 0)
                self._act_const(A_CA, 1000)
                self._act_const(A_BM, 0)
                self._act_const(A_OC_VIS, 1)
                self._act_const(A_PTS_N, 0)
                self._act_const(A_L_N, 0)
                self._act_const(A_ROTATE, 0)
                # guardar rango de la anotacion
                self._copy('DSTART', 'AP_START')
                self._copy('DEND', 'AP_END')
                # 1) descubrir cadena /Parent (pila AF)
                self._put('PAR_COUNT', 0)
                self._put('PAR_TMP', 16)
                b.set(self.c['FLAG'], 1)
                def parent_paso():
                    self._clear('FLAG')
                    self._eq_val('PAR_TMP', 0, 'TMP9')
                    def no_mas():
                        pass
                    self._if('TMP9', lambda: None)
                    self._eq_val('PAR_TMP', 0, 'TMP9')
                    def busca():
                        self._buscar_clave(b'/Parent', 'DSTART', 'DEND',
                                           'VALPOS', 'FOUND')
                        def hay_p():
                            self._copy('VALPOS', 'POS')
                            self._parsear_ref('POS', 'PAR_OBJ', 'OK1')
                            def ok():
                                self._resolver('PAR_OBJ', 'PAR_OFF', 'OK2')
                                def res():
                                    self._copy('PAR_COUNT', 'TMP5')
                                    self._af_set('TMP5', 'PAR_OFF')
                                    self._inc('PAR_COUNT', 1)
                                    self._localizar_dict('PAR_OFF', 'DSTART', 'DEND', 'OK1')
                                    def sigue():
                                        self._dec('PAR_TMP', 1)
                                        self._eq_val('PAR_TMP', 0, 'TMP8')
                                        self._if_zero('TMP8', lambda: b.set(self.c['FLAG'], 1))
                                    self._if('OK1', sigue)
                                self._if('OK2', res)
                            self._if('OK1', ok)
                        self._if('FOUND', hay_p)
                    self._if_zero('TMP9', busca)
                b.while_(self.c['FLAG'], parent_paso)
                # 2) procesar padres de raiz a inmediato
                self._copy('PAR_COUNT', 'PAR_CUR')
                def parent_proc():
                    self._dec('PAR_CUR', 1)
                    self._af_get('PAR_CUR', 'OFF')
                    self._localizar_dict('OFF', 'DSTART', 'DEND', 'OK1')
                    def ok():
                        self._parserar_herencia()
                    self._if('OK1', ok)
                b.while_(self.c['PAR_CUR'], parent_proc)
                # 3) claves propias
                self._copy('AP_START', 'DSTART')
                self._copy('AP_END', 'DEND')
                self._parserar_propias()
                # 4) flags derivados
                self._derivar_flags()
                self._act_const(A_VALIDA, 1)
            self._if('OK1', dict_ok)
        self._if('SAVE0', valida)

    # ------------------------------------------------------------------
    # API BF publica
    # ------------------------------------------------------------------
    def emitir_anotaciones(self):
        """Emite BF: inicializa, lee /AcroForm y /Annots, deja iterator en 0."""
        self._put('INIT', 1)
        self._put('NUM', 0)
        self._put('IDX', 0)
        self._put('CUR', 0)
        self._put('FIN', 1)
        self._put('TRUNC', 0)
        self._put('ACTIVA', 0)
        self._put('C65', 65)
        self._put('C91', 91)
        self._cargar_secciones()
        self._put('C56', 56)
        self._put('C97', 97)
        self._put('C103', 103)
        self._put('K48', 48)
        self._put('K58', 58)
        self._put('K33', 33)
        self._put('K4', 4)
        self._put('K256', 256)
        self._put('K10', 10)
        self._emitir_acroform()
        self._emitir_annots()
        self._eq_val('NUM', 0, 'TMP0')
        def vacio():
            self._put('FIN', 1)
        def lleno():
            self._put('FIN', 0)
        self._if('TMP0', vacio)
        self._if_zero('TMP0', lleno)

    def emitir_reiniciar(self):
        self._put('IDX', 0)
        self._put('CUR', 0)
        self._eq_val('NUM', 0, 'TMP0')
        def vacio():
            self._put('FIN', 1)
        def lleno():
            self._put('FIN', 0)
        self._if('TMP0', vacio)
        self._if_zero('TMP0', lleno)
        self._act_const(A_VALIDA, 0)

    def emitir_siguiente(self, out_hay_name):
        """Emite BF: si quedan anotaciones carga la siguiente en ACT/TXT."""
        out = out_hay_name
        self.b.clear(self.p.c[out])
        self._lt('IDX', 'NUM', 'TMP0')
        def hay():
            self._copy('IDX', 'CUR')
            self._cargar_actual()
            self._inc('IDX', 1)
            self._act_get(A_VALIDA, 'TMP1')
            self.b.copy(self.c['TMP1'], self.p.c[out], self.c['Z0'])
            self._copy('TMP1', 'ACTIVA')
            self._lt('IDX', 'NUM', 'TMP2')
            self._not('TMP2', 'FIN')
        self._if('TMP0', hay)
        self._eq_val('IDX', 0, 'TMP3') if False else None
        self._lt('IDX', 'NUM', 'TMP4')
        def no_hay():
            self._put('FIN', 1)
        self._if_zero('TMP4', no_hay)

    def emitir_es_visible_oc(self, out_name):
        """out = 0 si la anotacion actual tiene /OC oculto (OCG/OCMD).

        Busca ``/OC`` en el diccionario de la anotacion actual (DSTART/DEND)
        y evalua la referencia/dict con el evaluador OCG/OCMD del parser
        (``emitir_ocg_eval_valor_pdf``).  Sin ``/OC`` deja 1.
        """
        b = self.b
        c = self.c
        p = self.p
        b.clear(p.c[out_name])
        b.set(p.c[out_name], 1)
        self._buscar_clave(b'/OC', 'DSTART', 'DEND', 'VALPOS', 'FOUND')
        def hay():
            b.clear(p.c['OCG_EVAL_POS'])
            b.copy(c['VALPOS'], p.c['OCG_EVAL_POS'], c['Z0'])
            p.emitir_ocg_eval_valor_pdf('OCG_EVAL_POS', 'OCG_VIS')
            b.clear(p.c[out_name])
            b.copy(p.c['OCG_VIS'], p.c[out_name], c['Z0'])
        self._if('FOUND', hay)

    def emitir_es_visible(self, modo_impresion_name, out_name):
        """out=1 si la anotacion actual pasa flags /F (pantalla o impresion)."""
        self._put('TMP0', 1)  # out
        self._act_get(A_HIDDEN, 'TMP1')
        self._if('TMP1', lambda: self._put('TMP0', 0))
        self._act_get(A_INVISIBLE, 'TMP1')
        self._if('TMP1', lambda: self._put('TMP0', 0))
        self._act_get(A_OC_VIS, 'TMP1')
        self._if_zero('TMP1', lambda: self._put('TMP0', 0))
        self.b.copy(self.p.c[modo_impresion_name], self.c['TMP2'],
                    self.c['Z0'])
        def impresion():
            self._act_get(A_PRINT, 'TMP1')
            self._if_zero('TMP1', lambda: self._put('TMP0', 0))
        def pantalla():
            self._act_get(A_NOVIEW, 'TMP1')
            self._if('TMP1', lambda: self._put('TMP0', 0))
        self._if('TMP2', impresion)
        self._if_zero('TMP2', pantalla)
        self.b.clear(self.p.c[out_name])
        self.b.copy(self.c['TMP0'], self.p.c[out_name], self.c['Z0'])
