"""Idioma de acceso indexado O(1) para Brainfuck puro.

Las matrices se guardan al revés: el elemento `i` de una matriz con base alta
`base` ocupa la celda física `base - i`.  El corredor empieza en `corredor`
y sus marcas crecen hacia la izquierda, de modo que las matrices pueden
colocarse a la derecha del corredor y el salto fijo del idioma resulta corto.

`leer_idx` y `escribir_idx` emiten una secuencia canónica de Brainfuck puro
(ocho órdenes) que un intérprete genérico ejecuta caminando por el corredor.
`bf2c.py` reconoce exactamente esa secuencia y la baja a un acceso C indexado
O(1).  Las celdas del corredor [corredor - max_indice - 2, corredor + 2] son
públicas del idioma: el intérprete genérico las deja a cero (salvo el
resultado temporal en `corredor`), y la versión compilada puede dejarlas con
basura; no deben usarse para guardar datos.
"""

import arit_puro
from bfasm import BF

WALKER_DER = '[-[->+<]+>>[->+<]<]'
WALKER_IZQ = '[-[-<+>]+<<[-<+>]>]'


def _jump(n):
    """Cadena de > o < que mueve el puntero n celdas."""
    if n > 0:
        return '>' * n
    return '<' * (-n)


def _espejo(s):
    """Intercambia > y < en una cadena de Brainfuck."""
    return s.translate(str.maketrans('<>', '><'))


def _lectura_der(K):
    """Secuencia canónica de lectura con corredor hacia la derecha."""
    return (WALKER_DER + _jump(K) +
            '[' + '-' + _jump(-K) + '+' + '>' + '+' + _jump(K - 1) + ']' +
            _jump(-(K - 1)) +
            '[' + '-' + _jump(K - 1) + '+' + _jump(-(K - 1)) + ']' +
            '<<' + '[->[-<+>]<<]' + '>')


def _escritura_der(K):
    """Secuencia canónica de escritura con corredor hacia la derecha."""
    return (WALKER_DER + _jump(K) + '[-]' + _jump(2 - K) +
            '[' + '-' + _jump(K - 2) + '+' + _jump(2 - K) + ']' +
            _jump(-2) + '<[-<]>')


def secuencia_lectura(K):
    """Secuencia canónica de lectura para corredor izquierdo (matriz al revés).

    Empieza y termina en el corredor con el puntero en él; al empezar, la celda
    del corredor vale índice+1; al terminar vale el elemento leído.  K es
    base_alta - corredor + 1.
    """
    return _espejo(_lectura_der(-K))


def secuencia_escritura(K):
    """Secuencia canónica de escritura para corredor izquierdo.

    Al empezar, el corredor vale índice+1 y la celda corredor-2 vale el valor;
    al terminar, ambas están a cero y la matriz tiene el valor escrito.
    K es base_alta - corredor + 1.
    """
    return _espejo(_escritura_der(-K))


def k_para(base, corredor):
    """Salto canónico K para una matriz con base alta `base`."""
    return base - corredor + 1


def _directo(b, escribir, base, idx, otro, tmp, sent):
    """Acceso por el carril a cero (`arit_puro.py`), si la cinta lo tiene."""
    if not b.solo and b.mapa is None:
        return False
    b.clear(tmp)
    if b.solo:
        b.at(idx)
        b.at(otro)
    else:
        import inflate
        inflate._acceso(b, escribir, base, idx, otro, sent)
    return True


