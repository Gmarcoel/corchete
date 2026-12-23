"""Decodificación, escalado y pintado de imágenes PDF en Brainfuck puro.

Prototipo de módulo del lector BF. General Brainfuck de ocho órdenes con
celdas de 64 bits sin signo usando `bfasm.BF` y el dialecto de acceso
indexado O(1) de `indice.py` (que `bf2c.py` baja a `tape[base+idx]`).

Modelo de datos
---------------
La imagen de entrada son muestras ya desempaquetadas, un byte por celda, en
la matriz `src` del lienzo, con la convención de `indice.py`: el byte `i`
ocupa la celda física `src_hi - i`. Para 8 bpc hay `W*H*C` bytes
(`C=1` gris/índice, `3` RGB, `4` CMYK); para `ImageMask` hay
`H*ceil(W/8)` bytes empaquetados MSB-first y con relleno por fila.

El destino es un framebuffer RGB de tres celdas por píxel, también con la
convención invertida de `indice.py`: el elemento `3*(y*FW+x)+c` ocupa la
celda `fb_hi - (3*(y*FW+x)+c)`. El programa no toca el framebuffer salvo
los píxeles que pinta la imagen.

API pública
-----------
  - `Imagen(...)`: parámetros de la imagen y de su colocación en página.
  - `Lienzo(img, base=64)`: disposición de cinta (corredor, escalares y
    matrices). `base` debe quedar por encima de cualquier otra estructura
    del programa (por ejemplo, del layout de `flate.emitir_flate`;
    `base_sobre_layout(flate.disposicion(0))` da una base segura).
  - `emitir_init(b, L, img)`: inicializa LUT estáticas de `/Decode`, paleta
    o máscara y construye las tablas de producto y redondeo que hagan falta.
  - `emitir_carga_stdin(b, L, img)`: lee `img.nbytes` bytes de stdin y los
    guarda en `src` (para pruebas y PDFs sin filtros).
  - `consumidor_flate(L)`: callback `(b, C)` para
    `flate.emitir_flate(b, consumir=..., buffer=False)`: cada byte
    descomprimido se escribe en `src` y avanza `CARG_IDX`.
  - `datos_ccitt(img, datos, params=None)`: atajo de referencia Python para
    `/Filter /CCITTFaxDecode` con `/DecodeParms` (delega en `ccitt.py`,
    completa `/Columns`/`/Rows` con `img.W`/`img.H` y devuelve `img.nbytes`
    bytes empaquetados 1 bpc MSB-first); ver también `imagen_stream.py`.
  - `emitir_pintado(b, L, img)`: decodifica, remuestrea (`nearest` o
    `box` separable con pesos Q8 normalizados a 256) y pinta con recorte a
    página y volteo X/Y.
  - `emitir_fondo(b, L, img, color)`: rellena el framebuffer de `color`.
  - `emitir_volcado_fb(b, L, img)`: saca el framebuffer RGB en orden lógico
    por stdout (útil para pruebas).
  - `emitir_imagen(b, L, img, cargar='stdin', fondo=None)`: atajo que
    encadena init, carga, fondo opcional y pintado.

Conexión con `/Im Do` en el lector
----------------------------------
El diccionario de imagen da `W, H, ColorSpace, BPC, Decode, ImageMask,
Mask/SMask, Interpolate` y la CTM/bounding box da `DX, DY, OW, OH`, el
recorte a página `FW, FH` y los volteos. Con esos datos se construye un
`Imagen`, se reserva su `Lienzo` y se emiten `emitir_init` y
`consumir_flate` en el sitio donde el parser llame a Flate; cuando llegue
`Do` se emite `emitir_pintado`. En este prototipo la geometría y las LUT se
fijan al generar el BF (el lector real las rellenaría en celdas de tabla a
partir del diccionario). El `ImageMask` pinta con `color_actual` las
muestras cuyo bit vale 0 (o 1 con `Decode [1 0]`).

Límites del prototipo
---------------------
  - Sólo 8 bpc para color y 1 bpc empaquetado para `ImageMask`; `Indexed`
    con paleta RGB ya expandida; `CMYK` con la fórmula entera
    `r = redondear((255-c)*(255-k)/255)`.
  - El escalado `box` exige `OW <= W` y `OH <= H`. Usa pesos enteros Q8
    normalizados a 256 por columna/fila (partición monótona redondeada), de
    modo que cada salida es `(suma + 128) >> 8`; no es el área exacto al
    bit pero preserva líneas finas y coincide con el promedio separable.
  - `ImageMask` sólo admite `nearest` en este prototipo.
  - `src` reside en cinta: imágenes de hasta unos cientos de miles de bytes
    caben en 4 M celdas junto a las tablas (300 KB de fuente y ~200 KB de
    LUT/tablas). Las imágenes enormes (varios GB descomprimidos) no caben:
    su diseño de streaming requiere un consumidor push que no almacene la
    imagen (ver README de la entrega). Las tablas de geometría `h_x/h_w` y
    `wy_a/wy_b/vfin` tienen O(W+OW) y O(H) celdas; generarlas como código
    estático sirve para pruebas y tamaños moderados, pero para decenas de
    miles de filas/columnas el lector debería rellenarlas en tiempo de
    ejecución.
  - `/Decode` por componente se materializa en LUT de 256 entradas; la
    paleta `Indexed` es RGB 0..255. `/SMask` y `/Mask` quedan pendientes.
  - JPEG baseline/DC-only no está implementado. Diseño pendiente: parser
    de marcadores SOI/SOF0/DHT/DQT/DRI/SOS/EOI con tablas Huffman de
    lookahead de 8 bits (256 entradas) y camino lento por maxcode[17],
    DC diferencial por componente y AC run-length/EOB/ZRL; para el
    prototipo DC-only basta recorrer los códigos AC con la tabla y
    descartar coeficientes salvo EOB (o quedarse sólo con el DC por MCU),
    reconstruir cada bloque como DC*q0/8 constante (1x1) y rellenar las
    filas MCU; límites: sin progresivo (SOF2), sin gestión de color ICC,
    croma por réplica y no bit-exacto frente a IDCT completa (±1 LSB);
    el muestreo de entrada de este módulo (un byte por muestra en `src`)
    encaja con la salida MCU DC-only tras ampliar bloques a píxeles.
"""

from bfasm import BF
import indice

