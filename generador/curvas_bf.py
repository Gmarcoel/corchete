"""Aplanado en Brainfuck de curvas Bezier cubicas sobre celdas enteras.

El modulo emite Brainfuck puro de ocho ordenes con un `BF` de `bfasm.py` y
un adaptador `A` que aporta celdas de trabajo, constantes y el destino de
los segmentos. Trabaja con coordenadas de pantalla enteras (pixeles, sin
signo), las mismas celdas que usa el rasterizador de caminos de `lector.py`;
la transformacion decimal por la CTM y el redondeo a pixel se hacen fuera.

Interfaz del adaptador:

  - `A.tmp(nombre)` : celda de trabajo (0 al entrar y al salir).
  - `A.const(nombre, valor)` : celda con el entero constante `valor`.
  - `A.flag(nombre)` : celda BF 0/1.
  - `A.scratch()` : celda 0 para `b.copy`.
  - `A.segmento(x_celda, y_celda)` : emite el codigo que anade un vertice
    del poligono aproximante (el ultimo es siempre el punto final P3).

El numero de tramos k (1, 2, 4 u 8) se elige con la desviacion del punto
medio de la curva respecto al punto medio de la cuerda:

    B(1/2) - (P0+P3)/2 = (3/8) * (P1 + P2 - P0 - P3)

asi que `3 * (|P1+P2-P0-P3|_x + |...|_y)` mide la curvatura con sumas y
restas. Las celdas crv_k96, crv_k384 y crv_k1536 guardan los umbrales reales,
6, 24 y 96 (0,75, 3 y 12 px de desviacion Manhattan); los nombres vienen de los
valores antiguos. Cada subdivision reduce la desviacion unas cuatro veces.

Los vertices se obtienen por subdivisiones de De Casteljau: cada mitad de
una subcurva solo necesita promedios de dos puntos (`(a+b)/2`), calculados
con un bucle O(valor) que alterna una bandera de paridad, sin divisiones
generales ni comparaciones costosas. Con k = 2^n se hace el arbol de n
niveles de subdivision y se emiten los extremos derechos de las hojas en
orden: B(1/k), ..., B((k-1)/k), P3.
"""


def _copia(b, A, dst, src):
    b.clear(dst)
    b.copy(src, dst, A.scratch())


def _suma(b, A, dst, src):
    """dst += src (conserva src; admite dst == src)."""
    t = A.tmp('crv_suma_t')
    b.clear(t)
    b.copy(src, t, A.scratch())
    b.while_(t, lambda: (b.add(dst, 1), b.sub(t, 1)))


def _mitad(b, A, src, out):
    """out = src // 2 en O(src) con un contador de paridad (sin comparar)."""
    t = A.tmp('crv_mit_t')
    par = A.tmp('crv_mit_par')
    era = A.tmp('crv_mit_era')
    nera = A.tmp('crv_mit_nera')
    x = A.tmp('crv_mit_x')
    y = A.tmp('crv_mit_y')
    b.clear(out)
    b.clear(par)
    _copia(b, A, t, src)

    def vuelta():
        b.sub(t, 1)
        _copia(b, A, era, par)
        b.clear(par)
        b.not_(era, nera, x, y)
        b.if_(nera, lambda: b.set(par, 1))
        b.if_(era, lambda: b.add(out, 1))

    b.while_(t, vuelta)
    b.clear(par)
    b.clear(era)
    b.clear(t)


def _lt(b, A, a, c, out):
    b.lt(a, c, out, A.tmp('crv_lt1'), A.tmp('crv_lt2'),
         A.tmp('crv_lt3'), scratch=A.tmp('crv_lt4'))


def _dif_abs(b, A, a, c, out):
    """out = |a - c|."""
    f = A.tmp('crv_da_f')
    z = A.tmp('crv_da_z')
    _lt(b, A, a, c, f)

    def a_menor():
        _copia(b, A, out, c)
        t = A.tmp('crv_da_t')
        _copia(b, A, t, a)
        b.while_(t, lambda: (b.sub(out, 1), b.sub(t, 1)))

    def a_mayor():
        _copia(b, A, out, a)
        t = A.tmp('crv_da_t')
        _copia(b, A, t, c)
        b.while_(t, lambda: (b.sub(out, 1), b.sub(t, 1)))

    b.if_zero(f, a_mayor, z)
    b.if_(f, a_menor)
    b.clear(z)


