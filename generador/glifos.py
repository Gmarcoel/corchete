"""Glifos 8x8 empaquetados y pintado escalado en Brainfuck.

Este módulo es la base de texto del lector: representa cada glifo 8x8 de
`fuentes.py` como una celda uint64 con las ocho filas empaquetadas (la fila
`y` ocupa los bits `8*y .. 8*y+7`, y el bit `x` de esa fila es el píxel de la
columna `x`), y genera código Brainfuck puro que pinta el glifo escalado en
un framebuffer lineal de celdas de 64 bits, con recorte a la página.

El pegamento con el framebuffer es el idioma canónico de acceso indexado
`idx_get`/`idx_set`: un pasillo dinámico que mueve el puntero `idx+1` celdas
y vuelve limpio. Hoy es funcional en BF puro; más adelante `bf2c.py` puede
reconocerlo y bajarlo a `tape[base+idx]` O(1). La firma y el contrato de esas
dos funciones son la interfaz estable para esa bajada.

API pública de Python:
  - `empaquetar_filas(filas)`: empaqueta ocho bytes de fila en un uint64.
  - `empaquetar(codigo)`: lo mismo a partir del código ASCII de `fuentes.py`.
  - `desempaquetar(celda)`: devuelve las ocho filas de una celda uint64.
  - `filas_escaladas(codigo, escala)`: patrón de filas máscara del glifo
    escalado (cada fila es un entero de `8*escala` bits).
  - `runs_de_fila(mascara, ancho)`: runs contiguos de bits a 1 en una fila.
  - `spans_glifo(codigo, escala)`: lista de spans por fila del glifo escalado.
  - `rasterizar(codigo, x0, y0, escala, ancho, alto, valor=1, fondo=0)`: blit
    de referencia en un `bytearray` para comparar con el BF.

API pública de Brainfuck (todas las funciones reciben un `bfasm.BF`):
  - `SESGO`: las coordenadas de origen se pasan sesgadas (`x + SESGO`).
  - `TAMANO_TRABAJO`: celdas que ocupa la zona de trabajo de `pintar_glifo`.
  - `poner_glifo(b, filas, codigo)`: escribe en la cinta las ocho filas de un
    glifo constante de `fuentes.py`.
  - `idx_get(b, base, idx, out, corredor, tmp)`: `out = base[idx]`.
  - `idx_set(b, base, idx, val, corredor, tmp)`: `base[idx] = val`.
  - `pintar_glifo(b, fb, ancho, alto, origen_x, origen_y, escala, filas,
    color, corredor, trabajo)`: pinta el glifo escalado en el framebuffer.

Contrato de `pintar_glifo`:
  - `fb`, `ancho` y `alto` son constantes de Python: el framebuffer empieza en
    la celda `fb` y mide `ancho * alto` celdas; la celda `fb + y*ancho + x` es
    el píxel `(x, y)`. `ancho` y `alto` deben ser positivos.
  - `origen_x` y `origen_y` son celdas de la cinta que contienen la esquina
    superior izquierda del glifo escalado desplazada por `SESGO` (`x + SESGO`,
    `y + SESGO`). Así se admiten orígenes negativos hasta `-SESGO` y el
    recorte a la página se hace con comparaciones sin signo.
  - `escala` es una celda con un entero ≥ 0: cada píxel del glifo 8x8 ocupa
    un cuadrado `escala x escala`. Si es 0 no se pinta nada.
  - `filas` es la dirección de 8 celdas consecutivas con las filas del glifo
    (cada una entre 0 y 255, fila 0 arriba). `poner_glifo` las rellena.
  - `color` es una celda con el valor que se escribe en cada píxel con tinta
    (por ejemplo un RGB empaquetado). El color no se mezcla aquí: el glifo
    8x8 es una máscara binaria.
  - `corredor` es la celda inicial del pasillo dinámico. Debe estar por encima
    de `fb + ancho*alto` (y de `filas + 8`), tener a cero las celdas
    `corredor .. corredor + ancho*alto + 8` y no solaparse con `trabajo` ni
    con las entradas. `idx_set`/`idx_get` lo dejan limpio al terminar.
  - `trabajo` es una zona de `TAMANO_TRABAJO` celdas, disjunta de todo lo
    anterior; se destruye y se reinicia en cada llamada.
  - Las celdas de entrada (`origen_x`, `origen_y`, `escala`, `filas`, `color`)
    se conservan. `SCRATCH` y `SCRATCH2` de `bfasm` quedan a cero y ninguna
    de las direcciones (`fb`, `filas`, `trabajo`, `corredor` ni las entradas)
    debe caer en esas dos celdas.
"""

