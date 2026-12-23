"""Imágenes PDF en streaming para el lector BF: modelo Python y consumidor BF.

Este módulo es el complemento de ``imagenes.py`` para imágenes que no caben
en la cinta (p. ej. decenas de miles de píxeles por lado con varios GB
descomprimidos).  En lugar de guardar la imagen fuente completa, un
*consumidor push* recibe los
bytes ya descomprimidos (y con el predictor aplicado) byte a byte, mantiene
sólo el estado de una fila y los acumuladores de salida (O(OW) celdas para
``box``/``bilinear``/``nearest``) y entrega filas RGBA al framebuffer o a un
callback.

Contenido
---------
1. Modelo Python de referencia (sin dependencias, apto para pruebas y para
   generar respuestas correctas):
   - ``SpecImagen.desde_diccionario(dic, resolver=None)``: interpreta el
     diccionario de imagen PDF (claves completas y abreviadas de inline,
     ``/Filter`` nombre o array, ``/DecodeParms`` dict o array, ``/Decode``,
     ``/ColorSpace`` DeviceGray/RGB/CMYK/Indexed/ICCBased/Cal*, ``/ImageMask``,
     ``/Mask`` color-key o esténcil, ``/SMask`` gris 8 bpc con ``/Matte``,
     ``/Interpolate``).
   - Cadena de filtros push con interfaz común ``FiltroPush``:
     ``empujar_byte(b)`` / ``empujar_bytes(d)`` / ``cerrar()`` y destino con
     la misma interfaz.  Implementa ``ASCIIHexDecode``, ``ASCII85Decode``,
     ``RunLengthDecode``, ``LZWDecode`` (MSB-first 9..12 bits, EarlyChange),
     ``FlateDecode`` (zlib o deflate crudo, por ``zlib.decompressobj``),
     ``Predictor`` PNG 10..15 y TIFF 2 (8 y 16 bpc; 1/2/4 bpc TIFF por
     muestras), y proxies ``DCTDecode``/``CCITTFaxDecode`` que delegan en un
     módulo externo (``jpeg.py``/``ccitt.py``) o en una fábrica registrada.
   - ``ConsumidorImagen``: consumidor push de muestras crudas.  Ensambla una
     fila (``row_bytes``), desempaqueta 1/2/4/8/16 bpc, aplica ``/Decode``,
     paleta ``Indexed``, CMYK, ``ImageMask``, ``/Mask`` color-key o esténcil,
     ``/SMask`` (alfa gris) y ``/Matte``; remuestrea al vuelo a ``OW x OH``
     con ``nearest``, ``box`` separable (pesos Q8, igual que ``imagenes.py``)
     o ``bilinear`` (pesos Q8, buffers O(OW)); recorta a ``FW x FH`` y voltea
     X/Y; entrega filas RGBA a ``SalidaFramebuffer`` (RGB o RGBA, con
     composición alfa) o ``SalidaCallback``.
   - ``parsear_inline`` / ``procesar_inline``: imágenes inline ``BI ... ID
     ... EI`` con claves abreviadas y localización del fin de datos (longitud
     exacta sin filtro, fin de zlib para Flate, ``>``/``~>``/EOD para filtros
     terminados, búsqueda de delimitador ``EI`` para el resto).
   - ``decodificar_mascara`` y ``decodificar_smask``: decodifican los streams
     auxiliares a estructuras compactas con límite de memoria.
2. Generador BF ``ConsumidorBFImagen``: emite con ``bfasm.BF`` e
   ``indice.py`` un consumidor streaming real para 8 bpc Gray/RGB/Indexed/
   CMYK e ImageMask 1 bpc, con remuestreo ``nearest``, ``box`` separable o
   ``bilinear`` (Q8 con mul/shift, fila fuente en ``rowbuf``) y salida al
   framebuffer de la cinta (``salida='fb'``, volcado PPM) o a la fila
   ``fila`` (``salida='fila'``).  API de integración:
   ``LienzoStreamingBF`` (disposición de cinta, tablas de geometría, LUT de
   ``/Decode``/paleta, ``mul``/``div255`` en runtime para CMYK y box),
   ``ConsumidorBFImagen`` (``emitir_init``, ``callback_flate`` y
   ``_consumir_byte_bf``), ``disposicion_bf`` (mapa de cinta sin emitir
   código) y ``emitir_programa_bf`` (programa BF completo).  ``emitir_programa_bf``
   acepta ``filtros`` o los de ``spec.filtros``: ``FlateDecode`` en streaming,
   bytes crudos, o cadena real por buffers lineales con ASCIIHexDecode,
   ASCII85Decode, RunLengthDecode, LZWDecode y predictores TIFF/PNG
   (``filtros.py``); ``FlateDecode`` puede ir seguido de predictor u otros
   filtros usando su modo buffer (``cap_flate``).  La salida se alimenta al
   callback push byte a byte, sin reservar W*H.

Modelo de memoria
-----------------
``ConsumidorImagen`` nunca reserva ``W*H``.  En ``box`` y ``bilinear`` los
acumuladores son ``O(OW)``; en ``nearest`` sólo se decodifican las columnas
muestreadas de las filas muestreadas.  Lo único de tamaño ``W`` es el buffer
de fila cruda (``ceil(W*C*bpc/8)`` bytes) y, si hay predictor, la fila previa
del predictor (la misma talla).  ``Limites`` acota fila, acumuladores,
máscara/SMask y tablas BF; al excederse se lanza ``LimiteMemoria``.  Las
máscaras esténcil y ``/SMask`` se decodifican aparte a memoria compacta
(bits o un byte por muestra) y por ello tienen su propio tope: para un
``/SMask`` colosal se debe pasar un objeto ``MascaraSuave`` perezoso con
``alpha(x, y)`` o trocearlo por filas; ``ConsumidorImagen`` acepta cualquier
objeto con ese método.

Límites conocidos
-----------------
- ``bilinear`` sólo admite color opaco (sin ``/SMask``, ``/Mask`` ni
  ``ImageMask``), porque interpola RGBA por columnas; con transparencia usar
  ``box`` (que promedia también alfa) o ``nearest``.
- Rotaciones/cizallas no alineadas con los ejes no se pueden consumir en
  streaming sin guardar filas rotadas: ``geometria_desde_ctm`` acepta
  transformaciones alineadas (traslación, escala, volteos y giro de 180°) y
  rechaza las demás; para 90° usar una caché de la imagen o el lector.
- ``DCTDecode`` y ``CCITTFaxDecode`` requieren un decodificador externo
  (``jpeg.py``/``ccitt.py``); sin él lanzan ``FiltroNoDisponible``.  La
  interfaz acepta un objeto streaming ``crear_decodificador(params, destino)``
  o una función ``decodificar(datos, params) -> bytes``.
- ``JPXDecode`` y ``JBIG2Decode`` tienen conector Python (``FiltroJPX`` /
  ``FiltroJBIG2``, ``jpx.py``/``jbig2.py``) y emisor BF real
  (``jpx.py``/``jbig2_bf.py``) con puentes ``emitir_jpx_imagen`` /
  ``emitir_jbig2_imagen`` al final de este módulo; ``FlateDecode`` en
  cadena todavía rechaza estos filtros porque el consumidor BF decodifica
  la imagen en un buffer aparte.
- Cobertura real del generador BF: Gray/RGB/Indexed/CMYK a 8 bpc e ImageMask
  1 bpc; ``nearest``, ``box`` separable y ``bilinear`` (sólo color opaco, como
  el modelo Python); ``FlateDecode`` streaming o en buffer, bytes crudos,
  cadenas ASCIIHexDecode/ASCII85Decode/RunLengthDecode/LZWDecode con
  predictores TIFF/PNG (``DecodeParms``: Predictor, Colors, Columns,
  BitsPerComponent 8, EarlyChange) y salida fb/PPM o fila.  El modelo Python
  cubre además 1/2/4/16 bpc y SMask/Mask/Matte (composición alfa con
  ``SalidaFramebuffer``); en BF esas máscaras/Matte y el color de 1/2/4/16
  bpc están pendientes (NotImplementedError), igual que los decodificadores
  JPEG/CCITT/JPX/JBIG2 (los conectores Python de DCT/CCITT viven en
  ``FiltroDCT``/``FiltroCCITT`` y ``registrar_filtro``; la cadena BF rechaza
  los filtros sin emisor BF directo con ``FiltroNoDisponible``).
- ``ConsumidorImagen`` es un modelo de referencia en Python: por byte es
  lento para 6,4 GB; el camino rápido es el BF compilado con ``bf2c.py``.

Conexión con ``pdfparse.py`` y ``lector.py``
--------------------------------------------
- ``pdfparse.ResolvedorRecursos.datos_stream`` decodifica ``/Filter`` nombre
  o array y ``/DecodeParms`` dict/array mediante
  ``imagen_stream.decodificar_datos`` (cadena push completa, predictores
  incluidos).  ``_tokens_contenido(datos, al_inline=...)`` de ``lector.py``
  reconoce ``BI ... ID datos EI`` y devuelve ``ImagenInline(spec, datos,
  fin)`` sin tokenizar los bytes binarios (``imagenes_inline`` atajo);
  ``pdfparse.tokens_contenido`` delega en él.  Al encontrar un
  ``/Subtype /Image``, el parser dispone del diccionario/stream y construye
  ``SpecImagen.desde_diccionario(dic, resolver=...)``; el consumidor BF se
  emite con ``disposicion_bf``/``emitir_programa_bf`` o se conecta a
  ``flate.emitir_flate(..., consumir=callback_flate(), buffer=False)``.
- El stream comprimido se pasa tal cual al filtro: en BF, para Flate se usa
  ``flate.emitir_flate(b, consumir=consumidor.callback_flate(), buffer=False,
  cap=0)``; para ASCII85/LZW/RunLength/Predictor se encadenan los generadores
  de ``filtros.py`` (o se decodifican antes con el modelo Python).  El
  consumidor BF escribe en su matriz ``fb`` (o en ``fila`` si se usa callback
  de filas en el modelo Python).
- Cuando llega ``Do``, el framebuffer ya contiene la imagen (o está en la
  caché de la matriz ``fb`` del consumidor).  Si la imagen aparece en el PDF
  antes del contenido, el lector ya tenía el mismo problema que en
  ``imagenes.py``: en streaming se puede volcar la imagen a la matriz de
  salida del consumidor y copiarla al framebuffer de página en ``Do``.
- ``/SMask`` y ``/Mask`` esténcil son objetos independientes en el PDF; el
  lector debe resolver la referencia (o el stream inline) y pasarlos a
  ``decodificar_smask``/``decodificar_mascara`` antes de pintar la imagen
  base.  ``/Mask`` color-key viaja en el diccionario base.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib
import math
import re
import zlib
import ccitt

try:  # El modelo Python puede importarse sin el resto del lector.
    from bfasm import BF
    import indice
except Exception:  # pragma: no cover - sólo para documentación aislada
    BF = None
    indice = None


# ---------------------------------------------------------------------------
# Errores y límites
# ---------------------------------------------------------------------------

class ErrorImagen(Exception):
    """Error base del módulo de imágenes streaming."""


class ErrorFormato(ErrorImagen):
    """Stream o diccionario de imagen mal formado."""


class FiltroNoDisponible(ErrorImagen):
    """Filtro PDF no soportado o sin decodificador externo conectado."""


class LimiteMemoria(ErrorImagen):
    """La operación excede los límites de memoria configurados."""


@dataclass
class Limites:
    """Topes de memoria del consumidor y de los decodificadores auxiliares.

    ``max_fila`` acota ``row_bytes`` (y la fila previa del predictor);
    ``max_acumuladores`` el número de celdas/valores de los acumuladores
    (O(OW) en box/bilinear); ``max_mascara`` los bytes de máscaras/SMask
    materializadas; ``max_buffer_externo`` el buffer de filtros externos
    (DCT/CCITT); ``max_tablas_bf`` las celdas estáticas de tablas del
    generador BF.
    """
    max_fila: int = 64 * 1024 * 1024
    max_acumuladores: int = 16 * 1024 * 1024
    max_mascara: int = 256 * 1024 * 1024
    max_buffer_externo: int = 128 * 1024 * 1024
    max_tablas_bf: int = 1 << 20


# ---------------------------------------------------------------------------
# Filtros push (interfaz común)
# ---------------------------------------------------------------------------

class FiltroPush:
    """Filtro push con destino encadenable.

    El destino es otro ``FiltroPush`` (o cualquier objeto con
    ``empujar_byte``/``empujar_bytes`` y ``cerrar``).  ``empujar_byte`` es la
    interfaz mínima; ``empujar_bytes`` tiene una implementación genérica que
    delega byte a byte y los filtros la redefinen cuando pueden vectorizar.
    """

    def __init__(self, destino=None):
        self.destino = destino
        self.cerrado = False

    def _emitir(self, byte):
        if self.destino is not None:
            self.destino.empujar_byte(byte)

    def _emitir_bytes(self, datos):
        if not datos:
            return
        if self.destino is None:
            return
        if hasattr(self.destino, 'empujar_bytes'):
            self.destino.empujar_bytes(datos)
        else:
            for b in datos:
                self.destino.empujar_byte(b)

    def empujar_byte(self, byte):
        raise NotImplementedError

    def empujar_bytes(self, datos):
        for b in datos:
            self.empujar_byte(b)

    def _cerrar_destino(self):
        if self.destino is not None:
            self.destino.cerrar()

    def cerrar(self):
        if not self.cerrado:
            self.cerrado = True
            self._cerrar_destino()


class FiltroIdentidad(FiltroPush):
    """Sin filtro: cada byte pasa directo al destino."""

    def empujar_byte(self, byte):
        if not self.cerrado:
            self._emitir(byte)

    def empujar_bytes(self, datos):
        if not self.cerrado:
            self._emitir_bytes(datos)


class FiltroASCIIHex(FiltroPush):
    """ASCIIHexDecode: pares hexadecimales hasta ``>``; ignora blancos."""

    _BLANCOS = b' \t\r\n\x0c\x00'

    def __init__(self, destino=None):
        super().__init__(destino)
        self._alto = None
        self._fin = False

    def empujar_byte(self, byte):
        if self.cerrado or self._fin:
            return
        if byte in self._BLANCOS:
            return
        if byte == ord('>'):
            if self._alto is not None:
                self._emitir(self._alto << 4)
                self._alto = None
            self._fin = True
            return
        if 48 <= byte <= 57:
            v = byte - 48
        elif 65 <= byte <= 70:
            v = byte - 55
        elif 97 <= byte <= 102:
            v = byte - 87
        else:
            # Comportamiento de filtros.py: un carácter no válido termina.
            if self._alto is not None:
                self._emitir(self._alto << 4)
                self._alto = None
            self._fin = True
            return
        if self._alto is None:
            self._alto = v
        else:
            self._emitir((self._alto << 4) | v)
            self._alto = None

    def cerrar(self):
        if not self.cerrado:
            if self._alto is not None:
                self._emitir(self._alto << 4)
                self._alto = None
            super().cerrar()


class FiltroASCII85(FiltroPush):
    """ASCII85Decode: grupos de 5 dígitos base 85, ``z`` y ``~>``."""

    _BLANCOS = b' \t\r\n\x0c\x00'

    def __init__(self, destino=None):
        super().__init__(destino)
        self._grupo = []
        self._valor = 0
        self._fin = False
        self._tilde = False

    def empujar_byte(self, byte):
        if self.cerrado or self._fin:
            return
        if byte in self._BLANCOS:
            return
        if self._tilde:
            if byte == ord('>'):
                self._fin = True
            else:
                raise ErrorFormato('ASCII85: se esperaba > tras ~')
            return
        if byte == ord('~'):
            if self._grupo:
                self._volcar_grupo(len(self._grupo))
            self._tilde = True
            return
        if byte == ord('z'):
            if self._grupo:
                raise ErrorFormato('ASCII85: z dentro de un grupo')
            self._emitir_bytes(b'\x00\x00\x00\x00')
            return
        if 33 <= byte <= 117:
            self._valor = self._valor * 85 + (byte - 33)
            self._grupo.append(byte)
            if len(self._grupo) == 5:
                self._volcar_grupo(5)
            return
        raise ErrorFormato('ASCII85: byte inválido %d' % byte)

    def _volcar_grupo(self, n):
        valor = self._valor
        if n < 5:
            for _ in range(5 - n):
                valor = valor * 85 + 84
        valor &= 0xFFFFFFFF
        salida = bytes(((valor >> 24) & 255, (valor >> 16) & 255,
                        (valor >> 8) & 255, valor & 255))
        self._emitir_bytes(salida[:n - 1])
        self._grupo = []
        self._valor = 0

    def cerrar(self):
        if not self.cerrado:
            if self._grupo:
                self._volcar_grupo(len(self._grupo))
            super().cerrar()


class FiltroRunLength(FiltroPush):
    """RunLengthDecode (PDF 7.4.5)."""

    def __init__(self, destino=None):
        super().__init__(destino)
        self._estado = 0  # 0 longitud, 1 literales, 2 byte de repetición
        self._resto = 0
        self._repeticiones = 0
        self._fin = False

    def empujar_byte(self, byte):
        if self.cerrado or self._fin:
            return
        if self._estado == 0:
            if byte == 128:
                self._fin = True
            elif byte <= 127:
                self._resto = byte + 1
                self._estado = 1
            else:
                self._repeticiones = 257 - byte
                self._estado = 2
        elif self._estado == 1:
            self._emitir(byte)
            self._resto -= 1
            if self._resto == 0:
                self._estado = 0
        else:
            for _ in range(self._repeticiones):
                self._emitir(byte)
            self._estado = 0


class FiltroFlate(FiltroPush):
    """FlateDecode streaming (zlib o deflate crudo) con ``zlib.decompressobj``.

    Detecta la cabecera zlib (CMF/FLG válidos) en los dos primeros bytes; si
    no lo es, prueba deflate crudo.  No verifica Adler-32 (se consume el
    trailer).  El límite opcional ``max_salida`` corta streams bomba.
    """

    def __init__(self, destino=None, max_salida=None, wbits=None):
        super().__init__(destino)
        self.max_salida = max_salida
        self._wbits = wbits
        self._cabecera = bytearray()
        self._z = None
        self._total = 0
        self._terminado = False
        self._error = None

    def _iniciar(self, wbits):
        self._z = zlib.decompressobj(wbits)

    def _decidir_wbits(self):
        if self._wbits is not None:
            self._iniciar(self._wbits)
            return
        if len(self._cabecera) < 2:
            return
        cmf, flg = self._cabecera[0], self._cabecera[1]
        if (cmf & 0x0F) == 8 and ((cmf << 8) | flg) % 31 == 0 and not (flg & 0x20):
            self._iniciar(15)
        else:
            self._iniciar(-15)

    def _volcar(self, datos):
        if not datos:
            return
        self._total += len(datos)
        if self.max_salida is not None and self._total > self.max_salida:
            raise LimiteMemoria('Flate: salida supera %d bytes' % self.max_salida)
        self._emitir_bytes(datos)

    def empujar_byte(self, byte):
        if self.cerrado or self._terminado:
            if self._terminado and byte == 0:
                return
            return
        if self._z is None:
            self._cabecera.append(byte)
            if len(self._cabecera) < 2:
                return
            self._decidir_wbits()
            pendiente = bytes(self._cabecera)
            self._cabecera.clear()
            try:
                self._volcar(self._z.decompress(pendiente))
            except zlib.error as exc:
                raise ErrorFormato('Flate: %s' % exc)
            if self._z.eof:
                self._terminado = True
            return
        try:
            self._volcar(self._z.decompress(bytes((byte,))))
        except zlib.error as exc:
            raise ErrorFormato('Flate: %s' % exc)
        if self._z.eof:
            self._terminado = True

    def empujar_bytes(self, datos):
        if self.cerrado or self._terminado or not datos:
            return
        if self._z is None:
            self._cabecera.extend(datos)
            if len(self._cabecera) < 2:
                return
            self._decidir_wbits()
            pendiente = bytes(self._cabecera)
            self._cabecera.clear()
            datos = pendiente
        try:
            self._volcar(self._z.decompress(bytes(datos)))
        except zlib.error as exc:
            raise ErrorFormato('Flate: %s' % exc)
        if self._z.eof:
            self._terminado = True

    def cerrar(self):
        if not self.cerrado:
            if self._z is None and self._cabecera:
                self._decidir_wbits()
                pendiente = bytes(self._cabecera)
                self._cabecera.clear()
                try:
                    self._volcar(self._z.decompress(pendiente))
                except zlib.error as exc:
                    raise ErrorFormato('Flate: %s' % exc)
            if self._z is not None:
                try:
                    self._volcar(self._z.flush())
                except zlib.error as exc:
                    raise ErrorFormato('Flate: %s' % exc)
            super().cerrar()


class FiltroLZW(FiltroPush):
    """LZWDecode streaming (MSB-first, 9..12 bits, Clear=256, EOD=257).

    ``early_change=True`` (por defecto en PDF) sube el ancho en 511/1023/2047
    como el decodificador de ``filtros.py``; con ``False`` en 512/1024/2048.
    """

    def __init__(self, destino=None, early_change=True, max_salida=None):
        super().__init__(destino)
        self.early_change = bool(early_change)
        self.max_salida = max_salida
        self._bits = 0
        self._nbits = 0
        self._tabla = [bytes((i,)) for i in range(256)] + [b''] * (
            4096 - 256)
        self._siguiente = 258
        self._ancho = 9
        self._umbral = 511 if self.early_change else 512
        self._prev = None
        self._total = 0
        self._eod = False

    def _reiniciar(self):
        self._siguiente = 258
        self._ancho = 9
        self._umbral = 511 if self.early_change else 512
        self._prev = None

    def _emitir_cadena(self, datos):
        self._total += len(datos)
        if self.max_salida is not None and self._total > self.max_salida:
            raise LimiteMemoria('LZW: salida supera %d bytes' % self.max_salida)
        self._emitir_bytes(datos)

    def _procesar_codigo(self, code):
        if code == 256:
            self._reiniciar()
            return
        if code == 257:
            self._eod = True
            return
        if self._eod:
            return
        if self._prev is None:
            if code >= 256:
                raise ErrorFormato('LZW: primer código %d no literal' % code)
            cadena = self._tabla[code]
            self._emitir_cadena(cadena)
            self._prev = cadena
            return
        if code < self._siguiente and self._tabla[code]:
            cadena = self._tabla[code]
        elif code == self._siguiente:
            cadena = self._prev + self._prev[:1]
        else:
            raise ErrorFormato('LZW: código %d > siguiente %d'
                               % (code, self._siguiente))
        self._emitir_cadena(cadena)
        if self._siguiente < 4096:
            self._tabla[self._siguiente] = self._prev + cadena[:1]
            self._siguiente += 1
            if self._ancho < 12 and self._siguiente == self._umbral:
                self._ancho += 1
                if self._ancho == 10:
                    self._umbral = 1023 if self.early_change else 1024
                elif self._ancho == 11:
                    self._umbral = 2047 if self.early_change else 2048
        self._prev = cadena

    def empujar_byte(self, byte):
        if self.cerrado or self._eod:
            return
        self._bits = (self._bits << 8) | (byte & 255)
        self._nbits += 8
        while self._nbits >= self._ancho and not self._eod:
            desp = self._nbits - self._ancho
            code = (self._bits >> desp) & ((1 << self._ancho) - 1)
            self._nbits = desp
            self._bits &= (1 << desp) - 1 if desp else 0
            self._procesar_codigo(code)
            # ``_ancho`` puede haber cambiado; el while reevalúa.

    def empujar_bytes(self, datos):
        for b in datos:
            self.empujar_byte(b)


def _paeth(a, b, c):
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


class FiltroPredictor(FiltroPush):
    """Predictor PDF: TIFF 2 y PNG 10..15 por filas, streaming.

    * ``predictor=2``: diferencias horizontales TIFF por muestra (8/16 bpc;
      1/2/4 bpc también por muestras, con paso ``colors``).
    * ``predictor=10..14``: PNG None/Sub/Up/Average/Paeth fijo, SIN byte de
      tipo al principio de fila (como ``filtros.py``).
    * ``predictor=15``: PNG adaptativo; primer byte de cada fila = tipo 0..4.

    ``colors``, ``columns`` y ``bits`` son los de ``/DecodeParms`` (por
    defecto 1, 1 y 8).  ``row_bytes = ceil(columns*colors*bits/8)``.
    """

    def __init__(self, destino=None, predictor=1, colors=1, columns=1,
                 bits=8, limites=None):
        super().__init__(destino)
        if predictor in (0, 1):
            self._activo = False
            return
        if predictor not in (2, 10, 11, 12, 13, 14, 15):
            raise NotImplementedError('Predictor %r no soportado' % (predictor,))
        if colors <= 0 or columns <= 0 or bits not in (1, 2, 4, 8, 16):
            raise NotImplementedError('Predictor: colors/columns/bits')
        self._activo = True
        self.predictor = int(predictor)
        self.colors = int(colors)
        self.columns = int(columns)
        self.bits = int(bits)
        self.row_bytes = (self.columns * self.colors * self.bits + 7) // 8
        limites = limites or Limites()
        if self.row_bytes > limites.max_fila:
            raise LimiteMemoria('Predictor: fila de %d bytes' % self.row_bytes)
        self._bpp = max(1, (self.colors * self.bits + 7) // 8)
        self._buf = bytearray()
        self._prev = bytearray(self.row_bytes)
        self._tipo = None
        # PNG: los predictores 10..15 llevan un byte de tipo al principio de
        # cada fila (ISO 32000/PNG).  En 10..14 se usa el filtro fijo
        # Predictor-10; se auto-detecta el formato histórico sin byte si el
        # primer byte de la fila no coincide con el tipo esperado.
        self._espera_tipo = self.predictor == 15
        self._con_tags = self.predictor == 15
        self._fijo = (self.predictor in (10, 11, 12, 13, 14))
        self._pendiente = None

    def _reconstruir_tiff(self, fila):
        n = self.row_bytes
        bits = self.bits
        if bits == 8:
            out = bytearray(n)
            paso = self.colors
            for i in range(n):
                izq = out[i - paso] if i >= paso else 0
                out[i] = (fila[i] + izq) & 255
            return out
        if bits == 16:
            out = bytearray(n)
            paso = self.colors * 2
            for i in range(0, n, 2):
                cur = (fila[i] << 8) | (fila[i + 1] if i + 1 < n else 0)
                if i >= paso:
                    izq = (out[i - paso] << 8) | out[i - paso + 1]
                else:
                    izq = 0
                v = (cur + izq) & 0xFFFF
                out[i] = v >> 8
                if i + 1 < n:
                    out[i + 1] = v & 255
            return out
        # 1/2/4 bpc: diferencias por muestra dentro de la fila
        out = bytearray(fila)
        n_muestras = self.columns * self.colors
        mascara = (1 << bits) - 1
        vals = []
        for k in range(n_muestras):
            bit = k * bits
            byi = bit >> 3
            desp = 8 - bits - (bit & 7)
            vals.append((fila[byi] >> desp) & mascara)
        for k in range(self.colors, n_muestras):
            vals[k] = (vals[k] + vals[k - self.colors]) & mascara
        out = bytearray(n)
        for k, v in enumerate(vals):
            bit = k * bits
            byi = bit >> 3
            desp = 8 - bits - (bit & 7)
            out[byi] |= (v & mascara) << desp
        return out

    def _reconstruir_png(self, fila, tipo):
        n = self.row_bytes
        bpp = self._bpp
        prev = self._prev
        salida = bytearray(n)
        for i in range(n):
            x = fila[i]
            a = salida[i - bpp] if i >= bpp else 0
            b = prev[i] if prev is not None else 0
            c = prev[i - bpp] if (prev is not None and i >= bpp) else 0
            if tipo == 0:
                p = 0
            elif tipo == 1:
                p = a
            elif tipo == 2:
                p = b
            elif tipo == 3:
                p = (a + b) >> 1
            elif tipo == 4:
                p = _paeth(a, b, c)
            else:
                raise ErrorFormato('Predictor PNG: tipo %d' % tipo)
            salida[i] = (x + p) & 255
        self._prev = bytearray(salida)
        return salida

    def _procesar_fila(self, fila, tipo=None):
        if self.predictor == 2:
            out = self._reconstruir_tiff(fila)
        else:
            if self._fijo:
                tipo = {10: 0, 11: 1, 12: 2, 13: 3, 14: 4}[self.predictor]
            elif tipo is None:
                tipo = {10: 0, 11: 1, 12: 2, 13: 3, 14: 4,
                        15: 0}[self.predictor]
            out = self._reconstruir_png(fila, tipo)
        self._emitir_bytes(bytes(out))

    def empujar_byte(self, byte):
        if self.cerrado or not getattr(self, '_activo', False):
            if getattr(self, '_activo', False) is False and not self.cerrado:
                self._emitir(byte)
            return
        if self.predictor in (10, 11, 12, 13, 14) and not self._buf \
                and not self._espera_tipo and not self._con_tags:
            # Primera fila: decidir si el stream trae byte de tipo por fila.
            if byte == self.predictor - 10:
                self._con_tags = True
                self._espera_tipo = True
            else:
                self._con_tags = False
        if self._espera_tipo:
            if byte > 4:
                raise ErrorFormato('Predictor PNG: tipo de fila %d' % byte)
            self._tipo = byte
            self._espera_tipo = False
            return
        self._buf.append(byte)
        if len(self._buf) == self.row_bytes:
            fila = bytes(self._buf)
            self._buf.clear()
            self._procesar_fila(fila, self._tipo)
            self._tipo = None
            if self.predictor == 15 or self._con_tags:
                self._espera_tipo = True

    def cerrar(self):
        if not self.cerrado:
            if getattr(self, '_activo', False):
                if self._buf:
                    # fila incompleta: se completa con ceros para no perderla
                    faltan = self.row_bytes - len(self._buf)
                    self._buf.extend(b'\x00' * faltan)
                    fila = bytes(self._buf)
                    self._buf.clear()
                    self._procesar_fila(fila, self._tipo)
                    if self.predictor == 15 or self._con_tags:
                        self._espera_tipo = True
            super().cerrar()


def _bytes_resultado_imagen(out):
    """Extrae bytes de imagen de un resultado de jpx/jbig2/jpeg/ccitt."""
    if hasattr(out, 'datos'):
        v = out.datos
    elif hasattr(out, 'pixeles'):
        v = out.pixeles
    else:
        v = out
    return bytes(v)


class _FiltroBufferExterno(FiltroPush):
    """Base de filtros que delegan en un módulo externo tipo jpeg/ccitt.

    Interfaz admitida del módulo (se busca dinámicamente o se pasa
    ``modulo``/``decodificador``):

    1. Streaming: ``crear_decodificador(params, destino)`` devuelve un objeto
       con ``empujar_byte``/``empujar_bytes`` y ``cerrar``; los bytes se
       enrutan a él en cuanto llegan.
    2. Función: ``decodificar(datos, params) -> bytes`` (o ``decode``): se
       acumula la entrada (con tope ``max_buffer_externo``), se decodifica en
       ``cerrar()`` y se emiten los bytes al destino.
    """

    nombre_modulo = None

    def __init__(self, params=None, destino=None, modulo=None, decodificador=None,
                 limites=None):
        super().__init__(destino)
        self.params = dict(params or {})
        self.modulo = modulo if modulo is not None else decodificador
        self.limites = limites or Limites()
        self._dec = None
        self._buf = bytearray()
        self._resuelto = False

    def _resolver(self):
        if self._resuelto:
            return
        self._resuelto = True
        mod = self.modulo
        if isinstance(mod, str):
            try:
                mod = importlib.import_module(mod)
            except Exception as exc:
                raise FiltroNoDisponible(
                    'no se pudo importar %s: %s' % (mod, exc))
        if mod is None and self.nombre_modulo:
            try:
                mod = importlib.import_module(self.nombre_modulo)
            except Exception:
                mod = None
        self.modulo = mod
        if mod is None:
            return
        if hasattr(mod, 'crear_decodificador'):
            self._dec = mod.crear_decodificador(self.params, self.destino)
            return
        if hasattr(mod, 'crear_filtro'):
            self._dec = mod.crear_filtro(self.params, self.destino)
            return
        if hasattr(mod, 'empujar_byte'):
            self._dec = mod

    def empujar_byte(self, byte):
        if self.cerrado:
            return
        self._resolver()
        if self._dec is not None:
            if hasattr(self._dec, 'empujar_byte'):
                self._dec.empujar_byte(byte)
            else:
                for x in self._dec.empujar_bytes(bytes((byte,))):
                    pass
            return
        if len(self._buf) >= self.limites.max_buffer_externo:
            raise LimiteMemoria('%s: buffer externo excede %d bytes'
                                % (self.__class__.__name__,
                                   self.limites.max_buffer_externo))
        self._buf.append(byte)

    def empujar_bytes(self, datos):
        if self.cerrado:
            return
        self._resolver()
        if self._dec is not None:
            if hasattr(self._dec, 'empujar_bytes'):
                self._dec.empujar_bytes(datos)
            else:
                for b in datos:
                    self._dec.empujar_byte(b)
            return
        if len(self._buf) + len(datos) > self.limites.max_buffer_externo:
            raise LimiteMemoria('%s: buffer externo excede %d bytes'
                                % (self.__class__.__name__,
                                   self.limites.max_buffer_externo))
        self._buf.extend(datos)

    def cerrar(self):
        if self.cerrado:
            return
        self._resolver()
        if self._dec is not None:
            if hasattr(self._dec, 'cerrar'):
                self._dec.cerrar()
            elif hasattr(self._dec, 'fin'):
                self._dec.fin()
            super().cerrar()
            return
        mod = self.modulo
        if mod is None:
            # último recurso: módulo por defecto (jpeg/ccitt) si existe
            if self.nombre_modulo:
                try:
                    mod = importlib.import_module(self.nombre_modulo)
                except Exception:
                    mod = None
        if mod is None:
            raise FiltroNoDisponible(
                '%s: falta decodificador externo (%s)'
                % (self.__class__.__name__, self.nombre_modulo))
        datos = bytes(self._buf)
        self._buf.clear()
        # Conectores reales de jpeg.py / ccitt.py (API PDF con parámetros)
        if hasattr(mod, 'decodificar_dct'):
            # Muestras nativas (gris 1 / RGB 3 / CMYK 4 bytes por píxel).
            try:
                out = mod.decodificar_dct(datos, decode_parms=self.params,
                                          salida='muestras')
            except TypeError:
                out = mod.decodificar_dct(datos, decode_parms=self.params)
            if hasattr(out, 'pixeles'):
                salida = bytes(out.pixeles)
            elif hasattr(out, 'datos'):
                salida = bytes(out.datos)
            else:
                salida = bytes(out)
            self._emitir_bytes(salida)
            super().cerrar()
            return
        # Conectores JPXDecode (jpx.py) y JBIG2Decode (jbig2.py).  Ambos
        # devuelven ResultadoJPX/ResultadoJBIG2 con ``.datos`` ya en el orden
        # de muestras PDF (JPX big-endian entrelazado; JBIG2 1 bpc invertido
        # a convención PDF 1=blanco).
        if hasattr(mod, 'decodificar_jpx'):
            out = mod.decodificar_jpx(datos, decode_parms=self.params)
            self._emitir_bytes(_bytes_resultado_imagen(out))
            super().cerrar()
            return
        if hasattr(mod, 'decodificar_jbig2'):
            out = mod.decodificar_jbig2(datos, decode_parms=self.params)
            self._emitir_bytes(_bytes_resultado_imagen(out))
            super().cerrar()
            return
        if hasattr(mod, 'normalizar_parametros') and hasattr(mod, 'decodificar'):
            p = mod.normalizar_parametros(self.params or {})
            out = mod.decodificar(datos, **p)
            if hasattr(out, 'datos'):
                salida = bytes(out.datos)
            elif hasattr(out, 'pixeles'):
                salida = bytes(out.pixeles)
            else:
                salida = bytes(out)
            self._emitir_bytes(salida)
            super().cerrar()
            return
        fn = None
        for nombre in ('decodificar', 'decode', 'decodificar_stream',
                       'decodificar_jpeg'):
            if hasattr(mod, nombre):
                fn = getattr(mod, nombre)
                break
        if fn is None and callable(mod):
            fn = mod
        if fn is None:
            raise FiltroNoDisponible('%s: módulo sin decodificar()'
                                     % self.__class__.__name__)
        try:
            salida = fn(datos, self.params)
        except TypeError:
            salida = fn(datos)
        self._emitir_bytes(bytes(salida))
        super().cerrar()


class FiltroDCT(_FiltroBufferExterno):
    """DCTDecode (JPEG) delegado a ``jpeg.py`` o a un módulo registrado."""
    nombre_modulo = 'jpeg'


class FiltroCCITT(_FiltroBufferExterno):
    """CCITTFaxDecode delegado a ``ccitt.py`` o a un módulo registrado."""
    nombre_modulo = 'ccitt'


class FiltroJPX(_FiltroBufferExterno):
    """JPXDecode (JPEG 2000) delegado a ``jpx.py``.

    Emite las muestras entrelazadas de ``ResultadoJPX.datos`` (8/16 bpc
    big-endian) listas para ``ConsumidorImagen``; si la imagen PDF declara
    otro espacio de color que el JP2, el llamador decide el ColorSpace.
    Para el BF real en runtime, ver ``jpx.emitir_jpx_bf`` /
    ``emitir_jpx_imagen`` (puente al final del módulo).
    """
    nombre_modulo = 'jpx'


class FiltroJBIG2(_FiltroBufferExterno):
    """JBIG2Decode delegado a ``jbig2.py`` (1 bpc empaquetado MSB-first).

    El resultado se emite invertido a convención PDF (1 = blanco), con las
    filas rellenas a byte; ``/JBIG2Globals`` se pasa en ``params``.
    """
    nombre_modulo = 'jbig2'


#: Filtros PDF canónicos y abreviaturas de imagen inline.
NOMBRES_FILTRO = {
    'FlateDecode': 'FlateDecode', 'Fl': 'FlateDecode',
    'ASCIIHexDecode': 'ASCIIHexDecode', 'AHx': 'ASCIIHexDecode',
    'ASCII85Decode': 'ASCII85Decode', 'A85': 'ASCII85Decode',
    'RunLengthDecode': 'RunLengthDecode', 'RL': 'RunLengthDecode',
    'LZWDecode': 'LZWDecode', 'LZW': 'LZWDecode',
    'DCTDecode': 'DCTDecode', 'DCT': 'DCTDecode',
    'CCITTFaxDecode': 'CCITTFaxDecode', 'CCF': 'CCITTFaxDecode',
    'JPXDecode': 'JPXDecode', 'JBIG2Decode': 'JBIG2Decode',
}

#: Fábricas por defecto: ``(params, destino, limites) -> FiltroPush``.
REGISTRO_FILTROS = {
    'FlateDecode': lambda p, d, lim: FiltroFlate(d),
    'ASCIIHexDecode': lambda p, d, lim: FiltroASCIIHex(d),
    'ASCII85Decode': lambda p, d, lim: FiltroASCII85(d),
    'RunLengthDecode': lambda p, d, lim: FiltroRunLength(d),
    'LZWDecode': lambda p, d, lim: FiltroLZW(
        d, early_change=bool(p.get('EarlyChange', 1))),
    'DCTDecode': lambda p, d, lim: FiltroDCT(p, d, limites=lim),
    'CCITTFaxDecode': lambda p, d, lim: FiltroCCITT(p, d, limites=lim),
    'JPXDecode': lambda p, d, lim: FiltroJPX(p, d, limites=lim),
    'JBIG2Decode': lambda p, d, lim: FiltroJBIG2(p, d, limites=lim),
}


def registrar_filtro(nombre, fabrica, registro=None):
    """Registra una fábrica de filtro PDF (p. ej. ``DCTDecode`` de jpeg.py).

    La fábrica recibe ``(params, destino, limites)`` y devuelve un
    ``FiltroPush``.  Si ``registro`` es None usa ``REGISTRO_FILTROS``.
    """
    nombre = NOMBRES_FILTRO.get(str(nombre), str(nombre))
    (REGISTRO_FILTROS if registro is None else registro)[nombre] = fabrica


def normalizar_filtros(nombre_o_lista):
    """Devuelve la lista de nombres canónicos de filtro(s) PDF."""
    if nombre_o_lista is None:
        return []
    if isinstance(nombre_o_lista, (list, tuple)):
        valores = list(nombre_o_lista)
    else:
        valores = [nombre_o_lista]
    salida = []
    for v in valores:
        if isinstance(v, (bytes, bytearray)):
            v = v.decode('latin-1')
        v = str(v).lstrip('/')
        if v not in NOMBRES_FILTRO:
            # Un nombre desconocido se conserva para dar un error claro
            salida.append(v)
        else:
            salida.append(NOMBRES_FILTRO[v])
    return salida


def crear_filtro_pdf(nombre, params, destino, registro=None, limites=None):
    """Crea un filtro push para un nombre PDF canónico."""
    reg = REGISTRO_FILTROS if registro is None else registro
    if nombre not in reg:
        raise FiltroNoDisponible('filtro %r no soportado' % nombre)
    return reg[nombre](params or {}, destino, limites or Limites())


def crear_cadena_filtros(filtros, sink, registro=None, limites=None):
    """Encadena filtros push hasta ``sink``.

    ``filtros`` es una lista de pares ``(nombre, params)`` en el orden de
    decodificación de PDF (el primero de ``/Filter`` se aplica primero).
    Si ``params`` contiene ``Predictor`` distinto de 1, se inserta un
    ``FiltroPredictor`` inmediatamente después de ese filtro (antes del
    siguiente).  Devuelve la entrada del primer filtro.  Sin filtros devuelve
    un ``FiltroIdentidad(sink)``.
    """
    actual = sink
    for nombre, params in reversed(list(filtros)):
        params = dict(params or {})
        predictor = params.get('Predictor', 1)
        try:
            predictor = int(predictor)
        except Exception:
            predictor = 1
        if predictor not in (0, 1):
            colors = int(params.get('Colors', 1))
            columns = int(params.get('Columns', 1))
            bits = int(params.get('BitsPerComponent', 8))
            actual = FiltroPredictor(
                actual, predictor=predictor, colors=colors,
                columns=columns, bits=bits, limites=limites)
        actual = crear_filtro_pdf(nombre, params, actual, registro=registro,
                                  limites=limites)
    if actual is sink:
        return FiltroIdentidad(sink)
    return actual


class _SumideroBytes(FiltroPush):
    """Destino push que acumula los bytes decodificados en un bytearray."""

    def __init__(self):
        super().__init__(None)
        self.datos = bytearray()

    def empujar_byte(self, byte):
        if not self.cerrado:
            self.datos.append(int(byte) & 255)

    def empujar_bytes(self, datos):
        if not self.cerrado:
            self.datos.extend(int(b) & 255 for b in datos)

    def cerrar(self):
        self.cerrado = True


def normalizar_decode_parms(filtros, decode_parms):
    """Devuelve una lista de dicts de parámetros alineada con ``filtros``.

    Acepta ``/DecodeParms`` ausente, un dict único (para uno o varios
    filtros), una lista con un dict/null por filtro, o una lista con un solo
    dict cuando sólo hay un filtro.  Normaliza las claves abreviadas.
    """
    nombres = [f[0] if isinstance(f, (tuple, list)) else f for f in filtros]
    n = len(nombres)
    if decode_parms is None:
        return [{} for _ in range(n)]
    if isinstance(decode_parms, dict):
        p = _dic_norm(decode_parms)
        if n <= 1:
            return [p]
        return [p] + [{}] * (n - 1)
    if isinstance(decode_parms, (list, tuple)):
        if len(decode_parms) == n:
            out = []
            for p in decode_parms:
                out.append(_dic_norm(p) if isinstance(p, dict) else {})
            return out
        if len(decode_parms) == 1 and n == 1:
            p = decode_parms[0]
            return [_dic_norm(p) if isinstance(p, dict) else {}]
        if len(decode_parms) == 0:
            return [{} for _ in range(n)]
        out = [{} for _ in range(n)]
        for i in range(min(n, len(decode_parms))):
            if isinstance(decode_parms[i], dict):
                out[i] = _dic_norm(decode_parms[i])
        return out
    return [{} for _ in range(n)]


def decodificar_datos(datos, filtros, decode_parms=None, *, registro=None,
                      limites=None, consumir=None):
    """Decodifica un stream PDF (``/Filter`` nombre/array y ``/DecodeParms``).

    Aplica los filtros push en orden (incluidos predictores ``Predictor`` > 1
    con ``Colors``/``Columns``/``BitsPerComponent``, arrays y ``DecodeParms``)
    y devuelve los bytes decodificados.  ``filtros`` puede ser un nombre, un
    array de nombres o pares ``(nombre, params)``.  Si se pasa ``consumir``
    (objeto o callable byte) los bytes también se entregan allí.
    """
    if isinstance(filtros, (str, bytes, bytearray, dict)):
        filtros = [filtros]
    if isinstance(filtros, (list, tuple)) and filtros and all(
            isinstance(x, (tuple, list)) and len(x) == 2
            and isinstance(x[0], (str, bytes, bytearray))
            for x in filtros):
        nombres = normalizar_filtros([x[0] for x in filtros])
        params = normalizar_decode_parms([x[0] for x in filtros],
                                         decode_parms)
        cadena = []
        for i, (nombre, (_, p_par)) in enumerate(zip(nombres, filtros)):
            pp = dict(p_par or {})
            if decode_parms is not None:
                pp.update(params[i])
            cadena.append((nombre, pp))
    else:
        if isinstance(filtros, (list, tuple)):
            lista = []
            for x in filtros:
                if isinstance(x, bytes):
                    x = x.decode('latin-1')
                elif isinstance(x, dict):
                    # array con diccionario DecodeParms no es un filtro
                    continue
                lista.append(str(x))
            filtros = lista
        elif isinstance(filtros, bytes):
            filtros = filtros.decode('latin-1')
        nombres = normalizar_filtros(filtros)
        params = normalizar_decode_parms(nombres, decode_parms)
        cadena = list(zip(nombres, params))
    sink = _SumideroBytes()
    entrada = crear_cadena_filtros(cadena, sink, registro=registro,
                                   limites=limites)
    datos = bytes(datos)
    if consumir is not None:
        if hasattr(consumir, 'empujar_bytes') or hasattr(
                consumir, 'empujar_byte'):
            def entregar(d):
                if hasattr(consumir, 'empujar_bytes'):
                    consumir.empujar_bytes(d)
                else:
                    for b in d:
                        consumir.empujar_byte(b)
        else:
            def entregar(d):
                for b in d:
                    consumir(b)
        entrada.empujar_bytes(datos)
        entrada.cerrar()
        res = bytes(sink.datos)
        entregar(res)
        if hasattr(consumir, 'cerrar'):
            consumir.cerrar()
        return res
    entrada.empujar_bytes(datos)
    entrada.cerrar()
    return bytes(sink.datos)


# ---------------------------------------------------------------------------
# Especificación de imagen PDF
# ---------------------------------------------------------------------------

_CLAVES_ABREV = {
    'W': 'Width', 'H': 'Height', 'BPC': 'BitsPerComponent',
    'CS': 'ColorSpace', 'D': 'Decode', 'F': 'Filter', 'DP': 'DecodeParms',
    'IM': 'ImageMask', 'I': 'Interpolate', 'L': 'Length',
    'SM': 'SMask', 'M': 'Mask', 'MT': 'Matte', 'Intent': 'Intent',
}

_CLAVES_ABREV_INV = {v: k for k, v in _CLAVES_ABREV.items()}


def _clave_canonica(k):
    if isinstance(k, (bytes, bytearray)):
        k = k.decode('latin-1')
    k = str(k).lstrip('/')
    return _CLAVES_ABREV.get(k, k)


def _dic_norm(dic):
    out = {}
    if not dic:
        return out
    for k, v in dic.items():
        out[_clave_canonica(k)] = v
    return out


def _cadena(v):
    if isinstance(v, (bytes, bytearray)):
        return v.decode('latin-1')
    return str(v)


def _num(v, defecto=0):
    if v is None:
        return defecto
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, (bytes, bytearray)):
        v = v.decode('latin-1')
    v = str(v).strip()
    try:
        return int(v)
    except ValueError:
        return float(v)


def _bool(v):
    if isinstance(v, str):
        return v.strip().lower() not in ('', 'false', '0', 'no', 'null')
    return bool(v)


def _clamp(v, lo, hi):
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v


def _rnd_half_up(x):
    return int(math.floor(x + 0.5))


def decode8(v, dmin, dmax):
    """Mapea una muestra 8 bpc con /Decode [dmin,dmax] a 0..255 (como imagenes)."""
    x = (dmin + (v / 255.0) * (dmax - dmin)) * 255.0
    return _clamp(_rnd_half_up(x), 0, 255)


def decode_muestra(v, bpc, dmin, dmax):
    """Mapea una muestra de ``bpc`` bits con /Decode a 0..255."""
    if bpc == 8:
        return decode8(v, dmin, dmax)
    maxv = (1 << bpc) - 1
    x = (dmin + (v / float(maxv)) * (dmax - dmin)) * 255.0
    return _clamp(_rnd_half_up(x), 0, 255)


def decode_indice(v, bpc, dmin, dmax, hival):
    """Mapea una muestra de índice con /Decode a 0..hival."""
    if bpc == 8:
        x = (dmin + (v / 255.0) * (dmax - dmin))
    else:
        maxv = (1 << bpc) - 1
        x = dmin + (v / float(maxv)) * (dmax - dmin)
    return _clamp(_rnd_half_up(x), 0, hival)


def cmyk_a_rgb(c, m, y, k):
    """CMYK 0..255 a RGB con redondeo entero (como imagenes.py)."""
    r = ((255 - c) * (255 - k) + 127) // 255
    g = ((255 - m) * (255 - k) + 127) // 255
    b = ((255 - y) * (255 - k) + 127) // 255
    return (r, g, b)


def paleta_desde_bytes(lookup, hival, base='rgb'):
    """Expande un lookup /Indexed a lista de tuplas RGB (hasta hival)."""
    if isinstance(lookup, (list, tuple)):
        lookup = bytes(int(x) & 255 for x in lookup)
    n = hival + 1
    out = []
    for i in range(n):
        if base == 'rgb':
            if 3 * i + 2 < len(lookup):
                out.append((lookup[3 * i], lookup[3 * i + 1],
                            lookup[3 * i + 2]))
            else:
                out.append((0, 0, 0))
        elif base == 'gray':
            g = lookup[i] if i < len(lookup) else 0
            out.append((g, g, g))
        elif base == 'cmyk':
            if 4 * i + 3 < len(lookup):
                c, m, y, k = lookup[4 * i:4 * i + 4]
                out.append(cmyk_a_rgb(c, m, y, k))
            else:
                out.append((0, 0, 0))
        else:
            raise ErrorFormato('base de paleta no soportada: %r' % base)
    return out


def _resolver_valor(v, resolver):
    if resolver is not None and not isinstance(v, (bytes, bytearray, str,
                                                   int, float, bool, list,
                                                   tuple, dict)):
        try:
            return resolver(v)
        except Exception:
            return v
    return v


def _parse_colorspace(cs, resolver=None):
    """Devuelve ``(espacio, ncomp, paleta, hival, decode_defecto)``.

    ``espacio`` es 'gray'/'rgb'/'cmyk'/'indexed'.  Para Indexed ``paleta``
    es la lista RGB y ``hival`` el índice máximo.
    """
    cs = _resolver_valor(cs, resolver)
    if cs is None:
        return 'gray', 1, None, 0, [(0.0, 1.0)]
    if isinstance(cs, (list, tuple)):
        if not cs:
            return 'gray', 1, None, 0, [(0.0, 1.0)]
        familia = cs[0]
        if isinstance(familia, (bytes, bytearray)):
            familia = familia.decode('latin-1')
        familia = str(familia).lstrip('/')
        if familia in ('Indexed', 'I'):
            if len(cs) < 4:
                raise ErrorFormato('ColorSpace Indexed incompleto')
            base_esp, base_n, _, _, _ = _parse_colorspace(cs[1], resolver)
            if base_esp == 'indexed':
                raise ErrorFormato('Indexed sobre Indexed no permitido')
            hival = int(_num(cs[2]))
            lookup = _resolver_valor(cs[3], resolver)
            if isinstance(lookup, str):
                lookup = lookup.encode('latin-1')
            if not isinstance(lookup, (bytes, bytearray)):
                try:
                    lookup = bytes(lookup)
                except Exception:
                    lookup = b''
            paleta = paleta_desde_bytes(lookup, hival, base_esp)
            return 'indexed', 1, paleta, hival, [(0.0, float((1 << 8) - 1))]
        if familia in ('ICCBased', 'CalGray', 'CalRGB', 'DeviceGray',
                       'G', 'DeviceRGB', 'RGB', 'DeviceCMYK', 'CMYK',
                       'Pattern'):
            if familia in ('DeviceGray', 'G', 'CalGray'):
                return 'gray', 1, None, 0, [(0.0, 1.0)]
            if familia in ('DeviceRGB', 'RGB', 'CalRGB'):
                return 'rgb', 3, None, 0, [(0.0, 1.0)] * 3
            if familia in ('DeviceCMYK', 'CMYK'):
                return 'cmyk', 4, None, 0, [(0.0, 1.0)] * 4
            if familia == 'ICCBased':
                alt = cs[1] if len(cs) > 1 else None
                if isinstance(alt, dict):
                    n = int(_num(alt.get('N', 3)))
                    perfil = alt.get('Alternate') or {
                        1: 'DeviceGray', 3: 'DeviceRGB', 4: 'DeviceCMYK'
                    }.get(n, 'DeviceRGB')
                    return _parse_colorspace(perfil, resolver)
                if isinstance(alt, (int, float)):
                    n = int(alt)
                    perfil = {1: 'DeviceGray', 3: 'DeviceRGB',
                              4: 'DeviceCMYK'}.get(n, 'DeviceRGB')
                    return _parse_colorspace(perfil, resolver)
            raise FiltroNoDisponible('ColorSpace %r no soportado' % (familia,))
        if familia in ('Separation', 'DeviceN'):
            # Aproximación honesta: el alternativo (si es Device*).
            if len(cs) >= 3:
                try:
                    esp, n, pal, hv, dec = _parse_colorspace(cs[2], resolver)
                    return esp, n, pal, hv, dec
                except Exception:
                    pass
            raise FiltroNoDisponible('ColorSpace %r no soportado' % familia)
        raise FiltroNoDisponible('ColorSpace %r no soportado' % (familia,))
    nombre = _cadena(cs).lstrip('/')
    if nombre in ('DeviceGray', 'G', 'CalGray'):
        return 'gray', 1, None, 0, [(0.0, 1.0)]
    if nombre in ('DeviceRGB', 'RGB', 'CalRGB'):
        return 'rgb', 3, None, 0, [(0.0, 1.0)] * 3
    if nombre in ('DeviceCMYK', 'CMYK'):
        return 'cmyk', 4, None, 0, [(0.0, 1.0)] * 4
    raise FiltroNoDisponible('ColorSpace %r no soportado' % nombre)


class SpecImagen:
    """Parámetros de una imagen PDF (diccionario ya interpretado).

    Atributos principales: ``W,H,bpc,espacio,ncomp,decode,paleta,hival,
    image_mask,invertir_mascara,mask_color_key,mask_spec,smask_spec,matte,
    interpolate,filtros`` (lista de ``(nombre_canonico, params)``).
    """

    def __init__(self, W, H, espacio='gray', bpc=8, decode=None, paleta=None,
                 hival=None, image_mask=False, mask_color_key=None,
                 mask_spec=None, smask_spec=None, matte=None, interpolate=False,
                 filtros=None, diccionario=None):
        W = int(W)
        H = int(H)
        if W <= 0 or H <= 0:
            raise ErrorFormato('dimensiones de imagen inválidas %dx%d' % (W, H))
        self.W = W
        self.H = H
        if (not image_mask and isinstance(espacio, str)
                and espacio.lstrip('/') == 'mask'):
            image_mask = True
        self.image_mask = bool(image_mask)
        if self.image_mask:
            self.espacio = 'mask'
            self.bpc = 1
            self.ncomp = 1
            self.paleta = None
            self.hival = 1
            if decode is None:
                decode = [(0.0, 1.0)]
        else:
            nombre = _cadena(espacio if not isinstance(espacio, (list, tuple))
                             else espacio).lstrip('/') if not isinstance(
                                 espacio, (list, tuple)) else ''
            if nombre in ('gray', 'rgb', 'cmyk', 'indexed'):
                esp = nombre
                nc = {'gray': 1, 'rgb': 3, 'cmyk': 4, 'indexed': 1}[esp]
                pal = paleta
                hv = hival
                dec_def = ([(0.0, 1.0)] if esp == 'gray' else
                           [(0.0, 1.0)] * nc if esp in ('rgb', 'cmyk') else
                           [(0.0, float((1 << int(bpc)) - 1))])
            elif isinstance(espacio, (list, tuple)):
                esp, nc, pal, hv, dec_def = _parse_colorspace(espacio)
            else:
                esp, nc, pal, hv, dec_def = _parse_colorspace(
                    nombre or 'DeviceGray')
            self.espacio = esp
            self.ncomp = nc
            self.bpc = int(bpc)
            if self.espacio == 'indexed':
                if pal is not None and paleta is not None:
                    pal = paleta
                    hv = hival if hival is not None else len(pal) - 1
            if self.bpc not in (1, 2, 4, 8, 16):
                raise ErrorFormato('BitsPerComponent %r no soportado' % bpc)
            self.paleta = pal
            self.hival = hv if hv is not None else (
                (len(pal) - 1) if pal else 0)
            if self.espacio == 'indexed':
                if pal is None or len(pal) == 0:
                    raise ErrorFormato('Indexed sin paleta')
                # La paleta se recorta a hival
                if len(pal) > self.hival + 1:
                    pal = pal[:self.hival + 1]
                self.paleta = pal
                if decode is None:
                    decode = [(0.0, float((1 << self.bpc) - 1))]
            else:
                if decode is None:
                    decode = dec_def
        self.decode = [tuple(float(x) for x in p) for p in decode]
        self.invertir_mascara = (self.espacio == 'mask'
                                 and self.decode[0][0] > self.decode[0][1])
        self.mask_color_key = mask_color_key
        self.mask_spec = mask_spec
        self.smask_spec = smask_spec
        self.matte = matte
        self.interpolate = bool(interpolate)
        self.filtros = list(filtros or [])
        # CCITT en imágenes PDF: /Columns y /Rows ausentes se toman del
        # ancho/alto de la imagen (mismo criterio que parametros_ccitt).
        _fnorm = []
        for _nf, _pf in self.filtros:
            _pf = dict(_pf or {})
            if _nf == 'CCITTFaxDecode':
                if not any(str(_k).lstrip('/') == 'Columns' for _k in _pf):
                    _pf['Columns'] = self.W
                if not any(str(_k).lstrip('/') == 'Rows' for _k in _pf):
                    _pf['Rows'] = self.H
            _fnorm.append((_nf, _pf))
        self.filtros = _fnorm
        self.diccionario = diccionario or {}

    @classmethod
    def desde_diccionario(cls, dic, resolver=None):
        """Construye un ``SpecImagen`` desde un diccionario PDF.

        ``dic`` puede usar claves con o sin ``/`` y abreviaturas inline.  Los
        valores pueden ser bytes, str, números, listas o dicts.  ``resolver``
        (opcional) convierte referencias opacas (``SMask``, ``Mask``,
        ``Indexed lookup``) en diccionarios/bytes.
        """
        d = _dic_norm(dic)
        W = int(_num(d.get('Width', d.get('W', 0))))
        H = int(_num(d.get('Height', d.get('H', 0))))
        if W <= 0 or H <= 0:
            raise ErrorFormato('imagen sin /Width o /Height válidos')
        image_mask = _bool(d.get('ImageMask', d.get('IM', False)))
        bpc = int(_num(d.get('BitsPerComponent', d.get('BPC', 8)), 8))
        cs = d.get('ColorSpace', d.get('CS'))
        if resolver is not None and cs is not None:
            cs = _resolver_valor(cs, resolver)
        if image_mask:
            espacio = 'mask'
            paleta = None
            hival = 1
        elif cs is None:
            espacio = 'DeviceGray'
            paleta = None
            hival = None
        else:
            espacio, ncomp, paleta, hival, _ = _parse_colorspace(cs, resolver)
        dec_raw = d.get('Decode', d.get('D'))
        decode = None
        if dec_raw is not None:
            if isinstance(dec_raw, (bytes, bytearray)):
                dec_raw = dec_raw.decode('latin-1').replace('[', ' ').replace(
                    ']', ' ').split()
            valores = [float(_num(x)) for x in dec_raw]
            if len(valores) < 2 or len(valores) % 2:
                raise ErrorFormato('/Decode con longitud inválida')
            decode = [(valores[i], valores[i + 1])
                      for i in range(0, len(valores), 2)]
        # Filtros y DecodeParms
        f_raw = d.get('Filter', d.get('F'))
        nombres = normalizar_filtros(f_raw)
        dp_raw = d.get('DecodeParms', d.get('DP'))
        if isinstance(dp_raw, (list, tuple)):
            params_list = []
            for i in range(len(nombres)):
                p = dp_raw[i] if i < len(dp_raw) else None
                if isinstance(p, dict):
                    p = _dic_norm(p)
                params_list.append(p or {})
        elif isinstance(dp_raw, dict):
            p = _dic_norm(dp_raw)
            if len(nombres) <= 1:
                params_list = [p]
            else:
                params_list = [p] + [{}] * (len(nombres) - 1)
        else:
            params_list = [{} for _ in nombres]
        filtros = [(nombres[i], params_list[i]) for i in range(len(nombres))]
        # Máscaras
        mask_raw = d.get('Mask', d.get('M'))
        mask_color_key = None
        mask_spec = None
        if mask_raw is not None:
            if isinstance(mask_raw, (list, tuple)):
                vals = [float(_num(x)) for x in mask_raw]
                if len(vals) % 2:
                    raise ErrorFormato('/Mask color-key impar')
                mask_color_key = [(vals[i], vals[i + 1])
                                  for i in range(0, len(vals), 2)]
            elif isinstance(mask_raw, dict):
                mask_spec = cls.desde_diccionario(mask_raw, resolver=resolver)
            elif isinstance(mask_raw, SpecImagen):
                mask_spec = mask_raw
            else:
                rv = _resolver_valor(mask_raw, resolver)
                if isinstance(rv, dict):
                    mask_spec = cls.desde_diccionario(rv, resolver=resolver)
        smask_raw = d.get('SMask', d.get('SM'))
        smask_spec = None
        matte = d.get('Matte', d.get('MT'))
        if smask_raw is not None and smask_raw is not False:
            if isinstance(smask_raw, SpecImagen):
                smask_spec = smask_raw
                matte = matte if matte is not None else smask_spec.matte
            else:
                rv = _resolver_valor(smask_raw, resolver)
                if isinstance(rv, dict):
                    smask_spec = cls.desde_diccionario(rv, resolver=resolver)
                    if matte is None:
                        matte = smask_spec.matte
        if matte is not None:
            if isinstance(matte, (list, tuple)):
                matte = tuple(float(_num(x)) for x in matte)
            else:
                matte = (float(_num(matte)),)
        interf = _bool(d.get('Interpolate', d.get('I', False)))
        spec = cls(W, H, espacio=espacio, bpc=bpc, decode=decode,
                   paleta=paleta, hival=hival, image_mask=image_mask,
                   mask_color_key=mask_color_key, mask_spec=mask_spec,
                   smask_spec=smask_spec, matte=matte, interpolate=interf,
                   filtros=filtros, diccionario=d)
        return spec

    @property
    def row_bytes(self):
        if self.image_mask:
            return (self.W + 7) // 8
        if self.espacio == 'indexed':
            return (self.W * self.bpc + 7) // 8
        return (self.W * self.ncomp * self.bpc + 7) // 8

    @property
    def nbytes(self):
        """Bytes crudos esperados (puede ser enorme; no se reserva)."""
        return self.H * self.row_bytes

    def tiene_predictor(self):
        for _, p in self.filtros:
            try:
                if int((p or {}).get('Predictor', 1)) not in (0, 1):
                    return True
            except Exception:
                pass
        return False

    def con_smask(self, smask_spec):
        self.smask_spec = smask_spec
        return self


# ---------------------------------------------------------------------------
# Geometría de colocación y remuestreo streaming
# ---------------------------------------------------------------------------

def _G(x, out_n, src_n):
    return (2 * x * out_n * 256 + src_n) // (2 * src_n)


def geometria_box(W, H, OW, OH):
    """Tablas de pesos Q8 del box separable (idénticas a imagenes.py).

    Devuelve ``h_ini, h_n, h_x, h_w`` (partición horizontal normalizada a
    256), ``wy_a, wy_b, vfin`` (peso vertical y fin de fila de salida),
    ``T`` (celdas horizontales).  Suma de pesos de cada salida = 256.
    """
    if OW > W or OH > H:
        raise ValueError('box exige OW <= W y OH <= H')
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
    h_ini, h_n, h_x, h_w = [], [], [], []
    for s in range(OW):
        if not cols[s]:
            raise ErrorFormato('box: columna de salida vacía %d' % s)
        h_ini.append(len(h_x))
        h_n.append(len(cols[s]))
        for x, w in cols[s]:
            h_x.append(x)
            h_w.append(w)
    wy_a, wy_b, vfin = [], [], []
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
    if oy != OH or used != 0:
        raise ErrorFormato('box: geometría vertical incoherente')
    return {'h_ini': h_ini, 'h_n': h_n, 'h_x': h_x, 'h_w': h_w,
            'T': len(h_x), 'wy_a': wy_a, 'wy_b': wy_b, 'vfin': vfin}


def geometria_bilinear(W, H, OW, OH):
    """Mapas de interpolación bilineal Q8 por columna/fila de salida."""
    cols = []
    for s in range(OW):
        sx = (s + 0.5) * W / OW - 0.5
        if sx <= 0 or W == 1:
            x0 = x1 = 0
            wx8 = 0
        elif sx >= W - 1:
            x0 = x1 = W - 1
            wx8 = 0
        else:
            x0 = int(math.floor(sx))
            x1 = x0 + 1
            wx8 = int(round((sx - x0) * 256.0))
        cols.append((x0, x1, wx8))
    filas = []
    for oy in range(OH):
        sy = (oy + 0.5) * H / OH - 0.5
        if sy <= 0 or H == 1:
            y0 = y1 = 0
            wy8 = 0
        elif sy >= H - 1:
            y0 = y1 = H - 1
            wy8 = 0
        else:
            y0 = int(math.floor(sy))
            y1 = y0 + 1
            wy8 = int(round((sy - y0) * 256.0))
        filas.append((y0, y1, wy8))
    return {'cols': cols, 'filas': filas}


@dataclass
class Geometria:
    """Colocación de la imagen en el framebuffer (coordenadas de página)."""
    W: int
    H: int
    OW: int
    OH: int
    DX: int = 0
    DY: int = 0
    FW: int | None = None
    FH: int | None = None
    escala: str = 'nearest'
    flip_x: bool = False
    flip_y: bool = False
    recorte: tuple | None = None  # (x0, y0, x1, y1) en píxeles fuente

    def __post_init__(self):
        self.OW = int(self.OW)
        self.OH = int(self.OH)
        self.DX = int(self.DX)
        self.DY = int(self.DY)
        if self.OW <= 0 or self.OH <= 0:
            raise ValueError('OW/OH deben ser positivos')
        if self.escala not in ('nearest', 'box', 'bilinear'):
            raise ValueError('escala %r no soportada' % (self.escala,))
        if self.escala == 'box' and (self.OW > self.W or self.OH > self.H):
            raise ValueError('box exige OW <= W y OH <= H')
        if self.FW is None:
            self.FW = max(self.DX + self.OW, self.OW)
        if self.FH is None:
            self.FH = max(self.DY + self.OH, self.OH)
        self.FW = int(self.FW)
        self.FH = int(self.FH)
        if self.recorte is not None:
            x0, y0, x1, y1 = (int(v) for v in self.recorte)
            if not (0 <= x0 < x1 <= self.W and 0 <= y0 < y1 <= self.H):
                raise ValueError('recorte fuera de la imagen')
            self.recorte = (x0, y0, x1, y1)

    def columnas_visibles(self):
        """Lista ``(fx, s)`` de columnas de salida visibles ordenadas por x."""
        out = []
        for s in range(self.OW):
            fx = self.DX + (self.OW - 1 - s if self.flip_x else s)
            if 0 <= fx < self.FW:
                out.append((fx, s))
        out.sort()
        return out

    def fila_destino(self, oy):
        return self.DY + (self.OH - 1 - oy if self.flip_y else oy)

    def mapa_nearest(self):
        cols = []
        for s in range(self.OW):
            sx = min(self.W - 1, ((2 * s + 1) * self.W) // (2 * self.OW))
            cols.append(sx)
        rows = []
        for oy in range(self.OH):
            sy = min(self.H - 1, ((2 * oy + 1) * self.H) // (2 * self.OH))
            rows.append(sy)
        return cols, rows


def geometria_desde_ctm(ctm, W, H, FW, FH, ancho_pagina, alto_pagina,
                        escala='box', recorte=None):
    """Colocación axis-aligned a partir de la CTM PDF (unidad -> usuario).

    ``ctm = (a, b, c, d, e, f)`` transforma ``(u, v)`` de la imagen (cuadrado
    unidad) a coordenadas de página con origen abajo-izquierda.  Se mapean
    las cuatro esquinas a píxeles del framebuffer (``y`` hacia abajo) y se
    obtiene el rectángulo envolvente, los volteos y (si procede) el
    intercambio de ejes.  Se rechazan rotaciones/cizallas no alineadas con
    los ejes (``b``/``c`` distintos de 0) porque el consumidor streaming no
    puede transponer filas; para giros de 90° se puede usar una caché.
    """
    a, b, c, d, e, f = (float(x) for x in ctm)
    if abs(b) > 1e-9 or abs(c) > 1e-9:
        raise NotImplementedError(
            'CTM con rotación/cizalla no alineada: usar caché de imagen')
    def a_fb(x, y):
        return (x * FW / float(ancho_pagina),
                (alto_pagina - y) * FH / float(alto_pagina))
    esquinas = []
    for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)):
        x = a * u + c * v + e
        y = b * u + d * v + f
        esquinas.append(a_fb(x, y))
    xs = [p[0] for p in esquinas]
    ys = [p[1] for p in esquinas]
    x0 = min(xs)
    x1 = max(xs)
    y0 = min(ys)
    y1 = max(ys)
    DX = int(round(x0))
    DY = int(round(y0))
    OW = max(1, int(round(x1 - x0)))
    OH = max(1, int(round(y1 - y0)))
    flip_x = a < 0
    # En espacio PDF v=1 es arriba (fila fuente 0); con d>0 la fila 0 queda
    # arriba en pantalla (flip_y=False); con d<0 queda abajo (flip_y=True).
    flip_y = d < 0
    return Geometria(W, H, OW, OH, DX=DX, DY=DY, FW=FW, FH=FH,
                     escala=escala, flip_x=flip_x, flip_y=flip_y,
                     recorte=recorte)


# ---------------------------------------------------------------------------
# Salidas (framebuffer o callback por fila)
# ---------------------------------------------------------------------------

class Salida:
    """Interfaz de salida de filas RGBA del consumidor."""

    def fila(self, y, x0, rgba):
        raise NotImplementedError

    def cerrar(self):
        pass


class SalidaCallback(Salida):
    """Callback ``fn(y, x0, rgba_bytes)`` por fila visible.

    ``y`` es la fila del framebuffer, ``x0`` la primera columna y ``rgba``
    trae ``4*ancho`` bytes (R,G,B,A por píxel) en orden de pantalla.
    """

    def __init__(self, fn):
        self.fn = fn
        self.filas = 0

    def fila(self, y, x0, rgba):
        self.filas += 1
        self.fn(y, x0, bytes(rgba))


class SalidaFramebuffer(Salida):
    """Escribe filas RGBA en un framebuffer RGB o RGBA existente.

    Con ``canales=3`` compone con alfa sobre el contenido actual (si
    ``a==255`` escribe directo; ``a==0`` no toca; si no, mezcla
    ``(src*a + dst*(255-a) + 127)//255``).  Con ``canales=4`` escribe RGBA
    directo.  ``fb`` puede ser ``bytearray`` o lista de enteros.
    """

    def __init__(self, fb, FW, FH, canales=3):
        if canales not in (3, 4):
            raise ValueError('canales debe ser 3 o 4')
        self.fb = fb
        self.FW = int(FW)
        self.FH = int(FH)
        self.canales = int(canales)
        if len(fb) < self.FW * self.FH * canales:
            raise ValueError('framebuffer demasiado pequeño')

    def fila(self, y, x0, rgba):
        if y < 0 or y >= self.FH:
            return
        nx = len(rgba) // 4
        if x0 < 0:
            rgba = rgba[-4 * x0:]
            nx += x0
            x0 = 0
        if x0 + nx > self.FW:
            nx = self.FW - x0
        fb = self.fb
        if self.canales == 4:
            base = (y * self.FW + x0) * 4
            fb[base:base + 4 * nx] = rgba[:4 * nx]
            return
        for i in range(nx):
            r = rgba[4 * i]
            g = rgba[4 * i + 1]
            b = rgba[4 * i + 2]
            a = rgba[4 * i + 3]
            if a == 0:
                continue
            idx = (y * self.FW + x0 + i) * 3
            if a == 255:
                fb[idx] = r
                fb[idx + 1] = g
                fb[idx + 2] = b
            else:
                inv = 255 - a
                fb[idx] = (r * a + fb[idx] * inv + 127) // 255
                fb[idx + 1] = (g * a + fb[idx + 1] * inv + 127) // 255
                fb[idx + 2] = (b * a + fb[idx + 2] * inv + 127) // 255


def inicializar_framebuffer(fb, FW, FH, color=(255, 255, 255), canales=3):
    """Rellena ``fb`` con un color liso (RGB o RGBA)."""
    if canales == 3:
        fila = bytes(color[:3]) * FW
    else:
        c = tuple(color) + ((255,) if len(color) == 3 else ())
        fila = bytes(c[:4]) * FW
    for y in range(FH):
        fb[y * FW * canales:(y + 1) * FW * canales] = fila


# ---------------------------------------------------------------------------
# Máscaras: color-key, esténcil y suave (SMask)
# ---------------------------------------------------------------------------

class MascaraEstencil:
    """Máscara de 1 bit por píxel empaquetada MSB-first (esténcil /Mask).

    ``opaco(x, y)`` devuelve True si el píxel de la imagen base se pinta.
    ``es_image_mask=True`` invierte el criterio por defecto: en ``/ImageMask``
    el bit 0 pinta con el color actual y el 1 es transparente; en ``/Mask``
    esténcil el 1 es opaco.  ``invertir`` intercambia ambos (``/Decode [1 0]``).
    """

    def __init__(self, W, H, bits, es_image_mask=False, invertir=False):
        self.W = int(W)
        self.H = int(H)
        self.bits = bytes(bits)
        self.fila_bytes = (self.W + 7) // 8
        if len(self.bits) < self.H * self.fila_bytes:
            raise ErrorFormato('máscara esténcil truncada')
        self.es_image_mask = bool(es_image_mask)
        self.invertir = bool(invertir)

    def bit(self, x, y):
        if x < 0 or y < 0 or x >= self.W or y >= self.H:
            return 0
        by = self.bits[y * self.fila_bytes + (x >> 3)]
        return (by >> (7 - (x & 7))) & 1

    def opaco(self, x, y):
        b = self.bit(x, y)
        if self.es_image_mask:
            pinta = (b == 1) if self.invertir else (b == 0)
            return pinta
        return (b == 0) if self.invertir else (b == 1)


class MascaraSuaveBytes:
    """``/SMask`` gris 8 bpc materializado (W*H bytes; acotado por límites)."""

    def __init__(self, W, H, alfa):
        self.W = int(W)
        self.H = int(H)
        self.alfa = bytes(alfa)
        if len(self.alfa) < self.W * self.H:
            raise ErrorFormato('SMask truncada')

    def alpha(self, x, y):
        if x < 0:
            x = 0
        elif x >= self.W:
            x = self.W - 1
        if y < 0:
            y = 0
        elif y >= self.H:
            y = self.H - 1
        return self.alfa[y * self.W + x]


class MascaraSuavePorFuncion:
    """Envoltorio perezoso para SMask grandes: ``fn(x, y) -> 0..255``."""

    def __init__(self, W, H, fn):
        self.W = int(W)
        self.H = int(H)
        self.fn = fn

    def alpha(self, x, y):
        return int(self.fn(x, y)) & 255


def _decodificar_bytes(spec, datos_comprimidos, limites=None,
                       registro=None):
    """Aplica la cadena de filtros de ``spec`` y devuelve los bytes crudos."""
    limites = limites or Limites()
    out = bytearray()
    tope = limites.max_mascara

    class _Captura(FiltroPush):
        def empujar_byte(self, byte):
            if len(out) >= tope:
                raise LimiteMemoria('stream auxiliar supera %d bytes' % tope)
            out.append(byte)

        def empujar_bytes(self, datos):
            if len(out) + len(datos) > tope:
                raise LimiteMemoria('stream auxiliar supera %d bytes' % tope)
            out.extend(datos)

    cadena = crear_cadena_filtros(spec.filtros, _Captura(), registro=registro,
                                  limites=limites)
    cadena.empujar_bytes(bytes(datos_comprimidos))
    cadena.cerrar()
    return bytes(out)


def decodificar_mascara(spec, datos_comprimidos=None, *, datos_crudos=None,
                        limites=None, registro=None,
                        como_image_mask=False):
    """Decodifica un ``/Mask`` esténcil (o ``/ImageMask``) a ``MascaraEstencil``.

    Por defecto interpreta la máscara como **esténcil explícito** (``/Mask``
    stream): bit 0 = transparente, bit 1 = opaco (invertido con
    ``/Decode [1 0]``).  Con ``como_image_mask=True`` usa la convención de
    ``/ImageMask`` pintado con el color actual: bit 0 = pinta, bit 1 =
    transparente.  Si se pasa ``datos_crudos`` se usan tal cual (sin
    filtros).  El resultado se guarda empaquetado (W*H/8 bytes) y comprobado
    contra ``limites.max_mascara``.
    """
    limites = limites or Limites()
    W, H = spec.W, spec.H
    if (W * H + 7) // 8 > limites.max_mascara:
        raise LimiteMemoria('máscara esténcil %dx%d excede el tope' % (W, H))
    if datos_crudos is None:
        if datos_comprimidos is None:
            raise ValueError('faltan datos de máscara')
        raw = _decodificar_bytes(spec, datos_comprimidos, limites=limites,
                                 registro=registro)
    else:
        raw = bytes(datos_crudos)
    rb = (W + 7) // 8
    if len(raw) < rb * H:
        raise ErrorFormato('máscara esténcil: faltan bytes (%d < %d)'
                           % (len(raw), rb * H))
    invertir = spec.invertir_mascara
    return MascaraEstencil(W, H, raw[:rb * H],
                           es_image_mask=bool(como_image_mask),
                           invertir=invertir)


def decodificar_smask(spec_smask, datos_comprimidos=None, *,
                      datos_crudos=None, limites=None, registro=None):
    """Decodifica un ``/SMask`` gris 8 bpc a ``MascaraSuaveBytes``.

    Admite bpc 8 (directo) y 16 (se escala a 8 bits).  Comprueba
    ``W*H <= limites.max_mascara``.  Para SMask mayores, construir un
    ``MascaraSuavePorFuncion`` o decodificar por bandas.
    """
    limites = limites or Limites()
    if spec_smask.espacio not in ('gray', 'indexed', 'mask'):
        raise ErrorFormato('SMask debe ser DeviceGray')
    W, H = spec_smask.W, spec_smask.H
    if W * H > limites.max_mascara:
        raise LimiteMemoria('SMask %dx%d (%d bytes) excede el tope %d'
                            % (W, H, W * H, limites.max_mascara))
    if datos_crudos is None:
        if datos_comprimidos is None:
            raise ValueError('faltan datos de SMask')
        raw = _decodificar_bytes(spec_smask, datos_comprimidos,
                                 limites=limites, registro=registro)
    else:
        raw = bytes(datos_crudos)
    bpc = spec_smask.bpc
    rb = spec_smask.row_bytes
    if len(raw) < rb * H:
        raise ErrorFormato('SMask truncada')
    dmin, dmax = spec_smask.decode[0]
    alfa = bytearray(W * H)
    if bpc == 8:
        lut = bytes(decode8(v, dmin, dmax) for v in range(256))
        for y in range(H):
            base = y * rb
            alfa[y * W:(y + 1) * W] = bytes(lut[v] for v in raw[base:base + W])
    elif bpc == 16:
        pos = 0
        for y in range(H):
            base = y * rb
            for x in range(W):
                v = (raw[base + 2 * x] << 8) | raw[base + 2 * x + 1]
                alfa[pos] = decode_muestra(v, 16, dmin, dmax)
                pos += 1
    else:
        maxv = (1 << bpc) - 1
        for y in range(H):
            base = y * rb
            for x in range(W):
                bit = x * bpc
                by = raw[base + (bit >> 3)]
                desp = 8 - bpc - (bit & 7)
                v = (by >> desp) & maxv
                alfa[y * W + x] = decode_muestra(v, bpc, dmin, dmax)
    return MascaraSuaveBytes(W, H, alfa)


# ---------------------------------------------------------------------------
# Consumidor push de la imagen
# ---------------------------------------------------------------------------

class ConsumidorImagen:
    """Consumidor push de muestras crudas con remuestreo y color al vuelo.

    Lee bytes ya descomprimidos y con el predictor aplicado (interfaz
    ``empujar_byte``/``empujar_bytes``/``cerrar``) y entrega filas RGBA en
    ``salida``.  No almacena la imagen: como máximo guarda una fila cruda
    (``row_bytes``), los acumuladores ``O(OW)`` (box/bilinear) o la fila de
    salida.  Para ``nearest`` sólo decodifica las filas/columnas muestreadas.

    Parámetros de colocación: ``OW, OH`` (tamaño de salida), ``DX, DY``
    (esquina superior izquierda en el framebuffer), ``FW, FH`` (tamaño del
    framebuffer para recorte), ``escala`` ('nearest'|'box'|'bilinear'),
    ``flip_x``/``flip_y``, ``color_actual`` (ImageMask), ``recorte``
    (subrectángulo fuente ``(x0,y0,x1,y1)`` que pasa a ser la nueva rejilla
    de origen ``Wc x Hc``: si no se da ``OW``/``OH``, la salida es ``Wc x Hc``;
    el stream sigue trayendo las filas completas de la imagen original y las
    muestras fuera del recorte se leen y se ignoran).

    Máscaras: ``mascara`` (``MascaraEstencil``) para ``/Mask`` esténcil o
    ``ImageMask`` explícito; ``smask`` (``MascaraSuaveBytes``,
    ``MascaraSuavePorFuncion`` o tupla ``(W,H,bytes)``) para ``/SMask``;
    ``matte`` (tupla de componentes en 0..1) para deshacer preblending.
    """

    def __init__(self, spec, salida=None, *, OW=None, OH=None, DX=0, DY=0,
                 FW=None, FH=None, escala='nearest', flip_x=False, flip_y=False,
                 color_actual=(0, 0, 0), limites=None, mascara=None, smask=None,
                 matte=None, recorte=None, estricto=True):
        self.spec = spec
        self.limites = limites or Limites()
        W, H = spec.W, spec.H
        # Un recorte es un subrectángulo fuente (x0,y0,x1,y1) que se
        # convierte en la nueva rejilla de origen: la salida OW x OH se
        # mapea a Wc x Hc, pero el stream sigue trayendo las H filas
        # completas de W píxeles (las de fuera se leen y se ignoran).
        if recorte is not None:
            rx0, ry0, rx1, ry1 = (int(v) for v in recorte)
            if not (0 <= rx0 < rx1 <= W and 0 <= ry0 < ry1 <= H):
                raise ValueError('recorte fuera de la imagen')
            Wc, Hc = rx1 - rx0, ry1 - ry0
        else:
            rx0 = ry0 = 0
            Wc, Hc = W, H
        self.recorte = recorte
        self._rec_x0, self._rec_y0 = rx0, ry0
        self._rec_w, self._rec_h = Wc, Hc
        self.OW = int(OW if OW is not None else Wc)
        self.OH = int(OH if OH is not None else Hc)
        self.DX = int(DX)
        self.DY = int(DY)
        self.FW = int(FW if FW is not None else max(self.DX + self.OW,
                                                    self.OW))
        self.FH = int(FH if FH is not None else max(self.DY + self.OH,
                                                    self.OH))
        if escala == 'box' and self.OW == self.OH == 1 and (self.OW > W or self.OH > H):
            pass
        self.geo = Geometria(W, H, self.OW, self.OH, DX=self.DX, DY=self.DY,
                             FW=self.FW, FH=self.FH, escala=escala,
                             flip_x=flip_x, flip_y=flip_y, recorte=recorte)
        self.escala = escala
        self.flip_x = bool(flip_x)
        self.flip_y = bool(flip_y)
        self.color_actual = tuple(int(c) for c in color_actual)
        if len(self.color_actual) != 3:
            raise ValueError('color_actual debe ser RGB')
        self.salida = salida if salida is not None else SalidaCallback(
            lambda y, x0, row: None)
        self.estricto = bool(estricto)
        # Máscaras
        self.mascara = mascara if mascara is not None else None
        if self.mascara is None and spec.mask_spec is not None:
            raise ValueError('la imagen tiene /Mask esténcil: pasar mascara=')
        if smask is not None:
            if isinstance(smask, (tuple, list)) and len(smask) == 3:
                smask = MascaraSuaveBytes(*smask)
            self.smask = smask
        elif spec.smask_spec is not None and not isinstance(spec.smask_spec,
                                                             MascaraSuaveBytes):
            raise ValueError('la imagen tiene /SMask: pasar smask=')
        else:
            self.smask = None
        self.matte = matte if matte is not None else spec.matte
        if self.matte is not None:
            self.matte = tuple(float(x) for x in self.matte)
        if escala == 'bilinear' and (spec.image_mask or spec.mask_color_key
                                     or spec.mask_spec or self.mascara
                                     or self.smask is not None
                                     or self.matte is not None):
            raise NotImplementedError(
                'bilinear no soporta máscaras/SMask/Matte; usar box/nearest')
        # Límites de fila
        self.row_bytes = spec.row_bytes
        if self.row_bytes > self.limites.max_fila:
            raise LimiteMemoria('fila de imagen %d bytes excede %d'
                                % (self.row_bytes, self.limites.max_fila))
        n_escalares = 0
        if escala == 'box':
            geo_box = geometria_box(Wc, Hc, self.OW, self.OH)
            self.geo_box = geo_box
            n_escalares = 8 * self.OW
            if n_escalares > self.limites.max_acumuladores:
                raise LimiteMemoria('acumuladores box exceden el tope')
            self._h_ini = geo_box['h_ini']
            self._h_n = geo_box['h_n']
            self._h_x = [rx0 + x for x in geo_box['h_x']]
            self._h_w = geo_box['h_w']
            self._wy_a = geo_box['wy_a']
            self._wy_b = geo_box['wy_b']
            self._vfin = geo_box['vfin']
            self._acc = [[0, 0, 0, 0] for _ in range(self.OW)]
        elif escala == 'bilinear':
            self.geo_bilin = geometria_bilinear(Wc, Hc, self.OW, self.OH)
            n_escalares = 16 * self.OW
            if n_escalares > self.limites.max_acumuladores:
                raise LimiteMemoria('acumuladores bilinear exceden el tope')
            self._bilin_prev = None
        # Columnas visibles ordenadas por pantalla
        self._colvis = self.geo.columnas_visibles()
        self._x_ini = self._colvis[0][0] if self._colvis else 0
        self._s_vis = [s for _, s in self._colvis]
        # Prep por escala
        if escala == 'nearest':
            cols_sx = [min(Wc - 1, ((2 * s + 1) * Wc) // (2 * self.OW))
                       for s in range(self.OW)]
            rows_sy = [min(Hc - 1, ((2 * o + 1) * Hc) // (2 * self.OH))
                       for o in range(self.OH)]
            self._near_cols = [rx0 + x for x in cols_sx]
            self._near_rows = [ry0 + y for y in rows_sy]
            self._near_pend = {}
            for oy in range(self.OH):
                fy = self.geo.fila_destino(oy)
                if 0 <= fy < self.FH:
                    self._near_pend.setdefault(
                        ry0 + rows_sy[oy], []).append((oy, fy))
        elif escala == 'bilinear':
            # Ajustar coordenadas x al recorte; las filas se agrupan por la
            # fila fuente ABSOLUTA que completa el par.
            cols_b = [(x0 + rx0, x1 + rx0, w)
                      for (x0, x1, w) in self.geo_bilin['cols']]
            self.geo_bilin = {'cols': cols_b,
                              'filas': self.geo_bilin['filas']}
            self._bilin_pend = {}
            for oy, (y0, y1, wy8) in enumerate(self.geo_bilin['filas']):
                fy = self.geo.fila_destino(oy)
                if 0 <= fy < self.FH:
                    self._bilin_pend.setdefault(ry0 + y1, []).append(
                        (oy, fy, ry0 + y0, wy8))
        # LUTs de /Decode y paleta
        self._luts = []
        if spec.espacio != 'mask':
            if spec.espacio == 'indexed':
                dmin, dmax = spec.decode[0]
                lut = bytearray(1 << spec.bpc)
                for v in range(1 << spec.bpc):
                    lut[v] = decode_indice(v, spec.bpc, dmin, dmax,
                                           spec.hival) & 255
                self._luts = [lut]
                self._paleta = list(spec.paleta or [])
            else:
                for dmin, dmax in spec.decode:
                    lut = bytearray(1 << spec.bpc)
                    for v in range(1 << spec.bpc):
                        lut[v] = decode_muestra(v, spec.bpc, dmin, dmax) & 255
                    self._luts.append(lut)
        # Estado de alimentación
        self._buf = bytearray()
        self._y = 0
        self._oy_box = 0
        self._bytes_recibidos = 0
        self._filas_emitidas = 0
        self._completo = False
        self._cerrado = False
        self._errores = None
        self._recorte_offset = self.recorte

    # -- interfaz push ------------------------------------------------------
    def empujar_byte(self, byte):
        if self._cerrado or self._completo:
            return
        self._buf.append(byte & 255)
        self._bytes_recibidos += 1
        if len(self._buf) == self.row_bytes:
            self._procesar_fila()
            self._buf.clear()

    def empujar_bytes(self, datos):
        if self._cerrado or self._completo:
            return
        mv = memoryview(datos)
        pos = 0
        n = len(mv)
        while pos < n and not self._completo:
            falta = self.row_bytes - len(self._buf)
            if not falta:
                self._procesar_fila()
                self._buf.clear()
                continue
            tomar = min(falta, n - pos)
            self._buf.extend(mv[pos:pos + tomar])
            pos += tomar
            self._bytes_recibidos += tomar
            if len(self._buf) == self.row_bytes:
                self._procesar_fila()
                self._buf.clear()

    def cerrar(self):
        if self._cerrado:
            return
        self._cerrado = True
        if not self._completo:
            if self._buf:
                if self.estricto:
                    raise ErrorFormato(
                        'imagen truncada: %d bytes de %d filas'
                        % (self._bytes_recibidos, self.spec.nbytes))
                # rellenar fila incompleta con ceros y procesar
                self._buf.extend(b'\x00' * (self.row_bytes - len(self._buf)))
                self._procesar_fila()
                self._buf.clear()
            if self._y < self.spec.H:
                if self.estricto:
                    raise ErrorFormato(
                        'imagen truncada: %d de %d filas'
                        % (self._y, self.spec.H))
        self.salida.cerrar()

    # -- muestras crudas ----------------------------------------------------
    def _muestra(self, x, comp, y=None):
        """Extrae la muestra ``comp`` del píxel ``x`` de la fila actual."""
        spec = self.spec
        bpc = spec.bpc
        ncomp = spec.ncomp
        if y is not None and self.recorte is not None:
            pass
        if bpc == 8:
            return self._buf[x * ncomp + comp]
        if bpc == 16:
            off = (x * ncomp + comp) * 2
            return (self._buf[off] << 8) | self._buf[off + 1]
        bit = (x * ncomp + comp) * bpc
        byi = bit >> 3
        desp = 8 - bpc - (bit & 7)
        return (self._buf[byi] >> desp) & ((1 << bpc) - 1)

    def _raw_samples(self, x):
        return [self._muestra(x, c) for c in range(self.spec.ncomp)]

    def _color_key_enmascara(self, raw):
        pares = self.spec.mask_color_key
        if not pares:
            return False
        for c, v in enumerate(raw):
            if c >= len(pares):
                break
            mn, mx = pares[c]
            if not (mn <= v <= mx):
                return False
        return True

    def _pixel_rgba(self, x, y):
        """Decodifica el píxel fuente (x,y) a una tupla RGBA 0..255."""
        spec = self.spec
        if spec.espacio == 'mask':
            raw = self._muestra(x, 0, y)
            pinta = (raw == 1) if spec.invertir_mascara else (raw == 0)
            # Un /ImageMask no usa ``mascara`` externa: su esténcil son sus
            # propios bits.  Si además hay máscara esténcil explícita, se
            # combina.
            if self.mascara is not None:
                pinta = pinta and self._alpha_mascara(x, y) > 0
            if not pinta:
                return (0, 0, 0, 0)
            r, g, b = self.color_actual
            return (r, g, b, 255)
        raw = self._raw_samples(x)
        alpha = 255
        if spec.mask_color_key and self._color_key_enmascara(raw):
            alpha = 0
        if self.mascara is not None and self._alpha_mascara(x, y) == 0:
            alpha = 0
        # Componentes decodificados 0..255
        if spec.espacio == 'indexed':
            idx = self._luts[0][raw[0]]
            if idx >= len(self._paleta):
                idx = len(self._paleta) - 1
            r, g, b = self._paleta[idx]
            if self.smask is not None:
                alpha = self._alpha_smask(x, y)
                if self.matte is not None and alpha > 0:
                    a01 = alpha / 255.0
                    m = self.matte
                    vals = [r, g, b]
                    for c in range(3):
                        mc = (m[c] if c < len(m) else 0.0) * 255.0
                        vals[c] = _clamp(_rnd_half_up(
                            mc + (vals[c] - mc) / a01), 0, 255)
                    r, g, b = vals
            return (r, g, b, alpha)
        comps = [self._luts[c][raw[c]] for c in range(spec.ncomp)]
        if self.smask is not None:
            alpha = self._alpha_smask(x, y)
            if self.matte is not None:
                if alpha > 0:
                    a01 = alpha / 255.0
                    m = list(self.matte)
                    if len(m) == 1 and len(comps) > 1:
                        m = m * len(comps)
                    for c in range(len(comps)):
                        mc = (m[c] if c < len(m) else 0.0) * 255.0
                        comps[c] = _clamp(_rnd_half_up(
                            mc + (comps[c] - mc) / a01), 0, 255)
                else:
                    # color invisible: el valor da igual, poner matte
                    m = list(self.matte)
                    if len(m) == 1 and len(comps) > 1:
                        m = m * len(comps)
                    comps = [_clamp(_rnd_half_up(
                        (m[c] if c < len(m) else 0.0) * 255.0), 0, 255)
                        for c in range(len(comps))]
        if spec.espacio == 'gray':
            v = comps[0]
            return (v, v, v, alpha)
        if spec.espacio == 'rgb':
            return (comps[0], comps[1], comps[2], alpha)
        if spec.espacio == 'cmyk':
            r, g, b = cmyk_a_rgb(*comps)
            return (r, g, b, alpha)
        raise AssertionError(spec.espacio)

    def _alpha_mascara(self, x, y):
        """Alpha 0/255 de ``self.mascara`` mapeando la rejilla de ésta."""
        m = self.mascara
        W, H = self.spec.W, self.spec.H
        mx = min(m.W - 1, int(x * m.W / W))
        my = min(m.H - 1, int(y * m.H / H))
        return 255 if m.opaco(mx, my) else 0

    def _alpha_smask(self, x, y):
        s = self.smask
        W, H = self.spec.W, self.spec.H
        sx = min(s.W - 1, int((x + 0.5) * s.W / W))
        sy = min(s.H - 1, int((y + 0.5) * s.H / H))
        return int(s.alpha(sx, sy)) & 255

    # -- procesado de filas ------------------------------------------------
    def _fila_visible_a_rgba(self, valores_por_s):
        """Construye bytes RGBA para columnas visibles en orden de pantalla.

        ``valores_por_s`` es una función ``s -> (r,g,b,a)`` o una lista.
        """
        out = bytearray(4 * len(self._s_vis))
        pos = 0
        for s in self._s_vis:
            v = valores_por_s(s) if callable(valores_por_s) else \
                valores_por_s[s]
            out[pos] = v[0]
            out[pos + 1] = v[1]
            out[pos + 2] = v[2]
            out[pos + 3] = v[3]
            pos += 4
        return bytes(out)

    def _emitir_fila(self, fy, valores_por_s):
        if not self._colvis:
            return
        rgba = self._fila_visible_a_rgba(valores_por_s)
        self._filas_emitidas += 1
        self.salida.fila(fy, self._x_ini, rgba)

    def _procesar_fila(self):
        y = self._y
        if y >= self.spec.H:
            return
        if self.escala == 'nearest':
            pendientes = self._near_pend.get(y)
            if pendientes:
                for oy, fy in pendientes:
                    def valor_s(s, yy=y):
                        return self._pixel_rgba(self._near_cols[s], yy)
                    self._emitir_fila(fy, valor_s)
        elif self.escala == 'box':
            self._procesar_fila_box(y)
        elif self.escala == 'bilinear':
            self._procesar_fila_bilinear(y)
        self._y += 1
        if self._y >= self.spec.H:
            self._completo = True

    def _procesar_fila_box(self, y):
        ry0 = self._rec_y0
        if y < ry0 or y >= ry0 + self._rec_h:
            return
        y_rel = y - ry0
        h_ini = self._h_ini
        h_n = self._h_n
        h_x = self._h_x
        h_w = self._h_w
        hrow = [[0, 0, 0, 0] for _ in range(self.OW)]
        for s in range(self.OW):
            ini = h_ini[s]
            n = h_n[s]
            sr = sg = sb = sa = 0
            for t in range(ini, ini + n):
                x = h_x[t]
                w = h_w[t]
                r, g, b, a = self._pixel_rgba(x, y)
                sr += r * w
                sg += g * w
                sb += b * w
                sa += a * w
            hrow[s][0] = (sr + 128) >> 8
            hrow[s][1] = (sg + 128) >> 8
            hrow[s][2] = (sb + 128) >> 8
            hrow[s][3] = (sa + 128) >> 8
        wa = self._wy_a[y_rel]
        wb = self._wy_b[y_rel]
        vfin = self._vfin[y_rel]
        acc = self._acc
        for s in range(self.OW):
            row = hrow[s]
            ac = acc[s]
            ac[0] += row[0] * wa
            ac[1] += row[1] * wa
            ac[2] += row[2] * wa
            ac[3] += row[3] * wa
        if vfin:
            oy = self._oy_box
            fy = self.geo.fila_destino(oy)
            if 0 <= fy < self.FH:
                sal = []
                for s in range(self.OW):
                    ac = acc[s]
                    sal.append(((ac[0] + 128) >> 8, (ac[1] + 128) >> 8,
                                (ac[2] + 128) >> 8, (ac[3] + 128) >> 8))
                self._emitir_fila(fy, sal)
            for s in range(self.OW):
                row = hrow[s]
                ac = acc[s]
                ac[0] = row[0] * wb
                ac[1] = row[1] * wb
                ac[2] = row[2] * wb
                ac[3] = row[3] * wb
            self._oy_box += 1

    def _procesar_fila_bilinear(self, y):
        ry0 = self._rec_y0
        if y < ry0 or y >= ry0 + self._rec_h:
            return
        if y == ry0:
            self._bilin_prev = None
        cols = self.geo_bilin['cols']
        hcur = [None] * self.OW
        for s in range(self.OW):
            x0, x1, wx8 = cols[s]
            p0 = self._pixel_rgba(x0, y)
            if x1 == x0 or wx8 == 0:
                hcur[s] = p0
            else:
                p1 = self._pixel_rgba(x1, y)
                w = wx8
                inv = 256 - w
                hcur[s] = (
                    (p0[0] * inv + p1[0] * w + 128) >> 8,
                    (p0[1] * inv + p1[1] * w + 128) >> 8,
                    (p0[2] * inv + p1[2] * w + 128) >> 8,
                    (p0[3] * inv + p1[3] * w + 128) >> 8,
                )
        pend = self._bilin_pend.get(y)
        if pend:
            prev = self._bilin_prev
            for oy, fy, y0, wy8 in pend:
                if y0 == y or prev is None:
                    sal = hcur
                else:
                    w = wy8
                    inv = 256 - w
                    sal = []
                    for s in range(self.OW):
                        a = prev[s]
                        b = hcur[s]
                        sal.append((
                            (a[0] * inv + b[0] * w + 128) >> 8,
                            (a[1] * inv + b[1] * w + 128) >> 8,
                            (a[2] * inv + b[2] * w + 128) >> 8,
                            (a[3] * inv + b[3] * w + 128) >> 8,
                        ))
                self._emitir_fila(fy, sal)
        self._bilin_prev = hcur

    @property
    def filas_emitidas(self):
        return self._filas_emitidas


# ---------------------------------------------------------------------------
# Utilidades de alto nivel: comprimido -> consumidor
# ---------------------------------------------------------------------------

def procesar_imagen(spec, datos, salida, *, comprimido=True, registro=None,
                    limites=None, **kwargs_consumidor):
    """Decodifica ``datos`` (comprimidos o crudos) a ``salida``.

    Si ``comprimido=True`` (por defecto) aplica la cadena de filtros de
    ``spec``; si es False los bytes son muestras crudas.  Devuelve el
    ``ConsumidorImagen`` (útil para consultar ``filas_emitidas``).
    """
    consumidor = ConsumidorImagen(spec, salida, limites=limites,
                                  **kwargs_consumidor)
    if comprimido and spec.filtros:
        entrada = crear_cadena_filtros(spec.filtros, consumidor,
                                       registro=registro, limites=limites)
    else:
        entrada = FiltroIdentidad(consumidor)
    if hasattr(entrada, 'empujar_bytes'):
        entrada.empujar_bytes(bytes(datos))
    else:
        for b in datos:
            entrada.empujar_byte(b)
    entrada.cerrar()
    return consumidor


def huella_estimada(spec, *, OW=None, OH=None, escala='box', FW=None, FH=None,
                    smask_bytes=0, mascara_bytes=0, filtros=None):
    """Estima en un dict la memoria del consumidor para esta imagen.

    Nunca incluye ``W*H``: sólo la fila cruda (y la previa si hay
    predictor), los acumuladores ``O(OW)`` y las máscaras/SMask externas.
    ``almacena_imagen_completa`` es siempre False.
    """
    W, H = spec.W, spec.H
    OW = int(OW if OW is not None else W)
    OH = int(OH if OH is not None else H)
    row_bytes = spec.row_bytes
    tiene_pred = spec.tiene_predictor() if filtros is None else bool(filtros)
    fila = row_bytes * (2 if tiene_pred else 1)
    if escala == 'box':
        acum = 8 * OW
        extra = 2 * row_bytes  # geoBox listas se materializan aparte en Python
    elif escala == 'bilinear':
        acum = 16 * OW
        extra = 16 * OW
    else:
        acum = 0
        extra = 4 * OW
    total = fila + 8 * acum + extra + smask_bytes + mascara_bytes
    return {
        'bytes_fila': row_bytes,
        'bytes_fila_con_predictor': fila,
        'celdas_acumuladores': acum,
        'bytes_acumuladores': 8 * acum,
        'bytes_mascara': smask_bytes + mascara_bytes,
        'bytes_extra': extra,
        'bytes_totales_estimados': total,
        'almacena_imagen_completa': False,
        'OW': OW, 'OH': OH,
    }


# ---------------------------------------------------------------------------
# Imágenes inline BI/ID/EI
# ---------------------------------------------------------------------------

_DELIMS = b'()<>[]{}/%'
_BLANCOS = b' \t\r\n\x0c\x00'


class _LectorTokensPDF:
    __slots__ = ('datos', 'pos', 'n')

    def __init__(self, datos, pos=0):
        self.datos = datos
        self.pos = pos
        self.n = len(datos)

    def saltar_ws(self):
        d = self.datos
        n = self.n
        p = self.pos
        while p < n:
            c = d[p]
            if c in _BLANCOS:
                p += 1
            elif c == 37:  # %
                p += 1
                while p < n and d[p] not in b'\r\n':
                    p += 1
            else:
                break
        self.pos = p

    def palabra(self):
        self.saltar_ws()
        d = self.datos
        n = self.n
        p = self.pos
        ini = p
        while p < n and d[p] not in _BLANCOS and d[p] not in _DELIMS:
            p += 1
        self.pos = p
        return d[ini:p]

    def token(self):
        """Devuelve un token o None al final; distingue nombres/valores."""
        self.saltar_ws()
        d = self.datos
        n = self.n
        if self.pos >= n:
            return None
        p = self.pos
        c = d[p]
        if c == ord('/'):
            p += 1
            ini = p
            while p < n and d[p] not in _BLANCOS and d[p] not in _DELIMS:
                p += 1
            self.pos = p
            return ('nombre', d[ini:p].decode('latin-1'))
        if c == ord('['):
            self.pos += 1
            arr = []
            while True:
                self.saltar_ws()
                if self.pos >= n:
                    break
                if d[self.pos] == ord(']'):
                    self.pos += 1
                    break
                arr.append(self.valor())
            return ('valor', arr)
        if c == ord('<'):
            if p + 1 < n and d[p + 1] == ord('<'):
                self.pos = p + 2
                dic = {}
                while True:
                    self.saltar_ws()
                    if self.pos + 1 < n and d[self.pos:self.pos + 2] == b'>>':
                        self.pos += 2
                        break
                    if self.pos >= n:
                        break
                    tok = self.token()
                    if tok is None:
                        break
                    if tok[0] == 'nombre':
                        clave = tok[1]
                        val_tok = self.token()
                        if val_tok is None:
                            break
                        if val_tok[0] == 'valor':
                            dic[clave] = val_tok[1]
                        else:
                            dic[clave] = val_tok[1]
                    else:
                        # valor inesperado como clave: ignorar
                        pass
                return ('valor', dic)
            # cadena hex
            fin = d.find(b'>', p + 1)
            if fin < 0:
                fin = n
            hexa = re.sub(rb'\s+', b'', d[p + 1:fin])
            if len(hexa) % 2:
                hexa += b'0'
            try:
                val = bytes.fromhex(hexa.decode('ascii'))
            except Exception:
                val = b''
            self.pos = min(fin + 1, n)
            return ('valor', val)
        if c == ord('('):
            p += 1
            prof = 1
            out = bytearray()
            while p < n and prof:
                ch = d[p]
                if ch == 92:  # backslash
                    p += 1
                    if p < n:
                        out.append(d[p])
                        p += 1
                    continue
                if ch == ord('('):
                    prof += 1
                elif ch == ord(')'):
                    prof -= 1
                    if prof == 0:
                        p += 1
                        break
                out.append(ch)
                p += 1
            self.pos = p
            return ('valor', bytes(out))
        if c in b'+-.0123456789':
            ini = p
            while p < n and d[p] not in _BLANCOS and d[p] not in _DELIMS:
                p += 1
            texto = d[ini:p].decode('latin-1')
            self.pos = p
            try:
                if any(ch in texto for ch in '.eE'):
                    return ('valor', float(texto))
                return ('valor', int(texto))
            except ValueError:
                return ('valor', texto)
        # palabra clave / operador
        ini = p
        while p < n and d[p] not in _BLANCOS and d[p] not in _DELIMS:
            p += 1
        if p == ini:
            p += 1
        texto = d[ini:p].decode('latin-1')
        self.pos = p
        if texto == 'true':
            return ('valor', True)
        if texto == 'false':
            return ('valor', False)
        if texto == 'null':
            return ('valor', None)
        return ('palabra', texto)

    def valor(self):
        tok = self.token()
        if tok is None:
            return None
        return tok[1]


def _localizar_datos_inline(datos, inicio, spec):
    """Localiza el fin real del stream inline y la posición tras ``EI``.

    Devuelve ``(fin_stream, pos_fin)``: ``datos[inicio:fin_stream]`` son los
    bytes codificados (incluidos los terminadores propios de ASCIIHex/85 y
    RunLength y el fin exacto de zlib para Flate) y ``pos_fin`` es el índice
    siguiente a ``EI``.  No consume el blanco que separa el stream de ``EI``
    como parte de los datos.
    """
    filtros = spec.filtros
    d = datos
    n = len(d)
    if not filtros:
        fin_stream = inicio + spec.nbytes
        if fin_stream > n:
            raise ErrorFormato('imagen inline truncada')
        p = fin_stream
        while p < n and d[p] in _BLANCOS:
            p += 1
        if d[p:p + 2] == b'EI' and (
                p + 2 >= n or d[p + 2] in _BLANCOS or d[p + 2] in _DELIMS):
            return fin_stream, p + 2
        # relleno hasta frontera: buscar EI cercano tras los datos exactos
        m = re.search(rb'[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r ()<>\[\]{}/%]|$)',
                      d[fin_stream:fin_stream + 64])
        if not m:
            raise ErrorFormato('imagen inline sin EI tras los datos')
        return fin_stream, fin_stream + m.end()
    nombre = filtros[0][0]
    if nombre == 'FlateDecode':
        z = zlib.decompressobj()
        pos = inicio
        try:
            while pos < n and not z.eof:
                z.decompress(d[pos:pos + 1])
                pos += 1
            if not z.eof:
                raise ErrorFormato('imagen inline Flate sin fin')
        except zlib.error as exc:
            raise ErrorFormato('imagen inline Flate: %s' % exc)
        fin_stream = pos
        p = pos
        while p < n and d[p] in _BLANCOS:
            p += 1
        if d[p:p + 2] != b'EI':
            raise ErrorFormato('imagen inline Flate sin EI')
        return fin_stream, p + 2
    if nombre == 'ASCIIHexDecode':
        p = d.find(b'>', inicio)
        if p < 0:
            raise ErrorFormato('imagen inline ASCIIHex sin >')
        fin_stream = p + 1
        q = fin_stream
        while q < n and d[q] in _BLANCOS:
            q += 1
        if d[q:q + 2] != b'EI':
            raise ErrorFormato('imagen inline ASCIIHex sin EI')
        return fin_stream, q + 2
    if nombre == 'ASCII85Decode':
        p = d.find(b'~>', inicio)
        if p < 0:
            raise ErrorFormato('imagen inline ASCII85 sin ~>')
        fin_stream = p + 2
        q = fin_stream
        while q < n and d[q] in _BLANCOS:
            q += 1
        if d[q:q + 2] != b'EI':
            raise ErrorFormato('imagen inline ASCII85 sin EI')
        return fin_stream, q + 2
    if nombre == 'RunLengthDecode':
        p = inicio
        while p < n:
            b = d[p]
            p += 1
            if b == 128:
                break
            if b <= 127:
                p += b + 1
            else:
                p += 1
        else:
            raise ErrorFormato('imagen inline RunLength sin EOD')
        fin_stream = p
        q = p
        while q < n and d[q] in _BLANCOS:
            q += 1
        if d[q:q + 2] != b'EI':
            raise ErrorFormato('imagen inline RunLength sin EI')
        return fin_stream, q + 2
    # LZW/DCT/CCITT: buscar delimitador EI (aproximación documentada)
    patron = re.compile(
        rb'[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r ()<>\[\]{}/%]|$)')
    m = patron.search(d, inicio)
    if not m:
        raise ErrorFormato('imagen inline: no se encontró EI')
    return m.start(), m.end()


def _fin_datos_inline(datos, inicio, spec):
    """Compatibilidad: devuelve sólo la posición tras ``EI``."""
    return _localizar_datos_inline(datos, inicio, spec)[1]


def parsear_inline(datos, pos=0):
    """Parsea una imagen inline ``BI ... ID datos EI``.

    Devuelve ``(spec, datos_stream, pos_fin)`` donde ``pos_fin`` es el índice
    siguiente a ``EI`` y ``datos_stream`` los bytes del stream (sin el
    delimitador).  Reconoce las claves abreviadas (W,H,BPC,CS,D,F,DP,IM,I) y
    completas, y los valores de ColorSpace abreviados (G/RGB/CMYK/I).
    """
    d = bytes(datos)
    if d[pos:pos + 2] != b'BI':
        raise ErrorFormato('no empieza por BI en %d' % pos)
    lex = _LectorTokensPDF(d, pos + 2)
    dic = {}
    while True:
        lex.saltar_ws()
        if lex.pos >= lex.n:
            raise ErrorFormato('BI sin ID')
        if d[lex.pos:lex.pos + 2] == b'ID' and (
                lex.pos + 2 >= lex.n or d[lex.pos + 2] in _BLANCOS):
            ini = lex.pos + 2
            if ini >= lex.n:
                raise ErrorFormato('BI/ID truncado')
            # exactamente un blanco tras ID (CRLF cuenta como uno)
            if d[ini] == 13 and ini + 1 < lex.n and d[ini + 1] == 10:
                ini += 2
            else:
                ini += 1
            inicio_datos = ini
            break
        tok = lex.token()
        if tok is None:
            raise ErrorFormato('BI sin ID')
        if tok[0] not in ('nombre', 'palabra'):
            raise ErrorFormato('clave inline no es nombre: %r' % (tok,))
        clave = tok[1]
        val_tok = lex.token()
        if val_tok is None:
            raise ErrorFormato('clave inline sin valor: %s' % clave)
        dict_ = dic
        val = val_tok[1]
        if isinstance(val, str) and val.startswith('/'):
            val = val[1:]
        dict_[clave] = val
    # Normalizar abreviaturas de ColorSpace inline (G, RGB, CMYK, I)
    def _norm_cs(v):
        if isinstance(v, str):
            mapa = {'G': 'DeviceGray', 'RGB': 'DeviceRGB',
                    'CMYK': 'DeviceCMYK', 'I': 'Indexed'}
            return mapa.get(v.lstrip('/'), v)
        if isinstance(v, list) and v:
            if isinstance(v[0], str):
                mapa = {'G': 'DeviceGray', 'RGB': 'DeviceRGB',
                        'CMYK': 'DeviceCMYK', 'I': 'Indexed'}
                v = [mapa.get(v[0].lstrip('/'), v[0])] + list(v[1:])
            return v
        return v
    if 'CS' in dic:
        dic['CS'] = _norm_cs(dic['CS'])
    elif 'ColorSpace' in dic:
        dic['ColorSpace'] = _norm_cs(dic['ColorSpace'])
    spec = SpecImagen.desde_diccionario(dic)
    fin_stream, fin_datos = _localizar_datos_inline(d, inicio_datos, spec)
    datos_stream = d[inicio_datos:fin_stream]
    return spec, datos_stream, fin_datos


def procesar_inline(datos, salida=None, *, pos=0, registro=None,
                    limites=None, **kwargs_consumidor):
    """Atajo: parsea y decodifica una imagen inline a ``salida``."""
    spec, stream, fin = parsear_inline(datos, pos=pos)
    if salida is None:
        filas = {}
        salida = SalidaCallback(
            lambda y, x0, rgba: filas.__setitem__(y, (x0, rgba)))
    consumidor = procesar_imagen(spec, stream, salida, comprimido=bool(
        spec.filtros), registro=registro, limites=limites,
        **kwargs_consumidor)
    return spec, consumidor, fin


# ---------------------------------------------------------------------------
# Generador BF / consumidor conectable a flate.py e indice.py
# ---------------------------------------------------------------------------

TAPE_BF = 1 << 22

NOMBRES_ESCALARES_BF = (
    'CARG_IDX', 'BSCR', 'RSCR', 'PSCR', 'MTMP', 'COND', 'LOOPVAR',
    'TMP0', 'TMP1', 'TMP2', 'TMP3', 'TMP4', 'TMP5', 'CERO_T',
    'RAW0', 'RAW1', 'RAW2', 'RAW3', 'DEC0', 'DEC1', 'DEC2', 'DEC3',
    'PR', 'PG', 'PB', 'PA', 'PINT',
    'X', 'XREM', 'COMP', 'Y', 'YREM', 'S', 'SREM', 'OY', 'OYREM', 'SY',
    'ACTIVE', 'BCNT', 'POS', 'FINBYTE',
    'IDX0', 'IDX1', 'IDX2', 'IDX3', 'HCOL', 'WEIGHT', 'VAL', 'VAL2',
    'RS', 'RC', 'FBASE_CUR', 'COL3_CUR', 'HROW_IDX', 'ACC_IDX', 'WY',
    'STDIN_CNT',
    # Ampliaciones BF: bpc 1/2/4/16, máscaras, SMask/Matte, cadenas y
    # recorte.  Se añaden al final para no mover las celdas existentes.
    'POS2', 'ALPHA', 'KEY', 'SMX', 'SMY', 'SMI', 'SM_IDX', 'SM_X',
    'SM_POS', 'MBYTE', 'MBIT', 'MPOS', 'MDIV', 'MREM', 'MQ', 'MDEN',
    'MNUM', 'MCONST', 'TMP6', 'TMP7', 'CNT2', 'MVAL', 'FINB',
    'SLOTCNT', 'LTOUT',
)

# Nombres de escalares nuevos que pueden necesitar estado inicial.
_ESCALARES_BF_NUEVOS = ('POS2', 'ALPHA', 'KEY', 'SMX', 'SMY', 'SMI',
                        'SM_IDX', 'SM_X', 'SM_POS', 'MBYTE', 'MBIT',
                        'MPOS', 'MDIV', 'MREM', 'MQ', 'MDEN', 'MNUM',
                        'MCONST', 'TMP6', 'TMP7', 'CNT2', 'MVAL', 'FINB',
                        'SLOTCNT', 'LTOUT')


class LienzoStreamingBF:
    """Disposición de cinta de un consumidor BF streaming.

    Usa el dialecto de ``indice.py``: ``corredor`` es la dirección del
    corredor de índice y las matrices ocupan ``base[nombre] - i``.  Nunca
    reserva la imagen ``W*H``: como mucho una fila de salida ``fila`` o los
    acumuladores ``hrow``/``acc`` de ``3*OW`` celdas, las tablas de
    geometría y, si ``salida='fb'``, el framebuffer de la cinta.

    ``tablas=True`` (por defecto) permite que ``ConsumidorBFImagen.emitir_init``
    inicialice estáticamente las tablas de geometría; con ``tablas=False``
    (imágenes enormes) las tablas se reservan pero el host/lector debe
    rellenarlas (p. ej. cargándolas desde el parser o con un generador de
    tablas en runtime), evitando emitir cientos de miles de ``+``.
    """

    def __init__(self, spec, *, OW=None, OH=None, DX=0, DY=0, FW=None,
                 FH=None, escala='nearest', flip_x=False, flip_y=False,
                 color_actual=(0, 0, 0), base=64, salida='fb',
                 tablas=True, max_celdas=TAPE_BF, recorte=None,
                 cap_smask=1 << 20, cap_mascara=1 << 20):
        if BF is None or indice is None:
            raise RuntimeError('bfasm/indice no disponibles')
        self.spec = spec
        # Recorte fuente (subárea): la rejilla de origen pasa a ser Wc x Hc,
        # pero el stream sigue trayendo las filas completas de W píxeles.
        if recorte is not None:
            rx0, ry0, rx1, ry1 = (int(v) for v in recorte)
            if not (0 <= rx0 < rx1 <= spec.W and 0 <= ry0 < ry1 <= spec.H):
                raise ValueError('recorte fuera de la imagen')
            recorte = (rx0, ry0, rx1, ry1)
        self.recorte = recorte
        if recorte is not None:
            rx0, ry0, rx1, ry1 = recorte
            Wc, Hc = rx1 - rx0, ry1 - ry0
        else:
            rx0 = ry0 = 0
            Wc, Hc = spec.W, spec.H
        self._rx0, self._ry0, self._Wc, self._Hc = rx0, ry0, Wc, Hc
        self.OW = int(OW if OW is not None else Wc)
        self.OH = int(OH if OH is not None else Hc)
        self.DX = int(DX)
        self.DY = int(DY)
        self.FW = int(FW if FW is not None else max(self.DX + self.OW,
                                                    self.OW))
        self.FH = int(FH if FH is not None else max(self.DY + self.OH,
                                                    self.OH))
        if escala not in ('nearest', 'box', 'bilinear'):
            raise NotImplementedError(
                'ConsumidorBFImagen: escala %r no soportada '
                '(nearest/box/bilinear)' % escala)
        if spec.espacio == 'mask' and escala in ('box', 'bilinear'):
            raise NotImplementedError(
                'ConsumidorBFImagen: ImageMask sólo admite nearest en BF')
        if spec.espacio != 'mask' and spec.bpc not in (1, 2, 4, 8, 16):
            raise NotImplementedError(
                'ConsumidorBFImagen: bpc %r no soportado' % (spec.bpc,))
        if base < 8:
            raise ValueError('base >= 8')
        # Máscaras/SMask/Matte (especificaciones; los bytes llegan por stdin)
        self.smask_spec = (spec.smask_spec
                           if isinstance(spec.smask_spec, SpecImagen) else None)
        self.mascara_spec = (spec.mask_spec
                             if isinstance(spec.mask_spec, SpecImagen)
                             else None)
        self.matte = spec.matte
        self.color_key = bool(spec.mask_color_key)
        self.tiene_alfa = bool(self.color_key or self.smask_spec is not None
                               or self.mascara_spec is not None
                               or (self.matte is not None
                                   and self.smask_spec is not None))
        if escala == 'bilinear' and (spec.espacio == 'mask' or spec.image_mask
                                     or self.tiene_alfa):
            raise NotImplementedError(
                'bilinear no soporta máscaras/SMask/Matte en BF; usar '
                'nearest o box')
        if self.matte is not None and self.smask_spec is None:
            # Sin SMask el modelo no aplica Matte; se ignora igual que él.
            self.matte = None
        self.geo = Geometria(Wc, Hc, self.OW, self.OH, DX=self.DX,
                             DY=self.DY, FW=self.FW, FH=self.FH,
                             escala=escala, flip_x=flip_x, flip_y=flip_y)
        self.escala = escala
        self.salida = salida
        self.corredor = base
        self._escalares = {n: base + 4 + i
                           for i, n in enumerate(NOMBRES_ESCALARES_BF)}
        self._escalares['COR_TMP'] = base + 1
        ocupado = base + 4 + len(NOMBRES_ESCALARES_BF)
        self.base = {}
        self.tam = {}
        self.tablas = bool(tablas)
        self._x_sa = self._x_wa = self._x_sb = self._x_wb = None
        self.canales_box = 3
        self._pendientes = []

        def arr(nombre, tam):
            nonlocal ocupado
            if tam <= 0:
                tam = 1
            self.tam[nombre] = tam
            # Las matrices grandes (tablas aritméticas, LUT de 16 bpc, SMask
            # grande) se reservan al final: en el dialecto indexado (base-i)
            # su base alta alarga las secuencias de TODAS las matrices que
            # quedan por encima; dejarlas las últimas reduce el programa.
            if tam >= 4096:
                self._pendientes.append((nombre, tam))
                return
            self.base[nombre] = ocupado + tam - 1
            ocupado += tam

        self._arr = arr
        ncomp = 1 if spec.espacio == 'mask' else spec.ncomp
        self._modo16 = []
        self._smask_modo16 = None
        self._predecode16 = False
        _necesita_shift = False
        if spec.espacio != 'mask':
            if spec.bpc == 16:
                for c in range(ncomp):
                    dmin, dmax = (spec.decode[c] if c < len(spec.decode)
                                  else (0.0, 1.0))
                    if spec.espacio == 'indexed':
                        if (c == 0 and dmin == 0.0 and dmax == 65535.0
                                and int(spec.hival) <= 255):
                            modo = (0, True, int(spec.hival))
                        elif (c == 0 and dmin == 65535.0 and dmax == 0.0
                                and int(spec.hival) <= 255):
                            modo = (1, True, int(spec.hival))
                        else:
                            modo = (2, True, int(spec.hival))
                    else:
                        if dmin == 0.0 and dmax == 1.0:
                            modo = (0, False, 255)
                        elif dmin == 1.0 and dmax == 0.0:
                            modo = (1, False, 255)
                        else:
                            modo = (2, False, 255)
                    self._modo16.append(modo)
                    if modo[0] in (0, 1):
                        arr('lut%d' % c, 1)
                    else:
                        arr('lut%d' % c, 65536)
                self._predecode16 = all(m[0] != 2 for m in self._modo16)
                if not self._predecode16 and any(
                        m[0] in (0, 1) for m in self._modo16):
                    _necesita_shift = True
            else:
                for c in range(ncomp):
                    arr('lut%d' % c, 1 << spec.bpc)
            if spec.espacio == 'indexed':
                pal_len = max(256, int(spec.hival) + 1)
                for c in range(3):
                    arr('pal%d' % c, pal_len)
        self._slots_muestra = 8 // spec.bpc if (spec.espacio != 'mask'
                                                 and spec.bpc < 8) else 0
        self._slots_smask = 0
        if spec.espacio == 'mask':
            arr('bit', 2048)
        elif spec.bpc < 8:
            arr('sbit', 256 * self._slots_muestra)
        # --- máscaras / SMask / Matte ------------------------------------
        self._smx = self._smy = None
        self._mmx = self._mmy = None
        if self.smask_spec is not None:
            sm = self.smask_spec
            if sm.espacio not in ('gray', 'indexed', 'mask'):
                raise ErrorFormato('SMask BF debe ser DeviceGray')
            if sm.bpc not in (1, 2, 4, 8, 16):
                raise ErrorFormato('SMask BF bpc %r no soportado' % sm.bpc)
            if sm.W * sm.H > int(cap_smask):
                raise LimiteMemoria(
                    'SMask %dx%d (%d bytes) supera cap_smask=%d en BF; '
                    'pendiente SMask en bandas (streaming puro)'
                    % (sm.W, sm.H, sm.W * sm.H, cap_smask))
            arr('smask', sm.W * sm.H)
            if sm.bpc == 16:
                sd0, sd1 = sm.decode[0]
                if sd0 == 0.0 and sd1 == 1.0:
                    self._smask_modo16 = (0, False, 255)
                    arr('slut', 1)
                elif sd0 == 1.0 and sd0 != sd1 and sd1 == 0.0:
                    self._smask_modo16 = (1, False, 255)
                    arr('slut', 1)
                else:
                    self._smask_modo16 = (2, False, 255)
                    arr('slut', 65536)
            else:
                arr('slut', 256)
            # Tablas de muestreo (idénticas a ConsumidorImagen._alpha_smask).
            W, H = spec.W, spec.H
            Ws, Hs = sm.W, sm.H
            self._smx = [min(Ws - 1, ((2 * x + 1) * Ws) // (2 * W))
                         for x in range(W)]
            self._smy = [min(Hs - 1, ((2 * y + 1) * Hs) // (2 * H)) * Ws
                         for y in range(H)]
            arr('smx', W)
            arr('smy', H)
            if sm.bpc < 8:
                self._slots_smask = 8 // sm.bpc
                arr('ssbit', 256 * self._slots_smask)
        if self.mascara_spec is not None:
            mm = self.mascara_spec
            nbits = mm.W * mm.H
            if (nbits + 7) // 8 > int(cap_mascara):
                raise LimiteMemoria(
                    'máscara esténcil %dx%d supera cap_mascara=%d en BF'
                    % (mm.W, mm.H, cap_mascara))
            arr('mask_bits', (nbits + 7) // 8)
            W, H = spec.W, spec.H
            MW, MH = mm.W, mm.H
            self._mmx = [min(MW - 1, (x * MW) // W) for x in range(W)]
            self._mmy = [min(MH - 1, (y * MH) // H) * MW for y in range(H)]
            arr('mmx', W)
            arr('mmy', H)
            if 'div8' not in self.tam:
                arr('div8', 65536)
            if 'bit' not in self.tam:
                arr('bit', 2048)
        if spec.espacio == 'cmyk':
            # Tablas de producto 8x8 y división redondeada por 255; se
            # construyen en runtime (ver _construir_mul/_construir_div255).
            # La composición alfa de SMask/Mask/ImagenMask en fb se hace con
            # aritmética de celdas (sin tablas de 65k) para no engordar el BF.
            arr('mul', 257 * 256)
            arr('div255', 257 * 255)
        if escala == 'box':
            W, H = spec.W, spec.H
            self.canales_box = 4 if self.tiene_alfa else 3
            # Por píxel fuente x (absoluto): hasta dos columnas de salida con
            # peso (la partición Q8 de geometria_box sólo parte un píxel en
            # dos).  Fuera del recorte el peso es 0.
            x_sa = [0] * W
            x_wa = [0] * W
            x_sb = [0] * W
            x_wb = [0] * W
            gb = geometria_box(Wc, Hc, self.OW, self.OH)
            for s in range(self.OW):
                ini = gb['h_ini'][s]
                for t in range(ini, ini + gb['h_n'][s]):
                    x = rx0 + gb['h_x'][t]
                    w = gb['h_w'][t]
                    if x_wa[x] == 0:
                        x_sa[x], x_wa[x] = s, w
                    else:
                        x_sb[x], x_wb[x] = s, w
            wy_a = [0] * H
            wy_b = [0] * H
            vfin = [0] * H
            for y in range(Hc):
                wy_a[ry0 + y] = gb['wy_a'][y]
                wy_b[ry0 + y] = gb['wy_b'][y]
                vfin[ry0 + y] = gb['vfin'][y]
            self._x_sa, self._x_wa = x_sa, x_wa
            self._x_sb, self._x_wb = x_sb, x_wb
            self.geo_box = dict(gb)
            self.geo_box['wy_a'] = wy_a
            self.geo_box['wy_b'] = wy_b
            self.geo_box['vfin'] = vfin
            arr('x_sa', W)
            arr('x_wa', W)
            arr('x_sb', W)
            arr('x_wb', W)
            arr('wy_a', H)
            arr('wy_b', H)
            arr('vfin', H)
            arr('col3', self.OW)
            arr('visx', self.OW)
            arr('fbase', self.OH)
            arr('visy', self.OH)
            arr('fila', 4 * self.OW)
            arr('hrow', self.canales_box * self.OW)
            arr('acc', self.canales_box * self.OW)
            if spec.espacio != 'cmyk' and 'mul' not in self.tam:
                arr('mul', 257 * 256)
            if 'shift' not in self.tam:
                arr('shift', 65536)
        elif escala == 'bilinear':
            gb = geometria_bilinear(Wc, Hc, self.OW, self.OH)
            cols_b = [(x0 + rx0, x1 + rx0, w) for (x0, x1, w) in gb['cols']]
            filas_b = [(ry0 + y0, ry0 + y1, w) for (y0, y1, w)
                       in gb['filas']]
            self.geo_bilin = {'cols': cols_b, 'filas': filas_b}
            self._bx0 = [c[0] for c in cols_b]
            self._bx1 = [c[1] for c in cols_b]
            self._bwx = [c[2] for c in cols_b]
            self._by0 = [f[0] for f in filas_b]
            self._by1 = [f[1] for f in filas_b]
            self._bwy = [f[2] for f in filas_b]
            arr('bx0', self.OW)
            arr('bx1', self.OW)
            arr('bwx', self.OW)
            arr('by0', self.OH)
            arr('by1', self.OH)
            arr('bwy', self.OH)
            arr('col3', self.OW)
            arr('visx', self.OW)
            arr('fbase', self.OH)
            arr('visy', self.OH)
            arr('rowbuf', 3 * spec.W)
            arr('hcur', 3 * self.OW)
            arr('hprev', 3 * self.OW)
            if spec.espacio != 'cmyk' and 'mul' not in self.tam:
                arr('mul', 257 * 256)
            if 'shift' not in self.tam:
                arr('shift', 65536)
        else:
            cols_sx, rows_sy = self.geo.mapa_nearest()
            self._cols_sx = [rx0 + x for x in cols_sx]
            self._rows_sy = [ry0 + y for y in rows_sy]
            arr('sx', self.OW)
            arr('sy', self.OH)
            arr('col3', self.OW)
            arr('visx', self.OW)
            arr('fbase', self.OH)
            arr('visy', self.OH)
            arr('fila', 4 * self.OW)
        if salida == 'fb':
            arr('fb', 3 * self.FW * self.FH)
        if _necesita_shift and 'shift' not in self.tam:
            arr('shift', 65536)
        for _nombre, _tam in self._pendientes:
            self.base[_nombre] = ocupado + _tam - 1
            ocupado += _tam
        self._pendientes = []
        self.fin_cinta = ocupado
        self.max_celdas = max_celdas
        if ocupado > max_celdas:
            raise LimiteMemoria(
                'LienzoStreamingBF: %d celdas > tope %d'
                % (ocupado, max_celdas))

    def c(self, nombre):
        return self._escalares[nombre]

    def disposicion(self):
        """Mapa de cinta de este lienzo (mismas claves que ``disposicion_bf``)."""
        return {
            'L': self,
            'corredor': self.corredor,
            'base_corredor': self.corredor,
            'escalares': dict(self._escalares),
            'base': dict(self.base),
            'tam': dict(self.tam),
            'fin_cinta': self.fin_cinta,
            'max_celdas': self.max_celdas,
            'escala': self.escala,
            'salida': self.salida,
            'tablas': self.tablas,
            'flate': None,
        }


class ConsumidorBFImagen:
    """Generador BF de consumidor streaming conectable a ``flate.py``.

    Emite Brainfuck puro (``bfasm.BF`` + dialecto de ``indice.py``) para
    imágenes de 8 bpc en DeviceGray/DeviceRGB/Indexed/DeviceCMYK e ImageMask
    1 bpc, con remuestreo ``nearest``, ``box`` separable o ``bilinear``.  El
    callback
    ``callback_flate()``
    tiene la firma ``cb(b, C)`` de ``flate.emitir_flate(consumir=...)``; cada
    byte descomprimido actualiza el estado y escribe en ``fila`` (nearest) o
    en ``hrow``/``acc`` (box); las filas de salida van a la matriz ``fb`` de
    la cinta (o quedan en ``fila`` para que el lector las conecte).

    No almacena la imagen: el estado son escalares, ``fila``/``hrow``/``acc``
    de ``O(OW)`` y las tablas de geometría (más ``mul``/``div255`` de ~65k
    celdas creadas en runtime para CMYK/box).  Los filtros previos se
    encadenan en ``emitir_programa_bf`` con ``filtros.py`` o en el modelo
    Python; 1/2/4/16 bpc, SMask/Mask/Matte y bilineal están en el modelo
    Python (pendientes en BF, con NotImplementedError).
    """

    def __init__(self, spec, L, *, color_actual=(0, 0, 0), tablas=None):
        self.spec = spec
        self.L = L
        self.color_actual = tuple(int(c) for c in color_actual)
        self.tablas = L.tablas if tablas is None else bool(tablas)

    # -- helpers BF ---------------------------------------------------------
    def _c(self, n):
        return self.L.c(n)

    def _sumar(self, b, dst, src):
        if dst != src:
            b.copy(src, dst, self._c('BSCR'))

    def _copiar(self, b, dst, src):
        if dst != src:
            b.clear(dst)
            self._sumar(b, dst, src)

    def _restar_celda(self, b, dst, src):
        t = self._c('RSCR')
        b.clear(t)
        self._sumar(b, t, src)
        b.at(t)
        b.emit('[')
        b.emit('-')
        b.at(dst)
        b.emit('-')
        b.at(t)
        b.emit(']')

    def _poner(self, b, addr, val):
        t = self._c('PSCR')
        val = int(val)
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
            b.emit('[-')
            b.at(t)
            b.emit('+' * 10)
            b.at(addr)
            b.emit(']')
            b.at(t)
            b.emit('[-')
            b.at(addr)
            b.emit('+')
            b.at(t)
            b.emit(']')
            b.at(addr)
            if d:
                b.emit('+' * d)

    def _es_cero(self, b, cell, out):
        t = self._c('CERO_T')
        self._copiar(b, t, cell)
        self._poner(b, out, 1)
        b.if_(t, lambda: b.clear(out))

    def _igual_const(self, b, cell, val, out):
        t = self._c('TMP4')
        self._copiar(b, t, cell)
        rest = int(val)
        while rest > 0:
            paso = min(rest, 2000)
            b.sub(t, paso)
            rest -= paso
        self._es_cero(b, t, out)

    def _igual_celdas(self, b, a, c, out):
        t = self._c('TMP4')
        self._copiar(b, t, a)
        self._restar_celda(b, t, c)
        self._es_cero(b, t, out)

    def _si(self, b, cond, body):
        if cond == 0:
            body()
            return
        b.clear(self._c('COND'))
        self._sumar(b, self._c('COND'), cond)
        b.if_(self._c('COND'), body)

    def _si_cero(self, b, cond, body):
        t = self._c('TMP0')
        self._es_cero(b, cond, t)
        self._si(b, t, body)

    def _bucle(self, b, counter, n, body):
        """Repite ``body`` n veces (n constante o celda si se pasa celda)."""
        if isinstance(n, int):
            self._poner(b, counter, n)
        else:
            self._copiar(b, counter, n)

        def vuelta():
            body()
            b.sub(counter, 1)

        b.while_(counter, vuelta)

    def _leer_idx(self, b, nombre, idx, out):
        indice.leer_idx(b, corredor=self.L.corredor,
                        base=self.L.base[nombre], idx=idx, out=out,
                        tmp=self._c('COR_TMP'))

    def _escribir_idx(self, b, nombre, idx, val):
        indice.escribir_idx(b, corredor=self.L.corredor,
                            base=self.L.base[nombre], idx=idx, val=val,
                            tmp=self._c('COR_TMP'))

    def _mul_const(self, b, dst, src, k):
        """dst = src * k (k constante; conserva src)."""
        t = self._c('MTMP')
        b.clear(dst)
        self._copiar(b, t, src)
        b.while_(t, lambda: (b.add(dst, k), b.sub(t, 1)))

    def _mul_const_suma(self, b, dst, src, k):
        """dst += src * k."""
        t = self._c('MTMP')
        b.clear(t)
        self._sumar(b, t, src)
        b.while_(t, lambda: (b.add(dst, k), b.sub(t, 1)))

    def _idx_mul(self, b, out, w, v):
        """out = w*256 + v (w, v celdas; conserva ambas)."""
        t = self._c('MTMP')
        b.clear(out)
        self._copiar(b, t, w)
        b.while_(t, lambda: (b.add(out, 256), b.sub(t, 1)))
        self._sumar(b, out, v)

    def _init_array(self, b, nombre, valores):
        base = self.L.base[nombre]
        if len(valores) > self.L.tam[nombre]:
            raise ValueError('tabla %s excede su reserva' % nombre)
        if not valores:
            return
        # Bloques para no hacer cadenas gigantes; se emite en orden de índice
        # creciente aprovechando que la matriz está al revés (base - i).
        partes = []
        for i, v in enumerate(valores):
            v = int(v)
            if v < 0:
                raise ValueError('valor negativo en tabla BF')
            partes.append('[-]')
            if v:
                partes.append('+' * v)
            if i + 1 < len(valores):
                partes.append('<')
        b.at(base)
        b.raw(''.join(partes))

    def _limpiar_matriz(self, b, nombre):
        tam = self.L.tam[nombre]
        base = self.L.base[nombre]
        idx = self._c('RC')
        b.clear(idx)
        def cuerpo():
            b.clear(self._c('VAL'))
            self._escribir_idx(b, nombre, idx, self._c('VAL'))
            b.add(idx, 1)
        self._bucle(b, self._c('RS'), tam, cuerpo)
        b.clear(idx)

    # -- inicialización -----------------------------------------------------
    def emitir_init(self, b):
        """Emite LUTs, paleta, tablas (si ``tablas``) y estado a cero."""
        if not isinstance(b, BF):
            raise TypeError('se espera bfasm.BF')
        spec = self.spec
        L = self.L
        if spec.espacio != 'mask':
            if spec.espacio == 'indexed':
                dmin, dmax = spec.decode[0]
                if spec.bpc == 16:
                    if L._modo16[0][0] == 2:
                        self._construir_lut16(b, 'lut0', dmin, dmax,
                                              int(spec.hival), indice=True)
                else:
                    lut = [decode_indice(v, spec.bpc, dmin, dmax,
                                         spec.hival) & 255
                           for v in range(1 << spec.bpc)]
                    self._init_array(b, 'lut0', lut)
                pal = list(spec.paleta or [])
                pal_len = max(256, int(spec.hival) + 1)
                while len(pal) < pal_len:
                    pal.append((0, 0, 0))
                for c in range(3):
                    self._init_array(b, 'pal%d' % c,
                                     [p[c] for p in pal[:pal_len]])
            else:
                for c in range(spec.ncomp):
                    dmin, dmax = (spec.decode[c] if c < len(spec.decode)
                                  else (0.0, 1.0))
                    if spec.bpc == 16:
                        if L._modo16[c][0] == 2:
                            self._construir_lut16(b, 'lut%d' % c, dmin,
                                                  dmax, 255)
                    else:
                        lut = [decode_muestra(v, spec.bpc, dmin, dmax)
                               for v in range(1 << spec.bpc)]
                        self._init_array(b, 'lut%d' % c, lut)
        if 'bit' in L.base:
            bits = [(by >> (7 - k)) & 1 for by in range(256)
                    for k in range(8)]
            self._init_array(b, 'bit', bits)
        if 'sbit' in L.base:
            bpc = spec.bpc
            slots = L._slots_muestra
            maskv = (1 << bpc) - 1
            vals = [(by >> (8 - bpc * (k + 1))) & maskv
                    for by in range(256) for k in range(slots)]
            self._init_array(b, 'sbit', vals)
        if L.smask_spec is not None:
            sm = L.smask_spec
            dmin, dmax = sm.decode[0]
            if sm.bpc == 16:
                if L._smask_modo16[0] == 2:
                    self._construir_lut16(b, 'slut', dmin, dmax, 255)
            else:
                lut = [decode_muestra(v, sm.bpc, dmin, dmax)
                       for v in range(256)]
                self._init_array(b, 'slut', lut)
            if 'ssbit' in L.base:
                bpc = sm.bpc
                slots = L._slots_smask
                maskv = (1 << bpc) - 1
                vals = [(by >> (8 - bpc * (k + 1))) & maskv
                        for by in range(256) for k in range(slots)]
                self._init_array(b, 'ssbit', vals)
        if self.tablas:
            if L.escala == 'box':
                self._init_array(b, 'x_sa', L._x_sa)
                self._init_array(b, 'x_wa', L._x_wa)
                self._init_array(b, 'x_sb', L._x_sb)
                self._init_array(b, 'x_wb', L._x_wb)
                gb = L.geo_box
                self._init_array(b, 'wy_a', gb['wy_a'])
                self._init_array(b, 'wy_b', gb['wy_b'])
                self._init_array(b, 'vfin', gb['vfin'])
                col3, visx, fbase, visy = self._tablas_destino()
                self._init_array(b, 'col3', col3)
                self._init_array(b, 'visx', visx)
                self._init_array(b, 'fbase', fbase)
                self._init_array(b, 'visy', visy)
            elif L.escala == 'bilinear':
                self._init_array(b, 'bx0', L._bx0)
                self._init_array(b, 'bx1', L._bx1)
                self._init_array(b, 'bwx', L._bwx)
                self._init_array(b, 'by0', L._by0)
                self._init_array(b, 'by1', L._by1)
                self._init_array(b, 'bwy', L._bwy)
                col3, visx, fbase, visy = self._tablas_destino()
                self._init_array(b, 'col3', col3)
                self._init_array(b, 'visx', visx)
                self._init_array(b, 'fbase', fbase)
                self._init_array(b, 'visy', visy)
            else:
                self._init_array(b, 'sx', L._cols_sx)
                self._init_array(b, 'sy', L._rows_sy)
                col3, visx, fbase, visy = self._tablas_destino()
                self._init_array(b, 'col3', col3)
                self._init_array(b, 'visx', visx)
                self._init_array(b, 'fbase', fbase)
                self._init_array(b, 'visy', visy)
            if L.smask_spec is not None:
                self._init_array(b, 'smx', L._smx)
                self._init_array(b, 'smy', L._smy)
            if L.mascara_spec is not None:
                self._init_array(b, 'mmx', L._mmx)
                self._init_array(b, 'mmy', L._mmy)
        # Tablas aritméticas construidas en runtime (independientes de
        # ``tablas``: sin ellas el consumidor no podría decodificar).
        if 'mul' in L.base:
            self._construir_mul(b)
        if 'shift' in L.base:
            self._construir_shift(b)
        if 'div255' in L.base:
            self._construir_div255(b)
        if 'div8' in L.base:
            self._construir_div8(b)
        # Matrices de trabajo a cero
        for nombre in ('fila', 'hrow', 'acc', 'fb', 'rowbuf', 'hcur',
                       'hprev'):
            if nombre in L.base:
                self._limpiar_matriz(b, nombre)
        # Estado escalar a cero (después de usar RS/RC/VAL en los bucles)
        for nombre in NOMBRES_ESCALARES_BF:
            if nombre != 'CARG_IDX':
                b.clear(self._c(nombre))
        b.clear(self._c('CARG_IDX'))
        # Estado inicial
        self._poner(b, self._c('XREM'), spec.W)
        self._poner(b, self._c('YREM'), spec.H)
        if L.escala == 'bilinear':
            b.clear(self._c('FINBYTE'))   # hay_prev = 0 en la fila 0
        if L.escala == 'nearest':
            self._poner(b, self._c('SREM'), L.OW)
            self._poner(b, self._c('OYREM'), L.OH)
            if L._rows_sy:
                self._poner(b, self._c('SY'), L._rows_sy[0])
                if L._rows_sy[0] == 0:
                    self._poner(b, self._c('ACTIVE'), 1)
        else:
            self._poner(b, self._c('VAL'), 0)

    def _tablas_destino(self):
        L = self.L
        col3, visx = [], []
        for s in range(L.OW):
            fx = L.DX + (L.OW - 1 - s if L.geo.flip_x else s)
            if 0 <= fx < L.FW:
                visx.append(1)
                col3.append(3 * fx)
            else:
                visx.append(0)
                col3.append(0)
        fbase, visy = [], []
        for oy in range(L.OH):
            fy = L.geo.fila_destino(oy)
            if 0 <= fy < L.FH:
                visy.append(1)
                fbase.append(3 * fy * L.FW)
            else:
                visy.append(0)
                fbase.append(0)
        return col3, visx, fbase, visy

    def _construir_mul(self, b):
        """mul[w*256+v] = w*v para w=0..256, v=0..255 en runtime."""
        idx = self._c('IDX0')
        val = self._c('VAL')
        w = self._c('WY')
        out = self._c('RS')
        inc = self._c('RC')
        b.clear(idx)
        b.clear(val)
        b.clear(w)
        def celda():
            self._escribir_idx(b, 'mul', idx, val)
            b.add(idx, 1)
            self._sumar(b, val, w)
        def fila():
            b.clear(val)
            self._bucle(b, inc, 256, celda)
            b.add(w, 1)
        self._bucle(b, out, 257, fila)

    def _construir_div255(self, b):
        """div255[s] = floor(s/255) para s=0..65534 en runtime.

        Se construye por bloques de 255 celdas con el cociente constante, sin
        divisiones: es la tabla que usa CMYK para ``(num+127)//255``.
        """
        idx = self._c('IDX0')
        q = self._c('VAL')
        out = self._c('RS')
        inc = self._c('RC')
        b.clear(idx)
        b.clear(q)
        def celda():
            self._escribir_idx(b, 'div255', idx, q)
            b.add(idx, 1)
        def bloque():
            self._bucle(b, inc, 255, celda)
            b.add(q, 1)
        self._bucle(b, out, 257, bloque)

    def _construir_shift(self, b):
        """shift[x] = x >> 8 para x=0..65535 en runtime."""
        idx = self._c('IDX0')
        q = self._c('VAL')
        out = self._c('RS')
        inc = self._c('RC')
        b.clear(idx)
        b.clear(q)
        def celda():
            self._escribir_idx(b, 'shift', idx, q)
            b.add(idx, 1)
        def fila():
            self._bucle(b, inc, 256, celda)
            b.add(q, 1)
        self._bucle(b, out, 256, fila)

    def _construir_div8(self, b):
        """div8[x] = x >> 3 para x=0..65535 en runtime (máscara esténcil)."""
        idx = self._c('IDX0')
        q = self._c('VAL')
        out = self._c('RS')
        inc = self._c('RC')
        b.clear(idx)
        b.clear(q)
        def celda():
            self._escribir_idx(b, 'div8', idx, q)
            b.add(idx, 1)
        def bloque():
            self._bucle(b, inc, 8, celda)
            b.add(q, 1)
        self._bucle(b, out, 8192, bloque)

    def _scratch_lt(self, b, a, c, out):
        """b.lt con temporales que no chocan con los operandos (TMP4..7 se
        usan como operandos en _decode16_par_bf)."""
        L = self.L
        usados = {0, a, out}
        if not isinstance(c, int):
            usados.add(c)
        cand = []
        for nombre in NOMBRES_ESCALARES_BF:
            v = L.c(nombre)
            if v not in usados and v not in cand:
                cand.append(v)
                if len(cand) == 3:
                    break
        assert len(cand) == 3, 'sin temporales libres para lt'
        return b.lt(a, c, out, cand[0], cand[1], cand[2], scratch=0)

    def _ge_const(self, b, a, k, out):
        """out = 1 si a >= k (k constante); conserva a."""
        K = self._c('KEY')
        self._poner(b, K, int(k))
        self._scratch_lt(b, a, K, self._c('LTOUT'))
        self._es_cero(b, self._c('LTOUT'), out)

    def _ge_celdas(self, b, a, c, out):
        """out = 1 si a >= c (celdas); conserva a y c."""
        self._scratch_lt(b, a, c, self._c('LTOUT'))
        self._es_cero(b, self._c('LTOUT'), out)

    def _construir_lut16(self, b, nombre, dmin, dmax, rango_max,
                         indice=False):
        """LUT de 16 bpc (65536 entradas) con /Decode, construida en runtime.

        Agrupa los 65536 valores por tramos constantes de la función
        monótona ``decode_muestra(v, 16, dmin, dmax)`` (o ``decode_indice``
        con ``rango_max = hival``) y emite un bucle por tramo: cada vuelta
        escribe ``val`` con ``indice.escribir_idx`` (O(1) en ``bf2c``) y
        avanza el índice.  Para /Decode inverso se recorre la función
        creciente con parámetros intercambiados escribiendo índices
        descendentes.  Resultado idéntico bit a bit al modelo Python y sin
        comparaciones por iteración.
        """
        dmin = float(dmin)
        dmax = float(dmax)
        inverso = dmax < dmin
        lo, hi = (dmax, dmin) if inverso else (dmin, dmax)
        idx = self._c('IDX0')
        contar = self._c('RC')
        val = self._c('VAL')
        if indice:
            vals = [decode_indice(k, 16, lo, hi, rango_max)
                    for k in range(65536)]
        else:
            vals = [decode_muestra(k, 16, lo, hi) for k in range(65536)]
        if inverso:
            b.clear(idx)
            self._poner(b, idx, 65535)
        else:
            b.clear(idx)
        i = 0
        while i < 65536:
            v = vals[i]
            j = i + 1
            while j < 65536 and vals[j] == v:
                j += 1
            n = j - i
            self._poner(b, val, int(v))
            def cuerpo(v=v):
                self._escribir_idx(b, nombre, idx, val)
                if inverso:
                    b.sub(idx, 1)
                else:
                    b.add(idx, 1)
            self._bucle(b, contar, n, cuerpo)
            i = j

    def _decode16_par_bf(self, b, hi, lo, out, modo):
        """Decodifica 16 bpc con los dos bytes (hi, lo) ya separados.

        Evita la LUT de 65536 y la tabla ``shift`` en los casos habituales
        (Decode [0 1] / [1 0] en color y SMask; [0 65535]/[65535 0] en
        Indexed con hival <= 255).  Conserva hi y lo.
        """
        tipo, es_indice, tope = modo
        T4, T5, T6, T7 = (self._c(n) for n in ('TMP4', 'TMP5', 'TMP6',
                                               'TMP7'))
        if es_indice:
            def acota_lo():
                self._copiar(b, out, lo)
                self._ge_const(b, out, tope + 1, T4)
                def capa():
                    self._poner(b, out, tope)
                self._si(b, T4, capa)
            if tipo == 0:
                self._es_cero(b, hi, T4)       # 1 si hi == 0
                self._es_cero(b, T4, T5)       # 1 si hi != 0
                def con_hi():
                    self._poner(b, out, tope)
                self._si(b, T5, con_hi)
                self._si(b, T4, acota_lo)
            else:
                self._igual_const(b, hi, 255, T5)
                self._es_cero(b, T5, T6)       # 1 si hi != 255
                def con_hi():
                    self._poner(b, out, tope)
                self._si(b, T6, con_hi)
                def con_255():
                    self._poner(b, T7, 255)
                    self._restar_celda(b, T7, lo)
                    self._copiar(b, out, T7)
                    self._ge_const(b, out, tope + 1, T4)
                    def capa():
                        self._poner(b, out, tope)
                    self._si(b, T4, capa)
                self._si(b, T5, con_255)
            return
        self._copiar(b, out, hi)
        # +1 si lo >= hi + 129
        self._copiar(b, T6, hi)
        b.add(T6, 129)
        self._ge_celdas(b, lo, T6, T4)
        def suma():
            b.add(out, 1)
        self._si(b, T4, suma)
        # -1 si hi >= lo + 129
        self._copiar(b, T6, lo)
        b.add(T6, 129)
        self._ge_celdas(b, hi, T6, T4)
        def resta():
            b.sub(out, 1)
        self._si(b, T4, resta)
        if tipo == 1:
            self._poner(b, T5, 255)
            self._restar_celda(b, T5, out)
            self._copiar(b, out, T5)

    def _decode16_ident_bf(self, b, raw, out, modo):
        """Decodifica una muestra de 16 bpc sin LUT de 65536 entradas.

        ``modo = (tipo, es_indice, tope)``:
          - tipo 0: /Decode [0 1] (color/gris): ``round(v/257)`` exacto con
            ``h = v>>8``, ``l = v&255``: ``h + [l>=h+129] - [h>=l+129]``;
          - tipo 1: inverso [1 0]: ``255 - anterior``;
          - es_indice con tope=hival y Decode [0 65535] / [65535 0]:
            ``min(v, hival)`` / ``min(65535-v, hival)``.
        Usa la tabla ``shift`` (x>>8, 65536 entradas) para separar h y l.
        """
        tipo, es_indice, tope = modo
        T2, T3, T4, T5, T6, T7 = (self._c(n) for n in
                                  ('TMP2', 'TMP3', 'TMP4', 'TMP5',
                                   'TMP6', 'TMP7'))
        if es_indice:
            if tipo == 0:
                self._copiar(b, out, raw)
            else:
                self._poner(b, T5, 65535)
                self._copiar(b, out, T5)
                self._restar_celda(b, out, raw)
            if tope < 255 or tope < 65535:
                self._copiar(b, T2, out)
                self._ge_const(b, T2, int(tope) + 1, T4)
                def capa():
                    self._poner(b, out, int(tope))
                self._si(b, T4, capa)
            return
        # h = shift[raw]; l = raw - 256*h
        self._leer_idx(b, 'shift', raw, T2)
        self._mul_const(b, T7, T2, 256)
        self._copiar(b, T3, raw)
        self._restar_celda(b, T3, T7)
        self._copiar(b, out, T2)
        # +1 si l >= h + 129
        self._copiar(b, T6, T2)
        b.add(T6, 129)
        self._ge_celdas(b, T3, T6, T4)
        def suma():
            b.add(out, 1)
        self._si(b, T4, suma)
        # -1 si h >= l + 129
        self._copiar(b, T6, T3)
        b.add(T6, 129)
        self._ge_celdas(b, T2, T6, T4)
        def resta():
            b.sub(out, 1)
        self._si(b, T4, resta)
        if tipo == 1:
            self._poner(b, T5, 255)
            self._restar_celda(b, T5, out)
            self._copiar(b, out, T5)

    # -- decodificación de color -------------------------------------------
    def _decodificar_muestras(self, b):
        """RAW -> DEC (muestras con /Decode) y paleta a PR/PG/PB (Indexed)."""
        spec = self.spec
        L = self.L
        if spec.espacio == 'indexed':
            if spec.bpc == 16 and L._predecode16:
                self._copiar(b, self._c('DEC0'), self._c('RAW0'))
            elif spec.bpc == 16 and L._modo16[0][0] != 2:
                self._decode16_ident_bf(b, self._c('RAW0'),
                                        self._c('DEC0'), L._modo16[0])
            else:
                self._leer_idx(b, 'lut0', self._c('RAW0'),
                               self._c('DEC0'))
            for c, out in enumerate(('PR', 'PG', 'PB')):
                self._leer_idx(b, 'pal%d' % c, self._c('DEC0'),
                               self._c(out))
        else:
            for c in range(spec.ncomp):
                if spec.bpc == 16 and L._predecode16:
                    self._copiar(b, self._c('DEC%d' % c),
                                 self._c('RAW%d' % c))
                elif spec.bpc == 16 and L._modo16[c][0] != 2:
                    self._decode16_ident_bf(b, self._c('RAW%d' % c),
                                            self._c('DEC%d' % c),
                                            L._modo16[c])
                else:
                    self._leer_idx(b, 'lut%d' % c, self._c('RAW%d' % c),
                                   self._c('DEC%d' % c))

    def _color_desde_dec(self, b):
        """DEC0.. -> PR/PG/PB (gray/rgb/cmyk)."""
        spec = self.spec
        if spec.espacio == 'gray':
            for out in ('PR', 'PG', 'PB'):
                self._copiar(b, self._c(out), self._c('DEC0'))
        elif spec.espacio == 'rgb':
            for c, out in enumerate(('PR', 'PG', 'PB')):
                self._copiar(b, self._c(out), self._c('DEC%d' % c))
        elif spec.espacio == 'cmyk':
            self._poner(b, self._c('RAW0'), 255)
            self._copiar(b, self._c('TMP0'), self._c('RAW0'))
            self._restar_celda(b, self._c('TMP0'), self._c('DEC3'))
            self._copiar(b, self._c('RAW3'), self._c('TMP0'))
            for c, out in enumerate(('PR', 'PG', 'PB')):
                self._copiar(b, self._c('TMP0'), self._c('RAW0'))
                self._restar_celda(b, self._c('TMP0'), self._c('DEC%d' % c))
                self._idx_mul(b, self._c('IDX0'), self._c('TMP0'),
                              self._c('RAW3'))
                self._leer_idx(b, 'mul', self._c('IDX0'), self._c('TMP1'))
                b.add(self._c('TMP1'), 127)
                self._leer_idx(b, 'div255', self._c('TMP1'),
                               self._c('TMP2'))
                self._copiar(b, self._c(out), self._c('TMP2'))

    def _limpiar_alpha(self, b):
        """PA = 255 y aplica color-key / máscara esténcil (antes de /Decode)."""
        spec = self.spec
        L = self.L
        self._poner(b, self._c('PA'), 255)
        if spec.mask_color_key:
            # KEY = 1 si TODAS las componentes están en su rango
            self._poner(b, self._c('KEY'), 1)
            pares = spec.mask_color_key
            maxv = (1 << spec.bpc) - 1
            for c in range(min(spec.ncomp, len(pares))):
                mn, mx = pares[c]
                lo = max(0, min(maxv, int(math.ceil(float(mn)))))
                hi = max(0, min(maxv, int(math.floor(float(mx)))))
                if lo > hi:
                    b.clear(self._c('KEY'))
                    continue
                # TMP0 = (RAWc >= lo) and (RAWc <= hi)
                self._ge_const(b, self._c('RAW%d' % c), lo,
                               self._c('TMP0'))
                self._ge_const(b, self._c('RAW%d' % c), hi + 1,
                               self._c('TMP1'))
                # TMP1 = !(RAWc >= hi+1) => RAWc <= hi
                self._es_cero(b, self._c('TMP1'), self._c('TMP1'))
                b.and_(self._c('TMP0'), self._c('TMP1'),
                       self._c('TMP2'), self._c('TMP3'))
                b.and_(self._c('KEY'), self._c('TMP2'),
                       self._c('TMP4'), self._c('TMP3'))
                self._copiar(b, self._c('KEY'), self._c('TMP4'))
            def enmascara():
                b.clear(self._c('PA'))
            self._si(b, self._c('KEY'), enmascara)
        if L.mascara_spec is not None:
            self._leer_opaco_estencil(b)
            def fuera():
                b.clear(self._c('PA'))
            # SMI = opaco (1/0); si no opaco, PA = 0
            self._es_cero(b, self._c('SMI'), self._c('TMP0'))
            self._si(b, self._c('TMP0'), fuera)

    def _leer_opaco_estencil(self, b):
        """SMI = 1 si la máscara esténcil /Mask es opaca en (X,Y)."""
        L = self.L
        mm = L.mascara_spec
        # pos = mmy[Y] + mmx[X]
        self._leer_idx(b, 'mmy', self._c('Y'), self._c('SMY'))
        self._leer_idx(b, 'mmx', self._c('X'), self._c('SMX'))
        self._copiar(b, self._c('MPOS'), self._c('SMY'))
        self._sumar(b, self._c('MPOS'), self._c('SMX'))
        # byte = mask_bits[div8[pos]]; bit = pos - 8*byte_idx
        self._leer_idx(b, 'div8', self._c('MPOS'), self._c('MBYTE'))
        self._mul_const(b, self._c('TMP7'), self._c('MBYTE'), 8)
        self._copiar(b, self._c('MBIT'), self._c('MPOS'))
        self._restar_celda(b, self._c('MBIT'), self._c('TMP7'))
        self._leer_idx(b, 'mask_bits', self._c('MBYTE'), self._c('MVAL'))
        # bit[MVAL*8 + MBIT]
        self._mul_const(b, self._c('TMP7'), self._c('MVAL'), 8)
        self._sumar(b, self._c('TMP7'), self._c('MBIT'))
        self._leer_idx(b, 'bit', self._c('TMP7'), self._c('SMI'))
        invertir = bool(mm.invertir_mascara)
        if invertir:
            # opaco = (bit == 0)
            self._copiar(b, self._c('TMP0'), self._c('SMI'))
            self._es_cero(b, self._c('TMP0'), self._c('SMI'))

    def _leer_alpha_smask(self, b):
        """ALPHA = alpha del SMask en (X,Y); conserva el resto."""
        L = self.L
        self._leer_idx(b, 'smy', self._c('Y'), self._c('SMY'))
        self._leer_idx(b, 'smx', self._c('X'), self._c('SMX'))
        self._copiar(b, self._c('SM_IDX'), self._c('SMY'))
        self._sumar(b, self._c('SM_IDX'), self._c('SMX'))
        self._leer_idx(b, 'smask', self._c('SM_IDX'), self._c('ALPHA'))

    def _matte_constante(self, b, c, matte_val):
        """TMP0 = clamp(round(matte_val*255), 0, 255)."""
        self._poner(b, self._c('TMP0'),
                    max(0, min(255, int(math.floor(
                        float(matte_val) * 255.0 + 0.5)))))

    def _matte_canal(self, b, celda, matte_val):
        """Aplica deshacer preblend /Matte a ``celda`` (0..255) con ALPHA.

        Modelo: ``clamp(round_half_up(mc + (c-mc)/a01), 0, 255)`` con
        ``mc = matte*255`` y ``a01 = alpha/255``.  En BF se usa punto fijo
        S=256 y división por restas sucesivas (cociente <= 255):
        ``floor((MCfp*a + (Cfp-MCfp)*255 + 128*a) / (256*a))``.
        """
        C = self._c('TMP0')
        MC = self._c('MCONST')
        # MCfp = round(matte*255*256)
        mfp = max(0, min(255 * 256,
                         int(math.floor(float(matte_val) * 255.0 * 256.0
                                        + 0.5))))
        self._poner(b, MC, mfp)
        # Si ALPHA == 0 -> constante matte*255
        def sin_alpha():
            self._matte_constante(b, b, matte_val)
            self._copiar(b, celda, self._c('TMP0'))
        self._si_cero(b, self._c('ALPHA'), sin_alpha)
        def con_alpha():
            # Cfp = celda * 256 (TMP0 no debe haberse tocado antes)
            self._mul_const(b, C, celda, 256)
            # TMP1 = C >= MC ?
            self._ge_celdas(b, C, MC, self._c('TMP1'))
            def positivo():
                # numerator = MC*a + (C-MC)*255 + 128*a
                # den = 256*a
                self._mul_celdas(b, self._c('MNUM'), MC,
                                 self._c('ALPHA'))
                self._copiar(b, self._c('TMP2'), C)
                self._restar_celda(b, self._c('TMP2'), MC)
                self._mul_const(b, self._c('MVAL'), self._c('TMP2'), 255)
                self._sumar(b, self._c('MNUM'), self._c('MVAL'))
                self._mul_const(b, self._c('MVAL'), self._c('ALPHA'), 128)
                self._sumar(b, self._c('MNUM'), self._c('MVAL'))
                self._mul_const(b, self._c('MDEN'), self._c('ALPHA'), 256)
                self._dividir_restas(b, self._c('MNUM'),
                                     self._c('MDEN'), self._c('MQ'))
                # clamp 255
                self._copiar(b, self._c('TMP3'), self._c('MQ'))
                self._ge_const(b, self._c('TMP3'), 256, self._c('TMP4'))
                def capa():
                    self._poner(b, self._c('MQ'), 255)
                self._si(b, self._c('TMP4'), capa)
                self._copiar(b, celda, self._c('MQ'))
            def negativo():
                # base = MC*a + 128*a ; d = (MC-C)*255
                self._copiar(b, self._c('TMP2'), MC)
                self._restar_celda(b, self._c('TMP2'), C)
                self._mul_const(b, self._c('MVAL'), self._c('TMP2'), 255)
                # TMP3 = d
                self._copiar(b, self._c('TMP3'), self._c('MVAL'))
                self._mul_celdas(b, self._c('MNUM'), MC,
                                 self._c('ALPHA'))
                self._mul_const(b, self._c('MVAL'), self._c('ALPHA'), 128)
                self._sumar(b, self._c('MNUM'), self._c('MVAL'))
                # si MNUM <= TMP3 -> 0
                self._ge_celdas(b, self._c('MNUM'), self._c('TMP3'),
                                self._c('TMP5'))
                def nulo():
                    b.clear(celda)
                self._si_cero(b, self._c('TMP5'), nulo)
                def hay():
                    self._restar_celda(b, self._c('MNUM'),
                                       self._c('TMP3'))
                    self._mul_const(b, self._c('MDEN'), self._c('ALPHA'),
                                    256)
                    self._dividir_restas(b, self._c('MNUM'),
                                         self._c('MDEN'), self._c('MQ'))
                    self._copiar(b, self._c('TMP3'), self._c('MQ'))
                    self._ge_const(b, self._c('TMP3'), 256,
                                   self._c('TMP4'))
                    def capa():
                        self._poner(b, self._c('MQ'), 255)
                    self._si(b, self._c('TMP4'), capa)
                    self._copiar(b, celda, self._c('MQ'))
                self._si(b, self._c('TMP5'), hay)
            self._si(b, self._c('TMP1'), positivo)
            self._si_cero(b, self._c('TMP1'), negativo)
        self._si(b, self._c('ALPHA'), con_alpha)

    def _mul_celdas(self, b, dst, a, c):
        """dst = a * c (celdas); conserva a y c; dst distinto de a y c."""
        self._copiar(b, self._c('CNT2'), c)
        b.clear(dst)
        def paso():
            self._sumar(b, dst, a)
            b.sub(self._c('CNT2'), 1)
        b.while_(self._c('CNT2'), paso)

    def _dividir_restas(self, b, num, den, out):
        """out = num // den (celdas; cociente <= 255); destruye num."""
        self._copiar(b, self._c('MDIV'), den)
        b.clear(out)
        self._poner(b, self._c('MPOS'), 1)
        def cuerpo():
            self._ge_celdas(b, num, self._c('MDIV'), self._c('TMP7'))
            def resta():
                self._restar_celda(b, num, self._c('MDIV'))
                b.add(out, 1)
            self._si(b, self._c('TMP7'), resta)
            self._ge_celdas(b, num, self._c('MDIV'), self._c('TMP7'))
            self._copiar(b, self._c('MPOS'), self._c('TMP7'))
        b.while_(self._c('MPOS'), cuerpo)

    def _aplicar_mascaras_y_decode(self, b):
        """Pipeline completo de un píxel de color/máscara suave.

        - ``_limpiar_alpha``: PA/color-key/esténcil.
        - ``_decodificar_muestras``: LUTs /Decode (cualquier bpc) y paleta.
        - SMask: PA = alpha (sobrescribe, como el modelo Python).
        - Matte: deshace preblend en componentes (o RGB en Indexed).
        - ``_color_desde_dec``: gray/rgb/cmyk -> PR/PG/PB.
        """
        spec = self.spec
        L = self.L
        self._limpiar_alpha(b)
        self._decodificar_muestras(b)
        if L.smask_spec is not None:
            self._leer_alpha_smask(b)
            self._copiar(b, self._c('PA'), self._c('ALPHA'))
            if L.matte is not None:
                m = tuple(L.matte)
                if spec.espacio == 'indexed':
                    for c, out in enumerate(('PR', 'PG', 'PB')):
                        mc = m[c] if c < len(m) else 0.0
                        self._matte_canal(b, self._c(out), mc)
                else:
                    if len(m) == 1 and spec.ncomp > 1:
                        m = m * spec.ncomp
                    for c in range(spec.ncomp):
                        mc = m[c] if c < len(m) else 0.0
                        self._matte_canal(b, self._c('DEC%d' % c), mc)
        if spec.espacio != 'indexed':
            self._color_desde_dec(b)

    def _decodificar_a_rgb(self, b):
        """Compatibilidad: decodifica un píxel completo con máscaras."""
        self._aplicar_mascaras_y_decode(b)

    def _decodificar_sin_mascaras(self, b):
        """Decodifica un píxel sin alfa (bilineal; sin máscaras)."""
        self._decodificar_muestras(b)
        if self.spec.espacio != 'indexed':
            self._color_desde_dec(b)

    def _decodificar_a_rgb_old(self, b):
        """RAW0.. -> PR,PG,PB (y PA según máscara) usando LUTs/paleta."""
        spec = self.spec
        if spec.espacio == 'gray':
            self._leer_idx(b, 'lut0', self._c('RAW0'), self._c('DEC0'))
            for out in ('PR', 'PG', 'PB'):
                self._copiar(b, self._c(out), self._c('DEC0'))
            self._poner(b, self._c('PA'), 255)
        elif spec.espacio == 'rgb':
            for c, out in enumerate(('PR', 'PG', 'PB')):
                self._leer_idx(b, 'lut%d' % c, self._c('RAW%d' % c),
                               self._c('DEC%d' % c))
                self._copiar(b, self._c(out), self._c('DEC%d' % c))
            self._poner(b, self._c('PA'), 255)
        elif spec.espacio == 'cmyk':
            # DECc = LUT_c[RAWc]; RGB = ((255-DECc)*(255-DEC3)+127)//255
            # con mul[w*256+v]=w*v y div255[s]=s//255 (ambas en runtime).
            for c in range(4):
                self._leer_idx(b, 'lut%d' % c, self._c('RAW%d' % c),
                               self._c('DEC%d' % c))
            # RAW0 = 255 constante; RAW3 = 255 - DEC3 (complemento del negro)
            self._poner(b, self._c('RAW0'), 255)
            self._copiar(b, self._c('TMP0'), self._c('RAW0'))
            self._restar_celda(b, self._c('TMP0'), self._c('DEC3'))
            self._copiar(b, self._c('RAW3'), self._c('TMP0'))
            for c, out in enumerate(('PR', 'PG', 'PB')):
                self._copiar(b, self._c('TMP0'), self._c('RAW0'))
                self._restar_celda(b, self._c('TMP0'), self._c('DEC%d' % c))
                self._idx_mul(b, self._c('IDX0'), self._c('TMP0'),
                              self._c('RAW3'))
                self._leer_idx(b, 'mul', self._c('IDX0'), self._c('TMP1'))
                b.add(self._c('TMP1'), 127)
                self._leer_idx(b, 'div255', self._c('TMP1'),
                               self._c('TMP2'))
                self._copiar(b, self._c(out), self._c('TMP2'))
            self._poner(b, self._c('PA'), 255)
        elif spec.espacio == 'indexed':
            self._leer_idx(b, 'lut0', self._c('RAW0'), self._c('DEC0'))
            for c, out in enumerate(('PR', 'PG', 'PB')):
                self._leer_idx(b, 'pal%d' % c, self._c('DEC0'),
                               self._c(out))
            self._poner(b, self._c('PA'), 255)

    # -- nearest ------------------------------------------------------------
    def _capturar_nearest(self, b):
        """Si ACTIVE y sx[S]==X, escribe el píxel en fila[4*S] y avanza S."""
        L = self.L
        def con_activo():
            # LOOPVAR = SREM; mientras LOOPVAR: comparar sx[S]==X
            self._copiar(b, self._c('LOOPVAR'), self._c('SREM'))
            def vuelta():
                self._leer_idx(b, 'sx', self._c('S'), self._c('TMP0'))
                self._igual_celdas(b, self._c('TMP0'), self._c('X'),
                                   self._c('TMP1'))
                def coincide():
                    idx = self._c('IDX0')
                    self._mul_const(b, idx, self._c('S'), 4)
                    for c, val in enumerate(('PR', 'PG', 'PB', 'PA')):
                        if c:
                            b.add(idx, 1)
                        self._escribir_idx(b, 'fila', idx, self._c(val))
                    b.add(self._c('S'), 1)
                    b.sub(self._c('SREM'), 1)
                    b.sub(self._c('LOOPVAR'), 1)
                def no_coincide():
                    b.clear(self._c('LOOPVAR'))
                self._si(b, self._c('TMP1'), coincide)
                self._si_cero(b, self._c('TMP1'), no_coincide)
            b.while_(self._c('LOOPVAR'), vuelta)
        self._si(b, self._c('ACTIVE'), con_activo)

    def _copiar_fila_a_fb(self, b, oy_cell):
        """Copia fila[4*s] (RGBA) a la fila de fb, componiendo alfa.

        Con alfa 255 escribe directo; con 0 no toca; con alfa parcial mezcla
        ``(src*a + dst*(255-a) + 127)//255`` igual que
        ``SalidaFramebuffer(canales=3)`` del modelo Python.
        """
        L = self.L
        # FBASE_CUR = fbase[OY]
        self._leer_idx(b, 'fbase', oy_cell, self._c('FBASE_CUR'))
        # RC = s = 0..OW-1
        b.clear(self._c('RC'))
        def vuelta_s():
            def con_visx():
                # COL3_CUR = col3[s]
                self._leer_idx(b, 'col3', self._c('RC'),
                               self._c('COL3_CUR'))
                # destino = FBASE_CUR + COL3_CUR
                self._copiar(b, self._c('IDX1'), self._c('FBASE_CUR'))
                self._sumar(b, self._c('IDX1'), self._c('COL3_CUR'))
                # alpha = fila[4*s+3]
                self._mul_const(b, self._c('IDX0'), self._c('RC'), 4)
                self._copiar(b, self._c('IDX2'), self._c('IDX0'))
                b.add(self._c('IDX2'), 3)
                self._leer_idx(b, 'fila', self._c('IDX2'),
                               self._c('TMP2'))
                def con_alfa():
                    # si alpha == 255: escritura directa
                    self._igual_const(b, self._c('TMP2'), 255,
                                      self._c('TMP5'))
                    def directa():
                        for c, val in enumerate(('PR', 'PG', 'PB')):
                            self._copiar(b, self._c('IDX3'),
                                         self._c('IDX0'))
                            if c:
                                b.add(self._c('IDX3'), c)
                            self._leer_idx(b, 'fila', self._c('IDX3'),
                                           self._c(val))
                            self._escribir_idx(b, 'fb', self._c('IDX1'),
                                               self._c(val))
                            if c < 2:
                                b.add(self._c('IDX1'), 1)
                    def parcial():
                        # TMP3 = inv = 255 - alpha
                        b.clear(self._c('TMP3'))
                        b.add(self._c('TMP3'), 255)
                        self._restar_celda(b, self._c('TMP3'),
                                           self._c('TMP2'))
                        for c in range(3):
                            self._copiar(b, self._c('IDX3'),
                                         self._c('IDX0'))
                            if c:
                                b.add(self._c('IDX3'), c)
                            self._leer_idx(b, 'fila', self._c('IDX3'),
                                           self._c('MVAL'))
                            self._leer_idx(b, 'fb', self._c('IDX1'),
                                           self._c('MREM'))
                            # (src*a + dst*(255-a) + 127) // 255 sin tablas
                            self._mul_celdas(b, self._c('MQ'),
                                             self._c('MVAL'),
                                             self._c('TMP2'))
                            self._mul_celdas(b, self._c('MNUM'),
                                             self._c('MREM'),
                                             self._c('TMP3'))
                            self._sumar(b, self._c('MQ'),
                                        self._c('MNUM'))
                            b.add(self._c('MQ'), 127)
                            self._poner(b, self._c('MDEN'), 255)
                            self._dividir_restas(b, self._c('MQ'),
                                                 self._c('MDEN'),
                                                 self._c('MNUM'))
                            self._escribir_idx(b, 'fb',
                                               self._c('IDX1'),
                                               self._c('MNUM'))
                            if c < 2:
                                b.add(self._c('IDX1'), 1)
                    self._si(b, self._c('TMP5'), directa)
                    self._si_cero(b, self._c('TMP5'), parcial)
                self._si(b, self._c('TMP2'), con_alfa)
            self._leer_idx(b, 'visx', self._c('RC'), self._c('TMP0'))
            self._si(b, self._c('TMP0'), con_visx)
            b.add(self._c('RC'), 1)
        self._bucle(b, self._c('RS'), L.OW, vuelta_s)

    def _fin_fila_nearest(self, b):
        L = self.L
        spec = self.spec
        def con_activo():
            # Emitir todas las oy con sy[oy] == Y
            self._copiar(b, self._c('LOOPVAR'), self._c('OYREM'))
            def vuelta_oy():
                self._leer_idx(b, 'sy', self._c('OY'), self._c('TMP0'))
                self._igual_celdas(b, self._c('TMP0'), self._c('Y'),
                                   self._c('TMP1'))
                def coincide():
                    if L.salida == 'fb':
                        def visy_si():
                            self._copiar_fila_a_fb(b, self._c('OY'))
                        self._leer_idx(b, 'visy', self._c('OY'),
                                       self._c('TMP2'))
                        self._si(b, self._c('TMP2'), visy_si)
                    b.add(self._c('OY'), 1)
                    b.sub(self._c('OYREM'), 1)
                    b.sub(self._c('LOOPVAR'), 1)
                def no_coincide():
                    b.clear(self._c('LOOPVAR'))
                self._si(b, self._c('TMP1'), coincide)
                self._si_cero(b, self._c('TMP1'), no_coincide)
            b.while_(self._c('LOOPVAR'), vuelta_oy)
            # Cargar SY de la próxima oy, o 0 si no quedan
            def hay_oy():
                self._leer_idx(b, 'sy', self._c('OY'), self._c('SY'))
            self._si(b, self._c('OYREM'), hay_oy)
            def no_hay():
                b.clear(self._c('SY'))
            self._si_cero(b, self._c('OYREM'), no_hay)
        self._si(b, self._c('ACTIVE'), con_activo)
        # Avanzar fila
        b.add(self._c('Y'), 1)
        b.sub(self._c('YREM'), 1)
        b.clear(self._c('ACTIVE'))
        b.clear(self._c('X'))
        b.clear(self._c('S'))
        self._poner(b, self._c('XREM'), spec.W)
        self._poner(b, self._c('SREM'), L.OW)
        def quedan():
            def hay_oy():
                self._igual_celdas(b, self._c('SY'), self._c('Y'),
                                   self._c('TMP0'))
                def activa():
                    self._poner(b, self._c('ACTIVE'), 1)
                self._si(b, self._c('TMP0'), activa)
            self._si(b, self._c('OYREM'), hay_oy)
        self._si(b, self._c('YREM'), quedan)
        self._poner(b, self._c('FINB'), 1)

    def _procesar_pixel_nearest_color(self, b):
        self._aplicar_mascaras_y_decode(b)
        self._capturar_nearest(b)
        # avanzar x
        b.add(self._c('X'), 1)
        b.sub(self._c('XREM'), 1)
        def fin():
            self._fin_fila_nearest(b)
        self._si_cero(b, self._c('XREM'), fin)

    def _pixel_completo(self, b):
        L = self.L
        if L.escala == 'nearest':
            self._procesar_pixel_nearest_color(b)
        elif L.escala == 'box':
            self._procesar_pixel_box(b)
        else:
            self._procesar_pixel_bilinear(b)

    def _muestra_a_raw_y_avanza(self, b, val_cell):
        """Guarda una muestra en RAW[COMP] y, al completar el píxel, procesa."""
        spec = self.spec
        ncomp = spec.ncomp
        for c in range(ncomp):
            self._igual_const(b, self._c('COMP'), c, self._c('TMP0'))
            def guardar(c=c):
                self._copiar(b, self._c('RAW%d' % c), val_cell)
            self._si(b, self._c('TMP0'), guardar)
        b.add(self._c('COMP'), 1)
        self._igual_const(b, self._c('COMP'), ncomp, self._c('TMP0'))
        def completo():
            b.clear(self._c('COMP'))
            self._pixel_completo(b)
        self._si(b, self._c('TMP0'), completo)

    def _byte_bits_generico(self, b, byte_cell, bpc, tabla='sbit'):
        """Byte con muestras empaquetadas de ``bpc`` (1/2/4) MSB-first."""
        slots = 8 // bpc
        self._copiar(b, self._c('MVAL'), byte_cell)
        b.clear(self._c('POS2'))
        b.clear(self._c('FINB'))
        def step():
            # Sólo procesar mientras no se haya terminado la fila dentro del
            # byte (el resto son bits de relleno).
            self._es_cero(b, self._c('FINB'), self._c('TMP0'))
            def cuerpo():
                self._mul_const(b, self._c('IDX0'), self._c('MVAL'),
                                slots)
                self._sumar(b, self._c('IDX0'), self._c('POS2'))
                self._leer_idx(b, tabla, self._c('IDX0'),
                               self._c('TMP6'))
                self._muestra_a_raw_y_avanza(b, self._c('TMP6'))
            self._si(b, self._c('TMP0'), cuerpo)
            b.add(self._c('POS2'), 1)
        self._bucle(b, self._c('SLOTCNT'), slots, step)
        b.clear(self._c('POS2'))

    def _byte_16_generico(self, b, byte_cell):
        """Byte de muestra 16 bpc big-endian (dos fases POS2 0/1)."""
        # TMP1 = 1 si estamos en fase alta (POS2 == 0)
        self._es_cero(b, self._c('POS2'), self._c('TMP1'))
        def alta():
            self._copiar(b, self._c('MBYTE'), byte_cell)
            self._poner(b, self._c('POS2'), 1)
        def baja():
            L = self.L
            if L._predecode16:
                # decodifica con (hi, lo) según la componente COMP
                for c, modo in enumerate(L._modo16):
                    self._igual_const(b, self._c('COMP'), c,
                                      self._c('TMP0'))
                    def dec(modo=modo):
                        self._decode16_par_bf(
                            b, self._c('MBYTE'), byte_cell,
                            self._c('MVAL'), modo)
                    self._si(b, self._c('TMP0'), dec)
                self._muestra_a_raw_y_avanza(b, self._c('MVAL'))
            else:
                self._mul_const(b, self._c('MVAL'), self._c('MBYTE'), 256)
                self._sumar(b, self._c('MVAL'), byte_cell)
                self._muestra_a_raw_y_avanza(b, self._c('MVAL'))
            b.clear(self._c('POS2'))
        self._si(b, self._c('TMP1'), alta)
        self._es_cero(b, self._c('TMP1'), self._c('TMP2'))
        self._si(b, self._c('TMP2'), baja)

    def _byte_color_nearest(self, b, byte_cell):
        spec = self.spec
        ncomp = spec.ncomp
        for c in range(ncomp):
            self._igual_const(b, self._c('COMP'), c, self._c('TMP0'))
            def guardar(c=c):
                self._copiar(b, self._c('RAW%d' % c), byte_cell)
            self._si(b, self._c('TMP0'), guardar)
        b.add(self._c('COMP'), 1)
        self._igual_const(b, self._c('COMP'), ncomp, self._c('TMP0'))
        def completo():
            b.clear(self._c('COMP'))
            self._decodificar_a_rgb(b)
            self._procesar_pixel_nearest_color(b)
        self._si(b, self._c('TMP0'), completo)

    def _byte_mask_nearest(self, b, byte_cell):
        """Procesa un byte de ImageMask: 8 bits MSB-first, fila = ceil(W/8)."""
        spec = self.spec
        self._copiar(b, self._c('RAW0'), byte_cell)
        b.clear(self._c('POS'))
        self._poner(b, self._c('BCNT'), 8)
        b.clear(self._c('FINBYTE'))
        def vuelta_bit():
            def no_fin():
                def hay_pix():
                    # bit = bit[RAW0*8 + POS]
                    self._mul_const(b, self._c('IDX0'),
                                    self._c('RAW0'), 8)
                    self._sumar(b, self._c('IDX0'), self._c('POS'))
                    self._leer_idx(b, 'bit', self._c('IDX0'),
                                   self._c('TMP0'))
                    # PINT = (bit == 0) xor invertir
                    self._igual_const(b, self._c('TMP0'), 0,
                                      self._c('TMP1'))
                    if spec.invertir_mascara:
                        self._copiar(b, self._c('PINT'),
                                     self._c('TMP0'))
                    else:
                        self._copiar(b, self._c('PINT'),
                                     self._c('TMP1'))
                    if self.L.mascara_spec is not None:
                        self._leer_opaco_estencil(b)
                        self._es_cero(b, self._c('SMI'), self._c('TMP2'))
                        def no_opaco():
                            b.clear(self._c('PINT'))
                        self._si(b, self._c('TMP2'), no_opaco)
                    b.clear(self._c('PR'))
                    b.clear(self._c('PG'))
                    b.clear(self._c('PB'))
                    b.clear(self._c('PA'))
                    def pintar():
                        for out, v in (('PR', self.color_actual[0]),
                                       ('PG', self.color_actual[1]),
                                       ('PB', self.color_actual[2])):
                            if v:
                                b.add(self._c(out), v)
                        self._poner(b, self._c('PA'), 255)
                    self._si(b, self._c('PINT'), pintar)
                    self._capturar_nearest(b)
                    b.add(self._c('X'), 1)
                    b.sub(self._c('XREM'), 1)
                    def fin_fila_byte():
                        self._fin_fila_nearest(b)
                        self._poner(b, self._c('FINBYTE'), 1)
                    self._si_cero(b, self._c('XREM'), fin_fila_byte)
                self._si(b, self._c('XREM'), hay_pix)
            self._si_cero(b, self._c('FINBYTE'), no_fin)
            b.add(self._c('POS'), 1)
            b.sub(self._c('BCNT'), 1)
        b.while_(self._c('BCNT'), vuelta_bit)

    # -- box ----------------------------------------------------------------
    def _acumular_hrow(self, b, wcell):
        """hrow[can*s + c] += (PR,PG,PB[,PA]) * w para la columna HCOL."""
        L = self.L
        can = L.canales_box
        valores = ('PR', 'PG', 'PB', 'PA')[:can]
        # if w == 0 skip
        self._es_cero(b, wcell, self._c('TMP0'))
        def no_cero():
            self._mul_const(b, self._c('IDX0'), self._c('HCOL'), can)
            for c, val in enumerate(valores):
                self._idx_mul(b, self._c('IDX1'), wcell, self._c(val))
                self._leer_idx(b, 'mul', self._c('IDX1'),
                               self._c('TMP1'))
                self._copiar(b, self._c('IDX2'), self._c('IDX0'))
                if c:
                    b.add(self._c('IDX2'), c)
                self._leer_idx(b, 'hrow', self._c('IDX2'),
                               self._c('TMP2'))
                self._sumar(b, self._c('TMP2'), self._c('TMP1'))
                self._escribir_idx(b, 'hrow', self._c('IDX2'),
                                   self._c('TMP2'))
        self._si_cero(b, self._c('TMP0'), no_cero)

    def _procesar_pixel_box(self, b):
        self._decodificar_a_rgb(b)
        # contribución 1: HCOL=x_sa[X], w=x_wa[X]
        self._leer_idx(b, 'x_sa', self._c('X'), self._c('HCOL'))
        self._leer_idx(b, 'x_wa', self._c('X'), self._c('WEIGHT'))
        self._acumular_hrow(b, self._c('WEIGHT'))
        # contribución 2: HCOL=x_sb[X], w=x_wb[X]
        self._leer_idx(b, 'x_sb', self._c('X'), self._c('HCOL'))
        self._leer_idx(b, 'x_wb', self._c('X'), self._c('WEIGHT'))
        self._acumular_hrow(b, self._c('WEIGHT'))
        b.add(self._c('X'), 1)
        b.sub(self._c('XREM'), 1)
        def fin():
            self._fin_fila_box(b)
        self._si_cero(b, self._c('XREM'), fin)

    def _byte_color_box(self, b, byte_cell):
        spec = self.spec
        ncomp = spec.ncomp
        for c in range(ncomp):
            self._igual_const(b, self._c('COMP'), c, self._c('TMP0'))
            def guardar(c=c):
                self._copiar(b, self._c('RAW%d' % c), byte_cell)
            self._si(b, self._c('TMP0'), guardar)
        b.add(self._c('COMP'), 1)
        self._igual_const(b, self._c('COMP'), ncomp, self._c('TMP0'))
        def completo():
            b.clear(self._c('COMP'))
            self._procesar_pixel_box(b)
        self._si(b, self._c('TMP0'), completo)

    def _fin_fila_box(self, b):
        L = self.L
        can = L.canales_box
        # 1) redondear hrow (shift[raw+128]) y sumar a acc con wy_a[Y]
        #    recorrer s=0..OW-1 y c=0..can-1
        def por_celdas(cuerpo):
            b.clear(self._c('RC'))
            def vuelta_s():
                cuerpo()
                b.add(self._c('RC'), 1)
            self._bucle(b, self._c('RS'), L.OW, vuelta_s)

        def paso_vertical():
            self._leer_idx(b, 'wy_a', self._c('Y'), self._c('WY'))
            self._mul_const(b, self._c('IDX0'), self._c('RC'), can)
            def canal(c):
                idx = self._c('IDX2')
                self._copiar(b, idx, self._c('IDX0'))
                if c:
                    b.add(idx, c)
                # val = shift[hrow[idx] + 128]
                self._leer_idx(b, 'hrow', idx, self._c('VAL'))
                b.add(self._c('VAL'), 128)
                self._leer_idx(b, 'shift', self._c('VAL'),
                               self._c('VAL2'))
                self._escribir_idx(b, 'hrow', idx, self._c('VAL2'))
                # acc[idx] += mul[WY*256 + VAL2]
                self._idx_mul(b, self._c('IDX1'), self._c('WY'),
                              self._c('VAL2'))
                self._leer_idx(b, 'mul', self._c('IDX1'),
                               self._c('TMP0'))
                self._leer_idx(b, 'acc', idx, self._c('TMP1'))
                self._sumar(b, self._c('TMP1'), self._c('TMP0'))
                self._escribir_idx(b, 'acc', idx, self._c('TMP1'))
            for c in range(can):
                canal(c)
        por_celdas(paso_vertical)

        # 2) si vfin[Y]: emitir fila OY a fila/fb si visy y resetear
        self._leer_idx(b, 'vfin', self._c('Y'), self._c('TMP5'))
        def con_vfin():
            if L.salida in ('fb', 'fila'):
                def visy_si():
                    b.clear(self._c('RC'))
                    def vuelta_salida():
                        self._mul_const(b, self._c('IDX0'),
                                        self._c('RC'), can)
                        # canales RGBA a fila[4*s + c]
                        for c in range(can):
                            idx = self._c('IDX2')
                            self._copiar(b, idx, self._c('IDX0'))
                            if c:
                                b.add(idx, c)
                            self._leer_idx(b, 'acc', idx,
                                           self._c('VAL'))
                            b.add(self._c('VAL'), 128)
                            self._leer_idx(b, 'shift',
                                           self._c('VAL'),
                                           self._c('VAL2'))
                            self._copiar(b, self._c('IDX3'),
                                         self._c('RC'))
                            self._mul_const(b, self._c('IDX3'),
                                            self._c('RC'), 4)
                            if c:
                                b.add(self._c('IDX3'), c)
                            self._escribir_idx(b, 'fila',
                                               self._c('IDX3'),
                                               self._c('VAL2'))
                        if can == 3:
                            self._mul_const(b, self._c('IDX3'),
                                            self._c('RC'), 4)
                            b.add(self._c('IDX3'), 3)
                            self._poner(b, self._c('VAL2'), 255)
                            self._escribir_idx(b, 'fila',
                                               self._c('IDX3'),
                                               self._c('VAL2'))
                        b.add(self._c('RC'), 1)
                    self._bucle(b, self._c('RS'), L.OW, vuelta_salida)
                    if L.salida == 'fb':
                        self._copiar_fila_a_fb(b, self._c('OY'))
                self._leer_idx(b, 'visy', self._c('OY'), self._c('TMP1'))
                self._si(b, self._c('TMP1'), visy_si)
            b.add(self._c('OY'), 1)
            # acc = hrow * wy_b[Y]
            self._leer_idx(b, 'wy_b', self._c('Y'), self._c('WY'))
            b.clear(self._c('RC'))
            def vuelta_reset():
                self._mul_const(b, self._c('IDX0'), self._c('RC'), can)
                for c in range(can):
                    idx = self._c('IDX2')
                    self._copiar(b, idx, self._c('IDX0'))
                    if c:
                        b.add(idx, c)
                    self._leer_idx(b, 'hrow', idx, self._c('VAL'))
                    self._idx_mul(b, self._c('IDX1'), self._c('WY'),
                                  self._c('VAL'))
                    self._leer_idx(b, 'mul', self._c('IDX1'),
                                   self._c('VAL2'))
                    self._escribir_idx(b, 'acc', idx, self._c('VAL2'))
                b.add(self._c('RC'), 1)
            self._bucle(b, self._c('RS'), L.OW, vuelta_reset)
        self._si(b, self._c('TMP5'), con_vfin)
        def sin_vfin():
            # acc ya actualizado; no se toca
            pass
        self._si_cero(b, self._c('TMP5'), sin_vfin)

        # 3) hrow a cero
        b.clear(self._c('RC'))
        def vuelta_limpiar():
            self._mul_const(b, self._c('IDX0'), self._c('RC'), can)
            for c in range(can):
                idx = self._c('IDX2')
                self._copiar(b, idx, self._c('IDX0'))
                if c:
                    b.add(idx, c)
                b.clear(self._c('VAL'))
                self._escribir_idx(b, 'hrow', idx, self._c('VAL'))
            b.add(self._c('RC'), 1)
        self._bucle(b, self._c('RS'), L.OW, vuelta_limpiar)
        # 4) avanzar fila
        b.add(self._c('Y'), 1)
        b.sub(self._c('YREM'), 1)
        b.clear(self._c('X'))
        self._poner(b, self._c('XREM'), self.spec.W)
        self._poner(b, self._c('FINB'), 1)

    def _mezcla_q8(self, b, out, a_cell, b_cell, w_cell):
        """out = (a*(256-w) + b*w + 128) >> 8 con mul/shift (conserva args).

        Los pesos Q8 de ``geometria_bilinear`` pueden ser 0 o 256; la tabla
        ``mul`` sólo direcciona v=0..255, así que w==0 devuelve ``a`` y
        w==256 devuelve ``b`` sin multiplicar.  Temporales: TMP0, TMP1,
        IDX0, VAL, VAL2, DEC0, DEC1.  ``out`` puede coincidir con ``b_cell``.
        """
        T0, T1 = self._c('TMP0'), self._c('TMP1')
        IX = self._c('IDX0')
        VA, VB = self._c('VAL'), self._c('VAL2')
        F0, F256 = self._c('DEC0'), self._c('DEC1')
        # Banderas: peso 0 o 256 (extremos de la interpolación)
        self._es_cero(b, w_cell, F0)
        self._igual_const(b, w_cell, 256, F256)
        def copia_a():
            self._copiar(b, out, a_cell)
        def copia_b():
            self._copiar(b, out, b_cell)
        self._si(b, F0, copia_a)
        self._si(b, F256, copia_b)
        def mezcla():
            # inv = 256 - w (1..255 aquí)
            b.clear(T0)
            b.add(T0, 256)
            self._restar_celda(b, T0, w_cell)
            self._idx_mul(b, IX, a_cell, T0)
            self._leer_idx(b, 'mul', IX, VA)
            self._idx_mul(b, IX, b_cell, w_cell)
            self._leer_idx(b, 'mul', IX, VB)
            self._copiar(b, T1, VA)
            self._sumar(b, T1, VB)
            b.add(T1, 128)
            self._leer_idx(b, 'shift', T1, out)
        def si_no_cero():
            self._si_cero(b, F256, mezcla)
        self._si_cero(b, F0, si_no_cero)

    def _procesar_pixel_bilinear(self, b):
        """Decodifica el píxel y lo guarda en rowbuf[3*X + c] (RGB)."""
        L = self.L
        self._decodificar_sin_mascaras(b)
        IX = self._c('IDX0')
        T = self._c('TMP3')
        self._mul_const(b, IX, self._c('X'), 3)
        for c, val in enumerate(('PR', 'PG', 'PB')):
            self._copiar(b, T, IX)
            if c:
                b.add(T, c)
            self._escribir_idx(b, 'rowbuf', T, self._c(val))
        b.add(self._c('X'), 1)
        b.sub(self._c('XREM'), 1)
        self._si_cero(b, self._c('XREM'),
                      lambda: self._fin_fila_bilinear(b))

    def _byte_color_bilinear(self, b, byte_cell):
        spec = self.spec
        ncomp = spec.ncomp
        for c in range(ncomp):
            self._igual_const(b, self._c('COMP'), c, self._c('TMP0'))
            def guardar(c=c):
                self._copiar(b, self._c('RAW%d' % c), byte_cell)
            self._si(b, self._c('TMP0'), guardar)
        b.add(self._c('COMP'), 1)
        self._igual_const(b, self._c('COMP'), ncomp, self._c('TMP0'))
        def completo():
            b.clear(self._c('COMP'))
            self._procesar_pixel_bilinear(b)
        self._si(b, self._c('TMP0'), completo)

    def _fin_fila_bilinear(self, b):
        """Calcula hcur[3*s] y emite las filas de salida pendientes."""
        L = self.L
        OW, OH = L.OW, L.OH
        # --- 1) fila horizontal hcur = interp(rowbuf[x0], rowbuf[x1], bwx)
        b.clear(self._c('RC'))
        def hor_s():
            RC = self._c('RC')
            self._leer_idx(b, 'bx0', RC, self._c('HCOL'))
            self._leer_idx(b, 'bx1', RC, self._c('WEIGHT'))
            self._leer_idx(b, 'bwx', RC, self._c('WY'))
            self._mul_const(b, self._c('HROW_IDX'), self._c('HCOL'), 3)
            self._mul_const(b, self._c('ACC_IDX'), self._c('WEIGHT'), 3)
            self._mul_const(b, self._c('FBASE_CUR'), RC, 3)
            T = self._c('TMP3')
            for c in range(3):
                self._copiar(b, T, self._c('HROW_IDX'))
                if c:
                    b.add(T, c)
                self._leer_idx(b, 'rowbuf', T, self._c('RAW0'))
                self._copiar(b, T, self._c('ACC_IDX'))
                if c:
                    b.add(T, c)
                self._leer_idx(b, 'rowbuf', T, self._c('RAW1'))
                self._mezcla_q8(b, self._c('RAW2'), self._c('RAW0'),
                                self._c('RAW1'), self._c('WY'))
                self._copiar(b, T, self._c('FBASE_CUR'))
                if c:
                    b.add(T, c)
                self._escribir_idx(b, 'hcur', T, self._c('RAW2'))
            b.add(RC, 1)
        self._bucle(b, self._c('RS'), OW, hor_s)

        # --- 2) emitir filas de salida oy con by0[oy]==Y o by1[oy]==Y
        b.clear(self._c('OY'))
        b.clear(self._c('S'))
        def emitir_oy():
            OY = self._c('OY')
            Y = self._c('Y')
            # flag PINT = (by0[OY]==Y)
            self._leer_idx(b, 'by0', OY, self._c('TMP0'))
            self._igual_celdas(b, self._c('TMP0'), Y, self._c('PINT'))
            # si no, probar by1[OY]==Y
            self._leer_idx(b, 'by1', OY, self._c('TMP2'))
            self._igual_celdas(b, self._c('TMP2'), Y, self._c('TMP5'))
            def poner_flag():
                self._poner(b, self._c('PINT'), 1)
            self._si(b, self._c('TMP5'), poner_flag)
            def fila_si():
                # FBASE_CUR = fbase[OY]; WY = bwy[OY] si combina
                self._leer_idx(b, 'fbase', OY, self._c('FBASE_CUR'))
                # ¿combinar? by0[OY] != Y y hay_prev != 0
                self._leer_idx(b, 'by0', OY, self._c('TMP0'))
                self._igual_celdas(b, self._c('TMP0'), Y, self._c('BCNT'))
                def rama_directa():
                    self._leer_idx(b, 'visy', OY, self._c('TMP0'))
                    def vis_si():
                        self._bucle_salida_bilin(b, False)
                    self._si(b, self._c('TMP0'), vis_si)
                def rama_no_directa():
                    def hay_prev_si():
                        self._leer_idx(b, 'bwy', OY, self._c('WY'))
                        self._leer_idx(b, 'visy', OY, self._c('TMP0'))
                        def vis_si():
                            self._bucle_salida_bilin(b, True)
                        self._si(b, self._c('TMP0'), vis_si)
                    self._si(b, self._c('FINBYTE'), hay_prev_si)
                    def sin_prev():
                        self._leer_idx(b, 'visy', OY, self._c('TMP0'))
                        def vis_si():
                            self._bucle_salida_bilin(b, False)
                        self._si(b, self._c('TMP0'), vis_si)
                    self._si_cero(b, self._c('FINBYTE'), sin_prev)
                self._si(b, self._c('BCNT'), rama_directa)
                self._si_cero(b, self._c('BCNT'), rama_no_directa)
            self._si(b, self._c('PINT'), fila_si)
            b.add(OY, 1)
        self._bucle(b, self._c('S'), OH, emitir_oy)

        # --- 3) hprev = hcur; hay_prev = 1
        b.clear(self._c('RC'))
        T = self._c('TMP3')
        def copia_h():
            RC = self._c('RC')
            self._mul_const(b, self._c('FBASE_CUR'), RC, 3)
            for c in range(3):
                self._copiar(b, T, self._c('FBASE_CUR'))
                if c:
                    b.add(T, c)
                self._leer_idx(b, 'hcur', T, self._c('RAW2'))
                self._escribir_idx(b, 'hprev', T, self._c('RAW2'))
            b.add(RC, 1)
        self._bucle(b, self._c('RS'), OW, copia_h)
        self._poner(b, self._c('FINBYTE'), 1)
        # --- 4) avanzar fila
        b.add(self._c('Y'), 1)
        b.sub(self._c('YREM'), 1)
        b.clear(self._c('X'))
        self._poner(b, self._c('XREM'), self.spec.W)
        self._poner(b, self._c('FINB'), 1)

    def _bucle_salida_bilin(self, b, combina):
        """Emite una fila de salida (desde hcur o mezcla hprev/hcur)."""
        L = self.L
        b.clear(self._c('RC'))
        T = self._c('TMP3')
        RC = self._c('RC')
        def pixel_s():
            self._leer_idx(b, 'visx', RC, self._c('TMP0'))
            def con_visx():
                self._leer_idx(b, 'col3', RC, self._c('COL3_CUR'))
                self._mul_const(b, self._c('HROW_IDX'), RC, 3)
                for c in range(3):
                    self._copiar(b, T, self._c('HROW_IDX'))
                    if c:
                        b.add(T, c)
                    self._leer_idx(b, 'hcur', T, self._c('RAW2'))
                    if combina:
                        self._copiar(b, T, self._c('HROW_IDX'))
                        if c:
                            b.add(T, c)
                        self._leer_idx(b, 'hprev', T, self._c('RAW0'))
                        self._mezcla_q8(b, self._c('RAW2'),
                                        self._c('RAW0'), self._c('RAW2'),
                                        self._c('WY'))
                    self._copiar(b, self._c('IDX1'),
                                 self._c('FBASE_CUR'))
                    self._sumar(b, self._c('IDX1'),
                                self._c('COL3_CUR'))
                    if c:
                        b.add(self._c('IDX1'), c)
                    self._escribir_idx(b, 'fb', self._c('IDX1'),
                                       self._c('RAW2'))
            self._si(b, self._c('TMP0'), con_visx)
            b.add(RC, 1)
        self._bucle(b, self._c('RS'), L.OW, pixel_s)

    # -- callback -----------------------------------------------------------
    def callback_flate(self):
        """Devuelve ``cb(b, C)`` para ``flate.emitir_flate(consumir=...)``.

        ``C['BYTE']`` trae el byte descomprimido.  El callback usa las celdas
        escalares y matrices del ``LienzoStreamingBF`` y no consume más celdas
        de las reservadas.
        """
        return lambda b, C: self._consumir_byte_bf(b, C['BYTE'])

    def _consumir_byte_bf(self, b, byte_cell):
        spec = self.spec
        if spec.espacio == 'mask':
            self._byte_mask_nearest(b, byte_cell)
        elif spec.bpc == 8:
            self._muestra_a_raw_y_avanza(b, byte_cell)
        elif spec.bpc in (1, 2, 4):
            self._byte_bits_generico(b, byte_cell, spec.bpc, 'sbit')
        else:
            self._byte_16_generico(b, byte_cell)

    # -- carga previa de SMask y máscara esténcil ---------------------------
    def _escribir_smask_alpha(self, b, alpha_cell):
        self._escribir_idx(b, 'smask', self._c('SM_IDX'), alpha_cell)
        b.add(self._c('SM_IDX'), 1)

    def _consumir_byte_smask(self, b, byte_cell):
        """Alimenta un byte crudo del /SMask (gris 1/2/4/8/16 bpc)."""
        sm = self.L.smask_spec
        bpc = sm.bpc
        if bpc == 8:
            self._leer_idx(b, 'slut', byte_cell, self._c('ALPHA'))
            self._escribir_smask_alpha(b, self._c('ALPHA'))
        elif bpc == 16:
            self._es_cero(b, self._c('SM_POS'), self._c('TMP1'))
            def alta():
                self._copiar(b, self._c('MBYTE'), byte_cell)
                self._poner(b, self._c('SM_POS'), 1)
            def baja():
                if self.L._smask_modo16[0] != 2:
                    self._decode16_par_bf(b, self._c('MBYTE'), byte_cell,
                                          self._c('ALPHA'),
                                          self.L._smask_modo16)
                else:
                    self._mul_const(b, self._c('MVAL'),
                                    self._c('MBYTE'), 256)
                    self._sumar(b, self._c('MVAL'), byte_cell)
                    self._leer_idx(b, 'slut', self._c('MVAL'),
                                   self._c('ALPHA'))
                self._escribir_smask_alpha(b, self._c('ALPHA'))
                b.clear(self._c('SM_POS'))
            self._si(b, self._c('TMP1'), alta)
            self._es_cero(b, self._c('TMP1'), self._c('TMP2'))
            self._si(b, self._c('TMP2'), baja)
        else:
            slots = self.L._slots_smask
            self._copiar(b, self._c('MVAL'), byte_cell)
            b.clear(self._c('POS2'))
            b.clear(self._c('FINB'))
            self._poner(b, self._c('KEY'), sm.W)
            def step():
                self._es_cero(b, self._c('FINB'), self._c('TMP0'))
                def cuerpo():
                    self._mul_const(b, self._c('IDX0'),
                                    self._c('MVAL'), slots)
                    self._sumar(b, self._c('IDX0'), self._c('POS2'))
                    self._leer_idx(b, 'ssbit', self._c('IDX0'),
                                   self._c('TMP6'))
                    self._leer_idx(b, 'slut', self._c('TMP6'),
                                   self._c('ALPHA'))
                    self._escribir_smask_alpha(b, self._c('ALPHA'))
                    b.add(self._c('SM_X'), 1)
                    self._igual_celdas(b, self._c('SM_X'),
                                       self._c('KEY'),
                                       self._c('TMP1'))
                    def fin():
                        b.clear(self._c('SM_X'))
                        self._poner(b, self._c('FINB'), 1)
                    self._si(b, self._c('TMP1'), fin)
                self._si(b, self._c('TMP0'), cuerpo)
                b.add(self._c('POS2'), 1)
            self._bucle(b, self._c('SLOTCNT'), slots, step)
            b.clear(self._c('POS2'))

    def _consumir_byte_mascara(self, b, byte_cell):
        """Almacena un byte empaquetado del /Mask esténcil en mask_bits."""
        self._escribir_idx(b, 'mask_bits', self._c('SM_IDX'), byte_cell)
        b.add(self._c('SM_IDX'), 1)

    def emitir_volcado_fb(self, b):
        """Emite el volcado PPM del framebuffer de la cinta (salida='fb')."""
        if self.L.salida != 'fb':
            raise ValueError('salida no es fb')
        L = self.L
        total = 3 * L.FW * L.FH
        cabecera = 'P6\n%d %d\n255\n' % (L.FW, L.FH)
        for ch in cabecera:
            b.clear(L.c('TMP0'))
            b.add(L.c('TMP0'), ord(ch))
            b.at(L.c('TMP0'))
            b.emit('.')
        idx = L.c('RC')
        b.clear(idx)
        def cuerpo():
            self._leer_idx(b, 'fb', idx, L.c('VAL'))
            b.at(L.c('VAL'))
            b.emit('.')
            b.add(idx, 1)
        self._bucle(b, L.c('RS'), total, cuerpo)


def _normalizar_cadena_filtros(filtros):
    """Normaliza ``filtros`` a ``[(nombre_canonico, params_dict), ...]``."""
    if filtros is None:
        return []
    if isinstance(filtros, (str, bytes, bytearray, dict)):
        filtros = [filtros]
    salida = []
    for item in filtros:
        if isinstance(item, (tuple, list)) and len(item) == 2 \
                and isinstance(item[0], (str, bytes, bytearray)):
            nombre, params = item
            params = dict(params or {})
        else:
            nombre, params = item, {}
        if isinstance(nombre, bytes):
            nombre = nombre.decode('latin-1')
        nombre = NOMBRES_FILTRO.get(str(nombre).lstrip('/'), str(nombre).lstrip('/'))
        salida.append((nombre, params))
    return salida


def _max_layout(layout):
    vals = [v for v in layout.values() if isinstance(v, int)
            and not isinstance(v, bool)]
    return max(vals) if vals else 0


NOMBRES_FILTRO_BF = {
    'ASCIIHexDecode': 'asciihex',
    'ASCII85Decode': 'ascii85',
    'RunLengthDecode': 'runlength',
    'LZWDecode': 'lzw',
    'FlateDecode': 'flate',
    'Predictor': 'predictor',
}


def _leer_lineal_bf(b, basebuf, idx, out, corr, tmp):
    """Lee ``basebuf[idx]`` (buffer lineal) en ``out`` con corredor ``corr``.

    ``corr`` debe quedar por encima del buffer (mismo idioma que
    ``filtros._leer_buf``): la lectura usa ``indice._lectura_der`` con salto
    ``K = basebuf - corr - 1``.  Conserva ``idx``.
    """
    K = basebuf - corr - 1
    b.clear(tmp)
    b.clear(corr)
    b.copy(idx, corr, tmp)
    b.add(corr, 1)
    b.at(corr)
    b.emit(indice._lectura_der(K))
    b.clear(out)
    b.copy(corr, out, tmp)
    b.clear(corr)


def _escribir_lineal_bf(b, basebuf, idx, val, corr, tmp):
    """Escribe ``basebuf[idx] = val`` (buffer lineal) con corredor ``corr``."""
    K = basebuf - corr - 1
    b.clear(tmp)
    b.clear(corr)
    b.copy(idx, corr, tmp)
    b.add(corr, 1)
    b.clear(corr + 2)
    b.copy(val, corr + 2, tmp)
    b.at(corr)
    b.emit(indice._escritura_der(K))
    b.clear(corr + 2)


def _recorrer_buffer_bf(b, C, L, alloc, basebuf, len_cell, cap, paso_fn):
    """Recorre ``len_cell`` bytes de un buffer lineal y llama a ``paso_fn(byte)``.

    Conserva el buffer; usa idx/tmp propios en la cola de cinta.  ``len_cell``
    es una celda (no se destruye).
    """
    cnt = L.c('STDIN_CNT')
    C._copiar(b, cnt, len_cell)
    idx = alloc(1)
    byte = alloc(1)
    corr = alloc(int(cap) + 32)
    tmp = alloc(1)
    b.clear(idx)
    def paso():
        _leer_lineal_bf(b, basebuf, idx, byte, corr, tmp)
        paso_fn(byte)
        b.add(idx, 1)
        b.sub(cnt, 1)
    b.while_(cnt, paso)


def _emitir_cadena_buffer_bf(b, C, L, alloc, cadena, *, spec,
                             long_entrada=None, cap=4096, raw_nbytes=None,
                             verificar_adler=False, cap_flate_stage=None):
    """Emite la lectura por stdin + cadena de filtros BF a un buffer lineal.

    Devuelve ``(prev_base, prev_len_cell, layouts)``.  Orden de filtros como
    en PDF (el primero de la lista decodifica los bytes de stdin).  Con
    ``FlateDecode`` primero se usa el buffer de ``flate.emitir_flate`` (lee
    stdin hasta el final del stream zlib); con el resto hace falta
    ``long_entrada`` (bytes codificados) o, sin filtros, ``raw_nbytes``
    (bytes crudos).  Soporta ASCIIHex, ASCII85, RunLength, LZW, DCT (JPEG
    gris 8 bpc vía ``jpeg.emitir_jpeg_bf``), CCITT (vía ``ccitt.emitir_ccitt``)
    y predictores TIFF/PNG tras cualquier etapa.
    """
    import filtros as _filt
    layouts = []
    flate_primero = bool(cadena) and cadena[0][0] == 'FlateDecode'
    if not cadena:
        if raw_nbytes is None:
            raise ValueError('cadena vacía requiere raw_nbytes')
        n = int(raw_nbytes)
        if n <= 0:
            raise ValueError('raw_nbytes debe ser positivo')
        base = alloc(max(n, 1) + 8)
        lun = alloc(4)
        C._poner(b, lun, n)
        idx = alloc(1)
        byte = alloc(1)
        corr = alloc(max(n, 1) + 32)
        tmp = alloc(1)
        b.clear(idx)
        cnt = L.c('STDIN_CNT')
        C._poner(b, cnt, n)
        def leer():
            b.read_into(byte)
            _escribir_lineal_bf(b, base, idx, byte, corr, tmp)
            b.add(idx, 1)
            b.sub(cnt, 1)
        b.while_(cnt, leer)
        layouts.append({'raw': True, 'base': base, 'len': lun, 'n': n})
        return base, lun, layouts
    if cadena[0][0] == 'FlateDecode':
        import flate as _flate
        cap_f = int(max(8, int(cap)))
        lay = _flate.emitir_flate(b, buffer=True, cap=cap_f, consumir=None,
                                  verificar_adler=verificar_adler)
        layouts.append(lay)
        prev_base = lay['BUF_LOW']
        prev_len = lay['TOTAL']
        prev_span = cap_f
    else:
        if long_entrada is None:
            raise ValueError('cadena de filtros sin FlateDecode inicial '
                             'requiere long_entrada (bytes codificados)')
        n = int(long_entrada)
        if n <= 0:
            raise ValueError('long_entrada debe ser positivo')
        base = alloc(n + 16)
        lun = alloc(4)
        C._poner(b, lun, n)
        idx = alloc(1)
        byte = alloc(1)
        corr = alloc(n + 32)
        tmp = alloc(1)
        b.clear(idx)
        cnt = L.c('STDIN_CNT')
        C._poner(b, cnt, n)
        def leer():
            b.read_into(byte)
            _escribir_lineal_bf(b, base, idx, byte, corr, tmp)
            b.add(idx, 1)
            b.sub(cnt, 1)
        b.while_(cnt, leer)
        prev_base = base
        prev_len = lun
        prev_span = n
    for idx_filtro, (nombre_f, params_f) in enumerate(cadena):
        params_f = dict(params_f or {})
        if nombre_f == 'FlateDecode':
            if idx_filtro == 0 and flate_primero:
                pass
            else:
                # Flate posterior: se alimenta del buffer lineal anterior con
                # ``entrada_leer`` (deja de leer en el fin del stream zlib).
                import flate as _flate
                cap_etapa = int(max(int(cap),
                                    int(cap_flate_stage or cap),
                                    prev_span, 8))
                in_idx = alloc(1)
                in_corr = alloc(prev_span + 32)
                in_tmp = alloc(1)
                rem = alloc(4)
                # rem = prev_len (celda) con _copiar del consumidor
                C._copiar(b, rem, prev_len)
                b.clear(in_idx)
                tmp_l = L.c('TMP7')
                def lector(b2, Cfl, out, prev_base=prev_base,
                           in_idx=in_idx, in_corr=in_corr, in_tmp=in_tmp,
                           rem=rem):
                    def lee():
                        _leer_lineal_bf(b2, prev_base, in_idx, out, in_corr,
                                        in_tmp)
                        b2.add(in_idx, 1)
                        b2.sub(rem, 1)
                    def fin():
                        b2.clear(out)
                    b2.if_nonzero(rem, lee, tmp_l)
                    b2.if_zero(rem, fin, tmp_l)
                lay = _flate.emitir_flate(
                    b, buffer=True, cap=cap_etapa, consumir=None,
                    entrada_leer=lector, verificar_adler=verificar_adler)
                layouts.append(lay)
                prev_base = lay['BUF_LOW']
                prev_len = lay['TOTAL']
                prev_span = cap_etapa
        elif nombre_f in ('ASCIIHexDecode', 'ASCII85Decode',
                          'RunLengthDecode', 'LZWDecode'):
            corto = NOMBRES_FILTRO_BF[nombre_f]
            kwargs_tap = {}
            extra = {}
            if nombre_f == 'LZWDecode':
                early = bool(int(params_f.get('EarlyChange', 1) or 0))
                kwargs_tap['early_change'] = early
                extra['early_change'] = early
            cap_etapa = int(max(int(cap), prev_span, 8))
            tap = _filt.tamano_trabajo(corto, cap=cap_etapa, **kwargs_tap)
            dst_base = alloc(cap_etapa + 16)
            out_len = alloc(4)
            work = alloc(tap + 8)
            C._poner(b, out_len, 0)
            if nombre_f == 'ASCIIHexDecode':
                lay = _filt.emitir_asciihex(
                    b, src=prev_base, dst=dst_base, src_len=prev_len,
                    out_len=out_len, work=work, cap=cap_etapa)
            elif nombre_f == 'ASCII85Decode':
                lay = _filt.emitir_ascii85(
                    b, src=prev_base, dst=dst_base, src_len=prev_len,
                    out_len=out_len, work=work, cap=cap_etapa)
            elif nombre_f == 'RunLengthDecode':
                lay = _filt.emitir_runlength(
                    b, src=prev_base, dst=dst_base, src_len=prev_len,
                    out_len=out_len, work=work, cap=cap_etapa)
            else:
                lay = _filt.emitir_lzw(
                    b, src=prev_base, dst=dst_base, src_len=prev_len,
                    out_len=out_len, work=work, cap=cap_etapa, **extra)
            layouts.append(lay)
            prev_base, prev_len, prev_span = dst_base, out_len, cap_etapa
        elif nombre_f == 'DCTDecode':
            import jpeg as _jpeg
            _cs = {'gray': '/DeviceGray', 'rgb': '/DeviceRGB',
                   'cmyk': '/DeviceCMYK'}.get(spec.espacio)
            if _cs is None or spec.bpc != 8:
                raise FiltroNoDisponible(
                    'DCTDecode BF conectado requiere DeviceGray/DeviceRGB/'
                    'DeviceCMYK 8 bpc (%s %d bpc); el modelo Python cubre '
                    'el resto' % (spec.espacio, spec.bpc))
            _ncomp = {'gray': 1, 'rgb': 3, 'cmyk': 4}[spec.espacio]
            _comps = params_f.get('Componentes',
                                  params_f.get('componentes'))
            _escala = int(params_f.get('Escala',
                                       params_f.get('escala', 8)) or 8)
            pd = _jpeg.parametros_dctdecode_pdf(
                ancho=spec.W, alto=spec.H, color_space=_cs,
                decode_parms=params_f, escala=_escala,
                componentes=_comps, salida='muestras')
            bytes_out = spec.W * spec.H * _ncomp
            cap_etapa = int(max(int(cap), prev_span, bytes_out, 8))
            src = prev_base
            dst_base = alloc(cap_etapa + 16)
            out_len = alloc(4)
            disp = _jpeg.disposicion_jpeg(
                work=8, ancho=spec.W, alto=spec.H, escala=_escala,
                ncomp=_ncomp, componentes=_comps, cap=cap_etapa)
            work = alloc(int(disp['TAM_TRABAJO']) + 8)
            C._poner(b, out_len, 0)
            lay = _jpeg.emitir_jpeg_bf(
                b, src=src, src_len=prev_len, dst=dst_base,
                out_len=out_len, work=work, cap=cap_etapa, **pd)
            layouts.append(lay)
            prev_base, prev_len, prev_span = dst_base, out_len, cap_etapa
        elif nombre_f == 'CCITTFaxDecode':
            import ccitt as _cc
            if not (spec.espacio == 'mask' or (spec.espacio == 'gray'
                                               and spec.bpc == 1)):
                raise FiltroNoDisponible(
                    'CCITTFaxDecode BF conectado requiere ImageMask o gris '
                    '1 bpc')
            p = parametros_ccitt(params_f, width=spec.W, height=spec.H)
            columns = int(p.get('columns', spec.W))
            rows = int(p.get('rows', spec.H))
            k = int(p.get('k', -1))
            bytes_out = ((columns + 7) // 8) * rows
            cap_etapa = int(max(int(cap), prev_span, bytes_out, 8))
            src = prev_base
            dst_base = alloc(cap_etapa + 16)
            out_len = alloc(4)
            tam = _cc.tamano_trabajo('ccitt', cap=cap_etapa, k=k,
                                     columns=columns, rows=rows)
            work = alloc(int(tam) + 8)
            C._poner(b, out_len, 0)
            lay = _cc.emitir_ccitt(
                b, src=src, dst=dst_base, src_len=prev_len,
                out_len=out_len, work=work, cap=cap_etapa, k=k,
                columns=columns, rows=rows,
                black_is1=bool(p.get('black_is1', False)),
                encoded_byte_align=bool(p.get('encoded_byte_align', False)),
                end_of_line=bool(p.get('end_of_line', False)),
                end_of_block=bool(p.get('end_of_block', True)),
                presupuesto=None)
            layouts.append(lay)
            prev_base, prev_len, prev_span = dst_base, out_len, cap_etapa
        else:
            raise FiltroNoDisponible(
                'filtro %r no tiene emisor BF directo en la cadena'
                % (nombre_f,))
        # Predictor tras este filtro (o tras Flate)
        pred = int(params_f.get('Predictor', 1) or 1)
        if pred not in (0, 1):
            colors = int(params_f.get('Colors', 1) or 1)
            columns = int(params_f.get('Columns', 1) or 1)
            bits = int(params_f.get('BitsPerComponent', 8) or 8)
            cap_etapa = int(max(int(cap), prev_span, 8))
            tap = _filt.tamano_trabajo('predictor', cap=cap_etapa,
                                       predictor=pred, colors=colors,
                                       columns=columns, bits=bits)
            dst_base = alloc(cap_etapa + 16)
            out_len = alloc(4)
            work = alloc(tap + 8)
            C._poner(b, out_len, 0)
            lay = _filt.emitir_predictor(
                b, predictor=pred, colors=colors, columns=columns,
                bits=bits, src=prev_base, dst=dst_base, src_len=prev_len,
                out_len=out_len, work=work, cap=cap_etapa)
            layouts.append(lay)
            prev_base, prev_len, prev_span = dst_base, out_len, cap_etapa
    return prev_base, prev_len, layouts


def disposicion_bf(spec, *, OW=None, OH=None, DX=0, DY=0, FW=None, FH=None,
                   escala='nearest', flip_x=False, flip_y=False,
                   color_actual=(0, 0, 0), base=64, salida='fb',
                   tablas=True, flate=False, cap=0, max_celdas=TAPE_BF,
                   recorte=None, cap_smask=1 << 20, cap_mascara=1 << 20):
    """Mapa de cinta del consumidor BF para ``spec`` (sin emitir código).

    Devuelve un dict con el layout de ``LienzoStreamingBF`` en ``'L'`` y las
    claves habituales de los demás módulos: ``'corredor'``, ``'escalares'``,
    ``'base'``, ``'tam'``, ``'fin_cinta'``, ``'max_celdas'`` y, si
    ``flate=True``, ``'flate'`` (layout de ``flate.disposicion(cap)``) y
    ``'base_recomendada'``.  Sirve para reservar la cinta y para escribir
    consumidores externos que compartan la disposición sin emitir todo el
    programa.
    """
    if BF is None or indice is None:
        raise RuntimeError('bfasm/indice no disponibles')
    if isinstance(spec, dict):
        spec = SpecImagen.desde_diccionario(spec)
    layout_flate = None
    if flate:
        import flate as _flate
        layout_flate = _flate.disposicion(cap)
    if base is None:
        base = (_max_layout(layout_flate) + 16) if layout_flate else 64
    L = LienzoStreamingBF(spec, OW=OW, OH=OH, DX=DX, DY=DY, FW=FW, FH=FH,
                          escala=escala, flip_x=flip_x, flip_y=flip_y,
                          color_actual=color_actual, base=base,
                          salida=salida, tablas=tablas, max_celdas=max_celdas,
                          recorte=recorte, cap_smask=cap_smask,
                          cap_mascara=cap_mascara)
    res = L.disposicion()
    res['tablas'] = bool(tablas)
    res['flate'] = layout_flate
    if layout_flate is not None:
        res['base_recomendada'] = _max_layout(layout_flate) + 16
    return res


def emitir_programa_bf(spec, *, OW=None, OH=None, DX=0, DY=0, FW=None,
                       FH=None, escala='nearest', flip_x=False, flip_y=False,
                       color_actual=(0, 0, 0), salida='fb',
                       tablas=True, b=None, flate=None, cap=0,
                       verificar_adler=False, max_celdas=TAPE_BF, base=None,
                       filtros=None, long_entrada=None, cap_filtro=4096,
                       cap_flate=None, recorte=None, cap_smask=1 << 20,
                       cap_mascara=1 << 20, smask_filtros=None,
                       smask_long_entrada=None, mascara_filtros=None,
                       mascara_long_entrada=None):
    """Genera un programa BF completo consumidor de una imagen.

    Devuelve ``(b, layout_consumidor, layout_flate_o_None)``.  Modos:

    * ``filtros`` (lista de nombres o pares ``(nombre, params)``): cadena
      real de filtros PDF en orden PDF (el primero decodifica los bytes de
      stdin).  ``FlateDecode`` como único filtro sin máscaras/SMask se conecta
      en streaming al callback; el resto (``ASCIIHexDecode``,
      ``ASCII85Decode``, ``RunLengthDecode``, ``LZWDecode``, ``DCTDecode``
      gris 8 bpc y ``CCITTFaxDecode`` vía ``jpeg.py``/``ccitt.py``, más
      predictores TIFF/PNG) lee ``long_entrada`` bytes por stdin, los decodifica
      en buffers lineales de la cinta y alimenta al consumidor byte a byte.
      ``FlateDecode`` dentro de una cadena debe ser el primer filtro (en BF se
      descomprime en modo buffer con ``cap_flate`` y continúa la cadena).
    * ``flate=True/False``: atajos de compatibilidad (Flate en streaming o
      bytes crudos por stdin).
    * Si no se da ``filtros`` ni ``flate``, se usan los filtros de
      ``spec.filtros`` (y sin filtros se leen ``spec.nbytes`` bytes crudos).

    Máscaras y SMask: si ``spec.smask_spec`` es un ``SpecImagen`` (gris
    1/2/4/8/16 bpc, dimensiones iguales o distintas, con ``/Decode``) y/o
    ``spec.mask_spec`` es un ``SpecImagen`` (esténcil 1 bpc), el programa lee
    por stdin, en este orden: stream del SMask, stream de la máscara esténcil
    y stream de la imagen base.  Cada stream puede venir crudo o con su cadena
    de filtros (``smask_filtros``/``smask_long_entrada`` y
    ``mascara_filtros``/``mascara_long_entrada``; por defecto los del spec).
    El SMask se decodifica a la matriz ``smask`` (Ws*Hs bytes, acotada por
    ``cap_smask``) y la máscara a ``mask_bits`` (acotada por ``cap_mascara``)
    antes de la imagen base; el alfa se aplica por píxel origen (color-key,
    esténcil, SMask, subárea por tablas ``smx/smy/mmx/mmy`` y ``/Matte``).
    ``recorte=(x0,y0,x1,y1)`` es un subrectángulo fuente: la salida se escala
    sobre la rejilla recortada Wc x Hc pero el stream base sigue trayendo las
    filas completas (nearest/box/bilineal).

    Con cadena de filtros sin Flate inicial, ``long_entrada`` es la longitud
    de los bytes codificados por stdin; ``cap_filtro`` acota entrada y salida
    de cada etapa (se amplía automáticamente a ``long_entrada`` y al tamaño
    crudo de la imagen).  Si ``salida='fb'`` añade el volcado PPM del
    framebuffer; con alfa parcial el framebuffer RGB compone sobre lo que
    hubiera (como ``SalidaFramebuffer(canales=3)``).  ``tablas=False`` omite
    la inicialización estática de tablas de geometría y de muestreo de
    máscaras/SMask (el llamador debe cargarlas en la cinta antes de ejecutar).

    Esta es la vía de integración con ``pdfparse.py``/``lector.py``: el
    programa se compila con ``bf2c.py`` y se ejecuta como los de
    ``imagenes.py``/``filtros.py``.
    """
    if BF is None or indice is None:
        raise RuntimeError('bfasm/indice no disponibles')
    if isinstance(spec, dict):
        spec = SpecImagen.desde_diccionario(spec)
    if b is None:
        b = BF()
    if filtros is not None:
        cadena = _normalizar_cadena_filtros(filtros)
    elif flate is not None:
        cadena = [('FlateDecode', {})] if flate else []
    else:
        cadena = _normalizar_cadena_filtros(spec.filtros)
    smask_spec = (spec.smask_spec
                  if isinstance(spec.smask_spec, SpecImagen) else None)
    mascara_spec = (spec.mask_spec
                    if isinstance(spec.mask_spec, SpecImagen) else None)
    tiene_previos = smask_spec is not None or mascara_spec is not None
    if smask_filtros is None and smask_spec is not None:
        cadena_sm = _normalizar_cadena_filtros(smask_spec.filtros)
    else:
        cadena_sm = _normalizar_cadena_filtros(smask_filtros)
    if mascara_filtros is None and mascara_spec is not None:
        cadena_m = _normalizar_cadena_filtros(mascara_spec.filtros)
    else:
        cadena_m = _normalizar_cadena_filtros(mascara_filtros)
    # Clasificación del modo
    solo_flate = (len(cadena) == 1 and cadena[0][0] == 'FlateDecode'
                  and int(cadena[0][1].get('Predictor', 1) or 1) in (0, 1))
    flujo_flate_directo = solo_flate and not tiene_previos
    cadena_buffered = bool(cadena) and not flujo_flate_directo
    permitidos = ('ASCIIHexDecode', 'ASCII85Decode', 'RunLengthDecode',
                  'LZWDecode', 'DCTDecode', 'CCITTFaxDecode')
    if cadena_buffered:
        for idx_f, (nombre_f, params_f) in enumerate(cadena):
            if nombre_f == 'FlateDecode':
                pass
            elif nombre_f not in permitidos:
                raise FiltroNoDisponible(
                    'filtro %r no tiene emisor BF directo en la cadena'
                    % (nombre_f,))
        if cadena[0][0] != 'FlateDecode' and long_entrada is None:
            raise ValueError('emitir_programa_bf: cadena de filtros sin '
                             'FlateDecode inicial requiere long_entrada '
                             '(bytes codificados por stdin)')
        if long_entrada is not None:
            long_entrada = int(long_entrada)
            if long_entrada <= 0:
                raise ValueError('long_entrada debe ser positivo')
            cap_filtro = int(max(int(cap_filtro), long_entrada))
    elif cadena and not cadena_buffered:
        # Solo Flate en streaming: lo maneja la rama de abajo.
        cap_flate = 0
    # Cadenas auxiliares de SMask / máscara
    for nom_c, cad_c, long_c in (('SMask', cadena_sm, smask_long_entrada),
                                 ('máscara', cadena_m,
                                  mascara_long_entrada)):
        if cad_c:
            if cad_c[0][0] != 'FlateDecode' and long_c is None:
                raise ValueError('%s: la cadena de filtros sin FlateDecode '
                                 'inicial requiere long_entrada' % nom_c)
            for idx_f, (nf, _pf) in enumerate(cad_c):
                if nf == 'FlateDecode':
                    if idx_f != 0:
                        raise NotImplementedError(
                            'FlateDecode en SMask/máscara debe ser el primer '
                            'filtro de su cadena en BF')
                elif nf not in permitidos:
                    raise FiltroNoDisponible(
                        'filtro %r sin emisor BF directo en la cadena'
                        % (nf,))
    # Cálculo de la base: por encima de todos los layouts de Flate (los
    # emisores de flate.py usan celdas bajas fijas) y de las tablas del
    # consumidor.
    import flate as _flate
    max_flate = 0
    layout_flate_pre = None
    cap_sm = None
    cap_ms = None
    if smask_spec is not None:
        nsm = int(smask_spec.nbytes)
        cap_sm = max(nsm + 8, int(smask_long_entrada or 0) + 8, 64)
        if cadena_sm and cadena_sm[0][0] == 'FlateDecode':
            lay = _flate.disposicion(cap_sm)
            max_flate = max(max_flate, _max_layout(lay))
    if mascara_spec is not None:
        nm = ((mascara_spec.W + 7) // 8) * mascara_spec.H
        cap_ms = max(nm + 8, int(mascara_long_entrada or 0) + 8, 64)
        if cadena_m and cadena_m[0][0] == 'FlateDecode':
            lay = _flate.disposicion(cap_ms)
            max_flate = max(max_flate, _max_layout(lay))
    cap_flate_base = None
    cap_flate_stage = None
    if flujo_flate_directo:
        layout_flate_pre = _flate.disposicion(int(cap or 0))
        max_flate = max(max_flate, _max_layout(layout_flate_pre))
    elif cadena_buffered and cadena[0][0] == 'FlateDecode':
        if cap_flate is None:
            cap_flate_base = max(spec.nbytes + spec.H + 8, 4096)
        else:
            cap_flate_base = int(cap_flate)
        layout_flate_pre = _flate.disposicion(cap_flate_base)
        max_flate = max(max_flate, _max_layout(layout_flate_pre))
        cap_filtro = int(max(int(cap_filtro), cap_flate_base))
    if cadena_buffered and any(n == 'FlateDecode' for n, _p in cadena[1:]):
        cap_flate_stage = int(max(int(cap_filtro), int(cap_flate_base or 0),
                                  int(spec.nbytes) + spec.H + 8,
                                  int(long_entrada or 0)))
        lay = _flate.disposicion(cap_flate_stage)
        max_flate = max(max_flate, _max_layout(lay))
    if base is None:
        base = max(64, max_flate + 16)
    disp = disposicion_bf(spec, OW=OW, OH=OH, DX=DX, DY=DY, FW=FW, FH=FH,
                          escala=escala, flip_x=flip_x, flip_y=flip_y,
                          color_actual=color_actual, base=base,
                          salida=salida, tablas=tablas, max_celdas=max_celdas,
                          recorte=recorte, cap_smask=cap_smask,
                          cap_mascara=cap_mascara)
    L = disp['L']
    C = ConsumidorBFImagen(spec, L, color_actual=color_actual, tablas=tablas)
    C.emitir_init(b)
    tail = L.fin_cinta + 8

    def alloc(n):
        nonlocal tail
        a = tail
        tail += max(1, int(n))
        return a

    layout_flate = None
    L.smask_layouts = []
    L.mascara_layouts = []
    # --- 1) SMask (gris 1/2/4/8/16 bpc) ------------------------------------
    if smask_spec is not None:
        base_sm, len_sm, lays_sm = _emitir_cadena_buffer_bf(
            b, C, L, alloc, cadena_sm, spec=smask_spec,
            long_entrada=smask_long_entrada, cap=cap_sm,
            raw_nbytes=(None if cadena_sm else int(smask_spec.nbytes)),
            verificar_adler=verificar_adler)
        L.smask_layouts = lays_sm
        for nom in ('SM_IDX', 'SM_X', 'SM_POS', 'POS2', 'FINB'):
            b.clear(L.c(nom))
        _recorrer_buffer_bf(b, C, L, alloc, base_sm, len_sm, cap_sm,
                            lambda byte: C._consumir_byte_smask(b, byte))
    # --- 2) máscara esténcil /Mask ----------------------------------------
    if mascara_spec is not None:
        base_ms, len_ms, lays_ms = _emitir_cadena_buffer_bf(
            b, C, L, alloc, cadena_m, spec=mascara_spec,
            long_entrada=mascara_long_entrada, cap=cap_ms,
            raw_nbytes=(None if cadena_m
                        else ((mascara_spec.W + 7) // 8)
                        * mascara_spec.H),
            verificar_adler=verificar_adler)
        L.mascara_layouts = lays_ms
        b.clear(L.c('SM_IDX'))
        _recorrer_buffer_bf(b, C, L, alloc, base_ms, len_ms, cap_ms,
                            lambda byte: C._consumir_byte_mascara(b, byte))
    # --- 3) imagen base ----------------------------------------------------
    if flujo_flate_directo:
        layout_flate = _flate.emitir_flate(
            b, consumir=C.callback_flate(), buffer=False, cap=cap,
            verificar_adler=verificar_adler)
        max_fl = _max_layout(layout_flate)
        if max_fl >= base:
            raise LimiteMemoria(
                'layout de Flate (%d) se solapa con el consumidor (base %d): '
                'usar base mayor' % (max_fl, base))
    elif not cadena_buffered:
        total = spec.nbytes
        # Celda de byte independiente de las componentes RAW0.. (si
        # compartiera RAW0, la componente 0 se confundiría con el último
        # byte leído en imágenes de 3/4 componentes).
        byte = alloc(1)
        L.tail_fin = byte + 1
        cnt = L.c('STDIN_CNT')
        C._poner(b, cnt, total)
        def paso():
            b.read_into(byte)
            C._consumir_byte_bf(b, byte)
            b.sub(cnt, 1)
        b.while_(cnt, paso)
    else:
        cap_ef = int(max(int(cap_filtro), int(long_entrada or 0),
                         int(cap_flate_base or 0),
                         int(spec.nbytes) + 8))
        prev_base, prev_len, layouts_filtros = _emitir_cadena_buffer_bf(
            b, C, L, alloc, cadena, spec=spec, long_entrada=long_entrada,
            cap=cap_ef, raw_nbytes=None, verificar_adler=verificar_adler,
            cap_flate_stage=cap_flate_stage)
        if cadena and cadena[0][0] == 'FlateDecode' and layouts_filtros:
            layout_flate = layouts_filtros[0]
        _recorrer_buffer_bf(b, C, L, alloc, prev_base, prev_len, cap_ef,
                            lambda byte: C._consumir_byte_bf(b, byte))
        L.filtros_layouts = layouts_filtros
        L.cadena_filtros = list(cadena)
    L.tail_fin = tail
    if salida == 'fb':
        C.emitir_volcado_fb(b)
    return b, L, layout_flate


# ---------------------------------------------------------------------------
# Puente CCITTFaxDecode (ccitt.py) con streams de imagen PDF
# ---------------------------------------------------------------------------

def _normalizar_dic(dic):
    """Convierte un diccionario de PDF (bytes/str, con o sin `/`) a dict."""
    if dic is None:
        return {}
    if hasattr(dic, 'items'):
        items = dic.items()
    else:
        return {}
    out = {}
    for k, v in items:
        if isinstance(k, bytes):
            k = k.decode('latin-1')
        k = str(k)
        if k.startswith('/'):
            k = k[1:]
        out[k] = v
    return out


def parametros_ccitt(dic=None, *, width=None, height=None):
    """Extrae y completa los parámetros CCITT de un `/DecodeParms`.

    Reconoce `/K`, `/Columns`, `/Rows`, `/BlackIs1`, `/EncodedByteAlign`,
    `/EndOfLine`, `/EndOfBlock` y `/DamagedRowsBeforeError`.  Si `dic` es
    una lista (array `/DecodeParms`), se toma el primer diccionario no nulo
    que contenga alguna clave CCITT o, si no, el primero no nulo.  Las
    claves ausentes `/Columns` y `/Rows` se rellenan con `width`/`height`.
    """
    if isinstance(dic, (list, tuple)):
        elegido = None
        for elem in dic:
            d = _normalizar_dic(elem)
            if any(clave in d for clave in ('K', 'Columns', 'Rows',
                                            'BlackIs1', 'EncodedByteAlign',
                                            'EndOfLine', 'EndOfBlock')):
                elegido = d
                break
            if elegido is None and d:
                elegido = d
        dic = elegido
    d = _normalizar_dic(dic)
    p = ccitt.normalizar_parametros(d)
    if 'columns' not in p and width is not None:
        p['columns'] = int(width)
    if 'rows' not in p and height is not None:
        p['rows'] = int(height)
    return p


def decodificar_ccitt_stream(datos, dic=None, *, width=None, height=None,
                             img=None):
    """Decodifica un stream CCITTFaxDecode con los defaults de la imagen."""
    if img is not None:
        width = img.W
        height = img.H
    p = parametros_ccitt(dic, width=width, height=height)
    res = ccitt.decodificar(datos, **p)
    if img is not None:
        if res.filas != img.H:
            raise ValueError('CCITT: filas %d != Height %d'
                             % (res.filas, img.H))
        if len(res.datos) != img.nbytes:
            raise ValueError('CCITT: %d bytes != nbytes de la imagen %d'
                             % (len(res.datos), img.nbytes))
    return res


def datos_ccitt_para_imagen(img, datos, dic=None):
    """Bytes empaquetados 1 bpc MSB-first listos para `imagenes.Imagen`."""
    return decodificar_ccitt_stream(datos, dic, img=img).datos


def emitir_ccitt_imagen(b, L, img, *, src, dst, src_len, out_len, work,
                        cap=4096, dic=None, **overrides):
    """Emite en BF `ccitt.emitir_ccitt` con la geometría de `img`.

    `img` es un `imagenes.Imagen` cuyo espacio es 'mask' (o 'gray' con
    `bpc=1` empaquetado); `L` es su `imagenes.Lienzo`.  `dic` es el
    `/DecodeParms` de la imagen (o `None`); los parámetros explícitos en
    `overrides` tienen prioridad.  Devuelve el layout de
    `ccitt.emitir_ccitt` (incluye `ERR`).
    """
    if img.espacio == 'mask':
        if (img.W + 7) // 8 != img.row_bytes:
            raise ValueError('geometría de máscara inconsistente')
    elif not (img.espacio == 'gray' and img.bpc == 1):
        raise NotImplementedError(
            'emitir_ccitt_imagen espera ImageMask o DeviceGray de 1 bpc')
    if getattr(L, 'img', None) is not None and L.img is not img:
        raise ValueError('el Lienzo no corresponde a la imagen')
    p = parametros_ccitt(dic, width=img.W, height=img.H)
    p.update(overrides)
    params_bf = {
        'k': int(p.get('k', -1)),
        'columns': int(p.get('columns', img.W)),
        'rows': int(p.get('rows', img.H)),
        'black_is1': bool(p.get('black_is1', False)),
        'encoded_byte_align': bool(p.get('encoded_byte_align', False)),
        'end_of_line': bool(p.get('end_of_line', False)),
        'end_of_block': bool(p.get('end_of_block', True)),
        'presupuesto': None,
    }
    return ccitt.emitir_ccitt(
        b, src=src, dst=dst, src_len=src_len, out_len=out_len, work=work,
        cap=cap, **params_bf)


# ---------------------------------------------------------------------------
# Puente JBIG2Decode (jbig2.py / jbig2_bf.py) con streams de imagen PDF
# ---------------------------------------------------------------------------

def parametros_jbig2(dic=None, *, width=None, height=None):
    """Normaliza ``/DecodeParms`` de ``JBIG2Decode`` para el puente BF.

    Acepta un diccionario (claves con o sin ``/``, ``str`` o ``bytes``) o un
    array ``/DecodeParms`` (se toma el primer dict no nulo).  Devuelve
    ``{'globales': bytes|None, 'ancho': width, 'alto': height,
    'decode_parms': dict}``.
    """
    if isinstance(dic, (list, tuple)):
        elegido = None
        for elem in dic:
            d = _normalizar_dic(elem)
            if d:
                elegido = d
                break
        dic = elegido
    d = _normalizar_dic(dic)
    try:
        import jbig2_bf as _jbf
    except Exception:
        _jbf = None
    if _jbf is not None:
        return _jbf.parametros_jbig2decode_pdf(d, width=width, height=height)
    g = d.get('JBIG2Globals')
    g = bytes(g) if isinstance(g, (bytes, bytearray, memoryview)) else None
    return {'globales': g, 'ancho': width, 'alto': height, 'decode_parms': d}


def decodificar_jbig2_stream(datos, dic=None, *, width=None, height=None,
                             img=None):
    """Decodifica un stream JBIG2Decode con los defaults de la imagen.

    Usa el modelo Python de ``jbig2.py`` (camino de análisis); para el
    camino BF real se emite con ``emitir_jbig2_imagen``.
    """
    if img is not None:
        width = img.W
        height = img.H
    p = parametros_jbig2(dic, width=width, height=height)
    mod = None
    try:
        import jbig2 as mod
    except Exception as exc:
        raise FiltroNoDisponible('JBIG2Decode: no se pudo importar jbig2: %s'
                                 % exc)
    g = p.get('globales')
    res = mod.decodificar_jbig2(datos, decode_parms=p.get('decode_parms'),
                                globales=g)
    if img is not None:
        if res.ancho != img.W or res.alto != img.H:
            raise ValueError('JBIG2: %dx%d != imagen %dx%d'
                             % (res.ancho, res.alto, img.W, img.H))
        if len(res.datos) != img.nbytes:
            raise ValueError('JBIG2: %d bytes != nbytes de la imagen %d'
                             % (len(res.datos), img.nbytes))
    return res


def datos_jbig2_para_imagen(img, datos, dic=None):
    """Bytes empaquetados 1 bpc MSB-first listos para ``imagenes.Imagen``."""
    return decodificar_jbig2_stream(datos, dic, img=img).datos


def emitir_jbig2_imagen(b, L, img, *, src, dst, src_len, out_len, work,
                        cap=4096, dic=None, mmr=False, mmr_columns=16,
                        mmr_rows=16, **overrides):
    """Emite en BF ``jbig2_bf.emitir_jbig2_bf`` con la geometría de ``img``.

    ``img`` es un ``imagenes.Imagen`` en espacio ``'mask'`` (o ``'gray'`` con
    ``bpc=1`` empaquetado); ``L`` es su ``imagenes.Lienzo``; ``dic`` es el
    ``/DecodeParms`` de la imagen (o ``None``).  El emisor BF lee las
    cabeceras y PageInfo del stream; si ``img`` declara una geometría se
    comprueba el contrato de máscara (stride coherente) pero el tamaño
    efectivo de la página lo fija el PageInfo del stream (debe caber en
    ``cap``).  ``/JBIG2Globals`` no lo consume el subconjunto BF actual
    (lanza ``NotImplementedError`` si viene no vacío).  Devuelve el layout
    de ``jbig2_bf.emitir_jbig2_bf`` (incluye ``ERR``).
    """
    import jbig2_bf as _jbf
    if img.espacio == 'mask':
        if (img.W + 7) // 8 != img.row_bytes:
            raise ValueError('geometría de máscara inconsistente')
    elif not (img.espacio == 'gray' and img.bpc == 1):
        raise NotImplementedError(
            'emitir_jbig2_imagen espera ImageMask o DeviceGray de 1 bpc')
    if getattr(L, 'img', None) is not None and L.img is not img:
        raise ValueError('el Lienzo no corresponde a la imagen')
    p = parametros_jbig2(dic, width=img.W, height=img.H)
    if p.get('globales'):
        raise NotImplementedError(
            '/JBIG2Globals (diccionarios de símbolos) aún no se decodifica '
            'en el emisor BF de JBIG2; ver PENDIENTE_BF')
    params = dict(overrides)
    params.setdefault('mmr', bool(mmr))
    params.setdefault('mmr_columns', int(mmr_columns))
    params.setdefault('mmr_rows', int(mmr_rows))
    return _jbf.emitir_jbig2_bf(
        b, src=src, dst=dst, src_len=src_len, out_len=out_len, work=work,
        cap=cap, **params)


# ---------------------------------------------------------------------------
# Puente JPXDecode (jpx.py) con streams de imagen PDF y BF real
# ---------------------------------------------------------------------------

def parametros_jpx(dic=None, *, datos=None, width=None, height=None,
                   color_space=None, **kw):
    """Parámetros BF de una imagen JPX; lee solo cabeceras de `datos`.

    Si `datos` es None se construyen con `width`, `height` y las claves de
    `kw` (ncomp, nres, cbw_exp, cbh_exp, mct, salida); si se da el stream
    JP2/J2K se delega en `jpx.parametros_jpx_pdf` (sin decodificar píxeles).
    """
    import jpx as _jpx
    if datos is not None:
        p = _jpx.parametros_jpx_pdf(datos, color_space=color_space, **kw)
    else:
        if width is None or height is None:
            raise ValueError('parametros_jpx requiere datos o width/height')
        p = _jpx.parametros_jpx_pdf(ancho=width, alto=height,
                                    color_space=color_space, **kw)
    return p


def emitir_jpx_imagen(b, L, img, *, src, dst, src_len, out_len, work,
                      cap=4096, datos=None, parametros=None, dic=None,
                      **overrides):
    """Emite en BF `jpx.emitir_jpx_bf` para la imagen PDF `img`.

    `img` es un `imagenes.Imagen` de espacio 'gray' (1 componente) o 'rgb'
    (3 componentes) a 8 bpc con `W`/`H` iguales a las del codestream; `L` es
    su `imagenes.Lienzo`.  `datos` es el stream JP2/J2K completo (para leer
    solo cabeceras con `jpx.parametros_jpx_pdf`, sin decodificar en Python)
    o `parametros` el dict ya calculado.  El BF resultante escribe en `dst`
    las muestras 8 bpc empaquetadas (gris 1 byte/píxel, RGB 3 intercalados)
    y en `out_len` su longitud; `ERR` queda en el layout devuelto.
    """
    import jpx as _jpx
    if parametros is None:
        if datos is None:
            raise ValueError('emitir_jpx_imagen requiere datos o parametros')
        color = {'gray': '/DeviceGray', 'rgb': '/DeviceRGB'}.get(img.espacio)
        parametros = _jpx.parametros_jpx_pdf(datos, color_space=color)
    p = dict(parametros)
    p.update(overrides)
    if p.get('ancho') != img.W or p.get('alto') != img.H:
        raise ValueError('JPX: geometría %sx%s != imagen %dx%d'
                         % (p.get('ancho'), p.get('alto'), img.W, img.H))
    if getattr(L, 'img', None) is not None and L.img is not img:
        raise ValueError('el Lienzo no corresponde a la imagen')
    esperado = 1 if img.espacio == 'gray' else 3 if img.espacio == 'rgb' else None
    if esperado is None:
        raise NotImplementedError('JPX BF espera DeviceGray o DeviceRGB 8 bpc')
    if p.get('ncomp', esperado) != esperado:
        raise ValueError('JPX: ncomp %s no coincide con espacio %s'
                         % (p.get('ncomp'), img.espacio))
    return _jpx.emitir_jpx_bf(
        b, src=src, src_len=src_len, dst=dst, out_len=out_len, work=work,
        cap=cap, **p)
