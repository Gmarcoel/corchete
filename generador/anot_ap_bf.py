"""Render runtime de apariencias `/AP` de anotaciones en Brainfuck puro.

Emite solo las ocho ordenes estandar de Brainfuck (via `bfasm.BF`).  En la
lectura real NO se precomputa nada en Python: el modulo escribe en el programa
las constantes de layout y las cadenas de claves PDF (`/AP`, `/N`, `/Rect`,
...) y todo lo demas (leer `/Annots`, flags, `/AS`/`/V`, elegir el estado,
descomprimir el stream del Form, colocar su `/BBox`/`/Matrix` en `/Rect`,
recortar y ejecutar su contenido) ocurre en tiempo de ejecucion en la cinta.

Integracion con `lector.py` (ver `docs/ANOT_AP_BF.md`)
-----------------------------------------------------
  1. `lector.py` instancia `AnotAPBF(b, pars, cfg)` tras `iniciar_estado_formas`.
  2. Al agotarse el contenido de la pagina (en `fin_pagina`, antes de limpiar
     `LEYENDO`), llama a `emitir_buscar_siguiente(al_preparar)`.
  3. El emisor recorre `/Annots`: por cada anotacion lee `/Subtype`, `/F`,
     `/Rect`, `/AS`, `/V`, `/AP` (`/N`, `/R`, `/D`), elige el Form (Form
     unico o diccionario de estados) y carga su stream (plano o Flate con tope
     `FORM_CONTENT_MAX`) con `pdfparse.cargar_form_stream`.
  4. Calcula la colocacion: transforma `/BBox` por `/Matrix`, obtiene su caja
     transformada, escala X e Y a `/Rect` (matriz A) y compone la matriz total
     A * Matrix en tiras decimales 10^-4 que deja en `D_OP[0..5]`; calcula el
     clip exacto `/Rect` (interseccion con la pagina) en pixeles.
  5. Si todo es valido invoca `al_preparar()` (gancho de `lector.py`: hace
     `push_state`, pone la CTM a identidad, llama a `apply_cm()`, copia el
     clip a `CLIP_X*`, activa `TX_CLIP_ACTIVO`, `_guardar_slot(0)` y deja
     `F_DEPTH=1`, `F_CUR_RES`, `F_CUR_OFF=0`, `POS=0`, `REM=FORM_LEN`).
  6. El bucle principal de `lector.py` lee entonces el stream del Form como
     contenido normal (rects, caminos, colores, texto, imagenes `/Do`, Forms
     anidados).  Al agotarlo, `cerrar_form()` hace `pop_state`, restaura el
     slot 0 y `fin_pagina` vuelve a llamar a `emitir_buscar_siguiente` hasta
     que `HAY=0`.

Contrato de celdas (`ANOT_*` en `parser.c`)
-------------------------------------------
Todas las celdas escalares viven en el estado del parser con prefijo `ANOT_`
(se crean con `parser.nueva`, 106 libres de 768 tras crear el modulo).

  Entrada principal:
    ANOT_OFF            offset del objeto de la anotacion en el PDF.  Lo deja
                        el escaner de `/Annots` o lo puede fijar otro modulo
                        (`anot_runtime`) antes de llamar a
                        `emitir_procesar_actual(al_preparar)`.
    ANOT_OBJ            numero de objeto (informativo).
  Celdas que rellena el modulo al procesar la anotacion actual:
    ANOT_FLAGS          `/F`.
    ANOT_AS_OK/LEN/HASH nombre `/AS` (hash *33 mod 2^64).
    ANOT_V_OK/LEN/HASH  `/V` (nombre o cadena literal).
    ANOT_AP_OFF_POS     posicion del diccionario `/AP`.
    ANOT_STREAM_OFF     offset del objeto Form elegido.
    ANOT_STREAM_NUM     numero de objeto del Form elegido.
    ANOT_FORM_RES       posicion de `/Resources` del Form o 0.
    ANOT_FORM_LEN_AP    bytes cargados en FORM_CONTENT_BASE+0.
    ANOT_RECT_* / ANOT_CX0/CY0/CX1/CY1  `/Rect` (tiras decimales internas) y
                        clip [x0,x1)x[y0,y1) en pixeles (Y pantalla).
    ANOT_LISTO          1 si hay Form valido colocado y listo para ejecutar.
    D_OP[0..5]          matriz total en tiras decimales (f=4): D_OP[0]=f,
                        D_OP[1]=e, ..., D_OP[5]=a, lista para `apply_cm()`.
    ANOT_HAY            1 si `emitir_buscar_siguiente` dejo un Form activo.
  Estado del escaner: ANOT_SCAN_POS, ANOT_SCAN_DONE, ANOT_PRESUP, ANOT_INIT.

`emitir_procesar_actual` lee `/Subtype`, `/F`, `/Rect`, `/AS`, `/V` y `/AP`
del objeto `ANOT_OFF` en runtime; no usa datos precomputados.  El modulo
`anotaciones.py` (Python) queda solo como referencia de modelo/plan.

Limites y presupuesto
---------------------
  * Profundidad de Forms: `FORM_MAX_DEPTH=8`.  El AP ocupa nivel 1; quedan 7
    niveles de `/Do` anidados; al superarlos `ejecutar_do` lo ignora.
  * Stream del AP: maximo `FORM_CONTENT_MAX` (102400) bytes descomprimidos.
    `inflate.emitir_inflate(max_out=...)` acota la salida y marca truncado;
    un stream truncado o vacio se descarta sin escribir fuera del buffer.
  * `presupuesto` (512) iteraciones de escaneo de `/Annots`; 64 estados por
    diccionario; 64 bytes por cadena `/V`; 16 intentos por clave.  Una
    anotacion malformada se salta sin abortar la pagina.
  * `/AP` debe referenciar Forms indirectos (`N 0 R`); las entradas directas
    `<<...>>` de `/Annots` se saltan (no se interpretan).
  * `/Matrix`/`/BBox` se leen con `pdfparse.leer_num_fijo` (Q8.8, hasta 3
    decimales) y se convierten a tiras decimales (10^-4); la colocacion usa
    aritmetica decimal truncada a 4 decimales.  La division decimal es por
    division larga (restas y comparaciones de digitos) con presupuesto fijo.
  * Flags: Invisible(1), Hidden(2), Print(4), NoZoom(8), NoRotate(16),
    NoView(32).  En modo pantalla se ocultan Invisible/Hidden/NoView; en
    modo impresion Invisible/Hidden y las que no llevan Print.  NoZoom y
    NoRotate se reconocen y quedan en ANOT_FLAGS: el lector no tiene zoom
    interactivo ni `/Rotate` de pagina, asi que no cambian el rasterizado.
  * Clip: el rectangulo exacto `/Rect` intersectado con la pagina en pixeles
    (muestreo central) se aplica a formas, imagenes (via ranura) y texto.  El
    texto usa `texto.PintorGlifoBF(..., clip=...)` con `TX_CLIP_ACTIVO=1`
    durante el pase de anotaciones.  Las formas comparten las 16 ranuras `K`
    con el contenido de pagina y el texto del AP pisa el framebuffer de texto
    de la pagina (comportamiento normal del lector).
  * `/AP /R` y `/AP /D`: opcionales via `ap_orden=('R','N')` o `('D','N')`;
    en modo normal solo se mira `/N`.
  * Sin generacion de apariencias: si una anotacion no tiene `/AP` valido se
    omite (eso corresponde a otro modulo/anotaciones.py).
"""

from __future__ import annotations

import math
import re

from bfasm import BF
import digitos

MASK64 = (1 << 64) - 1
D12, F12 = 12, 4
D16 = 16                 # tiras internas de division (f=0): 16 digitos
SPAN12, SPAN16 = D12 + 1, D16 + 1

FLAG_INVISIBLE = 1
FLAG_HIDDEN = 2
FLAG_PRINT = 4
FLAG_NOZOOM = 8
FLAG_NOROTATE = 16
FLAG_NOVIEW = 32

MODO_PANTALLA = 'pantalla'
MODO_IMPRESION = 'impresion'


def hash_nombre(datos):
    """Hash polinomico del tokenizador de pdfparse: h = h*33 + byte."""
    if isinstance(datos, str):
        datos = datos.encode('latin-1')
    h = 0
    for ch in datos:
        h = (h * 33 + ch) & MASK64
    return h


HASH_OFF = hash_nombre('Off')
HASH_FORM = hash_nombre('Form')
HASH_POPUP = hash_nombre('Popup')


def _es_delimitador_pdf(byte):
    return byte in (0, 9, 10, 12, 13, 32, 47, 91, 93, 40, 41, 60, 62, 37)


