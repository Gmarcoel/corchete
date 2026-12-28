"""Patrones de teselado PatternType 1 en tiempo de ejecución BF.

Runtime acotado para `/Pattern cs /Nombre scn ... f`:

  * parsea el diccionario del patrón (BBox, XStep/YStep, Matrix, Resources,
    PaintType/TilingType) y su stream (Flate o plano) en el PDF cargado;
  * parsea el contenido de la baldosa (rectángulos `re` o vértices `m/l/h`,
    `cm`, `q/Q`, `rg/g/k/cs/scn` y patrones hijos) y lo guarda como lista de
    operaciones en memoria lineal;
  * evalúa el árbol de patrones (DAG memoizado por offset de objeto) con
    coma flotante decimal acotada (mantisa Q16.16 + exponente sesgado) para
    conservar escalas extremas sin desbordar;
  * rasteriza una baldosa (o una ventana visible si la baldosa es enorme) de
    64x32 muestras empaquetadas en una celda por píxel y la consulta por
    píxel con fase incremental Q16.16.

El código generado es Brainfuck estándar, también las operaciones de
`indice.py` (mul_q16, div_u), que `bf2c` baja a una operación de C.
"""

import indice
from bfasm import BF, SCRATCH, SCRATCH2
from pdfparse import (FORM_AP_MAX, PAT_STREAM_BASE, PAT_STREAM_CAP, PAT_CAJAS_CAP,
                      PAT_OPS_BASE,
                      PAT_OP_STRIDE, PAT_MAX_OPS, PAT_DESC_BASE,
                      PAT_DESC_STRIDE, PAT_MAX_PAT, PAT_BM_BASE,
                      PAT_BM_W, PAT_BM_H, PAT_BM_CELLS)

# ---------------------------------------------------------------------------
# Direcciones estáticas propias en una region lineal al final de la cinta
# (se declaran en el layout de lector.py; no pisan las celdas fijas <12000).
# ---------------------------------------------------------------------------
BASE = 30_100_000
SLOT_BASE = BASE
SLOT_STRIDE = 32
K_SLOTS = 16
# Campos de estado por ranura (slot k -> SLOT_BASE + k*SLOT_STRIDE + off)
SO_ACT = 0          # indice_descriptor + 1 (0 = sin patron)
SO_MODE = 1         # 0 ninguno, 1 baldosa, 2 ventana, 3 directo/plano
SO_INV = 2          # 6 floats (s,m,e): inversa patron -> pixel
SO_COEF = 20        # 6 signos/magnitudes Q16.16: ua,uc,ue,va,vc,ve

# Memoria lineal en la arena de paso 2 tras el bloque DCT (las direcciones
# y cupos se definen en pdfparse.py para compartir el reparto de la cinta).
MAX_OPS = PAT_MAX_OPS
OP_STRIDE = PAT_OP_STRIDE  # kind, color/child (3 celdas), caja (8 celdas)
MAX_PATH_RECTS = 8
MAX_PAT = PAT_MAX_PAT
DESC_STRIDE = PAT_DESC_STRIDE
BM_W = PAT_BM_W
BM_H = PAT_BM_H
BM_CELLS = PAT_BM_CELLS

# floats: valor = signo * (mag/65536) * 10^(exp - BIAS)
BIAS = 64
FIX = 65536
FIX_SHIFT = 16
MAX_DEPTH = 64
MAX_OPN = 8
Q_MAX = 8

# ---------------------------------------------------------------------------
# Celdas estáticas
# ---------------------------------------------------------------------------
_next = SLOT_BASE + K_SLOTS * SLOT_STRIDE


def _alloc(n, prefijo=''):
    global _next
    out = {}
    for i in range(n):
        out[i] = _next
        _next += 1
    if _next >= BASE + 4000:
        raise AssertionError('patron_bf: celdas estaticas agotadas')
    return out


def _alloc_list(n, prefijo=''):
    global _next
    out = []
    for i in range(n):
        out.append(_next)
        _next += 1
    if _next >= BASE + 4000:
        raise AssertionError('patron_bf: celdas estaticas agotadas')
    return out


# celdas con nombre: se reservan en bloques de pools reutilizables
C = {}
for _n in (
    'PAT_DESC_N', 'PAT_PEND', 'PAT_CUR', 'PAT_ROOT', 'PAT_ROOT_OFF',
    'PAT_OK', 'PAT_POS', 'PAT_POS2', 'PAT_FOUND', 'PAT_OK2',
    'PAT_OP_TOTAL', 'PAT_STREAM_LEN', 'PAT_ST_DST', 'PAT_ST_LEN',
    'PAT_DICT', 'PAT_RES', 'PAT_TMP0', 'PAT_TMP1', 'PAT_TMP2',
    'PAT_HAY', 'PAT_HIJO', 'PAT_HIJO_OFF', 'PAT_HIJO_OK', 'PAT_HIJO_NO',
    'PAT_LARGO', 'PAT_CPOS', 'PAT_CLEN', 'PAT_BYTE', 'PAT_BYTE2',
    'BM_DESC', 'BM_MODE', 'BM_TARGET', 'BM_X0S', 'BM_X0M', 'BM_X0E',
    'BM_Y0S', 'BM_Y0M', 'BM_Y0E', 'BM_WS', 'BM_WM', 'BM_WE',
    'BM_HS', 'BM_HM', 'BM_HE', 'BM_DXS', 'BM_DXM', 'BM_DXE',
    'BM_DYS', 'BM_DYM', 'BM_DYE', 'BM_SX', 'BM_SY', 'BM_I', 'BM_J',
    'BM_IDX', 'BM_PACKED', 'BM_ESTADO',
    'EV_EST', 'EV_DEPTH', 'EV_PAT', 'EV_OP', 'EV_R', 'EV_G', 'EV_B',
    'EV_PXS', 'EV_PXM', 'EV_PXE', 'EV_PYS', 'EV_PYM', 'EV_PYE',
    'EV_FXS', 'EV_FXM', 'EV_FYS', 'EV_FYM',
    'EV_KIND', 'EV_CHILD', 'EV_CR', 'EV_CG', 'EV_CB',
    'EV_X0S', 'EV_X0M', 'EV_Y0S', 'EV_Y0M', 'EV_X1S', 'EV_X1M',
    'EV_Y1S', 'EV_Y1M', 'EV_OPBASE', 'EV_OPEND', 'EV_ACTIVO',
    'CTM_S0', 'CTM_M0', 'CTM_S1', 'CTM_M1', 'CTM_S2', 'CTM_M2',
    'CTM_S3', 'CTM_M3', 'CTM_S4', 'CTM_M4', 'CTM_S5', 'CTM_M5',
    'Q_DEPTH', 'OPN_N', 'NAME_FLAG', 'NAME_H', 'NAME_L',
    'FC_R', 'FC_G', 'FC_B', 'FP_FLAG', 'FP_H', 'FP_L',
    'SC_R', 'SC_G', 'SC_B', 'SC_W',
    'PTH_ACT', 'PTH_X0S', 'PTH_X0M', 'PTH_Y0S', 'PTH_Y0M',
    'PTH_X1S', 'PTH_X1M', 'PTH_Y1S', 'PTH_Y1M',
    'TOK_LEN', 'TOK0', 'TOK1', 'TOK2', 'TOK3', 'TOK4',
    'PTMP', 'PTMP2', 'PTMP3', 'PTMP4', 'PTMP5', 'PTMP6', 'PTMP7',
    'PTMP8', 'PTMP9', 'PTMP10', 'PTMP11', 'PTMP12', 'PTMP13',
    'PTMP14', 'PTMP15', 'PTMP16', 'PTMP17', 'PTMP18', 'PTMP19',
    'PTMP20', 'PTMP21', 'PTMP22', 'PTMP23', 'PTMP24', 'PTMP25',
    'PTMP26', 'PTMP27', 'PTMP28', 'PTMP29', 'PTMP30', 'PTMP31',
    'DESC_TMP', 'DESC_TMP2', 'DESC_TMP3', 'DESC_TMP4',
    'MAT_TMP', 'INV_TMP', 'BM_TMP', 'BM_TMP2', 'BM_TMP3',
    'FASE_U', 'FASE_V', 'FASE_T0', 'FASE_T1', 'FASE_T2', 'FASE_T3',
    'FASE_T4', 'FASE_T5', 'FASE_T6', 'FASE_T7',
    'EV_T0', 'EV_T1', 'EV_T2', 'EV_T3', 'EV_T4', 'EV_T5',
    'EV_T6', 'EV_T7', 'EV_T8', 'EV_T9', 'EV_T10', 'EV_T11',
    'ANCHOR', 'PAT_PAINT',
):
    C[_n] = _alloc(1)[0]

# operandos: 8 x (signo, magnitud)
OPN = [[_alloc(1)[0], _alloc(1)[0]] for _ in range(MAX_OPN)]
# pila q/Q: 4 x 18 celdas
QSTACK = []
for _q in range(Q_MAX):
    QSTACK.append([_alloc(1)[0] for _ in range(22)])
# pila de marcos del evaluador: MAX_DEPTH x 17 celdas
EV_STACK = []
for _d in range(MAX_DEPTH + 1):
    EV_STACK.append([_alloc(1)[0] for _ in range(17)])
# fases por ranura
PHASE_U = [_alloc(1)[0] for _ in range(K_SLOTS)]
PHASE_V = [_alloc(1)[0] for _ in range(K_SLOTS)]

# pools de trabajo
W_AR = _alloc_list(32, 'ar')
W_FL = _alloc_list(48, 'fl')
W_PA = _alloc_list(64, 'pa')
W_EV = _alloc_list(48, 'ev')
W_BM = _alloc_list(32, 'bm')
W_MT = _alloc_list(96, 'mt')

# celdas constantes (se inicializan en inicializar)
CONST = {}
for _n in ('BIAS', 'FIX', 'MAXINT', 'C255', 'C256', 'C64', 'C32',
           'C10', 'C1', 'C0', 'HALF', 'C1000', 'BMW', 'BMH'):
    CONST[_n] = _alloc(1)[0]

# CTM por defecto del flujo de contenido activo (pagina/Form): 6 tiras
# decimales de 13 celdas (signo + 12 digitos), como D_CTM de lector.py.
_DEF_F = _alloc_list(6 * 13, 'defctm')
DEF_CTM = [_DEF_F[13 * i] for i in range(6)]
MAX_DEF_STACK = 6
DEF_STACK = []
for _ds in range(MAX_DEF_STACK):
    _f = _alloc_list(6 * 13, 'defstk')
    DEF_STACK.append([_f[13 * i] for i in range(6)])
C['DEF_DEPTH'] = _alloc(1)[0]

CUR_INV = _alloc_list(18, 'cinv')
PTH_RECTS = _alloc_list(MAX_PATH_RECTS * 8, 'pr')
C['PTH_N'] = _alloc(1)[0]
C['SL_FL'] = _alloc(1)[0]
C['SL_TMP'] = _alloc(1)[0]
C['CUR_INV_OK'] = _alloc(1)[0]
C['SL_OUT'] = _alloc(1)[0]

# tablas de potencias de 10 en Q16.16 y enteras (se fijan en Python al emitir)
# Se usan celdas fijas para constantes de un solo uso en bucles.

# ---------------------------------------------------------------------------
# Utilidades de bajo nivel
# ---------------------------------------------------------------------------
def _cp(b, dst, src, tmp):
    b.clear(dst)
    b.copy(src, dst, tmp)


def _lt_u(b, a, bb, out, w):
    """out = a < bb sin signo (intrinseco O(1) en bf2c)."""
    indice.menor_rapida(b, C['ANCHOR'], a, bb, out, w[0], w[1], w[2],
                        w[3])


def _sub_u(b, dst, a, bb, w):
    """dst = a - bb sin signo; dst debe ser distinto de a,bb o se copia."""
    indice.resta_rapida(b, C['ANCHOR'], dst, a, bb, w[0], w[1], w[2])


def _and(b, a, bb, out, tmp):
    b.clear(tmp)
    b.and_(a, bb, out, tmp)


def _or(b, a, bb, out, tmp):
    b.clear(tmp)
    b.or_(a, bb, out, tmp)


def _not(b, a, out, tmp):
    b.clear(tmp)
    b.not_(a, out, tmp, SCRATCH)


IF_TMP = _alloc_list(40, 'if')
_if_depth = [0]


def _if(b, cond, body):
    """Ejecuta body si cond != 0; conserva cond."""
    d = _if_depth[0]
    assert d < len(IF_TMP), 'anidamiento de _if'
    t = IF_TMP[d]
    _if_depth[0] = d + 1
    try:
        b.clear(t)
        b.copy(cond, t, SCRATCH)
        b.if_(t, body)
    finally:
        _if_depth[0] = d
        b.clear(t)


def _if0(b, cond, body):
    d = _if_depth[0]
    assert d < len(IF_TMP), 'anidamiento de _if0'
    t = IF_TMP[d]
    _if_depth[0] = d + 1
    try:
        b.clear(t)
        b.not_(cond, t, C['PTMP29'])
        b.if_(t, body)
    finally:
        _if_depth[0] = d
        b.clear(t)


def _eq_const(b, cell, val, out):
    """out = (cell == val) para val pequeno (0..2000)."""
    if indice.igual_k(b, cell, val, out, C['PTMP30'], C['PTMP29']):
        return
    b.clear(out)
    b.copy(cell, out, SCRATCH)
    b.sub(out, val)
    b.clear(C['PTMP30'])
    b.not_(out, C['PTMP30'], C['PTMP29'])
    b.clear(out)
    b.copy(C['PTMP30'], out, SCRATCH)


# ---------------------------------------------------------------------------
# Aritmetica signo-magnitud Q16.16 (magnitudes en celdas)
# ---------------------------------------------------------------------------
def sm_add(b, os, om, as_, am, bs, bm, w):
    """(os,om) = (as_,am) + (bs,bm) en signo-magnitud Q16.16.

    Conserva las entradas.  `w` son >= 16 celdas de trabajo a cero.
    """
    t_sa, t_ma, t_sb, t_mb = w[0], w[1], w[2], w[3]
    r_s, r_m = w[4], w[5]
    fza, fzb, fsame, flt = w[6], w[7], w[8], w[9]
    c_s = w[10]
    for x in (t_sa, t_ma, t_sb, t_mb, r_s, r_m, fza, fzb, fsame, flt,
              c_s):
        b.clear(x)
    b.copy(as_, t_sa, SCRATCH)
    b.copy(am, t_ma, SCRATCH)
    b.copy(bs, t_sb, SCRATCH)
    b.copy(bm, t_mb, SCRATCH)

    def copia_a():
        b.clear(r_s); b.copy(t_sa, r_s, SCRATCH)
        b.clear(r_m); b.copy(t_ma, r_m, SCRATCH)

    def copia_b():
        b.clear(r_s); b.copy(t_sb, r_s, SCRATCH)
        b.clear(r_m); b.copy(t_mb, r_m, SCRATCH)

    b.is_zero(t_ma, fza, w[11], SCRATCH)
    b.is_zero(t_mb, fzb, w[11], SCRATCH)

    def ambos():
        b.clear(c_s)
        b.copy(t_sa, c_s, SCRATCH)
        b.copy(t_sb, c_s, SCRATCH)
        b.clear(fsame)
        b.not_(c_s, fsame, C['PTMP29'])  # c_s==0 => signs same

        def mismos():
            b.clear(r_s); b.copy(t_sa, r_s, SCRATCH)
            b.clear(r_m)
            b.copy(t_ma, r_m, SCRATCH)
            b.copy(t_mb, r_m, SCRATCH)

        def distintos():
            _lt_u(b, t_ma, t_mb, flt, w[12:16])
            def menos():
                b.clear(r_s); b.copy(t_sb, r_s, SCRATCH)
                b.clear(r_m)
                _sub_u(b, r_m, t_mb, t_ma, w[12:16])
            def mayor():
                b.clear(r_s); b.copy(t_sa, r_s, SCRATCH)
                b.clear(r_m)
                _sub_u(b, r_m, t_ma, t_mb, w[12:16])
            _if(b, flt, menos)
            _if0(b, flt, mayor)
        _if(b, fsame, mismos)
        _if0(b, fsame, distintos)

    def no_fza():
        _if(b, fzb, copia_a)
        _if0(b, fzb, ambos)
    _if(b, fza, copia_b)
    _if0(b, fza, no_fza)
    # normaliza cero
    b.clear(w[11])
    b.is_zero(r_m, w[11], w[12], SCRATCH)
    _if(b, w[11], lambda: b.clear(r_s))
    _cp(b, os, r_s, SCRATCH)
    _cp(b, om, r_m, SCRATCH)


def sm_sub(b, os, om, as_, am, bs, bm, w):
    t = w[16] if len(w) > 16 else C['PTMP29']
    b.clear(t)
    b.not_(bs, t, C['PTMP29'])
    sm_add(b, os, om, as_, am, t, bm, w)


def sm_mul(b, os, om, as_, am, bs, bm, w):
    """(os,om) = (as_,am)*(bs,bm) Q16.16."""
    t_s, t_m = w[0], w[1]
    f1, f2 = w[2], w[3]
    b.clear(t_s); b.clear(t_m)
    b.is_nonzero(am, f1, w[4], SCRATCH)
    b.is_nonzero(bm, f2, w[4], SCRATCH)
    _and(b, f1, f2, w[5], w[4])

    def haz():
        b.clear(t_m)
        indice.mul_q16(b, C['ANCHOR'], am, bm, t_m, w[8:16], w[16])
        # signo xor
        b.clear(t_s)
        b.copy(as_, t_s, SCRATCH)
        def flip():
            b.clear(t_s)
            b.not_(as_, t_s, C['PTMP29'])
        _if(b, bs, flip)
        # normaliza signo si mag cero
        b.is_zero(t_m, w[4], w[5], SCRATCH)
        _if(b, w[4], lambda: b.clear(t_s))
    _if(b, w[5], haz)
    _cp(b, os, t_s, SCRATCH)
    _cp(b, om, t_m, SCRATCH)


def sm_div(b, os, om, as_, am, bs, bm, w):
    """(os,om) = (as_,am)/(bs,bm) Q16.16; 0 si bm==0."""
    t_m = w[0]
    t_sh = w[1]
    f = w[2]
    b.clear(t_m); b.clear(t_sh); b.clear(f)
    b.is_nonzero(bm, f, w[3], SCRATCH)

    def haz():
        b.clear(w[4])
        b.copy(am, w[4], SCRATCH)
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16,
                                  val=w[4], out=t_sh, kcell=w[5], t1=w[6])
        indice.div_u(b, C['ANCHOR'], t_sh, bm, t_m, w[8:16])
        # signo = as_ XOR bs (celdas 0/1)
        b.clear(w[7]); b.copy(as_, w[7], SCRATCH)
        def invierte():
            b.clear(w[7]); b.not_(as_, w[7], C['PTMP29'])
        _if(b, bs, invierte)
        b.is_zero(t_m, w[6], w[5], SCRATCH)
        _if(b, w[6], lambda: b.clear(w[7]))
        b.clear(os); b.copy(w[7], os, SCRATCH)
    _if(b, f, haz)
    _cp(b, om, t_m, SCRATCH)


def sm_lt(b, as_, am, bs, bm, out, w):
    """out = 1 si (as,am) < (bs,bm)."""
    b.clear(out)
    b.clear(w[0])
    b.copy(as_, w[0], SCRATCH)
    b.copy(bs, w[0], SCRATCH)
    # signos distintos
    def dif():
        b.copy(as_, out, SCRATCH)
    def igual():
        b.clear(w[1])
        b.not_(as_, w[1], C['PTMP29'])
        def positivos():
            _lt_u(b, am, bm, out, w[2:6])
        def negativos():
            _lt_u(b, bm, am, out, w[2:6])
        _if(b, w[1], positivos)
        _if0(b, w[1], negativos)
    _if(b, w[0], dif)
    _if0(b, w[0], igual)


def sm_to_byte(b, s, m, out, w):
    """Q16.16 en [0,1] -> byte 0..255 (recorta y redondea truncando)."""
    b.clear(out)
    b.clear(w[0])
    b.copy(s, w[0], SCRATCH)
    b.clear(w[1])
    b.not_(w[0], w[1], C['PTMP29'])  # no negativo
    def haz():
        b.clear(w[2])
        b.copy(m, w[2], SCRATCH)
        _lt_u(b, CONST['FIX'], w[2], w[3], w[4:8])
        def capa():
            b.clear(w[2])
            b.copy(CONST['FIX'], w[2], SCRATCH)
        _if(b, w[3], capa)
        # redondeo al entero mas cercano: (m + 128) * 255 / 65536
        b.add(w[2], 128)
        indice.mul_q16(b, C['ANCHOR'], w[2], CONST['C255'], out,
                       w[4:12], w[12])
    _if(b, w[1], haz)

# ---------------------------------------------------------------------------
# Coma flotante decimal acotada: (signo, mantisa Q16.16, exponente sesgado)
# ---------------------------------------------------------------------------
def f_cero(b, fs, fm, fe):
    b.clear(fs); b.clear(fm); b.clear(fe); b.add(fe, BIAS)


def f_copia(b, ds, dm, de, ss, sm, se):
    _cp(b, ds, ss, SCRATCH)
    _cp(b, dm, sm, SCRATCH)
    _cp(b, de, se, SCRATCH)


def f_mul(b, os, om, oe, as_, am, ae, bs, bm, be, w=None):
    w = W_FL if w is None else w
    # signo/mag con sm_mul; exponente ae+be-BIAS
    sm_mul(b, w[0], w[1], as_, am, bs, bm, W_AR)
    _cp(b, os, w[0], SCRATCH)
    _cp(b, om, w[1], SCRATCH)
    b.clear(oe)
    b.copy(ae, oe, SCRATCH)
    b.copy(be, oe, SCRATCH)
    b.sub(oe, BIAS)
    b.is_zero(om, w[2], w[3], SCRATCH)
    _if(b, w[2], lambda: (b.clear(os), b.clear(oe), b.add(oe, BIAS)))


def _mul10(b, cell, tmp):
    """cell = cell * 10 (10 copias; O(1) en bf2c)."""
    b.clear(tmp)
    for _ in range(10):
        b.copy(cell, tmp, SCRATCH)
    b.clear(cell)
    b.copy(tmp, cell, SCRATCH)