TAPE = 1 << 22
MUL_W = 257
MUL_SIZE = MUL_W * 256
SHIFT_SIZE = 65536
DIV255_SIZE = 65536

NOMBRES_ESCALARES = (
    'CARG_IDX', 'MC0', 'MC1', 'W0', 'W1', 'W2', 'W3', 'W4', 'W5', 'W6',
    'W7', 'W8', 'W9', 'PX0', 'PX1', 'BSCR', 'RSCR', 'PSCR', 'CTMP',
    'IDX_A', 'IDX_B', 'RAW0', 'RAW1', 'RAW2', 'RAW3',
    'DEC0', 'DEC1', 'DEC2', 'DEC3', 'PR', 'PG', 'PB',
    'JI', 'JC', 'JCNT', 'KI', 'KC', 'KCNT', 'SYV', 'FYV', 'SXV', 'FXV',
    'ROWBASE3', 'FILA_BASE', 'COL3', 'FBIDX', 'MBYTE', 'MBIT', 'MCOND',
    'VAL0', 'VAL1', 'VAL2',
    'YCNT', 'SCNT', 'SIDX', 'HT', 'HNC', 'SUMR', 'SUMG', 'SUMB',
    'HX', 'HW', 'HR', 'HG', 'HB', 'PIDX', 'HIDX', 'VYA', 'VYB', 'VFIN',
    'OY', 'TIDX', 'TCNT', 'HV', 'AV', 'ROWVIS', 'RBASE', 'CVIS', 'C3',
    'PINTO', 'DEST', 'IDX0', 'IDX1', 'IDX2', 'IDX3',
    'LD_I', 'LD_V', 'LD_W', 'LD_O', 'LD_C1', 'LD_C2', 'LD_C3', 'YIDX',
)


def _clamp(v, lo, hi):
    """Limita v al intervalo [lo, hi]."""
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v


def _rnd_half_up(x):
    """Redondeo entero hacia arriba desde 0.5."""
    import math
    return int(math.floor(x + 0.5))


def decode8(v, dmin, dmax):
    """Mapea una muestra de 8 bpc con /Decode [dmin, dmax] a 0..255."""
    x = (dmin + (v / 255.0) * (dmax - dmin)) * 255.0
    return _clamp(_rnd_half_up(x), 0, 255)


def decode_index(v, dmin, dmax, hival):
    """Mapea una muestra de índice con /Decode al índice 0..hival."""
    x = dmin + (v / 255.0) * (dmax - dmin)
    return _clamp(_rnd_half_up(x), 0, hival)


def cmyk_a_rgb(c, m, y, k):
    """Convierte CMYK 0..255 a RGB con redondeo entero."""
    r = ((255 - c) * (255 - k) + 127) // 255
    g = ((255 - m) * (255 - k) + 127) // 255
    b = ((255 - y) * (255 - k) + 127) // 255
    return (r, g, b)


def paleta_desde_bytes(lookup, hival, base='rgb'):
    """Expande una cadena lookup de /Indexed a una lista de tuplas RGB.

    `lookup` es bytes (o lista de enteros); `hival` es el índice máximo;
    `base` es 'rgb' (3 bytes/entrada), 'gray' (1) o 'cmyk' (4).
    """
    n = hival + 1
    out = []
    for i in range(n):
        if base == 'rgb':
            out.append((lookup[3 * i], lookup[3 * i + 1], lookup[3 * i + 2]))
        elif base == 'gray':
            g = lookup[i]
            out.append((g, g, g))
        elif base == 'cmyk':
            c, m, y, k = lookup[4 * i:4 * i + 4]
            out.append(cmyk_a_rgb(c, m, y, k))
        else:
            raise ValueError('base de paleta no soportada: %r' % (base,))
    return out


class Imagen:
    """Parámetros de una imagen PDF y de su colocación en la página.

    `W, H` son las dimensiones en píxeles fuente; `espacio` es 'gray',
    'rgb', 'cmyk', 'indexed' o 'mask'. `OW, OH` es el tamaño de la rejilla
    de salida en píxeles de página (por defecto W, H) y `DX, DY` su esquina
    superior izquierda en el framebuffer `FW x FH`. `escala` es 'nearest' o
    'box'. `decode` sigue la especificación PDF: una lista de pares
    (min, max) por componente, o un par para `indexed`/`mask`. `paleta` es
    una lista de triples RGB (0..255) para `indexed`; `hival` su índice
    máximo (por defecto len(paleta)-1). `flip_x`/`flip_y` voltean la imagen
    dentro de su rectángulo. `color_actual` es el color de relleno para
    `mask`. `bpc` es 8 para color y 1 para `mask`.
    """

    def __init__(self, W, H, espacio, OW=None, OH=None, DX=0, DY=0,
                 FW=None, FH=None, escala='nearest', decode=None,
                 paleta=None, bpc=None, hival=None, flip_x=False,
                 flip_y=False, color_actual=(0, 0, 0)):
        assert W > 0 and H > 0
        assert espacio in ('gray', 'rgb', 'cmyk', 'indexed', 'mask')
        self.W = int(W)
        self.H = int(H)
        self.espacio = espacio
        self.OW = int(W if OW is None else OW)
        self.OH = int(H if OH is None else OH)
        assert self.OW > 0 and self.OH > 0
        self.DX = int(DX)
        self.DY = int(DY)
        self.FW = int(self.OW if FW is None else FW)
        self.FH = int(self.OH if FH is None else FH)
        assert self.FW > 0 and self.FH > 0
        assert escala in ('nearest', 'box')
        self.escala = escala
        self.flip_x = bool(flip_x)
        self.flip_y = bool(flip_y)
        self.color_actual = tuple(int(c) for c in color_actual)
        assert len(self.color_actual) == 3
        if espacio == 'mask':
            self.bpc = 1 if bpc is None else int(bpc)
            assert self.bpc == 1
            if self.escala != 'nearest':
                raise NotImplementedError('ImageMask solo admite nearest')
        else:
            self.bpc = 8 if bpc is None else int(bpc)
            assert self.bpc == 8
        if espacio == 'indexed':
            assert paleta is not None and len(paleta) > 0
            self.paleta = [tuple(int(c) for c in p) for p in paleta]
            assert len(self.paleta) <= 256
            self.hival = (len(self.paleta) - 1 if hival is None
                          else int(hival))
            assert 0 <= self.hival < len(self.paleta)
            if decode is None:
                decode = [(0.0, float((1 << self.bpc) - 1))]
            self.decode = [tuple(float(x) for x in p) for p in decode]
            assert len(self.decode) == 1
        elif espacio == 'mask':
            self.paleta = None
            self.hival = 1
            if decode is None:
                decode = [(0.0, 1.0)]
            self.decode = [tuple(float(x) for x in p) for p in decode]
            assert len(self.decode) == 1
            d0, d1 = self.decode[0]
            self.invertir_mascara = (d0 > d1)
        else:
            self.paleta = None
            self.hival = 0
            ncomp = {'gray': 1, 'rgb': 3, 'cmyk': 4}[espacio]
            if decode is None:
                decode = [(0.0, 1.0)] * ncomp
            self.decode = [tuple(float(x) for x in p) for p in decode]
            assert len(self.decode) == ncomp
        if self.escala == 'box':
            if self.OW > self.W or self.OH > self.H:
                raise ValueError('box exige OW <= W y OH <= H')

    @property
    def ncomp(self):
        """Número de componentes de muestra (1 para máscara/índice/gris)."""
        if self.espacio in ('gray', 'indexed', 'mask'):
            return 1
        if self.espacio == 'rgb':
            return 3
        return 4

    @property
    def row_bytes(self):
        """Bytes por fila en la fuente empaquetada o desempaquetada."""
        if self.espacio == 'mask':
            return (self.W + 7) // 8
        return self.W * self.ncomp

    @property
    def nbytes(self):
        """Número total de bytes de la imagen fuente en `src`."""
        return self.H * self.row_bytes

    def visible_nearest(self):
        """Listas de columnas y filas visibles para nearest.

        Devuelve `(cols, rows)` con tuplas para cada columna/fila visible:
        para color `(s, sx, fx)` / `(oy, sy, fy)`; para máscara
        `(s, byte_col, bit_pos, fx)`. Sólo se incluyen las celdas cuya
        posición de destino cae dentro del framebuffer.
        """
        cols = []
        rows = []
        for s in range(self.OW):
            fx = self.DX + (self.OW - 1 - s if self.flip_x else s)
            if not (0 <= fx < self.FW):
                continue
            sx = ((2 * s + 1) * self.W) // (2 * self.OW)
            sx = _clamp(sx, 0, self.W - 1)
            if self.espacio == 'mask':
                cols.append((s, sx >> 3, sx & 7, fx))
            else:
                cols.append((s, sx, fx))
        for oy in range(self.OH):
            fy = self.DY + (self.OH - 1 - oy if self.flip_y else oy)
            if not (0 <= fy < self.FH):
                continue
            sy = ((2 * oy + 1) * self.H) // (2 * self.OH)
            sy = _clamp(sy, 0, self.H - 1)
            rows.append((oy, sy, fy))
        return cols, rows


