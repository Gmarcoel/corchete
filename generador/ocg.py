"""Capas de contenido opcional PDF (OCG / OCProperties) para Corchete.

Este módulo implementa el modelo de contenido opcional del ISO 32000-1
§8.11 (Optional Content) en Python y deja preparada la conexión con el lector
Brainfuck:

  - parseo de ``/OCProperties`` del catálogo (``/OCGs`` y la configuración por
    defecto ``/D`` con ``/Order``, ``/ON``, ``/OFF``, ``/BaseState``,
    ``/Intent``, ``/Name``, ``/ListMode``, ``/AS`` y ``/RBGroups``);
  - descriptores ``OCG`` (``/Type /OCG``) con nombre, intento y clave estable;
  - evaluación de ``/OCMD`` (``/OCGs`` + ``/P`` y expresiones ``/VE``) y de la
    propiedad de marcado ``/OC`` (nombre en ``/Resources /Properties`` o
    diccionario directo en el content stream);
  - estado visible/oculto por OCG con estado inicial derivado de
    ``/BaseState``, ``/ON`` y ``/OFF``, y métodos para cambiarlo;
  - filtrado de content streams: elimina por completo ``/OC /Nombre BDC ...
    EMC`` (y ``/Tag << /OC /Nombre >> BDC ... EMC``) cuando la capa está
    oculta, respetando el anidamiento de ``BMC``/``BDC``/``EMC``, sin tocar
    cadenas, comentarios, diccionarios ni arrays; también omite un ``/Form Do``
    cuyo diccionario XObject tenga un ``/OC`` oculto y hereda ``/Resources``
    en Form XObjects que no traen los suyos;
  - emisores BF de la pila de marcado (celdas + ``emitir_*_bf``) para que el
    tokenizador de ``pdfparse.py``/``lector.py`` pueda omitir contenido oculto
    en tiempo de interpretación; el diseño completo del hookup de runtime está
    en el docstring de ``IntegracionOCGBF`` y en ``OCG.md``.

Uso Python básico::

    from ocg import EstadoOCG
    estado = EstadoOCG.desde_pdf(open('capa_oculta.pdf', 'rb').read())
    # o estado = EstadoOCG.desde_resolvedor(res)
    contenido = estado.filtrar_pagina(1)        # bytes sin la capa oculta
    estado.ocultar('Capa oculta')               # cambiar estado en memoria
    estado.mostrar(estado.ocgs[0])

Uso con recursos ya resueltos::

    estado.filtrar(contenido, recursos=recursos_pagina)

Límites conocidos (documentados también en OCG.md):

  - No se aplica el filtro de ``/Intent`` al estado visible/oculto: se parsea y
    se expone, pero todos los OCGs participan con ``/BaseState``/``/ON``/``/OFF``
    (el estado de visualización por defecto usa el intento ``View``).
  - ``/OCMD`` con ``/VE`` y ``/P`` se evalúan; ``/Usage`` (``/AS``,
    ``/RBGroups``) se conserva como dato y no altera la visibilidad.
  - El filtrado de contenido omite los bytes del bloque oculto; no reescribe
    operadores de estado gráfico que estuvieran dentro del bloque (los PDFs
    válidos suelen mantener ``q``/``Q`` equilibrados dentro de cada capa).
  - El parser BF de runtime todavía no llama a los emisores: esta entrega
    integra el filtrado Python en ``lector.py`` (``_recorrer_rects``,
    ``PatronPDF``, ``FormularioPDF`` e ``IntegracionSombreados``) y deja las
    celdas/emisiones BF y el parche de conexión documentado.
"""

from __future__ import annotations

import re

try:  # permite importar ocg con un pdfparse mínimo en pruebas aisladas
    from pdfparse import (NombrePDF, ReferenciaPDF, StreamPDF,
                          ResolvedorRecursos)
except Exception:  # pragma: no cover - solo si pdfparse no está en sys.path
    NombrePDF = str
    ReferenciaPDF = None
    StreamPDF = None
    ResolvedorRecursos = None


# ---------------------------------------------------------------------------
# Constantes y utilidades PDF
# ---------------------------------------------------------------------------

INTENTO_DEFECTO = 'View'
ESTADO_BASE_DEFECTO = 'ON'
POLITICA_DEFECTO = 'AnyOn'
CELDAS_OCG = (
    'OCG_ACTIVO',      # 1 si hay /OCProperties utilizable (informativo)
    'OCG_PILA',        # profundidad de la pila de marcado (BMC/BDC sin EMC)
    'OCG_OCULTO',      # 1 si el contenido actual está dentro de una capa OFF
    'OCG_NIVEL',       # profundidad del BDC que abrió el bloque oculto
    'OCG_VISIBLE',     # resultado temporal de evaluar la propiedad OC (1/0)
    'OCG_TAG_OC',      # 1 si la etiqueta del BDC es /OC
    'OCG_OC_LEN',      # longitud del nombre /Propiedad capturado
    'OCG_OC_HASH',     # hash de 64 bits del nombre /Propiedad
    'OCG_BASE_ON',     # 1 si /BaseState es ON (estado inicial de los OCGs)
) + tuple('OCG_TMP%d' % i for i in range(16))


def _es_referencia(obj):
    if ReferenciaPDF is not None and isinstance(obj, ReferenciaPDF):
        return True
    return (hasattr(obj, 'num') and hasattr(obj, 'gen') and
            not isinstance(obj, dict) and not isinstance(obj, (bytes, str)))


def _clave_ref(obj):
    return ('ref', int(obj.num), int(getattr(obj, 'gen', 0)))


def _texto_pdf(valor):
    """Convierte una cadena PDF (bytes, str o nombre) a str de texto."""
    if valor is None:
        return None
    if isinstance(valor, str):
        return str(valor)
    if isinstance(valor, (bytes, bytearray)):
        b = bytes(valor)
        if b[:2] == b'\xfe\xff':
            return b[2:].decode('utf-16-be', 'replace')
        if b[:2] == b'\xff\xfe':
            return b[2:].decode('utf-16-le', 'replace')
        try:
            return b.decode('utf-8')
        except UnicodeDecodeError:
            return b.decode('latin-1')
    return str(valor)


def _normalizar_intento(valor):
    """Devuelve una tupla de nombres de intento (``('View',)`` por defecto)."""
    valor = _resolver_simple(valor)
    if valor is None:
        return (INTENTO_DEFECTO,)
    if isinstance(valor, (list, tuple)):
        out = tuple(_texto_pdf(_resolver_simple(v)) for v in valor)
        out = tuple(v for v in out if v)
        return out or (INTENTO_DEFECTO,)
    t = _texto_pdf(valor)
    return (t,) if t else (INTENTO_DEFECTO,)


def _resolver_simple(obj, resolver=None):
    """Resuelve referencias encadenadas con el resolvedor dado (máx. 16)."""
    if resolver is None:
        return obj
    vistos = set()
    for _ in range(16):
        if not _es_referencia(obj):
            return obj
        num = int(getattr(obj, 'num', -1))
        if num in vistos:
            return None
        vistos.add(num)
        fn = getattr(resolver, 'resolver', None)
        if fn is None:
            return obj
        try:
            obj = fn(obj)
        except Exception:
            return None
    return obj


def _dic_de(obj, resolver=None):
    obj = _resolver_simple(obj, resolver) if _es_referencia(obj) else obj
    if isinstance(obj, dict):
        return obj
    if obj is not None and not isinstance(obj, (bytes, bytearray, str, list, tuple)):
        d = getattr(obj, 'dic', None)
        if isinstance(d, dict):
            return d
    return {}


def _datos_stream_obj(obj, resolver=None):
    """Bytes (descomprimidos si se puede) de un stream, sin lanzar."""
    if isinstance(obj, (bytes, bytearray)):
        return bytes(obj)
    if resolver is not None and hasattr(resolver, 'datos_stream'):
        try:
            datos = resolver.datos_stream(obj)
            if isinstance(datos, (bytes, bytearray)):
                return bytes(datos)
        except Exception:
            pass
    obj_r = _resolver_simple(obj, resolver) if _es_referencia(obj) else obj
    if isinstance(obj_r, dict):
        for clave in ('_datos', '_stream'):
            if clave in obj_r:
                return bytes(obj_r[clave])
    if obj_r is not None and hasattr(obj_r, 'datos'):
        try:
            return bytes(obj_r.datos)
        except Exception:
            pass
    return b''