import fuentes
from bfasm import BF


MASCARA_64 = (1 << 64) - 1
SESGO = 512
TAMANO_TRABAJO = 48

_T_TMP0 = 0
_T_TMP1 = 1
_T_TMP2 = 2
_T_TMP3 = 3
_T_TMP4 = 4
_T_TMP5 = 5
_T_COND1 = 6
_T_COND2 = 7
_T_CONT_Y = 8
_T_Y = 9
_T_YS = 10
_T_CONT_X = 11
_T_X = 12
_T_XS = 13
_T_ROW = 14
_T_HALF = 15
_T_BIT = 16
_T_PAR_A = 17
_T_PAR_B = 18
_T_BX0 = 19
_T_BX1 = 20
_T_BY0 = 21
_T_BY1 = 22
_T_CX0 = 23
_T_CX1 = 24
_T_CY0 = 25
_T_CY1 = 26
_T_WIDTH = 27
_T_GAP = 28
_T_NX = 29
_T_ROWS = 30
_T_IDX = 31
_T_AX = 32
_T_AY = 33
_T_LT_T = 34
_T_LT_U = 35
_T_LT_TMP = 36
_T_LT_SCR = 37
_T_BAJO = 38
_T_ALTO_X = 39
_T_ALTO_Y = 40
_T_CORR_TMP = 41


def empaquetar_filas(filas):
    """Empaqueta ocho filas de 8 bits en una celda uint64.

    La fila 0 (la de más arriba) ocupa los bits 0..7 y la fila 7 los bits
    56..63; dentro de cada fila, la columna 0 es el bit menos significativo.
    """
    if len(filas) != 8:
        raise ValueError('un glifo 8x8 necesita exactamente 8 filas')
    celda = 0
    for y, fila in enumerate(filas):
        if not 0 <= fila <= 0xFF:
            raise ValueError('cada fila debe caber en un byte')
        celda |= fila << (8 * y)
    return celda & MASCARA_64


def empaquetar(codigo):
    """Devuelve el uint64 empaquetado del glifo `codigo` de `fuentes.py`."""
    return empaquetar_filas(fuentes.filas(codigo))


def desempaquetar(celda):
    """Devuelve la tupla de ocho filas de una celda uint64 empaquetada."""
    celda &= MASCARA_64
    return tuple((celda >> (8 * y)) & 0xFF for y in range(8))


def filas_escaladas(codigo, escala):
    """Filas máscara del glifo `codigo` escalado `escala` veces en ambos ejes.

    Devuelve una tupla de `8*escala` enteros; cada entero tiene los `8*escala`
    bits de una fila, con el píxel 0 en el bit menos significativo. Cada fila
    de origen se repite `escala` veces y cada bit se ensancha a `escala` bits
    contiguos.
    """
    if not isinstance(escala, int) or escala <= 0:
        raise ValueError('la escala debe ser un entero positivo')
    base = fuentes.filas(codigo)
    ancho = 8 * escala
    mascara = (1 << escala) - 1
    patrones = []
    for fila in base:
        ensanchada = 0
        for x in range(8):
            if (fila >> x) & 1:
                ensanchada |= mascara << (x * escala)
        patrones.append(ensanchada & ((1 << ancho) - 1))
    resultado = []
    for ensanchada in patrones:
        for _ in range(escala):
            resultado.append(ensanchada)
    return tuple(resultado)


def runs_de_fila(mascara, ancho):
    """Runs contiguos de bits a 1 en los `ancho` bits bajos de `mascara`.

    Devuelve una lista de pares `(x0, x1)` con `x0 < x1`: los píxeles
    `x0 .. x1-1` tienen tinta. Los bits por encima de `ancho` se ignoran.
    """
    if ancho < 0:
        raise ValueError('el ancho no puede ser negativo')
    bits = mascara & ((1 << ancho) - 1)
    runs = []
    x = 0
    while x < ancho:
        if not (bits >> x) & 1:
            x += 1
            continue
        inicio = x
        while x < ancho and (bits >> x) & 1:
            x += 1
        runs.append((inicio, x))
    return runs



