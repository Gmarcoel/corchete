"""Tarjetas de robustez: límites y presupuestos centralizados de Corchete.

Una «tarjeta» es un tope explícito de trabajo, memoria o tamaño de entrada.
Todos los módulos (pdfparse, lector, inflate, flate, host.c vía entorno)
consultan estos valores, y se pueden rebajar por entorno para pruebas
(`CORCHETE_MAX_*`, `CORCHETE_TIMEOUT_MS`, etc.).  La política es siempre la
misma: ante una entrada hostil se aborta LIMPIAMENTE (error o página en
blanco/parcial), nunca se cuelga, se desborda la cinta ni se cae el proceso.

Notas de diseño:
  - Los topes del lector BF (PDF_MAX, CONTENT_MAX, IMG_MAX, XREF_MAX...) no
    son configurables aquí porque están fijados en el reparto de la cinta de
    pdfparse.py/lector.py; esta tarjeta los espeja para host.c y para los
    módulos Python.
  - Las tarjetas de Python (decompresión, pila Type4, tokens...) sí son
    configurables con variables de entorno para los tests de robustez.
"""

import os
import zlib


def _entero_env(nombre, defecto, minimo=0, maximo=None):
    valor = os.environ.get(nombre)
    if valor is None or valor == '':
        return defecto
    try:
        n = int(valor, 0)
    except ValueError:
        return defecto
    if n < minimo:
        n = minimo
    if maximo is not None and n > maximo:
        n = maximo
    return n


# --- reparto de la cinta / lector BF (debe coincidir con pdfparse.py) -------
PDF_MAX = 3_730_000
CONTENT_MAX = 102_400
IMG_MAX = 131_072
IMG_PAL_MAX = 768
XREF_MAX = 2048
FORM_MAX_DEPTH = 8
FORM_CONTENT_MAX = 102_400
GSTATE_MAX = 32
TAPE_CELDAS = 316_000_000

# --- topes de parser / estructura ------------------------------------------
LIMITE_PDF_BYTES = PDF_MAX
LIMITE_XREF_ENTRADAS = 8192          # secciones xref clásicas
LIMITE_CADENA_XREF = 32              # saltos /Prev o /XRefStm seguidos
LIMITE_ARBOL_PASOS = 1_000_000       # nodos visitados al bajar /Pages (arbol degenerado)
LIMITE_ARBOL_KIDS = 1_000_000             # hijos examinados en un /Kids
LIMITE_ARBOL_PROF_PY = 256           # resolvedor Python
LIMITE_PAGINAS_PY = 2_000_000
LIMITE_OBJETOS_PY = 8_000_000
LIMITE_STREAMS_CONTENIDO = 64
LIMITE_NOMBRE_PDF = 1024
LIMITE_STRING_PDF = 1_048_576
LIMITE_ANIDAMIENTO_PDF = 100
LIMITE_ELEMENTOS_PDF = 100_000          # nodos por array/dict del lexer Python

# --- topes de descompresión -------------------------------------------------
# El lector BF tiene el cupo de CONTENT_MAX/IMG_MAX; en Python aceptamos más
# para utilidades (sombreados/patrones) pero nunca descomprimimos sin tope.
LIMITE_FLATE_SALIDA = _entero_env('CORCHETE_MAX_FLATE', 2_000_000, 1)
LIMITE_FLATE_ENTRADA = _entero_env('CORCHETE_MAX_FLATE_IN', 2_000_000, 1)
LIMITE_BUFFER_FLATE = _entero_env('CORCHETE_MAX_FLATE_BUF', 4096, 1)

# --- topes de funciones Type 4 / PostScript ---------------------------------
MAX_PS4_CARACTERES = _entero_env('CORCHETE_MAX_FUNC4', 16_000_000, 1)
MAX_PS4_TOKENS = _entero_env('CORCHETE_MAX_FUNC4_TOK', 1_000_000, 1)
MAX_PS4_PILA = _entero_env('CORCHETE_MAX_PS4_PILA', 4096, 1)
MAX_PS4_PROF = _entero_env('CORCHETE_MAX_PS4_PROF', 64, 1)
MAX_PS4_BITS = _entero_env('CORCHETE_MAX_PS4_BITS', 8192, 64)
MAX_FUNC0_MUESTRAS = _entero_env('CORCHETE_MAX_FUNC0', 65_536, 1)
MAX_FUNC3_NODOS = _entero_env('CORCHETE_MAX_FUNC3_NODOS', 1024, 1)