def f_add(b, os, om, oe, as_, am, ae, bs, bm, be, w=None):
    """Suma de floats; alinea exponentes (descarta si la diferencia > 12)."""
    w = W_FL if w is None else w
    # copias locales en w[0..8]
    ls, lm, le = w[0], w[1], w[2]
    rs, rm, re = w[3], w[4], w[5]
    _cp(b, ls, as_, SCRATCH)
    _cp(b, lm, am, SCRATCH)
    _cp(b, le, ae, SCRATCH)
    _cp(b, rs, bs, SCRATCH)
    _cp(b, rm, bm, SCRATCH)
    _cp(b, re, be, SCRATCH)
    # si lm==0 -> resultado = b; si rm==0 -> a
    fz = w[6]
    b.clear(fz)
    b.is_zero(lm, fz, w[7], SCRATCH)

    def es_cero_a():
        _cp(b, os, rs, SCRATCH)
        _cp(b, om, rm, SCRATCH)
        _cp(b, oe, re, SCRATCH)

    def no_cero_a():
        fz2 = w[6]
        b.clear(fz2)
        b.is_zero(rm, fz2, w[7], SCRATCH)

        def es_cero_b():
            _cp(b, os, ls, SCRATCH)
            _cp(b, om, lm, SCRATCH)
            _cp(b, oe, le, SCRATCH)

        def ambos():
            # asegurar le >= re (si le < re, intercambiar)
            flt = w[8]
            _lt_u(b, le, re, flt, w[9:13])

            def intercambia():
                for dst, src in ((ls, w[13]), (lm, w[14]), (le, w[15])):
                    b.clear(src); b.copy(dst, src, SCRATCH)
                # swap usando w[13..15] como temp de ls/lm/le y copia de rs/rm/re
                b.clear(w[16]); b.copy(rs, w[16], SCRATCH)
                b.clear(w[17]); b.copy(rm, w[17], SCRATCH)
                b.clear(w[18]); b.copy(re, w[18], SCRATCH)
                _cp(b, rs, w[13], SCRATCH)
                _cp(b, rm, w[14], SCRATCH)
                _cp(b, re, w[15], SCRATCH)
                _cp(b, ls, w[16], SCRATCH)
                _cp(b, lm, w[17], SCRATCH)
                _cp(b, le, w[18], SCRATCH)
            _if(b, flt, intercambia)
            # diff = le - re
            dif = w[19]
            b.clear(dif)
            _sub_u(b, dif, le, re, w[20:24])
            # si dif > 12 -> rm = 0
            fbig = w[8]
            b.clear(fbig)
            b.clear(w[24]); b.add(w[24], 12)
            _lt_u(b, w[24], dif, fbig, w[20:24])
            _if(b, fbig, lambda: b.clear(rm))

            def no_grande():
                cnt = w[25]
                b.clear(cnt); b.copy(dif, cnt, SCRATCH)
                def paso():
                    b.sub(cnt, 1)
                    _mul10(b, rm, w[26])
                b.while_(cnt, paso)
            _if0(b, fbig, no_grande)
            sm_add(b, w[27], w[28], ls, lm, rs, rm, W_AR)
            _cp(b, os, w[27], SCRATCH)
            _cp(b, om, w[28], SCRATCH)
            _cp(b, oe, le, SCRATCH)
            # si om==0 -> exp BIAS
            b.clear(fz)
            b.is_zero(w[28], fz, w[7], SCRATCH)
            _if(b, fz, lambda: (b.clear(os), b.clear(oe), b.add(oe, BIAS)))

        b.clear(fz2)
        b.is_zero(rm, fz2, w[7], SCRATCH)
        _if(b, fz2, es_cero_b)
        _if0(b, fz2, ambos)

    _if(b, fz, es_cero_a)
    _if0(b, fz, no_cero_a)


def f_sub(b, os, om, oe, as_, am, ae, bs, bm, be, w=None):
    w = W_FL if w is None else w
    ts = w[30]
    b.clear(ts)
    b.not_(bs, ts, C['PTMP29'])
    f_add(b, os, om, oe, as_, am, ae, ts, bm, be, w)


def f_lt(b, as_, am, ae, bs, bm, be, out, w=None):
    """out = 1 si a < b (floats)."""
    w = W_FL if w is None else w
    # usar f_sub en celdas temporales w[32..34]
    ds, dm, de = w[32], w[33], w[34]
    f_sub(b, ds, dm, de, as_, am, ae, bs, bm, be, w)
    b.clear(out)
    b.copy(ds, out, SCRATCH)


def f_to_fixed(b, os, om, as_, am, ae, w=None):
    """float -> Q16.16 absoluto signo/magnitud (satura/trunca)."""
    w = W_FL if w is None else w
    # exp = ae - BIAS
    exp = w[0]
    b.clear(exp)
    b.copy(ae, exp, SCRATCH)
    b.sub(exp, BIAS)
    b.clear(os); b.clear(om)
    b.clear(w[1])
    b.is_zero(am, w[1], w[2], SCRATCH)

    def haz():
        # comparar exp con 0 (sin signo): si ae >= BIAS => exp >=0
        fneg = w[2]
        _lt_u(b, ae, CONST['BIAS'], fneg, w[3:7])
        def pos():
            # dif = ae - BIAS
            dif = w[7]
            b.clear(dif)
            _sub_u(b, dif, ae, CONST['BIAS'], w[8:12])
            fbig = w[12]
            b.clear(w[13]); b.add(w[13], 12)
            _lt_u(b, w[13], dif, fbig, w[8:12])
            def satura():
                _cp(b, om, CONST['MAXINT'], SCRATCH)
                _cp(b, os, as_, SCRATCH)
            def normal():
                _cp(b, om, am, SCRATCH)
                cnt = w[14]
                b.clear(cnt); b.copy(dif, cnt, SCRATCH)
                def paso():
                    b.sub(cnt, 1)
                    _mul10(b, om, w[15])
                b.while_(cnt, paso)
                _cp(b, os, as_, SCRATCH)
            _if(b, fbig, satura)
            _if0(b, fbig, normal)
        def neg():
            # dif = BIAS - ae
            dif = w[7]
            b.clear(dif)
            _sub_u(b, dif, CONST['BIAS'], ae, w[8:12])
            fbig = w[12]
            b.clear(w[13]); b.add(w[13], 12)
            _lt_u(b, w[13], dif, fbig, w[8:12])
            def cero():
                b.clear(om); b.clear(os)
            def normal():
                _cp(b, om, am, SCRATCH)
                cnt = w[14]
                b.clear(cnt); b.copy(dif, cnt, SCRATCH)
                def paso():
                    b.sub(cnt, 1)
                    b.clear(w[15])
                    indice.div_u(b, C['ANCHOR'], om, CONST['C10'],
                                 w[15], w[16:24])
                    _cp(b, om, w[15], SCRATCH)
                b.while_(cnt, paso)
                _cp(b, os, as_, SCRATCH)
            _if(b, fbig, cero)
            _if0(b, fbig, normal)
        _if0(b, fneg, pos)
        _if(b, fneg, neg)
    _if0(b, w[1], haz)


def f_from_fixed(b, fs, fm, ss, sm):
    _cp(b, fs, ss, SCRATCH)
    _cp(b, fm, sm, SCRATCH)
    b.clear(C['PTMP28'])
    # exp = BIAS
    # (fs,fm) no llevan exp; se devuelve por separado en llamadas)

# ---------------------------------------------------------------------------
# Inicializacion de constantes
# ---------------------------------------------------------------------------
def inicializar(b):
    vals = {
        'BIAS': BIAS, 'FIX': FIX, 'MAXINT': (1 << 60), 'C255': 255,
        'C256': 256, 'C64': 64, 'C32': 32, 'C10': 10, 'C1': 1, 'C0': 0,
        'HALF': 32768, 'C1000': 1000, 'BMW': BM_W, 'BMH': BM_H,
    }
    for k, v in vals.items():
        b.set(CONST[k], v)
    # estado por pagina: se llama al empezar cada pagina del lector
    for n in ('PAT_DESC_N', 'PAT_OP_TOTAL', 'PAT_ST_DST', 'PAT_STREAM_LEN',
              'PAT_CPOS', 'PAT_CLEN', 'PAT_PEND', 'PAT_OK', 'CUR_INV_OK',
              'BM_DESC', 'BM_MODE', 'BM_TARGET'):
        b.clear(C[n])
    for k in range(K_SLOTS):
        b.clear(slot_cell(k, SO_ACT))
        b.clear(slot_cell(k, SO_MODE))


def _def_copia_tiras(b, dst, src):
    for i in range(6):
        for j in range(13):
            _cp(b, dst[i] + j, src[i] + j, SCRATCH)


def iniciar_ctm_defecto(b, ctm_strips):
    """Fija la CTM por defecto del flujo actual (pagina nueva) y limpia pila."""
    b.clear(C['DEF_DEPTH'])
    _def_copia_tiras(b, DEF_CTM, ctm_strips)


def guardar_ctm_defecto(b, ctm_strips):
    _def_copia_tiras(b, DEF_CTM, ctm_strips)


def empujar_ctm_defecto(b, ctm_strips):
    """Entra en un Form: apila la CTM por defecto padre y fija la del Form."""
    d = C['DEF_DEPTH']
    for k in range(MAX_DEF_STACK):
        _eq_const(b, d, k, W_PA[60])
        def guarda(k=k):
            _def_copia_tiras(b, DEF_STACK[k], DEF_CTM)
        _if(b, W_PA[60], guarda)
    b.clear(W_PA[61]); b.add(W_PA[61], MAX_DEF_STACK)
    _lt_u(b, d, W_PA[61], W_PA[62], W_PA[56:60])
    def inc():
        b.add(d, 1)
    _if(b, W_PA[62], inc)
    _def_copia_tiras(b, DEF_CTM, ctm_strips)


def pop_ctm_defecto(b):
    """Sale de un Form: restaura la CTM por defecto del padre."""
    d = C['DEF_DEPTH']
    f = W_PA[60]
    b.clear(f); b.is_nonzero(d, f, W_PA[61], SCRATCH)
    def haz():
        b.sub(d, 1)
        for k in range(MAX_DEF_STACK):
            _eq_const(b, d, k, W_PA[60])
            def rest(k=k):
                _def_copia_tiras(b, DEF_CTM, DEF_STACK[k])
            _if(b, W_PA[60], rest)
    _if(b, f, haz)


def f_div(b, os, om, oe, as_, am, ae, bs, bm, be, w=None):
    w = W_FL if w is None else w
    sm_div(b, w[0], w[1], as_, am, bs, bm, W_AR)
    _cp(b, os, w[0], SCRATCH)
    _cp(b, om, w[1], SCRATCH)
    b.clear(oe)
    b.copy(ae, oe, SCRATCH)
    b.add(oe, BIAS)
    b.sub_cell(oe, be, w[4])
    b.is_zero(om, w[2], w[3], SCRATCH)
    _if(b, w[2], lambda: (b.clear(os), b.clear(oe), b.add(oe, BIAS)))


def mat_cells(base):
    return [(base + 3 * i, base + 3 * i + 1, base + 3 * i + 2)
            for i in range(6)]


def mat_comp(b, A, B, O, w=None):
    """O = A o B (aplica B y luego A) en floats; O distinto de A y B."""
    t = W_MT[64:88]
    def prod_suma(out, i1, j1, i2, j2):
        f_mul(b, t[0], t[1], t[2], *A[i1], *B[j1], W_FL)
        f_mul(b, t[3], t[4], t[5], *A[i2], *B[j2], W_FL)
        f_add(b, out[0], out[1], out[2], t[0], t[1], t[2],
              t[3], t[4], t[5], W_FL)
    def prod_suma3(out, i1, j1, i2, j2, extra):
        prod_suma(out, i1, j1, i2, j2)
        f_add(b, t[6], t[7], t[8], out[0], out[1], out[2], *extra, W_FL)
        f_copia(b, out[0], out[1], out[2], t[6], t[7], t[8])
    prod_suma(O[0], 0, 0, 2, 1)
    prod_suma(O[1], 1, 0, 3, 1)
    prod_suma(O[2], 0, 2, 2, 3)
    prod_suma(O[3], 1, 2, 3, 3)
    prod_suma3(O[4], 0, 4, 2, 5, A[4])
    prod_suma3(O[5], 1, 4, 3, 5, A[5])

def mat_inv(b, M, O, ok_cell, w=None):
    """O = inversa de M (floats); ok_cell = 1 si det != 0."""
    w = W_FL if w is None else w
    mt = W_MT
    # det = M0*M3 - M1*M2
    f_mul(b, mt[0], mt[1], mt[2], *M[0], *M[3], w)
    f_mul(b, mt[3], mt[4], mt[5], *M[1], *M[2], w)
    f_sub(b, mt[6], mt[7], mt[8], mt[0], mt[1], mt[2],
          mt[3], mt[4], mt[5], w)
    b.is_nonzero(mt[7], ok_cell, C['PTMP26'], SCRATCH)
    # inv0 = d/det, inv1=-b/det, inv2=-c/det, inv3=a/det
    f_div(b, O[0][0], O[0][1], O[0][2], *M[3], mt[6], mt[7], mt[8], w)
    f_div(b, O[1][0], O[1][1], O[1][2], *M[1], mt[6], mt[7], mt[8], w)
    b.clear(C['PTMP25'])
    b.not_(O[1][0], C['PTMP25'], C['PTMP24'])
    _cp(b, O[1][0], C['PTMP25'], SCRATCH)
    f_div(b, O[2][0], O[2][1], O[2][2], *M[2], mt[6], mt[7], mt[8], w)
    b.clear(C['PTMP25'])
    b.not_(O[2][0], C['PTMP25'], C['PTMP24'])
    _cp(b, O[2][0], C['PTMP25'], SCRATCH)
    f_div(b, O[3][0], O[3][1], O[3][2], *M[0], mt[6], mt[7], mt[8], w)
    # e' = (c*f - d*e)/det ; f' = (b*e - a*f)/det
    # M layout: [a,b,c,d,e,f] = M0=a,M1=b,M2=c,M3=d,M4=e,M5=f
    f_mul(b, mt[9], mt[10], mt[11], *M[2], *M[5], w)
    f_mul(b, mt[12], mt[13], mt[14], *M[3], *M[4], w)
    f_sub(b, mt[15], mt[16], mt[17], mt[9], mt[10], mt[11],
          mt[12], mt[13], mt[14], w)
    f_div(b, O[4][0], O[4][1], O[4][2], mt[15], mt[16], mt[17],
          mt[6], mt[7], mt[8], w)
    f_mul(b, mt[9], mt[10], mt[11], *M[1], *M[4], w)
    f_mul(b, mt[12], mt[13], mt[14], *M[0], *M[5], w)
    f_sub(b, mt[15], mt[16], mt[17], mt[9], mt[10], mt[11],
          mt[12], mt[13], mt[14], w)
    f_div(b, O[5][0], O[5][1], O[5][2], mt[15], mt[16], mt[17],
          mt[6], mt[7], mt[8], w)
    # normalizar signos cero
    for i in range(6):
        b.is_zero(O[i][1], C['PTMP23'], C['PTMP22'], SCRATCH)
        _if(b, C['PTMP23'], lambda i=i: (b.clear(O[i][0]),
                                         b.clear(O[i][2]),
                                         b.add(O[i][2], BIAS)))


def mat_aplicar(b, M, xs, xm, xe, ys, ym, ye,
                oxs, oxm, oxe, oys, oym, oye, w=None):
    """(ox,oy) = M * (x,y) en floats."""
    mt = W_MT
    f_mul(b, mt[0], mt[1], mt[2], *M[0], xs, xm, xe, W_FL)
    f_mul(b, mt[3], mt[4], mt[5], *M[2], ys, ym, ye, W_FL)
    f_add(b, mt[6], mt[7], mt[8], mt[0], mt[1], mt[2],
          mt[3], mt[4], mt[5], W_FL)
    f_add(b, mt[9], mt[10], mt[11], mt[6], mt[7], mt[8], *M[4], W_FL)
    f_mul(b, mt[0], mt[1], mt[2], *M[1], xs, xm, xe, W_FL)
    f_mul(b, mt[3], mt[4], mt[5], *M[3], ys, ym, ye, W_FL)
    f_add(b, mt[6], mt[7], mt[8], mt[0], mt[1], mt[2],
          mt[3], mt[4], mt[5], W_FL)
    f_add(b, mt[12], mt[13], mt[14], mt[6], mt[7], mt[8], *M[5], W_FL)
    f_copia(b, oxs, oxm, oxe, mt[9], mt[10], mt[11])
    f_copia(b, oys, oym, oye, mt[12], mt[13], mt[14])


def sm_mat_comp(b, A, B, O, w=None):
    """O = A o B con entradas signo-magnitud Q16.16 (listas de 6 pares)."""
    w = W_AR if w is None else w
    # usar W_PA[32..] como temporales de productos
    t = W_MT[32:64]
    def prod(out_s, out_m, i1, j1):
        sm_mul(b, out_s, out_m, *A[i1], *B[j1], w)
    def suma3(os_, om, s1, m1, s2, m2, extra):
        sm_add(b, t[4], t[5], s1, m1, s2, m2, w)
        sm_add(b, os_, om, t[4], t[5], *extra, w)
    # A y B listas de tuplas (s,m)
    def comp(out_idx, i1, j1, i2, j2, extra):
        prod(t[0], t[1], i1, j1)
        prod(t[2], t[3], i2, j2)
        if extra is None:
            sm_add(b, O[out_idx][0], O[out_idx][1], t[0], t[1], t[2], t[3], w)
        else:
            suma3(O[out_idx][0], O[out_idx][1], t[0], t[1], t[2], t[3], extra)
    comp(0, 0, 0, 2, 1, None)
    comp(1, 1, 0, 3, 1, None)
    comp(2, 0, 2, 2, 3, None)
    comp(3, 1, 2, 3, 3, None)
    comp(4, 0, 4, 2, 5, A[4])
    comp(5, 1, 4, 3, 5, A[5])

# ---------------------------------------------------------------------------
# Lectura de numeros PDF y del stream de contenido
# ---------------------------------------------------------------------------
import inflate as _inflate

REGS = {
    'PB_POS': C['PAT_POS'],
    'PB_POS2': C['PAT_POS2'],
    'PB_BYTE': C['PAT_BYTE'],
    'PB_BYTE2': C['PAT_BYTE2'],
    'PB_OUT': C['PAT_TMP0'],
    'PB_OUT2': C['PAT_TMP1'],
    'PB_FOUND': C['PAT_FOUND'],
    'PB_OK': C['PAT_OK2'],
    'PB_DICT': C['PAT_DICT'],
    'PB_RES': C['PAT_RES'],
    'PB_DESC0': C['DESC_TMP'],
    'PB_DESC1': C['DESC_TMP2'],
    'PB_DESC2': C['DESC_TMP3'],
    'PB_DESC3': C['DESC_TMP4'],
    'PB_POS3': C['PAT_POS2'],
    'PB_OP': C['PAT_CPOS'],
    'PB_OP2': C['PAT_CLEN'],
    'PB_OP3': C['PAT_ST_LEN'],
    'PB_OP4': C['PAT_ST_DST'],
}


def registrar(pars):
    """Registra las celdas PB_* en el parser (llamar una vez)."""
    for k, v in REGS.items():
        pars.c[k] = v


def _pdf_leer(b, pars, pos_name, out):
    pars.leer_pdf(pos_name, 'PB_BYTE')
    _cp(b, out, C['PAT_BYTE'], SCRATCH)


def _es_digito(b, ch, out, w):
    # 48 <= ch < 58
    b.clear(w[0]); b.add(w[0], 48)
    b.clear(w[1]); b.add(w[1], 58)
    _lt_u(b, ch, w[0], w[2], w[3:7])
    _lt_u(b, ch, w[1], w[4], w[3:7])
    # out = (!lt48) && lt58
    b.clear(w[5])
    b.not_(w[2], w[5], C['PTMP29'])
    _and(b, w[5], w[4], out, w[6])


def parse_pdf_fixed(b, pars, pos_name, os, om, w):
    """Lee un numero PDF (pos tras blancos) -> Q16.16 signo/magnitud."""
    # w: >= 16 celdas
    ent, frac, fcnt, sign, any, ch, flag, dig = w[0], w[1], w[2], w[3], w[4], w[5], w[6], w[7]
    for x in (ent, frac, fcnt, sign, any, ch, flag, dig, os, om):
        b.clear(x)
    pars.saltar_ws(pos_name)
    pos = pars.c[pos_name]
    _pdf_leer(b, pars, pos_name, ch)
    # signo
    f = w[8]
    _eq_const(b, ch, 45, f)
    def menos():
        b.set(sign, 1)
        b.add(pos, 1)
        _pdf_leer(b, pars, pos_name, ch)
    _if(b, f, menos)
    _eq_const(b, ch, 43, f)
    def mas():
        b.add(pos, 1)
        _pdf_leer(b, pars, pos_name, ch)
    _if(b, f, mas)
    # parte entera
    def es_dig():
        _es_digito(b, ch, dig, w[8:16])
    b.set(flag, 1)
    def loop_ent():
        b.clear(flag)
        es_dig()
        def paso():
            b.set(any, 1)
            _mul10(b, ent, w[8])
            # ent += digito
            b.clear(w[9]); b.copy(ch, w[9], SCRATCH); b.sub(w[9], 48)
            b.copy(w[9], ent, SCRATCH)
            b.add(pos, 1)
            _pdf_leer(b, pars, pos_name, ch)
            b.set(flag, 1)
        _if(b, dig, paso)
    b.while_(flag, loop_ent)
    # fraccion
    _eq_const(b, ch, 46, f)
    def punto():
        b.add(pos, 1)
        _pdf_leer(b, pars, pos_name, ch)
        b.set(flag, 1)
        def loop_frac():
            b.clear(flag)
            es_dig()
            def dig_f():
                b.clear(w[10]); b.copy(fcnt, w[10], SCRATCH)
                # fcnt < 5
                b.clear(w[11]); b.add(w[11], 5)
                _lt_u(b, w[10], w[11], w[12], w[13:17])
                def acum():
                    b.set(any, 1)
                    _mul10(b, frac, w[8])
                    b.clear(w[9]); b.copy(ch, w[9], SCRATCH); b.sub(w[9], 48)
                    b.copy(w[9], frac, SCRATCH)
                    b.add(fcnt, 1)
                _if(b, w[12], acum)
                b.add(pos, 1)
                _pdf_leer(b, pars, pos_name, ch)
                b.set(flag, 1)
            _if(b, dig, dig_f)
        b.while_(flag, loop_frac)
    _if(b, f, punto)
    # convertir a Q16.16
    # ent << 16
    indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16, val=ent,
                              out=om, kcell=w[8], t1=w[9])
    # frac << 16 / 10^fcnt
    fz = w[10]
    b.clear(fz)
    b.is_zero(fcnt, fz, w[11], SCRATCH)
    def con_frac():
        # tmp = frac << 16
        b.clear(w[8])
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16,
                                  val=frac, out=w[8], kcell=w[9], t1=w[10])
        # pow10 = 10^fcnt
        b.clear(w[12]); b.add(w[12], 1)
        cnt = w[13]
        b.clear(cnt); b.copy(fcnt, cnt, SCRATCH)
        def p10():
            b.sub(cnt, 1)
            _mul10(b, w[12], w[14])
        b.while_(cnt, p10)
        b.clear(w[15])
        indice.div_u(b, C['ANCHOR'], w[8], w[12], w[15], w[16:24])
        b.copy(w[15], om, SCRATCH)
    _if0(b, fz, con_frac)
    # signo
    b.clear(w[11])
    b.is_zero(om, w[11], w[12], SCRATCH)
    _if(b, w[11], lambda: b.clear(sign))
    _cp(b, os, sign, SCRATCH)


