"""Rasterizador de cobertura por acumulador denso de área firmada en Brainfuck.

El módulo genera Brainfuck puro de ocho órdenes con `bfasm.BF` (celdas de 64
bits sin signo).  Implementa el núcleo del motor de cobertura de font-rs/AGG
adaptado a la cinta:

  - Las aristas del polígono se procesan una a una y en cualquier orden.
  - Cada fragmento de arista dentro de una celda de píxel aporta dos deltas al
    acumulador denso `acc[y, x]` y `acc[y, x+1]`, con una columna de guarda por
    fila (`paso = ancho + 1`).  No hay que ordenar aristas ni construir una
    lista de aristas activas.
  - Las coordenadas están en Q4.4 (unidad `S = 16`, 1/16 de píxel), sin signo y
    desplazadas por `origen_x` e `origen_y` (múltiplos de 16).  La página ocupa
    `[origen_x, origen_x + 16 * ancho] x [origen_y, origen_y + 16 * alto]`.
    Ese desplazamiento permite representar vértices ligeramente fuera de la
    página con celdas sin signo; el recorte a la página se hace en Brainfuck.
  - El acumulador guarda `sesgo + delta` para evitar números con signo.  El
    barrido por filas (solo dentro de la extensión global `YMIN..YMAX` y, en
    cada fila, entre `minx[y]` y `maxx[y]`) hace el prefix sum, aplica la regla
    nonzero o even-odd, obtiene cobertura 0..16 y la vuelca en un buffer de
    cobertura y/o mezcla el color RGB en un framebuffer de tres celdas por
    píxel.
  - Extras v0.15: tono subpíxel de guiones (`_aplicar_tono`, `TONE_ACT` y
    tabla `TONE_TAB`), y clip general por máscara de cobertura de 1 byte/píxel
    en arena de paso 2 (`emitir_clip_bandas`, `_clip_leer`/`_clip_escribir`,
    modo `CLIP_MODO`); al pintar, `_aplicar_clip_pack` multiplica COVP por la
    máscara y `_clip_escribir_fb` la escribe/intersecta con min.
  - El acceso indexado se hace con el pasillo dinámico de `inflate.py`, aislado
    en `idx_get` e `idx_set`.  Es Brainfuck puro y funciona en cintas pequeñas;
    para el framebuffer grande de 1000x1000 `bf2c` deberá reconocer ese idioma
    y bajarlo a `tape[base + idx]` en C (ver readme.md), porque el pasillo ocupa
    celdas auxiliares a la derecha de `pasillo`.

La precisión de cobertura es Q4.4: un píxel completo vale 512 en el acumulador
escalado (32 * S), y la cobertura final es `floor(magnitud / 32)` en 0..16.
Las áreas son exactas para los fragmentos de arista recta muestreados en la
cuadrícula Q4.4 (la intersección con los bordes de fila se trunca a 1/16 px).
"""

from bfasm import BF, SCRATCH
import indice
import inflate


S = 16
ESCALA_AREA = 32
SESGO = 4096
PBIAS = 4096


NOMBRES = (
    'K_SESGO', 'K_PBIAS', 'K_S', 'K_32', 'K_512', 'K_1024', 'K_16',
    'K_8', 'K_UNO', 'K_DOS', 'K_CERO', 'K_OX', 'K_OY', 'K_OYP',
    'K_OXP', 'K_W', 'K_WM1', 'K_H', 'K_W1', 'K_W3', 'K_HMAX',
    'SRC_R', 'SRC_G', 'SRC_B',
    'X0', 'Y0', 'X1', 'Y1', 'SIG', 'DY', 'ADX', 'DEC',
    'YA', 'YB', 'DYA', 'DYR', 'NUM', 'REM', 'QA', 'XA', 'XB', 'ADXR',
    'ROW', 'ROW_END', 'ROW_TOP', 'ROW_TOP2', 'ROW_ACC', 'ROW_COV',
    'ROW_FB', 'CFIRST', 'CLAST', 'CELDA', 'NCELLS',
    'LOSEG', 'HISEG', 'OVLO', 'OVHI', 'FS', 'DIST1', 'DIST2',
    'Q1', 'Q2', 'DYFR', 'COL', 'COLP', 'AREA', 'COVER32', 'DEL1', 'DEL2',
    'EDGE_IDX', 'EDGE_CONT', 'YMIN', 'YMAX',
    'SWEEP_REM', 'SROW', 'SACC', 'SCOV', 'SFB', 'MINXV', 'MAXXV',
    'SPIX', 'P', 'ACCV', 'MAG', 'NEG', 'NNEG', 'BIG', 'COVP',
    'ZFLAG', 'EQ16', 'IDX', 'IDX2', 'IDXV', 'OUTV', 'COV_I',
    'FB_I', 'DST', 'SRC', 'DIFF', 'PROD', 'ADJ', 'DLT', 'DGE',
    'NEWVAL', 'T0', 'T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7',
    'T8', 'T9', 'T10', 'T11', 'CP_TMP', 'STMP', 'LT_T', 'LT_U',
    'LT_TMP', 'EQ_TMP', 'EQ_AUX', 'EQ_T2', 'NOT_TMP', 'IF_TMP',
    'DIV_R', 'DIV_Q', 'DIV_CONT', 'DIV_FLESS', 'DIV_FGE',
    'MUL_CNT', 'IDX_TMP', 'F0', 'F1', 'F2', 'F3', 'F4', 'F5',
    'F6', 'EXT_T', 'EXT_F', 'D_TMP', 'SC_TMP', 'NE_TMP',
    'BR0', 'BR1', 'BR2', 'BR3', 'PLIEGA',
    # Framebuffer empaquetado RGB888 (1 celda/píxel), desmezcla y repintado.
    'K_255', 'K_256', 'K_65536', 'K_65535', 'K_RGB_PACK',
    'PK_V', 'PK_R', 'PK_G', 'PK_B', 'PK_REM', 'PK_CNT', 'PK_LT',
    'PK_GE', 'PK_T0', 'PK_T1', 'PK_T2', 'PK_T3', 'PK_T4', 'PK_T5',
    'PK_DST', 'PK_DIFF', 'PK_PROD', 'PK_ADJ', 'PK_FLAG', 'PK_TMP',
    # Regla de relleno dinámica y scissor de página.
    'RULE_CELL', 'RULE_FNZ', 'RULE_FEO', 'RULE_T0',
    'CLIP_X0', 'CLIP_Y0', 'CLIP_X1', 'CLIP_Y1', 'CLIP_T0', 'CLIP_T1',
    # Framebuffer en arena de paso 2 y barrido por bandas de una fila.
    'FB_ROW_OFF', 'PAGE_ROW', 'BAND_Y', 'BAND_CNT', 'BAND_COUNT',
    'BAND_T0', 'BAND_T1', 'BAND_T2', 'BAND_T3', 'BAND_FLAG',
    'BAND_ANCLA', 'BAND_K', 'BAND_KOYP', 'BAND_KOY', 'BAND_FBT',
    # Tono subpíxel de guiones y clip general (máscara por píxel).
    'TONE_ACT', 'TONE_T0', 'TONE_VAL',
    'CLIP_GEN', 'CLIP_MODO', 'CLIP_HAY', 'CLIP_VIEJO',
    'CLIP_T0', 'CLIP_T1', 'CLIP_T2', 'CLIP_T3',
    'CLIP_OLDX0', 'CLIP_OLDY0', 'CLIP_OLDX1', 'CLIP_OLDY1',
    'CLIP_VALID',
    'CLIP_OLDV', 'CLIP_NEWV', 'CLIP_IDX',
    'CULL_A', 'CULL_B', 'CULL_C', 'CULL_D', 'CULL_E', 'CULL_F',
    'CULL_T', 'CULL_BOT', 'CULL_KEEP',
    # Relleno en streaming sobre arena y volcado a paleta (lector.py).
    'K_64', 'K_65', 'CV_OLD', 'CV_VAL', 'CV_R', 'CV_C', 'CV_I',
    'CV_F0', 'CV_F1', 'CV_F2', 'CV_F3', 'CV_F4', 'CV_F5', 'CV_F6',
    'CV_F7', 'LT_SC', 'EQ_SC', 'NOT_SC',
)


class Lienzo:
    """Disposición de cinta para un lienzo de `ancho` x `alto` píxeles.

    Parámetros:
      - `ancho`, `alto`: tamaño de la página en píxeles.
      - `base`: dirección de la primera celda del estado (>= 100; las celdas
        0 y 1 quedan libres para los temporales de `bfasm`).
      - `origen_x`, `origen_y`: desplazamiento en unidades Q4.4 (múltiplo de
        16) de la esquina superior izquierda de la página dentro de las
        coordenadas sin signo de las aristas.
      - `max_aristas`: capacidad del array de aristas (4 celdas por arista:
        x0, y0, x1, y1 en Q4.4 ya desplazadas).
      - `con_cov`: reserva el buffer `cov` (ancho*alto celdas, cobertura 0..16).
      - `con_fb`: reserva el framebuffer `fb` (3 celdas RGB por píxel).
      - `pasillo`: dirección del pasillo de acceso indexado.  Por defecto se
        sitúa a la derecha de todos los buffers.  El pasillo necesita
        `max_idx + 4` celdas libres a su derecha (ver readme.md).
      - `sesgo`, `pbias`: sesgos del acumulador y del prefix sum (deben superar
        con holgura la suma de deltas y la magnitud del prefijo).
    """

    def __init__(self, ancho, alto, base=100, origen_x=32, origen_y=32,
                 max_aristas=32, con_cov=True, con_fb=False, pasillo=None,
                 sesgo=SESGO, pbias=PBIAS, fb_pack=False, con_clip=False,
                 direcciones=None, estado_base=None, fb_step2=False,
                 fb_vars=None, band_mode=False):
        assert ancho > 0 and alto > 0
        assert origen_x % S == 0 and origen_y % S == 0
        self.W = ancho
        self.H = alto
        self.base = base
        self.base_estado = base if estado_base is None else estado_base
        self.ox = origen_x
        self.oy = origen_y
        self.oxp = origen_x // S
        self.oyp = origen_y // S
        self.sesgo = sesgo
        self.pbias = pbias
        self.max_aristas = max_aristas
        self.con_clip = con_clip
        self.fb_pack = bool(fb_pack)
        self.fb_step2 = bool(fb_step2)
        self.fb_vars = fb_vars
        self.band_mode = bool(band_mode)
        self.acceso_arena = False
        self.fb_ancho = ancho
        self.fb_alto = alto
        self._off = {nombre: i for i, nombre in enumerate(NOMBRES)}
        if direcciones is not None:
            # Disposición manual: las celdas de estado viven en el layout
            # compacto (cerca de los datos estáticos del lector) y los buffers
            # grandes en una región directa con paso 1.  El pasillo canónico
            # queda pegado al estado y su corredor libre a la derecha.
            d = direcciones
            self.acc = d.get('acc')
            self.minx = d.get('minx')
            self.maxx = d.get('maxx')
            self.cov = d.get('cov')
            self.con_cov = self.cov is not None
            self.fb = d.get('fb')
            self.con_fb = self.fb is not None
            self.aristas = d['aristas']
            assert pasillo is not None, 'disposición manual exige pasillo'
            self.pasillo = pasillo
            max_idx = max((ancho + 1) * alto - 1, alto - 1,
                          4 * max_aristas - 1)
            if self.con_cov:
                max_idx = max(max_idx, ancho * alto - 1)
            if self.con_fb:
                max_idx = max(max_idx,
                              (ancho * alto if self.fb_pack
                               else 3 * ancho * alto) - 1)
            self.fin_pasillo = pasillo + max_idx + 4
            fines = [v + n for v, n in (
                (self.acc, alto * (ancho + 1)),
                (self.minx, alto), (self.maxx, alto),
                (self.aristas, 4 * max_aristas)) if v is not None]
            if self.fb is not None:
                fines.append(self.fb + (ancho * alto if self.fb_pack
                                        else 3 * ancho * alto))
            if self.cov is not None:
                fines.append(self.cov + ancho * alto)
            self.fin_cinta = max(fines)
            return
        direccion = base + len(NOMBRES)
        self.acc = direccion
        direccion += alto * (ancho + 1)
        self.minx = direccion
        direccion += alto
        self.maxx = direccion
        direccion += alto
        self.con_cov = con_cov
        self.cov = direccion if con_cov else None
        if con_cov:
            direccion += ancho * alto
        self.con_fb = con_fb
        self.fb = direccion if con_fb else None
        if con_fb:
            direccion += (ancho * alto if self.fb_pack
                          else 3 * ancho * alto)
        self.aristas = direccion
        direccion += 4 * max_aristas
        max_idx = max((ancho + 1) * alto - 1, alto - 1,
                      4 * max_aristas - 1)
        if con_cov:
            max_idx = max(max_idx, ancho * alto - 1)
        if con_fb:
            if self.fb_pack:
                max_idx = max(max_idx, ancho * alto - 1)
            else:
                max_idx = max(max_idx, 3 * ancho * alto - 1)
        if pasillo is None:
            pasillo = direccion + 8
        assert pasillo >= direccion, 'el pasillo debe estar a la derecha'
        self.pasillo = pasillo
        self.fin_pasillo = pasillo + max_idx + 4
        self.fin_cinta = direccion

    def c(self, nombre):
        """Devuelve la dirección absoluta de una celda de estado nombrada."""
        return self.base_estado + self._off[nombre]


def _suma(b, dst, src, tmp):
    """dst += src conservando src; `tmp` debe valer 0."""
    b.copy(src, dst, tmp)


def _resta(b, dst, src, tmp):
    """dst -= src conservando src; `tmp` debe valer 0."""
    b.sub_cell(dst, src, tmp)


def _copia(b, dst, src, tmp):
    """dst = src conservando src; `tmp` debe valer 0."""
    b.clear(dst)
    b.copy(src, dst, tmp)


def _suma_const(b, addr, n):
    """addr += n (constante positiva pequeña)."""
    valor = n
    while valor > 2000:
        b.add(addr, 2000)
        valor -= 2000
    if valor:
        b.add(addr, valor)


def _lt(b, L, a, c, out):
    """out = 1 si a < c, si no 0; conserva a y c."""
    b.lt(a, c, out, L.c('LT_T'), L.c('LT_U'), L.c('LT_TMP'), scratch=L.c('LT_SC'))


def _eq(b, L, a, c, out):
    """out = 1 si a == c, si no 0; conserva a y c."""
    if indice.igual(b, a, c, out, L.c('EQ_TMP'), L.c('EQ_T2')):
        return
    _copia(b, L.c('EQ_TMP'), a, L.c('CP_TMP'))
    _resta(b, L.c('EQ_TMP'), c, L.c('STMP'))
    b.clear(L.c('EQ_T2'))
    b.is_zero(L.c('EQ_TMP'), out, L.c('EQ_T2'), scratch=L.c('EQ_SC'))


def _not(b, L, a, out):
    """out = 1 - a para a en {0,1}; conserva a."""
    b.clear(L.c('NOT_TMP'))
    b.not_(a, out, L.c('NOT_TMP'), scratch=L.c('NOT_SC'))


def _doble(b, L, addr):
    """addr *= 2."""
    _copia(b, L.c('D_TMP'), addr, L.c('CP_TMP'))
    _suma(b, addr, L.c('D_TMP'), L.c('CP_TMP'))


