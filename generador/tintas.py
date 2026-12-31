"""DeviceCMYK a RGB como se ve en papel, no como 1 - c - k.

El modelo de Neugebauer: el color es la media de los ocho que salen de imprimir o
no cada tinta, pesados por lo que cubre cada una; el negro oscurece el resultado.
La cobertura va con una curva por tinta: los medios tonos del magenta y del amarillo
se ven más claros que la mitad.  Esa curva se va perdiendo donde hay otras tintas:
sin eso, un gris de tres tintas (50 %, 40 %, 40 %) saldría azulado.
"""
from puro import ex

PAPEL = (255, 255, 255)
SOLIDOS = {                     # tintas al 100 %: papel offset estucado
    'c': (0, 174, 239), 'm': (236, 0, 140), 'y': (255, 242, 0),
    'cm': (46, 49, 146), 'cy': (0, 166, 81), 'my': (237, 28, 36),
    'cmy': (54, 54, 57)}
NEGRO = 222                     # lo que quita el negro, de 255
CURVA = {'c': 281, 'm': 148, 'y': 153}  # pendiente en el blanco, de 255
Q = 255 ** 2


def _coefs(canal):
    """Los del polinomio en c, m, y, y sus productos"""
    v = {k: s[canal] for k, s in SOLIDOS.items()}
    p = PAPEL[canal]
    r = {k: v[k] - p for k in 'cmy'}
    for a, b in ('cm', 'cy', 'my'):
        r[a + b] = v[a + b] - v[a] - v[b] + p
    r['cmy'] = (v['cmy'] - v['cm'] - v['cy'] - v['my']
                + v['c'] + v['m'] + v['y'] - p)
    return r


def color(e, tintas, dst, tmp):
    """dst (tres nombres) = color de las cuatro `tintas`, de 0 a 255, que se
    pierden; `tmp` son seis nombres más.  dst pueden ser las tres primeras."""
    g = lambda n: getattr(e, n)
    c, m, y, k = tintas
    cm, cy, my, cmy, a, b = tmp
    # lo que dejan libre las otras dos
    for t, u, v in ((cm, m, y), (cy, c, y), (my, c, m)):
        e.pon(t, (ex(255) - g(u)) * (ex(255) - g(v)))
    for n, t, libre in (('c', c, cm), ('m', m, cy), ('y', y, my)):
        s = CURVA[n]
        curva = (ex(s * 255) + g(t) * (255 - s) if s < 255
                 else ex(s * 255) - g(t) * (s - 255))
        e.pon(t, (g(t) * curva // 255 * g(libre)
                  + g(t) * 255 * (ex(Q) - g(libre))) // (255 * Q))
    e.pon(cm, g(c) * g(m))
    e.pon(cy, g(c) * g(y))
    e.pon(my, g(m) * g(y))
    e.pon(cmy, g(cm) * g(y))
    e.pon(k, ex(Q) - g(k) * NEGRO)
    suma = {'c': (g(c), Q), 'm': (g(m), Q), 'y': (g(y), Q), 'cm': (g(cm), 255),
            'cy': (g(cy), 255), 'my': (g(my), 255), 'cmy': (g(cmy), 1)}

    def canal(i):
        mas, menos = ex(PAPEL[i] * 255 ** 3), ex(0)
        for n, v in _coefs(i).items():
            x, q = suma[n]
            if v > 0:
                mas = mas + x * (v * q)
            elif v < 0:
                menos = menos + x * (-v * q)
        return ((mas - menos) * g(k) + 255 ** 3 * Q // 2) // (255 ** 3 * Q)
    e.pon(a, canal(0))
    e.pon(b, canal(1))
    e.pon(dst[2], canal(2))
    e.pon(dst[0], g(a))
    e.pon(dst[1], g(b))


# --- lo mismo para fotos: una tabla por tinta y pesos de 13 bits ---
PESO = 1 << 13
CARRIL = 1 << 21


def tablas(e, base, i, t):
    """Las cuatro de 256 que haya en `base`, de octeto a tinta, pasan a llevar
    cobertura + 2^16 · lo que cambia la curva + 2^32 · lo que deja libre"""
    g = lambda n: getattr(e, n)
    e.pon(i, 0)

    def una():
        for k, n in enumerate('cmy'):
            v = e.lee(g(i) + (base + 256 * k))
            s = abs(CURVA[n] - 255)
            e.pon(t, v)
            e.escribe(g(i) + (base + 256 * k),
                      ((255 - g(t)) * 256 + 127) // 255 * (1 << 32)
                      + (g(t) * (255 - g(t)) * (s * PESO) + 255 ** 3 // 2)
                      // 255 ** 3 * 65536 + (g(t) * PESO + 127) // 255)
        # del negro, lo que deja ver
        e.pon(t, e.lee(g(i) + (base + 768)))
        e.escribe(g(i) + (base + 768),
                  ((ex(Q) - g(t) * NEGRO) * PESO + Q // 2) // Q)
        e.pon(i, g(i) + 1)
    e.mientras(g(i) < 256, una)


def rapido(e, tintas, dst, tmp):
    """dst = R + 2^12 G + 2^24 B de las cuatro `tintas`, ya pasadas por sus
    tablas, que se pierden"""
    g = lambda n: getattr(e, n)
    c, m, y, k = tintas
    a, b, d, w, x, z = tmp
    for t, v in ((a, c), (b, m), (d, y)):
        e.pon(t, g(v) // (1 << 32))
    for t, u, v, signo in ((c, b, d, 1), (m, a, d, 0), (y, a, b, 0)):
        e.pon(w, g(t) // 65536 % 65536 * (g(u) * g(v)) // 65536)
        e.pon(t, g(t) % 65536 + g(w) if signo else g(t) % 65536 - g(w))
    # lo que pesa cada combinación de tintas impresas
    e.pon(a, g(k) * g(c) // PESO)
    e.pon(b, g(k) - g(a))
    e.pon(c, g(a) * g(m) // PESO)
    e.pon(d, g(b) * g(m) // PESO)
    e.pon(a, g(a) - g(c))
    e.pon(b, g(b) - g(d))
    e.pon(z, (1 + CARRIL + CARRIL ** 2) * (PESO // 2))
    for sin, n in ((b, ''), (a, 'c'), (d, 'm'), (c, 'cm')):
        e.pon(w, g(sin) * g(y) // PESO)
        e.pon(x, g(sin) - g(w))
        for p, q in ((x, n), (w, n + 'y')):
            s = SOLIDOS[q] if q else PAPEL
            e.pon(z, g(p) * sum(v * CARRIL ** j for j, v in enumerate(s)) + g(z))
    e.pon(dst, g(z) // (PESO * CARRIL ** 2) * (1 << 24)
          + g(z) // (PESO * CARRIL) % 256 * 4096 + g(z) // PESO % 256)