def parse_pdf_float(b, pars, pos_name, os, om, oe, w):
    """Lee un numero PDF -> float (signo, mantisa Q16.16, exp sesgado)."""
    # w: >= 24 celdas
    mant, sig, exp10, sign, any, ch, flag, dig = (w[0], w[1], w[2], w[3],
                                                   w[4], w[5], w[6], w[7])
    for x in (mant, sig, exp10, sign, any, ch, flag, dig):
        b.clear(x)
    b.add(exp10, BIAS)      # va desplazado para no bajar de cero
    pars.saltar_ws(pos_name)
    pos = pars.c[pos_name]
    _pdf_leer(b, pars, pos_name, ch)
    f = w[8]
    _eq_const(b, ch, 45, f)
    def menos():
        b.set(sign, 1); b.add(pos, 1); _pdf_leer(b, pars, pos_name, ch)
    _if(b, f, menos)
    _eq_const(b, ch, 43, f)
    def mas():
        b.add(pos, 1); _pdf_leer(b, pars, pos_name, ch)
    _if(b, f, mas)

    def es_dig():
        _es_digito(b, ch, dig, w[8:16])

    # parte entera
    b.set(flag, 1)
    def loop_ent():
        b.clear(flag)
        es_dig()
        def paso():
            # si mant==0 y digito==0: saltar
            b.clear(w[9]); b.is_zero(mant, w[9], w[10], SCRATCH)
            b.clear(w[11]); _eq_const(b, ch, 48, w[11])
            _and(b, w[9], w[11], w[12], w[10])
            def no_cero():
                b.set(any, 1)
                b.clear(w[13]); b.copy(sig, w[13], SCRATCH)
                b.clear(w[14]); b.add(w[14], 7)
                _lt_u(b, w[13], w[14], w[15], w[16:20])
                def acumula():
                    _mul10(b, mant, w[10])
                    b.clear(w[11]); b.copy(ch, w[11], SCRATCH); b.sub(w[11], 48)
                    b.copy(w[11], mant, SCRATCH)
                    b.add(sig, 1)
                def extra():
                    b.add(exp10, 1)
                _if(b, w[15], acumula)
                _if0(b, w[15], extra)
            _if0(b, w[12], no_cero)
            b.add(pos, 1)
            _pdf_leer(b, pars, pos_name, ch)
            b.set(flag, 1)
        _if(b, dig, paso)
    b.while_(flag, loop_ent)
    # punto y fraccion
    _eq_const(b, ch, 46, f)
    def punto():
        b.add(pos, 1)
        _pdf_leer(b, pars, pos_name, ch)
        b.set(flag, 1)
        def loop_frac():
            b.clear(flag)
            es_dig()
            def paso():
                # ceros iniciales tras el punto
                b.clear(w[9]); b.is_zero(mant, w[9], w[10], SCRATCH)
                b.clear(w[11]); _eq_const(b, ch, 48, w[11])
                _and(b, w[9], w[11], w[12], w[10])
                def cero_inicial():
                    b.sub(exp10, 1)
                def normal():
                    b.clear(w[13]); b.copy(sig, w[13], SCRATCH)
                    b.clear(w[14]); b.add(w[14], 7)
                    _lt_u(b, w[13], w[14], w[15], w[16:20])
                    def acumula():
                        b.set(any, 1)
                        _mul10(b, mant, w[10])
                        b.clear(w[11]); b.copy(ch, w[11], SCRATCH); b.sub(w[11], 48)
                        b.copy(w[11], mant, SCRATCH)
                        b.add(sig, 1)
                        b.sub(exp10, 1)
                    _if(b, w[15], acumula)
                _if(b, w[12], cero_inicial)
                _if0(b, w[12], normal)
                b.add(pos, 1)
                _pdf_leer(b, pars, pos_name, ch)
                b.set(flag, 1)
            _if(b, dig, paso)
        b.while_(flag, loop_frac)
    _if(b, f, punto)
    # normalizar
    b.clear(os); b.clear(om); b.clear(oe); b.add(oe, BIAS)
    fz = w[9]
    b.clear(fz)
    b.is_zero(mant, fz, w[10], SCRATCH)
    def haz():
        # k = sig-1
        k = w[11]
        b.clear(k); b.copy(sig, k, SCRATCH)
        # restar 1 si k>0
        fz2 = w[12]
        b.clear(fz2); b.is_zero(k, fz2, w[13], SCRATCH)
        def resta1():
            b.sub(k, 1)
        _if0(b, fz2, resta1)
        # pow10 = 10^k
        b.clear(w[14]); b.add(w[14], 1)
        cnt = w[15]
        b.clear(cnt); b.copy(k, cnt, SCRATCH)
        def p10():
            b.sub(cnt, 1)
            _mul10(b, w[14], w[16])
        b.while_(cnt, p10)
        # mag = (mant << 16) / pow10
        b.clear(w[17])
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16,
                                  val=mant, out=w[17], kcell=w[18], t1=w[19])
        b.clear(w[20])
        indice.div_u(b, C['ANCHOR'], w[17], w[14], w[20], w[21:29])
        _cp(b, om, w[20], SCRATCH)
        # exp = exp10 (ya con BIAS) + k
        b.clear(oe); b.copy(exp10, oe, SCRATCH)
        b.copy(k, oe, SCRATCH)
        # signo
        _cp(b, os, sign, SCRATCH)
        # si mag==0 -> exp BIAS sign 0
        b.clear(w[13]); b.is_zero(om, w[13], w[14], SCRATCH)
        _if(b, w[13], lambda: (b.clear(os), b.clear(oe), b.add(oe, BIAS)))
    _if0(b, fz, haz)

# ---------------------------------------------------------------------------
# Acceso a descriptores y operaciones en memoria lineal
# ---------------------------------------------------------------------------
def _mul_const(b, val, out, k, w):
    """out = val * k (k constante pequena) por desplazamientos y sumas."""
    k = int(k)
    assert k > 0 and out != val and out != SCRATCH2 and val != SCRATCH2, (
        val, out, k)
    bits = [i for i in range(k.bit_length()) if (k >> i) & 1]
    if max(bits) > 16:
        b.clear(out)
        for _ in range(k):
            b.copy(val, out, SCRATCH)
        return
    if bits[0] == 0:
        b.clear(out)
        b.copy(val, out, SCRATCH)
    else:
        indice.desplazar_izq_pow2(
            b, anchor=C['ANCHOR'], shift=bits[0], val=val, out=out,
            kcell=w[2], t1=w[3])
    for sh in bits[1:]:
        indice.desplazar_izq_pow2(
            b, anchor=C['ANCHOR'], shift=sh, val=val, out=SCRATCH2,
            kcell=w[2], t1=w[3])
        b.move(SCRATCH2, out)


def _poner_limite(b, cell, valor):
    """cell = valor constante (admite valores > 2000 dividiendo en sumas)."""
    b.clear(cell)
    while valor > 2000:
        b.add(cell, 2000)
        valor -= 2000
    if valor:
        b.add(cell, valor)


def _eq_cell(b, a, bv, out, w):
    """out = (a == bv) sin signo."""
    _lt_u(b, a, bv, w[0], w[1:5])
    _lt_u(b, bv, a, w[5], w[1:5])
    _or(b, w[0], w[5], out, w[6])
    b.clear(w[7])
    b.not_(out, w[7], C['PTMP29'])
    _cp(b, out, w[7], SCRATCH)


def desc_leer(b, d, off, out, w):
    idx, tmp = w[0], w[1]
    _mul_const(b, d, idx, DESC_STRIDE, w)
    b.add(idx, off)
    _inflate.leer_dinamico(b, PAT_DESC_BASE, idx, out, tmp)


def desc_escribir(b, d, off, val, w):
    idx, tmp = w[0], w[1]
    _mul_const(b, d, idx, DESC_STRIDE, w)
    b.add(idx, off)
    _inflate.escribir_dinamico(b, PAT_DESC_BASE, idx, val, tmp)


def op_leer(b, idx_abs, out, tmp):
    _inflate.leer_dinamico(b, PAT_OPS_BASE, idx_abs, out, tmp)


def op_escribir(b, idx_abs, val, tmp):
    _inflate.escribir_dinamico(b, PAT_OPS_BASE, idx_abs, val, tmp)


# offsets de descriptor
D_STATE, D_OBJ, D_DEPTH, D_OPSTART, D_OPCNT, D_PAINT, D_TILING, D_RES = (
    0, 1, 2, 3, 4, 5, 6, 7)
D_BBOX = 8          # x0s,x0m,y0s,y0m,x1s,x1m,y1s,y1m
D_STEP = 16         # xs,xm,ys,ym
D_MAT = 20          # 6 floats = 18 celdas
D_INV = 38          # 6 floats = 18 celdas


def desc_campo(b, d, off, out, w):
    desc_leer(b, d, off, out, w)


def desc_poner(b, d, off, val, w):
    desc_escribir(b, d, off, val, w)


def desc_leer_mat(b, d, off_base, dest, w):
    """Lee 6 floats del descriptor a `dest` (lista de 6 triples)."""
    for i in range(6):
        for j in range(3):
            desc_leer(b, d, off_base + 3 * i + j, dest[i][j], w)


def desc_escribir_mat(b, d, off_base, src, w):
    for i in range(6):
        for j in range(3):
            desc_escribir(b, d, off_base + 3 * i + j, src[i][j], w)

# ---------------------------------------------------------------------------
# Parseo de diccionario de patron y arbol de patrones (worklist)
# ---------------------------------------------------------------------------
def _leer_clave(b, pars, clave, w):
    """clave del diccionario PB_DICT: pos en PB_DESC0 y found en PB_FOUND."""
    pars.scan_key_dict('PB_DICT', clave, 'PB_DESC0', 'PB_FOUND')


def _pos_key(b, pars, clave, found_cell, w):
    _leer_clave(b, pars, clave, w)
    _cp(b, found_cell, C['PAT_FOUND'], SCRATCH)


def _leer_array_num(b, pars, kind, dest, count, w):
    """Lee '[' y `count` numeros PDF (kind 'fixed' o 'float') a dest."""
    pars.saltar_ws('PB_DESC0')
    _pdf_leer(b, pars, 'PB_DESC0', w[0])
    f = w[1]
    _eq_const(b, w[0], 91, f)
    def abre():
        b.add(pars.c['PB_DESC0'], 1)
    _if(b, f, abre)
    for i in range(count):
        if kind == 'fixed':
            os_, om_ = dest[i * 2], dest[i * 2 + 1]
            parse_pdf_fixed(b, pars, 'PB_DESC0', os_, om_, w)
        else:
            os_, om_, oe_ = dest[i * 3], dest[i * 3 + 1], dest[i * 3 + 2]
            parse_pdf_float(b, pars, 'PB_DESC0', os_, om_, oe_, w)


def _sm_swap(b, a_s, a_m, b_s, b_m, t_s, t_m):
    _cp(b, t_s, a_s, SCRATCH); _cp(b, t_m, a_m, SCRATCH)
    _cp(b, a_s, b_s, SCRATCH); _cp(b, a_m, b_m, SCRATCH)
    _cp(b, b_s, t_s, SCRATCH); _cp(b, b_m, t_m, SCRATCH)


def parsear_patron_obj(b, pars, d, obj_off, w):
    """Parsea el objeto PDF en obj_off al descriptor d; deja C['PAT_OK']."""
    mt = W_EV          # 0..17 matriz float temporal; 18..35 inversa;
    # 36..47 bbox/steps/temporales
    # estado inicial del descriptor
    desc_poner(b, d, D_STATE, C['PAT_OK'], w)  # placeholder; se fija al final
    desc_poner(b, d, D_OBJ, obj_off, w)
    desc_poner(b, d, D_OPSTART, C['PAT_OP_TOTAL'], w)
    b.clear(C['PAT_TMP2']); desc_poner(b, d, D_OPCNT, C['PAT_TMP2'], w)
    b.clear(C['PAT_TMP2']); b.add(C['PAT_TMP2'], 1)
    desc_poner(b, d, D_PAINT, C['PAT_TMP2'], w)   # default 1
    desc_poner(b, d, D_TILING, C['PAT_TMP2'], w)  # default 1
    b.clear(C['PAT_TMP2']); desc_poner(b, d, D_RES, C['PAT_TMP2'], w)
    # matriz identidad por defecto
    ident = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    for i, val in enumerate(ident):
        s, m, e = mt[3 * i], mt[3 * i + 1], mt[3 * i + 2]
        b.clear(s); b.clear(m); b.clear(e)
        if val:
            b.set(m, int(val * FIX))
            b.add(e, BIAS)
        else:
            b.add(e, BIAS)
    # bbox/steps temporales a cero
    for i in range(36, 48):
        b.clear(mt[i])
    # posicion del diccionario
    _cp(b, pars.c['RT_OBJ'], obj_off, SCRATCH)
    b.clear(pars.c['RT_KIND'])
    pars.emitir_pos_objeto_runtime('PB_DESC0')
    _cp(b, C['PAT_DICT'], C['DESC_TMP'], SCRATCH)
    fail = C['PAT_PEND']
    b.clear(fail)
    PINTOR.pon('CELN', d)
    PINTOR.corre('cel_vacia')

    # PatternType == 1
    _leer_clave(b, pars, b'/PatternType', w)
    def con_pt():
        pars.saltar_ws('PB_DESC0')
        parse_pdf_fixed(b, pars, 'PB_DESC0', W_PA[40], W_PA[41], w)
        # comparar con 1.0 = 65536
        b.clear(W_PA[42]); b.add(W_PA[42], 1)
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16,
                                  val=W_PA[42], out=W_PA[43],
                                  kcell=W_PA[44], t1=W_PA[45])
        _eq_cell(b, W_PA[41], W_PA[43], W_PA[46], W_PA)
        _eq_cell(b, W_PA[40], CONST['C0'], W_PA[47], W_PA)
        _and(b, W_PA[46], W_PA[47], W_PA[48], W_PA[49])
        _if0(b, W_PA[48], lambda: b.set(fail, 1))
    _if(b, C['PAT_FOUND'], con_pt)

    # PaintType: 1, con sus colores; 2, con el de quien lo use
    b.clear(C['PAT_PAINT']); b.add(C['PAT_PAINT'], 1)
    _leer_clave(b, pars, b'/PaintType', w)
    def con_paint():
        pars.saltar_ws('PB_DESC0')
        parse_pdf_fixed(b, pars, 'PB_DESC0', W_PA[40], W_PA[41], w)
        b.clear(W_PA[42]); b.add(W_PA[42], 1)
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16,
                                  val=W_PA[42], out=W_PA[43],
                                  kcell=W_PA[44], t1=W_PA[45])
        _eq_cell(b, W_PA[41], W_PA[43], W_PA[46], W_PA)
        _eq_cell(b, W_PA[40], CONST['C0'], W_PA[47], W_PA)
        _and(b, W_PA[46], W_PA[47], W_PA[48], W_PA[49])
        _if0(b, W_PA[48], lambda: b.add(C['PAT_PAINT'], 1))
        desc_poner(b, d, D_PAINT, C['PAT_PAINT'], w)
    _if(b, C['PAT_FOUND'], con_paint)

    # TilingType (se guarda)
    _leer_clave(b, pars, b'/TilingType', w)
    def con_tiling():
        pars.saltar_ws('PB_DESC0')
        parse_pdf_fixed(b, pars, 'PB_DESC0', W_PA[40], W_PA[41], w)
        # a entero truncado
        b.clear(W_PA[42])
        b.copy(W_PA[41], W_PA[42], SCRATCH)
        # dividir por 65536 mediante desplazamiento derecho 16 no soportado
        # (shift max 16 si: usar 2 x shift 8)
        indice.descomponer_pow2(b, anchor=C['ANCHOR'], shift=8,
                                val=W_PA[42], q=W_PA[43], rem=W_PA[44],
                                kcell=W_PA[45], flag=W_PA[46],
                                less=W_PA[47], ge=W_PA[48],
                                t1=W_PA[49], t2=W_PA[50], t3=W_PA[51],
                                t4=W_PA[52])
        indice.descomponer_pow2(b, anchor=C['ANCHOR'], shift=8,
                                val=W_PA[43], q=W_PA[53], rem=W_PA[44],
                                kcell=W_PA[45], flag=W_PA[46],
                                less=W_PA[47], ge=W_PA[48],
                                t1=W_PA[49], t2=W_PA[50], t3=W_PA[51],
                                t4=W_PA[52])
        desc_poner(b, d, D_TILING, W_PA[53], w)
    _if(b, C['PAT_FOUND'], con_tiling)

    # BBox
    _leer_clave(b, pars, b'/BBox', w)
    def con_bbox():
        _leer_array_num(b, pars, 'fixed', mt[36:44], 4, w)
        # normalizar x0<x1, y0<y1
        sm_lt(b, mt[40], mt[41], mt[36], mt[37], W_PA[40], W_AR)
        def swap_x():
            _sm_swap(b, mt[36], mt[37], mt[40], mt[41],
                     mt[44], mt[45])
        _if(b, W_PA[40], swap_x)
        sm_lt(b, mt[42], mt[43], mt[38], mt[39], W_PA[40], W_AR)
        def swap_y():
            _sm_swap(b, mt[38], mt[39], mt[42], mt[43],
                     mt[44], mt[45])
        _if(b, W_PA[40], swap_y)
        for i in range(8):
            desc_poner(b, d, D_BBOX + i, mt[36 + i], w)
    _if(b, C['PAT_FOUND'], con_bbox)

    # XStep
    _leer_clave(b, pars, b'/XStep', w)
    def con_xstep():
        pars.saltar_ws('PB_DESC0')
        parse_pdf_fixed(b, pars, 'PB_DESC0', mt[44], mt[45], w)
        b.clear(mt[44])  # paso positivo
        desc_poner(b, d, D_STEP + 0, mt[44], w)
        desc_poner(b, d, D_STEP + 1, mt[45], w)
    _if(b, C['PAT_FOUND'], con_xstep)

    # YStep
    _leer_clave(b, pars, b'/YStep', w)
    def con_ystep():
        pars.saltar_ws('PB_DESC0')
        parse_pdf_fixed(b, pars, 'PB_DESC0', mt[46], mt[47], w)
        b.clear(mt[46])
        desc_poner(b, d, D_STEP + 2, mt[46], w)
        desc_poner(b, d, D_STEP + 3, mt[47], w)
    _if(b, C['PAT_FOUND'], con_ystep)

    # Matrix
    _leer_clave(b, pars, b'/Matrix', w)
    def con_matrix():
        _leer_array_num(b, pars, 'float', mt[0:18], 6, w)
    _if(b, C['PAT_FOUND'], con_matrix)
    for i in range(18):
        desc_poner(b, d, D_MAT + i, mt[i], w)

    # Resources
    _leer_clave(b, pars, b'/Resources', w)
    def con_res():
        pars.saltar_ws('PB_DESC0')
        pars.resolver_valor_dict('PB_DESC0', 'PB_OUT', 'PB_OK')
        _if(b, C['PAT_OK2'],
            lambda: desc_poner(b, d, D_RES, C['PAT_TMP0'], w))
    _if(b, C['PAT_FOUND'], con_res)

    # Stream (Flate o plano) -> PAT_STREAM_BASE
    _cp(b, pars.c['FORM_OFF'], obj_off, SCRATCH)
    _cp(b, pars.c['FORM_OBJ'], obj_off, SCRATCH)
    pars.poner('FORM_DSTOFF', 0)
    pars.poner('FORM_CAP', PAT_STREAM_CAP)
    pars.cargar_form_stream(max_len=PAT_STREAM_CAP, base=PAT_STREAM_BASE)
    _cp(b, C['PAT_STREAM_LEN'], pars.c['FORM_LEN'], SCRATCH)
    pars.poner('FORM_CAP', FORM_AP_MAX)
    # si no cabe se ejecuta: la lista, vacía, no vale
    _cp(b, C['PAT_LARGO'], pars.c['ST_TRUNC'], SCRATCH)

    _if0(b, pars.c['ST_OK'], lambda: _if0(
        b, C['PAT_LARGO'], lambda: b.set(fail, 1)))
    # contenido -> ops, dos veces: la lista exacta del pintor (mosaico.py) y
    # las cajas de aquí, que solo usan los patrones con otro patrón dentro
    def con_stream():
        leer_celda(b, pars, d, w)
        # las cajas no saben de color ajeno
        _eq_const(b, C['PAT_PAINT'], 1, W_PA[40])

        def cajas():
            _poner_limite(b, W_PA[41], PAT_CAJAS_CAP)
            _lt_u(b, C['PAT_STREAM_LEN'], W_PA[41], W_PA[42], W_PA[43:47])
            _if(b, W_PA[42], lambda: parsear_contenido(b, pars, d, w))
        _if(b, W_PA[40], cajas)
    _if0(b, fail, con_stream)
    # inversa de la matriz
    def con_inv():
        desc_leer_mat(b, d, D_MAT, mat_cells_ev(0), w)
        okc = C['PAT_TMP0']
        mat_inv(b, mat_cells_ev(0), mat_cells_ev(18), okc, W_FL)
        _if0(b, okc, lambda: b.set(fail, 1))
        desc_escribir_mat(b, d, D_INV, mat_cells_ev(18), w)
    _if0(b, fail, con_inv)
    # estado final
    b.clear(C['PAT_TMP2']); b.add(C['PAT_TMP2'], 2)
    _if(b, fail, lambda: (b.clear(C['PAT_TMP2']), b.add(C['PAT_TMP2'], 3)))
    desc_poner(b, d, D_STATE, C['PAT_TMP2'], w)
    b.clear(C['PAT_OK'])
    b.not_(fail, C['PAT_OK'], C['PTMP29'])


# Acceso al pintor único; lo pone lector.py: pin(nombre), pon(nombre, celda),
# saca(nombre, celda), corre(método); y de `funcion_lee`, color(desc, dst,
# operando), fun(nombre), dato(nombre, celda) y orden(método)
PINTOR = None