def _trabajo_arit(L):
    """Nueve celdas de trabajo a cero para los intrínsecos de `indice.py`."""
    return [L.c(n) for n in (
        'DIV_R', 'DIV_Q', 'DIV_CONT', 'DIV_FLESS', 'DIV_FGE',
        'MUL_CNT', 'EXT_F', 'NE_TMP', 'EQ_AUX')]


def _ancla_arit(L):
    """Celda a cero que ancla los bloques aritméticos de `indice.py`."""
    return L.c('QA')


def _mul_completo(b, L, a, bcell, prod):
    """prod = a * bcell (mod 2^64), conserva a y bcell; O(1) en bf2c.

    `mul_q16` da los 48 bits altos del producto y, aplicado a `bcell << 16`,
    los 48 bits bajos; con ellos se reconstruye el producto completo.
    """
    w = _trabajo_arit(L)
    anc = _ancla_arit(L)
    bsh = L.c('OUTV')
    hi = L.c('DGE')
    lo = L.c('NEWVAL')
    l16 = L.c('IF_TMP')
    indice.desplazar_izq_pow2(
        b, anchor=anc, shift=16, val=bcell, out=bsh,
        kcell=w[0], t1=w[1])
    indice.mul_q16(b, anc, a, bcell, hi, w, w[8])
    indice.mul_q16(b, anc, a, bsh, lo, w, w[8])
    indice.descomponer_pow2(
        b, anchor=anc, shift=16, val=lo, q=bsh, rem=l16,
        kcell=w[0], flag=w[1], less=w[2], ge=w[3],
        t1=w[4], t2=w[5], t3=w[6], t4=w[7])
    indice.desplazar_izq_pow2(
        b, anchor=anc, shift=16, val=hi, out=lo,
        kcell=w[0], t1=w[1])
    _copia(b, prod, lo, L.c('CP_TMP'))
    _suma(b, prod, l16, L.c('CP_TMP'))


def _div_intrinseco(b, L, num, den, q, r):
    """Versión O(1) en bf2c de `_div_vars` (q, r distintos de num y den)."""
    w = _trabajo_arit(L)
    anc = _ancla_arit(L)
    if den == L.c('K_S') or den == L.c('K_16'):
        shift = 4
    elif den == L.c('K_32'):
        shift = 5
    elif den == L.c('K_1024'):
        shift = 10
    else:
        shift = None
    if shift is not None:
        indice.descomponer_pow2(
            b, anchor=anc, shift=shift, val=num, q=q, rem=r,
            kcell=w[0], flag=w[1], less=w[2], ge=w[3],
            t1=w[4], t2=w[5], t3=w[6], t4=w[7])
        return
    q_real = q
    if q == num or q == den:
        q_real = L.c('RULE_CELL')
    indice.div_u(b, anc, num, den, q_real, w)
    prod = L.c('CV_F6')
    _mul_completo(b, L, q_real, den, prod)
    if r == num:
        indice.resta_rapida(b, anc, r, num, prod, w[0], w[1], w[2])
    else:
        _copia(b, r, num, L.c('CP_TMP'))
        _resta(b, r, prod, L.c('STMP'))
    if q_real != q:
        _copia(b, q, q_real, L.c('CP_TMP'))


def _div_vars(b, L, num, den, q, r):
    """q = num // den, r = num % den (sin signo); conserva num y den."""
    if b._usar_intrinsecos():
        _div_intrinseco(b, L, num, den, q, r)
        return
    R = L.c('DIV_R')
    Q = L.c('DIV_Q')
    C = L.c('DIV_CONT')
    FL = L.c('DIV_FLESS')
    FG = L.c('DIV_FGE')
    _copia(b, R, num, L.c('CP_TMP'))
    b.clear(Q)
    b.set(C, 1)

    def cuerpo():
        _lt(b, L, R, den, FL)
        _not(b, L, FL, FG)

        def fin():
            b.clear(C)

        def paso():
            _resta(b, R, den, L.c('STMP'))
            b.add(Q, 1)

        b.if_(FL, fin)
        b.if_(FG, paso)

    b.while_(C, cuerpo)
    _copia(b, q, Q, L.c('CP_TMP'))
    if r != R:
        _copia(b, r, R, L.c('CP_TMP'))


def _div16(b, L, src, q, r):
    """q = src // 16, r = src % 16."""
    _div_vars(b, L, src, L.c('K_S'), q, r)


def _mult_pequeno(b, L, a, bcell, prod):
    """prod = a * bcell; pensado para bcell pequeño (<= 16)."""
    if b._usar_intrinsecos():
        _mul_completo(b, L, a, bcell, prod)
        return
    CNT = L.c('MUL_CNT')
    _copia(b, CNT, bcell, L.c('CP_TMP'))
    b.clear(prod)

    def cuerpo():
        _suma(b, prod, a, L.c('CP_TMP'))
        b.sub(CNT, 1)

    b.while_(CNT, cuerpo)


def _mult_const_cell(b, L, src, kcell, prod):
    """prod = src * kcell; bucle de `src` vueltas añadiendo `kcell`."""
    if b._usar_intrinsecos():
        _mul_completo(b, L, src, kcell, prod)
        return
    CNT = L.c('MUL_CNT')
    _copia(b, CNT, src, L.c('CP_TMP'))
    b.clear(prod)

    def cuerpo():
        _suma(b, prod, kcell, L.c('CP_TMP'))
        b.sub(CNT, 1)

    b.while_(CNT, cuerpo)


def idx_get(b, L, base, idx, out):
    """out = base[idx]; conserva idx; deja out con el valor leído.

    Es el pasillo dinámico canónico de `inflate.py`: el puntero avanza `idx+1`
    celdas desde `L.pasillo` dejando marcas, salta la distancia constante
    `K = base - pasillo - 1`, copia la celda y vuelve limpiando las marcas.  El
    idioma completo está aislado aquí para que `bf2c` pueda reconocerlo y
    bajarlo a `tape[base + idx]` en C.  `base` es una dirección absoluta
    constante; `base + idx` debe quedar a la izquierda de `L.pasillo`.
    """
    if getattr(L, 'acceso_arena', False):
        import inflate
        b.clear(L.c('IDX_TMP'))
        inflate.leer_dinamico(b, base, idx, out, L.c('IDX_TMP'))
        return
    A = L.pasillo
    TMP = L.c('IDX_TMP')
    for d in range(4):
        b.clear(A + d)
    b.clear(TMP)
    b.copy(idx, A, TMP)
    b.add(A, 1)
    b.at(A)
    b.emit('[-[->+<]+>>[->+<]<]')
    K = base - A - 1
    r = BF()
    r.pos = 0
    r.at(K)
    r.copy(K, 0, 1)
    r.at(-1)
    b.emit(r.texto())
    b.emit('[->[-<+>]<<]>')
    b.pos = b._fis(A)
    b.clear(out)
    b.copy(A, out, TMP)
    b.clear(A)


def idx_set(b, L, base, idx, val):
    """base[idx] = val; conserva idx y val.

    Variante de escritura del pasillo dinámico; ver `idx_get`.
    """
    if getattr(L, 'acceso_arena', False):
        import inflate
        b.clear(L.c('IDX_TMP'))
        inflate.escribir_dinamico(b, base, idx, val, L.c('IDX_TMP'))
        return
    A = L.pasillo
    TMP = L.c('IDX_TMP')
    for d in range(4):
        b.clear(A + d)
    b.clear(TMP)
    b.copy(idx, A, TMP)
    b.add(A, 1)
    b.clear(A + 2)
    b.copy(val, A + 2, TMP)
    b.at(A)
    b.emit('[-[->+<]+>>[->+<]<]')
    K = base - A - 1
    r = BF()
    r.pos = 0
    r.at(K)
    r.emit('[-]')
    r.at(2)
    r.emit('[')
    r.emit('-')
    r.at(K)
    r.emit('+')
    r.at(2)
    r.emit(']')
    r.at(0)
    b.emit(r.texto())
    b.emit('<[-<]>')
    b.pos = b._fis(A)


def _iniciar_constantes(b, L, color):
    """Inicializa las celdas constantes del estado."""
    valores = {
        'K_SESGO': L.sesgo, 'K_PBIAS': L.pbias, 'K_S': S,
        'K_32': ESCALA_AREA, 'K_512': 512, 'K_1024': 1024,
        'K_16': 16, 'K_8': 8, 'K_UNO': 1, 'K_DOS': 2,
        'K_OX': L.ox, 'K_OY': L.oy, 'K_OYP': L.oyp,
        'K_OXP': L.oxp, 'K_W': L.W, 'K_WM1': L.W - 1, 'K_H': L.H,
        'K_W1': L.W + 1, 'K_W3': 3 * L.W,
        'K_HMAX': L.oyp + L.H - 1,
        'SRC_R': color[0], 'SRC_G': color[1], 'SRC_B': color[2],
        'K_255': 255, 'K_256': 256, 'K_65536': 65536,
        'K_65535': 65535, 'K_64': 64, 'K_65': 65,
    }
    for nombre, valor in valores.items():
        b.set(L.c(nombre), valor)
    b.clear(L.c('K_CERO'))


def _intercambiar(b, L, a, c):
    """Intercambia los contenidos de dos celdas."""
    T = L.c('T0')
    _copia(b, T, a, L.c('CP_TMP'))
    _copia(b, a, c, L.c('CP_TMP'))
    _copia(b, c, T, L.c('CP_TMP'))
    b.clear(T)


def _aplicar_delta_idx(b, L, idx_cell, mag_cell):
    """acc[idx] += sigma * mag, con sigma = +1 si SIG==0, -1 si SIG==1."""
    ACCV = L.c('ACCV')
    idx_get(b, L, L.acc, idx_cell, ACCV)
    _not(b, L, L.c('SIG'), L.c('F5'))
    flag_sig = L.c('F0')
    flag_pos = L.c('F1')
    _copia(b, flag_sig, L.c('SIG'), L.c('CP_TMP'))
    _copia(b, flag_pos, L.c('F5'), L.c('CP_TMP'))

    def resta():
        _resta(b, ACCV, mag_cell, L.c('STMP'))

    def suma():
        _suma(b, ACCV, mag_cell, L.c('CP_TMP'))

    b.if_(flag_sig, resta)
    b.if_(flag_pos, suma)
    idx_set(b, L, L.acc, idx_cell, ACCV)


def _extender(b, L, col_cell):
    """Actualiza minx[ROW], maxx[ROW] y la extensión global con col_cell."""
    ROW = L.c('ROW')
    FL = L.c('F0')
    MINXV = L.c('MINXV')
    MAXXV = L.c('MAXXV')
    idx_get(b, L, L.minx, ROW, MINXV)
    _lt(b, L, col_cell, MINXV, FL)
    _copia(b, L.c('F1'), FL, L.c('CP_TMP'))

    def pon_min():
        idx_set(b, L, L.minx, ROW, col_cell)

    b.if_(L.c('F1'), pon_min)
    idx_get(b, L, L.maxx, ROW, MAXXV)
    _lt(b, L, MAXXV, col_cell, FL)
    _copia(b, L.c('F1'), FL, L.c('CP_TMP'))

    def pon_max():
        idx_set(b, L, L.maxx, ROW, col_cell)

    b.if_(L.c('F1'), pon_max)
    _lt(b, L, ROW, L.c('YMIN'), FL)
    _copia(b, L.c('F2'), FL, L.c('CP_TMP'))

    def pon_ymin():
        _copia(b, L.c('YMIN'), ROW, L.c('CP_TMP'))

    b.if_(L.c('F2'), pon_ymin)
    EXT_T = L.c('EXT_T')
    _copia(b, EXT_T, ROW, L.c('CP_TMP'))
    _suma_const(b, EXT_T, 1)
    _lt(b, L, L.c('YMAX'), EXT_T, FL)
    _copia(b, L.c('F3'), FL, L.c('CP_TMP'))

    def pon_ymax():
        _copia(b, L.c('YMAX'), EXT_T, L.c('CP_TMP'))

    b.if_(L.c('F3'), pon_ymax)


def _acumular_celda(b, L, col_cell, dyfr_cell, fs_cell):
    """Acumula un fragmento de celda en ACC según COL, DYFR y FS.

    `col_cell` es la columna absoluta de píxel (con el origen ya incluido);
    `dyfr_cell` es la altura en subpíxeles y `fs_cell` la suma de fracciones
    x de entrada y salida (0..32).  Si la celda cae a la izquierda de la página
    se suma su altura completa en la columna 0; si cae a la derecha se ignora.
    """
    COVER32 = L.c('COVER32')
    AREA = L.c('AREA')
    DEL1 = L.c('DEL1')
    DEL2 = L.c('DEL2')
    _copia(b, COVER32, dyfr_cell, L.c('CP_TMP'))
    for _ in range(5):
        _doble(b, L, COVER32)
    _mult_pequeno(b, L, fs_cell, dyfr_cell, AREA)
    _copia(b, DEL1, COVER32, L.c('CP_TMP'))
    _resta(b, DEL1, AREA, L.c('STMP'))
    _copia(b, DEL2, AREA, L.c('CP_TMP'))
    _lt(b, L, col_cell, L.c('K_OXP'), L.c('BR0'))
    _not(b, L, L.c('BR0'), L.c('BR1'))

    def izquierda():
        idx = L.c('IDX')
        _copia(b, idx, L.c('ROW_ACC'), L.c('CP_TMP'))
        _aplicar_delta_idx(b, L, idx, COVER32)
        _extender(b, L, L.c('K_CERO'))
        idx_set(b, L, L.maxx, L.c('ROW'), L.c('K_WM1'))

    def no_izquierda():
        COLP = L.c('COLP')
        _copia(b, COLP, col_cell, L.c('CP_TMP'))
        _resta(b, COLP, L.c('K_OXP'), L.c('STMP'))
        _lt(b, L, COLP, L.c('K_W'), L.c('BR0'))
        _copia(b, L.c('F5'), L.c('BR0'), L.c('CP_TMP'))

        def valido():
            idx = L.c('IDX')
            _copia(b, idx, L.c('ROW_ACC'), L.c('CP_TMP'))
            _suma(b, idx, COLP, L.c('CP_TMP'))
            _aplicar_delta_idx(b, L, idx, DEL1)
            _suma_const(b, idx, 1)
            _aplicar_delta_idx(b, L, idx, DEL2)
            _extender(b, L, COLP)

        b.if_(L.c('F5'), valido)
        _not(b, L, L.c('BR0'), L.c('BR2'))

        def fuera_derecha():
            idx_set(b, L, L.maxx, L.c('ROW'), L.c('K_WM1'))

        b.if_(L.c('BR2'), fuera_derecha)

    b.if_(L.c('BR0'), izquierda)
    b.if_(L.c('BR1'), no_izquierda)


def _x_de_y(b, L, y_cell, x_out):
    """Calcula la x Q4.4 de la arista en la coordenada y indicada."""
    DYA = L.c('DYA')
    NUM = L.c('NUM')
    Q1 = L.c('Q1')
    REM = L.c('REM')
    _copia(b, DYA, y_cell, L.c('CP_TMP'))
    _resta(b, DYA, L.c('Y0'), L.c('STMP'))
    _mult_pequeno(b, L, L.c('ADX'), DYA, NUM)
    _div_vars(b, L, NUM, L.c('DY'), Q1, REM)
    _copia(b, x_out, L.c('X0'), L.c('CP_TMP'))
    _not(b, L, L.c('DEC'), L.c('F5'))
    _copia(b, L.c('F0'), L.c('DEC'), L.c('CP_TMP'))
    _copia(b, L.c('F1'), L.c('F5'), L.c('CP_TMP'))

    def resta():
        _resta(b, x_out, Q1, L.c('STMP'))

    def suma():
        _suma(b, x_out, Q1, L.c('CP_TMP'))

    b.if_(L.c('F0'), resta)
    b.if_(L.c('F1'), suma)


