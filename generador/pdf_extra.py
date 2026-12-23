"""Capa Python de soporte para PDF real (features ausentes del lector BF).

Implementa, con solo la librería estándar:
  - lexer PDF tolerante (comentarios y espacios en cualquier hueco, nombres
    con #xx, cadenas literales/hexadecimales, arrays, dicts, referencias);
  - resolución de objetos por xref clásica, xref stream, tablas híbridas
    (/XRefStm), actualizaciones incrementales (/Prev), linealizados y
    object streams (/ObjStm);
  - streams con /Length indirecto, /Filter nombre o array, /DecodeParms
    (dict o array) y decodificación de Flate, ASCIIHex, ASCII85, RunLength,
    LZW y predictores TIFF/PNG (vía filtros.py);
  - cifrado estándar (/Encrypt /Standard R2..R6) vía `cifrado.py`:
    autenticación de contraseña de usuario/propietario, permisos /P,
    descifrado RC4/AES-128/AES-256 de cadenas y streams (antes de
    Flate/xref stream/ObjStm) y fallback limpio si el cifrado no se
    soporta o la contraseña no vale ('auto' descifra si puede y marca;
    'marcar' solo detecta; 'error' lanza ErrorPDFCifrado si queda
    bloqueado; 'ignorar' desactiva la marca);
  - árbol de páginas que hereda /MediaBox, /CropBox, /Rotate, /Resources y
    /UserUnit; geometría efectiva (CropBox ∩ MediaBox, rotación normalizada,
    UserUnit) y matriz PDF -> píxeles;
  - concatenación de /Contents (array de streams) sin separar tokens y
    tokenizador de contenido tolerante;
  - reconstrucción secuencial de objetos si la xref está dañada.

`pdfparse.ResolvedorRecursos` delega en `DocumentoPDF` manteniendo su API
pública, y `lector.py` usa estas utilidades en su camino Python.  El camino
Brainfuck compilado (pdfparse.Parser) sigue teniendo sus límites propios:
la integración y el diseño pendiente para el BF están en PDF_EXTRA.md.
"""

from __future__ import annotations

import math
import re
import zlib

try:
    import tarjetas as _tarjetas
    _LIM_NOMBRE = int(_tarjetas.LIMITE_NOMBRE_PDF)
    _LIM_STRING = int(_tarjetas.LIMITE_STRING_PDF)
    _MAX_ENTRADAS_LEXER = int(getattr(_tarjetas, 'LIMITE_ELEMENTOS_PDF', 100_000))
except Exception:  # pragma: no cover
    _LIM_NOMBRE = 1024
    _LIM_STRING = 1_048_576
    _MAX_ENTRADAS_LEXER = 100_000

import filtros
import cache_persistente as _cp


try:
    import tarjetas as _tarjetas_lim
    _LIM_OBJETOS = int(getattr(_tarjetas_lim, 'LIMITE_OBJETOS_PY', 200_000))
    _LIM_ENTRADAS = int(getattr(_tarjetas_lim, 'LIMITE_XREF_ENTRADAS', 8192))
    _LIM_CADENA_XREF = int(getattr(_tarjetas_lim, 'LIMITE_CADENA_XREF', 32))
    _LIM_ANIDAMIENTO = int(getattr(_tarjetas_lim, 'LIMITE_ANIDAMIENTO_PDF', 100))
except Exception:  # pragma: no cover
    _LIM_OBJETOS = 200_000
    _LIM_ENTRADAS = 8192
    _LIM_CADENA_XREF = 32
    _LIM_ANIDAMIENTO = 100
# Tope de entradas totales de xref (clasicas + streams) y de saltos de
# cadena /Prev-/XRefStm; los PDF reales rara vez pasan de decenas de miles.
_LIM_XREF_TOTAL = max(_LIM_OBJETOS, 200_000)
_LIM_SECCION_CLASICA = max(_LIM_ENTRADAS, 100_000)

# Lectura rapida de nodos /Pages y /Page para arboles enormes (1 M de
# niveles): se evita construir el diccionario completo con LexerPDF en cada
# nodo; si el objeto tiene propiedades heredadas o sintaxis rara se cae al
# parser normal.
_RE_TIPO_PAGE = re.compile(rb'/Type\s*/Page(?![A-Za-z])')
_RE_TIPO_PAGES = re.compile(rb'/Type\s*/Pages(?![A-Za-z])')
_RE_COUNT = re.compile(rb'/Count\s+(\d+)')
_RE_KIDS = re.compile(rb'/Kids\s*\[([^\]]*)\]')
_RE_REF = re.compile(rb'(\d+)\s+\d+\s+R')
_HEREDADAS = ('Resources', 'MediaBox', 'CropBox', 'Rotate',
              'UserUnit', 'Group')
_RE_HEREDADAS = tuple(('/' + k).encode('ascii') for k in _HEREDADAS)

class ErrorPDF(Exception):
    """Error de estructura PDF (recuperable o fatal según el contexto)."""


class ErrorPDFCifrado(ErrorPDF):
    """El PDF está cifrado (/Encrypt) y no se ha podido descifrar."""


class NombrePDF(str):
    """Nombre PDF sin la barra inicial (`/DeviceRGB` -> NombrePDF('DeviceRGB'))."""


class ReferenciaPDF:
    """Referencia indirecta `num gen R`."""
    __slots__ = ('num', 'gen')

    def __init__(self, num, gen=0):
        self.num = int(num)
        self.gen = int(gen)

    def __repr__(self):
        return 'ReferenciaPDF(%d, %d)' % (self.num, self.gen)


class StreamPDF:
    """Stream PDF: diccionario asociado y bytes crudos del stream."""
    __slots__ = ('dic', 'datos', 'obj_num', 'obj_gen', 'decodificado',
                 'error', 'offset_datos')

    def __init__(self, dic, datos, num=None, gen=0, offset_datos=None):
        self.dic = dic if isinstance(dic, dict) else {}
        self.datos = bytes(datos)
        # OJO: no llamar a estos atributos `num`/`gen`; lector._resolver_ref
        # distingue referencias por hasattr(obj, 'num') y hasattr(obj, 'gen').
        self.obj_num = num
        self.obj_gen = gen
        self.decodificado = None
        self.error = None
        self.offset_datos = offset_datos

    def get(self, clave, defecto=None):
        return self.dic.get(clave, defecto)

    def __getitem__(self, clave):
        return self.dic[clave]

    def __contains__(self, clave):
        return clave in self.dic


_WS = b' \t\r\n\x0c\x00'
_DELIM = b'()<>[]{}/%'
_HEX = b'0123456789abcdefABCDEF'


def _es_ws(c):
    return c in _WS


def _skip_ws(d, i, n=None):
    """Salta espacios y comentarios `%...fin de línea` en cualquier hueco."""
    if n is None:
        n = len(d)
    while i < n:
        c = d[i]
        if c in _WS:
            i += 1
        elif c == 0x25:  # '%'
            i += 1
            while i < n and d[i] not in (10, 13):
                i += 1
        else:
            break
    return i


def _nombre_decode(bruto):
    """Decodifica `#xx` en un nombre PDF."""
    if b'#' not in bruto:
        return bruto.decode('latin-1')
    salida = bytearray()
    i = 0
    n = len(bruto)
    while i < n:
        if bruto[i] == 0x23 and i + 2 < n:
            try:
                salida.append(int(bruto[i + 1:i + 3].decode('ascii'), 16))
                i += 3
                continue
            except ValueError:
                pass
        salida.append(bruto[i])
        i += 1
    return salida.decode('latin-1')


class LexerPDF:
    """Lexer de objetos PDF con pila de tokens y comentarios tolerantes."""

    def __init__(self, datos, pos=0):
        self.datos = bytes(datos) if not isinstance(datos, (bytes, bytearray)) else datos
        self.n = len(self.datos)
        self.i = int(pos)
        self.pila = []

    def _salta(self):
        self.i = _skip_ws(self.datos, self.i, self.n)

    def empujar(self, tok):
        self.pila.append(tok)

    def _literal(self, i):
        d = self.datos
        n = self.n
        j = i + 1
        nivel = 1
        salida = bytearray()
        while j < n and nivel:
            ch = d[j]
            if ch == 0x5C:  # '\'
                j += 1
                if j >= n:
                    break
                esc = d[j]
                mapa = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8,
                        0x66: 12, 0x28: 40, 0x29: 41, 0x5C: 92}
                if esc in mapa:
                    if len(salida) < _LIM_STRING:
                        salida.append(mapa[esc])
                    j += 1
                elif 0x30 <= esc <= 0x37:
                    k = j
                    while k < n and k < j + 3 and 0x30 <= d[k] <= 0x37:
                        k += 1
                    if len(salida) < _LIM_STRING:
                        salida.append(int(d[j:k], 8) & 0xFF)
                    j = k
                elif esc in (10, 13):
                    j += 1
                    if esc == 13 and j < n and d[j] == 10:
                        j += 1
                else:
                    if len(salida) < _LIM_STRING:
                        salida.append(esc)
                    j += 1
            elif ch == 0x28:
                nivel += 1
                if len(salida) < _LIM_STRING:
                    salida.append(ch)
                j += 1
            elif ch == 0x29:
                nivel -= 1
                if nivel and len(salida) < _LIM_STRING:
                    salida.append(ch)
                j += 1
            elif ch == 13:
                # PDF: fin de línea crudo en cadena literal -> \n
                if len(salida) < _LIM_STRING:
                    salida.append(10)
                j += 1
                if j < n and d[j] == 10:
                    j += 1
            else:
                if len(salida) < _LIM_STRING:
                    salida.append(ch)
                j += 1
        self.i = j
        return bytes(salida)

    def _hexstr(self, i):
        d = self.datos
        n = self.n
        j = i + 1
        nib = []
        while j < n and d[j] != 0x3E:
            c = d[j]
            if c not in _WS:
                if c in _HEX and len(nib) < 2 * _LIM_STRING:
                    nib.append(c)
                # los caracteres no hex se ignoran de forma tolerante
            j += 1
        if j < n:
            j += 1
        self.i = j
        if len(nib) % 2:
            nib.append(0x30)
        try:
            return bytes.fromhex(bytes(nib).decode('ascii'))
        except ValueError:
            return b''

    def token(self):
        if self.pila:
            return self.pila.pop()
        self._salta()
        d = self.datos
        n = self.n
        i = self.i
        if i >= n:
            return ('eof', None)
        c = d[i]
        if c == 0x3C and i + 1 < n and d[i + 1] == 0x3C:
            self.i = i + 2
            return ('kw', '<<')
        if c == 0x3E and i + 1 < n and d[i + 1] == 0x3E:
            self.i = i + 2
            return ('kw', '>>')
        if c == 0x5B:
            self.i = i + 1
            return ('kw', '[')
        if c == 0x5D:
            self.i = i + 1
            return ('kw', ']')
        if c == 0x2F:
            j = i + 1
            lim = i + 1 + _LIM_NOMBRE
            while j < n and d[j] not in _WS and d[j] not in _DELIM:
                j += 1
            self.i = j
            return ('name', NombrePDF(_nombre_decode(d[i + 1:min(j, lim)])))
        if c == 0x28:
            return ('str', self._literal(i))
        if c == 0x3C:
            return ('str', self._hexstr(i))
        if c == 0x7B or c == 0x7D:
            self.i = i + 1
            return ('kw', chr(c))
        if c in _DELIM:
            self.i = i + 1
            return ('kw', chr(c))
        j = i
        while j < n and d[j] not in _WS and d[j] not in _DELIM and d[j] not in b'{}':
            j += 1
        if j == i:
            j += 1
        self.i = j
        crudo = d[i:j].decode('latin-1')
        if crudo == 'true':
            return ('bool', True)
        if crudo == 'false':
            return ('bool', False)
        if crudo == 'null':
            return ('null', None)
        try:
            if re.match(r'^[+-]?\d+$', crudo):
                return ('int', int(crudo))
            if re.match(r'^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$', crudo):
                return ('num', float(crudo))
        except (ValueError, OverflowError):
            pass
        return ('kw', crudo)

    def leer_valor(self, prof=0):
        """Lee un objeto PDF completo (array/dict con recursión controlada)."""
        if prof > 200:
            raise ErrorPDF('anidamiento PDF excesivo')
        tok = self.token()
        if tok[0] == 'name':
            return tok[1]
        if tok[0] in ('str', 'bool', 'null', 'num'):
            return tok[1]
        if tok[0] == 'int':
            t2 = self.token()
            if t2[0] == 'int':
                t3 = self.token()
                if t3 == ('kw', 'R'):
                    return ReferenciaPDF(tok[1], t2[1])
                self.empujar(t3)
            self.empujar(t2)
            return tok[1]
        if tok[0] == 'eof':
            return None
        if tok[0] == 'kw' and tok[1] == '[':
            arr = []
            while len(arr) < _MAX_ENTRADAS_LEXER:
                t = self.token()
                if t == ('kw', ']') or t[0] == 'eof':
                    break
                self.empujar(t)
                arr.append(self.leer_valor(prof + 1))
            return arr
        if tok[0] == 'kw' and tok[1] == '<<':
            dic = {}
            while len(dic) < _MAX_ENTRADAS_LEXER:
                t = self.token()
                if t == ('kw', '>>') or t[0] == 'eof':
                    break
                if t[0] != 'name':
                    continue
                clave = str(t[1])
                dic[clave] = self.leer_valor(prof + 1)
            return dic
        if tok[0] == 'kw':
            return tok[1]
        return tok[1]


# Compatibilidad con el nombre antiguo de pdfparse
_LexerPDF = LexerPDF


def tokenizar_contenido(datos, al_inline=None):
    """Tokeniza un content stream en una lista de tokens (strings).

    Mismo formato que `lector._tokens_contenido`: números/operadores como
    texto, `/Nombre` para nombres, `()` para cadenas literales, `<>` para
    hexadecimales, `<<`/`>>`/`[`/`]`.  Ignora comentarios `%` en cualquier
    posición (también pegados a un token) y espacios PDF (incluido NUL).
    Al operar sobre la concatenación de varios streams, un token partido
    entre dos streams se reconstruye solo.
    """
    if isinstance(datos, str):
        datos = datos.encode('latin-1')
    d = bytes(datos)
    n = len(d)
    i = 0
    salida = []
    while i < n:
        c = d[i]
        if c in _WS:
            i += 1
            continue
        if c == 0x25:  # comentario
            while i < n and d[i] not in (10, 13):
                i += 1
            continue
        if c == 0x2F:  # nombre
            j = i + 1
            while j < n and d[j] not in _WS and d[j] not in _DELIM:
                j += 1
            salida.append('/' + _nombre_decode(d[i + 1:j]))
            i = j
            continue
        if c == 0x28:  # cadena literal
            j = i + 1
            nivel = 1
            while j < n and nivel:
                ch = d[j]
                if ch == 0x5C:
                    j += 2
                    continue
                if ch == 0x28:
                    nivel += 1
                elif ch == 0x29:
                    nivel -= 1
                j += 1
            salida.append('()')
            i = j
            continue
        if c == 0x3C:
            if i + 1 < n and d[i + 1] == 0x3C:
                salida.append('<<')
                i += 2
            else:
                j = i + 1
                while j < n and d[j] != 0x3E:
                    j += 1
                salida.append('<>')
                i = j + 1 if j < n else j
            continue
        if c == 0x3E and i + 1 < n and d[i + 1] == 0x3E:
            salida.append('>>')
            i += 2
            continue
        if c in b'[]':
            salida.append(chr(c))
            i += 1
            continue
        if c in b'{}':
            salida.append(chr(c))
            i += 1
            continue
        ini = i
        j = i
        while j < n and d[j] not in _WS and d[j] not in _DELIM and d[j] not in b'{}':
            j += 1
        if j == i:
            j += 1
        tok = d[i:j].decode('latin-1')
        if tok == 'BI':
            try:
                import imagen_stream as _ims
                from lector import ImagenInline
                spec, stream, fin = _ims.parsear_inline(d, ini)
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