def leer_celda(b, pars, d, w):
    """Pasa el contenido de PAT_STREAM_BASE a la lista del patrón d."""
    p = PINTOR
    p.pon('CELN', d)
    p.pon('CPT', C['PAT_PAINT'])
    for i, n in enumerate(('CBAS', 'CBAM', 'CBBS', 'CBBM',
                           'CBCS', 'CBCM', 'CBDS', 'CBDM')):
        desc_leer(b, d, D_BBOX + i, p.pin(n), w)
    desc_leer(b, d, D_STEP + 1, p.pin('CSX'), w)
    desc_leer(b, d, D_STEP + 3, p.pin('CSY'), w)
    for i in range(18):
        desc_leer(b, d, D_MAT + i, p.pin('MP%d%s' % (i // 3, 'SME'[i % 3])), w)
    p.corre('cel_ini')
    pos, sigue = C['PAT_CPOS'], C['PAT_CLEN']
    b.clear(pos)
    b.set(sigue, 1)

    def espacio():
        """cs con nombre: se busca en los recursos de la celda"""
        b.clear(p.pin('JRES'))
        desc_leer(b, d, D_RES, pars.c['RT_RES'], w)
        _cp(b, pars.c['RT_NHASH'], p.pin('JNH'), SCRATCH)
        _cp(b, pars.c['RT_NLEN'], p.pin('JNL'), SCRATCH)

        def busca():
            pars.emitir_extraer_colorspace_runtime('RT_CS_T', 'RT_CS_N',
                                                   'RT_VALIDO')
            _if(b, pars.c['RT_VALIDO'], lambda: _cp(
                b, p.pin('JRES'), pars.c['RT_CS_DESC'], SCRATCH))
            # para quien eligió el patrón, es si este tiene un color fijo
            b.clear(pars.c['RT_VALIDO'])
        b.clear(W_PA[40])
        b.is_nonzero(pars.c['RT_RES'], W_PA[40], W_PA[41], SCRATCH)
        _if(b, W_PA[40], busca)
        p.corre('cel_espacio')

    def color():
        def operando(k):
            # la celda solo guarda cuatro: los demás son cero
            for n in ('FPA', 'FPB', 'FPC'):
                b.clear(p.fun(n))
            for i in range(4):
                _eq_const(b, k, i, W_PA[45])
                _if(b, W_PA[45], lambda i=i: [
                    p.dato(n, p.pin('JO%d%s' % (i, s)))
                    for n, s in (('FPA', 'S'), ('FPB', 'I'), ('FPC', 'C'))])
            p.orden('operando_partido')
        p.color(p.pin('JRES'), [p.pin(n) for n in ('R0', 'G0', 'B0')],
                operando)
        p.corre('cel_color')

    def estado():
        """gs: las opacidades; con algo más, la lista no vale"""
        pars._asegurar_celdas('RT_GS_FIN')
        desc_leer(b, d, D_RES, pars.c['RT_RES'], w)
        _cp(b, pars.c['RT_NHASH'], p.pin('JNH'), SCRATCH)
        _cp(b, pars.c['RT_NLEN'], p.pin('JNL'), SCRATCH)

        def busca(clave, cuerpo):
            pars.scan_key_en('RT_GS_FIN', 'RT_OBJ', clave, b'endobj',
                             'RT_POS', 'RT_FOUND')
            pars.si('RT_FOUND', cuerpo)

        def opacidad(n):
            pars.emitir_leer_numero_byte_runtime('RT_POS', 'RT_CA')
            _cp(b, p.pin(n), pars.c['RT_CA'], SCRATCH)

        def salvo(palabra):
            pars.saltar_ws('RT_POS')
            pars.consumir_palabra('RT_POS', palabra, 'RT_OK')
            pars.si_cero('RT_OK', lambda: b.clear(p.pin('JOK')))

        def hay():
            pars.fin_de_dict('RT_OBJ', 'RT_GS_FIN')
            busca(b'/ca', lambda: opacidad('JAF'))
            busca(b'/CA', lambda: opacidad('JAT'))
            busca(b'/BM', lambda: salvo(b'/Normal'))
            busca(b'/SMask', lambda: salvo(b'/None'))
            for clave in (b'/LW', b'/D'):
                busca(clave, lambda: b.clear(p.pin('JOK')))

        def con_recursos():
            pars.emitir_localizar_recurso_runtime(b'ExtGState', 'RT_RES')
            pars.si('RT_OK', hay)
        b.clear(W_PA[40])
        b.is_nonzero(pars.c['RT_RES'], W_PA[40], W_PA[41], SCRATCH)
        _if(b, W_PA[40], con_recursos)

    def hijo():
        """Un patrón de los recursos de la celda; si es nuevo, a la cola"""
        desc_leer(b, d, D_RES, pars.c['RT_RES'], w)
        _cp(b, pars.c['RT_NHASH'], p.pin('JNH'), SCRATCH)
        _cp(b, pars.c['RT_NLEN'], p.pin('JNL'), SCRATCH)
        hay, sin, cual = C['PAT_HIJO_OK'], C['PAT_HIJO_NO'], C['PAT_HIJO']
        b.clear(hay)

        def apunta():
            _cp(b, C['PAT_HIJO_OFF'], pars.c['RT_OBJ'], SCRATCH)
            _desc_buscar_off(b, C['PAT_HIJO_OFF'], cual, hay, w)
            b.clear(sin)
            b.not_(hay, sin, C['PTMP29'])

            def nuevo():
                b.clear(C['PAT_TMP1'])
                _desc_nuevo(b, C['PAT_HIJO_OFF'], C['PAT_TMP1'], cual, hay, w)
            _if(b, sin, nuevo)

        def busca():
            pars.emitir_localizar_recurso_runtime(b'Pattern', 'RT_RES')
            _if(b, pars.c['RT_OK'],
                lambda: _if0(b, pars.c['RT_KIND'], apunta))
        b.clear(W_PA[40])
        b.is_nonzero(pars.c['RT_RES'], W_PA[40], W_PA[41], SCRATCH)
        _if(b, W_PA[40], busca)

        def es():
            p.pon('CELH', cual)
            p.corre('cel_hijo')
        _if(b, hay, es)

    def byte():
        # tras el último va un espacio, que cierra la palabra pendiente
        _lt_u(b, pos, C['PAT_STREAM_LEN'], sigue, w[50:54])
        b.clear(p.pin('BY')); b.add(p.pin('BY'), 32)
        _if(b, sigue, lambda: _st_leer(b, pos, p.pin('BY')))
        b.add(pos, 1)
        p.corre('cel_byte')
        _eq_const(b, p.pin('JPIDE'), 1, W_PA[42])
        _eq_const(b, p.pin('JPIDE'), 2, W_PA[43])
        _eq_const(b, p.pin('JPIDE'), 3, W_PA[44])
        _eq_const(b, p.pin('JPIDE'), 4, W_PA[46])
        b.clear(p.pin('JPIDE'))
        _if(b, W_PA[42], espacio)
        _if(b, W_PA[43], color)
        _if(b, W_PA[44], estado)
        _if(b, W_PA[46], hijo)
    b.while_(sigue, byte)
    _if(b, C['PAT_LARGO'], lambda: b.clear(p.pin('JOK')))
    p.corre('cel_fin')
    p.corre('mira_celda')


def es_directo(b, patron_id_cell):
    """CELDIR del pintor = el patrón activo se pinta con pinta_celda"""
    p = PINTOR
    b.clear(p.pin('CELDIR'))
    b.clear(W_PA[61]); b.add(W_PA[61], 17)
    _lt_u(b, patron_id_cell, W_PA[61], W_PA[60], W_PA[56:60])

    def mira():
        p.pon('CELN', patron_id_cell)
        b.sub(p.pin('CELN'), 17)
        p.corre('mira_celda')
    _if0(b, W_PA[60], mira)


def _tira_a_entero(b, tira, s, m):
    """Tira decimal -> signo y magnitud en diezmilésimas"""
    b.clear(m)
    for j in reversed(range(12)):
        _mul10(b, m, W_PA[40])
        b.copy(tira + 1 + j, m, SCRATCH)
    if s is not None:
        _cp(b, s, tira, SCRATCH)


def matriz_directo(b, escala_x, escala_y):
    """Pasa al pintor la matriz del patrón CELN (tras es_directo)."""
    p = PINTOR
    for i in range(6):
        for j, s in enumerate('SME'):
            desc_leer(b, p.pin('CELN'), D_MAT + 3 * i + j,
                      p.pin('MP%d%s' % (i, s)), W_BM)
        _tira_a_entero(b, DEF_CTM[i], p.pin('MD%dS' % i), p.pin('MD%dM' % i))
    _tira_a_entero(b, escala_x, None, p.pin('MEX'))
    _tira_a_entero(b, escala_y, None, p.pin('MEY'))
    p.corre('cel_matriz')


def mat_cells_ev(off):
    return [(W_EV[off + 3 * i], W_EV[off + 3 * i + 1], W_EV[off + 3 * i + 2])
            for i in range(6)]


def _desc_buscar_off(b, obj_off, out_idx, found, w):
    """Busca obj_off en la tabla de descriptores; found=1 y out_idx."""
    # w: >= 16 celdas
    d = w[0]; flag = w[1]; val = w[2]; eq = w[3]; lim = w[4]
    b.clear(out_idx); b.clear(found)
    b.clear(d); b.set(flag, 1)
    b.clear(lim); b.copy(C['PAT_DESC_N'], lim, SCRATCH)
    def loop():
        b.clear(flag)
        _lt_u(b, d, lim, w[5], w[6:10])
        def dentro():
            desc_leer(b, d, D_OBJ, val, W_BM)
            _eq_cell(b, val, obj_off, eq, w[10:20])
            def igual():
                _cp(b, out_idx, d, SCRATCH)
                b.set(found, 1)
            _if(b, eq, igual)
            def sigue():
                b.add(d, 1)
                _lt_u(b, d, lim, flag, w[6:10])
            _if0(b, eq, sigue)
        _if(b, w[5], dentro)
    b.while_(flag, loop)


def _desc_nuevo(b, obj_off, depth, out_idx, ok, w):
    """Crea descriptor pendiente si hay sitio; ok=1 y out_idx."""
    b.clear(ok)
    b.clear(out_idx)
    f = w[0]
    b.clear(w[4]); b.add(w[4], MAX_PAT)
    _lt_u(b, C['PAT_DESC_N'], w[4], f, [w[1], w[2], w[3], w[5]])
    def hay():
        _cp(b, out_idx, C['PAT_DESC_N'], SCRATCH)
        b.add(C['PAT_DESC_N'], 1)
        b.clear(C['PAT_TMP2']); b.add(C['PAT_TMP2'], 1)
        desc_poner(b, out_idx, D_STATE, C['PAT_TMP2'], w)
        desc_poner(b, out_idx, D_OBJ, obj_off, w)
        desc_poner(b, out_idx, D_DEPTH, depth, w)
        b.set(ok, 1)
    _if(b, f, hay)


def seleccionar_patron(b, pars, patron_id_cell, w=None):
    """Resuelve /Pattern <nombre actual> y prepara su arbol.

    Precondicion: RT_RES/RT_NHASH/RT_NLEN ya puestos (preparar_runtime_busqueda).
    Devuelve 1 en C['PAT_OK'] si todo bien; deja C['PAT_ROOT'] con el indice
    del descriptor raiz y fija patron_id_cell = 17 + root.
    """
    if w is None:
        w = W_PA
    # resolver objeto del recurso
    pars.emitir_localizar_recurso_runtime(b'Pattern', 'RT_RES')
    okc = C['PAT_OK']
    b.clear(okc)
    # exigir RT_OK y RT_KIND==0 (referencia a objeto stream)
    _if(b, pars.c['RT_OK'], lambda: None)
    # comprobar kind
    fkind = C['PAT_TMP2']
    b.clear(fkind)
    b.not_(pars.c['RT_KIND'], fkind, C['PTMP29'])
    def con_ref():
        _cp(b, C['PAT_ROOT_OFF'], pars.c['RT_OBJ'], SCRATCH)
        # buscar en cache o crear
        idx = C['PAT_ROOT']
        found = C['PAT_FOUND']
        _desc_buscar_off(b, C['PAT_ROOT_OFF'], idx, found, w)
        def nuevo():
            depth0 = C['PAT_TMP1']
            b.clear(depth0)
            _desc_nuevo(b, C['PAT_ROOT_OFF'], depth0, idx, C['PAT_OK2'], w)
            _if(b, C['PAT_OK2'], lambda: b.set(okc, 1))
        _if0(b, found, nuevo)
        _if(b, found, lambda: b.set(okc, 1))
    # RT_OK viene de pars; si no hay ref, fallo
    _if(b, pars.c['RT_OK'], lambda: _if(b, fkind, con_ref))
    # loop: repetir hasta que no haya pendientes; usamos PAT_PEND como
    # condicion pero parsear_patron_obj puede anadir hijos
    # leer un patrón, él o sus hijos, cambia PAT_OK
    hay_raiz = C['PAT_HAY']
    _cp(b, hay_raiz, okc, SCRATCH)
    b.set(C['PAT_TMP0'], 1)
    def vuelta():
        b.clear(C['PAT_TMP0'])
        # buscar uno pendiente
        d = C['PAT_CUR']; val = C['PAT_TMP1']; lim = C['PAT_TMP2']
        eq = C['PAT_FOUND']
        b.clear(d); b.clear(lim); b.copy(C['PAT_DESC_N'], lim, SCRATCH)
        b.clear(C['PAT_PEND'])
        b.set(C['PAT_TMP0'], 1)
        def busca():
            b.clear(C['PAT_TMP0'])
            _lt_u(b, d, lim, W_PA[60], w[0:4])
            def dentro():
                desc_leer(b, d, D_STATE, val, w)
                _eq_const(b, val, 1, eq)
                def es():
                    b.set(C['PAT_PEND'], 1)
                _if(b, eq, es)
                def sigue():
                    b.add(d, 1)
                    _lt_u(b, d, lim, C['PAT_TMP0'], w[0:4])
                _if0(b, eq, sigue)
            _if(b, W_PA[60], dentro)
        b.while_(C['PAT_TMP0'], busca)
        def parsea():
            desc_leer(b, C['PAT_CUR'], D_OBJ, C['PAT_TMP1'], w)
            parsear_patron_obj(b, pars, C['PAT_CUR'], C['PAT_TMP1'], w)
            b.set(C['PAT_TMP0'], 1)
        _if(b, C['PAT_PEND'], parsea)
    b.while_(C['PAT_TMP0'], vuelta)
    _cp(b, okc, hay_raiz, SCRATCH)
    # comprobar estado del root
    def final():
        st = C['PAT_TMP2']
        desc_leer(b, C['PAT_ROOT'], D_STATE, st, w)
        _eq_const(b, st, 2, C['PAT_TMP1'])
        def bien():
            b.set(okc, 1)
            b.clear(patron_id_cell)
            b.copy(C['PAT_ROOT'], patron_id_cell, SCRATCH)
            b.add(patron_id_cell, 17)
        _if(b, C['PAT_TMP1'], bien)
    _if(b, okc, final)
    return okc


# ---------------------------------------------------------------------------
# Parser de contenido de la baldosa
# ---------------------------------------------------------------------------
def _st_leer(b, pos, out):
    _inflate.leer_dinamico(b, PAT_STREAM_BASE, pos, out, C['PTMP20'])


def _st_skip_ws(b, pos, ch, w):
    """Avanza pos sobre blancos y comentarios %...; deja ch en el byte actual."""
    flag = w[0]
    f = w[1]
    ok = w[10]          # celda distinta de ch (que puede ser w[5])
    b.set(flag, 1)
    def paso():
        b.clear(flag)
        _lt_u(b, pos, C['PAT_CLEN'], ok, w[11:15])
        def hay():
            _st_leer(b, pos, ch)
            for val in (0, 9, 10, 12, 13, 32):
                _eq_const(b, ch, val, f)
                def av():
                    b.add(pos, 1)
                    b.set(flag, 1)
                _if(b, f, av)
            _eq_const(b, ch, 37, f)
            def com():
                b.add(pos, 1)
                b.set(flag, 1)
                def paso_com():
                    b.clear(flag)
                    _lt_u(b, pos, C['PAT_CLEN'], ok, w[11:15])
                    def dentro():
                        _st_leer(b, pos, ch)
                        b.add(pos, 1)
                        _eq_const(b, ch, 10, f)
                        _eq_const(b, ch, 13, w[2])
                        _or(b, f, w[2], w[3], w[4])
                        def sigue():
                            b.set(flag, 1)
                        _if0(b, w[3], sigue)
                    _if(b, ok, dentro)
                b.while_(flag, paso_com)
                b.set(flag, 1)
            _if(b, f, com)
        _if(b, ok, hay)
    b.while_(flag, paso)

def _st_delim(b, ch, out, w):
    """out=1 si ch es blanco o delimitador PDF."""
    f = w[0]
    b.clear(out)
    for val in (0, 9, 10, 12, 13, 32, 40, 41, 60, 62, 91, 93, 123, 125,
                47, 37):
        _eq_const(b, ch, val, f)
        def marca():
            b.set(out, 1)
        _if(b, f, marca)


def parse_stream_fixed(b, pos, os, om, ok, w):
    """Numero PDF en el stream (pos -> tras digitos, en delimitador)."""
    # w: >= 24 celdas
    ent, frac, fcnt, sign, any, ch, flag, dig = (w[0], w[1], w[2], w[3],
                                                 w[4], w[5], w[6], w[7])
    for x in (ent, frac, fcnt, sign, any, ch, flag, dig, os, om, ok):
        b.clear(x)
    _st_skip_ws(b, pos, ch, w)
    _st_leer(b, pos, ch)
    f = w[8]
    _eq_const(b, ch, 45, f)
    def menos():
        b.set(sign, 1); b.add(pos, 1); _st_leer(b, pos, ch)
    _if(b, f, menos)
    _eq_const(b, ch, 43, f)
    def mas():
        b.add(pos, 1); _st_leer(b, pos, ch)
    _if(b, f, mas)
    def es_dig():
        _es_digito(b, ch, dig, w[8:16])
    b.set(flag, 1)
    def loop_ent():
        b.clear(flag)
        es_dig()
        def paso():
            b.set(any, 1)
            _mul10(b, ent, w[8])
            b.clear(w[9]); b.copy(ch, w[9], SCRATCH); b.sub(w[9], 48)
            b.copy(w[9], ent, SCRATCH)
            b.add(pos, 1)
            _st_leer(b, pos, ch)
            b.set(flag, 1)
        _if(b, dig, paso)
    b.while_(flag, loop_ent)
    _eq_const(b, ch, 46, f)
    def punto():
        b.add(pos, 1)
        _st_leer(b, pos, ch)
        b.set(flag, 1)
        def loop_frac():
            b.clear(flag)
            es_dig()
            def paso():
                b.clear(w[10]); b.copy(fcnt, w[10], SCRATCH)
                b.clear(w[11]); b.add(w[11], 5)
                _lt_u(b, w[10], w[11], w[12], w[13:17])
                def acum():
                    b.set(any, 1)
                    _mul10(b, frac, w[8])
                    b.clear(w[9]); b.copy(ch, w[9], SCRATCH); b.sub(w[9], 48)
                    b.copy(w[9], frac, SCRATCH)
                    b.add(fcnt, 1)
                _if(b, w[12], acum)
                b.add(pos, 1)
                _st_leer(b, pos, ch)
                b.set(flag, 1)
            _if(b, dig, paso)
        b.while_(flag, loop_frac)
    _if(b, f, punto)
    _cp(b, ok, any, SCRATCH)
    # conversion
    indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16, val=ent,
                              out=om, kcell=w[8], t1=w[9])
    fz = w[10]
    b.clear(fz); b.is_zero(fcnt, fz, w[11], SCRATCH)
    def con_frac():
        b.clear(w[8])
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16,
                                  val=frac, out=w[8], kcell=w[9], t1=w[10])
        b.clear(w[12]); b.add(w[12], 1)
        cnt = w[13]; b.clear(cnt); b.copy(fcnt, cnt, SCRATCH)
        def p10():
            b.sub(cnt, 1)
            _mul10(b, w[12], w[14])
        b.while_(cnt, p10)
        b.clear(w[15])
        indice.div_u(b, C['ANCHOR'], w[8], w[12], w[15], w[16:24])
        b.copy(w[15], om, SCRATCH)
    _if0(b, fz, con_frac)
    b.clear(w[11]); b.is_zero(om, w[11], w[12], SCRATCH)
    _if(b, w[11], lambda: b.clear(sign))
    _cp(b, os, sign, SCRATCH)


def _ctm_aplicar(b, xs, xm, ys, ym, oxs, oxm, oys, oym, w):
    """(ox,oy) = CTM actual * (x,y) en Q16.16 signo-magnitud."""
    t = W_MT[0:12]
    sm_mul(b, t[0], t[1], C['CTM_S0'], C['CTM_M0'], xs, xm, W_AR)
    sm_mul(b, t[2], t[3], C['CTM_S2'], C['CTM_M2'], ys, ym, W_AR)
    sm_add(b, t[4], t[5], t[0], t[1], t[2], t[3], W_AR)
    sm_add(b, oxs, oxm, t[4], t[5], C['CTM_S4'], C['CTM_M4'], W_AR)
    sm_mul(b, t[0], t[1], C['CTM_S1'], C['CTM_M1'], xs, xm, W_AR)
    sm_mul(b, t[2], t[3], C['CTM_S3'], C['CTM_M3'], ys, ym, W_AR)
    sm_add(b, t[4], t[5], t[0], t[1], t[2], t[3], W_AR)
    sm_add(b, oys, oym, t[4], t[5], C['CTM_S5'], C['CTM_M5'], W_AR)


def _path_add_punto(b, xs, xm, ys, ym, w):
    """Actualiza la caja del camino actual con el punto (fixed)."""
    t = W_MT[12:20]
    f = t[0]
    b.clear(f); b.not_(C['PTH_ACT'], f, C['PTMP29'])
    def init():
        _cp(b, C['PTH_X0S'], xs, SCRATCH); _cp(b, C['PTH_X0M'], xm, SCRATCH)
        _cp(b, C['PTH_Y0S'], ys, SCRATCH); _cp(b, C['PTH_Y0M'], ym, SCRATCH)
        _cp(b, C['PTH_X1S'], xs, SCRATCH); _cp(b, C['PTH_X1M'], xm, SCRATCH)
        _cp(b, C['PTH_Y1S'], ys, SCRATCH); _cp(b, C['PTH_Y1M'], ym, SCRATCH)
        b.set(C['PTH_ACT'], 1)
    _if(b, f, init)
    def upd():
        # min/max x
        sm_lt(b, xs, xm, C['PTH_X0S'], C['PTH_X0M'], f, W_AR)
        def menosx():
            _cp(b, C['PTH_X0S'], xs, SCRATCH); _cp(b, C['PTH_X0M'], xm, SCRATCH)
        _if(b, f, menosx)
        sm_lt(b, C['PTH_X1S'], C['PTH_X1M'], xs, xm, f, W_AR)
        def masx():
            _cp(b, C['PTH_X1S'], xs, SCRATCH); _cp(b, C['PTH_X1M'], xm, SCRATCH)
        _if(b, f, masx)
        sm_lt(b, ys, ym, C['PTH_Y0S'], C['PTH_Y0M'], f, W_AR)
        def menosy():
            _cp(b, C['PTH_Y0S'], ys, SCRATCH); _cp(b, C['PTH_Y0M'], ym, SCRATCH)
        _if(b, f, menosy)
        sm_lt(b, C['PTH_Y1S'], C['PTH_Y1M'], ys, ym, f, W_AR)
        def masy():
            _cp(b, C['PTH_Y1S'], ys, SCRATCH); _cp(b, C['PTH_Y1M'], ym, SCRATCH)
        _if(b, f, masy)
    _if0(b, f, upd)


def _path_add_rect(b, x0s, x0m, y0s, y0m, x1s, x1m, y1s, y1m, w):
    """Transforma las 4 esquinas y guarda una caja en PTH_RECTS[PTH_N]."""
    pts = [(x0s, x0m, y0s, y0m), (x1s, x1m, y0s, y0m),
           (x1s, x1m, y1s, y1m), (x0s, x0m, y1s, y1m)]
    t = W_MT[20:36]
    primero = t[8]
    b.set(primero, 1)
    for (xs, xm, ys, ym) in pts:
        _ctm_aplicar(b, xs, xm, ys, ym, t[9], t[10], t[11], t[12], W_AR)
        def actualiza():
            b.clear(w[0]); b.is_nonzero(primero, w[0], w[1], SCRATCH)
            def inicial():
                for dst, src in ((t[0], t[9]), (t[1], t[10]),
                                 (t[2], t[11]), (t[3], t[12]),
                                 (t[4], t[9]), (t[5], t[10]),
                                 (t[6], t[11]), (t[7], t[12])):
                    _cp(b, dst, src, SCRATCH)
                b.clear(primero)
            def resto():
                sm_lt(b, t[9], t[10], t[0], t[1], w[0], W_AR)
                _if(b, w[0], lambda: (_cp(b, t[0], t[9], SCRATCH),
                                      _cp(b, t[1], t[10], SCRATCH)))
                sm_lt(b, t[4], t[5], t[9], t[10], w[0], W_AR)
                _if(b, w[0], lambda: (_cp(b, t[4], t[9], SCRATCH),
                                      _cp(b, t[5], t[10], SCRATCH)))
                sm_lt(b, t[11], t[12], t[2], t[3], w[0], W_AR)
                _if(b, w[0], lambda: (_cp(b, t[2], t[11], SCRATCH),
                                      _cp(b, t[3], t[12], SCRATCH)))
                sm_lt(b, t[6], t[7], t[11], t[12], w[0], W_AR)
                _if(b, w[0], lambda: (_cp(b, t[6], t[11], SCRATCH),
                                      _cp(b, t[7], t[12], SCRATCH)))
            _if(b, w[0], inicial)
            _if0(b, w[0], resto)
        actualiza()
    b.clear(w[0]); b.add(w[0], MAX_PATH_RECTS)
    _lt_u(b, C['PTH_N'], w[0], w[1], w[2:6])
    def guarda():
        for r in range(MAX_PATH_RECTS):
            _eq_const(b, C['PTH_N'], r, w[0])
            def copia(r=r):
                base = r * 8
                for j in range(8):
                    _cp(b, PTH_RECTS[base + j], t[j], SCRATCH)
            _if(b, w[0], copia)
        b.add(C['PTH_N'], 1)
    _if(b, w[1], guarda)


def _path_commit_sub(b, w):
    """Pasa la caja del subcamino actual (PTH_X0..) a PTH_RECTS."""
    f = w[0]
    b.clear(f); b.is_nonzero(C['PTH_ACT'], f, w[1], SCRATCH)
    def haz():
        b.clear(w[0]); b.add(w[0], MAX_PATH_RECTS)
        _lt_u(b, C['PTH_N'], w[0], w[1], w[2:6])
        def guarda():
            for r in range(MAX_PATH_RECTS):
                _eq_const(b, C['PTH_N'], r, w[0])
                def copia(r=r):
                    base = r * 8
                    src = [C['PTH_X0S'], C['PTH_X0M'], C['PTH_Y0S'],
                           C['PTH_Y0M'], C['PTH_X1S'], C['PTH_X1M'],
                           C['PTH_Y1S'], C['PTH_Y1M']]
                    for j in range(8):
                        _cp(b, PTH_RECTS[base + j], src[j], SCRATCH)
                _if(b, w[0], copia)
            b.add(C['PTH_N'], 1)
        _if(b, w[1], guarda)
        b.clear(C['PTH_ACT'])
    _if(b, f, haz)

def _tok_es(b, texto, out, w):
    """out = (token actual == texto)."""
    f = w[0]; g = w[1]
    b.clear(out)
    _eq_const(b, C['TOK_LEN'], len(texto), f)
    def igual_long():
        ok = w[2]
        b.set(ok, 1)
        for i, ch in enumerate(texto):
            _eq_const(b, C['TOK%d' % i], ord(ch), f)
            def quita():
                b.clear(ok)
            _if0(b, f, quita)
        _cp(b, out, ok, SCRATCH)
    _if(b, f, igual_long)


def _st_leer_palabra(b, pos, w):
    """Lee un operador hasta blanco/delimitador en TOK0..; avanza pos."""
    ch = w[0]
    len_c = C['TOK_LEN']
    for i in range(5):
        b.clear(C['TOK%d' % i])
    b.clear(len_c)
    flag = w[1]
    b.set(flag, 1)
    def paso():
        b.clear(flag)
        _lt_u(b, pos, C['PAT_CLEN'], w[2], w[3:7])
        def dentro():
            _st_leer(b, pos, ch)
            _st_delim(b, ch, w[8], w[9:12])
            def no_delim():
                # guardar si len<4
                for i in range(4):
                    _eq_const(b, len_c, i, w[13])
                    def guarda(i=i):
                        _cp(b, C['TOK%d' % i], ch, SCRATCH)
                    _if(b, w[13], guarda)
                b.clear(w[14]); b.add(w[14], 4)
                _lt_u(b, len_c, w[14], w[15], w[16:20])
                def inc():
                    b.add(len_c, 1)
                def tope():
                    b.clear(len_c); b.add(len_c, 5)
                _if(b, w[15], inc)
                _if0(b, w[15], tope)
                b.add(pos, 1)
                b.set(flag, 1)
            _if0(b, w[8], no_delim)
        _if(b, w[2], dentro)
    b.while_(flag, paso)


def _skip_grupo(b, pos, ch, w, abre, cierra, dobles=False):
    """Salta un grupo equilibrado abre..cierra desde pos (pos en abre)."""
    depth = w[0]; flag = w[1]
    b.clear(depth); b.add(depth, 1)
    b.add(pos, 1)
    b.set(flag, 1)
    def paso():
        b.clear(flag)
        _lt_u(b, pos, C['PAT_CLEN'], w[2], w[3:7])
        def dentro():
            _st_leer(b, pos, ch)
            b.add(pos, 1)
            _eq_const(b, ch, abre, w[8])
            def mas():
                b.add(depth, 1)
            _if(b, w[8], mas)
            _eq_const(b, ch, cierra, w[8])
            def menos():
                b.sub(depth, 1)
            _if(b, w[8], menos)
            b.clear(w[9]); b.is_zero(depth, w[9], w[10], SCRATCH)
            _if0(b, w[9], lambda: b.set(flag, 1))
        _if(b, w[2], dentro)
    b.while_(flag, paso)


def _st_skip_string(b, pos, ch, w):
    """Salta una cadena literal (...) con anidamiento y escapes."""
    depth = w[0]; flag = w[1]
    b.clear(depth); b.add(depth, 1)
    b.add(pos, 1)
    b.set(flag, 1)
    def paso():
        b.clear(flag)
        _lt_u(b, pos, C['PAT_CLEN'], w[2], w[3:7])
        def dentro():
            _st_leer(b, pos, ch)
            b.add(pos, 1)
            _eq_const(b, ch, 92, w[8])
            def escapa():
                b.add(pos, 1)
            _if(b, w[8], escapa)
            _eq_const(b, ch, 40, w[8])
            def mas():
                b.add(depth, 1)
            _if(b, w[8], mas)
            _eq_const(b, ch, 41, w[8])
            def menos():
                b.sub(depth, 1)
            _if(b, w[8], menos)
            b.clear(w[9]); b.is_zero(depth, w[9], w[10], SCRATCH)
            _if0(b, w[9], lambda: b.set(flag, 1))
        _if(b, w[2], dentro)
    b.while_(flag, paso)


def _op_w(b, base_cell, off, val, w):
    idx = w[0]
    _cp(b, idx, base_cell, SCRATCH)
    b.add(idx, off)
    op_escribir(b, idx, val, C['PTMP21'])


def _op_r(b, base_cell, off, out, w):
    idx = w[0]
    _cp(b, idx, base_cell, SCRATCH)
    b.add(idx, off)
    op_leer(b, idx, out, C['PTMP21'])


def _q_save(b):
    for q in range(Q_MAX):
        _eq_const(b, C['Q_DEPTH'], q, W_PA[60])
        def copia(q=q):
            src = [C['CTM_S0'], C['CTM_M0'], C['CTM_S1'], C['CTM_M1'],
                   C['CTM_S2'], C['CTM_M2'], C['CTM_S3'], C['CTM_M3'],
                   C['CTM_S4'], C['CTM_M4'], C['CTM_S5'], C['CTM_M5'],
                   C['FC_R'], C['FC_G'], C['FC_B'], C['FP_FLAG'],
                   C['FP_H'], C['FP_L'], C['SC_R'], C['SC_G'], C['SC_B'],
                   C['SC_W']]
            for i, sc in enumerate(src):
                _cp(b, QSTACK[q][i], sc, SCRATCH)
        _if(b, W_PA[60], copia)
    # incrementar si < Q_MAX
    b.clear(W_PA[61]); b.add(W_PA[61], Q_MAX)
    _lt_u(b, C['Q_DEPTH'], W_PA[61], W_PA[62], W_PA[63:64] + [W_PA[59], W_PA[58], W_PA[57], W_PA[56]])
    def inc():
        b.add(C['Q_DEPTH'], 1)
    _if(b, W_PA[62], inc)


def _q_restore(b):
    f = W_PA[60]
    b.clear(f); b.is_nonzero(C['Q_DEPTH'], f, W_PA[61], SCRATCH)
    def pop():
        b.sub(C['Q_DEPTH'], 1)
        for q in range(Q_MAX):
            _eq_const(b, C['Q_DEPTH'], q, W_PA[60])
            def rest(q=q):
                dst = [C['CTM_S0'], C['CTM_M0'], C['CTM_S1'], C['CTM_M1'],
                       C['CTM_S2'], C['CTM_M2'], C['CTM_S3'], C['CTM_M3'],
                       C['CTM_S4'], C['CTM_M4'], C['CTM_S5'], C['CTM_M5'],
                       C['FC_R'], C['FC_G'], C['FC_B'], C['FP_FLAG'],
                       C['FP_H'], C['FP_L'], C['SC_R'], C['SC_G'],
                       C['SC_B'], C['SC_W']]
                for i, dc in enumerate(dst):
                    _cp(b, dc, QSTACK[q][i], SCRATCH)
            _if(b, W_PA[60], rest)
    _if(b, f, pop)


def _accion_color(b, n, w):
    """Convierte los n operandos en color de relleno (g/rg/k/scn)."""
    if n == 1:
        by = W_PA[60]
        sm_to_byte(b, OPN[0][0], OPN[0][1], by, W_AR)
        _cp(b, C['FC_R'], by, SCRATCH)
        _cp(b, C['FC_G'], by, SCRATCH)
        _cp(b, C['FC_B'], by, SCRATCH)
    elif n == 3:
        for i, dst in enumerate((C['FC_R'], C['FC_G'], C['FC_B'])):
            sm_to_byte(b, OPN[i][0], OPN[i][1], dst, W_AR)
    elif n == 4:
        inks = [W_PA[60], W_PA[61], W_PA[62], W_PA[63]]
        for i in range(4):
            sm_to_byte(b, OPN[i][0], OPN[i][1], inks[i], W_AR)
        for inc, out in ((inks[0], C['FC_R']), (inks[1], C['FC_G']),
                         (inks[2], C['FC_B'])):
            # suma = inc + k; clamp 255; out = 255 - suma
            b.clear(w[0]); b.copy(inc, w[0], SCRATCH)
            b.copy(inks[3], w[0], SCRATCH)
            _lt_u(b, CONST['C255'], w[0], w[1], w[2:6])
            def capa():
                b.clear(w[0]); b.add(w[0], 255)
            _if(b, w[1], capa)
            b.clear(out); b.add(out, 255)
            b.sub_cell(out, w[0], w[1])
    b.clear(C['FP_FLAG'])
    b.clear(C['FP_H']); b.clear(C['FP_L'])


def _accion_color_trazo(b, n, w):
    """Convierte operandos numericos en color de trazo (RG/G/K/SC/SCN)."""
    if n == 1:
        by = W_PA[60]
        sm_to_byte(b, OPN[0][0], OPN[0][1], by, W_AR)
        _cp(b, C['SC_R'], by, SCRATCH)
        _cp(b, C['SC_G'], by, SCRATCH)
        _cp(b, C['SC_B'], by, SCRATCH)
    elif n == 3:
        for i, dst in enumerate((C['SC_R'], C['SC_G'], C['SC_B'])):
            sm_to_byte(b, OPN[i][0], OPN[i][1], dst, W_AR)
    elif n == 4:
        inks = [W_PA[60], W_PA[61], W_PA[62], W_PA[63]]
        for i in range(4):
            sm_to_byte(b, OPN[i][0], OPN[i][1], inks[i], W_AR)
        for inc, out in ((inks[0], C['SC_R']), (inks[1], C['SC_G']),
                         (inks[2], C['SC_B'])):
            b.clear(w[0]); b.copy(inc, w[0], SCRATCH)
            b.copy(inks[3], w[0], SCRATCH)
            _lt_u(b, CONST['C255'], w[0], w[1], w[2:6])
            def capa():
                b.clear(w[0]); b.add(w[0], 255)
            _if(b, w[1], capa)
            b.clear(out); b.add(out, 255)
            b.sub_cell(out, w[0], w[1])


def _accion_ancho(b, w):
    """w: ancho de trazo Q16.16 (magnitud sin signo) desde OPN[0]."""
    b.clear(C['SC_W'])
    f = w[0]
    b.clear(f); b.is_zero(OPN[0][0], f, w[1], SCRATCH)
    def positivo():
        _cp(b, C['SC_W'], OPN[0][1], SCRATCH)
    _if(b, f, positivo)


def _accion_stroke(b, w):
    """Vuelca el trazo de cada caja del camino como op kind=2.

    kind = 2 + (ancho_Q16.16 << 4).  El evaluador pinta la banda entre la
    caja expandida y la encogida por ancho/2 (valido para caminos
    rectangulares, que es lo que usan los patrones de la arena).
    """
    _path_commit_sub(b, w)
    f = w[0]
    b.clear(f); b.is_nonzero(C['PTH_N'], f, w[1], SCRATCH)
    def haz():
        for r in range(MAX_PATH_RECTS):
            rc = W_PA[41]; b.clear(rc); b.add(rc, r)
            _lt_u(b, rc, C['PTH_N'], W_PA[42], W_PA[43:47])
            def rect_r(r=r):
                lim = W_PA[42]; _poner_limite(b, lim, MAX_OPS)
                _lt_u(b, C['PAT_OP_TOTAL'], lim, W_PA[43], W_PA[44:48])
                def haz_op():
                    base = W_PA[40]
                    _mul_const(b, C['PAT_OP_TOTAL'], base, OP_STRIDE, w)
                    # ancho empaquetado en kind
                    ancho = C['SC_W']
                    ktmp = W_PA[56]
                    b.clear(ktmp)
                    indice.desplazar_izq_pow2(
                        b, anchor=C['ANCHOR'], shift=4, val=ancho,
                        out=ktmp, kcell=W_PA[57], t1=W_PA[58])
                    b.add(ktmp, 2)
                    _op_w(b, base, 0, ktmp, w)
                    _op_w(b, base, 1, C['SC_R'], w)
                    _op_w(b, base, 2, C['SC_G'], w)
                    _op_w(b, base, 3, C['SC_B'], w)
                    for j in range(8):
                        _op_w(b, base, 4 + j, PTH_RECTS[r * 8 + j], w)
                    b.add(C['PAT_OP_TOTAL'], 1)
                    b.add(C['PAT_ST_DST'], 1)
                _if(b, W_PA[43], haz_op)
            _if(b, W_PA[42], rect_r)
        b.clear(C['PTH_N'])
        b.clear(C['PTH_ACT'])
    _if(b, f, haz)


def _accion_re(b, w):
    # operandos x y w h -> caja transformada
    if True:
        t = W_PA[32:56]
        # x2 = x + w
        sm_add(b, t[0], t[1], OPN[0][0], OPN[0][1], OPN[2][0], OPN[2][1], W_AR)
        sm_add(b, t[2], t[3], OPN[1][0], OPN[1][1], OPN[3][0], OPN[3][1], W_AR)
        # xmin/xmax en t[4..7], ymin/ymax en t[8..11]
        sm_lt(b, t[0], t[1], OPN[0][0], OPN[0][1], t[12], W_AR)
        def xmenor():
            _cp(b, t[4], t[0], SCRATCH); _cp(b, t[5], t[1], SCRATCH)
            _cp(b, t[6], OPN[0][0], SCRATCH); _cp(b, t[7], OPN[0][1], SCRATCH)
        def xmayor():
            _cp(b, t[4], OPN[0][0], SCRATCH); _cp(b, t[5], OPN[0][1], SCRATCH)
            _cp(b, t[6], t[0], SCRATCH); _cp(b, t[7], t[1], SCRATCH)
        _if(b, t[12], xmenor)
        _if0(b, t[12], xmayor)
        sm_lt(b, t[2], t[3], OPN[1][0], OPN[1][1], t[12], W_AR)
        def ymenor():
            _cp(b, t[8], t[2], SCRATCH); _cp(b, t[9], t[3], SCRATCH)
            _cp(b, t[10], OPN[1][0], SCRATCH); _cp(b, t[11], OPN[1][1], SCRATCH)
        def ymayor():
            _cp(b, t[8], OPN[1][0], SCRATCH); _cp(b, t[9], OPN[1][1], SCRATCH)
            _cp(b, t[10], t[2], SCRATCH); _cp(b, t[11], t[3], SCRATCH)
        _if(b, t[12], ymenor)
        _if0(b, t[12], ymayor)
        _path_add_rect(b, t[4], t[5], t[8], t[9], t[6], t[7], t[10], t[11], w)


def _accion_ml(b, w, es_m=False):
    t = W_PA[32:40]
    if es_m:
        # un m nuevo cierra implicitamente el subcamino anterior
        _path_commit_sub(b, w)
    _ctm_aplicar(b, OPN[0][0], OPN[0][1], OPN[1][0], OPN[1][1],
                 t[0], t[1], t[2], t[3], W_AR)
    _path_add_punto(b, t[0], t[1], t[2], t[3], w)


def _accion_fill(b, pars, d, w):
    """Vuelca los rectangulos del camino actual a ops[]."""
    _path_commit_sub(b, w)
    f = w[0]
    b.clear(f); b.is_nonzero(C['PTH_N'], f, w[1], SCRATCH)
    def haz():
        # resolver hijo si FP_FLAG
        ok = W_PA[49]
        child = W_PA[48]
        b.clear(ok); b.clear(child)
        b.clear(f); b.is_nonzero(C['FP_FLAG'], f, w[1], SCRATCH)
        def con_patron():
            desc_leer(b, d, D_RES, W_PA[50], w)
            _cp(b, pars.c['RT_RES'], W_PA[50], SCRATCH)
            _cp(b, pars.c['RT_NHASH'], C['FP_H'], SCRATCH)
            _cp(b, pars.c['RT_NLEN'], C['FP_L'], SCRATCH)
            pars.emitir_localizar_recurso_runtime(b'Pattern', 'RT_RES')
            def con_rt():
                b.clear(f); b.not_(pars.c['RT_KIND'], f, C['PTMP29'])
                def con_ref():
                    idx_c = W_PA[51]; found = W_PA[52]
                    _desc_buscar_off(b, pars.c['RT_OBJ'], idx_c, found, w)
                    def crear():
                        dep = W_PA[53]
                        desc_leer(b, d, D_DEPTH, dep, w)
                        b.add(dep, 1)
                        lim = W_PA[54]
                        b.clear(lim); b.add(lim, MAX_DEPTH)
                        _lt_u(b, lim, dep, W_PA[55], w[0:4])
                        def cabe():
                            okn = W_PA[56]
                            _desc_nuevo(b, pars.c['RT_OBJ'], dep, idx_c, okn, w)
                            def creado():
                                _cp(b, child, idx_c, SCRATCH)
                                b.set(ok, 1)
                            _if(b, okn, creado)
                        _if0(b, W_PA[55], cabe)
                    _if0(b, found, crear)
                    def ya():
                        _cp(b, child, idx_c, SCRATCH)
                        b.set(ok, 1)
                    _if(b, found, ya)
                _if(b, f, con_ref)
            _if(b, pars.c['RT_OK'], con_rt)
        _if(b, f, con_patron)
        # decidir si se emite: FP_FLAG==0 o ok==1
        emitir = W_PA[39]
        b.set(emitir, 1)
        b.clear(f); b.is_nonzero(C['FP_FLAG'], f, w[1], SCRATCH)
        def es_pat():
            _cp(b, emitir, ok, SCRATCH)
        _if(b, f, es_pat)
        def emitir_rects():
            for r in range(MAX_PATH_RECTS):
                # r < PTH_N ?
                rc = W_PA[41]; b.clear(rc); b.add(rc, r)
                _lt_u(b, rc, C['PTH_N'], W_PA[42], W_PA[43:47])
                def rect_r(r=r):
                    # op_total < MAX_OPS
                    lim = W_PA[42]; _poner_limite(b, lim, MAX_OPS)
                    _lt_u(b, C['PAT_OP_TOTAL'], lim, W_PA[43], W_PA[44:48])
                    def haz_op():
                        base = W_PA[40]
                        _mul_const(b, C['PAT_OP_TOTAL'], base, OP_STRIDE, w)
                        # kind / color / child
                        kf = W_PA[59]
                        b.clear(kf); b.is_nonzero(C['FP_FLAG'], kf, W_PA[57], SCRATCH)
                        def kind1():
                            one = W_PA[57]; b.clear(one); b.add(one, 1)
                            _op_w(b, base, 0, one, w)
                            _op_w(b, base, 1, child, w)
                            z = W_PA[58]; b.clear(z)
                            _op_w(b, base, 2, z, w)
                            _op_w(b, base, 3, z, w)
                        def kind0():
                            z = W_PA[57]; b.clear(z)
                            _op_w(b, base, 0, z, w)
                            _op_w(b, base, 1, C['FC_R'], w)
                            _op_w(b, base, 2, C['FC_G'], w)
                            _op_w(b, base, 3, C['FC_B'], w)
                        _if(b, kf, kind1)
                        _if0(b, kf, kind0)
                        for j in range(8):
                            _op_w(b, base, 4 + j, PTH_RECTS[r * 8 + j], w)
                        b.add(C['PAT_OP_TOTAL'], 1)
                        b.add(C['PAT_ST_DST'], 1)
                    _if(b, W_PA[43], haz_op)
                _if(b, W_PA[42], rect_r)
            b.clear(C['PTH_N'])
            b.clear(C['PTH_ACT'])
        _if(b, emitir, emitir_rects)
    _if(b, f, haz)

def _hash_paso(b, ch, h, w):
    """h = (257*h + ch) mod 2^64: ver color_pdf.resumen_nombre"""
    b.clear(w[0])
    for _ in range(16):
        b.copy(h, w[0], SCRATCH)
    for _ in range(16):
        b.copy(w[0], h, SCRATCH)
    b.copy(ch, h, SCRATCH)
    b.clear(w[0])


def parsear_contenido(b, pars, d, w):
    """Parsea PAT_STREAM_BASE[0..PAT_CLEN) y rellena ops[]."""
    # inicializar estado grafico local
    for i, (s, m) in enumerate(((0, 1), (1, 0), (2, 0), (3, 1),
                                (4, 0), (5, 0))):
        b.clear(C['CTM_S%d' % i]); b.clear(C['CTM_M%d' % i])
        if m:
            b.set(C['CTM_M%d' % i], FIX)
    b.clear(C['FC_R']); b.clear(C['FC_G']); b.clear(C['FC_B'])
    b.clear(C['SC_R']); b.clear(C['SC_G']); b.clear(C['SC_B'])
    b.set(C['SC_W'], FIX)
    b.clear(C['FP_FLAG']); b.clear(C['FP_H']); b.clear(C['FP_L'])
    b.clear(C['PTH_ACT'])
    b.clear(C['PTH_N'])
    b.clear(C['OPN_N']); b.clear(C['Q_DEPTH'])
    b.clear(C['NAME_FLAG']); b.clear(C['NAME_H']); b.clear(C['NAME_L'])
    b.clear(C['PAT_ST_DST'])
    b.clear(C['PAT_CPOS'])
    b.clear(C['PAT_CLEN']); b.copy(C['PAT_STREAM_LEN'], C['PAT_CLEN'],
                                   SCRATCH)
    # recortar al tamano del stream
    pos = C['PAT_CPOS']; ln = C['PAT_CLEN']; ch = C['PAT_BYTE']
    flag = C['PAT_TMP0']
    b.set(flag, 1)
    def vuelta():
        b.clear(flag)
        # pos < len ?
        _lt_u(b, pos, ln, w[50], w[51:55])
        def hay():
            _st_skip_ws(b, pos, ch, w)
            _lt_u(b, pos, ln, w[50], w[51:55])
            def token():
                _st_leer(b, pos, ch)
                # clasificar primer byte
                fnum = w[40]; fname = w[41]; fstr = w[42]
                farr = w[43]; flt = w[44]; fdel = w[45]
                b.clear(fnum); b.clear(fname); b.clear(fstr)
                b.clear(farr); b.clear(flt); b.clear(fdel)
                # numero: digito, +, -, .
                _es_digito(b, ch, fnum, w[0:8])
                for val in (43, 45, 46):
                    _eq_const(b, ch, val, w[46])
                    def mn():
                        b.set(fnum, 1)
                    _if(b, w[46], mn)
                _eq_const(b, ch, 47, fname)
                _eq_const(b, ch, 40, fstr)
                _eq_const(b, ch, 91, farr)
                _eq_const(b, ch, 60, flt)
                _st_delim(b, ch, fdel, w[0:12])
                # numero
                def num():
                    fok = w[46]
                    b.clear(fok)
                    # si hay sitio en pila, parsear alli
                    fsp = w[47]
                    b.clear(fsp); b.add(fsp, MAX_OPN)
                    _lt_u(b, C['OPN_N'], fsp, w[48], w[49:53])
                    def con_sitio():
                        for i in range(MAX_OPN):
                            _eq_const(b, C['OPN_N'], i, w[54])
                            def parsea(i=i):
                                parse_stream_fixed(b, pos, OPN[i][0], OPN[i][1],
                                                   fok, w)
                            _if(b, w[54], parsea)
                        def inc():
                            b.add(C['OPN_N'], 1)
                        _if(b, fok, inc)
                    def sin_sitio():
                        parse_stream_fixed(b, pos, w[55], w[56], fok, w)
                    _if(b, w[48], con_sitio)
                    _if0(b, w[48], sin_sitio)
                _if(b, fnum, num)
                # nombre /...
                def nom():
                    b.add(pos, 1)
                    b.clear(C['NAME_H']); b.clear(C['NAME_L'])
                    b.set(w[48], 1)
                    def loop_nom():
                        b.clear(w[48])
                        _lt_u(b, pos, ln, w[49], w[50:54])
                        def dentro():
                            _st_leer(b, pos, ch)
                            _st_delim(b, ch, w[55], w[0:12])
                            def sigue():
                                _hash_paso(b, ch, C['NAME_H'], w[0:10])
                                b.add(C['NAME_L'], 1)
                                b.add(pos, 1)
                                b.set(w[48], 1)
                            _if0(b, w[55], sigue)
                        _if(b, w[49], dentro)
                    b.while_(w[48], loop_nom)
                    b.set(C['NAME_FLAG'], 1)
                _if(b, fname, nom)
                # cadena literal
                def cad():
                    _st_skip_string(b, pos, ch, w[0:12])
                _if(b, fstr, cad)
                # array
                def arr():
                    _skip_grupo(b, pos, ch, w[0:12], 91, 93)
                _if(b, farr, arr)
                # <...> o <<...>>
                def menor():
                    b.add(pos, 1)
                    _st_leer(b, pos, ch)
                    _eq_const(b, ch, 60, w[46])
                    def dict_():
                        b.add(pos, 1)
                        b.set(w[48], 1)
                        # saltar hasta >> consecutivos
                        b.clear(w[49])
                        def sk():
                            b.clear(w[48])
                            _lt_u(b, pos, ln, w[50], w[51:55])
                            def dentro():
                                _st_leer(b, pos, ch)
                                b.add(pos, 1)
                                _eq_const(b, ch, 62, w[55])
                                def cierra():
                                    _eq_const(b, w[49], 62, w[56])
                                    def fin():
                                        b.clear(w[48])
                                    _if(b, w[56], fin)
                                _if(b, w[55], cierra)
                                _cp(b, w[49], ch, SCRATCH)
                                b.set(w[48], 1)
                            _if(b, w[50], dentro)
                        b.while_(w[48], sk)
                    def hex_():
                        b.set(w[48], 1)
                        def sk():
                            b.clear(w[48])
                            _lt_u(b, pos, ln, w[50], w[51:55])
                            def dentro():
                                _st_leer(b, pos, ch)
                                b.add(pos, 1)
                                _eq_const(b, ch, 62, w[55])
                                def fin():
                                    b.clear(w[48])
                                _if(b, w[55], fin)
                                def cont():
                                    b.set(w[48], 1)
                                _if0(b, w[55], cont)
                            _if(b, w[50], dentro)
                        b.while_(w[48], sk)
                    _if(b, w[46], dict_)
                    _if0(b, w[46], hex_)
                _if(b, flt, menor)
                # delimitador suelto (solo si no es numero/nombre/cadena/array/<)
                for fx in (fnum, fname, fstr, farr, flt):
                    def quita_fdel(fx=fx):
                        b.clear(fdel)
                    _if(b, fx, quita_fdel)
                def del_():
                    b.add(pos, 1)
                _if(b, fdel, del_)
                # palabra operador: si no es ninguna de las anteriores
                fpal = w[46]
                b.clear(fpal); b.add(fpal, 1)
                for fx in (fnum, fname, fstr, farr, flt, fdel):
                    _if(b, fx, lambda: b.clear(fpal))
                def pal():
                    _st_leer_palabra(b, pos, w)
                    # despachar operadores
                    def despacha():
                        # q/Q
                        _tok_es(b, 'q', w[47], w)
                        _if(b, w[47], lambda: _q_save(b))
                        _tok_es(b, 'Q', w[47], w)
                        _if(b, w[47], lambda: _q_restore(b))
                        # cm
                        _tok_es(b, 'cm', w[47], w)
                        def cm():
                            b.clear(w[48])
                            b.add(w[48], 6)
                            _eq_const(b, C['OPN_N'], 6, w[49])
                            def haz():
                                # A = CTM actual; B = operandos
                                A = [(C['CTM_S%d' % i], C['CTM_M%d' % i])
                                     for i in range(6)]
                                B = [(OPN[i][0], OPN[i][1]) for i in range(6)]
                                O = [(W_MT[0 + 2 * i], W_MT[1 + 2 * i])
                                     for i in range(6)]
                                sm_mat_comp(b, A, B, O, W_AR)
                                for i in range(6):
                                    _cp(b, C['CTM_S%d' % i], O[i][0], SCRATCH)
                                    _cp(b, C['CTM_M%d' % i], O[i][1], SCRATCH)
                            _if(b, w[49], haz)
                        _if(b, w[47], cm)
                        # colores/ancho de trazo
                        _tok_es(b, 'RG', w[47], w)
                        def rg_t():
                            _eq_const(b, C['OPN_N'], 3, w[48])
                            def haz():
                                _accion_color_trazo(b, 3, w)
                            _if(b, w[48], haz)
                        _if(b, w[47], rg_t)
                        _tok_es(b, 'G', w[47], w)
                        def g_t():
                            _eq_const(b, C['OPN_N'], 1, w[48])
                            def haz():
                                _accion_color_trazo(b, 1, w)
                            _if(b, w[48], haz)
                        _if(b, w[47], g_t)
                        _tok_es(b, 'K', w[47], w)
                        def k_t():
                            _eq_const(b, C['OPN_N'], 4, w[48])
                            def haz():
                                _accion_color_trazo(b, 4, w)
                            _if(b, w[48], haz)
                        _if(b, w[47], k_t)
                        for nombre in ('SC', 'SCN'):
                            _tok_es(b, nombre, w[47], w)
                            def sc_t():
                                for k in (1, 3, 4):
                                    _eq_const(b, C['OPN_N'], k, w[48])
                                    def haz(k=k):
                                        _accion_color_trazo(b, k, w)
                                    _if(b, w[48], haz)
                            _if(b, w[47], sc_t)
                        _tok_es(b, 'w', w[47], w)
                        def ww():
                            _eq_const(b, C['OPN_N'], 1, w[48])
                            def haz():
                                _accion_ancho(b, w)
                            _if(b, w[48], haz)
                        _if(b, w[47], ww)
                        # colores de relleno
                        _tok_es(b, 'rg', w[47], w)
                        def rg():
                            _eq_const(b, C['OPN_N'], 3, w[48])
                            def haz():
                                _accion_color(b, 3, w)
                            _if(b, w[48], haz)
                        _if(b, w[47], rg)
                        _tok_es(b, 'g', w[47], w)
                        def gg():
                            _eq_const(b, C['OPN_N'], 1, w[48])
                            def haz():
                                _accion_color(b, 1, w)
                            _if(b, w[48], haz)
                        _if(b, w[47], gg)
                        _tok_es(b, 'k', w[47], w)
                        def kk():
                            _eq_const(b, C['OPN_N'], 4, w[48])
                            def haz():
                                _accion_color(b, 4, w)
                            _if(b, w[48], haz)
                        _if(b, w[47], kk)
                        # sc/scn: nombre de patron o color numerico
                        for nombre in ('sc', 'scn'):
                            _tok_es(b, nombre, w[47], w)
                            def scn():
                                # con nombre y sin numeros -> patron
                                def con_nombre():
                                    b.set(C['FP_FLAG'], 1)
                                    _cp(b, C['FP_H'], C['NAME_H'], SCRATCH)
                                    _cp(b, C['FP_L'], C['NAME_L'], SCRATCH)
                                def numerico():
                                    for k in (1, 3, 4):
                                        _eq_const(b, C['OPN_N'], k, w[48])
                                        def haz(k=k):
                                            _accion_color(b, k, w)
                                        _if(b, w[48], haz)
                                _eq_const(b, C['OPN_N'], 0, w[48])
                                _and(b, C['NAME_FLAG'], w[48], w[49], w[50])
                                _if(b, w[49], con_nombre)
                                def sin_nombre():
                                    _eq_const(b, C['OPN_N'], 0, w[48])
                                    b.clear(w[49]); b.not_(w[48], w[49], C['PTMP29'])
                                    def hay_num():
                                        numerico()
                                    _if(b, w[49], hay_num)
                                _if0(b, w[49], sin_nombre)
                            _if(b, w[47], scn)
                        # cs/CS/SC/SCN/RG/G/K: ignorar (operandos/color trazo)
                        # re
                        _tok_es(b, 're', w[47], w)
                        def re():
                            _eq_const(b, C['OPN_N'], 4, w[48])
                            def haz():
                                _accion_re(b, w)
                            _if(b, w[48], haz)
                        _if(b, w[47], re)
                        # m/l
                        for nombre in ('m', 'l'):
                            _tok_es(b, nombre, w[47], w)
                            def ml(es_m=(nombre == 'm')):
                                _eq_const(b, C['OPN_N'], 2, w[48])
                                def haz():
                                    _accion_ml(b, w, es_m)
                                _if(b, w[48], haz)
                            _if(b, w[47], ml)
                        # h: cierra subcamino
                        _tok_es(b, 'h', w[47], w)
                        _if(b, w[47], lambda: _path_commit_sub(b, w))
                        # f/F/f*/B/B*/b/b*: relleno
                        for nombre in ('f', 'F', 'f*', 'B', 'B*', 'b', 'b*'):
                            _tok_es(b, nombre, w[47], w)
                            def fl():
                                _accion_fill(b, pars, d, w)
                            _if(b, w[47], fl)
                        # S/s: trazo del camino
                        for nombre in ('S', 's'):
                            _tok_es(b, nombre, w[47], w)
                            def traza():
                                _accion_stroke(b, w)
                            _if(b, w[47], traza)
                        _tok_es(b, 'n', w[47], w)
                        def limpia_n():
                            b.clear(C['PTH_ACT']); b.clear(C['PTH_N'])
                        _if(b, w[47], limpia_n)
                        # limpiar operandos y nombre tras operador
                        b.clear(C['OPN_N'])
                        b.clear(C['NAME_FLAG'])
                        b.clear(C['NAME_H']); b.clear(C['NAME_L'])
                    despacha()
                _if(b, fpal, pal)
                # continuar si pos < len
                _lt_u(b, pos, ln, w[50], w[51:55])
                _if(b, w[50], lambda: b.set(flag, 1))
            _if(b, w[50], token)
        _if(b, w[50], hay)
    b.while_(flag, vuelta)
    # guardar numero de ops
    desc_poner(b, d, D_OPCNT, C['PAT_ST_DST'], w)


# ---------------------------------------------------------------------------
# Evaluador recursivo (pila de marcos explicita)
# ---------------------------------------------------------------------------
def _wrap_eje(b, ps, pm, pe, lo_s, lo_m, lo_e, st_s, st_m, st_e,
              up_s, up_m, up_e, w):
    """Envuelve el float p al intervalo [lo, up) con paso st (tope 48)."""
    t = w[0:6]
    # mientras p < lo: p += st
    cnt = w[6]; flag = w[7]; fl = w[8]
    b.set(cnt, 48)
    def abajo():
        b.set(flag, 1)
        def paso():
            b.clear(flag)
            f_lt(b, ps, pm, pe, lo_s, lo_m, lo_e, fl, W_FL)
            def suma():
                f_add(b, ps, pm, pe, ps, pm, pe, st_s, st_m, st_e, W_FL)
                b.set(flag, 1)
            _if(b, fl, suma)
            def sigue():
                b.sub(cnt, 1)
                b.clear(w[9]); b.is_zero(cnt, w[9], w[10], SCRATCH)
                _if0(b, w[9], lambda: b.set(flag, 1))
            _if(b, flag, sigue)
        b.while_(flag, paso)
    abajo()
    # mientras p >= up: p -= st
    b.set(cnt, 48)
    def arriba():
        b.set(flag, 1)
        def paso():
            b.clear(flag)
            f_lt(b, ps, pm, pe, up_s, up_m, up_e, fl, W_FL)
            # si no es menor -> restar
            b.clear(w[11]); b.not_(fl, w[11], C['PTMP29'])
            def resta():
                f_sub(b, ps, pm, pe, ps, pm, pe, st_s, st_m, st_e, W_FL)
                b.set(flag, 1)
            _if(b, w[11], resta)
            def sigue():
                b.sub(cnt, 1)
                b.clear(w[9]); b.is_zero(cnt, w[9], w[10], SCRATCH)
                _if0(b, w[9], lambda: b.set(flag, 1))
            _if(b, flag, sigue)
        b.while_(flag, paso)
    arriba()


def _punto_en_caja(b, x0s, x0m, y0s, y0m, x1s, x1m, y1s, y1m,
                   out, t):
    """out = punto fijo (EV_FX/FY) dentro de la caja [x0,x1)x[y0,y1)."""
    sm_lt(b, C['EV_FXS'], C['EV_FXM'], x0s, x0m, t[0], W_AR)
    b.clear(t[1]); b.not_(t[0], t[1], C['PTMP29'])
    sm_lt(b, C['EV_FXS'], C['EV_FXM'], x1s, x1m, t[2], W_AR)
    _and(b, t[1], t[2], t[3], t[4])
    sm_lt(b, C['EV_FYS'], C['EV_FYM'], y0s, y0m, t[5], W_AR)
    b.clear(t[6]); b.not_(t[5], t[6], C['PTMP29'])
    sm_lt(b, C['EV_FYS'], C['EV_FYM'], y1s, y1m, t[7], W_AR)
    _and(b, t[6], t[7], t[8], t[9])
    _and(b, t[3], t[8], out, t[4])


_EV_FIELDS = ['EV_PAT', 'EV_OP', 'EV_OPBASE', 'EV_OPEND',
              'EV_PXS', 'EV_PXM', 'EV_PXE',
              'EV_PYS', 'EV_PYM', 'EV_PYE', 'EV_FXS', 'EV_FXM',
              'EV_FYS', 'EV_FYM', 'EV_R', 'EV_G', 'EV_B']


def _ev_push(b):
    # copia el marco actual a EV_STACK[EV_DEPTH]
    for d in range(MAX_DEPTH + 1):
        _eq_const(b, C['EV_DEPTH'], d, W_EV[40])
        def copia(d=d):
            for i, nom in enumerate(_EV_FIELDS):
                _cp(b, EV_STACK[d][i], C[nom], SCRATCH)
        _if(b, W_EV[40], copia)


def _ev_pop(b):
    # EV_DEPTH ya decrementado; restaura EV_STACK[EV_DEPTH]
    for d in range(MAX_DEPTH + 1):
        _eq_const(b, C['EV_DEPTH'], d, W_EV[40])
        def rest(d=d):
            for i, nom in enumerate(_EV_FIELDS):
                _cp(b, C[nom], EV_STACK[d][i], SCRATCH)
        _if(b, W_EV[40], rest)


def emitir_evaluar(b):
    """Evalua el patron C['EV_PAT'] en C['EV_PX/PY']; resultado EV_R/G/B."""
    est = C['EV_EST']; act = C['EV_ACTIVO']
    b.set(act, 1)
    b.clear(est)
    w = W_EV
    def _iter():
        # una iteracion del bucle de estados
        f0 = w[44]; f1 = w[45]; f2 = w[46]
        _eq_const(b, est, 0, f0)
        _eq_const(b, est, 1, f1)
        _eq_const(b, est, 2, f2)

        def estado0():
            # iniciar marco
            d = C['EV_PAT']
            # bbox y pasos del descriptor
            # bbox fixed
            for i, nom in enumerate(('EV_X0S', 'EV_X0M', 'EV_Y0S', 'EV_Y0M',
                                     'EV_X1S', 'EV_X1M', 'EV_Y1S', 'EV_Y1M')):
                desc_leer(b, d, D_BBOX + i, C[nom], W_BM)
            # pasos fixed en w[0..3]
            for i in range(4):
                desc_leer(b, d, D_STEP + i, w[i], W_BM)
            # opstart/opend
            desc_leer(b, d, D_OPSTART, C['EV_OPBASE'], W_BM)
            desc_leer(b, d, D_OPCNT, C['EV_OPEND'], W_BM)
            # color blanco
            b.clear(C['EV_R']); b.add(C['EV_R'], 255)
            b.clear(C['EV_G']); b.add(C['EV_G'], 255)
            b.clear(C['EV_B']); b.add(C['EV_B'], 255)
            # floats de bbox/paso: w[4..21]
            # x0f w4..6, stxf w7..9, upf w10..12
            for base, src_s, src_m in ((4, 'EV_X0S', 'EV_X0M'),
                                       (7, w[0], w[1]),
                                       (13, 'EV_Y0S', 'EV_Y0M'),
                                       (16, w[2], w[3])):
                pass
            # construir x0f
            _cp(b, w[4], C['EV_X0S'], SCRATCH)
            _cp(b, w[5], C['EV_X0M'], SCRATCH)
            b.clear(w[6]); b.add(w[6], BIAS)
            _cp(b, w[7], w[0], SCRATCH)
            _cp(b, w[8], w[1], SCRATCH)
            b.clear(w[9]); b.add(w[9], BIAS)
            f_add(b, w[10], w[11], w[12], w[4], w[5], w[6],
                  w[7], w[8], w[9], W_FL)
            # y0f w13..15, styf w16..18, upy w19..21
            _cp(b, w[13], C['EV_Y0S'], SCRATCH)
            _cp(b, w[14], C['EV_Y0M'], SCRATCH)
            b.clear(w[15]); b.add(w[15], BIAS)
            _cp(b, w[16], w[2], SCRATCH)
            _cp(b, w[17], w[3], SCRATCH)
            b.clear(w[18]); b.add(w[18], BIAS)
            f_add(b, w[19], w[20], w[21], w[13], w[14], w[15],
                  w[16], w[17], w[18], W_FL)
            # wrap x,y
            _wrap_eje(b, C['EV_PXS'], C['EV_PXM'], C['EV_PXE'],
                      w[4], w[5], w[6], w[7], w[8], w[9],
                      w[10], w[11], w[12], w[22:48])
            _wrap_eje(b, C['EV_PYS'], C['EV_PYM'], C['EV_PYE'],
                      w[13], w[14], w[15], w[16], w[17], w[18],
                      w[19], w[20], w[21], w[22:48])
            # a fixed
            f_to_fixed(b, C['EV_FXS'], C['EV_FXM'], C['EV_PXS'],
                       C['EV_PXM'], C['EV_PXE'], W_FL)
            f_to_fixed(b, C['EV_FYS'], C['EV_FYM'], C['EV_PYS'],
                       C['EV_PYM'], C['EV_PYE'], W_FL)
            # dentro de bbox? x0<=fx<x1 y y0<=fy<y1
            t = w[22:36]
            # x0 <= fx  -> !(fx < x0)
            sm_lt(b, C['EV_FXS'], C['EV_FXM'], C['EV_X0S'], C['EV_X0M'],
                  t[0], W_AR)
            b.clear(t[1]); b.not_(t[0], t[1], C['PTMP29'])
            sm_lt(b, C['EV_FXS'], C['EV_FXM'], C['EV_X1S'], C['EV_X1M'],
                  t[2], W_AR)
            _and(b, t[1], t[2], t[3], t[4])
            sm_lt(b, C['EV_FYS'], C['EV_FYM'], C['EV_Y0S'], C['EV_Y0M'],
                  t[5], W_AR)
            b.clear(t[6]); b.not_(t[5], t[6], C['PTMP29'])
            sm_lt(b, C['EV_FYS'], C['EV_FYM'], C['EV_Y1S'], C['EV_Y1M'],
                  t[7], W_AR)
            _and(b, t[6], t[7], t[8], t[9])
            _and(b, t[3], t[8], t[0], t[4])
            b.clear(C['EV_OP'])
            # si fuera: EV_OP = opend (termina)
            def fuera():
                _cp(b, C['EV_OP'], C['EV_OPEND'], SCRATCH)
            _if0(b, t[0], fuera)
            b.clear(est); b.add(est, 1)

        def estado1():
            # bucle de operaciones
            lim = w[0]
            _cp(b, lim, C['EV_OPEND'], SCRATCH)
            _lt_u(b, C['EV_OP'], lim, w[1], w[2:6])
            def con_op():
                # indice = (EV_OPBASE + EV_OP) * OP_STRIDE
                ob = w[6]; idx = w[7]
                _cp(b, ob, C['EV_OPBASE'], SCRATCH)
                b.copy(C['EV_OP'], ob, SCRATCH)
                _mul_const(b, ob, idx, OP_STRIDE, w)
                # incrementar EV_OP
                b.add(C['EV_OP'], 1)
                # leer kind, bbox
                k = w[8]
                op_leer(b, idx, k, C['PTMP21'])
                # bbox en EV_X0S.. (reusar)
                for off, nom in ((4, 'EV_X0S'), (5, 'EV_X0M'),
                                 (6, 'EV_Y0S'), (7, 'EV_Y0M'),
                                 (8, 'EV_X1S'), (9, 'EV_X1M'),
                                 (10, 'EV_Y1S'), (11, 'EV_Y1M')):
                    _cp(b, w[9], idx, SCRATCH)
                    b.add(w[9], off)
                    op_leer(b, w[9], C[nom], C['PTMP21'])
                # test dentro de la caja del op (rellenos)
                t = w[10:20]
                _punto_en_caja(b, C['EV_X0S'], C['EV_X0M'],
                               C['EV_Y0S'], C['EV_Y0M'],
                               C['EV_X1S'], C['EV_X1M'],
                               C['EV_Y1S'], C['EV_Y1M'], t[0], t)
                # kind >= 2: trazo de rectangulo (banda exterior-interior)
                b.clear(w[22]); b.add(w[22], 2)
                _lt_u(b, w[22], k, w[21], w[23:27])
                def revisa_trazo():
                    # ancho Q16.16 = (kind - 2) >> 4
                    _cp(b, w[34], k, SCRATCH); b.sub(w[34], 2)
                    for x in (w[33], w[35], w[36], w[37], w[38], w[39],
                              w[40], w[41], w[42], w[43]):
                        b.clear(x)
                    indice.descomponer_pow2(
                        b, anchor=C['ANCHOR'], shift=4, val=w[34],
                        q=w[33], rem=w[35], kcell=w[36], flag=w[37],
                        less=w[38], ge=w[39], t1=w[40], t2=w[41],
                        t3=w[42], t4=w[43])
                    # half = ancho >> 1
                    for x in (w[34], w[35], w[36], w[37], w[38], w[39],
                              w[40], w[41], w[42], w[43]):
                        b.clear(x)
                    indice.descomponer_pow2(
                        b, anchor=C['ANCHOR'], shift=1, val=w[33],
                        q=w[34], rem=w[35], kcell=w[36], flag=w[37],
                        less=w[38], ge=w[39], t1=w[40], t2=w[41],
                        t3=w[42], t4=w[43])
                    half = w[34]
                    # outer/inner en W_MT[0..15]
                    sm_sub(b, W_MT[0], W_MT[1], C['EV_X0S'], C['EV_X0M'],
                           CONST['C0'], half, W_AR)
                    sm_add(b, W_MT[2], W_MT[3], C['EV_Y0S'], C['EV_Y0M'],
                           CONST['C0'], half, W_AR)
                    sm_add(b, W_MT[4], W_MT[5], C['EV_X1S'], C['EV_X1M'],
                           CONST['C0'], half, W_AR)
                    sm_add(b, W_MT[6], W_MT[7], C['EV_Y1S'], C['EV_Y1M'],
                           CONST['C0'], half, W_AR)
                    sm_add(b, W_MT[8], W_MT[9], C['EV_X0S'], C['EV_X0M'],
                           CONST['C0'], half, W_AR)
                    sm_sub(b, W_MT[10], W_MT[11], C['EV_Y0S'], C['EV_Y0M'],
                           CONST['C0'], half, W_AR)
                    sm_sub(b, W_MT[12], W_MT[13], C['EV_X1S'], C['EV_X1M'],
                           CONST['C0'], half, W_AR)
                    sm_sub(b, W_MT[14], W_MT[15], C['EV_Y1S'], C['EV_Y1M'],
                           CONST['C0'], half, W_AR)
                    _punto_en_caja(b, W_MT[0], W_MT[1], W_MT[2], W_MT[3],
                                   W_MT[4], W_MT[5], W_MT[6], W_MT[7],
                                   w[22], w[23:33])
                    _punto_en_caja(b, W_MT[8], W_MT[9], W_MT[10], W_MT[11],
                                   W_MT[12], W_MT[13], W_MT[14], W_MT[15],
                                   w[20], w[23:33])
                    b.clear(w[21]); b.not_(w[20], w[21], C['PTMP29'])
                    _and(b, w[22], w[21], w[20], C['PTMP29'])
                    _cp(b, t[0], w[20], SCRATCH)
                _if(b, w[21], revisa_trazo)
                def dentro():
                    # kind 0 solido / 1 patron / >=2 trazo
                    b.clear(t[1]); _eq_const(b, k, 0, t[1])
                    b.clear(t[2]); _eq_const(b, k, 1, t[2])
                    def solido():
                        for off, dst in ((1, 'EV_R'), (2, 'EV_G'), (3, 'EV_B')):
                            _cp(b, w[9], idx, SCRATCH)
                            b.add(w[9], off)
                            op_leer(b, w[9], C[dst], C['PTMP21'])
                    def patron():
                        # leer hijo offset1
                        _cp(b, w[9], idx, SCRATCH)
                        b.add(w[9], 1)
                        op_leer(b, w[9], C['EV_CHILD'], C['PTMP21'])
                        # comprobar profundidad
                        limd = w[20]; b.clear(limd); b.add(limd, MAX_DEPTH)
                        _lt_u(b, C['EV_DEPTH'], limd, w[21], w[22:26])
                        def baja():
                            _ev_push(b)
                            b.add(C['EV_DEPTH'], 1)
                            _cp(b, C['EV_PAT'], C['EV_CHILD'], SCRATCH)
                            b.clear(C['EV_OP'])
                            # transformar punto por inversa del hijo
                            desc_leer_mat(b, C['EV_CHILD'], D_INV,
                                          mat_cells_ev(0), W_BM)
                            mat_aplicar(b, mat_cells_ev(0),
                                        C['EV_PXS'], C['EV_PXM'], C['EV_PXE'],
                                        C['EV_PYS'], C['EV_PYM'], C['EV_PYE'],
                                        C['EV_PXS'], C['EV_PXM'], C['EV_PXE'],
                                        C['EV_PYS'], C['EV_PYM'], C['EV_PYE'],
                                        W_FL)
                            b.clear(est)
                        _if(b, w[21], baja)
                    _if(b, t[1], solido)
                    _if(b, t[2], patron)
                    def color_trazo():
                        solido()
                    _if0(b, t[1], lambda: _if0(b, t[2], color_trazo))
                _if(b, t[0], dentro)
            _if(b, w[1], con_op)
            # si EV_OP >= opend -> estado 2
            lim = w[0]
            _cp(b, lim, C['EV_OPEND'], SCRATCH)
            _lt_u(b, C['EV_OP'], lim, w[1], w[2:6])
            def fin():
                b.clear(est); b.add(est, 2)
            _if0(b, w[1], fin)

        def estado2():
            # terminar marco
            fd = w[0]; b.clear(fd)
            b.is_zero(C['EV_DEPTH'], fd, w[1], SCRATCH)
            def raiz():
                b.clear(act)
            def hijo():
                # guardar color hijo
                _cp(b, C['EV_CR'], C['EV_R'], SCRATCH)
                _cp(b, C['EV_CG'], C['EV_G'], SCRATCH)
                _cp(b, C['EV_CB'], C['EV_B'], SCRATCH)
                b.sub(C['EV_DEPTH'], 1)
                _ev_pop(b)
                _cp(b, C['EV_R'], C['EV_CR'], SCRATCH)
                _cp(b, C['EV_G'], C['EV_CG'], SCRATCH)
                _cp(b, C['EV_B'], C['EV_CB'], SCRATCH)
                b.clear(est); b.add(est, 1)
            _if(b, fd, raiz)
            _if0(b, fd, hijo)

        _if(b, f0, estado0)
        _if(b, f1, estado1)
        _if(b, f2, estado2)
    b.while_(act, _iter)


def slot_cell(k, off):
    return SLOT_BASE + k * SLOT_STRIDE + off


def mat_cells_pa(off):
    return [(W_PA[off + 3 * i], W_PA[off + 3 * i + 1],
             W_PA[off + 3 * i + 2]) for i in range(6)]


def mat_cells_bm(off):
    return [(W_BM[off + 3 * i], W_BM[off + 3 * i + 1],
             W_BM[off + 3 * i + 2]) for i in range(6)]


_WEIGHTS = [7, 66, 655, 6554, 65536, 655360, 6553600, 65536000,
            655360000, 6553600000, 65536000000, 655360000000]


def decimal_to_q16(b, strip, os, om, w):
    """Tira decimal de digitos.py (signo + 12 digitos) -> Q16.16."""
    b.clear(os); b.clear(om)
    cnt = w[0]; wt = w[1]
    for j in range(12):
        _cp(b, cnt, strip + 1 + j, SCRATCH)
        if _WEIGHTS[j] > 0:
            b.set(wt, _WEIGHTS[j])
            b.set(w[2], 1)
            def paso():
                b.clear(w[2])
                b.is_zero(cnt, w[3], w[4], SCRATCH)
                def suma():
                    b.copy(wt, om, SCRATCH)
                    b.sub(cnt, 1)
                    b.set(w[2], 1)
                _if0(b, w[3], suma)
            b.while_(w[2], paso)
    _cp(b, os, strip, SCRATCH)
    b.clear(w[3]); b.is_zero(om, w[3], w[4], SCRATCH)
    _if(b, w[3], lambda: b.clear(os))


def calcular_inv_fill(b, ctm_strips, scalex_cell, scaley_cell,
                      hpx_cell, patron_id_cell):
    """Calcula la inversa patron->pixel en CUR_INV (segun PATRON_ID actual)."""
    b.clear(C['CUR_INV_OK'])
    f = W_PA[60]
    b.clear(W_PA[61]); b.add(W_PA[61], 17)
    _lt_u(b, patron_id_cell, W_PA[61], f, W_PA[62:64] + [W_PA[58], W_PA[59]])
    def activo():
        desc = W_PA[50]
        _cp(b, desc, patron_id_cell, SCRATCH)
        b.sub(desc, 17)
        desc_leer_mat(b, desc, D_MAT, mat_cells_ev(0), W_BM)
        for i in range(6):
            os_, om_ = W_PA[0 + 2 * i], W_PA[1 + 2 * i]
            decimal_to_q16(b, ctm_strips[i], os_, om_, W_AR)
            tri = (W_EV[18 + 3 * i], W_EV[19 + 3 * i], W_EV[20 + 3 * i])
            _cp(b, tri[0], os_, SCRATCH)
            _cp(b, tri[1], om_, SCRATCH)
            b.clear(tri[2]); b.add(tri[2], BIAS)
        ms = mat_cells_pa(0)
        for i in range(6):
            for j in range(3):
                b.clear(ms[i][j])
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=8,
                                  val=scalex_cell, out=ms[0][1],
                                  kcell=W_PA[40], t1=W_PA[41])
        b.clear(ms[0][2]); b.add(ms[0][2], BIAS)
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=8,
                                  val=scaley_cell, out=ms[3][1],
                                  kcell=W_PA[40], t1=W_PA[41])
        b.clear(ms[3][0]); b.add(ms[3][0], 1)  # Y de pantalla hacia abajo
        b.clear(ms[3][2]); b.add(ms[3][2], BIAS)
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16,
                                  val=hpx_cell, out=ms[5][1],
                                  kcell=W_PA[40], t1=W_PA[41])
        b.clear(ms[5][2]); b.add(ms[5][2], BIAS)
        mat_comp(b, mat_cells_ev(18), mat_cells_ev(0), mat_cells_pa(18), W_FL)
        mat_comp(b, mat_cells_pa(0), mat_cells_pa(18), mat_cells_pa(36), W_FL)
        okc = W_PA[55]
        mat_inv(b, mat_cells_pa(36), mat_cells_ev(0), okc, W_FL)
        def bien():
            b.set(C['CUR_INV_OK'], 1)
            for i in range(18):
                _cp(b, CUR_INV[i], W_EV[i], SCRATCH)
        _if(b, okc, bien)
    _if0(b, f, activo)