def _cuerpo_arista(b, L):
    """Procesa la arista que hay en X0,Y0,X1,Y1 (con SIG=0 inicial)."""
    HFLAG = L.c('F0')
    _eq(b, L, L.c('Y0'), L.c('Y1'), HFLAG)
    _not(b, L, HFLAG, L.c('F2'))
    _copia(b, L.c('F1'), L.c('F2'), L.c('CP_TMP'))

    def cuerpo_vertical_no_horizontal():
        _cuerpo_arista_no_horizontal(b, L)

    b.if_(L.c('F1'), cuerpo_vertical_no_horizontal)


def _paso_arista_banda(b, L):
    """Carga una arista, la descarta si no cruza la fila actual (culling de
    rango Y) y si cruza ejecuta `_cuerpo_arista`.  Lo usan las variantes por
    bandas de una fila (relleno y máscara de clip)."""
    eidx = L.c('EDGE_IDX')
    idx = L.c('IDX2')
    for k, nombre in enumerate(('X0', 'Y0', 'X1', 'Y1')):
        _copia(b, idx, eidx, L.c('CP_TMP'))
        if k:
            _suma_const(b, idx, k)
        idx_get(b, L, L.aristas, idx, L.c(nombre))
    b.clear(L.c('SIG'))
    # bot = K_OY + K_S (fila local en coordenadas Q4.4)
    bot = L.c('CULL_BOT')
    _copia(b, bot, L.c('K_OY'), L.c('CP_TMP'))
    _suma(b, bot, L.c('K_S'), L.c('CP_TMP'))
    top = L.c('K_OY')
    fa = L.c('CULL_A'); fb = L.c('CULL_B'); fc = L.c('CULL_C')
    fd = L.c('CULL_D'); fe = L.c('CULL_E'); ff = L.c('CULL_F')
    ft = L.c('CULL_T'); keep = L.c('CULL_KEEP')
    _lt(b, L, top, L.c('Y0'), fa)      # Y0 > top
    _lt(b, L, top, L.c('Y1'), fb)      # Y1 > top
    b.clear(ft)
    b.or_(fa, fb, fc, ft)              # maxY > top
    _lt(b, L, L.c('Y0'), bot, fd)      # Y0 < bot
    _lt(b, L, L.c('Y1'), bot, fe)      # Y1 < bot
    b.clear(ft)
    b.or_(fd, fe, ff, ft)              # minY < bot
    b.clear(ft)
    b.and_(fc, ff, keep, ft)
    def cruza():
        _cuerpo_arista(b, L)
    b.if_(keep, cruza)

def _cuerpo_arista_no_horizontal(b, L):
    """Cuerpo de una arista no horizontal."""
    LESS = L.c('F0')
    _lt(b, L, L.c('Y1'), L.c('Y0'), LESS)
    _copia(b, L.c('F1'), LESS, L.c('CP_TMP'))

    def ordena():
        _intercambiar(b, L, L.c('X0'), L.c('X1'))
        _intercambiar(b, L, L.c('Y0'), L.c('Y1'))
        _not(b, L, L.c('SIG'), L.c('SC_TMP'))
        _copia(b, L.c('SIG'), L.c('SC_TMP'), L.c('CP_TMP'))

    b.if_(L.c('F1'), ordena)
    _copia(b, L.c('DY'), L.c('Y1'), L.c('CP_TMP'))
    _resta(b, L.c('DY'), L.c('Y0'), L.c('STMP'))
    _lt(b, L, L.c('X1'), L.c('X0'), L.c('DEC'))
    T2 = L.c('T2')
    T3 = L.c('T3')
    _copia(b, T3, L.c('X1'), L.c('CP_TMP'))
    _resta(b, T3, L.c('X0'), L.c('STMP'))
    _copia(b, L.c('ADX'), T3, L.c('CP_TMP'))
    _copia(b, L.c('F2'), L.c('DEC'), L.c('CP_TMP'))

    def dec_adx():
        _copia(b, T2, L.c('X0'), L.c('CP_TMP'))
        _resta(b, T2, L.c('X1'), L.c('STMP'))
        _copia(b, L.c('ADX'), T2, L.c('CP_TMP'))

    b.if_(L.c('F2'), dec_adx)
    R0 = L.c('T4')
    R1 = L.c('T5')
    _div16(b, L, L.c('Y0'), R0, L.c('REM'))
    YM1 = L.c('T6')
    _copia(b, YM1, L.c('Y1'), L.c('CP_TMP'))
    b.sub(YM1, 1)
    _div16(b, L, YM1, R1, L.c('REM'))
    TOP = L.c('T7')
    BOT = L.c('T8')
    _copia(b, TOP, R0, L.c('CP_TMP'))
    _lt(b, L, TOP, L.c('K_OYP'), L.c('F0'))
    _copia(b, L.c('F1'), L.c('F0'), L.c('CP_TMP'))

    def fija_top():
        _copia(b, TOP, L.c('K_OYP'), L.c('CP_TMP'))

    b.if_(L.c('F1'), fija_top)
    _copia(b, BOT, R1, L.c('CP_TMP'))
    _lt(b, L, L.c('K_HMAX'), BOT, L.c('F0'))
    _copia(b, L.c('F2'), L.c('F0'), L.c('CP_TMP'))

    def fija_bot():
        _copia(b, BOT, L.c('K_HMAX'), L.c('CP_TMP'))

    b.if_(L.c('F2'), fija_bot)
    _lt(b, L, BOT, TOP, L.c('F0'))
    _not(b, L, L.c('F0'), L.c('F3'))
    _copia(b, L.c('F4'), L.c('F3'), L.c('CP_TMP'))

    def hay_filas():
        _copia(b, L.c('ROW'), TOP, L.c('CP_TMP'))
        _resta(b, L.c('ROW'), L.c('K_OYP'), L.c('STMP'))
        _copia(b, L.c('ROW_END'), BOT, L.c('CP_TMP'))
        _resta(b, L.c('ROW_END'), L.c('K_OYP'), L.c('STMP'))
        _mult_const_cell(b, L, L.c('ROW'), L.c('K_W1'), L.c('ROW_ACC'))
        _mult_const_cell(b, L, L.c('ROW'), L.c('K_W'), L.c('ROW_COV'))
        _mult_const_cell(b, L, L.c('ROW'), L.c('K_W3'), L.c('ROW_FB'))
        b.set(L.c('F6'), 1)

        def paso_fila():
            _fila_arista(b, L)
            _suma_const(b, L.c('ROW'), 1)
            _suma(b, L.c('ROW_ACC'), L.c('K_W1'), L.c('CP_TMP'))
            _suma(b, L.c('ROW_COV'), L.c('K_W'), L.c('CP_TMP'))
            _suma(b, L.c('ROW_FB'), L.c('K_W3'), L.c('CP_TMP'))
            _lt(b, L, L.c('ROW_END'), L.c('ROW'), L.c('F0'))
            _not(b, L, L.c('F0'), L.c('F6'))

        b.while_(L.c('F6'), paso_fila)

    b.if_(L.c('F4'), hay_filas)


def _fila_arista(b, L):
    """Procesa una fila de la arista actual."""
    ROW = L.c('ROW')
    ROW_TOP = L.c('ROW_TOP')
    ROW_TOP2 = L.c('ROW_TOP2')
    _copia(b, ROW_TOP, ROW, L.c('CP_TMP'))
    for _ in range(4):
        _doble(b, L, ROW_TOP)
    _suma(b, ROW_TOP, L.c('K_OY'), L.c('CP_TMP'))
    _copia(b, ROW_TOP2, ROW_TOP, L.c('CP_TMP'))
    _suma(b, ROW_TOP2, L.c('K_S'), L.c('CP_TMP'))
    _copia(b, L.c('YA'), L.c('Y0'), L.c('CP_TMP'))
    _lt(b, L, L.c('YA'), ROW_TOP, L.c('F0'))
    _copia(b, L.c('F1'), L.c('F0'), L.c('CP_TMP'))

    def sube_a():
        _copia(b, L.c('YA'), ROW_TOP, L.c('CP_TMP'))

    b.if_(L.c('F1'), sube_a)
    _copia(b, L.c('YB'), L.c('Y1'), L.c('CP_TMP'))
    _lt(b, L, ROW_TOP2, L.c('YB'), L.c('F0'))
    _copia(b, L.c('F2'), L.c('F0'), L.c('CP_TMP'))

    def baja_a():
        _copia(b, L.c('YB'), ROW_TOP2, L.c('CP_TMP'))

    b.if_(L.c('F2'), baja_a)
    _copia(b, L.c('DYR'), L.c('YB'), L.c('CP_TMP'))
    _resta(b, L.c('DYR'), L.c('YA'), L.c('STMP'))
    _x_de_y(b, L, L.c('YA'), L.c('XA'))
    _x_de_y(b, L, L.c('YB'), L.c('XB'))
    T2 = L.c('T2')
    T3 = L.c('T3')
    _copia(b, T2, L.c('XB'), L.c('CP_TMP'))
    _resta(b, T2, L.c('XA'), L.c('STMP'))
    _copia(b, T3, L.c('XA'), L.c('CP_TMP'))
    _resta(b, T3, L.c('XB'), L.c('STMP'))
    _copia(b, L.c('ADXR'), T2, L.c('CP_TMP'))
    _copia(b, L.c('F2'), L.c('DEC'), L.c('CP_TMP'))

    def dec_adxr():
        _copia(b, L.c('ADXR'), T3, L.c('CP_TMP'))

    b.if_(L.c('F2'), dec_adxr)
    _eq(b, L, L.c('ADXR'), L.c('K_CERO'), L.c('BR2'))
    _not(b, L, L.c('BR2'), L.c('BR3'))

    def vertical():
        Q = L.c('COL')
        R = L.c('REM')
        _div16(b, L, L.c('XA'), Q, R)
        _copia(b, L.c('FS'), R, L.c('CP_TMP'))
        _suma(b, L.c('FS'), R, L.c('CP_TMP'))
        _copia(b, L.c('DYFR'), L.c('DYR'), L.c('CP_TMP'))
        _acumular_celda(b, L, Q, L.c('DYFR'), L.c('FS'))

    def inclinada():
        QXA = L.c('T0')
        QXB = L.c('T1')
        QXA1 = L.c('T4')
        QXB1 = L.c('T5')
        _div16(b, L, L.c('XA'), QXA, L.c('REM'))
        _div16(b, L, L.c('XB'), QXB, L.c('REM'))
        XAM1 = L.c('T6')
        XBM1 = L.c('T7')
        _copia(b, XAM1, L.c('XA'), L.c('CP_TMP'))
        b.sub(XAM1, 1)
        _copia(b, XBM1, L.c('XB'), L.c('CP_TMP'))
        b.sub(XBM1, 1)
        _div16(b, L, XAM1, QXA1, L.c('REM'))
        _div16(b, L, XBM1, QXB1, L.c('REM'))
        _copia(b, L.c('CFIRST'), QXA, L.c('CP_TMP'))
        _copia(b, L.c('CLAST'), QXB1, L.c('CP_TMP'))
        _copia(b, L.c('F5'), L.c('DEC'), L.c('CP_TMP'))

        def rama_dec():
            _copia(b, L.c('CFIRST'), QXA1, L.c('CP_TMP'))
            _copia(b, L.c('CLAST'), QXB, L.c('CP_TMP'))

        b.if_(L.c('F5'), rama_dec)
        _copia(b, L.c('NCELLS'), L.c('CLAST'), L.c('CP_TMP'))
        _resta(b, L.c('NCELLS'), L.c('CFIRST'), L.c('STMP'))
        _suma_const(b, L.c('NCELLS'), 1)
        _copia(b, L.c('F5'), L.c('DEC'), L.c('CP_TMP'))

        def nc_dec():
            _copia(b, L.c('NCELLS'), L.c('CFIRST'), L.c('CP_TMP'))
            _resta(b, L.c('NCELLS'), L.c('CLAST'), L.c('STMP'))
            _suma_const(b, L.c('NCELLS'), 1)

        b.if_(L.c('F5'), nc_dec)
        _copia(b, L.c('CELDA'), L.c('CFIRST'), L.c('CP_TMP'))

        def paso_celda():
            _celda_arista(b, L)
            _not(b, L, L.c('DEC'), L.c('F5'))
            _copia(b, L.c('F0'), L.c('DEC'), L.c('CP_TMP'))
            _copia(b, L.c('F1'), L.c('F5'), L.c('CP_TMP'))

            def resta_col():
                b.sub(L.c('CELDA'), 1)

            def suma_col():
                _suma_const(b, L.c('CELDA'), 1)

            b.if_(L.c('F0'), resta_col)
            b.if_(L.c('F1'), suma_col)
            b.sub(L.c('NCELLS'), 1)

        b.while_(L.c('NCELLS'), paso_celda)

    b.if_(L.c('BR2'), vertical)
    b.if_(L.c('BR3'), inclinada)