# ---------------------------------------------------------------------------
# Referencia Python (documentacion y pruebas): misma seleccion/colocacion que
# el camino Brainfuck; no se usa para precomputar nada en la lectura real.
# ---------------------------------------------------------------------------
def matriz_colocacion_python(bbox, matriz, rect):
    """Matriz total (a,b,c,d,e,f) = A * Matrix del Form (None si degenerada)."""
    bx0, by0, bx1, by1 = [float(v) for v in bbox]
    if bx0 > bx1:
        bx0, bx1 = bx1, bx0
    if by0 > by1:
        by0, by1 = by1, by0
    ma, mb, mc, md, me, mf = [float(v) for v in matriz]
    rx0, ry0, rx1, ry1 = [float(v) for v in rect]
    if rx0 > rx1:
        rx0, rx1 = rx1, rx0
    if ry0 > ry1:
        ry0, ry1 = ry1, ry0
    cor = []
    for x, y in ((bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1)):
        cor.append((ma * x + mc * y + me, mb * x + md * y + mf))
    tx0 = min(p[0] for p in cor)
    tx1 = max(p[0] for p in cor)
    ty0 = min(p[1] for p in cor)
    ty1 = max(p[1] for p in cor)
    tw, th = tx1 - tx0, ty1 - ty0
    if tw <= 0 or th <= 0:
        return None
    sx = (rx1 - rx0) / tw
    sy = (ry1 - ry0) / th
    return (sx * ma, sx * mb, sy * mc, sy * md,
            sx * (me - tx0) + rx0, sy * (mf - ty0) + ry0)


def clip_pixel_python(rect, ancho_px, alto_px):
    """Clip [x0,x1)x[y0,y1) en pixeles (Y pantalla) con muestreo central."""
    x0, y0, x1, y1 = [float(v) for v in rect]
    if x0 > x1:
        x0, x1 = x1, x0
    if y0 > y1:
        y0, y1 = y1, y0

    def ap(v, maxv):
        r = math.ceil(v - 0.5)
        return max(0, min(maxv, int(r)))
    px0, px1 = ap(x0, ancho_px), ap(x1, ancho_px)
    ybot, ytop = ap(y0, alto_px), ap(y1, alto_px)
    return (px0, alto_px - ytop, px1, alto_px - ybot)


def _leer_entero_pdf(datos, pos):
    n = len(datos)
    while pos < n and datos[pos] in (0, 9, 10, 12, 13, 32):
        pos += 1
    signo = 1
    if pos < n and datos[pos] == 45:
        signo = -1
        pos += 1
    elif pos < n and datos[pos] == 43:
        pos += 1
    val = 0
    while pos < n and 48 <= datos[pos] <= 57:
        val = val * 10 + datos[pos] - 48
        pos += 1
    return signo * val, pos


def _leer_num_pdf(datos, pos):
    n = len(datos)
    while pos < n and datos[pos] in (0, 9, 10, 12, 13, 32):
        pos += 1
    ini = pos
    if pos < n and datos[pos] in (43, 45):
        pos += 1
    while pos < n and (48 <= datos[pos] <= 57 or datos[pos] == 46):
        pos += 1
    try:
        return float(datos[ini:pos]), pos
    except ValueError:
        return 0.0, pos


def _buscar_clave_py(datos, pos, clave):
    i, n = pos, len(datos)
    while i < n:
        k = datos.find(clave, i)
        if k < 0:
            return 0, 0
        end = k + len(clave)
        if end >= n or not (48 <= datos[end] <= 57 or 65 <= datos[end] <= 90
                            or 97 <= datos[end] <= 122):
            return end, 1
        i = end
    return 0, 0


def _leer_nombre_py(datos, pos):
    n = len(datos)
    while pos < n and datos[pos] in (0, 9, 10, 12, 13, 32):
        pos += 1
    if pos >= n or datos[pos] != 47:
        return 0, 0, pos
    pos += 1
    h = ln = 0
    while pos < n and not _es_delimitador_pdf(datos[pos]) and ln < 31:
        h = (h * 33 + datos[pos]) & MASK64
        ln += 1
        pos += 1
    return ln, h, pos


def _leer_ref_py(datos, pos):
    num, p = _leer_entero_pdf(datos, pos)
    _gen, p2 = _leer_entero_pdf(datos, p)
    while p2 < len(datos) and datos[p2] in (0, 9, 10, 12, 13, 32):
        p2 += 1
    if p2 < len(datos) and datos[p2] == 82:
        return num, p2 + 1
    return None, pos


def _off_de_objeto_py(datos, num, tablas=None):
    if tablas and num in tablas:
        return tablas[num]
    m = re.search(rb'(?:^|[\r\n])%d\s+0\s+obj\b' % num, datos)
    if not m:
        return 0
    return m.start() + (1 if m.group(0)[:1] in b'\r\n' else 0)


def resolver_ap_python(datos, off_anot, modo='pantalla',
                       ap_orden=('N',), tablas=None):
    """Referencia Python de la seleccion/flags de `/AP` (solo pruebas)."""
    res = {'estado': None, 'stream_num': None, 'stream_off': None,
           'flags': 0, 'rect': None, 'motivo': ''}
    p, ok = _buscar_clave_py(datos, off_anot, b'/Rect')
    if not ok:
        res['motivo'] = 'sin /Rect'
        return res
    q = p
    while q < len(datos) and datos[q] in (0, 9, 10, 12, 13, 32):
        q += 1
    if q >= len(datos) or datos[q] != 91:
        res['motivo'] = 'sin array /Rect'
        return res
    q += 1
    vals = []
    for _ in range(4):
        v, q = _leer_num_pdf(datos, q)
        vals.append(v)
    res['rect'] = tuple(vals)
    p, ok = _buscar_clave_py(datos, off_anot, b'/F')
    flags = 0
    if ok:
        flags, _ = _leer_entero_pdf(datos, p)
    res['flags'] = flags
    if flags & (FLAG_INVISIBLE | FLAG_HIDDEN):
        res['motivo'] = 'flag oculto'
        return res
    if modo == MODO_PANTALLA and (flags & FLAG_NOVIEW):
        res['motivo'] = 'NoView en pantalla'
        return res
    if modo == MODO_IMPRESION and not (flags & FLAG_PRINT):
        res['motivo'] = 'sin Print en impresion'
        return res
    p, ok = _buscar_clave_py(datos, off_anot, b'/Subtype')
    if ok:
        ln, h, _ = _leer_nombre_py(datos, p)
        if ln == 5 and h == HASH_POPUP:
            res['motivo'] = 'Popup'
            return res
    as_n = (0, 0, 0)
    v_n = (0, 0, 0)
    p, ok = _buscar_clave_py(datos, off_anot, b'/AS')
    if ok:
        as_n = _leer_nombre_py(datos, p)
    p, ok = _buscar_clave_py(datos, off_anot, b'/V')
    if ok:
        q = p
        while q < len(datos) and datos[q] in (0, 9, 10, 12, 13, 32):
            q += 1
        if q < len(datos) and datos[q] == 47:
            v_n = _leer_nombre_py(datos, q)
        elif q < len(datos) and datos[q] == 40:
            fin = datos.find(b')', q + 1)
            if fin < 0:
                fin = len(datos)
            h = ln = 0
            for ch in datos[q + 1:fin]:
                if ln >= 31:
                    break
                h = (h * 33 + ch) & MASK64
                ln += 1
            v_n = (ln, h, fin + 1)
    p, ok = _buscar_clave_py(datos, off_anot, b'/AP')
    if not ok:
        res['motivo'] = 'sin /AP'
        return res
    q = p
    while q < len(datos) and datos[q] in (0, 9, 10, 12, 13, 32):
        q += 1
    if q >= len(datos):
        res['motivo'] = '/AP incompleto'
        return res
    ap_pos = q
    if 48 <= datos[q] <= 57:
        num, _ = _leer_ref_py(datos, q)
        if num is None:
            res['motivo'] = '/AP invalido'
            return res
        ap_pos = _off_de_objeto_py(datos, num, tablas)
    elif datos[q:q + 2] != b'<<':
        res['motivo'] = '/AP no es diccionario'
        return res
    for clave in ap_orden:
        p, ok = _buscar_clave_py(datos, ap_pos, ('/' + clave).encode())
        if not ok:
            continue
        q = p
        while q < len(datos) and datos[q] in (0, 9, 10, 12, 13, 32):
            q += 1
        if q >= len(datos):
            continue
        if 48 <= datos[q] <= 57:
            num, _ = _leer_ref_py(datos, q)
            if num is None:
                continue
            off = _off_de_objeto_py(datos, num, tablas)
            if off:
                res.update(stream_num=num, stream_off=off)
                return res
            continue
        if datos[q:q + 2] != b'<<':
            continue
        pos = q + 2
        estados = []
        while pos < len(datos) - 1:
            while pos < len(datos) and datos[pos] in (0, 9, 10, 12, 13, 32):
                pos += 1
            if pos >= len(datos) - 1 or datos[pos:pos + 2] == b'>>':
                break
            if datos[pos] != 47:
                pos += 1
                continue
            ln, h, pos = _leer_nombre_py(datos, pos)
            while pos < len(datos) and datos[pos] in (0, 9, 10, 12, 13, 32):
                pos += 1
            num, pos2 = _leer_ref_py(datos, pos)
            if num is None:
                k = pos
                while k < len(datos) and datos[k] not in b'/>':
                    k += 1
                pos = k if k > pos else pos + 1
                continue
            pos = pos2
            estados.append((ln, h, num))
        if not estados:
            res['motivo'] = 'diccionario de estados vacio'
            return res
        if as_n[0]:
            tgt = (as_n[0], as_n[1])
        elif v_n[0]:
            tgt = (v_n[0], v_n[1])
        else:
            tgt = (3, HASH_OFF)
        elegido = None
        nombre_estado = None
        for ln, h, num in estados:
            if (ln, h) == tgt:
                elegido = num
                nombre_estado = None
                break
        if elegido is None:
            for ln, h, num in estados:
                if ln == 3 and h == HASH_OFF:
                    elegido = num
                    nombre_estado = 'Off'
                    break
        if elegido is None:
            elegido = estados[0][2]
        off = _off_de_objeto_py(datos, elegido, tablas)
        if off:
            res.update(stream_num=elegido, stream_off=off,
                       estado=nombre_estado)
            return res
        res['motivo'] = 'estado sin offset'
        return res
    res['motivo'] = 'sin apariencia valida'
    return res