# ---------------------------------------------------------------------------
# Documento PDF real
# ---------------------------------------------------------------------------

class GeometriaPagina:
    """Geometría efectiva de una página y su transformación a píxeles.

    Atributos:
      mediabox, cropbox: tuplas (x0, y0, x1, y1) en unidades de usuario
        (cropbox ya normalizada e intersectada con mediabox).
      caja_media, caja_recorte: alias de mediabox/cropbox.
      rotacion: 0, 90, 180 o 270 (grados horarios, /Rotate normalizado).
      userunit: /UserUnit efectivo (>0, por defecto 1.0).
      lado: lado mayor de salida en píxeles.
      ancho_px, alto_px: dimensiones del PPM/raster de salida.
      ancho_visible_pt, alto_visible_pt: tamaño físico en puntos
        (unidades de cropbox * userunit, con la rotación aplicada).
      escala_px_por_pt: píxeles por punto en la orientación mostrada.
      matriz: (a, b, c, d, e, f) con
          px = a*x + c*y + e ; py = b*x + d*y + f
        para (x, y) en espacio de usuario por defecto del PDF (y hacia
        arriba).  py crece hacia abajo (píxeles).
    """

    def __init__(self, mediabox, cropbox, rotacion, userunit, lado=1000):
        self.mediabox = tuple(float(v) for v in mediabox)
        self.cropbox = tuple(float(v) for v in cropbox)
        self.caja_media = self.mediabox
        self.caja_recorte = self.cropbox
        self.rotacion = int(rotacion) % 360
        if self.rotacion not in (0, 90, 180, 270):
            self.rotacion = (int(round(self.rotacion / 90.0)) * 90) % 360
        try:
            uu = float(userunit)
        except (TypeError, ValueError):
            uu = 1.0
        self.userunit = uu if math.isfinite(uu) and uu > 0 else 1.0
        self.lado = int(lado)
        self._calcular()

    def _calcular(self):
        x0, y0, x1, y1 = self.cropbox
        w = x1 - x0
        h = y1 - y0
        if self.rotacion in (90, 270):
            disp_w, disp_h = h, w
        else:
            disp_w, disp_h = w, h
        # Dimensions in points of the displayed page (0 if degenerate).
        self.ancho_visible_pt = disp_w * self.userunit
        self.alto_visible_pt = disp_h * self.userunit
        lado = max(1, self.lado)
        if disp_w <= 0 or disp_h <= 0:
            self.ancho_px, self.alto_px = lado, lado
            self.escala_px_por_pt = lado / max(1.0, self.userunit)
            self.matriz = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
            return
        if disp_w >= disp_h:
            self.ancho_px = lado
            self.alto_px = max(1, int((disp_h * lado) / disp_w + 0.5))
        else:
            self.alto_px = lado
            self.ancho_px = max(1, int((disp_w * lado) / disp_h + 0.5))
        # Pixels per point on the displayed page, then per user unit.  In
        # the affine map the UserUnit cancels for a page filling the raster,
        # but it is applied explicitly here and exposed in ancho_visible_pt.
        esc_pt_w = self.ancho_px / max(1e-12, self.ancho_visible_pt)
        esc_pt_h = self.alto_px / max(1e-12, self.alto_visible_pt)
        sx = esc_pt_w * self.userunit   # píxeles por unidad en eje X pantalla
        sy = esc_pt_h * self.userunit   # píxeles por unidad en eje Y pantalla
        self.escala_px_por_pt = (esc_pt_w + esc_pt_h) / 2.0
        r = self.rotacion
        if r == 0:
            # px = (x-x0)*sx ; py = (y1-y)*sy
            self.matriz = (sx, 0.0, 0.0, -sy, -x0 * sx, y1 * sy)
        elif r == 90:
            # 90 horario: px = (y-y0)*sx ; py = (x-x0)*sy
            self.matriz = (0.0, sy, sx, 0.0, -y0 * sx, -x0 * sy)
        elif r == 180:
            # px = (x1-x)*sx ; py = (y-y0)*sy
            self.matriz = (-sx, 0.0, 0.0, sy, x1 * sx, -y0 * sy)
        else:  # 270
            # px = (y1-y)*sx ; py = (x1-x)*sy
            self.matriz = (0.0, -sy, -sx, 0.0, y1 * sx, x1 * sy)

    # Transformaciones de conveniencia ---------------------------------------
    def a_pixel(self, x, y):
        a, b, c, d, e, f = self.matriz
        return (a * x + c * y + e, b * x + d * y + f)

    def a_usuario(self, px, py):
        a, b, c, d, e, f = self.matriz
        det = a * d - b * c
        if abs(det) < 1e-15:
            return (0.0, 0.0)
        x = (d * (px - e) - c * (py - f)) / det
        y = (-b * (px - e) + a * (py - f)) / det
        return (x, y)

    def como_dict(self):
        return {
            'media_box': self.mediabox,
            'crop_box': self.cropbox,
            'rotate': self.rotacion,
            'userunit': self.userunit,
            'lado': self.lado,
            'ancho_px': self.ancho_px,
            'alto_px': self.alto_px,
            'ancho_visible_pt': self.ancho_visible_pt,
            'alto_visible_pt': self.alto_visible_pt,
            'matriz': self.matriz,
        }

    def __repr__(self):
        return ('GeometriaPagina(mediabox=%r, cropbox=%r, rotate=%r, '
                'userunit=%r, %dx%d, matriz=%r)' %
                (self.mediabox, self.cropbox, self.rotacion,
                 self.userunit, self.ancho_px, self.alto_px, self.matriz))


_SIN_CACHE = object()


