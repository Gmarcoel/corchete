"""Sombreados y patrones PDF en Brainfuck puro (tipos 2/3 y funciones 0/2).

Este módulo genera Brainfuck puro de ocho órdenes con `bfasm.BF` (celdas de
64 bits sin signo) para las piezas de sombreado más frecuentes de ISO 32000:

  - Aritmética de coma fija por limbos de 4 bits (nibbles) con signo y
    magnitud, de coste acotado (los bucles de producto y normalización tienen
    como mucho 16 vueltas).  Cada número ocupa 1 + N celdas: signo y N nibbles
    en little-endian; los 4 primeros nibbles son la parte fraccionaria
    (16 bits).  Se usan dos formatos: NORM (6 nibbles, Q8.16) para valores
    normalizados y POS (8 nibbles, Q16.16) para posiciones y geometría.
  - LUT 1D de 256 paradas RGB (tres bytes por parada, 768 celdas) con
    interpolación lineal redondeada entre paradas consecutivas.  La posición
    en la LUT es un número POS incremental: sus 4 nibbles bajos son la
    fracción de 16 bits y el byte de sus nibbles 4 y 5 es el índice 0..255.
  - Sombreado axial (tipo 2): t es afín en las coordenadas de dispositivo;
    el pintor mantiene la posición de LUT con dos sumas por píxel (DDA
    incremental) y aplica Extend/S Domain con un clamp barato.
  - Sombreado radial (tipo 3): resuelve la ecuación cuadrática de los dos
    círculos con la misma aritmética de nibbles; la raíz cuadrada se hace
    dígito a dígito en base 16 (sustracción de impares) y la división por 2A
    es una multiplicación por el recíproco fijo.
  - Funciones de sombreado simples: FunctionType 2 (C0 + x^N(C1-C0), con N
    entero no negativo leído de una celda) y FunctionType 0 (tabla muestreada
    1D con Domain/Encode/Decode/Range, muestras normalizadas a bytes).  El
    constructor de LUT evalúa la función en las 256 paradas en tiempo de
    ejecución; los parámetros viven en celdas de cinta, no en el código, para
    que el lector pueda volcarlos al parsear el PDF.
  - Atajo de color constante: si las 256 paradas de la LUT son iguales se
    marca un flag y el pintor rellena sin interpolar; además el pintor tiene
    una API de callback por píxel (como `cobertura.al_pixel`) para integrarse
    con el framebuffer o un callback de span.  Antes de invocar
    `al_pixel(b, M)` los pintores actualizan `M.color_x`/`M.color_y` (pixel
    actual en la region) ademas de `M.color_r/g/b`; `color_alfa.emitir_pintar_pixel`
    y `color_pdf.LienzoColorAlfa.al_pixel_sombreado()` usan esas celdas para
    escribir directamente en el framebuffer RGBA premultiplicado (puente
    usado por `IntegracionSombreados.pintar_sh_en_lienzo` y `lector.py`).

Diferencia importante para FunctionType 4: `func4.py` es un compilador en
tiempo de construcción (conoce el texto PostScript al generar el BF).  Un
lector real recibe el texto en el PDF en tiempo de ejecución y necesita un
intérprete de bytecode con pila, pila de procedimientos, presupuesto de
ejecución y aborto temprano; el intérprete BF de runtime vive en
`tipo4_runtime.py` (45 opcodes con handlers activos, MAXPC=8192 y
presupuesto de pasos) y `lector.SombreadoPDF.emitir_funcion4_runtime_bf` /
`lector.compatible_tipo4_bf` lo conectan con los sombreados.  Lo que sigue
documentando el diseno de `func4.py` es el compilador estatico.

Las mallas tipo 5 (Gouraud) y 6/7 se documentan con un diseño concreto de
interpolación incremental por scanline/DDA en el docstring de `DISENO_MALLAS`;
no hay emisor BF de mallas en esta versión.  Los patrones de mosaico se
documentan en `DISENO_PATRONES` (caché de baldosa, corte subpíxel por color
medio y descenso por regiones).

API pública principal:
  - `Marco`, `iniciar`: disposición de cinta, LUT (768 celdas), framebuffer
    opcional, tabla de muestras, pasillo y bloques de parámetros.
  - `preparar_tipo2` / `emitir_construir_lut_tipo2`: FunctionType 2 en BF
    (C0 + x^N(C1-C0) con N entero en celda, Domain, Range, clamp a bytes).
  - `preparar_tipo0` / `emitir_construir_lut_tipo0`: FunctionType 0 muestreado
    1D (tabla de bytes ya decodificada, interpolación lineal en BF, clamp).
  - `preparar_axial` / `emitir_axial`: sombreado axial tipo 2 con DDA de la
    posición de LUT, Extend, framebuffer o callback `al_pixel(b, M)` y camino
    rápido de color constante (`M.lut_const`).
  - `preparar_radial` / `emitir_radial`: sombreado radial tipo 3 con la
    cuadrática de los dos círculos, raíz cuadrada por nibbles y framebuffer o
    callback.
  - Funciones de referencia en Python para las pruebas: `evaluar_tipo2`,
    `evaluar_tipo0`, `lut_tipo2_py`, `lut_tipo0_py`, `evaluar_radial_py`.
  - Textos de diseño para las piezas fuera de esta iteración: `DISENO_FUNC4`,
    `DISENO_MALLAS`, `DISENO_PATRONES` (intérprete Type 4 en runtime, mallas
    4-7 Gouraud/parches y patrones de mosaico con caché de baldosa).

Uso mínimo (ver pruebas/test_sombreado.py):

    b = BF()
    M = Marco(ancho=8, alto=8)
    iniciar(b, M)
    preparar_tipo2(b, M, c0=(0, 0, 0), c1=(1, 1, 1), exponente=1)
    emitir_construir_lut_tipo2(b, M)
    emitir_axial_fb(b, M, pos_ini=..., paso_x=..., paso_y=...)
    ...

Las rutinas públicas que emiten BF suponen que las celdas de parámetros del
`Marco` están a cero al entrar y las dejan usables; el código generado es
lineal y se ejecuta de arriba abajo en la cinta.
"""

import tarjetas
import math

from bfasm import BF


DISENO_FUNC4 = """FunctionType 4: compilación en construcción frente a intérprete en runtime.

`func4.py` es un compilador offline: conoce el texto PostScript al generar el
BF y emite código específico (pila fija de 8 ranuras, valores Q16.16 en 3
celdas, ramas duplicadas y primitivas de coste O(valor)).  Un lector real
recibe el texto en el stream del PDF (posiblemente Flate) en tiempo de
ejecución; no puede especializarlo al construir.  El intérprete de producción
debe tener tamaño fijo, independiente de la función:

1) Carga: tokenizar el stream ya descomprimido a una zona de bytecode en
   cinta, con un tope MAX_PROG (p. ej. 1.000.000 de celdas).  Cada instrucción
   es un opcode (celda) seguido de operandos inline: literales enteros
   (signo + limbs), reales Q16.16 (signo + nibbles), y destinos de salto.
   `{`/`}` se resuelven en tiempo de carga a OP_IF/OP_IFELSE con salto hacia
   delante; `n proc repeat` se compila como OP_REPEAT <longitud> + cuerpo +
   OP_REPEAT_END, nunca desenrollado.  Si el stream excede MAX_PROG se marca
   `demasiado_grande` y no se ejecuta.  Plegar constantes literales con
   operadores puros al cargar es opcional y exacto.

2) Pila y ejecución: pila de 100 ranuras (256 como margen DeviceN), cada una
   tag (int/real/bool) + valor Q16.16 con signo y mangitud por nibbles (4
   nibbles fracos, 4 enteros, o 4+4 nibbles según precisión), más un puntero
   `sp` y la cima en el puntero BF (push/pop mueven +/-STRIDE celdas).  El
   bucle de despacho lee opcode y salta por árbol binario de comparaciones a
   handlers estáticos: aritmética (+ - * / idiv mod neg abs), pila (dup exch
   pop copy index roll), comparaciones, lógicos y bitshift, saltos if/ifelse,
   repeat, y transcendentales sin, cos, atan, exp, ln, log, sqrt, cvi/cvr,
   floor/ceiling/truncate/round.

3) Coste acotado y presupuesto: todas las primitivas usan limbs/nibbles con
   bucles fijos (<= 16 o <= 256 vueltas), nunca O(valor).  sin/cos reducen
   el ángulo en grados con mod 360 exacto y cuadrante (polinomio impar hasta
   r^15 sobre [-45,45]); atan usa min/max y transformación a |t|<=0.4142;
   exp/ln normalizan por potencias de 2 y series de 5-6 términos; sqrt usa
   Newton o dígito a dígito.  Un contador `coste` se incrementa por opcode
   ejecutado y por cada llamada transcendental; superar PRESUPUESTO_EVAL
   aborta limpiamente devolviendo estado `abortado` y salida 0.  Un texto o
   bytecode que supere los límites genéricos de recursos se rechaza antes de
   ejecutarlo, en tiempo acotado.  La pila se comprueba en cada operación
   (overflow >100, underflow -> abortar con salida 0); div/idiv/mod por cero
   y raíces/ln de negativos definen salida 0.

4) Resultado: al terminar pc == fin se toman las n componentes superiores de
   la pila en orden inverso, se convierten a real fijo y se limitan a Range.
   Sobrantes se ignoran; si faltan componentes, se rellenan con 0.

Prototipo de referencia en Python (misma semántica, sin emitir BF aún):
tokenizar -> lista de instrucciones (tuplas); ejecutar con pila, coste y
tope; usado para validar las funciones pequeñas antes de portar los handlers
a BF.  La integración con lector.py debe sustituir el compilador estático por
este intérprete y mantener el tamaño del BF fijo.
"""

DISENO_MALLAS = """Mallas de sombreado tipos 4 (triángulos libres), 5 (Gouraud reticular), 6
(parches de Coons) y 7 (parches tensor), diseño para Brainfuck.

Representación: coordenadas de vértice en coma fija (Q16.16 en 8 nibbles o
Q8.16 normalizado por página), color en 3 bytes o en componentes 0..255; los
vértices se leen del stream con lector de bits MSB y Decode [xmin xmax ymin
ymax] / [cmin cmax] (una vez, en setup).  BitsPerCoordinate y
BitsPerComponent hasta 16; si hay BitsPerFlag se leen flags antes de cada
vértice/parche.  Los buffers de fila de tipo 5 guardan `VerticesPerRow`
vértices de la fila anterior y actual (cada uno ~8 celdas de cinta, p. ej.
unos miles de vértices por fila), y se procesan en streaming sin cargar la
malla entera.  Cada quad (ant[i], ant[i+1], act[i+1], act[i]) se parte en dos
triángulos con la misma diagonal que MuPDF/PDFium; si los cuatro vértices
caen en el mismo píxel se escribe una sola vez su color medio (coalescencia
subpíxel), lo que evita el coste de setup en mallas densas.

Rasterizador Gouraud por triángulo (compartido por 4,5 y por las esquinas de
6/7): ordenar los 3 vértices por y (paso fijo de 3 comparaciones), descartar
si y0 == y2.  Recorrer las dos aristas izquierda/derecha con DDA por filas:
para cada arista calcular inv_dy = 1/(ybot-ytop) (una división fija por
arista, con bucle de 64 bits) y los incrementos dx_fila = (xbot-xtop)*inv_dy,
dc_fila[c] = (cbot-ctop)*inv_dy.  Por cada scanline y = ceil(y0-0.5) ..
floor(y2-0.5) (centro de píxel), actualizar xL,xR,cL,cR y cambiar de vértice
en y1; xa = max(ceil(xL-0.5), x0_clip), xb = min(floor(xR-0.5), x1_clip); si
xa>xb saltar.  Paso horizontal c = (cR-cL)/(xR-xL) y arranque
cL + (xa+0.5-xL)*paso; bucle de píxeles con incremento fijo por canal y
escritura directa/blend.  Regla top-left y semiabierto (y0 <= y < y1, y
arista izquierda inclusiva, derecha exclusiva) para no solapar aristas
compartidas ni dejar costuras.  Si hay /Function, se aplica sobre las
coordenadas paramétricas (tipos 4/5 sin color directo) mediante una LUT o la
función muestreada, nunca evaluando una Type 4 rara por píxel.

Tipos 6/7: cada parche tiene 16 puntos de control (malla libre: 12 explícitos
+ 4 interiores recalculados desde el parche anterior con las banderas de
borde; tensor: 16 explícitos con banderas de 4 bits).  Los cuatro puntos
interiores actuales salen de la fórmula de Coons (tipo 6) o se leen (tipo 7);
cada subparche se evalúa en sus 4 esquinas con Bernstein (serie de 4 términos
en u,v, multiplicaciones en coma fija) y se pinta como 2 triángulos Gouraud.
Subdivisión uniforme adaptada al tamaño: n = clamp(ceil(max(ancho_px,
alto_px)/4), 1, 8) en cada dirección, o recursiva con pila explícita parando
cuando el bbox <= 2x2 px o la diferencia máxima de color entre las 4 esquinas
< 4/255 (política PDFium).  Descartar primero parches fuera del clip.

Presupuesto y límites: número máximo de vértices/parches por página, aborto
por coste estimado (vértices x coste_setup + píxeles cubiertos) y tope de
memoria de buffers de fila.  Los tipos 4/5/6/7 de PDFs reales pequeños caben
con este DDA; las mallas descomunales quedan acotadas por los límites de
entrada y memoria.  No hay emisor BF de mallas en esta entrega.
"""