def _G(x, out_n, src_n):
    """Frontera global Q8 de nearest-box: round(x*out_n*256/src_n)."""
    return (2 * x * out_n * 256 + src_n) // (2 * src_n)


def geometria_box(img):
    """Calcula las tablas de pesos y visibilidad del remuestreo box.

    Devuelve un diccionario con `h_ini`, `h_n`, `h_x`, `h_w` (partición
    horizontal normalizada a 256 por columna), `wy_a`, `wy_b`, `vfin`
    (pesos y fin de fila de salida por fila fuente), `col3`, `visx`,
    `fbase`, `visy` (destino y visibilidad) y `T` (longitud de la tabla
    plana horizontal). Las sumas de pesos de cada columna/fila de salida
    valen exactamente 256.
    """
    W, H, OW, OH = img.W, img.H, img.OW, img.OH
    cols = [[] for _ in range(OW)]
    for x in range(W):
        a = _G(x, OW, W)
        b = _G(x + 1, OW, W)
        s0 = a // 256
        s1 = (b - 1) // 256
        for s in range(s0, s1 + 1):
            lo = max(a, s * 256)
            hi = min(b, (s + 1) * 256)
            w = hi - lo
            if w > 0:
                cols[s].append((x, w))
    h_ini = []
    h_n = []
    h_x = []
    h_w = []
    for s in range(OW):
        assert cols[s], (s, cols[s])
        assert sum(w for _, w in cols[s]) == 256, (s, cols[s])
        h_ini.append(len(h_x))
        h_n.append(len(cols[s]))
        for x, w in cols[s]:
            h_x.append(x)
            h_w.append(w)
    T = len(h_x)
    wy_a = []
    wy_b = []
    vfin = []
    oy = 0
    used = 0
    for y in range(H):
        a = _G(y, OH, H)
        b = _G(y + 1, OH, H)
        cap = 256 - used
        if b - a <= cap:
            wa = b - a
            wb = 0
            used += wa
            fin = 1 if used == 256 else 0
            if fin:
                oy += 1
                used = 0
        else:
            wa = cap
            wb = (b - a) - cap
            fin = 1
            used = wb
            oy += 1
        wy_a.append(wa)
        wy_b.append(wb)
        vfin.append(fin)
    assert oy == OH and used == 0, (oy, used, OH)
    col3 = []
    visx = []
    for s in range(OW):
        fx = img.DX + (OW - 1 - s if img.flip_x else s)
        if 0 <= fx < img.FW:
            visx.append(1)
            col3.append(3 * fx)
        else:
            visx.append(0)
            col3.append(0)
    fbase = []
    visy = []
    for o in range(OH):
        fy = img.DY + (OH - 1 - o if img.flip_y else o)
        if 0 <= fy < img.FH:
            visy.append(1)
            fbase.append(3 * fy * img.FW)
        else:
            visy.append(0)
            fbase.append(0)
    return {
        'h_ini': h_ini, 'h_n': h_n, 'h_x': h_x, 'h_w': h_w, 'T': T,
        'wy_a': wy_a, 'wy_b': wy_b, 'vfin': vfin,
        'col3': col3, 'visx': visx, 'fbase': fbase, 'visy': visy,
    }