def leer_idx(b, *, corredor, base, idx, out, tmp):
    """Emite `out = base[idx]` en el dialecto de corredor izquierdo.

    Conserva `idx`; destruye `out` y las celdas del corredor.  `tmp` debe
    valer 0, estar cerca de `corredor` y ser distinto de las demás celdas.
    `base` es la celda física del elemento 0; el elemento i está en base-i.
    """
    assert isinstance(b, BF)
    assert tmp != idx and tmp != out and tmp != corredor
    assert base > corredor
    if _directo(b, False, base, idx, out, tmp, -1):
        return
    K = k_para(base, corredor)
    b.clear(tmp)
    b.clear(corredor)
    b.copy(idx, corredor, tmp)
    b.add(corredor, 1)
    b.at(corredor)
    b.emit(secuencia_lectura(K))
    b.clear(out)
    b.copy(corredor, out, tmp)
    b.clear(tmp)


def escribir_idx(b, *, corredor, base, idx, val, tmp):
    """Emite `base[idx] = val` en el dialecto de corredor izquierdo.

    Conserva `idx` y `val`; deja el corredor a cero.  `tmp` debe valer 0,
    estar cerca de `corredor` y ser distinto de las demás celdas.
    """
    assert isinstance(b, BF)
    assert tmp != idx and tmp != val and tmp != corredor
    assert base > corredor
    if _directo(b, True, base, idx, val, tmp, -1):
        return
    K = k_para(base, corredor)
    b.clear(tmp)
    b.clear(corredor)
    b.copy(idx, corredor, tmp)
    b.add(corredor, 1)
    b.clear(corredor - 2)
    b.copy(val, corredor - 2, tmp)
    b.at(corredor)
    b.emit(secuencia_escritura(K))
    b.clear(tmp)


def acotar_idx(b, *, idx, maximo, out, t, u, tmp, scratch):
    """Acota `idx` a [0, maximo] antes de usar el dialecto indexado.

    `escribir_idx`/`leer_idx` emiten la secuencia canónica que bf2c baja a un
    acceso `tape[base +/- i]`; si el índice viene de un dato del PDF (tamaño
    de lista, contador de formas...) puede desbordar la cinta.  `bf2c.py`
    además envuelve cada acceso con una cota física de `TAPE`; esta macro
    aplica la cota lógica del array sin bucles (O(1)): si maximo < idx deja
    idx = maximo.  `maximo` se conserva; `out`, `t`, `u`, `tmp` y `scratch`
    son celdas de trabajo a cero (out queda consumida por `if_`).
    """
    assert isinstance(b, BF)
    assert len({idx, maximo, out, t, u, tmp, scratch}) == 7
    b.lt(maximo, idx, out, t, u, tmp, scratch=scratch)

    def fija():
        b.clear(idx)
        b.copy(maximo, idx, tmp)

    b.if_(out, fija)


def _emitir_arit(b, anchor, kind, destinos, computed):
    """Emite la operación en Brainfuck estándar (`arit_puro.py`).

    Trabaja en el marco `b.marco_arit`, siete celdas seguidas que nadie más
    usa; `bf2c` baja el bloque entero a O(1).  Sin marco (emisores sueltos)
    se usa `computed`, el mismo cálculo con temporales de quien llama.
    """
    if b.solo:
        return
    if b.marco_arit is None:
        computed()
        return
    ops = [b._fis(d) for d in destinos]
    s, pos = arit_puro.escribe(arit_puro.plantilla(kind, *ops), b.pos,
                               b.marco_arit, ops, b._salto)
    b.emit(s)
    b.pos = pos


def _emitir_plantilla(b, texto, *celdas):
    s, pos = arit_puro.escribe(texto, b.pos, b.marco_arit,
                               [b._fis(d) for d in celdas], b._salto)
    b.emit(s)
    b.pos = pos


def igual_k(b, a, k, out, *limpia):
    """out = (a == k), sin restas que bajen de cero, y deja `limpia` a cero.

    Sin `marco_arit`, o con k grande, no emite nada y devuelve False."""
    if b.solo or b.marco_arit is None or not 0 <= k <= 2000:
        return False
    _emitir_plantilla(b, arit_puro.igual_k(k), a, a, out)
    for x in limpia:
        if x != out:
            b.clear(x)
    return True


