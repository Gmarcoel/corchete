"""DCTDecode (JPEG) en PDF: modelo Python completo y emisor BF real.

Este modulo implementa el **decodificador de referencia** en Python de un
stream `/Filter /DCTDecode` y un **emisor Brainfuck real** (`emitir_jpeg_bf`,
`emitir_decodificador_bf`, `emitir_dctdecode_bf`) que usa `bfasm.BF` e
`indice.py` para producir un programa de ocho ordenes con celdas de 64 bits.
El modelo Python es la fuente de verdad y el oraculo de colores; el emisor BF
lee cabeceras, construye tablas Huffman, decodifica pasadas y rasteriza en
tiempo de ejecucion sobre la cinta, consumiendo los coeficientes bloque a
bloque (no guarda la imagen entera en coeficientes).

API publica
-----------
  - `decodificar_jpeg(datos, *, escala=8, color_transform=None,
    salida='rgb', limite_pixeles=LIMITE_PIXELES_DEFECTO,
    limite_bloques=None, permitir_truncado=False) -> ImagenJPEG`.
  - `decodificar_dct(datos, *, decode_parms=None, ...)`: entrada PDF; toma
    `/ColorTransform` (con o sin barra) de `/DecodeParms` si no se pasa
    explicito.  Es el punto de entrada para `/Filter /DCTDecode` en
    `pdfparse.py`.
  - `ImagenJPEG`: `ancho`, `alto`, `canales`, `pixeles` (bytes),
    `espacio` ('gray', 'rgb' o 'cmyk'), `escala`, `ancho_fuente`,
    `alto_fuente`, `ncomp`, `transform_color` ('ninguno', 'ycbcr', 'ycck').
  - `escala_para(ancho, alto, ancho_destino, alto_destino)`: elige M en
    (1, 2, 4, 8) para decodificar M/8 sin quedarse corto.
  - `inspeccionar_jpeg(datos)`: lee cabeceras (SOF0/SOF1/SOF2, DQT, DHT,
    DRI, primer SOS) y devuelve geometria, componentes, `progresivo`,
    tablas y parametros del primer scan; sirve para alimentar al emisor BF.
  - `construir_tabla_huffman`, `TablaHuffman`, `tabla_a_celdas_bf`,
    `constantes_idct`, `idct_islow`, `idct_reducida`, `extend`.
  - `disposicion_jpeg(...)`: mapa de celdas BF (`TAM_TRABAJO`, bases,
    `ancho_salida`, `alto_salida`, `bytes_salida`, celda `ERR`).
  - `emitir_jpeg_bf(b, *, src, src_len, dst, out_len, work, cap=4096,
    ancho, alto, escala=8, ncomp=1, componentes=None, hmax=None, vmax=None,
    salida='muestras', color_transform=None, limite_pixeles=...,
    limite_bloques=None, err=None) -> layout`.
  - `parametros_dctdecode_pdf(...)` y `emitir_dctdecode_bf(...)`: puente
    directo desde el diccionario de imagen PDF.

Soporte del modelo Python
-------------------------
  - Marcadores: SOI, SOF0/SOF1/SOF2 (8 bits), DHT (varias tablas por
    segmento, ids 0..3 para DC y AC), DQT (8/16 bits, ids 0..3), DRI, SOS
    (multiples pasadas), RST0..RST7 con reinicio de predictores DC, APP14
    Adobe (`ColorTransform`), APPn/COM ignorados, EOI.  Rellenos FF y
    `FF 00 -> FF` con deteccion limpia de marcadores.
  - Baseline secuencial: pasadas entrelazadas completas (Ns == ncomp) y
    no entrelazadas (Ns == 1, un componente cualquiera) en cualquier orden
    y numero; DC diferencial + `extend`, AC run-length EOB/ZRL/RLE
    (`rs`, `k += r`, bits extra), dequantizacion en orden natural.
  - **SOF2 progresivo completo**: validacion T.81 G.1.2 de Ss/Se/Ah/Al y
    tablas; DC first (interleaved o por componente) y DC refine
    (interleaved o por componente, `coef |= 1<<Al`); AC first por
    componente (EOB runs, ZRL, `val << Al`); AC refine por componente con
    EOBRUN, bits de correccion para coeficientes ya no nulos, colocacion de
    nuevos coeficientes +-1<<Al y bandas espectrales multiples con
    aproximacion sucesiva; al final de todas las pasadas se dequantiza y
    aplica IDCT por bloque.  Verificado contra cjpeg/libjpeg en 4:4:4,
    4:2:2 y 4:2:0 con refinamiento multiple.
  - IDCT: ISLOW/LLM entero 8x8 (constantes 13 bits de `jidctint.c`,
    PASS1_BITS=2, DESCALE con redondeo) y reducida MxM para `escala`
    2/4/1 (DCT-II ortonormal M/8); atajo DC-only exacto.
  - Color: 1, 3 o 4 componentes; RGB crudo (`ColorTransform 0`),
    YCbCr->RGB con tablas enteras de 256 entradas, CMYK crudo, YCCK->CMYK
    invirtiendo el RGB intermedio; submuestreo divisible arbitrario
    (4:4:4, 4:2:2, 4:2:0, 4:1:1, ...) con realce por vecino mas cercano
    (`cx = min(out_w-1, (x*Hi)//Hmax)`, idem filas) y recorte a
    `ceil(W*M/8) x ceil(H*M/8)`.
  - Presupuesto `limite_pixeles`/`limite_bloques` y errores limpios:
    `JpegError` (formato/truncado) y `JpegNoSoportado` (subclase) para
    variantes no implementadas; nunca bucles infinitos ni accesos fuera de
    rango.  `permitir_truncado=True` rellena con ceros un EOF sin EOI.

Limites conocidos del modelo Python (documentados a proposito)
---------------------------------------------------------------
  - SOF3 (lossless), SOF5..SOF7 y SOF9..SOF15 (Huffman diferencial/
    aritmetico, 12 bits...), DAC y precision distinta de 8 bits:
    `JpegNoSoportado`.  2 componentes (`ncomp=2`): `JpegNoSoportado`.
  - **DNL** (marcador para altura 0, 0xFFDC) no se interpreta: un SOF con
    `alto == 0` es error de formato.  `DRI`/`RSTn` si estan cubiertos.
  - Pasadas progresivas interleaved parciales (Ns > 1 y Ns < ncomp) se
    rechazan con `JpegNoSoportado`; las validas de libjpeg (DC interleaved
    completo, DC refine interleaved, AC no interleaved) se aceptan.
  - APP14 solo se lee como primera APP14 Adobe valida; EXIF/APPn no se
    interpretan ni aplican orientacion (en PDF la imagen ya va colocada).
  - Upsampling de croma por vecino mas cercano (no "fancy" triangular de
    libjpeg): diferencias subpixel en bordes de color.
  - IDCT completa entera puede diferir +-1 LSB de otra implementacion;
    la reducida M/8 es aproximacion de filtrado (no bit-exacta).
  - Sin CMM/ICC; el lector PDF debe aplicar `/Decode` y `/ColorSpace`.
  - El modelo Python es didactico (no optimizado para varios MP).

Emisor BF real y contrato (`emitir_jpeg_bf`, `disposicion_jpeg`)
----------------------------------------------------------------
`b` es un `bfasm.BF` plano (arena=None, mapa=None, hueco=False, solo=False).
`src` es un buffer contiguo con el stream JPEG completo y `src_len` la celda
con su longitud; `dst` buffer contiguo de salida y `out_len` celda donde se
escribe su longitud total; `work` zona contigua de al menos
`disposicion_jpeg(...)['TAM_TRABAJO']` celdas inicialmente a cero; `cap`
acota longitud de stream y salida (y reserva corredores).  `ancho`, `alto`,
`escala`, `ncomp`, `componentes=[(Hi,Vi),...]`, `hmax`, `vmax` son la
geometria estatica del SOF: si el stream no coincide el programa deja
`JERR_GEOMETRIA` en `layout['ERR']` y `out_len=0`.  `salida='muestras'`
emite 1 byte/pixel gris, 3 RGB o 4 CMYK; `salida='rgb'` emite siempre 3
bytes/pixel (gris replicado, YCbCr->RGB, CMYK->RGB con `(255-C)*(255-K)+255`
redondeado, YCCK->RGB, o RGB crudo).  `color_transform`: None aplica el
valor por defecto de PDF (3 comps -> YCbCr salvo 0; 4 comps -> YCCK solo
con 1; si no, crudo), 0 sin transformar, 1 fuerza YCbCr/YCCK.  El BF no
parsea APP14 en runtime: el integrador debe pasar `color_transform` segun
`/ColorTransform` de `/DecodeParms` (o inferir con `inspeccionar_jpeg`).
Codigos de `ERR`: `JERR_OK`, `JERR_FORMATO`, `JERR_NO_SOPORTADO`,
`JERR_PRESUPUESTO`, `JERR_GEOMETRIA`, `JERR_TRUNCADO`.

Cobertura del BF emitido (baseline SOF0/SOF1 de 8 bits):
  - Cabeceras runtime SOI, APPn, COM, DQT 8/16 bits, SOF0/SOF1, DHT con
    ids 0..3 para DC y AC (8 tablas construidas en runtime con LUT de 8
    bits + camino lento FIRST/NEXT/VBASE), DRI, SOS, EOI, reinyeccion de
    marcador tras cada pasada, multiples pasadas baseline entrelazadas o
    no entrelazadas (Ns==1 por componente), RSTn y predictores DC por
    componente.
  - Lector de bits MSB-first con desescape FF00 y relleno FF; Huffman
    canonico con lookahead 8 bits; DC diferencial `extend` y AC EOB/ZRL/RLE.
  - Bloques con AC no nulo: coeficientes dequantizados en signo-magnitud
    (`CMAG/CSGN`, 64 celdas reutilizadas por bloque); `escala=8` ejecuta
    ISLOW/LLM 1-D en dos pasadas (columnas/filas, constantes 13 bits,
    aritmetica signo-magnitud con mitades sucesivas O(|x|) para DESCALE);
    `escala=2/4` ejecuta matriz DCT-II reducida separable en punto fijo Q9
    (`TQ/TQS`, 256/512); `escala=1` descarta AC y emite DC/8 por bloque.
    Bloques DC-only siguen su atajo constante exacto sin IDCT.
  - Color y submuestreo en el volcado: `PL0..PL3` por componente con
    realce por vecino mas cercano para factores divisibles (4:4:4, 4:2:2,
    4:2:0...), YCbCr->RGB con LUT enteras de 256 celdas (sesgadas +256),
    CMYK crudo->RGB entero con division exacta por 255 (q0=X>>8 y ajuste),
    YCCK, gris replicado; salida contigua en `dst` con `OUT_IDX`.
  - Tamano del BF: matrices pequenas y planos primero, tablas Huffman
    grandes al final, arrays condicionales (IDCT solo escala>1, LUT de
    color solo ncomp>=3) y emision de un unico cuerpo de IDCT por
    componente/escala; el codigo se reutiliza en bucles (no se desenrolla
    por bloque ni por pixel).

Limites del emisor BF (documentados; errores limpios en runtime):
  - **SOF2 progresivo**: el parser reconoce el marcador C2 y devuelve
    `JERR_NO_SOPORTADO` (estrategia: decodificar en Python o, en BF,
    acumular coeficientes por bloque/componente en arrays y reescribir
    cada pasada DC/AC first/refine antes de una unica IDCT; la arquitectura
    actual consume flujo baseline secuencial y no almacena todos los
    coeficientes de la imagen).  SOF3..SOF15 y DAC: `JERR_NO_SOPORTADO`.
  - Precision != 8 bits: `JERR_NO_SOPORTADO`; DNL (altura 0 o marcador DC)
    no soportado; ncomp=2 no admitido; APP14 no parseado en BF.
  - La IDCT reducida Q9 puede diferir +-1 LSB del modelo Python; la
    ISLOW completa apunta a +-1 LSB; las pasadas interleaved completas deben
    venir en el orden de componentes del SOF.  No hay CMM/ICC.
  - `limite_pixeles`/`limite_bloques` se comprueban al emitir (lanzan
    `JpegError` antes de reservar); en runtime geometria incorrecta da
    `JERR_GEOMETRIA`, stream malformado/truncado `JERR_FORMATO`/
    `JERR_TRUNCADO` y variante no soportada `JERR_NO_SOPORTADO`.

Conexion con `/Filter /DCTDecode` en `pdfparse.py`/`imagenes.py`
--------------------------------------------------------------
Cuando el diccionario de imagen tenga `/Filter /DCTDecode` (filtro
terminal, sin `Predictor`; puede venir en un array que termine en
DCTDecode), el parser conoce `W,H,ColorSpace,BitsPerComponent,Decode,
DecodeParms`.
  1. **Modelo Python / pruebas**: localizar el stream y llamar
     `decodificar_dct(datos, decode_parms=parms)`; el resultado trae
     `ancho`, `alto`, `canales`, `pixeles`, `espacio`.  Para `/DeviceGray`
     usar `salida='muestras'` (1 byte gris); `/DeviceRGB` 3 bytes RGB;
     `/DeviceCMYK` 4 bytes CMYK y aplicar `/Decode` (p.ej. `[1 0 ...]`)
     como en cualquier imagen PDF.  `salida='rgb'` da directamente RGB
     para el framebuffer (gris replicado, YCbCr/CMYK/YCCK convertidos).
  2. **Emisor BF**: inspeccionar cabeceras con `inspeccionar_jpeg(datos)`
     para obtener `componentes=[(Hi,Vi),...]`, `hmax`, `vmax`, DRI; llamar
     `parametros_dctdecode_pdf(ancho=W, alto=H, color_space=ColorSpace,
     decode_parms=DecodeParms, escala=..., salida=..., componentes=...)`
     (elige `escala_para` si se da tamano destino y traduce
     `/ColorTransform`) y emitir con `emitir_dctdecode_bf` o
     `emitir_jpeg_bf`.  En la cinta se reserva un buffer `src` con los
     bytes del stream leidos de la arena, `dst` contiguo para la salida y
     `work` con `TAM_TRABAJO = disposicion_jpeg(...)[...]`; `cap` debe
     cubrir `max(src_len, bytes_salida)`.  Si `ERR==0`, `dst` contiene las
     muestras/RGB en orden de fila (listas para `Lienzo.src`,
     `emitir_pintado`/`emitir_init` de `imagenes.py` o el framebuffer);
     si `ERR!=0`, `out_len=0` y no se pinta.  El color se decide con
     `/ColorTransform` de `/DecodeParms` (el BF no lee APP14; si no hay
     parms, 3 componentes asumen YCbCr y 4 crudo, igual que PDF).

Pruebas: `pruebas/test_jpeg.py` (JPEG sinteticos propios: corpus de 141 B,
DC/AC/ZRL, DC+AC no nulo, reinicios, 4:2:2/4:2:0, escalas reducidas,
ids Huffman 0..3, multiples scans no entrelazados, SOF2 progresivo
DC/AC first+refine con aproximacion sucesiva, color progresivo, errores
limpios) y `pruebas/test_jpeg_bf.py` (smoke ejecutable: emite, compila con
bf2c.py y cc -O0, ejecuta el corpus gris de 141 B y un bloque 8x8 con AC no
nulo comparando con el modelo Python; valida presupuesto, disposicion y
puente DCTDecode).
"""

from dataclasses import dataclass, field
import math

import indice


__all__ = [
    'JpegError', 'JpegNoSoportado', 'TablaHuffman', 'ImagenJPEG',
    'LectorBits', 'decodificar_jpeg', 'decodificar_dct',
    'escala_para', 'idct_islow', 'idct_reducida', 'extend',
    'construir_tabla_huffman', 'tabla_a_celdas_bf', 'constantes_idct',
    'disposicion_bf', 'PLAN_BF', 'ZIGZAG', 'ZIGZAG_A_NATURAL',
    'NATURAL_A_ZIGZAG', 'LIMITE_PIXELES_DEFECTO', 'ESCALAS',
    'inspeccionar_jpeg', 'disposicion_jpeg', 'emitir_jpeg_bf',
    'emitir_decodificador_bf', 'emitir_dctdecode_bf',
    'parametros_dctdecode_pdf', 'JERR_OK', 'JERR_FORMATO',
    'JERR_NO_SOPORTADO', 'JERR_PRESUPUESTO', 'JERR_GEOMETRIA',
    'JERR_TRUNCADO',
]


class JpegError(ValueError):
    """Stream JPEG corrupto, truncado o fuera de contrato (error limpio)."""


class JpegNoSoportado(JpegError):
    """Variante JPEG válida pero no implementada (progresivo, 12 bits...)."""


# Orden zigzag de ITU-T T.81 / Fig. A.6: índice k (0..63) -> índice natural
# row * 8 + col, donde row = frecuencia vertical v y col = horizontal u.
ZIGZAG_A_NATURAL = (
    0, 1, 8, 16, 9, 2, 3, 10,
    17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34,
    27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36,
    29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46,
    53, 60, 61, 54, 47, 55, 62, 63,
)
ZIGZAG = ZIGZAG_A_NATURAL
NATURAL_A_ZIGZAG = [0] * 64
for _k, _n in enumerate(ZIGZAG_A_NATURAL):
    NATURAL_A_ZIGZAG[_n] = _k

ESCALAS = (1, 2, 4, 8)
LIMITE_PIXELES_DEFECTO = 1 << 24          # 16 777 216 px fuente
MAX_BLOQUES_MCU = 10                      # T.81: 10 unidades de datos/MCU
MAX_SCANS = 64


def _clamp8(v):
    if v < 0:
        return 0
    if v > 255:
        return 255
    return v


def _rnd(x):
    """Redondeo entero al más cercano (half away from zero para positivos)."""
    return int(math.floor(x + 0.5))


def extend(v, s):
    """`extend` de JPEG (T.81 F.2.2.1): bits `v` de longitud `s` -> entero."""
    if s == 0:
        return 0
    if v < (1 << (s - 1)):
        v -= (1 << s) - 1
    return v