class Lienzo:
    """Disposición de cinta del módulo de imágenes.

    `base` es la dirección del corredor de índice (las celdas 0 y 1 quedan
    reservadas por `bfasm`; `base` debe ser >= 8 y quedar por encima de
    cualquier otra estructura del programa, p. ej. del layout de Flate).
    """

    def __init__(self, img, base=64):
        assert isinstance(img, Imagen)
        assert base >= 8
        self.img = img
        self.corredor = base
        self._escalares = {n: base + 4 + i
                           for i, n in enumerate(NOMBRES_ESCALARES)}
        self._escalares['COR_TMP'] = base + 1
        ocupado = base + 4 + len(NOMBRES_ESCALARES)
        self.base = {}
        self.tam = {}
        self.vis = None
        self.geo = None

        def arr(nombre, tam):
            nonlocal ocupado
            if tam <= 0:
                tam = 1
            self.tam[nombre] = tam
            self.base[nombre] = ocupado + tam - 1
            ocupado += tam

        ncomp = img.ncomp
        arr('src', img.nbytes)
        for c in range(ncomp if img.espacio != 'mask' else 0):
            arr('lut%d' % c, 256)
        if img.espacio == 'indexed':
            arr('pal0', 256)
            arr('pal1', 256)
            arr('pal2', 256)
        if img.espacio == 'mask':
            arr('bit', 2048)
        if img.escala == 'nearest':
            cols, rows = img.visible_nearest()
            self.vis = (cols, rows)
            if img.espacio == 'mask':
                arr('mcol', len(cols))
                arr('mpos', len(cols))
            else:
                arr('sx', len(cols))
            arr('fx', len(cols))
            arr('sy', len(rows))
            arr('fy', len(rows))
        else:
            geo = geometria_box(img)
            self.geo = geo
            arr('h_ini', img.OW)
            arr('h_n', img.OW)
            arr('h_x', geo['T'])
            arr('h_w', geo['T'])
            arr('wy_a', img.H)
            arr('wy_b', img.H)
            arr('vfin', img.H)
            arr('col3', img.OW)
            arr('visx', img.OW)
            arr('fbase', img.OH)
            arr('visy', img.OH)
            arr('hrow', 3 * img.OW)
            arr('acc', 3 * img.OW)
        arr('fb', 3 * img.FW * img.FH)
        necesita_mul = img.escala == 'box' or img.espacio == 'cmyk'
        necesita_shift = img.escala == 'box'
        necesita_div = img.espacio == 'cmyk'
        if necesita_mul:
            arr('mul', MUL_SIZE)
        if necesita_shift:
            arr('shift', SHIFT_SIZE)
        if necesita_div:
            arr('div255', DIV255_SIZE)
        self.fin_cinta = ocupado
        if ocupado > TAPE:
            raise ValueError('el lienzo no cabe en la cinta: %d celdas'
                             % ocupado)
        assert base + 4 + len(NOMBRES_ESCALARES) <= ocupado

    def c(self, nombre):
        """Dirección física de una celda escalar nombrada."""
        return self._escalares[nombre]


def _sumar(b, L, dst, src):
    """dst += src conservando src; BSCR debe valer 0."""
    assert dst != src
    b.copy(src, dst, L.c('BSCR'))


def _copiar(b, L, dst, src):
    """dst = src conservando src."""
    assert dst != src
    b.clear(dst)
    _sumar(b, L, dst, src)


def _sumar_const(b, dst, n):
    """dst += n (n debe ser pequeño, <= 2000)."""
    if n:
        b.add(dst, n)


def _restar_var(b, L, dst, src):
    """dst -= src conservando src mediante un bucle lineal local."""
    t = L.c('RSCR')
    b.clear(t)
    _sumar(b, L, t, src)
    b.at(t)
    b.emit('[')
    b.emit('-')
    b.at(dst)
    b.emit('-')
    b.at(t)
    b.emit(']')


def _loop_escala(b, ctrl, dst, k):
    """Suma k*dst += k*ctrl ctrl veces y deja ctrl a cero."""
    assert ctrl != dst
    b.at(ctrl)
    b.emit('[')
    b.emit('-')
    b.at(dst)
    b.emit('+' * k)
    b.at(ctrl)
    b.emit(']')


def _mul_const_add(b, L, dst, src, k):
    """dst += src * k para cualquier constante k >= 0, conservando src."""
    if k == 0:
        return
    if k == 1:
        _sumar(b, L, dst, src)
        return
    c0 = L.c('MC0')
    c1 = L.c('MC1')
    b.clear(c0)
    b.clear(c1)
    for ch in str(k):
        d = int(ch)
        b.clear(c1)
        _sumar(b, L, c1, c0)
        b.clear(c0)
        _loop_escala(b, c1, c0, 10)
        for _ in range(d):
            _sumar(b, L, c0, src)
    _sumar(b, L, dst, c0)
    b.clear(c0)
    b.clear(c1)


def _poner_local(b, L, addr, val):
    """addr = val usando PSCR (cercano a los escalares) como temporal."""
    t = L.c('PSCR')
    b.clear(addr)
    if val <= 20:
        if val:
            b.add(addr, val)
        return
    digs = str(val)
    b.add(addr, int(digs[0]))
    for ch in digs[1:]:
        d = int(ch)
        b.at(addr)
        b.emit('[')
        b.emit('-')
        b.at(t)
        b.emit('+' * 10)
        b.at(addr)
        b.emit(']')
        b.at(t)
        b.emit('[')
        b.emit('-')
        b.at(addr)
        b.emit('+')
        b.at(t)
        b.emit(']')
        b.at(addr)
        if d:
            b.emit('+' * d)


def _repetir(b, L, counter, n, body):
    """Repite body n veces con counter como contador descendente."""
    _poner_local(b, L, counter, n)

    def vuelta():
        body()
        b.sub(counter, 1)

    b.while_(counter, vuelta)


def _leer_idx(b, L, nombre, idx, out):
    """out = matriz[nombre][idx] en el dialecto de corredor izquierdo."""
    indice.leer_idx(b, corredor=L.corredor, base=L.base[nombre], idx=idx,
                    out=out, tmp=L.c('COR_TMP'))


def _escribir_idx(b, L, nombre, idx, val):
    """matriz[nombre][idx] = val en el dialecto de corredor izquierdo."""
    indice.escribir_idx(b, corredor=L.corredor, base=L.base[nombre],
                        idx=idx, val=val, tmp=L.c('COR_TMP'))


def _init_array(b, L, nombre, valores):
    """Inicializa una matriz estática con BF directo en orden descendente."""
    base = L.base[nombre]
    assert len(valores) <= L.tam[nombre]
    partes = []
    for i, v in enumerate(valores):
        v = int(v)
        assert v >= 0
        partes.append('[-]')
        if v:
            partes.append('+' * v)
        if i + 1 < len(valores):
            partes.append('<')
    if partes:
        b.at(base)
        b.raw(''.join(partes))