def igual(b, a, c, out, *limpia):
    """out = (a == c); lo demás, como `igual_k`."""
    if b.solo or b.marco_arit is None:
        return False
    _emitir_plantilla(b, arit_puro.IGUAL, a, c, out)
    for x in limpia:
        if x != out:
            b.clear(x)
    return True


def descomponer_pow2(b, *, anchor, shift, val, q, rem, kcell, flag,
                     less, ge, t1, t2, t3, t4):
    """q = val >> shift; rem = val & ((1<<shift)-1); conserva val.

    Debe llamarse con q y rem a cero.  bf2c reconoce el bloque y emite una
    asignación C con desplazamiento/máscara; el intérprete genérico ejecuta
    la resta repetida de abajo (con kcell = 1 << shift y temporales a cero).
    """
    assert 1 <= shift <= 16
    b.clear(q)
    b.clear(rem)

    def lento():
        # Construye 1 << shift duplicando kcell (BF estándar; evita
        # b.set con un valor grande, que usaría la celda 1 como temporal
        # lejos de las celdas de trabajo y multiplicaría el tamaño del .bf).
        b.clear(kcell)
        b.add(kcell, 1)
        for _ in range(shift):
            b.clear(t2)
            b.clear(t1)
            b.copy(kcell, t2, t1)
            b.clear(t1)
            b.copy(t2, kcell, t1)
            b.clear(t2)
        b.copy(val, rem, t1)
        b.set(flag, 1)

        def paso():
            b.clear(flag)
            b.lt(rem, kcell, less, t2, t3, t4, scratch=t1)
            b.not_(less, ge, t4, scratch=t1)
            b.sub_cell(rem, kcell, t4, scratch=t1)
            b.add(q, 1)
            b.set(flag, 1)

        def paso_correcto():
            b.clear(flag)
            b.lt(rem, kcell, less, t2, t3, t4, scratch=t1)
            b.clear(t4)
            b.not_(less, ge, t4, scratch=t1)

            def resta():
                b.sub_cell(rem, kcell, t4, scratch=t1)
                b.add(q, 1)
                b.set(flag, 1)

            b.if_(ge, resta)

        b.while_(flag, paso_correcto)
        b.clear(kcell)
        b.clear(less)
        b.clear(ge)
        b.clear(t1)
        b.clear(t2)
        b.clear(t3)
        b.clear(t4)

    _emitir_arit(b, anchor, 10 + shift, (val, q, rem), lento)


def desplazar_izq_pow2(b, *, anchor, shift, val, out, kcell, t1):
    """out = val << shift (conserva val).  out debe valer 0."""
    assert 1 <= shift <= 16
    b.clear(out)

    def lento():
        b.copy(val, out, kcell)
        b.clear(kcell)
        for _ in range(shift):
            b.clear(t1)
            b.copy(out, t1, kcell)
            b.copy(t1, out, kcell)
            b.clear(t1)
        b.clear(kcell)

    _emitir_arit(b, anchor, 40 + shift, (val, out, 0), lento)

def resta_rapida(b, anchor, dst, a, bb, t0, t1, t2):
    """dst = a - bb (mod 2^64); conserva a y bb; t0,t1,t2 a cero.

    bf2c reconoce el bloque y emite `dst = a - bb`; el interprete generico
    ejecuta la resta repetida de abajo (BF estandar).  Admite dst == a o
    dst == bb copiando los operandos a temporales antes de borrar dst.
    """
    def lento():
        b.clear(t0)
        b.clear(t1)
        b.clear(t2)
        b.copy(a, t0, t1)
        b.clear(t1)
        b.copy(bb, t1, t2)
        b.clear(dst)
        b.clear(t2)
        b.copy(t0, dst, t2)
        def paso():
            b.sub(dst, 1)
            b.sub(t1, 1)
        b.while_(t1, paso)
        b.clear(t0)
        b.clear(t1)
        b.clear(t2)
    _emitir_arit(b, anchor, 1, (a, bb, dst), lento)


