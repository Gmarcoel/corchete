"""Color, composicion, transparencia, recortes y mascaras PDF en Brainfuck puro.

El modulo emite Brainfuck estandar de ocho ordenes (celdas sin signo de 64
bits) con `bfasm.BF`, reutiliza el corredor indexado de `cobertura.py` y no
depende de `lector.py`.  Cubre las piezas de color y transparencia de ISO 32000:

  - Framebuffer RGB888+alfa justificado en cuatro celdas por pixel (R', G',
    B', A), con R', G' y B' premultiplicados en 0..255.  Empaquetar RGBA en
    32 bits en una celda obliga a sacar bytes con divisiones o modulos entre
    256; la aritmetica de Brainfuck es unaria y costaria O(valor) por canal y
    pixel salvo que el transpilador reconozca esos idioms.  Cuatro celdas por
    pixel dan bucles de canal cortos y exactos, a cambio de 4 celdas/pixel
    (4 M celdas para 1000x1000, 32 MiB).
  - Colors DeviceGray, DeviceRGB y DeviceCMYK exactos en 8 bits
    (R = 255 - min(255, C + K)), Indexed con paleta de 256 entradas,
    Separation (y DeviceN de una tinta o All/None) con LUT de tinta de 256
    entradas y una busqueda indexada generica para LUTs muestreadas.
  - Composicion source-over Normal con alfa constante o por pixel (plano de
    cobertura de 8 bits) y los doce modos separables de PDF (Normal, Multiply,
    Screen, Overlay, Darken, Lighten, ColorDodge, ColorBurn, HardLight,
    SoftLight, Difference y Exclusion) con tablas 1D de 256 entradas por canal
    preconceputadas para fondo opaco; un unico bucle de pixel las comparte.
  - Grupo aislado: buffer RGBA premultiplicado propio, horneado de SMask
    Alpha/Luminosity a plano de cobertura 8 bits (con /BC y /TR) y composicion
    Normal sobre el destino.
  - Recortes: scissor rectangular en cuatro celdas, clip convexo por filas
    [L[y], R[y]] con interseccion in situ y pintado diferido del complemento
    para clips que solo encogen, escribiendo cada pixel como mucho una vez con
    escritura directa.

Limites documentados: los cuatro modos no separables (Hue, Saturation, Color y
Luminosity) no se emiten; CalGray/CalRGB/Lab e ICCBased se resuelven en Python
(`color_pdf`: Lab basico D50, heuristica por /N para ICCBased); tampoco se
emiten knockout, grupos no aislados con backdrop, overprint real ni DeviceN
multidimensional con una LUT 1D unica (se ofrece la busqueda indexada
generica para una LUT muestreada del llamante).  `emitir_pintar_pixel` /
`emitir_pintar_pixel_recto` escriben un pixel RGBA suelto runtime (puente de
callbacks de sombreado/patrones) con source-over Normal y scissor.  Los blends buscan
algebra W3C/PDF con redondeo a 8 bits y se validan frente a la referencia
Python del modulo.

API principal:
  - `Marco(W, H, ...)` reserva estado, pila de trabajo y buffers opcionales
    (`fb`, `grupo`, `mascara`, `tabla`, `paleta`, `lut`, envolventes de clip) y
    `iniciar_marco(b, M)` fija constantes y scissor inicial.  Todas las demas
    funciones reciben un `bfasm.BF` y un `Marco` y emiten BF alli.
  - Color: `emitir_gris_a_rgb`, `emitir_rgb_a_premul`, `emitir_cmyk_a_rgb`,
    `cargar_paleta` + `emitir_indexado_a_rgb`, `cargar_lut_tinta` +
    `emitir_tinta_a_rgb`; referencias Python `gris_a_rgb`, `rgb_a_rgb`,
    `cmyk_a_rgb`, `indexed_a_rgb`, `lut_tinta`, `devicen_a_rgb`,
    `premultiplicar`, `pdf_a_byte`.
  - Pintado y composicion: `emitir_pintar_rect` (Normal con alfa constante o
    cualquiera de los 12 blends separables sobre fondo opaco),
    `emitir_pintar_rect_alfa_plano` (Normal con alfa por pixel leido de un
    plano 8 bits y factor `alfa_ca`), `cargar_tabla_mezcla`,
    `tabla_mezcla_opaca`, `tabla_atenuacion`.
  - Recortes: `emitir_intersecar_scissor`, `emitir_intersecar_clip_convexo`,
    `emitir_rellenar_clip_convexo`, `emitir_encoger_clip_diferido`,
    `emitir_volcar_clip_pendiente`, `cargar_clip_convexo`.
  - Grupo aislado y mascaras: `cargar_pixels`, `emitir_hornear_smask_alpha`,
    `emitir_hornear_smask_luminosidad`, `emitir_componer_grupo`,
    `emitir_volcar_buffer`.

Guia de integracion en `lector.py` (sin tocar `lector.py` desde este modulo):
  1. Sustituir el framebuffer RGB de 3 celdas por uno de 4 celdas/pixel con
     `Marco` (o mapear `fb`, `grupo`, `mascara` y `tabla` a la arena del lector)
     y usar `premultiplicar` al cargar colores solidos; al volcar la pagina a
     PPM, componer sobre blanco con `C_out = C' + (255 - A)`.
  2. Resolver `g/G`, `rg/RG`, `k/K`, `cs/CS`, `sc/scn` en el estado guardando
     RGB recto + alfa; para `scn` llamar a los emisores de color una vez por
     operador (no por pixel) y tratar `ca`/`CA` como el alfa de relleno/trazo
     que reciben `emitir_pintar_rect` o `emitir_pintar_rect_alfa_plano`.
  3. Llevar el scissor en las cuatro celdas del estado (`CLIP_X0..CLIP_Y1`),
     actualizarlo con `emitir_intersecar_scissor` al cerrar `W/W*` rectangular
     y usar `emitir_intersecar_clip_convexo` con la envolvente rasterizada del
     path; `q/Q` solo debe copiar las cuatro celdas y los punteros/envolventes
     (o restaurar sus marcas de agua).  Para una cadena de clips que solo
     encogen, guardar el color pendiente en el estado y llamar a
     `emitir_encoger_clip_diferido` en cada figura nueva y a
     `emitir_volcar_clip_pendiente` al final o en `Q`.
  4. En un Form con `/Group /S /Transparency /I true` o con `ca/BM/SMask`,
     redirigir el pintado a `M.grupo` inicializado a cero, limpiar dentro
     `BM=Normal`, `ca=CA=255` y `SMask=None`, y al cerrar hornear la mascara
     con `emitir_hornear_smask_alpha`/`emitir_hornear_smask_luminosidad` y
     componer con `emitir_componer_grupo`; si el grupo no es aislado, no tiene
     alfa/blend/mascara ni knockout, pintar directamente en el destino.
"""

from contextlib import contextmanager

import cobertura as co


BLENDS_SEPARABLES = (
    'Normal', 'Multiply', 'Screen', 'Overlay', 'Darken', 'Lighten',
    'ColorDodge', 'ColorBurn', 'HardLight', 'SoftLight', 'Difference',
    'Exclusion',
)

BLENDS_NO_SEPARABLES = ('Hue', 'Saturation', 'Color', 'Luminosity')
BLENDS_TODOS = BLENDS_SEPARABLES + BLENDS_NO_SEPARABLES

NOMBRES_MARCO = (
    'K_1', 'K_2', 'K_4', 'K_127', 'K_255', 'K_256', 'K_510',
    'K_W', 'K_H', 'K_FW',
    'CLIP_X0', 'CLIP_Y0', 'CLIP_X1', 'CLIP_Y1', 'IDX_TMP',
)

CAPACIDAD_TRABAJO = 384


def _mezclar_canal_float(modo, cb, cs):
    if modo == 'Normal':
        return cs
    if modo == 'Multiply':
        return cb * cs
    if modo == 'Screen':
        return cb + cs - cb * cs
    if modo == 'Overlay':
        if cb <= 0.5:
            return 2.0 * cb * cs
        return 1.0 - 2.0 * (1.0 - cb) * (1.0 - cs)
    if modo == 'Darken':
        return min(cb, cs)
    if modo == 'Lighten':
        return max(cb, cs)
    if modo == 'ColorDodge':
        if cb <= 0.0:
            return 0.0
        if cs >= 1.0:
            return 1.0
        return min(1.0, cb / (1.0 - cs))
    if modo == 'ColorBurn':
        if cb >= 1.0:
            return 1.0
        if cs <= 0.0:
            return 0.0
        return 1.0 - min(1.0, (1.0 - cb) / cs)
    if modo == 'HardLight':
        if cs <= 0.5:
            return 2.0 * cb * cs
        return 1.0 - 2.0 * (1.0 - cb) * (1.0 - cs)
    if modo == 'SoftLight':
        if cs <= 0.5:
            return cb - (1.0 - 2.0 * cs) * cb * (1.0 - cb)
        if cb <= 0.25:
            d = ((16.0 * cb - 12.0) * cb + 4.0) * cb
        else:
            d = cb ** 0.5
        return cb + (2.0 * cs - 1.0) * (d - cb)
    if modo == 'Difference':
        return abs(cb - cs)
    if modo == 'Exclusion':
        return cb + cs - 2.0 * cb * cs
    raise ValueError('modo de mezcla no separable o desconocido: %r' % modo)


def mezcla_canal(modo, cb, cs):
    """Mezcla separable en 8 bits para un canal `cb`, `cs` en 0..255."""
    valor = _mezclar_canal_float(modo, cb / 255.0, cs / 255.0)
    x = int(valor * 255.0 + 0.5)
    if x < 0:
        return 0
    if x > 255:
        return 255
    return x


# ---------------------------------------------------------------------------
# Modos de mezcla NO separables (Hue/Saturation/Color/Luminosity, ISO 32000
# 11.3.4 / W3C Compositing).  Se definen sobre triples RGB en coma flotante
# 0..1 con Lum = 0.3 R + 0.59 G + 0.11 B, ClipColor, SetLum y SetSat/SetSat.
# ---------------------------------------------------------------------------

def lum(c):
    """Lum(C) de la especificacion: 0.3*R + 0.59*G + 0.11*B."""
    return 0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2]


def sat(c):
    """Sat(C) = max(C) - min(C)."""
    return max(c) - min(c)


def clip_color(c):
    """ClipColor(C): reescala si algun canal sale de [0,1] conservando Lum."""
    l = lum(c)
    n = min(c)
    x = max(c)
    c = list(c)
    if n < 0.0:
        den = l - n
        if den != 0.0:
            c = [l + ((v - l) * l) / den for v in c]
    if x > 1.0:
        den = x - l
        if den != 0.0:
            c = [l + ((v - l) * (1.0 - l)) / den for v in c]
    return tuple(max(0.0, min(1.0, v)) for v in c)


def set_lum(c, l):
    """SetLum(C, l): desplaza todos los canales por d = l - Lum(C) y recorta."""
    d = l - lum(c)
    return clip_color(tuple(v + d for v in c))


def set_sat(c, s):
    """SetSat(C, s): fija la saturacion max-min = s conservando el orden."""
    cmin = min(c)
    cmax = max(c)
    if cmax <= cmin:
        return (0.0, 0.0, 0.0)
    rango = cmax - cmin
    out = []
    for v in c:
        if v <= cmin:
            out.append(0.0)
        elif v >= cmax:
            out.append(float(s))
        else:
            out.append(((v - cmin) * s) / rango)
    return tuple(out)


def _mezclar_no_separable_float(modo, cb, cs):
    """Mezcla no separable sobre triples en coma flotante 0..1."""
    cb = tuple(float(v) for v in cb[:3])
    cs = tuple(float(v) for v in cs[:3])
    if modo == 'Hue':
        return set_lum(set_sat(cs, sat(cb)), lum(cb))
    if modo == 'Saturation':
        return set_lum(set_sat(cb, sat(cs)), lum(cb))
    if modo == 'Color':
        return set_lum(cs, lum(cb))
    if modo == 'Luminosity':
        return set_lum(cb, lum(cs))
    raise ValueError('modo de mezcla no separable desconocido: %r' % (modo,))


# Nombres alternativos usados por la bibliografia W3C/PDF.
Lum = lum
Sat = sat
ClipColor = clip_color
SetLum = set_lum
SetSat = set_sat


def mezcla_no_separable(modo, cb, cs):
    """Mezcla no separable en 8 bits; `cb`, `cs` triples 0..255 -> triple."""
    if modo not in BLENDS_NO_SEPARABLES:
        raise ValueError('modo no separable desconocido: %r' % (modo,))
    b = tuple(float(v) / 255.0 for v in cb[:3])
    s = tuple(float(v) / 255.0 for v in cs[:3])
    res = _mezclar_no_separable_float(modo, b, s)
    return tuple(max(0, min(255, int(v * 255.0 + 0.5))) for v in res)


def mezclar_color(modo, cb, cs):
    """Mezcla B(Cb, Cs) para cualquier modo PDF (triples 0..255 -> triple)."""
    if modo == 'Normal':
        return tuple(int(v) & 255 for v in cs[:3])
    if modo in BLENDS_SEPARABLES:
        return tuple(mezcla_canal(modo, int(cb[k]), int(cs[k]))
                     for k in range(3))
    if modo in BLENDS_NO_SEPARABLES:
        return mezcla_no_separable(modo, cb, cs)
    raise ValueError('modo de mezcla desconocido: %r' % (modo,))


def _componer_premul_float(dest_pre, cs, alfa, modo, cs_b=None):
    """Formula general PDF/W3C de composicion con backdrop de alfa variable.

    `dest_pre` = (R',G',B',A) premultiplicado normalizado 0..1; `cs` color
    recto 0..1; `alfa` y `cs_b` (backdrop recto) opcionales.  Devuelve
    (R',G',B',A) premultiplicado 0..1.
    """
    dr, dg, db, da = dest_pre
    ar, ag, ab = cs
    a_s = float(alfa)
    a_b = float(da)
    if modo == 'Normal':
        inv = 1.0 - a_s
        return (ar * a_s + dr * inv, ag * a_s + dg * inv,
                ab * a_s + db * inv, a_s + a_b * inv)
    if cs_b is None:
        if a_b > 0.0:
            cs_b = (dr / a_b, dg / a_b, db / a_b)
        else:
            cs_b = (0.0, 0.0, 0.0)
    if modo in BLENDS_SEPARABLES:
        B = tuple(_mezclar_canal_float(modo, cs_b[k], cs[k]) for k in range(3))
    else:
        B = _mezclar_no_separable_float(modo, cs_b, cs)
    inv_s = 1.0 - a_s
    inv_b = 1.0 - a_b
    co = []
    for k, dpre in enumerate((dr, dg, db)):
        v = (inv_s * dpre +
             inv_b * a_s * cs[k] +
             a_s * a_b * B[k])
        co.append(v)
    ao = a_s + a_b * inv_s
    return (co[0], co[1], co[2], ao)


def _nombre_cs(cs):
    if cs is None:
        return None
    if isinstance(cs, str):
        n = cs.lstrip('/')
    elif isinstance(cs, (list, tuple)) and cs:
        n = str(cs[0]).lstrip('/')
    else:
        n = getattr(cs, 'nombre', None)
    if n is None:
        return None
    n = n.replace('Device', '')
    return {'G': 'Gray', 'Gray': 'Gray', 'RGB': 'RGB',
            'CMYK': 'CMYK', 'C': 'CMYK'}.get(n, None)


def _pixel_blend_cs(dest, color, alfa, modo, origen_cs, cs_nombre,
                    knockout=False, cobertura=255):
    """Composicion en un espacio /Group /CS distinto de DeviceRGB."""
    if knockout:
        return pixel_blend(dest, color, alfa, modo, knockout=True,
                           cobertura=cobertura)
    a_b = dest[3] / 255.0
    if a_b > 0.0:
        cb_rgb = tuple(min(255.0, dest[k] / (255.0 * a_b))
                       for k in range(3))
    else:
        cb_rgb = (0.0, 0.0, 0.0)
    # Fuente y backdrop al espacio del grupo (bytes 0..255).
    cb_cs = convertir_color(cb_rgb, 'DeviceRGB', cs_nombre)
    cs_cs = convertir_color(tuple(int(v) for v in color[:3]), 'DeviceRGB',
                            cs_nombre)
    n = len(cb_cs)
    a_s = alfa / 255.0
    inv_s = 1.0 - a_s
    inv_b = 1.0 - a_b
    if modo == 'Normal':
        B = tuple(float(v) / 255.0 for v in cs_cs)
    elif modo in BLENDS_SEPARABLES:
        B = tuple(_mezclar_canal_float(modo, cb_cs[k] / 255.0,
                                       cs_cs[k] / 255.0) for k in range(n))
    else:
        B = tuple(float(v) / 255.0 for v in mezcla_no_separable(
            modo, cb_rgb, color[:3]))
        B = convertir_color(tuple(int(v * 255.0 + 0.5) for v in B),
                            'DeviceRGB', cs_nombre)
        B = tuple(float(v) / 255.0 for v in B)
    # Terminos en el espacio del grupo (premul alli), luego a RGB.
    pre_cs = []
    for k in range(n):
        dpre = a_b * cb_cs[k] / 255.0
        v = (inv_s * dpre +
             inv_b * a_s * (cs_cs[k] / 255.0) +
             a_s * a_b * B[k])
        pre_cs.append(max(0.0, min(1.0, v)))
    # Convertir color premultiplicado del grupo a RGB: deshacer alfa del
    # resultado en el espacio (pre_cs son co/co_alpha * alpha_o approx).
    ao = a_s + a_b * inv_s
    straight_cs = []
    for k in range(n):
        # pre_cs[k] = alpha_o * C_out_cs  (con C_out_cs en 0..1)
        if ao > 0:
            straight_cs.append(max(0.0, min(1.0, pre_cs[k] / ao)))
        else:
            straight_cs.append(0.0)
    straight_bytes = [int(v * 255.0 + 0.5) for v in straight_cs]
    rgb_out = convertir_color(straight_bytes, cs_nombre, 'DeviceRGB')
    if ao <= 0:
        return (0, 0, 0, 0)
    return (
        max(0, min(255, int(rgb_out[0] * ao + 0.5))),
        max(0, min(255, int(rgb_out[1] * ao + 0.5))),
        max(0, min(255, int(rgb_out[2] * ao + 0.5))),
        max(0, min(255, int(ao * 255.0 + 0.5))),
    )