DISENO_PATRONES = """Patrones de mosaico (PatternType 1) y de sombreado (PatternType 2), diseño e
integración con el lector.

PatternType 2 (shading): al ejecutar `scn` o rellenar un camino con el patrón,
se compone la transformación efectiva M = CTM o Pattern.Matrix y se delega en
el pintor de sombreado (axial/radial/tipo1) restringido al camino/clip y al
BBox/Background del patrón; el ExtGState de alfa se ignora hasta tener
composición.  PatternType 1 (tiling): el patrón guarda BBox, XStep, YStep,
Matrix, PaintType (1 coloreado, 2 sin colorear con color base inyectado como
relleno inicial), Resources y content stream.  La celda se ancla a espacio
de usuario (no de dispositivo) con M = CTM o Matrix; la transformación del
contenido hijo se compone a la derecha.

Estrategia en BF (sin expandir celdas): pintar_patron(pat, M, region, clip,
profundidad):
 1. Si profundidad > MAX_PAT_DEPTH (32) salir.  Calcular paso_x_px y paso_y_px
    transformando (XStep,0) y (0,YStep) por M; escala_max = max(paso_x_px,
    paso_y_px).
 2. Corte subpíxel: si escala_max < 1 px (o <0.5 px para celdas complejas),
    obtener color_medio(pat) de una caché por id de patrón (128 entradas),
    calculado promediando el contenido de la celda en una rejilla 8x8 (o 4x4)
    de puntos de su BBox, propagando a los hijos su color medio cuando ya son
    subpíxel (media del hijo ponderada por área).  Rellenar la región con ese
    color y salir: coste O(1) por celda de pantalla.
 3. Baldosa cacheada: si paso_x_px, paso_y_px <= MAX_TILE (96 px) y la
    transformación es representable, buscar en la caché la clave
    (pat.id, cuantización de M) -> bitmap de ceil(paso_x) x ceil(paso_y).  Si
    no está: rasterizar la celda una vez en un framebuffer temporal (zona de
    cinta, CTM_tile = M trasladada para que el BBox de la celda caiga en
    (0,0)-(paso_x,paso_y), ejecutando el content stream del patrón y sus
    hijos anidados sobre ese framebuffer), guardar origen/paso/madriz y
    marcarla válida.  Después, por píxel o span dentro del clip, copiar la
    baldosa con índice (i,j) = floor((p-origen)/paso), tile[i mod w][j mod h].
 4. Celda enorme o zoom extremo: descenso por regiones.
    Transformar la región a espacio del patrón y reducirla a la celda con
    floor((p_pat-BBox0)/XStep/YStep).  Si todo el rectángulo transformado cae
    dentro de un único relleno hijo con patrón, componer M con la
    transformación de ese hijo y llamar recursivamente SIN iterar píxeles; si
    la región se reparte entre varias celdas o hijos, subdividir en
    subrectángulos (o muestrear por píxel en modo punto, evaluando rellenos
    de caminos/patrones hijos en ese punto y quedándose con el último que lo
    cubre) hasta que el tamaño de celda baje de ~1-2 px, momento en que se
    cambia al modo baldosa.  Para escalas extremas usar transformaciones
    normalizadas con mantisa y exponente entero compartido (escala = mantisa
    x 10^E + rotación casi ortonormal + traslación).  Color medio y baldosas
    se cachean por (pat.id, nivel, cuantización de M); con un DAG de patrones
    el coste es O(niveles x tamaño de textura), nunca exponencial en niveles.

Coste esperado: unas pocas operaciones por celda/baldosa; en esta entrega no
hay emisor BF de patrones en `sombreado.py`; el runtime vive en
`patron_bf.py` y `sombreado.py` aporta la LUT, los pintores axial/radial y el
callback por píxel sobre los que se apoya la copia de baldosas.
"""



def _norm_color(valor, rango=((0.0, 1.0), (0.0, 1.0), (0.0, 1.0))):
    """Normaliza un color de tres componentes y lo limita a Range."""
    salida = []
    for i, v in enumerate(valor):
        lo, hi = rango[i]
        v = min(hi, max(lo, v))
        salida.append(v)
    return tuple(salida)


def _a_byte(v):
    """Cuantiza un componente normalizado 0..1 a byte 0..255 (redondeo)."""
    return max(0, min(255, int(round(v * 255.0))))


def evaluar_tipo2(c0, c1, x, n=1.0):
    """FunctionType 2 en Python: C0 + x^N * (C1 - C0), componente a componente.

    `c0` y `c1` son tuplas de componentes normalizados 0..1; `x` es la entrada
    (normalizada); devuelve una tupla de la misma longitud que `c0` sin
    limitar a Range (el llamador decide el rango).
    """
    if n == 0:
        potencia = 1.0
    else:
        potencia = x ** n
    return tuple(a + potencia * (b - a) for a, b in zip(c0, c1))


def evaluar_tipo0(muestras, dominio, encode, decode, x, rango):
    """FunctionType 0 muestreado 1D (hasta 3 componentes), en Python.

    `muestras` es una lista de tuplas de componentes normalizados 0..1 (una
    por índice de muestra); `dominio` = (d0, d1); `encode` = (e0, e1);
    `decode` = ((lo, hi), ...); `x` es la entrada real; `rango` = ((lo, hi), ...)
    por componente.  La entrada se limita a `dominio`; la salida a `rango`.
    """
    m = len(muestras)
    d0, d1 = dominio
    e0, e1 = encode
    xc = min(d1, max(d0, x))
    if d1 == d0:
        e = e0
    else:
        e = e0 + (xc - d0) * (e1 - e0) / (d1 - d0)
    e = min(m - 1, max(0, e))
    i0 = int(math.floor(e))
    i1 = min(m - 1, i0 + 1)
    frac = e - i0
    salida = []
    for c in range(len(muestras[0])):
        s = muestras[i0][c] * (1.0 - frac) + muestras[i1][c] * frac
        lo_d, hi_d = decode[c]
        v = lo_d + s * (hi_d - lo_d)
        lo_r, hi_r = rango[c]
        salida.append(min(hi_r, max(lo_r, v)))
    return tuple(salida)


def evaluar_axial_py(p0, p1, t, rango=((0.0, 1.0),) * 3):
    """T da un sombreado axial en Python: proyección sobre p0->p1 y clamp."""
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    den = dx * dx + dy * dy
    if den == 0:
        return 0.0
    x = ((t[0] - p0[0]) * dx + (t[1] - p0[1]) * dy) / den
    return x


def evaluar_radial_py(p0, r0, p1, r1, punto):
    """T de un sombreado radial (tipo 3) en Python, o None si no hay raíz.

    Resuelve |p - c(t)|^2 = r(t)^2 con c(t)=p0+t(p1-p0), r(t)=r0+t(r1-r0).
    Elige la raíz de t mayor si r1 > r0 y la menor en otro caso (la que da
    radio r(t) >= 0 en los casos concéntricos).  Si el discriminante es
    negativo devuelve None.
    """
    qx = punto[0] - p0[0]
    qy = punto[1] - p0[1]
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    dr = r1 - r0
    a = dx * dx + dy * dy - dr * dr
    b = -2.0 * (qx * dx + qy * dy + r0 * dr)
    c = qx * qx + qy * qy - r0 * r0
    if abs(a) < 1e-12:
        if abs(b) < 1e-12:
            return None
        return -c / b
    disc = b * b - 4.0 * a * c
    if disc < 0:
        return None
    s = math.sqrt(disc)
    r_uno = (-b + s) / (2.0 * a)
    r_dos = (-b - s) / (2.0 * a)
    if r1 > r0:
        return max(r_uno, r_dos)
    return min(r_uno, r_dos)


def lut_tipo2_py(c0, c1, n=1.0, dominio=(0.0, 1.0), rango=((0.0, 1.0),) * 3):
    """LUT RGB de 256 paradas (bytes 0..255) de una FunctionType 2 en Python.

    Las paradas están en t = i/255, i=0..255; se mapea x = d0 + t(d1-d0) y
    se limita cada componente a `rango`.  Devuelve una lista de 256 tuplas.
    """
    d0, d1 = dominio
    lut = []
    for i in range(256):
        t = i / 255.0
        x = d0 + (d1 - d0) * t
        val = _norm_color(evaluar_tipo2(c0, c1, x, n), rango)
        lut.append(tuple(_a_byte(v) for v in val))
    return lut


def lut_tipo0_py(muestras, dominio, encode, decode, rango,
                 dominio_sombra=(0.0, 1.0)):
    """LUT RGB de 256 paradas de una FunctionType 0 muestreada 1D en Python."""
    lut = []
    sd0, sd1 = dominio_sombra
    for i in range(256):
        t = i / 255.0
        x = sd0 + (sd1 - sd0) * t
        val = evaluar_tipo0(muestras, dominio, encode, decode, x, rango)
        lut.append(tuple(_a_byte(v) for v in val))
    return lut



FRAC = 4
N_NORM = 6
N_POS = 8
N_FIJO = N_POS

TRABAJO = 96


class Marco:
    """Disposición de cinta para un programa de sombreado.

    Parámetros:
      - `ancho`, `alto`: tamaño del framebuffer en píxeles (si `con_fb`).
      - `base`: dirección de la primera celda (>= 100; 0 y 1 son SCRATCH).
      - `con_fb`: reserva `fb` con 3 celdas por píxel (R, G, B).
      - `con_tabla`: reserva `tabla` para hasta 256 muestras RGB (768 celdas).
      - `max_muestras`: muestras de FunctionType 0 que caben en `tabla`.

    Direcciones públicas principales:
      - `lut`: 768 celdas; parada i, canal c en `lut + 3*i + c`.
      - `fb`: framebuffer 3 celdas por píxel si `con_fb`.
      - `tabla`: muestras RGB normalizadas a bytes si `con_tabla`.
      - `pasillo`: celda del pasillo dinámico de `idx_get/idx_set`; queda a la
        derecha de `lut`, `fb` y `tabla`, así que cualquiera de ellas se puede
        indexar con el pasillo.  Cualquier tabla externa debe estar a la
        izquierda de `pasillo`.
      - `k16`, `k1`, `k128`, `k255`, `k256`: celdas constantes inicializadas
        por `iniciar`.
      - `w`: bloque de 72 celdas de trabajo (la primera es un hueco).
      - Bloques de parámetros de funciones y de sombreado: `p2_*`, `p0_*`,
        `pa_*` (ver los docstrings de las rutinas que los usan).
    """

    def __init__(self, ancho=8, alto=8, base=100, con_fb=True,
                 con_tabla=True, max_muestras=256):
        assert base >= 100 and ancho > 0 and alto > 0
        self.ancho = ancho
        self.alto = alto
        self.base = base
        self.con_fb = con_fb
        self.con_tabla = con_tabla
        self.max_muestras = max_muestras
        d = base
        self.k16 = d
        d += 1
        self.k1 = d
        d += 1
        self.k128 = d
        d += 1
        self.k255 = d
        d += 1
        self.k256 = d
        d += 1
        self.w = d
        d += TRABAJO
        self.rz = d
        d += 160
        self.estado = d
        d += 32
        self.p2_exp = self.estado
        self.lut_const = self.estado + 1
        self.p0_n = self.estado + 2
        self.rad_plus = self.estado + 3
        self.color_r = self.estado + 12
        self.color_g = self.estado + 13
        self.color_b = self.estado + 14
        self.aux = self.estado + 16
        # Coordenadas del pixel que se esta pintando (actualizadas por
        # emitir_axial/emitir_radial antes de invocar al_pixel).  Permiten
        # conectar el callback al framebuffer RGBA de color_alfa/color_pdf.
        self.color_x = self.estado + 17
        self.color_y = self.estado + 18
        # Indice lineal 4*(y*ancho+x) del pixel actual para color_alfa.Marco:
        # los bucles de fila lo avanzan +4 por pixel y +4*(ancho-ancho_region)
        # al cambiar de fila (O(1) por pixel, sin O(x+y) por pixel).
        self.color_pix = self.estado + 19
        self.vars = d
        d += 512
        self.ctes = d
        d += 24 * (1 + N_POS)
        self.p2 = d
        d += 16 * (1 + N_NORM)
        self.p0 = d
        d += 12 * (1 + N_NORM)
        d += 8 * (1 + N_POS)
        self.pa = d
        d += 4 * (1 + N_POS)
        self.pr = d
        d += 20 * (1 + N_POS)
        self.fin_params = d
        self.lut = d
        d += 768
        if con_tabla:
            self.tabla = d
            d += 3 * max_muestras
        else:
            self.tabla = None
        if con_fb:
            self.fb = d
            d += 3 * ancho * alto
        else:
            self.fb = None
        self.pasillo = d + 8
        self.fin = self.pasillo + 24

    def dir_num(self, bloque, indice, n=N_NORM):
        """Dirección de un número de tamaño 1 + n dentro de un bloque."""
        return bloque + indice * (1 + n)

    def cte(self, indice):
        """Dirección del número POS `indice` del bloque de constantes."""
        return self.dir_num(self.ctes, indice, N_POS)


