"""Saltos largos en Brainfuck estándar por un carril a cero.

Cada S celdas hay dos a cero, en posiciones R y R+2 (módulo S).  El salto deja
un contador en una de ellas y lo pasa de tramo en tramo: gasta uno por tramo y
acaba con el carril otra vez a cero, sin mirar los datos."""
import functools

S = 16
R = 1
HUECOS = (R, R + 2)
LIBRES = [x for x in range(S) if x not in HUECOS]
LEJOS = S << 26


def esquiva(n):
    """Posición de la celda n saltándose el carril."""
    return n // len(LIBRES) * S + LIBRES[n % len(LIBRES)]


@functools.lru_cache(None)
def cte(n):
    """(coste, ((k), (b, r), ...)): n = ((k * b + r) * b' + r') ..."""
    mejor = (n, (n,))
    if n > 12:
        for b in range(2, 17):
            m, r = divmod(n, b)
            for m, r in ((m, r), (m + 1, r - b)):
                if 0 < m < n:
                    c, t = cte(m)
                    c += b + 9 + abs(r)
                    if c < mejor[0]:
                        mejor = (c, t + ((b, r),))
    return mejor


def texto_cte(n, lado):
    """Deja n; empieza en una celda del carril y usa la otra, a 2*lado."""
    pasos = cte(n)[1]
    out = ['+' * pasos[0]]
    for b, r in pasos[1:]:
        va, ve = ('>>', '<<') if lado > 0 else ('<<', '>>')
        out.append('[-%s%s%s]%s%s' % (va, '+' * b, ve, va, '+' * r if r > 0 else '-' * -r))
        lado = -lado
    return ''.join(out), lado


def caminante(sent, s):
    va, ve = ('>' * s, '<' * s) if sent > 0 else ('<' * s, '>' * s)
    return '[-[-%s+%s]%s]' % (va, ve, va)


def lit(d):
    return '>' * d if d > 0 else '<' * -d


def toca(a, b, lo, hi, s):
    """True si algún tramo a, a±s, ..., b cae en [lo, hi]."""
    lo, hi = max(lo, min(a, b)), min(hi, max(a, b))
    return lo <= hi and (a - lo) % s <= hi - lo


def salto(p, q, evita=()):
    """Texto que lleva el puntero de p a q; no pisa el carril en `evita`."""
    if min(p, q) < 200:
        return _salto(p, q, evita)
    k = p // S * S - LEJOS          # solo importa la fase: se repiten mucho
    return _lejano(p - k, q - k, tuple((lo - k, hi - k) for lo, hi in evita))


@functools.lru_cache(1 << 20)
def _lejano(p, q, evita):
    return _salto(p, q, evita)


def _salto(p, q, evita):
    s = S
    mejor = lit(q - p) if abs(q - p) < 4000 else None
    if abs(q - p) < 48:
        return mejor
    sent = 1 if q > p else -1
    libre = lambda x: not any(lo <= x <= hi for lo, hi in evita)
    base = p - (p - R) % s
    for g in (-2, -1, 0, 1, 2):
        for a, lado in ((base + g * s, 1), (base + g * s + 2, -1)):
            if a < 0 or not (libre(a) and libre(a + 2 * lado)):
                continue
            n = (q - a) // s * sent
            for e0 in (n, n + 1, n - 1, n - 2):
                if e0 <= 0:
                    continue
                t, l2 = texto_cte(e0, lado)
                cur = a if l2 == lado else a + 2 * lado
                e = cur + sent * e0 * s
                if e < 0 or any(toca(cur, e, lo, hi, s) for lo, hi in evita):
                    continue
                x = lit(a - p) + t + caminante(sent, s) + lit(q - e)
                if mejor is None or len(x) < len(mejor):
                    mejor = x
    assert mejor is not None, ('sin camino', p, q, evita)
    return mejor