def pixel_blend(dest, color, alfa=255, modo='Normal', knockout=False,
                cobertura=255, cs=None):
    """Compone un pixel premultiplicado (R',G',B',A) con backdrop variable.

    `color` es RGB recto 0..255 y `alfa` 0..255.  Acepta los 12 modos
    separables y los 4 no separables, con backdrop de cualquier alfa.  Para
    backdrop opaco y modos separables usa exactamente las mismas tablas que
    `tabla_mezcla_opaca` (compatibilidad con la version anterior).  Con
    `knockout=True` el nuevo objeto sustituye al contenido anterior en su
    cobertura (lerp por `cobertura` 0..255).  `cs` permite mezclar en el
    espacio /Group /CS ('DeviceGray'/'DeviceCMYK'/...) y volver a RGB.
    """
    if isinstance(modo, str):
        modo = modo.lstrip('/')
    if modo not in BLENDS_TODOS:
        raise ValueError('modo de mezcla desconocido: %r' % (modo,))
    alfa_orig = max(0, min(255, int(alfa)))
    alfa = alfa_orig
    cobertura = max(0, min(255, int(cobertura)))
    if knockout:
        cov = cobertura / 255.0
        sr = mul255(int(color[0]), alfa_orig)
        sg = mul255(int(color[1]), alfa_orig)
        sb = mul255(int(color[2]), alfa_orig)
        inv = 1.0 - cov
        return (
            max(0, min(255, int(dest[0] * inv + sr * cov + 0.5))),
            max(0, min(255, int(dest[1] * inv + sg * cov + 0.5))),
            max(0, min(255, int(dest[2] * inv + sb * cov + 0.5))),
            max(0, min(255, int(dest[3] * inv + alfa_orig * cov + 0.5))),
        )
    if cobertura != 255:
        alfa = mul255(alfa_orig, cobertura)
    if cs is not None:
        nombre = _nombre_cs(cs)
        if nombre in ('Gray', 'CMYK'):
            return _pixel_blend_cs(dest, color, alfa, modo, 'DeviceRGB',
                                   nombre, knockout=False,
                                   cobertura=cobertura)
    if modo == 'Normal':
        return pixel_normal(dest, color, alfa)
    if dest[3] >= 255 and modo in BLENDS_SEPARABLES:
        tablas = tabla_mezcla_opaca(modo, tuple(int(c) for c in color[:3]),
                                    alfa)
        return (tablas[0][int(dest[0])], tablas[1][int(dest[1])],
                tablas[2][int(dest[2])], 255)
    if dest[3] >= 255 and modo in BLENDS_NO_SEPARABLES:
        B = mezcla_no_separable(modo, dest[:3], color[:3])
        return tuple(
            (alfa * B[k] + (255 - alfa) * int(dest[k]) + 127) // 255
            for k in range(3)) + (255,)
    dest_pre = tuple(int(v) / 255.0 for v in dest[:4])
    cs_n = tuple(int(v) / 255.0 for v in color[:3])
    res = _componer_premul_float(dest_pre, cs_n, alfa / 255.0, modo)
    sal = tuple(max(0, min(255, int(v * 255.0 + 0.5))) for v in res)
    return sal


# Alias descriptivos del puente de composicion.
pixel_mezcla = pixel_blend
componer_pixel = pixel_blend


def pixel_normal(dest, color, alfa=255):
    """Source-over Normal premultiplicado en 8 bits (misma firma historica)."""
    inv = 255 - alfa
    sr, sg, sb = (mul255(color[k], alfa) for k in range(3))
    return (sr + mul255(dest[0], inv),
            sg + mul255(dest[1], inv),
            sb + mul255(dest[2], inv),
            alfa + mul255(dest[3], inv))


def multiplicar_alfa_premul(dest, factor):
    """Escala un pixel premultiplicado por `factor` 0..255 (alfa de grupo)."""
    if factor == 255:
        return tuple(dest)
    return tuple(mul255(dest[k], factor) for k in range(4))


def convertir_color(color, origen='DeviceRGB', destino='DeviceRGB'):
    """Conversion basica entre DeviceGray/RGB/CMYK (componentes 0..255).

    DeviceGray->RGB replica; RGB->Gray usa Lum (0.3,0.59,0.11); RGB->CMYK
    usa K=min(1-R,1-G,1-B); CMYK->RGB usa R=255-min(255,C+K) (la formula de
    la especificacion ya usada por `cmyk_a_rgb`).  Para espacios PDF
    arbitrarios use `color_pdf.convertir_color_espacio`.
    """
    def norm(nombre):
        n = str(nombre).lstrip('/')
        if n.startswith('Device'):
            n = n[6:]
        return {'G': 'Gray', 'Gray': 'Gray', 'RGB': 'RGB', 'DeviceRGB': 'RGB',
                'CMYK': 'CMYK', 'C': 'CMYK'}.get(n, n)
    o = norm(origen)
    d = norm(destino)
    col = tuple(float(v) for v in color)
    c = m = y = k = None
    if o == 'Gray':
        r, g, b = col[0], col[0], col[0]
    elif o == 'RGB':
        r, g, b = col[:3]
    elif o == 'CMYK':
        c, m, y, k = col[:4]
        r, g, b = cmyk_a_rgb(c, m, y, k)
    else:
        raise ValueError('espacio de origen no soportado: %r' % (origen,))
    if d == 'Gray':
        v = int(0.3 * r + 0.59 * g + 0.11 * b + 0.5)
        return (max(0, min(255, v)),)
    if d in ('RGB', ''):
        return (int(r + 0.5), int(g + 0.5), int(b + 0.5))
    if d in ('CMYK', 'C'):
        if c is None:
            rn, gn, bn = r / 255.0, g / 255.0, b / 255.0
            kk = min(1.0 - rn, 1.0 - gn, 1.0 - bn)
            if kk >= 1.0:
                cc = mm = yy = 0.0
            else:
                cc = (1.0 - rn - kk) / (1.0 - kk)
                mm = (1.0 - gn - kk) / (1.0 - kk)
                yy = (1.0 - bn - kk) / (1.0 - kk)
            return tuple(int(max(0.0, min(1.0, v)) * 255.0 + 0.5)
                         for v in (cc, mm, yy, kk))
        return tuple(int(max(0, min(255, v)) + 0.5) for v in (c, m, y, k))
    raise ValueError('espacio de destino no soportado: %r' % (destino,))


def tabla_tr(tr):
    """Normaliza /TR o /BC a lista de 256 enteros 0..255 (o None).

    Admite lista/bytes de 256, callable t->[0,1], lista de 2 extremos,
    diccionario de funcion PDF Type 2 (C0/C1/N) y Type 0 muestreada con
    `datos`/`muestras` (interpolacion lineal).
    """
    if tr is None:
        return None
    if isinstance(tr, (bytes, bytearray)):
        valores = list(tr)
        if len(valores) >= 256:
            return [int(v) & 255 for v in valores[:256]]
        tr = valores
    if isinstance(tr, (list, tuple)):
        if len(tr) >= 256:
            return [max(0, min(255, int(v))) for v in tr[:256]]
        if len(tr) == 1:
            v = max(0, min(255, int(tr[0])))
            return [v] * 256
        if len(tr) == 2:
            a = float(tr[0])
            b = float(tr[1])
            if max(abs(a), abs(b)) > 1.0:
                out = []
                for i in range(256):
                    v = a + (b - a) * i / 255.0
                    out.append(max(0, min(255, int(v + 0.5))))
                return out
            return [max(0, min(255, int((a + (b - a) * i / 255.0) * 255.0 + 0.5)))
                    for i in range(256)]
        # lista corta muestreada
        n = len(tr)
        out = []
        for i in range(256):
            pos = i * (n - 1) / 255.0
            lo = int(pos)
            hi = min(n - 1, lo + 1)
            frac = pos - lo
            v = float(tr[lo]) * (1 - frac) + float(tr[hi]) * frac
            out.append(max(0, min(255, int(v * 255.0 + 0.5))))
        return out
    if callable(tr):
        out = []
        for i in range(256):
            v = tr(i / 255.0)
            if isinstance(v, (list, tuple)):
                v = v[0]
            out.append(max(0, min(255, int(float(v) * 255.0 + 0.5))))
        return out
    if isinstance(tr, dict):
        ft = int(tr.get('FunctionType', 2))
        if ft == 2:
            c0 = tr.get('C0', [0.0])
            c1 = tr.get('C1', [1.0])
            if isinstance(c0, (list, tuple)):
                c0 = c0[0]
            if isinstance(c1, (list, tuple)):
                c1 = c1[0]
            n = float(tr.get('N', 1.0))
            out = []
            for i in range(256):
                t = (i / 255.0) ** n
                v = float(c0) + (float(c1) - float(c0)) * t
                out.append(max(0, min(255, int(v * 255.0 + 0.5))))
            return out
        if ft == 0:
            datos = tr.get('datos', tr.get('muestras', tr.get('valores')))
            if datos is not None:
                return tabla_tr(list(datos))
            size = tr.get('Size', [256])
            if isinstance(size, (list, tuple)):
                size = size[0]
            # sin muestras: rampa identidad
            return list(range(256))
        # Type 4 u otra: identidad razonable si no se puede evaluar aqui
        return list(range(256))
    v = max(0, min(255, int(float(tr) * 255.0 + 0.5)))
    return [v] * 256


def evaluar_tr(tr, x):
    """Evalua una tabla/funcion /TR en x 0..255 y devuelve byte 0..255."""
    if tr is None:
        return max(0, min(255, int(x)))
    if callable(tr) and not isinstance(tr, (list, tuple, dict, bytes)):
        v = tr(x / 255.0)
        if isinstance(v, (list, tuple)):
            v = v[0]
        return max(0, min(255, int(float(v) * 255.0 + 0.5)))
    tabla = tabla_tr(tr)
    return tabla[max(0, min(255, int(x)))]


def hornear_smask_alpha(grupo, tr=None):
    """Referencia Python de /S /Alpha: TR[alfa premultiplicado]."""
    out = []
    for px in grupo:
        v = int(px[3]) & 255
        if tr is not None:
            v = evaluar_tr(tr, v)
        out.append(v)
    return out


def hornear_smask_luminosidad(grupo, bc=(255, 255, 255), tr=None, cs=None):
    """Referencia Python de /S /Luminosity sobre grupo premultiplicado.

    Compone cada muestra sobre /BC opaco, convierte al espacio de color de
    luminosidad (por defecto DeviceRGB) y aplica Lum = (77R+151G+28B+128)//256
    con la misma aritmetica que `hornear_smask_luminosidad` de color_pdf.
    """
    if cs is not None:
        base = str(cs).replace('/', '')
        if base in ('DeviceGray', 'G', 'Gray'):
            bc_eff = (int(bc[0]) & 255,) * 3
        elif base in ('DeviceCMYK', 'CMYK', 'C'):
            bcv = tuple(int(c) & 255 for c in bc[:4]) + (0,) * 4
            bc_eff = cmyk_a_rgb(*bcv[:4])
        else:
            bc_eff = tuple(int(c) & 255 for c in bc[:3])
    else:
        bc_eff = tuple(int(c) & 255 for c in bc[:3])
    salida = []
    for sr, sg, sb, sa in grupo:
        inv = 255 - sa
        cr = sr + mul255(inv, bc_eff[0])
        cg = sg + mul255(inv, bc_eff[1])
        cb = sb + mul255(inv, bc_eff[2])
        lum = (77 * cr + 151 * cg + 28 * cb + 128) // 256
        lum = max(0, min(255, lum))
        if tr is not None:
            lum = evaluar_tr(tr, lum)
        salida.append(lum)
    return salida


def hornea_smask(grupo, s='Luminosity', bc=(255, 255, 255), tr=None,
                 cs=None):
    """Elige /S /Alpha o /S /Luminosity."""
    s = str(s or 'Luminosity').lstrip('/')
    if s in ('Alpha', 'A'):
        return hornear_smask_alpha(grupo, tr=tr)
    return hornear_smask_luminosidad(grupo, bc=bc, tr=tr, cs=cs)




def hornear_smask(grupo, s='Luminosity', bc=(0, 0, 0), tr=None, cs=None):
    """Elige /S /Alpha o /S /Luminosity (alias de hornea_smask)."""
    return hornea_smask(grupo, s=s, bc=bc, tr=tr, cs=cs)


def multiplicar_cobertura(alfa, cobertura):
    """Alfa efectivo de una muestra: mul255(alfa, cobertura 0..255)."""
    return mul255(max(0, min(255, int(alfa))),
                  max(0, min(255, int(cobertura))))


def intersecar_cobertura(a, b):
    """Interseccion de dos mascaras de cobertura 0..255 (producto redondeado)."""
    return [mul255(int(x) & 255, int(y) & 255) for x, y in zip(a, b)]


def tabla_atenuacion(alfa):
    """Producto redondeado x*y/255 en 8 bits: (x*y + 127) // 255."""
    return (x * y + 127) // 255


def mul255(x, y):
    """Producto redondeado x*y/255 en 8 bits: (x*y + 127) // 255."""
    return (x * y + 127) // 255


def pdf_a_byte(valor):
    """Convierte un componente PDF 0..1 a byte 0..255 con redondeo."""
    if valor <= 0.0:
        return 0
    if valor >= 1.0:
        return 255
    return int(valor * 255.0 + 0.5)


def gris_a_rgb(g):
    """DeviceGray (0..255) a RGB recto (0..255)."""
    return (g, g, g)


def rgb_a_rgb(r, g, b):
    """DeviceRGB (0..255) a RGB recto (0..255)."""
    return (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)))


def cmyk_a_rgb(c, m, y, k):
    """DeviceCMYK (0..255) a RGB con R = 255 - min(255, C + K)."""
    return (
        255 - min(255, c + k),
        255 - min(255, m + k),
        255 - min(255, y + k),
    )


def indexed_a_rgb(indice, paleta):
    """Indice Indexed clampado a [0, len(paleta)-1] contra paleta RGB."""
    if not paleta:
        return (0, 0, 0)
    i = max(0, min(len(paleta) - 1, int(indice)))
    return tuple(paleta[i][:3])


def lut_tinta(funcion, n=256):
    """Muestrea funcion(t in [0,1]) -> RGB en una LUT de n entradas de bytes."""
    salida = []
    for i in range(n):
        t = i / float(n - 1)
        color = funcion(t)
        salida.append(tuple(max(0, min(255, int(c + 0.5))) for c in color[:3]))
    return salida


def devicen_a_rgb(componentes, funcion):
    """DeviceN de n tintas: evalua tintTransform y redondea su RGB resultante."""
    color = funcion(list(componentes))
    return tuple(max(0, min(255, int(c + 0.5))) for c in color[:3])


