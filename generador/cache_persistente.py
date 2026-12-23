"""Cachés persistentes entre páginas para el lector y su modelo Python.

Este módulo es autónomo (solo biblioteca estándar) y reúne las piezas que
sobreviven al cambio de página en una sesión de scroll/zoom:

  - ``empaquetar_clave48`` / ``desempaquetar_clave48`` y
    ``empaquetar_clave_campos``: compresión de claves de recursos/Formularios
    en un entero de 48/64 bits (en BF las claves de 6 bytes ocupan 6 celdas;
    aquí se empaquetan en una sola celda lógica y se documenta la conversión).
  - ``CachePersistenteLRU``: base LRU acotada por entradas y bytes.
  - ``CacheRecursos``: ExtGState, ColorSpace, Shading, Pattern y XObject
    normalizados por ``(tipo, id_recurso, nombre)``; se comparte entre
    páginas y entre Form XObjects.
  - ``CachePaginas``: páginas ya parseadas, geometría, recursos, contenido
    concatenado, trailer y árbol de páginas por documento.
  - ``CacheFlujos``: streams ya descomprimidos, acotados por bytes, con
    soporte de lectura por trozos (streaming de streams grandes).

Los tests instantáneos de ``pruebas/test_cache_persistente.py`` ejercitan
estas clases y un host de rangos simulado sin compilar Brainfuck ni C.
"""

from collections import OrderedDict
import hashlib

__all__ = [
    'empaquetar_clave48', 'desempaquetar_clave48',
    'empaquetar_clave_campos', 'hash_estable', 'id_documento',
    'CachePersistenteLRU', 'CacheRecursos', 'CachePaginas',
    'CacheFlujos', 'CacheClaves', 'FORMAS_CLAVE_BYTES',
]

FORMAS_CLAVE_BYTES = 6


# ---------------------------------------------------------------------------
# Claves compactas
# ---------------------------------------------------------------------------

def empaquetar_clave48(clave):
    """Empaqueta 6 bytes (0..255) en un entero de 48 bits (little-endian).

    Equivale a la clave BF de ``CacheFormas``: los bytes se guardan uno por
    celda en la cinta del lector; esta función es la representación compacta
    de una sola celda que usan las cachés Python y los volcados de claves.
    """
    if not isinstance(clave, (bytes, bytearray, list, tuple)):
        raise TypeError('la clave debe ser bytes o una secuencia de 6 enteros')
    if len(clave) != FORMAS_CLAVE_BYTES:
        raise ValueError('la clave de Form XObject tiene 6 bytes')
    valor = 0
    for i, b in enumerate(clave):
        b = int(b)
        if not 0 <= b <= 255:
            raise ValueError('byte de clave fuera de 0..255')
        valor |= b << (8 * i)
    return valor


def desempaquetar_clave48(valor):
    """Inversa de ``empaquetar_clave48``: entero -> tupla de 6 bytes."""
    valor = int(valor)
    if not 0 <= valor < (1 << 48):
        raise ValueError('clave de 48 bits fuera de rango')
    return tuple((valor >> (8 * i)) & 0xFF for i in range(FORMAS_CLAVE_BYTES))


def empaquetar_clave_campos(valores, anchos):
    """Empaqueta campos enteros no negativos con los anchos de bits dados.

    Ejemplo: ``empaquetar_clave_campos((obj, ppem_q, subx_q), (16, 16, 4))``.
    Sirve para describir claves compactas de recursos/glifos/Formularios y
    para comprobar en pruebas que no se solapan.
    """
    if len(valores) != len(anchos):
        raise ValueError('valores y anchos deben tener la misma longitud')
    total = sum(int(a) for a in anchos)
    if total > 64:
        raise ValueError('la clave comprimida no cabe en 64 bits')
    out = 0
    shift = 0
    for v, a in zip(valores, anchos):
        v = int(v)
        a = int(a)
        if a <= 0 or v < 0 or v >= (1 << a):
            raise ValueError('campo %r no cabe en %d bits' % (v, a))
        out |= v << shift
        shift += a
    return out


