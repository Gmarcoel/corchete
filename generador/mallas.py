"""Sombreados de malla PDF (ShadingType 4, 5, 6 y 7) y su pintado.

Este módulo cubre las cuatro clases de mallas de ISO 32000-1 §8.7.4:

  - **Tipo 4**: triángulos Gouraud libres con banderas de reutilización de
    vértices (`BitsPerFlag` = 2/4/8; el primer flag se ignora si no es 0).
  - **Tipo 5**: retícula Gouraud de `VerticesPerRow` vértices por fila, sin
    banderas; cada quad se parte en dos triángulos con la diagonal de MuPDF
    (`(ref[i], ref[i+1], buf[i])` y `(buf[i], buf[i+1], ref[i+1])`).
  - **Tipo 6**: parches de Coons (malla libre) cuyos 4 puntos interiores se
    calculan con la fórmula de Coons de la especificación.
  - **Tipo 7**: parches tensor con 16 puntos de control explícitos.

El lector de bits es MSB, como exige la especificación: primero las banderas
de cada registro y luego las muestras (`BitsPerCoordinate` por coordenada y
`BitsPerComponent` por componente de color), mapeadas con `/Decode`.  Cada
muestra se normaliza por `2^bits - 1`, las coordenadas se transforman por la
CTM y los colores se limitan a `[0, 1]`.  Si se pasa `funcion` (callable
`t -> componentes`), el stream trae una sola componente de color `t` que se
usa como entrada de la función; en tipos 4/5 se aplica en cada vértice y en
6/7 se interpola bilinealmente la `t` de las esquinas y se aplica en las
esquinas de cada subparche (como MuPDF).

Piezas del módulo
-----------------

1. **Lector de bits y decodificación** (`LectorBits`, `decodificar_malla`,
   `leer_triangulos_libres`, `leer_triangulos_reticula`, `leer_parches`):
   devuelve `Malla` con vértices/parches en espacio de dispositivo.  Los
   colores se guardan como floats 0..1 en el espacio de color del sombreado
   (`DeviceGray`, `DeviceRGB` o `DeviceCMYK`); la conversión a RGB se hace al
   pintar.
2. **Subdivisión adaptativa de parches 6/7** (`subdividir_parche`): de
   Casteljau sobre la superficie tensorial con color bilineal en las 4
   esquinas.  Criterio de parada: bbox <= `tamano_px` con error de color
   aceptable, o planitud <= `planitud_px` **y** error de interpolación
   bilineal de color <= `umbral_color` (niveles 0..255; diferencia cruzada
   de las 4 esquinas `|c00+c33-c03-c30|*255/4`), con tope
   `max_profundidad`.  Se recorta por bbox antes de subdividir.  El parche
   plano y uniforme (o de color lineal) se pinta con 2 triángulos.
3. **Rasterizador de referencia en coma fija** (`Span`, `generar_spans`,
   `pintar_triangulos`, `pintar_malla`, `Framebuffer`): coordenadas Q16.16
   (1 px = 65536), color Q8.16 sobre 0..255 (1 nivel = 65536).  Cada
   triángulo se normaliza a área positiva, se calculan los gradientes de
   color por única división entera y se recorre por scanlines con DDA:
   - las intersecciones de arista avanzan por fila con un acumulador exacto
     (`acc += dx * ONE`) y se convierten a rango de píxeles con una división
     entera por fila; la desigualdad de cada arista se resuelve exacta sobre
     los centros de píxel `(x + 0.5, y + 0.5)`;
   - los colores de la primera columna de cada fila avanzan con DDA vertical
     (`color += dy * paso_y + dx * paso_x`) y a lo largo de la span con DDA
     horizontal (`color += paso_x` por píxel);
   - regla top-left: una arista incluye su borde si `dy < 0` o
     (`dy == 0 && dx > 0`), de modo que aristas compartidas no dejan huecos
     ni se pintan dos veces;
   - recorte a `clip` (rectángulo de píxeles `[x0,x1) x [y0,y1)`, por defecto
     la página) y a la página en la generación de spans.
   Los spans se emiten como `Span(y, x0, x1, color, paso)` con `x1`
   inclusive, colores/pasos enteros Q8.16 y `paso` cero cuando la span tiene
   un único píxel (para que quepa en la representación BF).
4. **Plan y emisor BF compacto** (`PlanMalla`, `generar_plan`,
   `preparar_plan_bf`, `emitir_bf`, `emitir_malla_bf`): el plan es la lista
   de spans ya calculada en Python (decodificación + subdivisión + DDA).  El
   emisor BF **no** recalcula geometría: vuelca el plan como tablas en cinta
   y emite un bucle compacto de tamaño constante (no crece con el número de
   spans; sólo el setup de carga crece con las celdas del plan) que, por cada
   píxel, convierte los números Q8.16 a bytes (`sombreado.Fijo.a_byte`),
   escribe `M.color_r/g/b` (Gray/RGB/CMYK), llama a `al_pixel(b, M)` o
   escribe en `M.fb` (3 celdas/píxel) y avanza los colores con una suma de
   números de `sombreado.Fijo`.  El emisor reutiliza `sombreado.Marco`, su
   `Fijo`, `idx_get`/`idx_set` y `_fijar_ctes`; el llamador debe haber hecho
   `sombreado.iniciar(b, M)` antes y usar un `Marco` dedicado a este plan.

Conexión con `sh` y con el resto del lector
-------------------------------------------

`lector.SombreadoPDF` (o la capa que resuelva `/Shading`) construye el
diccionario de la malla, obtiene los bytes **descomprimidos** del stream
(Flate/ASCIIHex ya resueltos por la capa de filtros; aquí se aceptan bytes
crudos), lee:

  - `tipo = /ShadingType` (4, 5, 6, 7);
  - `ctm`: CTM efectiva (la del contenido, compuesta con `/Matrix` si el
    llamador la aplica; los tipos 2/3 no usan `/Matrix`, las mallas suelen
    venir ya en espacio de usuario y se transforman por la CTM);
  - `espacio = /ColorSpace` (`DeviceGray`, `DeviceRGB`, `DeviceCMYK`);
  - `decode = /Decode` (lista de 4 + 2*ncomp números; si hay `/Function`,
    `ncomp` del stream es 1);
  - `bits_flag = /BitsPerFlag`, `bits_coord = /BitsPerCoordinate`,
    `bits_comp = /BitsPerComponent`;
  - `vertices_por_fila = /VerticesPerRow` (sólo tipo 5);
  - `funcion`: callable Python que encapsula la `/Function` ya evaluada
    (por ejemplo `lambda t: tuple(v/255 for v in lut[int(t*255+0.5)])` o el
    evaluador de funciones del lector).  Para BF no se emite el evaluador de
    la función: se precalculan las esquinas/subparches al generar el plan, de
    modo que la función se aplica en Python una vez por vértice/esquina y no
    por píxel.

Después:
  - modelo/referencia: `m = decodificar_malla(...)`; `m.pintar(fb, ...)` o
    `pintar_malla(m, fb=..., al_pixel=...)` pinta en un `Framebuffer` o llama
    a `al_pixel(x, y, r, g, b)` por píxel;
  - BF: `plan = generar_plan(m, M.ancho, M.alto, clip=..., subdivision=...)`;
    `sombreado.iniciar(b, M)`; `emitir_bf(b, M, plan)` (o directamente
    `emitir_malla_bf(b, M, m, ...)`) escribe en `M.fb` o llama al callback
    generado `al_pixel(b, M)` con `M.color_r/g/b` en bytes.

La conexión prevista con `cobertura.py`/`color_alfa.py` es por el callback de
píxel/span: el plan (`PlanMalla.spans`) o `al_pixel(b, M)` se pueden usar como
cuerpo de un pintor con clip/máscara propio, y `al_pixel(x, y, r, g, b)` en el
modelo Python permite volcar a un framebuffer RGBA o componer con
`color_alfa`.  El emisor BF escribe en el framebuffer RGB de 3 celdas de
`sombreado.Marco` (no al RGBA de 4 celdas de `color_alfa.Marco`); para el
framebuffer de `color_alfa` se debe pasar un `al_pixel` que traduzca
`M.color_r/g/b` o usar los spans del plan con la API de `color_alfa`.  No se
emite un bucle BF que llame a las funciones de `color_alfa` directamente
porque el coste/estructura de la composición (alfa, modos, SMask, grupo
aislado) es del lector; el plan ya deja los colores por píxel listos.

Límites documentados
--------------------

- Decodificación: `BitsPerCoordinate` 1..32, `BitsPerComponent` 1..16,
  `BitsPerFlag` 2/4/8 (se acepta cualquier positivo pero los valores fuera de
  1/2/3 se tratan como 0 en tipos 4 y se ignoran en 6/7, igual que MuPDF).
  Un stream truncado a mitad de registro termina limpiamente (`estricto=True`
  lanza `FinMalla`).  `max_triangulos`/`max_parches` lanzan `LimiteMalla` si
  se supera el presupuesto.
- Subdivisión adaptativa: tope `max_profundidad` (por defecto 10) y árbol
  binario al partir por la dirección de mayor curvatura (o mayor bbox si
  ambas son planas); un parche plano con color uniforme produce 2 triángulos.
  La planitud se mide sobre los 16 polos (cota conservadora) y la variación de
  color es la máxima diferencia entre las 4 esquinas, en 0..255.  Para
  mallas gigantes conviene generar el plan por lotes/presupuesto: el plan
  materializa todas las spans y el setup BF crece con sus celdas.
- Modelo Python: aritmética entera de precisión arbitraria (sin desbordes),
  coordenadas de dispositivo en píxeles con centros `(x+0.5, y+0.5)`; los
  vértices muy alejados de la página funcionan (el rango de filas y la x se
  recortan a `clip`), pero conviene recortar antes para no hacer filas
  inútiles.  Colores interpolados en el espacio del sombreado y convertidos
  a RGB al escribir: `DeviceGray` replica G, `DeviceRGB` directo y
  `DeviceCMYK` usa `R = 255 - min(255, C + K)` (igual que `color_alfa`).
- BF: `emitir_bf` es un emisor de **plan**, no decodifica el stream ni
  evalúa `/Function` en BF; usa `sombreado.Fijo` Q16.16/Q8.16 con 6 nibbles
  (`N_NORM`) para color y requiere que cada color/paso quepa en 0..255.999
  (los colores siempre; un `paso` por píxel mayor en magnitud que 255 lanza
  `LimiteMalla`, caso sólo posible en triángulos extremadamente finos).  El
  setup carga las celdas del plan con `bfasm.BF.set` (O(spans)) y usa el
  corredor `idx_get` de `sombreado`, por lo que el tiempo BF sin la
  optimización de corredor de `bf2c` crece con el índice de la span; el
  presupuesto de 4 M celdas de cinta limita el plan a decenas de miles de
  celdas en la práctica (p. ej. ~46 celdas/span en RGB).  El emisor no se ha
  ejecutado en BF real en esta entrega (modo rápido): está construido sobre
  las mismas primitivas que `sombreado.emitir_axial` y se prueba su
  estructura y el reparto de celdas del plan; el modelo Python cubre la
  semántica.

API pública resumida
--------------------

- `Vertice`, `Triangulo`, `Parche`, `Malla`, `Span`, `PlanMalla`,
  `Framebuffer`.
- `LectorBits`, `FinMalla`, `LimiteMalla`.
- `decodificar_malla(datos, tipo, ...)`; `leer_triangulos_libres`,
  `leer_triangulos_reticula`, `leer_parches`, `subdividir_parche`.
- `generar_spans`, `generar_plan`, `pintar_triangulos`, `pintar_malla`,
  `pintar_plan`.
- `componentes_de_espacio`, `normalizar_espacio`, `rgb_de_componentes`,
  `aplica_matriz`.
- `preparar_plan_bf`, `emitir_bf`, `emitir_malla_bf`.
- **BF runtime 4-7**: `DisposicionMalla`, `disposicion_malla`,
  `emitir_decodificador_malla_bf`, `emitir_malla_runtime_bf`,
  `color_en_punto`.  El decodificador BF lee en runtime bits MSB, flags,
  `VerticesPerRow`, reutilización de aristas 6/7 y aplica `Decode` y la CTM
  con arrays de 32 bits 0/1 (coordenadas Q16.16 en píxeles, color Q8.16);
  guarda vértices/parches y el plan de spans dinámico pinta sobre
  `sombreado.Marco` (fb RGB o `al_pixel`) o `color_alfa.Marco` (fb RGBA de
  4 celdas; camino uniforme con `color_alfa.emitir_pintar_rect`).
  Límites: presupuesto por bits restantes y `max_vertices`/`max_parches`;
  plan directo O(píxeles) hasta `_PIXELES_DIRECTOS` (luego tablas/Fijo);
  `color_alfa` no uniforme grande exige Marco de sombreado o `al_pixel`;
  decodificador BF 6/7 correcto pero costoso; `/Function` se aplica al plan
  (no hay evaluador de funciones en BF); stream truncado descarta el último
  registro parcial.

Pruebas: `pruebas/test_mallas.py` (instantáneas) y
`pruebas/test_mallas_runtime.py` (triángulo tipo 4 ejecutado en BF real).
"""

import math
from collections import namedtuple


# ---------------------------------------------------------------------------
# Constantes de coma fija y límites
# ---------------------------------------------------------------------------

FRAC = 16                      # bits fraccionarios de coordenada (Q16.16)
ONE = 1 << FRAC
HALF = 1 << (FRAC - 1)
MAX_COLOR_FIJO = 255 << FRAC   # color Q8.16 sobre escala 0..255
MAX_TRIANGULOS = 2_000_000
MAX_PARCHES = 200_000

# Subdivisión adaptativa de parches 6/7 (valores por defecto).
TAMANO_PX = 0.5
PLANITUD_PX = 0.25
UMBRAL_COLOR = 4.0
MAX_PROFUNDIDAD = 10

# Espacios de color admitidos.
_ESPACIOS = {
    'DeviceGray': 'DeviceGray', 'Gray': 'DeviceGray', 'G': 'DeviceGray',
    'DeviceRGB': 'DeviceRGB', 'RGB': 'DeviceRGB', 'RG': 'DeviceRGB',
    'DeviceCMYK': 'DeviceCMYK', 'CMYK': 'DeviceCMYK', 'K': 'DeviceCMYK',
}
_COMPONENTES = {'DeviceGray': 1, 'DeviceRGB': 3, 'DeviceCMYK': 4}


class FinMalla(Exception):
    """El stream de la malla se ha acabado antes de completar un registro."""


class LimiteMalla(Exception):
    """Presupuesto de vértices, triángulos, parches o celdas BF superado."""


Vertice = namedtuple('Vertice', 'x y color')
Triangulo = namedtuple('Triangulo', 'a b c')
Parche = namedtuple('Parche', 'polos colores')
Span = namedtuple('Span', 'y x0 x1 color paso')


# ---------------------------------------------------------------------------
# Utilidades numéricas y de color
# ---------------------------------------------------------------------------