def tabla_mezcla_opaca(modo, cs, alfa=255):
    """Tablas 1D por canal T[c] para un modo separable sobre fondo opaco.

    T_canal[c] = round((alfa * B(c, Cs) + (255 - alfa) * c) / 255).
    Devuelve tres listas de 256 enteros (R, G, B).
    """
    if modo not in BLENDS_SEPARABLES:
        raise ValueError('modo separable desconocido: %r' % modo)
    tablas = []
    for canal in range(3):
        cs_c = int(cs[canal])
        tabla = []
        for cb in range(256):
            bv = mezcla_canal(modo, cb, cs_c)
            tabla.append((alfa * bv + (255 - alfa) * cb + 127) // 255)
        tablas.append(tabla)
    return tablas


def tabla_atenuacion(alfa):
    """Tabla T[c] = mul255(c, 255 - alfa) para source-over de alfa constante."""
    inv = 255 - alfa
    return [mul255(c, inv) for c in range(256)]


def premultiplicar(rgb, alfa):
    """Color recto + alfa -> pixel RGBA premultiplicado en cuatro celdas."""
    r, g, b = rgb
    return (mul255(r, alfa), mul255(g, alfa), mul255(b, alfa), alfa)


class Marco:
    """Disposicion de cinta para un lienzo W x H y sus buffers opcionales.

    El estado fijo (constantes, scissor, temporal del corredor) vive al
    principio; detras hay una pila de trabajo de `CAPACIDAD_TRABAJO` celdas que
    las funciones reservan y limpian con `reserva(b, n)`.  `fb` ocupa 4*W*H
    celdas (R', G', B', A por pixel, en orden de filas).  Los buffers
    opcionales son `grupo` (4*W*H), `mascara` (W*H), `tabla` (1024 celdas),
    `paleta` (1024), `lut` (1024) y, con con_clip, las envolventes `clipL`,
    `clipR`, `clipLn` y `clipRn` (H celdas cada una).
    """

    def __init__(self, ancho, alto, base=100, con_grupo=False,
                 con_mascara=False, con_tabla=False, con_paleta=False,
                 con_lut=False, con_clip=False, pasillo=None,
                 lut_md_celdas=0, con_lut_md=False):
        assert ancho > 0 and alto > 0 and base >= 100
        self.W = ancho
        self.H = alto
        self.base = base
        self._off = {n: i for i, n in enumerate(NOMBRES_MARCO)}
        d = base + len(NOMBRES_MARCO)
        self.W0 = d
        d += CAPACIDAD_TRABAJO
        self._sp = 0
        self.grupo = None
        self.mascara = None
        self.tabla = None
        self.paleta = None
        self.lut = None
        self.lut_md = None
        self.lut_md_celdas = 0
        self.clipL = self.clipR = self.clipLn = self.clipRn = None
        longitudes = [4 * ancho * alto]
        if con_grupo:
            self.grupo = d
            d += 4 * ancho * alto
            longitudes.append(4 * ancho * alto)
        if con_mascara:
            self.mascara = d
            d += ancho * alto
            longitudes.append(ancho * alto)
        if con_tabla:
            self.tabla = d
            d += 1024
            longitudes.append(1024)
        if con_paleta:
            self.paleta = d
            d += 1024
            longitudes.append(1024)
        if con_lut:
            self.lut = d
            d += 1024
            longitudes.append(1024)
        # Tabla multidimensional acotada (DeviceN/LUT de transformacion):
        # `con_lut_md=True` reserva el maximo habitual (65536*3 celdas) o se
        # pide el tamano exacto con `lut_md_celdas=N` (3 celdas por muestra).
        if con_lut_md and not lut_md_celdas:
            lut_md_celdas = 3 * 65536
        if lut_md_celdas:
            lut_md_celdas = max(3, int(lut_md_celdas))
            self.lut_md = d
            self.lut_md_celdas = lut_md_celdas
            d += lut_md_celdas
            longitudes.append(lut_md_celdas)
        if con_clip:
            self.clipL = d
            d += alto
            self.clipR = d
            d += alto
            self.clipLn = d
            d += alto
            self.clipRn = d
            d += alto
            longitudes.append(alto)
        self.fb = d
        d += 4 * ancho * alto
        self.fin_buffers = d
        max_idx = max(longitudes) - 1
        if pasillo is None:
            pasillo = d + 8
        assert pasillo >= d, 'el pasillo debe estar a la derecha de los buffers'
        self.pasillo = pasillo
        self.max_idx = max_idx
        self.fin_pasillo = pasillo + max_idx + 4
        self.fin_cinta = d

    def c(self, nombre):
        """Direccion absoluta de una celda de estado nombrada."""
        return self.base + self._off[nombre]

    @contextmanager
    def reserva(self, b, n):
        """Reserva n celdas de trabajo y emite su limpieza al salir."""
        inicio = self._sp
        assert inicio + n <= CAPACIDAD_TRABAJO, 'desbordamiento de trabajo'
        celdas = [self.W0 + inicio + i for i in range(n)]
        self._sp = inicio + n
        try:
            yield celdas
        finally:
            for celda in celdas:
                b.clear(celda)
            self._sp = inicio


def iniciar_marco(b, M):
    """Inicializa constantes, temporales fijos y el scissor a la pagina entera."""
    valores = {
        'K_1': 1, 'K_2': 2, 'K_4': 4, 'K_127': 127, 'K_255': 255,
        'K_256': 256, 'K_510': 510, 'K_W': M.W, 'K_H': M.H,
        'K_FW': 4 * M.W,
        'CLIP_X0': 0, 'CLIP_Y0': 0, 'CLIP_X1': M.W, 'CLIP_Y1': M.H,
        'IDX_TMP': 0,
    }
    for nombre, valor in valores.items():
        _poner(b, M.c(nombre), valor)


def _poner(b, addr, val):
    val = int(val)
    b.at(addr)
    b.emit('[-]')
    while val > 0:
        n = 2000 if val > 2000 else val
        b.at(addr)
        b.emit('+' * n)
        val -= n


def _cargar_secuencia(b, base, valores):
    b.at(base)
    for v in valores:
        v = int(v)
        b.raw('[-]')
        if v > 0:
            b.raw('+' * v)
        b.raw('>')


def _copiar(b, M, dst, src, tmp):
    b.clear(dst)
    b.copy(src, dst, tmp)


def _sumar(b, M, dst, src, tmp):
    b.copy(src, dst, tmp)


def _restar(b, M, dst, src, tmp):
    b.sub_cell(dst, src, tmp)


def _no1(b, M, a, out, tmp):
    _poner(b, out, 1)
    b.sub_cell(out, a, tmp)


def _y_logico(b, M, a, c, out, tmp, neg):
    _poner(b, out, 0)
    b.copy(a, out, tmp)
    _no1(b, M, c, neg, tmp)
    b.if_(neg, lambda: b.clear(out))


def _lt(b, M, a, c, out):
    with M.reserva(b, 4) as w:
        b.lt(a, c, out, w[0], w[1], w[2], scratch=w[3])


def _min(b, M, a, c, out, tmp, flag):
    _copiar(b, M, out, a, tmp)
    _lt(b, M, c, a, flag)
    b.if_(flag, lambda: _copiar(b, M, out, c, tmp))


def _max(b, M, a, c, out, tmp, flag):
    _copiar(b, M, out, a, tmp)
    _lt(b, M, a, c, flag)
    b.if_(flag, lambda: _copiar(b, M, out, c, tmp))


def _dividir_redondeado(b, M, valor, divisor_cell, out):
    """out = valor // divisor_cell; `valor` ya lleva el sesgo de redondeo."""
    with M.reserva(b, 5) as w:
        menos, ge, cont, tmp = w[0], w[1], w[2], w[3]
        b.clear(out)
        _poner(b, cont, 1)
        def paso():
            _lt(b, M, valor, divisor_cell, menos)
            _no1(b, M, menos, ge, tmp)
            b.if_(menos, lambda: b.clear(cont))
            def resta():
                _restar(b, M, valor, divisor_cell, tmp)
                b.add(out, 1)
            b.if_(ge, resta)
        b.while_(cont, paso)


def _mul255(b, M, a, c, out):
    """out = mul255(a, c) = (a*c + 127)//255; conserva a y c."""
    with M.reserva(b, 7) as w:
        cnt, prod, tmp = w[0], w[1], w[2]
        _copiar(b, M, cnt, c, tmp)
        b.clear(prod)
        def multiplica():
            _sumar(b, M, prod, a, tmp)
            b.sub(cnt, 1)
        b.while_(cnt, multiplica)
        b.add(prod, 127)
        _dividir_redondeado(b, M, prod, M.c('K_255'), out)


def _multiplicar_const(b, M, src, k, out, tmp):
    with M.reserva(b, 1) as w:
        cnt = w[0]
        _poner(b, cnt, k)
        b.clear(out)
        def paso():
            b.copy(src, out, tmp)
            b.sub(cnt, 1)
        b.while_(cnt, paso)


def _leer_canal(b, M, base, pix4, k, out, idxc, tmp):
    if k == 0:
        co.idx_get(b, M, base, pix4, out)
    else:
        b.clear(idxc)
        b.copy(pix4, idxc, tmp)
        b.add(idxc, k)
        co.idx_get(b, M, base, idxc, out)
        b.clear(idxc)


def _escribir_canal(b, M, base, pix4, k, val, idxc, tmp):
    if k == 0:
        co.idx_set(b, M, base, pix4, val)
    else:
        b.clear(idxc)
        b.copy(pix4, idxc, tmp)
        b.add(idxc, k)
        co.idx_set(b, M, base, idxc, val)
        b.clear(idxc)


def _iterar_rect(b, M, x0, y0, x1, y1, cuerpo):
    """Ejecuta cuerpo(pix, pix4) para cada pixel de [x0,x1)x[y0,y1)."""
    with M.reserva(b, 16) as w:
        cnt, base4, pixrow, pix4, rowcnt, xcnt0, xcnt = w[0:7]
        okx, oky, tmp, pix, aux, aux2 = w[7:13]
        _lt(b, M, x0, x1, okx)
        _lt(b, M, y0, y1, oky)
        def bucle():
            b.clear(base4)
            _copiar(b, M, cnt, y0, tmp)
            def fase_y():
                _sumar(b, M, base4, M.c('K_FW'), tmp)
                b.sub(cnt, 1)
            b.while_(cnt, fase_y)
            _copiar(b, M, cnt, x0, tmp)
            def fase_x4():
                b.add(base4, 4)
                b.sub(cnt, 1)
            b.while_(cnt, fase_x4)
            b.clear(pixrow)
            _copiar(b, M, cnt, y0, tmp)
            def fase_yw():
                _sumar(b, M, pixrow, M.c('K_W'), tmp)
                b.sub(cnt, 1)
            b.while_(cnt, fase_yw)
            _copiar(b, M, cnt, x0, tmp)
            def fase_x1():
                b.add(pixrow, 1)
                b.sub(cnt, 1)
            b.while_(cnt, fase_x1)
            _copiar(b, M, xcnt0, x1, tmp)
            _restar(b, M, xcnt0, x0, tmp)
            _copiar(b, M, rowcnt, y1, tmp)
            _restar(b, M, rowcnt, y0, tmp)
            def fila():
                _copiar(b, M, pix4, base4, tmp)
                _copiar(b, M, pix, pixrow, tmp)
                _copiar(b, M, xcnt, xcnt0, tmp)
                def pixel():
                    cuerpo(pix, pix4)
                    b.add(pix, 1)
                    b.add(pix4, 4)
                    b.sub(xcnt, 1)
                b.while_(xcnt, pixel)
                _sumar(b, M, base4, M.c('K_FW'), tmp)
                _sumar(b, M, pixrow, M.c('K_W'), tmp)
                b.sub(rowcnt, 1)
            b.while_(rowcnt, fila)
        b.if_(okx, lambda: b.if_(oky, bucle))


def _preparar_limites(b, M, x0, y0, x1, y1, bx0, by0, bx1, by1,
                      cx0, cy0, cx1, cy1, tmp, flag):
    _poner(b, cx0, x0)
    _poner(b, cy0, y0)
    _poner(b, cx1, x1)
    _poner(b, cy1, y1)
    _max(b, M, M.c('CLIP_X0'), cx0, bx0, tmp, flag)
    _min(b, M, M.c('CLIP_X1'), cx1, bx1, tmp, flag)
    _max(b, M, M.c('CLIP_Y0'), cy0, by0, tmp, flag)
    _min(b, M, M.c('CLIP_Y1'), cy1, by1, tmp, flag)


def _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo, con_scissor=True):
    x0 = max(0, min(M.W, int(x0)))
    y0 = max(0, min(M.H, int(y0)))
    x1 = max(0, min(M.W, int(x1)))
    y1 = max(0, min(M.H, int(y1)))
    with M.reserva(b, 10) as w:
        bx0, by0, bx1, by1 = w[0:4]
        cx0, cy0, cx1, cy1, tmp, flag = w[4:10]
        if con_scissor:
            _preparar_limites(b, M, x0, y0, x1, y1, bx0, by0, bx1, by1,
                              cx0, cy0, cx1, cy1, tmp, flag)
        else:
            _poner(b, bx0, x0)
            _poner(b, by0, y0)
            _poner(b, bx1, x1)
            _poner(b, by1, y1)
        _iterar_rect(b, M, bx0, by0, bx1, by1, cuerpo)


def _cuerpo_normal_const(b, M, base, pix4, cs, alfa):
    if alfa == 0:
        return
    with M.reserva(b, 9) as w:
        tmp, idxc, val, d, m, inv, out = w[0:7]
        if alfa == 255:
            for k, c in enumerate((cs[0], cs[1], cs[2], 255)):
                _poner(b, val, c)
                _escribir_canal(b, M, base, pix4, k, val, idxc, tmp)
        else:
            _poner(b, inv, 255 - alfa)
            srcpre = (mul255(cs[0], alfa), mul255(cs[1], alfa),
                      mul255(cs[2], alfa), alfa)
            for k in range(4):
                _leer_canal(b, M, base, pix4, k, d, idxc, tmp)
                _mul255(b, M, d, inv, m)
                b.add(m, srcpre[k])
                _escribir_canal(b, M, base, pix4, k, m, idxc, tmp)


def cargar_tabla_generica(b, M, valores, base=None):
    """Escribe una tabla de constantes (lista de enteros) en celdas de M.tabla."""
    if base is None:
        base = M.tabla
    if base is None:
        raise ValueError('se necesita Marco(con_tabla=True)')
    _cargar_secuencia(b, base, [int(v) & 0xFF for v in valores])


def cargar_tabla_mezcla(b, M, modo, cs, alfa=255):
    """Carga T_R, T_G y T_B (256 entradas cada una) en M.tabla."""
    tablas = tabla_mezcla_opaca(modo, tuple(int(c) for c in cs[:3]), alfa)
    base = M.tabla
    if base is None:
        raise ValueError('se necesita Marco(con_tabla=True)')
    valores = []
    for k in range(3):
        valores.extend(tablas[k])
    _cargar_secuencia(b, base, valores)
    return base


def tabla_mezcla_bruta(modo, cs):
    """Tablas 1D B[c] = mezcla_canal(modo, c, Cs_canal), sin alfa."""
    if modo not in BLENDS_SEPARABLES:
        raise ValueError('modo separable desconocido: %r' % (modo,))
    cs = tuple(int(c) for c in cs[:3])
    return [[mezcla_canal(modo, cb, cs[k]) for cb in range(256)]
            for k in range(3)]


def cargar_tabla_mezcla_bruta(b, M, modo, cs, base=None):
    """Carga las tres tablas B(cb, Cs) de un modo separable en M.tabla."""
    if base is None:
        base = M.tabla
    if base is None:
        raise ValueError('se necesita Marco(con_tabla=True)')
    tablas = tabla_mezcla_bruta(modo, cs)
    valores = []
    for k in range(3):
        valores.extend(tablas[k])
    _cargar_secuencia(b, base, valores)
    return base


# -- operaciones aritmeticas de 0..255 para los emisores generales ----------

def _mul_llano(b, M, a, c, out):
    """out = a * c sin dividir (0..65025); conserva a y c."""
    with M.reserva(b, 2) as w:
        cnt, tmp = w[0], w[1]
        _copiar(b, M, cnt, c, tmp)
        b.clear(out)
        def paso():
            _sumar(b, M, out, a, tmp)
            b.sub(cnt, 1)
        b.while_(cnt, paso)


def _div_redondeado_var(b, M, num, den, out):
    """out = round(num/den) con num >= 0, den > 0 (celdas runtime)."""
    with M.reserva(b, 7) as w:
        rem, menor, parar, cuo, d2, tmp, flag = w[0:7]
        _copiar(b, M, rem, num, tmp)
        b.clear(out)
        _lt(b, M, rem, den, menor)
        b.clear(parar)
        _no1(b, M, menor, parar, tmp)
        def resta():
            _restar(b, M, rem, den, tmp)
            b.add(out, 1)
            _lt(b, M, rem, den, menor)
            b.clear(parar)
            _no1(b, M, menor, parar, tmp)
        b.while_(parar, resta)
        # redondeo: si 2*resto >= den, +1
        _copiar(b, M, d2, rem, tmp)
        _sumar(b, M, d2, rem, tmp)
        _lt(b, M, d2, den, menor)
        b.clear(flag)
        _no1(b, M, menor, flag, tmp)
        b.if_(flag, lambda: b.add(out, 1))


def _min_celda(b, M, a, c, out):
    with M.reserva(b, 3) as w:
        tmp, flag = w[0], w[1]
        _min(b, M, a, c, out, tmp, flag)


def _max_celda(b, M, a, c, out):
    with M.reserva(b, 3) as w:
        tmp, flag = w[0], w[1]
        _max(b, M, a, c, out, tmp, flag)


def _lum255_celdas(b, M, r, g, bl, out):
    """Lum en 8 bits: (77*r + 151*g + 28*bl + 128) // 256."""
    with M.reserva(b, 8) as w:
        wr, wg, wb, acc, tmp, bias, tmp2, tmp3 = w[0:8]
        _multiplicar_const(b, M, r, 77, wr, tmp)
        _multiplicar_const(b, M, g, 151, wg, tmp)
        _multiplicar_const(b, M, bl, 28, wb, tmp)
        _copiar(b, M, acc, wr, tmp)
        _sumar(b, M, acc, wg, tmp)
        _sumar(b, M, acc, wb, tmp)
        b.add(acc, 128)
        _dividir_redondeado(b, M, acc, M.c('K_256'), out)


