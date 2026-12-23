"""Fuentes embebidas TrueType/OpenType y CFF/Type1C para el lector.

Este módulo es el modelo Python de referencia (sin dependencias externas) de
todo lo necesario para leer fuentes vectoriales incrustadas en un PDF,
rasterizarlas con relleno *nonzero* y servir máscaras de cobertura a la caché
de glifos.  Se apoya en las convenciones de `texto.py` (`Trm`, `Fuente`,
`CacheGlifos`, máscaras de 4 bits empaquetadas en celdas de 64 bits y blit
SWAR) y en la fuente bitmap 8x8 de `fuentes.py`/`glifos.py`, que queda como
sustituto de emergencia y como adaptador de compatibilidad (`proveedor_glifo`).

API pública (resumen)
---------------------
Programas de fuente (bytes del stream ya descomprimido):
  - `FuenteSfnt`: TrueType/OpenType. Tablas `head`, `maxp`, `hhea`, `hmtx`,
    `loca`, `glyf` (contornos simples y compuestos con traslación y
    transformaciones afines; se ignoran las instrucciones de hinting), `cmap`
    (formatos 4 y 12) y, en OpenType `OTTO`, tabla `CFF ` delegada a
    `FuenteCFF`.  También acepta la primera fuente de una colección TTC.
  - `FuenteCFF`: CFF/Type1C suelto o dentro de OpenType. Cabecera, INDEX,
    DICT (Top/Private/FDArray), charset (formatos 0/1/2 y predefinidos),
    Encoding propio (formatos 0/1), Private DICT, subrutinas globales y
    locales, y un intérprete Type 2 con `rmoveto/hmoveto/vmoveto`,
    `rlineto/hlineto/vlineto`, `rrcurveto/hhcurveto/vvcurveto/hvcurveto/
    vhcurveto/rcurveline/rlinecurve`, `callsubr/return/callgsubr`, manejo de
    `hstem*/vstem*/hintmask/cntrmask`, `hflex/flex/hflex1/flex1` y `endchar`.
    Soporta CFF CID-keyed básico (ROS, FDArray, FDSelect 0/3).
  - `cargar_fontfile(datos, subtipo=None)`: detecta por cabecera sfnt (`glyf`
    o `OTTO`+`CFF `) o CFF y devuelve el objeto adecuado. Acepta `bytes`,
    `bytearray`, `memoryview` o un stream con atributo `.datos` (como
    `pdfparse.StreamPDF`). `cargar_programa` es un alias.
  - `FuenteSfnt.contorno_gid(gid)`, `FuenteCFF.contorno_gid(gid)`: contorno
    normalizado como lista de comandos en unidades de glifo (`unidades_em`
    unidades por em; CFF se normaliza al FontMatrix y a 1000/em):
        ('M', x, y)
        ('L', x, y)
        ('Q', cx, cy, x, y)            # cuadrática TrueType
        ('C', x1, y1, x2, y2, x, y)    # cúbica CFF
        ('Z',)
    Los contornos se cachean por gid.  `cmap`: `FuenteSfnt.gid_de_unicode(cp)`
    (formatos 4/12, elección de subtabla Unicode (3,10)/(0,x)/(3,1));
    `TablaCmap` y `parsear_cmap(datos)` están expuestos para pruebas.
    `hmtx`: `avance_gid(gid)` en unidades de fuente.  CFF: `nombre_de_gid`,
    `gid_de_nombre`, `gid_de_cid`, `ancho_gid`, `codificacion_builtin`.

Métricas y fuentes PDF:
  - `MetricasSimples(first_char=0, widths=None, missing_width=0)`: `/Widths`,
    `/FirstChar`, `/MissingWidth`.  `widths=None` significa "no hay /Widths"
    (se usa el avance de la fuente como respaldo en `FuentePDF.ancho`).
  - `MetricasCID(W=None, DW=1000)`: `/W` en sus dos formas (`c [w…]` y
    `c1 c2 w`) y `/DW`; es invocable (`m(cid)`).
  - `MapaCIDaGID.desde(valor)`: `/Identity`, `None`, stream big-endian de
    uint16 (bytes o stream con `.datos`), o lista de enteros.
  - `parsear_differences(lista_o_dict)`: `/Differences [65 /A 66 /box]` (o
    dict código→nombre) → dict `{codigo: nombre}`.
  - `FuentePDF`: envuelve un programa (`programa`) y los datos PDF. Campos y
    métodos: `tipo` ('simple' | 'cid'), `nombre`, `basefont`, `encoding`,
    `diferencias`, `metricas`, `mapa_cid`, `unidades_em`, `decodificar(datos)`,
    `gid_de_codigo(codigo)`, `gid_de_cid(cid)`, `ancho(codigo)`,
    `contorno_gid(gid)`, `contorno_codigo(codigo)`, `rasterizar(codigo, ...)`,
    `rasterizar_gid(gid, ...)`, `proveedor_glifo(codigo)` (bitmap 8x8 de
    compatibilidad con `texto.Fuente`), `glifo(codigo)`,
    `como_fuente_texto()` (devuelve `self`, que es duck-compatible con
    `texto.Fuente`: `tipo`, `primeros`, `widths`, `missing_width`, `dw`,
    `anchos_cid`, `tamano_bytes`, `ancho`, `decodificar`).
  - `construir_fuente_simple(...)`, `construir_fuente_cid(...)`: atajos.
  - `cargar_fuente_pdf(resolver, obj_fuente)`: extrae directamente una fuente
    de un PDF usando un resolvedor con la interfaz de `pdfparse.ResolvedorRecursos`
    (`resolver`, `diccionario`, `datos_stream`): resuelve `/FontDescriptor`,
    `/FontFile2`/`/FontFile3`, `/DescendantFonts`, `/Widths`, `/W`, `/DW`,
    `/CIDToGIDMap`, `/Encoding` y `/Differences`.  No importa `pdfparse`.

Rasterizado y caché:
  - `Contorno = lista de comandos`; `transformar_contorno(contorno, a,b,c,d,e,f)`
    con la convención de `texto.py`: `x' = a*x + c*y + e`,
    `y' = b*x + d*y + f`.  `contorno_a_poligonos(contorno, tolerancia)` y
    `bbox_contorno(contorno)`.
  - `Mascara`: `ancho`, `alto`, `izquierda`, `arriba` (esquina superior
    izquierda de la máscara respecto al origen entero del glifo, en píxeles
    de dispositivo con Y hacia abajo; `arriba` es negativo por encima de la
    línea base), `datos` (un byte por píxel: 0..255 en `'gris'`, 0..15 en
    `'4bits'`, 0/255 en `'binario'`), `modo`.  Métodos: `cobertura(x,y)`,
    `filas()`, `a_spans(umbral=0)` (runs de cobertura igual), `empaquetar_nibbles`,
    `empaquetar_bits`, `celdas_64(empaquetado='nibbles'|'bits', palabras_por_fila=None)`.
    `celdas_64('nibbles')` es exactamente el layout uint64 de
    `texto.empaquetar_nibbles`/SOTA §4.5: 16 píxeles por celda, el nibble i
    en los bits 4*i (fila 0 arriba), fila mayor → palabras consecutivas.
  - `rasterizar_contorno(contorno, unidades_em=1000, ppem=16, ppem_y=None,
    subx=0, suby=0, modo='gris', aa=True, muestras=4, tolerancia=0.2,
    matriz=None, limite=4096)`: transforma a píxeles (`u = subx + x*ppem_x/em`,
    `v = suby - y*ppem_y/em`; o `matriz=(A,B,C,D,E,F)` de dispositivo, Y
    abajo), aplana las curvas y rellena con regla nonzero.  Con `aa=True` usa
    `muestras` subfilas por píxel y cobertura horizontal analítica (por
    defecto 4×4 → 16 niveles); con `aa=False` muestrea centros de píxel
    (bitmap).  `modo='binario'` con `aa=True` umbraliza la cobertura a 0.5.
    Soporta anisotropía (`ppem_y`) y rotación/cizalla vía `matriz`.
  - `CacheGlifos(ranuras=256, modo='gris', aa=True, muestras=4, maximo=64)`:
    clave cuantizada `(fuente, gid, ppem_cuantizado, subx_cuantizado,
    suby_cuantizado)` con ppem a 1/16 px y subpíxel a 1/4 px
    (`CacheGlifos.clave` / `cuantizar`); hash directo a `ranuras` entradas;
    guarda `Mascara` completas hasta `maximo x maximo` (64×64 por defecto) y
    si no cabe la *devuelve sin guardar* (nunca omite un glifo).  `obtener`,
    `clave`, `cuantizar`, `limpiar`, `estado`, `aciertos`, `fallos`,
    `grandes`.
  - `pintar_mascara(buf, ancho, alto, mascara, x0, y0, rgb)`: mezcla de
    referencia sobre un `bytearray(w*h*3)`; `pintar_codigo(fuente, buf, w, h,
    codigo, x_pen, y_pen, ppem, rgb, cache=None, subx=0, suby=0)`: uso
    completo codificando glifo → máscara → blit.

Interfaz para el emisor BF:
  - `EmisorMascaraBF` (constantes `BF_RANURAS_CACHE=256`, `BF_MAX_GLIFO=64`,
    `BF_PIXELES_POR_CELDA=16`, `BF_CELDAS_POR_RANURA=256`): `clave_bf(...)`
    devuelve la clave entera compacta `(id_fuente, gid, ppem16, qx, qy)`;
    `preparar(fuente, gid, ppem, subx, suby)` rasteriza con el modelo Python
    en los parámetros ya cuantizados y devuelve un diccionario con metadatos y
    `celdas` (uint64) listas para la cinta; `escribir(b, base, mascara)` y
    `escribir_mascara_bf(b, base, mascara, empaquetado=None)` llaman a
    `b.set(base+i, palabra)` con `bfasm.BF`; `DISENO_BF` documenta el
    contrato y la bajada completa a BF.
  - `Mascara.a_spans` y `celdas_64` son el oráculo exacto contra el que se
    valida el blit BF (mismo idioma SWAR/haszero que `texto.py`).

Conexión con `texto.py`:
  1. `FuentePDF` puede usarse directamente como `texto.Fuente` (mismos
     atributos y métodos) o vía `como_fuente_texto()`; `proveedor_glifo`
     devuelve las 8 filas 8x8 del glifo incrustado rasterizado a 8 px para el
     camino bitmap existente.
  2. Para el camino escalable, en `EstadoTexto.pintar(estado, fuente, codigo,
     trm, color)` se usa el glifo con `font = fuente` (si es `FuentePDF`);
     `trm` de `texto.py` lleva celdas de glifo 8x8 a dispositivo, mientras que
     el contorno de `FuentePDF` está en `unidades_em` por em.  La matriz por
     em es la de `Tfs*Th, 0, 0, Tfs, 0, Trise` × `Tm` × `CTM` × `S` (con
     `S` la de página a píxeles y eje Y invertido que usa `texto.py`): sus
     columnas dan `ppem_x = hypot(a,b)`, `ppem_y = hypot(c,d)` (en em/
     píxel) y el origen de pluma `(e,f)`; sus partes fraccionarias son
     `subx`, `suby`.  Para texto horizontal alineado se pasa
     `ppem = ppem_x` y `rasterizar_contorno`; para rotaciones/cizallas
     se puede construir la `matriz` de dispositivo completa.
  3. `CacheGlifos` de este módulo reemplaza/expande el de `texto.py` con la
     misma idea de ranuras hash, cuantización 1/16 y 1/4, y máscara 4 bits
     empaquetada; `texto.haszero_nibble`/`runs_nibbles_no_nulos` se aplican
     directamente sobre las palabras de `Mascara.empaquetar_nibbles()`.
  4. El blit de `Mascara` en el framebuffer de la arena (celdas RGB con
     guarda) usa el esquema de `texto.md` §4.6 y `PintorGlifoBF`.

Límites deliberados (documentados también en el docstring de cada clase):
  - Sin hinting TrueType (`fpgm/prep/cvt`) ni CFF: se ignoran las
    instrucciones; MuPDF en antialias tampoco aplica hinting.
  - TrueType compuesto: se soportan traslación XY y transformaciones
    F2Dot14 (escala, escala XY, matriz 2×2); los compuestos con
    *point matching* (`ARGS_ARE_XY_VALUES` a 0) no se alinean (se toman
    desplazamiento 0); sin ciclos (límite de profundidad 8).
  - `cmap`: solo formatos 4 y 12 (básicos); no se leen formatos 0/2/6/13/14,
    ni `post`, `kern`, `GSUB/GPOS` (PDF no hace kerning automático).
  - CFF: CFF2, charstrings con operadores aritméticos raros, `seac` de
    `endchar` y `FontMatrix` por FD en CFF CID-keyed no se aplican (se usa la
    matriz del Top DICT); el charset predefinido Expert/ExpertSubset cae a
    una identidad aproximada.  Type 2 sin hinting real (solo se cuentan y
    saltan las máscaras de hints).
  - Fuentes simples: codificación base WinAnsi/Standard/MacRoman y
    `/Differences` por nombre o gid; TrueType simple usa `cmap` Unicode y CFF
    simple usa nombres del charset o su Encoding propio.  No se interpretan
    CMaps embebidos ni predefinidos CJK: solo Identity-H/V (2 bytes = CID).
    No hay kerning, glifos verticales (`W2/DW2`) ni Type1 clásico/Type3.
  - Rasterizado: sin subpíxel RGB/LCD; cobertura gris 8 bits, 4 bits o
    binaria; rotaciones soportadas por `matriz` pero fuera de la caché.
  - `pintar_mascara`/`pintar_codigo` son el modelo de referencia Python, no
    emiten BF; la emisión BF real del rasterizador de contornos queda descrita
    en `DISENO_BF` y tiene el contrato de datos ya implementado aquí.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field


# ---------------------------------------------------------------------------
# Errores y utilidades binarias
# ---------------------------------------------------------------------------

class ErrorFuente(ValueError):
    """Error de formato en una fuente embebida o en sus datos PDF."""


def _u8(d, o):
    if o < 0 or o >= len(d):
        raise ErrorFuente('lectura fuera de rango (u8 @%d)' % o)
    return d[o]


def _s8(d, o):
    v = _u8(d, o)
    return v - 256 if v >= 128 else v


def _u16(d, o):
    if o < 0 or o + 2 > len(d):
        raise ErrorFuente('lectura fuera de rango (u16 @%d)' % o)
    return (d[o] << 8) | d[o + 1]


def _s16(d, o):
    v = _u16(d, o)
    return v - 65536 if v >= 32768 else v


def _u32(d, o):
    if o < 0 or o + 4 > len(d):
        raise ErrorFuente('lectura fuera de rango (u32 @%d)' % o)
    return (d[o] << 24) | (d[o + 1] << 16) | (d[o + 2] << 8) | d[o + 3]


def _s32(d, o):
    v = _u32(d, o)
    return v - 0x100000000 if v >= 0x80000000 else v


def _f2dot14(d, o):
    return _s16(d, o) / 16384.0


def _numero(v):
    """Convierte valores integrales en `int` y deja los fraccionarios en float."""
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    v = float(v)
    return int(v) if v.is_integer() else v


# ---------------------------------------------------------------------------
# Contornos normalizados: ('M',x,y) ('L',x,y) ('Q',cx,cy,x,y)
# ('C',x1,y1,x2,y2,x,y) ('Z',)
# ---------------------------------------------------------------------------

def transformar_contorno(contorno, a, b, c, d, e, f):
    """Aplica la afinidad `x' = a*x + c*y + e`, `y' = b*x + d*y + f`."""
    salida = []
    for cmd in contorno:
        op = cmd[0]
        if op == 'M' or op == 'L':
            x, y = cmd[1], cmd[2]
            salida.append((op, a * x + c * y + e, b * x + d * y + f))
        elif op == 'Q':
            cx, cy, x, y = cmd[1:]
            salida.append(('Q',
                           a * cx + c * cy + e, b * cx + d * cy + f,
                           a * x + c * y + e, b * x + d * y + f))
        elif op == 'C':
            x1, y1, x2, y2, x, y = cmd[1:]
            salida.append(('C',
                           a * x1 + c * y1 + e, b * x1 + d * y1 + f,
                           a * x2 + c * y2 + e, b * x2 + d * y2 + f,
                           a * x + c * y + e, b * x + d * y + f))
        elif op == 'Z':
            salida.append(('Z',))
        else:
            raise ErrorFuente('comando de contorno desconocido: %r' % (op,))
    return salida


def bbox_contorno(contorno):
    """Caja `(xmin, ymin, xmax, ymax)` de todos los puntos (o `None`)."""
    xs = []
    ys = []
    for cmd in contorno:
        op = cmd[0]
        if op in ('M', 'L'):
            xs.append(cmd[1]); ys.append(cmd[2])
        elif op == 'Q':
            xs.extend((cmd[1], cmd[3])); ys.extend((cmd[2], cmd[4]))
        elif op == 'C':
            xs.extend((cmd[1], cmd[3], cmd[5]))
            ys.extend((cmd[2], cmd[4], cmd[6]))
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _dist_punto_segmento(px, py, x0, y0, x1, y1):
    dx = x1 - x0
    dy = y1 - y0
    if dx == 0.0 and dy == 0.0:
        return math.hypot(px - x0, py - y0)
    t = ((px - x0) * dx + (py - y0) * dy) / (dx * dx + dy * dy)
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    qx = x0 + t * dx
    qy = y0 + t * dy
    return math.hypot(px - qx, py - qy)


def _aplanar_cuadratica(puntos, x0, y0, cx, cy, x1, y1, tol, prof):
    if prof <= 0 or _dist_punto_segmento(cx, cy, x0, y0, x1, y1) <= tol:
        puntos.append((x1, y1))
        return
    mx = (x0 + cx) * 0.5
    my = (y0 + cy) * 0.5
    nx = (cx + x1) * 0.5
    ny = (cy + y1) * 0.5
    qx = (mx + nx) * 0.5
    qy = (my + ny) * 0.5
    _aplanar_cuadratica(puntos, x0, y0, mx, my, qx, qy, tol, prof - 1)
    _aplanar_cuadratica(puntos, qx, qy, nx, ny, x1, y1, tol, prof - 1)


def _aplanar_cubica(puntos, x0, y0, x1, y1, x2, y2, x3, y3, tol, prof):
    if prof <= 0:
        puntos.append((x3, y3))
        return
    if (_dist_punto_segmento(x1, y1, x0, y0, x3, y3) <= tol and
            _dist_punto_segmento(x2, y2, x0, y0, x3, y3) <= tol):
        puntos.append((x3, y3))
        return
    ax = (x0 + x1) * 0.5; ay = (y0 + y1) * 0.5
    bx = (x1 + x2) * 0.5; by = (y1 + y2) * 0.5
    cx = (x2 + x3) * 0.5; cy = (y2 + y3) * 0.5
    dx = (ax + bx) * 0.5; dy = (ay + by) * 0.5
    ex = (bx + cx) * 0.5; ey = (by + cy) * 0.5
    fx = (dx + ex) * 0.5; fy = (dy + ey) * 0.5
    _aplanar_cubica(puntos, x0, y0, ax, ay, dx, dy, fx, fy, tol, prof - 1)
    _aplanar_cubica(puntos, fx, fy, ex, ey, cx, cy, x3, y3, tol, prof - 1)


def contorno_a_poligonos(contorno, tolerancia=0.2):
    """Aplana un contorno a una lista de polígonos cerrados de puntos `(x,y)`.

    Las curvas cuadráticas/cúbicas se subdividen hasta que sus puntos de
    control están a `tolerancia` o menos del segmento; `tolerancia` se mide en
    las mismas unidades que los puntos del contorno (normalmente píxeles si el
    contorno ya está transformado).  Cada `M` cierra el polígono anterior; los
    `Z` cierran el actual.  Devuelve listas sin duplicar el punto de cierre.
    """
    tol = max(float(tolerancia), 1e-5)
    poligonos = []
    actual = None
    x = y = 0.0
    sx = sy = 0.0

    def cerrar():
        nonlocal actual
        if actual is not None and len(actual) >= 2:
            if (abs(actual[0][0] - actual[-1][0]) < 1e-12 and
                    abs(actual[0][1] - actual[-1][1]) < 1e-12):
                actual.pop()
            if len(actual) >= 2:
                poligonos.append(actual)
        actual = None

    for cmd in contorno:
        op = cmd[0]
        if op == 'M':
            cerrar()
            x, y = float(cmd[1]), float(cmd[2])
            sx, sy = x, y
            actual = [(x, y)]
        elif op == 'L':
            nx, ny = float(cmd[1]), float(cmd[2])
            if actual is None:
                actual = [(x, y)]
            actual.append((nx, ny))
            x, y = nx, ny
        elif op == 'Q':
            cx, cy, nx, ny = (float(cmd[1]), float(cmd[2]),
                              float(cmd[3]), float(cmd[4]))
            if actual is None:
                actual = [(x, y)]
            _aplanar_cuadratica(actual, x, y, cx, cy, nx, ny, tol, 10)
            x, y = nx, ny
        elif op == 'C':
            x1, y1, x2, y2, nx, ny = (float(cmd[1]), float(cmd[2]),
                                      float(cmd[3]), float(cmd[4]),
                                      float(cmd[5]), float(cmd[6]))
            if actual is None:
                actual = [(x, y)]
            _aplanar_cubica(actual, x, y, x1, y1, x2, y2, nx, ny, tol, 10)
            x, y = nx, ny
        elif op == 'Z':
            cerrar()
            x, y = sx, sy
        else:
            raise ErrorFuente('comando de contorno desconocido: %r' % (op,))
    cerrar()
    return poligonos


# ---------------------------------------------------------------------------
# cmap sfnt (formatos 4 y 12)
# ---------------------------------------------------------------------------

class TablaCmap:
    """Subtabla `cmap` elegida de un sfnt; `gid(cp)` devuelve 0 si no hay."""

    def __init__(self):
        self.formato = 0
        self._grupos = None       # formato 12: [(inicio, fin, gid_inicio)]
        self._fin = []            # formato 4
        self._inicio = []
        self._delta = []
        self._rango = []
        self._datos = b''
        self._pos_rango = 0

    @classmethod
    def vacia(cls):
        return cls()

    def gid(self, cp):
        cp = int(cp)
        if self.formato == 12:
            for inicio, fin, gid0 in self._grupos:
                if inicio <= cp <= fin:
                    return gid0 + (cp - inicio)
            return 0
        if self.formato == 4:
            if cp < 0 or cp > 0xFFFF:
                return 0
            for i, fin in enumerate(self._fin):
                if cp > fin:
                    continue
                if cp < self._inicio[i]:
                    return 0
                if self._rango[i] == 0:
                    return (cp + self._delta[i]) & 0xFFFF
                # La dirección del glyphIdArray se calcula desde la posición
                # de idRangeOffset[i], como dice la spec.
                pos = (self._pos_rango + 2 * i + self._rango[i] +
                       2 * (cp - self._inicio[i]))
                if pos < 0 or pos + 2 > len(self._datos):
                    return 0
                g = (self._datos[pos] << 8) | self._datos[pos + 1]
                if g == 0:
                    return 0
                return (g + self._delta[i]) & 0xFFFF
        return 0


def _parsear_cmap_formato4(d, o):
    t = TablaCmap()
    t.formato = 4
    length = _u16(d, o + 2)
    seg_x2 = _u16(d, o + 6)
    seg = seg_x2 // 2
    if seg <= 0:
        t._fin = []; t._inicio = []; t._delta = []; t._rango = []
        t._datos = b''; t._pos_rango = 0
        return t
    fin_o = o + 14
    inicio_o = fin_o + 2 * seg + 2
    delta_o = inicio_o + 2 * seg
    rango_o = delta_o + 2 * seg
    if rango_o + 2 * seg > len(d):
        raise ErrorFuente('cmap formato 4 truncado')
    t._fin = [_u16(d, fin_o + 2 * i) for i in range(seg)]
    t._inicio = [_u16(d, inicio_o + 2 * i) for i in range(seg)]
    t._delta = [_s16(d, delta_o + 2 * i) for i in range(seg)]
    t._rango = [_u16(d, rango_o + 2 * i) for i in range(seg)]
    # `_pos_rango` es relativo al inicio de los datos de la subtabla, y los
    # `idRangeOffset` son relativos a la posición de su propia entrada; para
    # usar la fórmula directamente guardamos el desplazamiento de la tabla
    # dentro de `t._datos` y ajustamos la posición base.
    t._pos_rango = rango_o
    t._datos = d
    return t


def _parsear_cmap_formato12(d, o):
    t = TablaCmap()
    t.formato = 12
    ngrupos = _u32(d, o + 12)
    grupos = []
    p = o + 16
    if p + ngrupos * 12 > len(d):
        raise ErrorFuente('cmap formato 12 truncado')
    for _ in range(ngrupos):
        inicio = _u32(d, p)
        fin = _u32(d, p + 4)
        gid0 = _u32(d, p + 8)
        grupos.append((inicio, fin, gid0))
        p += 12
    t._grupos = grupos
    return t


def parsear_cmap(datos):
    """Lee una tabla `cmap` sfnt y elige la mejor subtabla (12 antes que 4)."""
    d = bytes(datos)
    if len(d) < 4:
        raise ErrorFuente('tabla cmap demasiado corta')
    ntablas = _u16(d, 2)
    candidatas = []  # (puntuacion, offset, formato)
    for i in range(ntablas):
        p = 4 + 8 * i
        if p + 8 > len(d):
            break
        plat = _u16(d, p)
        enc = _u16(d, p + 2)
        off = _u32(d, p + 4)
        if off + 2 > len(d):
            continue
        fmt = _u16(d, off)
        if fmt == 12:
            score = 40
            if plat in (0, 3):
                score += 10
            if plat == 3 and enc == 10:
                score += 5
            if plat == 0 and enc in (4, 6):
                score += 4
            candidatas.append((score, off, 12))
        elif fmt == 4:
            score = 20
            if plat == 3 and enc == 1:
                score += 6
            elif plat == 0:
                score += 4
            elif plat == 3:
                score += 2
            candidatas.append((score, off, 4))
    if not candidatas:
        return TablaCmap.vacia()
    candidatas.sort(key=lambda x: (-x[0], x[1]))
    _, off, fmt = candidatas[0]
    if fmt == 12:
        return _parsear_cmap_formato12(d, off)
    return _parsear_cmap_formato4(d, off)


# ---------------------------------------------------------------------------
# TrueType / OpenType sfnt
# ---------------------------------------------------------------------------

def _contorno_desde_puntos_tt(puntos):
    """Convierte un contorno TrueType `[(x,y,on_curve), ...]` en comandos."""
    if not puntos:
        return []
    n = len(puntos)
    idx = None
    for i, (_, _, on) in enumerate(puntos):
        if on:
            idx = i
            break
    comandos = []
    if idx is None:
        # Todos off-curve: el punto de arranque es el punto medio entre el
        # último y el primero; los puntos originales son controles en orden.
        x0 = (puntos[-1][0] + puntos[0][0]) * 0.5
        y0 = (puntos[-1][1] + puntos[0][1]) * 0.5
        secuencia = list(puntos)
    else:
        x0, y0 = puntos[idx][0], puntos[idx][1]
        secuencia = list(puntos[idx + 1:]) + list(puntos[:idx])
    comandos.append(('M', x0, y0))
    control = None
    for (px, py, on) in secuencia:
        if on:
            if control is not None:
                comandos.append(('Q', control[0], control[1], px, py))
                control = None
            else:
                comandos.append(('L', px, py))
        else:
            if control is not None:
                mx = (control[0] + px) * 0.5
                my = (control[1] + py) * 0.5
                comandos.append(('Q', control[0], control[1], mx, my))
            control = (px, py)
    if control is not None:
        comandos.append(('Q', control[0], control[1], x0, y0))
    comandos.append(('Z',))
    return comandos


class FuenteSfnt:
    """Fuente TrueType (`glyf`) u OpenType (`glyf` o `CFF `).

    Se construye con `FuenteSfnt(datos)` o `FuenteSfnt.desde_bytes(datos)`.
    Las tablas se guardan en `self.tablas` (dict `bytes4 -> bytes`).  Si el
    fichero es una colección `ttcf`, se usa la primera fuente.
    """

    def __init__(self, datos, identidad=None):
        if not isinstance(datos, (bytes, bytearray, memoryview)):
            if hasattr(datos, 'datos'):
                datos = datos.datos
            else:
                raise ErrorFuente('se esperaban bytes de sfnt')
        self.datos = bytes(datos)
        self.identidad = identidad if identidad is not None else id(self)
        d = self.datos
        if len(d) < 12:
            raise ErrorFuente('fichero sfnt demasiado corto')
        base = 0
        if d[:4] == b'ttcf':
            if len(d) < 16:
                raise ErrorFuente('cabecera TTC truncada')
            nfuentes = _u32(d, 8)
            if nfuentes < 1:
                raise ErrorFuente('TTC sin fuentes')
            base = _u32(d, 12)
            if base + 12 > len(d):
                raise ErrorFuente('TTC con offset de fuente inválido')
        self.version_sfnt = d[base:base + 4]
        ntablas = _u16(d, base + 4)
        if ntablas <= 0 or ntablas > 4096:
            raise ErrorFuente('número de tablas sfnt inválido')
        self.tablas = {}
        p = base + 12
        for i in range(ntablas):
            if p + 16 > len(d):
                raise ErrorFuente('directorio sfnt truncado')
            tag = d[p:p + 4]
            off = _u32(d, p + 8)
            largo = _u32(d, p + 12)
            if off > len(d) or largo > len(d) - off:
                # Tabla fuera del fichero: se ignora, pero no se rompe.
                p += 16
                continue
            self.tablas[tag] = d[off:off + largo]
            p += 16

        self._contornos = {}
        self._cmap = None
        self._hmtx = None
        self._cff = None
        self.es_cff = b'CFF ' in self.tablas and b'glyf' not in self.tablas

        head = self.tablas.get(b'head')
        if head is not None and len(head) >= 52:
            self.unidades_em = _u16(head, 18) or 1000
            self._loca_formato = _s16(head, 50)
            self.bbox = (_s16(head, 36), _s16(head, 38),
                         _s16(head, 40), _s16(head, 42))
        else:
            self.unidades_em = 1000
            self._loca_formato = 1
            self.bbox = None

        maxp = self.tablas.get(b'maxp')
        self.num_glifos = _u16(maxp, 4) if maxp is not None and len(maxp) >= 6 else 0
        hhea = self.tablas.get(b'hhea')
        self._num_hmetrics = _u16(hhea, 34) if hhea is not None and len(hhea) >= 36 else 0

        self._loca = None
        glyf = self.tablas.get(b'glyf')
        loca = self.tablas.get(b'loca')
        if glyf is not None and loca is not None and not self.es_cff:
            self._cargar_loca(loca)

        if self.es_cff:
            self._cff = FuenteCFF(self.tablas[b'CFF '], identidad=self.identidad)
            if not self.num_glifos:
                self.num_glifos = self._cff.num_glifos

    @classmethod
    def desde_bytes(cls, datos, identidad=None):
        return cls(datos, identidad=identidad)

    def _cargar_loca(self, loca):
        if not self.num_glifos:
            paso = 4 if self._loca_formato else 2
            self.num_glifos = max(0, len(loca) // paso - 1)
        n = self.num_glifos + 1
        if self._loca_formato == 0:
            if len(loca) < 2 * n:
                n = len(loca) // 2
                self.num_glifos = max(0, n - 1)
            self._loca = [_u16(loca, 2 * i) * 2 for i in range(min(n, len(loca) // 2))]
        else:
            if len(loca) < 4 * n:
                n = len(loca) // 4
                self.num_glifos = max(0, n - 1)
            self._loca = [_u32(loca, 4 * i) for i in range(min(n, len(loca) // 4))]

    # -- cmap / métricas ---------------------------------------------------
    def _tabla_cmap(self):
        if self._cmap is None:
            cm = self.tablas.get(b'cmap')
            if cm is None:
                self._cmap = TablaCmap.vacia()
            else:
                try:
                    self._cmap = parsear_cmap(cm)
                except ErrorFuente:
                    self._cmap = TablaCmap.vacia()
        return self._cmap

    def gid_de_unicode(self, cp):
        """Glyph id del punto de código Unicode `cp` según `cmap` (0 si no hay)."""
        return self._tabla_cmap().gid(cp)

    def gid_de_codigo(self, cp):
        """Alias de `gid_de_unicode` (TrueType simple mapea por Unicode)."""
        return self.gid_de_unicode(cp)

    def _cargar_hmtx(self):
        if self._hmtx is not None:
            return self._hmtx
        hmtx = self.tablas.get(b'hmtx')
        n = self.num_glifos
        if hmtx is None or n <= 0:
            self._hmtx = []
            return self._hmtx
        nh = min(self._num_hmetrics or n, len(hmtx) // 4)
        anchos = []
        ultimo = 0
        for gid in range(n):
            if gid < nh:
                ultimo = _u16(hmtx, 4 * gid)
            anchos.append(ultimo)
        self._hmtx = anchos
        return self._hmtx

    def avance_gid(self, gid):
        """Avance horizontal de `hmtx` en unidades de fuente (0 si no hay).

        Respeta `USE_MY_METRICS` (flag 0x0200) de glifos compuestos: si algún
        componente lo lleva, el avance del compuesto es el de ese componente
        (recursivo), como pide la especificación para métricas consistentes
        con las fantasma del componente.
        """
        gid = int(gid)
        especial = self._avance_use_my_metrics(gid, 0)
        if especial is not None:
            return especial
        anchos = self._cargar_hmtx()
        if 0 <= gid < len(anchos):
            return anchos[gid]
        if self._cff is not None:
            try:
                return self._cff.ancho_gid(gid)
            except Exception:
                return 0
        return 0

    def _avance_directo(self, gid):
        anchos = self._cargar_hmtx()
        if 0 <= gid < len(anchos):
            return anchos[gid]
        return 0

    def _avance_use_my_metrics(self, gid, profundidad):
        """Avance del componente marcado con USE_MY_METRICS, o None."""
        if profundidad > 8 or self._loca is None or gid < 0 or gid + 1 >= len(self._loca):
            return None
        glyf = self.tablas.get(b'glyf')
        if glyf is None:
            return None
        ini = self._loca[gid]
        fin = self._loca[gid + 1]
        if fin <= ini or ini < 0 or ini >= len(glyf):
            return None
        d = glyf[ini:min(fin, len(glyf))]
        if len(d) < 10 or _s16(d, 0) >= 0:
            return None
        p = 10
        while p + 4 <= len(d):
            flags = _u16(d, p)
            comp_gid = _u16(d, p + 2)
            p += 4
            if flags & 0x0001:
                p += 4
            else:
                p += 2
            if flags & 0x0008:
                p += 2
            elif flags & 0x0040:
                p += 4
            elif flags & 0x0080:
                p += 8
            if flags & 0x0200:  # USE_MY_METRICS
                sub = self._avance_use_my_metrics(comp_gid, profundidad + 1)
                return sub if sub is not None else self._avance_directo(comp_gid)
            if not (flags & 0x0020):
                break
        return None

    # -- contornos ---------------------------------------------------------
    def contorno_gid(self, gid):
        """Contorno normalizado del glifo `gid` (lista de comandos)."""
        gid = int(gid)
        if gid in self._contornos:
            return self._contornos[gid]
        if gid < 0 or (self.num_glifos and gid >= self.num_glifos):
            self._contornos[gid] = []
            return []
        if self._cff is not None:
            cont = self._cff.contorno_gid(gid)
            if self.unidades_em != 1000:
                s = self.unidades_em / 1000.0
                cont = transformar_contorno(cont, s, 0.0, 0.0, s, 0.0, 0.0)
        elif self._loca is not None:
            cont = self._glifo_glyf(gid, 0, frozenset())
        else:
            cont = []
        self._contornos[gid] = cont
        return cont

    def outline(self, gid):
        return self.contorno_gid(gid)

    def _glifo_glyf(self, gid, profundidad, visitados):
        if profundidad > 8 or gid in visitados:
            return []
        if self._loca is None or gid < 0 or gid + 1 >= len(self._loca):
            return []
        glyf = self.tablas.get(b'glyf')
        if glyf is None:
            return []
        ini = self._loca[gid]
        fin = self._loca[gid + 1]
        if fin <= ini or ini < 0 or ini >= len(glyf):
            return []
        fin = min(fin, len(glyf))
        d = glyf[ini:fin]
        if len(d) < 10:
            return []
        ncont = _s16(d, 0)
        if ncont == 0:
            return []
        if ncont > 0:
            return self._glyf_simple(d, ncont)
        return self._glyf_compuesto(d, gid, profundidad, visitados)

    def _glyf_simple_contornos(self, d, ncont):
        """Puntos `(x, y, on_curve)` por contorno de un glifo simple."""
        if 10 + 2 * ncont + 2 > len(d):
            raise ErrorFuente('glifo simple truncado (endPts)')
        fin_pts = [_u16(d, 10 + 2 * i) for i in range(ncont)]
        npts = fin_pts[-1] + 1 if fin_pts else 0
        if npts <= 0 or npts > 1_000_000:
            raise ErrorFuente('glifo simple con número de puntos inválido')
        p = 10 + 2 * ncont
        instr = _u16(d, p)
        p += 2 + instr
        if p > len(d):
            raise ErrorFuente('glifo simple truncado (instrucciones)')
        flags = []
        while len(flags) < npts:
            if p >= len(d):
                raise ErrorFuente('glifo simple truncado (flags)')
            f = d[p]; p += 1
            flags.append(f)
            if f & 0x08:  # REPEAT
                if p >= len(d):
                    raise ErrorFuente('glifo simple truncado (repetición)')
                rep = d[p]; p += 1
                if len(flags) + rep > npts:
                    rep = npts - len(flags)
                flags.extend([f] * rep)
        xs = []
        x = 0
        for f in flags:
            if f & 0x02:  # X_SHORT_VECTOR
                if p >= len(d):
                    raise ErrorFuente('glifo simple truncado (x corta)')
                dx = d[p]; p += 1
                if not (f & 0x10):
                    dx = -dx
            elif f & 0x10:  # X_IS_SAME_OR_POSITIVE_X_SHORT_VECTOR
                dx = 0
            else:
                if p + 2 > len(d):
                    raise ErrorFuente('glifo simple truncado (x larga)')
                dx = _s16(d, p); p += 2
            x += dx
            xs.append(x)
        ys = []
        y = 0
        for f in flags:
            if f & 0x04:  # Y_SHORT_VECTOR
                if p >= len(d):
                    raise ErrorFuente('glifo simple truncado (y corta)')
                dy = d[p]; p += 1
                if not (f & 0x20):
                    dy = -dy
            elif f & 0x20:  # Y_IS_SAME_OR_POSITIVE_Y_SHORT_VECTOR
                dy = 0
            else:
                if p + 2 > len(d):
                    raise ErrorFuente('glifo simple truncado (y larga)')
                dy = _s16(d, p); p += 2
            y += dy
            ys.append(y)
        contornos = []
        inicio = 0
        for fin in fin_pts:
            if fin < inicio or fin >= npts:
                inicio = fin + 1
                continue
            contornos.append([(xs[i], ys[i], bool(flags[i] & 0x01))
                              for i in range(inicio, fin + 1)])
            inicio = fin + 1
        return contornos

    def _glyf_simple(self, d, ncont):
        comandos = []
        for puntos in self._glyf_simple_contornos(d, ncont):
            comandos.extend(_contorno_desde_puntos_tt(puntos))
        return comandos

    def _puntos_glyf(self, gid, profundidad=0, visitados=frozenset()):
        """Contornos como listas de puntos `(x, y, on_curve)` sin normalizar.

        Es la representación común para simples y compuestos: el compuesto
        necesita los puntos reales de los componentes ya colocados para
        resolver `ARGS_ARE_XY_VALUES == 0` (*point matching*): el componente
        se traslada para que su punto ``a2`` coincida con el punto ``a1``
        del conjunto de componentes previos.  Los índices de punto incluyen
        los puntos reales en orden de contorno (no los fantasma).
        """
        if profundidad > 8 or gid in visitados:
            return []
        if self._loca is None or gid < 0 or gid + 1 >= len(self._loca):
            return []
        glyf = self.tablas.get(b'glyf')
        if glyf is None:
            return []
        ini = self._loca[gid]
        fin = self._loca[gid + 1]
        if fin <= ini or ini < 0 or ini >= len(glyf):
            return []
        fin = min(fin, len(glyf))
        d = glyf[ini:fin]
        if len(d) < 10:
            return []
        ncont = _s16(d, 0)
        if ncont == 0:
            return []
        if ncont > 0:
            return self._glyf_simple_contornos(d, ncont)
        return self._glyf_compuestos_puntos(d, gid, profundidad, visitados)

    def _glyf_compuestos_puntos(self, d, gid, profundidad, visitados):
        """Compuesto con traslación XY, F2Dot14 y *point matching* básico.

        Flags atendidos: ARG_1_AND_2_ARE_WORDS, ARGS_ARE_XY_VALUES,
        ROUND_XY_TO_GRID (sin hinting: no redondea), WE_HAVE_A_SCALE,
        WE_HAVE_AN_X_AND_Y_SCALE, WE_HAVE_A_TWO_BY_TWO, MORE_COMPONENTS,
        WE_HAVE_INSTRUCTIONS (se saltan las instrucciones finales),
        SCALED_COMPONENT_OFFSET/UNSCALED_COMPONENT_OFFSET.  Para point
        matching los índices se refieren a los puntos reales de los
        componentes ya acumulados y del componente actual; si están fuera de
        rango se usa desplazamiento 0 (degradación limpia).
        """
        p = 10
        contornos = []
        visitados = visitados | {gid}
        ultimas_flags = 0
        while True:
            if p + 4 > len(d):
                break
            flags = _u16(d, p)
            ultimas_flags = flags
            comp_gid = _u16(d, p + 2)
            p += 4
            if flags & 0x0001:  # ARG_1_AND_2_ARE_WORDS
                if p + 4 > len(d):
                    break
                a1 = _s16(d, p)
                a2 = _s16(d, p + 2)
                p += 4
            else:
                if p + 2 > len(d):
                    break
                a1 = _s8(d, p)
                a2 = _s8(d, p + 1)
                p += 2
            A = 1.0; B = 0.0; C = 0.0; D = 1.0
            if flags & 0x0008:  # WE_HAVE_A_SCALE
                if p + 2 > len(d):
                    break
                s = _f2dot14(d, p); p += 2
                A = D = s
            elif flags & 0x0040:  # WE_HAVE_AN_X_AND_Y_SCALE
                if p + 4 > len(d):
                    break
                A = _f2dot14(d, p)
                D = _f2dot14(d, p + 2)
                p += 4
            elif flags & 0x0080:  # WE_HAVE_A_TWO_BY_TWO
                if p + 8 > len(d):
                    break
                A = _f2dot14(d, p)
                B = _f2dot14(d, p + 2)
                C = _f2dot14(d, p + 4)
                D = _f2dot14(d, p + 6)
                p += 8
            sub = self._puntos_glyf(comp_gid, profundidad + 1, visitados)
            if not sub:
                if not (flags & 0x0020):
                    break
                continue
            # Aplicar sólo la parte lineal para poder resolver point matching.
            sin_tras = [[(A * x + C * y, B * x + D * y, on)
                         for (x, y, on) in cont] for cont in sub]
            if flags & 0x0002:  # ARGS_ARE_XY_VALUES
                dx, dy = float(a1), float(a2)
                # Offsets escalados por la matriz si SCALED_COMPONENT_OFFSET
                # está presente y no lo desactiva UNSCALED_COMPONENT_OFFSET.
                if (flags & 0x0800) and not (flags & 0x1000):
                    dx, dy = A * dx + C * dy, B * dx + D * dy
            else:
                # Point matching básico: a1 = punto del padre acumulado,
                # a2 = punto del componente (ya transformado).
                padre = [(x, y) for cont in contornos for (x, y, _on) in cont]
                hijo = [(x, y) for cont in sin_tras for (x, y, _on) in cont]
                if 0 <= a1 < len(padre) and 0 <= a2 < len(hijo):
                    dx = padre[a1][0] - hijo[a2][0]
                    dy = padre[a1][1] - hijo[a2][1]
                else:
                    dx, dy = 0.0, 0.0
            colocados = [[(x + dx, y + dy, on) for (x, y, on) in cont]
                         for cont in sin_tras]
            contornos.extend(colocados)
            if not (flags & 0x0020):  # MORE_COMPONENTS
                break
        if ultimas_flags & 0x0100:  # WE_HAVE_INSTRUCTIONS
            if p + 2 <= len(d):
                ninstr = _u16(d, p)
                # Se ignoran las instrucciones de hinting; sólo se salta su
                # longitud para no confundirla con otro componente.
                p += 2 + ninstr
        return contornos

    def _glyf_compuesto(self, d, gid, profundidad, visitados):
        comandos = []
        for puntos in self._glyf_compuestos_puntos(d, gid, profundidad,
                                                   visitados):
            comandos.extend(_contorno_desde_puntos_tt(puntos))
        return comandos


def cargar_truetype(datos, identidad=None):
    """Alias de `FuenteSfnt.desde_bytes`."""
    return FuenteSfnt.desde_bytes(datos, identidad=identidad)


# ---------------------------------------------------------------------------
# CFF / Type1C: INDEX, DICT, charset, Private, FDArray/FDSelect, charstrings
# ---------------------------------------------------------------------------

# Cadenas estándar CFF (391 nombres, SIDs 0..390).  Se guardan separadas por
# espacios para que el código quede compacto; el SID 0 es `.notdef`.
_CADENAS_ESTANDAR = tuple("""
.notdef space exclam quotedbl numbersign dollar percent ampersand quoteright
parenleft parenright asterisk plus comma hyphen period slash zero one two three
four five six seven eight nine colon semicolon less equal greater question at
A B C D E F G H I J K L M N O P Q R S T U V W X Y Z bracketleft backslash
bracketright asciicircum underscore quoteleft a b c d e f g h i j k l m n o p
q r s t u v w x y z braceleft bar braceright asciitilde exclamdown cent
sterling fraction yen florin section currency quotesingle quotedblleft
guillemotleft guilsinglleft guilsinglright fi fl endash dagger daggerdbl
periodcentered paragraph bullet quotesinglbase quotedblbase quotedblright
guillemotright ellipsis perthousand questiondown grave acute circumflex tilde
macron breve dotaccent dieresis ring cedilla hungarumlaut ogonek caron emdash
AE ordfeminine Lslash Oslash OE ordmasculine ae dotlessi lslash oslash oe
germandbls onesuperior logicalnot mu trademark Eth onehalf plusminus Thorn
onequarter divide brokenbar degree thorn threequarters twosuperior registered
minus eth multiply threesuperior copyright Aacute Acircumflex Adieresis Agrave
Aring Atilde Ccedilla Eacute Ecircumflex Edieresis Egrave Iacute Icircumflex
Idieresis Igrave Ntilde Oacute Ocircumflex Odieresis Ograve Otilde Scaron
Uacute Ucircumflex Udieresis Ugrave Yacute Ydieresis Zcaron aacute acircumflex
adieresis agrave aring atilde ccedilla eacute ecircumflex edieresis egrave
iacute icircumflex idieresis igrave ntilde oacute ocircumflex odieresis ograve
otilde scaron uacute ucircumflex udieresis ugrave yacute ydieresis zcaron
exclamsmall Hungarumlautsmall dollaroldstyle dollarsuperior ampersandsmall
Acutesmall parenleftsuperior parenrightsuperior twodotenleader onedotenleader
zerooldstyle oneoldstyle twooldstyle threeoldstyle fouroldstyle fiveoldstyle
sixoldstyle sevenoldstyle eightoldstyle nineoldstyle commasuperior
threequartersemdash periodsuperior questionsmall asuperior bsuperior
centsuperior dsuperior esuperior isuperior lsuperior msuperior nsuperior
osuperior rsuperior ssuperior tsuperior ff ffi ffl parenleftinferior
parenrightinferior Circumflexsmall hyphensuperior Gravesmall Asmall Bsmall
Csmall Dsmall Esmall Fsmall Gsmall Hsmall Ismall Jsmall Ksmall Lsmall Msmall
Nsmall Osmall Psmall Qsmall Rsmall Ssmall Tsmall Usmall Vsmall Wsmall Xsmall
Ysmall Zsmall colonmonetary onefitted rupiah Tildesmall exclamdownsmall
centoldstyle Lslashsmall Scaronsmall Zcaronsmall Dieresissmall Brevesmall
Caronsmall Dotaccentsmall Macronsmall figuredash hypheninferior Ogoneksmall
Ringsmall Cedillasmall questiondownsmall oneeighth threeeighths fiveeighths
seveneighths onethird twothirds zerosuperior foursuperior fivesuperior
sixsuperior sevensuperior eightsuperior ninesuperior zeroinferior oneinferior
twoinferior threeinferior fourinferior fiveinferior sixinferior seveninferior
eightinferior nineinferior centinferior dollarinferior periodinferior
commainferior Agravesmall Aacutesmall Acircumflexsmall Atildesmall
Adieresissmall Aringsmall AEsmall Ccedillasmall Egravesmall Eacutesmall
Ecircumflexsmall Edieresissmall Igravesmall Iacutesmall Icircumflexsmall
Idieresissmall Ethsmall Ntildesmall Ogravesmall Oacutesmall Ocircumflexsmall
Otildesmall Odieresissmall OEsmall Oslashsmall Ugravesmall Uacutesmall
Ucircumflexsmall Udieresissmall Yacutesmall Thornsmall Ydieresissmall 001.000
001.001 001.002 001.003 Black Bold Book Light Medium Regular Roman Semibold
""".split())
if len(_CADENAS_ESTANDAR) != 391:  # pragma: no cover - salvaguarda de tabla
    raise ErrorFuente('tabla de cadenas estándar CFF con longitud inesperada')


def _leer_index(datos, pos):
    """Lee un INDEX de CFF en `pos`; devuelve `(elementos, pos_final)`."""
    if pos < 0 or pos + 2 > len(datos):
        raise ErrorFuente('INDEX CFF fuera de rango')
    count = _u16(datos, pos)
    pos += 2
    if count == 0:
        return [], pos
    if pos >= len(datos):
        raise ErrorFuente('INDEX CFF sin offSize')
    off_size = datos[pos]
    pos += 1
    if off_size < 1 or off_size > 4:
        raise ErrorFuente('offSize CFF inválido: %d' % off_size)
    if pos + (count + 1) * off_size > len(datos):
        raise ErrorFuente('offsets de INDEX CFF truncados')
    offsets = []
    for _ in range(count + 1):
        v = 0
        for _ in range(off_size):
            v = (v << 8) | datos[pos]
            pos += 1
        offsets.append(v)
    if offsets[0] != 1:
        raise ErrorFuente('primer offset de INDEX CFF distinto de 1')
    data_start = pos
    items = []
    for i in range(count):
        a = offsets[i]
        b = offsets[i + 1]
        if b < a or a < 1:
            raise ErrorFuente('offsets de INDEX CFF no crecientes')
        ini = data_start + a - 1
        fin = data_start + b - 1
        if fin > len(datos):
            raise ErrorFuente('datos de INDEX CFF truncados')
        items.append(datos[ini:fin])
    fin = data_start + offsets[-1] - 1
    return items, fin


def _decodificar_dict(datos):
    """Decodifica un DICT CFF en `{operador: (operandos...)}`.

    Los operadores escapados `12 x` se codifican como `0x0c00 | x`.
    """
    d = {}
    pila = []
    i = 0
    n = len(datos)

    def leer_real():
        nonlocal i
        digitos = []
        fin = False
        while i < n and not fin:
            byte = datos[i]
            i += 1
            for nib in (byte >> 4, byte & 0x0F):
                if nib == 0x0F:
                    fin = True
                    break
                if nib <= 9:
                    digitos.append(chr(48 + nib))
                elif nib == 0x0A:
                    digitos.append('.')
                elif nib == 0x0B:
                    digitos.append('E')
                elif nib == 0x0C:
                    digitos.append('E-')
                elif nib == 0x0E:
                    digitos.append('-')
                # 0x0D reservado: se ignora
        texto = ''.join(digitos)
        try:
            return float(texto) if texto not in ('', '-', '.') else 0.0
        except ValueError:
            return 0.0

    while i < n:
        b0 = datos[i]
        i += 1
        if b0 <= 21:
            if b0 == 12:
                if i >= n:
                    raise ErrorFuente('DICT CFF truncado tras 12')
                op = 0x0c00 | datos[i]
                i += 1
            else:
                op = b0
            d[op] = tuple(pila)
            pila = []
        elif 32 <= b0 <= 246:
            pila.append(b0 - 139)
        elif 247 <= b0 <= 250:
            if i >= n:
                raise ErrorFuente('DICT CFF truncado')
            b1 = datos[i]; i += 1
            pila.append((b0 - 247) * 256 + b1 + 108)
        elif 251 <= b0 <= 254:
            if i >= n:
                raise ErrorFuente('DICT CFF truncado')
            b1 = datos[i]; i += 1
            pila.append(-(b0 - 251) * 256 - b1 - 108)
        elif b0 == 28:
            if i + 2 > n:
                raise ErrorFuente('DICT CFF truncado (shortint)')
            pila.append(_s16(datos, i)); i += 2
        elif b0 == 29:
            if i + 4 > n:
                raise ErrorFuente('DICT CFF truncado (longint)')
            pila.append(_s32(datos, i)); i += 4
        elif b0 == 30:
            pila.append(leer_real())
        elif b0 == 255:
            if i + 4 > n:
                raise ErrorFuente('DICT CFF truncado (fixed)')
            pila.append(_s32(datos, i) / 65536.0); i += 4
        elif b0 in (22, 23, 24, 25, 26, 27, 31):
            # Operadores reservados: se tratan como operador y se limpia pila.
            d[b0] = tuple(pila)
            pila = []
        else:
            raise ErrorFuente('byte DICT CFF desconocido: %d' % b0)
    return d


def _primero(d, op, defecto=None):
    vals = d.get(op)
    if not vals:
        return defecto
    return vals[0]


def _bias_subrutinas(n):
    if n < 1240:
        return 107
    if n < 33900:
        return 1131
    return 32768


# Codificación Standard de CFF (Adobe): códigos 32..255 con nombre de glifo.
# Sólo se tabulan los códigos con nombre habitual (ASCII y acentos); el
# resto cae a identidad/None.  La usa `seac` de `endchar` en Type 2.
_CFF_STD_ENCODING = {c: chr(c) for c in range(32, 127)}
_CFF_STD_ENCODING.update({
    161: 'exclamdown', 162: 'cent', 163: 'sterling', 164: 'fraction',
    165: 'yen', 166: 'florin', 167: 'section', 168: 'currency',
    169: 'quotesingle', 170: 'quotedblleft', 171: 'guillemotleft',
    172: 'guilsinglleft', 173: 'guilsinglright', 174: 'fi', 175: 'fl',
    177: 'endash', 178: 'dagger', 179: 'daggerdbl',
    180: 'periodcentered', 182: 'paragraph', 183: 'bullet',
    184: 'quotesinglbase', 185: 'quotedblbase', 186: 'quotedblright',
    187: 'guillemotright', 188: 'ellipsis', 189: 'perthousand',
    191: 'questiondown', 193: 'grave', 194: 'acute', 195: 'circumflex',
    196: 'tilde', 197: 'macron', 198: 'breve', 199: 'dotaccent',
    200: 'dieresis', 202: 'ring', 203: 'cedilla', 205: 'hungarumlaut',
    206: 'ogonek', 207: 'caron', 208: 'emdash', 225: 'AE',
    227: 'ordfeminine', 232: 'Lslash', 233: 'Oslash', 234: 'OE',
    235: 'ordmasculine', 241: 'ae', 245: 'dotlessi', 248: 'lslash',
    249: 'oslash', 250: 'oe', 251: 'germandbls',
})


def _trasladar_comandos(comandos, dx, dy):
    """Traslada una lista de comandos normalizados (`M,L,Q,C,Z`) en (dx,dy)."""
    out = []
    for cmd in comandos:
        op = cmd[0]
        if op in ('M', 'L'):
            out.append((op, cmd[1] + dx, cmd[2] + dy))
        elif op == 'Q':
            out.append(('Q', cmd[1] + dx, cmd[2] + dy,
                        cmd[3] + dx, cmd[4] + dy))
        elif op == 'C':
            out.append(('C', cmd[1] + dx, cmd[2] + dy,
                        cmd[3] + dx, cmd[4] + dy,
                        cmd[5] + dx, cmd[6] + dy))
        else:
            out.append(cmd)
    return out


class FuenteCFF:
    """Programa CFF/Type1C (suelto o sacado de la tabla `CFF ` de OpenType).

    Expone `num_glifos`, `unidades_em` (1000; los contornos se normalizan con
    el FontMatrix del Top DICT a 1000 unidades/em), `es_cid`, `nombres`,
    `cadenas`, `top`, `matriz`, `privados`, `subrutinas_globales`,
    `contorno_gid(gid)`, `ancho_gid(gid)` (ancho Type 2 en unidades de
    glifo), `nombre_de_gid(gid)`, `gid_de_nombre(nombre)`, `gid_de_cid(cid)`,
    `gid_de_codigo_builtin(codigo)`.
    """

    def __init__(self, datos, identidad=None):
        if not isinstance(datos, (bytes, bytearray, memoryview)):
            if hasattr(datos, 'datos'):
                datos = datos.datos
            else:
                raise ErrorFuente('se esperaban bytes de CFF')
        self.datos = bytes(datos)
        self.identidad = identidad if identidad is not None else id(self)
        d = self.datos
        if len(d) < 4:
            raise ErrorFuente('CFF demasiado corto')
        if d[0] != 1:
            raise ErrorFuente('versión CFF no soportada: %d' % d[0])
        hdr_size = d[2]
        if hdr_size < 4 or hdr_size > len(d):
            raise ErrorFuente('cabecera CFF inválida')
        self.version = (d[0], d[1])
        self.unidades_em = 1000
        self._contornos = {}
        self._contornos_crudos = {}
        self._anchos = {}
        self._nombres_idx = {}
        self._cid_gid = None
        self._transient = [0.0] * 32
        pos = hdr_size
        name_idx, pos = _leer_index(d, pos)
        top_idx, pos = _leer_index(d, pos)
        string_idx, pos = _leer_index(d, pos)
        gsubr_idx, pos = _leer_index(d, pos)
        self.nombres = [x.decode('latin-1', 'replace') for x in name_idx]
        self.cadenas = list(string_idx)
        self.subrutinas_globales = list(gsubr_idx)
        self._bias_global = _bias_subrutinas(len(self.subrutinas_globales))
        if not top_idx:
            raise ErrorFuente('CFF sin Top DICT')
        self.top = _decodificar_dict(top_idx[0])

        # CharStrings
        cs_off = _primero(self.top, 17)
        if cs_off is None:
            raise ErrorFuente('CFF sin CharStrings')
        self.charstrings, _ = _leer_index(d, int(cs_off))
        self.num_glifos = len(self.charstrings)

        # FontMatrix (por defecto 1/1000).  Se normaliza a 1000/em.
        m = self.top.get(0x0c07)
        if not m or len(m) < 6:
            m = (0.001, 0.0, 0.0, 0.001, 0.0, 0.0)
        self.matriz = tuple(float(x) for x in m[:6])

        # Charset
        self.sids = self._leer_charset(_primero(self.top, 15, 0))
        self.ncharsets = len(self.sids)
        if len(self.sids) < self.num_glifos:
            self.sids.extend([0] * (self.num_glifos - len(self.sids)))
        elif len(self.sids) > self.num_glifos:
            self.sids = self.sids[:self.num_glifos]
        for gid, sid in enumerate(self.sids):
            nombre = self.nombre_de_sid(sid)
            if nombre is not None and nombre not in self._nombres_idx:
                self._nombres_idx[nombre] = gid
        if 'notdef' not in self._nombres_idx:
            self._nombres_idx.setdefault('.notdef', 0)

        # Encoding propio (solo si es un offset > 1)
        enc_op = _primero(self.top, 16, 0)
        self.codificacion_builtin = None
        if isinstance(enc_op, (int, float)) and int(enc_op) > 1:
            try:
                self.codificacion_builtin = self._leer_encoding(int(enc_op))
            except ErrorFuente:
                self.codificacion_builtin = None

        # Private / CID
        self.es_cid = 0x0c1e in self.top  # ROS
        self.privados = [self._privado_vacio()]
        self.fd_por_gid = [0] * self.num_glifos
        if self.es_cid:
            self._cargar_cid()
        else:
            self.privados[0] = self._leer_privado(self.top)
            # Los privados ya traen sus subrutinas locales cargadas.
        self.subrutinas_locales = self.privados[0]['subrs'] if self.privados else []
        self.nominal = self.privados[0]['nominal'] if self.privados else 0
        self.default = self.privados[0]['default'] if self.privados else 0

    @classmethod
    def desde_bytes(cls, datos, identidad=None):
        return cls(datos, identidad=identidad)

    def _privado_vacio(self):
        return {'nominal': 0, 'default': 0, 'subrs': [], 'bias': 107}

    def _leer_privado(self, dicc_fuente):
        priv = self._privado_vacio()
        vals = dicc_fuente.get(18)
        if not vals or len(vals) < 2:
            return priv
        size = int(vals[0])
        off = int(vals[1])
        if size < 0 or off < 0 or off > len(self.datos):
            return priv
        bloque = self.datos[off:min(len(self.datos), off + size)]
        try:
            pd = _decodificar_dict(bloque)
        except ErrorFuente:
            return priv
        if 20 in pd and pd[20]:
            priv['default'] = _numero(pd[20][0])
        if 21 in pd and pd[21]:
            priv['nominal'] = _numero(pd[21][0])
        subrs_rel = _primero(pd, 19)
        if subrs_rel is not None:
            try:
                subrs, _ = _leer_index(self.datos, off + int(subrs_rel))
                priv['subrs'] = list(subrs)
            except (ErrorFuente, ValueError):
                priv['subrs'] = []
        priv['bias'] = _bias_subrutinas(len(priv['subrs']))
        priv['_bloque'] = pd
        return priv

    def _cargar_cid(self):
        fdarray_off = _primero(self.top, 0x0c24)
        if fdarray_off is not None:
            try:
                fds, _ = _leer_index(self.datos, int(fdarray_off))
            except (ErrorFuente, ValueError):
                fds = []
            privados = []
            for fd_bytes in fds:
                try:
                    fd_dicc = _decodificar_dict(fd_bytes)
                except ErrorFuente:
                    fd_dicc = {}
                privados.append(self._leer_privado(fd_dicc))
            if privados:
                self.privados = privados
        fdselect_off = _primero(self.top, 0x0c25)
        if fdselect_off is None:
            return
        off = int(fdselect_off)
        d = self.datos
        if off < 0 or off >= len(d):
            return
        fmt = d[off]
        n = self.num_glifos
        if fmt == 0:
            if off + 1 + n <= len(d):
                self.fd_por_gid = [min(d[off + 1 + i], len(self.privados) - 1)
                                   for i in range(n)]
        elif fmt == 3:
            try:
                nr = _u16(d, off + 1)
                p = off + 3
                rangos = []
                for _ in range(nr):
                    first = _u16(d, p)
                    fd = d[p + 2]
                    p += 3
                    rangos.append((first, fd))
                # sentinel
                if p + 2 <= len(d):
                    sentinel = _u16(d, p)
                else:
                    sentinel = n
                fdsel = [0] * n
                for i, (first, fd) in enumerate(rangos):
                    fin = rangos[i + 1][0] if i + 1 < len(rangos) else sentinel
                    fin = min(fin, n)
                    fd = min(fd, len(self.privados) - 1)
                    for g in range(max(0, first), max(0, fin)):
                        fdsel[g] = fd
                self.fd_por_gid = fdsel
            except ErrorFuente:
                pass

    def _leer_charset(self, offset):
        d = self.datos
        n = self.num_glifos
        if n <= 0:
            return []
        off = int(offset)
        if off in (0, 1, 2):
            # Predefinidos: ISOAdobe (0) es la identidad de SIDs; Expert(1) y
            # ExpertSubset(2) no se tabulan (se aproxima identidad).
            return list(range(n))
        if off < 0 or off >= len(d):
            return [0] * n
        fmt = d[off]
        sids = [0]
        p = off + 1
        if fmt == 0:
            for _ in range(n - 1):
                if p + 2 > len(d):
                    break
                sids.append(_u16(d, p)); p += 2
        elif fmt in (1, 2):
            while len(sids) < n and p + (3 if fmt == 1 else 4) <= len(d):
                first = _u16(d, p); p += 2
                if fmt == 1:
                    nleft = d[p]; p += 1
                else:
                    nleft = _u16(d, p); p += 2
                for k in range(nleft + 1):
                    if len(sids) >= n:
                        break
                    sids.append(first + k)
        else:
            return [0] * n
        while len(sids) < n:
            sids.append(0)
        return sids

    def _leer_encoding(self, offset):
        d = self.datos
        off = int(offset)
        if off < 0 or off >= len(d):
            return None
        fmt = d[off]
        p = off + 1
        mapa = {}
        if fmt == 0:
            if p >= len(d):
                return None
            ncodes = d[p]; p += 1
            for gid in range(1, ncodes + 1):
                if p >= len(d):
                    break
                mapa[d[p]] = gid
                p += 1
        elif fmt == 1:
            if p >= len(d):
                return None
            nr = d[p]; p += 1
            gid = 1
            for _ in range(nr):
                if p + 2 > len(d):
                    break
                first = d[p]; nleft = d[p + 1]; p += 2
                for k in range(nleft + 1):
                    mapa[(first + k) & 0xFF] = gid
                    gid += 1
        else:
            return None
        if fmt in (0, 1) and p < len(d):
            nsups = d[p]; p += 1
            for _ in range(nsups):
                if p + 3 > len(d):
                    break
                code = d[p]; p += 1
                sid = _u16(d, p); p += 2
                gid = self.gid_de_sid(sid)
                if gid is not None:
                    mapa[code] = gid
        return mapa

    def gid_de_codigo_builtin(self, codigo):
        """Code→GID del Encoding propio del CFF (None si no hay/estándar)."""
        if not self.codificacion_builtin:
            return None
        return self.codificacion_builtin.get(codigo)

    def gid_de_sid(self, sid):
        """GID cuyo charset tiene el SID `sid` (None si no existe)."""
        try:
            return self.sids.index(sid)
        except ValueError:
            return None

    def nombre_de_sid(self, sid):
        """Nombre de glifo de un SID (cadena estándar o String INDEX)."""
        sid = int(sid)
        if 0 <= sid < len(_CADENAS_ESTANDAR):
            return _CADENAS_ESTANDAR[sid]
        idx = sid - 391
        if 0 <= idx < len(self.cadenas):
            return self.cadenas[idx].decode('latin-1', 'replace')
        return None

    def nombre_de_gid(self, gid):
        if 0 <= gid < len(self.sids):
            return self.nombre_de_sid(self.sids[gid])
        return None

    def gid_de_nombre(self, nombre):
        """GID del glifo llamado `nombre` (sin barra inicial), o None."""
        if nombre is None:
            return None
        if isinstance(nombre, (bytes, bytearray)):
            nombre = bytes(nombre).decode('latin-1', 'replace')
        nombre = str(nombre).lstrip('/')
        if nombre in self._nombres_idx:
            return self._nombres_idx[nombre]
        # Reintento sin distinguir '.' inicial (p. ej. .notdef)
        if nombre == 'notdef':
            return 0
        return None

    def gid_de_cid(self, cid):
        """CID→GID: en CFF CID-keyed se busca el CID en el charset."""
        cid = int(cid)
        if self.es_cid:
            if self._cid_gid is None:
                mapa = {}
                for gid, valor in enumerate(self.sids):
                    mapa.setdefault(int(valor), gid)
                self._cid_gid = mapa
            return self._cid_gid.get(cid, 0)
        if 0 <= cid < self.num_glifos:
            return cid
        return 0

    def ancho_gid(self, gid):
        """Ancho Type 2 (defaultWidthX/nominalWidthX + delta) del glifo `gid`."""
        gid = int(gid)
        if gid in self._anchos:
            return self._anchos[gid]
        if gid < 0 or gid >= self.num_glifos:
            return 0
        _, ancho = self._interpretar(gid, solo_contorno=False)
        return ancho

    def contorno_gid(self, gid):
        gid = int(gid)
        if gid in self._contornos:
            return self._contornos[gid]
        if gid < 0 or gid >= self.num_glifos:
            self._contornos[gid] = []
            return []
        comandos, _ = self._interpretar(gid, solo_contorno=False)
        if self.matriz != (0.001, 0.0, 0.0, 0.001, 0.0, 0.0):
            a, b, c, d, e, f = self.matriz
            comandos = transformar_contorno(
                comandos, a * 1000.0, b * 1000.0, c * 1000.0, d * 1000.0,
                e * 1000.0, f * 1000.0)
        self._contornos[gid] = comandos
        return comandos

    def outline(self, gid):
        return self.contorno_gid(gid)

    # -- intérprete Type 2 -------------------------------------------------
    def _interpretar(self, gid, solo_contorno=False, _prof=0):
        """Ejecuta el charstring Type 2 de `gid`.

        Devuelve `(comandos, ancho)`.  Las pilas y subrutinas siguen la
        semántica de la especificación Type 2: la anchura opcional se consume
        antes del primer operador que vacía la pila; las subrutinas locales
        tienen bias según su número y comparten pila con el charstring.
        """
        if (gid in self._anchos and gid in self._contornos_crudos
                and not solo_contorno):
            return self._contornos_crudos[gid], self._anchos[gid]
        if self.es_cid:
            fd = self.fd_por_gid[gid] if 0 <= gid < len(self.fd_por_gid) else 0
            if fd < 0 or fd >= len(self.privados):
                fd = 0
            priv = self.privados[fd] if self.privados else self._privado_vacio()
        else:
            priv = self.privados[0] if self.privados else self._privado_vacio()
        nominal = priv.get('nominal', 0)
        default = priv.get('default', 0)
        local_subrs = priv.get('subrs', [])
        lbias = priv.get('bias', _bias_subrutinas(len(local_subrs)))
        global_subrs = self.subrutinas_globales
        gbias = self._bias_global

        comandos = []
        stack = []
        x = 0.0
        y = 0.0
        sx = 0.0
        sy = 0.0
        saw_moveto = False
        got_width = False
        ancho = default
        stems = 0
        terminado = False

        def cerrar():
            nonlocal saw_moveto
            if saw_moveto:
                comandos.append(('Z',))
                saw_moveto = False

        def asegurar_moveto():
            nonlocal saw_moveto
            if not saw_moveto:
                comandos.append(('M', x, y))
                saw_moveto = True

        def anchura_op(args, even_odd):
            nonlocal got_width, ancho
            if not got_width:
                got_width = True
                if args and (len(args) % 2) != even_odd:
                    ancho = nominal + args[0]
                    args = args[1:]
                else:
                    ancho = default
            return list(args)

        def mover(dx, dy):
            nonlocal x, y, sx, sy, saw_moveto
            cerrar()
            x += dx
            y += dy
            sx, sy = x, y
            comandos.append(('M', x, y))
            saw_moveto = True

        def linea(dx, dy):
            nonlocal x, y
            asegurar_moveto()
            x += dx
            y += dy
            comandos.append(('L', x, y))

        def curva(d1, d2, d3):
            nonlocal x, y
            asegurar_moveto()
            c1x = x + d1[0]; c1y = y + d1[1]
            c2x = c1x + d2[0]; c2y = c1y + d2[1]
            ex = c2x + d3[0]; ey = c2y + d3[1]
            comandos.append(('C', c1x, c1y, c2x, c2y, ex, ey))
            x, y = ex, ey

        frames = [{'codigo': self.charstrings[gid], 'pos': 0}]
        codigo_actual = self.charstrings[gid]
        while frames and not terminado:
            frame = frames[-1]
            codigo = frame['codigo']
            pos = frame['pos']
            ncod = len(codigo)
            if pos < 0:
                pos = 0
            if pos >= ncod:
                frames.pop()
                continue
            b0 = codigo[pos]
            pos += 1
            # Números
            if b0 >= 32:
                if b0 <= 246:
                    val = b0 - 139
                elif b0 <= 250:
                    if pos >= ncod:
                        break
                    val = (b0 - 247) * 256 + codigo[pos] + 108
                    pos += 1
                elif b0 <= 254:
                    if pos >= ncod:
                        break
                    val = -(b0 - 251) * 256 - codigo[pos] - 108
                    pos += 1
                else:  # 255: 16.16 signed
                    if pos + 4 > ncod:
                        break
                    val = _s32(codigo, pos) / 65536.0
                    pos += 4
                frame['pos'] = pos
                stack.append(val)
                continue
            if b0 == 28:
                if pos + 2 > ncod:
                    break
                stack.append(_s16(codigo, pos))
                pos += 2
                frame['pos'] = pos
                continue
            if b0 == 12:
                if pos >= ncod:
                    break
                b1 = codigo[pos]
                pos += 1
                op = 0x0c00 | b1
            else:
                op = b0
            frame['pos'] = pos
            codigo_actual = codigo

            # --- operadores de pila / anchura y hints ---
            if op in (1, 3, 18, 23):  # hstem/vstem/hstemhm/vstemhm
                args = anchura_op(stack, 0)
                stack = []
                stems += len(args) // 2
                continue
            if op in (19, 20):  # hintmask / cntrmask
                args = anchura_op(stack, 0)
                stack = []
                stems += len(args) // 2
                nb = (stems + 7) // 8
                if pos + nb > ncod:
                    pos = ncod
                else:
                    pos += nb
                frame['pos'] = pos
                continue
            if op == 21:  # rmoveto
                args = anchura_op(stack, 0)
                stack = []
                dx = args[0] if len(args) >= 1 else 0
                dy = args[1] if len(args) >= 2 else 0
                mover(dx, dy)
                continue
            if op == 22:  # hmoveto
                args = anchura_op(stack, 1)
                stack = []
                mover(args[0] if args else 0, 0)
                continue
            if op == 4:  # vmoveto
                args = anchura_op(stack, 1)
                stack = []
                mover(0, args[0] if args else 0)
                continue
            if op == 5:  # rlineto
                args = stack; stack = []
                for i in range(0, len(args) - 1, 2):
                    linea(args[i], args[i + 1])
                continue
            if op in (6, 7):  # hlineto / vlineto alternados
                args = stack; stack = []
                horiz = (op == 6)
                for a in args:
                    if horiz:
                        linea(a, 0)
                    else:
                        linea(0, a)
                    horiz = not horiz
                continue
            if op == 8:  # rrcurveto
                args = stack; stack = []
                for i in range(0, len(args) - 5, 6):
                    curva((args[i], args[i + 1]),
                          (args[i + 2], args[i + 3]),
                          (args[i + 4], args[i + 5]))
                continue
            if op == 24:  # rcurveline
                args = stack; stack = []
                i = 0
                while len(args) - i >= 8:
                    curva((args[i], args[i + 1]),
                          (args[i + 2], args[i + 3]),
                          (args[i + 4], args[i + 5]))
                    i += 6
                if i + 1 < len(args):
                    linea(args[i], args[i + 1])
                continue
            if op == 25:  # rlinecurve
                args = stack; stack = []
                i = 0
                while len(args) - i >= 8:
                    linea(args[i], args[i + 1])
                    i += 2
                if i + 5 < len(args):
                    curva((args[i], args[i + 1]),
                          (args[i + 2], args[i + 3]),
                          (args[i + 4], args[i + 5]))
                continue
            if op == 26:  # vvcurveto
                args = stack; stack = []
                dx1 = 0
                if len(args) % 2:
                    dx1 = args[0]
                    args = args[1:]
                for i in range(0, len(args) - 3, 4):
                    dya, dxb, dyb, dyc = args[i:i + 4]
                    curva((dx1, dya), (dxb, dyb), (0, dyc))
                    dx1 = 0
                continue
            if op == 27:  # hhcurveto
                args = stack; stack = []
                dy1 = 0
                if len(args) % 2:
                    dy1 = args[0]
                    args = args[1:]
                for i in range(0, len(args) - 3, 4):
                    dxa, dxb, dyb, dxc = args[i:i + 4]
                    curva((dxa, dy1), (dxb, dyb), (dxc, 0))
                    dy1 = 0
                continue
            if op in (30, 31):  # vhcurveto / hvcurveto
                args = stack; stack = []
                def _hcurveto(rest):
                    if len(rest) < 4:
                        return []
                    dxa, dxb, dyb, dyc = rest[:4]
                    resto = rest[4:]
                    if len(resto) == 1:
                        dxc = resto[0]
                        resto = []
                    else:
                        dxc = 0
                    curva((dxa, 0), (dxb, dyb), (dxc, dyc))
                    return resto

                def _vcurveto(rest):
                    if len(rest) < 4:
                        return []
                    dya, dxb, dyb, dxc = rest[:4]
                    resto = rest[4:]
                    if len(resto) == 1:
                        dyc = resto[0]
                        resto = []
                    else:
                        dyc = 0
                    curva((0, dya), (dxb, dyb), (dxc, dyc))
                    return resto

                while args:
                    if op == 30:
                        antes = len(args)
                        args = _vcurveto(args)
                        if args:
                            args = _hcurveto(args)
                    else:
                        antes = len(args)
                        args = _hcurveto(args)
                        if args:
                            args = _vcurveto(args)
                    if len(args) == antes:
                        break
                continue
            if op == 10:  # callsubr
                idx = int(round(stack.pop())) if stack else -10 ** 9
                sub = idx + lbias
                if 0 <= sub < len(local_subrs) and len(frames) < 32:
                    frames.append({'codigo': local_subrs[sub], 'pos': 0})
                continue
            if op == 29:  # callgsubr
                idx = int(round(stack.pop())) if stack else -10 ** 9
                sub = idx + gbias
                if 0 <= sub < len(global_subrs) and len(frames) < 32:
                    frames.append({'codigo': global_subrs[sub], 'pos': 0})
                continue
            if op == 11:  # return
                if len(frames) > 1:
                    frames.pop()
                continue
            if op == 14:  # endchar
                args = anchura_op(stack, 0)
                stack = []
                cerrar()
                # seac de Type 2 (obsoleto pero presente en algunas fuentes):
                # adx ady bchar achar; bchar/achar son códigos de la
                # StandardEncoding de CFF y se buscan en el charset.
                if len(args) >= 4 and _prof < 4 and self.ncharsets:
                    adx, ady, bchar, achar = args[-4:]
                    nom_b = _CFF_STD_ENCODING.get(int(round(bchar)))
                    nom_a = _CFF_STD_ENCODING.get(int(round(achar)))
                    gid_b = self.gid_de_nombre(nom_b) if nom_b else None
                    gid_a = self.gid_de_nombre(nom_a) if nom_a else None
                    if gid_b is not None and gid_a is not None:
                        try:
                            cmds_b, _ = self._interpretar(
                                gid_b, solo_contorno=False, _prof=_prof + 1)
                            cmds_a, _ = self._interpretar(
                                gid_a, solo_contorno=False, _prof=_prof + 1)
                            comandos.extend(cmds_b)
                            comandos.extend(_trasladar_comandos(
                                cmds_a, adx, ady))
                        except Exception:
                            pass
                terminado = True
                break
            if op == 0x0c22:  # hflex
                args = stack; stack = []
                if len(args) >= 7:
                    dx1, dx2, dy2, dx3, dx4, dx5, dx6 = args[:7]
                    curva((dx1, 0), (dx2, dy2), (dx3, 0))
                    curva((dx4, 0), (dx5, -dy2), (dx6, 0))
                continue
            if op == 0x0c23:  # flex
                args = stack; stack = []
                if len(args) >= 12:
                    dx1, dy1, dx2, dy2, dx3, dy3 = args[:6]
                    dx4, dy4, dx5, dy5, dx6, dy6 = args[6:12]
                    curva((dx1, dy1), (dx2, dy2), (dx3, dy3))
                    curva((dx4, dy4), (dx5, dy5), (dx6, dy6))
                continue
            if op == 0x0c24:  # hflex1
                args = stack; stack = []
                if len(args) >= 9:
                    dx1, dy1, dx2, dy2, dx3, dx4, dx5, dy5, dx6 = args[:9]
                    dy6 = -(dy1 + dy2 + dy5)
                    curva((dx1, dy1), (dx2, dy2), (dx3, 0))
                    curva((dx4, 0), (dx5, dy5), (dx6, dy6))
                continue
            if op == 0x0c25:  # flex1
                args = stack; stack = []
                if len(args) >= 11:
                    dx1, dy1, dx2, dy2, dx3, dy3 = args[:6]
                    dx4, dy4, dx5, dy5, d6 = args[6:11]
                    dx = dx1 + dx2 + dx3 + dx4 + dx5
                    dy = dy1 + dy2 + dy3 + dy4 + dy5
                    if abs(dx) > abs(dy):
                        dx6, dy6 = d6, -dy
                    else:
                        dx6, dy6 = -dx, d6
                    curva((dx1, dy1), (dx2, dy2), (dx3, dy3))
                    curva((dx4, dy4), (dx5, dy5), (dx6, dy6))
                continue
            # Operadores aritméticos/lógicos de pila de Type 2 (raros en
            # fuentes reales, pero baratos y necesarios para charstrings
            # generados).  Los escapes 0cXX usan el prefijo 0x0c00.
            if op in (0x0c03, 0x0c04, 0x0c05, 0x0c09, 0x0c0a, 0x0c0b,
                      0x0c0c, 0x0c0e, 0x0c0f, 0x0c12, 0x0c14, 0x0c15,
                      0x0c16, 0x0c18, 0x0c1a, 0x0c1b, 0x0c1c, 0x0c1d,
                      0x0c1e):
                def _pop2():
                    b = stack.pop() if stack else 0.0
                    a = stack.pop() if stack else 0.0
                    return a, b
                if op == 0x0c03:      # and
                    a, bb = _pop2(); stack.append(1.0 if (a and bb) else 0.0)
                elif op == 0x0c04:    # or
                    a, bb = _pop2(); stack.append(1.0 if (a or bb) else 0.0)
                elif op == 0x0c05:    # not
                    a = stack.pop() if stack else 0.0
                    stack.append(0.0 if a else 1.0)
                elif op == 0x0c09:    # abs
                    a = stack.pop() if stack else 0.0
                    stack.append(abs(a))
                elif op == 0x0c0a:    # add
                    a, bb = _pop2(); stack.append(a + bb)
                elif op == 0x0c0b:    # sub
                    a, bb = _pop2(); stack.append(a - bb)
                elif op == 0x0c0c:    # div
                    a, bb = _pop2(); stack.append(a / bb if bb else 0.0)
                elif op == 0x0c0e:    # neg
                    a = stack.pop() if stack else 0.0
                    stack.append(-a)
                elif op == 0x0c0f:    # eq
                    a, bb = _pop2(); stack.append(1.0 if a == bb else 0.0)
                elif op == 0x0c12:    # drop
                    if stack: stack.pop()
                elif op == 0x0c14:    # put (transient array de 32)
                    if len(stack) >= 2:
                        idx_t = int(round(stack.pop())); val = stack.pop()
                        self._transient[idx_t & 31] = val
                elif op == 0x0c15:    # get
                    if stack:
                        idx_t = int(round(stack.pop()))
                        stack.append(self._transient[idx_t & 31])
                elif op == 0x0c16:    # ifelse
                    if len(stack) >= 4:
                        s1, s2, v1, v2 = (stack.pop(), stack.pop(),
                                          stack.pop(), stack.pop())
                        stack.append(v1 if v1 <= v2 else s1)
                elif op == 0x0c18:    # mul
                    a, bb = _pop2(); stack.append(a * bb)
                elif op == 0x0c1a:    # sqrt
                    a = stack.pop() if stack else 0.0
                    stack.append((a ** 0.5) if a > 0 else 0.0)
                elif op == 0x0c1b:    # dup
                    if stack: stack.append(stack[-1])
                elif op == 0x0c1c:    # exch
                    if len(stack) >= 2:
                        stack[-1], stack[-2] = stack[-2], stack[-1]
                elif op == 0x0c1d:    # index
                    n_i = int(round(stack.pop())) if stack else 0
                    if stack:
                        n_i = max(0, min(n_i, len(stack) - 1))
                        stack.append(stack[-1 - n_i])
                elif op == 0x0c1e:    # roll
                    j_r = int(round(stack.pop())) if stack else 0
                    n_r = int(round(stack.pop())) if stack else 0
                    if 0 < n_r <= len(stack):
                        j_r %= n_r
                        if j_r:
                            stack[-n_r:] = (stack[-j_r:] +
                                            stack[-n_r:-j_r])
                continue
            # Operador desconocido: se descarta la pila.
            stack = []

        cerrar()
        self._contornos_crudos[gid] = comandos
        self._anchos[gid] = ancho
        return comandos, ancho


def cargar_cff(datos, identidad=None):
    """Alias de `FuenteCFF.desde_bytes`."""
    return FuenteCFF.desde_bytes(datos, identidad=identidad)


def cargar_fontfile(datos, subtipo=None, identidad=None):
    """Devuelve `FuenteSfnt` o `FuenteCFF` a partir de los bytes de un
    `/FontFile2`/`/FontFile3` (o de un objeto con `.datos`).

    `subtipo` (`/Type1C`, `/CIDFontType0C`, `/FontFile2`, ...) es solo una
    pista; se reconoce por la cabecera sfnt (`\\x00\\x01\\x00\\x00`, `OTTO`,
    `true`, `ttcf`) frente a CFF (primer byte 1).
    """
    if not isinstance(datos, (bytes, bytearray, memoryview)):
        if hasattr(datos, 'datos'):
            datos = datos.datos
        else:
            raise ErrorFuente('datos de FontFile no válidos')
    datos = bytes(datos)
    if len(datos) < 4:
        raise ErrorFuente('FontFile demasiado corto')
    pista = str(subtipo or '').lstrip('/').lower()
    magia = datos[:4]
    if magia in (b'ttcf', b'OTTO', b'\x00\x01\x00\x00', b'true'):
        return FuenteSfnt(datos, identidad=identidad)
    if 'type1c' in pista or 'cff' in pista or 'cidfonttype0c' in pista:
        return FuenteCFF(datos, identidad=identidad)
    if datos[0] == 1:
        return FuenteCFF(datos, identidad=identidad)
    # Algunos sfnt raros usan otra versión pero conservan el directorio; si
    # hay tablas reconocibles se intenta sfnt.
    if b'glyf' in datos[:4096] or b'CFF ' in datos[:4096]:
        return FuenteSfnt(datos, identidad=identidad)
    raise ErrorFuente('formato de FontFile no reconocido')


cargar_programa = cargar_fontfile
leer_fontfile = cargar_fontfile


# ---------------------------------------------------------------------------
# Rasterizado nonzero a cobertura (gris 8 bits, 4 bits o binaria)
# ---------------------------------------------------------------------------

def _rangos_scanline(poligonos, y):
    """Intervalos `(x0, x1)` con winding != 0 de la recta horizontal `y`."""
    eventos = []
    for poly in poligonos:
        n = len(poly)
        if n < 2:
            continue
        for i in range(n):
            x0, y0 = poly[i]
            x1, y1 = poly[(i + 1) % n]
            if y0 == y1:
                continue
            if y0 <= y < y1:
                t = (y - y0) / (y1 - y0)
                eventos.append((x0 + t * (x1 - x0), 1))
            elif y1 <= y < y0:
                t = (y - y0) / (y1 - y0)
                eventos.append((x0 + t * (x1 - x0), -1))
    if not eventos:
        return []
    eventos.sort(key=lambda e: e[0])
    rangos = []
    winding = 0
    prev_x = None
    for ex, dirx in eventos:
        if winding != 0 and prev_x is not None and ex > prev_x:
            rangos.append((prev_x, ex))
        winding += dirx
        prev_x = ex
    return rangos


@dataclass
class Mascara:
    """Máscara de cobertura de un glifo en píxeles de dispositivo.

    `izquierda`, `arriba`: posición de la celda (0,0) de la máscara respecto
    al origen entero de la pluma; `arriba` es la coordenada Y de pantalla
    (hacia abajo), así que es negativa por encima de la línea base.  `datos`
    tiene `ancho*alto` bytes en orden de filas (fila 0 arriba): 0..255 para
    `modo='gris'`/`'binario'` (binario usa 0/255) y 0..15 para `'4bits'`.
    """
    ancho: int = 0
    alto: int = 0
    izquierda: int = 0
    arriba: int = 0
    datos: bytearray = field(default_factory=bytearray)
    modo: str = 'gris'

    @property
    def max_cobertura(self):
        return 15 if self.modo == '4bits' else 255

    @property
    def es_vacia(self):
        return self.ancho <= 0 or self.alto <= 0 or not any(self.datos)

    def cobertura(self, x, y):
        if 0 <= x < self.ancho and 0 <= y < self.alto:
            return self.datos[y * self.ancho + x]
        return 0

    def filas(self):
        return [bytes(self.datos[y * self.ancho:(y + 1) * self.ancho])
                for y in range(self.alto)]

    def a_spans(self, umbral=0):
        """Por fila, runs de cobertura igual `(x0, x1, valor)` > `umbral`."""
        salida = []
        for y in range(self.alto):
            base = y * self.ancho
            fila = []
            x = 0
            while x < self.ancho:
                v = self.datos[base + x]
                if v > umbral:
                    x0 = x
                    while x < self.ancho and self.datos[base + x] == v:
                        x += 1
                    fila.append((x0, x, v))
                else:
                    x += 1
            salida.append(fila)
        return salida

    def empaquetar_nibbles(self, palabras_por_fila=None):
        """Por fila, palabras uint64 con 16 píxeles (nibble i en bits 4*i)."""
        nwords = (self.ancho + 15) // 16
        if palabras_por_fila is not None:
            nwords = max(nwords, int(palabras_por_fila))
        filas = []
        for y in range(self.alto):
            row = [0] * nwords
            base = y * self.ancho
            for x in range(self.ancho):
                v = self.datos[base + x]
                if self.modo == '4bits':
                    nib = v & 0x0F
                else:
                    nib = (v * 15 + 127) // 255
                    if nib > 15:
                        nib = 15
                if nib:
                    row[x >> 4] |= nib << (4 * (x & 15))
            filas.append(row)
        return filas

    def empaquetar_bits(self, palabras_por_fila=None):
        """Por fila, palabras uint64 con 1 bit por píxel (x%64)."""
        nwords = (self.ancho + 63) // 64
        if palabras_por_fila is not None:
            nwords = max(nwords, int(palabras_por_fila))
        umbral = 8 if self.modo == '4bits' else 128
        filas = []
        for y in range(self.alto):
            row = [0] * nwords
            base = y * self.ancho
            for x in range(self.ancho):
                if self.datos[base + x] >= umbral:
                    row[x >> 6] |= 1 << (x & 63)
            filas.append(row)
        return filas

    def celdas_64(self, empaquetado='nibbles', palabras_por_fila=None):
        """Lista plana de celdas uint64 listas para la cinta BF."""
        if empaquetado == 'bits':
            filas = self.empaquetar_bits(palabras_por_fila)
        elif empaquetado == 'nibbles':
            filas = self.empaquetar_nibbles(palabras_por_fila)
        else:
            raise ValueError("empaquetado debe ser 'nibbles' o 'bits'")
        return [w for fila in filas for w in fila]

    def copia(self):
        return Mascara(self.ancho, self.alto, self.izquierda, self.arriba,
                       bytearray(self.datos), self.modo)


def _mascara_vacia(modo):
    return Mascara(0, 0, 0, 0, bytearray(), modo)


def rasterizar_contorno(contorno, unidades_em=1000, ppem=16, ppem_y=None,
                        subx=0.0, suby=0.0, modo='gris', aa=True,
                        muestras=4, tolerancia=0.2, matriz=None, limite=4096):
    """Rasteriza un contorno normalizado a una `Mascara` con relleno nonzero.

    - Escala normal: `u = subx + x*ppem/unidades_em`,
      `v = suby - y*ppem_y/unidades_em` (Y de glifo hacia arriba → Y de
      pantalla hacia abajo).  Si `ppem_y` es None se usa `ppem`.
    - `matriz`: alternativa `(A, B, C, D, E, F)` que lleva directamente del
      espacio del contorno a píxeles de pantalla con
      `u = A*x + C*y + E`, `v = B*x + D*y + F` (rotación/cizalla/escala).
    - `subx`, `suby`: fracciones de píxel del origen de la pluma (suelen
      estar en [0,1)).
    - `modo`: `'gris'` (0..255), `'4bits'` (0..15) o `'binario'` (0/255).
    - `aa`: cobertura con antialiasing; con `aa=False` se muestrea el centro
      de cada píxel (bitmap).  `muestras` es el supermuestreo vertical
      (4 = 4 subfilas; la cobertura horizontal es analítica).
    - `tolorencia` (px): error máximo al aplanar curvas.
    - `limite`: lado máximo de la máscara; si se supera se lanza
      `ErrorFuente` para no reservar memorias absurdas.
    """
    if modo not in ('gris', '4bits', 'binario'):
        raise ValueError("modo debe ser 'gris', '4bits' o 'binario'")
    if not contorno:
        return _mascara_vacia(modo)
    unidades_em = float(unidades_em)
    if unidades_em <= 0:
        raise ErrorFuente('unidades_em debe ser positivo')
    if matriz is not None:
        if len(matriz) != 6:
            raise ValueError('matriz debe tener 6 componentes')
        A, B, C, D, E, F = (float(v) for v in matriz)
    else:
        ppem_x = float(ppem)
        ppem_y_f = float(ppem) if ppem_y is None else float(ppem_y)
        sx = ppem_x / unidades_em
        sy = ppem_y_f / unidades_em
        A = sx; B = 0.0; C = 0.0; D = -sy
        E = float(subx); F = float(suby)
    cont_dev = transformar_contorno(contorno, A, B, C, D, E, F)
    poligonos = contorno_a_poligonos(cont_dev, tolerancia=tolerancia)
    if not poligonos:
        return _mascara_vacia(modo)
    xmin = ymin = float('inf')
    xmax = ymax = float('-inf')
    for poly in poligonos:
        for px, py in poly:
            if not (math.isfinite(px) and math.isfinite(py)):
                raise ErrorFuente('coordenadas no finitas en el contorno')
            if px < xmin: xmin = px
            if px > xmax: xmax = px
            if py < ymin: ymin = py
            if py > ymax: ymax = py
    x0 = int(math.floor(xmin))
    x1 = int(math.ceil(xmax))
    y0 = int(math.floor(ymin))
    y1 = int(math.ceil(ymax))
    ancho = x1 - x0
    alto = y1 - y0
    if ancho <= 0 or alto <= 0:
        return _mascara_vacia(modo)
    if ancho > limite or alto > limite:
        raise ErrorFuente('máscara demasiado grande: %dx%d' % (ancho, alto))

    datos = bytearray(ancho * alto)
    if not aa:
        for iy in range(alto):
            y = y0 + iy + 0.5
            rangos = _rangos_scanline(poligonos, y)
            base = iy * ancho
            for xa, xb in rangos:
                ix0 = max(0, int(math.floor(xa)) - x0)
                ix1 = min(ancho - 1, int(math.ceil(xb)) - 1 - x0)
                for ix in range(ix0, ix1 + 1):
                    if xa <= (x0 + ix) + 0.5 < xb:
                        v = 15 if modo == '4bits' else 255
                        datos[base + ix] = v
        return Mascara(ancho, alto, x0, y0, datos, modo)

    n_muestras = max(1, int(muestras))
    acum = [0.0] * (ancho * alto)
    inv_m = 1.0 / n_muestras
    for iy in range(alto):
        base = iy * ancho
        for s in range(n_muestras):
            y = y0 + iy + (s + 0.5) * inv_m
            for xa, xb in _rangos_scanline(poligonos, y):
                ix0 = max(0, int(math.floor(xa)) - x0)
                ix1 = min(ancho - 1, int(math.ceil(xb)) - 1 - x0)
                for ix in range(ix0, ix1 + 1):
                    px = x0 + ix
                    a = min(px + 1.0, xb) - max(float(px), xa)
                    if a > 0.0:
                        acum[base + ix] += a * inv_m
    if modo == 'gris':
        for i, c in enumerate(acum):
            if c <= 0.0:
                continue
            if c >= 1.0:
                datos[i] = 255
            else:
                v = int(c * 255.0 + 0.5)
                datos[i] = 255 if v > 255 else v
    elif modo == '4bits':
        for i, c in enumerate(acum):
            if c <= 0.0:
                continue
            if c >= 1.0:
                datos[i] = 15
            else:
                v = int(c * 15.0 + 0.5)
                datos[i] = 15 if v > 15 else v
    else:  # binario con aa: umbral 0.5
        for i, c in enumerate(acum):
            if c >= 0.5:
                datos[i] = 255
    return Mascara(ancho, alto, x0, y0, datos, modo)


def pintar_mascara(buf, ancho, alto, mascara, x0, y0, rgb=(0, 0, 0)):
    """Blit de referencia de `mascara` en un RGB `buf` de `ancho*alto*3`.

    `x0`, `y0` es la celda de destino de la esquina (0,0) de la máscara
    (píxeles enteros, admite negativos); se recorta contra la página.  La
    mezcla es `dst = (dst*(max-a) + rgb*a + max//2) // max` con
    `max = mascara.max_cobertura`; con `a == max` copia directa.
    """
    if mascara.ancho <= 0 or mascara.alto <= 0 or not mascara.datos:
        return
    r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
    maxc = mascara.max_cobertura
    for my in range(mascara.alto):
        dy = y0 + my
        if dy < 0 or dy >= alto:
            continue
        mbase = my * mascara.ancho
        for mx in range(mascara.ancho):
            a = mascara.datos[mbase + mx]
            if not a:
                continue
            dx = x0 + mx
            if dx < 0 or dx >= ancho:
                continue
            i = (dy * ancho + dx) * 3
            if a == maxc:
                buf[i] = r; buf[i + 1] = g; buf[i + 2] = b
            else:
                ia = maxc - a
                buf[i] = (buf[i] * ia + r * a + maxc // 2) // maxc
                buf[i + 1] = (buf[i + 1] * ia + g * a + maxc // 2) // maxc
                buf[i + 2] = (buf[i + 2] * ia + b * a + maxc // 2) // maxc


def pintar_codigo(fuente, buf, ancho, alto, codigo, x_pen, y_pen, ppem,
                  rgb=(0, 0, 0), cache=None, subx=0.0, suby=0.0):
    """Referencia de extremo a extremo: código PDF → gid → máscara → blit.

    `x_pen`, `y_pen`: origen entero del glifo en píxeles de dispositivo;
    `subx`, `suby`: fracciones de píxel del origen.  Si `cache` es una
    `CacheGlifos` se usa su `obtener`; si no, se rasteriza al vuelo.
    Devuelve la `Mascara` usada.
    """
    gid = fuente.gid_de_codigo(codigo)
    if cache is not None:
        masc = cache.obtener(fuente, gid, ppem, subx, suby)
    else:
        masc = rasterizar_contorno(fuente.contorno_gid(gid),
                                   fuente.unidades_em, ppem,
                                   subx=subx, suby=suby)
    if masc.ancho and masc.alto:
        pintar_mascara(buf, ancho, alto, masc,
                       int(x_pen) + masc.izquierda,
                       int(y_pen) + masc.arriba, rgb)
    return masc


# ---------------------------------------------------------------------------
# Caché de glifos por (fuente, gid, ppem, subx, suby)
# ---------------------------------------------------------------------------

class CacheGlifos:
    """Caché hash directa de máscaras de glifo.

    La clave es `(fuente, gid, ppem_q, subx_q, suby_q)` con `ppem`
    cuantizado a 1/16 px y `subx`/`suby` a 1/4 px (parte fraccionaria).  Al
    pedir un glifo que no está, se rasteriza en los valores cuantizados, se
    guarda si cabe en `maximo x maximo` (64x64 por defecto) y se devuelve
    siempre: un choque de hash expulsa la ranura antigua, nunca deja de
    dibujar el glifo nuevo.  Si no cabe en `maximo`, se devuelve sin guardar
    y se cuenta en `grandes`.
    """

    def __init__(self, ranuras=256, modo='gris', aa=True, muestras=4,
                 maximo=64):
        self.ranuras = max(1, int(ranuras))
        self.modo = modo
        self.aa = aa
        self.muestras = muestras
        self.maximo = int(maximo)
        self.slots = [None] * self.ranuras
        self.aciertos = 0
        self.fallos = 0
        self.grandes = 0
        self.reloj = 0

    @staticmethod
    def cuantizar(ppem, subx=0.0, suby=0.0):
        """Cuantiza `ppem` a 1/16 px y `subx`/`suby` a 1/4 px (fracción)."""
        p = max(0.0, float(ppem))
        pq = int(math.floor(p * 16.0 + 0.5)) / 16.0
        fx = float(subx) % 1.0
        fy = float(suby) % 1.0
        qx = int(math.floor(fx * 4.0 + 0.5)) % 4
        qy = int(math.floor(fy * 4.0 + 0.5)) % 4
        return (pq, qx / 4.0, qy / 4.0)

    @staticmethod
    def clave(fuente, gid, ppem, subx=0.0, suby=0.0):
        """Clave cuantizada `(fuente, gid, ppem_q, subx_q, suby_q)`."""
        pq, sx, sy = CacheGlifos.cuantizar(ppem, subx, suby)
        return (fuente, int(gid), pq, sx, sy)

    def obtener(self, fuente, gid, ppem, subx=0.0, suby=0.0, contorno=None):
        """Devuelve la `Mascara` del glifo `(fuente, gid)` a `ppem`."""
        gid = int(gid)
        pq, sx, sy = self.cuantizar(ppem, subx, suby)
        clave = (fuente, gid, pq, sx, sy)
        slot = hash(clave) % self.ranuras
        ent = self.slots[slot]
        if ent is not None and ent[0] == clave:
            self.aciertos += 1
            self.reloj += 1
            return ent[1]
        self.fallos += 1
        if contorno is None:
            contorno = fuente.contorno_gid(gid)
        unidades = getattr(fuente, 'unidades_em', 1000)
        masc = rasterizar_contorno(contorno, unidades, pq, subx=sx, suby=sy,
                                   modo=self.modo, aa=self.aa,
                                   muestras=self.muestras)
        if masc.ancho <= self.maximo and masc.alto <= self.maximo:
            self.slots[slot] = (clave, masc)
        else:
            self.grandes += 1
        self.reloj += 1
        return masc

    def limpiar(self):
        self.slots = [None] * self.ranuras
        self.aciertos = 0
        self.fallos = 0
        self.grandes = 0
        self.reloj = 0

    def estado(self):
        return {
            'ranuras': self.ranuras,
            'aciertos': self.aciertos,
            'fallos': self.fallos,
            'grandes': self.grandes,
            'reloj': self.reloj,
            'ocupadas': sum(1 for x in self.slots if x is not None),
        }


# ---------------------------------------------------------------------------
# Métricas PDF, codificaciones, CIDToGIDMap y FuentePDF
# ---------------------------------------------------------------------------

class MetricasSimples:
    """`/Widths` + `/FirstChar` + `/MissingWidth` de una fuente simple."""

    def __init__(self, first_char=0, widths=None, missing_width=0,
                 last_char=None):
        self.first_char = int(first_char)
        if widths is None:
            self.widths = None
        else:
            self.widths = tuple(_numero(w) for w in widths)
        self.missing_width = _numero(missing_width or 0)
        self.last_char = int(last_char) if last_char is not None else (
            self.first_char + len(self.widths) - 1 if self.widths is not None
            else self.first_char - 1)

    @property
    def primeros(self):
        return self.first_char

    def ancho(self, codigo):
        """Ancho PDF del código, o `None` si no hay tabla `/Widths`."""
        if self.widths is None:
            return None
        i = int(codigo) - self.first_char
        if 0 <= i < len(self.widths) and self.widths[i] is not None:
            return self.widths[i]
        return self.missing_width

    def __call__(self, codigo):
        return self.ancho(codigo)


class MetricasCID:
    """`/W` + `/DW` (y `/W2` + `/DW2` verticales) de una fuente CID.

    `W` es la lista PDF tal cual: `[c [w1 w2 …] c1 c2 w …]`; se admiten
    listas/tuplas anidadas.  `ancho(cid)` o `m(cid)` devuelve el ancho en
    milésimas de em (el `/DW`, 1000 por defecto, si no está).

    `W2` admite las dos formas del ISO 32000 (`c [w1y vx vy …]` y
    `c1 c2 w1y vx vy`) y `DW2` es `[w1y, v_y]` (con `v_x` por defecto `VX`,
    0.0).  `ancho_vertical(cid)` devuelve `(w1y, vx, vy)`;
    `posicion_vertical(cid)` devuelve `(vx, vy)` y `avance_vertical(cid)`
    devuelve `w1y`.
    """

    def __init__(self, W=None, DW=1000, W2=None, DW2=None, VX=0.0):
        self.DW = _numero(DW if DW is not None else 1000)
        self._directo = {}
        self._rangos = []
        self._vert_directo = {}
        self._vert_rangos = []
        if DW2 is not None:
            try:
                w1y = float(DW2[0]) if len(DW2) >= 1 else 880.0
                vy = float(DW2[1]) if len(DW2) >= 2 else -1000.0
                vx = float(DW2[2]) if len(DW2) >= 3 else float(VX)
            except (TypeError, ValueError, IndexError):
                w1y, vx, vy = 880.0, float(VX), -1000.0
        else:
            w1y, vx, vy = 880.0, float(VX), -1000.0
        self.DW2 = (w1y, vy)
        self._vert_defecto = (w1y, vx, vy)
        if W:
            self._parsear(W)
        if W2:
            self._parsear_w2(W2)

    def _parsear_w2(self, W2):
        i = 0
        n = len(W2)
        while i < n:
            try:
                c = int(W2[i])
            except (TypeError, ValueError):
                i += 1
                continue
            if i + 1 < n and isinstance(W2[i + 1], (list, tuple)):
                lista = W2[i + 1]
                for j in range(0, len(lista) - 2, 3):
                    try:
                        self._vert_directo[c + j // 3] = (
                            _numero(lista[j]), _numero(lista[j + 1]),
                            _numero(lista[j + 2]))
                    except (TypeError, ValueError):
                        pass
                i += 2
            elif i + 4 < n:
                try:
                    c2 = int(W2[i + 1])
                    triple = (_numero(W2[i + 2]), _numero(W2[i + 3]),
                              _numero(W2[i + 4]))
                except (TypeError, ValueError):
                    break
                if c2 >= c:
                    self._vert_rangos.append((c, c2, triple))
                i += 5
            else:
                break

    def _parsear(self, W):
        i = 0
        n = len(W)
        while i < n:
            try:
                c = int(W[i])
            except (TypeError, ValueError):
                break
            if i + 1 < n and isinstance(W[i + 1], (list, tuple)):
                for j, w in enumerate(W[i + 1]):
                    try:
                        self._directo[c + j] = _numero(w)
                    except (TypeError, ValueError):
                        pass
                i += 2
            elif i + 2 < n:
                try:
                    c2 = int(W[i + 1])
                    w = _numero(W[i + 2])
                except (TypeError, ValueError):
                    break
                if c2 >= c:
                    self._rangos.append((c, c2, w))
                i += 3
            else:
                break

    def ancho(self, cid):
        cid = int(cid)
        if cid in self._directo:
            return self._directo[cid]
        for a, b, w in self._rangos:
            if a <= cid <= b:
                return w
        return self.DW

    def __call__(self, cid):
        return self.ancho(cid)

    def ancho_vertical(self, cid):
        """`/W2`/`/DW2`: devuelve `(w1y, vx, vy)` del CID."""
        cid = int(cid)
        if cid in self._vert_directo:
            return self._vert_directo[cid]
        for a, b, triple in self._vert_rangos:
            if a <= cid <= b:
                return triple
        return self._vert_defecto

    def metricas_vertical(self, cid):
        return self.ancho_vertical(cid)

    def posicion_vertical(self, cid):
        _, vx, vy = self.ancho_vertical(cid)
        return (vx, vy)

    def avance_vertical(self, cid):
        return self.ancho_vertical(cid)[0]


class MapaCIDaGID:
    """`/CIDToGIDMap`: `/Identity` o stream big-endian de uint16 por CID."""

    def __init__(self, identidad=True, tabla=None):
        self.identidad = bool(identidad)
        self.tabla = tabla

    @classmethod
    def identidad_mapa(cls):
        return cls(True, None)

    @classmethod
    def desde(cls, valor):
        if isinstance(valor, cls):
            return valor
        if valor is None:
            return cls(True, None)
        if isinstance(valor, str):
            limpio = valor.strip().lstrip('/')
            if limpio == 'Identity':
                return cls(True, None)
            raise ErrorFuente('CIDToGIDMap de texto no soportado: %r' % valor)
        if isinstance(valor, (bytes, bytearray, memoryview)):
            b = bytes(valor)
            n = len(b) // 2
            tabla = tuple((b[2 * i] << 8) | b[2 * i + 1] for i in range(n))
            return cls(False, tabla)
        if isinstance(valor, (list, tuple)):
            return cls(False, tuple(int(x) & 0xFFFF for x in valor))
        if hasattr(valor, 'datos'):
            datos = valor.datos
            if callable(datos):
                datos = datos()
            return cls.desde(datos)
        raise ErrorFuente('CIDToGIDMap no soportado: %r' % (type(valor),))

    @property
    def es_identidad(self):
        return self.identidad

    def gid(self, cid):
        cid = int(cid)
        if self.identidad:
            return cid
        if self.tabla is not None and 0 <= cid < len(self.tabla):
            return self.tabla[cid]
        return 0

    def __call__(self, cid):
        return self.gid(cid)


def _tabla_encoding(nombre):
    """Tabla código→punto de código Unicode (256 entradas) o None."""
    if nombre is None:
        return None
    if isinstance(nombre, (dict, list, tuple)):
        return nombre
    n = str(nombre).strip().lstrip('/').lower()
    if n.endswith('encoding'):
        n = n[:-len('encoding')]
    tabla = [None] * 256
    if n in ('winansi', 'win', 'cp1252', 'ansiencoding'):
        for i in range(256):
            if 32 <= i <= 126:
                tabla[i] = i
            else:
                try:
                    ch = bytes([i]).decode('cp1252')
                    tabla[i] = ord(ch) if len(ch) == 1 else None
                except (UnicodeDecodeError, ValueError):
                    tabla[i] = None
    elif n in ('standard', 'standardencoding', 'pdfdoc'):
        for i in range(32, 127):
            tabla[i] = i
        for i in range(160, 256):
            tabla[i] = i
    elif n in ('macroman', 'mac', 'macromanencoding'):
        for i in range(256):
            try:
                ch = bytes([i]).decode('mac_roman')
                tabla[i] = ord(ch) if len(ch) == 1 else None
            except (UnicodeDecodeError, ValueError):
                tabla[i] = None
    else:
        # Codificación desconocida: se aproxima con Latin-1 imprimible.
        for i in range(32, 256):
            tabla[i] = i
    return tabla


# Nombres AGL para ASCII imprimible (clave: punto de código Unicode).
_NOMBRES_ASCII = {
    32: 'space', 33: 'exclam', 34: 'quotedbl', 35: 'numbersign',
    36: 'dollar', 37: 'percent', 38: 'ampersand', 39: 'quotesingle',
    40: 'parenleft', 41: 'parenright', 42: 'asterisk', 43: 'plus',
    44: 'comma', 45: 'hyphen', 46: 'period', 47: 'slash',
    58: 'colon', 59: 'semicolon', 60: 'less', 61: 'equal', 62: 'greater',
    63: 'question', 64: 'at', 91: 'bracketleft', 92: 'backslash',
    93: 'bracketright', 94: 'asciicircum', 95: 'underscore', 96: 'grave',
    123: 'braceleft', 124: 'bar', 125: 'braceright', 126: 'asciitilde',
}
for _i, _c in enumerate('0123456789'):
    _NOMBRES_ASCII[48 + _i] = ('zero', 'one', 'two', 'three', 'four', 'five',
                                'six', 'seven', 'eight', 'nine')[_i]
for _i in range(26):
    _NOMBRES_ASCII[65 + _i] = chr(65 + _i)
    _NOMBRES_ASCII[97 + _i] = chr(97 + _i)
_NOMBRES_ASCII.update({160: 'space', 161: 'exclamdown', 162: 'cent',
                       163: 'sterling', 164: 'currency', 165: 'yen',
                       166: 'brokenbar', 167: 'section', 168: 'dieresis',
                       169: 'copyright', 170: 'ordfeminine', 171: 'guillemotleft',
                       172: 'logicalnot', 173: 'hyphen', 174: 'registered',
                       175: 'macron', 176: 'degree', 177: 'plusminus',
                       178: 'twosuperior', 179: 'threesuperior', 180: 'acute',
                       181: 'mu', 182: 'paragraph', 183: 'periodcentered',
                       184: 'cedilla', 185: 'onesuperior', 186: 'ordmasculine',
                       187: 'guillemotright', 188: 'onequarter', 189: 'onehalf',
                       190: 'threequarters', 191: 'questiondown'})
_NOMBRES_ASCII_ALIAS = {
    39: ('quotesingle', 'quoteright'),
    96: ('grave', 'quoteleft'),
    45: ('hyphen', 'minus'),
}
_NOMBRE_A_UNICODE = {}
for _cp, _nombre in _NOMBRES_ASCII.items():
    for _n in _NOMBRES_ASCII_ALIAS.get(_cp, (_nombre,)):
        _NOMBRE_A_UNICODE.setdefault(_n, _cp)


def nombres_de_unicode(cp):
    """Nombres de glifo candidatos (AGL) para un punto de código Unicode."""
    nombres = []
    for n in _NOMBRES_ASCII_ALIAS.get(cp, ()):
        nombres.append(n)
    if cp in _NOMBRES_ASCII:
        p = _NOMBRES_ASCII[cp]
        if p not in nombres:
            nombres.append(p)
    return nombres


def unicode_de_nombre(nombre):
    """Punto de código Unicode de un nombre AGL conocido (o None)."""
    if nombre is None:
        return None
    if isinstance(nombre, (bytes, bytearray)):
        nombre = bytes(nombre).decode('latin-1', 'replace')
    nombre = str(nombre).lstrip('/')
    return _NOMBRE_A_UNICODE.get(nombre)


def parsear_differences(valor):
    """`/Differences` de PDF → dict `{codigo: nombre}`.

    Acepta una lista plana `[65 /A 66 /box]` (códigos y nombres alternados,
    con el contador de códigos avanzando) o un dict ya hecho `{65: 'A'}`.
    """
    if not valor:
        return {}
    if isinstance(valor, dict):
        salida = {}
        for k, v in valor.items():
            if isinstance(v, (bytes, bytearray)):
                v = bytes(v).decode('latin-1', 'replace')
            if isinstance(v, str):
                v = v.lstrip('/')
            salida[int(k)] = v
        return salida
    salida = {}
    actual = None
    for el in valor:
        if isinstance(el, bool):
            continue
        if isinstance(el, (int, float)):
            actual = int(el)
            continue
        if isinstance(el, str):
            if el.startswith('/'):
                s = el[1:]
            else:
                s = el
            # Un nombre PDF puede empezar por '/' ya quitado por el parser.
            if isinstance(el, bytes):
                s = el.lstrip(b'/').decode('latin-1', 'replace')
            if actual is not None:
                salida[actual] = s
                actual += 1
        elif isinstance(el, (bytes, bytearray)):
            s = bytes(el).lstrip(b'/').decode('latin-1', 'replace')
            if actual is not None:
                salida[actual] = s
                actual += 1
    return salida


class FuentePDF:
    """Fuente de PDF (simple o CID) con programa vectorial embebido.

    Ver el docstring del módulo para la lista completa de atributos y
    métodos.  `programa` puede ser `None` (fuente sin contornos: se usan solo
    las métricas y el sustituto 8x8 de `fuentes.py`).
    """

    def __init__(self, programa=None, nombre='F1', basefont='', tipo='simple',
                 metricas=None, encoding='WinAnsiEncoding', diferencias=None,
                 mapa_cid=None, subtipo_programa='', identidad=None,
                 cmap=None, vertical=None, to_unicode=None):
        self.programa = programa
        self.nombre = nombre
        self.basefont = basefont or ''
        self.tipo = 'cid' if tipo == 'cid' else 'simple'
        self.subtipo_programa = subtipo_programa
        self.encoding = encoding
        self.cmap = cmap
        self.vertical = bool(vertical) if vertical is not None else bool(
            getattr(cmap, 'vertical', False))
        self.to_unicode = to_unicode
        self.cmap_faltante = None
        self.diferencias = parsear_differences(diferencias)
        self.identidad = identidad if identidad is not None else id(self)
        if metricas is None:
            if self.tipo == 'cid':
                metricas = MetricasCID()
            else:
                metricas = MetricasSimples()
        self.metricas = metricas
        self._mapa_explicito = mapa_cid is not None
        self.mapa_cid = (MapaCIDaGID.desde(mapa_cid)
                         if mapa_cid is not None
                         else MapaCIDaGID.identidad_mapa())
        self._tabla_enc = None
        self._tabla_enc_cargada = False

    # -- compatibilidad con texto.Fuente -----------------------------------
    @property
    def primeros(self):
        if self.tipo != 'cid' and isinstance(self.metricas, MetricasSimples):
            return self.metricas.first_char
        return 0

    @property
    def widths(self):
        if self.tipo != 'cid' and isinstance(self.metricas, MetricasSimples):
            return self.metricas.widths
        return None

    @property
    def missing_width(self):
        if self.tipo != 'cid' and isinstance(self.metricas, MetricasSimples):
            return self.metricas.missing_width
        return 0

    @property
    def dw(self):
        if isinstance(self.metricas, MetricasCID):
            return self.metricas.DW
        return 1000

    @property
    def anchos_cid(self):
        if isinstance(self.metricas, MetricasCID):
            return self.metricas
        return None

    @property
    def tamano_bytes(self):
        return 2 if self.tipo == 'cid' else 1

    @property
    def unidades_em(self):
        if self.programa is not None:
            return getattr(self.programa, 'unidades_em', 1000)
        return 1000

    def como_fuente_texto(self):
        """Devuelve `self`, duck-compatible con `texto.Fuente`."""
        return self

    # -- decodificación PDF -------------------------------------------------
    def _tabla_encoding(self):
        if not self._tabla_enc_cargada:
            self._tabla_enc = _tabla_encoding(self.encoding)
            self._tabla_enc_cargada = True
        return self._tabla_enc

    def _unicode_de_codigo(self, codigo):
        t = self._tabla_encoding()
        if t is None:
            return None
        if 0 <= codigo < len(t):
            return t[codigo]
        return None

    def decodificar(self, datos):
        """Bytes de una cadena PDF → lista de códigos (o CIDs en Type0).

        Simple: un byte = un código 0..255.  CID: si hay ``cmap`` (CMap
        embebido/predefinido, con códigos de 1 a 4 bytes y ``usecmap``) se
        segmenta y mapea con él; sin ``cmap``, Identity de dos bytes
        big-endian (el byte impar final se ignora).
        """
        if isinstance(datos, str):
            datos = datos.encode('latin-1', 'replace')
        elif isinstance(datos, memoryview):
            datos = bytes(datos)
        if self.tipo == 'cid':
            if self.cmap is not None:
                return self.cmap.decodificar_cids(datos)
            return [(datos[i] << 8) | datos[i + 1]
                    for i in range(0, len(datos) - 1, 2)]
        return list(datos)

    def ancho_vertical(self, cid):
        """`/W2`/`/DW2`: `(w1y, vx, vy)` del CID."""
        m = self.metricas
        if isinstance(m, MetricasCID):
            return m.ancho_vertical(cid)
        return (880.0, 0.0, -1000.0)

    def metricas_vertical(self, cid):
        return self.ancho_vertical(cid)

    def avance_vertical(self, cid):
        return self.ancho_vertical(cid)[0]

    def posicion_vertical(self, cid):
        _, vx, vy = self.ancho_vertical(cid)
        return (vx, vy)

    def avances(self, datos, vertical=False):
        cids = self.decodificar(datos)
        if vertical:
            return [self.ancho_vertical(c) for c in cids]
        return [self.ancho(c) for c in cids]

    def mapear_codigos(self, datos):
        """Bytes -> lista de ``(codigo, nbytes, cid)`` (Identity o cmap)."""
        if isinstance(datos, str):
            datos = datos.encode('latin-1', 'replace')
        if self.tipo != 'cid':
            return [(int(b), 1, int(b)) for b in datos]
        if self.cmap is not None:
            return self.cmap.mapear_codigos(datos)
        return [(int.from_bytes(datos[i:i + 2], 'big'), 2,
                 int.from_bytes(datos[i:i + 2], 'big'))
                for i in range(0, len(datos) - 1, 2)]

    def decodificar_detallado(self, datos):
        out = []
        for code, n, cid in self.mapear_codigos(datos):
            w1y, vx, vy = self.ancho_vertical(cid)
            out.append({
                'codigo': int(code), 'nbytes': int(n),
                'bytes': int(code).to_bytes(int(n), 'big'),
                'cid': int(cid), 'gid': int(self.gid_de_cid(cid)),
                'ancho': self.ancho(cid), 'ancho_vertical': w1y,
                'w1y': w1y, 'vx': vx, 'vy': vy,
                'posicion': (vx, vy),
            })
        return out

    def seleccionar_gid(self, cid):
        return self.gid_de_cid(cid)

    def seleccionar_glifo(self, cid):
        return self.glifo(cid)

    def texto_unicode(self, datos):
        if isinstance(datos, str):
            datos = datos.encode('latin-1', 'replace')
        if self.to_unicode is not None:
            return self.to_unicode.decodificar(datos)
        if self.tipo == 'cid':
            return ''.join(
                chr(c) if 0 <= c <= 0x10FFFF and not 0xD800 <= c <= 0xDFFF
                else '\ufffd' for c in self.decodificar(datos))
        return bytes(datos).decode('latin-1', 'replace')

    def unicode_codigo(self, codigo):
        if self.to_unicode is not None:
            for n in getattr(self.to_unicode, 'longitudes', lambda: [2])():
                s = self.to_unicode.texto(codigo, n)
                if s is not None:
                    return s
        if 0 <= int(codigo) <= 0x10FFFF and not 0xD800 <= int(codigo) <= 0xDFFF:
            return chr(int(codigo))
        return '\ufffd'

    def gid_de_cid(self, cid):
        """CID → GID (usa `CIDToGIDMap` o el charset del CFF si procede)."""
        cid = int(cid)
        prog = self.programa
        if hasattr(prog, 'gid_de_cid'):
            if self._mapa_explicito and not self.mapa_cid.identidad:
                return self.mapa_cid.gid(cid)
            return prog.gid_de_cid(cid)
        if self.mapa_cid is not None:
            return self.mapa_cid.gid(cid)
        return cid

    def gid_de_codigo(self, codigo):
        """Código (simple 0..255) o CID (fuente CID) → GID."""
        codigo = int(codigo)
        if self.tipo == 'cid':
            return self.gid_de_cid(codigo)
        prog = self.programa
        if prog is None:
            return 0
        dif = self.diferencias.get(codigo)
        if dif is not None:
            if isinstance(dif, bool):
                return int(dif)
            if isinstance(dif, int):
                return dif
            nombre = str(dif).lstrip('/')
            if hasattr(prog, 'gid_de_nombre'):
                gid = prog.gid_de_nombre(nombre)
                if gid is not None:
                    return gid
            if hasattr(prog, 'gid_de_unicode'):
                cp = unicode_de_nombre(nombre)
                if cp is not None:
                    return prog.gid_de_unicode(cp)
            return 0
        if hasattr(prog, 'gid_de_unicode'):
            cp = self._unicode_de_codigo(codigo)
            if cp is not None:
                gid = prog.gid_de_unicode(cp)
                if gid:
                    return gid
        if hasattr(prog, 'gid_de_nombre'):
            cp = self._unicode_de_codigo(codigo)
            if cp is not None:
                for nombre in nombres_de_unicode(cp):
                    gid = prog.gid_de_nombre(nombre)
                    if gid is not None:
                        return gid
            if hasattr(prog, 'gid_de_codigo_builtin'):
                gid = prog.gid_de_codigo_builtin(codigo)
                if gid:
                    return gid
        return 0

    def ancho(self, codigo):
        """Ancho en milésimas de em: `/Widths`/`/W`/`/DW`; si faltan, la fuente."""
        m = self.metricas
        if m is not None:
            w = m.ancho(codigo)
            if w is not None:
                return w
        prog = self.programa
        if prog is not None:
            if self.tipo == 'cid':
                gid = self.gid_de_cid(codigo)
            else:
                gid = self.gid_de_codigo(codigo)
            try:
                av = prog.avance_gid(gid)
            except Exception:
                av = 0
            if av:
                return _numero(av * 1000.0 / float(self.unidades_em))
        if isinstance(m, MetricasSimples):
            return m.missing_width
        return 0

    def contorno_gid(self, gid):
        if self.programa is None:
            return []
        return self.programa.contorno_gid(gid)

    def contorno_codigo(self, codigo):
        return self.contorno_gid(self.gid_de_codigo(codigo))

    def outline(self, gid):
        return self.contorno_gid(gid)

    def rasterizar_gid(self, gid, ppem, subx=0.0, suby=0.0, **kw):
        """Rasteriza directamente el GID (no pasa por la caché)."""
        return rasterizar_contorno(self.contorno_gid(gid), self.unidades_em,
                                   ppem, subx=subx, suby=suby, **kw)

    def rasterizar(self, codigo, ppem, subx=0.0, suby=0.0, **kw):
        """Rasteriza el glifo del código PDF (simple) o CID (fuente CID)."""
        gid = self.gid_de_codigo(codigo)
        return self.rasterizar_gid(gid, ppem, subx=subx, suby=suby, **kw)

    # -- compatibilidad 8x8 con texto.Fuente --------------------------------
    def proveedor_glifo(self, codigo):
        """8 filas 8x8 (bit x = columna, bit 0 izquierda) del glifo incrustado.

        Es el adaptador para el camino bitmap de `texto.py`: rasteriza el
        contorno del glifo a 8 px (binario) y lo coloca en la celda 8x8 con la
        línea base en la fila 6 (como `fuentes.py`).  Para el camino escalable
        usar `rasterizar`/`CacheGlifos`, no esto.
        """
        try:
            gid = self.gid_de_codigo(codigo)
            cont = self.contorno_gid(gid) if self.programa is not None else []
            if not cont:
                return (0,) * 8
            masc = rasterizar_contorno(cont, self.unidades_em, 8.0,
                                       modo='binario', aa=True, muestras=4)
            filas = [0] * 8
            if masc.ancho <= 0 or masc.alto <= 0:
                return tuple(filas)
            for iy in range(masc.alto):
                fila = 6 + masc.arriba + iy
                if not (0 <= fila < 8):
                    continue
                bits = 0
                base = iy * masc.ancho
                for ix in range(masc.ancho):
                    if masc.datos[base + ix] >= 128:
                        col = masc.izquierda + ix
                        if 0 <= col < 8:
                            bits |= 1 << col
                filas[fila] = bits
            return tuple(filas)
        except (ErrorFuente, ValueError, IndexError):
            return (0,) * 8

    def glifo(self, codigo):
        return self.proveedor_glifo(codigo)


def construir_fuente_simple(programa, nombre='F1', basefont='', first_char=0,
                            widths=None, missing_width=0,
                            encoding='WinAnsiEncoding', diferencias=None,
                            last_char=None, subtipo_programa='', identidad=None):
    """Atajo para construir una `FuentePDF` simple con `/Widths`."""
    metricas = MetricasSimples(first_char, widths, missing_width, last_char)
    return FuentePDF(programa=programa, nombre=nombre, basefont=basefont,
                     tipo='simple', metricas=metricas, encoding=encoding,
                     diferencias=diferencias, subtipo_programa=subtipo_programa,
                     identidad=identidad)


def construir_fuente_cid(programa, nombre='F1', basefont='', W=None, DW=1000,
                         cid_to_gid=None, encoding_cmap='Identity-H',
                         subtipo_programa='', identidad=None, W2=None,
                         DW2=None, to_unicode=None, cmap=None,
                         directorio_cmap=None):
    """Atajo para construir una `FuentePDF` CID (`/W`, `/DW`, `/W2`, `/DW2`).

    ``encoding_cmap``/``cmap`` aceptan nombre predefinido, texto/bytes de un
    CMap embebido o una instancia de ``CMap`` (``fuentes_type1``).
    """
    metricas = MetricasCID(W, DW, W2=W2, DW2=DW2)
    if cmap is None:
        try:
            import fuentes_type1 as _ft1
            cmap, faltante = _ft1.cmap_desde_valor(
                encoding_cmap, directorio_cmap=directorio_cmap,
                estricto=False)
        except Exception:
            cmap, faltante = None, None
    vertical = bool(getattr(cmap, 'vertical', False) or
                    (isinstance(encoding_cmap, str) and
                     encoding_cmap.strip().lstrip('/').endswith('-V')))
    f = FuentePDF(programa=programa, nombre=nombre, basefont=basefont,
                  tipo='cid', metricas=metricas, encoding=encoding_cmap,
                  mapa_cid=cid_to_gid, subtipo_programa=subtipo_programa,
                  identidad=identidad, cmap=cmap, vertical=vertical,
                  to_unicode=to_unicode)
    f.cmap_faltante = locals().get('faltante')
    return f


# ---------------------------------------------------------------------------
# Carga de una fuente desde un PDF (interfaz de pdfparse.ResolvedorRecursos)
# ---------------------------------------------------------------------------

def _resolver_valor(resolver, obj):
    if resolver is not None and hasattr(resolver, 'resolver'):
        try:
            return resolver.resolver(obj)
        except Exception:
            return obj
    return obj


def _resolver_dic(resolver, obj):
    obj = _resolver_valor(resolver, obj)
    if resolver is not None and hasattr(resolver, 'diccionario'):
        try:
            d = resolver.diccionario(obj)
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return obj if isinstance(obj, dict) else {}


def _datos_stream_pdf(resolver, obj):
    if resolver is not None and hasattr(resolver, 'datos_stream'):
        try:
            datos = resolver.datos_stream(obj)
            if isinstance(datos, (bytes, bytearray)):
                return bytes(datos)
        except Exception:
            pass
    obj = _resolver_valor(resolver, obj)
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return bytes(obj)
    if hasattr(obj, 'datos'):
        d = obj.datos
        if callable(d):
            d = d()
        if isinstance(d, (bytes, bytearray, memoryview)):
            return bytes(d)
    if isinstance(obj, dict):
        for k in ('datos', 'data', '__stream__', '/Stream', 'stream',
                  b'datos', b'data'):
            if k in obj:
                d = obj[k]
                if callable(d):
                    d = d()
                if isinstance(d, (bytes, bytearray, memoryview)):
                    return bytes(d)
                if isinstance(d, str):
                    return d.encode('latin-1', 'replace')
    return b''


def _texto_pdf(valor, defecto=''):
    if valor is None:
        return defecto
    s = str(valor)
    return s.lstrip('/')


def _campo_pdf(d, nombre, defecto=None):
    """Lee `nombre` de un diccionario PDF con o sin '/' inicial."""
    if not isinstance(d, dict):
        return defecto
    base = nombre[1:] if nombre.startswith('/') else nombre
    for k in (nombre, '/' + base, base,
              b'/' + base.encode(), base.encode()):
        if k in d:
            return d[k]
    return defecto


def cargar_fuente_pdf(resolver, obj_fuente):
    """Construye una `FuentePDF` desde un diccionario de fuente PDF.

    `resolver` debe exponer `resolver(obj)`, `diccionario(obj)` y
    `datos_stream(obj)` como `pdfparse.ResolvedorRecursos`.  `obj_fuente`
    puede ser el diccionario ya resuelto, una `ReferenciaPDF` o el nombre de
    recurso resuelto por el llamador.  Soporta `/TrueType`/`/Type1`
    (`/FontFile2`/`/FontFile3`) y `/Type0` → `/CIDFontType2`/`/CIDFontType0`
    con `/Encoding` CMap (nombre predefinido, Identity-H/V o CMap embebido
    con longitudes variables y ``usecmap``), `/W`/`/DW`, `/W2`/`/DW2`
    verticales, `/CIDToGIDMap` y `/ToUnicode` (ligaduras incluidas).  Los
    CMaps CJK predefinidos se cargan en runtime desde
    ``fuentes_type1.cargar_cmap_predefinido``; si faltan se degrada a
    Identity-H/V y se anota ``cmap_faltante``.
    """
    dic = _resolver_dic(resolver, obj_fuente)
    subtipo_pdf = _texto_pdf(_campo_pdf(dic, 'Subtype'))
    basefont = _texto_pdf(_campo_pdf(dic, 'BaseFont'))
    nombre = basefont.split('+')[-1] if basefont else 'F1'

    def _cargar_programa(descriptor):
        for clave, pista in (('FontFile2', 'FontFile2'),
                             ('FontFile3', 'FontFile3')):
            flujo = _campo_pdf(descriptor, clave)
            if flujo is not None:
                datos = _datos_stream_pdf(resolver, flujo)
                if not datos:
                    continue
                sub = pista
                if clave == 'FontFile3':
                    obj = _resolver_valor(resolver, flujo)
                    fdict = _resolver_dic(resolver, obj)
                    sub = _texto_pdf(_campo_pdf(fdict, 'Subtype'), 'Type1C')
                return cargar_fontfile(datos, sub), sub
        return None, ''

    if subtipo_pdf == 'Type0':
        hijos = _resolver_valor(resolver,
                                _campo_pdf(dic, 'DescendantFonts'))
        cid_dic = {}
        if isinstance(hijos, (list, tuple)) and hijos:
            cid_dic = _resolver_dic(resolver, hijos[0])
        elif isinstance(hijos, dict):
            cid_dic = _resolver_dic(resolver, hijos)
        desc = _resolver_dic(resolver,
                             _campo_pdf(cid_dic, 'FontDescriptor'))
        programa, subprog = _cargar_programa(desc)
        W = _resolver_valor(resolver, _campo_pdf(cid_dic, 'W'))
        if not isinstance(W, (list, tuple)):
            W = None
        DW = _resolver_valor(resolver, _campo_pdf(cid_dic, 'DW'))
        if DW is None:
            DW = 1000
        W2 = _resolver_valor(resolver, _campo_pdf(cid_dic, 'W2'))
        if not isinstance(W2, (list, tuple)):
            W2 = None
        DW2 = _resolver_valor(resolver, _campo_pdf(cid_dic, 'DW2'))
        if not isinstance(DW2, (list, tuple)) or len(DW2) < 2:
            DW2 = None
        cidmap = _campo_pdf(cid_dic, 'CIDToGIDMap')
        mapa = None
        if cidmap is not None:
            res_cid = _resolver_valor(resolver, cidmap)
            if isinstance(res_cid, str):
                if _texto_pdf(res_cid) == 'Identity':
                    mapa = None  # identidad por defecto
                else:
                    mapa = None
            elif isinstance(res_cid, (bytes, bytearray, list, tuple)):
                mapa = MapaCIDaGID.desde(res_cid)
            elif hasattr(res_cid, 'datos') or isinstance(res_cid, dict):
                datos = _datos_stream_pdf(resolver, cidmap)
                if datos:
                    mapa = MapaCIDaGID.desde(datos)
        # CMap de codificación (nombre predefinido o embebido/stream).
        cmap = None
        cmap_faltante = None
        try:
            import fuentes_type1 as _ft1
            enc_obj = _resolver_valor(resolver, _campo_pdf(dic, 'Encoding'))
            valor_enc = enc_obj
            if enc_obj is not None and not isinstance(
                    enc_obj, (str, bytes, bytearray, memoryview)):
                datos_enc = _datos_stream_pdf(resolver, enc_obj)
                if datos_enc:
                    valor_enc = datos_enc
                elif isinstance(enc_obj, dict) and (
                        'CMapName' in enc_obj or '/CMapName' in enc_obj):
                    # Diccionario de stream sin datos directos: no hay cuerpo
                    # CMap; se trata como nombre desconocido/Identity.
                    valor_enc = None
            if valor_enc is None:
                valor_enc = 'Identity-H'
            cmap, cmap_faltante = _ft1.cmap_desde_valor(
                valor_enc, estricto=False)
        except Exception:
            cmap = None
        enc = _texto_pdf(dic.get('Encoding'))
        if not enc or enc.startswith('<<') or enc.startswith('{'):
            enc = getattr(cmap, 'nombre', '') or 'Identity-H'
        to_unicode = None
        try:
            tu_obj = _resolver_valor(resolver, _campo_pdf(dic, 'ToUnicode'))
            if tu_obj is not None:
                datos_tu = _datos_stream_pdf(resolver, _campo_pdf(dic, 'ToUnicode'))
                if datos_tu:
                    import fuentes_type1 as _ft1
                    to_unicode = _ft1.CMapUnicode.parse(datos_tu)
        except Exception:
            to_unicode = None
        metricas = MetricasCID(W, DW, W2=W2, DW2=DW2)
        f = FuentePDF(programa=programa, nombre=nombre, basefont=basefont,
                      tipo='cid', metricas=metricas, encoding=enc,
                      mapa_cid=mapa, subtipo_programa=subprog or subtipo_pdf,
                      cmap=cmap, vertical=getattr(cmap, 'vertical', False),
                      to_unicode=to_unicode)
        f.cmap_faltante = cmap_faltante
        return f

    # Fuente simple
    desc = _resolver_dic(resolver, _campo_pdf(dic, 'FontDescriptor'))
    programa, subprog = _cargar_programa(desc)
    first = _resolver_valor(resolver, _campo_pdf(dic, 'FirstChar'))
    try:
        first = int(first) if first is not None else 0
    except (TypeError, ValueError):
        first = 0
    widths = _resolver_valor(resolver, _campo_pdf(dic, 'Widths'))
    if not isinstance(widths, (list, tuple)):
        widths = None
    else:
        anchos = []
        for w in widths:
            try:
                anchos.append(_numero(_resolver_valor(resolver, w)))
            except (TypeError, ValueError):
                anchos.append(0)
        widths = anchos
    missing = _resolver_valor(resolver, _campo_pdf(desc, 'MissingWidth'))
    try:
        missing = _numero(missing) if missing is not None else 0
    except (TypeError, ValueError):
        missing = 0
    enc_obj = _resolver_valor(resolver, _campo_pdf(dic, 'Encoding'))
    encoding = 'StandardEncoding'
    diferencias = None
    if isinstance(enc_obj, str):
        encoding = _texto_pdf(enc_obj)
    elif isinstance(enc_obj, dict):
        if enc_obj.get('BaseEncoding') is not None:
            encoding = _texto_pdf(enc_obj.get('BaseEncoding'))
        difs = _resolver_valor(resolver, enc_obj.get('Differences'))
        if isinstance(difs, (list, tuple, dict)):
            diferencias = parsear_differences(difs)
    return FuentePDF(programa=programa, nombre=nombre, basefont=basefont,
                     tipo='simple',
                     metricas=MetricasSimples(first, widths, missing),
                     encoding=encoding, diferencias=diferencias,
                     subtipo_programa=subprog or subtipo_pdf)


# ---------------------------------------------------------------------------
# Interfaz para el emisor BF
# ---------------------------------------------------------------------------

BF_RANURAS_CACHE = 256
BF_MAX_GLIFO = 64
BF_PIXELES_POR_CELDA = 16       # 16 nibbles de cobertura por celda de 64 bits
BF_CELDAS_POR_FILA = 4          # 64 px / 16 = 4 celdas por fila en ranura máxima
BF_CELDAS_POR_RANURA = BF_CELDAS_POR_FILA * BF_MAX_GLIFO  # 256 celdas
BF_PPEM_DEN = 16                # cuantización de ppem: 1/16 px
BF_SUBPIXEL_DEN = 4             # cuantización de subx/suby: 1/4 px
BF_SESGO_PIXEL = 512            # sesgo para comparaciones sin signo (texto.py)

DISENO_BF = r"""
Contrato de datos y bajada a Brainfuck del texto vectorial (SOTA §4.5-4.6)
===========================================================================