def spans_mascara_4bits(celdas, ancho, alto, palabras_por_fila=None):
    """Spans `(x0, x1, cobertura)` por fila de una máscara 4 bits empaquetada.

    ``celdas`` es la lista plana de uint64 de ``Mascara.celdas_64('nibbles')``
    (16 píxeles por palabra, nibble i en los bits 4*i).  Devuelve una lista
    de filas con los runs de cobertura constante (>0) por fila, útil para el
    blit de referencia y para comparar con el blit BF de ``fuentes_bf``.
    """
    nwords = ((ancho + 15) // 16 if palabras_por_fila is None
              else int(palabras_por_fila))
    filas = []
    for y in range(alto):
        fila = []
        x = 0
        base = y * nwords
        while x < ancho:
            w = int(celdas[base + (x >> 4)]) if base + (x >> 4) < len(celdas) else 0
            v = (w >> (4 * (x & 15))) & 0xF
            if v:
                x0 = x
                while x < ancho:
                    w2 = int(celdas[base + (x >> 4)]) if base + (x >> 4) < len(celdas) else 0
                    if ((w2 >> (4 * (x & 15))) & 0xF) != v:
                        break
                    x += 1
                fila.append((x0, x, v))
            else:
                x += 1
        filas.append(fila)
    return filas


def blit_mascara_4bits(buf, w, h, celdas, ancho, alto, palabras_por_fila,
                       x0, y0, rgb, umbral=0):
    """Blit de referencia Python de una máscara 4 bits en RBG `buf`.

    Mezcla una transición lineal ``dst + (src-dst)*a/15`` con el nibble
    ``a`` (0..15) para cada píxel con cobertura ``> umbral``; recorta a la
    página ``w x h``.  Es el oráculo del blit BF de ``fuentes_bf`` en modo
    directo (sin caché) y sirve para pruebas de integración.
    """
    r, g, bl = [int(c) for c in rgb]
    spans = spans_mascara_4bits(celdas, ancho, alto, palabras_por_fila)
    for fy, fila in enumerate(spans):
        dy = y0 + fy
        if dy < 0 or dy >= h:
            continue
        for (xa, xb, a) in fila:
            if a <= umbral:
                continue
            for fx in range(xa, xb):
                dx = x0 + fx
                if dx < 0 or dx >= w:
                    continue
                i = (dy * w + dx) * 3
                if a >= 15:
                    buf[i] = r; buf[i + 1] = g; buf[i + 2] = bl
                else:
                    ia = 15 - a
                    buf[i] = (buf[i] * ia + r * a + 7) // 15
                    buf[i + 1] = (buf[i + 1] * ia + g * a + 7) // 15
                    buf[i + 2] = (buf[i + 2] * ia + bl * a + 7) // 15


def spans_glifo(codigo, escala):
    """Spans `(x0, x1)` por fila del glifo escalado, listos para un callback."""
    ancho = 8 * escala
    return [runs_de_fila(mascara, ancho)
            for mascara in filas_escaladas(codigo, escala)]


def rasterizar(codigo, x0, y0, escala, ancho, alto, valor=1, fondo=0):
    """Blit de referencia en Python: devuelve un `bytearray` de ancho*alto.

    Pinta el glifo `codigo` escalado `escala` veces con su esquina superior
    izquierda en `(x0, y0)`, recortando contra la página `[0, ancho) x
    [0, alto)`. Cada píxel con tinta recibe `valor`; el resto, `fondo`.
    """
    if escala <= 0:
        return bytearray([fondo]) * (ancho * alto)
    buf = bytearray([fondo]) * (ancho * alto)
    filas = filas_escaladas(codigo, escala)
    ancho_glifo = 8 * escala
    for sy, mascara in enumerate(filas):
        dy = y0 + sy
        if not 0 <= dy < alto:
            continue
        for rx0, rx1 in runs_de_fila(mascara, ancho_glifo):
            inicio = max(0, x0 + rx0)
            fin = min(ancho, x0 + rx1)
            for dx in range(inicio, fin):
                buf[dy * ancho + dx] = valor
    return buf