def iniciar(b, M):
    """Inicializa constantes y bloque de trabajo del Marco (a cero)."""
    b.set(M.k16, 16)
    b.set(M.k1, 1)
    b.set(M.k128, 128)
    b.set(M.k255, 255)
    b.set(M.k256, 256)
    for i in range(TRABAJO):
        b.set(M.w + i, 0)
    for i in range(5, M.fin_params - M.base):
        b.clear(M.base + i)
    for i in range(TRABAJO):
        b.set(M.w + i, 0)
    for i in range(768):
        b.clear(M.lut + i)
    if M.con_tabla:
        for i in range(3 * M.max_muestras):
            b.clear(M.tabla + i)
    if M.con_fb:
        for i in range(3 * M.ancho * M.alto):
            b.clear(M.fb + i)


class Fijo:
    """Aritmética de coma fija por nibbles con signo y magnitud.

    Cada número en `addr` ocupa `addr` (signo 0/1) y `addr+1..addr+n` (n nibbles
    0..15 en little-endian).  La parte fraccionaria son los `FRAC` primeros
    nibbles.  Todos los temporales usan el bloque `w` (constante `k16` y 64
    celdas a cero); el llamador no debe solapar operandos con `w`.
    """

    def __init__(self, b, M, w_base=None):
        self.b = b
        self.M = M
        self.k16 = M.k16
        self.w = (M.w + 1) if w_base is None else w_base

    def _cp(self, src, dst, *_):
        """dst += src conservando src, con temporal local junto al trabajo."""
        self.b.copy(src, dst, self.w + 70)

    def _sub_cell(self, dst, src, tmp):
        """dst -= src conservando src; tmp debe valer 0 y queda 0."""
        self._cp(src, tmp)
        self.b.while_(tmp, lambda: (self.b.sub(dst, 1), self.b.sub(tmp, 1)))

    def _izero(self, cond, out, tmp, scratch):
        self.b.clear(tmp)
        self.b.clear(scratch)
        self.b.is_zero(cond, out, tmp, scratch)

    def _inonzero(self, cond, out, tmp, scratch):
        self.b.clear(tmp)
        self.b.clear(scratch)
        self.b.is_nonzero(cond, out, tmp, scratch)

    def _bnot(self, a, out, tmp, scratch):
        self.b.clear(tmp)
        self.b.clear(scratch)
        self.b.not_(a, out, tmp, scratch)

    def _blt(self, a, c, out, t, u, tmp, scratch):
        for z in (t, u, tmp, scratch):
            self.b.clear(z)
        self.b.lt(a, c, out, t, u, tmp, scratch)

    def _xor01(self, a, c, out):
        """out = a XOR c para celdas 0/1 (sin restas que desborden)."""
        b = self.b
        w = self.w
        cond, flag, tmp, scr = w + 76, w + 77, w + 78, w + 79
        for z in (cond, flag, tmp, scr, out):
            b.clear(z)
        self._cp(a, cond)
        def si_a():
            self._izero(c, flag, tmp, scr)
            b.clear(out)
            self._cp(flag, out)
        b.if_(cond, si_a)
        na = w + 80
        self._izero(a, na, tmp, scr)
        b.clear(cond)
        self._cp(na, cond)
        def si_na():
            b.clear(out)
            self._cp(c, out)
        b.if_(cond, si_na)
        for z in (na, tmp, scr, flag, cond):
            b.clear(z)

    def _copia(self, src, dst):
        b = self.b
        b.clear(dst)
        self._cp(src, dst, 0)

    def _pon(self, dst, val):
        self.b.set(dst, val)

    def cero(self, addr, n=N_NORM):
        b = self.b
        for i in range(n + 1):
            b.clear(addr + i)

    def fijar(self, addr, valor, n=N_NORM):
        """Escribe el valor Python `valor` en formato fijo en `addr`."""
        b = self.b
        signo = 1 if valor < 0 else 0
        mag = int(round(abs(valor) * (16 ** FRAC)))
        assert mag < 16 ** n, (valor, n)
        b.set(addr, signo)
        for i in range(n):
            b.set(addr + 1 + i, (mag >> (4 * i)) & 15)

    def copiar(self, src, dst, n=N_NORM):
        b = self.b
        for i in range(n + 1):
            b.clear(dst + i)
        for i in range(n + 1):
            self._cp(src + i, dst + i, 0)

    def _nib_suma(self, a, c, cin, out, cout):
        """out = (a + c + cin) mod 16; cout = floor(.../16).  a,c,cin <= 15/1."""
        b = self.b
        w = self.w
        s, lt, t, u, tmp, nlt = w, w + 1, w + 2, w + 3, w + 4, w + 5
        b.clear(s)
        self._copia(a, s)
        self._cp(c, s, 0)
        self._cp(cin, s, 0)
        for x in (lt, t, u, tmp):
            b.clear(x)
        self._blt(s, self.k16, lt, t, u, tmp, self.w + 70)
        self._copia(s, out)
        b.clear(cout)
        self._bnot(lt, nlt, tmp, self.w + 70)
        def reduce():
            b.sub(out, 16)
            b.set(cout, 1)
        b.if_(nlt, reduce)

    def _cmp_mag(self, x, y, lt, eq, n=N_FIJO):
        """lt = (|x| < |y|), eq = (|x| == |y|).  lt y eq se sobrescriben."""
        b = self.b
        w = self.w
        small, same, dec, ne = w + 4, w + 1, w + 2, w + 3
        great, tmp, t, u = w + 8, w + 5, w + 6, w + 7
        b.clear(lt)
        b.clear(eq)
        b.clear(dec)
        b.clear(ne)
        for i in range(n - 1, -1, -1):
            xi = x + 1 + i
            yi = y + 1 + i
            self._blt(xi, yi, small, t, u, tmp, w + 70)
            self._blt(yi, xi, great, t, u, tmp, w + 70)
            b.clear(same)
            b.set(same, 1)
            c = w + 9
            b.clear(c)
            self._cp(small, c)
            def quita():
                b.clear(same)
            b.if_(c, quita)
            b.clear(c)
            self._cp(great, c)
            b.if_(c, quita)
            cs = w + 10
            b.clear(cs)
            self._cp(same, cs)
            b.if_zero(cs, lambda: b.set(ne, 1), tmp)
            def decidir():
                b.clear(tmp)
                b.set(dec, 1)
                b.clear(lt)
                self._cp(small, lt)
            b.if_zero(dec, lambda: b.if_zero(same, decidir, tmp), tmp)
        self._izero(ne, eq, w + 5, w + 70)
        for z in (small, same, dec, ne, great, tmp, t, u, w + 5, w + 9, w + 10):
            b.clear(z)

    def _mag_suma(self, x, y, dst, n=N_FIJO):
        """dst = |x| + |y| (nibbles; sin signo).  dst distinto de x,y."""
        b = self.b
        w = self.w
        carry, outtmp, cout = w + 12, w + 13, w + 14
        b.clear(carry)
        b.clear(outtmp)
        b.clear(cout)
        for i in range(n):
            self._nib_suma(x + 1 + i, y + 1 + i, carry, outtmp, cout)
            self._copia(outtmp, dst + 1 + i)
            self._copia(cout, carry)
        b.clear(carry)
        b.clear(outtmp)
        b.clear(cout)

    def _mag_resta(self, x, y, dst, n=N_FIJO):
        """dst = |x| - |y| suponiendo |x| >= |y|."""
        b = self.b
        w = self.w
        borrow, tcell, lt, t, u, tmp, outtmp = (w + 12, w + 13, w + 14,
                                                w + 15, w + 16, w + 17, w + 18)
        b.clear(borrow)
        for i in range(n):
            xi = x + 1 + i
            yi = y + 1 + i
            b.clear(tcell)
            self._cp(yi, tcell, 0)
            self._cp(borrow, tcell, 0)
            for z in (lt, t, u, tmp):
                b.clear(z)
            self._blt(xi, tcell, lt, t, u, tmp, self.w + 70)
            b.clear(outtmp)
            self._copia(xi, outtmp)
            self._sub_cell(outtmp, tcell, tmp)
            b.clear(borrow)
            def corrige():
                b.add(outtmp, 16)
                b.set(borrow, 1)
            b.if_(lt, corrige)
            self._copia(outtmp, dst + 1 + i)
        b.clear(borrow)
        b.clear(tcell)
        b.clear(outtmp)
        b.clear(lt)

    def _mag_mul(self, x, y, res, n=N_FIJO):
        """res (2n nibbles sin signo) = |x| * |y| por sumas desplazadas."""
        b = self.b
        w = self.w
        cnt, carry, outtmp, cout, zero = (w + 10, w + 11, w + 12, w + 13,
                                          w + 14)
        b.clear(zero)
        for i in range(2 * n):
            b.clear(res + i)
        for i in range(n):
            self._copia(y + 1 + i, cnt)
            def cuerpo_i():
                b.clear(carry)
                for j in range(n):
                    pos = i + j
                    self._nib_suma(res + pos, x + 1 + j, carry,
                                   outtmp, cout)
                    self._copia(outtmp, res + pos)
                    self._copia(cout, carry)
                for pos in range(i + n, 2 * n):
                    self._nib_suma(res + pos, zero, carry, outtmp, cout)
                    self._copia(outtmp, res + pos)
                    self._copia(cout, carry)
                b.sub(cnt, 1)
            b.while_(cnt, cuerpo_i)
        b.clear(cnt)
        b.clear(carry)
        b.clear(outtmp)
        b.clear(cout)
        b.clear(zero)

    def multiplica(self, x, y, dst, n=N_NORM):
        """dst = x * y en coma fija (se truncan los FRAC nibbles bajos)."""
        b = self.b
        w = self.w
        res = w + 20
        signo = w + 15
        self._xor01(x, y, signo)
        self._mag_mul(x, y, res, n)
        for i in range(n):
            self._copia(res + FRAC + i, dst + 1 + i)
        b.clear(dst)
        self._cp(signo, dst)
        nz = w + 19
        b.clear(nz)
        for i in range(n):
            self._cp(dst + 1 + i, nz)
        zflag = w + 18
        self._izero(nz, zflag, w + 16, w + 70)
        def anula():
            b.clear(dst)
        b.if_(zflag, anula)
        b.clear(nz)
        b.clear(signo)
        b.clear(w + 16)
        b.clear(w + 18)

    def suma(self, x, y, dst, n=N_FIJO):
        """dst = x + y con signo (dst distinto de x e y)."""
        b = self.b
        w = self.w
        celdas = list(range(16, 41)) + list(range(40, 40 + n + 1))
        for k in celdas:
            b.clear(w + k)
        lt, eq = w + 30, w + 31
        self._cmp_mag(x, y, lt, eq, n)
        sx, sy = x, y
        distsig, sameflag, tmp = w + 33, w + 34, w + 35
        self._xor01(sx, sy, distsig)
        self._izero(distsig, sameflag, tmp, self.w + 70)
        b.clear(tmp)
        tmpnum = w + 40
        resnum = w + 40
        def copia_num(origen, signo):
            for i in range(1, n + 1):
                self._copia(origen + i, dst + i)
            b.clear(dst)
            if signo is not None:
                self._cp(signo, dst, 0)
            b.clear(dst) if signo is None else None
        def rama_suma():
            self._mag_suma(x, y, resnum, n)
            for i in range(1, n + 1):
                self._copia(resnum + i, dst + i)
            b.clear(dst)
            self._cp(sx, dst, 0)
        def caso_y_mayor():
            self._mag_resta(y, x, resnum, n)
            for i in range(1, n + 1):
                self._copia(resnum + i, dst + i)
            b.clear(dst)
            self._cp(sy, dst, 0)
        def caso_x_mayor():
            self._mag_resta(x, y, resnum, n)
            for i in range(1, n + 1):
                self._copia(resnum + i, dst + i)
            b.clear(dst)
            self._cp(sx, dst, 0)
        def rama_resta():
            cond_lt = w + 36
            b.clear(cond_lt)
            self._cp(lt, cond_lt, 0)
            b.if_(cond_lt, caso_y_mayor)
            nlt = w + 37
            b.clear(nlt)
            self._izero(lt, nlt, tmp, self.w + 70)
            b.clear(tmp)
            b.if_(nlt, caso_x_mayor)
        cond_d = w + 38
        cond_s = w + 39
        b.clear(cond_d)
        b.clear(cond_s)
        self._cp(distsig, cond_d, 0)
        self._cp(sameflag, cond_s, 0)
        b.if_(cond_d, rama_resta)
        b.if_(cond_s, rama_suma)
        nz = w + 19
        b.clear(nz)
        for i in range(n):
            self._cp(dst + 1 + i, nz, 0)
        zflag = w + 18
        b.clear(zflag)
        self._izero(nz, zflag, w + 16, self.w + 70)
        def anula():
            b.clear(dst)
        b.if_(zflag, anula)
        b.clear(nz)
        b.clear(lt)
        b.clear(eq)
        b.clear(distsig)
        b.clear(sameflag)

    def negar(self, x, dst, n=N_FIJO):
        """dst = -x."""
        b = self.b
        self.copiar(x, dst, n)
        nz = self.w + 19
        b.clear(nz)
        for i in range(n):
            self._cp(dst + 1 + i, nz, 0)
        zflag = self.w + 18
        b.clear(zflag)
        self._izero(nz, zflag, self.w + 16, self.w + 70)
        no_zero = self.w + 17
        b.clear(no_zero)
        b.set(no_zero, 1)
        def quita():
            b.clear(no_zero)
        b.if_(zflag, quita)
        def invierte():
            b.set(dst, 1)
            def a0():
                b.clear(dst)
            b.if_(dst, lambda: None)
        def inv():
            s = self.w + 35
            b.clear(s)
            self._cp(dst, s, 0)
            b.clear(dst)
            b.set(dst, 1)
            def resta1():
                b.sub(dst, 1)
            b.if_(s, lambda: b.clear(dst))
        b.if_(no_zero, inv)
        b.clear(nz)
        b.clear(zflag)
        b.clear(no_zero)

    def resta(self, x, y, dst, n=N_FIJO):
        """dst = x - y (dst distinto de x e y; usa un temporal en w)."""
        b = self.b
        w = self.w
        negy = w + 52
        for i in range(n + 1):
            b.clear(negy + i)
        self.negar(y, negy, n)
        self.suma(x, negy, dst, n)
        for i in range(n + 1):
            b.clear(negy + i)

    def _menor(self, x, y, out, n=N_FIJO):
        """out = 1 si x < y (con signo), si no 0.  Conserva x e y."""
        b = self.b
        w = self.w
        for k in range(20, 41):
            b.clear(w + k)
        lt, eq = w + 20, w + 21
        self._cmp_mag(x, y, lt, eq, n)
        dist = w + 29
        self._xor01(x, y, dist)
        mismo = w + 24
        self._izero(dist, mismo, w + 23, w + 70)
        mayor = w + 25
        b.set(mayor, 1)
        cond = w + 26
        self._copia(lt, cond)
        b.if_(cond, lambda: b.clear(mayor))
        self._copia(eq, cond)
        b.if_(cond, lambda: b.clear(mayor))
        spos = w + 27
        self._izero(x, spos, w + 28, w + 70)
        b.clear(out)
        nd = w + 30
        self._izero(mismo, nd, w + 28, w + 70)
        c = w + 31
        self._copia(nd, c)
        def pon_signo():
            b.clear(out)
            self._copia(x, out)
        b.if_(c, pon_signo)
        c2 = w + 32
        self._copia(mismo, c2)
        def rama_mismo():
            cs = w + 33
            self._copia(spos, cs)
            def rama_pos():
                b.clear(out)
                self._copia(lt, out)
            b.if_(cs, rama_pos)
            cn = w + 34
            self._izero(spos, cn, w + 28, w + 70)
            def rama_neg():
                b.clear(out)
                self._copia(mayor, out)
            b.if_(cn, rama_neg)
        b.if_(c2, rama_mismo)
        for k in (20, 21, 24, 25, 27, 29, 30, 31, 32, 33, 34):
            b.clear(w + k)

    def limitar(self, x, lo, hi, dst, n=N_FIJO):
        """dst = min(hi, max(lo, x)) con números fijos con signo."""
        b = self.b
        w = self.w
        f1, f2 = w + 60, w + 61
        b.clear(f1)
        b.clear(f2)
        self._menor(x, lo, f1, n)
        self._menor(hi, x, f2, n)
        self.copiar(x, dst, n)
        c = w + 62
        self._copia(f1, c)
        b.if_(c, lambda: self.copiar(lo, dst, n))
        c2 = w + 63
        self._copia(f2, c2)
        b.if_(c2, lambda: self.copiar(hi, dst, n))
        b.clear(f1)
        b.clear(f2)
        b.clear(c)
        b.clear(c2)

    def a_byte(self, x, out):
        """Convierte un número NORM en unidades de byte (0..255) a byte redondeado."""
        b = self.b
        tmp = self.M.rz + 120
        for i in range(1 + N_NORM):
            b.clear(tmp + i)
        self.suma(x, self.M.cte(1), tmp, N_NORM)
        b.clear(out)
        self._cp(tmp + 1 + 4, out, 0)
        for _ in range(16):
            self._cp(tmp + 1 + 5, out, 0)
        for i in range(1 + N_NORM):
            b.clear(tmp + i)



    def _cmp_arr(self, a, b, L, lt, eq):
        """Compara dos arreglos de L nibles sin signo: lt = A<B, eq = A==B."""
        b_ = self.b
        w = self.w
        lt_i, gt_i = w + 20, w + 21
        same, dec, ne = w + 22, w + 23, w + 24
        tmp, t, u, c = w + 25, w + 26, w + 27, w + 28
        for z in (lt, eq, dec, ne):
            b_.clear(z)
        for i in range(L - 1, -1, -1):
            self._blt(a + i, b + i, lt_i, t, u, tmp, w + 70)
            self._blt(b + i, a + i, gt_i, t, u, tmp, w + 70)
            b_.clear(same)
            b_.set(same, 1)
            b_.clear(c)
            self._cp(lt_i, c)
            b_.if_(c, lambda: b_.clear(same))
            b_.clear(c)
            self._cp(gt_i, c)
            b_.if_(c, lambda: b_.clear(same))
            cs = w + 29
            b_.clear(cs)
            self._cp(same, cs)
            b_.if_zero(cs, lambda: b_.set(ne, 1), tmp)
            def decidir():
                b_.clear(tmp)
                b_.set(dec, 1)
                b_.clear(lt)
                self._cp(lt_i, lt)
            b_.if_zero(dec, lambda: b_.if_zero(same, decidir, tmp), tmp)
        self._izero(ne, eq, tmp, w + 70)
        for z in (lt_i, gt_i, same, dec, ne, tmp, t, u, c, w + 29):
            b_.clear(z)

    def _sub_arr(self, a, b, dst, L):
        """dst = A - B (A >= B) en arreglos de L nibbles sin signo."""
        b_ = self.b
        w = self.w
        borrow, tcell, lt, t, u, tmp, outtmp = (w + 28, w + 29, w + 30,
                                               w + 31, w + 32, w + 33,
                                               w + 34)
        b_.clear(borrow)
        for i in range(L):
            for z in (tcell, lt, t, u, tmp, outtmp):
                b_.clear(z)
            self._cp(b + i, tcell, 0)
            self._cp(borrow, tcell, 0)
            self._blt(a + i, tcell, lt, t, u, tmp, self.w + 70)
            self._copia(a + i, outtmp)
            self._sub_cell(outtmp, tcell, tmp)
            b_.clear(borrow)
            def corrige():
                b_.add(outtmp, 16)
                b_.set(borrow, 1)
            b_.if_(lt, corrige)
            self._copia(outtmp, dst + i)
        for z in (borrow, tcell, lt, t, u, tmp, outtmp):
            b_.clear(z)

    def _suma_const_arr(self, arr, L, c, zero):
        """arr += c (c <= 15) con acarreo en base 16."""
        b_ = self.b
        w = self.w
        outtmp, cout = w + 60, w + 61
        carry = w + 62
        b_.clear(carry)
        b_.set(carry, c)
        b_.clear(zero)
        for i in range(L):
            b_.clear(outtmp)
            b_.clear(cout)
            self._nib_suma(arr + i, zero, carry, outtmp, cout)
            self._copia(outtmp, arr + i)
            self._copia(cout, carry)
        for z in (carry, outtmp, cout):
            b_.clear(z)

    def raiz(self, x, dst, n=N_POS):
        """dst = sqrt(x) en coma fija Q16.16 (x >= 0 y x < 65536).

        Raíz dígito a dígito en base 16 sobre 6 nibbles de resultado (basta
        para valores < 256, que es el rango útil de la geometría normalizada).
        El radicando es x_mag * 16^4 en 12 nibbles; cada paso trae un par de
        nibbles y resta los impares 2*R*16+1, +3, ... (hasta 15 veces).
        """
        b_ = self.b
        w = self.w
        nr = 6
        Lrem = 2 * nr + 2
        v = self.M.rz
        rad = v
        rem = v + 2 * nr
        root = rem + Lrem
        trial = root + nr
        digit = trial + Lrem
        carry = digit + 1
        zero = digit + 2
        for i in range(64):
            b_.clear(v + i)
        for i in range(n):
            b_.copy(x + 1 + i, rad + FRAC + i, 0)
        for paso in range(nr):
            alto = 2 * (nr - 1 - paso)
            for i in range(Lrem - 1, 1, -1):
                b_.clear(rem + i)
                b_.copy(rem + i - 2, rem + i, 0)
            b_.clear(rem)
            b_.clear(rem + 1)
            b_.copy(rad + alto, rem, 0)
            b_.copy(rad + alto + 1, rem + 1, 0)
            for i in range(Lrem):
                b_.clear(trial + i)
            b_.set(trial, 1)
            b_.clear(carry)
            for i in range(nr):
                outn = w + 63
                b_.clear(outn)
                self._nib_suma(root + i, root + i, carry, outn, w + 64)
                self._cp(outn, trial + i + 1)
                b_.clear(carry)
                self._cp(w + 64, carry)
            b_.clear(digit)
            lt_f = w + 65
            eq_f = w + 66
            ge = w + 67
            cond = w + 68
            for z in (lt_f, eq_f, ge, cond, w + 69, w + 70):
                b_.clear(z)
            self._cmp_arr(rem, trial, Lrem, lt_f, eq_f)
            self._bnot(lt_f, ge, w + 70, w + 69)
            def cuerpo_trial():
                self._sub_arr(rem, trial, rem, Lrem)
                self._suma_const_arr(trial, nr + 1, 2, zero)
                b_.add(digit, 1)
                for z in (lt_f, eq_f, cond, w + 70):
                    b_.clear(z)
                self._cmp_arr(rem, trial, Lrem, lt_f, eq_f)
                self._bnot(lt_f, cond, w + 70, w + 69)
                b_.clear(ge)
                b_.copy(cond, ge, 0)
            b_.while_(ge, cuerpo_trial)
            for i in range(nr - 1, 0, -1):
                b_.clear(root + i)
                b_.copy(root + i - 1, root + i, 0)
            b_.clear(root)
            b_.copy(digit, root, 0)
        b_.clear(dst)
        for i in range(n):
            b_.clear(dst + 1 + i)
        for i in range(nr):
            b_.copy(root + i, dst + 1 + i, 0)
        for i in range(64):
            b_.clear(v + i)
        b_.clear(trial)
        b_.clear(w + 63)