def _tabla_decode(img):
    """LUTs de /Decode para cada componente (o del índice si es Indexed)."""
    if img.espacio == 'indexed':
        dmin, dmax = img.decode[0]
        return [[decode_index(v, dmin, dmax, img.hival)
                 for v in range(256)]]
    if img.espacio == 'mask':
        return []
    return [[decode8(v, dmin, dmax) for v in range(256)]
            for dmin, dmax in img.decode]


def _construir_mul(b, L):
    """Rellena mul[w*256+v] = w*v para w=0..256 y v=0..255 en runtime."""
    idx = L.c('W0')
    val = L.c('W1')
    w = L.c('W2')
    out = L.c('W4')
    inc = L.c('W5')
    b.clear(idx)
    b.clear(val)
    b.clear(w)

    def cuerpo_celda():
        _escribir_idx(b, L, 'mul', idx, val)
        b.add(idx, 1)
        _sumar(b, L, val, w)

    def cuerpo_fila():
        b.clear(val)
        _repetir(b, L, inc, 256, cuerpo_celda)
        b.add(w, 1)

    _repetir(b, L, out, MUL_W, cuerpo_fila)


def _construir_shift(b, L):
    """Rellena shift[x] = x >> 8 para x=0..65535 en runtime."""
    idx = L.c('W0')
    q = L.c('W1')
    out = L.c('W2')
    inc = L.c('W3')

    def cuerpo_celda():
        _escribir_idx(b, L, 'shift', idx, q)
        b.add(idx, 1)

    def cuerpo_fila():
        _repetir(b, L, inc, 256, cuerpo_celda)
        b.add(q, 1)

    b.clear(idx)
    b.clear(q)
    _repetir(b, L, out, 256, cuerpo_fila)


def _construir_div255(b, L):
    """Rellena div255[x] = (x+127)//255 para x=0..65025 en runtime."""
    idx = L.c('W0')
    q = L.c('W1')
    cnt = L.c('W2')
    inc = L.c('W3')

    def celda():
        _escribir_idx(b, L, 'div255', idx, q)
        b.add(idx, 1)

    b.clear(idx)
    b.clear(q)
    _repetir(b, L, cnt, 128, celda)
    _poner_local(b, L, q, 1)

    def fila():
        _repetir(b, L, cnt, 255, celda)
        b.add(q, 1)

    _repetir(b, L, inc, 255, fila)


def emitir_init(b, L, img):
    """Inicializa LUT estáticas y construye las tablas grandes en runtime."""
    for nombre in ('CARG_IDX',):
        b.clear(L.c(nombre))
    for c, lut in enumerate(_tabla_decode(img)):
        _init_array(b, L, 'lut%d' % c, lut)
    if img.espacio == 'indexed':
        pal = list(img.paleta)
        while len(pal) < 256:
            pal.append((0, 0, 0))
        _init_array(b, L, 'pal0', [p[0] for p in pal])
        _init_array(b, L, 'pal1', [p[1] for p in pal])
        _init_array(b, L, 'pal2', [p[2] for p in pal])
    if img.espacio == 'mask':
        bits = []
        for by in range(256):
            for k in range(8):
                bits.append((by >> (7 - k)) & 1)
        _init_array(b, L, 'bit', bits)
    if img.escala == 'box' or img.espacio == 'cmyk':
        _construir_mul(b, L)
    if img.escala == 'box':
        _construir_shift(b, L)
    if img.espacio == 'cmyk':
        _construir_div255(b, L)
    if img.escala == 'nearest':
        cols, rows = L.vis
        if img.espacio == 'mask':
            _init_array(b, L, 'mcol', [c[1] for c in cols])
            _init_array(b, L, 'mpos', [c[2] for c in cols])
            _init_array(b, L, 'fx', [c[3] for c in cols])
        else:
            _init_array(b, L, 'sx', [c[1] for c in cols])
            _init_array(b, L, 'fx', [c[2] for c in cols])
        _init_array(b, L, 'sy', [r[1] for r in rows])
        _init_array(b, L, 'fy', [r[2] for r in rows])
    else:
        geo = L.geo
        _init_array(b, L, 'h_ini', geo['h_ini'])
        _init_array(b, L, 'h_n', geo['h_n'])
        _init_array(b, L, 'h_x', geo['h_x'])
        _init_array(b, L, 'h_w', geo['h_w'])
        _init_array(b, L, 'wy_a', geo['wy_a'])
        _init_array(b, L, 'wy_b', geo['wy_b'])
        _init_array(b, L, 'vfin', geo['vfin'])
        _init_array(b, L, 'col3', geo['col3'])
        _init_array(b, L, 'visx', geo['visx'])
        _init_array(b, L, 'fbase', geo['fbase'])
        _init_array(b, L, 'visy', geo['visy'])
    for nombre in NOMBRES_ESCALARES:
        if nombre != 'CARG_IDX':
            b.clear(L.c(nombre))


def emitir_carga_stdin(b, L, img):
    """Lee img.nbytes bytes de stdin y los deja en la matriz src."""
    idx = L.c('CARG_IDX')
    byt = L.c('W0')
    cnt = L.c('W1')
    b.clear(idx)

    def paso():
        b.read_into(byt)
        _escribir_idx(b, L, 'src', idx, byt)
        b.add(idx, 1)

    _repetir(b, L, cnt, img.nbytes, paso)
    b.clear(idx)
    b.clear(byt)
    b.clear(cnt)


def base_sobre_layout(layout):
    """Base segura para `Lienzo` por encima de un layout de `flate.py`."""
    vals = [v for v in layout.values()
            if isinstance(v, int) and not isinstance(v, bool)]
    return (max(vals) if vals else 0) + 16


def consumidor_flate(L):
    """Devuelve el callback de consumidor para `flate.emitir_flate`.

    El callback escribe `C['BYTE']` en `src[CARG_IDX]` y avanza
    `CARG_IDX`. Requiere que `emitir_init` se haya emitido antes y que la
    disposición de cinta de este `Lienzo` no se solape con la de Flate.
    """
    def consumir(b, C):
        idx = L.c('CARG_IDX')
        _escribir_idx(b, L, 'src', idx, C['BYTE'])
        b.add(idx, 1)
    return consumir


