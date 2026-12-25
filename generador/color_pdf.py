"""Modelo integrado de color, recortes y transparencia para Corchete.

Este módulo es el pegamento entre `lector.py`/`pdfparse.py` y el motor de
emisión de `color_alfa.py`.  Tiene tres capas bien separadas:

1. **Modelo de referencia en Python** (sin tocar la cinta): espacios de color
   PDF completos (DeviceGray/RGB/CMYK, Indexed con cualquier base, Separation
   y DeviceN 1D o multidimensional con tintTransform FunctionType 0/2/3/4,
   ICCBased real con perfiles Gray/RGB/CMYK y degradacion al /Alternate,
   CalGray/CalRGB con gamma/matriz/blanco/negro y adaptacion Bradford,
   Lab D50 exacto y Pattern coloreado/no coloreado), glosario de estados
   graficos (`ExtGState` con ca/CA/BM/SMask/op/OP/OPM/AIS), grupos de
   transparencia (`/Group`, aislado/knockout), mascaras suaves (`/SMask`),
   overprint CMYK/RGB, knockout con backdrop, scissor/envolvente de clip y el
   algoritmo de pintado diferido para clips que solo encogen.
   Sirve de oraculo legible para las pruebas y para el diseno de los emisores.

2. **Emisores Brainfuck conectados al lector** (`emitir_*`): generan codigo
   puro de ocho ordenes sobre las celdas del lector (bfasm) o sobre un
   `color_alfa.Marco`.  Las piezas que necesitan un framebuffer de 4 celdas por
   pixel usan `color_alfa` y solo se emiten cuando hay un `LienzoColorAlfa`
   conectado; el camino v0.13 (pintado directo por stdout) sigue intacto y usa
   las piezas escalares de estado/color.

3. **Interfaz de lienzo** (`LienzoBase`, `LienzoStreaming`, `LienzoColorAlfa`):
   cualquier integracion futura de framebuffer o de spans (p.ej. la tarea
   `int_framebuffer`) puede implementar los mismos metodos sin tocar los
   operadores de `lector.py`.

Limites documentados (ver COLOR_PDF.md y COLOR_TRANSPARENCIA.md):
  - Los modos de mezcla no separables (Hue, Saturation, Color, Luminosity) se
    guardan en el estado pero no se emiten como blend (se degradan a Normal).
  - El camino v0.13 sin framebuffer solo aplica clips rectangulares (scissor) y
    color opaco Normal; alfa, blend, grupos/SMask y el clip por envolvente se
    conectan al `LienzoColorAlfa` (o al que inyecte `int_framebuffer`).
  - El registro de espacios de color admite hasta 16 nombres.  Los emisores
    BF de `color_pdf.PlanColor` usan tablas acotadas: paleta/LUT 1D de 256
    entradas (4 celdas/muestra) o LUT multidimensional de 3 celdas/muestra
    (por defecto 16^2, 16^3, 8^4, 4^5/4^6/2^7/2^8 muestras; `Marco.lut_md`).
    Para Cal/ICC/Lab el plan cuantiza la rejilla (error acotado, no exacto
    bit a bit); `EspacioColor.resolver` sigue siendo la referencia exacta
    en Python.
  - Perfiles ICC: se soportan cabecera/tags XYZ/TRC (curv/para), matrix-shaper
    RGB y A2B0/A2B1/A2B2 mft1/mft2/mAB; CMYK sin A2B no se inventa (degrada
    a /Alternate o DeviceCMYK).  Topes: `MAX_ICC_BYTES` (4 MiB),
    `MAX_ICC_CLUT_MUESTRAS` (2 M) y `MAX_ICC_LUT_ENTRADAS` (65536); al
    superarlos el perfil se marca no soportado y se usa el alternativo.
  - DeviceN con >8 tintas recorta nombres/componentes a 8; LUT multidimensional
    maxima `MAX_LUT_MD_MUESTRAS` (65536 muestras).  Si la FuncionPDF no se
    puede evaluar se degrada a rampa gris inversa.
  - Overprint/knockout: hay referencia Python exacta por colorantes CMYK,
    simulacion RGB de una tabla 1D por canal (asumiendo fondo opaco y
    C,M,Y = 255-R,G,B, K=0) y emisores BF; el motor del lector aun no conecta
    estos emisores al bucle de pintado Web/estatico (se ofrece la API).
  - El pintado diferido solo es valido para rellenos Normal, opacos, sin
    SMask, que cubren todo el clip actual y con clip representado por una
    envolvente convexa (un intervalo [L[y],R[y]) por fila); cualquier opcion
    avanzada (overprint/knockout/cobertura parcial/AIS) lo desactiva.
"""

import math
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

import color_alfa as ca

# Limites de recursos de color (degradan limpio al alternativo/heuristico).
MAX_ICC_BYTES = 4 * 1024 * 1024          # perfil ICC que se acepta decodificar
MAX_ICC_CLUT_MUESTRAS = 2_000_000        # entradas de CLUT de un tag A2B
MAX_ICC_LUT_ENTRADAS = 65_536            # entradas de tablas de entrada/salida
MAX_LUT_MD_MUESTRAS = 65_536             # muestras de LUT multidimensional
MAX_LUT_MD_DEFAULT = 8192                # muestras por defecto de DeviceN N-D

LUTMultidimensional = ca.LUTMultidimensional


# ---------------------------------------------------------------------------
# 1. Utilidades y tablas de mezcla
# ---------------------------------------------------------------------------

BLENDS_SEPARABLES = ca.BLENDS_SEPARABLES
BLENDS_NO_SEPARABLES = ca.BLENDS_NO_SEPARABLES
BLENDS_TODOS = ca.BLENDS_TODOS

BLEND_ID = {
    'Normal': 0, 'Multiply': 1, 'Screen': 2, 'Overlay': 3, 'Darken': 4,
    'Lighten': 5, 'ColorDodge': 6, 'ColorBurn': 7, 'HardLight': 8,
    'SoftLight': 9, 'Difference': 10, 'Exclusion': 11,
    'Hue': 12, 'Saturation': 13, 'Color': 14, 'Luminosity': 15,
}
BLEND_NOMBRE = {v: k for k, v in BLEND_ID.items()}


def normalizar_bm(valor) -> str:
    """Nombre de modo de blend PDF (nombre, array o Compatible) -> canonico."""
    if valor is None:
        return 'Normal'
    if isinstance(valor, (list, tuple)):
        # /BM puede ser un array: se usa el primer nombre conocido y distinto
        # de Compatible (que es el valor por defecto); si no, Normal.
        for v in valor:
            try:
                cand = normalizar_bm(v)
            except ValueError:
                continue
            if cand != 'Normal':
                return cand
        return 'Normal'
    if isinstance(valor, bytes):
        valor = valor.decode('latin-1', 'ignore')
    texto = str(valor)
    if texto.startswith('/'):
        texto = texto[1:]
    if texto in ('', 'Compatible', 'None'):
        return 'Normal'
    if texto in BLEND_ID:
        return texto
    # PDF escribe algunos nombres sin mayusculas internas en versiones viejas.
    for nombre in BLEND_ID:
        if nombre.lower() == texto.lower():
            return nombre
    raise ValueError('modo de mezcla desconocido: %r' % (valor,))


def bm_a_id(valor) -> int:
    return BLEND_ID.get(normalizar_bm(valor), 0)


def id_a_bm(valor: int) -> str:
    return BLEND_NOMBRE.get(int(valor), 'Normal')


def modo_efectivo(valor) -> str:
    """Nombre canonico del modo; los 4 no separables ya estan soportados."""
    return normalizar_bm(valor)


# ---------------------------------------------------------------------------
# 2. Espacios de color
# ---------------------------------------------------------------------------

def comp_a_byte(valor) -> int:
    """Componente PDF 0..1 -> byte 0..255 (saturado, redondeo al mas cercano)."""
    return ca.pdf_a_byte(float(valor))


def _bytes_desde_base(base: str, datos: bytes, ncomp: int):
    """Convierte la entrada cruda de una paleta Indexed a RGB 0..255."""
    base = base.replace('Device', '') if isinstance(base, str) else base
    if base in ('Gray', 'G'):
        v = datos[0] if datos else 0
        return (v, v, v)
    if base in ('RGB',):
        r = datos[0] if len(datos) > 0 else 0
        g = datos[1] if len(datos) > 1 else 0
        b = datos[2] if len(datos) > 2 else 0
        return (r, g, b)
    if base in ('CMYK', 'C'):
        c = datos[0] if len(datos) > 0 else 0
        m = datos[1] if len(datos) > 1 else 0
        y = datos[2] if len(datos) > 2 else 0
        k = datos[3] if len(datos) > 3 else 0
        return ca.cmyk_a_rgb(c, m, y, k)
    raise ValueError('base Indexed no soportada: %r' % (base,))


class EspacioColor:
    """Espacio de color PDF resuelto a RGB 8 bits recto."""

    tipo_id = 6
    ncomp = 3

    def __init__(self, nombre, inicial=None):
        self.nombre = nombre
        self.inicial = tuple(inicial) if inicial is not None else (0.0,) * self.ncomp
        self.paleta = None          # lista de 256 tuplas RGB (Indexed)
        self.lut = None             # lista de 256 tuplas RGB (tinta)
        self.hival = 255
        self.pal_slot = None
        self.lut_slot = None

    def resolver(self, componentes) -> tuple:
        raise NotImplementedError

    def color_inicial(self) -> tuple:
        return self.resolver(self.inicial)

    def resolver_lookup_bytes(self, datos):
        """Componentes crudas de una paleta Indexed (bytes 0..255) -> RGB.

        Por defecto cada byte es un componente PDF 0..1 (/255).  Los espacios
        con componentes no 0..1 (Lab) lo sobreescriben con su decodificacion
        propia de la especificacion.
        """
        return self.resolver(tuple(b / 255.0 for b in datos))

    def normalizar_componentes(self, componentes):
        """Componentes PDF nativos -> 0..1 uniformes para tablas/planes BF.

        Device*/Cal*/ICCBased/Separation/DeviceN ya usan 0..1; Lab los
        sobreescribe (L* 0..100 y a*/b* segun /Range).
        """
        return tuple(_clamp01(componentes[i] if i < len(componentes) else 0.0)
                     for i in range(self.ncomp))

    def desnormalizar_componentes(self, norm):
        """Fracciones 0..1 uniformes -> componentes PDF nativos del espacio."""
        return tuple(float(norm[i]) if i < len(norm) else 0.0
                     for i in range(self.ncomp))

    def tabla_rgb(self):
        """Devuelve (tipo, lista 256 RGB o None, hival) para cargar en BF."""
        return self.tipo_id, None, self.hival


# ---------------------------------------------------------------------------
# 2b. Utilidades de color: XYZ D50 -> sRGB, parametros PDF y CalGray/CalRGB
# ---------------------------------------------------------------------------

def _clamp01(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if f != f:  # NaN
        return 0.0
    return 0.0 if f < 0.0 else (1.0 if f > 1.0 else f)


def xyz_d50_a_rgb(X, Y, Z):
    """CIE XYZ (blanco D50 ~ [0.9642,1,0.8249]) -> sRGB 8 bits recto.

    Usa la matriz D50->sRGB lineal fijada por la especificacion sRGB (la
    misma que `Lab.resolver`) y el companding sRGB exacto.  Es la salida comun
    de CalGray, CalRGB, Lab e ICCBased con PCS XYZ.
    """
    rl = 3.1338561 * X - 1.6168667 * Y - 0.4906146 * Z
    gl = -0.9787684 * X + 1.9161415 * Y + 0.0334540 * Z
    bl = 0.0719453 * X - 0.2289914 * Y + 1.4052427 * Z

    def comp(v):
        v = max(0.0, min(1.0, v))
        if v <= 0.0031308:
            return 12.92 * v
        return 1.055 * (v ** (1.0 / 2.4)) - 0.055

    return tuple(comp_a_byte(comp(v)) for v in (rl, gl, bl))


_BRADFORD = ((0.8951, 0.2664, -0.1614),
             (-0.7502, 1.7135, 0.0367),
             (0.0389, -0.0685, 1.0296))
_BRADFORD_INV = ((0.9869929, -0.1470543, 0.1599627),
                 (0.4323053, 0.5183603, 0.0492912),
                 (-0.0085287, 0.0400428, 0.9684867))
_D50_PCS = (0.96422, 1.0, 0.82521)


def _mat3_mul(m, v):
    return (m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
            m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
            m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2])


def _adaptacion_bradford(blanco_origen, blanco_dest=_D50_PCS):
    """Matriz 3x3 Bradford de adaptacion cromatica origen -> destino."""
    src = _mat3_mul(_BRADFORD, tuple(float(v) for v in blanco_origen))
    dst = _mat3_mul(_BRADFORD, tuple(float(v) for v in blanco_dest))
    esc = [dst[i] / src[i] if src[i] else 1.0 for i in range(3)]
    # invM * diag(esc) * M
    dm = [[esc[0] * _BRADFORD[0][j], esc[1] * _BRADFORD[1][j],
           esc[2] * _BRADFORD[2][j]] for j in range(3)]
    # dm esta transpuesta en filas respecto a columnas: construir bien
    diagM = [[esc[i] * _BRADFORD[i][j] for j in range(3)] for i in range(3)]
    out = [[sum(_BRADFORD_INV[i][k] * diagM[k][j] for k in range(3))
            for j in range(3)] for i in range(3)]
    return out


def adaptar_xyz_blanco(X, Y, Z, blanco):
    """Adapta XYZ de un blanco de origen al blanco PCS D50 (Bradford)."""
    if all(abs(float(blanco[i]) - _D50_PCS[i]) < 1e-4 for i in range(3)):
        return (X, Y, Z)
    m = _adaptacion_bradford(blanco)
    return _mat3_mul(m, (X, Y, Z))


def lab_a_xyz(L, a, b, blanco=(0.96422, 1.0, 0.82521)):
    """CIE L*a*b* (D50) -> XYZ con la funcion inversa de la especificacion."""
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b / 200.0
    delta = 6.0 / 29.0

    def inv(t):
        if t > delta:
            return t * t * t
        return 3.0 * delta * delta * (t - 4.0 / 29.0)

    return (blanco[0] * inv(fx), blanco[1] * inv(fy), blanco[2] * inv(fz))


def _param_pdf(d, *claves, defecto=None):
    """Lee una clave de parametros PDF aceptando 'Clave' o '/Clave'."""
    if not isinstance(d, dict):
        return defecto
    for k in claves:
        for cand in (k, '/' + k.lstrip('/')):
            if cand in d:
                return d[cand]
    return defecto


def _lista_floats(v, n=None, defecto=None):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        vals = [float(v)]
    elif isinstance(v, (list, tuple)):
        vals = []
        for x in v:
            try:
                vals.append(float(x))
            except (TypeError, ValueError):
                vals.append(0.0)
    else:
        vals = list(defecto or [])
    if n is not None:
        if len(vals) < n:
            vals += list(defecto or [0.0] * n)[len(vals):n]
        vals = vals[:n]
    return vals


def _dic_params(d):
    """Normaliza un diccionario de parametros de color (quita '/' de claves)."""
    if not isinstance(d, dict):
        return {}
    out = {}
    for k, v in d.items():
        kk = str(k).lstrip('/')
        out[kk] = v
    return out


class CalGray(EspacioColor):
    """CalGray exacto: gamma, WhitePoint/BlackPoint y XYZ D50 -> sRGB."""

    tipo_id = 0
    ncomp = 1

    def __init__(self, nombre='CalGray', params=None, inicial=None):
        self.params = _dic_params(params)
        wp = _lista_floats(_param_pdf(self.params, 'WhitePoint'),
                            3, [0.9505, 1.0, 1.089])
        if len(wp) != 3 or wp[1] <= 0:
            wp = [0.9505, 1.0, 1.089]
        bp = _lista_floats(_param_pdf(self.params, 'BlackPoint'),
                            3, [0.0, 0.0, 0.0])
        try:
            gamma = float(_param_pdf(self.params, 'Gamma', defecto=1.0))
        except (TypeError, ValueError):
            gamma = 1.0
        if gamma != gamma or gamma <= 0:
            gamma = 1.0
        self.wn = tuple(wp)
        self.bp = tuple(bp)
        self.gamma = gamma
        super().__init__(nombre, (0.0,) if inicial is None else inicial)

    def a_xyz(self, x):
        g = pow(_clamp01(x), self.gamma)
        X = self.wn[0] * g - self.bp[0]
        Y = self.wn[1] * g - self.bp[1]
        Z = self.wn[2] * g - self.bp[2]
        return adaptar_xyz_blanco(X, Y, Z, self.wn)

    def resolver(self, componentes):
        x = componentes[0] if componentes else 0.0
        return xyz_d50_a_rgb(*self.a_xyz(x))


class CalRGB(EspacioColor):
    """CalRGB exacto: gamma por canal, matriz /Matrix, blanco/negro y D50.

    Formula implementada (ISO 32000, CalRGB): se linealizan las componentes
    con /Gamma, se transforman con /Matrix (filas X,Y,Z normalizadas por el
    blanco) multiplicando cada fila por la componente correspondiente del
    WhitePoint (con Matrix identidad: X=Xw*a, Y=Yw*b, Z=Zw*c), se resta
    /BlackPoint en XYZ y se pasa por `xyz_d50_a_rgb`.
    """

    tipo_id = 1
    ncomp = 3

    def __init__(self, nombre='CalRGB', params=None, inicial=None):
        self.params = _dic_params(params)
        wp = _lista_floats(_param_pdf(self.params, 'WhitePoint'),
                            3, [0.9505, 1.0, 1.089])
        if len(wp) != 3 or wp[1] <= 0:
            wp = [0.9505, 1.0, 1.089]
        bp = _lista_floats(_param_pdf(self.params, 'BlackPoint'),
                            3, [0.0, 0.0, 0.0])
        gam = _lista_floats(_param_pdf(self.params, 'Gamma'), 3, [1.0, 1.0, 1.0])
        gam = [g if (g == g and g > 0) else 1.0 for g in gam]
        mat = _lista_floats(_param_pdf(self.params, 'Matrix'), 9,
                            [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0])
        self.wn = tuple(wp)
        self.bp = tuple(bp)
        self.gamma = tuple(gam)
        # A normalizada: fila X multiplicada por Xw, fila Y por Yw, fila Z por Zw.
        self.A = (
            (mat[0] * wp[0], mat[1] * wp[0], mat[2] * wp[0]),
            (mat[3] * wp[1], mat[4] * wp[1], mat[5] * wp[1]),
            (mat[6] * wp[2], mat[7] * wp[2], mat[8] * wp[2]),
        )
        super().__init__(nombre, (0.0, 0.0, 0.0) if inicial is None else inicial)

    def a_xyz(self, componentes):
        comps = list(componentes) + [0.0, 0.0, 0.0]
        lin = [pow(_clamp01(comps[i]), self.gamma[i]) for i in range(3)]
        A = self.A
        X = A[0][0] * lin[0] + A[0][1] * lin[1] + A[0][2] * lin[2] - self.bp[0]
        Y = A[1][0] * lin[0] + A[1][1] * lin[1] + A[1][2] * lin[2] - self.bp[1]
        Z = A[2][0] * lin[0] + A[2][1] * lin[1] + A[2][2] * lin[2] - self.bp[2]
        return adaptar_xyz_blanco(X, Y, Z, self.wn)

    def resolver(self, componentes):
        return xyz_d50_a_rgb(*self.a_xyz(componentes))


# ---- Perfil ICC real: cabecera, tags TRC/matriz/XYZ y A2B0 (mft1/mft2/mAB)

def _icc_u16(d, o):
    return int.from_bytes(d[o:o + 2], 'big', signed=False)


def _icc_u32(d, o):
    return int.from_bytes(d[o:o + 4], 'big', signed=False)


def _icc_s15f16(d, o):
    return int.from_bytes(d[o:o + 4], 'big', signed=True) / 65536.0


class _CurvaICC:
    """Curva de transferencia ICC ('curv' o 'para')."""

    def __init__(self, tipo, params, tabla=None):
        self.tipo = tipo
        self.params = list(params)
        self.tabla = tabla

    def eval(self, x):
        x = _clamp01(x)
        if self.tipo == 'curv':
            t = self.tabla
            if t is None:
                return x
            if len(t) == 0:
                return x
            if len(t) == 1:
                return x ** t[0]
            pos = x * (len(t) - 1)
            i = int(pos)
            if i >= len(t) - 1:
                return t[-1]
            f = pos - i
            return t[i] * (1.0 - f) + t[i + 1] * f
        # para
        p = self.params
        fn = int(p[0])
        # valores por defecto ICC para los parametros que falten
        g = p[1] if len(p) > 1 else 1.0
        a = p[2] if len(p) > 2 else 1.0
        b = p[3] if len(p) > 3 else 0.0
        c = p[4] if len(p) > 4 else 0.0
        d = p[5] if len(p) > 5 else 0.0
        e = p[6] if len(p) > 6 else 0.0
        f = p[7] if len(p) > 7 else 0.0
        if fn == 0:
            return x ** g
        if fn == 1:
            if a == 0:
                return 0.0
            return ((a * x + b) ** g) if x >= -b / a else 0.0
        if fn == 2:
            if a == 0:
                return c
            return ((a * x + b) ** g + c) if x >= -b / a else c
        if fn == 3:
            return ((a * x + b) ** g) if x >= d else c * x
        if fn == 4:
            return ((a * x + b) ** g + e) if x >= d else c * x + f
        return x


def _leer_curva_icc(d, off, fin):
    if off < 0 or off + 12 > fin or off + 12 > len(d):
        raise ValueError('curva ICC fuera de rango')
    tipo = bytes(d[off:off + 4])
    if tipo == b'curv':
        n = _icc_u32(d, off + 8)
        if n > MAX_ICC_LUT_ENTRADAS:
            raise ValueError('curva ICC demasiado grande')
        base = off + 12
        if base + 2 * n > len(d) or base + 2 * n > fin:
            raise ValueError('curva ICC truncada')
        if n == 0:
            return _CurvaICC('curv', [], None)
        if n == 1:
            g = _icc_u16(d, base) / 256.0
            return _CurvaICC('curv', [], [g])
        tabla = [_icc_u16(d, base + 2 * i) / 65535.0 for i in range(n)]
        return _CurvaICC('curv', [], tabla)
    if tipo == b'para':
        fn = _icc_u16(d, off + 8)
        nparam = {0: 1, 1: 3, 2: 4, 3: 5, 4: 7}.get(fn)
        if nparam is None or off + 12 + 4 * nparam > len(d):
            raise ValueError('para ICC invalida')
        params = [fn] + [_icc_s15f16(d, off + 12 + 4 * i)
                         for i in range(nparam)]
        return _CurvaICC('para', params)
    raise ValueError('tipo de curva ICC desconocido: %r' % (tipo,))


def _interp_clut(clut, in_ch, out_ch, grid, comps):
    """Interpolacion multilineal de un CLUT ICC de 1..4 entradas."""
    if any(g <= 0 for g in grid):
        raise ValueError('rejilla CLUT invalida')
    idxs = []
    fracs = []
    for i in range(in_ch):
        v = _clamp01(comps[i] if i < len(comps) else 0.0)
        pos = v * (grid[i] - 1)
        i0 = int(math.floor(pos))
        if i0 >= grid[i] - 1:
            i0 = grid[i] - 1
            f = 0.0
        else:
            f = pos - i0
        idxs.append(i0)
        fracs.append(f)
    out = [0.0] * out_ch
    for corner in range(1 << in_ch):
        coords = []
        peso = 1.0
        for i in range(in_ch):
            bit = (corner >> i) & 1
            c = idxs[i] + bit
            if c >= grid[i]:
                c = grid[i] - 1
            coords.append(c)
            peso *= fracs[i] if bit else (1.0 - fracs[i])
        if peso == 0.0:
            continue
        flat = 0
        for i in range(in_ch):
            flat = flat * grid[i] + coords[i]
        base = flat * out_ch
        for k in range(out_ch):
            out[k] += peso * clut[base + k]
    return out