1. Lo que ya está implementado aquí y es el oráculo exacto de Python
---------------------------------------------------------------------
- `Mascara` y `CacheGlifos` producen máscaras de cobertura cuantizadas a
  ppem 1/16 px y subpíxel 1/4 px, con la clave
  `(fuente, gid, ppem16, qx, qy)` (`CacheGlifos.clave` para Python y
  `EmisorMascaraBF.clave_bf` con enteros compactos).
- `Mascara.celdas_64('nibbles')` (o `empaquetar_nibbles(palabras_por_fila)`)
  da exactamente el layout uint64 de la caché BF: cada fila son
  `ceil(ancho/16)` celdas (4 fijas si se pide `palabras_por_fila=4` para la
  ranura máxima de 64x64); el nibble `x%16` de una celda ocupa los bits
  `4*(x%16)`, con cobertura 0..15 (0 = fondo, 15 = tinta llena), y la fila 0
  es la de arriba.  Es el mismo `empaquetar_nibbles` de `texto.py`.
- `Mascara.a_spans(umbral)` da runs `(x0, x1, valor)` de cobertura igual por
  fila para un blit de referencia o para volcar spans constantes.
- `EmisorMascaraBF.preparar(fuente, gid, ppem, subx, suby)` rinde un
  diccionario con `clave` entera, `ancho`, `alto`, `izquierda`, `arriba`
  (sesgados con `BF_SESGO_PIXEL` si se quiere para comparaciones de página),
  `palabras_por_fila`, `empaquetado` y `celdas` (lista de uint64).
  `EmisorMascaraBF.escribir(b, base, mascara)` / `escribir_mascara_bf` las
  escriben en la cinta con `b.set(base+i, palabra)` (bfasm.BF).