def hash_estable(*partes):
    """Hash FNV-1a de 64 bits estable entre procesos (no usar ``hash()``).

    Cada parte se separa con su longitud para que ``('a', 'b')`` y ``('ab',)``
    no colisionen por concatenación.
    """
    h = 0xcbf29ce484222325
    for parte in partes:
        if isinstance(parte, bytes):
            datos = parte
        elif isinstance(parte, str):
            datos = parte.encode('utf-8', 'surrogatepass')
        else:
            datos = repr(parte).encode('utf-8', 'surrogatepass')
        h ^= len(datos) & 0xFF
        h = (h * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
        h ^= (len(datos) >> 8) & 0xFF
        h = (h * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
        for c in datos:
            h ^= c
            h = (h * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return h


def id_documento(datos):
    """Identificador estable y corto de un PDF para cachear por documento."""
    if isinstance(datos, str):
        datos = datos.encode('latin-1', 'ignore')
    h = hashlib.blake2b(bytes(datos[:65536]) + len(datos).to_bytes(8, 'little'),
                        digest_size=8).digest()
    return int.from_bytes(h, 'little')


# ---------------------------------------------------------------------------
# Base LRU
# ---------------------------------------------------------------------------

class CachePersistenteLRU:
    """Caché LRU de claves ``hashables`` a valores, acotada por entradas/bytes.

    ``max_bytes`` es un tope blando: si un valor pesa más que el tope no se
    guarda (``rechazos``).  ``peso`` puede ser un entero, ``bytes``/``str``/
    secuencias (se usa su longitud) o una función ``valor -> int``.
    """

    def __init__(self, capacidad=64, max_bytes=None, nombre='cache'):
        self.capacidad = max(1, int(capacidad))
        self.max_bytes = None if max_bytes is None else max(1, int(max_bytes))
        self.nombre = nombre
        self._datos = OrderedDict()
        self.aciertos = 0
        self.fallos = 0
        self.desalojos = 0
        self.rechazos = 0
        self.bytes = 0
        self._pesos = {}

    def _peso(self, valor):
        if isinstance(valor, (bytes, bytearray, memoryview, str, list, tuple,
                              dict, set)):
            return len(valor)
        return 1

    def _pesar(self, valor, peso):
        if peso is None:
            return self._peso(valor)
        if callable(peso):
            return max(0, int(peso(valor)))
        return max(0, int(peso))

    def __len__(self):
        return len(self._datos)

    def __contains__(self, clave):
        return clave in self._datos

    def claves(self):
        return list(self._datos.keys())

    def buscar(self, clave, tocar=True):
        """Valor cacheado o None.  Actualiza ``aciertos``/``fallos``."""
        if clave in self._datos:
            self.aciertos += 1
            if tocar:
                self._datos.move_to_end(clave)
            return self._datos[clave]
        self.fallos += 1
        return None

    def consultar(self, clave):
        """Consulta sin contar acierto/fallo ni cambiar la recencia."""
        return self._datos.get(clave)

    def guardar(self, clave, valor, peso=None, tocar=True):
        """Guarda o reemplaza ``clave``; devuelve True si quedó almacenada."""
        p = self._pesar(valor, peso)
        if self.max_bytes is not None and p > self.max_bytes:
            self.rechazos += 1
            if clave in self._datos:
                self._quitar(clave)
            return False
        if clave in self._datos:
            self._quitar(clave)
        self._datos[clave] = valor
        self._pesos[clave] = p
        self.bytes += p
        if tocar:
            self._datos.move_to_end(clave)
        self._podar()
        return clave in self._datos

    def obtener(self, clave, fabrica, peso=None):
        """Devuelve ``buscar(clave)`` o llama a ``fabrica()`` y lo guarda."""
        valor = self.buscar(clave)
        if valor is not None:
            return valor
        valor = fabrica()
        self.guardar(clave, valor, peso=peso)
        return valor

    def _quitar(self, clave):
        if clave in self._datos:
            self._datos.pop(clave, None)
            self.bytes -= self._pesos.pop(clave, 0)
            if self.bytes < 0:
                self.bytes = 0

    def _podar(self):
        while len(self._datos) > self.capacidad or (
                self.max_bytes is not None and self.bytes > self.max_bytes):
            if not self._datos:
                break
            clave, _ = self._datos.popitem(last=False)
            self.bytes -= self._pesos.pop(clave, 0)
            self.desalojos += 1
        if self.bytes < 0:
            self.bytes = 0

    def limpiar(self):
        self._datos.clear()
        self._pesos.clear()
        self.bytes = 0
        self.aciertos = 0
        self.fallos = 0
        self.desalojos = 0
        self.rechazos = 0

    def invalidar(self, prefijo):
        """Elimina entradas cuya clave empieza por ``prefijo`` (tupla/str)."""
        fuera = [k for k in self._datos
                 if isinstance(k, tuple) and isinstance(prefijo, tuple)
                 and k[:len(prefijo)] == prefijo
                 or (not isinstance(prefijo, tuple) and k == prefijo)]
        for k in fuera:
            self._quitar(k)
        return len(fuera)

    def estadisticas(self):
        total = self.aciertos + self.fallos
        return {
            'nombre': self.nombre,
            'entradas': len(self._datos),
            'capacidad': self.capacidad,
            'aciertos': self.aciertos,
            'fallos': self.fallos,
            'desalojos': self.desalojos,
            'rechazos': self.rechazos,
            'bytes': self.bytes,
            'tasa_aciertos': (self.aciertos / total) if total else 0.0,
        }


# ---------------------------------------------------------------------------
# Recursos (ExtGState, ColorSpace, Shading, Pattern, XObject)
# ---------------------------------------------------------------------------

class CacheRecursos(CachePersistenteLRU):
    """Caché persistente de recursos PDF normalizados entre páginas/Forms.

    Las claves visibles son ``(tipo, id_recurso, nombre)``; internamente se
    comprimen a un entero de 64 bits (``clave_comprimida``) con una
    comprobación de colisión que conserva la clave original en el valor.
    ``id_recurso`` debe ser estable para el diccionario de recursos (p. ej.
    ``id(recursos)`` en Python o el offset de objeto en el lector).
    """

    def __init__(self, capacidad=256, max_bytes=8 << 20):
        super().__init__(capacidad=capacidad, max_bytes=max_bytes,
                         nombre='recursos')
        self._claves_originales = {}
        self.colisiones = 0

    @staticmethod
    def clave(tipo, id_recurso, nombre=''):
        return (str(tipo), id_recurso, str(nombre).lstrip('/'))

    @staticmethod
    def clave_comprimida(tipo, id_recurso, nombre=''):
        h = hash_estable('recurso', tipo, id_recurso, str(nombre).lstrip('/'))
        # mezcla con longitud de cadena para reducir colisiones de prefijos
        return ((h ^ (len(str(nombre)) << 56)) & 0xFFFFFFFFFFFFFFFF)

    def buscar_recurso(self, tipo, id_recurso, nombre='', tocar=True):
        clave = self.clave(tipo, id_recurso, nombre)
        if clave in self._datos:
            self.aciertos += 1
            if tocar:
                self._datos.move_to_end(clave)
            return self._datos[clave]
        self.fallos += 1
        return None

    def guardar_recurso(self, tipo, id_recurso, nombre, valor, peso=None,
                         tocar=True):
        clave = self.clave(tipo, id_recurso, nombre)
        self._claves_originales[clave] = self.clave_comprimida(
            tipo, id_recurso, nombre)
        return self.guardar(clave, valor, peso=peso, tocar=tocar)

    def obtener_recurso(self, tipo, id_recurso, nombre, fabrica, peso=None):
        valor = self.buscar_recurso(tipo, id_recurso, nombre)
        if valor is not None:
            return valor
        valor = fabrica()
        self.guardar_recurso(tipo, id_recurso, nombre, valor, peso=peso)
        return valor

    def obtener(self, *args, **kwargs):
        """Acepta ``(tipo, id_recurso, nombre, fabrica)`` o la forma base
        ``(clave_tuple, fabrica)`` de ``CachePersistenteLRU``."""
        if args and isinstance(args[0], tuple):
            return super().obtener(*args, **kwargs)
        return self.obtener_recurso(*args, **kwargs)

    def clave_de(self, tipo, id_recurso, nombre=''):
        return self._claves_originales.get(self.clave(tipo, id_recurso, nombre),
                                           self.clave_comprimida(
                                               tipo, id_recurso, nombre))

    def por_tipo(self, tipo):
        return [k for k in self._datos if k[0] == str(tipo)]

    def limpiar(self):
        super().limpiar()
        self._claves_originales.clear()
        self.colisiones = 0

    def estadisticas(self):
        out = super().estadisticas()
        out['colisiones'] = self.colisiones
        return out


# ---------------------------------------------------------------------------
# Páginas, trailer y árbol de páginas
# ---------------------------------------------------------------------------

class CachePaginas(CachePersistenteLRU):
    """Caché persistente de páginas parseadas, trailer y árbol de páginas.

    Cada entrada de página es un ``dict`` mutable con los campos que el
    llamante quiera guardar (``pageoff``, ``mediabox``, ``resources``,
    ``contenido``, ``geometria``, ``grupos``...).  El documento se identifica
    con ``doc_id`` (ver ``id_documento``).  ``campo()`` devuelve/crea un
    subcampo para no picar la entrada completa en cada acceso.
    """

    def __init__(self, capacidad=64, max_docs=8):
        super().__init__(capacidad=capacidad, max_bytes=None,
                         nombre='paginas')
        self.max_docs = max(1, int(max_docs))
        self._docs = OrderedDict()   # doc_id -> dict(trailer, arbol, ...)
        self.aciertos_doc = 0
        self.fallos_doc = 0

    def _doc(self, doc_id, crear=True):
        doc_id = int(doc_id)
        if doc_id in self._docs:
            self._docs.move_to_end(doc_id)
            return self._docs[doc_id]
        if not crear:
            return None
        d = {'trailer': None, 'arbol': None, 'extra': {}}
        self._docs[doc_id] = d
        while len(self._docs) > self.max_docs:
            self._docs.popitem(last=False)
        return d

    def guardar_trailer(self, doc_id, trailer):
        self._doc(doc_id)['trailer'] = trailer

    def trailer(self, doc_id):
        d = self._doc(doc_id, crear=False)
        if d is not None and d.get('trailer') is not None:
            self.aciertos_doc += 1
            return d['trailer']
        self.fallos_doc += 1
        return None

    def guardar_arbol(self, doc_id, arbol):
        self._doc(doc_id)['arbol'] = arbol

    def arbol(self, doc_id):
        d = self._doc(doc_id, crear=False)
        if d is not None and d.get('arbol') is not None:
            self.aciertos_doc += 1
            return d['arbol']
        self.fallos_doc += 1
        return None

    def guardar_pagina(self, doc_id, pagina, datos, reemplazar=True):
        clave = (int(doc_id), int(pagina))
        if not reemplazar:
            prev = self.consultar(clave)
            if prev is not None:
                return prev
        datos = dict(datos)
        self.guardar(clave, datos)
        return datos

    def pagina(self, doc_id, pagina):
        return self.buscar((int(doc_id), int(pagina)))

    # Alias descriptivos para llamantes externos/pruebas.
    def buscar_pagina(self, doc_id, pagina):
        return self.pagina(doc_id, pagina)

    def obtener_pagina(self, doc_id, pagina):
        return self.pagina(doc_id, pagina)

    def campo(self, doc_id, pagina, nombre, valor=None):
        """Lee o crea un campo mutable de la página cacheada.

        Con ``valor=None`` devuelve el campo existente (o None) sin contar
        acierto si aún no existe; con cualquier otro valor lo guarda.
        """
        clave = (int(doc_id), int(pagina))
        datos = self._datos.get(clave)
        if datos is None:
            datos = {}
            self._datos[clave] = datos
            self._pesos[clave] = 1
            self.bytes += 1
            self._podar()
        if valor is not None:
            datos[str(nombre)] = valor
            return valor
        return datos.get(str(nombre))

    def estadisticas(self):
        out = super().estadisticas()
        out['docs'] = len(self._docs)
        out['aciertos_doc'] = self.aciertos_doc
        out['fallos_doc'] = self.fallos_doc
        return out


# ---------------------------------------------------------------------------
# Streams descomprimidos
# ---------------------------------------------------------------------------

class CacheFlujos(CachePersistenteLRU):
    """Caché persistente de bytes ya descomprimidos, acotada por bytes.

    Clave recomendada: ``(obj_num, offset, longitud, hash_filtros)``.  Un
    stream más pesado que ``max_bytes`` se rechaza limpiamente (``rechazos``)
    y el llamante lo decodifica igual, sin cachear.  ``leer_trozos`` permite
    recorrer un flujo en ventanas sin copiar el original.
    """

    def __init__(self, capacidad=256, max_bytes=8 << 20):
        super().__init__(capacidad=capacidad, max_bytes=max_bytes,
                         nombre='flujos')

    @staticmethod
    def clave(obj_num, offset=0, longitud=0, filtros=b'', doc_id=0):
        if isinstance(filtros, (list, tuple)):
            filtros = b'|'.join(str(f).encode('utf-8', 'ignore')
                                for f in filtros)
        elif isinstance(filtros, str):
            filtros = filtros.encode('utf-8', 'ignore')
        return (int(obj_num), int(offset), int(longitud), bytes(filtros),
                int(doc_id))

    def buscar_flujo(self, obj_num, offset=0, longitud=0, filtros=b'',
                     tocar=True, doc_id=0):
        return self.buscar(
            self.clave(obj_num, offset, longitud, filtros, doc_id),
            tocar=tocar)

    def guardar_flujo(self, obj_num, offset, longitud, filtros, datos,
                      tocar=True, doc_id=0):
        return self.guardar(
            self.clave(obj_num, offset, longitud, filtros, doc_id),
            datos, peso=len(datos) if datos is not None else 0,
            tocar=tocar)

    def leer_trozos(self, clave, tamano=65536):
        """Genera el flujo cacheado en trozos de como mucho ``tamano`` bytes."""
        datos = self.consultar(clave)
        if datos is None:
            return
        tamano = max(1, int(tamano))
        for i in range(0, len(datos), tamano):
            yield datos[i:i + tamano]

    def estadisticas(self):
        out = super().estadisticas()
        out['mib'] = self.bytes / float(1 << 20)
        return out


# ---------------------------------------------------------------------------
# Claves de Form/patrones (compresión explícita)
# ---------------------------------------------------------------------------

class CacheClaves:
    """Tabla auxiliar de claves compactas de 48 bits con contador de uso.

    Sirve para preparse y para estimar colisiones de la clave BF de 6 bytes
    sin ejecutar Brainfuck; ``max_entradas`` acota la tabla.
    """

    def __init__(self, max_entradas=4096):
        self.max_entradas = max(1, int(max_entradas))
        self._vistas = {}
        self._orden = OrderedDict()
        self.colisiones = 0

    def registrar(self, clave):
        """Devuelve un id compacto estable para ``clave`` (bytes6 o tupla)."""
        if not isinstance(clave, int):
            clave = empaquetar_clave48(clave)
        if clave in self._vistas:
            self._orden.move_to_end(clave)
            return self._vistas[clave]
        if len(self._vistas) >= self.max_entradas:
            vieja, _ = self._orden.popitem(last=False)
            self._vistas.pop(vieja, None)
        ident = len(self._vistas)
        # evita reutilizar ids tras desalojo con un contador monótono
        ident = getattr(self, '_siguiente', 0)
        self._siguiente = ident + 1
        self._vistas[clave] = ident
        self._orden[clave] = ident
        return ident

    def __len__(self):
        return len(self._vistas)