class _LutAICC:
    """Tag A2B de ICC: mft1 (lut8), mft2 (lut16) o mAB (lutAToB)."""

    def __init__(self, datos, max_muestras=MAX_ICC_CLUT_MUESTRAS):
        if len(datos) < 20:
            raise ValueError('tag A2B ICC demasiado corto')
        self.tipo = bytes(datos[0:4])
        self.entradas_tabla = 256
        if self.tipo in (b'mft1', b'mft2'):
            self._cargar_mft(datos, max_muestras)
        elif self.tipo == b'mAB ':
            self._cargar_mab(datos, max_muestras)
        else:
            raise ValueError('tag A2B ICC no soportado: %r' % (self.tipo,))

    def _cargar_mft(self, d, max_muestras):
        self.in_ch = int(d[8])
        self.out_ch = int(d[9])
        self.grid = [int(d[10])] * self.in_ch
        if not (1 <= self.in_ch <= 4) or not (1 <= self.out_ch <= 4):
            raise ValueError('canales A2B ICC fuera de rango')
        if any(g < 2 for g in self.grid):
            raise ValueError('rejilla CLUT ICC invalida')
        matriz = [_icc_s15f16(d, 12 + 4 * i) for i in range(9)]
        self.matriz = matriz
        if self.tipo == b'mft1':
            off = 48
            n_in = 256
            n_out = 256
            fmt = 1
            self.max_val = 255.0
        else:
            n_in = _icc_u16(d, 48)
            n_out = _icc_u16(d, 50)
            off = 52
            fmt = 2
            self.max_val = 65535.0
        if n_in < 2 or n_out < 2 or n_in > MAX_ICC_LUT_ENTRADAS or \
                n_out > MAX_ICC_LUT_ENTRADAS:
            raise ValueError('tablas A2B ICC demasiado grandes')
        self.n_in_tab = n_in
        self.n_out_tab = n_out
        def leer_tabla(n, cuenta):
            nonlocal off
            if fmt == 1:
                if off + n > len(d):
                    raise ValueError('A2B ICC truncada')
                vals = list(d[off:off + n])
                off += n
            else:
                if off + 2 * n > len(d):
                    raise ValueError('A2B ICC truncada')
                vals = [_icc_u16(d, off + 2 * i) for i in range(n)]
                off += 2 * n
            return [vals[i] / self.max_val if i < len(vals) else 0.0
                    for i in range(n * cuenta)]
        self.tabla_entrada = leer_tabla(n_in * self.in_ch, 1)
        total = 1
        for g in self.grid:
            total *= g
        if total * self.out_ch > max_muestras:
            raise ValueError('CLUT A2B ICC demasiado grande (%d muestras)'
                             % (total * self.out_ch))
        self.total_clut = total
        self.clut = leer_tabla(total * self.out_ch, 1)
        self.tabla_salida = leer_tabla(n_out * self.out_ch, 1)
        self.m = None
        self.b = None
        self.a = None
        self.grid_m = None
        self.tabla_m = None
        self.tabla_a = None
        self.tabla_b = None

    def _cargar_mab(self, d, max_muestras):
        self.in_ch = int(d[8])
        self.out_ch = int(d[9])
        if not (1 <= self.in_ch <= 4) or not (1 <= self.out_ch <= 4):
            raise ValueError('canales mAB ICC fuera de rango')
        off_b = _icc_u32(d, 12)
        off_mat = _icc_u32(d, 16)
        off_m = _icc_u32(d, 20)
        off_clut = _icc_u32(d, 24)
        off_a = _icc_u32(d, 28)
        if off_mat:
            if off_mat + 36 > len(d):
                raise ValueError('matriz mAB ICC truncada')
            self.m = [_icc_s15f16(d, off_mat + 4 * i) for i in range(9)]
        else:
            self.m = [1, 0, 0, 0, 1, 0, 0, 0, 1]
        def leer_curvas(off, n):
            if not off:
                return [None] * n
            curvas = []
            pos = off
            for _ in range(n):
                c = _leer_curva_icc(d, pos, len(d))
                # avanzar segun tipo y n de parametros (alineado a 4)
                if c.tipo == 'curv':
                    cnt = _icc_u32(d, pos + 8)
                    tam = 12 + 2 * cnt
                else:
                    fn = _icc_u16(d, pos + 8)
                    np_ = {0: 1, 1: 3, 2: 4, 3: 5, 4: 7}.get(fn, 1)
                    tam = 12 + 4 * np_
                pos += ((tam + 3) // 4) * 4
                curvas.append(c)
            return curvas
        self.curvas_b = leer_curvas(off_b, self.out_ch)
        self.curvas_m = leer_curvas(off_m, self.out_ch)
        self.curvas_a = leer_curvas(off_a, self.in_ch)
        self.clut = None
        self.grid = None
        if off_clut:
            if off_clut + 1 + self.in_ch + 1 > len(d):
                raise ValueError('CLUT mAB ICC truncada')
            self.grid = [int(d[off_clut + i]) for i in range(self.in_ch)]
            precision = int(d[off_clut + self.in_ch])
            if precision not in (1, 2):
                precision = 1
            if any(g < 2 for g in self.grid):
                raise ValueError('rejilla CLUT mAB invalida')
            total = 1
            for g in self.grid:
                total *= g
            nval = total * self.out_ch
            if nval > max_muestras:
                raise ValueError('CLUT mAB ICC demasiado grande')
            base = off_clut + self.in_ch + 1
            if precision == 1:
                if base + nval > len(d):
                    raise ValueError('CLUT mAB ICC truncada')
                self.clut = [d[base + i] / 255.0 for i in range(nval)]
            else:
                if base + 2 * nval > len(d):
                    raise ValueError('CLUT mAB ICC truncada')
                self.clut = [_icc_u16(d, base + 2 * i) / 65535.0
                             for i in range(nval)]
        self.matriz = [1, 0, 0, 0, 1, 0, 0, 0, 1]

    def _aplicar_matriz(self, vals):
        m = self.m if self.tipo == b'mAB ' else self.matriz
        if not m or len(vals) != 3:
            return list(vals)[:self.out_ch]
        return [m[0] * vals[0] + m[1] * vals[1] + m[2] * vals[2],
                m[3] * vals[0] + m[4] * vals[1] + m[5] * vals[2],
                m[6] * vals[0] + m[7] * vals[1] + m[8] * vals[2]]

    def aplicar(self, comps):
        comps = [_clamp01(comps[i] if i < len(comps) else 0.0)
                 for i in range(self.in_ch)]
        if self.tipo in (b'mft1', b'mft2'):
            # tablas de entrada -> matriz (si 3 entradas) -> CLUT -> salida
            x = []
            n = self.n_in_tab
            for i in range(self.in_ch):
                pos = comps[i] * (n - 1)
                j = int(math.floor(pos))
                if j >= n - 1:
                    v = self.tabla_entrada[i * n + n - 1]
                else:
                    f = pos - j
                    a = self.tabla_entrada[i * n + j]
                    b = self.tabla_entrada[i * n + j + 1]
                    v = a * (1 - f) + b * f
                x.append(v)
            if self.in_ch == 3:
                x = [_clamp01(v) for v in self._aplicar_matriz(x)]
            y = _interp_clut(self.clut, self.in_ch, self.out_ch,
                             self.grid, x)
            n = self.n_out_tab
            out = []
            for k in range(self.out_ch):
                v = _clamp01(y[k])
                pos = v * (n - 1)
                j = int(math.floor(pos))
                if j >= n - 1:
                    out.append(self.tabla_salida[k * n + n - 1])
                else:
                    f = pos - j
                    a = self.tabla_salida[k * n + j]
                    b = self.tabla_salida[k * n + j + 1]
                    out.append(a * (1 - f) + b * f)
            return out
        # mAB: curvas A -> CLUT -> curvas M -> matriz -> curvas B
        if self.curvas_a and self.clut is not None:
            x = []
            for i in range(self.in_ch):
                c = self.curvas_a[i]
                x.append(c.eval(comps[i]) if c is not None else comps[i])
            y = _interp_clut(self.clut, self.in_ch, self.out_ch,
                             self.grid, x)
        else:
            y = list(comps)
        if self.curvas_m:
            y = [c.eval(y[k]) if c is not None else y[k]
                 for k, c in enumerate(self.curvas_m)]
        y = self._aplicar_matriz(y)
        if self.curvas_b:
            y = [c.eval(y[k]) if c is not None else y[k]
                 for k, c in enumerate(self.curvas_b)]
        return y


class PerfilICC:
    """Lector/transformador ICC acotado para perfiles Gray/RGB/CMYK comunes.

    Soporta:
      - Gray: `kTRC` (curv/para) y `wtpt` -> XYZ D50 -> sRGB;
      - RGB matrix-shaper: `rTRC/gTRC/bTRC` + `rXYZ/gXYZ/bXYZ` -> XYZ D50
        -> sRGB;
      - RGB/CMYK/Lab con `A2B0` (o A2B1/A2B2) tipo `mft1`, `mft2` o `mAB `
        (curvas + CLUT + matriz) -> PCS XYZ/Lab -> sRGB;
      - CMYK sin A2B0 no se inventa: queda `soportado=False` y el llamante
        degrada al espacio `/Alternate` o a la formula DeviceCMYK.

    Todos los offsets/tamanos se validan; los CLUT/tablas por encima de
    `MAX_ICC_CLUT_MUESTRAS`/`MAX_ICC_LUT_ENTRADAS` o los bytes de perfil por
    encima de `MAX_ICC_BYTES` marcan el perfil como no soportado sin lanzar.
    """

    def __init__(self, datos, max_clut=MAX_ICC_CLUT_MUESTRAS,
                 max_bytes=MAX_ICC_BYTES):
        self.ok = False
        self.soportado = False
        self.motivo = ''
        self.espacio = ''
        self.pcs = ''
        self.n = 3
        self.wtpt = (0.9642, 1.0, 0.8249)
        self.wtpt_gris = (0.9642, 1.0, 0.8249)
        self.matriz_rgb = None
        self.trc = None
        self.a2b = None
        self._a2b_cache = {}
        self.tags = {}
        try:
            self._cargar(datos, max_clut, max_bytes)
        except Exception as exc:
            self.ok = False
            self.soportado = False
            self.motivo = str(exc)

    def _cargar(self, datos, max_clut, max_bytes):
        if not isinstance(datos, (bytes, bytearray, memoryview)):
            raise ValueError('perfil ICC no es bytes')
        d = bytes(datos)
        if len(d) > max_bytes:
            raise ValueError('perfil ICC demasiado grande (%d bytes)' % len(d))
        if len(d) < 132:
            raise ValueError('perfil ICC truncado')
        if d[36:40] != b'acsp':
            raise ValueError('firma ICC invalida')
        self.espacio = d[16:20].decode('latin1').strip().upper()
        self.pcs = d[20:24].decode('latin1').strip().upper()
        ntags = _icc_u32(d, 128)
        if ntags > 4096 or 132 + 12 * ntags > len(d):
            raise ValueError('tabla de tags ICC invalida')
        for i in range(ntags):
            o = 132 + 12 * i
            sig = d[o:o + 4].decode('latin1')
            off = _icc_u32(d, o + 4)
            tam = _icc_u32(d, o + 8)
            if off + tam <= len(d) and tam > 0:
                self.tags[sig] = d[off:off + tam]
        self.ok = True
        # Blanco y colorantes
        wt = self.tags.get('wtpt') or self.tags.get('mediaWhitePoint')
        if wt and len(wt) >= 20:
            v = [_icc_s15f16(wt, 8 + 4 * i) for i in range(3)]
            if v[0] > 0 and v[1] > 0 and v[2] > 0:
                self.wtpt = tuple(v)
        if self.espacio == 'GRAY':
            self.n = 1
            k = self.tags.get('kTRC') or self.tags.get('grayTRC')
            if k:
                self.trc = _leer_curva_icc(k, 0, len(k))
            # El eje gris del perfil se lleva al blanco PCS D50: un perfil
            # Gray con wtpt D65 (p.ej. Apple Generic Gray) debe dar gris
            # neutro, no un tinte azulado.
            self.wtpt_gris = adaptar_xyz_blanco(
                self.wtpt[0], self.wtpt[1], self.wtpt[2], self.wtpt)
            self.soportado = self.trc is not None
        elif self.espacio == 'RGB':
            self.n = 3
            self.trc = []
            for i, nombre in enumerate(('rTRC', 'gTRC', 'bTRC')):
                t = self.tags.get(nombre)
                self.trc.append(_leer_curva_icc(t, 0, len(t)) if t else None)
            cols = []
            for nombre in ('rXYZ', 'gXYZ', 'bXYZ'):
                t = self.tags.get(nombre)
                if t and len(t) >= 20:
                    cols.append([_icc_s15f16(t, 8 + 4 * i) for i in range(3)])
                else:
                    cols.append(None)
            if all(cols):
                self.matriz_rgb = cols
            a2b = self._elegir_a2b()
            if a2b is not None:
                self.a2b = _LutAICC(a2b, max_clut)
            self.soportado = (self.a2b is not None or
                              (self.matriz_rgb is not None and
                               all(t is not None for t in self.trc)))
        elif self.espacio == 'CMYK':
            self.n = 4
            a2b = self._elegir_a2b()
            if a2b is not None:
                self.a2b = _LutAICC(a2b, max_clut)
            self.soportado = self.a2b is not None
        else:
            # Lab u otros espacios de perfil: A2B/Lab directo si existe
            self.n = 3
            a2b = self._elegir_a2b()
            if a2b is not None:
                self.a2b = _LutAICC(a2b, max_clut)
            self.soportado = self.a2b is not None and self.espacio == 'LAB'
        if not self.soportado and not self.motivo:
            self.motivo = 'perfil ICC sin transformacion soportada (%s)' % (
                self.espacio or '?')
        self._a2b_cache = {}

    def _elegir_a2b(self, intencion=None):
        """Tag A2B segun intento de renderizado ICC (A2B0/1/2).

        Perceptual -> A2B0, Relative/AbsoluteColorimetric -> A2B1,
        Saturation -> A2B2; si falta se prueba en orden A2B0, A2B1, A2B2.
        """
        nombres_por_intencion = {
            'Perceptual': ('A2B0', 'A2B1', 'A2B2'),
            'RelativeColorimetric': ('A2B1', 'A2B0', 'A2B2'),
            'AbsoluteColorimetric': ('A2B1', 'A2B0', 'A2B2'),
            'Saturation': ('A2B2', 'A2B0', 'A2B1'),
        }
        orden = nombres_por_intencion.get(intencion, ('A2B0', 'A2B1', 'A2B2'))
        for nombre in orden:
            t = self.tags.get(nombre)
            if t:
                return t
        return None

    def _lutar_a2b(self, intencion=None, max_clut=MAX_ICC_CLUT_MUESTRAS):
        """Devuelve (nombre_tag, _LutAICC) para el intento pedido o cache."""
        clave = intencion or ''
        if clave in getattr(self, '_a2b_cache', {}):
            return self._a2b_cache[clave]
        t = self._elegir_a2b(intencion)
        if not t:
            self._a2b_cache[clave] = (None, None)
            return (None, None)
        # identificar nombre real del tag elegido
        nombre = None
        for cand in ('A2B0', 'A2B1', 'A2B2'):
            if self.tags.get(cand) == t:
                nombre = cand
                break
        lut = _LutAICC(t, max_clut)
        self._a2b_cache[clave] = (nombre, lut)
        return self._a2b_cache[clave]

    def _pcs_a_rgb(self, vals):
        if self.pcs == 'LAB':
            v = list(vals) + [0.0, 0.0, 0.0]
            L = _clamp01(v[0]) * 100.0
            a = _clamp01(v[1]) * 255.0 - 128.0
            b = _clamp01(v[2]) * 255.0 - 128.0
            return xyz_d50_a_rgb(*lab_a_xyz(L, a, b))
        v = list(vals) + [0.0, 0.0, 0.0]
        return xyz_d50_a_rgb(_clamp01(v[0]), _clamp01(v[1]), _clamp01(v[2]))

    def a_rgb(self, componentes, intencion=None):
        """Componentes PDF 0..1 (N segun el perfil) -> RGB 8 bits recto.

        `intencion` opcional (Perceptual/Saturation/RelativeColorimetric/
        AbsoluteColorimetric) elige el tag A2B0/A2B2/A2B1 del perfil; para
        perfiles matrix-shaper/TRC (sin A2B) se mantiene la transformacion
        exacta y solo cambia el A2B cuando existe.  AbsoluteColorimetric
        reutiliza A2B1 (adaptacion al blanco absoluto fuera del modelo).
        """
        if not self.ok or not self.soportado:
            raise ValueError(self.motivo or 'perfil ICC no soportado')
        comps = [_clamp01(componentes[i] if i < len(componentes) else 0.0)
                 for i in range(self.n)]
        # Para tareas con A2B y un intento explicito, usar el tag adecuado.
        a2b = None
        if intencion is not None and (self.tags.get('A2B0') or
                                      self.tags.get('A2B1') or
                                      self.tags.get('A2B2')):
            _n, a2b = self._lutar_a2b(intencion)
        if self.espacio == 'GRAY':
            g = self.trc.eval(comps[0])
            wa = getattr(self, 'wtpt_gris', _D50_PCS)
            return xyz_d50_a_rgb(wa[0] * g, wa[1] * g, wa[2] * g)
        if self.espacio == 'RGB':
            lut = a2b if a2b is not None else self.a2b
            if lut is not None:
                return self._pcs_a_rgb(lut.aplicar(comps))
            lin = [self.trc[i].eval(comps[i]) for i in range(3)]
            r, g, b = self.matriz_rgb
            X = r[0] * lin[0] + g[0] * lin[1] + b[0] * lin[2]
            Y = r[1] * lin[0] + g[1] * lin[1] + b[1] * lin[2]
            Z = r[2] * lin[0] + g[2] * lin[1] + b[2] * lin[2]
            return xyz_d50_a_rgb(X, Y, Z)
        if self.espacio == 'CMYK':
            lut = a2b if a2b is not None else self.a2b
            return self._pcs_a_rgb(lut.aplicar(comps))
        if self.espacio == 'LAB':
            vals = list(comps[:3]) + [0.0] * 3
            lut = a2b if a2b is not None else self.a2b
            if lut is not None:
                return self._pcs_a_rgb(lut.aplicar(vals[:3]))
            L = vals[0] * 100.0
            a = vals[1] * 255.0 - 128.0
            b = vals[2] * 255.0 - 128.0
            return xyz_d50_a_rgb(*lab_a_xyz(L, a, b))
        lut = a2b if a2b is not None else self.a2b
        return self._pcs_a_rgb(lut.aplicar(comps))


def perfil_icc_desde_bytes(datos, **kw):
    """Atajo publico: devuelve `PerfilICC` (nunca lanza por datos malos)."""
    return PerfilICC(datos, **kw)


class ICCBased(EspacioColor):
    """Espacio /ICCBased: transforma con el perfil ICC real o degrada al alt.

    `n` es /N del stream (1 Gray, 3 RGB, 4 CMYK).  Acepta un `perfil`
    (`PerfilICC` o callable componentes->RGB) o `datos` ICC.  Si el perfil no
    es soportado, es demasiado grande o falla, `resolver` usa el espacio
    `/Alternate` (o el Device* heuristico por N) sin lanzar.
    """

    def __init__(self, n=3, datos=None, alternativo=None, nombre='ICCBased',
                 perfil=None, inicial=None):
        try:
            self.n = int(n)
        except (TypeError, ValueError):
            self.n = 3
        if self.n < 1:
            self.n = 1
        elif self.n > 4:
            # N>4 no tiene espacio alternativo estandar: se documenta gray/RGB
            self.n = min(self.n, 4)
        self.ncomp = self.n
        if isinstance(alternativo, EspacioColor):
            self.alternativo = alternativo
        elif alternativo is not None:
            try:
                self.alternativo = espacio_desde_recurso(alternativo)
            except Exception:
                self.alternativo = None
        else:
            self.alternativo = None
        if self.alternativo is None:
            self.alternativo = {
                1: DeviceGray, 4: DeviceCMYK, 3: DeviceRGB,
                2: DeviceRGB,
            }.get(self.n, DeviceRGB)()
        if perfil is not None:
            self.perfil = perfil
        elif datos is not None:
            self.perfil = PerfilICC(datos)
        else:
            self.perfil = None
        self.datos_icc = bytes(datos) if isinstance(datos, (bytes, bytearray)) \
            and len(datos) <= MAX_ICC_BYTES else None
        self.tipo_id = {1: 0, 3: 1, 4: 2}.get(self.n, self.alternativo.tipo_id)
        if inicial is None:
            inicial = self.alternativo.color_inicial() if self.n == 4 \
                else (0.0,) * self.n
        super().__init__(nombre, inicial)
        self.hival = 255

    @property
    def soportado(self):
        if callable(self.perfil) and not isinstance(self.perfil, PerfilICC):
            return True
        return isinstance(self.perfil, PerfilICC) and self.perfil.soportado

    def _comps(self, componentes):
        comps = list(componentes) + [0.0] * self.n
        return comps[:self.n]

    def resolver(self, componentes, intencion=None):
        comps = self._comps(componentes)
        if self.soportado:
            try:
                if isinstance(self.perfil, PerfilICC):
                    if self.perfil.n == self.n:
                        if intencion is not None:
                            return self.perfil.a_rgb(comps, intencion=intencion)
                        return self.perfil.a_rgb(comps)
                else:
                    rgb = self.perfil(comps)
                    if isinstance(rgb, (tuple, list)) and len(rgb) >= 3:
                        return tuple(int(v) & 255 for v in rgb[:3])
            except Exception:
                pass
        return self.alternativo.resolver(comps)

    def resolver_bytes(self, componentes_bytes):
        """Atajo para LUT: componentes en bytes 0..255."""
        return self.resolver([int(v) / 255.0 for v in componentes_bytes])


class DeviceGray(EspacioColor):
    tipo_id = 0
    ncomp = 1

    def __init__(self, nombre='DeviceGray'):
        super().__init__(nombre, (0.0,))

    def resolver(self, componentes):
        v = comp_a_byte(componentes[0] if componentes else 0.0)
        return (v, v, v)


class DeviceRGB(EspacioColor):
    tipo_id = 1
    ncomp = 3

    def __init__(self, nombre='DeviceRGB'):
        super().__init__(nombre, (0.0, 0.0, 0.0))

    def resolver(self, componentes):
        comps = list(componentes) + [0.0, 0.0, 0.0]
        return tuple(comp_a_byte(comps[i]) for i in range(3))


class DeviceCMYK(EspacioColor):
    tipo_id = 2
    ncomp = 4

    def __init__(self, nombre='DeviceCMYK'):
        super().__init__(nombre, (0.0, 0.0, 0.0, 1.0))

    def resolver(self, componentes):
        comps = list(componentes) + [0.0, 0.0, 0.0, 1.0]
        c, m, y, k = (comp_a_byte(comps[i]) for i in range(4))
        return ca.cmyk_a_rgb(c, m, y, k)


class Indexed(EspacioColor):
    tipo_id = 3
    ncomp = 1

    def __init__(self, base, hival: int, lookup: bytes, nombre='Indexed'):
        super().__init__(nombre, (0.0,))
        # `base` puede ser nombre Device*/cadena o un EspacioColor ya resuelto
        # (p.ej. ICCBased/CalRGB/Lab/Separation): las entradas de la paleta se
        # convierten con el resolutor real de la base.
        if isinstance(base, EspacioColor):
            self.base_esp = base
            self.base = base.nombre
        else:
            if isinstance(base, (list, tuple)):
                self.base_esp = espacio_desde_recurso(base)
                self.base = getattr(self.base_esp, 'nombre', 'DeviceRGB')
            else:
                texto = base.decode('latin-1', 'ignore') if isinstance(
                    base, bytes) else str(base)
                texto = texto.lstrip('/')
                self.base_esp = espacio_device(texto)
                if self.base_esp is None:
                    self.base_esp = DeviceRGB()
                self.base = texto
        if not isinstance(base, EspacioColor) and not isinstance(base, (list, tuple)):
            self.base = str(self.base).replace('Device', '') if isinstance(
                self.base, str) else self.base
        nbase = max(1, int(getattr(self.base_esp, 'ncomp', 3)))
        self.base_ncomp = nbase
        self.hival = max(0, min(255, int(hival)))
        if isinstance(lookup, str):
            lookup = lookup.encode('latin-1', 'ignore')
        elif isinstance(lookup, memoryview):
            lookup = bytes(lookup)
        elif not isinstance(lookup, (bytes, bytearray)):
            lookup = bytes(int(v) & 255 for v in lookup) if isinstance(
                lookup, (list, tuple)) else b''
        lookup = bytes(lookup)
        self.paleta = [(0, 0, 0)] * 256
        for i in range(self.hival + 1):
            trozo = lookup[i * nbase:(i + 1) * nbase]
            if len(trozo) < nbase:
                trozo = trozo + b'\x00' * (nbase - len(trozo))
            try:
                rgb = self.base_esp.resolver_lookup_bytes(trozo)
            except Exception:
                rgb = (0, 0, 0)
            self.paleta[i] = tuple(int(c) & 255 for c in rgb[:3])
        ultimo = self.paleta[self.hival]
        for i in range(self.hival + 1, 256):
            self.paleta[i] = ultimo

    def resolver(self, componentes):
        idx = componentes[0] if componentes else 0
        try:
            i = int(round(float(idx)))
        except (TypeError, ValueError):
            i = 0
        i = max(0, min(self.hival, i))
        return self.paleta[i]

    def tabla_rgb(self):
        return self.tipo_id, [tuple(c) for c in self.paleta], self.hival


class Separation(EspacioColor):
    tipo_id = 4
    ncomp = 1

    def __init__(self, lut, nombre='Separation', inicial=(1.0,),
                 alternativo=None, tinte=None):
        super().__init__(nombre, inicial)
        self.alternativo = alternativo
        self.tinte = tinte
        if isinstance(lut, ca.LUTMultidimensional):
            # No es lo normal para Separation (1 componente): se admite por
            # interoperabilidad y se resuelve por la tabla cuantizada.
            self.lut_md = lut
            self.lut = [lut.resolver_bytes([i]) for i in range(256)]
        else:
            self.lut_md = None
            self.lut = [tuple(int(c) & 255 for c in col[:3]) for col in lut]
            assert len(self.lut) == 256, 'la LUT de tinta debe tener 256 entradas'

    def resolver(self, componentes):
        t = comp_a_byte(componentes[0] if componentes else 1.0)
        return self.lut[t]

    def tabla_rgb(self):
        return self.tipo_id, [tuple(c) for c in self.lut], 255


class DeviceN(EspacioColor):
    tipo_id = 5

    def __init__(self, nombres, lut, nombre='DeviceN', inicial=None,
                 alternativo=None, tinte=None, lut_md=None):
        self.nombres = tuple(nombres)
        # Numero real de tintas (hasta 8 en este modelo; PDF admite mas, se
        # recorta y se documenta la degradacion).
        self.ncomp = max(1, min(8, len(self.nombres)))
        if inicial is None:
            inicial = (1.0,) * self.ncomp
        super().__init__(nombre, inicial)
        self.alternativo = alternativo
        self.tinte = tinte
        self.lut_md = lut_md
        if lut_md is None and isinstance(lut, ca.LUTMultidimensional):
            lut_md = lut
            self.lut_md = lut
        if lut_md is not None:
            self.lut = None
        else:
            self.lut = [tuple(int(c) & 255 for c in col[:3]) for col in lut]
            assert len(self.lut) == 256

    def resolver(self, componentes):
        comps = list(componentes) + [1.0] * self.ncomp
        if self.lut_md is not None:
            # LUT N-dimensional cuantizada (misma regla que el emisor BF).
            return self.lut_md.resolver(comps[:self.ncomp])
        if all(str(n) in ('All', 'None') for n in self.nombres):
            return self.lut[comp_a_byte(comps[0])]
        # Compatibilidad: LUT 1D sobre la primera tinta cuando ncomp==1 o el
        # llamante entrego una LUT 1D (documentado).
        return self.lut[comp_a_byte(comps[0])]

    def tabla_rgb(self):
        return self.tipo_id, None if self.lut is None else [
            tuple(c) for c in self.lut], 255


class Lab(EspacioColor):
    """CIE L*a*b* (D50) convertido exacto a sRGB 8 bits recto.

    Componentes PDF: L* 0..100 y a*,b* segun /Range (por defecto -100..100).
    La transformacion L*a*b* -> XYZ D50 -> sRGB lineal (matriz Bradford D50
    fijada por la especificacion sRGB) -> companding es exacta por pixel
    (`resolver`), y se ofrece ademas `a_xyz` y la tabla acotada para BF via
    `preparar_plan_color` (cuantizada, ver `LUTMultidimensional`).
    """

    tipo_id = 1
    ncomp = 3

    def __init__(self, nombre='Lab', params=None, inicial=None):
        self.params = _dic_params(params)
        super().__init__(nombre, (0.0, 0.0, 0.0) if inicial is None else inicial)
        wp = _param_pdf(self.params, 'WhitePoint')
        if isinstance(wp, (list, tuple)) and len(wp) >= 3:
            self.wn = tuple(float(wp[i]) for i in range(3))
            if any(v <= 0 or v != v for v in self.wn):
                self.wn = (0.96422, 1.0, 0.82521)
        else:
            self.wn = (0.96422, 1.0, 0.82521)
        rng = _param_pdf(self.params, 'Range')
        try:
            if isinstance(rng, (list, tuple)) and len(rng) >= 4:
                self.range = [float(v) for v in rng[:4]]
            else:
                self.range = [-100.0, 100.0, -100.0, 100.0]
        except (TypeError, ValueError):
            self.range = [-100.0, 100.0, -100.0, 100.0]
        self.limites = (0.0, 100.0, self.range[0], self.range[1],
                        self.range[2], self.range[3])

    def _componentes(self, componentes):
        comps = list(componentes) + [0.0, 0.0, 0.0]
        sal = []
        for i in range(3):
            lo, hi = self.limites[2 * i], self.limites[2 * i + 1]
            try:
                f = float(comps[i])
            except (TypeError, ValueError):
                f = 0.0
            if f != f:
                f = 0.0
            sal.append(max(lo, min(hi, f)))
        return sal

    def a_xyz(self, componentes):
        L, a, b = self._componentes(componentes)
        return lab_a_xyz(L, a, b, self.wn)

    def a_rgb(self, componentes):
        return xyz_d50_a_rgb(*self.a_xyz(componentes))

    def resolver(self, componentes):
        return self.a_rgb(componentes)

    def resolver_lookup_bytes(self, datos):
        """Paleta Indexed con base Lab: L* 0..100 y a*/b* segun /Range.

        La especificacion codifica los bytes de la paleta Lab como L* = b*100/255
        y a*,b* = lo + b*(hi-lo)/255 (no como 0..1).
        """
        d = list(datos) + [0, 0, 0]
        L = d[0] * 100.0 / 255.0
        r0, r1, r2, r3 = self.range[:4]
        a = r0 + d[1] / 255.0 * (r1 - r0)
        b = r2 + d[2] / 255.0 * (r3 - r2)
        return self.resolver([L, a, b])

    def normalizar_componentes(self, componentes):
        """Lab PDF (L* 0..100, a*/b* en /Range) -> fracciones 0..1 uniformes."""
        comps = list(componentes) + [0.0, 0.0, 0.0]
        L, a, b = self._componentes(comps[:3])
        r0, r1, r2, r3 = self.range[:4]
        return (max(0.0, min(1.0, L / 100.0)),
                max(0.0, min(1.0, (a - r0) / (r1 - r0) if r1 != r0 else 0.0)),
                max(0.0, min(1.0, (b - r2) / (r3 - r2) if r3 != r2 else 0.0)))

    def desnormalizar_componentes(self, norm):
        """Fracciones 0..1 uniformes -> L* 0..100 y a*/b* en /Range."""
        n = list(norm) + [0.0, 0.0, 0.0]
        r0, r1, r2, r3 = self.range[:4]
        return (max(0.0, min(1.0, float(n[0]))) * 100.0,
                r0 + max(0.0, min(1.0, float(n[1]))) * (r1 - r0),
                r2 + max(0.0, min(1.0, float(n[2]))) * (r3 - r2))


class PatronEspacio(EspacioColor):
    """Espacio /Pattern: coloreado (sin base) o no coloreado con /Base.

    En un patron no coloreado (`/Pattern /DeviceCMYK`) los componentes de
    `scn` se expresan en el espacio base; `base` guarda ese EspacioColor y
    `ncomp` sus componentes.  El color final lo pinta el patron (patron de
    teselado o sombreado), no `resolver` (devuelve negro como neutro).
    """

    tipo_id = 6

    def __init__(self, nombre='Pattern', base=None):
        if isinstance(base, EspacioColor):
            self.base = base
        elif base is not None and not (isinstance(base, (list, tuple)) and
                                       base and str(base[0]).lstrip('/') == 'Pattern'):
            try:
                self.base = espacio_desde_recurso(base)
            except Exception:
                self.base = None
        else:
            self.base = None
        self.ncomp = self.base.ncomp if self.base is not None else 3
        super().__init__(nombre, (0.0,) * self.ncomp)

    def resolver(self, componentes):
        if self.base is not None and componentes:
            try:
                return self.base.resolver(componentes)
            except Exception:
                pass
        return (0, 0, 0)


class EspacioHeuristico(EspacioColor):
    """CalGray/CalRGB/Lab/ICCBased reducidos a Gray/RGB/CMYK por heuristica."""

    def __init__(self, nombre, base: EspacioColor):
        self.base = base
        self.tipo_id = base.tipo_id
        self.ncomp = base.ncomp
        super().__init__(nombre, base.inicial)

    def resolver(self, componentes):
        return self.base.resolver(componentes)


def espacio_device(nombre: str) -> Optional[EspacioColor]:
    n = nombre.replace('/', '')
    if n in ('DeviceGray', 'G'):
        return DeviceGray('DeviceGray')
    if n in ('DeviceRGB', 'RGB'):
        return DeviceRGB('DeviceRGB')
    if n in ('DeviceCMYK', 'CMYK'):
        return DeviceCMYK('DeviceCMYK')
    return None


def _inferir_n_icc(objeto, datos=None):
    """Deduce /N (1/3/4) de un descriptor ICCBased o de la cabecera ICC."""
    if isinstance(objeto, dict):
        try:
            return int(_param_pdf(objeto, 'N', defecto=3))
        except (TypeError, ValueError):
            return 3
    if isinstance(datos, (bytes, bytearray)) and len(datos) >= 20:
        esp = bytes(datos[16:20]).decode('latin1').strip().upper()
        if esp == 'GRAY':
            return 1
        if esp == 'CMYK':
            return 4
        if esp in ('RGB', 'LAB'):
            return 3
    return 3


def _describir_icc(objeto, nombre='espacio'):
    """Normaliza las formas admitidas de un descriptor /ICCBased.

    Formas: ['ICCBased','/N',n] (historica), ['ICCBased','/N',n,datos,alt],
    ['ICCBased', n, datos, alt], ['ICCBased', datos, alt], dict con N/datos.
    Devuelve (n, datos_bytes_o_None, alternativo_descriptor_o_None).
    """
    n = None
    datos = None
    alt = None
    if isinstance(objeto, dict):
        try:
            n = int(_param_pdf(objeto, 'N', defecto=3))
        except (TypeError, ValueError):
            n = 3
        datos = _param_pdf(objeto, 'datos', 'Data', 'stream')
        alt = _param_pdf(objeto, 'Alternate', 'alternativo')
    elif isinstance(objeto, (list, tuple)):
        objs = list(objeto)
        if len(objs) >= 2:
            v1 = objs[1]
            if isinstance(v1, str) and v1.lstrip('/') == 'N':
                if len(objs) >= 3:
                    try:
                        n = int(objs[2])
                    except (TypeError, ValueError):
                        n = None
                if len(objs) >= 4:
                    datos = objs[3]
                if len(objs) >= 5:
                    alt = objs[4]
            elif isinstance(v1, (bytes, bytearray)):
                datos = bytes(v1)
                if len(objs) >= 3:
                    alt = objs[2]
            elif isinstance(v1, (list, tuple)) and v1 and str(v1[0]).lstrip('/') == 'N':
                if len(objs) >= 3:
                    try:
                        n = int(objs[2])
                    except (TypeError, ValueError):
                        n = None
            else:
                # ['ICCBased', n, datos, alt] o ['ICCBased', dict, alt]
                if isinstance(v1, (int, float)):
                    n = int(v1)
                    if len(objs) >= 3:
                        datos = objs[2]
                    if len(objs) >= 4:
                        alt = objs[3]
                elif isinstance(v1, dict):
                    d = _dic_params(v1)
                    n = int(d.get('N', 3)) if str(d.get('N', 3)).lstrip('-').isdigit() else 3
                    datos = d.get('datos') or d.get('Data')
                    alt = d.get('Alternate')
    if isinstance(alt, dict):
        alt = _dic_params(alt)
    if isinstance(datos, memoryview):
        datos = bytes(datos)
    if not isinstance(datos, (bytes, bytearray)):
        datos = None
    else:
        datos = bytes(datos)
    if n is None:
        n = _inferir_n_icc(objeto, datos)
    # Si los datos son un perfil real con espacio conocido, mandan sobre /N
    # solo si /N no venia explicito (evita perfiles con cabecera rara).
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = 3
    if n not in (1, 3, 4, 2):
        # PDF permite N arbitrario, pero solo 1/3/4 tienen alternativa directa
        pass
    return n, datos, alt


def _alt_es_descriptor(alt):
    if isinstance(alt, EspacioColor):
        return alt
    try:
        return espacio_desde_recurso(alt)
    except Exception:
        return None


def _niveles_md(ncomp, cap=MAX_LUT_MD_DEFAULT, niveles=None):
    """Niveles potencia de dos por dimension con prod <= cap."""
    if niveles is not None:
        if isinstance(niveles, int):
            niveles = [niveles] * ncomp
        niveles = [int(n) for n in niveles]
        if len(niveles) != ncomp:
            raise ValueError('niveles_md debe tener %d entradas' % ncomp)
        prod = 1
        for n in niveles:
            if n not in (2, 4, 8, 16):
                raise ValueError('cada nivel de LUT debe ser 2, 4, 8 o 16')
            prod *= n
        if prod > MAX_LUT_MD_MUESTRAS or prod > cap:
            raise ValueError('LUT multidimensional demasiado grande')
        return niveles
    cap = min(int(cap), MAX_LUT_MD_MUESTRAS)
    for cand in (16, 8, 4, 2):
        if cand ** ncomp <= cap:
            return [cand] * ncomp
    return [2] * ncomp


def _evaluar_funcion_color(objeto, entradas, resolver=None):
    """Evalua una funcion PDF (FunctionType 0/2/3/4) o callable.

    Intenta `lector.FuncionPDF` (que ya resuelve referencias/streams con el
    resolver y aplica presupuesto de robustez a Type 4); si no esta disponible
    admite callables y diccionarios Type 2 simples.  Devuelve lista de floats.
    """
    if callable(objeto):
        try:
            v = objeto(list(entradas))
        except TypeError:
            v = objeto(entradas[0] if len(entradas) == 1 else entradas)
        if isinstance(v, (int, float)):
            v = [v]
        return [float(x) for x in v]
    if isinstance(objeto, dict) and str(objeto.get('FunctionType', '')).lstrip('/') == '2' \
            and 'C0' in objeto and 'C1' in objeto:
        # Atajo Type 2 sin depender de lector (util en pruebas aisladas)
        x = float(entradas[0]) if entradas else 0.0
        try:
            n = float(objeto.get('N', 1))
        except (TypeError, ValueError):
            n = 1.0
        c0 = list(objeto.get('C0', [0.0]))
        c1 = list(objeto.get('C1', [1.0]))
        c0 = [float(v) for v in c0]
        c1 = [float(v) for v in c1]
        k = max(len(c0), len(c1))
        c0 += [0.0] * (k - len(c0))
        c1 += [0.0] * (k - len(c1))
        p = 1.0 if n == 0 else x ** n
        return [a + p * (b - a) for a, b in zip(c0, c1)]
    try:
        import lector as _L
        fn = _L.FuncionPDF(objeto, resolver)
        vals = fn.evaluar(list(entradas))
        if getattr(fn, 'omitida', False):
            raise RuntimeError('FuncionPDF omitida')
        return [float(v) for v in vals]
    except Exception:
        raise ValueError('no se pudo evaluar la funcion de color')


def _rgb_desde_alternativo(alt_esp, vals):
    """Componentes alternativas 0..1 -> RGB bytes con el espacio alt."""
    try:
        return tuple(int(c) & 255 for c in alt_esp.resolver(vals)[:3])
    except Exception:
        return (0, 0, 0)


def _espacio_alt_para(alt, n=3):
    if isinstance(alt, EspacioColor):
        return alt
    if alt is not None:
        try:
            return espacio_desde_recurso(alt)
        except Exception:
            pass
    return {1: DeviceGray, 4: DeviceCMYK}.get(n, DeviceRGB)()


def construir_lut_tinta(tint, alternativo='DeviceRGB', ncomp=1, resolver=None,
                        paradas=256, niveles_md=None, cap_md=MAX_LUT_MD_DEFAULT):
    """Muestrea un tintTransform Separation/DeviceN.

    - ncomp == 1: LUT de `paradas` (256) tuplas RGB exactas; el indice es la
      componente cuantizada con `comp_a_byte` (t = i/255).
    - ncomp > 1: `LUTMultidimensional` RGB de niveles acotados (por defecto
      16^2, 16^3, 8^4... con prod <= cap_md).  Se evalua la funcion en cada
      punto de rejilla q/(niveles-1) y se convierte con el espacio alternativo
      real (Device, ICCBased, CalRGB, Lab...).
    Acepta `tint` callable (1D: t->RGB bytes; N-D: lista->RGB bytes), lista
    256 RGB precomputada, `LUTMultidimensional`, o funcion PDF.
    """
    alt_esp = _espacio_alt_para(alternativo, 3)
    # Ya construida
    if isinstance(tint, ca.LUTMultidimensional):
        return tint
    if ncomp <= 1:
        if isinstance(tint, (list, tuple)) and len(tint) >= paradas:
            return [tuple(int(c) & 255 for c in col[:3])
                    for col in tint[:paradas]]
        if callable(tint):
            lut = []
            for i in range(paradas):
                t = i / float(paradas - 1)
                try:
                    v = tint(t)
                    if isinstance(v, (int, float)):
                        v = [v]
                    lut.append(tuple(max(0, min(255, int(float(c) + 0.5)))
                                     for c in list(v)[:3]))
                except Exception:
                    g = int(round(255.0 * (1.0 - t)))
                    lut.append((g, g, g))
            return lut
        lut = []
        for i in range(paradas):
            t = i / float(paradas - 1)
            try:
                vals = _evaluar_funcion_color(tint, [t], resolver)
                lut.append(_rgb_desde_alternativo(alt_esp, vals))
            except Exception:
                lut.append((int(round(255.0 * (1.0 - t))),) * 3)
        return lut
    # Multidimensional
    niveles = _niveles_md(ncomp, cap=cap_md, niveles=niveles_md)
    if isinstance(tint, (list, tuple)) and len(tint) == 1 and isinstance(
            tint[0], ca.LUTMultidimensional):
        return tint[0]
    datos = bytearray()
    total = 1
    for n in niveles:
        total *= n
    strides = []
    ac = 1
    for n in niveles:
        strides.append(ac)
        ac *= n
    for idx in range(total):
        qs = [(idx // strides[i]) % niveles[i] for i in range(ncomp)]
        tvals = [q / float(niveles[i] - 1) if niveles[i] > 1 else 0.0
                 for i, q in enumerate(qs)]
        try:
            if callable(tint):
                if ncomp == 1:
                    v = tint(tvals[0])
                else:
                    try:
                        v = tint(list(tvals))
                    except TypeError:
                        v = tint(*tvals)
                        if not isinstance(v, (list, tuple)):
                            v = [v]
                if isinstance(v, (int, float)):
                    v = [v]
                rgb = tuple(max(0, min(255, int(float(c) + 0.5)))
                            for c in list(v)[:3])
            else:
                vals = _evaluar_funcion_color(tint, tvals, resolver)
                rgb = _rgb_desde_alternativo(alt_esp, vals)
        except Exception:
            # degradacion limpia: gris inverso del primer componente
            g = int(round(255.0 * (1.0 - tvals[0])))
            rgb = (g, g, g)
        if len(rgb) < 3:
            rgb = tuple(rgb) + (0,) * (3 - len(rgb))
        datos.extend(rgb[:3])
    return ca.LUTMultidimensional(niveles, bytes(datos))


def espacio_desde_lista(objeto, nombre='espacio', resolver=None,
                        evaluar_funcion=None):
    """Crea un EspacioColor desde una lista/dict estilo objeto PDF ya parseada.

    Soporta Device*, Indexed (con base simple o compuesta: ICC/Cal/Lab/...),
    Separation y DeviceN (tintTransform FunctionType 0/2/3/4 o callable; LUT
    1D de 256 o LUT multidimensional acotada), ICCBased real (bytes ICC,
    /Alternate, o heuristico por /N si no hay perfil), CalGray/CalRGB exactos,
    Lab D50 y Pattern (con base opcional).  `resolver` y `evaluar_funcion` son
    opcionales para resolver referencias dentro de funciones PDF.
    """
    if isinstance(objeto, EspacioColor):
        return objeto
    if isinstance(objeto, bytes):
        objeto = objeto.decode('latin-1', 'ignore')
    if isinstance(objeto, str):
        esp = espacio_device(objeto)
        if esp is not None:
            return esp
        raise ValueError('espacio suelto desconocido: %r' % (objeto,))
    if not isinstance(objeto, (list, tuple)) or not objeto:
        raise ValueError('espacio de color invalido: %r' % (objeto,))
    cab = objeto[0]
    if isinstance(cab, bytes):
        cab = cab.decode('latin-1', 'ignore')
    cab = str(cab).lstrip('/')
    if cab in ('DeviceGray', 'G', 'DeviceRGB', 'RGB', 'DeviceCMYK', 'CMYK'):
        base = objeto if len(objeto) == 1 else objeto[1:4]
        if cab in ('DeviceGray', 'G'):
            return DeviceGray('DeviceGray')
        if cab in ('DeviceRGB', 'RGB'):
            return DeviceRGB('DeviceRGB')
        return DeviceCMYK('DeviceCMYK')
    if cab in ('Indexed', 'I'):
        if len(objeto) < 4:
            raise ValueError('Indexed incompleto')
        base = objeto[1]
        if isinstance(base, EspacioColor):
            base_esp = base
        elif isinstance(base, str):
            b = base.lstrip('/')
            base_esp = espacio_device(b)
            if base_esp is None:
                raise ValueError('base Indexed no soportada: %r' % (base,))
        elif isinstance(base, (list, tuple)):
            base_esp = espacio_desde_recurso(base, nombre=nombre + '.base')
        else:
            base_esp = espacio_desde_lista(base, nombre=nombre + '.base')
        try:
            hival = int(objeto[2])
        except (TypeError, ValueError):
            hival = 0
        lookup = objeto[3]
        if isinstance(lookup, memoryview):
            lookup = bytes(lookup)
        return Indexed(base_esp, hival, lookup, nombre=nombre)
    if cab in ('Separation', 'DeviceN'):
        if cab == 'Separation':
            if len(objeto) < 4:
                raise ValueError('Separation incompleto')
            nombres = [objeto[1]]
            alt_raw = objeto[2]
            toldes = objeto[3]
        else:
            if len(objeto) < 4:
                raise ValueError('DeviceN incompleto')
            crudos = objeto[1]
            if isinstance(crudos, (list, tuple)):
                nombres = list(crudos)
            else:
                nombres = [crudos]
            alt_raw = objeto[2]
            toldes = objeto[3]
            if len(nombres) > 8:
                nombres = nombres[:8]
        ncomp = max(1, len(nombres))
        alt_esp = _espacio_alt_para(alt_raw, 3)
        lut = None
        lut_md = None
        if isinstance(toldes, ca.LUTMultidimensional):
            lut_md = toldes
        elif isinstance(toldes, (list, tuple)) and len(toldes) >= 256 and \
                ncomp == 1 and not isinstance(toldes[0], (list, tuple)):
            lut = [tuple(int(c) & 255 for c in col[:3]) for col in toldes]
        else:
            # Si es una LUT 1D precomputada y ncomp==1
            if ncomp == 1 and isinstance(toldes, (list, tuple)) and \
                    len(toldes) == 256 and isinstance(toldes[0], (list, tuple)):
                lut = [tuple(int(c) & 255 for c in col[:3]) for col in toldes]
            elif ncomp == 1 and isinstance(toldes, (list, tuple)) and \
                    len(toldes) == 256:
                lut = [tuple(int(c) & 255 for c in col[:3]) for col in toldes]
            else:
                # Funcion PDF: si hay evaluar_funcion del llamante y no es
                # callable/lista, usarla; si no, evaluador interno.
                fn = toldes
                if evaluar_funcion is not None and not callable(toldes):
                    # Adaptador: el llamante puede pasar (func, comps)->lista
                    class _Adapt:
                        def __call__(self, comps):
                            return evaluar_funcion(fn, comps)
                    # Solo para 1D evitamos romper la semantica de LUT:
                    # construir_lut_tinta llama callable(t)->bytes (para 1D
                    # interpretaria bytes); se usa el camino directo abajo.
                    fn = toldes
                try:
                    if ncomp == 1:
                        if callable(toldes) and not isinstance(toldes, dict):
                            lut = construir_lut_tinta(toldes, alt_esp, 1,
                                                      resolver)
                        else:
                            lut = []
                            for i in range(256):
                                t = i / 255.0
                                vals = _evaluar_funcion_color(toldes, [t],
                                                              resolver)
                                lut.append(_rgb_desde_alternativo(alt_esp,
                                                                  vals))
                        # Si evaluar_funcion del llamante devuelve RGB directo,
                        # se respeta cuando no es callable ni dict PDF.
                        if evaluar_funcion is not None and \
                                not callable(toldes) and \
                                not (isinstance(toldes, dict) and
                                     'FunctionType' in toldes):
                            lut = []
                            for i in range(256):
                                out = evaluar_funcion(toldes, [i / 255.0])
                                if isinstance(out, (int, float)):
                                    out = [out]
                                lut.append(tuple(int(c) & 255
                                                 for c in list(out)[:3]))
                    else:
                        if isinstance(toldes, dict) and 'FunctionType' in toldes:
                            lut_md = construir_lut_tinta(
                                toldes, alt_esp, ncomp, resolver)
                        elif callable(toldes):
                            lut_md = construir_lut_tinta(
                                toldes, alt_esp, ncomp, resolver)
                        else:
                            lut_md = construir_lut_tinta(
                                toldes, alt_esp, ncomp, resolver)
                except Exception:
                    # Degradacion documentada: rampa gris inversa si no se
                    # puede evaluar la funcion (p. ej. Type 4 gigante)
                    if ncomp == 1:
                        lut = [(255 - i, 255 - i, 255 - i) for i in range(256)]
                    else:
                        niveles = _niveles_md(ncomp)
                        datos = bytearray()
                        total = 1
                        for n in niveles:
                            total *= n
                        for idx in range(total):
                            g = (idx * 255) // max(1, total - 1)
                            datos.extend((g, g, g))
                        lut_md = ca.LUTMultidimensional(niveles, bytes(datos))
        if cab == 'Separation':
            return Separation(lut if lut_md is None else lut_md,
                              nombre=nombre, alternativo=alt_esp,
                              tinte=toldes)
        return DeviceN(nombres, lut if lut_md is None else [tuple([0, 0, 0])] * 256,
                       nombre=nombre, alternativo=alt_esp, tinte=toldes,
                       lut_md=lut_md)
    if cab == 'ICCBased':
        n, datos, alt_obj = _describir_icc(objeto, nombre)
        alt_esp = None
        if alt_obj is not None:
            alt_esp = _alt_es_descriptor(alt_obj)
        perfil = PerfilICC(datos) if datos else None
        if perfil is not None and getattr(perfil, 'ok', False) and \
                perfil.soportado and perfil.n in (1, 3, 4):
            n = perfil.n
        return ICCBased(n, datos=datos, alternativo=alt_esp, nombre=nombre,
                        perfil=perfil)
    if cab == 'CalGray':
        params = objeto[1] if len(objeto) >= 2 and isinstance(objeto[1], dict) \
            else (_dic_params(objeto[1]) if len(objeto) >= 2 else {})
        return CalGray(nombre, params)
    if cab == 'CalRGB':
        params = objeto[1] if len(objeto) >= 2 and isinstance(objeto[1], dict) \
            else (_dic_params(objeto[1]) if len(objeto) >= 2 else {})
        return CalRGB(nombre, params)
    if cab == 'Lab':
        params = objeto[1] if len(objeto) >= 2 and isinstance(objeto[1], dict) \
            else {}
        return Lab(nombre, params)
    if cab in ('Pattern', 'P'):
        base = objeto[1] if len(objeto) >= 2 else None
        return PatronEspacio(nombre, base)
    raise ValueError('espacio de color no soportado: %r' % (cab,))


def _resolver_objeto_color(objeto, resolver):
    if resolver is None:
        return objeto
    if hasattr(resolver, 'resolver'):
        try:
            return resolver.resolver(objeto)
        except Exception:
            return objeto
    return objeto


def espacio_desde_recurso(objeto, resolver=None, evaluar_funcion=None,
                          nombre='espacio'):
    """Convierte un ColorSpace PDF (nombre, array o descriptor normalizado).

    Acepta las formas que devuelve `pdfparse.ResolvedorRecursos.colorspace`:
    nombres Device/G/RGB/CMYK, arrays Indexed/Separation/DeviceN/ICCBased/
    CalGray/CalRGB/Lab/Pattern y diccionarios de parametros.  Resuelve en
    runtime el perfil ICC real (o degrada al alternativo), los tintTransform
    1D/N-D (con `resolver` para FuncionPDF) y las bases compuestas de Indexed.
    """
    objeto = _resolver_objeto_color(objeto, resolver)
    if isinstance(objeto, EspacioColor):
        return objeto
    if isinstance(objeto, bytes):
        objeto = objeto.decode('latin-1', 'ignore')
    if isinstance(objeto, str):
        return espacio_desde_lista(objeto, nombre=nombre, resolver=resolver)
    if isinstance(objeto, dict):
        # Diccionario suelto: descriptor ICC o diccionario Lab/Cal*
        if 'N' in objeto or 'datos' in objeto or 'FunctionType' not in objeto:
            if 'N' in objeto or 'datos' in objeto:
                return espacio_desde_lista(['ICCBased', objeto], nombre=nombre,
                                           resolver=resolver,
                                           evaluar_funcion=evaluar_funcion)
        return Lab(nombre, objeto)
    if not isinstance(objeto, (list, tuple)) or not objeto:
        raise ValueError('ColorSpace invalido: %r' % (objeto,))
    cab = objeto[0]
    if isinstance(cab, bytes):
        cab = cab.decode('latin-1', 'ignore')
    cab = str(cab).lstrip('/')
    obj = list(objeto)
    if cab == 'ICCBased' and len(obj) >= 2:
        n, datos, alt_obj = _describir_icc(obj, nombre)
        alt_esp = None
        if alt_obj is not None:
            alt_esp = _alt_es_descriptor(alt_obj)
        perfil = PerfilICC(datos) if datos else None
        return ICCBased(n, datos=datos, alternativo=alt_esp, nombre=nombre,
                        perfil=perfil)
    if cab == 'Lab' and len(obj) >= 2:
        params = _resolver_objeto_color(obj[1], resolver)
        if hasattr(params, 'dic'):
            params = params.dic
        if isinstance(params, dict):
            params = {str(k).lstrip('/'): _resolver_objeto_color(v, resolver)
                      if not isinstance(v, (list, tuple)) else
                      [_resolver_objeto_color(x, resolver) for x in v]
                      for k, v in params.items()}
        return Lab(nombre, params if isinstance(params, dict) else {})
    if cab in ('CalGray', 'CalRGB'):
        params = _resolver_objeto_color(obj[1], resolver) if len(obj) > 1 else {}
        if hasattr(params, 'dic'):
            params = params.dic
        if isinstance(params, dict):
            params = {str(k).lstrip('/'): _resolver_objeto_color(v, resolver)
                      if not isinstance(v, (list, tuple)) else
                      [_resolver_objeto_color(x, resolver) for x in v]
                      for k, v in params.items()}
        return espacio_desde_lista([cab, params if isinstance(params, dict)
                                    else {}], nombre=nombre)
    if cab in ('Separation', 'DeviceN'):
        idx = 3
        if len(obj) > idx:
            alt = _resolver_objeto_color(obj[idx - 1], resolver)
            toldes = _resolver_objeto_color(obj[idx], resolver)
            if isinstance(alt, str):
                alt_d = alt.lstrip('/')
            elif isinstance(alt, dict) and 'N' in alt:
                alt_d = ['ICCBased', alt]
            elif isinstance(alt, (list, tuple)):
                alt_d = list(alt)
            else:
                alt_d = 'DeviceRGB'
            obj[idx - 1] = alt_d
            if not callable(toldes) and not isinstance(
                    toldes, (ca.LUTMultidimensional, list, tuple)) and \
                    not isinstance(toldes, dict):
                toldes = _resolver_objeto_color(toldes, resolver)
            obj[idx] = toldes
        return espacio_desde_lista(obj, nombre=nombre, resolver=resolver,
                                   evaluar_funcion=evaluar_funcion)
    if cab in ('Indexed', 'I') and len(obj) >= 4:
        base_obj = _resolver_objeto_color(obj[1], resolver)
        if isinstance(base_obj, (str, bytes)):
            pass
        else:
            obj[1] = base_obj
        return espacio_desde_lista(obj, nombre=nombre, resolver=resolver,
                                   evaluar_funcion=evaluar_funcion)
    if cab in ('Pattern', 'P'):
        if len(obj) >= 2:
            base_obj = _resolver_objeto_color(obj[1], resolver)
            if isinstance(base_obj, str) and str(base_obj).lstrip('/') in (
                    'DeviceRGB', 'RGB'):
                return PatronEspacio(nombre)
            return PatronEspacio(nombre, base_obj)
        return PatronEspacio(nombre)
    return espacio_desde_lista(obj, nombre=nombre, resolver=resolver,
                               evaluar_funcion=evaluar_funcion)


def color_a_bytes_espacio(componentes, nombre='DeviceRGB'):
    esp = espacio_device(nombre) or DeviceRGB()
    return esp.resolver(componentes)


class RegistroEspacios:
    """Maximo 16 espacios (los 3 device + alias y los recursos del llamante)."""

    def __init__(self, extra: Optional[dict] = None):
        self.espacios = []
        self.por_hash = {}
        # Alias abreviados de la especificacion y nombres largos.
        for nombres, fab in ((('DeviceGray', 'G'), DeviceGray),
                             (('DeviceRGB', 'RGB'), DeviceRGB),
                             (('DeviceCMYK', 'CMYK'), DeviceCMYK)):
            for nombre in nombres:
                esp = fab(nombre)
                self.anadir(esp, alias=nombre)
        for nombre, desc in (extra or {}).items():
            if isinstance(desc, EspacioColor):
                esp = desc
            else:
                esp = espacio_desde_lista(desc, nombre=nombre)
            self.anadir(esp, alias=nombre)

    def anadir(self, esp: EspacioColor, alias: Optional[str] = None):
        clave = alias or esp.nombre
        h = resumen_nombre(clave)
        if h in self.por_hash:
            # Sustituye el espacio existente (p.ej. DefaultRGB sobre DeviceRGB)
            # conservando su id para no invalidar referencias ya emitidas.
            self.espacios[self.por_hash[h]] = esp
            return
        if len(self.espacios) >= 16:
            raise ValueError('demasiados espacios de color (maximo 16)')
        self.por_hash[h] = len(self.espacios)
        self.espacios.append(esp)

    def por_nombre(self, nombre, ctm=None):
        h = resumen_nombre(nombre)
        if h in self.por_hash:
            return self.espacios[self.por_hash[h]]
        esp = espacio_device(nombre)
        if esp is not None:
            return esp
        raise KeyError(nombre)

    def entradas(self):
        """Lista (id, hash, espacio) en el orden de los ids."""
        return [(i, h, self.espacios[i]) for h, i in self.por_hash.items()]


# ---------------------------------------------------------------------------
# 3. Estado grafico, ExtGState, grupo, SMask y clip
# ---------------------------------------------------------------------------

@dataclass
class SMask:
    s: str = 'Luminosity'          # 'Luminosity' | 'Alpha'
    bc: tuple = (0, 0, 0)
    tr: Optional[list] = None      # tabla 256 opcional
    g: object = None               # descriptor del grupo /G (opaco)


INTENCIONES_RI = ('AbsoluteColorimetric', 'RelativeColorimetric',
                  'Saturation', 'Perceptual')


def normalizar_intencion(valor) -> str:
    """Nombre de intento de renderizado PDF (/RI o /Intent) -> canonico."""
    if valor is None:
        return 'RelativeColorimetric'
    if isinstance(valor, bytes):
        valor = valor.decode('latin-1', 'ignore')
    t = str(valor).lstrip('/')
    for n in INTENCIONES_RI:
        if n.lower() == t.lower():
            return n
    return 'RelativeColorimetric'


def tabla_transferencia(tr, n=256):
    """Convierte /TR de ExtGState (None, Identity, tabla o funcion) a bytes.

    Acepta None/'Identity' (identidad), lista de n muestras 0..1 (tambien
    lista de 2 extremos que se interpola linealmente), lista de bytes 0..255
    y diccionarios FunctionType 0/2/3/4 evaluados con `_evaluar_funcion_color`.
    Devuelve una tupla de n enteros 0..255; ante datos invalidos, identidad.
    """
    ident = tuple(int(round(255.0 * i / max(1, n - 1))) for i in range(n))
    if tr is None:
        return ident
    if isinstance(tr, bytes):
        tr = tr.decode('latin-1', 'ignore')
    if isinstance(tr, str):
        if tr.lstrip('/') in ('Identity', 'Default', ''):
            return ident
        return ident
    muestras = None
    if isinstance(tr, (list, tuple)):
        vals = []
        for v in tr:
            try:
                f = float(v)
            except (TypeError, ValueError):
                return ident
            vals.append(f)
        if not vals:
            return ident
        if max(vals) > 1.0000001 or min(vals) < -0.0000001:
            return tuple(max(0, min(255, int(round(v)))) for v in vals[:n]) \
                if len(vals) >= n else tuple(max(0, min(255, int(round(v))))
                                             for v in (vals * n)[:n])
        if len(vals) == n:
            return tuple(comp_a_byte(v) for v in vals)
        if len(vals) == 2:
            return tuple(comp_a_byte(vals[0] + (vals[1] - vals[0]) *
                                     i / max(1, n - 1)) for i in range(n))
        # otra longitud: muestreo/interpolacion a n
        res = []
        for i in range(n):
            p = i * (len(vals) - 1) / max(1, n - 1)
            lo = int(math.floor(p))
            hi = min(len(vals) - 1, lo + 1)
            f = p - lo
            res.append(comp_a_byte(vals[lo] + (vals[hi] - vals[lo]) * f))
        return tuple(res)
    if isinstance(tr, dict):
        try:
            tipo = int(tr.get('FunctionType', 0))
        except (TypeError, ValueError):
            tipo = 0
        if tipo in (0, 2, 3, 4):
            out = []
            for i in range(n):
                x = i / float(max(1, n - 1))
                try:
                    v = _evaluar_funcion_color(tr, [x])[0]
                except Exception:
                    v = x
                out.append(comp_a_byte(v))
            return tuple(out)
    return ident


def aplicar_transferencia(rgb, tabla):
    """Aplica una tabla de transferencia 256 (o None=identidad) a RGB."""
    if tabla is None:
        return tuple(int(c) & 255 for c in rgb[:3])
    return tuple(int(tabla[int(c) & 255]) & 255 for c in rgb[:3])


@dataclass
class ExtGState:
    ca: int = 255
    CA: int = 255
    bm: str = 'Normal'
    smask: Optional[SMask] = None
    ais: bool = False
    op: bool = False
    OP: bool = False
    opm: int = 0
    tr2: object = None
    blend_id: int = 0
    ri: str = 'RelativeColorimetric'
    tr: object = None

    def __post_init__(self):
        self.bm = normalizar_bm(self.bm)
        self.ca = max(0, min(255, int(self.ca)))
        self.CA = max(0, min(255, int(self.CA)))
        self.ri = normalizar_intencion(self.ri)
        if self.smask is not None and self.smask.s == 'None':
            self.smask = None
        self.blend_id = BLEND_ID.get(self.bm, 0)
        self._tr_tabla = None

    def bm_efectivo(self) -> int:
        return BLEND_ID.get(modo_efectivo(self.bm), 0)

    def transferencia(self):
        """Tabla 256 de /TR (None si identidad), cacheada."""
        if self._tr_tabla is None:
            self._tr_tabla = tabla_transferencia(self.tr)
        return self._tr_tabla

    def aplicar_transfer(self, rgb):
        return aplicar_transferencia(rgb, self.transferencia())

    def overprint_relleno(self) -> bool:
        return bool(self.op)

    def overprint_trazo(self) -> bool:
        return bool(self.OP)

    def normalizar_opm(self) -> int:
        return 1 if int(self.opm) == 1 else 0


def extgstate_desde_pdf(d: dict) -> ExtGState:
    """Construye un ExtGState desde un diccionario Python estilo PDF."""
    def real_a_byte(k, defecto):
        v = d.get(k, defecto)
        return comp_a_byte(float(v))
    sm = d.get('SMask')
    smask = None
    if isinstance(sm, dict):
        if sm.get('S', 'Luminosity') != 'None':
            bc_raw = sm.get('BC') or (0, 0, 0)
            if len(bc_raw) < 3:
                bc_raw = tuple(list(bc_raw) + [0, 0, 0])[:3]
            bc_bytes = []
            for c in bc_raw[:3]:
                try:
                    c = float(c)
                except (TypeError, ValueError):
                    c = 0.0
                bc_bytes.append(comp_a_byte(c))
            tr_raw = sm.get('TR')
            if isinstance(tr_raw, (list, tuple, bytes)):
                # /TR puede ser una tabla de 256 muestras 0..1 o una funcion
                if isinstance(tr_raw, (list, tuple)) and len(tr_raw) == 256:
                    tr_raw = [comp_a_byte(float(v)) for v in tr_raw]
                elif isinstance(tr_raw, (list, tuple)) and len(tr_raw) == 2:
                    tr_raw = [comp_a_byte(float(v)) for v in tr_raw]
            smask = SMask(
                s=str(sm.get('S', 'Luminosity')).lstrip('/'),
                bc=tuple(bc_bytes),
                tr=tr_raw,
                g=sm.get('G'),
            )
    return ExtGState(
        ca=real_a_byte('ca', 1.0), CA=real_a_byte('CA', 1.0),
        bm=normalizar_bm(d.get('BM', 'Normal')), smask=smask,
        ais=bool(d.get('AIS', False)), op=bool(d.get('op', False)),
        OP=bool(d.get('OP', False)), opm=int(d.get('OPM', 0)),
        ri=normalizar_intencion(d.get('RI', 'RelativeColorimetric')),
        tr=d.get('TR'), tr2=d.get('TR2'),
    )


@dataclass
class GrupoTransparencia:
    s: str = 'Transparency'
    i: bool = False
    k: bool = False
    cs: str = 'DeviceRGB'

    @classmethod
    def desde_pdf(cls, d: Optional[dict]):
        if not isinstance(d, dict):
            return None
        if str(d.get('S', 'Transparency')).lstrip('/') != 'Transparency':
            return None
        cs_raw = d.get('CS', 'DeviceRGB')
        if isinstance(cs_raw, (list, tuple)) and cs_raw:
            cs_raw = cs_raw[0]
        if isinstance(cs_raw, bytes):
            cs_raw = cs_raw.decode('latin-1', 'ignore')
        return cls(
            s='Transparency', i=bool(d.get('I', False)),
            k=bool(d.get('K', False)),
            cs=str(cs_raw).lstrip('/'),
        )

    def aislado(self) -> bool:
        return bool(self.i)



    def knockout(self) -> bool:
        return bool(self.k)

    def fondo_inicial_para(self, backdrop_pixel=(0, 0, 0, 0)):
        """Backdrop inicial de un grupo: transparente si aislado, si no el del destino."""
        if self.aislado():
            return (0, 0, 0, 0)
        return tuple(backdrop_pixel)

    def requiere_backdrop(self) -> bool:
        return (not self.aislado()) or self.knockout()


def rect_intersecar(a, b):
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    if x0 >= x1 or y0 >= y1:
        return (0, 0, 0, 0)
    return (x0, y0, x1, y1)


def rect_contiene(ext, caja) -> bool:
    return (ext[0] <= caja[0] and ext[1] <= caja[1] and
            ext[2] >= caja[2] and ext[3] >= caja[3])


@dataclass
class ClipRect:
    x0: int = 0
    y0: int = 0
    x1: int = 0
    y1: int = 0

    def intersecar(self, x0, y0, x1, y1):
        r = rect_intersecar((self.x0, self.y0, self.x1, self.y1),
                            (int(x0), int(y0), int(x1), int(y1)))
        self.x0, self.y0, self.x1, self.y1 = r

    def vacio(self) -> bool:
        return self.x0 >= self.x1 or self.y0 >= self.y1

    def contiene(self, x, y) -> bool:
        return self.x0 <= x < self.x1 and self.y0 <= y < self.y1


class ClipEnvolvente:
    """Clip convexo por filas: `L[y]..R[y]` (exclusivo) en columnas enteras."""

    def __init__(self, W, H, filas=None):
        self.W = W
        self.H = H
        self.L = [0] * H
        self.R = [W] * H
        if filas is not None:
            self.cargar(filas)

    def cargar(self, filas: Iterable):
        for y, (l, r) in enumerate(filas):
            if y >= self.H:
                break
            l = max(0, min(self.W, int(l)))
            r = max(0, min(self.W, int(r)))
            if l >= r:
                l = r = 0
            self.L[y] = l
            self.R[y] = r

    def de_rect(self, x0, y0, x1, y1):
        x0 = max(0, min(self.W, int(x0)))
        x1 = max(0, min(self.W, int(x1)))
        y0 = max(0, min(self.H, int(y0)))
        y1 = max(0, min(self.H, int(y1)))
        for y in range(self.H):
            if y0 <= y < y1 and x0 < x1:
                self.L[y] = x0
                self.R[y] = x1
            else:
                self.L[y] = self.R[y] = 0

    def intersecar(self, filas: Iterable):
        nuevas = list(filas)
        for y in range(self.H):
            l2, r2 = nuevas[y] if y < len(nuevas) else (0, 0)
            l2 = max(0, min(self.W, int(l2)))
            r2 = max(0, min(self.W, int(r2)))
            nL = max(self.L[y], l2)
            nR = min(self.R[y], r2)
            if nL >= nR:
                nL = nR = 0
            self.L[y] = nL
            self.R[y] = nR

    def vacia(self) -> bool:
        return all(self.L[y] >= self.R[y] for y in range(self.H))


class ClipCobertura:
    """Mascara de recorte por pixel con cobertura 8 bits (0..255).

    La interseccion de dos clips con cobertura es el producto redondeado
    (`mul255`) muestra a muestra; al pintar, el alfa efectivo de cada
    muestra multiplica ademas la cobertura.  Sirve para clips por camino
    exactos (cobertura antialiasonada por supersampling) y por mascara.
    """

    def __init__(self, W, H, datos=None):
        self.W = int(W)
        self.H = int(H)
        n = self.W * self.H
        if datos is None:
            self.datos = [255] * n
        else:
            datos = list(datos)
            if len(datos) != n:
                raise ValueError('cobertura de longitud incorrecta')
            self.datos = [max(0, min(255, int(v) & 255)) for v in datos]

    def copia(self):
        c = ClipCobertura(self.W, self.H, self.datos)
        return c

    def cobertura(self, x, y):
        if 0 <= x < self.W and 0 <= y < self.H:
            return self.datos[y * self.W + x]
        return 0

    def contiene(self, x, y):
        return self.cobertura(x, y) > 0

    def intersecar(self, otra):
        if isinstance(otra, ClipCobertura):
            datos = otra.datos
        else:
            datos = list(otra)
        if len(datos) != len(self.datos):
            raise ValueError('coberturas de distinto tamano')
        self.datos = [ca.mul255(a, int(b) & 255)
                      for a, b in zip(self.datos, datos)]
        return self

    def interseccion(self, otra):
        return self.copia().intersecar(otra)

    def aplicar_alfa(self, alfa, x, y):
        return ca.mul255(int(alfa) & 255, self.cobertura(x, y))

    def vacia(self):
        return not any(self.datos)

    def rectangulo(self, x0, y0, x1, y1):
        return ClipCobertura(self.W, self.H,
                             cobertura_rect(self.W, self.H, x0, y0, x1, y1))

    def __iter__(self):
        return iter(self.datos)

    def __len__(self):
        return len(self.datos)

    def __getitem__(self, i):
        return self.datos[i]

    def como_lista(self):
        return list(self.datos)


def cobertura_rect(W, H, x0, y0, x1, y1):
    """Cobertura 0/255 de un rectangulo [x0,x1)x[y0,y1) entero."""
    x0 = max(0, min(W, int(x0)))
    x1 = max(0, min(W, int(x1)))
    y0 = max(0, min(H, int(y0)))
    y1 = max(0, min(H, int(y1)))
    datos = [0] * (W * H)
    if x0 < x1:
        for y in range(y0, y1):
            base = y * W
            for x in range(x0, x1):
                datos[base + x] = 255
    return ClipCobertura(W, H, datos)


def _punto_en_poligono(px, py, verts, regla='nonzero'):
    """True si (px,py) esta dentro del poligono cerrado `verts`."""
    n = len(verts)
    if n < 3:
        return False
    winding = 0
    cruces = 0
    for i in range(n):
        x0, y0 = verts[i]
        x1, y1 = verts[(i + 1) % n]
        if y0 == y1:
            continue
        if y0 <= py < y1:
            xc = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
            if xc > px:
                cruces += 1
                winding += 1
        elif y1 <= py < y0:
            xc = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
            if xc > px:
                cruces += 1
                winding -= 1
    if str(regla).lower() in ('evenodd', 'eo', 'par-impar', '1'):
        return (cruces & 1) == 1
    return winding != 0


def cobertura_poligono(W, H, vertices, regla='nonzero', muestras=4,
                       datos=None):
    """Cobertura antialias por supersampling de un poligono o lista de ellos.

    `vertices` es una lista de puntos (x,y) en coordenadas de pixel o una
    lista de poligonos (cada uno lista de puntos).  Se evalua la regla
    `nonzero` o `evenodd` con `muestras` x `muestras` submuestras por pixel.
    """
    if not vertices:
        verts_list = []
    elif isinstance(vertices[0][0], (list, tuple)):
        verts_list = [[(float(x), float(y)) for x, y in p] for p in vertices]
    else:
        verts_list = [[(float(x), float(y)) for x, y in vertices]]
    m = max(1, int(muestras))
    salida = list(datos) if datos is not None else [0] * (W * H)
    total = m * m
    for y in range(H):
        for x in range(W):
            cuenta = 0
            for j in range(m):
                py = y + (j + 0.5) / m
                # evenodd: contar poligonos por separado; nonzero: winding
                if str(regla).lower() in ('evenodd', 'eo', 'par-impar', '1'):
                    dentro = False
                    for verts in verts_list:
                        if _punto_en_poligono(x + 0.5 / m, py, verts,
                                              'evenodd'):
                            dentro = not dentro
                    for i in range(m):
                        if i:
                            dentro = False
                            for verts in verts_list:
                                if _punto_en_poligono(
                                        x + (i + 0.5) / m, py, verts,
                                        'evenodd'):
                                    dentro = not dentro
                        if dentro:
                            cuenta += 1
                else:
                    for i in range(m):
                        px = x + (i + 0.5) / m
                        w = 0
                        for verts in verts_list:
                            if _punto_en_poligono(px, py, verts, 'nonzero'):
                                w += 1
                        if w:
                            cuenta += 1
            if cuenta:
                salida[y * W + x] = max(0, min(255, (cuenta * 255 + total // 2)
                                                // total))
    return ClipCobertura(W, H, salida)


def cobertura_mascara(W, H, datos, base=255):
    """Crea ClipCobertura desde bytes/lista escalados si `base` != 255."""
    if base == 255:
        return ClipCobertura(W, H, list(datos))
    vals = []
    for v in datos:
        f = max(0, min(255, int(v)))
        if base != 255:
            f = (f * 255 + base // 2) // base
        vals.append(f)
    return ClipCobertura(W, H, vals)


def intersecar_cobertura(a, b):
    """Interseccion de coberturas (listas de bytes): mul255 muestra a muestra."""
    return [ca.mul255(int(x) & 255, int(y) & 255) for x, y in zip(a, b)]


def pixel_normal(dest, color, alfa=255):
    """Source-over premultiplicado 8 bits: dest y resultado son (R',G',B',A)."""
    return ca.pixel_normal(dest, color, alfa)


def lum(c):
    return ca.lum(c)


def sat(c):
    return ca.sat(c)


def clip_color(c):
    return ca.clip_color(c)


def set_lum(c, l):
    return ca.set_lum(c, l)


def set_sat(c, s):
    return ca.set_sat(c, s)


def mezcla_no_separable(modo, cb, cs):
    return ca.mezcla_no_separable(modo, cb, cs)


def mezclar_color(modo, cb, cs):
    return ca.mezclar_color(modo, cb, cs)


def pixel_blend(dest, color, alfa=255, modo='Normal', knockout=False,
                cobertura=255, cs=None):
    """Composicion premultiplicada general con los 16 modos PDF."""
    return ca.pixel_blend(dest, color, alfa, modo, knockout=knockout,
                          cobertura=cobertura, cs=cs)


pixel_mezcla = pixel_blend
componer_pixel = pixel_blend


def pixel_blend_opaco(dest, color, alfa, modo):
    """Blend de los 16 modos sobre fondo opaco (A=255)."""
    if modo not in BLENDS_TODOS:
        raise ValueError('modo de mezcla desconocido: %r' % (modo,))
    if dest[3] >= 255:
        if modo in BLENDS_NO_SEPARABLES:
            B = ca.mezcla_no_separable(modo, dest[:3], color[:3])
            return tuple((alfa * B[k] + (255 - alfa) * dest[k] + 127) // 255
                         for k in range(3)) + (255,)
        if modo == 'Normal':
            r = pixel_normal(dest, color, alfa)
            return (r[0], r[1], r[2], 255)
        tablas = ca.tabla_mezcla_opaca(modo, tuple(color[:3]), alfa)
        return (tablas[0][dest[0]], tablas[1][dest[1]], tablas[2][dest[2]],
                255)
    return ca.pixel_blend(dest, color, alfa, modo)


def componer_grupo_pixel(dest, src_premul, alfa_grupo=255, plano=None,
                         modo='Normal', aislado=True, knockout=False,
                         backdrop=None, cs=None, base_grupo=None):
    """Compone un pixel de grupo premultiplicado sobre `dest`.

    Compatible con la firma historica `(dest, src, alfa_grupo, plano)` para
    grupos aislados Normal.  Novedades:
      - `modo`: cualquiera de los 16 modos PDF;
      - `aislado=False`: `src_premul` ya incluye el backdrop del grupo (o se
        pasa `backdrop` como pixel premultiplicado original); al cerrar se
        evita recomponer dos veces el fondo (lerp/mezcla con `alfa_grupo`);
      - `knockout`/`base_grupo`: seleccion de la fuente antes de componer;
      - `cs`: espacio /Group /CS ('DeviceGray', 'DeviceRGB', 'DeviceCMYK' o
        EspacioColor) usado para la mezcla (conversion de ida y vuelta).
    """
    sr, sg, sb, sa = (int(v) & 255 for v in src_premul[:4])
    f = max(0, min(255, int(alfa_grupo)))
    if plano is not None:
        f = ca.mul255(f, int(plano) & 255)
    if f != 255:
        sr = ca.mul255(sr, f)
        sg = ca.mul255(sg, f)
        sb = ca.mul255(sb, f)
        sa = ca.mul255(sa, f)
    bg = tuple(int(v) & 255 for v in (backdrop if backdrop is not None else dest)[:4])
    if not aislado:
        # El buffer del grupo no aislado ya arranca del backdrop: evitamos
        # componerlo dos veces.  Para Normal el resultado es la mezcla lineal
        # premultiplicada por alfa_grupo/plano entre backdrop y grupo.
        if modo == 'Normal':
            invf = 255 - f
            src_esc = (sr, sg, sb, sa)   # ya escalado por f arriba
            return tuple(ca.mul255(bg[k], invf) + src_esc[k]
                         for k in range(4))
        # Con modo no Normal usamos el color del grupo ya combinado con el
        # backdrop como fuente y el backdrop original como fondo.
        if sa == 0:
            return bg
        cr = (sr * 255 + sa // 2) // sa
        cg = (sg * 255 + sa // 2) // sa
        cb = (sb * 255 + sa // 2) // sa
        cr, cg, cb = min(255, cr), min(255, cg), min(255, cb)
    else:
        if sa == 0:
            return bg if aislado else tuple(bg)
        cr = min(255, (sr * 255 + sa // 2) // sa)
        cg = min(255, (sg * 255 + sa // 2) // sa)
        cb = min(255, (sb * 255 + sa // 2) // sa)
    if modo == 'Normal':
        # Composicion source-over ya escalada (equivale a pixel_normal con
        # color premultiplicado).
        inv = 255 - sa
        return (sr + ca.mul255(bg[0], inv), sg + ca.mul255(bg[1], inv),
                sb + ca.mul255(bg[2], inv), sa + ca.mul255(bg[3], inv))
    # Modo no Normal: formula general con backdrop de alfa variable.  La
    # fuente ya escala por f (alpha de grupo), asi que usamos alfa f*sa/255
    # mediante escala inversa de la fuente.
    # Reconstruimos color recto y alfa efectivo.
    if f == 0 or sa == 0:
        return bg
    alfa_eff = sa
    color = (cr, cg, cb)
    if cs is not None:
        return ca.pixel_blend(bg, color, alfa_eff, modo, cs=cs,
                              knockout=knockout)
    return ca.pixel_blend(bg, color, alfa_eff, modo, knockout=knockout)


def componer_grupo_buffer(dest, grupo, alfa_grupo=255, plano=None,
                          modo='Normal', aislado=True, knockout=False,
                          backdrop=None, cs=None, W=None, H=None):
    """Compone listas de pixeles premultiplicados (grupo sobre destino).

    `dest` y `grupo` tienen W*H tuplas (R',G',B',A).  Si `plano` es una lista
    de W*H bytes, se usa como mascara/cobertura por pixel.  Devuelve una
    lista nueva.  `backdrop` es opcional (lista original para no aislados).
    """
    n = len(grupo)
    salida = []
    for i in range(n):
        px = plano[i] if plano is not None else None
        dest_i = dest[i]
        if not aislado and backdrop is not None:
            # `grupo` ya incorpora backdrop; `dest` es el mismo backdrop (o
            # la region a sustituir).  `backdrop` indica el fondo original.
            dest_base = backdrop[i]
            nuevo = componer_grupo_pixel(dest_base, grupo[i], alfa_grupo,
                                         px, modo=modo, aislado=False,
                                         knockout=knockout, backdrop=dest_i,
                                         cs=cs)
            salida.append(nuevo)
        else:
            salida.append(componer_grupo_pixel(dest_i, grupo[i], alfa_grupo,
                                               px, modo=modo, aislado=aislado,
                                               knockout=knockout, cs=cs))
    return salida


def hornear_smask_alpha(grupo, tr=None):
    if tr is None:
        return [int(px[3]) & 255 for px in grupo]
    return [ca.evaluar_tr(tr, int(px[3]) & 255) for px in grupo]


def hornear_smask_luminosidad(grupo, bc=(255, 255, 255), tr=None, cs=None):
    """Luminosidad de la especificacion (77 R + 151 G + 28 B + 128)//256."""
    if tr is None:
        salida = []
        for sr, sg, sb, sa in grupo:
            inv = 255 - sa
            cr = sr + ca.mul255(inv, bc[0])
            cg = sg + ca.mul255(inv, bc[1])
            cb = sb + ca.mul255(inv, bc[2])
            lum = (77 * cr + 151 * cg + 28 * cb + 128) // 256
            salida.append(max(0, min(255, lum)))
        return salida
    return ca.hornear_smask_luminosidad(grupo, bc=bc, tr=tr, cs=cs)


def hornear_smask(grupo, smask=None, s='Luminosity', bc=(255, 255, 255),
                  tr=None, cs=None):
    """Hornea un SMask (objeto SMask, dict PDF o nombre /S) a plano 0..255."""
    if isinstance(smask, SMask):
        s, bc, tr = smask.s, smask.bc, smask.tr
    elif isinstance(smask, dict):
        s = str(smask.get('S', s)).lstrip('/')
        bc = smask.get('BC', bc)
        tr = smask.get('TR', tr)
        if len(bc) <= 3 and all(float(c) <= 1.0 for c in bc):
            bc = tuple(cp_byte(float(c)) for c in bc)
    if str(s).lstrip('/') in ('Alpha', 'A'):
        return hornear_smask_alpha(grupo, tr=tr)
    return hornear_smask_luminosidad(grupo, bc=bc, tr=tr, cs=cs)


def cp_byte(v):
    return ca.pdf_a_byte(v)


def aplicar_smask_plano(grupo, plano, alfa_grupo=255):
    """Escala un buffer de grupo por alfa_grupo y plano (nested masks)."""
    out = []
    for i, px in enumerate(grupo):
        f = alfa_grupo
        if plano is not None:
            f = ca.mul255(f, int(plano[i]) & 255) if f != 255 else plano[i]
        if f == 255:
            out.append(tuple(px))
        else:
            out.append(tuple(ca.mul255(int(px[k]) & 255, f) for k in range(4)))
    return out


def convertir_color_espacio(color, origen='DeviceRGB', destino='DeviceRGB',
                            recursos=None):
    """Convierte color RGB/espacio PDF a otro espacio (sin gestion ICC).

    Acepta nombres Device/Gril/G/RGB/CMYK, `EspacioColor` (se usa su
    `resolver`) y dict `{'N':..}`/listas `['DeviceCMYK']`.  `color` esta en
    bytes (0..255) si el origen es DeviceRGB por defecto; para espacios
    arbitrarios se asume que ya viene resuelto a RGB si es objeto
    EspacioColor.  Devuelve tupla de componentes en bytes del destino.
    """
    def resolver_esp(esp):
        if isinstance(esp, EspacioColor):
            return esp
        if isinstance(esp, (list, tuple)):
            try:
                return espacio_desde_lista(esp, 'tmp')
            except Exception:
                return espacio_device(str(esp[0])) or DeviceRGB()
        if isinstance(esp, str):
            return espacio_device(esp) or espacio_device(
                str(esp).lstrip('/')) or DeviceRGB()
        return DeviceRGB()

    def a_rgb(color, esp):
        e = resolver_esp(esp)
        if isinstance(esp, EspacioColor):
            # color ya podria estar en componentes del espacio: si ncomp==3
            # y valores 0..1, resolver; si son bytes RGB, asumimos RGB.
            if len(color) == e.ncomp and all(float(v) <= 1.0 for v in color):
                return e.resolver(color)
            return tuple(int(v) & 255 for v in color[:3])
        nombre = str(esp).lstrip('/') if isinstance(esp, str) else (
            str(esp[0]).lstrip('/') if isinstance(esp, (list, tuple)) and esp else 'DeviceRGB')
        if nombre.replace('Device', '') in ('Gray', 'G'):
            v = int(color[0]) & 255
            return (v, v, v)
        if nombre.replace('Device', '') in ('RGB', 'RGB'):
            return tuple(int(v) & 255 for v in (list(color) + [0, 0, 0])[:3])
        if nombre.replace('Device', '') in ('CMYK', 'C'):
            cc = list(color) + [0, 0, 0, 255]
            return ca.cmyk_a_rgb(int(cc[0]) & 255, int(cc[1]) & 255,
                                 int(cc[2]) & 255, int(cc[3]) & 255)
        return e.resolver([float(v) for v in color])

    rgb = a_rgb(color, origen)
    e = resolver_esp(destino)
    if isinstance(destino, str):
        n = str(destino).lstrip('/')
    elif isinstance(destino, (list, tuple)) and destino:
        n = str(destino[0]).lstrip('/')
    else:
        n = getattr(e, 'nombre', 'DeviceRGB')
    base = n.replace('Device', '')
    if base in ('Gray', 'G'):
        r, g, b = rgb
        return (int(0.3 * r + 0.59 * g + 0.11 * b + 0.5),)
    if base in ('RGB', ''):
        return tuple(int(v) & 255 for v in rgb[:3])
    if base in ('CMYK', 'C'):
        # Componentes PDF de DeviceCMYK son 0..1; devolvemos bytes 0..255.
        rn, gn, bn = [v / 255.0 for v in rgb[:3]]
        kk = min(1.0 - rn, 1.0 - gn, 1.0 - bn)
        if kk >= 1.0:
            cc = mm = yy = 0.0
        else:
            cc = (1.0 - rn - kk) / (1.0 - kk)
            mm = (1.0 - gn - kk) / (1.0 - kk)
            yy = (1.0 - bn - kk) / (1.0 - kk)
        return tuple(int(v * 255.0 + 0.5) for v in (cc, mm, yy, kk))
    return e.resolver([v / 255.0 for v in rgb])


# ---------------------------------------------------------------------------
# 2c. Overprint (op/OP/OPM/AIS), knockout y composicion con fondos
# ---------------------------------------------------------------------------

def cmyk_bytes(componentes):
    """Componentes PDF 0..1 (4) -> CMYK 0..255 (1.0 = tinta llena)."""
    comps = list(componentes) + [0.0, 0.0, 0.0, 1.0]
    return tuple(comp_a_byte(comps[i]) for i in range(4))


def rgb_bytes_a_cmyk_aprox(rgb):
    """Aproximacion CMYK para simular overprint sobre un destino RGB.

    Convencion de la especificacion usada por `ca.cmyk_a_rgb`:
    C,M,Y,K son cantidades de tinta 0..255; el destino RGB se interpreta
    como C=255-R, M=255-G, Y=255-B, K=0 (se documenta la perdida de negro
    generado: es la simulacion RGB coherente con `tabla_overprint_rgb`).
    """
    r, g, b = (int(c) & 255 for c in rgb[:3])
    return (255 - r, 255 - g, 255 - b, 0)


def componer_overprint_cmyk(fondo, fuente, opm=0):
    """Composicion de colorantes CMYK con overprint (OPM 0 o 1).

    - OPM 1: la fuente reemplaza los cuatro colorantes, incluidos los que
      valen 0 (borra tinta del fondo).
    - OPM 0: cada colorante de la fuente con valor != 0 reemplaza al del
      fondo; los que valen 0 conservan el colorante del fondo.
    Devuelve la tupla CMYK 0..255.
    """
    opm = 1 if int(opm) == 1 else 0
    f = list(fondo) + [0, 0, 0, 0]
    s = list(fuente) + [0, 0, 0, 0]
    out = []
    for i in range(4):
        fv = int(f[i]) & 255
        sv = int(s[i]) & 255
        if opm == 1:
            out.append(sv)
        else:
            out.append(sv if sv != 0 else fv)
    return tuple(out)


def pintar_overprint_cmyk(fondo, fuente, opm=0, alfa=255, ais=False,
                           modo='Normal'):
    """Pinta `fuente` CMYK sobre `fondo` CMYK con overprint y alfa.

    `ais` (Alpha Is Shape): con False, el alfa atenua el resultado del
    overprint mezclandolo con el fondo (opacidad normal); con True, el alfa
    actua solo como cobertura de forma: si alfa==0 no se pinta y si alfa>0
    los colorantes reemplazados por overprint se aplican sin atenuarse por
    alfa.  `modo` solo admite Normal en la composicion de colorantes; los
    otros blends separables se aplican por canal RGB tras convertir.
    """
    fondo = [int(c) & 255 for c in (list(fondo) + [0, 0, 0, 0])[:4]]
    fuente = [int(c) & 255 for c in (list(fuente) + [0, 0, 0, 0])[:4]]
    alfa = max(0, min(255, int(alfa)))
    op = componer_overprint_cmyk(fondo, fuente, opm)
    if ais:
        if alfa == 0:
            return tuple(fondo)
        return tuple(op)
    if alfa == 255:
        return tuple(op)
    inv = 255 - alfa
    return tuple((op[i] * alfa + fondo[i] * inv + 127) // 255
                 for i in range(4))


def overprint_rgb_pixel(rgb_fondo, fuente_cmyk, opm=0, alfa=255, ais=False):
    """Simulacion RGB de overprint CMYK (coincide con `tabla_overprint_rgb`)."""
    return ca.overprint_rgb_pixel(rgb_fondo, fuente_cmyk, opm, alfa, ais)


def tabla_overprint_rgb(fuente_cmyk, opm=0, alfa=255, ais=False):
    """Tres tablas 1D (256) para emitir overprint en BF (coincide con ca)."""
    return ca.tabla_overprint_rgb(fuente_cmyk, opm, alfa, ais)


def componer_knockout_pixel(actual, backdrop, color, alfa=255, cobertura=255):
    """Composicion knockout de un elemento en un grupo RGBA premultiplicado.

    Coincide bit a bit con `ca.knockout_pixel` y con el emisor BF
    `ca.emitir_pintar_rect_knockout`: el elemento se compone sobre el
    backdrop inicial (`pixel_normal`) y sustituye al contenido previo del
    grupo segun `cobertura` (mul255 en ambos lados).
    """
    return ca.knockout_pixel(actual, backdrop, color, alfa, cobertura)


def inicializar_grupo_referencia(destino, aislado=True, W=None, H=None):
    """Backdrop inicial de un grupo de transparencia (referencia Python).

    Aislado -> buffer RGBA transparente; no aislado -> copia del destino
    (misma longitud que `destino`).  Acompania a `ca.emitir_inicializar_grupo`.
    """
    if aislado:
        n = len(destino) if destino is not None else (W or 0) * (H or 0)
        return [(0, 0, 0, 0)] * n
    return list(destino) if destino is not None else []


def componer_grupo_knockout_pixel(dest, grupo_actual, fondo_inicial, color,
                                  alfa=255, cobertura=255, alfa_grupo=255,
                                  plano=None):
    """Version completa: knockout dentro del grupo y composicion al destino."""
    g2 = componer_knockout_pixel(grupo_actual, fondo_inicial, color, alfa,
                                 cobertura)
    return componer_grupo_pixel(dest, g2, alfa_grupo=alfa_grupo, plano=plano)


class PintadoDiferido:
    """Referencia Python del pintado diferido de rellenos opacos.

    Mantiene un framebuffer RGBA premultiplicado, la envolvente de clip actual
    y un color pendiente.  Cuando un relleno Normal, opaco y uniforme cubre
    todo el clip, solo se guarda como pendiente; al encoger el clip se pintan
    las franjas que salen, y al vaciar/fin de pagina se pinta el resto.  Cada
    pixel se escribe como mucho una vez.
    """

    def __init__(self, W, H):
        self.W = W
        self.H = H
        self.fb = [(0, 0, 0, 0)] * (W * H)
        self.clip = ClipEnvolvente(W, H)
        self.pendiente = None
        # Estado de overprint/knockout para `rellenar(..., avanzado=True)`
        self.fuente_cmyk = None
        self.opm = 0
        self.op = False
        self.ais = False
        self.knockout = False
        self.backdrop = None

    def pixel(self, x, y):
        return self.fb[y * self.W + x]

    def _pintar_span(self, y, x0, x1, rgb):
        if x0 >= x1:
            return
        px = (rgb[0], rgb[1], rgb[2], 255)
        base = y * self.W
        for x in range(max(0, x0), min(self.W, x1)):
            self.fb[base + x] = px

    def cubre_clip(self, x0, y0, x1, y1) -> bool:
        return self._cubre(x0, y0, x1, y1)

    def _cubre(self, x0, y0, x1, y1):
        for y in range(self.H):
            if self.clip.L[y] >= self.clip.R[y]:
                continue
            if y < y0 or y >= y1:
                return False
            if x0 > self.clip.L[y] or self.clip.R[y] > x1:
                return False
        return True

    def rellenar(self, x0, y0, x1, y1, rgb, alfa=255, modo='Normal',
                 smask=False, fuente_cmyk=None, opm=0, ais=False,
                 cobertura=255, knockout=False, backdrop=None):
        """Pinta un rectangulo con Normal opaco o lo difiere si cubre el clip.

        Opciones de composicion real:
          - `fuente_cmyk` (4 bytes 0..255), `opm`, `ais`: si el operador de
            pintado tiene overprint activo se usa `overprint_rgb_pixel` sobre
            el color del destino antes de componer con `alfa`/`modo`.
          - `knockout=True` y `backdrop` (pixel RGBA premultiplicado inicial):
            composicion knockout con `componer_knockout_pixel` y `cobertura`.
        Estas opciones desactivan el pintado diferido (que solo es valido
        para relleno Normal opaco uniforme sin SMask).
        """
        rgb = tuple(int(c) & 255 for c in rgb[:3])
        alfa = max(0, min(255, int(alfa)))
        cobertura = max(0, min(255, int(cobertura)))
        avanzado = (fuente_cmyk is not None or knockout or cobertura != 255 or
                    ais)
        if (not avanzado and alfa == 255 and modo == 'Normal' and not smask and
                self._cubre(x0, y0, x1, y1)):
            self.pendiente = rgb
            return
        self.vaciar_pendiente()
        for y in range(max(0, int(y0)), min(self.H, int(y1))):
            for x in range(max(0, int(x0)), min(self.W, int(x1))):
                if self.clip.L[y] <= x < self.clip.R[y]:
                    i = y * self.W + x
                    actual = self.fb[i]
                    if knockout:
                        bd = backdrop if backdrop is not None else (0, 0, 0, 0)
                        self.fb[i] = componer_knockout_pixel(
                            actual, bd, rgb, alfa, cobertura)
                        continue
                    color = rgb
                    if fuente_cmyk is not None:
                        # destino RGB recto (si el pixel es premul con alfa,
                        # se aproxima sobre blanco para la simulacion)
                        inv = 255 - actual[3]
                        fondo_rgb = tuple(min(255, actual[k] + inv)
                                          for k in range(3))
                        color = overprint_rgb_pixel(fondo_rgb, fuente_cmyk,
                                                    opm, 255, ais)
                    if modo == 'Normal':
                        self.fb[i] = pixel_normal(actual, color, alfa)
                    else:
                        # blend separable sobre fondo opaco; conserva alfa
                        bl = pixel_blend_opaco(
                            (actual[0], actual[1], actual[2], 255), color,
                            alfa, modo)
                        self.fb[i] = (bl[0], bl[1], bl[2], max(actual[3], 255)
                                      if actual[3] == 255 else actual[3])

    def encoger_clip(self, nuevas_filas):
        """clip = clip ∩ nuevo; pinta las franjas removidas con el pendiente."""
        nuevas = list(nuevas_filas)
        for y in range(self.H):
            oldL, oldR = self.clip.L[y], self.clip.R[y]
            l2, r2 = nuevas[y] if y < len(nuevas) else (0, 0)
            l2 = max(0, min(self.W, int(l2)))
            r2 = max(0, min(self.W, int(r2)))
            nL = max(oldL, l2)
            nR = min(oldR, r2)
            if nL >= nR:
                if self.pendiente is not None:
                    self._pintar_span(y, oldL, oldR, self.pendiente)
                self.clip.L[y] = self.clip.R[y] = 0
            else:
                if self.pendiente is not None:
                    self._pintar_span(y, oldL, nL, self.pendiente)
                    self._pintar_span(y, nR, oldR, self.pendiente)
                self.clip.L[y], self.clip.R[y] = nL, nR

    def vaciar_pendiente(self):
        if self.pendiente is None:
            return
        rgb = self.pendiente
        for y in range(self.H):
            self._pintar_span(y, self.clip.L[y], self.clip.R[y], rgb)
        self.pendiente = None

    def volcar_pagina_sobre_blanco(self):
        """Compone el framebuffer sobre blanco y devuelve bytes RGB 8 bits."""
        self.vaciar_pendiente()
        salida = bytearray()
        for r, g, b, a in self.fb:
            inv = 255 - a
            salida.append(min(255, r + inv))
            salida.append(min(255, g + inv))
            salida.append(min(255, b + inv))
        return bytes(salida)


class LienzoReferencia:
    """Framebuffer RGBA premultiplicado de referencia en Python puro.

    Implementa el modelo completo de transparencia para pruebas y como
    oraculo legible del puente BF:

      - pinta rectangulos con los 16 modos, alfa de relleno (`ca`), plano de
        cobertura, clip rectangular y clip por cobertura/path exacto;
      - grupos de transparencia aislados y no aislados (`abrir_grupo` /
        `cerrar_grupo`) con backdrop copiado del destino, alfa de grupo,
        modo de mezcla, SMask de luminosidad o alfa horneada y knockout;
      - `/Group /CS` (DeviceGray/DeviceRGB/DeviceCMYK): la mezcla de los
        elementos dentro del grupo se hace en ese espacio y el resultado
        se convierte de vuelta a RGB;
      - SMasks anidadas: cada cierre de grupo acepta su propia SMask, de
        modo que un grupo interno con mascara se compone dentro del externo
        y este aplica ademas la suya.
    """

    def __init__(self, W, H, cs='DeviceRGB', fondo=None):
        self.W = int(W)
        self.H = int(H)
        self.cs = cs
        if fondo is None:
            self.fb = [(0, 0, 0, 0)] * (self.W * self.H)
        else:
            self.fb = [tuple(int(v) & 255 for v in px[:4]) for px in fondo]
            if len(self.fb) != self.W * self.H:
                raise ValueError('fondo de longitud incorrecta')
        self.clip_rect = ClipRect(0, 0, self.W, self.H)
        self.clip_cov = None
        self.clip_env = None
        self.ca = 255
        self.CA = 255
        self.blend = 'Normal'
        self.smask = None
        self.knockout = False
        self.ri = 'RelativeColorimetric'
        self.tr = None
        self._tr_tabla = None
        self.pila_gs = []
        self.grupos = []

    # -- estado ------------------------------------------------------------
    def fijar_rgb(self, r, g, b, trazo=False, alfa=255):
        self.color = (int(r) & 255, int(g) & 255, int(b) & 255)
        if trazo:
            self.CA = int(alfa) & 255
        else:
            self.ca = int(alfa) & 255
        return self.color

    def aplicar_gs(self, gs):
        if isinstance(gs, dict):
            gs = extgstate_desde_pdf(gs)
        self.ca = gs.ca
        self.CA = gs.CA
        self.blend = normalizar_bm(gs.bm)
        self.smask = gs.smask
        self.ri = normalizar_intencion(getattr(gs, 'ri', 'RelativeColorimetric'))
        self.tr = getattr(gs, 'tr', None)
        self._tr_tabla = None
        return gs

    def _rgb_transfer(self, rgb):
        rgb = tuple(int(c) & 255 for c in rgb[:3])
        if self.tr is None:
            return rgb
        if self._tr_tabla is None:
            self._tr_tabla = tabla_transferencia(self.tr)
        return aplicar_transferencia(rgb, self._tr_tabla)

    def q(self):
        self.pila_gs.append({
            'ca': self.ca, 'CA': self.CA, 'blend': self.blend,
            'smask': self.smask, 'knockout': self.knockout,
            'ri': self.ri, 'tr': self.tr, '_tr_tabla': self._tr_tabla,
            'clip_rect': ClipRect(self.clip_rect.x0, self.clip_rect.y0,
                                  self.clip_rect.x1, self.clip_rect.y1),
            'clip_cov': None if self.clip_cov is None else self.clip_cov.copia(),
            'cs': self.cs,
        })

    def Q(self):
        if not self.pila_gs:
            return
        c = self.pila_gs.pop()
        self.ca, self.CA, self.blend = c['ca'], c['CA'], c['blend']
        self.smask, self.knockout = c['smask'], c['knockout']
        self.ri = c.get('ri', 'RelativeColorimetric')
        self.tr = c.get('tr')
        self._tr_tabla = c.get('_tr_tabla')
        self.clip_rect, self.clip_cov = c['clip_rect'], c['clip_cov']
        self.cs = c['cs']

    # -- clips -------------------------------------------------------------
    def aplicar_clip_rect(self, x0, y0, x1, y1):
        self.clip_rect.intersecar(x0, y0, x1, y1)
        return self.clip_rect

    def aplicar_clip_cobertura(self, cobertura):
        if isinstance(cobertura, ClipCobertura):
            datos = cobertura.datos
        else:
            datos = list(cobertura)
        if len(datos) != self.W * self.H:
            raise ValueError('cobertura de longitud incorrecta')
        if self.clip_cov is None:
            self.clip_cov = ClipCobertura(self.W, self.H, datos)
        else:
            self.clip_cov.intersecar(datos)
        return self.clip_cov

    def aplicar_clip_poligono(self, vertices, regla='nonzero', muestras=4):
        cov = cobertura_poligono(self.W, self.H, vertices, regla=regla,
                                 muestras=muestras)
        return self.aplicar_clip_cobertura(cov)

    # -- buffers -----------------------------------------------------------
    def _destino(self):
        if self.grupos:
            return self.grupos[-1]['buffer']
        return self.fb

    def _cs_actual(self):
        if self.grupos and self.grupos[-1].get('cs'):
            return self.grupos[-1]['cs']
        return self.cs

    def pixel(self, x, y):
        return self.fb[y * self.W + x]

    def _cobertura(self, x, y, cobertura):
        cov = 255
        if self.clip_cov is not None:
            cov = ca.mul255(cov, self.clip_cov.cobertura(x, y))
        if cobertura is not None:
            if isinstance(cobertura, ClipCobertura):
                cov = ca.mul255(cov, cobertura.cobertura(x, y))
            else:
                cov = ca.mul255(cov, int(cobertura[y * self.W + x]) & 255)
        return cov

    def pintar_rect(self, x0, y0, x1, y1, rgb, alfa=None, modo=None,
                    cs=None, knockout=None, plano=None, smask=None,
                    cobertura=None):
        """Pinta un rectangulo con el estado actual o los argumentos dados."""
        if alfa is None:
            alfa = self.ca
        else:
            alfa = ca.mul255(int(alfa) & 255, self.ca)
        if modo is None:
            modo = self.blend
        if knockout is None:
            knockout = (self.grupos[-1].get('knockout', False)
                        if self.grupos else self.knockout)
        buf = self._destino()
        ix0 = max(0, int(x0), self.clip_rect.x0)
        iy0 = max(0, int(y0), self.clip_rect.y0)
        ix1 = min(self.W, int(x1), self.clip_rect.x1)
        iy1 = min(self.H, int(y1), self.clip_rect.y1)
        cs_eff = cs if cs is not None else self._cs_actual()
        if cs_eff in ('DeviceRGB', '/DeviceRGB', None, 'RGB'):
            cs_arg = None
        else:
            cs_arg = cs_eff
        rgb = self._rgb_transfer(tuple(int(v) & 255 for v in rgb[:3]))
        for y in range(iy0, iy1):
            base = y * self.W
            for x in range(ix0, ix1):
                i = base + x
                cov = self._cobertura(x, y, cobertura)
                if plano is not None:
                    cov = ca.mul255(cov, int(plano[i]) & 255)
                if smask is not None:
                    if isinstance(smask, (list, tuple)):
                        if len(smask) == self.W * self.H:
                            cov = ca.mul255(cov, int(smask[i]) & 255)
                    elif isinstance(smask, SMask):
                        pass
                if cov == 0:
                    continue
                buf[i] = ca.pixel_blend(buf[i], rgb, alfa, modo,
                                        knockout=bool(knockout),
                                        cobertura=cov, cs=cs_arg)
        return buf

    def pintar_pixel(self, x, y, rgb, alfa=255, modo='Normal', cs=None,
                     cobertura=255):
        if not (0 <= x < self.W and 0 <= y < self.H):
            return
        if not self.clip_rect.contiene(x, y):
            return
        rgb = self._rgb_transfer(rgb)
        cov = self._cobertura(x, y, None)
        cov = ca.mul255(cov, cobertura)
        if cov == 0:
            return
        buf = self._destino()
        i = y * self.W + x
        cs_arg = None if cs in (None, 'DeviceRGB', '/DeviceRGB', 'RGB') else cs
        buf[i] = ca.pixel_blend(buf[i], rgb, alfa, modo,
                                cobertura=cov, cs=cs_arg)

    # -- grupos ------------------------------------------------------------
    def abrir_grupo(self, grupo=None, aislado=None, knockout=None, cs=None,
                    backdrop=None, bbox=None):
        """Abre un grupo de transparencia (aislado o no, con /CS y /K)."""
        if isinstance(grupo, GrupoTransparencia):
            if aislado is None:
                aislado = grupo.i
            if knockout is None:
                knockout = grupo.k
            if cs is None:
                cs = grupo.cs
        elif isinstance(grupo, dict):
            g = GrupoTransparencia.desde_pdf(grupo)
            if g is not None:
                if aislado is None:
                    aislado = g.i
                if knockout is None:
                    knockout = g.k
                if cs is None:
                    cs = g.cs
        if aislado is None:
            aislado = False
        if knockout is None:
            knockout = False
        if cs is None:
            cs = self._cs_actual()
        padre = self._destino()
        if aislado:
            buf = [(0, 0, 0, 0)] * (self.W * self.H)
            fondo_grupo = None
        else:
            if backdrop is not None:
                buf = [tuple(int(v) & 255 for v in px[:4]) for px in backdrop]
            else:
                buf = list(padre)
            fondo_grupo = list(padre)
        self.pila_gs.append({
            'ca': self.ca, 'CA': self.CA, 'blend': self.blend,
            'smask': self.smask, 'knockout': self.knockout,
            'clip_rect': ClipRect(self.clip_rect.x0, self.clip_rect.y0,
                                  self.clip_rect.x1, self.clip_rect.y1),
            'clip_cov': None if self.clip_cov is None else self.clip_cov.copia(),
            'cs': self.cs,
        })
        self.ca = 255
        self.CA = 255
        self.blend = 'Normal'
        self.smask = None
        self.knockout = knockout
        self.cs = cs
        self.grupos.append({
            'buffer': buf, 'aislado': bool(aislado),
            'knockout': bool(knockout), 'cs': cs,
            'backdrop': fondo_grupo, 'bbox': bbox,
        })
        return self.grupos[-1]

    def cerrar_grupo(self, alfa=255, modo=None, smask=None, plano=None,
                     cs=None, knockout=None, alfa_grupo=None):
        """Cierra el grupo actual y lo compone sobre el destino padre."""
        if not self.grupos:
            return None
        g = self.grupos.pop()
        # restaurar estado guardado al abrir
        if self.pila_gs:
            c = self.pila_gs.pop()
            self.ca, self.CA, self.blend = c['ca'], c['CA'], c['blend']
            self.smask, self.knockout = c['smask'], c['knockout']
            self.clip_rect, self.clip_cov = c['clip_rect'], c['clip_cov']
            self.cs = c['cs']
        if alfa_grupo is not None:
            alfa = alfa_grupo
        if modo is None:
            modo = 'Normal'
        if knockout is None:
            knockout = g['knockout']
        buf = g['buffer']
        dest = self._destino()
        # SMask del grupo: si es una lista de pixeles premultiplicados se
        # hornea en el acto (luminosidad/alfa con BC/TR); admite SMask o
        # dict PDF y composicion anidada porque cada cierre tiene la suya.
        if smask is not None:
            mascara = self._hornear_mascara(smask)
            if plano is None:
                plano = mascara
            else:
                plano = [ca.mul255(int(plano[i]) & 255, int(mascara[i]) & 255)
                         for i in range(len(mascara))]
        cs_blend = cs if cs is not None else g['cs']
        cs_arg = None if cs_blend in (None, 'DeviceRGB', '/DeviceRGB', 'RGB') \
            else cs_blend
        for i in range(self.W * self.H):
            px = plano[i] if plano is not None else None
            if g['aislado']:
                dest[i] = componer_grupo_pixel(
                    dest[i], buf[i], alfa, px, modo=modo, aislado=True,
                    knockout=bool(knockout), cs=cs_arg)
            else:
                # El buffer ya partio del backdrop: aplicar alfa/modo/plano
                # sin recomponer dos veces el fondo.
                dest[i] = componer_grupo_pixel(
                    dest[i], buf[i], alfa, px, modo=modo, aislado=False,
                    knockout=bool(knockout), backdrop=g['backdrop'][i]
                    if g.get('backdrop') is not None else dest[i],
                    cs=cs_arg)
        return dest

    def _hornear_mascara(self, smask):
        """Convierte un SMask (lista de pixeles, SMask o dict) en plano."""
        if isinstance(smask, (list, tuple)) and smask and isinstance(
                smask[0], (list, tuple)):
            # lista de pixeles premultiplicados del grupo /G
            return hornear_smask(smask, s='Luminosity')
        if isinstance(smask, SMask):
            datos = smask.g
            if datos is None:
                datos = []
            elif isinstance(datos, (list, tuple)) and datos and isinstance(
                    datos[0], (list, tuple)):
                return hornear_smask(datos, smask=smask)
            return datos
        if isinstance(smask, dict):
            s = str(smask.get('S', 'Luminosity')).lstrip('/')
            bc = smask.get('BC', (0, 0, 0))
            if len(bc) == 3 and all(float(c) <= 1.0 for c in bc):
                bc = tuple(ca.pdf_a_byte(float(c)) for c in bc)
            tr = smask.get('TR')
            g = smask.get('G')
            if isinstance(g, (list, tuple)) and g and isinstance(
                    g[0], (list, tuple)):
                return hornear_smask(g, s=s, bc=bc, tr=tr)
            if s in ('Alpha', 'A') and isinstance(g, (list, tuple)):
                return hornear_smask_alpha(g, tr=tr)
            if isinstance(g, (list, tuple)):
                return hornear_smask_luminosidad(g, bc=bc, tr=tr)
            return [int(v) & 255 for v in (g or [])]
        return list(smask)

    def volcar_sobre_blanco(self):
        salida = bytearray()
        for r, g, b, a in self.fb:
            inv = 255 - a
            salida.append(min(255, r + inv))
            salida.append(min(255, g + inv))
            salida.append(min(255, b + inv))
        return bytes(salida)

    def volcar_buffer(self):
        return list(self.fb)


class EstadoGrafico:
    """Estado grafico de referencia con pila q/Q completa (Python)."""

    def __init__(self, W=1000, H=1000):
        self.W = W
        self.H = H
        self.pagina = (0, 0)
        self.ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        self.trazo = 1.0
        self.espacios = RegistroEspacios()
        self.cs_fill = self.espacios.por_nombre('DeviceRGB')
        self.cs_stroke = self.espacios.por_nombre('DeviceRGB')
        self.rgb_fill = (0, 0, 0)
        self.rgb_stroke = (0, 0, 0)
        self.ca = 255
        self.CA = 255
        self.blend = 'Normal'
        self.smask: Optional[SMask] = None
        self.op = False
        self.OP = False
        self.opm = 0
        self.ais = False
        self.blend_id = 0
        self.ri = 'RelativeColorimetric'
        self.tr = None
        self._tr_tabla = None
        self.patron_fill = None
        self.patron_stroke = None
        self.shading_actual = None
        self.clip = ClipRect(0, 0, W, H)
        self.clip_env: Optional[ClipEnvolvente] = None
        self.grupo_pagina: Optional[GrupoTransparencia] = None
        self.texto = {'fs': 0.0, 'tc': 0.0, 'tw': 0.0, 'tz': 1.0,
                      'tl': 0.0}
        self.pila = []
        self.pendiente = None

    def q(self):
        copia = {
            'ctm': self.ctm, 'trazo': self.trazo,
            'cs_fill': self.cs_fill, 'cs_stroke': self.cs_stroke,
            'rgb_fill': self.rgb_fill, 'rgb_stroke': self.rgb_stroke,
            'ca': self.ca, 'CA': self.CA, 'blend': self.blend,
            'smask': self.smask, 'op': self.op, 'OP': self.OP,
            'opm': self.opm, 'ais': self.ais, 'blend_id': self.blend_id,
            'ri': self.ri, 'tr': self.tr, '_tr_tabla': self._tr_tabla,
            'patron_fill': self.patron_fill,
            'patron_stroke': self.patron_stroke,
            'shading_actual': self.shading_actual, 'clip': ClipRect(
                self.clip.x0, self.clip.y0, self.clip.x1, self.clip.y1),
            'clip_env': None if self.clip_env is None else [
                (self.clip_env.L[y], self.clip_env.R[y])
                for y in range(self.H)],
            'texto': dict(self.texto),
        }
        self.pila.append(copia)

    def Q(self):
        if not self.pila:
            return
        # Al salir de un ambito con pintado pendiente, se materializa.
        if self.pendiente is not None:
            self.pendiente = None
        c = self.pila.pop()
        self.ctm = c['ctm']
        self.trazo = c['trazo']
        self.cs_fill = c['cs_fill']
        self.cs_stroke = c['cs_stroke']
        self.rgb_fill = c['rgb_fill']
        self.rgb_stroke = c['rgb_stroke']
        self.ca = c['ca']
        self.CA = c['CA']
        self.blend = c['blend']
        self.smask = c['smask']
        self.op = c.get('op', False)
        self.OP = c.get('OP', False)
        self.opm = c.get('opm', 0)
        self.ais = c.get('ais', False)
        self.blend_id = c.get('blend_id', 0)
        self.ri = c.get('ri', 'RelativeColorimetric')
        self.tr = c.get('tr')
        self._tr_tabla = c.get('_tr_tabla')
        self.patron_fill = c.get('patron_fill')
        self.patron_stroke = c.get('patron_stroke')
        self.shading_actual = c.get('shading_actual')
        self.clip = c['clip']
        if c['clip_env'] is not None:
            self.clip_env = ClipEnvolvente(self.W, self.H, c['clip_env'])
        else:
            self.clip_env = None
        self.texto = c['texto']

    def aplicar_cm(self, a, b, c, d, e, f):
        A, B, C, D, E, F = self.ctm
        self.ctm = (a * A + b * C, a * B + b * D,
                    c * A + d * C, c * B + d * D,
                    e * A + f * C + E, e * B + f * D + F)

    def fijar_cs(self, nombre, trazo=False):
        if isinstance(nombre, EspacioColor):
            esp = nombre
        else:
            esp = self.espacios.por_nombre(nombre)
        if trazo:
            self.patron_stroke = None
        else:
            self.patron_fill = None
        rgb = esp.color_inicial()
        if trazo:
            self.cs_stroke = esp
            self.rgb_stroke = rgb
        else:
            self.cs_fill = esp
            self.rgb_fill = rgb

    def fijar_color(self, componentes, trazo=False):
        esp = self.cs_stroke if trazo else self.cs_fill
        if trazo:
            self.patron_stroke = None
        else:
            self.patron_fill = None
        rgb = esp.resolver(componentes)
        if trazo:
            self.rgb_stroke = rgb
        else:
            self.rgb_fill = rgb

    def fijar_gris(self, g, trazo=False):
        rgb = self.espacios.por_nombre('DeviceGray').resolver((g,))
        if trazo:
            self.cs_stroke = self.espacios.por_nombre('DeviceGray')
            self.rgb_stroke = rgb
        else:
            self.cs_fill = self.espacios.por_nombre('DeviceGray')
            self.rgb_fill = rgb

    def fijar_rgb(self, r, g, b, trazo=False):
        rgb = self.espacios.por_nombre('DeviceRGB').resolver((r, g, b))
        if trazo:
            self.cs_stroke = self.espacios.por_nombre('DeviceRGB')
            self.rgb_stroke = rgb
        else:
            self.cs_fill = self.espacios.por_nombre('DeviceRGB')
            self.rgb_fill = rgb

    def fijar_cmyk(self, c, m, y, k, trazo=False):
        rgb = self.espacios.por_nombre('DeviceCMYK').resolver((c, m, y, k))
        if trazo:
            self.cs_stroke = self.espacios.por_nombre('DeviceCMYK')
            self.rgb_stroke = rgb
        else:
            self.cs_fill = self.espacios.por_nombre('DeviceCMYK')
            self.rgb_fill = rgb

    def aplicar_gs(self, gs: ExtGState):
        if isinstance(gs, dict):
            gs = extgstate_desde_pdf(gs)
        self.ca = gs.ca
        self.CA = gs.CA
        self.blend = modo_efectivo(gs.bm)
        self.blend_id = gs.bm_efectivo()
        self.smask = gs.smask
        self.op = bool(gs.op)
        self.OP = bool(gs.OP)
        self.opm = 1 if int(gs.opm) == 1 else 0
        self.ais = bool(gs.ais)
        self.ri = normalizar_intencion(getattr(gs, 'ri', 'RelativeColorimetric'))
        self.tr = getattr(gs, 'tr', None)
        self._tr_tabla = None

    def transferencia(self):
        """Tabla 256 de /TR del estado actual (None si identidad)."""
        if self.tr is None:
            return None
        if self._tr_tabla is None:
            self._tr_tabla = tabla_transferencia(self.tr)
        return self._tr_tabla

    def rgb_con_transfer(self, rgb):
        t = self.transferencia()
        return tuple(int(c) & 255 for c in rgb[:3]) if t is None \
            else aplicar_transferencia(rgb, t)

    def overprint_actual(self, trazo=False):
        return bool(self.OP if trazo else self.op)

    def aplicar_overprint_estado(self, rgb_fondo, fuente_cmyk=None,
                                 fuente_rgb=None, trazo=False, ais=None):
        """Aplica el estado actual: overprint si op/OP activo, si no color normal."""
        act = self.overprint_actual(trazo)
        alfa = self.CA if trazo else self.ca
        if ais is None:
            ais = self.ais
        if not act or fuente_cmyk is None:
            if fuente_rgb is not None:
                return pixel_normal((rgb_fondo[0], rgb_fondo[1], rgb_fondo[2],
                                     255), fuente_rgb, alfa)[:3]
            gris = ca.cmyk_a_rgb(*[int(c) & 255 for c in fuente_cmyk[:4]]) \
                if fuente_cmyk is not None else rgb_fondo
            return gris
        return overprint_rgb_pixel(rgb_fondo, fuente_cmyk, self.opm, alfa, ais)

    def aplicar_overprint_cmyk(self, fondo_cmyk, fuente_cmyk, trazo=False):
        """Referencia CMYK del estado: overprint si op/OP esta activo."""
        act = self.overprint_actual(trazo)
        alfa = self.CA if trazo else self.ca
        if not act:
            # sin overprint: normal opaco con alfa (en CMYK no hay blend
            # separable estandar; Normal intercambia colorantes con alfa)
            inv = 255 - alfa
            return tuple((int(fuente_cmyk[i]) * alfa +
                          int(fondo_cmyk[i]) * inv + 127) // 255
                         for i in range(4))
        return pintar_overprint_cmyk(fondo_cmyk, fuente_cmyk, self.opm,
                                     alfa, self.ais)

    def aplicar_gs_nombre(self, extgstates, nombre, recursos=None,
                          resolver=None):
        """Aplica /GS gs desde un diccionario ya extraido o un resolver."""
        obj = None
        if isinstance(extgstates, dict):
            obj = extgstates.get(nombre)
        if obj is None and resolver is not None and recursos is not None:
            obj = resolver.recurso(recursos, 'ExtGState', nombre)
        if obj is None:
            return None
        desc = obj.dic if hasattr(obj, 'dic') and isinstance(obj.dic, dict) else obj
        gs = desc if isinstance(desc, ExtGState) else extgstate_desde_pdf(desc)
        self.aplicar_gs(gs)
        return gs

    def fijar_patron(self, nombre, patron=None, trazo=False):
        """`/Pattern cs /P scn`: fija el patron de relleno o trazo actual."""
        if trazo:
            self.patron_stroke = (nombre, patron)
        else:
            self.patron_fill = (nombre, patron)
        return patron

    def aplicar_sh(self, shading):
        """Operador `sh`: sombreado actual (el pintado lo hace el lienzo)."""
        self.shading_actual = shading
        return shading

    def aplicar_clip_rect(self, x0, y0, x1, y1):
        self.clip.intersecar(x0, y0, x1, y1)
        if self.clip_env is not None:
            self.clip_env.intersecar(
                [(self.clip.x0, self.clip.x1) if self.clip.y0 <= y < self.clip.y1
                 else (0, 0) for y in range(self.H)])

    def aplicar_clip_env(self, filas):
        if self.clip_env is None:
            self.clip_env = ClipEnvolvente(self.W, self.H)
        self.clip_env.intersecar(filas)


# ---------------------------------------------------------------------------
# 4. Nombre -> hash modular (compartido por lector.py y pdfparse.py)
# ---------------------------------------------------------------------------

HASH_MOD = 251


def hash_nombre(nombre) -> int:
    """Hash polinomico mod 251 de un nombre PDF (sin la barra inicial)."""
    if isinstance(nombre, bytes):
        datos = nombre
    else:
        datos = str(nombre).encode('latin-1', 'ignore')
    h = 0
    for c in datos:
        h = (h * 5 + c) % HASH_MOD
    return h


def resumen_nombre(nombre) -> int:
    """El resumen con el que se comparan los nombres del PDF: base 257, módulo
    2^64.  Es exacto hasta los siete bytes; más allá, una coincidencia es
    cosa de uno entre 2^64.  En BF lo calcula Parser._hash_paso."""
    datos = nombre if isinstance(nombre, bytes) else str(nombre).encode('latin-1')
    h = 0
    for c in datos:
        h = (h * 257 + c) % (1 << 64)
    return h


def emitir_hash_paso(b, byte, h, t, u, m, s, c251, flag):
    """h = (5*h + byte) mod 251 en las celdas `h` (0..250) y `byte`.

    `t`, `u`, `m`, `s`, `flag` son auxiliares a cero (distintas entre si y de
    `h`, `byte`, `c251`); `c251` contiene 251.  Conserva `byte` y deja los
    auxiliares a cero.
    """
    b.clear(t)
    for _ in range(5):
        b.copy(h, t, s)
    b.clear(h)
    b.move(t, h)
    b.copy(byte, h, s)
    # h <= 5*250 + 255 = 1505: seis pasadas de "si 251 <= h, h -= 251".
    for _ in range(6):
        b.lt(h, c251, u, t, m, s, scratch=flag)
        b.clear(m)
        b.set(m, 1)
        b.clear(t)
        b.copy(u, t, s)
        b.if_(t, lambda: b.clear(m))
        b.if_(m, lambda: b.sub(h, 251))
    for c in (u, m, s, t):
        b.clear(c)


# ---------------------------------------------------------------------------
# 5. Emisores Brainfuck sobre color_alfa.Marco (framebuffer RGBA premul)
# ---------------------------------------------------------------------------

def emitir_intersecar_scissor_celdas(b, M, x0c, y0c, x1c, y1c):
    """Scissor = scissor ∩ [x0c,x1c)x[y0c,y1c) con limites en celdas runtime."""
    with M.reserva(b, 18) as w:
        tmp, flag, noflag, tmp2 = w[0:4]
        c0, c1, v0, v1 = w[4:8]
        z = w[8]
        cw, ch = w[9], w[10]
        tmp3, tmp4, tmp5, tmp6 = w[11:15]
        b.clear(z)
        ca._poner(b, cw, M.W)
        ca._poner(b, ch, M.H)
        # x0 = clamp(x0c, 0, W)
        ca._max(b, M, z, x0c, c0, tmp, flag)
        ca._min(b, M, c0, cw, c0, tmp, flag)
        ca._min(b, M, cw, x1c, c1, tmp, flag)
        ca._max(b, M, c1, z, c1, tmp, flag)
        ca._max(b, M, M.c('CLIP_X0'), c0, v0, tmp, flag)
        ca._copiar(b, M, M.c('CLIP_X0'), v0, tmp)
        ca._min(b, M, M.c('CLIP_X1'), c1, v1, tmp, flag)
        ca._copiar(b, M, M.c('CLIP_X1'), v1, tmp)
        ca._lt(b, M, M.c('CLIP_X0'), M.c('CLIP_X1'), flag)
        ca._no1(b, M, flag, noflag, tmp2)
        def vacia_x():
            b.clear(M.c('CLIP_X0'))
            b.clear(M.c('CLIP_X1'))
        b.if_(noflag, vacia_x)
        # y0 / y1
        ca._max(b, M, z, y0c, c0, tmp, flag)
        ca._min(b, M, c0, ch, c0, tmp, flag)
        ca._min(b, M, ch, y1c, c1, tmp, flag)
        ca._max(b, M, c1, z, c1, tmp, flag)
        ca._max(b, M, M.c('CLIP_Y0'), c0, v0, tmp, flag)
        ca._copiar(b, M, M.c('CLIP_Y0'), v0, tmp)
        ca._min(b, M, M.c('CLIP_Y1'), c1, v1, tmp, flag)
        ca._copiar(b, M, M.c('CLIP_Y1'), v1, tmp)
        ca._lt(b, M, M.c('CLIP_Y0'), M.c('CLIP_Y1'), flag)
        ca._no1(b, M, flag, noflag, tmp2)
        def vacia_y():
            b.clear(M.c('CLIP_Y0'))
            b.clear(M.c('CLIP_Y1'))
        b.if_(noflag, vacia_y)
        for c in (tmp, flag, noflag, tmp2, c0, c1, v0, v1, z, cw, ch,
                  tmp3, tmp4, tmp5, tmp6):
            b.clear(c)


def _limites_rect_runtime(b, M, x0c, y0c, x1c, y1c, w):
    """Calcula en celdas w[0..3] los limites recortados al scissor."""
    bx0, by0, bx1, by1 = w[0:4]
    tmp, flag = w[4], w[5]
    ca._max(b, M, M.c('CLIP_X0'), x0c, bx0, tmp, flag)
    ca._min(b, M, M.c('CLIP_X1'), x1c, bx1, tmp, flag)
    ca._max(b, M, M.c('CLIP_Y0'), y0c, by0, tmp, flag)
    ca._min(b, M, M.c('CLIP_Y1'), y1c, by1, tmp, flag)
    return bx0, by0, bx1, by1


def emitir_pintar_rect_estado_normal(b, M, x0c, y0c, x1c, y1c,
                                     r_cell, g_cell, b_cell, alfa_cell,
                                     base=None):
    """Source-over Normal runtime: color recto y alfa en celdas 0..255.

    Recorta contra el scissor actual de M (CLIP_X0..CLIP_Y1) y pinta en `base`
    (por defecto M.fb).  Requiere un Marco con pasillo valido.
    """
    if base is None:
        base = M.fb
    with M.reserva(b, 28) as w:
        bx0, by0, bx1, by1 = w[0:4]
        lim_tmp, lim_flag = w[4], w[5]
        ca._max(b, M, M.c('CLIP_X0'), x0c, bx0, lim_tmp, lim_flag)
        ca._min(b, M, M.c('CLIP_X1'), x1c, bx1, lim_tmp, lim_flag)
        ca._max(b, M, M.c('CLIP_Y0'), y0c, by0, lim_tmp, lim_flag)
        ca._min(b, M, M.c('CLIP_Y1'), y1c, by1, lim_tmp, lim_flag)

        def cuerpo(pix, pix4):
            with M.reserva(b, 16) as ww:
                tmp, idxc = ww[0], ww[1]
                sr, sg, sb, sa = ww[2], ww[3], ww[4], ww[5]
                inv, m, d, out = ww[6], ww[7], ww[8], ww[9]
                ca._mul255(b, M, r_cell, alfa_cell, sr)
                ca._mul255(b, M, g_cell, alfa_cell, sg)
                ca._mul255(b, M, b_cell, alfa_cell, sb)
                ca._copiar(b, M, sa, alfa_cell, tmp)
                ca._poner(b, inv, 255)
                ca._restar(b, M, inv, sa, tmp)
                for k, src in ((0, sr), (1, sg), (2, sb)):
                    ca._leer_canal(b, M, base, pix4, k, d, idxc, tmp)
                    ca._mul255(b, M, d, inv, m)
                    b.clear(out)
                    b.copy(m, out, tmp)
                    b.copy(src, out, tmp)
                    ca._escribir_canal(b, M, base, pix4, k, out, idxc, tmp)
                ca._leer_canal(b, M, base, pix4, 3, d, idxc, tmp)
                ca._mul255(b, M, d, inv, m)
                b.clear(out)
                b.copy(m, out, tmp)
                b.copy(sa, out, tmp)
                ca._escribir_canal(b, M, base, pix4, 3, out, idxc, tmp)

        ca._iterar_rect(b, M, bx0, by0, bx1, by1, cuerpo)
        for c in (w[6], w[7], w[8]):
            b.clear(c)


def emitir_pintar_rect_directo_rgb(b, M, x0c, y0c, x1c, y1c,
                                   r_cell, g_cell, b_cell, base=None):
    """Escribe RGB opaco (A=255) sin leer el fondo, recortado al scissor."""
    if base is None:
        base = M.fb
    with M.reserva(b, 16) as w:
        bx0, by0, bx1, by1 = w[0:4]
        tmp, flag = w[4], w[5]
        ca._max(b, M, M.c('CLIP_X0'), x0c, bx0, tmp, flag)
        ca._min(b, M, M.c('CLIP_X1'), x1c, bx1, tmp, flag)
        ca._max(b, M, M.c('CLIP_Y0'), y0c, by0, tmp, flag)
        ca._min(b, M, M.c('CLIP_Y1'), y1c, by1, tmp, flag)

        def cuerpo(pix, pix4):
            with M.reserva(b, 8) as ww:
                tmp2, idxc, a255 = ww[0], ww[1], ww[2]
                ca._poner(b, a255, 255)
                for k, src in ((0, r_cell), (1, g_cell), (2, b_cell),
                               (3, a255)):
                    ca._escribir_canal(b, M, base, pix4, k, src, idxc, tmp2)

        ca._iterar_rect(b, M, bx0, by0, bx1, by1, cuerpo)
        for c in w[6:16]:
            b.clear(c)


def _pintar_intervalo_rgb(b, M, base, yc, x0c, x1c, r, g, bl):
    """Pinta [x0c,x1c) de la fila yc con RGB opaco directo (sin leer fondo)."""
    with M.reserva(b, 14) as w:
        ok, cnt, col4, row4, pix4, tmp, flag = w[0:7]
        ca._lt(b, M, x0c, x1c, ok)
        def cuerpo():
            b.clear(row4)
            ca._copiar(b, M, cnt, yc, tmp)
            def fase_y():
                ca._sumar(b, M, row4, M.c('K_FW'), tmp)
                b.sub(cnt, 1)
            b.while_(cnt, fase_y)
            b.clear(col4)
            ca._copiar(b, M, cnt, x0c, tmp)
            def fase_x():
                b.add(col4, 4)
                b.sub(cnt, 1)
            b.while_(cnt, fase_x)
            b.clear(pix4)
            b.copy(row4, pix4, tmp)
            b.copy(col4, pix4, tmp)
            ca._copiar(b, M, cnt, x1c, tmp)
            ca._restar(b, M, cnt, x0c, tmp)
            with M.reserva(b, 6) as ww:
                idxc, a255, t2 = ww[0], ww[1], ww[2]
                ca._poner(b, a255, 255)
                def pixel():
                    for k, src in ((0, r), (1, g), (2, bl), (3, a255)):
                        ca._escribir_canal(b, M, base, pix4, k, src,
                                           idxc, t2)
                    b.add(pix4, 4)
                    b.sub(cnt, 1)
                b.while_(cnt, pixel)
        b.if_(ok, cuerpo)
        for c in w:
            b.clear(c)


def emitir_encoger_clip_diferido_rgb(b, M, r, g, bl, lnew=None, rnew=None,
                                     lcur=None, rcur=None, base=None):
    """Version runtime de `color_alfa.emitir_encoger_clip_diferido`.

    Pinta las franjas que salen del clip con el color opaco (celdas r/g/bl) y
    actualiza L/R.  Pensado para clips que solo encogen con color dinamico.
    """
    if lcur is None:
        lcur = M.clipL
    if rcur is None:
        rcur = M.clipR
    if lnew is None:
        lnew = M.clipLn
    if rnew is None:
        rnew = M.clipRn
    if None in (lcur, rcur, lnew, rnew):
        raise ValueError('se necesita Marco(con_clip=True)')
    if base is None:
        base = M.fb
    with M.reserva(b, 34) as w:
        oldL, oldR, newL, newR, nL, nR = w[0:6]
        tmp, flag, noflag, tmp2 = w[6:10]
        ycnt = w[10]
        y = w[11]
        b.clear(y)
        ca._poner(b, ycnt, M.H)

        def fila():
            co.idx_get(b, M, lcur, y, oldL)
            co.idx_get(b, M, rcur, y, oldR)
            co.idx_get(b, M, lnew, y, newL)
            co.idx_get(b, M, rnew, y, newR)
            ca._max(b, M, oldL, newL, nL, tmp, flag)
            ca._min(b, M, oldR, newR, nR, tmp, flag)
            ca._lt(b, M, nL, nR, flag)
            ca._no1(b, M, flag, noflag, tmp2)

            def conserva():
                _pintar_intervalo_rgb(b, M, base, y, oldL, nL, r, g, bl)
                _pintar_intervalo_rgb(b, M, base, y, nR, oldR, r, g, bl)
                co.idx_set(b, M, lcur, y, nL)
                co.idx_set(b, M, rcur, y, nR)

            def vacia():
                _pintar_intervalo_rgb(b, M, base, y, oldL, oldR, r, g, bl)
                b.clear(nL)
                b.clear(nR)
                co.idx_set(b, M, lcur, y, nL)
                co.idx_set(b, M, rcur, y, nR)

            b.if_(flag, conserva)
            b.if_(noflag, vacia)
            b.add(y, 1)
            b.sub(ycnt, 1)

        b.while_(ycnt, fila)


def emitir_volcar_clip_pendiente_rgb(b, M, r, g, bl, lcur=None, rcur=None,
                                     base=None):
    """Vuelca el color pendiente (celdas runtime) en todo el clip actual."""
    if lcur is None:
        lcur = M.clipL
    if rcur is None:
        rcur = M.clipR
    if lcur is None or rcur is None:
        raise ValueError('se necesita Marco(con_clip=True)')
    if base is None:
        base = M.fb
    with M.reserva(b, 16) as w:
        L, R, tmp, flag = w[0:4]
        ycnt, y = w[4], w[5]
        b.clear(y)
        ca._poner(b, ycnt, M.H)

        def fila():
            co.idx_get(b, M, lcur, y, L)
            co.idx_get(b, M, rcur, y, R)
            _pintar_intervalo_rgb(b, M, base, y, L, R, r, g, bl)
            b.add(y, 1)
            b.sub(ycnt, 1)

        b.while_(ycnt, fila)


def emitir_volcar_ppm_sobre_blanco(b, M, base=None):
    """Emite los W*H*3 bytes RGB de la pagina componiendo RGBA premul sobre blanco.

    C_out = C' + (255 - A).  Usa el buffer `base` (por defecto M.fb) y deja el
    puntero de salida listo para el PPM del host.
    """
    if base is None:
        base = M.fb
    with M.reserva(b, 16) as w:
        cnt, pix, tmp, idxc = w[0:4]
        cr, cg, cb, c_al = w[4], w[5], w[6], w[7]
        inv, val = w[8], w[9]
        b.clear(pix)
        ca._poner(b, cnt, M.W * M.H)

        def pixel():
            ca._leer_canal(b, M, base, pix, 0, cr, idxc, tmp)
            ca._leer_canal(b, M, base, pix, 1, cg, idxc, tmp)
            ca._leer_canal(b, M, base, pix, 2, cb, idxc, tmp)
            ca._leer_canal(b, M, base, pix, 3, c_al, idxc, tmp)
            ca._poner(b, inv, 255)
            ca._restar(b, M, inv, c_al, tmp)
            for src in (cr, cg, cb):
                b.clear(val)
                b.copy(src, val, tmp)
                b.copy(inv, val, tmp)
                b.out_cell(val)
            b.add(pix, 4)
            b.sub(cnt, 1)

        b.while_(cnt, pixel)


# ---------------------------------------------------------------------------
# 5b. Plan de color conectable y emisores BF de transformaciones
# ---------------------------------------------------------------------------

@dataclass
class PlanColor:
    """Plan de emision BF para un EspacioColor (tablas acotadas + emisor).

    `tipo` es uno de 'gray', 'rgb', 'cmyk', 'indexed', 'tinta', 'lut_md',
    'pattern'.  Las tablas viven en buffers de `color_alfa.Marco`:
      - 'indexed': `paleta` (256 tuplas RGB, 4 celdas/entrada en M.paleta),
      - 'tinta'  : `lut` 256 RGB (M.lut, 4 celdas/entrada),
      - 'lut_md' : `lut_md` LUTMultidimensional (3 celdas/muestra en M.lut_md).

    `resolver_bytes(componentes_bytes)` es la referencia Python exacta del
    emisor BF (cuantizacion de la LUT incluida); para espacios Device y
    tablas 1D de 256 coincide ademas con `EspacioColor.resolver`.
    """

    nombre: str
    tipo: str
    ncomp: int
    hival: int = 255
    paleta: object = None
    lut: object = None
    lut_md: object = None
    espacio: object = None

    @property
    def celdas(self):
        if self.paleta is not None:
            return 1024
        if self.lut is not None:
            return 1024
        if self.lut_md is not None:
            return len(self.lut_md.datos)
        return 0

    def resolver_bytes(self, componentes):
        comps = [max(0, min(255, int(c) & 255)) if not isinstance(c, float)
                 else max(0, min(255, int(round(c)))) for c in componentes]
        if self.tipo == 'gray':
            g = comps[0] if comps else 0
            return (g, g, g)
        if self.tipo == 'rgb':
            c = comps + [0, 0, 0]
            return (c[0], c[1], c[2])
        if self.tipo == 'cmyk':
            c = comps + [0, 0, 0, 1]
            return ca.cmyk_a_rgb(c[0], c[1], c[2], c[3])
        if self.tipo == 'indexed':
            idx = comps[0] if comps else 0
            idx = max(0, min(self.hival, idx))
            return tuple(self.paleta[idx][:3])
        if self.tipo == 'tinta':
            t = comps[0] if comps else 0
            return tuple(self.lut[t][:3])
        if self.tipo == 'lut_md':
            return self.lut_md.resolver_bytes(comps)
        if self.tipo == 'pattern':
            if self.espacio is not None:
                return tuple(self.espacio.resolver(
                    [c / 255.0 for c in comps[:self.ncomp]])[:3])
            return (0, 0, 0)
        return (0, 0, 0)

    def componentes_a_bytes(self, componentes):
        """Componentes PDF nativos -> bytes 0..255 (previo a la LUT del plan)."""
        if self.espacio is not None and hasattr(self.espacio,
                                                'normalizar_componentes'):
            norm = self.espacio.normalizar_componentes(componentes)
        else:
            norm = tuple(_clamp01(componentes[i] if i < len(componentes)
                                  else 0.0) for i in range(self.ncomp))
        return [comp_a_byte(norm[i]) for i in range(self.ncomp)]

    def resolver(self, componentes):
        """Componentes PDF nativos -> RGB segun la referencia del plan BF."""
        return self.resolver_bytes(self.componentes_a_bytes(componentes))


def tabla_rgb_espacio(espacio, niveles=None, max_muestras=MAX_LUT_MD_DEFAULT):
    """Construye una `LUTMultidimensional` RGB acotada para un espacio.

    Para 1 componente devuelve una LUT de 256 entradas exacta en bytes
    (`niveles` ignorado) en forma de lista RGB?  No: siempre devuelve
    `(niveles, LUTMultidimensional)`; con 1 componente los niveles son 16 y
    se muestrea en q/15, pero para Gray/CalGray/ICCGray el plan usa la ruta
    exacta de 256 entradas (`tipo='indexed'`/`'tinta'`).
    """
    if not isinstance(espacio, EspacioColor):
        espacio = espacio_desde_recurso(espacio)
    n = int(espacio.ncomp)
    if niveles is None:
        niveles = _niveles_md(n, cap=max_muestras)
    elif isinstance(niveles, int):
        niveles = [niveles] * n
    niveles = [int(x) for x in niveles]
    prod = 1
    for x in niveles:
        prod *= x
    if prod > max_muestras:
        raise ValueError('tabla RGB demasiado grande (%d muestras)' % prod)
    datos = bytearray()
    strides = []
    ac = 1
    for x in niveles:
        strides.append(ac)
        ac *= x
    for idx in range(prod):
        qs = [(idx // strides[i]) % niveles[i] for i in range(n)]
        tvals = [q / float(niveles[i] - 1) if niveles[i] > 1 else 0.0
                 for i, q in enumerate(qs)]
        try:
            if hasattr(espacio, 'desnormalizar_componentes'):
                rgb = espacio.resolver(
                    espacio.desnormalizar_componentes(tvals))
            else:
                rgb = espacio.resolver(tuple(tvals))
        except Exception:
            rgb = (0, 0, 0)
        datos.extend(int(rgb[k]) & 255 for k in range(3))
    return niveles, ca.LUTMultidimensional(niveles, bytes(datos))


def preparar_plan_color(espacio, niveles=None,
                        max_celdas=4 * MAX_LUT_MD_MUESTRAS):
    """Prepara el `PlanColor` de un EspacioColor o descriptor PDF.

    - DeviceGray/RGB/CMYK: emisores directos sin tabla.
    - Indexed (cualquier base): paleta 256 RGB precomputada.
    - Separation/DeviceN 1D (LUT 256): `tipo='tinta'`.
    - DeviceN multidimensional: `tipo='lut_md'` con su LUT acotada.
    - ICCBased/CalGray/CalRGB/Lab: Gray -> paleta 256 exacta en bytes
      (`tipo='indexed'`); 3/4 componentes -> LUT multidimensional cuantizada
      (por defecto 16^3 o 8^4 muestras, acotada a `max_celdas`).
    - Pattern: `tipo='pattern'` (el color lo da el pintor de patron).
    """
    if not isinstance(espacio, EspacioColor):
        espacio = espacio_desde_recurso(espacio)
    nombre = getattr(espacio, 'nombre', 'espacio')
    if isinstance(espacio, PatronEspacio):
        return PlanColor(nombre, 'pattern', espacio.ncomp, espacio=espacio)
    if isinstance(espacio, DeviceGray) and type(espacio) is DeviceGray:
        return PlanColor(nombre, 'gray', 1, espacio=espacio)
    if isinstance(espacio, DeviceRGB) and type(espacio) is DeviceRGB:
        return PlanColor(nombre, 'rgb', 3, espacio=espacio)
    if isinstance(espacio, DeviceCMYK) and type(espacio) is DeviceCMYK:
        return PlanColor(nombre, 'cmyk', 4, espacio=espacio)
    if isinstance(espacio, Indexed):
        return PlanColor(nombre, 'indexed', 1, hival=espacio.hival,
                         paleta=[tuple(c[:3]) for c in espacio.paleta],
                         espacio=espacio)
    if isinstance(espacio, Separation):
        return PlanColor(nombre, 'tinta', 1, lut=list(espacio.lut),
                         espacio=espacio)
    if isinstance(espacio, DeviceN):
        if getattr(espacio, 'lut_md', None) is not None:
            lut_md = espacio.lut_md
            if len(lut_md.datos) > max_celdas:
                raise ValueError('LUT multidimensional supera max_celdas')
            return PlanColor(nombre, 'lut_md', espacio.ncomp, lut_md=lut_md,
                             espacio=espacio)
        return PlanColor(nombre, 'tinta', 1, lut=list(espacio.lut),
                         espacio=espacio)
    n = int(espacio.ncomp)
    if n == 1:
        # paleta 256: indice = byte de componente; exacto en bytes
        paleta = [tuple(int(c) & 255 for c in espacio.resolver([i / 255.0])[:3])
                  for i in range(256)]
        return PlanColor(nombre, 'indexed', 1, hival=255, paleta=paleta,
                         espacio=espacio)
    # 3/4 componentes no Device (CalGray no; ICC/CalRGB/Lab): LUT acotada
    if n > 8:
        raise ValueError('espacio con demasiadas componentes para plan')
    max_muestras = min(MAX_LUT_MD_MUESTRAS, max(2, int(max_celdas) // 3))
    niveles = _niveles_md(n, cap=max_muestras, niveles=niveles)
    niveles, lut = tabla_rgb_espacio(espacio, niveles, max_muestras)
    if len(lut.datos) > max_celdas:
        raise ValueError('tabla RGB del plan supera max_celdas')
    return PlanColor(nombre, 'lut_md', n, lut_md=lut, espacio=espacio)


def cargar_plan_color(b, M, plan):
    """Carga las tablas de `plan` en los buffers de `color_alfa.Marco` M."""
    if plan.tipo == 'indexed':
        ca.cargar_paleta(b, M, plan.paleta)
    elif plan.tipo == 'tinta':
        ca.cargar_lut_tinta(b, M, plan.lut)
    elif plan.tipo == 'lut_md':
        ca.cargar_lut_md(b, M, plan.lut_md)
    return plan


def emitir_color_a_rgb(b, M, plan, componentes, r_cell, g_cell, b_cell):
    """Emite la conversion de un color `plan` a RGB en tres celdas (BF).

    `componentes` es la lista de celdas BF con las componentes ya escaladas a
    0..255 (igual que `comp_a_byte`).  Requiere haber llamado antes a
    `cargar_plan_color` y que M tenga los buffers pedidos (M.paleta, M.lut o
    M.lut_md).  Coincide con `plan.resolver_bytes`.
    """
    comps = list(componentes)
    if len(comps) < plan.ncomp and plan.tipo not in ('gray', 'rgb', 'cmyk',
                                                     'indexed', 'tinta'):
        raise ValueError('faltan componentes para el plan de color')
    if plan.tipo == 'gray':
        with M.reserva(b, 2) as w:
            tmp = w[0]
            ca._copiar(b, M, r_cell, comps[0], tmp)
            ca._copiar(b, M, g_cell, comps[0], tmp)
            ca._copiar(b, M, b_cell, comps[0], tmp)
    elif plan.tipo == 'rgb':
        with M.reserva(b, 2) as w:
            tmp = w[0]
            ca._copiar(b, M, r_cell, comps[0], tmp)
            ca._copiar(b, M, g_cell, comps[1], tmp)
            ca._copiar(b, M, b_cell, comps[2], tmp)
    elif plan.tipo == 'cmyk':
        cc = comps + [None] * 4
        with M.reserva(b, 4) as w:
            z, uno = w[0], w[1]
            b.clear(z)
            ca._poner(b, uno, 1)
            c = [cc[0] if cc[0] is not None else z,
                 cc[1] if cc[1] is not None else z,
                 cc[2] if cc[2] is not None else z,
                 cc[3] if cc[3] is not None else uno]
            ca.emitir_cmyk_a_rgb(b, M, c[0], c[1], c[2], c[3],
                                 r_cell, g_cell, b_cell)
    elif plan.tipo == 'indexed':
        if not comps:
            raise ValueError('Indexed necesita componente indice')
        with M.reserva(b, 2) as w:
            hv = w[0]
            ca._poner(b, hv, plan.hival)
            ca.emitir_indexado_a_rgb(b, M, comps[0], hv, r_cell, g_cell,
                                     b_cell)
    elif plan.tipo == 'tinta':
        t = comps[0] if comps else None
        if t is None:
            with M.reserva(b, 2) as w:
                b.clear(w[0])
                ca.emitir_tinta_a_rgb(b, M, w[0], r_cell, g_cell, b_cell)
        else:
            ca.emitir_tinta_a_rgb(b, M, t, r_cell, g_cell, b_cell)
    elif plan.tipo == 'lut_md':
        ca.emitir_lut_multidimensional(b, M, comps, plan.lut_md,
                                       r_cell, g_cell, b_cell)
    elif plan.tipo == 'pattern':
        with M.reserva(b, 2) as w:
            tmp = w[0]
            b.clear(tmp)
            ca._copiar(b, M, r_cell, tmp, w[1])
            ca._copiar(b, M, g_cell, tmp, w[1])
            ca._copiar(b, M, b_cell, tmp, w[1])
    else:
        raise ValueError('tipo de plan desconocido: %r' % (plan.tipo,))
    return plan


class LienzoBase:
    """Interfaz de lienzo de pintado (comun a streaming y framebuffer)."""

    def iniciar_pagina(self, b, entorno):
        pass

    def aplicar_clip_rect(self, b, entorno, x0, y0, x1, y1):
        pass

    def aplicar_clip_envolvente(self, b, entorno, filas):
        pass

    def aplicar_clip_cobertura(self, b, entorno, cobertura):
        pass

    def pintar_rect(self, b, entorno, x0, y0, x1, y1, rgb, alfa, modo):
        pass

    def abrir_grupo(self, b, entorno, grupo, aislado=True):
        pass

    def cerrar_grupo(self, b, entorno, grupo, alfa, modo, smask=None):
        pass

    def encoger_clip_diferido(self, b, entorno, filas, rgb):
        pass

    def volcar_pendiente(self, b, entorno, rgb):
        pass

    def pintar_pixel(self, b, entorno, x_cell, y_cell, r_cell, g_cell,
                     b_cell, alfa=255, alfa_cell=None):
        """Pinta un pixel suelto (source-over Normal) si hay framebuffer."""
        pass

    def pintar_sombreado(self, b, entorno, desc, region=None, M_dev=None,
                         extend=None, marco=None):
        """Operador `sh`: punto de llamada del pintor de sombreados."""
        return False

    def pintar_patron(self, b, entorno, patron, region=None, M_pagina=None,
                      cache=None, umbral=1):
        """Relleno con patron (tiling/PatternType2); devuelve True si pinto."""
        return False


class LienzoStreaming(LienzoBase):
    """Adaptador del camino v0.13 (pintado directo sin framebuffer).

    El lector ya emite las formas como ranuras por pixel; este lienzo solo
    registra los clips rectangulares (que el lector aplica a cada ranura) y
    documenta que alfa, blend, grupos/SMask y clip por envolvente se degradan
    a opaco Normal y al bbox del camino.
    """

    def __init__(self):
        self.capacidades = {
            'framebuffer': False, 'alfa': False, 'blend': False,
            'grupos': False, 'smask': False, 'clip_envolvente': False,
            'clip_rect': True, 'diferido': False,
        }


class LienzoColorAlfa(LienzoBase):
    """Conecta el modelo con `color_alfa.Marco` (RGBA premultiplicado).

    Se construye con un `Marco` ya dimensionado (W,H de compilacion) o con
    `(W,H)` y los buffers opcionales.  Expone los emisores de `color_alfa`
    listos para que `int_framebuffer`/`lector.py` los llamen:
      - `iniciar_pagina`: `iniciar_marco`.
      - `aplicar_clip_rect_celdas` / `aplicar_clip_envolvente_const`.
      - `pintar_rect_const` (color/alfa/modo constantes de compilacion) y
        `pintar_rect_estado_normal` (color/alfa/fronteras en celdas runtime).
      - `encoger_clip_diferido_rgb`, `volcar_pendiente_rgb`.
      - `hornear_smask_alpha/luminosidad`, `componer_grupo`, `volcar_buffer`.
    """

    def __init__(self, W, H, marco=None, con_grupo=False, con_mascara=False,
                 con_tabla=False, con_clip=False, con_paleta=False,
                 con_lut=False, **kw):
        self.marco = marco or ca.Marco(
            W, H, con_grupo=con_grupo, con_mascara=con_mascara,
            con_tabla=con_tabla, con_clip=con_clip, con_paleta=con_paleta,
            con_lut=con_lut, **kw)
        self.M = self.marco
        self.capacidades = {
            'framebuffer': True, 'alfa': True, 'blend': True,
            'blend_no_separable': True, 'grupos': bool(con_grupo),
            'grupos_no_aislados': bool(con_grupo),
            'knockout': bool(con_grupo), 'smask': bool(con_mascara),
            'smask_alpha': bool(con_mascara),
            'smask_luminosidad': bool(con_mascara),
            'clip_envolvente': bool(con_clip), 'clip_rect': True,
            'clip_cobertura': True, 'diferido': bool(con_clip),
        }

    def iniciar_pagina(self, b, entorno=None):
        ca.iniciar_marco(b, self.M)

    def aplicar_clip_rect(self, b, entorno, x0, y0, x1, y1):
        ca.emitir_intersecar_scissor(b, self.M, x0, y0, x1, y1)

    def aplicar_clip_rect_celdas(self, b, x0c, y0c, x1c, y1c):
        emitir_intersecar_scissor_celdas(b, self.M, x0c, y0c, x1c, y1c)

    def aplicar_clip_envolvente_const(self, b, filas):
        ca.cargar_clip_convexo(b, self.M, filas, base_l=self.M.clipLn,
                                base_r=self.M.clipRn)
        ca.emitir_intersecar_clip_convexo(b, self.M)

    def pintar_rect_const(self, b, x0, y0, x1, y1, rgb, alfa=255,
                          modo='Normal'):
        ca.emitir_pintar_rect(b, self.M, x0, y0, x1, y1, rgb, alfa=alfa,
                              modo=ca_modo(modo))

    def pintar_rect_alfa_plano(self, b, x0, y0, x1, y1, rgb, base_plano,
                               alfa_ca=255):
        ca.emitir_pintar_rect_alfa_plano(b, self.M, x0, y0, x1, y1, rgb,
                                         base_plano, alfa_ca=alfa_ca)

    def pintar_rect_estado_normal(self, b, x0c, y0c, x1c, y1c,
                                  r_cell, g_cell, b_cell, alfa_cell):
        emitir_pintar_rect_estado_normal(b, self.M, x0c, y0c, x1c, y1c,
                                         r_cell, g_cell, b_cell, alfa_cell)

    def pintar_rect_estado(self, b, entorno, x0, y0, x1, y1, rgb, alfa,
                           modo, constantes=False):
        """Pinta un rectangulo; `constantes=True` permite blend estatico.

        Con `constantes=False` los argumentos son celdas runtime: solo Normal
        se emite por ahora (emisor runtime generico); el resto se documenta
        como pendiente de la tabla de mezcla runtime.
        """
        if constantes:
            self.pintar_rect_const(b, x0, y0, x1, y1, rgb, alfa, modo)
        else:
            self.pintar_rect_estado_normal(b, x0, y0, x1, y1,
                                           rgb[0], rgb[1], rgb[2], alfa)

    def encoger_clip_diferido_rgb(self, b, r, g, bl, **kw):
        emitir_encoger_clip_diferido_rgb(b, self.M, r, g, bl, **kw)

    def volcar_pendiente_rgb(self, b, r, g, bl, **kw):
        emitir_volcar_clip_pendiente_rgb(b, self.M, r, g, bl, **kw)

    def hornear_smask_alpha(self, b, base_grupo, base_plano, tr=None, **kw):
        ca.emitir_hornear_smask_alpha(b, self.M, base_grupo, base_plano,
                                      tr=tr, **kw)

    def hornear_smask_luminosidad(self, b, base_grupo, base_plano,
                                  bc=(255, 255, 255), tr=None, **kw):
        ca.emitir_hornear_smask_luminosidad(b, self.M, base_grupo, base_plano,
                                            bc=bc, tr=tr, **kw)

    def componer_grupo(self, b, base_grupo, base_dest, base_plano=None,
                       alfa_grupo=255, modo='Normal', aislado=True,
                       knockout=False, cs=None, alfa_cell=None, **kw):
        ca.emitir_componer_grupo(b, self.M, base_grupo, base_dest,
                                 base_plano=base_plano, alfa_grupo=alfa_grupo,
                                 modo=modo, aislado=aislado,
                                 knockout=knockout, cs=cs, alfa_cell=alfa_cell,
                                 **kw)

    def hornear_smask(self, b, base_grupo, base_plano, smask=None,
                      s='Luminosity', bc=(0, 0, 0), tr=None, cs=None, **kw):
        if isinstance(smask, SMask):
            s, bc, tr = smask.s, smask.bc, smask.tr
        elif isinstance(smask, dict):
            s = str(smask.get('S', s)).lstrip('/')
            bc = smask.get('BC', bc)
            tr = smask.get('TR', tr)
        s = str(s).lstrip('/')
        if s in ('Alpha', 'A'):
            return ca.emitir_hornear_smask_alpha(b, self.M, base_grupo,
                                                 base_plano, tr=tr, **kw)
        if len(bc) == 3 and all(float(c) <= 1.0 for c in bc):
            bc = tuple(ca.pdf_a_byte(float(c)) for c in bc)
        return ca.emitir_hornear_smask_luminosidad(
            b, self.M, base_grupo, base_plano, bc=bc, tr=tr, **kw)

    def aplicar_mascara_grupo(self, b, base_grupo, base_plano, base_dest=None,
                              **kw):
        ca.emitir_aplicar_mascara_grupo(b, self.M, base_grupo, base_plano,
                                        base_dest=base_dest, **kw)

    def intersecar_cobertura(self, b, base_a, base_b, base_out=None, n=None):
        ca.emitir_intersecar_cobertura_planos(b, self.M, base_a, base_b,
                                              base_out=base_out, n=n)

    def volcar_buffer(self, b, base=None):
        ca.emitir_volcar_buffer(b, self.M, self.M.fb if base is None else base)

    def volcar_ppm_sobre_blanco(self, b, base=None):
        emitir_volcar_ppm_sobre_blanco(b, self.M, base=base)

    def preparar_color(self, espacio, niveles=None, **kw):
        """PlanColor conectable al lienzo para un espacio PDF o descriptor."""
        return preparar_plan_color(espacio, niveles=niveles, **kw)

    def cargar_color(self, b, plan):
        return cargar_plan_color(b, self.M, plan)

    def emitir_color(self, b, plan, componentes, r_cell, g_cell, b_cell):
        return emitir_color_a_rgb(b, self.M, plan, componentes,
                                  r_cell, g_cell, b_cell)

    def pintar_rect_overprint(self, b, x0, y0, x1, y1, fuente_cmyk,
                              opm=0, alfa=255, ais=False):
        ca.emitir_pintar_rect_overprint(b, self.M, x0, y0, x1, y1,
                                        fuente_cmyk, opm=opm, alfa=alfa,
                                        ais=ais)

    def inicializar_grupo(self, b, base_grupo, base_dest=None,
                          x0=0, y0=0, x1=None, y1=None):
        ca.emitir_inicializar_grupo(b, self.M, base_grupo, base_dest,
                                    x0=x0, y0=y0, x1=x1, y1=y1)

    def pintar_rect_knockout(self, b, x0, y0, x1, y1, cs, alfa=255,
                             cobertura=255, base_grupo=None,
                             base_backdrop=None):
        ca.emitir_pintar_rect_knockout(b, self.M, x0, y0, x1, y1, cs,
                                       alfa=alfa, cobertura=cobertura,
                                       base_grupo=base_grupo,
                                       base_backdrop=base_backdrop)

    def pintar_pixel(self, b, entorno, x_cell, y_cell, r_cell, g_cell,
                     b_cell, alfa=255, alfa_cell=None, pix4_cell=None):
        ca.emitir_pintar_pixel(b, self.M, x_cell, y_cell, r_cell, g_cell,
                               b_cell, alfa=alfa, alfa_cell=alfa_cell,
                               pix4_cell=pix4_cell)

    def aplicar_clip_cobertura(self, b, base_cobertura, base_dest=None,
                               base_grupo=None):
        """Aplica una mascara de clip por cobertura a un grupo ya pintado."""
        if base_grupo is None:
            base_grupo = self.M.grupo if self.M.grupo is not None else self.M.fb
        if base_dest is None and base_grupo != self.M.fb:
            base_dest = base_grupo
        ca.emitir_aplicar_mascara_grupo(b, self.M, base_grupo,
                                        base_cobertura, base_dest=base_dest)

    def volcar_diferido(self, b):
        """Gancho de Q(): el pintado de color_pdf no usa diferido implicito."""
        return None

    def pintar_patron(self, b, entorno, patron, region=None, M_pagina=None,
                      cache=None, umbral=1, max_prof=None):
        """Pinta un patrón de teselado en el framebuffer RGBA si es posible.

        `patron` es un ``PatronPDF`` (tipo 1 axis-aligned con emisor BF) y
        `cache` un ``formularios.CacheFormas`` ya iniciado en la cinta.
        Devuelve True si el emisor BF pintó; False para patrones rotados o de
        sombreado (usar `IntegracionSombreados.pintar_patron`).
        """
        if cache is None or not hasattr(patron, 'emitir_bf'):
            return False
        try:
            if max_prof is None:
                from formularios import MAX_PROF_BALDOSA as _mp
                mp = _mp
            else:
                mp = int(max_prof)
            if getattr(patron, 'tipo', 1) == 1:
                patron.emitir_bf(b, cache, self.M, region=region,
                                 M_pagina=M_pagina, umbral=umbral,
                                 max_prof=mp)
                return True
        except Exception:
            return False
        return False

    def al_pixel_sombreado(self, alfa=255, alfa_cell=None):
        """Devuelve un callback `al_pixel(b, M_sh)` para sombreado.py.

        El callback lee M_sh.color_x/M_sh.color_y/M_sh.color_r/g/b (que
        emitir_axial/emitir_radial actualizan por pixel) y pinta en este
        Marco RGBA con `emitir_pintar_pixel`.  Si `M_sh` trae `color_pix`
        (indice lineal 4*(y*W+x) que los pintores avanzan O(1) por pixel),
        lo pasa como `pix4_cell` para evitar el calculo O(x+y) por pixel.
        Uso:
            puente = lienzo.al_pixel_sombreado(alfa=255)
            desc.emitir_bf(b, marco_sh, region=reg, M_dev=M_dev,
                           al_pixel=puente)
        Es la conexion real entre SombreadoPDF y el framebuffer de color_alfa.
        """
        M_color = self.M

        def cb(bf, M_sh):
            ca.emitir_pintar_pixel(
                bf, M_color, M_sh.color_x, M_sh.color_y,
                M_sh.color_r, M_sh.color_g, M_sh.color_b,
                alfa=alfa, alfa_cell=alfa_cell,
                pix4_cell=getattr(M_sh, 'color_pix', None))
        return cb


def ca_modo(modo):
    """Normaliza el nombre de modo para color_alfa (los 16 estan soportados)."""
    nombre = modo_efectivo(modo)
    return nombre if nombre in BLENDS_TODOS else 'Normal'


__all__ = [
    'BLENDS_SEPARABLES', 'BLENDS_NO_SEPARABLES', 'BLENDS_TODOS',
    'BLEND_ID', 'BLEND_NOMBRE',
    'normalizar_bm', 'bm_a_id', 'id_a_bm', 'modo_efectivo', 'ca_modo',
    'EspacioColor', 'DeviceGray', 'DeviceRGB', 'DeviceCMYK', 'Indexed',
    'Separation', 'DeviceN', 'EspacioHeuristico', 'Lab', 'PatronEspacio',
    'CalGray', 'CalRGB', 'ICCBased', 'PerfilICC', 'perfil_icc_desde_bytes',
    'LUTMultidimensional', 'construir_lut_tinta', 'xyz_d50_a_rgb',
    'adaptar_xyz_blanco',
    'lab_a_xyz', 'overprint_rgb_pixel', 'tabla_overprint_rgb',
    'componer_overprint_cmyk', 'pintar_overprint_cmyk',
    'componer_knockout_pixel', 'componer_grupo_knockout_pixel',
    'inicializar_grupo_referencia',
    'PlanColor', 'preparar_plan_color', 'cargar_plan_color',
    'emitir_color_a_rgb', 'tabla_rgb_espacio',
    'espacio_device', 'espacio_desde_lista', 'espacio_desde_recurso',
    'color_a_bytes_espacio', 'RegistroEspacios', 'comp_a_byte',
    'SMask', 'ExtGState', 'extgstate_desde_pdf', 'GrupoTransparencia',
    'rect_intersecar', 'rect_contiene', 'ClipRect', 'ClipEnvolvente',
    'ClipCobertura', 'cobertura_rect', 'cobertura_poligono',
    'cobertura_mascara', 'intersecar_cobertura', 'pixel_blend',
    'pixel_normal', 'componer_grupo_buffer', 'hornear_smask',
    'aplicar_smask_plano', 'convertir_color_espacio', 'LienzoReferencia',
    'pixel_normal', 'pixel_blend_opaco', 'componer_grupo_pixel',
    'hornear_smask_alpha', 'hornear_smask_luminosidad', 'PintadoDiferido',
    'EstadoGrafico', 'hash_nombre', 'resumen_nombre', 'HASH_MOD', 'emitir_hash_paso',
    'emitir_intersecar_scissor_celdas', 'emitir_pintar_rect_estado_normal',
    'emitir_pintar_rect_directo_rgb', 'emitir_encoger_clip_diferido_rgb',
    'emitir_volcar_clip_pendiente_rgb', 'emitir_volcar_ppm_sobre_blanco',
    'LienzoBase', 'LienzoStreaming', 'LienzoColorAlfa',
]