def _celda_arista(b, L):
    """Procesa la celda CELDA de la fila actual de una arista inclinada."""
    T0 = L.c('T0')
    T1 = L.c('T1')
    _copia(b, T0, L.c('CELDA'), L.c('CP_TMP'))
    for _ in range(4):
        _doble(b, L, T0)
    _copia(b, T1, T0, L.c('CP_TMP'))
    _suma(b, T1, L.c('K_S'), L.c('CP_TMP'))
    _copia(b, L.c('LOSEG'), L.c('XA'), L.c('CP_TMP'))
    _copia(b, L.c('HISEG'), L.c('XB'), L.c('CP_TMP'))
    _copia(b, L.c('F5'), L.c('DEC'), L.c('CP_TMP'))

    def rama_dec():
        _copia(b, L.c('LOSEG'), L.c('XB'), L.c('CP_TMP'))
        _copia(b, L.c('HISEG'), L.c('XA'), L.c('CP_TMP'))

    b.if_(L.c('F5'), rama_dec)
    _copia(b, L.c('OVLO'), L.c('LOSEG'), L.c('CP_TMP'))
    _lt(b, L, L.c('OVLO'), T0, L.c('F0'))
    _copia(b, L.c('F1'), L.c('F0'), L.c('CP_TMP'))

    def sube_lo():
        _copia(b, L.c('OVLO'), T0, L.c('CP_TMP'))

    b.if_(L.c('F1'), sube_lo)
    _copia(b, L.c('OVHI'), L.c('HISEG'), L.c('CP_TMP'))
    _lt(b, L, T1, L.c('OVHI'), L.c('F0'))
    _copia(b, L.c('F2'), L.c('F0'), L.c('CP_TMP'))

    def baja_hi():
        _copia(b, L.c('OVHI'), T1, L.c('CP_TMP'))

    b.if_(L.c('F2'), baja_hi)
    T2 = L.c('T2')
    T3 = L.c('T3')
    _copia(b, T2, L.c('OVLO'), L.c('CP_TMP'))
    _resta(b, T2, T0, L.c('STMP'))
    _copia(b, T3, L.c('OVHI'), L.c('CP_TMP'))
    _resta(b, T3, T0, L.c('STMP'))
    _copia(b, L.c('FS'), T2, L.c('CP_TMP'))
    _suma(b, L.c('FS'), T3, L.c('CP_TMP'))
    _not(b, L, L.c('DEC'), L.c('F5'))
    _copia(b, L.c('F0'), L.c('DEC'), L.c('CP_TMP'))
    _copia(b, L.c('F1'), L.c('F5'), L.c('CP_TMP'))

    def dist_inc():
        _copia(b, L.c('DIST1'), L.c('OVLO'), L.c('CP_TMP'))
        _resta(b, L.c('DIST1'), L.c('XA'), L.c('STMP'))
        _copia(b, L.c('DIST2'), L.c('OVHI'), L.c('CP_TMP'))
        _resta(b, L.c('DIST2'), L.c('XA'), L.c('STMP'))

    def dist_dec():
        _copia(b, L.c('DIST1'), L.c('XA'), L.c('CP_TMP'))
        _resta(b, L.c('DIST1'), L.c('OVHI'), L.c('STMP'))
        _copia(b, L.c('DIST2'), L.c('XA'), L.c('CP_TMP'))
        _resta(b, L.c('DIST2'), L.c('OVLO'), L.c('STMP'))

    b.if_(L.c('F0'), dist_dec)
    b.if_(L.c('F1'), dist_inc)
    _mult_pequeno(b, L, L.c('DIST1'), L.c('DYR'), L.c('NUM'))
    _div_vars(b, L, L.c('NUM'), L.c('ADXR'), L.c('Q1'), L.c('REM'))
    _mult_pequeno(b, L, L.c('DIST2'), L.c('DYR'), L.c('NUM'))
    _div_vars(b, L, L.c('NUM'), L.c('ADXR'), L.c('Q2'), L.c('REM'))
    _copia(b, L.c('DYFR'), L.c('Q2'), L.c('CP_TMP'))
    _resta(b, L.c('DYFR'), L.c('Q1'), L.c('STMP'))
    _acumular_celda(b, L, L.c('CELDA'), L.c('DYFR'), L.c('FS'))


def _mezclar_valor(b, L, dst_cell, src_cell, cov_cell):
    """Mezcla dst (0..255) con src usando cobertura 1..15; deja dst."""
    DST = dst_cell
    DIFF = L.c('DIFF')
    PROD = L.c('PROD')
    ADJ = L.c('ADJ')
    _lt(b, L, DST, src_cell, L.c('DLT'))
    _not(b, L, L.c('DLT'), L.c('F6'))
    _copia(b, L.c('F0'), L.c('DLT'), L.c('CP_TMP'))
    _copia(b, L.c('F1'), L.c('F6'), L.c('CP_TMP'))

    def claro():
        _copia(b, DIFF, src_cell, L.c('CP_TMP'))
        _resta(b, DIFF, DST, L.c('STMP'))
        _mult_pequeno(b, L, DIFF, cov_cell, PROD)
        _suma(b, PROD, L.c('K_8'), L.c('CP_TMP'))
        _div_vars(b, L, PROD, L.c('K_16'), ADJ, L.c('REM'))
        _suma(b, DST, ADJ, L.c('CP_TMP'))

    def oscuro():
        _copia(b, DIFF, DST, L.c('CP_TMP'))
        _resta(b, DIFF, src_cell, L.c('STMP'))
        _mult_pequeno(b, L, DIFF, cov_cell, PROD)
        _suma(b, PROD, L.c('K_8'), L.c('CP_TMP'))
        _div_vars(b, L, PROD, L.c('K_16'), ADJ, L.c('REM'))
        _resta(b, DST, ADJ, L.c('STMP'))

    b.if_(L.c('F0'), claro)
    b.if_(L.c('F1'), oscuro)


def _mezclar_canal(b, L, dst_cell, src_cell, cov_cell, idx_cell):
    """Mezcla un canal 0..255 con cobertura 1..15 y escribe el resultado."""
    DST = dst_cell
    _mezclar_valor(b, L, DST, src_cell, cov_cell)
    idx_set(b, L, L.fb, idx_cell, DST)


def _desplaza_izq(b, L, src, dst, veces):
    """dst = src << veces (intrínseco indexado O(1) en bf2c)."""
    indice.desplazar_izq_pow2(
        b, anchor=L.c('PK_TMP'), shift=veces, val=src, out=dst,
        kcell=L.c('PK_CNT'), t1=L.c('PK_T0'))


def _descomponer_pack(b, L, v_cell):
    """Descompone RGB888 empaquetado en PK_R, PK_G, PK_B (0..255)."""
    if v_cell != L.c('PK_V'):
        _copia(b, L.c('PK_V'), v_cell, L.c('CP_TMP'))
    indice.descomponer_pow2(
        b, anchor=L.c('PK_TMP'), shift=16, val=L.c('PK_V'),
        q=L.c('PK_R'), rem=L.c('PK_REM'), kcell=L.c('PK_CNT'),
        flag=L.c('PK_FLAG'), less=L.c('PK_LT'), ge=L.c('PK_GE'),
        t1=L.c('PK_T0'), t2=L.c('PK_T1'), t3=L.c('PK_T2'),
        t4=L.c('PK_T3'))
    indice.descomponer_pow2(
        b, anchor=L.c('PK_TMP'), shift=8, val=L.c('PK_REM'),
        q=L.c('PK_G'), rem=L.c('PK_B'), kcell=L.c('PK_CNT'),
        flag=L.c('PK_FLAG'), less=L.c('PK_LT'), ge=L.c('PK_GE'),
        t1=L.c('PK_T0'), t2=L.c('PK_T1'), t3=L.c('PK_T2'),
        t4=L.c('PK_T3'))


def _empaquetar_rgb(b, L, dst):
    """dst = PK_R << 16 | PK_G << 8 | PK_B."""
    _desplaza_izq(b, L, L.c('PK_R'), dst, 16)
    _desplaza_izq(b, L, L.c('PK_G'), L.c('PK_T4'), 8)
    _suma(b, dst, L.c('PK_T4'), L.c('CP_TMP'))
    _suma(b, dst, L.c('PK_B'), L.c('CP_TMP'))
    b.clear(L.c('PK_T4'))


def _fb_leer(b, L, idx, out):
    """Lee FB[idx]: acceso canónico o arena de paso 2 compacta."""
    if getattr(L, 'fb_step2', False) and getattr(L, 'fb_vars', None):
        vi, vo, vt, _vv = L.fb_vars
        b.clear(vi)
        b.copy(idx, vi, SCRATCH)
        inflate.leer_dinamico(b, L.fb, vi, vo, vt)
        b.clear(out)
        b.copy(vo, out, SCRATCH)
        return
    idx_get(b, L, L.fb, idx, out)


def _fb_escribir(b, L, idx, val):
    """Escribe FB[idx] = val: acceso canónico o arena de paso 2 compacta."""
    if getattr(L, 'fb_step2', False) and getattr(L, 'fb_vars', None):
        vi, _vo, vt, vv = L.fb_vars
        b.clear(vi)
        b.copy(idx, vi, SCRATCH)
        b.clear(vv)
        b.copy(val, vv, SCRATCH)
        inflate.escribir_dinamico(b, L.fb, vi, vv, vt)
        return
    idx_set(b, L, L.fb, idx, val)


def _aplicar_tono(b, L):
    """Si TONE_ACT != 0, sustituye COVP por TONE_TAB[COVP] (0..16)."""
    if not getattr(L, 'con_tono', False):
        return
    ACT = L.c('TONE_ACT')
    T0 = L.c('TONE_T0')
    VAL = L.c('TONE_VAL')
    b.clear(T0)
    b.copy(ACT, T0, SCRATCH)
    def cuerpo():
        idx_get(b, L, L.tono_tab, L.c('COVP'), VAL)
        b.clear(L.c('COVP'))
        b.copy(VAL, L.c('COVP'), SCRATCH)
    b.if_(T0, cuerpo)


def _clip_leer(b, L, idx, out):
    """Lee la máscara de clip general en idx (arena de paso 2)."""
    vi, vo, vt = L.clip_vars[0], L.clip_vars[1], L.clip_vars[2]
    b.clear(vi)
    b.copy(idx, vi, SCRATCH)
    inflate.leer_dinamico(b, L.clip_base, vi, vo, vt)
    b.clear(out)
    b.copy(vo, out, SCRATCH)


def _clip_escribir(b, L, idx, val):
    """Escribe la máscara de clip general en idx (arena de paso 2)."""
    vi, vv, vt = L.clip_vars[3], L.clip_vars[4], L.clip_vars[5]
    b.clear(vi)
    b.copy(idx, vi, SCRATCH)
    b.clear(vv)
    b.copy(val, vv, SCRATCH)
    inflate.escribir_dinamico(b, L.clip_base, vi, vv, vt)


def _clip_indice(b, L):
    """CLIP_IDX = FB_ROW_OFF + SPIX."""
    idx = L.c('CLIP_IDX')
    _copia(b, idx, L.c('FB_ROW_OFF'), L.c('CP_TMP'))
    _suma(b, idx, L.c('SPIX'), L.c('CP_TMP'))


def _clip_escribir_fb(b, L):
    """Modo CLIP_MODO: escribe COVP en la máscara (min con la anterior)."""
    idx = L.c('CLIP_IDX')
    _clip_indice(b, L)
    OLD = L.c('CLIP_OLDV')
    T0 = L.c('CLIP_T0')
    _copia(b, T0, L.c('CLIP_HAY'), L.c('CP_TMP'))
    # si hay clip anterior: min(OLD, COVP)
    def con_old():
        _clip_leer(b, L, idx, OLD)
        _lt(b, L, OLD, L.c('COVP'), L.c('CLIP_T2'))
        # si OLD < COVP escribir OLD, si no COVP
        def escribe_old():
            _clip_escribir(b, L, idx, OLD)
        # antes del if_, que consume la bandera
        _not(b, L, L.c('CLIP_T2'), L.c('CLIP_T3'))
        b.if_(L.c('CLIP_T2'), escribe_old)
        def escribe_cov():
            _clip_escribir(b, L, idx, L.c('COVP'))
        b.if_(L.c('CLIP_T3'), escribe_cov)
    b.if_(T0, con_old)
    _not(b, L, L.c('CLIP_HAY'), L.c('CLIP_T1'))
    def sin_old():
        _clip_escribir(b, L, idx, L.c('COVP'))
    b.if_(L.c('CLIP_T1'), sin_old)


def _aplicar_clip_indice(b, L, idx_cell):
    """Si CLIP_GEN != 0, COVP = COVP * mascara[idx_cell] / 16."""
    if not getattr(L, 'con_clip_gen', False):
        return
    T0 = L.c('CLIP_T0')
    _copia(b, T0, L.c('CLIP_GEN'), L.c('CP_TMP'))

    def cuerpo():
        _clip_leer(b, L, idx_cell, L.c('CLIP_OLDV'))
        MUL = L.c('CLIP_NEWV')
        _mult_pequeno(b, L, L.c('COVP'), L.c('CLIP_OLDV'), MUL)
        _suma_const(b, MUL, 8)
        _div_vars(b, L, MUL, L.c('K_16'), L.c('COVP'), L.c('REM'))

    b.if_(T0, cuerpo)


def _aplicar_clip_pack(b, L):
    """Si CLIP_GEN != 0, COVP = COVP * mascara[FB_ROW_OFF+SPIX] / 16."""
    if not getattr(L, 'con_clip_gen', False):
        return
    _clip_indice(b, L)
    _aplicar_clip_indice(b, L, L.c('CLIP_IDX'))


def _escribir_fb_pack_normal(b, L):
    """Escribe el píxel actual en el framebuffer empaquetado RGB888."""
    COVP = L.c('COVP')
    _aplicar_clip_pack(b, L)
    _aplicar_tono(b, L)
    idx = L.c('FB_I')
    _copia(b, idx, L.c('SCOV'), L.c('CP_TMP'))
    _suma(b, idx, L.c('SPIX'), L.c('CP_TMP'))
    _suma(b, idx, L.c('FB_ROW_OFF'), L.c('CP_TMP'))
    _eq(b, L, COVP, L.c('K_16'), L.c('EQ16'))
    _copia(b, L.c('F0'), L.c('EQ16'), L.c('CP_TMP'))

    def opaco():
        _fb_escribir(b, L, idx, L.c('K_RGB_PACK'))

    b.if_(L.c('F0'), opaco)
    _not(b, L, L.c('EQ16'), L.c('F1'))
    _copia(b, L.c('F2'), L.c('F1'), L.c('CP_TMP'))

    def semitono():
        _not(b, L, COVP, L.c('ZFLAG'))
        _not(b, L, L.c('ZFLAG'), L.c('F3'))

        def con_tinta():
            _fb_leer(b, L, idx, L.c('PK_V'))
            _descomponer_pack(b, L, L.c('PK_V'))
            _mezclar_valor(b, L, L.c('PK_R'), L.c('SRC_R'), COVP)
            _mezclar_valor(b, L, L.c('PK_G'), L.c('SRC_G'), COVP)
            _mezclar_valor(b, L, L.c('PK_B'), L.c('SRC_B'), COVP)
            _empaquetar_rgb(b, L, L.c('PK_T5'))
            _fb_escribir(b, L, idx, L.c('PK_T5'))

        b.if_(L.c('F3'), con_tinta)

    b.if_(L.c('F2'), semitono)


def _escribir_fb_pack(b, L):
    """Escribe el píxel actual en el framebuffer empaquetado."""
    _escribir_fb_pack_normal(b, L)


def _clip_cero_total(b, L):
    """Pone a cero toda la máscara de clip (W*H celdas)."""
    IDX = L.c('CLIP_IDX')
    b.clear(IDX)
    ROW = L.c('CLIP_T0')
    b.clear(ROW)
    X = L.c('CLIP_T1')
    CONTY = L.c('CLIP_T2')
    CONTX = L.c('CLIP_T3')
    alto = (L.c('K_H') if getattr(L, 'clip_rango', False)
            else getattr(L, 'fb_alto', L.H))
    _copia(b, CONTY, alto, L.c('CP_TMP'))

    def fila():
        b.clear(X)
        _copia(b, CONTX, L.c('K_W'), L.c('CP_TMP'))

        def col():
            _clip_escribir(b, L, IDX, L.c('K_CERO'))
            _suma_const(b, IDX, 1)
            _suma_const(b, X, 1)
            b.sub(CONTX, 1)
        b.while_(CONTX, col)
        _suma_const(b, ROW, 1)
    b.while_(CONTY, lambda: (fila(), b.sub(CONTY, 1)))


def _clip_limpiar_filas(b, L, y0_cell, n_cell):
    """Pone a cero n filas de la máscara desde la fila y0 (runtime)."""
    Y = L.c('CLIP_T0')
    X = L.c('CLIP_T1')
    IDX = L.c('CLIP_IDX')
    _copia(b, Y, y0_cell, L.c('CP_TMP'))
    # IDX = Y * W
    b.clear(IDX)
    _mult_const_cell(b, L, Y, L.c('K_W'), IDX)
    NC = L.c('CLIP_T2')
    _copia(b, NC, n_cell, L.c('CP_TMP'))

    def paso():
        CONT = L.c('CLIP_T3')
        _copia(b, CONT, L.c('K_W'), L.c('CP_TMP'))
        b.while_(CONT, lambda: (
            _clip_escribir(b, L, IDX, L.c('K_CERO')),
            _suma_const(b, IDX, 1),
            b.sub(CONT, 1)))
        b.sub(NC, 1)
    b.while_(NC, paso)