- El blit BF de una máscara ya materializada usa el mismo idioma que el
  lector v0.13: por fila, `word = mask[base_fila + (x>>4)]`, salto SWAR con
  `haszero_nibble`/runs de nibbles no nulos (`texto.py`), y mezcla por píxel
  `dst = lane((dst*(16-a) + rgb*a) >> 4)` con el framebuffer de celdas RGB
  empaquetadas y bits de guarda por carril (SOTA §4.6).  El caso `a==15`
  copia `rgb` directo; `a==0` se salta con los runs.  El avance horizontal
  no depende de la máscara: sale siempre de `/Widths`/`/W`/`/DW`/AFM.

2. Caché en la cinta BF
-----------------------
- `BF_RANURAS_CACHE=256` ranuras de 64x64 px a 4 bits = 4 celdas por fila *
  64 filas = 256 celdas por ranura; 65.536 celdas en total (~512 KiB de cinta).
- Metadatos por ranura en arrays paralelos (una celda por campo): clave
  compacta (`id_fuente`, `gid`, `ppem16`, `qx`, `qy`), `ancho`, `alto`,
  `izquierda` (sesgada), `arriba` (sesgada) y `valida`.  Hash directo
  `h = mix(clave) % 256`; si `valida[h] && clave[h]==clave_nueva` es acierto
  (blit); si no, se rasteriza el contorno y se sobrescribe la ranura.  Si el
  glifo excede 64x64 se rasteriza y se pinta al vuelo sin guardar, jamás se
  omite.  El color no forma parte de la clave.