def _leer_aplicaciones_uso(raw, resolver=None):
    """Parsea el array de diccionarios de aplicación de uso ``/AS``.

    Cada diccionario tiene ``/Event`` (View/Print/Export), ``/Category``
    (array de nombres) y ``/OCGs`` (array de OCGs o referencias).  Se
    devuelve una tupla de dicts con claves ``evento``, ``categorias`` y
    ``ocgs`` (claves de estado).
    """
    if raw is None:
        return ()
    raw = _resolver_simple(raw, resolver) if _es_referencia(raw) else raw
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return ()
    out = []
    for item in raw:
        d = _dic_de(item, resolver)
        if not d:
            continue
        evento = _texto_pdf(_resolver_simple(d.get('Event', 'View'),
                                             resolver)) or 'View'
        raw_cat = _resolver_simple(d.get('Category'), resolver)
        if raw_cat is None:
            cats = ()
        else:
            if not isinstance(raw_cat, (list, tuple)):
                raw_cat = [raw_cat]
            cats = tuple(t for t in (_texto_pdf(_resolver_simple(v, resolver))
                                     for v in raw_cat) if t)
        raw_ocgs = _resolver_simple(d.get('OCGs'), resolver)
        if raw_ocgs is None:
            claves = ()
        else:
            if not isinstance(raw_ocgs, (list, tuple)):
                raw_ocgs = [raw_ocgs]
            claves = tuple(_clave_item(v, resolver) for v in raw_ocgs)
        out.append({'evento': evento, 'categorias': cats, 'ocgs': claves,
                    'dic': d})
    return tuple(out)


def _ocg_uso_evento(uso, evento='View', zoom=None):
    """Aplica la parte estática de ``/Usage`` de un OCG/OCMD.

    Devuelve ``True``, ``False`` o ``None`` (sin decisión).  Para el evento
    ``View`` se atiende también ``/Zoom /Min`` y ``/Zoom /Max`` si se pasa
    ``zoom`` (porcentaje, p. ej. 100 = 100 %).
    """
    if not isinstance(uso, dict):
        return None
    ev = uso.get(evento) if isinstance(uso.get(evento), dict) else {}
    estado = ev.get('estado')
    zoom_d = uso.get('Zoom') if isinstance(uso.get('Zoom'), dict) else {}
    if evento == 'View' and zoom is not None and zoom_d:
        mn, mx = zoom_d.get('min'), zoom_d.get('max')
        if mn is not None and zoom < mn:
            return False
        if mx is not None and zoom > mx:
            return False
    if estado == 'OFF':
        return False
    if estado == 'ON':
        return True
    return None


def _categorias_uso(uso):
    if not isinstance(uso, dict):
        return ()
    cats = uso.get('Category')
    if isinstance(cats, (list, tuple)):
        return tuple(str(c) for c in cats if c is not None)
    if cats:
        return (str(cats),)
    return ()


class OCG:
    """Descritor de un grupo de contenido opcional (``/Type /OCG``)."""

    __slots__ = ('clave', 'nombre', 'intento', 'dic', 'ref', 'uso')

    def __init__(self, clave, nombre=None, intento=(INTENTO_DEFECTO,),
                 dic=None, ref=None, uso=None):
        self.clave = clave
        self.nombre = nombre
        self.intento = tuple(intento or (INTENTO_DEFECTO,))
        self.dic = dic if isinstance(dic, dict) else {}
        self.ref = ref
        self.uso = uso if isinstance(uso, dict) else None

    def __repr__(self):
        return 'OCG(%r, nombre=%r, intento=%r)' % (
            self.clave, self.nombre, self.intento)

    def __str__(self):
        return self.nombre if self.nombre is not None else str(self.clave)

    def menciona_intento(self, intento):
        """True si el OCG declara alguno de los intentos indicados."""
        if isinstance(intento, str):
            intento = (intento,)
        return bool(set(self.intento) & set(intento or ()))


class ConfigOCG:
    """Configuración por defecto ``/D`` de ``/OCProperties``."""

    __slots__ = ('nombre', 'base_state', 'on', 'off', 'order', 'intento',
                 'list_mode', 'as_usage', 'as_aplicaciones', 'rbgroups',
                 'locked', 'dic', 'configs')

    def __init__(self):
        self.nombre = None
        self.base_state = ESTADO_BASE_DEFECTO
        self.on = ()
        self.off = ()
        self.order = []
        self.intento = (INTENTO_DEFECTO,)
        self.list_mode = None
        self.as_usage = None
        self.as_aplicaciones = ()
        self.rbgroups = ()
        self.locked = ()
        self.dic = {}
        self.configs = {}

    def __repr__(self):
        return ('ConfigOCG(nombre=%r, base_state=%r, on=%r, off=%r, '
                'intento=%r, locked=%r, rbgroups=%r)' % (
                    self.nombre, self.base_state, self.on, self.off,
                    self.intento, self.locked, self.rbgroups))


def _leer_uso(raw, resolver=None):
    """Parsea un diccionario ``/Usage`` (ISO 32000-1, 8.11.4.5).

    Devuelve un dict normalizado::

        {'View': {'estado': 'ON'|'OFF'|None, 'nombre': ...},
         'Print': {...}, 'Export': {...},
         'Zoom': {'min': num|None, 'max': num|None, 'nombre': ...},
         'Category': (nombres...), 'dict': dic_crudo}

    Acepta tanto ``/View << /ViewState /OFF >>`` como el nombre de estado
    abreviado (``/ViewState`` en cualquier grafía de mayúsculas admitida por
    la práctica) y entradas ausentes.  ``raw`` puede ser una referencia.
    """
    if raw is None:
        return None
    dic = _dic_de(raw, resolver)
    if not dic:
        return None
    uso = {'View': {}, 'Print': {}, 'Export': {}, 'Zoom': {},
           'Category': (), 'dict': dic}
    for evento, clave_estado in (('View', 'ViewState'),
                                 ('Print', 'PrintState'),
                                 ('Export', 'ExportState')):
        raw_ev = dic.get(evento)
        if raw_ev is None:
            continue
        ev = _dic_de(raw_ev, resolver) if not isinstance(raw_ev, str) else {}
        estado = None
        nombre = None
        if isinstance(ev, dict) and ev:
            st = ev.get(clave_estado, ev.get('State'))
            if st is not None:
                st = _texto_pdf(_resolver_simple(st, resolver))
                if st in ('ON', 'OFF'):
                    estado = st
            nm = ev.get('Name')
            if nm is not None:
                nombre = _texto_pdf(_resolver_simple(nm, resolver))
        else:
            # tolerancia: /View /OFF o /View (texto) no es ISO pero se ve
            t = _texto_pdf(_resolver_simple(raw_ev, resolver))
            if t in ('ON', 'OFF'):
                estado = t
        uso[evento] = {'estado': estado, 'nombre': nombre}
    raw_zoom = dic.get('Zoom')
    if raw_zoom is not None:
        zd = _dic_de(raw_zoom, resolver)
        if zd:
            def _num(v):
                v = _resolver_simple(v, resolver)
                try:
                    return float(v)
                except (TypeError, ValueError):
                    return None
            nombre = zd.get('Name')
            uso['Zoom'] = {
                'min': _num(zd.get('Min')),
                'max': _num(zd.get('Max')),
                'nombre': (_texto_pdf(_resolver_simple(nombre, resolver))
                           if nombre is not None else None),
            }
    raw_cat = dic.get('Category')
    if raw_cat is not None:
        raw_cat = _resolver_simple(raw_cat, resolver)
        if not isinstance(raw_cat, (list, tuple)):
            raw_cat = [raw_cat]
        uso['Category'] = tuple(
            t for t in (_texto_pdf(_resolver_simple(v, resolver))
                        for v in raw_cat) if t)
    return uso


# ---------------------------------------------------------------------------
# Lexer de content streams con offsets (para filtrar sin destruir bytes)
# ---------------------------------------------------------------------------

_WS = b' \t\r\n\x0c\x00'
_DELIM = b'()<>[]{}/%'
_NUM_RE = re.compile(rb'[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?')


class _Token:
    __slots__ = ('tipo', 'valor', 'ini', 'fin')

    def __init__(self, tipo, valor, ini, fin):
        self.tipo = tipo
        self.valor = valor
        self.ini = ini
        self.fin = fin

    def __repr__(self):
        return 'T(%s,%r,%d,%d)' % (self.tipo, self.valor, self.ini, self.fin)