def _fila_barrido_clip(b, L, regla):
    """Como _fila_barrido, pero escribe la máscara de clip y limpia fuera."""
    idx_get(b, L, L.minx, L.c('SROW'), L.c('MINXV'))
    idx_get(b, L, L.maxx, L.c('SROW'), L.c('MAXXV'))
    _lt(b, L, L.c('MAXXV'), L.c('MINXV'), L.c('F0'))       # F0: min>max
    _not(b, L, L.c('F0'), L.c('F1'))                        # F1: hay span
    _copia(b, L.c('F2'), L.c('F1'), L.c('CP_TMP'))
    # si hay máscara anterior, limpiar columnas fuera del intervalo
    TV = L.c('CLIP_T0')
    _copia(b, TV, L.c('CLIP_HAY'), L.c('CP_TMP'))

    def con_viejo():
        CONT = L.c('CLIP_T2')
        X = L.c('CLIP_T1')
        IDX = L.c('CLIP_IDX')

        def limpiar_lados():
            if not getattr(L, 'clip_rango', False):
                # izquierda: x = 0 .. minx-1
                _copia(b, CONT, L.c('MINXV'), L.c('CP_TMP'))
                _copia(b, IDX, L.c('FB_ROW_OFF'), L.c('CP_TMP'))
                b.clear(X)

                def paso_izq():
                    _clip_escribir(b, L, IDX, L.c('K_CERO'))
                    _suma_const(b, IDX, 1)
                    _suma_const(b, X, 1)
                    b.sub(CONT, 1)
                b.while_(CONT, paso_izq)
                # derecha: x = maxx+1 .. W-1
                _copia(b, X, L.c('MAXXV'), L.c('CP_TMP'))
                _suma_const(b, X, 1)
                _lt(b, L, X, L.c('K_W'), L.c('F3'))
                def der():
                    N = L.c('CLIP_T3')
                    _copia(b, N, L.c('K_W'), L.c('CP_TMP'))
                    _resta(b, N, X, L.c('STMP'))
                    _copia(b, IDX, L.c('FB_ROW_OFF'), L.c('CP_TMP'))
                    _suma(b, IDX, X, L.c('CP_TMP'))
                    def paso_der():
                        _clip_escribir(b, L, IDX, L.c('K_CERO'))
                        _suma_const(b, IDX, 1)
                        b.sub(N, 1)
                    b.while_(N, paso_der)
                b.if_(L.c('F3'), der)
                return
            # Solo es necesario limpiar dentro de la caja de la mascara
            # anterior: fuera de CLIP_OLDX0..OLDX1 ya era cero.
            ox0 = L.c('CLIP_OLDX0')
            ox1 = L.c('CLIP_OLDX1')
            fin = L.c('CULL_A')
            _copia(b, fin, L.c('MINXV'), L.c('CP_TMP'))
            _lt(b, L, ox1, fin, L.c('F0'))

            def fin_ox1():
                _copia(b, fin, ox1, L.c('CP_TMP'))

            b.if_(L.c('F0'), fin_ox1)
            _lt(b, L, ox0, fin, L.c('F0'))

            def haz_izq():
                _copia(b, CONT, fin, L.c('CP_TMP'))
                _resta(b, CONT, ox0, L.c('STMP'))
                _copia(b, IDX, L.c('FB_ROW_OFF'), L.c('CP_TMP'))
                _suma(b, IDX, ox0, L.c('CP_TMP'))

                def paso():
                    _clip_escribir(b, L, IDX, L.c('K_CERO'))
                    _suma_const(b, IDX, 1)
                    b.sub(CONT, 1)

                b.while_(CONT, paso)

            b.if_(L.c('F0'), haz_izq)
            sig = L.c('CULL_B')
            _copia(b, sig, L.c('MAXXV'), L.c('CP_TMP'))
            _suma_const(b, sig, 1)
            _lt(b, L, sig, ox0, L.c('F0'))

            def pon_ox0():
                _copia(b, sig, ox0, L.c('CP_TMP'))

            b.if_(L.c('F0'), pon_ox0)
            _lt(b, L, sig, ox1, L.c('F0'))

            def haz_der():
                N = L.c('CULL_C')
                _copia(b, N, ox1, L.c('CP_TMP'))
                _resta(b, N, sig, L.c('STMP'))
                _copia(b, IDX, L.c('FB_ROW_OFF'), L.c('CP_TMP'))
                _suma(b, IDX, sig, L.c('CP_TMP'))

                def paso():
                    _clip_escribir(b, L, IDX, L.c('K_CERO'))
                    _suma_const(b, IDX, 1)
                    b.sub(N, 1)

                b.while_(N, paso)

            b.if_(L.c('F0'), haz_der)

        def span():
            limpiar_lados()

        def sin_span():
            # fila completa a cero
            _clip_limpiar_filas(b, L, L.c('PAGE_ROW'), L.c('K_UNO'))

        FL = L.c('CLIP_T0')
        _copia(b, FL, L.c('F1'), L.c('CP_TMP'))
        b.if_(FL, span)
        # F1 se conserva: si no hay span, limpiar fila entera
        _copia(b, FL, L.c('F1'), L.c('CP_TMP'))
        FZ = L.c('CLIP_T2')
        _not(b, L, L.c('F1'), FZ)
        def haz_sin():
            _clip_limpiar_filas(b, L, L.c('PAGE_ROW'), L.c('K_UNO'))
        b.if_(FZ, haz_sin)
    b.if_(TV, con_viejo)

    def con_datos():
        _copia(b, L.c('P'), L.c('K_PBIAS'), L.c('CP_TMP'))
        _copia(b, L.c('SPIX'), L.c('MINXV'), L.c('CP_TMP'))
        b.clear(L.c('IDXV'))
        _copia(b, L.c('IDX'), L.c('SACC'), L.c('CP_TMP'))
        _suma(b, L.c('IDX'), L.c('MINXV'), L.c('CP_TMP'))
        _copia(b, L.c('COV_I'), L.c('SCOV'), L.c('CP_TMP'))
        _suma(b, L.c('COV_I'), L.c('MINXV'), L.c('CP_TMP'))
        _copia(b, L.c('T0'), L.c('MAXXV'), L.c('CP_TMP'))
        _resta(b, L.c('T0'), L.c('MINXV'), L.c('STMP'))
        _suma_const(b, L.c('T0'), 1)

        def paso_pixel():
            idx_get(b, L, L.acc, L.c('IDX'), L.c('ACCV'))
            _suma(b, L.c('P'), L.c('ACCV'), L.c('CP_TMP'))
            _resta(b, L.c('P'), L.c('K_SESGO'), L.c('STMP'))
            idx_set(b, L, L.acc, L.c('IDX'), L.c('K_SESGO'))
            _cobertura_desde_p(b, L, regla)
            _escribir_fb(b, L)
            _suma_const(b, L.c('SPIX'), 1)
            _suma_const(b, L.c('IDX'), 1)
            _suma_const(b, L.c('COV_I'), 1)
            b.sub(L.c('T0'), 1)
        b.while_(L.c('T0'), paso_pixel)
        # Resetea el delta derecho de la última celda tocada (columna
        # maxx+1; si maxx=W-1 coincide con la columna de guarda) además de
        # minx/maxx, para que el acumulador quede listo para otro camino sin
        # reinicializar toda la página.
        guard_idx = L.c('IDX2')
        _copia(b, guard_idx, L.c('SACC'), L.c('CP_TMP'))
        _suma(b, guard_idx, L.c('MAXXV'), L.c('CP_TMP'))
        _suma_const(b, guard_idx, 1)
        idx_set(b, L, L.acc, guard_idx, L.c('K_SESGO'))
        idx_set(b, L, L.minx, L.c('SROW'), L.c('K_W'))
        idx_set(b, L, L.maxx, L.c('SROW'), L.c('K_CERO'))
    b.if_(L.c('F2'), con_datos)


def emitir_clip_bandas(b, L, n_edges_cell, regla='nonzero',
                       fila0_cell=None, fila1_cell=None):
    """Rasteriza el camino de recorte actual a la máscara de clip general.

    Reutiliza el acumulador de una fila por bandas (igual que
    `emitir_pintar_bandas`), pero en vez de mezclar color escribe cobertura en
    la máscara CLIP_LOG (arena de paso 2, W*H celdas) con modo `CLIP_MODO`.
    Si ya había clip (`CLIP_HAY`), limpia fuera del nuevo camino e intersecta
    con `min(antigua, nueva)`; si es el primero, pone la máscara a cero antes.
    """
    if fila0_cell is None or fila1_cell is None:
        raise ValueError('emitir_clip_bandas necesita fila0 y fila1')
    b.set(L.c('CLIP_MODO'), 1)
    # ¿había clip anterior?
    OLD = L.c('CLIP_VIEJO')
    _copia(b, OLD, L.c('CLIP_HAY'), L.c('CP_TMP'))
    # primero: cero total
    _not(b, L, L.c('CLIP_HAY'), L.c('CLIP_T1'))
    def haz_primero():
        _clip_cero_total(b, L)
    b.if_(L.c('CLIP_T1'), haz_primero)
    # si había clip, limpiar filas anteriores a fila0 y posteriores a fila1
    def con_viejo():
        # filas 0..fila0-1
        F0 = L.c('CLIP_T2')
        _copia(b, F0, fila0_cell, L.c('CP_TMP'))
        def hay_antes():
            _clip_limpiar_filas(b, L, L.c('K_CERO'), fila0_cell)
        b.if_(F0, hay_antes)
        # filas fila1+1..H-1
        Y = L.c('CLIP_T2')
        _copia(b, Y, fila1_cell, L.c('CP_TMP'))
        _suma_const(b, Y, 1)
        N = L.c('CLIP_T3')
        _copia(b, N, getattr(L, 'fb_alto', L.H), L.c('CP_TMP'))
        _resta(b, N, Y, L.c('STMP'))
        FZ = L.c('CLIP_T0')
        _not(b, L, N, FZ)
        FD = L.c('CLIP_T1')
        _not(b, L, FZ, FD)
        def hay_despues():
            _clip_limpiar_filas(b, L, Y, N)
        b.if_(FD, hay_despues)
    b.if_(OLD, con_viejo)
    # bandas
    Yc = L.c('BAND_Y')
    CNT = L.c('BAND_COUNT')
    _copia(b, Yc, fila0_cell, L.c('CP_TMP'))
    _copia(b, CNT, fila1_cell, L.c('CP_TMP'))
    _resta(b, CNT, fila0_cell, L.c('STMP'))
    _suma_const(b, CNT, 1)
    T0 = L.c('BAND_T0')
    _copia(b, T0, Yc, L.c('CP_TMP'))
    b.clear(L.c('FB_ROW_OFF'))
    WT = L.c('BAND_T1')
    b.clear(WT)
    b.copy(T0, WT, SCRATCH)

    def mul_fila():
        _suma_const(b, L.c('FB_ROW_OFF'), L.W)
        b.sub(WT, 1)
    b.while_(WT, mul_fila)
    b.clear(T0)

    def paso_banda():
        _copia(b, L.c('PAGE_ROW'), Yc, L.c('CP_TMP'))
        _copia(b, L.c('K_OYP'), Yc, L.c('CP_TMP'))
        _suma_const(b, L.c('K_OYP'), L.oyp)
        _copia(b, L.c('K_HMAX'), L.c('K_OYP'), L.c('CP_TMP'))
        b.clear(L.c('BAND_KOYP'))
        b.copy(L.c('K_OYP'), L.c('BAND_KOYP'), SCRATCH)
        indice.desplazar_izq_pow2(
            b, anchor=L.c('BAND_ANCLA'), shift=4, val=L.c('BAND_KOYP'),
            out=L.c('BAND_KOY'), kcell=L.c('BAND_K'), t1=L.c('BAND_T2'))
        _copia(b, L.c('K_OY'), L.c('BAND_KOY'), L.c('CP_TMP'))
        b.clear(L.c('YMIN'))
        b.clear(L.c('YMAX'))
        b.clear(L.c('EDGE_IDX'))
        _copia(b, L.c('EDGE_CONT'), n_edges_cell, L.c('CP_TMP'))

        def paso_arista():
            _paso_arista_banda(b, L)
            _suma_const(b, L.c('EDGE_IDX'), 4)
            b.sub(L.c('EDGE_CONT'), 1)

        b.while_(L.c('EDGE_CONT'), paso_arista)
        # sweep de la fila
        _lt(b, L, L.c('YMAX'), L.c('YMIN'), L.c('F0'))
        _not(b, L, L.c('F0'), L.c('F1'))
        _copia(b, L.c('F2'), L.c('F1'), L.c('CP_TMP'))
        def hay_sweep():
            _copia(b, L.c('SROW'), L.c('YMIN'), L.c('CP_TMP'))
            _copia(b, L.c('SWEEP_REM'), L.c('YMAX'), L.c('CP_TMP'))
            _resta(b, L.c('SWEEP_REM'), L.c('YMIN'), L.c('STMP'))
            _mult_const_cell(b, L, L.c('SROW'), L.c('K_W1'), L.c('SACC'))
            _mult_const_cell(b, L, L.c('SROW'), L.c('K_W'), L.c('SCOV'))
            _mult_const_cell(b, L, L.c('SROW'), L.c('K_W3'), L.c('SFB'))
            def paso_fila_local():
                _fila_barrido_clip(b, L, regla)
                _suma_const(b, L.c('SROW'), 1)
                _suma(b, L.c('SACC'), L.c('K_W1'), L.c('CP_TMP'))
                _suma(b, L.c('SCOV'), L.c('K_W'), L.c('CP_TMP'))
                _suma(b, L.c('SFB'), L.c('K_W3'), L.c('CP_TMP'))
                b.sub(L.c('SWEEP_REM'), 1)
            b.while_(L.c('SWEEP_REM'), paso_fila_local)
        b.if_(L.c('F2'), hay_sweep)
        _suma_const(b, Yc, 1)
        _suma_const(b, L.c('FB_ROW_OFF'), L.W)
        b.sub(CNT, 1)
    b.while_(CNT, paso_banda)
    b.clear(L.c('CLIP_MODO'))
    b.set(L.c('CLIP_HAY'), 1)
    b.set(L.c('CLIP_GEN'), 1)
    return L


def _clip_min_cell(b, L, dst, a, c):
    """dst = min(a, c); dst distinto de a y c."""
    tmp = L.c('CULL_E')
    _copia(b, tmp, a, L.c('CP_TMP'))
    _lt(b, L, c, tmp, L.c('F0'))

    def pon():
        _copia(b, tmp, c, L.c('CP_TMP'))

    b.if_(L.c('F0'), pon)
    _copia(b, dst, tmp, L.c('CP_TMP'))


def _clip_max_cell(b, L, dst, a, c):
    """dst = max(a, c); dst distinto de a y c."""
    tmp = L.c('CULL_E')
    _copia(b, tmp, a, L.c('CP_TMP'))
    _lt(b, L, tmp, c, L.c('F0'))

    def pon():
        _copia(b, tmp, c, L.c('CP_TMP'))

    b.if_(L.c('F0'), pon)
    _copia(b, dst, tmp, L.c('CP_TMP'))