def _trunc_div(a, b):
    """División entera truncando hacia cero (como C), con b != 0."""
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def _ceil_div(a, b):
    """ceil(a / b) exacto para enteros (b > 0)."""
    return -((-a) // b)


def _clamp01(v):
    if v < 0.0:
        return 0.0
    if v > 1.0:
        return 1.0
    return float(v)


def normalizar_espacio(espacio):
    """Devuelve 'DeviceGray', 'DeviceRGB' o 'DeviceCMYK' a partir del nombre."""
    if espacio is None:
        return 'DeviceRGB'
    s = str(espacio)
    if s.startswith('/'):
        s = s[1:]
    if s not in _ESPACIOS:
        raise ValueError('espacio de color no soportado en mallas: %r' % (espacio,))
    return _ESPACIOS[s]


def componentes_de_espacio(espacio):
    """Número de componentes (1, 3 o 4) del espacio de color de sombreado."""
    return _COMPONENTES[normalizar_espacio(espacio)]


def aplica_matriz(m, x, y):
    """Transforma el punto (x, y) por la matriz afín PDF (a b c d e f)."""
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _fijo_color(c):
    """Componente normalizada 0..1 -> entero Q8.16 sobre 0..255."""
    c = _clamp01(c)
    return int(math.floor(c * 255.0 * ONE + 0.5))


def _fijo_coord(x):
    """Coordenada en píxeles -> entero Q16.16."""
    return int(math.floor(x * ONE + 0.5))


def _byte_de_fijo(v):
    """Componente Q8.16 0..255 -> byte 0..255 con redondeo y saturación."""
    if v <= 0:
        return 0
    if v >= MAX_COLOR_FIJO:
        return 255
    return (v + HALF) >> FRAC


def _componentes_bytes_a_rgb(bs, espacio):
    """Convierte bytes de componentes (Gray/RGB/CMYK) a tupla RGB 0..255."""
    if espacio == 'DeviceGray':
        g = bs[0]
        return (g, g, g)
    if espacio == 'DeviceRGB':
        return (bs[0], bs[1], bs[2])
    c, m, y, k = bs[0], bs[1], bs[2], bs[3]
    return (255 - min(255, c + k),
            255 - min(255, m + k),
            255 - min(255, y + k))


def _componentes_fijos_a_rgb(colores, espacio):
    """Convierte componentes Q8.16 (en el espacio del sombreado) a RGB bytes."""
    bs = [_byte_de_fijo(v) for v in colores]
    return _componentes_bytes_a_rgb(bs, espacio)


def rgb_de_componentes(componentes, espacio='DeviceRGB'):
    """Convierte componentes normalizadas 0..1 (floats) a RGB 0..255."""
    esp = normalizar_espacio(espacio)
    bs = [int(math.floor(_clamp01(v) * 255.0 + 0.5)) for v in componentes[: _COMPONENTES[esp]]]
    return _componentes_bytes_a_rgb(bs, esp)


# ---------------------------------------------------------------------------
# Lector de bits MSB y decodificación de muestras
# ---------------------------------------------------------------------------

class LectorBits:
    """Lector de bits MSB de un flujo de bytes (ya descomprimido)."""

    __slots__ = ('datos', 'pos', 'acum', 'bits')

    def __init__(self, datos, pos=0):
        if isinstance(datos, memoryview):
            datos = datos.tobytes()
        self.datos = bytes(datos)
        self.pos = int(pos)
        self.acum = 0
        self.bits = 0

    def alinear(self):
        """Descarta los bits sobrantes hasta el siguiente byte."""
        self.acum = 0
        self.bits = 0

    def quedan(self):
        """Bits disponibles (incluidos los bits ya cargados en el acumulador)."""
        return self.bits + 8 * (len(self.datos) - self.pos)

    def leer_bits(self, n):
        """Lee n bits MSB (0 <= n <= 56) y devuelve el entero sin signo."""
        if n <= 0:
            return 0
        while self.bits < n:
            if self.pos >= len(self.datos):
                raise FinMalla('stream de malla truncado')
            self.acum = ((self.acum & ((1 << self.bits) - 1)) << 8) | self.datos[self.pos]
            self.pos += 1
            self.bits += 8
        self.bits -= n
        v = (self.acum >> self.bits) & ((1 << n) - 1)
        self.acum &= (1 << self.bits) - 1
        return v

    def leer_bytes(self, n):
        """Lee n bytes alineados."""
        self.alinear()
        if self.pos + n > len(self.datos):
            raise FinMalla('stream de malla truncado')
        r = self.datos[self.pos:self.pos + n]
        self.pos += n
        return r


def _normalizar_decode(decode, ncomp, bits_coord, bits_comp):
    """Completa y valida la lista Decode; devuelve floats de longitud 4 + 2*ncomp."""
    necesarios = 4 + 2 * ncomp
    if decode is None:
        # Comodidad para pruebas; la especificación exige /Decode en 4-7.
        d = [0.0, 1.0, 0.0, 1.0] + [0.0, 1.0] * ncomp
    else:
        d = [float(x) for x in decode]
        if len(d) < necesarios:
            raise ValueError('Decode tiene %d valores y se necesitan %d'
                             % (len(d), necesarios))
        d = d[:necesarios]
    if bits_coord < 1 or bits_coord > 32:
        raise ValueError('BitsPerCoordinate fuera de 1..32: %r' % bits_coord)
    if bits_comp < 1 or bits_comp > 16:
        raise ValueError('BitsPerComponent fuera de 1..16: %r' % bits_comp)
    return d


def _preparar_decodificador_vertices(espacio, decode, bits_coord, bits_comp,
                                      bits_flag, ctm, funcion,
                                      aplicar_funcion=True):
    """Devuelve (ncomp_salida, ncomp_stream, leer_vertice, leer_punto,
    leer_color).  Las funciones internas leen de un `LectorBits`."""
    esp = normalizar_espacio(espacio)
    ncomp_out = _COMPONENTES[esp]
    ncomp_stream = 1 if funcion is not None else ncomp_out
    d = _normalizar_decode(decode, ncomp_stream, bits_coord, bits_comp)
    max_coord = (1 << bits_coord) - 1
    max_comp = (1 << bits_comp) - 1
    sx = (d[1] - d[0]) / max_coord
    sy = (d[3] - d[2]) / max_coord
    base_c = [d[4 + 2 * j] for j in range(ncomp_stream)]
    esc_c = [(d[5 + 2 * j] - d[4 + 2 * j]) / max_comp
             for j in range(ncomp_stream)]
    a, b, c, dd, e, f = (float(v) for v in ctm)

    def leer_punto(lec):
        rx = lec.leer_bits(bits_coord)
        ry = lec.leer_bits(bits_coord)
        x = d[0] + rx * sx
        y = d[2] + ry * sy
        return (a * x + c * y + e, b * x + dd * y + f)

    def leer_color(lec):
        vals = []
        for j in range(ncomp_stream):
            raw = lec.leer_bits(bits_comp)
            vals.append(base_c[j] + raw * esc_c[j])
        if funcion is not None and aplicar_funcion:
            t = _clamp01(vals[0])
            out = funcion(t)
            if isinstance(out, (int, float)):
                out = (out,)
            out = tuple(_clamp01(v) for v in out)
            if len(out) != ncomp_out:
                raise ValueError('la funcion de malla devolvio %d componentes; '
                                 'se esperaban %d' % (len(out), ncomp_out))
            return out
        if funcion is not None and not aplicar_funcion:
            # Tipos 6/7: se conserva t (1 componente) y la funcion se aplica
            # en las esquinas de cada subparche tras interpolar bilinealmente.
            return (_clamp01(vals[0]),)
        return tuple(_clamp01(v) for v in vals)

    def leer_vertice(lec):
        px, py = leer_punto(lec)
        col = leer_color(lec)
        return Vertice(px, py, col)

    return ncomp_out, ncomp_stream, leer_vertice, leer_punto, leer_color


def _como_lector(datos_o_lector):
    if isinstance(datos_o_lector, LectorBits):
        return datos_o_lector
    return LectorBits(datos_o_lector)


def _validar_flag_bits(bits_flag):
    if bits_flag is None:
        bits_flag = 8
    bits_flag = int(bits_flag)
    if bits_flag <= 0 or bits_flag > 32:
        raise ValueError('BitsPerFlag fuera de rango: %r' % (bits_flag,))
    return bits_flag


def leer_triangulos_libres(datos, *, ctm=(1, 0, 0, 1, 0, 0),
                           espacio='DeviceRGB', decode=None, bits_flag=8,
                           bits_coord=8, bits_comp=8, funcion=None,
                           max_triangulos=MAX_TRIANGULOS, estricto=False):
    """Genera los triángulos (`Triangulo`) de un sombreado tipo 4.

    Reutilización de vértices (MuPDF/ISO):
      flag 0: triángulo nuevo; el vértice con flag es el primero y los dos
              siguientes van precedidos cada uno de su flag (se ignora);
      flag 1: (v_anterior[1], v_anterior[2], nuevo);
      flag 2: (v_anterior[0], v_anterior[2], nuevo).
    El primer flag se fuerza a 0.  Cualquier valor fuera de 1/2 se trata
    como 0 (fallthrough de MuPDF).
    """
    bf = _validar_flag_bits(bits_flag)
    lec = _como_lector(datos)
    _nout, _nstr, leer_vertice, _lp, _lc = _preparar_decodificador_vertices(
        espacio, decode, bits_coord, bits_comp, bf, ctm, funcion,
        aplicar_funcion=True)
    va = vb = vc = None
    primero = True
    n = 0
    while True:
        try:
            flag = lec.leer_bits(bf)
            vd = leer_vertice(lec)
        except FinMalla:
            if estricto:
                raise
            break
        if primero:
            if flag != 0:
                flag = 0
            primero = False
        if flag == 1 and va is not None:
            va, vb, vc = vb, vc, vd
            tri = Triangulo(va, vb, vc)
        elif flag == 2 and va is not None:
            va, vb, vc = va, vc, vd
            tri = Triangulo(va, vb, vc)
        else:
            # flag 0 (o fuera de rango): triángulo nuevo; el primer vértice
            # ya se leyó con su flag y los otros dos llevan flag propio.
            va = vd
            try:
                lec.leer_bits(bf)
                vb = leer_vertice(lec)
                lec.leer_bits(bf)
                vc = leer_vertice(lec)
            except FinMalla:
                if estricto:
                    raise
                break
            tri = Triangulo(va, vb, vc)
        n += 1
        if n > max_triangulos:
            raise LimiteMalla('malla tipo 4 supera %d triangulos' % max_triangulos)
        yield tri


def leer_triangulos_reticula(datos, *, ctm=(1, 0, 0, 1, 0, 0),
                             espacio='DeviceRGB', decode=None,
                             bits_coord=8, bits_comp=8, funcion=None,
                             vertices_por_fila=None,
                             max_triangulos=MAX_TRIANGULOS, estricto=False):
    """Genera los triángulos de un sombreado tipo 5 (retícula Gouraud).

    Se leen filas completas de `vertices_por_fila >= 2` vértices; cada par de
    filas consecutivas produce `2*(R-1)` triángulos con la diagonal de MuPDF:
    `(ref[i], ref[i+1], buf[i])` y `(buf[i], buf[i+1], ref[i+1])`.  Una fila
    final incompleta se descarta.
    """
    if vertices_por_fila is None:
        raise ValueError('tipo 5 necesita vertices_por_fila >= 2')
    R = int(vertices_por_fila)
    if R < 2:
        raise ValueError('VerticesPerRow debe ser >= 2 (es %r)' % (R,))
    lec = _como_lector(datos)
    _nout, _nstr, leer_vertice, _lp, _lc = _preparar_decodificador_vertices(
        espacio, decode, bits_coord, bits_comp, 0, ctm, funcion,
        aplicar_funcion=True)
    prev = None
    n = 0
    while True:
        fila = []
        try:
            for _ in range(R):
                fila.append(leer_vertice(lec))
        except FinMalla:
            if estricto:
                raise
            break
        if prev is not None:
            for i in range(R - 1):
                t1 = Triangulo(prev[i], prev[i + 1], fila[i])
                t2 = Triangulo(fila[i], fila[i + 1], prev[i + 1])
                for tri in (t1, t2):
                    n += 1
                    if n > max_triangulos:
                        raise LimiteMalla('malla tipo 5 supera %d triangulos'
                                          % max_triangulos)
                    yield tri
        prev = fila


def _coons_interior(a, b, c, d, e, f, g, h):
    """Fórmula de Coons de MuPDF (`compute_tensor_interior`), punto (x, y)."""
    x = (-4.0 * a[0] + 6.0 * (b[0] + c[0]) - 2.0 * (d[0] + e[0])
         + 3.0 * (f[0] + g[0]) - h[0]) / 9.0
    y = (-4.0 * a[1] + 6.0 * (b[1] + c[1]) - 2.0 * (d[1] + e[1])
         + 3.0 * (f[1] + g[1]) - h[1]) / 9.0
    return (x, y)


def _hacer_polos(v, tipo):
    """Convierte los 12/16 puntos en orden de stream a la rejilla 4x4 de polos.

    Orden de stream (ISO 32000-1, figuras de tipos 6/7; igual que MuPDF):
      v0..v3: fila 0 (j=0..3); v4..v6: columna 3 (i=1..3);
      v7..v9: fila 3 (j=2..0); v10..v11: columna 0 (i=2..1).
    Para el tipo 7, v12..v15 son los polos interiores (1,1),(1,2),(2,2),(2,1).
    """
    p = [[None] * 4 for _ in range(4)]
    p[0][0], p[0][1], p[0][2], p[0][3] = v[0], v[1], v[2], v[3]
    p[1][3], p[2][3], p[3][3] = v[4], v[5], v[6]
    p[3][2], p[3][1], p[3][0] = v[7], v[8], v[9]
    p[2][0], p[1][0] = v[10], v[11]
    if tipo == 6:
        p[1][1] = _coons_interior(p[0][0], p[0][1], p[1][0], p[0][3],
                                  p[3][0], p[3][1], p[1][3], p[3][3])
        p[1][2] = _coons_interior(p[0][3], p[0][2], p[1][3], p[0][0],
                                  p[3][3], p[3][2], p[1][0], p[3][0])
        p[2][1] = _coons_interior(p[3][0], p[3][1], p[2][0], p[3][3],
                                  p[0][0], p[0][1], p[2][3], p[0][3])
        p[2][2] = _coons_interior(p[3][3], p[3][2], p[2][3], p[3][0],
                                  p[0][3], p[0][2], p[2][0], p[0][0])
    else:
        p[1][1], p[1][2], p[2][2], p[2][1] = v[12], v[13], v[14], v[15]
    return tuple(tuple(fila) for fila in p)


def leer_parches(datos, tipo, *, ctm=(1, 0, 0, 1, 0, 0),
                 espacio='DeviceRGB', decode=None, bits_flag=8,
                 bits_coord=8, bits_comp=8, funcion=None,
                 max_parches=MAX_PARCHES, estricto=False):
    """Genera los `Parche` de un sombreado tipo 6 (Coons) o 7 (tensor).

    Formato del stream: por cada parche, un flag de `BitsPerFlag` bits;
    si flag == 0 se leen los 12 (tipo 6) o 16 (tipo 7) puntos (x, y) y luego
    los 4 colores; si flag es 1, 2 o 3 se leen 8 (o 12) puntos y 2 colores y
    se reutiliza una arista del parche anterior:
      1: puntos previos 3..6 y colores previos 1,2;
      2: puntos previos 6..9 y colores previos 2,3;
      3: puntos previos 9,10,11,0 y colores previos 3,0.
    En 6/7 las coordenadas de todos los puntos van agrupadas y después los
    colores (no intercalados por punto).  Con `funcion`, los colores leídos
    son `t` (1 componente) que se interpola bilinealmente y se aplica después
    en las esquinas de cada subparche (ver `Malla`).
    """
    if tipo not in (6, 7):
        raise ValueError('leer_parches solo acepta tipo 6 o 7')
    bf = _validar_flag_bits(bits_flag)
    lec = _como_lector(datos)
    nout, _nstr, _lv, leer_punto, leer_color = _preparar_decodificador_vertices(
        espacio, decode, bits_coord, bits_comp, bf, ctm, funcion,
        aplicar_funcion=False)
    npts = 12 if tipo == 6 else 16
    prev_v = None
    prev_c = None
    n = 0
    while True:
        try:
            flag = lec.leer_bits(bf)
        except FinMalla:
            if estricto:
                raise
            break
        if flag == 0:
            startpt = 0
            startcolor = 0
        else:
            startpt = 4
            startcolor = 2
        v = [None] * npts
        c = [None] * 4
        try:
            for i in range(startpt, npts):
                v[i] = leer_punto(lec)
            for i in range(startcolor, 4):
                c[i] = leer_color(lec)
        except FinMalla:
            if estricto:
                raise
            break
        if flag == 0:
            pass
        elif flag == 1 and prev_v is not None:
            v[0], v[1], v[2], v[3] = prev_v[3], prev_v[4], prev_v[5], prev_v[6]
            c[0], c[1] = prev_c[1], prev_c[2]
        elif flag == 2 and prev_v is not None:
            v[0], v[1], v[2], v[3] = prev_v[6], prev_v[7], prev_v[8], prev_v[9]
            c[0], c[1] = prev_c[2], prev_c[3]
        elif flag == 3 and prev_v is not None:
            v[0], v[1], v[2], v[3] = (prev_v[9], prev_v[10], prev_v[11],
                                      prev_v[0])
            c[0], c[1] = prev_c[3], prev_c[0]
        else:
            # Primera bandera distinta de 0 sin parche previo, o flag
            # desconocido: se consumieron los datos y se descarta (MuPDF).
            continue
        polos = _hacer_polos(v, tipo)
        # Si hay funcion, c ya es 1 componente (t); si no, nout componentes.
        parche = Parche(polos, tuple(c))
        prev_v = v
        prev_c = c
        n += 1
        if n > max_parches:
            raise LimiteMalla('malla tipo %d supera %d parches' % (tipo, max_parches))
        yield parche


# ---------------------------------------------------------------------------
# Subdivisión adaptativa de parches (tipos 6 y 7)
# ---------------------------------------------------------------------------

def _punto_medio(a, b):
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)