def _set_sat_celdas(b, M, r, g, bl, s_cell, outr, outg, outb):
    """SetSat(C, s) en celdas 0..255: min->0, max->s, medio escalado."""
    with M.reserva(b, 28) as w:
        cmax, cmin, rango = w[0], w[1], w[2]
        tmp, tmax, tmin, tmf, tmf2 = w[3], w[4], w[5], w[6], w[7]
        _max(b, M, r, g, tmax, tmp, tmf)
        _max(b, M, tmax, bl, cmax, tmp, tmf)
        _min(b, M, r, g, tmin, tmp, tmf)
        _min(b, M, tmin, bl, cmin, tmp, tmf)
        _copiar(b, M, rango, cmax, tmp)
        _restar(b, M, rango, cmin, tmp)
        v, es_menor, no_menor, gt, ltmax, no_ltmax, num, prod = w[8:16]
        f_rango, f_gt, ff = w[16], w[17], w[18]
        for k, (src, dst) in enumerate(((r, outr), (g, outg), (bl, outb))):
            _copiar(b, M, v, src, tmp)
            b.clear(dst)
            _lt(b, M, cmin, cmax, f_rango)
            def normal(src=src, dst=dst, v=v, tmax=tmax, tmin=tmin,
                       cmax=cmax, cmin=cmin, rango=rango, tmp=tmp,
                       no_menor=no_menor, gt=gt, ltmax=ltmax,
                       no_ltmax=no_ltmax, num=num, prod=prod,
                       f_gt=f_gt, ff=ff):
                # v <= cmin => min => 0 (dst ya 0); solo seguir si cmin < v
                _lt(b, M, cmin, v, gt)
                def mas_que_min():
                    _lt(b, M, v, cmax, ltmax)
                    _no1(b, M, ltmax, no_ltmax, tmp)
                    def medio():
                        _copiar(b, M, num, v, tmp)
                        _restar(b, M, num, cmin, tmp)
                        _mul_llano(b, M, num, s_cell, prod)
                        _div_redondeado_var(b, M, prod, rango, dst)
                    b.if_(ltmax, medio)
                    def maximo():
                        _copiar(b, M, dst, s_cell, tmp)
                    b.if_(no_ltmax, maximo)
                b.if_(gt, mas_que_min)
            if k == 0:
                b.if_(f_rango, normal)
            else:
                _lt(b, M, cmin, cmax, f_rango)
                b.if_(f_rango, normal)


def _clip_x_con_signo(b, M, X, L, den, fac, dst):
    """dst = L + signo(X-L) * round(|X-L| * fac / den), con clamp a 0."""
    with M.reserva(b, 22) as w:
        tmp, dsign, mag, prod, q, ff, t2, t3 = w[0:8]
        # dsign = 1 si X < L
        _lt(b, M, X, L, dsign)
        # mag = |X - L| usando la rama segun dsign; conservar dsign aparte
        b.clear(mag)
        neg = w[8]
        _copiar(b, M, neg, dsign, tmp)
        def rama_neg():
            _copiar(b, M, mag, L, tmp)
            _restar(b, M, mag, X, tmp)
        def rama_pos():
            _copiar(b, M, mag, X, tmp)
            _restar(b, M, mag, L, tmp)
        b.if_(neg, rama_neg)
        # si X >= L restar; recomputar condicion en ff (no toca dsign)
        _lt(b, M, X, L, ff)
        b.clear(t2)
        _no1(b, M, ff, t2, tmp)
        b.if_(t2, rama_pos)
        # prod = mag * fac; q = round(prod/den); den > 0
        _mul_llano(b, M, mag, fac, prod)
        _div_redondeado_var(b, M, prod, den, q)
        # base dst = L
        b.clear(dst)
        _copiar(b, M, dst, L, tmp)
        # Sumar si dsign==0; restar si dsign==1 (clamp 0)
        _no1(b, M, dsign, ff, tmp)   # ff=1 si dsign==0
        def suma():
            _sumar(b, M, dst, q, tmp)
        b.if_(ff, suma)
        b.clear(ff)
        _copiar(b, M, ff, dsign, tmp)
        def resta():
            _lt(b, M, L, q, t3)      # L < q -> resultado 0
            b.clear(dst)
            def normal():
                _copiar(b, M, dst, L, tmp)
                _restar(b, M, dst, q, tmp)
            b.clear(t2)
            _no1(b, M, t3, t2, tmp)
            b.if_(t2, normal)
        b.if_(ff, resta)


def _set_lum_celdas(b, M, r, g, bl, l_cell, outr, outg, outb):
    """SetLum(C, l) en 8 bits con ClipColor completo (celdas 0..255)."""
    with M.reserva(b, 40) as w:
        tmp = w[0]
        lum_base = w[1]
        _lum255_celdas(b, M, r, g, bl, lum_base)
        X = [w[2], w[3], w[4]]
        # X = canal + l + 255 - lum_base  (0..510)
        for src, dst in ((r, X[0]), (g, X[1]), (bl, X[2])):
            _copiar(b, M, dst, src, tmp)
            _sumar(b, M, dst, l_cell, tmp)
            b.add(dst, 255)
            _restar(b, M, dst, lum_base, tmp)
        L = w[5]
        _copiar(b, M, L, l_cell, tmp)
        b.add(L, 255)
        xmax, xmin = w[6], w[7]
        t1, t2, t3 = w[8], w[9], w[10]
        _max(b, M, X[0], X[1], t1, t2, t3)
        _max(b, M, t1, X[2], xmax, t2, t3)
        _min(b, M, X[0], X[1], t1, t2, t3)
        _min(b, M, t1, X[2], xmin, t2, t3)
        xmax_orig = w[11]
        _copiar(b, M, xmax_orig, xmax, tmp)
        # primera correccion: xmin < 255
        f_min, den, ff, nof = w[12], w[13], w[14], w[15]
        _lt(b, M, xmin, M.c('K_255'), f_min)
        _poner(b, den, 0)
        _copiar(b, M, den, L, tmp)
        _restar(b, M, den, xmin, tmp)    # L - xmin > 0
        Y = [w[16], w[17], w[18]]
        no_min = w[25]
        _no1(b, M, f_min, no_min, tmp)
        for k in range(3):
            def fc_min(Xk=X[k], Yk=Y[k]):
                _clip_x_con_signo(b, M, Xk, L, den, l_cell, Yk)
            if k == 0:
                b.if_(f_min, fc_min)
            else:
                # f_min se consume en el primer if_: recomputar en ff
                _lt(b, M, xmin, M.c('K_255'), ff)
                b.if_(ff, fc_min)
        # si no f_min, Y = X
        for k in range(3):
            def copia_sin(Xk=X[k], Yk=Y[k]):
                _copiar(b, M, Yk, Xk, tmp)
            b.clear(ff)
            _copiar(b, M, ff, no_min, tmp)
            b.if_(ff, copia_sin)
        # segunda correccion sobre Y: xmax_orig > 510
        f_max, den2, fac = w[19], w[20], w[21]
        _lt(b, M, M.c('K_510'), xmax_orig, f_max)
        _copiar(b, M, den2, xmax_orig, tmp)
        _restar(b, M, den2, L, tmp)      # xmax - L > 0
        _poner(b, fac, 255)
        _restar(b, M, fac, l_cell, tmp)  # 255 - l
        Z = [w[22], w[23], w[24]]
        no_max = w[26]
        _no1(b, M, f_max, no_max, tmp)
        for k in range(3):
            def fc_max(Yk=Y[k], Zk=Z[k]):
                _clip_x_con_signo(b, M, Yk, L, den2, fac, Zk)
            if k == 0:
                b.if_(f_max, fc_max)
            else:
                _lt(b, M, M.c('K_510'), xmax_orig, ff)
                b.if_(ff, fc_max)
        for k in range(3):
            def copia_sin2(Yk=Y[k], Zk=Z[k]):
                _copiar(b, M, Zk, Yk, tmp)
            b.clear(ff)
            _copiar(b, M, ff, no_max, tmp)
            b.if_(ff, copia_sin2)
        # Z - 255 clamp 0..255 -> out
        for Zk, dst in ((Z[0], outr), (Z[1], outg), (Z[2], outb)):
            _poner(b, dst, 0)
            _lt(b, M, M.c('K_255'), Zk, ff)
            def hay():
                _copiar(b, M, dst, Zk, tmp)
                _restar(b, M, dst, M.c('K_255'), tmp)
                # clamp a 255
                _lt(b, M, M.c('K_256'), dst, t1)
                b.if_(t1, lambda: _poner(b, dst, 255))
            b.if_(ff, hay)


def _nonsep_celdas(b, M, modo, cb_r, cb_g, cb_b, cs_r, cs_g, cs_b,
                   out_r, out_g, out_b):
    """B(Cb, Cs) no separable en celdas 0..255 (formulas PDF/W3C exactas)."""
    with M.reserva(b, 40) as w:
        tmp = w[0]
        lr, lg, lb = w[1], w[2], w[3]
        b1, b2, b3 = w[4], w[5], w[6]
        lref = w[7]
        # preparar SetSat segun modo
        if modo in ('Hue', 'Saturation'):
            mx, mn, st = w[8], w[9], w[10]
            t1, t2, t3, t4 = w[11], w[12], w[13], w[14]
            if modo == 'Hue':
                a1, a2, a3 = cb_r, cb_g, cb_b
                s1, s2, s3 = cs_r, cs_g, cs_b   # SetSat sobre Cs
            else:
                a1, a2, a3 = cs_r, cs_g, cs_b
                s1, s2, s3 = cb_r, cb_g, cb_b   # SetSat sobre Cb
            _max(b, M, a1, a2, t1, t2, t3)
            _max(b, M, t1, a3, mx, t2, t3)
            _min(b, M, a1, a2, t1, t2, t3)
            _min(b, M, t1, a3, mn, t2, t3)
            _copiar(b, M, st, mx, tmp)
            _restar(b, M, st, mn, tmp)
            _set_sat_celdas(b, M, s1, s2, s3, st, lr, lg, lb)
            _lum255_celdas(b, M, cb_r, cb_g, cb_b, lref)
            _copiar(b, M, b1, lr, tmp)
            _copiar(b, M, b2, lg, tmp)
            _copiar(b, M, b3, lb, tmp)
        elif modo == 'Color':
            _lum255_celdas(b, M, cb_r, cb_g, cb_b, lref)
            _copiar(b, M, b1, cs_r, tmp)
            _copiar(b, M, b2, cs_g, tmp)
            _copiar(b, M, b3, cs_b, tmp)
        elif modo == 'Luminosity':
            _lum255_celdas(b, M, cs_r, cs_g, cs_b, lref)
            _copiar(b, M, b1, cb_r, tmp)
            _copiar(b, M, b2, cb_g, tmp)
            _copiar(b, M, b3, cb_b, tmp)
        else:
            raise ValueError('modo no separable desconocido: %r' % modo)
        _set_lum_celdas(b, M, b1, b2, b3, lref, out_r, out_g, out_b)


def emitir_pintar_rect(b, M, x0, y0, x1, y1, cs, alfa=255, modo='Normal'):
    """Pinta un rectangulo (coordenadas de pixel) recortado por el scissor.

    Con modo='Normal' usa source-over premultiplicado para cualquier alfa y
    cualquier fondo.  Con los otros modos carga tablas B(cb, Cs) en M.tabla
    (requiere con_tabla=True) y compone con la formula general PDF/W3C
    valida para backdrop de cualquier alfa (no solo opaco), con los 12 modos
    separables y los 4 no separables.
    """
    cs = tuple(int(c) for c in cs[:3])
    alfa = max(0, min(255, int(alfa)))
    if alfa == 0:
        return
    if modo == 'Normal':
        def cuerpo(pix, pix4):
            _cuerpo_normal_const(b, M, M.fb, pix4, cs, alfa)
        _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo)
        return
    if modo not in BLENDS_TODOS:
        raise ValueError('modo de mezcla desconocido: %r' % (modo,))
    if M.tabla is None:
        raise ValueError('se necesita Marco(con_tabla=True)')
    separable = modo in BLENDS_SEPARABLES
    if separable:
        cargar_tabla_mezcla_bruta(b, M, modo, cs)
    def cuerpo_general(pix, pix4):
        with M.reserva(b, 110) as w:
            tmp = w[0]; idxc = w[1]
            dr, dg, db, da = w[2], w[3], w[4], w[5]
            _leer_canal(b, M, M.fb, pix4, 0, dr, idxc, tmp)
            _leer_canal(b, M, M.fb, pix4, 1, dg, idxc, tmp)
            _leer_canal(b, M, M.fb, pix4, 2, db, idxc, tmp)
            _leer_canal(b, M, M.fb, pix4, 3, da, idxc, tmp)
            # Cb recto = dest_pre*255/da (0 si da==0)
            cb = [w[6], w[7], w[8]]
            with M.reserva(b, 4) as ww:
                flag0, tmpb, prod, ff = ww[0], ww[1], ww[2], ww[3]
                _lt(b, M, da, M.c('K_1'), flag0)
                noflag = ff
                _no1(b, M, flag0, noflag, tmp)
                def da_cero():
                    for c in cb:
                        b.clear(c)
                def da_pos():
                    for k, dcell in enumerate((dr, dg, db)):
                        _mul_llano(b, M, dcell, M.c('K_255'), prod)
                        _div_redondeado_var(b, M, prod, da, cb[k])
                b.if_(flag0, da_cero)
                b.if_(noflag, da_pos)
            # B por canal
            B = [w[9], w[10], w[11]]
            if separable:
                with M.reserva(b, 4) as ww:
                    t2, fl, mm, nn = ww[0:4]
                    for k in range(3):
                        if cs[k] == 0 and False:
                            pass
                        co.idx_get(b, M, M.tabla + 256 * k, cb[k], B[k])
            else:
                # fuente recta constante y fondo recto: B no separable
                with M.reserva(b, 6) as ww:
                    sr = ww[0]; sg = ww[1]; sb = ww[2]
                    _poner(b, sr, cs[0]); _poner(b, sg, cs[1])
                    _poner(b, sb, cs[2])
                    _nonsep_celdas(b, M, modo, cb[0], cb[1], cb[2],
                                   sr, sg, sb, B[0], B[1], B[2])
            # composicion
            # da==255 -> formula historica exacta (tabla_mezcla_opaca)
            with M.reserva(b, 24) as ww:
                inv = ww[0]; f255, fmenos = ww[1], ww[2]
                _poner(b, inv, 255 - alfa)
                _lt(b, M, da, M.c('K_255'), fmenos)
                _no1(b, M, fmenos, f255, tmp)
                def opaco():
                    for k, dcell in enumerate((dr, dg, db)):
                        # (alfa*B + inv*Cb + 127)//255
                        t1 = ww[3]; t2 = ww[4]; num = ww[5]; out = ww[6]
                        a_const = ww[7]
                        _poner(b, a_const, alfa)
                        _mul_llano(b, M, a_const, B[k], t1)
                        _mul_llano(b, M, inv, cb[k], t2)
                        _copiar(b, M, num, t1, tmp)
                        _sumar(b, M, num, t2, tmp)
                        _div_redondeado_var(b, M, num, M.c('K_255'), out)
                        _escribir_canal(b, M, M.fb, pix4, k, out, idxc, tmp)
                    a255 = ww[8]
                    _poner(b, a255, 255)
                    _escribir_canal(b, M, M.fb, pix4, 3, a255, idxc, tmp)
                def general():
                    c_alfa = ww[9]; c_inv = ww[10]; c_255 = ww[11]
                    _poner(b, c_alfa, alfa); _poner(b, c_inv, 255 - alfa)
                    _poner(b, c_255, 255)
                    da_inv = ww[12]
                    _copiar(b, M, da_inv, c_255, tmp)
                    _restar(b, M, da_inv, da, tmp)
                    coef2 = ww[13]
                    _mul255(b, M, c_alfa, da_inv, coef2)
                    coef3 = ww[14]
                    _mul255(b, M, c_alfa, da, coef3)
                    for k, dcell in enumerate((dr, dg, db)):
                        t1 = ww[15]; t2 = ww[16]; t3 = ww[17]
                        out = ww[18]; ac = ww[19]; csrc = ww[20]
                        _mul255(b, M, dcell, c_inv, t1)
                        _poner(b, csrc, cs[k])
                        _mul255(b, M, coef2, csrc, t2)
                        _mul255(b, M, coef3, B[k], t3)
                        _copiar(b, M, out, t1, tmp)
                        _sumar(b, M, out, t2, tmp)
                        _sumar(b, M, out, t3, tmp)
                        # clamp a 255
                        flagc = ww[21]; sinf = ww[22]
                        _lt(b, M, out, M.c('K_256'), flagc)
                        b.clear(sinf)
                        _no1(b, M, flagc, sinf, tmp)
                        def satura():
                            _poner(b, out, 255)
                        b.if_(sinf, satura)
                        _escribir_canal(b, M, M.fb, pix4, k, out, idxc, tmp)
                    ao = ww[23]
                    _mul255(b, M, da, c_inv, ao)
                    _sumar(b, M, ao, c_alfa, tmp)
                    _escribir_canal(b, M, M.fb, pix4, 3, ao, idxc, tmp)
                b.if_(f255, opaco)
                b.if_(fmenos, general)
    _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo_general)