def poner_glifo(b, filas, codigo):
    """Escribe en la cinta las ocho filas constantes del glifo `codigo`."""
    for y, fila in enumerate(fuentes.filas(codigo)):
        b.set(filas + y, fila)


def _mov(d):
    """Cadena de `>` o `<` que desplaza el puntero `d` celdas."""
    if d > 0:
        return '>' * d
    return '<' * (-d)


def idx_get(b, base, idx, out, corredor, tmp):
    """out = base[idx], con acceso indexado canónico O(1) futuro.

    Conserva `idx` y deja `out` con el valor leído. `tmp` es una celda de
    trabajo que debe valer 0 y queda a 0; `corredor` es la celda inicial de un
    pasillo de celdas a cero, por encima de `base + idx_max + 4`, que queda
    limpio. El BF emitido es el pasillo canónico: marcadores de 1 que avanzan
    `idx+1` celdas, copia de la celda destino y propagación a la salida
    limpiando las marcas. `bf2c.py` puede sustituir este idioma por
    `out = tape[base + idx]` sin cambiar su semántica.
    """
    A = corredor
    for d in range(4):
        b.clear(A + d)
    b.clear(tmp)
    b.copy(idx, A, tmp)
    b.add(A, 1)
    b.at(A)
    b.emit('[-[->+<]+>>[->+<]<]')
    K = base - A - 1
    r = BF()
    r.pos = 0
    r.at(K)
    r.copy(K, 0, 1)
    r.at(-1)
    b.emit(r.texto())
    b.emit('[->[-<+>]<<]>')
    b.pos = b._fis(A)
    b.clear(out)
    b.clear(tmp)
    b.copy(A, out, tmp)
    b.clear(A)


def idx_set(b, base, idx, val, corredor, tmp):
    """base[idx] = val, con acceso indexado canónico O(1) futuro.

    Conserva `idx` y `val`. `tmp` es una celda de trabajo a cero y `corredor`
    la celda inicial del pasillo de celdas a cero, por encima de
    `base + idx_max + 4`, que queda limpio. El BF emitido es el pasillo
    canónico con el valor viajando junto al contador; `bf2c.py` puede
    sustituirlo por `tape[base + idx] = val`.
    """
    A = corredor
    for d in range(4):
        b.clear(A + d)
    b.clear(tmp)
    b.copy(idx, A, tmp)
    b.add(A, 1)
    b.clear(A + 2)
    b.clear(tmp)
    b.copy(val, A + 2, tmp)
    b.at(A)
    b.emit('[-[->+<]+>>[->+<]<]')
    K = base - A - 1
    r = BF()
    r.pos = 0
    r.at(K)
    r.emit('[-]')
    r.at(2)
    r.emit('[')
    r.emit('-')
    r.at(K)
    r.emit('+')
    r.at(2)
    r.emit(']')
    r.at(0)
    b.emit(r.texto())
    b.emit('<[-<]>')
    b.pos = b._fis(A)


def _copiar_celda(b, src, dst, tmp):
    """dst = src, conservando src; tmp debe valer 0 y queda a 0."""
    b.clear(tmp)
    b.clear(dst)
    b.copy(src, dst, tmp)


def _sumar_celda(b, dst, src, tmp):
    """dst += src, conservando src; tmp queda a 0."""
    b.clear(tmp)
    b.copy(src, dst, tmp)


def _restar_celda(b, dst, src, tmp):
    """dst -= src, conservando src; tmp queda a 0."""
    b.clear(tmp)
    b.sub_cell(dst, src, tmp)


def _sumar_constante(b, addr, valor):
    """addr += valor (constante no negativa, en trozos de hasta 2000)."""
    resto = valor
    while resto > 2000:
        b.add(addr, 2000)
        resto -= 2000
    if resto:
        b.add(addr, resto)


def _poner_constante(b, addr, valor):
    """addr = valor (constante no negativa, en trozos de hasta 2000)."""
    b.clear(addr)
    _sumar_constante(b, addr, valor)