def idx_get(b, M, base, idx, out, tmp):
    """out = base[idx]; conserva idx.  `base + idx` queda a la izquierda del pasillo."""
    A = M.pasillo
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
    b.copy(A, out, tmp)
    b.clear(A)


def idx_set(b, M, base, idx, val, tmp):
    """base[idx] = val; conserva idx y val."""
    A = M.pasillo
    for d in range(4):
        b.clear(A + d)
    b.clear(tmp)
    b.copy(idx, A, tmp)
    b.add(A, 1)
    b.clear(A + 2)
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


def _mul_nib(b, x, y, out, cnt):
    """out = x * y para nibbles 0..15; x, y se conservan (bucles <= 15)."""
    b.clear(out)
    b.clear(cnt)
    b.copy(y, cnt, 0)
    def cuerpo():
        b.copy(x, out, 0)
        b.sub(cnt, 1)
    b.while_(cnt, cuerpo)
    b.clear(cnt)


def _divmod16(b, x, q, r, k16, s):
    """q = x // 16, r = x % 16 para x <= 255; conserva x.  Usa 5 celdas en s."""
    lt, ge, t, u, tmp = s, s + 1, s + 2, s + 3, s + 4
    b.clear(q)
    b.clear(r)
    b.copy(x, r, 0)
    for _ in range(15):
        for z in (lt, ge, t, u, tmp):
            b.clear(z)
        b.lt(r, k16, lt, t, u, tmp, 0)
        b.is_zero(lt, ge, tmp, 0)
        def resta():
            b.sub(r, 16)
            b.add(q, 1)
        b.if_(ge, resta)
    for z in (lt, ge, t, u, tmp):
        b.clear(z)