def guardar_slot_fill(b, k, patron_id_cell):
    """Copia CUR_INV a la ranura k si PATRON_ID>=17 y CUR_INV_OK."""
    act = slot_cell(k, SO_ACT)
    b.clear(act)
    b.clear(slot_cell(k, SO_MODE))
    def ok():
        _cp(b, act, patron_id_cell, SCRATCH)
        b.sub(act, 16)  # (id-17)+1 = id-16
        for i in range(18):
            _cp(b, slot_cell(k, SO_INV + i), CUR_INV[i], SCRATCH)
    _if(b, C['CUR_INV_OK'], ok)


def preparar_slot_fill(b, k, ctm_strips, scalex_cell, scaley_cell,
                       hpx_cell, patron_id_cell):
    """Compatibilidad: calcula y guarda en el slot k."""
    calcular_inv_fill(b, ctm_strips, scalex_cell, scaley_cell,
                      hpx_cell, patron_id_cell)
    guardar_slot_fill(b, k, patron_id_cell)


NFORMAS_ADDR = 26  # celda NFORMAS de lector.py


def _copia3(b, dst, src):
    for i in range(3):
        _cp(b, dst[i], src[i], SCRATCH)



def slot_leer_dyn(b, k_cell, off, out, w):
    fl = w[60]
    for kk in range(K_SLOTS):
        _eq_const(b, k_cell, kk, fl)
        def copia(kk=kk):
            _cp(b, out, slot_cell(kk, off), SCRATCH)
        _if(b, fl, copia)