class _LexerContenido:
    """Lexer de content stream con soporte de nombres, cadenas y delimitadores.

    Devuelve ``_Token`` con offsets absolutos en los bytes originales.  Los
    comentarios y espacios se saltan; no se decodifican operandos todavía.
    """

    def __init__(self, datos):
        self.d = bytes(datos)
        self.n = len(self.d)
        self.i = 0
        self.push = []

    def _salta(self):
        d, n, i = self.d, self.n, self.i
        while i < n:
            c = d[i]
            if c in _WS:
                i += 1
            elif c == 0x25:  # % comentario
                while i < n and d[i] not in (10, 13):
                    i += 1
            else:
                break
        self.i = i

    def token(self):
        if self.push:
            return self.push.pop()
        self._salta()
        d, n, i = self.d, self.n, self.i
        if i >= n:
            return _Token('eof', None, i, i)
        c = d[i]
        if c == 0x3C and i + 1 < n and d[i + 1] == 0x3C:
            self.i = i + 2
            return _Token('kw', '<<', i, i + 2)
        if c == 0x3E and i + 1 < n and d[i + 1] == 0x3E:
            self.i = i + 2
            return _Token('kw', '>>', i, i + 2)
        if c == 0x5B:
            self.i = i + 1
            return _Token('kw', '[', i, i + 1)
        if c == 0x5D:
            self.i = i + 1
            return _Token('kw', ']', i, i + 1)
        if c == 0x2F:  # /Nombre con escapes #xx
            j = i + 1
            out = bytearray()
            while j < n and d[j] not in _WS and d[j] not in _DELIM:
                if d[j] == 0x23 and j + 2 < n:
                    try:
                        out.append(int(d[j + 1:j + 3].decode('ascii'), 16))
                        j += 3
                        continue
                    except ValueError:
                        pass
                out.append(d[j])
                j += 1
            self.i = j
            return _Token('name', out.decode('latin-1'), i, j)
        if c == 0x28:  # (cadena literal)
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
            j = min(j, n)
            self.i = j
            return _Token('str', d[i:j], i, j)
        if c == 0x3C:  # <hex>
            j = i + 1
            while j < n and d[j] != 0x3E:
                j += 1
            if j < n:
                j += 1
            self.i = j
            return _Token('str', d[i:j], i, j)
        if c in b'>=)':
            self.i = i + 1
            return _Token('kw', chr(c), i, i + 1)
        m = _NUM_RE.match(d, i)
        if m is not None:
            self.i = m.end()
            crudo = m.group(0).decode('latin-1')
            try:
                val = int(crudo) if re.match(r'^[+-]?\d+$', crudo) else float(crudo)
            except ValueError:
                val = 0
            return _Token('num', val, i, m.end())
        j = i
        while j < n and d[j] not in _WS and d[j] not in _DELIM:
            j += 1
        if j == i:
            j += 1
        crudo = d[i:j].decode('latin-1')
        self.i = j
        if crudo in ('true', 'false', 'null'):
            return _Token('kw', crudo, i, j)
        return _Token('op', crudo, i, j)


class _Valor:
    """Operando ya parseado: valor Python + offsets originales [ini, fin)."""

    __slots__ = ('valor', 'ini', 'fin')

    def __init__(self, valor, ini, fin):
        self.valor = valor
        self.ini = ini
        self.fin = fin

    def __repr__(self):
        return 'V(%r,%d,%d)' % (self.valor, self.ini, self.fin)


def _parsear_valor(lex, tok, prof=0):
    """Parsea un objeto de content stream (array/dict recursivo) -> _Valor."""
    if prof > 64:
        return _Valor(None, tok.ini, tok.fin)
    if tok.tipo == 'kw' and tok.valor == '[':
        arr = []
        fin = tok.fin
        while True:
            t = lex.token()
            if t.tipo == 'eof' or (t.tipo == 'kw' and t.valor == ']'):
                fin = t.fin
                break
            v = _parsear_valor(lex, t, prof + 1)
            arr.append(v.valor)
            fin = v.fin
        return _Valor(arr, tok.ini, fin)
    if tok.tipo == 'kw' and tok.valor == '<<':
        dic = {}
        fin = tok.fin
        while True:
            t = lex.token()
            if t.tipo == 'eof' or (t.tipo == 'kw' and t.valor == '>>'):
                fin = t.fin
                break
            if t.tipo != 'name':
                continue
            clave = t.valor
            vt = lex.token()
            if vt.tipo == 'eof' or (vt.tipo == 'kw' and vt.valor == '>>'):
                fin = vt.fin
                break
            v = _parsear_valor(lex, vt, prof + 1)
            dic[clave] = v.valor
            fin = v.fin
        return _Valor(dic, tok.ini, fin)
    if tok.tipo == 'name':
        return _Valor(tok.valor, tok.ini, tok.fin)
    if tok.tipo == 'num':
        return _Valor(tok.valor, tok.ini, tok.fin)
    if tok.tipo == 'str':
        return _Valor(tok.valor, tok.ini, tok.fin)
    if tok.tipo == 'kw':
        if tok.valor == 'true':
            return _Valor(True, tok.ini, tok.fin)
        if tok.valor == 'false':
            return _Valor(False, tok.ini, tok.fin)
        if tok.valor == 'null':
            return _Valor(None, tok.ini, tok.fin)
    return _Valor(tok.valor, tok.ini, tok.fin)


def _saltar_imagen_inline(datos, pos):
    """Devuelve el índice tras el ``EI`` de una imagen inline que sigue a BI.

    ``pos`` es el byte justo después del operador BI.  Se busca ``ID`` como
    palabra y después ``EI`` delimitado por blanco; si no se encuentra, se
    consume hasta el final (política conservadora para no filtrar binario).
    """
    d = datos
    n = len(d)
    m = re.search(rb'(?<![\w])ID(?=[\s\x00])', d[pos:])
    if m is None:
        return n
    i = pos + m.end()
    if i < n and d[i] == 13 and i + 1 < n and d[i + 1] == 10:
        i += 2
    elif i < n and d[i] in (10, 13, 32, 9, 12, 0):
        i += 1
    m2 = re.search(rb'(?<=[\s\x00])EI(?=[\s\x00]|$)', d[i:])
    if m2 is None:
        return n
    return i + m2.end()


# ---------------------------------------------------------------------------
# Estado OCG
# ---------------------------------------------------------------------------