WBYTE = 64


def _mul8_hi(b, M, a, c, out):
    """out = floor(a*c/256) para bytes a, c (0..255)."""
    w = M.rz + WBYTE
    al, ah, cl, ch, q, r, p1, p2, p3, q2, cnt = [w + i for i in range(11)]
    sc = w + 12
    for z in (al, ah, cl, ch, q, r, p1, p2, p3, q2, cnt):
        b.clear(z)
    for z in range(5):
        b.clear(sc + z)
    _divmod16(b, a, ah, al, M.k16, sc)
    _divmod16(b, c, ch, cl, M.k16, sc)
    _mul_nib(b, al, cl, p1, cnt)
    _divmod16(b, p1, q, r, M.k16, sc)
    _mul_nib(b, al, ch, p2, cnt)
    _mul_nib(b, ah, cl, p3, cnt)
    t = r
    b.clear(t)
    b.copy(p2, t, 0)
    b.copy(p3, t, 0)
    b.copy(q, t, 0)
    b.clear(q2)
    for _ in range(30):
        for z in (sc, sc + 1, sc + 2, sc + 3, sc + 4):
            b.clear(z)
        b.lt(t, M.k16, sc, sc + 2, sc + 3, sc + 4, 0)
        b.is_zero(sc, sc + 1, sc + 4, 0)
        def resta():
            b.sub(t, 16)
            b.add(q2, 1)
        b.if_(sc + 1, resta)
    _mul_nib(b, ah, ch, out, cnt)
    b.copy(q2, out, 0)
    for z in (al, ah, cl, ch, q, r, p1, p2, p3, q2, cnt):
        b.clear(z)
    for z in range(5):
        b.clear(sc + z)


def interp8(b, M, s0, s1, frac, out):
    """Interpolación de bytes: s0 + (s1-s0)*frac/256, redondeando hacia abajo."""
    w = M.rz + 96
    dif, inc, menor, cond, t, u, tmp = [w + i for i in range(7)]
    nmenor, ncond = w + 7, w + 8
    for z in (dif, inc, menor, cond, t, u, tmp, nmenor, ncond):
        b.clear(z)
    b.lt(s1, s0, menor, t, u, tmp, 0)
    b.clear(nmenor)
    b.not_(menor, nmenor, tmp, 0)
    def rama_neg():
        b.clear(dif)
        b.clear(tmp)
        b.copy(s0, dif, tmp)
        b.sub_cell(dif, s1, tmp)
        b.clear(tmp)
    def rama_pos():
        b.clear(dif)
        b.clear(tmp)
        b.copy(s1, dif, tmp)
        b.sub_cell(dif, s0, tmp)
        b.clear(tmp)
    b.if_(menor, rama_neg)
    b.if_(nmenor, rama_pos)
    _mul8_hi(b, M, dif, frac, inc)
    b.clear(cond)
    b.lt(s1, s0, cond, t, u, tmp, 0)
    def resta():
        b.clear(out)
        b.clear(tmp)
        b.copy(s0, out, tmp)
        b.sub_cell(out, inc, tmp)
        b.clear(tmp)
    b.if_(cond, resta)
    b.clear(cond)
    b.lt(s1, s0, cond, t, u, tmp, 0)
    b.clear(ncond)
    b.not_(cond, ncond, tmp, 0)
    def suma():
        b.clear(out)
        b.clear(tmp)
        b.copy(s0, out, tmp)
        b.copy(inc, out, tmp)
    b.if_(ncond, suma)
    for z in (dif, inc, menor, cond, t, u, tmp, nmenor, ncond):
        b.clear(z)


def _triple(v):
    """Convierte un escalar o tupla de 1/3 componentes en una tupla de 3 floats."""
    if isinstance(v, (int, float)):
        return (float(v), float(v), float(v))
    r = tuple(float(x) for x in v)
    if len(r) == 1:
        return (r[0], r[0], r[0])
    assert len(r) == 3, v
    return r


def _fijar_ctes(b, M):
    """Inicializa las constantes compartidas del bloque ctes."""
    f = Fijo(b, M)
    for idx, val in ((0, 1.0), (1, 0.5), (2, 255.0), (3, 0.0),
                     (4, 1.0 / 255.0)):
        f.fijar(M.cte(idx), val, N_POS)


def _es_cero(b, src, out, tmp, f):
    """out = 1 si la celda src vale 0; tmp debe valer 0 y queda 0."""
    b.set(out, 1)
    b.clear(tmp)
    f._cp(src, tmp)
    def quita():
        b.clear(out)
    b.if_(tmp, quita)


def p2num(M, i):
    """Dirección del número NORM i del bloque de parámetros de tipo 2."""
    return M.dir_num(M.p2, i, N_NORM)


def p0pos(M, i):
    """Dirección del número POS i del bloque de parámetros de tipo 0."""
    base = M.p0 + 12 * (1 + N_NORM)
    return base + i * (1 + N_POS)


def panum(M, i):
    """Dirección del número POS i de parámetros axiales."""
    return M.dir_num(M.pa, i, N_POS)


def prnum(M, i):
    """Dirección del número POS i de parámetros radiales."""
    return M.dir_num(M.pr, i, N_POS)


def preparar_tipo2(b, M, c0, c1, exponente=1, dominio=(0.0, 1.0),
                   rango=((0.0, 1.0), (0.0, 1.0), (0.0, 1.0))):
    """Vuelca en celdas la FunctionType 2: C0, C1, N, Domain y Range.

    `c0` y `c1` son componentes normalizados 0..1 (escalar o tupla de 3); se
    guardan en unidades de byte (x255) en formato NORM.  `exponente` es un
    entero >= 0 que el constructor lee de una celda (bucle de N productos).
    `rango` son tres pares (lo, hi) dentro de 0..1.  Emite inicializaciones
    de celdas antes del código del constructor de LUT.
    """
    assert isinstance(exponente, int) and 0 <= exponente <= 64
    c0 = _triple(c0)
    c1 = _triple(c1)
    f = Fijo(b, M)
    for i in range(3):
        f.fijar(p2num(M, i), c0[i] * 255.0, N_NORM)
        f.fijar(p2num(M, 3 + i), c1[i] * 255.0, N_NORM)
    f.fijar(p2num(M, 6), float(dominio[0]), N_NORM)
    f.fijar(p2num(M, 7), float(dominio[1]), N_NORM)
    for i in range(3):
        lo, hi = rango[i]
        assert 0.0 <= lo <= hi <= 1.0
        f.fijar(p2num(M, 8 + i), float(lo) * 255.0, N_NORM)
        f.fijar(p2num(M, 11 + i), float(hi) * 255.0, N_NORM)
    b.set(M.p2_exp, exponente)


def preparar_tipo0(b, M, muestras, dominio=(0.0, 1.0), encode=None,
                   decode=None, rango=((0.0, 1.0), (0.0, 1.0), (0.0, 1.0)),
                   dominio_sombra=(0.0, 1.0)):
    """Prepara una FunctionType 0 muestreada 1D de hasta 3 componentes.

    `muestras` es una lista de componentes normalizados 0..1 (escalares o
    tuplas de 3); se pliegan Decode y Range en la tabla `M.tabla` (bytes
    0..255 ya decodificados, una terna por muestra), de modo que la
    interpolación del BF sólo necesita interpolar bytes.  `dominio`,
    `encode`, `decode` y `rango` tienen el sentido PDF; `dominio_sombra` = (d0,d1)
    mapea el parámetro t de la LUT (0..1) a la entrada x de la función.
    Emite la inicialización de la tabla y de los coeficientes afines del
    muestreo; el constructor de LUT evalúa e = a*t + b en celdas POS.
    """
    n = len(muestras)
    assert n >= 1 and M.con_tabla and n <= M.max_muestras
    if encode is None:
        encode = (0.0, float(n - 1))
    if decode is None:
        decode = ((0.0, 1.0), (0.0, 1.0), (0.0, 1.0))
    muestras = [_triple(m) for m in muestras]
    f = Fijo(b, M)
    for i in range(n):
        for c in range(3):
            dlo, dhi = decode[c]
            lo_r, hi_r = rango[c]
            v = dlo + muestras[i][c] * (dhi - dlo)
            v = min(hi_r, max(lo_r, v))
            byte = max(0, min(255, int(round(v * 255.0))))
            b.set(M.tabla + 3 * i + c, byte)
    d0, d1 = float(dominio[0]), float(dominio[1])
    e0, e1 = float(encode[0]), float(encode[1])
    sd0, sd1 = float(dominio_sombra[0]), float(dominio_sombra[1])
    if abs(d1 - d0) < 1e-15:
        a = 0.0
        bb = e0
    else:
        pend = (e1 - e0) / (d1 - d0)
        a = (sd1 - sd0) * pend
        bb = e0 + (sd0 - d0) * pend
    f.fijar(p0pos(M, 0), a, N_POS)
    f.fijar(p0pos(M, 1), bb, N_POS)
    f.fijar(p0pos(M, 2), float(n - 1), N_POS)
    b.set(M.p0_n, n - 1)


def _scan_lut_constante(b, M):
    """Recorre la LUT y pone M.lut_const = 1 si las 256 paradas son iguales."""
    f = Fijo(b, M, w_base=M.vars + 380)
    tmp_idx = M.vars + 470
    cnt = M.vars + 471
    val = M.vars + 472
    ref = M.vars + 473
    diff = M.vars + 474
    neq = M.vars + 475
    cond = M.vars + 476
    tmp = M.rz + 140
    for z in (tmp_idx, cnt, val, ref, diff, neq, cond, tmp):
        b.clear(z)
    b.set(M.lut_const, 1)
    for ch in range(3):
        b.clear(ref)
        b.copy(M.lut + ch, ref, tmp)
        b.set(tmp_idx, 3 + ch)
        b.set(cnt, 255)
        def vuelta():
            idx_get(b, M, M.lut, tmp_idx, val, M.pasillo + 6)
            c_lt, c_gt = M.vars + 478, M.vars + 479
            c_t, c_u, c_tmp, c_scr = M.vars + 480, M.vars + 481, M.vars + 482, M.vars + 483
            for z in (c_lt, c_gt, c_t, c_u, c_tmp, c_scr):
                b.clear(z)
            b.lt(val, ref, c_lt, c_t, c_u, c_tmp, c_scr)
            for z in (c_t, c_u, c_tmp, c_scr):
                b.clear(z)
            b.lt(ref, val, c_gt, c_t, c_u, c_tmp, c_scr)
            for z in (c_t, c_u, c_tmp, c_scr):
                b.clear(z)
            b.clear(neq)
            f._cp(c_lt, neq)
            f._cp(c_gt, neq)
            b.clear(cond)
            f._cp(neq, cond)
            def limpia():
                b.clear(M.lut_const)
            b.if_(cond, limpia)
            b.add(tmp_idx, 3)
            b.sub(cnt, 1)
        b.while_(cnt, vuelta)
    for z in (tmp_idx, cnt, val, ref, diff, neq, cond, tmp):
        b.clear(z)


def _copia_num_local(f, src, dst, n):
    """Copia un número fijo de src a una variable local cercana al trabajo."""
    f.copiar(src, dst, n)