# --- topes de contenido / integración Python --------------------------------
MAX_TOKENS_CONTENIDO = _entero_env('CORCHETE_MAX_TOKENS', 100_000, 1)
MAX_PILA_OPS = 256
MAX_CAMINO_RECTS = 4096
MAX_PROF_PATRON = 64
MAX_RECURSION_REF = 64

# --- host.c (variables de entorno equivalentes) -----------------------------
HOST_TIMEOUT_MS = _entero_env('CORCHETE_TIMEOUT_MS', 30_000, 1)
HOST_MEMORIA_MB = _entero_env('CORCHETE_MEMORIA_MB', 1024, 1)
HOST_MAX_SALIDA = _entero_env('CORCHETE_MAX_SALIDA', 256 * 1024 * 1024, 1024)
HOST_MAX_PDF = _entero_env('CORCHETE_MAX_PDF', PDF_MAX, 1, PDF_MAX)


def limitar(valor, maximo):
    """min(valor, maximo) para enteros (tolera None -> maximo)."""
    if valor is None:
        return maximo
    try:
        v = int(valor)
    except (TypeError, ValueError):
        return maximo
    if v < 0:
        return 0
    return v if v < maximo else maximo


def inflar_limitado(datos, max_salida=None, wbits=None, limite_entrada=None):
    """Descomprime zlib/deflate con tope estricto de entrada y de salida.

    Devuelve bytes (posiblemente vacíos si el flujo es inválido) y nunca
    reserva más de `max_salida` bytes por una bomba.  Si el flujo excede
    cualquiera de los límites se lanza `ValueError` para que el llamador
    decida (normalmente devolver b'' o omitir el recurso).
    """
    if datos is None:
        return b''
    if not isinstance(datos, (bytes, bytearray, memoryview)):
        raise TypeError('datos debe ser bytes')
    max_salida = LIMITE_FLATE_SALIDA if max_salida is None else int(max_salida)
    if max_salida < 0:
        max_salida = 0
    limite_entrada = LIMITE_FLATE_ENTRADA if limite_entrada is None else int(limite_entrada)
    if limite_entrada >= 0 and len(datos) > limite_entrada:
        datos = bytes(datos[:limite_entrada])
    else:
        datos = bytes(datos)
    opciones = [wbits] if wbits is not None else [15, -15]
    ultimo_error = None
    for wb in opciones:
        d = zlib.decompressobj(wb)
        trozos = []
        total = 0
        try:
            # Alimentar en bloques para no pasar de max_salida ni acumular
            # salida oculta en `unconsumed_tail`.
            pendiente = datos
            while pendiente:
                sal = d.decompress(pendiente, max_salida + 1 - total)
                total += len(sal)
                if total > max_salida:
                    raise ValueError('flujo descomprimido excede el cupo (%d)' % max_salida)
                trozos.append(sal)
                if d.eof:
                    # Los bytes tras el final del flujo se ignoran, como zlib.
                    pendiente = b''
                    break
                pendiente = d.unconsumed_tail
                if pendiente:
                    # Si no consumió nada y no produjo nada, flujo atascado.
                    if not sal:
                        raise ValueError('flujo deflate atascado')
                else:
                    # Entrada agotada pero el flujo no ha terminado: puede
                    # ser un flujo truncado; lo damos por inválido.
                    if not d.eof:
                        raise ValueError('flujo deflate truncado')
            if not d.eof:
                # Algunos deflate crudos terminan sin marcar eof hasta flush;
                # aceptamos sólo si la salida cabe y no hay error de zlib.
                try:
                    sal = d.flush(max_salida + 1 - total)
                except TypeError:
                    sal = d.flush()
                total += len(sal)
                if total > max_salida:
                    raise ValueError('flujo descomprimido excede el cupo (%d)' % max_salida)
                trozos.append(sal)
            return b''.join(trozos)
        except ValueError:
            raise
        except zlib.error as exc:
            ultimo_error = exc
            continue
    if ultimo_error is not None:
        return b''
    return b''