class EstadoOCG:
    """Estado visible/oculto de las capas OCG de un PDF y filtro de contenido.

    Attributes:
        ocgs: lista de ``OCG`` en el orden de ``/OCProperties /OCGs``.
        config: ``ConfigOCG`` con la configuración por defecto ``/D``.
        visibles: dict ``clave -> bool`` con el estado actual.
        resolver: ``ResolvedorRecursos`` (o None si se construyó a mano).
    """

    def __init__(self, ocgs=(), config=None, visibles=None, resolver=None):
        self.resolver = resolver
        self.ocgs = list(ocgs)
        self.config = config if config is not None else ConfigOCG()
        self.visibles = {}
        self.evento = 'View'
        self.zoom = None
        self.categorias_activas = None
        self._por_clave = {}
        self._por_id = {}
        self._por_nombre = {}
        for o in self.ocgs:
            self._registrar(o)
        base = (self.config.base_state != 'OFF')
        for o in self.ocgs:
            self.visibles[o.clave] = base
        if visibles:
            for k, v in visibles.items():
                self.visibles[k] = bool(v)

    # -- construcción ------------------------------------------------------
    def _registrar(self, ocg):
        self._por_clave[ocg.clave] = ocg
        if ocg.dic:
            self._por_id[id(ocg.dic)] = ocg
        if ocg.nombre is not None and ocg.nombre not in self._por_nombre:
            self._por_nombre[ocg.nombre] = ocg

    def _activar_rb(self, clave, solo_existentes=False):
        """Pone visible ``clave`` y apaga los demás OCGs de su grupo RB."""
        if solo_existentes and clave not in self.visibles:
            return
        self.visibles[clave] = True
        for grupo in (getattr(self.config, 'rbgroups', ()) or ()):
            if clave in grupo:
                for otra in grupo:
                    if otra != clave and (not solo_existentes or
                                          otra in self.visibles):
                        self.visibles[otra] = False

    def _aplicar_uso_en_visibles(self, evento='View', zoom=None,
                                 categorias=None):
        """Aplica ``/Usage`` (View/Print/Export/Zoom/Category) a visibles."""
        for o in self.ocgs:
            cats = _categorias_uso(o.uso)
            if categorias is not None and cats and not (
                    set(cats) & set(categorias)):
                self.visibles[o.clave] = False
                continue
            dec = _ocg_uso_evento(o.uso, evento, zoom)
            if dec is False:
                self.visibles[o.clave] = False
            elif dec is True:
                self._activar_rb(o.clave)

    def _reiniciar_estado(self, aplicar_uso=True, evento='View', zoom=None,
                          categorias=None):
        """Recalcula el estado inicial: BaseState, OFF, ON, RBGroups y uso."""
        base = (getattr(self.config, 'base_state', 'ON') != 'OFF')
        self.visibles = {}
        for o in self.ocgs:
            self.visibles[o.clave] = base
        for k in (getattr(self.config, 'off', ()) or ()):
            self.visibles[k] = False
        for k in (getattr(self.config, 'on', ()) or ()):
            if k in self.visibles or k in self._por_clave:
                self._activar_rb(k, solo_existentes=True)
            else:
                # clave ajena a /OCGs: se conserva como estado suelto
                self.visibles[k] = True
        if aplicar_uso:
            self._aplicar_uso_en_visibles(evento, zoom, categorias)
        self.evento = evento
        self.zoom = zoom
        self.categorias_activas = categorias
        return self

    def esta_bloqueado(self, ocg):
        """True si el OCG está en ``/D /Locked`` (no debe alternarse)."""
        clave = self._clave_de(ocg)
        if clave is None:
            return False
        return clave in (getattr(self.config, 'locked', ()) or ())

    def para_evento(self, evento='View', zoom=None, categorias=None):
        """Devuelve una copia con la visibilidad recalculada para un evento.

        ``evento`` es ``'View'``, ``'Print'`` o ``'Export'``; ``zoom`` es el
        porcentaje de zoom (p. ej. 100) para ``/Usage /Zoom``; ``categorias``
        filtra los OCGs con ``/Usage /Category`` cuando se indica.
        """
        copia = EstadoOCG(self.ocgs, self.config, {}, self.resolver)
        copia._reiniciar_estado(aplicar_uso=True, evento=evento, zoom=zoom,
                                categorias=categorias)
        return copia

    def aplicar_aplicaciones_uso(self, evento='View', categorias=None):
        """Aplica ``/D /AS``: activa los OCGs de las aplicaciones de uso
        cuyo ``/Event`` coincide y cuya ``/Category`` intersecciona con
        ``categorias`` (si se da)."""
        for app in (getattr(self.config, 'as_aplicaciones', ()) or ()):
            if str(app.get('evento', 'View')) != str(evento):
                continue
            cats = app.get('categorias') or ()
            if categorias is not None and cats and not (
                    set(cats) & set(categorias)):
                continue
            for clave in app.get('ocgs', ()):
                if clave in self._por_clave:
                    self._activar_rb(clave, solo_existentes=True)
        return self

    def uso_de(self, ocg):
        """Diccionario ``/Usage`` normalizado de un OCG (o None)."""
        clave = self._clave_de(ocg)
        o = self._por_clave.get(clave)
        return o.uso if o is not None else None

    @classmethod
    def sin_capas(cls, resolver=None):
        """Estado sin OCGs: todo el contenido es visible."""
        return cls([], ConfigOCG(), {}, resolver)

    @classmethod
    def desde_pdf(cls, datos, intento=None):
        """Construye el estado desde los bytes completos de un PDF."""
        if ResolvedorRecursos is None:
            raise RuntimeError('pdfparse.ResolvedorRecursos no está disponible')
        res = ResolvedorRecursos(bytes(datos))
        return cls.desde_resolvedor(res, intento=intento)

    @classmethod
    def desde_resolvedor(cls, resolver, intento=None):
        """Construye el estado con un ``ResolvedorRecursos`` ya creado."""
        cat = {}
        try:
            root = resolver.resolver(resolver.trailer.get('Root'))
            cat = resolver.diccionario(root) or {}
        except Exception:
            cat = {}
        if not cat:
            for _num, val in getattr(resolver, 'objetos', {}).items():
                d = _dic_de(val)
                if d.get('Type') == 'Catalog':
                    cat = d
                    break
        return cls.desde_catalogo(cat, resolver, intento=intento)

    @classmethod
    def desde_catalogo(cls, catalogo, resolver=None, intento=None):
        """Construye el estado desde el diccionario del catálogo."""
        cat = _dic_de(catalogo, resolver)
        raw = cat.get('OCProperties') if isinstance(cat, dict) else None
        if raw is None:
            return cls.sin_capas(resolver)
        ocprops = _resolver_simple(raw, resolver) if _es_referencia(raw) else raw
        if ocprops is None:
            return cls.sin_capas(resolver)
        return cls.desde_ocproperties(ocprops, resolver, intento=intento)

    @classmethod
    def desde_ocproperties(cls, ocprops, resolver=None, intento=None):
        """Construye el estado desde el diccionario ``/OCProperties``."""
        op = _dic_de(ocprops, resolver)
        if not op:
            return cls.sin_capas(resolver)
        raw_ocgs = op.get('OCGs')
        raw_ocgs = _resolver_simple(raw_ocgs, resolver)
        if not isinstance(raw_ocgs, (list, tuple)):
            raw_ocgs = []
        ocgs = []
        vistos = set()
        for item in raw_ocgs:
            clave, dic, ref = _identidad_ocg(item, resolver)
            if clave in vistos:
                continue
            vistos.add(clave)
            nombre = None
            if isinstance(dic, dict) and 'Name' in dic:
                nombre = _texto_pdf(_resolver_simple(dic.get('Name'), resolver))
            intento_ocg = _normalizar_intento(
                dic.get('Intent') if isinstance(dic, dict) else None)
            uso_ocg = (_leer_uso(dic.get('Usage'), resolver)
                       if isinstance(dic, dict) and 'Usage' in dic else None)
            ocgs.append(OCG(clave, nombre=nombre, intento=intento_ocg,
                            dic=dic if isinstance(dic, dict) else {}, ref=ref,
                            uso=uso_ocg))
        config = ConfigOCG()
        raw_d = op.get('D')
        d = _dic_de(raw_d, resolver) if raw_d is not None else {}
        config.dic = d
        if isinstance(d, dict):
            config.nombre = _texto_pdf(_resolver_simple(d.get('Name'), resolver))
            bs = _texto_pdf(_resolver_simple(d.get('BaseState'), resolver))
            config.base_state = 'OFF' if bs == 'OFF' else 'ON'
            config.intento = _normalizar_intento(d.get('Intent'))
            config.list_mode = _texto_pdf(_resolver_simple(d.get('ListMode'),
                                                          resolver))
            config.as_usage = _resolver_simple(d.get('AS'), resolver)
            config.as_aplicaciones = _leer_aplicaciones_uso(
                config.as_usage, resolver)
            rbg = _resolver_simple(d.get('RBGroups'), resolver)
            config.rbgroups = tuple(
                tuple(_clave_item(x, resolver) for x in (arr or []))
                for arr in (rbg if isinstance(rbg, (list, tuple)) else []))
            config.locked = tuple(_claves_lista(d.get('Locked'), resolver))
            # claves /ON y /OFF (se conservan también si no están en /OCGs)
            on_claves = _claves_lista(d.get('ON'), resolver)
            off_claves = _claves_lista(d.get('OFF'), resolver)
            config.on = tuple(on_claves)
            config.off = tuple(off_claves)
            # /Configs: configuraciones alternativas con nombre opcional; se
            # guardan como diccionarios para poder activarlas por nombre.
            raw_cfgs = _resolver_simple(op.get('Configs'), resolver)
            if isinstance(raw_cfgs, (list, tuple)):
                for i, rc in enumerate(raw_cfgs):
                    cd = _dic_de(rc, resolver)
                    if not cd:
                        continue
                    nm = _texto_pdf(_resolver_simple(cd.get('Name'),
                                                      resolver))
                    clave = nm if nm else ('config', i)
                    config.configs[clave] = cd
        else:
            on_claves, off_claves = [], []
        estado = cls(ocgs, config, {}, resolver)
        # BaseState -> OFF -> ON (si una clave aparece en las dos listas, ON
        # gana; es una situación inválida en PDFs reales y queda documentada).
        # Después se aplican /RBGroups (un sólo OCG ON por grupo), /Locked
        # (sólo afecta a cambios de usuario posteriores) y /Usage /View.
        estado._reiniciar_estado(aplicar_uso=True)
        # orden jerárquico /Order
        if isinstance(d, dict):
            raw_order = d.get('Order')
            if raw_order is not None:
                config.order = estado._mapear_order(
                    _resolver_simple(raw_order, resolver))
        return estado

    # -- consulta de OCGs --------------------------------------------------
    def ocg_por_nombre(self, nombre):
        """Devuelve el primer ``OCG`` con ese nombre o None."""
        if isinstance(nombre, bytes):
            nombre = _texto_pdf(nombre)
        return self._por_nombre.get(str(nombre))

    def ocg_por_clave(self, clave):
        return self._por_clave.get(clave)

    def _clave_de(self, obj):
        """Clave de estado para OCG/clave/referencia/dict/nombre."""
        if isinstance(obj, OCG):
            return obj.clave
        if isinstance(obj, tuple):
            return obj if obj in self.visibles or obj in self._por_clave else None
        if isinstance(obj, str):
            o = self.ocg_por_nombre(obj)
            if o is not None:
                return o.clave
            # permite pasar la representación de la clave ('ref'...) no
            return None
        if _es_referencia(obj):
            clave = _clave_ref(obj)
            if clave in self._por_clave or clave in self.visibles:
                return clave
            res = self._resolver_uno(obj)
            if isinstance(res, dict) and id(res) in self._por_id:
                return self._por_id[id(res)].clave
            return clave
        if isinstance(obj, dict):
            o = self._por_id.get(id(obj))
            if o is not None:
                return o.clave
            nombre = obj.get('Name')
            if nombre is not None:
                o = self.ocg_por_nombre(_texto_pdf(_resolver_simple(nombre,
                                                                   self.resolver)))
                if o is not None:
                    return o.clave
            return None
        return None

    def visible(self, ocg):
        """True si el OCG (objeto, clave, referencia, dict o nombre) está ON.

        Un objeto desconocido que no pertenece a ``/OCProperties`` se considera
        visible por política tolerante (el PDF podría referenciar un OCG no
        declarado en /OCGs).
        """
        clave = self._clave_de(ocg)
        if clave is None:
            return True
        return bool(self.visibles.get(clave, True))

    def es_visible(self, ocg):
        return self.visible(ocg)

    def fijar(self, ocg, visible, forzar=False):
        """Fija el estado de un OCG existente; lanza KeyError si no existe.

        Si el OCG está en ``/Locked`` no cambia su estado salvo ``forzar=True``
        (el bloqueo es para la interacción del usuario, no para el propio
        documento).  Al activar un OCG se desactivan los demás de su
        ``/RBGroups``.
        """
        clave = self._clave_de(ocg)
        if clave is None or (clave not in self.visibles and
                             clave not in self._por_clave):
            raise KeyError('OCG desconocido: %r' % (ocg,))
        if self.esta_bloqueado(clave) and not forzar:
            return bool(self.visibles.get(clave, True))
        if visible:
            self._activar_rb(clave, solo_existentes=True)
        else:
            self.visibles[clave] = False
        return bool(self.visibles.get(clave, bool(visible)))

    def mostrar(self, ocg, forzar=False):
        return self.fijar(ocg, True, forzar=forzar)

    def ocultar(self, ocg, forzar=False):
        return self.fijar(ocg, False, forzar=forzar)

    def alternar(self, ocg, forzar=False):
        return self.fijar(ocg, not self.visible(ocg), forzar=forzar)

    def estado_por_nombre(self):
        """Dict ``nombre -> bool`` (útil para depurar/tests)."""
        return {o.nombre: self.visible(o) for o in self.ocgs if o.nombre is not None}

    # -- resolución y evaluación de propiedades / OCMD --------------------
    def _resolver_uno(self, obj):
        return _resolver_simple(obj, self.resolver)

    def _evaluar_ocg_dict(self, dic, nombre=None, prof=0):
        if not isinstance(dic, dict):
            return None
        if id(dic) in self._por_id:
            return self.visible(self._por_id[id(dic)])
        if nombre is None and 'Name' in dic:
            raw = self._resolver_uno(dic.get('Name'))
            nombre = _texto_pdf(raw)
        if nombre is not None:
            o = self.ocg_por_nombre(nombre)
            if o is not None:
                return self.visible(o)
        return None

    def _evaluar_ve(self, ve, recursos=None, propiedades=None, prof=0):
        """Evalúa una expresión de visibilidad ``[/And ...]``, ``[/Or ...]``,
        ``[/Not x]``; las hojas son OCGs o referencias."""
        if prof > 32:
            return True
        ve = self._resolver_uno(ve)
        if not isinstance(ve, (list, tuple)):
            return self._evaluar(ve, recursos, propiedades, prof + 1)
        if not ve:
            return True
        op = _texto_pdf(self._resolver_uno(ve[0]))
        if isinstance(op, str):
            op = op.lstrip('/')
        operandos = ve[1:]
        if op == 'Not':
            if not operandos:
                return True
            return not self._evaluar_ve(operandos[0], recursos, propiedades,
                                        prof + 1)
        vals = [self._evaluar_ve(x, recursos, propiedades, prof + 1)
                for x in operandos]
        if op == 'And':
            return all(vals)
        if op == 'Or':
            return any(vals)
        if op == 'OCG' or op == 'OCMD':
            return self._evaluar(ve, recursos, propiedades, prof + 1)
        # operador desconocido: tratar como OCG/expresión directa si es único
        if len(ve) == 2 and op not in ('And', 'Or', 'Not'):
            return self._evaluar(ve[1], recursos, propiedades, prof + 1)
        return True

    def _evaluar_ocmd(self, dic, recursos=None, propiedades=None, prof=0):
        if prof > 32 or not isinstance(dic, dict):
            return True
        uso = (_leer_uso(dic.get('Usage'), self.resolver)
               if 'Usage' in dic else None)
        if uso is not None:
            dec = _ocg_uso_evento(uso, self.evento, self.zoom)
            if dec is not None:
                return dec
        if 'VE' in dic:
            ve = self._resolver_uno(dic.get('VE'))
            if ve is not None:
                return self._evaluar_ve(ve, recursos, propiedades, prof + 1)
        raw_ocgs = self._resolver_uno(dic.get('OCGs'))
        if raw_ocgs is None:
            return True
        if not isinstance(raw_ocgs, (list, tuple)):
            raw_ocgs = [raw_ocgs]
        vals = [self._evaluar(x, recursos, propiedades, prof + 1)
                for x in raw_ocgs]
        p = self._resolver_uno(dic.get('P', POLITICA_DEFECTO))
        p = _texto_pdf(p) or POLITICA_DEFECTO
        if p == 'AllOn':
            return all(vals)
        if p == 'AnyOff':
            return any(not v for v in vals)
        if p == 'AllOff':
            return all(not v for v in vals)
        # 'AllAny' no existe en ISO 32000 (es una confusión con AnyOn/AllOn);
        # cualquier política desconocida se trata como AnyOn (la de defecto).
        # AnyOn (por defecto): al menos un OCG visible
        return any(vals)

    def _evaluar(self, obj, recursos=None, propiedades=None, prof=0):
        """Evalúa una propiedad OC: OCG, referencia, OCMD o nombre."""
        if prof > 32:
            return True
        if _es_referencia(obj):
            clave = _clave_ref(obj)
            if clave in self._por_clave or clave in self.visibles:
                if clave in self._por_clave:
                    return self.visible(self._por_clave[clave])
                return bool(self.visibles.get(clave, True))
            res = self._resolver_uno(obj)
            if res is None:
                return True
            return self._evaluar(res, recursos, propiedades, prof + 1)
        if isinstance(obj, dict):
            o = self._por_id.get(id(obj))
            if o is not None:
                return self.visible(o)
            tipo = _texto_pdf(self._resolver_uno(obj.get('Type')))
            if tipo == 'OCMD' or 'OCGs' in obj or 'VE' in obj:
                return self._evaluar_ocmd(obj, recursos, propiedades, prof + 1)
            if 'OC' in obj:
                # Diccionario de propiedad de marcado con /OC: puede ser un
                # nombre de /Resources /Properties o un OCG/OCMD directo.
                v = obj.get('OC')
                if isinstance(v, str):
                    return self._decidir_nombre(v, recursos, propiedades, prof + 1)
                return self._evaluar(v, recursos, propiedades, prof + 1)
            v = self._evaluar_ocg_dict(obj, prof=prof)
            if v is not None:
                return v
            return True
        if isinstance(obj, str):
            # Un nombre suelto se interpreta como nombre de propiedad en
            # /Resources /Properties (útil para dicts /OC /Capa).
            return self._decidir_nombre(obj, recursos, propiedades, prof + 1)
        if isinstance(obj, (bytes, bytearray)):
            return self._decidir_nombre(_texto_pdf(obj), recursos, propiedades,
                                        prof + 1)
        if isinstance(obj, (list, tuple)):
            # Array de OCGs fuera de OCMD: política AnyOn razonable
            vals = [self._evaluar(x, recursos, propiedades, prof + 1)
                    for x in obj]
            return any(vals) if vals else True
        return True

    def _mapa_propiedades(self, recursos=None, propiedades=None):
        """Devuelve el diccionario /Properties crudo (sin resolver valores)."""
        if propiedades is not None:
            p = propiedades
            if _es_referencia(p):
                p = self._resolver_uno(p)
            if isinstance(p, dict):
                return p
            return {}
        if recursos is None:
            return {}
        rec = recursos
        if _es_referencia(rec):
            rec = self._resolver_uno(rec)
        rec = _dic_de(rec, self.resolver) if not isinstance(rec, dict) else rec
        if not isinstance(rec, dict):
            return {}
        raw = rec.get('Properties')
        if raw is None:
            return {}
        raw = self._resolver_uno(raw) if _es_referencia(raw) else raw
        if raw is not None and not isinstance(raw, dict):
            raw = _dic_de(raw, self.resolver)
        return raw if isinstance(raw, dict) else {}

    def _lookup_raw(self, nombre, recursos=None, propiedades=None):
        mapa = self._mapa_propiedades(recursos, propiedades)
        if nombre in mapa:
            return mapa[nombre]
        for k, v in mapa.items():
            if str(k) == str(nombre):
                return v
        return None

    def _decidir_nombre(self, nombre, recursos=None, propiedades=None, prof=0):
        raw = self._lookup_raw(nombre, recursos, propiedades)
        if raw is None:
            return True
        return self._evaluar(raw, recursos, propiedades, prof + 1)

    def decidir_propiedad(self, prop, recursos=None, propiedades=None):
        """Evalúa el operando de propiedad de un ``BDC``.

        ``prop`` puede ser:
          - un nombre ``str`` (p. ej. ``/Capa`` de ``/OC /Capa BDC``), que se
            busca en ``/Resources /Properties`` (o en ``propiedades``);
          - un diccionario de content stream (``<< /OC /Capa >>``,
            ``<< /OCGs [...] /P /AllOn >>`` o ``<< /VE [...] >>``);
          - una referencia/dict OCG/OCMD directo.
        """
        if isinstance(prop, str):
            return self._decidir_nombre(prop, recursos, propiedades)
        if isinstance(prop, dict):
            if 'OC' in prop:
                v = prop.get('OC')
                if isinstance(v, str):
                    return self._decidir_nombre(v, recursos, propiedades)
                return self._evaluar(v, recursos, propiedades, 0)
            if (prop.get('Type') == 'OCMD' or
                    'OCGs' in prop or 'VE' in prop):
                return self._evaluar_ocmd(prop, recursos, propiedades, 0)
            return True
        return self._evaluar(prop, recursos, propiedades, 0)

    def decidir_bdc(self, prop, tag=None, recursos=None, propiedades=None):
        """Decide si un ``BDC`` con etiqueta ``tag`` y propiedad ``prop`` es visible.

        Solo se evalúan las etiquetas ``/OC`` o las propiedades que contienen
        una entrada ``/OC``, ``/OCGs`` o ``/VE`` (las demás, como ``/Span`` o
        ``/P``, son contenido normal y siempre visibles).
        """
        if tag is not None and str(tag) != 'OC':
            if not (isinstance(prop, dict) and
                    ('OC' in prop or 'OCGs' in prop or 'VE' in prop or
                     prop.get('Type') == 'OCMD')):
                return True
        return self.decidir_propiedad(prop, recursos, propiedades)

    # -- XObjects / Formularios -------------------------------------------
    def _lookup_recurso(self, recursos, tipo, nombre):
        """Devuelve el valor CRUDO (p. ej. ReferenciaPDF) de recursos[tipo][nombre]."""
        rec = recursos
        if _es_referencia(rec):
            rec = self._resolver_uno(rec)
        if not isinstance(rec, dict):
            rec = _dic_de(rec, self.resolver)
        if not isinstance(rec, dict):
            return None
        sub = rec.get(tipo)
        if _es_referencia(sub):
            sub = self._resolver_uno(sub)
        if not isinstance(sub, dict):
            sub = _dic_de(sub, self.resolver)
        if not isinstance(sub, dict):
            return None
        if nombre in sub:
            return sub[nombre]
        for k, v in sub.items():
            if str(k) == str(nombre):
                return v
        return None

    def recursos_formulario(self, form, recursos_padre=None):
        """Recursos efectivos de un Form: los propios o los heredados del padre."""
        dic = _dic_de(form, self.resolver)
        if isinstance(dic, dict) and 'Resources' in dic:
            raw = dic.get('Resources')
            if isinstance(raw, dict):
                return raw
            res = self._resolver_uno(raw) if _es_referencia(raw) else raw
            if res is not None:
                return res
        return recursos_padre

    def formulario_visible(self, form):
        """True si el Form XObject (o XObject) no tiene un /OC oculto."""
        dic = _dic_de(form, self.resolver)
        if not isinstance(dic, dict) or 'OC' not in dic:
            return True
        return self._evaluar(dic.get('OC'), None, None, 0)

    # Un XObject Imagen con /OC sigue la misma regla que un Form.
    def xobject_visible(self, xobj):
        return self.formulario_visible(xobj)

    def imagen_visible(self, imagen):
        return self.formulario_visible(imagen)

    def anotacion_visible(self, anot, recursos=None):
        """True si la anotación no tiene /OC o éste es visible."""
        dic = _dic_de(anot, self.resolver)
        if not isinstance(dic, dict) or 'OC' not in dic:
            return True
        return bool(self._evaluar(dic.get('OC'), recursos, None, 0))

    def filtrar_anotaciones(self, anotaciones, recursos=None):
        """Lista de anotaciones visibles según /OC."""
        out = []
        for a in (anotaciones or []):
            obj = self._resolver_uno(a) if _es_referencia(a) else a
            if self.anotacion_visible(obj, recursos):
                out.append(a)
        return out

    def _do_oculto(self, nombre, recursos=None, propiedades=None):
        raw = self._lookup_recurso(recursos, 'XObject', nombre)
        if raw is None:
            return False
        res = self._resolver_uno(raw) if _es_referencia(raw) else raw
        dic = _dic_de(res, self.resolver)
        if not dic or 'OC' not in dic:
            return False
        # La propiedad /OC de un XObject es un OCG/OCMD directo (no un nombre
        # de /Properties); se evalúa con el estado actual.
        return not self._evaluar(dic.get('OC'), recursos, propiedades, 0)

    def filtrar_formulario(self, form, recursos_padre=None, profundidad=0,
                           max_profundidad=16, **kw):
        """Contenido filtrado de un Form XObject respetando su ``/OC`` y recursos.

        - Si el diccionario del Form tiene ``/OC`` oculto, devuelve ``b''``.
        - Usa los ``/Resources`` propios del Form; si no existen, hereda
          ``recursos_padre`` (página o Form llamador).
        - El content stream resultante se filtra con ``self.filtrar``; los
          ``/Do`` a Forms con ``/OC`` oculto también se omiten.
        """
        if profundidad > max_profundidad:
            return b''
        dic = _dic_de(form, self.resolver)
        if not dic:
            return b''
        if not self.formulario_visible(dic):
            return b''
        recursos = self.recursos_formulario(dic, recursos_padre)
        datos = _datos_stream_obj(form, self.resolver)
        if not datos and isinstance(form, dict):
            datos = _datos_stream_obj(dic, self.resolver)
        return self.filtrar(datos, recursos=recursos, **kw)

    # -- filtrado de content streams --------------------------------------
    def filtrar(self, datos, recursos=None, propiedades=None,
                eventos=None, omitir_forms_ocultos=True,
                omitir_artefactos=False, artefactos_tipos=None):
        """Devuelve el content stream ``datos`` sin el contenido de capas ocultas.

        Args:
            datos: bytes (o str latin-1) del content stream.
            recursos: diccionario ``/Resources`` (crudo o resuelto) donde está
                ``/Properties``; puede ser None si no hay nombres de propiedad.
            propiedades: diccionario ``/Properties`` explícito (alternativa a
                ``recursos``); sus valores se dejan crudos (referencias incl.).
            eventos: si es una lista, se añaden dicts con cada ``BMC``, ``BDC``
                y ``EMC``: ``tipo``, ``etiqueta``, ``visible``, ``inicio``,
                ``fin``, ``artefacto`` y (en BDC) ``propiedad``.
            omitir_forms_ocultos: si True, omite también los operadores
                ``/Nombre Do`` cuyo XObject tenga ``/OC`` oculto.
            omitir_artefactos: si True, elimina también los bloques marcados
                ``/Artifact`` (opcionalmente sólo los de ``artefactos_tipos``,
                p. ej. ``('Watermark',)``).  Por defecto False: ISO 32000 los
                considera artefactos de composición, no contenido lógico, pero
                los visores normalmente los pintan.
            artefactos_tipos: colección de tipos de artefacto a omitir
                (``Pagination``, ``Layout``, ``Page``, ``Background``,
                ``Watermark``) o None para todos.

        Returns:
            bytes del contenido visible.  Los bloques ocultos se eliminan desde
            el primer operando del ``BDC``/``BMC`` hasta el ``EMC`` emparejado,
            incluyendo el operador de apertura y el ``EMC``.
        """
        if isinstance(datos, str):
            datos = datos.encode('latin-1')
        d = bytes(datos)
        lex = _LexerContenido(d)
        out = bytearray()
        segmento = 0              # inicio del siguiente tramo visible pendiente
        pila_mc = []              # [(etiqueta, efectivo_visible, artefacto)]
        en_oculto = False
        nivel_oculto = 0
        pila_ops = []
        tipos_art = (None if artefactos_tipos is None
                     else set(str(t) for t in artefactos_tipos))

        def registrar(op, etiqueta, efectivo, ini, fin, prop=None,
                      artefacto=False):
            if eventos is None:
                return
            ev = {'tipo': op, 'etiqueta': etiqueta, 'visible': efectivo,
                  'inicio': ini, 'fin': fin, 'artefacto': bool(artefacto)}
            if prop is not None:
                ev['propiedad'] = prop
            eventos.append(ev)

        def es_artefacto_oculto(etiqueta, prop):
            if not omitir_artefactos or str(etiqueta) != 'Artifact':
                return False
            if tipos_art is None:
                return True
            tipo = 'Pagination'
            if isinstance(prop, dict):
                t = prop.get('Type')
                if isinstance(t, str) and t:
                    tipo = t
            return tipo in tipos_art

        while True:
            tok = lex.token()
            if tok.tipo == 'eof':
                break
            if tok.tipo == 'op':
                op = tok.valor
                if op == 'BI':
                    # Imagen inline: se salta tal cual (no es marcado OC).
                    lex.i = _saltar_imagen_inline(d, lex.i)
                    lex.push.clear()
                    pila_ops = []
                    continue
                op_ini = pila_ops[0].ini if pila_ops else tok.ini
                op_fin = tok.fin
                if op == 'BMC':
                    etiqueta = pila_ops[0].valor if pila_ops else None
                    padre = pila_mc[-1][1] if pila_mc else True
                    art = str(etiqueta) == 'Artifact'
                    local = True
                    if art and omitir_artefactos and (
                            tipos_art is None or 'Pagination' in tipos_art):
                        local = False
                    efectivo = bool(padre and local)
                    pila_mc.append((etiqueta, efectivo, art))
                    registrar('BMC', etiqueta, efectivo, op_ini, op_fin,
                              artefacto=art)
                    if not efectivo and not en_oculto:
                        out += d[segmento:op_ini]
                        en_oculto = True
                        nivel_oculto = len(pila_mc)
                elif op == 'BDC':
                    etiqueta = prop = None
                    if len(pila_ops) >= 2:
                        etiqueta = pila_ops[-2].valor
                        prop = pila_ops[-1].valor
                    elif len(pila_ops) == 1:
                        prop = pila_ops[-1].valor
                    padre = pila_mc[-1][1] if pila_mc else True
                    art = str(etiqueta) == 'Artifact'
                    try:
                        local = self.decidir_bdc(prop, tag=etiqueta,
                                                 recursos=recursos,
                                                 propiedades=propiedades)
                    except Exception:
                        local = True
                    if es_artefacto_oculto(etiqueta, prop):
                        local = False
                    efectivo = bool(padre and local)
                    pila_mc.append((etiqueta, efectivo, art))
                    registrar('BDC', etiqueta, efectivo, op_ini, op_fin,
                              prop, artefacto=art)
                    if not efectivo and not en_oculto:
                        out += d[segmento:op_ini]
                        en_oculto = True
                        nivel_oculto = len(pila_mc)
                elif op == 'EMC':
                    if pila_mc:
                        etiqueta = pila_mc[-1][0]
                        art = pila_mc[-1][2]
                        pila_mc.pop()
                        if en_oculto and len(pila_mc) < nivel_oculto:
                            segmento = op_fin
                            en_oculto = False
                        efectivo = pila_mc[-1][1] if pila_mc else True
                        registrar('EMC', etiqueta, efectivo, op_ini, op_fin,
                                  artefacto=art)
                else:
                    if not en_oculto and op == 'Do' and omitir_forms_ocultos \
                            and pila_ops:
                        nombre = pila_ops[-1].valor
                        if isinstance(nombre, str):
                            try:
                                oculto = self._do_oculto(nombre, recursos,
                                                         propiedades)
                            except Exception:
                                oculto = False
                            if oculto:
                                out += d[segmento:op_ini]
                                segmento = op_fin
                pila_ops = []
                if tok.valor == 'BI':
                    continue
            else:
                v = _parsear_valor(lex, tok)
                pila_ops.append(v)
        if not en_oculto:
            out += d[segmento:]
        return bytes(out)

    def filtrar_contenido(self, datos, recursos=None, propiedades=None,
                          eventos=None, **kw):
        """Alias de ``filtrar`` (nombre explícito para documentación)."""
        return self.filtrar(datos, recursos=recursos, propiedades=propiedades,
                            eventos=eventos, **kw)

    # -- comodidades de página --------------------------------------------
    def recursos_pagina(self, pagina=1):
        if self.resolver is not None and hasattr(self.resolver, 'recursos_pagina'):
            return self.resolver.recursos_pagina(pagina)
        return {}

    def filtrar_pagina(self, pagina=1, **kw):
        """Filtra el contenido de la página ``pagina`` (1-indexada)."""
        if self.resolver is None:
            raise RuntimeError('se necesita resolver para filtrar_pagina')
        pags = self.resolver.paginas()
        if not (1 <= int(pagina) <= len(pags)):
            return b''
        nodo, heredero = pags[int(pagina) - 1]
        recursos = heredero.get('Resources', nodo.get('Resources'))
        raw = nodo.get('Contents')
        raw = _resolver_simple(raw, self.resolver) if _es_referencia(raw) else raw
        trozos = []
        if isinstance(raw, (list, tuple)):
            for item in raw:
                obj = _resolver_simple(item, self.resolver) if _es_referencia(item) else item
                trozos.append(_datos_stream_obj(obj, self.resolver))
        elif raw is not None:
            obj = _resolver_simple(raw, self.resolver) if _es_referencia(raw) else raw
            trozos.append(_datos_stream_obj(obj, self.resolver))
        datos = b''.join(trozos)
        return self.filtrar(datos, recursos=recursos, **kw)

    # -- helpers internos de parseo ---------------------------------------
    def _mapear_order(self, item, prof=0):
        if prof > 32:
            return item
        if isinstance(item, (list, tuple)):
            return [self._mapear_order(x, prof + 1) for x in item]
        if _es_referencia(item):
            clave = _clave_ref(item)
            if clave in self._por_clave:
                return self._por_clave[clave]
            res = self._resolver_uno(item)
            if isinstance(res, dict) and id(res) in self._por_id:
                return self._por_id[id(res)]
            return clave
        if isinstance(item, dict):
            o = self._por_id.get(id(item))
            if o is not None:
                return o
            clave, dic, _ref = _identidad_ocg(item, self.resolver)
            if clave in self._por_clave:
                return self._por_clave[clave]
            return _texto_pdf(item.get('Name')) if 'Name' in item else item
        if isinstance(item, (bytes, bytearray)):
            return _texto_pdf(item)
        return item