def emitir_construir_lut_tipo2(b, M):
    """Emite el constructor de LUT RGB de 256 paradas para FunctionType 2.

    Lee C0, C1, Domain, Range, exponente y sus celdas locales; por cada
    parada t=i/255 (i=0..255) calcula x = d0 + t*(d1-d0), p = x^N (bucle de
    N productos fijos), comp = clamp(C0 + (C1-C0)*p, Range), la cuantiza a
    byte y la escribe en M.lut.  Al terminar fija M.lut_const.
    """
    f = Fijo(b, M, w_base=M.vars + 200)
    _fijar_ctes(b, M)
    vb = M.vars
    def num(i):
        return vb + i * 7
    L_C0, L_C1, L_D0, L_D1 = 0, 3, 6, 7
    L_RLO, L_RHI = 8, 11
    L_T, L_X, L_PROD, L_P, L_COL = 14, 15, 16, 17, 18
    L_DOMDIFF, L_CDIFF, L_UNO, L_STEP = 19, 20, 23, 24
    for i in range(3):
        _copia_num_local(f, p2num(M, i), num(L_C0 + i), N_NORM)
        _copia_num_local(f, p2num(M, 3 + i), num(L_C1 + i), N_NORM)
        _copia_num_local(f, p2num(M, 8 + i), num(L_RLO + i), N_NORM)
        _copia_num_local(f, p2num(M, 11 + i), num(L_RHI + i), N_NORM)
    _copia_num_local(f, p2num(M, 6), num(L_D0), N_NORM)
    _copia_num_local(f, p2num(M, 7), num(L_D1), N_NORM)
    _copia_num_local(f, M.cte(0), num(L_UNO), N_NORM)
    _copia_num_local(f, M.cte(4), num(L_STEP), N_NORM)
    f.resta(num(L_D1), num(L_D0), num(L_DOMDIFF), N_NORM)
    for c in range(3):
        f.resta(num(L_C1 + c), num(L_C0 + c), num(L_CDIFF + c), N_NORM)
    b.set(vb + 175, 0)
    b.set(vb + 176, 256)
    b.set(vb + 178, 0)
    exp_local = vb + 177
    b.clear(exp_local)
    f._cp(M.p2_exp, exp_local)
    V_LI = vb + 175
    V_I = vb + 176
    V_EXP = exp_local
    V_NCNT = vb + 178
    V_TMP = vb + 179
    V_BCELL = vb + 180
    V_IDX = vb + 181
    V_TMP2 = vb + 182
    for z in (V_NCNT, V_TMP, V_IDX, V_TMP2):
        b.clear(z)
    f.cero(num(L_T), N_NORM)
    def paso():
        f.multiplica(num(L_T), num(L_DOMDIFF), num(L_PROD), N_NORM)
        f.suma(num(L_D0), num(L_PROD), num(L_X), N_NORM)
        f.copiar(num(L_UNO), num(L_P), N_NORM)
        b.clear(V_NCNT)
        f._cp(V_EXP, V_NCNT)
        def bucle_exp():
            f.multiplica(num(L_P), num(L_X), num(L_PROD), N_NORM)
            f.copiar(num(L_PROD), num(L_P), N_NORM)
            b.sub(V_NCNT, 1)
        b.while_(V_NCNT, bucle_exp)
        for c in range(3):
            f.multiplica(num(L_CDIFF + c), num(L_P), num(L_PROD), N_NORM)
            f.suma(num(L_C0 + c), num(L_PROD), num(L_COL), N_NORM)
            f.limitar(num(L_COL), num(L_RLO + c), num(L_RHI + c),
                      num(L_PROD), N_NORM)
            f.a_byte(num(L_PROD), V_BCELL)
            b.clear(V_IDX)
            f._cp(V_LI, V_IDX)
            if c:
                b.add(V_IDX, c)
            idx_set(b, M, M.lut, V_IDX, V_BCELL, M.pasillo + 6)
        b.add(V_LI, 3)
        f.suma(num(L_T), num(L_STEP), num(L_PROD), N_NORM)
        f.copiar(num(L_PROD), num(L_T), N_NORM)
        b.sub(V_I, 1)
    b.while_(V_I, paso)
    _scan_lut_constante(b, M)


def emitir_construir_lut_tipo0(b, M):
    """Emite el constructor de LUT RGB de 256 paradas para FunctionType 0.

    La tabla M.tabla contiene bytes ya decodificados; por parada calcula
    e = clamp(a*t+b, 0, N-1) en POS, separa índice (byte de sus nibbles 4/5)
    y fracción de 8 bits (byte de sus nibbles 2/3), lee las muestras i e i+1
    con el pasillo y las interpola en bytes.  Fija M.lut_const al terminar.
    """
    f = Fijo(b, M, w_base=M.vars + 200)
    _fijar_ctes(b, M)
    vb = M.vars
    def num(i):
        return vb + i * 9
    L_SLOPE, L_OFF, L_MAXE, L_T, L_E, L_PROD, L_STEP = 0, 1, 2, 3, 4, 5, 6
    _copia_num_local(f, p0pos(M, 0), num(L_SLOPE), N_POS)
    _copia_num_local(f, p0pos(M, 1), num(L_OFF), N_POS)
    _copia_num_local(f, p0pos(M, 2), num(L_MAXE), N_POS)
    _copia_num_local(f, M.cte(4), num(L_STEP), N_POS)
    plain = 7 * 9
    V_IDX = vb + plain
    V_I = V_IDX + 1
    V_LI = V_IDX + 2
    V_FRAC = V_IDX + 3
    V_S0 = V_IDX + 4
    V_S1 = V_IDX + 5
    V_OUT = V_IDX + 6
    V_IDX1 = V_IDX + 7
    V_CIDX = V_IDX + 8
    V_CIDX1 = V_IDX + 9
    V_LIC = V_IDX + 10
    V_MAXI = V_IDX + 11
    V_FLAG = V_IDX + 12
    V_T = V_IDX + 13
    V_U = V_IDX + 14
    V_TMP = V_IDX + 15
    V_TMP2 = V_IDX + 16
    for k in range(17):
        b.clear(vb + plain + k)
    b.clear(V_MAXI)
    f._cp(M.p0_n, V_MAXI)
    b.set(V_LI, 0)
    b.set(V_I, 256)
    f.cero(num(L_T), N_POS)
    b.clear(V_IDX)
    b.clear(V_IDX1)
    b.clear(V_CIDX)
    b.clear(V_CIDX1)
    b.clear(V_LIC)
    b.clear(V_FRAC)
    b.clear(V_FLAG)
    b.clear(V_TMP)
    b.clear(V_TMP2)
    def paso():
        f.multiplica(num(L_T), num(L_SLOPE), num(L_PROD), N_POS)
        f.suma(num(L_PROD), num(L_OFF), num(L_E), N_POS)
        f.limitar(num(L_E), M.cte(3), num(L_MAXE), num(L_PROD), N_POS)
        b.clear(V_IDX)
        f._cp(num(L_PROD) + 1 + 4, V_IDX)
        for _ in range(16):
            f._cp(num(L_PROD) + 1 + 5, V_IDX)
        b.clear(V_FRAC)
        f._cp(num(L_PROD) + 1 + 2, V_FRAC)
        for _ in range(16):
            f._cp(num(L_PROD) + 1 + 3, V_FRAC)
        for z in (V_T, V_U, V_TMP):
            b.clear(z)
        b.lt(V_IDX, V_MAXI, V_FLAG, V_T, V_U, V_TMP, f.w + 70)
        b.clear(V_IDX1)
        f._cp(V_IDX, V_IDX1)
        f._cp(V_FLAG, V_IDX1)
        for c in range(3):
            b.clear(V_CIDX)
            for _ in range(3):
                f._cp(V_IDX, V_CIDX)
            if c:
                b.add(V_CIDX, c)
            b.clear(V_CIDX1)
            for _ in range(3):
                f._cp(V_IDX1, V_CIDX1)
            if c:
                b.add(V_CIDX1, c)
            idx_get(b, M, M.tabla, V_CIDX, V_S0, M.pasillo + 6)
            idx_get(b, M, M.tabla, V_CIDX1, V_S1, M.pasillo + 6)
            interp8(b, M, V_S0, V_S1, V_FRAC, V_OUT)
            b.clear(V_LIC)
            f._cp(V_LI, V_LIC)
            if c:
                b.add(V_LIC, c)
            idx_set(b, M, M.lut, V_LIC, V_OUT, M.pasillo + 6)
        b.add(V_LI, 3)
        f.suma(num(L_T), num(L_STEP), num(L_PROD), N_POS)
        f.copiar(num(L_PROD), num(L_T), N_POS)
        b.sub(V_I, 1)
    b.while_(V_I, paso)
    _scan_lut_constante(b, M)


P_IDX = 400
P_FRAC = 401
P_IDX1 = 402
P_CIDX = 403
P_CIDX1 = 404
P_S0 = 405
P_S1 = 406
P_OUT = 407
P_T = 408
P_U = 409
P_TMP = 410
P_FLAG = 411
P_VALID = 412
P_COND = 413
P_LO = 414
P_HI = 415
P_LIC = 416
P_TMP2 = 417
P_POSOK = 440


def _partir_pos(b, M, f, vpos):
    """Separa un número POS en índice entero (nibbles 4/5) y fracción 8 bits."""
    idx = M.vars + P_IDX
    frac = M.vars + P_FRAC
    b.clear(idx)
    f._cp(vpos + 1 + 4, idx)
    for _ in range(16):
        f._cp(vpos + 1 + 5, idx)
    b.clear(frac)
    f._cp(vpos + 1 + 2, frac)
    for _ in range(16):
        f._cp(vpos + 1 + 3, frac)


def _colores_lut(b, M, f):
    """Con el índice/fracción de la LUT ya separados, calcula M.color_r/g/b."""
    v = M.vars
    idx, frac, idx1 = v + P_IDX, v + P_FRAC, v + P_IDX1
    s0, s1, out = v + P_S0, v + P_S1, v + P_OUT
    t, u, tmp, flag = v + P_T, v + P_U, v + P_TMP, v + P_FLAG
    for z in (t, u, tmp):
        b.clear(z)
    b.lt(idx, M.k255, flag, t, u, tmp, f.w + 70)
    b.clear(idx1)
    f._cp(idx, idx1)
    f._cp(flag, idx1)
    colores = (M.color_r, M.color_g, M.color_b)
    for c in range(3):
        cidx = v + P_CIDX
        cidx1 = v + P_CIDX1
        b.clear(cidx)
        for _ in range(3):
            f._cp(idx, cidx)
        if c:
            b.add(cidx, c)
        b.clear(cidx1)
        for _ in range(3):
            f._cp(idx1, cidx1)
        if c:
            b.add(cidx1, c)
        idx_get(b, M, M.lut, cidx, s0, M.pasillo + 6)
        idx_get(b, M, M.lut, cidx1, s1, M.pasillo + 6)
        interp8(b, M, s0, s1, frac, out)
        b.clear(colores[c])
        f._cp(out, colores[c])


def _pintar_desde_pos(b, M, f, vpos, extend, al_pixel, fb_idx):
    """Emite el pintado de un píxel a partir del número POS `vpos`.

    Con `extend=True` limita la posición a [0,255]; con `extend=False` sólo
    pinta si ya está en [0,255].  Calcula el color interpolado en la LUT y
    llama a `al_pixel(b, M)` si se pasó callback, o escribe M.color_r/g/b en
    `M.fb + 3*ÍNDICE` (usando la celda `fb_idx` como índice de píxel) si no.
    """
    v = M.vars
    valid, cond = v + P_VALID, v + P_COND
    lo, hi = v + P_LO, v + P_HI
    ok = v + P_POSOK
    if extend:
        f.limitar(vpos, M.cte(3), M.cte(2), ok, N_POS)
        b.set(valid, 1)
    else:
        f.copiar(vpos, ok, N_POS)
        f._menor(vpos, M.cte(3), lo, N_POS)
        f._menor(M.cte(2), vpos, hi, N_POS)
        b.set(valid, 1)
        b.clear(cond)
        f._cp(lo, cond)
        def quita():
            b.clear(valid)
        b.if_(cond, quita)
        b.clear(cond)
        f._cp(hi, cond)
        b.if_(cond, lambda: b.clear(valid))
    b.clear(cond)
    f._cp(valid, cond)
    def cuerpo():
        _partir_pos(b, M, f, ok)
        _colores_lut(b, M, f)
        if al_pixel is not None:
            al_pixel(b, M)
        elif M.fb is not None:
            lic = v + P_LIC
            colores = (M.color_r, M.color_g, M.color_b)
            for c in range(3):
                b.clear(lic)
                f._cp(fb_idx, lic)
                if c:
                    b.add(lic, c)
                idx_set(b, M, M.fb, lic, colores[c], M.pasillo + 6)
    b.if_(cond, cuerpo)


def preparar_axial(b, M, t_ini, dt_x, dt_y):
    """Vuelca los parámetros afines del sombreado axial en M.pa.

    `t_ini` es el parámetro t (0..1) en el centro del píxel (x0,y0) y `dt_x`,
    `dt_y` son los incrementos de t por píxel a la derecha y hacia abajo.
    El emisor los multiplica por 255 en BF para obtener la posición de LUT.
    """
    f = Fijo(b, M)
    f.fijar(panum(M, 0), float(t_ini), N_POS)
    f.fijar(panum(M, 1), float(dt_x), N_POS)
    f.fijar(panum(M, 2), float(dt_y), N_POS)