def overprint_rgb_pixel(rgb_fondo, fuente_cmyk, opm=0, alfa=255, ais=False):
    """Simulacion RGB de overprint CMYK (referencia Python y del emisor BF).

    Aproxima el destino RGB como CMYK (255-R,255-G,255-B,0); con OPM=0 cada
    colorante de la fuente distinto de 0 reemplaza al del fondo y los ceros
    conservan el del fondo; con OPM=1 reemplaza los cuatro.  Con AIS=true el
    alfa solo actua como forma (si alfa==0 no pinta; si >0 no atenua).  Cada
    canal RGB depende solo de su canal de destino: ver `tabla_overprint_rgb`.
    """
    rgb_fondo = [int(c) & 255 for c in (list(rgb_fondo) + [0, 0, 0])[:3]]
    fuente = [int(c) & 255 for c in (list(fuente_cmyk) + [0, 0, 0, 0])[:4]]
    alfa = max(0, min(255, int(alfa)))
    opm = 1 if int(opm) == 1 else 0
    out = []
    for ch in range(3):
        x = rgb_fondo[ch]
        dest_comp = 255 - x
        src_comp = fuente[ch]
        src_k = fuente[3]
        if opm == 1:
            comp_out, k_out = src_comp, src_k
        else:
            comp_out = src_comp if src_comp != 0 else dest_comp
            k_out = src_k if src_k != 0 else 0
        val = 255 - min(255, comp_out + k_out)
        if ais:
            y = val if alfa > 0 else x
        elif alfa == 255:
            y = val
        else:
            y = (val * alfa + x * (255 - alfa) + 127) // 255
        out.append(max(0, min(255, y)))
    return tuple(out)


def tabla_overprint_rgb(fuente_cmyk, opm=0, alfa=255, ais=False):
    """Tres tablas 1D (256) que emiten el overprint RGB (canal a canal)."""
    tablas = []
    for ch in range(3):
        t = []
        for x in range(256):
            fondo = [0, 0, 0]
            fondo[ch] = x
            t.append(overprint_rgb_pixel(fondo, fuente_cmyk, opm, alfa, ais)[ch])
        tablas.append(t)
    return tablas


def cargar_tabla_mezcla_rgb(b, M, tablas):
    """Carga tres tablas 1D (256 entradas) en M.tabla (T_R,T_G,T_B)."""
    base = M.tabla
    if base is None:
        raise ValueError('se necesita Marco(con_tabla=True)')
    _cargar_secuencia(b, base, [int(v) & 0xFF for t in tablas[:3] for v in t])
    return base


def emitir_pintar_rect_overprint(b, M, x0, y0, x1, y1, fuente_cmyk,
                                 opm=0, alfa=255, ais=False, base=None):
    """Pinta un rectangulo con overprint CMYK simulado sobre fb RGBA.

    Usa las tres tablas 1D de `tabla_overprint_rgb` en M.tabla (con_tabla) y
    escribe el resultado opaco (A=255) recorriendo el rectangulo ligado al
    scissor, igual que los blends separables de `emitir_pintar_rect`.  El
    resultado por pixel coincide con `overprint_rgb_pixel` del color de fondo
    (asumiendo fondo opaco; para fondos con alfa se documenta la aproximacion).
    """
    if M.tabla is None:
        raise ValueError('se necesita Marco(con_tabla=True)')
    if base is None:
        base = M.fb
    tablas = tabla_overprint_rgb(fuente_cmyk, opm, alfa, ais)
    cargar_tabla_mezcla_rgb(b, M, tablas)

    def cuerpo(pix, pix4):
        with M.reserva(b, 8) as w:
            tmp, idxc, val, out = w[0:4]
            for k in range(3):
                _leer_canal(b, M, base, pix4, k, val, idxc, tmp)
                co.idx_get(b, M, M.tabla + 256 * k, val, out)
                _escribir_canal(b, M, base, pix4, k, out, idxc, tmp)
            _poner(b, val, 255)
            _escribir_canal(b, M, base, pix4, 3, val, idxc, tmp)

    _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo)


def knockout_pixel(actual, backdrop, color, alfa=255, cobertura=255):
    """Composicion knockout de un elemento en un grupo RGBA premultiplicado.

    Referencia Python de `emitir_pintar_rect_knockout`: compone color sobre
    el backdrop inicial con `pixel_normal` (via `_premul_normal_rgba`) y
    mezcla con el contenido actual del grupo segun cobertura 0..255 usando
    `mul255` en ambos lados (igual que el emisor BF).
    """
    alfa = max(0, min(255, int(alfa)))
    cov = max(0, min(255, int(cobertura)))
    if not isinstance(backdrop, (list, tuple)) or len(backdrop) < 4:
        backdrop = (0, 0, 0, 0)
    color = tuple(int(c) & 255 for c in color[:3])
    inv = 255 - alfa
    sobre = [
        mul255(color[k], alfa) + mul255(int(backdrop[k]) & 255, inv)
        for k in range(3)
    ] + [alfa + mul255(int(backdrop[3]) & 255, inv)]
    if cov == 255:
        return tuple(sobre)
    if cov == 0:
        return tuple(int(c) & 255 for c in actual[:4])
    invc = 255 - cov
    return tuple(mul255(int(actual[i]) & 255, invc) +
                 mul255(sobre[i], cov) for i in range(4))


def emitir_inicializar_grupo(b, M, base_grupo, base_dest=None,
                             x0=0, y0=0, x1=None, y1=None):
    """Copia el backdrop (buffer destino) al buffer de grupo (no aislado).

    Con `base_dest=None` limpia el grupo a transparente (grupo aislado).
    """
    if x1 is None:
        x1 = M.W
    if y1 is None:
        y1 = M.H
    def cuerpo(pix, pix4):
        with M.reserva(b, 8) as w:
            tmp, idxc, val = w[0:3]
            for k in range(3):
                if base_dest is None:
                    b.clear(val)
                else:
                    _leer_canal(b, M, base_dest, pix4, k, val, idxc, tmp)
                _escribir_canal(b, M, base_grupo, pix4, k, val, idxc, tmp)
    _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo, con_scissor=False)


def emitir_pintar_rect_knockout(b, M, x0, y0, x1, y1, cs, alfa=255,
                                cobertura=255, base_grupo=None,
                                base_backdrop=None):
    """Emite un elemento knockout constante en un buffer de grupo RGBA.

    `base_grupo` (por defecto M.grupo) contiene el estado actual del grupo;
    `base_backdrop` es el backdrop inicial (None = transparente, grupo
    aislado).  Cada pixel del rectangulo ligado al scissor se sustituye por
    `knockout_pixel(actual, backdrop, cs, alfa, cobertura)`.
    """
    if base_grupo is None:
        base_grupo = M.grupo
    if base_grupo is None:
        raise ValueError('se necesita Marco(con_grupo=True) o base_grupo')
    cs = tuple(int(c) & 255 for c in cs[:3])
    alfa = max(0, min(255, int(alfa)))
    cobertura = max(0, min(255, int(cobertura)))
    _emitir_knockout_cuerpo(b, M, x0, y0, x1, y1, cs, alfa, cobertura,
                            base_grupo, base_backdrop)


def _emitir_knockout_cuerpo(b, M, x0, y0, x1, y1, cs, alfa, cobertura,
                            base_grupo, base_backdrop):
    def cuerpo(pix, pix4):
        with M.reserva(b, 42) as w:
            tmp, idxc = w[0], w[1]
            act = w[2:6]
            bd = w[6:10]
            sob = w[10:14]
            inv = w[14]
            ca_c = w[15]
            out = w[16]
            for k in range(4):
                _leer_canal(b, M, base_grupo, pix4, k, act[k], idxc, tmp)
            for k in range(4):
                if base_backdrop is None:
                    b.clear(bd[k])
                else:
                    _leer_canal(b, M, base_backdrop, pix4, k, bd[k], idxc, tmp)
            _poner(b, inv, 255 - alfa)
            # kernel con alfa constante: mul(color, alfa) es constante y
            # mul(backdrop, 255-alfa) se calcula con _mul255 por canal.
            for k in range(3):
                _poner(b, ca_c, mul255(cs[k], alfa))
                _mul255(b, M, bd[k], inv, out)
                b.clear(sob[k])
                b.copy(ca_c, sob[k], tmp)
                b.copy(out, sob[k], tmp)
            _poner(b, ca_c, alfa)
            _mul255(b, M, bd[3], inv, out)
            b.clear(sob[3])
            b.copy(ca_c, sob[3], tmp)
            b.copy(out, sob[3], tmp)
            if cobertura == 255:
                for k in range(4):
                    _escribir_canal(b, M, base_grupo, pix4, k, sob[k],
                                    idxc, tmp)
            elif cobertura == 0:
                return
            else:
                _poner(b, ca_c, 255 - cobertura)
                _poner(b, inv, cobertura)
                for k in range(4):
                    _mul255(b, M, act[k], ca_c, out)
                    _mul255(b, M, sob[k], inv, act[k])
                    b.clear(sob[k])
                    b.copy(out, sob[k], tmp)
                    b.copy(act[k], sob[k], tmp)
                    _escribir_canal(b, M, base_grupo, pix4, k, sob[k],
                                    idxc, tmp)
    _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo)


def emitir_pintar_rect_alfa_plano(b, M, x0, y0, x1, y1, cs, base_plano,
                                  alfa_ca=255):
    """Source-over Normal con color constante y alfa por pixel de un plano 8 bits.

    El alfa efectivo es mul255(alfa_ca, plano[y*W+x]); sirve para bordes,
    SMask variable y ca por muestra.  Funciona con cualquier alfa de fondo.
    """
    cs = tuple(int(c) for c in cs[:3])
    def cuerpo(pix, pix4):
        with M.reserva(b, 20) as w:
            tmp, idxc, m, a, ca, inv, sp, d, out = w[0:9]
            co.idx_get(b, M, base_plano, pix, m)
            if alfa_ca == 255:
                _copiar(b, M, a, m, tmp)
            else:
                _poner(b, ca, alfa_ca)
                _mul255(b, M, m, ca, a)
            _poner(b, inv, 255)
            _restar(b, M, inv, a, tmp)
            for k in range(3):
                _poner(b, ca, cs[k])
                _mul255(b, M, ca, a, sp)
                _leer_canal(b, M, M.fb, pix4, k, d, idxc, tmp)
                _mul255(b, M, d, inv, out)
                _sumar(b, M, out, sp, tmp)
                _escribir_canal(b, M, M.fb, pix4, k, out, idxc, tmp)
            _leer_canal(b, M, M.fb, pix4, 3, d, idxc, tmp)
            _mul255(b, M, d, inv, out)
            _sumar(b, M, out, a, tmp)
            _escribir_canal(b, M, M.fb, pix4, 3, out, idxc, tmp)
    _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo)


def _indice_pixel4(b, M, x_cell, y_cell, pix4, tmp, cnt):
    """pix4 = 4 * (y_cell * W + x_cell) usando bucles acotados por la pagina."""
    with M.reserva(b, 1) as w:
        t = w[0]
        b.clear(pix4)
        b.clear(cnt)
        b.copy(y_cell, cnt, t)
        def fila():
            _sumar(b, M, pix4, M.c('K_FW'), t)
            b.sub(cnt, 1)
        b.while_(cnt, fila)
        b.clear(cnt)
        b.copy(x_cell, cnt, t)
        def col():
            b.add(pix4, 4)
            b.sub(cnt, 1)
        b.while_(cnt, col)
        ca_limpiar(b, M, tmp)


def ca_limpiar(b, M, cell):
    b.clear(cell)


def emitir_pintar_pixel(b, M, x_cell, y_cell, r_cell, g_cell, bl_cell,
                        alfa=255, alfa_cell=None, base=None, con_clip=True,
                        pix4_cell=None):
    """Pinta un pixel suelto sobre color_alfa.Marco (source-over Normal).

    `x_cell`/`y_cell` son celdas runtime 0..W-1 / 0..H-1; el color y el alfa
    son celdas runtime 0..255 (o `alfa` constante si `alfa_cell` es None).
    Respeta el scissor del Marco (CLIP_X0..CLIP_Y1) si `con_clip=True`.
    Es el puente para callbacks `al_pixel(b, M)` de sombreado.py: el emisor
    llama aqui por cada pixel con M.color_x/M.color_y/M.color_r/g/b.

    Optimizacion por filas (v0.17): si el llamante conoce el indice lineal
    `4*(y*W+x)` en la celda `pix4_cell` (los pintores axial/radial mantienen
    `M.color_pix` y lo avanzan +4 por pixel y un salto de fila, O(1) por
    pixel), se usa directamente y se evita el calculo O(x+y) por pixel de
    `_indice_pixel4`.  Sin `pix4_cell` se conserva el camino generico O(x+y)
    para compatibilidad; para regiones grandes conviene `pix4_cell` o los
    emisores de spans/framebuffer propio.
    """
    if base is None:
        base = M.fb
    if base is None:
        raise ValueError('se necesita Marco con fb')
    with M.reserva(b, 34) as w:
        pix4, cnt, tmp, idxc = w[0:4]
        val, d, m, inv, out = w[4:9]
        sr, sg, sb, sa = w[9:13]
        f1, f2, f3, h1, h2, h3, f4, f5, f6 = w[13:22]
        if pix4_cell is None:
            _indice_pixel4(b, M, x_cell, y_cell, pix4, tmp, cnt)
        else:
            # Alias directo a la celda del cursor de fila: las lecturas y
            # escrituras por canal conservan el indice (no se modifica aqui).
            pix4 = pix4_cell
        def cuerpo():
            if alfa_cell is None:
                a_val = max(0, min(255, int(alfa)))
                _poner(b, sa, a_val)
            else:
                _copiar(b, M, sa, alfa_cell, tmp)
            if alfa_cell is None and int(alfa) == 255:
                _poner(b, val, 255)
                for k, src in ((0, r_cell), (1, g_cell), (2, bl_cell),
                               (3, val)):
                    _copiar(b, M, out, src, tmp)
                    _escribir_canal(b, M, base, pix4, k, out, idxc, tmp)
                return
            _poner(b, inv, 255)
            _restar(b, M, inv, sa, tmp)
            for k, src in ((0, r_cell), (1, g_cell), (2, bl_cell)):
                _mul255(b, M, src, sa, sr)
                _leer_canal(b, M, base, pix4, k, d, idxc, tmp)
                _mul255(b, M, d, inv, m)
                b.clear(out)
                b.copy(m, out, tmp)
                b.copy(sr, out, tmp)
                _escribir_canal(b, M, base, pix4, k, out, idxc, tmp)
            _leer_canal(b, M, base, pix4, 3, d, idxc, tmp)
            _mul255(b, M, d, inv, m)
            b.clear(out)
            b.copy(m, out, tmp)
            b.copy(sa, out, tmp)
            _escribir_canal(b, M, base, pix4, 3, out, idxc, tmp)
        if con_clip:
            # f6 = (CLIP_X0 <= x < CLIP_X1) and (CLIP_Y0 <= y < CLIP_Y1)
            _lt(b, M, x_cell, M.c('CLIP_X1'), f1)
            _lt(b, M, x_cell, M.c('CLIP_X0'), f2)
            _no1(b, M, f2, f3, tmp)
            _y_logico(b, M, f1, f3, f4, tmp, inv)
            _lt(b, M, y_cell, M.c('CLIP_Y1'), h1)
            _lt(b, M, y_cell, M.c('CLIP_Y0'), h2)
            _no1(b, M, h2, h3, tmp)
            _y_logico(b, M, h1, h3, f5, tmp, inv)
            _y_logico(b, M, f4, f5, f6, tmp, inv)
            b.if_(f6, cuerpo)
        else:
            cuerpo()


def emitir_pintar_pixel_recto(b, M, x_cell, y_cell, r_cell, g_cell, bl_cell,
                              base=None, con_clip=True):
    """Escribe RGB opaco (A=255) en un pixel; atajo de emitir_pintar_pixel."""
    emitir_pintar_pixel(b, M, x_cell, y_cell, r_cell, g_cell, bl_cell,
                        alfa=255, alfa_cell=None, base=base, con_clip=con_clip)


def emitir_gris_a_rgb(b, M, g_cell, r_cell, g_out, b_out):
    """Convierte DeviceGray en celda a DeviceRGB en tres celdas 0..255."""
    with M.reserva(b, 1) as w:
        tmp = w[0]
        _copiar(b, M, r_cell, g_cell, tmp)
        _copiar(b, M, g_out, g_cell, tmp)
        _copiar(b, M, b_out, g_cell, tmp)


def emitir_rgb_a_premul(b, M, r_cell, g_cell, bl_cell, a_cell,
                        rp_cell, gp_cell, bp_cell):
    """Multiplica RGB recto por alfa con mul255 en tres celdas premultiplicadas."""
    _mul255(b, M, r_cell, a_cell, rp_cell)
    _mul255(b, M, g_cell, a_cell, gp_cell)
    _mul255(b, M, bl_cell, a_cell, bp_cell)


def emitir_cmyk_a_rgb(b, M, c_cell, m_cell, y_cell, k_cell,
                      r_cell, g_cell, bl_cell):
    """DeviceCMYK 0..255 a DeviceRGB con R = 255 - min(255, C + K)."""
    with M.reserva(b, 8) as w:
        tmp, sum1, sat, flag, menos = w[0:5]
        for inc, col, out in ((c_cell, k_cell, r_cell),
                              (m_cell, k_cell, g_cell),
                              (y_cell, k_cell, bl_cell)):
            _copiar(b, M, sum1, inc, tmp)
            _sumar(b, M, sum1, col, tmp)
            _poner(b, sat, 255)
            _lt(b, M, sum1, M.c('K_255'), flag)
            def menor():
                _copiar(b, M, sat, sum1, tmp)
            b.if_(flag, menor)
            _poner(b, out, 255)
            _restar(b, M, out, sat, tmp)