# ---------------------------------------------------------------------------
# Emisor Brainfuck
# ---------------------------------------------------------------------------
class AnotAPBF:
    """Emisor BF del render runtime de `/AP` de anotaciones.

    b, pars: `bfasm.BF` y `pdfparse.Parser` (pars=None solo para pruebas de
             colocacion/clip sin parser).
    cfg:     dict de direcciones del lector:
               d_work, d_op[6], d_scalex, d_scaley, wpx, hpx,
               clip=(x0,y0,x1,y1), tx_clip_flag, form_content_max.
             Si es None se usan direcciones bajas (pruebas aisladas).
    modo:    'pantalla' (defecto) o 'impresion'.
    ap_orden:('N',) normal; ('R','N') o ('D','N') opcionales.
    """

    BANCOS = ((7244, 7300), (8068, 8300), (8434, 8500))

    def __init__(self, b, pars=None, cfg=None, modo=MODO_PANTALLA,
                 ap_orden=None, presupuesto=512):
        self.b = b
        self.pars = pars
        self.modo = MODO_IMPRESION if modo == MODO_IMPRESION else MODO_PANTALLA
        self.ap_orden = tuple(ap_orden) if ap_orden else ('N',)
        for k in self.ap_orden:
            assert k in ('N', 'R', 'D'), k
        self.presupuesto = int(presupuesto)
        self.cfg = dict(cfg or {})
        self._defectos()
        self.c = {}
        self.caddr = {}
        # tiras: 5 de division (d=16,f=0) primero en el banco grande, luego
        # 20 principales (d=12,f=4).  Total 5*17 + 20*13 = 345 <= 354.
        bancos = self.cfg.get('bancos', self.BANCOS)
        self._bancos = [list(x) for x in bancos]
        self.div = [self._tira(SPAN16) for _ in range(5)]
        self.tiras = [self._tira(SPAN12) for _ in range(20)]
        self.rect = self.tiras[0:4]
        self.bbox = self.tiras[4:8]
        self.mat = self.tiras[8:14]
        self.aux = self.tiras[14:18]
        self.tmpx = self.tiras[18]
        self.tmpy = self.tiras[19]
        self.work = int(self.cfg['d_work'])
        self._libre = self.cfg.get('libres_base')
        if self._libre is None and pars is None:
            self._libre = 5600
        self._ifc = self._tmp('IFC')
        self._t1 = self._tmp('T1')
        self._t2 = self._tmp('T2')
        self._t3 = self._tmp('T3')
        self._t4 = self._tmp('T4')
        self._init_emitido = False

    def _defectos(self):
        if 'd_work' not in self.cfg:
            self.cfg.update(
                d_work=5200, d_op=[5300 + 13 * i for i in range(6)],
                d_scalex=5100, d_scaley=5113, wpx=510, hpx=511,
                clip=(512, 513, 514, 515), tx_clip_flag=516,
                libres_base=5600, libres_fin=6000,
                form_content_max=102400)
        else:
            self.cfg.setdefault('form_content_max', 102400)
            if 'libres_base' not in self.cfg:
                self.cfg['libres_base'] = None
            if self.cfg['libres_base'] is None:
                self.cfg['libres_fin'] = None

    def _tira(self, span):
        for bi, (a, z) in enumerate(self._bancos):
            if z - a >= span:
                self._bancos[bi][0] = a + span
                return a
        raise RuntimeError('sin espacio estatico para tiras de anotaciones')

    def _tmp(self, nombre):
        if self.pars is not None:
            return self.A('RT_' + nombre)
        addr = self._libre
        self._libre += 1
        return addr

    def A(self, nombre):
        """Direccion de la celda escalar `nombre` (la crea si no existe)."""
        if nombre in self.caddr:
            return self.caddr[nombre]
        if self.pars is not None:
            clave = 'ANOT_' + nombre
            if clave in self.pars.c:
                addr = self.pars.c[clave]
            else:
                addr = self.pars.nueva(clave)
            self.c[nombre] = clave
        else:
            addr = self._libre
            self._libre += 1
            fin = self.cfg.get('libres_fin')
            assert fin is None or self._libre <= fin, nombre
            self.c[nombre] = addr
        self.caddr[nombre] = addr
        return addr

    def nom(self, nombre):
        """Nombre de la celda en `parser.c` (camino con parser)."""
        self.A(nombre)
        return self.c[nombre]

    # -- primitivas BF propias ---------------------------------------------
    def _cp(self, dst, src):
        b = self.b
        b.clear(dst)
        if dst != src:
            b.copy(src, dst, 0)

    def _if(self, cell, body):
        b = self.b
        b.clear(self._ifc)
        b.copy(cell, self._ifc, 0)
        b.if_(self._ifc, body)

    def _if0(self, cell, body):
        b = self.b
        b.clear(self._t4)
        b.copy(cell, self._t4, 0)
        b.if_zero(self._t4, body, self._t1)

    def _and(self, a, c, out):
        b = self.b
        t = self._t4
        b.clear(t)
        b.copy(a, t, 0)
        b.if_zero(c, lambda: b.clear(t), self._t1)
        b.clear(out)
        b.copy(t, out, 0)

    def _or(self, a, c, out):
        b = self.b
        t = self._t4
        b.clear(t)
        b.copy(a, t, 0)
        b.copy(c, t, 0)
        b.if_nonzero(t, lambda: b.set(t, 1), self._t1)
        b.clear(out)
        b.copy(t, out, 0)

    def _not(self, a, out):
        b = self.b
        t = self._t4
        b.clear(t)
        b.copy(a, t, 0)
        b.set(out, 1)
        b.if_(t, lambda: b.clear(out))

    def _eqc(self, cell, val, out):
        b = self.b
        b.clear(out)
        b.clear(self._t1)
        b.eq_char(cell, val, out, self._t1, self._t2)

    def _eq_celdas(self, a, c, out):
        b = self.b
        b.clear(self._t1)
        b.copy(a, self._t1, 0)
        b.sub_cell(self._t1, c, self._t2)
        b.clear(out)
        b.is_zero(self._t1, out, self._t3, 0)

    def _eq_const64(self, cell, val, out):
        tmp = self._t3
        b = self.b
        b.clear(tmp)
        b.set(tmp, val)
        self._eq_celdas(cell, tmp, out)

    def _copia_tira(self, dst, src, span=SPAN12):
        b = self.b
        for i in range(span):
            b.clear(dst + i)
            if dst + i != src + i:
                b.copy(src + i, dst + i, 0)

    def _cero_tira(self, addr, span=SPAN12):
        b = self.b
        for i in range(span):
            b.clear(addr + i)

    # -- Q8.8 -> tira decimal (d=12,f=4) ------------------------------------
    def _q88_a_tira(self, s_cell, m_cell, dst):
        b = self.b
        if isinstance(s_cell, str):
            s_cell = self.pars.c[s_cell]
        if isinstance(m_cell, str):
            m_cell = self.pars.c[m_cell]
        work = self.work
        t1, t2 = self.tmpx, self.tmpy
        self._cero_tira(dst)
        digitos.de_magnitud(b, m_cell, dst, work, d=D12)
        for _ in range(4):          # x625 = x5^4
            digitos.multiplicar_entero(b, dst, 5, t1, work, d=D12)
            self._copia_tira(dst, t1)
        digitos.dividir_entero(b, dst, 16, t2, work, d=D12)
        self._copia_tira(dst, t2)
        b.clear(t1)
        b.copy(s_cell, t1, 0)
        def con_signo():
            b.clear(self._t2)
            digitos.es_cero(b, dst, self._t2, work, d=D12)
            self._if0(self._t2, lambda: b.set(dst, 1))
        self._if(t1, con_signo)

    # -- division decimal por division larga --------------------------------
    def _dividir_tiras(self, dst, num, den):
        """dst = num / den (positivos, truncado a 4 decimales)."""
        b = self.b
        work = self.work
        X, Y, REM, QMAG, TT = self.div
        span = SPAN16
        self._cero_tira(X, span)
        self._cero_tira(Y, span)
        for i in range(D12):
            b.copy(num + 1 + i, X + 1 + i, 0)
            b.copy(den + 1 + i, Y + 1 + i, 0)
        b.clear(X)
        b.clear(Y)
        digitos.desplazar_decimal(b, X, 4, TT, work, d=D16)
        self._copia_tira(X, TT, span)
        self._cero_tira(REM, span)
        self._cero_tira(QMAG, span)
        overflow = self.A('DIV_OVER')
        qd = self.A('DIV_QD')
        flag = self.A('DIV_FLAG')
        menor = self.A('DIV_MEN')
        mayor = self.A('DIV_MAY')
        f10 = self.A('DIV_F10')
        b.clear(overflow)
        for p in range(D16 - 1, -1, -1):
            for i in range(D16 - 1, 0, -1):
                b.clear(REM + 1 + i)
                b.copy(REM + 1 + i - 1, REM + 1 + i, 0)
            b.clear(REM + 1)
            b.copy(X + 1 + p, REM + 1, 0)
            b.clear(qd)
            b.set(flag, 1)

            def paso():
                b.clear(flag)
                b.clear(menor)
                b.clear(mayor)
                digitos.comparar(b, REM, Y, menor, mayor, work, d=D16)
                def ge():
                    digitos.restar(b, REM, Y, TT, work, d=D16)
                    self._copia_tira(REM, TT, span)
                    b.add(qd, 1)
                    self._eqc(qd, 10, f10)
                    self._if0(f10, lambda: b.set(flag, 1))
                self._if0(menor, ge)
            b.while_(flag, paso)
            b.clear(QMAG + 1 + p)
            b.copy(qd, QMAG + 1 + p, 0)
            if p >= D12:
                self._if(qd, lambda: b.set(overflow, 1))
            b.clear(qd)
        sat = self.A('DIV_SAT')
        b.clear(sat)
        self._if(overflow, lambda: b.set(sat, 1))
        for i in range(D12, D16):
            self._if(QMAG + 1 + i, lambda: b.set(sat, 1))
        b.clear(dst)
        def normal():
            for i in range(D12):
                b.clear(dst + 1 + i)
                b.copy(QMAG + 1 + i, dst + 1 + i, 0)
        def saturado():
            for i in range(D12):
                b.clear(dst + 1 + i)
                b.set(dst + 1 + i, 9)
        self._if0(sat, normal)
        self._if(sat, saturado)
        b.clear(sat)

    # -- transformacion BBox*Matrix y colocacion en Rect --------------------
    def _transformar_bbox(self):
        b = self.b
        work = self.work
        minx, maxx, miny, maxy = self.aux
        tx, ty, ac, ad = self.tmpx, self.tmpy, self.div[0], self.div[1]
        coords = ((self.bbox[0], self.bbox[1]),
                  (self.bbox[2], self.bbox[1]),
                  (self.bbox[2], self.bbox[3]),
                  (self.bbox[0], self.bbox[3]))
        ma, mb, mc, md, me, mf = self.mat
        for idx, (bx, by) in enumerate(coords):
            digitos.multiplicar(b, ma, bx, tx, work, d=D12, f=F12)
            digitos.multiplicar(b, mc, by, ty, work, d=D12, f=F12)
            digitos.sumar(b, tx, ty, ac, work, d=D12)
            digitos.sumar(b, ac, me, tx, work, d=D12)
            digitos.multiplicar(b, mb, bx, ty, work, d=D12, f=F12)
            digitos.multiplicar(b, md, by, ac, work, d=D12, f=F12)
            digitos.sumar(b, ty, ac, ad, work, d=D12)
            digitos.sumar(b, ad, mf, ty, work, d=D12)
            if idx == 0:
                self._copia_tira(minx, tx)
                self._copia_tira(maxx, tx)
                self._copia_tira(miny, ty)
                self._copia_tira(maxy, ty)
            else:
                fm = self.A('T_MEN')
                fy = self.A('T_MAY')
                for valor, mn, mx in ((tx, minx, maxx), (ty, miny, maxy)):
                    b.clear(fm); b.clear(fy)
                    digitos.comparar(b, valor, mn, fm, fy, work, d=D12)
                    self._if(fm, lambda mn=mn, valor=valor:
                             self._copia_tira(mn, valor))
                    b.clear(fm); b.clear(fy)
                    digitos.comparar(b, valor, mx, fm, fy, work, d=D12)
                    self._if(fy, lambda mx=mx, valor=valor:
                             self._copia_tira(mx, valor))
        # bbox = [tx0, ty0, tw, th]
        digitos.restar(b, maxx, minx, tx, work, d=D12)
        digitos.restar(b, maxy, miny, ty, work, d=D12)
        self._copia_tira(self.bbox[0], minx)
        self._copia_tira(self.bbox[1], miny)
        self._copia_tira(self.bbox[2], tx)
        self._copia_tira(self.bbox[3], ty)
        cero = self.A('BB_Z')
        mal = self.A('BBOX_MAL')
        b.clear(mal)
        digitos.es_cero(b, tx, cero, work, d=D12)
        b.copy(cero, mal, 0)
        digitos.es_cero(b, ty, cero, work, d=D12)
        b.copy(cero, mal, 0)
        b.if_nonzero(mal, lambda: b.set(mal, 1), self._t1)

    def _colocar(self):
        b = self.b
        work = self.work
        self._transformar_bbox()
        mal = self.A('BBOX_MAL')
        listo = self.A('LISTO')
        b.clear(listo)
        b.clear(self.A('CLIP_OK'))
        rw, rh = self.aux[2], self.aux[3]
        SX, SY = self.aux[0], self.aux[1]
        tx, ty = self.tmpx, self.tmpy
        digitos.restar(b, self.rect[2], self.rect[0], rw, work, d=D12)
        digitos.restar(b, self.rect[3], self.rect[1], rh, work, d=D12)
        self._dividir_tiras(SX, rw, self.bbox[2])
        self._dividir_tiras(SY, rh, self.bbox[3])
        for i, esc in ((0, SX), (1, SX), (2, SY), (3, SY)):
            digitos.multiplicar(b, esc, self.mat[i], tx, work, d=D12, f=F12)
            self._copia_tira(self.mat[i], tx)
        digitos.restar(b, self.mat[4], self.bbox[0], tx, work, d=D12)
        digitos.multiplicar(b, SX, tx, ty, work, d=D12, f=F12)
        digitos.sumar(b, ty, self.rect[0], tx, work, d=D12)
        self._copia_tira(self.mat[4], tx)
        digitos.restar(b, self.mat[5], self.bbox[1], tx, work, d=D12)
        digitos.multiplicar(b, SY, tx, ty, work, d=D12, f=F12)
        digitos.sumar(b, ty, self.rect[1], tx, work, d=D12)
        self._copia_tira(self.mat[5], tx)
        dop = self.cfg.get('d_op')
        if dop:
            for k in range(6):
                dst = int(dop[k])
                src = self.mat[5 - k]
                for i in range(SPAN12):
                    b.clear(dst + i)
                    b.copy(src + i, dst + i, 0)
        # clip en pixeles: muestreo central, Y pantalla = Hpx - y*SCALEY
        x0c, y0c, x1c, y1c = (self.A('CX0'), self.A('CY0'),
                              self.A('CX1'), self.A('CY1'))
        tx0 = tx
        def pix(tira, escala, maxcell, sign_c, mag_c, out_c):
            digitos.multiplicar(b, tira, escala, tx0, work, d=D12, f=F12)
            digitos.a_pixel(b, tx0, sign_c, mag_c, work, d=D12, f=F12)
            # signo -> 0
            b.clear(self._t1)
            b.copy(sign_c, self._t1, 0)
            self._if(self._t1, lambda: b.clear(mag_c))
            # clamp a maxcell
            b.clear(self._t1); b.clear(self._t2); b.clear(self._t3)
            b.lt(maxcell, mag_c, self._t3, self._t1, self._t2,
                 self._t4, scratch=0)
            b.if_(self._t3, lambda: (b.clear(mag_c),
                                     b.copy(maxcell, mag_c, 0)))
            self._cp(out_c, mag_c)
        px0 = self.A('PX0_T'); px1 = self.A('PX1_T')
        pyb = self.A('PYB_T'); pyt = self.A('PYT_T')
        pix(self.rect[0], self.cfg['d_scalex'], self.cfg['wpx'],
            self.A('PX_S'), self.A('PX_M'), px0)
        pix(self.rect[2], self.cfg['d_scalex'], self.cfg['wpx'],
            self.A('PX_S'), self.A('PX_M'), px1)
        pix(self.rect[1], self.cfg['d_scaley'], self.cfg['hpx'],
            self.A('PY_S'), self.A('PY_M'), pyb)
        pix(self.rect[3], self.cfg['d_scaley'], self.cfg['hpx'],
            self.A('PY_S'), self.A('PY_M'), pyt)
        self._cp(x0c, px0)
        self._cp(x1c, px1)
        b.clear(y0c); b.copy(self.cfg['hpx'], y0c, 0)
        b.sub_cell(y0c, pyt, self._t1)
        b.clear(y1c); b.copy(self.cfg['hpx'], y1c, 0)
        b.sub_cell(y1c, pyb, self._t1)
        f1 = self.A('CL_A'); f2 = self.A('CL_B')
        f3 = self.A('CL_C'); f4 = self.A('CL_D')
        b.clear(f1); b.clear(f2); b.clear(f3); b.clear(f4)
        b.clear(self._t1); b.clear(self._t2)
        b.lt(x0c, x1c, f1, self._t1, self._t2, self.A('CL_T'), scratch=0)
        b.clear(self._t1); b.clear(self._t2)
        b.lt(y0c, y1c, f2, self._t1, self._t2, self.A('CL_T'), scratch=0)
        self._and(f1, f2, f3)
        self._not(mal, f4)
        self._and(f3, f4, f4)
        def ok():
            b.set(listo, 1)
            b.set(self.A('CLIP_OK'), 1)
        self._if(f4, ok)

    def emitir_colocacion_valores(self, rect, bbox, matriz):
        """Emite BF que carga valores Python y ejecuta colocacion/clip.

        Solo pruebas/instantaneas; en produccion se leen del PDF en runtime.
        """
        b = self.b
        for i in range(4):
            digitos.poner(b, self.rect[i], rect[i], d=D12, f=F12)
            digitos.poner(b, self.bbox[i], bbox[i], d=D12, f=F12)
        for i in range(6):
            digitos.poner(b, self.mat[i], matriz[i], d=D12, f=F12)
        self._colocar()

    # -- lectura de claves y valores PDF en runtime -------------------------
    def _buscar_clave(self, pos_in, parada, clave, out_pos, out_found,
                      max_intentos=16):
        pars = self.pars
        c = pars.c
        b = self.b
        cur = self.nom('BK_CUR'); pos = self.nom('BK_POS')
        found = self.nom('BK_FOUND'); byte = self.nom('BK_BYTE')
        delim = self.nom('BK_DELIM'); go = self.nom('BK_GO')
        cnt = self.nom('BK_CNT'); z = self.nom('BK_Z')
        b.clear(c[cur]); b.copy(c[pos_in], c[cur], 0)
        b.clear(c[out_found]); b.clear(c[out_pos])
        b.clear(c[cnt]); b.set(c[cnt], max_intentos)
        b.set(c[go], 1)

        def paso():
            b.clear(c[go])
            pars.scan_key(cur, clave, parada, pos, found)
            def con_found():
                pars.leer_pdf(pos, byte)
                pars._es_delim(byte, delim)
                def aceptar():
                    b.clear(c[out_found]); b.copy(c[found], c[out_found], 0)
                    b.clear(c[out_pos]); b.copy(c[pos], c[out_pos], 0)
                    b.clear(c[go])
                pars.si(delim, aceptar)
                pars.es_cero(delim, z)
                def no_delim():
                    b.clear(c[cur]); b.copy(c[pos], c[cur], 0)
                    b.sub(c[cnt], 1)
                    pars.es_cero(cnt, z)
                    self._if0(c[z], lambda: b.set(c[go], 1))
                pars.si(z, no_delim)
            pars.si(found, con_found)
        b.while_(c[go], paso)

    def _leer_nombre_en(self, pos_cell, len_name, hash_name, ok_name):
        """Lee `/Nombre` (pos avanza tras el nombre) y deja len/hash/ok."""
        pars = self.pars
        c = pars.c
        b = self.b
        byte = self.nom('LN_BYTE')
        b.clear(c[ok_name]); b.clear(c[len_name]); b.clear(c[hash_name])
        pars.saltar_ws(pos_cell)
        pars.leer_pdf(pos_cell, byte)
        pars.igual(byte, 47, ok_name)
        def barra():
            b.add(c[pos_cell], 1)
            pars.consumir_nombre_sin_slash(pos_cell, len_name, hash_name,
                                           ok_name)
        pars.si(ok_name, barra)

    def _leer_cadena_v(self, pos_cell, len_name, hash_name, ok_name):
        """Lee una cadena literal `(...)` para `/V`; hash polinomico simple."""
        pars = self.pars
        c = pars.c
        b = self.b
        byte = self.nom('LV_BYTE')
        go = self.nom('LV_GO'); cnt = self.nom('LV_CNT')
        acc = self.nom('LV_ACC'); tmp = self.nom('LV_TMP')
        esc = self.nom('LV_ESC'); cerr = self.nom('LV_CERR')
        b.clear(c[ok_name]); b.clear(c[len_name]); b.clear(c[hash_name])
        pars.saltar_ws(pos_cell)
        pars.leer_pdf(pos_cell, byte)
        pars.igual(byte, 40, ok_name)
        pars.poner(self.nom('LV_T31'), 31)

        def paren():
            b.add(c[pos_cell], 1)
            b.clear(c[go]); b.set(c[go], 1)
            b.clear(c[cnt]); b.set(c[cnt], 64)

            def cuerpo():
                b.clear(c[esc]); b.clear(c[cerr])
                pars.leer_pdf(pos_cell, byte)
                b.add(c[pos_cell], 1)
                # backslash: se lee y hashea el byte siguiente tal cual
                pars.igual(byte, 92, esc)
                def con_escape():
                    pars.leer_pdf(pos_cell, byte)
                    b.add(c[pos_cell], 1)
                    b.clear(c[esc])
                pars.si(esc, con_escape)
                pars.igual(byte, 41, cerr)
                def cierra():
                    b.clear(c[go])
                pars.si(cerr, cierra)
                pars.es_cero(esc, self.nom('LV_NESC'))
                pars.es_cero(cerr, self.nom('LV_NCERR'))
                pars.menor(len_name, self.nom('LV_T31'), self.nom('LV_OK'))
                pars.y(self.nom('LV_NESC'), self.nom('LV_NCERR'),
                       self.nom('LV_H1'))
                pars.y(self.nom('LV_H1'), self.nom('LV_OK'), self.nom('LV_H'))
                def hashea():
                    pars._hash_paso(hash_name, acc, tmp, byte)
                    b.add(c[len_name], 1)
                pars.si(self.nom('LV_H'), hashea)
                b.sub(c[cnt], 1)
                pars.es_cero(cnt, self.nom('LV_C0'))
                pars.si(self.nom('LV_C0'), lambda: b.clear(c[go]))
            b.while_(c[go], cuerpo)
        pars.si(ok_name, paren)

    def _resolver_estado_ap(self, dict_pos_name, out_stream_off, out_ok):
        """Elige estado en el diccionario de estados que empieza en dict_pos."""
        pars = self.pars
        c = pars.c
        b = self.b
        pos = self.nom('ES_POS'); byte = self.nom('ES_BYTE')
        klen = self.nom('ES_KLEN'); khas = self.nom('ES_KHAS')
        voff = self.nom('ES_VOFF'); vok = self.nom('ES_VOK')
        rn = self.nom('ES_NUM'); rok = self.nom('ES_ROK')
        first_off = self.nom('ES_FIRST'); first_ok = self.nom('ES_FIRSTOK')
        off_off = self.nom('ES_OFFOFF'); off_ok = self.nom('ES_OFFOK')
        sel_off = self.nom('ES_SELOFF'); sel_ok = self.nom('ES_SELOK')
        tlen = self.nom('ES_TLEN'); thas = self.nom('ES_THAS')
        cnt = self.nom('ES_CNT'); go = self.nom('ES_GO')
        fin = self.nom('ES_FIN'); slash = self.nom('ES_SLASH')
        eq1 = self.nom('ES_EQ1'); eq2 = self.nom('ES_EQ2'); eq = self.nom('ES_EQ')
        o1 = self.nom('ES_O1'); o2 = self.nom('ES_O2'); oeq = self.nom('ES_OEQ')
        z1 = self.nom('ES_Z1'); dig = self.nom('ES_DIG')
        # objetivo: AS si ok, si no V si len>0, si no Off
        b.clear(c[tlen]); b.clear(c[thas])
        b.set(c[tlen], 3); b.set(c[thas], HASH_OFF)
        def con_as():
            b.clear(c[tlen]); b.copy(c[self.nom('AS_LEN')], c[tlen], 0)
            b.clear(c[thas]); b.copy(c[self.nom('AS_HASH')], c[thas], 0)
        def mira_v():
            pars.es_cero(self.nom('V_LEN'), z1)
            def hay_v():
                b.clear(c[tlen]); b.copy(c[self.nom('V_LEN')], c[tlen], 0)
                b.clear(c[thas]); b.copy(c[self.nom('V_HASH')], c[thas], 0)
            self._if0(c[z1], hay_v)
        self._if(c[self.nom('AS_OK')], con_as)
        pars.es_cero(self.nom('AS_OK'), z1)
        self._if(c[z1], mira_v)
        # pos = dict_pos + 2
        b.clear(c[pos]); b.copy(c[dict_pos_name], c[pos], 0)
        b.add(c[pos], 2)
        b.clear(c[first_ok]); b.clear(c[off_ok]); b.clear(c[sel_ok])
        b.clear(c[first_off]); b.clear(c[off_off]); b.clear(c[sel_off])
        b.clear(c[cnt]); b.set(c[cnt], 64)
        b.set(c[go], 1)

        def guarda(dst_off, dst_ok):
            b.clear(c[dst_off]); b.copy(c[voff], c[dst_off], 0)
            b.set(c[dst_ok], 1)

        def paso():
            b.clear(c[go])
            b.clear(c[fin]); b.clear(c[slash])
            pars.saltar_ws(pos)
            pars.leer_pdf(pos, byte)
            pars.igual(byte, 62, fin)
            pars.igual(byte, 47, slash)
            def rama_slash():
                b.add(c[pos], 1)
                pars.consumir_nombre_sin_slash(pos, klen, khas,
                                               self.nom('ES_NOK'))
                pars.saltar_ws(pos)
                pars.leer_pdf(pos, byte)
                pars.es_digito(byte, dig)
                def rama_dig():
                    pars.parsear_ref(pos, rn, rok)
                    b.clear(c[vok])
                    def con_ref():
                        pars.buscar_off(rn, voff, vok)
                        def con_off():
                            # first
                            self._if0(c[first_ok],
                                      lambda: guarda(first_off, first_ok))
                            # coincide con objetivo
                            pars.celdas_iguales(klen, tlen, eq1)
                            pars.celdas_iguales(khas, thas, eq2)
                            pars.y(eq1, eq2, eq)
                            def acierta():
                                guarda(sel_off, sel_ok)
                                b.set(c[fin], 1)
                            pars.si(eq, acierta)
                            # coincide con Off
                            pars.igual(klen, 3, o1)
                            pars.es_cero(eq, z1)
                            # comparar hash con constante Off
                            self._eq_const64(c[khas], HASH_OFF, c[o2])
                            pars.y(o1, o2, oeq)
                            pars.si(oeq, lambda: guarda(off_off, off_ok))
                        pars.si(vok, con_off)
                    pars.si(rok, con_ref)
                pars.si(dig, rama_dig)
            pars.si(slash, rama_slash)
            # si ni '>' ni '/', avanzar 1
            pars.es_cero(fin, z1)
            def no_fin():
                pars.es_cero(slash, self.nom('ES_NOSL'))
                self._if0(c[self.nom('ES_NOSL')],
                          lambda: b.add(c[pos], 1))
            pars.si(z1, no_fin)
            # seguir si no fin y no sel OK y cnt > 0
            b.sub(c[cnt], 1)
            pars.es_cero(cnt, z1)
            def fin_cuenta():
                b.set(c[fin], 1)
            pars.si(z1, fin_cuenta)
            def seguir():
                b.set(c[go], 1)
            pars.es_cero(fin, z1)
            pars.es_cero(sel_ok, self.nom('ES_NOSEL'))
            pars.y(z1, self.nom('ES_NOSEL'), self.nom('ES_COND'))
            pars.si(self.nom('ES_COND'), seguir)
        b.while_(c[go], paso)
        # resultado: sel_off si sel_ok; si no off_off si off_ok; si no first
        b.clear(c[out_ok]); b.clear(c[out_stream_off])
        def elige(off_c, ok_c):
            def coge():
                b.clear(c[out_stream_off])
                b.copy(c[off_c], c[out_stream_off], 0)
                b.set(c[out_ok], 1)
            self._if(c[ok_c], coge)
        elige(sel_off, sel_ok)
        def si_no_sel():
            elige(off_off, off_ok)
            def si_tampoco():
                elige(first_off, first_ok)
            self._if0(c[off_ok], si_tampoco)
        self._if0(c[sel_ok], si_no_sel)

    def _procesar_ap(self, ap_pos_name, out_stream_off, out_stream_num, out_ok):
        pars = self.pars
        c = pars.c
        b = self.b
        pos = self.nom('AP_POS'); found = self.nom('AP_FOUND')
        byte = self.nom('AP_BYTE'); rn = self.nom('AP_NUM')
        rok = self.nom('AP_ROK'); off = self.nom('AP_OFF')
        ok = self.nom('AP_OK'); dpos = self.nom('AP_DPOS')
        dig = self.nom('AP_DIG'); lt = self.nom('AP_LT'); z = self.nom('AP_Z')
        b.clear(c[out_ok]); b.clear(c[out_stream_off]); b.clear(c[out_stream_num])
        for clave in self.ap_orden:
            def prueba():
                self._buscar_clave(ap_pos_name, b'endobj',
                                   ('/' + clave).encode(), pos, found)
                def hay():
                    pars.saltar_ws(pos)
                    pars.leer_pdf(pos, byte)
                    pars.es_digito(byte, dig)
                    pars.igual(byte, 60, lt)
                    def es_dig():
                        pars.parsear_ref(pos, rn, rok)
                        def si_ref():
                            pars.buscar_off(rn, off, ok)
                            def si_off():
                                b.clear(c[out_stream_off])
                                b.copy(c[off], c[out_stream_off], 0)
                                b.clear(c[out_stream_num])
                                b.copy(c[rn], c[out_stream_num], 0)
                                b.set(c[out_ok], 1)
                            pars.si(ok, si_off)
                        pars.si(rok, si_ref)
                    pars.si(dig, es_dig)
                    def es_dict():
                        b.clear(c[dpos]); b.copy(c[pos], c[dpos], 0)
                        self._resolver_estado_ap(dpos, out_stream_off,
                                                 out_ok)
                    pars.si(lt, es_dict)
                pars.si(found, hay)
            pars.es_cero(out_ok, z)
            pars.si(z, prueba)

    def _extraer_bit(self, flags_name, bit, out_name):
        """out = ((flags >> bit) & 1) como celda 0/1."""
        b = self.b
        work = self.work
        tira, q, q2, prod, mod = (self.tmpx, self.tmpy, self.div[0],
                                  self.div[1], self.div[2])
        digitos.de_entero(b, self.pars.c[flags_name], tira, work,
                          d=D12, f=F12)
        digitos.dividir_entero(b, tira, 1 << bit, q, work, d=D12)
        digitos.dividir_entero(b, q, 2, q2, work, d=D12)
        digitos.multiplicar_entero(b, q2, 2, prod, work, d=D12)
        self._cero_tira(mod)
        digitos.restar(b, q, prod, mod, work, d=D12)
        s = self.A('BIT_S'); m = self.A('BIT_M')
        digitos.a_entero(b, mod, s, m, work, d=D12, f=F12, modo='trunc')
        self._cp(self.pars.c[self.nom(out_name)], m)

    def _preparar_form_ap(self, stream_off_name, form_res_name, form_len_name,
                          out_ok):
        pars = self.pars
        c = pars.c
        b = self.b
        pos = self.nom('FM_POS'); found = self.nom('FM_FOUND')
        byte = self.nom('FM_BYTE'); ok = self.nom('FM_OK')
        ss = self.nom('FM_S'); sm = self.nom('FM_M')
        sub_ok = self.nom('FM_SUBOK')
        b.clear(c[out_ok]); b.clear(c[form_res_name]); b.clear(c[form_len_name])
        b.clear(c[sub_ok])
        for i, v in enumerate((0, 0, 1, 1)):
            digitos.poner(b, self.bbox[i], v, d=D12, f=F12)
        for i, v in enumerate((1, 0, 0, 1, 0, 0)):
            digitos.poner(b, self.mat[i], v, d=D12, f=F12)
        # /Subtype /Form
        self._buscar_clave(stream_off_name, b'stream', b'/Subtype', pos, found)
        def hay_sub():
            self._leer_nombre_en(pos, self.nom('FM_SLEN'),
                                 self.nom('FM_SHASH'), self.nom('FM_SNOK'))
            pars.igual(self.nom('FM_SLEN'), 4, self.nom('FM_SE1'))
            self._eq_const64(c[self.nom('FM_SHASH')], HASH_FORM,
                             c[self.nom('FM_SE2')])
            pars.y(self.nom('FM_SE1'), self.nom('FM_SE2'), self.nom('FM_SEQ'))
            pars.si(self.nom('FM_SEQ'), lambda: b.set(c[sub_ok], 1))
        pars.si(found, hay_sub)
        # /BBox
        self._buscar_clave(stream_off_name, b'stream', b'/BBox', pos, found)
        def hay_bbox():
            pars.saltar_ws(pos)
            pars.leer_pdf(pos, byte)
            pars.igual(byte, 91, self.nom('FM_BB'))
            def corchete():
                b.add(c[pos], 1)
                for i in range(4):
                    pars.leer_num_fijo(pos, ss, sm, ok)
                    self._q88_a_tira(ss, sm, self.bbox[i])
            pars.si(self.nom('FM_BB'), corchete)
        pars.si(found, hay_bbox)
        # /Matrix
        self._buscar_clave(stream_off_name, b'stream', b'/Matrix', pos, found)
        def hay_mat():
            pars.saltar_ws(pos)
            pars.leer_pdf(pos, byte)
            pars.igual(byte, 91, self.nom('FM_MB'))
            def corchete():
                b.add(c[pos], 1)
                for i in range(6):
                    pars.leer_num_fijo(pos, ss, sm, ok)
                    self._q88_a_tira(ss, sm, self.mat[i])
            pars.si(self.nom('FM_MB'), corchete)
        pars.si(found, hay_mat)
        # /Resources
        self._buscar_clave(stream_off_name, b'stream', b'/Resources', pos, found)
        def hay_res():
            pars.resolver_valor_dict(pos, form_res_name, ok)
        pars.si(found, hay_res)
        # /OC del Form: si la capa esta oculta no se pinta el /AP
        self._buscar_clave(stream_off_name, b'stream', b'/OC', pos, found)
        def hay_oc():
            pars.saltar_ws(pos)
            num_oc = self.nom('FM_OCNUM'); ok_oc = self.nom('FM_OCOK')
            off_oc = self.nom('FM_OCOFF'); ok_off = self.nom('FM_OCOFFOK')
            vis_oc = self.nom('FM_OCVIS'); z_oc = self.nom('FM_OCZ')
            b.clear(c[num_oc]); b.clear(c[ok_oc])
            pars.parsear_ref(pos, num_oc, ok_oc)
            def es_ref():
                pars.buscar_off(num_oc, off_oc, ok_off)
                def hay_off():
                    pars.emitir_ocg_vis_objeto(off_oc, vis_oc)
                    pars.es_cero(vis_oc, z_oc)
                    def oculto():
                        b.clear(c[sub_ok])
                    pars.si(z_oc, oculto)
                pars.si(ok_off, hay_off)
            pars.si(ok_oc, es_ref)
        pars.si(found, hay_oc)
        # cargar el stream en FORM_CONTENT_BASE + 0
        b.clear(pars.c['FORM_OFF'])
        b.copy(c[stream_off_name], pars.c['FORM_OFF'], 0)
        b.clear(pars.c['FORM_DSTOFF'])
        pars.cargar_form_stream(max_len=int(self.cfg['form_content_max']))
        # out_ok = sub_ok && ST_OK && FORM_LEN > 0
        b.clear(c[form_len_name])
        b.copy(pars.c['FORM_LEN'], c[form_len_name], 0)
        f1 = self.nom('FM_C1'); f2 = self.nom('FM_C2'); f3 = self.nom('FM_C3')
        b.clear(c[f1]); b.copy(c[sub_ok], c[f1], 0)
        b.clear(c[f2]); b.copy(pars.c['ST_OK'], c[f2], 0)
        self._and(c[f1], c[f2], c[f1])
        pars.es_cero(form_len_name, self.nom('FM_L0'))
        self._not(c[self.nom('FM_L0')], c[f2])
        self._and(c[f1], c[f2], c[f3])
        b.clear(c[out_ok]); b.copy(c[f3], c[out_ok], 0)

    # -- procesado de la anotacion actual ----------------------------------
    def emitir_procesar_actual(self, al_preparar=None):
        """Procesa la anotacion actual (celdas ANOT_*) y lanza al_preparar."""
        pars = self.pars
        assert pars is not None
        c = pars.c
        b = self.b
        off = self.nom('OFF')
        pos = self.nom('PR_POS'); found = self.nom('PR_FOUND')
        byte = self.nom('PR_BYTE')
        ss = self.nom('PR_S'); sm = self.nom('PR_M'); ok = self.nom('PR_OK')
        b.clear(c[self.nom('LISTO')])
        # /Subtype: descartar Popup
        sub = self.nom('PR_SUBOK')
        b.set(c[sub], 1)
        self._buscar_clave(off, b'endobj', b'/Subtype', pos, found)
        def hay_sub():
            self._leer_nombre_en(pos, self.nom('PR_SLEN'),
                                 self.nom('PR_SHASH'), self.nom('PR_SNOK'))
            pars.igual(self.nom('PR_SLEN'), 5, self.nom('PR_P1'))
            self._eq_const64(c[self.nom('PR_SHASH')], HASH_POPUP,
                             c[self.nom('PR_P2')])
            pars.y(self.nom('PR_P1'), self.nom('PR_P2'), self.nom('PR_ES_POP'))
            def es_pop():
                b.clear(c[sub])
            pars.si(self.nom('PR_ES_POP'), es_pop)
        pars.si(found, hay_sub)

        def cuerpo():
            # /F
            flags = self.nom('FLAGS')
            b.clear(c[flags])
            self._buscar_clave(off, b'endobj', b'/F', pos, found)
            def hay_f():
                pars.leer_entero(pos, flags, self.nom('PR_FOK'))
            pars.si(found, hay_f)
            # visibilidad
            vis = self.nom('VISIBLE'); b.set(c[vis], 0)
            bits = {}
            for bit, nombre in ((0, 'BIT0'), (1, 'BIT1'), (3, 'BIT3'),
                                (4, 'BIT4')):
                bc = self.nom(nombre)
                b.clear(c[bc])
                self._extraer_bit(flags, bit, nombre)
                bits[bit] = bc
            # visible = !(bit0 || bit1); pantalla: && !bit4; impresion: && bit3
            h1 = self.nom('VIS_H1'); h2 = self.nom('VIS_H2')
            self._or(c[bits[0]], c[bits[1]], c[h1])
            self._not(c[h1], c[h2])
            if self.modo == MODO_PANTALLA:
                self._or(c[bits[4]], c[h1], c[self.nom('VIS_X')])
                self._not(c[self.nom('VIS_X')], c[self.nom('VIS_Y')])
                self._and(c[h2], c[self.nom('VIS_Y')], c[vis])
            else:
                self._and(c[h2], c[bits[3]], c[vis])
            # /Rect
            self._buscar_clave(off, b'endobj', b'/Rect', pos, found)
            rect_ok = self.nom('RECT_OK'); b.clear(c[rect_ok])
            def hay_rect():
                pars.saltar_ws(pos)
                pars.leer_pdf(pos, byte)
                pars.igual(byte, 91, self.nom('PR_RB'))
                def corchete():
                    b.add(c[pos], 1)
                    for i in range(4):
                        pars.leer_num_fijo(pos, ss, sm, ok)
                        self._q88_a_tira(ss, sm, self.rect[i])
                    b.set(c[rect_ok], 1)
                    fm = self.nom('R_MEN'); fy = self.nom('R_MAY')
                    for ai, bi in ((0, 2), (1, 3)):
                        b.clear(c[fm]); b.clear(c[fy])
                        digitos.comparar(b, self.rect[ai], self.rect[bi],
                                         c[fm], c[fy], self.work, d=D12)
                        def swap():
                            self._copia_tira(self.tmpx, self.rect[ai])
                            self._copia_tira(self.rect[ai], self.rect[bi])
                            self._copia_tira(self.rect[bi], self.tmpx)
                        self._if(c[fm], swap)
                pars.si(self.nom('PR_RB'), corchete)
            pars.si(found, hay_rect)
            # /AS
            as_ok = self.nom('AS_OK')
            b.clear(c[as_ok]); b.clear(c[self.nom('AS_LEN')])
            b.clear(c[self.nom('AS_HASH')])
            self._buscar_clave(off, b'endobj', b'/AS', pos, found)
            pars.si(found, lambda: self._leer_nombre_en(
                pos, self.nom('AS_LEN'), self.nom('AS_HASH'), as_ok))
            # /V
            v_ok = self.nom('V_OK')
            b.clear(c[v_ok]); b.clear(c[self.nom('V_LEN')])
            b.clear(c[self.nom('V_HASH')])
            self._buscar_clave(off, b'endobj', b'/V', pos, found)
            def hay_v():
                pars.saltar_ws(pos)
                pars.leer_pdf(pos, byte)
                pars.igual(byte, 47, self.nom('V_BARRA'))
                pars.igual(byte, 40, self.nom('V_PAREN'))
                pars.si(self.nom('V_BARRA'), lambda: self._leer_nombre_en(
                    pos, self.nom('V_LEN'), self.nom('V_HASH'), v_ok))
                pars.si(self.nom('V_PAREN'), lambda: self._leer_cadena_v(
                    pos, self.nom('V_LEN'), self.nom('V_HASH'), v_ok))
            pars.si(found, hay_v)
            # /AP
            self._buscar_clave(off, b'endobj', b'/AP', pos, found)
            ap_off = self.nom('AP_OFF_POS'); ap_ok = self.nom('AP_DICT_OK')
            b.clear(c[ap_ok])
            pars.si(found, lambda: pars.resolver_valor_dict(pos, ap_off, ap_ok))
            stream_off = self.nom('STREAM_OFF')
            stream_num = self.nom('STREAM_NUM')
            ap_sel = self.nom('AP_SEL_OK')
            b.clear(c[ap_sel])
            def con_ap():
                self._procesar_ap(ap_off, stream_off, stream_num, ap_sel)
            self._if(c[ap_ok], con_ap)
            form_res = self.nom('FORM_RES')
            form_len = self.nom('FORM_LEN_AP')
            form_ok = self.nom('FORM_AP_OK')
            cond = self.nom('PR_COND')
            self._and(c[vis], c[rect_ok], c[cond])
            self._and(c[cond], c[ap_sel], c[cond])
            def todo_ok():
                self._preparar_form_ap(stream_off, form_res, form_len, form_ok)
                self._colocar()
                l = self.nom('LISTO')
                chk = self.nom('PR_CHK')
                self._and(c[form_ok], c[l], c[chk])
                b.clear(c[l]); b.copy(c[chk], c[l], 0)
                if al_preparar is not None:
                    self._if(c[l], al_preparar)
            self._if(c[cond], todo_ok)
        self._if(c[sub], cuerpo)

    # -- escaner de /Annots -------------------------------------------------
    def _inicializar_anots(self):
        pars = self.pars
        c = pars.c
        b = self.b
        pos = self.nom('IN_POS'); found = self.nom('IN_FOUND')
        byte = self.nom('IN_BYTE'); arr = self.nom('ARR_POS')
        arr_ok = self.nom('ARR_OK'); page = self.nom('PAGE_OFF')
        b.clear(c[arr_ok]); b.clear(c[arr]); b.clear(c[arr])
        b.clear(c[page]); b.copy(c['PAGEOFF'], c[page], 0)
        pars.scan_key(page, b'/Annots', b'endobj', pos, found)
        def hay():
            pars.saltar_ws(pos)
            pars.leer_pdf(pos, byte)
            pars.igual(byte, 91, self.nom('IN_ARR'))
            pars.es_digito(byte, self.nom('IN_DIG'))
            def directo():
                b.clear(c[arr]); b.copy(c[pos], c[arr], 0)
                b.add(c[arr], 1)
                b.set(c[arr_ok], 1)
            def ref():
                rn = self.nom('IN_RNUM'); rok = self.nom('IN_ROK')
                roff = self.nom('IN_ROFF'); offok = self.nom('IN_OFFOK')
                pars.parsear_ref(pos, rn, rok)
                def ok_ref():
                    pars.buscar_off(rn, roff, offok)
                    def off_ok():
                        b.clear(c[pos]); b.copy(c[roff], c[pos], 0)
                        pars.saltar_ws(pos)
                        pars.leer_pdf(pos, byte)
                        pars.igual(byte, 91, self.nom('IN_ARR2'))
                        def ok2():
                            b.clear(c[arr]); b.copy(c[pos], c[arr], 0)
                            b.add(c[arr], 1)
                            b.set(c[arr_ok], 1)
                        pars.si(self.nom('IN_ARR2'), ok2)
                    pars.si(offok, off_ok)
                pars.si(rok, ok_ref)
            pars.si(self.nom('IN_ARR'), directo)
            pars.si(self.nom('IN_DIG'), ref)
        pars.si(found, hay)
        sp = self.nom('SCAN_POS')
        b.clear(c[sp])
        b.clear(self._t1); b.copy(c[arr_ok], self._t1, 0)
        def hay_arr():
            b.copy(c[arr], c[sp], 0)
        self._if(self._t1, hay_arr)
        pres = self.nom('PRESUP')
        b.clear(c[pres]); b.set(c[pres], self.presupuesto)
        b.clear(c[self.nom('SCAN_DONE')])
        b.clear(c[self.nom('HAY')])

    def _saltar_dict_inline(self, pos):
        """Avanza pos tras un diccionario `<<...>>` directo (anidado)."""
        pars = self.pars
        c = pars.c
        b = self.b
        byte = self.nom('SK_BYTE')
        prof = self.nom('SK_PROF'); go = self.nom('SK_GO')
        cnt = self.nom('SK_CNT'); z = self.nom('SK_Z')
        lt = self.nom('SK_LT'); gt = self.nom('SK_GT')
        b.add(c[pos], 2)       # tras el '<<' inicial
        b.clear(c[prof]); b.set(c[prof], 1)
        b.set(c[go], 1); b.clear(c[cnt]); b.set(c[cnt], 512)

        def paso():
            b.clear(c[go])
            pars.leer_pdf(pos, byte)
            pars.igual(byte, 60, lt)
            pars.igual(byte, 62, gt)
            def suma():
                b.add(c[prof], 1)
                b.add(c[pos], 1)
            def resta():
                b.sub(c[prof], 1)
                b.add(c[pos], 1)
                pars.es_cero(prof, z)
            pars.si(lt, suma)
            pars.si(gt, resta)
            # si no es '<' ni '>', avanzar
            pars.es_cero(lt, z)
            pars.es_cero(gt, self.nom('SK_ZG'))
            pars.es_cero(prof, self.nom('SK_ZP'))
            pars.y(z, self.nom('SK_ZG'), self.nom('SK_Y'))
            pars.y(self.nom('SK_Y'), self.nom('SK_ZP'), self.nom('SK_Y2'))
            pars.si(self.nom('SK_Y2'), lambda: b.add(c[pos], 1))
            # seguir si prof>0 y cnt>1
            b.sub(c[cnt], 1)
            pars.es_cero(cnt, self.nom('SK_C0'))
            pars.es_cero(prof, z)
            pars.y(z, self.nom('SK_C0'), self.nom('SK_FIN'))
            pars.no(self.nom('SK_FIN'), self.nom('SK_SEG'))
            pars.si(self.nom('SK_SEG'), lambda: b.set(c[go], 1))
        b.while_(c[go], paso)

    def emitir_buscar_siguiente(self, al_preparar=None):
        """Avanza a la siguiente anotacion con AP valida y prepara el Form.

        Deja HAY=1 si preparo un Form (tras llamar a al_preparar) o 0 si no
        quedan anotaciones.  Se invoca repetidamente desde fin_pagina.
        """
        pars = self.pars
        assert pars is not None
        c = pars.c
        b = self.b
        hay = self.nom('HAY'); b.clear(c[hay])
        init = self.nom('INIT')
        b.clear(self._t1); b.copy(c[init], self._t1, 0)
        def inicial():
            self._inicializar_anots()
            b.set(c[init], 1)
        b.if_zero(self._t1, inicial, self._t2)
        pos = self.nom('SCAN_POS'); byte = self.nom('SC_BYTE')
        go = self.nom('SC_GO'); done = self.nom('SCAN_DONE')
        pres = self.nom('PRESUP')
        b.set(c[go], 1)
        def paso():
            b.clear(c[go])
            # si SCAN_DONE no hacer nada
            def activo():
                pars.saltar_ws(pos)
                pars.leer_pdf(pos, byte)
                pars.igual(byte, 93, self.nom('SC_FIN'))
                pars.es_digito(byte, self.nom('SC_DIG'))
                lt = self.nom('SC_LT')
                pars.igual(byte, 60, lt)
                def fin():
                    b.set(c[done], 1)
                pars.si(self.nom('SC_FIN'), fin)
                def digito():
                    rn = self.nom('SC_RNUM'); rok = self.nom('SC_ROK')
                    roff = self.nom('ANOT_OFF'); offok = self.nom('SC_OFFOK')
                    pars.parsear_ref(pos, rn, rok)
                    b.clear(c[offok])
                    def si_ref():
                        pars.buscar_off(rn, roff, offok)
                    pars.si(rok, si_ref)
                    def hay_off():
                        b.clear(c[self.nom('ANOT_OBJ')])
                        b.copy(c[rn], c[self.nom('ANOT_OBJ')], 0)
                        self.emitir_procesar_actual(al_preparar)
                        def listo():
                            b.set(c[hay], 1)
                        self._if(c[self.nom('LISTO')], listo)
                    self._if(c[offok], hay_off)
                    # si fallo, siguiente byte
                    def fallo():
                        b.add(c[pos], 1)
                    self._if0(c[offok], fallo)
                    # si LISTO no hay -> avanzar tras la ref ya consumida
                pars.si(self.nom('SC_DIG'), digito)
                def dict_inline():
                    self._saltar_dict_inline(pos)
                pars.si(lt, dict_inline)
                # otro byte: avanzar si no cierre, no digito, no '<'
                z1 = self.nom('SC_Z1'); z2 = self.nom('SC_Z2'); z3 = self.nom('SC_Z3')
                pars.es_cero(self.nom('SC_FIN'), z1)
                pars.es_cero(self.nom('SC_DIG'), z2)
                pars.es_cero(lt, z3)
                pars.y(z1, z2, self.nom('SC_Y1'))
                pars.y(self.nom('SC_Y1'), z3, self.nom('SC_Y2'))
                def avanza():
                    b.add(c[pos], 1)
                pars.si(self.nom('SC_Y2'), avanza)
            self._if0(c[done], activo)
            # decrementar presupuesto
            b.sub(c[pres], 1)
            pars.es_cero(pres, self.nom('SC_P0'))
            pars.si(self.nom('SC_P0'), lambda: b.set(c[done], 1))
            # seguir si !done && !hay
            pars.es_cero(done, self.nom('SC_D0'))
            pars.es_cero(hay, self.nom('SC_H0'))
            pars.y(self.nom('SC_D0'), self.nom('SC_H0'), self.nom('SC_SEG'))
            pars.si(self.nom('SC_SEG'), lambda: b.set(c[go], 1))
        b.while_(c[go], paso)

    def celdas(self):
        """Copia del mapa nombre -> direccion de las celdas creadas."""
        return dict(self.caddr)