def slot_escribir_dyn(b, k_cell, off, val, w):
    fl = w[60]
    for kk in range(K_SLOTS):
        _eq_const(b, k_cell, kk, fl)
        def copia(kk=kk):
            _cp(b, slot_cell(kk, off), val, SCRATCH)
        _if(b, fl, copia)

def preparar_render(b, wpx_cell, hpx_cell):
    """Elige el ultimo slot con patron, rasteriza su baldosa/ventana 64x32."""
    # limpiar modos de todos los slots
    for k in range(K_SLOTS):
        b.clear(slot_cell(k, SO_MODE))
    b.clear(C['BM_DESC']); b.clear(C['BM_MODE']); b.clear(C['BM_TARGET'])
    # buscar ultimo slot con SO_ACT != 0 (k < NFORMAS)
    for k in range(K_SLOTS):
        b.clear(W_PA[50]); b.add(W_PA[50], k)
        _lt_u(b, W_PA[50], NFORMAS_ADDR, W_PA[51], W_PA[52:56])
        f = W_PA[56]; b.clear(f); b.is_nonzero(slot_cell(k, SO_ACT), f, W_PA[57], SCRATCH)
        _and(b, W_PA[51], f, W_PA[58], W_PA[59])
        def marca(k=k):
            b.clear(C['BM_TARGET']); b.add(C['BM_TARGET'], k + 1)
        _if(b, W_PA[58], marca)
    # si no hay target salir
    fz = W_PA[50]; b.clear(fz); b.is_zero(C['BM_TARGET'], fz, W_PA[51], SCRATCH)
    def sin_target():
        return None
    def con_target():
        # k = target-1; un solo bloque dinamico (evaluador no se duplica)
        kf = C['SL_TMP']
        _cp(b, kf, C['BM_TARGET'], SCRATCH); b.sub(kf, 1)
        _preparar_render_slot(b, kf, wpx_cell, hpx_cell)
    _if(b, fz, sin_target)
    _if0(b, fz, con_target)