def emitir_indexado_a_rgb(b, M, idx_cell, hival_cell, r_cell, g_cell, bl_cell):
    """Indexed: busca la paleta RGB en M.paleta con clamp a [0, hival]."""
    if M.paleta is None:
        raise ValueError('se necesita Marco(con_paleta=True)')
    with M.reserva(b, 10) as w:
        tmp, idx, off, idxc, val, menos, flag = w[0:7]
        _copiar(b, M, idx, idx_cell, tmp)
        _lt(b, M, hival_cell, idx, flag)
        def recorta():
            _copiar(b, M, idx, hival_cell, tmp)
        b.if_(flag, recorta)
        b.clear(off)
        for _ in range(4):
            _sumar(b, M, off, idx, tmp)
        for k, out in enumerate((r_cell, g_cell, bl_cell)):
            _copiar(b, M, idxc, off, tmp)
            if k:
                b.add(idxc, k)
            co.idx_get(b, M, M.paleta, idxc, out)


def emitir_tinta_a_rgb(b, M, tinta_cell, r_cell, g_cell, bl_cell,
                       base_lut=None):
    """Separation/DeviceN de una tinta: tinta 0..255 -> RGB por LUT de 256."""
    if base_lut is None:
        base_lut = M.lut
    if base_lut is None:
        raise ValueError('se necesita Marco(con_lut=True)')
    with M.reserva(b, 4) as w:
        off, idxc, tmp = w[0], w[1], w[2]
        b.clear(off)
        for _ in range(4):
            _sumar(b, M, off, tinta_cell, tmp)
        for k, out in enumerate((r_cell, g_cell, bl_cell)):
            b.clear(idxc)
            b.copy(off, idxc, tmp)
            if k:
                b.add(idxc, k)
            co.idx_get(b, M, base_lut, idxc, out)


class LUTMultidimensional:
    """Tabla RGB muestreada en rejilla regular de 1..8 componentes.

    Cada dimension tiene un numero de niveles potencia de dos (2, 4, 8 o 16);
    los datos son `prod(niveles) * 3` bytes RGB (R,G,B por muestra) en orden
    plano con la dimension 0 como la de paso 1 (`indice = sum q_i * stride_i`,
    `stride_0 = 1`, `stride_i = prod_{j<i} niveles[j]`).

    La cuantizacion de una componente es la misma en Python y en el emisor
    BF: `q = min(niveles-1, byte * niveles // 256)`.  El valor de rejilla
    asociado a `q` es `q / (niveles - 1)` (se muestrea con `resolver` en ese
    punto).  Por tanto `resolver_bytes` coincide bit a bit con el emisor BF
    `emitir_lut_multidimensional`, y sirve de referencia de la tabla.
    """

    def __init__(self, niveles, datos, canales=3):
        if isinstance(niveles, int):
            if not isinstance(datos, (bytes, bytearray)):
                raise ValueError('datos de LUT deben ser bytes')
            raise ValueError('niveles debe ser una secuencia')
        self.niveles = tuple(int(n) for n in niveles)
        if not self.niveles or len(self.niveles) > 8:
            raise ValueError('LUT multidimensional con dimensiones invalidas')
        for n in self.niveles:
            if n not in (2, 4, 8, 16):
                raise ValueError('niveles de LUT deben ser 2, 4, 8 o 16: %r'
                                 % (self.niveles,))
        self.ncomp = len(self.niveles)
        self.canales = int(canales)
        if self.canales != 3:
            raise ValueError('por ahora LUTMultidimensional es RGB (3 canales)')
        prod = 1
        for n in self.niveles:
            prod *= n
        self.total = prod
        if not isinstance(datos, (bytes, bytearray)):
            datos = bytes(int(v) & 0xFF for v in datos)
        self.datos = bytes(datos)
        if len(self.datos) != prod * self.canales:
            raise ValueError('LUT multidimensional: se esperaban %d bytes y '
                             'llegaron %d' % (prod * self.canales,
                                             len(self.datos)))
        strides = []
        ac = 1
        for n in self.niveles:
            strides.append(ac)
            ac *= n
        self.strides = tuple(strides)
        self.divisores = tuple(256 // n for n in self.niveles)

    @property
    def celdas(self):
        return len(self.datos)

    def cuantizar(self, componentes):
        """Componentes 0..255 -> indices de rejilla q (misma regla que BF)."""
        sal = []
        for i in range(self.ncomp):
            b = componentes[i] if i < len(componentes) else 0
            sal.append(self._q(i, b))
        return sal

    def _q(self, dim, byte):
        b = int(round(float(byte)))
        if b < 0:
            b = 0
        elif b > 255:
            b = 255
        n = self.niveles[dim]
        q = (b * n) >> 8
        return n - 1 if q >= n else q

    def resolver_bytes(self, componentes):
        comps = list(componentes)
        off = 0
        for i, n in enumerate(self.niveles):
            b = comps[i] if i < len(comps) else 0
            off += self._q(i, b) * self.strides[i]
        p = off * 3
        return (self.datos[p], self.datos[p + 1], self.datos[p + 2])

    def resolver(self, componentes):
        """Componentes PDF 0..1 -> RGB de la tabla cuantizada (referencia BF)."""
        comps = []
        for i in range(self.ncomp):
            v = componentes[i] if i < len(componentes) else 0.0
            try:
                f = float(v)
            except (TypeError, ValueError):
                f = 0.0
            comps.append(pdf_a_byte(f))
        return self.resolver_bytes(comps)

    def indice_tabla(self, qs):
        off = 0
        for i, q in enumerate(qs[:self.ncomp]):
            q = max(0, min(self.niveles[i] - 1, int(q)))
            off += q * self.strides[i]
        return off

    def muestra(self, indice):
        p = int(indice) * 3
        return (self.datos[p], self.datos[p + 1], self.datos[p + 2])


def lut_multidimensional_desde(funcion, niveles, celdas=None):
    """Muestrea `funcion(componentes_bytes) -> (r,g,b)` en la rejilla.

    `funcion` recibe componentes cuantizadas 0..255 (las mismas que el emisor
    BF leera de las celdas de color) o, si `recibe_float=True` no se usa aqui.
    Los puntos de rejilla se evalúan con `q / (niveles-1)` convertido a bytes
    equivalentes: se llama a `funcion` con las componentes ya en 0..255.
    """
    if isinstance(niveles, int):
        niveles = [niveles]
    niveles = [int(n) for n in niveles]
    datos = bytearray()
    total = 1
    for n in niveles:
        total *= n
    for idx in range(total):
        rem = idx
        comps = []
        for n in niveles:
            q = rem % n
            rem //= n
            comps.append(q)
        # el llamador recibe indices de rejilla; se usan como byte 0..255
        # equivalente al valor de rejilla q/(n-1) redondeado a 8 bits.
        vals = []
        for q, n in zip(comps, niveles):
            vals.append(int(round(255.0 * q / float(n - 1))) if n > 1 else 0)
        rgb = funcion(vals)
        datos.extend((int(rgb[0]) & 0xFF, int(rgb[1]) & 0xFF,
                      int(rgb[2]) & 0xFF))
    return LUTMultidimensional(niveles, bytes(datos))


def _cociente_const(b, M, src, out, divisor):
    """out = floor(src / divisor) para divisor constante (unario acotado)."""
    with M.reserva(b, 4) as w:
        val, divc, tmp = w[0], w[1], w[2]
        _copiar(b, M, val, src, tmp)
        _poner(b, divc, int(divisor))
        _dividir_redondeado(b, M, val, divc, out)


def cargar_lut_md(b, M, lut, base=None):
    """Carga `LUTMultidimensional.datos` (3 celdas por muestra) en `base`."""
    if base is None:
        base = getattr(M, 'lut_md', None)
    if base is None:
        raise ValueError('se necesita Marco(lut_md_celdas=N) para la LUT '
                         'multidimensional')
    datos = lut.datos if isinstance(lut, LUTMultidimensional) else bytes(lut)
    celdas = getattr(M, 'lut_md_celdas', 0)
    if base == getattr(M, 'lut_md', None) and celdas and len(datos) > celdas:
        raise ValueError('la LUT multidimensional no cabe en Marco.lut_md')
    _cargar_secuencia(b, base, datos)


def emitir_lut_multidimensional(b, M, comps, lut, r_cell, g_cell, b_cell,
                                base=None):
    """Emite la busqueda RL de una `LUTMultidimensional` (coincide con Python).

    `comps` es la lista de celdas de componentes (0..255, ya convertidas con
    `comp_a_byte`).  Emite division por constantes potencia de dos, calculo
    del indice plano `sum q_i*stride_i` y tres `idx_get` sobre `base`
    (por defecto `M.lut_md`).  Deja las salidas en r_cell/g_cell/b_cell.
    """
    if base is None:
        base = getattr(M, 'lut_md', None)
    if base is None:
        raise ValueError('se necesita Marco(lut_md_celdas=N) para la LUT '
                         'multidimensional')
    if len(comps) < lut.ncomp:
        raise ValueError('faltan componentes para la LUT multidimensional')
    with M.reserva(b, 12) as w:
        off, q, prod, cnt, tmp, off3, idx, tmp2 = w[0:8]
        b.clear(off)
        for i in range(lut.ncomp):
            _cociente_const(b, M, comps[i], q, lut.divisores[i])
            stride = lut.strides[i]
            if stride == 1:
                b.clear(prod)
                b.copy(q, prod, tmp2)
            else:
                b.clear(prod)
                b.clear(cnt)
                b.copy(q, cnt, tmp2)
                def multiplica(prod=prod, cnt=cnt, stride=int(stride)):
                    resto = stride
                    while resto > 2000:
                        b.add(prod, 2000)
                        resto -= 2000
                    if resto:
                        b.add(prod, resto)
                    b.sub(cnt, 1)
                b.while_(cnt, multiplica)
            _sumar(b, M, off, prod, tmp2)
        # off3 = 3 * off
        b.clear(off3)
        for _ in range(3):
            _sumar(b, M, off3, off, tmp2)
        for k, out in enumerate((r_cell, g_cell, b_cell)):
            b.clear(idx)
            b.copy(off3, idx, tmp2)
            if k:
                b.add(idx, k)
            co.idx_get(b, M, base, idx, out)


def emitir_lut_multidimensional_1d(b, M, comp_cell, lut, r_cell, g_cell,
                                   b_cell, base=None):
    """Atajo 1D: la componente ya es indice 0..255 (niveles 256 en Python)."""
    if base is None:
        base = getattr(M, 'lut_md', None)
    if base is None:
        raise ValueError('se necesita Marco(lut_md_celdas=N)')
    with M.reserva(b, 4) as w:
        off3, idx, tmp, dummy = w[0:4]
        b.clear(off3)
        for _ in range(3):
            _sumar(b, M, off3, comp_cell, tmp)
        for k, out in enumerate((r_cell, g_cell, b_cell)):
            b.clear(idx)
            b.copy(off3, idx, tmp)
            if k:
                b.add(idx, k)
            co.idx_get(b, M, base, idx, out)


def cargar_paleta(b, M, paleta, base=None):
    """Carga hasta 256 entradas RGB en una paleta de 4 celdas por indice."""
    if base is None:
        base = M.paleta
    if base is None:
        raise ValueError('se necesita Marco(con_paleta=True)')
    valores = []
    for color in paleta[:256]:
        valores.extend((int(color[0]) & 0xFF, int(color[1]) & 0xFF,
                        int(color[2]) & 0xFF, 0))
    _cargar_secuencia(b, base, valores)


def cargar_lut_tinta(b, M, lut, base=None):
    """Carga una LUT de tinta de 256 entradas RGB (4 celdas por entrada)."""
    if base is None:
        base = M.lut
    if base is None:
        raise ValueError('se necesita Marco(con_lut=True)')
    valores = []
    for color in lut[:256]:
        valores.extend((int(color[0]) & 0xFF, int(color[1]) & 0xFF,
                        int(color[2]) & 0xFF, 0))
    _cargar_secuencia(b, base, valores)


def cargar_pixels(b, M, base, pixels):
    """Escribe una lista de pixeles RGBA premultiplicado de 4 celdas cada uno."""
    valores = []
    for px in pixels:
        valores.extend(int(px[k]) & 0xFF for k in range(4))
    _cargar_secuencia(b, base, valores)


def cargar_buffer_recto(b, M, base, pixels):
    """Escribe pixeles RGB rectos + alfa como RGBA premultiplicado."""
    prem = [premultiplicar(px[:3], px[3]) for px in pixels]
    cargar_pixels(b, M, base, prem)




def emitir_intersecar_cobertura_planos(b, M, base_a, base_b, base_out=None,
                                       n=None):
    """out[i] = mul255(a[i], b[i]) sobre planos de cobertura (N = W*H)."""
    if base_out is None:
        base_out = base_a
    if n is None:
        n = M.W * M.H
    with M.reserva(b, 12) as w:
        i, tmp, idxa, idxb, vala, valb, out, cnt, idxo = w[0:9]
        if base_out != base_a:
            b.clear(i)
            _poner(b, cnt, n)
            def copia():
                co.idx_get(b, M, base_a, i, vala)
                co.idx_set(b, M, base_out, i, vala)
                b.add(i, 1)
                b.sub(cnt, 1)
            b.while_(cnt, copia)
            base_a = base_out
        # en el plano a: leer a, leer b, mul255, escribir a
        b.clear(i)
        _poner(b, cnt, n)
        def paso():
            co.idx_get(b, M, base_a, i, vala)
            co.idx_get(b, M, base_b, i, valb)
            _mul255(b, M, vala, valb, out)
            co.idx_set(b, M, base_out, i, out)
            b.add(i, 1)
            b.sub(cnt, 1)
        b.while_(cnt, paso)


def emitir_aplicar_mascara_grupo(b, M, base_grupo, base_plano,
                                 base_dest=None, x0=0, y0=0, x1=None, y1=None):
    """Modula un grupo premultiplicado por un plano 0..255 (muestra a muestra).

    Escribe en `base_dest` (por defecto `base_grupo`, in situ): cada canal
    (R',G',B',A) se multiplica por plano[y*W+x] con mul255.  Es la operacion
    de clip exacto por mascara de cobertura sobre un grupo ya pintado.
    """
    if x1 is None:
        x1 = M.W
    if y1 is None:
        y1 = M.H
    if base_dest is None:
        base_dest = base_grupo
    def cuerpo(pix, pix4):
        with M.reserva(b, 12) as w:
            tmp, idxc, f, val, out = w[0:5]
            co.idx_get(b, M, base_plano, pix, f)
            for k in range(4):
                _leer_canal(b, M, base_grupo, pix4, k, val, idxc, tmp)
                _mul255(b, M, val, f, out)
                _escribir_canal(b, M, base_dest, pix4, k, out, idxc, tmp)
    _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo, con_scissor=False)


def hornear_smask_subarea(grupo, W, H, s='Luminosity', bc=(0, 0, 0),
                          tr=None, cs=None, x0=0, y0=0, x1=None, y1=None):
    """Hornea un SMask sobre una subarea; fuera de ella el plano vale 0."""
    if x1 is None:
        x1 = W
    if y1 is None:
        y1 = H
    s = str(s or 'Luminosity').lstrip('/')
    valores = hornear_smask_alpha(grupo, tr=tr) if s in ('Alpha', 'A') else \
        hornear_smask_luminosidad(grupo, bc=bc, tr=tr, cs=cs)
    plano = [0] * (W * H)
    for y in range(max(0, int(y0)), min(H, int(y1))):
        for x in range(max(0, int(x0)), min(W, int(x1))):
            plano[y * W + x] = valores[y * W + x]
    return plano


def emitir_volcar_buffer(b, M, base):
    """Emite los bytes de un buffer de 4 celdas por pixel por stdout."""
    for i in range(4 * M.W * M.H):
        b.out_cell(base + i)


def emitir_intersecar_scissor(b, M, x0, y0, x1, y1):
    """Interseccion in situ del scissor con [x0,x1)x[y0,y1)."""
    x0 = max(0, min(M.W, int(x0)))
    y0 = max(0, min(M.H, int(y0)))
    x1 = max(0, min(M.W, int(x1)))
    y1 = max(0, min(M.H, int(y1)))
    with M.reserva(b, 12) as w:
        tmp, flag, c0, c1, v0, v1, noflag, tmp2 = w[0:8]
        _poner(b, c0, int(x0))
        _poner(b, c1, int(x1))
        _max(b, M, M.c('CLIP_X0'), c0, v0, tmp, flag)
        _copiar(b, M, M.c('CLIP_X0'), v0, tmp)
        _min(b, M, M.c('CLIP_X1'), c1, v1, tmp, flag)
        _copiar(b, M, M.c('CLIP_X1'), v1, tmp)
        _lt(b, M, M.c('CLIP_X0'), M.c('CLIP_X1'), flag)
        _no1(b, M, flag, noflag, tmp2)
        def vacia_x():
            _poner(b, M.c('CLIP_X0'), 0)
            _poner(b, M.c('CLIP_X1'), 0)
        b.if_(noflag, vacia_x)
        _poner(b, c0, int(y0))
        _poner(b, c1, int(y1))
        _max(b, M, M.c('CLIP_Y0'), c0, v0, tmp, flag)
        _copiar(b, M, M.c('CLIP_Y0'), v0, tmp)
        _min(b, M, M.c('CLIP_Y1'), c1, v1, tmp, flag)
        _copiar(b, M, M.c('CLIP_Y1'), v1, tmp)
        _lt(b, M, M.c('CLIP_Y0'), M.c('CLIP_Y1'), flag)
        _no1(b, M, flag, noflag, tmp2)
        def vacia_y():
            _poner(b, M.c('CLIP_Y0'), 0)
            _poner(b, M.c('CLIP_Y1'), 0)
        b.if_(noflag, vacia_y)