def _relleno_color_constante(b, M, f, ancho, alto, x0, y0, al_pixel, fb_idx):
    """Rellena la región con la parada 0 de la LUT (camino rápido constante)."""
    v = M.vars
    colores = (M.color_r, M.color_g, M.color_b)
    for c in range(3):
        b.clear(colores[c])
        f._cp(M.lut + c, colores[c])
    rc, cc = v + 262, v + 263
    if M.fb is not None or al_pixel is not None:
        b.set(fb_idx, 3 * (y0 * M.ancho + x0))
    b.set(M.color_pix, 4 * (y0 * M.ancho + x0))
    b.set(M.color_y, y0)
    b.set(rc, alto)
    def fila():
        b.set(M.color_x, x0)
        b.set(cc, ancho)
        def col():
            if al_pixel is not None:
                al_pixel(b, M)
            elif M.fb is not None:
                lic = v + P_LIC
                for c in range(3):
                    b.clear(lic)
                    f._cp(fb_idx, lic)
                    if c:
                        b.add(lic, c)
                    idx_set(b, M, M.fb, lic, colores[c], M.pasillo + 6)
            if M.fb is not None:
                b.add(fb_idx, 3)
            b.add(M.color_x, 1)
            b.add(M.color_pix, 4)
            b.sub(cc, 1)
        b.while_(cc, col)
        if M.fb is not None:
            salto = 3 * (M.ancho - ancho)
            if salto:
                b.add(fb_idx, salto)
        salto_pix = 4 * (M.ancho - ancho)
        if salto_pix:
            b.add(M.color_pix, salto_pix)
        b.add(M.color_y, 1)
        b.sub(rc, 1)
    b.while_(rc, fila)


def emitir_axial(b, M, x0=0, y0=0, ancho=None, alto=None, extend=True,
                 al_pixel=None):
    """Emite el pintor de un sombreado axial (tipo 2) sobre la región.

    - `x0,y0,ancho,alto`: región de píxeles de la página (por defecto toda).
    - `extend`: si es True, los píxeles fuera de t in [0,1] se pintan con la
      parada extrema (clampeo); si es False se dejan como estaban.
    - `al_pixel(b, M)`: callback opcional de generación, como en cobertura.py,
      ejecutado en cada píxel pintado con el color en M.color_r/g/b.  Si no
      se pasa, se escribe el framebuffer M.fb (3 celdas por píxel).
    - Camino rápido: si M.lut_const != 0 y extend=True, rellena la región con
      la parada 0 sin actualizar posiciones ni interpolar.
    """
    if ancho is None:
        ancho = M.ancho - x0
    if alto is None:
        alto = M.alto - y0
    assert x0 >= 0 and y0 >= 0 and ancho > 0 and alto > 0
    assert x0 + ancho <= M.ancho and y0 + alto <= M.alto
    if M.fb is None and al_pixel is None:
        raise ValueError('se necesita framebuffer o callback al_pixel')
    f = Fijo(b, M, w_base=M.vars + 100)
    _fijar_ctes(b, M)
    vb = M.vars
    def num(i):
        return vb + i * 9
    L_INI, L_SX, L_SY = 0, 1, 2
    L_POSROW, L_POS, L_TMP = 3, 4, 5
    _copia_num_local(f, panum(M, 0), num(L_INI), N_POS)
    _copia_num_local(f, panum(M, 1), num(L_SX), N_POS)
    _copia_num_local(f, panum(M, 2), num(L_SY), N_POS)
    rc, cc, fb_idx = vb + 262, vb + 263, vb + 264
    for z in (rc, cc, fb_idx):
        b.clear(z)
    def rama_gradiente():
        f.multiplica(num(L_INI), M.cte(2), num(L_POSROW), N_POS)
        f.multiplica(num(L_SX), M.cte(2), num(L_TMP), N_POS)
        f.copiar(num(L_TMP), num(L_SX), N_POS)
        f.multiplica(num(L_SY), M.cte(2), num(L_TMP), N_POS)
        f.copiar(num(L_TMP), num(L_SY), N_POS)
        if M.fb is not None or al_pixel is not None:
            b.set(fb_idx, 3 * (y0 * M.ancho + x0))
        b.set(M.color_pix, 4 * (y0 * M.ancho + x0))
        b.set(M.color_y, y0)
        b.set(rc, alto)
        def fila():
            f.copiar(num(L_POSROW), num(L_POS), N_POS)
            b.set(M.color_x, x0)
            b.set(cc, ancho)
            def col():
                _pintar_desde_pos(b, M, f, num(L_POS), extend, al_pixel,
                                  fb_idx)
                f.suma(num(L_POS), num(L_SX), num(L_TMP), N_POS)
                f.copiar(num(L_TMP), num(L_POS), N_POS)
                if M.fb is not None:
                    b.add(fb_idx, 3)
                b.add(M.color_x, 1)
                b.add(M.color_pix, 4)
                b.sub(cc, 1)
            b.while_(cc, col)
            f.suma(num(L_POSROW), num(L_SY), num(L_TMP), N_POS)
            f.copiar(num(L_TMP), num(L_POSROW), N_POS)
            if M.fb is not None:
                salto = 3 * (M.ancho - ancho)
                if salto:
                    b.add(fb_idx, salto)
            salto_pix = 4 * (M.ancho - ancho)
            if salto_pix:
                b.add(M.color_pix, salto_pix)
            b.add(M.color_y, 1)
            b.sub(rc, 1)
        b.while_(rc, fila)
    flag_c = vb + 265
    b.clear(flag_c)
    if extend:
        f._cp(M.lut_const, flag_c)
    b.if_(flag_c, lambda: _relleno_color_constante(
        b, M, f, ancho, alto, x0, y0, al_pixel, fb_idx))
    restante = vb + 266
    if extend:
        _es_cero(b, M.lut_const, restante, vb + 267, f)
    else:
        b.set(restante, 1)
    b.if_(restante, rama_gradiente)
    b.clear(rc)
    b.clear(cc)
    b.clear(fb_idx)


def preparar_radial(b, M, p0, r0, p1, r1, origen=(0.0, 0.0),
                    paso_col=(1.0, 0.0), paso_fila=(0.0, 1.0),
                    escala=None):
    """Vuelca la geometría normalizada de un sombreado radial (tipo 3).

    `p0=(x0,y0)`, `r0`, `p1=(x1,y1)`, `r1` son los dos círculos en el espacio
    de sombreado.  `origen` es ese punto de sombreado en el centro del píxel
    (x0,y0) de la región; `paso_col` y `paso_fila` son los incrementos por
    píxel a la derecha y hacia abajo.  Todas las magnitudes se dividen por
    `escala` (por defecto, máximo de sus valores absolutos y 1) para mantener
    el discriminante en el rango útil de la raíz fija (< 65536).
    Precalcula A = |d|^2 - dr^2, inv2A = 1/(2A), kx = -2dx, ky = -2dy,
    k0 = -2 r0 dr, r0^2 y kAC = -4A, y fija M.rad_plus (signo de la raíz).
    A debe ser distinto de cero (los casos degenerados lineales quedan fuera
    de este prototipo).
    """
    if escala is None:
        vals = [p0[0], p0[1], p1[0], p1[1], r0, r1,
                origen[0], origen[1], paso_col[0], paso_col[1],
                paso_fila[0], paso_fila[1]]
        escala = max([1.0] + [abs(v) for v in vals])
    assert escala > 0
    def sc(v):
        return float(v) / escala
    xs, ys = sc(origen[0]), sc(origen[1])
    dxc, dyc = sc(paso_col[0]), sc(paso_col[1])
    dxr, dyr = sc(paso_fila[0]), sc(paso_fila[1])
    p0x, p0y = sc(p0[0]), sc(p0[1])
    p1x, p1y = sc(p1[0]), sc(p1[1])
    r0n, r1n = sc(r0), sc(r1)
    dx = p1x - p0x
    dy = p1y - p0y
    dr = r1n - r0n
    A = dx * dx + dy * dy - dr * dr
    assert abs(A) > 1e-12, 'sombreado radial con A = 0 no soportado'
    inv2A = 1.0 / (2.0 * A)
    assert abs(inv2A) < 60000.0, 'inv2A fuera de rango fijo'
    kx = -2.0 * dx
    ky = -2.0 * dy
    k0 = -2.0 * r0n * dr
    r0sq = r0n * r0n
    kAC = -4.0 * A
    signo = 1 if ((r1n > r0n) == (A > 0.0)) else -1
    f = Fijo(b, M)
    valores = (xs, dxc, dxr, ys, dyc, dyr, p0x, p0y, r0n, p1x, p1y, r1n,
               inv2A, kx, ky, k0, r0sq, kAC)
    for i, v in enumerate(valores):
        f.fijar(prnum(M, i), v, N_POS)
    for i in (18, 19):
        f.cero(prnum(M, i), N_POS)
    b.set(M.rad_plus, 1 if signo > 0 else 0)


def emitir_radial(b, M, x0=0, y0=0, ancho=None, alto=None, extend=True,
                  al_pixel=None):
    """Emite el pintor de un sombreado radial (tipo 3) sobre la región.

    Por píxel calcula q = p - p0, B = qx kx + qy ky + k0, C = |q|^2 - r0^2,
    D = B^2 + kAC C; si D >= 0 toma S = raiz(D), elige el numerador
    -B + S o -B - S según M.rad_plus, multiplica por inv2A y por 255, y pinta
    con `_pintar_desde_pos` (mismo framebuffer/callback y Extend que axial).
    """
    if ancho is None:
        ancho = M.ancho - x0
    if alto is None:
        alto = M.alto - y0
    assert x0 >= 0 and y0 >= 0 and ancho > 0 and alto > 0
    assert x0 + ancho <= M.ancho and y0 + alto <= M.alto
    if M.fb is None and al_pixel is None:
        raise ValueError('se necesita framebuffer o callback al_pixel')
    f = Fijo(b, M, w_base=M.vars + 270)
    _fijar_ctes(b, M)
    vb = M.vars
    def num(i):
        return vb + i * 9
    L_XI, L_DXC, L_DXR = 0, 1, 2
    L_YI, L_DYC, L_DYR = 3, 4, 5
    L_P0X, L_P0Y = 6, 7
    L_INV, L_KX, L_KY, L_K0, L_R0SQ, L_KAC = 8, 9, 10, 11, 12, 13
    L_XR, L_YR, L_XC, L_YC = 14, 15, 16, 17
    L_QX, L_QY, L_B, L_C, L_D = 18, 19, 20, 21, 22
    L_S, L_BNEG, L_NUM, L_TT, L_POS = 23, 24, 25, 26, 27
    L_CT255 = 28
    for i, src in enumerate((
            0, 1, 2, 3, 4, 5, 6, 7, 12, 13, 14, 15, 16, 17)):
        _copia_num_local(f, prnum(M, src), num(i), N_POS)
    _copia_num_local(f, M.cte(2), num(L_CT255), N_POS)
    rc, cc, fb_idx = vb + 370, vb + 371, vb + 372
    rd_cond, rd_tmp, rd_c2, rd_f1, rd_f2, rd_tmp2 = (vb + 373, vb + 374,
                                                      vb + 375, vb + 376,
                                                      vb + 377, vb + 378)
    for z in (rc, cc, fb_idx, rd_cond, rd_tmp, rd_c2, rd_f1, rd_f2,
              rd_tmp2):
        b.clear(z)
    f.copiar(num(L_XI), num(L_XR), N_POS)
    f.copiar(num(L_YI), num(L_YR), N_POS)
    if M.fb is not None or al_pixel is not None:
        b.set(fb_idx, 3 * (y0 * M.ancho + x0))
    b.set(M.color_pix, 4 * (y0 * M.ancho + x0))
    b.set(M.color_y, y0)
    b.set(rc, alto)
    def fila():
        f.copiar(num(L_XR), num(L_XC), N_POS)
        f.copiar(num(L_YR), num(L_YC), N_POS)
        b.set(M.color_x, x0)
        b.set(cc, ancho)
        def col():
            f.resta(num(L_XC), num(L_P0X), num(L_QX), N_POS)
            f.resta(num(L_YC), num(L_P0Y), num(L_QY), N_POS)
            f.multiplica(num(L_QX), num(L_KX), num(L_TT), N_POS)
            f.multiplica(num(L_QY), num(L_KY), num(L_NUM), N_POS)
            f.suma(num(L_TT), num(L_NUM), num(L_B), N_POS)
            f.suma(num(L_B), num(L_K0), num(L_NUM), N_POS)
            f.copiar(num(L_NUM), num(L_B), N_POS)
            f.multiplica(num(L_QX), num(L_QX), num(L_TT), N_POS)
            f.multiplica(num(L_QY), num(L_QY), num(L_NUM), N_POS)
            f.suma(num(L_TT), num(L_NUM), num(L_C), N_POS)
            f.resta(num(L_C), num(L_R0SQ), num(L_NUM), N_POS)
            f.copiar(num(L_NUM), num(L_C), N_POS)
            f.multiplica(num(L_B), num(L_B), num(L_TT), N_POS)
            f.multiplica(num(L_KAC), num(L_C), num(L_NUM), N_POS)
            f.suma(num(L_TT), num(L_NUM), num(L_D), N_POS)
            _es_cero(b, num(L_D), rd_cond, rd_tmp, f)
            b.clear(rd_c2)
            f._cp(rd_cond, rd_c2)
            def cuerpo_raiz():
                f.raiz(num(L_D), num(L_S), N_POS)
                f.negar(num(L_B), num(L_BNEG), N_POS)
                b.clear(rd_f1)
                f._cp(M.rad_plus, rd_f1)
                _es_cero(b, M.rad_plus, rd_f2, rd_tmp2, f)
                def rama_plus():
                    f.suma(num(L_BNEG), num(L_S), num(L_NUM), N_POS)
                b.if_(rd_f1, rama_plus)
                def rama_minus():
                    f.resta(num(L_BNEG), num(L_S), num(L_NUM), N_POS)
                b.if_(rd_f2, rama_minus)
                f.multiplica(num(L_NUM), num(L_INV), num(L_TT), N_POS)
                f.multiplica(num(L_TT), num(L_CT255), num(L_POS), N_POS)
                _pintar_desde_pos(b, M, f, num(L_POS), extend, al_pixel,
                                  fb_idx)
            b.if_(rd_c2, cuerpo_raiz)
            f.suma(num(L_XC), num(L_DXC), num(L_TT), N_POS)
            f.copiar(num(L_TT), num(L_XC), N_POS)
            f.suma(num(L_YC), num(L_DYC), num(L_TT), N_POS)
            f.copiar(num(L_TT), num(L_YC), N_POS)
            if M.fb is not None:
                b.add(fb_idx, 3)
            b.add(M.color_x, 1)
            b.add(M.color_pix, 4)
            b.sub(cc, 1)
        b.while_(cc, col)
        f.suma(num(L_XR), num(L_DXR), num(L_TT), N_POS)
        f.copiar(num(L_TT), num(L_XR), N_POS)
        f.suma(num(L_YR), num(L_DYR), num(L_TT), N_POS)
        f.copiar(num(L_TT), num(L_YR), N_POS)
        if M.fb is not None:
            salto = 3 * (M.ancho - ancho)
            if salto:
                b.add(fb_idx, salto)
        salto_pix = 4 * (M.ancho - ancho)
        if salto_pix:
            b.add(M.color_pix, salto_pix)
        b.add(M.color_y, 1)
        b.sub(rc, 1)
    b.while_(rc, fila)
    for z in (rc, cc, fb_idx, rd_cond, rd_tmp, rd_c2, rd_f1, rd_f2,
              rd_tmp2):
        b.clear(z)