def _menor(b, W, a, c, out):
    """out = 1 si a < c, si no 0; conserva a y c y limpia sus temporales."""
    t = W + _T_LT_T
    u = W + _T_LT_U
    tmp = W + _T_LT_TMP
    scr = W + _T_LT_SCR
    for celda in (t, u, tmp, scr):
        b.clear(celda)
    b.lt(a, c, out, t, u, tmp, scratch=scr)


def _mitad_y_bit(b, W, celda):
    """Consume `celda` (n) y deja n%2 en _T_BIT y n//2 en _T_HALF.

    Recorre n unidades decrementando `celda`; un par de celdas complementarias
    va alternando 0/1 en cada unidad y cada dos unidades suma uno a la mitad.
    Así se extrae el bit menos significativo sin bucles de división O(2^64).
    """
    A = W + _T_PAR_A
    B = W + _T_PAR_B
    half = W + _T_HALF
    bit = W + _T_BIT
    t = W + _T_TMP0
    t2 = W + _T_TMP1
    t3 = W + _T_TMP2
    b.clear(A)
    b.set(B, 1)
    b.clear(half)
    b.clear(bit)

    def paso():
        b.sub(celda, 1)
        b.clear(t)
        b.move(A, t)
        b.move(B, A)
        b.move(t, B)
        b.clear(t2)
        b.clear(t3)
        b.copy(B, t2, t3)
        b.if_(t2, lambda: b.add(half, 1))

    b.while_(celda, paso)
    b.clear(t)
    b.copy(A, bit, t)


def _rellenar_rectangulo(b, W, fb, ancho, alto, origen_x, origen_y, escala,
                         color, corredor):
    """Pinta el cuadrado escalado del bit actual, recortado a la página.

    Usa `W+_T_XS` y `W+_T_YS` como `x*escala` e `y*escala` del píxel de
    origen actual. Calcula la caja destino, la recorta contra `[0, ancho) x
    [0, alto)`, y recorre el rectángulo resultante escribiendo `color` con
    `idx_set` en `fb + y*ancho + x`.
    """
    tmp = W + _T_TMP0

    _copiar_celda(b, origen_x, W + _T_BX0, tmp)
    _sumar_celda(b, W + _T_BX0, W + _T_XS, tmp)
    _copiar_celda(b, W + _T_BX0, W + _T_BX1, tmp)
    _sumar_celda(b, W + _T_BX1, escala, tmp)

    _copiar_celda(b, origen_y, W + _T_BY0, tmp)
    _sumar_celda(b, W + _T_BY0, W + _T_YS, tmp)
    _copiar_celda(b, W + _T_BY0, W + _T_BY1, tmp)
    _sumar_celda(b, W + _T_BY1, escala, tmp)

    def recortar_eje(bajo, alto_celda, b0, b1, c0, c1):
        _copiar_celda(b, b0, c0, tmp)
        _menor(b, W, b0, bajo, W + _T_COND1)
        b.if_(W + _T_COND1,
              lambda: _copiar_celda(b, bajo, c0, tmp))
        _copiar_celda(b, alto_celda, c1, tmp)
        _menor(b, W, b1, alto_celda, W + _T_COND1)
        b.if_(W + _T_COND1,
              lambda: _copiar_celda(b, b1, c1, tmp))

    recortar_eje(W + _T_BAJO, W + _T_ALTO_X,
                 W + _T_BX0, W + _T_BX1, W + _T_CX0, W + _T_CX1)
    recortar_eje(W + _T_BAJO, W + _T_ALTO_Y,
                 W + _T_BY0, W + _T_BY1, W + _T_CY0, W + _T_CY1)

    _menor(b, W, W + _T_CX0, W + _T_CX1, W + _T_COND1)
    _menor(b, W, W + _T_CY0, W + _T_CY1, W + _T_COND2)

    def dentro():
        _copiar_celda(b, W + _T_CX1, W + _T_WIDTH, tmp)
        _restar_celda(b, W + _T_WIDTH, W + _T_CX0, tmp)
        _copiar_celda(b, W + _T_CX0, W + _T_GAP, tmp)
        _sumar_constante(b, W + _T_GAP, ancho)
        _restar_celda(b, W + _T_GAP, W + _T_CX1, tmp)
        _copiar_celda(b, W + _T_CY1, W + _T_ROWS, tmp)
        _restar_celda(b, W + _T_ROWS, W + _T_CY0, tmp)

        _copiar_celda(b, W + _T_CX0, W + _T_AX, tmp)
        _restar_celda(b, W + _T_AX, W + _T_BAJO, tmp)
        _copiar_celda(b, W + _T_CY0, W + _T_AY, tmp)
        _restar_celda(b, W + _T_AY, W + _T_BAJO, tmp)

        b.clear(W + _T_IDX)
        _copiar_celda(b, W + _T_AY, W + _T_NX, tmp)

        def multiplicar_fila():
            b.sub(W + _T_NX, 1)
            _sumar_constante(b, W + _T_IDX, ancho)

        b.while_(W + _T_NX, multiplicar_fila)
        _sumar_celda(b, W + _T_IDX, W + _T_AX, tmp)

        def pintar_fila():
            _copiar_celda(b, W + _T_WIDTH, W + _T_NX, tmp)

            def pintar_pixel():
                idx_set(b, fb, W + _T_IDX, color, corredor, tmp)
                b.add(W + _T_IDX, 1)
                b.sub(W + _T_NX, 1)

            b.while_(W + _T_NX, pintar_pixel)
            _sumar_celda(b, W + _T_IDX, W + _T_GAP, tmp)
            b.sub(W + _T_ROWS, 1)

        b.while_(W + _T_ROWS, pintar_fila)

    b.if_(W + _T_COND1, lambda: b.if_(W + _T_COND2, dentro))