def _bucle_filas(b, M, cuerpo):
    with M.reserva(b, 2) as w:
        cnt, y = w[0], w[1]
        b.clear(y)
        _poner(b, cnt, M.H)
        def paso():
            cuerpo(y)
            b.add(y, 1)
            b.sub(cnt, 1)
        b.while_(cnt, paso)


def cargar_clip_convexo(b, M, intervalos, base_l=None, base_r=None):
    """Carga una envolvente convexa [L,R) por fila (datos de prueba/arranque)."""
    if base_l is None:
        base_l = M.clipL
    if base_r is None:
        base_r = M.clipR
    if base_l is None or base_r is None:
        raise ValueError('se necesita Marco(con_clip=True)')
    assert len(intervalos) == M.H
    ls = []
    rs = []
    for l, r in intervalos:
        l = max(0, min(M.W, int(l)))
        r = max(0, min(M.W, int(r)))
        if l >= r:
            l = 0
            r = 0
        ls.append(int(l))
        rs.append(int(r))
    _cargar_secuencia(b, base_l, ls)
    _cargar_secuencia(b, base_r, rs)


def emitir_intersecar_clip_convexo(b, M, lnew=None, rnew=None,
                                   lcur=None, rcur=None):
    """clipL/R = max(L) / min(R) por fila; si L>=R la fila queda vacia 0,0."""
    if lcur is None:
        lcur = M.clipL
    if rcur is None:
        rcur = M.clipR
    if lnew is None:
        lnew = M.clipLn
    if rnew is None:
        rnew = M.clipRn
    if None in (lcur, rcur, lnew, rnew):
        raise ValueError('se necesita Marco(con_clip=True)')
    with M.reserva(b, 10) as w:
        oldL, oldR, newL, newR, nL, nR = w[0:6]
        tmp, flag, noflag, tmp2 = w[6:10]
        def fila(y):
            co.idx_get(b, M, lcur, y, oldL)
            co.idx_get(b, M, rcur, y, oldR)
            co.idx_get(b, M, lnew, y, newL)
            co.idx_get(b, M, rnew, y, newR)
            _max(b, M, oldL, newL, nL, tmp, flag)
            _min(b, M, oldR, newR, nR, tmp, flag)
            _lt(b, M, nL, nR, flag)
            _no1(b, M, flag, noflag, tmp2)
            def vacia():
                b.clear(nL)
                b.clear(nR)
            b.if_(noflag, vacia)
            co.idx_set(b, M, lcur, y, nL)
            co.idx_set(b, M, rcur, y, nR)
        _bucle_filas(b, M, fila)


def _pintar_intervalo_fila(b, M, base, y, x0, x1, cs, alfa):
    with M.reserva(b, 12) as w:
        ok, tmp, cnt, row4, col4, pix4, xcnt = w[0:7]
        _lt(b, M, x0, x1, ok)
        def bucle():
            b.clear(row4)
            _copiar(b, M, cnt, y, tmp)
            def paso_y():
                _sumar(b, M, row4, M.c('K_FW'), tmp)
                b.sub(cnt, 1)
            b.while_(cnt, paso_y)
            b.clear(col4)
            _copiar(b, M, cnt, x0, tmp)
            def paso_x():
                b.add(col4, 4)
                b.sub(cnt, 1)
            b.while_(cnt, paso_x)
            _copiar(b, M, pix4, row4, tmp)
            _sumar(b, M, pix4, col4, tmp)
            _copiar(b, M, xcnt, x1, tmp)
            _restar(b, M, xcnt, x0, tmp)
            def pixel():
                _cuerpo_normal_const(b, M, base, pix4, cs, alfa)
                b.add(pix4, 4)
                b.sub(xcnt, 1)
            b.while_(xcnt, pixel)
        b.if_(ok, bucle)


def emitir_rellenar_clip_convexo(b, M, cs, alfa=255, base=None):
    """Pinta el clip convexo [L[y],R[y]) intersectado con el scissor."""
    if M.clipL is None:
        raise ValueError('se necesita Marco(con_clip=True)')
    if base is None:
        base = M.fb
    with M.reserva(b, 8) as w:
        ok1, menor, no_y0, ok, tmp, neg = w[0:6]
        def fila(y):
            _lt(b, M, y, M.c('CLIP_Y1'), ok1)
            _lt(b, M, y, M.c('CLIP_Y0'), menor)
            _no1(b, M, menor, no_y0, tmp)
            _y_logico(b, M, ok1, no_y0, ok, tmp, neg)
            def dentro():
                _cuerpo_fila_clip(b, M, y, base, cs, alfa)
            b.if_(ok, dentro)
        _bucle_filas(b, M, fila)


def _cuerpo_fila_clip(b, M, y, base, cs, alfa):
    with M.reserva(b, 8) as w:
        L, R, tmp, flag, x0, x1 = w[0:6]
        co.idx_get(b, M, M.clipL, y, L)
        co.idx_get(b, M, M.clipR, y, R)
        _max(b, M, L, M.c('CLIP_X0'), x0, tmp, flag)
        _min(b, M, R, M.c('CLIP_X1'), x1, tmp, flag)
        _pintar_intervalo_fila(b, M, base, y, x0, x1, cs, alfa)


def emitir_encoger_clip_diferido(b, M, cs, lnew=None, rnew=None,
                                 lcur=None, rcur=None, base=None):
    """Pinta las franjas que salen del clip con color opaco y actualiza L/R.

    Regla generica de pintado diferido: si un relleno opaco Normal cubre todo
    el clip, se guarda como color pendiente; al encoger el clip se pintan solo
    las franjas removidas con ese color (escritura directa, sin leer fondo) y
    cada pixel del clip inicial se escribe como mucho una vez en toda la
    secuencia de encogimientos.  Tras llamar a esta funcion, el llamante puede
    sustituir el color pendiente por el del nuevo relleno; al final debe llamar
    a `emitir_volcar_clip_pendiente` con el ultimo color.  Se supone que la
    envolvente ya esta dentro de la pagina y del scissor.
    """
    if lcur is None:
        lcur = M.clipL
    if rcur is None:
        rcur = M.clipR
    if lnew is None:
        lnew = M.clipLn
    if rnew is None:
        rnew = M.clipRn
    if None in (lcur, rcur, lnew, rnew):
        raise ValueError('se necesita Marco(con_clip=True)')
    if base is None:
        base = M.fb
    with M.reserva(b, 12) as w:
        oldL, oldR, newL, newR, nL, nR = w[0:6]
        tmp, flag, noflag, tmp2 = w[6:10]
        def fila(y):
            co.idx_get(b, M, lcur, y, oldL)
            co.idx_get(b, M, rcur, y, oldR)
            co.idx_get(b, M, lnew, y, newL)
            co.idx_get(b, M, rnew, y, newR)
            _max(b, M, oldL, newL, nL, tmp, flag)
            _min(b, M, oldR, newR, nR, tmp, flag)
            _lt(b, M, nL, nR, flag)
            _no1(b, M, flag, noflag, tmp2)
            def conserva():
                _pintar_intervalo_fila(b, M, base, y, oldL, nL, cs, 255)
                _pintar_intervalo_fila(b, M, base, y, nR, oldR, cs, 255)
                co.idx_set(b, M, lcur, y, nL)
                co.idx_set(b, M, rcur, y, nR)
            def vacia():
                _pintar_intervalo_fila(b, M, base, y, oldL, oldR, cs, 255)
                b.clear(nL)
                b.clear(nR)
                co.idx_set(b, M, lcur, y, nL)
                co.idx_set(b, M, rcur, y, nR)
            b.if_(flag, conserva)
            b.if_(noflag, vacia)
        _bucle_filas(b, M, fila)


def emitir_volcar_clip_pendiente(b, M, cs, lcur=None, rcur=None, base=None):
    """Vuelca el color pendiente en todo el clip actual (fin o Q)."""
    if lcur is None:
        lcur = M.clipL
    if rcur is None:
        rcur = M.clipR
    if lcur is None or rcur is None:
        raise ValueError('se necesita Marco(con_clip=True)')
    if base is None:
        base = M.fb
    with M.reserva(b, 4) as w:
        L, R, tmp = w[0], w[1], w[2]
        def fila(y):
            co.idx_get(b, M, lcur, y, L)
            co.idx_get(b, M, rcur, y, R)
            _pintar_intervalo_fila(b, M, base, y, L, R, cs, 255)
        _bucle_filas(b, M, fila)


def emitir_hornear_smask_alpha(b, M, base_grupo, base_plano,
                               x0=0, y0=0, x1=None, y1=None, tr=None):
    """Hornea /S /Alpha: plano[y*W+x] = TR[A del grupo] en el rectangulo."""
    if x1 is None:
        x1 = M.W
    if y1 is None:
        y1 = M.H
    if tr is not None:
        tr = tabla_tr(tr)
        cargar_tabla_generica(b, M, tr)
    def cuerpo(pix, pix4):
        with M.reserva(b, 8) as w:
            tmp, idxc, val, out = w[0:4]
            _leer_canal(b, M, base_grupo, pix4, 3, val, idxc, tmp)
            if tr is not None:
                co.idx_get(b, M, M.tabla, val, out)
            else:
                _copiar(b, M, out, val, tmp)
            co.idx_set(b, M, base_plano, pix, out)
    _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo, con_scissor=False)


def emitir_hornear_smask_luminosidad(b, M, base_grupo, base_plano,
                                     bc=(255, 255, 255),
                                     x0=0, y0=0, x1=None, y1=None, tr=None):
    """Hornea /S /Luminosity: compone el grupo sobre /BC opaco y calcula Lum."""
    if x1 is None:
        x1 = M.W
    if y1 is None:
        y1 = M.H
    if tr is not None:
        tr = tabla_tr(tr)
        cargar_tabla_generica(b, M, tr)
    bc = tuple(int(c) & 0xFF for c in bc[:3])
    def cuerpo(pix, pix4):
        with M.reserva(b, 34) as w:
            tmp, idxc = w[0], w[1]
            sr, sg, sb, sa = w[2], w[3], w[4], w[5]
            inv, add, cr, cg, cb = w[6], w[7], w[8], w[9], w[10]
            acc, wR, wG, wB, out, bcc = w[11], w[12], w[13], w[14], w[15], w[16]
            _leer_canal(b, M, base_grupo, pix4, 0, sr, idxc, tmp)
            _leer_canal(b, M, base_grupo, pix4, 1, sg, idxc, tmp)
            _leer_canal(b, M, base_grupo, pix4, 2, sb, idxc, tmp)
            _leer_canal(b, M, base_grupo, pix4, 3, sa, idxc, tmp)
            _poner(b, inv, 255)
            _restar(b, M, inv, sa, tmp)
            for canal, src, dst in ((0, sr, cr), (1, sg, cg), (2, sb, cb)):
                _copiar(b, M, dst, src, tmp)
                if bc[canal]:
                    _poner(b, bcc, bc[canal])
                    _mul255(b, M, inv, bcc, add)
                    _sumar(b, M, dst, add, tmp)
            _multiplicar_const(b, M, cr, 77, wR, tmp)
            _multiplicar_const(b, M, cg, 151, wG, tmp)
            _multiplicar_const(b, M, cb, 28, wB, tmp)
            _copiar(b, M, acc, wR, tmp)
            _sumar(b, M, acc, wG, tmp)
            _sumar(b, M, acc, wB, tmp)
            b.add(acc, 128)
            _dividir_redondeado(b, M, acc, M.c('K_256'), out)
            if tr is not None:
                _copiar(b, M, acc, out, tmp)
                co.idx_get(b, M, M.tabla, acc, out)
            co.idx_set(b, M, base_plano, pix, out)
    _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo, con_scissor=False)