def datos_ccitt(img, datos, params=None):
    """Decodifica un stream CCITTFaxDecode listo para la matriz `src`.

    `params` es el `/DecodeParms` de la imagen (dict con claves con o sin
    `/`; si faltan `/Columns` o `/Rows` se usan `img.W` e `img.H`).  El
    resultado tiene `img.nbytes` bytes empaquetados MSB-first (1 bpc) y el
    sentido `/BlackIs1` que indique `/DecodeParms`; lanza ValueError si el
    número de filas/bytes no coincide con la imagen.
    """
    import ccitt
    p = ccitt.normalizar_parametros(params)
    p.setdefault('columns', img.W)
    p.setdefault('rows', img.H)
    res = ccitt.decodificar(datos, **p)
    if res.filas != img.H or len(res.datos) != img.nbytes:
        raise ValueError('CCITT: %d filas/%d bytes no coinciden con la '
                         'imagen %dx%d (%d bytes)'
                         % (res.filas, len(res.datos), img.W, img.H,
                            img.nbytes))
    return res.datos


def emitir_fondo(b, L, img, color=(255, 255, 255)):
    """Rellena todo el framebuffer RGB con `color`."""
    idx = L.c('W0')
    cnt = L.c('W1')
    vals = (L.c('W2'), L.c('W3'), L.c('W4'))
    total = img.FW * img.FH
    b.clear(idx)
    for c in range(3):
        _poner_local(b, L, vals[c], color[c])

    def paso():
        _escribir_idx(b, L, 'fb', idx, vals[0])
        b.add(idx, 1)
        _escribir_idx(b, L, 'fb', idx, vals[1])
        b.add(idx, 1)
        _escribir_idx(b, L, 'fb', idx, vals[2])
        b.add(idx, 1)

    _repetir(b, L, cnt, total, paso)
    b.clear(idx)
    b.clear(cnt)
    for v in vals:
        b.clear(v)


def _decodificar_pixel(b, L, img, pidx):
    """Lee y decodifica el píxel del índice base `pidx` a PR, PG, PB."""
    ncomp = img.ncomp
    idx2 = L.c('W5')
    for c in range(ncomp):
        _copiar(b, L, idx2, pidx)
        if c:
            _sumar_const(b, idx2, c)
        _leer_idx(b, L, 'src', idx2, L.c('RAW%d' % c))
        _leer_idx(b, L, 'lut%d' % c, L.c('RAW%d' % c), L.c('DEC%d' % c))
    pr = L.c('PR')
    pg = L.c('PG')
    pb = L.c('PB')
    if img.espacio == 'gray':
        _copiar(b, L, pr, L.c('DEC0'))
        _copiar(b, L, pg, L.c('DEC0'))
        _copiar(b, L, pb, L.c('DEC0'))
    elif img.espacio == 'rgb':
        _copiar(b, L, pr, L.c('DEC0'))
        _copiar(b, L, pg, L.c('DEC1'))
        _copiar(b, L, pb, L.c('DEC2'))
    elif img.espacio == 'indexed':
        _leer_idx(b, L, 'pal0', L.c('DEC0'), pr)
        _leer_idx(b, L, 'pal1', L.c('DEC0'), pg)
        _leer_idx(b, L, 'pal2', L.c('DEC0'), pb)
    elif img.espacio == 'cmyk':
        K = L.c('W1')
        b.clear(K)
        b.add(K, 255)
        _restar_var(b, L, K, L.c('DEC3'))
        for comp, out in ((L.c('DEC0'), pr), (L.c('DEC1'), pg),
                          (L.c('DEC2'), pb)):
            A = L.c('W2')
            IDX = L.c('W3')
            PROD = L.c('W4')
            b.clear(A)
            b.add(A, 255)
            _restar_var(b, L, A, comp)
            b.clear(IDX)
            _mul_const_add(b, L, IDX, A, 256)
            _sumar(b, L, IDX, K)
            _leer_idx(b, L, 'mul', IDX, PROD)
            _leer_idx(b, L, 'div255', PROD, out)
    else:
        raise AssertionError('píxel de color inesperado')


def _peso_acc(b, L, dst, valor, peso):
    """dst += valor * peso usando la tabla mul[w*256+v] (w<=256)."""
    idx = L.c('PX0')
    prod = L.c('PX1')
    b.clear(idx)
    _mul_const_add(b, L, idx, peso, 256)
    _sumar(b, L, idx, valor)
    _leer_idx(b, L, 'mul', idx, prod)
    _sumar(b, L, dst, prod)


def _redondear256(b, L, sumcell, out):
    """out = shift[sumcell + 128] = redondeo (sumcell/256)."""
    tmp = L.c('W8')
    _copiar(b, L, tmp, sumcell)
    b.add(tmp, 128)
    _leer_idx(b, L, 'shift', tmp, out)


def _escribir_fb_triple(b, L, idxbase, vals):
    """Escribe vals=(r,g,b) en fb[idxbase + c] para c=0,1,2."""
    idx = L.c('DEST')
    _copiar(b, L, idx, idxbase)
    for c in range(3):
        _escribir_idx(b, L, 'fb', idx, vals[c])
        if c < 2:
            b.add(idx, 1)