- El blit recibe `pen_x`, `pen_y` en coma fija; `x0 = entero(pen_x) +
  izquierda`, `y0 = entero(pen_y) + arriba`; los trozos de fila fuera de
  página se recortan con comparaciones de sesgo (`BF_SESGO_PIXEL`).

3. Generación BF de la máscara en tiempo de compilación (fuentes constantes)
---------------------------------------------------------------------------
Para glifos cuyos contornos ya están en la cinta como constantes (p. ej.
la sustitución Helvetica incorporada) el emisor Python puede usar este
módulo para volcar la máscara exacta a la cinta:
  `desc = EmisorMascaraBF().preparar(fuente, gid, ppem, subx, suby)`
  `escribir_mascara_bf(b, base, ...)`
Los contornos se aplanan en Python (`contorno_a_poligonos`) o en BF; la
máscara resultante es idéntica bit a bit a `desc['celdas']`.  Para tamaños
variables en ejecución (rótulos con tamaño variable), el contorno debe
estar en la cinta y el BF debe escalarlo y rasterizarlo:

  a) Puntos en cinta en unidades de glifo (constantes), y `ppem16` en una
     celda dinámica (cuantizado a 1/16 px).  Transformar con coma fija:
     `u = (x * ppem16) // (16 * unidades_em)` (redondeo mitad hacia arriba)
     y `v = -(y * ppem16) // (16 * unidades_em)`; para subx/suby añadir
     `qx/4`, `qy/4` como fracción de píxel (se implementa multiplicando por
     4 y trabajando en cuartos de píxel, 26.6 o 16.16).
  b) Aplanar curvas: el emisor puede pre-subdividir cuadráticas/cúbicas en
     polilíneas en unidades de glifo (constantes), con la tolerancia de
     `rasterizar_contorno`; así BF solo transforma vértices de segmentos y
     no necesita aritmética de curvas en ejecución.  Los polígonos se
     guardan como pares de puntos consecutivos con cierre implícito.
  c) Relleno nonzero: para cada fila de píxel `iy` y cada subfila
     `s=0..3` (`y = y0 + iy + (s+0.5)/4`, en cuartos de píxel) recorrer los
     lados, calcular cortes `x` con la regla semiabierta (`y0 <= y < y1`) y
     su dirección (+1/-1); ordenar los cruces por `x`, acumular winding y
     emitir intervalos donde `w != 0`.  La cobertura horizontal es el
     solapamiento entero entre `[xa,xb]` y `[ix,ix+1]` (en 1/16 de píxel),
     sumando por subfila y normalizando a nibble 0..15 (equivalente exacto
     a la versión Python para coordenadas que la aritmética fija reproduce;
     el oráculo de validación es `Mascara.celdas_64('nibbles')`).
  d) Guardar la rejilla resultante en la ranura de caché con el formato del
     punto 1 y hacer el blit del punto 4.  Si `ancho>64` o `alto>64`, el
     bucle escribe directamente en el framebuffer (mismo código de relleno
     con `x0/y0` reales) sin pasar por la caché.