def pintar_glifo(b, fb, ancho, alto, origen_x, origen_y, escala, filas, color,
                 corredor, trabajo):
    """Pinta un glifo 8x8 escalado en el framebuffer lineal `fb`.

    Genera el bucle BF sobre las 8 filas y 8 columnas del glifo. Cada fila se
    lee de `filas + y` con `idx_get` y se va dividiendo a la mitad para sacar
    sus bits; por cada bit con tinta se calcula el cuadrado `escala x escala`
    en la página, se recorta a `[0, ancho) x [0, alto)` y se escribe `color`
    en `fb + y_pagina * ancho + x_pagina` con `idx_set`.

    Ver el contrato completo en el docstring del módulo: coordenadas sesgadas
    por `SESGO`, pasillo `corredor` por encima del framebuffer, zona `trabajo`
    de `TAMANO_TRABAJO` celdas y entradas conservadas.
    """
    if ancho <= 0 or alto <= 0:
        raise ValueError('las dimensiones del framebuffer deben ser positivas')
    W = trabajo
    for i in range(TAMANO_TRABAJO):
        b.clear(W + i)
    _poner_constante(b, W + _T_BAJO, SESGO)
    _poner_constante(b, W + _T_ALTO_X, SESGO + ancho)
    _poner_constante(b, W + _T_ALTO_Y, SESGO + alto)
    _poner_constante(b, W + _T_CONT_Y, 8)
    b.clear(W + _T_Y)
    b.clear(W + _T_YS)

    def cuerpo_y():
        idx_get(b, filas, W + _T_Y, W + _T_ROW, corredor, W + _T_CORR_TMP)
        _poner_constante(b, W + _T_CONT_X, 8)
        b.clear(W + _T_X)
        b.clear(W + _T_XS)

        def cuerpo_x():
            _mitad_y_bit(b, W, W + _T_ROW)
            _copiar_celda(b, W + _T_HALF, W + _T_ROW, W + _T_TMP3)

            def si_tinta():
                _rellenar_rectangulo(b, W, fb, ancho, alto,
                                     origen_x, origen_y, escala, color,
                                     corredor)

            b.if_(W + _T_BIT, si_tinta)
            b.add(W + _T_X, 1)
            _sumar_celda(b, W + _T_XS, escala, W + _T_TMP3)
            b.sub(W + _T_CONT_X, 1)

        b.while_(W + _T_CONT_X, cuerpo_x)
        b.add(W + _T_Y, 1)
        _sumar_celda(b, W + _T_YS, escala, W + _T_TMP3)
        b.sub(W + _T_CONT_Y, 1)

    b.while_(W + _T_CONT_Y, cuerpo_y)