def decodificar_jpeg(datos, *, escala=8, color_transform=None, salida='rgb',
                     limite_pixeles=LIMITE_PIXELES_DEFECTO,
                     limite_bloques=None, permitir_truncado=False):
    """Decodifica un JPEG SOF0/SOF1 baseline o SOF2 progresivo de 8 bits.

    Parámetros:
      - `datos`: bytes del stream `/Filter /DCTDecode`.
      - `escala`: 8 (IDCT completa), 4, 2 o 1 (IDCT reducida M/8; 1 usa
        DC-only).  La salida mide `ceil(W*M/8) x ceil(H*M/8)`.
      - `color_transform`: None (automático por nº de componentes y APP14),
        0 (sin transformar) o 1 (YCbCr->RGB con 3 componentes; YCCK->CMYK
        con 4).
      - `salida`: 'rgb' (siempre 3 canales RGB) o 'muestras' (1 gris,
        3 RGB o 4 CMYK según el stream).
      - `limite_pixeles` / `limite_bloques`: presupuesto; si la cabecera
        SOF los excede se lanza `JpegError` antes de reservar los planos.
      - `permitir_truncado`: si es True, un EOF sin EOI se rellena con
        ceros en vez de lanzar error (el resultado puede estar corrupto).

    Devuelve `ImagenJPEG`.  Cualquier fallo de formato lanza `JpegError`
    o `JpegNoSoportado` (subclase).
    """
    if escala not in ESCALAS:
        raise ValueError('escala debe ser 1, 2, 4 u 8')
    if salida not in ('rgb', 'muestras'):
        raise ValueError("salida debe ser 'rgb' o 'muestras'")
    if color_transform is not None and color_transform not in (0, 1):
        raise ValueError('color_transform debe ser None, 0 o 1')
    if limite_pixeles is not None and limite_pixeles < 1:
        raise ValueError('limite_pixeles debe ser positivo')
    if limite_bloques is not None and limite_bloques < 1:
        raise ValueError('limite_bloques debe ser positivo')
    if not isinstance(datos, (bytes, bytearray, memoryview)):
        raise TypeError('datos debe ser bytes')
    datos = bytes(datos)
    if len(datos) < 2 or datos[0] != 0xFF or datos[1] != 0xD8:
        raise JpegError('el stream no empieza por SOI (FF D8)')

    M = escala
    cuant = {}
    huff_dc = {}
    huff_ac = {}
    dri = 0
    app14_transform = None
    sof = None
    pos = 2
    marker_actual = None
    scans = 0
    componentes_decodificados = set()

    def leer_cabecera(p):
        """Busca el siguiente marcador FF xx en cabecera; devuelve (pos, m)."""
        L = len(datos)
        while p < L:
            if datos[p] != 0xFF:
                p += 1
                continue
            q = p + 1
            while q < L and datos[q] == 0xFF:
                q += 1
            if q >= L:
                return L, None
            code = datos[q]
            if code == 0x00:
                p = q + 1
                continue
            return q + 1, 0xFF00 | code
        return L, None

    while True:
        if marker_actual is not None:
            marker = marker_actual
            marker_actual = None
            # `pos` ya apunta detrás del código del marcador consumido por
            # LectorBits.siguiente_marcador().
        else:
            pos, marker = leer_cabecera(pos)
        if marker is None:
            if permitir_truncado:
                break
            raise JpegError('fin de stream sin EOI')
        if marker == 0xFFD9:                      # EOI
            break
        if marker == 0xFFD8:                      # SOI duplicado: ignorar
            continue
        if marker == 0xFF01:                      # TEM
            continue
        if 0xFFD0 <= marker <= 0xFFD7:            # RST fuera de scan
            continue
        # Marcadores con longitud de segmento (2 bytes big-endian).
        if pos + 2 > len(datos):
            raise JpegError('segmento truncado tras %04X' % marker)
        seglen = (datos[pos] << 8) | datos[pos + 1]
        if seglen < 2:
            raise JpegError('longitud de segmento inválida en %04X' % marker)
        seg_end = pos + seglen
        if seg_end > len(datos):
            raise JpegError('segmento %04X truncado' % marker)
        seg = datos[pos + 2:seg_end]
        pos = seg_end

        if marker == 0xFFEE:                      # APP14 (Adobe)
            if len(seg) >= 12 and seg[:5] == b'Adobe':
                app14_transform = seg[11]
            continue

        if marker in (0xFFC0, 0xFFC1, 0xFFC2):
            # SOF0 baseline, SOF1 extendido, SOF2 progresivo (8 bits).
            if sof is not None:
                raise JpegError('más de un SOF en el stream')
            progresivo = (marker == 0xFFC2)
            if len(seg) < 6:
                raise JpegError('SOF truncado')
            precision = seg[0]
            alto = (seg[1] << 8) | seg[2]
            ancho = (seg[3] << 8) | seg[4]
            nc = seg[5]
            if precision != 8:
                raise JpegNoSoportado('precisión JPEG %d no soportada' % precision)
            if ancho == 0 or alto == 0:
                raise JpegError('dimensiones JPEG nulas')
            if ancho > 65535 or alto > 65535:
                raise JpegError('dimensiones JPEG fuera de rango')
            if nc < 1 or nc > 4 or nc == 2:
                raise JpegNoSoportado('número de componentes %d no soportado' % nc)
            if len(seg) != 6 + 3 * nc:
                raise JpegError('SOF con longitud incoherente')
            if limite_pixeles is not None and ancho * alto > limite_pixeles:
                raise JpegError(
                    'imagen JPEG %dx%d excede el presupuesto de %d píxeles'
                    % (ancho, alto, limite_pixeles))
            comps = []
            vistos = set()
            for i in range(nc):
                cid = seg[6 + 3 * i]
                hv = seg[7 + 3 * i]
                tq = seg[8 + 3 * i]
                h = hv >> 4
                v = hv & 15
                if h < 1 or v < 1 or h > 4 or v > 4:
                    raise JpegError('factor de muestreo inválido')
                if tq > 3:
                    raise JpegError('identificador de cuantización inválido')
                if cid in vistos:
                    raise JpegError('componente duplicada en SOF')
                vistos.add(cid)
                comps.append(_Componente(cid=cid, h=h, v=v, tq=tq))
            hmax = max(c.h for c in comps)
            vmax = max(c.v for c in comps)
            if any(hmax % c.h or vmax % c.v for c in comps):
                raise JpegNoSoportado('factores de submuestreo no divisibles')
            mcu_bloques = sum(c.h * c.v for c in comps)
            if mcu_bloques > MAX_BLOQUES_MCU:
                raise JpegError('demasiados bloques por MCU (%d)' % mcu_bloques)
            mcu_cols = (ancho + 8 * hmax - 1) // (8 * hmax)
            mcu_rows = (alto + 8 * vmax - 1) // (8 * vmax)
            total_bloques = mcu_cols * mcu_rows * mcu_bloques
            if limite_bloques is not None and total_bloques > limite_bloques:
                raise JpegError(
                    'JPEG con %d bloques excede el presupuesto de %d'
                    % (total_bloques, limite_bloques))
            for c in comps:
                c.comp_w = (ancho * c.h + hmax - 1) // hmax
                c.comp_h = (alto * c.v + vmax - 1) // vmax
                bx_c = (c.comp_w + 7) // 8
                by_c = (c.comp_h + 7) // 8
                c.plane_w = max(mcu_cols * c.h, bx_c) * M
                c.plane_h = max(mcu_rows * c.v, by_c) * M
                c.out_w = max(1, (c.comp_w * M + 7) // 8)
                c.out_h = max(1, (c.comp_h * M + 7) // 8)
                c.plano = bytearray(c.plane_w * c.plane_h)
                if progresivo:
                    # Coeficientes cuantizados por bloque en orden natural;
                    # se rellenan en las pasadas y se transforman al final.
                    c.coefs = [None] * ((c.plane_w // M) * (c.plane_h // M))
            sof = {
                'ancho': ancho, 'alto': alto, 'comps': comps,
                'hmax': hmax, 'vmax': vmax,
                'mcu_cols': mcu_cols, 'mcu_rows': mcu_rows,
                'progresivo': progresivo,
            }
            continue
        if marker in (0xFFC3, 0xFFC5, 0xFFC6, 0xFFC7,
                      0xFFC9, 0xFFCA, 0xFFCB, 0xFFCD, 0xFFCE, 0xFFCF):
            raise JpegNoSoportado('variante JPEG %04X no soportada' % marker)
        if marker == 0xFFCC:
            raise JpegNoSoportado('codificación Huffman aritmética (DAC) no soportada')

        if marker == 0xFFC4:                      # DHT
            i = 0
            L = len(seg)
            while i < L:
                if i + 17 > L:
                    raise JpegError('DHT truncado')
                tc_th = seg[i]
                i += 1
                tc = tc_th >> 4
                th = tc_th & 15
                if tc not in (0, 1) or th > 3:
                    raise JpegError('tabla Huffman inválida (clase/id)')
                cuentas = list(seg[i:i + 16])
                i += 16
                n = sum(cuentas)
                if n < 1 or n > 256 or i + n > L:
                    raise JpegError('DHT con número de símbolos inválido')
                simbolos = list(seg[i:i + n])
                i += n
                tabla = construir_tabla_huffman(cuentas, simbolos,
                                                clase=tc, ident=th)
                if tc == 0:
                    huff_dc[th] = tabla
                else:
                    huff_ac[th] = tabla
            continue

        if marker == 0xFFDB:                      # DQT
            i = 0
            L = len(seg)
            while i < L:
                pq_tq = seg[i]
                i += 1
                pq = pq_tq >> 4
                tq = pq_tq & 15
                if pq not in (0, 1) or tq > 3:
                    raise JpegError('tabla de cuantización inválida')
                need = 128 if pq else 64
                if i + need > L:
                    raise JpegError('DQT truncado')
                q = [0] * 64
                for k in range(64):
                    if pq:
                        val = (seg[i + 2 * k] << 8) | seg[i + 2 * k + 1]
                    else:
                        val = seg[i + k]
                    if val == 0:
                        raise JpegError('valor de cuantización nulo')
                    q[ZIGZAG_A_NATURAL[k]] = val
                i += need
                cuant[tq] = q
            continue

        if marker == 0xFFDD:                      # DRI
            if len(seg) != 2:
                raise JpegError('DRI con longitud inválida')
            dri = (seg[0] << 8) | seg[1]
            continue

        if marker == 0xFFFE:                      # COM
            continue

        if marker == 0xFFDA:                      # SOS
            if sof is None:
                raise JpegError('SOS antes de SOF')
            scans += 1
            if scans > MAX_SCANS:
                raise JpegError('demasiadas pasadas (SOS) en el stream')
            comps = sof['comps']
            if len(seg) < 1:
                raise JpegError('SOS truncado')
            ns = seg[0]
            if ns < 1 or ns > len(comps):
                raise JpegError('número de componentes de scan inválido')
            if len(seg) != 1 + 2 * ns + 3:
                raise JpegError('SOS con longitud incoherente')
            scan = []
            vistos = set()
            for i in range(ns):
                cs = seg[1 + 2 * i]
                tdta = seg[2 + 2 * i]
                td = tdta >> 4
                ta = tdta & 15
                comp = None
                for c in comps:
                    if c.cid == cs:
                        comp = c
                        break
                if comp is None:
                    raise JpegError('componente %d no está en SOF' % cs)
                if cs in vistos:
                    raise JpegError('componente duplicada en SOS')
                vistos.add(cs)
                if comp.tq not in cuant:
                    raise JpegError('tabla de cuantización no definida')
                scan.append((comp, td, ta, cuant[comp.tq]))
            ss = seg[-3]
            se = seg[-2]
            ahal = seg[-1]
            ah, al = ahal >> 4, ahal & 15
            if td > 3 or ta > 3:
                raise JpegError('identificador de tabla Huffman inválido')
            if not sof.get('progresivo'):
                if td not in huff_dc or ta not in huff_ac:
                    raise JpegError('tabla Huffman no definida para scan')
                if ss != 0 or se != 63 or ahal != 0:
                    raise JpegNoSoportado('scan no baseline (Ss/Se/Ah/Al)')
                if ns > 1 and ns != len(comps):
                    raise JpegNoSoportado(
                        'scan interleaved parcial no soportado')
                scan_tab = [(comp, huff_dc[td], huff_ac[ta], q)
                            for comp, td, ta, q in scan]
                lector = LectorBits(datos, pos, permisivo=permitir_truncado)
                _decodificar_scan(
                    lector, scan_tab, sof, dri, M, ns,
                    permitir_truncado=permitir_truncado)
            else:
                _validar_sos_progresivo(scan, huff_dc, huff_ac, ns,
                                        ss, se, ah, al, len(comps))
                lector = LectorBits(datos, pos, permisivo=permitir_truncado)
                _decodificar_scan_progresivo(
                    lector, scan, sof, dri, ns, ss, se, ah, al, M,
                    huff_dc, huff_ac, permitir_truncado=permitir_truncado)
            for comp, _td, _ta, _q in scan:
                componentes_decodificados.add(comp.cid)
            nm, np = lector.siguiente_marcador()
            if nm is None and not permitir_truncado:
                raise JpegError('falta EOI tras el scan')
            marker_actual = nm if nm is not None else 0xFFD9
            pos = np
            continue

        # Otros marcadores con longitud no críticos (APP0..APP15, etc.).
        continue

    if sof is None:
        raise JpegError('JPEG sin SOF')
    comps = sof['comps']
    for c in comps:
        if c.cid not in componentes_decodificados:
            raise JpegError('componente %d sin datos en ningún scan' % c.cid)
    if sof.get('progresivo'):
        _progresivo_a_planos(sof, cuant, M)

    return _componer_salida(
        sof, cuant, M, app14_transform, color_transform, salida, escala)


# ---------------------------------------------------------------------------
# Tablas Huffman, lector de bits y bloques
# ---------------------------------------------------------------------------

class TablaHuffman:
    """Tabla Huffman canónica con lookahead de 8 bits y camino lento.

    Campos (mismo contrato que libjpeg `jdhuff.h` y que `tabla_a_celdas_bf`):
      - `lut_len[256]`, `lut_sym[256]`: lookahead indexado por los 8 bits
        siguientes del flujo; `lut_len[v] == 0` significa código > 8 bits o
        inválido y fuerza el camino lento.
      - `maxcode[17]`, `mincode[17]`, `valoffset[17]`: por longitud 1..16;
        `maxcode[l] == -1` si no hay códigos de esa longitud.
      - `huffval`: símbolos en orden canónico.
    """

    __slots__ = ('lut_len', 'lut_sym', 'maxcode', 'mincode', 'valoffset',
                 'huffval', 'cuentas', 'clase', 'ident')

    def __init__(self, cuentas, simbolos, *, clase=0, ident=0):
        if len(cuentas) != 16:
            raise JpegError('una tabla Huffman necesita 16 cuentas')
        if any((not isinstance(x, int)) or x < 0 for x in cuentas):
            raise JpegError('cuentas Huffman inválidas')
        total = sum(cuentas)
        if total < 1 or total > 256:
            raise JpegError('tabla Huffman con %d símbolos' % total)
        if len(simbolos) < total:
            raise JpegError('DHT con menos símbolos que cuentas')
        self.cuentas = list(cuentas)
        self.huffval = list(simbolos[:total])
        self.clase = clase
        self.ident = ident
        maxcode = [-1] * 17
        mincode = [0] * 17
        valoffset = [0] * 17
        lut_len = [0] * 256
        lut_sym = [0] * 256
        code = 0
        k = 0
        for l in range(1, 17):
            nl = cuentas[l - 1]
            if code + nl > (1 << l):
                raise JpegError('tabla Huffman sobrecargada')
            if nl:
                mincode[l] = code
                maxcode[l] = code + nl - 1
                valoffset[l] = k - code
                for j in range(nl):
                    sym = self.huffval[k + j]
                    if l <= 8:
                        shift = 8 - l
                        base = (code + j) << shift
                        for t in range(1 << shift):
                            idx = base + t
                            if lut_len[idx] != 0:
                                raise JpegError('tabla Huffman solapada')
                            lut_len[idx] = l
                            lut_sym[idx] = sym
                code += nl
                k += nl
            code <<= 1
            if l < 16 and code > (1 << (l + 1)):
                raise JpegError('códigos Huffman fuera de rango')
        self.lut_len = lut_len
        self.lut_sym = lut_sym
        self.maxcode = maxcode
        self.mincode = mincode
        self.valoffset = valoffset


def construir_tabla_huffman(cuentas, simbolos, *, clase=0, ident=0):
    """Crea una `TablaHuffman` validando la tabla canónica."""
    return TablaHuffman(cuentas, simbolos, clase=clase, ident=ident)


def tabla_a_celdas_bf(tabla):
    """Empaqueta una `TablaHuffman` en listas paralelas para un emisor BF.

    Devuelve un dict con `lut_len[256]`, `lut_sym[256]`, `maxcode[18]`,
    `valoffset[18]`, `huffval[n]` y `n_huffval`.  `maxcode[0]` y el índice
    17 se rellenan con -1/0 para que un emisor BF pueda direccionar 0..17
    sin casos especiales; los valores negativos van como enteros Python
    (el emisor decide el complemento a 2 de 64 bits).
    """
    n = len(tabla.huffval)
    maxcode = [-1] + list(tabla.maxcode[1:17]) + [-1]
    valoffset = [0] + list(tabla.valoffset[1:17]) + [0]
    huffval = list(tabla.huffval) + [0] * (256 - n)
    return {
        'lut_len': list(tabla.lut_len),
        'lut_sym': list(tabla.lut_sym),
        'maxcode': maxcode,
        'valoffset': valoffset,
        'huffval': huffval,
        'n_huffval': n,
    }


class LectorBits:
    """Lector de bits MSB-first para un segmento entrópico JPEG.

    Desescapa `FF 00 -> FF`, salta rellenos `FF FF` y, al topar con un
    marcador real (`FF Dn`/`FF D9`/...), lo guarda en `pendiente` y rellena
    con ceros los bits que falten (así un `peek(8)` del último símbolo no
    falla si solo quedan bits de relleno).  Los marcadores de reinicio se
    consumen explícitamente entre MCUs con `consumir_reinicio`.
    """

    __slots__ = ('datos', 'pos', 'buf', 'n', 'pendiente', 'permisivo')

    def __init__(self, datos, pos, *, permisivo=False):
        self.datos = datos
        self.pos = pos
        self.buf = 0
        self.n = 0
        self.pendiente = None
        self.permisivo = permisivo

    def _byte(self):
        p = self.pos
        datos = self.datos
        L = len(datos)
        if p >= L:
            if self.permisivo:
                if self.pendiente is None:
                    self.pendiente = 0xFFD9
                return None
            raise JpegError('fin de datos entrópicos')
        b = datos[p]
        p += 1
        if b == 0xFF:
            while p < L and datos[p] == 0xFF:
                p += 1
            if p >= L:
                if self.permisivo:
                    self.pos = L
                    if self.pendiente is None:
                        self.pendiente = 0xFFD9
                    return None
                raise JpegError('marcador truncado en datos entrópicos')
            m = datos[p]
            p += 1
            if m == 0x00:
                self.pos = p
                return 0xFF
            self.pos = p
            if self.pendiente is None:
                self.pendiente = 0xFF00 | m
            return None
        self.pos = p
        return b

    def _asegurar(self, k):
        while self.n < k:
            if self.pendiente is not None:
                b = 0
            else:
                b = self._byte()
                if b is None:
                    b = 0
            self.buf = (self.buf << 8) | b
            self.n += 8

    def get_bits(self, k):
        """Lee y consume `k` bits (0..16) como entero sin signo."""
        if k <= 0:
            return 0
        if k > 24:
            raise JpegError('lectura de demasiados bits')
        self._asegurar(k)
        v = (self.buf >> (self.n - k)) & ((1 << k) - 1)
        self.n -= k
        if self.n:
            self.buf &= (1 << self.n) - 1
        else:
            self.buf = 0
        return v

    def peek_bits(self, k):
        self._asegurar(k)
        return (self.buf >> (self.n - k)) & ((1 << k) - 1)

    def consumir(self, k):
        if k > self.n:
            self._asegurar(k)
        self.n -= k
        if self.n:
            self.buf &= (1 << self.n) - 1
        else:
            self.buf = 0

    def decodificar_huffman(self, tabla):
        """Un símbolo Huffman: lookahead de 8 bits y camino lento."""
        self._asegurar(8)
        idx = (self.buf >> (self.n - 8)) & 0xFF
        l = tabla.lut_len[idx]
        if l:
            self.n -= l
            if self.n:
                self.buf &= (1 << self.n) - 1
            else:
                self.buf = 0
            return tabla.lut_sym[idx]
        code = 0
        maxcode = tabla.maxcode
        valoffset = tabla.valoffset
        huffval = tabla.huffval
        for l in range(1, 17):
            self._asegurar(1)
            code = (code << 1) | self.get_bits(1)
            mc = maxcode[l]
            if mc >= 0 and code <= mc:
                return huffval[code + valoffset[l]]
        raise JpegError('código Huffman inválido')

    def consumir_reinicio(self, esperado):
        """Alinea a byte y consume el RSTn esperado (`esperado` 0..7)."""
        self.buf = 0
        self.n = 0
        if self.pendiente is not None:
            m = self.pendiente
            self.pendiente = None
        else:
            p = self.pos
            datos = self.datos
            L = len(datos)
            if p >= L or datos[p] != 0xFF:
                raise JpegError('se esperaba marcador RST')
            q = p + 1
            while q < L and datos[q] == 0xFF:
                q += 1
            if q >= L:
                raise JpegError('RST truncado')
            code = datos[q]
            self.pos = q + 1
            m = 0xFF00 | code
        if not (0xFFD0 <= m <= 0xFFD7):
            raise JpegError('se esperaba RST y llegó %04X' % m)
        if (m & 7) != (esperado & 7):
            raise JpegError('RST fuera de secuencia (llegó RST%d, se esperaba RST%d)'
                            % (m & 7, esperado & 7))

    def siguiente_marcador(self):
        """Descarta el buffer y devuelve `(marcador, pos)` del siguiente.

        Devuelve `(None, len)` si se acaba el stream sin marcador.
        """
        self.buf = 0
        self.n = 0
        if self.pendiente is not None:
            m = self.pendiente
            self.pendiente = None
            return m, self.pos
        p = self.pos
        datos = self.datos
        L = len(datos)
        while p < L:
            if datos[p] == 0xFF:
                q = p + 1
                while q < L and datos[q] == 0xFF:
                    q += 1
                if q >= L:
                    break
                code = datos[q]
                if code == 0x00:
                    p = q + 1
                    continue
                self.pos = q + 1
                return 0xFF00 | code, self.pos
            p += 1
        self.pos = L
        return None, L


@dataclass
class _Componente:
    cid: int
    h: int
    v: int
    tq: int
    td: int = -1
    ta: int = -1
    pred: int = 0
    comp_w: int = 0
    comp_h: int = 0
    plane_w: int = 0
    plane_h: int = 0
    out_w: int = 0
    out_h: int = 0
    plano: bytearray = field(default=None, repr=False)
    coefs: list = field(default=None, repr=False)


def _validar_sos_progresivo(scan, huff_dc, huff_ac, ns, ss, se,
                            ah, al, ncomp):
    """Valida un SOS de SOF2 (T.81 G.1.2): tablas y rangos Ss/Se/Ah/Al."""
    if ns < 1 or ns > ncomp:
        raise JpegError('número de componentes de scan inválido')
    if ns > 1:
        if ns != ncomp:
            raise JpegNoSoportado('scan progresivo interleaved parcial')
        if not (ss == 0 and se == 0):
            raise JpegError('scan interleaved progresivo debe ser DC')
        if al > 13 or ah > 13:
            raise JpegError('Al/Ah fuera de rango')
        if ah != 0 and ah != al + 1:
            raise JpegError('sucesión de aproximación inválida (Ah != Al+1)')
        if ah == 0:
            for comp, td, _ta, _q in scan:
                if td not in huff_dc:
                    raise JpegError('tabla Huffman DC no definida')
        return
    if ss > se or se > 63 or ss > 63:
        raise JpegError('rango espectral Ss/Se inválido')
    if al > 13 or ah > 13:
        raise JpegError('Al/Ah fuera de rango')
    if ah != 0 and ah != al + 1:
        raise JpegError('sucesión de aproximación inválida (Ah != Al+1)')
    comp, td, ta, _q = scan[0]
    if ss == 0:
        if se != 0:
            raise JpegError('scan DC con Se != 0')
        if ah == 0 and td not in huff_dc:
            raise JpegError('tabla Huffman DC no definida')
    else:
        if ta not in huff_ac:
            raise JpegError('tabla Huffman AC no definida')
        if ah == 0 and ss == 0:
            raise JpegError('AC con Ss=0 inválido')


def _decodificar_scan_progresivo(lector, scan, sof, dri, ns, ss, se,
                                  ah, al, M, huff_dc, huff_ac, *,
                                  permitir_truncado=False):
    """Decodifica una pasada SOF2 (DC/AC, first/refine) sobre `c.coefs`."""
    comps = sof['comps']
    mcu_cols = sof['mcu_cols']
    mcu_rows = sof['mcu_rows']
    bloques_de = {}
    for c in comps:
        bcols = c.plane_w // M
        brows = c.plane_h // M
        bloques_de[c.cid] = (bcols, brows)
    for comp, _td, _ta, _q in scan:
        comp.pred = 0
    rst_esperado = 0
    eobrun = 0

    def reinicio(m, total):
        nonlocal rst_esperado, eobrun
        if not (dri and m > 0 and m % dri == 0):
            return
        lector.consumir_reinicio(rst_esperado)
        rst_esperado = (rst_esperado + 1) & 7
        for comp, _td, _ta, _q in scan:
            comp.pred = 0
        eobrun = 0

    def comprobar_fin(m, total):
        if (lector.pendiente is not None and m + 1 < total and
                not (dri and (m + 1) % dri == 0 and
                     0xFFD0 <= lector.pendiente <= 0xFFD7)):
            raise JpegError('marcador inesperado antes de terminar el scan')

    if ns > 1:
        # DC first interleaved: todos los componentes, Ss=Se=0, Ah=Al=0.
        # (También se admite DC refine interleaved si el flujo lo trae.)
        total = mcu_cols * mcu_rows
        for m in range(total):
            reinicio(m, total)
            my, mx = divmod(m, mcu_cols)
            for comp, td, ta, q in scan:
                bcols, brows = bloques_de[comp.cid]
                cb = huff_dc[td]
                for v in range(comp.v):
                    by = my * comp.v + v
                    for h in range(comp.h):
                        bx = mx * comp.h + h
                        coefs = comp.coefs
                        bloque = coefs[by * bcols + bx]
                        if bloque is None:
                            bloque = [0] * 64
                            coefs[by * bcols + bx] = bloque
                        if ah == 0:
                            s = lector.decodificar_huffman(cb)
                            if s > 15:
                                raise JpegError('categoría DC inválida')
                            diff = extend(lector.get_bits(s), s)
                            comp.pred += diff
                            bloque[0] = comp.pred << al
                        else:
                            if lector.get_bits(1):
                                bloque[0] |= (1 << al)
            comprobar_fin(m, total)
        return

    comp, td, ta, q = scan[0]
    bcols, brows = bloques_de[comp.cid]
    bloques_x = (comp.comp_w + 7) // 8
    bloques_y = (comp.comp_h + 7) // 8
    total = (mcu_cols * mcu_rows if ah == 0 and ss == 0 and False
             else bloques_x * bloques_y)
    # Nota: un scan DC first no interleaved recorre la rejilla real de
    # bloques del componente (bloques_x * bloques_y), igual que libjpeg.
    coefs = comp.coefs
    p1 = 1 << al

    if ss == 0:
        if ah == 0:
            cb = huff_dc[td]
            for m in range(total):
                reinicio(m, total)
                by, bx = divmod(m, bloques_x)
                bloque = coefs[by * bcols + bx]
                if bloque is None:
                    bloque = [0] * 64
                    coefs[by * bcols + bx] = bloque
                s = lector.decodificar_huffman(cb)
                if s > 15:
                    raise JpegError('categoría DC inválida')
                diff = extend(lector.get_bits(s), s)
                comp.pred += diff
                bloque[0] = comp.pred << al
                comprobar_fin(m, total)
        else:
            for m in range(total):
                reinicio(m, total)
                by, bx = divmod(m, bloques_x)
                bloque = coefs[by * bcols + bx]
                if bloque is None:
                    bloque = [0] * 64
                    coefs[by * bcols + bx] = bloque
                if lector.get_bits(1):
                    bloque[0] |= p1
                comprobar_fin(m, total)
        return

    # AC first/refine (siempre un componente).
    ca = huff_ac[ta]
    zig = ZIGZAG_A_NATURAL
    for m in range(total):
        reinicio(m, total)
        by, bx = divmod(m, bloques_x)
        bloque = coefs[by * bcols + bx]
        if bloque is None:
            bloque = [0] * 64
            coefs[by * bcols + bx] = bloque
        if ah == 0:
            if eobrun > 0:
                eobrun -= 1
            else:
                k = ss
                while k <= se:
                    rs = lector.decodificar_huffman(ca)
                    r = rs >> 4
                    s = rs & 15
                    if s == 0:
                        if r == 15:
                            k += 16
                            if k > se + 1:
                                raise JpegError('ZRL fuera de banda AC')
                            continue
                        eobrun = (1 << r)
                        if r:
                            eobrun += lector.get_bits(r)
                        # EOBRUN cuenta también el bloque actual.
                        eobrun -= 1
                        break
                    k += r
                    if k > se:
                        raise JpegError('coeficiente AC fuera de banda')
                    val = extend(lector.get_bits(s), s)
                    bloque[zig[k]] = val << al
                    k += 1
        else:
            k = ss
            if eobrun == 0:
                while k <= se:
                    rs = lector.decodificar_huffman(ca)
                    r = rs >> 4
                    s = rs & 15
                    if s != 0:
                        if s != 1:
                            raise JpegError('símbolo AC refine inválido')
                        s = p1 if lector.get_bits(1) else -p1
                    elif r != 15:
                        eobrun = (1 << r)
                        if r:
                            eobrun += lector.get_bits(r)
                        break
                    # Avanza sobre r ceros históricos leyendo bits de
                    # corrección de los coeficientes ya no nulos.
                    while k <= se:
                        cidx = zig[k]
                        v = bloque[cidx]
                        if v != 0:
                            if lector.get_bits(1):
                                if (v & p1) == 0:
                                    if v > 0:
                                        bloque[cidx] = v + p1
                                    else:
                                        bloque[cidx] = v - p1
                        else:
                            r -= 1
                            if r < 0:
                                break
                        k += 1
                    if s != 0:
                        if k > se:
                            raise JpegError('coeficiente AC fuera de banda')
                        bloque[zig[k]] = s
                        k += 1
                    else:
                        # ZRL (r=15,s=0): el bucle exterior de libjpeg
                        # avanza k tras el último cero saltado.
                        k += 1
            if eobrun > 0:
                while k <= se:
                    cidx = zig[k]
                    v = bloque[cidx]
                    if v != 0:
                        if lector.get_bits(1):
                            if (v & p1) == 0:
                                if v > 0:
                                    bloque[cidx] = v + p1
                                else:
                                    bloque[cidx] = v - p1
                    k += 1
                eobrun -= 1
        comprobar_fin(m, total)


def _progresivo_a_planos(sof, cuant, M):
    """Aplica dequantización + IDCT a los coeficientes SOF2 y llena planos."""
    for c in sof['comps']:
        q = cuant[c.tq]
        bcols = c.plane_w // M
        brows = c.plane_h // M
        plano = c.plano
        pw = c.plane_w
        for by in range(brows):
            for bx in range(bcols):
                idx = by * bcols + bx
                bloque = c.coefs[idx]
                if bloque is None:
                    bloque = [0] * 64
                dcq = bloque[0] * q[0]
                if M == 1:
                    v = _clamp8(_descale(dcq, 3) + 128)
                    plano[by * pw + bx] = v
                    continue
                # ¿AC no nulo? (todos los bloques se dequantizan si hace falta)
                tiene_ac = False
                nat = [0] * 64
                nat[0] = dcq
                # `bloque` está en orden NATURAL (el zigzag se aplicó al
                # decodificar cada símbolo AC).
                for n in range(1, 64):
                    if bloque[n]:
                        nat[n] = bloque[n] * q[n]
                        tiene_ac = True
                if not tiene_ac:
                    v = _clamp8(_descale(dcq, 3) + 128)
                    for yy in range(M):
                        off = (by * M + yy) * pw + bx * M
                        for xx in range(M):
                            plano[off + xx] = v
                    continue
                pix = idct_islow(nat) if M == 8 else idct_reducida(nat, M)
                for yy in range(M):
                    off = (by * M + yy) * pw + bx * M
                    row = yy * M
                    for xx in range(M):
                        plano[off + xx] = pix[row + xx]


def _decodificar_scan(lector, scan, sof, dri, M, ns,
                      *, permitir_truncado=False):
    """Decodifica una pasada SOS completa rellenando los planos."""
    comps = sof['comps']
    ancho = sof['ancho']
    alto = sof['alto']
    hmax = sof['hmax']
    vmax = sof['vmax']
    mcu_cols = sof['mcu_cols']
    mcu_rows = sof['mcu_rows']

    for comp, _td, _ta, _q in scan:
        comp.pred = 0
        comp.td = -1
        comp.ta = -1

    rst_esperado = 0

    def alinear_reinicio(indice_mcu):
        nonlocal rst_esperado
        lector.consumir_reinicio(rst_esperado)
        rst_esperado = (rst_esperado + 1) & 7
        for comp, _td, _ta, _q in scan:
            comp.pred = 0

    if ns == 1:
        comp, td, ta, q = scan[0]
        comp.td = 0
        comp.ta = 0
        bloques_x = (comp.comp_w + 7) // 8
        bloques_y = (comp.comp_h + 7) // 8
        total_mcus = bloques_x * bloques_y
        for m in range(total_mcus):
            if dri and m > 0 and m % dri == 0:
                alinear_reinicio(m)
            my = m // bloques_x
            mx = m - my * bloques_x
            _decodificar_bloque(lector, comp, td, ta, q, mx, my, M)
            if lector.pendiente is not None and m + 1 < total_mcus:
                hay_rst = (dri and (m + 1) % dri == 0 and
                           0xFFD0 <= lector.pendiente <= 0xFFD7)
                if not hay_rst:
                    raise JpegError('marcador inesperado antes de terminar el scan')
    else:
        tablas_scan = []
        for comp, td, ta, q in scan:
            comp.td = 0
            comp.ta = 0
            tablas_scan.append((comp, td, ta, q))
        total_mcus = mcu_cols * mcu_rows
        for m in range(total_mcus):
            if dri and m > 0 and m % dri == 0:
                alinear_reinicio(m)
            my = m // mcu_cols
            mx = m - my * mcu_cols
            for comp, td, ta, q in tablas_scan:
                for v in range(comp.v):
                    by = my * comp.v + v
                    for h in range(comp.h):
                        bx = mx * comp.h + h
                        _decodificar_bloque(lector, comp, td, ta, q,
                                            bx, by, M)
            if lector.pendiente is not None and m + 1 < total_mcus:
                hay_rst = (dri and (m + 1) % dri == 0 and
                           0xFFD0 <= lector.pendiente <= 0xFFD7)
                if not hay_rst:
                    raise JpegError('marcador inesperado antes de terminar el scan')


# ---------------------------------------------------------------------------
# IDCT: ISLOW/LLM entero 8x8 (libjpeg jidctint) y reducida M/8
# ---------------------------------------------------------------------------

# Constantes ISLOW de 13 bits (libjpeg jidctint.c).
_FIX_0_298631336 = 2446
_FIX_0_390180644 = 3196
_FIX_0_541196100 = 4433
_FIX_0_765366865 = 6270
_FIX_0_899976223 = 7373
_FIX_1_175875602 = 9633
_FIX_1_501321110 = 12299
_FIX_1_847759065 = 15137
_FIX_1_961570560 = 16069
_FIX_2_053119869 = 16819
_FIX_2_562915447 = 20995
_FIX_3_072711026 = 25172
_CONST_BITS = 13
_PASS1_BITS = 2


def constantes_idct():
    """Constantes ISLOW de 13 bits y desplazamientos, para el emisor BF."""
    return {
        'CONST_BITS': _CONST_BITS,
        'PASS1_BITS': _PASS1_BITS,
        'SHIFT_PASS1': _CONST_BITS - _PASS1_BITS,          # 11
        'SHIFT_PASS2': _CONST_BITS + _PASS1_BITS + 3,      # 18
        'FIX_0_298631336': _FIX_0_298631336,
        'FIX_0_390180644': _FIX_0_390180644,
        'FIX_0_541196100': _FIX_0_541196100,
        'FIX_0_765366865': _FIX_0_765366865,
        'FIX_0_899976223': _FIX_0_899976223,
        'FIX_1_175875602': _FIX_1_175875602,
        'FIX_1_501321110': _FIX_1_501321110,
        'FIX_1_847759065': _FIX_1_847759065,
        'FIX_1_961570560': _FIX_1_961570560,
        'FIX_2_053119869': _FIX_2_053119869,
        'FIX_2_562915447': _FIX_2_562915447,
        'FIX_3_072711026': _FIX_3_072711026,
    }


def _descale(x, n):
    """DESCALE de libjpeg: redondeo al más cercano con desplazamiento aritmético."""
    return (x + (1 << (n - 1))) >> n


def _idct_1d(s):
    """1-D IDCT ISLOW (LLM) sin desplazar; devuelve 8 salidas sin escala.

    Es la mariposa de `jidctint.c` con constantes de 13 bits; la entrada
    puede ser una columna (frecuencias verticales) o una fila (horizontales)
    y la salida queda en el mismo orden espacial 0..7.
    """
    s0, s1, s2, s3, s4, s5, s6, s7 = s
    # Parte par.
    z2 = s2
    z3 = s6
    z1 = (z2 + z3) * _FIX_0_541196100
    tmp2 = z1 + z3 * (-_FIX_1_847759065)
    tmp3 = z1 + z2 * _FIX_0_765366865
    z2 = s0
    z3 = s4
    tmp0 = (z2 + z3) << _CONST_BITS
    tmp1 = (z2 - z3) << _CONST_BITS
    tmp10 = tmp0 + tmp3
    tmp13 = tmp0 - tmp3
    tmp11 = tmp1 + tmp2
    tmp12 = tmp1 - tmp2
    # Parte impar.
    t0 = s7
    t1 = s5
    t2 = s3
    t3 = s1
    z1 = t0 + t3
    z2 = t1 + t2
    z3 = t0 + t2
    z4 = t1 + t3
    z5 = (z3 + z4) * _FIX_1_175875602
    t0 *= _FIX_0_298631336
    t1 *= _FIX_2_053119869
    t2 *= _FIX_3_072711026
    t3 *= _FIX_1_501321110
    z1 *= -_FIX_0_899976223
    z2 *= -_FIX_2_562915447
    z3 *= -_FIX_1_961570560
    z4 *= -_FIX_0_390180644
    z3 += z5
    z4 += z5
    t0 += z1 + z3
    t1 += z2 + z4
    t2 += z2 + z3
    t3 += z1 + z4
    return (
        tmp10 + t3,
        tmp11 + t2,
        tmp12 + t1,
        tmp13 + t0,
        tmp13 - t0,
        tmp12 - t1,
        tmp11 - t2,
        tmp10 - t3,
    )


def idct_islow(coef):
    """IDCT 8x8 ISLOW/LLM entera sobre coeficientes NATURALES dequantizados.

    `coef` es una lista de 64 enteros con índice `v*8 + u` (frecuencia
    vertical v, horizontal u).  Devuelve una lista de 64 muestras 0..255 ya
    con nivel +128 y recorte, en orden fila `y*8 + x`.  Los bloques con AC
    cero los atajo el llamador; aquí se aplica el mismo algoritmo general
    de dos pasadas (columnas y filas) de `jidctint.c`.
    """
    val = [0] * 64
    for i in range(8):
        col = [coef[j * 8 + i] for j in range(8)]
        if not (col[1] or col[2] or col[3] or col[4] or
                col[5] or col[6] or col[7]):
            dcval = col[0] << _PASS1_BITS
            for j in range(8):
                val[j * 8 + i] = dcval
        else:
            o = _idct_1d(col)
            for j in range(8):
                val[j * 8 + i] = _descale(o[j], _CONST_BITS - _PASS1_BITS)
    out = [0] * 64
    for y in range(8):
        row = val[y * 8:y * 8 + 8]
        if not (row[1] or row[2] or row[3] or row[4] or
                row[5] or row[6] or row[7]):
            # Equivale a DESCALE(row[0]<<CONST_BITS, 18) + 128.
            v = _clamp8(((row[0] + 16) >> 5) + 128)
            for x in range(8):
                out[y * 8 + x] = v
        else:
            o = _idct_1d(row)
            for x in range(8):
                out[y * 8 + x] = _clamp8(
                    _descale(o[x], _CONST_BITS + _PASS1_BITS + 3) + 128)
    return out


# Bases ortonormales DCT-II de M puntos para la IDCT reducida M/8.
def _base_reducida(m):
    """Matriz MxM `T[y][v] = alpha(v) cos((2y+1)v*pi/(2M))`, ortonormal."""
    T = []
    for y in range(m):
        fila = []
        for v in range(m):
            alpha = math.sqrt(1.0 / m) if v == 0 else math.sqrt(2.0 / m)
            fila.append(alpha * math.cos((2 * y + 1) * v * math.pi /
                                         (2 * m)))
        T.append(fila)
    return T


_BASES_REDUCIDAS = {m: _base_reducida(m) for m in (2, 4)}


def idct_reducida(coef, m):
    """IDCT reducida MxM (`m` en 1, 2, 4) sobre coeficientes NATURALES.

    Usa solo los coeficientes naturales `u, v < m` con la DCT-II ortonormal
    de m puntos y factor m/8: es la evaluación de la IDCT completa en los
    centros de subbloque con las frecuencias altas descartadas (para m=1,
    `DC/8`).  Devuelve una lista `m*m` de muestras 0..255 con +128 y
    recorte, en orden `y*m + x`.  Es la aproximación que usa la decodificación
    escalada de Chrome/Firefox (libjpeg `jidctred`), no bit-exacta frente a
    IDCT completa + box (+-1 LSB).
    """
    if m == 1:
        v = _clamp8(_descale(coef[0], 3) + 128)
        return [v]
    if m not in (2, 4):
        raise ValueError('escala reducida debe ser 1, 2 o 4')
    T = _BASES_REDUCIDAS[m]
    escala = m / 8.0
    # tmp[y][u] = sum_v T[y][v] * F[v*8+u]
    tmp = [[0.0] * m for _ in range(m)]
    for y in range(m):
        Ty = T[y]
        for u in range(m):
            acc = 0.0
            for v in range(m):
                acc += Ty[v] * coef[v * 8 + u]
            tmp[y][u] = acc
    out = [0] * (m * m)
    for y in range(m):
        for x in range(m):
            acc = 0.0
            Tx = T[x]
            ty = tmp[y]
            for u in range(m):
                acc += ty[u] * Tx[u]
            val = acc * escala
            out[y * m + x] = _clamp8(_rnd(val) + 128)
    return out


def _decodificar_bloque(lector, comp, tabla_dc, tabla_ac, q,
                        bx, by, M):
    """Decodifica un bloque 8x8 y lo escribe en el plano de `comp`.

    `bx, by` son coordenadas de bloque en la rejilla de `comp`; la salida
    se escribe en `(bx*M, by*M)` del plano con muestras MxM (M=escala).
    """
    s = lector.decodificar_huffman(tabla_dc)
    if s > 11:
        raise JpegError('categoría DC %d inválida en baseline' % s)
    diff = extend(lector.get_bits(s), s)
    comp.pred += diff
    dc = comp.pred * q[0]

    # Recorrido AC: si M == 1 no hace falta ni almacenar coeficientes.
    if M == 1:
        k = 1
        while k < 64:
            rs = lector.decodificar_huffman(tabla_ac)
            r = rs >> 4
            s2 = rs & 15
            if s2 == 0:
                if r == 0:
                    break
                if r == 15:
                    k += 16
                    if k > 64:
                        raise JpegError('ZRL fuera de bloque AC')
                    continue
                raise JpegError('símbolo AC inválido %02X' % rs)
            k += r
            if k >= 64:
                raise JpegError('coeficiente AC fuera de bloque')
            lector.get_bits(s2)
            k += 1
        v = _clamp8(_descale(dc, 3) + 128)
        plano = comp.plano
        pw = comp.plane_w
        idx = (by * M) * pw + bx * M
        plano[idx] = v
        return

    # M en (2, 4, 8): almacenar coeficientes naturales dequantizados.
    bloque = [0] * 64
    bloque[0] = dc
    k = 1
    tiene_ac = False
    while k < 64:
        rs = lector.decodificar_huffman(tabla_ac)
        r = rs >> 4
        s2 = rs & 15
        if s2 == 0:
            if r == 0:
                break
            if r == 15:
                k += 16
                if k > 64:
                    raise JpegError('ZRL fuera de bloque AC')
                continue
            raise JpegError('símbolo AC inválido %02X' % rs)
        k += r
        if k >= 64:
            raise JpegError('coeficiente AC fuera de bloque')
        val = extend(lector.get_bits(s2), s2)
        nat = ZIGZAG_A_NATURAL[k]
        bloque[nat] = val * q[nat]
        tiene_ac = True
        k += 1
    plano = comp.plano
    pw = comp.plane_w
    base_x = bx * M
    base_y = by * M
    if not tiene_ac:
        # Atajo DC-only exacto: bloque constante DC/8 (+128).
        v = _clamp8(_descale(dc, 3) + 128)
        for yy in range(M):
            off = (base_y + yy) * pw + base_x
            for xx in range(M):
                plano[off + xx] = v
        return
    if M == 8:
        pix = idct_islow(bloque)
    else:
        pix = idct_reducida(bloque, M)
    for yy in range(M):
        off = (base_y + yy) * pw + base_x
        row = yy * M
        for xx in range(M):
            plano[off + xx] = pix[row + xx]


# ---------------------------------------------------------------------------
# Color, submuestreo y salida
# ---------------------------------------------------------------------------

# Tablas YCbCr->RGB (una por término; 256 entradas).  Se construyen una vez.
_TAB_R_CR = [int(round(1.402 * (i - 128))) for i in range(256)]
_TAB_G_CB = [int(round(-0.344136 * (i - 128))) for i in range(256)]
_TAB_G_CR = [int(round(-0.714136 * (i - 128))) for i in range(256)]
_TAB_B_CB = [int(round(1.772 * (i - 128))) for i in range(256)]


@dataclass
class ImagenJPEG:
    """Resultado de `decodificar_jpeg`: bytes de píxeles y metadatos."""

    ancho: int
    alto: int
    canales: int
    pixeles: bytes
    espacio: str
    escala: int = 8
    ancho_fuente: int = 0
    alto_fuente: int = 0
    ncomp: int = 1
    transform_color: str = 'ninguno'


def _componer_salida(sof, cuant, M, app14_transform, color_transform,
                     salida, escala):
    """Recorta planos, aplica submuestreo/color y empaqueta la salida."""
    W = sof['ancho']
    H = sof['alto']
    comps = sof['comps']
    hmax = sof['hmax']
    vmax = sof['vmax']
    nc = len(comps)
    Wout = (W * M + 7) // 8
    Hout = (H * M + 7) // 8

    # Decidir transformación de color.
    if nc == 1:
        transform = 'ninguno'
    elif nc == 3:
        if color_transform == 0:
            transform = 'ninguno'
        elif color_transform == 1:
            transform = 'ycbcr'
        else:
            transform = 'ninguno' if app14_transform == 0 else 'ycbcr'
    else:  # nc == 4
        if color_transform == 0:
            transform = 'ninguno'
        elif color_transform == 1:
            transform = 'ycck'
        else:
            transform = 'ycck' if app14_transform == 2 else 'ninguno'

    # Precomputar mapeo de cada componente por columna/fila para no repetir
    # divisiones en el bucle interior.
    mapas = []
    for c in comps:
        cx = [min(c.out_w - 1, (x * c.h) // hmax) for x in range(Wout)]
        cy = [min(c.out_h - 1, (y * c.v) // vmax) for y in range(Hout)]
        mapas.append((c, cx, cy))

    ncan = 3 if salida == 'rgb' else (1 if nc == 1 else nc)
    if salida == 'muestras' and nc == 1:
        espacio = 'gray'
    elif salida == 'muestras' and nc == 4:
        espacio = 'cmyk'
    else:
        espacio = 'rgb'
    out = bytearray(Wout * Hout * ncan)
    oidx = 0

    if nc == 1:
        c0, cx0, cy0 = mapas[0]
        p0 = c0.plano
        pw0 = c0.plane_w
        if salida == 'muestras':
            for y in range(Hout):
                base = cy0[y] * pw0
                for x in range(Wout):
                    out[oidx] = p0[base + cx0[x]]
                    oidx += 1
        else:
            for y in range(Hout):
                base = cy0[y] * pw0
                for x in range(Wout):
                    v = p0[base + cx0[x]]
                    out[oidx] = v
                    out[oidx + 1] = v
                    out[oidx + 2] = v
                    oidx += 3
    elif nc == 3:
        (c0, cx0, cy0), (c1, cx1, cy1), (c2, cx2, cy2) = mapas
        p0, p1, p2 = c0.plano, c1.plano, c2.plano
        pw0, pw1, pw2 = c0.plane_w, c1.plane_w, c2.plane_w
        ycbcr = transform == 'ycbcr'
        for y in range(Hout):
            b0 = cy0[y] * pw0
            b1 = cy1[y] * pw1
            b2 = cy2[y] * pw2
            for x in range(Wout):
                a = p0[b0 + cx0[x]]
                b = p1[b1 + cx1[x]]
                c = p2[b2 + cx2[x]]
                if ycbcr:
                    r = _clamp8(a + _TAB_R_CR[c])
                    g = _clamp8(a + _TAB_G_CB[b] + _TAB_G_CR[c])
                    bl = _clamp8(a + _TAB_B_CB[b])
                    out[oidx] = r
                    out[oidx + 1] = g
                    out[oidx + 2] = bl
                else:
                    out[oidx] = a
                    out[oidx + 1] = b
                    out[oidx + 2] = c
                oidx += 3
    else:  # nc == 4
        (c0, cx0, cy0), (c1, cx1, cy1), (c2, cx2, cy2), (c3, cx3, cy3) = mapas
        p0, p1, p2, p3 = c0.plano, c1.plano, c2.plano, c3.plano
        pw0, pw1, pw2, pw3 = (c0.plane_w, c1.plane_w, c2.plane_w,
                              c3.plane_w)
        ycck = transform == 'ycck'
        if salida == 'muestras':
            for y in range(Hout):
                b0 = cy0[y] * pw0
                b1 = cy1[y] * pw1
                b2 = cy2[y] * pw2
                b3 = cy3[y] * pw3
                for x in range(Wout):
                    a = p0[b0 + cx0[x]]
                    b = p1[b1 + cx1[x]]
                    c = p2[b2 + cx2[x]]
                    k = p3[b3 + cx3[x]]
                    if ycck:
                        r = _clamp8(a + _TAB_R_CR[c])
                        g = _clamp8(a + _TAB_G_CB[b] + _TAB_G_CR[c])
                        bl = _clamp8(a + _TAB_B_CB[b])
                        out[oidx] = 255 - r
                        out[oidx + 1] = 255 - g
                        out[oidx + 2] = 255 - bl
                        out[oidx + 3] = k
                    else:
                        out[oidx] = a
                        out[oidx + 1] = b
                        out[oidx + 2] = c
                        out[oidx + 3] = k
                    oidx += 4
        else:
            for y in range(Hout):
                b0 = cy0[y] * pw0
                b1 = cy1[y] * pw1
                b2 = cy2[y] * pw2
                b3 = cy3[y] * pw3
                for x in range(Wout):
                    a = p0[b0 + cx0[x]]
                    b = p1[b1 + cx1[x]]
                    c = p2[b2 + cx2[x]]
                    k = p3[b3 + cx3[x]]
                    if ycck:
                        r = _clamp8(a + _TAB_R_CR[c])
                        g = _clamp8(a + _TAB_G_CB[b] + _TAB_G_CR[c])
                        bl = _clamp8(a + _TAB_B_CB[b])
                    else:
                        # CMYK crudo -> RGB con la fórmula de imagenes.py.
                        r = ((255 - a) * (255 - k) + 127) // 255
                        g = ((255 - b) * (255 - k) + 127) // 255
                        bl = ((255 - c) * (255 - k) + 127) // 255
                    out[oidx] = r
                    out[oidx + 1] = g
                    out[oidx + 2] = bl
                    oidx += 3

    return ImagenJPEG(
        ancho=Wout, alto=Hout, canales=ncan, pixeles=bytes(out),
        espacio=espacio, escala=escala, ancho_fuente=W, alto_fuente=H,
        ncomp=nc, transform_color=transform)


def _color_transform_de_parms(decode_parms):
    """Extrae `/ColorTransform` (0/1) de un `/DecodeParms` de PDF o None."""
    if decode_parms is None:
        return None
    if isinstance(decode_parms, dict):
        for clave, v in decode_parms.items():
            if isinstance(clave, bytes):
                clave = clave.decode('latin-1')
            if clave in ('/ColorTransform', 'ColorTransform'):
                if isinstance(v, bool):
                    return int(v)
                if isinstance(v, int):
                    return v
                try:
                    return int(v)
                except (TypeError, ValueError):
                    raise ValueError('ColorTransform no entero')
        return None
    if isinstance(decode_parms, (list, tuple)):
        for d in decode_parms:
            v = _color_transform_de_parms(d)
            if v is not None:
                return v
        return None
    if isinstance(decode_parms, int):
        return decode_parms
    return None


def decodificar_dct(datos, *, decode_parms=None, escala=8,
                    color_transform=None, salida='rgb',
                    limite_pixeles=LIMITE_PIXELES_DEFECTO,
                    limite_bloques=None, permitir_truncado=False):
    """Entrada PDF `/DCTDecode`: igual que `decodificar_jpeg` pero toma
    `/ColorTransform` de `decode_parms` si no se pasa explícitamente.
    """
    if color_transform is None:
        color_transform = _color_transform_de_parms(decode_parms)
    return decodificar_jpeg(
        datos, escala=escala, color_transform=color_transform,
        salida=salida, limite_pixeles=limite_pixeles,
        limite_bloques=limite_bloques, permitir_truncado=permitir_truncado)


def escala_para(ancho, alto, ancho_destino, alto_destino):
    """Elige M in (1, 2, 4, 8) para decodificar a M/8 sin quedarse corto.

    Devuelve la menor escala cuyo tamaño decodificado
    `(ceil(W*M/8), ceil(H*M/8))` cubre `ancho_destino x alto_destino`; si
    el destino es mayor que la fuente, devuelve 8.  Con `escala_para` y
    `decodificar_jpeg(escala=M)` se evita la IDCT completa en miniaturas
    muy reducidas (M=1 es DC-only puro).
    """
    if ancho_destino < 1 or alto_destino < 1:
        raise ValueError('destino debe ser positivo')
    for M in (1, 2, 4, 8):
        if ((ancho * M + 7) // 8 >= ancho_destino and
                (alto * M + 7) // 8 >= alto_destino):
            return M
    return 8


# ---------------------------------------------------------------------------
# Plan BF reutilizable (mapa de celdas y estimaciones para el integrador)
# ---------------------------------------------------------------------------

def disposicion_bf(ancho, alto, *, escala=8, ncomp=3, hmax=1, vmax=1):
    """Estima el mapa de celdas BF para un JPEG `ancho x alto` y escala M/8.

    No emite código: devuelve un dict con las regiones lógicas y sus
    tamaños en celdas de 64 bits (`celdas`), el total de la zona de imagen
    y el presupuesto de tablas/escalares descrito en `PLAN_BF`.  Sirve
    para que el emisor BF reserve `work` y para comprobar que cabe en la
    cinta (las tablas se inicializan en tiempo de emisión con
    `tabla_a_celdas_bf` y `constantes_idct`).
    """
    if escala not in ESCALAS:
        raise ValueError('escala debe ser 1, 2, 4 u 8')
    mcu_cols = (ancho + 8 * hmax - 1) // (8 * hmax)
    mcu_rows = (alto + 8 * vmax - 1) // (8 * vmax)
    Wout = (ancho * escala + 7) // 8
    Hout = (alto * escala + 7) // 8
    # Planos de componente: cota holgada con los factores máximos.
    plano_ancho_max = mcu_cols * hmax * escala
    plano_alto_max = mcu_rows * vmax * escala
    celdas_planos = ncomp * plano_ancho_max * plano_alto_max
    # Tablas Huffman: por cada clase/id (como mucho 2 DC + 2 AC usadas en
    # la práctica, pero reservamos 4): lut_len(256)+lut_sym(256)+
    # maxcode(18)+valoffset(18)+huffval(256) = 804 celdas.
    celdas_huffman = 4 * (256 + 256 + 18 + 18 + 256)
    celdas_dqt = 4 * 64
    celdas_escalares = 128
    celdas_cabecera = 64
    celdas_bloque = 64 + 64          # coefs naturales + salida IDCT
    celdas_fila = 3 * Wout
    celdas_extra = celdas_escalares + celdas_cabecera + celdas_dqt + \
        celdas_huffman + celdas_bloque + celdas_fila
    total = celdas_planos + celdas_extra
    regiones = {
        'escalares': celdas_escalares,
        'cabecera': celdas_cabecera,
        'dqt': celdas_dqt,
        'huffman': celdas_huffman,
        'bloque_idct': celdas_bloque,
        'fila_salida_rgb': celdas_fila,
        'planos_componente': celdas_planos,
    }
    return {
        'ancho': ancho, 'alto': alto, 'escala': escala, 'ncomp': ncomp,
        'ancho_salida': Wout, 'alto_salida': Hout,
        'planos_ancho_cota': plano_ancho_max,
        'planos_alto_cota': plano_alto_max,
        'regiones': regiones,
        'total_celdas': total,
        'cabe_en_4M': total <= (1 << 22),
    }


PLAN_BF = {
    'contrato': (
        'BF plano de ocho órdenes con celdas de 64 bits (bfasm.BF, '
        'arena=None, mapa=None, hueco=False, solo=False); matrices con el '
        'dialecto inverso de indice.py y corredores izquierdos; work a cero '
        'y sin solapar src/dst.'),
    'fases': (
        '1) Localizar SOI/SOF0/SOF1/DHT/DQT/DRI/SOS/EOI en el stream ya '
        'copiado a la cinta, anotando W,H,ncomp,Hmax,Vmax, factores H/V, '
        'Tq,Td,Ta,dri y el offset entrópico; soporta múltiples SOS '
        'baseline (interleaved completo o Ns==1 no interleaved por '
        'componente) reinyectando el marcador siguiente tras cada pasada.',
        '2) Volcar los segmentos DQT a 64 celdas en orden NATURAL con la '
        'tabla ZIGZAG_A_NATURAL (cada DQT 8/16 bits big-endian).',
        '3) Construir las tablas DHT canónicas (ids 0..3 para DC y AC, 8 '
        'tablas): recorrer 16 cuentas y los símbolos; emitir lut_len[256]/'
        'lut_sym[256] indexadas con indice.escribir_idx (rellenando '
        '2^(8-l) entradas por código de longitud l<=8), FIRST/NEXT/VBASE y '
        'huffval[256]; camino lento por code<next.',
        '4) Lector de bits MSB-first con desescape FF 00->FF, relleno FF y '
        'marcador pendiente HAY_MARCA/MARCA_ENT; al topar marcador se '
        'rellenan ceros.',
        '5) Bucle de MCUs: si m>0 y dri>0 y m%dri==0, alinear a byte, '
        'esperar FF D<n>, consumir el pendiente o el stream y poner a cero '
        'los predictores DC; por componente (o bloque de la rejilla real '
        'del componente si Ns==1) leer DC (Huffman -> s bits -> extend -> '
        'pred += diff -> dc = pred*q[0]) y recorrer AC con EOB/ZRL/RLE.',
        '6) Coeficientes AC en signo-magnitud reutilizando CMAG/CSGN (64); '
        'bloques DC-only usan el atajo exacto clamp(((dc+4)>>3)+128) sin '
        'IDCT; con escala=1 se consumen los símbolos/bits AC sin guardar '
        'coeficientes y se emite DC/8.',
        '7) IDCT por bloque: M==8, ISLOW/LLM en dos pasadas (columnas y '
        'filas) con mariposas de constantes de 13 bits y DESCALE entero '
        'sobre celdas signo-magnitud; M==2/4, matrices T2/T4 en Q9 '
        'separables (TQ/TQS) y división por potencia de 2; clamp 0..255 y '
        '+128.  El consumidor procesa un bloque cada vez y reutiliza los '
        'arrays de coeficientes/temporales.',
        '8) Volcado con acumuladores de muestreo por componente para '
        'realzar por vecino más cercano (factores divisibles 4:4:4/4:2:2/'
        '4:2:0...), LUT YCbCr->RGB de 256 entradas sesgadas +256, CMYK '
        'crudo->RGB con división exacta por 255, YCCK->CMYK/RGB y gris '
        'replicado; salida contigua en dst (muestras o rgb).'),
    'atajos_sota': (
        'DC-only exacto para bloques planos; escala=1 no guarda AC; '
        'escala_para elige M para miniaturas; tablas Huffman lookahead 8 '
        'con camino lento; arrays condicionales y tablas grandes al final '
        'para reducir el tamaño del BF; bucles reutilizados (no se '
        'desenrolla por píxel/bloque); ignorar EXIF/APPn.'),
    'limites_bf': (
        'SOF2 progresivo se detecta y devuelve JERR_NO_SOPORTADO (para '
        'progresivo usar el modelo Python o una etapa que acumule todos '
        'los coeficientes por bloque y aplique las pasadas DC/AC '
        'first/refine antes de una IDCT única); sin aritmético, sin 12 '
        'bits, sin DNL, ncomp=2 no admitido, APP14 no parseado en BF (usar '
        'ColorTransform/DecodeParms); la IDCT ISLOW completa es cara en '
        'tiempo BF para coeficientes grandes (O(|x|) por operación '
        'aritmética) y la reducida Q9 puede diferir +-1 LSB; el modelo '
        'Python es la referencia exacta.'),
}


# ---------------------------------------------------------------------------
# Emisor BF real (decodificador JPEG baseline: DC-only / escala 1x1)
# ---------------------------------------------------------------------------

JERR_OK = 0
JERR_FORMATO = 1
JERR_NO_SOPORTADO = 2
JERR_PRESUPUESTO = 3
JERR_GEOMETRIA = 4
JERR_TRUNCADO = 5


def inspeccionar_jpeg(datos):
    """Lee solo cabeceras de un JPEG (SOF0/SOF1/SOF2) y devuelve su geometría.

    No decodifica la imagen.  Sirve para obtener los parámetros estáticos
    que necesita `emitir_jpeg_bf` (`ancho`, `alto`, `componentes`, `hmax`,
    `vmax`, `dri`) y para validar un stream antes de emitirlo.  Incluye la
    marca `progresivo` (SOF2) y el primer SOS en `scans`; el BF rechazará
    SOF2 con `JERR_NO_SOPORTADO`.
    """
    if not isinstance(datos, (bytes, bytearray, memoryview)):
        raise TypeError('datos debe ser bytes')
    b = bytes(datos)
    if len(b) < 4 or b[0] != 0xFF or b[1] != 0xD8:
        raise JpegError('el stream no empieza por SOI')
    pos = 2
    res = {'ancho': None, 'alto': None, 'precision': None, 'ncomp': None,
           'componentes': None, 'cids': None, 'hmax': None, 'vmax': None,
           'dri': 0, 'cuant': set(), 'huffman': set(), 'scans': [],
           'inicio_entropia': None, 'eoi': False,
           'progresivo': False}
    L = len(b)
    while pos < L:
        if b[pos] != 0xFF:
            raise JpegError('se esperaba 0xFF en cabecera (pos %d)' % pos)
        while pos < L and b[pos] == 0xFF:
            pos += 1
        if pos >= L:
            raise JpegError('marcador truncado')
        m = b[pos]
        pos += 1
        if m == 0x00:
            raise JpegError('FF 00 fuera de datos entrópicos')
        if m == 0xD9:
            res['eoi'] = True
            break
        if m in (0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0x01):
            continue
        if pos + 2 > L:
            raise JpegError('segmento truncado')
        ln = (b[pos] << 8) | b[pos + 1]
        if ln < 2 or pos + ln > L:
            raise JpegError('longitud de segmento inválida')
        seg_ini = pos + 2
        seg_fin = pos + ln
        seg = b[seg_ini:seg_fin]
        pos = seg_fin
        if m in (0xC0, 0xC1, 0xC2):
            if len(seg) < 6 or seg[0] != 8:
                raise JpegNoSoportado('solo SOF0/SOF1/SOF2 de 8 bits')
            res['progresivo'] = (m == 0xC2)
            alto = (seg[1] << 8) | seg[2]
            ancho = (seg[3] << 8) | seg[4]
            nf = seg[5]
            if nf < 1 or nf > 4 or len(seg) < 6 + 3 * nf:
                raise JpegError('SOF inválido')
            comps = []
            cids = []
            for i in range(nf):
                cid = seg[6 + 3 * i]
                hv = seg[7 + 3 * i]
                tq = seg[8 + 3 * i]
                h, v = hv >> 4, hv & 15
                if not (1 <= h <= 4 and 1 <= v <= 4) or tq > 3:
                    raise JpegError('factores SOF inválidos')
                comps.append((h, v, tq))
                cids.append(cid)
            res.update(ancho=ancho, alto=alto, precision=8, ncomp=nf,
                       componentes=comps, cids=cids,
                       hmax=max(c[0] for c in comps),
                       vmax=max(c[1] for c in comps))
        elif m in (0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB,
                   0xCD, 0xCE, 0xCF):
            raise JpegNoSoportado('variante JPEG %04X no soportada' % (0xFF00 | m))
        elif m == 0xDB:
            i = 0
            while i < len(seg):
                pq_tq = seg[i]
                i += 1
                pq, tq = pq_tq >> 4, pq_tq & 15
                need = 128 if pq else 64
                if pq > 1 or tq > 3 or i + need > len(seg):
                    raise JpegError('DQT inválido')
                res['cuant'].add(tq)
                i += need
        elif m == 0xC4:
            i = 0
            while i < len(seg):
                if i + 17 > len(seg):
                    raise JpegError('DHT truncado')
                tc, th = seg[i] >> 4, seg[i] & 15
                i += 1
                cuentas = seg[i:i + 16]
                i += 16
                n = sum(cuentas)
                if tc > 1 or th > 3 or n < 1 or n > 256 or i + n > len(seg):
                    raise JpegError('DHT inválido')
                res['huffman'].add((tc, th))
                i += n
        elif m == 0xDD:
            if len(seg) != 2:
                raise JpegError('DRI inválido')
            res['dri'] = (seg[0] << 8) | seg[1]
        elif m == 0xDA:
            if res['ancho'] is None:
                raise JpegError('SOS antes de SOF')
            if len(seg) < 1:
                raise JpegError('SOS truncado')
            ns = seg[0]
            if ns < 1 or len(seg) < 1 + 2 * ns + 3:
                raise JpegError('SOS inválido')
            scan = []
            for i in range(ns):
                cs = seg[1 + 2 * i]
                tdta = seg[2 + 2 * i]
                scan.append((cs, tdta >> 4, tdta & 15))
            ss, se, ahal = seg[1 + 2 * ns], seg[2 + 2 * ns], seg[3 + 2 * ns]
            res['scans'].append({'ns': ns, 'componentes': scan,
                                 'ss': ss, 'se': se, 'ahal': ahal})
            res['inicio_entropia'] = pos
            break
    else:
        raise JpegError('EOF sin SOS')
    if res['ancho'] is None:
        raise JpegError('sin SOF')
    return res


def _arrays_jpeg(ancho, alto, escala, ncomp, componentes, hmax, vmax):
    if escala not in ESCALAS:
        raise ValueError('escala debe ser 1, 2, 4 u 8')
    if ncomp not in (1, 3, 4):
        raise ValueError('ncomp debe ser 1, 3 o 4')
    if componentes is None:
        if ncomp == 1:
            componentes = [(1, 1)]
        else:
            componentes = [(hmax or 1, vmax or 1)] + [(1, 1)] * (ncomp - 1)
    if len(componentes) != ncomp:
        raise ValueError('componentes debe tener ncomp entradas')
    componentes = [(int(h), int(v)) for h, v in componentes]
    for h, v in componentes:
        if not (1 <= h <= 4 and 1 <= v <= 4):
            raise JpegError('factores de componente fuera de rango')
    hmax = hmax if hmax is not None else max(h for h, _ in componentes)
    vmax = vmax if vmax is not None else max(v for _, v in componentes)
    if hmax != max(h for h, _ in componentes):
        raise JpegError('hmax no coincide con los componentes')
    if vmax != max(v for _, v in componentes):
        raise JpegError('vmax no coincide con los componentes')
    for h, v in componentes:
        if hmax % h or vmax % v:
            raise JpegNoSoportado('submuestreo no divisible')
    if sum(h * v for h, v in componentes) > MAX_BLOQUES_MCU:
        raise JpegNoSoportado('demasiados bloques por MCU')
    mcu_cols = (ancho + 8 * hmax - 1) // (8 * hmax)
    mcu_rows = (alto + 8 * vmax - 1) // (8 * vmax)
    # Las matrices pequenas y los planos van primero (direcciones bajas,
    # corredores cerca de los escalares); las grandes tablas Huffman al
    # final para minimizar el tamano del BF emitido.
    arrays = [('BITS', 32), ('POW2', 17), ('ZIG', 64), ('QT', 256)]
    if escala > 1:
        # Coeficientes/IDCT (solo si la escala necesita AC/IDCT).
        arrays += [('CMAG', 64), ('CSGN', 64), ('TMAG', 64), ('TSGN', 64),
                   ('TQ', 16), ('TQS', 16)]
    if ncomp >= 3:
        # LUT de color solo para streams con croma.
        arrays += [('LUTRCR', 256), ('LUTGCB', 256), ('LUTGCR', 256),
                   ('LUTBCB', 256)]
    dims = []
    for i, (hi, vi) in enumerate(componentes):
        pw = mcu_cols * hi * escala
        ph = mcu_rows * vi * escala
        dims.append((pw, ph, mcu_cols * hi, mcu_rows * vi))
        arrays.append(('PL%d' % i, max(1, pw * ph)))
    # 8 tablas Huffman (clase 0/1 x id 0..3): 256/16/17 entradas.
    arrays += [('TL_LUTLEN', 2048), ('TL_LUTSYM', 2048), ('TL_VAL', 2048),
               ('TL_COUNTS', 128), ('TL_FIRST', 136), ('TL_NEXT', 136),
               ('TL_VBASE', 136)]
    return {
        'arrays': arrays, 'componentes': componentes, 'hmax': hmax,
        'vmax': vmax, 'mcu_cols': mcu_cols, 'mcu_rows': mcu_rows,
        'dims': dims, 'ancho_salida': (ancho * escala + 7) // 8,
        'alto_salida': (alto * escala + 7) // 8,
    }


def _escalares_jpeg():
    """Celdas escalares del emisor BF, compactadas por uso.

    Se reservan solo las celdas de trabajo y persistentes que el emisor
    referencia de verdad (más los juegos de componentes 0..3 para gris y
    color).  Un layout más corto reduce mucho el tamaño del BF emitido,
    porque bfasm materializa los saltos del puntero como cadenas de > y <.
    """
    base = (['S%d' % i for i in range(8)] +
            ['T4', 'T5', 'T6', 'T7'] +
            ['K%d' % i for i in range(24)] +
            ['L%d' % i for i in range(8)])
    persistentes = [
        'POS', 'SEG_FIN', 'MARKER', 'FIN', 'ERR', 'DO_DECODE',
        'SOS_VISTO', 'SOF_VISTO', 'DRI', 'RECONOCIDO',
        'W_STREAM', 'H_STREAM', 'NF_STREAM', 'PREC',
        'BYTE_A', 'BYTE_B', 'VAL_A', 'VAL_B', 'VAL_C', 'VAL_D', 'VAL_E',
        'PQ', 'TQ', 'TC', 'TH', 'T_IDX', 'T_L', 'T_CODE', 'T_K',
        'T_NL', 'T_REPS', 'T_SHIFT', 'T_J', 'T_R', 'T_SYM', 'T_CODEJ',
        'T_16', 'T_256', 'T_17', 'T_TMP', 'T_TMP2', 'NS', 'SS', 'SE',
        'AHAL', 'M_TEST',
        'BPOS', 'NBITS', 'NEED', 'BIT_TMP', 'BIT_IDX', 'BIT_VAL',
        'BIT_BYTE', 'ENT_TMP', 'ENT_NEXT',
        'HT', 'HIDX', 'HLEN', 'HCODE', 'H_C', 'H_L', 'H_FOUND',
        'H_TMP', 'H_IDX', 'H_BASE', 'HS_FIRST', 'HS_NEXT', 'HS_VB',
        'HS_GE', 'HS_LE',
        'CON_LIM', 'CON_I', 'CON_J', 'DIV_V', 'DIV_Q', 'DIV_C', 'DIV_F',
        'CND0', 'CND1', 'CND2',
        'MCUX', 'MCUY', 'RESTA', 'RSTESP', 'RSTBYTE', 'CUENTA',
        'DC_SYM', 'DC_S', 'DC_VAL', 'DC_POW', 'DC_TMP', 'DC_MAG',
        'DC_SGN', 'DC_PROD', 'DC_T', 'DC_Q', 'DC_SAMP',
        'OUT_IDX', 'OUT_Y', 'OUT_X', 'OUT_VAL', 'OUT_TM', 'OUT_ROW',
        'OUT_COL', 'LINEAL',
        'LIMX', 'LIMY', 'LIM0', 'LIM1', 'BLKX', 'BLKY', 'BX', 'BY',
        'DC_NEG', 'T_LIM', 'T_CNT',
        'HAY_MARCA', 'MARCA_ENT', 'AC_T', 'AC_K', 'AC_EOF', 'AC_RS',
        'AC_R', 'AC_S', 'AC_V', 'AC_SYM',
        'X0', 'X1', 'X2', 'X3', 'X4', 'X5', 'X6', 'X7', 'X8', 'X9',
        'X10', 'X11', 'X12', 'X13', 'X14', 'X15', 'X16', 'X17', 'X18',
        'X20', 'X21', 'X22', 'X24', 'X25',
        'X30', 'X31', 'X32', 'X33', 'X34', 'X35',
        'X40', 'X41', 'X43', 'X45', 'X46', 'X50', 'X51', 'X52',
    ]
    for i in range(4):
        persistentes += [
            'SCID%d' % i, 'STD%d' % i, 'STA%d' % i, 'STQ%d' % i,
            'SOFID%d' % i, 'SOFH%d' % i, 'SOFV%d' % i, 'SOFTQ%d' % i,
            'PM%d' % i, 'PS%d' % i,
            'RX%d' % i, 'RR%d' % i, 'RCX%d' % i, 'RROW%d' % i,
            'RY%d' % i, 'RREM%d' % i, 'RCY%d' % i,
        ]
    # Celdas del emisor extendido: signo-magnitud de la IDCT, control de
    # pasadas múltiples y conversión de color.
    persistentes += [
        'ZRM', 'ZRS', 'ZNM', 'ZNS', 'ZQ', 'ZQM', 'ZQS', 'ZINT',
        'ZFA', 'ZFB', 'ZFC', 'ZFD', 'ZFE', 'ZFF', 'ZFG', 'ZFH',
        'ZFI', 'ZFJ', 'ZFK', 'ZFL', 'ZFM', 'ZFN', 'ZFO', 'ZFP',
        'ZCH0', 'ZCH1', 'ZCH2', 'ZCH3', 'ZS0', 'ZS1', 'ZS2', 'ZS3',
        'ZO0', 'ZO1', 'ZO2', 'ZO3', 'ZCU', 'ZCV', 'ZYX', 'ZCYX',
        'ZIDX', 'ZIDY', 'ZIDU', 'ZIDV', 'ZBIT', 'ZP1', 'ZEOB', 'ZSKIP',
        'ZPHASE', 'ZBLK', 'ZMC', 'ZLAST', 'ZW', 'ZH', 'ZCC', 'ZTR',
        'ZTP', 'ZNEED', 'ZCHK', 'ZADJ', 'ZT0', 'ZT1', 'ZU0', 'ZU1',
        'ZHAS', 'ZLO', 'ZHI', 'ZVAL', 'ZDIV', 'ZREM2', 'ZOUT',
        'SCAN_NS', 'SCAN_C', 'SCAN_SS', 'SCAN_SE', 'SCAN_AH',
        'SCAN_AL', 'MULTI', 'SCAN_EOB', 'TMP_A', 'TMP_B', 'PEND_MARCA', 'SCAN_VISTO', 'SCAN_FULL', 'COMP_ON', 'HCNT', 'VCNT', 'BX0', 'BY0',
    ]
    for i in range(48):
        persistentes += ['IV%dM' % i, 'IV%dS' % i]
    for i in range(24):
        persistentes += ['ZS%dM' % i, 'ZS%dS' % i]
    # La lista se corta por la mitad para dejar las celdas de trabajo S/T/K
    # en el centro del bloque escalar (menos saltos de puntero en el BF).
    todos = persistentes
    mit = len(todos) // 2
    return todos[:mit] + base + todos[mit:]


class _PoolJ:
    def __init__(self, nombres):
        self.libres = list(reversed(nombres))

    def push(self):
        if not self.libres:
            raise RuntimeError('se agotaron las celdas temporales del emisor')
        return self.libres.pop()

    def pop(self, c):
        self.libres.append(c)


def _layout_jpeg(work, cap, escalares, arrays):
    C = {'work': work, 'R': work, 'cap': cap, 'B': {}, 'L': {}, 'N': {},
         'COR': {}, 'TMPA': {}}
    ocupado = work + 1 + cap + 16
    C['ESC_LOW'] = ocupado
    for n in escalares:
        C[n] = ocupado
        ocupado += 1
    for nombre, tam in arrays:
        if tam < 1:
            tam = 1
        # Corredor izquierdo + tmp + low pegados tras la matriz anterior;
        # la matriz ocupa [low, base] y el corredor queda justo a su
        # izquierda (K = base - corredor + 1 = tam + 3).
        cor = ocupado
        tmp = cor + 1
        low = cor + 3
        base = low + tam - 1
        C['COR'][nombre] = cor
        C['TMPA'][nombre] = tmp
        C['L'][nombre] = low
        C['B'][nombre] = base
        C['N'][nombre] = tam
        ocupado = base + 3
    C['TAM_TRABAJO'] = ocupado - work + 1
    return C


def disposicion_jpeg(work=0, *, ancho=8, alto=8, escala=8, ncomp=1,
                     componentes=None, hmax=None, vmax=None, cap=4096):
    """Devuelve el mapa de celdas BF del decodificador JPEG emitido.

    `work` es la dirección física contigua de la zona de trabajo.  `cap`
    acota las longitudes de entrada y salida (como en `filtros.py`: el
    pasillo del corredor derecho reserva `cap+16` celdas).  `componentes`
    es la lista de factores `(Hi, Vi)` de cada componente SOF; si es None
    se deduce para gris `(1,1)` y, para color, del primero con los demás
    a `(1,1)`.
    """
    if work < 8:
        raise ValueError('work debe ser >= 8 (celdas 0 y 1 de bfasm)')
    if cap < 8:
        raise ValueError('cap debe ser >= 8')
    info = _arrays_jpeg(ancho, alto, escala, ncomp, componentes, hmax, vmax)
    C = _layout_jpeg(work, cap, _escalares_jpeg(), info['arrays'])
    C.update({
        'ancho': ancho, 'alto': alto, 'escala': escala, 'ncomp': ncomp,
        'hmax': info['hmax'], 'vmax': info['vmax'],
        'componentes': info['componentes'],
        'mcu_cols': info['mcu_cols'], 'mcu_rows': info['mcu_rows'],
        'ancho_salida': info['ancho_salida'],
        'alto_salida': info['alto_salida'],
        'dims': info['dims'],
    })
    return C


def _comprobar_bf_jpeg(b):
    if b.arena is not None or b.mapa is not None or b.solo or b.hueco:
        raise ValueError('jpeg.py requiere un BF plano sin arena, sin mapa, '
                         'sin hueco y con solo=False')


class _EmisorJ:
    def __init__(self, b, C, src, src_len, dst, out_len):
        self.b = b
        self.C = C
        self.src = src
        self.src_len = src_len
        self.dst = dst
        self.out_len = out_len
        self.F = _PoolJ([C['K%d' % i] for i in range(24)])
        self.LP = _PoolJ([C['L%d' % i] for i in range(8)])

    def poner(self, addr, val):
        """addr = val usando S0 como temporal cercano (val 0..2^63)."""
        b = self.b
        C = self.C
        assert val >= 0
        tmp = C['S0']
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
                b.add(addr, d)

    def poner_local(self, addr, val, tmp):
        b = self.b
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
                b.add(addr, d)

    def copiar(self, dst, src):
        b = self.b
        C = self.C
        b.clear(dst)
        b.clear(C['S0'])
        b.copy(src, dst, C['S0'])

    def sumar(self, dst, src):
        b = self.b
        b.clear(self.C['S0'])
        b.copy(src, dst, self.C['S0'])

    def restar(self, dst, src):
        """dst -= src (módulo 2^64); conserva src."""
        b = self.b
        C = self.C
        b.clear(C['S1'])
        b.clear(C['S0'])
        b.copy(src, C['S1'], C['S0'])
        b.while_(C['S1'], lambda: (b.sub(C['S1'], 1), b.sub(dst, 1)))

    def sumar_const(self, dst, n):
        if n == 0:
            return
        if n <= 200:
            self.b.add(dst, n)
            return
        self.poner(self.C['S1'], n)
        tmp = self.C['S1']
        self.b.while_(tmp, lambda: (self.b.sub(tmp, 1), self.b.add(dst, 1)))

    def restar_const(self, dst, n):
        if n == 0:
            return
        if n <= 200:
            self.b.sub(dst, n)
            return
        self.poner(self.C['S1'], n)
        tmp = self.C['S1']
        self.b.while_(tmp, lambda: (self.b.sub(tmp, 1), self.b.sub(dst, 1)))

    def es_cero(self, a, out):
        b = self.b
        C = self.C
        b.clear(C['S2'])
        b.clear(C['S0'])
        b.copy(a, C['S2'], C['S0'])
        self.poner(out, 1)
        b.if_(C['S2'], lambda: b.clear(out))

    def no_cero(self, a, out):
        b = self.b
        C = self.C
        self.es_cero(a, C['S6'])
        self.poner(out, 1)
        b.if_(C['S6'], lambda: b.clear(out))

    def igual_const(self, a, val, out):
        b = self.b
        C = self.C
        if indice.igual_k(self.b, a, val, out, C['S3'], C['S2']):
            return
        self.copiar(C['S3'], a)
        self.restar_const(C['S3'], val)
        self.es_cero(C['S3'], out)
        b.clear(C['S3'])

    def igual_celda(self, a, c, out):
        b = self.b
        C = self.C
        if indice.igual(self.b, a, c, out, C['S3'], C['S4'], C['S2']):
            return
        self.copiar(C['S3'], a)
        self.copiar(C['S4'], c)
        self.restar(C['S3'], C['S4'])
        self.es_cero(C['S3'], out)
        b.clear(C['S3'])
        b.clear(C['S4'])

    def lt(self, a, bcell, out):
        """out = 1 si a < bcell (sin signo); conserva a y bcell."""
        b = self.b
        C = self.C
        b.lt(a, bcell, out, C['T4'], C['T5'], C['T6'], C['T7'])

    def si(self, cond, body):
        """if cond != 0: body(); conserva cond."""
        f = self.F.push()
        self.no_cero(cond, f)
        self.b.if_(f, body)
        self.F.pop(f)

    def si_celda(self, cond, body_si, body_no):
        """if cond != 0: body_si() else: body_no(); conserva cond."""
        f1 = self.F.push()
        f2 = self.F.push()
        self.no_cero(cond, f1)
        self.es_cero(cond, f2)
        self.b.if_(f1, body_si)
        self.b.if_(f2, body_no)
        self.F.pop(f2)
        self.F.pop(f1)

    def y_logico(self, a, bcell, out):
        """out = (a != 0) && (bcell != 0); conserva a y bcell."""
        C = self.C
        self.poner(out, 1)
        self.es_cero(a, C['S5'])
        self.si(C['S5'], lambda: self.poner(out, 0))
        self.es_cero(bcell, C['S5'])
        self.si(C['S5'], lambda: self.poner(out, 0))

    def mientras(self, recomputar, body):
        f = self.F.push()
        recomputar(f)
        def paso():
            body()
            recomputar(f)
        self.b.while_(f, paso)
        self.F.pop(f)

    def repetir(self, n, body):
        ctr = self.LP.push()
        self.poner(ctr, n)
        def paso():
            self.b.sub(ctr, 1)
            body()
        self.b.while_(ctr, paso)
        self.LP.pop(ctr)

    def doble(self, addr):
        C = self.C
        self.b.clear(C['S4'])
        self.b.clear(C['S0'])
        self.b.copy(addr, C['S4'], C['S0'])
        self.sumar(addr, C['S4'])

    def leer_arr(self, nombre, idx, out):
        C = self.C
        indice.leer_idx(self.b, corredor=C['COR'][nombre],
                        base=C['B'][nombre], idx=idx, out=out,
                        tmp=C['TMPA'][nombre])

    def escribir_arr(self, nombre, idx, val):
        C = self.C
        indice.escribir_idx(self.b, corredor=C['COR'][nombre],
                           base=C['B'][nombre], idx=idx, val=val,
                           tmp=C['TMPA'][nombre])

    def leer_buf(self, basebuf, idx, out):
        C = self.C
        R = C['R']
        tmp = C['S6']
        K = basebuf - R - 1
        b = self.b
        b.clear(tmp)
        b.clear(R)
        b.copy(idx, R, tmp)
        b.add(R, 1)
        b.at(R)
        b.emit(indice._lectura_der(K))
        b.clear(out)
        b.copy(R, out, tmp)
        b.clear(R)

    def escribir_buf(self, basebuf, idx, val):
        C = self.C
        R = C['R']
        tmp = C['S6']
        K = basebuf - R - 1
        b = self.b
        b.clear(tmp)
        b.clear(R)
        b.copy(idx, R, tmp)
        b.add(R, 1)
        b.clear(R + 2)
        b.copy(val, R + 2, tmp)
        b.at(R)
        b.emit(indice._escritura_der(K))

    # --- aritmética signo-magnitud para la IDCT ---------------------------

    def sm_poner_par(self, m, s, val_m, val_s):
        self.poner(m, val_m)
        self.poner(s, val_s)

    def sm_copy(self, dm, ds, am, as_):
        if dm != am:
            self.copiar(dm, am)
        if ds != as_:
            self.copiar(ds, as_)

    def sm_add(self, dm, ds, am, as_, bm, bs):
        """(dm,ds) = (am,as_) + (bm,bs) en signo-magnitud (sin alias)."""
        C = self.C
        Rm, Rs = C['ZRM'], C['ZRS']
        self.poner(Rm, 0)
        self.poner(Rs, 0)
        self.es_cero(am, C['ZFA'])          # ZFA = (a == 0)
        self.es_cero(bm, C['ZFB'])          # ZFB = (b == 0)

        def a_zero():
            def b_nz():
                self.copiar(Rm, bm)
                self.copiar(Rs, bs)
            self.es_cero(C['ZFB'], C['ZFN'])  # 1 si b != 0
            self.si(C['ZFN'], b_nz)
        self.si(C['ZFA'], a_zero)

        def a_nz():
            def b_zero():
                self.copiar(Rm, am)
                self.copiar(Rs, as_)

            def b_nz():
                self.igual_celda(as_, bs, C['ZFC'])  # signos iguales
                def same():
                    self.poner(Rm, 0)
                    self.copiar(Rm, am)
                    self.sumar(Rm, bm)
                    self.copiar(Rs, as_)
                def diff():
                    self.lt(am, bm, C['ZFL'])   # a < b
                    self.lt(bm, am, C['ZFG'])   # b < a
                    def a_less():
                        self.poner(Rm, 0)
                        self.copiar(Rm, bm)
                        self.restar(Rm, am)
                        self.copiar(Rs, bs)
                    def b_less():
                        self.poner(Rm, 0)
                        self.copiar(Rm, am)
                        self.restar(Rm, bm)
                        self.copiar(Rs, as_)
                    self.si(C['ZFL'], a_less)
                    self.si(C['ZFG'], b_less)
                self.si_celda(C['ZFC'], same, diff)
            self.si_celda(C['ZFB'], b_zero, b_nz)
        self.es_cero(C['ZFA'], C['ZFN'])
        self.si(C['ZFN'], a_nz)
        self.es_cero(Rm, C['ZFC'])
        self.si(C['ZFC'], lambda: self.poner(Rs, 0))
        if dm != Rm:
            self.copiar(dm, Rm)
        if ds != Rs:
            self.copiar(ds, Rs)

    def sm_sub(self, dm, ds, am, as_, bm, bs):
        """(dm,ds) = (am,as_) - (bm,bs)."""
        C = self.C
        # -b en ZNM/ZNS
        self.copiar(C['ZNM'], bm)
        self.es_cero(bm, C['ZFP'])
        def b_nz():
            self.poner(C['ZNS'], 1)
            self.restar(C['ZNS'], bs)
        def b_zero():
            self.poner(C['ZNS'], 0)
        self.si_celda(C['ZFP'], b_zero, b_nz)
        self.sm_add(dm, ds, am, as_, C['ZNM'], C['ZNS'])

    def sm_mul_const(self, dm, ds, am, as_, k, neg=False):
        """(dm,ds) = (am,as_) * (+-k) con k constante Python >= 0."""
        C = self.C
        Rm, Rs = C['ZRM'], C['ZRS']
        if k == 0:
            self.poner(dm, 0)
            self.poner(ds, 0)
            return
        if k == 1:
            self.copiar(Rm, am)
        else:
            self.mul_const(Rm, am, k)
        self.copiar(Rs, as_)
        if neg:
            # Rs = 1 - Rs (los signos son 0/1)
            self.poner(C['ZNM'], 1)
            self.restar(C['ZNM'], Rs)
            self.copiar(Rs, C['ZNM'])
        self.es_cero(Rm, C['ZFP'])
        self.si(C['ZFP'], lambda: self.poner(Rs, 0))
        if dm != Rm:
            self.copiar(dm, Rm)
        if ds != Rs:
            self.copiar(ds, Rs)

    def sm_mul_var(self, dm, ds, am, as_, bm, bs):
        """(dm,ds) = (am,as_) * (bm,bs) variables (magnitudes >= 0)."""
        C = self.C
        Rm, Rs = C['ZRM'], C['ZRS']
        self.poner(Rm, 0)
        self.copiar(C['ZQM'], bm)
        def paso():
            self.b.sub(C['ZQM'], 1)
            self.sumar(Rm, am)
        self.b.while_(C['ZQM'], paso)
        # signo = as XOR bs si Rm != 0
        self.igual_celda(as_, bs, C['ZFL'])
        self.es_cero(C['ZFL'], C['ZFG'])   # 1 si signos distintos
        self.poner(Rs, 0)
        self.si(C['ZFG'], lambda: self.poner(Rs, 1))
        self.es_cero(Rm, C['ZFC'])
        self.si(C['ZFC'], lambda: self.poner(Rs, 0))
        if dm != Rm:
            self.copiar(dm, Rm)
        if ds != Rs:
            self.copiar(ds, Rs)

    def _halve_once(self, val, q):
        """val = floor(val/2) movimiento por pares; deja el resto en q."""
        C = self.C
        self.poner(q, 0)
        self.poner(C['ZFI'], 0)
        scr = self.F.push()
        def paso():
            self.b.sub(val, 1)
            self.es_cero(C['ZFI'], scr)
            def fase0():
                self.poner(C['ZFI'], 1)
            def fase1():
                self.poner(C['ZFI'], 0)
                self.sumar_const(q, 1)
            self.si_celda(scr, fase0, fase1)
        self.b.while_(val, paso)
        self.F.pop(scr)

    def _halve_n(self, cell, n):
        """cell = floor(cell / 2^n) para celda positiva (O(valor))."""
        C = self.C
        actual = cell
        otro = C['ZQM'] if cell != C['ZQM'] else C['ZQ']
        for _ in range(n):
            self._halve_once(actual, otro)
            actual, otro = otro, actual
        if actual != cell:
            self.copiar(cell, actual)

    def sm_descale(self, dm, ds, mag, sgn, n):
        """DESCALE con redondeo de libjpeg: floor((x + 2^(n-1)) / 2^n).

        x es signo-magnitud (mag, sgn).  Resultado en dm/ds (distintas de
        las de entrada).  Divide por 2^n con mitades sucesivas O(|x|).
        """
        C = self.C
        self.poner(C['ZRM'], 0)
        self.poner(C['ZRS'], 0)
        half = 1 << (n - 1)
        self.es_cero(sgn, C['ZFN'])        # 1 si positivo

        def positivo():
            self.poner(C['ZQ'], 0)
            self.copiar(C['ZQ'], mag)
            self.sumar_const(C['ZQ'], half)
            self._halve_n(C['ZQ'], n)
            self.poner(C['ZRM'], 0)
            self.copiar(C['ZRM'], C['ZQ'])
            self.poner(C['ZRS'], 0)

        def negativo():
            # si mag > half: q = ceil((mag-half)/2^n) = ((mag-half-1)>>n)+1
            self.poner(C['ZINT'], half + 1)
            self.lt(mag, C['ZINT'], C['ZFL'])   # 1 si mag <= half
            self.es_cero(C['ZFL'], C['ZFM'])    # 1 si mag > half
            def mayor():
                self.poner(C['ZQ'], 0)
                self.copiar(C['ZQ'], mag)
                self.restar_const(C['ZQ'], half)
                self.restar_const(C['ZQ'], 1)
                self._halve_n(C['ZQ'], n)
                self.sumar_const(C['ZQ'], 1)
                self.poner(C['ZRM'], 0)
                self.copiar(C['ZRM'], C['ZQ'])
                self.poner(C['ZRS'], 1)
            self.si(C['ZFM'], mayor)
        self.si_celda(C['ZFN'], positivo, negativo)
        self.es_cero(C['ZRM'], C['ZFC'])
        self.si(C['ZFC'], lambda: self.poner(C['ZRS'], 0))
        self.copiar(dm, C['ZRM'])
        self.copiar(ds, C['ZRS'])

    def para(self, var, n, body):
        """Bucle acotado var=0..n-1 (n constante pequena)."""
        C = self.C
        self.poner(var, 0)
        def recomputar(f):
            self.poner(C['ZINT'], n)
            self.lt(var, C['ZINT'], f)
        def paso():
            body()
            self.sumar_const(var, 1)
        self.mientras(recomputar, paso)

    def sm_a_muestra(self, dst, mag, sgn):
        """dst = clamp(128 + (-1)^sgn * mag, 0, 255)."""
        C = self.C
        self.poner(dst, 128)
        self.es_cero(sgn, C['ZFN'])        # 1 si positivo
        def positivo():
            self.poner(C['ZINT'], 128)
            self.lt(mag, C['ZINT'], C['ZFL'])  # mag < 128
            def sumar_ok():
                self.sumar(dst, mag)
            def tope():
                self.poner(dst, 255)
            self.si_celda(C['ZFL'], sumar_ok, tope)
        def negativo():
            self.poner(C['ZINT'], 128)
            self.lt(mag, C['ZINT'], C['ZFL'])  # mag < 128
            def restar_ok():
                self.restar(dst, mag)
            def cero():
                self.poner(dst, 0)
            self.si_celda(C['ZFL'], restar_ok, cero)
        self.si_celda(C['ZFN'], positivo, negativo)

    def iv(self, i):
        C = self.C
        return (C['IV%dM' % i], C['IV%dS' % i])

    def idct_1d_llm(self):
        """Transformada 1-D ISLOW/LLM (jidctint) sobre IV0..IV7.

        Entrada: IV0M/S..IV7M/S (frecuencias).  Salida: IV36M/S..IV43M/S
        (valores espaciales sin desplazar, constantes de 13 bits).
        """
        C = self.C
        def P(i): return (C['IV%dM' % i], C['IV%dS' % i])
        def add(d, a, b):
            self.sm_add(*P(d), *P(a), *P(b))
        def sub(d, a, b):
            self.sm_sub(*P(d), *P(a), *P(b))
        def mul(d, a, k, neg=False):
            self.sm_mul_const(*P(d), *P(a), k, neg)
        # Par
        add(44, 2, 6); mul(8, 44, _FIX_0_541196100)
        mul(9, 6, _FIX_1_847759065, True); add(9, 8, 9)  # tmp2
        mul(10, 2, _FIX_0_765366865); add(10, 8, 10)     # tmp3
        add(44, 0, 4); mul(11, 44, 1 << _CONST_BITS)     # tmp0
        sub(44, 0, 4); mul(12, 44, 1 << _CONST_BITS)     # tmp1
        add(13, 11, 10)   # tmp10
        sub(14, 11, 10)   # tmp13
        add(15, 12, 9)    # tmp11
        sub(16, 12, 9)    # tmp12
        # Impar
        add(17, 7, 1)     # z1
        add(18, 5, 3)     # z2
        add(19, 7, 3)     # z3
        add(20, 5, 1)     # z4
        add(45, 19, 20); mul(21, 45, _FIX_1_175875602)
        mul(22, 7, _FIX_0_298631336)
        mul(23, 5, _FIX_2_053119869)
        mul(24, 3, _FIX_3_072711026)
        mul(25, 1, _FIX_1_501321110)
        mul(26, 17, _FIX_0_899976223, True)
        mul(27, 18, _FIX_2_562915447, True)
        mul(28, 19, _FIX_1_961570560, True)
        mul(29, 20, _FIX_0_390180644, True)
        add(30, 28, 21)
        add(31, 29, 21)
        add(45, 22, 26); add(32, 45, 30)   # t0
        add(45, 23, 27); add(33, 45, 31)   # t1
        add(45, 24, 27); add(34, 45, 30)   # t2
        add(45, 25, 26); add(35, 45, 31)   # t3
        # Salidas
        add(36, 13, 35)
        add(37, 15, 34)
        add(38, 16, 33)
        add(39, 14, 32)
        sub(40, 14, 32)
        sub(41, 16, 33)
        sub(42, 15, 34)
        sub(43, 13, 35)

    def idct_llm_bloque(self, c):
        """IDCT 8x8 ISLOW completa de un bloque (coefs en CMAG/CSGN).

        Al terminar escribe 64 muestras en PL{c} en las coordenadas BX/BY
        (de bloque) del plano del componente.
        """
        C = self.C
        pw = C['_dims'][c][0]
        # Pasada 1: columnas.  Cargar 8 coeficientes, transformar y dejar
        # el resultado crudo en TMAG/TSGN (natural y*8+col).
        def col_body():
            for v in range(8):
                self.copiar(C['ZT0'], C['ZIDX'])
                if v:
                    self.sumar_const(C['ZT0'], 8 * v)
                self.leer_arr('CMAG', C['ZT0'], C['IV%dM' % v])
                self.leer_arr('CSGN', C['ZT0'], C['IV%dS' % v])
            self.idct_1d_llm()
            for y in range(8):
                self.copiar(C['ZT0'], C['ZIDX'])
                if y:
                    self.sumar_const(C['ZT0'], 8 * y)
                self.escribir_arr('TMAG', C['ZT0'], C['IV%dM' % (36 + y)])
                self.escribir_arr('TSGN', C['ZT0'], C['IV%dS' % (36 + y)])
        self.para(C['ZIDX'], 8, col_body)
        # Descale PASS1 (constantes - PASS1_BITS = 11) sobre las 64 celdas.
        def esc1_body():
            self.leer_arr('TMAG', C['ZIDX'], C['IV0M'])
            self.leer_arr('TSGN', C['ZIDX'], C['IV0S'])
            self.sm_descale(C['IV1M'], C['IV1S'], C['IV0M'], C['IV0S'],
                            _CONST_BITS - _PASS1_BITS)
            self.escribir_arr('TMAG', C['ZIDX'], C['IV1M'])
            self.escribir_arr('TSGN', C['ZIDX'], C['IV1S'])
        self.para(C['ZIDX'], 64, esc1_body)
        # Pasada 2: filas.  Entrada TMAG[y*8+x], salida cruda en CMAG.
        def fila_body():
            for x in range(8):
                self.copiar(C['ZT0'], C['ZIDY'])
                for _ in range(3):
                    self.doble(C['ZT0'])
                if x:
                    self.sumar_const(C['ZT0'], x)
                self.leer_arr('TMAG', C['ZT0'], C['IV%dM' % x])
                self.leer_arr('TSGN', C['ZT0'], C['IV%dS' % x])
            self.idct_1d_llm()
            for x in range(8):
                self.copiar(C['ZT0'], C['ZIDY'])
                for _ in range(3):
                    self.doble(C['ZT0'])
                if x:
                    self.sumar_const(C['ZT0'], x)
                self.escribir_arr('CMAG', C['ZT0'], C['IV%dM' % (36 + x)])
                self.escribir_arr('CSGN', C['ZT0'], C['IV%dS' % (36 + x)])
        self.para(C['ZIDY'], 8, fila_body)
        # Escala final (18), clamp +128 y volcado al plano.
        def esc2_body():
            self.leer_arr('CMAG', C['ZT1'], C['IV0M']) if False else None
            # índice pos = ZIDY*8 + ZIDX (no hay bucle interno: se emite
            # un para por fila para no anidar cursores largos)
            pass
        def fila_final():
            # para cada x de la fila ZIDY
            def pixel_body():
                # pos = y*8 + x
                self.copiar(C['ZT0'], C['ZIDY'])
                for _ in range(3):
                    self.doble(C['ZT0'])
                self.sumar(C['ZT0'], C['ZIDX'])
                self.leer_arr('CMAG', C['ZT0'], C['IV0M'])
                self.leer_arr('CSGN', C['ZT0'], C['IV0S'])
                self.sm_descale(C['IV1M'], C['IV1S'], C['IV0M'], C['IV0S'],
                                _CONST_BITS + _PASS1_BITS + 3)
                self.sm_a_muestra(C['ZCH0'], C['IV1M'], C['IV1S'])
                # destino = ((BY*8 + y)*pw) + BX*8 + x
                self.copiar(C['ZT1'], C['BY'])
                for _ in range(3):
                    self.doble(C['ZT1'])
                self.sumar(C['ZT1'], C['ZIDY'])
                self.mul_const(C['ZT0'], C['ZT1'], pw)
                self.copiar(C['ZT1'], C['BX'])
                for _ in range(3):
                    self.doble(C['ZT1'])
                self.sumar(C['ZT0'], C['ZT1'])
                self.sumar(C['ZT0'], C['ZIDX'])
                self.escribir_arr('PL%d' % c, C['ZT0'], C['ZCH0'])
            self.para(C['ZIDX'], 8, pixel_body)
        self.para(C['ZIDY'], 8, fila_final)

    def idct_reducida_bloque(self, c, m):
        """IDCT reducida MxM (M=2 o 4) en punto fijo Q9 sobre CMAG/CSGN."""
        C = self.C
        pw = C['_dims'][c][0]
        logm = 1 if m == 2 else 2
        Q_BITS = 9
        # Pasada 1: tmp[y][u] = round(sum_v TQ[y*m+v]*coef[v*8+u] / Q)
        def p1_y_body():
            def p1_u_body():
                self.sm_poner_par(C['IV0M'], C['IV0S'], 0, 0)
                def p1_v_body():
                    # coef index = v*8 + u
                    self.copiar(C['ZT0'], C['ZIDV'])
                    for _ in range(3):
                        self.doble(C['ZT0'])
                    self.sumar(C['ZT0'], C['ZIDU'])
                    self.leer_arr('CMAG', C['ZT0'], C['IV1M'])
                    self.leer_arr('CSGN', C['ZT0'], C['IV1S'])
                    # kernel = TQ[y*m + v]
                    self.copiar(C['ZT1'], C['ZIDY'])
                    for _ in range(logm):
                        self.doble(C['ZT1'])
                    self.sumar(C['ZT1'], C['ZIDV'])
                    self.leer_arr('TQ', C['ZT1'], C['IV3M'])
                    self.leer_arr('TQS', C['ZT1'], C['IV3S'])
                    self.sm_mul_var(C['IV2M'], C['IV2S'],
                                    C['IV1M'], C['IV1S'],
                                    C['IV3M'], C['IV3S'])
                    self.sm_add(C['IV4M'], C['IV4S'],
                                C['IV0M'], C['IV0S'],
                                C['IV2M'], C['IV2S'])
                    self.sm_copy(C['IV0M'], C['IV0S'],
                                 C['IV4M'], C['IV4S'])
                self.para(C['ZIDV'], m, p1_v_body)
                self.sm_descale(C['IV5M'], C['IV5S'],
                                C['IV0M'], C['IV0S'], Q_BITS)
                # idx = y*m + u
                self.copiar(C['ZT0'], C['ZIDY'])
                for _ in range(logm):
                    self.doble(C['ZT0'])
                self.sumar(C['ZT0'], C['ZIDU'])
                self.escribir_arr('TMAG', C['ZT0'], C['IV5M'])
                self.escribir_arr('TSGN', C['ZT0'], C['IV5S'])
            self.para(C['ZIDU'], m, p1_u_body)
        self.para(C['ZIDY'], m, p1_y_body)
        # Pasada 2: out[y][x] = round(sum_u TQ[x*m+u]*tmp[y][u] / Q)
        def p2_y_body():
            def p2_x_body():
                self.sm_poner_par(C['IV0M'], C['IV0S'], 0, 0)
                def p2_u_body():
                    # tmp index y*m+u
                    self.copiar(C['ZT0'], C['ZIDY'])
                    for _ in range(logm):
                        self.doble(C['ZT0'])
                    self.sumar(C['ZT0'], C['ZIDU'])
                    self.leer_arr('TMAG', C['ZT0'], C['IV1M'])
                    self.leer_arr('TSGN', C['ZT0'], C['IV1S'])
                    self.copiar(C['ZT1'], C['ZIDX'])
                    for _ in range(logm):
                        self.doble(C['ZT1'])
                    self.sumar(C['ZT1'], C['ZIDU'])
                    self.leer_arr('TQ', C['ZT1'], C['IV3M'])
                    self.leer_arr('TQS', C['ZT1'], C['IV3S'])
                    self.sm_mul_var(C['IV2M'], C['IV2S'],
                                    C['IV1M'], C['IV1S'],
                                    C['IV3M'], C['IV3S'])
                    self.sm_add(C['IV4M'], C['IV4S'],
                                C['IV0M'], C['IV0S'],
                                C['IV2M'], C['IV2S'])
                    self.sm_copy(C['IV0M'], C['IV0S'],
                                 C['IV4M'], C['IV4S'])
                self.para(C['ZIDU'], m, p2_u_body)
                # La pasada 1 ya dividió por Q (tmp queda en unidades
                # reales); la pasada 2 solo divide por Q*(8/M).
                ntot = Q_BITS + (3 - logm)
                self.sm_descale(C['IV5M'], C['IV5S'],
                                C['IV0M'], C['IV0S'], ntot)
                self.sm_a_muestra(C['ZCH0'], C['IV5M'], C['IV5S'])
                # destino = ((BY*M + y)*pw + BX*M + x)
                self.copiar(C['ZT1'], C['BY'])
                for _ in range(logm):
                    self.doble(C['ZT1'])
                self.sumar(C['ZT1'], C['ZIDY'])
                self.mul_const(C['ZT0'], C['ZT1'], pw)
                self.copiar(C['ZT1'], C['BX'])
                for _ in range(logm):
                    self.doble(C['ZT1'])
                self.sumar(C['ZT0'], C['ZT1'])
                self.sumar(C['ZT0'], C['ZIDX'])
                self.escribir_arr('PL%d' % c, C['ZT0'], C['ZCH0'])
            self.para(C['ZIDX'], m, p2_x_body)
        self.para(C['ZIDY'], m, p2_y_body)

    def init_tabla_fisica(self, nombre, valores):
        C = self.C
        tam = C['N'][nombre]
        assert len(valores) == tam, (nombre, len(valores), tam)
        base = C['B'][nombre]
        tmp = base + 2
        for i in range(tam):
            self.poner_local(base - i, int(valores[i]), tmp)

    # --- estado inicial ----------------------------------------------------

    def init_estado(self):
        b = self.b
        C = self.C
        # Las celdas auxiliares y persistentes están a cero por convención;
        # las limpiamos por si el programa se encadena con otro emisor.
        for nombre in self.C.get('_todos_escalares', []):
            b.clear(C[nombre])
        for nombre in C['N']:
            b.clear(C['COR'][nombre])
            b.clear(C['TMPA'][nombre])
        b.clear(self.out_len)

    def init_tablas(self):
        C = self.C
        self.init_tabla_fisica('ZIG', list(ZIGZAG_A_NATURAL))
        self.init_tabla_fisica('POW2', [1 << i for i in range(17)])
        # Matrices reducidas T2/T4 en Q9 (constantes empaquetadas 4x4).
        qbits = 9
        tq = [0] * 16
        tqs = [0] * 16
        for m in (2, 4):
            if C['_escala'] == m:
                T = _BASES_REDUCIDAS[m]
                for y in range(m):
                    for v in range(m):
                        val = int(round(T[y][v] * (1 << qbits)))
                        tqs[y * m + v] = 1 if val < 0 else 0
                        tq[y * m + v] = abs(val)
        if 'TQ' in C['N']:
            self.init_tabla_fisica('TQ', tq)
            self.init_tabla_fisica('TQS', tqs)
        if C['_ncomp'] >= 3 and 'LUTRCR' in C['N']:
            self.init_tabla_fisica('LUTRCR', [v + 256 for v in _TAB_R_CR])
            self.init_tabla_fisica('LUTGCB', [v + 256 for v in _TAB_G_CB])
            self.init_tabla_fisica('LUTGCR', [v + 256 for v in _TAB_G_CR])
            self.init_tabla_fisica('LUTBCB', [v + 256 for v in _TAB_B_CB])

    # --- utilidades de flujo ----------------------------------------------

    def marcar_error(self, code):
        self.poner(self.C['ERR'], code)

    def leer_pos(self, pos_cell, out):
        """out = src[pos_cell]; pos_cell++; si sale de src_len: ERR=1, out=0."""
        C = self.C
        self.poner(C['X0'], 0)
        ok = C['X1']
        self.lt(pos_cell, self.src_len, ok)
        # (out debe ser una dirección; ok ya es la dirección de X1)

        def si_ok():
            self.leer_buf(self.src, pos_cell, out)
            self.sumar_const(pos_cell, 1)

        def si_no():
            self.poner(out, 0)
            self.marcar_error(JERR_TRUNCADO)
        self.si_celda(ok, si_ok, si_no)

    def cab_byte(self, out):
        self.leer_pos(self.C['POS'], out)

    def cab_u16(self, dst):
        C = self.C
        self.cab_byte(C['BYTE_A'])
        self.cab_byte(C['BYTE_B'])
        self.copiar(dst, C['BYTE_A'])
        for _ in range(8):
            self.doble(dst)
        self.sumar(dst, C['BYTE_B'])

    def ent_byte(self, out):
        """Lee un byte entrópico con desescape FF00 y relleno FF.

        Si aparece un marcador real (FF Dn / FF D9) durante un lookahead, se
        guarda en MARCA_ENT con HAY_MARCA=1 y se devuelve 0 como relleno, sin
        marcar error: así un peek de 8 bits en el último símbolo de un scan
        puede leer ceros de relleno y el reinicio/EOI posterior consume el
        marcador pendiente (equivalente a `LectorBits.pendiente` Python).
        """
        b = self.b
        C = self.C

        def normal():
            self.leer_pos(C['BPOS'], C['ENT_TMP'])
            self.igual_const(C['ENT_TMP'], 0xFF, C['X2'])

            def normal_sin_ff():
                self.copiar(out, C['ENT_TMP'])

            def tras_ff():
                self.poner(C['X3'], 1)

                def paso():
                    self.poner(C['X3'], 0)
                    self.leer_pos(C['BPOS'], C['ENT_TMP'])
                    self.igual_const(C['ENT_TMP'], 0xFF, C['X4'])
                    self.si(C['X4'], lambda: self.poner(C['X3'], 1))

                    def no_ff():
                        self.igual_const(C['ENT_TMP'], 0, C['X5'])

                        def byte_cero():
                            self.poner(out, 0xFF)

                        def marca():
                            self.poner(out, 0)
                            self.poner(C['HAY_MARCA'], 1)
                            self.copiar(C['MARCA_ENT'], C['ENT_TMP'])
                        self.si_celda(C['X5'], byte_cero, marca)
                    self.si_celda(C['X4'], lambda: None, no_ff)
                b.while_(C['X3'], paso)
            self.si_celda(C['X2'], tras_ff, normal_sin_ff)

        self.es_cero(C['HAY_MARCA'], C['X0'])  # 1 si no hay marcador pendiente
        self.si_celda(C['X0'], normal, lambda: self.poner(out, 0))

    def asegurar(self, need_cell):
        C = self.C

        def recomputar(f):
            self.lt(C['NBITS'], need_cell, f)

        def body():
            self.ent_byte(C['BIT_BYTE'])
            for i in range(8):
                weight = 128 >> i
                self.copiar(C['BIT_IDX'], C['NBITS'])
                if i:
                    self.sumar_const(C['BIT_IDX'], i)
                self.poner(C['X6'], weight)
                self.lt(C['BIT_BYTE'], C['X6'], C['X7'])  # X7=1 si rem<weight
                self.es_cero(C['X7'], C['BIT_VAL'])       # bit = rem>=weight
                self.escribir_arr('BITS', C['BIT_IDX'], C['BIT_VAL'])
                self.si(C['BIT_VAL'],
                        lambda w=weight: self.restar_const(C['BIT_BYTE'], w))
            self.sumar_const(C['NBITS'], 8)
        self.mientras(recomputar, body)

    def consumir(self, k_cell):
        """Descarta k_cell bits de la cola (k_cell <= NBITS; k=0 no hace nada)."""
        C = self.C

        def cuerpo():
            # lim = NBITS - k
            self.copiar(C['CON_LIM'], C['NBITS'])
            self.restar(C['CON_LIM'], k_cell)
            self.poner(C['CON_I'], 0)

            def cond(f):
                self.lt(C['CON_I'], C['CON_LIM'], f)

            def paso():
                self.copiar(C['CON_J'], C['CON_I'])
                self.sumar(C['CON_J'], k_cell)
                self.leer_arr('BITS', C['CON_J'], C['BIT_TMP'])
                self.escribir_arr('BITS', C['CON_I'], C['BIT_TMP'])
                self.sumar_const(C['CON_I'], 1)
            self.mientras(cond, paso)
            self.restar(C['NBITS'], k_cell)
        self.si(k_cell, cuerpo)

    def peek8(self, out):
        C = self.C
        self.poner(C['NEED'], 8)
        self.asegurar(C['NEED'])
        self.poner(out, 0)
        for i in range(8):
            self.poner(C['BIT_IDX'], i)
            self.leer_arr('BITS', C['BIT_IDX'], C['BIT_TMP'])
            self.doble(out)
            self.sumar(out, C['BIT_TMP'])

    def get_bits(self, k_cell, out):
        """out = siguientes k bits (0..15) como entero; consume k bits."""
        C = self.C
        self.asegurar(k_cell)
        self.poner(out, 0)
        self.poner(C['LINEAL'], 0)

        def cond(f):
            self.lt(C['LINEAL'], k_cell, f)

        def paso():
            self.leer_arr('BITS', C['LINEAL'], C['BIT_TMP'])
            self.doble(out)
            self.sumar(out, C['BIT_TMP'])
            self.sumar_const(C['LINEAL'], 1)
        self.mientras(cond, paso)
        self.consumir(k_cell)

    # --- Huffman -----------------------------------------------------------

    def construir_tabla(self, t_cell):
        """Construye FIRST/NEXT/VBASE y LUT de 8 bits de la tabla t (0..3)."""
        C = self.C
        if t_cell != C['T_IDX']:
            self.copiar(C['T_IDX'], t_cell)
        # bases t*256, t*16, t*17
        self.copiar(C['T_256'], C['T_IDX'])
        for _ in range(8):
            self.doble(C['T_256'])
        self.copiar(C['T_16'], C['T_IDX'])
        for _ in range(4):
            self.doble(C['T_16'])
        self.copiar(C['T_17'], C['T_IDX'])
        for _ in range(4):
            self.doble(C['T_17'])
        self.sumar(C['T_17'], C['T_IDX'])
        # limpiar LUTLEN[t*256 + 0..255]
        self.poner(C['T_J'], 0)
        self.poner(C['T_R'], 256)

        def cond_limpiar(f):
            self.cond_lt_err(C['T_J'], C['T_R'], f)

        def paso_limpiar():
            self.copiar(C['T_TMP'], C['T_256'])
            self.sumar(C['T_TMP'], C['T_J'])
            self.poner(C['X0'], 0)
            self.escribir_arr('TL_LUTLEN', C['T_TMP'], C['X0'])
            self.sumar_const(C['T_J'], 1)
        self.mientras(cond_limpiar, paso_limpiar)

        self.poner(C['T_CODE'], 0)
        self.poner(C['T_K'], 0)
        self.poner(C['T_L'], 1)
        self.poner(C['T_LIM'], 17)

        def cond_l(f):
            self.cond_lt_err(C['T_L'], C['T_LIM'], f)

        def paso_l():
            self.copiar(C['T_TMP'], C['T_16'])
            self.sumar(C['T_TMP'], C['T_L'])
            self.restar_const(C['T_TMP'], 1)
            self.leer_arr('TL_COUNTS', C['T_TMP'], C['T_NL'])
            self.copiar(C['T_TMP'], C['T_17'])
            self.sumar(C['T_TMP'], C['T_L'])
            self.escribir_arr('TL_FIRST', C['T_TMP'], C['T_CODE'])
            self.copiar(C['T_TMP2'], C['T_CODE'])
            self.sumar(C['T_TMP2'], C['T_NL'])
            self.escribir_arr('TL_NEXT', C['T_TMP'], C['T_TMP2'])
            self.escribir_arr('TL_VBASE', C['T_TMP'], C['T_K'])
            self.poner(C['X8'], 9)
            self.lt(C['T_L'], C['X8'], C['X9'])

            def rellenar():
                self.poner(C['T_SHIFT'], 8)
                self.restar(C['T_SHIFT'], C['T_L'])
                self.poner(C['T_REPS'], 1)
                self.copiar(C['T_CNT'], C['T_SHIFT'])

                def cond_rep(fr):
                    self.no_cero(C['T_CNT'], fr)

                # reps = 2^shift
                def paso_rep():
                    self.restar_const(C['T_CNT'], 1)
                    self.doble(C['T_REPS'])
                self.mientras(cond_rep, paso_rep)
                self.poner(C['T_J'], 0)

                def cond_j(fj):
                    self.cond_lt_err(C['T_J'], C['T_NL'], fj)

                def paso_j():
                    self.copiar(C['T_TMP2'], C['T_256'])
                    self.sumar(C['T_TMP2'], C['T_K'])
                    self.sumar(C['T_TMP2'], C['T_J'])
                    self.leer_arr('TL_VAL', C['T_TMP2'], C['T_SYM'])
                    self.copiar(C['T_CODEJ'], C['T_CODE'])
                    self.sumar(C['T_CODEJ'], C['T_J'])
                    self.copiar(C['T_CNT'], C['T_SHIFT'])

                    def cond_sh(fs):
                        self.no_cero(C['T_CNT'], fs)

                    def paso_sh():
                        self.restar_const(C['T_CNT'], 1)
                        self.doble(C['T_CODEJ'])
                    self.mientras(cond_sh, paso_sh)
                    self.poner(C['T_R'], 0)

                    def cond_r(fr):
                        self.cond_lt_err(C['T_R'], C['T_REPS'], fr)

                    def paso_r():
                        self.copiar(C['T_TMP2'], C['T_256'])
                        self.sumar(C['T_TMP2'], C['T_CODEJ'])
                        self.sumar(C['T_TMP2'], C['T_R'])
                        self.escribir_arr('TL_LUTLEN', C['T_TMP2'], C['T_L'])
                        self.escribir_arr('TL_LUTSYM', C['T_TMP2'], C['T_SYM'])
                        self.sumar_const(C['T_R'], 1)
                    self.mientras(cond_r, paso_r)
                    self.sumar_const(C['T_J'], 1)
                self.mientras(cond_j, paso_j)
            self.si(C['X9'], rellenar)
            self.sumar(C['T_CODE'], C['T_NL'])
            self.doble(C['T_CODE'])
            self.sumar(C['T_K'], C['T_NL'])
            self.sumar_const(C['T_L'], 1)
        self.mientras(cond_l, paso_l)

    def huff_decodificar(self, t_cell, sym_out):
        """Decodifica un símbolo de la tabla t (0..7): LUT 8 bits + lento."""
        C = self.C
        self.copiar(C['HT'], t_cell)
        self.peek8(C['HIDX'])
        # base = t*256 + peek
        self.copiar(C['H_BASE'], C['HT'])
        for _ in range(8):
            self.doble(C['H_BASE'])
        self.sumar(C['H_BASE'], C['HIDX'])
        self.leer_arr('TL_LUTLEN', C['H_BASE'], C['HLEN'])
        f_fast = C['X0']
        # not_fast = 1 si HLEN == 0

        def rama_lenta():
            # H_C = t*17
            self.copiar(C['H_C'], C['HT'])
            for _ in range(4):
                self.doble(C['H_C'])
            self.sumar(C['H_C'], C['HT'])
            self.poner(C['NEED'], 1)
            self.poner(C['HCODE'], 0)
            self.poner(C['H_L'], 1)
            self.poner(C['H_FOUND'], 0)

            def cond_l(f):
                self.es_cero(C['H_FOUND'], f)
                # l <= 16  <=>  l < 17
                self.poner(C['X1'], 17)
                self.lt(C['H_L'], C['X1'], C['CND0'])
                self.y_logico(f, C['CND0'], C['CND1'])
                self.es_cero(C['ERR'], C['CND2'])
                self.y_logico(C['CND1'], C['CND2'], f)
                # evitar que si() de y_logico haya tocado f: ya está.

            def paso_l():
                self.asegurar(C['NEED'])
                self.poner(C['BIT_IDX'], 0)
                self.leer_arr('BITS', C['BIT_IDX'], C['BIT_TMP'])
                self.consumir(C['NEED'])
                self.doble(C['HCODE'])
                self.sumar(C['HCODE'], C['BIT_TMP'])
                # indice t*17 + l
                self.copiar(C['H_TMP'], C['H_C'])
                self.sumar(C['H_TMP'], C['H_L'])
                self.leer_arr('TL_FIRST', C['H_TMP'], C['HS_FIRST'])
                self.leer_arr('TL_NEXT', C['H_TMP'], C['HS_NEXT'])
                self.leer_arr('TL_VBASE', C['H_TMP'], C['HS_VB'])
                # ge = not (code < first)
                self.lt(C['HCODE'], C['HS_FIRST'], C['X2'])
                self.es_cero(C['X2'], C['HS_GE'])
                # le = code < next
                self.lt(C['HCODE'], C['HS_NEXT'], C['HS_LE'])
                self.y_logico(C['HS_GE'], C['HS_LE'], C['X3'])

                def encontrado():
                    self.poner(C['H_FOUND'], 1)
                    # idx = base + vb + code - first
                    self.copiar(C['H_IDX'], C['H_BASE'])
                    self.sumar(C['H_IDX'], C['HS_VB'])
                    self.sumar(C['H_IDX'], C['HCODE'])
                    self.restar(C['H_IDX'], C['HS_FIRST'])
                    self.leer_arr('TL_VAL', C['H_IDX'], sym_out)
                self.si(C['X3'], encontrado)
                self.sumar_const(C['H_L'], 1)
            self.mientras(cond_l, paso_l)

        def rama_rapida():
            self.leer_arr('TL_LUTSYM', C['H_BASE'], sym_out)
            self.consumir(C['HLEN'])

        # ramificar: si HLEN != 0 rápida, si no lenta
        f_es_cero = C['X1']
        self.es_cero(C['HLEN'], f_es_cero)
        self.si_celda(f_es_cero, rama_lenta, rama_rapida)

    # --- cabecera JPEG -----------------------------------------------------

    def cond_lt_err(self, a, b, f):
        C = self.C
        self.lt(a, b, C['CND0'])
        self.es_cero(C['ERR'], C['CND2'])
        self.y_logico(C['CND0'], C['CND2'], C['CND1'])
        self.copiar(f, C['CND1'])

    def cond_lt(self, a, b, f):
        self.lt(a, b, f)

    def err_si(self, cond, code):
        """Si cond != 0: ERR = code."""
        self.si(cond, lambda: self.poner(self.C['ERR'], code))

    def err_si_distinto(self, a, val, code):
        C = self.C
        self.igual_const(a, val, C['X40'])
        self.es_cero(C['X40'], C['X41'])
        self.err_si(C['X41'], code)

    def iniciar_segmento(self):
        """Lee la longitud (2 bytes) y fija SEG_FIN = POS_final."""
        C = self.C
        self.cab_u16(C['VAL_A'])
        self.poner(C['X0'], 2)
        self.lt(C['VAL_A'], C['X0'], C['X1'])  # L < 2 ?

        def malo():
            self.poner(C['ERR'], JERR_FORMATO)
            self.copiar(C['SEG_FIN'], C['POS'])

        def bueno():
            self.copiar(C['SEG_FIN'], C['POS'])
            self.sumar(C['SEG_FIN'], C['VAL_A'])
            self.restar_const(C['SEG_FIN'], 2)
            self.lt(self.src_len, C['SEG_FIN'], C['X2'])
            self.si(C['X2'], lambda: (
                self.poner(C['ERR'], JERR_TRUNCADO),
                self.copiar(C['SEG_FIN'], C['POS'])))
        self.si_celda(C['X1'], malo, bueno)

    def saltar_segmento(self):
        """Avanza POS a SEG_FIN (para marcadores no usados)."""
        C = self.C
        self.lt(C['POS'], C['SEG_FIN'], C['X0'])
        self.si(C['X0'], lambda: self.copiar(C['POS'], C['SEG_FIN']))

    def parse_sof(self):
        C = self.C
        self.iniciar_segmento()
        self.cab_byte(C['PREC'])
        self.cab_u16(C['H_STREAM'])
        self.cab_u16(C['W_STREAM'])
        self.cab_byte(C['NF_STREAM'])
        self.err_si_distinto(C['PREC'], 8, JERR_NO_SOPORTADO)
        self.poner(C['X0'], self.C['_ancho'])
        self.igual_celda(C['W_STREAM'], C['X0'], C['X1'])
        self.es_cero(C['X1'], C['X2'])
        self.err_si(C['X2'], JERR_GEOMETRIA)
        self.poner(C['X0'], self.C['_alto'])
        self.igual_celda(C['H_STREAM'], C['X0'], C['X1'])
        self.es_cero(C['X1'], C['X2'])
        self.err_si(C['X2'], JERR_GEOMETRIA)
        self.err_si_distinto(C['NF_STREAM'], self.C['_ncomp'], JERR_GEOMETRIA)
        for i, (hi, vi) in enumerate(self.C['_componentes']):
            self.cab_byte(C['SOFID%d' % i])
            self.cab_byte(C['BYTE_A'])
            self.div16(C['TC'], C['TH'], C['BYTE_A'])
            self.copiar(C['SOFH%d' % i], C['TC'])
            self.copiar(C['SOFV%d' % i], C['TH'])
            self.err_si_distinto(C['TC'], hi, JERR_GEOMETRIA)
            self.err_si_distinto(C['TH'], vi, JERR_GEOMETRIA)
            self.cab_byte(C['BYTE_A'])
            self.copiar(C['SOFTQ%d' % i], C['BYTE_A'])
            self.poner(C['X0'], 4)
            self.lt(C['BYTE_A'], C['X0'], C['X1'])
            self.es_cero(C['X1'], C['X2'])
            self.err_si(C['X2'], JERR_NO_SOPORTADO)
        self.poner(C['SOF_VISTO'], 1)

    def parse_dqt(self):
        C = self.C
        self.iniciar_segmento()

        def cond(f):
            self.cond_lt_err(C['POS'], C['SEG_FIN'], f)

        def paso():
            self.cab_byte(C['VAL_B'])
            self.div16(C['PQ'], C['TQ'], C['VAL_B'])
            # pq < 2 y tq < 4
            self.poner(C['X0'], 2)
            self.lt(C['PQ'], C['X0'], C['X1'])
            self.poner(C['X0'], 4)
            self.lt(C['TQ'], C['X0'], C['X2'])
            self.y_logico(C['X1'], C['X2'], C['X3'])
            self.es_cero(C['X3'], C['X4'])
            self.err_si(C['X4'], JERR_FORMATO)
            # 64 valores
            self.poner(C['T_J'], 0)
            self.poner(C['T_R'], 64)

            def cond_k(fk):
                self.cond_lt_err(C['T_J'], C['T_R'], fk)

            def paso_k():
                self.igual_const(C['PQ'], 0, C['X5'])

                def ocho():
                    self.cab_byte(C['VAL_C'])

                def dieciseis():
                    self.cab_u16(C['VAL_C'])
                self.si_celda(C['X5'], ocho, dieciseis)
                # val != 0
                self.es_cero(C['VAL_C'], C['X6'])
                self.err_si(C['X6'], JERR_FORMATO)
                # nat = ZIG[k]
                self.leer_arr('ZIG', C['T_J'], C['VAL_D'])
                # idx = tq*64 + nat
                self.copiar(C['VAL_E'], C['TQ'])
                for _ in range(6):
                    self.doble(C['VAL_E'])
                self.sumar(C['VAL_E'], C['VAL_D'])
                self.escribir_arr('QT', C['VAL_E'], C['VAL_C'])
                self.sumar_const(C['T_J'], 1)
            self.mientras(cond_k, paso_k)
        self.mientras(cond, paso)

    def div16(self, outq, outr, valor):
        """outq = valor // 16, outr = valor % 16; conserva valor."""
        C = self.C
        self.copiar(C['DIV_V'], valor)
        self.poner(C['DIV_Q'], 0)
        self.poner(C['DIV_C'], 16)

        def recomputar(f):
            # seguir mientras DIV_V >= 16  <=> no (DIV_V < 16)
            self.lt(C['DIV_V'], C['DIV_C'], C['DIV_F'])
            self.es_cero(C['DIV_F'], f)

        def paso():
            self.restar_const(C['DIV_V'], 16)
            self.sumar_const(C['DIV_Q'], 1)
        self.mientras(recomputar, paso)
        self.copiar(outq, C['DIV_Q'])
        self.copiar(outr, C['DIV_V'])

    def parse_dht(self):
        C = self.C
        self.iniciar_segmento()

        def cond(f):
            self.cond_lt_err(C['POS'], C['SEG_FIN'], f)

        def paso():
            self.cab_byte(C['VAL_B'])
            self.div16(C['TC'], C['TH'], C['VAL_B'])
            # tc < 2 y th < 4 (ids 0..3 para DC y AC)
            self.poner(C['X0'], 2)
            self.lt(C['TC'], C['X0'], C['X1'])
            self.poner(C['X0'], 4)
            self.lt(C['TH'], C['X0'], C['X2'])
            self.y_logico(C['X1'], C['X2'], C['X3'])
            self.es_cero(C['X3'], C['X4'])
            self.err_si(C['X4'], JERR_NO_SOPORTADO)
            # t = tc*4 + th (0..7)
            self.copiar(C['T_IDX'], C['TC'])
            self.doble(C['T_IDX'])
            self.doble(C['T_IDX'])
            self.sumar(C['T_IDX'], C['TH'])
            # T_16 = t*16 ; T_256 = t*256
            self.copiar(C['T_16'], C['T_IDX'])
            for _ in range(4):
                self.doble(C['T_16'])
            self.copiar(C['T_256'], C['T_IDX'])
            for _ in range(8):
                self.doble(C['T_256'])
            # 16 cuentas + suma
            self.poner(C['T_J'], 0)
            for l in range(16):
                self.cab_byte(C['VAL_C'])
                self.copiar(C['T_TMP'], C['T_16'])
                if l:
                    self.sumar_const(C['T_TMP'], l)
                self.escribir_arr('TL_COUNTS', C['T_TMP'], C['VAL_C'])
                self.sumar(C['T_J'], C['VAL_C'])
            # n entre 1 y 256
            self.es_cero(C['T_J'], C['X5'])
            self.err_si(C['X5'], JERR_FORMATO)
            self.poner(C['T_R'], 256)
            self.lt(C['T_R'], C['T_J'], C['X6'])
            self.si(C['X6'], lambda: (
                self.poner(C['ERR'], JERR_FORMATO),
                self.poner(C['T_J'], 0)))
            # n símbolos
            self.poner(C['T_K'], 0)

            def cond_sym(fk):
                self.cond_lt_err(C['T_K'], C['T_J'], fk)

            def paso_sym():
                self.cab_byte(C['VAL_C'])
                self.copiar(C['T_TMP'], C['T_256'])
                self.sumar(C['T_TMP'], C['T_K'])
                self.escribir_arr('TL_VAL', C['T_TMP'], C['VAL_C'])
                self.sumar_const(C['T_K'], 1)
            self.mientras(cond_sym, paso_sym)
            self.construir_tabla(C['T_IDX'])
        self.mientras(cond, paso)

    def parse_dri(self):
        C = self.C
        self.iniciar_segmento()
        self.cab_u16(C['DRI'])

    def parse_sos(self):
        C = self.C
        self.iniciar_segmento()
        self.cab_byte(C['NS'])
        # NS debe ser 1..ncomp
        self.poner(C['X0'], 1)
        self.lt(C['NS'], C['X0'], C['X1'])
        self.si(C['X1'], lambda: self.poner(C['ERR'], JERR_FORMATO))
        self.poner(C['X0'], C['_ncomp'] + 1)
        self.lt(C['X0'], C['NS'], C['X1'])
        self.si(C['X1'], lambda: self.poner(C['ERR'], JERR_FORMATO))
        self.copiar(C['SCAN_NS'], C['NS'])
        # Rama A: NS == ncomp (interleaved completo, orden SOF)
        # Rama B: NS == 1 (no interleaved, un componente cualquiera)
        def leer_selector(dst_c):
            # lee BYTE_A = td<<4 | ta, valida td,ta < 4 y guarda STD/STA/STQ
            self.cab_byte(C['BYTE_A'])
            self.div16(C['TC'], C['TH'], C['BYTE_A'])
            self.poner(C['X0'], 4)
            self.lt(C['TC'], C['X0'], C['X1'])
            self.lt(C['TH'], C['X0'], C['X2'])
            self.y_logico(C['X1'], C['X2'], C['X3'])
            self.es_cero(C['X3'], C['X4'])
            self.err_si(C['X4'], JERR_NO_SOPORTADO)
            self.copiar(C['STD%d' % dst_c], C['TC'])
            self.copiar(C['STA%d' % dst_c], C['TH'])
            self.copiar(C['STQ%d' % dst_c], C['SOFTQ%d' % dst_c])

        def rama_full():
            for i in range(self.C['_ncomp']):
                self.cab_byte(C['SCID%d' % i])
                self.igual_celda(C['SCID%d' % i], C['SOFID%d' % i], C['X0'])
                self.es_cero(C['X0'], C['X1'])
                self.err_si(C['X1'], JERR_NO_SOPORTADO)
                leer_selector(i)

        def rama_uno():
            self.cab_byte(C['SCID0'])
            leer_selector(0)
            # localizar componente por id y copiar tabla a STD[c]/STA[c]
            self.poner(C['SCAN_C'], 0)
            self.poner(C['X0'], 0)
            for c in range(self.C['_ncomp']):
                self.igual_celda(C['SCID0'], C['SOFID%d' % c], C['X5'])
                def fijar(c=c):
                    self.poner(C['SCAN_C'], c)
                    if c:
                        self.copiar(C['STD%d' % c], C['TC'])
                        self.copiar(C['STA%d' % c], C['TH'])
                    self.copiar(C['STQ%d' % c], C['SOFTQ%d' % c])
                self.si(C['X5'], fijar)
                self.sumar(C['X0'], C['X5'])  # X0 cuenta coincidencias
            # si ninguna componente coincide -> no soportado
            self.es_cero(C['X0'], C['X1'])
            self.err_si(C['X1'], JERR_NO_SOPORTADO)
            # normalizar STD0/STA0/STQ0 a las del componente elegido: ya se
            # copiaron a su ranura; para ncomp==1 coinciden.
            if self.C['_ncomp'] == 1:
                self.poner(C['SCAN_C'], 0)

        # Branch by flag (NS == ncomp) computed in X6
        self.poner(C['X0'], self.C['_ncomp'])
        self.igual_celda(C['NS'], C['X0'], C['X6'])
        self.si_celda(C['X6'], rama_full, rama_uno)
        self.cab_byte(C['SS'])
        self.cab_byte(C['SE'])
        self.cab_byte(C['AHAL'])
        self.div16(C['TC'], C['TH'], C['AHAL'])
        self.copiar(C['SCAN_SS'], C['SS'])
        self.copiar(C['SCAN_SE'], C['SE'])
        self.copiar(C['SCAN_AH'], C['TC'])
        self.copiar(C['SCAN_AL'], C['TH'])
        # Baseline: Ss=0, Se=63, Ah=Al=0. (SOF2 se rechaza al parsear SOF.)
        self.err_si_distinto(C['SS'], 0, JERR_NO_SOPORTADO)
        self.err_si_distinto(C['SE'], 63, JERR_NO_SOPORTADO)
        self.err_si_distinto(C['AHAL'], 0, JERR_NO_SOPORTADO)
        # BPOS = SEG_FIN ; consumir resto de cabecera de pasada
        self.copiar(C['BPOS'], C['SEG_FIN'])
        self.copiar(C['POS'], C['SEG_FIN'])
        self.poner(C['NBITS'], 0)
        self.poner(C['HAY_MARCA'], 0)
        self.poner(C['MARCA_ENT'], 0)
        self.poner(C['SOS_VISTO'], 1)
        self.poner(C['SCAN_VISTO'], 1)
        self.poner(C['DO_DECODE'], 1)

    def post_scan_marcador(self):
        """Tras una pasada: alinea y deja el siguiente marcador en PEND_MARCA."""
        C = self.C
        self.poner(C['NBITS'], 0)
        self.poner(C['PEND_MARCA'], 0)

        def buscar():
            # while ERR==0 and PEND_MARCA==0 and FIN==0:
            def cond(f):
                self.es_cero(C['ERR'], C['ZFA'])
                self.es_cero(C['PEND_MARCA'], C['ZFB'])
                self.y_logico(C['ZFA'], C['ZFB'], f)
            def paso():
                self.leer_pos(C['BPOS'], C['ZCHK'])
                self.igual_const(C['ZCHK'], 0xFF, C['ZFC'])
                def tras_ff():
                    self.copiar(C['ZFD'], C['ZCHK'])
                    self.poner(C['ZFE'], 1)
                    # saltar rellenos FF
                    def cond_ff(f):
                        self.igual_const(C['ZFD'], 0xFF, f)
                    def paso_ff():
                        self.leer_pos(C['BPOS'], C['ZFD'])
                    self.mientras(cond_ff, paso_ff)
                    self.igual_const(C['ZFD'], 0, C['ZFF'])
                    # si 00, seguir buscando; si no, es marcador
                    def es_cero_ff():
                        pass
                    def es_marca():
                        self.copiar(C['PEND_MARCA'], C['ZFD'])
                    self.si_celda(C['ZFF'], es_cero_ff, es_marca)
                self.si(C['ZFC'], tras_ff)
            self.mientras(cond, paso)
        self.si_celda(C['HAY_MARCA'], lambda: (
            self.copiar(C['PEND_MARCA'], C['MARCA_ENT']),
            self.poner(C['HAY_MARCA'], 0)), buscar)
        # POS queda tras el código del marcador para que el parser lea su
        # longitud (o lo trate sin longitud si es EOI/RST).
        self.copiar(C['POS'], C['BPOS'])

    def emitir_soi(self):
        C = self.C
        self.cab_byte(C['BYTE_A'])
        self.cab_byte(C['BYTE_B'])
        self.err_si_distinto(C['BYTE_A'], 0xFF, JERR_FORMATO)
        self.err_si_distinto(C['BYTE_B'], 0xD8, JERR_FORMATO)
        self.poner(C['FIN'], 0)
        self.poner(C['DO_DECODE'], 0)
        self.poner(C['SOS_VISTO'], 0)
        self.poner(C['SOF_VISTO'], 0)
        self.poner(C['DRI'], 0)
        self.poner(C['ERR'], 0)

    def parse_bucle_cabecera(self):
        C = self.C
        # while ERR==0 and FIN==0 and DO_DECODE==0:
        def recomputar(f):
            self.es_cero(C['ERR'], C['CND0'])
            self.es_cero(C['FIN'], C['CND1'])
            self.es_cero(C['DO_DECODE'], C['CND2'])
            self.y_logico(C['CND0'], C['CND1'], f)
            # f = f && CND2; y_logico no admite salida alias de entrada
            self.y_logico(f, C['CND2'], C['X0'])
            self.copiar(f, C['X0'])

        def paso():
            # leer marcador FF xx saltando rellenos FF, o usar el pendiente
            # que dejó la pasada anterior (post_scan_marcador).
            self.es_cero(C['PEND_MARCA'], C['ZFN'])
            def leer_nuevo():
                self.cab_byte(C['BYTE_A'])
                self.err_si_distinto(C['BYTE_A'], 0xFF, JERR_FORMATO)
                self.cab_byte(C['BYTE_B'])

                def cond_ff(f):
                    self.igual_const(C['BYTE_B'], 0xFF, f)

                def paso_ff():
                    self.cab_byte(C['BYTE_B'])
                self.mientras(cond_ff, paso_ff)
                self.copiar(C['MARKER'], C['BYTE_B'])
            def usar_pendiente():
                self.copiar(C['MARKER'], C['PEND_MARCA'])
                self.poner(C['PEND_MARCA'], 0)
            self.si_celda(C['ZFN'], leer_nuevo, usar_pendiente)
            self.poner(C['RECONOCIDO'], 0)
            # Despacho por marcador
            for m, cuerpo in self._cuerpos_marcador():
                self.igual_const(C['MARKER'], m, C['M_TEST'])
                def hacer(cuerpo=cuerpo):
                    self.poner(C['RECONOCIDO'], 1)
                    cuerpo()
                self.si(C['M_TEST'], hacer)
            # rangos APPn / COM
            def rango_app():
                self.poner(C['RECONOCIDO'], 1)
                self.saltar_segmento()
            # se emiten aparte para no repetir código 16 veces
            self.poner(C['X0'], 0)
            self.lt(C['MARKER'], C['X0'], C['X1'])  # nunca
            # APPn: E0 <= M <= EF
            self.poner(C['X0'], 0xE0)
            self.lt(C['MARKER'], C['X0'], C['X1'])  # M < E0
            self.es_cero(C['X1'], C['X2'])           # M >= E0
            self.poner(C['X0'], 0xF0)
            self.lt(C['MARKER'], C['X0'], C['X3'])  # M < F0
            self.y_logico(C['X2'], C['X3'], C['X4'])
            self.poner(C['M_TEST'], 0)
            def app_si():
                self.poner(C['RECONOCIDO'], 1)
                self.iniciar_segmento()
                self.saltar_segmento()
            self.si_celda(C['X4'], app_si, lambda: None)
            # COM FE
            self.igual_const(C['MARKER'], 0xFE, C['M_TEST'])
            def com_si():
                self.poner(C['RECONOCIDO'], 1)
                self.iniciar_segmento()
                self.saltar_segmento()
            self.si(C['M_TEST'], com_si)
            # Marcador desconocido -> no soportado
            self.es_cero(C['RECONOCIDO'], C['X5'])
            self.err_si(C['X5'], JERR_NO_SOPORTADO)
        self.mientras(recomputar, paso)

    def _cuerpos_marcador(self):
        C = self.C

        def sof():
            self.parse_sof()

        def dqt():
            self.parse_dqt()

        def dht():
            self.parse_dht()

        def dri():
            self.parse_dri()

        def sos():
            self.parse_sos()

        def eoi():
            self.poner(C['FIN'], 1)

        def no_soportado():
            self.poner(C['ERR'], JERR_NO_SOPORTADO)
            self.poner(C['FIN'], 1)

        return [
            (0xC0, sof), (0xC1, sof),
            (0xDB, dqt), (0xC4, dht), (0xDD, dri), (0xDA, sos),
            (0xD9, eoi),
            (0xC2, no_soportado), (0xC3, no_soportado),
            (0xC5, no_soportado), (0xC6, no_soportado),
            (0xC7, no_soportado), (0xC9, no_soportado),
            (0xCA, no_soportado), (0xCB, no_soportado),
            (0xCC, no_soportado), (0xCD, no_soportado),
            (0xCE, no_soportado), (0xCF, no_soportado),
        ]

    # --- decodificación de la pasada --------------------------------------

    def mul_const(self, dst, src, k):
        """dst = src * k (k constante Python >= 0); conserva src."""
        C = self.C
        self.poner(dst, 0)
        if k == 0:
            return
        if k == 1:
            self.copiar(dst, src)
            return
        self.copiar(C['X30'], src)
        bits = bin(k)[2:][::-1]
        for idx, bit in enumerate(bits):
            if bit == '1':
                self.sumar(dst, C['X30'])
            if idx != len(bits) - 1:
                self.doble(C['X30'])

    def sumar_pred(self, c):
        """Suma el DC diferencial (DC_MAG, DC_SGN) al predictor c."""
        C = self.C
        PM = C['PM%d' % c]
        PS = C['PS%d' % c]
        self.es_cero(C['DC_MAG'], C['X10'])  # X10=1 si diff==0

        def pred_cero():
            self.copiar(PM, C['DC_MAG'])
            self.copiar(PS, C['DC_SGN'])

        def pred_nocero():
            self.igual_celda(PS, C['DC_SGN'], C['X12'])

            def mismo():
                self.sumar(PM, C['DC_MAG'])

            def distinto():
                self.lt(PM, C['DC_MAG'], C['X13'])   # pmag < dmag
                self.lt(C['DC_MAG'], PM, C['X14'])   # dmag < pmag

                def mayor_pm():
                    self.restar(PM, C['DC_MAG'])

                def menor_pm():
                    self.copiar(C['X15'], C['DC_MAG'])
                    self.restar(C['X15'], PM)
                    self.copiar(PM, C['X15'])
                    self.copiar(PS, C['DC_SGN'])
                self.si(C['X14'], mayor_pm)
                self.si(C['X13'], menor_pm)
                self.es_cero(C['X13'], C['X16'])
                self.es_cero(C['X14'], C['X17'])
                self.y_logico(C['X16'], C['X17'], C['X18'])
                self.si(C['X18'], lambda: (self.poner(PM, 0),
                                           self.poner(PS, 0)))
            self.si_celda(C['X12'], mismo, distinto)

        def dif_no_cero():
            self.es_cero(PM, C['X11'])
            self.si_celda(C['X11'], pred_cero, pred_nocero)
        self.si_celda(C['X10'], lambda: None, dif_no_cero)

    def extender(self):
        """A partir de DC_S (categoría) y DC_VAL (bits crudos), deja
        DC_MAG y DC_SGN con el valor extendido."""
        C = self.C
        self.poner(C['DC_MAG'], 0)
        self.poner(C['DC_SGN'], 0)
        self.es_cero(C['DC_S'], C['X20'])  # s==0 ?

        def no_cero():
            self.leer_arr('POW2', C['DC_S'], C['DC_POW'])
            self.copiar(C['X21'], C['DC_S'])
            self.restar_const(C['X21'], 1)
            self.leer_arr('POW2', C['X21'], C['DC_TMP'])
            # v < 2^(s-1) ?
            self.lt(C['DC_VAL'], C['DC_TMP'], C['X22'])

            def negativo():
                self.copiar(C['DC_MAG'], C['DC_POW'])
                self.restar_const(C['DC_MAG'], 1)
                self.restar(C['DC_MAG'], C['DC_VAL'])
                self.poner(C['DC_SGN'], 1)

            def positivo():
                self.copiar(C['DC_MAG'], C['DC_VAL'])
            self.si_celda(C['X22'], negativo, positivo)
        self.si_celda(C['X20'], lambda: None, no_cero)

    def decodificar_bloque(self, c, hc, vc, pw, ph, mcu_cols, mcu_rows):
        """Decodifica un bloque DC-only y lo pinta en PL{c}."""
        C = self.C
        M = C['_escala']
        # BX/BY vienen fijos del bucle de bloques de decode_scan.
        # DC: símbolo de categoría en tabla STD{c}
        self.huff_decodificar(C['STD%d' % c], C['DC_SYM'])
        self.copiar(C['DC_S'], C['DC_SYM'])
        # validar s < 12
        self.poner(C['X0'], 12)
        self.lt(C['DC_S'], C['X0'], C['X1'])
        def s_malo():
            self.poner(C['DC_S'], 0)
            self.poner(C['ERR'], JERR_FORMATO)
        self.si_celda(C['X1'], lambda: None, s_malo)
        self.get_bits(C['DC_S'], C['DC_VAL'])
        self.extender()
        self.sumar_pred(c)
        # q0 = QT[STQ{c}*64]
        self.copiar(C['DC_TMP'], C['STQ%d' % c])
        for _ in range(6):
            self.doble(C['DC_TMP'])
        self.leer_arr('QT', C['DC_TMP'], C['DC_Q'])
        # DC_PROD = PM{c} * q0
        self.poner(C['DC_PROD'], 0)
        self.copiar(C['DC_TMP'], C['DC_Q'])
        PM = C['PM%d' % c]
        PS = C['PS%d' % c]

        def prod_loop():
            self.b.sub(C['DC_TMP'], 1)
            self.sumar(C['DC_PROD'], PM)
        self.b.while_(C['DC_TMP'], prod_loop)
        # descale(dc, 3) + 128 con redondeo
        self.copiar(C['DC_T'], C['DC_PROD'])
        self.sumar_const(C['DC_T'], 4)
        self.si(PS, lambda: self.restar_const(C['DC_T'], 1))
        # q = DC_T // 8
        self.poner(C['DC_Q'], 0)
        self.poner(C['X2'], 8)

        def recomputar_q(f):
            self.lt(C['DC_T'], C['X2'], C['DC_NEG'])
            self.es_cero(C['DC_NEG'], f)

        def paso_q():
            self.restar_const(C['DC_T'], 8)
            self.sumar_const(C['DC_Q'], 1)
        self.mientras(recomputar_q, paso_q)
        # DC_SAMP: positivo 128+q (clamp 255) ; negativo 128-q (clamp 0)
        self.copiar(C['DC_SAMP'], C['DC_Q'])

        def clamp_pos():
            self.sumar_const(C['DC_SAMP'], 128)
            self.poner(C['X3'], 255)
            self.lt(C['X3'], C['DC_SAMP'], C['X4'])
            self.si(C['X4'], lambda: self.copiar(C['DC_SAMP'], C['X3']))

        def neg_muestra():
            self.poner(C['X3'], 128)
            self.lt(C['DC_Q'], C['X3'], C['X4'])  # q < 128
            def menor():
                self.poner(C['DC_SAMP'], 128)
                self.restar(C['DC_SAMP'], C['DC_Q'])
            def mayor_igual():
                self.poner(C['DC_SAMP'], 0)
            self.si_celda(C['X4'], menor, mayor_igual)
        self.si_celda(PS, neg_muestra, clamp_pos)
        # --- recorrido de coeficientes AC: tabla 4 + STA[c] (clase AC)
        self.copiar(C['AC_T'], C['STA%d' % c])
        self.sumar_const(C['AC_T'], 4)
        self.poner(C['AC_K'], 1)
        self.poner(C['AC_EOF'], 0)
        self.poner(C['X40'], 0)
        ZHAS = C['ZHAS']
        if M > 1:
            self.poner(ZHAS, 0)
            def limpiar_coefs():
                self.poner(C['X0'], 0)
                self.escribir_arr('CMAG', C['ZIDX'], C['X0'])
                self.escribir_arr('CSGN', C['ZIDX'], C['X0'])
            self.para(C['ZIDX'], 64, limpiar_coefs)
            # coeficiente DC dequantizado (natural 0)
            self.poner(C['ZT0'], 0)
            self.escribir_arr('CMAG', C['ZT0'], C['DC_PROD'])
            self.escribir_arr('CSGN', C['ZT0'], PS)

        def cond_ac(f):
            # (k < 64) && (EOF == 0) && (ERR == 0)
            self.poner(C['X43'], 64)
            self.lt(C['AC_K'], C['X43'], C['X10'])
            self.es_cero(C['AC_EOF'], C['X12'])
            self.y_logico(C['X10'], C['X12'], C['X13'])
            self.es_cero(C['ERR'], C['X14'])
            self.y_logico(C['X13'], C['X14'], f)

        def s_cero():
            self.es_cero(C['AC_R'], C['X21'])

            def r_cero():
                self.poner(C['AC_EOF'], 1)

            def r_no_cero():
                self.igual_const(C['AC_R'], 15, C['X22'])

                def zrl():
                    self.sumar_const(C['AC_K'], 16)
                    self.poner(C['X43'], 64)
                    self.lt(C['X43'], C['AC_K'], C['X24'])
                    def fuera():
                        self.poner(C['ERR'], JERR_FORMATO)
                        self.poner(C['AC_EOF'], 1)
                    self.si(C['X24'], fuera)

                def invalido():
                    self.poner(C['ERR'], JERR_FORMATO)
                    self.poner(C['AC_EOF'], 1)
                self.si_celda(C['X22'], zrl, invalido)
            self.si_celda(C['X21'], r_cero, r_no_cero)

        def s_no_cero():
            self.sumar(C['AC_K'], C['AC_R'])
            self.poner(C['X43'], 64)
            self.lt(C['AC_K'], C['X43'], C['X24'])

            def k_malo():
                self.poner(C['ERR'], JERR_FORMATO)
                self.poner(C['AC_EOF'], 1)

            def k_ok():
                self.poner(C['X43'], 11)
                self.lt(C['AC_S'], C['X43'], C['X25'])

                def s_malo():
                    self.poner(C['ERR'], JERR_FORMATO)
                    self.poner(C['AC_EOF'], 1)

                def s_ok():
                    if M == 1:
                        self.get_bits(C['AC_S'], C['AC_V'])
                        self.sumar_const(C['AC_K'], 1)
                    else:
                        # AC no nulo: extender, dequantizar y guardar en
                        # CMAG/CSGN[natural] en signo-magnitud.
                        self.get_bits(C['AC_S'], C['AC_V'])
                        self.copiar(C['DC_S'], C['AC_S'])
                        self.copiar(C['DC_VAL'], C['AC_V'])
                        self.extender()
                        self.leer_arr('ZIG', C['AC_K'], C['ZT0'])
                        self.copiar(C['ZT1'], C['STQ%d' % c])
                        for _ in range(6):
                            self.doble(C['ZT1'])
                        self.sumar(C['ZT1'], C['ZT0'])
                        self.leer_arr('QT', C['ZT1'], C['ZQ'])
                        self.poner(C['TMP_B'], 0)
                        self.sm_mul_var(C['DC_PROD'], C['TMP_A'],
                                        C['DC_MAG'], C['DC_SGN'],
                                        C['ZQ'], C['TMP_B'])
                        self.escribir_arr('CMAG', C['ZT0'], C['DC_PROD'])
                        self.escribir_arr('CSGN', C['ZT0'], C['TMP_A'])
                        self.poner(ZHAS, 1)
                        self.sumar_const(C['AC_K'], 1)
                self.si_celda(C['X25'], s_ok, s_malo)
            self.si_celda(C['X24'], k_ok, k_malo)

        def paso_ac():
            self.huff_decodificar(C['AC_T'], C['AC_RS'])
            self.div16(C['AC_R'], C['AC_S'], C['AC_RS'])
            self.es_cero(C['AC_S'], C['X20'])
            self.si_celda(C['X20'], s_cero, s_no_cero)
        self.mientras(cond_ac, paso_ac)
        def escribir_plano():
            PL = 'PL%d' % c
            # base = (by*M)*pw + bx*M
            self.copiar(C['OUT_TM'], C['BY'])
            for _ in range(M.bit_length() - 1):
                self.doble(C['OUT_TM'])
            # OUT_TM = (by*M)*pw
            self.mul_const(C['X31'], C['OUT_TM'], pw)
            self.copiar(C['OUT_TM'], C['X31'])
            self.copiar(C['X32'], C['BX'])
            for _ in range(M.bit_length() - 1):
                self.doble(C['X32'])
            self.sumar(C['OUT_TM'], C['X32'])
            # filas yy
            self.poner(C['OUT_ROW'], 0)
            self.poner(C['OUT_COL'], 0)
            self.poner(C['X33'], M)
            self.copiar(C['X34'], C['OUT_TM'])  # row_start

            def cond_yy(f):
                self.lt(C['OUT_ROW'], C['X33'], f)

            def paso_yy():
                self.copiar(C['X35'], C['X34'])
                self.poner(C['OUT_COL'], 0)

                def cond_xx(fx):
                    self.lt(C['OUT_COL'], C['X33'], fx)

                def paso_xx():
                    self.escribir_arr(PL, C['X35'], C['DC_SAMP'])
                    self.sumar_const(C['X35'], 1)
                    self.sumar_const(C['OUT_COL'], 1)
                self.mientras(cond_xx, paso_xx)
                self.sumar_const(C['X34'], pw)
                self.sumar_const(C['OUT_ROW'], 1)
            self.mientras(cond_yy, paso_yy)


        def escribir_plano_ac():
            if M == 8:
                self.idct_llm_bloque(c)
            else:
                self.idct_reducida_bloque(c, M)

        def cuerpo_escritura():
            if M == 1:
                escribir_plano()
            else:
                self.es_cero(C['ZHAS'], C['ZFL'])
                self.si_celda(C['ZFL'], escribir_plano, escribir_plano_ac)

        f_ok = C['X46']
        self.es_cero(C['ERR'], C['X45'])
        self.copiar(f_ok, C['X45'])
        self.b.if_(f_ok, cuerpo_escritura)

    def consumir_reinicio(self):
        C = self.C
        # alinear a byte
        self.poner(C['NBITS'], 0)
        # obtener el código de marcador: pendiente del lookahead o del stream
        self.poner(C['RSTBYTE'], 0)

        def desde_pendiente():
            self.copiar(C['RSTBYTE'], C['MARCA_ENT'])
            self.poner(C['HAY_MARCA'], 0)

        def desde_stream():
            self.leer_pos(C['BPOS'], C['RSTBYTE'])
            self.err_si_distinto(C['RSTBYTE'], 0xFF, JERR_FORMATO)
            self.leer_pos(C['BPOS'], C['RSTBYTE'])

            def cond_ff(f):
                self.igual_const(C['RSTBYTE'], 0xFF, f)

            def paso_ff():
                self.leer_pos(C['BPOS'], C['RSTBYTE'])
            self.mientras(cond_ff, paso_ff)
        self.si_celda(C['HAY_MARCA'], desde_pendiente, desde_stream)
        # RSTBYTE == 0xD0 + RSTESP
        self.poner(C['X0'], 0xD0)
        self.sumar(C['X0'], C['RSTESP'])
        self.igual_celda(C['RSTBYTE'], C['X0'], C['X1'])
        self.es_cero(C['X1'], C['X2'])
        self.err_si(C['X2'], JERR_FORMATO)
        self.sumar_const(C['RSTESP'], 1)
        self.poner(C['X0'], 8)
        self.igual_celda(C['RSTESP'], C['X0'], C['X1'])
        self.si(C['X1'], lambda: self.poner(C['RSTESP'], 0))
        for i in range(C['_ncomp']):
            self.poner(C['PM%d' % i], 0)
            self.poner(C['PS%d' % i], 0)

    def decode_scan(self):
        C = self.C
        M = C['_escala']
        comps = C['_componentes']
        dims = C['_dims']
        # estado de pasada
        self.poner(C['RSTESP'], 0)
        self.poner(C['RESTA'], 0)
        self.copiar(C['RESTA'], C['DRI'])
        self.poner(C['CUENTA'], 0)
        for i in range(C['_ncomp']):
            self.poner(C['PM%d' % i], 0)
            self.poner(C['PS%d' % i], 0)
        # SCAN_FULL = 1 si NS == ncomp (scan interleaved); si no, Ns==1
        self.igual_celda(C['SCAN_NS'], C['X40'], C['SCAN_FULL']) \
            if False else None
        self.poner(C['X40'], 0)
        self.copiar(C['X40'], C['X0'])
        # comparar SCAN_NS con _ncomp usando celdas (no constante grande)
        self.poner(C['SCAN_FULL'], 0)
        self.poner(C['ZINT'], self.C['_ncomp'])
        self.igual_celda(C['SCAN_NS'], C['ZINT'], C['SCAN_FULL'])
        # rejilla de MCUs: frame para interleaved; bloques reales del
        # componente elegido para no interleaved.
        self.poner(C['LIMY'], C['_mcu_rows'])
        self.poner(C['LIMX'], C['_mcu_cols'])

        def grid_single():
            for c, (bx_g, by_g) in enumerate(C['_bgrid']):
                self.igual_const(C['SCAN_C'], c, C['X40'])
                def fijar_grid(c=c, bx_g=bx_g, by_g=by_g):
                    self.poner(C['LIMX'], bx_g)
                    self.poner(C['LIMY'], by_g)
                self.si(C['X40'], fijar_grid)
        self.si_celda(C['SCAN_FULL'], lambda: None, grid_single)
        self.poner(C['MCUY'], 0)

        def cond_y(fy):
            self.cond_lt_err(C['MCUY'], C['LIMY'], fy)

        def paso_y():
            self.poner(C['MCUX'], 0)

            def cond_x(fx):
                self.cond_lt_err(C['MCUX'], C['LIMX'], fx)

            def paso_x():
                # restart entre intervalos
                def intentar_restart():
                    self.consumir_reinicio()
                    self.copiar(C['RESTA'], C['DRI'])
                self.es_cero(C['DRI'], C['X0'])  # DRI==0?
                def dri_no_cero():
                    self.es_cero(C['RESTA'], C['X1'])
                    self.es_cero(C['CUENTA'], C['X2'])
                    self.es_cero(C['X2'], C['X3'])  # cuenta !=0
                    self.y_logico(C['X1'], C['X3'], C['X4'])
                    self.si(C['X4'], intentar_restart)
                self.si_celda(C['X0'], lambda: None, dri_no_cero)
                # bloques de cada componente en orden de pasada
                for c, (hc, vc) in enumerate(comps):
                    pw = dims[c][0]
                    ph = dims[c][1]
                    self.poner(C['COMP_ON'], 0)
                    def full_case(hc=hc, vc=vc):
                        self.poner(C['COMP_ON'], 1)
                        self.poner(C['HCNT'], hc)
                        self.poner(C['VCNT'], vc)
                        self.mul_const(C['BX0'], C['MCUX'], hc)
                        self.mul_const(C['BY0'], C['MCUY'], vc)
                    def single_case(c=c):
                        self.igual_const(C['SCAN_C'], c, C['X40'])
                        def activo():
                            self.poner(C['COMP_ON'], 1)
                            self.poner(C['HCNT'], 1)
                            self.poner(C['VCNT'], 1)
                            self.copiar(C['BX0'], C['MCUX'])
                            self.copiar(C['BY0'], C['MCUY'])
                        self.si(C['X40'], activo)
                    self.si_celda(C['SCAN_FULL'], full_case, single_case)

                    def bloques_c(c=c, hc=hc, vc=vc, pw=pw, ph=ph):
                        self.copiar(C['LIM1'], C['VCNT'])
                        self.poner(C['BLKY'], 0)

                        def cond_by(fby):
                            self.cond_lt_err(C['BLKY'], C['LIM1'], fby)

                        def paso_by():
                            self.copiar(C['LIM0'], C['HCNT'])
                            self.poner(C['BLKX'], 0)

                            def cond_bx(fbx):
                                self.cond_lt_err(C['BLKX'], C['LIM0'], fbx)

                            def paso_bx():
                                self.copiar(C['BX'], C['BX0'])
                                self.sumar(C['BX'], C['BLKX'])
                                self.copiar(C['BY'], C['BY0'])
                                self.sumar(C['BY'], C['BLKY'])
                                self.decodificar_bloque(c, hc, vc, pw, ph,
                                                        C['_mcu_cols'],
                                                        C['_mcu_rows'])
                                self.sumar_const(C['BLKX'], 1)
                            self.mientras(cond_bx, paso_bx)
                            self.sumar_const(C['BLKY'], 1)
                        self.mientras(cond_by, paso_by)
                    self.si(C['COMP_ON'], bloques_c)
                # fin de MCU
                self.sumar_const(C['CUENTA'], 1)
                # si DRI != 0 y RESTA != 0: RESTA -= 1
                self.es_cero(C['DRI'], C['X5'])

                def resta_dec():
                    self.es_cero(C['RESTA'], C['X6'])
                    self.es_cero(C['X6'], C['X7'])  # resta != 0
                    self.si(C['X7'], lambda: self.restar_const(C['RESTA'], 1))
                self.si_celda(C['X5'], lambda: None, resta_dec)
                self.sumar_const(C['MCUX'], 1)
            self.mientras(cond_x, paso_x)
            self.sumar_const(C['MCUY'], 1)
        self.mientras(cond_y, paso_y)

    # --- salida ------------------------------------------------------------

    # --- salida a bytes (gris/color, submuestreo, transformadas) -----------

    def _emitir_byte(self, cell):
        C = self.C
        self.escribir_buf(self.dst, C['OUT_IDX'], cell)
        self.sumar_const(C['OUT_IDX'], 1)

    def _clamp_resta(self, dst, low, high=255):
        """dst = clamp(dst - low, 0, high); dst no negativo."""
        C = self.C
        self.poner(C['ZINT'], low)
        self.lt(dst, C['ZINT'], C['ZFL'])       # dst < low
        def menor():
            self.poner(dst, 0)
        def mayor():
            self.restar_const(dst, low)
            self.poner(C['ZINT'], high)
            self.lt(C['ZINT'], dst, C['ZFG'])   # high < dst
            def tope():
                self.poner(dst, high)
            self.si(C['ZFG'], tope)
        self.si_celda(C['ZFL'], menor, mayor)

    def _ycbcr_a_rgb(self):
        """ZCH0=Y, ZCH1=Cb, ZCH2=Cr -> ZO0..ZO2 = R,G,B (LUT enteras)."""
        C = self.C
        # R = clamp(Y + R_CR(Cr), 0, 255)
        self.copiar(C['ZS0'], C['ZCH0'])
        self.leer_arr('LUTRCR', C['ZCH2'], C['ZS1'])
        self.sumar(C['ZS0'], C['ZS1'])
        self.copiar(C['ZO0'], C['ZS0'])
        self._clamp_resta(C['ZO0'], 256)
        # G = clamp(Y + G_CB(Cb) + G_CR(Cr), 0, 255)
        self.copiar(C['ZS0'], C['ZCH0'])
        self.leer_arr('LUTGCB', C['ZCH1'], C['ZS1'])
        self.sumar(C['ZS0'], C['ZS1'])
        self.leer_arr('LUTGCR', C['ZCH2'], C['ZS1'])
        self.sumar(C['ZS0'], C['ZS1'])
        self.copiar(C['ZO1'], C['ZS0'])
        self._clamp_resta(C['ZO1'], 512)
        # B = clamp(Y + B_CB(Cb), 0, 255)
        self.copiar(C['ZS0'], C['ZCH0'])
        self.leer_arr('LUTBCB', C['ZCH1'], C['ZS1'])
        self.sumar(C['ZS0'], C['ZS1'])
        self.copiar(C['ZO2'], C['ZS0'])
        self._clamp_resta(C['ZO2'], 256)

    def _div255(self, dst):
        """dst = dst // 255 para 0 <= dst <= 65025 (q0 = dst>>8 y ajuste)."""
        C = self.C
        self.poner(C['ZQ'], 0)
        self.copiar(C['ZQ'], dst)
        self._halve_n(C['ZQ'], 8)
        # prod = 255*q0 = (q0<<8)-q0 en ZVAL
        self.poner(C['ZVAL'], 0)
        self.copiar(C['ZVAL'], C['ZQ'])
        for _ in range(8):
            self.doble(C['ZVAL'])
        self.restar(C['ZVAL'], C['ZQ'])
        # r1 = dst - prod en ZOUT
        self.poner(C['ZOUT'], 0)
        self.copiar(C['ZOUT'], dst)
        self.restar(C['ZOUT'], C['ZVAL'])
        self.poner(C['ZINT'], 255)
        self.lt(C['ZOUT'], C['ZINT'], C['ZFL'])   # r1 < 255
        self.es_cero(C['ZFL'], C['ZFG'])          # r1 >= 255
        def ajustar():
            self.sumar_const(C['ZQ'], 1)
        self.si(C['ZFG'], ajustar)
        self.copiar(dst, C['ZQ'])

    def _pixeles_a_bytes(self, trans, salida, nc):
        C = self.C
        if nc == 1:
            if salida == 'muestras':
                self._emitir_byte(C['ZCH0'])
            else:
                self._emitir_byte(C['ZCH0'])
                self._emitir_byte(C['ZCH0'])
                self._emitir_byte(C['ZCH0'])
            return
        if nc == 3:
            if trans == 'ycbcr':
                self._ycbcr_a_rgb()
                self._emitir_byte(C['ZO0'])
                self._emitir_byte(C['ZO1'])
                self._emitir_byte(C['ZO2'])
            else:
                self._emitir_byte(C['ZCH0'])
                self._emitir_byte(C['ZCH1'])
                self._emitir_byte(C['ZCH2'])
            return
        # nc == 4
        if trans == 'ycck':
            self._ycbcr_a_rgb()
            if salida == 'muestras':
                # YCCK -> CMYK invirtiendo el RGB intermedio
                self.poner(C['ZVAL'], 255)
                self.restar(C['ZVAL'], C['ZO0'])
                self._emitir_byte(C['ZVAL'])
                self.poner(C['ZVAL'], 255)
                self.restar(C['ZVAL'], C['ZO1'])
                self._emitir_byte(C['ZVAL'])
                self.poner(C['ZVAL'], 255)
                self.restar(C['ZVAL'], C['ZO2'])
                self._emitir_byte(C['ZVAL'])
                self._emitir_byte(C['ZCH3'])
            else:
                self._emitir_byte(C['ZO0'])
                self._emitir_byte(C['ZO1'])
                self._emitir_byte(C['ZO2'])
            return
        # CMYK crudo
        if salida == 'muestras':
            self._emitir_byte(C['ZCH0'])
            self._emitir_byte(C['ZCH1'])
            self._emitir_byte(C['ZCH2'])
            self._emitir_byte(C['ZCH3'])
            return
        # RGB = ((255-C)*(255-K)+127)//255 por canal
        for c in range(3):
            self.poner(C['ZS0'], 255)
            self.restar(C['ZS0'], C['ZCH%d' % c])
            self.poner(C['ZS1'], 255)
            self.restar(C['ZS1'], C['ZCH3'])
            self.poner(C['ZS3'], 0)
            self.poner(C['ZS2'], 0)
            self.copiar(C['ZS2'], C['ZS0'])
            self.copiar(C['ZVAL'], C['ZS1'])
            def paso_prod():
                self.b.sub(C['ZVAL'], 1)
                self.sumar(C['ZS3'], C['ZS2'])
            self.b.while_(C['ZVAL'], paso_prod)
            self.sumar_const(C['ZS3'], 127)
            self._div255(C['ZS3'])
            self._emitir_byte(C['ZS3'])

    def emitir_salida(self):
        C = self.C
        nc = C['_ncomp']
        salida = C['_salida']
        trans = C.get('_transform', 'ninguno')
        comps = C['_componentes']
        dims = C['_dims']
        hmax = C['hmax']
        vmax = C['vmax']
        M = C['_escala']
        W = C['ancho']
        H = C['alto']
        Wout = C['_ancho_salida']
        Hout = C['_alto_salida']
        outw = []
        outh = []
        pws = []
        for c, (hi, vi) in enumerate(comps):
            comp_w = (W * hi + hmax - 1) // hmax
            comp_h = (H * vi + vmax - 1) // vmax
            outw.append(max(1, (comp_w * M + 7) // 8))
            outh.append(max(1, (comp_h * M + 7) // 8))
            pws.append(dims[c][0])
        # acumuladores de muestreo por componente
        for c in range(nc):
            self.poner(C['RCX%d' % c], 0)
            self.poner(C['RR%d' % c], 0)
            self.poner(C['RCY%d' % c], 0)
            self.poner(C['RREM%d' % c], 0)
        self.poner(C['OUT_IDX'], 0)
        self.poner(C['OUT_Y'], 0)
        self.poner(C['LIMY'], Hout)

        def cond_y(fy):
            self.lt(C['OUT_Y'], C['LIMY'], fy)

        def paso_y():
            # base de fila de cada componente con clamp a out_h-1
            for c in range(nc):
                self.copiar(C['ZT1'], C['RCY%d' % c])
                maxy = outh[c] - 1
                self.poner(C['ZINT'], maxy)
                self.lt(C['ZINT'], C['ZT1'], C['ZFL'])  # maxy < rcy
                cannot = C['ZFL']
                def clampar_y(maxy=maxy):
                    self.poner(C['ZT1'], maxy)
                self.si(cannot, clampar_y)
                self.mul_const(C['RROW%d' % c], C['ZT1'], pws[c])
                # reiniciar acumulador horizontal de cada componente
                self.poner(C['RCX%d' % c], 0)
                self.poner(C['RR%d' % c], 0)
            self.poner(C['OUT_X'], 0)
            self.poner(C['LIMX'], Wout)

            def cond_x(fx):
                self.lt(C['OUT_X'], C['LIMX'], fx)

            def paso_x():
                # leer una muestra de cada componente (réplica vecino)
                for c in range(nc):
                    self.copiar(C['ZT1'], C['RCX%d' % c])
                    maxx = outw[c] - 1
                    self.poner(C['ZINT'], maxx)
                    self.lt(C['ZINT'], C['ZT1'], C['ZFL'])
                    cannotx = C['ZFL']
                    def clampar_x(maxx=maxx):
                        self.poner(C['ZT1'], maxx)
                    self.si(cannotx, clampar_x)
                    self.copiar(C['ZT0'], C['RROW%d' % c])
                    self.sumar(C['ZT0'], C['ZT1'])
                    self.leer_arr('PL%d' % c, C['ZT0'], C['ZCH%d' % c])
                self._pixeles_a_bytes(trans, salida, nc)
                # avanzar acumulador horizontal de cada componente
                for c in range(nc):
                    hi, vi = comps[c]
                    self.sumar_const(C['RR%d' % c], hi)
                    rr = C['RR%d' % c]
                    rcx = C['RCX%d' % c]
                    def rec(f, rr=rr):
                        self.poner(C['ZINT'], hmax)
                        self.lt(rr, C['ZINT'], C['ZFL'])
                        self.es_cero(C['ZFL'], f)
                    def body(rr=rr, rcx=rcx):
                        self.restar_const(rr, hmax)
                        self.sumar_const(rcx, 1)
                    self.mientras(rec, body)
                self.sumar_const(C['OUT_X'], 1)
            self.mientras(cond_x, paso_x)
            # avanzar acumulador vertical de cada componente
            for c in range(nc):
                hi, vi = comps[c]
                self.sumar_const(C['RREM%d' % c], vi)
                rrem = C['RREM%d' % c]
                rcy = C['RCY%d' % c]
                def rec(f, rrem=rrem):
                    self.poner(C['ZINT'], vmax)
                    self.lt(rrem, C['ZINT'], C['ZFL'])
                    self.es_cero(C['ZFL'], f)
                def body(rrem=rrem, rcy=rcy):
                    self.restar_const(rrem, vmax)
                    self.sumar_const(rcy, 1)
                self.mientras(rec, body)
            self.sumar_const(C['OUT_Y'], 1)
        self.mientras(cond_y, paso_y)
        self.copiar(self.out_len, C['OUT_IDX'])

    # --- orquestación ------------------------------------------------------

    def emitir(self, err=None):
        b = self.b
        C = self.C
        self.init_estado()
        if err is not None:
            b.clear(err)
        self.init_tablas()
        self.emitir_soi()
        self.poner(C['DO_DECODE'], 0)
        self.poner(C['FIN'], 0)
        self.poner(C['SCAN_VISTO'], 0)
        # Bucle de marcadores/pasadas: parse_bucle_cabecera para al llegar a
        # SOS (DO_DECODE=1) o EOI/error; entonces se decodifica la pasada y
        # se busca el marcador siguiente, que se reinyecta como pendiente.
        def recomputar(f):
            self.es_cero(C['ERR'], C['ZFA'])
            self.es_cero(C['FIN'], C['ZFB'])
            self.y_logico(C['ZFA'], C['ZFB'], f)

        def paso():
            self.parse_bucle_cabecera()
            # si DO_DECODE !=0 y ERR==0 -> decodificar pasada
            def decodificar():
                self.decode_scan()
                self.poner(C['DO_DECODE'], 0)
                # si no hay error, leer siguiente marcador
                self.es_cero(C['ERR'], C['ZFC'])
                self.si(C['ZFC'], self.post_scan_marcador)
            self.si(C['DO_DECODE'], decodificar)
        self.mientras(recomputar, paso)
        # Validaciones finales: si no hay error, debe haber SOF y alguna pasada
        self.es_cero(C['ERR'], C['ZFD'])
        def final_ok():
            self.es_cero(C['SOF_VISTO'], C['ZFE'])
            self.err_si(C['ZFE'], JERR_FORMATO)
            self.es_cero(C['SCAN_VISTO'], C['ZFF'])
            self.err_si(C['ZFF'], JERR_FORMATO)
            # si todo sigue bien -> emitir salida
            self.es_cero(C['ERR'], C['ZFG'])
            def salir():
                self.emitir_salida()
            self.si(C['ZFG'], salir)
        self.si(C['ZFD'], final_ok)
        if err is not None:
            self.copiar(err, C['ERR'])


def emitir_jpeg_bf(b, *, src, src_len, dst, out_len, work, cap=4096,
                   ancho, alto, escala=8, ncomp=1, componentes=None,
                   hmax=None, vmax=None, salida='muestras',
                   color_transform=None, limite_pixeles=LIMITE_PIXELES_DEFECTO,
                   limite_bloques=None, err=None):
    """Emite un decodificador JPEG baseline en BF puro (8 órdenes, 64 bits).

    Contrato (como `filtros.py`): `src` es un buffer contiguo de bytes con
    el stream `/DCTDecode` completo; `src_len` es la celda con su longitud
    (se conserva).  La salida se escribe contigua en `dst` y su longitud
    total en `out_len`.  `work` es una zona contigua de al menos
    `disposicion_jpeg(...)['TAM_TRABAJO']` celdas; `cap` debe acotar tanto
    la longitud del stream como la salida (`max(src_len, bytes_salida)`).

    Parámetros estáticos (geometría del SOF): `ancho`, `alto`, `escala`
    (1, 2, 4 u 8), `ncomp` (1, 3 o 4), `componentes` [(Hi,Vi), ...],
    `hmax`, `vmax`.  Si el SOF del stream no coincide, el programa escribe
    `JERR_GEOMETRIA` en la celda `ERR` (`layout['ERR']`) y deja
    `out_len=0`.  `salida`: 'muestras' (1 byte/píxel gris, 3 RGB o 4 CMYK)
    o 'rgb' (siempre 3 bytes/píxel: gris replicado, YCbCr->RGB, CMYK->RGB,
    YCCK->RGB o RGB crudo).  `color_transform`: None = valor por defecto
    PDF (3 comps YCbCr salvo 0, 4 comps YCCK solo con 1, si no crudo), 0
    sin transformar, 1 fuerza YCbCr/YCCK.  El BF no lee APP14; el
    integrador debe pasar aquí `/ColorTransform` de `/DecodeParms`.

    Soporte del BF emitido:
      - Cabeceras SOI/APPn/COM/DQT (8 y 16 bits)/SOF0/SOF1/DHT (ids 0..3
        para DC y AC)/DRI/SOS/EOI leídas en runtime; tablas Huffman
        canónicas construidas en runtime (LUT de 8 bits + camino lento).
      - Múltiples pasadas baseline, entrelazadas completas o no
        entrelazadas Ns==1 (un componente), con reinyección del marcador
        siguiente, desescape FF00, relleno FF y reinicios RSTn tras DRI.
      - Bloques DC-only con atajo constante; AC no nulo con IDCT
        ISLOW/LLM completa (`escala=8`), reducida 2x2/4x4 Q9 (`escala=2/4`)
        o descarte de AC (`escala=1`).
      - Color RGB/CMYK/YCCK, submuestreo divisible (4:4:4/4:2:2/4:2:0...)
        con realce por vecino más cercano y salida contigua.
      - Límites: SOF2 progresivo -> `JERR_NO_SOPORTADO` en runtime (ver
        estrategia en el docstring del módulo); SOF3..15, DAC, precisión
        != 8, DNL y ncomp=2 también se rechazan limpiamente.
      - Presupuesto comprobado ANTES de emitir (`limite_pixeles`,
        `limite_bloques`); errores limpios por celda `ERR` y `out_len=0`.
    """
    _comprobar_bf_jpeg(b)
    if work < 8:
        raise ValueError('work debe ser >= 8')
    if ancho < 1 or alto < 1:
        raise ValueError('ancho y alto deben ser positivos')
    if limite_pixeles is not None and ancho * alto > limite_pixeles:
        raise JpegError('la imagen excede limite_pixeles (%d > %d)'
                        % (ancho * alto, limite_pixeles))
    if salida not in ('muestras', 'rgb'):
        raise ValueError("salida debe ser 'muestras' o 'rgb'")
    if ncomp not in (1, 3, 4):
        raise ValueError('ncomp debe ser 1, 3 o 4')
    if color_transform is not None and color_transform not in (0, 1):
        raise ValueError('color_transform debe ser None, 0 o 1')
    if ncomp == 1:
        transform = 'ninguno'
    elif ncomp == 3:
        transform = 'ninguno' if color_transform == 0 else 'ycbcr'
    else:
        transform = 'ycck' if color_transform == 1 else 'ninguno'
    info = _arrays_jpeg(ancho, alto, escala, ncomp, componentes, hmax, vmax)
    componentes_n = info['componentes']
    hmax_n, vmax_n = info['hmax'], info['vmax']
    total_bloques = 0
    for (hi, vi), (_, _, bcols, brows) in zip(componentes_n, info['dims']):
        total_bloques += bcols * brows
    if limite_bloques is not None and total_bloques > limite_bloques:
        raise JpegError('la imagen excede limite_bloques (%d > %d)'
                        % (total_bloques, limite_bloques))
    bpp = 3 if salida == 'rgb' else ncomp
    bytes_salida = info['ancho_salida'] * info['alto_salida'] * bpp
    if cap < max(8, bytes_salida):
        raise ValueError('cap=%d no cubre la salida (%d bytes)'
                         % (cap, bytes_salida))
    escalares = _escalares_jpeg()
    C = _layout_jpeg(work, cap, escalares, info['arrays'])
    C['_todos_escalares'] = escalares
    C['_persistentes'] = escalares
    C.update({
        'ancho': ancho, 'alto': alto, 'escala': escala, 'ncomp': ncomp,
        'hmax': hmax_n, 'vmax': vmax_n, 'componentes': componentes_n,
        'mcu_cols': info['mcu_cols'], 'mcu_rows': info['mcu_rows'],
        'ancho_salida': info['ancho_salida'],
        'alto_salida': info['alto_salida'], 'dims': info['dims'],
        '_bgrid': [((( (ancho * hi + hmax_n - 1) // hmax_n) + 7) // 8,
                    ((( (alto * vi + vmax_n - 1) // vmax_n) + 7) // 8))
                   for hi, vi in componentes_n],
        '_ancho': ancho, '_alto': alto, '_escala': escala,
        '_ncomp': ncomp, '_componentes': componentes_n,
        '_dims': info['dims'], '_mcu_cols': info['mcu_cols'],
        '_mcu_rows': info['mcu_rows'], '_salida': salida,
        '_transform': transform,
        '_ancho_salida': info['ancho_salida'],
        '_alto_salida': info['alto_salida'],
        'bytes_salida': bytes_salida,
    })
    em = _EmisorJ(b, C, src, src_len, dst, out_len)
    em.emitir(err=err)
    return C


def parametros_dctdecode_pdf(*, ancho, alto, color_space='DeviceGray',
                              decode_parms=None, escala=None,
                              ancho_destino=None, alto_destino=None,
                              salida=None, componentes=None,
                              limite_pixeles=LIMITE_PIXELES_DEFECTO,
                              limite_bloques=None):
    """Traduce el diccionario de una imagen PDF `/DCTDecode` a parámetros BF.

    `color_space` es el `/ColorSpace` del PDF (DeviceGray, DeviceRGB,
    DeviceCMYK o abreviatura G/RGB/CMYK); tras decidir el número de
    componentes (1, 3 o 4) se llama a `escala_para` si se da un tamaño
    destino (para miniaturas reducidas M/8) y se lee `/ColorTransform` de
    `/DecodeParms`.  `componentes` son los factores `(Hi,Vi)` leídos del
    SOF con `inspeccionar_jpeg` (por defecto todos (1,1), 4:4:4); `hmax` y
    `vmax` se deducen como sus máximos.  `salida` por defecto es
    'muestras' (gris 1 byte, RGB 3, CMYK 4); 'rgb' da siempre 3 bytes.

    Devuelve un dict listo para pasar como `**params` a `emitir_jpeg_bf` o
    `emitir_dctdecode_bf` (salvo las claves `src/dst/work/cap/...`).
    """
    if isinstance(color_space, str):
        cs = color_space.strip().lstrip('/').upper()
    else:
        cs = str(color_space).upper()
    mapa = {'DEVICEGRAY': 1, 'G': 1, 'GRAY': 1, 'DEVICE1': 1,
            'DEVICERGB': 3, 'RGB': 3, 'CALRGB': 3,
            'DEVICECMYK': 4, 'CMYK': 4}
    if cs not in mapa:
        raise JpegNoSoportado('ColorSpace %r no soportado en DCTDecode' % (color_space,))
    ncomp = mapa[cs]
    if escala is None:
        if ancho_destino is not None and alto_destino is not None:
            escala = escala_para(ancho, alto, ancho_destino, alto_destino)
        else:
            escala = 8
    if salida is None:
        salida = 'muestras'
    if salida not in ('muestras', 'rgb'):
        raise ValueError("salida debe ser 'muestras' o 'rgb'")
    if componentes is None:
        componentes = [(1, 1)] * ncomp
    componentes = [(int(h), int(v)) for h, v in componentes]
    if len(componentes) != ncomp:
        raise ValueError('componentes debe tener ncomp entradas')
    ct = _color_transform_de_parms(decode_parms)
    return {
        'ancho': int(ancho), 'alto': int(alto), 'escala': int(escala),
        'ncomp': ncomp, 'componentes': componentes,
        'hmax': max(h for h, _ in componentes),
        'vmax': max(v for _, v in componentes),
        'salida': salida, 'color_transform': ct,
        'limite_pixeles': limite_pixeles, 'limite_bloques': limite_bloques,
    }


def emitir_dctdecode_bf(b, *, src, src_len, dst, out_len, work, cap=4096,
                        parametros, err=None):
    """Puente directo `/Filter /DCTDecode` -> `emitir_jpeg_bf`.

    `parametros` es el dict de `parametros_dctdecode_pdf` (o el equivalente
    leído del diccionario de imagen).  El stream JPEG completo debe estar
    copiado en el buffer contiguo `src` (longitud en la celda `src_len`) y
    `dst` es el buffer contiguo de salida; tras ejecutar el BF, si la celda
    `layout['ERR']` (o `err`) es 0, `dst[0..out_len-1]` contiene las muestras
    de 8 bits en orden de fila: con `salida='muestras'` 1 byte/píxel gris,
    3 bytes RGB o 4 bytes CMYK; con `salida='rgb'` siempre 3 bytes/píxel
    (gris replicado, YCbCr->RGB, CMYK->RGB, YCCK->RGB o RGB crudo), listo
    para volcar en el framebuffer `[r,g,b,...]` de `imagenes.py`.  El layout
    devuelto trae `ancho_salida`, `alto_salida`, `bytes_salida`,
    `TAM_TRABAJO` y `ERR`.
    """
    p = dict(parametros)
    return emitir_jpeg_bf(b, src=src, src_len=src_len, dst=dst,
                          out_len=out_len, work=work, cap=cap, err=err, **p)


def emitir_decodificador_bf(b, **kw):
    """Alias de `emitir_jpeg_bf` para el integrador."""
    return emitir_jpeg_bf(b, **kw)