def _emitir_nearest(b, L, img):
    """Emite el bucle de pintado nearest con tablas ya inicializadas."""
    cols, rows = L.vis
    ncol = len(cols)
    nrow = len(rows)
    if ncol == 0 or nrow == 0:
        return
    ji = L.c('JI')
    jc = L.c('JCNT')
    ki = L.c('KI')
    kcnt = L.c('KCNT')
    sy = L.c('SYV')
    fy = L.c('FYV')
    sx = L.c('SXV')
    fx = L.c('FXV')
    fila = L.c('FILA_BASE')
    rowbase = L.c('ROWBASE3')
    col3 = L.c('COL3')
    fbidx = L.c('FBIDX')
    if img.espacio == 'mask':
        _poner_local(b, L, L.c('VAL0'), img.color_actual[0])
        _poner_local(b, L, L.c('VAL1'), img.color_actual[1])
        _poner_local(b, L, L.c('VAL2'), img.color_actual[2])
    b.clear(ji)

    def cuerpo_col():
        if img.espacio == 'mask':
            mbyte_col = L.c('W0')
            mbit_pos = L.c('W1')
            _leer_idx(b, L, 'mcol', ki, mbyte_col)
            _leer_idx(b, L, 'mpos', ki, mbit_pos)
            _leer_idx(b, L, 'fx', ki, fx)
            idxb = L.c('PIDX')
            _copiar(b, L, idxb, fila)
            _sumar(b, L, idxb, mbyte_col)
            _leer_idx(b, L, 'src', idxb, L.c('MBYTE'))
            bidx = L.c('W2')
            b.clear(bidx)
            _mul_const_add(b, L, bidx, L.c('MBYTE'), 8)
            _sumar(b, L, bidx, mbit_pos)
            _leer_idx(b, L, 'bit', bidx, L.c('MBIT'))
        else:
            _leer_idx(b, L, 'sx', ki, sx)
            _leer_idx(b, L, 'fx', ki, fx)
            idxb = L.c('PIDX')
            _copiar(b, L, idxb, fila)
            _mul_const_add(b, L, idxb, sx, img.ncomp)
            _decodificar_pixel(b, L, img, idxb)
        b.clear(col3)
        _mul_const_add(b, L, col3, fx, 3)
        b.clear(fbidx)
        _sumar(b, L, fbidx, rowbase)
        _sumar(b, L, fbidx, col3)
        if img.espacio == 'mask':
            cond = L.c('MBIT')
            pintar = lambda: _escribir_fb_triple(
                b, L, fbidx, [L.c('VAL0'), L.c('VAL1'), L.c('VAL2')])
            if img.invertir_mascara:
                b.if_(cond, pintar)
            else:
                z = L.c('CTMP')
                _poner_local(b, L, z, 1)
                _restar_var(b, L, z, cond)
                b.if_(z, pintar)
        else:
            _escribir_fb_triple(b, L, fbidx,
                                [L.c('PR'), L.c('PG'), L.c('PB')])
        b.add(ki, 1)

    def cuerpo_fila():
        _leer_idx(b, L, 'sy', ji, sy)
        _leer_idx(b, L, 'fy', ji, fy)
        b.clear(fila)
        _mul_const_add(b, L, fila, sy, img.row_bytes)
        b.clear(rowbase)
        _mul_const_add(b, L, rowbase, fy, 3 * img.FW)
        b.clear(ki)
        _repetir(b, L, kcnt, ncol, cuerpo_col)
        b.add(ji, 1)

    _repetir(b, L, jc, nrow, cuerpo_fila)
    b.clear(ji)
    b.clear(ki)


def _emitir_box(b, L, img):
    """Emite el bucle de pintado box separable en streaming por filas."""
    W, H, OW, OH = img.W, img.H, img.OW, img.OH
    ncomp = img.ncomp
    fila = L.c('FILA_BASE')
    ycnt = L.c('YCNT')
    scnt = L.c('SCNT')
    sidx = L.c('SIDX')
    ht = L.c('HT')
    hnc = L.c('HNC')
    hx = L.c('HX')
    hw = L.c('HW')
    pidx = L.c('PIDX')
    hidx = L.c('HIDX')
    sumr = L.c('SUMR')
    sumg = L.c('SUMG')
    sumb = L.c('SUMB')
    hr = L.c('HR')
    hg = L.c('HG')
    hb = L.c('HB')
    vya = L.c('VYA')
    vyb = L.c('VYB')
    vfin = L.c('VFIN')
    oy = L.c('OY')
    tidx = L.c('TIDX')
    tcnt = L.c('TCNT')
    hv = L.c('HV')
    av = L.c('AV')
    rowvis = L.c('ROWVIS')
    rbase = L.c('RBASE')
    cvis = L.c('CVIS')
    c3 = L.c('C3')
    pinto = L.c('PINTO')
    outvals = [L.c('W3'), L.c('W4'), L.c('W5')]
    b.clear(fila)
    b.clear(oy)
    b.clear(L.c('YIDX'))

    def paso_entrada():
        _leer_idx(b, L, 'h_x', ht, hx)
        _leer_idx(b, L, 'h_w', ht, hw)
        b.clear(pidx)
        _mul_const_add(b, L, pidx, hx, ncomp)
        _sumar(b, L, pidx, fila)
        _decodificar_pixel(b, L, img, pidx)
        _peso_acc(b, L, sumr, L.c('PR'), hw)
        _peso_acc(b, L, sumg, L.c('PG'), hw)
        _peso_acc(b, L, sumb, L.c('PB'), hw)
        b.add(ht, 1)

    def paso_columna_h():
        _leer_idx(b, L, 'h_ini', sidx, ht)
        _leer_idx(b, L, 'h_n', sidx, hnc)
        b.clear(sumr)
        b.clear(sumg)
        b.clear(sumb)
        b.while_(hnc, lambda: (paso_entrada(), b.sub(hnc, 1)))
        _redondear256(b, L, sumr, hr)
        _redondear256(b, L, sumg, hg)
        _redondear256(b, L, sumb, hb)
        b.clear(hidx)
        _mul_const_add(b, L, hidx, sidx, 3)
        _escribir_idx(b, L, 'hrow', hidx, hr)
        b.add(hidx, 1)
        _escribir_idx(b, L, 'hrow', hidx, hg)
        b.add(hidx, 1)
        _escribir_idx(b, L, 'hrow', hidx, hb)
        b.add(sidx, 1)

    def hrow_completo():
        b.clear(sidx)
        _repetir(b, L, scnt, OW, paso_columna_h)

    def paso_distribuir():
        _leer_idx(b, L, 'hrow', tidx, hv)
        _leer_idx(b, L, 'acc', tidx, av)
        _peso_acc(b, L, av, hv, vya)
        _escribir_idx(b, L, 'acc', tidx, av)
        b.add(tidx, 1)

    def distribuir():
        b.clear(tidx)
        _repetir(b, L, tcnt, 3 * OW, paso_distribuir)

    def finalizar_columna():
        _leer_idx(b, L, 'visx', sidx, cvis)
        _leer_idx(b, L, 'col3', sidx, c3)
        idxslot = L.c('W2')
        b.clear(idxslot)
        _mul_const_add(b, L, idxslot, sidx, 3)
        for c in range(3):
            _leer_idx(b, L, 'acc', idxslot, av)
            _redondear256(b, L, av, outvals[c])
            _leer_idx(b, L, 'hrow', idxslot, hv)
            newv = L.c('W6')
            b.clear(newv)
            _peso_acc(b, L, newv, hv, vyb)
            _escribir_idx(b, L, 'acc', idxslot, newv)
            if c < 2:
                b.add(idxslot, 1)
        idxp = L.c('W7')
        b.clear(idxp)
        _mul_const_add(b, L, idxp, rowvis, 256)
        _sumar(b, L, idxp, cvis)
        _leer_idx(b, L, 'mul', idxp, pinto)
        dest = L.c('FBIDX')
        b.clear(dest)
        _sumar(b, L, dest, rbase)
        _sumar(b, L, dest, c3)
        b.if_(pinto, lambda: _escribir_fb_triple(b, L, dest, outvals))
        b.add(sidx, 1)

    def finalizar_fila():
        _leer_idx(b, L, 'visy', oy, rowvis)
        _leer_idx(b, L, 'fbase', oy, rbase)
        b.clear(sidx)
        _repetir(b, L, scnt, OW, finalizar_columna)
        b.add(oy, 1)

    def vertical():
        yidx = L.c('YIDX')
        _leer_idx(b, L, 'wy_a', yidx, vya)
        _leer_idx(b, L, 'wy_b', yidx, vyb)
        _leer_idx(b, L, 'vfin', yidx, vfin)
        distribuir()
        b.if_(vfin, finalizar_fila)
        b.clear(vya)
        b.clear(vyb)
        b.clear(vfin)

    def paso_fila():
        hrow_completo()
        vertical()
        b.add(fila, W * ncomp)
        b.add(L.c('YIDX'), 1)

    _repetir(b, L, ycnt, H, paso_fila)
    b.clear(fila)
    b.clear(oy)