def _clip_limpiar_intervalo(b, L, ini_cell, fin_cell):
    """Pone a cero las filas [ini, fin) de la mascara de clip."""
    _lt(b, L, ini_cell, fin_cell, L.c('F0'))

    def haz():
        st = L.c('CULL_C')
        n = L.c('CULL_D')
        _copia(b, st, ini_cell, L.c('CP_TMP'))
        _copia(b, n, fin_cell, L.c('CP_TMP'))
        _resta(b, n, st, L.c('STMP'))
        _clip_limpiar_filas(b, L, st, n)

    b.if_(L.c('F0'), haz)


def clip_ruta_a_mascara_rt(b, L, regla_cell,
                           x0c, y0c, x1c, y1c):
    """Interseca el camino actual del acumulador denso con la mascara.

    El acumulador de `L` contiene las aristas del camino (cualquier numero de
    aristas y subcaminos) y la extension se pasa en x0c/y0c/x1c/y1c (pixels,
    x1/y1 exclusivos).  La mascara vive en `L.clip_base` (arena de paso 2,
    W*H celdas, cobertura 0..16) y se lee/escribe con `_clip_leer`/
    `_clip_escribir`.  Regla: nonzero si `regla_cell` vale 0, even-odd si no.
    `L.clip_rango=True` activa la limpieza acotada a la caja anterior.
    """
    b.set(L.c('CLIP_MODO'), 1)
    OLD = L.c('CLIP_VIEJO')
    _copia(b, OLD, L.c('CLIP_HAY'), L.c('CP_TMP'))

    # CLIP_VALID = (x0 < x1) && (y0 < y1)
    _lt(b, L, x0c, x1c, L.c('CULL_A'))
    _lt(b, L, y0c, y1c, L.c('CULL_B'))
    b.clear(L.c('CULL_C'))
    b.clear(L.c('CULL_F'))
    b.and_(L.c('CULL_A'), L.c('CULL_B'), L.c('CULL_C'),
           L.c('CULL_F'))
    b.clear(L.c('CLIP_VALID'))

    def marca_valid():
        b.set(L.c('CLIP_VALID'), 1)

    b.if_(L.c('CULL_C'), marca_valid)

    def con_old():
        def hay_valid():
            # filas anteriores a la caja nueva
            _clip_min_cell(b, L, L.c('CULL_A'), L.c('CLIP_OLDY1'), y0c)
            _clip_limpiar_intervalo(b, L, L.c('CLIP_OLDY0'),
                                    L.c('CULL_A'))
            # filas posteriores a la caja nueva
            _clip_max_cell(b, L, L.c('CULL_B'), L.c('CLIP_OLDY0'), y1c)
            _clip_limpiar_intervalo(b, L, L.c('CULL_B'),
                                    L.c('CLIP_OLDY1'))

        def sin_valid():
            _clip_limpiar_intervalo(b, L, L.c('CLIP_OLDY0'),
                                    L.c('CLIP_OLDY1'))

        _copia(b, L.c('F0'), L.c('CLIP_VALID'), L.c('CP_TMP'))
        b.if_(L.c('F0'), hay_valid)
        _not(b, L, L.c('CLIP_VALID'), L.c('F0'))
        b.if_(L.c('F0'), sin_valid)

    def con_nuevo():
        _clip_cero_total(b, L)

    _copia(b, L.c('F0'), OLD, L.c('CP_TMP'))
    b.if_(L.c('F0'), con_old)
    _not(b, L, OLD, L.c('F0'))
    b.if_(L.c('F0'), con_nuevo)

    def sweep():
        _copia(b, L.c('BAND_Y'), y0c, L.c('CP_TMP'))
        _copia(b, L.c('BAND_COUNT'), y1c, L.c('CP_TMP'))
        _resta(b, L.c('BAND_COUNT'), y0c, L.c('STMP'))
        _mult_const_cell(b, L, L.c('BAND_Y'), L.c('K_W'),
                         L.c('FB_ROW_OFF'))
        _copia(b, L.c('SROW'), y0c, L.c('CP_TMP'))
        _mult_const_cell(b, L, y0c, L.c('K_W1'), L.c('SACC'))
        _mult_const_cell(b, L, y0c, L.c('K_W'), L.c('SCOV'))

        def paso():
            _copia(b, L.c('PAGE_ROW'), L.c('BAND_Y'), L.c('CP_TMP'))
            _copia(b, L.c('SROW'), L.c('BAND_Y'), L.c('CP_TMP'))
            _fila_barrido_clip(b, L, regla_cell)
            _suma_const(b, L.c('BAND_Y'), 1)
            _suma(b, L.c('FB_ROW_OFF'), L.c('K_W'), L.c('CP_TMP'))
            _suma(b, L.c('SACC'), L.c('K_W1'), L.c('CP_TMP'))
            _suma(b, L.c('SCOV'), L.c('K_W'), L.c('CP_TMP'))
            b.sub(L.c('BAND_COUNT'), 1)

        b.while_(L.c('BAND_COUNT'), paso)

    _copia(b, L.c('F0'), L.c('CLIP_VALID'), L.c('CP_TMP'))
    b.if_(L.c('F0'), sweep)

    # Actualizar la caja de la mascara (interseccion con la anterior).
    def upd_old():
        def upd_old_valid():
            _clip_max_cell(b, L, L.c('CULL_A'), L.c('CLIP_OLDX0'), x0c)
            _clip_max_cell(b, L, L.c('CULL_B'), L.c('CLIP_OLDY0'), y0c)
            _clip_min_cell(b, L, L.c('CULL_C'), L.c('CLIP_OLDX1'), x1c)
            _clip_min_cell(b, L, L.c('CULL_D'), L.c('CLIP_OLDY1'), y1c)
            for dst, src in (
                    (L.c('CLIP_OLDX0'), L.c('CULL_A')),
                    (L.c('CLIP_OLDY0'), L.c('CULL_B')),
                    (L.c('CLIP_OLDX1'), L.c('CULL_C')),
                    (L.c('CLIP_OLDY1'), L.c('CULL_D'))):
                _copia(b, dst, src, L.c('CP_TMP'))

        def upd_old_invalid():
            for nombre in ('CLIP_OLDX0', 'CLIP_OLDY0',
                           'CLIP_OLDX1', 'CLIP_OLDY1'):
                b.clear(L.c(nombre))

        _copia(b, L.c('F0'), L.c('CLIP_VALID'), L.c('CP_TMP'))
        b.if_(L.c('F0'), upd_old_valid)
        _not(b, L, L.c('CLIP_VALID'), L.c('F0'))
        b.if_(L.c('F0'), upd_old_invalid)

    def upd_nuevo():
        def copia():
            for dst, src in (
                    (L.c('CLIP_OLDX0'), x0c),
                    (L.c('CLIP_OLDY0'), y0c),
                    (L.c('CLIP_OLDX1'), x1c),
                    (L.c('CLIP_OLDY1'), y1c)):
                _copia(b, dst, src, L.c('CP_TMP'))

        def limpia():
            for nombre in ('CLIP_OLDX0', 'CLIP_OLDY0',
                           'CLIP_OLDX1', 'CLIP_OLDY1'):
                b.clear(L.c(nombre))

        _copia(b, L.c('F0'), L.c('CLIP_VALID'), L.c('CP_TMP'))
        b.if_(L.c('F0'), copia)
        _not(b, L, L.c('CLIP_VALID'), L.c('F0'))
        b.if_(L.c('F0'), limpia)

    _copia(b, L.c('F0'), OLD, L.c('CP_TMP'))
    b.if_(L.c('F0'), upd_old)
    _not(b, L, OLD, L.c('F0'))
    b.if_(L.c('F0'), upd_nuevo)

    b.clear(L.c('CLIP_MODO'))
    b.set(L.c('CLIP_HAY'), 1)
    b.set(L.c('CLIP_GEN'), 1)
    return L


def _escribir_fb_normal(b, L):
    """Escribe el píxel actual en el framebuffer RGB según COVP."""
    if getattr(L, 'con_clip', False):
        # Scissor rectangular [CLIP_X0, CLIP_X1) x [CLIP_Y0, CLIP_Y1).
        en = L.c('PK_FLAG')
        b.set(en, 1)
        fila = L.c('PAGE_ROW') if getattr(L, 'band_mode', False) else L.c('SROW')
        _lt(b, L, fila, L.c('CLIP_Y0'), L.c('PK_LT'))
        b.if_(L.c('PK_LT'), lambda: b.clear(en))
        _lt(b, L, L.c('CLIP_Y1'), fila, L.c('PK_LT'))
        b.if_(L.c('PK_LT'), lambda: b.clear(en))
        _lt(b, L, L.c('SPIX'), L.c('CLIP_X0'), L.c('PK_LT'))
        b.if_(L.c('PK_LT'), lambda: b.clear(en))
        _lt(b, L, L.c('CLIP_X1'), L.c('SPIX'), L.c('PK_LT'))
        b.if_(L.c('PK_LT'), lambda: b.clear(en))

        def dentro():
            if getattr(L, 'fb_pack', False):
                _escribir_fb_pack(b, L)
            else:
                _escribir_fb_sin_clip(b, L)

        b.if_(en, dentro)
        return
    if getattr(L, 'fb_pack', False):
        _escribir_fb_pack_normal(b, L)
    else:
        _escribir_fb_sin_clip(b, L)


def _escribir_fb(b, L):
    """Escribe el píxel actual, o la máscara de clip si CLIP_MODO != 0."""
    if getattr(L, 'con_clip_gen', False):
        if not getattr(L, 'con_fb', False) and                 getattr(L, 'fb', None) is None:
            # Lienzo solo de cobertura/mascara (p. ej. Lcam del lector).
            _clip_escribir_fb(b, L)
            return
        T0 = L.c('CLIP_T0')
        _copia(b, T0, L.c('CLIP_MODO'), L.c('CP_TMP'))

        def modo_clip():
            _clip_escribir_fb(b, L)

        b.if_(T0, modo_clip)
        FN = L.c('CLIP_T1')
        _not(b, L, L.c('CLIP_MODO'), FN)

        def normal():
            _escribir_fb_normal(b, L)

        b.if_(FN, normal)
        return
    _escribir_fb_normal(b, L)


def _escribir_fb_sin_clip(b, L):
    """Ruta clásica del framebuffer RGB888 de 3 celdas/píxel."""
    COVP = L.c('COVP')
    _eq(b, L, COVP, L.c('K_16'), L.c('EQ16'))
    _copia(b, L.c('F0'), L.c('EQ16'), L.c('CP_TMP'))

    def opaco():
        for canal, nombre in enumerate(('SRC_R', 'SRC_G', 'SRC_B')):
            idx = L.c('FB_I')
            _copia(b, idx, L.c('SFB'), L.c('CP_TMP'))
            idx2 = L.c('IDX2')
            _copia(b, idx2, L.c('SPIX'), L.c('CP_TMP'))
            _doble(b, L, idx2)
            _suma(b, idx, idx2, L.c('CP_TMP'))
            _suma(b, idx, L.c('SPIX'), L.c('CP_TMP'))
            if canal == 1:
                _suma_const(b, idx, 1)
            elif canal == 2:
                _suma_const(b, idx, 2)
            idx_set(b, L, L.fb, idx, L.c(nombre))

    b.if_(L.c('F0'), opaco)
    _not(b, L, L.c('EQ16'), L.c('F1'))
    _copia(b, L.c('F2'), L.c('F1'), L.c('CP_TMP'))

    def semitono():
        _not(b, L, COVP, L.c('ZFLAG'))
        _not(b, L, L.c('ZFLAG'), L.c('F3'))

        def con_tinta():
            for canal, nombre in enumerate(('SRC_R', 'SRC_G', 'SRC_B')):
                idx = L.c('FB_I')
                _copia(b, idx, L.c('SFB'), L.c('CP_TMP'))
                idx2 = L.c('IDX2')
                _copia(b, idx2, L.c('SPIX'), L.c('CP_TMP'))
                _doble(b, L, idx2)
                _suma(b, idx, idx2, L.c('CP_TMP'))
                _suma(b, idx, L.c('SPIX'), L.c('CP_TMP'))
                if canal == 1:
                    _suma_const(b, idx, 1)
                elif canal == 2:
                    _suma_const(b, idx, 2)
                idx_get(b, L, L.fb, idx, L.c('DST'))
                _mezclar_canal(b, L, L.c('DST'), L.c(nombre), COVP, idx)

        b.if_(L.c('F3'), con_tinta)

    b.if_(L.c('F2'), semitono)


def _cobertura_desde_p(b, L, regla):
    """Calcula COVP (0..16) a partir del prefijo sesgado P.

    `regla` es `'nonzero'`, `'evenodd'` (resueltas en generación) o una celda
    de estado con 0 = nonzero y distinto de 0 = even-odd (regla dinámica).
    """
    P = L.c('P')
    MAG = L.c('MAG')
    NEG = L.c('NEG')
    NNEG = L.c('NNEG')
    _lt(b, L, P, L.c('K_PBIAS'), NEG)
    _not(b, L, NEG, NNEG)
    _copia(b, L.c('F0'), NEG, L.c('CP_TMP'))
    _copia(b, L.c('F1'), NNEG, L.c('CP_TMP'))

    def negativo():
        _copia(b, MAG, L.c('K_PBIAS'), L.c('CP_TMP'))
        _resta(b, MAG, P, L.c('STMP'))

    def positivo():
        _copia(b, MAG, P, L.c('CP_TMP'))
        _resta(b, MAG, L.c('K_PBIAS'), L.c('STMP'))

    b.if_(L.c('F0'), negativo)
    b.if_(L.c('F1'), positivo)
    if not isinstance(regla, str):
        # Regla dinámica: se plegadan ambas ramas bajo sendos indicadores.
        FNZ = L.c('RULE_FNZ')
        FEO = L.c('RULE_FEO')
        b.eq_char(regla, 0, FNZ, L.c('RULE_T0'), L.c('STMP'))
        _not(b, L, FNZ, FEO)

        def rama_nonzero():
            BIG = L.c('BIG')
            _lt(b, L, L.c('K_512'), MAG, BIG)

            def limita():
                _copia(b, MAG, L.c('K_512'), L.c('CP_TMP'))

            b.if_(BIG, limita)
            _div_vars(b, L, MAG, L.c('K_32'), L.c('COVP'), L.c('REM'))

        def rama_evenodd():
            FL = L.c('F6')
            BIG = L.c('BIG')
            b.set(FL, 1)

            def reduce():
                _lt(b, L, MAG, L.c('K_1024'), BIG)
                _not(b, L, BIG, L.c('F2'))
                _copia(b, L.c('F3'), BIG, L.c('CP_TMP'))

                def fin():
                    b.clear(FL)

                b.if_(L.c('F3'), fin)
                _copia(b, L.c('F4'), L.c('F2'), L.c('CP_TMP'))

                def resta_mod():
                    _resta(b, MAG, L.c('K_1024'), L.c('STMP'))

                b.if_(L.c('F4'), resta_mod)

            b.while_(FL, reduce)
            _lt(b, L, L.c('K_512'), MAG, BIG)
            _copia(b, L.c('F5'), BIG, L.c('CP_TMP'))

            def pliega():
                T = L.c('PLIEGA')
                _copia(b, T, L.c('K_1024'), L.c('CP_TMP'))
                _resta(b, T, MAG, L.c('STMP'))
                _copia(b, MAG, T, L.c('CP_TMP'))

            b.if_(L.c('F5'), pliega)
            _div_vars(b, L, MAG, L.c('K_32'), L.c('COVP'), L.c('REM'))

        b.if_(FNZ, rama_nonzero)
        b.if_(FEO, rama_evenodd)
        return
    if regla == 'nonzero':
        _lt(b, L, L.c('K_512'), MAG, L.c('BIG'))
        _copia(b, L.c('F2'), L.c('BIG'), L.c('CP_TMP'))

        def limita():
            _copia(b, MAG, L.c('K_512'), L.c('CP_TMP'))

        b.if_(L.c('F2'), limita)
    else:
        b.set(L.c('F6'), 1)

        def reduce():
            _lt(b, L, MAG, L.c('K_1024'), L.c('BIG'))
            _not(b, L, L.c('BIG'), L.c('F2'))
            _copia(b, L.c('F3'), L.c('BIG'), L.c('CP_TMP'))

            def fin():
                b.clear(L.c('F6'))

            b.if_(L.c('F3'), fin)
            _copia(b, L.c('F4'), L.c('F2'), L.c('CP_TMP'))

            def resta_mod():
                _resta(b, MAG, L.c('K_1024'), L.c('STMP'))

            b.if_(L.c('F4'), resta_mod)

        b.while_(L.c('F6'), reduce)
        _lt(b, L, L.c('K_512'), MAG, L.c('BIG'))
        _copia(b, L.c('F5'), L.c('BIG'), L.c('CP_TMP'))

        def pliega():
            T = L.c('PLIEGA')
            _copia(b, T, L.c('K_1024'), L.c('CP_TMP'))
            _resta(b, T, MAG, L.c('STMP'))
            _copia(b, MAG, T, L.c('CP_TMP'))

        b.if_(L.c('F5'), pliega)
    _div_vars(b, L, MAG, L.c('K_32'), L.c('COVP'), L.c('REM'))