class DocumentoPDF:
    """Lector de objetos PDF real con xref clásica/stream/híbrida/incremental."""

    def __init__(self, datos, modo_cifrado='auto', contrasena=b'',
                 caches=None, cache_paginas=None, cache_flujos=None,
                 cache_recursos=None):
        if not isinstance(datos, (bytes, bytearray)):
            raise TypeError('datos debe ser bytes')
        if modo_cifrado not in ('auto', 'marcar', 'error', 'ignorar'):
            raise ValueError(
                'modo_cifrado debe ser auto, marcar, error o ignorar')
        self.datos = bytes(datos)
        # Cachés persistentes entre páginas/operaciones (ver cache_persistente.py).
        # `caches` puede ser un dict creado por `lector.crear_caches_persistentes`.
        if isinstance(caches, dict):
            self.caches = caches
        elif caches is not None and hasattr(caches, 'caches'):
            self.caches = caches.caches
        else:
            self.caches = {}
        if cache_paginas is None:
            cache_paginas = self.caches.get('paginas')
        if cache_flujos is None:
            cache_flujos = self.caches.get('flujos')
        if cache_recursos is None:
            cache_recursos = self.caches.get('recursos')
        self.cache_paginas = (cache_paginas if cache_paginas is not None
                              else _cp.CachePaginas())
        self.cache_flujos = (cache_flujos if cache_flujos is not None
                             else _cp.CacheFlujos())
        self.cache_recursos = (cache_recursos if cache_recursos is not None
                               else _cp.CacheRecursos())
        self.caches.setdefault('paginas', self.cache_paginas)
        self.caches.setdefault('flujos', self.cache_flujos)
        self.caches.setdefault('recursos', self.cache_recursos)
        self.objetos = {}
        self.trailer = {}
        self.xref = {}            # num -> ('off', offset, gen) | ('objstm', stm, idx)
        self.cifrado = False
        self.encrypt = None
        self.motivo_cifrado = None
        # Estado real de descifrado (cifrado.py).
        self.descifrado = False
        self.cifrado_soportado = False
        self.cifrado_info = None
        self.permisos = None
        self.tipo_contrasena = None
        self._cifrado_obj = None
        # Estado estático de /Encrypt (sin contraseña) para arbitrar la
        # emisión BF en tiempo de ejecución (cifrado_bf.CifradoRuntimeBF).
        self._cif_estatico = None
        self._encrypt_dict_estatico = None
        self._id0_estatico = b''
        self._runtime_cifrado_bf = None
        self._runtime_cifrado_bf_work = None
        self._encrypt_obj_num = None
        self._contrasena_pdf = contrasena if contrasena is not None else b''
        self.errores = []
        self._visitados_xref = set()
        self._entradas_xref = 0
        self._cargando = set()
        self._resolviendo_length = set()
        self._fallback = False
        self._escaneados = {}     # num -> (offset, gen) del rastreo secuencial
        self._objstm_cargados = set()
        self._objstm_cache = {}
        self._pagina_cache_py = {}
        self._checkpoints_pagina = []
        self._paginas = None
        self._trailer_fallback = {}
        self._leer_xrefs()
        self._recoger_cifrado()
        self.modo_cifrado = modo_cifrado
        if modo_cifrado == 'ignorar':
            self.cifrado = False
        elif self.cifrado:
            if modo_cifrado in ('auto', 'error'):
                self._activar_cifrado()
            if modo_cifrado == 'error' and not self.descifrado:
                raise ErrorPDFCifrado(
                    self.motivo_cifrado or 'PDF cifrado (/Encrypt)')
        self._asegurar_raiz()
        self._doc_id = _cp.id_documento(self.datos)
        self.cache_paginas.guardar_trailer(self._doc_id, dict(self.trailer))

    # -- localización de startxref y xref -----------------------------------
    def _offsets_startxref(self):
        """Todos los `startxref N` del fichero, en orden de aparición."""
        offs = []
        for m in re.finditer(rb'startxref\s+(-?\d+)', self.datos):
            try:
                off = int(m.group(1))
            except ValueError:
                continue
            if off >= 0:
                offs.append(off)
        return offs

    def _leer_xrefs(self):
        offs = self._offsets_startxref()
        mejor = None
        if offs:
            # El último startxref es el de la revisión más reciente.  Cada
            # intento es transaccional: un startxref falso (p. ej. dentro de
            # un stream) no debe contaminar xref/trailer de otro candidato.
            for off in reversed(offs):
                self.trailer = {}
                self.xref = {}
                self._visitados_xref = set()
                self._entradas_xref = 0
                try:
                    self._procesar_cadena_xref(off)
                except Exception as exc:
                    self.errores.append('xref %d: %s' % (off, exc))
                if self.trailer.get('Root'):
                    mejor = None
                    break
                if self.xref or self.trailer:
                    if mejor is None or len(self.xref) > len(mejor[0]):
                        mejor = (dict(self.xref), dict(self.trailer))
            if not self.trailer.get('Root') and mejor is not None:
                self.xref, self.trailer = mejor
        if not self.trailer.get('Root'):
            # puede que el trailer no tenga Root pero exista un catálogo
            self._buscar_catalogo()
        if not self.trailer.get('Root') and not self.objetos:
            self._scan_fallback()
            self._buscar_catalogo()
        if not self.trailer.get('Root') and not self.objetos:
            # último recurso: el catálogo puede estar en un ObjStm que el
            # rastreo no haya cargado todavía.
            self._buscar_catalogo()

    def _procesar_cadena_xref(self, offset, _prof=0):
        # Limites de cadena /Prev //XRefStm: profundidad 32 + conjunto de
        # offsets visitados (corta auto-bucles y ciclos).
        if _prof > _LIM_CADENA_XREF or len(self._visitados_xref) > _LIM_CADENA_XREF * 2:
            self.errores.append('cadena xref demasiado larga (%d)' % offset)
            return
        if isinstance(offset, float):
            offset = int(offset)
        if not isinstance(offset, int) or isinstance(offset, bool):
            raise ErrorPDF('offset xref no entero: %r' % (offset,))
        if offset in self._visitados_xref:
            return
        if offset < 0 or offset >= len(self.datos):
            raise ErrorPDF('startxref fuera del fichero: %d' % offset)
        self._visitados_xref.add(offset)
        d = self.datos
        i = _skip_ws(d, offset)
        if i >= len(d):
            raise ErrorPDF('startxref al final del fichero: %d' % offset)
        if d[i:i + 4] == b'xref' and (i + 4 >= len(d) or
                                       d[i + 4] in _WS):
            entradas = []
            trailer = self._parsear_xref_clasica(i + 4, entradas)
            if isinstance(trailer, dict):
                self._fusionar_trailer_nuevo(trailer)
            # Tabla híbrida: /XRefStm apunta a una xref stream que forma
            # parte de ESTA revisión.  Sus entradas (objetos comprimidos,
            # sobre todo) tienen prioridad sobre la tabla clásica; por eso
            # se procesa antes de registrar las entradas clásicas.
            xstm = trailer.get('XRefStm') if isinstance(trailer, dict) else None
            if isinstance(xstm, float):
                xstm = int(xstm)
            if isinstance(xstm, int) and not isinstance(xstm, bool) and xstm > 0:
                try:
                    self._procesar_cadena_xref(xstm, _prof + 1)
                except Exception as exc:
                    self.errores.append('XRefStm %d: %s' % (xstm, exc))
            for num, entrada in entradas:
                self._registrar_xref(num, entrada)
            prev = trailer.get('Prev') if isinstance(trailer, dict) else None
            if isinstance(prev, float):
                prev = int(prev)
            if isinstance(prev, int) and not isinstance(prev, bool) and prev >= 0:
                self._procesar_cadena_xref(prev, _prof + 1)
            return
        # xref stream u objeto en offset
        self._parsear_xref_stream(offset, _prof)

    def _fusionar_trailer_nuevo(self, trailer):
        """Trailer de la revisión actual: sus claves ganan a las anteriores.

        Se procesa siempre de la revisión más reciente a la más antigua, así
        que la primera aparición de una clave es la que manda.  Antes se
        sobrescribían Root/Encrypt/Info/ID/Size con los trailers viejos.
        """
        for k, v in trailer.items():
            if k in ('Prev', 'XRefStm', 'Type', 'W', 'Index', 'Filter',
                     'DecodeParms', 'Length'):
                # Claves de estructura de la sección, no del trailer lógico.
                if k not in self.trailer:
                    self.trailer[k] = v
                continue
            self.trailer.setdefault(k, v)

    def _parsear_xref_clasica(self, pos, entradas=None):
        d = self.datos
        n = len(d)
        lex = LexerPDF(d, pos)
        while True:
            tok = lex.token()
            if tok[0] == 'eof':
                return {}
            if tok[0] == 'kw' and tok[1] == 'trailer':
                val = lex.leer_valor()
                return val if isinstance(val, dict) else {}
            if tok[0] != 'int':
                # basura antes de trailer: intentar localizar 'trailer'
                k = d.find(b'trailer', lex.i)
                if k < 0:
                    return {}
                lex = LexerPDF(d, k + 7)
                continue
            inicio = tok[1]
            t2 = lex.token()
            if t2[0] != 'int':
                k = d.find(b'trailer', lex.i)
                if k < 0:
                    return {}
                lex = LexerPDF(d, k + 7)
                continue
            cuenta = t2[1]
            if inicio < 0 or cuenta < 0 or cuenta > _LIM_SECCION_CLASICA:
                raise ErrorPDF('subsección xref absurda: %d %d' %
                               (inicio, cuenta))
            if self._entradas_xref + cuenta > _LIM_XREF_TOTAL:
                raise ErrorPDF('demasiadas entradas en la xref')
            self._entradas_xref += cuenta
            for j in range(cuenta):
                t_off = lex.token()
                t_gen = lex.token()
                t_flag = lex.token()
                if t_off[0] not in ('int',) or t_gen[0] not in ('int',):
                    raise ErrorPDF('entrada xref clásica inválida')
                if t_flag[0] != 'kw' or t_flag[1] not in ('n', 'f'):
                    raise ErrorPDF('flag xref clásica inválida')
                num = inicio + j
                if t_flag[1] == 'n':
                    entrada = ('off', t_off[1], t_gen[1])
                else:
                    # libre: en una actualización incremental borra la
                    # entrada viva de una revisión anterior
                    entrada = ('free',)
                if entradas is not None:
                    entradas.append((num, entrada))
                else:
                    self._registrar_xref(num, entrada)
            # siguiente subsección o trailer

    def _registrar_xref(self, num, entrada):
        if num < 0:
            return
        if num not in self.xref:
            self.xref[num] = entrada

    def _parsear_xref_stream(self, offset, _prof=0):
        res = self._parsear_objeto_en(offset, num_esperado=None,
                                      permitir_sin_xref=True)
        if res is None:
            raise ErrorPDF('objeto xref ilegible en %d' % offset)
        num, gen, val, _fin = res
        if not isinstance(val, StreamPDF):
            raise ErrorPDF('xref stream esperado en %d' % offset)
        dic = val.dic
        self._fusionar_trailer_nuevo(dic)
        w = self._resolver_sin_xref(dic.get('W'))
        if not isinstance(w, list) or len(w) != 3 or not all(
                isinstance(x, int) and not isinstance(x, bool) and x >= 0
                for x in w):
            raise ErrorPDF('xref stream sin /W válido')
        if any(x > 16 for x in w):
            raise ErrorPDF('xref stream con /W absurdo')
        size = self._resolver_sin_xref(dic.get('Size', 0))
        if isinstance(size, float):
            size = int(size)
        if not isinstance(size, int) or isinstance(size, bool):
            size = 0
        index = self._resolver_sin_xref(dic.get('Index'))
        if not isinstance(index, list) or len(index) % 2:
            index = [0, size]
        datos = self._decodificar_stream_sin_xref(val)
        anchos = [int(x) for x in w]
        registro = sum(anchos)
        if registro <= 0:
            raise ErrorPDF('xref stream con /W nulo')
        pos = 0
        for k in range(0, len(index), 2):
            inicio = self._resolver_sin_xref(index[k])
            cuenta = self._resolver_sin_xref(index[k + 1])
            try:
                inicio = int(inicio or 0)
                cuenta = int(cuenta or 0)
            except (TypeError, ValueError):
                continue
            if inicio < 0 or cuenta < 0 or cuenta > _LIM_XREF_TOTAL:
                raise ErrorPDF('sección xref stream absurda')
            if self._entradas_xref + cuenta > _LIM_XREF_TOTAL:
                raise ErrorPDF('demasiadas entradas en xref streams')
            self._entradas_xref += cuenta
            for j in range(cuenta):
                if pos + registro > len(datos):
                    break
                campos = []
                p = pos
                for ancho in anchos:
                    if ancho == 0:
                        campos.append(None)
                    else:
                        campos.append(int.from_bytes(datos[p:p + ancho], 'big'))
                        p += ancho
                pos += registro
                tipo = campos[0] if campos[0] is not None else 1
                f1 = campos[1] if campos[1] is not None else 0
                f2 = campos[2] if campos[2] is not None else 0
                num = inicio + j
                if tipo == 1:
                    if f1:
                        self._registrar_xref(num, ('off', f1, f2))
                elif tipo == 2:
                    if f1:
                        self._registrar_xref(num, ('objstm', f1, f2))
                elif tipo == 0:
                    self._registrar_xref(num, ('free',))
        # procesar Prev (y XRefStm si apareciera) tras fusionar el trailer
        xstm = dic.get('XRefStm')
        if isinstance(xstm, float):
            xstm = int(xstm)
        if isinstance(xstm, int) and not isinstance(xstm, bool) and \
                xstm > 0 and xstm != offset:
            try:
                self._procesar_cadena_xref(xstm, _prof + 1)
            except Exception as exc:
                self.errores.append('XRefStm %d: %s' % (xstm, exc))
        prev = dic.get('Prev')
        if isinstance(prev, float):
            prev = int(prev)
        if isinstance(prev, int) and not isinstance(prev, bool) and prev >= 0:
            self._procesar_cadena_xref(prev, _prof + 1)

    def _resolver_sin_xref(self, obj, prof=0):
        vistos = set()
        while isinstance(obj, ReferenciaPDF) and prof < 8:
            if obj.num in vistos:
                return None
            vistos.add(obj.num)
            try:
                obj = self._obtener_objeto(obj.num)
            except Exception:
                return None
        if isinstance(obj, list):
            return [self._resolver_sin_xref(x, prof + 1) for x in obj]
        if isinstance(obj, dict):
            return {k: self._resolver_sin_xref(v, prof + 1)
                    for k, v in obj.items()}
        return obj

    def _decodificar_stream_sin_xref(self, stream):
        # Los xref streams pueden ser grandes (decenas de MB en PDFs con
        # millones de objetos); se acota explicitamente para no confundir el
        # cupo general de 2 MB de streams con una bomba.
        return self.datos_stream(stream, max_salida=64 * 1024 * 1024,
                                 max_entrada=64 * 1024 * 1024)

    # -- objetos ------------------------------------------------------------
    def _parsear_objeto_en(self, offset, num_esperado=None,
                           permitir_sin_xref=False):
        d = self.datos
        n = len(d)
        if offset < 0 or offset >= n:
            return None
        lex = LexerPDF(d, offset)
        t_num = lex.token()
        t_gen = lex.token()
        t_obj = lex.token()
        if t_num[0] != 'int' or t_gen[0] != 'int' or \
                t_obj[0] != 'kw' or t_obj[1] != 'obj':
            return None
        num = int(t_num[1])
        gen = int(t_gen[1])
        if num_esperado is not None and num != num_esperado:
            # tolerar desajuste de número (xrefs dañadas) pero no de tipo
            pass
        val = lex.leer_valor()
        # Cadenas de los objetos descifradas con la clave del objeto; se
        # excluyen el diccionario /Encrypt y los xref streams.
        if (self.descifrado and self._cifrado_obj is not None and
                num != self._encrypt_obj_num):
            es_xref = False
            if isinstance(val, dict):
                tipo_val = val.get('Type')
                es_xref = (str(tipo_val).lstrip('/') == 'XRef'
                           if tipo_val is not None else False)
            if not es_xref:
                val = self._descifrar_valor(val, num, gen)
        pos = _skip_ws(d, lex.i, n)
        if d[pos:pos + 6] == b'stream' and (
                pos + 6 >= n or d[pos + 6] in b' \t\r\n\x0c\x00'):
            # 'stream' seguido de EOL (CRLF, LF o CR; tolerar espacios)
            p = pos + 6
            while p < n and d[p] in b' \t':
                p += 1
            if d[p:p + 2] == b'\r\n':
                p += 2
            elif p < n and d[p] in (10, 13):
                p += 1
            inicio_datos = p
            dic = val if isinstance(val, dict) else {}
            largo = self._longitud_stream(dic, num)
            fin = None
            fin_endstream = None
            if isinstance(largo, int) and largo >= 0 and \
                    inicio_datos + largo <= n:
                cand = inicio_datos + largo
                q = _skip_ws(d, cand, n)
                if d[q:q + 9] == b'endstream':
                    fin = cand
                    fin_endstream = q + 9
            if fin is None:
                k = d.find(b'endstream', inicio_datos)
                if k < 0:
                    k = n
                fin = k
                # quitar un salto de línea que precede a endstream
                if d[fin - 2:fin] == b'\r\n':
                    fin -= 2
                elif fin > inicio_datos and d[fin - 1:fin] in (b'\n', b'\r'):
                    fin -= 1
                fin_endstream = k + 9 if k + 9 <= n else n
            datos_stream = d[inicio_datos:fin]
            val = StreamPDF(dic, datos_stream, num=num, gen=gen,
                            offset_datos=inicio_datos)
            siguiente = fin_endstream
        else:
            siguiente = lex.i
        k = d.find(b'endobj', max(siguiente, lex.i))
        if k >= 0 and k - max(siguiente, lex.i) < 65536:
            fin_obj = k + 6
        else:
            fin_obj = max(siguiente, lex.i)
        return num, gen, val, fin_obj

    def _longitud_stream(self, dic, num_actual):
        largo = dic.get('Length')
        if isinstance(largo, ReferenciaPDF):
            if largo.num == num_actual or largo.num in self._resolviendo_length:
                return None
            self._resolviendo_length.add(largo.num)
            try:
                obj = self._obtener_objeto(largo.num)
                if isinstance(obj, ReferenciaPDF):
                    obj = self.resolver(obj)
            except Exception:
                obj = None
            finally:
                self._resolviendo_length.discard(largo.num)
            largo = obj
        if isinstance(largo, bool):
            return None
        if isinstance(largo, int):
            return largo
        if isinstance(largo, float) and largo.is_integer():
            return int(largo)
        return None

    def _obtener_objeto(self, num, guardar=True):
        num = int(num)
        if num in self.objetos:
            return self.objetos[num]
        if num in self._cargando:
            return None
        self._cargando.add(num)
        try:
            entrada = self.xref.get(num)
            if entrada is None and self._fallback and num in self._escaneados:
                off, gen = self._escaneados[num]
                entrada = ('off', off, gen)
            if entrada is None and not self._fallback:
                # último recurso: rastreo secuencial perezoso que conserva
                # las entradas válidas de la xref (p. ej. objetos ObjStm).
                self._scan_fallback(conservar=True)
                entrada = self.xref.get(num)
                if entrada is None and num in self._escaneados:
                    off, gen = self._escaneados[num]
                    entrada = ('off', off, gen)
            if entrada is None:
                if guardar:
                    self.objetos[num] = None
                return None
            tipo = entrada[0]
            val = None
            if tipo == 'free':
                val = None
            elif tipo == 'off':
                _, off, gen = entrada
                res = self._parsear_objeto_en(off, num_esperado=num)
                if res is None:
                    # offset malo: probar rastreo secuencial (conservando la
                    # xref válida que ya tuviéramos)
                    if not self._fallback:
                        self._scan_fallback(conservar=True)
                        if num in self._escaneados:
                            off2, gen2 = self._escaneados[num]
                            res = self._parsear_objeto_en(off2, num_esperado=num)
                if res is not None:
                    _, _, val, _ = res
            elif tipo == 'objstm':
                _, stm_num, idx = entrada
                val = self._objeto_de_objstm(num, stm_num, idx)
            if guardar:
                self.objetos[num] = val
            return val
        finally:
            self._cargando.discard(num)

    def _cargar_objstm(self, stm_num):
        """Carga y cachea un ObjStm sin parsear todos sus objetos.

        Guarda los bytes descomprimidos y la cabecera de pares (num, offset).
        Así un árbol de páginas de 1 M de niveles no llena la memoria con
        millones de diccionarios: solo se parsea el objeto pedido.
        """
        stm_num = int(stm_num)
        if stm_num in self._objstm_cache:
            return self._objstm_cache[stm_num]
        if stm_num in self._objstm_cargados:
            return None
        self._objstm_cargados.add(stm_num)
        try:
            stm = self._obtener_objeto(stm_num)
        except Exception as exc:
            self.errores.append('ObjStm %d: %s' % (stm_num, exc))
            return None
        if not isinstance(stm, StreamPDF):
            return None
        dic = stm.dic
        datos = self.datos_stream(stm, max_salida=64 * 1024 * 1024,
                                  max_entrada=64 * 1024 * 1024)
        if not datos:
            return None
        n_obj = self.resolver(dic.get('N'))
        first = self.resolver(dic.get('First'))
        if not isinstance(n_obj, int) or not isinstance(first, int):
            return None
        if n_obj < 0 or n_obj > 2_000_000 or first < 0 or first > len(datos):
            return None
        lex = LexerPDF(datos, 0)
        pares = []
        try:
            for _ in range(n_obj):
                t1 = lex.token()
                t2 = lex.token()
                if t1[0] != 'int' or t2[0] != 'int':
                    break
                pares.append((int(t1[1]), int(t2[1])))
        except Exception:
            pass
        cache = (datos, first, pares)
        self._objstm_cache[stm_num] = cache
        return cache

    def _objeto_de_objstm(self, num, stm_num, idx):
        cache = self._cargar_objstm(stm_num)
        if cache is None:
            return None
        datos, first, pares = cache
        pos = None
        if isinstance(idx, int) and 0 <= idx < len(pares) and pares[idx][0] == num:
            pos = first + pares[idx][1]
        else:
            for onum, off in pares:
                if onum == num:
                    pos = first + off
                    break
        if pos is None or pos < 0 or pos >= len(datos):
            return None
        try:
            return LexerPDF(datos, pos).leer_valor()
        except Exception:
            return None

    def _scan_fallback(self, conservar=False):
        """Reconstruye xref/objetos rastreando `n g obj` y trailers.

        El rastreo salta el interior de los streams usando el propio lexer
        (asi un `N G obj` dentro de datos binarios no pisa un objeto real) y
        se queda con la ultima aparicion de cada numero (revision vigente).
        Con `conservar=True` (recuperación perezosa) no se destruyen las
        entradas válidas ya conocidas: solo se añaden las que falten.
        """
        if self._fallback and self._escaneados:
            return
        self._fallback = True
        d = self.datos
        n = len(d)
        self._escaneados = {}
        if not conservar:
            self.xref = {}
        i = 0
        vistos = 0
        rangos_stream = []
        while i < n and vistos < _LIM_XREF_TOTAL * 4:
            m = re.search(rb'(?<![0-9])(\d+)\s+(\d+)\s+obj\b', d[i:])
            if not m:
                break
            pos = i + m.start()
            vistos += 1
            num = int(m.group(1))
            gen = int(m.group(2))
            if num > _LIM_XREF_TOTAL:
                i = pos + max(1, m.end() - m.start())
                continue
            fin = None
            try:
                res = self._parsear_objeto_en(pos, num_esperado=num,
                                              permitir_sin_xref=True)
                if res is not None:
                    _, gen_obj, val, fin = res
                    self._escaneados[num] = (pos, gen_obj)
                    if conservar:
                        self.xref.setdefault(num, ('off', pos, gen_obj))
                    else:
                        self.xref[num] = ('off', pos, gen_obj)
                    if isinstance(val, StreamPDF):
                        rangos_stream.append((pos, max(fin, pos + 1)))
            except Exception:
                fin = None
            if fin is None or fin <= pos:
                i = pos + max(1, m.end() - m.start())
            else:
                i = fin
        # trailers clasicos: solo fuera de streams (busqueda secuencial).
        # El último trailer del fichero es la revisión más reciente y sus
        # claves (Root/Encrypt/Info/ID/Size) mandan sobre las anteriores.
        self._trailer_por_escaneo = {}
        for m in re.finditer(rb'trailer\s*<<', d):
            tr_pos = m.start()
            # descarta si cae dentro de un stream de los objetos escaneados
            if any(a <= tr_pos < b_ for a, b_ in rangos_stream):
                continue
            try:
                tr = LexerPDF(d, m.end() - 2).leer_valor()
            except Exception:
                tr = None
            if isinstance(tr, dict):
                for k, v in tr.items():
                    if k in ('Root', 'Encrypt', 'Info', 'ID', 'Size'):
                        self._trailer_por_escaneo[k] = v
                        self.trailer[k] = v
                    elif k not in self.trailer:
                        self.trailer[k] = v
        # diccionarios de xref streams que hagan de trailer (en orden de
        # offset para que el último encontrado sea el más reciente)
        for num, (off, gen) in sorted(self._escaneados.items(),
                                      key=lambda kv: kv[1][0]):
            try:
                res = self._parsear_objeto_en(off, num_esperado=num,
                                              permitir_sin_xref=True)
            except Exception:
                res = None
            if res is None:
                continue
            _, _, val, _ = res
            if isinstance(val, StreamPDF) and val.dic.get('Type') == 'XRef':
                for k, v in val.dic.items():
                    if k in ('Root', 'Encrypt', 'Info', 'ID', 'Size'):
                        self.trailer[k] = v

    def _buscar_catalogo(self):
        # buscar /Type /Catalog en objetos ya cargados o rastreando
        for num, val in list(self.objetos.items()):
            dic = val.dic if isinstance(val, StreamPDF) else val
            if isinstance(dic, dict) and dic.get('Type') == 'Catalog':
                self.trailer.setdefault('Root', ReferenciaPDF(num))
                return
        if not self._fallback:
            self._scan_fallback(conservar=True)
        # catálogo directo en el trailer (raro pero válido)
        root = self.trailer.get('Root')
        if isinstance(root, dict):
            return
        for num, (off, _gen) in sorted(self._escaneados.items(),
                                       key=lambda kv: kv[1][0]):
            try:
                res = self._parsear_objeto_en(off, num_esperado=num,
                                              permitir_sin_xref=True)
            except Exception:
                res = None
            if res is None:
                continue
            val = res[2]
            dic = val.dic if isinstance(val, StreamPDF) else val
            if isinstance(dic, dict) and dic.get('Type') == 'Catalog':
                self.trailer.setdefault('Root', ReferenciaPDF(num))
                return

    # -- cifrado ------------------------------------------------------------
    def _recoger_cifrado(self):
        tr = self.trailer
        if 'Encrypt' in tr:
            self.cifrado = True
            self.encrypt = tr.get('Encrypt')
            self.motivo_cifrado = 'trailer con /Encrypt'
        # una xref stream puede llevar /Encrypt aunque el trailer no
        if not self.cifrado:
            for num, val in self.objetos.items():
                if isinstance(val, StreamPDF) and 'Encrypt' in val.dic:
                    self.cifrado = True
                    self.encrypt = val.dic.get('Encrypt')
                    self.motivo_cifrado = 'xref stream con /Encrypt'
                    break

    def _activar_cifrado(self):
        """Intenta descifrar el PDF con `_contrasena_pdf` (auto/error)."""
        try:
            import cifrado as _cifmod
        except Exception as exc:  # pragma: no cover
            self.motivo_cifrado = 'módulo cifrado no disponible: %s' % exc
            return
        enc_original = self.trailer.get('Encrypt')
        enc_num = None
        raw_enc = None
        try:
            if isinstance(enc_original, ReferenciaPDF):
                enc_num = enc_original.num
                self._encrypt_obj_num = enc_num
                raw_enc = self._obtener_objeto(enc_num)
            else:
                raw_enc = enc_original
            enc = self.resolver(raw_enc)
            if isinstance(enc, StreamPDF):
                enc = enc.dic
        except Exception as exc:
            self.motivo_cifrado = 'cifrado no soportado: /Encrypt ilegible (%s)' % exc
            return
        if not isinstance(enc, dict) or not enc:
            self.motivo_cifrado = 'cifrado no soportado: /Encrypt no es un diccionario'
            return
        id0 = b''
        try:
            ids = self.resolver(self.trailer.get('ID'))
            if isinstance(ids, list) and ids:
                v0 = self.resolver(ids[0])
                if isinstance(v0, (bytes, bytearray)):
                    id0 = bytes(v0)
                elif isinstance(v0, str):
                    id0 = v0.encode('latin-1', 'replace')
        except Exception:
            id0 = b''
        try:
            cif = _cifmod.CifradoEstandar(enc, id0=id0)
        except _cifmod.CifradoNoSoportado as exc:
            self.cifrado_soportado = False
            self.motivo_cifrado = 'cifrado no soportado: %s' % exc
            return
        except Exception as exc:
            self.cifrado_soportado = False
            self.motivo_cifrado = 'cifrado no soportado: %s' % exc
            return
        self.cifrado_soportado = True
        self._cif_estatico = cif
        self._encrypt_dict_estatico = enc
        self._id0_estatico = id0
        tipo = cif.autenticar(self._contrasena_pdf)
        if tipo is None:
            self.descifrado = False
            self.motivo_cifrado = 'contraseña incorrecta'
            return
        self._cifrado_obj = cif
        self.descifrado = True
        self.cifrado_info = cif.resumen()
        self.permisos = cif.permisos_dict()
        self.tipo_contrasena = tipo
        self.motivo_cifrado = None
        # Los objetos cargados antes de activar el cifrado pueden tener
        # cadenas sin descifrar; se recargan perezosamente (el diccionario
        # /Encrypt se conserva tal cual, sin descifrar).
        self.objetos = {}
        if enc_num is not None and raw_enc is not None:
            self.objetos[enc_num] = raw_enc
        self._objstm_cargados = set()
        self._cargando = set()
        self._resolviendo_length = set()
        self._paginas = None

    def _descifrar_valor(self, val, num, gen, prof=0):
        """Descifra recursivamente las cadenas (bytes) de un objeto."""
        if self._cifrado_obj is None or not self.descifrado or prof > 64:
            return val
        if isinstance(val, (bytes, bytearray)):
            try:
                return self._cifrado_obj.descifrar_cadena(bytes(val), num, gen)
            except Exception:
                return val
        if isinstance(val, list):
            return [self._descifrar_valor(x, num, gen, prof + 1) for x in val]
        if isinstance(val, dict):
            return {k: self._descifrar_valor(v, num, gen, prof + 1)
                    for k, v in val.items()}
        return val

    def _descifrar_stream_crudo(self, obj):
        """Bytes crudos de un stream descifrados (sin aplicar filtros)."""
        crudo = obj.datos
        if self._cifrado_obj is None or not self.descifrado:
            return crudo
        dic = obj.dic if isinstance(obj.dic, dict) else {}
        tipo = dic.get('Type')
        try:
            tipo = self.resolver(tipo)
        except Exception:
            pass
        tipo_s = str(tipo).lstrip('/') if tipo is not None else ''
        if tipo_s == 'XRef':
            return crudo  # los xref streams no van cifrados
        try:
            return self._cifrado_obj.descifrar_stream(
                crudo, obj.obj_num if obj.obj_num is not None else 0,
                obj.obj_gen or 0, es_metadata=(tipo_s == 'Metadata'))
        except Exception as exc:
            self.errores.append('cifrado stream: %s' % exc)
            obj.error = 'cifrado: %s' % exc
            return b''

    def resumen_cifrado(self):
        """Estado de cifrado del documento (para CLI/web/pruebas)."""
        return {
            'cifrado': bool(self.cifrado),
            'descifrado': bool(self.descifrado),
            'soportado': bool(self.cifrado_soportado),
            'motivo': self.motivo_cifrado,
            'tipo_contrasena': self.tipo_contrasena,
            'permisos': self.permisos,
            'info': self.cifrado_info,
        }

    def exigir_descifrado(self):
        if self.cifrado and not self.descifrado:
            raise ErrorPDFCifrado(self.motivo_cifrado or 'PDF cifrado')
        return True

    # -- arbitraje BF en runtime (cifrado_bf.CifradoRuntimeBF) --------------
    def cifrado_estatico(self):
        """Devuelve el CifradoEstandar estático (/Encrypt y /ID) sin auth.

        Sirve para emitir el runtime BF aunque la contraseña no se conozca en
        Python (el BF autentica en tiempo de ejecución).  None si no hay
        cifrado /Standard soportado o el diccionario no es legible.
        """
        if self._cif_estatico is not None:
            return self._cif_estatico
        if not self.cifrado:
            return None
        try:
            import cifrado as _cifmod
            raw = self.encrypt
            if isinstance(raw, ReferenciaPDF):
                raw = self._obtener_objeto(raw.num)
            enc = self.resolver(raw)
            if isinstance(enc, StreamPDF):
                enc = enc.dic
            if not isinstance(enc, dict) or not enc:
                return None
            id0 = b''
            try:
                ids = self.resolver(self.trailer.get('ID'))
                if isinstance(ids, list) and ids:
                    v0 = self.resolver(ids[0])
                    if isinstance(v0, (bytes, bytearray)):
                        id0 = bytes(v0)
                    elif isinstance(v0, str):
                        id0 = v0.encode('latin-1', 'replace')
            except Exception:
                id0 = b''
            cif = _cifmod.CifradoEstandar(enc, id0=id0)
            self._cif_estatico = cif
            self._encrypt_dict_estatico = enc
            self._id0_estatico = id0
            return cif
        except Exception:
            return None

    def plan_cifrado_bf(self, work=None):
        """Crea (o reutiliza) el CifradoRuntimeBF de este documento.

        ``work`` es la base de la zona lineal libre (por defecto
        ``cifrado_bf.CIFRADO_BF_BASE`` = 20 000; ocupa ~86 100 celdas con el
        buffer de 60 000, ~89 200 con AES-128).  Lanza NotImplementedError
        si la revisión/método no tiene emisor BF (R5/R6: usar la ruta
        Python).
        """
        import cifrado_bf as _cb
        cif = self.cifrado_estatico()
        if cif is None:
            return None
        w = _cb.CIFRADO_BF_BASE if work is None else int(work)
        if (self._runtime_cifrado_bf is None or
                self._runtime_cifrado_bf_work != w):
            self._runtime_cifrado_bf = _cb.CifradoRuntimeBF(cif, work=w)
            self._runtime_cifrado_bf_work = w
        return self._runtime_cifrado_bf

    def soporta_cifrado_bf(self):
        try:
            return self.plan_cifrado_bf() is not None
        except NotImplementedError:
            return False

    def emitir_inicializacion_cifrado_bf(self, b, work=None):
        """Emite /O,/U,/P,/ID y celdas de apoyo en la cinta (BF)."""
        return self.plan_cifrado_bf(work).emitir_inicializacion_bf(b)

    def emitir_autenticar_usuario_bf(self, b, **kw):
        return self.plan_cifrado_bf(kw.pop('work', None)
                                    ).emitir_autenticar_usuario_bf(b, **kw)

    def emitir_autenticar_propietario_bf(self, b, **kw):
        return self.plan_cifrado_bf(kw.pop('work', None)
                                    ).emitir_autenticar_propietario_bf(b, **kw)

    def emitir_descifrado_bf(self, b, *, tipo='stream', num, gen, src,
                             src_len, dst, out_len, es_metadata=False,
                             runtime=None, clave=None, tabla=True, work=None):
        """Hook BF de descifrado por objeto (cadena/stream/objstm/xref).

        - ``tipo='cadena'``: cadena literal/hex de un objeto (num/gen del
          objeto que la contiene; el llamador excluye /Encrypt);
        - ``tipo='stream'``: bytes crudos de un stream antes de sus filtros;
        - ``tipo='objstm'``: el stream /ObjStm completo antes de Flate (los
          objetos internos ya no se descifran);
        - ``tipo='xref'``: xref stream sin cifrar (copia identidad).
        En R2..R4 RC4/AES-128 deriva la clave por objeto con algoritmo 1 y
        aplica RC4 o AES-128-CBC/PKCS#7; AES-256/R5/R6 lanzan
        NotImplementedError (SHA-2 pendiente en BF).
        """
        rt = runtime if runtime is not None else self.plan_cifrado_bf(work)
        return rt.emitir_descifrar_objeto_bf(
            b, tipo=tipo, num=num, gen=gen, src=src, src_len=src_len,
            dst=dst, out_len=out_len, es_metadata=es_metadata, clave=clave,
            tabla=tabla)

    def emitir_descifrado_cadena_bf(self, b, **kw):
        kw['tipo'] = 'cadena'
        return self.emitir_descifrado_bf(b, **kw)

    def emitir_descifrado_stream_bf(self, b, **kw):
        kw['tipo'] = 'stream'
        return self.emitir_descifrado_bf(b, **kw)

    def emitir_descifrado_objstm_bf(self, b, **kw):
        kw['tipo'] = 'objstm'
        return self.emitir_descifrado_bf(b, **kw)

    def emitir_descifrado_xref_bf(self, b, **kw):
        kw['tipo'] = 'xref'
        return self.emitir_descifrado_bf(b, **kw)

    def _asegurar_raiz(self):
        if 'Root' in self.trailer:
            return
        self._buscar_catalogo()

    # -- resolución de referencias -----------------------------------------
    def resolver(self, obj, _vistos=None):
        if not isinstance(obj, ReferenciaPDF):
            return obj
        vistos = set() if _vistos is None else _vistos
        actual = obj
        while isinstance(actual, ReferenciaPDF):
            if actual.num in vistos:
                return None
            vistos.add(actual.num)
            actual = self._obtener_objeto(actual.num)
        return actual

    def diccionario(self, obj):
        obj = self.resolver(obj)
        if isinstance(obj, StreamPDF):
            return obj.dic
        return obj if isinstance(obj, dict) else {}

    def _resolver_profundo(self, obj, prof=0):
        if prof > 32:
            return obj
        if isinstance(obj, ReferenciaPDF):
            return self._resolver_profundo(self.resolver(obj), prof + 1)
        if isinstance(obj, list):
            return [self._resolver_profundo(x, prof + 1) for x in obj]
        if isinstance(obj, dict):
            return {k: self._resolver_profundo(v, prof + 1)
                    for k, v in obj.items()}
        return obj

    def datos_stream(self, obj, max_salida=None, max_entrada=None):
        """Bytes ya descomprimidos; cadena de filtros y predictores completos.

        Devuelve b'' de forma limpia si el PDF está cifrado y no se ha
        podido descifrar, el filtro no se soporta (p. ej. DCT/JPX/CCITT en
        imágenes) o los datos son inválidos; el motivo queda en
        `stream.error`/`self.errores`.
        """
        obj = self.resolver(obj)
        if isinstance(obj, bytes):
            return obj
        if isinstance(obj, dict):
            if '_datos' in obj:
                return bytes(obj['_datos'])
            if '_stream' in obj:
                return bytes(obj['_stream'])
            return b''
        if not isinstance(obj, StreamPDF):
            return b''
        if obj.decodificado is not None:
            return obj.decodificado
        if self.cifrado and not self.descifrado:
            obj.error = 'cifrado'
            return b''
        dic = obj.dic
        crudo = self._descifrar_stream_crudo(obj)
        if obj.error and obj.error.startswith('cifrado'):
            obj.decodificado = b''
            return b''
        filtros_lista = self.resolver(dic.get('Filter'))
        if isinstance(filtros_lista, ReferenciaPDF):
            filtros_lista = self.resolver(filtros_lista)
        if filtros_lista is None:
            filtros_lista = []
        elif isinstance(filtros_lista, (str, bytes)):
            filtros_lista = [filtros_lista]
        elif isinstance(filtros_lista, list):
            filtros_lista = [self.resolver(f) for f in filtros_lista]
        else:
            filtros_lista = [filtros_lista]
        filtros_limpios = []
        for f in filtros_lista:
            f = self.resolver(f) if isinstance(f, ReferenciaPDF) else f
            if f is None:
                continue
            if isinstance(f, str):
                f = f[1:] if f.startswith('/') else f
            filtros_limpios.append(f)
        parms = dic.get('DecodeParms')
        parms = self.resolver(parms)
        if isinstance(parms, list):
            parms = [self.resolver(p) for p in parms]
        parms = self._resolver_profundo(parms)
        # Caché persistente de streams descomprimidos (clave compacta por
        # objeto + offset + longitud + filtros).  Se consulta también cuando
        # no hay filtros porque un documento puede reparsearse entre páginas.
        try:
            _filtros_cad = b'|'.join(
                (f.encode('latin-1', 'ignore') if isinstance(f, str)
                 else bytes(f)) for f in filtros_limpios)
        except Exception:
            _filtros_cad = b'?'
        _id_obj = obj.obj_num if obj.obj_num is not None else (
            obj.offset_datos if obj.offset_datos is not None else id(obj))
        _clave_flujo = _cp.CacheFlujos.clave(
            _id_obj, obj.offset_datos or 0, len(obj.datos), _filtros_cad,
            getattr(self, '_doc_id', 0))
        _en_cache = self.cache_flujos.buscar(_clave_flujo)
        if _en_cache is not None:
            obj.decodificado = _en_cache
            return _en_cache
        if not filtros_limpios:
            obj.decodificado = crudo
            self.cache_flujos.guardar(_clave_flujo, crudo,
                                      peso=len(crudo))
            return obj.decodificado
        try:
            res = filtros.decodificar_cadena(crudo, filtros_limpios, parms,
                                             max_salida=max_salida,
                                             max_entrada=max_entrada)
            obj.decodificado = res
            self.cache_flujos.guardar(_clave_flujo, res,
                                      peso=len(res) if res is not None else 0)
            return res
        except Exception as exc:
            nombres = []
            for f in filtros_limpios:
                if isinstance(f, bytes):
                    f = f.decode('latin-1')
                if isinstance(f, str) and f.startswith('/'):
                    f = f[1:]
                nombres.append(f)
            if any(f in ('DCTDecode', 'DCT', 'CCITTFaxDecode', 'CCF')
                   for f in nombres):
                try:
                    import imagen_stream as _ims
                    res = _ims.decodificar_datos(crudo, nombres, parms)
                    obj.decodificado = res
                    return res
                except Exception:
                    pass
            obj.error = str(exc)
            self.errores.append('stream: %s' % exc)
            obj.decodificado = b''
            return b''


    def resolver_profundo(self, obj, _vistos=None):
        """Resuelve referencias dentro de listas y diccionarios (Filter/DP)."""
        if _vistos is None:
            _vistos = set()
        if isinstance(obj, ReferenciaPDF):
            if obj.num in _vistos:
                return obj
            _vistos = _vistos | {obj.num}
            rv = self._obtener_objeto(obj.num)
            return self.resolver_profundo(rv, _vistos)
        if isinstance(obj, list):
            return [self.resolver_profundo(x, _vistos) for x in obj]
        if isinstance(obj, dict):
            return {k: self.resolver_profundo(v, _vistos)
                    for k, v in obj.items()}
        return obj

    def datos_imagen(self, obj, *, width=None, height=None):
        """Muestras de un stream de imagen tras sus filtros (incluye CCITT)."""
        obj = self.resolver(obj)
        if isinstance(obj, dict) and '_datos' in obj and 'datos' not in obj:
            return bytes(obj['_datos'])
        if not isinstance(obj, StreamPDF):
            return self.datos_stream(obj)
        if self.cifrado and not self.descifrado:
            return b''
        crudo = self._descifrar_stream_crudo(obj)
        if obj.error and obj.error.startswith('cifrado'):
            return b''
        filtros = self.resolver(obj.dic.get('Filter'))
        if filtros is None:
            filtros = []
        elif isinstance(filtros, (str, bytes)):
            filtros = [filtros]
        elif isinstance(filtros, ReferenciaPDF):
            filtros = self.resolver(filtros) or []
            if isinstance(filtros, (str, bytes)):
                filtros = [filtros]
        parms = self.resolver(obj.dic.get('DecodeParms'))
        if parms is None:
            parms = [None] * len(filtros)
        elif isinstance(parms, dict):
            parms = [parms]
        elif isinstance(parms, ReferenciaPDF):
            parms = self.resolver(parms) or []
            if isinstance(parms, dict):
                parms = [parms]
        elif not isinstance(parms, list):
            parms = [None] * len(filtros)
        for i, filtro in enumerate(filtros):
            filtro = self.resolver(filtro)
            par = parms[i] if i < len(parms) else None
            par = self.resolver(par)
            if isinstance(filtro, bytes):
                filtro = filtro.decode('latin-1')
            if isinstance(filtro, str) and filtro.startswith('/'):
                filtro = filtro[1:]
            if filtro in ('FlateDecode', 'Fl'):
                try:
                    if par and (int(par.get('Predictor', 1) or 1) not in (0, 1)):
                        import filtros as _flt
                        crudo = _flt.decodificar_filtro(crudo, 'FlateDecode', par)
                    else:
                        import zlib as _zlib
                        try:
                            crudo = _zlib.decompress(crudo)
                        except _zlib.error:
                            crudo = _zlib.decompress(crudo, -15)
                except Exception:
                    return b''
            elif filtro in ('ASCIIHexDecode', 'AHx'):
                try:
                    import filtros as _flt
                    crudo = _flt.decodificar_asciihex(crudo)
                except Exception:
                    return b''
            elif filtro in ('ASCII85Decode', 'A85'):
                try:
                    import filtros as _flt
                    crudo = _flt.decodificar_ascii85(crudo)
                except Exception:
                    return b''
            elif filtro in ('RunLengthDecode', 'RL'):
                try:
                    import filtros as _flt
                    crudo = _flt.decodificar_runlength(crudo)
                except Exception:
                    return b''
            elif filtro in ('LZWDecode', 'LZW'):
                try:
                    import filtros as _flt
                    crudo = _flt.decodificar_filtro(crudo, 'LZWDecode', par)
                except Exception:
                    return b''
            elif filtro in ('CCITTFaxDecode', 'CCF'):
                from imagen_stream import parametros_ccitt
                import ccitt
                if isinstance(par, dict):
                    d = {k: self.resolver(v) for k, v in par.items()}
                else:
                    d = par
                p = parametros_ccitt(d, width=width, height=height)
                try:
                    crudo = ccitt.decodificar(crudo, **p).datos
                except ccitt.CCITTError:
                    return b''
            else:
                return b''
        return crudo

    def datos_sombreado(self, obj):
        """Bytes descomprimidos de un stream de sombreado/malla (alias)."""
        return self.datos_stream(obj)

    # -- árbol de páginas ---------------------------------------------------
    def _raiz_paginas(self):
        raiz = self.resolver(self.trailer.get('Root'))
        cat = self.diccionario(raiz)
        if not isinstance(cat, dict):
            return None
        ref = cat.get('Pages')
        if isinstance(ref, ReferenciaPDF):
            return ref
        if isinstance(ref, dict):
            return ref
        return None

    def _tipo_nodo(self, nodo):
        if not isinstance(nodo, dict):
            return None
        tipo = self.resolver(nodo.get('Type'))
        if isinstance(tipo, str):
            t = tipo.lstrip('/')
            if t in ('Page', 'Pages'):
                return t
        if 'Kids' in nodo:
            return 'Pages'
        if 'Contents' in nodo or 'MediaBox' in nodo:
            return 'Page'
        return None

    def _contar_nodo(self, nodo, tipo):
        if tipo == 'Page':
            return 1
        c = self.resolver(nodo.get('Count'))
        if isinstance(c, bool) or not isinstance(c, (int, float)):
            return None
        c = int(c)
        return c if c >= 0 else None

    def _raw_objeto_rapido(self, num):
        """Bytes crudos del objeto `num` (ObjStm o directo) o None."""
        ent = self.xref.get(int(num))
        if ent is None:
            return None
        if ent[0] == 'objstm':
            _, stm_num, idx = ent
            cache = self._cargar_objstm(stm_num)
            if cache is None:
                return None
            datos, first, pares = cache
            pos = None
            fin = None
            if (isinstance(idx, int) and 0 <= idx < len(pares)
                    and pares[idx][0] == int(num)):
                pos = first + pares[idx][1]
                if idx + 1 < len(pares):
                    fin = first + pares[idx + 1][1]
                else:
                    fin = len(datos)
            else:
                for j, (onum, off) in enumerate(pares):
                    if onum == int(num):
                        pos = first + off
                        fin = (first + pares[j + 1][1]
                               if j + 1 < len(pares) else len(datos))
                        break
            if pos is None or pos < 0 or fin is None or fin > len(datos):
                return None
            return datos[pos:fin]
        if ent[0] == 'off':
            off = ent[1]
            if off < 0 or off >= len(self.datos):
                return None
            fin = self.datos.find(b'endobj', off)
            if fin < 0 or fin - off > 65536:
                return None
            return self.datos[off:fin]
        return None

    def _nodo_rapido(self, raw):
        """(tipo, count, kids_refs) de un nodo simple, o None si es raro."""
        if raw is None:
            return None
        if _RE_TIPO_PAGE.search(raw):
            return ('Page', 1, None)
        if _RE_TIPO_PAGES.search(raw):
            m = _RE_COUNT.search(raw)
            if not m:
                return None
            count = int(m.group(1))
            mk = _RE_KIDS.search(raw)
            if not mk:
                return ('Pages', count, None)
            kids = [int(x) for x in _RE_REF.findall(mk.group(1))]
            return ('Pages', count, kids)
        return None

    def _pagina_por_count(self, pagina=1):
        """Devuelve (dic_pagina, herencia) de la pagina `pagina` (1..N).

        Descenso iterativo por /Count (sin recursión ni lista completa).  En
        un árbol degenerado de 1 M de niveles solo baja por la rama pedida;
        guarda puntos de control cada 2048 niveles para que las páginas
        siguientes reutilicen el camino ya recorrido.
        """
        try:
            pagina = int(pagina)
        except (TypeError, ValueError):
            return None
        if pagina < 1:
            return None
        if pagina in self._pagina_cache_py:
            return self._pagina_cache_py[pagina]
        if len(self.xref) <= 100_000:
            pags = self.paginas()
            if 1 <= pagina <= len(pags):
                return pags[pagina - 1]
            return None
        ref = self._raiz_paginas()
        if ref is None:
            return None
        objetivo = pagina
        inicio = 1
        heredero = {}
        # punto de control mas profundo que contenga la pagina pedida
        mejor = None
        for cp in self._checkpoints_pagina:
            if cp[0] <= pagina <= cp[1]:
                if mejor is None or cp[0] > mejor[0]:
                    mejor = cp
        if mejor is not None:
            inicio, _fin, ref, heredero_cp = mejor
            heredero = dict(heredero_cp)
            objetivo = pagina - inicio + 1
        vistos = set()
        pasos = 0
        limite = int(getattr(_tarjetas_lim, 'LIMITE_ARBOL_PASOS', 1_000_000))
        if limite < 1_000_000:
            limite = 1_000_000
        # Camino rapido para arboles enormes: se leen los bytes del nodo y
        # solo se construye el diccionario completo cuando tiene alguna
        # propiedad heredable o es la pagina final.
        while pasos < limite:
            pasos += 1
            raw = None
            nodo = None
            info = None
            if isinstance(ref, ReferenciaPDF):
                if ref.num in vistos:
                    return None
                vistos.add(ref.num)
                raw = self._raw_objeto_rapido(ref.num)
                info = self._nodo_rapido(raw)
                if raw is not None and any(k in raw for k in _RE_HEREDADAS):
                    try:
                        nodo = LexerPDF(raw, 0).leer_valor()
                    except Exception:
                        nodo = None
                    if not isinstance(nodo, dict):
                        nodo = self._obtener_objeto(ref.num, guardar=False)
                    if isinstance(nodo, dict):
                        info = None
            else:
                nodo = ref
            if info is None and nodo is None:
                if isinstance(ref, ReferenciaPDF):
                    nodo = self._obtener_objeto(ref.num, guardar=False)
                else:
                    nodo = ref
                if not isinstance(nodo, dict):
                    return None
                tipo = self._tipo_nodo(nodo)
                if tipo == 'Page':
                    cnt_nodo = 1
                    kids = None
                elif tipo == 'Pages':
                    cnt_nodo = self._contar_nodo(nodo, tipo)
                    kids = self.resolver(nodo.get('Kids'))
                else:
                    return None
            else:
                if nodo is not None and isinstance(nodo, dict):
                    for clave in _HEREDADAS:
                        if clave in nodo:
                            heredero[clave] = nodo[clave]
                    tipo = self._tipo_nodo(nodo)
                    if tipo == 'Page':
                        if objetivo == 1:
                            res = (nodo, heredero)
                            self._pagina_cache_py[pagina] = res
                            return res
                        return None
                    if tipo != 'Pages':
                        return None
                    cnt_nodo = self._contar_nodo(nodo, tipo)
                    kids = self.resolver(nodo.get('Kids'))
                    info = ('Pages', cnt_nodo, None)
                else:
                    tipo, cnt_nodo, kids = info
                    if tipo == 'Page':
                        # pagina final: diccionario completo
                        try:
                            nodo = LexerPDF(raw, 0).leer_valor()
                        except Exception:
                            nodo = self._obtener_objeto(ref.num, guardar=False)
                        if not isinstance(nodo, dict):
                            return None
                        for clave in _HEREDADAS:
                            if clave in nodo:
                                heredero[clave] = nodo[clave]
                        if objetivo == 1:
                            res = (nodo, heredero)
                            self._pagina_cache_py[pagina] = res
                            return res
                        return None
                    if tipo != 'Pages':
                        return None
                    if kids is None:
                        try:
                            nodo = LexerPDF(raw, 0).leer_valor()
                        except Exception:
                            nodo = None
                        if isinstance(nodo, dict):
                            kids = self.resolver(nodo.get('Kids'))
                            for clave in _HEREDADAS:
                                if clave in nodo:
                                    heredero[clave] = nodo[clave]
                    info = ('Pages', cnt_nodo, kids)
            if tipo == 'Page':
                # cubierto arriba; por seguridad
                if objetivo == 1 and isinstance(nodo, dict):
                    res = (nodo, heredero)
                    self._pagina_cache_py[pagina] = res
                    return res
                return None
            if tipo != 'Pages':
                return None
            if (pasos & 2047) == 0 and isinstance(ref, ReferenciaPDF):
                if cnt_nodo is not None and cnt_nodo > 0:
                    self._checkpoints_pagina.append(
                        (inicio, inicio + cnt_nodo - 1,
                         ReferenciaPDF(ref.num, getattr(ref, 'gen', 0)),
                         dict(heredero)))
            if not isinstance(kids, list):
                return None
            elegido = None
            suma_hijos = 0
            # Se recorren todos los hijos para validar /Count: si no coincide
            # con la suma real de los hijos, se devuelve None y `pagina()`
            # cae al recorrido completo (que ignora /Count).
            for kid in kids:
                if isinstance(kid, (ReferenciaPDF, int)):
                    knum = kid.num if isinstance(kid, ReferenciaPDF) else kid
                    kraw = self._raw_objeto_rapido(knum)
                    kinfo = self._nodo_rapido(kraw)
                    if kinfo is None:
                        knodo = self._obtener_objeto(knum, guardar=False)
                        if not isinstance(knodo, dict):
                            return None
                        ktipo = self._tipo_nodo(knodo)
                        if ktipo is None:
                            return None
                        kcnt = self._contar_nodo(knodo, ktipo)
                    else:
                        ktipo, kcnt, _ = kinfo
                    if kcnt is None or kcnt < 0:
                        return None
                    suma_hijos += kcnt
                    if elegido is None:
                        if objetivo > kcnt:
                            objetivo -= kcnt
                            inicio += kcnt
                        else:
                            elegido = (kid if isinstance(kid, ReferenciaPDF)
                                       else ReferenciaPDF(knum, 0))
                else:
                    knodo = kid
                    if not isinstance(knodo, dict):
                        return None
                    ktipo = self._tipo_nodo(knodo)
                    if ktipo is None:
                        return None
                    kcnt = self._contar_nodo(knodo, ktipo)
                    if kcnt is None or kcnt < 0:
                        return None
                    suma_hijos += kcnt
                    if elegido is None:
                        if objetivo > kcnt:
                            objetivo -= kcnt
                            inicio += kcnt
                        else:
                            elegido = kid
            if cnt_nodo is not None and suma_hijos != cnt_nodo:
                return None
            if elegido is None:
                return None
            ref = elegido
        return None

    def pagina(self, pagina=1):
        """Devuelve (dic_pagina, herencia) de la pagina `pagina` (1..N).

        Para documentos pequeños/medianos se recorre el árbol completo
        (`paginas()`), que ignora /Count y por tanto tolera /Count
        incorrecto, nodos compartidos y ciclos.  Para árboles enormes se usa
        el descenso rápido por /Count con validación de la suma de hijos; si
        detecta incoherencias cae igualmente al recorrido completo.
        """
        try:
            pagina = int(pagina)
        except (TypeError, ValueError):
            return None
        if pagina < 1:
            return None
        if pagina in self._pagina_cache_py:
            return self._pagina_cache_py[pagina]
        if len(self.xref) <= 100_000:
            pags = self.paginas()
            if 1 <= pagina <= len(pags):
                return pags[pagina - 1]
            return None
        res = self._pagina_por_count(pagina)
        if res is not None:
            return res
        pags = self.paginas()
        if 1 <= pagina <= len(pags):
            res = pags[pagina - 1]
            self._pagina_cache_py[pagina] = res
            return res
        return None

    def paginas(self):
        """Lista de (dic_pagina, herencia) en orden; hereda cajas y recursos."""
        if self._paginas is not None:
            return self._paginas
        _en_cache = self.cache_paginas.arbol(self._doc_id)
        if _en_cache is not None:
            self._paginas = _en_cache
            return _en_cache
        raiz = self._raiz_paginas()
        if raiz is None:
            self._paginas = []
            return self._paginas
        paginas = []
        vistos = set()
        limite_pag = int(getattr(_tarjetas_lim, 'LIMITE_PAGINAS_PY',
                                 1_000_000))
        if limite_pag < 2_000_000:
            limite_pag = 2_000_000
        pila = [(raiz, {}, 0)]
        while pila:
            ref, heredero, prof = pila.pop()
            if prof > limite_pag or len(paginas) >= limite_pag:
                break
            if isinstance(ref, ReferenciaPDF):
                if ref.num in vistos:
                    continue
                vistos.add(ref.num)
                nodo = self._obtener_objeto(ref.num)
            else:
                nodo = ref
            if not isinstance(nodo, dict):
                continue
            heredero = dict(heredero)
            for clave in _HEREDADAS:
                if clave in nodo:
                    heredero[clave] = nodo[clave]
            tipo = self._tipo_nodo(nodo)
            if tipo == 'Page':
                paginas.append((nodo, heredero))
            elif tipo == 'Pages':
                kids = self.resolver(nodo.get('Kids')) or []
                if isinstance(kids, list):
                    for k in reversed(kids):
                        pila.append((k, heredero, prof + 1))
        self._paginas = paginas
        self.cache_paginas.guardar_arbol(self._doc_id, paginas)
        if paginas:
            self.cache_paginas.campo(self._doc_id, 0, 'num_paginas',
                                     len(paginas))
        return paginas

    def num_paginas(self):
        if len(self.xref) <= 100_000:
            return len(self.paginas())
        ref = self._raiz_paginas()
        if ref is not None:
            nodo = (self._obtener_objeto(ref.num)
                    if isinstance(ref, ReferenciaPDF) else ref)
            tipo = self._tipo_nodo(nodo)
            if tipo is not None:
                c = self._contar_nodo(nodo, tipo)
                if c is not None:
                    if c <= 10_000:
                        return len(self.paginas())
                    return c
        return len(self.paginas())

    def recursos_pagina(self, pagina=1):
        _cache = self.cache_paginas.campo(self._doc_id, pagina, 'recursos')
        if _cache is not None:
            return _cache
        par = self.pagina(pagina)
        if par is None:
            return {}
        nodo, heredero = par
        _rec = self.diccionario(heredero.get('Resources'))
        if not _rec:
            _rec = self.diccionario(nodo.get('Resources'))
        self.cache_paginas.campo(self._doc_id, pagina, 'recursos', _rec)
        return _rec

    def recurso(self, recursos, tipo, nombre):
        recursos = self.diccionario(recursos)
        sub = self.diccionario(recursos.get(tipo))
        obj = sub.get(nombre)
        if obj is None:
            for k, v in sub.items():
                if str(k) == str(nombre):
                    obj = v
                    break
        res = self.resolver(obj)
        if isinstance(res, StreamPDF):
            return res
        return res

    # -- extraccion runtime de recursos (ExtGState/ColorSpace/Pattern) ----
    def _resuelto(self, obj, _prof=0):
        """Resuelve ReferenciaPDF encadenadas sin tocar listas/dicts."""
        vistos = set()
        while isinstance(obj, ReferenciaPDF):
            if _prof > 32 or id(obj) in vistos:
                return None
            vistos.add(id(obj))
            obj = self.resolver(obj)
            _prof += 1
        return obj

    def _lista_resuelta(self, obj):
        obj = self._resuelto(obj)
        if isinstance(obj, (list, tuple)):
            return [self._resuelto(v) for v in obj]
        return obj

    def _dic_resuelto(self, obj):
        obj = self._resuelto(obj)
        if isinstance(obj, StreamPDF):
            return obj.dic
        return obj if isinstance(obj, dict) else {}

    def _resolver_valores(self, v, prof=0):
        """Resuelve referencias dentro de listas/dicts (parametros Cal/Lab)."""
        if prof > 8:
            return None
        v = self._resuelto(v)
        if isinstance(v, dict):
            return {str(self._resuelto(k)).lstrip('/'):
                    self._resolver_valores(val, prof + 1)
                    for k, val in v.items()}
        if isinstance(v, list):
            return [self._resolver_valores(x, prof + 1) for x in v]
        if isinstance(v, tuple):
            return [self._resolver_valores(x, prof + 1) for x in v]
        return v

    def _datos_stream_acotado(self, obj, max_bytes):
        """Bytes descomprimidos de un stream si no superan `max_bytes`.

        Comprueba primero /Length declarado para no descomprimir bombas
        enormes; cualquier error, objeto no-stream o exceso devuelve None
        (degradacion limpia del perfil ICC).
        """
        obj = self._resuelto(obj)
        if isinstance(obj, (bytes, bytearray)):
            return bytes(obj) if len(obj) <= max_bytes else None
        if isinstance(obj, str):
            b = obj.encode('latin-1', 'replace')
            return b if len(b) <= max_bytes else None
        if not isinstance(obj, StreamPDF):
            return None
        try:
            largo = self._resuelto(obj.dic.get('Length'))
            if isinstance(largo, (int, float)) and not isinstance(largo, bool):
                if largo > max_bytes or largo < 0:
                    return None
            datos = self.datos_stream(obj)
        except Exception:
            return None
        if not isinstance(datos, (bytes, bytearray)) or len(datos) > max_bytes:
            return None
        return bytes(datos)

    def _id_cache_recurso(self, recursos, pagina=1):
        if recursos is None:
            recursos = self.recursos_pagina(pagina)
        res = self._resuelto(recursos)
        doc_id = getattr(self, '_doc_id', 0)
        if isinstance(res, dict):
            return _cp.hash_estable(doc_id, id(res))
        return _cp.hash_estable(doc_id, 'rec', pagina)

    def extgstate(self, nombre, recursos=None, pagina=1):
        """Devuelve el diccionario normalizado de `/ExtGState /nombre`."""
        if recursos is None:
            recursos = self.recursos_pagina(pagina)
        _res = self._resuelto(recursos)
        _idr = self._id_cache_recurso(recursos, pagina)
        _hit = self.cache_recursos.buscar_recurso('ExtGState', _idr, nombre)
        if _hit is not None:
            return _hit
        obj = self.recurso(recursos, 'ExtGState', nombre)
        if obj is None:
            raise KeyError('ExtGState /%s no encontrado' % nombre)
        out = self.extraer_extgstate(obj)
        self.cache_recursos.guardar_recurso('ExtGState', _idr, nombre, out)
        return out

    def extraer_extgstate(self, obj):
        d = self._dic_resuelto(obj)
        if not d:
            return {}
        out = {}
        for k in ('ca', 'CA', 'AIS', 'op', 'OP', 'OPM'):
            if k in d:
                v = self._resuelto(d[k])
                if k in ('ca', 'CA'):
                    try:
                        out[k] = float(v)
                    except (TypeError, ValueError):
                        pass
                elif k == 'OPM':
                    try:
                        out[k] = int(v)
                    except (TypeError, ValueError):
                        pass
                else:
                    out[k] = bool(v)
        if 'BM' in d:
            bm = self._resuelto(d['BM'])
            if isinstance(bm, (list, tuple)):
                out['BM'] = [str(self._resuelto(v)).lstrip('/') for v in bm]
            else:
                out['BM'] = str(bm).lstrip('/')
        if 'RI' in d:
            try:
                out['RI'] = str(self._resuelto(d['RI'])).lstrip('/')
            except Exception:
                pass
        for k in ('TR', 'TR2'):
            if k in d:
                try:
                    v = self._resuelto(d[k])
                    if hasattr(v, 'dic') and isinstance(v.dic, dict):
                        v = dict(v.dic)
                    out[k] = v
                except Exception:
                    pass
        if 'SMask' in d:
            sm = self._resuelto(d['SMask'])
            if isinstance(sm, dict):
                s = str(self._resuelto(sm.get('S', 'Luminosity'))).lstrip('/')
                if s != 'None':
                    bc = self._lista_resuelta(sm.get('BC', [])) or []
                    try:
                        bc = [float(v) for v in bc[:3]]
                    except (TypeError, ValueError):
                        bc = []
                    out['SMask'] = {
                        'S': s,
                        'BC': bc,
                        'TR': self._resuelto(sm.get('TR')),
                        'G': self._resuelto(sm.get('G')),
                    }
            elif isinstance(sm, str) and sm.lstrip('/') == 'None':
                pass
            elif sm is not None:
                # SMask con /G como referencia indirecta o diccionario
                if not isinstance(sm, str):
                    out['SMask'] = {'S': 'Luminosity', 'G': sm}
        return out

    def _nombre_device_cs(self, nombre):
        n = str(nombre).lstrip('/')
        mapa = {'DeviceGray': 'DeviceGray', 'G': 'DeviceGray',
                'DeviceRGB': 'DeviceRGB', 'RGB': 'DeviceRGB',
                'DeviceCMYK': 'DeviceCMYK', 'CMYK': 'DeviceCMYK',
                'Pattern': 'Pattern', 'P': 'Pattern'}
        return mapa.get(n, n)

    def _default_colorspace(self, dev, recursos):
        """Valor del recurso /ColorSpace /DefaultGray|RGB|CMYK (o None)."""
        clave = {'DeviceGray': 'DefaultGray', 'DeviceRGB': 'DefaultRGB',
                 'DeviceCMYK': 'DefaultCMYK'}.get(dev)
        if not clave or recursos is None:
            return None
        try:
            v = self.recurso(recursos, 'ColorSpace', clave)
        except Exception:
            return None
        if v is None:
            return None
        # evitar bucles triviales DefaultRGB -> /DeviceRGB
        try:
            rv = self._resuelto(v)
        except Exception:
            rv = v
        if isinstance(rv, (str, NombrePDF)):
            if self._nombre_device_cs(str(rv).lstrip('/')) == dev:
                return None
        elif isinstance(rv, (list, tuple)) and rv:
            primero = self._resuelto(rv[0])
            if isinstance(primero, (str, NombrePDF)) and \
                    self._nombre_device_cs(str(primero).lstrip('/')) == dev:
                return None
        return v

    def _normalizar_colorspace(self, obj, recursos, prof=0):
        if prof > 16:
            raise ValueError('ColorSpace recursivo')
        obj = self._resuelto(obj)
        if isinstance(obj, (str, NombrePDF)):
            n = str(obj).lstrip('/')
            dev = self._nombre_device_cs(n)
            if dev in ('DeviceGray', 'DeviceRGB', 'DeviceCMYK', 'Pattern'):
                if dev != 'Pattern' and prof <= 12:
                    defv = self._default_colorspace(dev, recursos)
                    if defv is not None:
                        return self._normalizar_colorspace(defv, recursos,
                                                           prof + 1)
                return [dev]
            # espacio con nombre en /ColorSpace (encadenado)
            sub = self.recurso(recursos, 'ColorSpace', n)
            if sub is None:
                for k in ('DeviceGray', 'DeviceRGB', 'DeviceCMYK'):
                    if k == n:
                        return [k]
                raise ValueError('ColorSpace /%s no encontrado' % n)
            return self._normalizar_colorspace(sub, recursos, prof + 1)
        if isinstance(obj, (list, tuple)):
            if not obj:
                raise ValueError('ColorSpace array vacio')
            cab = self._resuelto(obj[0])
            cab = str(cab).lstrip('/')
            if cab in ('DeviceGray', 'G'):
                return ['DeviceGray']
            if cab in ('DeviceRGB', 'RGB'):
                return ['DeviceRGB']
            if cab in ('DeviceCMYK', 'CMYK'):
                return ['DeviceCMYK']
            if cab == 'Pattern':
                if len(obj) > 1 and obj[1] is not None:
                    base_desc = self._normalizar_colorspace(obj[1], recursos,
                                                             prof + 1)
                    if base_desc in (['DeviceRGB'], ['RGB']):
                        return ['Pattern']
                    return ['Pattern', base_desc]
                return ['Pattern']
            if cab in ('Indexed', 'I'):
                if len(obj) < 4:
                    raise ValueError('Indexed incompleto')
                base_obj = self._resuelto(obj[1])
                if isinstance(base_obj, (str, NombrePDF)):
                    b = str(base_obj).lstrip('/')
                    base_desc = self._nombre_device_cs(b)
                    if base_desc not in ('DeviceGray', 'DeviceRGB',
                                         'DeviceCMYK'):
                        base_desc = self._normalizar_colorspace(
                            base_obj, recursos, prof + 1)
                elif isinstance(base_obj, (list, tuple)):
                    base_desc = self._normalizar_colorspace(base_obj,
                                                             recursos,
                                                             prof + 1)
                else:
                    base_desc = self._normalizar_colorspace(base_obj,
                                                             recursos,
                                                             prof + 1)
                try:
                    hival = int(self._resuelto(obj[2]))
                except (TypeError, ValueError):
                    hival = 0
                if hival < 0:
                    hival = 0
                elif hival > 255:
                    hival = 255
                lookup_obj = self._resuelto(obj[3])
                if isinstance(lookup_obj, (ReferenciaPDF,)):
                    lookup_obj = self._resuelto(lookup_obj)
                if isinstance(lookup_obj, StreamPDF):
                    lookup = self._datos_stream_acotado(lookup_obj, 1 << 20)
                    if lookup is None:
                        lookup = b''
                elif isinstance(lookup_obj, (bytes, bytearray)):
                    lookup = bytes(lookup_obj)
                elif isinstance(lookup_obj, str):
                    lookup = lookup_obj.encode('latin-1', 'replace')
                else:
                    lookup = b''
                return ['Indexed', base_desc, hival, lookup]
            if cab in ('Separation', 'DeviceN'):
                alt_obj = self._resuelto(obj[2])
                if isinstance(alt_obj, (str, NombrePDF)):
                    nom_alt = self._nombre_device_cs(str(alt_obj).lstrip('/'))
                    if nom_alt not in ('DeviceGray', 'DeviceRGB',
                                       'DeviceCMYK'):
                        nom_alt = 'DeviceRGB'
                    alt_desc = nom_alt
                else:
                    try:
                        alt_desc = self._normalizar_colorspace(
                            obj[2], recursos, prof + 1)
                    except Exception:
                        alt_desc = 'DeviceRGB'
                if isinstance(alt_desc, list) and len(alt_desc) == 1 and \
                        alt_desc[0] in ('DeviceGray', 'DeviceRGB',
                                        'DeviceCMYK'):
                    alt_desc = alt_desc[0]
                if cab == 'Separation':
                    nombre_tinta = str(self._resuelto(obj[1])).lstrip('/')
                    tint = self._resuelto(obj[3])
                    return ['Separation', nombre_tinta, alt_desc, tint]
                crudos = self._resuelto(obj[1])
                if isinstance(crudos, (list, tuple)):
                    nombres = [str(self._resolver_valores(v)).lstrip('/')
                               for v in crudos]
                elif crudos is None:
                    nombres = []
                else:
                    nombres = [str(crudos).lstrip('/')]
                tint = self._resuelto(obj[3])
                return ['DeviceN', nombres, alt_desc, tint]
            if cab == 'ICCBased':
                stream = self._resuelto(obj[1])
                d = self._dic_resuelto(stream) if not isinstance(
                    stream, (bytes, bytearray)) else {}
                try:
                    n = int(d.get('N', 3))
                except (TypeError, ValueError):
                    n = 3
                alt_desc = None
                if isinstance(d, dict) and d.get('Alternate') is not None:
                    try:
                        alt_desc = self._normalizar_colorspace(
                            d.get('Alternate'), recursos, prof + 1)
                    except Exception:
                        alt_desc = None
                # Perfil ICC real acotado: si es valido se conserva; si es
                # demasiado grande/invalido/ausente se mantiene la forma
                # historica ['ICCBased','/N',n] (heuristico por /N).
                datos = self._datos_stream_acotado(stream, 4 * 1024 * 1024)
                if datos is not None and len(datos) >= 132 and \
                        datos[36:40] == b'acsp':
                    if alt_desc is not None:
                        return ['ICCBased', '/N', n, datos, alt_desc]
                    return ['ICCBased', '/N', n, datos]
                if alt_desc is not None:
                    return ['ICCBased', '/N', n, None, alt_desc]
                return ['ICCBased', '/N', n]
            if cab in ('CalGray', 'CalRGB', 'Lab'):
                params = {}
                if len(obj) > 1:
                    raw = self._resolver_valores(obj[1])
                    if isinstance(raw, dict):
                        params = {str(k).lstrip('/'): v
                                  for k, v in raw.items()}
                return [cab, params]
            raise ValueError('ColorSpace %r no soportado' % (cab,))
        if isinstance(obj, dict):
            if 'N' in obj or 'Alternate' in obj:
                d = self._resolver_valores(obj)
                try:
                    n = int(d.get('N', 3))
                except (TypeError, ValueError):
                    n = 3
                alt_desc = None
                if d.get('Alternate') is not None:
                    try:
                        alt_desc = self._normalizar_colorspace(
                            d.get('Alternate'), recursos, prof + 1)
                    except Exception:
                        alt_desc = None
                datos = self._datos_stream_acotado(d, 4 * 1024 * 1024)
                if datos is not None and len(datos) >= 132 and \
                        datos[36:40] == b'acsp':
                    if alt_desc is not None:
                        return ['ICCBased', '/N', n, datos, alt_desc]
                    return ['ICCBased', '/N', n, datos]
                if alt_desc is not None:
                    return ['ICCBased', '/N', n, None, alt_desc]
                return ['ICCBased', '/N', n]
            d = self._resolver_valores(obj)
            return ['Lab', d if isinstance(d, dict) else obj]
        raise ValueError('ColorSpace invalido: %r' % (obj,))

    def colorspace(self, nombre, recursos=None, pagina=1):
        """Descriptor normalizado de `/ColorSpace /nombre` (ver docstring)."""
        if recursos is None:
            recursos = self.recursos_pagina(pagina)
        _res = self._resuelto(recursos)
        _idr = self._id_cache_recurso(recursos, pagina)
        _hit = self.cache_recursos.buscar_recurso('ColorSpace', _idr, nombre)
        if _hit is not None:
            return _hit
        obj = self.recurso(recursos, 'ColorSpace', nombre)
        if obj is None:
            dev = self._nombre_device_cs(nombre)
            if dev in ('DeviceGray', 'DeviceRGB', 'DeviceCMYK', 'Pattern'):
                if dev != 'Pattern':
                    defv = self._default_colorspace(dev, recursos)
                    if defv is not None:
                        return self._normalizar_colorspace(defv, recursos, 0)
                return [dev]
            raise KeyError('ColorSpace /%s no encontrado' % nombre)
        out = self._normalizar_colorspace(obj, recursos, 0)
        self.cache_recursos.guardar_recurso('ColorSpace', _idr, nombre, out)
        return out

    def patron(self, nombre, recursos=None, pagina=1):
        if recursos is None:
            recursos = self.recursos_pagina(pagina)
        _res = self._resuelto(recursos)
        _idr = self._id_cache_recurso(recursos, pagina)
        return self.cache_recursos.obtener_recurso(
            'Pattern', _idr, nombre,
            lambda: self.recurso(recursos, 'Pattern', nombre))

    def recursos_form(self, dic_form, recursos_padre=None):
        """Recursos de un Form XObject: los propios o los heredados del padre."""
        d = dic_form.dic if isinstance(dic_form, StreamPDF) else (
            dic_form if isinstance(dic_form, dict) else self._dic_resuelto(dic_form))
        propio = self._dic_resuelto(d.get('Resources')) if 'Resources' in d else {}
        if not propio:
            return recursos_padre or {}
        return propio

    def extraer_recursos(self, recursos=None, pagina=1):
        """Extrae y normaliza todos los recursos de una pagina/dict.

        Devuelve un dict con `extgstates`, `color_spaces`, `shadings`,
        `patterns` y `xobjects` (objetos ya resueltos) mas `errores` (lista de
        entradas omitidas por no soportadas).  Sirve para construir el lector
        (`lector.construir(b, cfg)` / `construir_desde_pdf`).
        """
        if recursos is None:
            recursos = self.recursos_pagina(pagina)
        rec = self.diccionario(recursos)
        _idr_todo = self._id_cache_recurso(rec, pagina)
        _hit = self.cache_recursos.buscar_recurso('extraer', _idr_todo, 'todo')
        if _hit is not None:
            return _hit
        out = {'extgstates': {}, 'color_spaces': {}, 'shadings': {},
               'patterns': {}, 'xobjects': {}, 'errores': []}

        def subdict(tipo):
            sub = self._resuelto(rec.get(tipo))
            if isinstance(sub, StreamPDF):
                sub = sub.dic
            return sub if isinstance(sub, dict) else {}

        for nombre in subdict('ExtGState'):
            try:
                obj = self.recurso(rec, 'ExtGState', nombre)
                if obj is not None:
                    out['extgstates'][str(nombre)] = self.extraer_extgstate(obj)
            except Exception as exc:
                out['errores'].append(('ExtGState', str(nombre), str(exc)))
        for nombre in subdict('ColorSpace'):
            try:
                obj = self.recurso(rec, 'ColorSpace', nombre)
                if obj is not None:
                    out['color_spaces'][str(nombre)] =                         self._normalizar_colorspace(obj, rec, 0)
            except Exception as exc:
                out['errores'].append(('ColorSpace', str(nombre), str(exc)))
        for tipo, clave in (('Shading', 'shadings'), ('Pattern', 'patterns'),
                            ('XObject', 'xobjects')):
            for nombre in subdict(tipo):
                try:
                    obj = self.recurso(rec, tipo, nombre)
                    if obj is not None:
                        out[clave][str(nombre)] = obj
                except Exception as exc:
                    out['errores'].append((tipo, str(nombre), str(exc)))
        self.cache_recursos.guardar_recurso('extraer', _idr_todo, 'todo', out)
        return out


    def sombreado(self, nombre, recursos=None, pagina=1):
        if recursos is None:
            recursos = self.recursos_pagina(pagina)
        _res = self._resuelto(recursos)
        _idr = self._id_cache_recurso(recursos, pagina)
        return self.cache_recursos.obtener_recurso(
            'Shading', _idr, nombre,
            lambda: self.recurso(recursos, 'Shading', nombre))

    def xobject(self, nombre, recursos=None, pagina=1):
        if recursos is None:
            recursos = self.recursos_pagina(pagina)
        _res = self._resuelto(recursos)
        _idr = self._id_cache_recurso(recursos, pagina)
        return self.cache_recursos.obtener_recurso(
            'XObject', _idr, nombre,
            lambda: self.recurso(recursos, 'XObject', nombre))

    def funcion(self, obj):
        obj = self.resolver(obj)
        if isinstance(obj, dict) and 'FunctionType' in obj:
            return obj
        return self.diccionario(obj)

    # -- geometría de página ------------------------------------------------
    def _rect(self, valor, permitir_vacio=False):
        """Normaliza un rectángulo PDF [x0 y0 x1 y1] a (x0,y0,x1,y1).

        Con `permitir_vacio=True` conserva cajas de tamaño cero (MediaBox
        degenerado) para que la geometría las trate como página vacía en vez
        de sustituirlas silenciosamente por carta.
        """
        valor = self.resolver(valor)
        if not isinstance(valor, (list, tuple)) or len(valor) != 4:
            return None
        nums = []
        for v in valor:
            v = self.resolver(v)
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return None
            f = float(v)
            if not math.isfinite(f):
                return None
            nums.append(f)
        x0, y0, x1, y1 = nums
        if x0 > x1:
            x0, x1 = x1, x0
        if y0 > y1:
            y0, y1 = y1, y0
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            if permitir_vacio:
                return (x0, y0, x1, y1)
            return None
        return (x0, y0, x1, y1)

    def _numero_pagina(self, nodo, heredero, clave, defecto):
        for fuente in (nodo, heredero):
            if isinstance(fuente, dict) and clave in fuente:
                v = self.resolver(fuente.get(clave))
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    f = float(v)
                    if math.isfinite(f):
                        return f
        return defecto

    def geometria_pagina(self, pagina=1, lado=1000):
        """Calcula /MediaBox, /CropBox∩MediaBox, /Rotate y /UserUnit.

        `lado` es el lado mayor en píxeles (como en el lector).  Devuelve
        una `GeometriaPagina` con la matriz PDF(usuario) -> píxeles.
        """
        _clave_geo = 'geometria:%d:%d' % (int(pagina), int(lado))
        _geo = self.cache_paginas.campo(self._doc_id, pagina, _clave_geo)
        if _geo is not None:
            return _geo
        par = self.pagina(pagina)
        if par is None:
            return GeometriaPagina((0, 0, 612, 792), (0, 0, 612, 792),
                                   0, 1.0, lado)
        nodo, heredero = par
        media = None
        for fuente in (nodo, heredero):
            if isinstance(fuente, dict) and 'MediaBox' in fuente:
                media = self._rect(fuente.get('MediaBox'),
                                   permitir_vacio=True)
                if media is not None:
                    break
        if media is None:
            media = (0.0, 0.0, 612.0, 792.0)
        crop = None
        for fuente in (nodo, heredero):
            if isinstance(fuente, dict) and 'CropBox' in fuente:
                crop = self._rect(fuente.get('CropBox'))
                if crop is not None:
                    break
        if crop is not None:
            ix0 = max(media[0], crop[0])
            iy0 = max(media[1], crop[1])
            ix1 = min(media[2], crop[2])
            iy1 = min(media[3], crop[3])
            if ix1 > ix0 and iy1 > iy0:
                crop = (ix0, iy0, ix1, iy1)
            else:
                crop = media
        else:
            crop = media
        rot = self._numero_pagina(nodo, heredero, 'Rotate', 0.0)
        rot_int = int(round(rot / 90.0)) * 90
        rot_int %= 360
        if rot_int not in (0, 90, 180, 270):
            rot_int = 0
        uu = self._numero_pagina(nodo, heredero, 'UserUnit', 1.0)
        if not math.isfinite(uu) or not (uu > 0) or uu > 1e12:
            uu = 1.0
        geo = GeometriaPagina(media, crop, rot_int, uu, lado)
        self.cache_paginas.campo(self._doc_id, pagina, _clave_geo, geo)
        self.cache_paginas.campo(self._doc_id, pagina, 'mediabox', media)
        self.cache_paginas.campo(self._doc_id, pagina, 'cropbox', crop)
        return geo

    def caja_pagina(self, pagina=1):
        g = self.geometria_pagina(pagina)
        return {
            'mediabox': g.mediabox,
            'cropbox': g.cropbox,
            'rotate': g.rotacion,
            'userunit': g.userunit,
            'ancho_pt': g.ancho_visible_pt,
            'alto_pt': g.alto_visible_pt,
        }

    # -- catálogo y estructura del documento --------------------------------
    def catalogo(self):
        """Diccionario del catálogo (/Root), resuelto; {} si falta."""
        try:
            cat = self.resolver(self.trailer.get('Root'))
        except Exception:
            return {}
        d = self.diccionario(cat)
        return d if isinstance(d, dict) else {}

    def info(self):
        """Diccionario del trailer /Info resuelto ({} si no hay)."""
        try:
            d = self.diccionario(self.trailer.get('Info'))
        except Exception:
            return {}
        return d if isinstance(d, dict) else {}

    def version(self):
        """Versión PDF: /Version del catálogo si existe; si no, la cabecera."""
        cat = self.catalogo()
        v = self.resolver(cat.get('Version')) if cat else None
        if isinstance(v, bytes):
            v = v.decode('latin-1', 'ignore')
        if isinstance(v, str):
            v = v.lstrip('/').strip()
            if v:
                return v
        m = re.search(rb'%PDF-(\d+\.\d+)', self.datos[:2048])
        if m:
            return m.group(1).decode('ascii', 'ignore')
        return None

    def _valor_catalogo(self, clave, defecto=None):
        cat = self.catalogo()
        if clave not in cat:
            return defecto
        return self.resolver(cat.get(clave))

    def _recorrer_arbol(self, raiz, tipo):
        """Recorre un number tree o name tree y devuelve pares (clave, valor).

        `tipo` es 'num' (/Nums, claves enteras) o 'nom' (/Names, cadenas).
        Tolera nodos directos o indirectos, /Kids anidados, ciclos y nodos
        con entradas no válidas; los valores se devuelven resueltos.
        """
        out = []
        pila = [raiz]
        vistos = set()
        vistos_id = set()
        nodos = 0
        max_nodos = 1_000_000
        while pila and nodos < max_nodos:
            nodo = pila.pop()
            if isinstance(nodo, ReferenciaPDF):
                if nodo.num in vistos:
                    continue
                vistos.add(nodo.num)
                nodo = self.resolver(nodo)
            if isinstance(nodo, StreamPDF):
                nodo = nodo.dic
            if not isinstance(nodo, dict):
                continue
            oid = id(nodo)
            if oid in vistos_id:
                continue
            vistos_id.add(oid)
            nodos += 1
            kids = self.resolver(nodo.get('Kids'))
            if isinstance(kids, list):
                for k in reversed(kids):
                    pila.append(k)
            if tipo == 'num':
                pares = self.resolver(nodo.get('Nums'))
                if isinstance(pares, list):
                    for i in range(0, len(pares) - 1, 2):
                        k = self.resolver(pares[i])
                        if isinstance(k, bool) or not isinstance(k, (int, float)):
                            continue
                        if isinstance(k, float) and not math.isfinite(k):
                            continue
                        out.append((int(k), self.resolver(pares[i + 1])))
            else:
                pares = self.resolver(nodo.get('Names'))
                if isinstance(pares, list):
                    for i in range(0, len(pares) - 1, 2):
                        k = self.resolver(pares[i])
                        if isinstance(k, bytes):
                            k = k.decode('latin-1', 'replace')
                        elif not isinstance(k, str):
                            continue
                        out.append((str(k), self.resolver(pares[i + 1])))
        return out

    def _arbol_numeros(self, raiz):
        pares = self._recorrer_arbol(raiz, 'num')
        # En un number tree las claves son únicas; si hay duplicados gana el
        # último encontrado en el recorrido.
        d = {}
        for k, v in pares:
            d[k] = v
        return sorted(d.items())

    def _arbol_nombres(self, raiz):
        pares = self._recorrer_arbol(raiz, 'nom')
        d = {}
        for k, v in pares:
            d[k] = v
        return sorted(d.items(), key=lambda kv: kv[0])

    def page_labels(self):
        """Rangos normalizados de /PageLabels (number tree del catálogo).

        Lista ordenada de dicts: start (índice 0-based), style ('D','R','r',
        'A','a' o None), prefix (str), start_number (int, /St; 1 por defecto)
        y raw (diccionario original resuelto).
        """
        cat = self.catalogo()
        raiz = cat.get('PageLabels') if cat else None
        if raiz is None:
            return []
        res = []
        for start, val in self._arbol_numeros(raiz):
            d = self.diccionario(val)
            if not isinstance(d, dict):
                d = {}
            s = d.get('S')
            if isinstance(s, bytes):
                s = s.decode('latin-1', 'ignore')
            style = str(s).lstrip('/') if s is not None else None
            if style not in ('D', 'R', 'r', 'A', 'a'):
                style = None
            p = d.get('P')
            if isinstance(p, bytes):
                p = p.decode('latin-1', 'replace')
            prefix = str(p) if isinstance(p, str) else ''
            st = self.resolver(d.get('St', 1))
            if isinstance(st, bool) or not isinstance(st, (int, float)):
                st = 1
            st = int(st)
            if st < 1:
                st = 1
            res.append({'start': int(start), 'style': style,
                        'prefix': prefix, 'start_number': st, 'raw': d})
        return res

    @staticmethod
    def _romano(n):
        if n <= 0:
            return ''
        tabla = ((1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'),
                 (100, 'C'), (90, 'XC'), (50, 'L'), (40, 'XL'),
                 (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I'))
        out = []
        for v, s in tabla:
            while n >= v:
                out.append(s)
                n -= v
        return ''.join(out)

    @staticmethod
    def _alfabetico(n, mayus=True):
        if n <= 0:
            return ''
        out = []
        while n > 0:
            n -= 1
            out.append(chr((65 if mayus else 97) + (n % 26)))
            n //= 26
        return ''.join(reversed(out))

    def etiqueta_pagina(self, pagina):
        """Etiqueta visible de la página `pagina` (1-based) según /PageLabels."""
        try:
            pagina = int(pagina)
        except (TypeError, ValueError):
            return ''
        if pagina < 1:
            return ''
        rangos = self.page_labels()
        if not rangos:
            return str(pagina)
        idx = pagina - 1
        elegido = None
        for r in rangos:
            if r['start'] <= idx:
                elegido = r
            else:
                break
        if elegido is None:
            return str(pagina)
        num = elegido['start_number'] + (idx - elegido['start'])
        s = elegido['style']
        if s is None:
            cuerpo = ''
        elif s == 'D':
            cuerpo = str(num)
        elif s == 'R':
            cuerpo = self._romano(num)
        elif s == 'r':
            cuerpo = self._romano(num).lower()
        elif s == 'A':
            cuerpo = self._alfabetico(num, True)
        elif s == 'a':
            cuerpo = self._alfabetico(num, False)
        else:
            cuerpo = str(num)
        return elegido['prefix'] + cuerpo

    def names(self):
        """Diccionario /Names del catálogo normalizado.

        Devuelve {categoría: [(nombre, valor_resuelto), ...]} con las
        categorías (Dests, EmbeddedFiles, JavaScript, AP, Pages, ...) como
        claves y los name trees recorridos en orden de clave.
        """
        cat = self.catalogo()
        nd = self.diccionario(cat.get('Names')) if cat else {}
        out = {}
        if not isinstance(nd, dict):
            return out
        for categoria, raiz in nd.items():
            out[str(categoria).lstrip('/')] = self._arbol_nombres(raiz)
        return out

    def name_tree(self, categoria):
        """Lista [(nombre, valor)] de un name tree concreto de /Names."""
        return self.names().get(str(categoria).lstrip('/'), [])

    def dests(self):
        """Destinos con nombre: /Dests del catálogo y /Names /Dests."""
        out = {}
        cat = self.catalogo()
        if not cat:
            return out
        antiguo = self.resolver(cat.get('Dests'))
        if isinstance(antiguo, dict):
            for k, v in antiguo.items():
                out[str(k).lstrip('/')] = self.resolver(v)
        nd = self.diccionario(cat.get('Names'))
        if isinstance(nd, dict) and 'Dests' in nd:
            for k, v in self._arbol_nombres(nd.get('Dests')):
                out[str(k)] = v
        return out

    def open_action(self):
        """Valor resuelto de /OpenAction (destino o diccionario de acción)."""
        return self._valor_catalogo('OpenAction')

    def acroform(self):
        """Diccionario resuelto de /AcroForm ({} si no existe)."""
        v = self._valor_catalogo('AcroForm')
        d = self.diccionario(v)
        return d if isinstance(d, dict) else {}

    def oc_properties(self):
        """Diccionario /OCProperties resuelto ({} si no existe)."""
        v = self._valor_catalogo('OCProperties')
        if v is None:
            return {}
        try:
            v = self._resolver_profundo(v, 0)
        except Exception:
            pass
        if isinstance(v, StreamPDF):
            v = v.dic
        return v if isinstance(v, dict) else {}

    def output_intents(self):
        """Lista resuelta de diccionarios /OutputIntents ([] si no hay)."""
        v = self._valor_catalogo('OutputIntents')
        if isinstance(v, StreamPDF):
            v = v.dic
        if isinstance(v, dict):
            return [v]
        if not isinstance(v, list):
            return []
        out = []
        for item in v:
            item = self.resolver(item)
            if isinstance(item, StreamPDF):
                item = item.dic
            if isinstance(item, dict):
                out.append(item)
        return out

    def metadata_stream(self):
        """StreamPDF/objeto del /Metadata del catálogo (o None)."""
        v = self._valor_catalogo('Metadata')
        return v

    def metadata(self):
        """Bytes XML del stream /Metadata (b'' si falta o no se decodifica)."""
        v = self.metadata_stream()
        if v is None:
            return b''
        if isinstance(v, StreamPDF):
            try:
                return self.datos_stream(v)
            except Exception:
                return b''
        if isinstance(v, (bytes, bytearray)):
            return bytes(v)
        if isinstance(v, dict):
            if '_datos' in v:
                return bytes(v['_datos'])
            if '_stream' in v:
                return bytes(v['_stream'])
        return b''

    def struct_tree_root(self):
        """Diccionario /StructTreeRoot resuelto ({} si no existe)."""
        v = self._valor_catalogo('StructTreeRoot')
        if isinstance(v, StreamPDF):
            v = v.dic
        return v if isinstance(v, dict) else {}

    def mark_info(self):
        """Diccionario /MarkInfo resuelto ({} si no existe)."""
        v = self._valor_catalogo('MarkInfo')
        d = self.diccionario(v)
        return d if isinstance(d, dict) else {}

    def viewer_preferences(self):
        """Diccionario /ViewerPreferences resuelto ({} si no existe)."""
        v = self._valor_catalogo('ViewerPreferences')
        d = self.diccionario(v)
        return d if isinstance(d, dict) else {}

    def lang(self):
        """Idioma /Lang del catálogo (str o None)."""
        v = self._valor_catalogo('Lang')
        if isinstance(v, bytes):
            v = v.decode('latin-1', 'replace')
        return str(v) if v is not None else None

    def page_mode(self):
        v = self._valor_catalogo('PageMode')
        return str(v).lstrip('/') if isinstance(v, str) else None

    def page_layout(self):
        v = self._valor_catalogo('PageLayout')
        return str(v).lstrip('/') if isinstance(v, str) else None

    # -- contenido ----------------------------------------------------------
    def _streams_contenido(self, pagina=1):
        par = self.pagina(pagina)
        if par is None:
            return []
        nodo, _her = par
        contenido = nodo.get('Contents') if isinstance(nodo, dict) else None
        streams = []
        vistos = set()

        def agrega(item, prof=0):
            if prof > 32:
                return
            if isinstance(item, ReferenciaPDF):
                if item.num in vistos:
                    return
                vistos.add(item.num)
                item = self.resolver(item)
                if isinstance(item, ReferenciaPDF):
                    agrega(item, prof + 1)
                    return
            if item is None:
                return
            if isinstance(item, list):
                for sub in item:
                    agrega(sub, prof + 1)
                return
            if isinstance(item, StreamPDF):
                streams.append(item)
                return
            if isinstance(item, (bytes, bytearray)):
                streams.append(bytes(item))
                return
            if isinstance(item, dict):
                if '_datos' in item and isinstance(
                        item['_datos'], (bytes, bytearray)):
                    streams.append(bytes(item['_datos']))
                elif '_stream' in item and isinstance(
                        item['_stream'], (bytes, bytearray)):
                    streams.append(bytes(item['_stream']))

        agrega(contenido, 0)
        return streams

    def contenido_pagina(self, pagina=1, separar=False):
        """Concatena los streams de /Contents ya decodificados.

        Por defecto no inserta ningún separador entre streams: un token
        partido entre dos streams se reconstruye al tokenizar el resultado.
        Con `separar=True` inserta un espacio entre streams.
        """
        if self.cifrado and not self.descifrado:
            return b''
        _clave_cont = 'contenido:%d' % (1 if separar else 0)
        _hit = self.cache_paginas.campo(self._doc_id, pagina, _clave_cont)
        if _hit is not None:
            return _hit
        partes = []
        for s in self._streams_contenido(pagina):
            if isinstance(s, bytes):
                partes.append(s)
            else:
                partes.append(self.datos_stream(s))
        res = b' '.join(partes) if separar else b''.join(partes)
        self.cache_paginas.campo(self._doc_id, pagina, _clave_cont, res)
        return res

    def tokens_pagina(self, pagina=1):
        return tokenizar_contenido(self.contenido_pagina(pagina))


def cargar_documento(datos, modo_cifrado='marcar'):
    return DocumentoPDF(datos, modo_cifrado=modo_cifrado)


def cargar_resolvedor(datos, modo_cifrado='marcar'):
    """Atajo compatible: devuelve un `DocumentoPDF` para los bytes de un PDF."""
    return DocumentoPDF(datos, modo_cifrado=modo_cifrado)