def emitir_pintado(b, L, img):
    """Emite el código de decodificación, escalado y pintado en framebuffer."""
    if img.escala == 'nearest':
        _emitir_nearest(b, L, img)
    else:
        _emitir_box(b, L, img)


def emitir_volcado_fb(b, L, img):
    """Imprime por stdout el framebuffer RGB en orden lógico y*c+x."""
    total = 3 * img.FW * img.FH
    idx = L.c('W0')
    cnt = L.c('W1')
    val = L.c('W2')
    b.clear(idx)
    b.clear(cnt)

    def paso():
        _leer_idx(b, L, 'fb', idx, val)
        b.out_cell(val)
        b.add(idx, 1)

    _repetir(b, L, cnt, total, paso)
    b.clear(idx)
    b.clear(cnt)
    b.clear(val)


def emitir_imagen(b, L, img, cargar='stdin', fondo=None):
    """Atajo: init, carga opcional, fondo opcional y pintado."""
    emitir_init(b, L, img)
    if fondo is not None:
        emitir_fondo(b, L, img, fondo)
    if cargar == 'stdin':
        emitir_carga_stdin(b, L, img)
    elif cargar is not None:
        raise ValueError('modo de carga no soportado: %r' % (cargar,))
    emitir_pintado(b, L, img)


def a_spec_imagen(img, *, filtros=None, smask_spec=None, mask_spec=None,
                  mask_color_key=None, matte=None, interpolate=False,
                  paleta=None, hival=None):
    """Convierte un ``Imagen`` legacy en ``imagen_stream.SpecImagen``.

    Puente para reutilizar el emisor BF avanzado de ``imagen_stream.py``
    (1/2/4/16 bpc, /Decode por bpc, SMask/Mask/Matte, cadenas de filtros,
    recorte, box/bilineal) desde el prototipo de este módulo.
    """
    import imagen_stream as _ims
    if img.espacio == 'mask':
        esp = 'mask'
    else:
        esp = img.espacio
    return _ims.SpecImagen(
        img.W, img.H, esp, bpc=img.bpc, decode=img.decode,
        paleta=(img.paleta if paleta is None else paleta),
        hival=(img.hival if hival is None else hival),
        image_mask=(img.espacio == 'mask'),
        mask_color_key=mask_color_key, mask_spec=mask_spec,
        smask_spec=smask_spec, matte=matte, interpolate=interpolate,
        filtros=filtros)


def emitir_imagen_bf(img, *, spec=None, filtros=None, long_entrada=None,
                     smask_filtros=None, smask_long_entrada=None,
                     mascara_filtros=None, mascara_long_entrada=None,
                     recorte=None, cap_smask=1 << 20,
                     cap_mascara=1 << 20, **kwargs):
    """Emite el BF de ``imagen_stream.emitir_programa_bf`` para ``img``.

    ``img`` puede ser un ``Imagen`` legacy (con ``smask_spec``,
    ``mask_color_key``, ``matte``... opcionales como atributos) o un
    ``imagen_stream.SpecImagen`` pasado en ``spec``.  Acepta los mismos
    argumentos que ``emitir_programa_bf`` (flate, salida, tablas, cap...).
    Devuelve ``(b, layout, layout_flate)``.
    """
    import imagen_stream as _ims
    if spec is None:
        if isinstance(img, Imagen):
            spec = a_spec_imagen(
                img, filtros=filtros,
                smask_spec=getattr(img, 'smask_spec', None),
                mask_spec=getattr(img, 'mask_spec', None),
                mask_color_key=getattr(img, 'mask_color_key', None),
                matte=getattr(img, 'matte', None))
            OW, OH = img.OW, img.OH
            DX, DY, FW, FH = img.DX, img.DY, img.FW, img.FH
            escala, flip_x, flip_y = img.escala, img.flip_x, img.flip_y
            color_actual = img.color_actual
        else:
            raise TypeError('emitir_imagen_bf espera Imagen legacy o spec=')
    else:
        OW = kwargs.pop('OW', None)
        OH = kwargs.pop('OH', None)
        DX = kwargs.pop('DX', 0)
        DY = kwargs.pop('DY', 0)
        FW = kwargs.pop('FW', None)
        FH = kwargs.pop('FH', None)
        escala = kwargs.pop('escala', 'nearest')
        flip_x = kwargs.pop('flip_x', False)
        flip_y = kwargs.pop('flip_y', False)
        color_actual = kwargs.pop('color_actual', (0, 0, 0))
    return _ims.emitir_programa_bf(
        spec, OW=OW, OH=OH, DX=DX, DY=DY, FW=FW, FH=FH, escala=escala,
        flip_x=flip_x, flip_y=flip_y, color_actual=color_actual,
        filtros=filtros, long_entrada=long_entrada,
        smask_filtros=smask_filtros, smask_long_entrada=smask_long_entrada,
        mascara_filtros=mascara_filtros,
        mascara_long_entrada=mascara_long_entrada, recorte=recorte,
        cap_smask=cap_smask, cap_mascara=cap_mascara, **kwargs)