def _barrido(b, L, regla, al_pixel=None):
    """Barre las filas YMIN..YMAX por la extensión minx/maxx de cada fila."""
    _lt(b, L, L.c('YMAX'), L.c('YMIN'), L.c('F0'))
    _not(b, L, L.c('F0'), L.c('F1'))
    _copia(b, L.c('F2'), L.c('F1'), L.c('CP_TMP'))

    def hay():
        _copia(b, L.c('SROW'), L.c('YMIN'), L.c('CP_TMP'))
        _copia(b, L.c('SWEEP_REM'), L.c('YMAX'), L.c('CP_TMP'))
        _resta(b, L.c('SWEEP_REM'), L.c('YMIN'), L.c('STMP'))
        _mult_const_cell(b, L, L.c('SROW'), L.c('K_W1'), L.c('SACC'))
        _mult_const_cell(b, L, L.c('SROW'), L.c('K_W'), L.c('SCOV'))
        _mult_const_cell(b, L, L.c('SROW'), L.c('K_W3'), L.c('SFB'))

        def paso_fila():
            _fila_barrido(b, L, regla, al_pixel)
            _suma_const(b, L.c('SROW'), 1)
            _suma(b, L.c('SACC'), L.c('K_W1'), L.c('CP_TMP'))
            _suma(b, L.c('SCOV'), L.c('K_W'), L.c('CP_TMP'))
            _suma(b, L.c('SFB'), L.c('K_W3'), L.c('CP_TMP'))
            b.sub(L.c('SWEEP_REM'), 1)

        b.while_(L.c('SWEEP_REM'), paso_fila)

    b.if_(L.c('F2'), hay)


def _fila_barrido(b, L, regla, al_pixel):
    """Barre una fila del acumulador y pinta sus píxeles."""
    idx_get(b, L, L.minx, L.c('SROW'), L.c('MINXV'))
    idx_get(b, L, L.maxx, L.c('SROW'), L.c('MAXXV'))
    _lt(b, L, L.c('MAXXV'), L.c('MINXV'), L.c('F0'))
    _not(b, L, L.c('F0'), L.c('F1'))
    _copia(b, L.c('F2'), L.c('F1'), L.c('CP_TMP'))

    def fila_con_datos():
        _copia(b, L.c('P'), L.c('K_PBIAS'), L.c('CP_TMP'))
        _copia(b, L.c('SPIX'), L.c('MINXV'), L.c('CP_TMP'))
        b.clear(L.c('IDXV'))
        _copia(b, L.c('IDX'), L.c('SACC'), L.c('CP_TMP'))
        _suma(b, L.c('IDX'), L.c('MINXV'), L.c('CP_TMP'))
        _copia(b, L.c('COV_I'), L.c('SCOV'), L.c('CP_TMP'))
        _suma(b, L.c('COV_I'), L.c('MINXV'), L.c('CP_TMP'))
        _copia(b, L.c('T0'), L.c('MAXXV'), L.c('CP_TMP'))
        _resta(b, L.c('T0'), L.c('MINXV'), L.c('STMP'))
        _suma_const(b, L.c('T0'), 1)

        def paso_pixel():
            idx_get(b, L, L.acc, L.c('IDX'), L.c('ACCV'))
            _suma(b, L.c('P'), L.c('ACCV'), L.c('CP_TMP'))
            _resta(b, L.c('P'), L.c('K_SESGO'), L.c('STMP'))
            idx_set(b, L, L.acc, L.c('IDX'), L.c('K_SESGO'))
            _cobertura_desde_p(b, L, regla)
            if L.con_cov:
                idx_set(b, L, L.cov, L.c('COV_I'), L.c('COVP'))
            if L.con_fb:
                _escribir_fb(b, L)
            if al_pixel is not None:
                al_pixel(b, L)
            _suma_const(b, L.c('SPIX'), 1)
            _suma_const(b, L.c('IDX'), 1)
            _suma_const(b, L.c('COV_I'), 1)
            b.sub(L.c('T0'), 1)

        b.while_(L.c('T0'), paso_pixel)
        # Resetea el delta derecho de la última celda tocada (columna
        # maxx+1; si maxx=W-1 coincide con la columna de guarda) además de
        # minx/maxx, para que el acumulador quede listo para otro camino sin
        # reinicializar toda la página.
        guard_idx = L.c('IDX2')
        _copia(b, guard_idx, L.c('SACC'), L.c('CP_TMP'))
        _suma(b, guard_idx, L.c('MAXXV'), L.c('CP_TMP'))
        _suma_const(b, guard_idx, 1)
        idx_set(b, L, L.acc, guard_idx, L.c('K_SESGO'))
        idx_set(b, L, L.minx, L.c('SROW'), L.c('K_W'))
        idx_set(b, L, L.maxx, L.c('SROW'), L.c('K_CERO'))

    b.if_(L.c('F2'), fila_con_datos)


def _cargar_constantes_estado(b, L, color):
    """Deja listas las celdas constantes y los buffers de estado."""
    _iniciar_constantes(b, L, color)
    for i in range(L.H * (L.W + 1)):
        _copia(b, L.acc + i, L.c('K_SESGO'), L.c('CP_TMP'))
    for y in range(L.H):
        b.set(L.minx + y, L.W)
        b.clear(L.maxx + y)
    if L.con_cov:
        for i in range(L.W * L.H):
            b.clear(L.cov + i)
    b.set(L.c('YMIN'), L.H)
    b.clear(L.c('YMAX'))
    for nombre in ('IDX_TMP', 'CP_TMP', 'STMP'):
        b.clear(L.c(nombre))


def emitir_relleno(b, L, poligonos, color=(0, 0, 0), regla='nonzero',
                   al_pixel=None):
    """Emite en `b` el relleno completo de una lista de polígonos.

    Parámetros:
      - `b`: `bfasm.BF` donde se añade el código.
      - `L`: `Lienzo` con la disposición de cinta.
      - `poligonos`: lista de subcaminos; cada subcamino es una lista de
        vértices `(x, y)` en Q4.4 enteros, relativos a la esquina superior
        izquierda de la página (pueden ser negativos dentro del margen que
        permite `origen_x/origen_y`).  Cada subcamino se cierra solo.
      - `color`: tupla `(r, g, b)` 0..255 para el framebuffer.
      - `regla`: `'nonzero'` o `'evenodd'`.
      - `al_pixel`: callback opcional de emisión; si se pasa, se invoca una vez
        durante la generación con `(b, L)` para añadir código Brainfuck que se
        ejecutará en cada píxel barrido (con la cobertura en `L.c('COVP')`).
        Sirve como callback de píxeles sin llamadas en tiempo de ejecución.

    Tras inicializar el acumulador y los buffers, carga las aristas en
    `L.aristas`, ejecuta el cuerpo genérico de arista para cada una y barre el
    acumulador volcando la cobertura en `L.cov` y/o mezclando en `L.fb`.
    """
    assert regla in ('nonzero', 'evenodd')
    aristas = []
    for poly in poligonos:
        n = len(poly)
        if n < 2:
            continue
        for i in range(n):
            x0, y0 = poly[i]
            x1, y1 = poly[(i + 1) % n]
            if x0 == x1 and y0 == y1:
                continue
            aristas.append((int(x0) + L.ox, int(y0) + L.oy,
                            int(x1) + L.ox, int(y1) + L.oy))
    assert len(aristas) <= L.max_aristas, 'demasiadas aristas'
    _cargar_constantes_estado(b, L, color)
    for i, (x0, y0, x1, y1) in enumerate(aristas):
        base = L.aristas + 4 * i
        b.set(base, max(0, x0))
        b.set(base + 1, max(0, y0))
        b.set(base + 2, max(0, x1))
        b.set(base + 3, max(0, y1))
    b.clear(L.c('EDGE_IDX'))
    b.set(L.c('EDGE_CONT'), len(aristas))

    def paso_arista():
        eidx = L.c('EDGE_IDX')
        idx = L.c('IDX2')
        for k, nombre in enumerate(('X0', 'Y0', 'X1', 'Y1')):
            _copia(b, idx, eidx, L.c('CP_TMP'))
            if k:
                _suma_const(b, idx, k)
            idx_get(b, L, L.aristas, idx, L.c(nombre))
        b.clear(L.c('SIG'))
        _cuerpo_arista(b, L)
        _suma_const(b, eidx, 4)
        b.sub(L.c('EDGE_CONT'), 1)

    b.while_(L.c('EDGE_CONT'), paso_arista)
    _barrido(b, L, regla, al_pixel)
    return L


def emitir_iniciar_rt(b, L, color=(255, 255, 255), blanco=(255, 255, 255),
                      con_fb_limpio=True):
    """Inicializa el lienzo para pintado inmediato con geometría de runtime.

    Emite código compacto (bucles con índice dinámico) que deja:
      - constantes del motor y sesgos;
      - `acc` a `sesgo` en toda la página y `minx[y]=W`, `maxx[y]=0`;
      - el framebuffer (empaquetado o de 3 celdas) al color `blanco`;
      - `YMIN=H`, `YMAX=0` y el scissor en toda la página si `con_clip`.
    No inicializa parámetros de color/espesor: el lector los fija antes de
    cada pintada con `emitir_fijar_color_rt`.
    """
    _iniciar_constantes(b, L, color)
    for nombre in ('PK_V', 'PK_R', 'PK_G', 'PK_B', 'PK_REM', 'PK_CNT',
                   'PK_LT', 'PK_GE', 'PK_T0', 'PK_T1', 'PK_T2', 'PK_T3',
                   'PK_T4', 'PK_T5', 'PK_DST', 'PK_DIFF', 'PK_PROD',
                   'PK_ADJ', 'PK_FLAG', 'PK_TMP', 'RULE_FNZ', 'RULE_FEO',
                   'RULE_T0', 'CLIP_T0', 'CLIP_T1', 'FB_ROW_OFF',
                   'PAGE_ROW', 'BAND_Y', 'BAND_CNT', 'BAND_COUNT',
                   'BAND_T0', 'BAND_T1', 'BAND_T2', 'BAND_T3',
                   'BAND_FLAG', 'BAND_ANCLA', 'BAND_K', 'BAND_KOYP',
                   'BAND_KOY', 'BAND_FBT',
                   'TONE_ACT', 'TONE_T0', 'TONE_VAL',
                   'CLIP_GEN', 'CLIP_MODO', 'CLIP_HAY', 'CLIP_VIEJO'):
        b.clear(L.c(nombre))
    b.set(L.c('K_RGB_PACK'), (int(blanco[0]) << 16) |
          (int(blanco[1]) << 8) | int(blanco[2]))
    b.set(L.c('YMIN'), L.H)
    b.clear(L.c('YMAX'))
    if getattr(L, 'con_clip', False):
        b.clear(L.c('CLIP_X0'))
        b.clear(L.c('CLIP_Y0'))
        b.set(L.c('CLIP_X1'), L.W)
        b.set(L.c('CLIP_Y1'), getattr(L, 'fb_alto', L.H))

    # off = índice; cnt = contador de vueltas.
    def bucle(n, cuerpo):
        CNT = L.c('PK_CNT')
        b.set(CNT, n)
        b.clear(L.c('PK_T0'))
        b.while_(CNT, lambda: (cuerpo(), b.sub(CNT, 1),
                               _suma_const(b, L.c('PK_T0'), 1)))

    # acc a sesgo.
    bucle(L.H * (L.W + 1), lambda: idx_set(b, L, L.acc, L.c('PK_T0'),
                                            L.c('K_SESGO')))
    # minx a W y maxx a cero (ya está a cero, pero se asegura el reinicio).
    def fila():
        idx_set(b, L, L.minx, L.c('PK_T0'), L.c('K_W'))
        idx_set(b, L, L.maxx, L.c('PK_T0'), L.c('K_CERO'))
    bucle(L.H, fila)
    if L.con_fb and con_fb_limpio:
        if getattr(L, 'fb_pack', False):
            total_fb = (getattr(L, 'fb_ancho', L.W) *
                        getattr(L, 'fb_alto', L.H))
            bucle(total_fb, lambda: _fb_escribir(b, L, L.c('PK_T0'),
                                                L.c('K_RGB_PACK')))
        else:
            def canal():
                idx = L.c('PK_T1')
                _copia(b, idx, L.c('PK_T0'), L.c('CP_TMP'))
                _doble(b, L, idx)
                _suma(b, idx, L.c('PK_T0'), L.c('CP_TMP'))
                idx_set(b, L, L.fb, idx, L.c('SRC_R'))
                _suma_const(b, idx, 1)
                idx_set(b, L, L.fb, idx, L.c('SRC_G'))
                _suma_const(b, idx, 1)
                idx_set(b, L, L.fb, idx, L.c('SRC_B'))
            bucle(L.W * L.H, canal)


def emitir_fijar_color_rt(b, L, color_cells):
    """Fija `SRC_R/G/B` y el color empaquetado a partir de tres celdas."""
    r, g, bl = color_cells
    _copia(b, L.c('SRC_R'), r, L.c('CP_TMP'))
    _copia(b, L.c('SRC_G'), g, L.c('CP_TMP'))
    _copia(b, L.c('SRC_B'), bl, L.c('CP_TMP'))
    if getattr(L, 'fb_pack', False):
        _copia(b, L.c('PK_R'), r, L.c('CP_TMP'))
        _copia(b, L.c('PK_G'), g, L.c('CP_TMP'))
        _copia(b, L.c('PK_B'), bl, L.c('CP_TMP'))
        _empaquetar_rgb(b, L, L.c('K_RGB_PACK'))
        b.clear(L.c('PK_R'))
        b.clear(L.c('PK_G'))
        b.clear(L.c('PK_B'))