def _media(b, A, P, Q, out):
    """out = (P + Q) / 2 por coordenada (enteros, truncando)."""
    t = A.tmp('crv_media_t')
    for c in (0, 1):
        _copia(b, A, t, P[c])
        _suma(b, A, t, Q[c])
        _mitad(b, A, t, out[c])


def _subdividir(b, A, P, ruta):
    """De Casteljau: devuelve (izquierda, derecha) de la cubica P."""
    def punto(sufijo):
        return (A.tmp('crv_%s_%s0' % (ruta, sufijo)),
                A.tmp('crv_%s_%s1' % (ruta, sufijo)))

    pa = punto('a')
    pb = punto('b')
    pc = punto('c')
    pd = punto('d')
    pe = punto('e')
    pf = punto('f')
    _media(b, A, P[0], P[1], pa)
    _media(b, A, P[1], P[2], pb)
    _media(b, A, P[2], P[3], pc)
    _media(b, A, pa, pb, pd)
    _media(b, A, pb, pc, pe)
    _media(b, A, pd, pe, pf)
    return (P[0], pa, pd, pf), (pf, pe, pc, P[3])


def _tramos(b, A, P, n, ruta):
    if n == 1:
        A.segmento(P[3][0], P[3][1])
        return
    izq, der = _subdividir(b, A, P, ruta)
    _tramos(b, A, izq, n // 2, ruta + 'i')
    _tramos(b, A, der, n // 2, ruta + 'd')


def aplanar(b, A, P):
    """Emite BF que aplana la cubica P=(P0,P1,P2,P3) y llama a A.segmento.

    `P` son cuatro pares `(celda_x, celda_y)` enteros. La salida son 1, 2, 4
    u 8 vertices (el ultimo siempre P3[=P[3]]) en el orden de la curva.
    """
    p = A.tmp('crv_est_p')
    q = A.tmp('crv_est_q')
    sx = A.tmp('crv_est_sx')
    sy = A.tmp('crv_est_sy')
    v2 = A.tmp('crv_est_v2')
    # s = P1 + P2 - (P0 + P3), por componentes, en valor absoluto
    _copia(b, A, p, P[1][0])
    _suma(b, A, p, P[2][0])
    _copia(b, A, q, P[0][0])
    _suma(b, A, q, P[3][0])
    _dif_abs(b, A, p, q, sx)
    _copia(b, A, p, P[1][1])
    _suma(b, A, p, P[2][1])
    _copia(b, A, q, P[0][1])
    _suma(b, A, q, P[3][1])
    _dif_abs(b, A, p, q, sy)
    _copia(b, A, v2, sx)
    _suma(b, A, v2, sy)       # val = |sx| + |sy|
    _copia(b, A, sx, v2)
    _suma(b, A, sx, v2)       # 2 * val
    _copia(b, A, p, sx)
    _suma(b, A, p, v2)        # 3 * val

    c96 = A.const('crv_k96', 96)
    c384 = A.const('crv_k384', 384)
    c1536 = A.const('crv_k1536', 1536)
    f1 = A.flag('crv_gt1')
    f2 = A.flag('crv_gt2')
    f3 = A.flag('crv_gt3')
    _lt(b, A, c96, p, f1)
    _lt(b, A, c384, p, f2)
    _lt(b, A, c1536, p, f3)
    nulo = A.tmp('crv_nulo')

    def uno():
        A.segmento(P[3][0], P[3][1])

    b.if_zero(f1, uno, nulo)

    def si_dos():
        b.if_zero(f2, lambda: _tramos(b, A, P, 2, 'r'), nulo)

        def si_cuatro():
            b.if_zero(f3, lambda: _tramos(b, A, P, 4, 'r'), nulo)
            b.if_(f3, lambda: _tramos(b, A, P, 8, 'r'))

        b.if_(f2, si_cuatro)

    b.if_(f1, si_dos)
    b.clear(nulo)