# ---------------------------------------------------------------------------
# Helpers de parseo de claves /Order, ON/OFF y OCGs
# ---------------------------------------------------------------------------

def _identidad_ocg(item, resolver=None):
    """Devuelve (clave, dic_resuelto, ref) para un elemento de /OCGs o /ON."""
    ref = None
    if _es_referencia(item):
        ref = item
        clave = _clave_ref(item)
        dic = _dic_de(_resolver_simple(item, resolver), resolver)
        return clave, dic, ref
    if isinstance(item, (dict, StreamPDF)) or hasattr(item, 'dic'):
        dic = _dic_de(item, resolver)
        return ('obj', id(dic)), dic, None
    return ('val', repr(item)), {}, None


def _clave_item(item, resolver=None):
    clave, _dic, _ref = _identidad_ocg(item, resolver)
    return clave


def _claves_lista(raw, resolver=None):
    raw = _resolver_simple(raw, resolver) if _es_referencia(raw) else raw
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raw = [raw]
    return [_clave_item(x, resolver) for x in raw]


def cargar_ocproperties(datos):
    """Atajo: ``EstadoOCG.desde_pdf(datos)``."""
    return EstadoOCG.desde_pdf(datos)


def filtro_ocg(datos, recursos, estado, eventos=None):
    """Atajo funcional: filtra un content stream con un ``EstadoOCG`` dado."""
    return estado.filtrar(datos, recursos=recursos, eventos=eventos)