def _sep_runtime_celda(b, M, modo, cb, cs, out):
    """B(cb, cs) separable en celdas 0..255 (modo constante de compilacion)."""
    with M.reserva(b, 26) as w:
        tmp, t1, t2, num, den, mn, mx, fl, nofl = w[0:9]
        dbl = w[15]

        def _doble(x):
            b.clear(dbl)
            b.copy(x, dbl, tmp)
            b.copy(dbl, x, tmp)

        if modo == 'Normal':
            _copiar(b, M, out, cs, tmp)
            return
        if modo == 'Multiply':
            _mul255(b, M, cb, cs, out)
            return
        if modo == 'Screen':
            _mul255(b, M, cb, cs, t1)
            _copiar(b, M, out, cb, tmp)
            _sumar(b, M, out, cs, tmp)
            _restar(b, M, out, t1, tmp)
            return
        if modo == 'Darken':
            _min(b, M, cb, cs, out, tmp, fl)
            return
        if modo == 'Lighten':
            _max(b, M, cb, cs, out, tmp, fl)
            return
        if modo == 'Difference':
            _lt(b, M, cb, cs, fl)
            def c_menor():
                _copiar(b, M, out, cs, tmp)
                _restar(b, M, out, cb, tmp)
            def c_mayor():
                _copiar(b, M, out, cb, tmp)
                _restar(b, M, out, cs, tmp)
            b.if_(fl, c_menor)
            _lt(b, M, cb, cs, fl)
            _no1(b, M, fl, nofl, tmp)
            b.if_(nofl, c_mayor)
            return
        if modo == 'Exclusion':
            _mul255(b, M, cb, cs, t1)
            _copiar(b, M, out, cb, tmp)
            _sumar(b, M, out, cs, tmp)
            _doble(t1)
            _lt(b, M, out, t1, fl)   # out < 2*prod -> 0
            def resta():
                _restar(b, M, out, t1, tmp)
            def cero():
                b.clear(out)
            b.if_(fl, cero)
            _lt(b, M, out, t1, fl)
            _no1(b, M, fl, nofl, tmp)
            b.if_(nofl, resta)
            _lt(b, M, M.c('K_255'), out, fl)
            b.if_(fl, lambda: _poner(b, out, 255))
            return
        if modo == 'Overlay':
            # cb <= 127 ? 2*cb*cs/255 : 255 - 2*(255-cb)*(255-cs)/255
            _poner(b, t2, 127)
            _lt(b, M, t2, cb, fl)   # fl = 127 < cb => high
            def low():
                _mul_llano(b, M, cb, cs, num)
                _doble(num)
                _div_redondeado_var(b, M, num, M.c('K_255'), out)
            def high():
                _copiar(b, M, num, M.c('K_255'), tmp)
                _restar(b, M, num, cb, tmp)
                _copiar(b, M, den, M.c('K_255'), tmp)
                _restar(b, M, den, cs, tmp)
                _mul_llano(b, M, num, den, t1)
                _doble(t1)
                _div_redondeado_var(b, M, t1, M.c('K_255'), t2)
                b.clear(out)
                b.add(out, 255)
                _restar(b, M, out, t2, tmp)
            b.if_(fl, high)
            _poner(b, t2, 127)
            _lt(b, M, t2, cb, fl)
            _no1(b, M, fl, nofl, tmp)
            b.if_(nofl, low)
            return
        if modo in ('HardLight',):
            # cs <= 127 -> 2*cb*cs/255 else 255 - 2*(255-cb)*(255-cs)/255
            _poner(b, t2, 127)
            _lt(b, M, t2, cs, fl)
            def low():
                _mul_llano(b, M, cb, cs, num)
                _doble(num)
                _div_redondeado_var(b, M, num, M.c('K_255'), out)
            def high():
                _copiar(b, M, num, M.c('K_255'), tmp)
                _restar(b, M, num, cb, tmp)
                _copiar(b, M, den, M.c('K_255'), tmp)
                _restar(b, M, den, cs, tmp)
                _mul_llano(b, M, num, den, t1)
                _doble(t1)
                _div_redondeado_var(b, M, t1, M.c('K_255'), t2)
                b.clear(out)
                b.add(out, 255)
                _restar(b, M, out, t2, tmp)
            b.if_(fl, high)
            _poner(b, t2, 127)
            _lt(b, M, t2, cs, fl)
            _no1(b, M, fl, nofl, tmp)
            b.if_(nofl, low)
            return
        if modo == 'ColorDodge':
            # if cb==0 ->0; if cs>=255 ->255; else min(255, round(cb*255/(255-cs)))
            _lt(b, M, cb, M.c('K_1'), fl)
            b.if_(fl, lambda: b.clear(out))
            _poner(b, t2, 255)
            _lt(b, M, cs, t2, fl)   # cs < 255
            def normal():
                _copiar(b, M, den, t2, tmp)
                _restar(b, M, den, cs, tmp)
                _mul_llano(b, M, cb, t2, num)
                _div_redondeado_var(b, M, num, den, out)
                # clamp 255
                _lt(b, M, t2, out, fl)
                b.if_(fl, lambda: _poner(b, out, 255))
            def sat():
                _poner(b, out, 255)
            b.if_(fl, normal)
            _lt(b, M, cs, t2, fl)
            _no1(b, M, fl, nofl, tmp)
            b.if_(nofl, sat)
            return
        if modo == 'ColorBurn':
            _poner(b, t2, 255)
            _lt(b, M, cb, t2, fl)  # cb<255
            def normal():
                # cs==0 ->0 else 255 - min(255, round((255-cb)*255/cs))
                _lt(b, M, cs, M.c('K_1'), fl)
                def cs_cero():
                    b.clear(out)
                def cs_pos():
                    _copiar(b, M, num, t2, tmp)
                    _restar(b, M, num, cb, tmp)
                    _mul_llano(b, M, num, t2, t1)
                    _div_redondeado_var(b, M, t1, cs, den)
                    _lt(b, M, t2, den, fl)
                    b.if_(fl, lambda: _poner(b, den, 255))
                    b.clear(out)
                    b.add(out, 255)
                    _restar(b, M, out, den, tmp)
                b.if_(fl, cs_cero)
                _lt(b, M, cs, M.c('K_1'), fl)
                _no1(b, M, fl, nofl, tmp)
                b.if_(nofl, cs_pos)
            def cb_max():
                _poner(b, out, 255)
            b.if_(fl, normal)
            _poner(b, t2, 255)
            _lt(b, M, cb, t2, fl)
            _no1(b, M, fl, nofl, tmp)
            b.if_(nofl, cb_max)
            return
        if modo == 'SoftLight':
            # Formula PDF/W3C en enteros:
            #  cs <= 127: cb - (255-2cs)*cb*(255-cb)/255^2
            #  cs >  127: cb + (2cs-255)*(d-cb)/255, d=sqrt(cb/255)*255
            #                 (cb <= 63: d = ((16cb/255-12)cb/255+4)cb/255)
            # Sin bucles no acotados: la raiz se busca con 8 pasos fijos.
            _poner(b, t2, 127)
            _lt(b, M, t2, cs, fl)          # fl = cs > 127
            def bajo():
                # factor = 255 - 2cs > 0 ; t = round(cb*(255-cb)/255)
                _poner(b, num, 255)
                _copiar(b, M, den, num, tmp)
                _restar(b, M, den, cs, tmp)
                _restar(b, M, den, cs, tmp)      # den = 255-2cs
                _copiar(b, M, t1, num, tmp)
                _restar(b, M, t1, cb, tmp)       # 255-cb
                a3 = w[12]
                _mul_llano(b, M, den, t1, num)   # (255-2cs)*(255-cb)
                _mul_llano(b, M, num, cb, a3)    # *cb
                _poner(b, t1, 65025)
                _div_redondeado_var(b, M, a3, t1, num)
                _copiar(b, M, t1, num, tmp)
                _copiar(b, M, out, cb, tmp)
                _lt(b, M, out, t1, num)       # cb < q -> 0
                _no1(b, M, num, nofl, tmp)
                def resta():
                    _restar(b, M, out, t1, tmp)
                def cero():
                    b.clear(out)
                b.if_(num, cero)
                b.if_(nofl, resta)
            def alto():
                # d en t1
                _poner(b, den, 63)
                _lt(b, M, den, cb, num)          # num = cb > 63
                def d_sqrt():
                    # sqrt(cb*255) por biseccion 0..255 (8 pasos): t1=lo
                    lo = w[10]; hi = w[11]; mid = w[12]; sq = w[13]
                    alvo = w[14]
                    b.clear(lo)
                    _poner(b, hi, 255)
                    _mul_llano(b, M, cb, hi, alvo)   # alvo = cb*255
                    for _ in range(8):
                        _copiar(b, M, mid, lo, tmp)
                        _sumar(b, M, mid, hi, tmp)
                        b.add(mid, 1)
                        _div_redondeado_var(b, M, mid, M.c('K_2'), mid)
                        _mul_llano(b, M, mid, mid, sq)
                        _lt(b, M, alvo, sq, fl)       # sq > alvo -> hi=mid-1
                        def grande():
                            _copiar(b, M, hi, mid, tmp)
                            b.sub_cell(hi, M.c('K_1'), tmp)
                        def pequeno():
                            _copiar(b, M, lo, mid, tmp)
                        b.if_(fl, grande)
                        _lt(b, M, alvo, sq, fl)
                        _no1(b, M, fl, nofl, tmp)
                        b.if_(nofl, pequeno)
                        _lt(b, M, hi, lo, fl)
                        b.if_(fl, lambda: _copiar(b, M, hi, lo, tmp))
                    _copiar(b, M, t1, lo, tmp)
                def d_poly():
                    # num = 260100 - (3060 - 16cb)*cb ; t1 = num*cb / 65025
                    a1 = w[10]; a2 = w[11]; a3 = w[12]
                    _multiplicar_const(b, M, cb, 16, a1, tmp)
                    _poner(b, a2, 3060)
                    _restar(b, M, a2, a1, tmp)        # 3060-16cb >0
                    _mul_llano(b, M, a2, cb, a3)
                    _poner(b, a1, 260100)
                    _restar(b, M, a1, a3, tmp)        # 4*255^2 - (3060-16cb)cb
                    _mul_llano(b, M, a1, cb, a3)
                    _div_redondeado_var(b, M, a3, M.c('K_255'), a3)
                    _div_redondeado_var(b, M, a3, M.c('K_255'), t1)
                b.if_(num, d_sqrt)
                _poner(b, den, 63)
                _lt(b, M, den, cb, num)
                _no1(b, M, num, nofl, tmp)
                b.if_(nofl, d_poly)
                # factor = 2cs-255 > 0 (cs>127)
                _copiar(b, M, den, cs, tmp)
                _sumar(b, M, den, cs, tmp)
                _poner(b, num, 255)
                _restar(b, M, den, num, tmp)          # den=2cs-255
                _lt(b, M, t1, cb, num)                # num = d < cb
                # reutilizar a1/a2/a3 reservados: w[10..12]
                def rama_resta():
                    a3 = w[12]; a1 = w[10]
                    _copiar(b, M, a3, cb, tmp)
                    _restar(b, M, a3, t1, tmp)
                    _mul_llano(b, M, den, a3, a1)
                    _div_redondeado_var(b, M, a1, M.c('K_255'), a1)
                    _copiar(b, M, out, cb, tmp)
                    _lt(b, M, out, a1, a3)    # cb < q -> 0
                    _no1(b, M, a3, nofl, tmp)
                    def si():
                        _restar(b, M, out, a1, tmp)
                    def no():
                        b.clear(out)
                    b.if_(a3, no)
                    b.if_(nofl, si)
                def rama_suma():
                    a3 = w[12]; a1 = w[10]; a2 = w[11]
                    _copiar(b, M, a3, t1, tmp)
                    _restar(b, M, a3, cb, tmp)
                    _mul_llano(b, M, den, a3, a1)
                    _div_redondeado_var(b, M, a1, M.c('K_255'), a1)
                    _copiar(b, M, out, cb, tmp)
                    _sumar(b, M, out, a1, tmp)
                    _poner(b, a3, 256)
                    _lt(b, M, a3, out, a2)
                    b.if_(a2, lambda: _poner(b, out, 255))
                b.if_(num, rama_resta)
                _lt(b, M, t1, cb, num)
                _no1(b, M, num, nofl, tmp)
                b.if_(nofl, rama_suma)
            b.if_(fl, alto)
            _poner(b, t2, 127)
            _lt(b, M, t2, cs, fl)
            _no1(b, M, fl, nofl, tmp)
            b.if_(nofl, bajo)
            return
        raise ValueError('modo separable no soportado en runtime: %r' % modo)


def _emitir_componer_grupo_normal(b, M, base_grupo, base_dest, base_plano=None,
                                  alfa_grupo=255, x0=0, y0=0, x1=None, y1=None):
    """Compone Normal source-over un buffer de grupo premultiplicado sobre destino.

    Si base_plano no es None, el alfa de cada muestra del grupo se multiplica
    por plano[y*W+x]; `alfa_grupo` (ca del grupo) multiplica ademas al grupo
    entero.  Destino y grupo son buffers RGBA premultiplicados de 4 celdas por
    pixel; el destino puede tener cualquier alfa.
    """
    if x1 is None:
        x1 = M.W
    if y1 is None:
        y1 = M.H
    alfa_grupo = max(0, min(255, int(alfa_grupo)))
    def cuerpo(pix, pix4):
        with M.reserva(b, 36) as w:
            tmp, idxc = w[0], w[1]
            sr, sg, sb, sa = w[2], w[3], w[4], w[5]
            f, ca, nsr, nsg, nsb, nsa = w[6], w[7], w[8], w[9], w[10], w[11]
            dr, dg, db, da, inv, prod, out, m, bcc = w[12:21]
            _leer_canal(b, M, base_grupo, pix4, 0, sr, idxc, tmp)
            _leer_canal(b, M, base_grupo, pix4, 1, sg, idxc, tmp)
            _leer_canal(b, M, base_grupo, pix4, 2, sb, idxc, tmp)
            _leer_canal(b, M, base_grupo, pix4, 3, sa, idxc, tmp)
            escala = False
            if base_plano is not None:
                co.idx_get(b, M, base_plano, pix, m)
                if alfa_grupo == 255:
                    _copiar(b, M, f, m, tmp)
                else:
                    _poner(b, ca, alfa_grupo)
                    _mul255(b, M, m, ca, f)
                escala = True
            elif alfa_grupo != 255:
                _poner(b, f, alfa_grupo)
                escala = True
            if escala:
                _mul255(b, M, sr, f, nsr)
                _mul255(b, M, sg, f, nsg)
                _mul255(b, M, sb, f, nsb)
                _mul255(b, M, sa, f, nsa)
                srcR, srcG, srcB, srcA = nsr, nsg, nsb, nsa
            else:
                srcR, srcG, srcB, srcA = sr, sg, sb, sa
            _leer_canal(b, M, base_dest, pix4, 0, dr, idxc, tmp)
            _leer_canal(b, M, base_dest, pix4, 1, dg, idxc, tmp)
            _leer_canal(b, M, base_dest, pix4, 2, db, idxc, tmp)
            _leer_canal(b, M, base_dest, pix4, 3, da, idxc, tmp)
            _poner(b, inv, 255)
            _restar(b, M, inv, srcA, tmp)
            for k, src, dst in ((0, srcR, dr), (1, srcG, dg), (2, srcB, db)):
                _mul255(b, M, dst, inv, prod)
                _copiar(b, M, out, prod, tmp)
                _sumar(b, M, out, src, tmp)
                _escribir_canal(b, M, base_dest, pix4, k, out, idxc, tmp)
            _mul255(b, M, da, inv, prod)
            _copiar(b, M, out, prod, tmp)
            _sumar(b, M, out, srcA, tmp)
            _escribir_canal(b, M, base_dest, pix4, 3, out, idxc, tmp)
    _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo, con_scissor=False)


def emitir_componer_grupo(b, M, base_grupo, base_dest, base_plano=None,
                          alfa_grupo=255, x0=0, y0=0, x1=None, y1=None,
                          modo='Normal', aislado=True, knockout=False,
                          cs=None, alfa_cell=None):
    """Compone un buffer de grupo RGBA premultiplicado sobre `base_dest`.

    Compatible con la firma historica (Normal, aislado, alfa_grupo/plano).
    `modo` admite los 16 modos PDF en DeviceRGB (los separables usan
    aritmetica entera runtime y los no separables `_nonsep_celdas`);
    `aislado=False` compone un grupo cuyo buffer ya arranco del backdrop
    (lerp premultiplicado por alfa_grupo*plano, sin recomponer dos veces);
    `knockout` se conserva para la API (el efecto knockout se aplica al
    pintar los elementos dentro del grupo con pixel_blend).
    """
    if x1 is None:
        x1 = M.W
    if y1 is None:
        y1 = M.H
    alfa_grupo = max(0, min(255, int(alfa_grupo)))
    if modo == 'Normal' and aislado and alfa_cell is None:
        return _emitir_componer_grupo_normal(b, M, base_grupo, base_dest,
                                             base_plano=base_plano,
                                             alfa_grupo=alfa_grupo,
                                             x0=x0, y0=y0, x1=x1, y1=y1)
    if modo not in BLENDS_TODOS:
        raise ValueError('modo de mezcla desconocido: %r' % (modo,))
    def cuerpo(pix, pix4):
        with M.reserva(b, 78) as w:
            tmp, idxc = w[0], w[1]
            sr, sg, sb, sa = w[2], w[3], w[4], w[5]
            dr, dg, db, da = w[6], w[7], w[8], w[9]
            _leer_canal(b, M, base_grupo, pix4, 0, sr, idxc, tmp)
            _leer_canal(b, M, base_grupo, pix4, 1, sg, idxc, tmp)
            _leer_canal(b, M, base_grupo, pix4, 2, sb, idxc, tmp)
            _leer_canal(b, M, base_grupo, pix4, 3, sa, idxc, tmp)
            f = w[10]
            _poner(b, f, alfa_grupo)
            if base_plano is not None:
                m = w[11]
                co.idx_get(b, M, base_plano, pix, m)
                _mul255(b, M, f, m, f)
            if alfa_cell is not None:
                m2 = w[11]
                _mul255(b, M, f, alfa_cell, m2)
                _copiar(b, M, f, m2, tmp)
            if modo == 'Normal' and not aislado:
                # lerp premultiplicado: dest*(1-f) + src*f
                invf = w[12]
                _poner(b, invf, 255)
                _restar(b, M, invf, f, tmp)
                for k, src, dcell in ((0, sr, dr), (1, sg, dg),
                                      (2, sb, db), (3, sa, da)):
                    _leer_canal(b, M, base_dest, pix4, k, dcell, idxc, tmp)
                    t1 = w[13]; t2 = w[14]
                    _mul255(b, M, dcell, invf, t1)
                    _mul255(b, M, src, f, t2)
                    _sumar(b, M, t1, t2, tmp)
                    _escribir_canal(b, M, base_dest, pix4, k, t1, idxc, tmp)
                return
            # composicion general (source-over con mezcla)
            nsr, nsg, nsb, nsa = w[15], w[16], w[17], w[18]
            _mul255(b, M, sr, f, nsr)
            _mul255(b, M, sg, f, nsg)
            _mul255(b, M, sb, f, nsb)
            _mul255(b, M, sa, f, nsa)
            _leer_canal(b, M, base_dest, pix4, 0, dr, idxc, tmp)
            _leer_canal(b, M, base_dest, pix4, 1, dg, idxc, tmp)
            _leer_canal(b, M, base_dest, pix4, 2, db, idxc, tmp)
            _leer_canal(b, M, base_dest, pix4, 3, da, idxc, tmp)
            invs, invb = w[19], w[20]
            _poner(b, invs, 255)
            _restar(b, M, invs, nsa, tmp)
            _poner(b, invb, 255)
            _restar(b, M, invb, da, tmp)
            coef = w[21]
            _mul255(b, M, nsa, da, coef)
            # colores rectos Cb y Cs
            cb = [w[22], w[23], w[24]]
            cs_c = [w[25], w[26], w[27]]
            B = [w[28], w[29], w[30]]
            # si da==0 Cb=0; si sa==0 (grupo transparente) salida = dest
            sa_cero = w[31]
            _lt(b, M, sa, M.c('K_1'), sa_cero)
            da_cero = w[32]
            _lt(b, M, da, M.c('K_1'), da_cero)
            def calc_cb():
                with M.reserva(b, 5) as ww:
                    prod = ww[0]; ff = ww[1]; noff = ww[2]
                    _no1(b, M, da_cero, noff, tmp)
                    def pos():
                        for k, dcell in enumerate((dr, dg, db)):
                            _mul_llano(b, M, dcell, M.c('K_255'), prod)
                            _div_redondeado_var(b, M, prod, da, cb[k])
                    def cero():
                        for k in range(3):
                            b.clear(cb[k])
                    b.if_(da_cero, cero)
                    b.if_(noff, pos)
            calc_cb()
            with M.reserva(b, 5) as ww:
                prod = ww[0]; noff = ww[1]
                _no1(b, M, sa_cero, noff, tmp)
                def pos_s():
                    for k, scell in enumerate((sr, sg, sb)):
                        _mul_llano(b, M, scell, M.c('K_255'), prod)
                        _div_redondeado_var(b, M, prod, sa, cs_c[k])
                def cero_s():
                    for k in range(3):
                        b.clear(cs_c[k])
                b.if_(sa_cero, cero_s)
                b.if_(noff, pos_s)
            if modo in BLENDS_SEPARABLES:
                for k in range(3):
                    _sep_runtime_celda(b, M, modo, cb[k], cs_c[k], B[k])
            else:
                _nonsep_celdas(b, M, modo, cb[0], cb[1], cb[2],
                               cs_c[0], cs_c[1], cs_c[2],
                               B[0], B[1], B[2])
            # out_k = mul255(dr, invs) + mul255(nsr, invb) + mul255(coef, B)
            for k, src, dcell, Bk in ((0, nsr, dr, B[0]),
                                       (1, nsg, dg, B[1]),
                                       (2, nsb, db, B[2])):
                t1 = w[33]; t2 = w[34]; t3 = w[35]; out = w[36]
                _mul255(b, M, dcell, invs, t1)
                _mul255(b, M, src, invb, t2)
                _mul255(b, M, coef, Bk, t3)
                _copiar(b, M, out, t1, tmp)
                _sumar(b, M, out, t2, tmp)
                _sumar(b, M, out, t3, tmp)
                flagc = w[37]; sinf = w[38]
                _lt(b, M, M.c('K_256'), out, flagc)
                b.if_(flagc, lambda out=out: _poner(b, out, 255))
                _escribir_canal(b, M, base_dest, pix4, k, out, idxc, tmp)
            ao = w[39]
            _mul255(b, M, da, invs, ao)
            _sumar(b, M, ao, nsa, tmp)
            _escribir_canal(b, M, base_dest, pix4, 3, ao, idxc, tmp)
    _emitir_rect_ligado(b, M, x0, y0, x1, y1, cuerpo, con_scissor=False)