4. Generación BF de un glifo por máscara precalculada (máscara constante)
------------------------------------------------------------------------
Cuando el emisor conoce en tiempo de compilación el glifo y el tamaño (por
ejemplo tablas de sustitución o pruebas), `Mascara.a_spans` permite emitir
una lista constante de `(x0, x1, valor)` por fila y un bucle BF de blit sin
parser de fuentes ni rasterizador: es el camino más corto para conectar con
`PintorGlifoBF`/`texto.py` y sirve de prueba de integración del blit.

5. Límites y racionalidad BF
----------------------------
- No se implementa hinting TrueType/CFF ni subpíxel RGB/LCD; antialias gris
  de 4 bits (16 niveles) por defecto, 8 bits opcional si se cambia a una
  máscara de bytes y mezcla /256.
- El coste por glifo nuevo (fallo de caché) es el del relleno por scanlines;
  el coste por aparición (acierto) es el de los runs no nulos de la máscara
  (SWAR salta nibbles/celdas a cero), nunca O(píxeles de página).
- El texto subpíxel diminuto (ppem < ~0.75 px) puede sustituirse por
  `cobertura de tinta * área del bbox` en el emisor BF sin rasterizar; la
  máscara exacta de este módulo sirve para calibrar esa densidad.
- El parser de sfnt/CFF en BF queda fuera de esta entrega: este módulo deja
  el modelo Python completo y el contrato de máscaras/claves para portarlo.