class PresupuestoAgotado(Exception):
    """Se lanza cuando el intérprete de FunctionType 4 supera su presupuesto."""


class InterpretePS4:
    """Prototipo en Python del intérprete runtime de FunctionType 4.

    Demuestra la separación con `func4.py` (que compila en construcción): el
    texto PostScript llega en el stream del PDF y se compila a bytecode en
    tiempo de ejecución; la pila es explícita, cada operación descuenta del
    presupuesto y superarlo aborta con `PresupuestoAgotado`.  Los valores son
    enteros o reales Python; el port a BF usa la misma semántica con Q16.16 por
    nibbles y handlers estáticos (ver DISENO_FUNC4).  Soporta literales,
    procedimientos `{...}` para if/ifelse/repeat, aritmética, pila, lógicos,
    comparaciones y bucles repeat; no es un lector PostScript completo.
    """

    OPS = {'add', 'sub', 'mul', 'div', 'idiv', 'mod', 'neg', 'abs',
           'sqrt', 'sin', 'cos', 'atan', 'exp', 'ln', 'log',
           'floor', 'ceiling', 'round', 'truncate', 'cvi', 'cvr',
           'dup', 'exch', 'pop', 'copy', 'index', 'roll', 'clear',
           'eq', 'ne', 'gt', 'ge', 'lt', 'le', 'and', 'or', 'not', 'xor',
           'true', 'false', 'if', 'ifelse', 'repeat'}

    def __init__(self, texto, presupuesto=100000):
        self.programa = self._compilar(texto)
        self.presupuesto = presupuesto
        self.pasos = 0

    def _tokens(self, texto):
        i = 0
        n = len(texto)
        while i < n:
            c = texto[i]
            if c.isspace():
                i += 1
            elif c in '{}':
                yield c
                i += 1
            else:
                j = i
                while j < n and not texto[j].isspace() and texto[j] not in '{}':
                    j += 1
                yield texto[i:j]
                i = j

    def _compilar(self, texto):
        if len(texto) > tarjetas.MAX_PS4_CARACTERES:
            raise ValueError('texto Type4 demasiado grande')
        pila = [[]]
        ntok = 0
        for tok in self._tokens(texto):
            ntok += 1
            if ntok > tarjetas.MAX_PS4_TOKENS:
                raise ValueError('demasiados tokens Type4')
            if tok == '{' and len(pila) >= tarjetas.MAX_PS4_PROF:
                raise ValueError('anidamiento Type4 excesivo')
            if tok == '{':
                pila.append([])
            elif tok == '}':
                if len(pila) < 2:
                    raise ValueError('llave de cierre sin abrir')
                proc = pila.pop()
                pila[-1].append(('proc', proc))
            else:
                if tok in self.OPS:
                    pila[-1].append(('op', tok))
                else:
                    try:
                        val = int(tok)
                    except ValueError:
                        try:
                            val = float(tok)
                        except ValueError:
                            raise ValueError('token no soportado: %r' % tok)
                    pila[-1].append(('lit', val))
        if len(pila) != 1:
            raise ValueError('procedimiento sin cerrar')
        return pila[0]

    def _paso(self):
        self.pasos += 1
        if self.pasos > self.presupuesto:
            raise PresupuestoAgotado(self.pasos)

    @staticmethod
    def _num(v):
        return isinstance(v, (int, float))

    def _binaria(self, op, pila):
        if len(pila) < 2:
            raise ValueError('underflow')
        b = pila.pop()
        a = pila.pop()
        if op == 'add':
            pila.append(a + b)
        elif op == 'sub':
            pila.append(a - b)
        elif op == 'mul':
            pila.append(a * b)
        elif op == 'div':
            pila.append(0.0 if b == 0 else float(a) / b)
        elif op == 'idiv':
            pila.append(0 if b == 0 else int(a / b))
        elif op == 'mod':
            if b == 0:
                pila.append(0)
            else:
                q = int(a / b)
                pila.append(a - q * b)
        elif op == 'atan':
            if a == 0 and b == 0:
                pila.append(0.0)
            else:
                pila.append(math.degrees(math.atan2(a, b)) % 360.0)
        elif op == 'eq':
            pila.append(a == b)
        elif op == 'ne':
            pila.append(a != b)
        elif op == 'gt':
            pila.append(a > b)
        elif op == 'ge':
            pila.append(a >= b)
        elif op == 'lt':
            pila.append(a < b)
        elif op == 'le':
            pila.append(a <= b)
        elif op == 'and':
            pila.append(a & b if isinstance(a, int) and isinstance(b, int)
                        else bool(a) and bool(b))
        elif op == 'or':
            pila.append(a | b if isinstance(a, int) and isinstance(b, int)
                        else bool(a) or bool(b))
        elif op == 'xor':
            pila.append(a ^ b if isinstance(a, int) and isinstance(b, int)
                        else bool(a) != bool(b))

    def _ejecutar(self, codigo, pila):
        self._prof = getattr(self, '_prof', 0) + 1
        if self._prof > tarjetas.MAX_PS4_PROF:
            self._prof -= 1
            raise ValueError('anidamiento Type4 excesivo')
        try:
            return self._ejecutar_cuerpo(codigo, pila)
        finally:
            self._prof -= 1

    def _ejecutar_cuerpo(self, codigo, pila):
        max_pila = tarjetas.MAX_PS4_PILA
        i = 0
        n = len(codigo)
        while i < n:
            self._paso()
            if len(pila) > max_pila:
                raise ValueError('pila Type4 excede el tope (%d)' % max_pila)
            tipo, val = codigo[i]
            i += 1
            if tipo == 'lit':
                pila.append(val)
            elif tipo == 'proc':
                pila.append(('procval', val))
            elif tipo == 'op':
                op = val
                if op in ('add', 'sub', 'mul', 'div', 'idiv', 'mod', 'atan',
                          'eq', 'ne', 'gt', 'ge', 'lt', 'le', 'and', 'or',
                          'xor'):
                    self._binaria(op, pila)
                elif op == 'neg':
                    pila.append(-pila.pop())
                elif op == 'abs':
                    pila.append(abs(pila.pop()))
                elif op == 'sqrt':
                    v = pila.pop()
                    pila.append(math.sqrt(v) if v >= 0 else 0.0)
                elif op == 'sin':
                    pila.append(math.sin(math.radians(pila.pop())))
                elif op == 'cos':
                    pila.append(math.cos(math.radians(pila.pop())))
                elif op == 'exp':
                    try:
                        pila.append(math.exp(pila.pop()))
                    except OverflowError:
                        pila.append(float('inf'))
                elif op == 'ln':
                    v = pila.pop()
                    pila.append(math.log(v) if v > 0 else 0.0)
                elif op == 'log':
                    v = pila.pop()
                    pila.append(math.log10(v) if v > 0 else 0.0)
                elif op == 'floor':
                    pila.append(math.floor(pila.pop()))
                elif op == 'ceiling':
                    pila.append(math.ceil(pila.pop()))
                elif op == 'round':
                    pila.append(math.floor(pila.pop() + 0.5))
                elif op in ('truncate', 'cvi'):
                    pila.append(int(pila.pop()))
                elif op == 'cvr':
                    pila.append(float(pila.pop()))
                elif op == 'not':
                    v = pila.pop()
                    pila.append(not v if isinstance(v, bool) else ~v)
                elif op == 'dup':
                    pila.append(pila[-1] if pila else 0)
                elif op == 'exch':
                    if len(pila) < 2:
                        raise ValueError('underflow')
                    pila[-1], pila[-2] = pila[-2], pila[-1]
                elif op == 'pop':
                    if pila:
                        pila.pop()
                elif op == 'clear':
                    pila.clear()
                elif op == 'copy':
                    k = int(pila.pop()) if pila else 0
                    if k < 0 or len(pila) < k:
                        raise ValueError('copy fuera de pila')
                    if k:
                        if len(pila) + k > max_pila:
                            raise ValueError('pila Type4 excede el tope (%d)' % max_pila)
                        pila.extend(pila[-k:])
                elif op == 'index':
                    k = int(pila.pop()) if pila else 0
                    if k < 0 or k >= len(pila):
                        raise ValueError('index fuera de pila')
                    pila.append(pila[-1 - k])
                elif op == 'roll':
                    j = int(pila.pop()) if pila else 0
                    k = int(pila.pop()) if pila else 0
                    if k < 0 or k > len(pila):
                        raise ValueError('roll fuera de pila')
                    if k:
                        j %= k
                        seg = pila[-k:]
                        pila[-k:] = seg[-j:] + seg[:-j] if j else seg
                elif op == 'true':
                    pila.append(True)
                elif op == 'false':
                    pila.append(False)
                elif op in ('if', 'ifelse'):
                    if op == 'if':
                        proc = pila.pop() if pila else ('procval', [])
                        cond = bool(pila.pop()) if pila else False
                        if cond and proc[0] == 'procval':
                            self._ejecutar(proc[1], pila)
                    else:
                        proc2 = pila.pop() if pila else ('procval', [])
                        proc1 = pila.pop() if pila else ('procval', [])
                        cond = bool(pila.pop()) if pila else False
                        rama = proc1 if cond else proc2
                        if rama[0] == 'procval':
                            self._ejecutar(rama[1], pila)
                elif op == 'repeat':
                    proc = pila.pop() if pila else ('procval', [])
                    veces = int(pila.pop()) if pila else 0
                    for _ in range(max(0, veces)):
                        if proc[0] == 'procval':
                            self._ejecutar(proc[1], pila)
            if len(pila) > max_pila:
                raise ValueError('pila Type4 excede el tope (%d)' % max_pila)
        return pila

    def evaluar(self, entradas=()):
        """Ejecuta el programa con las entradas en la pila; devuelve la pila."""
        self.pasos = 0
        pila = list(entradas)
        return self._ejecutar(self.programa, pila)