def emitir_pintar_dinamico(b, L, n_edges_cell, regla='nonzero',
                           color_cells=None):
    """Rellena los `n_edges_cell` aristas Q4.4 guardadas en `L.aristas`.

    Las aristas están ya desplazadas por `origen_x/origen_y` (esquema de
    `emitir_relleno`).  La regla puede ser una cadena o una celda de estado
    (0 = nonzero, distinto de 0 = even-odd).  Si `color_cells` se pasa, fija
    el color de relleno en runtime antes del barrido.
    """
    if color_cells is not None:
        emitir_fijar_color_rt(b, L, color_cells)
    b.set(L.c('YMIN'), L.H)
    b.clear(L.c('YMAX'))
    b.clear(L.c('EDGE_IDX'))
    _copia(b, L.c('EDGE_CONT'), n_edges_cell, L.c('CP_TMP'))

    def paso_arista():
        eidx = L.c('EDGE_IDX')
        idx = L.c('IDX2')
        for k, nombre in enumerate(('X0', 'Y0', 'X1', 'Y1')):
            _copia(b, idx, eidx, L.c('CP_TMP'))
            if k:
                _suma_const(b, idx, k)
            idx_get(b, L, L.aristas, idx, L.c(nombre))
        b.clear(L.c('SIG'))
        _cuerpo_arista(b, L)
        _suma_const(b, eidx, 4)
        b.sub(L.c('EDGE_CONT'), 1)

    b.while_(L.c('EDGE_CONT'), paso_arista)
    _barrido(b, L, regla, None)
    return L




# ---------------------------------------------------------------------------
# Relleno en streaming para el lector (arena de paso 2 y dimensiones runtime)
# ---------------------------------------------------------------------------

def _cam_copia(b, L, dst, src):
    """dst = src en la disposición del lienzo (celdas de estado)."""
    b.clear(L.c('CP_TMP'))
    _copia(b, dst, src, L.c('CP_TMP'))


def iniciar_constantes_rt(b, L, color, wcell, hcell):
    """Fija las constantes del motor con ancho/alto de página runtime.

    `wcell` y `hcell` son celdas con los píxeles de ancho y alto; los
    campos K_W, K_W1, K_WM1, K_W3, K_H y K_HMAX se derivan de ellas.
    """
    _iniciar_constantes(b, L, color)
    _cam_copia(b, L, L.c('K_W'), wcell)
    _cam_copia(b, L, L.c('K_H'), hcell)
    _cam_copia(b, L, L.c('K_W1'), wcell)
    _suma_const(b, L.c('K_W1'), 1)
    _cam_copia(b, L, L.c('K_WM1'), wcell)
    b.sub(L.c('K_WM1'), 1)
    _cam_copia(b, L, L.c('K_W3'), wcell)
    _suma(b, L.c('K_W3'), wcell, L.c('CP_TMP'))
    _suma(b, L.c('K_W3'), wcell, L.c('CP_TMP'))
    _cam_copia(b, L, L.c('K_HMAX'), hcell)
    b.sub(L.c('K_HMAX'), 1)
    for n in ('K_OX', 'K_OY', 'K_OYP', 'K_OXP'):
        b.clear(L.c(n))


def limpiar_acumulador_rt(b, L):
    """Deja el acumulador a sesgo, minx/maxx vacíos y YMIN/YMAX sin uso."""
    _cam_copia(b, L, L.c('CV_R'), L.c('K_H'))
    b.clear(L.c('ROW'))
    b.clear(L.c('ROW_ACC'))

    def fila():
        idx_set(b, L, L.minx, L.c('ROW'), L.c('K_W'))
        idx_set(b, L, L.maxx, L.c('ROW'), L.c('K_CERO'))
        _cam_copia(b, L, L.c('IDX'), L.c('ROW_ACC'))
        _cam_copia(b, L, L.c('CV_C'), L.c('K_W1'))

        def columna():
            idx_set(b, L, L.acc, L.c('IDX'), L.c('K_SESGO'))
            _suma_const(b, L.c('IDX'), 1)
            b.sub(L.c('CV_C'), 1)

        b.while_(L.c('CV_C'), columna)
        b.clear(L.c('CP_TMP'))
        _suma(b, L.c('ROW_ACC'), L.c('K_W1'), L.c('CP_TMP'))
        _suma_const(b, L.c('ROW'), 1)
        b.sub(L.c('CV_R'), 1)

    b.while_(L.c('CV_R'), fila)
    _cam_copia(b, L, L.c('YMIN'), L.c('K_H'))
    b.clear(L.c('YMAX'))


def reiniciar_extension_rt(b, L):
    """Prepara YMIN/YMAX para un camino nuevo sin tocar el acumulador."""
    _cam_copia(b, L, L.c('YMIN'), L.c('K_H'))
    b.clear(L.c('YMAX'))


def cargar_arista_rt(b, L, x0px, y0px, x1px, y1px):
    """Procesa una arista de píxeles enteros (coordenadas Q4.4 = 16*px)."""
    b.clear(L.c('SIG'))
    for nombre, src in (('X0', x0px), ('Y0', y0px),
                        ('X1', x1px), ('Y1', y1px)):
        dst = L.c(nombre)
        _cam_copia(b, L, dst, src)
        for _ in range(4):
            b.clear(L.c('T0'))
            b.clear(L.c('CP_TMP'))
            b.copy(dst, L.c('T0'), L.c('CP_TMP'))
            _suma(b, dst, L.c('T0'), L.c('CP_TMP'))
    _cuerpo_arista(b, L)


def extension_a_celdas(b, L, x0c, y0c, x1c, y1c):
    """Calcula la caja (en píxeles) de las aristas acumuladas en el lienzo.

    Lee minx/maxx de las filas YMIN..YMAX-1 y escribe x0,x1 (columnas) e
    y0,y1 (filas, extremo exclusivo) en las cuatro celdas indicadas.
    """
    _cam_copia(b, L, x0c, L.c('K_W'))
    b.clear(x1c)
    _cam_copia(b, L, y0c, L.c('K_H'))
    b.clear(y1c)
    _cam_copia(b, L, L.c('CV_R'), L.c('YMIN'))

    # Mientras CV_R < YMAX
    b.clear(L.c('SWEEP_REM'))
    _lt(b, L, L.c('CV_R'), L.c('YMAX'), L.c('CV_F0'))
    _cam_copia(b, L, L.c('SWEEP_REM'), L.c('CV_F0'))

    def vuelta():
        idx_get(b, L, L.minx, L.c('CV_R'), L.c('MINXV'))
        idx_get(b, L, L.maxx, L.c('CV_R'), L.c('MAXXV'))
        _lt(b, L, L.c('MINXV'), x0c, L.c('CV_F0'))

        def pon_x0():
            _cam_copia(b, L, x0c, L.c('MINXV'))

        b.if_(L.c('CV_F0'), pon_x0)
        _lt(b, L, L.c('MAXXV'), x1c, L.c('CV_F0'))
        _not(b, L, L.c('CV_F0'), L.c('CV_F1'))

        def pon_x1():
            _cam_copia(b, L, x1c, L.c('MAXXV'))
            _suma_const(b, x1c, 1)

        b.if_(L.c('CV_F1'), pon_x1)
        _lt(b, L, L.c('CV_R'), y0c, L.c('CV_F0'))

        def pon_y0():
            _cam_copia(b, L, y0c, L.c('CV_R'))

        b.if_(L.c('CV_F0'), pon_y0)
        _cam_copia(b, L, L.c('CV_F1'), L.c('CV_R'))
        _suma_const(b, L.c('CV_F1'), 1)
        _lt(b, L, y1c, L.c('CV_F1'), L.c('CV_F0'))

        def pon_y1():
            _cam_copia(b, L, y1c, L.c('CV_F1'))

        b.if_(L.c('CV_F0'), pon_y1)
        _suma_const(b, L.c('CV_R'), 1)
        b.clear(L.c('SWEEP_REM'))
        _lt(b, L, L.c('CV_R'), L.c('YMAX'), L.c('CV_F0'))
        _cam_copia(b, L, L.c('SWEEP_REM'), L.c('CV_F0'))

    b.while_(L.c('SWEEP_REM'), vuelta)

def barrer_a_canvas_rt(b, L, regla_cell, fb_log, valor_cell,
                       clip_x0, clip_y0, clip_x1, clip_y1):
    """Barre el acumulador y escribe en `fb_log` el valor de paleta `valor_cell`.

    Solo pinta píxeles con cobertura >= 8 (muestreo central) dentro del clip
    y si la celda del lienzo está vacía o ya es vectorial (valor >= 65); las
    celdas de texto (1..64) se conservan.
    """
    _cam_copia(b, L, L.c('CV_VAL'), valor_cell)

    def al_pixel(b_, L_):
        # clip X: x >= x0 y x < x1
        _lt(b_, L_, L_.c('SPIX'), clip_x0, L_.c('CV_F0'))
        _not(b_, L_, L_.c('CV_F0'), L_.c('CV_F1'))
        _lt(b_, L_, L_.c('SPIX'), clip_x1, L_.c('CV_F0'))
        b_.clear(L_.c('CV_F5'))
        b_.and_(L_.c('CV_F1'), L_.c('CV_F0'), L_.c('CV_F2'),
                L_.c('CV_F5'))
        _lt(b_, L_, L_.c('SROW'), clip_y0, L_.c('CV_F0'))
        _not(b_, L_, L_.c('CV_F0'), L_.c('CV_F1'))
        _lt(b_, L_, L_.c('SROW'), clip_y1, L_.c('CV_F0'))
        b_.clear(L_.c('CV_F5'))
        b_.and_(L_.c('CV_F1'), L_.c('CV_F0'), L_.c('CV_F3'),
                L_.c('CV_F5'))
        b_.clear(L_.c('CV_F5'))
        b_.and_(L_.c('CV_F2'), L_.c('CV_F3'), L_.c('CV_F4'),
                L_.c('CV_F5'))
        _aplicar_clip_indice(b_, L_, L_.c('COV_I'))
        _lt(b_, L_, L_.c('COVP'), L_.c('K_8'), L_.c('CV_F0'))
        _not(b_, L_, L_.c('CV_F0'), L_.c('CV_F1'))
        b_.clear(L_.c('CV_F5'))
        b_.and_(L_.c('CV_F4'), L_.c('CV_F1'), L_.c('CV_F2'),
                L_.c('CV_F5'))

        def pinta():
            import inflate
            b_.clear(L_.c('IDX_TMP'))
            inflate.leer_dinamico(b_, fb_log, L_.c('COV_I'),
                                  L_.c('CV_OLD'), L_.c('IDX_TMP'))
            _eq(b_, L_, L_.c('CV_OLD'), L_.c('K_CERO'), L_.c('CV_F0'))
            _lt(b_, L_, L_.c('CV_OLD'), L_.c('K_65'), L_.c('CV_F1'))
            _not(b_, L_, L_.c('CV_F1'), L_.c('CV_F2'))
            b_.clear(L_.c('CV_F5'))
            b_.or_(L_.c('CV_F0'), L_.c('CV_F2'), L_.c('CV_F3'),
                   L_.c('CV_F5'))

            def escribe():
                b_.clear(L_.c('IDX_TMP'))
                inflate.escribir_dinamico(b_, fb_log, L_.c('COV_I'),
                                          L_.c('CV_VAL'), L_.c('IDX_TMP'))
            b_.if_(L_.c('CV_F3'), escribe)

        b_.if_(L_.c('CV_F2'), pinta)

    _barrido(b, L, regla_cell, al_pixel)


def emitir_pintar_bandas(b, L, n_edges_cell, regla='nonzero',
                         color_cells=None, fila0_cell=None, fila1_cell=None):
    """Rellena por bandas de una fila (Lienzo H=1) los bordes en L.aristas.

    El acumulador, minx y maxx son de una sola fila; para cada fila de página
    `fila0..fila1` (inclusive) se reejecuta el cuerpo de aristas con el
    origen de fila actualizado (`K_OYP`, `K_HMAX`, `K_OY`) y se barre a FB
    con `FB_ROW_OFF = fila * W`.  El coste es O(filas * aristas) en el motor
    BF, pero mantiene diminutos los saltos canónicos del dialecto indexado.
    """
    if color_cells is not None:
        emitir_fijar_color_rt(b, L, color_cells)
    if fila0_cell is None or fila1_cell is None:
        raise ValueError('emitir_pintar_bandas necesita fila0 y fila1')
    Y = L.c('BAND_Y')
    CNT = L.c('BAND_COUNT')
    _copia(b, Y, fila0_cell, L.c('CP_TMP'))
    _copia(b, CNT, fila1_cell, L.c('CP_TMP'))
    _resta(b, CNT, fila0_cell, L.c('STMP'))
    _suma_const(b, CNT, 1)
    # FB_ROW_OFF inicial = fila0 * W.
    T0 = L.c('BAND_T0')
    _copia(b, T0, Y, L.c('CP_TMP'))
    b.clear(L.c('FB_ROW_OFF'))
    while_tmp = L.c('BAND_T1')
    b.clear(while_tmp)
    b.copy(T0, while_tmp, SCRATCH)

    def mul_fila():
        _suma_const(b, L.c('FB_ROW_OFF'), L.W)
        b.sub(while_tmp, 1)
    b.while_(while_tmp, mul_fila)
    b.clear(T0)

    def paso_banda():
        # PAGE_ROW y K_OYP/K_HMAX para esta fila de página.
        _copia(b, L.c('PAGE_ROW'), Y, L.c('CP_TMP'))
        _copia(b, L.c('K_OYP'), Y, L.c('CP_TMP'))
        _suma_const(b, L.c('K_OYP'), L.oyp)
        _copia(b, L.c('K_HMAX'), L.c('K_OYP'), L.c('CP_TMP'))
        # K_OY = K_OYP << 4
        b.clear(L.c('BAND_KOYP'))
        b.copy(L.c('K_OYP'), L.c('BAND_KOYP'), SCRATCH)
        indice.desplazar_izq_pow2(
            b, anchor=L.c('BAND_ANCLA'), shift=4, val=L.c('BAND_KOYP'),
            out=L.c('BAND_KOY'), kcell=L.c('BAND_K'), t1=L.c('BAND_T2'))
        _copia(b, L.c('K_OY'), L.c('BAND_KOY'), L.c('CP_TMP'))
        # YMIN/YMAX de la banda (fila local 0).
        b.clear(L.c('YMIN'))
        b.clear(L.c('YMAX'))
        b.clear(L.c('EDGE_IDX'))
        _copia(b, L.c('EDGE_CONT'), n_edges_cell, L.c('CP_TMP'))

        def paso_arista():
            _paso_arista_banda(b, L)
            _suma_const(b, L.c('EDGE_IDX'), 4)
            b.sub(L.c('EDGE_CONT'), 1)

        b.while_(L.c('EDGE_CONT'), paso_arista)
        _barrido(b, L, regla, None)
        _suma_const(b, Y, 1)
        _suma_const(b, L.c('FB_ROW_OFF'), L.W)
        b.sub(CNT, 1)

    b.while_(CNT, paso_banda)
    b.clear(Y)
    return L