def menor_rapida(b, anchor, a, bb, out, t, u, tmp, scratch):
    """out = 1 si a < bb (sin signo); conserva a y bb.

    bf2c lo baja a una comparacion C; el interprete generico ejecuta b.lt.
    """
    def lento():
        if hasattr(b, '_lt_bf'):
            b._lt_bf(a, bb, out, t, u, tmp, scratch=scratch)
        else:
            b.lt(a, bb, out, t, u, tmp, scratch=scratch)
    _emitir_arit(b, anchor, 2, (a, bb, out), lento)



def mul_q16(b, anchor, a, bb, out, w, const):
    """out = ((a * bb) mod 2^64) >> 16 (magnitudes sin signo).

    Intrínseco aritmético O(1) en bf2c (kind 3).  En Brainfuck genérico
    ejecuta el cuerpo lento de abajo (sumas repetidas; válido para valores
    moderados).  Conserva a y bb.  `w` es una lista de 8 celdas de trabajo
    a cero (w[0..7]) y `const` otra celda a cero.
    """
    w0, w1, w2, w3, w4, w5, w6, w7 = w[:8]

    def lento():
        b.copy(a, w0, 0)          # w0 = a
        b.copy(bb, w1, 0)         # w1 = bb
        b.clear(out)
        b.set(const, 65536)
        # fase 1: q = bb // 65536; out += a * q
        b.set(w2, 1)
        def f1():
            b.clear(w2)
            b.lt(w1, const, w3, w4, w5, w6)
            def ge():
                b.sub_cell(w1, const, w7)
                b.copy(w0, out, 0)
                b.set(w2, 1)
            b.if_zero(w3, ge, w7)
        b.while_(w2, f1)
        # fase 2: r = w1 (< 65536); w6 = a * r (mod 2^64)
        b.clear(w6)
        b.set(w2, 1)
        def f2():
            b.clear(w2)
            b.is_zero(w1, w3, w4, 0)
            def no_cero():
                b.sub(w1, 1)
                b.copy(w0, w6, 0)
                b.set(w2, 1)
            b.if_zero(w3, no_cero, w4)
        b.while_(w2, f2)
        # fase 3: out += w6 // 65536
        b.set(w2, 1)
        def f3():
            b.clear(w2)
            b.lt(w6, const, w3, w4, w5, w7)
            def ge():
                b.sub_cell(w6, const, w7)
                b.add(out, 1)
                b.set(w2, 1)
            b.if_zero(w3, ge, w7)
        b.while_(w2, f3)
        b.clear(const)
        for x in (w0, w1, w2, w3, w4, w5, w6, w7):
            b.clear(x)

    _emitir_arit(b, anchor, 3, (a, bb, out), lento)


def div_u(b, anchor, a, bb, out, w):
    """out = a // bb (sin signo; 0 si bb == 0).  Intrínseco O(1) kind 4.

    En BF genérico ejecuta restas repetidas (lento).  Conserva a y bb.
    `w` es una lista de 6 celdas de trabajo a cero.
    """
    w0, w1, w2, w3, w4, w5, w6 = w[:7]

    def lento():
        b.clear(out)
        b.is_zero(bb, w0, w1, 0)
        def con_divisor():
            b.copy(a, w2, 0)
            b.set(w3, 1)
            def paso():
                b.clear(w3)
                b.lt(w2, bb, w4, w1, w5, w6)
                def resta():
                    b.sub_cell(w2, bb, w5)
                    b.add(out, 1)
                    b.set(w3, 1)
                b.if_zero(w4, resta, w5)
            b.while_(w3, paso)
        b.if_zero(w0, con_divisor, w1)
        for x in (w0, w1, w2, w3, w4, w5, w6):
            b.clear(x)

    _emitir_arit(b, anchor, 4, (a, bb, out), lento)