"""


class EmisorMascaraBF:
    """Fachada del emisor BF sobre el modelo Python de máscaras.

    Ver `DISENO_BF`.  `preparar` cuantiza igual que `CacheGlifos` y devuelve
    metadatos + celdas uint64; `escribir` las vuelca en la cinta con
    `bfasm.BF.set`.  El emisor BF de glifos en tiempo de ejecución debe
    reproducir exactamente `celdas` para las mismas `(ppem, subx, suby)`
    cuantizadas.
    """

    def __init__(self, modo='4bits', ranuras=BF_RANURAS_CACHE,
                 maximo=BF_MAX_GLIFO, aa=True, muestras=4):
        if modo not in ('4bits', 'gris', 'binario'):
            raise ValueError("modo debe ser '4bits', 'gris' o 'binario'")
        self.modo = modo
        self.ranuras = int(ranuras)
        self.maximo = int(maximo)
        self.aa = aa
        self.muestras = muestras

    def clave_bf(self, fuente, gid, ppem, subx=0.0, suby=0.0):
        """Clave entera compacta `(id_fuente, gid, ppem16, qx, qy)`."""
        pq, sx, sy = CacheGlifos.cuantizar(ppem, subx, suby)
        ident = getattr(fuente, 'identidad', None)
        if ident is None:
            ident = id(fuente)
        return (int(ident), int(gid), int(round(pq * 16.0)),
                int(round(sx * 4.0)) % 4, int(round(sy * 4.0)) % 4)

    def preparar(self, fuente, gid, ppem, subx=0.0, suby=0.0, contorno=None):
        """Rasteriza `(fuente, gid)` como lo haría el emisor BF y describe
        la máscara con metadatos y celdas uint64 listas para la cinta."""
        gid = int(gid)
        pq, sx, sy = CacheGlifos.cuantizar(ppem, subx, suby)
        if contorno is None:
            contorno = fuente.contorno_gid(gid)
        unidades = getattr(fuente, 'unidades_em', 1000)
        modo = self.modo
        if modo not in ('4bits', 'gris', 'binario'):
            modo = '4bits'
        masc = rasterizar_contorno(contorno, unidades, pq, subx=sx, suby=sy,
                                   modo=modo, aa=self.aa,
                                   muestras=self.muestras)
        return self.descripcion(masc, fuente=fuente, gid=gid, ppem=pq,
                                subx=sx, suby=sy)

    def descripcion(self, mascara, fuente=None, gid=None, ppem=None,
                    subx=None, suby=None):
        """Diccionario de metadatos + `celdas` para una `Mascara` ya hecha."""
        empaquetado = 'bits' if mascara.modo == 'binario' else 'nibbles'
        if empaquetado == 'bits':
            palabras_por_fila = (mascara.ancho + 63) // 64 if mascara.ancho else 0
        else:
            palabras_por_fila = (mascara.ancho + 15) // 16 if mascara.ancho else 0
        celdas = mascara.celdas_64(empaquetado)
        desc = {
            'clave': (self.clave_bf(fuente, gid, ppem, subx, suby)
                      if fuente is not None and gid is not None
                      and ppem is not None else None),
            'modo': mascara.modo,
            'ancho': mascara.ancho,
            'alto': mascara.alto,
            'izquierda': mascara.izquierda,
            'arriba': mascara.arriba,
            'izquierda_sesgada': mascara.izquierda + BF_SESGO_PIXEL,
            'arriba_sesgada': mascara.arriba + BF_SESGO_PIXEL,
            'palabras_por_fila': palabras_por_fila,
            'pixeles_por_celda': (64 if empaquetado == 'bits'
                                  else BF_PIXELES_POR_CELDA),
            'empaquetado': empaquetado,
            'celdas': celdas,
            'spans': mascara.a_spans(0),
        }
        return desc

    def escribir(self, b, base, mascara):
        """Escribe `mascara` en la cinta BF desde `base`; devuelve el número
        de celdas escritas."""
        return escribir_mascara_bf(b, base, mascara,
                                   empaquetado=('bits'
                                                if mascara.modo == 'binario'
                                                else 'nibbles'))

    def diseno(self):
        return DISENO_BF


def escribir_mascara_bf(b, base, mascara, empaquetado=None):
    """Vuelca las celdas uint64 de `mascara` en la cinta a partir de `base`.

    Usa `b.set(base+i, palabra)` (compatible con `bfasm.BF`).  Devuelve el
    número de celdas escritas.  El layout por defecto es 16 nibbles por
    celda para máscaras gris/4bits y 64 bits por celda para binarias; puede
    forzarse `empaquetado='nibbles'|'bits'`.
    """
    if empaquetado is None:
        empaquetado = 'bits' if mascara.modo == 'binario' else 'nibbles'
    celdas = mascara.celdas_64(empaquetado)
    for i, palabra in enumerate(celdas):
        b.set(base + i, palabra)
    return len(celdas)


# Alias en español/inglés cortos y documentados para conveniencia.
MascaraGlifo = Mascara
RasterizadorGlifo = rasterizar_contorno
CacheMascaras = CacheGlifos
leer_cmap = parsear_cmap

# Emisores Brainfuck reales (ver fuentes_bf.py): parser sfnt/CFF, glifo
# TrueType/Type 2, anchos /Widths//W//DW, mascara 8x8 y puente a glifos.py.
from fuentes_bf import (
    disposicion_fuentes_bf, escribir_fuente_en_cinta,
    emitir_fuente_sfnt_bf, emitir_fuente_cff_bf, emitir_glyph_bf,
    emitir_pintar_glyph_bf, PintorGlifoBF, emitir_ancho_simple_bf,
    emitir_ancho_cid_bf, emitir_ancho_gid_bf, emitir_ancho_gid_mil_bf,
    emitir_cmap4_gid_bf, emitir_cid_a_gid_bf, emitir_parsear_sfnt,
    emitir_parsear_cff, emitir_dict_cff, emitir_type2_gid,
    emitir_preparar_glyph_tt, emitir_rasterizar_8x8, DISENO_BF_FUENTES,
)


__all__ = [
    'disposicion_fuentes_bf', 'escribir_fuente_en_cinta',
    'emitir_fuente_sfnt_bf', 'emitir_fuente_cff_bf', 'emitir_glyph_bf',
    'emitir_pintar_glyph_bf', 'PintorGlifoBF', 'emitir_ancho_simple_bf',
    'emitir_ancho_cid_bf', 'emitir_ancho_gid_bf', 'emitir_ancho_gid_mil_bf',
    'emitir_cmap4_gid_bf', 'emitir_cid_a_gid_bf', 'emitir_parsear_sfnt',
    'emitir_parsear_cff', 'emitir_dict_cff', 'emitir_type2_gid',
    'emitir_preparar_glyph_tt', 'emitir_rasterizar_8x8',
    'DISENO_BF_FUENTES',
    'ErrorFuente', 'transformar_contorno', 'bbox_contorno',
    'contorno_a_poligonos', 'TablaCmap', 'parsear_cmap', 'leer_cmap',
    'FuenteSfnt', 'cargar_truetype', 'FuenteCFF', 'cargar_cff',
    'cargar_fontfile', 'cargar_programa', 'leer_fontfile',
    'Mascara', 'MascaraGlifo', 'rasterizar_contorno', 'RasterizadorGlifo',
    'pintar_mascara', 'pintar_codigo', 'CacheGlifos', 'CacheMascaras',
    'MetricasSimples', 'MetricasCID', 'MapaCIDaGID', 'parsear_differences',
    'nombres_de_unicode', 'unicode_de_nombre', 'FuentePDF',
    'construir_fuente_simple', 'construir_fuente_cid',
    'cargar_fuente_pdf',
    'BF_RANURAS_CACHE', 'BF_MAX_GLIFO', 'BF_PIXELES_POR_CELDA',
    'BF_CELDAS_POR_FILA', 'BF_CELDAS_POR_RANURA', 'BF_PPEM_DEN',
    'BF_SUBPIXEL_DEN', 'BF_SESGO_PIXEL', 'DISENO_BF', 'EmisorMascaraBF',
    'escribir_mascara_bf',
]