# ---------------------------------------------------------------------------
# Integración Brainfuck: celdas y emisores de la pila de marcado
# ---------------------------------------------------------------------------

def celdas_desde_base(base=200):
    """Mapa ``nombre -> dirección`` contiguo para pruebas con ``bfasm.BF``."""
    return {n: base + i for i, n in enumerate(CELDAS_OCG)}


def reservar_celdas_parser(parser):
    """Reserva las celdas OCG en un ``pdfparse.Parser`` y devuelve el mapa.

    Uso en ``PDF``/``lector.py``::

        import ocg
        mias = ocg.reservar_celdas_parser(pars)
        # o bien, para que el Parser las cree siempre:
        #   en Parser.definir_celdas: nombres += list(ocg.CELDAS_OCG)
    """
    celdas = {}
    for nombre in CELDAS_OCG:
        if nombre in parser.c:
            celdas[nombre] = parser.c[nombre]
        else:
            celdas[nombre] = parser.nueva(nombre)
    return celdas


class IntegracionOCGBF:
    """Máquina de estados BF de la pila de marcado opcional (BMC/BDC/EMC).

    Emite Brainfuck puro con ``bfasm.BF`` sobre las celdas ``celdas`` (mapa de
    ``celdas_desde_base`` o ``reservar_celdas_parser``).  El contrato es el
    mismo que sigue el filtro Python ``EstadoOCG.filtrar``:

      - ``emitir_bmc_bf``: incrementa ``OCG_PILA``;
      - ``emitir_bdc_bf``: el llamador pone en ``visible_local`` (celda o bool)
        si la propiedad OC es visible y en ``es_oc`` (celda/None/bool) si la
        etiqueta del BDC es ``/OC``; si estamos fuera de un bloque oculto y la
        etiqueta es OC con propiedad oculta, marca ``OCG_OCULTO=1`` y guarda
        ``OCG_NIVEL = OCG_PILA + 1``; después incrementa ``OCG_PILA``;
      - ``emitir_emc_bf``: si la pila no está vacía y ``OCG_OCULTO`` está a 1
        con ``OCG_PILA == OCG_NIVEL``, apaga ``OCG_OCULTO``; decrementa la pila;
      - el bucle de contenido consulta ``OCG_OCULTO`` con
        ``emitir_si_visible_bf`` / ``emitir_copiar_oculto_bf``: si vale 1 debe
        descartar los operadores de pintado (y sus operandos) hasta el EMC que
        cierre el nivel oculto; los operadores de estado no se emiten al
        bucle de geometría.

    Esto cubre la parte de pila/estado del lector BF.  El hookup de runtime
    (parseo BF de /OCProperties, resolucion de /Properties y /OC en Forms,
    tokenizador BMC/BDC/EMC y salto de contenido oculto) vive en
    ``pdfparse.py``/``lector.py``; ver ``OCG.md`` §4.2.  El filtrado Python
    de este modulo se conserva para los descriptores de ``lector.py``.
    """

    def __init__(self, celdas=None):
        self.c = dict(celdas) if celdas is not None else celdas_desde_base()

    def _c(self, nombre):
        return self.c[nombre]

    def emitir_iniciar_bf(self, b, activo=1, base_on=1):
        c = self._c
        for n in CELDAS_OCG:
            b.clear(c(n))
        b.set(c('OCG_ACTIVO'), 1 if activo else 0)
        b.set(c('OCG_BASE_ON'), 1 if base_on else 0)
        b.set(c('OCG_VISIBLE'), 1)

    def emitir_bmc_bf(self, b):
        b.add(self._c('OCG_PILA'), 1)

    def emitir_bdc_bf(self, b, visible_local, es_oc=None):
        """Emite la apertura de un BDC.

        ``visible_local``: bool o celda (1 visible / 0 oculta).
        ``es_oc``: None/True (etiqueta /OC, se evalúa), False (otra etiqueta)
        o celda (se evalúa si es distinta de 0).
        """
        c = self._c
        T = [c('OCG_TMP%d' % i) for i in range(16)]
        pila, oculto, nivel = c('OCG_PILA'), c('OCG_OCULTO'), c('OCG_NIVEL')

        def abrir_oculto():
            # T4 = PILA + 1 ; NIVEL = T4
            b.clear(T[4])
            b.copy(pila, T[4], T[5])
            b.add(T[4], 1)
            b.clear(nivel)
            b.copy(T[4], nivel, T[5])
            b.set(oculto, 1)

        def decidir_visible():
            if isinstance(visible_local, bool):
                if not visible_local:
                    abrir_oculto()
            else:
                # if visible_local == 0: abrir_oculto()
                b.is_zero(visible_local, T[2], T[3])
                b.if_(T[2], abrir_oculto)

        def evaluar_etiqueta():
            # if es_oc celda != 0: decidir_visible()
            b.is_nonzero(es_oc, T[1], T[3])
            b.if_(T[1], decidir_visible)

        # solo si OCULTO == 0 (no se reabre un bloque oculto anidado)
        b.is_zero(oculto, T[0], T[6])
        def cuerpo_si_no_oculto():
            if es_oc is None or es_oc is True:
                decidir_visible()
            elif es_oc is False:
                pass
            else:
                evaluar_etiqueta()
        b.if_(T[0], cuerpo_si_no_oculto)
        b.add(pila, 1)

    def emitir_emc_bf(self, b):
        c = self._c
        T = [c('OCG_TMP%d' % i) for i in range(16)]
        pila, oculto, nivel = c('OCG_PILA'), c('OCG_OCULTO'), c('OCG_NIVEL')

        def hay_pila():
            # if OCULTO != 0:
            #   if PILA == NIVEL: OCULTO = 0
            def mirar_oculto():
                def comparar():
                    b.clear(T[0])
                    b.copy(pila, T[0], T[1])
                    b.sub_cell(T[0], nivel, T[1])
                    b.is_zero(T[0], T[2], T[3])
                    b.if_(T[2], lambda: b.clear(oculto))
                b.is_nonzero(oculto, T[7], T[8])
                b.if_(T[7], comparar)
            b.is_nonzero(pila, T[9], T[10])
            b.if_(T[9], lambda: (mirar_oculto(), b.sub(pila, 1)))

        b.is_nonzero(pila, T[11], T[12])
        b.if_(T[11], hay_pila)

    def emitir_copiar_oculto_bf(self, b, out):
        """Copia ``OCG_OCULTO`` (1 si capa oculta) en la celda ``out``."""
        b.clear(out)
        b.copy(self._c('OCG_OCULTO'), out, self._c('OCG_TMP15'))

    def emitir_si_visible_bf(self, b, cuerpo):
        """Ejecuta ``cuerpo()`` (BF) solo si ``OCG_OCULTO == 0``.

        ``cuerpo`` no debe escribir en ``OCG_TMP15``.
        """
        c = self._c
        b.if_zero(c('OCG_OCULTO'), cuerpo, c('OCG_TMP15'))

    def emitir_bdc_propiedad_bf(self, b, visible_local, es_oc=None):
        """Alias de ``emitir_bdc_bf``."""
        self.emitir_bdc_bf(b, visible_local, es_oc=es_oc)


# ---------------------------------------------------------------------------
# Alias y utilidades de módulo
# ---------------------------------------------------------------------------

def estado_ocg(datos_o_catalogo, resolver=None):
    """Construye un ``EstadoOCG`` desde PDF bytes, catálogo o /OCProperties."""
    if isinstance(datos_o_catalogo, (bytes, bytearray)):
        return EstadoOCG.desde_pdf(datos_o_catalogo)
    if isinstance(datos_o_catalogo, dict):
        if 'OCProperties' in datos_o_catalogo:
            return EstadoOCG.desde_catalogo(datos_o_catalogo, resolver)
        if 'OCGs' in datos_o_catalogo:
            return EstadoOCG.desde_ocproperties(datos_o_catalogo, resolver)
    if resolver is not None:
        return EstadoOCG.desde_resolvedor(resolver)
    raise TypeError('se esperaban bytes del PDF, catálogo, /OCProperties o resolver')