def _preparar_render_slot(b, kf, wpx_cell, hpx_cell):
    """Rasteriza y prepara coeficientes para el slot dinamico kf."""
    desc = C['SL_OUT']
    slot_leer_dyn(b, kf, SO_ACT, desc, W_PA)
    b.sub(desc, 1)
    # inv del slot -> W_EV[0..17]
    for i in range(18):
        slot_leer_dyn(b, kf, SO_INV + i, W_EV[i], W_PA)
    # pasos y bbox del descriptor -> W_PA pares (temporales) y floats
    # xstep fixed W_PA[0,1], ystep W_PA[2,3]
    desc_leer(b, desc, D_STEP + 0, W_PA[0], W_BM)
    desc_leer(b, desc, D_STEP + 1, W_PA[1], W_BM)
    desc_leer(b, desc, D_STEP + 2, W_PA[2], W_BM)
    desc_leer(b, desc, D_STEP + 3, W_PA[3], W_BM)
    # bbox fixed W_PA[4..11] (x0s,x0m,y0s,y0m,x1s,x1m,y1s,y1m)
    for i in range(8):
        desc_leer(b, desc, D_BBOX + i, W_PA[4 + i], W_BM)
    # floats xstep W_EV[18..20], ystep W_EV[21..23]
    for base, pair in ((18, (W_PA[0], W_PA[1])), (21, (W_PA[2], W_PA[3]))):
        _cp(b, W_EV[base], pair[0], SCRATCH)
        _cp(b, W_EV[base + 1], pair[1], SCRATCH)
        b.clear(W_EV[base + 2]); b.add(W_EV[base + 2], BIAS)
    # bbox x0 W_EV[24..26], y0 W_EV[27..29], x1 W_EV[30..32], y1 W_EV[33..35]
    for j in range(4):
        base = 24 + 3 * j
        _cp(b, W_EV[base], W_PA[4 + 2 * j], SCRATCH)
        _cp(b, W_EV[base + 1], W_PA[5 + 2 * j], SCRATCH)
        b.clear(W_EV[base + 2]); b.add(W_EV[base + 2], BIAS)
    # maxcoef de inv lineal -> W_EV[36..38]
    maxc = (W_EV[36], W_EV[37], W_EV[38])
    f_cero(b, *maxc)
    tmpc = (W_EV[39], W_EV[40], W_EV[41])
    for i in (0, 1, 2, 3):
        # abs(inv[i])
        b.clear(tmpc[0])
        _cp(b, tmpc[1], W_EV[3 * i + 1], SCRATCH)
        _cp(b, tmpc[2], W_EV[3 * i + 2], SCRATCH)
        f_lt(b, *maxc, *tmpc, W_PA[12], W_FL)
        def copia():
            _copia3(b, maxc, tmpc)
        _if(b, W_PA[12], copia)
    # const 256.0 float W_EV[42..44]
    c256 = (W_EV[42], W_EV[43], W_EV[44])
    b.clear(c256[0]); b.clear(c256[1]); b.set(c256[1], 256 * FIX)
    b.clear(c256[2]); b.add(c256[2], BIAS)
    # threshold = maxc * 256 -> W_EV[45..47]
    thr = (W_EV[45], W_EV[46], W_EV[47])
    f_mul(b, *thr, *maxc, *c256, W_FL)
    # modo: si threshold < xstep -> ventana (2), si no baldosa (1)
    f_lt(b, *thr, W_EV[18], W_EV[19], W_EV[20], W_PA[13], W_FL)
    # fijar BM_MODE
    b.clear(C['BM_MODE']); b.add(C['BM_MODE'], 1)
    def es_ventana():
        b.clear(C['BM_MODE']); b.add(C['BM_MODE'], 2)
    _if(b, W_PA[13], es_ventana)
    # calcular ventana -> BM_X0.., BM_Y0.., BM_W.., BM_H..
    def ventana():
        # Wpx/Hpx float
        xw = (W_PA[14], W_PA[15], W_PA[16])
        yh = (W_PA[17], W_PA[18], W_PA[19])
        b.clear(xw[0]); b.clear(xw[1]); b.clear(xw[2]); b.add(xw[2], BIAS)
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16,
                                  val=wpx_cell, out=xw[1], kcell=W_PA[20],
                                  t1=W_PA[21])
        b.clear(yh[0]); b.clear(yh[1]); b.clear(yh[2]); b.add(yh[2], BIAS)
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16,
                                  val=hpx_cell, out=yh[1], kcell=W_PA[20],
                                  t1=W_PA[21])
        # puntos de entrada/salida
        ix = (W_PA[22], W_PA[23], W_PA[24])
        iy = (W_PA[25], W_PA[26], W_PA[27])
        ox = (W_PA[28], W_PA[29], W_PA[30])
        oy = (W_PA[31], W_PA[32], W_PA[33])
        minx = (W_PA[34], W_PA[35], W_PA[36])
        maxx = (W_PA[37], W_PA[38], W_PA[39])
        miny = (W_PA[40], W_PA[41], W_PA[42])
        maxy = (W_PA[43], W_PA[44], W_PA[45])
        cero = (W_PA[46], W_PA[47], W_PA[48])
        f_cero(b, *cero)
        primero = W_PA[49]
        b.set(primero, 1)
        for cx, cy in ((cero, cero), (xw, cero), (cero, yh), (xw, yh)):
            _copia3(b, ix, cx)
            _copia3(b, iy, cy)
            mat_aplicar(b, mat_cells_ev(0), *ix, *iy, *ox, *oy, W_FL)
            def actualiza():
                # si primero -> min=max=out
                b.clear(W_PA[51]); b.is_nonzero(primero, W_PA[51], W_PA[52], SCRATCH)
                def inicial():
                    _copia3(b, minx, ox); _copia3(b, maxx, ox)
                    _copia3(b, miny, oy); _copia3(b, maxy, oy)
                    b.clear(primero)
                _if(b, W_PA[51], inicial)
                def resto():
                    f_lt(b, *ox, *minx, W_PA[53], W_FL)
                    _if(b, W_PA[53], lambda: _copia3(b, minx, ox))
                    f_lt(b, *maxx, *ox, W_PA[53], W_FL)
                    _if(b, W_PA[53], lambda: _copia3(b, maxx, ox))
                    f_lt(b, *oy, *miny, W_PA[53], W_FL)
                    _if(b, W_PA[53], lambda: _copia3(b, miny, oy))
                    f_lt(b, *maxy, *oy, W_PA[53], W_FL)
                    _if(b, W_PA[53], lambda: _copia3(b, maxy, oy))
                _if0(b, W_PA[51], resto)
            actualiza()
        # copiar a BM_X0, BM_Y0, W, H; w = maxx-minx, h = maxy-miny
        for dst, src in (((C['BM_X0S'], C['BM_X0M'], C['BM_X0E']), minx),
                         ((C['BM_Y0S'], C['BM_Y0M'], C['BM_Y0E']), miny)):
            for i in range(3):
                _cp(b, dst[i], src[i], SCRATCH)
        ww = (W_PA[54], W_PA[55], W_PA[56])
        hh = (W_PA[57], W_PA[58], W_PA[59])
        f_sub(b, *ww, *maxx, *minx, W_FL)
        f_sub(b, *hh, *maxy, *miny, W_FL)
        for dst, src in (((C['BM_WS'], C['BM_WM'], C['BM_WE']), ww),
                         ((C['BM_HS'], C['BM_HM'], C['BM_HE']), hh)):
            for i in range(3):
                _cp(b, dst[i], src[i], SCRATCH)
    def baldosa():
        # x0,y0,xstep,ystep
        for dst, src in (((C['BM_X0S'], C['BM_X0M'], C['BM_X0E']), (W_EV[24], W_EV[25], W_EV[26])),
                         ((C['BM_Y0S'], C['BM_Y0M'], C['BM_Y0E']), (W_EV[27], W_EV[28], W_EV[29])),
                         ((C['BM_WS'], C['BM_WM'], C['BM_WE']), (W_EV[18], W_EV[19], W_EV[20])),
                         ((C['BM_HS'], C['BM_HM'], C['BM_HE']), (W_EV[21], W_EV[22], W_EV[23]))):
            for i in range(3):
                _cp(b, dst[i], src[i], SCRATCH)
    b.clear(W_PA[49]); b.is_nonzero(C['BM_MODE'], W_PA[49], W_PA[48], SCRATCH)
    b.clear(W_PA[48]); b.add(W_PA[48], 2)
    _eq_const(b, C['BM_MODE'], 2, W_PA[47])
    _if(b, W_PA[47], ventana)
    _if0(b, W_PA[47], baldosa)
    # rasterizar bitmap 64x32
    _rasterizar_bitmap(b, desc)
    # BM_DESC = desc+1
    b.clear(C['BM_DESC']); b.copy(desc, C['BM_DESC'], SCRATCH)
    b.add(C['BM_DESC'], 1)
    # recargar inv del slot -> W_EV[0..17]
    for i in range(18):
        slot_leer_dyn(b, kf, SO_INV + i, W_EV[i], W_PA)
    # ventana -> W_PA[0..11]: x0, y0, w, h
    for base, src in ((0, (C['BM_X0S'], C['BM_X0M'], C['BM_X0E'])),
                      (3, (C['BM_Y0S'], C['BM_Y0M'], C['BM_Y0E'])),
                      (6, (C['BM_WS'], C['BM_WM'], C['BM_WE'])),
                      (9, (C['BM_HS'], C['BM_HM'], C['BM_HE']))):
        for i in range(3):
            _cp(b, W_PA[base + i], src[i], SCRATCH)
    # coeficientes normalizados
    # ua = inv0 / w -> W_PA[12..14]
    f_div(b, W_PA[12], W_PA[13], W_PA[14], *mat_cells_ev(0)[0],
          W_PA[6], W_PA[7], W_PA[8], W_FL)
    f_div(b, W_PA[15], W_PA[16], W_PA[17], *mat_cells_ev(0)[2],
          W_PA[6], W_PA[7], W_PA[8], W_FL)
    f_sub(b, W_PA[18], W_PA[19], W_PA[20], *mat_cells_ev(0)[4],
          W_PA[0], W_PA[1], W_PA[2], W_FL)
    f_div(b, W_PA[21], W_PA[22], W_PA[23], W_PA[18], W_PA[19], W_PA[20],
          W_PA[6], W_PA[7], W_PA[8], W_FL)
    f_div(b, W_PA[24], W_PA[25], W_PA[26], *mat_cells_ev(0)[1],
          W_PA[9], W_PA[10], W_PA[11], W_FL)
    f_div(b, W_PA[27], W_PA[28], W_PA[29], *mat_cells_ev(0)[3],
          W_PA[9], W_PA[10], W_PA[11], W_FL)
    f_sub(b, W_PA[30], W_PA[31], W_PA[32], *mat_cells_ev(0)[5],
          W_PA[3], W_PA[4], W_PA[5], W_FL)
    f_div(b, W_PA[33], W_PA[34], W_PA[35], W_PA[30], W_PA[31], W_PA[32],
          W_PA[9], W_PA[10], W_PA[11], W_FL)
    # a fixed signo/magnitud en W_PA[40..51] y copiar al slot
    coefs = [(12, 13, 14), (15, 16, 17), (21, 22, 23),
             (24, 25, 26), (27, 28, 29), (33, 34, 35)]
    for i, (s, m, e) in enumerate(coefs):
        fs, fm = W_PA[40 + 2 * i], W_PA[41 + 2 * i]
        f_to_fixed(b, fs, fm, W_PA[s], W_PA[m], W_PA[e], W_FL)
        slot_escribir_dyn(b, kf, SO_COEF + 2 * i, fs, W_PA)
        slot_escribir_dyn(b, kf, SO_COEF + 2 * i + 1, fm, W_PA)
    # modo del slot = BM_MODE
    slot_escribir_dyn(b, kf, SO_MODE, C['BM_MODE'], W_PA)