def _partir_bezier(p0, p1, p2, p3):
    """de Casteljau en t=0.5: devuelve (curva izquierda, curva derecha)."""
    p01 = _punto_medio(p0, p1)
    p12 = _punto_medio(p1, p2)
    p23 = _punto_medio(p2, p3)
    p012 = _punto_medio(p01, p12)
    p123 = _punto_medio(p12, p23)
    m = _punto_medio(p012, p123)
    return ([p0, p01, p012, m], [m, p123, p23, p3])


def _dividir_u(parche):
    """Parte el parche por la mitad en la dirección de columnas (j)."""
    polos, colores = parche
    izq = [[None] * 4 for _ in range(4)]
    der = [[None] * 4 for _ in range(4)]
    for i in range(4):
        q0, q1 = _partir_bezier(polos[i][0], polos[i][1],
                                polos[i][2], polos[i][3])
        for j in range(4):
            izq[i][j] = q0[j]
            der[i][j] = q1[j]
    c0, c1, c2, c3 = colores
    m01 = tuple((a + b) * 0.5 for a, b in zip(c0, c1))
    m32 = tuple((a + b) * 0.5 for a, b in zip(c3, c2))
    col_izq = (c0, m01, m32, c3)
    col_der = (m01, c1, c2, m32)
    return (Parche(tuple(tuple(p) for p in izq), col_izq),
            Parche(tuple(tuple(p) for p in der), col_der))


def _dividir_v(parche):
    """Parte el parche por la mitad en la dirección de filas (i)."""
    polos, colores = parche
    arr = [[None] * 4 for _ in range(4)]
    aba = [[None] * 4 for _ in range(4)]
    for j in range(4):
        q0, q1 = _partir_bezier(polos[0][j], polos[1][j],
                                polos[2][j], polos[3][j])
        for i in range(4):
            arr[i][j] = q0[i]
            aba[i][j] = q1[i]
    c0, c1, c2, c3 = colores
    m03 = tuple((a + b) * 0.5 for a, b in zip(c0, c3))
    m12 = tuple((a + b) * 0.5 for a, b in zip(c1, c2))
    col_arr = (c0, c1, m12, m03)
    col_aba = (m03, m12, c2, c3)
    return (Parche(tuple(tuple(p) for p in arr), col_arr),
            Parche(tuple(tuple(p) for p in aba), col_aba))


def _bbox_polos(polos):
    xs = [p[0] for fila in polos for p in fila]
    ys = [p[1] for fila in polos for p in fila]
    return (min(xs), min(ys), max(xs), max(ys))


def _dist_punto_recta(p, a, b):
    ax, ay = a
    bx, by = b
    dx = bx - ax
    dy = by - ay
    den = dx * dx + dy * dy
    if den == 0.0:
        return math.hypot(p[0] - ax, p[1] - ay)
    return abs(dx * (p[1] - ay) - dy * (p[0] - ax)) / math.sqrt(den)


def _planitud_curva(c):
    return max(_dist_punto_recta(c[1], c[0], c[3]),
               _dist_punto_recta(c[2], c[0], c[3]))


def _planitudes_patch(polos):
    """Devuelve (planitud_u, planitud_v): máximas desviaciones de control."""
    pu = 0.0
    pv = 0.0
    for i in range(4):
        pu = max(pu, _planitud_curva([polos[i][j] for j in range(4)]))
    for j in range(4):
        pv = max(pv, _planitud_curva([polos[i][j] for i in range(4)]))
    return pu, pv


def _variacion_color(colores):
    """Máxima diferencia entre las 4 esquinas, en escala 0..255."""
    maxc = 0.0
    for k in range(len(colores[0])):
        vals = [c[k] for c in colores]
        d = (max(vals) - min(vals)) * 255.0
        if d > maxc:
            maxc = d
    return maxc


def _error_color_bilineal(colores):
    """Error máximo de la diagonal Gouraud respecto al color bilineal.

    En un parche con colores de esquina c0,c1,c2,c3 (orden c00, c03, c33,
    c30), la interpolación bilineal en el centro vale la media de las cuatro;
    al partirlo en 2 triángulos por la diagonal c0-c2 el centro toma
    (c0+c2)/2.  La diferencia máxima (en niveles 0..255) es
    |c1 + c3 - c0 - c2| * 255 / 4 por componente.  Al subdividir, esta
    cantidad decrece cuadráticamente con el tamaño del subparche.
    """
    c0, c1, c2, c3 = colores
    maxe = 0.0
    for k in range(len(c0)):
        e = abs(c1[k] + c3[k] - c0[k] - c2[k]) * 255.0 * 0.25
        if e > maxe:
            maxe = e
    return maxe


def _parche_a_dos_triangulos(parche):
    polos, colores = parche
    c0, c1, c2, c3 = colores
    v0 = Vertice(polos[0][0][0], polos[0][0][1], c0)
    v1 = Vertice(polos[0][3][0], polos[0][3][1], c1)
    v2 = Vertice(polos[3][3][0], polos[3][3][1], c2)
    v3 = Vertice(polos[3][0][0], polos[3][0][1], c3)
    # Misma partición que paint_quad de MuPDF: (v0,v1,v3) y (v3,v2,v1).
    return (Triangulo(v0, v1, v3), Triangulo(v3, v2, v1))


def subdividir_parche(parche, *, clip=None, tamano_px=TAMANO_PX,
                      planitud_px=PLANITUD_PX, umbral_color=UMBRAL_COLOR,
                      max_profundidad=MAX_PROFUNDIDAD):
    """Genera triángulos Gouraud subdividiendo adaptativamente un parche 6/7.

    - `clip`: rectángulo de dispositivo `(x0, y0, x1, y1)` (mismo formato que
      el rasterizador, en píxeles); los subparches cuyo bbox de polos no lo
      toca se descartan.  None = sin recorte.
    - `tamano_px`: si el bbox mide a lo sumo esto en ambas direcciones y el
      error de color ya es aceptable, se para y se emiten 2 triángulos.
    - `planitud_px` y `umbral_color`: se para antes si la superficie es casi
      plana (desviación de los polos interiores a las cuerdas) y el error de
      interpolación bilineal del color (`_error_color_bilineal`) es pequeño
      (en niveles 0..255).
    - `max_profundidad`: tope de particiones binarias por parche.
    """
    pila = [(parche, int(max_profundidad))]
    while pila:
        p, prof = pila.pop()
        polos, colores = p
        minx, miny, maxx, maxy = _bbox_polos(polos)
        if clip is not None:
            cx0, cy0, cx1, cy1 = clip
            if maxx < cx0 or minx > cx1 or maxy < cy0 or miny > cy1:
                continue
        ancho = maxx - minx
        alto = maxy - miny
        parar = False
        if prof <= 0:
            parar = True
        else:
            err = _error_color_bilineal(colores)
            if ancho <= tamano_px and alto <= tamano_px and err <= umbral_color:
                parar = True
            else:
                pu, pv = _planitudes_patch(polos)
                if (pu <= planitud_px and pv <= planitud_px
                        and err <= umbral_color):
                    parar = True
        if parar:
            # Si el parche es realmente degenerado (puntos coincidentes) el
            # rasterizador descartará los triángulos por área cero.
            yield from _parche_a_dos_triangulos(p)
            continue
        pu, pv = _planitudes_patch(polos)
        if pu > pv + 1e-12:
            split_u = True
        elif pv > pu + 1e-12:
            split_u = False
        else:
            split_u = ancho >= alto
        if split_u:
            a, b = _dividir_u(p)
        else:
            a, b = _dividir_v(p)
        # Pila LIFO: se apila b y luego a para emitir a antes que b.
        pila.append((b, prof - 1))
        pila.append((a, prof - 1))


# ---------------------------------------------------------------------------
# Malla decodificada
# ---------------------------------------------------------------------------

class Malla:
    """Malla decodificada de tipo 4, 5, 6 o 7.

    Atributos:
      - `tipo`: 4, 5, 6 o 7.
      - `espacio`: 'DeviceGray', 'DeviceRGB' o 'DeviceCMYK'.
      - `funcion`: callable aplicado a `t` o None.
      - `parches`: tupla de `Parche` para tipos 6/7; None en 4/5.
      - `colores_son_t`: True en 6/7 con función (los colores de los parches
        son `t` y la función se aplica al convertir a triángulos).
      - `subdivision`: diccionario de parámetros por defecto para
        `triangulos`.
    """

    def __init__(self, tipo, *, espacio='DeviceRGB', funcion=None,
                 triangulos=None, parches=None, colores_son_t=False,
                 subdivision=None):
        self.tipo = int(tipo)
        self.espacio = normalizar_espacio(espacio)
        self.funcion = funcion
        self._triangulos = tuple(triangulos) if triangulos is not None else None
        self.parches = tuple(parches) if parches is not None else None
        self.colores_son_t = bool(colores_son_t)
        self.subdivision = dict(subdivision) if subdivision else {}

    def __len__(self):
        if self._triangulos is not None:
            return len(self._triangulos)
        return len(self.parches or ())

    def _aplicar_funcion_a_triangulo(self, tri):
        fn = self.funcion
        ncomp = _COMPONENTES[self.espacio]

        def conv(v):
            col = v.color
            t = _clamp01(col[0]) if col else 0.0
            out = fn(t)
            if isinstance(out, (int, float)):
                out = (out,)
            out = tuple(_clamp01(x) for x in out)
            if len(out) != ncomp:
                raise ValueError('funcion de malla: %d componentes, se esperaban %d'
                                 % (len(out), ncomp))
            return Vertice(v.x, v.y, out)

        return Triangulo(conv(tri.a), conv(tri.b), conv(tri.c))

    def triangulos(self, *, max_triangulos=None, **kwargs):
        """Genera triángulos: directos en 4/5 y subdivididos en 6/7.

        Los parámetros con nombre se pasan a `subdividir_parche` y se mezclan
        con `self.subdivision` (los de la llamada tienen prioridad).
        """
        if self._triangulos is not None:
            n = 0
            for tri in self._triangulos:
                n += 1
                if max_triangulos is not None and n > max_triangulos:
                    raise LimiteMalla('malla supera %d triangulos' % max_triangulos)
                yield tri
            return
        params = dict(self.subdivision)
        if 'max_triangulos' in params:
            params.pop('max_triangulos')
        params.update(kwargs)
        contar = max_triangulos is not None
        n = 0
        for p in (self.parches or ()):
            for tri in subdividir_parche(p, **params):
                if self.colores_son_t:
                    tri = self._aplicar_funcion_a_triangulo(tri)
                n += 1
                if contar and n > max_triangulos:
                    raise LimiteMalla('malla supera %d triangulos' % max_triangulos)
                yield tri

    def lista_triangulos(self, **kwargs):
        """Lista materializada de triángulos (ver `triangulos`)."""
        return list(self.triangulos(**kwargs))

    def pintar(self, fb=None, *, al_pixel=None, clip=None, ancho=None,
               alto=None, subdivision=None, **kwargs):
        """Pinta la malla en un `Framebuffer` o mediante callback de píxel."""
        opts = {}
        if subdivision is not None:
            opts.update(subdivision)
        opts.update(kwargs)
        return pintar_malla(self, fb=fb, al_pixel=al_pixel, clip=clip,
                            ancho=ancho, alto=alto, **opts)

    def generar_plan(self, ancho, alto, *, clip=None, subdivision=None,
                     max_triangulos=None):
        """Genera el `PlanMalla` de spans para esta malla."""
        return generar_plan(self, ancho, alto, clip=clip,
                            subdivision=subdivision,
                            max_triangulos=max_triangulos)


def decodificar_malla(datos, tipo, *, ctm=(1, 0, 0, 1, 0, 0),
                      espacio='DeviceRGB', decode=None, bits_flag=8,
                      bits_coord=8, bits_comp=8, vertices_por_fila=None,
                      funcion=None, subdivision=None,
                      max_triangulos=MAX_TRIANGULOS,
                      max_parches=MAX_PARCHES, estricto=False):
    """Decodifica un stream de malla tipo 4, 5, 6 o 7 y devuelve `Malla`.

    `datos` son los bytes ya descomprimidos del stream.  Los parámetros
    reflejan el diccionario /Shading: ver el docstring del módulo.
    """
    tipo = int(tipo)
    esp = normalizar_espacio(espacio)
    if tipo == 4:
        tris = list(leer_triangulos_libres(
            datos, ctm=ctm, espacio=esp, decode=decode, bits_flag=bits_flag,
            bits_coord=bits_coord, bits_comp=bits_comp, funcion=funcion,
            max_triangulos=max_triangulos, estricto=estricto))
        return Malla(4, espacio=esp, funcion=funcion, triangulos=tris,
                     subdivision=subdivision)
    if tipo == 5:
        tris = list(leer_triangulos_reticula(
            datos, ctm=ctm, espacio=esp, decode=decode,
            bits_coord=bits_coord, bits_comp=bits_comp, funcion=funcion,
            vertices_por_fila=vertices_por_fila,
            max_triangulos=max_triangulos, estricto=estricto))
        return Malla(5, espacio=esp, funcion=funcion, triangulos=tris,
                     subdivision=subdivision)
    if tipo in (6, 7):
        parches = list(leer_parches(
            datos, tipo, ctm=ctm, espacio=esp, decode=decode,
            bits_flag=bits_flag, bits_coord=bits_coord, bits_comp=bits_comp,
            funcion=funcion, max_parches=max_parches, estricto=estricto))
        return Malla(tipo, espacio=esp, funcion=funcion, parches=parches,
                     colores_son_t=(funcion is not None),
                     subdivision=subdivision)
    raise ValueError('ShadingType de malla no soportado: %r' % (tipo,))


