"""Fuentes PDF embebidas Type1, Type0/CID y Type3: referencia Python + puente BF.

Este módulo implementa (solo biblioteca estándar) el modelo de referencia de
las fuentes embebidas que faltan en ``texto.py``/``fuentes_ttf.py``:

* **Type1** (``/FontFile``): parte clara + sección ``eexec`` cifrada (binaria o
  hexadecimal), ``CharStrings`` cifrados con ``lenIV``, subrutinas (``Subrs``),
  ``callsubr`` con sesgo Type 1, ``FontMatrix``/``FontBBox``/``Encoding`` del
  programa y el intérprete de charstrings (``hsbw``, ``rmoveto``, ``rlineto``,
  curvas, ``closepath``, ``endchar``, ``seac``, ``div``, flex de ``callothersubr``
  tolerado, etc.). Como extensión práctica, una fuente simple ``/Type1`` con
  ``/FontFile3 /Type1C`` (CFF) también se carga mediante ``FuenteCFFSimple``.
* **Type0 / CIDFontType0 / CIDFontType2** + **CMap**: ``Identity-H``/``-V``,
  CMaps embebidos con ``codespacerange`` de longitudes variables (1, 2, 4
  bytes y en general cualquier longitud), ``usecmap`` (resuelto con
  ``resolver`` o ``cargar_cmap_predefinido``), ``begincidrange``/
  ``begincidchar`` y ``/WMode`` vertical; ``/W``/``/DW``, ``/W2``/``/DW2``
  completos (``w1y, vx, vy`` con las dos formas de /W2) y vector de posición
  vertical ``v=(vx, vy)``; ``CIDToGIDMap`` (``/Identity`` o stream
  big-endian de uint16); ``ToUnicode`` con ``bfchar``/``bfrange``, arrays,
  ligaduras de varios puntos de código y pares sustitutos. ``CMaps_PREDEFINIDOS``
  / ``CMAPS_CJK`` describen los CMaps Adobe estándar (familia, recurso,
  WMode) y ``cargar_cmap_predefinido`` los carga en runtime desde
  ``CMAPS_REGISTRADOS`` o un directorio de CMaps (los ficheros de datos CJK
  no se incrustan). El contorno del descendiente TrueType (``/FontFile2``) se
  lee con un cargador ``glyf`` mínimo propio (``cargar_ttf``) y el de
  ``CIDFontType0`` con el cargador CFF/Type2 mínimo (``cargar_cff``).
* **Type3**: ejecuta cada procedimiento de ``/CharProcs`` con los operadores
  de contenido habituales (``d0/d1``, ``q/Q``, ``cm``, ``m/l/c/v/y/h/re``,
  relleno/trazo, colores básicos) aplicando ``/FontMatrix`` y ``/Encoding``
  (``/Differences``), con ``/Widths``. El ancho normalizado se expresa siempre
  en milésimas de em (1000 = 1 em).

Modelo de glifo y proveedor
---------------------------
``Glifo`` describe un glifo vectorial en coordenadas normalizadas (1000 = 1
em): ``contornos`` (comandos ``('m',x,y)``, ``('l',x,y)``, ``('c',x1,y1,x2,y2,x3,y3)``,
``('h',)``) y ``pintadas`` (rellenos/trazos con regla nonzero/evenodd y color
opcional). Cada fuente concreta (``FuenteType1``, ``FuenteType0``,
``FuenteType3``) desciende de ``FuentePDF`` y ofrece:

* ``decodificar(datos) -> list[int]``: bytes de cadena PDF -> códigos (simple)
  o CIDs (Type0). Para Type0 los códigos devueltos ya son CIDs.
* ``ancho(codigo) -> float``: avance horizontal en milésimas de em.
* ``glifo(codigo) -> Glifo``; ``filas(codigo) -> tuple[int,...]`` (máscara
  8x8 empaquetada como en ``fuentes.py``/``texto.py``);
  ``mascara(codigo, tamano, submuestreo=4) -> Mascara``;
  ``proveedor_glifo(codigo)`` es directamente un callable compatible con
  ``texto.Fuente.proveedor_glifo`` (devuelve las 8 filas o ``None``).
* ``obtener_proveedor() -> ProveedorFuente``: interfaz rica
  ``glifo/mascara/filas`` y ``__call__`` (para ``fuentes_ttf.py``/``texto.py``).
* ``a_texto() -> VistaTexto``: objeto pato con ``ancho``, ``decodificar``,
  ``glifo``, ``proveedor_glifo`` y los campos que espera ``texto.Fuente``
  (``nombre``, ``basefont``, ``tipo``, ``primeros``, ``widths``,
  ``missing_width``, ``dw``, ``anchos_cid``, ``tamano_bytes``).
* ``texto_unicode(datos) -> str``/``unicode_codigo`` si hay ``ToUnicode``.

Conexión con ``texto.py``
------------------------
El puente directo es ``proveedor_glifo`` (método o el de ``a_texto()``):
``texto.Fuente`` lo llama como ``proveedor_glifo(codigo)`` y espera una
tupla de 8 filas de byte; ``vista = fuente.a_texto()`` expone además
``ancho``, ``decodificar``, ``glifo`` y los campos ``nombre``, ``basefont``,
``tipo``, ``primeros``, ``widths``, ``missing_width``, ``dw``,
``anchos_cid`` y ``tamano_bytes``, de modo que se puede usar directamente
como fuente pato o copiar sus campos a un ``texto.Fuente``. Para un motor
que quiera vectores/máscaras (``fuentes_ttf.py`` o un rasterizador futuro),
``fuente.obtener_proveedor()`` devuelve un ``ProveedorFuente`` con
``glifo(codigo)``, ``filas(codigo)``, ``mascara(codigo, tamano)`` y
``__call__(codigo)``.

Conexión BF
-----------
La parte BF es deliberadamente pequeña y conectable con ``bfasm.py`` y
``glifos.py``: ``preparar_datos_bf(fuente, codigos)`` produce filas 8x8
empaquetadas y anchos enteros; ``emitir_datos_bf(b, base, datos, ...)``
escribe con ``b.set(addr, valor)`` 8 celdas de fila por glifo (formato que
consume ``glifos.pintar_glifo``) y, opcionalmente, una tabla de anchos.
Los emisores BF *reales* (parser de charstrings Type1 con cifra eexec,
CharProcs Type3, CMap Identity/disperso y ToUnicode, anchos, CIDToGIDMap y
máscaras 8x8) viven en ``fuentes_type1_bf.py`` y se reexportan desde aquí
(``emitir_fuente_type1_bf``, ``emitir_fuente_type0_bf``,
``emitir_fuente_type3_bf``, ``emitir_cmap_bf``, etc.).
``empaquetar_filas``/``desempaquetar_filas`` y ``empaquetar_mascara_4bit``
definen el formato de caché (1 celda = 8 filas de 8 bits; cobertura 4 bits en
nibbles, 16 por celda). ``Mascara`` y ``Glifo`` son el modelo de referencia
para rasterizar/escalar.

Límites conocidos (documentados también en los métodos)
--------------------------------------------------------
* Los streams se entregan ya descomprimidos (el llamador resuelve filtros del
  parser PDF); el módulo no analiza el fichero PDF completo, recibe el
  diccionario de fuente y un ``resolver`` opcional para referencias indirectas.
* Type1: no se ejecutan programas PostScript arbitrarios; se extraen
  ``lenIV``, ``Subrs`` y ``CharStrings`` con un escáner que respeta las
  longitudes binarias. ``callothersubr`` se tolera (flex) sin modelar todos
  los ``OtherSubrs`` propietarios; ``seac`` usa la tabla StandardEncoding
  ASCII. ``Encoding`` PDF nominado cubre ASCII 32..126; ``Differences`` es
  exacto para cualquier nombre presente en ``CharStrings``.
* Type3: no se ejecutan XObjects (``Do``), patrones, sombreados, imágenes ni
  recortes (``W``/``W*``) dentro del procedimiento; se ignoran
  ``gs``/``d``/estado de texto. Se capturan rellenos y trazos vectoriales y
  colores básicos. ``cm`` se hornea al construir el camino, como pide PDF.
* Type0: los CMaps CJK predefinidos de Adobe no se incrustan (son ficheros
  de datos externos); ``Identity-H``/``Identity-V`` son nativos y el resto se
  carga en runtime con ``registrar_cmap_predefinido`` o desde un directorio
  de CMaps (``CORCHETE_CMAP_DIR``/``PDF_ARENA_CMAP_DIR`` o
  ``cargar_cmap_predefinido(..., directorio=...)``). Si un predefinido no
  está disponible, ``cmap_desde_valor``/``cargar_type0`` degradan a Identity
  (H o V según el nombre) y anotan su nombre en ``cmap_faltante``. ``/W2`` y
  ``/DW2`` se modelan completos y se exponen por ``FuenteType0``
  (``ancho_vertical``, ``posicion_vertical``, ``avances(vertical=True)``);
  ``texto.py`` (el motor horizontal) no los consume: no hay shaping vertical
  en ese motor.
* TrueType/CFF internos son mínimos (sin hinting, sin compuestos CFF, CFF
  sin CID-keyed FDSelect múltiple ni reales avanzados); existen para que las
  fuentes mínimas y FontFile2/FontFile3 básicos funcionen y como respaldo si
  no se inyecta ``fuentes_ttf.py``. Se pueden inyectar proveedores
  externos de glifos con ``proveedor_ttf``/``proveedor_cff``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import math
import re
import struct
from typing import Any, Callable, Iterable, Sequence


# ---------------------------------------------------------------------------
# 0. Utilidades de matrices, números y diccionarios PDF.
# ---------------------------------------------------------------------------

IDENTIDAD = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
MATRIZ_FUENTE_DEFECTO = (0.001, 0.0, 0.0, 0.001, 0.0, 0.0)


def mul_afin(A, B):
    """Devuelve A*B (aplicar A y luego B), convención de fila de PDF."""
    a, b, c, d, e, f = A
    a2, b2, c2, d2, e2, f2 = B
    return (
        a * a2 + b * c2,
        a * b2 + b * d2,
        c * a2 + d * c2,
        c * b2 + d * d2,
        e * a2 + f * c2 + e2,
        e * b2 + f * d2 + f2,
    )


def aplicar(M, x, y):
    """Aplica la matriz afín [a b c d e f] al punto (x, y)."""
    a, b, c, d, e, f = M
    return a * x + c * y + e, b * x + d * y + f


def _matriz(valor, defecto=MATRIZ_FUENTE_DEFECTO):
    if valor is None:
        return tuple(defecto)
    vals = [float(x) for x in valor]
    if len(vals) != 6:
        raise ValueError('una matriz PDF necesita 6 números')
    return tuple(vals)


def _nombre(v):
    """Normaliza un nombre PDF (/Foo, b'/Foo', 'Foo') a 'Foo'."""
    if v is None:
        return None
    if isinstance(v, bytes):
        v = v.decode('latin1', 'replace')
    if not isinstance(v, str):
        v = str(v)
    return v[1:] if v.startswith('/') else v


def _clave(d, nombre, defecto=None):
    """Busca una clave PDF admitiendo '/Clave', 'Clave', bytes y sin barra."""
    if not isinstance(d, dict):
        return defecto
    base = nombre[1:] if nombre.startswith('/') else nombre
    for k in (nombre, '/' + base, base, b'/' + base.encode(), base.encode()):
        if k in d:
            return d[k]
    return defecto


def _resolver(v, resolver):
    """Aplica el resolver de referencias indirectas si lo hay."""
    if resolver is None:
        return v
    return resolver(v)


def _resolver_valor(v, resolver, profundidad=0):
    """Resuelve referencias dentro de listas/tuplas de forma superficial."""
    v = _resolver(v, resolver)
    if isinstance(v, (list, tuple)) and profundidad < 8:
        return [_resolver_valor(x, resolver, profundidad + 1) for x in v]
    return v


def _datos_stream(v, resolver=None):
    """Extrae bytes de un stream PDF (bytes, objeto .datos o dict con datos)."""
    v = _resolver(v, resolver)
    if v is None:
        return b''
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v)
    if isinstance(v, str):
        return v.encode('latin1', 'replace')
    if hasattr(v, 'datos'):
        d = v.datos
        return bytes(d) if not isinstance(d, str) else d.encode('latin1')
    if hasattr(v, 'data'):
        d = v.data
        return bytes(d) if not isinstance(d, str) else d.encode('latin1')
    if isinstance(v, dict):
        for k in ('datos', 'data', '__stream__', '/Stream', 'stream',
                  b'datos', b'data', b'/Stream'):
            if k in v:
                return _datos_stream(v[k], resolver)
    if hasattr(v, 'get_data'):
        d = v.get_data()
        return bytes(d) if not isinstance(d, str) else d.encode('latin1')
    if hasattr(v, 'read'):
        d = v.read()
        return bytes(d) if not isinstance(d, str) else d.encode('latin1')
    raise TypeError('no se puede extraer bytes de stream de %r' % (type(v),))


def _longitudes_stream(v):
    """Lee /Length1/2/3 del diccionario del stream si está disponible."""
    d = getattr(v, 'dic', None)
    if not isinstance(d, dict):
        d = getattr(v, 'dict', None)
    if not isinstance(d, dict) and isinstance(v, dict):
        d = v
    if not isinstance(d, dict):
        return None, None, None
    try:
        vals = []
        for k in ('Length1', '/Length1', b'/Length1'):
            if k in d:
                vals.append(int(d[k]))
                break
        else:
            vals.append(None)
        for k in ('Length2', '/Length2', b'/Length2'):
            if k in d:
                vals.append(int(d[k]))
                break
        else:
            vals.append(None)
        for k in ('Length3', '/Length3', b'/Length3'):
            if k in d:
                vals.append(int(d[k]))
                break
        else:
            vals.append(None)
        return tuple(vals)
    except Exception:
        return None, None, None


# ---------------------------------------------------------------------------
# 1. Modelo de glifo, pintadas y máscaras.
# ---------------------------------------------------------------------------

@dataclass
class Pintada:
    """Una pintada vectorial de un glifo en coordenadas normalizadas 1000/em.

    ``regla`` es 'nonzero' o 'evenodd'. Si ``trazo`` es cierto se pinta el
    contorno con grosor ``grosor`` (en unidades normalizadas 1000/em) en vez
    de rellenarlo. ``color`` es (r,g,b) 0..1 o None (heredar el color del
    texto; en Type1/Type0 siempre None).
    """
    contornos: list = field(default_factory=list)
    regla: str = 'nonzero'
    color: tuple | None = None
    trazo: bool = False
    grosor: float = 0.0


@dataclass
class Glifo:
    """Glifo vectorial normalizado (1000 unidades = 1 em)."""
    nombre: str = ''
    contornos: list = field(default_factory=list)
    pintadas: list = field(default_factory=list)
    ancho: float | None = None
    codigo: int | None = None
    origen: str = ''

    def __bool__(self):
        return bool(self.contornos or self.pintadas)

    def caja(self):
        """Caja envolvente (xmin, ymin, xmax, ymax) de los puntos de control."""
        contornos = list(self.contornos)
        if not contornos:
            for p in self.pintadas:
                contornos.extend(p.contornos)
        if not contornos:
            return None
        return _caja_contornos(contornos)


@dataclass
class Mascara:
    """Máscara de cobertura 8 bits de un glifo rasterizado.

    ``datos`` tiene ``ancho*alto`` bytes (0..255) en orden de filas de arriba
    abajo. La fila 0 corresponde a la banda y-up ``[origen_y-1, origen_y]``
    respecto al origen del glifo (línea base a la izquierda); la columna 0
    empieza en ``origen_x`` píxeles a la derecha del origen. Es decir, el
    píxel (i, j) cubre x en ``[origen_x+i, origen_x+i+1]``, y en
    ``[origen_y-j-1, origen_y-j]`` (en píxeles con y hacia arriba).
    """
    ancho: int
    alto: int
    datos: bytearray
    origen_x: int = 0
    origen_y: int = 0
    tamano: float = 0.0

    def cobertura(self, i, j):
        if 0 <= i < self.ancho and 0 <= j < self.alto:
            return self.datos[j * self.ancho + i]
        return 0

    def bytes(self):
        return bytes(self.datos)


def _caja_contornos(contornos):
    xs = []
    ys = []
    for cont in contornos:
        for cmd in cont:
            if not cmd or cmd[0] == 'h':
                continue
            if cmd[0] in ('m', 'l'):
                xs.append(cmd[1])
                ys.append(cmd[2])
            elif cmd[0] == 'c' and len(cmd) >= 7:
                xs.extend((cmd[1], cmd[3], cmd[5]))
                ys.extend((cmd[2], cmd[4], cmd[6]))
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _transformar_contorno(contorno, M, factor=1.0):
    """Aplica la matriz afín M y escala por ``factor`` a un contorno."""
    out = []
    for cmd in contorno:
        if not cmd:
            continue
        op = cmd[0]
        if op in ('m', 'l'):
            x, y = aplicar(M, cmd[1], cmd[2])
            out.append((op, x * factor, y * factor))
        elif op == 'c':
            x1, y1 = aplicar(M, cmd[1], cmd[2])
            x2, y2 = aplicar(M, cmd[3], cmd[4])
            x3, y3 = aplicar(M, cmd[5], cmd[6])
            out.append(('c', x1 * factor, y1 * factor, x2 * factor,
                        y2 * factor, x3 * factor, y3 * factor))
        elif op == 'h':
            out.append(('h',))
    return out


def _transformar_contornos(contornos, M, factor=1.0):
    return [_transformar_contorno(c, M, factor) for c in contornos]


def _trasladar_contornos(contornos, dx, dy):
    out = []
    for cont in contornos:
        c2 = []
        for cmd in cont:
            if not cmd:
                continue
            if cmd[0] in ('m', 'l'):
                c2.append((cmd[0], cmd[1] + dx, cmd[2] + dy))
            elif cmd[0] == 'c':
                c2.append(('c', cmd[1] + dx, cmd[2] + dy,
                           cmd[3] + dx, cmd[4] + dy,
                           cmd[5] + dx, cmd[6] + dy))
            else:
                c2.append(cmd)
        out.append(c2)
    return out


def _escala_matriz(M):
    """Escala media aproximada de la parte lineal de una matriz."""
    a, b, c, d = M[:4]
    return 0.5 * (math.hypot(a, b) + math.hypot(c, d))


def _normalizar_pintadas(pintadas, M, factor=1000.0):
    out = []
    esc = _escala_matriz(M)
    for p in pintadas:
        contornos = _transformar_contornos(p.contornos, M, factor)
        grosor = p.grosor * esc * factor if p.trazo else 0.0
        out.append(Pintada(contornos, p.regla, p.color, p.trazo, grosor))
    return out


def _pintadas_de_contornos(contornos, regla='nonzero', color=None, trazo=False, grosor=0.0):
    return [Pintada(contornos, regla, color, trazo, grosor)]


# --- Rasterizado vectorial (referencia, submuestreo regular) ---------------

def _aplanar_subcaminos(contornos, pasos=12):
    """Convierte contornos en listas de polilíneas/polígonos de puntos."""
    poligonos = []
    actual = []
    inicio = None
    cur = (0.0, 0.0)
    for cont in contornos:
        for cmd in cont:
            if not cmd:
                continue
            op = cmd[0]
            if op == 'm':
                if len(actual) >= 2:
                    poligonos.append(actual)
                cur = (cmd[1], cmd[2])
                inicio = cur
                actual = [cur]
            elif op == 'l':
                cur = (cmd[1], cmd[2])
                if not actual:
                    inicio = cur
                actual.append(cur)
            elif op == 'c':
                x1, y1, x2, y2, x3, y3 = cmd[1:7]
                x0, y0 = cur
                for k in range(1, pasos + 1):
                    t = k / pasos
                    mt = 1.0 - t
                    x = (mt * mt * mt * x0 + 3 * mt * mt * t * x1 +
                         3 * mt * t * t * x2 + t * t * t * x3)
                    y = (mt * mt * mt * y0 + 3 * mt * mt * t * y1 +
                         3 * mt * t * t * y2 + t * t * t * y3)
                    actual.append((x, y))
                cur = (x3, y3)
            elif op == 'h':
                if actual and inicio is not None:
                    if actual[-1] != inicio:
                        actual.append(inicio)
                    cur = inicio
    if len(actual) >= 2:
        poligonos.append(actual)
    return poligonos


def _dentro_poligonos(poligonos, x, y, regla='nonzero'):
    """Prueba punto-en-polígono (regla nonzero o evenodd) en un conjunto."""
    wind = 0
    cruz = 0
    for poly in poligonos:
        n = len(poly)
        if n < 2:
            continue
        x1, y1 = poly[-1]
        for i in range(n):
            x2, y2 = poly[i]
            if (y1 <= y) != (y2 <= y):
                xint = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                if xint > x:
                    cruz += 1
                if y2 > y1:
                    if (x2 - x1) * (y - y1) - (x - x1) * (y2 - y1) > 0:
                        wind += 1
                else:
                    if (x2 - x1) * (y - y1) - (x - x1) * (y2 - y1) < 0:
                        wind -= 1
            x1, y1 = x2, y2
    return (cruz & 1) == 1 if regla == 'evenodd' else wind != 0


def _cerca_de_trazo(poligonos, x, y, grosor):
    """Cierto si (x,y) está a distancia <= grosor/2 de alguna polilínea."""
    r2 = (max(grosor, 0.0) * 0.5) ** 2
    if r2 <= 0:
        # grosor 0: convención de trazo mínimo fino
        r2 = 1e-9
    for poly in poligonos:
        for i in range(len(poly) - 1):
            x1, y1 = poly[i]
            x2, y2 = poly[i + 1]
            dx = x2 - x1
            dy = y2 - y1
            den = dx * dx + dy * dy
            if den <= 0:
                t = 0.0
            else:
                t = ((x - x1) * dx + (y - y1) * dy) / den
                if t < 0:
                    t = 0.0
                elif t > 1:
                    t = 1.0
            px = x1 + t * dx - x
            py = y1 + t * dy - y
            if px * px + py * py <= r2:
                return True
    return False


def _preparar_pintadas(glifo):
    """Aplana las pintadas de un glifo una sola vez."""
    if glifo.pintadas:
        pintadas = glifo.pintadas
    elif glifo.contornos:
        pintadas = [Pintada(glifo.contornos)]
    else:
        pintadas = []
    prep = []
    for p in pintadas:
        polys = _aplanar_subcaminos(p.contornos)
        if not polys:
            continue
        caja = _caja_poligonos(polys)
        prep.append((p, polys, caja))
    return prep


def _caja_poligonos(polys):
    xs = []
    ys = []
    for poly in polys:
        for x, y in poly:
            xs.append(x)
            ys.append(y)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _muestra_en_pintada(pintada, polys, x, y):
    if pintada.trazo:
        return _cerca_de_trazo(polys, x, y, pintada.grosor)
    return _dentro_poligonos(polys, x, y, pintada.regla)


def rasterizar_glifo(glifo, tamano, submuestreo=4, margen=0):
    """Rasteriza un ``Glifo`` a una ``Mascara`` de cobertura 8 bits.

    ``tamano`` es el tamaño de em en píxeles (la altura de 1000 unidades
    normalizadas). ``submuestreo`` es el número de muestras por eje y píxel
    (1..8). El resultado se recorta a la caja envolvente del glifo más
    ``margen`` píxeles; un glifo vacío devuelve una máscara de tamaño 0.
    """
    if submuestreo < 1 or submuestreo > 8:
        raise ValueError('submuestreo debe estar entre 1 y 8')
    prep = _preparar_pintadas(glifo)
    if not prep or tamano <= 0:
        return Mascara(0, 0, bytearray(), 0, 0, float(tamano))
    xmin = ymin = float('inf')
    xmax = ymax = float('-inf')
    for _, _, caja in prep:
        if caja is None:
            continue
        xmin = min(xmin, caja[0])
        ymin = min(ymin, caja[1])
        xmax = max(xmax, caja[2])
        ymax = max(ymax, caja[3])
    if xmin == float('inf'):
        return Mascara(0, 0, bytearray(), 0, 0, float(tamano))
    escala = tamano / 1000.0
    # Borde ampliado por trazo si lo hay (ya incluido para rellenos; holgura)
    extra = 0.0
    for p, _, _ in prep:
        if p.trazo:
            extra = max(extra, p.grosor * 0.5)
    if extra:
        xmin -= extra
        xmax += extra
        ymin -= extra
        ymax += extra
    x0 = int(math.floor(xmin * escala)) - margen
    x1 = int(math.ceil(xmax * escala)) + margen
    y0 = int(math.floor(ymin * escala)) - margen
    y1 = int(math.ceil(ymax * escala)) + margen
    ancho = max(0, x1 - x0)
    alto = max(0, y1 - y0)
    datos = bytearray(ancho * alto)
    if ancho == 0 or alto == 0:
        return Mascara(0, 0, bytearray(), x0, y1, float(tamano))
    paso = 1.0 / submuestreo
    den = submuestreo * submuestreo
    # Preconvertir cajas a píxeles normalizados para descartar pintadas
    prep_px = []
    for p, polys, caja in prep:
        prep_px.append((p, polys))
    for j in range(alto):
        ysup = y1 - j               # borde superior en píxeles y-up
        for i in range(ancho):
            xbase = x0 + i
            cuenta = 0
            for sy in range(submuestreo):
                ypix = ysup - 1.0 + (sy + 0.5) * paso
                yn = ypix * 1000.0 / tamano
                for sx in range(submuestreo):
                    xpix = xbase + (sx + 0.5) * paso
                    xn = xpix * 1000.0 / tamano
                    for p, polys in prep_px:
                        if _muestra_en_pintada(p, polys, xn, yn):
                            cuenta += 1
                            break
            if cuenta:
                datos[j * ancho + i] = (cuenta * 255 + den // 2) // den
    return Mascara(ancho, alto, datos, x0, y1, float(tamano))


def _filas_8x8_de_glifo(glifo, submuestreo=1):
    """Máscara binaria 8x8 del glifo sobre la caja de em [0,1000]².

    Cada fila es un byte: la fila 0 es la de arriba (y ~ 1000) y el bit x de
    la fila es la columna x (bit 0 = izquierda), igual que ``fuentes.py``.
    Se muestrea una rejilla 8x8 en el centro de cada celda.
    """
    prep = _preparar_pintadas(glifo)
    if not prep:
        return (0,) * 8
    filas = []
    for fy in range(8):
        byte = 0
        y = 1000.0 - (fy + 0.5) * 125.0
        for fx in range(8):
            x = (fx + 0.5) * 125.0
            dentro = False
            for p, polys, _ in prep:
                if _muestra_en_pintada(p, polys, x, y):
                    dentro = True
                    break
            if dentro:
                byte |= 1 << fx
        filas.append(byte)
    return tuple(filas)


# ---------------------------------------------------------------------------
# 2. Codificaciones simples (nombres de glifo), CMap y ToUnicode.
# ---------------------------------------------------------------------------

_NOMBRES_ASCII = (
    'space exclam quotedbl numbersign dollar percent ampersand quoteright '
    'parenleft parenright asterisk plus comma hyphen period slash zero one '
    'two three four five six seven eight nine colon semicolon less equal '
    'greater question at A B C D E F G H I J K L M N O P Q R S T U V W X Y Z '
    'bracketleft backslash bracketright asciicircum underscore quoteleft '
    'a b c d e f g h i j k l m n o p q r s t u v w x y z braceleft bar '
    'braceright asciitilde'
).split()

_ASCII_A_NOMBRE = {32 + i: n for i, n in enumerate(_NOMBRES_ASCII)}

# Nombres Adobe adicionales frecuentes en WinAnsi (códigos 128..255).
_NOMBRES_WINANSI_EXTRA = {
    128: 'Euro', 129: 'bullet', 130: 'quotesinglbase', 131: 'florin',
    132: 'quotedblbase', 133: 'ellipsis', 134: 'dagger', 135: 'daggerdbl',
    136: 'circumflex', 137: 'perthousand', 138: 'Scaron', 139: 'guilsinglleft',
    140: 'OE', 141: 'bullet', 142: 'Zcaron', 143: 'bullet',
    144: 'bullet', 145: 'quoteleft', 146: 'quoteright', 147: 'quotedblleft',
    148: 'quotedblright', 149: 'bullet', 150: 'endash', 151: 'emdash',
    152: 'tilde', 153: 'trademark', 154: 'scaron', 155: 'guilsinglright',
    156: 'oe', 157: 'bullet', 158: 'zcaron', 159: 'Ydieresis',
    160: 'space', 161: 'exclamdown', 162: 'cent', 163: 'sterling',
    164: 'currency', 165: 'yen', 166: 'brokenbar', 167: 'section',
    168: 'dieresis', 169: 'copyright', 170: 'ordfeminine',
    171: 'guillemotleft', 172: 'logicalnot', 173: 'hyphen', 174: 'registered',
    175: 'macron', 176: 'degree', 177: 'plusminus', 178: 'twosuperior',
    179: 'threesuperior', 180: 'acute', 181: 'mu', 182: 'paragraph',
    183: 'periodcentered', 184: 'cedilla', 185: 'onesuperior',
    186: 'ordmasculine', 187: 'guillemotright', 188: 'onequarter',
    189: 'onehalf', 190: 'threequarters', 191: 'questiondown', 192: 'Agrave',
    193: 'Aacute', 194: 'Acircumflex', 195: 'Atilde', 196: 'Adieresis',
    197: 'Aring', 198: 'AE', 199: 'Ccedilla', 200: 'Egrave', 201: 'Eacute',
    202: 'Ecircumflex', 203: 'Edieresis', 204: 'Igrave', 205: 'Iacute',
    206: 'Icircumflex', 207: 'Idieresis', 208: 'Eth', 209: 'Ntilde',
    210: 'Ograve', 211: 'Oacute', 212: 'Ocircumflex', 213: 'Otilde',
    214: 'Odieresis', 215: 'multiply', 216: 'Oslash', 217: 'Ugrave',
    218: 'Uacute', 219: 'Ucircumflex', 220: 'Udieresis', 221: 'Yacute',
    222: 'Thorn', 223: 'germandbls', 224: 'agrave', 225: 'aacute',
    226: 'acircumflex', 227: 'atilde', 228: 'adieresis', 229: 'aring',
    230: 'ae', 231: 'ccedilla', 232: 'egrave', 233: 'eacute',
    234: 'ecircumflex', 235: 'edieresis', 236: 'igrave', 237: 'iacute',
    238: 'icircumflex', 239: 'idieresis', 240: 'eth', 241: 'ntilde',
    242: 'ograve', 243: 'oacute', 244: 'ocircumflex', 245: 'otilde',
    246: 'odieresis', 247: 'divide', 248: 'oslash', 249: 'ugrave',
    250: 'uacute', 251: 'ucircumflex', 252: 'udieresis', 253: 'yacute',
    254: 'thorn', 255: 'ydieresis',
}
_WINANSI_A_NOMBRE = dict(_ASCII_A_NOMBRE)
_WINANSI_A_NOMBRE.update(_NOMBRES_WINANSI_EXTRA)
_NOMBRE_A_STANDARD = {v: k for k, v in _ASCII_A_NOMBRE.items()}
_NOMBRE_A_STANDARD.update({v: k for k, v in _NOMBRES_WINANSI_EXTRA.items()})


class CodificacionSimple:
    """Tabla código (0..255) -> nombre de glifo Adobe para fuentes simples."""
    def __init__(self, mapa=None, base='StandardEncoding'):
        self.base = base
        self.mapa = dict(mapa or {})

    @classmethod
    def desde_nombre(cls, nombre):
        base = _nombre(nombre) or 'StandardEncoding'
        if base.lower() in ('winansiencoding', 'winansi'):
            return cls(_WINANSI_A_NOMBRE, base)
        if base.lower() in ('standardencoding', 'standard'):
            return cls(_ASCII_A_NOMBRE, base)
        if base.lower() in ('macromanencoding', 'macroman'):
            # Aproximación ASCII; Differences suele aportar el resto.
            return cls(_ASCII_A_NOMBRE, base)
        return cls(_ASCII_A_NOMBRE, base)

    @classmethod
    def desde_pdf(cls, valor, resolver=None, base_por_defecto='StandardEncoding'):
        valor = _resolver(valor, resolver)
        if valor is None:
            return cls(_ASCII_A_NOMBRE if base_por_defecto.lower().startswith('standard')
                       else _WINANSI_A_NOMBRE, base_por_defecto)
        if isinstance(valor, (str, bytes)) and not isinstance(valor, dict):
            return cls.desde_nombre(valor)
        if isinstance(valor, dict):
            base = _clave(valor, 'BaseEncoding')
            if base is not None:
                res = cls.desde_nombre(base)
            else:
                res = cls(_ASCII_A_NOMBRE, base_por_defecto)
            difs = _resolver_valor(_clave(valor, 'Differences'), resolver)
            if isinstance(difs, (list, tuple)):
                codigo = 0
                for item in difs:
                    item = _resolver(item, resolver)
                    if isinstance(item, (int, float)):
                        codigo = int(item)
                    elif isinstance(item, (str, bytes)):
                        if isinstance(item, bytes):
                            item = item.decode('latin1', 'replace')
                        # Los nombres PDF pueden llegar como /box
                        res.mapa[codigo & 0xFF] = _nombre(item)
                        codigo += 1
            return res
        return cls(_ASCII_A_NOMBRE, base_por_defecto)

    def nombre(self, codigo):
        return self.mapa.get(int(codigo) & 0xFF)

    def codigo_de_nombre(self, nombre):
        nombre = _nombre(nombre)
        for c, n in self.mapa.items():
            if n == nombre:
                return c
        if self.base and self.base.lower().startswith('win'):
            for c, n in _WINANSI_A_NOMBRE.items():
                if n == nombre:
                    return c
        return _NOMBRE_A_STANDARD.get(nombre)

    def copiar(self):
        return CodificacionSimple(self.mapa, self.base)


# --- Tokens de CMap ---------------------------------------------------------
#
# Un CMap de PDF (ISO 32000-1, 9.7.5) es un programa PostScript muy acotado.
# Aquí no se ejecuta PostScript: se leen los bloques ``begincodespacerange``,
# ``begincidrange``/``begincidchar`` y, para ToUnicode, ``beginbfchar``/
# ``beginbfrange``.  Se admiten códigos de 1 a 4 bytes (y más si aparecen),
# intervalos de longitud variable, ``usecmap`` (con resolución de CMaps
# predefinidos/registrados), ``WMode 1`` vertical, arrays en ``bfrange`` y
# destinos de varios puntos de código (ligaduras).

_RE_TOKEN_CMAP = re.compile(
    r'<([0-9A-Fa-f\s]*)>|\[|\]|(-?\d+)|/([^\s/\[\]()<>{}%]+)|'
    r'\((?:\\.|[^\\()])*\)|[A-Za-z_][A-Za-z0-9_\-]*')
_RE_COMENTARIO_CMAP = re.compile(r'%[^\r\n]*')


def _texto_plano_cmap(texto):
    """Quita comentarios ``% ...`` de un CMap (dejando los saltos de línea)."""
    return _RE_COMENTARIO_CMAP.sub('', texto)


def _hex_bytes(txt):
    limpio = re.sub(r'\s+', '', txt)
    if len(limpio) & 1:
        limpio += '0'
    try:
        return bytes.fromhex(limpio)
    except ValueError:
        return b''


def _tokens_cmap(bloque):
    """Devuelve tokens ('hex', bytes), ('int', int), ('name', str), ('[',), (']',)."""
    out = []
    for m in _RE_TOKEN_CMAP.finditer(bloque):
        if m.group(1) is not None:
            out.append(('hex', _hex_bytes(m.group(1))))
        elif m.group(2) is not None:
            out.append(('int', int(m.group(2))))
        elif m.group(3) is not None:
            out.append(('name', m.group(3)))
        else:
            s = m.group(0)
            if s in ('[', ']'):
                out.append((s,))
            # palabras clave/operadores se ignoran (begin... etc.)
    return out


def _bloques_cmap(texto, nombre):
    """Todos los bloques begin<nombre> ... end<nombre> del CMap."""
    patron = r'begin' + re.escape(nombre) + r'(.*?)end' + re.escape(nombre)
    return [m.group(1) for m in re.finditer(patron, texto, re.S)]


def _bloque_cmap(texto, nombre):
    bloques = _bloques_cmap(texto, nombre)
    return bloques[0] if bloques else None


def _decodificar_utf16be(datos):
    if not datos:
        return ''
    datos = bytes(datos)
    if len(datos) & 1:
        datos = datos + b'\x00'
    try:
        s = datos.decode('utf-16-be', 'ignore')
    except Exception:
        s = datos.decode('latin1', 'replace')
    # Algunos bfchar ponen 00 00 de relleno al final
    return s.replace('\x00', '')


def _incrementar_utf16be(base, delta):
    """Incrementa un destino UTF-16BE ``delta`` veces (con acarreo).

    Se suma al último código de 16 bits y el acarreo sube a las unidades
    anteriores; es el comportamiento de ``bfrange`` para destinos de varios
    puntos de código (ligaduras) y para bases que cruzan 0xFFFF.
    """
    base = bytes(base)
    if not base:
        return ''
    if len(base) & 1:
        base = base + b'\x00'
    unidades = [int.from_bytes(base[i:i + 2], 'big')
                for i in range(0, len(base), 2)]
    acarreo = int(delta)
    i = len(unidades) - 1
    while i >= 0 and acarreo:
        total = unidades[i] + acarreo
        unidades[i] = total & 0xFFFF
        acarreo = total >> 16
        i -= 1
    crudo = b''.join(u.to_bytes(2, 'big') for u in unidades)
    return _decodificar_utf16be(crudo)


def _usecmap_de_texto(texto, explicito=None):
    """Nombre (o CMap) de ``usecmap``: el argumento manda sobre el texto."""
    if explicito is not None:
        if isinstance(explicito, str):
            return _nombre(explicito.strip())
        return explicito
    m = re.search(r'/([^\s/\[\]()<>{}%]+)\s+usecmap\b', texto)
    if m:
        return m.group(1)
    # Forma rara: un nombre ya en la pila delante de usecmap sin barra.
    m = re.search(r'([A-Za-z0-9_.\-]+)\s+usecmap\b', texto)
    return m.group(1) if m else None


def _nombre_cmap_de_texto(texto):
    m = re.search(r'/CMapName\s*/([^\s/\[\]()<>{}%]+)\s+def', texto)
    return m.group(1) if m else ''


def _wmode_de_texto(texto):
    m = re.search(r'/WMode\s+(-?\d+)', texto)
    return int(m.group(1)) if m else None


@dataclass
class _RangoBf:
    nbytes: int
    lo: int
    hi: int
    base: bytes | None = None
    lista: list | None = None


class CMapUnicode:
    """CMap ToUnicode: códigos -> cadenas Unicode (UTF-16BE en el PDF).

    ``mapa`` guarda ``(nbytes, codigo) -> str`` y ``rangos`` intervalos
    ``_RangoBf`` (``base`` se incrementa o ``lista`` da un destino por
    código).  Un destino puede tener varios puntos de código (ligaduras como
    ``<00660069>`` -> ``'fi'``); esos destinos también se conservan enteros
    en los rangos y arrays.  ``usecmap`` hereda el CMap base si el llamador
    lo registra o lo resuelve con ``resolver``.
    """
    def __init__(self):
        self.nombre = ''
        self.mapa = {}          # (nbytes, code) -> str
        self.rangos = []        # _RangoBf
        self.rangos_codigo = [] # (nbytes, lo, hi)
        self.usecmap = None
        self.vertical = False

    @classmethod
    def parse(cls, datos, nombre='', usecmap=None, resolver=None):
        if isinstance(datos, str):
            texto = datos
        else:
            texto = bytes(datos).decode('latin1', 'replace')
        texto = _texto_plano_cmap(texto)
        obj = cls()
        obj.nombre = _nombre(nombre) or _nombre_cmap_de_texto(texto)
        obj.vertical = '-V' in (obj.nombre or '')
        wm = _wmode_de_texto(texto)
        if wm == 1:
            obj.vertical = True
        um = _usecmap_de_texto(texto, usecmap)
        obj.usecmap = um if isinstance(um, str) else getattr(um, 'nombre', None)
        if um is not None:
            base = _resolver_cmap_unicode(um, resolver)
            if isinstance(base, CMapUnicode):
                obj.mapa.update(base.mapa)
                obj.rangos.extend(base.rangos)
                obj.rangos_codigo.extend(base.rangos_codigo)
        # codespacerange (opcional pero útil para segmentar)
        for b in _bloques_cmap(texto, 'codespacerange'):
            toks = _tokens_cmap(b)
            i = 0
            while i + 1 < len(toks):
                if toks[i][0] == 'hex' and toks[i + 1][0] == 'hex':
                    lo = toks[i][1]
                    hi = toks[i + 1][1]
                    n = min(len(lo), len(hi))
                    if lo and hi and n >= 1:
                        obj.rangos_codigo.append(
                            (n, int.from_bytes(lo[:n], 'big'),
                             int.from_bytes(hi[:n], 'big')))
                    i += 2
                else:
                    i += 1
        for b in _bloques_cmap(texto, 'bfchar'):
            toks = _tokens_cmap(b)
            i = 0
            while i + 1 < len(toks):
                if toks[i][0] == 'hex' and toks[i + 1][0] == 'hex':
                    src = toks[i][1]
                    dst = toks[i + 1][1]
                    if src:
                        obj.mapa[(len(src), int.from_bytes(src, 'big'))] = \
                            _decodificar_utf16be(dst)
                    i += 2
                else:
                    i += 1
        for b in _bloques_cmap(texto, 'bfrange'):
            toks = _tokens_cmap(b)
            i = 0
            while i < len(toks):
                if (i + 2 < len(toks) and toks[i][0] == 'hex' and
                        toks[i + 1][0] == 'hex'):
                    src1 = toks[i][1]
                    src2 = toks[i + 1][1]
                    if not src1 or not src2:
                        i += 1
                        continue
                    n = min(len(src1), len(src2))
                    lo = int.from_bytes(src1[:n], 'big')
                    hi = int.from_bytes(src2[:n], 'big')
                    if n != len(src1):
                        # Un extremo más corto no es un rango válido; se
                        # normaliza al mínimo común.
                        pass
                    j = i + 2
                    # Un bfrange puede tener delante el número de entradas
                    # del array (p. ej. ``<lo> <hi> 2 [<...> <...>]``): los
                    # tokens ('int') se saltan al buscar '['.
                    k = j
                    while k < len(toks) and toks[k][0] == 'int':
                        k += 1
                    if k < len(toks) and toks[k][0] == '[':
                        j = k + 1
                        lista = []
                        while j < len(toks) and toks[j][0] == 'hex':
                            lista.append(_decodificar_utf16be(toks[j][1]))
                            j += 1
                        if j < len(toks) and toks[j][0] == ']':
                            j += 1
                        obj.rangos.append(_RangoBf(n, lo, hi, None, lista))
                        i = j
                    elif j < len(toks) and toks[j][0] == 'hex':
                        dst = toks[j][1]
                        obj.rangos.append(_RangoBf(n, lo, hi, dst, None))
                        i = j + 1
                    else:
                        i += 1
                else:
                    i += 1
        return obj

    def longitudes(self):
        vals = set(n for n, _, _ in self.rangos_codigo)
        vals.update(n for n, _ in self.mapa)
        vals.update(r.nbytes for r in self.rangos)
        return sorted(vals) if vals else [1]

    def _texto_en_rango(self, rango, code):
        if not (rango.lo <= code <= rango.hi):
            return None
        off = code - rango.lo
        if rango.lista is not None:
            return rango.lista[off] if 0 <= off < len(rango.lista) else ''
        if rango.base is not None:
            return _incrementar_utf16be(rango.base, off)
        return None

    def texto(self, code, nbytes=None):
        code = int(code)
        if nbytes is not None:
            nbytes = int(nbytes)
            clave = (nbytes, code)
            if clave in self.mapa:
                return self.mapa[clave]
            for r in self.rangos:
                if r.nbytes == nbytes:
                    s = self._texto_en_rango(r, code)
                    if s is not None:
                        return s
            return None
        # Sin longitud: buscar primero las longitudes más cortas.
        for n in self.longitudes():
            clave = (n, code)
            if clave in self.mapa:
                return self.mapa[clave]
        for r in self.rangos:
            s = self._texto_en_rango(r, code)
            if s is not None:
                return s
        return None

    def segmentar(self, datos):
        """Segmenta bytes usando codespacerange o longitudes vistas."""
        if isinstance(datos, str):
            datos = datos.encode('latin1', 'replace')
        datos = bytes(datos)
        largos = sorted(set(n for n, _, _ in self.rangos_codigo)) or self.longitudes()
        out = []
        i = 0
        while i < len(datos):
            elegido = None
            for n in largos:
                if i + n > len(datos):
                    continue
                val = int.from_bytes(datos[i:i + n], 'big')
                if self.rangos_codigo:
                    if any(rn == n and lo <= val <= hi
                           for rn, lo, hi in self.rangos_codigo):
                        elegido = (val, n)
                        break
                else:
                    elegido = (val, n)
                    break
            if elegido is None:
                # Fallback: la longitud configurada más larga que quepa.
                n = None
                for cand in sorted(largos, reverse=True):
                    if i + cand <= len(datos):
                        n = cand
                        break
                if n is None:
                    break
                elegido = (int.from_bytes(datos[i:i + n], 'big'), n)
            out.append(elegido)
            i += elegido[1]
        return out

    def decodificar(self, datos):
        if isinstance(datos, str):
            datos = datos.encode('latin1', 'replace')
        out = []
        for val, n in self.segmentar(datos):
            s = self.texto(val, n)
            if s is not None:
                out.append(s)
            elif 0 <= val <= 0x10FFFF and not 0xD800 <= val <= 0xDFFF:
                out.append(chr(val))
            else:
                out.append('\ufffd')
        return ''.join(out)


class CMap:
    """CMap de codificación de fuente Type0 (códigos -> CID).

    Atributos compatibles con la versión anterior: ``nombre``, ``vertical``,
    ``identidad``, ``rangos_codigo`` (tuplas ``(nbytes, lo, hi)``),
    ``cid_chars`` (``(nbytes, code) -> cid``) y ``cid_rangos`` (tuplas
    ``(nbytes, lo, hi, cid_ini)``).  Se añaden ``wmode`` (0/1), ``usecmap``
    y longitudes variables de 1 a 4 bytes.  Un CMap embebido puede declarar
    ``/Base usecmap``; el CMap base se resuelve con ``resolver`` (nombre ->
    CMap/bytes) o con ``cargar_cmap_predefinido`` (Identity-H/V y CMaps
    registrados/en disco).
    """
    def __init__(self, nombre='', vertical=False):
        self.nombre = _nombre(nombre) or ''
        self.vertical = bool(vertical)
        self.wmode = 1 if self.vertical else 0
        self.identidad = False
        self.rangos_codigo = []     # (nbytes, lo, hi)
        self.cid_chars = {}         # (nbytes, code) -> cid
        self.cid_rangos = []        # (nbytes, lo, hi, cid_ini)
        self.usecmap = None

    @classmethod
    def identity(cls, nombre='Identity-H'):
        nom = _nombre(nombre) or 'Identity-H'
        obj = cls(nom, vertical=nom.endswith('-V'))
        obj.identidad = True
        obj.rangos_codigo = [(2, 0x0000, 0xFFFF)]
        obj.wmode = 1 if obj.vertical else 0
        return obj

    @classmethod
    def predefinido(cls, nombre='Identity-H', directorio=None, estricto=True):
        """Carga un CMap predefinido (Identity-H/V o uno disponible en disco)."""
        cm = cargar_cmap_predefinido(nombre, directorio=directorio,
                                     estricto=estricto)
        if cm is None and estricto:
            raise FileNotFoundError('CMap predefinido no disponible: %s' % nombre)
        return cm

    @classmethod
    def parse(cls, datos, nombre='', usecmap=None, resolver=None,
              directorio_cmap=None, predefinido=False):
        if isinstance(datos, str):
            texto = datos
        else:
            texto = bytes(datos).decode('latin1', 'replace')
        texto = _texto_plano_cmap(texto)
        nom = _nombre(nombre) or _nombre_cmap_de_texto(texto)
        vertical = '-V' in (nom or '')
        wm = _wmode_de_texto(texto)
        if wm is not None:
            vertical = (wm == 1)
        if not nom and wm is None and 'begincidrange' not in texto:
            # Un Identity sin cabecera CMapName también puede venir como
            # bytes de nombre sueltos (p. ej. b'/Identity-V').
            suelto = _nombre(texto.strip())
            if suelto in ('Identity-H', 'Identity-V'):
                return cls.identity(suelto)
        obj = cls(nom, vertical)
        um = _usecmap_de_texto(texto, usecmap)
        base = None
        if um is not None:
            if isinstance(um, CMap):
                base = um
            elif isinstance(um, str):
                nombre_um = _nombre(um)
                obj.usecmap = nombre_um
                if resolver is not None:
                    try:
                        r = resolver(nombre_um)
                    except Exception:
                        r = None
                    if isinstance(r, CMap):
                        base = r
                    elif isinstance(r, (bytes, bytearray, str)):
                        base = cls.parse(r, nombre=nombre_um,
                                         resolver=resolver,
                                         directorio_cmap=directorio_cmap)
                if base is None:
                    if nombre_um in ('Identity-H', 'Identity-V'):
                        base = cls.identity(nombre_um)
                    elif nombre_um != nom:
                        try:
                            cargado = cargar_cmap_predefinido(
                                nombre_um, directorio=directorio_cmap,
                                estricto=False)
                        except Exception:
                            cargado = None
                        if isinstance(cargado, CMap):
                            base = cargado
        loc_cod = []
        for b in _bloques_cmap(texto, 'codespacerange'):
            toks = _tokens_cmap(b)
            i = 0
            while i + 1 < len(toks):
                if toks[i][0] == 'hex' and toks[i + 1][0] == 'hex':
                    lo = toks[i][1]
                    hi = toks[i + 1][1]
                    n = min(len(lo), len(hi))
                    if lo and hi and n >= 1:
                        loc_cod.append((n, int.from_bytes(lo[:n], 'big'),
                                        int.from_bytes(hi[:n], 'big')))
                    i += 2
                else:
                    i += 1
        loc_rangos = []
        for b in _bloques_cmap(texto, 'cidrange'):
            toks = _tokens_cmap(b)
            i = 0
            while i + 2 < len(toks):
                if (toks[i][0] == 'hex' and toks[i + 1][0] == 'hex' and
                        toks[i + 2][0] == 'int'):
                    lo_b = toks[i][1]
                    hi_b = toks[i + 1][1]
                    cid = int(toks[i + 2][1])
                    n = min(len(lo_b), len(hi_b))
                    if lo_b and hi_b and n >= 1:
                        lo = int.from_bytes(lo_b[:n], 'big')
                        hi = int.from_bytes(hi_b[:n], 'big')
                        loc_rangos.append((n, lo, hi, cid))
                    i += 3
                else:
                    i += 1
        loc_chars = {}
        for b in _bloques_cmap(texto, 'cidchar'):
            toks = _tokens_cmap(b)
            i = 0
            while i + 1 < len(toks):
                if toks[i][0] == 'hex' and toks[i + 1][0] == 'int':
                    src = toks[i][1]
                    if src:
                        loc_chars[(len(src), int.from_bytes(src, 'big'))] = \
                            int(toks[i + 1][1])
                    i += 2
                else:
                    i += 1
        if base is not None:
            obj.rangos_codigo = loc_cod + list(base.rangos_codigo)
            obj.cid_chars = dict(base.cid_chars)
            obj.cid_chars.update(loc_chars)
            obj.cid_rangos = loc_rangos + list(base.cid_rangos)
            obj.identidad = bool(base.identidad)
            if base.vertical and wm is None:
                obj.vertical = True
                obj.wmode = 1
        else:
            obj.rangos_codigo = loc_cod
            obj.cid_chars = loc_chars
            obj.cid_rangos = loc_rangos
        if not obj.rangos_codigo:
            # Deducir longitudes de los rangos vistos; si no, 2 bytes.
            largos = set(n for n, _, _, _ in obj.cid_rangos)
            largos.update(n for n, _ in obj.cid_chars)
            if not largos:
                largos = {2}
            for n in sorted(largos):
                obj.rangos_codigo.append((n, 0, (1 << (8 * n)) - 1))
        return obj

    def longitudes(self):
        vals = set(n for n, _, _ in self.rangos_codigo)
        vals.update(n for n, _, _, _ in self.cid_rangos)
        vals.update(n for n, _ in self.cid_chars)
        return sorted(vals) or [2]

    def segmentar(self, datos):
        if isinstance(datos, str):
            datos = datos.encode('latin1', 'replace')
        datos = bytes(datos)
        largos = sorted(set(n for n, _, _ in self.rangos_codigo)) or self.longitudes()
        out = []
        i = 0
        while i < len(datos):
            elegido = None
            for n in largos:
                if i + n > len(datos):
                    continue
                val = int.from_bytes(datos[i:i + n], 'big')
                if any(rn == n and lo <= val <= hi
                       for rn, lo, hi in self.rangos_codigo):
                    elegido = (val, n)
                    break
            if elegido is None:
                n = None
                for cand in sorted(largos, reverse=True):
                    if i + cand <= len(datos):
                        n = cand
                        break
                if n is None:
                    break
                elegido = (int.from_bytes(datos[i:i + n], 'big'), n)
            out.append(elegido)
            i += elegido[1]
        return out

    def cid(self, code, nbytes=None):
        code = int(code)
        if nbytes is not None:
            nbytes = int(nbytes)
            clave = (nbytes, code)
            if clave in self.cid_chars:
                return self.cid_chars[clave]
            for n, lo, hi, cid0 in self.cid_rangos:
                if n == nbytes and lo <= code <= hi:
                    return cid0 + (code - lo)
            return code
        # Sin longitud explícita: probar la longitud natural y luego el resto.
        natural = 2 if code > 0xFF else 1
        for n in [natural] + [x for x in self.longitudes() if x != natural]:
            clave = (n, code)
            if clave in self.cid_chars:
                return self.cid_chars[clave]
            for rn, lo, hi, cid0 in self.cid_rangos:
                if rn == n and lo <= code <= hi:
                    return cid0 + (code - lo)
        return code

    def decodificar_cids(self, datos):
        return [self.cid(v, n) for v, n in self.segmentar(datos)]

    def decodificar(self, datos):
        """Alias de ``decodificar_cids`` (bytes -> lista de CIDs)."""
        return self.decodificar_cids(datos)

    def mapear_codigos(self, datos):
        """Bytes -> lista de ``(codigo, nbytes, cid)``."""
        return [(v, n, self.cid(v, n)) for v, n in self.segmentar(datos)]

    def info(self):
        return {
            'nombre': self.nombre, 'vertical': self.vertical,
            'wmode': self.wmode, 'identidad': self.identidad,
            'usecmap': self.usecmap, 'longitudes': self.longitudes(),
            'codespaces': list(self.rangos_codigo),
            'n_cidchars': len(self.cid_chars),
            'n_cidranges': len(self.cid_rangos),
        }


# ---------------------------------------------------------------------------
# 2b. CMaps predefinidos: tabla, registro y carga en tiempo de ejecución.
# ---------------------------------------------------------------------------
#
# Los CMaps CJK predefinidos de Adobe (Adobe-GB1/CNS1/Japan1/Korea1/KR) son
# datos externos muy voluminosos (decenas de kilobytes a varios MB cada uno).
# Este módulo no los incrusta: deja la tabla de nombres y su estructura
# (familia, recurso, WMode y fichero convencional) y un cargador que los lee
# de ``CMAPS_REGISTRADOS``/``CMAPS_UNICODE_REGISTRADOS`` o de un directorio
# de CMaps en disco (``CORCHETE_CMAP_DIR``/``PDF_ARENA_CMAP_DIR``,
# ``CMAP_DIRECTORIOS`` o el argumento ``directorio``).  Identity-H/V sí están
# implementados de forma nativa.

_CMAPS_CJK = {
    # familia: [(nombre, wmode, recurso)]
    'Adobe-GB1': [
        ('GB-EUC-H', 0, 'Adobe-GB1-UCS2'), ('GB-EUC-V', 1, 'Adobe-GB1-UCS2'),
        ('GBpc-EUC-H', 0, 'Adobe-GB1-UCS2'), ('GBpc-EUC-V', 1, 'Adobe-GB1-UCS2'),
        ('GBK-EUC-H', 0, 'Adobe-GB1-UCS2'), ('GBK-EUC-V', 1, 'Adobe-GB1-UCS2'),
        ('GBKp-EUC-H', 0, 'Adobe-GB1-UCS2'), ('GBKp-EUC-V', 1, 'Adobe-GB1-UCS2'),
        ('GBK2K-H', 0, 'Adobe-GB1-UCS2'), ('GBK2K-V', 1, 'Adobe-GB1-UCS2'),
        ('UniGB-UCS2-H', 0, 'Adobe-GB1-UCS2'),
        ('UniGB-UCS2-V', 1, 'Adobe-GB1-UCS2'),
        ('UniGB-UTF16-H', 0, 'Adobe-GB1-UCS2'),
        ('UniGB-UTF16-V', 1, 'Adobe-GB1-UCS2'),
    ],
    'Adobe-CNS1': [
        ('B5pc-H', 0, 'Adobe-CNS1-UCS2'), ('B5pc-V', 1, 'Adobe-CNS1-UCS2'),
        ('HKscs-B5-H', 0, 'Adobe-CNS1-UCS2'),
        ('HKscs-B5-V', 1, 'Adobe-CNS1-UCS2'),
        ('ETen-B5-H', 0, 'Adobe-CNS1-UCS2'),
        ('ETen-B5-V', 1, 'Adobe-CNS1-UCS2'),
        ('ETenms-B5-H', 0, 'Adobe-CNS1-UCS2'),
        ('ETenms-B5-V', 1, 'Adobe-CNS1-UCS2'),
        ('CNS-EUC-H', 0, 'Adobe-CNS1-UCS2'),
        ('CNS-EUC-V', 1, 'Adobe-CNS1-UCS2'),
        ('UniCNS-UCS2-H', 0, 'Adobe-CNS1-UCS2'),
        ('UniCNS-UCS2-V', 1, 'Adobe-CNS1-UCS2'),
        ('UniCNS-UTF16-H', 0, 'Adobe-CNS1-UCS2'),
        ('UniCNS-UTF16-V', 1, 'Adobe-CNS1-UCS2'),
    ],
    'Adobe-Japan1': [
        ('H', 0, 'Adobe-Japan1-UCS2'), ('V', 1, 'Adobe-Japan1-UCS2'),
        ('83pv-RKSJ-H', 0, 'Adobe-Japan1-UCS2'),
        ('90ms-RKSJ-H', 0, 'Adobe-Japan1-UCS2'),
        ('90ms-RKSJ-V', 1, 'Adobe-Japan1-UCS2'),
        ('90msp-RKSJ-H', 0, 'Adobe-Japan1-UCS2'),
        ('90msp-RKSJ-V', 1, 'Adobe-Japan1-UCS2'),
        ('90pv-RKSJ-H', 0, 'Adobe-Japan1-UCS2'),
        ('Add-RKSJ-H', 0, 'Adobe-Japan1-UCS2'),
        ('Add-RKSJ-V', 1, 'Adobe-Japan1-UCS2'),
        ('EUC-H', 0, 'Adobe-Japan1-UCS2'),
        ('EUC-V', 1, 'Adobe-Japan1-UCS2'),
        ('Ext-RKSJ-H', 0, 'Adobe-Japan1-UCS2'),
        ('Ext-RKSJ-V', 1, 'Adobe-Japan1-UCS2'),
        ('UniJIS-UCS2-H', 0, 'Adobe-Japan1-UCS2'),
        ('UniJIS-UCS2-V', 1, 'Adobe-Japan1-UCS2'),
        ('UniJIS-UCS2-HW-H', 0, 'Adobe-Japan1-UCS2'),
        ('UniJIS-UCS2-HW-V', 1, 'Adobe-Japan1-UCS2'),
        ('UniJIS-UTF16-H', 0, 'Adobe-Japan1-UCS2'),
        ('UniJIS-UTF16-V', 1, 'Adobe-Japan1-UCS2'),
        ('UniJIS2004-UTF16-H', 0, 'Adobe-Japan1-UCS2'),
        ('UniJIS2004-UTF16-V', 1, 'Adobe-Japan1-UCS2'),
        ('UniJISX0213-UTF32-H', 0, 'Adobe-Japan1-UCS2'),
        ('UniJISX0213-UTF32-V', 1, 'Adobe-Japan1-UCS2'),
    ],
    'Adobe-Korea1': [
        ('KSC-EUC-H', 0, 'Adobe-Korea1-UCS2'),
        ('KSC-EUC-V', 1, 'Adobe-Korea1-UCS2'),
        ('KSCms-UHC-H', 0, 'Adobe-Korea1-UCS2'),
        ('KSCms-UHC-V', 1, 'Adobe-Korea1-UCS2'),
        ('KSCms-UHC-HW-H', 0, 'Adobe-Korea1-UCS2'),
        ('KSCms-UHC-HW-V', 1, 'Adobe-Korea1-UCS2'),
        ('KSCpc-EUC-H', 0, 'Adobe-Korea1-UCS2'),
        ('UniKS-UCS2-H', 0, 'Adobe-Korea1-UCS2'),
        ('UniKS-UCS2-V', 1, 'Adobe-Korea1-UCS2'),
        ('UniKS-UTF16-H', 0, 'Adobe-Korea1-UCS2'),
        ('UniKS-UTF16-V', 1, 'Adobe-Korea1-UCS2'),
    ],
    'Adobe-KR': [
        ('UniKR-UTF16-H', 0, 'Adobe-KR-UCS2'),
        ('UniKR-UTF16-V', 1, 'Adobe-KR-UCS2'),
    ],
}

CMAPS_PREDEFINIDOS = {
    'Identity-H': {
        'wmode': 0, 'vertical': False, 'familia': 'Identity',
        'recurso': 'Identity-H', 'archivo': 'Identity-H', 'nativo': True,
    },
    'Identity-V': {
        'wmode': 1, 'vertical': True, 'familia': 'Identity',
        'recurso': 'Identity-V', 'archivo': 'Identity-V', 'nativo': True,
    },
}
for _familia, _lista in _CMAPS_CJK.items():
    for _nom, _wm, _rec in _lista:
        CMAPS_PREDEFINIDOS[_nom] = {
            'wmode': _wm, 'vertical': bool(_wm == 1), 'familia': _familia,
            'recurso': _rec, 'archivo': _nom, 'nativo': False,
        }
CMAPS_CJK = _CMAPS_CJK
del _familia, _lista, _nom, _wm, _rec

# Registros y caché de carga runtime.
CMAPS_REGISTRADOS = {}
CMAPS_UNICODE_REGISTRADOS = {}
CMAP_DIRECTORIOS = []
_CMAP_CACHE = {}
_CMAPS_CARGANDO = set()
_DIRECTORIOS_CMAP_BASE = (
    'recursos/cmaps', 'cmaps', 'data/cmaps',
)


def directorios_cmap_predefinidos():
    """Directorios donde se buscan CMaps predefinidos en disco, en orden."""
    import os
    out = []
    for var in ('CORCHETE_CMAP_DIR', 'PDF_ARENA_CMAP_DIR'):
        val = os.environ.get(var)
        if val:
            for trozo in val.split(os.pathsep):
                if trozo and trozo not in out:
                    out.append(trozo)
    for d in CMAP_DIRECTORIOS:
        if d and d not in out:
            out.append(str(d))
    aqui = os.path.dirname(os.path.abspath(__file__))
    for rel in _DIRECTORIOS_CMAP_BASE:
        d = os.path.join(aqui, rel)
        if d not in out:
            out.append(d)
    for d in ('/usr/share/poppler/cMap', '/usr/local/share/poppler/cMap',
              '/opt/homebrew/share/poppler/cMap',
              '/usr/share/ghostscript/Resource/CMap',
              '/usr/share/fonts/cmap'):
        if d not in out:
            out.append(d)
    return out


def registrar_cmap_predefinido(nombre, datos=None, cmap=None, estricto=True):
    """Registra un CMap predefinido en memoria (nombre -> CMap/bytes/texto).

    Si se pasa ``cmap`` (``CMap`` o ``CMapUnicode``) se usa tal cual; si se
    pasan ``datos`` (bytes o str) se parsean perezosamente la primera vez.
    Devuelve el CMap registrado (o los datos).
    """
    nom = _nombre(nombre)
    if not nom:
        raise ValueError('nombre de CMap vacío')
    if cmap is not None:
        if isinstance(cmap, (CMap, CMapUnicode)):
            CMAPS_REGISTRADOS[nom] = cmap
            _CMAP_CACHE.pop(nom, None)
            return cmap
        datos = cmap
    if datos is None:
        raise ValueError('registrar_cmap_predefinido necesita datos o cmap')
    CMAPS_REGISTRADOS[nom] = datos
    _CMAP_CACHE.pop(nom, None)
    return datos


registrar_cmap = registrar_cmap_predefinido


def registrar_cmap_unicode(nombre, datos=None, cmap=None):
    """Registra un ToUnicode con nombre para resolver ``usecmap``."""
    nom = _nombre(nombre)
    if not nom:
        raise ValueError('nombre de CMap vacío')
    if cmap is not None:
        CMAPS_UNICODE_REGISTRADOS[nom] = cmap
        return cmap
    CMAPS_UNICODE_REGISTRADOS[nom] = datos
    return datos


def _resolver_cmap_unicode(um, resolver):
    if isinstance(um, CMapUnicode):
        return um
    if not isinstance(um, str):
        return None
    nom = _nombre(um)
    if resolver is not None:
        try:
            r = resolver(nom)
        except Exception:
            r = None
        if isinstance(r, CMapUnicode):
            return r
        if isinstance(r, (bytes, bytearray, str)):
            return CMapUnicode.parse(r, nombre=nom)
    if nom in CMAPS_UNICODE_REGISTRADOS:
        r = CMAPS_UNICODE_REGISTRADOS[nom]
        if isinstance(r, CMapUnicode):
            return r
        if isinstance(r, (bytes, bytearray, str)):
            obj = CMapUnicode.parse(r, nombre=nom)
            CMAPS_UNICODE_REGISTRADOS[nom] = obj
            return obj
    return None


def _leer_fichero_cmap(nombre, directorio=None):
    import os
    dirs = []
    if directorio:
        if isinstance(directorio, (list, tuple)):
            dirs.extend(str(d) for d in directorio)
        else:
            dirs.append(str(directorio))
    dirs.extend(directorios_cmap_predefinidos())
    meta = CMAPS_PREDEFINIDOS.get(nombre, {})
    rels = [nombre, nombre + '.cmap',
            (meta.get('familia') or '') + '/' + nombre,
            (meta.get('recurso') or '') + '/' + nombre]
    vistos = set()
    for d in dirs:
        for rel in rels:
            if not rel or '/' in rel and rel.startswith('/'):
                continue
            ruta = os.path.join(d, rel)
            if ruta in vistos:
                continue
            vistos.add(ruta)
            try:
                if os.path.isfile(ruta):
                    with open(ruta, 'rb') as fh:
                        return fh.read()
            except OSError:
                continue
    return None


def cargar_cmap_predefinido(nombre, directorio=None, estricto=True,
                            cache=True):
    """Carga (y cachea) un CMap predefinido por nombre.

    * ``Identity-H``/``Identity-V`` se construyen nativamente.
    * Si el nombre está en ``CMAPS_REGISTRADOS`` se devuelve/parsea.
    * Si hay un fichero con ese nombre en ``directorio`` o en
      ``directorios_cmap_predefinidos()`` se lee y se parsea.
    * Si no está y ``estricto`` es True lanza ``FileNotFoundError``; si es
      False devuelve ``None`` (los llamadores de PDF suelen degradar a
      Identity-H anotando el nombre ausente).
    """
    nom = _nombre(nombre) or 'Identity-H'
    if nom in ('Identity-H', 'Identity-V'):
        return CMap.identity(nom)
    if cache and nom in _CMAP_CACHE:
        return _CMAP_CACHE[nom]
    if nom in CMAPS_REGISTRADOS:
        valor = CMAPS_REGISTRADOS[nom]
        if isinstance(valor, (CMap, CMapUnicode)):
            if cache:
                _CMAP_CACHE[nom] = valor
            return valor
        if isinstance(valor, (bytes, bytearray, str)):
            if nom in _CMAPS_CARGANDO:
                return None
            _CMAPS_CARGANDO.add(nom)
            try:
                obj = CMap.parse(valor, nombre=nom,
                                 directorio_cmap=directorio)
                CMAPS_REGISTRADOS[nom] = obj
                if cache:
                    _CMAP_CACHE[nom] = obj
                return obj
            finally:
                _CMAPS_CARGANDO.discard(nom)
    datos = _leer_fichero_cmap(nom, directorio=directorio)
    if datos is not None:
        if nom in _CMAPS_CARGANDO:
            return None
        _CMAPS_CARGANDO.add(nom)
        try:
            obj = CMap.parse(datos, nombre=nom, directorio_cmap=directorio)
            if cache:
                _CMAP_CACHE[nom] = obj
            return obj
        finally:
            _CMAPS_CARGANDO.discard(nom)
    if estricto:
        raise FileNotFoundError(
            'CMap predefinido %r no incrustado; registre los datos con '
            'registrar_cmap_predefinido o indique un directorio con CMaps '
            '(CORCHETE_CMAP_DIR/CMAP_DIRECTORIOS)' % nom)
    return None


def cmaps_disponibles(directorio=None):
    """Nombres de CMaps conocidos: tabla + registrados + ficheros hallados.

    ``directorio`` (str o lista) añade directorios concretos a la búsqueda.
    """
    import os
    out = set(CMAPS_PREDEFINIDOS)
    out.update(CMAPS_REGISTRADOS)
    dirs = []
    if directorio:
        if isinstance(directorio, (list, tuple)):
            dirs.extend(str(x) for x in directorio)
        else:
            dirs.append(str(directorio))
    dirs.extend(directorios_cmap_predefinidos())
    for d in dirs:
        try:
            if os.path.isdir(d):
                for n in os.listdir(d):
                    ruta = os.path.join(d, n)
                    if os.path.isfile(ruta):
                        out.add(n[:-5] if n.endswith('.cmap') else n)
        except OSError:
            pass
    return sorted(out)


def cmap_desde_valor(valor, nombre='', resolver=None, directorio_cmap=None,
                     estricto=False):
    """Convierte un ``/Encoding`` de PDF (nombre, bytes, stream, CMap) a CMap.

    Devuelve ``(cmap, faltante)`` donde ``faltante`` es el nombre predefinido
    que no estaba disponible y por el que se degradó a Identity-H.
    """
    def _bytes_de(v):
        if isinstance(v, (bytes, bytearray, memoryview)):
            return bytes(v)
        if isinstance(v, str):
            return None
        if isinstance(v, dict):
            for k in ('datos', 'data', 'stream'):
                if k in v:
                    d = v[k]
                    return d() if callable(d) else d
            return None
        if hasattr(v, 'datos'):
            d = v.datos
            return d() if callable(d) else d
        return None

    if isinstance(valor, CMap):
        return valor, None
    if isinstance(valor, CMapUnicode):
        raise TypeError('se esperaba un CMap de codificación, no ToUnicode')
    if valor is None:
        return CMap.identity('Identity-H'), None
    if isinstance(valor, str):
        texto = valor
        # ¿Es un CMap embebido en texto o un nombre?
        if ('begincodespacerange' in texto or 'begincidrange' in texto
                or 'begincidchar' in texto or 'usecmap' in texto
                or '/CMapName' in texto):
            return CMap.parse(texto, nombre=nombre, resolver=resolver,
                              directorio_cmap=directorio_cmap), None
        nom = _nombre(texto) or 'Identity-H'
        if nom in ('Identity-H', 'Identity-V'):
            return CMap.identity(nom), None
        cm = cargar_cmap_predefinido(nom, directorio=directorio_cmap,
                                     estricto=estricto)
        if cm is None:
            obj = CMap.identity('Identity-V' if nom.endswith('-V') else 'Identity-H')
            obj.nombre = nom
            return obj, nom
        if isinstance(cm, CMapUnicode):
            cm = CMap.identity('Identity-H')
        return cm, None
    crudo = _bytes_de(valor)
    if crudo is not None:
        if isinstance(crudo, str):
            return cmap_desde_valor(crudo, nombre=nombre, resolver=resolver,
                                    directorio_cmap=directorio_cmap,
                                    estricto=estricto)
        limpio = crudo.strip()
        if limpio in (b'Identity', b'/Identity') or (
                limpio.startswith(b'/') and b'\n' not in limpio
                and b' ' not in limpio and len(limpio) < 64):
            nom = _nombre(limpio.decode('latin1', 'replace')) or 'Identity-H'
            return cmap_desde_valor(nom, nombre=nombre, resolver=resolver,
                                    directorio_cmap=directorio_cmap,
                                    estricto=estricto)
        if b'begincodespacerange' in crudo or b'begincidrange' in crudo \
                or b'begincidchar' in crudo or b'/CMapName' in crudo \
                or b'usecmap' in crudo:
            return CMap.parse(crudo, nombre=nombre, resolver=resolver,
                              directorio_cmap=directorio_cmap), None
        # Nombre en bytes sin barra (p. ej. b'/Identity-V')
        try:
            nom = _nombre(limpio.decode('latin1')) or 'Identity-H'
        except Exception:
            nom = 'Identity-H'
        return cmap_desde_valor(nom, nombre=nombre, resolver=resolver,
                                directorio_cmap=directorio_cmap,
                                estricto=estricto)
    return CMap.identity('Identity-H'), None


# ---------------------------------------------------------------------------
# 2c. Métricas /W, /W2 (CID) y /DW2.
# ---------------------------------------------------------------------------

def anchos_desde_W(W, DW=1000):
    """Convierte el array /W de un CIDFont en callable ``cid -> ancho``."""
    tabla = {}
    if isinstance(W, (list, tuple)):
        i = 0
        n = len(W)
        while i < n:
            c = W[i]
            if not isinstance(c, (int, float)):
                i += 1
                continue
            c = int(c)
            if i + 1 < n and isinstance(W[i + 1], (list, tuple)):
                for j, w in enumerate(W[i + 1]):
                    try:
                        tabla[c + j] = float(w)
                    except (TypeError, ValueError):
                        pass
                i += 2
            elif i + 2 < n:
                try:
                    c2 = int(W[i + 1])
                    w = float(W[i + 2])
                    for k in range(c, min(c2, c + 65536) + 1):
                        tabla[k] = w
                except (TypeError, ValueError):
                    pass
                i += 3
            else:
                break

    def consulta(cid):
        return tabla.get(int(cid), float(DW))
    consulta.tabla = tabla
    return consulta


def anchos_desde_W2(W2, DW2=(880, -1000), VX=0.0):
    """Convierte /W2 en callable ``cid -> (w1y, vx, vy)`` (métricas verticales).

    ``DW2`` es ``[w1y, v_y]`` (por defecto ``[880, -1000]``); el valor por
    defecto de ``v_x`` es ``VX`` (0.0 salvo que se indique; algunos visores
    usan ``w0/2`` como origen vertical por defecto y pueden pasar ``VX`` o
    dar ``W2`` explícito).  Se acepta también un ``DW2`` de tres números
    ``[w1y, v_y, v_x]`` como extensión práctica.

    ``W2`` tiene las dos formas del ISO 32000:
      * ``c [w1y1 vx1 vy1 w1y2 vx2 vy2 ...]`` (grupos de tres por CID)
      * ``c1 c2 w1y vx vy`` (rango inclusivo)
    """
    w1y_def = float(DW2[0]) if DW2 and len(DW2) >= 1 else 880.0
    vy_def = float(DW2[1]) if DW2 and len(DW2) >= 2 else -1000.0
    vx_def = float(VX)
    if DW2 and len(DW2) >= 3:
        vx_def = float(DW2[2])
    defecto = (w1y_def, vx_def, vy_def)
    tabla = {}
    if isinstance(W2, (list, tuple)):
        i = 0
        n = len(W2)
        while i < n:
            c = W2[i]
            if not isinstance(c, (int, float, str)):
                i += 1
                continue
            try:
                c = int(c)
            except (TypeError, ValueError):
                i += 1
                continue
            if i + 1 < n and isinstance(W2[i + 1], (list, tuple)):
                lista = W2[i + 1]
                for j in range(0, len(lista) - 2, 3):
                    try:
                        w = float(lista[j])
                        vx = float(lista[j + 1])
                        vy = float(lista[j + 2])
                        tabla[c + j // 3] = (w, vx, vy)
                    except (TypeError, ValueError):
                        pass
                i += 2
            elif i + 4 < n:
                try:
                    c2 = int(W2[i + 1])
                    w = float(W2[i + 2])
                    vx = float(W2[i + 3])
                    vy = float(W2[i + 4])
                    for k in range(c, min(c2, c + 65536) + 1):
                        tabla[k] = (w, vx, vy)
                except (TypeError, ValueError):
                    pass
                i += 5
            else:
                break

    def consulta(cid):
        return tabla.get(int(cid), defecto)
    consulta.tabla = tabla
    consulta.defecto = defecto
    return consulta


# ---------------------------------------------------------------------------
# 3. Type1: cifrado, parser de programa y charstrings.
# ---------------------------------------------------------------------------

def cifrar_type1(datos, r=55665):
    """Cifra datos al estilo Type1 (eexec/charstring), realimentando con el
    byte cifrado. Para descifrar se usa ``descifrar_type1``."""
    out = bytearray()
    c1, c2 = 52845, 22719
    for b in datos:
        c = (b ^ (r >> 8)) & 0xFF
        out.append(c)
        r = (((c + r) * c1 + c2) & 0xFFFF)
    return bytes(out)


def descifrar_type1(datos, r=55665):
    """Descifra datos Type1 cifrados con semilla ``r`` (eexec 55665, charstring 4330)."""
    out = bytearray()
    c1, c2 = 52845, 22719
    for c in datos:
        out.append((c ^ (r >> 8)) & 0xFF)
        r = (((c + r) * c1 + c2) & 0xFFFF)
    return bytes(out)


def _decodificar_pfb(datos):
    """Si `datos` es PFB (segmentos 0x80), devuelve (ascii, binario, cola)."""
    if not datos.startswith(b'\x80\x01'):
        return None
    i = 0
    ascii_part = bytearray()
    binary = bytearray()
    cola = bytearray()
    while i + 2 <= len(datos):
        if datos[i] != 0x80:
            i += 1
            continue
        tipo = datos[i + 1]
        if tipo == 3:
            break
        if i + 6 > len(datos):
            break
        largo = int.from_bytes(datos[i + 2:i + 6], 'little')
        trozo = datos[i + 6:i + 6 + largo]
        if tipo == 1:
            ascii_part.extend(trozo)
        elif tipo == 2:
            binary.extend(trozo)
        else:
            cola.extend(trozo)
        i += 6 + largo
    return bytes(ascii_part), bytes(binary), bytes(cola)


def _limpiar_eexec_hex(region):
    """Si la sección eexec es ASCII hex, la decodifica; si no, la deja igual.

    Admite cola de ceros/``cleartomark`` tras el cifrado hexadecimal. El
    cifrado binario se reconoce porque no puede tener 64 dígitos hex seguidos
    tras el espacio inicial.
    """
    if not region:
        return region
    # Recoge la mayor racha inicial de dígitos hex y espacios.
    i = 0
    n = len(region)
    hexchars = bytearray()
    while i < n:
        b = region[i]
        if b in b' \t\r\n\f\x00':
            i += 1
            continue
        if (48 <= b <= 57) or (65 <= b <= 70) or (97 <= b <= 102):
            hexchars.append(b)
            i += 1
            continue
        break
    if len(hexchars) >= 64:
        # El resto puede ser más hex (con saltos) hasta un token no hex;
        # escanear todo mientras sean hex/espacios y parar al llegar a
        # cleartomark o fin.
        j = i
        partes = [bytes(hexchars)]
        while j < n:
            b = region[j]
            if b in b' \t\r\n\f\x00':
                j += 1
                continue
            if (48 <= b <= 57) or (65 <= b <= 70) or (97 <= b <= 102):
                partes.append(bytes([b]))
                j += 1
                continue
            break
        hexchars = bytearray(b''.join(partes))
        if len(hexchars) % 2:
            hexchars = hexchars[:-1]
        try:
            return bytes.fromhex(bytes(hexchars).decode('ascii'))
        except ValueError:
            pass
    limpio = bytes(b for b in region if b not in b' \t\r\n\f\0')
    if len(limpio) >= 4 and len(limpio) % 2 == 0:
        if all((48 <= b <= 57) or (65 <= b <= 70) or (97 <= b <= 102) for b in limpio):
            try:
                return bytes.fromhex(limpio.decode('ascii'))
            except ValueError:
                pass
    return region


def _eexec_descifrado(datos, length1=None, length2=None):
    """Devuelve (claro_bytes, cuerpo_descifrado_sin_4_bytes, eexec_bytes)."""
    pfb = _decodificar_pfb(datos)
    if pfb is not None:
        claro_pfb, binario_pfb, cola_pfb = pfb
        # El segmento ASCII puede contener eexec seguido de todo el binario.
        idx = claro_pfb.find(b'eexec')
        if idx >= 0:
            claro = claro_pfb[:idx + 5]
            # En PFB el binario va en un segmento propio tras el ASCII del
            # eexec; el resto ASCII suele ser sólo espacio/cifra hex.
            resto_ascii = claro_pfb[idx + 5:]
            if binario_pfb:
                region = binario_pfb
            else:
                region = _limpiar_eexec_hex(resto_ascii)
        else:
            claro = claro_pfb
            region = _limpiar_eexec_hex(binario_pfb)
        desc = descifrar_type1(region, 55665)
        return claro, (desc[4:] if len(desc) >= 4 else b''), region

    if length1 is not None and length1 >= 0:
        claro = bytes(datos[:length1])
        if length2 is not None and length2 > 0:
            region = bytes(datos[length1:length1 + length2])
        else:
            region = bytes(datos[length1:])
    else:
        idx = datos.find(b'eexec')
        if idx < 0:
            raise ValueError('el programa Type1 no contiene eexec')
        fin = idx + 5
        # El separador tras eexec suele ser un salto de línea; el binario
        # comienza inmediatamente después (no se recorta binario).
        j = fin
        if j < len(datos) and datos[j:j + 2] == b'\r\n':
            j += 2
        elif j < len(datos) and datos[j:j + 1] in (b'\n', b'\r'):
            j += 1
        else:
            while j < len(datos) and datos[j] in b' \t':
                j += 1
        claro = bytes(datos[:j])
        region = bytes(datos[j:])
    region = _limpiar_eexec_hex(region)
    desc = descifrar_type1(region, 55665)
    cuerpo = desc[4:] if len(desc) >= 4 else b''
    return claro, cuerpo, region


def descifrar_charstring(cifrado, len_iv=4):
    """Descifra un charstring Type1 y quita los ``len_iv`` bytes de sal."""
    if len_iv is None:
        len_iv = 4
    if len_iv < 0:
        return bytes(cifrado)
    plano = descifrar_type1(cifrado, 4330)
    return plano[len_iv:] if len_iv < len(plano) else b''


def cifrar_charstring(plano, len_iv=4, sal=None):
    """Cifra un charstring Type1 (útil para pruebas y generadores)."""
    if len_iv < 0:
        return bytes(plano)
    if len_iv is None:
        len_iv = 4
    if sal is None:
        sal = b'\x00' * len_iv
    sal = bytes(sal)[:len_iv].ljust(len_iv, b'\x00')
    return cifrar_type1(sal + plano, 4330)


@dataclass
class ProgramaType1:
    nombre: str = ''
    matriz: tuple = MATRIZ_FUENTE_DEFECTO
    caja: tuple | None = None
    encoding: dict = field(default_factory=dict)   # code -> glyph name
    len_iv: int = 4
    subrs: list = field(default_factory=list)       # bytes descifrados
    charstrings: dict = field(default_factory=dict) # nombre -> bytes descifrados
    claro: bytes = b''
    cuerpo: bytes = b''


_RE_LENIV = re.compile(rb'/lenIV\s+(-?\d+)')
_RE_FONTNAME = re.compile(rb'/FontName\s*/([^\s\[\]()<>{}]+)')
_RE_FONTMATRIX = re.compile(rb'/FontMatrix\s*\[([^\]]*)\]')
_RE_FONTBBOX = re.compile(rb'/FontBBox\s*(?:\{([^}]*)\}|\[([^\]]*)\])')
_RE_ENC_PUT = re.compile(rb'dup\s+(\d+)\s*/([^\s\[\]()<>{}%]+)\s+put')
_RE_SUBR = re.compile(rb'\bdup\s+(\d+)\s+(\d+)\s+RD[\s]')
_RE_CS = re.compile(rb'/([^\x00-\x20/\[\]()<>{}%]+)\s+(\d+)\s+RD[\s]')


def leer_type1(datos, length1=None, length2=None, length3=None):
    """Analiza un programa Type1 (FontFile) y devuelve un ``ProgramaType1``."""
    datos = bytes(datos)
    claro, cuerpo, _region = _eexec_descifrado(datos, length1, length2)
    # --- metadatos de la parte clara ---
    txt = claro.decode('latin1', 'replace')
    nombre = ''
    m = _RE_FONTNAME.search(claro)
    if m:
        nombre = m.group(1).decode('latin1', 'replace')
    matriz = MATRIZ_FUENTE_DEFECTO
    m = _RE_FONTMATRIX.search(claro)
    if m:
        try:
            vals = [float(x) for x in m.group(1).replace(b'{', b' ').replace(b'}', b' ').split()]
            if len(vals) == 6:
                matriz = tuple(vals)
        except ValueError:
            pass
    caja = None
    m = _RE_FONTBBOX.search(claro)
    if m:
        crudo = m.group(1) if m.group(1) is not None else m.group(2)
        try:
            vals = [float(x) for x in crudo.replace(b'{', b' ').replace(b'}', b' ').split()]
            if len(vals) == 4:
                caja = tuple(vals)
        except ValueError:
            pass
    encoding = {}
    for mc in _RE_ENC_PUT.finditer(claro):
        code = int(mc.group(1))
        if 0 <= code <= 255:
            encoding[code] = mc.group(2).decode('latin1', 'replace')
    # --- parte privada cifrada ---
    m = _RE_LENIV.search(cuerpo)
    len_iv = int(m.group(1)) if m else 4
    # La búsqueda de /CharStrings y /Subrs se hace en los bytes descifrados;
    # el cuerpo puede tener binario, así que se localiza la cabecera textual.
    pos_cs = cuerpo.find(b'/CharStrings')
    if pos_cs < 0:
        pos_cs = len(cuerpo)
    pos_subrs = cuerpo.find(b'/Subrs')
    subrs = []
    if 0 <= pos_subrs < pos_cs:
        region_sub = cuerpo[pos_subrs:pos_cs]
        cursor = 0
        while cursor < len(region_sub):
            m = _RE_SUBR.search(region_sub, cursor)
            if not m:
                break
            idx = int(m.group(1))
            largo = int(m.group(2))
            ini = m.end()
            if ini + largo > len(region_sub):
                break
            bruto = region_sub[ini:ini + largo]
            try:
                limpio = descifrar_charstring(bruto, len_iv)
            except Exception:
                limpio = b''
            while len(subrs) <= idx:
                subrs.append(b'')
            subrs[idx] = limpio
            cursor = ini + largo
    charstrings = {}
    region_cs = cuerpo[pos_cs:] if pos_cs < len(cuerpo) else b''
    cursor = 0
    while cursor < len(region_cs):
        m = _RE_CS.search(region_cs, cursor)
        if not m:
            break
        nom = m.group(1).decode('latin1', 'replace')
        largo = int(m.group(2))
        ini = m.end()
        if ini + largo > len(region_cs):
            break
        bruto = region_cs[ini:ini + largo]
        try:
            limpio = descifrar_charstring(bruto, len_iv)
        except Exception:
            limpio = b''
        charstrings[nom] = limpio
        cursor = ini + largo
    return ProgramaType1(nombre=nombre, matriz=matriz, caja=caja,
                         encoding=encoding, len_iv=len_iv, subrs=subrs,
                         charstrings=charstrings, claro=claro, cuerpo=cuerpo)


def _sesgo_subrs(n):
    if n < 1240:
        return 107
    if n < 33900:
        return 1131
    return 32768


class _Charstring:
    """Intérprete común de charstrings Type1/Type2 a contornos."""
    def __init__(self, subrs=None, gsubrs=None, tipo=1):
        self.subrs = list(subrs or [])
        self.gsubrs = list(gsubrs or [])
        self.tipo = tipo
        self.contornos = []
        self.actual = None
        self.punto = (0.0, 0.0)
        self.inicio = (0.0, 0.0)
        self.ancho = 0.0
        self.pila = []
        self.pila_otros = []
        self.hints = 0
        self._profundidad = 0
        self._width_pendiente = (tipo == 2)

    def _nuevo_contorno(self, x, y):
        self.actual = [('m', float(x), float(y))]
        self.contornos.append(self.actual)
        self.punto = (float(x), float(y))
        self.inicio = (float(x), float(y))

    def _linea(self, x, y):
        if self.actual is None:
            self._nuevo_contorno(*self.punto)
        self.actual.append(('l', float(x), float(y)))
        self.punto = (float(x), float(y))

    def _cubica(self, x1, y1, x2, y2, x3, y3):
        if self.actual is None:
            self._nuevo_contorno(*self.punto)
        self.actual.append(('c', float(x1), float(y1), float(x2), float(y2),
                            float(x3), float(y3)))
        self.punto = (float(x3), float(y3))

    def _rel(self, dx, dy):
        return self.punto[0] + dx, self.punto[1] + dy

    def _pop(self, n=1):
        if n <= 0:
            return []
        if len(self.pila) < n:
            vals = [0.0] * (n - len(self.pila)) + self.pila
            self.pila = []
            return vals
        vals = self.pila[-n:]
        del self.pila[-n:]
        return vals

    def _tomar_todo(self):
        vals = self.pila
        self.pila = []
        return vals

    def _curva_hv(self, args, es_hv):
        """hvcurveto (es_hv=True) / vhcurveto, con grupo de 4 y extra Type2."""
        # Implementación fiel a Type2/Type1 para el caso usual de 4* n args,
        # con el último operando extra opcional de Type2.
        vals = list(args)
        while len(vals) >= 4:
            extra = len(vals) == 5
            if es_hv:
                dx1 = vals[0]
                dx2, dy2, dy3 = vals[1], vals[2], vals[3]
                dy1 = vals[4] if extra else 0.0
                dx3 = 0.0
                x, y = self.punto
                c1 = (x + dx1, y + dy1)
                c2 = (c1[0] + dx2, c1[1] + dy2)
                fin = (c2[0] + dx3, c2[1] + dy3)
                self._cubica(c1[0], c1[1], c2[0], c2[1], fin[0], fin[1])
            else:
                dy1 = vals[0]
                dx2, dy2, dx3 = vals[1], vals[2], vals[3]
                dx1 = vals[4] if extra else 0.0
                dy3 = 0.0
                x, y = self.punto
                c1 = (x + dx1, y + dy1)
                c2 = (c1[0] + dx2, c1[1] + dy2)
                fin = (c2[0] + dx3, c2[1] + dy3)
                self._cubica(c1[0], c1[1], c2[0], c2[1], fin[0], fin[1])
            vals = vals[5:] if extra else vals[4:]
            es_hv = not es_hv

    def _curva_vv(self, args):
        vals = list(args)
        # vvcurveto: si hay 5k args, el primero es dx1 opcional.
        extra = (len(vals) % 5) == 1
        if extra:
            dx1 = vals[0]
            vals = vals[1:]
        else:
            dx1 = 0.0
        while len(vals) >= 4:
            dy1, dx2, dy2, dy3 = vals[0], vals[1], vals[2], vals[3]
            x, y = self.punto
            c1 = (x + (dx1 if dx1 is not None else 0.0), y + dy1)
            dx1 = 0.0
            c2 = (c1[0] + dx2, c1[1] + dy2)
            fin = (c2[0], c2[1] + dy3)
            self._cubica(c1[0], c1[1], c2[0], c2[1], fin[0], fin[1])
            vals = vals[4:]

    def _curva_hh(self, args):
        vals = list(args)
        # hhcurveto: si hay 5k args, el primero es dy1 opcional.
        extra = (len(vals) % 5) == 1
        if extra:
            dy1 = vals[0]
            vals = vals[1:]
        else:
            dy1 = 0.0
        while len(vals) >= 4:
            dx1, dx2, dy2, dx3 = vals[0], vals[1], vals[2], vals[3]
            x, y = self.punto
            c1 = (x + dx1, y + (dy1 if dy1 is not None else 0.0))
            dy1 = 0.0
            c2 = (c1[0] + dx2, c1[1] + dy2)
            fin = (c2[0] + dx3, c2[1])
            self._cubica(c1[0], c1[1], c2[0], c2[1], fin[0], fin[1])
            vals = vals[4:]

    def ejecutar(self, datos, es_subr=False):
        if self._profundidad > 64:
            return
        self._profundidad += 1
        try:
            self._ejecutar(datos, es_subr)
        finally:
            self._profundidad -= 1

    def _ejecutar(self, datos, es_subr=False):
        i = 0
        n = len(datos)
        while i < n:
            b = datos[i]
            i += 1
            if 32 <= b <= 246:
                self.pila.append(float(b - 139))
                continue
            if 247 <= b <= 250:
                if i >= n:
                    break
                self.pila.append(float((b - 247) * 256 + datos[i] + 108))
                i += 1
                continue
            if 251 <= b <= 254:
                if i >= n:
                    break
                self.pila.append(float(-(b - 251) * 256 - datos[i] - 108))
                i += 1
                continue
            if b == 255:
                if i + 4 > n:
                    break
                v = struct.unpack('>i', datos[i:i + 4])[0]
                i += 4
                if self.tipo == 2:
                    # En Type2 el 255 es 16.16 fixed.
                    self.pila.append(v / 65536.0)
                else:
                    self.pila.append(float(v))
                continue
            if b == 28 and self.tipo == 2:
                if i + 2 > n:
                    break
                v = struct.unpack('>h', datos[i:i + 2])[0]
                i += 2
                self.pila.append(float(v))
                continue
            if b == 12:
                if i >= n:
                    break
                esc = datos[i]
                i += 1
                if not self._escape(esc, datos, i):
                    # puede consumir bytes (hintmask no en Type1)
                    pass
                continue
            if b == 1 or b == 3 or b == 18 or b == 23:
                # hstem/vstem/hstemhm/vstemhm
                vals = self._tomar_todo()
                if self.tipo == 2 and self._width_pendiente:
                    if len(vals) % 2 == 1:
                        vals = vals[1:]
                    self._width_pendiente = False
                self.hints += len(vals) // 2
                continue
            if b == 19 or b == 20:
                # hintmask/cntrmask (Type2): consumir bytes de máscara
                vals = self._tomar_todo()
                if self.tipo == 2 and self._width_pendiente:
                    if len(vals) % 2 == 1:
                        vals = vals[1:]
                    self._width_pendiente = False
                self.hints += len(vals) // 2
                nbytes = (self.hints + 7) // 8
                i = min(n, i + nbytes)
                continue
            if b == 4:  # vmoveto (Type2/1)
                if self.tipo == 2 and self._width_pendiente:
                    if len(self.pila) > 1:
                        del self.pila[0]
                    self._width_pendiente = False
                vals = self._pop(1)
                dy = vals[0]
                x, y = self.punto
                self._nuevo_contorno(x, y + dy)
                continue
            if b == 21:  # rmoveto
                if self.tipo == 2 and self._width_pendiente:
                    if len(self.pila) > 2:
                        del self.pila[0]
                    self._width_pendiente = False
                vals = self._pop(2)
                dx, dy = vals
                x, y = self.punto
                self._nuevo_contorno(x + dx, y + dy)
                continue
            if b == 22:  # hmoveto
                if self.tipo == 2 and self._width_pendiente:
                    if len(self.pila) > 1:
                        del self.pila[0]
                    self._width_pendiente = False
                vals = self._pop(1)
                dx = vals[0]
                x, y = self.punto
                self._nuevo_contorno(x + dx, y)
                continue
            if b == 5:  # rlineto
                vals = self._tomar_todo()
                for k in range(0, len(vals) - 1, 2):
                    x, y = self._rel(vals[k], vals[k + 1])
                    self._linea(x, y)
                continue
            if b == 6:  # hlineto
                vals = self._tomar_todo()
                horiz = True
                for v in vals:
                    x, y = self.punto
                    if horiz:
                        self._linea(x + v, y)
                    else:
                        self._linea(x, y + v)
                    horiz = not horiz
                continue
            if b == 7:  # vlineto
                vals = self._tomar_todo()
                horiz = False
                for v in vals:
                    x, y = self.punto
                    if horiz:
                        self._linea(x + v, y)
                    else:
                        self._linea(x, y + v)
                    horiz = not horiz
                continue
            if b == 8:  # rrcurveto
                vals = self._tomar_todo()
                for k in range(0, len(vals) - 5, 6):
                    x, y = self.punto
                    c1 = (x + vals[k], y + vals[k + 1])
                    c2 = (c1[0] + vals[k + 2], c1[1] + vals[k + 3])
                    fin = (c2[0] + vals[k + 4], c2[1] + vals[k + 5])
                    self._cubica(c1[0], c1[1], c2[0], c2[1], fin[0], fin[1])
                continue
            if b == 24:  # rcurveline
                vals = self._tomar_todo()
                k = 0
                while len(vals) - k >= 8:
                    x, y = self.punto
                    c1 = (x + vals[k], y + vals[k + 1])
                    c2 = (c1[0] + vals[k + 2], c1[1] + vals[k + 3])
                    fin = (c2[0] + vals[k + 4], c2[1] + vals[k + 5])
                    self._cubica(c1[0], c1[1], c2[0], c2[1], fin[0], fin[1])
                    k += 6
                if len(vals) - k >= 2:
                    x, y = self._rel(vals[k], vals[k + 1])
                    self._linea(x, y)
                continue
            if b == 25:  # rlinecurve
                vals = self._tomar_todo()
                k = 0
                while len(vals) - k > 6:
                    if len(vals) - k < 8:
                        break
                    x, y = self._rel(vals[k], vals[k + 1])
                    self._linea(x, y)
                    k += 2
                if len(vals) - k >= 6:
                    x, y = self.punto
                    c1 = (x + vals[k], y + vals[k + 1])
                    c2 = (c1[0] + vals[k + 2], c1[1] + vals[k + 3])
                    fin = (c2[0] + vals[k + 4], c2[1] + vals[k + 5])
                    self._cubica(c1[0], c1[1], c2[0], c2[1], fin[0], fin[1])
                continue
            if b == 26:  # vvcurveto
                self._curva_vv(self._tomar_todo())
                continue
            if b == 27:  # hhcurveto
                self._curva_hh(self._tomar_todo())
                continue
            if b == 30:  # vhcurveto
                self._curva_hv(self._tomar_todo(), es_hv=False)
                continue
            if b == 31:  # hvcurveto
                self._curva_hv(self._tomar_todo(), es_hv=True)
                continue
            if b == 9:  # closepath
                if self.actual is not None:
                    self.actual.append(('h',))
                    self.actual = None
                self.punto = self.inicio
                self.pila.clear()
                continue
            if b == 10:  # callsubr
                vals = self._pop(1)
                num = int(round(vals[0])) if vals else 0
                idx = num + _sesgo_subrs(len(self.subrs))
                if not (0 <= idx < len(self.subrs)) and 0 <= num < len(self.subrs):
                    idx = num
                if 0 <= idx < len(self.subrs) and self._profundidad < 64:
                    self.ejecutar(self.subrs[idx], es_subr=True)
                continue
            if b == 29:  # callgsubr (Type2)
                vals = self._pop(1)
                num = int(round(vals[0])) if vals else 0
                idx = num + _sesgo_subrs(len(self.gsubrs))
                if not (0 <= idx < len(self.gsubrs)) and 0 <= num < len(self.gsubrs):
                    idx = num
                if 0 <= idx < len(self.gsubrs) and self._profundidad < 64:
                    self.ejecutar(self.gsubrs[idx], es_subr=True)
                continue
            if b == 11:  # return
                if es_subr:
                    return
                continue
            if b == 13:  # hsbw (Type1)
                vals = self._pop(2)
                sbx, wx = vals
                self.ancho = wx
                self.punto = (sbx, 0.0)
                self.inicio = self.punto
                continue
            if b == 14:  # endchar
                # En Type2 puede venir ancho (4 args) o seac (4 restantes)
                if self.tipo == 2:
                    vals = self._tomar_todo()
                    if vals:
                        # si hay 4 args: adx ady bchar achar (seac) -> ignorar
                        pass
                else:
                    self.pila.clear()
                return
            if b == 18 or b == 23:
                self._tomar_todo()
                continue
            if b == 15 or b == 16 or b == 17 or b == 20:
                self._tomar_todo()
                continue
            # Operador desconocido: limpiar pila para no contaminar.
            self.pila.clear()

    def _escape(self, esc, datos, i):
        if esc == 0:  # dotsection
            self.pila.clear()
        elif esc in (1, 2):  # vstem3/hstem3
            self._tomar_todo()
        elif esc == 6:  # seac
            vals = self._pop(5)
            if len(vals) == 5:
                asb, adx, ady, bchar, achar = vals
                nom_base = _ASCII_A_NOMBRE.get(int(round(bchar)), '.notdef')
                nom_acento = _ASCII_A_NOMBRE.get(int(round(achar)), '.notdef')
                self.pila_otros.append(('seac', nom_base, nom_acento,
                                        adx, ady, asb))
        elif esc == 7:  # sbw (Type1)
            vals = self._pop(4)
            if len(vals) == 4:
                sbx, sby, wx, wy = vals
                self.ancho = wx
                self.punto = (sbx, sby)
                self.inicio = self.punto
        elif esc == 9:  # abs
            vals = self._pop(1)
            self.pila.append(abs(vals[0]))
        elif esc == 10:  # add
            a, b = self._pop(2)
            self.pila.append(a + b)
        elif esc == 11:  # sub
            a, b = self._pop(2)
            self.pila.append(a - b)
        elif esc == 12:  # div
            a, b = self._pop(2)
            self.pila.append(a / b if b else 0.0)
        elif esc == 14:  # neg
            a = self._pop(1)[0]
            self.pila.append(-a)
        elif esc == 15:  # eq
            a, b = self._pop(2)
            self.pila.append(1.0 if a == b else 0.0)
        elif esc == 18:  # drop
            self._pop(1)
        elif esc == 20:  # put
            self._pop(2)
        elif esc == 21:  # get
            self._pop(1)
            self.pila.append(0.0)
        elif esc == 22:  # ifelse
            s1, s2, v1, v2 = self._pop(4)
            self.pila.append(v1 if v1 <= v2 else s1)
        elif esc == 23:  # random
            self.pila.append(0.5)
        elif esc == 24:  # mul
            a, b = self._pop(2)
            self.pila.append(a * b)
        elif esc == 26:  # sqrt
            a = self._pop(1)[0]
            self.pila.append(math.sqrt(max(0.0, a)))
        elif esc == 27:  # dup
            a = self._pop(1)[0]
            self.pila.extend([a, a])
        elif esc == 28:  # exch
            a, b = self._pop(2)
            self.pila.extend([b, a])
        elif esc == 29:  # index
            n = int(round(self._pop(1)[0]))
            if self.pila:
                n = max(0, min(n, len(self.pila) - 1))
                self.pila.append(self.pila[-1 - n])
        elif esc == 30:  # roll
            j = int(round(self._pop(1)[0]))
            n = int(round(self._pop(1)[0]))
            if n > 0 and len(self.pila) >= n:
                j %= n
                if j:
                    self.pila[-n:] = self.pila[-j:] + self.pila[-n:-j]
        elif esc == 16:  # callothersubr (Type1)
            vals = self._pop(2)
            if len(vals) == 2:
                nargs = int(round(vals[0]))
                num = int(round(vals[1]))
                args = self._pop(max(0, nargs))
                # Flex típico: devolver dos resultados (punto actual) para
                # que `pop pop setcurrentpoint` no desequilibre la pila.
                self.pila_otros.append(('others', num, args))
                self.pila.extend([self.punto[0], self.punto[1]])
        elif esc == 17:  # pop
            self._pop(1)
        elif esc == 33:  # setcurrentpoint
            vals = self._pop(2)
            if len(vals) == 2:
                self.punto = (vals[0], vals[1])
        else:
            # Escapes desconocidos (p. ej. hints Type2 raros): limpiar.
            self.pila.clear()
        return True


def interpretar_charstring_type1(datos, subrs=None, len_iv=0,
                                 charstrings=None, encoding=None):
    """Interpreta un charstring Type1 ya descifrado (o cifrado si len_iv>0).

    Devuelve ``(contornos, ancho)`` en espacio de glifo Type1 (coordenadas
    del charstring, sin aplicar FontMatrix). ``datos`` se considera ya sin
    cifrar; ``len_iv`` sólo se usa si se pasa cifrado con ``cifrar_charstring``
    (parámetro reservado; por compatibilidad se acepta y no se descifra aquí).
    """
    vm = _Charstring(subrs=list(subrs or []), tipo=1)
    vm.ejecutar(datos)
    contornos = list(vm.contornos)
    # Resolver seac (compuestos por nombre de glifo).  La especificación Type1
    # compone dos glifos: la base en su sitio y el acento desplazado por
    # (adx, ady); `asb` sólo afecta a métricas y no se usa al dibujar.
    pendientes = [x for x in vm.pila_otros if x and x[0] == 'seac']
    if pendientes and charstrings:
        for _, nom_base, nom_acento, adx, ady, asb in pendientes:
            base = charstrings.get(nom_base)
            if base:
                sub_b = _Charstring(subrs=list(subrs or []), tipo=1)
                sub_b.ejecutar(base)
                contornos.extend(sub_b.contornos)
            acc = charstrings.get(nom_acento)
            if acc:
                sub = _Charstring(subrs=list(subrs or []), tipo=1)
                sub.ejecutar(acc)
                contornos.extend(_trasladar_contornos(sub.contornos, adx, ady))
    return contornos, vm.ancho


# ---------------------------------------------------------------------------
# 4. Type1 PDF: fuente simple.
# ---------------------------------------------------------------------------

class FuentePDF:
    """Base común de fuentes PDF embebidas (interfaz de proveedor de glifos)."""
    subtipo = 'desconocido'

    def __init__(self, nombre='F1'):
        self.nombre = nombre
        self.basefont = ''
        self.tipo = 'simple'
        self.tamano_bytes = 1
        self.to_unicode = None
        self._cache_glifos = {}

    # -- interfaz texto.py / proveedor ------------------------------------
    def decodificar(self, datos):
        if isinstance(datos, str):
            datos = datos.encode('latin1', 'replace')
        return list(datos)

    def ancho(self, codigo):
        return 0.0

    def glifo(self, codigo):
        raise NotImplementedError

    def filas(self, codigo):
        """8 filas de 8 bits del glifo (o None si el glifo no existe)."""
        g = self.glifo(codigo)
        if g is None:
            return None
        if not g:
            return (0,) * 8
        return _filas_8x8_de_glifo(g)

    # Callable compatible con `texto.Fuente.proveedor_glifo(codigo)`.
    def proveedor_glifo(self, codigo):
        return self.filas(codigo)

    def mascara(self, codigo, tamano, submuestreo=4):
        g = self.glifo(codigo)
        if g is None:
            return Mascara(0, 0, bytearray(), 0, 0, float(tamano))
        return rasterizar_glifo(g, tamano, submuestreo=submuestreo)

    def obtener_proveedor(self):
        return ProveedorFuente(self)

    def texto_unicode(self, datos):
        if isinstance(datos, str):
            datos = datos.encode('latin1', 'replace')
        if self.to_unicode is not None:
            return self.to_unicode.decodificar(datos)
        # Respaldo: códigos simples como Latin-1/ASCII imprimible.
        if self.tipo == 'cid':
            cids = self.decodificar(datos)
            return ''.join(chr(c) if 0 <= c <= 0x10FFFF else '\ufffd' for c in cids)
        return bytes(datos).decode('latin1', 'replace')

    def unicode_codigo(self, codigo):
        if self.to_unicode is not None:
            for n in self.to_unicode.longitudes():
                s = self.to_unicode.texto(codigo, n)
                if s is not None:
                    return s
        if 0 <= codigo <= 0x10FFFF and not 0xD800 <= codigo <= 0xDFFF:
            return chr(codigo)
        return '\ufffd'

    def a_texto(self):
        return VistaTexto(self)


class ProveedorFuente:
    """Proveedor rico de glifos/máscaras y callable compatible con texto.py."""
    def __init__(self, fuente):
        self.fuente = fuente

    def glifo(self, codigo):
        return self.fuente.glifo(codigo)

    def filas(self, codigo):
        return self.fuente.filas(codigo)

    def mascara(self, codigo, tamano, submuestreo=4):
        return self.fuente.mascara(codigo, tamano, submuestreo)

    def ancho(self, codigo):
        return self.fuente.ancho(codigo)

    def __call__(self, codigo):
        return self.filas(codigo)


class VistaTexto:
    """Vista pato de una fuente nuestra con los campos de ``texto.Fuente``.

    Se puede asignar directamente a los campos que use ``texto.py``:
    ``fuente.a_texto().ancho(codigo)``, ``.decodificar(datos)``,
    ``.glifo(codigo)`` y ``.proveedor_glifo`` (llamable).
    """
    def __init__(self, fuente):
        self._f = fuente
        self.nombre = fuente.nombre
        self.basefont = fuente.basefont
        self.tamano_bytes = 2 if fuente.tipo == 'cid' else 1
        self.proveedor_glifo = fuente.proveedor_glifo
        if fuente.tipo == 'cid':
            self.tipo = 'cid'
            self.primeros = 0
            self.widths = None
            self.missing_width = 0
            self.dw = getattr(fuente, 'dw', 1000)
            self.anchos_cid = fuente.ancho
        else:
            self.tipo = 'simple'
            self.primeros = getattr(fuente, 'primeros', 0)
            self.widths = list(getattr(fuente, 'widths', []) or [])
            self.missing_width = getattr(fuente, 'missing_width', 0)
            self.dw = 1000
            self.anchos_cid = None

    def ancho(self, codigo):
        return self._f.ancho(codigo)

    def decodificar(self, datos):
        return self._f.decodificar(datos)

    def glifo(self, codigo):
        filas = self._f.filas(codigo)
        if filas is not None:
            return filas
        try:
            import fuentes
            return fuentes.filas(codigo)
        except Exception:
            return (0,) * 8

    def texto_unicode(self, datos):
        return self._f.texto_unicode(datos)


class FuenteType1(FuentePDF):
    """Fuente simple Type1 con FontFile embebido (eexec + charstrings)."""
    subtipo = 'Type1'

    def __init__(self, programa, nombre='F1', basefont='', encoding=None,
                 widths=None, primeros=0, missing_width=0, to_unicode=None):
        super().__init__(nombre)
        self.programa = programa
        self.basefont = basefont or programa.nombre
        self.encoding = encoding
        self.widths = list(widths) if widths is not None else None
        self.primeros = int(primeros)
        self.missing_width = float(missing_width or 0)
        self.to_unicode = to_unicode
        self.tipo = 'simple'
        self.tamano_bytes = 1
        self._anchos_programa = {}

    def _nombre_glifo(self, codigo):
        if self.encoding is not None:
            n = self.encoding.nombre(codigo)
            if n:
                return n
        if self.programa.encoding:
            n = self.programa.encoding.get(int(codigo) & 0xFF)
            if n:
                return n
        n = _ASCII_A_NOMBRE.get(int(codigo) & 0xFF)
        return n or '.notdef'

    def ancho(self, codigo):
        codigo = int(codigo)
        if self.widths is not None:
            i = codigo - self.primeros
            if 0 <= i < len(self.widths):
                return float(self.widths[i])
            return float(self.missing_width)
        # Sin /Widths: ancho del charstring transformado por FontMatrix.
        g = self._cache_glifos.get(codigo)
        if g is not None and g.ancho is not None:
            return float(g.ancho)
        nom = self._nombre_glifo(codigo)
        cs = self.programa.charstrings.get(nom)
        if cs is None:
            return 0.0
        try:
            _, wx = interpretar_charstring_type1(cs, self.programa.subrs)
        except Exception:
            wx = 0.0
        return float(wx) * self.programa.matriz[0] * 1000.0

    def glifo(self, codigo):
        codigo = int(codigo)
        if codigo in self._cache_glifos:
            return self._cache_glifos[codigo]
        nom = self._nombre_glifo(codigo)
        cs = self.programa.charstrings.get(nom)
        if cs is None and nom != '.notdef':
            nom = '.notdef'
            cs = self.programa.charstrings.get(nom)
        if cs is None:
            g = Glifo(nombre=nom, contornos=[], pintadas=[], ancho=self.ancho(codigo),
                      codigo=codigo, origen='Type1')
            self._cache_glifos[codigo] = g
            return g
        try:
            contornos, wx = interpretar_charstring_type1(
                cs, self.programa.subrs, charstrings=self.programa.charstrings,
                encoding=self.programa.encoding)
        except Exception:
            contornos, wx = [], 0.0
        norm = _transformar_contornos(contornos, self.programa.matriz, 1000.0)
        pintadas = _pintadas_de_contornos(norm)
        g = Glifo(nombre=nom, contornos=norm, pintadas=pintadas,
                  ancho=self.ancho(codigo), codigo=codigo, origen='Type1')
        self._cache_glifos[codigo] = g
        return g


class FuenteCFFSimple(FuentePDF):
    """Fuente simple /Type1 con FontFile3 /Type1C (CFF) embebido."""
    subtipo = 'Type1'

    def __init__(self, programa, nombre='F1', basefont='', encoding=None,
                 widths=None, primeros=0, missing_width=0.0, to_unicode=None):
        super().__init__(nombre)
        self.programa = programa
        self.basefont = basefont or (programa.nombres[0].decode('latin1', 'replace')
                                     if programa.nombres else nombre)
        self.encoding = encoding or CodificacionSimple(_ASCII_A_NOMBRE)
        self.widths = list(widths) if widths is not None else None
        self.primeros = int(primeros)
        self.missing_width = float(missing_width or 0.0)
        self.to_unicode = to_unicode
        self.tipo = 'simple'
        self.tamano_bytes = 1

    def _nombre_glifo(self, codigo):
        return self.encoding.nombre(int(codigo)) or '.notdef'

    def _gid_de_codigo(self, codigo):
        nom = self._nombre_glifo(codigo)
        gid = self.programa.gid_de_nombre(nom)
        if gid is None and nom != '.notdef':
            gid = self.programa.gid_de_nombre('.notdef')
        return gid

    def ancho(self, codigo):
        codigo = int(codigo)
        if self.widths is not None:
            i = codigo - self.primeros
            if 0 <= i < len(self.widths):
                return float(self.widths[i])
            return float(self.missing_width)
        return 0.0

    def glifo(self, codigo):
        codigo = int(codigo)
        if codigo in self._cache_glifos:
            return self._cache_glifos[codigo]
        nom = self._nombre_glifo(codigo)
        gid = self._gid_de_codigo(codigo)
        conts = self.programa.contornos_gid(gid) if gid is not None else []
        g = Glifo(nombre=nom, contornos=conts,
                  pintadas=_pintadas_de_contornos(conts),
                  ancho=self.ancho(codigo), codigo=codigo, origen='Type1/CFF')
        self._cache_glifos[codigo] = g
        return g


def cargar_type1(dic, resolver=None, nombre='F1'):
    """Carga una fuente /Type1 desde su diccionario PDF ya resuelto.

    Acepta ``/FontFile`` clásico (eexec + charstrings) y, como extensión
    práctica, ``/FontFile3`` con CFF/Type1C en una fuente simple.
    ``resolver`` (opcional) resuelve referencias indirectas: se llama con
    cada valor que pueda serlo (debe devolver literales sin cambios). Los
    streams de ``/FontFile`` y ``/ToUnicode`` pueden ser bytes, objetos con
    ``.datos`` o dicts con ``datos``/``__stream__``.
    """
    dic = _resolver(dic, resolver)
    basefont = _nombre(_resolver(_clave(dic, 'BaseFont'), resolver)) or ''
    descriptor = _resolver(_clave(dic, 'FontDescriptor'), resolver)
    if not isinstance(descriptor, dict):
        descriptor = {}
    ff_obj = _resolver(_clave(descriptor, 'FontFile'), resolver)
    if ff_obj is None:
        ff_obj = _resolver(_clave(dic, 'FontFile'), resolver)
    es_cff = False
    if ff_obj is None:
        ff3 = _resolver(_clave(descriptor, 'FontFile3'), resolver)
        if ff3 is None:
            ff3 = _resolver(_clave(dic, 'FontFile3'), resolver)
        if ff3 is not None:
            ff_obj = ff3
            es_cff = True
    enc_val = _resolver(_clave(dic, 'Encoding'), resolver)
    widths = _resolver_valor(_clave(dic, 'Widths'), resolver)
    if widths is not None and not isinstance(widths, (list, tuple)):
        widths = None
    primeros = int(_resolver(_clave(dic, 'FirstChar'), resolver) or 0)
    missing = _resolver(_clave(descriptor, 'MissingWidth'), resolver)
    if missing is None:
        missing = _resolver(_clave(dic, 'MissingWidth'), resolver)
    missing = float(missing) if isinstance(missing, (int, float)) else 0.0
    tu_obj = _resolver(_clave(dic, 'ToUnicode'), resolver)
    to_unicode = None
    if tu_obj is not None:
        try:
            to_unicode = CMapUnicode.parse(_datos_stream(tu_obj, resolver))
        except Exception:
            to_unicode = None
    if es_cff:
        programa = cargar_cff(_datos_stream(ff_obj, resolver))
        if enc_val is not None:
            encoding = CodificacionSimple.desde_pdf(enc_val, resolver)
        else:
            encoding = CodificacionSimple(_ASCII_A_NOMBRE, 'StandardEncoding')
        return FuenteCFFSimple(programa, nombre=nombre, basefont=basefont,
                               encoding=encoding, widths=widths,
                               primeros=primeros, missing_width=missing,
                               to_unicode=to_unicode)
    datos = _datos_stream(ff_obj, resolver)
    l1, l2, l3 = _longitudes_stream(ff_obj)
    programa = leer_type1(datos, length1=l1, length2=l2, length3=l3)
    if enc_val is not None:
        encoding = CodificacionSimple.desde_pdf(enc_val, resolver)
    else:
        # Si el programa declara Encoding, usarla; si no, Standard ASCII.
        mapa = dict(programa.encoding) if programa.encoding else dict(_ASCII_A_NOMBRE)
        encoding = CodificacionSimple(mapa, 'Programa' if programa.encoding else 'StandardEncoding')
    fuente = FuenteType1(programa, nombre=nombre, basefont=basefont,
                         encoding=encoding, widths=widths, primeros=primeros,
                         missing_width=missing, to_unicode=to_unicode)
    return fuente


# ---------------------------------------------------------------------------
# 5. Type3: intérprete de procedimientos de glifo.
# ---------------------------------------------------------------------------

_RE_TOK_CONT = re.compile(
    r'\s+|%[^\r\n]*|/((?:[^\s/\[\]()<>{}%]|#[0-9A-Fa-f]{2})+)'
    r'|\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\)'
    r'|<([0-9A-Fa-f\s]*)>'
    r'|([-+]?(?:\d+\.\d*|\.\d+|\d+))'
    r'|([A-Za-z][A-Za-z0-9*\'"]*|[*\'"])'
)


def _decodificar_nombre_pdf(txt):
    def rep(m):
        try:
            return chr(int(m.group(1), 16))
        except Exception:
            return ''
    return re.sub(r'#([0-9A-Fa-f]{2})', rep, txt)


class _InterpreteType3:
    """Ejecuta un CharProc Type3 y captura rellenos/trazos en espacio de glifo."""
    def __init__(self):
        self.pintadas = []
        self.ancho = None
        self.bbox_decl = None
        self.ctm = IDENTIDAD
        self.pila_estado = []
        self.contornos = []
        self.actual = None
        self.punto = (0.0, 0.0)
        self.inicio = (0.0, 0.0)
        self.color_relleno = None
        self.color_trazo = None
        self.grosor = 1.0
        self.espacio = 'DeviceGray'
        self.pila = []

    def _pt(self, x, y):
        return aplicar(self.ctm, float(x), float(y))

    def _nuevo(self, x, y):
        self.actual = [('m', x, y)]
        self.contornos.append(self.actual)
        self.punto = (x, y)
        self.inicio = (x, y)

    def _linea(self, x, y):
        if self.actual is None:
            self._nuevo(*self.punto)
        self.actual.append(('l', x, y))
        self.punto = (x, y)

    def _cubica(self, c1, c2, fin):
        if self.actual is None:
            self._nuevo(*self.punto)
        self.actual.append(('c', c1[0], c1[1], c2[0], c2[1], fin[0], fin[1]))
        self.punto = fin

    def _cerrar(self):
        if self.actual is not None:
            self.actual.append(('h',))
            self.actual = None
        self.punto = self.inicio

    def _pintar(self, relleno, trazo, regla='nonzero'):
        if (relleno or trazo) and self.contornos:
            copia = []
            for cont in self.contornos:
                copia.append(list(cont))
            if relleno:
                self.pintadas.append(Pintada(
                    contornos=copia, regla=regla, color=self.color_relleno,
                    trazo=False, grosor=0.0))
            if trazo:
                esc = _escala_matriz(self.ctm)
                self.pintadas.append(Pintada(
                    contornos=copia, regla=regla, color=self.color_trazo,
                    trazo=True, grosor=float(self.grosor) * esc))
        self.contornos = []
        self.actual = None

    def _nargs(self, n):
        if len(self.pila) < n:
            vals = [0.0] * (n - len(self.pila)) + [
                x for x in self.pila if isinstance(x, (int, float))]
            self.pila = []
            return vals[-n:] if n else []
        vals = self.pila[-n:]
        del self.pila[-n:]
        return vals

    def _nargs_num(self, n):
        vals = self._nargs(n)
        return [float(v) if isinstance(v, (int, float)) else 0.0 for v in vals]

    def _todo_num(self):
        vals = [float(x) for x in self.pila if isinstance(x, (int, float))]
        self.pila = []
        return vals

    def _color_cmyk(self, c, m, y, k):
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))

    def _gris(self, v):
        return (v, v, v)

    def ejecutar(self, datos):
        texto = datos.decode('latin1', 'replace') if isinstance(datos, (bytes, bytearray)) else str(datos)
        for m in _RE_TOK_CONT.finditer(texto):
            tok = m.group(0)
            if not tok:
                continue
            c0 = tok[0]
            if c0.isspace() or c0 == '%':
                continue
            if c0 == '/':
                nom = _decodificar_nombre_pdf(m.group(1) or '')
                self.pila.append(('nombre', nom))
                continue
            if c0 == '(':
                self.pila.append(('cadena', tok[1:-1]))
                continue
            if c0 == '<':
                self.pila.append(('hex', _hex_bytes(m.group(2) or '')))
                continue
            if m.group(3) is not None:
                try:
                    self.pila.append(float(m.group(3)))
                except ValueError:
                    self.pila.append(0.0)
                continue
            op = m.group(4)
            if op is not None:
                self._operador(op)
        return self

    def _operador(self, op):
        p = self.pila
        if op == 'd0':
            vals = self._nargs_num(2)
            self.ancho = vals[0]
            self.pila.clear()
        elif op == 'd1':
            vals = self._nargs_num(6)
            self.ancho = vals[0]
            self.bbox_decl = tuple(vals[2:6])
            self.pila.clear()
        elif op == 'q':
            self.pila_estado.append((self.ctm, self.color_relleno,
                                     self.color_trazo, self.grosor,
                                     self.espacio))
            self.pila.clear()
        elif op == 'Q':
            if self.pila_estado:
                (self.ctm, self.color_relleno, self.color_trazo,
                 self.grosor, self.espacio) = self.pila_estado.pop()
            self.pila.clear()
        elif op == 'cm':
            vals = self._nargs_num(6)
            self.ctm = mul_afin(tuple(vals), self.ctm)
            self.pila.clear()
        elif op == 'm':
            x, y = self._nargs_num(2)
            self._nuevo(*self._pt(x, y))
            self.pila.clear()
        elif op == 'l':
            x, y = self._nargs_num(2)
            self._linea(*self._pt(x, y))
            self.pila.clear()
        elif op == 'c':
            vals = self._nargs_num(6)
            c1 = self._pt(vals[0], vals[1])
            c2 = self._pt(vals[2], vals[3])
            fin = self._pt(vals[4], vals[5])
            self._cubica(c1, c2, fin)
            self.pila.clear()
        elif op == 'v':
            vals = self._nargs_num(4)
            c1 = self.punto
            c2 = self._pt(vals[0], vals[1])
            fin = self._pt(vals[2], vals[3])
            self._cubica(c1, c2, fin)
            self.pila.clear()
        elif op == 'y':
            vals = self._nargs_num(4)
            c1 = self._pt(vals[0], vals[1])
            fin = self._pt(vals[2], vals[3])
            self._cubica(c1, fin, fin)
            self.pila.clear()
        elif op == 'h':
            self._cerrar()
            self.pila.clear()
        elif op == 're':
            vals = self._nargs_num(4)
            x, y, w, h = vals
            p0 = self._pt(x, y)
            p1 = self._pt(x + w, y)
            p2 = self._pt(x + w, y + h)
            p3 = self._pt(x, y + h)
            cont = [('m', p0[0], p0[1]), ('l', p1[0], p1[1]),
                    ('l', p2[0], p2[1]), ('l', p3[0], p3[1]), ('h',)]
            self.contornos.append(cont)
            self.actual = None
            self.punto = p0
            self.inicio = p0
            self.pila.clear()
        elif op in ('f', 'F'):
            self._pintar(True, False, 'nonzero')
            self.pila.clear()
        elif op == 'f*':
            self._pintar(True, False, 'evenodd')
            self.pila.clear()
        elif op == 'S':
            self._pintar(False, True, 'nonzero')
            self.pila.clear()
        elif op == 's':
            self._cerrar()
            self._pintar(False, True, 'nonzero')
            self.pila.clear()
        elif op in ('B',):
            self._pintar(True, True, 'nonzero')
            self.pila.clear()
        elif op == 'B*':
            self._pintar(True, True, 'evenodd')
            self.pila.clear()
        elif op in ('b',):
            self._cerrar()
            self._pintar(True, True, 'nonzero')
            self.pila.clear()
        elif op == 'b*':
            self._cerrar()
            self._pintar(True, True, 'evenodd')
            self.pila.clear()
        elif op == 'n':
            self._pintar(False, False)
            self.pila.clear()
        elif op in ('W', 'W*'):
            # Recorte: se documenta como no soportado (se ignora).
            self.pila.clear()
        elif op == 'rg':
            r, g, b = self._nargs_num(3)
            self.color_relleno = (r, g, b)
            self.espacio = 'DeviceRGB'
            self.pila.clear()
        elif op == 'RG':
            r, g, b = self._nargs_num(3)
            self.color_trazo = (r, g, b)
            self.espacio = 'DeviceRGB'
            self.pila.clear()
        elif op == 'g':
            v = self._nargs_num(1)[0]
            self.color_relleno = self._gris(v)
            self.espacio = 'DeviceGray'
            self.pila.clear()
        elif op == 'G':
            v = self._nargs_num(1)[0]
            self.color_trazo = self._gris(v)
            self.espacio = 'DeviceGray'
            self.pila.clear()
        elif op == 'k':
            c, mm, y, k = self._nargs_num(4)
            self.color_relleno = self._color_cmyk(c, mm, y, k)
            self.espacio = 'DeviceCMYK'
            self.pila.clear()
        elif op == 'K':
            c, mm, y, k = self._nargs_num(4)
            self.color_trazo = self._color_cmyk(c, mm, y, k)
            self.espacio = 'DeviceCMYK'
            self.pila.clear()
        elif op in ('cs', 'CS'):
            vals = self._nargs(1)
            if vals and isinstance(vals[0], tuple) and vals[0][0] == 'nombre':
                self.espacio = vals[0][1]
            self.pila.clear()
        elif op in ('sc', 'scn', 'SC', 'SCN'):
            vals = [float(x) for x in p if isinstance(x, (int, float))]
            col = None
            if len(vals) == 1:
                col = self._gris(vals[0])
            elif len(vals) == 3:
                col = tuple(vals[:3])
            elif len(vals) == 4:
                col = self._color_cmyk(*vals[:4])
            if op in ('sc', 'scn'):
                self.color_relleno = col
            else:
                self.color_trazo = col
            self.pila.clear()
        elif op == 'w':
            vals = self._nargs_num(1)
            self.grosor = vals[0] if vals else 1.0
            self.pila.clear()
        elif op in ('d', 'J', 'j', 'M', 'i', 'ri', 'gs'):
            self.pila.clear()
        elif op == 'Do':
            self.pila.clear()
        else:
            # Otros operadores (texto, marcadores, desconocidos): limpiar
            # operandos para no arrastrarlos al siguiente operador.
            self.pila.clear()


def interpretar_type3(datos):
    """Interpreta un CharProc Type3; devuelve ``(pintadas, ancho_raw, bbox)``."""
    it = _InterpreteType3().ejecutar(datos)
    return it.pintadas, it.ancho, it.bbox_decl


class FuenteType3(FuentePDF):
    """Fuente Type3: glifos como procedimientos de contenido PDF."""
    subtipo = 'Type3'

    def __init__(self, nombre='F1', basefont='', matriz=MATRIZ_FUENTE_DEFECTO,
                 caja=None, encoding=None, charprocs=None, widths=None,
                 primeros=0, missing_width=0.0, to_unicode=None):
        super().__init__(nombre)
        self.basefont = basefont or nombre
        self.matriz = tuple(matriz) if matriz else MATRIZ_FUENTE_DEFECTO
        self.caja = tuple(caja) if caja else None
        self.encoding = encoding or CodificacionSimple(_ASCII_A_NOMBRE)
        self.charprocs = dict(charprocs or {})
        self.widths = list(widths) if widths is not None else None
        self.primeros = int(primeros)
        self.missing_width = float(missing_width or 0)
        self.to_unicode = to_unicode
        self.tipo = 'simple'
        self.tamano_bytes = 1
        self._anchos_proc = {}

    def _normalizar_ancho(self, wx):
        # El vector (wx, 0) transformado por FontMatrix da wx*a en texto;
        # se expresa en milésimas de em.
        return float(wx) * self.matriz[0] * 1000.0

    def _nombre_glifo(self, codigo):
        n = self.encoding.nombre(int(codigo))
        return n or '.notdef'

    def ancho(self, codigo):
        codigo = int(codigo)
        if self.widths is not None:
            i = codigo - self.primeros
            if 0 <= i < len(self.widths):
                return self._normalizar_ancho(float(self.widths[i]))
            return self._normalizar_ancho(float(self.missing_width))
        if codigo in self._anchos_proc:
            return self._anchos_proc[codigo]
        nom = self._nombre_glifo(codigo)
        proc = self.charprocs.get(nom)
        if proc is None and nom != '.notdef':
            proc = self.charprocs.get('.notdef')
        if proc is not None:
            try:
                _, wproc, _ = interpretar_type3(proc)
            except Exception:
                wproc = None
            if wproc is not None:
                self._anchos_proc[codigo] = self._normalizar_ancho(wproc)
                return self._anchos_proc[codigo]
        return 0.0

    def glifo(self, codigo):
        codigo = int(codigo)
        if codigo in self._cache_glifos:
            return self._cache_glifos[codigo]
        nom = self._nombre_glifo(codigo)
        proc = self.charprocs.get(nom)
        if proc is None and nom != '.notdef':
            nom = '.notdef'
            proc = self.charprocs.get(nom)
        if proc is None:
            g = Glifo(nombre=nom, contornos=[], pintadas=[], ancho=self.ancho(codigo),
                      codigo=codigo, origen='Type3')
            self._cache_glifos[codigo] = g
            return g
        try:
            pintadas_crudas, wproc, _bbox = interpretar_type3(proc)
        except Exception:
            pintadas_crudas, wproc = [], None
        if wproc is not None:
            self._anchos_proc[codigo] = self._normalizar_ancho(wproc)
        # Normalizar a 1000/em: aplicar FontMatrix y escalar por 1000.
        pintadas_norm = _normalizar_pintadas(pintadas_crudas, self.matriz, 1000.0)
        contornos = []
        for p in pintadas_norm:
            contornos.extend(p.contornos)
        if self.widths is not None:
            width = self.ancho(codigo)
        elif codigo in self._anchos_proc:
            width = self._anchos_proc[codigo]
        elif wproc is not None:
            width = self._normalizar_ancho(wproc)
            self._anchos_proc[codigo] = width
        else:
            width = 0.0
        g = Glifo(nombre=nom, contornos=contornos, pintadas=pintadas_norm,
                  ancho=width, codigo=codigo, origen='Type3')
        self._cache_glifos[codigo] = g
        return g


def cargar_type3(dic, resolver=None, nombre='F1'):
    """Carga una fuente /Type3 desde su diccionario PDF ya resuelto."""
    dic = _resolver(dic, resolver)
    basefont = _nombre(_resolver(_clave(dic, 'BaseFont'), resolver)) or ''
    fm = _resolver(_clave(dic, 'FontMatrix'), resolver)
    matriz = _matriz(fm, MATRIZ_FUENTE_DEFECTO)
    fb = _resolver(_clave(dic, 'FontBBox'), resolver)
    caja = None
    if isinstance(fb, (list, tuple)) and len(fb) == 4:
        try:
            caja = tuple(float(x) for x in fb)
        except (TypeError, ValueError):
            caja = None
    encoding = CodificacionSimple.desde_pdf(
        _clave(dic, 'Encoding'), resolver, base_por_defecto='StandardEncoding')
    cp = _resolver(_clave(dic, 'CharProcs'), resolver)
    charprocs = {}
    if isinstance(cp, dict):
        for k, v in cp.items():
            nom = _nombre(k)
            v = _resolver(v, resolver)
            try:
                charprocs[nom] = _datos_stream(v, resolver)
            except Exception:
                charprocs[nom] = b''
    widths = _resolver_valor(_clave(dic, 'Widths'), resolver)
    if widths is not None and not isinstance(widths, (list, tuple)):
        widths = None
    primeros = int(_resolver(_clave(dic, 'FirstChar'), resolver) or 0)
    missing = _resolver(_clave(dic, 'MissingWidth'), resolver)
    missing = float(missing) if isinstance(missing, (int, float)) else 0.0
    tu_obj = _resolver(_clave(dic, 'ToUnicode'), resolver)
    to_unicode = None
    if tu_obj is not None:
        try:
            to_unicode = CMapUnicode.parse(_datos_stream(tu_obj, resolver))
        except Exception:
            to_unicode = None
    return FuenteType3(nombre=nombre, basefont=basefont, matriz=matriz, caja=caja,
                       encoding=encoding, charprocs=charprocs, widths=widths,
                       primeros=primeros, missing_width=missing,
                       to_unicode=to_unicode)


# ---------------------------------------------------------------------------
# 6. TrueType mínimo (glyf) para CIDFontType2 y respaldo simple.
# ---------------------------------------------------------------------------

class ProgramaTTF:
    """Lector mínimo de un sfnt TrueType: tablas, loca/glyf/hmtx/cmap."""
    def __init__(self, datos):
        self.datos = bytes(datos)
        self.tablas = self._leer_tablas(self.datos)
        head = self.tabla(b'head')
        maxp = self.tabla(b'maxp')
        hhea = self.tabla(b'hhea')
        self.units_per_em = 1000
        self.index_to_loc_format = 0
        if len(head) >= 54:
            self.units_per_em = struct.unpack_from('>H', head, 18)[0] or 1000
            self.index_to_loc_format = struct.unpack_from('>h', head, 50)[0]
        self.num_glyphs = 0
        if len(maxp) >= 6:
            self.num_glyphs = struct.unpack_from('>H', maxp, 4)[0]
        self.num_hmetrics = 0
        if len(hhea) >= 36:
            self.num_hmetrics = struct.unpack_from('>H', hhea, 34)[0]
        self._loca = self._leer_loca()
        self._advances = self._leer_hmtx()
        self._cmap = None
        self._cache_contornos = {}

    @staticmethod
    def _leer_tablas(datos):
        tablas = {}
        if len(datos) < 12:
            return tablas
        num = struct.unpack_from('>H', datos, 4)[0]
        for i in range(num):
            off = 12 + 16 * i
            if off + 16 > len(datos):
                break
            tag = datos[off:off + 4]
            checksum, offset, largo = struct.unpack_from('>III', datos, off + 4)
            tablas[tag] = (offset, largo)
        return tablas

    def tabla(self, tag):
        if tag not in self.tablas:
            return b''
        off, largo = self.tablas[tag]
        return self.datos[off:off + largo]

    def _leer_loca(self):
        loca = self.tabla(b'loca')
        n = self.num_glyphs + 1
        if not loca:
            return []
        if self.index_to_loc_format == 0:
            if len(loca) < 2 * n:
                n = len(loca) // 2
            return [struct.unpack_from('>H', loca, 2 * i)[0] * 2 for i in range(n)]
        if len(loca) < 4 * n:
            n = len(loca) // 4
        return [struct.unpack_from('>I', loca, 4 * i)[0] for i in range(n)]

    def _leer_hmtx(self):
        hmtx = self.tabla(b'hmtx')
        out = []
        if not hmtx or not self.num_hmetrics:
            return out
        for i in range(self.num_hmetrics):
            off = 4 * i
            if off + 4 > len(hmtx):
                break
            adv, lsb = struct.unpack_from('>Hh', hmtx, off)
            out.append(adv)
        return out

    def ancho_gid(self, gid):
        """Avance en 1000/em del glifo gid (desde hmtx) o None."""
        if not self._advances:
            return None
        if 0 <= gid < len(self._advances):
            adv = self._advances[gid]
        else:
            adv = self._advances[-1]
        return adv * 1000.0 / self.units_per_em

    def _avance_bruto(self, gid):
        if not self._advances:
            return 0
        if 0 <= gid < len(self._advances):
            return self._advances[gid]
        return self._advances[-1]

    def _leer_cmap(self):
        if self._cmap is not None:
            return self._cmap
        cmap_tab = self.tabla(b'cmap')
        self._cmap = {}
        if len(cmap_tab) < 4:
            return self._cmap
        num = struct.unpack_from('>H', cmap_tab, 2)[0]
        registros = []
        for i in range(num):
            off = 4 + 8 * i
            if off + 8 > len(cmap_tab):
                break
            plat, enc, suboff = struct.unpack_from('>HHI', cmap_tab, off)
            registros.append((plat, enc, suboff))
        # Preferir (3,10), (0,4/6), (3,1), (0,*), (3,0)
        prioridad = []
        for plat, enc, suboff in registros:
            if plat == 3 and enc == 10:
                prioridad.append(0)
            elif plat == 0 and enc in (4, 6):
                prioridad.append(1)
            elif plat == 3 and enc == 1:
                prioridad.append(2)
            elif plat == 0:
                prioridad.append(3)
            elif plat == 3 and enc == 0:
                prioridad.append(4)
            else:
                prioridad.append(9)
        for _, (plat, enc, suboff) in sorted(zip(prioridad, registros)):
            if suboff + 4 > len(cmap_tab):
                continue
            formato = struct.unpack_from('>H', cmap_tab, suboff)[0]
            try:
                if formato == 4:
                    self._parse_cmap4(cmap_tab, suboff)
                elif formato == 12:
                    self._parse_cmap12(cmap_tab, suboff)
            except Exception:
                continue
            if self._cmap:
                break
        return self._cmap

    def _parse_cmap4(self, tabla, off):
        if off + 16 > len(tabla):
            return
        seg_x2 = struct.unpack_from('>H', tabla, off + 6)[0]
        seg = seg_x2 // 2
        fin_off = off + 14
        ini_off = fin_off + seg_x2 + 2
        delta_off = ini_off + seg_x2
        rango_off = delta_off + seg_x2
        for i in range(seg):
            if rango_off + 2 * i + 2 > len(tabla):
                break
            fin = struct.unpack_from('>H', tabla, fin_off + 2 * i)[0]
            ini = struct.unpack_from('>H', tabla, ini_off + 2 * i)[0]
            delta = struct.unpack_from('>h', tabla, delta_off + 2 * i)[0]
            ro = struct.unpack_from('>H', tabla, rango_off + 2 * i)[0]
            if ini == 0xFFFF:
                continue
            for cp in range(ini, fin + 1):
                if ro == 0:
                    gid = (cp + delta) & 0xFFFF
                else:
                    pos = rango_off + 2 * i + ro + 2 * (cp - ini)
                    if pos + 2 > len(tabla):
                        continue
                    gid = struct.unpack_from('>H', tabla, pos)[0]
                    if gid:
                        gid = (gid + delta) & 0xFFFF
                if gid:
                    self._cmap[cp] = gid

    def _parse_cmap12(self, tabla, off):
        if off + 16 > len(tabla):
            return
        ngrupos = struct.unpack_from('>I', tabla, off + 12)[0]
        for i in range(min(ngrupos, 100000)):
            p = off + 16 + 12 * i
            if p + 12 > len(tabla):
                break
            ini, fin, gid0 = struct.unpack_from('>III', tabla, p)
            if fin - ini > 200000:
                continue
            for k in range(fin - ini + 1):
                self._cmap[ini + k] = gid0 + k

    def gid_unicode(self, cp):
        return self._leer_cmap().get(int(cp), 0)

    # -- glyf -------------------------------------------------------------
    def _glyf_datos(self, gid):
        if not (0 <= gid < len(self._loca) - 1):
            return b''
        ini = self._loca[gid]
        fin = self._loca[gid + 1]
        if fin <= ini:
            return b''
        glyf = self.tabla(b'glyf')
        return glyf[ini:fin]

    def contornos_gid(self, gid, _prof=0):
        """Contornos normalizados (1000/em) del glifo gid."""
        gid = int(gid)
        if gid in self._cache_contornos:
            return [list(c) for c in self._cache_contornos[gid]]
        if _prof > 8:
            return []
        datos = self._glyf_datos(gid)
        if len(datos) < 10:
            self._cache_contornos[gid] = []
            return []
        try:
            ncont = struct.unpack_from('>h', datos, 0)[0]
            if ncont < 0:
                conts = []
                for pts in self._puntos_gid(gid):
                    cont = _tt_puntos_a_contorno(pts)
                    if cont:
                        conts.append(cont)
            else:
                conts = self._parse_glyf(datos, _prof)
        except Exception:
            conts = []
        escala = 1000.0 / self.units_per_em
        conts = _transformar_contornos(conts, (escala, 0.0, 0.0, escala, 0.0, 0.0), 1.0)
        self._cache_contornos[gid] = [list(c) for c in conts]
        return conts

    def _parse_glyf(self, datos, _prof):
        ncont = struct.unpack_from('>h', datos, 0)[0]
        if ncont >= 0:
            return self._parse_simple(datos, ncont)
        return self._parse_compuesto(datos, _prof)

    def _puntos_simple(self, datos, ncont):
        pos = 10
        if ncont == 0:
            return []
        if pos + 2 * ncont + 2 > len(datos):
            return []
        fines = [struct.unpack_from('>H', datos, pos + 2 * i)[0]
                 for i in range(ncont)]
        pos += 2 * ncont
        npts = fines[-1] + 1
        instr_len = struct.unpack_from('>H', datos, pos)[0]
        pos += 2 + instr_len
        flags = []
        while len(flags) < npts and pos < len(datos):
            f = datos[pos]
            pos += 1
            flags.append(f)
            if f & 0x08 and pos < len(datos):
                rep = datos[pos]
                pos += 1
                flags.extend([f] * rep)
        flags = flags[:npts]
        xs = []
        x = 0
        for f in flags:
            if f & 0x02:
                if pos >= len(datos):
                    break
                dx = datos[pos]
                pos += 1
                if not (f & 0x10):
                    dx = -dx
                x += dx
            elif not (f & 0x10):
                if pos + 2 > len(datos):
                    break
                dx = struct.unpack_from('>h', datos, pos)[0]
                pos += 2
                x += dx
            xs.append(x)
        ys = []
        y = 0
        for f in flags:
            if f & 0x04:
                if pos >= len(datos):
                    break
                dy = datos[pos]
                pos += 1
                if not (f & 0x20):
                    dy = -dy
                y += dy
            elif not (f & 0x20):
                if pos + 2 > len(datos):
                    break
                dy = struct.unpack_from('>h', datos, pos)[0]
                pos += 2
                y += dy
            ys.append(y)
        if len(xs) < npts or len(ys) < npts:
            return []
        puntos = [(xs[i], ys[i], bool(flags[i] & 0x01)) for i in range(npts)]
        contornos = []
        ini = 0
        for fin in fines:
            if fin < ini or fin >= npts:
                break
            contornos.append(puntos[ini:fin + 1])
            ini = fin + 1
        return contornos

    def _parse_simple(self, datos, ncont):
        contornos = []
        for pts in self._puntos_simple(datos, ncont):
            cont = _tt_puntos_a_contorno(pts)
            if cont:
                contornos.append(cont)
        return contornos

    def _puntos_gid(self, gid, _prof=0, visitados=frozenset()):
        """Contornos de puntos `(x,y,on)` en unidades de fuente (sin escalar)."""
        if _prof > 8 or gid in visitados:
            return []
        datos = self._glyf_datos(gid)
        if len(datos) < 10:
            return []
        try:
            ncont = struct.unpack_from('>h', datos, 0)[0]
        except struct.error:
            return []
        if ncont == 0:
            return []
        if ncont > 0:
            return self._puntos_simple(datos, ncont)
        return self._puntos_compuesto(datos, gid, _prof, visitados)

    def _puntos_compuesto(self, datos, gid, _prof, visitados):
        """Compuesto con F2Dot14, flags de offset y point matching básico."""
        pos = 10
        contornos = []
        visitados = visitados | {gid}
        ultimas = 0
        while pos + 4 <= len(datos):
            flags, cgid = struct.unpack_from('>HH', datos, pos)
            ultimas = flags
            pos += 4
            if flags & 0x0001:
                if pos + 4 > len(datos):
                    break
                a1, a2 = struct.unpack_from('>hh', datos, pos)
                pos += 4
            else:
                if pos + 2 > len(datos):
                    break
                a1, a2 = struct.unpack_from('>bb', datos, pos)
                pos += 2
            A = D = 1.0; B = C = 0.0
            if flags & 0x0008:
                if pos + 2 > len(datos):
                    break
                A = D = struct.unpack_from('>h', datos, pos)[0] / 16384.0
                pos += 2
            elif flags & 0x0040:
                if pos + 4 > len(datos):
                    break
                A, D = struct.unpack_from('>hh', datos, pos)
                A /= 16384.0; D /= 16384.0
                pos += 4
            elif flags & 0x0080:
                if pos + 8 > len(datos):
                    break
                A, B, C, D = struct.unpack_from('>hhhh', datos, pos)
                A /= 16384.0; B /= 16384.0
                C /= 16384.0; D /= 16384.0
                pos += 8
            sub = self._puntos_gid(cgid, _prof + 1, visitados)
            if not sub:
                if not (flags & 0x0020):
                    break
                continue
            sin_tras = [[(A * x + C * y, B * x + D * y, on)
                         for (x, y, on) in cont] for cont in sub]
            if flags & 0x0002:
                dx, dy = float(a1), float(a2)
                if (flags & 0x0800) and not (flags & 0x1000):
                    dx, dy = A * dx + C * dy, B * dx + D * dy
            else:
                padre = [(x, y) for cont in contornos
                         for (x, y, _on) in cont]
                hijo = [(x, y) for cont in sin_tras
                        for (x, y, _on) in cont]
                if 0 <= a1 < len(padre) and 0 <= a2 < len(hijo):
                    dx = padre[a1][0] - hijo[a2][0]
                    dy = padre[a1][1] - hijo[a2][1]
                else:
                    dx = dy = 0.0
            contornos.extend([[(x + dx, y + dy, on) for (x, y, on) in cont]
                              for cont in sin_tras])
            if not (flags & 0x0020):
                break
        if ultimas & 0x0100 and pos + 2 <= len(datos):
            ninstr = struct.unpack_from('>H', datos, pos)[0]
            pos += 2 + ninstr
        return contornos

    def _parse_compuesto(self, datos, _prof):
        gid = None
        # El gid se reconstruye por identidad del bloque en contornos_gid;
        # se usa el camino directo de _puntos_gid cuando está disponible.
        contornos = []
        for pts in self._puntos_compuesto(datos, gid, _prof, frozenset()):
            cont = _tt_puntos_a_contorno(pts)
            if cont:
                contornos.append(cont)
        return contornos

def _tt_puntos_a_contorno(pts):
    """Convierte puntos TrueType (x,y,on) de un contorno a nuestro formato
    cúbico (las cuadráticas se convierten exactamente a cúbicas)."""
    if not pts:
        return []
    # Insertar puntos on-curve implícitos entre off-curve consecutivos.
    ext = []
    n = len(pts)
    for i in range(n):
        p = pts[i]
        q = pts[(i + 1) % n]
        ext.append(p)
        if not p[2] and not q[2]:
            ext.append(((p[0] + q[0]) * 0.5, (p[1] + q[1]) * 0.5, True))
    # Elegir inicio on-curve
    k = 0
    for i, p in enumerate(ext):
        if p[2]:
            k = i
            break
    else:
        # Todo off-curve: usar punto medio como inicio implícito.
        p0, p1 = ext[0], ext[1] if len(ext) > 1 else ext[0]
        m = ((p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5, True)
        ext = [m] + ext
        k = 0
    ext = ext[k:] + ext[:k]
    cont = [('m', float(ext[0][0]), float(ext[0][1]))]
    cur = (float(ext[0][0]), float(ext[0][1]))
    seq = ext[1:] + [ext[0]]
    j = 0
    L = len(seq)
    while j < L:
        p = seq[j]
        if p[2]:
            nx, ny = float(p[0]), float(p[1])
            if nx != cur[0] or ny != cur[1]:
                cont.append(('l', nx, ny))
            cur = (nx, ny)
            j += 1
        else:
            ctrl = (float(p[0]), float(p[1]))
            nxt = seq[(j + 1) % L]
            nx, ny = float(nxt[0]), float(nxt[1])
            c1 = (cur[0] + 2.0 / 3.0 * (ctrl[0] - cur[0]),
                  cur[1] + 2.0 / 3.0 * (ctrl[1] - cur[1]))
            c2 = (nx + 2.0 / 3.0 * (ctrl[0] - nx),
                  ny + 2.0 / 3.0 * (ctrl[1] - ny))
            cont.append(('c', c1[0], c1[1], c2[0], c2[1], nx, ny))
            cur = (nx, ny)
            j += 2
    return cont


def cargar_ttf(datos):
    """Crea un ``ProgramaTTF`` desde los bytes de un FontFile2."""
    return ProgramaTTF(datos)


# ---------------------------------------------------------------------------
# 7. CFF mínimo (Type1C / CIDFontType0C) para CIDFontType0 y respaldo simple.
# ---------------------------------------------------------------------------

_ESTANDAR_CFF = None


def _cff_index(datos, pos):
    """Lee un INDEX CFF en pos; devuelve (lista_bytes, nueva_pos)."""
    if pos + 2 > len(datos):
        return [], len(datos)
    count = struct.unpack_from('>H', datos, pos)[0]
    pos += 2
    if count == 0:
        return [], pos
    if pos >= len(datos):
        return [], len(datos)
    off_size = datos[pos]
    pos += 1
    n_off = count + 1
    if off_size < 1 or off_size > 4 or pos + n_off * off_size > len(datos):
        return [], len(datos)
    offsets = []
    for i in range(n_off):
        v = int.from_bytes(datos[pos:pos + off_size], 'big')
        offsets.append(v)
        pos += off_size
    base = pos - 1  # los offsets son 1-based
    items = []
    for i in range(count):
        ini = base + offsets[i]
        fin = base + offsets[i + 1]
        items.append(datos[ini:fin] if 0 <= ini <= fin <= len(datos) else b'')
    fin_datos = base + offsets[-1]
    return items, max(pos, fin_datos)


def _cff_dict(datos):
    """Decodifica un DICT CFF en dict {op: [args]} (op int; 12xx -> 1200+x)."""
    out = {}
    args = []
    i = 0
    n = len(datos)
    while i < n:
        b = datos[i]
        i += 1
        if b <= 21:
            op = b
            if b == 12 and i < n:
                op = 1200 + datos[i]
                i += 1
            out[op] = args
            args = []
        elif b == 28:
            if i + 2 > n:
                break
            args.append(struct.unpack_from('>h', datos, i)[0])
            i += 2
        elif b == 29:
            if i + 4 > n:
                break
            args.append(struct.unpack_from('>i', datos, i)[0])
            i += 4
        elif b == 30:
            # real con nibbles
            s = ''
            done = False
            while i < n and not done:
                byte = datos[i]
                i += 1
                for nib in (byte >> 4, byte & 0xF):
                    if nib <= 9:
                        s += chr(48 + nib)
                    elif nib == 10:
                        s += '.'
                    elif nib == 11:
                        s += 'E'
                    elif nib == 12:
                        s += 'E-'
                    elif nib == 14:
                        s += '-'
                    elif nib == 15:
                        done = True
                        break
            try:
                args.append(float(s or '0'))
            except ValueError:
                args.append(0.0)
        elif 32 <= b <= 246:
            args.append(b - 139)
        elif 247 <= b <= 250:
            if i >= n:
                break
            args.append((b - 247) * 256 + datos[i] + 108)
            i += 1
        elif 251 <= b <= 254:
            if i >= n:
                break
            args.append(-(b - 251) * 256 - datos[i] - 108)
            i += 1
        elif b == 255:
            if i + 4 > n:
                break
            args.append(struct.unpack_from('>i', datos, i)[0] / 65536.0)
            i += 4
        else:
            i += 1
    return out


def _cff_charset(datos, pos, nglyphs):
    """Devuelve lista SID/CID por GID (longitud nglyphs; gid0 = 0)."""
    out = [0]
    if pos <= 0 or pos >= len(datos):
        return list(range(nglyphs))
    fmt = datos[pos]
    pos += 1
    if fmt == 0:
        for _ in range(nglyphs - 1):
            if pos + 2 > len(datos):
                break
            out.append(struct.unpack_from('>H', datos, pos)[0])
            pos += 2
    elif fmt in (1, 2):
        while len(out) < nglyphs and pos < len(datos):
            if fmt == 1:
                ini = struct.unpack_from('>H', datos, pos)[0]
                nleft = datos[pos + 2]
                pos += 3
            else:
                ini = struct.unpack_from('>H', datos, pos)[0]
                nleft = struct.unpack_from('>H', datos, pos + 2)[0]
                pos += 4
            for k in range(nleft + 1):
                out.append(ini + k)
    return out[:nglyphs]


def _cff_real_num(byte):
    return None


class ProgramaCFF:
    """Lector mínimo de CFF: charstrings Type2, charset y subrutinas."""
    def __init__(self, datos):
        self.datos = bytes(datos)
        d = self.datos
        if len(d) < 4:
            raise ValueError('CFF vacío')
        hdr_size = d[2] if len(d) > 2 else 4
        pos = hdr_size
        self.nombres, pos = _cff_index(d, pos)
        self.top_dicts, pos = _cff_index(d, pos)
        self.strings, pos = _cff_index(d, pos)
        self.gsubrs, pos = _cff_index(d, pos)
        self.top = _cff_dict(self.top_dicts[0]) if self.top_dicts else {}
        self.cid_keyed = 1230 in self.top  # ROS
        cs_off = self.top.get(17, [0])[-1]
        self.charstrings, _ = _cff_index(d, cs_off)
        ng = len(self.charstrings)
        self.subrs = []
        self.default_width = 0.0
        self.nominal_width = 0.0
        priv = self.top.get(18)
        if priv and len(priv) >= 2:
            size, off = int(priv[-2]), int(priv[-1])
            pdic = _cff_dict(d[off:off + size])
            self.default_width = float(pdic.get(20, [0])[-1])
            self.nominal_width = float(pdic.get(21, [0])[-1])
            if 19 in pdic:
                sub_off = int(pdic[19][-1])
                self.subrs, _ = _cff_index(d, off + sub_off)
        # charset: SID/CID por GID
        charset_off = self.top.get(15, [0])[-1]
        if charset_off == 0:
            self.charset = list(range(ng))
        elif charset_off in (1, 2):
            self.charset = list(range(ng))  # predefinido ISOAdobe/Expert
        else:
            self.charset = _cff_charset(d, charset_off, ng)
        self.nombres_por_sid = {i + 1: n for i, n in enumerate(_NOMBRES_ASCII)}
        for i, s in enumerate(self.strings):
            self.nombres_por_sid[391 + i] = s.decode('latin1', 'replace')
        # Nombres de glifos para CFF name-keyed (solo strings custom + .notdef)
        self.nombre_a_gid = {'.notdef': 0}
        for gid, sid in enumerate(self.charset):
            nom = self.nombres_por_sid.get(sid)
            if nom is not None and nom not in self.nombre_a_gid:
                self.nombre_a_gid[nom] = gid
        self.cid_a_gid = {}
        if self.cid_keyed:
            for gid, cid in enumerate(self.charset):
                if cid not in self.cid_a_gid:
                    self.cid_a_gid[cid] = gid
        self._cache = {}

    def gid_de_nombre(self, nombre):
        return self.nombre_a_gid.get(nombre)

    def gid_de_cid(self, cid):
        if self.cid_a_gid:
            return self.cid_a_gid.get(int(cid), 0)
        return int(cid)

    def contornos_gid(self, gid):
        gid = int(gid)
        if gid in self._cache:
            return [list(c) for c in self._cache[gid]]
        if not (0 <= gid < len(self.charstrings)):
            return []
        vm = _Charstring(subrs=self.subrs, gsubrs=self.gsubrs, tipo=2)
        try:
            vm.ejecutar(self.charstrings[gid])
            conts = vm.contornos
        except Exception:
            conts = []
        # El charstring CFF está en unidades de glifo (típicamente 1000/em).
        self._cache[gid] = [list(c) for c in conts]
        return conts

    def ancho_gid(self, gid):
        return None


def cargar_cff(datos):
    return ProgramaCFF(datos)


# ---------------------------------------------------------------------------
# 8. Type0 / CIDFontType0 / CIDFontType2 + CMap.
# ---------------------------------------------------------------------------

class FuenteType0(FuentePDF):
    """Fuente compuesta Type0 con descendiente CIDFontType0 o CIDFontType2.

    Modelo completo de /Encoding CMap (Identity-H/V, embebido con códigos de
    1 a 4 bytes y ``usecmap``, o predefinido cargado en runtime), /W /DW
    horizontales, /W2 /DW2 y vector de posición vertical ``(vx, vy)``,
    /CIDToGIDMap (identidad o stream big-endian de uint16), fuentes
    FontFile2/FontFile3 y /ToUnicode con ligaduras de varios puntos de
    código.  Los códigos que devuelve ``decodificar`` son ya CIDs.
    """
    subtipo = 'Type0'

    def __init__(self, nombre='F1', basefont='', cmap=None, descendiente_tipo='',
                 dw=1000.0, anchos=None, dw2=(880.0, -1000.0), anchos_w2=None,
                 ttf=None, cff=None, cid_to_gid=None, to_unicode=None,
                 vertical=False, anchos_prog=None, proveedor_externo=None,
                 vx_defecto=0.0, cmap_faltante=None):
        super().__init__(nombre)
        self.basefont = basefont
        self.tipo = 'cid'
        self.tamano_bytes = 2
        self.cmap = cmap or CMap.identity('Identity-H')
        if not isinstance(self.cmap, CMap):
            # Comodidad: aceptar nombre/bytes/CMapUnicode ya resueltos.
            self.cmap, _ = cmap_desde_valor(self.cmap)
        self.vertical = bool(vertical or self.cmap.vertical
                             or getattr(self.cmap, 'wmode', 0) == 1)
        self.descendiente_tipo = descendiente_tipo
        self.dw = float(dw)
        self._anchos_W = anchos if callable(anchos) else anchos_desde_W(anchos or [], dw)
        self.vx_defecto = float(vx_defecto)
        if dw2 and len(dw2) >= 3:
            self.vx_defecto = float(dw2[2])
        self.dw2 = tuple(float(x) for x in dw2) if dw2 else (880.0, -1000.0)
        if anchos_w2 is None:
            self._anchos_W2 = None
        elif callable(anchos_w2):
            self._anchos_W2 = anchos_w2
        else:
            self._anchos_W2 = anchos_desde_W2(anchos_w2, self.dw2,
                                              VX=self.vx_defecto)
        self.ttf = ttf
        self.cff = cff
        self.cid_to_gid = cid_to_gid  # None = Identity; lista/dict
        self.to_unicode = to_unicode
        self.anchos_prog = anchos_prog
        self.proveedor_externo = proveedor_externo
        self.cmap_faltante = cmap_faltante
        self._cache_glifos = {}

    # -- decodificación / métricas -----------------------------------------
    def codigos_crudos(self, datos):
        """Bytes PDF -> lista de ``(codigo, nbytes)`` según el codespace."""
        return self.cmap.segmentar(datos)

    def decodificar(self, datos):
        """Bytes de cadena PDF -> lista de CIDs (los códigos ya mapeados)."""
        if isinstance(datos, str):
            datos = datos.encode('latin1', 'replace')
        return self.cmap.decodificar_cids(datos)

    def mapear_codigos(self, datos):
        """Bytes -> lista de ``(codigo, nbytes, cid)``."""
        return self.cmap.mapear_codigos(datos)

    def ancho(self, cid):
        return float(self._anchos_W(int(cid)))

    def _vertical_defecto(self):
        w1y = float(self.dw2[0]) if len(self.dw2) >= 1 else 880.0
        vy = float(self.dw2[1]) if len(self.dw2) >= 2 else -1000.0
        vx = float(self.dw2[2]) if len(self.dw2) >= 3 else self.vx_defecto
        return (w1y, vx, vy)

    def ancho_vertical(self, cid):
        """Devuelve ``(w1y, vx, vy)`` (métricas /W2 + /DW2) del CID.

        ``w1y`` es el avance vertical; ``(vx, vy)`` es el vector de posición
        ``v`` del origen del glifo (con ``vy`` normalmente negativo, -1000
        por defecto).  Se aceptan callables antiguos que devolvieran un par
        ``(w1y, vy)``: se normalizan a triple con ``vx = 0``.
        """
        if self._anchos_W2 is not None:
            r = self._anchos_W2(int(cid))
        else:
            r = self._vertical_defecto()
        if isinstance(r, (tuple, list)):
            if len(r) >= 3:
                return (float(r[0]), float(r[1]), float(r[2]))
            if len(r) == 2:
                return (float(r[0]), 0.0, float(r[1]))
        return (float(r), 0.0, float(self._vertical_defecto()[2]))

    def metricas_vertical(self, cid):
        """Alias explícito de ``ancho_vertical``: ``(w1y, vx, vy)``."""
        return self.ancho_vertical(cid)

    def avance_vertical(self, cid):
        return self.ancho_vertical(cid)[0]

    def posicion_vertical(self, cid):
        """Vector de posición vertical ``(vx, vy)`` del glifo."""
        w1y, vx, vy = self.ancho_vertical(cid)
        return (vx, vy)

    def avances(self, datos, vertical=False):
        """Avanza una cadena: CIDs -> anchos horizontales o triples verticales."""
        cids = self.decodificar(datos)
        if vertical:
            return [self.ancho_vertical(c) for c in cids]
        return [self.ancho(c) for c in cids]

    def decodificar_detallado(self, datos):
        """Lista de diccionarios por código: CID, GID, anchos y posición v."""
        if isinstance(datos, str):
            datos = datos.encode('latin1', 'replace')
        out = []
        for code, n in self.cmap.segmentar(datos):
            cid = self.cmap.cid(code, n)
            w1y, vx, vy = self.ancho_vertical(cid)
            out.append({
                'codigo': int(code), 'nbytes': int(n),
                'bytes': int(code).to_bytes(int(n), 'big'),
                'cid': int(cid), 'gid': int(self.gid(cid)),
                'ancho': self.ancho(cid),
                'ancho_vertical': w1y, 'vx': vx, 'vy': vy,
                'w1y': w1y, 'posicion': (vx, vy),
            })
        return out

    # -- selección de glifo -------------------------------------------------
    def gid(self, cid):
        cid = int(cid)
        if self.cid_to_gid is not None and self.descendiente_tipo == 'CIDFontType2':
            if isinstance(self.cid_to_gid, dict):
                return int(self.cid_to_gid.get(cid, 0))
            if 0 <= cid < len(self.cid_to_gid):
                return int(self.cid_to_gid[cid])
            return 0
        if self.cff is not None and getattr(self.cff, 'cid_keyed', False):
            return self.cff.gid_de_cid(cid)
        return cid

    def seleccionar_gid(self, cid):
        """CID -> GID aplicando /CIDToGIDMap o el charset CFF CID-keyed."""
        return self.gid(cid)

    def seleccionar_glifo(self, cid):
        """Devuelve el ``Glifo`` (contornos, pintadas, ancho) del CID."""
        return self.glifo(cid)

    def info_glifo(self, cid):
        cid = int(cid)
        w1y, vx, vy = self.ancho_vertical(cid)
        return {
            'cid': cid, 'gid': int(self.gid(cid)),
            'ancho': self.ancho(cid), 'w1y': w1y,
            'vx': vx, 'vy': vy, 'posicion': (vx, vy),
            'vertical': self.vertical,
        }

    def glifo(self, codigo):
        cid = int(codigo)
        if cid in self._cache_glifos:
            return self._cache_glifos[cid]
        if self.proveedor_externo is not None:
            g = self.proveedor_externo(cid)
            if g is not None:
                if isinstance(g, Glifo):
                    g.codigo = cid
                    g.ancho = self.ancho(cid)
                    self._cache_glifos[cid] = g
                    return g
                if isinstance(g, (list, tuple)) and g and isinstance(g[0], (list, tuple)) and g[0] and isinstance(g[0][0], str):
                    # lista de contornos crudos normalizados
                    g = Glifo(nombre='cid%d' % cid, contornos=list(g),
                              pintadas=_pintadas_de_contornos(list(g)),
                              ancho=self.ancho(cid), codigo=cid, origen='CID externo')
                    self._cache_glifos[cid] = g
                    return g
        gid = self.gid(cid)
        contornos = []
        nombre = 'cid%d' % cid
        if self.ttf is not None:
            try:
                contornos = self.ttf.contornos_gid(gid)
                if self.ttf._advances and self.anchos_prog is None:
                    pass
            except Exception:
                contornos = []
        if not contornos and self.cff is not None:
            try:
                gid_cff = gid
                if not getattr(self.cff, 'cid_keyed', False) and self.descendiente_tipo == 'CIDFontType0':
                    # name-keyed CFF usado como CID: buscar por CID si existe
                    gid_cff = self.cff.gid_de_cid(cid)
                elif getattr(self.cff, 'cid_keyed', False):
                    gid_cff = self.cff.gid_de_cid(cid)
                contornos = self.cff.contornos_gid(gid_cff)
            except Exception:
                contornos = []
        pintadas = _pintadas_de_contornos(contornos)
        g = Glifo(nombre=nombre, contornos=contornos, pintadas=pintadas,
                  ancho=self.ancho(cid), codigo=cid,
                  origen='Type0/' + (self.descendiente_tipo or 'CID'))
        self._cache_glifos[cid] = g
        return g


def _cargar_cid_to_gid(valor, resolver):
    valor = _resolver(valor, resolver)
    if valor is None:
        return None
    if isinstance(valor, str):
        return None  # /Identity (u otro nombre no soportado) -> identidad
    if isinstance(valor, (list, tuple)):
        # Lista de GIDs ya materializada por el parser.
        return [int(x) & 0xFFFF for x in valor]
    if isinstance(valor, bytes):
        limpio = valor.strip()
        if limpio in (b'Identity', b'/Identity') or limpio.startswith(b'/'):
            return None
        # Un stream ya materializado como bytes: tabla big-endian de uint16.
    datos = _datos_stream(valor, resolver)
    if not datos:
        return {}
    n = len(datos) // 2
    tabla = [struct.unpack_from('>H', datos, 2 * i)[0] for i in range(n)]
    return tabla


def cargar_type0(dic, resolver=None, nombre='F1', proveedor_ttf=None,
                 proveedor_cff=None, directorio_cmap=None, resolver_cmap=None,
                 estricto_cmap=False):
    """Carga una fuente /Type0 (CIDFontType0 o CIDFontType2) desde PDF.

    ``directorio_cmap``/``resolver_cmap`` permiten resolver CMaps
    predefinidos que no sean Identity-H/V (ver ``cargar_cmap_predefinido``);
    si un nombre predefinido no está disponible se degrada a Identity-H y se
    anota el nombre en ``FuenteType0.cmap_faltante``.  Se leen /W, /DW,
    /W2, /DW2, /CIDToGIDMap, /ToUnicode y FontFile2/FontFile3.
    """
    dic = _resolver(dic, resolver)
    basefont = _nombre(_resolver(_clave(dic, 'BaseFont'), resolver)) or ''
    enc_val = _resolver(_clave(dic, 'Encoding'), resolver)
    cmap, cmap_faltante = cmap_desde_valor(
        enc_val, resolver=resolver_cmap, directorio_cmap=directorio_cmap,
        estricto=estricto_cmap)
    desc_list = _resolver_valor(_clave(dic, 'DescendantFonts'), resolver)
    desc = {}
    if isinstance(desc_list, (list, tuple)) and desc_list:
        desc = _resolver(desc_list[0], resolver)
        if not isinstance(desc, dict):
            desc = {}
    subtipo = _nombre(_resolver(_clave(desc, 'Subtype'), resolver)) or ''
    if subtipo not in ('CIDFontType0', 'CIDFontType2'):
        # Algunos PDFs lo omiten; deducir por FontFile2/FontFile3.
        subtipo = 'CIDFontType2'
    descriptor = _resolver(_clave(desc, 'FontDescriptor'), resolver)
    if not isinstance(descriptor, dict):
        descriptor = {}
    dw = _resolver(_clave(desc, 'DW'), resolver)
    try:
        dw = float(dw) if dw is not None else 1000.0
    except (TypeError, ValueError):
        dw = 1000.0
    w_val = _resolver_valor(_clave(desc, 'W'), resolver)
    if not isinstance(w_val, (list, tuple)):
        w_val = []
    anchos = anchos_desde_W(w_val, dw)
    dw2_val = _resolver_valor(_clave(desc, 'DW2'), resolver)
    if isinstance(dw2_val, (list, tuple)) and len(dw2_val) >= 2:
        try:
            dw2 = tuple(float(x) for x in dw2_val[:3])
        except (TypeError, ValueError):
            dw2 = (880.0, -1000.0)
    else:
        dw2 = (880.0, -1000.0)
    w2_val = _resolver_valor(_clave(desc, 'W2'), resolver)
    if isinstance(w2_val, (list, tuple)) and w2_val:
        anchos_w2 = anchos_desde_W2(w2_val, dw2)
    else:
        anchos_w2 = None
    cid_to_gid = _cargar_cid_to_gid(_clave(desc, 'CIDToGIDMap'), resolver)
    # Programas embebidos
    ttf = None
    cff = None
    ff2 = _resolver(_clave(descriptor, 'FontFile2'), resolver)
    ff3 = _resolver(_clave(descriptor, 'FontFile3'), resolver)
    ff1 = _resolver(_clave(descriptor, 'FontFile'), resolver)
    if ff2 is not None:
        try:
            datos = _datos_stream(ff2, resolver)
            ttf = proveedor_ttf(datos) if callable(proveedor_ttf) else cargar_ttf(datos)
        except Exception:
            ttf = None
    if ff3 is not None:
        try:
            sub_ff3 = _nombre(_resolver(_clave(ff3, 'Subtype'), resolver)) or ''
            datos = _datos_stream(ff3, resolver)
            if sub_ff3 == 'OpenType':
                # OpenType con CFF dentro: el cargador externo de fuentes
                # (fuentes_ttf) entiende OTTO; el mínimo local solo glyf.
                if callable(proveedor_ttf):
                    try:
                        ttf = ttf or proveedor_ttf(datos)
                    except Exception:
                        pass
                if ttf is None:
                    try:
                        cff = proveedor_cff(datos) if callable(proveedor_cff) else cargar_cff(datos)
                    except Exception:
                        cff = None
            elif ttf is None or subtipo == 'CIDFontType0':
                cff = proveedor_cff(datos) if callable(proveedor_cff) else cargar_cff(datos)
        except Exception:
            cff = None
    if ff1 is not None and ttf is None and cff is None:
        try:
            datos = _datos_stream(ff1, resolver)
            programa = leer_type1(datos)
            # Adaptador mínimo: CFF no aplica; se deja sin contornos.
            ttf = None
        except Exception:
            pass
    tu_obj = _resolver(_clave(dic, 'ToUnicode'), resolver)
    to_unicode = None
    if tu_obj is not None:
        try:
            to_unicode = CMapUnicode.parse(_datos_stream(tu_obj, resolver))
        except Exception:
            to_unicode = None
    return FuenteType0(nombre=nombre, basefont=basefont, cmap=cmap,
                       descendiente_tipo=subtipo, dw=dw, anchos=anchos,
                       dw2=dw2, anchos_w2=anchos_w2, ttf=ttf, cff=cff,
                       cid_to_gid=cid_to_gid, to_unicode=to_unicode,
                       vertical=cmap.vertical, cmap_faltante=cmap_faltante)


# ---------------------------------------------------------------------------
# 9. Cargador genérico y TrueType simple de conveniencia.
# ---------------------------------------------------------------------------

class FuenteTrueTypeSimple(FuentePDF):
    """Fuente simple /TrueType embebida (FontFile2) con glyf mínimo."""
    subtipo = 'TrueType'

    def __init__(self, programa, nombre='F1', basefont='', encoding=None,
                 widths=None, primeros=0, missing_width=0.0, to_unicode=None):
        super().__init__(nombre)
        self.basefont = basefont or nombre
        self.programa = programa
        self.encoding = encoding or CodificacionSimple(_WINANSI_A_NOMBRE, 'WinAnsiEncoding')
        self.widths = list(widths) if widths is not None else None
        self.primeros = int(primeros)
        self.missing_width = float(missing_width or 0.0)
        self.to_unicode = to_unicode
        self.tipo = 'simple'
        self.tamano_bytes = 1

    def gid(self, codigo):
        codigo = int(codigo)
        # Mapeo por nombre/Difference si existe, si no Unicode Latin-1.
        nombre = self.encoding.nombre(codigo)
        if nombre:
            g = _NOMBRE_A_STANDARD.get(nombre)
            if g is not None:
                cp = g
            elif len(nombre) == 1:
                cp = ord(nombre)
            else:
                cp = codigo
        else:
            cp = codigo
        gid = self.programa.gid_unicode(cp)
        if not gid and codigo < 256:
            gid = self.programa.gid_unicode(codigo)
        return gid

    def ancho(self, codigo):
        codigo = int(codigo)
        if self.widths is not None:
            i = codigo - self.primeros
            if 0 <= i < len(self.widths):
                return float(self.widths[i])
            return float(self.missing_width)
        w = self.programa.ancho_gid(self.gid(codigo))
        return w or 0.0

    def glifo(self, codigo):
        codigo = int(codigo)
        if codigo in self._cache_glifos:
            return self._cache_glifos[codigo]
        gid = self.gid(codigo)
        conts = self.programa.contornos_gid(gid)
        g = Glifo(nombre=self.encoding.nombre(codigo) or '', contornos=conts,
                  pintadas=_pintadas_de_contornos(conts), ancho=self.ancho(codigo),
                  codigo=codigo, origen='TrueType')
        self._cache_glifos[codigo] = g
        return g


def cargar_truetype(dic, resolver=None, nombre='F1'):
    """Carga una fuente simple /TrueType embebida (FontFile2)."""
    dic = _resolver(dic, resolver)
    basefont = _nombre(_resolver(_clave(dic, 'BaseFont'), resolver)) or ''
    descriptor = _resolver(_clave(dic, 'FontDescriptor'), resolver)
    if not isinstance(descriptor, dict):
        descriptor = {}
    ff2 = _resolver(_clave(descriptor, 'FontFile2'), resolver)
    programa = cargar_ttf(_datos_stream(ff2, resolver))
    encoding = CodificacionSimple.desde_pdf(
        _clave(dic, 'Encoding'), resolver, base_por_defecto='WinAnsiEncoding')
    widths = _resolver_valor(_clave(dic, 'Widths'), resolver)
    if widths is not None and not isinstance(widths, (list, tuple)):
        widths = None
    primeros = int(_resolver(_clave(dic, 'FirstChar'), resolver) or 0)
    missing = _resolver(_clave(descriptor, 'MissingWidth'), resolver)
    missing = float(missing) if isinstance(missing, (int, float)) else 0.0
    tu_obj = _resolver(_clave(dic, 'ToUnicode'), resolver)
    to_unicode = None
    if tu_obj is not None:
        try:
            to_unicode = CMapUnicode.parse(_datos_stream(tu_obj, resolver))
        except Exception:
            to_unicode = None
    return FuenteTrueTypeSimple(programa, nombre=nombre, basefont=basefont,
                                encoding=encoding, widths=widths,
                                primeros=primeros, missing_width=missing,
                                to_unicode=to_unicode)


def cargar_fuente(dic, resolver=None, nombre='F1', **opciones):
    """Detecta /Subtype y carga Type1, Type0, Type3 o TrueType simple."""
    dic = _resolver(dic, resolver)
    subtipo = _nombre(_resolver(_clave(dic, 'Subtype'), resolver)) or ''
    if subtipo == 'Type1':
        return cargar_type1(dic, resolver, nombre=nombre)
    if subtipo == 'Type0':
        return cargar_type0(dic, resolver, nombre=nombre,
                             proveedor_ttf=opciones.get('proveedor_ttf'),
                             proveedor_cff=opciones.get('proveedor_cff'))
    if subtipo == 'Type3':
        return cargar_type3(dic, resolver, nombre=nombre)
    if subtipo == 'TrueType':
        return cargar_truetype(dic, resolver, nombre=nombre)
    # Si no declara subtipo, probar por claves.
    if _clave(dic, 'CharProcs') is not None:
        return cargar_type3(dic, resolver, nombre=nombre)
    if _clave(dic, 'DescendantFonts') is not None:
        return cargar_type0(dic, resolver, nombre=nombre)
    if _clave(dic, 'FontDescriptor') is not None:
        return cargar_type1(dic, resolver, nombre=nombre)
    raise ValueError('subtipo de fuente no soportado: %r' % (subtipo,))


# ---------------------------------------------------------------------------
# 10. Emisión BF conectable (datos compactos + celdas de filas/anchos).
# ---------------------------------------------------------------------------

def empaquetar_filas(filas):
    """Empaqueta 8 filas de 8 bits en una celda uint64 (fila 0 = bits 0..7)."""
    if len(filas) != 8:
        raise ValueError('un glifo 8x8 necesita exactamente 8 filas')
    celda = 0
    for y, fila in enumerate(filas):
        if not 0 <= int(fila) <= 0xFF:
            raise ValueError('cada fila debe caber en un byte')
        celda |= (int(fila) & 0xFF) << (8 * y)
    return celda & ((1 << 64) - 1)


def desempaquetar_filas(celda):
    """Desempaqueta una celda uint64 en tupla de 8 bytes de fila."""
    celda = int(celda) & ((1 << 64) - 1)
    return tuple((celda >> (8 * y)) & 0xFF for y in range(8))


def empaquetar_mascara_4bit(mascara):
    """Empaqueta la cobertura de una ``Mascara`` a 4 bits por píxel.

    Devuelve una lista de celdas de 64 bits: 16 píxeles por celda, en orden
    de filas (arriba a abajo) y columnas (izquierda a derecha); el nibble 0
    de la primera celda es el píxel (0,0), en los bits 0..3. La cobertura se
    cuantiza ``valor >> 4`` (0..15). El último nibble puede sobrar a 0.
    """
    celdas = []
    acum = 0
    n = 0
    for b in mascara.datos:
        nib = (int(b) >> 4) & 0xF
        acum |= nib << (4 * n)
        n += 1
        if n == 16:
            celdas.append(acum)
            acum = 0
            n = 0
    if n:
        celdas.append(acum)
    return celdas


@dataclass
class DatosBF:
    """Tabla de glifos lista para construir celdas BF.

    ``filas[i]`` son 8 bytes (fila 0 arriba, bit x = columna x) del glifo
    ``codigos[i]``; ``anchos[i]`` es el avance redondeado a milésimas de em;
    ``empaquetadas[i]`` es la celda uint64 opcional de caché.
    """
    codigos: tuple
    filas: tuple
    anchos: tuple
    empaquetadas: tuple


def preparar_datos_bf(fuente, codigos):
    """Extrae filas 8x8, anchos y celdas empaquetadas de una fuente."""
    lista_cod = []
    lista_filas = []
    lista_anchos = []
    lista_pack = []
    for c in codigos:
        c = int(c)
        filas = fuente.filas(c) or (0,) * 8
        lista_cod.append(c)
        lista_filas.append(tuple(int(x) & 0xFF for x in filas))
        lista_anchos.append(int(round(float(fuente.ancho(c)))))
        lista_pack.append(empaquetar_filas(filas))
    return DatosBF(tuple(lista_cod), tuple(lista_filas),
                   tuple(lista_anchos), tuple(lista_pack))


def emitir_datos_bf(b, base, datos, base_anchos=None, base_empaquetadas=None):
    """Escribe la tabla BF con ``b.set(addr, valor)``.

    Layout devuelto en un diccionario:
      * ``base + 8*i + y``: fila y (0 arriba) del glifo i (8 celdas/glifo,
        formato que consume ``glifos.pintar_glifo`` como vector de filas).
      * ``base_anchos + i`` (si se da): ancho en milésimas de em.
      * ``base_empaquetadas + i`` (si se da): celda uint64 empaquetada.
    ``i`` es el índice en ``datos.codigos`` (la correspondencia código->índice
    queda en el modelo Python; el texto BF usa un mapa de códigos si lo hay).
    """
    dir_filas = base
    for i, filas in enumerate(datos.filas):
        for y in range(8):
            b.set(base + 8 * i + y, int(filas[y]) & 0xFF)
    dir_anchos = None
    if base_anchos is not None:
        dir_anchos = base_anchos
        for i, w in enumerate(datos.anchos):
            b.set(base_anchos + i, int(w) & 0xFFFFFFFFFFFFFFFF)
    dir_pack = None
    if base_empaquetadas is not None:
        dir_pack = base_empaquetadas
        for i, cel in enumerate(datos.empaquetadas):
            b.set(base_empaquetadas + i, int(cel) & 0xFFFFFFFFFFFFFFFF)
    return {
        'filas': dir_filas,
        'anchos': dir_anchos,
        'empaquetadas': dir_pack,
        'codigos': datos.codigos,
        'celdas_por_glifo': 8,
    }


# Emisores Brainfuck reales (módulo hermano fuentes_type1_bf.py).  Se
# reexportan de forma perezosa para que importar la referencia Python no
# cargue bfasm/indice ni cree ciclos.
_EMISORES_BF = (
    'emitir_tablas_byte_bf', 'emitir_tablas_mascara_bf',
    'emitir_cifrado_type1_bf', 'emitir_cifrar_type1_bf', 'emitir_cmap_bf',
    'emitir_fuente_type1_bf', 'emitir_fuente_type0_bf',
    'emitir_fuente_type3_bf', 'emitir_parsear_charstring_type1_bf',
    'emitir_charproc_type3_bf', 'emitir_ancho_type1_bf',
    'emitir_glifo_type1_bf', 'emitir_decodificar_type0_bf',
    'emitir_decodificar_tounicode_bf', 'emitir_ancho_type0_bf',
    'emitir_avance_type0_bf', 'emitir_ancho_vertical_type0_bf',
    'emitir_avance_vertical_type0_bf',
    'emitir_posicion_vertical_type0_bf', 'emitir_w2_type0_bf',
    'emitir_cid_to_gid_bf', 'emitir_glifo_type0_bf',
    'emitir_ancho_type3_bf', 'emitir_glifo_type3_bf',
    'emitir_contornos_type1_bf', 'emitir_contornos_type3_bf',
    'emitir_rasterizar_type1_bf', 'emitir_rasterizar_type3_bf',
)


def _delegar_bf(nombre):
    def funcion(*args, **kwargs):
        import fuentes_type1_bf as _m
        return getattr(_m, nombre)(*args, **kwargs)
    funcion.__name__ = nombre
    funcion.__qualname__ = nombre
    funcion.__doc__ = 'Reexporta fuentes_type1_bf.%s; ver ese módulo.' % nombre
    return funcion


for _n in _EMISORES_BF:
    globals()[_n] = _delegar_bf(_n)
del _n


__all__ = [
    'IDENTIDAD', 'MATRIZ_FUENTE_DEFECTO', 'mul_afin', 'aplicar',
    'Pintada', 'Glifo', 'Mascara', 'rasterizar_glifo',
    'CodificacionSimple', 'CMap', 'CMapUnicode', 'anchos_desde_W',
    'anchos_desde_W2', 'CMAPS_PREDEFINIDOS', 'CMAPS_REGISTRADOS',
    'CMAPS_UNICODE_REGISTRADOS', 'CMAP_DIRECTORIOS', 'CMAPS_CJK',
    'directorios_cmap_predefinidos', 'registrar_cmap_predefinido',
    'registrar_cmap', 'registrar_cmap_unicode',
    'cargar_cmap_predefinido', 'cmaps_disponibles', 'cmap_desde_valor',
    'cifrar_type1', 'descifrar_type1',
    'descifrar_charstring', 'cifrar_charstring', 'ProgramaType1',
    'leer_type1', 'interpretar_charstring_type1', 'FuentePDF', 'FuenteType1',
    'FuenteCFFSimple', 'ProveedorFuente', 'VistaTexto', 'cargar_type1', 'interpretar_type3',
    'FuenteType3', 'cargar_type3', 'ProgramaTTF', 'cargar_ttf',
    'ProgramaCFF', 'cargar_cff', 'FuenteType0', 'cargar_type0',
    'FuenteTrueTypeSimple', 'cargar_truetype', 'cargar_fuente',
    'empaquetar_filas', 'desempaquetar_filas', 'empaquetar_mascara_4bit',
    'DatosBF', 'preparar_datos_bf', 'emitir_datos_bf',
] + list(_EMISORES_BF)