def _rasterizar_bitmap(b, desc):
    # W_PA[0..2]=w, [3..5]=h, [6..8]=64.0, [9..11]=dx, [12..14]=dy,
    # [15..17]=0.5, [18..20]=sx, [21..23]=rowx, [24..26]=sy,
    # [27..29]=rowy, [30..32]=curx, [40..47]=temps
    for i, src in enumerate((C['BM_WS'], C['BM_WM'], C['BM_WE'])):
        _cp(b, W_PA[i], src, SCRATCH)
    for i, src in enumerate((C['BM_HS'], C['BM_HM'], C['BM_HE'])):
        _cp(b, W_PA[3 + i], src, SCRATCH)
    # BM_W y BM_H como floats para dx y dy
    b.clear(W_PA[6]); b.clear(W_PA[7]); b.set(W_PA[7], BM_W * FIX)
    b.clear(W_PA[8]); b.add(W_PA[8], BIAS)
    f_div(b, W_PA[9], W_PA[10], W_PA[11],
          W_PA[0], W_PA[1], W_PA[2], W_PA[6], W_PA[7], W_PA[8], W_FL)
    b.clear(W_PA[6]); b.clear(W_PA[7]); b.set(W_PA[7], BM_H * FIX)
    b.clear(W_PA[8]); b.add(W_PA[8], BIAS)
    f_div(b, W_PA[12], W_PA[13], W_PA[14],
          W_PA[3], W_PA[4], W_PA[5], W_PA[6], W_PA[7], W_PA[8], W_FL)
    # 0.5 float
    b.clear(W_PA[15]); b.clear(W_PA[16]); b.set(W_PA[16], FIX // 2)
    b.clear(W_PA[17]); b.add(W_PA[17], BIAS)
    f_mul(b, W_PA[18], W_PA[19], W_PA[20],
          W_PA[9], W_PA[10], W_PA[11], W_PA[15], W_PA[16], W_PA[17], W_FL)
    f_add(b, W_PA[21], W_PA[22], W_PA[23],
          C['BM_X0S'], C['BM_X0M'], C['BM_X0E'],
          W_PA[18], W_PA[19], W_PA[20], W_FL)
    f_mul(b, W_PA[24], W_PA[25], W_PA[26],
          W_PA[12], W_PA[13], W_PA[14], W_PA[15], W_PA[16], W_PA[17], W_FL)
    f_add(b, W_PA[27], W_PA[28], W_PA[29],
          C['BM_Y0S'], C['BM_Y0M'], C['BM_Y0E'],
          W_PA[24], W_PA[25], W_PA[26], W_FL)
    b.clear(C['BM_IDX'])
    b.clear(C['BM_J']); b.add(C['BM_J'], BM_H)
    def fila():
        # curx = rowx
        for i in range(3):
            _cp(b, W_PA[30 + i], W_PA[21 + i], SCRATCH)
        b.clear(C['BM_I']); b.add(C['BM_I'], BM_W)
        def pixel():
            # preparar evaluador
            b.clear(C['EV_DEPTH'])
            _cp(b, C['EV_PAT'], desc, SCRATCH)
            for i, src in enumerate((W_PA[30], W_PA[31], W_PA[32])):
                _cp(b, (C['EV_PXS'], C['EV_PXM'], C['EV_PXE'])[i], src, SCRATCH)
            for i, src in enumerate((W_PA[27], W_PA[28], W_PA[29])):
                _cp(b, (C['EV_PYS'], C['EV_PYM'], C['EV_PYE'])[i], src, SCRATCH)
            b.clear(C['EV_R']); b.add(C['EV_R'], 255)
            b.clear(C['EV_G']); b.add(C['EV_G'], 255)
            b.clear(C['EV_B']); b.add(C['EV_B'], 255)
            b.clear(C['EV_EST'])
            emitir_evaluar(b)
            # empaquetar r + (g<<8) + (b<<16)
            b.clear(C['BM_PACKED'])
            b.copy(C['EV_R'], C['BM_PACKED'], SCRATCH)
            # g << 8
            _cp(b, W_PA[40], C['EV_G'], SCRATCH)
            b.clear(W_PA[41]); b.clear(W_PA[43]); b.clear(W_PA[44])
            indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=8,
                                      val=W_PA[40], out=W_PA[41],
                                      kcell=W_PA[43], t1=W_PA[44])
            b.copy(W_PA[41], C['BM_PACKED'], SCRATCH)
            # b << 16
            _cp(b, W_PA[42], C['EV_B'], SCRATCH)
            b.clear(W_PA[45]); b.clear(W_PA[46]); b.clear(W_PA[47])
            indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16,
                                      val=W_PA[42], out=W_PA[45],
                                      kcell=W_PA[46], t1=W_PA[47])
            b.copy(W_PA[45], C['BM_PACKED'], SCRATCH)
            # guardar en bitmap[idx]
            _inflate.escribir_dinamico(b, PAT_BM_BASE, C['BM_IDX'],
                                       C['BM_PACKED'], C['PTMP21'])
            b.add(C['BM_IDX'], 1)
            # curx += dx
            f_add(b, W_PA[30], W_PA[31], W_PA[32],
                  W_PA[30], W_PA[31], W_PA[32],
                  W_PA[9], W_PA[10], W_PA[11], W_FL)
            b.sub(C['BM_I'], 1)
        b.while_(C['BM_I'], pixel)
        # rowy += dy
        f_add(b, W_PA[27], W_PA[28], W_PA[29],
              W_PA[27], W_PA[28], W_PA[29],
              W_PA[12], W_PA[13], W_PA[14], W_FL)
        b.sub(C['BM_J'], 1)
    b.while_(C['BM_J'], fila)


def _mod_uno(b, s, m, w):
    """Reduce (s,m) Q16.16 a [0,1) (signo 0); acotado a 64 vueltas."""
    cnt = w[0]; flag = w[1]; fl = w[2]
    # negativos
    b.clear(cnt); b.add(cnt, 64); b.set(flag, 1)
    def neg_loop():
        b.clear(flag)
        b.clear(w[3]); b.is_zero(s, w[3], w[4], SCRATCH)
        def aun_neg():
            _lt_u(b, m, CONST['FIX'], fl, w[4:8])
            def ge():
                b.sub_cell(m, CONST['FIX'], w[8])
            def lt():
                _cp(b, w[9], CONST['FIX'], SCRATCH)
                b.sub_cell(w[9], m, w[8])
                _cp(b, m, w[9], SCRATCH)
                b.clear(s)
            _if0(b, fl, ge)
            _if(b, fl, lt)
            b.sub(cnt, 1)
            b.clear(w[10]); b.is_zero(cnt, w[10], w[11], SCRATCH)
            _if0(b, w[10], lambda: b.set(flag, 1))
        _if0(b, w[3], aun_neg)
    b.while_(flag, neg_loop)
    # si aun negativo (desborde) -> 0
    b.clear(w[3]); b.is_nonzero(s, w[3], w[4], SCRATCH)
    def anula():
        b.clear(s); b.clear(m)
    _if(b, w[3], anula)
    # positivos: m -= FIX mientras m >= FIX
    b.clear(cnt); b.add(cnt, 64); b.set(flag, 1)
    def pos_loop():
        b.clear(flag)
        _lt_u(b, m, CONST['FIX'], fl, w[4:8])
        def ge():
            b.sub_cell(m, CONST['FIX'], w[8])
            b.sub(cnt, 1)
            b.clear(w[10]); b.is_zero(cnt, w[10], w[11], SCRATCH)
            def sigue():
                b.set(flag, 1)
            _if0(b, w[10], sigue)
        _if0(b, fl, ge)
    b.while_(flag, pos_loop)
    # si queda >= FIX por tope -> 0
    _lt_u(b, m, CONST['FIX'], fl, w[4:8])
    _if0(b, fl, lambda: b.clear(m))


def _fase_coord(b, k, coef_a_off, coef_c_off, coef_e_off,
                half_s, half_m, yhalf_s, yhalf_m, out_cell, w):
    """Calcula (coef_a*0.5 + coef_c*(Y+0.5) + coef_e) mod 1 y lo guarda."""
    # pares temporales en w[0..9]
    sm_mul(b, w[0], w[1], slot_cell(k, coef_a_off),
           slot_cell(k, coef_a_off + 1), half_s, half_m, W_AR)
    sm_mul(b, w[2], w[3], slot_cell(k, coef_c_off),
           slot_cell(k, coef_c_off + 1), yhalf_s, yhalf_m, W_AR)
    sm_add(b, w[4], w[5], w[0], w[1], w[2], w[3], W_AR)
    sm_add(b, w[6], w[7], w[4], w[5], slot_cell(k, coef_e_off),
           slot_cell(k, coef_e_off + 1), W_AR)
    # si modo ventana (2): solo normalizar signo/clamp; si baldosa (1) mod 1
    _eq_const(b, slot_cell(k, SO_MODE), 1, w[8])
    def tile():
        _mod_uno(b, w[6], w[7], w[9:24])
    _if(b, w[8], tile)
    def win():
        # negativo -> 0
        b.clear(w[10]); b.is_nonzero(w[6], w[10], w[11], SCRATCH)
        _if(b, w[10], lambda: b.clear(w[7]))
        # si m >= FIX -> 65535
        _lt_u(b, w[7], CONST['FIX'], w[10], w[11:15])
        def clamp():
            b.clear(w[7]); b.set(w[7], 65535)
        _if0(b, w[10], clamp)
    _if0(b, w[8], win)
    _cp(b, out_cell, w[7], SCRATCH)


def fase_inicio_fila(b, y_cell):
    """Al empezar una fila Y: fija PHASE_U/V de los slots con bitmap."""
    fg = W_PA[60]
    b.clear(fg); b.is_nonzero(C['BM_DESC'], fg, W_PA[61], SCRATCH)
    def haz():
        _fase_inicio_fila_cuerpo(b, y_cell)
    _if(b, fg, haz)


def _fase_inicio_fila_cuerpo(b, y_cell):
    # yhalf fixed en W_PA[30,31] y half en W_PA[32,33]
    yh_s, yh_m = W_PA[30], W_PA[31]
    h_s, h_m = W_PA[32], W_PA[33]
    b.clear(yh_s)
    b.clear(yh_m)
    indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=16, val=y_cell,
                              out=yh_m, kcell=W_PA[34], t1=W_PA[35])
    b.copy(CONST['HALF'], yh_m, SCRATCH)
    b.clear(h_s); b.clear(h_m)
    b.copy(CONST['HALF'], h_m, SCRATCH)
    for k in range(K_SLOTS):
        # activo si SO_MODE == 1 o 2
        b.clear(W_PA[36]); b.add(W_PA[36], 1)
        _eq_const(b, slot_cell(k, SO_MODE), 1, W_PA[37])
        _eq_const(b, slot_cell(k, SO_MODE), 2, W_PA[38])
        _or(b, W_PA[37], W_PA[38], W_PA[39], W_PA[40])
        def haz(k=k):
            _fase_coord(b, k, SO_COEF + 0, SO_COEF + 2, SO_COEF + 4,
                        h_s, h_m, yh_s, yh_m, PHASE_U[k], W_PA[0:26])
            _fase_coord(b, k, SO_COEF + 6, SO_COEF + 8, SO_COEF + 10,
                        h_s, h_m, yh_s, yh_m, PHASE_V[k], W_PA[0:26])
        _if(b, W_PA[39], haz)


def fase_avanzar_pixel(b):
    """Avanza la fase de cada slot con patron una columna."""
    fg = W_PA[60]
    b.clear(fg); b.is_nonzero(C['BM_DESC'], fg, W_PA[61], SCRATCH)
    def haz():
        _fase_avanzar_pixel_cuerpo(b)
    _if(b, fg, haz)


def _fase_avanzar_pixel_cuerpo(b):
    for k in range(K_SLOTS):
        _eq_const(b, slot_cell(k, SO_MODE), 1, W_PA[36])
        _eq_const(b, slot_cell(k, SO_MODE), 2, W_PA[37])
        _or(b, W_PA[36], W_PA[37], W_PA[38], W_PA[39])
        def haz(k=k):
            for coef_off, phase in ((SO_COEF + 0, PHASE_U[k]),
                                    (SO_COEF + 6, PHASE_V[k])):
                sm_add(b, W_PA[0], W_PA[1], CONST['C0'], phase,
                       slot_cell(k, coef_off), slot_cell(k, coef_off + 1),
                       W_AR)
                _eq_const(b, slot_cell(k, SO_MODE), 1, W_PA[8])
                def tile():
                    _mod_uno(b, W_PA[0], W_PA[1], W_PA[9:24])
                _if(b, W_PA[8], tile)
                def win():
                    b.clear(W_PA[10]); b.is_nonzero(W_PA[0], W_PA[10],
                                                   W_PA[11], SCRATCH)
                    _if(b, W_PA[10], lambda: b.clear(W_PA[1]))
                    _lt_u(b, W_PA[1], CONST['FIX'], W_PA[10], W_PA[11:15])
                    def clamp():
                        b.clear(W_PA[1]); b.set(W_PA[1], 65535)
                    _if0(b, W_PA[10], clamp)
                _if0(b, W_PA[8], win)
                _cp(b, phase, W_PA[1], SCRATCH)
        _if(b, W_PA[38], haz)


def emitir_color_slot(b, k, sale):
    """Entrega a `sale(r, g, b)` el RGB del pixel actual para la ranura k (patron o color plano)."""
    # es patron con bitmap?
    b.clear(W_PA[36]); b.add(W_PA[36], 1)
    _eq_const(b, slot_cell(k, SO_MODE), 1, W_PA[37])
    _eq_const(b, slot_cell(k, SO_MODE), 2, W_PA[38])
    _or(b, W_PA[37], W_PA[38], W_PA[39], W_PA[40])
    b.clear(W_PA[41]); b.is_nonzero(C['BM_DESC'], W_PA[41], W_PA[42], SCRATCH)
    _and(b, W_PA[39], W_PA[41], W_PA[43], W_PA[44])
    def patron():
        # limpiar temporales de descomposicion
        for i in range(20, 30):
            b.clear(W_PA[i])
        # u_idx = PHASE_U >> (16 - log2(BM_W)) -> W_PA[0]
        indice.descomponer_pow2(b, anchor=C['ANCHOR'], shift=10,
                                val=PHASE_U[k], q=W_PA[0], rem=W_PA[1],
                                kcell=W_PA[20], flag=W_PA[21],
                                less=W_PA[22], ge=W_PA[23],
                                t1=W_PA[24], t2=W_PA[25], t3=W_PA[26],
                                t4=W_PA[27])
        # v_idx = PHASE_V >> (16 - log2(BM_H)) (BM_H=32 -> shift 11)
        indice.descomponer_pow2(b, anchor=C['ANCHOR'], shift=11,
                                val=PHASE_V[k], q=W_PA[2], rem=W_PA[3],
                                kcell=W_PA[20], flag=W_PA[21],
                                less=W_PA[22], ge=W_PA[23],
                                t1=W_PA[24], t2=W_PA[25], t3=W_PA[26],
                                t4=W_PA[27])
        # clamp u a [0,BM_W-1] y v a [0,BM_H-1]
        _lt_u(b, W_PA[0], CONST['BMW'], W_PA[4], W_PA[20:24])
        def clamp_u():
            b.clear(W_PA[0]); b.add(W_PA[0], BM_W - 1)
        _if0(b, W_PA[4], clamp_u)
        _lt_u(b, W_PA[2], CONST['BMH'], W_PA[4], W_PA[20:24])
        def clamp_v():
            b.clear(W_PA[2]); b.add(W_PA[2], BM_H - 1)
        _if0(b, W_PA[4], clamp_v)
        # idx = (v<<6) + u
        b.clear(W_PA[5]); b.clear(W_PA[6]); b.clear(W_PA[7])
        indice.desplazar_izq_pow2(b, anchor=C['ANCHOR'], shift=6,
                                  val=W_PA[2], out=W_PA[5],
                                  kcell=W_PA[6], t1=W_PA[7])
        b.copy(W_PA[0], W_PA[5], SCRATCH)
        _inflate.leer_dinamico(b, PAT_BM_BASE, W_PA[5], C['BM_PACKED'],
                               C['PTMP21'])
        # extraer r,g,b
        for i in range(20, 30):
            b.clear(W_PA[i])
        indice.descomponer_pow2(b, anchor=C['ANCHOR'], shift=8,
                                val=C['BM_PACKED'], q=W_PA[8], rem=W_PA[9],
                                kcell=W_PA[20], flag=W_PA[21],
                                less=W_PA[22], ge=W_PA[23],
                                t1=W_PA[24], t2=W_PA[25], t3=W_PA[26],
                                t4=W_PA[27])
        indice.descomponer_pow2(b, anchor=C['ANCHOR'], shift=8,
                                val=W_PA[8], q=W_PA[10], rem=W_PA[11],
                                kcell=W_PA[20], flag=W_PA[21],
                                less=W_PA[22], ge=W_PA[23],
                                t1=W_PA[24], t2=W_PA[25], t3=W_PA[26],
                                t4=W_PA[27])
        indice.descomponer_pow2(b, anchor=C['ANCHOR'], shift=8,
                                val=W_PA[10], q=W_PA[12], rem=W_PA[13],
                                kcell=W_PA[20], flag=W_PA[21],
                                less=W_PA[22], ge=W_PA[23],
                                t1=W_PA[24], t2=W_PA[25], t3=W_PA[26],
                                t4=W_PA[27])
        sale(W_PA[9], W_PA[11], W_PA[13])
    def plano():
        sale(slot_cell(k, 4), slot_cell(k, 5), slot_cell(k, 6))
    _if(b, W_PA[43], patron)
    _if0(b, W_PA[43], plano)