# ---------------------------------------------------------------------------
# Rasterizador Python de referencia: DDA por scanline en coma fija
# ---------------------------------------------------------------------------

def _normalizar_clip(clip, ancho, alto):
    if clip is None:
        return (0, 0, int(ancho), int(alto))
    x0, y0, x1, y1 = (int(v) for v in clip)
    x0 = max(0, min(int(ancho), x0))
    y0 = max(0, min(int(alto), y0))
    x1 = max(0, min(int(ancho), x1))
    y1 = max(0, min(int(alto), y1))
    if x1 < x0:
        x1 = x0
    if y1 < y0:
        y1 = y0
    return (x0, y0, x1, y1)


def _spans_triangulo_fijo(tri, clip, ncomp):
    """Genera `Span` de un triángulo (coordenadas/colores floats a fijos).

    Algoritmo exacto sobre centros de píxel en coma fija Q16.16:
      1. Vértices a enteros; si el área con signo es 0 se descarta; si es
         negativa se intercambian v1 y v2 (área positiva).
      2. Gradientes de color por división entera única (por componente).
      3. Filas candidatas por bbox vertical; para cada arista no horizontal,
         `E(px) = acc - dy*px` con `acc` que avanza `dx*ONE` por fila; la
         desigualdad E >= 0 (o E > 0 si la arista no es top-left) da una cota
         exacta de x_min/x_max de la fila.  Las aristas horizontales deciden
         si la fila es interior.
      4. La span [xL, xR] se pinta con color inicial calculado una vez (o
         avanzado verticalmente con DDA desde la fila válida anterior) y paso
         horizontal constante `step_x`.
    """
    v = []
    for vert in (tri.a, tri.b, tri.c):
        col = vert.color
        if len(col) < ncomp:
            raise ValueError('vertice con %d componentes; se esperaban %d'
                             % (len(col), ncomp))
        v.append((_fijo_coord(vert.x), _fijo_coord(vert.y),
                  tuple(_fijo_color(col[k]) for k in range(ncomp))))
    (x0, y0, c0), (x1, y1, c1), (x2, y2, c2) = v
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    if area == 0:
        return
    if area < 0:
        (x1, y1, c1), (x2, y2, c2) = (x2, y2, c2), (x1, y1, c1)
        area = -area
    cx0, cy0, cx1, cy1 = clip
    if cx0 >= cx1 or cy0 >= cy1:
        return
    # Gradientes de color: paso por píxel (Q8.16 por 1.0 de coordenada).
    step_x = []
    step_y = []
    dx1 = x1 - x0
    dy1 = y1 - y0
    dx2 = x2 - x0
    dy2 = y2 - y0
    for k in range(ncomp):
        dc1 = c1[k] - c0[k]
        dc2 = c2[k] - c0[k]
        gx = _trunc_div((dc1 * dy2 - dc2 * dy1) * ONE, area)
        gy = _trunc_div((dx1 * dc2 - dx2 * dc1) * ONE, area)
        step_x.append(gx)
        step_y.append(gy)
    # Filas candidatas (centros de píxel dentro del bbox vertical).
    ymin = min(y0, y1, y2)
    ymax = max(y0, y1, y2)
    fila_ini = max(cy0, _ceil_div(ymin - HALF, ONE))
    fila_fin = min(cy1 - 1, (ymax - HALF) // ONE)
    if fila_ini > fila_fin:
        return
    # Aristas: [ax, ay, dx, dy, incluir_borde, acc]
    aristas = []
    for (ax, ay, _ca), (bx, by, _cb) in (((x0, y0, c0), (x1, y1, c1)),
                                          ((x1, y1, c1), (x2, y2, c2)),
                                          ((x2, y2, c2), (x0, y0, c0))):
        dx = bx - ax
        dy = by - ay
        incl = (dy < 0) or (dy == 0 and dx > 0)
        aristas.append([ax, ay, dx, dy, incl, 0])
    py_ini = fila_ini * ONE + HALF
    for e in aristas:
        ax, ay, dx, dy, incl, _ = e
        e[5] = dx * (py_ini - ay) + dy * ax
    col_prev = None
    prev_y = None
    prev_xL = None
    ceros = (0,) * ncomp
    for y in range(fila_ini, fila_fin + 1):
        xL = cx0
        xR = cx1 - 1
        valido = True
        for e in aristas:
            ax, ay, dx, dy, incl, acc = e
            if dy > 0:
                # E = acc - dy*px >= 0  (o > 0): px <= floor((acc - !incl)/dy)
                T = (acc - (0 if incl else 1)) // dy
                lim = (T - HALF) // ONE
                if lim < xR:
                    xR = lim
            elif dy < 0:
                d = -dy
                # E = acc + d*px >= 0  (o > 0): px >= ceil(-acc/d) ...
                if incl:
                    T = -(acc // d)
                else:
                    T = -((acc - 1) // d)
                lim = -((HALF - T) // ONE)
                if lim > xL:
                    xL = lim
            else:
                # E = acc constante en la fila = dx*(py - ay).
                if (acc < 0) if incl else (acc <= 0):
                    valido = False
        for e in aristas:
            e[5] += e[2] * ONE
        if not valido or xL > xR:
            continue
        py = y * ONE + HALF
        if col_prev is None:
            px = xL * ONE + HALF
            dxf = px - x0
            dyf = py - y0
            colores = [c0[k] + _trunc_div(step_x[k] * dxf + step_y[k] * dyf,
                                          ONE)
                       for k in range(ncomp)]
        else:
            dy_pix = y - prev_y
            dx_pix = xL - prev_xL
            colores = [col_prev[k] + dy_pix * step_y[k] + dx_pix * step_x[k]
                       for k in range(ncomp)]
        # Saturación defensiva (los colores válidos están en 0..255<<16).
        colores = [0 if c < 0 else (MAX_COLOR_FIJO if c > MAX_COLOR_FIJO else c)
                   for c in colores]
        paso = tuple(step_x) if xR > xL else ceros
        yield Span(y, xL, xR, tuple(colores), paso)
        col_prev = colores
        prev_y = y
        prev_xL = xL


def generar_spans(triangulos, ancho, alto, *, clip=None,
                  espacio='DeviceRGB'):
    """Materializa la lista de `Span` de una secuencia de triángulos."""
    esp = normalizar_espacio(espacio)
    ncomp = _COMPONENTES[esp]
    cl = _normalizar_clip(clip, ancho, alto)
    out = []
    for tri in triangulos:
        out.extend(_spans_triangulo_fijo(tri, cl, ncomp))
    return out


class Framebuffer:
    """Framebuffer RGB 8 bits por canal, con filas de arriba abajo."""

    def __init__(self, ancho, alto, fondo=(255, 255, 255)):
        if ancho <= 0 or alto <= 0:
            raise ValueError('dimensiones de framebuffer invalidas')
        self.ancho = int(ancho)
        self.alto = int(alto)
        self.datos = bytearray(bytes(int(v) & 255 for v in fondo) *
                               (self.ancho * self.alto))

    def poner(self, x, y, r, g, b):
        i = 3 * (int(y) * self.ancho + int(x))
        self.datos[i] = r
        self.datos[i + 1] = g
        self.datos[i + 2] = b

    def color(self, x, y):
        i = 3 * (int(y) * self.ancho + int(x))
        return (self.datos[i], self.datos[i + 1], self.datos[i + 2])

    def fila(self, y):
        base = 3 * int(y) * self.ancho
        return [tuple(self.datos[base + 3 * x:base + 3 * x + 3])
                for x in range(self.ancho)]

    def pixeles(self):
        for y in range(self.alto):
            for x in range(self.ancho):
                yield (x, y) + self.color(x, y)


def _pintar_spans(spans, espacio, fb=None, al_pixel=None, al_span=None):
    ncomp = _COMPONENTES[espacio]
    n = 0
    for sp in spans:
        if al_span is not None:
            al_span(sp)
        pintar = (fb is not None or al_pixel is not None)
        if not pintar:
            n += sp.x1 - sp.x0 + 1
            continue
        col = list(sp.color)
        paso = sp.paso
        for x in range(sp.x0, sp.x1 + 1):
            r, g, b = _componentes_fijos_a_rgb(col, espacio)
            if al_pixel is not None:
                al_pixel(x, sp.y, r, g, b)
            else:
                fb.poner(x, sp.y, r, g, b)
            for k in range(ncomp):
                col[k] += paso[k]
            n += 1
    return n


def pintar_plan(plan, fb=None, *, al_pixel=None, al_span=None):
    """Pinta un `PlanMalla` en `fb` o con `al_pixel(x, y, r, g, b)`."""
    return _pintar_spans(plan.spans, plan.espacio, fb=fb,
                         al_pixel=al_pixel, al_span=al_span)


def pintar_triangulos(triangulos, ancho, alto, *, fb=None, al_pixel=None,
                      espacio='DeviceRGB', clip=None, al_span=None):
    """Pinta una secuencia de triángulos con el rasterizador de referencia.

    - `fb`: `Framebuffer` destino; si se da, `ancho`/`alto` deben coincidir.
    - `al_pixel(x, y, r, g, b)`: callback por píxel pintado (tiene prioridad
      sobre `fb`, como en el resto de módulos Python del proyecto).
    - `al_span(span)`: callback opcional por cada span generado.
    Devuelve el número de píxeles cubiertos (pintados o contados).
    """
    if fb is not None:
        ancho = fb.ancho
        alto = fb.alto
    if ancho is None or alto is None:
        raise ValueError('se necesitan ancho y alto o un Framebuffer')
    esp = normalizar_espacio(espacio)
    cl = _normalizar_clip(clip, ancho, alto)
    ncomp = _COMPONENTES[esp]

    def spans():
        for tri in triangulos:
            yield from _spans_triangulo_fijo(tri, cl, ncomp)

    return _pintar_spans(spans(), esp, fb=fb, al_pixel=al_pixel,
                         al_span=al_span)


def pintar_malla(malla, ancho=None, alto=None, *, fb=None, al_pixel=None,
                 clip=None, al_span=None, **subdivision):
    """Pinta una `Malla` (aplica subdivisión 6/7 si procede)."""
    if fb is not None:
        ancho = fb.ancho
        alto = fb.alto
    if ancho is None or alto is None:
        raise ValueError('se necesitan ancho y alto o un Framebuffer')
    tris = malla.triangulos(**subdivision) if isinstance(malla, Malla) else malla
    return pintar_triangulos(tris, ancho, alto, fb=fb, al_pixel=al_pixel,
                             espacio=getattr(malla, 'espacio', 'DeviceRGB'),
                             clip=clip, al_span=al_span)


# ---------------------------------------------------------------------------
# Plan de spans y emisor BF compacto
# ---------------------------------------------------------------------------

class PlanMalla:
    """Plan de pintado: lista de `Span` en coma fija + metadatos.

    Atributos:
      - `ancho`, `alto`: página en píxeles para la que se generó.
      - `espacio`: espacio de color del sombreado (los colores de las spans
        están en ese espacio, Q8.16).
      - `componentes`: 1, 3 o 4.
      - `spans`: tupla de `Span`.
      - `n_pixeles`: suma de longitudes de las spans.
      - `clip`: clip usado `(x0, y0, x1, y1)`.
    """

    def __init__(self, ancho, alto, espacio, spans, clip=None):
        self.ancho = int(ancho)
        self.alto = int(alto)
        self.espacio = normalizar_espacio(espacio)
        self.componentes = _COMPONENTES[self.espacio]
        self.spans = tuple(spans)
        self.clip = clip
        self.n_pixeles = sum(sp.x1 - sp.x0 + 1 for sp in self.spans)

    def __len__(self):
        return len(self.spans)

    def spans_por_fila(self):
        """Diccionario y -> lista de spans (en el orden del plan)."""
        d = {}
        for sp in self.spans:
            d.setdefault(sp.y, []).append(sp)
        return d

    def pintar(self, fb=None, *, al_pixel=None, al_span=None):
        """Pinta el plan en `fb` o con callback (equivale a `pintar_plan`)."""
        return pintar_plan(self, fb=fb, al_pixel=al_pixel, al_span=al_span)


def generar_plan(fuente, ancho, alto, *, clip=None, subdivision=None,
                 espacio=None, max_triangulos=None):
    """Genera un `PlanMalla` a partir de una `Malla` o de triángulos.

    - `fuente`: `Malla` (se usa su `espacio` y `triangulos(subdivision)`) o
      una secuencia de `Triangulo` (se usa `espacio`, por defecto DeviceRGB).
    - `clip`: rectángulo de página en píxeles `[x0,x1) x [y0,y1)`.
    - `subdivision`: dict de parámetros para `subdividir_parche` (6/7).
    - `max_triangulos`: tope opcional de triángulos procesados.
    """
    esp = espacio
    if isinstance(fuente, Malla):
        if esp is None:
            esp = fuente.espacio
        kwargs = {}
        if subdivision:
            kwargs.update(subdivision)
        if max_triangulos is not None:
            kwargs['max_triangulos'] = max_triangulos
        tris = fuente.triangulos(**kwargs)
    else:
        if esp is None:
            esp = 'DeviceRGB'
        def _iter():
            n = 0
            for t in fuente:
                n += 1
                if max_triangulos is not None and n > max_triangulos:
                    raise LimiteMalla('plan supera %d triangulos' % max_triangulos)
                yield t
        tris = _iter()
    esp = normalizar_espacio(esp)
    ncomp = _COMPONENTES[esp]
    cl = _normalizar_clip(clip, ancho, alto)
    spans = []
    for tri in tris:
        spans.extend(_spans_triangulo_fijo(tri, cl, ncomp))
    return PlanMalla(ancho, alto, esp, spans, clip=cl)


def _fijo_celdas_bf(valor, celdas=None):
    """Número entero con signo -> celdas [signo, nibble0..n-1] de Fijo."""
    import sombreado as s
    if celdas is None:
        celdas = s.N_NORM
    valor = int(valor)
    signo = 1 if valor < 0 else 0
    mag = -valor if valor < 0 else valor
    if mag >= (1 << (4 * celdas)):
        raise LimiteMalla('valor fijo %d no cabe en %d nibbles' % (valor, celdas))
    return [signo] + [(mag >> (4 * i)) & 15 for i in range(celdas)]


def preparar_plan_bf(M, plan):
    """Reserva en la cinta de `M` las tablas del plan y su estado.

    `M` es un `sombreado.Marco` (el mismo tipo que usan los sombreadores
    axial/radial); esta función mueve `M.pasillo` y `M.fin` a la derecha de
    las celdas nuevas, de modo que las tablas del plan quedan a la izquierda
    del corredor de `idx_get`/`idx_set`.  Debe llamarse una sola vez por
    `M` (después de crear `M` y antes de `emitir_bf`; `emitir_bf` ya la llama)
    y antes de `sombreado.iniciar` no es necesario: `iniciar` sólo toca sus
    propios campos y buffers.  Devuelve `(base, stride, estado)`.

    Disposición de cada span en cinta (stride celdas):
      [y, x0, fb0, len,
       color[0] (signo + N_NORM nibbles), ..., color[ncomp-1],
       paso[0] ..., paso[ncomp-1]]
    donde `fb0 = 3 * (y * M.ancho + x0)`.
    """
    import sombreado as s
    ncomp = plan.componentes
    if ncomp not in (1, 3, 4):
        raise ValueError('plan con %r componentes no soportado en BF' % (ncomp,))
    if plan.ancho != M.ancho or plan.alto != M.alto:
        raise ValueError('el plan (%dx%d) no coincide con el Marco (%dx%d)'
                         % (plan.ancho, plan.alto, M.ancho, M.alto))
    nn = 1 + s.N_NORM
    stride = 4 + 2 * ncomp * nn
    base = max(getattr(M, 'fin', M.pasillo + 24), M.pasillo + 24)
    total = len(plan.spans) * stride
    estado = base + total
    celdas = {}
    cur = estado
    for nombre in ('plect', 'rest', 'len', 'fbi', 'y', 'x', 'idx', 'tmp',
                   't0', 't1', 't2', 't3', 't4', 't5'):
        celdas[nombre] = cur
        cur += 1
    adv = cur
    cur += nn
    curs = []
    pasos = []
    bytes_c = []
    for _ in range(ncomp):
        curs.append(cur)
        cur += nn
        pasos.append(cur)
        cur += nn
        bytes_c.append(cur)
        cur += 1
    M.pasillo = cur + 8
    M.fin = M.pasillo + 24
    M.malla_base = base
    M.malla_stride = stride
    M.malla_estado = estado
    M.malla_celdas = celdas
    M.malla_cur = tuple(curs)
    M.malla_paso = tuple(pasos)
    M.malla_bytes = tuple(bytes_c)
    M.malla_adv = adv
    M.malla_ncomp = ncomp
    # Celdas de estado expuestas para callbacks BF (se actualizan por píxel).
    M.malla_x = celdas['x']
    M.malla_y = celdas['y']
    M.malla_fb_idx = celdas['fbi']
    return base, stride, estado


def _celdas_de_span_bf(span, M):
    """Lista de celdas [y, x0, fb0, len, colores..., pasos...] de un span."""
    import sombreado as s
    vals = [int(span.y), int(span.x0),
            int(3 * (span.y * M.ancho + span.x0)),
            int(span.x1 - span.x0 + 1)]
    for c in range(len(span.color)):
        v = int(span.color[c])
        if v < 0 or v >= (1 << (4 * s.N_NORM)):
            raise LimiteMalla('color de span fuera de rango: %r' % (v,))
        vals.extend(_fijo_celdas_bf(v, s.N_NORM))
    for c in range(len(span.paso)):
        v = int(span.paso[c])
        if abs(v) >= (1 << (4 * s.N_NORM)):
            raise LimiteMalla('paso de span fuera de N_NORM: %r' % (v,))
        vals.extend(_fijo_celdas_bf(v, s.N_NORM))
    return vals


def emitir_bf(b, M, plan, al_pixel=None):
    """Emite BF compacto que pinta `plan` sobre el `sombreado.Marco` `M`.

    Requisitos:
      - `M` es un `sombreado.Marco` con `M.fb` (3 celdas/píxel) o se pasa
        `al_pixel(b, M)` (callback de generación, como en `sombreado.py`:
        se llama una vez aquí para emitir el código del cuerpo de píxel y en
        tiempo de ejecución se ejecutará por píxel con los bytes en
        `M.color_r/g/b`; además puede leer las celdas `M.malla_x`,
        `M.malla_y` y `M.malla_fb_idx`).
      - El llamador ha llamado antes a `sombreado.iniciar(b, M)` y el código
        BF resultante se ejecuta con la cinta a cero.  `emitir_bf` llama a
        `preparar_plan_bf` y a `sombreado._fijar_ctes`; no inicializa el
        resto de constantes del `Marco`.
      - El plan se carga en cinta con `b.set`: el programa crece O(celdas del
        plan) en el setup, mientras el bucle de pintado es de tamaño fijo
        respecto al número de spans.

    Devuelve `M`.
    """
    import sombreado as s
    from bfasm import BF  # noqa: F401  (documenta dependencia del emisor)
    plan = plan if isinstance(plan, PlanMalla) else plan
    if M.fb is None and al_pixel is None:
        raise ValueError('se necesita framebuffer M.fb o callback al_pixel')
    if not plan.spans:
        return M
    base, stride, estado = preparar_plan_bf(M, plan)
    ncomp = plan.componentes
    celdas = M.malla_celdas
    curs = M.malla_cur
    pasos = M.malla_paso
    bytes_c = M.malla_bytes
    adv = M.malla_adv
    nnum = 1 + s.N_NORM

    # 1) Cargar las tablas del plan en cinta.
    k = base
    for sp in plan.spans:
        vals = _celdas_de_span_bf(sp, M)
        if len(vals) != stride:
            raise ValueError('span con %d celdas; se esperaban %d'
                             % (len(vals), stride))
        for v in vals:
            b.set(k, v)
            k += 1

    # 2) Constantes y estado inicial.
    s._fijar_ctes(b, M)
    for nombre, addr in celdas.items():
        b.clear(addr)
    for addr in (adv,) + tuple(curs) + tuple(pasos):
        for i in range(nnum):
            b.clear(addr + i)
    b.clear(M.color_r)
    b.clear(M.color_g)
    b.clear(M.color_b)
    b.set(celdas['plect'], 0)
    b.set(celdas['rest'], len(plan.spans))

    f = s.Fijo(b, M)

    def cargar(dst):
        s.idx_get(b, M, base, celdas['plect'], dst, celdas['tmp'])
        b.add(celdas['plect'], 1)

    def emitir_conversion_bytes():
        for c in range(ncomp):
            f.a_byte(curs[c], bytes_c[c])

    def emitir_color_a_rgb():
        if plan.espacio == 'DeviceGray':
            gb = bytes_c[0]
            for addr in (M.color_r, M.color_g, M.color_b):
                b.clear(addr)
                b.copy(gb, addr, celdas['tmp'])
        elif plan.espacio == 'DeviceRGB':
            for c, addr in enumerate((M.color_r, M.color_g, M.color_b)):
                b.clear(addr)
                b.copy(bytes_c[c], addr, celdas['tmp'])
        else:  # DeviceCMYK -> RGB = 255 - min(255, C + K)
            kk = bytes_c[3]
            for c, addr in enumerate((M.color_r, M.color_g, M.color_b)):
                sumc = celdas['t0']
                flag = celdas['t1']
                t = celdas['t2']
                u = celdas['t3']
                tmp = celdas['t4']
                scr = celdas['t5']
                b.clear(sumc)
                b.copy(bytes_c[c], sumc, scr)
                b.copy(kk, sumc, scr)
                b.lt(M.k255, sumc, flag, t, u, tmp, scr)
                b.if_(flag, lambda: b.set(sumc, 255))
                b.clear(addr)
                b.copy(M.k255, addr, scr)
                b.clear(t)
                b.copy(sumc, t, scr)
                def resta(out=addr, tmpv=t):
                    b.sub(out, 1)
                    b.sub(tmpv, 1)
                b.while_(t, resta)

    def emitir_escritura_fb():
        for c, val in enumerate((M.color_r, M.color_g, M.color_b)):
            b.clear(celdas['idx'])
            b.copy(celdas['fbi'], celdas['idx'], celdas['tmp'])
            if c:
                b.add(celdas['idx'], c)
            s.idx_set(b, M, M.fb, celdas['idx'], val, celdas['tmp'])
        b.add(celdas['fbi'], 3)

    def cuerpo_pixel():
        emitir_conversion_bytes()
        emitir_color_a_rgb()
        if al_pixel is not None:
            al_pixel(b, M)
        else:
            emitir_escritura_fb()
        # Avance DDA horizontal del color (suma de números Fijo).
        for c in range(ncomp):
            f.suma(curs[c], pasos[c], adv, s.N_NORM)
            f.copiar(adv, curs[c], s.N_NORM)
        b.add(celdas['x'], 1)
        if al_pixel is not None:
            b.add(celdas['fbi'], 3)
        b.sub(celdas['len'], 1)

    def cuerpo_span():
        cargar(celdas['y'])
        cargar(celdas['x'])
        cargar(celdas['fbi'])
        cargar(celdas['len'])
        for c in range(ncomp):
            for j in range(nnum):
                cargar(curs[c] + j)
        for c in range(ncomp):
            for j in range(nnum):
                cargar(pasos[c] + j)
        b.while_(celdas['len'], cuerpo_pixel)
        b.sub(celdas['rest'], 1)

    b.while_(celdas['rest'], cuerpo_span)
    return M


def emitir_malla_bf(b, M, malla, *, clip=None, subdivision=None,
                    al_pixel=None, max_triangulos=None):
    """Atajo: genera el plan de `malla` para `M` y emite `emitir_bf`."""
    plan = generar_plan(malla, M.ancho, M.alto, clip=clip,
                        subdivision=subdivision,
                        max_triangulos=max_triangulos)
    return emitir_bf(b, M, plan, al_pixel=al_pixel)


# ===========================================================================
# Mallas 4-7 en BF runtime: decodificador BF de streams + emisor conectado
# ===========================================================================

_MASK64 = (1 << 64) - 1
_COLOR_ESCALA = 255.0 * ONE
_PIXELES_DIRECTOS = 4096


def _bf_set_pequeno(b, addr, val):
    """addr = val para 0..255 sin bucle de decimal (emite +/- directos)."""
    val = int(val) & 0xFF
    b.at(addr)
    b.emit('[-]')
    if val:
        b.emit('+' * val)


def _bf_set_local(b, addr, val, tmp):
    """Como `BF.set`, pero con la celda temporal `tmp` junto a `addr`.

    Evita los saltos de puntero a SCRATCH2=1 en valores grandes: imprescindible
    para que el BF de coeficientes Q16.16 y celdas lejanas sea compacto.
    """
    val = int(val) & _MASK64
    b.at(tmp)
    b.emit('[-]')
    b.at(addr)
    b.emit('[-]')
    if val <= 20:
        if val:
            b.emit('+' * val)
        return
    digitos = str(val)
    b.at(addr)
    b.emit('+' * int(digitos[0]))
    for ch in digitos[1:]:
        d = int(ch)
        b.at(addr)
        b.emit('[')
        b.emit('-')
        b.at(tmp)
        b.emit('+' * 10)
        b.at(addr)
        b.emit(']')
        b.at(tmp)
        b.emit('[')
        b.emit('-')
        b.at(addr)
        b.emit('+')
        b.at(tmp)
        b.emit(']')
        b.at(addr)
        if d:
            b.emit('+' * d)


def _a64(v):
    """Entero con signo -> celda BF de 64 bits (complemento a dos)."""
    return int(v) & _MASK64


def _de64(v):
    """Celda BF de 64 bits -> entero con signo."""
    v = int(v) & _MASK64
    return v - (1 << 64) if v >= (1 << 63) else v


def _es_marco_color_alfa(M):
    return hasattr(M, 'W') and hasattr(M, 'H') and not hasattr(M, 'ancho')


def _dimensiones_marco(M):
    if hasattr(M, 'ancho'):
        return int(M.ancho), int(M.alto)
    return int(M.W), int(M.H)


def _fin_marco(M):
    cand = []
    for nombre in ('fin', 'fin_cinta', 'fin_pasillo', 'fin_buffers'):
        v = getattr(M, nombre, None)
        if isinstance(v, int):
            cand.append(v)
    p = getattr(M, 'pasillo', None)
    if isinstance(p, int):
        cand.append(p + 32)
    if hasattr(M, 'fb') and isinstance(M.fb, int):
        n = getattr(M, 'con_fb', True)
        if _es_marco_color_alfa(M):
            cand.append(M.fb + 4 * M.W * M.H)
        elif n:
            cand.append(M.fb + 3 * M.ancho * M.alto)
    return max(cand) if cand else 100


class DisposicionMalla:
    """Celdas de cinta para el decodificador BF de mallas y su estado.

    Se crea con `disposicion_malla(...)` (o la crea `emitir_malla_runtime_bf`).
    Todas las direcciones son absolutas en la cinta: `stream` es un buffer de
    `cap_stream` bytes; `vertices` guarda `max_vertices` registros de
    `vstride = (2 + ncomp) * 32` celdas (cada campo x Q16.16 con signo, y
    Q16.16, color Q8.16 se guarda como 32 bits 0/1 en complemento a dos);
    `parches` guarda `max_parches` registros de `(pnpts*2 + 4*ncomp)*32`
    celdas.  El resto
    de atributos son celdas de estado/coeficientes del lector BF y se
    consultan como `D.c['nombre']`.
    """

    def __init__(self, ancho=8, alto=8, *, tipo=4, ncomp=3,
                 espacio='DeviceRGB', bits_flag=8, bits_coord=8,
                 bits_comp=8, vertices_por_fila=None, base=100,
                 cap_stream=256, max_vertices=32, max_parches=4,
                 pnpts=None, nombre_celdas=None):
        self.ancho = int(ancho)
        self.alto = int(alto)
        self.tipo = int(tipo)
        self.ncomp = int(ncomp)
        self.espacio = normalizar_espacio(espacio)
        self.bits_flag = int(bits_flag)
        self.bits_coord = int(bits_coord)
        self.bits_comp = int(bits_comp)
        self.vertices_por_fila = vertices_por_fila
        self.cap_stream = int(cap_stream)
        self.max_vertices = int(max_vertices)
        self.max_parches = int(max_parches)
        # Cada campo (x, y, componente de color) se guarda como 32 celdas
        # binarias 0/1 (dos''s complement): en BF las celdas unarias grandes
        # son caras de copiar y los nibbles/bits son la representacion barata.
        self.vstride = (2 + self.ncomp) * 32
        if self.tipo in (6, 7):
            self.pnpts = int(pnpts) if pnpts is not None else (
                12 if self.tipo == 6 else 16)
        else:
            self.pnpts = 0
        self.pstride = (self.pnpts * 2 + 4 * self.ncomp) * 32
        pos = int(base)
        self.base = pos
        self.stream = pos
        pos += max(1, self.cap_stream)
        self.vertices = pos
        pos += max(1, self.max_vertices) * self.vstride
        self.parches = pos
        if self.tipo in (6, 7):
            pos += max(1, self.max_parches) * self.pstride
        else:
            pos += 1
        predef = [
            'pos', 'nbits', 'cur', 'rest', 'fin', 'seguir', 'nvert',
            'nparche', 'vidx', 'pidx', 'flag', 'bit', 'lt', 't', 'u',
            'tmp', 'scr', 'cond', 'hcond', 'hifb', 'hifz', 'c128', 'cif0', 'cif1',
            'cif2', 'cif3', 'q0', 'q1', 'q2', 'q3', 'q4', 'q5', 'q6',
            'q7', 'eqraw', 'kc', 'c128', 'dblx', 'dbls', 'ax', 'ay',
            'bx', 'by', 'x', 'y', 'ac', 'idxw', 'idxw2', 'valw', 'cupo',
            'hay', 'stop', 'nocond',
            'bx0', 'by0', 'kxx', 'kxy', 'kyx', 'kyy',
            'cb0', 'cb1', 'cb2', 'cb3', 'ck0', 'ck1', 'ck2', 'ck3',
        ]
        if nombre_celdas:
            for n in nombre_celdas:
                if n not in predef:
                    predef.append(n)
        self.c = {}
        for n in predef:
            self.c[n] = pos
            setattr(self, n, pos)
            pos += 1
        # Arrays de bits de los coeficientes (Q16.16 / Q8.16 con signo).
        self.coef_bits = {}
        for nombre in ('bx0', 'by0', 'kxx', 'kxy', 'kyx', 'kyy',
                       'cb0', 'cb1', 'cb2', 'cb3', 'ck0', 'ck1', 'ck2', 'ck3'):
            self.coef_bits[nombre] = [pos + i for i in range(32)]
            pos += 32
        # Acumuladores temporales de 32 bits para el decodificador.
        self.arr_bits = {}
        for nombre in ('tx', 'ty', 'accx', 'accy'):
            self.arr_bits[nombre] = [pos + i for i in range(32)]
            pos += 32
        self.bw = {}
        for nombre in ('btmp', 'bscr', 'bcarry', 'btcell', 'bc2', 'bloop',
                       'bcond', 'blt', 'bt', 'bu', 'bt2', 'bcond_add',
                       'blt2', 'bcond2', 'bloop2', 'bptr', 'bsrc'):
            self.bw[nombre] = pos
            self.c[nombre] = pos
            setattr(self, nombre, pos)
            pos += 1
        self.pasillo = pos + 8
        self.fin = self.pasillo + 24
        self.n_nombres = len(self.c)

    def celdas(self):
        return dict(self.c)

    def direcciones(self):
        return dict(self.c)

    @staticmethod
    def _leer(celdas, addr):
        if isinstance(celdas, dict):
            return celdas.get(addr, 0) & _MASK64
        if callable(celdas):
            return int(celdas(addr)) & _MASK64
        if isinstance(celdas, (bytes, bytearray)):
            return int(celdas[addr]) if 0 <= addr < len(celdas) else 0
        return int(celdas[addr]) & _MASK64

    def _campo_bits(self, celdas, base):
        v = 0
        for j in range(32):
            if self._leer(celdas, base + j) & 1:
                v |= 1 << j
        if v & 0x80000000:
            v -= 1 << 32
        return v

    def vertices_crudos(self, celdas):
        """Lista de (x Q16.16, y Q16.16, colores Q8.16) reconstruida de bits."""
        n = self._leer(celdas, self.nvert)
        salida = []
        for i in range(n):
            base = self.vertices + i * self.vstride
            campos = [self._campo_bits(celdas, base + 32 * k)
                      for k in range(2 + self.ncomp)]
            salida.append((campos[0], campos[1], tuple(campos[2:])))
        return salida

    def vertices_de_celdas(self, celdas):
        """Vértices decodificados como `Vertice` (píxeles y color 0..1)."""
        out = []
        for x, y, col in self.vertices_crudos(celdas):
            color = tuple(_clamp01(v / _COLOR_ESCALA) for v in col)
            out.append(Vertice(x / float(ONE), y / float(ONE), color))
        return out

    def parches_crudos(self, celdas):
        """Lista de (puntos Q16.16, colores Q8.16) de parches tipo 6/7."""
        if self.tipo not in (6, 7):
            return []
        n = self._leer(celdas, self.nparche)
        nf = self.pnpts * 2 + 4 * self.ncomp
        salida = []
        for i in range(n):
            base = self.parches + i * self.pstride
            campos = [self._campo_bits(celdas, base + 32 * k)
                      for k in range(nf)]
            pts = []
            for k in range(self.pnpts):
                pts.append((campos[2 * k], campos[2 * k + 1]))
            cols = []
            for j in range(4):
                off = self.pnpts * 2 + j * self.ncomp
                cols.append(tuple(campos[off:off + self.ncomp]))
            salida.append((pts, cols))
        return salida

    def parches_de_celdas(self, celdas):
        """Parches decodificados: puntos en píxeles y colores 0..1 floats."""
        sal = []
        for pts, cols in self.parches_crudos(celdas):
            pf = [(x / float(ONE), y / float(ONE)) for x, y in pts]
            cf = [tuple(_clamp01(v / _COLOR_ESCALA) for v in c)
                  for c in cols]
            sal.append((pf, cf))
        return sal

    def leer_celda(self, celdas, nombre):
        return _de64(self._leer(celdas, self.c[nombre]))


def disposicion_malla(marco_o_ancho=8, alto=8, *, M=None, tipo=4, ncomp=3,
                      espacio='DeviceRGB', bits_flag=8, bits_coord=8,
                      bits_comp=8, vertices_por_fila=None, base=None,
                      datos=None, datos_len=None, cap_stream=None,
                      max_vertices=32, max_parches=4, pnpts=None,
                      max_triangulos=None, max_parches_presupuesto=None,
                      presupuesto=None):
    """Reserva una `DisposicionMalla` en la cinta (y opcionalmente en `M`).

    Formatos de llamada:
      - `disposicion_malla(ancho, alto, ...)`: disposición independiente.
      - `disposicion_malla(M, ...)`: usa las dimensiones de `M` (Marco de
        `sombreado` o `color_alfa`) y coloca las celdas a la derecha de sus
        buffers.  No mueve `M.pasillo` (el decodificador usa el pasillo propio
        de la disposición).
    `datos` (bytes) fija `cap_stream` al tamaño del stream; `presupuesto` o
    `max_triangulos`/`max_parches_presupuesto` limitan las cotas por defecto.
    """
    if M is None and not isinstance(marco_o_ancho, (int, float)):
        M = marco_o_ancho
    if M is not None:
        ancho, alto = _dimensiones_marco(M)
        if base is None:
            base = _fin_marco(M) + 16
    else:
        ancho = int(marco_o_ancho)
    if datos is not None and cap_stream is None:
        cap_stream = len(datos)
    elif cap_stream is None and datos_len is not None:
        cap_stream = int(datos_len)
    if cap_stream is None:
        cap_stream = 256
    if presupuesto is not None:
        if max_triangulos is None:
            max_triangulos = presupuesto
        if max_parches_presupuesto is None:
            max_parches_presupuesto = presupuesto
    if max_triangulos is not None:
        max_vertices = min(int(max_vertices), int(max_triangulos) * 3)
    if max_parches_presupuesto is not None:
        max_parches = min(int(max_parches), int(max_parches_presupuesto))
    return DisposicionMalla(
        ancho, alto, tipo=tipo, ncomp=ncomp, espacio=espacio,
        bits_flag=bits_flag, bits_coord=bits_coord, bits_comp=bits_comp,
        vertices_por_fila=vertices_por_fila, base=base if base is not None else 100,
        cap_stream=cap_stream, max_vertices=max_vertices,
        max_parches=max_parches, pnpts=pnpts)


def _primer_color_rgb(plan):
    """RGB del primer píxel del plan y si todo el plan es de color uniforme."""
    if not plan.spans:
        return None, True
    primero = None
    uniforme = True
    for sp in plan.spans:
        col = list(sp.color)
        paso = sp.paso
        n = sp.x1 - sp.x0 + 1
        if primero is None:
            primero = _componentes_fijos_a_rgb(col, plan.espacio)
        for i in range(n):
            rgb = _componentes_fijos_a_rgb(col, plan.espacio)
            if rgb != primero:
                uniforme = False
                break
            for k in range(len(col)):
                col[k] += paso[k]
        if not uniforme:
            break
    return primero, uniforme


def _emitir_plan_directo_bf(b, M, plan):
    """Emisor BF directo de un plan pequeño: escribe cada píxel en el fb.

    - Con `sombreado.Marco` escribe 3 celdas/píxel en `M.fb`.
    - Con `color_alfa.Marco` escribe 4 celdas/píxel (R,G,B,255); para un plan
      uniforme emite además rectángulos por span con
      `color_alfa.emitir_pintar_rect` (respeta scissor/alfa Normal).
    No usa Fijo ni tablas: el código BF es diminuto para pruebas y mallas
    pequeñas, y crece O(píxeles) (por eso hay tope `_PIXELES_DIRECTOS`).
    """
    es_alfa = _es_marco_color_alfa(M)
    if es_alfa:
        if M.fb is None:
            raise ValueError('color_alfa.Marco sin framebuffer fb')
        import color_alfa as ca
        rgb_unif, uniforme = _primer_color_rgb(plan)
        if uniforme and rgb_unif is not None:
            # Fusiona spans contiguos de la misma fila en rectángulos.
            por_fila = {}
            for sp in plan.spans:
                por_fila.setdefault(int(sp.y), []).append(
                    (int(sp.x0), int(sp.x1) + 1))
            for y in sorted(por_fila):
                tramos = sorted(por_fila[y])
                fusion = []
                for x0, x1 in tramos:
                    if fusion and x0 <= fusion[-1][1]:
                        fusion[-1] = (fusion[-1][0], max(fusion[-1][1], x1))
                    else:
                        fusion.append((x0, x1))
                for x0, x1 in fusion:
                    ca.emitir_pintar_rect(b, M, x0, y, x1, y + 1,
                                          rgb_unif, 255, 'Normal')
            return
        for sp in plan.spans:
            col = list(sp.color)
            for x in range(sp.x0, sp.x1 + 1):
                r, g, bl = _componentes_fijos_a_rgb(col, plan.espacio)
                base = M.fb + 4 * (sp.y * M.W + x)
                _bf_set_pequeno(b, base, r)
                _bf_set_pequeno(b, base + 1, g)
                _bf_set_pequeno(b, base + 2, bl)
                _bf_set_pequeno(b, base + 3, 255)
                for k in range(len(col)):
                    col[k] += sp.paso[k]
        return
    if not hasattr(M, 'fb') or M.fb is None:
        raise ValueError('se necesita M.fb para el emisor directo de mallas')
    for sp in plan.spans:
        col = list(sp.color)
        for x in range(sp.x0, sp.x1 + 1):
            r, g, bl = _componentes_fijos_a_rgb(col, plan.espacio)
            base = M.fb + 3 * (sp.y * M.ancho + x)
            _bf_set_pequeno(b, base, r)
            _bf_set_pequeno(b, base + 1, g)
            _bf_set_pequeno(b, base + 2, bl)
            for k in range(len(col)):
                col[k] += sp.paso[k]


def _emitir_plan_bf_conectado(b, M, plan, *, al_pixel=None,
                              max_directo=_PIXELES_DIRECTOS):
    """Emite el plan conectado a `sombreado.Marco` o `color_alfa.Marco`.

    - callback `al_pixel`: usa el emisor de tablas/Fijo existente (`emitir_bf`).
    - plan ≤ `max_directo`: emisor directo diminuto (`_emitir_plan_directo_bf`).
    - plan mayor sin callback: `sombreado.Marco` usa `emitir_bf`; un
      `color_alfa.Marco` no uniforme lanza `LimiteMalla` (use `al_pixel` o un
      Marco de sombreado para gradientes enormes).
    """
    import sombreado as s
    if not plan.spans:
        M.malla_ncomp = plan.componentes
        return M
    if _es_marco_color_alfa(M):
        if al_pixel is not None:
            raise LimiteMalla(
                'color_alfa.Marco no admite al_pixel de sombreado; use un '
                'sombreado.Marco o pinte con el plan Python')
        if plan.n_pixeles <= max_directo:
            _emitir_plan_directo_bf(b, M, plan)
            M.malla_ncomp = plan.componentes
            return M
        _, uniforme = _primer_color_rgb(plan)
        if uniforme:
            _emitir_plan_directo_bf(b, M, plan)
            M.malla_ncomp = plan.componentes
            return M
        raise LimiteMalla(
            'plan de malla no uniforme con %d píxeles supera max_directo=%d '
            'para color_alfa.Marco; aumente max_directo o use sombreado.Marco'
            % (plan.n_pixeles, max_directo))
    if al_pixel is not None:
        return emitir_bf(b, M, plan, al_pixel=al_pixel)
    if plan.n_pixeles <= max_directo:
        _emitir_plan_directo_bf(b, M, plan)
        M.malla_ncomp = plan.componentes
        return M
    return emitir_bf(b, M, plan)


def emitir_decodificador_malla_bf(b, D, datos, tipo, *, ctm=(1, 0, 0, 1, 0, 0),
                                  espacio='DeviceRGB', decode=None,
                                  bits_flag=8, bits_coord=8, bits_comp=8,
                                  vertices_por_fila=None, funcion=None,
                                  max_vertices=None, max_parches=None,
                                  inicializar=True):
    """Emite BF que decodifica en runtime un stream de malla en `D`.

    El stream `datos` (bytes ya descomprimidos) se carga en `D.stream` y un
    lector de bits MSB en BF lee flags, coordenadas y colores, aplicando
    `/Decode` y la CTM con aritmetica fija de 32 bits representada **bit a
    bit** (celdas 0/1): en Brainfuck las celdas unarias grandes son caras de
    copiar, mientras que los arrays de bits se desplazan/suman en O(32) con
    coste acotado.  Escribe los campos decodificados en `D.vertices` (y los
    parches 6/7 en `D.parches`) como 32 celdas 0/1 por campo (dos''s
    complement: coordenadas Q16.16 en pixeles de dispositivo, color Q8.16
    0..255) y actualiza `D.nvert`/`D.nparche`.  Los bucles estan acotados por
    `max_vertices`/`max_parches` y por los bits restantes del stream.

    Cobertura del decodificador runtime:
      - tipo 4: flags 0/1/2 (se consumen los 2 vertices extra del flag 0);
        se guardan todos los vertices leidos del stream en orden.
      - tipo 5: `VerticesPerRow` se respeta en el orden de lectura (filas
        completas en `D.vertices`); la topologia de triangulos la usa el plan.
      - tipos 6/7: flags 0/1/2/3 con reutilizacion de arista; se guardan los
        12/16 puntos de perimetro (tipo 6 sin calcular los 4 interiores de
        Coons en BF: los calcula el plan Python) y los 4 colores de esquina.
      - `/Function`: el stream se lee como 1 componente `t`; la funcion se
        aplica al generar el plan (no se emite el evaluador de funciones).
      - Stream truncado: se procesan solo registros completos (el ultimo
        registro parcial se descarta) y se para limpiamente.
    """
    import sombreado as s
    datos = bytes(datos)
    tipo = int(tipo)
    esp = normalizar_espacio(espacio)
    ncomp_total = _COMPONENTES[esp]
    ncomp = 1 if funcion is not None else ncomp_total
    if D.tipo != tipo:
        raise ValueError('DisposicionMalla.tipo=%r no coincide con tipo=%r'
                         % (D.tipo, tipo))
    if len(datos) > D.cap_stream:
        raise LimiteMalla('stream de %d bytes no cabe en cap_stream=%d'
                          % (len(datos), D.cap_stream))
    if max_vertices is None:
        max_vertices = D.max_vertices
    if max_parches is None:
        max_parches = D.max_parches
    d = _normalizar_decode(decode, ncomp, int(bits_coord), int(bits_comp))
    maxc = float((1 << int(bits_coord)) - 1)
    maxk = float((1 << int(bits_comp)) - 1)
    sx = (d[1] - d[0]) / maxc
    sy = (d[3] - d[2]) / maxc
    a_, bm_, c_, dd_, e_, f_ = (float(v) for v in ctm)
    coef = {
        'bx0': int(round((a_ * d[0] + c_ * d[2] + e_) * ONE)) & 0xFFFFFFFF,
        'by0': int(round((bm_ * d[0] + dd_ * d[2] + f_) * ONE)) & 0xFFFFFFFF,
        'kxx': int(round(a_ * sx * ONE)) & 0xFFFFFFFF,
        'kxy': int(round(c_ * sy * ONE)) & 0xFFFFFFFF,
        'kyx': int(round(bm_ * sx * ONE)) & 0xFFFFFFFF,
        'kyy': int(round(dd_ * sy * ONE)) & 0xFFFFFFFF,
    }
    for j in range(4):
        base_c = d[4 + 2 * j] if j < ncomp else 0.0
        esc_c = ((d[5 + 2 * j] - d[4 + 2 * j]) / maxk) if j < ncomp else 0.0
        coef['cb%d' % j] = int(round(base_c * _COLOR_ESCALA)) & 0xFFFFFFFF
        coef['ck%d' % j] = int(round(esc_c * _COLOR_ESCALA)) & 0xFFFFFFFF
    C = D.c
    bw = D.bw
    bf = int(bits_flag)
    bc = int(bits_coord)
    bk = int(bits_comp)
    if bf <= 0 or bf > 32 or bc < 1 or bc > 32 or bk < 1 or bk > 16:
        raise ValueError('bits de malla fuera de rango: flag=%r coord=%r comp=%r'
                         % (bits_flag, bits_coord, bits_comp))
    pair_bits = bf + 2 * bc + ncomp * bk
    vertex_bits = 2 * bc + ncomp * bk
    tmp = C['tmp']
    scr = C['scr']
    lt = C['lt']
    t = C['t']
    u = C['u']
    kc = C['kc']
    bit = C['bit']
    dblx = C['dblx']
    dbls = C['dbls']
    # celdas locales al bloque de arrays de bits (cerca de D.coef_bits)
    bt = bw['bt']
    bu = bw['bu']
    btmp = bw['btmp']
    bscr = bw['bscr']
    bcarry = bw['bcarry']
    btcell = bw['btcell']
    bc2 = bw['bc2']
    bloop = bw['bloop']
    bcond = bw['bcond']
    blt = bw['blt']
    bcond_add = bw['bcond_add']
    bt2 = bw['bt2']
    blt2 = bw['blt2']
    bcond2 = bw['bcond2']
    bloop2 = bw['bloop2']
    bptr = bw['bptr']
    bsrc = bw['bsrc']
    tx = D.arr_bits['tx']
    ty = D.arr_bits['ty']
    accx = D.arr_bits['accx']
    accy = D.arr_bits['accy']

    def clear(*nombres):
        for n in nombres:
            b.clear(C[n] if isinstance(n, str) else n)

    def clear_many(*addrs):
        for z in addrs:
            b.clear(z)

    # --- lector de bits MSB (escalares pequenos para flags/estado) ---------
    def doble_scalar(addr):
        b.clear(dblx)
        b.clear(dbls)
        b.copy(addr, dblx, dbls)
        b.copy(dblx, addr, dbls)
        b.clear(dblx)
        b.clear(dbls)

    def lt_const(cell, k, out):
        clear_many(t, u, tmp, scr)
        if k:
            _bf_set_local(b, kc, int(k), tmp)
        else:
            b.clear(kc)
        clear_many(t, u, tmp, scr)
        b.lt(cell, kc, out, t, u, tmp, scr)

    def ge_const(cell, k, out):
        lt_const(cell, k, lt)
        b.clear(tmp)
        b.clear(scr)
        b.not_(lt, out, tmp, scr)

    def eq_const(cell, k, out):
        clear('eqraw')
        b.clear(tmp)
        b.clear(scr)
        b.copy(cell, C['eqraw'], tmp)
        if k:
            b.sub(C['eqraw'], int(k))
        b.clear(tmp)
        b.clear(scr)
        b.not_(C['eqraw'], out, tmp, scr)

    def cargar_byte():
        b.clear(tmp)
        s.idx_get(b, D, D.stream, C['pos'], C['cur'], tmp)
        b.add(C['pos'], 1)
        b.set(C['nbits'], 8)

    def leer_bit():
        b.sub(C['rest'], 1)
        b.clear(C['hifz'])
        b.clear(tmp)
        b.clear(scr)
        b.not_(C['nbits'], C['hifz'], tmp, scr)
        b.if_(C['hifz'], cargar_byte)
        b.sub(C['nbits'], 1)
        clear('lt', 't', 'u', 'tmp', 'scr')
        b.lt(C['cur'], C['c128'], C['lt'], C['t'], C['u'], C['tmp'], C['scr'])
        b.clear(tmp)
        b.clear(scr)
        b.not_(C['lt'], C['bit'], tmp, scr)
        b.clear(C['hifb'])
        b.clear(tmp)
        b.copy(C['bit'], C['hifb'], tmp)
        b.if_(C['hifb'], lambda: b.sub(C['cur'], 128))
        doble_scalar(C['cur'])

    def leer_raw(nbits, out_name):
        out = C[out_name]
        b.clear(out)
        for _ in range(int(nbits)):
            leer_bit()
            doble_scalar(out)
            b.clear(tmp)
            b.copy(C['bit'], out, tmp)

    # --- aritmetica de arrays de 32 bits (celulas 0/1, complemento a dos) --
    def bits_clear(arr):
        for ad in arr:
            b.clear(ad)

    def bits_double(arr):
        b.clear(btmp)
        for i in range(31, 0, -1):
            b.clear(arr[i])
            b.copy(arr[i - 1], arr[i], btmp)
        b.clear(arr[0])

    def bits_add_arr(dst, src):
        # Suma ripple-add de 32 bits con bucle runtime y corredor indexado:
        # el codigo emitido es constante aunque se llame desde cada campo.
        dst_base = dst[0]
        src_base = src[0]
        b.clear(bcarry)
        b.clear(bptr)
        b.clear(btmp)
        _bf_set_local(b, bloop2, 32, bscr)

        def un_bit():
            b.clear(btmp)
            s.idx_get(b, D, dst_base, bptr, bt2, btmp)
            b.clear(btmp)
            s.idx_get(b, D, src_base, bptr, blt2, btmp)
            b.clear(btcell)
            b.clear(btmp)
            b.copy(bt2, btcell, btmp)
            b.copy(blt2, btcell, btmp)
            b.copy(bcarry, btcell, btmp)
            b.clear(bt)
            b.clear(bu)
            b.clear(btmp)
            b.clear(bscr)
            b.clear(blt)
            b.lt(btcell, bc2, blt, bt, bu, btmp, bscr)
            b.clear(btmp)
            b.clear(bscr)
            b.clear(bcond)
            b.not_(blt, bcond, btmp, bscr)
            b.clear(bcarry)
            b.if_(bcond, lambda: (b.sub(btcell, 2), b.set(bcarry, 1)))
            b.clear(btmp)
            s.idx_set(b, D, dst_base, bptr, btcell, btmp)
            b.add(bptr, 1)
            b.sub(bloop2, 1)
        b.while_(bloop2, un_bit)
        b.clear(bcarry)
        b.clear(bptr)
        b.clear(bt2)
        b.clear(blt2)
        b.clear(btcell)
        b.clear(btmp)
        b.clear(bscr)

    def acumular_campos(pares, nbits):
        for arr, _coef in pares:
            bits_clear(arr)
        b.clear(btmp)
        _bf_set_local(b, bloop, int(nbits), btmp)

        def cuerpo():
            leer_bit()
            for arr, coef_n in pares:
                bits_double(arr)
                b.clear(bcond_add)
                b.clear(btmp)
                b.copy(C['bit'], bcond_add, btmp)
                b.if_(bcond_add,
                      lambda arr=arr, coef_n=coef_n:
                      bits_add_arr(arr, D.coef_bits[coef_n]))
            b.sub(bloop, 1)
        b.while_(bloop, cuerpo)

    def leer_coord_pair():
        acumular_campos([(tx, 'kxx'), (ty, 'kyx')], bc)
        acumular_campos([(accx, 'kxy'), (accy, 'kyy')], bc)
        bits_add_arr(tx, D.coef_bits['bx0'])
        bits_add_arr(ty, D.coef_bits['by0'])
        bits_add_arr(tx, accx)
        bits_add_arr(ty, accy)

    # --- escritura de campos en vertices/parches ---------------------------
    def sumar_const(cell, n):
        n = int(n)
        while n > 2000:
            b.add(cell, 2000)
            n -= 2000
        if n:
            b.add(cell, n)

    def restar_const(cell, n):
        n = int(n)
        while n > 2000:
            b.sub(cell, 2000)
            n -= 2000
        if n:
            b.sub(cell, n)

    def escribir_arr_en_celda_ptr(base_arr, ptr_cell, arr):
        # Copia 32 celdas 0/1 de arr (contiguo) a base_arr[ptr..ptr+31].
        arr_base = arr[0]
        b.clear(bsrc)
        b.clear(btmp)
        _bf_set_local(b, bloop2, 32, bscr)

        def un_bit():
            b.clear(btmp)
            s.idx_get(b, D, arr_base, bsrc, bt2, btmp)
            b.clear(btmp)
            s.idx_set(b, D, base_arr, ptr_cell, bt2, btmp)
            b.add(bsrc, 1)
            b.add(ptr_cell, 1)
            b.sub(bloop2, 1)
        b.while_(bloop2, un_bit)
        b.clear(bsrc)
        b.clear(bt2)
        b.clear(btmp)
        b.clear(bscr)

    def escribir_arr_en_ptr(base_arr, ptr_name, arr):
        escribir_arr_en_celda_ptr(base_arr, C[ptr_name], arr)

    def decodificar_y_guardar_vertice():
        leer_coord_pair()
        # Escribir x, y y componentes de color secuencialmente desde vidx.
        b.clear(C['idxw'])
        b.clear(tmp)
        b.copy(C['vidx'], C['idxw'], tmp)
        escribir_arr_en_celda_ptr(D.vertices, C['idxw'], tx)
        escribir_arr_en_celda_ptr(D.vertices, C['idxw'], ty)
        for j in range(ncomp):
            acumular_campos([(tx, 'ck%d' % j)], bk)
            bits_add_arr(tx, D.coef_bits['cb%d' % j])
            escribir_arr_en_celda_ptr(D.vertices, C['idxw'], tx)
        b.add(C['vidx'], D.vstride)
        b.add(C['nvert'], 1)

    # --- carga inicial de stream, coeficientes y estado -------------------
    for i, byte in enumerate(datos):
        _bf_set_pequeno(b, D.stream + i, byte)
    for nombre, val in coef.items():
        bits_set = D.coef_bits[nombre]
        for i, addr in enumerate(bits_set):
            if (int(val) >> i) & 1:
                b.set(addr, 1)
            else:
                b.clear(addr)
    # coeficientes escalares legados (por compatibilidad con D.c) a 0
    for nombre in ('bx0', 'by0', 'kxx', 'kxy', 'kyx', 'kyy',
                   'cb0', 'cb1', 'cb2', 'cb3', 'ck0', 'ck1', 'ck2', 'ck3'):
        b.clear(C[nombre])
    b.set(bc2, 2)
    for nombre in ('pos', 'nbits', 'cur', 'nvert', 'nparche', 'vidx',
                   'pidx', 'flag', 'bit', 'lt', 't', 'u', 'tmp', 'scr',
                   'cond', 'hcond', 'hifb', 'hifz', 'cif0', 'cif1', 'cif2',
                   'cif3', 'q0', 'q1', 'q2', 'q3', 'q4', 'q5', 'q6', 'q7',
                   'eqraw', 'kc', 'c128', 'dblx', 'dbls', 'ax', 'ay', 'bx',
                   'by', 'x', 'y', 'ac', 'idxw', 'idxw2', 'valw', 'cupo',
                   'hay', 'stop', 'nocond', 'fin', 'seguir',
                   'btmp', 'bscr', 'bcarry', 'btcell', 'bloop', 'bcond',
                   'blt', 'bt', 'bu', 'bt2', 'bcond_add', 'blt2', 'bcond2',
                   'bloop2', 'bptr', 'bsrc'):
        b.clear(C[nombre])
    b.clear(tmp)
    b.clear(scr)
    _bf_set_local(b, C['rest'], len(datos) * 8, tmp)
    b.clear(tmp)
    _bf_set_pequeno(b, C['c128'], 128)
    b.clear(tmp)
    # cupo de registros/vertices (cota conservadora para tipos 4/5)
    cupo_ini = (int(max_parches) if tipo in (6, 7) else
                int(max_vertices))
    _bf_set_local(b, C['cupo'], cupo_ini, tmp)
    b.clear(tmp)
    b.set(C['seguir'], 1)

    # --- bucle de decodificacion -----------------------------------------
    if tipo in (4, 5):
        need = pair_bits if tipo == 4 else vertex_bits

        def cuerpo_loop():
            ge_const(C['rest'], need, C['hay'])
            b.clear(tmp)
            b.clear(scr)
            b.not_(C['hay'], C['nocond'], tmp, scr)
            def parar():
                b.clear(C['seguir'])
                b.set(C['cupo'], 1)
            b.if_(C['nocond'], parar)
            b.clear(C['q0'])
            b.clear(tmp)
            b.copy(C['hay'], C['q0'], tmp)

            def procesar():
                if tipo == 4:
                    leer_raw(bf, 'flag')
                decodificar_y_guardar_vertice()
                if tipo == 4:
                    eq_const(C['flag'], 0, C['q1'])
                    b.clear(C['q2'])
                    b.clear(tmp)
                    b.copy(C['q1'], C['q2'], tmp)
                    def preparar_extra():
                        b.clear(C['bx'])
                        b.set(C['bx'], 2)
                    b.if_(C['q2'], preparar_extra)

                    def bucle_extra():
                        ge_const(C['rest'], pair_bits, C['hay'])
                        b.clear(tmp)
                        b.clear(scr)
                        b.not_(C['hay'], C['nocond'], tmp, scr)
                        def parar_extra():
                            b.clear(C['seguir'])
                            b.set(C['cupo'], 1)
                            b.clear(C['bx'])
                        b.if_(C['nocond'], parar_extra)
                        b.clear(C['q3'])
                        b.clear(tmp)
                        b.copy(C['hay'], C['q3'], tmp)
                        def extra_uno():
                            leer_raw(bf, 'flag')
                            decodificar_y_guardar_vertice()
                        b.if_(C['q3'], extra_uno)
                        b.sub(C['bx'], 1)
                    b.while_(C['bx'], bucle_extra)
            b.if_(C['q0'], procesar)
            b.sub(C['cupo'], 1)
        b.while_(C['cupo'], cuerpo_loop)
    else:
        # Tipos 6/7: parches con flags 0/1/2/3 y reutilizacion de arista.
        npts = D.pnpts
        min_payload = (npts - 4) * 2 * bc + 2 * ncomp * bk
        full_payload = npts * 2 * bc + 4 * ncomp * bk
        min_record = bf + min_payload
        rep = {
            1: ([3, 4, 5, 6], [1, 2]),
            2: ([6, 7, 8, 9], [2, 3]),
            3: ([9, 10, 11, 0], [3, 0]),
        }

        def copiar_campo_parche(dst_field, src_field):
            # dst en parche actual; src en parche anterior (pidx - pstride)
            b.clear(bptr)
            b.clear(tmp)
            b.copy(C['pidx'], bptr, tmp)
            sumar_const(bptr, dst_field * 32)
            b.clear(bsrc)
            b.clear(tmp)
            b.copy(C['pidx'], bsrc, tmp)
            restar_const(bsrc, D.pstride)
            sumar_const(bsrc, src_field * 32)
            b.clear(bloop2)
            b.set(bloop2, 32)
            def copia_bit():
                b.clear(C['valw'])
                s.idx_get(b, D, D.parches, bsrc, C['valw'], tmp)
                s.idx_set(b, D, D.parches, bptr, C['valw'], tmp)
                b.add(bsrc, 1)
                b.add(bptr, 1)
                b.sub(bloop2, 1)
            b.while_(bloop2, copia_bit)

        def cuerpo_parche():
            ge_const(C['rest'], min_record, C['hay'])
            b.clear(tmp)
            b.clear(scr)
            b.not_(C['hay'], C['nocond'], tmp, scr)
            def parar():
                b.clear(C['seguir'])
                b.set(C['cupo'], 1)
            b.if_(C['nocond'], parar)
            b.clear(C['q0'])
            b.clear(tmp)
            b.copy(C['hay'], C['q0'], tmp)

            def paso():
                leer_raw(bf, 'flag')
                eq_const(C['flag'], 0, C['q1'])
                # Si flag==0, comprobar payload completo; si no, parar.
                b.clear(C['q6'])
                b.set(C['q6'], 1)
                b.clear(C['q2'])
                b.clear(tmp)
                b.copy(C['q1'], C['q2'], tmp)
                def comprobar_full():
                    ge_const(C['rest'], full_payload, C['hay'])
                    b.clear(tmp)
                    b.clear(scr)
                    b.not_(C['hay'], C['nocond'], tmp, scr)
                    def falta():
                        b.clear(C['q6'])
                        b.clear(C['seguir'])
                        b.set(C['cupo'], 1)
                    b.if_(C['nocond'], falta)
                b.if_(C['q2'], comprobar_full)
                b.clear(C['q7'])
                b.clear(tmp)
                b.copy(C['q6'], C['q7'], tmp)

                def decodificar():
                    # Valores por defecto: flag != 0 (reutiliza 4 puntos).
                    b.clear(C['ax'])
                    b.clear(tmp)
                    b.copy(C['pidx'], C['ax'], tmp)
                    sumar_const(C['ax'], 4 * 2 * 32)
                    b.clear(C['bx'])
                    b.set(C['bx'], npts - 4)
                    b.clear(C['ay'])
                    b.clear(tmp)
                    b.copy(C['pidx'], C['ay'], tmp)
                    sumar_const(C['ay'], (npts * 2 + 2 * ncomp) * 32)
                    b.clear(C['by'])
                    b.set(C['by'], 2)
                    # Rama flag==0: todos los puntos y 4 colores.
                    b.clear(C['q2'])
                    b.clear(tmp)
                    b.copy(C['q1'], C['q2'], tmp)
                    def rama0():
                        b.clear(C['ax'])
                        b.clear(tmp)
                        b.copy(C['pidx'], C['ax'], tmp)
                        b.clear(C['bx'])
                        b.set(C['bx'], npts)
                        b.clear(C['ay'])
                        b.clear(tmp)
                        b.copy(C['pidx'], C['ay'], tmp)
                        sumar_const(C['ay'], npts * 2 * 32)
                        b.clear(C['by'])
                        b.set(C['by'], 4)
                    b.if_(C['q2'], rama0)
                    # Reutilizacion de arista si flag es 1, 2 o 3.
                    b.clear(C['q3'])
                    b.clear(tmp)
                    b.clear(scr)
                    b.not_(C['q1'], C['q3'], tmp, scr)
                    def reuso():
                        for kflag, (pts_idx, cols_idx) in rep.items():
                            eq_const(C['flag'], kflag, C['q4'])
                            def copiar_rama(pts_idx=pts_idx, cols_idx=cols_idx):
                                for i, src_pt in enumerate(pts_idx):
                                    copiar_campo_parche(2 * i, 2 * src_pt)
                                    copiar_campo_parche(2 * i + 1, 2 * src_pt + 1)
                                base_col_dst = npts * 2
                                base_col_src = npts * 2
                                for j, src_col in enumerate(cols_idx):
                                    for kc_ in range(ncomp):
                                        copiar_campo_parche(
                                            base_col_dst + j * ncomp + kc_,
                                            base_col_src + src_col * ncomp + kc_)
                            b.if_(C['q4'], copiar_rama)
                    b.if_(C['q3'], reuso)
                    # Puntos nuevos: escribir campos x,y secuencialmente.
                    def cuerpo_puntos():
                        leer_coord_pair()
                        escribir_arr_en_ptr(D.parches, 'ax', tx)
                        escribir_arr_en_ptr(D.parches, 'ax', ty)
                        b.sub(C['bx'], 1)
                    b.while_(C['bx'], cuerpo_puntos)
                    # Colores nuevos: ncomp componentes por esquina.
                    def cuerpo_colores():
                        for j in range(ncomp):
                            acumular_campos([(tx, 'ck%d' % j)], bk)
                            bits_add_arr(tx, D.coef_bits['cb%d' % j])
                            escribir_arr_en_ptr(D.parches, 'ay', tx)
                        b.sub(C['by'], 1)
                    b.while_(C['by'], cuerpo_colores)
                    b.add(C['pidx'], D.pstride)
                    b.add(C['nparche'], 1)
                b.if_(C['q7'], decodificar)
            b.if_(C['q0'], paso)
            b.sub(C['cupo'], 1)
        b.while_(C['cupo'], cuerpo_parche)
    return D


def color_en_punto(malla, x, y, **subdivision):
    """Color RGB (0..255) de una `Malla` en el punto de dispositivo (x,y).

    Recorre los triángulos (aplicando subdivisión 6/7 y función si procede) y
    devuelve el color interpolado del primero que contiene el punto, o None
    si ninguno lo cubre.  Es una referencia Python para `evaluar()`; no usa
    el rasterizador de spans ni reglas de borde.
    """
    for tri in malla.triangulos(**subdivision):
        ax, ay = tri.a.x, tri.a.y
        bx, by = tri.b.x, tri.b.y
        cx, cy = tri.c.x, tri.c.y
        det = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
        if det == 0.0:
            continue
        u = ((x - ax) * (cy - ay) - (cx - ax) * (y - ay)) / det
        v = ((bx - ax) * (y - ay) - (x - ax) * (by - ay)) / det
        if u < -1e-9 or v < -1e-9 or u + v > 1.0 + 1e-9:
            continue
        col = [tri.a.color[k] + u * (tri.b.color[k] - tri.a.color[k])
               + v * (tri.c.color[k] - tri.a.color[k])
               for k in range(len(tri.a.color))]
        return rgb_de_componentes(col, malla.espacio)
    return None


def _funcion_malla_callable(funcion):
    """Envuelve una FunctionPDF del lector como callable t -> componentes."""
    if funcion is None:
        return None
    if callable(funcion):
        return funcion
    def llama(t):
        if hasattr(funcion, 'evaluar'):
            vals = funcion.evaluar([float(t)], getattr(funcion, 'presupuesto', None))
        else:
            vals = funcion([float(t)])
        if isinstance(vals, (int, float)):
            vals = (vals,)
        return tuple(float(v) for v in vals)
    return llama


def emitir_malla_runtime_bf(b, M, fuente, tipo=None, *,
                            ctm=(1, 0, 0, 1, 0, 0), espacio='DeviceRGB',
                            decode=None, bits_flag=8, bits_coord=8,
                            bits_comp=8, vertices_por_fila=None,
                            funcion=None, region=None, clip=None,
                            subdivision=None, al_pixel=None,
                            max_triangulos=None, max_parches=None,
                            presupuesto_triangulos=None,
                            presupuesto_parches=None,
                            max_directo=_PIXELES_DIRECTOS,
                            disposicion=None, iniciar=False,
                            con_decodificador=None,
                            max_vertices=None, max_parches_bf=None,
                            **kwargs):
    """Emite BF de un sombreado de malla 4-7 sobre `M` (Marco o color_alfa).

    `fuente` puede ser:
      - bytes del stream de malla ya descomprimido + `tipo` (4/5/6/7): se
        emite primero el **decodificador BF runtime** (`datos` -> cinta,
        bits MSB, flags, Decode, CTM) y después el plan de spans emitido
        dinámicamente y conectado al framebuffer/callback;
      - una `Malla` ya decodificada (no se emite decodificador, sólo plan).
    `M` es un `sombreado.Marco` (fb RGB de 3 celdas o callback `al_pixel`) o
    un `color_alfa.Marco` (fb RGBA de 4 celdas, scissor en el camino uniforme
    con `color_alfa.emitir_pintar_rect`).  `region=(x0,y0,ancho,alto)` y
    `clip=(x0,y0,x1,y1)` limitan el plan en píxeles; `ctm` es la matriz
    sombreado -> píxel de dispositivo (los tipos 4-7 usan la CTM, no /Matrix).

    Presupuesto: `max_triangulos`/`presupuesto_triangulos` y
    `max_parches`/`presupuesto_parches` limitan la decodificación del plan y
    lanzan `LimiteMalla` al superarse; el decodificador BF también acota sus
    bucles con esos cupos.  Devuelve `M` y deja la disposición usada en
    `M.malla_disposicion` (y `M.malla_ncomp`).
    """
    import sombreado as s
    if M is None:
        raise ValueError('emitir_malla_runtime_bf necesita un Marco M')
    es_alfa = _es_marco_color_alfa(M)
    ancho, alto = _dimensiones_marco(M)
    if region is not None:
        x0, y0, rw, rh = [int(v) for v in region]
        clip_uso = (x0, y0, x0 + rw, y0 + rh) if clip is None else tuple(clip)
    elif clip is not None:
        clip_uso = tuple(clip)
    else:
        clip_uso = None
    if clip_uso is not None:
        clip_uso = _normalizar_clip(clip_uso, ancho, alto)
    pres_tri = presupuesto_triangulos
    if pres_tri is None:
        pres_tri = max_triangulos
    pres_par = presupuesto_parches
    if pres_par is None:
        pres_par = max_parches
    func = _funcion_malla_callable(funcion)

    D = disposicion
    malla = None
    if isinstance(fuente, Malla):
        malla = fuente
        if tipo is None:
            tipo = malla.tipo
        if malla.espacio and espacio == 'DeviceRGB':
            espacio = malla.espacio
        if func is None and malla.funcion is not None:
            func = malla.funcion
        datos = None
    else:
        if tipo is None:
            raise ValueError('emitir_malla_runtime_bf necesita tipo para '
                             'un stream de malla')
        datos = bytes(fuente)
        malla = decodificar_malla(
            datos, int(tipo), ctm=ctm, espacio=espacio, decode=decode,
            bits_flag=bits_flag, bits_coord=bits_coord, bits_comp=bits_comp,
            vertices_por_fila=vertices_por_fila, funcion=func,
            subdivision=subdivision,
            max_triangulos=(pres_tri if pres_tri is not None else MAX_TRIANGULOS),
            max_parches=(pres_par if pres_par is not None else MAX_PARCHES))
    tipo = int(tipo)
    ancho_plan, alto_plan = ancho, alto
    # Generar el plan de spans (dinámico) antes de emitir BF para respetar
    # presupuesto y soportar subdivisión Coons/tensor.
    plan = generar_plan(
        malla, ancho_plan, alto_plan, clip=clip_uso, subdivision=subdivision,
        max_triangulos=pres_tri)
    if iniciar:
        if es_alfa:
            import color_alfa as ca
            ca.iniciar_marco(b, M)
        else:
            s.iniciar(b, M)
    if datos is not None:
        if con_decodificador is None:
            con_decodificador = True
        if con_decodificador:
            if D is None:
                vpr = vertices_por_fila
                # Cotas realistas para no inflar la distancia al pasillo.
                ncomp_dec = (1 if func is not None else
                             componentes_de_espacio(espacio))
                cap_v = max_vertices
                if cap_v is None:
                    if tipo in (4, 5):
                        min_vbits = 2 * int(bits_coord) + ncomp_dec * int(bits_comp)
                        max_pos = max(1, (len(datos) * 8) // max(1, min_vbits))
                        cap_v = min(max_pos, 4096)
                    else:
                        cap_v = 1
                cap_p = max_parches_bf
                if cap_p is None:
                    if tipo in (6, 7):
                        min_p = (int(bits_flag) + 8 * int(bits_coord) +
                                 2 * ncomp_dec * int(bits_comp))
                        max_pos = max(1, (len(datos) * 8) // max(1, min_p))
                        cap_p = min(max_pos, 256)
                    else:
                        cap_p = 1
                D = DisposicionMalla(
                    ancho, alto, tipo=tipo, ncomp=ncomp_dec,
                    espacio=espacio, bits_flag=bits_flag,
                    bits_coord=bits_coord, bits_comp=bits_comp,
                    vertices_por_fila=vertices_por_fila,
                    base=_fin_marco(M) + 16, cap_stream=max(1, len(datos)),
                    max_vertices=cap_v if cap_v is not None else 4096,
                    max_parches=cap_p if cap_p is not None else 64,
                    pnpts=(12 if tipo == 6 else 16) if tipo in (6, 7) else None)
            emitir_decodificador_malla_bf(
                b, D, datos, tipo, ctm=ctm, espacio=espacio, decode=decode,
                bits_flag=bits_flag, bits_coord=bits_coord,
                bits_comp=bits_comp, vertices_por_fila=vertices_por_fila,
                funcion=func,
                max_vertices=(max_vertices if max_vertices is not None else
                              D.max_vertices),
                max_parches=(max_parches_bf if max_parches_bf is not None else
                             D.max_parches))
            M.malla_disposicion = D
        else:
            if D is not None:
                M.malla_disposicion = D
    elif D is not None:
        M.malla_disposicion = D
    _emitir_plan_bf_conectado(b, M, plan, al_pixel=al_pixel,
                              max_directo=max_directo)
    return M


def malla_componentes(espacio):
    return _COMPONENTES[normalizar_espacio(espacio)]


def emitir_malla_bf_legacy(b, M, malla, *, clip=None, subdivision=None,
                           al_pixel=None, max_triangulos=None):
    """Alias histórico de `emitir_malla_bf` (plan Fijo de `emitir_bf`)."""
    return emitir_malla_bf(b, M, malla, clip=clip, subdivision=subdivision,
                           al_pixel=al_pixel, max_triangulos=max_triangulos)
